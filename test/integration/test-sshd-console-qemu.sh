#!/bin/bash
# test-meta: arch=both needs=ssh,ssh-keygen,tmux est=25 local-only=0 builds=sshd guest=standard
# test-sshd-console-qemu.sh -- one part of the sshd serial-console suite:
# while `sshd` serves, the machine's serial console -- its only serial port
# -- behaves exactly as it did before: sshd writes nothing to it.
#
# The operator's screen is the oracle: the serial stream is fed to a real
# terminal (tmux, at the console's size) and its rows are matched exactly.
#
# The setup and the helpers are lib/sshd-console-lib.sh, whose header says
# why it matters and how the suite is split; the second-port boot is
# test-sshd-console-com2-qemu.sh. The expected screen names the directory
# the Shell runs in (TEST_GUEST_CWD: `FS0:\` booted, the lease's share
# directory pooled).
#
# One boot (or lease), one serial port, the console's:
#   default  `sshd -v` says the log is not written while serving, because
#            every port carries the console; with a session open and typing
#            (a packet each way per key), no log line reaches the serial
#            console, and a command typed on it reads on the operator's
#            screen exactly: the prompt and the command on one row, its
#            output on the next. The log is kept in memory: `sshd log`
#            prints the session's login line, as it would have gone to the
#            log. After `sshd stop` the console is still the Shell's, and
#            `sshd log` says sshd is not running.
#   none     `AxlLogPort none` in sshd.conf: `sshd -v` says so.
#   missing  `--log-port 7` names a port the machine does not have: sshd
#            refuses to start, saying so.
#   opt-in   `--log-port 0` puts the log on the console's own port when
#            asked: the session's login line reaches the serial console.
#
# Usage: ./test/integration/test-sshd-console-qemu.sh [--arch X64|AARCH64]

SSHD_CONSOLE_TOOLS=tmux
source "$(dirname "$0")/lib/sshd-console-lib.sh"

echo "=== sshd and the serial console: one port ($TEST_ARCH) ==="

# --- one: the only serial port is the console's -------------------------------
sshd_boot ""

send "sshd -v -P $PW\\r"
check "one/default: \`sshd -v\` serves" \
    wait_guest_re '^sshd: serving the UEFI Shell on 10\.0\.2\.15 port 22$' 1 60
check "one/default: it says the log is not written, and why, once" \
    test "$(sshd_debug_msgs | grep -cxF -- "$NOLOG" || true)" = 1
console_size || true
echo "  console: ${COLS:-?}x${ROWS:-?}"

R=$(rand_tag)
send "echo %T%-a-$R\\r"
wait_guest "p4f-a-$R" 1 20 || true
# A session that types: every key is a packet each way, the per-packet
# DEBUG lines that once flooded the console.
ssh_open s1
ssh_wait_repaint s1 30 || true
ssh_type s1 "echo %T%-s-$R\\r"
check "one/default: the session runs a command" \
    wait_session "$(ssh_out s1)" "p4f-s-$R" 1 30
send "echo %T%-b-$R\\r"
check "one/default: a command typed on the console runs" \
    wait_guest "p4f-b-$R" 1 20
test_clean_log
test_slice_log "p4f-a-$R" "p4f-b-$R" "$TEST_TMPDIR/ab.txt" || true
check "one/default: no log line reached the serial console while serving" \
    test "$(count_re "$TEST_TMPDIR/ab.txt" "$ANY_LOG_RE")" = 0
SCREEN=$(render_until "p4f-b-$R")
CMD_ROW=$(grep -m1 -nxF -- "${TEST_GUEST_CWD}> echo %T%-b-$R" <<< "$SCREEN" | cut -d: -f1 || true)
OUT_ROW=$(grep -m1 -nxF -- "p4f-b-$R" <<< "$SCREEN" | cut -d: -f1 || true)
if [[ -n "$CMD_ROW" && -n "$OUT_ROW" && $OUT_ROW -eq $((CMD_ROW + 1)) ]]; then
    pass "one/default: the operator's screen shows the prompt and command on one row, the output on the next"
else
    fail "one/default: the operator's screen shows the prompt and command on one row, the output on the next"
    printf '%s\n' "$SCREEN" | sed 's/^/    | /'
fi
# `sshd status` first, while the log is short: this server logs at DEBUG,
# a line per packet, so its newest 10 lines are traffic and -n 1000 asks for
# all it kept. The console may position status's two-space indent rather
# than print it, so both patterns allow it; `sshd log`'s copy is then the
# SECOND occurrence.
send 'sshd status -n 1000\r'
check "one/default: \`sshd status\` shows the login line under the state" \
    wait_guest_re '^ *[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]{15} \[INFO \] ssh: Accepted publickey for anyone from 10\.0\.2\.2 port [0-9]+$' 1 20
send 'sshd log\r'
check "one/default: \`sshd log\` prints the session's login line from memory" \
    wait_guest_re '^ *[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]{15} \[INFO \] ssh: Accepted publickey for anyone from 10\.0\.2\.2 port [0-9]+$' 2 20
send 'sshd stop\r'
wait_guest "sshd: stopped" 1 30 || true
ssh_wait_exit s1 20 || true
send "echo %T%-c-$R\\r"
check "one/default: after \`sshd stop\` the console runs commands" \
    wait_guest "p4f-c-$R" 1 20
nr=$(guest_lines "sshd: not running")
send 'sshd log\r'
check "one/default: \`sshd log\` with no server says so" \
    wait_guest "sshd: not running" $((nr + 1)) 20

# none: the file turns the log off; -v says so.
send 'sshd -T -f none.conf\r'
check "one/none: \`sshd -T\` shows axllogport none" \
    wait_guest "axllogport none" 1 20
send "echo %T%-n-$R\\r"
wait_guest "p4f-n-$R" 1 20 || true
send "sshd -v -f none.conf -P $PW\\r"
wait_guest_re '^sshd: serving the UEFI Shell on 10\.0\.2\.15 port 22$' 2 60 || true
test_clean_log
test_slice_log "p4f-n-$R" "" "$TEST_TMPDIR/n.txt" || true
check "one/none: \`sshd -v\` says the file turned the log off" \
    test "$({ grep -aoE -- "${DBG_MSG_RE}.*\$" "$TEST_TMPDIR/n.txt" || true; } \
            | sed -E "s/^${DBG_MSG_RE}//" | grep -cxF -- "$NOLOG_NONE" || true)" = 1
send 'sshd stop\r'
wait_guest "sshd: stopped" 2 30 || true

# missing: a port the machine does not have is refused, by number.
send "sshd --log-port 7 -P $PW\\r"
check "one/missing: \`--log-port 7\` is refused, naming the port" \
    wait_guest_re "\\[ERROR\\] +sshd: AxlLogPort/--log-port 7: no such serial port \\(1 here\\)\$" 1 60
check "one/missing: the launcher says the server did not start" \
    wait_guest "$NOSTART" 1 10

# opt-in: the console's own port, asked for by number.
send "sshd --log-port 0 -P $PW\\r"
wait_guest_re '^sshd: serving the UEFI Shell on 10\.0\.2\.15 port 22$' 3 60 || true
n0=$(guest_re "$ACCEPTED_RE")
ssh_open s2
ssh_wait_repaint s2 30 || true
check "one/opt-in: \`--log-port 0\` puts the login line on the console's port" \
    wait_guest_re "$ACCEPTED_RE" $((n0 + 1)) 30
send 'sshd stop\r'
wait_guest "sshd: stopped" 3 30 || true
ssh_wait_exit s2 20 || true
end_boot one

sshd_console_finish sshd-console 17
