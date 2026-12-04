#!/usr/bin/env python3
"""axl_cache_keys -- what a bash test's skip-cache key reads besides its own
script, and the one copy of it: lib/test-cache.sh's `_tc_*` readers call this
CLI, the selector (axltest.runner.select.affected) imports it, and
scripts/check-test-inputs.py and lib/fixture-census.py ask test-cache.sh's
`--literals`, which is `table` here. So the cache, the selector and the gates
cannot disagree on what a test reads.

    axl_cache_keys.py harness                      the harness files
    axl_cache_keys.py named TEST                   the other tests TEST names
    axl_cache_keys.py literals inputs|refs TEST [NAMED...]
                                                   the tree files TEST (and NAMED,
                                                   and the libs each sources) spell
                                                   as a literal path
    axl_cache_keys.py table TEST...                TEST<TAB>PATH for each literal input
                                                   (test-cache.sh --literals)

Paths are relative to the current directory, which is the checkout (or a
fixture tree shaped like one), and sorted bytewise (LC_ALL=C sort). Exit 1
on anything it could not read: a list it could not read is not a list of
nothing, and no answer means no key, so the test runs.

It was bash (lib/test-cache.sh) until 2026-12-02: ~20 ms of forks per test,
8 s for every selection over the suite's ~410 tests.
"""
from __future__ import annotations

import fnmatch
import os
import re
import sys
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path

IT = "test/integration"
# The other tests a test names: it may run one (test-net-latency-starved-qemu.sh
# runs test-net-latency-qemu.sh). A name inside a longer one or a comment only
# adds a file: an extra miss, never a false hit.
NAMED_RE = re.compile(rb"test-[A-Za-z0-9_-]+\.(?:sh|nsh)")
# A lib a test sources through its own directory (lib/discover.sh's
# test_sources): a lib runs AS the test, so a file it reads is the test's too.
SOURCE_RE = re.compile(rb'[ \t\n\r\f\v]*(?:source|\.)[ \t\n\r\f\v]+"?\$(?:\(dirname "\$0"\)'
                       rb"|\{?SCRIPT_DIR\}?|\{?TESTS_DIR\}?)/lib/([A-Za-z0-9_.-]+\.sh)")
# Two roots: $PROJECT_DIR (the checkout) and the test's OWN directory --
# $SCRIPT_DIR, $TESTS_DIR or "$(dirname "$0")", the spellings the tree
# compiles its fixtures through.
LITERAL_RE = re.compile(rb'\$\{?PROJECT_DIR\}?/[A-Za-z0-9._/+@-]+'
                        rb'|\$(?:\{?(?:SCRIPT_DIR|TESTS_DIR)\}?|\(dirname "?\$0"?\))"?/[A-Za-z0-9._/+@-]+')
# Never a key's input: what the build makes is keyed from builds= or
# recorded, and a run's own logs there would miss every key.
SKIP_EXACT = {"", "build", "out", "stage", ".."}
SKIP_PREFIX = ("build/", "out/", "stage/", "../")
# test/integration's own files that are not harness: the test scripts (a test
# is keyed on its own and the ones it names), their companion .nsh, and the
# fixture sources (keyed by the image built from them, or by a literal).
NOT_HARNESS = ("test-*.sh", "test-*.nsh", "*.c", "*.cpp", "*.h")


class KeyReadError(Exception):
    """A reader could not read what it must: no answer, never "none"."""


def _sorted(paths: Iterator[str] | set[str] | list[str]) -> list[str]:
    return sorted(paths, key=os.fsencode)


def _read(root: Path, rel: str) -> bytes:
    try:
        return (root / rel).read_bytes()
    except OSError as e:
        raise KeyReadError(f"{rel}: {e.strerror}") from None


def _files_under(root: Path, top: str) -> Iterator[str]:
    """find TOP -type f ! -name '.*' ! -path '*/__pycache__/*': regular files
    (never a symlink), dot directories descended, symlinked ones not."""
    if (root / top).is_symlink():
        return   # find -P lists a symlinked start, never descends it
    if not (root / top).is_dir():
        raise KeyReadError(f"{top}: no such directory")

    def fail(e: OSError) -> None:
        raise KeyReadError(f"{e.filename}: {e.strerror}")

    for dirpath, dirnames, _ in os.walk(root / top, onerror=fail):
        rel = os.path.relpath(dirpath, root)
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        try:
            with os.scandir(dirpath) as it:
                found = [e.name for e in it
                         if e.is_file(follow_symlinks=False) and not e.name.startswith(".")]
        except OSError as e:
            raise KeyReadError(f"{rel}: {e.strerror}") from None
        yield from (f"{rel}/{n}" for n in found)


def harness_files(root: Path) -> list[str]:
    """Every file whose edit misses every key once (wrong in the safe
    direction only): all of scripts/, test/pool/ and test/integration/lib/;
    test/integration's own files but the tests and fixture sources (top
    level only), data/ and fixtures/; and of the runner package
    (axltest.runner, which the scripts/ shims run) its __init__.py, meta.py
    and runner/. Dotfiles are not harness (.last-run-stamp changes every
    run), nor is __pycache__."""
    out = [p for top in ("scripts", "test/pool", f"{IT}/lib") for p in _files_under(root, top)]
    try:
        with os.scandir(root / IT) as it:
            out += [f"{IT}/{e.name}" for e in it
                    if e.is_file(follow_symlinks=False) and not e.name.startswith(".")
                    and not any(fnmatch.fnmatchcase(e.name, g) for g in NOT_HARNESS)]
    except OSError as e:
        raise KeyReadError(f"{IT}: {e.strerror}") from None
    # data/ and fixtures/ may legitimately not exist; nothing else may.
    for d in (f"{IT}/data", f"{IT}/fixtures"):
        if (root / d).is_dir():
            out += _files_under(root, d)
    pkg = "test/axltest"
    out += [p for p in (f"{pkg}/__init__.py", f"{pkg}/meta.py") if (root / p).is_file()]
    if (root / pkg / "runner").is_dir():
        out += _files_under(root, f"{pkg}/runner")
    return _sorted(out)


def named_tests(root: Path, test: str) -> list[str]:
    """The OTHER test scripts @test names, followed to the end of the chain
    (a test that runs one that runs a third is keyed on all three)."""
    seen = {test}
    todo = [test]
    while todo:
        cur = todo.pop(0)
        if not (root / IT / cur).is_file():
            continue
        for m in NAMED_RE.findall(_read(root, f"{IT}/{cur}")):
            n = m.decode()
            if n not in seen and (root / IT / n).is_file():
                seen.add(n)
                todo.append(n)
    seen.discard(test)
    return _sorted(f"{IT}/{n}" for n in seen)


def test_sources(root: Path, path: str) -> list[str]:
    """@path and every lib it sources, transitively (lib/discover.sh's
    test_sources over test/integration)."""
    srcs = [path]
    i = 0
    while i < len(srcs):
        for line in _read(root, srcs[i]).split(b"\n"):
            m = SOURCE_RE.match(line)
            if m:
                lib = f"{IT}/lib/{m.group(1).decode()}"
                if (root / lib).is_file() and lib not in srcs:
                    srcs.append(lib)
        i += 1
    return srcs


def literal_paths(root: Path, test: str, named: Sequence[str], refs: bool) -> list[str]:
    """Every tree FILE @test, or a test it names (@named), or a lib either
    sources, spells as a literal path -- with @refs, also every such name
    that is not there at all (a DELETED fixture a test still names: the
    selector judges a deletion as an edit; never a key's input). A
    directory never counts (deps/json-corpora is thousands of files), nor a
    literal that continues with an expansion (`$PROJECT_DIR/share/$n` names
    a prefix), nor anything under build/, out/ or stage/."""
    files = [p for p in (f"{IT}/{test}", *named) if (root / p).is_file()]
    libs: list[str] = []
    for p in files:
        libs += [q for q in test_sources(root, p)
                 if q != p and q not in files and q not in libs]
    out: set[str] = set()
    for f in (*files, *libs):
        for m in LITERAL_RE.findall(_read(root, f)):
            p = m.decode()
            if "PROJECT_DIR" in p:
                p = p.split("PROJECT_DIR", 1)[1].removeprefix("}").removeprefix("/")
            else:
                p = f"{IT}/{p.split('/', 1)[1]}"
            p = p.removesuffix("/")
            if (p in SKIP_EXACT or p.startswith(SKIP_PREFIX) or "/../" in p
                    or p.endswith("/..")):
                continue
            if (root / p).is_file() or (refs and not os.path.exists(root / p)):
                out.add(p)
    return _sorted(out)


def _table(root: Path, tests: Sequence[str]) -> int:
    """test-cache.sh --literals: TEST<TAB>PATH for each tree file the key
    reads from TEST's literal paths. A test it cannot read is named, and the
    rest still answered; any such fails the run."""
    rc = 0
    for t in tests:
        t = t.rsplit("/", 1)[-1]
        try:
            lit = literal_paths(root, t, named_tests(root, t), refs=False)
        except KeyReadError as e:
            print(f"test-cache.sh: cannot read the literal paths of {t}: {e}", file=sys.stderr)
            rc = 1
            continue
        _emit(f"{t}\t{p}" for p in lit)
    return rc


def _emit(lines: Iterable[str]) -> None:
    """Each line as the bytes of its name: a file name that is not UTF-8
    (surrogate-escaped by os) is printed as it is, as find and grep did."""
    sys.stdout.flush()
    sys.stdout.buffer.write(b"".join(os.fsencode(ln) + b"\n" for ln in lines))
    sys.stdout.buffer.flush()


def main(argv: Sequence[str]) -> int:
    """The CLI (module docstring); the checkout is the current directory."""
    root = Path(".")
    usage = ("usage: axl_cache_keys.py harness | named TEST | "
             "literals inputs|refs TEST [NAMED...] | table TEST...")
    try:
        match list(argv):
            case ["harness"]:
                out = harness_files(root)
            case ["named", test]:
                out = named_tests(root, test)
            case ["literals", ("inputs" | "refs") as kind, test, *named]:
                out = literal_paths(root, test, named, refs=kind == "refs")
            case ["table", *tests] if tests:
                return _table(root, tests)
            case _:
                print(usage, file=sys.stderr)
                return 2
    except KeyReadError as e:
        print(f"axl_cache_keys: {e}", file=sys.stderr)
        return 1
    _emit(out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
