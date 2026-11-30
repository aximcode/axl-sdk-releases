#!/usr/bin/env python3
"""symbol-estimate.py -- roughly how many unit binaries and integration tests a
source change will select, from the LAST build, without building.

    symbol-estimate.py --tree build/x64-debug PATH...

Prints `~N unit binaries, ~M tests` and exits 0, or `unavailable: <why>` and
exits 3 (docs/AXL-Test-Selection-Design.md §4.5). An ESTIMATE, labelled as one
by its caller (which-gates.sh): the selection itself is by image bytes after a
build (scripts/affected-tests.py), because none of this sees a header, a
struct layout, a macro, an inlined function or a data file.

How: each changed source is mapped to its object(s) through the tree's
compile_commands.json -- never by basename, which two files can share. Each
object is then followed through the LINK GRAPH (`ninja -t query`, its
consumers):
  - a linked image (`.so`) or a wrapped one (`.efi`, which the pack wrap
    builds straight from objects): followed on to every registry `.efi` built
    from it -- a tool, a unit binary, a fixture, the busybox copy of a tool,
    its raw and packed variants;
  - libaxl.a: every image links it, and --gc-sections plus archive pull-in
    decide what each keeps, so the object's STRONG global definitions are
    looked up in each image's symbol table, at any binding (the link
    localises everything but the entry point). Weak ones are skipped: they
    are the leaves (memcpy) newlib's own copy wins, kept in every image by
    name whichever copy it is;
  - any other archive (the stand-in C library): followed to ITS consumers --
    none, for one no image links.
Matching by name across images is used ONLY for library members: a directly
linked object's `main` or `_AxlEntry` is in every tool or unit binary, and
would select them all. Images map to tests through test-images.py, the map the
real selector uses, with its arch rule; a test the map cannot see into (`*`
opaque, `?` never observed) counts whenever any image matched, as the selector
counts it.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType

HERE = Path(__file__).resolve().parent
UNIT_RE = re.compile(r"^(AxlTest\w+)\.efi$")
LIBAXL = "lib/libaxl.a"
# `nm -A` lines: "<file>:<addr> <type> <name>" (an undefined symbol has no addr).
NM_RE = re.compile(r"^(.*):[0-9a-fA-F]+ ([A-Za-z]) (\S+)$")
WEAK_TYPES = frozenset("WwVv")


class Unavailable(Exception):
    """The estimate cannot be made; the message says why."""


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), HERE / f"{name}.py")
    if spec is None or spec.loader is None:
        raise Unavailable(f"cannot load scripts/{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def tool(argv: list[str], cwd: Path | None = None) -> list[str]:
    try:
        r = subprocess.run(argv, capture_output=True, text=True, check=False, cwd=cwd)
    except OSError as e:
        raise Unavailable(f"{argv[0]} could not run: {e}") from None
    if r.returncode != 0:
        raise Unavailable(f"{argv[0]} failed (exit {r.returncode}): {r.stderr.strip()[:200]}")
    return r.stdout.splitlines()


def objects_of(root: Path, tree: Path, paths: list[str]) -> list[Path]:
    """The objects the changed sources compile to; Unavailable for a path not
    compiled here (a header, a data file, a source new since the build)."""
    cdb = tree / "compile_commands.json"
    try:
        entries = json.loads(cdb.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Unavailable(f"no compile database ({cdb}): {e}") from None
    by_src: dict[Path, list[Path]] = {}
    for e in entries:
        if "output" in e:
            src = Path(e["directory"], e["file"]).resolve()
            by_src.setdefault(src, []).append(Path(e["directory"], e["output"]))
    objs: list[Path] = []
    for p in paths:
        hits = by_src.get((root / p).resolve())
        if not hits:
            raise Unavailable(f"{p} is not compiled in {tree.name} (a header, a data file "
                              "or a new source) -- only the build can say what it reaches")
        objs.extend(o for o in hits if o.is_file())
    if not objs:
        raise Unavailable(f"no object built yet for {', '.join(paths)} in {tree.name}")
    return objs


def consumers(tree: Path, target: str) -> list[str]:
    """What ninja builds from TARGET (its `outputs:`), tree-relative."""
    out: list[str] = []
    on = False
    try:
        lines = tool(["ninja", "-C", str(tree), "-t", "query", target])
    except Unavailable as e:
        # A file on disk ninja does not build (an intermediate the wrap
        # leaves, a stale image) feeds nothing: no consumers, not an error.
        if "unknown target" in str(e):
            return []
        raise
    for line in lines:
        if line.strip() == "outputs:":
            on = True
        elif on and line.startswith("    "):
            o = line.strip()
            out.append(str(Path(o).relative_to(tree)) if o.startswith("/") else o)
        elif on:
            break
    return out


def walk(tree: Path, starts: list[str], registry: set[str]) -> tuple[set[str], bool]:
    """(the registry images reachable from STARTS through the build graph,
    whether libaxl.a was reached). Walks on through every `.so`, `.efi` and
    non-libaxl `.a`: a packed image is wrapped straight from objects (the
    pack stub, crt0) with no `.so` between, and a raw or packed variant is
    built from another image one or two custom-command hops away."""
    hit: set[str] = set()
    lib = False
    seen: set[str] = set(starts)
    todo = list(starts)
    while todo:
        for c in consumers(tree, todo.pop()):
            if c in seen:
                continue
            seen.add(c)
            if c == LIBAXL:
                lib = True
            elif c.endswith((".so", ".efi", ".a")):
                if c.endswith(".efi") and c in registry:
                    hit.add(c)
                todo.append(c)
    return hit, lib


def keeping(tree: Path, members: list[Path]) -> set[str]:
    """The .so images whose symbol table keeps a STRONG global definition of
    any library member."""
    syms = {m.group(3) for line in tool(["nm", "-A", "-g", "--defined-only", *map(str, members)])
            if (m := NM_RE.match(line)) and m.group(2) not in WEAK_TYPES}
    if not syms:
        raise Unavailable(f"{', '.join(str(m.relative_to(tree)) for m in members)} defines no "
                          "strong global (only weak leaves newlib's copy wins) -- only the "
                          "build can say what it reaches")
    sos = sorted(str(p) for p in tree.rglob("*.so"))
    if not sos:
        raise Unavailable(f"no linked images (*.so) in {tree} -- build it first")
    hit: set[str] = set()
    for line in tool(["nm", "-A", "--defined-only", *sos]):
        m = NM_RE.match(line)
        if m and m.group(3) in syms:
            hit.add(str(Path(m.group(1)).relative_to(tree)))
    return hit


def estimate(root: Path, tree: Path, arch: str, paths: list[str],
             store: Path) -> tuple[set[str], set[str]]:
    """(unit binaries, integration tests) the change is likely to select."""
    ti = load("test-images")
    sel = load("affected-tests")   # its arch rule, not a copy of it
    objs = objects_of(root, tree, paths)
    try:
        registry = set(ti.read_registry(tree))
        mapping: dict[str, set[str]] = ti.map_tests(root, tree, arch, [], store)
    except ti.MapError as e:
        raise Unavailable(str(e)) from None
    hit: set[str] = set()
    members: list[Path] = []
    for obj in objs:
        h, lib = walk(tree, [str(obj.relative_to(tree))], registry)
        hit |= h
        if lib:
            members.append(obj)
    if members:
        # The images keeping a member's code, and what is built from them.
        h, _ = walk(tree, sorted(keeping(tree, members)), registry)
        hit |= h
    it = root / "test" / "integration"
    units = {m.group(1) for p in hit if (m := UNIT_RE.match(p))}
    tests = {t for t, vals in mapping.items()
             if (vals & hit or (hit and ("*" in vals or "?" in vals)))
             and sel.runs_on(" ".join(ti.META_RE.findall(
                 (it / t).read_text(encoding="utf-8", errors="replace"))), ti.ARCH_RE, arch)}
    return units, tests


def main() -> int:
    ap = argparse.ArgumentParser(description="pre-build estimate of a change's selection")
    ap.add_argument("--tree", type=Path, required=True)
    ap.add_argument("--arch", default="X64", choices=["X64", "AARCH64"])
    ap.add_argument("--root", type=Path, default=HERE.parent)
    ap.add_argument("--observed", type=Path)
    ap.add_argument("paths", nargs="+")
    args = ap.parse_args()
    root = args.root.resolve()
    store = args.observed or root / "test" / "integration" / ".test-observed"
    try:
        units, tests = estimate(root, args.tree.resolve(), args.arch, args.paths, store)
    except Unavailable as e:
        print(f"unavailable: {e}")
        return 3
    print(f"~{len(units)} unit binaries, ~{len(tests)} tests")
    return 0


if __name__ == "__main__":
    sys.exit(main())
