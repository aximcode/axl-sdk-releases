#!/bin/bash
# test-meta: arch=both needs= est=30 local-only=0 guest=standard
# test-meta: builds=verdict-quiet
# test-mem-verdict-quiet-qemu.sh -- axl_mem_set_verdict_quiet: a program
# incidental to a script (a wait: the sleep tool) prints no CLEAN teardown
# verdict, so it cannot vouch for -- or add to the count of -- the program a
# harness is judging; but a LEAK report it always prints.
#
#   verdict-quiet.efi        quiet, clean: no verdict line at all
#   verdict-quiet.efi leak   quiet, 16 bytes leaked: the report, exactly
#   verdict-quiet.efi loud   CONTROL: not quiet, clean -- the verdict, once
#
# Usage: ./test/integration/test-mem-verdict-quiet-qemu.sh [--arch X64|AARCH64]

set -euo pipefail
export TEST_SKIP_RATCHET=1
source "$(dirname "$0")/common-test.sh"
test_parse_args "$@"
test_setup

declare -A _MK=([X64]=x64 [AARCH64]=aa64)
"$PROJECT_DIR/scripts/axl-build.sh" ARCH="${_MK[$TEST_ARCH]}" verdict-quiet 2>&1 | tail -2
test_add_efi "$(test_build_dir)/verdict-quiet.efi"

test_use_nsh
test_build_image
echo "=== axl_mem_set_verdict_quiet ($TEST_ARCH) ==="
test_build_qemu_cmd
test_add_no_network
test_run_foreground 40
test_clean_log

PASS=0
FAIL=0
same() {
    if [[ "$2" == "$3" ]]; then echo "  PASS: $1"; PASS=$((PASS + 1))
    else echo "  FAIL: $1"; echo "    got:  $2"; echo "    want: $3"; FAIL=$((FAIL + 1)); fi
}
# between TAG: the verdict lines between TAG-BEGIN and TAG-END, timestamps
# dropped, one per line.
between() {
    awk -v b="$1-BEGIN" -v e="$1-END" '
        $0 == b { on = 1; next }  index($0, e) == 1 { on = 0 }
        on && /mem: no leaks detected|=== AxlMem leak report/ { sub(/^[0-9:.]+ /, ""); print }
    ' "$TEST_CLEAN_LOG"
}

same "quiet, nothing leaked: no verdict line at all" "$(between VQ-CLEAN)" ""
# ...and not because it died before teardown: it exited, status 0.
same "CONTROL: the quiet clean run exited normally (VQ-CLEAN-END rc=0x0)" \
    "$(grep -acx 'VQ-CLEAN-END rc=0x0' "$TEST_CLEAN_LOG")" "1"
same "quiet, 16 bytes leaked: the leak report all the same" "$(between VQ-LEAK)" \
    "[WARN]  mem: === AxlMem leak report: 1 allocations, 16 bytes ==="
same "CONTROL: not quiet, nothing leaked: the clean verdict, once" "$(between VQ-LOUD)" \
    "[INFO]  mem: no leaks detected"
same "CONTROL: the script ran to its end" "$(grep -acx 'VQ-LOUD-END' "$TEST_CLEAN_LOG")" "1"
# The leaking run is deliberate: the gate must see it.
gate_rc=0
test_check_leaks > /dev/null 2>&1 || gate_rc=$?
same "the leak gate sees the quiet program's leak" "$gate_rc" "1"
test_cleanup

echo ""
printf "mem-verdict-quiet: %d passed, %d failed (%s)\n" "$PASS" "$FAIL" "$TEST_ARCH"
[[ $FAIL -eq 0 && $PASS -gt 0 ]]
