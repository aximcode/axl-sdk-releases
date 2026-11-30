#!/bin/bash
# test-meta: arch=x64 needs=swtpm est=21 local-only=0 guest=tpm
# guest=tpm (2026-11-30): the pool's TPM class (axlvmpool DESIGN §11 item 53),
#   a swtpm TPM 2.0 whose state the guest's snapshot carries; run-qemu.sh
#   --tpm-state runs on it (its own swtpm when booted). The two-run EK check
#   means, leased, that a restored guest meets the same TPM (the second run
#   restores the lease's snapshot), and booted, that a TPM power-cycle on one
#   state directory keeps its seeds (run-qemu.sh starts a new swtpm each run).
# test-tpm-qemu.sh — axl_tpm_* against a swtpm-backed TPM 2.0.
#
# Auxiliary single-binary test (opt-out of the test-axl.sh ratchet).
# The unit suite boots with no TPM, so axl_tpm_present() is false and
# AxlTestPlatform's test_tpm takes its deterministic "absent" branch.
# The populated path — a real EFI_TCG2_PROTOCOL.GetCapability call that
# fills the hand-written EFI_TCG2_BOOT_SERVICE_CAPABILITY struct — can
# only run with an actual TPM. This wires one via swtpm (the same
# emulator axl-emulate spawns) and asserts the present-branch checks
# pass, validating the struct layout end to end.
#
# x64 only: tpm-tis is the well-supported QEMU model; the capability
# struct uses fixed-width fields with natural alignment, so its parse
# is arch-independent and x64 validation suffices. (The absent path is
# covered on both arches by test-axl.sh.)
#
# Usage: ./test/integration/test-tpm-qemu.sh

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"

export TEST_SKIP_RATCHET=1

EFI="$("$PROJECT_DIR/scripts/build-prefix.sh" --abs x64)/AxlTestPlatform.efi"
"$PROJECT_DIR/scripts/axl-build.sh" ARCH=x64 tests 2>&1 | tail -1

# Where run-qemu.sh --tpm looks: SWTPM, then PATH, then /usr/bin/swtpm.
SWTPM="${SWTPM:-$(command -v swtpm || true)}"
[[ -n "$SWTPM" || ! -x /usr/bin/swtpm ]] || SWTPM=/usr/bin/swtpm
if [[ -z "$SWTPM" ]]; then
    echo "SKIP: swtpm not found (install swtpm, or set SWTPM=/path/to/swtpm)"
    exit 0
fi

WORK="$(mktemp -d)"
STATE="$WORK/state"        # persistent TPM state (shared across both boots)
LOG="$WORK/qemu.log"
mkdir -p "$STATE"
axl_trap_exit 'rm -rf "$WORK"'

# Run AxlTestPlatform with a TPM (run-qemu.sh --tpm-state: booted, a swtpm of
# its own on STATE, which a second swtpm on the same directory reloads with
# the persisted Endorsement Primary Seed, so the EK it derives is identical;
# leased, the lease's TPM, the snapshot's in every run). Its test_tpm takes
# the present branch (GetCapability + EK read). Run twice, to prove the EK is
# stable across boots. The EK read derives a primary in the endorsement
# hierarchy, which on a TCG-emulated CPU is slower than the capability query
# -- hence the generous timeout.
LOG2="$WORK/qemu2.log"

# Each run's mode (pooled, or a boot: fg) from its TIMING line -- the runner's
# timing log when it keeps one, else one of this test's own.
TLOG="${AXL_TEST_TIMING_LOG:-$WORK/timing.log}"
export AXL_TEST_TIMING_LOG="$TLOG"
: >> "$TLOG"
run_once() {
    local out="$1" off seg
    off=$(stat -c %s "$TLOG")
    timeout 200s "$PROJECT_DIR/scripts/run-qemu.sh" --timeout 170 \
        --tpm-state "$STATE" "$EFI" > "$out" 2>&1 || true
    seg=$(tail -c "+$(( off + 1 ))" "$TLOG")
    RUN_MODE=none
    if [[ "$seg" =~ TIMING:\ run-qemu\ mode=([a-z]+) ]]; then RUN_MODE="${BASH_REMATCH[1]}"; fi
}

# Boot 1, then a full TPM power-cycle (a new swtpm, the same state dir) --
# or, leased, a restore of the same snapshot -- and boot 2.
run_once "$LOG"; MODE1="$RUN_MODE"
run_once "$LOG2"; MODE2="$RUN_MODE"
grep -iE "tpm:|EK-PUB|EXCEPTION" "$LOG" || true

fail=0

# The present branch must have run and passed (proves the TCG2 protocol
# was located, GetCapability filled the struct, and the EK was read).
expect=(
    "tpm: get_capability succeeds when present"
    "tpm: at least one active PCR bank"
    "tpm: supported hash bitmap covers the active banks"
    "tpm: read_ek_pub succeeds when EK present"
    "tpm: read_ek_pub reports a known EK algorithm"
    "tpm: EK length matches its algorithm"
    "tpm: read_ek_pub size query matches"
    "tpm: read_ek_pub too-small buffer -> AXL_ERR + required size"
    "tpm: read_ek_pub is deterministic within a boot"
)
for line in "${expect[@]}"; do
    grep -qF "PASS: $line" "$LOG" \
        || { echo "  MISS: PASS: $line"; fail=1; }
done

# The two runs on the same TPM: both leased (the snapshot's) or both booted
# (swtpm on STATE). One of each -- a pool failure that booted the second --
# compares two TPMs, whose EKs differ by construction.
if [[ "$MODE1" != "$MODE2" ]]; then
    echo "  HIT: the two runs ran apart (mode=$MODE1, then mode=$MODE2): a lease's TPM and a booted swtpm's are different TPMs"
    fail=1
fi
# Acceptance: two boots against the same TPM return identical EK bytes.
ek1=$( { grep -oE "EK-PUB:[0-9]+:[0-9a-f]+" "$LOG"  || true; } | head -1)
ek2=$( { grep -oE "EK-PUB:[0-9]+:[0-9a-f]+" "$LOG2" || true; } | head -1)
if [[ -z "$ek1" ]]; then
    echo "  HIT: no EK-PUB emitted (EK read failed?)"; fail=1
elif [[ "$ek1" != "$ek2" ]]; then
    echo "  HIT: EK differs across boots ('$ek1' vs '$ek2')"; fail=1
else
    echo "  PASS: EK identical across two runs, both mode=$MODE1 ($ek1)"
fi

# No tpm failures, and the absent branch must NOT have run (TPM detected).
grep -qE "^FAIL: tpm:" "$LOG" && { echo "  HIT: a tpm check FAILED"; fail=1; }
grep -qF "SKIP balance (no TPM" "$LOG" \
    && { echo "  HIT: test_tpm took the absent branch (TPM not detected)"; fail=1; }
grep -qiE "EXCEPTION|invalid opcode" "$LOG" && { echo "  HIT: CPU exception"; fail=1; }

if (( fail )); then
    echo "FAIL: TPM populated-path checks"
    exit 1
fi
echo "All TPM populated-path + EK checks passed."
exit 0
