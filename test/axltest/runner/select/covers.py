"""axltest covers PATH... -- the tests that run a source file (port design
§17, L3).

The layout says where a module's tests live; this says, for one file, which
tests actually run it -- in any module. It is the no-build preview
(affected.preview: the linker maps for a library source, the Ninja graph for
an image's own, the observed records for which test stages which image) with
the paths given instead of read from git, so the answer is the selector's own
UPPER BOUND: never a test fewer than `verify.sh --affected` would run for a
change to the file, possibly more.

    axltest covers [--tree DIR] [--arch X64|AARCH64] PATH...

A PATH is relative to the checkout (as which-gates takes them) or absolute
inside it; one outside it, or naming no file, is refused -- answering "no test
runs it" for a typo would be the confident wrong answer. A header is reached
through the objects compiled against it (Ninja's deps log). --tree defaults
to build/x64-debug (configured and built: the maps); --arch to the tree's,
and must be given for a tree whose name says none. Prints `covers: <paths> -- N test(s) on <arch> (...)`, then
each CTest name and `  because <why>`; for a harness file one line, since
every test runs it. Exit 0; 2 when it could not answer (no path, a tree that
is not configured or whose maps are stale).
"""
from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from axltest.runner.select import affected

BOUND = "an upper bound: the linker maps, the Ninja graph and the observed records"
ARCH_OF = {"x64": "X64", "aa64": "AARCH64"}


def checkout_path(repo: Path, raw: str) -> str:
    """@raw as a path relative to the checkout @repo: absolute, or already
    relative to it (as which-gates takes paths); `..` left in when it leaves."""
    p = Path(raw)
    return os.path.normpath(os.path.relpath(p, repo) if p.is_absolute() else p).replace(os.sep, "/")


def main(argv: Sequence[str], root: str) -> int:
    """The command; @root is the checkout."""
    ap = argparse.ArgumentParser(prog="axltest covers",
                                 description="the tests that run a source file")
    ap.add_argument("--tree", type=Path, default=None)
    ap.add_argument("--arch", choices=["X64", "AARCH64"], default=None)
    ap.add_argument("--listing", type=Path, default=None, help=argparse.SUPPRESS)
    ap.add_argument("paths", nargs="+", metavar="PATH")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    repo = Path(root).resolve()
    tree: Path = (args.tree or repo / "build" / "x64-debug").resolve()
    arch: str | None = args.arch or ARCH_OF.get(tree.name.split("-")[0])
    if arch is None:
        print(f"covers: {tree} names no arch (x64-* or aa64-*): give --arch", file=sys.stderr)
        return 2
    paths: list[str] = []
    for raw in args.paths:
        rel = checkout_path(repo, raw)
        if rel.startswith("../") or rel == "..":
            print(f"covers: {raw} is outside the checkout", file=sys.stderr)
            return 2
        if not (repo / rel).exists():
            print(f"covers: {raw} is no file in the checkout (a deleted one is judged by "
                  f"verify.sh --affected, which sees the deletion)", file=sys.stderr)
            return 2
        paths.append(rel)
    shown = " ".join(paths)
    try:
        picked = affected.preview(repo, tree, arch, "HEAD",
                                  repo / "test" / "integration" / ".test-observed",
                                  listing=args.listing, fmt="ctest",
                                  change=(set(paths), set[str](), set[str]()))
    except affected.SelectError as e:
        print(f"covers: {e}", file=sys.stderr)
        return 2
    harness = next((why for _n, why in picked if why.startswith("harness: ")), None)
    if harness is not None:
        print(f"covers: {shown} -- {harness.split(':', 1)[0]}: every test runs it "
              f"({len(picked)} on {arch})")
        return 0
    if not picked:
        print(f"covers: {shown} -- no test runs it on {arch} ({BOUND})")
        return 0
    try:
        print(f"covers: {shown} -- {len(picked)} test(s) on {arch} ({BOUND})")
        for name, why in picked:
            print(name)
            print(f"  because {why}")
        sys.stdout.flush()
    except BrokenPipeError:
        # The reader stopped (`| head`): what it read is the answer it wanted.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return 0
