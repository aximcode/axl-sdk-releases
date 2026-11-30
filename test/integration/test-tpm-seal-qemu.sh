#!/bin/bash
# test-meta: arch=x64 needs=swtpm est=16 local-only=0 guest=tpm
# guest=tpm (2026-11-30): the pool's TPM class (axlvmpool DESIGN §11 item 53),
#   a swtpm TPM 2.0 whose state the guest's snapshot carries, so a lease's
#   TPM has the boot's history (the PCRs sealing binds to); run-qemu.sh --tpm
#   runs on it (its own swtpm when booted). The seal and the unseal are one
#   run.
# test-tpm-seal-qemu.sh — axl_tpm_seal / axl_tpm_unseal against a
# swtpm-backed TPM 2.0.
#
# Auxiliary single-binary test (opt-out of the test-axl.sh ratchet).
# The unit suite boots with no TPM, so axl_tpm_present() is false and
# AxlTestPlatform's test_tpm_seal takes its argument-validation +
# SKIP-balanced "absent" branch. The real seal->unseal round-trip — a
# full TPM2 CreatePrimary/PCR_Read/Create/Load/StartAuthSession/PolicyPCR/
# Unseal chain over EFI_TCG2_PROTOCOL.SubmitCommand — only runs with an
# actual TPM. This wires one via swtpm and asserts the present-branch
# round-trip recovers the sealed secret.
#
# x64 only: tpm-tis is the well-supported QEMU model and the marshaling
# is arch-independent (fixed-width big-endian fields), so x64 validation
# suffices. (The absent path is covered on both arches by test-axl.sh.)
#
# Usage: ./test/integration/test-tpm-seal-qemu.sh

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
LOG="$WORK/qemu.log"
axl_trap_exit 'rm -rf "$WORK"'

# Seal -> Unseal exercises a primary-key derivation (CreatePrimary), which
# is slow on a software-emulated TPM — hence the generous timeout.
timeout 200s "$PROJECT_DIR/scripts/run-qemu.sh" --timeout 170 --tpm \
    "$EFI" > "$LOG" 2>&1 || true

grep -iE "tpm seal|tpm unseal|TPM-SEAL|EXCEPTION" "$LOG" || true

fail=0

# The present branch must have run and passed the round-trip.
expect=(
    "tpm seal: succeeds when present"
    "tpm unseal: succeeds when present"
    "tpm seal/unseal round-trips the secret"
)
for line in "${expect[@]}"; do
    grep -qF "PASS: $line" "$LOG" \
        || { echo "  MISS: PASS: $line"; fail=1; }
done

grep -qF "TPM-SEAL:ok" "$LOG" \
    || { echo "  HIT: round-trip marker TPM-SEAL:ok not emitted"; fail=1; }

# No seal failures, and the absent branch must NOT have run (TPM detected).
grep -qE "^FAIL: tpm seal:|^FAIL: tpm unseal:" "$LOG" \
    && { echo "  HIT: a tpm seal/unseal check FAILED"; fail=1; }
grep -qF "tpm seal: SKIP balance (no TPM)" "$LOG" \
    && { echo "  HIT: test_tpm_seal took the absent branch (TPM not detected)"; fail=1; }
grep -qiE "EXCEPTION|invalid opcode" "$LOG" && { echo "  HIT: CPU exception"; fail=1; }

if (( fail )); then
    echo "FAIL: TPM seal/unseal round-trip"
    exit 1
fi
echo "All TPM seal/unseal round-trip checks passed."
exit 0
