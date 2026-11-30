#!/usr/bin/env python3
# axl-desc: extract the UEFI Shell from a firmware volume image
# extract-fv-shell.py -- pull the UEFI Shell PE32 out of an OVMF/AAVMF
# firmware image, with zero external dependencies (Python stdlib only).
#
# Why this exists: run-qemu.sh needs a Shell.efi on the ESP so the guest
# boots a shell and runs startup.nsh. When the host has no EDK2 build, no
# distro Shell package, and no `uefiextract` (e.g. a stock Ubuntu / WSL /
# CI box -- Ubuntu's `ovmf` ships no standalone Shell, and uefiextract is
# not an apt package), nothing could stage a shell, the disk boot failed,
# and a guest NIC's PXE attempts timed out before any fallback ran. The
# shell, however, already lives inside every OVMF/AAVMF DXE firmware
# volume; this parser walks the EDK2 FV/FFS/section tree (decompressing
# the LZMA-wrapped DXE volume) and writes out the Shell PE32 -- the same
# bytes `uefiextract <fd> <shell-guid>` would yield, but with no tool to
# install.
#
# Scope: handles the encapsulation OVMF/AAVMF actually use -- nested
# firmware volumes, LZMA GUIDED sections, and uncompressed/COMPRESSION
# (type none) section streams. Tiano/UEFI-compressed and other GUIDED
# codecs are not decoded here; for such firmware the caller falls back to
# uefiextract. Exit 0 + output written on success, non-zero otherwise.
#
# walk_image is also the driver check's walker (axl-firmware-select.py):
# what it found, and the FIRST part it could not read -- an undecodable
# section, an LZMA section past the decode budget, a malformed structure --
# so an image is said to lack a driver only when all of it was read (the
# shared golden, test/integration/fixtures/firmware-volumes/).

from __future__ import annotations

import argparse
import lzma
import struct
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

# axl_version.py is staged beside this script. These tools are run by
# absolute path from the `axl` dispatcher rather than imported as a
# package, so their own directory is not already on sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from axl_version import version_string  # noqa: E402

# EFI Shell file GUID (gUefiShellFileGuid) -- same across EDK2 builds.
SHELL_GUID = uuid.UUID("7C04A583-9E3E-4F1C-AD65-E05268D0B4D1")
# LZMA_CUSTOM_DECOMPRESS_GUID -- GUIDED-section codec OVMF uses for DXEFV.
LZMA_GUID = uuid.UUID("EE4E5898-3914-4259-9D6E-DC7BD79403CF")
# The file systems whose volumes hold FFS files: anything else (a variable
# store) is not walked, and an image with none is no firmware volume.
FFS_FILE_SYSTEMS = (
    uuid.UUID("8C8CE578-8A3D-4F1C-9935-896185C32DD3"),  # FFS2
    uuid.UUID("5473C07A-3DCB-4DCA-BD6F-1E9689E7349A"),  # FFS3
)

FVH_SIGNATURE = b"_FVH"  # at offset 40 of EFI_FIRMWARE_VOLUME_HEADER

# EFI_SECTION types we care about.
SECTION_COMPRESSION = 0x01
SECTION_GUID_DEFINED = 0x02
SECTION_PE32 = 0x10
SECTION_TE = 0x12
SECTION_FIRMWARE_VOLUME_IMAGE = 0x17

# Attribute bits.
FFS_ATTRIB_LARGE_FILE = 0x01
GUIDED_PROCESSING_REQUIRED = 0x01
FFS_FILETYPE_PAD = 0xF0

# The decode budget, axlvmpool's (crates/axlvmpool-launch/src/shell.rs): at
# most 64 MiB of output from one LZMA section, and 128 MiB for the whole
# walk. OVMF's DXE volume decodes to about 12 MiB, AAVMF's under 16.
MAX_DECODED = 64 << 20
DECODE_BUDGET = 128 << 20
LZMA_MEMLIMIT = 256 << 20

# What could not be read, exactly as the shared golden test names it
# (test/integration/fixtures/firmware-volumes/expected-drivers.txt).
KIND_TIANO = "a Tiano-compressed section"
KIND_LZMA_BROKEN = "an LZMA section that does not decode"
KIND_LZMA_BUDGET = "an LZMA section past the decode budget"


def kind_guided(codec: uuid.UUID) -> str:
    """The golden's kind for a GUID-defined section it cannot decode."""
    return f"a GUID-defined section with codec {str(codec).upper()} that needs processing"


@dataclass
class Walk:
    """What one walk of an image found: every FFS file GUID, how many FFS
    volumes, and the FIRST part it could not read, in depth-first walk order
    (a section it cannot decode, or a structure that does not parse) -- so a
    driver it did not find is "absent" only when ``unread`` is None."""
    guids: set[uuid.UUID] = field(default_factory=lambda: set[uuid.UUID]())
    volumes: int = 0
    unread: str | None = None
    spent: int = 0
    budget: int = DECODE_BUDGET
    max_decoded: int = MAX_DECODED

    def note(self, kind: str) -> None:
        """Record a part not read; the first one met is the one said."""
        if self.unread is None:
            self.unread = kind


def _align(value: int, boundary: int) -> int:
    return (value + boundary - 1) & ~(boundary - 1)


def _lzma_decode(payload: bytes, w: Walk) -> bytes | None:
    """EDK2's GUIDED-LZMA payload (13-byte .lzma header, then the stream:
    FORMAT_ALONE), decoded within the budget. None, the kind noted on @w,
    when it does not decode or would decode past the budget -- refused
    whole. Every output byte decoded counts against the walk's budget,
    whether the section then breaks or is refused (one byte past the cap is
    read to tell "at the limit" from "over")."""
    cap = min(w.max_decoded, w.budget - w.spent)
    out = bytearray()
    d = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE, memlimit=LZMA_MEMLIMIT)
    data = payload
    try:
        while not d.eof:
            chunk = d.decompress(data, max_length=cap + 1 - len(out))
            data = b""
            out += chunk
            if len(out) > cap:
                w.spent += len(out)
                w.note(KIND_LZMA_BUDGET)
                return None
            if not chunk and d.needs_input:
                break  # the stream ended before it was complete
    except (lzma.LZMAError, EOFError, ValueError):
        w.spent += len(out)
        w.note(KIND_LZMA_BROKEN)
        return None
    w.spent += len(out)
    if not d.eof:
        w.note(KIND_LZMA_BROKEN)
        return None
    return bytes(out)


def _iter_ffs_files(fv: bytes, w: Walk) -> Iterator[tuple[uuid.UUID, int, bytes]]:
    # Yield (file_guid, file_type, file_data) for each real FFS file in an FV.
    if len(fv) < 0x48 or fv[40:44] != FVH_SIGNATURE:
        w.note("a firmware volume header is shorter than its own size")
        return
    if uuid.UUID(bytes_le=fv[16:32]) not in FFS_FILE_SYSTEMS:
        return  # a variable store, not files
    w.volumes += 1
    header_len = struct.unpack_from("<H", fv, 48)[0]
    ext_header_off = struct.unpack_from("<H", fv, 52)[0]
    if ext_header_off:
        if ext_header_off + 20 > len(fv):
            w.note("a firmware volume's extended header points past its end")
            return
        # EFI_FIRMWARE_VOLUME_EXT_HEADER: FvName[16] + ExtHeaderSize[4].
        ext_size = struct.unpack_from("<I", fv, ext_header_off + 16)[0]
        start = ext_header_off + ext_size
    else:
        start = header_len
    pos = _align(start, 8)
    while pos + 24 <= len(fv):
        name = fv[pos : pos + 16]
        file_type = fv[pos + 18]
        attrib = fv[pos + 19]
        size24 = fv[pos + 20] | (fv[pos + 21] << 8) | (fv[pos + 22] << 16)
        if fv[pos : pos + 24] == b"\xff" * 24 or (
                size24 == 0xFFFFFF and not (attrib & FFS_ATTRIB_LARGE_FILE)):
            # Erased free space -- end of files. Its attrib byte is 0xFF too,
            # LARGE_FILE among the bits, so the header itself says so first.
            break
        header = 24
        file_size = size24
        if attrib & FFS_ATTRIB_LARGE_FILE:
            if pos + 32 > len(fv):
                # A real (non-erased) LARGE header cut short. A real AAVMF's
                # DXE volume ends in 24 ERASED bytes, whose 0xFF attrib has
                # LARGE_FILE set -- the erased test above ends the files
                # first, so that shape never reaches here.
                w.note("a LARGE_FILE header's 8-byte size runs past its firmware volume")
                break
            file_size = struct.unpack_from("<Q", fv, pos + 24)[0]
            header = 32
        if file_size < header:
            w.note("a file's size is smaller than its header")
            break
        if pos + file_size > len(fv):
            w.note("a file runs past its firmware volume")
            break
        if file_type != FFS_FILETYPE_PAD and name != b"\xff" * 16:
            yield uuid.UUID(bytes_le=name), file_type, fv[pos + header : pos + file_size]
        pos = _align(pos + file_size, 8)


def _iter_sections(blob: bytes, w: Walk) -> Iterator[tuple[int, bytes, int]]:
    # Yield (section_type, whole_section_bytes, body_offset) for a section stream.
    pos = 0
    while pos + 4 <= len(blob):
        size24 = blob[pos] | (blob[pos + 1] << 8) | (blob[pos + 2] << 16)
        section_type = blob[pos + 3]
        if size24 == 0xFFFFFF:
            if pos + 8 > len(blob):
                w.note("a section's extended size runs past its stream")
                return
            size = struct.unpack_from("<I", blob, pos + 4)[0]
            body_off = 8
        else:
            size = size24
            body_off = 4
        if size < body_off:
            w.note("a section's size is smaller than its header")
            return
        if pos + size > len(blob):
            w.note("a section runs past its stream")
            return
        yield section_type, blob[pos : pos + size], body_off
        pos = _align(pos + size, 4)


def _walk_sections(blob: bytes, file_guid: uuid.UUID, w: Walk) -> Iterator[tuple[uuid.UUID, int, bytes]]:
    # Yield (file_guid, section_type, body) for every section in a stream,
    # depth first: a section's contents (a decoded stream, a nested volume)
    # before the next section -- each nested file under its own GUID.
    for section_type, section, body_off in _iter_sections(blob, w):
        yield file_guid, section_type, section[body_off:]
        if section_type == SECTION_GUID_DEFINED:
            if len(section) < body_off + 20:
                w.note("a GUID_DEFINED section is shorter than its header")
                continue
            codec = uuid.UUID(bytes_le=section[body_off : body_off + 16])
            data_off = struct.unpack_from("<H", section, body_off + 16)[0]
            attrs = struct.unpack_from("<H", section, body_off + 18)[0]
            if data_off > len(section):
                w.note("a GUID_DEFINED section's data offset points past its end")
                continue
            payload = section[data_off:]
            decoded = _lzma_decode(payload, w) if codec == LZMA_GUID else None
            if decoded is None:
                if attrs & GUIDED_PROCESSING_REQUIRED:
                    if codec != LZMA_GUID:
                        w.note(kind_guided(codec))
                    continue
                decoded = payload  # processing not required: data is raw sections
            yield from _walk_sections(decoded, file_guid, w)
        elif section_type == SECTION_COMPRESSION:
            if len(section) < body_off + 5:
                w.note("a COMPRESSION section is shorter than its header")
                continue
            if section[body_off + 4] == 0:  # not compressed: a raw section stream
                yield from _walk_sections(section[body_off + 5 :], file_guid, w)
            else:
                w.note(KIND_TIANO)
        elif section_type == SECTION_FIRMWARE_VOLUME_IMAGE:
            yield from _walk_fv(section[body_off:], w)


def _walk_fv(fv: bytes, w: Walk) -> Iterator[tuple[uuid.UUID, int, bytes]]:
    for file_guid, _file_type, file_data in _iter_ffs_files(fv, w):
        w.guids.add(file_guid)
        yield from _walk_sections(file_data, file_guid, w)


def _iter_top_level_fvs(data: bytes) -> Iterator[bytes]:
    # A .fd image is one or more concatenated firmware volumes; locate each
    # by its _FVH signature and hand the slice to the recursive search.
    pos = 0
    while pos + 0x40 <= len(data):
        if data[pos + 40 : pos + 44] == FVH_SIGNATURE:
            fv_len = struct.unpack_from("<Q", data, pos + 32)[0]
            header_len = struct.unpack_from("<H", data, pos + 48)[0]
            if header_len >= 0x48 and fv_len >= header_len and pos + fv_len <= len(data):
                yield data[pos : pos + fv_len]
                pos = _align(pos + fv_len, 8)
                continue
        pos += 16


def walk_firmware(data: bytes, w: Walk | None = None) -> Iterator[tuple[uuid.UUID, int, bytes]]:
    """(file GUID, section type, body) for every section of every FFS file,
    at any depth, in a firmware image's bytes; what the walk found and could
    not read is recorded on @w."""
    walk = w if w is not None else Walk()
    for fv in _iter_top_level_fvs(data):
        yield from _walk_fv(fv, walk)


def extract_shell(firmware: Path) -> bytes | None:
    for file_guid, section_type, body in walk_firmware(firmware.read_bytes()):
        if file_guid == SHELL_GUID and section_type in (SECTION_PE32, SECTION_TE) \
                and body[:2] == b"MZ":
            return body
    return None


def walk_image(firmware: Path) -> Walk:
    """The whole walk of a firmware image -- its FFS file GUIDs (which
    drivers it carries), FFS volumes, and the first part not read
    (scripts/axl-firmware-select.py's driver check)."""
    w = Walk()
    for _ in walk_firmware(firmware.read_bytes(), w):
        pass
    return w


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--version", action="version",
        version=f"extract-fv-shell {version_string()}")
    parser.add_argument("firmware", type=Path, help="OVMF/AAVMF firmware .fd image")
    parser.add_argument("-o", "--output", type=Path, required=True, help="write Shell.efi here")
    args = parser.parse_args()

    if not args.firmware.is_file():
        print(f"error: firmware not found: {args.firmware}", file=sys.stderr)
        return 2

    shell = extract_shell(args.firmware)
    if shell is None:
        print(f"error: no Shell PE32 found in {args.firmware}", file=sys.stderr)
        return 1

    args.output.write_bytes(shell)
    return 0


if __name__ == "__main__":
    sys.exit(main())
