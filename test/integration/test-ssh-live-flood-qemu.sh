#!/bin/bash
# test-meta: arch=both needs= est=55 local-only=0 builds=ssh-server-selftest guest=standard
# test-ssh-live-flood-qemu.sh — a password login gets in WHILE a connection
# flood is still running against the same server (spec
# docs/superpowers/specs/2026-08-21-axl-ssh-design.md section 12a.2, and
# axl_ssh_server_set_max_startups in include/axl/axl-ssh-server.h).
#
# test-ssh-admission-qemu.sh proves admission against floods that have
# STOPPED: its logins arrive after the silent connections are all open. Two
# mechanisms only show while a flood keeps going:
#
#   1. The victim clock. With age as the only rank, an honest client
#      survives about max_startups further arrivals, so a flood of R
#      connections a second evicts it unless its key exchange ends within
#      roughly max_startups / R. Ranking by protocol progress (eviction_victim)
#      takes that clock away from any client that has sent its KEXINIT.
#   2. Loop starvation. The accept is armed for the server's whole life, so
#      under a sustained flood the listener can be ready on every loop
#      iteration; with WaitForEvent's lowest-index-first choice it would win
#      every one and starve the login's own receives. AxlLoop's round-robin
#      wait (src/loop/axl-loop.c) is what gives them a turn.
#
# ONE SCENARIO, live-flood. ssh-hostile.py's `churn` keeps LIVE_FLOOD_WIDTH
# silent connections going, each closed LIVE_FLOOD_HOLD seconds after it
# connected and replaced at once. Once the server has started evicting --
# it is at max_startups and every arrival displaces someone -- a peer stops
# at the point where ssh(1) waits for its user to accept the host key, and
# five ssh(1) password logins run, 1.5 s apart, inside the flood. Every
# login must get in and the waiting peer must never be evicted.
#
# WHAT IT DISCRIMINATES, measured on both arches (2026-10-08, default shape):
#
#   26-28 connections a second achieved (32 nominal), 15-30 evictions a
#   second at the guest.
#   Shipped code: every login in, each in ~0.2 s, the waiting peer held (five
#     runs across both arches).
#   Victim ranked by age alone: the waiting peer evicted within 0.52 s in
#     all three runs (x64 twice, aa64 once); the LOGINS lost to the same
#     clock only once (1 of 5, on aa64) -- a login is exposed only for its
#     own ~0.2 s key exchange -- which is why the waiting peer is the
#     discriminating check. The waiting peer was evicted within 0.9 s at
#     the earlier ~60/s shape too (2026-09-27); that shape's lost logins are
#     no evidence either way, being above the ceiling below.
#   Loop without the round-robin wait: everything passed. Starvation did NOT
#     reproduce at this rate: the guest keeps up, so the listener is not
#     ready on every iteration. The loop fix rests on its unit test
#     (axl-test-loop.c's fairness checks), not on this one.
#
# THE CEILING OF THIS HARNESS IS ABOUT 40 A SECOND, not the ~60 first
# measured. Past it, a login's connection is accepted at once by QEMU's user
# network on the host side, but the SYN that network sends on to the guest
# is discarded while the firmware TCP's accept backlog of ten is full
# (TcpDxe logs `SockCreate: ... 10 ConnCnt and 10 BackLog`), and only the
# user network's own TCP retries it, seconds later. Measured 2026-10-08:
# the old default (32 wide, 64/s nominal) lost logins in every run offered
# >= 59/s; 24 wide (48/s nominal) achieved 35-43.5/s on x64 and lost one
# login in three runs, at 43.5/s, and 39-44/s on aa64, where it lost none
# but one run had two logins rescued only by a 6 s retry. Far past it
# (~230/s), new connections stop reaching the guest at all, the scenario
# overruns its budget, and hostile_finish says the deadline fired first. (At
# ~150/s the pre-P4a code stopped answering the same way, 2026-09-27.) So
# above the ceiling this test measures the network path, not admission, and
# the default (16 wide) stays well below it on both arches.
#
# THE FLOOD IS EXEMPT FROM PENALTIES. Every connection shares one source
# (QEMU's gateway, 10.0.2.2), and without the exemption the flood's `noauth`
# accruals would activate a penalty within seconds -- the logins would then be
# refused by the penalty ladder, and the outcome would say nothing about
# admission. So this runs on the fixture's FIRST server, which exempts that
# address (lib/ssh-hostile-lib.sh, the HOSTILE_EXEMPT default), with the
# shipped max_startups (10). The check that no penalty activated is the
# evidence the exemption held.
#
# sshloglevel=debug: the audit log writes one eviction line a minute at INFO
# and the rest at DEBUG, which at the default level is ABSENT, so counting the
# flood's evictions needs both levels. `Accepted` is never rate-limited, so
# each login's line is at INFO and is counted there.
#
# Usage: ./test/integration/test-ssh-live-flood-qemu.sh [--arch X64|AARCH64]
#        LIVE_FLOOD_WIDTH / LIVE_FLOOD_HOLD override the flood's shape.

HOSTILE_SUMMARY="ssh live flood"
HOSTILE_SCENARIOS="live-flood"

# Logins spread across the flood rather than back to back: a login takes
# ~0.2 s, so five in a row would sample one moment of it. LOGIN_TIMEOUT is
# how long one may take and still pass (pw_login says why it is generous).
LOGINS=5
LOGIN_GAP=1.5
LOGIN_TIMEOUT=20

# Seconds the scenario may take, summed into the fixture's deadline
# (lib/ssh-hostile-lib.sh, "the fixture's deadline"), which is sized from
# the scenario's longest PASSING run: up to ~2 s for the flood to reach the
# cap, then LOGINS logins, each a gap (rounded up to 2 s) and up to
# LOGIN_TIMEOUT -- a login is ~0.2 s unloaded, but one whose SYN the guest
# discarded takes ~6 s (see THE CEILING above), and under a suite's load
# several in a row can. This was 16, which a run whose logins all got in
# overran (2026-11-14, -j24: logins of 0.3, 6.3, 6.3, 6.4 and 8.0 s; the
# deadline then fired before the heartbeat window and failed the run). The
# early finish means a passing run never waits the difference.
declare -A HOSTILE_BUDGET=([live-flood]=$(( 2 + LOGINS * (2 + LOGIN_TIMEOUT) )))

source "$(dirname "$0")/lib/ssh-hostile-lib.sh"

GRACE_SEC=60
HOSTILE_EXTRA_ARGS="sshloglevel=debug"
# The guest's NIC, captured for the boot (HOSTILE_NET_DUMP, hostile_boot): it
# is what ties a lost login to ITS OWN connection (lf_wire, below).
# LF_GUEST_IP is the guest's address on QEMU's user network.
HOSTILE_NET_DUMP="$TEST_TMPDIR/live-flood.pcap"
LF_GUEST_IP=10.0.2.15
# The excuse's starvation clause, as a divisor: a lost login is excused only
# when one guest QEMU thread was kept off a CPU for at least 1/LF_STARVE_DIV
# of the time from the login's first SYN to its last retransmit. Half: the
# firmware drains its accept backlog only while the guest runs, so a guest
# denied the CPU for more than half the time its SYNs went unanswered lost
# the larger share of its chances to make room for them -- load, rather than
# a backlog that never drained, is then the better account. Less, and the
# guest mostly ran while it kept discarding: not excused. (The old clause --
# 50 ms over the whole ~20 s login -- held for any login under any load.)
LF_STARVE_DIV=2

FLOOD_WIDTH=${LIVE_FLOOD_WIDTH:-16}
FLOOD_HOLD=${LIVE_FLOOD_HOLD:-0.5}
# The flood must outlast the slowest passing run of the logins (the budget
# above); it is stopped as soon as they are done, so a passing run never
# waits for this.
FLOOD_DURATION=$(( ${HOSTILE_BUDGET[live-flood]} + 10 ))
# Inside the logins' ~8 s, so the flood outlasts it.
PROMPT_HOLD=4
PEER="$TESTS_DIR/ssh-peer.py"

hostile_boot "AxlSsh live flood"

# A password login with ssh(1), transcript to $1; sets LOGIN_MS to how long
# it took to authenticate, or to "-" if it never did, and CONNECT_MS to how
# much of that was the host-side TCP connect -- kept as the CONTROL that says
# where a slow login's time did NOT go. That connect completes at QEMU's user
# network at once (~0.1 s even for the slow logins), so a slow login's
# time goes AFTER it: the user network's SYN to the guest was discarded at a
# full accept backlog and is retried by that network's TCP (see THE CEILING
# in the header), not by the server. `-N`: no channel exists
# yet (P4b), so there is no command to run and ssh would sit logged in until
# `timeout` ended it; it is stopped as soon as its transcript says it is in
# instead, so each login costs what it takes and the flood around it stays
# short. `timeout 20` is the bound if it never gets in: generous, because
# under the flood a login's SYN toward the guest can be discarded and retried
# -- two logins of some eighty measured took 6 s, the rest ~0.2 s -- and the
# claim under test is that it gets in, not how fast. `timeout 20` is
# LOGIN_TIMEOUT. LOGIN_T0_MS and LOGIN_T1_MS are when it started and ended
# (ms since the epoch), and LOGIN_LPORT its connection's own local port (ss,
# matched by ssh's pid), or empty if it was never seen; LOGIN_CONN_MS the
# host's time ssh saw its connect complete (-1 if it never did); and
# LF_RD_T/LF_RD_V, the guest QEMU's run-delay readings (hostile_cpu_mark)
# taken through it, ten a second, with their times -- what lf_span_wait
# reads a stretch of the login against.
pw_login() {
    local pid t0 i sp
    LF_RD_T=()
    LF_RD_V=()
    LOGIN_CONN_MS=-1
    : > "$1.count"
    t0=$(date +%s%N)
    LOGIN_T0_MS=$(( t0 / 1000000 ))
    SSH_ASKPASS="$TEST_TMPDIR/askpass.sh" SSH_ASKPASS_REQUIRE=force \
    ASKPASS_PASSWORD="$PW_OK" ASKPASS_COUNT="$1.count" \
    timeout "$LOGIN_TIMEOUT" ssh -vvv -N -p "$HOST_PORT" \
        -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
        -o ConnectTimeout=15 -o PubkeyAuthentication=no \
        -o KbdInteractiveAuthentication=no \
        -o PreferredAuthentications=password \
        pwuser@127.0.0.1 > "$1" 2>&1 < /dev/null &
    pid=$!
    BG_PIDS+=("$pid")
    LOGIN_MS=-
    CONNECT_MS=-
    LOGIN_LPORT=""
    for ((i = 0; i < (LOGIN_TIMEOUT + 1) * 10; i++)); do
        LF_RD_T+=("$(( $(date +%s%N) / 1000000 ))")
        LF_RD_V+=("$(hostile_cpu_mark)")
        if [[ -z "$LOGIN_LPORT" ]]; then
            sp=$(pgrep -P "$pid" -x ssh 2>/dev/null | head -1 || true)
            if [[ -n "$sp" ]]; then
                LOGIN_LPORT=$(ss -Htnp "dport = :$HOST_PORT" 2>/dev/null \
                    | awk -v p="pid=$sp," 'index($0, p) { n = split($4, a, ":"); print a[n]; exit }' || true)
            fi
        fi
        if [[ "$CONNECT_MS" == - ]] \
            && grep -qF 'debug1: Connection established.' "$1" 2>/dev/null
        then
            CONNECT_MS=$(( ($(date +%s%N) - t0) / 1000000 ))
            LOGIN_CONN_MS=$(( LOGIN_T0_MS + CONNECT_MS ))
        fi
        if grep -q "$SUCCESS_PW_RE" "$1" 2>/dev/null; then
            LOGIN_MS=$(( ($(date +%s%N) - t0) / 1000000 ))
            break
        fi
        if ! kill -0 "$pid" 2>/dev/null; then break; fi
        sleep 0.1
    done
    kill -TERM "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
    LOGIN_T1_MS=$(( $(date +%s%N) / 1000000 ))
    LF_RD_T+=("$LOGIN_T1_MS")
    LF_RD_V+=("$(hostile_cpu_mark)")
    DUMP_LOGS+=("$1")
}

# lf_span_wait FIRST_MS LAST_MS -- "W SPAN": over the stretch of the login
# that just ended from FIRST_MS to LAST_MS (host clock), bracketed by its
# readings (LF_RD_T/LF_RD_V: the last at or before FIRST_MS, the first at or
# after LAST_MS), SPAN the bracket's ms and W the most any one guest QEMU
# thread waited for a CPU in it (run_delay_window_max_ms). The readings run
# from just after ssh was started to just after it ended, and the span can
# reach past them both ways: a first SYN aligned to a few ms before the
# first reading (no SYN precedes the login; the capture's clock is aligned
# only to within its slack), or a retransmit after ssh gave up (QEMU's user
# network keeps retrying). Then the bracket is the readings' end, and W is
# over that covered part only -- a LOWER bound for the whole span, since run
# delay only grows -- while SPAN is the TRUE span, LAST_MS - FIRST_MS, when
# it is the longer: the caller judges W against half of the time the SYNs
# really went unanswered, never against half of the part it happened to
# measure. "unmeasured" when the bracket is under a second (too short to
# judge) or its readings cannot be compared.
lf_span_wait() {
    local i n=${#LF_RD_T[@]} a=-1 b=-1 w
    for ((i = 0; i < n; i++)); do
        if (( LF_RD_T[i] <= $1 )); then a=$i; fi
        if (( b < 0 && LF_RD_T[i] >= $2 )); then b=$i; fi
    done
    if (( n > 0 && a < 0 )); then a=0; fi
    if (( n > 0 && b < 0 )); then b=$(( n - 1 )); fi
    if (( a >= 0 && b > a && LF_RD_T[b] - LF_RD_T[a] >= 1000 )) \
       && [[ -n "${LF_RD_V[a]}" && -n "${LF_RD_V[b]}" ]] \
       && w=$(run_delay_window_max_ms "${LF_RD_V[a]}" "${LF_RD_V[b]}"); then
        local covered=$(( LF_RD_T[b] - LF_RD_T[a] )) true_span=$(( $2 - $1 ))
        echo "$w $(( true_span > covered ? true_span : covered ))"
    else
        echo unmeasured
    fi
}

# lf_wire -- for the login that just ended, from the capture
# (lib/ssh-pcap-syns.py), "S A AL F L": the SYNs QEMU's user network sent
# the guest for THIS login's own connection (its LOGIN_LPORT, which that
# network keeps as the guest-side peer port) from its start, whether the
# guest ever answered one, whether the first SYN agrees with the login's
# connect time (the clock alignment's self-check), and the first and last
# SYN's times on the host's clock. Two or more SYNs and no answer is a login
# the guest's full backlog discarded on every retry; no SYN at all is one
# that never reached the guest's port. A login that got in shows its own
# answered, aligned SYN: the CONTROL that the capture sees each login, by its
# port, in its window. Read while the flood still runs, which the script's
# clock alignment needs (its header). "unmeasured" without the port, or when
# the capture cannot be read or does not reach back to the window.
lf_wire() {
    local out n a c al f l
    if [[ -n "$LOGIN_LPORT" ]] \
       && out=$(python3 "$TESTS_DIR/lib/ssh-pcap-syns.py" "$HOSTILE_NET_DUMP" \
                    "$LF_GUEST_IP" "$GUEST_PORT" "$LOGIN_LPORT" "$LOGIN_T0_MS" \
                    "$LOGIN_T1_MS" "$LOGIN_CONN_MS" now 2>/dev/null) \
       && n=$(sed -nE 's/^syns=([0-9]+) .*/\1/p' <<< "$out") \
       && a=$(sed -nE 's/.* answered=([01]) .*/\1/p' <<< "$out") \
       && c=$(sed -nE 's/.* covered=([01]) .*/\1/p' <<< "$out") \
       && al=$(sed -nE 's/.* aligned=([01]) .*/\1/p' <<< "$out") \
       && f=$(sed -nE 's/.* first_syn_ms=(-?[0-9]+) .*/\1/p' <<< "$out") \
       && l=$(sed -nE 's/.* last_syn_ms=(-?[0-9]+) .*/\1/p' <<< "$out") \
       && [[ "$n" =~ ^[0-9]+$ && "$a" =~ ^[01]$ && "$c" == 1 && "$al" =~ ^[01]$ ]] \
       && [[ "$f" =~ ^-?[0-9]+$ && "$l" =~ ^-?[0-9]+$ ]]; then
        echo "$n $a $al $f $l"
    else
        echo unmeasured
    fi
}

# lf_starved W SPAN -- the excuse's starvation clause: one thread waited W
# ms of a SPAN ms stretch, at least 1/LF_STARVE_DIV of it. Both measured.
lf_starved() {
    [[ "$1" =~ ^[0-9]+$ && "$2" =~ ^[0-9]+$ ]] && (( $1 * LF_STARVE_DIV >= $2 ))
}

# The starvation clause against fixed readings, before anything is judged by
# it: a clause that excused everything (or nothing) would only show under
# load. Three threads, readings at 0, 1000, 2000, 4000 and 5000 ms; thread
# 13 alone waits 800 ms by 2000 and 1600 by 4000, the others 900 each.
#   - a span 1000..4000 (two SYNs, exactly two) is bracketed 1000..4000:
#     1600 of 3000 -- more than half, so it excuses; at 1499 it does not;
#     the SUM over the bracket, 3400, would excuse anything;
#   - a first SYN 23 ms BEFORE the first reading -- what a real lost login
#     read (2026-11-14: first SYN 23-57 ms before the readings began, every
#     span then "unmeasured") -- is measured from the first reading but
#     judged against the true span: 1600 of 4023, not excused;
#   - a last retransmit 800 ms after the readings end (the reporter counts
#     SYNs at most 1 s past the login's end) is measured to the last reading
#     and judged against the true span: 1600 of 4800, not excused;
#   - a bracket whose reading cannot be read is unmeasured, and so is one
#     under a second (two readings 500 ms apart): too short to judge.
lf_selfcheck() {
    local got1 got2 got3 got4 got5 got6
    LF_RD_T=(1794000000000 1794000001000 1794000002000 1794000004000 1794000005000)
    LF_RD_V=($'11 0\n12 0\n13 0' $'11 0\n12 0\n13 0' $'11 400000000\n12 400000000\n13 800000000'
             $'11 900000000\n12 900000000\n13 1600000000' $'11 900000000\n12 900000000\n13 1600000000')
    got1=$(lf_span_wait 1794000001000 1794000004000)
    got2=$(lf_span_wait 1793999999977 1794000004000)
    got4=$(lf_span_wait 1794000001000 1794000005800)
    LF_RD_V[3]=$'11 900000000\n12 900000000\n13 1499000000'
    got3=$(lf_span_wait 1794000001000 1794000004000)
    LF_RD_V[0]=""
    got5=$(lf_span_wait 1793999999977 1794000004000)
    LF_RD_T=(1794000001000 1794000001500)
    LF_RD_V=($'11 0' $'11 400000000')
    got6=$(lf_span_wait 1794000001000 1794000001500)
    LF_RD_T=()
    LF_RD_V=()
    if [[ "$got1" != "1600 3000" || "$got2" != "1600 4023" || "$got3" != "1499 3000" \
          || "$got4" != "1600 4800" || "$got5" != unmeasured || "$got6" != unmeasured ]] \
       || ! lf_starved 1600 3000 || lf_starved 1499 3000 || lf_starved 1600 4023 \
       || lf_starved 1600 4800 || lf_starved "" 3000 || lf_starved 1600 ""; then
        echo "FAIL: the starvation clause misjudges its fixed cases (spans read '$got1', '$got2', '$got3', '$got4', '$got5', '$got6';"
        echo "      want '1600 3000', '1600 4023', '1499 3000', '1600 4800', 'unmeasured', 'unmeasured';"
        echo "      1600 of 3000 excuses; 1499 of 3000, 1600 of 4023 and 1600 of 4800 do not)"
        exit 1
    fi
}
lf_selfcheck

EVICT_WHY=': past MaxStartups, key exchange unfinished'

# --- live-flood --------------------------------------------------------------
if wants live-flood; then
    if [[ "$HAVE_SSH" -eq 0 ]]; then
        echo "SKIP: live-flood needs ssh(1)"
    else
        LF_OUT="$TEST_TMPDIR/live-flood.out"
        LF_ERR="$TEST_TMPDIR/live-flood.err"
        python3 "$PROBE" churn 127.0.0.1 "$HOST_PORT" --count "$FLOOD_WIDTH" \
            --hold "$FLOOD_HOLD" --duration "$FLOOD_DURATION" > "$LF_OUT" 2> "$LF_ERR" &
        LF_PID=$!
        BG_PIDS+=("$LF_PID")
        wait_line "$LF_ERR" 'churn: started' 30 || true
        # The flood is PRESSING admission once the server has evicted: from
        # then on it holds max_startups unauthenticated connections and every
        # arrival displaces one. Logging in before that would test an idle
        # server. The raw log, as test_wait_for reads it: this is sampled
        # mid-scenario.
        lf_pressed=0
        for ((i = 0; i < 200; i++)); do
            if [[ "$(raw_count 'Evicted connection')" -ge 1 ]]; then
                lf_pressed=1
                break
            fi
            sleep 0.1
        done
        test_clean_log
        lf_ev0=$(audit_text_count 'Evicted connection' "$EVICT_WHY")
        # The client that makes the victim clock DETERMINISTIC: one that has
        # the server's KEX_ECDH_REPLY and then waits, as ssh(1) does while its
        # user answers the host-key prompt -- the server holds it in
        # ST_NEWKEYS. Ranked by age alone it would be evicted within about
        # max_startups arrivals (a fraction of a second at this rate); ranked
        # by progress, no silent peer can displace it. The logins below only
        # expose that clock for their own ~0.2 s key exchange, which is why
        # they alone lost to it only some of the time.
        LF_PROMPT="$TEST_TMPDIR/live-flood-prompt.out"
        python3 "$PEER" kexwait 127.0.0.1 "$HOST_PORT" --stage reply \
            --hold "$PROMPT_HOLD" > "$LF_PROMPT" 2>&1 &
        LF_PROMPT_PID=$!
        BG_PIDS+=("$LF_PROMPT_PID")
        # A login that did not get in either REACHED the server -- it read
        # the server's identification line, which AxlSsh sends the moment it
        # accepts -- and was lost to admission, which is what this test
        # grades; or it never did: ssh(1) ends "Connection timed out during
        # banner exchange" with no identification line, its SYN discarded at
        # the guest's full accept backlog every time QEMU's user network
        # retried it (THE CEILING above). Measured 2026-11-09..14 at -j24,
        # every lost login was the second kind, at 23-30 connections a second
        # -- under the unloaded ceiling: a starved guest drains its backlog
        # slower, so the ceiling falls with the load.
        #
        # Discards happen in passing runs too (the flood presses the ceiling
        # by design; a 7 s login is a SYN that lost a round and won a
        # retry), so the evidence that excuses a lost login is read over
        # THAT login's own window, from its start to its end:
        #   - on the wire, ITS OWN connection (its source port, lf_wire)
        #     drew two or more SYNs and no SYN-ACK: its SYNs reached the
        #     guest and went unanswered. A login that never reached the
        #     guest's port at all (a refused or misdirected connect) has none,
        #     and is not excused;
        #     Its first SYN must agree with its connect time, or the capture's
        #     clock alignment is unproven and nothing is read from it;
        #   - the firmware discarded SYNs at a full backlog at least twice
        #     (QEMU's user network retries a discarded SYN, so a login lost
        #     this way is several discards; hostile_fw_backlog_full),
        #   - the server evicted at least once (its accept path ran, and was
        #     admitting arrivals, while this login could not get in),
        #   - and from its first SYN to its last retransmit, one guest QEMU
        #     thread waited for a CPU for at least 1/LF_STARVE_DIV of that
        #     stretch (lf_span_wait; LF_STARVE_DIV says why half).
        # At most ONE login is excused (UNJUDGED); a second lost login, a
        # login the server answered and then lost, or one without all of
        # these FAILs. A booted X64 guest has no firmware log (its
        # debugcon costs a VM exit per byte, during the very flood whose
        # drain is measured), so a login it loses is never excused.
        #
        # ssh(1)'s own words for a login that never reached the server
        # (OpenSSH 9.9p1, the transcripts of the runs above; its lines end
        # CRLF): connected at QEMU's user network, then nothing from the
        # guest until its ConnectTimeout. Any other ending -- a refused
        # connect, a reset, a close -- is not this, and is not excused.
        lf_never_served() {
            grep -qxE $'Connection timed out during banner exchange\r?' "$1" \
                && ! grep -q 'Remote protocol version' "$1"
        }
        lf_ok=0
        lf_ms=""
        lf_excusable=0
        lf_lost_detail=""
        lf_wire_seen=0
        lf_wire_read=0
        for ((n = 1; n <= LOGINS; n++)); do
            sleep "$LOGIN_GAP"
            lf_mark=$(hostile_cpu_mark)
            lf_fw0=$(hostile_fw_backlog_full)
            lf_evc0=$(raw_count 'Evicted connection')
            pw_login "$TEST_TMPDIR/ssh-live-flood-$n.log"
            lf_ms+="${lf_ms:+,}$LOGIN_MS/$CONNECT_MS"
            # The windows' own readings first: the capture's parse below
            # must not fall inside them.
            lf_wait=$(hostile_cpu_wait_ms "$lf_mark")
            lf_fw1=$(hostile_fw_backlog_full)
            lf_evd=$(( $(raw_count 'Evicted connection') - lf_evc0 ))
            read -r lf_syns lf_ans lf_al lf_sf lf_sl <<< "$(lf_wire)"
            if [[ "$lf_syns" != unmeasured ]]; then
                lf_wire_read=$((lf_wire_read + 1))
            fi
            if [[ "$LOGIN_MS" != - ]]; then
                lf_ok=$((lf_ok + 1))
                if [[ "$lf_ans" == 1 && "$lf_al" == 1 ]]; then
                    lf_wire_seen=$((lf_wire_seen + 1))
                fi
                continue
            fi
            lf_disc=unmeasured
            if [[ "$lf_fw0" =~ ^[0-9]+$ && "$lf_fw1" =~ ^[0-9]+$ ]]; then
                lf_disc=$(( lf_fw1 - lf_fw0 ))
            fi
            lf_served=served
            lf_never_served "$TEST_TMPDIR/ssh-live-flood-$n.log" && lf_served="never served"
            # Starvation over the login's OWN unanswered stretch, from its
            # first SYN to its last retransmit (lf_span_wait).
            lf_sw=unmeasured
            lf_span=""
            if [[ "$lf_syns" =~ ^[0-9]+$ && "$lf_syns" -ge 2 && "$lf_al" == 1 ]]; then
                read -r lf_sw lf_span <<< "$(lf_span_wait "$lf_sf" "$lf_sl")"
            fi
            lf_lost_detail+="${lf_lost_detail:+; }login $n $lf_served, port ${LOGIN_LPORT:-unseen}: $lf_syns SYN(s) to the guest${lf_ans:+, answered $lf_ans, aligned $lf_al}, QEMU's most-delayed thread waited $lf_sw ms of the ${lf_span:-?} ms from its first SYN to its last, $lf_disc SYN(s) discarded, $lf_evd eviction(s), QEMU waited $lf_wait ms in its window"
            if [[ "$lf_served" == "never served" && "$lf_syns" =~ ^[0-9]+$ && "$lf_syns" -ge 2 \
                  && "$lf_ans" == 0 && "$lf_al" == 1 \
                  && "$lf_disc" =~ ^[0-9]+$ && "$lf_disc" -ge 2 && "$lf_evd" -ge 1 \
                  ]] && lf_starved "$lf_sw" "$lf_span"; then
                lf_excusable=$((lf_excusable + 1))
            fi
        done
        LF_PROMPT_RC=0
        wait "$LF_PROMPT_PID" || LF_PROMPT_RC=$?
        # Still flooding when the last login and the prompt ended?
        lf_alive=0
        if kill -0 "$LF_PID" 2>/dev/null; then lf_alive=1; fi
        kill -TERM "$LF_PID" 2>/dev/null || true
        wait "$LF_PID" || true
        test_clean_log
        lf_acc=$(grep -caxE "[0-9:.]+ \[INFO\]  ssh: Accepted password for pwuser from ${HOST_AS_SEEN//./\\.} port [0-9]+" \
            "$TEST_CLEAN_LOG" || true)
        lf_ev=$(( $(audit_text_count 'Evicted connection' "$EVICT_WHY") - lf_ev0 ))
        echo "  live-flood: $(cat "$LF_OUT" 2>/dev/null); guest evictions" \
             "$lf_ev0 before the logins, $lf_ev during them; logins in" \
             "$lf_ok/$LOGINS (ms, login/connect: $lf_ms)${lf_lost_detail:+ [$lf_lost_detail]};" \
             "Accepted lines $lf_acc; host-key-prompt client" \
             "'$(tr '\n' '|' < "$LF_PROMPT")' rc=$LF_PROMPT_RC"

        check "live-flood PRECONDITION: the flood started" \
            grep -qxF 'churn: started' "$LF_ERR"
        check "live-flood PRECONDITION: the flood reached the cap before the logins" \
            test "$lf_pressed" = 1
        check "live-flood PRECONDITION: the flood outlasted every login" \
            test "$lf_alive" = 1
        check "live-flood CONTROL: the server kept evicting while the logins ran" \
            test "${lf_ev:-0}" -ge "$LOGINS"
        check "live-flood CONTROL: the capture shows the guest answering each login that got in, on that login's own port, its first SYN aligned with its connect ($lf_wire_seen of $lf_ok; $lf_wire_read of $LOGINS read)" \
            test "$lf_wire_seen" = "$lf_ok" -a "$lf_ok" -ge 1
        check "live-flood CONTROL: no penalty activated (the exemption held)" \
            test "$(guest_count 'activating penalty')" = 0
        # UNJUDGED only for ONE lost login, with its own window's evidence
        # (above); anything else lost FAILs.
        lf_why=""
        if [[ $(( LOGINS - lf_ok )) -eq 1 && "$lf_excusable" -eq 1 ]]; then
            lf_why="$lf_lost_detail (limit $AXL_STARVE_MAX_MS ms)"
        fi
        HOSTILE_UNJUDGED_WHY="resting on a login reaching a guest whose full accept backlog discarded it while starved of CPU -- load, not a verdict"
        judge "$lf_why" "live-flood: every password login got in during the flood ($lf_ok of $LOGINS${lf_lost_detail:+; $lf_lost_detail})" \
            test "$lf_ok" = "$LOGINS"
        check "live-flood: one INFO Accepted password line per login that got in ($lf_ok)" \
            test "${lf_acc:-0}" = "$lf_ok"
        check "live-flood: the server still answers once the flood has stopped" \
            python3 "$PROBE" alive 127.0.0.1 "$HOST_PORT"
        check "live-flood: a client held at the host-key prompt was never evicted" \
            peer_is "$LF_PROMPT_RC" 0 "$LF_PROMPT" 'peer: host key verified' \
            'peer: held rx=0'
    fi
fi

hostile_finish
