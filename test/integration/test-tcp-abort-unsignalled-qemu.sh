#!/bin/bash
# test-meta: arch=both needs= est=30 local-only=0 guest=standard
# test-tcp-abort-unsignalled-qemu.sh -- an abortive close finalizes at once,
# and a firmware that never completes its close token costs a LOGGED leak,
# not a use-after-free and not a stall.
#
# axl_tcp_close(AXL_TEARDOWN_RESET) does not wait for its close token: EDK2
# completes an abortive Close() inside the call, and the release that follows
# completes a still-parked token per the UEFI spec. finalize_close_ctx checks
# the token after that release; if it is still pending the firmware may still
# write to it, so the close context is abandoned to the firmware and logged.
# OVMF never gets there, so AxlTestNet.efi serve-abort-unsignalled arms the
# "abort-unsignalled" test point, which makes an abortive close's token read
# as pending.
#
# The host (keepalive-reset.py) holds 2 keep-alive clients and asks GET /arm;
# the guest then frees its server with RESET from a loop callback -- both live
# connections take the branch -- and rebinds :8080 at once. Asserted: the
# rebind succeeds and serves, both clients were reset, the free took under
# 300 ms (the free's bound, read with the qloop CPU-wait witness), the leak
# line appears exactly once per connection with its exact text, and the leak
# gate is clean: the abandoned contexts are the firmware's, not this image's.
#
# Usage: ./test/integration/test-tcp-abort-unsignalled-qemu.sh [--arch X64|AARCH64]

export TEST_SKIP_RATCHET=1
source "$(dirname "$0")/common-test.sh"

test_parse_args "$@"
test_setup

HOST_PORT=$(test_port 0)
GUEST_PORT=8080
CLIENTS=2
MAX_FREE_MS=300
LEAK_LINE='[ERROR] tcp: close: the firmware never completed the close token after releasing the socket; abandoning its context to the firmware'

declare -A _NATIVE_ARCH_MAP=([X64]=x64 [AARCH64]=aa64)
_native_arch="${_NATIVE_ARCH_MAP[$TEST_ARCH]:-x64}"
TEST_BUILD_DIR="$(test_build_dir)"

"$PROJECT_DIR/scripts/axl-build.sh" ARCH="$_native_arch" all tests 2>&1 | tail -2

test_add_efi "$TEST_BUILD_DIR/AxlTestNet.efi"

# The startup commands live in test-tcp-abort-unsignalled-qemu.nsh.
test_use_nsh

test_build_image

echo "=== abortive close with a close token the firmware never completes ($TEST_ARCH) ==="

test_build_qemu_cmd
test_add_port_forward "$HOST_PORT" "$GUEST_PORT"
test_run_background

PASS=0
FAIL=0
STARVED_MISS=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL + 1)); }

if ! test_wait_boot "ABORT-UNSIG: READY" 60; then
    echo "FAIL: the server did not come up within ${TEST_WAITED_S}s"
    test_clean_log; echo "--- Serial ---"; tail -40 "$TEST_CLEAN_LOG"
    exit 1
fi

QPID=$(test_guest_qemu_pid) && QPID=$(qemu_guest_pid "$QPID") || QPID=""
W0=""
[[ -n "$QPID" ]] && { W0=$(thread_run_delays "$QPID") || W0=""; }
OUT=$(python3 "$PROJECT_DIR/test/integration/keepalive-reset.py" "$HOST_PORT" "$CLIENTS" --quit 2>&1 || true)
WAIT=""
if [[ -n "$W0" ]] && W1=$(thread_run_delays "$QPID"); then
    WAIT=$(run_delay_window_ms "$W0" "$W1") || WAIT=""
fi
echo "$OUT" | sed 's/^/    /'

grep -Fxq "KEEPALIVE: $CLIENTS/$CLIENTS served" <<< "$OUT" \
    && pass "$CLIENTS keep-alive clients served and held open" \
    || fail "keep-alive clients"
grep -Fxq "CLOSED: $CLIENTS/$CLIENTS closed by the server" <<< "$OUT" \
    && pass "both keep-alive clients were reset by the free" \
    || fail "keep-alive clients still open after the free"
grep -Fxq "AFTER: HTTP/1.1 200 OK" <<< "$OUT" \
    && pass "the rebound server answers on :8080" \
    || fail "the rebound server does not answer"
grep -Fxq "ARM: HTTP/1.1 200 OK" <<< "$OUT" || fail "GET /arm"
grep -Fxq "QUIT: HTTP/1.1 200 OK" <<< "$OUT" || fail "GET /quit"

if ! test_wait_for "ABORT-UNSIG: DONE rc=" 30; then
    fail "the guest mode never finished"
fi
for _ in $(seq 1 20); do
    test_guest_running || break
    sleep 1
done
test_clean_log

grep -Fxq "ABORT-UNSIG: rebind rc=0" "$TEST_CLEAN_LOG" \
    && pass "the port was free on return: an immediate rebind succeeded" \
    || fail "rebind ('$(grep -a '^ABORT-UNSIG: rebind' "$TEST_CLEAN_LOG" | head -1)')"

TOOK=$(grep -aoP '^ABORT-UNSIG: free took \K[0-9]+(?= ms$)' "$TEST_CLEAN_LOG" | head -1 || true)
echo "    free took ${TOOK:-?} ms, $( [[ -n "$WAIT" ]] && echo "cpu_wait_ms=$WAIT" || echo "cpu_wait=unmeasured")"
if [[ "$TOOK" =~ ^[0-9]+$ ]] && (( TOOK < MAX_FREE_MS )); then
    pass "the free did not wait on the pending tokens (${TOOK} ms < ${MAX_FREE_MS} ms)"
else
    fail "the free took ${TOOK:-?} ms (bound ${MAX_FREE_MS} ms)"
    [[ "$TOOK" =~ ^[0-9]+$ && "$WAIT" =~ ^[0-9]+$ ]] && (( WAIT > AXL_STARVE_MAX_MS )) \
        && STARVED_MISS=1
fi

# The log line, less its timestamp: exact, once per live connection.
N_LEAK=$(sed -E 's/^[0-9:.]+ //' "$TEST_CLEAN_LOG" | grep -acFx "$LEAK_LINE" || true)
N_ANY=$(grep -ac 'never completed the close token' "$TEST_CLEAN_LOG" || true)
[[ "$N_LEAK" == "$CLIENTS" && "$N_ANY" == "$CLIENTS" ]] \
    && pass "the abandoned token is logged once per connection, exactly ($N_LEAK)" \
    || fail "leak line: $N_LEAK exact, $N_ANY in all (want $CLIENTS)"

test_check_leaks && pass "no leaks at teardown" || fail "leak gate"

echo ""
printf "abortive close, token never completed: %d passed, %d failed (%s)\n" "$PASS" "$FAIL" "$TEST_ARCH"
if [[ $FAIL -gt 0 ]]; then
    echo ""; echo "--- Serial ---"; tail -50 "$TEST_CLEAN_LOG"
fi

if (( FAIL > 0 && FAIL == STARVED_MISS )); then
    echo "UNJUDGED: the free's bound missed while the guest's QEMU waited over $AXL_STARVE_MAX_MS ms for a CPU -- load, not a verdict"
    exit 77
fi
[[ $FAIL -eq 0 && $PASS -eq 7 ]] && exit 0 || exit 1
