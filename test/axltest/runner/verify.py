"""axltest.runner.verify -- `axltest verify`: the pre-commit gate set, as a
front end over CTest. Standard library only.

    scripts/axltest verify [--only=JOBS] [--apps=BINARIES] [--affected[=REF]]
                           [--no-docs] [--print-ctest] [-h|--help]

THE PORT of scripts/verify.sh (docs/AXL-Test-Runner-Port-Design.md §7 P5),
byte for byte: verify.sh is now `exec scripts/axltest verify "$@"`, naming
itself through AXL_TEST_AS_VERIFY (its own logical directory), and in that
form every flag, refusal, line, file and exit status is the shell's --
test-verify-characterise-selftest.sh, test-verify-run-characterise-
selftest.sh, the golden matrix of test-gate-scoping-selftest.sh and
test-affected-frontends.sh hold them, and harness/test_runner_verify.py
holds it to verify.sh's answers over a corpus. verify.sh's header is still the command's
documentation (--help prints it). The §6 quirks (V1-V5) were kept as they
were by the port, then fixed, each in its own commit (P6; the design's §14,
and the corpus marks each row a fix changes).

The jobs (x64 aa64 lint gates imggates qloop docs tests) are CTest tests the
registration labels verify:<job>, run as ONE ctest call per tree -- x64 and
aa64 at once -- then the quiet slot (qloop) alone, and rendered as one table
by `ctest-report.py verify` (axltest.runner.report). The run is the test
core's: run.Sessions (the sessions, the take-down, the reap), test.Front (the
traps and the interrupt), run.tree_current / tree_base / run_mark /
run_prune and tree.use_pinned_cmake / tree_busy -- verify keeps only what
verify chooses and refuses, and the two trees at once.

Exit: 0 green (and --help, --print-ctest, an --affected that reaches
nothing); 1 a job failed, the arches disagreed, or the report could not be
read; 2 a refusal; 3 nothing failed but the quiet slot or an affected test
(even run again alone) could not judge (UNJUDGED); 130/129/143 interrupted by
SIGINT/SIGHUP/SIGTERM.

What the shell's own interpreter added is not reproduced: its `line N:`
diagnostics (a command it could not run is said as `verify.sh: CMD: why`), and
jq's own messages for a listing that is not JSON at all (refused as a listing
that cannot be read).

os.path for the checkout's logical path (dirname, as the shell's `cd
"$(dirname ...)"`); pathlib for the files.
"""
from __future__ import annotations

import contextlib
import errno
import glob
import json
import os
import re
import shutil
import signal
import subprocess
import time
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from axltest.runner import quote, shell
from axltest.runner import report as reporter
from axltest.runner import run as session
from axltest.runner import test as core
from axltest.runner import tree as treemod
from axltest.runner.select.gates import Collation
from axltest.runner.test import Exit, Interrupted, err, out

# The shim's marker: the directory verify.sh was run from, as its
# `cd "$(dirname "${BASH_SOURCE[0]}")" && pwd` named it (logical).
AS_VERIFY = "AXL_TEST_AS_VERIFY"
ALL_JOBS = ("x64", "aa64", "lint", "gates", "imggates", "qloop", "docs", "tests")
DEFAULT_JOBS = ("x64", "aa64", "lint", "gates", "imggates", "qloop")
TREES = ("x64", "aa64", "qloop")
# ctest keeps the HEAD of a test's output; the one-boot run's Results line is
# its LAST, ~775 KB in.
_OUTPUT_SIZE = "8388608"
_UNIT_PREFIX = re.compile(r"^unit(-mp)?[.]")
# sdk_stage_check, run as verify.sh sourced it: under its `set -uo pipefail`.
_STAGE_CHECK = 'set -uo pipefail; source "$1" && sdk_stage_check "$2"'
_WHY = re.compile(r"^[^ ]*bash -c echo '(.*)'$")


class _JqError(Exception):
    """A jq program would have stopped here; the message is jq's."""


def _q(argv: Sequence[str]) -> str:
    return "".join(" " + quote.bash_q(x) for x in argv)


def _nonempty(text: str) -> list[str]:
    """`grep -v '^$' <<< "$text"`: its non-empty lines."""
    return [x for x in text.split("\n") if x]


def _count(text: str) -> int:
    """`grep -c . <<< "$text"`: its non-empty lines."""
    return len(_nonempty(text))


def _words(s: str) -> list[str]:
    """An unquoted `$s` in a for list: split on blanks, each word with a
    glob character expanded against the working directory (bash's order;
    no match keeps the word)."""
    words: list[str] = []
    coll: Collation | None = None
    for w in s.split():
        if any(c in w for c in "*?["):
            hits = glob.glob(w)
            if hits:
                coll = coll or Collation()
                words += coll.sort_lines(hits)
                continue
        words.append(w)
    return words


def _bre_line(pattern: str) -> re.Pattern[str] | None:
    """`grep -x PATTERN` (a basic regular expression) as a Python one; None
    when grep would call it invalid."""
    out_: list[str] = []
    i, n = 0, len(pattern)
    while i < n:
        c = pattern[i]
        if c == "\\" and i + 1 < n:
            out_.append(re.escape(pattern[i + 1]))
            i += 2
        elif c == "[":
            j = pattern.find("]", i + 2 if pattern[i + 1:i + 2] in ("]", "^") else i + 1)
            if j < 0:
                return None
            out_.append(pattern[i:j + 1])
            i = j + 1
        elif c == "*" and out_:
            out_.append("*")
            i += 1
        elif c == ".":
            out_.append(".")
            i += 1
        else:
            out_.append(re.escape(c))
            i += 1
    try:
        return re.compile("".join(out_))
    except re.error:
        return None


# ---------------------------------------------------------------------------
# A listing, as verify's jq programs read it
# ---------------------------------------------------------------------------

def _docs(text: str) -> list[tuple[dict[str, object], int]]:
    """The JSON values of @text in order, each with the line jq would name
    in an error about it (the newlines read up to and including the
    character after it). Raises ValueError when @text is not JSON."""
    dec = json.JSONDecoder()
    docs: list[tuple[dict[str, object], int]] = []
    i = 0
    while True:
        while i < len(text) and text[i] in " \t\n\r":
            i += 1
        if i >= len(text):
            return docs
        v, end = dec.raw_decode(text, i)
        if not isinstance(v, dict):
            raise ValueError("not an object")
        docs.append((cast("dict[str, object]", v), text.count("\n", 0, end + 1)))
        i = end


def _tests(doc: Mapping[str, object]) -> list[dict[str, object]]:
    t = doc.get("tests")
    if not isinstance(t, list):
        raise ValueError("no tests")
    return [cast("dict[str, object]", x) for x in cast("list[object]", t) if isinstance(x, dict)]


def _name(t: Mapping[str, object]) -> str:
    n = t.get("name")
    return n if isinstance(n, str) else ""


def _prop(t: Mapping[str, object], key: str) -> list[str]:
    """`[.properties[]? | select(.name == KEY) | .value[]]`."""
    vals: list[str] = []
    props = t.get("properties")
    for p in cast("list[object]", props) if isinstance(props, list) else []:
        if isinstance(p, dict) and cast("dict[str, object]", p).get("name") == key:
            v = cast("dict[str, object]", p).get("value")
            vals += [str(x) for x in cast("list[object]", v)] if isinstance(v, list) else [str(v)]
    return vals


def _command(t: Mapping[str, object]) -> str:
    c = t.get("command")
    return " ".join(str(x) for x in cast("list[object]", c)) if isinstance(c, list) else ""


@dataclass
class _Opts:
    """The parsed command line, as the shell's variables held it."""
    want_docs: bool = True
    print_ctest: bool = False
    only: str = ""
    only_seen: bool = False
    apps: str = ""
    apps_seen: bool = False
    affected: bool = False
    base: str = "HEAD"


@dataclass
class _Trees:
    """What each run (x64, aa64, qloop) is: its tree, its jobs, its tests."""
    tdir: dict[str, str] = field(default_factory=lambda: dict[str, str]())
    tests: dict[str, list[str]] = field(default_factory=lambda: {"x64": [], "aa64": []})
    pool_resolved: dict[str, str] = field(default_factory=lambda: dict[str, str]())
    qbase: dict[str, str] = field(default_factory=lambda: dict[str, str]())


class _Verify(core.Front):
    """One `axltest verify` (or verify.sh) invocation."""

    def __init__(self, shim: bool, root: str, script: str) -> None:
        super().__init__()
        self.sh = "verify.sh" if shim else "axltest verify"
        self.root = root
        self.script = script
        self.o = _Opts()
        self.jobs: list[str] = []
        self.out_dir = ""
        self.started = False
        self.repo = ""
        self.known_apps: list[str] = []
        self.apps_spaced = ""
        # --affected's unit binaries per tree (§6 V3): each arch's own
        # selector's, spaced; a tree absent here takes apps_spaced (--apps).
        self.apps_of: dict[str, str] = {}
        self.scrub: list[str] = []
        self.pool = "auto"
        self.t = _Trees()
        self.slots = 2
        self.runs: list[str] = []
        self.listing: dict[str, str] = {}
        self.rc: dict[str, int] = {}
        self.wall: dict[str, int | str] = {}

    # -- leaving -----------------------------------------------------------

    def die(self, *lines: str, code: int = 2) -> None:
        err(*lines)
        raise Exit(code)

    def cleanup(self) -> None:
        """The EXIT trap: `cts_kill_all; _verify_cleanup` -- the log
        directory goes unless a run started (a failing run keeps its logs)."""
        self.sessions.kill_all()
        if self.out_dir and not self.started:
            shutil.rmtree(self.out_dir, ignore_errors=True)

    def finish(self) -> None:
        """cleanup() as the EXIT trap ran it: a foreground removal, so a
        trapped signal waits for it (and is taken when it is done)."""
        with self._deferred():
            self.cleanup()

    def interrupt_line(self, sig: str) -> str:
        return f"{self.sh}: interrupted (SIG{sig}) -- logs: {self.out_dir}"

    def _early_traps(self) -> None:
        """Until the run's traps go in, a signal is bash's default with its
        EXIT trap: the log directory (no run has started) removed on the
        way, then the death by the signal itself."""
        def die_by(signum: int, _frame: object) -> None:
            if self.out_dir and not self.started:
                shutil.rmtree(self.out_dir, ignore_errors=True)
            signal.signal(signum, signal.SIG_DFL)
            signal.pthread_sigmask(signal.SIG_UNBLOCK, {signum})
            os.kill(os.getpid(), signum)

        for sig in session.TRAPPED:
            if sig not in core.IGNORED_AT_ENTRY:
                signal.signal(sig, die_by)

    @contextmanager
    def _deferred(self) -> Generator[None]:
        """A foreground command of the run phase: bash runs a trap only once
        the command it waits for has ended, so the trapped signals wait too."""
        mask = signal.pthread_sigmask(signal.SIG_BLOCK, session.TRAPPED)
        try:
            yield None
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, mask)

    # -- running a command, as `$(cmd)` --------------------------------------

    def _capture(self, argv: Sequence[str], env: Mapping[str, str] | None = None,
                 stderr: int | None = None) -> tuple[str, int]:
        """`$(cmd)`: its stdout (NULs dropped, trailing newlines cut) and its
        status; stderr passes through unless @stderr says otherwise."""
        try:
            r = subprocess.run(list(argv), env=None if env is None else dict(env),
                               stdout=subprocess.PIPE, stderr=stderr, check=False)
        except OSError as e:
            err(f"{self.sh}: {argv[0]}: {e.strerror}")
            return "", 127 if e.errno == errno.ENOENT else 126
        return shell.captured(r.stdout), shell.status(r.returncode)

    # -- the command line --------------------------------------------------

    def help_text(self) -> None:
        """The header comment: line 2 up to the first line that is not a
        comment, `# ` or `#` stripped (verify.sh's awk)."""
        try:
            data = Path(self.script).read_bytes()
        except OSError as e:
            err(f"awk: cmd. line:2: fatal: cannot open file `{self.script}' for reading: "
                f"{e.strerror}")
            return
        lines = data.split(b"\n")
        if data.endswith(b"\n"):
            lines.pop()
        body: list[bytes] = []
        for line in lines[1:]:
            if not line.startswith(b"#"):
                break
            body.append(line[2:] if line.startswith(b"# ") else line[1:])
        if body:
            os.write(1, b"".join(x + b"\n" for x in body))

    def parse(self, argv: Sequence[str]) -> None:
        o = self.o
        for a in argv:
            if a == "--no-docs":
                o.want_docs = False
            elif a == "--print-ctest":
                o.print_ctest = True
            elif a.startswith("--only="):
                # Once (§6 V2): a second took the last, silently.
                if o.only_seen:
                    self.die(f"{self.sh}: --only given twice; name every job in one.")
                o.only, o.only_seen = a[len("--only="):], True
            elif a.startswith("--apps="):
                # SEEN apart from the VALUE: `--apps=` and `--apps="$V"` with
                # V unset are the same string. Once (§6 V2).
                if o.apps_seen:
                    self.die(f"{self.sh}: --apps given twice; name every binary in one.")
                o.apps, o.apps_seen = a[len("--apps="):], True
            elif a == "--affected" or a.startswith("--affected="):
                if o.affected:
                    self.die(f"{self.sh}: --affected given twice; name one base.")
                o.affected = True
                if a.startswith("--affected="):
                    o.base = a[len("--affected="):]
                if not o.base:
                    self.die(f"{self.sh}: --affected= was given an EMPTY base; drop the = for "
                             f"HEAD, or name one.")
            elif a.startswith("--lint-files="):
                self.die(f"{self.sh}: --lint-files is gone. The lint job is incremental: it "
                         f"re-checks exactly the TUs a change can reach, headers included, which "
                         f"a file list never did.")
            elif a in ("-h", "--help"):
                self.help_text()
                raise Exit(0)
            else:
                self.die(f"{self.sh}: unknown option {a}")
        if o.only_seen and not o.only:
            self.die(f"{self.sh}: --only= was given an EMPTY value. That is a typo (or an unset "
                     f"variable), not a request to run every job.")
        # --no-docs drops docs from the jobs verify chooses; --only chooses
        # them itself, and beside it --no-docs was silently ignored (§6 V1).
        if o.only_seen and not o.want_docs:
            self.die(f"{self.sh}: --no-docs and --only both choose the jobs; leave docs out of "
                     f"--only instead.")

    def want(self, j: str) -> bool:
        return j in self.jobs

    def _keep_jobs(self, *drop: str) -> None:
        self.jobs = [j for j in self.jobs if j not in drop]

    def make_out(self) -> None:
        """OUT, marked as this checkout's run, the family pruned to the
        newest 10 (never another tree's, never a run still going)."""
        d = shell.mktemp("-d", "-t", "axl-verify.XXXXXX")
        if d is None:
            self.die(f"{self.sh}: cannot make a log directory")
            return
        self.out_dir = d
        rtree = str(Path(self.root).resolve())
        session.run_mark(Path(d), rtree)
        session.run_prune(Path(d).parent, "axl-verify", 10, 6, rtree)
        self._early_traps()

    def choose_jobs(self) -> None:
        o = self.o
        if o.only:
            self.jobs = core.read_a_commas(o.only)
            known = " " + " ".join(ALL_JOBS) + " "
            for j in self.jobs:
                # The two gate jobs were `make` and `makeimg` until 5.0.0.
                if j == "make":
                    self.die(f"{self.sh}: the 'make' job is 'gates' since 5.0.0 (the Makefile is "
                             f"gone)")
                if j == "makeimg":
                    self.die(f"{self.sh}: the 'makeimg' job is 'imggates' since 5.0.0 (the "
                             f"Makefile is gone)")
                if f" {j} " not in known:
                    self.die(f"{self.sh}: --only names unknown job '{j}' (known: "
                             f"{' '.join(ALL_JOBS)})")
        else:
            self.jobs = [*DEFAULT_JOBS, *(["docs"] if o.want_docs else [])]

    # -- --affected --------------------------------------------------------

    def affected(self) -> None:
        """What the change since the base reaches, asked, never guessed: the
        jobs which-gates.sh routes (with no --only: THE ONE COMMAND), the
        unit binaries and tests scripts/affected-tests.py names. A selector
        that cannot judge is a refusal."""
        o = self.o
        if o.apps_seen:
            self.die(f"{self.sh}: --affected and --apps each name the unit binaries; pick one.")
        # `$(git rev-parse --short BASE 2>/dev/null || echo '?')`
        try:
            g = subprocess.run(["git", "rev-parse", "--short", o.base], stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, check=False)
            raw = g.stdout + (b"" if g.returncode == 0 else b"?\n")
        except OSError:
            raw = b"?\n"
        short = shell.captured(raw)
        one_command = False
        wg_jobs = ""
        if not o.only_seen:
            one_command = True
            wg = os.environ.get("AXL_WHICH_GATES") or "scripts/which-gates.sh"
            wg_out, wg_rc = self._capture([wg, "--porcelain",
                                           *([o.base] if o.base != "HEAD" else [])])
            lines = wg_out.split("\n")
            wg_jobs = "\n".join(x[len("jobs="):] for x in lines if x.startswith("jobs="))
            wg_jobs = wg_jobs.rstrip("\n")
            if wg_rc != 0 or not any(x.startswith("jobs=") for x in lines):
                self.die(f"verify: --affected: which-gates could not judge the change (exit "
                         f"{wg_rc}) -- refusing rather than running nothing or everything")
            self.jobs = ["x64", "aa64"]
            self.jobs += [j for j in core.read_a_commas(wg_jobs) if j not in ("x64", "aa64")]
            self.jobs.append("tests")
            if not o.want_docs and self.want("docs"):
                out("verify: --affected: --no-docs: the docs job which-gates routed is not run")
                self._keep_jobs("docs")
        elif not self.want("x64") and not self.want("aa64") and not self.want("tests"):
            self.die(f"{self.sh}: --affected chooses unit binaries and tests, but none of x64, "
                     f"aa64 and tests is selected -- it would narrow nothing.")
        sel = os.environ.get("AXL_AFFECTED_TESTS") or "scripts/affected-tests.py"
        # Per arch (§6 V3): an arch's unit binaries are its own selector's --
        # collected per run, the aa64 selector's ran on x64 too.
        units: dict[str, list[str]] = {"x64": [], "aa64": []}
        tests: dict[str, list[str]] = {"X64": [], "AARCH64": []}
        # Only the arches a selected job runs on: asking aa64 builds its tree.
        arches = [a for a, j in (("X64", "x64"), ("AARCH64", "aa64"))
                  if self.want(j) or self.want("tests")]
        for arch in arches:
            tree = f"{self.root}/build/{'aa64' if arch == 'AARCH64' else 'x64'}-debug"
            text, rc = self._capture([sel, "--tree", tree, "--arch", arch, "--base", o.base,
                                      "--format=ctest"])
            if rc != 0:
                self.die(f"verify: --affected: the selector could not judge (exit {rc}) -- "
                         f"refusing rather than running nothing or everything")
            for line in text.split("\n"):
                if not line or line.startswith("unit-mp."):
                    continue
                if line.startswith("unit."):
                    tj = "aa64" if arch == "AARCH64" else "x64"
                    if self.want(tj):
                        units[tj].append(line[len("unit."):])
                elif line.startswith(("integration.", "pytest.")):
                    if self.want("tests"):
                        tests[arch].append(line)
                else:
                    self.die(f"verify: --affected: the selector printed a line it does not "
                             f"speak: {line}")
        # A binary the suite deliberately does not run (test-axl.sh's skip
        # list) is no unit test to run here: dropped, by name.
        dropped = False
        coll = Collation()
        every = [*units["x64"], *units["aa64"]]
        if every:
            skipped, rc = self._capture(["./test/integration/test-axl.sh", "--list-apps-skipped"])
            if rc != 0:
                self.die(f"{self.sh}: refusing to run -- 'test-axl.sh --list-apps-skipped' "
                         f"FAILED; --affected cannot tell a skipped binary from a unit test.")
            skip_lines = set(skipped.split("\n"))
            for u in coll.sort_unique([*every, ""]):
                if u and u in skip_lines:
                    out(f"verify: --affected: {u} is not run by the suite (test-axl.sh's skip "
                        f"list) -- dropped")
                    dropped = True
            for tj in units:
                units[tj] = [u for u in coll.sort_unique([*units[tj], ""])
                             if u and u not in skip_lines]
        o.apps = ",".join(u for u in coll.sort_unique([*units["x64"], *units["aa64"], ""]) if u)
        if not o.apps:
            what = "no unit binary the suite runs" if dropped else "no unit binary"
            if self.want("x64") or self.want("aa64"):
                out(f"verify: --affected: {what} changed (base {o.base} {short})")
            self._keep_jobs("x64", "aa64")
        else:
            # An arch whose selector named none runs no unit job, said.
            for tj in ("x64", "aa64"):
                if self.want(tj) and not units[tj]:
                    what = "no unit binary the suite runs" if dropped else "no unit binary"
                    out(f"verify: --affected: {what.replace('unit', f'{tj} unit', 1)} changed "
                        f"(base {o.base} {short})")
                    self._keep_jobs(tj)
            ran = [(tj, units[tj]) for tj in ("x64", "aa64") if self.want(tj)]
            self.apps_of = {tj: " ".join(us) for tj, us in ran}
            if len({tuple(us) for _, us in ran}) <= 1:
                out(f"verify: --affected: {o.apps} (the change since {o.base})")
            else:
                said = "; ".join(f"{tj} {','.join(us)}" for tj, us in ran)
                out(f"verify: --affected: {said} (the change since {o.base})")
        self.t.tests["x64"], self.t.tests["aa64"] = tests["X64"], tests["AARCH64"]
        if not tests["X64"] and not tests["AARCH64"] and self.want("tests"):
            if not one_command:
                out(f"verify: --affected: no integration or pytest test reached (base {o.base} "
                    f"{short})")
            self._keep_jobs("tests")
        if one_command:
            def pl(n: int, one: str, many: str) -> str:
                return f"{n} {one if n == 1 else many}"

            if not self.jobs:
                out(f"verify: --affected: the change reaches nothing verify runs (which-gates: "
                    f"jobs={wg_jobs})")
                raise Exit(0)
            nu = _count(o.apps.replace(",", "\n"))
            out(f"verify: --affected: runs {' '.join(self.jobs)} (which-gates: jobs={wg_jobs}; "
                f"the selector: {pl(nu, 'unit binary', 'unit binaries')}, "
                f"{pl(len(tests['X64']), 'x64 test', 'x64 tests')}, "
                f"{pl(len(tests['AARCH64']), 'aa64 test', 'aa64 tests')})")
        if not self.jobs:
            raise Exit(0)

    # -- --apps ------------------------------------------------------------

    def check_apps(self) -> None:
        """--apps, validated BEFORE anything runs, against the suite's own
        list (test-axl.sh --list-apps) -- the exit status apart from the
        output."""
        o = self.o
        if o.apps_seen and not o.apps:
            self.die(f"{self.sh}: --apps= was given an EMPTY value. That is a typo (or an unset "
                     f"variable), not a request to run everything.")
        if not o.apps:
            return
        if not self.want("x64") and not self.want("aa64"):
            self.die(f"{self.sh}: --apps={o.apps} names unit binaries, but neither the x64 nor "
                     f"the aa64 job is selected -- it would narrow nothing. Add x64 and/or aa64 "
                     f"to --only, or drop --apps.")
        known, rc = self._capture(["./test/integration/test-axl.sh", "--list-apps"])
        if rc != 0:
            self.die(f"{self.sh}: refusing to run -- 'test-axl.sh --list-apps' FAILED (exit "
                     f"{rc}). --apps was never validated against anything; this is not 'the "
                     f"list is empty'.")
        self.known_apps = known.split("\n") if known else []
        skipped, rc = self._capture(["./test/integration/test-axl.sh", "--list-apps-skipped"])
        if rc != 0:
            self.die(f"{self.sh}: refusing to run -- 'test-axl.sh --list-apps-skipped' FAILED; "
                     f"--apps cannot tell an excluded binary from an unknown one.")
        skip = skipped.split("\n") if skipped else []
        if not self.known_apps:
            self.die(f"{self.sh}: refusing to run -- 'test-axl.sh --list-apps' succeeded but "
                     f"named NO binaries, so --apps cannot be validated.")
        self.apps_spaced = o.apps.replace(",", " ")
        known_s, skip_s = f" {' '.join(self.known_apps)} ", f" {' '.join(skip)} "
        for a in _words(self.apps_spaced):
            if f" {a} " in known_s:
                continue
            if f" {a} " in skip_s:
                err(f"{self.sh}: --apps names '{a}', which the suite deliberately does NOT run "
                    f"(TEST_APPS_SKIP in test-axl.sh records why). It is excluded, not unknown; "
                    f"run its own test instead.")
            else:
                err(f"{self.sh}: --apps names unknown unit binary '{a}'.",
                    f"           known: {' '.join(self.known_apps)}")
            raise Exit(2)

    # -- the trees ---------------------------------------------------------

    def setup_run(self) -> None:
        """THE RUN IS CTEST'S: the pinned CMake, what is scrubbed, the pool
        mode, a declared unit budget, the concurrency."""
        self.repo = str(Path(self.root).resolve())
        if not treemod.use_pinned_cmake(Path(self.repo), os.environ, err):
            raise Exit(2)
        self.scrub = [x for n in session.inherited(os.environ) for x in ("-u", n)]
        self.pool = os.environ.get("AXL_VERIFY_POOL") or "auto"
        budget = os.environ.get("AXL_VERIFY_UNIT_BUDGET", "")
        if budget:
            if not core.digits(budget):
                self.die(f"{self.sh}: AXL_VERIFY_UNIT_BUDGET='{budget}' -- whole seconds expected")
            err(f"verify: unit budget declared by the caller: {budget} s (AXL_VERIFY_UNIT_BUDGET)")
        tx, ta = f"{self.repo}/build/x64-debug", f"{self.repo}/build/aa64-debug"
        self.t.tdir = {"x64": tx, "aa64": ta, "qloop": tx}
        # Each tree's -j is nproc: together the suite's own nproc*2 (test.py's
        # _cpu_slots), but two ctest processes cannot share one PROCESSORS
        # budget. No --test-load: it reads the one-minute load average, which
        # lags a burst and left the run idle behind it; a wider split (15/9 of
        # 12 CPUs) cost timing verdicts for 6%
        # (docs/AXL-CI-Release-Speed-Design.md §15.5, the measurements).
        try:
            r = subprocess.run(["nproc"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               check=False)
            text = shell.captured(r.stdout) if r.returncode == 0 else ""
        except OSError:
            text = ""
        ncpu = int(text) if text.isascii() and text.isdigit() else 2   # `|| echo 2`
        self.slots = max(ncpu, 1)

    def want_tree(self, t: str) -> bool:
        w = self.want
        if t == "x64":
            return any(w(j) for j in ("x64", "lint", "gates", "imggates", "docs")) \
                or (w("tests") and bool(self.t.tests["x64"]))
        if t == "aa64":
            return any(w(j) for j in ("aa64", "gates", "imggates")) \
                or (w("tests") and bool(self.t.tests["aa64"]))
        return w("qloop")

    def tree_env(self, t: str) -> list[str]:
        """TENV: what is scrubbed, then the run's log directory and the prep's
        bash tests (AXL_PREP_TESTS, set but EMPTY when none); the pool; on an
        arch tree, the declared budget and the one-boot run's scales."""
        prep = "\n".join(f"{self.repo}/test/integration/{n[len('integration.'):]}.sh"
                         for n in self.t.tests.get(t, []) if n.startswith("integration.test-"))
        env = [*self.scrub, f"AXL_IT_LOGDIR={self.out_dir}/{t}", f"AXL_PREP_TESTS={prep}"]
        agent = os.environ.get("AXL_VERIFY_POOL_AGENT", "")
        if t == "qloop":
            # The quiet slot leases in verify's own MODE, never the socket
            # the x64 listing resolved.
            env.append(f"AXL_IT_POOL={self.pool}")
            if agent:
                env.append(f"AXL_IT_POOL_AGENT={agent}")
            return env
        if agent:
            env.append(f"AXL_IT_POOL_AGENT={agent}")
        o = self.o
        if not o.apps or o.affected:
            env.append(f"AXL_IT_POOL={self.t.pool_resolved.get(t) or self.pool}")
        budget = os.environ.get("AXL_VERIFY_UNIT_BUDGET", "")
        if budget:
            env.append(f"TEST_MAX_DURATION={budget}")
        conc = sum(1 for j in ("x64", "aa64", "lint", "gates", "imggates", "docs") if self.want(j))
        if conc > 1:
            env.append("AXL_UNIT_TIMEOUT_SCALE=2")
        heavy = any(self.want(j) for j in ("lint", "gates", "imggates", "docs"))
        env.append(f"AXL_UNIT_BUDGET_SCALE={'1.40' if heavy else '1'}")
        if o.apps:
            env.append("AXL_UNIT_NO_WRITE=1")
        return env

    def child_env(self, tenv: Sequence[str]) -> dict[str, str]:
        """`env TENV...`: each `-u NAME` dropped, each NAME=value set."""
        unset: list[str] = []
        assign: list[str] = []
        words = iter(tenv)
        for x in words:
            if x == "-u":
                unset.append(next(words, ""))
            else:
                assign.append(x)
        return session.child_env(os.environ, unset, assign)

    def tree_argv(self, t: str) -> list[str]:
        return ["ctest", "--test-dir", self.t.tdir[t], "--tests-from-file",
                f"{self.out_dir}/{t}-selected.txt", "-j", str(1 if t == "qloop" or t.endswith("-quiet") else self.slots),
                "--no-tests=error", "--output-on-failure", "--output-junit",
                f"{self.out_dir}/{t}.xml", "--test-output-size-passed", _OUTPUT_SIZE,
                "--test-output-size-failed", _OUTPUT_SIZE]

    def list_tree(self, t: str) -> str | None:
        """@t's tree's registration (ctest --show-only), as run @t's ctest
        call would see it; None when it cannot be listed."""
        try:
            r = subprocess.run(["ctest", "--test-dir", self.t.tdir[t], "--show-only=json-v1",
                                "--output-junit", "/dev/null"],
                               env=self.child_env(self.tree_env(t)), stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, check=False)
            text, rc = shell.captured(r.stdout), shell.status(r.returncode)
        except OSError:
            text, rc = "", 127
        return text if rc == 0 else None

    def select_tests(self, t: str) -> list[str] | None:
        """THE SELECTION, asked of the tree's own registration (ctest
        --show-only), by label (verify:<job>) -- or --apps's binaries, their
        unit-mp runs and the inventory. None when the tree cannot be listed."""
        text = self.list_tree(t)
        if text is None:
            return None
        Path(self.out_dir, f"{t}-listing.json").write_bytes(shell.enc(text + "\n"))
        self.listing[t] = text
        w, o = self.want, self.o
        u = (t == "x64" and w("x64")) or (t == "aa64" and w("aa64"))
        lint, docs = t == "x64" and w("lint"), t == "x64" and w("docs")
        gates, imggates = w("gates"), w("imggates")
        try:
            docs_ = _docs(text)
            tests = [x for d, _ in docs_ for x in _tests(d)]
        except ValueError:
            docs_, tests = None, []
        if u and not o.apps:
            self._units_line(t, docs_)
        if docs_ is None:
            return None
        labels = [f"verify:{t}"] if u and not o.apps else []
        labels += [x for x, on in (("verify:lint", lint), ("verify:docs", docs),
                                   ("verify:gates", gates), ("verify:imggates", imggates)) if on]
        want_s, apps_s = f" {' '.join(labels)} ", f" {self.apps_of.get(t, self.apps_spaced)} "
        names: list[str] = []
        for x in tests:
            n, lab = _name(x), _prop(x, "LABELS")
            if any(lb.startswith("verify:") and f" {lb} " in want_s for lb in lab) \
                    or (u and apps_s != "  "
                        and (n == "unit.inventory"
                             or (n.startswith(("unit.", "unit-mp."))
                                 and f" {_UNIT_PREFIX.sub('', n, count=1)} " in apps_s))):
                names.append(n)
        return names

    def _units_line(self, t: str, docs_: list[tuple[dict[str, object], int]] | None) -> None:
        """The registration's verdict on the units, said: pooled when the
        per-binary tests carry verify:<arch> (the socket the listing resolved
        kept for the run), else one boot, and why (integration.pool's line)."""
        pooled: list[str] = []
        sock: list[str] = []
        why: list[str] = []
        for d, _ in docs_ or []:
            tests = _tests(d)
            units = [x for x in tests if _name(x).startswith("unit.AxlTest")]
            pooled.append("true" if any(f"verify:{t}" in _prop(x, "LABELS") for x in units)
                          else "false")
            socks = [e[len("AXL_ONE_POOL_SOCK="):] for x in units for e in _prop(x, "ENVIRONMENT")
                     if e.startswith("AXL_ONE_POOL_SOCK=")]
            if socks:
                sock.append(socks[0])
            for x in tests:
                if _name(x) == "integration.pool":
                    for line in _command(x).split("\n"):
                        m = _WHY.match(line)
                        if m:
                            why.append(m.group(1))
        if "\n".join(pooled) == "true":
            self.t.pool_resolved[t] = "\n".join(sock)
            err(f"verify: {t} units: pooled, one leased guest per binary "
                f"(AXL_IT_POOL={self.pool})")
        else:
            because = "\n".join(why) or f"no pool service (AXL_IT_POOL={self.pool})"
            err(f"verify: {t} units: one boot ({because})")

    def registers(self, t: str, name: str) -> bool:
        """`jq -e 'any(.tests[]; .name == $n)'` over the tree's listing."""
        try:
            return any(_name(x) == name for d, _ in _docs(self.listing[t]) for x in _tests(d))
        except ValueError:
            return False

    def prepare_trees(self) -> None:
        """Each run's tree made current (not under --print-ctest), its
        selection asked and written, the tests job's names checked against
        its registration, --apps's against the tree."""
        o = self.o
        for t in self.runs:
            preset = "aa64-debug" if t == "aa64" else "x64-debug"
            tdir = self.t.tdir[t]
            if not o.print_ctest:
                busy = treemod.tree_busy(Path(f"{tdir}/integration-logs/.run-owner"))
                if busy is not None:
                    self.die(f"{self.sh}: another ctest run (pid {busy}) is using {tdir}; one run "
                             f"per tree at a time.")
                if not session.tree_current(Path(tdir), preset, Path(self.repo),
                                            Path(self.out_dir, f"_configure-{t}.txt"), self.sh,
                                            out, err):
                    # The configure log is the evidence: kept.
                    self.started = True
                    self.die(f"{self.sh}: configuring {tdir} failed -- see "
                             f"{self.out_dir}/_configure-{t}.txt")
            sel = Path(self.out_dir, f"{t}-selected.txt")
            if t == "qloop":
                # Checked against the x64 tree's registration as every other
                # selection is (§6 V4): the literal, checked against nothing,
                # was printed for a tree that could not even be listed.
                text = self.listing.get("x64")
                if text is None:
                    text = self.list_tree(t)
                    if text is None:
                        self.die(f"{self.sh}: cannot list {tdir}'s tests (ctest --show-only)")
                        return
                    self.listing[t] = text
                if not self.registers("x64" if "x64" in self.listing else t, "gate.qloop"):
                    self.die(f"{self.sh}: the x64 tree does not register gate.qloop -- the qloop "
                             f"job cannot run there")
                sel.write_bytes(b"gate.qloop\n")
                continue
            sel.write_bytes(b"")
            names = self.select_tests(t)
            if names is None:
                self.die(f"{self.sh}: cannot list {tdir}'s tests (ctest --show-only)")
                return
            for n in self.t.tests[t]:
                if not self.registers(t, n):
                    self.die(f"{self.sh}: --affected: the selector named {n}, which the {t} tree "
                             f"does not register")
                names.append(n)
            sel.write_bytes(b"".join(shell.enc(n) + b"\n" for n in names))
            if not names:
                self.die(f"{self.sh}: the {t} tree registers none of the selected tests -- an "
                         f"empty selection is not a pass")
            if o.apps and self.want(t):
                missing: list[str] = []
                for a in _words(self.apps_of.get(t, self.apps_spaced)):
                    pat = _bre_line(f"unit.{a}")
                    if pat is None or not any(pat.fullmatch(n) for n in names):
                        missing.append(a)
                if missing:
                    self.die(f"{self.sh}: --apps names {' '.join(missing)}, not registered in "
                             f"{tdir} (a binary added since the tree was configured? reconfigure: "
                             f"cmake --preset {preset})")

    # -- the stale stage ---------------------------------------------------

    def _prep_users(self, t: str) -> list[str]:
        """The jobs of @t's selected tests that need integration.prep -- by
        requiring it, or a fixture whose setup requires it. Raises _JqError
        (jq's message) for one that maps to no verify job."""
        path = f"{self.out_dir}/{t}-listing.json"
        text = shell.dec(Path(path).read_bytes())
        sel = {x for x in shell.dec(Path(self.out_dir, f"{t}-selected.txt").read_bytes())
               .split("\n") if x}
        users: list[str] = []
        try:
            docs_ = _docs(text)
        except ValueError:
            raise _JqError(f"jq: error (at {path}:0): the listing is not JSON") from None
        for d, line in docs_:
            tests = _tests(d)
            prepfx = ["integration.prep"] + [
                f for x in tests if "integration.prep" in _prop(x, "FIXTURES_REQUIRED")
                for f in _prop(x, "FIXTURES_SETUP")]
            for x in tests:
                n = _name(x)
                if n not in sel or not any(f in prepfx for f in _prop(x, "FIXTURES_REQUIRED")):
                    continue
                if n.startswith(("unit.", "unit-mp.")):
                    users.append(t)
                elif "artifact" in _prop(x, "LABELS"):
                    users.append("imggates")
                elif n.startswith("gate.check-"):
                    users.append("gates")
                elif n.startswith(("integration.", "pytest.")):
                    users.append("tests")
                else:
                    raise _JqError(f"jq: error (at {path}:{line}): {n} needs integration.prep "
                                   f"but belongs to no verify job")
        return users

    def stale_stage(self) -> None:
        """A STALE STAGED SDK, refused before anything runs, when a selected
        test requires the integration.prep fixture (which refuses one): the
        prep's own message and remedy (lib/sdk-stage.sh), then the jobs it
        blocks and what could run instead."""
        needs: set[str] = set()
        for t in ("x64", "aa64"):
            if t not in self.runs:
                continue
            errf = Path(self.out_dir, "_prep-users.err")
            try:
                users = self._prep_users(t)
                errf.write_bytes(b"")
            except _JqError as e:
                errf.write_bytes(shell.enc(f"{e}\n"))
                self.die(f"{self.sh}: cannot tell which of {t}'s selected tests need "
                         f"integration.prep: {e}")
                return
            needs.update(users)
        if not needs:
            return
        # The one copy of the check (lib/sdk-stage.sh, the prep's too), its
        # message and remedy on stderr.
        lib = f"{self.repo}/test/integration/lib/sdk-stage.sh"
        try:
            rc = shell.status(subprocess.run(["bash", "-c", _STAGE_CHECK, self.sh, lib,
                                              self.repo], stdout=2, check=False).returncode)
        except OSError as e:
            err(f"{self.sh}: bash: {e.strerror}")
            rc = 127
        if rc == 0:
            return
        blocked = [j for j in self.jobs if j in needs]
        free = [j for j in self.jobs if j not in needs]
        verb = "needs" if len(blocked) == 1 else "need"
        aff = f" --affected={self.o.base}" if self.o.affected else ""
        rest = f", or run only what does not need it: --only={','.join(free)}{aff}" if free else ""
        self.die(f"{self.sh}: refusing to run -- {' '.join(blocked)} {verb} the integration.prep "
                 f"fixture, which refuses a stale stage; restage as above{rest}")

    # -- --print-ctest -----------------------------------------------------

    def print_ctest(self) -> int:
        for t in self.runs:
            tenv, argv = self.tree_env(t), self.tree_argv(t)
            out(*(f"{t}-ctest-env: {e.replace(chr(10), ' ')}" for e in tenv))
            data = Path(self.out_dir, f"{t}-selected.txt").read_bytes()
            if data:
                lines = data.split(b"\n")
                tail = lines.pop()
                body = b"".join(shell.enc(f"{t}-ctest-test: ") + x + b"\n" for x in lines)
                if tail:
                    body += shell.enc(f"{t}-ctest-test: ") + tail
                os.write(1, body)
            out(f"{t}-ctest:{_q(argv)}")
        shutil.rmtree(self.out_dir, ignore_errors=True)
        return 0

    # -- the run -----------------------------------------------------------

    def start_run(self, t: str) -> None:
        """cts_own, then cts_start: the temp base and owner record the tree's
        setup fixture is handed (foreign when unreadable: never remove what
        cannot be named), then ctest in a session of its own."""
        tenv, argv = self.tree_env(t), self.tree_argv(t)
        env = self.child_env(tenv)
        foreign = "1"
        with self._deferred():
            tb = session.tree_base(Path(self.t.tdir[t]), env, core.foreground_mask)
        if tb.ok:
            self.t.qbase[t], foreign = tb.base, tb.foreign
        self.sessions.own(t, f"{self.t.tdir[t]}/integration-logs/.run-owner",
                          self.t.qbase.get(t, ""), foreign)
        self.wall[t] = int(time.time())
        log = Path(self.out_dir, f"{t}-ctest.txt")
        try:
            self.sessions.start(t, log, env, argv)
        except OSError as e:
            if e.filename is not None and str(e.filename) == str(log):
                # The shell's `> OUT &` that cannot open its file: said, and
                # the run ends at once, status 1.
                err(f"{self.sh}: {log}: {e.strerror}")
                self._ended(t, 1)
            else:
                # The command itself cannot run: the shell's 127 for one it
                # cannot find, 126 for one it cannot execute.
                missing = e.errno == errno.ENOENT
                err(f"{self.sh}: {argv[0]}: {'command not found' if missing else e.strerror}")
                self._ended(t, 127 if missing else 126)

    def touch(self, path: Path) -> None:
        """`touch PATH`: the tool itself, so its complaint is the shell's."""
        try:
            with self._deferred():
                subprocess.run(["touch", str(path)], check=False, preexec_fn=core.foreground_mask)
        except OSError as e:
            err(f"{self.sh}: touch: {e.strerror}")

    def selected(self, t: str) -> str:
        """The run's selection file, as text."""
        return shell.dec(Path(self.out_dir, f"{t}-selected.txt").read_bytes())

    def _ended(self, t: str, rc: int) -> None:
        self.rc[t] = rc
        start = self.wall[t]
        self.wall[t] = int(time.time()) - (start if isinstance(start, int) else 0)

    def run_phase(self) -> int:
        self.started = True   # past every refusal: a failing run KEEPS its logs
        counts = "".join(f"{t}={_count(self.selected(t))} " for t in self.runs)
        out(f"verify: running {' '.join(self.runs)} ({counts}tests)")
        for t in ("x64", "aa64"):
            if t in self.runs:
                self.start_run(t)
        while self.sessions.runs:
            done = self.sessions.wait_any()
            if done is None:
                break
            self._ended(*done)
        if "qloop" in self.runs:
            self.touch(Path(self.out_dir, ".qloop-start"))
            with self._deferred():
                time.sleep(1)   # the verdict file must be NEWER
            self.start_run("qloop")
            if "qloop" in self.sessions.runs:
                self._ended("qloop", self.sessions.wait("qloop"))
        quiet = self.quiet_rerun()
        for t in [*self.runs, *quiet]:
            if t not in self.rc:
                self.wall[t] = "?"
            rc = self.rc.get(t, "? (not collected)")
            out(f"verify: {t} ctest exit {rc}, {self.wall[t]}s wall")
            with self._deferred():
                session.reap_after(Path(self.out_dir, f"{t}.xml"), self.t.qbase.get(t, ""))
        return self.report()

    def quiet_rerun(self) -> list[str]:
        """Each tree's tests-job tests that came out UNJUDGED -- the run's own
        load kept their timing from being judged -- run again alone, one at a
        time, now that the trees and qloop have ended; the report reads that
        verdict in their place. The runs started (`x64-quiet`, ...)."""
        todo: dict[str, list[str]] = {}
        for t in ("x64", "aa64"):
            xml = Path(self.out_dir, f"{t}.xml")
            if t not in self.runs or not self.t.tests[t] or not xml.is_file():
                continue
            with contextlib.suppress(SystemExit):   # unreadable: said, here and by the report
                todo[t] = reporter.unjudged_tests(xml)
        todo = {t: names for t, names in todo.items() if names}
        # What the runs left behind goes first, or "alone" is not.
        for t in self.runs if todo else []:
            with self._deferred():
                session.reap_after(Path(self.out_dir, f"{t}.xml"), self.t.qbase.get(t, ""))
        started: list[str] = []
        for t, names in todo.items():
            q = f"{t}-quiet"
            out(f"verify: {t}: UNJUDGED, run again alone: {' '.join(names)}")
            Path(self.out_dir, f"{q}-selected.txt").write_text(
                "".join(f"{n}\n" for n in names), encoding="utf-8")
            self.t.tdir[q], self.t.tests[q] = self.t.tdir[t], names
            self.t.pool_resolved[q] = self.t.pool_resolved.get(t, "")
            self.start_run(q)
            if q in self.sessions.runs:
                self._ended(q, self.sessions.wait(q))
            started.append(q)
        return started

    def report(self) -> int:
        """The table and the verdict (ctest-report.py verify); qloop's verdict
        counts only if THIS run wrote it."""
        o, od = self.o, self.out_dir
        qv = Path(self.t.tdir["x64"], "qloop-logs", "qloop-verdict.txt")
        rep = ["--jobs", ",".join(self.jobs), "--logs", od, "--known-apps",
               str(len(self.known_apps))]
        if o.apps:
            rep += ["--apps", o.apps]
        # Each arch's own list when they differ (§6 V3): every row is judged
        # by what ITS tree was asked to run, the compare by what both ran.
        own = {t: self.apps_of[t].replace(" ", ",") for t in ("x64", "aa64")
               if t in self.apps_of and t in self.runs}
        if len(own) == 2 and own["x64"] != own["aa64"]:
            rep += ["--apps-x64", own["x64"], "--apps-aa64", own["aa64"]]
        for t in self.runs:
            rep += [f"--{t}", f"{od}/{t}.xml", "--ctest-rc", f"{t}={self.rc.get(t, '?')}"]
        for t in ("x64", "aa64"):
            q = f"{t}-quiet"
            if q in self.t.tdir:
                rep += ["--ctest-rc", f"{q}={self.rc.get(q, '?')}"]
            if Path(od, f"{q}.xml").is_file():
                rep += [f"--quiet-{t}", f"{od}/{q}.xml"]
        for t in ("x64", "aa64"):
            if t in self.runs and self.t.tests[t]:
                expect = Path(od, f"{t}-expect.txt")
                try:
                    expect.write_bytes(b"".join(shell.enc(n) + b"\n" for n in self.t.tests[t]))
                except OSError as e:
                    # The shell's redirect that cannot open: said; it goes on.
                    err(f"{self.sh}: {expect}: {e.strerror}")
                rep += [f"--expect-{t}", str(expect)]
        # Only THIS run's verdict (§6 V5): one newer than this run's
        # .qloop-start, which exists only when qloop ran -- `-nt` a missing
        # file is true, so a run with no qloop passed a stale one.
        start = Path(od, ".qloop-start")
        if "qloop" in self.runs and start.is_file() and _newer(qv, start):
            rep += ["--qloop-verdict", str(qv)]
        with self._deferred():
            try:
                rc = shell.status(subprocess.run(
                    ["python3", f"{self.repo}/scripts/ctest-report.py", "verify", *rep],
                    check=False, preexec_fn=core.foreground_mask).returncode)
            except OSError as e:
                err(f"{self.sh}: python3: {e.strerror}")
                rc = 127
        if rc == 2:
            err(f"{self.sh}: a run left no report it could read -- see {od}")
            rc = 1
        if rc != 0 and os.environ.get("AXL_VERIFY_PRINT_FAILURES", "0") == "1":
            for t in (*self.runs, *(q for q in ("x64-quiet", "aa64-quiet") if q in self.rc)):
                out(f"=== verify: the {t} run's ctest output (with each failing test's) ===")
                try:
                    os.write(1, Path(od, f"{t}-ctest.txt").read_bytes())
                except OSError:
                    out(f"(no output file: {od}/{t}-ctest.txt)")
        if rc == 0:
            if os.environ.get("AXL_VERIFY_KEEP", "0") != "1":
                self.started = False
            else:
                out(f"logs: {od} (kept: AXL_VERIFY_KEEP=1)")
        return rc

    # -- the whole run -----------------------------------------------------

    def main(self, argv: Sequence[str]) -> int:
        self.parse(argv)
        self.make_out()
        self.choose_jobs()
        o = self.o
        if self.want("tests") and not o.affected:
            self.die(f"{self.sh}: the tests job is the integration and pytest tests --affected "
                     f"selects; give --affected")
        if o.affected:
            self.affected()
        self.check_apps()
        self.setup_run()
        self.runs = [t for t in TREES if self.want_tree(t)]
        self.prepare_trees()
        self.stale_stage()
        if o.print_ctest:
            return self.print_ctest()
        return self.guarded(self.run_phase)


def _newer(a: Path, b: Path) -> bool:
    """`[[ -f A && A -nt B ]]`: A a regular file, newer than B -- or B gone."""
    try:
        sa = a.stat()
    except OSError:
        return False
    if not a.is_file():
        return False
    try:
        return sa.st_mtime_ns > b.stat().st_mtime_ns
    except OSError:
        return True


def main(argv: Sequence[str], root: str = shell.REAL_ROOT) -> int:
    """`axltest verify ARGS` in the checkout @root (logical); verify.sh when
    the shim's marker (AXL_TEST_AS_VERIFY) is set -- removed before anything
    runs, and REFUSED when the directory it names is not the scripts/ of a
    checkout of this command (only the shim sets it)."""
    core.entry()
    marker = os.environ.pop(AS_VERIFY, None)
    if marker is not None:
        root = os.path.dirname(marker)
        if not shell.is_checkout(root):
            err(f"axltest: {AS_VERIFY}={marker} is not the scripts/ of a checkout of this "
                f"axltest -- it is verify.sh's to set; refusing")
            return 2
        v = _Verify(True, root, f"{marker}/verify.sh")
    else:
        v = _Verify(False, root, f"{root}/scripts/verify.sh")
    # The shell's `cd "$(dirname "$SCRIPT_DIR")"`: the checkout, logically.
    old = shell.bash_pwd()
    try:
        os.chdir(root)
    except OSError as e:
        err(f"{v.sh}: cd: {root}: {e.strerror}")
        return 1
    os.environ["OLDPWD"], os.environ["PWD"] = old, root
    # The EXIT trap's cleanup runs under the traps too: a first signal after
    # the run returned -- or while its logs are removed, which then finish
    # first, as bash's trap waits for its rm -- is its exit code and the
    # interrupted line, never a traceback. One after an interrupt is only
    # recorded (its code stands).
    try:
        try:
            rc = v.main(argv)
        except Exit as e:
            rc = e.code
        except OSError as e:
            # Nothing of the run phase should get here (each step that can
            # fail says so and goes on, as the shell's did); one that does is
            # said, its logs kept, and the run failed -- never a traceback.
            v.started = True
            err(f"{v.sh}: {e.filename}: {e.strerror}" if e.filename and e.strerror
                else f"{v.sh}: {e}")
            rc = 1
        v.finish()
    except Interrupted:
        rc = v._interrupted()   # pyright: ignore[reportPrivateUsage]
        v.finish()
    return rc

