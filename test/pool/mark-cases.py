#!/usr/bin/env python3
"""mark-cases.py -- poolclient.client's guest-used mark helpers, on the host.

Usage: mark-cases.py

The mark (client.py "THE GUEST-USED MARK") is how a lease client knows
whether its guest is still as the pool granted it; axltest takes it aside
around a restore (take_mark / put_mark). Pinned alone, in this process's
environment (put back after): a restore takes the mark aside and drops it --
one set again during it stays, a failed restore puts it back; a mark that is
not this lease's is never set, nor taken; an unmovable mark is no crash.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "integration" / "lib"))
from poolclient.client import USED_MARK_ENV, mark_guest_used, put_mark, take_mark  # noqa: E402
from checks import Cases  # noqa: E402


def mark_cases(c: Cases, marks: Path) -> None:
    """The helpers' cases in @marks (a scratch directory)."""
    saved = {k: os.environ.get(k) for k in (USED_MARK_ENV, "AXL_POOL_LEASE")}
    none: list[str] = []                       # an empty directory listing
    d = marks / "take"
    d.mkdir()
    mark = d / "guest-used.L1"
    try:
        os.environ.update({USED_MARK_ENV: str(mark), "AXL_POOL_LEASE": "L1"})
        mark.touch()
        aside = take_mark()
        mark_guest_used()                      # a command during the restore
        put_mark(aside, True)
        kept = sorted(p.name for p in d.iterdir())
        mark.unlink()
        mark.touch()
        aside = take_mark()
        put_mark(aside, False)                 # the restore failed
        back = sorted(p.name for p in d.iterdir())
        aside = take_mark()
        put_mark(aside, True)
        cleared = sorted(p.name for p in d.iterdir())
        c.check("take_mark/put_mark: a mark set during the restore stays; a failed restore puts "
                "the mark back; a restore that succeeded drops it",
                (kept, back, cleared, take_mark()), (["guest-used.L1"], ["guest-used.L1"], none, None))
        os.environ["AXL_POOL_LEASE"] = "L2"   # an outer lease's mark, inherited
        mark_guest_used()
        c.check("mark_guest_used: a mark that is not this lease's is never set, nor taken",
                (sorted(p.name for p in d.iterdir()), take_mark()), (none, None))
        os.environ["AXL_POOL_LEASE"] = "L1"
        mark.touch()
        if os.geteuid() != 0:                   # root renames in a 0500 directory anyway
            d.chmod(0o500)                      # the mark cannot be moved
            try:
                got = take_mark()
            finally:
                d.chmod(0o700)
            c.check("take_mark: a mark that cannot be moved is left set, no exception",
                    (got, mark.exists()), (None, True))
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def main() -> int:
    c = Cases()
    with tempfile.TemporaryDirectory(prefix="axl-markcases.") as d:
        mark_cases(c, Path(d))
    print(f"mark-cases: {c.passed} passed, {c.failed} failed")
    return 0 if c.failed == 0 and c.passed > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
