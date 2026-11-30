#!/bin/bash
# test-meta: arch=both needs= est=12 local-only=0 builds=time-settime-selftest guest=plain
# arch=both since 2026-08-19 -- but until 2026-11-29 the script built x64 and
# passed run-qemu.sh no --arch, so its "AARCH64" run booted the x64 image on
# X64 (the pool said so: "--arch X64; the lease is AARCH64") and the claimed
# AARCH64 pass tested nothing of AARCH64. It now builds and runs the arch it is
# given, and checks the image is that arch's (its PE machine field).
# test-time-qemu.sh — round-trip the RTC-write API
# (axl_time_set_realtime / axl_time_set_unix) against OVMF's emulated
# real-time clock.
#
# Auxiliary single-binary test (opt-out of the test-axl.sh ratchet).
# gRT->SetTime mutates real firmware state, so there is no unit-test
# seam for it — the write path is only exercisable end-to-end under
# QEMU/OVMF. The selftest sets a known calendar time and a known Unix
# instant, reads each back via axl_time_realtime, asserts the fields
# round-trip, checks input validation, and restores the original clock.
#
# Usage: ./test/integration/test-time-qemu.sh

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"

export TEST_SKIP_RATCHET=1

# --arch X64|AARCH64, as the runner passes it.
ARCH=X64
while [[ $# -gt 0 ]]; do
    case "$1" in
        --arch) ARCH="$2"; shift 2 ;;
        *) echo "ERROR: unknown argument $1" >&2; exit 2 ;;
    esac
done

declare -A NATIVES=([X64]=x64 [AARCH64]=aa64)
NATIVE="${NATIVES[$ARCH]:-}"
[[ -n "$NATIVE" ]] || { echo "ERROR: --arch X64|AARCH64, not $ARCH" >&2; exit 2; }
EFI="$("$PROJECT_DIR/scripts/build-prefix.sh" --abs "$NATIVE")/time-settime-selftest.efi"
"$PROJECT_DIR/scripts/axl-build.sh" ARCH="$NATIVE" time-settime-selftest 2>&1 | tail -2

# The image is the arch under test: its PE machine field (at e_lfanew + 4)
# -- 8664 on X64, aa64 on AARCH64. An aa64 run of an x64 image boots it on
# X64 and passes, testing nothing of AARCH64 (this test did, unseen, until
# 2026-11-29).
pe_machine() {
    local off
    off=$(od -An -tu4 -j60 -N4 "$1" | tr -d ' ')
    od -An -tx2 -j$(( off + 4 )) -N2 "$1" | tr -d ' '
}
declare -A WANT_MACHINE=([X64]=8664 [AARCH64]=aa64)
got=$(pe_machine "$EFI")
if [[ "$got" != "${WANT_MACHINE[$ARCH]}" ]]; then
    echo "FAIL: $EFI is PE machine $got, not $ARCH's ${WANT_MACHINE[$ARCH]}"
    exit 1
fi

log="$(mktemp)"
axl_trap_exit 'rm -f "$log"'

timeout 90s "$PROJECT_DIR/scripts/run-qemu.sh" --arch "$ARCH" --timeout 40 "$EFI" 2>&1 \
    | tee "$log" \
    | grep -iE "RT:|UX:|TIME-SETTIME-SELFTEST|FAIL:|EXCEPTION" || true

fail=0
grep -qE "^TIME-SETTIME-SELFTEST: [0-9]+ passed, 0 failed" "$log" \
    || { echo "  MISS: clean selftest verdict"; fail=1; }
grep -qiE "EXCEPTION|invalid opcode" "$log" && { echo "  HIT: CPU exception"; fail=1; }

if (( fail )); then
    echo "FAIL: RTC SetTime round-trip"
    exit 1
fi
echo "All RTC SetTime round-trip checks passed."
exit 0
