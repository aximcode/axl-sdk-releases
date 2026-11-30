#!/usr/bin/env python3
"""Hold keep-alive clients on a guest HTTP server while it is freed with
AXL_TEARDOWN_RESET and rebound, then check the rebound server answers.

Driven by test-service-reset-rebind-qemu.sh against svc_reset_rebind.efi
(test/integration/svc-reset-rebind.c), and by
test-tcp-abort-unsignalled-qemu.sh against AxlTestNet.efi
serve-abort-unsignalled:

  1. open N keep-alive clients, each served one GET /plain and left open;
  2. GET /arm -- the service frees its server and rebinds on its next tick;
  3. wait for every keep-alive client to be closed by the server;
  4. GET /plain against the rebound server (retried while it comes up);
  5. with --quit, GET /quit, which ends the guest's run.

Prints exactly these lines, which the harness matches:
  KEEPALIVE: <served>/<n> served
  ARM: <status line>
  CLOSED: <closed>/<n> closed by the server
  AFTER: <status line>
  QUIT: <status line>              (with --quit)

Usage: keepalive-reset.py <port> <n> [--quit]
"""
from __future__ import annotations

import socket
import sys
import time

HOST = "127.0.0.1"
TIMEOUT_S = 10.0
CLOSE_WAIT_S = 3.0
AFTER_TRIES = 20
AFTER_PAUSE_S = 0.25


def read_response(sock: socket.socket) -> bytes:
    """One response with a Content-Length body; b"" if the peer closed first."""
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            return b""
        buf += chunk
    head, _, body = buf.partition(b"\r\n\r\n")
    length = 0
    for line in head.split(b"\r\n")[1:]:
        name, _, value = line.partition(b":")
        if name.strip().lower() == b"content-length":
            length = int(value.strip())
    while len(body) < length:
        chunk = sock.recv(4096)
        if not chunk:
            return b""
        body += chunk
    return head


def status_of(head: bytes) -> str:
    """The status line of a response head, or "no reply"."""
    if not head:
        return "no reply"
    return head.split(b"\r\n", 1)[0].decode("ascii", "replace")


def get(port: int, path: str) -> str:
    """GET @path on a fresh Connection: close request; its status line."""
    try:
        with socket.create_connection((HOST, port), timeout=TIMEOUT_S) as sock:
            sock.sendall(f"GET {path} HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n".encode())
            return status_of(read_response(sock))
    except OSError as e:
        return f"error {e.__class__.__name__}"


def closed_by_peer(sock: socket.socket) -> bool:
    """True once the peer has closed or reset @sock (within CLOSE_WAIT_S)."""
    sock.settimeout(CLOSE_WAIT_S)
    try:
        return sock.recv(4096) == b""
    except ConnectionResetError:
        return True
    except OSError:
        return False


def main() -> int:
    quit_after = sys.argv[3:] == ["--quit"]
    if len(sys.argv) != 3 and not quit_after:
        print("usage: keepalive-reset.py <port> <n> [--quit]", file=sys.stderr)
        return 2
    port = int(sys.argv[1])
    n = int(sys.argv[2])

    clients: list[socket.socket] = []
    for _ in range(n):
        try:
            sock = socket.create_connection((HOST, port), timeout=TIMEOUT_S)
            sock.sendall(b"GET /plain HTTP/1.1\r\nHost: x\r\n\r\n")
            if status_of(read_response(sock)) == "HTTP/1.1 200 OK":
                clients.append(sock)
            else:
                sock.close()
        except OSError:
            pass
    print(f"KEEPALIVE: {len(clients)}/{n} served")

    print(f"ARM: {get(port, '/arm')}")

    closed = sum(1 for sock in clients if closed_by_peer(sock))
    print(f"CLOSED: {closed}/{n} closed by the server")
    for sock in clients:
        sock.close()

    after = "no reply"
    for _ in range(AFTER_TRIES):
        after = get(port, "/plain")
        if after == "HTTP/1.1 200 OK":
            break
        time.sleep(AFTER_PAUSE_S)
    print(f"AFTER: {after}")
    if quit_after:
        print(f"QUIT: {get(port, '/quit')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
