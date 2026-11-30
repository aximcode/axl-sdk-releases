#!/usr/bin/env python3
"""upload-gaps-cases.py -- lib/upload-gaps.py against synthetic captures.

Each case writes a small pcap the way QEMU's filter-dump does (Ethernet,
IPv4, TCP; microsecond stamps) and checks the analyser's exact output: the
bulk phase measured backwards from the data's end (handshake and teardown
out), wrap-safe signed sequence arithmetic, uploads judged by unique
sequence progress, a short upload reported and failed, and a reused
ephemeral port read as a new connection. Run by test-upload-gaps.sh.
"""
from __future__ import annotations

import importlib.util
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType

HERE = Path(__file__).resolve().parent
ANALYSER = HERE / "upload-gaps.py"
GUEST_PORT = 2222
MSS = 1460
SYN = 0x02
ACK = 0x10
PSH = 0x08


def load_analyser() -> ModuleType:
    """lib/upload-gaps.py as a module (its name has a hyphen)."""
    spec = importlib.util.spec_from_file_location("upload_gaps", ANALYSER)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {ANALYSER}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


UG = load_analyser()


class Capture:
    """A pcap being built: frames to GUEST_PORT from the host."""

    def __init__(self) -> None:
        self.records: list[bytes] = []

    def frame(self, t: float, sport: int, seq: int, length: int, flags: int = ACK | PSH) -> None:
        """One host->guest TCP segment at time @t carrying @length bytes."""
        tcp = struct.pack("!HHIIBBHHH", sport, GUEST_PORT, seq % (1 << 32), 1, 5 << 4,
                          flags, 65535, 0, 0) + b"\0" * length
        ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(tcp), 0, 0, 64, 6, 0,
                         bytes([10, 0, 2, 2]), bytes([10, 0, 2, 15])) + tcp
        eth = b"\x52\x54\x00\x12\x34\x56" + b"\x52\x55\x0a\x00\x02\x02" + b"\x08\x00" + ip
        sec = int(t)
        usec = int(round((t - sec) * 1e6))
        self.records.append(struct.pack("<IIII", sec, usec, len(eth), len(eth)) + eth)

    def write(self, path: Path) -> None:
        """The pcap: global header (microsecond, Ethernet) and the records."""
        header = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
        path.write_bytes(header + b"".join(self.records))


def stream(cap: Capture, sport: int, isn: int, t0: float, chunks: list[tuple[float, int]],
           syn: bool = True) -> int:
    """A SYN at @t0 (unless @syn is False) and then each (delay, length) chunk
    as one segment, in order; the next unsent sequence number."""
    if syn:
        cap.frame(t0, sport, isn, 0, SYN)
    seq = isn + 1
    t = t0
    for delay, length in chunks:
        t += delay
        cap.frame(t, sport, seq, length)
        seq += length
    return seq


def bulk(n: int, step: float = 0.001) -> list[tuple[float, int]]:
    """@n full-size segments @step seconds apart."""
    return [(step, MSS)] * n


UPLOAD = 20 * MSS


class UploadGapsCases(unittest.TestCase):
    """The analyser's exact report for each shape of connection."""

    def report(self, cap: Capture, upload: int = UPLOAD) -> tuple[int, list[str]]:
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "cap.pcap"
            cap.write(path)
            run = subprocess.run([sys.executable, "-I", str(ANALYSER), str(path), str(GUEST_PORT),
                                  str(upload)], capture_output=True, text=True, check=False)
        return run.returncode, run.stdout.splitlines()

    def test_handshake_and_teardown_are_outside_the_phase(self) -> None:
        # A KEXINIT-sized handshake segment (1456 against an MSS of 1460) and
        # slow handshake steps, then the upload, then a teardown whose round
        # trips are slow too: only the upload's 1 ms gaps are measured.
        cap = Capture()
        hs = [(0.0, 21), (0.4, 1456), (0.5, 48), (0.6, 600)]
        teardown = [(0.7, 64), (0.9, 96)]
        stream(cap, 40000, 1000, 10.0, hs + bulk(30) + teardown)
        rc, lines = self.report(cap)
        self.assertEqual(rc, 0)
        self.assertEqual(lines, ["UPLOAD-GAPS conn=40000 bytes=29200 segs=20 retransmits=0"
                                 " max_gap_ms=1.0 gap_at_s=0.000 span_s=0.019"])

    def test_a_retransmit_timeout_inside_the_phase_is_the_gap(self) -> None:
        # CONTROL: the stall the bound exists for -- 1.5 s, then the segment
        # sent again -- is seen.
        cap = Capture()
        seq = stream(cap, 40001, 5000, 10.0, bulk(12))
        cap.frame(10.012 + 1.5, 40001, seq - MSS, MSS)          # the retransmit
        stream(cap, 40001, seq - 1, 11.513, bulk(12), syn=False)
        rc, lines = self.report(cap)
        self.assertEqual(rc, 0)
        self.assertEqual(lines, ["UPLOAD-GAPS conn=40001 bytes=30660 segs=21 retransmits=1"
                                 " max_gap_ms=1500.0 gap_at_s=0.007 span_s=1.520"])

    def test_sequence_numbers_wrap_and_compare_signed(self) -> None:
        # An ISN 1000 bytes short of 2**32 wraps inside the upload, and a
        # segment from BEFORE the first data byte (seq < seq0) neither ends
        # the phase nor counts as 4 GiB of progress.
        cap = Capture()
        isn = (1 << 32) - 1000
        stream(cap, 40002, isn, 10.0, bulk(25))
        cap.frame(10.03, 40002, isn - 5000, MSS)
        rc, lines = self.report(cap)
        self.assertEqual(rc, 0)
        self.assertEqual(lines, ["UPLOAD-GAPS conn=40002 bytes=29200 segs=20 retransmits=0"
                                 " max_gap_ms=1.0 gap_at_s=0.000 span_s=0.019"])

    def test_retransmits_do_not_make_an_upload(self) -> None:
        # 30 segments' worth of length, but only 10 MSS of sequence progress:
        # no upload, so nothing to report -- and the run fails.
        cap = Capture()
        cap.frame(10.0, 40003, 1, 0, SYN)
        for i in range(30):
            cap.frame(10.0 + i * 0.001, 40003, 2 + (i % 10) * MSS, MSS)
        # The message names the capture's path, so this one runs it here.
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "cap.pcap"
            cap.write(path)
            run = subprocess.run([sys.executable, "-I", str(ANALYSER), str(path), str(GUEST_PORT),
                                  str(UPLOAD)], capture_output=True, text=True, check=False)
            self.assertEqual(run.returncode, 1)
            self.assertEqual(run.stdout, f"ERROR: {path} holds no upload of {UPLOAD}+ bytes"
                                         f" to port {GUEST_PORT}\n")

    def test_a_short_upload_is_reported_and_fails(self) -> None:
        # Progress reaches the upload size only with the teardown counted;
        # the data alone falls 160 bytes short.
        cap = Capture()
        data = UPLOAD - 160
        chunks = bulk(data // MSS) + [(0.001, data % MSS)] + [(0.2, 200), (0.2, 200)]
        stream(cap, 40004, 7, 10.0, chunks)
        rc, lines = self.report(cap)
        self.assertEqual(rc, 1)
        self.assertEqual(lines, [f"UPLOAD-SHORT conn=40004 data_bytes={data} want={UPLOAD}"])

    def test_a_reused_port_is_a_new_connection(self) -> None:
        # Two uploads from one ephemeral port, a SYN between them: two lines,
        # and the 5 s between them is in neither.
        cap = Capture()
        stream(cap, 40005, 100, 10.0, bulk(22))
        stream(cap, 40005, 900000, 15.0, bulk(22, 0.002))
        rc, lines = self.report(cap)
        self.assertEqual(rc, 0)
        self.assertEqual(lines, [
            "UPLOAD-GAPS conn=40005 bytes=29200 segs=20 retransmits=0"
            " max_gap_ms=1.0 gap_at_s=0.000 span_s=0.019",
            "UPLOAD-GAPS conn=40005 bytes=29200 segs=20 retransmits=0"
            " max_gap_ms=2.0 gap_at_s=0.000 span_s=0.038",
        ])

    def test_rel_is_signed_and_wrap_safe(self) -> None:
        # Function level: the arithmetic every window test rests on.
        self.assertEqual(UG.rel(5, 10), -5)
        self.assertEqual(UG.rel(3, (1 << 32) - 2), 5)
        self.assertEqual(UG.rel((1 << 32) - 2, 3), -5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
