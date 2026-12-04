"""axltest.images against the binutils it stands in for (host-only): on real
build products of both trees, each reader agrees with nm or size exactly.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from axltest.images import (ar_defined_symbols, ar_members, elf_defined_symbols, elf_section_sizes,
                            elf_symbols)

pytestmark = [pytest.mark.needs("nm", "aarch64-linux-gnu-nm")]

TREE = Path(__file__).resolve().parents[2] / "build"
NM = {"x64-debug": "nm", "aa64-debug": "aarch64-linux-gnu-nm"}


def nm(tool: str, *args: str) -> list[str]:
    r = subprocess.run([tool, *args], capture_output=True, text=True, check=True)
    return [ln for ln in r.stdout.splitlines() if ln.strip()]


@pytest.mark.parametrize("tree", sorted(NM))
def test_elf_defined_symbols_are_nm_defined_only(tree: str) -> None:
    so = TREE / tree / "tools" / "grep.so"
    assert elf_defined_symbols(so) == {ln.split()[-1] for ln in nm(NM[tree], "--defined-only", str(so))}


@pytest.mark.parametrize("tree", sorted(NM))
def test_elf_text_size_is_size_minus_a(tree: str) -> None:
    so = TREE / tree / "tools" / "grep.so"
    size = "size" if tree == "x64-debug" else "aarch64-linux-gnu-size"
    text = next(int(ln.split()[1]) for ln in nm(size, "-A", str(so)) if ln.split()[0] == ".text")
    assert elf_section_sizes(so)[".text"] == text


@pytest.mark.parametrize("tree", sorted(NM))
def test_an_archives_index_and_members_are_nms(tree: str) -> None:
    lib = TREE / tree / "lib" / "libaxl.a"
    # The armap: every global the archive defines (nm --defined-only, global kinds).
    want = {ln.split()[-1] for ln in nm(NM[tree], "--defined-only", "-g", str(lib)) if ":" not in ln}
    assert ar_defined_symbols(lib) == want
    # Per member: what each object leaves UNDEFINED (nm -u), for one member.
    members = dict(ar_members(lib))
    name = next(n for n in sorted(members) if n.endswith((".o", ".obj")))
    undef = elf_symbols(members[name])[1]
    lines = nm(NM[tree], "-u", str(lib))
    start = lines.index(f"{name}:")
    want_u: set[str] = set()
    for ln in lines[start + 1:]:
        if ln.endswith(":"):
            break
        want_u.add(ln.split()[-1])
    assert undef == want_u
