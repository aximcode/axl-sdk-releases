"""axltest.images' packed-payload readers (pack-lib.sh's, ported): finding a
wrapped image's payload header and damaging its stream, on synthetic bytes.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from axltest.images import pack_corrupt_copy, pack_header_offset


# A packed image's payload header: magic, then (at +8) version and (at +10)
# the PE machine, both u16 -- pack-lib.sh's pack_header_offset reads them.
def _pack_header(machine: int, version: int = 1) -> bytes:
    return b"AXLPACK1" + version.to_bytes(2, "little") + machine.to_bytes(2, "little")


def test_the_packed_payload_header_is_found_past_a_decoy(tmp_path: Path) -> None:
    # The magic may also sit in the stub's .rodata: a candidate counts only
    # with version 1 and the image's machine after it.
    img = tmp_path / "w.efi"
    img.write_bytes(b"\0" * 100 + b"AXLPACK1rodata" + b"\0" * 50 + _pack_header(34404) + b"z" * 400)
    assert pack_header_offset(img, 34404) == 164
    assert pack_header_offset(img, 43620) is None


def test_two_payload_headers_are_ambiguous(tmp_path: Path) -> None:
    img = tmp_path / "w.efi"
    img.write_bytes(_pack_header(34404) + b"\0" * 20 + _pack_header(34404))
    with pytest.raises(ValueError, match="two packed payload headers"):
        pack_header_offset(img, 34404)


def test_a_corrupt_copy_flips_one_byte_256_into_the_stream(tmp_path: Path) -> None:
    src, dst = tmp_path / "w.efi", tmp_path / "bad.efi"
    body = bytes(range(256)) * 3
    src.write_bytes(b"\0" * 16 + _pack_header(43620) + body)
    pack_corrupt_copy(src, dst, 43620)
    a, b = src.read_bytes(), dst.read_bytes()
    at = 16 + 40 + 256
    assert len(a) == len(b)
    assert [i for i in range(len(a)) if a[i] != b[i]] == [at]
    assert b[at] == a[at] ^ 0xFF


def test_a_corrupt_copy_of_an_image_with_no_payload_is_refused(tmp_path: Path) -> None:
    src = tmp_path / "plain.efi"
    src.write_bytes(b"MZ" + b"\0" * 500)
    with pytest.raises(ValueError, match="no packed payload"):
        pack_corrupt_copy(src, tmp_path / "bad.efi", 34404)
