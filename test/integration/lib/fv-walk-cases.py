#!/usr/bin/env python3
"""The firmware walker's decode budget, where no small golden image reaches.

The shared golden (fixtures/firmware-volumes/expected-drivers.txt) pins the
64 MiB per-section limit with two 10 KB images; the 128 MiB whole-image total
and a broken section's spending need three 64 MiB sections, so they are
pinned here instead, on the walker itself (scripts/extract-fv-shell.py) with
small limits set on its Walk record -- the same accounting at a size a test
can build. Images are built with the golden's own generator
(fixtures/firmware-volumes/make_volumes.py), never a second copy of it.

Usage: fv-walk-cases.py -- prints one PASS/FAIL line a case, then
`fv-walk-cases: N passed, M failed`; exit 1 on any failure.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def load(name: str, path: Path) -> ModuleType:
    """Load @path as module @name (registered first: a @dataclass in it
    looks its own module up in sys.modules)."""
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


fv = load("extract_fv_shell", ROOT / "scripts" / "extract-fv-shell.py")
mv = load("make_volumes", HERE.parent / "fixtures" / "firmware-volumes" / "make_volumes.py")


class Cases:
    """PASS/FAIL lines and their count."""

    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0

    def check(self, name: str, got: object, want: object) -> None:
        """One exact comparison."""
        if got == want:
            self.passed += 1
            print(f"  PASS: {name}")
        else:
            self.failed += 1
            print(f"  FAIL: {name}: got {got!r}, want {want!r}")


def walk(image: bytes, budget: int, max_decoded: int) -> object:
    """The walker's Walk of @image under these limits."""
    w = fv.Walk(budget=budget, max_decoded=max_decoded)
    for _ in fv.walk_firmware(image, w):
        pass
    return w


def main() -> int:
    """Run every case; exit 1 on a failure."""
    c = Cases()
    inner: bytes = mv.dxe_stream()
    n = len(inner)
    lzma_codec = mv.LZMA_CODEC
    required = mv.PROCESSING_REQUIRED

    def lz(data: bytes) -> bytes:
        return mv.guided(lzma_codec, required, mv.lzma_alone(data))

    other: bytes = mv.section(mv.SECTION_FV_IMAGE, mv.volume([mv.ffs(mv.OTHER_APP, mv.FILETYPE_APP,
                                                                     mv.pe("other"))]))
    # Two LZMA sections: the first decodes to len(other), the second (the
    # drivers) to n. The whole walk's budget is what the first leaves.
    two = mv.volume([mv.fv_file(mv.OTHER_FV_FILE, lz(other)), mv.fv_file(mv.DXE_FV_FILE, lz(inner))])
    first = len(other)
    w = walk(two, budget=first + n, max_decoded=n)
    c.check("exactly the whole budget: both sections read", getattr(w, "unread"), None)
    c.check("...and every byte decoded is counted", getattr(w, "spent"), first + n)
    w = walk(two, budget=first + n - 1, max_decoded=n)
    c.check("one byte short of the whole budget: the second section is past it",
            getattr(w, "unread"), fv.KIND_LZMA_BUDGET)
    c.check("...refused whole, so its drivers are not found",
            mv.VIRTIO_FS in getattr(w, "guids"), False)
    c.check("...and it spends what was left plus one byte", getattr(w, "spent"), first + (n - 1) + 1)
    w = walk(two, budget=10 * n, max_decoded=n - 1)
    c.check("the per-section limit binds before the whole budget does",
            getattr(w, "unread"), fv.KIND_LZMA_BUDGET)

    # A broken stream spends what it decoded before it broke: a section
    # after it then has only the rest of the budget.
    blob = mv.lzma_alone(inner + bytes(64 << 10))
    broken = mv.guided(lzma_codec, required, blob[: 13 + (len(blob) - 13) // 2])
    w = walk(mv.volume([mv.fv_file(mv.OTHER_FV_FILE, broken)]), budget=10 << 20, max_decoded=10 << 20)
    spent_broken: int = getattr(w, "spent")
    c.check("a broken stream is said as one", getattr(w, "unread"), fv.KIND_LZMA_BROKEN)
    c.check("...and spends the bytes it decoded before breaking", 0 < spent_broken < n + (64 << 10), True)
    after = mv.volume([mv.fv_file(mv.OTHER_FV_FILE, broken), mv.fv_file(mv.DXE_FV_FILE, lz(inner))])
    w = walk(after, budget=spent_broken + n, max_decoded=10 << 20)
    c.check("...which the next section's budget no longer has: exactly enough left reads it",
            mv.VIRTIO_FS in getattr(w, "guids"), True)
    w = walk(after, budget=spent_broken + n - 1, max_decoded=10 << 20)
    c.check("...one byte less is past the budget (the broken one is still said first)",
            (getattr(w, "unread"), mv.VIRTIO_FS in getattr(w, "guids")), (fv.KIND_LZMA_BROKEN, False))

    print(f"fv-walk-cases: {c.passed} passed, {c.failed} failed")
    return 1 if c.failed else 0


if __name__ == "__main__":
    sys.exit(main())
