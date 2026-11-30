#!/usr/bin/env python3
"""ssh-pcap-syns-cases.py -- lib/ssh-pcap-syns.py and lib/pcap_tcp.py against
synthetic captures.

Each reporter case writes a small pcap the way QEMU's filter-dump does
(Ethernet, IPv4, TCP; microsecond stamps) and checks the exact output line:
a login lost at a full backlog (retransmitted SYNs, no SYN-ACK), a served
one, a neighbour's lost SYNs not read as this port's, a capture that does
not reach back to the window, a reused ephemeral port whose earlier
connection lies before the window, a SYN 8 ms before its window (the
capture's write lag), the capture's clock hours ahead of the host's, a last
frame staler than the slack with the guest's answer coming late, a login
whose first SYN disagrees with its connect time (alignment refused), a login
lost with exactly two SYNs, NOW_MS `now` taken at the read, and a
file that is not a pcap. The reader cases check pcap_tcp's big-endian and
nanosecond headers and a truncated last record. Run by
test-ssh-pcap-syns.sh.
"""
from __future__ import annotations

import re
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPORTER = HERE / "ssh-pcap-syns.py"
sys.path.insert(0, str(HERE))
from pcap_tcp import read_capture  # noqa: E402

GUEST = bytes([10, 0, 2, 15])
HOST = bytes([10, 0, 2, 2])
GUEST_PORT = 2222
PORT = 50000
SYN = 0x02
ACK = 0x10
# The host's clock in these cases, in ms: a round second, so stamps read easily.
BASE_MS = 1_794_000_000_000


def tcp_frame(src: bytes, dst: bytes, sport: int, dport: int, flags: int) -> bytes:
    """One Ethernet/IPv4/TCP frame with no payload."""
    tcp = struct.pack("!HHIIBBHHH", sport, dport, 1, 0, 5 << 4, flags, 65535, 0, 0)
    ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(tcp), 0, 0, 64, 6, 0,
                     src, dst) + tcp
    return b"\x52\x54\x00\x12\x34\x56" + b"\x52\x55\x0a\x00\x02\x02" + b"\x08\x00" + ip


class Capture:
    """A pcap being built, stamped on its own clock (ms)."""

    def __init__(self) -> None:
        self.records: list[tuple[int, bytes]] = []

    def syn(self, t_ms: int, port: int) -> None:
        """The user network's SYN toward the guest from @port."""
        self.records.append((t_ms, tcp_frame(HOST, GUEST, port, GUEST_PORT, SYN)))

    def syn_ack(self, t_ms: int, port: int) -> None:
        """The guest's answer to @port."""
        self.records.append((t_ms, tcp_frame(GUEST, HOST, GUEST_PORT, port, SYN | ACK)))

    def traffic(self, t0_ms: int, t1_ms: int) -> None:
        """Unrelated segments every 500 ms over [t0, t1]: a flood's continuous
        traffic, which the clock alignment reads."""
        for t in range(t0_ms, t1_ms + 1, 500):
            self.records.append(
                (t, tcp_frame(HOST, GUEST, 40000 + (t // 500) % 1000, GUEST_PORT, ACK)))

    def write(self, path: Path) -> None:
        """The pcap, records in time order."""
        out = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
        for t_ms, eth in sorted(self.records, key=lambda r: r[0]):
            out += struct.pack("<IIII", t_ms // 1000, (t_ms % 1000) * 1000,
                               len(eth), len(eth)) + eth
        path.write_bytes(out)


class ReporterCases(unittest.TestCase):
    """The reporter's exact output line for each capture."""

    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.dir = Path(self._dir.name)

    def tearDown(self) -> None:
        self._dir.cleanup()

    def run_reporter(self, path: Path, t0: int, t1: int, connect: int, now: int,
                     port: int = PORT) -> tuple[int, str, str]:
        """(exit status, stdout, stderr) of the reporter over @path."""
        res = subprocess.run(
            [sys.executable, "-I", str(REPORTER), str(path), "10.0.2.15",
             str(GUEST_PORT), str(port), str(t0), str(t1), str(connect), str(now)],
            capture_output=True, text=True, check=False)
        return res.returncode, res.stdout, res.stderr

    def report(self, cap: Capture, t0: int, t1: int, connect: int, now: int,
               port: int = PORT) -> tuple[int, str, str]:
        """Write @cap and run the reporter for @port: host window [t0, t1],
        connect seen at @connect, read at @now."""
        path = self.dir / "cap.pcap"
        cap.write(path)
        return self.run_reporter(path, t0, t1, connect, now, port)

    def test_lost_login(self) -> None:
        """Three SYNs (the first and two retransmits), never answered."""
        cap = Capture()
        cap.traffic(BASE_MS, BASE_MS + 20_000)
        for t in (1_000, 4_000, 10_000):
            cap.syn(BASE_MS + t, PORT)
        self.assertEqual(
            self.report(cap, BASE_MS + 900, BASE_MS + 16_000, BASE_MS + 950, BASE_MS + 20_000),
            (0, "syns=3 answered=0 covered=1 aligned=1 first_syn_ms=1794000001000"
                " last_syn_ms=1794000010000 offset_ms=0 frames=44\n", ""))

    def test_served_login_beside_a_lost_neighbour(self) -> None:
        """This port's SYN answered; another port's two unanswered SYNs in
        the same window are not this login's."""
        cap = Capture()
        cap.traffic(BASE_MS, BASE_MS + 20_000)
        cap.syn(BASE_MS + 2_000, PORT)
        cap.syn_ack(BASE_MS + 2_001, PORT)
        cap.syn(BASE_MS + 2_100, PORT + 1)
        cap.syn(BASE_MS + 5_100, PORT + 1)
        self.assertEqual(
            self.report(cap, BASE_MS + 1_900, BASE_MS + 2_500, BASE_MS + 1_950,
                        BASE_MS + 20_000),
            (0, "syns=1 answered=1 covered=1 aligned=1 first_syn_ms=1794000002000"
                " last_syn_ms=1794000002000 offset_ms=0 frames=45\n", ""))

    def test_capture_starts_after_the_window(self) -> None:
        """A window the capture does not reach back to: covered=0."""
        cap = Capture()
        cap.traffic(BASE_MS + 10_000, BASE_MS + 20_000)
        cap.syn(BASE_MS + 12_000, PORT)
        cap.syn(BASE_MS + 15_000, PORT)
        self.assertEqual(
            self.report(cap, BASE_MS + 5_000, BASE_MS + 16_000, BASE_MS + 5_100,
                        BASE_MS + 20_000),
            (0, "syns=2 answered=0 covered=0 aligned=0 first_syn_ms=1794000012000"
                " last_syn_ms=1794000015000 offset_ms=0 frames=23\n", ""))

    def test_reused_port_before_the_window(self) -> None:
        """The same ephemeral port served 20 s earlier: that connection's SYN
        and SYN-ACK come before the window and neither counts for this one."""
        cap = Capture()
        cap.traffic(BASE_MS, BASE_MS + 40_000)
        cap.syn(BASE_MS + 2_000, PORT)
        cap.syn_ack(BASE_MS + 2_001, PORT)
        cap.syn(BASE_MS + 25_000, PORT)
        cap.syn(BASE_MS + 28_000, PORT)
        self.assertEqual(
            self.report(cap, BASE_MS + 24_900, BASE_MS + 39_000, BASE_MS + 24_950,
                        BASE_MS + 40_000),
            (0, "syns=2 answered=0 covered=1 aligned=1 first_syn_ms=1794000025000"
                " last_syn_ms=1794000028000 offset_ms=0 frames=85\n", ""))

    def test_syn_just_before_the_window(self) -> None:
        """The login's SYN 8 ms before its window on the moved clock (as
        measured: the capture's write lag), still its own."""
        cap = Capture()
        cap.traffic(BASE_MS, BASE_MS + 20_000)
        cap.syn(BASE_MS + 4_992, PORT)
        cap.syn_ack(BASE_MS + 4_993, PORT)
        self.assertEqual(
            self.report(cap, BASE_MS + 5_000, BASE_MS + 5_300, BASE_MS + 5_050,
                        BASE_MS + 20_000),
            (0, "syns=1 answered=1 covered=1 aligned=1 first_syn_ms=1794000004992"
                " last_syn_ms=1794000004992 offset_ms=0 frames=43\n", ""))

    def test_capture_clock_hours_ahead(self) -> None:
        """filter-dump's clock 6 h ahead of the host's (as measured): the
        window, given on the host's clock, is moved by the last frame against
        the read time and still finds the login."""
        ahead = 6 * 3600 * 1000
        cap = Capture()
        cap.traffic(BASE_MS + ahead, BASE_MS + ahead + 20_000)
        cap.syn(BASE_MS + ahead + 3_000, PORT)
        cap.syn_ack(BASE_MS + ahead + 3_002, PORT)
        self.assertEqual(
            self.report(cap, BASE_MS + 2_900, BASE_MS + 3_400, BASE_MS + 2_950,
                        BASE_MS + 20_000),
            (0, "syns=1 answered=1 covered=1 aligned=1 first_syn_ms=1794000003000"
                f" last_syn_ms=1794000003000 offset_ms={ahead} frames=43\n", ""))

    def test_stale_capture_and_a_late_answer(self) -> None:
        """The last frame 3 s staler than the read (traffic stopped), so the
        window moves 3 s too early -- past the slack -- and the guest answers
        the login's third SYN, 6 s in, after the moved window's end. The
        answer still counts (SYN-ACKs to the capture's end), and the
        misalignment is reported twice: the first SYN lands 3 s after the
        connect on the moved clock (aligned=0), and the capture no longer
        reaches back to the moved start (covered=0)."""
        cap = Capture()
        cap.traffic(BASE_MS, BASE_MS + 9_000)
        cap.syn(BASE_MS + 1_000, PORT)
        cap.syn(BASE_MS + 4_000, PORT)
        cap.syn(BASE_MS + 7_000, PORT)
        cap.syn_ack(BASE_MS + 7_001, PORT)
        self.assertEqual(
            self.report(cap, BASE_MS + 950, BASE_MS + 7_100, BASE_MS + 980,
                        BASE_MS + 12_000),
            (0, "syns=2 answered=1 covered=0 aligned=0 first_syn_ms=1794000004000"
                " last_syn_ms=1794000007000 offset_ms=-3000 frames=23\n", ""))

    def test_first_syn_disagrees_with_the_connect(self) -> None:
        """A port whose only SYNs come 5 s after the login connected (another
        connection's, or a misaligned clock): aligned=0, never evidence."""
        cap = Capture()
        cap.traffic(BASE_MS, BASE_MS + 20_000)
        cap.syn(BASE_MS + 6_000, PORT)
        cap.syn(BASE_MS + 9_000, PORT)
        self.assertEqual(
            self.report(cap, BASE_MS + 900, BASE_MS + 16_000, BASE_MS + 950, BASE_MS + 20_000),
            (0, "syns=2 answered=0 covered=1 aligned=0 first_syn_ms=1794000006000"
                " last_syn_ms=1794000009000 offset_ms=0 frames=43\n", ""))

    def test_exactly_two_syns(self) -> None:
        """A login lost with exactly two SYNs -- the first and one
        retransmit, 6 s apart, as QEMU's user network spaces them -- reports
        both times (live-flood's FAIL of 2026-11-14 read this shape)."""
        cap = Capture()
        cap.traffic(BASE_MS, BASE_MS + 20_000)
        cap.syn(BASE_MS + 1_104, PORT)
        cap.syn(BASE_MS + 7_104, PORT)
        self.assertEqual(
            self.report(cap, BASE_MS + 1_000, BASE_MS + 16_100, BASE_MS + 1_104,
                        BASE_MS + 20_000),
            (0, "syns=2 answered=0 covered=1 aligned=1 first_syn_ms=1794000001104"
                " last_syn_ms=1794000007104 offset_ms=0 frames=43\n", ""))

    def test_now_read_at_the_read(self) -> None:
        """NOW_MS `now`: the script's own clock at the read. A capture whose
        last frame is stamped with the host's time a moment ago reads an
        offset within a second of 0, and the login's SYN where it was sent;
        every other field exact."""
        now_ms = time.time_ns() // 1_000_000
        cap = Capture()
        cap.traffic(now_ms - 10_000, now_ms)
        cap.syn(now_ms - 5_000, PORT)
        cap.syn_ack(now_ms - 4_999, PORT)
        path = self.dir / "cap.pcap"
        cap.write(path)
        res = subprocess.run(
            [sys.executable, "-I", str(REPORTER), str(path), "10.0.2.15",
             str(GUEST_PORT), str(PORT), str(now_ms - 5_100), str(now_ms - 4_800),
             str(now_ms - 5_050), "now"],
            capture_output=True, text=True, check=False)
        m = re.fullmatch(r"syns=1 answered=1 covered=1 aligned=1 first_syn_ms=(\d+)"
                         r" last_syn_ms=(\d+) offset_ms=(-?\d+) frames=23\n", res.stdout)
        self.assertEqual((res.returncode, res.stderr, m is not None), (0, "", True),
                         res.stdout)
        assert m is not None
        self.assertLessEqual(abs(int(m.group(3))), 1000)

    def test_not_a_pcap(self) -> None:
        """A file that is not a capture: exit 2 and a reason, never a line of
        zeros."""
        path = self.dir / "cap.pcap"
        path.write_bytes(b"not a capture at all, just text")
        self.assertEqual(self.run_reporter(path, 0, 1, 0, 1),
                         (2, "", f"ssh-pcap-syns: {path} is not a pcap capture\n"))


class ReaderCases(unittest.TestCase):
    """pcap_tcp.read_capture on the header variants and a cut-off record."""

    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.path = Path(self._dir.name) / "cap.pcap"

    def tearDown(self) -> None:
        self._dir.cleanup()

    def write(self, endian: str, magic: int, nano: bool, cut: int = 0) -> None:
        """Two SYN frames (sport 50000, then 50001) at 1.000000500 s and
        2.25 s, in @endian with @magic; @cut bytes off the end."""
        frame_a = tcp_frame(HOST, GUEST, 50000, GUEST_PORT, SYN)
        frame_b = tcp_frame(HOST, GUEST, 50001, GUEST_PORT, SYN)
        out = struct.pack(f"{endian}IHHiIII", magic, 2, 4, 0, 0, 65535, 1)
        for sec, frac_ns, eth in ((1, 500, frame_a), (2, 250_000_000, frame_b)):
            frac = frac_ns if nano else frac_ns // 1000
            out += struct.pack(f"{endian}IIII", sec, frac, len(eth), len(eth)) + eth
        self.path.write_bytes(out[:len(out) - cut] if cut else out)

    def summary(self) -> str:
        """frames, first and last stamps (ns) and the segments' source ports."""
        cap = read_capture(self.path)
        if cap is None:
            return "not a pcap"
        ports = ",".join(str(s.sport) for s in cap.segments)
        return f"frames={cap.frames} first_ns={cap.first_ns} last_ns={cap.last_ns} ports={ports}"

    def test_big_endian_microseconds(self) -> None:
        """A big-endian capture reads the same as a little-endian one."""
        self.write(">", 0xA1B2C3D4, nano=False)
        self.assertEqual(self.summary(),
                         "frames=2 first_ns=1000000000 last_ns=2250000000 ports=50000,50001")

    def test_little_endian_nanoseconds(self) -> None:
        """A nanosecond capture keeps its sub-microsecond stamps."""
        self.write("<", 0xA1B23C4D, nano=True)
        self.assertEqual(self.summary(),
                         "frames=2 first_ns=1000000500 last_ns=2250000000 ports=50000,50001")

    def test_big_endian_nanoseconds(self) -> None:
        """Both variants at once."""
        self.write(">", 0xA1B23C4D, nano=True)
        self.assertEqual(self.summary(),
                         "frames=2 first_ns=1000000500 last_ns=2250000000 ports=50000,50001")

    def test_truncated_last_record(self) -> None:
        """A last record cut to 8 bytes (a capture still being written): the
        frame is counted but too short to be a segment, and nothing breaks."""
        self.write("<", 0xA1B2C3D4, nano=False, cut=46)
        self.assertEqual(self.summary(),
                         "frames=2 first_ns=1000000000 last_ns=2250000000 ports=50000")

    def test_truncated_inside_the_tcp_header(self) -> None:
        """Cut 10 bytes into the TCP header: Ethernet and IP are whole, the
        TCP header is not, so it is no segment either."""
        self.write("<", 0xA1B2C3D4, nano=False, cut=10)
        self.assertEqual(self.summary(),
                         "frames=2 first_ns=1000000000 last_ns=2250000000 ports=50000")


if __name__ == "__main__":
    unittest.main(verbosity=2)
