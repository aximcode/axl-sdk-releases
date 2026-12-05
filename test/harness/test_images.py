"""axltest.images against the binutils it stands in for (host-only): on real
build products of both trees, each reader agrees with nm or size exactly.

The nm and size are each TREE'S -- the binutils of the toolchain that built
it (AXL_TC_BINUTILS_PREFIX in its CMakeCache.txt, as the CTest gates get it).
A distro cross name (aarch64-linux-gnu-nm) under a `needs` marker skipped all
six cases, the x64 ones too, on every host without that package.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from axltest.images import (ar_defined_symbols, ar_members, elf_defined_symbols, elf_section_sizes,
                            elf_symbols)
from axltest.runner.tree import cache_value

TREE = Path(__file__).resolve().parents[2] / "build"
TREES = ("aa64-debug", "x64-debug")


def binutil(tree: str, tool: str) -> str:
    """@tree's @tool, by the prefix its configure recorded; a named failure
    when the tree records none or the tool is not there."""
    prefix = cache_value(TREE / tree, "AXL_TC_BINUTILS_PREFIX")
    if prefix is None:
        pytest.fail(f"{TREE / tree} records no AXL_TC_BINUTILS_PREFIX: build it "
                    f"(scripts/axl-build.sh ARCH={tree.split('-')[0]} all)")
    path = shutil.which(prefix + tool)
    if path is None:
        pytest.fail(f"{TREE / tree}'s {tool} ({prefix}{tool}) is not there")
    return path


def nm(tool: str, *args: str) -> list[str]:
    r = subprocess.run([tool, *args], capture_output=True, text=True, check=True)
    return [ln for ln in r.stdout.splitlines() if ln.strip()]


@pytest.mark.parametrize("tree", TREES)
def test_elf_defined_symbols_are_nm_defined_only(tree: str) -> None:
    so = TREE / tree / "tools" / "grep.so"
    want = {ln.split()[-1] for ln in nm(binutil(tree, "nm"), "--defined-only", str(so))}
    assert elf_defined_symbols(so) == want


@pytest.mark.parametrize("tree", TREES)
def test_elf_text_size_is_size_minus_a(tree: str) -> None:
    so = TREE / tree / "tools" / "grep.so"
    text = next(int(ln.split()[1]) for ln in nm(binutil(tree, "size"), "-A", str(so))
                if ln.split()[0] == ".text")
    assert elf_section_sizes(so)[".text"] == text


@pytest.mark.parametrize("tree", TREES)
def test_an_archives_index_and_members_are_nms(tree: str) -> None:
    lib = TREE / tree / "lib" / "libaxl.a"
    # The armap: every global the archive defines (nm --defined-only, global kinds).
    want = {ln.split()[-1] for ln in nm(binutil(tree, "nm"), "--defined-only", "-g", str(lib))
            if ":" not in ln}
    assert ar_defined_symbols(lib) == want
    # Per member: what each object leaves UNDEFINED (nm -u), for one member.
    members = dict(ar_members(lib))
    name = next(n for n in sorted(members) if n.endswith((".o", ".obj")))
    undef = elf_symbols(members[name])[1]
    lines = nm(binutil(tree, "nm"), "-u", str(lib))
    start = lines.index(f"{name}:")
    want_u: set[str] = set()
    for ln in lines[start + 1:]:
        if ln.endswith(":"):
            break
        want_u.add(ln.split()[-1])
    assert undef == want_u
