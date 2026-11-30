#!/usr/bin/env python3
"""net-hold-relay.py -- hold a guest's outbound TCP data while letting its ACKs through.

QEMU's user network (slirp) ACKs every byte a guest sends at once, and the
host's socket buffers absorb megabytes, so a peer that stops reading cannot
make a guest's TCP send stall: the guest's Transmits keep completing. This
relay makes the stall happen on demand, whatever the firmware or the host:
it sits on the guest's netdev (QEMU filter-redirector, queue=rx -- the frames
the guest SENDS) and, while HOLD_FILE exists, keeps back every TCP segment
FROM --hold-port that carries payload or a FIN. Slirp then never sees that
data, never ACKs it, and the guest stops sending: its sends stop completing.
Everything else passes through at once -- in particular the guest's pure
ACKs, so data still FLOWS INTO the guest (a filter that held the whole
direction would hold those ACKs too, and slirp, which does no window scaling,
would stop sending after 64 KB). When HOLD_FILE goes, the held frames are
released in the order they arrived, and the relay passes everything until it
is held again.

THE WIRING (common-test.sh, test_net_hold_start): the relay listens on two
unix sockets; QEMU connects to both as chardevs (axl_hold_out, axl_hold_in)
and a filter-redirector on net0 with outdev=axl_hold_out, indev=axl_hold_in
sends each guest frame here and takes back what the relay writes. Framing on
both is QEMU's: a 4-byte big-endian length, then the frame (no vnet header).
The redirector does NOT fall back to passing frames through when the relay
goes: a write to a chardev whose peer has closed fails, and the redirector
drops the frame. So the filter must be removed BEFORE the relay ends
(test_net_hold_stop does), and a guest that outlives the test (a leased one)
must have it removed by whoever reuses the guest.

QEMU writes to outdev from its main loop, blocking until the write is taken,
and reads indev from the same loop. So the relay never blocks on either
side: it reads outdev whenever there is data and writes indev only when the
socket can take bytes, buffering the rest.

STATUS_FILE is rewritten whenever the state or the held count changes, and on
exit (SIGTERM included), as one line:
    held=<frames held so far> released=<frames released> state=<listening|passing|holding|releasing|exited>

Usage:
    net-hold-relay.py --out SOCK --in SOCK --hold-port PORT
                      --hold-file PATH --status PATH
    net-hold-relay.py --selftest
"""
from __future__ import annotations

import argparse
import select
import signal
import socket
import struct
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import FrameType

ETH_HDR_LEN = 14
ETHERTYPE_IPV4 = 0x0800
IPPROTO_TCP = 6
TCP_FIN = 0x01
POLL_SEC = 0.01


def held_segment(frame: bytes, port: int) -> bool:
    """True when @p frame is an IPv4 TCP segment from @p port with payload or a FIN."""
    if len(frame) < ETH_HDR_LEN + 20:
        return False
    if struct.unpack_from("!H", frame, 12)[0] != ETHERTYPE_IPV4:
        return False
    ip = ETH_HDR_LEN
    ihl = (frame[ip] & 0x0F) * 4
    if frame[ip] >> 4 != 4 or ihl < 20 or frame[ip + 9] != IPPROTO_TCP:
        return False
    total = struct.unpack_from("!H", frame, ip + 2)[0]
    tcp = ip + ihl
    if len(frame) < tcp + 20 or total < ihl + 20:
        return False
    if struct.unpack_from("!H", frame, tcp)[0] != port:
        return False
    data_off = (frame[tcp + 12] >> 4) * 4
    payload = total - ihl - data_off
    return payload > 0 or bool(frame[tcp + 13] & TCP_FIN)


class FrameReader:
    """Reassembles QEMU's length-prefixed frames from a byte stream."""

    def __init__(self) -> None:
        self.buf = bytearray()

    def feed(self, data: bytes) -> list[bytes]:
        """Add @p data; return every frame it completed, in order."""
        self.buf.extend(data)
        frames: list[bytes] = []
        while len(self.buf) >= 4:
            n = struct.unpack_from("!I", self.buf, 0)[0]
            if len(self.buf) < 4 + n:
                break
            frames.append(bytes(self.buf[4:4 + n]))
            del self.buf[:4 + n]
        return frames


def frame_bytes(frame: bytes) -> bytes:
    """@p frame in QEMU's framing."""
    return struct.pack("!I", len(frame)) + frame


class Status:
    """The status file, rewritten only when what it says changes."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.line = ""

    def write(self, held: int, released: int, state: str) -> None:
        """Rewrite the file atomically if the line changed."""
        line = f"held={held} released={released} state={state}\n"
        if line == self.line:
            return
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(line)
        tmp.replace(self.path)
        self.line = line


def listen(path: Path) -> socket.socket:
    """A unix listening socket at @p path."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(str(path))
    s.listen(1)
    return s


def on_sigterm(_signum: int, _frame: FrameType | None) -> None:
    """End through SystemExit, so the relay's `finally` writes its status."""
    raise SystemExit(0)


def send_some(sock: socket.socket, pending: bytearray) -> int:
    """Send what @p sock takes of @p pending now and drop it from @p pending.

    SIGTERM is blocked across the send and the drop, so a stop can never land
    between them and have the bytes sent twice (which would desynchronise
    QEMU's framing). Returns the bytes sent: 0 when the socket takes none.
    Raises OSError when QEMU has closed the socket.
    """
    old = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
    try:
        try:
            n = sock.send(pending)
        except BlockingIOError:
            return 0
        del pending[:n]
        return n
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, old)


def relay(out_path: Path, in_path: Path, port: int, hold_file: Path,
          status_path: Path, announce: bool = True) -> int:
    """Accept QEMU's two chardevs and relay until the out side closes.

    @p announce prints "listening" once both sockets listen (the shell waits
    for it). State `releasing` lasts from a release until QEMU has TAKEN every
    released frame; only then `passing`, so a caller that waits for
    `passing` knows the held frames are delivered, not just queued.
    """
    status = Status(status_path)
    queue: list[bytes] = []
    pending = bytearray()   # bytes for indev the socket has not taken yet
    owed = 0                # of those, the bytes of released frames
    held = released = 0
    cin: socket.socket | None = None
    try:
        lout, lin = listen(out_path), listen(in_path)
        status.write(0, 0, "listening")
        if announce:
            print("listening", flush=True)
        cout, _ = lout.accept()
        cin, _ = lin.accept()
        lout.close()
        lin.close()
        cin.setblocking(False)
        reader = FrameReader()
        holding = False
        while True:
            want = hold_file.exists()
            if holding and not want:
                for f in queue:
                    pending.extend(frame_bytes(f))
                owed = len(pending)
                released += len(queue)
                queue.clear()
                holding = False
            elif want and not holding:
                holding = True
            state = "holding" if holding else "releasing" if owed else "passing"
            status.write(held, released, state)
            wlist = [cin] if pending else []
            ready_r, ready_w, _ = select.select([cout], wlist, [], POLL_SEC)
            if ready_w:
                try:
                    owed = max(0, owed - send_some(cin, pending))
                except OSError:
                    break
            if not ready_r:
                continue
            data = cout.recv(1 << 16)
            if not data:
                break
            for f in reader.feed(data):
                if holding and held_segment(f, port):
                    queue.append(f)
                    held += 1
                else:
                    pending.extend(frame_bytes(f))
    finally:
        # What is still owed to QEMU goes out if it can be taken promptly.
        for f in queue:
            pending.extend(frame_bytes(f))
        released += len(queue)
        deadline = time.monotonic() + 1.0
        while cin is not None and pending and time.monotonic() < deadline:
            try:
                if send_some(cin, pending) == 0:
                    time.sleep(POLL_SEC)
            except OSError:
                break
        status.write(held, released, "exited")
    return 0


def tcp_frame(sport: int, payload: bytes, flags: int = 0x10) -> bytes:
    """An Ethernet/IPv4/TCP frame from @p sport with @p payload (selftest)."""
    tcp = struct.pack("!HHIIBBHHH", sport, 40000, 1, 1, 5 << 4, flags, 65535, 0, 0)
    ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(tcp) + len(payload),
                     0, 0, 64, IPPROTO_TCP, 0, bytes(4), bytes(4))
    return bytes(12) + struct.pack("!H", ETHERTYPE_IPV4) + ip + tcp + payload


def read_frames(sock: socket.socket, want: int, timeout: float) -> list[bytes]:
    """Read up to @p want frames from @p sock within @p timeout seconds."""
    reader = FrameReader()
    frames: list[bytes] = []
    deadline = time.monotonic() + timeout
    while len(frames) < want and time.monotonic() < deadline:
        ready, _, _ = select.select([sock], [], [], 0.05)
        if ready:
            data = sock.recv(1 << 16)
            if not data:
                break
            frames.extend(reader.feed(data))
    return frames


def wait_for(cond_path: Path, text: str, timeout: float) -> bool:
    """True once @p cond_path contains @p text, within @p timeout seconds."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond_path.exists() and text in cond_path.read_text():
            return True
        time.sleep(0.02)
    return False


def selftest_relay(want: Callable[[str, object, object], None]) -> None:
    """Drive relay() over real sockets, playing QEMU's part."""
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        out_p, in_p, hold, st = d / "o.sock", d / "i.sock", d / "hold", d / "status"
        t = threading.Thread(target=relay, args=(out_p, in_p, 2223, hold, st, False), daemon=True)
        t.start()
        want("the relay listens", wait_for(st, "state=listening", 5), True)
        qout = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        qout.connect(str(out_p))
        qin = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        qin.connect(str(in_p))
        want("the relay passes once both are connected", wait_for(st, "state=passing", 5), True)
        ack, d1, d2 = tcp_frame(2223, b""), tcp_frame(2223, b"one"), tcp_frame(2223, b"two")
        qout.sendall(frame_bytes(d1))
        want("passing: data goes straight through", read_frames(qin, 1, 2), [d1])
        hold.touch()
        want("the hold engages", wait_for(st, "state=holding", 5), True)
        qout.sendall(frame_bytes(d1) + frame_bytes(ack) + frame_bytes(d2))
        want("holding: the ACK goes through", read_frames(qin, 1, 5), [ack])
        want("holding: nothing else does", read_frames(qin, 1, 0.3), [])
        want("holding: two frames held", wait_for(st, "held=2 released=0", 5), True)
        hold.unlink()
        want("release: the held frames, in order", read_frames(qin, 2, 2), [d1, d2])
        want("release: counted", wait_for(st, "held=2 released=2 state=passing", 5), True)
        qout.close()
        t.join(5)
        want("the relay exits when QEMU's out side closes", t.is_alive(), False)
        want("exit is recorded", wait_for(st, "state=exited", 1), True)
        qin.close()


def selftest() -> int:
    """Check the classifier, the framing and the relay without QEMU; one verdict."""
    fails: list[str] = []
    count = 0

    def want(name: str, got: object, expected: object) -> None:
        nonlocal count
        count += 1
        if got != expected:
            fails.append(f"{name}: want {expected!r}, got {got!r}")

    want("data from the port is held", held_segment(tcp_frame(2223, b"x" * 90), 2223), True)
    want("a pure ACK from the port passes", held_segment(tcp_frame(2223, b""), 2223), False)
    want("a FIN from the port is held", held_segment(tcp_frame(2223, b"", 0x11), 2223), True)
    want("data from another port passes", held_segment(tcp_frame(2224, b"x"), 2223), False)
    # Ethernet minimum-size padding is not payload: the IP total length rules.
    want("a padded pure ACK passes", held_segment(tcp_frame(2223, b"") + bytes(6), 2223), False)
    arp = bytes(12) + struct.pack("!H", 0x0806) + bytes(28)
    want("a non-IPv4 frame passes", held_segment(arp, 2223), False)
    want("a runt passes", held_segment(bytes(10), 2223), False)
    r = FrameReader()
    a, b = tcp_frame(2223, b"one"), tcp_frame(2223, b"two")
    stream = frame_bytes(a) + frame_bytes(b)
    got = r.feed(stream[:7]) + r.feed(stream[7:30]) + r.feed(stream[30:])
    want("frames split anywhere reassemble in order", got, [a, b])
    want("nothing left over", bytes(r.buf), b"")
    try:
        selftest_relay(want)
    except Exception as e:  # noqa: BLE001 -- any failure is a selftest FAIL
        fails.append(f"relay: {e!r}")
    if fails:
        for f in fails:
            print(f"FAIL: net-hold-relay selftest: {f}")
        return 1
    print(f"PASS: net-hold-relay selftest: {count} checks")
    return 0


def main() -> int:
    """Parse arguments and run the relay or its selftest."""
    doc = __doc__ or ""
    p = argparse.ArgumentParser(description=doc.splitlines()[0] if doc else None)
    p.add_argument("--selftest", action="store_true")
    p.add_argument("--out", help="socket QEMU's outdev chardev connects to")
    p.add_argument("--in", dest="inp", help="socket QEMU's indev chardev connects to")
    p.add_argument("--hold-port", type=int, help="guest TCP port whose data is held")
    p.add_argument("--hold-file", help="hold while this file exists")
    p.add_argument("--status", help="status file")
    args = p.parse_args()
    if args.selftest:
        return selftest()
    if not (args.out and args.inp and args.hold_port and args.hold_file and args.status):
        p.error("--out, --in, --hold-port, --hold-file and --status are required")
    signal.signal(signal.SIGTERM, on_sigterm)
    return relay(Path(args.out), Path(args.inp), args.hold_port, Path(args.hold_file),
                 Path(args.status))


if __name__ == "__main__":
    sys.exit(main())
