#!/bin/bash
# test-meta: arch=both needs= est=60 local-only=0 guest=standard
# test-ws-try-send-qemu.sh -- axl_ws_try_send refuses a frame instead of
# shedding older ones, and AXL_WS_WRITABLE resumes the refused connection.
#
# AxlTestNet.efi serve-ws-try-send try_sends 640 numbered 16 KB binary frames
# on /ws-try, resuming on each WRITABLE, then a TEXT "END". The client stops
# reading for two seconds first, so the queue fills and stays full; then it
# reads everything and checks the stream.
#
# What is pinned:
#  - every accepted frame arrives, in order, intact: seq 0..accepted-1 with
#    no gap -- nothing try_sent was shed;
#  - the first refusal comes after exactly 31 frames: 31 x 16388 framed bytes
#    fit the 512 KB budget and a 32nd does not (nothing drains inside one
#    handler call);
#  - 50 lossy axl_ws_send frames queued behind 31 try_sent ones shed only
#    each other: exactly one lossy frame, the last ("L49"), arrives;
#  - every refusal streak gets exactly one WRITABLE and none comes unarmed;
#  - it comes AT half the budget, not before and not later: the queue drains
#    one 16388-byte frame per completion, so the first completion that leaves
#    <= 262144 bytes leaves 15 frames (245820), and exactly 16 more fit
#    (16 x 16388 = 262208 <= 278468 free; 17 do not) -- every run a WRITABLE
#    began is 16 frames;
#  - a frame larger than the whole budget is AXL_ERR, not AXL_BUSY;
#  - the frame limit refuses too: 1-byte frames (3 framed bytes) are refused
#    (AXL_BUSY, -10) at exactly 1024, far under the byte budget;
#  - a connection closed from CONNECT while armed gets its DISCONNECT, and its
#    teardown delivers no WRITABLE. (That holds by structure -- a torn-down
#    connection's completions are ignored -- so this pins the pairing, not a
#    path that could fire one; a reused slot starts disarmed by its memset.)
#
# CONTROLS: the run reached its target (accepted=640, end=1, the client saw
# END), and at least one run that a WRITABLE began ended in a refusal, so the
# half-budget bound was measured (min-resume-run is UINT32_MAX otherwise).
#
# Usage: ./test/integration/test-ws-try-send-qemu.sh [--arch X64|AARCH64]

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

echo "=== WebSocket try_send ($TEST_ARCH) ==="

test_use_nsh serve-ws-try-send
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

# The client: upgrade, send "go" (masked, as a client must), stall, then read
# frames until END. Prints one CLIENT: summary line.
CLIENT_OUT=$(python3 - "$HOST_PORT" << 'PYEOF' 2>&1 || true
import socket, struct, sys, time
port = int(sys.argv[1])
s = socket.create_connection(("127.0.0.1", port), timeout=30)
s.sendall(b"GET /ws-try HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\n"
          b"Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
          b"Sec-WebSocket-Version: 13\r\n\r\n")
buf = b""
while b"\r\n\r\n" not in buf:
    c = s.recv(4096)
    if not c:
        print("CLIENT: no-101"); sys.exit(0)
    buf += c
buf = buf.split(b"\r\n\r\n", 1)[1]
mask = b"\x01\x02\x03\x04"
s.sendall(b"\x81\x82" + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(b"go")))
time.sleep(2.0)

def need(n):
    global buf
    while len(buf) < n:
        c = s.recv(65536)
        if not c:
            raise EOFError
        buf += c

kept = gaps = bad = lossy = 0
last_lossy = "-"
end = 0
nxt = 0
try:
    while True:
        need(2)
        op = buf[0] & 0x0F
        ln = buf[1] & 0x7F
        hl = 2
        if ln == 126:
            need(4); ln = struct.unpack(">H", buf[2:4])[0]; hl = 4
        elif ln == 127:
            need(10); ln = struct.unpack(">Q", buf[2:10])[0]; hl = 10
        need(hl + ln)
        p = buf[hl:hl + ln]
        buf = buf[hl + ln:]
        if op == 2:
            seq = struct.unpack("<I", p[:4])[0]
            if len(p) != 16384 or p[4:] != bytes([seq & 0xFF]) * (16384 - 4):
                bad += 1
            if seq != nxt:
                gaps += 1
            nxt = seq + 1
            kept += 1
        elif op == 1 and p == b"END":
            end = 1
            break
        elif op == 1 and p[:1] == b"L":
            lossy += 1
            last_lossy = p.split(b".", 1)[0].decode("latin-1")
except (EOFError, OSError) as e:
    print("CLIENT: stream ended early: %r" % (e,))
print("CLIENT: kept=%d gaps=%d bad=%d lossy=%d last-lossy=%s end=%d"
      % (kept, gaps, bad, lossy, last_lossy, end))
s.close()
PYEOF
)
# /ws-try-close: the server fills the frame limit and closes from CONNECT.
CLOSE_OUT=$(python3 - "$HOST_PORT" << 'PYEOF' 2>&1 || true
import socket, sys
s = socket.create_connection(("127.0.0.1", int(sys.argv[1])), timeout=10)
s.sendall(b"GET /ws-try-close HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\n"
          b"Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
          b"Sec-WebSocket-Version: 13\r\n\r\n")
buf = b""
try:
    while True:
        c = s.recv(65536)
        if not c:
            break
        buf += c
except OSError:
    pass
print("CLOSE-CLIENT: " + buf.split(b"\r\n", 1)[0].decode("latin-1"))
PYEOF
)
echo "  $CLOSE_OUT"
# /ws-try-room: the server fills the budget with AXL_WS_WRITABLE_ROOM frames;
# reading lets the first drain, which brings the WRITABLE.
ROOM_OUT=$(python3 - "$HOST_PORT" << 'PYEOF' 2>&1 || true
import socket, sys
s = socket.create_connection(("127.0.0.1", int(sys.argv[1])), timeout=10)
s.sendall(b"GET /ws-try-room HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\n"
          b"Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
          b"Sec-WebSocket-Version: 13\r\n\r\n")
buf = b""
try:
    while True:
        c = s.recv(65536)
        if not c:
            break
        buf += c
except OSError:
    pass
print("ROOM-CLIENT: " + buf.split(b"\r\n", 1)[0].decode("latin-1"))
PYEOF
)
echo "  $ROOM_OUT"
STOP_BODY=$(curl -s -H "Connection: close" --max-time 10 \
    "http://127.0.0.1:${HOST_PORT}/stop" 2>/dev/null || true)
test_wait_for "WS-TRY: DONE" 30 || true
test_clean_log
echo "$CLIENT_OUT" | sed 's/^/  /'
echo "  /stop '$STOP_BODY'"
grep -a '^WS-TRY' "$TEST_CLEAN_LOG" | sed 's/^/    guest: /' || true

check "CONTROL: the run reached its target (WS-TRY: counts accepted=640 ... end=1)" \
    grep -aqE '^WS-TRY: counts accepted=640 streaks=[1-9][0-9]* writable=[0-9]+ spurious=[0-9]+ min-resume-run=[0-9]+ max-resume-run=[0-9]+ end=1$' "$TEST_CLEAN_LOG"
check "a frame larger than the whole budget is an error, not a refusal (WS-TRY: oversize rc=-1)" \
    test "$(guest_lines 'WS-TRY: oversize rc=-1')" = 1
check "the 1024-frame limit refuses 1-byte frames at exactly 1024, with AXL_BUSY (WS-TRY-CLOSE: first-run=1024 rc=-10)" \
    test "$(guest_lines 'WS-TRY-CLOSE: first-run=1024 rc=-10')" = 1
check "a connection closed while armed got its DISCONNECT and no WRITABLE (WS-TRY-CLOSE: counts disconnect=1 writable=0)" \
    test "$(guest_lines 'WS-TRY-CLOSE: counts disconnect=1 writable=0')" = 1
check "every accepted frame arrived in order and intact, the one lossy survivor was the last, and END followed (CLIENT: kept=640 gaps=0 bad=0 lossy=1 last-lossy=L49 end=1)" \
    test "$(printf '%s\n' "$CLIENT_OUT" | tail -1)" = "CLIENT: kept=640 gaps=0 bad=0 lossy=1 last-lossy=L49 end=1"
check "the first refusal comes when the 32nd 16 KB frame would pass 512 KB (WS-TRY: first-run=31)" \
    test "$(guest_lines 'WS-TRY: first-run=31')" = 1
check "lossy sends behind a full try_send queue are still accepted (WS-TRY: lossy ok=50)" \
    test "$(guest_lines 'WS-TRY: lossy ok=50')" = 1
COUNTS=$(grep -a '^WS-TRY: counts' "$TEST_CLEAN_LOG" | tail -1)
STREAKS=$(sed -n 's/.* streaks=\([0-9]*\).*/\1/p' <<< "$COUNTS")
WRITABLE=$(sed -n 's/.* writable=\([0-9]*\).*/\1/p' <<< "$COUNTS")
SPURIOUS=$(sed -n 's/.* spurious=\([0-9]*\).*/\1/p' <<< "$COUNTS")
MINRUN=$(sed -n 's/.* min-resume-run=\([0-9]*\).*/\1/p' <<< "$COUNTS")
MAXRUN=$(sed -n 's/.* max-resume-run=\([0-9]*\).*/\1/p' <<< "$COUNTS")
check "each refusal streak got exactly one WRITABLE (writable=$WRITABLE streaks=$STREAKS)" \
    test "${STREAKS:-0}" -ge 1 -a "$WRITABLE" = "$STREAKS"
check "no WRITABLE came unarmed (spurious=$SPURIOUS)" test "$SPURIOUS" = 0
check "CONTROL: /ws-try-close upgraded (CLOSE-CLIENT: HTTP/1.1 101 Switching Protocols)" \
    test "$CLOSE_OUT" = "CLOSE-CLIENT: HTTP/1.1 101 Switching Protocols"
check "CONTROL: /ws-try-room upgraded (ROOM-CLIENT: HTTP/1.1 101 Switching Protocols)" \
    test "$ROOM_OUT" = "ROOM-CLIENT: HTTP/1.1 101 Switching Protocols"
check "two AXL_WS_WRITABLE_ROOM frames fill the budget exactly; a third is refused (WS-TRY-ROOM: first-run=2 rc=-10)" \
    test "$(guest_lines 'WS-TRY-ROOM: first-run=2 rc=-10')" = 1
check "at WRITABLE, one byte over the room is refused and exactly the room fits (WS-TRY-ROOM: writable over rc=-10 room rc=0)" \
    test "$(guest_lines 'WS-TRY-ROOM: writable over rc=-10 room rc=0')" = 1
check "CONTROL: a resumed run was refused, so the bound below was measured (min-resume-run=$MINRUN)" \
    test -n "$MINRUN" -a "$MINRUN" != 4294967295
check "a WRITABLE comes exactly at half the budget: every resumed run was 16 frames (min-resume-run=$MINRUN max-resume-run=$MAXRUN)" \
    test "$MINRUN/$MAXRUN" = 16/16
check "the heap recorded no corruption (WS-TRY: MEM-CORRUPTION 0)" \
    test "$(guest_lines 'WS-TRY: MEM-CORRUPTION 0')" = 1
check "the fixture ran to the end (WS-TRY: DONE)" \
    test "$(guest_lines 'WS-TRY: DONE')" = 1
check "no leaks at teardown" test_check_leaks
test_cpu_check || true
test_cleanup

echo ""
printf "WebSocket try_send: %d passed, %d failed (%s)\n" "$PASS" "$FAIL" "$TEST_ARCH"
[[ $FAIL -eq 0 && $PASS -gt 0 ]] && exit 0 || exit 1
