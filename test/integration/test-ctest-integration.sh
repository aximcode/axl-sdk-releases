#!/bin/bash
# test-meta: arch=none needs=cmake,ctest,jq est=70 local-only=0 builds=build.ninja
# test-ctest-integration.sh -- the integration scripts are CTest tests
# (slice 5a step 2, docs/AXL-Build-System-Design.md §10.8).
#
# Each debug build tree registers, at CTEST time (TEST_INCLUDE_FILES runs
# lib/discover.sh --emit-ctest, the way gtest_discover_tests works), one
# test per integration script its arch runs, named integration.<script>,
# run through lib/run-one.sh, with:
#   LABELS            integration, arch:<x64|aa64|none>, needs:<tool>...,
#                     local-only, guest:<class>
#   COST              est=, for a test the tree's CTestCostData.txt does not
#                     name (ctest starts the costliest first, by its measured
#                     average when it has one -- and ignores that average for
#                     any test with a COST)
#   PROCESSORS        cpu= (default 1), the slots of -j it holds
#   TIMEOUT           AXL_IT_TIMEOUT from the environment, else 900
#   SKIP_RETURN_CODE  77
#   FIXTURES_REQUIRED integration.prep -- the suite's build-once prep
#                     step, as a FIXTURES_SETUP test
# arch=none (host-only) tests register in the x64 tree only, so a run of both
# trees runs each once.
#
# Reads the real build/x64-debug and build/aa64-debug trees with `ctest -N`
# (nothing runs), then RUNS a stub directory (AXL_IT_DIR) -- a pass, a skip
# and a fail -- through ctest, which proves discovery happens at ctest time
# (no reconfigure) and that run-one.sh's verdicts reach CTest. Boots nothing.
# The registration's pool -- guests as a CTest resource, and the resource
# spec asked of the run's pool -- is test-ctest-pool-resource.sh's: its
# deliberate waits on silent stub services took this test past CI's limit.
#
# Usage: ./test/integration/test-ctest-integration.sh

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -uo pipefail

# It deletes and rewrites the tree's resource spec, and reads other files the
# tree's every ctest listing writes: in the shared trees that raced the rest
# of the suite (without the spec, ctest runs NO test). So it runs itself in a
# project of its own, both trees configured.
# shellcheck source=lib/private-tree.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib/private-tree.sh"
private_reexec "$0" "$@"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"
# The source tree the registration is of: here the project is a private one,
# a link farm of it, whose trees are configured from the real root.
SRC_ROOT="$(dirname "$(readlink -f "$PROJECT_DIR/CMakeLists.txt")")"
# The CMake CI and the release use, run alone or under the suite
# (scripts/axl-cmake-pin.sh): a local pass must be the one CI would see.
source "$PROJECT_DIR/scripts/axl-cmake-pin.sh"
axl_use_pinned_cmake || exit 1

WORK="$(mktemp -d -t axl-ctest-it.XXXXXXXX)"
axl_trap_exit 'rm -rf "$WORK"'

# shellcheck source=lib/ctest-registration-lib.sh
source "$SCRIPT_DIR/lib/ctest-registration-lib.sh"
ctest_reg_configure x64 aa64

# listed TREE [ENV...] -> the integration.* test names ctest registers, sorted.
listed() {
    local tree="$1"; shift
    env "$@" ctest --test-dir "$PROJECT_DIR/$tree" -N -L '^integration$' 2>/dev/null \
        | sed -n 's/^ *Test *#[0-9]*: \(integration\.test-[^ ]*\)$/\1/p' | sort
}
# discovered ARCH -> what discover.sh selects, as CTest names.
discovered() {
    local f b
    while IFS= read -r f; do
        b=$(basename "$f" .sh)
        if [[ "$1" == AARCH64 && "$(test_meta_field "$f" arch)" == none ]]; then continue; fi
        echo "integration.$b"
    done < <(discover_tests --arch "$1" --include-local-only) | sort
}

echo "=== registration: one CTest test per script the arch runs ==="
x_list=$(listed build/x64-debug); a_list=$(listed build/aa64-debug)
x_want=$(discovered X64); a_want=$(discovered AARCH64)
check "x64 tree: the registered tests are exactly discovery's ($(grep -c . <<< "$x_want"))" \
    "$(diff <(echo "$x_list") <(echo "$x_want") >/dev/null && echo same || echo differ)" "same"
check "aa64 tree: the registered tests are exactly discovery's, minus arch=none ($(grep -c . <<< "$a_want"))" \
    "$(diff <(echo "$a_list") <(echo "$a_want") >/dev/null && echo same || echo differ)" "same"
check "more than 150 registered on x64 (a parser that matched nothing is not 'same')" \
    "$(( $(grep -c . <<< "$x_list") > 150 ))" "1"
check "an arch=none test (test-axl-build-backend) is in the x64 tree" \
    "$(grep -cx 'integration.test-axl-build-backend' <<< "$x_list")" "1"
check "...and not in the aa64 tree" \
    "$(grep -cx 'integration.test-axl-build-backend' <<< "$a_list")" "0"
check "the build-once step is registered (integration.prep)" \
    "$(ctest --test-dir "$PROJECT_DIR/build/x64-debug" -N -R '^integration\.prep$' 2>/dev/null | grep -c 'integration.prep')" "1"

echo "=== a test's properties come from its test-meta header ==="
# test-tar-qemu.sh: est known, no needs, a pool class (its guest: label);
# test-sshd-flags-qemu has needs.
sorted() { tr ';' '\n' <<< "$1" | sort | paste -sd';' -; }   # a label set, order-free
# The tree's own cost data decides whether a test HAS a COST, and this tree
# may or may not have run before: AXL_IT_COST_DATA points the registration at
# a file this test controls, and an absent one is "never measured".
tar=$(AXL_IT_COST_DATA="$WORK/no-cost-data" props build/x64-debug integration.test-tar-qemu)
est=$(test_meta_field "$SCRIPT_DIR/test-tar-qemu.sh" est)
tar_guest=$(test_meta_field "$SCRIPT_DIR/test-tar-qemu.sh" guest)
check "LABELS: integration, its arch and its pool class" "$(sed -n 's/^LABELS=//p' <<< "$tar")" \
    "$(sorted "integration;arch:$(test_meta_field "$SCRIPT_DIR/test-tar-qemu.sh" arch)${tar_guest:+;guest:$tar_guest}")"
check "...(a control: the test it reads leases a class, so the guest: label is pinned)" \
    "${tar_guest:-none}" "mount"
check "COST is its est= when the cost data has never measured it" \
    "$(sed -n 's/^COST=//p' <<< "$tar" | cut -d. -f1)" "$est"
# Measured, it has NO COST property, so ctest orders it by the measurement.
printf 'integration.prep 3 50\nintegration.test-tar-qemu 4 3.5\n---\nintegration.test-tar-qemu\n' > "$WORK/cost-data"
measured=$(AXL_IT_COST_DATA="$WORK/cost-data" props build/x64-debug integration.test-tar-qemu)
check "...and none once the cost data has measured it (ctest's average orders it)" \
    "$(grep -c '^COST=' <<< "$measured")" "0"
# Control: the same listing DID describe the test, so the missing COST is a
# verdict and not an empty answer.
check "...(control: that listing still carries the test's LABELS)" \
    "$(grep -c '^LABELS=' <<< "$measured")" "1"
# ctest abandons the whole file at the first line with fewer than three
# fields, so the registration must not claim a measurement past one.
printf 'integration.prep 3 50\ngarbage\nintegration.test-tar-qemu 4 3.5\n---\n' > "$WORK/cost-data-bad"
check "...but est= again past a line ctest would stop reading at" \
    "$(AXL_IT_COST_DATA="$WORK/cost-data-bad" props build/x64-debug integration.test-tar-qemu | sed -n 's/^COST=//p' | cut -d. -f1)" "$est"
# ctest's listing omits a PROCESSORS of 1, its own default: absent reads as 1.
_p=$(sed -n 's/^PROCESSORS=//p' <<< "$tar")
check "PROCESSORS is its cpu= (default 1)" "${_p:-1}" "1"
# A test that declares one: the registration carries the measured budget.
cpu_t=$(grep -l '^# test-meta:.* cpu=[2-9]' "$SCRIPT_DIR"/test-*.sh | head -1)
check "a cpu= test exists to check (a grep that matched nothing is not a pass)" \
    "$([[ -n "$cpu_t" ]] && echo yes)" "yes"
check "...and its PROCESSORS is that cpu=" \
    "$(props build/x64-debug "integration.$(basename "$cpu_t" .sh)" | sed -n 's/^PROCESSORS=//p')" \
    "$(test_meta_field "$cpu_t" cpu)"
# ctest's TIMEOUT is a BACKSTOP above everything run-one.sh can legitimately
# take -- a pooled attempt, its booted rerun after a pool miss, and the retry,
# each under the test's own limit, plus the 3 s drain -- so that limit always
# fires first and run-one.sh / run-qemu.sh get to report and clean up. It was
# limit + 30 while ctest's --repeat did the retrying; with the retry inside
# run-one, that killed a slow or hung test partway through its retry.
check "TIMEOUT defaults to 3 x 900 + 36" "$(sed -n 's/^TIMEOUT=//p' <<< "$tar" | cut -d. -f1)" "2736"
check "...and the test's own limit is 900" \
    "$(sed -n 's/^ENVIRONMENT=//p' <<< "$tar" | tr ';' '\n' | grep -c '^AXL_TEST_TIMEOUT=900$')" "1"
check "it runs with a per-tree temp base (AXL_QEMU_TMPDIR)" \
    "$(sed -n 's/^ENVIRONMENT=//p' <<< "$tar" | tr ';' '\n' | grep -c '^AXL_QEMU_TMPDIR=/.*/axl-ct-')" "1"
check "SKIP_RETURN_CODE is 77" "$(sed -n 's/^SKIP_RETURN_CODE=//p' <<< "$tar")" "77"
check "it requires the build-once and temp-base fixtures" \
    "$(sed -n 's/^FIXTURES_REQUIRED=//p' <<< "$tar")" "integration.prep;integration.tmp"
# The runner's tests run from the source root; ctest's default cwd is the
# build tree's test/integration, where a test's `cmake --preset` found no
# presets (test-cmake-ccache.sh failed exactly so on the first ctest run).
check "it runs from the source root, as under the runner" \
    "$(sed -n 's/^WORKING_DIRECTORY=//p' <<< "$tar")" "$SRC_ROOT"
check "it runs through lib/run-one.sh" \
    "$(sed -n 's/^COMMAND=//p' <<< "$tar" | grep -c 'lib/run-one.sh .*test-tar-qemu.sh$')" "1"
check "AXL_IT_TIMEOUT sets TIMEOUT at ctest time (no reconfigure)" \
    "$(AXL_IT_TIMEOUT=240 props build/x64-debug integration.test-tar-qemu | sed -n 's/^TIMEOUT=//p' | cut -d. -f1)" "756"
# A test with several needs= tools, and a guest= test: their labels.
needs_t=""; guest_t=$(first_guest_test)
for f in "$SCRIPT_DIR"/test-*.sh; do
    discover_is_test_name "$(basename "$f")" || continue
    [[ -z "$needs_t" && "$(test_meta_field "$f" needs)" == *,* \
       && "$(test_meta_field "$f" arch)" != aa64 ]] && needs_t=$f
done
gb=$(basename "$guest_t" .sh)   # the test presets' cases below read it too
want_labels() {   # want_labels SCRIPT -> its expected label set, sorted
    local f="$1" l n
    l="integration;arch:$(test_meta_field "$f" arch)"
    [[ "$(test_meta_field "$f" local-only)" == 1 ]] && l+=";local-only"
    for n in $(tr ',' ' ' <<< "$(test_meta_field "$f" needs)"); do l+=";needs:$n"; done
    [[ -n "$(test_meta_pool_class "$f")" ]] && l+=";guest:$(test_meta_pool_class "$f")"
    sorted "$l"
}
for f in "$needs_t" "$guest_t"; do
    if [[ -z "$f" ]]; then
        check "a needs=a,b test and a guest= test exist to check labels on" "missing" "both"
        continue
    fi
    b=$(basename "$f" .sh)
    check "LABELS from its header: needs:<tool> each, local-only, guest: ($b)" \
        "$(props build/x64-debug "integration.$b" | sed -n 's/^LABELS=//p')" "$(want_labels "$f")"
done

echo "=== discovery at ctest time: a stub directory runs through run-one.sh ==="
S="$WORK/stubs"; mkdir -p "$S/lib"
cp "$SCRIPT_DIR"/lib/discover.sh "$SCRIPT_DIR"/lib/test-cache.sh "$S/lib/"
mk() {   # mk NAME EXIT
    printf '#!/bin/bash\n# test-meta: arch=both needs= est=1 local-only=0\necho "stub %s"\nexit %s\n' "$1" "$2" \
        > "$S/test-$1.sh"
    chmod +x "$S/test-$1.sh"
}
mk ctstub-pass 0; mk ctstub-skip 77; mk ctstub-fail 1
rm -f "$PROJECT_DIR/build/x64-debug/integration-logs-stub/_prebuild.log"
# A stub run must never touch a REAL run's manifest: the registration's own
# test runs INSIDE real runs, and it once emptied theirs.
real_manifest="$PROJECT_DIR/build/x64-debug/integration-logs/_prebuilt"
before=$(sha256sum "$real_manifest" 2>/dev/null; stat -c %Y "$real_manifest" 2>/dev/null)
check "with AXL_IT_DIR, ctest lists exactly the 3 stubs (plus prep and the temp-base pair)" \
    "$(AXL_IT_DIR="$S" ctest --test-dir "$PROJECT_DIR/build/x64-debug" -N 2>/dev/null \
        | grep -cE 'Test +#[0-9]+: integration\.test-')" "3"
out=$(AXL_IT_DIR="$S" AXL_IT_CACHE=0 ctest --test-dir "$PROJECT_DIR/build/x64-debug" \
        -R '^integration\.(prep|test-ctstub-)' --no-tests=error 2>&1); rc=$?
# RESULT lines only ("N/M Test #K: name ... Passed"), not the "Start" lines.
results=$(grep -E '^ *[0-9]+/[0-9]+ Test +#[0-9]+: ' <<< "$out")
status() { grep -E "integration\.$1 " <<< "$results" | grep -oE 'Passed|Skipped|\*\*\*Failed' | sed -n 1p; }
check "the stub directory's tests are registered with no reconfigure" \
    "$(grep -cE 'integration\.test-ctstub-' <<< "$results")" "3"
check "a passing test: Passed" "$(status test-ctstub-pass)" "Passed"
check "exit 77: Skipped (SKIP_RETURN_CODE)" "$(status test-ctstub-skip)" "Skipped"
check "a failing test: Failed" "$(status test-ctstub-fail)" "***Failed"
check "the prep fixture ran first and passed" "$(status prep)" "Passed"
check "ctest exits non-zero for the failure" "$(( rc != 0 ))" "1"
real_tmp=$(props build/x64-debug integration.test-tar-qemu | sed -n 's/^ENVIRONMENT=//p' | tr ';' '\n' | sed -n 's/^AXL_QEMU_TMPDIR=//p')
stub_tmp=$(AXL_IT_DIR="$S" props build/x64-debug integration.test-ctstub-pass | sed -n 's/^ENVIRONMENT=//p' | tr ';' '\n' | sed -n 's/^AXL_QEMU_TMPDIR=//p')
check "a stub run's temp base is not the real run's (its cleanup removed it once)" \
    "$([[ -n "$real_tmp" && -n "$stub_tmp" && "$real_tmp" != "$stub_tmp" ]] && echo apart || echo "same:$real_tmp")" "apart"
check "the stub run left the real run's manifest alone" \
    "$(sha256sum "$real_manifest" 2>/dev/null; stat -c %Y "$real_manifest" 2>/dev/null)" "$before"
check "the stub prep built nothing (its own log directory has no pre-build log)" \
    "$([[ -e "$PROJECT_DIR/build/x64-debug/integration-logs-stub/_prebuild.log" ]] && echo built || echo none)" "none"

# RETRIES LIVE IN run-one.sh (--retry), never in ctest's --repeat, which
# repeats EVERY test: the unit ratchet's retry found its counts consumed and
# erased a failed judgement as PARTIAL, and a judged qloop FAIL could be
# retried into a pass (decided 2026-11-06, design §10.8). One ctest run of a
# failing stub: two attempts, the first one's log kept.
SL="$PROJECT_DIR/build/x64-debug/integration-logs-stub"
rm -f "$SL/test-ctstub-fail.sh.attempt1.log"
rout=$(AXL_IT_DIR="$S" AXL_IT_CACHE=0 ctest --test-dir "$PROJECT_DIR/build/x64-debug" \
    -R '^integration\.test-ctstub-fail$' --output-on-failure 2>&1)
check "a failing integration test is retried once, inside run-one (one ctest run)" \
    "$(grep -c '^stub ctstub-fail$' "$SL/test-ctstub-fail.sh.attempt1.log" 2>/dev/null || echo missing)" "1"
check "...and reported FAIL after the retry" \
    "$(grep -cE 'test-ctstub-fail\.sh FAIL [0-9]+s \(after retry\)' <<< "$rout")" "1"
check "every integration test is registered through run-one.sh --retry" \
    "$(props build/x64-debug integration.test-tar-qemu | sed -n 's/^COMMAND=//p' | grep -c 'run-one\.sh --retry .*/test-tar-qemu\.sh$')" "1"
check "...and no test preset repeats tests (units, the ratchet, gates and qloop are never retried)" \
    "$(jq '[.testPresets[] | select(.execution.repeat)] | length' "$PROJECT_DIR/CMakePresets.json")" "0"
# A later run's own attempt cannot be mistaken for this one's: run-one clears
# a test's attempt-1 log as it starts, and writes one only on a retry.
printf 'stale\n' > "$SL/test-ctstub-pass.sh.attempt1.log"
printf 'stale\n' > "$SL/test-ctstub-pass.sh.pool-miss.log"
AXL_IT_DIR="$S" AXL_IT_CACHE=0 ctest --test-dir "$PROJECT_DIR/build/x64-debug" \
    -R '^integration\.test-ctstub-pass$' >/dev/null 2>&1
check "a run that passes first time leaves no earlier run's attempt-1 log" \
    "$([[ -e "$SL/test-ctstub-pass.sh.attempt1.log" ]] && echo stale || echo cleared)" "cleared"
check "...nor an earlier run's pool-miss log" \
    "$([[ -e "$SL/test-ctstub-pass.sh.pool-miss.log" ]] && echo stale || echo cleared)" "cleared"

echo "=== ctest's TIMEOUT backstop: SIGTERM, a grace, then the KILL ==="
# ctest's TIMEOUT used to KILL the test's process tree outright, so no
# cleanup ran: podman containers (conmon is not in the tree) and pool leases
# outlived it. TIMEOUT_SIGNAL_NAME SIGTERM sends a TERM first, to the test's
# OWN process only, and KILLs the tree TIMEOUT_SIGNAL_GRACE_PERIOD later.
# Only where that process ACTS on it: run-one.sh and pool-or-boot.sh pass it
# on (lib/fwd-signal.sh), test-axl.sh handles it itself (common-test.sh).
# A pytest test (pytest.<dir>/<file>[::<test>], cmake/AxlPytest.cmake) too:
# the axltest plugin turns the TERM into an interrupt that releases its lease.
# Every other test -- the gates, the prep, the fixtures -- keeps the KILL:
# its process is a script that a TERM kills on the spot, which would orphan
# its children (ninja, clang-tidy) beyond the KILL's reach.
GRACE=30
TERM_TESTS='^(integration\.test-|unit\.Axl|unit-mp\.Axl|unit\.one-boot$|pytest\.[^/]+/)'
term_props() {   # term_props TREE [ENV...] -> "<TERM tests> <lacking SIGTERM> <lacking the grace> <others> <others WITH it>"
    local tree="$1"; shift
    env "$@" ctest --test-dir "$PROJECT_DIR/$tree" --show-only=json-v1 2>/dev/null \
        | jq -r --argjson g "$GRACE" --arg re "$TERM_TESTS" '
            [.tests[] | {n: .name} + ((.properties // []) | from_entries)] as $all
            | [$all[] | select(.n | test($re))] as $t
            | [$all[] | select(.n | test($re) | not)] as $o
            | "\($t | length) \([$t[] | select(.TIMEOUT_SIGNAL_NAME != "SIGTERM")] | length) \([$t[] | select(.TIMEOUT_SIGNAL_GRACE_PERIOD != $g)] | length) \($o | length) \([$o[] | select(.TIMEOUT_SIGNAL_NAME != null)] | length)"'
}
for tr in x64-debug aa64-debug; do
    read -r tn tsig tgr on osig <<< "$(term_props "build/$tr")"
    check "$tr: every integration test and unit run gets SIGTERM and a ${GRACE}s grace (${tn:-0} of them)" \
        "$(( ${tn:-0} > 100 )) ${tsig:-?} ${tgr:-?}" "1 0 0"
    check "$tr: ...and no other test does (${on:-0} keep the KILL)" "$(( ${on:-0} > 10 )) ${osig:-?}" "1 0"
done
check "...and so does a stub directory's test (the backstop case below runs one)" \
    "$(term_props build/x64-debug AXL_IT_DIR="$S" | cut -d' ' -f1-3)" "3 0 0"
check "AXL_IT_BACKSTOP replaces the computed backstop (the seam the case below uses)" \
    "$(AXL_IT_BACKSTOP=4 props build/x64-debug integration.test-tar-qemu | sed -n 's/^TIMEOUT=//p' | cut -d. -f1)" "4"

# The backstop firing on a test that is still running: a stub whose TERM
# handler is its cleanup -- it ends a guest stand-in it started in a SESSION
# of its own (a group kill cannot reach it, as none reaches a pooled guest or
# a container) and hands back a "lease" file -- under a tiny backstop and a
# test limit far above it. The handler records WHEN it ran: the test's own
# limit sends a TERM too (30 s in), and that one must not pass for ctest's.
S2="$WORK/stubs-hang"; mkdir -p "$S2/lib"
cp "$SCRIPT_DIR"/lib/discover.sh "$SCRIPT_DIR"/lib/test-cache.sh "$S2/lib/"
# A copy of sleep(1) at a path of its own, so `pgrep -f "^$GUEST "` names it
# alone -- and still CALLED sleep: uutils coreutils (Ubuntu 26.04) is one
# multicall binary that picks the utility by its file name, so a copy renamed
# ctstub-guest refused to run, exit 1, and the stub had no guest to hang on.
GUEST="$WORK/ctstub-guest/sleep"; mkdir -p "${GUEST%/*}"; cp "$(command -v sleep)" "$GUEST"
LEASE="$WORK/ctstub-lease"; MARK="$WORK/ctstub-mark"
cat > "$S2/test-ctstub-hang.sh" <<SH
#!/bin/bash
# test-meta: arch=both needs= est=1 local-only=0
echo held > "$LEASE"
setsid "$GUEST" 300 &
guest=\$!
# ...and one it has lost track of: orphaned at once, so reparented to
# run-one.sh (its subreaper), as a background guest's owner is when the TERM
# lands mid-launch. Only run-one can end it.
( setsid "$GUEST" 301 & )
trap 'echo "TERM handled \$SECONDS s in" > "$MARK"; kill "\$guest"; rm -f "$LEASE"; exit 143' TERM
"$GUEST" 300
SH
chmod +x "$S2/test-ctstub-hang.sh"
rm -f "$MARK" "$LEASE"
t0=$SECONDS
hout=$(AXL_IT_DIR="$S2" AXL_IT_CACHE=0 AXL_IT_TIMEOUT=30 AXL_IT_BACKSTOP=3 \
    ctest --test-dir "$PROJECT_DIR/build/x64-debug" -R '^integration\.test-ctstub-hang$' \
    -FS integration.prep --output-on-failure 2>&1)
htook=$(( SECONDS - t0 ))
sleep 1
check "the backstop timed the test out (ctest: Timeout)" \
    "$(grep -cE 'Test +#[0-9]+: integration\.test-ctstub-hang \.+\*\*\*Timeout' <<< "$hout")" "1"
check "...its SIGTERM reached the test, whose cleanup ran, at the backstop (under 10 s in, not the 30 s limit)" \
    "$(sed -E 's/ [0-9] s in$/ at the backstop/' "$MARK" 2>/dev/null)" "TERM handled at the backstop"
check "...handing back its lease" "$([[ -e "$LEASE" ]] && echo held || echo released)" "released"
check "...and ending the guest it started in another session, and the one it lost (no orphan)" \
    "$(pgrep -fc -- "^$GUEST " 2>/dev/null || true)" "0"
check "...promptly: ctest did not wait out the ${GRACE}s grace (${htook}s)" "$(( htook < 3 + GRACE / 2 ))" "1"
check "...and run-one says the test was stopped, not how it did" \
    "$(grep -cxE '  test-ctstub-hang\.sh FAIL [0-9]+s \(stopped by SIGTERM from outside -- not its own 30s limit, and not a verdict\)' <<< "$hout")" "1"
# An orphan the cases above failed to end must not outlive this test.
for p in $(pgrep -f -- "^$GUEST " 2>/dev/null); do kill -KILL "$p" 2>/dev/null; done

echo "=== the prep builds only what the run can run ==="
# CTest hands the prep EVERY registered test (it cannot hand a fixture the
# selection), so under x64-ci -- local-only tests excluded -- the prep built
# their fixtures too, and one of those breaking would fail every CI test
# over a test CI never runs. The preset says so (AXL_PREP_SKIP_LOCAL=1) and
# the prep drops them. Driven through suite-prep.sh's own stub seams: a stub
# tree whose axl-build.sh records what it is asked to build.
P="$WORK/prep"; PT="$WORK/prep-tree"; mkdir -p "$P" "$PT/scripts"
printf '#!/bin/bash\n# test-meta: arch=x64 needs= est=1 local-only=1 builds=lo-only-fixture\nexit 0\n' > "$P/test-lo.sh"
printf '#!/bin/bash\n# test-meta: arch=x64 needs= est=1 local-only=0 builds=ci-fixture\nexit 0\n' > "$P/test-ci.sh"
printf '#!/bin/bash\n[[ "$1" == --env-fingerprint ]] && { echo fp; exit 0; }\necho "$*" >> "%s/built"\n' "$WORK" > "$PT/scripts/axl-build.sh"
chmod +x "$P"/*.sh "$PT/scripts/axl-build.sh"
printf 'NON_ARTIFACT_GOALS = check-x\n' > "$PT/scripts/axl-lists.conf"
prep_built() {   # [ENV...] -> what the prep asked to build
    rm -f "$WORK/built"
    env RUN_INTEGRATION_DIR="$P" RUN_PROJECT_DIR="$PT" AXL_PREBUILT_MANIFEST="$WORK/prep-manifest" \
        AXL_PREP_LOGDIR="$WORK/prep-logs" "$@" bash "$SCRIPT_DIR/lib/suite-prep.sh" "$P/test-lo.sh" "$P/test-ci.sh" \
        > /dev/null 2>&1
    sort "$WORK/built" 2>/dev/null | paste -sd'|' -
}
check "control: the prep builds every test's fixtures" "$(prep_built)" "ARCH=x64 ci-fixture lo-only-fixture"
check "AXL_PREP_SKIP_LOCAL=1: the local-only test's fixture is not built" "$(prep_built AXL_PREP_SKIP_LOCAL=1)" "ARCH=x64 ci-fixture"
check "x64-ci sets AXL_PREP_SKIP_LOCAL=1" \
    "$(jq -r '.testPresets[] | select(.name == "x64-ci") | .environment.AXL_PREP_SKIP_LOCAL' "$PROJECT_DIR/CMakePresets.json")" "1"

echo "=== what a front end hands the run (step 6, decision 1) ==="
# AXL_IT_LOGDIR: the run's logs, tallies and prep manifest go to a directory
# of the front end's choosing -- a fresh one per run, as the runner's were --
# instead of the tree's shared integration-logs, where every earlier run's
# logs sit beside this one's. The registration cache stays in the tree.
RL="$WORK/runlogs"; mkdir -p "$RL"
AXL_IT_DIR="$S" AXL_IT_LOGDIR="$RL" AXL_IT_CACHE=0 ctest --test-dir "$PROJECT_DIR/build/x64-debug" \
    -R '^integration\.test-ctstub-pass$' >/dev/null 2>&1
check "AXL_IT_LOGDIR: the test's log is written there" \
    "$(grep -c '^stub ctstub-pass$' "$RL/test-ctstub-pass.sh.log" 2>/dev/null || echo missing)" "1"
check "...and so is the prep's manifest" "$([[ -f "$RL/_prebuilt" ]] && echo there || echo missing)" "there"
check "...while the registration cache stays in the tree" \
    "$([[ -f "$PROJECT_DIR/build/x64-debug/integration-logs-stub/axl-integration-tests.cmake" ]] && echo tree || echo moved)" "tree"
# AXL_PREP_TESTS: the scripts this run selected, so the prep builds their
# fixtures only. Set and EMPTY means "no integration test was selected" (a
# unit-only run): the shared targets, no fixture, no restage.
check "AXL_PREP_TESTS: only the selected test's fixture is built" \
    "$(prep_built AXL_PREP_TESTS="$P/test-ci.sh")" "ARCH=x64 ci-fixture"
check "...and set but empty builds no fixture at all" "$(prep_built AXL_PREP_TESTS=)" ""
# AXL_IT_QEMU_TMPDIR: a caller's temp base is used as-is, and NEVER removed
# -- the runner's rule for an AXL_QEMU_TMPDIR it was handed. So the temp-base
# fixture pair does not own it.
QB="$WORK/qbase"; mkdir -p "$QB"
check "AXL_IT_QEMU_TMPDIR: tests get it as their AXL_QEMU_TMPDIR" \
    "$(AXL_IT_QEMU_TMPDIR="$QB" props build/x64-debug integration.test-tar-qemu | sed -n 's/^ENVIRONMENT=//p' | tr ';' '\n' | grep -cx "AXL_QEMU_TMPDIR=$QB")" "1"
AXL_IT_DIR="$S" AXL_IT_QEMU_TMPDIR="$QB" AXL_IT_LOGDIR="$RL" AXL_IT_CACHE=0 \
    ctest --test-dir "$PROJECT_DIR/build/x64-debug" -R '^integration\.test-ctstub-pass$' >/dev/null 2>&1
check "...and a run leaves it in place, with no owner file written into it" \
    "$([[ -d "$QB" ]] && echo kept || echo removed) $(ls -A "$QB" | wc -l)" "kept 0"

# AXL_IT_CACHE_DIR: a private skip cache (the runner self-test's stub runs
# must not write the real one), as RUN_TEST_CACHE_DIR was for the runner.
check "AXL_IT_CACHE_DIR: tests get it as their AXL_TEST_CACHE" \
    "$(AXL_IT_CACHE_DIR="$WORK/cache" props build/x64-debug integration.test-tar-qemu | sed -n 's/^ENVIRONMENT=//p' | tr ';' '\n' | grep -cx "AXL_TEST_CACHE=$WORK/cache")" "1"

# The artifact gates carry their own label: verify.sh's imggates job selects
# by it. Exactly these -- the gates that read the tree's images and archives
# (a mislabelled one would run before, or without, what it reads).
check "the artifact gates, and only they, carry the artifact label (x64 tree)" \
    "$(ctest --test-dir "$PROJECT_DIR/build/x64-debug" -N -L '^artifact$' 2>/dev/null | sed -nE 's/.*Test +#[0-9]+: gate\.(check-.*)$/\1/p' | sort | paste -sd' ')" \
    "check-bss-clear check-ctors check-libc-overlap check-log-linkage check-minimal-size check-no-avx check-nx-compat check-pack-optin check-pe-stripped check-reloc-coverage check-size-gate-paths"
# aa64 reads its own images: everything above but the x86-only AVX scan and
# check-size-gate-paths (x64's derivation). pe-stripped joined once pe-set-debug
# stopped leaving objcopy's string table for `.rela.dyn` behind.
check "the artifact gates, and only they, carry the artifact label (aa64 tree)" \
    "$(ctest --test-dir "$PROJECT_DIR/build/aa64-debug" -N -L '^artifact$' 2>/dev/null | sed -nE 's/.*Test +#[0-9]+: gate\.(check-.*)$/\1/p' | sort | paste -sd' ')" \
    "check-bss-clear check-ctors check-libc-overlap check-log-linkage check-minimal-size check-nx-compat check-pack-optin check-pe-stripped check-reloc-coverage"

echo "=== the one-boot unit run (verify.sh's x64/aa64 jobs) ==="
# Every binary in ONE guest per arch, as test-axl.sh ran them for verify.sh:
# per-binary runs made verify 357 s against 162 s (49 boots per arch, TCG on
# aa64), so verify selects this (Mike, 2026-11-06). Labelled unit-boot, never
# unit -- the suite presets run the per-binary tests and leave this out.
ob=$(props build/x64-debug unit.one-boot)
# (not pooled here: verify's x64 job, so verify:x64 -- §4.2.2, pinned below)
check "x64: unit.one-boot runs test-axl.sh's one boot, labelled unit-boot" \
    "$(sed -n 's/^COMMAND=//p' <<< "$ob" | grep -c 'test-axl\.sh --arch X64$') $(sed -n 's/^LABELS=//p' <<< "$ob")" \
    "1 arch:x64;unit-boot;verify:x64"
envof() { sed -n 's/^ENVIRONMENT=//p' <<< "$1" | tr ';' '\n' | grep -cx "$2" | tr -d ' '; }
# One variable at a time: a count over an alternation passes when one goes
# missing and another appears (TEST_SKIP_RATCHET in for TEST_TIMEOUT_SCALE).
check "x64 writes the ratchet: no TEST_SKIP_RATCHET" "$(envof "$ob" 'TEST_SKIP_RATCHET=.*')" "0"
check "...and declares no scale of its own (the front end does, below)" \
    "$(envof "$ob" 'TEST_TIMEOUT_SCALE=.*') $(envof "$ob" 'TEST_BUDGET_SCALE=.*')" "0 0"
oba=$(props build/aa64-debug unit.one-boot)
check "aa64: unit.one-boot never writes the ratchet (TEST_SKIP_RATCHET=1, which also skips its judge and budget)" \
    "$(envof "$oba" 'TEST_SKIP_RATCHET=1')" "1"
# THE SCALES, run for real: the registered command with a stub in place of
# test-axl.sh, which prints what it was handed. Strict (1) unless the front
# end says it is sharing the box -- a lone `ctest -R unit.one-boot` judges the
# real budget, as a lone `verify.sh --only=x64` did.
obstub="$WORK/ob-stub.sh"
printf '#!/bin/bash\necho "T=${TEST_TIMEOUT_SCALE-unset} B=${TEST_BUDGET_SCALE-unset} ARGS=$*"\n' > "$obstub"
chmod +x "$obstub"
mapfile -t obcmd < <(ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 -R '^unit.one-boot$' 2>/dev/null \
    | jq -r '.tests[] | select(.name == "unit.one-boot") | .command[]' \
    | sed "s#^.*/test/integration/test-axl\.sh\$#$obstub#")
check "the stub stands in for test-axl.sh (control)" "$(printf '%s\n' "${obcmd[@]}" | grep -cx "$obstub")" "1"
check "unit.one-boot alone is strict: both scales 1" \
    "$(env -u AXL_UNIT_TIMEOUT_SCALE -u AXL_UNIT_BUDGET_SCALE "${obcmd[@]}")" "T=1 B=1 ARGS=--arch X64"
check "...and takes the front end's AXL_UNIT_TIMEOUT_SCALE / AXL_UNIT_BUDGET_SCALE" \
    "$(AXL_UNIT_TIMEOUT_SCALE=2 AXL_UNIT_BUDGET_SCALE=1.40 "${obcmd[@]}")" "T=2 B=1.40 ARGS=--arch X64"
check "...and so do the plain tree presets: one tree run never runs the unit suite twice" \
    "$(for pr in x64-debug aa64-debug; do (cd "$PROJECT_DIR" && ctest --preset "$pr" --show-only=json-v1 2>/dev/null) | jq -r '.tests[].name' | grep -cx 'unit.one-boot'; done | paste -sd' ')" "0 0"
check "the suite presets leave it out (they run the per-binary tests)" \
    "$(for pr in x64-suite aa64-suite; do (cd "$PROJECT_DIR" && ctest --preset "$pr" --show-only=json-v1 2>/dev/null) | jq -r '.tests[].name' | grep -cx 'unit.one-boot'; done | paste -sd' ')" "0 0"

echo "=== two stub registrations never share one cache at once ==="
# Every AXL_IT_DIR run registers into the same integration-logs-stub cache,
# so two tests that drive stub directories, run side by side under ctest -j,
# rewrite each other's registration between its write and its include.
lock_of() { props build/x64-debug "integration.$1" | sed -n 's/^RESOURCE_LOCK=//p' | tr ';' '\n' | grep -cx it-stub; }
check "test-ctest-integration takes the it-stub lock" "$(lock_of test-ctest-integration)" "1"
check "test-check-test-est takes it too" "$(lock_of test-check-test-est)" "1"
check "...and test-ctest-pool-resource (its stub guests)" \
    "$(lock_of test-ctest-pool-resource)" "1"
check "control: a test that drives no stub directory does not" "$(lock_of test-tar-qemu)" "0"

echo "=== the cached registration follows the scripts ==="
# discover.sh's output is cached per log directory (it costs seconds); a new
# script, and an edited header, must each show up on the next ctest.
stubn() { AXL_IT_DIR="$S" ctest --test-dir "$PROJECT_DIR/build/x64-debug" -N 2>/dev/null \
            | grep -cE 'Test +#[0-9]+: integration\.test-'; }
mk ctstub-new 0
check "a new test script is registered on the next ctest" "$(stubn)" "4"
stubcost() {
    AXL_IT_DIR="$S" ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 2>/dev/null \
        | jq -r '.tests[] | select(.name == "integration.test-ctstub-new") | .properties[] | select(.name == "COST") | .value'
}
sleep 1   # mtime resolution: the edit must be NEWER than the cached output
sed -i.bak 's/ est=1 / est=42 /' "$S/test-ctstub-new.sh" && rm -f "$S/test-ctstub-new.sh.bak"
check "an edited header (est=) is re-read on the next ctest" "$(stubcost | cut -d. -f1)" "42"

echo "=== the unit binaries: one CTest test each ==="
apps=$("$SCRIPT_DIR/test-axl.sh" --list-apps | sort)
for t in x64 aa64; do
    got=$(ctest --test-dir "$PROJECT_DIR/build/$t-debug" -N -L '^unit$' 2>/dev/null \
            | sed -n 's/^ *Test *#[0-9]*: unit\.\(AxlTest[^ ]*\)$/\1/p' | sort)
    check "$t tree: one unit.<App> per binary test-axl.sh runs ($(grep -c . <<< "$apps"))" \
        "$(diff <(echo "$got") <(echo "$apps") >/dev/null && echo same || echo differ)" "same"
done
um=$(props build/x64-debug unit.AxlTestMem)
uenv=$(sed -n 's/^ENVIRONMENT=//p' <<< "$um" | tr ';' '\n')
check "unit.AxlTestMem runs test-axl.sh for that one binary" \
    "$(sed -n 's/^COMMAND=//p' <<< "$um" | grep -c 'test-axl.sh --arch X64$') $(grep -cx 'TEST_APPS_ONLY=AxlTestMem' <<< "$uenv")" "1 1"
check "...with the whole-run ratchet off and its count written for the sum" \
    "$(grep -cx 'TEST_SKIP_RATCHET=1' <<< "$uenv") $(grep -c '^TEST_COUNT_FILE=.*/unit-counts/AxlTestMem$' <<< "$uenv")" "1 1"
# POOLED UNIT RUNS (docs/AXL-Test-Guest-Pool-Design.md §6.7): every unit.<App>
# runs through lib/pool-or-boot.sh, which boots it when no pool is given and,
# pooled, leases a `unit` guest -- a miss boots it instead. So a pooled tree's
# unit tests take a slot of guest_unit_<arch> and are told the socket.
check "unit.AxlTestMem runs test-axl.sh through lib/pool-or-boot.sh, class unit" \
    "$(sed -n 's/^COMMAND=//p' <<< "$um" | grep -c 'pool-or-boot.sh --class unit --arch X64 .* -- bash .*/test-axl.sh --arch X64$')" "1"
check "...and unpooled takes no guest slot and has no pool socket" \
    "$(grep -c '^RESOURCE_GROUPS=' <<< "$um") $(grep -c '^AXL_ONE_POOL_SOCK=' <<< "$uenv")" "0 0"
upj=$(AXL_IT_POOL=/x/explicit.sock ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 \
          -R '^unit\.AxlTestMem$' 2>/dev/null)
check "pooled: unit.AxlTestMem takes one slot of guest_unit_x64" \
    "$(rg "$upj" unit.AxlTestMem | grep -c 'guest_unit_x64')" "1"
check "...is told the socket, and requires the pool check" \
    "$(jq -r '.tests[] | select(.name == "unit.AxlTestMem") | .properties[] | select(.name == "ENVIRONMENT") | .value[]' <<< "$upj" | grep -cx 'AXL_ONE_POOL_SOCK=/x/explicit.sock') $(jq -r '.tests[] | select(.name == "unit.AxlTestMem") | .properties[] | select(.name == "FIXTURES_REQUIRED") | .value | join(";")' <<< "$upj" | grep -c 'integration.pool')" "1 1"
tmo() { jq -r --arg n "$2" '.tests[] | select(.name == $n) | .properties[] | select(.name == "TIMEOUT") | .value | floor' <<< "$1"; }
check "...with room for a pool miss to run it booted after the attempt (600 s, booted 300 s)" \
    "$(tmo "$upj" unit.AxlTestMem) $(tmo "$(ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 -R '^unit\.AxlTestMem$' 2>/dev/null)" unit.AxlTestMem)" "600 300"
check "...with verify.sh's concurrent hang-timeout scale (it runs beside everything)" \
    "$(grep -cx 'TEST_TIMEOUT_SCALE=2' <<< "$uenv")" "1"
check "...booting as the one-boot run does: no forced launcher, no skip cache" \
    "$(grep -c '^AXL_SHELL_LAUNCHER=\|^AXL_TEST_CACHE=' <<< "$uenv")" "0"
check "...requiring the build, the temp base and the counts fixture" \
    "$(sed -n 's/^FIXTURES_REQUIRED=//p' <<< "$um")" "integration.prep;integration.tmp;unit.counts"
ur=$(props build/x64-debug unit.ratchet)
check "unit.ratchet is the counts fixture's CLEANUP, and the x64 tree may raise the baseline" \
    "$(sed -n 's/^FIXTURES_CLEANUP=//p' <<< "$ur") $(sed -n 's/^COMMAND=//p' <<< "$ur" | grep -c 'unit-ratchet.sh .*/unit-counts 1 AxlTest')" "unit.counts 1"
check "...where the aa64 tree only judges (one baseline, x64's)" \
    "$(props build/aa64-debug unit.ratchet | sed -n 's/^COMMAND=//p' | grep -c 'unit-ratchet.sh .*/unit-counts 0 AxlTest')" "1"
check "...and a partial run is its SKIP (77), not a pass" \
    "$(sed -n 's/^SKIP_RETURN_CODE=//p' <<< "$ur")" "77"
check "unit.counts-reset is the counts fixture's setup" \
    "$(props build/x64-debug unit.counts-reset | sed -n 's/^FIXTURES_SETUP=//p')" "unit.counts"
check "unit.inventory checks the tree's built binaries (test-axl.sh --check-inventory)" \
    "$(props build/x64-debug unit.inventory | sed -n 's/^COMMAND=//p' | grep -c 'test-axl.sh --check-inventory .*/build/x64-debug$')" "1"
# THE unit-mp PASS (docs/AXL-Test-Guest-Pool-Design.md, "The unit-mp pass"):
# the MP-sensitive binaries again on a four-vCPU guest, x64 only, outside the
# ratchet, their counts compared with the one-vCPU run's by unit-mp.balance.
mpapps=$("$SCRIPT_DIR/test-axl.sh" --list-apps-mp | sort)
mpgot=$(ctest --test-dir "$PROJECT_DIR/build/x64-debug" -N -L '^unit-mp$' 2>/dev/null \
          | sed -n 's/^ *Test *#[0-9]*: unit-mp\.\(AxlTest[^ ]*\)$/\1/p' | sort)
check "x64 tree: one unit-mp.<App> per binary test-axl.sh --list-apps-mp names ($(grep -c . <<< "$mpapps"))" \
    "$([[ -n "$mpapps" ]] && diff <(echo "$mpgot") <(echo "$mpapps") >/dev/null && echo same || echo differ)" "same"
check "...and the aa64 tree none (its firmware has no MP services)" \
    "$(ctest --test-dir "$PROJECT_DIR/build/aa64-debug" -N -L '^unit-mp$' 2>/dev/null | grep -c 'unit-mp\.')" "0"
mt=$(props build/x64-debug unit-mp.AxlTestTask)
menv=$(sed -n 's/^ENVIRONMENT=//p' <<< "$mt" | tr ';' '\n')
check "unit-mp.AxlTestTask: test-axl.sh through pool-or-boot.sh, class unit_smp4" \
    "$(sed -n 's/^COMMAND=//p' <<< "$mt" | grep -c 'pool-or-boot.sh --class unit_smp4 --arch X64 .* -- bash .*/test-axl.sh --arch X64$')" "1"
check "...that one binary on four vCPUs, outside the ratchet, its count in its own directory" \
    "$(grep -cx 'TEST_APPS_ONLY=AxlTestTask' <<< "$menv") $(grep -cx 'TEST_SMP=4' <<< "$menv") $(grep -cx 'TEST_SKIP_RATCHET=1' <<< "$menv") $(grep -c '^TEST_COUNT_FILE=.*/unit-mp-counts/AxlTestTask$' <<< "$menv")" "1 1 1 1"
check "...requiring the build, the temp base and the unit-mp counts fixture" \
    "$(sed -n 's/^FIXTURES_REQUIRED=//p' <<< "$mt")" "integration.prep;integration.tmp;unit-mp.counts"
mpj=$(AXL_IT_POOL=/x/explicit.sock ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 \
          -R '^unit-mp\.AxlTestTask$' 2>/dev/null)
check "pooled: it takes one slot of guest_unit_smp4_x64, is told the socket, requires the pool check" \
    "$(rg "$mpj" unit-mp.AxlTestTask | grep -c 'guest_unit_smp4_x64') $(jq -r '.tests[] | select(.name == "unit-mp.AxlTestTask") | .properties[] | select(.name == "ENVIRONMENT") | .value[]' <<< "$mpj" | grep -cx 'AXL_ONE_POOL_SOCK=/x/explicit.sock') $(jq -r '.tests[] | select(.name == "unit-mp.AxlTestTask") | .properties[] | select(.name == "FIXTURES_REQUIRED") | .value | join(";")' <<< "$mpj" | grep -c 'integration.pool')" "1 1 1"
# ...and AFTER every budgeted unit run, by DEPENDS (ordering, never a fixture:
# a failed unit run must not withhold it). Read from the whole listing -- a
# -R listing drops the DEPENDS on tests it did not select.
nunit=$("$SCRIPT_DIR/test-axl.sh" --list-apps | grep -c .)
check "unit-mp.AxlTestTask runs after every unit.<App> ($nunit) and unit.one-boot, and requires none of them" \
    "$(ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 2>/dev/null \
         | jq -r '.tests[] | select(.name == "unit-mp.AxlTestTask") | .properties[]
                  | select(.name == "DEPENDS" or .name == "FIXTURES_REQUIRED") | .value' \
         | jq -rs '"\(.[0] | map(select(test("^unit\\.AxlTest"))) | length) \(.[0] | index("unit.one-boot") != null) \(.[1] | map(select(startswith("unit."))) | length)"')" \
    "$nunit true 0"
mb=$(props build/x64-debug unit-mp.balance)
check "unit-mp.balance: the unit-mp counts' CLEANUP, comparing them with the unit counts, 77 a SKIP" \
    "$(sed -n 's/^FIXTURES_CLEANUP=//p' <<< "$mb") $(sed -n 's/^COMMAND=//p' <<< "$mb" | grep -c 'unit-mp-balance.sh .*/unit-mp-counts .*/unit-counts AxlTest') $(sed -n 's/^SKIP_RETURN_CODE=//p' <<< "$mb")" "unit-mp.counts 1 77"
check "...requiring unit.counts and after each unit.<App> it compares with (so unit.ratchet consumes them after it)" \
    "$(sed -n 's/^FIXTURES_REQUIRED=//p' <<< "$mb") $(sed -n 's/^DEPENDS=//p' <<< "$mb" | tr ';' '\n' | grep -c '^unit\.AxlTest')" "unit.counts $(grep -c . <<< "$mpapps")"
# The balance script itself (lib/unit-mp-balance.sh), on counts written here:
# equal is green; a mismatch FAILS even when another binary left no count
# (it must not become a SKIP); a missing count alone is 77; nothing to compare
# with is 77; the unit-mp counts are consumed and the unit counts kept.
BAL="$SCRIPT_DIR/lib/unit-mp-balance.sh"
bal() {   # bal "A=mp:unit ..." APP... -> "<exit> <last line>"
    local spec="$1" kv a m u out rc; shift
    rm -rf "$WORK/bal"; mkdir -p "$WORK/bal/mp" "$WORK/bal/u"
    for kv in $spec; do
        a=${kv%%=*}; m=${kv#*=}; u=${m#*:}; m=${m%%:*}
        [[ -n "$m" ]] && echo "$m green 1 pooled -" > "$WORK/bal/mp/$a"
        [[ -n "$u" ]] && echo "$u green" > "$WORK/bal/u/$a"
    done
    out=$(bash "$BAL" "$WORK/bal/mp" "$WORK/bal/u" "$@"); rc=$?
    echo "$rc $(tail -1 <<< "$out")"
}
check "unit-mp-balance: equal counts pass" "$(bal "A=5:5 B=7:7" A B)" \
    "0 unit-mp balance: 2 of 2 binaries count the same on one vCPU and four"
check "...a mismatch FAILS even beside a binary with no count" "$(bal "B=6:7" A B | cut -c1-40)" \
    "1 FAIL: B: the assertion count differs b"
check "...a missing count with every other count equal is a SKIP (77)" "$(bal "B=7:7" A B | cut -d' ' -f1-2)" "77 PARTIAL:"
check "...a RED count is not compared (short by its failures): a SKIP, not a mismatch" \
    "$(rm -rf "$WORK/bal"; mkdir -p "$WORK/bal/mp" "$WORK/bal/u"; echo "86 red 1 pooled -" > "$WORK/bal/mp/A"; echo "87 green" > "$WORK/bal/u/A"; bash "$BAL" "$WORK/bal/mp" "$WORK/bal/u" A | tail -1; echo "rc=${PIPESTATUS[0]}")" \
    "PARTIAL: red: A; the others agree
rc=77"
check "...no one-vCPU count to compare with is a SKIP (77)" "$(bal "A=5:" A)" \
    "77 SKIP: no binary had a one-vCPU count to compare with this run"
bal "A=5:5" A > /dev/null
check "...the unit-mp counts are consumed, the unit counts (unit.ratchet's) kept" \
    "$(ls "$WORK/bal/mp" | wc -l) $(ls "$WORK/bal/u" | wc -l)" "0 1"
check "a stub run (AXL_IT_DIR) registers no unit tests" \
    "$(AXL_IT_DIR="$S" ctest --test-dir "$PROJECT_DIR/build/x64-debug" -N -L '^unit$' 2>/dev/null | grep -c 'unit\.')" "0"

echo "=== verify.sh's jobs: the gates as CTest tests ==="
# Each gate is gate.check-<name>, run directly against its tree (slice 5c;
# the Makefile's two gates of itself went with it in slice 6). Read off each
# tree's registration.
gjson() { ctest --test-dir "$PROJECT_DIR/build/$1-debug" --show-only=json-v1 2>/dev/null; }
gx=$(gjson x64); ga=$(gjson aa64)
ng=$(jq '[.tests[] | select(.name | startswith("gate.check-"))] | length' <<< "$gx")
check "the x64 tree registers the gates (control: >= 30, got $ng)" "$(( ng >= 30 ))" "1"
# Every gate niced and ordered after the prep (DEPENDS: ordering only). Without
# the order ctest starts the gates at t=0, the load passes --test-load, and the
# 1.5 s prep the one-boot unit run needs waited ~60 s (verify's x64 tree: 195 s).
nd=$(jq '[.tests[] | select(.name | startswith("gate.check-"))
          | select([.properties[]? | select(.name == "DEPENDS") | .value[]] | index("integration.prep"))
          | select((.command[0] | test("(^|/)nice$")) and .command[1] == "-n" and .command[2] == "15")] | length' <<< "$gx")
check "every gate is niced and ordered after integration.prep" "$nd" "$ng"
# An ARTIFACT gate reads what the prep built, so it REQUIRES the prep.
na=$(jq '[.tests[] | select(.name | startswith("gate.check-"))
          | select([.properties[]? | select(.name == "LABELS") | .value[]] | index("artifact"))] | length' <<< "$gx")
nr=$(jq '[.tests[] | select(.name | startswith("gate.check-"))
          | select([.properties[]? | select(.name == "LABELS") | .value[]] | index("artifact"))
          | select([.properties[]? | select(.name == "FIXTURES_REQUIRED") | .value[]] | index("integration.prep"))] | length' <<< "$gx")
check "every artifact gate requires the prep ($na of them)" "$nr $(( na >= 5 ))" "$na 1"
# No gate runs make: the Makefile, and its two gates of itself, went in
# 5.0.0. A command WORD -- make or gmake, by any path, or as the first word
# of a `bash -c` script -- not a substring: `cmake` and paths hold "make".
runs_make='.tests[] | select(.name | startswith("gate."))
           | .command as $c | ($c | index(["-c"])) as $i
           | select(any($c[]?; test("(^|/)g?make$"))
                    or ($i != null and ($c[$i + 1] // "" | test("^(.*[;&|( ])?g?make( |$)"))))
           | .name'
check "control: the make detector sees /usr/bin/make and a bash -c make" \
    "$(jq -r "$runs_make" <<< '{"tests":[{"name":"gate.a","command":["/usr/bin/make","x"]},
        {"name":"gate.b","command":["bash","-c","cd x && make y"]},
        {"name":"gate.c","command":["cmake","--build","x"]},
        {"name":"gate.d","command":["sh","x","then make it"]}]}' | paste -sd' ')" "gate.a gate.b"
check "no gate runs make" "$(jq -r "$runs_make" <<< "$gx" | sort | paste -sd' ')" ""
# The arch's own gates register in the aa64 tree too, read from THAT tree.
check "the aa64 tree registers its own cxx-entry, ctors and libc-overlap gates" \
    "$(jq -r '.tests[] | select(.name | test("^gate.check-(cxx-entry|ctors|libc-overlap)$"))
              | .command | join(" ")' <<< "$ga" | grep -c "/build/aa64-debug")" "3"
# The make-tree lock went with make: its libaxl.a recipe began `rm -f`, so
# two makes on one prefix raced. Builds in a tree are serialised by
# scripts/axl-build.sh's per-tree flock now (test-axl-build-lock.sh).
check "no test holds the retired make-tree lock" \
    "$(jq -r '.tests[] | select([.properties[]? | select(.name == "RESOURCE_LOCK") | .value[]] | index("make-tree")) | .name' <<< "$gx")" ""
pp=$(props build/x64-debug integration.prep)
check "...nor the prep (whose properties were read: it has LABELS)" \
    "$(grep -c '^LABELS=' <<< "$pp") $(grep -c '^RESOURCE_LOCK=' <<< "$pp")" "1 0"
# NICED, as verify.sh ran them beside the guests: unniced, the box ran at
# load 19-21 and a guest hit its own hang timeout (verify.sh's NICE comment).
check "gate.lint runs scripts/lint.sh, niced" \
    "$(props build/x64-debug gate.lint | sed -n 's/^COMMAND=//p' | grep -c 'nice -n 15 .*scripts/lint.sh$')" "1"
check "gate.docs runs scripts/build-docs.sh, niced" \
    "$(props build/x64-debug gate.docs | sed -n 's/^COMMAND=//p' | grep -c 'nice -n 15 .*scripts/build-docs.sh$')" "1"
gq=$(props build/x64-debug gate.qloop)
check "gate.qloop is scripts/qloop-verdict.sh into the tree's qloop-logs, RUN_SERIAL, its UNJUDGED (3) a SKIP" \
    "$(sed -n 's/^COMMAND=//p' <<< "$gq" | grep -c "scripts/qloop-verdict.sh --dir $PROJECT_DIR/build/x64-debug/qloop-logs\$") $(sed -n 's/^RUN_SERIAL=//p' <<< "$gq") $(sed -n 's/^SKIP_RETURN_CODE=//p' <<< "$gq")" "1 true 3"
# The quiet slot on a leased `unit` guest (pool design §6.7 step 5): pooled,
# gate.qloop takes a unit slot, is told the socket, and requires the pool
# check, as unit.<App> does; unpooled it has neither.
check "...and unpooled takes no guest slot and has no pool socket" \
    "$(grep -c '^RESOURCE_GROUPS=' <<< "$gq") $(sed -n 's/^ENVIRONMENT=//p' <<< "$gq" | tr ';' '\n' | grep -c '^AXL_ONE_POOL_SOCK=')" "0 0"
gqp=$(AXL_IT_POOL=/x/explicit.sock ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 \
          -R '^gate\.qloop$' 2>/dev/null)
check "pooled: gate.qloop takes one slot of guest_unit_x64, is told the socket, requires the pool check" \
    "$(rg "$gqp" gate.qloop | grep -c 'guest_unit_x64') $(jq -r '.tests[] | select(.name == "gate.qloop") | .properties[] | select(.name == "ENVIRONMENT") | .value[]' <<< "$gqp" | grep -cx 'AXL_ONE_POOL_SOCK=/x/explicit.sock') $(jq -r '.tests[] | select(.name == "gate.qloop") | .properties[] | select(.name == "FIXTURES_REQUIRED") | .value | join(";")' <<< "$gqp" | grep -c 'integration.pool')" "1 1 1"
check "verify's gates are the x64 tree's only (aa64 registers none of them)" \
    "$(ctest --test-dir "$PROJECT_DIR/build/aa64-debug" -N -L '^gate$' 2>/dev/null | grep -cE 'gate\.(make\.|lint$|docs$|qloop$)')" "0"


echo "=== the pytest tests' pool: the user's service unless turned off (cmake/AxlPytest.cmake) ==="
# A guest test has no booted fallback, so it never goes without a pool by
# accident: no AXL_IT_POOL means the user's service (as auto resolves it), a
# socket means that socket, and only an explicit off empties it -- which the
# test then FAILS on, naming who turned it off (axltest/plugin.py).
PYT='pytest.tools/test_tools.py::test_tool[grep_match]'
pyenv() {   # pyenv [ENV...] -> its AXL_PYTEST_POOL_* entries, then its RESOURCE_GROUPS
    env "$@" ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 2>/dev/null \
        | jq -r --arg n "$PYT" '.tests[] | select(.name == $n) | .properties[]
            | if .name == "ENVIRONMENT" then (.value[] | select(startswith("AXL_PYTEST_POOL")))
              elif .name == "RESOURCE_GROUPS" then "RG=\(.value | tostring)" else empty end' \
        | paste -sd'|' -
}
mkdir -p "$WORK/xdg-py"
check "no AXL_IT_POOL: the user's service socket, and a guest_plain_x64 slot" \
    "$(pyenv -u AXL_IT_POOL -u AXL_IT_POOL_DEFAULT AXL_POOL_DEFAULT_SOCK="$WORK/xdg-py/pool.sock")" \
    "AXL_PYTEST_POOL_SOCK=$WORK/xdg-py/pool.sock|RG=[{\"requirements\":[{\".type\":\"guest_plain_x64\",\"slots\":1}]}]"
check "a socket (AXL_IT_POOL=PATH): that socket" \
    "$(pyenv AXL_IT_POOL=/x/explicit.sock AXL_POOL_DEFAULT_SOCK="$WORK/xdg-py/pool.sock" | cut -d'|' -f1)" \
    "AXL_PYTEST_POOL_SOCK=/x/explicit.sock"
for off in 0 off; do
    check "AXL_IT_POOL=$off: empty, who turned it off said, and no slot" \
        "$(pyenv AXL_IT_POOL="$off" AXL_POOL_DEFAULT_SOCK="$WORK/xdg-py/pool.sock")" \
        "AXL_PYTEST_POOL_SOCK=|AXL_PYTEST_POOL_OFF=AXL_IT_POOL=$off"
done

# THE PYTEST SKIP CACHE (docs/AXL-Test-Phase2-Design.md §4.3.3): every
# pytest test is told the bash cache's own directory as AXL_PYTEST_CACHE,
# exactly once -- AXL_IT_CACHE_DIR's when set -- and set EMPTY when the run
# turned the cache off (AXL_IT_CACHE=0: --no-cache, the x64-ci preset), so
# one switch covers both caches and a caller's stray value cannot stand in.
pycache() {   # pycache NAME [ENV...] -> its AXL_PYTEST_CACHE entries, |-joined
    local n="$1"; shift
    env "$@" ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 2>/dev/null \
        | jq -r --arg n "$n" '.tests[] | select(.name == $n) | .properties[]
            | select(.name == "ENVIRONMENT") | .value[] | select(startswith("AXL_PYTEST_CACHE="))' \
        | paste -sd'|' -
}
check "a pytest test is told the skip cache's directory, once" \
    "$(pycache "$PYT" -u AXL_IT_CACHE -u AXL_IT_CACHE_DIR AXL_PYTEST_CACHE=/stray)" \
    "AXL_PYTEST_CACHE=$SRC_ROOT/test/integration/.test-cache"
check "...AXL_IT_CACHE_DIR's, when a run names a private one" \
    "$(pycache "$PYT" -u AXL_IT_CACHE AXL_IT_CACHE_DIR="$WORK/pycache")" "AXL_PYTEST_CACHE=$WORK/pycache"
check "...set EMPTY when the run turned the cache off (AXL_IT_CACHE=0)" \
    "$(pycache "$PYT" AXL_IT_CACHE=0 AXL_PYTEST_CACHE=/stray)" "AXL_PYTEST_CACHE="
check "...and the bundle too" \
    "$(pycache 'pytest.tools/test_tools.py' -u AXL_IT_CACHE -u AXL_IT_CACHE_DIR)" \
    "AXL_PYTEST_CACHE=$SRC_ROOT/test/integration/.test-cache"

echo "=== verify.sh's jobs are labels: verify:<job> (docs/AXL-Test-Phase2-Design.md §4.2.2) ==="
# The registration states which tests each verify job runs, so verify.sh
# selects by label: the units as the registration decided them (pooled: each
# unit.<App> and the inventory; not: unit.one-boot), the unit-mp pass either
# way, gate.lint / gate.docs / gate.qloop, and each gate.check-* by its
# artifact label. Each tree labels its own arch.
vlabels() {   # vlabels TREE [ENV...] -> "<name> <its verify:* labels, sorted>" per test that has any
    local tree="$1"; shift
    env "$@" ctest --test-dir "$PROJECT_DIR/build/$tree-debug" --show-only=json-v1 --output-junit /dev/null 2>/dev/null \
        | jq -r '.tests[] | [.name, ([.properties[]? | select(.name == "LABELS") | .value[]
                 | select(startswith("verify:"))] | sort | join(","))] | select(.[1] != "") | join(" ")'
}
vl_off=$(vlabels x64 AXL_IT_POOL=off)
vl_pool=$(vlabels x64 AXL_IT_POOL="$WORK/explicit.sock")
vl_aa=$(vlabels aa64 AXL_IT_POOL=off)
vone() { awk -v n="$1" '$1 == n { print $2 }' <<< "$2"; }
check "not pooled: unit.one-boot is the x64 job, a unit binary and the inventory are not" \
    "$(vone unit.one-boot "$vl_off")|$(vone unit.AxlTestMem "$vl_off")|$(vone unit.inventory "$vl_off")" "verify:x64||"
check "pooled: each unit binary and the inventory are the x64 job, unit.one-boot is not" \
    "$(vone unit.one-boot "$vl_pool")|$(vone unit.AxlTestMem "$vl_pool")|$(vone unit.inventory "$vl_pool")" "|verify:x64|verify:x64"
mp=$(bash "$PROJECT_DIR/test/integration/test-axl.sh" --list-apps-mp | head -1)
check "the unit-mp pass is the x64 job either way; its fixtures are not" \
    "$(vone "unit-mp.$mp" "$vl_off")|$(vone "unit-mp.$mp" "$vl_pool")|$(vone unit-mp.balance "$vl_off")|$(vone unit-mp.counts-reset "$vl_off")" \
    "verify:x64|verify:x64||"
check "the aa64 tree labels its own arch" "$(vone unit.one-boot "$vl_aa")" "verify:aa64"
check "gate.lint, gate.docs and gate.qloop are their jobs" \
    "$(vone gate.lint "$vl_off")|$(vone gate.docs "$vl_off")|$(vone gate.qloop "$vl_off")" "verify:lint|verify:docs|verify:qloop"
gl=$(ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 --output-junit /dev/null 2>/dev/null \
     | jq -r '.tests[] | select(.name | startswith("gate.check-"))
              | "\(.name) \(if ([.properties[]? | select(.name == "LABELS") | .value[]] | index("artifact")) != null
                            then "verify:imggates" else "verify:gates" end)"' | sort)
check "every gate.check-* is gates, or imggates when artifact-labelled, and only that" \
    "$(grep '^gate\.check-' <<< "$vl_off" | sort)" "$gl"
check "...and there are gates of both kinds (the control)" \
    "$(grep -c ' verify:gates$' <<< "$gl") $(grep -c ' verify:imggates$' <<< "$gl")" \
    "$(grep -c ' verify:gates$' <<< "$gl" | grep -v '^0$') $(grep -c ' verify:imggates$' <<< "$gl" | grep -v '^0$')"
check "nothing else carries a verify label (an integration or pytest test, a fixture)" \
    "$(grep -vE '^(unit\.one-boot|unit-mp\.[A-Za-z0-9]+|gate\.(lint|docs|qloop|check-[a-z0-9-]+)) ' <<< "$vl_off")" ""

echo "=== the pytest registration's cache sees what collection reads ==="
# guest() is checked against classes.toml at collection, so an edited classes
# file must regenerate the registration, not leave a stale one (same for the
# poolclient package the plugin imports).
PSTAMP="$PROJECT_DIR/build/x64-debug/integration-logs/axl-pytest-tests.stamp"
ctest --test-dir "$PROJECT_DIR/build/x64-debug" -N >/dev/null 2>&1
for dep in test/pool/classes.toml test/pool/poolclient/classes.py; do
    before=$(stat -c %.9Y "$PSTAMP")
    sleep 1.1
    touch "$PROJECT_DIR/$dep"
    ctest --test-dir "$PROJECT_DIR/build/x64-debug" -N >/dev/null 2>&1
    check "an edited $dep regenerates the pytest registration" \
        "$(awk -v a="$before" -v b="$(stat -c %.9Y "$PSTAMP")" 'BEGIN { print (b > a) ? "regenerated" : "stale" }')" "regenerated"
done

echo "=== no pytest: a SKIP on a developer's box, a named FAIL on CI ==="
# An interpreter whose `import pytest` fails (AXL_PYTEST_PYTHON, the
# registration's seam): one test says so. CI's runners guarantee pytest, so
# there (CI set at ctest time) it fails rather than certify a suite that ran
# none of the Python tests.
NOPY="$WORK/nopy-python3"
printf '#!/bin/bash\n[[ "$*" == "-c import pytest" ]] && exit 1\nexec python3 "$@"\n' > "$NOPY"
chmod +x "$NOPY"
nopy() {   # nopy [ENV...] -> "<registered pytest.* names> | <ctest's verdict line for it>"
    local names
    names=$(env "$@" AXL_PYTEST_PYTHON="$NOPY" ctest --test-dir "$PROJECT_DIR/build/x64-debug" -N 2>/dev/null \
        | sed -n 's/^ *Test *#[0-9]*: \(pytest\.[^ ]*\)$/\1/p' | paste -sd' ' -)
    echo "$names|$(env "$@" AXL_PYTEST_PYTHON="$NOPY" ctest --test-dir "$PROJECT_DIR/build/x64-debug" \
        -R '^pytest\.unavailable$' 2>&1 | sed -nE 's/^[[:space:]]*[0-9]+ - (pytest\.unavailable \([A-Za-z]+\)).*/\1/p')"
}
check "no pytest, not CI: one pytest.unavailable test, and it SKIPS" "$(nopy -u CI)" \
    "pytest.unavailable|pytest.unavailable (Skipped)"
check "no pytest, on CI: it FAILS" "$(nopy CI=true)" \
    "pytest.unavailable|pytest.unavailable (Failed)"
# ...with a result line of its own, so the runner's report reads the SKIP as a
# skip, not as "printed no result line" (scripts/ctest-report.py).
for v in "-u CI|SKIP" "CI=true|FAIL"; do
    IFS='|' read -r e w <<< "$v"
    # shellcheck disable=SC2086  # $e is one env argument pair, split on purpose
    env $e AXL_PYTEST_PYTHON="$NOPY" ctest --test-dir "$PROJECT_DIR/build/x64-debug" \
        -R '^pytest\.unavailable$' --output-junit "$WORK/nopy.xml" >/dev/null 2>&1
    check "no pytest ($e): the report reads its own $w line" \
        "$(python3 "$PROJECT_DIR/scripts/ctest-report.py" runner --junit "$WORK/nopy.xml" --arch X64 | head -1)" \
        "  pytest.unavailable $w 0s (no pytest for $NOPY: the Python integration tests are not registered)"
done

echo "=== the test presets ==="
# A PRIVATE runtime dir: the presets pool by default, and these listings
# must not ask (and socket-activate) this host's real service.
pjson() { (cd "$PROJECT_DIR" && XDG_RUNTIME_DIR="$WORK/xdg-presets" ctest --preset "$1" --show-only=json-v1 2>/dev/null); }
mkdir -p "$WORK/xdg-presets"
# What x64-suite should select: the whole x64 tree but what it excludes BY
# DESIGN -- the pool's fixtures (integration.pool, integration.pool-keys:
# present when this host's service answers; x64-suite is listed with no
# service socket), the one-boot unit run, and the per-test form of the pytest
# tests (label case, cmake/AxlPytest.cmake: for a selection; a whole-tree run
# takes each file bundled; counted by LABEL, not by `-N -L case`, which adds
# the fixtures they require). Computed from the tree's own listing, so it
# holds whichever of those the tree has here.
allj=$(ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 2>/dev/null)
casex=$(jq '[.tests[] | select([.properties[]? | select(.name == "LABELS") | .value[]] | index("case"))] | length' <<< "$allj")
wantx=$(jq '[.tests[] | select(.name != "integration.pool" and .name != "integration.pool-keys"
                               and .name != "unit.one-boot")
                      | select([.properties[]? | select(.name == "LABELS") | .value[]] | index("case") | not)]
            | length' <<< "$allj")
sx=$(pjson x64-suite)
check "x64-suite selects the whole x64 tree but the one-boot unit run, the $casex per-test (case) pytest tests and the pool's fixtures" \
    "$(jq '[.tests[] | select(.name != "integration.pool" and .name != "integration.pool-keys")] | length' <<< "$sx") $(jq '[.tests[] | select(.name == "unit.one-boot")] | length' <<< "$sx") $(jq '[.tests[] | select([.properties[]? | select(.name == "LABELS") | .value[]] | index("case"))] | length' <<< "$sx") $(( casex > 0 ))" \
    "$wantx 0 0 1"
check "...and, with no service socket, no pool check and no class keys (nothing pooled, nothing said)" \
    "$(jq '[.tests[] | select(.name == "integration.pool" or .name == "integration.pool-keys")] | length' <<< "$sx")" "0"
# THE OPT-OUT under a preset: its AXL_IT_POOL_DEFAULT cannot be unset by the
# caller (a preset's environment wins), so AXL_IT_POOL=0 / off means booted,
# said by a check that passes -- not a socket path in refuse mode.
for off in 0 off; do
    o=$( (cd "$PROJECT_DIR" && AXL_IT_POOL="$off" XDG_RUNTIME_DIR="$WORK/xdg-presets" ctest --preset x64-suite --show-only=json-v1 -R "^integration\.($gb|pool)\$" 2>/dev/null) )
    check "AXL_IT_POOL=$off under a preset: booted (no slot), and a passing check says so" \
        "$(rg "$o" "integration.$gb")|$(jq -r '.tests[] | select(.name == "integration.pool") | .command | join(" ")' <<< "$o" | grep -c "echo .pool: off (AXL_IT_POOL=$off)")" "|1"
done
cix=$(pjson x64-ci)
# Counted by NAME: ctest adds the fixtures a selection requires (prep, the
# temp-base pair), and those are not the selection.
itests() { jq -r '.tests[].name' <<< "$1" | grep -c '^integration\.test-'; }
others() { jq -r '.tests[].name' <<< "$1" | grep -cE '^(unit|gate|build)\.'; }
alli=$(ctest --test-dir "$PROJECT_DIR/build/x64-debug" -N 2>/dev/null | grep -c 'Test *#[0-9]*: integration\.test-')
lo=$(ctest --test-dir "$PROJECT_DIR/build/x64-debug" -N -L '^local-only$' 2>/dev/null | grep -c 'Test *#[0-9]*: integration\.test-')
check "x64-ci runs the integration tests but the local-only ones ($alli - $lo)" "$(itests "$cix")" "$((alli - lo))"
check "...and nothing else: CI's unit run and lint are their own steps and jobs" "$(others "$cix")" "0"
check "...with the prep and temp-base fixtures it needs" \
    "$(jq -r '.tests[].name' <<< "$cix" | grep -cxE 'integration\.(prep|tmp-setup|tmp-cleanup)')" "3"
ix=$(pjson x64-integration)
check "x64-integration runs every integration test, local-only included ($alli)" "$(itests "$ix")" "$alli"
check "...and nothing else" "$(others "$ix")" "0"
check "x64-integration is a suite preset on the x64-debug tree" \
    "$(jq -r '.testPresets[] | select(.name == "x64-integration") | "\(.inherits) \(.configurePreset)"' "$PROJECT_DIR/CMakePresets.json")" "suite-base x64-debug"
check "x64-ci runs each test under CI's 240 s limit (ctest's backstop 3 x 240 + 36)" \
    "$(jq -r '.tests[] | select(.name == "integration.test-tar-qemu") | .properties[] | select(.name == "TIMEOUT") | .value' <<< "$cix" | cut -d. -f1)" "756"
check "control: x64-suite keeps the skip cache on" \
    "$(jq -r '.tests[] | select(.name == "integration.test-tar-qemu") | .properties[] | select(.name == "ENVIRONMENT") | .value[]' <<< "$sx" | grep -c '^AXL_TEST_CACHE=')" "1"
check "x64-ci turns the skip cache off" \
    "$(jq -r '.tests[] | select(.name == "integration.test-tar-qemu") | .properties[] | select(.name == "ENVIRONMENT") | .value[]' <<< "$cix" | grep -c '^AXL_TEST_CACHE=')" "0"

echo "=== a registration that refuses never takes the tree's other tests with it ==="
# The spec file is the tree's (CTEST_RESOURCE_SPEC_FILE): if it is missing,
# ctest runs NO test at all. So it is written before any early exit of the
# registration -- here a bad AXL_IT_TIMEOUT on a tree whose spec is gone.
spec="$PROJECT_DIR/build/x64-debug/axl-resource-spec.json"
rm -f "$spec"
bt=$(AXL_IT_TIMEOUT=abc ctest --test-dir "$PROJECT_DIR/build/x64-debug" -R '^integration\.bad-timeout$' 2>&1)
check "a bad AXL_IT_TIMEOUT registers a failing integration.bad-timeout" \
    "$(grep -E 'Test +#[0-9]+: integration\.bad-timeout ' <<< "$bt" | grep -c 'Failed')" "1"
check "...and the spec is still written, so ctest runs the tree at all" \
    "$([[ -s "$spec" ]] && echo written || echo missing) $(grep -c 'Could not read/parse resource spec' <<< "$bt")" "written 0"
# ...and stays registered: listed, not run (it reads a built object, and
# this test builds none).
check "...and the tree's other tests stay registered beside the refusal (one listing)" \
    "$(AXL_IT_TIMEOUT=abc ctest --test-dir "$PROJECT_DIR/build/x64-debug" -N -R '^(gate\.hello-minimal-no-ctors|integration\.bad-timeout)$' 2>&1 | grep -cE 'Test +#[0-9]+: (gate\.hello-minimal-no-ctors|integration\.bad-timeout)$')" "2"

echo "=== one run per tree: the run's owner record ==="
# lib/ctest-tmpbase.sh records its parent (the ctest) as the RUN's owner, in
# a file keyed on the TREE (the registration's .run-owner), not in the temp
# base: the refusal protects the shared build tree and registration, which a
# caller's own temp base (AXL_IT_QEMU_TMPDIR) does nothing to separate. Here
# the parent is this shell, so a foreign owner is simulated with a live
# `sleep` and a dead one with a pid that has exited.
TB="$SCRIPT_DIR/lib/ctest-tmpbase.sh"
B="$WORK/tmpbase"; OWN="$WORK/run-owner"
sleep 60 & live=$!
mkdir -p "$B" && echo "$live" > "$OWN"
bash "$TB" setup "$B" "$OWN" > "$WORK/tb.out" 2>&1; rc=$?
check "setup refuses while another live run owns the tree" "$rc $(grep -c 'another ctest run' "$WORK/tb.out")" "1 1"
check "...and leaves that run's record and base alone" "$(cat "$OWN") $([[ -d "$B" ]] && echo kept)" "$live kept"
bash "$TB" setup "$WORK/elsewhere" "$OWN" --foreign > "$WORK/tb.out" 2>&1; rc=$?
check "...refuses a caller-based run on the same tree too (the base is not what it guards)" \
    "$rc $(grep -c 'another ctest run' "$WORK/tb.out")" "1 1"
bash "$TB" cleanup "$B" "$OWN" > /dev/null 2>&1
check "cleanup leaves a base another run owns" "$([[ -d "$B" ]] && echo kept || echo removed)" "kept"
kill "$live" 2>/dev/null; wait "$live" 2>/dev/null
bash "$TB" setup "$B" "$OWN" > "$WORK/tb.out" 2>&1; rc=$?
check "setup takes over from an owner that is gone (an interrupted run)" "$rc $(cat "$OWN")" "0 $$"
bash "$TB" cleanup "$B" "$OWN" > /dev/null 2>&1
check "cleanup removes the base and the record its own run owns" \
    "$([[ -d "$B" ]] && echo kept || echo removed) $([[ -e "$OWN" ]] && echo kept || echo removed)" "removed removed"
# --foreign: a caller's base -- never created, emptied or removed.
mkdir -p "$WORK/callers"; : > "$WORK/callers/precious"
bash "$TB" setup "$WORK/callers" "$OWN" --foreign > /dev/null 2>&1; rc=$?
check "--foreign setup records the owner and leaves the caller's directory as it was" \
    "$rc $(cat "$OWN") $(ls "$WORK/callers")" "0 $$ precious"
bash "$TB" cleanup "$WORK/callers" "$OWN" --foreign > /dev/null 2>&1
check "--foreign cleanup removes only the record" \
    "$(ls "$WORK/callers") $([[ -e "$OWN" ]] && echo kept || echo removed)" "precious removed"
bash "$TB" setup "$WORK/no-such" "$OWN" --foreign > "$WORK/tb.out" 2>&1; rc=$?
check "--foreign refuses a caller base that does not exist" "$rc $(grep -c 'no directory' "$WORK/tb.out")" "1 1"

# --scratch: the tree's scratch root, which IS the tests' TMPDIR. Every
# `mktemp -d` a test runs lands under it, so a run killed outright (SIGKILL:
# no trap runs) leaves nothing in /tmp the next run of this tree does not
# clear. Short, /tmp/axl-<6 hex>: tests make UNIX sockets deep inside their
# work dirs (a pool test's virtiofs socket is 69 bytes below its dir), and
# sun_path holds 107. Owned like the base -- created by setup, cleared when
# a dead owner's run left it, removed by its own run's cleanup, never
# touched while another live run owns the tree -- and it names its tree in
# a marker, so a short tag two trees share is refused, never wiped.
bash "$TB" setup "$B" "$OWN" --scratch "" > "$WORK/tb.out" 2>&1; rc=$?
check "--scratch with an empty value is refused (2), not taken as no scratch" \
    "$rc $(grep -c 'axl-<6 hex> directory' "$WORK/tb.out")" "2 1"
mkdir -p "$WORK/precious"; : > "$WORK/precious/file"
bash "$TB" setup "$B" "$OWN" --scratch "$WORK/precious" > "$WORK/tb.out" 2>&1; rc=$?
check "--scratch refuses a directory not named axl-<6 hex> (2), and leaves it alone" \
    "$rc $(grep -c 'axl-<6 hex> directory' "$WORK/tb.out") $(ls "$WORK/precious")" "2 1 file"
S="$WORK/axl-00c0de"
# The WHOLE path is matched, not its basename: a trailing slash names the
# same directory by another spelling, and is refused like any other.
bash "$TB" setup "$B" "$OWN" --scratch "$S/" > "$WORK/tb.out" 2>&1; rc=$?
check "--scratch refuses a trailing slash (2), making nothing" \
    "$rc $(grep -c 'axl-<6 hex> directory' "$WORK/tb.out") $([[ -e "$S" ]] && echo made || echo none)" "2 1 none"
# A symlink of the right name points the wipe somewhere else: refused, the
# link and what it points at left alone, by setup and cleanup both.
ln -s "$WORK/precious" "$WORK/axl-0badc0"
bash "$TB" setup "$B" "$OWN" --scratch "$WORK/axl-0badc0" > "$WORK/tb.out" 2>&1; rc=$?
bash "$TB" cleanup "$B" "$OWN" --scratch "$WORK/axl-0badc0" > /dev/null 2>&1
check "--scratch refuses a root that is a symlink (1), named, and leaves what it points at" \
    "$rc $(grep -c 'is a symbolic link' "$WORK/tb.out") $(ls -A "$WORK/precious") $([[ -L "$WORK/axl-0badc0" ]] && echo link-kept)" \
    "1 1 file link-kept"
rm -f "$WORK/axl-0badc0"
# The root is CLAIMED with a plain mkdir: its parent must already exist (no
# -p making a path nobody asked for), and a root that appears between the
# check and the claim is not taken over.
bash "$TB" setup "$B" "$OWN" --scratch "$WORK/nobase/axl-00c0de" > "$WORK/tb.out" 2>&1; rc=$?
check "setup --scratch makes no missing parent: refused (1), nothing made" \
    "$rc $([[ -e "$WORK/nobase" ]] && echo made || echo none)" "1 none"
bash "$TB" setup "$B" "$OWN" --scratch "$S" > /dev/null 2>&1; rc=$?
check "setup --scratch creates the root (the tests' TMPDIR), marked with its tree" \
    "$rc $([[ -d "$S" ]] && echo made) $(cat "$S/.axl-scratch-owner" 2>/dev/null)" "0 made $OWN"
mkdir -p "$S/axl-poolst.killed"; : > "$S/axl-poolst.killed/disk.qcow2"
echo 999999999 > "$OWN"   # the run that made it was killed: its owner is gone
ino="$(stat -c %i "$S") $(stat -c %i "$S/.axl-scratch-owner")"
bash "$TB" setup "$B" "$OWN" --scratch "$S" > /dev/null 2>&1; rc=$?
check "...and clears what a killed run left in it, keeping only its marker" "$rc $(ls -A "$S" | paste -sd' ')" "0 .axl-scratch-owner"
# A test killed while part of its work tree is read-only or 000 (several make
# one on purpose) leaves what a plain rm -rf cannot remove: cleared all the
# same, or that one leftover would refuse every later run of the tree.
mkdir -p "$S/axl-rqpool.killed/rosock" "$S/axl-x.killed/locked/deep"
: > "$S/axl-rqpool.killed/rosock/s"; : > "$S/axl-x.killed/locked/deep/f"
chmod a-w "$S/axl-rqpool.killed/rosock"; chmod 000 "$S/axl-x.killed/locked/deep" "$S/axl-x.killed/locked"
echo 999999999 > "$OWN"
bash "$TB" setup "$B" "$OWN" --scratch "$S" > "$WORK/tb.out" 2>&1; rc=$?
check "...even a leftover with read-only and 000 directories in it" "$rc $(ls -A "$S" | paste -sd' ')" "0 .axl-scratch-owner"
# A filesystem still MOUNTED in the root (a loop mount a SIGKILLed test left)
# cannot be removed by any wipe: setup refuses, naming it, before removing
# anything -- not with whatever rm happened to print. A user mount namespace
# stands in for the loop mount.
if unshare -rm true 2>/dev/null; then
    mkdir -p "$S/axl-repro.killed/fsa"
    echo 999999999 > "$OWN"
    out=$(unshare -rm bash -c 'mount -t tmpfs none "$1/axl-repro.killed/fsa" && : > "$1/axl-repro.killed/fsa/img" || exit 9
        bash "$2" setup "$3" "$4" --scratch "$1" 2>&1; echo "rc=$?"; ls "$1/axl-repro.killed/fsa"' _ "$S" "$TB" "$B" "$OWN")
    check "...a filesystem still mounted in the root is refused (1), named, and nothing removed" \
        "$(grep -c "is still mounted: $S/axl-repro.killed/fsa" <<< "$out") $(grep -c '^rc=1$' <<< "$out") $(tail -1 <<< "$out")" "1 1 img"
    rm -rf "$S/axl-repro.killed"
else
    echo "  SKIP: a filesystem still mounted in the root (no user mount namespace here)"
fi
# In place: the root and its marker stay put while it is emptied, so another
# tree whose tag collides never sees it absent or unmarked mid-clear.
# (The marker's inode too: a filesystem may hand a remade directory its old
# inode back, but not a rewritten-in-place marker AND the directory both.)
check "...emptied in place: the same directory and marker, never removed and remade" \
    "$(stat -c %i "$S") $(stat -c %i "$S/.axl-scratch-owner")" "$ino"
# Two trees sharing a tag that set up at once: the MARKER is the claim,
# written exclusively, so a tree that finds another's marker where it was
# about to write its own is refused -- never overwriting it, never emptying
# the root under the tree that claimed it. Simulated: another tree's marker
# appears just after this setup's mkdir (a wrapper on PATH).
rm -rf "$S"
echo 999999999 > "$OWN"
mkdir -p "$WORK/racebin"
printf '#!/bin/bash\n/usr/bin/mkdir "$@" || exit\n[[ "$1" == "%s" ]] && { echo /other/tree/.run-owner > "%s/.axl-scratch-owner"; : > "%s/other-trees-file"; }\nexit 0\n' "$S" "$S" "$S" > "$WORK/racebin/mkdir"
chmod +x "$WORK/racebin/mkdir"
PATH="$WORK/racebin:$PATH" bash "$TB" setup "$B" "$OWN" --scratch "$S" > "$WORK/tb.out" 2>&1; rc=$?
check "...a root another tree claims first is refused (1), its marker and files kept" \
    "$rc $(head -c 4096 "$S/.axl-scratch-owner") $([[ -e "$S/other-trees-file" ]] && echo kept)" \
    "1 /other/tree/.run-owner kept"
rm -rf "$S"; mkdir -p "$S"; echo "$OWN" > "$S/.axl-scratch-owner"
# A marker that is not a regular file is no tree's record: a FIFO would hang
# the read, so it is refused without being read.
echo 999999999 > "$OWN"
rm -f "$S/.axl-scratch-owner"; mkfifo "$S/.axl-scratch-owner"
timeout 10 bash "$TB" setup "$B" "$OWN" --scratch "$S" > "$WORK/tb.out" 2>&1; rc=$?
check "...a marker that is not a regular file is refused (1), not read (no hang)" \
    "$rc $(grep -c 'belongs to another tree' "$WORK/tb.out") $([[ -p "$S/.axl-scratch-owner" ]] && echo kept)" "1 1 kept"
rm -f "$S/.axl-scratch-owner"; echo "$OWN" > "$S/.axl-scratch-owner"
# ANOTHER tree's root under the same name (a 6-hex tag collision): refused,
# loudly, and left exactly as it was -- the other tree may be mid-run.
mkdir -p "$S/other-trees-live-dir"; echo "/some/other/tree/integration-logs/.run-owner" > "$S/.axl-scratch-owner"
bash "$TB" setup "$B" "$OWN" --scratch "$S" > "$WORK/tb.out" 2>&1; rc=$?
check "...a root another tree owns is refused (1), named, and left alone" \
    "$rc $(grep -c 'belongs to another tree' "$WORK/tb.out") $([[ -d "$S/other-trees-live-dir" ]] && echo kept)" "1 1 kept"
bash "$TB" cleanup "$B" "$OWN" --scratch "$S" > /dev/null 2>&1
check "...and cleanup does not remove it either" "$([[ -d "$S/other-trees-live-dir" ]] && echo kept)" "kept"
rm -rf "$S"
sleep 60 & live=$!
echo "$live" > "$OWN"; mkdir -p "$S/live-run-dir"; echo "$OWN" > "$S/.axl-scratch-owner"
bash "$TB" setup "$B" "$OWN" --scratch "$S" > /dev/null 2>&1
check "...never while another live run owns the tree" "$([[ -d "$S/live-run-dir" ]] && echo kept)" "kept"
bash "$TB" cleanup "$B" "$OWN" --scratch "$S" > /dev/null 2>&1
check "cleanup leaves the scratch root of a run it does not own" "$([[ -d "$S/live-run-dir" ]] && echo kept)" "kept"
kill "$live" 2>/dev/null; wait "$live" 2>/dev/null
bash "$TB" setup "$B" "$OWN" --scratch "$S" > /dev/null 2>&1
bash "$TB" cleanup "$B" "$OWN" --scratch "$S" > /dev/null 2>&1
check "cleanup removes the scratch root its own run owns" "$([[ -e "$S" ]] && echo kept || echo removed)" "removed"
mkdir -p "$WORK/callers2"
bash "$TB" setup "$WORK/callers2" "$OWN" --foreign --scratch "$S" > /dev/null 2>&1
bash "$TB" cleanup "$WORK/callers2" "$OWN" --foreign --scratch "$S" > /dev/null 2>&1
check "--foreign governs only the base: the scratch root is still made and removed" \
    "$([[ -d "$WORK/callers2" ]] && echo base-kept) $([[ -e "$S" ]] && echo scratch-kept || echo scratch-removed)" \
    "base-kept scratch-removed"

# ORPHANS: a run killed outright leaves its scratch root (and its temp base)
# for the NEXT run of the same tree to clear -- but a deleted worktree has no
# next run. So setup also sweeps, beside its own root, every root whose
# marker names a build tree that no longer exists, with that tree's temp
# base (its exact path: the tag is sha256 of the logs dir the marker names,
# and the root's 6 hex must be its prefix). Only what is provably orphaned
# and idle: the exact axl-<6 hex> name, a real directory, a regular marker
# naming an absolute .run-owner, the build tree gone (a bounded stat: a hung
# NFS path is skipped, not waited on), NOTHING in the root touched for a
# day, nothing mounted in it -- and claimed by a rename first, so a tree
# that reappears in between gets its root back.
# The tag as the REGISTRATION computes it (CMake's string(SHA256)), not this
# script's formula, so a divergence between the two would show.
cmake_tag() {   # cmake_tag LOGS-DIR -- the registration's 10-hex tag for it
    printf 'string(SHA256 t "%s")\nstring(SUBSTRING "${t}" 0 10 t)\nmessage("${t}")\n' "$1" > "$WORK/tag.cmake"
    cmake -P "$WORK/tag.cmake" 2>&1
}
ologs() { printf '%s' "$WORK/$1/build/x64-debug/integration-logs"; }
oroot() { printf '%s' "$WORK/axl-$(cmake_tag "$(ologs "$1")" | cut -c1-6)"; }
orphan() {   # orphan ROOT RECORDED-OWNER-FILE AGE -- a marked root, AGE old throughout
    mkdir -p "$1/axl-poolst.killed"; : > "$1/axl-poolst.killed/disk.qcow2"
    printf '%s\n' "$2" > "$1/.axl-scratch-owner"
    find "$1" -exec touch -h -d "$3" {} +
}
gtag=$(cmake_tag "$(ologs deleted-wt)")
gbase="/dev/shm/axl-ct-$gtag"; [[ -d /dev/shm ]] || gbase="/tmp/axl-ct-$gtag"
mkdir -p "$gbase/axl-qemu.killed"
R0=$(oroot deleted-wt); orphan "$R0" "$(ologs deleted-wt)/.run-owner" "-2 days"
mkdir -p "$(ologs live-wt)"
R1=$(oroot live-wt); orphan "$R1" "$(ologs live-wt)/.run-owner" "-2 days"
R2=$(oroot wt-recent); orphan "$R2" "$(ologs wt-recent)/.run-owner" "-5 min"
R3=$(oroot wt-deep); orphan "$R3" "$(ologs wt-deep)/.run-owner" "-2 days"
touch -d "-1 hour" "$R3/axl-poolst.killed/disk.qcow2"     # only a file deep inside is recent
R4=$(oroot wt-marker); orphan "$R4" "$(ologs wt-marker)/.run-owner" "-2 days"
touch -d "-1 hour" "$R4/.axl-scratch-owner"                # only the marker is recent
# (named by ITS OWN tag, so only the absolute-path rule stops it)
R5="$WORK/axl-$(cmake_tag relative/integration-logs | cut -c1-6)"; orphan "$R5" "relative/integration-logs/.run-owner" "-2 days"
orphan "$WORK/axl-0dead3x" "$(ologs wt-name)/.run-owner" "-2 days"
orphan "$WORK/axl-0dead8" "$(ologs wt-mismatch)/.run-owner" "-2 days"   # name is not its tag
# (a symlink marker to a VALID record of a gone tree: only the regular-file rule stops it)
R6=$(oroot wt-symmark); printf '%s\n' "$(ologs wt-symmark)/.run-owner" > "$WORK/rec6"
mkdir -p "$R6"; ln -s "$WORK/rec6" "$R6/.axl-scratch-owner"; find "$R6" "$WORK/rec6" -exec touch -h -d "-2 days" {} +
# a root that is a symlink (to a real orphan-shaped dir), and a tree that is a dangling symlink
mkdir -p "$WORK/linked"; orphan "$WORK/linked" "$(ologs wt-linked)/.run-owner" "-2 days"
R7=$(oroot wt-linked); ln -s "$WORK/linked" "$R7"; touch -h -d "-2 days" "$R7"   # old, so only the real-directory rule stops it
mkdir -p "$WORK/wt-dangle/build"; ln -s "$WORK/nowhere" "$WORK/wt-dangle/build/x64-debug"
R8=$(oroot wt-dangle); orphan "$R8" "$(ologs wt-dangle)/.run-owner" "-2 days"
echo 999999999 > "$OWN"
bash "$TB" setup "$B" "$OWN" --scratch "$S" > "$WORK/tb.out" 2>&1; rc=$?
check "setup sweeps a root whose build tree is gone, with that tree's temp base, and logs it" \
    "$rc $([[ -e "$R0" ]] && echo root-left || echo root-gone) $([[ -e "$gbase" ]] && echo base-left || echo base-gone) $(grep -c "removed the orphaned scratch root $R0 (its tree $WORK/deleted-wt/build/x64-debug is gone)" "$WORK/tb.out")" \
    "0 root-gone base-gone 1"
keep=""; for r in "$R1" "$R2" "$R3" "$R4" "$R5" "$WORK/axl-0dead3x" "$WORK/axl-0dead8" "$R6" "$R7" "$R8"; do
    [[ -e "$r" || -L "$r" ]] && keep+="k" || keep+=" GONE:${r##*/} "; done
check "...and keeps: tree exists, recent root, recent file deep inside, recent marker, relative record, wrong name, name not its tag, non-regular marker, symlinked root, dangling-symlink tree" \
    "$keep $([[ -e "$WORK/linked/axl-poolst.killed" ]] && echo link-target-kept)" "kkkkkkkkkk link-target-kept"
check "...and its own root is still made" "$(head -c 4096 "$S/.axl-scratch-owner")" "$OWN"
# A tree that REAPPEARS between the sweep's check and its claim (recreated,
# its run about to use the root): the rename-claim re-checks, and puts the
# root back whole. Simulated by a wrapper mv that recreates the tree.
R9=$(oroot wt-back); orphan "$R9" "$(ologs wt-back)/.run-owner" "-2 days"
mkdir -p "$WORK/mvbin"
printf '#!/bin/bash\n/usr/bin/mv "$@" || exit\n[[ " $* " == *" %s "* ]] && mkdir -p "%s"\nexit 0\n' "$R9" "$(ologs wt-back)" > "$WORK/mvbin/mv"
chmod +x "$WORK/mvbin/mv"
echo 999999999 > "$OWN"
PATH="$WORK/mvbin:$PATH" bash "$TB" setup "$B" "$OWN" --scratch "$S" > "$WORK/tb.out" 2>&1; rc=$?
check "...a tree that reappears after the check gets its root back, whole" \
    "$rc $(LC_ALL=C ls -A "$R9" 2>/dev/null | paste -sd' ') $(ls -d "$WORK"/.axl-sweep.* 2>/dev/null | wc -l)" "0 .axl-scratch-owner axl-poolst.killed 0"
# A tree path whose stat HANGS (a hard NFS mount whose server is gone) is
# skipped within the bound, never waited on. Simulated by a wrapper stat.
R10=$(oroot wt-hang); orphan "$R10" "$(ologs wt-hang)/.run-owner" "-2 days"
mkdir -p "$WORK/statbin"
printf '#!/bin/bash\n[[ "$*" == *"%s"* ]] && exec sleep 60\nexec /usr/bin/stat "$@"\n' "$WORK/wt-hang/build/x64-debug" > "$WORK/statbin/stat"
chmod +x "$WORK/statbin/stat"
echo 999999999 > "$OWN"
t0=$SECONDS
PATH="$WORK/statbin:$PATH" timeout 40 bash "$TB" setup "$B" "$OWN" --scratch "$S" > "$WORK/tb.out" 2>&1; rc=$?
check "...a tree path whose stat hangs is skipped within the bound, the root kept" \
    "$rc $(( SECONDS - t0 < 20 )) $([[ -e "$R10" ]] && echo kept)" "0 1 kept"
if unshare -rm true 2>/dev/null; then
    R11=$(oroot wt-mnt); orphan "$R11" "$(ologs wt-mnt)/.run-owner" "-2 days"
    mkdir -p "$R11/fsa"; find "$R11" -exec touch -h -d "-2 days" {} +
    out=$(unshare -rm bash -c 'mount -t tmpfs none "$1/fsa" && : > "$1/fsa/img" || exit 9
        echo 999999999 > "$4"; bash "$2" setup "$3" "$4" --scratch "$5" > "$6/tb5.out" 2>&1; echo "rc=$?"
        ls "$1/fsa" "$1/axl-poolst.killed"
        grep -c "orphaned scratch root $1 has a filesystem still mounted in it -- left" "$6/tb5.out"' \
        _ "$R11" "$TB" "$B" "$OWN" "$S" "$WORK")
    check "...and an orphan with a filesystem still mounted in it is left whole, logged, and setup goes on" \
        "$(grep -v ':$' <<< "$out" | grep -v '^$' | paste -sd' ')" "rc=0 disk.qcow2 img 1"
else
    echo "  SKIP: an orphan with a filesystem mounted in it (no user mount namespace here)"
fi
for r in "$WORK"/axl-*; do [[ "$r" == "$S" ]] || rm -rf "$r"; done
rm -rf "$WORK/linked" "$WORK/rec6" "$WORK"/wt-* "$WORK/live-wt" "$gbase"

echo "=== the tests' TMPDIR is the tree's scratch root ==="
# Every test's environment (AXL_IT_ENV) carries TMPDIR=<root>, and the setup
# fixture is handed the same root -- one string, so they cannot drift. The
# root is per TREE (the registration's tag): two worktrees, or a stub run and
# a real one, never share it.
reg=$(env -u TMPDIR ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 2>/dev/null)
tenv=$(jq -r '.tests[] | select(.name == "integration.test-tar-qemu") | .properties[] | select(.name == "ENVIRONMENT") | .value[]' <<< "$reg" | sed -n 's/^TMPDIR=//p')
sroot=$(jq -r '.tests[] | select(.name == "integration.tmp-setup") | .command | join(" ")' <<< "$reg" | sed -nE 's/.* --scratch ([^ ]+).*/\1/p')
check "a test's TMPDIR is the scratch root setup is handed, /tmp/axl-<6 hex>" \
    "$([[ -n "$tenv" && "$tenv" == "$sroot" ]] && echo same) $([[ "$sroot" =~ ^/tmp/axl-[0-9a-f]{6}$ ]] && echo shape)" "same shape"
aroot=$(env -u TMPDIR ctest --test-dir "$PROJECT_DIR/build/aa64-debug" --show-only=json-v1 2>/dev/null \
    | jq -r '.tests[] | select(.name == "integration.tmp-setup") | .command | join(" ")' | sed -nE 's/.* --scratch ([^ ]+).*/\1/p')
check "...and another tree's root is another directory" "$([[ -n "$aroot" && "$aroot" != "$sroot" ]] && echo apart)" "apart"
# ALWAYS under /tmp, whatever the caller's TMPDIR: the root exists to keep
# socket paths short, and even /var/tmp (4 bytes longer) overflows a pool
# test's deepest socket by a byte.
check "...under /tmp even when the caller's TMPDIR is elsewhere" \
    "$(TMPDIR=/var/tmp ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 2>/dev/null \
        | jq -r '.tests[] | select(.name == "integration.tmp-setup") | .command | join(" ")' | grep -cE ' --scratch /tmp/axl-[0-9a-f]{6}( |$)')" "1"

echo "=== a front end's settings never reach a nested run ==="
# A front end sets AXL_IT_* / AXL_PREP_* in ctest's environment, and every
# test inherits them -- including a test that starts a NESTED stub ctest,
# whose prep would then empty the outer run's tallies and manifest. Such a
# test clears them (lib/preset-env.sh), whatever their names.
lk=$(env AXL_IT_LOGDIR=/outer AXL_IT_NEWKNOB=1 AXL_PREP_TESTS=/x KEEP_ME=1 bash -c '
    source "$1/lib/preset-env.sh"; preset_env_unset "$2" || exit 9
    env | grep -E "^(AXL_IT_|AXL_PREP_|KEEP_ME=)" | sort' _ "$SCRIPT_DIR" "$PROJECT_DIR")
check "preset_env_unset clears every AXL_IT_* and AXL_PREP_*, named or not, and nothing else" "$lk" "KEEP_ME=1"
# A relative path would be created against ctest's cwd and read against the
# tests' (the source root): two places. Refused, as a bad AXL_IT_TIMEOUT is.
check "a relative AXL_IT_LOGDIR registers a failing integration.bad-env" \
    "$(AXL_IT_LOGDIR=rel/logs ctest --test-dir "$PROJECT_DIR/build/x64-debug" -N 2>/dev/null | grep -cE 'Test +#[0-9]+: integration\.bad-env$')" "1"

echo "ctest-integration: $PASS passed, $FAIL failed"
(( FAIL == 0 && PASS > 0 ))
