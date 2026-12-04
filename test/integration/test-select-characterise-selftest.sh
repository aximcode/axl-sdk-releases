#!/bin/bash
# test-meta: arch=x64
# (Stated, not defaulted: this file's fixture heredocs carry `# test-meta:`
# lines of their own, and a whole-file reader would take the first of them
# for this file's -- docs/AXL-Test-Runner-Port-Design.md §6 S3.)
# test-select-characterise-selftest.sh -- CHARACTERISATION of
# scripts/which-gates.sh and scripts/affected-tests.py: what they do TODAY
# wherever no other test pins it (docs/AXL-Test-Runner-Port-Design.md §7 P0;
# the list is docs/AXL-Test-Runner-Inventory-select-report.md §5.2).
# selftest-schedule: (parallel) -- host-only: stub repos, stub trees, a fake
# ctest; it reads no build tree and boots nothing.
#
# These pin CURRENT behaviour, not intended behaviour. The port
# (`axltest.runner` select) must reproduce every line; a fix is its own
# later commit. Each §6 item (S1-S8) is marked `# §6 S<n>: current
# behaviour; P6 fixes it` -- P6 inverts that check as the fix's RED.
#
# Not duplicated here (already pinned): test-affected-tests.sh,
# test-affected-frontends*.sh, test-gate-scoping-selftest.sh.
#
# HOW which-gates IS RUN OFF THE REAL TREE. It `cd`s to `$(dirname $0)/..`,
# so a stub repo holds a SYMLINK to the real scripts/which-gates.sh (and to
# the real lib/discover.sh and gate registration it reads); the stub repo is
# then its root. Two seams are stubbed in the stub repo: scripts/axl-cmake-pin.sh
# (no download; a forced failure for the `no pinned ctest` reason) and
# scripts/symbol-estimate.py (its exit status and output). A fake `ctest` on
# PATH stands for the tree listing. When the port replaces which-gates.sh with
# a shim, `stub_wg_repo` is the one place that must link what the shim needs.
#
# affected-tests runs as the real script with --root on a fixture repo, as
# test-affected-tests.sh does.
#
# Usage: ./test/integration/test-select-characterise-selftest.sh

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -uo pipefail
# which-gates sorts with sort(1), so its ORDER is the caller's collation
# (pinned once below, under en_US.UTF-8); every other check runs in C.
export LC_ALL=C

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
AT="$PROJECT_DIR/scripts/affected-tests.py"
IM="$PROJECT_DIR/scripts/image-manifest.py"

WORK="$(mktemp -d -t axl-select-char.XXXXXXXX)"
axl_trap_exit 'chmod -R u+rwX "$WORK" 2>/dev/null; rm -rf "$WORK"'

PASS=0
FAIL=0
check() {   # check NAME GOT WANT
    if [[ "$2" == "$3" ]]; then
        echo "  PASS: $1"; PASS=$((PASS + 1))
    else
        echo "  FAIL: $1"; echo "    got:"; sed 's/^/      |/' <<< "$2"
        echo "    want:"; sed 's/^/      |/' <<< "$3"; FAIL=$((FAIL + 1))
    fi
}

gitc() {   # gitc REPO ARGS... -- a commit-capable git in REPO
    git -C "$1" -c user.email=t@t -c user.name=t "${@:2}"
}

# --- a fake ctest: logs how it was called and with what environment --------
# Two copies, told apart by WHO: the one on PATH (`path`) and the one a
# tree's CMakeCache.txt names (`tree`) -- which one a lister runs is S4.
FAKE_CT_LOG="$WORK/ctest.log"; export FAKE_CT_LOG
make_fake_ctest() {   # make_fake_ctest DIR WHO
    mkdir -p "$1"
    cat > "$1/ctest" <<EOF
#!/bin/bash
a=""; prev=""
for x in "\$@"; do
    if [[ "\$prev" == --output-junit ]]; then a+=" <junit>"; else a+=" \$x"; fi
    prev="\$x"
done
printf '%s:%s | AXL_IT_POOL=%s AXL_IT_DIR=%s AXL_PYTEST_DIR=%s RUN_PROJECT_DIR=%s\n' \\
    "$2" "\$a" "\${AXL_IT_POOL-<unset>}" "\${AXL_IT_DIR-<unset>}" \\
    "\${AXL_PYTEST_DIR-<unset>}" "\${RUN_PROJECT_DIR-<unset>}" >> "\$FAKE_CT_LOG"
[[ -n "\${FAKE_CT_ERR:-}" ]] && echo "\$FAKE_CT_ERR" >&2
[[ -n "\${FAKE_CT_JSON:-}" ]] && cat "\$FAKE_CT_JSON"
exit "\${FAKE_CT_RC:-0}"
EOF
    chmod +x "$1/ctest"
}
FAKEBIN="$WORK/bin"; make_fake_ctest "$FAKEBIN" path
TREECT="$WORK/treectest"; make_fake_ctest "$TREECT" tree

# listing OUT NAME|LABEL,LABEL... -- a ctest json-v1 listing of those tests.
listing() {
    local out="$1"; shift
    jq -n '{kind: "ctestInfo", tests: ($ARGS.positional | map(split("|")
           | {name: .[0], properties: [{name: "LABELS", value: (.[1] | split(","))}]}))}' \
       --args "$@" > "$out"
}

# =============================================================================
# which-gates.sh
# =============================================================================
W="$WORK/wg"
stub_wg_repo() {
    mkdir -p "$W/scripts" "$W/test/integration/lib" "$W/cmake" "$W/docs/sphinx" \
             "$W/src/loop" "$W/src/data" "$W/src/backend/native" "$W/src/util" \
             "$W/include/uefi" "$W/include/axl" "$W/test/loop" "$W/test/pool" "$W/tools" \
             "$W/.github/workflows" "$W/test/cover"
    ln -s "$PROJECT_DIR/scripts/which-gates.sh" "$W/scripts/which-gates.sh"
    ln -s "$PROJECT_DIR/test/integration/lib/discover.sh" "$W/test/integration/lib/discover.sh"
    ln -s "$PROJECT_DIR/cmake/AxlIntegrationTests.cmake.in" "$W/cmake/AxlIntegrationTests.cmake.in"
    # The pin: no download here; WG_PIN_FAIL makes it fail as a failed
    # install does (stderr, last line the reason).
    cat > "$W/scripts/axl-cmake-pin.sh" <<'EOF'
axl_use_pinned_cmake() {
    if [[ -n "${WG_PIN_FAIL:-}" ]]; then
        printf 'axl: an earlier line\n%s\n' "$WG_PIN_FAIL" >&2
        return 1
    fi
    return 0
}
EOF
    # The estimate: lib/stub-symbol-estimate.py (its argv logged, its output
    # and exit status chosen).
    ln -s "$PROJECT_DIR/test/integration/lib/stub-symbol-estimate.py" "$W/scripts/symbol-estimate.py"
}
stub_wg_repo
export WG_EST_LOG="$WORK/est.log"
for f in src/loop/axl-loop.c src/backend/native/axl-backend-native-event.c \
         src/backend/native/axl-backend-native.c src/backend/axl-backend.h \
         include/uefi/axl-uefi-extra.h src/util/axl-time.c test/loop/axl-test-loop.c \
         test/axl-test.h src/data/axl-stub.c include/axl/axl-stub.h tools/stubtool.c \
         test/integration/fixture.c test/integration/fixture.cpp test/integration/fixture.h \
         test/integration/test-foo.sh test/integration/lib/run-one.sh \
         test/integration/common-test.sh test/pool/classes.toml scripts/lint.sh \
         scripts/tool.sh VERSION CHANGELOG.md .github/workflows/ci.yml docs/notes.md \
         scripts/common-thing.sh scripts/twelve-thing.sh \
         test/axltest/__init__.py test/axltest/meta.py \
         test/axltest/runner/verify.py \
         test/axltest/runner/select/gates.py scripts/axltest \
         scripts/verify.sh scripts/which-gates-stub.sh scripts/affected-tests.py \
         scripts/ctest-report.py test/integration/run-integration.sh; do
    mkdir -p "$(dirname "$W/$f")"
    printf 'stub\n' > "$W/$f"
done
printf 'build/\n' > "$W/.gitignore"
# Two discoverable tests, so the prose's suite count is a known number.
printf '# stub\n' > "$W/test/integration/test-a.sh"
printf '# stub\n' > "$W/test/integration/test-b.sh"
gitc "$W" init -q && gitc "$W" add -A && gitc "$W" commit -q -m base
WBASE=$(gitc "$W" rev-parse HEAD)

wg() { (cd "$WORK" && PATH="$FAKEBIN:$PATH" "$W/scripts/which-gates.sh" "$@" 2>&1); }
UNCONF="unlisted=X64 (build/x64-debug is not configured)
unlisted=AARCH64 (build/aa64-debug is not configured)"

echo "=== which-gates: qloop routing ==="
# Every path of the want_qloop arm, alone: the code jobs plus qloop. The
# src/ ones reach the tree listing (unlisted=, the stub trees unconfigured).
for f in src/loop/axl-loop.c src/backend/native/axl-backend-native-event.c \
         src/backend/native/axl-backend-native.c src/backend/axl-backend.h src/util/axl-time.c; do
    check "qloop: $f routes the code jobs plus qloop" "$(wg --porcelain --files "$f")" \
"jobs=x64,aa64,lint,gates,imggates,qloop
$UNCONF"
done
for f in include/uefi/axl-uefi-extra.h test/loop/axl-test-loop.c test/axl-test.h; do
    check "qloop: $f routes the code jobs plus qloop (no listing: not a reach path)" \
        "$(wg --porcelain --files "$f")" "jobs=x64,aa64,lint,gates,imggates,qloop"
done
check "qloop control: a src/ file outside the loop routes the code jobs, no qloop" \
    "$(wg --porcelain --files src/data/axl-stub.c)" \
"jobs=x64,aa64,lint,gates,imggates
$UNCONF"
check "qloop with a public header: every job (the code-and-docs branch decides)" \
    "$(wg --porcelain --files src/loop/axl-loop.c include/axl/axl-stub.h)" \
"jobs=x64,aa64,lint,gates,imggates,qloop,docs
$UNCONF"
WG_EST_RC=0 WG_EST_OUT="1 unit binary" wg --files src/loop/axl-loop.c > "$WORK/q.txt"
check "qloop prose: the narrower verify line names qloop" \
    "$(sed -n '/--only=/,/Sphinx cannot/p' "$WORK/q.txt")" \
"    ./scripts/verify.sh --only=x64,aa64,lint,gates,imggates,qloop
                                   # every job but docs: Doxygen reads only
                                   # include/axl/*.h and src/*/README.md,
                                   # so Sphinx cannot see this change"

echo "=== which-gates: the estimate's three renderings, X64 tree only ==="
: > "$WG_EST_LOG"
out=$(WG_EST_RC=0 WG_EST_OUT="2 unit binaries, 3 tests" wg --files src/data/axl-stub.c tools/stubtool.c)
check "estimate (no build): the full prose of a source change" "$out" \
"which-gates — 2 file(s) changed

    src/data/axl-stub.c
    tools/stubtool.c

RUN:
    ./scripts/verify.sh --affected    # THE ONE COMMAND: the units, integration
                                      # and pytest tests and gates the change
                                      # reaches, both arches. Narrower looks:
    ./scripts/verify.sh --only=x64,aa64,lint,gates,imggates
                                   # every job but docs: Doxygen reads only
                                   # include/axl/*.h and src/*/README.md,
                                   # so Sphinx cannot see this change
    # (verify.sh --affected judges this change by image bytes against HEAD,
    # after building both trees)
    # estimate (no build): 2 unit binaries, 3 tests
    # CANNOT NAME the CTest tests on a tree that did not list -- not 'none':
    #   X64 (build/x64-debug is not configured)
    #   AARCH64 (build/aa64-debug is not configured)

DO NOT:
    ./scripts/build-docs.sh       # runs INSIDE verify.sh (the docs job) — Sphinx twice

Pre-push: ./scripts/verify.sh --affected=@{upstream}   (everything not pushed)"
check "the estimate is asked of build/x64-debug only, with every source path" \
    "$(cat "$WG_EST_LOG")" "--tree build/x64-debug src/data/axl-stub.c tools/stubtool.c"
out=$(WG_EST_RC=5 WG_EST_OUT=$'Traceback: boom\nValueError: bad' wg --files src/data/axl-stub.c)
check "estimate FAILED: the exit status named, every line indented" \
    "$(sed -n '/estimate/,/CANNOT NAME/p' <<< "$out")" \
"    # estimate FAILED (scripts/symbol-estimate.py exit 5):
    #   Traceback: boom
    #   ValueError: bad
    # CANNOT NAME the CTest tests on a tree that did not list -- not 'none':"
# §6 13 (not an S item): "against HEAD" even when a base ref was given.
printf 'edit\n' >> "$W/src/data/axl-stub.c"
out=$(WG_EST_RC=0 WG_EST_OUT=x wg "$WBASE")
check "the image-bytes note says 'against HEAD' for an explicit base too" \
    "$(grep -c '^    # (verify.sh --affected judges this change by image bytes against HEAD,$' <<< "$out")" "1"
gitc "$W" checkout -q -- src/data/axl-stub.c

echo "=== which-gates: the removed-strings CHECK block ==="
# A shell script whose diff removes quoted strings. The regex takes a quote,
# a letter, then 6+ of [A-Za-z0-9 :._/+-] and a quote; `sort -u | head -8`.
# A removed line whose text starts `--` reads `---` in the diff and is dropped
# as if it were a file header.
cat > "$W/scripts/tool.sh" <<'EOF'
echo "alpha message one"
echo "bravo message two"
echo "charlie message three"
echo "delta message four"
echo "echo message five"
echo "foxtrot message six"
echo "golf message seven"
echo "hotel message eight"
echo "india message nine"
echo "short"
echo "1 starts with a digit"
echo "has,a comma inside"
-- "dashed line string here"
echo "kept message stays"
EOF
gitc "$W" add -A && gitc "$W" commit -q -m strings
WSTR=$(gitc "$W" rev-parse HEAD)
printf 'echo "kept message stays"\necho "added message new"\n' > "$W/scripts/tool.sh"
CHECK_BLOCK="CHECK — your diff REMOVES these strings. Output text is an interface:
a test in an unrelated file may exact-match one (that is how
test-install-lifecycle.sh:546 broke). grep before you scope a suite out:
    \"alpha message one\"
    \"bravo message two\"
    \"charlie message three\"
    \"delta message four\"
    \"echo message five\"
    \"foxtrot message six\"
    \"golf message seven\"
    \"hotel message eight\"
    grep -rn <string> test/ scripts/ .github/"
TOOL_PROSE="which-gates — 1 file(s) changed

    scripts/tool.sh

RUN:
    ./scripts/verify.sh --affected    # THE ONE COMMAND: the units, integration
                                      # and pytest tests and gates the change
                                      # reaches, both arches. Narrower looks:
    (nothing matched — say so rather than running everything by reflex,
     and if that is wrong, the classifier above is what to fix)

DO NOT:
    ./scripts/build-docs.sh       # runs INSIDE verify.sh (the docs job) — Sphinx twice
    ./test/integration/run-integration.sh   # full suite: 3 tests. Only when verify.sh --affected selects everything, a release, or Mike asks.

$CHECK_BLOCK

Pre-push: ./scripts/verify.sh --affected=@{upstream}   (everything not pushed)"
check "the working-tree diff: the first 8 removed strings, sorted, then the footer" \
    "$(wg)" "$TOOL_PROSE"
gitc "$W" add scripts/tool.sh
check "a STAGED-only removal reads the same (diff HEAD and diff --cached, deduplicated)" \
    "$(wg)" "$TOOL_PROSE"
gitc "$W" commit -q -m removed
WREM=$(gitc "$W" rev-parse HEAD)
check "one ref: the diff against it" "$(wg "$WSTR")" "$TOOL_PROSE"
check "two refs: the diff between them" "$(wg "$WSTR" "$WREM")" "$TOOL_PROSE"
check "control: the reverse range removes only what the edit added" \
    "$(wg "$WREM" "$WSTR" | sed -n '/^CHECK/,/grep -rn/p')" \
"CHECK — your diff REMOVES these strings. Output text is an interface:
a test in an unrelated file may exact-match one (that is how
test-install-lifecycle.sh:546 broke). grep before you scope a suite out:
    \"added message new\"
    grep -rn <string> test/ scripts/ .github/"
gitc "$W" reset -q --hard "$WSTR"
printf 'echo "kept message stays"\n' > "$W/scripts/tool.sh"
check "--files: no diff to read, so no CHECK block (the working tree is dirty)" \
    "$(wg --files scripts/tool.sh | grep -c '^CHECK')" "0"
gitc "$W" checkout -q -- scripts/tool.sh
# §6 14 (not an S item): an integration test's removed strings are not checked.
printf 'echo "integration message gone"\n' > "$W/test/integration/test-foo.sh"
gitc "$W" add -A && gitc "$W" commit -q -m it
printf '# emptied\n' > "$W/test/integration/test-foo.sh"
check "a test/integration/*.sh diff gets no CHECK block (neither changed_shell nor changed_c)" \
    "$(wg | grep -c '^CHECK')" "0"
gitc "$W" checkout -q -- test/integration/test-foo.sh

echo "=== which-gates: footers, the .md nothing-text, the not-in-worktree warning ==="
check "a release file and a workflow: the .md nothing-text and both footer notes" \
    "$(wg --files CHANGELOG.md .github/workflows/ci.yml)" \
"which-gates — 2 file(s) changed

    .github/workflows/ci.yml
    CHANGELOG.md

RUN:
    ./scripts/verify.sh --affected    # THE ONE COMMAND: the units, integration
                                      # and pytest tests and gates the change
                                      # reaches, both arches. Narrower looks:
    (nothing — no docs/sphinx/*.rst includes this file, so the docs
     job cannot see it and --only=docs would run Sphinx over content
     it does not read. NOTE what it DOES include: the root README.md,
     src/*/README.md, and twelve docs/*.md such as AXL-Design.md and
     ROADMAP.md — those DO get --only=docs, and this line is not about
     them. Read yours yourself; that is the only review prose gets.)

DO NOT:
    ./scripts/build-docs.sh       # runs INSIDE verify.sh (the docs job) — Sphinx twice
    ./test/integration/run-integration.sh   # full suite: 3 tests. Only when verify.sh --affected selects everything, a release, or Mike asks.

Pre-push: ./scripts/verify.sh --affected=@{upstream}   (everything not pushed)
Release cut: add --no-cache. See docs/RELEASING.md.
NOTE: you changed a workflow — it only runs on push/tag, so a local gate cannot see it."
check "VERSION alone: the release footer, and '(nothing matched'" \
    "$(wg --files VERSION | sed -n '9,10p;16,17p')" \
"    (nothing matched — say so rather than running everything by reflex,
     and if that is wrong, the classifier above is what to fix)
Pre-push: ./scripts/verify.sh --affected=@{upstream}   (everything not pushed)
Release cut: add --no-cache. See docs/RELEASING.md."
check "a path not in the worktree: the prose WARNING first, and it is still classified" \
    "$(wg --files no/such/file.c | head -n 6)" \
"which-gates: WARNING — not in the worktree (typo?):
    no/such/file.c

which-gates — 1 file(s) changed

    no/such/file.c"

echo "=== which-gates: covering lookup -- the vague ceiling and the .md comment filter ==="
for i in $(seq 1 13); do printf 'bash "$PROJECT_DIR/scripts/common-thing.sh"\n' > "$W/test/cover/t$i.sh"; done
for i in $(seq 1 12); do printf 'bash "$PROJECT_DIR/scripts/twelve-thing.sh"\n' > "$W/test/cover/u$i.sh"; done
check "13 naming tests: vague=, not cover= (the ceiling is > 12); a vague path asks no listing" \
    "$(wg --porcelain --files scripts/common-thing.sh)" \
"jobs=gates
vague=scripts/common-thing.sh (13)"
check "12 naming tests: every one is cover=" \
    "$(wg --porcelain --files scripts/twelve-thing.sh)" \
"jobs=gates
$(for i in $(seq 1 12); do echo "cover=test/cover/u$i.sh"; done | LC_ALL=C sort)
$UNCONF"
check "the CANNOT ATTRIBUTE prose" \
    "$(wg --files scripts/common-thing.sh | sed -n '/CANNOT ATTRIBUTE/,/common-thing.sh (13)/p')" \
"    # CANNOT ATTRIBUTE a covering test for these — the name is too common
    # to grep for, and a list that broad would not be coverage. Find the
    # real consumer by grepping the SYMBOL or STRING you changed:
    #   scripts/common-thing.sh (13)"
rm -f "$W"/test/cover/*.sh
printf '# see docs/notes.md for why\n' > "$W/test/cover/comment.sh"
printf 'grep -q x "$PROJECT_DIR/docs/notes.md"\n' > "$W/test/cover/reads.sh"
printf '  # indented comment: notes.md\n' > "$W/test/cover/base-comment.sh"
check ".md: a mention only in a comment is not coverage; a command line is" \
    "$(wg --porcelain --files docs/notes.md)" \
"jobs=
cover=test/cover/reads.sh
$UNCONF"
rm -f "$W"/test/cover/*.sh

# The prose's path list and the cover= lines are sort(1)'s order: the
# caller's collation. Under en_US.UTF-8 a leading '.' is ignored.
if grep -qix 'en_US.utf8' <<< "$(locale -a 2>/dev/null)"; then   # not `| grep -q`: SIGPIPE under pipefail
    check "the file list's order is the caller's locale (en_US.UTF-8 ignores the dot)" \
        "$(LC_ALL=en_US.UTF-8 wg --files CHANGELOG.md .github/workflows/ci.yml | sed -n '3,4p')" \
"    CHANGELOG.md
    .github/workflows/ci.yml"
else
    check "the en_US.UTF-8 locale this check needs is installed (locale -a)" "absent" "present"
fi

echo "=== which-gates: options, refs, and the gate registration ==="
out=$(wg --bogus); rc=$?
check "an unknown option: exit 2, named" "$out rc=$rc" "which-gates: unknown option --bogus rc=2"
out=$(wg --help); rc=$?
check "--help prints the header comment, # stripped, exit 0 (head)" "$(head -n 3 <<< "$out") rc=$rc" \
"$(awk 'NR>1 && /^#/ { sub(/^# ?/, ""); print; if (++n == 3) exit }' "$PROJECT_DIR/scripts/which-gates.sh") rc=0"
check "--help: as many lines as the header comment" "$(wc -l <<< "$out")" \
    "$(awk 'NR>1 && /^#/ { n++; next } NR>1 { exit } END { print n }' "$PROJECT_DIR/scripts/which-gates.sh")"
check "positional refs are IGNORED under --files (an unresolvable one is not refused)" \
    "$(wg no-such-ref --porcelain --files scripts/lint.sh)" "jobs=lint,gates"
printf 'new\n' > "$W/scripts/check-new.py"
check "one ref: untracked files are part of the change" \
    "$(wg HEAD | sed -n '1,3p')" "which-gates — 1 file(s) changed

    scripts/check-new.py"
check "two refs: untracked files are not" "$(wg HEAD HEAD)" "which-gates: no changes — nothing to gate."
rm -f "$W/scripts/check-new.py"
mv "$W/cmake/AxlIntegrationTests.cmake.in" "$WORK/reg.lnk"; : > "$W/cmake/AxlIntegrationTests.cmake.in"
out=$(cd "$WORK" && PATH="$FAKEBIN:$PATH" "$W/scripts/which-gates.sh" --porcelain --files scripts/tool.sh 2>&1 >/dev/null)
check "an empty gate registration: warned on stderr, not routed as 'no gate'" "$out" \
    "which-gates: WARNING: no _axl_gate call read from cmake/AxlIntegrationTests.cmake.in -- a gate's own files route to nothing"
rm -f "$W/cmake/AxlIntegrationTests.cmake.in"; mv "$WORK/reg.lnk" "$W/cmake/AxlIntegrationTests.cmake.in"
check "control: the real registration gives no warning" \
    "$(cd "$WORK" && PATH="$FAKEBIN:$PATH" "$W/scripts/which-gates.sh" --porcelain --files scripts/tool.sh 2>&1 >/dev/null)" ""

echo "=== which-gates: change-set handling -- renames, deletions, additions ==="
gitc "$W" reset -q --hard "$WBASE"
# §6 S5 (fixed): --no-renames, as affected-tests reads the change: a rename
# is its old path deleted and its new one added, so a gate-routed file moved
# away still routes its gate.
gitc "$W" mv scripts/lint.sh docs/lint-moved.sh
check "S5: a staged rename lists the old path and the new" "$(wg | sed -n '1,4p')" \
"which-gates — 2 file(s) changed

    docs/lint-moved.sh
    scripts/lint.sh"
check "S5: ...so the lint gate the old path routed is run" "$(wg --porcelain)" "jobs=lint,gates"
gitc "$W" commit -q -m moved
check "S5: ...between two commits too" "$(wg --porcelain HEAD~1 HEAD)" "jobs=lint,gates"
check "S5: ...and against one" "$(wg --porcelain HEAD~1)" "jobs=lint,gates"
gitc "$W" reset -q --hard "$WBASE"
gitc "$W" rm -q scripts/lint.sh
check "a deletion is listed, and routes by its path" "$(wg --porcelain)" "jobs=lint,gates"
gitc "$W" reset -q --hard "$WBASE"
printf 'new\n' > "$W/scripts/check-new.py"; gitc "$W" add scripts/check-new.py
check "a staged addition routes by its path" "$(wg --porcelain)" "jobs=lint,gates"
gitc "$W" reset -q --hard "$WBASE"

echo "=== which-gates: test infrastructure routes no job (§6 S1); the gates that read it (§6 S2) ==="
# §6 S1 (fixed): a fixture source routes lint, which lints
# test/integration/*.c (and the gates lint routes with it); its image is
# judged by bytes, so it is not harness.
for f in test/integration/fixture.c test/integration/fixture.cpp test/integration/fixture.h; do
    check "S1: $f routes lint" "$(wg --porcelain --files "$f")" "jobs=lint,gates"
done
# §6 S2 (fixed): the gates that READ test scripts (check-test-meta, -inputs,
# -exit-trap, -pipefail-sigpipe, -test-est; check-size-gate-paths, an
# artifact gate, reads their size-gate-paths=) run for them. Against the
# REAL gate registration.
for f in test/integration/test-foo.sh test/integration/lib/run-one.sh \
         test/integration/common-test.sh test/pool/classes.toml; do
    check "S2: $f routes the gates" "$(wg --porcelain --files "$f")" "jobs=gates,imggates"
done
# §6 S2, extended: the RUNNER -- axltest.runner, the package __init__ every
# import of it runs, the test-meta parser it reads, and the shims that exec
# it -- runs every job verify runs, so a change to it routes every job: it
# moved out of scripts/ in the port and must not lose the routing a harness
# change has (it once routed nothing: `jobs=`, and verify --affected ran no
# lint, gate or qloop for a runner change).
for f in test/axltest/runner/verify.py \
         test/axltest/runner/select/gates.py \
         test/axltest/__init__.py test/axltest/meta.py; do
    check "S2: the runner's $f routes every job" "$(wg --porcelain --files "$f")" \
"jobs=x64,aa64,lint,gates,imggates,qloop,docs
$UNCONF"
done
for f in scripts/axltest scripts/verify.sh scripts/which-gates.sh scripts/affected-tests.py scripts/ctest-report.py \
         test/integration/run-integration.sh; do
    check "S2: the runner's shim $f routes every job" "$(wg --porcelain --files "$f")" \
        "jobs=x64,aa64,lint,gates,imggates,qloop,docs"
done
# ...and the selector's own readers (the review's M1): they decide what is
# selected as the runner does.
for f in scripts/test-images.py scripts/image-manifest.py test/integration/lib/test-cache.sh \
         test/integration/lib/build-products.sh scripts/axl_cache_keys.py scripts/axl_test_inputs.py; do
    check "S2: the selector's reader $f routes every job" \
        "$(wg --porcelain --files "$f" | grep '^jobs=')" "jobs=x64,aa64,lint,gates,imggates,qloop,docs"
done
check "S2 control: a scripts/ shell file that is no shim of the runner is not routed as one" \
    "$(wg --porcelain --files scripts/which-gates-stub.sh)" "jobs=gates"
# EVERY shell file routes the gates job (Mike, 2026-12-01): check-exit-trap
# and check-pipefail-sigpipe read every tracked file that is shell -- named
# *.sh, or with a #! line that runs bash or sh (axl_shell_lex.is_shell, the
# gates' own predicate, asked). And every .py: check-py-shebang reads every
# tracked .py.
printf '#!/bin/bash\necho\n' > "$W/scripts/extless-tool"
printf 'not shell\n' > "$W/scripts/data-file"
printf 'print(1)\n' > "$W/docs/helper.py"
for f in scripts/tool.sh scripts/extless-tool docs/helper.py; do
    check "every shell or Python file routes the gates job: $f" \
        "$(wg --porcelain --files "$f" | grep '^jobs=')" "jobs=gates"
done
check "control: a file that is neither routes nothing" \
    "$(wg --porcelain --files scripts/data-file | grep '^jobs=')" "jobs="
rm -f "$W/scripts/extless-tool" "$W/scripts/data-file" "$W/docs/helper.py"

echo "=== which-gates: the tree listing -- its unlisted= reasons (§6 S4) ==="
mkdir -p "$W/build/x64-debug" "$W/build/aa64-debug"
: > "$W/build/x64-debug/CTestTestfile.cmake"; : > "$W/build/aa64-debug/CTestTestfile.cmake"
# Each tree names the ctest that configured it (the `tree` fake): the one a
# listing runs (§6 S4), never the PATH's.
for t in x64 aa64; do
    printf 'CMAKE_CTEST_COMMAND:INTERNAL=%s\n' "$TREECT/ctest" > "$W/build/$t-debug/CMakeCache.txt"
done
listing "$WORK/wg-listing.json" "integration.test-a|integration" \
    "pytest.tools/test_t.py::test_cat|pytest,case,tool:stubtool" "pytest.unavailable|pytest"
: > "$FAKE_CT_LOG"
out=$(FAKE_CT_JSON="$WORK/wg-listing.json" AXL_IT_POOL=auto AXL_IT_DIR=/stub/it \
      AXL_PYTEST_DIR=/stub/py RUN_PROJECT_DIR=/stub/run wg --porcelain --files tools/stubtool.c)
check "a tool change: its case node, and pytest.unavailable whenever a pytest test is reachable" "$out" \
"jobs=x64,aa64,lint,gates,imggates
ctest=X64:pytest.tools/test_t.py::test_cat
ctest=X64:pytest.unavailable
ctest=AARCH64:pytest.tools/test_t.py::test_cat
ctest=AARCH64:pytest.unavailable"
# §6 S4 (fixed): ONE lister -- the TREE's ctest (its CMakeCache.txt's, not
# the PATH's), the pool off, the stub dirs stripped; its own JUnit file.
check "S4: which-gates lists with the tree's ctest, AXL_IT_POOL=off, three variables stripped" \
    "$(cat "$FAKE_CT_LOG")" \
"tree: --test-dir build/x64-debug -N --show-only=json-v1 --output-junit <junit> | AXL_IT_POOL=off AXL_IT_DIR=<unset> AXL_PYTEST_DIR=<unset> RUN_PROJECT_DIR=<unset>
tree: --test-dir build/aa64-debug -N --show-only=json-v1 --output-junit <junit> | AXL_IT_POOL=off AXL_IT_DIR=<unset> AXL_PYTEST_DIR=<unset> RUN_PROJECT_DIR=<unset>"
mv "$W/build/aa64-debug/CMakeCache.txt" "$WORK/aa64-cache.keep"
check "S4: a tree whose CMakeCache.txt names no ctest is unlisted, said" \
    "$(FAKE_CT_JSON="$WORK/wg-listing.json" wg --porcelain --files tools/stubtool.c | grep '^unlisted=')" \
    "unlisted=AARCH64 (build/aa64-debug names no ctest: its CMakeCache.txt has no CMAKE_CTEST_COMMAND)"
mv "$WORK/aa64-cache.keep" "$W/build/aa64-debug/CMakeCache.txt"
check "control: a path no pytest test reaches names no pytest.unavailable" \
    "$(FAKE_CT_JSON="$WORK/wg-listing.json" wg --porcelain --files test/axl-test.h)" \
    "jobs=x64,aa64,lint,gates,imggates,qloop"
out=$(FAKE_CT_RC=7 wg --porcelain --files tools/stubtool.c)
check "unlisted=: ctest -N failed, its exit named" "$out" \
"jobs=x64,aa64,lint,gates,imggates
unlisted=X64 (ctest -N on build/x64-debug failed, exit 7)
unlisted=AARCH64 (ctest -N on build/aa64-debug failed, exit 7)"
listing "$WORK/wg-dfail.json" "integration.test-a|integration" "pytest.discovery-failed|integration,pytest"
out=$(FAKE_CT_JSON="$WORK/wg-dfail.json" wg --porcelain --files tools/stubtool.c)
check "unlisted=: a failed pytest registration, for a path that can reach pytest" "$out" \
"jobs=x64,aa64,lint,gates,imggates
unlisted=X64 (its pytest registration failed: pytest.discovery-failed)
unlisted=AARCH64 (its pytest registration failed: pytest.discovery-failed)"
printf 'bash "$PROJECT_DIR/scripts/lint.sh"\n' > "$W/test/cover/names-lint.sh"
check "control: a failed pytest registration is not unlisted= for a path that cannot reach pytest" \
    "$(FAKE_CT_JSON="$WORK/wg-dfail.json" wg --porcelain --files scripts/lint.sh)" \
"jobs=lint,gates
cover=test/cover/names-lint.sh"
rm -f "$W/test/cover/names-lint.sh"
out=$(WG_PIN_FAIL="axl: refusing to go on without it" wg --porcelain --files tools/stubtool.c)
check "unlisted=: no pinned ctest, its last stderr line named, both arches" "$out" \
"jobs=x64,aa64,lint,gates,imggates
unlisted=X64 (no pinned ctest: axl: refusing to go on without it)
unlisted=AARCH64 (no pinned ctest: axl: refusing to go on without it)"
mkdir -p "$WORK/notmp"; rmdir "$WORK/notmp"
out=$(cd "$WORK" && TMPDIR="$WORK/notmp" PATH="$FAKEBIN:$PATH" FAKE_CT_JSON="$WORK/wg-listing.json" \
      "$W/scripts/which-gates.sh" --porcelain --files tools/stubtool.c 2>/dev/null)
check "unlisted=: mktemp failed" "$out" \
"jobs=x64,aa64,lint,gates,imggates
unlisted=X64 (mktemp failed)
unlisted=AARCH64 (mktemp failed)"
rm -rf "$W/build"

# =============================================================================
# affected-tests.py
# =============================================================================
R="$WORK/repo"; I="$R/test/integration"; T="$WORK/tree"
mkdir -p "$I/lib" "$I/fixtures" "$I/data" "$R/scripts" "$R/src" "$R/test/pool" "$R/test/mem" \
         "$R/test/fuzz" "$R/deps/lib" "$R/sdk/examples" "$R/test/axltest" "$R/test/tools" "$T/tools"
printf 'build/\n' > "$R/.gitignore"
printf 'echo qemu\n' > "$R/scripts/run-qemu.sh"
printf '# keep\n' > "$R/test/pool/classes.toml"
printf 'int a(void){return 0;}\n' > "$R/src/a.c"
printf 'int u;\n' > "$R/test/mem/axl-test-u.c"
printf 'int f;\n' > "$R/test/fuzz/f.c"
printf '# deps\n' > "$R/deps/lib/CMakeLists.txt"
printf '# example\n' > "$R/sdk/examples/CMakeLists.txt"
printf '# common\n' > "$I/common-test.sh"
printf '# keep\n' > "$I/lib/keep.sh"
printf 'int fx;\n' > "$I/fixture.c"; printf 'int fxx;\n' > "$I/fixture.cpp"; printf '#pragma once\n' > "$I/fixture.h"
printf '{a: 1}\n' > "$I/fixtures/f.json5"; printf '{d: 1}\n' > "$I/data/d.json5"
printf '# unit runner\n' > "$I/test-axl.sh"
printf '# test-meta: arch=x64 needs= est=1 local-only=0\ntest_add_efi "$TEST_BUILD_DIR/AxlTestNet.efi"\n' > "$I/test-net.sh"
printf '# test-meta: arch=x64 needs= est=1 local-only=0\ntest_use_nsh\ncc "$SCRIPT_DIR/fixture.cpp"\n' > "$I/test-nsh.sh"
printf 'echo hi\n' > "$I/test-nsh.nsh"
printf '# test-meta: arch=none needs= est=1 local-only=0\n"$PROJECT_DIR/scripts/install.sh" --prefix x\n' > "$I/test-sdk.sh"
# S3: a ghost guest= in a heredoc (fixture text) -- the header has none.
cat > "$I/test-ghost.sh" <<'EOF'
# test-meta: arch=x64 needs= est=1 local-only=0
cat > "$TEST_TMPDIR/inner.sh" <<'INNER'
# test-meta: arch=x64 guest=plain
INNER
EOF
# S3: no arch= at all (discovery: x64) next to an explicit arch=x64; neither
# has an observed record.
printf '# test-meta: needs= est=1 local-only=0\necho noarch\n' > "$I/test-noarch.sh"
printf '# test-meta: arch=x64 needs= est=1 local-only=0\necho witharch\n' > "$I/test-witharch.sh"
printf '# plugin\n' > "$R/test/axltest/stubmod.py"
printf '# meta\n' > "$R/test/axltest/meta.py"
mkdir -p "$R/test/axltest/runner"; printf '# runner\n' > "$R/test/axltest/runner/r.py"
printf 'def test_t(): pass\n' > "$R/test/tools/test_t.py"
gitc "$R" init -q && gitc "$R" add -A && gitc "$R" commit -q -m base
base=$(gitc "$R" rev-parse HEAD)
btree=$(gitc "$R" rev-parse 'HEAD^{tree}')

O="$WORK/observed"; mkdir -p "$O"
for t in test-net test-nsh test-sdk test-ghost; do
    for a in X64 AARCH64; do
        printf '# script %s\n' "$(sha256sum "$I/$t.sh" | cut -d' ' -f1)" > "$O/$t.sh@$a.txt"
    done
done
printf 'AxlTestNet.efi\n' >> "$O/test-net.sh@X64.txt"

L="$WORK/at-listing.json"
listing "$L" "integration.prep|prep" \
    "integration.test-net|integration" "integration.test-nsh|integration" \
    "integration.test-sdk|integration" "integration.test-ghost|integration" \
    "integration.test-noarch|integration" "integration.test-witharch|integration" \
    "unit.AxlTestNet|unit" "unit-mp.AxlTestNet|unit" "unit.AxlTestData|unit" \
    "pytest.tools/test_t.py|integration,pytest,bundle" "pytest.unavailable|pytest"

printf '%s\n' AxlTestNet.efi AxlTestData.efi tools/agent.efi tools/cat.efi > "$T/axl-images.txt"
printf 'net-1' > "$T/AxlTestNet.efi"; printf 'data-1' > "$T/AxlTestData.efi"
printf 'agent-1' > "$T/tools/agent.efi"; printf 'cat-1' > "$T/tools/cat.efi"
mkdir -p "$T/.image-manifests"
python3 "$IM" snapshot --tree "$T" --out "$T/.image-manifests/$btree.txt"

sel() { python3 "$AT" --no-build --tree "$T" --root "$R" --observed "$O" --listing "$L" \
            --arch "${ARCH:-X64}" --base "$base" "$@" 2>&1; }
selc() { sel --format=ctest "$@"; }
reset_repo() { gitc "$R" reset -q --hard "$base" && gitc "$R" clean -qfd; }

ALL_LEGACY="unit AxlTestData
unit AxlTestNet
test test-ghost.sh
test test-net.sh
test test-noarch.sh
test test-nsh.sh
test test-sdk.sh
test test-witharch.sh"
everything() {   # everything WHY -- the legacy -v output when the harness changed
    while IFS= read -r l; do printf '%s\n  because harness: %s\n' "$l" "$1"; done <<< "$ALL_LEGACY"
}

echo "=== affected-tests: unit-mp and pytest.unavailable (--format=ctest) ==="
printf 'net-2' > "$T/AxlTestNet.efi"
check "a unit's image changed: unit.<App> AND its unit-mp.<App> when listed" "$(selc -v)" \
"integration.test-net
  because image: AxlTestNet.efi
integration.test-noarch
  because unknown (no observed run of this script): images changed
integration.test-witharch
  because unknown (no observed run of this script): images changed
unit-mp.AxlTestNet
  because image: AxlTestNet.efi
unit.AxlTestNet
  because image: AxlTestNet.efi"
printf 'net-1' > "$T/AxlTestNet.efi"
printf 'data-2' > "$T/AxlTestData.efi"
check "control: a unit with no unit-mp.<App> registered gets none" \
    "$(selc | grep '^unit')" "unit.AxlTestData"
printf 'data-1' > "$T/AxlTestData.efi"
printf '# edited\n' >> "$R/test/tools/test_t.py"
check "a pytest test file changed: pytest.unavailable, said so, and the file's bundle" "$(selc -v)" \
"pytest.tools/test_t.py
  because input: test/tools/test_t.py
pytest.unavailable
  because a pytest test file changed"
reset_repo
# A pytest case that reads the staged SDK (sdk(): CTest label sdk) is selected
# by what can break installing or consuming the SDK, as an @sdk bash test is
# -- a packaging edit changes no image, so no record could select it.
L3="$WORK/at-listing-sdk.json"
listing "$L3" "integration.prep|prep" "integration.test-sdk|integration" \
    "pytest.tools/test_t.py|integration,pytest,bundle" \
    "pytest.tools/test_t.py::test_sdk|pytest,case,sdk" \
    "pytest.tools/test_t.py::test_plain|pytest,case" "pytest.unavailable|pytest"
mkdir -p "$R/packaging"; printf 'x\n' > "$R/packaging/p.txt"
check "an SDK-side change selects a pytest case labelled sdk ('sdk:')" \
    "$(selc -v --listing "$L3" | grep -A1 '^pytest\.tools')" \
"pytest.tools/test_t.py::test_sdk
  because sdk: packaging/p.txt"
reset_repo
# A pytest file that names a checkout file literally (a source it compiles at
# test time with the staged SDK) is selected when that file changes, as a bash
# test that names one is: the file, bundled, since its text cannot say which
# node reads it. A file it does not name selects nothing.
printf 'SRC = "test/integration/fixture.cpp"\n' >> "$R/test/tools/test_t.py"
gitc "$R" commit -qam names
python3 "$IM" snapshot --tree "$T" --out "$T/.image-manifests/$(gitc "$R" rev-parse 'HEAD^{tree}').txt"
printf '/* edited */\n' >> "$I/fixture.cpp"
check "a checkout file a pytest file names literally selects that file ('input:')" \
    "$(selc -v --base HEAD | grep -A1 '^pytest\.tools')" \
"pytest.tools/test_t.py
  because input: test/integration/fixture.cpp"
reset_repo
gitc "$R" commit -qam names --allow-empty
printf 'SRC = "test/integration/fixture.cpp"\n' >> "$R/test/tools/test_t.py"; gitc "$R" commit -qam names
python3 "$IM" snapshot --tree "$T" --out "$T/.image-manifests/$(gitc "$R" rev-parse 'HEAD^{tree}').txt"
printf '/* edited */\n' >> "$I/fixture.c"
check "control: a checkout file it does not name selects it not" \
    "$(selc -v --base HEAD | grep -A1 '^pytest\.tools')" ""
reset_repo
printf '# edited\n' >> "$R/test/axltest/stubmod.py"
check "the pytest framework changed: pytest.unavailable with the framework's reason" \
    "$(selc -v | grep -A1 '^pytest.unavailable')" \
"pytest.unavailable
  because pytest framework: test/axltest/stubmod.py"
reset_repo
printf 'echo q2\n' > "$R/scripts/run-qemu.sh"
check "a harness change: pytest.unavailable with the harness reason" \
    "$(selc -v | grep -A1 '^pytest.unavailable')" \
"pytest.unavailable
  because harness: scripts/run-qemu.sh"
reset_repo

echo "=== affected-tests: the -v reasons not pinned elsewhere ==="
printf '# unit runner, edited\n' > "$I/test-axl.sh"
check "the unit runner changed: every unit, 'unit runner: <path>'" "$(sel -v)" \
"unit AxlTestData
  because unit runner: test/integration/test-axl.sh
unit AxlTestNet
  because unit runner: test/integration/test-axl.sh"
reset_repo

echo "=== affected-tests: change-set handling -- renames, deletions, additions ==="
# §6 S5: current behaviour; P6 fixes it (which-gates is the one changing).
# --no-renames: the old path of a rename is a deletion, so the library's file
# set changed by BOTH names.
gitc "$R" mv src/a.c src/z.c
check "S5: a rename counts its old path (deleted) as well as its new one" "$(sel -v)" \
"test test-sdk.sh
  because sdk: src/a.c"
reset_repo
gitc "$R" rm -q src/a.c
check "a deletion under src/: the file set changed" "$(sel -v)" \
"test test-sdk.sh
  because sdk: src/a.c"
reset_repo
printf 'int b;\n' > "$R/src/b.c"
check "an untracked addition under src/: the file set changed" "$(sel -v)" \
"test test-sdk.sh
  because sdk: src/b.c"
reset_repo
for f in test/mem/axl-test-u.c test/fuzz/f.c; do
    gitc "$R" rm -q "$f"
    check "a DELETED $f: under test/, so harness -- everything" "$(sel -v)" "$(everything "$f")"
    reset_repo
done

echo "=== affected-tests: what else counts as harness ==="
for f in test/integration/fixtures/f.json5 test/integration/data/d.json5 \
         deps/lib/CMakeLists.txt sdk/examples/CMakeLists.txt test/pool/classes.toml; do
    printf '# edited\n' >> "$R/$f"
    check "$f edited: harness -- everything" "$(sel -v)" "$(everything "$f")"
    reset_repo
done
# §6 S1 (fixed): a fixture SOURCE at the top of test/integration is not
# harness: the image built from it is judged by its bytes, and a test that
# compiles it itself names it (an input). Edited, with no image changed and
# no test naming it, it reaches nothing.
for f in test/integration/fixture.c test/integration/fixture.h; do
    printf '/* edited */\n' >> "$R/$f"
    check "S1: $f edited: not harness -- nothing reached" "$(sel -v)" ""
    reset_repo
done
# ...and one a test compiles through its own directory ($SCRIPT_DIR/x, the
# tree's usual spelling) selects that test alone.
printf '/* edited */\n' >> "$I/fixture.cpp"
check "S1: a fixture a test compiles as \$SCRIPT_DIR/fixture.cpp selects that test" "$(sel -v)" \
"test test-nsh.sh
  because input: test/integration/fixture.cpp"
reset_repo
# ...but a test that names it literally is selected by it.
printf '/* edited */\n' >> "$I/fixture.c"
printf 'cc "$PROJECT_DIR/test/integration/fixture.c"\n' >> "$I/test-witharch.sh"
check "S1: a fixture a test names literally selects that test ('input:')" "$(sel -v)" \
"test test-witharch.sh
  because input: test/integration/fixture.c"
reset_repo
# The runner is harness (the cache's rule: scripts/ shims run it), and so is
# the test-meta parser it and scripts/test-images.py read (§6 S3) -- edited,
# or DELETED (a deleted path is read off its name: the tree no longer has it).
printf '# edited\n' >> "$R/test/axltest/meta.py"
check "test/axltest/meta.py edited: harness -- everything" "$(sel -v)" \
    "$(everything test/axltest/meta.py)"
reset_repo
gitc "$R" rm -q test/axltest/runner/r.py
check "a DELETED runner file: harness -- everything" "$(sel -v)" \
    "$(everything test/axltest/runner/r.py)"
reset_repo
gitc "$R" rm -q test/axltest/stubmod.py
check "control: a DELETED framework file is the framework's, not harness" \
    "$(selc -v | grep -A1 '^pytest.unavailable')" \
"pytest.unavailable
  because pytest framework: test/axltest/stubmod.py"
reset_repo
# A DELETED fixture source or companion .nsh is judged as an edit to it is
# (review M2): the tests that name it, or its own test -- not everything.
gitc "$R" rm -q test/integration/fixture.cpp
check "a DELETED fixture a test compiles: that test ('input:')" "$(sel -v)" \
"test test-nsh.sh
  because input: test/integration/fixture.cpp"
reset_repo
gitc "$R" rm -q test/integration/fixture.c
check "a DELETED fixture no test names: nothing" "$(sel -v)" ""
reset_repo
gitc "$R" rm -q test/integration/test-nsh.nsh
check "a DELETED companion .nsh: its test ('input:')" "$(sel -v)" \
"test test-nsh.sh
  because input: test/integration/test-nsh.nsh"
reset_repo
# ...and so is a DELETED test script (a bash test converted to pytest): an
# edit to one is that test's, never harness, so its deletion reaches only a
# test that names it. Its tree no longer registers it (L2).
L2="$WORK/at-listing-nowitharch.json"
listing "$L2" "integration.prep|prep" \
    "integration.test-net|integration" "integration.test-nsh|integration" \
    "integration.test-sdk|integration" "integration.test-ghost|integration" \
    "integration.test-noarch|integration" \
    "unit.AxlTestNet|unit" "unit-mp.AxlTestNet|unit" "unit.AxlTestData|unit" \
    "pytest.tools/test_t.py|integration,pytest,bundle" "pytest.unavailable|pytest"
gitc "$R" rm -q test/integration/test-witharch.sh
check "a DELETED test script no test names: nothing" "$(sel -v --listing "$L2")" ""
reset_repo
# The reader must be in the base: an edit to it would select it for itself.
printf 'grep -q x "$PROJECT_DIR/test/integration/test-witharch.sh"\n' >> "$I/test-noarch.sh"
gitc "$R" commit -qam reader
python3 "$IM" snapshot --tree "$T" --out "$T/.image-manifests/$(gitc "$R" rev-parse 'HEAD^{tree}').txt"
gitc "$R" rm -q test/integration/test-witharch.sh
check "a DELETED test script another test reads: that test ('input:')" \
    "$(sel -v --listing "$L2" --base HEAD)" \
"test test-noarch.sh
  because input: test/integration/test-witharch.sh"
reset_repo
# §6 S8 (fixed): a test's companion .nsh is its own input, not harness --
# it selects that test alone.
printf 'echo bye\n' > "$I/test-nsh.nsh"
check "S8: a test's companion .nsh: 'input:', that test alone" "$(sel -v)" \
"test test-nsh.sh
  because input: test/integration/test-nsh.nsh"
reset_repo

echo "=== affected-tests: ONE test-meta parser (§6 S3) ==="
# §6 S3 (fixed): the selector reads a test's header the way discovery does
# (axltest.meta: the header block only, a missing arch= is x64), where
# test-images.py once read EVERY `# test-meta:` line in the file -- a
# heredoc's too -- and runs_on took a missing arch= for 'both'.
printf 'agent-2' > "$T/tools/agent.efi"
check "S3: a heredoc's ghost guest= is no guest: the agent does not select the test" "$(sel -v)" \
"test test-noarch.sh
  because unknown (no observed run of this script): images changed
test test-witharch.sh
  because unknown (no observed run of this script): images changed"
printf 'agent-1' > "$T/tools/agent.efi"
check "S3: ...as discovery's header parser reads no guest= at all" \
    "$(bash -c 'source "$1"; test_meta_field "$2" guest' _ \
        "$PROJECT_DIR/test/integration/lib/discover.sh" "$I/test-ghost.sh")" ""
check "S3: a missing arch= is x64 to discovery" \
    "$(bash -c 'source "$1"; test_meta_field "$2" arch' _ \
        "$PROJECT_DIR/test/integration/lib/discover.sh" "$I/test-noarch.sh")" "x64"
check "S3: ...and x64 to affected-tests' runs_on (it does not run on AARCH64)" \
    "$(python3 "$PROJECT_DIR/test/integration/lib/runs-on-probe.py" \
        "$PROJECT_DIR/scripts/affected-tests.py" "$I/test-noarch.sh" AARCH64)" "False"
check "S3 control: ...and runs on X64" \
    "$(python3 "$PROJECT_DIR/test/integration/lib/runs-on-probe.py" \
        "$PROJECT_DIR/scripts/affected-tests.py" "$I/test-noarch.sh" X64)" "True"
# ...and the map reads the same missing arch= as x64: unknown (?) with no
# record, as arch=x64 is -- the unit-mp case above selects both.

echo "=== affected-tests: --arch AARCH64 reads the AARCH64 records ==="
printf 'net-2' > "$T/AxlTestNet.efi"
check "X64: test-ghost's X64 record is current and names nothing changed: not selected" \
    "$(sel | grep -c 'test-ghost')" "0"
mv "$O/test-ghost.sh@AARCH64.txt" "$WORK/ghost-aa64.rec"
check "AARCH64 with no AARCH64 record: test-ghost is unknown (?), by its own arch's record" \
    "$(ARCH=AARCH64 sel -v | grep -A1 '^test test-ghost.sh')" \
"test test-ghost.sh
  because unknown (no observed run of this script): images changed"
mv "$WORK/ghost-aa64.rec" "$O/test-ghost.sh@AARCH64.txt"
printf 'net-1' > "$T/AxlTestNet.efi"
# An image only test-sdk's AARCH64 record names.
printf 'AxlTestData.efi\n' >> "$O/test-sdk.sh@AARCH64.txt"
printf 'data-2' > "$T/AxlTestData.efi"
check "AARCH64: an image in the test's AARCH64 record selects it there" \
    "$(ARCH=AARCH64 sel -v | grep -A1 '^test test-sdk.sh')" \
"test test-sdk.sh
  because image: AxlTestData.efi"
check "X64: the same image, absent from its X64 record, does not" \
    "$(sel | grep -c '^test test-sdk.sh')" "0"
printf 'data-1' > "$T/AxlTestData.efi"

echo "=== affected-tests: exit codes outside the happy path (§6 S6, S7) ==="
# §6 S6 (fixed): a harness change selects everything, and "everything"
# needs no image -- so no base manifest is no refusal there.
mv "$T/.image-manifests/$btree.txt" "$WORK/manifest.keep"
printf 'echo q3\n' > "$R/scripts/run-qemu.sh"
out=$(sel -v); rc=$?
check "S6: a harness change with no base manifest: everything, exit 0" "$out
rc=$rc" "$(everything scripts/run-qemu.sh)
rc=0"
out=$(selc); rc=$?
check "S6: ...in the ctest format too, the pytest tests with it" "$out rc=$rc" \
"integration.test-ghost
integration.test-net
integration.test-noarch
integration.test-nsh
integration.test-sdk
integration.test-witharch
pytest.tools/test_t.py
pytest.unavailable
unit-mp.AxlTestNet
unit.AxlTestData
unit.AxlTestNet rc=0"
reset_repo
printf '/* edited */\n' >> "$R/src/a.c"
out=$(sel); rc=$?
check "S6 control: a change that needs the images, with no base manifest, is still exit 3" \
    "$out rc=$rc" \
    "affected-tests: no image manifest for $base's content ($btree) -- build that content once to record it rc=3"
mv "$WORK/manifest.keep" "$T/.image-manifests/$btree.txt"
reset_repo
# §6 S7 (fixed): an OSError test-images did not catch was a traceback and
# exit 1, outside the documented codes. Now exit 2 (could not judge), said.
mkdir -p "$I/.test-cache/test-net.sh@X64.inputs"
printf 'net-2' > "$T/AxlTestNet.efi"
sel > "$WORK/s7.txt"; rc=$?
check "S7: an unreadable cache-inputs record: exit 2, said" "$(cat "$WORK/s7.txt") rc=$rc" \
    "affected-tests: cannot read $I/.test-cache/test-net.sh@X64.inputs: Is a directory rc=2"
printf 'net-1' > "$T/AxlTestNet.efi"
rm -rf "$I/.test-cache"

# ...and a file that is not UTF-8 text (the review's M4): a UnicodeDecodeError
# was a traceback.
printf '{"kind": "\377"}\n' > "$WORK/notutf8.json"
out=$(python3 "$AT" --no-build --tree "$T" --root "$R" --observed "$O" --listing "$WORK/notutf8.json" \
      --arch X64 --base "$base" 2>&1); rc=$?
check "S7: a listing that is not UTF-8 text: exit 2, said" "$out rc=$rc" \
    "affected-tests: the listing $WORK/notutf8.json: cannot read: not UTF-8 text rc=2"

# ...and one a reader meets mid-selection (a pytest node's record): said too.
listing "$WORK/node-listing.json" "pytest.tools/test_t.py::test_t|pytest,case"
mkdir -p "$O/pytest"; printf '# script x\n\377\n' > "$O/pytest/pytest.tools.test_t.py::test_t@X64.txt"
printf 'net-2' > "$T/AxlTestNet.efi"
out=$(python3 "$AT" --no-build --tree "$T" --root "$R" --observed "$O" --listing "$WORK/node-listing.json" \
      --arch X64 --base "$base" --format=ctest 2>&1); rc=$?
check "S7: a record that is not UTF-8 text: exit 2, said" "$out rc=$rc" \
    "affected-tests: a file it read is not UTF-8 text (invalid start byte) rc=2"
printf 'net-1' > "$T/AxlTestNet.efi"; rm -rf "$O/pytest"

echo "=== affected-tests: its tree lister (§6 S4) ==="
# The listing from the tree's ctest (CMakeCache.txt's CMAKE_CTEST_COMMAND),
# not --listing.
selt() { python3 "$AT" --no-build --tree "$T" --root "$R" --observed "$O" --arch X64 --base "$base" 2>&1; }
out=$(selt); rc=$?
check "a tree with no CMakeCache.txt: exit 2, named" "$out rc=$rc" \
    "affected-tests: $T is not configured (its CMakeCache.txt names no ctest) -- build it once rc=2"
printf 'CMAKE_CTEST_COMMAND:INTERNAL=%s\n' "$WORK/no/such/ctest" > "$T/CMakeCache.txt"
out=$(selt); rc=$?
check "a ctest that cannot run: exit 2, named" "$out rc=$rc" \
    "affected-tests: the listing: cannot run $WORK/no/such/ctest: No such file or directory rc=2"
printf 'CMAKE_CTEST_COMMAND:INTERNAL=%s\n' "$TREECT/ctest" > "$T/CMakeCache.txt"
out=$(FAKE_CT_RC=7 FAKE_CT_ERR="ctest: it broke" selt); rc=$?
check "a listing that fails: exit 2, its exit and stderr named" "$out rc=$rc" \
    "affected-tests: the listing (\`ctest -N --show-only=json-v1\` on $T) failed (exit 7): ctest: it broke rc=2"
: > "$FAKE_CT_LOG"
out=$(FAKE_CT_JSON="$L" AXL_IT_POOL=auto AXL_IT_DIR=/stub/it AXL_PYTEST_DIR=/stub/py \
      RUN_PROJECT_DIR=/stub/run PATH="$FAKEBIN:$PATH" selt); rc=$?
check "the tree's listing judged: nothing changed, nothing selected" "$out rc=$rc" " rc=0"
# §6 S4 (fixed): ONE lister -- the tree's ctest, the pool OFF whatever the
# caller's AXL_IT_POOL (it changes what a listing holds: off, unset and auto
# register different fixtures), the three stub variables stripped.
check "S4: affected-tests lists with the tree's ctest, AXL_IT_POOL=off, three variables stripped" \
    "$(cat "$FAKE_CT_LOG")" \
    "tree: --test-dir $T -N --show-only=json-v1 | AXL_IT_POOL=off AXL_IT_DIR=<unset> AXL_PYTEST_DIR=<unset> RUN_PROJECT_DIR=<unset>"
rm -f "$T/CMakeCache.txt"

echo ""
echo "select characterisation: $PASS passed, $FAIL failed"
(( FAIL == 0 && PASS > 0 ))
