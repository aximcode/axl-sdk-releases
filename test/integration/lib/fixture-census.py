#!/usr/bin/env python3
"""fixture-census.py -- is every fixture beside the tests reached by a key?

Since docs/AXL-Test-Runner-Port-Design.md §6 S1 and S8, a fixture source
beside the tests (test/integration/*.c, *.cpp, *.h) and a test's .nsh
(test-*.nsh) are not harness: an edit to one selects, and misses the skip
cache of, only what reaches it. Something must, or the edit is invisible --
S1 shipped on the premise that a test compiling a fixture names it as a
literal $PROJECT_DIR path, and twelve tests compiled theirs as
$SCRIPT_DIR/x.cpp instead (the review's C1). This is the detector that
premise lacked. Two questions:

- ORPHAN: a fixture no test's key reads (lib/test-cache.sh's own reader,
  `test-cache.sh --literals`, plus each test's companion .nsh and a
  test-*.nsh a test names) and no build tree's graph builds from (`ninja -t
  inputs all` and `ninja -t deps`: an image's bytes judge it), and no
  pytest file names as a string literal (`"test/integration/x.cpp"`: a source
  it compiles with the staged SDK -- what the selector's py_literal_refs
  reads to select that file).
- UNKEYED: a fixture a test, or a lib/*.sh it sources, names through the
  test's own directory ($SCRIPT_DIR/x, ${SCRIPT_DIR}/x, $TESTS_DIR/x,
  "$(dirname "$0")"/x) or through $PROJECT_DIR/test/integration/x, which
  that test's key does not hold. Parsed HERE, independently of the reader,
  so a spelling the reader misses shows.

Usage: fixture-census.py --repo DIR [--tree BUILD_DIR]...
Prints `orphan: PATH` and `unkeyed: TEST -> PATH` lines, sorted. Exit 0
none, 1 some, 2 could not judge (a reader or a graph that could not be
read -- never "none").
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

FIXTURE_RE = re.compile(r"^(?:[^/]+\.(?:c|cpp|h)|test-[^/]+\.nsh)$")
# A reference through the test's own directory, or the checkout's
# test/integration: the file name after it, which must be top-level.
REF_RE = re.compile(r"""(?:\$\{?(?:SCRIPT_DIR|TESTS_DIR)\}?|\$\(dirname "?\$0"?\))"?/([A-Za-z0-9._+@-]+)"""
                    r"""|\$\{?PROJECT_DIR\}?/test/integration/([A-Za-z0-9._+@-]+)""")
SOURCE_RE = re.compile(r"""^\s*(?:source|\.)\s+"?\$(?:\(dirname "\$0"\)|\{?SCRIPT_DIR\}?|\{?TESTS_DIR\}?)"""
                       r"""/lib/([A-Za-z0-9_.-]+\.sh)""", re.M)
NAMED_NSH_RE = re.compile(r"test-[A-Za-z0-9_-]+\.nsh")
# A fixture a pytest file names as a string literal (axltest.runner.select.
# affected's py_literal_refs reads the same).
PY_LITERAL_RE = re.compile(r"""["'](test/integration/[A-Za-z0-9._+@-]+)["']""")


class Unjudged(Exception):
    """The census could not read something it needs."""


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def sources(test: Path, it: Path) -> list[Path]:
    """@test and every lib/*.sh it sources, transitively."""
    out = [test]
    i = 0
    while i < len(out):
        for name in SOURCE_RE.findall(read(out[i])):
            lib = it / "lib" / name
            if lib.is_file() and lib not in out:
                out.append(lib)
        i += 1
    return out


def literals(repo: Path, tests: list[str]) -> dict[str, set[str]]:
    """Each test's key reader answer (lib/test-cache.sh --literals)."""
    r = subprocess.run(["bash", str(repo / "test" / "integration" / "lib" / "test-cache.sh"),
                        "--literals", *tests], capture_output=True, text=True, check=False)
    if r.returncode != 0:
        raise Unjudged(f"test-cache.sh --literals failed (exit {r.returncode}): {r.stderr.strip()}")
    out: dict[str, set[str]] = {t: set() for t in tests}
    for line in r.stdout.splitlines():
        t, _, p = line.partition("\t")
        if t in out and p:
            out[t].add(p)
    return out


def graph(repo: Path, tree: Path) -> set[str]:
    """The tree-relative-to-repo files its build graph reads."""
    found: set[str] = set()
    for tool in (["-t", "inputs", "all"], ["-t", "deps"]):
        r = subprocess.run(["ninja", "-C", str(tree), *tool], capture_output=True, text=True,
                           check=False)
        if r.returncode != 0:
            raise Unjudged(f"ninja {' '.join(tool)} on {tree} failed (exit {r.returncode}): "
                           f"{r.stderr.strip()[-300:]}")
        for line in r.stdout.splitlines():
            p = line.strip()
            if not p or p.endswith(":") or " " in p:
                continue
            path = Path(p) if p.startswith("/") else tree / p
            try:
                found.add(str(path.resolve().relative_to(repo)))
            except ValueError:
                continue
    return found


def census(repo: Path, trees: list[Path]) -> list[str]:
    it = repo / "test" / "integration"
    fixtures = sorted(f"test/integration/{p.name}" for p in it.iterdir()
                      if p.is_file() and FIXTURE_RE.match(p.name))
    tests = sorted(p.name for p in it.glob("test-*.sh"))
    lit = literals(repo, tests)
    keyed: dict[str, set[str]] = {}
    for t in tests:
        k = set(lit[t])
        companion = f"test/integration/{t[:-3]}.nsh"
        if (repo / companion).is_file():
            k.add(companion)
        k |= {f"test/integration/{n}" for n in NAMED_NSH_RE.findall(read(it / t))}
        keyed[t] = k
    built: set[str] = set()
    for tree in trees:
        built |= graph(repo, tree)
    every_key: set[str] = set()
    for k in keyed.values():
        every_key |= k
    # The pytest tree: test/ but the bash tests, fuzz, the pool client and
    # the hardware dumps (axltest.runner.select.layout.NOT_PY).
    for py in sorted(p for p in (repo / "test").rglob("test_*.py")
                     if p.relative_to(repo / "test").parts[0] not in ("integration", "fuzz", "pool", "fixtures")):
        every_key |= set(PY_LITERAL_RE.findall(read(py)))
    out = [f"orphan: {f}" for f in fixtures if f not in every_key and f not in built]
    fixture_set = set(fixtures)
    for t in tests:
        for src in sources(it / t, it):
            for a, b in REF_RE.findall(read(src)):
                f = f"test/integration/{a or b}"
                if f in fixture_set and f not in keyed[t]:
                    out.append(f"unkeyed: {t} -> {f}")
    return sorted(set(out))


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="every fixture beside the tests reached by a key")
    ap.add_argument("--repo", type=Path, required=True)
    ap.add_argument("--tree", type=Path, action="append", default=None)
    args = ap.parse_args(argv)
    repo: Path = args.repo.resolve()
    given: list[Path] = args.tree or []
    trees = [t.resolve() for t in given]
    try:
        found = census(repo, trees)
    except (Unjudged, OSError) as e:
        print(f"fixture-census: could not judge: {e}", file=sys.stderr)
        return 2
    for line in found:
        print(line)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
