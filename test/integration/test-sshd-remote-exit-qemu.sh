#!/bin/bash
# test-meta: arch=both needs=ssh,ssh-keygen,tmux est=35 local-only=0 builds=sshd guest=none
# guest=none: the boot manager is part of its subject. After the served Shell
#   exits, the firmware's front page is on the console and its Continue boots
#   the next Shell (startup.nsh again), which the test drives; on a lease the
#   console's Shell exits back to the pool's agent -- no front page, no next
#   Shell. Needs a pool feature: a lease whose console Shell exits to the
#   boot manager, as the boot Shell does.
# test-sshd-remote-exit-qemu.sh -- one part of the `sshd` lifecycle suite: a
# session's typed `exit` ends the Shell sshd serves; every session is told
# and closed, the console is released below its last line, and the next
# Shell finds the server left behind and replaces it.
#
# The setup and the helpers are lib/sshd-lifecycle-lib.sh, whose header says
# how the suite is split and why; the rest of it is
# test-sshd-lifecycle-qemu.sh.
#
# One boot:
#   start        `sshd -k \keys\ak` serves, and the driver logs its serving
#                line with the console's size
#   remote-exit  two sessions open, one types `exit`: both receive the
#                goodbye exactly once and close, the driver releases the
#                console; a third, a tmux terminal 20 columns and 10 rows
#                larger than the console (so confined to a scroll region),
#                shows the goodbye as exactly its own line BELOW the
#                console's last line -- not on row 2 over the console's
#                text, where resetting the region homed the cursor; in the
#                next Shell (Continue from the boot manager) typing faults
#                nothing, `sshd status` says the server lost its Shell, and
#                `sshd` replaces it and serves
#
# Usage: ./test/integration/test-sshd-remote-exit-qemu.sh [--arch X64|AARCH64]

source "$(dirname "$0")/lib/sshd-lifecycle-lib.sh"

echo "=== sshd remote exit ($TEST_ARCH) ==="
sshd_boot ""
lifecycle_paths

RAND=$(rand_tag)

# --- start ------------------------------------------------------------------------
send "sshd $SSHD_LOG_HERE $KEYOPT -P $PW $EXEMPT\\r"
check "start: \`sshd -k\` serves" \
    wait_guest "sshd: serving the UEFI Shell on $GUEST_IP port $GUEST_PORT" 1 60
check "start: the driver logs its serving line with the console size" \
    sshd_read_geometry

# --- remote-exit --------------------------------------------------------------------
ssh_open E1
ssh_open E2
# remain-on-exit keeps the pane -- and the screen the goodbye left -- after
# ssh(1) exits.
# Larger than the console both ways (its size, from the serving line, is the
# firmware's choice), so the session is confined to a scroll region.
E3_COLS=$(( ${COLS:-112} + 20 )) E3_ROWS=$(( ${ROWS:-50} + 10 ))
tmux_ssh_open_sized E3 "$E3_COLS" "$E3_ROWS" 'set -g remain-on-exit on'
ssh_wait_repaint E1 40 || true
ssh_wait_repaint E2 40 || true
send "echo %T%-e3$RAND\\r"
tmux_wait_screen E3 "p4f-e3$RAND" 40 || true
sleep 1
ssh_type E1 'exit\r'
check "remote-exit: the driver releases the console when the Shell exits" \
    wait_guest_re "${LOG_PFX}sshd: the UEFI Shell exited; console released\$" 1 30
check "remote-exit: the session that typed exit is told, and closes" ssh_wait_exit E1 20
check "remote-exit: so is the other session" ssh_wait_exit E2 20
n1=$(session_count "$(ssh_out E1)" "$GOODBYE")
n2=$(session_count "$(ssh_out E2)" "$GOODBYE")
check "remote-exit: each session received the goodbye exactly once ($n1, $n2)" \
    test "$n1" = 1 -a "$n2" = 1
tmux_wait_screen E3 "$GOODBYE" 20 || true
E3_SCREEN=$(tmux_screen E3 2>/dev/null || true)
printf '%s\n' "$E3_SCREEN" > "$TEST_TMPDIR/E3.screen"
# Rows are 1-based. The console's last line is the Shell's prompt the
# `exit` was typed at (`FS0:\>`, then as much of the echoed `exit` as
# reached the session -- none of it, `exi`, all of it: the Shell may be gone,
# and the console muted, part-way through its echo); the goodbye goes on a
# line of its own below it.
n=$(grep -cF -- '[sshd]' <<< "$E3_SCREEN" || true)
row_bye=$(awk -v w="$GOODBYE" '$0 == w { print NR; exit }' <<< "$E3_SCREEN")
row_prompt=$(awk '/^FS[0-9]+:.*>( ?(e|ex|exi|exit))?$/ { r = NR } END { if (r) print r }' <<< "$E3_SCREEN")
check "remote-exit: the ${E3_COLS}x${E3_ROWS} terminal shows one goodbye, exactly its own line ($n, row ${row_bye:-none})" \
    test "$n" = 1 -a -n "$row_bye"
check "remote-exit: and BELOW the console's last line (goodbye row ${row_bye:-none}, prompt row ${row_prompt:-none})" \
    test -n "$row_bye" -a -n "$row_prompt" -a "${row_bye:-0}" -gt "${row_prompt:-99}"
if [[ $FAIL -gt 0 ]]; then
    echo "--- E3 (${E3_COLS}x${E3_ROWS}) screen ---"; head -40 "$TEST_TMPDIR/E3.screen" | cat -A
fi
tmux_close E3
# The boot manager's front page, highlight on its first entry: four Downs
# reach Continue, which boots the Shell again.
wait_guest_re 'Boot Maintenance Manager' 1 30 || true
sleep 3
for _i in 1 2 3 4; do send '\e[B'; sleep 0.5; done
send '\r'
check "remote-exit: a fresh Shell is back at its prompt" \
    wait_guest "SSHD-BOOTED" 2 90
sleep 1
send 'set -v T p4f\r'
send 'sshd status\r'
check "remote-exit: \`sshd status\` says the server lost its Shell" \
    wait_guest "sshd: stopped (the Shell it served exited)" 1 20
# A keyboard the take-over evicted, still holding the exited Shell's notifies,
# calls freed code on a key that matches one. Which key matches is the
# firmware's: before edk2-stable202608 TerminalDxe's IsKeyRegistered compared
# only scan code and character, so a plain 's' (in `sshd status`) matched the
# Shell's Ctrl-S notify and a plain 'c' its Ctrl-C break; since 184fb6b1 the
# shift state must match too, and a serial line carries none, so only a
# control character can (0x03 and 0x13, which axl-firmware's patch 0004
# matches to the Shell's Ctrl-only registrations). Type all four. The guard
# (forget_split_notifies) is what makes this pass: with it removed, typing
# still faults on edk2-stable202611-r2 and r3 (measured, both arches),
# so the firmware's narrower matching is no protection.
send 'echo %T%-c-typed\r'
wait_guest "p4f-c-typed" 1 20 || true
send '\003'
# From edk2-stable202611-r3 a serial Ctrl-S PAUSES the Shell's output. The
# notify only sets the Shell's halt flag; its NEXT output (the echo of the
# next key typed) waits for a key, which resumes it and is consumed -- r3
# typed `eho` here, then, with one space between, ` cho`. So two spaces: the
# first is echoed and halts, the second resumes. Were something else to print
# first, the first space resumes and the second is a leading space on the
# command line, harmless.
send '\023'
sleep 1
send ' '
sleep 1
send ' '
sleep 1
send 'echo %T%-ctl-typed\r'
check "remote-exit: the new Shell runs a command typed after Ctrl-C, and Ctrl-S and the key that resumes it" \
    wait_guest "p4f-ctl-typed" 1 20
# ... and Ctrl-S did pause it: the echoed line has ONE leading space, the
# second space having gone to the pause. Firmware whose Ctrl-S cannot pause a
# serial Shell (r2 and before) echoes two.
check "remote-exit: Ctrl-S paused the Shell, and the key that resumed it was consumed" \
    test "$(guest_lines 'FS0:\>  echo %T%-ctl-typed')" = 1
n=$(cpu_exceptions)
check "remote-exit: typing at the new Shell faults nothing ($n CPU exceptions)" \
    test "$n" = 0
serving0=$(guest_lines "sshd: serving the UEFI Shell on $GUEST_IP port $GUEST_PORT")
send "sshd $SSHD_LOG_HERE $KEYOPT -P $PW $EXEMPT\\r"
check "remote-exit: \`sshd\` replaces the server left behind and serves the new Shell" \
    wait_guest "sshd: serving the UEFI Shell on $GUEST_IP port $GUEST_PORT" $((serving0 + 1)) 60
ssh_open N
ssh_wait_repaint N 40 || true
ssh_type N "echo %T%-new$RAND\\r"
check "remote-exit: a session on the new Shell runs a command" \
    wait_session "$(ssh_out N)" "p4f-new$RAND" 1 30
ssh_close N
stopped0=$(guest_lines "sshd: stopped")
send 'sshd stop\r'
wait_guest "sshd: stopped" $((stopped0 + 1)) 30 || true

lifecycle_finish sshd-remote-exit 17
