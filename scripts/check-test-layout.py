#!/usr/bin/env python3
"""check-test-layout.py -- gate.check-test-layout: the test tree is laid out
module first (docs/AXL-Test-Runner-Port-Design.md §17), and stays so.

A module's tests live in ONE directory, test/<module>/ (a src/ directory;
test/net/<feature>/ for net, test/tools/<tool>/ for a tool's own code): its
unit C, its pytest files, and its data under fixtures/. This fails:

  - a top-level directory of test/ that is no src/ module and none of
    layout.KEPT_DIRS, or a file at its root that is none of layout.ROOT_FILES
    (a test at the root has no module);
  - test/net/<x>/ that is no layout.NET_FEATURES, test/tools/<x>/ that names
    no tool (tools/<x>.c or tools/<x>/);
  - a file in a module directory, outside fixtures/, that is not code (a
    test_*.py, a .py helper, an axl-test-*.c, a .h, a .md, a harness .sh):
    data belongs in that directory's fixtures/;
  - a test_*.py under a directory pytest never enters (layout.NO_RECURSE, at
    any depth): it would run nowhere -- while selection called it framework;
  - an axl-test-*.c or a test_*.py outside a module directory;
  - a file in test/integration/ that it did not hold at the move (FROZEN, the
    snapshot beside this script): the bash tree only shrinks -- P9 converts a
    test to pytest, in its module's directory, and deletes the bash one with
    no edit here. A new file there means editing the snapshot: a harness
    change, in plain sight in the diff. (Dot paths -- the caches -- are not
    judged.)

Exit: 0 clean (and what it counted); 1 a problem, each named; 2 it could not
judge -- no snapshot, no test/ or src/, or no test at all (a gate that
counted nothing cannot have looked). The directory and module rules are
layout.py's, the selector's own.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "test"))

from axltest.runner.select import layout  # noqa: E402

CODE_SUFFIXES = (".py", ".h", ".md")


FROZEN = "scripts/check-test-layout.frozen"


def _files(top: Path, dotfiles: bool) -> list[Path]:
    """Every file under @top but in a dot directory or __pycache__ (and,
    unless @dotfiles, a dotfile)."""
    out: list[Path] = []
    for p in sorted(top.rglob("*")):
        rel = p.relative_to(top).parts
        if (p.is_file() and not any(x.startswith(".") or x == "__pycache__" for x in rel[:-1])
                and (dotfiles or not rel[-1].startswith("."))):
            out.append(p)
    return out


def problems(root: Path, frozen: set[str]) -> tuple[list[str], tuple[int, int, int, int]]:
    """Every problem with @root's test/ tree, and what was counted: unit
    sources, pytest files, directories holding tests, bash tests left."""
    test, src, tools = root / "test", root / "src", root / "tools"
    modules = {p.name for p in src.iterdir() if p.is_dir()}
    why: list[str] = []
    for p in sorted(test.iterdir()):
        if p.name.startswith(".") or p.name == "__pycache__":
            continue
        if p.is_dir() and p.name not in modules and p.name not in layout.KEPT_DIRS:
            why.append(f"test/{p.name}/: no src/ module, and not one of {', '.join(layout.KEPT_DIRS)}")
        elif p.is_file() and p.name not in layout.ROOT_FILES:
            why.append(f"test/{p.name}: only {', '.join(layout.ROOT_FILES)} belong at the root of "
                       f"test/ -- a test goes in its module's directory")
    for sub, ok, what in (("net", lambda n: n in layout.NET_FEATURES or n == "fixtures",
                           lambda n: f"test/net/{n}/: no net feature ({', '.join(layout.NET_FEATURES)}) "
                                     f"-- a new one is added to layout.NET_FEATURES with the design"),
                          ("tools", lambda n: n == "fixtures" or (tools / f"{n}.c").is_file()
                           or (tools / n).is_dir(),
                           lambda n: f"test/tools/{n}/: no tool tools/{n}.c or tools/{n}/")):
        if (test / sub).is_dir():
            why += [what(d.name) for d in sorted((test / sub).iterdir())
                    if d.is_dir() and d.name != "__pycache__" and not ok(d.name)]
    units = pytests = 0
    dirs: set[str] = set()
    for p in _files(test, dotfiles=True):
        rel = p.relative_to(test)
        parts = rel.parts
        top = parts[0]
        name = p.name
        is_unit = name.startswith("axl-test-") and name.endswith(".c")
        is_py_test = name.startswith("test_") and name.endswith(".py")
        if top in ("integration", "fuzz"):
            continue
        if is_py_test and any(d in layout.NO_RECURSE for d in parts[:-1]):
            hidden = next(d for d in parts[:-1] if d in layout.NO_RECURSE)
            why.append(f"test/{rel.as_posix()}: pytest never collects a test under {hidden}/ "
                       f"(pytest.ini norecursedirs)")
            continue
        in_module = len(parts) > 1 and top not in layout.NOT_MODULE
        if is_unit and not in_module:
            why.append(f"test/{rel.as_posix()}: a unit test source outside a module directory")
            continue
        if is_py_test and not in_module and len(parts) > 1 and top not in ("pool", "fixtures"):
            why.append(f"test/{rel.as_posix()}: a pytest file outside a module directory")
            continue
        if not in_module or "fixtures" in parts[:-1]:
            continue
        if is_unit or is_py_test:
            units += is_unit
            pytests += is_py_test
            dirs.add(rel.parent.as_posix())
            continue
        code = name.endswith(CODE_SUFFIXES) or (top == "harness" and name.endswith(".sh"))
        if not code:
            why.append(f"test/{rel.as_posix()}: data in a module directory -- it belongs in "
                       f"test/{rel.parent.as_posix()}/fixtures/")
    it = test / "integration"
    now = {p.relative_to(root).as_posix() for p in _files(it, dotfiles=False)} if it.is_dir() else set[str]()
    why += [f"{f}: new in test/integration/ since the move -- a new test is written in "
            f"pytest, in its module's directory; the bash tree only shrinks"
            for f in sorted(now - frozen)]
    bash = sum(1 for f in now if _is_bash_test(f))
    return why, (units, pytests, len(dirs), bash)


def _is_bash_test(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return rel.count("/") == 2 and name.startswith("test-") and name.endswith(".sh")


def main() -> int:
    """The gate; --root names a checkout (default: this one), --frozen the
    snapshot (default: the checkout's FROZEN). The registration names the
    snapshot, so which-gates routes an edit of it to this gate."""
    ap = argparse.ArgumentParser(description="the test tree laid out module first (§17)")
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--frozen", type=Path, default=None)
    args = ap.parse_args()
    root: Path = args.root
    snap: Path = args.frozen or root / FROZEN
    for need, what in ((snap, ""), (root / "test", ""), (root / "src", ": no module to judge by")):
        if not need.exists():
            print(f"check-test-layout: CANNOT RUN -- no {need}{what}", file=sys.stderr)
            return 2
    frozen = {ln.strip() for ln in snap.read_text().splitlines()
              if ln.strip() and not ln.strip().startswith("#")}
    why, (units, pytests, dirs, bash) = problems(root, frozen)
    if why:
        print(f"check-test-layout: FAIL -- {len(why)} problem(s):")
        for w in why:
            print(f"  {w}")
        return 1
    if units + pytests == 0:
        print("check-test-layout: CANNOT RUN -- no unit source or pytest file under test/: "
              "it could not have looked", file=sys.stderr)
        return 2
    total = sum(1 for f in frozen if _is_bash_test(f))
    print(f"check-test-layout: clean -- {units} unit sources and {pytests} pytest files in "
          f"{dirs} test directories; {bash} of {total} bash tests left in test/integration/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
