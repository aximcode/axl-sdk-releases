#!/bin/bash
# test-verify-characterise-selftest.sh -- CHARACTERISATION of scripts/verify.sh
# up to its run phase: parsing, refusals, the selection and the environment
# and argv it would hand ctest (--print-ctest). Host-only: no QEMU, no pool,
# no build -- a stub checkout (lib/verify-stub.sh) runs the REAL verify.sh.
#
# WHAT IT IS FOR. verify.sh is being ported to Python (scripts/axltest,
# docs/AXL-Test-Runner-Port-Design.md). Its inventory
# (docs/AXL-Test-Runner-Inventory-verify.md §8) lists the behaviours NO test
# pinned; this file and test-verify-run-characterise-selftest.sh pin them as
# they are TODAY, exactly, so the port is held to them. They pin current
# behaviour, not what it should be: the four §6 items (V1-V4) the owner chose
# to fix are pinned as they are now, each marked `§6 V<n>`, and phase P6
# inverts those tests as the fix's RED. Each item is headed with its
# inventory number (§8 #N) or its design §5 trap.
#
# Every check is an EXACT comparison (CLAUDE.md: substrings lie). Output is
# normalised only for what varies run to run: the stub checkout's path (@R@)
# and verify's log directory, TMPDIR/axl-verify.XXXXXX (@O@).
#
# (No selftest-schedule line: it runs in parallel with the other self-tests.
# It reads no build/ tree and holds no global resource; every path it uses is
# under its own mktemp directory.)
#
# VC_ONLY=<section,...> runs only those sections (for a quick sabotage loop).
#
# Usage: ./test/integration/test-verify-characterise-selftest.sh
source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$SCRIPT_DIR/../.." && pwd)"
# Hermetic against the caller: an inherited harness knob would be scrubbed
# into verify's ctest env (`-u VAR`) and move every golden below; CI makes a
# pool registration say so. The scrub cases set their own.
source "$REPO/test/integration/lib/ctest-session.sh"
while IFS= read -r _v; do unset "$_v"; done < <(cts_inherited)
unset CI AXL_VERIFY_POOL AXL_VERIFY_POOL_AGENT AXL_VERIFY_UNIT_BUDGET AXL_VERIFY_KEEP \
      AXL_VERIFY_PRINT_FAILURES TEST_TIMEOUT_SCALE
source "$REPO/test/integration/lib/verify-stub.sh"

W="$(mktemp -d -t axl-verify-char.XXXXXXXX)"
axl_trap_exit 'axl_rm_tree "$W"'
trap 'exit 130' INT
trap 'exit 143' TERM
W="$(cd "$W" && pwd -P)"

PASS=0
FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
bad()  { echo "  FAIL: $1"; FAIL=$((FAIL + 1)); }
check() {   # check NAME GOT WANT -- exact
    if [[ "$2" == "$3" ]]; then
        pass "$1"
    else
        bad "$1"
        diff <(printf '%s\n' "$3") <(printf '%s\n' "$2") | sed 's/^/      /'
    fi
}
section() {   # section NAME -> run it?
    [[ -z "${VC_ONLY:-}" || ",$VC_ONLY," == *",$1,"* ]] || return 1
    echo ""
    echo "--- $1"
}

# A fresh stub for each case: ctl/ knobs and trees never leak between them.
N=0
fresh() {   # -> R (the stub checkout), T (its TMPDIR), O (output prefix)
    N=$((N + 1))
    R="$W/c$N/repo"; T="$W/c$N/tmp"; O="$W/c$N/o"
    vs_make_stub "$R" || { echo "cannot build the stub checkout" >&2; exit 1; }
}
run() { vs_run "$R" "$T" "$O" "$@"; }
out() { vs_norm "$R" "$T" "$O.out"; }
err() { vs_norm "$R" "$T" "$O.err"; }
tmp_left() { ls -A "$T"; }

echo "=== verify.sh characterisation: parsing, refusals, selection, env ==="

# ---------------------------------------------------------------------------
if section help; then
# §8 #23: the help is the header comment, derived (line 2 up to the first
# line that is not a comment, `# ` or `#` stripped). The independent
# derivation here is a bash loop, not verify's awk.
fresh
run --help
want=""
{
    read -r _
    while IFS= read -r l; do
        [[ "$l" == \#* ]] || break
        l="${l#\#}"; l="${l# }"
        want+="$l"$'\n'
    done
} < "$R/scripts/verify.sh"
check "help: rc" "$VRC" 0
check "help: the header comment, stripped" "$(cat "$O.out")" "${want%$'\n'}"
check "help: nothing on stderr" "$(err)" ""
# §8 #19: --help is handled at its POSITION: an unknown option before it
# refuses first; any value after it is never read.
run --bogus --help
check "help: an unknown option BEFORE --help: rc" "$VRC" 2
check "help: an unknown option BEFORE --help: the refusal" "$(err)" "verify.sh: unknown option --bogus"
run --help --bogus
check "help: an unknown option AFTER --help: rc" "$VRC" 0
run --only=nosuchjob --help
check "help: --only is validated after the loop, so --help wins: rc" "$VRC" 0
fi

# ---------------------------------------------------------------------------
if section parse; then
# The run names a --print-ctest printed, and one run's selected tests.
runs_of() { sed -n 's/^\([a-z0-9]*\)-ctest: .*/\1/p' "$O.out" | paste -sd' '; }
tests_of() { sed -n "s/^$1-ctest-test: //p" "$O.out" | paste -sd' '; }

# §6 V2 (fixed): a repeated --only or --apps is refused -- it took the
# LAST, silently dropping the first.
fresh
run --print-ctest --only=x64 --only=aa64
check "§6 V2 --only twice: rc" "$VRC" 2
check "§6 V2 --only twice: refused" "$(out)|$(err)" \
    "|verify.sh: --only given twice; name every job in one."
run --print-ctest --only=x64 --apps=AxlTestAlpha --apps=AxlTestBeta
check "§6 V2 --apps twice: rc" "$VRC" 2
check "§6 V2 --apps twice: refused" "$(out)|$(err)" \
    "|verify.sh: --apps given twice; name every binary in one."
run --print-ctest --only=x64 --apps=AxlTestAlpha,AxlTestBeta
check "§6 V2 control: one --apps naming both runs both" "$(tests_of x64)" \
    "unit.AxlTestAlpha unit.AxlTestBeta unit-mp.AxlTestAlpha unit.inventory"
# §6 V1 (fixed): --no-docs beside --only is refused -- it was silently
# ignored there, and the docs job --only named ran.
run --print-ctest --no-docs --only=docs
check "§6 V1 --no-docs with --only=docs: rc" "$VRC" 2
check "§6 V1 --no-docs with --only=docs: refused" "$(out)|$(err)" \
    "|verify.sh: --no-docs and --only both choose the jobs; leave docs out of --only instead."
run --print-ctest --only=x64 --no-docs
check "§6 V1 --no-docs after --only=x64: refused too (the pair, whatever --only names)" \
    "$VRC: $(err)" "2: verify.sh: --no-docs and --only both choose the jobs; leave docs out of --only instead."
run --print-ctest --no-docs
check "§6 V1 control: --no-docs alone drops the docs job" "$VRC: $(runs_of)" "0: x64 aa64 qloop"
# §8 #19: an empty name inside --only is a job named '' -- unknown.
fresh
run --only=x64,,aa64
check "--only=x64,,aa64: rc" "$VRC" 2
check "--only=x64,,aa64: the refusal" "$(err)" \
      "verify.sh: --only names unknown job '' (known: x64 aa64 lint gates imggates qloop docs tests)"
check "--only=x64,,aa64: the refusal leaves no log directory" "$(tmp_left)" ""
# §8 #19: --apps=A,A is not refused; the selection holds the binary once.
run --print-ctest --only=x64 --apps=AxlTestAlpha,AxlTestAlpha
check "--apps=A,A: rc" "$VRC" 0
check "--apps=A,A: selected once" "$(tests_of x64)" "unit.AxlTestAlpha unit-mp.AxlTestAlpha unit.inventory"
fi

# ---------------------------------------------------------------------------
if section refusals; then
# §8 #20: the --apps refusals' exact texts (the self-test greps only part).
fresh
run --only=x64 --apps=AxlTestNope
check "unknown --apps: rc" "$VRC" 2
check "unknown --apps: two lines, the second indented 11" "$(err)" \
"verify.sh: --apps names unknown unit binary 'AxlTestNope'.
           known: AxlTestAlpha AxlTestBeta AxlTestGamma"
check "unknown --apps: nothing on stdout" "$(out)" ""
run --only=x64 --apps=AxlTestOmitted
check "skip-listed --apps: the refusal" "$VRC: $(err)" \
      "2: verify.sh: --apps names 'AxlTestOmitted', which the suite deliberately does NOT run (TEST_APPS_SKIP in test-axl.sh records why). It is excluded, not unknown; run its own test instead."
# Known to the suite (the stub's --list-apps) but not registered in the tree.
run --print-ctest --only=x64 --apps=AxlTestGamma
check "unregistered --apps (x64): the refusal" "$VRC: $(err)" \
      "2: verify.sh: --apps names AxlTestGamma, not registered in @R@/build/x64-debug (a binary added since the tree was configured? reconfigure: cmake --preset x64-debug)"
run --print-ctest --only=aa64 --apps=AxlTestGamma,AxlTestAlpha
check "unregistered --apps (aa64): the refusal" "$VRC: $(err)" \
      "2: verify.sh: --apps names AxlTestGamma, not registered in @R@/build/aa64-debug (a binary added since the tree was configured? reconfigure: cmake --preset aa64-debug)"
echo 5 > "$R/ctl/listapps.rc"
run --only=x64 --apps=AxlTestAlpha
check "--list-apps failed: the refusal" "$VRC: $(err)" \
      "2: verify.sh: refusing to run -- 'test-axl.sh --list-apps' FAILED (exit 5). --apps was never validated against anything; this is not 'the list is empty'."
rm "$R/ctl/listapps.rc"; echo 1 > "$R/ctl/skipped.rc"
run --only=x64 --apps=AxlTestAlpha
check "--list-apps-skipped failed: the refusal" "$VRC: $(err)" \
      "2: verify.sh: refusing to run -- 'test-axl.sh --list-apps-skipped' FAILED; --apps cannot tell an excluded binary from an unknown one."
# --affected asks the skip list itself, before --apps validation.
printf '%s\n' unit.AxlTestAlpha > "$R/ctl/sel-X64.out"
run --print-ctest --only=x64 --affected
check "--affected, --list-apps-skipped failed: the refusal" "$VRC: $(err)" \
      "2: verify.sh: refusing to run -- 'test-axl.sh --list-apps-skipped' FAILED; --affected cannot tell a skipped binary from a unit test."
rm "$R/ctl/skipped.rc"; : > "$R/ctl/listapps.empty"
run --only=x64 --apps=AxlTestAlpha
check "--list-apps empty: the refusal" "$VRC: $(err)" \
      "2: verify.sh: refusing to run -- 'test-axl.sh --list-apps' succeeded but named NO binaries, so --apps cannot be validated."
check "refusals after mktemp leave no log directory" "$(tmp_left)" ""

# §8 #22: a tree that cannot be listed, and one that registers nothing selected.
fresh
: > "$R/ctl/list-fail-x64-debug"
run --print-ctest --only=x64
check "a listing that fails: the refusal" "$VRC: $(err)" \
      "2: verify.sh: cannot list @R@/build/x64-debug's tests (ctest --show-only)"
fresh
_vs_listing "$(_vs_test gate.lint verify:lint)" > "$R/build/x64-debug/stub-listing.json"
run --print-ctest --only=x64
check "an empty selection: the refusal" "$VRC: $(err)" \
"2: verify: x64 units: one boot (no pool service (AXL_IT_POOL=auto))
verify.sh: the x64 tree registers none of the selected tests -- an empty selection is not a pass"

# §6 V4 (fixed): qloop's selection, gate.qloop, is checked against the x64
# tree's registration as every other job's is -- it was the literal, checked
# against nothing, so a tree that could not even be LISTED still printed it.
fresh
_vs_listing "$(_vs_test gate.lint verify:lint)" > "$R/build/x64-debug/stub-listing.json"
: > "$R/ctl/list-fail-x64-debug"
run --print-ctest --only=qloop
check "§6 V4 a tree that cannot be listed: refused" "$VRC: $(out)|$(err)" \
    "2: |verify.sh: cannot list @R@/build/x64-debug's tests (ctest --show-only)"
rm -f "$R/ctl/list-fail-x64-debug"
run --print-ctest --only=qloop
check "§6 V4 a tree that does not register gate.qloop: refused" "$VRC: $(out)|$(err)" \
    "2: |verify.sh: the x64 tree does not register gate.qloop -- the qloop job cannot run there"
_vs_listing "$(_vs_test unit.one-boot verify:x64)" > "$R/build/x64-debug/stub-listing.json"
run --print-ctest --only=x64,qloop
check "§6 V4 ...beside the x64 job too (its listing read once)" "$VRC: $(err | tail -1)" \
    "2: verify.sh: the x64 tree does not register gate.qloop -- the qloop job cannot run there"
fresh
run --print-ctest --only=qloop
check "§6 V4 control: a tree that registers it selects it" \
    "$VRC: $(sed -n 's/^qloop-ctest-test: //p' "$O.out")" "0: gate.qloop"

# §8 #21: a selected test that needs the prep but maps to no verify job is a
# NAMED error (the jq's own message), before any stage is compared.
fresh
cat > "$R/build/x64-debug/stub-listing.json" <<'JSON'
{"kind":"ctestInfo","tests":[
 {"name":"unit.one-boot","properties":[{"name":"LABELS","value":["verify:x64"]},{"name":"FIXTURES_REQUIRED","value":["integration.prep"]}]},
 {"name":"weird.thing","properties":[{"name":"LABELS","value":["verify:x64"]},{"name":"FIXTURES_REQUIRED","value":["integration.prep"]}]}]}
JSON
run --print-ctest --only=x64
check "a prep user in no job: the refusal" "$VRC: $(err)" \
"2: verify: x64 units: one boot (no pool service (AXL_IT_POOL=auto))
verify.sh: cannot tell which of x64's selected tests need integration.prep: jq: error (at @O@/x64-listing.json:3): weird.thing needs integration.prep but belongs to no verify job"

# §8 #21: a stale stage with tests in JOBS: `need` (plural), and the remedy
# carries --affected=<BASE>.
fresh
mkdir -p "$R/stage-stale/include/axl-sdk/axl"
echo "/* older */" > "$R/stage-stale/include/axl-sdk/axl/axl.h"
cat > "$R/build/x64-debug/stub-listing.json" <<'JSON'
{"kind":"ctestInfo","tests":[
 {"name":"unit.AxlTestAlpha","properties":[{"name":"FIXTURES_REQUIRED","value":["integration.prep"]}]},
 {"name":"unit.inventory","properties":[{"name":"FIXTURES_REQUIRED","value":["integration.prep"]}]},
 {"name":"gate.lint","properties":[{"name":"LABELS","value":["verify:lint"]}]},
 {"name":"integration.test-foo","properties":[{"name":"FIXTURES_REQUIRED","value":["integration.prep"]}]}]}
JSON
printf '%s\n' unit.AxlTestAlpha integration.test-foo > "$R/ctl/sel-X64.out"
VS_SDK_PREFIX="$R/stage-stale" run --print-ctest --only=x64,tests,lint --affected
check "stale stage, tests in JOBS: rc" "$VRC" 2
check "stale stage, tests in JOBS: stdout" "$(out)" \
      "verify: --affected: AxlTestAlpha (the change since HEAD)"
check "stale stage, tests in JOBS: the refusal" "$(err)" "
*** STAGED SDK IS STALE — run: ./scripts/install.sh --arch all --cpp
    include/axl and the staged copy differ, so any test that
    exercises the staged SDK would report on the PREVIOUS build.
      Files @R@/include/axl/axl.h and @R@/stage-stale/include/axl-sdk/axl/axl.h differ

verify.sh: refusing to run -- x64 tests need the integration.prep fixture, which refuses a stale stage; restage as above, or run only what does not need it: --only=lint --affected=HEAD"

# §8 #25: the pinned CMake cannot be had -> exit 2, before anything runs.
# cmake and ctest on PATH report another version; the installer fails.
fresh
v="$("$REPO/scripts/ci-cmake.sh" --version)"
mkdir -p "$R/oldbin" "$W/xdg$N"
printf '#!/bin/bash\necho "cmake version 3.0.0"\n' > "$R/oldbin/cmake"
printf '#!/bin/bash\necho "ctest version 3.0.0"\n' > "$R/oldbin/ctest"
cat > "$R/scripts/ci-cmake.sh" <<STUB
#!/bin/bash
[[ "\$1" == --version ]] && { echo "$v"; exit 0; }
echo "stub ci-cmake: offline" >&2
exit 1
STUB
chmod +x "$R/oldbin/"* "$R/scripts/ci-cmake.sh"
XDG_CACHE_HOME="$W/xdg$N" VS_PATH_PRE="$R/oldbin" run --print-ctest --only=x64
X="$W/xdg$N/axl-sdk/cmake/$v"
check "no pinned CMake: rc" "$VRC" 2
check "no pinned CMake: the refusal" "$(err)" \
"axl: installing the pinned CMake $v (first use) into ${X/"$R"/@R@} -- ~50 MB, once per user
axl: could not install the pinned CMake $v into ${X/"$R"/@R@}:
stub ci-cmake: offline
axl: refusing to fall back to @R@/oldbin/cmake (cmake version 3.0.0): CI and the release build with $v.
axl: retry: @R@/scripts/ci-cmake.sh install ${X/"$R"/@R@}"
check "no pinned CMake: nothing printed, no log directory" "$(out)|$(tmp_left)" "|"
fi

# ---------------------------------------------------------------------------
if section env; then
# The ctest invocation for every print below: the same nine words after the
# tree and the selection.
tail9() { printf '%s' "--no-tests=error --output-on-failure --output-junit @O@/$1.xml --test-output-size-passed 8388608 --test-output-size-failed 8388608"; }

# §8 #12 / design §5 trap 3: the SCRUB, with knobs inherited. Two lines per
# name (-u, then the name), first in the env; bash-sorted within the
# AXL_IT_ / AXL_PREP_ / AXL_ONE_ / AXL_UNIT_ groups, in that group order, then
# AXL_TEST_CACHE, TEST_APPS_ONLY, TEST_SKIP_RATCHET, TEST_MAX_DURATION (set,
# even empty). TEST_TIMEOUT_SCALE is NOT scrubbed.
fresh
AXL_IT_Z=1 AXL_IT_A=1 AXL_IT_M=1 AXL_PREP_X=1 AXL_ONE_Q=1 AXL_UNIT_B=1 AXL_UNIT_A=1 \
AXL_TEST_CACHE= TEST_MAX_DURATION=9 TEST_SKIP_RATCHET=1 TEST_APPS_ONLY=x TEST_TIMEOUT_SCALE=3 \
    run --print-ctest --only=qloop
check "scrub: rc" "$VRC" 0
check "scrub: the env's form and order" "$(out)" \
"qloop-ctest-env: -u
qloop-ctest-env: AXL_IT_A
qloop-ctest-env: -u
qloop-ctest-env: AXL_IT_M
qloop-ctest-env: -u
qloop-ctest-env: AXL_IT_Z
qloop-ctest-env: -u
qloop-ctest-env: AXL_PREP_X
qloop-ctest-env: -u
qloop-ctest-env: AXL_ONE_Q
qloop-ctest-env: -u
qloop-ctest-env: AXL_UNIT_A
qloop-ctest-env: -u
qloop-ctest-env: AXL_UNIT_B
qloop-ctest-env: -u
qloop-ctest-env: AXL_TEST_CACHE
qloop-ctest-env: -u
qloop-ctest-env: TEST_APPS_ONLY
qloop-ctest-env: -u
qloop-ctest-env: TEST_SKIP_RATCHET
qloop-ctest-env: -u
qloop-ctest-env: TEST_MAX_DURATION
qloop-ctest-env: AXL_IT_LOGDIR=@O@/qloop
qloop-ctest-env: AXL_PREP_TESTS=
qloop-ctest-env: AXL_IT_POOL=auto
qloop-ctest-test: gate.qloop
qloop-ctest: ctest --test-dir @R@/build/x64-debug --tests-from-file @O@/qloop-selected.txt -j 1 $(tail9 qloop)"

# §8 #13 / design §5 trap 2: AXL_IT_POOL_AGENT BEFORE AXL_IT_POOL on an arch
# run, AFTER it on qloop.
fresh
AXL_VERIFY_POOL_AGENT=stub-agent:4000 run --print-ctest --only=x64,qloop
check "agent order: rc" "$VRC" 0
check "agent order: arch run before, qloop after" "$(grep -- '-ctest-env: ' "$O.out" | vs_norm "$R" "$T" /dev/stdin)" \
"x64-ctest-env: AXL_IT_LOGDIR=@O@/x64
x64-ctest-env: AXL_PREP_TESTS=
x64-ctest-env: AXL_IT_POOL_AGENT=stub-agent:4000
x64-ctest-env: AXL_IT_POOL=auto
x64-ctest-env: AXL_UNIT_BUDGET_SCALE=1
qloop-ctest-env: AXL_IT_LOGDIR=@O@/qloop
qloop-ctest-env: AXL_PREP_TESTS=
qloop-ctest-env: AXL_IT_POOL=auto
qloop-ctest-env: AXL_IT_POOL_AGENT=stub-agent:4000"

# §8 #14 / design §5 trap: AXL_IT_POOL resolved under a LIVE `auto`. The
# listing pooled the units (verify:x64 on the per-binary tests, each with
# AXL_ONE_POOL_SOCK): the arch run gets the FIRST socket, not `auto`; the
# units line says the mode; qloop keeps the mode. A stub socket path: no pool.
fresh
cat > "$R/build/x64-debug/stub-listing.json" <<'JSON'
{"kind":"ctestInfo","tests":[
 {"name":"unit.one-boot","properties":[{"name":"LABELS","value":["unit"]}]},
 {"name":"unit.AxlTestAlpha","properties":[{"name":"LABELS","value":["verify:x64"]},{"name":"ENVIRONMENT","value":["TEST_TIMEOUT_SCALE=2","AXL_ONE_POOL_SOCK=/nonexistent/stub-pool-one.sock"]}]},
 {"name":"unit.AxlTestBeta","properties":[{"name":"LABELS","value":["verify:x64"]},{"name":"ENVIRONMENT","value":["AXL_ONE_POOL_SOCK=/nonexistent/stub-pool-two.sock"]}]},
 {"name":"unit.inventory","properties":[{"name":"LABELS","value":["verify:x64"]}]},
 {"name":"gate.qloop","properties":[{"name":"LABELS","value":["verify:qloop"]}]}]}
JSON
run --print-ctest --only=x64,qloop
check "pool resolved: rc" "$VRC" 0
check "pool resolved: the units line" "$(err)" \
      "verify: x64 units: pooled, one leased guest per binary (AXL_IT_POOL=auto)"
check "pool resolved: the arch run gets the first socket, qloop the mode" "$(out)" \
"x64-ctest-env: AXL_IT_LOGDIR=@O@/x64
x64-ctest-env: AXL_PREP_TESTS=
x64-ctest-env: AXL_IT_POOL=/nonexistent/stub-pool-one.sock
x64-ctest-env: AXL_UNIT_BUDGET_SCALE=1
x64-ctest-test: unit.AxlTestAlpha
x64-ctest-test: unit.AxlTestBeta
x64-ctest-test: unit.inventory
x64-ctest: ctest --test-dir @R@/build/x64-debug --tests-from-file @O@/x64-selected.txt -j 8 $(tail9 x64)
qloop-ctest-env: AXL_IT_LOGDIR=@O@/qloop
qloop-ctest-env: AXL_PREP_TESTS=
qloop-ctest-env: AXL_IT_POOL=auto
qloop-ctest-test: gate.qloop
qloop-ctest: ctest --test-dir @R@/build/x64-debug --tests-from-file @O@/qloop-selected.txt -j 1 $(tail9 qloop)"

# §8 #15/#16/#24/#27, §6 V3, design §5 trap 4. One --affected print:
#   - AXL_PREP_TESTS with two bash tests prints SPACE-joined (pytest excluded);
#   - the scales: conc counts neither tests nor qloop (no TIMEOUT_SCALE);
#     TEST_MAX_DURATION after AXL_IT_POOL; AXL_UNIT_NO_WRITE=1 last;
#     AXL_IT_POOL present although units were named;
#   - §6 V3 (fixed): each arch's unit binaries are its own selector's -- the
#     aa64 selector's unit.AxlTestBeta is not run on x64 (it was, collected
#     per run), and aa64's unit job is not selected;
#   - the streams: --affected status lines on stdout, the budget on stderr.
fresh
printf '%s\n' unit.AxlTestAlpha integration.test-foo integration.test-bar \
       pytest.tools/test_tools.py > "$R/ctl/sel-X64.out"
printf '%s\n' unit.AxlTestBeta unit-mp.AxlTestBeta integration.test-foo > "$R/ctl/sel-AARCH64.out"
AXL_VERIFY_UNIT_BUDGET=300 run --print-ctest --only=x64,tests,qloop --affected
check "affected print: rc" "$VRC" 0
check "affected print: the selector was asked both arches" "$(vs_norm "$R" "$T" "$R/ctl/sel.calls")" \
"--tree @R@/build/x64-debug --arch X64 --base HEAD --format=ctest
--tree @R@/build/aa64-debug --arch AARCH64 --base HEAD --format=ctest"
check "affected print: stderr (the budget alone)" "$(err)" \
      "verify: unit budget declared by the caller: 300 s (AXL_VERIFY_UNIT_BUDGET)"
check "affected print: stdout" "$(out)" \
"verify: --affected: AxlTestAlpha (the change since HEAD)
x64-ctest-env: AXL_IT_LOGDIR=@O@/x64
x64-ctest-env: AXL_PREP_TESTS=@R@/test/integration/test-foo.sh @R@/test/integration/test-bar.sh
x64-ctest-env: AXL_IT_POOL=auto
x64-ctest-env: TEST_MAX_DURATION=300
x64-ctest-env: AXL_UNIT_BUDGET_SCALE=1
x64-ctest-env: AXL_UNIT_NO_WRITE=1
x64-ctest-test: unit.AxlTestAlpha
x64-ctest-test: unit-mp.AxlTestAlpha
x64-ctest-test: unit.inventory
x64-ctest-test: integration.test-foo
x64-ctest-test: integration.test-bar
x64-ctest-test: pytest.tools/test_tools.py
x64-ctest: ctest --test-dir @R@/build/x64-debug --tests-from-file @O@/x64-selected.txt -j 8 $(tail9 x64)
aa64-ctest-env: AXL_IT_LOGDIR=@O@/aa64
aa64-ctest-env: AXL_PREP_TESTS=@R@/test/integration/test-foo.sh
aa64-ctest-env: AXL_IT_POOL=auto
aa64-ctest-env: TEST_MAX_DURATION=300
aa64-ctest-env: AXL_UNIT_BUDGET_SCALE=1
aa64-ctest-env: AXL_UNIT_NO_WRITE=1
aa64-ctest-test: integration.test-foo
aa64-ctest: ctest --test-dir @R@/build/aa64-debug --tests-from-file @O@/aa64-selected.txt -j 8 $(tail9 aa64)
qloop-ctest-env: AXL_IT_LOGDIR=@O@/qloop
qloop-ctest-env: AXL_PREP_TESTS=
qloop-ctest-env: AXL_IT_POOL=auto
qloop-ctest-test: gate.qloop
qloop-ctest: ctest --test-dir @R@/build/x64-debug --tests-from-file @O@/qloop-selected.txt -j 1 $(tail9 qloop)"

# §8 #24: the units lines go to STDERR (the default print's stdout has none).
fresh
run --print-ctest --only=x64,aa64
check "units lines: stderr" "$(err)" \
"verify: x64 units: one boot (no pool service (AXL_IT_POOL=auto))
verify: aa64 units: one boot (no pool service (AXL_IT_POOL=auto))"
check "units lines: not on stdout" "$(grep -c '^verify:' "$O.out")" 0
# ...and an --affected line that is printed with no unit binary, on stdout.
: > "$R/ctl/sel-X64.out"
run --print-ctest --only=x64,lint --affected
check "affected, no units: stdout" "$VRC: $(out)" \
"0: verify: --affected: no unit binary changed (base HEAD ?)
x64-ctest-env: AXL_IT_LOGDIR=@O@/x64
x64-ctest-env: AXL_PREP_TESTS=
x64-ctest-env: AXL_IT_POOL=auto
x64-ctest-env: AXL_UNIT_BUDGET_SCALE=1.40
x64-ctest-test: gate.lint
x64-ctest: ctest --test-dir @R@/build/x64-debug --tests-from-file @O@/x64-selected.txt -j 8 $(tail9 x64)"
check "affected, no units: stderr" "$(err)" ""
# §6 V3 (fixed), both arches: each runs its OWN selector's binaries, said per
# arch when they differ; an arch whose selector names none runs no unit job.
fresh
printf '%s\n' unit.AxlTestAlpha > "$R/ctl/sel-X64.out"
printf '%s\n' unit.AxlTestBeta > "$R/ctl/sel-AARCH64.out"
run --print-ctest --only=x64,aa64 --affected
check "§6 V3 per arch: rc" "$VRC" 0
check "§6 V3 per arch: said per arch" "$(grep '^verify: --affected' "$O.out")" \
    "verify: --affected: x64 AxlTestAlpha; aa64 AxlTestBeta (the change since HEAD)"
check "§6 V3 per arch: x64 runs x64's" "$(sed -n 's/^x64-ctest-test: //p' "$O.out" | paste -sd' ')" \
    "unit.AxlTestAlpha unit-mp.AxlTestAlpha unit.inventory"
check "§6 V3 per arch: aa64 runs aa64's" "$(sed -n 's/^aa64-ctest-test: //p' "$O.out" | paste -sd' ')" \
    "unit.AxlTestBeta unit.inventory"
fresh
printf '%s\n' unit.AxlTestAlpha > "$R/ctl/sel-X64.out"
: > "$R/ctl/sel-AARCH64.out"
run --print-ctest --only=x64,aa64 --affected
check "§6 V3 one arch's selector names none: its unit job is not run, said" \
    "$VRC: $(grep '^verify: --affected' "$O.out") / $(sed -n 's/^\([a-z0-9]*\)-ctest: .*/\1/p' "$O.out" | paste -sd' ')" \
    "0: verify: --affected: no aa64 unit binary changed (base HEAD ?)
verify: --affected: AxlTestAlpha (the change since HEAD) / x64"
fresh
printf '%s\n' unit.AxlTestAlpha > "$R/ctl/sel-X64.out"
printf '%s\n' unit.AxlTestAlpha > "$R/ctl/sel-AARCH64.out"
run --print-ctest --only=x64,aa64 --affected
check "§6 V3 control: the same binaries on both arches: one line, as before" \
    "$(grep '^verify: --affected' "$O.out")" "verify: --affected: AxlTestAlpha (the change since HEAD)"

# §8 #17 / design §5 trap 1: bash printf %q of the argv, with a space and a
# quote in the checkout's path and in TMPDIR. Written out by hand: the port
# must reproduce %q, not shlex.quote.
N=$((N + 1))
R="$W/c$N/re po'x"; T="$W/c$N/t m\$p"; O="$W/c$N/o"
vs_make_stub "$R" || exit 1
run --print-ctest --only=x64
check "%q: rc" "$VRC" 0
_q="$(sed -n 's/^x64-ctest: //p' "$O.out")"
_q="${_q//axl-verify.??????/axl-verify.XXXXXX}"
check "%q: the argv" "$_q" \
"ctest --test-dir $W/c$N/re\\ po\\'x/build/x64-debug --tests-from-file $W/c$N/t\\ m\\\$p/axl-verify.XXXXXX/x64-selected.txt -j 8 --no-tests=error --output-on-failure --output-junit $W/c$N/t\\ m\\\$p/axl-verify.XXXXXX/x64.xml --test-output-size-passed 8388608 --test-output-size-failed 8388608"

# §8 #18, changed 2026-12-02: each tree's -j is nproc and no --test-load; a
# failed nproc counts 2.
fresh
jl() { echo "$1" > "$R/ctl/nproc"; run --print-ctest --only=x64
       sed -n 's/^x64-ctest: .*x64-selected\.txt \(.*\) --no-tests=error .*/\1/p' "$O.out"; }
check "nproc 16" "$(jl 16)" "-j 16"
check "nproc 3" "$(jl 3)" "-j 3"
check "nproc 1" "$(jl 1)" "-j 1"
check "nproc fails" "$(jl fail)" "-j 2"
fi

# ---------------------------------------------------------------------------
if section retention; then
# §8 #6: the prune's family and arguments (axl-verify, keep 10, a 6-char
# suffix), run before any refusal. Twelve finished runs of THIS checkout, plus
# one with a 7-char suffix and one of another checkout, all older: the new
# run's own directory is the newest of eleven, so the three oldest of the
# twelve go, and the refusal then removes its own.
fresh
RP="$(cd "$R" && pwd -P)"
mkdir -p "$T"
mk() {   # mk NAME TREE AGE-MINUTES
    mkdir -p "$T/$1"
    printf 'tree=%s\npid=%s\nstart=%s\n' "$2" 2147483646 1 > "$T/$1/.axl-run"
    touch -d "-$3 minutes" "$T/$1/.axl-run"
}
for i in 01 02 03 04 05 06 07 08 09 10 11 12; do mk "axl-verify.run0$i" "$RP" "$((100 - 10#$i))"; done
mk axl-verify.seven77 "$RP" 200
mk axl-verify.other1 /nonexistent/another-checkout 200
run --only=nosuchjob
check "retention: the refusal" "$VRC" 2
check "retention: what is left" "$(tmp_left | sort | paste -sd' ')" \
      "axl-verify.other1 axl-verify.run004 axl-verify.run005 axl-verify.run006 axl-verify.run007 axl-verify.run008 axl-verify.run009 axl-verify.run010 axl-verify.run011 axl-verify.run012 axl-verify.seven77"
fi

echo ""
echo "verify characterisation: $PASS passed, $FAIL failed"
(( FAIL == 0 && PASS > 0 ))
