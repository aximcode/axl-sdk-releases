#!/bin/bash
# test-meta: arch=both needs=gpu est=30 local-only=0 builds=console-share-selftest guest=gpu
# test-console-share-qemu.sh -- AxlConsoleShare against a real console take-over.
#
# console-share-selftest.efi (see its header) runs nine scenarios with
# in-process fake transports as the sessions and prints one "CSF: sN ..."
# line per scenario after giving the console back. Every line is pinned
# exactly here: back-pressure and recovery by repaint, repaint pieces that
# are whole UTF-8 and whole escape sequences, a flush over write_max, a 4 KB
# paste through the 63-key ring, a view-only session, a console reshape, a
# close hook that closes its session at once, the farewell, and the
# mute / release / free lifecycle.
#
# --gpu is REQUIRED: OVMF's GraphicsConsole enumerates its text modes from the
# GOP, and without one there is a single mode and s6 cannot reshape. s6 then
# says SKIP, and this runner treats that as a failure -- a scenario that
# cannot discriminate is not a passing one.
#
# Usage: ./test/integration/test-console-share-qemu.sh [X64|AARCH64|both]

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"

if [ "${1:-}" = "--arch" ]; then WHICH="${2:-both}"; else WHICH="${1:-both}"; fi
case "$WHICH" in
    X64)     ARCHES=(X64) ;;
    AARCH64) ARCHES=(AARCH64) ;;
    both)    ARCHES=(X64 AARCH64) ;;
    *) echo "usage: $0 [X64|AARCH64|both]" >&2; exit 2 ;;
esac

EXPECTED=(
    "CSF: s1 first-repaints=1/1 refused=1 blocked-attempts=0 recovered-by-repaint=1 has-line-2=1 a-live-no-repaint=1"
    "CSF: s2 big=1 max-write-ok=1 utf8-bad=0 seq-cut=0 text=1"
    "CSF: s3 repainted=1 max-write-ok=1 refused=0"
    "CSF: s4 paste=4096/4096 in-order=1"
    "CSF: s5 notice-exact=1 writes=1 input-ignored=1"
    "CSF: s6 set=1 resize-calls=1 size-ok=1 sessions-repainted=1"
    "CSF: s7 closes=1 closed=1"
    "CSF: s8 too-long=-4 rc=0 exact=1 again=-5 silent-after=1"
    "CSF: s9 open-after-mute-refused=1 resize-after-mute=0 release=0 device-gone=1 farewell-after=0"
    "CSF: free=0"
    "CSF: MEM-CORRUPTION 0"
    "CSF: 31 passed, 0 failed"
)

overall_fail=0

run_one() {
    local arch="$1" native_arch out efi log line got pass=0 fail=0

    case "$arch" in
        X64)     native_arch="x64";  out="$("$PROJECT_DIR/scripts/build-prefix.sh" --abs x64)" ;;
        AARCH64) native_arch="aa64"; out="$("$PROJECT_DIR/scripts/build-prefix.sh" --abs aa64)" ;;
    esac
    efi="$out/console-share-selftest.efi"

    echo "=== console share ($arch) ==="
    "$PROJECT_DIR/scripts/axl-build.sh" ARCH="$native_arch" \
        console-share-selftest 2>&1 | tail -1

    log="$(mktemp)"
    timeout 240s "$PROJECT_DIR/scripts/run-qemu.sh" \
        --arch "$arch" --gpu --timeout 120 "$efi" > "$log" 2>&1 || true

    # The fixture's lines, CR stripped (the serial console ends lines CRLF).
    got="$(grep -a '^CSF: ' "$log" | tr -d '\r' || true)"
    printf '%s\n' "$got" | sed 's/^/    /'
    for line in "${EXPECTED[@]}"; do
        if [[ "$(grep -cxF -- "$line" <<< "$got" || true)" == 1 ]]; then
            pass=$((pass + 1))
        else
            fail=$((fail + 1))
            echo "  FAIL ($arch): missing exactly once: $line"
        fi
    done
    if grep -q '^CSF: FAIL ' <<< "$got"; then
        fail=$((fail + 1))
        echo "  FAIL ($arch): the fixture reported failed checks (above)"
    fi
    rm -f "$log"
    echo "  $arch: $pass passed, $fail failed"
    if (( fail > 0 )); then
        overall_fail=$((overall_fail + 1))
    fi
}

for arch in "${ARCHES[@]}"; do
    run_one "$arch"
    echo
done

if (( overall_fail > 0 )); then
    echo "console-share: $overall_fail arch(es) failed"
    exit 1
fi
echo "console-share: all checks passed."
exit 0
