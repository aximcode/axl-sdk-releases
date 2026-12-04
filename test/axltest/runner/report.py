"""axltest.runner.report -- render a ctest JUnit file the way the front ends print.

run-integration.sh and verify.sh are thin front ends over CTest (slice 5a
step 6, decision 1; docs/AXL-Build-System-Design.md §10.8). Each runs ctest
with `--output-junit` and prints its summary from that file through here, so
the rendering is one pure function, pinned on JUnit files captured from real
ctest runs (test/integration/test-ctest-report.sh). Every caller reaches it
through scripts/ctest-report.py, a shim that calls main() (port phase P2,
docs/AXL-Test-Runner-Port-Design.md §7), so its messages still name
`ctest-report`. Standard library only, as the whole runner is.

  runner   the integration runner's per-test lines and headline:
             `integration: pool: <what integration.pool said>`  (first,
                         when that check ran and passed: the run's pool is
                         the registration's to decide and to say), then
                         what integration.pool-keys said (the class keys)
                         and integration.pool-unserved (the guest= tests
                         whose class the pool does not serve: booted)
             `  <name> PASS|FAIL|TIMEOUT|SKIP|UNJUDGED|CACHED <n>s ...`
                                                              (sorted)
             `integration: P passed, F failed[, K SKIPPED][, U UNJUDGED] (<ARCH>)`
             `    skipped: <name>`   (one per skip)
             `    unjudged: <name>`  (one per UNJUDGED test)
           <name> is how the test prints itself: a bash test
           (integration.test-foo) as its script, test-foo.sh; a pytest test
           (labelled pytest: pytest.<file>, pytest.<file>::<node>) as its
           CTest name, which axltest's plugin prints
           (docs/AXL-Test-Phase2-Design.md §4.2.3). A test is any testcase
           labelled integration or pytest; anything else is a fixture.
           An UNJUDGED test (lib/run-one.sh: a 77 that printed an
           `UNJUDGED: <why>` line -- timing bounds missed while the host
           starved the guest of CPU, or a package install whose mirror did not
           answer) is ctest's skip, but neither a pass nor a
           skip here: counted on its own, and with nothing failed the exit is
           3, never 0 -- not red, not green.

  units    `axltest test`'s unit lines (axltest.runner.test), for the unit
           tests it named (--expect): `  <name> PASS|SKIP|FAIL|NOT RUN <n>s`
           (sorted; unit.one-boot's Results line after its own), a failed
           unit fixture's last lines, the ratchet's and the unit-mp balance's
           own lines, and `unit: P passed, F failed[, K SKIPPED] (<ARCH>)`.

  unjudged the names (as above) of the UNJUDGED tests in a JUnit file, one
           per line (scripts/release-suite.sh re-runs each alone)

  verdict  one test's result, as one word: PASS (ctest ran it and its own
           line says PASS), else UNJUDGED, SKIP, FAIL or MISSING -- exit 0
           only for PASS (the quiet re-run certifies only a judged pass)

Each test's line is the one lib/run-one.sh (or axltest) printed into its own output (with
any notice it printed about the test, such as a pool miss, first), so
it carries what ctest's status cannot: TIMEOUT apart from FAIL, a SKIP's
reason, a retry. ctest's status is the cross-check: when the two disagree,
or the line is missing, the test is a FAIL that says so -- a disagreement is
never resolved in the test's favour. A test ctest did not run because a
fixture it needs failed is NOT RUN, counted as failed, under a line that
names the failed fixture and quotes its output.

  verify   verify.sh's table -- `JOB RC TIME DETAIL`, one row per job run --
           the cross-arch line, and the verdict (ALL GREEN, its partial-run
           form, SOMETHING FAILED, or NOT GREEN: UNJUDGED). A job is a set of
           tests in one of the three runs (x64 tree, aa64 tree, qloop alone):
             x64, aa64  unit.one-boot (a full run, booted: every binary in
                        one guest, its ratchet and budget; the detail is its
                        Results line), or the unit.* tests of that tree --
                        a full run with the units POOLED (the detail is the
                        ratchet's line and its budget's, judged or not), or
                        --apps (the named binaries, the ratchet and its
                        fixtures, the inventory)
             lint/docs  gate.lint / gate.docs
             gates      the gate.check-* not labelled artifact, both trees
             imggates   the gate.check-* labelled artifact, both trees
             qloop      gate.qloop, whose SKIP is UNJUDGED -- only with a
                        verdict (scripts/qloop-verdict.sh's) to say why
             tests      the integration and pytest tests --affected
                        selected, each tree's, judged as the runner judges
                        them (judge()); a name verify asked for that ctest
                        never ran (--expect-x64/--expect-aa64) is NOT RUN
           A job ctest withheld tests from because a setup fixture failed
           (integration.prep, integration.pool) reads `NOT RUN: prep failed
           -- <cause> (N tests not run)` -- the cause is the fixture's first
           `*** ` line, else its last line -- and the cross-arch line says it
           could not compare, not MISMATCH.
           TIME is the job's summed test time -- for per-binary unit
           tests, which run concurrently, a sum of their times (their lease
           waits included), not the job's wall time. Cross-arch compares the
           two one-boot runs' passed + skipped assertions, or, per binary
           (pooled, or --apps), the ratchet's `unit-counts:` line, so that
           divergence names its binary.

Exit: 0 nothing failed; 1 something failed or did not run; 2 the report
could not be made (an unreadable file, or no integration test in it -- an
empty answer is not "0 failed"); 3 nothing failed, but something could not
judge (runner: an UNJUDGED test; verify: the quiet slot, qloop, or an
UNJUDGED test of the tests job).
"""

from __future__ import annotations

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

RESULT_WORDS = "PASS|FAIL|TIMEOUT|SKIP|UNJUDGED|CACHED"
# What each ctest status allows the test's own line to say. UNJUDGED is a 77
# to ctest, so it agrees only with ctest's skip.
AGREES: dict[str, set[str]] = {
    "run": {"PASS", "CACHED"},
    "fail": {"FAIL", "TIMEOUT"},
    "skip": {"SKIP", "UNJUDGED"},
}
SKIP_MESSAGE = re.compile(r"^SKIP_RETURN_CODE=\d+$")


@dataclass
class Case:
    """One ctest test, as its JUnit testcase records it."""

    name: str
    status: str          # run | fail | notrun
    time: float
    labels: list[str]
    message: str         # <failure>/<skipped> message, or ""
    out: str             # <system-out>


def read_input(path: str) -> str:
    """An input file's text (--expect*, --qloop-verdict), or SystemExit(2)
    naming why not -- the report could not be made (§6 S7: an unreadable one
    was an uncaught OSError, exit 1 and a traceback), said as load says it."""
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        print(f"ctest-report: cannot read {path}: {exc.strerror}", file=sys.stderr)
        raise SystemExit(2) from exc
    except UnicodeDecodeError as exc:
        print(f"ctest-report: cannot read {path}: not UTF-8 text", file=sys.stderr)
        raise SystemExit(2) from exc


def load(path: Path) -> list[Case]:
    """The JUnit file's testcases, or SystemExit(2) naming why not."""
    try:
        root = ET.parse(path).getroot()
    except OSError as exc:
        # Its reason once: str(exc) repeats the path (the review's M4).
        print(f"ctest-report: cannot read {path}: {exc.strerror}", file=sys.stderr)
        raise SystemExit(2) from exc
    except ET.ParseError as exc:
        print(f"ctest-report: cannot read {path}: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    cases: list[Case] = []
    for tc in root.iter("testcase"):
        labels: list[str] = []
        for prop in tc.iter("property"):
            if prop.get("name") == "cmake_labels":
                labels = [x for x in (prop.get("value") or "").split(";") if x]
        msg = ""
        for tag in ("failure", "skipped"):
            el = tc.find(tag)
            if el is not None:
                msg = el.get("message") or ""
        out_el = tc.find("system-out")
        try:
            secs = float(tc.get("time") or 0)
        except ValueError:
            secs = 0.0
        cases.append(Case(tc.get("name") or "", tc.get("status") or "", secs,
                          labels, msg, (out_el.text or "") if out_el is not None else ""))
    return cases


def shown_name(test: str) -> str:
    """How a test names itself in its result line: integration.test-foo ->
    test-foo.sh; any other test (pytest.<file>::<node>) -> its CTest name."""
    if test.startswith("integration."):
        return test.removeprefix("integration.") + ".sh"
    return test


def is_test(case: Case) -> bool:
    """A test, not a fixture: labelled integration (a bash test, a bundle) or
    pytest (a pytest test run per node, the framework's own)."""
    return "integration" in case.labels or "pytest" in case.labels


_RESULT_RES: dict[str, re.Pattern[str]] = {}


def result_match(line: str, shown: str) -> re.Match[str] | None:
    """@line as @shown's OWN result line: its exact name, then a space and a
    verdict word -- a longer name (a node of the bundle @shown, a test whose
    name it begins) never matches. group(1) is the word."""
    pat = _RESULT_RES.get(shown)
    if pat is None:
        pat = _RESULT_RES[shown] = re.compile(rf"^  {re.escape(shown)} ({RESULT_WORDS})\b.*$")
    return pat.match(line)


def judge(c: Case) -> tuple[str, list[str]]:
    """One test's verdict as the runner reads it -- `pass`, `skip`, `fail` or
    `unjudged` -- and the lines that say it (its own result line and, for a
    failure, the excerpt under it; else the line the runner writes in its
    place)."""
    sh = shown_name(c.name)
    status = c.status
    if status == "notrun" and SKIP_MESSAGE.match(c.message):
        status = "skip"
    if status == "notrun":
        deps = re.search(r"Failed test dependencies: (.+)", c.out)
        why = c.message + (f": {deps.group(1).strip()}" if deps else "")
        return "fail", [f"  {sh} NOT RUN ({why or 'ctest did not run it'})"]
    # run-one's notices about this test ("  <name>.sh: pool miss (...)"),
    # which the runner used to print live, come first.
    notes = [n for n in c.out.splitlines() if n.startswith(f"  {sh}: ")]
    # THIS test's result line: another test's (a nested run's) is not it.
    lines = c.out.splitlines()
    at = next((i for i, x in enumerate(lines) if result_match(x, sh)), None)
    line = result_match(lines[at], sh) if at is not None else None
    word = {"run": "passed", "fail": "failed", "skip": "skipped"}.get(status, status)
    if status == "fail" and c.message and c.message != "Failed":
        word += f" ({c.message})"   # ctest's own reason: Timeout, ...
    if line is None:
        return "fail", [*notes, f"  {sh} FAIL (ctest: {word}; the test printed no result line)"]
    if line.group(1) not in AGREES.get(status, set()):
        return "fail", [*notes, f"  {sh} FAIL (ctest: {word}; the test's own line: {line.group(0).strip()})"]
    if status == "fail":
        # run-one's excerpt of the failing test's output follows its line.
        assert at is not None
        excerpt: list[str] = []
        for x in lines[at + 1:]:
            if not x.startswith("    "):
                break
            excerpt.append(x)
        return "fail", [*notes, line.group(0), *excerpt]
    if line.group(1) == "UNJUDGED":
        return "unjudged", [*notes, line.group(0)]
    return ("skip" if status == "skip" else "pass"), [*notes, line.group(0)]


def runner(args: argparse.Namespace) -> int:
    """The integration runner's per-test lines and headline."""
    cases = load(Path(args.junit))
    tests = {c.name: c for c in cases if is_test(c)}
    fixtures = {c.name: c for c in cases if not is_test(c)}
    expected: list[str] = []
    if args.expect:
        expected = [x for x in read_input(args.expect).split() if x]
    if not tests and not expected:
        print(f"ctest-report: no integration test in {args.junit} (none labelled integration "
              f"or pytest)", file=sys.stderr)
        return 2

    # The run's pool, as the registration's check said it (run-integration.sh
    # keeps no pool decision of its own): a reason as said, a passing check's
    # status line named as the pool's. A failed check is printed below.
    # Then the class keys (lib/pool-keys.sh): above all a "no class keys"
    # reason -- every pooled test of the run is then uncached.
    for fname in ("integration.pool", "integration.pool-keys", "integration.pool-unserved"):
        pool = fixtures.get(fname)
        if pool is not None and pool.status != "fail":
            for line in (x.strip() for x in pool.out.splitlines()):
                if line:
                    print(f"integration: {line if line.startswith('pool:') else 'pool: ' + line}")
    failed_fixtures = [f for f in fixtures.values() if f.status == "fail"]
    for f in sorted(failed_fixtures, key=lambda c: c.name):
        # No claim about what followed: a SETUP fixture's dependents did not
        # run (each says so below), a CLEANUP fixture failed after them.
        print(f"integration: {f.name} FAILED:")
        for line in f.out.rstrip("\n").splitlines()[-12:]:
            print(f"    | {line}")

    passed = failed = 0
    skipped: list[str] = []
    unjudged: list[str] = []
    for name in sorted(set(tests) | set(expected)):
        sh = shown_name(name)
        c = tests.get(name)
        if c is None:
            print(f"  {sh} NOT RUN (ctest never ran it -- not registered?)")
            failed += 1
            continue
        kind, said = judge(c)
        for x in said:
            print(x)
        if kind == "fail":
            failed += 1
        elif kind == "unjudged":
            unjudged.append(sh)
        else:
            passed += 1
            if kind == "skip":
                skipped.append(sh)

    print("")
    tail = f", {len(skipped)} SKIPPED" if skipped else ""
    tail += f", {len(unjudged)} UNJUDGED" if unjudged else ""
    print(f"integration: {passed} passed, {failed} failed{tail} ({args.arch})")
    for sh in skipped:
        print(f"    skipped: {sh}")
    for sh in unjudged:
        print(f"    unjudged: {sh}")
    if failed:
        return 1
    if unjudged:
        who, its, them, says = ((unjudged[0], "its", "it", "line says") if len(unjudged) == 1
                                else (", ".join(unjudged), "their", "them", "lines say"))
        print(f"integration: NOT GREEN: UNJUDGED -- {who} ran but reached no verdict "
              f"({its} UNJUDGED {says} why: CPU starvation, or a package mirror that "
              f"did not answer). Not a pass; re-run {them} once that has cleared.")
        return 3
    return 0


def unjudged_tests(path: Path) -> list[str]:
    """The CTest names of the JUnit file's UNJUDGED tests (judge)."""
    return [c.name for c in load(path) if is_test(c) and judge(c)[0] == "unjudged"]


def unjudged_names(args: argparse.Namespace) -> int:
    """The UNJUDGED tests' names (shown_name), one per line: their own result
    line says UNJUDGED and ctest agrees it skipped. Exit 2 when the file
    cannot be read -- an unread report is not "none unjudged"."""
    for c in load(Path(args.junit)):
        if not is_test(c):
            continue
        if not (c.status == "notrun" and SKIP_MESSAGE.match(c.message)):
            continue
        sh = shown_name(c.name)
        if any((m := result_match(x, sh)) and m.group(1) == "UNJUDGED"
               for x in c.out.splitlines()):
            print(sh)
    return 0


ALL_JOBS = ["x64", "aa64", "lint", "gates", "imggates", "qloop", "docs", "tests"]
UNIT_FIXTURES = {"unit.counts-reset", "unit.ratchet", "unit.inventory"}


def one_verdict(args: argparse.Namespace) -> int:
    """One test's verdict word; exit 0 only for a judged PASS."""
    want = args.test
    word = "MISSING"
    for c in load(Path(args.junit)):
        if not is_test(c) or shown_name(c.name) != want:
            continue
        line = next((m for x in c.out.splitlines() if (m := result_match(x, want))), None)
        status = c.status
        if status == "notrun" and SKIP_MESSAGE.match(c.message):
            status = "skip"
        if line is None or line.group(1) not in AGREES.get(status, set()):
            word = "FAIL"
        else:
            word = "FAIL" if line.group(1) == "TIMEOUT" else line.group(1)
        break
    print(word)
    return 0 if word == "PASS" else 1


def apps_of(args: argparse.Namespace, tree: str) -> list[str]:
    """The unit binaries @tree was asked to run: its own list
    (--apps-<tree>, verify --affected when the arches' differ: §6 V3), else
    --apps."""
    own: str | None = getattr(args, f"apps_{tree}", None)
    return [a for a in (own if own is not None else args.apps).split(",") if a]


def counts_of(case: Case | None) -> dict[str, int]:
    """The ratchet's `unit-counts: App=N ...` line, as a map."""
    if case is None:
        return {}
    for line in case.out.splitlines():
        if line.startswith("unit-counts:"):
            pairs = (x.split("=", 1) for x in line.split()[1:] if "=" in x)
            return {k: int(v) for k, v in pairs if v.isdigit()}
    return {}


ONE_BOOT = "unit.one-boot"
MP_PREFIX = "unit-mp."
MP_FIXTURES = {"unit-mp.counts-reset", "unit-mp.balance"}


def mp_verdict(run: dict[str, Case]) -> tuple[list[str], float, str]:
    """The unit-mp pass of a tree (the MP-sensitive binaries again on four
    vCPUs, beside its unit tests): the tests that did not pass, their time,
    and the note a green row carries ("" when the tree ran none)."""
    cases = [c for n, c in run.items() if n.startswith(MP_PREFIX)]
    if not cases:
        return [], 0.0, ""
    bad = failed_names(cases, MP_PREFIX)
    t = sum(c.time for c in cases)
    if bad:
        return bad, t, ""
    n = len([c for c in cases if c.name not in MP_FIXTURES])
    bal = run.get("unit-mp.balance")
    lines = bal.out.splitlines() if bal is not None else []
    if bal is not None and bal.status == "run":
        why = next((x.removeprefix("unit-mp balance: ") for x in lines
                    if x.startswith("unit-mp balance:")), "balanced")
    else:
        why = "count balance not judged" + next(
            (f" ({x})" for x in lines if x.startswith(("SKIP:", "PARTIAL:"))), "")
    return [], t, f"unit-mp: {n} binar{'y' if n == 1 else 'ies'} passed on 4 vCPUs ({why})"


def results_line(case: Case) -> str:
    """The last `Results:` line of a one-boot run, prefix stripped ("" if none)."""
    lines = [x for x in case.out.splitlines() if x.startswith("Results:")]
    return lines[-1].removeprefix("Results:").strip() if lines else ""


def one_boot_total(case: Case | None) -> str:
    """Passed + skipped assertions on a one-boot Results line -- the figure
    the cross-arch check compares ("" when there is no such line)."""
    if case is None:
        return ""
    m = re.search(r"(\d+) passed", results_line(case))
    if not m:
        return ""
    skip = re.search(r"SKIPPED \((\d+) assertions\)", results_line(case))
    return str(int(m.group(1)) + (int(skip.group(1)) if skip else 0))


def failed_names(cases: list[Case], strip: str = "") -> list[str]:
    """The tests that did not pass (a SKIP of the ratchet's 77 is not one)."""
    out: list[str] = []
    for c in cases:
        if c.status == "fail" or (c.status == "notrun" and not SKIP_MESSAGE.match(c.message)):
            out.append(c.name.removeprefix(strip))
    return out


FIXTURE_DEPS = re.compile(r"^Failed test dependencies: (.+)$", re.M)


def blocked_by(case: Case) -> list[str]:
    """The failed fixtures ctest did not run this test for ([] if it ran, or
    was not run for any other reason)."""
    if case.status != "notrun":
        return []
    m = FIXTURE_DEPS.search(case.out)
    return m.group(1).split() if m else []


def fixture_cause(case: Case | None) -> str:
    """Why a setup fixture failed, in one line: its first `*** ` line (the
    prep states every failure that way), else its last non-blank line, else
    ctest's own word."""
    if case is None:
        return "its result is not in the report"
    lines = [x.strip() for x in case.out.splitlines() if x.strip()]
    star = next((x for x in lines if x.startswith("***")), None)
    if star is not None:
        return star.lstrip("*").strip()
    return lines[-1] if lines else (case.message or case.status)


def fixture_label(name: str) -> str:
    """integration.prep reads "prep"; any other fixture keeps its name."""
    return "prep" if name == "integration.prep" else name


def not_run(job_cases: list[tuple[str, Case]], runs: dict[str, dict[str, Case]],
            multi_tree: bool) -> tuple[str, set[str]]:
    """A job's `NOT RUN: <fixture> failed -- <cause> (N tests not run)` detail,
    or "" when ctest withheld none of its tests; and the names it covers.
    A failed setup fixture is the cause of every test it withheld -- naming
    them all instead hides the one line that says why. In a job over both
    trees, a cause only aa64 had is marked `aa64:`."""
    causes: dict[str, set[str]] = {}
    names: set[str] = set()
    for tree, c in job_cases:
        fx = blocked_by(c)
        if not fx:
            continue
        names.add(f"{tree}:{c.name}")
        for f in fx:
            key = f"{fixture_label(f)} failed -- {fixture_cause(runs[tree].get(f))}"
            causes.setdefault(key, set()).add(tree)
    if not names:
        return "", names
    parts = [("aa64:" if multi_tree and trees == {"aa64"} else "") + key
             for key, trees in causes.items()]
    n = len(names)
    return f"NOT RUN: {'; '.join(parts)} ({n} test{'' if n == 1 else 's'} not run)", names


def job_cases(job: str, runs: dict[str, dict[str, Case]]) -> list[tuple[str, Case]]:
    """The tests a verify job is made of, each with the run (tree) it ran in.
    gates and imggates span both trees: a gate that reads an arch's compiler
    or images is registered in each."""
    if job in ("x64", "aa64"):
        return [(job, c) for n, c in runs[job].items() if n.startswith(("unit.", MP_PREFIX))]
    if job in ("lint", "docs"):
        return [("x64", c) for n, c in runs["x64"].items() if n == f"gate.{job}"]
    if job in ("gates", "imggates"):
        return [(t, c) for t in ("x64", "aa64") for n, c in runs[t].items()
                if n.startswith("gate.check-") and ("artifact" in c.labels) == (job == "imggates")]
    if job == "tests":
        return [(t, c) for t in ("x64", "aa64") for c in runs[t].values() if is_test(c)]
    return [("qloop", c) for n, c in runs["qloop"].items() if n == "gate.qloop"]


def tree_tag(tree: str, name: str) -> str:
    """A test's name as a row shows it: gate. dropped, an aa64 one marked."""
    return (f"{tree}:" if tree == "aa64" else "") + name.removeprefix("gate.")


def verify(args: argparse.Namespace) -> int:
    """verify.sh's table, cross-arch line and verdict."""
    jobs = [j for j in args.jobs.split(",") if j]
    unknown = [j for j in jobs if j not in ALL_JOBS]
    if unknown:
        # A job this does not know would get no row and a green "partial run".
        print(f"ctest-report: unknown job(s) {', '.join(unknown)} (known: {' '.join(ALL_JOBS)})",
              file=sys.stderr)
        return 2
    expect: dict[str, list[str]] = {}
    for tree in ("x64", "aa64"):
        path = getattr(args, f"expect_{tree}")
        if path:
            expect[tree] = [x for x in read_input(path).split() if x]
    runs: dict[str, dict[str, Case]] = {}
    for tree in ("x64", "aa64", "qloop"):
        path = getattr(args, tree)
        runs[tree] = {c.name: c for c in load(Path(path))} if path else {}

    # A test the run left UNJUDGED and verify ran again alone: that verdict
    # stands in its place. Only such a test -- nothing judged is replaced --
    # and only a verdict: a lone skip judged nothing. A fixture that withheld
    # it there comes too, so a NOT RUN names that run's cause.
    alone: list[str] = []
    tried: set[str] = set()
    for tree in ("x64", "aa64"):
        path = getattr(args, f"quiet_{tree}")
        again = {c.name: c for c in load(Path(path))} if path else {}
        for c in again.values():
            was = runs[tree].get(c.name)
            if was is None or not is_test(c) or judge(was)[0] != "unjudged":
                continue
            tried.add(tree_tag(tree, shown_name(c.name)))
            if judge(c)[0] == "skip":
                continue
            runs[tree][c.name] = c
            runs[tree].update((f, again[f]) for f in blocked_by(c) if f in again)
            if judge(c)[0] == "pass":
                alone.append(tree_tag(tree, shown_name(c.name)))

    rows: list[tuple[str, str, float, str]] = []
    unjudged: list[str] = []   # each UNJUDGED job's why, in job order
    unjudged_budget = ""   # x64's pooled budget, when its ratchet did not judge it
    unit_blocked: dict[str, str] = {}   # arch -> the fixture that withheld its units
    for job in jobs:
        # The job's tests are first asked whether ctest withheld any for a
        # failed setup fixture (the prep, the pool check): then that fixture
        # is the row, whatever the job -- with any test of it that DID run and
        # fail named after it, never hidden behind the cause.
        tests = job_cases(job, runs)
        detail, withheld = not_run(tests, runs, job in ("gates", "imggates", "tests"))
        if detail:
            if job == "tests":
                others = [tree_tag(t, shown_name(c.name)) for t, c in tests
                          if f"{t}:{c.name}" not in withheld and judge(c)[0] == "fail"]
            else:
                others = [tree_tag(t, c.name) if job in ("gates", "imggates") else c.name for t, c in tests
                          if f"{t}:{c.name}" not in withheld and failed_names([c])]
            rows.append((job, "1", sum(c.time for _, c in tests),
                         detail + (f"; also FAILED: {' '.join(others)}" if others else "")))
            if job in ("x64", "aa64"):
                unit_blocked[job] = ", ".join(sorted({fixture_label(f) for _, c in tests
                                                      for f in blocked_by(c)}))
            continue
        if job in ("x64", "aa64") and ONE_BOOT in runs[job]:
            c = runs[job][ONE_BOOT]
            line = results_line(c)
            if c.status == "fail" or (c.status == "notrun" and not SKIP_MESSAGE.match(c.message)):
                rows.append((job, "1", c.time, "FAILED: " + (line or c.message or ONE_BOOT)))
            elif not line:
                # ctest keeps the HEAD of a test's output; a cut-short tail
                # loses the line that says what ran. Not seen is not green.
                rows.append((job, "1", c.time,
                             f"FAILED: {ONE_BOOT} printed no Results line"
                             " (its output cut short by --test-output-size?)"))
            else:
                rows.append((job, "0", c.time, line))
        elif job in ("x64", "aa64"):
            run = runs[job]
            cases = [c for n, c in run.items() if n.startswith("unit.")]
            binaries = [c for c in cases if c.name not in UNIT_FIXTURES]
            bad = failed_names(cases)
            ratchet = run.get("unit.ratchet")
            if not cases:
                rows.append((job, "1", 0.0, "FAILED: no unit test ran"))
            elif bad:
                # A failed ratchet says WHY -- a count regression and a budget
                # breach are different failures behind the same test name.
                why = ""
                if ratchet is not None and "unit.ratchet" in bad:
                    why = next((x for x in ratchet.out.splitlines() if x.startswith("FAIL: ")), "")
                rows.append((job, "1", sum(c.time for c in cases),
                             "FAILED: " + " ".join(bad) + (f" -- {why}" if why else "")))
            elif ratchet is not None and ratchet.status == "run":
                # The budget's verdict too, judged or NOT: a run that no
                # longer proves its budget (a binary booted after a pool
                # miss, an unmeasured one, the aa64 tree) says so in its row.
                lines = ratchet.out.splitlines()
                line = next((x for x in lines if x.startswith("unit ratchet:")), "")
                budget = next((x for x in lines if x.startswith("unit budget:")), "")
                detail = "; ".join(x for x in (line or "the ratchet passed", budget) if x)
                rows.append((job, "0", sum(c.time for c in cases), detail))
                # x64's budget left unjudged is named in the verdict -- not
                # under --apps, whose own note already says the budget did not
                # judge it. No budget line at all is unjudged too.
                if job == "x64" and not args.apps:
                    if not budget:
                        unjudged_budget = "the ratchet printed no budget line"
                    elif budget.startswith("unit budget: not judged"):
                        unjudged_budget = budget.removeprefix("unit budget: ")
            elif not args.apps:
                # A FULL per-binary (pooled) run whose ratchet judged no whole
                # run: the suite's count was never checked. Not a pass.
                why = next((x for x in (ratchet.out.splitlines() if ratchet else [])
                            if x.startswith("PARTIAL:")), "")
                rows.append((job, "1", sum(c.time for c in cases),
                             "FAILED: the ratchet did not judge a whole run" + (f" -- {why}" if why else "")))
            else:
                # verify.sh refuses an --apps name the tree does not register;
                # this is the report's own check of the same thing: a name
                # with no test ran nothing, and "0 passed" is not a pass.
                named = apps_of(args, job)
                ran = {c.name.removeprefix("unit.") for c in binaries}
                missing = [a for a in named if a not in ran]
                if missing:
                    rows.append((job, "1", sum(c.time for c in cases),
                                 f"FAILED: {len(named) - len(missing)} of {len(named)} --apps unit binaries ran"
                                 f" (not registered in the tree: {' '.join(missing)})"))
                else:
                    # What the ratchet DID judge: each binary against its own
                    # floor (.last-pass-counts) -- held, new, or no floors
                    # file -- in its own words. Never claimed when absent.
                    notes = [x.removeprefix("unit ratchet: ")
                             for x in (ratchet.out.splitlines() if ratchet else [])
                             if x.startswith("unit ratchet: ")]
                    judged = "; ".join(notes) if notes else "no per-binary floor judged them"
                    rows.append((job, "0", sum(c.time for c in cases),
                                 f"{len(binaries)} of {len(named)} --apps unit binaries passed"
                                 f" ({judged}; the total ratchet and the wall-clock budget"
                                 " do not judge a subset)"))
        elif job in ("lint", "docs"):
            c = next((x for _, x in tests), None)
            if c is None or c.status != "run":
                why = "did not run" if c is None else (c.message or c.status)
                rows.append((job, "1", c.time if c else 0.0, f"FAILED: gate.{job} ({why})"))
            elif job == "lint":
                line = next((x for x in c.out.splitlines() if x.startswith("lint: clean")), "lint: clean")
                rows.append((job, "0", c.time, line))
            else:
                rows.append((job, "0", c.time, "0 warnings/errors"))
        elif job in ("gates", "imggates"):
            want_art = job == "imggates"
            # Both trees (job_cases), and an aa64 failure is named as one.
            cases = [c for _, c in tests]
            bad = [tree_tag(t, c.name) for t, c in tests if failed_names([c])]
            t = sum(c.time for c in cases)
            if not cases:
                rows.append((job, "1", 0.0, "FAILED: no gate ran"))
            elif bad:
                rows.append((job, "1", t, "FAILED: " + " ".join(bad)))
            else:
                what = "image gate(s)" if want_art else "gate(s)"
                # A gate that passes can still warn (check-test-est's est
                # drift); its output is shown nowhere else, so name it here.
                warned = sorted(c.name for c in cases
                                if re.search(r"^[\w.-]+: WARN -- ", c.out, re.M))
                warn = f"; WARN from {', '.join(warned)} (its log has why)" if warned else ""
                rows.append((job, "0", t, f"{len(cases)} {what} clean{warn}"))
        if job in ("x64", "aa64") and rows and rows[-1][0] == job:
            # The unit-mp pass rides on its tree's unit row: a failure there
            # fails the row by name; a pass is a note after the unit detail.
            mp_bad, mp_t, mp_note = mp_verdict(runs[job])
            # Through a declared name: unpacked straight from rows[-1], rc and
            # t (both rebound elsewhere in this loop) read to pyright strict
            # as partly Unknown.
            last: tuple[str, str, float, str] = rows[-1]
            _, rc, t, detail = last
            if mp_bad:
                detail = ("FAILED: unit-mp: " + " ".join(mp_bad)
                          + (f"; also {detail}" if rc != "0" else ""))
                rows[-1] = (job, "1", t + mp_t, detail)
            elif mp_note:
                rows[-1] = (job, rc, t + mp_t, f"{detail}; {mp_note}")
        if job == "tests":
            # The integration and pytest tests --affected selected, judged
            # as the runner judges them; an aa64 one named as such.
            kinds = [(tree_tag(t, shown_name(c.name)), judge(c)[0])
                     for t, c in sorted(tests, key=lambda x: (x[0] != "x64", x[1].name))]
            # What verify asked for and ctest never ran (a name it ignored):
            # never one fewer green.
            ran = {(t, c.name) for t, c in tests}
            gone = [f"{tree_tag(t, shown_name(n))} (ctest never ran it)"
                    for t in ("x64", "aa64") for n in expect.get(t, []) if (t, n) not in ran]
            bad = [n for n, k in kinds if k == "fail"] + gone
            unj = [n for n, k in kinds if k == "unjudged"]
            npass = sum(k == "pass" for _, k in kinds)
            nskip = sum(k == "skip" for _, k in kinds)
            # As the runner counts: a skip is passed, and named apart.
            counts = f"{npass + nskip} passed" + (f", {nskip} skipped" if nskip else "")
            note = f"; judged alone after the run left them UNJUDGED: {' '.join(alone)}" if alone else ""
            t = sum(c.time for _, c in tests)
            if not kinds and not gone:
                rows.append((job, "1", 0.0, "FAILED: no integration or pytest test ran"))
            elif bad:
                rows.append((job, "1", t, "FAILED: " + " ".join(bad)))
            elif unj:
                rows.append((job, "UNJ", t, f"{counts}, {len(unj)} UNJUDGED: {' '.join(unj)}{note}"))
                who, its, them, says = ((unj[0], "its", "it", "line says") if len(unj) == 1
                                        else (", ".join(unj), "their", "them", "lines say"))
                even = ", even run again alone" if set(unj) <= tried else ""
                unjudged.append(f"tests: {who} ran but reached no verdict{even} ({its} UNJUDGED "
                                f"{says} why). Re-run {them} once that has cleared")
            else:
                rows.append((job, "0", t, counts + note))
        if job == "qloop":
            c = runs["qloop"].get("gate.qloop")
            verdict = ""
            if args.qloop_verdict and Path(args.qloop_verdict).is_file():
                verdict = read_input(args.qloop_verdict).strip().removeprefix("qloop-verdict: ")
            if c is None:
                rows.append((job, "1", 0.0, "FAILED: gate.qloop did not run"))
            elif c.status == "notrun" and c.message == "SKIP_RETURN_CODE=3":
                if verdict:
                    rows.append((job, "UNJ", c.time, verdict))
                    unjudged.append(f"qloop: {verdict}. Re-run --only=qloop on a quiet box")
                else:
                    rows.append((job, "1", c.time, "FAILED: gate.qloop was skipped and left no verdict"))
            elif c.status == "run":
                rows.append((job, "0", c.time, verdict or "judged"))
            else:
                rows.append((job, "1", c.time, verdict or f"FAILED: gate.qloop ({c.message or c.status})"))

    # As wide as the longest job name, so every row's RC lines up.
    w = max(len(j) for j in ALL_JOBS)
    print(f"{'JOB':<{w}} {'RC':<4} {'TIME':>6} DETAIL")
    for job, rc, t, detail in rows:
        print(f"{job:<{w}} {rc:<4} {round(t):>5}s {detail}")
    failed = any(rc not in ("0", "UNJ") for _, rc, _, _ in rows)

    # Each arch's own unit binaries, when verify --affected handed lists that
    # differ (§6 V3): every per-arch line below names each.
    xa, aa = apps_of(args, "x64"), apps_of(args, "aa64")
    per_arch = xa != aa
    common = [a for a in xa if a in aa]
    if "x64" in jobs and "aa64" in jobs and unit_blocked:
        # No count to compare is not a MISMATCH of two unknowns.
        by: dict[str, list[str]] = {}
        for arch, label in unit_blocked.items():
            by.setdefault(label, []).append(arch)
        why = "; ".join(f"{label} failed on {' and '.join(arches)}" for label, arches in by.items())
        print(f"cross-arch: not compared -- {why}, so no unit test ran")
        failed = True
    elif "x64" in jobs and "aa64" in jobs and (ONE_BOOT in runs["x64"] or ONE_BOOT in runs["aa64"]):
        xt = one_boot_total(runs["x64"].get(ONE_BOOT))
        at = one_boot_total(runs["aa64"].get(ONE_BOOT))
        if xt and xt == at:
            print(f"cross-arch: both {xt}  OK")
        else:
            print(f"cross-arch: MISMATCH x64={xt or '?'} aa64={at or '?'}")
            failed = True
    elif "x64" in jobs and "aa64" in jobs and per_arch and not common:
        print("cross-arch: not compared (the arches ran no unit binary in common)")
    elif "x64" in jobs and "aa64" in jobs:
        xc = counts_of(runs["x64"].get("unit.ratchet"))
        ac = counts_of(runs["aa64"].get("unit.ratchet"))
        if per_arch:
            # Each arch ran its own binaries (§6 V3): compared over the ones
            # both ran.
            xc = {k: v for k, v in xc.items() if k in common}
            ac = {k: v for k, v in ac.items() if k in common}
        xs, as_ = sum(xc.values()), sum(ac.values())
        if xc and xc == ac:
            if per_arch:
                sub = f" (--apps subset only: {','.join(common)}, which both arches ran -- NOT the full suite)"
            else:
                sub = f" (--apps subset only: {args.apps} -- NOT the full suite)" if args.apps else ""
            print(f"cross-arch: both {xs}  OK{sub}")
        else:
            diff = [f"{k}: x64 {xc.get(k, '-')}, aa64 {ac.get(k, '-')}"
                    for k in sorted(set(xc) | set(ac)) if xc.get(k) != ac.get(k)]
            print(f"cross-arch: MISMATCH x64={xs or '?'} aa64={as_ or '?'}"
                  + (f" ({'; '.join(diff)})" if diff else ""))
            failed = True
    else:
        print("cross-arch: not compared (both arches were not run)")

    # A full run is every job but tests, which only --affected runs.
    full = [j for j in ALL_JOBS if j != "tests"]
    missing = [j for j in full if j not in jobs]
    notrun = [" ".join(missing)] if missing else []
    if args.apps:
        other = (f"x64's {','.join(apps_of(args, 'x64'))} and aa64's "
                 f"{','.join(apps_of(args, 'aa64'))}" if per_arch else args.apps)
        notrun.append(f"the unit binaries other than {other};"
                      " the total ratchet and the wall-clock budget (no baseline written)")
        # The floors' verdict is the ROWS' (quoted from the ratchet): held,
        # new, or no floors file. Claimed here it would be claimed for runs
        # where no floor judged anything.
        ran = (f"x64 ran ONLY {','.join(apps_of(args, 'x64'))} and aa64 ONLY "
               f"{','.join(apps_of(args, 'aa64'))}" if per_arch else f"x64/aa64 ran ONLY {args.apps}")
        print(f"apps: PARTIAL -- {ran}, not all {args.known_apps} unit binaries."
              " The total ratchet and the wall-clock budget were NOT applied, and no baseline"
              " was written; each row says what the per-binary floors (.last-pass-counts) judged.")
    if unjudged_budget:
        notrun.append(f"the x64 unit budget ({unjudged_budget})")
    green = "ALL GREEN" + (f" (partial run -- NOT RUN: {'; '.join(notrun)})" if notrun else "")
    # ctest's OWN status, cross-checked: a test or fixture the table never
    # shows (the temp base's cleanup) can fail with every row green -- the
    # runner fails on it too. A status never collected is not a pass.
    for item in args.ctest_rc:
        run, _, rc = item.partition("=")
        if rc == "?" or not rc.isdigit():
            print(f"ctest: the {run} run left no exit status -- it was not waited for")
            failed = True
        elif rc != "0" and not failed:
            print(f"ctest: the {run} run exited {rc} although every row above passed"
                  f" -- a test or fixture outside the table failed (see {run}-ctest.txt in the logs)")
            failed = True
    if failed:
        print(f"logs: {args.logs}")
        print("SOMETHING FAILED")
        return 1
    if unjudged:
        print(f"logs: {args.logs}")
        print(f"NOT GREEN: UNJUDGED -- {'; '.join(unjudged)}.")
        return 3
    print(green)
    return 0


UNIT_RUN_FIXTURES = ("unit.counts-reset", "unit.ratchet", "unit.inventory",
                     "unit-mp.counts-reset", "unit-mp.balance")


def units(args: argparse.Namespace) -> int:
    """`axltest test`'s unit lines: one per unit test the run named
    (sorted) -- PASS, SKIP, FAIL (ctest's reason) or NOT RUN (the fixture it
    waited for) and its time, the one-boot run's Results line after it -- then
    a failed unit fixture with its last lines, what the ratchet and the
    unit-mp balance said, and the count. Exit 1 when one did not pass."""
    run = {c.name: c for c in load(Path(args.junit))}
    expected = [x for x in read_input(args.expect).split() if x]
    passed = failed = 0
    skipped: list[str] = []
    for name in sorted(set(expected)):
        c = run.get(name)
        if c is None:
            print(f"  {name} NOT RUN (ctest never ran it -- not registered?)")
            failed += 1
            continue
        t = f"{round(c.time)}s"
        res = results_line(c) if name == ONE_BOOT else ""
        res = f" -- Results: {res}" if res else ""
        if c.status == "run":
            print(f"  {name} PASS {t}{res}")
            passed += 1
        elif c.status == "notrun" and SKIP_MESSAGE.match(c.message):
            print(f"  {name} SKIP {t}")
            passed += 1
            skipped.append(name)
        elif c.status == "notrun":
            deps = blocked_by(c)
            why = c.message + (f": {' '.join(deps)}" if deps else "")
            print(f"  {name} NOT RUN ({why or 'ctest did not run it'})")
            failed += 1
        else:
            why = f" ({c.message})" if c.message and c.message != "Failed" else ""
            print(f"  {name} FAIL {t}{why}{res}")
            failed += 1
    for name in UNIT_RUN_FIXTURES:
        f = run.get(name)
        if f is None or name in expected or f.status != "fail":
            continue
        print(f"unit: {name} FAILED:")
        for line in f.out.rstrip("\n").splitlines()[-12:]:
            print(f"    | {line}")
        failed += 1
    for name, heads in (("unit.ratchet", ("unit ratchet:", "unit budget:", "PARTIAL:")),
                        ("unit-mp.balance", ("unit-mp balance:",))):
        f = run.get(name)
        for line in f.out.splitlines() if f is not None else []:
            if line.startswith(heads):
                print(line)
    tail = f", {len(skipped)} SKIPPED" if skipped else ""
    print(f"unit: {passed} passed, {failed} failed{tail} ({args.arch})")
    return 1 if failed else 0


def main(argv: Sequence[str] | None = None) -> int:
    """Parse @argv (sys.argv[1:] when None) and render."""
    ap = argparse.ArgumentParser(description="render a ctest JUnit file the way the front ends print")
    sub = ap.add_subparsers(dest="mode", required=True)
    r = sub.add_parser("runner", help="the integration runner's lines and headline")
    r.add_argument("--junit", required=True, help="ctest's --output-junit file")
    r.add_argument("--arch", required=True, help="X64 or AARCH64, for the headline")
    r.add_argument("--expect", help="a file of test names the run was asked for")
    o = sub.add_parser("verdict", help="one test's verdict word")
    o.add_argument("--junit", required=True, help="ctest's --output-junit file")
    o.add_argument("--test", required=True, help="the test as it names itself: test-foo.sh, or pytest.<file>::<node>")
    n = sub.add_parser("units", help="axltest test's unit lines and count")
    n.add_argument("--junit", required=True, help="ctest's --output-junit file")
    n.add_argument("--arch", required=True, help="X64 or AARCH64, for the count line")
    n.add_argument("--expect", required=True, help="a file of the unit tests the run named")
    u = sub.add_parser("unjudged", help="the UNJUDGED tests' names, one per line")
    u.add_argument("--junit", required=True, help="ctest's --output-junit file")
    v = sub.add_parser("verify", help="verify.sh's table and verdict")
    v.add_argument("--jobs", required=True, help="the jobs run, comma-separated")
    v.add_argument("--x64", help="the x64 tree's JUnit file")
    v.add_argument("--aa64", help="the aa64 tree's JUnit file")
    v.add_argument("--qloop", help="the qloop run's JUnit file")
    v.add_argument("--quiet-x64", help="the JUnit file of the x64 tests run again alone (UNJUDGED before)")
    v.add_argument("--quiet-aa64", help="the same for the aa64 tree")
    v.add_argument("--qloop-verdict", help="this run's qloop-verdict.txt")
    v.add_argument("--expect-x64", help="a file of the tests job's names verify asked the x64 tree for")
    v.add_argument("--expect-aa64", help="the same for the aa64 tree")
    v.add_argument("--apps", default="", help="--apps, as given")
    v.add_argument("--apps-x64", default=None,
                   help="the x64 tree's own unit binaries when they differ from aa64's (--affected)")
    v.add_argument("--apps-aa64", default=None, help="the same for the aa64 tree")
    v.add_argument("--known-apps", default="?", help="how many unit binaries the suite has")
    v.add_argument("--logs", default="", help="the kept log directory")
    v.add_argument("--ctest-rc", action="append", default=[], metavar="RUN=RC",
                   help="a run's ctest exit status (? if never collected); repeatable")
    args = ap.parse_args(argv)
    if args.mode == "runner":
        return runner(args)
    if args.mode == "verify":
        return verify(args)
    if args.mode == "unjudged":
        return unjudged_names(args)
    if args.mode == "units":
        return units(args)
    if args.mode == "verdict":
        return one_verdict(args)
    return 2

