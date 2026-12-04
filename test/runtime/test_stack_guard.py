"""The stack protector fires under UEFI. -fstack-protector-strong is on by
default, with -mstack-protector-guard=global: GCC's default x86-64 canary
read is %fs:0x28 (glibc TLS, which firmware never sets up), so the plain flag
faults instead of protecting -- for any GCC whose default that is. libaxl.a
defines the guard and the handler, its objects really are instrumented, every
library compile carries the global guard, and booted, a smash is detected and
named rather than returned from. Ported from test-stack-guard-qemu.sh (whose
aa64 "check" was a constant pass, and whose %fs:0x28 disassembly check could
not fail with the hermetic bare-metal GCC: both gone).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from axltest import Case, Guest, case_params, run_case
from axltest.cases import image_case
from axltest.images import ar_defined_symbols, ar_members, elf_symbols
from axltest.sdk import Build, Sdk

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.sdk,
              pytest.mark.builds("sdk")]   # the tree's libaxl.a, read below

SRC = "test/integration/stack-guard-selftest.c"


def test_libaxl_defines_the_guard_and_instruments_its_objects(axl_build: Path) -> None:
    lib = axl_build / "lib" / "libaxl.a"
    assert {"__stack_chk_guard", "__stack_chk_fail"} - ar_defined_symbols(lib) == set()
    guarded = [n for n, data in ar_members(lib) if "__stack_chk_fail" in elf_symbols(data)[1]]
    assert len(guarded) > 20, guarded


def test_every_library_compile_reads_the_canary_from_the_global(axl_build: Path) -> None:
    # The flags as the tree compiles each library source. The bash test looked
    # for %fs:0x28 in the disassembly instead, which the hermetic bare-metal
    # GCC never emits with or without the flag -- a check that could not fail.
    entries = json.loads((axl_build / "compile_commands.json").read_text())
    lib = [e for e in entries if "/src/" in e["file"] and e["file"].endswith(".c")]
    flags = ("-fstack-protector-strong", "-mstack-protector-guard=global")
    missing = [e["file"] for e in lib
               if not all(f in (e.get("command") or " ".join(e.get("arguments", []))) for f in flags)]
    assert (len(lib) > 100, missing) == (True, [])


@pytest.fixture(scope="module")
def guard(axl_sdk: Sdk, axl_tree: Path) -> Build:
    b = axl_sdk.compile(axl_tree / SRC, "stackguard", "--release")
    assert b.rc == 0, b.log[-2000:]
    return b


# It halts (status 1) naming the smash; the address it returned to is the only
# part that varies, so that line is matched below with it as the one wildcard.
CASES = [image_case("smash", "stackguard.efi", 1, stderr="", verdict=None, absent=("stackguard: UNDETECTED",),
                    lines=("stackguard: begin", "stackguard: wrote 8 bytes, buf[0]=A", "stackguard: overflowing now"))]
SMASHED = re.compile(r"\[axl\] \*\*\* stack smashing detected in the function returning to 0x[0-9a-f]+ -- halting")


@pytest.mark.guest("plain")
@case_params(CASES)
def test_stack_guard_run(guest: Guest, guard: Build, case: Case) -> None:
    guest.stage(guard.efi)
    out = run_case(guest, case, CASES).stdout.splitlines()
    assert len(out) == 4 and SMASHED.fullmatch(out[3]), out
