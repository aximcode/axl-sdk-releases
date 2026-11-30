#!/usr/bin/env python3
"""ssh-pcap-syns.py -- did the guest answer one connection, from a capture.

Reads a pcap of the guest's NIC (common-test.sh's test_add_net_dump: QEMU's
filter-dump on net0, parsed by pcap_tcp) and reports, for the connection
QEMU's user network opened toward GUEST_IP:GUEST_PORT from PEER_PORT, how
many SYNs it sent, when, and whether the guest answered any with a SYN-ACK.
The user network forwards a host connection keeping the host client's own
source port (measured 2026-11-14: every login's `ss` port appears verbatim
as the guest-side peer port), so PEER_PORT names one host connection's own
SYNs -- a login whose SYNs the guest discarded at a full accept backlog
shows two or more SYNs (the user network's retransmits) and no SYN-ACK.

THE CAPTURE'S CLOCK. filter-dump (QEMU 10.0 net/dump.c) stamps a frame with
QEMU's virtual clock plus a start second it takes, at the filter's creation,
as mktime() of the guest RTC's broken-down date. So against the host's
epoch it is off by the guest's virtual-clock age when the filter was added
(a leased guest's runs on from its snapshot) PLUS the host's UTC offset
whenever that date is UTC and mktime reads it as local time -- measured 6.0
h on a guest booted seconds before, the timezone part alone. The host window is moved
onto it by the offset between the capture's LAST frame and NOW_MS, the
host's time of the read: sound while traffic is continuous up to the read
(a flood running), but a stale last frame (d ms old) moves the window d ms
too early. NOW_MS `now` (what the live-flood test passes) is the host's
clock taken by this script the moment it has read the file. A time the
caller took before starting it is too early by this interpreter's start-up
-- 20-60 ms measured, enough to put a login's first SYN BEFORE the login
began, outside the run-delay readings that judge its span. Hence:
  - SYNs count from T0 (less SYN_SLACK_MS, for the capture's write lag) to
    T1 (plus ALIGN_SLACK_MS) -- not before T0, so an earlier connection that
    reused the port is not this one;
  - SYN-ACKs count from the same start to the CAPTURE'S END, not to T1: a
    late answer must never be missed, which could only turn a FAIL into an
    excuse, while counting a later one can only turn an excuse into a FAIL;
  - ALIGNMENT IS CHECKED on the login itself: its first SYN must fall, on
    the moved clock, between T0 and CONNECT_MS (the host's time ssh saw its
    connect complete, which the user network's SYN follows at once), within
    ALIGN_SLACK_MS. A login whose first SYN does not is reported aligned=0,
    and the caller reads it as unmeasured. No SYN, or no CONNECT_MS (-1):
    aligned=0.
A capture whose first frame comes after the moved T0 is covered=0.

Prints one line, every field always present (times on the HOST's clock, ms
since the epoch, -1 when there is none):
    syns=S answered=0|1 covered=0|1 aligned=0|1 first_syn_ms=F last_syn_ms=L \
offset_ms=O frames=C
Exit 2, with a message on stderr, when the capture cannot be read, is not a
pcap or holds no frames, or on bad arguments.

Usage: ssh-pcap-syns.py CAPTURE GUEST_IP GUEST_PORT PEER_PORT T0_MS T1_MS CONNECT_MS NOW_MS|now
"""
from __future__ import annotations

import socket
import sys
import time
from pathlib import Path

# The shared capture reader sits beside this file; `python3 -I` (and a
# loader by path) leaves this directory off sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pcap_tcp import TCP_ACK, TCP_SYN, parse_capture  # noqa: E402

NS_PER_MS = 1_000_000
# The capture's own lag behind the read: the offset read off the last frame
# understates the true one by how long the capture took to be written --
# measured 4-18 ms; a login's SYN fell 8 ms before an unwidened window.
SYN_SLACK_MS = 200
# How far the end of the SYN window, and the alignment check, may be off.
ALIGN_SLACK_MS = 1000


def scan(capture: Path, guest_ip: str, guest_port: int, peer_port: int,
         t0_ms: int, t1_ms: int, connect_ms: int, now_ms: int | None) -> str:
    """The report line for @capture; raises ValueError on a bad capture.
    @now_ms None: the host's time the file was read."""
    data = capture.read_bytes()
    if now_ms is None:
        now_ms = time.time_ns() // NS_PER_MS
    cap = parse_capture(data)
    if cap is None:
        raise ValueError(f"{capture} is not a pcap capture")
    if cap.frames == 0:
        raise ValueError(f"{capture} holds no frames")
    offset = cap.last_ns // NS_PER_MS - now_ms
    lo = t0_ms + offset - SYN_SLACK_MS
    hi = t1_ms + offset + ALIGN_SLACK_MS
    guest = socket.inet_aton(guest_ip)
    syn_times: list[int] = []
    answered = 0
    for seg in cap.segments:
        ms = seg.t_ns // NS_PER_MS
        if ms < lo:
            continue
        syn = bool(seg.flags & TCP_SYN)
        ack = bool(seg.flags & TCP_ACK)
        if seg.dst == guest and seg.dport == guest_port and seg.sport == peer_port:
            if syn and not ack and ms <= hi:
                syn_times.append(ms - offset)
        elif seg.src == guest and seg.sport == guest_port and seg.dport == peer_port:
            if syn and ack:
                answered = 1
    first = syn_times[0] if syn_times else -1
    last = syn_times[-1] if syn_times else -1
    aligned = 1 if (syn_times and connect_ms >= 0
                    and t0_ms - ALIGN_SLACK_MS <= first <= connect_ms + ALIGN_SLACK_MS) else 0
    covered = 1 if cap.first_ns // NS_PER_MS <= t0_ms + offset else 0
    return (f"syns={len(syn_times)} answered={answered} covered={covered} "
            f"aligned={aligned} first_syn_ms={first} last_syn_ms={last} "
            f"offset_ms={offset} frames={cap.frames}")


def main(argv: list[str]) -> int:
    """Entry point: print the report line, or an error and exit 2."""
    if len(argv) != 9:
        print(f"usage: {Path(argv[0]).name} CAPTURE GUEST_IP GUEST_PORT PEER_PORT"
              " T0_MS T1_MS CONNECT_MS NOW_MS|now", file=sys.stderr)
        return 2
    try:
        now = None if argv[8] == "now" else int(argv[8])
        print(scan(Path(argv[1]), argv[2], int(argv[3]), int(argv[4]),
                   int(argv[5]), int(argv[6]), int(argv[7]), now))
    except (OSError, ValueError) as exc:
        print(f"ssh-pcap-syns: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
