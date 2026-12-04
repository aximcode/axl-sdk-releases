#!/bin/bash
# test-meta: arch=x64 needs= est=100 local-only=0 builds=
# test-loop-judge-timing-qemu.sh -- AxlTestLoop's driver idle-budget timing
# bounds are judged ONLY when the run asks (--judge-timing): verify's quiet
# slot (scripts/qloop-verdict.sh) asks; every other run -- the concurrent unit
# jobs, the release suite's unit step, a bare test-axl.sh -- skips them.
#
# Why it matters: docs/AXL-Build-System-Design.md §10.14 says the concurrent
# unit runs never judge these bounds, but the binary's own host-noise probe
# was the only gate, and load that slows a vCPU without preempting it passes
# the probe. On 2026-11-30 a concurrent x64 unit job at load ~8 judged
# "a tick queued behind an overrun one does not stop the extension" and FAILED
# it; alone (qloop, and an x64-only rerun) it passed. Asked-for, the rule is
# true by construction.
#
#   default   test-axl.sh, no TEST_LOOP_JUDGE_TIMING: the timing bounds are a
#             counted skip with this exact reason (whether or not the host
#             probe voided the attempts), and the binary prints no
#             `LOOP-TIMING: judged` marker. The functional checks are not
#             asserted here: a voided attempt skips them too, by load.
#   judged    TEST_LOOP_JUDGE_TIMING=1 (what qloop-verdict.sh sets): that skip
#             is absent -- the bounds were judged (or voided by the probe,
#             under its own reason)
#
# Usage: ./test/integration/test-loop-judge-timing-qemu.sh
set -uo pipefail
source "$(dirname "$0")/common-test.sh"
export TEST_SKIP_RATCHET=1

PASS=0; FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1"; [[ -n "${2:-}" ]] && echo "    $2"; FAIL=$((FAIL + 1)); }

REASON="loop: driver idle budget timing: judged only in verify's quiet slot (--judge-timing)"
TMP=$(mktemp -d -t axl-loop-judge.XXXXXX) || exit 1
axl_trap_exit 'rm -rf -- "$TMP"'

"$PROJECT_DIR/scripts/axl-build.sh" ARCH=x64 tests > "$TMP/build.log" 2>&1 || {
    echo "FAIL: building the unit binaries:"; tail -20 "$TMP/build.log"
    exit 1
}

# run_loop <log> [env...] -- AxlTestLoop alone through test-axl.sh, its serial
# log kept. The binary's own verdict does not matter here, only what it was
# told; its exit status is reported, not judged.
run_loop() {
    local log="$1"; shift
    env "$@" TEST_APPS_ONLY=AxlTestLoop timeout 300 \
        "$PROJECT_DIR/test/integration/test-axl.sh" --log "$log" > "$log.out" 2>&1
    echo "    test-axl.sh exited $?"
}

# serial <log> -- the serial log as the binary printed it: CRs dropped and the
# harness's "[seconds] " timestamp prefix stripped, so lines match exactly.
serial() {
    tr -d '\r' < "$1" | sed -E 's/^\[[ 0-9.]+\] //'
}

echo "=== default: no flag (every concurrent run) ==="
run_loop "$TMP/default.log" -u TEST_LOOP_JUDGE_TIMING
if grep -qxF -e "SKIP[24]: $REASON" -e "SKIP[30]: $REASON" <(serial "$TMP/default.log"); then
    pass "the timing bounds are skipped with the quiet-slot reason"
else
    fail "the timing bounds are skipped with the quiet-slot reason" \
         "no 'SKIP[24|30]: $REASON' line in the serial log"
fi
if grep -qx 'LOOP-TIMING: judged' <(serial "$TMP/default.log"); then
    fail "no LOOP-TIMING: judged marker without the flag" "the bounds were judged"
else
    pass "no LOOP-TIMING: judged marker without the flag"
fi
if grep -q '^=== Results:' <(serial "$TMP/default.log"); then
    pass "the unflagged run reached its Results line"
else
    fail "the unflagged run reached its Results line" "the binary did not finish -- the checks above prove nothing"
fi

echo "=== judged: TEST_LOOP_JUDGE_TIMING=1 (the quiet slot) ==="
run_loop "$TMP/judged.log" TEST_LOOP_JUDGE_TIMING=1
if grep -qF "$REASON" <(serial "$TMP/judged.log"); then
    fail "with the flag, the bounds are not skipped for the quiet-slot reason" \
         "the binary was not told --judge-timing"
else
    pass "with the flag, the bounds are not skipped for the quiet-slot reason"
fi
if grep -q '^=== Results:' <(serial "$TMP/judged.log"); then
    pass "the flagged run reached its Results line"
else
    fail "the flagged run reached its Results line" "the binary did not finish -- the check above proves nothing"
fi

echo
printf "loop judge-timing: %d passed, %d failed (X64)\n" "$PASS" "$FAIL"
[[ $FAIL -eq 0 ]] || exit 1
