#!/bin/bash
# test-meta: arch=both needs= est=40 local-only=0 guest=standard
# test-ws-teardown-edges-qemu.sh -- two edges of a WebSocket connection's
# teardown.
#
# AxlTestNet.efi serve-ws-edges (see its fixture comment).
#
# /ws-disc -- a send from inside DISCONNECT. The connection is being torn
# down, so axl_ws_send and axl_ws_try_send must return AXL_ERR (-1) and queue
# nothing, and a broadcast to its path reaches only the other client (a
# watcher). They used to be queued onto the closing connection and reported
# AXL_OK: a frame the app was told went out, handed to a transport that was
# about to be closed (and, under TLS, to a TLS context freed just after).
#
# /ws-nest -- a handler's nested wait outlives its connection. The handler
# for "nest" closes its own connection from a timer while it waits in a
# nested axl_loop_iterate_until; a second client connects during the wait.
# The close used to wedge the server: it ran inside AxlTcp's receive
# callback, whose loop sources the callback had taken off the socket, so the
# close missed them and closed their token event under the loop -- every
# gBS->WaitForEvent after it failed, and the nested loop spun at 100% CPU
# with no source, timers included, ever firing again. Pinned: the wait
# returns, "after" (in the same segment as "nest") is never delivered, the
# closed connection got one DISCONNECT, and an HTTP newcomer is answered
# "pong".
#
# The same scenario's second defect: when the handler returned, its parser
# checked only that the connection's slot was active -- and a WebSocket
# newcomer had taken the slot during the wait, so the parser carried on into
# the NEWCOMER's bytes. A newcomer whose payload held a frame where the
# closed connection's parse resumed got that frame delivered to it ("GHOST",
# which no client sent), and its receive re-armed under it. Pinned:
# ghosts=0.
#
# The client paces the /ws-nest scenario on the GUEST, not on its own clock:
# it opens the newcomers once the timer's "WS-EDGE: nest closed" line reaches
# the serial log, and sends the HTTP request once "WS-EDGE: nest wait=" has.
# The schedule it replaced, fixed to the host's clock (newcomers at 0.6 s,
# the request at 2.3 s, "connected before 1.5 s"), assumed the guest received
# "nest" within a few hundred ms of its send. A guest that lagged more (a
# loaded host: test-sleep's 3 s guest sleep took 5.2 s in the same burst)
# failed the control with nothing wrong -- or, lagging past 0.8 s, had the
# request and /stop answered INSIDE the wait, before the parser resumed, so
# the "ghosts=0" it then counted proved nothing. A 0.9 s injected lag shows
# both.
#
# CONTROLS: the watcher received the broadcast (it ran); and, judged on the
# guest's own lines (one loop prints them, in order), the WebSocket newcomer
# connected after the timer closed the "nest" connection, and its binary
# frame (the 15-byte AAAA + GHOST payload) was delivered before the wait
# returned -- so it was in the server's buffers when the closed connection's
# parse resumed -- and /stop counted after the wait.
#
# Usage: ./test/integration/test-ws-teardown-edges-qemu.sh [--arch X64|AARCH64]

export TEST_SKIP_RATCHET=1
source "$(dirname "$0")/common-test.sh"
test_parse_args "$@"
test_setup

HOST_PORT=$(test_port 0)
GUEST_PORT=8080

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
guest_lines() { grep -acxF -- "$1" "$TEST_CLEAN_LOG" || true; }

echo "=== WebSocket teardown edges ($TEST_ARCH) ==="

test_use_nsh serve-ws-edges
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

# One Python client for both edges. Prints DISC: and NEST: summary lines.
CLIENT_OUT=$(python3 - "$HOST_PORT" "$TEST_LOG" << 'PYEOF' 2>&1 || true
import socket, struct, sys, time
port = int(sys.argv[1])
serial_log = sys.argv[2]
UP = (b"GET %s HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\n"
      b"Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
      b"Sec-WebSocket-Version: 13\r\n\r\n")
MASK = b"\x01\x02\x03\x04"

def upgrade(path):
    s = socket.create_connection(("127.0.0.1", port), timeout=10)
    s.sendall(UP % path)
    buf = b""
    while b"\r\n\r\n" not in buf:
        c = s.recv(4096)
        if not c:
            raise EOFError("no 101 on " + path.decode())
        buf += c
    return s, buf.split(b"\r\n\r\n", 1)[1]

def frame(text):
    p = text.encode()
    return b"\x81" + bytes([0x80 | len(p)]) + MASK + bytes(b ^ MASK[i % 4] for i, b in enumerate(p))

def texts(s, buf, until):
    """Text payloads until EOF/reset, or until the deadline."""
    out = []
    s.settimeout(0.2)
    while time.time() < until:
        while len(buf) >= 2:
            ln = buf[1] & 0x7F
            if len(buf) < 2 + ln:
                break
            if buf[0] & 0x0F == 1:
                out.append(buf[2:2 + ln].decode("latin-1"))
            buf = buf[2 + ln:]
        try:
            c = s.recv(65536)
        except socket.timeout:
            continue
        except OSError:
            break
        if not c:
            break
        buf += c
    return out

def seen_on_serial(marker, until):
    """When marker reached the guest's serial log (None: not by until)."""
    while time.time() < until:
        try:
            with open(serial_log, "rb") as f:
                if marker in f.read():
                    return time.time()
        except OSError:
            pass
        time.sleep(0.02)
    return None

def rel(t):
    return "%.1f" % (t - t0) if t else "-"

# --- /ws-disc ---
w, wbuf = upgrade(b"/ws-disc")
t, tbuf = upgrade(b"/ws-disc")
t.sendall(frame("bye"))
got_t = texts(t, tbuf, time.time() + 2.0)
got_w = texts(w, wbuf, time.time() + 1.0)
w.close(); t.close()
print("DISC: target=%s watcher=%s" % (",".join(got_t) or "-", ",".join(got_w) or "-"))
time.sleep(0.5)

# --- /ws-nest ---
a, abuf = upgrade(b"/ws-nest")
t0 = time.time()
a.sendall(frame("nest") + frame("after"))
closed_at = seen_on_serial(b"WS-EDGE: nest closed", t0 + 20)   # 0.2 s into the wait
# The WebSocket newcomer, into the freed slot: "AAAA" then a masked TEXT
# "GHOST" frame, as the payload of one binary frame. Unmasked in the slot's
# buffer, the GHOST frame sits at offset 10, where the closed connection's
# parse resumes (after its 10-byte "nest" frame), and is exactly the 11 bytes
# its "after" frame left to parse.
g, gbuf = upgrade(b"/ws-nest")
m2 = b"\x05\x06\x07\x08"
ghost = b"\x81\x85" + m2 + bytes(c ^ m2[i % 4] for i, c in enumerate(b"GHOST"))
pl = b"AAAA" + ghost
g.sendall(b"\x82" + bytes([0x80 | len(pl)]) + MASK
          + bytes(c ^ MASK[i % 4] for i, c in enumerate(pl)))
b = socket.create_connection(("127.0.0.1", port), timeout=10)
connected_at = time.time()
wait_at = seen_on_serial(b"WS-EDGE: nest wait=", t0 + 20)    # the wait returned
b.sendall(b"GET /ping HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
resp = b""
try:
    while True:
        c = b.recv(4096)
        if not c:
            break
        resp += c
except OSError as e:
    resp += b" [" + repr(e).encode() + b"]"
status = resp.split(b"\r\n", 1)[0].decode("latin-1") or "-"
body = resp.split(b"\r\n\r\n", 1)[1].decode("latin-1") if b"\r\n\r\n" in resp else "-"
print("NEST: closed-seen=%s connected-at=%s wait-seen=%s"
      % (rel(closed_at), rel(connected_at), rel(wait_at)))
print("NEST: status=%s body=%s" % (status, body))
a.close(); b.close(); g.close()
PYEOF
)
STOP_BODY=$(curl -s -H "Connection: close" --max-time 10 \
    "http://127.0.0.1:${HOST_PORT}/stop" 2>/dev/null || true)
test_wait_for "WS-EDGE: DONE" 30 || true
test_clean_log
echo "$CLIENT_OUT" | sed 's/^/  /'
echo "  /stop '$STOP_BODY'"
grep -a '^WS-EDGE' "$TEST_CLEAN_LOG" | sed 's/^/    guest: /' || true

check "a send and a try_send from inside DISCONNECT return AXL_ERR; the broadcast reports per server (WS-EDGE: disc send=-1 try=-1 bcast=0)" \
    test "$(guest_lines 'WS-EDGE: disc send=-1 try=-1 bcast=0')" = 1
check "nothing sent from DISCONNECT reached the closing client, and the watcher got the broadcast (DISC: target=- watcher=late-bcast)" \
    test "$(grep -a '^DISC:' <<< "$CLIENT_OUT")" = "DISC: target=- watcher=late-bcast"
check "the broadcast skipped the closing connection rather than failing on it (no 'ws broadcast enqueue failed')" \
    test "$(grep -ac 'ws broadcast enqueue failed' "$TEST_CLEAN_LOG")" = 0
check "the nested wait came back after its 1.5 s, AXL_TIMEOUT (WS-EDGE: nest wait=-3)" \
    test "$(guest_lines 'WS-EDGE: nest wait=-3')" = 1
# The guest's own order: one loop prints these lines, so the serial log has
# them as they happened, however late the host read them. (Only WHERE the
# counts line falls: what it counts is pinned below.)
# (|| true: no line at all -- a fixture that faulted early -- must reach the
# FAIL as "none", not end the script under pipefail with no verdict.)
SEQ=$(grep -aE '^WS-EDGE: (nest (connect|closed|binary |wait=)|counts )' "$TEST_CLEAN_LOG" \
      | sed 's/^WS-EDGE: counts .*/WS-EDGE: counts/' | tr '\n' '|') || true
check "CONTROL: in the guest's order, the newcomer connected after the timer's close and its 15-byte frame was delivered before the wait returned, and /stop counted after the wait (${SEQ:-none})" \
    test "$SEQ" = "WS-EDGE: nest connect|WS-EDGE: nest closed|WS-EDGE: nest connect|WS-EDGE: nest binary 15|WS-EDGE: nest wait=-3|WS-EDGE: counts|"
check "the newcomer is answered normally (NEST: status=HTTP/1.1 200 OK body=pong)" \
    test "$(grep -a '^NEST: status=' <<< "$CLIENT_OUT")" = "NEST: status=HTTP/1.1 200 OK body=pong"
check "the handler's parser stopped: nothing more was delivered -- no 'after', and no GHOST to the slot's new occupant -- and the two /ws-nest connections got one DISCONNECT each (WS-EDGE: counts nest-texts=1 nest-disconnects=2 ghosts=0)" \
    test "$(guest_lines 'WS-EDGE: counts nest-texts=1 nest-disconnects=2 ghosts=0')" = 1
check "the heap recorded no corruption (WS-EDGE: MEM-CORRUPTION 0)" \
    test "$(guest_lines 'WS-EDGE: MEM-CORRUPTION 0')" = 1
check "the fixture ran to the end (WS-EDGE: DONE)" \
    test "$(guest_lines 'WS-EDGE: DONE')" = 1
check "no leaks at teardown" test_check_leaks
# The CPU sampler waits for the guest to end, which a wedged one (the
# nested-loop spin above) never does: there the FAILs are already counted.
if [[ "$(guest_lines 'WS-EDGE: DONE')" == 1 ]]; then
    test_cpu_check || true
fi
test_cleanup

echo ""
printf "WebSocket teardown edges: %d passed, %d failed (%s)\n" "$PASS" "$FAIL" "$TEST_ARCH"
[[ $FAIL -eq 0 && $PASS -gt 0 ]] && exit 0 || exit 1
