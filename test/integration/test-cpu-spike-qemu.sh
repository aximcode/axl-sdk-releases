#!/bin/bash
# test-meta: arch=x64 needs= est=70 local-only=0 builds=cpu-spin-fixture guest=none
# guest=none: the CPU-spike sampler's warm-up and verdict on a booted guest
#   are the subject.
# test-cpu-spike-qemu.sh — the CPU-spike detector actually detects.
#
# run-qemu.sh has had a CPU-spike sampler on by default for a long time, but
# our integration suites build their own TEST_QEMU_CMD in common-test.sh and
# never call run-qemu.sh, so they ran with NO sampling at all: a guest that
# busy-waits after boot burned its whole timeout with nothing flagged. The
# sampler now lives in scripts/axl-common.sh and both siblings use it.
#
# A detector that has never been shown to fire is not a detector, so this
# drives the whole chain end to end against a REAL spinning guest, using the
# shared cpu-spin-fixture.efi (test/integration/cpu-spin-fixture.c):
#
#   compute — POSITIVE control. A genuine post-boot busy-wait, ~1.0 host core.
#             Must raise the WARN and set TEST_CPU_SPIKE=1.
#   idle    — NEGATIVE control. The same wall-clock duration spent in
#             axl_msleep, i.e. what a correctly-waiting app looks like.
#             Must stay silent.
#
# Both controls are the same guest, same harness, same duration — only the
# guest's CPU behaviour differs, so nothing else can explain a divergence.
#
# UNJUDGED (exit 77, as the timing tests): a spinning guest the host kept from
# its core cannot sustain a spike, so a positive-control miss proves nothing.
# cpu_sampler's run-delay witness (CPU_RUNDELAY=1, set by the lib) judges each
# 0.2 s reading as the detector does: starved when the thread that most wanted
# the CPU waited over 1 - CPU_THRESHOLD of it. Only with no unstarved stretch
# of CPU_SUSTAIN, the failures exactly that control's two spike checks, and no
# sustained spike seen by the sampler itself, is the run UNJUDGED. Measured
# 2026-11-30: at load 25 the spinner got 0.41 cores and failed. Anything else
# stays FAIL -- a dead detector on a quiet box has the whole window unstarved.
#
# Thresholds here match common-test.sh's shipped values, and are derived from
# measurement rather than tuned until quiet:
#   idle guest, post-firmware   0.00-0.02 cores
#   firmware phase (KVM X64)    ~1.0 core for ~11.2 s -- OVMF POST + the EDK2
#                               Shell startup countdown + startup.nsh stalls
#   one fully pegged vCPU       ~1.00-1.05 cores
# so the warm-up must clear ~12 s, and 0.5 cores sits far above idle yet below
# a peg (a threshold at/above 1.0 can never fire on a 1-vCPU guest).
set -euo pipefail

source "$(dirname "$0")/lib/cpu-spike-common.sh"

# run_phase <mode> — boot the fixture in <mode>, leaving the sampler's verdict
# in TEST_CPU_SPIKE, its stderr in PHASE_WARN, its raw numbers in
# PHASE_SUMMARY.
#
# NOT `$( ... )`: a command substitution is a subshell, so the TEST_CPU_SPIKE
# it sets would never reach us. Capture stderr to a file instead.
run_phase() {
    local mode="$1"
    test_add_efi "$TEST_BUILD_DIR/cpu-spin-fixture.efi"
    test_set_startup <<NSH
@echo -off
echo PHASE-$mode-START
cpu-spin-fixture.efi $mode $SPIN_MS
echo PHASE-$mode-DONE
reset -s
NSH
    test_build_image
    test_build_qemu_cmd
    test_add_no_network
    TEST_CPU_SPIKE=0
    rm -f "$TEST_TMPDIR/cpu-summary.txt.rundelay"
    test_run_foreground "$RUN_SECS" 2>"$TEST_TMPDIR/$mode.err" || true
    PHASE_RUNDELAY=$(cat "$TEST_TMPDIR/cpu-summary.txt.rundelay" 2>/dev/null || true)
    PHASE_WARN=$(cat "$TEST_TMPDIR/$mode.err" 2>/dev/null || true)
    PHASE_SUMMARY=$(cat "$TEST_TMPDIR/cpu-summary.txt" 2>/dev/null || echo "0 0 0")
    test_clean_log
}

# ---------------------------------------------------------------------------
# POSITIVE control — a real post-boot busy-wait MUST be flagged
# ---------------------------------------------------------------------------
echo "=== compute (positive control: expect a CPU-spike WARN) ==="
run_phase compute
echo "    sampler: $PHASE_SUMMARY   (peak sustain_max mean)"
COMPUTE_SUMMARY="$PHASE_SUMMARY"
STARVED=0
spike_starved "$PHASE_RUNDELAY" && STARVED=1
echo "    witness: $STARVE_FIG$( ((STARVED)) && echo ' -- STARVED: held under the threshold')"
SPIKE_MISSES=0

if grep -q "CPUSPIN: begin compute" "$TEST_CLEAN_LOG" 2>/dev/null; then
    pass "the spin guest booted and entered the busy-wait"
else
    fail "the spin guest booted and entered the busy-wait" \
         "no 'CPUSPIN: begin compute' — otherwise a boot failure could masquerade as a spike"
fi

if [[ "$TEST_CPU_SPIKE" == "1" ]]; then
    pass "a post-boot busy-wait sets TEST_CPU_SPIKE"
else
    fail "a post-boot busy-wait sets TEST_CPU_SPIKE" "sampler said: $PHASE_SUMMARY"
    SPIKE_MISSES=$((SPIKE_MISSES + 1))
fi

if [[ "$PHASE_WARN" == *"WARN: CPU spike"* ]]; then
    pass "the spike reaches the caller as a WARN line on stderr"
else
    fail "the spike reaches the caller as a WARN line on stderr" "got: $PHASE_WARN"
    SPIKE_MISSES=$((SPIKE_MISSES + 1))
fi

# ---------------------------------------------------------------------------
# NEGATIVE control — the same guest, waiting properly, MUST NOT be flagged
# ---------------------------------------------------------------------------
echo "=== idle (negative control: expect silence) ==="
run_phase idle
echo "    sampler: $PHASE_SUMMARY   (peak sustain_max mean)"

if grep -q "CPUSPIN: begin idle" "$TEST_CLEAN_LOG" 2>/dev/null; then
    pass "the idle guest booted and entered the wait"
else
    fail "the idle guest booted and entered the wait" "no 'CPUSPIN: begin idle'"
fi

if [[ "$TEST_CPU_SPIKE" == "0" ]]; then
    pass "an event-driven wait is not flagged (firmware boot alone does not trip it)"
else
    fail "an event-driven wait is not flagged" "sampler said: $PHASE_SUMMARY"
fi

if [[ "$PHASE_WARN" != *"WARN: CPU spike"* ]]; then
    pass "no WARN line for a correctly-waiting guest"
else
    fail "no WARN line for a correctly-waiting guest" "got: $PHASE_WARN"
fi

# The negative control must not pass because there was nothing to measure: a
# guest that died inside the warm-up writes "0.00 0.00 0.000" and would look
# clean for the wrong reason. Require a real, non-degenerate sample.
idle_mean=$(awk '{print $3+0}' <<<"$PHASE_SUMMARY")
idle_peak=$(awk '{print $1+0}' <<<"$PHASE_SUMMARY")
if awk -v m="$idle_mean" -v p="$idle_peak" 'BEGIN{exit !(m > 0 || p > 0)}'; then
    pass "the idle guest was actually sampled after the warm-up (mean ${idle_mean} cores)"
else
    fail "the idle guest was actually sampled after the warm-up" \
         "summary was all-zero — the guest did not outlive the warm-up, so the silence proves nothing"
fi

# Phase 3, run-qemu.sh's exit code, is test-cpu-spike-runqemu-qemu.sh: a
# separate test so the two halves run in parallel.

echo
# UNJUDGED only when the failures are EXACTLY the positive control's two
# spike checks, its guest measurably had no unstarved stretch long enough to
# spike, and the sampler itself saw no sustained spike (a streak the verdict
# then missed is a defect load cannot cause). A WARN missed alone is
# plumbing: TEST_CPU_SPIKE and the WARN come from one cpu_summary call. Any
# other failure, or no witness, stays a FAIL.
compute_sustain=$(awk '{print $2+0}' <<<"$COMPUTE_SUMMARY")
if (( FAIL == 2 && SPIKE_MISSES == 2 && STARVED )) \
        && awk -v s="$compute_sustain" -v t="$CPU_SUSTAIN" 'BEGIN { exit !(s < t) }'; then
    echo "UNJUDGED: the positive control's guest was kept from its core ($STARVE_FIG) -- load, not a verdict"
    printf "cpu-spike detector: UNJUDGED -- %d passed, %d spike checks unjudged under CPU starvation (%s); re-run on a quiet box\n" \
        "$PASS" "$FAIL" "$TEST_ARCH"
    exit 77
fi
printf "cpu-spike detector: %d passed, %d failed (%s)\n" "$PASS" "$FAIL" "$TEST_ARCH"
[[ $FAIL -eq 0 ]] || exit 1
