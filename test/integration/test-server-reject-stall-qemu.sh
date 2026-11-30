#!/bin/bash
# test-meta: arch=both needs= est=90 local-only=0 guest=standard
# test-server-reject-stall-qemu.sh -- a FULL server rejects new connections
# without stalling its own loop (AxlHttpServer and Axl9pServer).
#
# A server at its connection cap closes each new arrival from inside its
# accept callback. An accepted child has no loop of its own until its first
# recv_async, so a GRACEFUL close there cannot be deferred: it waits inline
# for the FIN exchange (up to 500 ms for a peer that ACKs our FIN and holds
# its end open, 3 s for one that never ACKs) and the loop dispatches nothing
# meanwhile. Twenty such peers were seconds of a dead loop. The rejection is
# a RESET now: nothing was ever sent on the socket, so the RST loses nothing.
#
# One boot, five runs of AxlTestNet.efi serve-reject-stall: `http` (max_conns
# 2), `9p` (the fixed pool of 8), then the three recvfail runs below. Each
# prints a guest-clock "TICK <ms>" from a REPEATING 100 ms timer;
# reject-flood.py fills the slots, opens 20 connections that hold without
# sending, frees the slots and asks the server something, then ends the
# window with GET /quit on the control port :8081.
# Asserted per protocol: the largest gap between consecutive ticks (counting
# up to WINDOW-END) is under 300 ms, the window really spanned the flood, the
# server answered afterwards, and -- for the whole boot -- no leak, and, from
# a capture of the guest's NIC, how the guest ended every connection to the
# server: each refused one with a RST, each answered one with a FIN before
# any RST. The capture is the timing-free half: it sees the rule's RST even when
# load leaves the gap bound UNJUDGED, and it sees a server that resets
# connections that DID receive, which no gap can.
#
# The gap bound is a timing bound, so it carries the qloop witness: how long
# the guest's QEMU waited for a host CPU over the flood (thread_run_delays,
# AXL_STARVE_MAX_MS). A run whose ONLY failures are gap misses in windows
# that waited over the limit exits 77 with an UNJUDGED line -- load, not a
# verdict. The stall this catches is >= 500 ms per rejected arrival.
#
# Three more runs, http-recvfail, 9p-recvfail and https-recvfail (the HTTP
# server over TLS, where the first arm is the handshake's -- that site
# already reset, so this run guards its move onto reset_connection's rule
# rather than reproducing a stall) take the other way a server closes a
# connection that has never received: the servers have
# slots to spare, but each accepted connection's FIRST receive arm fails (the
# "recv-arm-fail" test point, which refuses only a loop-less socket's arm).
# The server resets that connection from its accept callback; a graceful
# close there waits inline exactly as the rejection did. reject-flood.py
# opens no holders and the same 20 connect-and-hold peers, then asks; the
# guest prints how many arms the point refused, which must be exactly the 20.
# Every run's host waits until the guest has closed all 20 flood connections
# before it goes on: the guest accepts them over seconds (a short backlog,
# slirp retrying the SYNs it dropped), and one still in flight when a run
# ended reached the next run's server -- where, in a recvfail run, it took a
# refusal meant for that run's flood.
#
# Usage: ./test/integration/test-server-reject-stall-qemu.sh [--arch X64|AARCH64]

export TEST_SKIP_RATCHET=1

source "$(dirname "$0")/common-test.sh"

test_parse_args "$@"
test_setup

HOST_PORT=$(test_port 0)
HOST_CTL_PORT=$(test_port 1)
GUEST_PORT=8080
GUEST_CTL_PORT=8081
GUEST_IP=10.0.2.15
PCAP="$TEST_TMPDIR/reject-stall.pcap"
# How the guest ended the connections to :8080 over the whole boot, from the
# wire (lib/close-kinds.py). answered: the 5 answers (GET /plain three times,
# Tversion twice), each ended with a FIN before any RST -- a connection that
# DID receive closes gracefully. reset_on_arrival: the 5 floods of 20, each reset
# with nothing exchanged -- refused for want of a slot, or reset by the
# never-armed rule. quiet_fin: the 2 + 8 holders, which hang up first.
WANT_CLOSE_KINDS="answered=5 answered_clean=5 reset_on_arrival=100 quiet_fin=10 other=0"
FLOOD_N=20
MAX_GAP_MS=300
# The flood alone holds the window open for reject-flood.py's 1 + 3 + 1 s.
MIN_WINDOW_MS=4000

declare -A _NATIVE_ARCH_MAP=([X64]=x64 [AARCH64]=aa64)
_native_arch="${_NATIVE_ARCH_MAP[$TEST_ARCH]:-x64}"
TEST_BUILD_DIR="$(test_build_dir)"

"$PROJECT_DIR/scripts/axl-build.sh" ARCH="$_native_arch" all tests 2>&1 | tail -2

test_add_efi "$TEST_BUILD_DIR/AxlTestNet.efi"

# The startup commands live in test-server-reject-stall-qemu.nsh.
test_use_nsh

test_build_image

echo "=== full-server rejection does not stall the loop ($TEST_ARCH) ==="

test_build_qemu_cmd
test_add_port_forward "$HOST_PORT" "$GUEST_PORT" "$HOST_CTL_PORT" "$GUEST_CTL_PORT"
rm -f "$PCAP"
test_add_net_dump "$PCAP"
test_run_background

PASS=0
FAIL=0
STARVED_MISS=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL + 1)); }

# gap_report PROTO -- "<max gap ms> <ticks> <window ms>" over the ticks from
# PROTO's READY to its WINDOW-END (the end counts as a tick: a heartbeat that
# stopped for good is a gap). Empty when the window is not in the log.
gap_report() {
    awk -v p="$1" '
        $0 == "REJECT-STALL-READY " p { on = 1; n = 0; max = 0; next }
        !on { next }
        $1 == "TICK" || ($1 == "WINDOW-END" && $2 == p) {
            t = ($1 == "TICK") ? $2 : $3
            if (t !~ /^[0-9]+$/) { next }
            if (n == 0) { first = t }
            else if (t - last > max) { max = t - last }
            last = t; n++
            if ($1 == "WINDOW-END") { printf "%d %d %d\n", max, n, t - first; exit }
        }
    ' "$TEST_CLEAN_LOG"
}

# run_proto PROTO HOLDERS EXPECTED_ANSWER
run_proto() {
    local proto="$1" holders="$2" want="$3" out report gap ticks span
    local qpid w0="" w1="" wait=""
    if ! test_wait_boot "REJECT-STALL-READY $proto" 60; then
        fail "$proto: server never reached READY within ${TEST_WAITED_S}s"
        return
    fi
    qpid=$(test_guest_qemu_pid) && qpid=$(qemu_guest_pid "$qpid") || qpid=""
    [[ -n "$qpid" ]] && { w0=$(thread_run_delays "$qpid") || w0=""; }
    out=$(python3 "$PROJECT_DIR/test/integration/reject-flood.py" \
              "$proto" "$HOST_PORT" "$HOST_CTL_PORT" "$holders" "$FLOOD_N" 2>&1 || true)
    if [[ -n "$w0" ]] && w1=$(thread_run_delays "$qpid"); then
        wait=$(run_delay_window_ms "$w0" "$w1") || wait=""
    fi
    echo "$out" | sed 's/^/    /'
    grep -Fxq "holders opened: $holders/$holders" <<< "$out" \
        && grep -Fxq "flood opened: $FLOOD_N/$FLOOD_N" <<< "$out" \
        && grep -Fxq "flood closed by the server: $FLOOD_N/$FLOOD_N" <<< "$out" \
        && pass "$proto: $holders slot holders and $FLOOD_N flood connections opened, all $FLOOD_N closed by the server" \
        || fail "$proto: the host could not open every connection, or the server did not close every flood connection"
    grep -Fxq "ANSWER: $want" <<< "$out" \
        && pass "$proto: the server still answers after the flood ($want)" \
        || fail "$proto: no answer after the flood (want '$want')"
    grep -Fxq "QUIT: HTTP/1.1 200 OK" <<< "$out" \
        || fail "$proto: the control port did not take /quit"

    if ! test_wait_for "REJECT-STALL-DONE $proto rc=" 60; then
        fail "$proto: the run never finished"
        return
    fi
    test_clean_log
    report=$(gap_report "$proto")
    read -r gap ticks span <<< "${report:-x x x}"
    if [[ ! "$gap" =~ ^[0-9]+$ ]]; then
        fail "$proto: no tick window in the log"
        return
    fi
    echo "    $proto: max tick gap ${gap} ms over ${ticks} ticks, window ${span} ms, $( [[ -n "$wait" ]] && echo "cpu_wait_ms=$wait" || echo "cpu_wait=unmeasured")"
    (( span >= MIN_WINDOW_MS && ticks >= 10 )) \
        && pass "$proto: the tick window spans the flood (${span} ms, ${ticks} ticks)" \
        || fail "$proto: the tick window is too short to cover the flood (${span} ms, ${ticks} ticks)"
    if (( gap < MAX_GAP_MS )); then
        pass "$proto: the loop never stalled (max tick gap ${gap} ms < ${MAX_GAP_MS} ms)"
    else
        fail "$proto: the loop stalled for ${gap} ms (bound ${MAX_GAP_MS} ms)"
        [[ "$wait" =~ ^[0-9]+$ ]] && (( wait > AXL_STARVE_MAX_MS )) \
            && STARVED_MISS=$((STARVED_MISS + 1))
    fi
    grep -Fxq "REJECT-STALL-DONE $proto rc=0" "$TEST_CLEAN_LOG" \
        || fail "$proto: the guest mode failed ($(grep -a "REJECT-STALL-DONE $proto" "$TEST_CLEAN_LOG" | head -1))"
    if [[ "$proto" == *-recvfail ]]; then
        grep -Fxq "RECV-ARM-FAILS $proto $FLOOD_N" "$TEST_CLEAN_LOG" \
            && pass "$proto: the first receive of each of the $FLOOD_N flood connections failed" \
            || fail "$proto: the injected arm failures did not land on the flood ($(grep -a "RECV-ARM-FAILS $proto" "$TEST_CLEAN_LOG" | head -1))"
    fi
}

run_proto http 2 "HTTP/1.1 200 OK"
run_proto 9p 8 "type=101 version=9P2000.L"
run_proto http-recvfail 0 "HTTP/1.1 200 OK"
run_proto 9p-recvfail 0 "type=101 version=9P2000.L"
run_proto https-recvfail 0 "HTTP/1.1 200 OK"

# Both images have exited; let the script finish so every verdict is logged.
for _ in $(seq 1 30); do
    test_guest_running || break
    sleep 1
done
test_clean_log
test_check_leaks && pass "no leaks at teardown" || fail "leak gate"

KINDS=$(python3 "$PROJECT_DIR/test/integration/lib/close-kinds.py" "$PCAP" "$GUEST_IP" "$GUEST_PORT" 2>&1) \
    || KINDS="close-kinds.py could not read the capture: $KINDS"
echo "    wire: $KINDS"
[[ "$KINDS" == "$WANT_CLOSE_KINDS" ]] \
    && pass "every answered connection ended with a FIN first, every refused one with a RST" \
    || fail "connection closes on the wire: got '$KINDS', want '$WANT_CLOSE_KINDS'"

echo ""
printf "full-server rejection: %d passed, %d failed (%s)\n" "$PASS" "$FAIL" "$TEST_ARCH"
if [[ $FAIL -gt 0 ]]; then
    echo ""; echo "--- Serial ---"; grep -av '^TICK ' "$TEST_CLEAN_LOG" | tail -60
fi

if (( FAIL > 0 && FAIL == STARVED_MISS )); then
    echo "UNJUDGED: $FAIL tick-gap miss(es), each while the guest's QEMU waited over $AXL_STARVE_MAX_MS ms for a CPU -- load, not a verdict"
    exit 77
fi
[[ $FAIL -eq 0 && $PASS -eq 25 ]] && exit 0 || exit 1
