"""<iostream>, <sstream> and <fstream> through the staged SDK's axl-c++ with no
mode flag: the default C++ link names libstdc++.a (never the retired
libaxl-cxx.a), the image has no ungated AVX and its .text stays under each
arch's ceiling, and booted, a global constructor runs, every stream writes
what it should -- one LF becoming ONE CRLF on the wire -- and a file written
through an fstream reads back. Ported from test-cxx-iostreams-qemu.sh.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from axltest import Case, Guest, case_params, run_case
from axltest.cases import image_case
from axltest.images import elf_section_sizes
from axltest.sdk import Build, Sdk

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.sdk]

SRC = "test/integration/cxx-iostreams-selftest.cpp"
TEXT_CEILING = {"x64": 800_000, "aa64": 755_000}


@pytest.fixture(scope="module")
def iostreams(axl_sdk: Sdk, axl_tree: Path) -> Build:
    return axl_sdk.compile(axl_tree / SRC, "iostreams", "--release", "--verbose", cxx=True)


def test_iostreams_links_with_no_mode_flag(iostreams: Build, axl_sdk: Sdk, axl_tree: Path) -> None:
    assert (iostreams.rc, iostreams.efi.is_file()) == (0, True), iostreams.log[-2000:]
    assert ("libstdc++.a" in iostreams.log, "libaxl-cxx.a" in iostreams.log) == (True, False)
    avx = subprocess.run([sys.executable, str(axl_tree / "scripts" / "check-no-avx.py"), str(iostreams.so)],
                         capture_output=True, text=True, check=False)
    assert avx.returncode == 0, avx.stdout + avx.stderr
    text = elf_section_sizes(iostreams.so)[".text"]
    assert text <= TEXT_CEILING[axl_sdk.arch], f".text {text} > {TEXT_CEILING[axl_sdk.arch]}"


OUT = ["ctor: init_array ran", "out: text 42 -7 1", "out: float 3.5 -0.25",
       "out: widths 4000000000 -9000000000 18000000000", "out: from-a-std-string len=17",
       "out: endl-once", "sstr: built n=42 f=1.5", "sstr: parsed 7 hello 2.5 ok=1",
       "file: read [line-one 123][line-two 456]", "file: fields line-one 123", "iostreams: done"]
# Whole output, so a "\r\r\n" (two CRs for one LF) cannot hide. A --release
# image prints no teardown verdict.
CASES = [image_case("run", "iostreams.efi", stdout="".join(f"{ln}\n" for ln in OUT),
                    stderr="err: to cerr\n", verdict="none")]


@pytest.mark.guest("plain")
@case_params(CASES)
def test_iostreams_run(guest: Guest, iostreams: Build, case: Case) -> None:
    guest.stage(iostreams.efi)
    run_case(guest, case, CASES)
