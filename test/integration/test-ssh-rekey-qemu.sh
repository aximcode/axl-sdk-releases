#!/bin/bash
# test-meta: arch=both needs=ssh est=55 local-only=0 builds=ssh-server-selftest guest=standard
# test-ssh-rekey-qemu.sh -- AxlSsh key re-exchange in an authenticated
# session, driven by a real ssh(1): the client starting it
# (`-o RekeyLimit=32K`), the server starting it (rekeylimit=65536, the
# fixture's axl_ssh_server_set_rekey_limit), output, input and an
# interactive shell flowing across every exchange byte-exact, and a KEXINIT
# before authentication still ending the connection.
#
# The guest runs ssh-server-selftest.efi with `channels=1` (the fixture
# shell) and `sshloglevel=debug`, because every rekey line the server writes
# is DEBUG -- sshd logs rekeying at debug level only. The setup, helpers and
# teardown checks are lib/ssh-hostile-lib.sh's: the boot, the summed
# deadline, the heartbeat, one principal release per successful login, the
# heap-corruption verdict, the re-entry tripwire and the leak verdict.
#
# ONE SERVER, rekeylimit=65536 for the whole boot. The client scenarios set
# RekeyLimit=32K, half of it, so the CLIENT's count crosses first and starts
# each of their exchanges ("rekey: started by the peer"); the server
# scenarios set none, so ssh(1)'s own limit (1 GiB) is never reached and
# every exchange there is the server's ("rekey: started by us").
#
# Scenarios, in run order:
#   client-rekey-interactive
#                    `ssh -tt -o RekeyLimit=32K` into the line shell, 256 KB
#                    of `echo N` lines in 32 KB chunks, every echo read back
#                    byte-exact, `exit 7`
#   alloc-across-rekey
#                    the same shell: the allocator's live blocks and bytes
#                    (the shell's `mem`) at a quiet point -- no exchange
#                    open -- after the first rekeys and again after several
#                    more, across a window that did not grow the held
#                    storage -- equal, so an exchange allocates nothing it
#                    keeps (one payload buffer for the connection's life)
#   client-rekey-bulk
#                    `ssh -o RekeyLimit=32K host 'stream 1048576'`: 1 MiB of
#                    a non-periodic pattern, SHA-256 exact, rc 0
#   server-rekey     `ssh host 'stream 3145728'`: exchanges the SERVER
#                    started, each on time by its path's rule, the first
#                    holding its packet, output exact, rc 0; at least four
#                    when ssh(1) turned each around in time (else UNJUDGED,
#                    exit 77)
#   server-rekey-stdin
#                    `ssh host cat` with 192 KB in: echoed exact, every
#                    exchange on time by its path's rule and completed
#   auth-rekey-refused
#                    ssh-peer.py sends KEXINIT after key exchange and before
#                    USERAUTH_REQUEST: the server ends the connection
#                    (deviation 1, spec section 12a.7)
#
# Every ssh(1) string pinned below was MEASURED from a real transcript
# (OpenSSH 9.9p1), not assumed. Transcripts: SSH_HOSTILE_KEEP=<dir>.
#
# Environment: SSH_HOSTILE_ONLY=<scenario> runs one; SSH_HOSTILE_ABUSE=0 runs
# the boot-and-deadline control.
#
# Usage: ./test/integration/test-ssh-rekey-qemu.sh [--arch X64|AARCH64]

HOSTILE_SUMMARY="ssh rekey"
HOSTILE_SCENARIOS="client-rekey-interactive alloc-across-rekey client-rekey-bulk server-rekey server-rekey-stdin auth-rekey-refused"

# Seconds each scenario may take, summed into the fixture's deadline
# (lib/ssh-hostile-lib.sh). Measured 2026-10-09, standalone: interactive 5,
# alloc 3, bulk 2, server-rekey 1, stdin 1, auth 0 on aa64 (TCG), and the
# same to within a second on x64 -- the scenarios are bound by ssh(1) and
# the fixed waits, not by the guest. Each budget is about three times that,
# for a loaded pool.
#
# Two are sized from their WORST PASSING path instead (2026-11-14), on aa64
# (TCG), the slower arch. alloc-across-rekey floods 2 MiB per window, may
# run up to ALLOC_WINDOWS extra windows, and retakes a reading that met an
# open exchange (quiet_mem, one retake at most): 7-22 s quiet and under CPU
# load on its common path (one window, no retake), each further window
# ~6 s and each retake ~2 s, so ~35 s at worst -- 55. Its FAILING paths can
# wait longer (a MEM line or a completion that never comes: 20 s each), and
# the deadline catching one of those is a FAIL that was coming anyway.
# server-rekey streams 3 MiB: 3-7 s on aa64 quiet, 16 s with six busy
# loops on its three CPUs, 1-6 s on x64 -- 30.
#
# The sum is 118, so the fixture deadline (plus HOSTILE_BASE_SEC) is 148 s:
# an overrun -- the deadline, not the host, ending the run -- then takes
# about 157 s of wall time on x64 (147 s measured at a 138 s deadline, the
# finish signal withheld), inside CI's TEST_MAX_DURATION of 190 s. The SSH_HOSTILE_ABUSE=0 control
# selects no scenario, so its deadline stays HOSTILE_BASE_SEC.
declare -A HOSTILE_BUDGET=(
    [client-rekey-interactive]=15 [alloc-across-rekey]=55
    [client-rekey-bulk]=8 [server-rekey]=30 [server-rekey-stdin]=6
    [auth-rekey-refused]=4
)

if ! command -v ssh >/dev/null 2>&1; then
    echo "SKIP: no ssh(1) on the host -- every scenario here is a real session"
    exit 77
fi

source "$(dirname "$0")/lib/ssh-hostile-lib.sh"

GRACE_SEC=60
REKEY_LIMIT=65536
HOSTILE_EXTRA_ARGS="channels=1 sshloglevel=debug rekeylimit=$REKEY_LIMIT"

hostile_boot "AxlSsh rekey"

PEER="$(dirname "$0")/ssh-peer.py"

# --- helpers ------------------------------------------------------------------

# A publickey login with the staged key, the developer's own keys and agent
# kept out (good_login_works' reasoning).
SSH_PK=(-p "$HOST_PORT" -o StrictHostKeyChecking=no
        -o UserKnownHostsFile=/dev/null -o BatchMode=yes
        -o ConnectTimeout=20 -o IdentitiesOnly=yes -o IdentityAgent=none
        -o PreferredAuthentications=publickey -i "$TEST_TMPDIR/good")

# sess NAME [ssh args...] -- one ssh(1) run as root. Stdout to NAME.out,
# stderr to NAME.err, ssh's own -v log to ssh-NAME.log (where hostile_finish
# counts logins). Stdin is SESS_IN (default /dev/null), the remote command
# SESS_CMD when set. Sets SESS_RC.
sess() {
    local name="$1"
    shift
    SESS_RC=0
    timeout 90 ssh -v -E "$TEST_TMPDIR/ssh-$name.log" "${SSH_PK[@]}" \
        "$@" "root@127.0.0.1" ${SESS_CMD+"$SESS_CMD"} \
        > "$TEST_TMPDIR/$name.out" 2> "$TEST_TMPDIR/$name.err" \
        < "${SESS_IN:-/dev/null}" || SESS_RC=$?
    DUMP_LOGS+=("$TEST_TMPDIR/ssh-$name.log")
}

# A scenario's wall time, for sizing HOSTILE_BUDGET from a real run.
took() { echo "  $1 took $((SECONDS - t0))s"; }

mark() { test_clean_log; wc -l < "$TEST_CLEAN_LOG" | tr -d ' '; }
since() { test_clean_log; sed -n "$(($1 + 1)),\$p" "$TEST_CLEAN_LOG"; }
since_lines() { local n; n=$(since "$1" | grep -cxF -- "$2" || true); echo "${n:-0}"; }
since_re()    { local n; n=$(since "$1" | grep -cxE -- "$2" || true); echo "${n:-0}"; }

wait_since() {
    local i
    for ((i = 0; i < $3 * 5; i++)); do
        if [[ "$(since_re "$1" "$4")" -ge "$2" ]]; then return 0; fi
        sleep 0.2
    done
    return 1
}

# The server's rekey lines, whole: DEBUG, so the console timestamp, the
# level and `ssh:func:line: ` come first (measured).
DBG='[0-9:.]+ \[DEBUG\] ssh:[a-z_0-9]+:[0-9]+: '
DONE_RE="${DBG}${SSH_REKEY_DONE_TAIL}"
PEER_RE="${DBG}${SSH_REKEY_PEER_TAIL}"
OURS_RE="${DBG}${SSH_REKEY_OURS_TAIL}"
SEND_RE="${DBG}${SSH_REKEY_SEND_TAIL}"
START_RE="$PEER_RE|$OURS_RE"
HELD_RE="${DBG}${SSH_REKEY_HELD_TAIL}"
GREW_RE="${DBG}rekey: held storage grew to [0-9]+ bytes"
CLOSE_RE='SERVER: CHANNEL-CLOSE ud=[0-9]+'
MEM_RE='SERVER: MEM [0-9]+ [0-9]+'

# THE SERVER'S REKEY LINES, as the audits below read them:
#   rekey: started by us on send|read, B bytes out, I in
#       B and I count under the current keys (outbound from our last
#       NEWKEYS, inbound from the peer's). `send`: send_packet found a
#       count over before sealing a non-kex packet, and HOLDS that packet;
#       `read`: pump found it over on an inbound packet, and holds nothing.
#   rekey: complete, W bytes out under the new key, ARRIVAL, queue N at our
#   NEWKEYS, peaked at Q[, input held by WHO]
#       the peer's NEWKEYS, parsed. W: sealed under the new key by now.
#       ARRIVAL: "A when its NEWKEYS arrived" -- A of them when the receive
#       carrying it completed -- or "its NEWKEYS parsed after its receive"
#       when it was not parsed in that receive. N: the transmit queue as our
#       NEWKEYS went in -- what the peer must read before our REPLY and
#       NEWKEYS reach it, so before it can send its own: this side's share
#       of the turnaround. Q: the most it held from then to this line.
#       WHO: what held our input
#       between our NEWKEYS and this one -- `backpressure` (our queue past
#       TXQ_HIGH, which drains only as the peer reads: on_sent), `a channel
#       hook` (the application's hook running the loop: chan_gated), or `the
#       server` (an authentication gate) -- the worst of them.
#       Output flows from our NEWKEYS and no exchange can start before this
#       line (sshd's ssh_packet_is_rekeying), so W is what this key carries;
#       A is the peer's share of it unless WHO says this side held input.

# The server's packet ceiling (AXL_SSH_PACKET_MAX, axl-ssh-internal.h): the
# most one packet adds to a count; ssh(1) caps channel data at 32768.
PACKET_MAX=35000
# axl-ssh-server.c's TXQ_LOW: the channel flush packetizes only below it,
# and a paused input resumes under it.
TXQ_LOW=65536

# rekey_audit_paths MARK [FROM TO] -- the server's own starts and
# completions after MARK (lines FROM to TO of it), each against the rule
# for its path. Prints "EARLY LATE UNHELD SLOW OVER" and then the lines it
# matched, "STARTS HELD DONES" (our own starts, held flushes, completions),
# which audit_paths holds equal to counts taken with the shared regexes,
# and last UNPARSED: matched lines a REQUIRED number could not be read from
# (a field reworded inside a line the tail still matches would otherwise
# read as 0 and pass):
#   EARLY   a start with neither count over REKEY_LIMIT (a send start: B not
#           over it -- an inbound crossing starts on the read path, at the
#           packet that crossed);
#   LATE    a start past max(W, REKEY_LIMIT) + PACKET_MAX bytes out (W the
#           previous completion's, 0 before one), or a read start past
#           REKEY_LIMIT + PACKET_MAX in: a count over the limit starts an
#           exchange at the next packet either way;
#   UNHELD  a send start whose exchange completed without "sealed N held";
#   SLOW    a completion whose input THIS side held (a channel hook, the
#           server), one parsed after its receive for any reason but
#           backpressure, or one more than PACKET_MAX bytes out after it
#           arrived (W - A);
#   OVER    a completion whose queue at our NEWKEYS (N) passed
#           TXQ_LOW + PACKET_MAX + 512 + ADJ_SLACK -- the channel flush stops
#           at TXQ_LOW, one packet past at most; our KEXINIT (188 bytes,
#           should it still be queued), REPLY and NEWKEYS are under 512
#           together; ADJ_SLACK the WINDOW_ADJUSTs and a keepalive sealed
#           meanwhile -- or whose peak (Q)
#           passed max(N + H, TXQ_LOW + PACKET_MAX) + ADJ_SLACK, H the bytes
#           the exchange's held flush queued on top of N ("sealed ..., H
#           bytes"; the flush refills only from under TXQ_LOW, one packet
#           past it). More is this side SEALING AHEAD: the
#           peer reads it before it can answer, and it inflates A just as a
#           slow peer does.
# All five are 0 at any rate: the peer's speed changes W, never these.
rekey_audit_paths() {
    since "$1" | sed -n "${2:-1},${3:-\$}p" \
        | awk -v l="$REKEY_LIMIT" -v p="$PACKET_MAX" -v low="$TXQ_LOW" \
              -v adj="$ADJ_SLACK" -v peer="$SSH_REKEY_PEER_TAIL" \
              -v ours="$SSH_REKEY_OURS_TAIL" -v send_="$SSH_REKEY_SEND_TAIL" \
              -v held="$SSH_REKEY_HELD_TAIL" -v done_="$SSH_REKEY_DONE_TAIL" '
        $0 ~ (ours "$") {
            nours++
            send = ($0 ~ (send_ "$")); b = $(NF-4) + 0; i = $(NF-1) + 0
            if ($(NF-4) !~ /^[0-9]+$/ || $(NF-1) !~ /^[0-9]+$/) unparsed++
            if (send ? b <= l : (b <= l && i <= l)) early++
            if (b > (w > l ? w : l) + p || (!send && i > l + p)) late++
            pend = send; sealed = 0; next
        }
        $0 ~ (peer "$") { pend = 0; sealed = 0; next }
        $0 ~ (held "$") {
            nheld++; pend = 0; sealed = $(NF-1) + 0
            if ($(NF-1) !~ /^[0-9]+$/) unparsed++
            next
        }
        $0 ~ (done_ "$") {
            ndone++
            if (pend) unheld++
            pend = 0
            if (!match($0, /complete, [0-9]+ bytes out/)) unparsed++
            if (!match($0, /[0-9]+ when its NEWKEYS arrived|its NEWKEYS parsed after its receive/)) unparsed++
            if (!match($0, /queue [0-9]+ at our NEWKEYS/)) unparsed++
            n = substr($0, RSTART + 6, RLENGTH - 21) + 0
            if (!match($0, /peaked at [0-9]+/)) unparsed++
            q = substr($0, RSTART + 10, RLENGTH - 10) + 0
            nb = low + p + 512 + adj
            if (n > nb || q > (n + sealed > low + p ? n + sealed : low + p) + adj) over++
            sealed = 0
            match($0, /complete, [0-9]+/); w = substr($0, RSTART + 10, RLENGTH - 10) + 0
            if ($0 ~ /input held by (a channel hook|the server)$/) slow++
            else if ($0 ~ /parsed after its receive/) { if ($0 !~ /input held by backpressure$/) slow++ }
            else if (match($0, /[0-9]+ when its NEWKEYS arrived/)) {
                a = substr($0, RSTART, RLENGTH) + 0
                if (w - a > p) slow++
            }
        }
        END { print early + 0, late + 0, unheld + 0, slow + 0, over + 0, nours + 0, nheld + 0, ndone + 0, unparsed + 0 }'
}

# THE TURNAROUND WITNESS. A peer slow to send its NEWKEYS lets a key carry
# more than the limit, and then how many exchanges a stream starts is the
# peer's rate, not a property: the checks that count them are judged only
# when every exchange in their range turned around in time, and UNJUDGED
# otherwise (judge). The witness must not let this side's own delays pass
# as the peer's:
#
#   * input held by a channel hook (chan_gated: the application's own hook
#     running the loop) or an authentication gate: this side's, so a SLOW
#     FAIL (rekey_audit_paths), and never an excuse here;
#   * input held by backpressure (tx_paused): the peer's. pump enters it
#     only with the transmit queue past TXQ_HIGH; after our NEWKEYS the
#     channel flush cannot put it there (it packetizes only below TXQ_LOW),
#     only the held flush can (REKEY_HELD_MAX, our NEWKEYS's own packet
#     run); and it ends only in on_sent, once send completions -- the peer
#     reading -- bring the queue under TXQ_LOW. So its length is the peer's
#     reading, and it is an excuse, even with no A to read. A server that
#     stopped draining would stall the stream itself, which the output
#     checks and the deadline judge;
#   * the time between a receive completing and on_recv running (the loop
#     dispatches ONE ready source per iteration, round robin from a rotor:
#     axl-loop.c step 5) is unmeasured -- AxlTcp's events carry no notify to
#     stamp -- but what it can add to A is bounded however long it lasts.
#     Only the channel flush seals channel data, and it stops at TXQ_LOW
#     queued; more room comes only from a send completion, of which the
#     connection has one in flight at most. Each send is a new loop source
#     in the LOWEST free slot (add_source), usually behind the rotor, so the
#     receive gets its turn first; across the rotor's wrap the receive can
#     wait one more lap, so at most THREE flushes' worth lands first:
#     3 x (TXQ_LOW + PACKET_MAX). Besides channel data, each flush may seal
#     a WINDOW_ADJUST per channel (36 bytes, CHAN_CAP 10 of them) and the
#     idle tick a keepalive (under 64 bytes): ADJ_SLACK, 2048, covers three
#     flushes and a tick. So it adds at most 3 x (TXQ_LOW + PACKET_MAX) +
#     ADJ_SLACK bytes, and the threshold is LATE_X x REKEY_LIMIT on top.
#     NOT covered: a loop that starved a ready source past a lap -- a defect
#     of axl-loop.c's rotation, which this test does not probe.
#
# Late when A > T_OUT = LATE_X x REKEY_LIMIT + 3 x (TXQ_LOW + PACKET_MAX) +
# ADJ_SLACK = 565800, or when the NEWKEYS was parsed late under backpressure
# (no A to read). Below T_OUT, with SLOW 0 (W - A <= PACKET_MAX), every key
# carries at most T_OUT + 2 x PACKET_MAX = 635800 before the next exchange
# starts, so a stream of S bytes starts at least ceil(S / 635800) - 1. On a
# quiet box A
# is a whole number of transmit queues -- 65608 nearly every exchange,
# 131216 now and then (measured, 2026-11-14) -- far under it.
LATE_X=4
ADJ_SLACK=2048
T_OUT=$(( LATE_X * REKEY_LIMIT + 3 * (TXQ_LOW + PACKET_MAX) + ADJ_SLACK ))
# late_turnaround MARK [FROM TO] -- any exchange after MARK (lines FROM to
# TO) the peer turned around late, by the rule above.
late_turnaround() {
    since "$1" | sed -n "${2:-1},${3:-\$}p" | grep -xE -- "$DONE_RE" \
        | grep -vE 'input held by (a channel hook|the server)$' \
        | awk -v t="$T_OUT" '
            /parsed after its receive, .*input held by backpressure$/ { late = 1 }
            match($0, /[0-9]+ when its NEWKEYS arrived/) {
                if (substr($0, RSTART, RLENGTH) + 0 > t) late = 1
            }
            END { exit !late }'
}

LATE_WHY="the peer turned an exchange around late (A over $T_OUT bytes out, or its NEWKEYS parsed late under backpressure)"

# Sizes for the server-started scenarios, from T_OUT's arithmetic:
# server-rekey's 3 MiB stream starts at least ceil(3145728 / 635800) - 1 = 4
# (it requires 4); each of alloc-across-rekey's 2 MiB floods at least
# ceil(2097152 / 635800) - 1 = 3 (it requires 3 between its readings).
SR_STREAM_BYTES=3145728
FLOOD_BYTES=2097152

# send_starts MARK [FROM TO] -- the server's send-path starts after MARK.
send_starts() {
    since "$1" | sed -n "${2:-1},${3:-\$}p" | grep -cxE -- "$SEND_RE" || true
}

# audit_paths NAME MARK [FROM TO] -- rekey_audit_paths's four counts as
# checks, judged at any rate.
audit_paths() {
    local e la u sl ov n_o n_h n_d unp slice
    read -r e la u sl ov n_o n_h n_d unp <<< "$(rekey_audit_paths "$2" "${3:-}" "${4:-}")"
    slice=$(since "$2" | sed -n "${3:-1},${4:-\$}p")
    # The audits SAW what they judge: as many lines matched as the shared
    # regexes count. Otherwise a reshaped line reads as nothing wrong.
    check "$1: every start, held-flush and completion line carried its counts, queue, peak and arrival fields ($unp did not)" \
        test "$unp" = 0
    check "$1: the path audit matched every start, held flush and completion ($n_o/$n_h/$n_d against $(grep -cxE -- "$OURS_RE" <<< "$slice" || true)/$(grep -cxE -- "$HELD_RE" <<< "$slice" || true)/$(grep -cxE -- "$DONE_RE" <<< "$slice" || true))" \
        test "$n_o" = "$(grep -cxE -- "$OURS_RE" <<< "$slice" || true)" \
            -a "$n_h" = "$(grep -cxE -- "$HELD_RE" <<< "$slice" || true)" \
            -a "$n_d" = "$(grep -cxE -- "$DONE_RE" <<< "$slice" || true)"
    check "$1: each start came once a count was over the limit, within one packet of when it could, by its path's rule ($e early, $la late)" \
        test "$(since "$2" | grep -cxE -- "$OURS_RE" || true)" -ge 1 -a "$e" = 0 -a "$la" = 0
    check "$1: every send-path start held the packet that started it ($u did not)" \
        test "$u" = 0
    check "$1: no peer NEWKEYS waited on this side -- parsed in its receive, within one packet, no input held by a hook or the server ($sl did)" \
        test "$sl" = 0
    check "$1: no exchange's transmit queue, at our NEWKEYS or after, held more than the flush, the exchange and its held output can put there ($ov did)" \
        test "$ov" = 0
    # Backpressure is the turnaround witness's one excuse for this side's
    # input waiting (THE TURNAROUND WITNESS), on two premises the server's
    # own lines can prove: a pause comes only from an exchange's held flush
    # (the channel flush stops at TXQ_LOW, and ssh(1) floods no requests),
    # and it ends on the send completion that brings the queue under
    # TXQ_LOW. Held to both, at any rate (ssh_tx_pause_audit): a pause the
    # server made, or a resume it was slow to make, would otherwise read as
    # the peer's.
    local bp br np nr pu
    read -r bp br np nr pu <<< "$(ssh_tx_pause_audit "$TXQ_LOW" "$PACKET_MAX" "$ADJ_SLACK" <<< "$slice")"
    check "$1: every pause, resume and completion line the pause audit read carried its numbers ($pu did not)" \
        test "$pu" = 0
    check "$1: the pause audit matched every pause and resume ($np/$nr against $(ssh_tx_pause_seen "$DBG" <<< "$slice"))" \
        test "$np $nr" = "$(ssh_tx_pause_seen "$DBG" <<< "$slice")"
    check "$1: every input pause came from an exchange's held flush and was resumed on the send completion that took the queue under TXQ_LOW ($bp pause(s), $br resume(s) not)" \
        test "$bp" = 0 -a "$br" = 0
}

# judge (lib/ssh-hostile-lib.sh): WHY says which rate a check rests on did
# not hold here (late_turnaround, send_starts); the line hostile_finish
# prints for an all-UNJUDGED run names what they rest on.
HOSTILE_UNJUDGED_WHY="resting on the peer's turnaround rate, which did not hold -- load, not a verdict"

# How many of ssh(1)'s own "KEXINIT sent" lines in -v log $1 come AFTER its
# authentication -- one per exchange after login, whoever started it.
# MEASURED (OpenSSH 9.9p1): `debug1: SSH2_MSG_KEXINIT sent`, CRLF-ended in
# an -E log; the summary line `Authenticated to ...` marks login.
client_rekeys() {
    tr -d '\r' < "$1" \
        | awk '/^Authenticated to /{a=1} a && /^debug1: SSH2_MSG_KEXINIT sent$/{n++} END{print n+0}'
}

# The line shell's input for lines $1..$2 (`echo N` and CR each), and the
# exact output it must produce: the echo of the line, CRLF, then N and CRLF.
shell_in()  { seq "$1" "$2" | awk '{printf "echo %d\r", $1}'; }
shell_out() { seq "$1" "$2" | awk '{printf "echo %d\r\n%d\r\n", $1, $1}'; }

# Wait up to $3 s for file $1 to reach $2 bytes.
wait_size() {
    local i
    for ((i = 0; i < $3 * 10; i++)); do
        if [[ "$(stat -c %s "$1" 2>/dev/null || echo 0)" -ge "$2" ]]; then
            return 0
        fi
        sleep 0.1
    done
    return 1
}

# feed_chunk K PER OUT EXP -- write chunk K of PER `echo N` lines to the
# shell (stdout, the FIFO), its exact echo to EXP, and wait for that echo to
# come back whole in OUT.
feed_chunk() {
    local lo=$(( ($1 - 1) * $2 + 1 )) hi=$(( $1 * $2 ))
    shell_in "$lo" "$hi"
    shell_out "$lo" "$hi" >> "$4"
    wait_size "$3" "$(stat -c %s "$4")" 60 || true
}

# feed_flood N OUT EXP -- the shell's `flood N` (N bytes of 'x' in 4 KB
# writes, resumed from the writable hook): output-driven, so the server's
# own exchanges start on its send path and hold the packet that started
# them. Waits for all of it to arrive.
feed_flood() {
    printf 'flood %s\r' "$1"
    {
        printf 'flood %s\r\n' "$1"
        head -c "$1" /dev/zero | tr '\0' x
    } >> "$3"
    wait_size "$2" "$(stat -c %s "$3")" 60 || true
}

# feed_mem MARK EXP -- after a quiet moment, the shell's `mem`, and wait for
# its SERVER: MEM line. Sets MEM_AT to that line's number after MARK (empty
# when it never came) -- a variable, not output: stdout is the shell's input.
feed_mem() {
    local n
    MEM_AT=""
    n=$(since_re "$1" "$MEM_RE")
    sleep 1
    printf 'mem\r'
    printf 'mem\r\n' >> "$2"
    wait_since "$1" "$((n + 1))" 20 "$MEM_RE" || return 0
    MEM_AT=$(since "$1" | grep -nxE -- "$MEM_RE" | sed -n "$((n + 1))p" | cut -d: -f1)
}

# open_at MARK L -- was a key exchange open at line L after MARK: is the
# last rekey start-or-complete line before it a start? A reading taken there
# holds what the exchange holds until it ends -- the KEXINIT it queued (a
# 256-byte transmit-queue buffer, until the next flush), its held output --
# so it is not the quiet point the comparison needs.
open_at() {
    since "$1" | sed -n "1,$2p" | grep -xE -- "$START_RE|$DONE_RE" | tail -1 \
        | grep -qxE -- "$START_RE"
}

# quiet_mem MARK EXP AT -- one reading at a QUIET point, its line number
# appended to file AT. A reading that met an open exchange (open_at) is
# taken again once that exchange completes. One retake suffices: the
# exchange restarted both counts (ours at our NEWKEYS, the peer's at its),
# nothing flows at a quiet point but the held flush, and a `mem` and its echo
# are a few dozen bytes against REKEY_LIMIT, so they cannot start another: two
# tries at most; a reading that never found a quiet point is recorded
# as "L open", and the scenario fails it as a PRECONDITION.
quiet_mem() {
    local try l=""
    for ((try = 0; try < 2; try++)); do
        feed_mem "$1" "$2"
        l=$MEM_AT
        [[ -n "$l" ]] || { echo "none" >> "$3"; return 0; }
        if ! open_at "$1" "$l"; then
            echo "$l" >> "$3"
            return 0
        fi
        local i
        for ((i = 0; i < 100; i++)); do
            since "$1" | sed -n "$((l + 1)),\$p" | grep -qxE -- "$DONE_RE" && break
            sleep 0.2
        done
    done
    echo "$l open" >> "$3"
}

# drive_shell NAME CHUNK_LINES CHUNKS MEM_AFTER [ssh args...] -- one
# `ssh -tt` session into the line shell (the extra ssh args, such as
# `-o RekeyLimit=32K`, choose who starts the exchanges), fed CHUNKS chunks of
# CHUNK_LINES `echo N` lines through a FIFO. Each chunk waits for its echo
# to come back whole before the next is written, so the channel's output
# queue never holds more than one chunk's echo (the fixture's shell does not
# retry an AXL_BUSY write). After chunk MEM_AFTER and after the last, a quiet
# moment and `mem`; then `exit 7`. Leaves NAME.expect beside NAME.out.
drive_shell() {
    local name="$1" per="$2" chunks="$3" mem_after="$4"
    shift 4
    local fifo="$TEST_TMPDIR/$name.fifo" out="$TEST_TMPDIR/$name.out"
    local exp="$TEST_TMPDIR/$name.expect" m0
    mkfifo "$fifo"
    : > "$exp"
    m0=$(mark)
    {
        local k
        for ((k = 1; k <= chunks; k++)); do
            feed_chunk "$k" "$per" "$out" "$exp"
            if [[ "$k" -eq "$mem_after" || "$k" -eq "$chunks" ]]; then
                feed_mem "$m0" "$exp"
            fi
        done
        printf 'exit 7\r'
        printf 'exit 7\r\n' >> "$exp"
    } > "$fifo" &
    local feed=$!
    BG_PIDS+=("$feed")
    TERM=xterm SESS_IN="$fifo" sess "$name" -tt "$@"
    wait "$feed" 2>/dev/null || true
}

# drive_alloc NAME CHUNK_LINES FLOOD -- alloc-across-rekey's session: the
# line shell as drive_shell drives it, no client RekeyLimit, so every
# exchange is the server's. A WARM-UP (chunk, `flood FLOOD`, chunk), then a
# quiet reading (quiet_mem), then measured WINDOWS of `flood FLOOD` and two
# chunks, each ended by another quiet reading. The readings' line numbers go
# to NAME.memat, one per line.
#
# More than one window only when the last one GREW the held storage ("rekey:
# held storage grew to N bytes"): it is allocated with the connection and
# grows, once, to the largest run an exchange ever held -- bounded by
# REKEY_HELD_MAX -- so a window that holds a bigger run than the warm-up did
# moves the heap without anything leaking. The warm-up cannot promise to
# reach that size: how big the held packet is depends on how much output
# had queued when the count crossed, which is load. The comparison is made
# across a window that did not grow it (a PRECONDITION), so the step to the
# working size is never read as a leak, and a leak -- a block, or a buffer
# growing every exchange -- still is. At most ALLOC_WINDOWS windows.
ALLOC_WINDOWS=2
drive_alloc() {
    local name="$1" per="$2" flood="$3"
    local fifo="$TEST_TMPDIR/$name.fifo" out="$TEST_TMPDIR/$name.out"
    local exp="$TEST_TMPDIR/$name.expect" at="$TEST_TMPDIR/$name.memat" m0
    mkfifo "$fifo"
    : > "$exp"
    : > "$at"
    m0=$(mark)
    {
        local k=1 w a b
        feed_chunk $((k++)) "$per" "$out" "$exp"
        feed_flood "$flood" "$out" "$exp"
        feed_chunk $((k++)) "$per" "$out" "$exp"
        quiet_mem "$m0" "$exp" "$at"
        for ((w = 1; w <= ALLOC_WINDOWS; w++)); do
            feed_flood "$flood" "$out" "$exp"
            feed_chunk $((k++)) "$per" "$out" "$exp"
            feed_chunk $((k++)) "$per" "$out" "$exp"
            quiet_mem "$m0" "$exp" "$at"
            read -r a _ < <(tail -2 "$at" | head -1)
            read -r b _ < <(tail -1 "$at")
            [[ "$a" =~ ^[0-9]+$ && "$b" =~ ^[0-9]+$ ]] || break
            since "$m0" | sed -n "${a},${b}p" | grep -qxE -- "$GREW_RE" || break
        done
        printf 'exit 7\r'
        printf 'exit 7\r\n' >> "$exp"
    } > "$fifo" &
    local feed=$!
    BG_PIDS+=("$feed")
    TERM=xterm SESS_IN="$fifo" sess "$name" -tt
    wait "$feed" 2>/dev/null || true
}

# rekey_audit MARK -- the order of the server's rekey lines after MARK,
# against the moment the server queued its CLOSE for the channel (`chan N:
# our CLOSE queued`). Prints "OPEN TAIL INDONE":
#   OPEN    exchanges started while the channel was still open that were
#           never followed by "rekey: complete, ..." before the next one started
#           -- must be 0;
#   TAIL    the same for an exchange started after our CLOSE was queued,
#           which can only be the last: the final CLOSE is counted after its
#           push and can carry the outbound count over the limit, the
#           client's next packet then meets pump's read-side check (sshd
#           checks the same place, ssh_packet_read_poll2 ->
#           ssh_packet_check_rekey, whose conditions do not ask whether the
#           connection is closing), and the client goes before answering --
#           at most 1;
#   INDONE  exchanges the server started on its INBOUND count (`... I in`
#           with I over REKEY_LIMIT) that completed.
rekey_audit() {
    since "$1" | awk -v l="$REKEY_LIMIT" -v peer="$SSH_REKEY_PEER_TAIL" \
        -v ours="$SSH_REKEY_OURS_TAIL" -v done_="$SSH_REKEY_DONE_TAIL" '
        $0 ~ (peer "$") || $0 ~ (ours "$") {
            nstart++
            if (pend) { if (popen) open++; else tail++ }
            pend = 1; popen = !closed; pin = ($NF == "in" && $(NF-1) > l)
        }
        $0 ~ (done_ "$") { ndone++; if (pend) { if (pin) indone++; pend = 0 } }
        / chan [0-9]+: our CLOSE queued$/ { closed = 1 }
        END {
            if (pend) { if (popen) open++; else tail++ }
            print open + 0, tail + 0, indone + 0, nstart + 0, ndone + 0
        }'
}

# run_rekey_audit NAME MARK -- rekey_audit after MARK into RA_OPEN, RA_TAIL
# and RA_INDONE, with a check that it matched every start and completion
# the shared regexes count -- an audit that matched nothing reads 0 open.
run_rekey_audit() {
    local n_s n_d
    read -r RA_OPEN RA_TAIL RA_INDONE n_s n_d <<< "$(rekey_audit "$2")"
    check "$1: the exchange audit matched every start and completion ($n_s/$n_d against $(since_re "$2" "$START_RE")/$(since_re "$2" "$DONE_RE"))" \
        test "$n_s" = "$(since_re "$2" "$START_RE")" -a "$n_d" = "$(since_re "$2" "$DONE_RE")"
}

# The two `mem` readings after mark $1, as "COUNT BYTES" lines.
# The MEM reading at line L after MARK, as "COUNT BYTES".
mem_at() { since "$1" | sed -n "$2p" | cut -d' ' -f3-; }

# --- client-rekey-interactive ------------------------------------------------
#
# 24000 lines (~250 KB in, ~430 KB out) in eight 3000-line chunks, so each
# chunk crosses the client's 32 KB limit at least once in each direction.
# The whole transcript is compared by SHA-256 against the one the shell must
# have produced: a byte lost, repeated or reordered across an exchange
# changes it.
if wants client-rekey-interactive; then
    t0=$SECONDS
    m=$(mark)
    drive_shell interactive 3000 8 4 -o RekeyLimit=32K
    wait_since "$m" 1 15 "$CLOSE_RE" || true
    ci_client=$(client_rekeys "$TEST_TMPDIR/ssh-interactive.log")
    ci_done=$(since_re "$m" "$DONE_RE")
    ci_peer=$(since_re "$m" "$PEER_RE")
    echo "  interactive: ssh sent $ci_client KEXINIT(s) after login;" \
         "the server completed $ci_done exchange(s), $ci_peer started by ssh"
    check "client-rekey-interactive: ssh -tt exits with the shell's status, 7" \
        test "$SESS_RC" = 7
    check "client-rekey-interactive: every echo came back byte-exact (SHA-256 of $(stat -c %s "$TEST_TMPDIR/interactive.expect") bytes)" \
        test "$(sha256sum < "$TEST_TMPDIR/interactive.out")" \
            = "$(sha256sum < "$TEST_TMPDIR/interactive.expect")"
    check "client-rekey-interactive: ssh started at least 3 exchanges after login ($ci_client)" \
        test "$ci_client" -ge 3
    check "client-rekey-interactive: the server completed exactly as many as ssh sent ($ci_done)" \
        test "$ci_done" = "$ci_client"
    check "client-rekey-interactive: ...and ssh, not the server, started them ($ci_peer)" \
        test "$ci_peer" = "$ci_done"
    check "client-rekey-interactive: no fixture write was refused or failed" \
        test "$(since "$m" | grep -c 'SERVER: WRITE-FAIL' || true)" = 0
    took client-rekey-interactive
fi

# --- alloc-across-rekey -------------------------------------------------------
#
# Spec section 12a.4's "no second payload buffer": the allocator's live
# blocks and bytes at a quiet point after the first exchanges, and again
# after several more on the same connection, must be EQUAL. A rekey that
# allocated anything it kept -- a second 35,000-byte receive buffer, a key
# copy, a held queue per exchange -- shows here as a difference.
#
# The SERVER starts the exchanges between the readings: no client
# RekeyLimit, and a 2 MiB `flood` carries its outbound count over 64 KB
# again and again from the send path, so the packet whose sending starts
# each one is HELD and sealed after our NEWKEYS. The held path runs between
# the readings -- required, not assumed.
#
# WHAT MAKES A READING COMPARABLE is steady state, and drive_alloc makes it
# real instead of assuming it, because both ways it was assumed failed under
# load (2026-11-14, -j24): (1) a reading taken while an exchange was open
# -- the `mem` packet itself was the one that found the count over the
# limit, so its KEXINIT sat in the transmit queue, one 256-byte buffer, as
# the reading was taken (43 98015 against 42 97759) -- is retaken once that
# exchange completes (quiet_mem); (2) a window that grows the held storage
# past what the warm-up reached (a 16 KB packet held where the warm-up held
# 4 KB ones) is followed by another, and the comparison spans one that did
# not. Each is a PRECONDITION below, so an unmet one says so instead of
# reading as a leak.
if wants alloc-across-rekey; then
    t0=$SECONDS
    m=$(mark)
    drive_alloc alloc 1500 "$FLOOD_BYTES"
    wait_since "$m" 1 15 "$CLOSE_RE" || true
    mapfile -t al_at < "$TEST_TMPDIR/alloc.memat"
    # The last two readings are the compared pair; "L open" marks one that
    # never found a quiet point, "none" one that never came.
    al_n=${#al_at[@]}
    al_a=none al_aflag="" al_b=none al_bflag="" al_ok=0
    if [[ "$al_n" -ge 2 ]]; then
        read -r al_a al_aflag <<< "${al_at[al_n - 2]}"
        read -r al_b al_bflag <<< "${al_at[al_n - 1]}"
    fi
    if [[ "$al_n" -ge 2 && "$al_a" =~ ^[0-9]+$ && "$al_b" =~ ^[0-9]+$ ]]; then
        al_ok=1
    fi
    al_r1="?" al_r2="?" al_before=0 al_between=0 al_held=0 al_grew=0 al_late=""
    if [[ "$al_ok" == 1 ]]; then
        al_before=$(since "$m" | sed -n "1,${al_a}p" | grep -cxE -- "$DONE_RE" || true)
        # Judged on the log itself, not on what quiet_mem recorded.
        open_at "$m" "$al_a" && al_aflag=open
        open_at "$m" "$al_b" && al_bflag=open
        al_r1=$(mem_at "$m" "$al_a")
        al_r2=$(mem_at "$m" "$al_b")
        al_range() { since "$m" | sed -n "${al_a},${al_b}p" | grep -cxE -- "$1" || true; }
        al_between=$(al_range "$DONE_RE")
        al_held=$(al_range "$HELD_RE")
        al_grew=$(al_range "$GREW_RE")
        late_turnaround "$m" "$al_a" "$al_b" && al_late="$LATE_WHY"
    fi
    echo "  alloc: mem $al_r1 then $al_r2, $al_between exchange(s) between," \
         "$al_held of them holding output; $((al_n - 1)) window(s)," \
         "$(grep -c ' open$' "$TEST_TMPDIR/alloc.memat" || true) reading(s) never quiet"
    check "alloc-across-rekey PRECONDITION: both readings were taken, after at least one exchange" \
        test "$al_ok" = 1 -a "$al_before" -ge 1
    check "alloc-across-rekey PRECONDITION: each reading was taken with no key exchange open (${al_aflag:-quiet} / ${al_bflag:-quiet})" \
        test "$al_ok" = 1 -a -z "$al_aflag" -a -z "$al_bflag"
    check "alloc-across-rekey PRECONDITION: the held storage was at its working size -- it did not grow between the readings ($al_grew), after $((al_n - 1)) of at most $ALLOC_WINDOWS window(s)" \
        test "$al_ok" = 1 -a "$al_grew" = 0
    judge "$al_late" "alloc-across-rekey PRECONDITION: at least 3 exchanges completed between the readings ($al_between)" \
        test "$al_between" -ge 3
    check "alloc-across-rekey PRECONDITION: the server started every exchange ($(since_re "$m" "$PEER_RE") by ssh)" \
        test "$(since_re "$m" "$PEER_RE")" = 0
    al_hwhy=""
    [[ "$al_ok" == 1 && "$(send_starts "$m" "$al_a" "$al_b")" == 0 ]] \
        && al_hwhy="no exchange between the readings started on the send path (send_starts)"
    judge "$al_hwhy" "alloc-across-rekey PRECONDITION: an exchange between the readings held output ($al_held)" \
        test "$al_held" -ge 1
    audit_paths alloc-across-rekey "$m"
    check "alloc-across-rekey: live blocks and bytes are equal across them ($al_r1 / $al_r2)" \
        test "$al_ok" = 1 -a "$al_r1" = "$al_r2"
    check "alloc-across-rekey: the shell exited 7 with its transcript exact" \
        test "$SESS_RC" = 7 -a "$(sha256sum < "$TEST_TMPDIR/alloc.out")" \
            = "$(sha256sum < "$TEST_TMPDIR/alloc.expect")"
    took alloc-across-rekey
fi

# --- client-rekey-bulk --------------------------------------------------------
if wants client-rekey-bulk; then
    t0=$SECONDS
    stream_file 1048576 "$TEST_TMPDIR/bulk.expect"
    m=$(mark)
    SESS_CMD='stream 1048576' sess bulk -o RekeyLimit=32K
    wait_since "$m" 1 15 "$CLOSE_RE" || true
    cb_client=$(client_rekeys "$TEST_TMPDIR/ssh-bulk.log")
    cb_done=$(since_re "$m" "$DONE_RE")
    echo "  bulk: ssh sent $cb_client KEXINIT(s) after login; the server completed $cb_done"
    check "client-rekey-bulk: ssh host 'stream 1048576' exits 0" \
        test "$SESS_RC" = 0
    check "client-rekey-bulk: exactly 1 MiB of the pattern arrived (SHA-256)" \
        test "$(sha256sum < "$TEST_TMPDIR/bulk.out")" \
            = "$(sha256sum < "$TEST_TMPDIR/bulk.expect")"
    run_rekey_audit client-rekey-bulk "$m"
    cb_open=$RA_OPEN cb_tail=$RA_TAIL
    check "client-rekey-bulk: the output crossed at least one exchange ($cb_done), as many as ssh sent but one started after our CLOSE ($cb_client, $cb_tail)" \
        test "$cb_done" -ge 1 -a "$cb_client" = "$((cb_done + cb_tail))"
    check "client-rekey-bulk: every exchange started while the channel was open completed ($cb_open unfinished, $cb_tail after our CLOSE)" \
        test "$cb_open" = 0 -a "$cb_tail" -le 1
    check "client-rekey-bulk: the fixture queued all of it" \
        test "$(since_lines "$m" 'SERVER: STREAM-DONE 1048576')" = 1
    took client-rekey-bulk
fi

# --- server-rekey -------------------------------------------------------------
#
# 2 MiB out against the server's 64 KB limit: the SERVER starts its
# exchanges, which ssh(1) answers. Each is counted from the guest's own line.
# Every exchange started while the channel was open must complete
# (rekey_audit). One more may start after the server has queued its CLOSE --
# the last packet out carries the count over and the client's reply meets
# the read-side check -- and the client is gone before it answers
# (measured at 512 KB: 8 started, 7 completed, 7 answered); rekey_audit
# accepts that one only as the last line, after the CLOSE.
#
# Judged at ANY rate (audit_paths): each start against its own path's rule,
# every send-path start holding its packet, and every peer NEWKEYS parsed
# promptly. And at least one start on the SEND path: ssh's stdin is held
# open and silent, so before ssh has consumed three maximum packets (its
# first WINDOW_ADJUST) it sends nothing at all, and the first crossing, at
# 64 KB, has only sends after it. That one held packet is the hold path,
# exercised -- not left to the timing of later starts.
#
# HOW MANY start rests on the peer's timing. Under load it did not hold
# (2026-11-14, -j24: 2 started in 512 KB); delaying ssh's packets 200 ms
# reproduces it at will -- one exchange carried the whole stream. Below
# late_turnaround's T_OUT, SR_STREAM_BYTES starts at least 4, so "at least
# 4" is judged; above it, UNJUDGED.
if wants server-rekey; then
    t0=$SECONDS
    SR_BYTES=$SR_STREAM_BYTES
    stream_file "$SR_BYTES" "$TEST_TMPDIR/srv.expect"
    mkfifo "$TEST_TMPDIR/srv.stdin"
    sleep 300 > "$TEST_TMPDIR/srv.stdin" &
    sr_hold=$!
    BG_PIDS+=("$sr_hold")
    m=$(mark)
    SESS_IN="$TEST_TMPDIR/srv.stdin" SESS_CMD="stream $SR_BYTES" sess srv
    kill "$sr_hold" 2>/dev/null || true
    wait "$sr_hold" 2>/dev/null || true
    wait_since "$m" 1 15 "$CLOSE_RE" || true
    sr_ours=$(since_re "$m" "$OURS_RE")
    sr_done=$(since_re "$m" "$DONE_RE")
    sr_send=$(send_starts "$m")
    sr_client=$(client_rekeys "$TEST_TMPDIR/ssh-srv.log")
    sr_late=""
    late_turnaround "$m" && sr_late="$LATE_WHY"
    echo "  server-rekey: the server started $sr_ours ($sr_send on the send path), completed $sr_done; ssh answered $sr_client${sr_late:+; $sr_late}"
    check "server-rekey: ssh host 'stream $SR_BYTES' exits 0 with the output exact (SHA-256)" \
        test "$SESS_RC" = 0 -a "$(sha256sum < "$TEST_TMPDIR/srv.out")" \
            = "$(sha256sum < "$TEST_TMPDIR/srv.expect")"
    audit_paths server-rekey "$m"
    check "server-rekey: an exchange started on the send path, held the packet that started it and sealed it after our NEWKEYS ($sr_send, $(since_re "$m" "$HELD_RE") sealed)" \
        test "$sr_send" -ge 1 -a "$(since_re "$m" "$HELD_RE")" -ge 1
    judge "$sr_late" "server-rekey: the server started at least 4 exchanges ($sr_ours)" \
        test "$sr_ours" -ge 4
    run_rekey_audit server-rekey "$m"
    sr_open=$RA_OPEN sr_tail=$RA_TAIL
    check "server-rekey: every exchange started while the channel was open completed ($sr_open unfinished)" \
        test "$sr_open" = 0
    check "server-rekey: at most one, started after our CLOSE, was left unanswered ($sr_tail), none started by ssh" \
        test "$sr_tail" -le 1 -a "$sr_done" = "$((sr_ours - sr_tail))" \
            -a "$(since_re "$m" "$PEER_RE")" = 0
    # The one started after our CLOSE may be answered too: ssh's KEXINIT
    # for it can cross the close (CI 2026-11-15, under load: started 9,
    # completed 8, ssh answered 9 -- twice), its exchange then never done.
    check "server-rekey: ssh answered each completed one with its own KEXINIT, and the unanswered tail's at most ($sr_client for $sr_done done, $sr_tail tail)" \
        test "$sr_client" -ge "$sr_done" -a "$sr_client" -le "$((sr_done + sr_tail))"
    took server-rekey
fi

# --- server-rekey-stdin -------------------------------------------------------
#
# 192 KB through `cat`, both directions past the 64 KB limit, echoed exact.
# 192 KB rather than 256: the fixture's cat writes each data hook's bytes
# straight back without retrying an AXL_BUSY, and the per-channel write
# limit is 256 KB, so an input that size could fill the queue while an
# exchange holds output.
#
# Judged at any rate: the echo, the path audit (each start by its path's
# rule, every send start holding, no NEWKEYS waiting on this side) and every
# exchange completing. It makes NO count claim. 192 KB is three limits, and
# one key may carry T_OUT + 2 x PACKET_MAX before the next exchange can
# start, so how many start -- and whether one starts on the inbound count --
# is the peer's rate; that one did on a quiet box is not a property, and no
# witness threshold short of the quiet box's own figures makes it one
# (2026-11-14). A paced 1 MiB `sink` instead, which output pressure does not
# limit, was tried: the host-to-guest stream with no reverse traffic
# trickles in at one 1460-byte segment per receive with 0.2-1.4 s gaps, so
# ssh(1) had nearly all of it in the sockets before our KEXINIT reached it
# (952876 bytes under one key, quiet box). The inbound count's start, and
# its exchange completing, are pinned where they ARE deterministic:
# test-ssh-rekey-hostile-qemu.sh's server-rekey-crossing (a 96 KB pour
# crosses the inbound count: one exchange, the server's, on its inbound
# count, completed) and rekey-under-backpressure (IGNOREs carry it over).
if wants server-rekey-stdin; then
    t0=$SECONDS
    head -c 196608 /dev/urandom > "$TEST_TMPDIR/stdin.in"
    m=$(mark)
    SESS_IN="$TEST_TMPDIR/stdin.in" SESS_CMD=cat sess stdin
    wait_since "$m" 1 15 "$CLOSE_RE" || true
    ss_in=$( { since "$m" | grep -xE -- "$OURS_RE" || true; } \
        | awk -v l="$REKEY_LIMIT" '$(NF-1) > l {n++} END{print n+0}')
    echo "  stdin: the server started $(since_re "$m" "$OURS_RE") exchange(s), $ss_in on the inbound count"
    check "server-rekey-stdin: 196608 bytes through cat came back exact; rc 0" \
        test "$SESS_RC" = 0 -a "$(sha256sum < "$TEST_TMPDIR/stdin.out")" \
            = "$(sha256sum < "$TEST_TMPDIR/stdin.in")"
    audit_paths server-rekey-stdin "$m"
    run_rekey_audit server-rekey-stdin "$m"
    ss_open=$RA_OPEN ss_tail=$RA_TAIL
    check "server-rekey-stdin: every exchange started while the channel was open completed ($ss_open unfinished)" \
        test "$ss_open" = 0 -a "$ss_tail" -le 1
    check "server-rekey-stdin: no fixture write was refused or failed" \
        test "$(since "$m" | grep -c 'SERVER: WRITE-FAIL' || true)" = 0
    took server-rekey-stdin
fi

# --- auth-rekey-refused -------------------------------------------------------
#
# Deviation 1 (spec section 12a.7), unchanged by rekey: a KEXINIT after key
# exchange and before authentication ends the connection. The body is
# never parsed -- the refusal is on the message number -- so one byte does.
if wants auth-rekey-refused; then
    t0=$SECONDS
    m=$(mark)
    ar_rc=0
    timeout 30 python3 "$PEER" login 127.0.0.1 "$HOST_PORT" --user pwuser \
        --password "$PW_OK" --preauth send:20:00 \
        > "$TEST_TMPDIR/ssh-preauth.log" 2>&1 || ar_rc=$?
    DUMP_LOGS+=("$TEST_TMPDIR/ssh-preauth.log")
    wait_since "$m" 1 10 "${DBG}disconnect: key re-exchange before authentication" || true
    check "auth-rekey-refused: the peer is cut off, never authenticated (rc 4)" \
        peer_is "$ar_rc" 4 "$TEST_TMPDIR/ssh-preauth.log" \
            'peer: sent 20 seq=0' 'peer: closed'
    check "auth-rekey-refused: the guest names the refusal" \
        test "$(since_re "$m" "${DBG}disconnect: key re-exchange before authentication")" = 1
    took auth-rekey-refused
fi

# Every judged check passed; checks resting on a rate that did not hold are
# not passes (judge): hostile_finish returns 77 for them.
hostile_finish
