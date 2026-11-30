#!/bin/bash
# test-meta: arch=both needs= est=40 local-only=0 builds=sleep guest=standard
# test-sleep-break-qemu.sh -- a Ctrl-C that ends an AXL program in a Shell
# script stops the SCRIPT, as it does for every Shell command.
#
# The Shell's script runner checks its ExecutionBreak event after each line
# (EDK2 ShellPkg Shell.c, RunScriptFileHandle). An AXL program that observes
# a Ctrl-C reads that event, and reading it consumes it -- so, unless the
# program signals it again on its way out, the runner never learns of the
# break and the script goes on: a loop of AXL tools could not be stopped.
# The runtime re-signals the break when an application that observed it exits
# (src/runtime/axl-runtime.c); the interactive Shell clears it before each
# command it reads, so the prompt is unaffected.
#
# The loop is test-sleep-break-qemu.nsh. Booted, startup.nsh runs it and
# leaves the Shell's prompt; on a pooled guest the console is handed to a
# Shell and the script typed there (test_enable_stdin, common-test.sh) --
# either way a Shell at the console runs it, and the typed lines below reach
# that Shell. Lines name files relative to the script's directory, the
# current one in both.
#
# Asserts, over one boot (or lease):
#   - a serial Ctrl-C ends the running `sleep.efi` (its interrupt notice);
#   - the script's loop stops there, and the line after the loop never runs;
#   - the prompt is back: a command typed after it runs once;
#   - the break does not outlive the script: `sleep.efi 3` typed at the
#     prompt exits 0, not 130;
#   - a line typed ahead while that sleep runs is not eaten by it: it runs
#     once the sleep ends, as after the Shell's own `stall`;
#   - a script run afterwards, not interrupted, runs to its end.
#
# Usage: ./test/integration/test-sleep-break-qemu.sh [--arch X64|AARCH64]

export TEST_SKIP_RATCHET=1
source "$(dirname "$0")/common-test.sh"

test_parse_args "$@"
test_setup

declare -A _NATIVE_ARCH_MAP=([X64]=x64 [AARCH64]=aa64)
"$PROJECT_DIR/scripts/axl-build.sh" ARCH="${_NATIVE_ARCH_MAP[$TEST_ARCH]:-x64}" sleep 2>&1 | tail -2
[[ ${PIPESTATUS[0]} -eq 0 ]] || { echo "FAIL: building sleep"; exit 1; }

# Run after the break, from the prompt: nothing interrupts it.
mkdir -p "$TEST_STAGING"
printf '%s\r\n' '@echo -off' 'sleep.efi 0.1' 'echo BRK-OK-AFTER' > "$TEST_STAGING/ok.nsh"

# --keep-up: the prompt stays after the script (no `reset -s`), for the
# lines typed below.
test_use_nsh --keep-up

test_build_image

echo "=== sleep break ($TEST_ARCH) ==="

test_build_qemu_cmd
test_enable_stdin
test_run_background

PASS=0
FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL + 1)); }

# 5 s an iteration: the Ctrl-C lands inside a sleep.efi however late this
# host notices BRK-ITER-2 (its waits poll once a second), not between two
# lines -- where the Shell stops the script itself and nothing of AXL's runs.
if ! test_wait_boot "BRK-ITER-2" 120; then
    test_clean_log
    echo "FAIL: the loop never reached its second iteration within ${TEST_WAITED_S} s"
    tail -30 "$TEST_CLEAN_LOG"
    exit 1
fi
# 2 s into that sleep.efi: the wait above sees BRK-ITER-2 as soon as the echo
# lands, and a Ctrl-C typed then can still reach the Shell between the echo
# and the sleep -- where it stops the script with no "Interrupted" notice.
sleep 2
test_send_stdin '\003'

if test_wait_for "Interrupted (Ctrl-C)" 20; then
    pass "the serial Ctrl-C ended the running sleep.efi"
else
    fail "no interrupt notice within 20 s of the Ctrl-C"
fi
# The echo line is typed AHEAD, while `sleep.efi 3` runs: under a Shell an
# AXL program leaves the console's keys alone (the Shell turns a serial 0x03
# into its break), so the line waits for the prompt, as after the Shell's own
# `stall`. And sleep.efi exits 130 (0x82) only when a break ended it, so
# BRK-RC-0x0 is the proof that the break did not outlive the script: a stale
# one would end that sleep at once.
sleep 2
test_send_stdin 'echo BRK-PROMPT\r'
sleep 2
test_send_stdin 'sleep.efi 3\r'
sleep 1
test_send_stdin 'echo BRK-RC-%lasterror%\r'
test_wait_for "BRK-RC-[0-9]" 20 || true
test_send_stdin 'ok.nsh\r'
test_wait_for "BRK-OK-AFTER" 30 || true

test_clean_log
iters=$(grep -c -x 'BRK-ITER-[0-9]*' "$TEST_CLEAN_LOG" || true)
if [[ $iters -ge 2 && $iters -le 3 ]]; then
    pass "the script's loop stopped at the Ctrl-C ($iters iterations of 12)"
else
    fail "the script's loop did not stop at the Ctrl-C ($iters iterations of 12)"
fi
if grep -qx 'BRK-NOT-REACHED' "$TEST_CLEAN_LOG"; then
    fail "the line after the loop ran: the script went on past the Ctrl-C"
else
    pass "the line after the loop never ran"
fi
n=$(grep -c -x 'BRK-PROMPT' "$TEST_CLEAN_LOG" || true)
[[ $n -eq 1 ]] && pass "a command typed at the prompt after the break runs once" \
               || fail "a command typed at the prompt after the break ran $n times, not once"
n=$(grep -c -x 'BRK-RC-0x0' "$TEST_CLEAN_LOG" || true)
if [[ $n -eq 1 ]]; then
    pass "a line typed ahead during sleep.efi 3 ran once after it, and the sleep ran to its end (0x0, not 130 = 0x82)"
else
    fail "a line typed ahead during sleep.efi 3: got '$(grep -x 'BRK-RC-.*' "$TEST_CLEAN_LOG" | head -1)' ($n), want BRK-RC-0x0 once"
fi
n=$(grep -c -x 'BRK-OK-AFTER' "$TEST_CLEAN_LOG" || true)
[[ $n -eq 1 ]] && pass "a script run afterwards, not interrupted, runs to its end" \
               || fail "a script run afterwards, not interrupted, did not run to its end ($n)"

echo ""
printf "sleep break: %d passed, %d failed (%s)\n" "$PASS" "$FAIL" "$TEST_ARCH"
if [[ $FAIL -gt 0 ]]; then
    echo "--- Serial log ---"; tail -40 "$TEST_CLEAN_LOG"
fi
[[ $FAIL -eq 0 && $PASS -eq 6 ]] && exit 0 || exit 1
