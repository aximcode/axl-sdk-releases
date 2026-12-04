"""axltest.sdk: compiling with the STAGED SDK, as a consumer does (host-only).

The compiler here is a stand-in written into a fake prefix: it records each
call and writes the outputs a real axl-cc would, so what is pinned is the
helper's own contract -- which compiler, which arguments, once per session.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from axltest.sdk import Sdk


FAKE_CC = """#!/bin/sh
echo "$(basename "$0") $*" >> "$(dirname "$0")/calls"
while [ $# -gt 1 ]; do [ "$1" = -o ] && out=$2; shift; done
echo image > "$out"; echo so > "${out%.efi}.so"
echo "link: libstdc++.a"
"""


@pytest.fixture
def prefix(tmp_path: Path) -> Path:
    p = tmp_path / "stage"
    (p / "bin").mkdir(parents=True)
    for cc in ("axl-cc", "axl-c++"):
        (p / "bin" / cc).write_text(FAKE_CC)
        (p / "bin" / cc).chmod(0o755)
    (p / "include" / "axl-sdk" / "axl").mkdir(parents=True)
    return p


def calls(prefix: Path) -> list[str]:
    return (prefix / "bin" / "calls").read_text().splitlines()


def test_a_compile_runs_the_staged_compiler_for_the_arch_and_names_its_outputs(
        prefix: Path, tmp_path: Path) -> None:
    src = tmp_path / "t.cpp"
    src.write_text("int main() {}\n")
    b = Sdk(prefix, "aa64", tmp_path / "w").compile(src, "t", "--release", cxx=True)
    assert calls(prefix) == [f"axl-c++ --arch aa64 --release {src} -o {tmp_path / 'w' / 't.efi'}"]
    assert (b.rc, b.efi, b.so, b.log) == (0, tmp_path / "w" / "t.efi", tmp_path / "w" / "t.so",
                                          "link: libstdc++.a\n")


def test_the_same_source_and_flags_compile_once_per_session(prefix: Path, tmp_path: Path) -> None:
    src = tmp_path / "t.c"
    src.write_text("int main(void) { return 0; }\n")
    sdk = Sdk(prefix, "x64", tmp_path / "w")
    first = sdk.compile(src, "t")
    assert sdk.compile(src, "t") is first
    sdk.compile(src, "t2", "-DX=1")
    assert [c.split(" -o ")[0] for c in calls(prefix)] == [f"axl-cc --arch x64 {src}",
                                                           f"axl-cc --arch x64 -DX=1 {src}"]


def test_stale_headers_names_each_file_the_stage_has_wrong(prefix: Path, tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    (tree / "include" / "axl").mkdir(parents=True)
    (tree / "include" / "axl" / "same.h").write_text("a\n")
    (tree / "include" / "axl" / "changed.h").write_text("new\n")
    (tree / "include" / "axl" / "new.h").write_text("n\n")
    staged = prefix / "include" / "axl-sdk" / "axl"
    (staged / "same.h").write_text("a\n")
    (staged / "changed.h").write_text("old\n")
    (staged / "gone.h").write_text("g\n")
    assert Sdk(prefix, "x64", tmp_path / "w").stale_headers(tree) == ["changed.h", "gone.h", "new.h"]
    (staged / "changed.h").write_text("new\n")
    (staged / "gone.h").unlink()
    (staged / "new.h").write_text("n\n")
    assert Sdk(prefix, "x64", tmp_path / "w").stale_headers(tree) == []
