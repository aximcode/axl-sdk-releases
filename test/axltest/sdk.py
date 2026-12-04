"""sdk.py -- compiling with the STAGED SDK (scripts/sdk-prefix.sh), as a
consumer does: its axl-cc / axl-c++, its libaxl.a, its headers. What a test
built this way measures is the packaged toolchain, which is the point of such
a test; a test that does declares sdk() (plugin), so the run restages the SDK
first. The axl_sdk fixture (plugin) gives one Sdk per session.
"""
from __future__ import annotations

import filecmp
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Build:
    """One compile: the image, the .so it was made from, the compiler's
    combined output (what a link-line check reads) and its status."""

    efi: Path
    so: Path
    log: str
    rc: int


class Sdk:
    """The staged SDK at @prefix, compiling for @arch (x64 | aa64) into @work."""

    def __init__(self, prefix: Path, arch: str, work: Path) -> None:
        self.prefix = prefix
        self.arch = arch
        self.work = work
        self._built: dict[tuple[str, str, tuple[str, ...], bool], Build] = {}

    def compile(self, src: Path, name: str, *flags: str, cxx: bool = False) -> Build:
        """@src compiled and linked to <work>/<name>.efi with @flags (axl-c++
        when @cxx). Each (name, source, flags, language) is compiled once per
        session: a later call returns the first one's Build."""
        key = (name, str(src), flags, cxx)
        if key not in self._built:
            self.work.mkdir(parents=True, exist_ok=True)
            efi = self.work / f"{name}.efi"
            cc = self.prefix / "bin" / ("axl-c++" if cxx else "axl-cc")
            p = subprocess.run([str(cc), "--arch", self.arch, *flags, str(src), "-o", str(efi)],
                               capture_output=True, text=True, check=False)
            self._built[key] = Build(efi, efi.with_suffix(".so"), p.stdout + p.stderr, p.returncode)
        return self._built[key]

    def stale_headers(self, tree: Path) -> list[str]:
        """The public headers (relative to include/axl) whose staged copy is
        not the tree's -- differing, missing or extra: a stage this run's
        prep did not refresh, which every test built here would mis-grade."""
        left, right = tree / "include" / "axl", self.prefix / "include" / "axl-sdk" / "axl"
        names = {f.relative_to(d) for d in (left, right) if d.is_dir()
                 for f in d.rglob("*") if f.is_file()}
        return sorted(str(n) for n in names
                      if not ((left / n).is_file() and (right / n).is_file()
                              and filecmp.cmp(left / n, right / n, shallow=False)))
