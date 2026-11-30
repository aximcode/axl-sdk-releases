"""pcap_tcp -- the TCP segments in a capture of the guest's NIC.

One reader for the wire analysers that read QEMU's filter-dump captures
(common-test.sh's test_add_net_dump): upload-gaps.py and ssh-pcap-syns.py.
It parses the pcap records (microsecond or nanosecond, either byte order)
and, of each Ethernet/IPv4/TCP frame, what those analysers read; what a
segment MEANS stays with each of them.

The stamps are the CAPTURE'S clock: filter-dump's, QEMU's virtual clock plus
a start second taken when the filter was created (mktime() of the guest
RTC's date) -- not the host's wall clock; ssh-pcap-syns.py says by how much
(upload-gaps.py's WHOSE CLOCK reads only differences).
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path

PCAP_GLOBAL_LEN = 24
PCAP_RECORD_LEN = 16
ETH_LEN = 14
ETHERTYPE_IPV4 = 0x0800
IPPROTO_TCP = 6
TCP_SYN = 0x02
TCP_ACK = 0x10


@dataclass(frozen=True)
class TcpSegment:
    """One TCP segment: when (capture clock, whole ns), between which IPv4
    addresses (4 raw bytes each) and ports, its sequence number, flags and
    payload length."""

    t_ns: int
    src: bytes
    dst: bytes
    sport: int
    dport: int
    seq: int
    flags: int
    payload: int


@dataclass
class Capture:
    """A capture's frames, counted and timed (every frame, TCP or not), and
    its TCP segments in capture order."""

    frames: int = 0
    first_ns: int = -1
    last_ns: int = -1
    segments: list[TcpSegment] = field(default_factory=lambda: list[TcpSegment]())


def read_capture(capture: Path) -> Capture | None:
    """@capture's frames and TCP segments; None when it is not a pcap."""
    return parse_capture(capture.read_bytes())


def parse_capture(data: bytes) -> Capture | None:
    """The frames and TCP segments of pcap bytes @data (read_capture, for a
    caller that must note when it read them); None when not a pcap."""
    if len(data) < PCAP_GLOBAL_LEN:
        return None
    magic = struct.unpack_from("<I", data, 0)[0]
    if magic in (0xA1B2C3D4, 0xA1B23C4D):
        endian = "<"
    elif magic in (0xD4C3B2A1, 0x4D3CB2A1):
        endian = ">"
    else:
        return None
    nano = magic in (0xA1B23C4D, 0x4D3CB2A1)
    out = Capture()
    off = PCAP_GLOBAL_LEN
    while off + PCAP_RECORD_LEN <= len(data):
        sec, frac, incl_len, _orig = struct.unpack_from(f"{endian}IIII", data, off)
        frame = data[off + PCAP_RECORD_LEN: off + PCAP_RECORD_LEN + incl_len]
        off += PCAP_RECORD_LEN + incl_len
        t_ns = sec * 1_000_000_000 + frac * (1 if nano else 1000)
        out.frames += 1
        if out.first_ns < 0:
            out.first_ns = t_ns
        out.last_ns = t_ns
        if len(frame) < ETH_LEN + 20:
            continue
        if struct.unpack_from("!H", frame, 12)[0] != ETHERTYPE_IPV4:
            continue
        ip = frame[ETH_LEN:]
        ihl = (ip[0] & 0x0F) * 4
        total_len = struct.unpack_from("!H", ip, 2)[0]
        if ip[9] != IPPROTO_TCP:
            continue
        tcp = ip[ihl:total_len]
        if len(tcp) < 20:
            continue
        sport, dport, seq = struct.unpack_from("!HHI", tcp, 0)
        out.segments.append(TcpSegment(
            t_ns=t_ns, src=bytes(ip[12:16]), dst=bytes(ip[16:20]), sport=sport,
            dport=dport, seq=seq, flags=tcp[13],
            payload=len(tcp) - (tcp[12] >> 4) * 4))
    return out
