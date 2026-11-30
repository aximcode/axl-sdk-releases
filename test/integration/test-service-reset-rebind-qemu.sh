#!/bin/bash
# test-meta: arch=both needs= est=45 local-only=0 builds=svc-reset-rebind guest=standard
# test-service-reset-rebind-qemu.sh -- a resident service frees its HTTP
# server with AXL_TEARDOWN_RESET while its loop runs and keep-alive clients
# are connected, and rebinds the port at once.
#
# The topology of test-service-reload-qemu.sh, without the reload: the
# service (test/integration/svc-reset-rebind.c) runs in driver mode, where
# axl_loop_is_running() stays true. The host holds 4 keep-alive clients, then
# GET /arm; on its next heartbeat tick the service frees the server -- the
# listener first, then the 4 live connections and /arm's own -- and starts a
# new one on :8080 in the same callback.
#
# That rebind is what an abortive connection close owes AxlHttpServer: it
# finalizes before it returns. A close that deferred onto the still-running
# loop (6c2f5995, reverted in 38585974) leaves the connections' EFI_TCP4
# children holding the port after the listener's sweep has run, and the
# rebind fails. Asserted: the rebind succeeds, every keep-alive client is
# reset, the rebound server answers, the service's 100 ms heartbeat never
# went 300 ms without a tick, and the driver's unload reports no leak.
#
# The rebind is the regression check (sabotaged with 6c2f5995's deferral it
# fails with rc=-1). The heartbeat bound guards a FUTURE slow abortive close,
# so it carries the qloop witness: a run whose only failure is that bound,
# missed while the guest's QEMU waited over AXL_STARVE_MAX_MS for a CPU,
# exits 77 UNJUDGED. The Shell stops the service after a fixed 25 s; the host
# work takes a few seconds and every wait in keepalive-reset.py is bounded.
#
# Usage: ./test/integration/test-service-reset-rebind-qemu.sh [--arch X64|AARCH64]

export TEST_SKIP_RATCHET=1
source "$(dirname "$0")/common-test.sh"

test_parse_args "$@"
test_setup

HOST_PORT=$(test_port 0)
GUEST_PORT=8080
CLIENTS=4
MAX_GAP_MS=300

declare -A _NATIVE_ARCH_MAP=([X64]=x64 [AARCH64]=aa64)
_native_arch="${_NATIVE_ARCH_MAP[$TEST_ARCH]:-x64}"
TEST_BUILD_DIR="$(test_build_dir)"

"$PROJECT_DIR/scripts/axl-build.sh" ARCH="$_native_arch" all svc-reset-rebind 2>&1 | tail -2

test_add_efi "$TEST_BUILD_DIR/svc_reset_rebind.efi"

# The startup commands live in test-service-reset-rebind-qemu.nsh.
test_use_nsh

test_build_image

echo "=== service frees with RESET under live connections, then rebinds ($TEST_ARCH) ==="

test_build_qemu_cmd
test_add_port_forward "$HOST_PORT" "$GUEST_PORT"
test_run_background

PASS=0
FAIL=0
STARVED_MISS=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL + 1)); }

if ! test_wait_boot "RRB: SETUP on :8080" 60; then
    echo "FAIL: the service did not come up within ${TEST_WAITED_S}s"
    test_clean_log; echo "--- Serial ---"; tail -40 "$TEST_CLEAN_LOG"
    exit 1
fi

QPID=$(test_guest_qemu_pid) && QPID=$(qemu_guest_pid "$QPID") || QPID=""
W0=""
[[ -n "$QPID" ]] && { W0=$(thread_run_delays "$QPID") || W0=""; }

OUT=$(python3 "$PROJECT_DIR/test/integration/keepalive-reset.py" "$HOST_PORT" "$CLIENTS" 2>&1 || true)
echo "$OUT" | sed 's/^/    /'
# The witness covers the host's work -- the free and rebind among it -- not
# the whole heartbeat: the guest powers off right after the Shell stops the
# service, so a reading taken after that has no QEMU to read.
WAIT=""
if [[ -n "$W0" ]] && W1=$(thread_run_delays "$QPID"); then
    WAIT=$(run_delay_window_ms "$W0" "$W1") || WAIT=""
fi

grep -Fxq "KEEPALIVE: $CLIENTS/$CLIENTS served" <<< "$OUT" \
    && pass "$CLIENTS keep-alive clients served and held open" \
    || fail "keep-alive clients"
grep -Fxq "ARM: HTTP/1.1 200 OK" <<< "$OUT" \
    && pass "GET /arm answered" || fail "GET /arm"
grep -Fxq "CLOSED: $CLIENTS/$CLIENTS closed by the server" <<< "$OUT" \
    && pass "every keep-alive client was torn down by the free" \
    || fail "keep-alive clients still open after the free"
grep -Fxq "AFTER: HTTP/1.1 200 OK" <<< "$OUT" \
    && pass "the rebound server answers on :8080" \
    || fail "the rebound server does not answer"

if ! test_wait_for "RRB: TEARDOWN" 40; then
    fail "the service was never stopped"
fi
# The driver's verdict follows its teardown; let the script finish.
for _ in $(seq 1 20); do
    test_guest_running || break
    sleep 1
done
test_clean_log

REBIND=$(grep -aoE '^RRB: rebind rc=-?[0-9]+' "$TEST_CLEAN_LOG" | head -1 || true)
[[ "$REBIND" == "RRB: rebind rc=0" ]] \
    && pass "the free released :8080 for an immediate rebind inside the running loop ($(grep -a '^RRB: rebind' "$TEST_CLEAN_LOG" | head -1))" \
    || fail "rebind inside the running loop ('$REBIND')"

GAPLINE=$(grep -aE '^RRB: max tick gap [0-9]+ ms over [0-9]+ ticks$' "$TEST_CLEAN_LOG" | head -1 || true)
GAP=$(awk '{ print $5 }' <<< "$GAPLINE")
TICKS=$(awk '{ print $8 }' <<< "$GAPLINE")
if [[ "$GAP" =~ ^[0-9]+$ && "$TICKS" =~ ^[0-9]+$ ]]; then
    echo "    max tick gap ${GAP} ms over ${TICKS} ticks, $( [[ -n "$WAIT" ]] && echo "cpu_wait_ms=$WAIT" || echo "cpu_wait=unmeasured")"
    if (( TICKS >= 50 && GAP < MAX_GAP_MS )); then
        pass "the heartbeat never stalled (max gap ${GAP} ms < ${MAX_GAP_MS} ms, ${TICKS} ticks)"
    else
        fail "heartbeat: max gap ${GAP} ms over ${TICKS} ticks (bound ${MAX_GAP_MS} ms, >= 50 ticks)"
        (( TICKS >= 50 )) && [[ "$WAIT" =~ ^[0-9]+$ ]] && (( WAIT > AXL_STARVE_MAX_MS )) \
            && STARVED_MISS=1
    fi
else
    fail "no heartbeat report in the log"
fi

test_check_leaks && pass "no leaks at teardown (the driver's unload verdict included)" || fail "leak gate"

echo ""
printf "service reset + rebind: %d passed, %d failed (%s)\n" "$PASS" "$FAIL" "$TEST_ARCH"
if [[ $FAIL -gt 0 ]]; then
    echo ""; echo "--- Serial ---"; tail -50 "$TEST_CLEAN_LOG"
fi

if (( FAIL > 0 && FAIL == STARVED_MISS )); then
    echo "UNJUDGED: the heartbeat bound missed while the guest's QEMU waited over $AXL_STARVE_MAX_MS ms for a CPU -- load, not a verdict"
    exit 77
fi
[[ $FAIL -eq 0 && $PASS -eq 7 ]] && exit 0 || exit 1
