#!/usr/bin/env python3
"""close-kinds -- how a guest server ended each connection, from the wire.

Reads a pcap written by QEMU's filter-dump on the guest's netdev
(common-test.sh's test_add_net_dump) and sorts every connection made TO
GUEST_IP:GUEST_PORT by what the guest sent on it:

  answered          the guest sent payload
  answered_clean    ... and ended it with a FIN, sent before any RST. A RST
                    AFTER the guest's FIN is still clean: a guest that
                    closed first drops its FIN_WAIT_2 state after
                    AXL_TCP_FIN_WAIT2_GRACE_US and answers a client FIN
                    that comes later (a loaded host) with a RST
  reset_on_arrival  the guest accepted it (sent SYN|ACK), then sent no
                    payload, no FIN and a RST: closed abortively before
                    anything was exchanged -- not a SYN the stack refused
  quiet_fin         no payload, a FIN first: closed gracefully with nothing
                    exchanged (a client that hung up first)
  other             anything else (no close seen, a RST with no SYN|ACK,
                    a RST before the FIN)

and prints one line, which test-server-reject-stall-qemu.sh matches exactly:

  answered=<n> answered_clean=<n> reset_on_arrival=<n> quiet_fin=<n> other=<n>

A connection is a client SYN (no ACK) to the guest port; a SYN with a new
sequence number from a port already seen starts a new one (a host port
reused after a reset). Exit status 1 when the file is not a pcap or holds no
such connection -- an empty capture reads as an error, never as all zeros.

Usage: close-kinds.py <capture.pcap> <guest_ip> <guest_port>
"""
from __future__ import annotations

import socket
import sys
from dataclasses import dataclass
from pathlib import Path

# A tool run by path leaves this directory off sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pcap_tcp import TCP_ACK, TCP_SYN, read_capture  # noqa: E402

TCP_FIN = 0x01
TCP_RST = 0x04


@dataclass
class Conn:
    """What the guest sent on one connection."""

    payload: int = 0
    syn_ack: bool = False
    fin: bool = False
    rst: bool = False
    fin_first: bool = False  # the guest's first FIN-or-RST was a FIN


def kind(c: Conn) -> str:
    """The category @c falls in (see the module docstring)."""
    if c.payload > 0:
        return "answered_clean" if c.fin_first else "answered"
    if c.rst and not c.fin and c.syn_ack:
        return "reset_on_arrival"
    if c.fin_first:
        return "quiet_fin"
    return "other"


def main() -> int:
    if len(sys.argv) != 4:
        print("usage: close-kinds.py <capture.pcap> <guest_ip> <guest_port>", file=sys.stderr)
        return 2
    capture = Path(sys.argv[1])
    guest_ip = socket.inet_aton(sys.argv[2])
    guest_port = int(sys.argv[3])

    cap = read_capture(capture)
    if cap is None:
        print(f"ERROR: {capture} is not a pcap capture")
        return 1

    conns: list[Conn] = []
    live: dict[tuple[bytes, int], tuple[int, Conn]] = {}
    for seg in cap.segments:
        if seg.dst == guest_ip and seg.dport == guest_port:
            if seg.flags & TCP_SYN and not seg.flags & TCP_ACK:
                key = (seg.src, seg.sport)
                cur = live.get(key)
                if cur is None or cur[0] != seg.seq:
                    conn = Conn()
                    conns.append(conn)
                    live[key] = (seg.seq, conn)
        elif seg.src == guest_ip and seg.sport == guest_port:
            cur = live.get((seg.dst, seg.dport))
            if cur is None:
                continue
            c = cur[1]
            c.payload += seg.payload
            if seg.flags & TCP_SYN and seg.flags & TCP_ACK:
                c.syn_ack = True
            if not c.fin and not c.rst and seg.flags & TCP_FIN:
                c.fin_first = True
            c.fin |= bool(seg.flags & TCP_FIN)
            c.rst |= bool(seg.flags & TCP_RST)

    if not conns:
        print(f"ERROR: no connection to {sys.argv[2]}:{guest_port} in {capture}")
        return 1

    counts = {"answered": 0, "answered_clean": 0, "reset_on_arrival": 0,
              "quiet_fin": 0, "other": 0}
    for c in conns:
        k = kind(c)
        counts[k] += 1
        if k == "answered_clean":
            counts["answered"] += 1
    print(" ".join(f"{name}={n}" for name, n in counts.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
