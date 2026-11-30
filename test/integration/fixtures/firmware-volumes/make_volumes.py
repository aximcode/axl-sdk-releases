#!/usr/bin/env python3
"""Write the undecodable-section stand-in images of
tests/fixtures/firmware-volumes/ (DESIGN.md section 11, item 101).

Stdlib only; deterministic (liblzma preset 6, no timestamps, no host
paths). Usage: make_volumes.py <directory>. The layout follows the
existing images: FFS2 volumes with attributes 0x0004feff, one block-map
entry, files 8-aligned with erased (0xff) padding, then 64 erased bytes.
"""

from __future__ import annotations

import lzma
import struct
import sys
import uuid
from pathlib import Path

FFS2 = uuid.UUID("8C8CE578-8A3D-4F1C-9935-896185C32DD3")
LZMA_CODEC = uuid.UUID("EE4E5898-3914-4259-9D6E-DC7BD79403CF")
# EDK2's gBrotliCustomDecompressGuid: a real codec the walk does not know.
BROTLI_CODEC = uuid.UUID("3D532050-5CDA-4FD0-879E-0F7F630D5AFB")
VIRTIO_FS = uuid.UUID("7BD9DDF7-8B83-488E-AEC9-24C78610289C")
VIRTIO_GPU = uuid.UUID("D6099B94-CD97-4CC5-8714-7F6312701A8A")
DXE_CORE = uuid.UUID("D6A2CB7F-6A18-4E2F-B43B-9920A733700A")
SHELL = uuid.UUID("7C04A583-9E3E-4F1C-AD65-E05268D0B4D1")
DXE_FV_FILE = uuid.UUID("9E21FD93-9C72-4C15-8C4B-E77F1DB2D792")
OTHER_FV_FILE = uuid.UUID("E2A9B1C4-0D3F-4A6B-9C8E-7F1D2B3A4C5D")
OTHER_APP = uuid.UUID("1D5F3B7E-2C4A-4E6B-8D9F-0A1B2C3D4E5F")

FILETYPE_DRIVER = 0x07
FILETYPE_APP = 0x09
FILETYPE_FV_IMAGE = 0x0B
SECTION_COMPRESSION = 0x01
SECTION_GUID_DEFINED = 0x02
SECTION_PE32 = 0x10
SECTION_FV_IMAGE = 0x17
SECTION_RAW = 0x19
PROCESSING_REQUIRED = 0x01
EFI_STANDARD_COMPRESSION = 0x01
# The walk's limit on one LZMA section's output (shell.rs MAX_DECODED).
MAX_DECODED = 64 << 20


def pad(b: bytes, to: int, fill: int) -> bytes:
    return b + bytes([fill]) * (-len(b) % to)


def section(kind: int, body: bytes) -> bytes:
    size = len(body) + 4
    if size < 0xFFFFFF:
        return struct.pack("<I", size | kind << 24) + body
    # The extended header: 0xffffff, then the 32-bit size.
    return struct.pack("<II", 0xFFFFFF | kind << 24, size + 4) + body


def stream(sections: list[bytes]) -> bytes:
    out = b""
    for s in sections:
        out = pad(out, 4, 0) + s
    return out


def ffs(name: uuid.UUID, kind: int, sections: bytes) -> bytes:
    size = len(sections) + 24
    return name.bytes_le + struct.pack("<HBB", 0, kind, 0) + size.to_bytes(3, "little") + b"\xf8" + sections


def volume(files: list[bytes], tail: int = 64) -> bytes:
    """An FFS2 volume of @files, then @tail erased bytes."""
    body = b""
    for f in files:
        body = pad(body, 8, 0xFF) + f
    body = pad(body, 8, 0xFF) + b"\xff" * tail
    length = 0x48 + len(body)
    header = (
        bytes(16)
        + FFS2.bytes_le
        + struct.pack("<Q4sIHHHBB", length, b"_FVH", 0x0004FEFF, 0x48, 0, 0, 0, 2)
        + struct.pack("<IIII", 1, length, 0, 0)
    )
    assert len(header) == 0x48
    return header + body


def pe(tag: str) -> bytes:
    return section(SECTION_PE32, b"MZ" + tag.encode())


def driver(name: uuid.UUID, tag: str) -> bytes:
    return ffs(name, FILETYPE_DRIVER, pe(tag))


def dxe_stream() -> bytes:
    """The DXE volume, as an FV-image section's stream: the DXE core, the
    UEFI Shell, then both required drivers."""
    dxe = volume([
        ffs(DXE_CORE, FILETYPE_DRIVER, pe("dxecore")),
        ffs(SHELL, FILETYPE_APP, pe("shell")),
        driver(VIRTIO_FS, "drv"),
        driver(VIRTIO_GPU, "drv"),
    ])
    return section(SECTION_FV_IMAGE, dxe)


def lzma_alone(data: bytes) -> bytes:
    """@data as EDK2's LzmaCompress writes it: the 13-byte .lzma header with
    the uncompressed size, then the stream (liblzma's, ending in its end
    marker, which decoders accept with a known size)."""
    out = bytearray(lzma.compress(data, format=lzma.FORMAT_ALONE, preset=6))
    out[5:13] = struct.pack("<Q", len(data))
    return bytes(out)


def guided(codec: uuid.UUID, attrs: int, data: bytes) -> bytes:
    return section(SECTION_GUID_DEFINED, codec.bytes_le + struct.pack("<HH", 24, attrs) + data)


def compression(kind: int, data: bytes) -> bytes:
    return section(SECTION_COMPRESSION, struct.pack("<IB", len(data), kind) + data)


def tiano(data: bytes) -> bytes:
    """A compression section of type 1 (EFI_STANDARD_COMPRESSION) holding
    @data as it is: no Tiano compressor is needed, and a walker that
    ignored the type would find what is inside."""
    return compression(EFI_STANDARD_COMPRESSION, data)


def fv_file(name: uuid.UUID, sections: bytes) -> bytes:
    return ffs(name, FILETYPE_FV_IMAGE, sections)


def images() -> dict[str, bytes]:
    inner = dxe_stream()
    broken = lzma_alone(inner)
    broken = broken[: 13 + (len(broken) - 13) // 2]
    def decoding_to(n: int) -> bytes:
        """The DXE volume, then raw bytes: @n bytes in all."""
        big = pad(inner, 4, 0)
        big += section(SECTION_RAW, bytes(n - len(big) - 8))
        assert len(big) == n
        return lzma_alone(big)

    other = volume([ffs(OTHER_APP, FILETYPE_APP, pe("other"))])
    return {
        # Its files end in exactly 24 erased bytes: one all-0xFF file header,
        # whose attribute byte (0xFF) has LARGE_FILE set. Read as erased
        # first, the files end there and the GPU driver is missing; read as a
        # large file first, its size would lie past the end.
        "erased-tail.fd": volume([
            ffs(DXE_CORE, FILETYPE_DRIVER, pe("dxecore")),
            driver(VIRTIO_FS, "dd"),  # a tag that ends the file 8-aligned: no padding
        ], tail=24),
        "tiano.fd": volume([fv_file(DXE_FV_FILE, tiano(inner))]),
        "guided-unknown.fd": volume(
            [fv_file(DXE_FV_FILE, guided(BROTLI_CODEC, PROCESSING_REQUIRED, inner))]
        ),
        "lzma-broken.fd": volume([fv_file(DXE_FV_FILE, guided(LZMA_CODEC, PROCESSING_REQUIRED, broken))]),
        "lzma-past-budget.fd": volume(
            [fv_file(DXE_FV_FILE, guided(LZMA_CODEC, PROCESSING_REQUIRED, decoding_to(MAX_DECODED + 1)))]
        ),
        "both-beside-tiano.fd": volume([
            fv_file(OTHER_FV_FILE, tiano(section(SECTION_FV_IMAGE, other))),
            fv_file(DXE_FV_FILE, guided(LZMA_CODEC, PROCESSING_REQUIRED, lzma_alone(inner))),
        ]),
        "lzma-at-limit.fd": volume(
            [fv_file(DXE_FV_FILE, guided(LZMA_CODEC, PROCESSING_REQUIRED, decoding_to(MAX_DECODED)))]
        ),
        "compression-none.fd": volume([fv_file(DXE_FV_FILE, compression(0, inner))]),
        "guided-no-processing.fd": volume([fv_file(DXE_FV_FILE, guided(BROTLI_CODEC, 0, inner))]),
        # Depth first: the codec inside the LZMA section is met before the
        # Tiano section after it, which holds the drivers.
        "depth-first.fd": volume([
            fv_file(
                DXE_FV_FILE,
                stream([
                    guided(LZMA_CODEC, PROCESSING_REQUIRED,
                           lzma_alone(guided(BROTLI_CODEC, PROCESSING_REQUIRED, b"x"))),
                    tiano(inner),
                ]),
            ),
        ]),
        "first-undecodable.fd": volume([
            fv_file(DXE_FV_FILE, guided(LZMA_CODEC, PROCESSING_REQUIRED, broken)),
            fv_file(OTHER_FV_FILE, tiano(inner)),
        ]),
    }


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: make_volumes.py <directory>", file=sys.stderr)
        return 2
    out = Path(argv[1])
    for name, data in images().items():
        (out / name).write_bytes(data)
        print(f"{name} {len(data)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
