#!/usr/bin/env python3
"""Write a minimal firmware image holding FFS files of the given GUIDs.

One uncompressed firmware volume, each file a PE32 section whose body starts
"MZ" -- the shape scripts/extract-fv-shell.py walks, without the LZMA layer a
real OVMF wraps its DXE volume in. test-firmware-select.sh uses it to give a
descriptor's executable the drivers the firmware rule requires (or not).

Usage: make-fv-fixture.py OUT [--truncated-large] [--erased-tail] [--short-guided] [GUID...]

--truncated-large ends the volume with a (non-erased) file header that says
LARGE_FILE but stops before its 8-byte size: malformed, a part not read.
--erased-tail ends the volume with exactly 24 bytes of 0xFF -- the shape a
real AAVMF's DXE volume ends in: erased free space, whose attrib byte (0xFF)
has the LARGE_FILE bit set, so a walker that reads the attributes first
takes it for a LARGE file whose size runs past the end.
--short-guided adds a file whose one section says GUID_DEFINED but is 8
bytes long, shorter than that section's own 24-byte header: a malformed
image, which a reader must report as unparseable, not as holding no drivers.
"""

from __future__ import annotations

import struct
import sys
import uuid
from pathlib import Path

FV_HEADER_LEN = 0x48
FFS_FILETYPE_DRIVER = 0x07
SECTION_PE32 = 0x10
SECTION_GUID_DEFINED = 0x02
FFS2 = uuid.UUID("8C8CE578-8A3D-4F1C-9935-896185C32DD3")


def ffs_file(guid: uuid.UUID, short_guided: bool = False) -> bytes:
    """One FFS file: a 24-byte header, then a PE32 section -- or, with
    @short_guided, a GUID_DEFINED section too short for its own header."""
    if short_guided:
        section = struct.pack("<I", 8 | (SECTION_GUID_DEFINED << 24)) + b"\0" * 4
    else:
        body = b"MZ" + b"\0" * 14
        section = struct.pack("<I", (len(body) + 4) | (SECTION_PE32 << 24)) + body
    size = 24 + len(section)
    header = guid.bytes_le + b"\0\0" + bytes([FFS_FILETYPE_DRIVER, 0]) \
        + size.to_bytes(3, "little") + b"\xf8"
    data = header + section
    return data + b"\xff" * (-len(data) % 8)


def firmware(guids: list[uuid.UUID], truncated_large: bool = False,
             short_guided: bool = False, erased_tail: bool = False) -> bytes:
    """A firmware volume of those files, padded to a 4 KiB image."""
    files = b"".join(ffs_file(g) for g in guids)
    if short_guided:
        files += ffs_file(uuid.uuid4(), short_guided=True)
    if truncated_large:
        # name, checksum, type, attrib = FFS_ATTRIB_LARGE_FILE, size 0, state:
        # 24 bytes, and the volume ends where its 8-byte size would start.
        files += uuid.uuid4().bytes_le + b"\0\0" + bytes([FFS_FILETYPE_DRIVER, 0x01]) \
            + b"\0\0\0" + b"\xf8"
    if erased_tail:
        files += b"\xff" * 24
    fv_len = FV_HEADER_LEN + len(files)
    header = bytearray(FV_HEADER_LEN)
    header[16:32] = FFS2.bytes_le  # FileSystemGuid: a volume of FFS files
    struct.pack_into("<Q", header, 32, fv_len)
    header[40:44] = b"_FVH"
    struct.pack_into("<H", header, 48, FV_HEADER_LEN)
    image = bytes(header) + files
    return image + b"\xff" * (-len(image) % 4096)


def main(argv: list[str]) -> int:
    """Write OUT; exit 2 on a GUID that does not parse."""
    if not argv:
        print("usage: make-fv-fixture.py OUT [--truncated-large] [--erased-tail] [--short-guided]"
              " [GUID...]", file=sys.stderr)
        return 2
    rest = argv[1:]
    truncated = "--truncated-large" in rest
    short = "--short-guided" in rest
    erased = "--erased-tail" in rest
    rest = [a for a in rest if a not in ("--truncated-large", "--short-guided", "--erased-tail")]
    try:
        guids = [uuid.UUID(g) for g in rest]
    except ValueError as exc:
        print(f"make-fv-fixture: {exc}", file=sys.stderr)
        return 2
    Path(argv[0]).write_bytes(firmware(guids, truncated, short, erased))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
