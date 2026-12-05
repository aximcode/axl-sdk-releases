#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AximCode
"""Cut the EFI driver image out of a PCI option ROM file, expanded.

A PCI expansion ROM is a chain of images, each starting 0x55 0xAA with a PCI
data structure ("PCIR") naming its code type and length; an EFI image (code
type 3) carries a header naming its machine type, whether its payload is
compressed (1 = the UEFI compression algorithm), and where the payload starts.
QEMU's efi-<nic>.rom is a legacy PXE image followed by such an EFI image.

    efi-rom-image.py ROM MACHINE OUT
        the driver of the first EFI image for MACHINE (hex, e.g. 8664) into
        OUT, expanded when its payload is UEFI-compressed
    efi-rom-image.py --ipxe-verdict ROM
        whether the iPXE of ROM's x64 driver restores the TPL it was entered
        at (upstream e10a40d41f, in v1.21.1), judged by the version string
        it carries (its product_version): "fixed: V", "stale: V" or
        "unknown: V" (an unversioned build naming a commit not known here)
    efi-rom-image.py --decompress [--tiano] IN OUT
        a raw UEFI- (or, with --tiano, Tiano-) compressed stream, as
        `TianoCompress -d --uefi` (or `-d`) expands it
    efi-rom-image.py --stub-rom VERSION OUT
        a one-image ROM, its x64 driver uncompressed, carrying iPXE VERSION:
        what the tests judge in place of a real one

Exit 1, saying why, on a ROM with no such image, a malformed one, a stream
that does not decode, or a driver with no iPXE version; 2 on a usage error.

THE DECOMPRESSOR is a port of EDK2's MdePkg/Library/BaseUefiDecompressLib
(UefiDecompress.c, BSD-2-Clause-Patent: Copyright (c) 2006 - 2018, Intel
Corporation): LZ77 matches coded by static Huffman tables sent per block. In
the tree because no distribution packages a decoder Ubuntu ships -- EDK2's
TianoCompress is AlmaLinux's edk2-tools and nothing on Ubuntu 26.04 -- and
every Python one (uefi_firmware, chipsec) wraps that C file in an extension
module that PyPI alone carries. Version 1 is the UEFI algorithm (a 4-bit
position-set count, what option ROMs use), version 2 Tiano's (5-bit).
"""

from __future__ import annotations

import re
import struct
import sys
from pathlib import Path

ROM_SIG = b"\x55\xaa"
PCIR_PTR_OFF = 0x18
EFI_SIG = 0x0EF1
CODE_TYPE_EFI = 3
LAST_IMAGE = 0x80
MACHINE_X64 = 0x8664

# UefiDecompress.c's constants.
BITBUFSIZ = 32
MAXMATCH = 256
THRESHOLD = 3
CODE_BIT = 16
NC = 0xFF + MAXMATCH + 2 - THRESHOLD    # 510 literal/length codes
CBIT = 9
MAXPBIT = 5
TBIT = 5
MAXNP = (1 << MAXPBIT) - 1
NT = CODE_BIT + 3
NPT = max(NT, MAXNP)
NODES = 2 * NC - 1
MASK32 = 0xFFFFFFFF

# iPXE: upstream e10a40d41f ("[efi] Avoid dropping below TPL as at entry to
# iPXE", 2020-11-20) is the fix; v1.21.1 is the first release holding it
# (v1.20.1 does not: QEMU 10.0.0's ROMs are 1.20.1+ (g4bd0)). A build from a
# tarball, outside a git checkout, reports 1.0.0 whatever it is (iPXE's
# src/Makefile), so its version cannot tell; these are commits it may name in
# its place, each checked to descend from e10a40d41f (GitHub's compare API:
# e10a40d41f...COMMIT is "ahead").
FIXED_RELEASE = (1, 21, 1)
UNVERSIONED = (1, 0, 0)
FIXED_COMMITS = {
    "de8a0821": "AlmaLinux/RHEL/Fedora ipxe-roms-qemu 20240119",
}
# The version follows product_short_name "iPXE" in the driver's data.
VERSION_RE = re.compile(rb"iPXE\x00+(\d+)\.(\d+)\.(\d+)([\x20-\x7e]*)\x00")


class _Bits:
    """UefiDecompress.c's bit reader: a 32-bit window over the stream, the
    stream padded with zero bytes past its end (as FillBuf does)."""

    def __init__(self, src: bytes) -> None:
        self.src = src
        self.pos = 0
        self.buf = 0
        self.sub = 0
        self.count = 0
        self.past = 0    # zero bytes fed past the end
        self.fill(BITBUFSIZ)

    def fill(self, n: int) -> None:
        self.buf = (self.buf << n) & MASK32
        while n > self.count:
            n -= self.count
            self.buf |= (self.sub << n) & MASK32
            if self.pos < len(self.src):
                self.sub = self.src[self.pos]
                self.pos += 1
            else:
                self.sub = 0
                self.past += 1
            self.count = 8
        self.count -= n
        self.buf |= self.sub >> self.count

    def get(self, n: int) -> int:
        out = self.buf >> (BITBUFSIZ - n)
        self.fill(n)
        return out


class _Decoder:
    """One stream's state: the Huffman tables of the current block."""

    def __init__(self, src: bytes, pbit: int) -> None:
        self.bits = _Bits(src)
        self.pbit = pbit
        self.left = [0] * NODES
        self.right = [0] * NODES
        self.c_len = [0] * NC
        self.pt_len = [0] * NPT
        self.c_table = [0] * 4096
        self.pt_table = [0] * 256
        self.block = 0

    def make_table(self, nchar: int, bitlen: list[int], tablebits: int, table: list[int]) -> None:
        """MakeTable: the decode table for @bitlen's canonical code; a code
        that does not fill the 16-bit space exactly is a corrupt stream."""
        count = [0] * 17
        for i in range(nchar):
            if bitlen[i] > 16:
                raise ValueError("a code length over 16 bits")
            count[bitlen[i]] += 1
        start = [0] * 18
        for i in range(1, 17):
            start[i + 1] = (start[i] + (count[i] << (16 - i))) & 0xFFFF
        if start[17] != 0:
            raise ValueError("a Huffman table that does not fill its code space")
        jutbits = 16 - tablebits
        weight = [0] * 17
        for i in range(1, tablebits + 1):
            start[i] >>= jutbits
            weight[i] = 1 << (tablebits - i)
        for i in range(tablebits + 1, 17):
            weight[i] = 1 << (16 - i)
        index = start[tablebits + 1] >> jutbits
        if index != 0:
            for i in range(index, 1 << tablebits):
                table[i] = 0
        avail = nchar
        mask = 1 << (15 - tablebits)
        for char in range(nchar):
            length = bitlen[char]
            if length == 0:
                continue
            nextcode = (start[length] + weight[length]) & 0xFFFF
            if length <= tablebits:
                if start[length] >= nextcode or nextcode > (1 << tablebits):
                    raise ValueError("a Huffman table entry out of range")
                for i in range(start[length], nextcode):
                    table[i] = char
            else:
                index3 = start[length]
                arr, at = table, index3 >> jutbits
                for _ in range(length - tablebits):
                    if arr[at] == 0 and avail < NODES:
                        self.right[avail] = self.left[avail] = 0
                        arr[at] = avail
                        avail += 1
                    if arr[at] < NODES:
                        node = arr[at]
                        arr, at = (self.right, node) if index3 & mask else (self.left, node)
                    index3 = (index3 << 1) & 0xFFFF
                arr[at] = char
            start[length] = nextcode

    def _walk(self, val: int, limit: int, skip: int) -> int:
        """Follow the tree below a table entry @val that is >= @limit."""
        mask = 1 << (BITBUFSIZ - 1 - skip)
        while val >= limit:
            if mask == 0:
                raise ValueError("a code longer than the bit window")
            val = self.right[val] if self.bits.buf & mask else self.left[val]
            mask >>= 1
        return val

    def read_pt_len(self, nn: int, nbit: int, special: int) -> None:
        b = self.bits
        number = b.get(nbit)
        if number == 0:
            char = b.get(nbit)
            self.pt_table[:] = [char] * 256
            self.pt_len[:nn] = [0] * nn
            return
        if number > nn:
            raise ValueError("more code lengths than codes")
        i = 0
        while i < number and i < NPT:
            char = b.buf >> (BITBUFSIZ - 3)
            if char == 7:
                mask = 1 << (BITBUFSIZ - 1 - 3)
                while mask & b.buf:
                    mask >>= 1
                    char += 1
            b.fill(3 if char < 7 else char - 3)
            self.pt_len[i] = char
            i += 1
            if i == special:
                zeros = b.get(2)
                while zeros > 0 and i < NPT:
                    self.pt_len[i] = 0
                    i += 1
                    zeros -= 1
        while i < nn and i < NPT:
            self.pt_len[i] = 0
            i += 1
        self.make_table(nn, self.pt_len, 8, self.pt_table)

    def read_c_len(self) -> None:
        b = self.bits
        number = b.get(CBIT)
        if number == 0:
            char = b.get(CBIT)
            self.c_len[:] = [0] * NC
            self.c_table[:] = [char] * 4096
            return
        i = 0
        while i < number and i < NC:
            char = self.pt_table[b.buf >> (BITBUFSIZ - 8)]
            if char >= NT:
                char = self._walk(char, NT, 8)
            b.fill(self.pt_len[char])
            if char <= 2:
                if char == 0:
                    zeros = 1
                elif char == 1:
                    zeros = b.get(4) + 3
                else:
                    zeros = b.get(CBIT) + 20
                while zeros > 0 and i < NC:
                    self.c_len[i] = 0
                    i += 1
                    zeros -= 1
            else:
                self.c_len[i] = char - 2
                i += 1
        while i < NC:
            self.c_len[i] = 0
            i += 1
        self.make_table(NC, self.c_len, 12, self.c_table)

    def decode_c(self) -> int:
        b = self.bits
        if self.block == 0:
            self.block = b.get(16)
            self.read_pt_len(NT, TBIT, 3)
            self.read_c_len()
            self.read_pt_len(MAXNP, self.pbit, -1)
        self.block -= 1
        idx = self.c_table[b.buf >> (BITBUFSIZ - 12)]
        if idx >= NC:
            idx = self._walk(idx, NC, 12)
        b.fill(self.c_len[idx])
        return idx

    def decode_p(self) -> int:
        b = self.bits
        val = self.pt_table[b.buf >> (BITBUFSIZ - 8)]
        if val >= MAXNP:
            val = self._walk(val, MAXNP, 8)
        b.fill(self.pt_len[val])
        if val > 1:
            val = (1 << (val - 1)) + b.get(val - 1)
        return val


def decompress(data: bytes, version: int = 1) -> bytes:
    """Expand a UEFI (@version 1) or Tiano (2) compressed stream: an 8-byte
    header (compressed size, original size; little-endian) and the bits. A
    stream that is truncated or does not decode raises ValueError."""
    if version not in (1, 2):
        raise ValueError(f"no compression version {version}")
    if len(data) < 8:
        raise ValueError(f"a {len(data)}-byte stream is shorter than its 8-byte header")
    comp_size, orig_size = struct.unpack_from("<II", data)
    if comp_size + 8 > len(data):
        raise ValueError(f"the header names {comp_size} compressed bytes; {len(data) - 8} follow it")
    d = _Decoder(data[8:8 + comp_size], 4 if version == 1 else 5)
    out = bytearray()
    while len(out) < orig_size:
        c = d.decode_c()
        if c < 256:
            out.append(c)
            continue
        length = c - (0xFF + 1 - THRESHOLD)
        src = len(out) - d.decode_p() - 1
        if src < 0:
            raise ValueError(f"a match {-src} bytes before the start of the output")
        for _ in range(min(length, orig_size - len(out))):
            out.append(out[src])
            src += 1
    # The window reads 4 bytes ahead of the bits decoded: past that, the
    # output was made of padding, not of the stream.
    if d.bits.past > BITBUFSIZ // 8:
        raise ValueError(f"the stream ran out {d.bits.past - BITBUFSIZ // 8} bytes before its "
                         f"{orig_size}-byte output was complete")
    return bytes(out)


def find_efi_payload(rom: bytes, machine: int) -> tuple[bytes, bool]:
    """The payload of the first EFI image for @machine, and whether it is compressed."""
    off = 0
    while off + 0x1A <= len(rom):
        if rom[off:off + 2] != ROM_SIG:
            raise ValueError(f"no ROM signature at offset {off:#x}")
        pcir = off + struct.unpack_from("<H", rom, off + PCIR_PTR_OFF)[0]
        if rom[pcir:pcir + 4] != b"PCIR":
            raise ValueError(f"no PCIR structure at offset {pcir:#x}")
        length = struct.unpack_from("<H", rom, pcir + 0x10)[0] * 512
        code_type = rom[pcir + 0x14]
        indicator = rom[pcir + 0x15]
        if length == 0:
            raise ValueError(f"zero-length image at offset {off:#x}")
        if code_type == CODE_TYPE_EFI:
            sig, _subsys, mach, comp = struct.unpack_from("<IHHH", rom, off + 4)
            payload_off = struct.unpack_from("<H", rom, off + 0x16)[0]
            if sig == EFI_SIG and mach == machine:
                return rom[off + payload_off:off + length], comp == 1
        if indicator & LAST_IMAGE:
            break
        off += length
    raise ValueError(f"no EFI image for machine {machine:#x}")


def efi_driver(rom: bytes, machine: int) -> bytes:
    """The driver of @rom's first EFI image for @machine, expanded."""
    payload, compressed = find_efi_payload(rom, machine)
    return decompress(payload) if compressed else payload


def ipxe_version(driver: bytes) -> str:
    """The iPXE version string @driver carries."""
    m = VERSION_RE.search(driver)
    if m is None:
        raise ValueError("no iPXE version string in its driver")
    return b".".join(m.group(1, 2, 3)).decode() + m.group(4).decode()


def ipxe_verdict(version: str) -> str:
    """"fixed", "stale" or "unknown" for an iPXE @version string."""
    m = re.match(r"(\d+)\.(\d+)\.(\d+)", version)
    if m is None:
        return "unknown"
    v = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    if v == UNVERSIONED:
        named = re.findall(r"\(g?([0-9a-f]{4,40})\)", version)
        return "fixed" if any(c in FIXED_COMMITS for c in named) else "unknown"
    return "fixed" if v >= FIXED_RELEASE else "stale"


def stub_rom(version: str) -> bytes:
    """A one-image option ROM whose uncompressed x64 EFI driver carries
    @version where iPXE keeps its own: the stand-in the tests judge."""
    driver = b"MZ" + bytes(62) + b"iPXE" + bytes(12) + version.encode() + b"\x00"
    payload_off = 0x40
    size = -(-(payload_off + len(driver)) // 512) * 512
    hdr = struct.pack("<2sHIHHH8sHH", ROM_SIG, size // 512, EFI_SIG, 0x0B, MACHINE_X64, 0,
                      bytes(8), payload_off, 0x1C)
    pcir = struct.pack("<4sHHHHB3sHHBBH", b"PCIR", 0x8086, 0x100E, 0, 0x18, 3, b"\x00\x00\x02",
                       size // 512, 0, CODE_TYPE_EFI, LAST_IMAGE, 0)
    rom = hdr + bytes(0x1C - len(hdr)) + pcir
    return (rom + bytes(payload_off - len(rom)) + driver).ljust(size, b"\x00")


USAGE = ("usage: efi-rom-image.py ROM MACHINE OUT | --ipxe-verdict ROM"
         " | --decompress [--tiano] IN OUT | --stub-rom VERSION OUT")


def main(argv: list[str]) -> int:
    args = argv[1:]
    subject = next((a for a in args if not a.startswith("--")), "")
    try:
        if args[:1] == ["--decompress"] and len(args) == 3:
            Path(args[2]).write_bytes(decompress(Path(args[1]).read_bytes(), 1))
        elif args[:2] == ["--decompress", "--tiano"] and len(args) == 4:
            Path(args[3]).write_bytes(decompress(Path(args[2]).read_bytes(), 2))
        elif args[:1] == ["--ipxe-verdict"] and len(args) == 2:
            version = ipxe_version(efi_driver(Path(args[1]).read_bytes(), MACHINE_X64))
            print(f"{ipxe_verdict(version)}: {version}")
        elif args[:1] == ["--stub-rom"] and len(args) == 3:
            Path(args[2]).write_bytes(stub_rom(args[1]))
        elif len(args) == 3 and not args[0].startswith("--"):
            Path(args[2]).write_bytes(efi_driver(Path(args[0]).read_bytes(), int(args[1], 16)))
        else:
            print(USAGE, file=sys.stderr)
            return 2
    except (ValueError, OSError) as e:
        print(f"{subject}: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
