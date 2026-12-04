#!/usr/bin/env python3
"""Record the runner parity corpora's answers (parity.py), against the old bash.

Runs every recordable row of fixtures/{which-gates,run-integration,verify}-
corpus.txt twice -- by the bash read from git history and by this checkout's
shim, over the same inputs -- and writes the shim's answers to
fixtures/<corpus>-golden.json only when

    an unmarked row's two answers agree byte for byte, and
    a row marked !<fix> has two answers that differ.

A row that breaks either is named, nothing is written for its corpus, and the
exit status is 1. Run it after adding a row, or after an intended change to a
runner command's output (mark the rows it changes), and review the JSON diff.

Usage: record_goldens.py [--listing CHECKOUT] [CORPUS...]
    --listing CHECKOUT   first record the which-gates tree listings anew, from
                         CHECKOUT (a worktree of FROZEN, both trees configured);
                         for a new FROZEN only
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent)]

import parity  # noqa: E402
import test_runner_select_gates as gates  # noqa: E402
import test_runner_test as ri  # noqa: E402
import test_runner_verify as verify  # noqa: E402
from axltest.runner import tree as treelib  # noqa: E402
from parity import Answer  # noqa: E402

# One answer: its key, whether it is marked, the bash's and the shim's as they
# are compared, the shim's as it is recorded.
Pair = tuple[str, bool, Answer, Answer, Answer]


def gates_pairs(d: Path) -> Iterator[Pair]:
    f = gates.make_frozen(d)
    for row in gates.ROWS:
        for lc in row.locales:
            parity.require_locale(lc)
            shim = gates.portable(f, gates.shim_answer(f, row.args, lc))
            yield (gates.key(row, lc), bool(row.fixes),
                   gates.portable(f, gates.bash_answer(f, row.args, lc)), shim, shim)


def ri_pairs(d: Path) -> Iterator[Pair]:
    w = ri.make_work(d)
    for row in filter(ri.recordable, ri.ROWS):
        for lc in row.locales:
            parity.require_locale(lc)
            shim = ri.portable(w, row, ri.shim_answer(w, row, lc))
            yield (ri.key(row, lc), bool(row.fixes),
                   ri.portable(w, row, ri.bash_answer(w, row, lc)), shim, shim)


def verify_pairs(d: Path) -> Iterator[Pair]:
    w = verify.make_work(d)
    for row in filter(verify.recordable, verify.ROWS):
        for lc in row.locales:
            parity.require_locale(lc)
            shim = verify.portable(w, verify.shim_answer(w, row, lc))
            yield (verify.key(row, lc), bool(row.fixes),
                   verify.alike(verify.portable(w, verify.bash_answer(w, row, lc)), verify.BASH_JOBS),
                   verify.alike(shim, verify.SHIM_JOBS), shim)


CORPORA: dict[str, Callable[[Path], Iterator[Pair]]] = {
    gates.NAME: gates_pairs, ri.NAME: ri_pairs, verify.NAME: verify_pairs}


def record(name: str) -> bool:
    """Record corpus @name; False when a row refused it."""
    answers: dict[str, Answer] = {}
    bad = 0
    with parity.work_dir("record") as d:
        for key, marked, bash, shim, recorded in CORPORA[name](d):
            if marked == (bash == shim):
                bad += 1
                print(f"{name}: {key}: " + ("marked !<fix>, yet the shim answers as the bash did"
                                            if marked else "the shim differs from the bash"))
                if not marked:
                    print(f"  bash: {bash}\n  shim: {shim}")
            answers[key] = recorded
    if bad:
        print(f"{name}: {bad} row(s) refused; not recorded")
        return False
    wrote = parity.write_goldens(name, answers)
    print(f"{name}: {len(answers)} answers, {'recorded' if wrote else 'unchanged'}")
    return True


def record_listings(checkout: Path) -> None:
    """fixtures/which-gates-listing-<tree>.txt: the name and labels of each test
    @checkout, one of FROZEN with both trees configured, registers."""
    checkout = checkout.resolve()
    head = subprocess.run(["git", "-C", str(checkout), "rev-parse", "HEAD"], env=parity.clean_env(),
                          capture_output=True, text=True, check=True).stdout.strip()
    if head != gates.FROZEN:
        sys.exit(f"record_goldens: {checkout} is at {head}, not FROZEN ({gates.FROZEN})")
    texts: dict[str, str] = {}
    for tree in ("x64-debug", "aa64-debug"):
        t = checkout / "build" / tree
        ctest = treelib.cache_value(t, "CMAKE_CTEST_COMMAND")
        if ctest is None:
            sys.exit(f"record_goldens: {t} names no ctest (is it configured?)")
        raw = subprocess.run(treelib.lister_argv(Path(ctest), t), env=treelib.selection_env(),
                             cwd=checkout, capture_output=True, check=True).stdout
        lines: list[str] = []
        for test in json.loads(raw)["tests"]:
            labels = [x for p in test.get("properties", []) if p["name"] == "LABELS"
                      for x in p["value"]]
            lines.append(f"{test['name']}\t{','.join(labels)}\n")
        texts[tree] = "".join(lines)
    for tree, text in texts.items():
        (parity.FIXTURES / gates.LISTING.format(tree)).write_text(text, encoding="utf-8")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--listing", type=Path, metavar="CHECKOUT",
                    help="first record the tree listings anew from CHECKOUT (one of FROZEN)")
    ap.add_argument("corpus", nargs="*", help="which corpora (default: every one)")
    a = ap.parse_args(argv)
    unknown = [n for n in a.corpus if n not in CORPORA]
    if unknown:
        ap.error(f"no such corpus: {', '.join(unknown)} (known: {', '.join(CORPORA)})")
    if a.listing is not None:
        record_listings(a.listing)
    return 0 if all([record(n) for n in a.corpus or CORPORA]) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
