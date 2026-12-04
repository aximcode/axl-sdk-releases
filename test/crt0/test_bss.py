"""A large zero-initialized static array (.bss) costs no file bytes and is
usable at run time. bss-probe.efi holds an 8 MiB one: the image's PE section
table must mark .bss uninitialized with no raw data (so the file stays small),
and, booted, the probe checks the array reads zero and is writable (the crt0
clears [_bss, _bss_end); gate.check-bss-clear pins that by disassembly).
Ported from test-bss-probe-qemu.sh, which read the same facts through objdump;
the PE table is read here directly, the same on both arches.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from axltest import Case, Guest, case_params, run_tool_case
from axltest.cases import image_case
from axltest.images import pe_sections

pytestmark = [pytest.mark.arch("x64", "aa64"),
              pytest.mark.builds("bss-probe")]

BSS_BYTES = 8 * 1024 * 1024
UNINITIALIZED_DATA = 0x80   # IMAGE_SCN_CNT_UNINITIALIZED_DATA
CASES = [image_case("probe", "bss-probe.efi", stderr="", stdout=(
    "BSS-PROBE: 8388608-byte static array\n"
    "PASS: scalar bss global is zero-initialized\n"
    "PASS: 8 MiB static array is zero-initialized across its span\n"
    "PASS: 8 MiB static array is writable and reads back\n"
    "BSS-PROBE: 3 passed, 0 failed\n"))]


def test_bss_takes_no_file_bytes(axl_build: Path) -> None:
    image = axl_build / "bss-probe.efi"
    vsize, raw, flags = pe_sections(image)[".bss"]
    assert (vsize >= BSS_BYTES, raw, bool(flags & UNINITIALIZED_DATA)) == (True, 0, True), \
        f".bss vsize={vsize} raw={raw} flags=0x{flags:x}"
    assert image.stat().st_size < 1024 * 1024, f"{image} is {image.stat().st_size} bytes"


@pytest.mark.guest("plain")
@case_params(CASES)
def test_bss_probe(guest: Guest, axl_build: Path, case: Case) -> None:
    run_tool_case(guest, axl_build, case, CASES)
