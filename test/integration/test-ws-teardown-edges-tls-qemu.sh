#!/bin/bash
# test-meta: arch=both needs= est=40 local-only=0 guest=standard
# test-ws-teardown-edges-tls-qemu.sh -- a handler's nested wait outlives its
# TLS connection, and a TLS newcomer takes the slot.
#
# AxlTestNet.efi serve-ws-edges-tls (see its fixture comment): the /ws-nest
# scenario of test-ws-teardown-edges-qemu.sh over TLS. The handler for "nest"
# closes its own connection from a timer while it waits 3 s in a nested
# axl_loop_iterate_until, then works 1 s without running the loop. A wss
# newcomer upgrades into the freed slot during the wait and sends "one"; it
# sends "two" during the work, and "three" after it. /ws-nest echoes them.
#
# The defect: when the handler returned, the TLS drain that dispatched "nest"
# checked only that the slot was active -- and it was, by the newcomer -- so
# it carried on with the NEWCOMER's state and re-armed the newcomer's
# receive. "two" had already completed that receive during the work (the
# firmware delivers into an armed receive whether or not the loop runs);
# the re-arm discarded it, the newcomer's next record ("three") arrived out
# of sequence, and the server reset the connection. Pinned: all three echoes
# come back, and the guest delivered exactly nest + one + two + three.
#
# The client paces itself on the GUEST, not on its own clock: it opens the
# newcomer once the timer's "WS-EDGE: nest closed" line reaches the serial
# log, and sends "two" the moment the handler's "WS-EDGE: nest wait=" line does
# -- printed after the wait and before the 1 s of work -- and "three" 1.6 s
# later. A schedule fixed to the host's clock ("two" at 3.4 s) assumed the
# guest received "nest" within 0.4 s of its send; a guest that lagged more
# (a loaded host: one-at 1.2-1.8 s, a 3 s guest sleep taking 5.2 s) still
# had "two" land in the WAIT, where it was echoed at once (two-lag 0.0), and
# the control failed with nothing wrong in the library.
#
# CONTROLS: judged on the guest's own lines (one loop prints them, in order),
# the newcomer connected after the timer closed the "nest" connection and
# "one" was echoed before the wait returned -- the newcomer was served
# during the wait -- while "two" and "three" were echoed after it. (The host
# comparing when "one" came back with when IT read the wait line was weaker:
# a late serial relay let it pass with "one" echoed after the wait.) And
# "two"'s echo came back at least 0.3 s after it was sent (it arrived while
# the handler worked, not after).
#
# Usage: ./test/integration/test-ws-teardown-edges-tls-qemu.sh [--arch X64|AARCH64]

export TEST_SKIP_RATCHET=1
source "$(dirname "$0")/common-test.sh"
test_parse_args "$@"
test_setup

HOST_PORT=$(test_port 0)
GUEST_PORT=8443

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

echo "=== WebSocket teardown edges over TLS ($TEST_ARCH) ==="

test_use_nsh serve-ws-edges-tls
test_build_image
test_build_qemu_cmd
test_add_port_forward "$HOST_PORT" "$GUEST_PORT"
test_run_background
if ! test_wait_boot "READY" 90; then
    fail "server did not reach READY within ${TEST_WAITED_S} s"
    test_clean_log; tail -30 "$TEST_CLEAN_LOG"
    test_cleanup
    exit 1
fi

CLIENT_OUT=$(python3 - "$HOST_PORT" "$TEST_LOG" << 'PYEOF' 2>&1 || true
import socket, ssl, sys, time
port = int(sys.argv[1])
serial_log = sys.argv[2]
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE
UP = (b"GET /ws-nest HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\n"
      b"Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
      b"Sec-WebSocket-Version: 13\r\n\r\n")
MASK = b"\x01\x02\x03\x04"

def upgrade():
    raw = socket.create_connection(("127.0.0.1", port), timeout=20)
    s = CTX.wrap_socket(raw)
    s.sendall(UP)
    buf = b""
    while b"\r\n\r\n" not in buf:
        c = s.recv(4096)
        if not c:
            raise EOFError("no 101")
        buf += c
    return s, buf.split(b"\r\n\r\n", 1)[1]

def frame(text):
    p = text.encode()
    return b"\x81" + bytes([0x80 | len(p)]) + MASK + bytes(b ^ MASK[i % 4] for i, b in enumerate(p))

class Reader:
    """Echoed text payloads, each with the time it arrived."""
    def __init__(self, s, buf):
        self.s, self.buf, self.got, self.dead = s, buf, [], None
        s.settimeout(0.02)
    def pump(self, until):
        while time.time() < until and self.dead is None:
            while len(self.buf) >= 2 and len(self.buf) >= 2 + (self.buf[1] & 0x7F):
                ln = self.buf[1] & 0x7F
                if self.buf[0] & 0x0F == 1:
                    self.got.append((self.buf[2:2 + ln].decode("latin-1"), time.time()))
                self.buf = self.buf[2 + ln:]
            try:
                c = self.s.recv(65536)
            except (socket.timeout, ssl.SSLWantReadError):
                continue
            except OSError as e:
                self.dead = type(e).__name__
                break
            if not c:
                self.dead = "EOF"
                break
            self.buf += c
    def at(self, text):
        return next((t for x, t in self.got if x == text), None)

def seen_on_serial(r, marker, until):
    """When marker reached the guest's serial log (None: not by until),
    reading echoes meanwhile (r None: none yet)."""
    while time.time() < until:
        try:
            with open(serial_log, "rb") as f:
                if marker in f.read():
                    return time.time()
        except OSError:
            pass
        if r is None:
            time.sleep(0.02)
        else:
            r.pump(time.time() + 0.02)
    return None

a, _ = upgrade()
t0 = time.time()
a.sendall(frame("nest") + frame("after"))     # one record
seen_on_serial(None, b"WS-EDGE: nest closed", t0 + 20)   # 0.2 s into the wait
g, gbuf = upgrade()
r = Reader(g, gbuf)
g.sendall(frame("one"))
wait_at = seen_on_serial(r, b"WS-EDGE: nest wait=", t0 + 20)
one_at = r.at("one")
two_sent = time.time()
g.sendall(frame("two"))                       # during the 1 s of work
r.pump(two_sent + 1.6)                        # the work ends 1 s after the line
try:
    g.sendall(frame("three"))
except OSError as e:
    print("NEST: send three failed: %s" % type(e).__name__)
r.pump(two_sent + 3.5)
two_at = r.at("two")
print("NEST: echoes=%s" % (",".join(x for x, _ in r.got) or "-"))
print("NEST: one-at=%s" % ("%.1f" % (one_at - t0) if one_at else "-"))
print("NEST: wait-seen=%s" % ("%.1f" % (wait_at - t0) if wait_at else "-"))
print("NEST: two-lag=%s" % ("%.1f" % (two_at - two_sent) if two_at else "-"))
print("NEST: end=%s" % (r.dead or "open"))
for s in (a, g):
    try:
        s.close()
    except OSError:
        pass
PYEOF
)
STOP_BODY=$(curl -sk -H "Connection: close" --max-time 10 \
    "https://127.0.0.1:${HOST_PORT}/stop" 2>/dev/null || true)
test_wait_for "WS-EDGE: DONE" 30 || true
test_clean_log
echo "$CLIENT_OUT" | sed 's/^/  /'
echo "  /stop '$STOP_BODY'"
grep -a '^WS-EDGE' "$TEST_CLEAN_LOG" | sed 's/^/    guest: /' || true

check "the nested wait came back after its 3 s, AXL_TIMEOUT (WS-EDGE: nest wait=-3)" \
    test "$(guest_lines 'WS-EDGE: nest wait=-3')" = 1
# The guest's own order: one loop prints these lines, so the serial log has
# them as they happened, however late the host read them. (Only WHERE the
# counts line falls: what it counts is pinned below.)
# (|| true: no line at all -- a fixture that faulted early, a failed
# handshake -- must reach the FAIL as "none", not end the script under
# pipefail with no verdict.)
SEQ=$(grep -aE '^WS-EDGE: (nest (connect|closed|echo |wait=)|counts )' "$TEST_CLEAN_LOG" \
      | sed 's/^WS-EDGE: counts .*/WS-EDGE: counts/' | tr '\n' '|') || true
check "CONTROL: in the guest's order, the newcomer connected after the timer's close and 'one' was echoed before the wait returned, 'two' and 'three' after it (${SEQ:-none})" \
    test "$SEQ" = "WS-EDGE: nest connect|WS-EDGE: nest closed|WS-EDGE: nest connect|WS-EDGE: nest echo one|WS-EDGE: nest wait=-3|WS-EDGE: nest echo two|WS-EDGE: nest echo three|WS-EDGE: counts|"
LAG=$(sed -n 's/^NEST: two-lag=\([0-9]*\)\.\([0-9]\)$/\1\2/p' <<< "$CLIENT_OUT")
check "CONTROL: 'two' arrived while the handler worked -- its echo waited for the work (NEST: two-lag=$LAG tenths, >= 3)" \
    test -n "$LAG" -a "${LAG:-0}" -ge 3
check "the newcomer got every echo, in order (NEST: echoes=one,two,three)" \
    test "$(grep -a '^NEST: echoes=' <<< "$CLIENT_OUT")" = "NEST: echoes=one,two,three"
check "the newcomer's connection stayed up (NEST: end=open)" \
    test "$(grep -a '^NEST: end=' <<< "$CLIENT_OUT")" = "NEST: end=open"
check "the guest delivered nest, one, two, three -- no 'after', no GHOST -- and one DISCONNECT per connection (WS-EDGE: counts nest-texts=4 nest-disconnects=2 ghosts=0)" \
    test "$(guest_lines 'WS-EDGE: counts nest-texts=4 nest-disconnects=2 ghosts=0')" = 1
check "the heap recorded no corruption (WS-EDGE: MEM-CORRUPTION 0)" \
    test "$(guest_lines 'WS-EDGE: MEM-CORRUPTION 0')" = 1
check "the fixture ran to the end (WS-EDGE: DONE)" \
    test "$(guest_lines 'WS-EDGE: DONE')" = 1
check "no leaks at teardown" test_check_leaks
if [[ "$(guest_lines 'WS-EDGE: DONE')" == 1 ]]; then
    test_cpu_check || true
fi
test_cleanup

echo ""
printf "WebSocket teardown edges over TLS: %d passed, %d failed (%s)\n" "$PASS" "$FAIL" "$TEST_ARCH"
[[ $FAIL -eq 0 && $PASS -gt 0 ]] && exit 0 || exit 1
