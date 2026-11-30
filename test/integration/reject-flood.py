#!/usr/bin/env python3
"""Fill a guest server's connection slots, flood it with connections it must
reject, and check it still answers.

Driven by test-server-reject-stall-qemu.sh against AxlTestNet.efi
serve-reject-stall <proto> (a -recvfail run is driven as its protocol, with
no holders; https is HTTP over TLS, the guest's self-signed certificate
taken unverified):

  1. open HOLDERS connections that send nothing -- each takes a slot;
  2. open FLOOD more that connect and hold without sending or closing -- the
     full server must close each from its accept callback; wait until it
     has, and print how many it was seen to close;
  3. close the holders, so the server frees their slots;
  4. ask the server something: GET /plain (http, https) or Tversion (9p);
  5. GET /quit on the control port, which ends the guest's tick window;
  6. close the flood connections.

Prints exactly one "ANSWER: ..." line for step 4 and one "QUIT: ..." line
for step 5; the harness matches them exactly.

Usage: reject-flood.py <proto> <port> <ctl_port> <holders> <flood>
"""
from __future__ import annotations

import select
import socket
import ssl
import struct
import sys
import time

HOST = "127.0.0.1"
TIMEOUT_S = 20.0
SETTLE_S = 1.0
FLOOD_HOLD_S = 3.0
FLOOD_CLOSE_S = 30.0


def connect(port: int) -> socket.socket | None:
    """A connection to the guest, or None when it could not be opened."""
    try:
        return socket.create_connection((HOST, port), timeout=TIMEOUT_S)
    except OSError:
        return None


def wait_closed(socks: list[socket.socket], timeout_s: float) -> int:
    """How many of @socks the peer closed (FIN or RST) within @timeout_s.

    Every run waits here for the server to close every flood connection
    before it opens another or ends. The guest accepts a flood that arrived
    together over SECONDS -- its listen backlog is short, and slirp retries
    each SYN it dropped -- so without the wait a flood connection could
    reach the guest after this run ended, as an arrival at the NEXT run's
    server; and a -recvfail run's injected arm failures are a budget of
    FLOOD, spent on whichever connections the guest accepts first, so a
    stray, or an answer or /quit connection opened meanwhile, would take a
    refusal meant for the flood."""
    open_socks = set(socks)
    deadline = time.monotonic() + timeout_s
    while open_socks:
        left = deadline - time.monotonic()
        if left <= 0:
            break
        readable, _, _ = select.select(list(open_socks), [], [], left)
        for sock in readable:
            try:
                data = sock.recv(4096)
            except OSError:
                data = b""
            if not data:
                open_socks.discard(sock)
    return len(socks) - len(open_socks)


def recv_until_closed(sock: socket.socket) -> bytes:
    """Everything the peer sends until it closes (or the timeout)."""
    buf = b""
    while True:
        try:
            chunk = sock.recv(4096)
        except OSError:
            break
        if not chunk:
            break
        buf += chunk
    return buf


def http_get(port: int, path: str, tls: bool = False) -> str:
    """GET @path with Connection: close, over TLS when @tls; the status line,
    or why there is none."""
    sock = connect(port)
    if sock is None:
        return "no connection"
    if tls:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        try:
            sock = ctx.wrap_socket(sock)
        except OSError as e:
            sock.close()
            return f"no TLS session ({e})"
    with sock:
        sock.sendall(f"GET {path} HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n".encode())
        reply = recv_until_closed(sock)
    if not reply:
        return "no reply"
    return reply.split(b"\r\n", 1)[0].decode("ascii", "replace")


def recv_exact(sock: socket.socket, n: int) -> bytes:
    """Exactly @n bytes, or fewer when the peer closed first."""
    buf = b""
    while len(buf) < n:
        try:
            chunk = sock.recv(n - len(buf))
        except OSError:
            break
        if not chunk:
            break
        buf += chunk
    return buf


def p9_version(port: int) -> str:
    """Tversion(8192, 9P2000.L); the reply's type and version string."""
    sock = connect(port)
    if sock is None:
        return "no connection"
    version = b"9P2000.L"
    body = struct.pack("<BHIH", 100, 0xFFFF, 8192, len(version)) + version
    with sock:
        sock.sendall(struct.pack("<I", 4 + len(body)) + body)
        head = recv_exact(sock, 4)
        if len(head) < 4:
            return "no reply"
        (size,) = struct.unpack("<I", head)
        rest = recv_exact(sock, size - 4)
    if len(rest) < 9:
        return "short reply"
    rtype = rest[0]
    (vlen,) = struct.unpack("<H", rest[7:9])
    return f"type={rtype} version={rest[9:9 + vlen].decode('ascii', 'replace')}"


def main() -> int:
    protos = ("http", "9p", "http-recvfail", "9p-recvfail", "https-recvfail")
    if len(sys.argv) != 6 or sys.argv[1] not in protos:
        print(f"usage: reject-flood.py <{'|'.join(protos)}> <port> <ctl_port> <holders> <flood>",
              file=sys.stderr)
        return 2
    proto = sys.argv[1].removesuffix("-recvfail")
    port = int(sys.argv[2])
    ctl_port = int(sys.argv[3])
    n_hold = int(sys.argv[4])
    n_flood = int(sys.argv[5])

    holders = [s for s in (connect(port) for _ in range(n_hold)) if s is not None]
    print(f"holders opened: {len(holders)}/{n_hold}")
    time.sleep(SETTLE_S)

    flood = [s for s in (connect(port) for _ in range(n_flood)) if s is not None]
    print(f"flood opened: {len(flood)}/{n_flood}")
    print(f"flood closed by the server: {wait_closed(flood, FLOOD_CLOSE_S)}/{len(flood)}")
    time.sleep(FLOOD_HOLD_S)

    for s in holders:
        s.close()
    time.sleep(SETTLE_S)

    answer = p9_version(port) if proto == "9p" else http_get(port, "/plain", proto == "https")
    print(f"ANSWER: {answer}")
    print(f"QUIT: {http_get(ctl_port, '/quit')}")

    for s in flood:
        s.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
