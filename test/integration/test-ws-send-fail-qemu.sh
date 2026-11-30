#!/bin/bash
# test-meta: arch=both needs= est=60 local-only=0 guest=standard
# test-ws-send-fail-qemu.sh -- a WebSocket send whose transport fails does
# not tear the connection down inside its caller: it returns AXL_ERR, and
# DISCONNECT follows from the loop, once.
#
# Before the fix the failed send ran the whole teardown -- DISCONNECT
# included -- synchronously inside axl_ws_try_send / axl_ws_send, then
# returned AXL_OK. A caller whose DISCONNECT frees its per-connection state
# (AxlConsoleShare's session, a WebSocket terminal's client) then used that
# state after the send returned: a use-after-free.
#
# AxlTestNet.efi serve-ws-send-fail (see its fixture comment). For each N in
# 1..12, on a fresh connection, the client asks for a send with the Nth
# allocation failed -- from the TEXT handler ("fail"), from a timer
# ("tfail"), as a broadcast ("bfail"), and from the handler followed by the
# app's own close ("cfail"). N=1..3 fail the send's own copies (refused, the
# connection lives); N=4 fails the transport token (the connection dies);
# larger N inject nothing. Pinned:
#   - DISCONNECT never fires while the send is on the stack (inside=0);
#   - a send that killed its connection returned AXL_ERR (-1), never AXL_OK
#     (the broadcast reports per server, and returns AXL_OK);
#   - every connection gets exactly one DISCONNECT, outside any send;
#   - every connection is closed FROM THE SERVER within 1.5 s, a live one by
#     the fixture's close, a dead one by its pending close completing: for
#     "tfail" ONLY by the loop one-shot (the client sends nothing more, so
#     nothing else can), which is what proves the one-shot runs; for "fail" /
#     "bfail" by the parser once the handler returns, and for "cfail" by the
#     app's own close;
#   - cfail: the app's own close of a connection whose close is pending
#     works (rc 0), rather than being refused;
#   - CONTROL: for each kind, at least one N really killed the connection,
#     so the transport-failure path was exercised.
#
# Usage: ./test/integration/test-ws-send-fail-qemu.sh [--arch X64|AARCH64]

export TEST_SKIP_RATCHET=1
source "$(dirname "$0")/common-test.sh"
test_parse_args "$@"
test_setup

HOST_PORT=$(test_port 0)
GUEST_PORT=8080
N_MAX=12

declare -A _NATIVE_ARCH_MAP=([X64]=x64 [AARCH64]=aa64)
_native_arch="${_NATIVE_ARCH_MAP[$TEST_ARCH]:-x64}"
TEST_BUILD_DIR="$(test_build_dir)"
"$PROJECT_DIR/scripts/axl-build.sh" ARCH="$_native_arch" all tests 2>&1 | tail -2
test_add_efi "$TEST_BUILD_DIR/AxlTestNet.efi"

PASS=0
FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL + 1)); }
check() {
    local desc="$1"; shift
    if "$@"; then pass "$desc"; else fail "$desc"; fi
}

echo "=== WebSocket send failure ($TEST_ARCH) ==="

test_use_nsh serve-ws-send-fail
test_build_image
test_build_qemu_cmd
test_add_port_forward "$HOST_PORT" "$GUEST_PORT"
test_run_background
if ! test_wait_boot "READY" 60; then
    fail "server did not reach READY within ${TEST_WAITED_S} s"
    test_clean_log; tail -30 "$TEST_CLEAN_LOG"
    test_cleanup
    exit 1
fi

CLIENT=$(python3 - "$HOST_PORT" "$N_MAX" << 'PYEOF' 2>&1
import socket, sys, time
port, n_max = int(sys.argv[1]), int(sys.argv[2])
mask = b"\x01\x02\x03\x04"
def frame(text):
    p = text.encode()
    return bytes([0x81, 0x80 | len(p)]) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(p))
for kind in ("fail", "tfail", "bfail", "cfail"):
    for n in range(1, n_max + 1):
        s = socket.create_connection(("127.0.0.1", port), timeout=5)
        s.sendall(b"GET /ws-sf HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\n"
                  b"Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
                  b"Sec-WebSocket-Version: 13\r\n\r\n")
        buf = b""
        while b"\r\n\r\n" not in buf:
            c = s.recv(4096)
            if not c:
                break
            buf += c
        s.sendall(frame("%s %d" % (kind, n)))
        # The server closes every connection; a client-side timeout means it
        # did not.
        s.settimeout(1.5)
        how = "eof"
        try:
            while s.recv(4096):
                pass
        except socket.timeout:
            how = "timeout"
        except ConnectionResetError:
            how = "reset"   # an abortive server close: still the server's
        s.close()
        print("kind=%s n=%d %s" % (kind, n, how))
print("done")
PYEOF
)
echo "$CLIENT" | sed 's/^/  client: /'
curl -s -H "Connection: close" --max-time 10 "http://127.0.0.1:${HOST_PORT}/stop" >/dev/null 2>&1 || true
test_wait_for "WS-SF: DONE" 30 || true
test_clean_log
grep -a '^WS-SF:' "$TEST_CLEAN_LOG" | sed 's/^/    guest: /' || true

for kind in fail tfail bfail cfail; do
    sends="$(grep -aE "^WS-SF: kind=$kind n=[0-9]+ rc=" "$TEST_CLEAN_LOG" || true)"
    discs="$(grep -aE "^WS-SF: kind=$kind n=[0-9]+ disconnect " "$TEST_CLEAN_LOG" || true)"
    check "$kind: CONTROL: every N 1..$N_MAX made its send ($(grep -c . <<< "$sends"))" \
        test "$(grep -c . <<< "$sends")" = "$N_MAX"
    died="$(grep -E ' reply=-?[1-9][0-9]* ' <<< "$sends" || true)"
    check "$kind: CONTROL: a failed transport killed the connection for some N ($(grep -c . <<< "$died"))" \
        test -n "$died"
    check "$kind: DISCONNECT never fired inside the send (inside=1 lines: $(grep -c 'inside=1' <<< "$sends$discs" || true))" \
        test "$(grep -c 'inside=1' <<< "$sends$discs" || true)" = 0
    if [[ "$kind" != bfail ]]; then
        check "$kind: every send that killed its connection returned AXL_ERR (-1)" \
            test "$(grep -vc ' rc=-1 ' <<< "$died" || true)" = 0
    fi
    if [[ "$kind" == cfail ]]; then
        check "cfail: the app's close of a connection whose close was pending succeeded (close=0)" \
            test "$(grep -vc ' close=0$' <<< "$died" || true)" = 0
    fi
    check "$kind: the server closed every connection within 1.5 s (timeouts: $(grep -c "^kind=$kind n=[0-9]* timeout" <<< "$CLIENT" || true))" \
        test "$(grep -cE "^kind=$kind n=[0-9]+ (eof|reset)\$" <<< "$CLIENT" || true)" = "$N_MAX"
    all_once=true
    for n in $(seq 1 "$N_MAX"); do
        [[ "$(grep -c "^WS-SF: kind=$kind n=$n disconnect inside=0\$" <<< "$discs" || true)" == 1 ]] || all_once=false
    done
    check "$kind: every connection got exactly one DISCONNECT, outside any send" $all_once
done
check "the heap recorded no corruption (WS-SF: MEM-CORRUPTION 0)" \
    grep -aqx 'WS-SF: MEM-CORRUPTION 0' "$TEST_CLEAN_LOG"
check "the fixture ran to the end (WS-SF: DONE)" grep -aqx 'WS-SF: DONE' "$TEST_CLEAN_LOG"
check "no leaks at teardown" test_check_leaks
test_cpu_check || true
test_cleanup

echo ""
printf "WebSocket send failure: %d passed, %d failed (%s)\n" "$PASS" "$FAIL" "$TEST_ARCH"
[[ $FAIL -eq 0 && $PASS -gt 0 ]] && exit 0 || exit 1
