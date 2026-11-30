#!/usr/bin/env python3
"""check-test-inputs.py -- every tree file a test hands its guest is in the
skip cache's key, or says why it is not.

The skip cache (test/integration/lib/test-cache.sh) skips a test whose inputs
match its last green run, and "a cached green means the tests actually ran
against your code" holds only while every file the guest is given is IN the
key. A test that copies a tree file into $TEST_STAGING, or `--mount`s an
in-repo directory, without that file reaching the key is a FALSE HIT waiting
for an edit: the test reads green without running. Two reviews found ten such
sites by hand (09147d6b); this finds the next one.

WHAT IS IN THE KEY, by the key's own readers -- this asks them rather than
keeping a second copy:
  - a tree file the test (or a test it names) spells as a literal
    `$PROJECT_DIR/...` path, directly or through a variable set from one
    (`test-cache.sh --literals`);
  - a product of the test's declared `builds=` targets, from the build graph
    (`build-products.sh --tree`);
  - a file the test RECORDS: an argument of test_record_input,
    cache_record_input or test_add_efi in the same file;
  - the harness (test/integration's non-test files): always hashed.

THE RULE. A copy (cp, install, ln, rsync, mv), a redirect or a tee into
$TEST_STAGING -- or into a directory the file passes to `--mount` -- whose
source is a tree file, and every `--mount` of an in-repo path, must have its
source in the key as above, or carry the marker on the line or the comment
lines directly above it:

    # test-input: not-keyed -- <why>

A directory is never keyed (it may hold thousands of files), so a `--mount`
of one always needs the marker, which states the decision where it is made.

Scanned: test/integration/test-*.sh, common-test.sh and lib/*.sh (a lib has no
literals or builds= of its own: there, only a record or the marker covers a
copy). Not scanned: scripts/run-qemu.sh, which records what it stages itself.

A command is found behind a keyword or prefix (`then cp`, `timeout 5 cp`),
`--mount=PATH` is a mount, and `dd if=` a source. A bare relative path that
names a tree file (after a `cd`) is a source no literal covers.

WHAT IT CANNOT SEE, said rather than hidden: a source with a leading
expansion it cannot resolve to a root (a function argument, `$(...)`, an
array, a variable no scanned file sets) is not judged but COUNTED as
unresolved in the clean line, beside the "not tree files" (plain text, a
mktemp) and the lines it could not parse; `-v` lists every verdict. Not
seen at all: a write whose destination is a loop's redirect (`done > $F`)
or a pipe into `tar -C`. It fails outright when the key's readers cannot
run, and when it finds no staging write at all -- a parser that sees
nothing would report clean forever.

Usage: scripts/check-test-inputs.py --tree BUILD_TREE [--root DIR]
  --tree  a configured CMake tree (its build.ninja names the builds= products)
  --root  the source tree to scan (default: this checkout; a fixture's in the
          gate's own test)
Exit: 0 clean; 1 an unkeyed input, or the check could not run.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from axl_test_inputs import (MARKER, Scan, Site, classify, expand, normalize, product_re,
                             scan_file, staged_sources)


def judge(site: Site, kind: str, vals: set[str], is_test: bool, recorded: set[str],
          scan: Scan, literals: set[str], products: list[str]) -> str:
    """How @site's source reaches the key: a counts key, "none" (not a tree
    file), or "" (it does not)."""
    if kind in {"none", "unresolved"} or (kind == "harness" and not site.mount):
        return kind               # (a harness FILE is hashed; a mounted dir never is)
    if site.marked:
        return "marked"
    if site.mount:
        return ""                    # a directory: only the marker covers it
    # By literal path and builds= first, so the counts say what the key
    # reads on its own, then by record.
    if is_test and kind == "source" and all(v in literals for v in vals):
        return "literal"
    pats = [product_re(v) for v in vals] if kind == "build" else []
    if is_test and kind == "build" and all(
            pat is not None and any(pat.fullmatch(p) for p in products) for pat in pats):
        return "builds"
    if (expand(site.word, scan.assigns) | {normalize(site.word)}) & recorded:
        return "recorded"
    return ""


def helper(cmd: list[str]) -> list[tuple[str, str]]:
    """`TEST<TAB>VALUE` lines from a key reader; SystemExit when it cannot run."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except OSError as e:
        raise SystemExit(f"check-test-inputs: FAIL -- could not run {cmd[1]}: {e}") from None
    if r.returncode != 0:
        raise SystemExit(f"check-test-inputs: FAIL -- {' '.join(cmd[1:3])} could not answer "
                         f"(exit {r.returncode}):\n{r.stderr.strip()}")
    pairs: list[tuple[str, str]] = []
    for line in r.stdout.splitlines():
        t, _, v = line.partition("\t")
        if t and v:
            pairs.append((t, v))
    return pairs


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--tree", required=True, type=Path)
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    ap.add_argument("-v", "--verbose", action="store_true",
                    help="print every staged source and how it was judged")
    ns = ap.parse_args()
    root: Path = ns.root.resolve()
    tree: Path = ns.tree.resolve()
    it = root / "test" / "integration"
    tests = sorted(it.glob("test-*.sh"))
    libs = [p for p in [it / "common-test.sh", *sorted((it / "lib").glob("*.sh"))] if p.is_file()]
    if not tests or not (tree / "build.ninja").is_file():
        print(f"check-test-inputs: FAIL -- nothing to check: {len(tests)} test(s) under {it}, "
              f"{'a' if (tree / 'build.ninja').is_file() else 'no'} build.ninja in {tree}")
        return 1
    names = [t.name for t in tests]
    literals: dict[str, set[str]] = {}
    for t, p in helper(["bash", str(it / "lib" / "test-cache.sh"), "--literals", *names]):
        literals.setdefault(t, set()).add(p)
    products: dict[str, list[str]] = {}
    for t, p in helper(["bash", str(it / "lib" / "build-products.sh"), "--tree", str(tree),
                        "X64", *[str(x) for x in tests]]):
        rel = p[len(str(tree)) + 1:] if p.startswith(f"{tree}/") else p
        products.setdefault(Path(t).name, []).append(rel)

    problems: list[str] = []
    counts = {"writes": 0, "literal": 0, "builds": 0, "recorded": 0, "marked": 0,
              "harness": 0, "none": 0, "unresolved": 0, "unparsed": 0}
    # What the libs assign (TEST_BUILD_DIR, TEST_TMPDIR, ...) resolves a
    # variable a file uses but does not set itself; its own assignment wins.
    lib_assigns: dict[str, list[str]] = {}
    for path in libs:
        for k, v in scan_file(path)[0].assigns.items():
            lib_assigns.setdefault(k, []).extend(v)
    for path in [*tests, *libs]:
        scan, unparsed = scan_file(path)
        scan.assigns = {**lib_assigns, **scan.assigns}
        counts["unparsed"] += len(unparsed)
        if ns.verbose:
            for no in unparsed:
                print(f"  {path.relative_to(root)}:{no}: UNPARSED (not judged)")
        is_test = path in tests
        recorded: set[str] = set()
        for w in scan.records:
            recorded |= expand(w, scan.assigns) | {normalize(w)}
        for site in staged_sources(scan, path):
            counts["writes"] += 1
            kind, vals = classify(site.word, scan, root)
            where = f"{path.relative_to(root)}:{site.no}"
            verdict = judge(site, kind, vals, is_test, recorded, scan,
                            literals.get(path.name, set()), products.get(path.name, []))
            if ns.verbose:
                print(f"  {where}: {'mount' if site.mount else 'copy'} {site.word} [{kind}] "
                      f"-> {verdict or 'UNKEYED'}")
            if verdict in counts:
                counts[verdict] += 1
            if verdict:
                continue
            what = "a --mount of" if site.mount else "a copy into the guest of"
            why = {"source": "not a literal path to a file the key reads",
                   "build": "not a product of this test's builds=" if is_test
                            else "a build output a lib stages without recording it",
                   "stage": "a staged-SDK file nothing keys"}.get(kind, "not in the key")
            if site.mount:
                why = "a directory is never keyed"
            problems.append(f"{where}: {what} {site.word} -- {why}")

    if counts["writes"] == 0:
        print("check-test-inputs: FAIL -- found no staging write at all in "
              f"{len(tests)} tests and {len(libs)} libs. The parser is blind; a gate that")
        print("  inspects nothing reports clean forever.")
        return 1
    if problems:
        print("check-test-inputs: FAIL -- a tree file reaches the guest outside the skip-cache key:")
        for p in problems:
            print(f"    {p}")
        print()
        print("  Edit that file and a cached run reads green without running the test.")
        print("  Name it to the key: a literal \"$PROJECT_DIR/<file>\" path, a builds= target")
        print("  that produces it, or test_record_input <file> where it is staged. If it is")
        print("  deliberately not keyed, say why on the line above:")
        print(f"      # {MARKER} -- <why>")
        return 1
    print(f"check-test-inputs: clean -- {counts['writes']} staged source(s) in {len(tests)} tests "
          f"and {len(libs)} libs: {counts['literal']} keyed by literal path, {counts['builds']} "
          f"by builds=, {counts['recorded']} recorded, {counts['harness']} harness, "
          f"{counts['marked']} marked not-keyed, {counts['none']} not tree files; "
          f"{counts['unresolved']} unresolved "
          f"and {counts['unparsed']} unparsed line(s) not judged.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
