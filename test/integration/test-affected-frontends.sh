#!/bin/bash
# test-meta: arch=none needs= est=40 local-only=0
# test-affected-frontends.sh -- `verify.sh --affected` and
# `run-integration.sh --affected` (docs/AXL-Test-Selection-Design.md):
# each asks scripts/affected-tests.py what a change reaches and runs exactly
# that, and neither turns "could not judge" into "nothing to run".
#
# The selector is replaced by a stub through AXL_AFFECTED_TESTS (the seam
# AXL_WHICH_GATES gives --for), and every case runs --print-ctest: the exact
# ctest selection, with nothing booted or built.
#
# Usage: ./test/integration/test-affected-frontends.sh

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$PROJECT_DIR" || exit 1

# It counts the trees' gates with a real ctest, as verify.sh does: the
# pinned one (scripts/axl-cmake-pin.sh), so a local pass is the one CI sees.
source "$PROJECT_DIR/scripts/axl-cmake-pin.sh"
axl_use_pinned_cmake || exit 1

WORK="$(mktemp -d -t axl-affected-fe.XXXXXXXX)"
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

# The stub: STUB_CT_X64 / STUB_CT_AARCH64 are its stdout for each arch ("\n"
# separated) under --format=ctest (CTest names, which both front ends read),
# STUB_RC its exit; it records the arguments it was given. Asked for the
# legacy form it prints nothing a test sets (no front end asks for it).
STUB="$WORK/affected-stub"
cat > "$STUB" <<'EOF'
#!/bin/bash
arch=""; prev=""; form=LEGACY_
for a in "$@"; do [[ "$prev" == --arch ]] && arch="$a"; [[ "$a" == --format=ctest ]] && form=CT_; prev="$a"; done
printf '%s\n' "$*" >> "$STUB_LOG"
if [[ "${STUB_RC:-0}" != 0 ]]; then
    echo "affected-tests: no image manifest for 0123456 (HEAD) -- build at that commit to record one" >&2
    exit "$STUB_RC"
fi
v="STUB_$form$arch"
[[ -n "${!v:-}" ]] && printf '%b\n' "${!v}"
exit 0
EOF
chmod +x "$STUB"
export AXL_AFFECTED_TESTS="$STUB" STUB_LOG="$WORK/stub.log"
base=$(git rev-parse --short HEAD)

ri() {   # ri ARGS... -> "rc=N" then the output
    local out rc
    out=$(./test/integration/run-integration.sh "$@" --print-ctest 2>&1); rc=$?
    printf 'rc=%s\n%s\n' "$rc" "$out"
}
vf() {
    local out rc
    out=$(./scripts/verify.sh "$@" --print-ctest 2>&1); rc=$?
    printf 'rc=%s\n%s\n' "$rc" "$out"
}

echo "=== the real selector, executed as the front ends execute it ==="
# The stub below stands in for scripts/affected-tests.py in every other case,
# which is exactly how a selector that could not even START (mode 644: exit
# 126 on every real --affected run) passed all of them.
rc=0; ./scripts/affected-tests.py --help > /dev/null 2>&1 || rc=$?
check "scripts/affected-tests.py runs when executed directly (as verify.sh and run-integration.sh do)" "$rc" "0"

echo "=== run-integration.sh --affected ==="
: > "$STUB_LOG"
out=$(STUB_CT_X64='unit.AxlTestMem\nintegration.test-unit-ratchet\nintegration.test-ctest-report' ri --affected)
check "the selected tests, and only them, become the ctest selection (a unit binary is verify.sh's)" \
    "$(grep -E '^(rc=|ctest-test:)' <<< "$out")" \
"rc=0
ctest-test: integration.test-unit-ratchet
ctest-test: integration.test-ctest-report"
check "...asked of the arch's own tree, against the default base, for CTest names" \
    "$(cat "$STUB_LOG")" "--tree $PROJECT_DIR/build/x64-debug --arch X64 --base HEAD --format=ctest"
: > "$STUB_LOG"
# A REAL selection's size (139 tests: one string in src/fv/axl-fv.c,
# 2026-11-17) resolves in seconds. Matching each name against discovery by a
# subshell per pair was ~75,000 forks and 67 s -- longer than the selector.
# What is measured is a SIZE, so the selection is the first 139 tests the x64
# tree registers -- bash and pytest alike -- not a frozen list, which shrank
# below the size it was kept for as bash tests were converted to pytest.
# A listing that could not be taken is named, never read as a short one.
listing=$(ctest --test-dir "$PROJECT_DIR/build/x64-debug" -N -L '^integration$' 2>&1)
lrc=$?
check "ctest lists the x64 tree's integration tests" "$lrc" "0"
sel=$(sed -nE 's/^ *Test +#[0-9]+: ((integration\.test-|pytest\.).*)$/\1/p' <<< "$listing" \
    | sed -n 1,139p)
n=$(grep -c . <<< "$sel")
check "the selection is a real size: 139 tests the x64 tree registers" "$n" "139"
t0=$SECONDS
out=$(STUB_CT_X64="$sel" ri --affected)
check "a 139-test selection resolves within 30 s (it took 67 s)" \
    "$(head -1 <<< "$out") $(grep -c '^ctest-test:' <<< "$out") $(( SECONDS - t0 <= 30 ))" "rc=0 139 1"
: > "$STUB_LOG"
out=$(STUB_CT_AARCH64='integration.test-agent-qemu' ri --arch AARCH64 '--affected=@{upstream}')
check "--arch AARCH64 --affected=REF: the aa64 tree, that base" \
    "$(cat "$STUB_LOG")" "--tree $PROJECT_DIR/build/aa64-debug --arch AARCH64 --base @{upstream} --format=ctest"
check "...and its selection runs there" "$(grep -E '^(rc=|ctest-test:)' <<< "$out")" \
"rc=0
ctest-test: integration.test-agent-qemu"
out=$(STUB_CT_X64='integration.test-sendkey-render-qemu' ri --ci --affected)
check "every selected test outside this run (a local-only one under --ci): a refusal, not 'nothing affected'" \
    "$(grep -E '^(rc=|run-integration:)' <<< "$out")" \
"rc=2
run-integration: --affected: the change reaches 1 test(s), but none is in this run (--arch X64)"
out=$(STUB_CT_AARCH64='integration.test-unit-ratchet' ri --arch AARCH64 --affected)
check "a test the arch's tree does not register (arch=none on aa64): the selector's error, refused" \
    "$(grep -E '^(rc=|run-integration:)' <<< "$out")" \
"rc=2
run-integration: --affected: the selector named integration.test-unit-ratchet, which the aa64 tree does not register"
out=$(STUB_CT_X64='integration.test-does-not-exist\nintegration.test-unit-ratchet' ri --affected)
check "a name the tree does not register: refused, as --only refuses it" \
    "$(grep -E '^(rc=|run-integration:)' <<< "$out")" \
"rc=2
run-integration: --affected: the selector named integration.test-does-not-exist, which the x64 tree does not register"
out=$(STUB_CT_X64='pytest.tools/test_tools.py::test_tool[grep_match]\npytest.harness/test_axltest.py\ngate.check-docs' ri --affected)
check "pytest tests the selector names are run by their CTest names (a gate is verify.sh's)" \
    "$(grep -E '^(rc=|ctest-test:|ctest-prep-tests:)' <<< "$out")" \
"rc=0
ctest-test: pytest.tools/test_tools.py::test_tool[grep_match]
ctest-test: pytest.harness/test_axltest.py"
out=$(STUB_CT_X64='bogus line' ri --affected)
check "a selector line that is no CTest name of a test it runs: refused" \
    "$(grep -E '^(rc=|run-integration:)' <<< "$out")" \
"rc=2
run-integration: --affected: the selector printed a line it does not speak: bogus line"
out=$(ri --affected --affected=HEAD~1)
check "--affected twice: refused (which base?)" "$(head -2 <<< "$out")" \
"rc=2
run-integration: --affected given twice; name one base."
out=$(ri --affected --for=src/fv/axl-fv.c)
check "--affected with --for: refused" "$(head -2 <<< "$out")" \
"rc=2
run-integration: --affected and --for each name a selection; pick one."
out=$(ri --affected)
check "nothing affected: says so, exits 0, runs nothing" \
    "$(grep -E '^(rc=|ctest|run-integration:)' <<< "$out")" \
"rc=0
run-integration: --affected: no integration test affected (base HEAD $base)"
out=$(STUB_RC=3 ri --affected)
check "the selector could not judge: a refusal carrying its reason, never an empty run" \
    "$(grep -E '^(rc=|ctest|run-integration:|affected-tests:)' <<< "$out")" \
"rc=2
affected-tests: no image manifest for 0123456 (HEAD) -- build at that commit to record one
run-integration: --affected: the selector could not judge (exit 3) -- refusing rather than running nothing or everything"
out=$(ri --affected --only=test-unit-ratchet.sh)
check "--affected with --only: refused (two selections)" \
    "$(head -2 <<< "$out")" \
"rc=2
run-integration: --affected and --only each name a selection; pick one."
out=$(ri --affected=)
check "--affected= (empty): refused, not the default base" "$(head -2 <<< "$out")" \
"rc=2
run-integration: --affected= was given an EMPTY base; drop the = for HEAD, or name one."

# The one REAL run of these front ends lives in
# test-affected-frontends-selftest.sh: it runs ctest on build/x64-debug, which
# inside the suite is the suite's own run, held -- so there it was refused.

echo "=== verify.sh --affected ==="
# verify reads the selector's CTest names (--format=ctest) since S12.
: > "$STUB_LOG"
out=$(STUB_CT_X64='unit.AxlTestMem\nintegration.test-unit-ratchet' STUB_CT_AARCH64='unit.AxlTestPlatform' \
      vf --only=x64,aa64 --affected)
check "each arch runs its own selector's unit binaries (§6 V3; --only: no tests job)" \
    "$(grep -E '^(rc=|x64-ctest-test: (unit|integration)\.|aa64-ctest-test: (unit|integration)\.)' <<< "$out")" \
"rc=0
x64-ctest-test: unit.AxlTestMem
x64-ctest-test: unit.inventory
aa64-ctest-test: unit.AxlTestPlatform
aa64-ctest-test: unit.inventory"
check "...both arches asked, each of its own tree, for CTest names" "$(sort "$STUB_LOG")" \
"--tree $PROJECT_DIR/build/aa64-debug --arch AARCH64 --base HEAD --format=ctest
--tree $PROJECT_DIR/build/x64-debug --arch X64 --base HEAD --format=ctest"
out=$(vf --only=x64,aa64,lint --affected)
check "no unit binary affected: said, and the unit jobs drop out (the others still run)" \
    "$(grep -E '^(rc=|verify: --affected|x64-ctest-test: unit|aa64-ctest)' <<< "$out")" \
"rc=0
verify: --affected: no unit binary changed (base HEAD $base)"
check "...the lint job still runs" "$(grep -c '^x64-ctest-test: gate.lint$' <<< "$out")" "1"
out=$(STUB_RC=3 vf --only=x64,aa64 --affected)
check "the selector could not judge: refused with its reason" \
    "$(grep -E '^(rc=|verify:|affected-tests:)' <<< "$out")" \
"rc=2
affected-tests: no image manifest for 0123456 (HEAD) -- build at that commit to record one
verify: --affected: the selector could not judge (exit 3) -- refusing rather than running nothing or everything"
: > "$STUB_LOG"
out=$(STUB_CT_X64='unit.AxlTestMem' vf --only=x64 --affected)
check "--only=x64: only the x64 tree is asked" "$(cat "$STUB_LOG")" \
    "--tree $PROJECT_DIR/build/x64-debug --arch X64 --base HEAD --format=ctest"
out=$(STUB_CT_X64='unit.AxlTestMem\nunit.AxlTestCpuIdle' vf --only=x64 --affected)
check "a unit binary the suite deliberately skips is dropped, and said; the rest run" \
    "$(grep -E '^(rc=|verify: --affected|x64-ctest-test: unit\.)' <<< "$out")" \
"rc=0
verify: --affected: AxlTestCpuIdle is not run by the suite (test-axl.sh's skip list) -- dropped
verify: --affected: AxlTestMem (the change since HEAD)
x64-ctest-test: unit.AxlTestMem
x64-ctest-test: unit.inventory"
out=$(STUB_CT_X64='unit.AxlTestCpuIdle' vf --only=x64,lint --affected)
check "only skip-listed binaries changed: not 'no unit binary changed'" \
    "$(grep -E '^(rc=|verify: --affected)' <<< "$out")" \
"rc=0
verify: --affected: AxlTestCpuIdle is not run by the suite (test-axl.sh's skip list) -- dropped
verify: --affected: no unit binary the suite runs changed (base HEAD $base)"
out=$(vf --only=x64,aa64 --affected)
check "nothing affected and no other job: says so, exits 0, runs nothing" \
    "$(grep -E '^(rc=|verify|x64-ctest|aa64-ctest)' <<< "$out")" \
"rc=0
verify: --affected: no unit binary changed (base HEAD $base)"
out=$(vf --only=lint --affected)
check "--affected with neither a unit job nor tests: refused" "$(head -2 <<< "$out")" \
"rc=2
verify.sh: --affected chooses unit binaries and tests, but none of x64, aa64 and tests is selected -- it would narrow nothing."
out=$(vf --only=x64 --affected=)
check "--affected= (empty): refused" "$(head -2 <<< "$out")" \
"rc=2
verify.sh: --affected= was given an EMPTY base; drop the = for HEAD, or name one."
out=$(vf --only=x64 --affected --affected=HEAD~1)
check "--affected twice: refused" "$(head -2 <<< "$out")" \
"rc=2
verify.sh: --affected given twice; name one base."
out=$(STUB_CT_X64='bogus line' vf --only=x64 --affected)
check "a selector line that is no CTest name verify runs: refused" \
    "$(grep -E '^(rc=|verify)' <<< "$out")" \
"rc=2
verify: --affected: the selector printed a line it does not speak: bogus line"
out=$(vf --affected --apps=AxlTestMem)
check "--affected with --apps: refused (two selections)" \
    "$(head -2 <<< "$out")" \
"rc=2
verify.sh: --affected and --apps each name the unit binaries; pick one."
out=$(vf --only=tests)
check "--only=tests without --affected: refused (only a selection names the tests)" "$(head -2 <<< "$out")" \
"rc=2
verify.sh: the tests job is the integration and pytest tests --affected selects; give --affected"

echo "=== verify.sh --affected, THE ONE COMMAND (docs/AXL-Test-Phase2-Design.md §4.6) ==="
# No --only: the jobs are which-gates' (its porcelain jobs=, for the same
# change), the units and the integration and pytest tests the selector's, on
# both arches, in one ctest call per tree -- then qloop alone when routed.
WG="$WORK/which-gates-stub"
printf '%s\n' '#!/bin/bash' \
    'printf "%s\n" "$*" >> "$STUB_LOG"' \
    '[[ "${STUB_WG_RC:-0}" == 0 ]] || { echo "which-gates: cannot resolve" >&2; exit "$STUB_WG_RC"; }' \
    'printf "%b\n" "${STUB_WG:-jobs=}"' > "$WG"
chmod +x "$WG"
export AXL_WHICH_GATES="$WG"
PYT='pytest.tools/test_tools.py::test_tool[grep_match]'
: > "$STUB_LOG"
out=$(STUB_WG='jobs=x64,aa64,lint,gates' STUB_CT_X64="unit.AxlTestMem\nintegration.test-ctest-report\n$PYT" \
      STUB_CT_AARCH64="$PYT" vf --affected)
check "the units, the integration and pytest tests, and the routed gates, each in its tree's ONE call" \
    "$(grep -E '^(rc=|(x64|aa64)-ctest-test: (unit|integration|pytest|gate\.lint))' <<< "$out")" \
"rc=0
x64-ctest-test: unit.AxlTestMem
x64-ctest-test: unit.inventory
x64-ctest-test: gate.lint
x64-ctest-test: integration.test-ctest-report
x64-ctest-test: $PYT
aa64-ctest-test: $PYT"
check "...which-gates asked of the same change, the selector of both trees" "$(sort "$STUB_LOG")" \
"--porcelain
--tree $PROJECT_DIR/build/aa64-debug --arch AARCH64 --base HEAD --format=ctest
--tree $PROJECT_DIR/build/x64-debug --arch X64 --base HEAD --format=ctest"
check "...the prep builds the bash tests' fixtures; both trees run on the pool" \
    "$(grep -E '^(x64|aa64)-ctest-env: (AXL_PREP_TESTS|AXL_IT_POOL)=' <<< "$out")" \
"x64-ctest-env: AXL_PREP_TESTS=$PROJECT_DIR/test/integration/test-ctest-report.sh
x64-ctest-env: AXL_IT_POOL=auto
aa64-ctest-env: AXL_PREP_TESTS=
aa64-ctest-env: AXL_IT_POOL=auto"
ngx=$(AXL_IT_POOL=off ctest --test-dir build/x64-debug -N -L '^verify:gates$' | grep -c 'Test *#')
nga=$(AXL_IT_POOL=off ctest --test-dir build/aa64-debug -N -L '^verify:gates$' | grep -c 'Test *#')
check "...the gates job and no other: imggates, docs and qloop were not routed" \
    "$(grep -cE '^(x64|aa64)-ctest-test: gate\.check-' <<< "$out") $(grep -cE '^x64-ctest-test: gate\.(docs|qloop)$|^qloop-ctest' <<< "$out")" \
    "$((ngx + nga)) 0"
check "...and it says what it runs" "$(grep '^verify: --affected: runs' <<< "$out")" \
    "verify: --affected: runs x64 lint gates tests (which-gates: jobs=x64,aa64,lint,gates; the selector: 1 unit binary, 2 x64 tests, 1 aa64 test)"
check "...the unit binary is x64's alone: aa64's selector named none (§6 V3)" \
    "$(grep -E '^verify: --affected: (no|AxlTest)' <<< "$out")" \
"verify: --affected: no aa64 unit binary changed (base HEAD $base)
verify: --affected: AxlTestMem (the change since HEAD)"
out=$(STUB_WG='jobs=x64,aa64,qloop' STUB_CT_X64='unit.AxlTestLoop' vf --affected)
check "qloop, when routed, is its own call after the trees" \
    "$(grep -E '^qloop-ctest-test:' <<< "$out")" "qloop-ctest-test: gate.qloop"
out=$(STUB_WG='jobs=docs' vf --affected)
check "a docs-only change: the docs job alone, no unit or test" \
    "$(grep -E '^(rc=|verify: --affected|[a-z0-9]+-ctest-test:)' <<< "$out")" \
"rc=0
verify: --affected: no unit binary changed (base HEAD $base)
verify: --affected: runs docs (which-gates: jobs=docs; the selector: 0 unit binaries, 0 x64 tests, 0 aa64 tests)
x64-ctest-test: gate.docs"
out=$(STUB_WG='jobs=' vf --affected)
check "nothing reached at all: said, exit 0, nothing run" \
    "$(grep -E '^(rc=|verify: --affected|[a-z0-9]+-ctest)' <<< "$out")" \
"rc=0
verify: --affected: no unit binary changed (base HEAD $base)
verify: --affected: the change reaches nothing verify runs (which-gates: jobs=)"
out=$(STUB_WG_RC=2 vf --affected)
check "which-gates could not judge: refused, never everything or nothing" \
    "$(grep -E '^(rc=|verify)' <<< "$out")" \
"rc=2
verify: --affected: which-gates could not judge the change (exit 2) -- refusing rather than running nothing or everything"
out=$(STUB_WG='jobs=x64' STUB_CT_X64='integration.test-does-not-exist' vf --affected)
check "a test the tree does not register: the selector's error, refused" \
    "$(grep -E '^(rc=|verify\.sh)' <<< "$out")" \
"rc=2
verify.sh: --affected: the selector named integration.test-does-not-exist, which the x64 tree does not register"
: > "$STUB_LOG"
out=$(STUB_WG='jobs=x64' STUB_CT_X64='integration.test-ctest-report' vf '--affected=@{upstream}')
check "--affected=REF: which-gates and the selector both asked about that base" \
    "$(sort "$STUB_LOG")" \
"--porcelain @{upstream}
--tree $PROJECT_DIR/build/aa64-debug --arch AARCH64 --base @{upstream} --format=ctest
--tree $PROJECT_DIR/build/x64-debug --arch X64 --base @{upstream} --format=ctest"
out=$(STUB_WG='jobs=docs' vf --affected --no-docs)
check "--no-docs holds in the one command: docs dropped, and said" \
    "$(grep -E '^(rc=|verify: --affected: (runs|the change|--no-docs)|[a-z0-9]+-ctest-test:)' <<< "$out")" \
"rc=0
verify: --affected: --no-docs: the docs job which-gates routed is not run
verify: --affected: the change reaches nothing verify runs (which-gates: jobs=docs)"
unset AXL_WHICH_GATES
out=$(STUB_CT_X64='unit.AxlTestMem\nintegration.test-ctest-report' vf --only=tests --affected)
check "--only=tests: the tests alone -- a reached unit binary is not a stray --apps" \
    "$(grep -E '^(rc=|verify|[a-z0-9]+-ctest-test: (unit|integration))' <<< "$out")" \
"rc=0
x64-ctest-test: integration.test-ctest-report"
out=$(vf --only=tests --affected)
check "--only=tests, nothing reached: said, never silent" \
    "$(grep -E '^(rc=|verify)' <<< "$out")" \
"rc=0
verify: --affected: no integration or pytest test reached (base HEAD $base)"
out=$(vf --only=lint,tests --affected)
check "--only=lint,tests, no test reached: said, and lint still runs" \
    "$(grep -E '^(rc=|verify: --affected)' <<< "$out")|$(grep -c '^x64-ctest-test: gate.lint$' <<< "$out")" \
"rc=0
verify: --affected: no integration or pytest test reached (base HEAD $base)|1"

echo
echo "affected front ends: $PASS passed, $FAIL failed"
[[ $FAIL -eq 0 ]]
