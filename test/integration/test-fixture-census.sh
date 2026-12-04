#!/bin/bash
# test-meta: arch=x64 needs=ninja est=30 local-only=0
# test-fixture-census.sh -- every fixture beside the tests (test/integration/
# *.c, *.cpp, *.h, test-*.nsh) is reached by a test's skip-cache key or by a
# build tree's graph, and every one a test (or a lib it sources) names is in
# THAT test's key (lib/fixture-census.py says why it exists: S1's premise,
# the review's C1).
#
# The real census runs over this checkout and its built trees (the x64 one
# always; the aa64 one when it is configured). The census's own controls run
# on a stub checkout -- an orphan, a fixture only a graph builds, and a
# reader that keys nothing -- so its silence over the real tree means it
# looked.
#
# Usage: ./test/integration/test-fixture-census.sh
source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -uo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
CENSUS="$PROJECT_DIR/test/integration/lib/fixture-census.py"

PASS=0; FAIL=0
check() {   # check NAME GOT WANT
    if [[ "$2" == "$3" ]]; then
        echo "  PASS: $1"; PASS=$((PASS + 1))
    else
        echo "  FAIL: $1"; echo "    got:"; sed 's/^/      |/' <<< "$2"
        echo "    want:"; sed 's/^/      |/' <<< "$3"; FAIL=$((FAIL + 1))
    fi
}

WORK="$(mktemp -d -t axl-fixture-census.XXXXXXXX)"
axl_trap_exit 'rm -rf "$WORK"'

echo "=== the census's controls (a stub checkout) ==="
S="$WORK/repo"; I="$S/test/integration"
mkdir -p "$I/lib" "$WORK/tree" "$S/scripts"
cp "$PROJECT_DIR/test/integration/lib/test-cache.sh" "$PROJECT_DIR/test/integration/lib/discover.sh" "$I/lib/"
# The key's readers, which test-cache.sh runs from its tree's scripts/.
cp "$PROJECT_DIR/scripts/axl_cache_keys.py" "$S/scripts/"
printf '# test-meta: arch=x64\ncc "$SCRIPT_DIR/a.c"\n' > "$I/test-a.sh"
printf '# test-meta: arch=x64\nsource "$SCRIPT_DIR/lib/b-lib.sh"\n' > "$I/test-b.sh"
printf 'cmp "$(dirname "$0")/test-a.nsh" x\n' > "$I/lib/b-lib.sh"
printf 'int a;\n' > "$I/a.c"; printf 'int o;\n' > "$I/orphan.c"; printf 'int g;\n' > "$I/built.c"
printf 'echo\n' > "$I/test-a.nsh"
# A pytest file that names a fixture as a string literal (a source it compiles
# with the staged SDK) reaches it: the selector reads exactly that literal.
mkdir -p "$S/test/cxx"; printf 'int p;\n' > "$I/pyonly.cpp"
printf 'SRC = "test/integration/pyonly.cpp"\n' > "$S/test/cxx/test_p.py"
# A graph that builds built.c (and nothing a test reads).
printf 'rule cc\n  command = cp $in $out\nbuild g.o: cc %s\nbuild all: phony g.o\n' "$I/built.c" > "$WORK/tree/build.ninja"
out=$(python3 "$CENSUS" --repo "$S" --tree "$WORK/tree" 2>&1); rc=$?
check "control: an orphan fixture is named, exit 1 (built.c reached by the graph, a.c and the .nsh by keys)" \
    "$out rc=$rc" "orphan: test/integration/orphan.c rc=1"
out=$(python3 "$CENSUS" --repo "$S" 2>&1); rc=$?
check "control: with no tree, the graph's fixture is an orphan too" "$out rc=$rc" \
"orphan: test/integration/built.c
orphan: test/integration/orphan.c rc=1"
# A reader that keys nothing: every name a test (or its lib) gives is unkeyed.
cat > "$I/lib/test-cache.sh" <<'EOF'
[[ "$1" == --literals ]] && exit 0
exit 2
EOF
out=$(python3 "$CENSUS" --repo "$S" --tree "$WORK/tree" 2>&1); rc=$?
check "control: a reader that misses a name -- the test's own and its lib's -- is caught" \
    "$out rc=$rc" \
"orphan: test/integration/a.c
orphan: test/integration/orphan.c
unkeyed: test-a.sh -> test/integration/a.c
unkeyed: test-b.sh -> test/integration/test-a.nsh rc=1"
printf 'exit 3\n' > "$I/lib/test-cache.sh"
out=$(python3 "$CENSUS" --repo "$S" 2>&1); rc=$?
check "control: a reader that cannot answer is no answer (exit 2)" "$rc" "2"
out=$(python3 "$CENSUS" --repo "$S" --tree "$WORK/no-such-tree" 2>&1); rc=$?
check "control: a graph that cannot be read is no answer (exit 2)" "$rc" "2"

echo "=== the census over this checkout ==="
trees=(--tree "$PROJECT_DIR/build/x64-debug")
[[ -f "$PROJECT_DIR/build/aa64-debug/build.ninja" ]] && trees+=(--tree "$PROJECT_DIR/build/aa64-debug")
out=$(python3 "$CENSUS" --repo "$PROJECT_DIR" "${trees[@]}" 2>&1); rc=$?
check "every fixture is reached, and every one a test names is in its key" "$out rc=$rc" " rc=0"

echo ""
echo "fixture census: $PASS passed, $FAIL failed"
(( FAIL == 0 && PASS > 0 ))
