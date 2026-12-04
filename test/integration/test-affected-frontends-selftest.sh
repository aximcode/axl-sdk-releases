#!/bin/bash
# test-affected-frontends-selftest.sh -- the one REAL `run-integration.sh
# --affected` run behind test-affected-frontends.sh's --print-ctest cases: a
# selection the run partly excludes runs the rest, and the closing banner
# says what it left out.
# It RUNS ctest on its tree, which one run at a time may hold: inside the
# suite that run is the suite's own, so this case was refused there (exit 2)
# and lives here, outside discovery -- in its OWN configured tree
# (lib/private-tree.sh: private_reexec), so it runs beside the other self-tests.
#
# The selector is a stub like test-affected-frontends.sh's (through the
# AXL_AFFECTED_TESTS seam), speaking CTest names (--format=ctest): one
# selected test runs (host-only, ~15 s), one this run excludes (local-only
# under --ci).
#
# Usage: ./test/integration/test-affected-frontends-selftest.sh

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only
source "$(dirname "${BASH_SOURCE[0]}")/lib/private-tree.sh"
private_reexec "$0" "$@"   # its own configured tree: runs beside the other self-tests

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$PROJECT_DIR" || exit 1

WORK="$(mktemp -d -t axl-affected-fe-st.XXXXXXXX)"
axl_trap_exit 'rm -rf "$WORK"'

PASS=0
FAIL=0
check() {   # check NAME GOT WANT
    if [[ "$2" == "$3" ]]; then
        echo "  PASS: $1"; PASS=$((PASS + 1))
    else
        echo "  FAIL: $1"; echo "    got:  $2"; echo "    want: $3"; FAIL=$((FAIL + 1))
    fi
}

STUB="$WORK/affected-stub"
cat > "$STUB" <<'EOF'
#!/bin/bash
arch=""; prev=""
for a in "$@"; do [[ "$prev" == --arch ]] && arch="$a"; prev="$a"; done
v="STUB_$arch"
[[ -n "${!v:-}" ]] && printf '%b\n' "${!v}"
exit 0
EOF
chmod +x "$STUB"
export AXL_AFFECTED_TESTS="$STUB"

echo "=== run-integration.sh --affected, a real run ==="
rc=0
out=$(STUB_X64='integration.test-unit-ratchet\nintegration.test-sendkey-render-qemu' \
      ./test/integration/run-integration.sh --ci --no-build --affected 2>&1) || rc=$?
check "a partly-excluded selection runs the rest, and the closing banner says what it left out" \
    "$rc $(grep -c '^integration: PARTIAL -- --affected: ran the 1 test(s) the change since HEAD reaches, not the suite; not in this run: 1 more it reaches (named above)\.$' <<< "$out")" "0 1"
if (( FAIL > 0 )); then
    sed 's/^/    | /' <<< "$out" | tail -15
fi

echo ""
echo "affected front ends (real run): $PASS passed, $FAIL failed"
(( FAIL == 0 && PASS > 0 ))
