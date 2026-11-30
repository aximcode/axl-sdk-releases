#!/bin/bash
# test-meta: arch=both needs=ssh,ssh-keygen,tmux est=70 local-only=0 builds=sshd,console-device-hold guest=standard
# test-sshd-lifecycle-qemu.sh -- the `sshd` tool's life around its sessions:
# the launcher's refusals and options, read-only sessions, a client that
# stops reading, `sshd stop` with sessions open, and a second console
# take-over. What a session sees while it runs is test-sshd-qemu.sh; a typed
# `exit` (the boot manager's part) is test-sshd-remote-exit-qemu.sh.
#
# The setup and the helpers are lib/sshd-lifecycle-lib.sh, whose header says
# how the suite is split, and where the keys and the paths are.
#
# Scenarios, in run order:
#   refusals        the launcher refuses, with its own line and deploying
#                   nothing: no way to log in (no -k, no default file, no
#                   -P); a -k file it cannot read; more than 8 -x ranges
#   explicit-k      `sshd -k \keys\ak` serves, says it found no sshd.conf
#                   (naming the path beside sshd.efi), and the key logs in
#   already-running a second `sshd` says the running server was not
#                   reconfigured
#   exempt-second   `-x A -x B` crosses to the driver as one list and BOTH
#                   ranges apply: four failed logins at once from the host
#                   (B) would activate a penalty that refuses the fifth
#                   connection, and with B exempt the fifth logs in
#   readonly        `sshd -R`: the launcher says (read-only); what a session
#                   types never reaches the console -- not even the Shell's
#                   echo -- while the console's output still reaches it
#   stalled-client  ssh-peer.py opens a shell with a 2 KB window and stops
#                   reading, then `type` of a file whose VT stream is far past
#                   a channel's 16 KB runs: a real ssh(1) session receives
#                   the trailing sentinel line, the serial console shows it,
#                   and sshd logs (DEBUG) that a session fell behind. When the
#                   stalled client reads again it gets what was queued -- at
#                   most the window plus the channel's 16 KB -- and then a
#                   repaint (`ESC[2J`) holding the sentinel; nothing it missed
#                   is replayed
#   stop-sessions   two sessions open, `sshd stop`: both ssh(1) exit, the
#                   serial console still runs commands, the driver's unload
#                   prints one clean leak verdict, and `sshd` starts again
#   conflict        a console-device fixture driver holds the take-over:
#                   `sshd` refuses with its message and status 1, and
#                   deploys nothing
#   nested-shell    `sshd` started from a Shell run inside the Shell (in the
#                   directory the outer one runs in), then
#                   `sshd stop`: it stops cleanly and the outer Shell runs
#                   commands. Each Shell registers 8 key notifies through
#                   ConSplitter, which re-registers its whole list on the
#                   take-over device when it adds it -- 17 with two Shells.
#                   A device that refused one failed ConSplitter's ConInEx
#                   add, its ConIn binding could then never be stopped, and
#                   `sshd stop` reported it could not stop the server
#
# Usage: ./test/integration/test-sshd-lifecycle-qemu.sh [--arch X64|AARCH64]

source "$(dirname "$0")/lib/sshd-lifecycle-lib.sh"

# The channel limit sshd sets, and the stalled peer's window.
CHAN_LIMIT=16384
STALL_WINDOW=2048
# Lines of the file `type` prints while the peer is stalled: 800 x 46 bytes,
# about 36 KB of TEXT, twice the window plus the channel's limit. The
# text alone must be: the encoder sends an SGR only when the pen changes, so
# the stream is little more than the text (120 lines once sufficed only
# because every character carried two SGRs, ~21x the bytes).
BIG_N=800

for i in $(seq -w 1 "$BIG_N"); do
    printf 'big-%s-abcdefghijklmnopqrstuvwxyz0123456789\r\n' "$i"
done > "$TEST_STAGING/big.txt"
BIG_LAST="big-$(seq -w 1 "$BIG_N" | tail -1)-abcdefghijklmnopqrstuvwxyz0123456789"

TEST_BUILD_DIR="$(test_build_dir)"
declare -A _HOLD_ARCH=([X64]=x64 [AARCH64]=aa64)
"$PROJECT_DIR/scripts/axl-build.sh" ARCH="${_HOLD_ARCH[$TEST_ARCH]}" console-device-hold \
    2>&1 | tail -1
test_add_efi "$TEST_BUILD_DIR/drivers/console-device-hold.efi" console-device-hold.efi
# nested-shell runs a second Shell from the first: a standalone Shell.efi at
# the root (the boot one may be the launcher's).
SHELL_SRC=$(find_shell_efi "$TEST_ARCH" 2>/dev/null || true)
if [[ -z "$SHELL_SRC" || ! -f "$SHELL_SRC" ]]; then
    missing_tool "a standalone Shell.efi for $TEST_ARCH (find_shell_efi)"
fi
test_add_efi "$SHELL_SRC" nested-shell.efi

echo "=== sshd lifecycle ($TEST_ARCH) ==="
sshd_boot ""
lifecycle_paths

RAND=$(rand_tag)

# --- refusals -----------------------------------------------------------------
send 'sshd\r'
check "refusals: no -k, no default file and no -P is refused" \
    wait_guest "sshd: no way to log in - give -k with an authorized_keys file, put one at ${TEST_GUEST_CWD}authorized_keys, or give -P" 1 20
send "sshd -k ${GDIR}nokeys\\r"
check "refusals: a -k file that is not there is refused" \
    wait_guest "sshd: cannot read ${TEST_GUEST_CWD}nokeys" 1 20
send 'sshd -P x -x 1.0.0.1/32 -x 1.0.0.2/32 -x 1.0.0.3/32 -x 1.0.0.4/32 -x 1.0.0.5/32 -x 1.0.0.6/32 -x 1.0.0.7/32 -x 1.0.0.8/32 -x 1.0.0.9/32\r'
check "refusals: a ninth -x range is refused" \
    wait_guest 'sshd: at most 8 -x ranges' 1 20
send 'sshd status\r'
check "refusals: none of them deployed anything" \
    wait_guest "sshd: stopped" 1 20

# --- explicit-k -----------------------------------------------------------------
send "sshd $SSHD_LOG_HERE $KEYOPT -P $PW $EXEMPT\\r"
check "explicit-k: \`sshd -k\` serves" \
    wait_guest "sshd: serving the UEFI Shell on $GUEST_IP port $GUEST_PORT" 1 60
check "explicit-k: with no sshd.conf, the start names the file it looked for" \
    test "$(guest_lines "sshd: no ${TEST_GUEST_CWD}sshd.conf; using defaults")" = 1
# The console's size (R below is sized from it): a missing serving line is
# a failure here, not a default that might be smaller than the console.
check "explicit-k: the driver's serving line gives the console size" sshd_read_geometry
ssh_open K
ssh_wait_repaint K 40 || true
ssh_type K "echo %T%-k$RAND\\r"
check "explicit-k: the key in the -k file logs in, and the session runs a command" \
    wait_session "$(ssh_out K)" "p4f-k$RAND" 1 30
ssh_close K

# --- already-running ----------------------------------------------------------
send "sshd -P other\\r"
check "already-running: a second \`sshd\` leaves the running server as it is" \
    wait_guest "sshd: already running - the running server was not reconfigured; run 'sshd stop' then 'sshd' again to change its options" 1 20

# --- exempt-second --------------------------------------------------------------
# Four failed logins together accrue 4 x 5 s, past the 15 s at which a
# penalty activates (sshd's defaults): unless the host's range is exempt, the
# fifth connection is refused at accept.
for i in 1 2 3 4; do
    peer_start "bad$i" "wrong-$i" ""
done
for i in 1 2 3 4; do
    wait "${PEER_PID[bad$i]}" 2>/dev/null || true
    PEER_PID[bad$i]=""
done
nbad=0
for i in 1 2 3 4; do peer_has "bad$i" "peer: auth failed" && nbad=$((nbad + 1)); done
check "exempt-second: four wrong passwords are each refused ($nbad)" test "$nbad" = 4
peer_start good "$PW" "hold:1"
wait "${PEER_PID[good]}" 2>/dev/null || true
PEER_PID[good]=""
check "exempt-second: the fifth connection logs in -- the second -x range is exempt" \
    peer_has good "peer: authenticated"

# --- readonly -------------------------------------------------------------------
send 'sshd stop\r'
wait_guest "sshd: stopped" 2 30 || true
send "sshd -R $SSHD_LOG_HERE $KEYOPT $EXEMPT\\r"
check "readonly: the launcher says the server is read-only" \
    wait_guest "sshd: serving the UEFI Shell on $GUEST_IP port $GUEST_PORT (read-only)" 1 60
ssh_open R
ssh_wait_repaint R 40 || true
sleep 1
ssh_type R "echo %T%-ro$RAND\\r"
send "echo %T%-rw$RAND\\r"
check "readonly: the console's output still reaches the session" \
    wait_session "$(ssh_out R)" "p4f-rw$RAND" 1 30
sleep 2
test_clean_log
n=$(grep -acF -- "ro$RAND" "$TEST_CLEAN_LOG" || true)
check "readonly: what the session typed never reached the console (${n:-0} serial lines)" \
    test "${n:-0}" = 0
ssh_close R
send 'sshd stop\r'
wait_guest "sshd: stopped" 3 30 || true

# --- stalled-client ---------------------------------------------------------------
# DEBUG for the sshd domain, read by the new driver image at its first log line.
send 'set AXL_LOG_LEVEL sshd:debug\r'
send "sshd $SSHD_LOG_HERE $KEYOPT -P $PW $EXEMPT\\r"
wait_guest "sshd: serving the UEFI Shell on $GUEST_IP port $GUEST_PORT" 2 60 || true
peer_start S "$PW" "send:90:$(peer_open $STALL_WINDOW),expect:91,send:98:$(peer_req shell 1),expect:99,await:$TEST_TMPDIR/s.go,send:93:$(peer_adjust 4000000),expectdata:100000000"
wait_peer_line S "peer: got 99" 60 || true
ssh_open W
ssh_wait_repaint W 40 || true
sleep 1
behind0=$(guest_re "${DBG_PFX}a session fell behind \\(its client is not reading\\); it will be repainted \\([0-9]+ more since the last report\\)\$")
send 'type big.txt\r'
send "echo %T%-sent$RAND\\r"
check "stalled-client: a live session receives the sentinel after the burst" \
    wait_session "$(ssh_out W)" "p4f-sent$RAND" 1 60
check "stalled-client: the serial console shows it" \
    wait_guest "p4f-sent$RAND" 1 20
n=$(guest_re "${DBG_PFX}a session fell behind \\(its client is not reading\\); it will be repainted \\([0-9]+ more since the last report\\)\$")
check "stalled-client: sshd logs that a session fell behind ($behind0 -> $n)" \
    test "$n" -gt "$behind0"
check "stalled-client: the stalled client is still connected" \
    kill -0 "${PEER_PID[S]}"
# Output has stopped: the stalled client now reads.
sleep 1
touch "$TEST_TMPDIR/s.go"
for _i in $(seq 1 150); do
    peer_save S "$TEST_TMPDIR/S.out"
    (( $(session_count "$TEST_TMPDIR/S.out" "p4f-sent$RAND") >= 1 )) && break
    sleep 0.2
done
sleep 2
peer_stop S
stream=$(peer_stream S)
before=${stream%\\x1b\[2J*}
qlen=$(esc_len "$before")
peer_save S "$TEST_TMPDIR/S.out"
tail -c +$((qlen + 1)) "$TEST_TMPDIR/S.out" > "$TEST_TMPDIR/S.after"
clears=$(grep -aoF $'\e[2J' "$TEST_TMPDIR/S.out" | wc -l)
echo "  stalled-client: $clears clears; $qlen bytes before the last one"
check "stalled-client: the stalled session is repainted (a second clear: $clears)" \
    test "$clears" -ge 2
check "stalled-client: only the window plus the channel's limit came before the repaint ($qlen <= $((STALL_WINDOW + CHAN_LIMIT)))" \
    test "$qlen" -le $((STALL_WINDOW + CHAN_LIMIT))
n=$(session_count "$TEST_TMPDIR/S.out" "p4f-sent$RAND")
m=$(session_count "$TEST_TMPDIR/S.after" "p4f-sent$RAND")
check "stalled-client: the sentinel reaches it once, in the repaint ($n, $m after the last clear)" \
    test "$n" = 1 -a "$m" = 1
head -c "$qlen" "$TEST_TMPDIR/S.out" > "$TEST_TMPDIR/S.before"
n=$(session_count "$TEST_TMPDIR/S.before" "$BIG_LAST")
m=$(session_count "$TEST_TMPDIR/S.after" "$BIG_LAST")
check "stalled-client: the burst's last line is not replayed, only repainted ($n before the last clear, $m after)" \
    test "$n" = 0 -a "$m" = 1
ssh_close W

# --- stop-sessions ------------------------------------------------------------------
# R is LARGER than the console both ways (its size, from the serving line
# read above, is the firmware's choice): sshd confines it to the console's
# rows with a scroll region, which `sshd stop` must reset.
ssh_open P
ssh_open Q
ssh_open_sized R $(( ${COLS:-0} + 20 )) $(( ${ROWS:-0} + 10 ))
ssh_wait_repaint P 40 || true
ssh_wait_repaint Q 40 || true
ssh_wait_repaint R 40 || true
sleep 1
send 'echo %T%-stop-begin\r'
wait_guest "p4f-stop-begin" 1 20 || true
stopped0=$(guest_lines "sshd: stopped")
send 'sshd stop\r'
check "stop-sessions: \`sshd stop\` with two sessions open prints 'sshd: stopped'" \
    wait_guest "sshd: stopped" $((stopped0 + 1)) 30
check "stop-sessions: session P's ssh(1) exits" ssh_wait_exit P 20
check "stop-sessions: session Q's ssh(1) exits" ssh_wait_exit Q 20
check "stop-sessions: session R's ssh(1) exits" ssh_wait_exit R 20
n=$(session_raw_count R '\x1b\[1;\d+r')
check "stop-sessions: the larger session R was confined to a scroll region ($n)" test "$n" -ge 1
n=$(session_raw_count R '\x1b7\x1b\[r\x1b8\r\n\[sshd\] stopped\x1b\[K\r\n')
check "stop-sessions: R's region is reset, cursor kept, before the last word, once ($n)" test "$n" = 1
n1=$(session_raw_count P '(?<!\x1b8)\r\n\[sshd\] stopped\x1b\[K\r\n')
n2=$(session_raw_count P '\x1b\[r')
check "stop-sessions: P (no region) is told, with no region reset ($n1, $n2)" \
    test "$n1" = 1 -a "$n2" = 0
send "echo %T%-local$RAND\\r"
check "stop-sessions: the local console still runs commands" \
    wait_guest "p4f-local$RAND" 1 20
test_clean_log
window=$(awk '$0 == "p4f-stop-begin" { on = 1; next }
              on && $0 == "sshd: stopped" { exit }
              on { print }' "$TEST_CLEAN_LOG")
n_ok=$(grep -cE "${LOG_PFX}mem: no leaks detected\$" <<< "$window" || true)
n_leak=$(grep -cF "$TEST_LEAK_MARKER" <<< "$window" || true)
check "stop-sessions: the driver's own unload prints one clean leak verdict (clean=$n_ok leak=$n_leak)" \
    test "$n_ok" = 1 -a "$n_leak" = 0
send 'set -d AXL_LOG_LEVEL\r'
serving0=$(guest_lines "sshd: serving the UEFI Shell on $GUEST_IP port $GUEST_PORT")
send "sshd $SSHD_LOG_HERE $KEYOPT -P $PW $EXEMPT\\r"
check "stop-sessions: \`sshd\` starts again cleanly" \
    wait_guest "sshd: serving the UEFI Shell on $GUEST_IP port $GUEST_PORT" $((serving0 + 1)) 60

stopped0=$(guest_lines "sshd: stopped")
send 'sshd stop\r'
wait_guest "sshd: stopped" $((stopped0 + 1)) 30 || true

# --- conflict -----------------------------------------------------------------------
send 'load console-device-hold.efi\r'
check "conflict: the fixture driver holds the console take-over" \
    wait_guest "HOLD-READY" 1 30
send "sshd -P $PW\\r"
check "conflict: \`sshd\` refuses with its message" \
    wait_guest "sshd: another console take-over is active (fbcon or a BMC application)" 1 30
send 'echo %T%-rc%lasterror%\r'
check "conflict: and exits with status 1" wait_guest "p4f-rc0x1" 1 20
stopped0=$(guest_lines "sshd: stopped")
send 'sshd status\r'
check "conflict: nothing was deployed" wait_guest "sshd: stopped" $((stopped0 + 1)) 20
send 'echo cdh-release\r'
wait_guest "HOLD-RELEASED" 1 20 || true

# --- nested-shell -------------------------------------------------------------------
# -nostartup: the boot's startup.nsh is not this Shell's to run again. The
# variable T is volatile and the nested Shell reads the same store.
# The outer Shell runs nothing while the nested one is up, so the marker can
# only come from the nested Shell: type it until that Shell answers.
send 'nested-shell.efi -nostartup -noversion\r'
for _i in $(seq 1 30); do
    send "echo %T%-nested$RAND\r"
    wait_guest "p4f-nested$RAND" 1 1 && break
done
check "nested-shell: a Shell runs inside the Shell" \
    test "$(guest_lines "p4f-nested$RAND")" -ge 1
# Into the directory the outer Shell runs in: fs0:\ booted (as typed
# before), the lease's share directory pooled.
if _test_pooled; then
    send "${TEST_GUEST_CWD%%\\*}\\r"
    send "cd ${GDIR}\\r"
else
    send 'fs0:\r'
fi
serving0=$(guest_lines "sshd: serving the UEFI Shell on $GUEST_IP port $GUEST_PORT")
send "sshd $SSHD_LOG_HERE $KEYOPT -P $PW $EXEMPT\\r"
check "nested-shell: \`sshd\` serves the nested Shell" \
    wait_guest "sshd: serving the UEFI Shell on $GUEST_IP port $GUEST_PORT" $((serving0 + 1)) 60
ssh_open X
ssh_wait_repaint X 40 || true
ssh_type X "echo %T%-nx$RAND\\r"
check "nested-shell: a session runs a command in the nested Shell" \
    wait_session "$(ssh_out X)" "p4f-nx$RAND" 1 30
ssh_close X
stopped0=$(guest_lines "sshd: stopped")
refused0=$(guest_lines "sshd: could not stop the server")
send 'sshd stop\r'
check "nested-shell: \`sshd stop\` stops the server" \
    wait_guest "sshd: stopped" $((stopped0 + 1)) 30
n=$(( $(guest_lines "sshd: could not stop the server") - refused0 ))
check "nested-shell: and does not report that it could not ($n)" test "$n" = 0
# `exit 7`: only the OUTER Shell sees 7 as %lasterror% -- the status of the
# Shell.efi it ran -- so the marker proves the nested Shell is gone (both
# Shells expand %T% alike).
send 'exit 7\r'
sleep 2
send "echo %T%-outer%lasterror%\\r"
check "nested-shell: the outer Shell runs commands after the nested one exits" \
    wait_guest "p4f-outer0x7" 1 30

lifecycle_finish sshd-lifecycle 44
