#!/usr/bin/env python3
"""upload-gaps.py -- the send gaps in the bulk phase of each upload in a capture.

Reads a pcap written by QEMU's filter-dump on the guest's netdev and, for
every TCP connection to GUEST_PORT whose host->guest sequence numbers
advanced at least UPLOAD_BYTES (an upload), in the order they began, prints
one line:

    UPLOAD-GAPS conn=<host port> bytes=<N> segs=<N> retransmits=<N> \
max_gap_ms=<m.m> gap_at_s=<s.sss> span_s=<s.sss>

A CONNECTION is a (host port, guest port) pair from one host SYN to the
next, so a reused ephemeral port starts a new one. Its UPLOAD is judged by
unique sequence progress (furthest byte sent minus first), never the sum of
segment lengths, which retransmits inflate.

Every figure is over the BULK PHASE only, measured BACKWARDS from the end of
the data: the segments whose (signed, wrap-safe) sequence end falls within
UPLOAD_BYTES of the data's end. The data's end is the furthest byte sent
once the TEARDOWN is set aside -- the run of small segments (under
TEARDOWN_MAX_LEN bytes: channel EOF and close) the connection ends with,
whose bytes lie past the data and whose round trips must not count as gaps.
Measuring from the end keeps the SSH handshake out without having to
recognise its first full-size segment (OpenSSH's KEXINIT is 1456 bytes
against an MSS of 1460). `bytes` and `segs` are the phase's; `retransmits`
counts its segments whose sequence number was already seen; `max_gap_ms` is
the longest time between two consecutive host->guest data segments in it;
`gap_at_s` is where that gap began and `span_s` the phase's length, both from
its first segment.

When a qualifying connection's data (teardown set aside) advanced less than
UPLOAD_BYTES, there is no full bulk phase to measure: it prints
`UPLOAD-SHORT conn=<port> data_bytes=<N> want=<UPLOAD_BYTES>` instead, and
the exit status is 1.

WHOSE CLOCK. filter-dump stamps a frame as the net layer receives it from
slirp -- QEMU's virtual clock plus the wall-clock second the filter was
created -- before the NIC's queue. So these are SLIRP'S SEND TIMES, the
sender's view: a frame the NIC dropped is still here (the filter runs
before the device), and a retransmit timeout shows as a gap that ends in a
retransmitted segment. They are not the guest's receive times, and not
aligned to the host's wall clock to better than a second.

Exit status 1 when the file is not a pcap, holds no upload, or an upload is
short -- never a line of zeros, which would read as "no gaps"; 2 on bad
arguments.

Usage: upload-gaps.py CAPTURE GUEST_PORT UPLOAD_BYTES
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

# The shared capture reader sits beside this file; `python3 -I` (and a
# loader by path) leaves this directory off sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pcap_tcp import TCP_ACK, TCP_SYN, read_capture  # noqa: E402

SEQ_MOD = 1 << 32
SEQ_HALF = 1 << 31
# A segment shorter than this, at the very end of a connection, is teardown
# (SSH channel EOF/close are well under 200 bytes; a data segment is an MSS).
TEARDOWN_MAX_LEN = 256


class Segment:
    """One host->guest TCP data segment. `t_ns` is its stamp in whole
    nanoseconds: integers, so equal gaps compare equal."""

    def __init__(self, t_ns: int, seq: int, length: int) -> None:
        self.t_ns = t_ns
        self.seq = seq
        self.length = length


class Connection:
    """One host->guest stream: a (host port, guest port) pair from one SYN to
    the next. `isn` is the SYN's sequence number (None when the capture began
    after it)."""

    def __init__(self, sport: int, isn: int | None) -> None:
        self.sport = sport
        self.isn = isn
        self.segs: list[Segment] = []

    def seq0(self) -> int:
        """The stream's first data byte: after the SYN, else the first segment's."""
        return (self.isn + 1) % SEQ_MOD if self.isn is not None else self.segs[0].seq


def rel(seq: int, seq0: int) -> int:
    """@seq relative to @seq0, signed and wrap-safe: a retransmit (or a
    segment from before seq0) is negative, never 4 GiB ahead."""
    return ((seq - seq0 + SEQ_HALF) % SEQ_MOD) - SEQ_HALF


def read_connections(capture: Path, guest_port: int) -> list[Connection] | None:
    """Host->guest connections to guest_port that carried data, in the order
    they began; None when the file is not a pcap."""
    cap = read_capture(capture)
    if cap is None:
        return None
    every: list[Connection] = []
    current: dict[int, Connection] = {}
    for seg in cap.segments:
        if seg.dport != guest_port:
            continue
        if seg.flags & TCP_SYN and not seg.flags & TCP_ACK:
            conn = Connection(seg.sport, seg.seq)
            current[seg.sport] = conn
            every.append(conn)
            continue
        if seg.payload <= 0:
            continue
        conn = current.get(seg.sport)
        if conn is None:
            conn = Connection(seg.sport, None)
            current[seg.sport] = conn
            every.append(conn)
        conn.segs.append(Segment(seg.t_ns, seg.seq, seg.payload))
    return [c for c in every if c.segs]


def progress(conn: Connection) -> int:
    """Unique sequence progress: the furthest byte sent past the first."""
    seq0 = conn.seq0()
    return max(rel(s.seq, seq0) + s.length for s in conn.segs) - min(
        rel(s.seq, seq0) for s in conn.segs)


def data_end(conn: Connection) -> int:
    """The furthest byte of DATA (relative to seq0): the trailing run of
    small segments -- the teardown -- set aside."""
    segs = conn.segs
    last = len(segs)
    while last > 0 and segs[last - 1].length < TEARDOWN_MAX_LEN:
        last -= 1
    body = segs[:last] or segs
    seq0 = conn.seq0()
    return max(rel(s.seq, seq0) + s.length for s in body)


def bulk_phase(conn: Connection, upload_bytes: int) -> list[Segment] | None:
    """The segments whose sequence end lies within @upload_bytes of the data's
    end, in capture order; None when the data advanced less than that."""
    seq0 = conn.seq0()
    end = data_end(conn)
    start = min(rel(s.seq, seq0) for s in conn.segs)
    if end - start < upload_bytes:
        return None
    lo = end - upload_bytes
    return [s for s in conn.segs if lo < rel(s.seq, seq0) + s.length <= end]


def gaps_line(port: int, segs: list[Segment]) -> str:
    """One bulk phase's UPLOAD-GAPS line."""
    seen: set[int] = set()
    retransmits = 0
    for s in segs:
        if s.seq in seen:
            retransmits += 1
        seen.add(s.seq)
    max_gap = 0
    gap_at = 0
    for a, b in zip(segs, segs[1:]):
        if b.t_ns - a.t_ns > max_gap:
            max_gap = b.t_ns - a.t_ns
            gap_at = a.t_ns - segs[0].t_ns
    span = segs[-1].t_ns - segs[0].t_ns
    return (f"UPLOAD-GAPS conn={port} bytes={sum(s.length for s in segs)} segs={len(segs)}"
            f" retransmits={retransmits} max_gap_ms={max_gap / 1e6:.1f}"
            f" gap_at_s={gap_at / 1e9:.3f} span_s={span / 1e9:.3f}")


def analyse(conns: list[Connection], upload_bytes: int) -> tuple[list[str], bool]:
    """The report's lines for every upload in @conns, and whether every one
    had a full bulk phase."""
    lines: list[str] = []
    ok = True
    for conn in conns:
        if progress(conn) < upload_bytes:
            continue
        phase = bulk_phase(conn, upload_bytes)
        if phase is None:
            start = min(rel(s.seq, conn.seq0()) for s in conn.segs)
            lines.append(f"UPLOAD-SHORT conn={conn.sport} data_bytes={data_end(conn) - start}"
                         f" want={upload_bytes}")
            ok = False
        else:
            lines.append(gaps_line(conn.sport, phase))
    return lines, ok


def positive_int(text: str) -> int:
    """argparse type: an integer above 0."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not an integer") from None
    if value <= 0:
        raise argparse.ArgumentTypeError(f"{value} is not above 0")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(
        description="The send gaps in the bulk phase of each upload in a QEMU filter-dump capture.")
    parser.add_argument("capture", type=Path, help="the pcap filter-dump wrote")
    parser.add_argument("guest_port", type=positive_int, help="the guest's TCP port")
    parser.add_argument("upload_bytes", type=positive_int,
                        help="an upload's size: the bulk phase's length, and the least sequence "
                             "progress a connection must make to count")
    args = parser.parse_args()
    capture: Path = args.capture
    if not capture.is_file():
        parser.error(f"{capture}: no such file")
    conns = read_connections(capture, args.guest_port)
    if conns is None:
        print(f"ERROR: {capture} is not a pcap capture")
        return 1
    lines, ok = analyse(conns, args.upload_bytes)
    if not lines:
        print(f"ERROR: {capture} holds no upload of {args.upload_bytes}+ bytes"
              f" to port {args.guest_port}")
        return 1
    for line in lines:
        print(line)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
