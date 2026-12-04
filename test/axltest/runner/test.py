"""axltest.runner.test -- `axltest test`: CTest tests -- unit binaries,
integration tests and pytest tests -- through ONE ctest call on one arch's
tree. Standard library only.

    scripts/axltest test [NAME...] [--kind unit,integration,pytest]
                         [--only a,b | --for paths | --affected[=REF] | --rerun-failed]
                         [--arch X64|AARCH64] [-jN] [--timeout SECONDS]
                         [--ci | --only-local] [--logdir DIR] [--no-build] [--no-cache]
                         [--pool[=SOCK] | --no-pool] [--list] [--print-ctest]
    scripts/axltest test -h|--help       # this text

THE PORT of test/integration/run-integration.sh (docs/AXL-Test-Runner-Port-
Design.md §4.1, §7 P4), byte for byte: run-integration.sh is now
`exec scripts/axltest test --kind integration,pytest "$@"`, and in that form
(the shim names itself through AXL_TEST_AS_RUN_INTEGRATION, the logical
directory it was run from) every flag, refusal, line and exit status is the
shell's -- test-runner-selftest.sh's golden matrix and test-run-integration-
characterise-selftest.sh hold them, harness/test_runner_test.py holds it to
the shell's answers over a corpus. The §6 quirks (R1-R6) were kept as they were by the
port, then fixed, each in its own commit (P6; the design's §14 lists them,
and the corpus marks each row a fix changes). What the shell's own
interpreter added -- `run-integration.sh: line N:` diagnostics of an
arithmetic it could not evaluate (`-j08`) -- is not reproduced.

What `axltest test` adds, when it is not the shim (its messages then name
`axltest test`):
- NAMEs: CTest names as the tree registers them -- unit.AxlTestMem,
  unit-mp.AxlTestTask, integration.test-foo, pytest.<file>[::<node>] -- a
  selection of their own, refused as --only's names are when the tree does
  not register one or the run excludes it.
- --kind: the kinds a run takes, whole -- unit, integration, pytest (default
  all three). With no selection, the whole of each: the `integration` label's
  bash tests and pytest bundles (run-integration's set), and the unit set the
  registration labels verify:<arch> (unit.one-boot with the pool off: one
  boot, its ratchet and budget, never fifty boots). --affected and
  --rerun-failed take the unit lines of their answer too, when unit is a kind.
- A PARTIAL unit run -- unit binaries by name, by --affected or by
  --rerun-failed -- is held as `verify --apps` holds one: each binary to its
  own floor (.last-pass-counts), AXL_UNIT_NO_WRITE=1 so no baseline is
  written; and it SAYS that the total ratchet and the wall-clock budget did
  not judge it (the `unit: PARTIAL` line).

Exit: 0 nothing failed (and --list, --print-ctest, an empty selection); 1
something failed; 2 a refusal; 3 nothing failed but a test was UNJUDGED;
130/129/143 interrupted by SIGINT/SIGHUP/SIGTERM. Signals after the first
are only recorded (one take-down), and the line and code are the LAST one's,
as bash ran each trap inside the one running and exited from the innermost.

os.path for the checkout's logical path (normpath: `..` lexically, as bash's
`cd`) and for bash's `basename` of a string; pathlib for the files.
"""
from __future__ import annotations

import locale
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from axltest.runner import quote, shell
from axltest.runner import run as session
from axltest.runner import tree as treemod

# The shim's marker: the directory run-integration.sh was run from, as its
# `cd "$(dirname "$0")" && pwd` named it (logical).
AS_RUN_INTEGRATION = "AXL_TEST_AS_RUN_INTEGRATION"
KINDS = ("unit", "integration", "pytest")
SHIM_KINDS = "integration,pytest"

_KNOWN = ("--arch --timeout --list --only --for --affected[=REF] --rerun-failed -j --logdir "
          "--no-build --ci --only-local --print-ctest --no-cache --pool[=SOCK] --no-pool --help")
_IND = " " * 17       # a continuation line, under "run-integration: "
_IND21 = " " * 21     # a quoted excerpt
_PROGRESS = re.compile(rb"^ *[0-9]+/[0-9]+ Test +#")
_UNIT_BINARY = re.compile(r"^unit\.AxlTest")


class Exit(Exception):
    """Leave with @code (the shell's `exit`)."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


class Interrupted(Exception):
    """A trapped signal arrived while ctest ran."""

    def __init__(self, sig: str) -> None:
        super().__init__(sig)
        self.sig = sig


_Exit = Exit
_Interrupted = Interrupted


def _write(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]


def out(*lines: str) -> None:
    """Lines to stdout, straight to fd 1 (no buffer to interleave wrongly
    with a child's output). A closed stdout ends the process by SIGPIPE, as
    it ended the shell."""
    _write(1, b"".join(shell.enc(x) + b"\n" for x in lines))


def err(*lines: str) -> None:
    """Lines to stderr."""
    _write(2, b"".join(shell.enc(x) + b"\n" for x in lines))


def _lines(s: str) -> list[str]:
    """The lines `while read -r x; do ...; done <<< "$s"` reads."""
    return s.split("\n")


def _basename(p: str) -> str:
    s = p.rstrip("/")
    return os.path.basename(s) if s else ("/" if p else "")


def _ascii_lower(s: str) -> str:
    return "".join(c.lower() if c.isascii() else c for c in s)


def _in_range(c: str, lo: str, hi: str) -> bool:
    """@c matches the bracket range [@lo-@hi] as bash's =~ (glibc's regex)
    reads it: by byte under the C locale, by COLLATION under any other -- in
    en_US.UTF-8 `٣`, `³` and `½` are in [0-9] and `٩` is not (a sweep of
    ASCII and a set of other digits against bash agreed)."""
    if _collate_is_c:
        return len(shell.enc(c)) == 1 and lo <= c <= hi
    if "\udc80" <= c <= "\udcff":
        return False   # a byte that is no character never matches
    return locale.strcoll(lo, c) <= 0 and locale.strcoll(c, hi) <= 0


def digits(s: str, first: str = "0") -> bool:
    """`[[ $s =~ ^[FIRST-9][0-9]*$ ]]` (bash's regex: _in_range)."""
    return bool(s) and _in_range(s[0], first, "9") and all(_in_range(c, "0", "9") for c in s[1:])


_digits = digits


def _bash_int_gt0(s: str) -> bool:
    """`[[ "$s" =~ ^[0-9]+$ && "$s" -gt 0 ]]`: a leading 0 reads octal (an 8
    or 9 then is an error, and false), and the value wraps at 64 bits. A
    digit the regex takes but arithmetic does not (`٣`) is an error too."""
    if not _digits(s) or not re.fullmatch(r"[0-9]+", s, re.ASCII):
        return False
    if len(s) > 1 and s[0] == "0":
        if any(c in "89" for c in s):
            return False
        v = int(s, 8)
    else:
        v = int(s)
    v = (v + 2**63) % 2**64 - 2**63
    return v > 0


def _cpu_slots() -> str:
    """suite_cpu_slots (lib/discover.sh): `$(( $(nproc || echo 1) * 2 ))`."""
    try:
        r = subprocess.run(["nproc"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           check=False)
        n = shell.captured(r.stdout) if r.returncode == 0 else "1"
    except OSError:
        n = "1"
    try:
        return str(int(n) * 2)
    except ValueError:
        return "2"


def kind_of(name: str) -> str | None:
    """A CTest name's kind: unit (unit.*, unit-mp.*), integration
    (integration.*), pytest (pytest.*); None for anything else (a gate)."""
    if name.startswith(("unit.", "unit-mp.")):
        return "unit"
    if name.startswith("integration."):
        return "integration"
    if name.startswith("pytest."):
        return "pytest"
    return None


def _ctest_name(word: str) -> str:
    """_ctest_name: a bash test's spelling (a, a.sh, a path) as its CTest
    name; a pytest name as given."""
    if word.startswith("pytest."):
        return word
    b = word.rsplit("/", 1)[-1]
    return "integration." + (b[:-3] if b.endswith(".sh") else b)


def _split_names(s: str) -> list[str]:
    """_split_names, then mapfile: one name per comma-separated piece, a
    comma inside [brackets] part of the name, empty pieces dropped; a piece
    holding a newline is several lines, as mapfile reads them."""
    pieces: list[str] = []
    cur, depth = "", 0
    for c in s:
        if c == "[":
            depth += 1
        elif c == "]":
            if depth > 0:
                depth -= 1
        elif c == "," and depth == 0:
            if cur:
                pieces.append(cur)
            cur = ""
            continue
        cur += c
    if cur:
        pieces.append(cur)
    return "".join(p + "\n" for p in pieces).split("\n")[:-1]


def read_a_commas(s: str) -> list[str]:
    """`IFS=',' read -r -a paths <<< "$s"`: its first line, split on commas,
    one trailing empty field dropped."""
    line = s.split("\n", 1)[0]
    if not line:
        return []
    f = line.split(",")
    if len(f) > 1 and f[-1] == "":
        f.pop()
    return f


_read_a_commas = read_a_commas


def _tsv_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")


def _rows(text: str) -> list[tuple[str, str]] | None:
    """A listing (ctest's merged output) as (name, "label,label") rows in
    registration order, through tree.parse_listing -- the one reader of
    `ctest --show-only=json-v1`; None when it is not a listing, which the
    caller refuses with the shell's text. Names and labels as jq's @tsv
    rendered them; no output at all is no test, as jq read it."""
    if not text.strip():
        return []
    try:
        tests = treemod.parse_listing(text, "ctest -N --show-only=json-v1")
    except treemod.TreeError:
        return None
    return [(_tsv_escape(t.name), _tsv_escape(",".join(t.labels))) for t in tests]


@dataclass
class _Opts:
    """The parsed command line, as the shell's variables held it."""
    arch: str = "X64"
    timeout: str = "900"
    timeout_set: bool = False
    list_only: bool = False
    jobs: str = "0"
    jobs_set: bool = False
    logdir: str = ""
    print_ctest: bool = False
    ci: bool = False
    only_local: bool = False
    sel: str = ""
    only_tests: str = ""
    for_paths: str = ""
    affected_base: str = "HEAD"
    cache_dir: str = ""
    pool: str = "auto"
    pool_flag: str = ""
    kinds: tuple[str, ...] = KINDS
    kind_seen: bool = False
    names: list[str] = field(default_factory=lambda: list[str]())


class Front:
    """A front end's run phase -- `axltest test`'s and `axltest verify`'s --
    as bash's traps gave it: the ctest runs it holds (Sessions), and the
    trapped signals (INT, TERM, HUP) that take them down. One copy of the
    signal machinery for every front end; a front end says only what its
    interrupted line reads (interrupt_line)."""

    def __init__(self) -> None:
        self.sessions = session.Sessions()
        # The trapped signals that arrived, in the order their handlers ran.
        self.signals: list[str] = []

    def interrupt_line(self, sig: str) -> str:
        """The line an interrupt by SIG@sig says (stderr)."""
        raise NotImplementedError(sig)

    def _install_traps(self) -> None:
        def handler(signum: int, _frame: object) -> None:
            # IDEMPOTENT: the first trapped signal raises; every one after it
            # -- tripped together with it, or during the take-down -- is only
            # recorded, in the order the handlers run (_interrupted). "First"
            # is decided BEFORE the append: CPython can run another handler
            # at the check right after it, and one deciding by the record's
            # length after that would see two and neither would raise.
            first = not self.signals
            self.signals.append(_SIGNAME[signal.Signals(signum)])
            if first:
                raise Interrupted(self.signals[0])

        # All go in, or none is taken: a signal landing after the first was
        # installed would start the take-down with the rest at their
        # defaults, where a second TERM kills the runner mid-cleanup.
        mask = signal.pthread_sigmask(signal.SIG_BLOCK, session.TRAPPED)
        try:
            for sig in session.TRAPPED:
                # A signal ignored on entry cannot be trapped (bash's rule): a
                # background job's SIGINT stays ignored.
                if sig not in IGNORED_AT_ENTRY:
                    signal.signal(sig, handler)
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, mask)

    def _interrupted(self) -> int:
        """_on_signal: take the runs down whole, then say so and leave by the
        LAST trapped signal. bash runs a signal's trap inside the one already
        running and exits from the innermost: three signals a second apart
        end on the third; two that land together start in signal-number
        order (its pending traps; CPython runs pending handlers the same
        way), so the higher-numbered one ends it. The record is the handlers'
        own order, and anything still pending (lowest first) after it. The
        line to a tty that hung up fails, and is not fatal (bash's echo)."""
        self.sessions.take_down()
        pending = sorted(s for s in signal.sigpending()
                         if s in session.TRAPPED and s not in IGNORED_AT_ENTRY)
        sig = [*self.signals, *(_SIGNAME[s] for s in pending)][-1]
        try:
            err(self.interrupt_line(sig))
        except OSError:
            pass
        return _SIGCODE[sig]

    def guarded(self, body: Callable[[], int]) -> int:
        """@body -- the run phase -- under the traps: its exit status, or an
        interrupt's (130/129/143) with every run taken down. The inner except
        takes the runs down while they are still held (their temp bases and
        owner records go with them), BEFORE kill_all; a signal while the
        traps go in is the inner one's too. The outer one: a first signal in
        the final kill_all is still the run's -- an exit code, as bash's trap
        gives, never a traceback."""
        try:
            try:
                self._install_traps()
                return body()
            except Interrupted:
                return self._interrupted()
            finally:
                self.sessions.kill_all()
        except Interrupted:
            return self._interrupted()


class _Runner(Front):
    """One `axltest test` (or run-integration.sh) invocation."""

    def __init__(self, front: str, script_dir: str) -> None:
        super().__init__()
        self.shim = front == "run-integration"
        self.who = "run-integration" if self.shim else "axltest test"
        self.who_sh = "run-integration.sh" if self.shim else "axltest test"
        self.script_dir = script_dir
        self.o = _Opts()
        self.logdir_ours = False
        self.tree_all: dict[str, str] = {}
        self.runnable: dict[str, str] = {}
        self.run_order: list[str] = []
        self.names: list[str] = []
        self.dropped: list[str] = []
        self.bundled: set[str] = set()
        self.unset: list[str] = []

    # -- leaving -----------------------------------------------------------

    def bail(self, code: int) -> None:
        """_bail: an owned log directory goes with a run that ran nothing."""
        if self.logdir_ours:
            shutil.rmtree(self.o.logdir, ignore_errors=True)
        raise _Exit(code)

    def refuse(self, *lines: str) -> None:
        """_refuse: each argument its own line on stderr, then exit 2."""
        err(*lines)
        self.bail(2)

    @staticmethod
    def die(*lines: str, code: int = 2) -> None:
        err(*lines)
        raise _Exit(code)

    # -- the command line --------------------------------------------------

    def _seldisp(self, s: str) -> str:
        return "NAME" if s == "names" else f"--{s}"

    def _select(self, s: str) -> None:
        o = self.o
        if o.sel:
            if o.sel == s and s == "affected":
                self.die(f"{self.who}: --affected given twice; name one base.")
            elif o.sel == s:
                self.die(f"{self.who}: --{s} given twice; name one comma list.")
            else:
                self.die(f"{self.who}: {self._seldisp(o.sel)} and {self._seldisp(s)} each name a "
                         f"selection; pick one.")
        o.sel = s

    def _value(self, flag: str, v: str) -> None:
        if not v:
            self.die(f"{self.who}: {flag}= was given an EMPTY value. That is a typo",
                     f"{_IND}(or an unset variable), not a request to run the",
                     f"{_IND}whole suite. Drop the flag if that is what you want.")

    def _pool(self, v: str, flag: str) -> None:
        # --pool against --no-pool contradicts only when they MEAN different
        # things (§6 R4): --pool=off is --no-pool.
        o = self.o
        if o.pool_flag and o.pool_flag != flag and (o.pool == "off") != (v == "off"):
            self.die(f"{self.who}: --pool and --no-pool contradict each other")
        self.o.pool, self.o.pool_flag = v, flag

    def _kinds(self, v: str) -> None:
        if self.o.kind_seen:
            self.die(f"{self.who}: --kind given twice; name one comma list.")
        self._value("--kind", v)
        ks = v.split(",")
        bad = [k for k in ks if k not in KINDS]
        if bad or not ks:
            self.die(f"{self.who}: --kind {v}: not a kind list ({', '.join(KINDS)}, "
                     f"comma-separated)")
        self.o.kind_seen = True
        self.o.kinds = tuple(k for k in KINDS if k in ks)

    def parse(self, argv: Sequence[str]) -> None:
        o = self.o
        # One cache per checkout, wherever this is run from; --no-cache
        # turns it off (a release run: scripts/release-suite.sh).
        o.cache_dir = os.environ.get("RUN_TEST_CACHE_DIR") or f"{self.script_dir}/.test-cache"
        a = list(argv)
        if self.shim:
            # The shim's own `--kind integration,pytest`, never the caller's.
            if a[:2] == ["--kind", SHIM_KINDS]:
                a = a[2:]
            o.kinds = ("integration", "pytest")
        i = 0
        n = len(a)

        def val() -> tuple[str, int]:
            """"${2-}" and `shift $(( $# >= 2 ? 2 : 1 ))` -- but a value that
            starts with `-` is the next option, refused (§6 R2): it was
            swallowed (`-j --list` lost --list)."""
            v = a[i + 1] if i + 1 < n else ""
            if v.startswith("-"):
                self.die(f"{self.who}: {a[i]} takes a value, not the option '{v}' after it")
            return (v, 2) if i + 1 < n else ("", 1)

        while i < n:
            x = a[i]
            if x == "--arch":
                o.arch, k = val()
                i += k
            elif x == "--timeout":
                o.timeout, k = val()
                o.timeout_set = True
                i += k
                if not _digits(o.timeout, "1"):
                    self.die(f"{self.who}: --timeout '{o.timeout}': want a whole number of seconds")
            elif x == "--list":
                o.list_only = True
                i += 1
            elif x.startswith("--only="):
                self._select("only")
                o.only_tests = x[len("--only="):]
                self._value("--only", o.only_tests)
                i += 1
            elif x == "--only":
                self._select("only")
                o.only_tests, _ = val()
                self._value("--only", o.only_tests)
                i += 2
            elif x.startswith("--for="):
                self._select("for")
                o.for_paths = x[len("--for="):]
                self._value("--for", o.for_paths)
                i += 1
            elif x == "--for":
                self._select("for")
                o.for_paths, _ = val()
                self._value("--for", o.for_paths)
                i += 2
            elif x == "--affected" or x.startswith("--affected="):
                self._select("affected")
                if x.startswith("--affected="):
                    o.affected_base = x[len("--affected="):]
                i += 1
                if not o.affected_base:
                    self.die(f"{self.who}: --affected= was given an EMPTY base; drop the = for "
                             f"HEAD, or name one.")
            elif x == "--rerun-failed":
                self._select("rerun-failed")
                i += 1
            elif x == "--logdir":
                o.logdir, k = val()
                i += k
            elif x == "--no-build":
                # EXPORTED: the pre-build is lib/suite-prep.sh, a child process.
                os.environ["RUN_NO_BUILD"] = "1"
                i += 1
            elif x == "--ci":
                o.ci, o.cache_dir = True, ""
                i += 1
            elif x == "--only-local":
                o.only_local = True
                i += 1
            elif x == "--no-cache":
                o.cache_dir = ""
                i += 1
            elif x == "-j":
                o.jobs, k = val()
                o.jobs_set = True
                i += k
            elif x.startswith("-j"):
                o.jobs, o.jobs_set = x[2:], True
                i += 1
            elif x == "--pool":
                self._pool("1", "--pool")
                i += 1
            elif x.startswith("--pool="):
                self._pool(x[len("--pool="):], "--pool")
                self._value("--pool", o.pool)
                # 0 is AXL_IT_POOL's "boot" elsewhere, never a socket a
                # caller means (§6 R3): it was the path $PWD/0.
                if o.pool == "0":
                    self.die(f"{self.who}: --pool=0 is no socket and no keyword (1, auto, off) "
                             f"-- --no-pool turns the pool off")
                i += 1
            elif x == "--no-pool":
                self._pool("off", "--no-pool")
                i += 1
            elif x == "--print-ctest":
                o.print_ctest = True
                i += 1
            elif x in ("-h", "--help"):
                # At its position (§6 R6: there was none): an unknown option
                # before it is refused first, nothing after it is read.
                self.help_text()
                raise _Exit(0)
            elif x == "--check-est":
                self.die(f"{self.who_sh}: --check-est moved -- run scripts/check-test-est.py "
                         f"(gate.check-test-est), which grades ctest --preset x64-ci.")
            elif x == "--shard" or x.startswith("--shard="):
                self.die(f"{self.who_sh}: --shard was dropped (docs/AXL-Test-Phase2-Design.md "
                         f"§4.2.1): nothing calls it since CI stopped sharding. Name tests with "
                         f"--only.")
            elif x == "--cache":
                self.die(f"{self.who_sh}: --cache was dropped: the skip cache is on by default "
                         f"(--no-cache turns it off).")
            elif not self.shim and x == "--kind":
                v, k = val()
                self._kinds(v)
                i += k
            elif not self.shim and x.startswith("--kind="):
                self._kinds(x[len("--kind="):])
                i += 1
            elif not self.shim and not x.startswith("-"):
                if not o.names:
                    self._select("names")
                if not x:
                    self.die(f"{self.who}: an EMPTY test name was given. That is a typo",
                             f"{_IND}(or an unset variable), not a request to run the",
                             f"{_IND}whole suite.")
                o.names.append(x)
                i += 1
            else:
                extra = "" if self.shim else " --kind NAME..."
                self.die(f"{self.who_sh}: unknown option '{x}'.", f"  known: {_KNOWN}{extra}")

    def help_text(self) -> None:
        """The usage: run-integration.sh's header comment for the shim (line
        2 up to the first line that is not a comment, `# ` or `#` stripped,
        as verify's --help reads its own), else this module's docstring."""
        if not self.shim:
            out(*(__doc__ or "").rstrip("\n").split("\n"))
            return
        try:
            lines = Path(self.script_dir, "run-integration.sh").read_bytes().split(b"\n")[1:]
        except OSError as e:
            self.die(f"{self.who_sh}: cannot read its usage: {e.strerror}")
            return
        body: list[bytes] = []
        for line in lines:
            if not line.startswith(b"#"):
                break
            body.append(line[2:] if line.startswith(b"# ") else line[1:])
        os.write(1, b"".join(x + b"\n" for x in body))

    # -- the listing -------------------------------------------------------

    def _listing(self, ci: bool) -> tuple[dict[str, str], list[str]]:
        assign = ["AXL_IT_POOL=off"]
        if os.environ.get("RUN_INTEGRATION_DIR"):
            assign.append(f"AXL_IT_DIR={os.environ['RUN_INTEGRATION_DIR']}")
        if os.environ.get("RUN_PROJECT_DIR"):
            assign.append(f"RUN_PROJECT_DIR={os.environ['RUN_PROJECT_DIR']}")
        env = session.child_env(os.environ, self.unset, assign)
        jx = shell.mktemp("-t", "axl-listing-junit.XXXXXXXX")
        if jx is None:
            self.refuse(f"{self.who}: cannot make a temporary file")
            raise AssertionError("unreachable")
        if ci:
            argv = ["ctest", "--preset", "x64-ci", "-N", "--show-only=json-v1", "--output-junit", jx]
            cwd: str | None = self.repo
        else:
            argv = ["ctest", "--test-dir", self.tree, "-N", "--show-only=json-v1",
                    "--output-junit", jx]
            cwd = None
        try:
            r = subprocess.run(argv, env=env, cwd=cwd, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, check=False)
            text, rc = shell.captured(r.stdout), shell.status(r.returncode)
        except OSError as e:
            text, rc = f"env: 'ctest': {e.strerror}", 127
        try:
            os.unlink(jx)
        except OSError:
            pass
        rows = _rows(text) if rc == 0 else None
        if rows is None:
            excerpt = "\n".join(_IND21 + x for x in text.split("\n")[:5])
            self.refuse(f"{self.who}: cannot list {self.tree}'s tests (ctest -N --show-only=json-v1"
                        f"{', --preset x64-ci' if ci else ''}, exit {rc}):", excerpt)
            raise AssertionError("unreachable")
        table: dict[str, str] = {}
        order: list[str] = []
        for nm, lab in rows:
            if not nm:
                continue
            table[nm] = f",{lab},"
            order.append(nm)
        return table, order

    def load_listings(self) -> None:
        if not Path(self.tree, "CTestTestfile.cmake").is_file():
            self.refuse(f"{self.who}: {self.tree} is not configured -- build it first",
                        f"{_IND}(scripts/axl-build.sh ARCH={self.make_arch} all).")
        self.tree_all, _ = self._listing(False)
        self.runnable, self.run_order = self._listing(self.o.ci)
        if self.o.only_local:
            self.runnable = {k: v for k, v in self.runnable.items() if ",local-only," in v}

    # -- the selection -----------------------------------------------------

    def mode_note(self) -> str:
        if self.o.ci:
            return (" (--ci runs the x64-ci preset's selection: no local-only test, and each "
                    "pytest file as its bundle)")
        if self.o.only_local:
            return " (--only-local runs only the tests labelled local-only)"
        return ""

    def take(self, n: str) -> bool:
        if n in self.runnable:
            self.names.append(n)
        elif n in self.tree_all:
            self.dropped.append(n)
        else:
            return False
        return True

    def take_sel(self, n: str) -> bool:
        if n in self.tree_all and n not in self.runnable and n.startswith("pytest.") and "::" in n:
            b = n.split("::", 1)[0]
            if b in self.runnable:
                if b not in self.bundled:
                    self.bundled.add(b)
                    self.names.append(b)
                return True
        return self.take(n)

    def kind_ok(self, n: str) -> bool:
        """The run's --kind takes @n's kind."""
        return kind_of(n) in self.o.kinds

    def _kind_refusal(self, flag: str, words: list[str]) -> None:
        """A name the caller gave whose kind this run does not take."""
        bad = [w for w in words if not self.kind_ok(w)]
        if bad:
            self.refuse(f"{self.who}: {flag} names test(s) this run's kinds exclude "
                        f"(--kind {','.join(self.o.kinds)}; a gate.* is verify's):",
                        "\n".join(_IND + w for w in bad))

    def sel_only(self) -> None:
        o = self.o
        missing: list[str] = []
        words = _split_names(o.only_tests)
        if not words:
            self.refuse(f"{self.who}: --only={o.only_tests} names no test (only commas): a typo "
                        f"or unset", f"{_IND}variables, not a request to run nothing.")
        for w in words:
            if w.startswith("integration."):
                rest = w[len("integration."):]
                self.refuse(f"{self.who}: --only={w}: name a bash test by its script, {rest} or "
                            f"{rest}.sh")
        self._dup_refusal("--only", [_ctest_name(w) for w in words])
        if not self.shim:
            self._kind_refusal("--only", [_ctest_name(w) for w in words])
        for w in words:
            if not self.take(_ctest_name(w)):
                missing.append(w)
        self._names_refusals("--only", missing)

    def _dup_refusal(self, flag: str, names: list[str]) -> None:
        """A test the caller named twice, in any spelling (§6 R5): it ran,
        and was prepped, twice. Each duplicate once, in the order given."""
        seen: set[str] = set()
        dups: list[str] = []
        for n in names:
            if n in seen and n not in dups:
                dups.append(n)
            seen.add(n)
        if dups:
            self.refuse(f"{self.who}: {flag} names the same test more than once:",
                        "\n".join(_IND + d for d in dups))

    def _names_refusals(self, flag: str, missing: list[str]) -> None:
        if missing:
            self.refuse(f"{self.who}: {flag} names test(s) the {self.make_arch} tree does not "
                        f"register:", "\n".join(_IND + m for m in missing),
                        f"{_IND}(--arch {self.o.arch}; see --list)")
        if self.dropped:
            self.refuse(f"{self.who}: {flag} names test(s) this run excludes{self.mode_note()}:",
                        "\n".join(_IND + d for d in self.dropped))

    def sel_names(self) -> None:
        """NAMEs: CTest names, exactly as registered."""
        self._dup_refusal("NAME", self.o.names)
        self._kind_refusal("NAME", self.o.names)
        missing = [w for w in self.o.names if not self.take(w)]
        self._names_refusals("NAME", missing)

    def sel_for(self) -> None:
        o = self.o
        paths = _read_a_commas(o.for_paths)
        wg = os.environ.get("AXL_WHICH_GATES") or f"{self.project_dir}/scripts/which-gates.sh"
        wgb = _basename(wg)
        if not os.access(wg, os.X_OK):
            self.refuse(f"{self.who}: --for needs {wg}, which is not executable.")
        try:
            r = subprocess.run([wg, "--porcelain", "--files", *paths], stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, check=False)
            text, rc = shell.captured(r.stdout), shell.status(r.returncode)
        except OSError as e:
            text, rc = f"{wg}: {e.strerror}", 126
        lines = _lines(text)
        if rc != 0:
            self.refuse(f"{self.who}: --for: the covering-test lookup FAILED (exit {rc}).",
                        f"{_IND}That is not 'no test covers this' -- the question",
                        f"{_IND}was never answered. Its output:",
                        "\n".join(_IND21 + x for x in lines))

        def keyed(key: str) -> list[str]:
            return [x[len(key):] for x in lines if x.startswith(key)]

        missing = keyed("missing=")
        if missing:
            self.refuse(f"{self.who}: --for names path(s) that are not in the worktree:",
                        "\n".join(_IND21 + x for x in missing),
                        f"{_IND}(a typo'd path covers nothing, which would",
                        f"{_IND} otherwise read as 'no test covers this')")
        cover, vague = keyed("cover="), keyed("vague=")
        if vague:
            err(f"{self.who}: --for: CANNOT ATTRIBUTE a covering test for these",
                f"{_IND}-- the name is too common to grep for, and a list",
                f"{_IND}that broad would not be coverage:",
                *(_IND21 + x for x in vague),
                f"{_IND}Find the real consumer by grepping the SYMBOL or",
                f"{_IND}STRING you changed, and name it with --only.")
        unl = keyed(f"unlisted={o.arch} ")
        if unl:
            self.refuse(f"{self.who}: --for: {wgb} could not list the {self.make_arch} tree "
                        f"{chr(10).join(unl)}:", f"{_IND}its covering tests are unknown, not none.")
        names = keyed(f"ctest={o.arch}:")
        if not cover and not names:
            none = [] if vague else [f"{_IND}No file under test/ names any of those paths."]
            self.refuse(f"{self.who}: --for={o.for_paths} resolved to NO covering test.", *none,
                        f"{_IND}Refusing to widen to the whole suite:",
                        f"{_IND}run it deliberately if that is what you want.")
        for nm in names:
            if not nm or (kind_of(nm) is not None and not self.kind_ok(nm)):
                continue
            if not self.take_sel(nm):
                self.refuse(f"{self.who}: --for: {wgb} named {nm}, which the {self.make_arch} "
                            f"tree does not register")
        nottest = [c for c in cover if c and _ctest_name(c) not in self.tree_all]
        if not self.names:
            self.refuse(f"{self.who}: --for: covering file(s) or test(s) found, but none is a "
                        f"runnable test in this run (--arch {o.arch}{self.mode_note()}):",
                        "\n".join(_IND21 + x for x in (nottest + self.dropped or [""])),
                        f"{_IND}A lib/ helper is not a test; a *-selftest.sh runs",
                        f"{_IND}under scripts/run-selftests.sh, not here. Run those,",
                        f"{_IND}or name a real test with --only.")
        out(f"for: {len(paths)} path(s) -> {len(self.names)} covering test(s), derived by {wgb} "
            f"--porcelain:", *("    " + x for x in self.names))
        if nottest or self.dropped:
            out(f"for: {len(nottest) + len(self.dropped)} covering file(s) DROPPED -- not a test "
                f"this run has: a lib/ helper, a *-selftest.sh (scripts/run-selftests.sh runs "
                f"those), or a test this tree or run excludes{self.mode_note()}:",
                *("    " + x for x in nottest + self.dropped))
        if vague:
            out("for: and the path(s) above that could not be attributed are NOT covered by",
                f"     this run -- it is narrower than the {len(paths)} path(s) you named.")

    def sel_affected(self) -> None:
        o = self.o
        sel = os.environ.get("AXL_AFFECTED_TESTS") or f"{self.project_dir}/scripts/affected-tests.py"
        try:
            r = subprocess.run([sel, "--tree", f"{self.project_dir}/build/{self.make_arch}-debug",
                                "--arch", o.arch, "--base", o.affected_base, "--format=ctest"],
                               stdout=subprocess.PIPE, check=False)
            text, rc = shell.captured(r.stdout), shell.status(r.returncode)
        except OSError as e:
            err(f"{self.who_sh}: {sel}: {e.strerror}")
            text, rc = "", 126
        if rc != 0:
            self.refuse(f"{self.who}: --affected: the selector could not judge (exit {rc}) -- "
                        f"refusing rather than running nothing or everything")
        for c in _lines(text):
            if not c:
                continue
            if c.startswith("gate."):
                continue
            if c.startswith(("unit.", "unit-mp.")):
                if "unit" not in o.kinds:
                    continue   # verify.sh's half of the answer
            elif c.startswith(("integration.", "pytest.")):
                if not self.kind_ok(c):
                    continue
            else:
                self.refuse(f"{self.who}: --affected: the selector printed a line it does not "
                            f"speak: {c}")
            if not self.take_sel(c):
                self.refuse(f"{self.who}: --affected: the selector named {c}, which the "
                            f"{self.make_arch} tree does not register")
        if self.dropped:
            out(f"affected: {len(self.dropped)} selected test(s) this run does not include"
                f"{self.mode_note()} --", *("    " + x for x in self.dropped))
        if not self.names and self.dropped:
            self.refuse(f"{self.who}: --affected: the change reaches {len(self.dropped)} test(s), "
                        f"but none is in this run (--arch {o.arch})")
        if not self.names:
            try:
                g = subprocess.run(["git", "-C", self.project_dir, "rev-parse", "--short",
                                    o.affected_base], stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, check=False)
                short = g.stdout + (b"" if g.returncode == 0 else b"?\n")
            except OSError:
                short = b"?\n"
            out(f"{self.who}: --affected: no integration test affected (base {o.affected_base} "
                f"{shell.captured(short)})")
            self.bail(0)
        out(f"affected: {len(self.names)} test(s) reached by the change since {o.affected_base}:",
            *("    " + x for x in self.names))

    def sel_rerun(self) -> None:
        o = self.o
        log = f"{self.tree}/Testing/Temporary/LastTestsFailed.log"
        other: list[str] = []
        if Path(log).is_file():
            try:
                data = shell.dec(Path(log).read_bytes().replace(b"\0", b""))
            except OSError:
                data = ""
            # `read` drops a last line with no newline.
            for line in data.split("\n")[:-1]:
                nm = line.split(":", 1)[1] if ":" in line else line
                if not nm:
                    continue
                if ",prep," in self.tree_all.get(nm, ""):
                    continue   # a fixture comes back with the tests that require it
                k = kind_of(nm)
                if k in ("integration", "pytest") or (k == "unit" and "unit" in o.kinds):
                    if k in o.kinds and self.take(nm):
                        continue
                other.append(nm)
        if other:
            out(f"rerun-failed: {len(other)} failed test(s) are not this runner's (verify.sh's "
                f"units and gates), or no longer registered:", *("    " + x for x in other))
        if self.dropped:
            out(f"rerun-failed: {len(self.dropped)} failed test(s) this run does not include"
                f"{self.mode_note()} --", *("    " + x for x in self.dropped))
        if not self.names and self.dropped:
            self.refuse(f"{self.who}: --rerun-failed: {len(self.dropped)} failed test(s) to rerun, "
                        f"but none is in this run (--arch {o.arch})")
        if not self.names:
            out(f"{self.who}: --rerun-failed: no failed integration or pytest test to rerun in "
                f"{self.tree} ({log})")
            self.bail(0)
        out(f"rerun-failed: {len(self.names)} test(s) the last ctest run on {self.tree} failed:",
            *("    " + x for x in self.names))

    def sel_all(self) -> None:
        """No selection: the `integration` label (its bash tests and pytest
        bundles) and, with unit a kind, the unit set the registration labels
        verify:<arch> -- in registration order."""
        ks = self.o.kinds
        whole_it = "integration" in ks and "pytest" in ks
        verify_label = f",verify:{self.make_arch},"
        for nm in self.run_order:
            lab = self.runnable.get(nm)
            if lab is None:
                continue
            if ",integration," in lab and (whole_it or kind_of(nm) in ks):
                self.names.append(nm)
            elif "unit" in ks and kind_of(nm) == "unit" and verify_label in lab:
                self.names.append(nm)

    def select_names(self) -> None:
        self.load_listings()
        {"only": self.sel_only, "for": self.sel_for, "affected": self.sel_affected,
         "rerun-failed": self.sel_rerun, "names": self.sel_names}.get(self.o.sel, self.sel_all)()

    # -- the ctest call ----------------------------------------------------

    @property
    def unit_names(self) -> list[str]:
        return [n for n in self.names if kind_of(n) == "unit"]

    @property
    def tag(self) -> str:
        """What the run's own lines (the wall line, the PARTIAL banners) call
        it: `integration` -- always, for run-integration.sh -- `unit` for
        unit binaries alone, `test` for both. With nothing selected, the
        kinds asked for decide."""
        if self.shim:
            return "integration"
        units = ({kind_of(n) == "unit" for n in self.names} if self.names
                 else {k == "unit" for k in self.o.kinds})
        return "unit" if units == {True} else "integration" if units == {False} else "test"

    @property
    def unit_partial(self) -> bool:
        """Units chosen by name (NAME, --affected, --rerun-failed): not the
        whole set the ratchet and the budget judge."""
        return bool(self.unit_names) and self.o.sel != ""

    def build_argv(self, ld: str) -> tuple[list[str], list[str]]:
        o = self.o
        env = [f"AXL_IT_LOGDIR={ld}"]
        if not o.ci:
            env.append(f"AXL_IT_TIMEOUT={o.timeout}")
        if not o.cache_dir:
            if not o.ci:
                env.append("AXL_IT_CACHE=0")
        elif os.environ.get("RUN_TEST_CACHE_DIR"):
            env.append(f"AXL_IT_CACHE_DIR={o.cache_dir}")
        env.append(f"AXL_IT_POOL={o.pool}")
        if os.environ.get("RUN_NO_BUILD", "0") == "1":
            env.append("RUN_NO_BUILD=1")
        for var, key in (("RUN_INTEGRATION_DIR", "AXL_IT_DIR"), ("RUN_PROJECT_DIR", "RUN_PROJECT_DIR"),
                         ("AXL_QEMU_TMPDIR", "AXL_IT_QEMU_TMPDIR")):
            if os.environ.get(var):
                env.append(f"{key}={os.environ[var]}")
        if self.unit_names:
            # The units' ratchet judges a budget only when a front end says
            # what the run shared the box with; a partial run never writes
            # the baseline (verify --apps's two settings).
            env.append("AXL_UNIT_BUDGET_SCALE=1")
            if self.unit_partial:
                env.append("AXL_UNIT_NO_WRITE=1")
        argv = ["ctest", "--preset", "x64-ci"] if o.ci else ["ctest", "--test-dir", self.tree]
        argv += ["--tests-from-file", f"{ld}/_selected.txt", "-j", o.jobs, "--no-tests=error",
                 "--output-junit", f"{ld}/ctest-junit.xml", "--test-output-size-passed", "65536",
                 "--test-output-size-failed", "65536"]
        return env, argv

    def prep_tests(self) -> list[str]:
        return [f"{self.it_dir}/{n[len('integration.'):]}.sh" for n in self.names
                if n.startswith("integration.test-")]

    @staticmethod
    def ctest_line(argv: Sequence[str]) -> str:
        return "ctest:" + "".join(" " + quote.bash_q(x) for x in argv)

    # -- the whole run -----------------------------------------------------

    def setup(self, argv: Sequence[str]) -> None:
        self.parse(argv)
        o = self.o
        low = _ascii_lower(o.arch)
        if low in ("x64", "x86_64"):
            o.arch = "X64"
        elif low in ("aa64", "aarch64"):
            o.arch = "AARCH64"
        else:
            self.die(f"{self.who}: --arch {o.arch}: not an arch (X64 or AARCH64; x64, aa64 and "
                     f"aarch64 are accepted too)")
        if o.ci:
            if o.arch != "X64":
                self.die(f"{self.who}: --ci is CI's x64 run (the x64-ci test preset); there is",
                         f"{_IND}no aa64 CI run to stand in for. Drop --ci for AARCH64.")
            if o.timeout_set:
                self.die(f"{self.who}: --ci runs ctest --preset x64-ci, whose AXL_IT_TIMEOUT wins "
                         f"over",
                         f"{_IND}--timeout (a preset's environment overrides the caller's). Drop "
                         f"one.")
            if o.only_local:
                self.die(f"{self.who}: --ci runs no local-only test and --only-local only those; "
                         f"pick one.")
        # A -j that is no budget of 1 or more is refused (§6 R1): -j0, -jx and
        # a bare -j were the default budget, silently.
        if o.jobs_set and not _bash_int_gt0(o.jobs):
            self.die(f"{self.who}: -j '{o.jobs}': want a whole number of CPU slots, 1 or more")
        if not o.jobs_set:
            o.jobs = _cpu_slots()
        pwd = shell.bash_pwd()

        def absol(p: str) -> str:
            """_abs, through `$(...)`: trailing newlines cut."""
            return (p if not p or p.startswith("/") else f"{pwd}/{p}").rstrip("\n")

        o.logdir = absol(o.logdir)
        if o.cache_dir:
            o.cache_dir = absol(o.cache_dir)
        for var in ("RUN_TEST_CACHE_DIR", "RUN_INTEGRATION_DIR", "RUN_PROJECT_DIR",
                    "AXL_QEMU_TMPDIR"):
            if os.environ.get(var):
                os.environ[var] = absol(os.environ[var])
        if o.pool not in ("auto", "1", "off"):
            o.pool = absol(o.pool)
        checkout = os.path.normpath(f"{self.script_dir}/../..")
        self.project_dir = os.environ.get("RUN_PROJECT_DIR") or checkout
        self.it_dir = os.environ.get("RUN_INTEGRATION_DIR") or self.script_dir
        self.make_arch = "aa64" if o.arch == "AARCH64" else "x64"
        # The REAL tree, always, by its physical path: the registration names
        # the tree that way.
        self.repo = str(Path(checkout).resolve())
        self.tree = f"{self.repo}/build/{self.make_arch}-debug"
        if not treemod.use_pinned_cmake(Path(self.repo), os.environ, err):
            raise _Exit(2)
        qt = os.environ.get("AXL_QEMU_TMPDIR", "")
        if qt and not o.list_only and not o.print_ctest:
            self.tmpdir_check(qt)
        self.unset = session.inherited(os.environ)
        self.family = "axl-runlog" + ("-stub" if os.environ.get("RUN_INTEGRATION_DIR") else "")
        self.print_logdir = o.logdir or f"<a fresh {self.family}.* in $TMPDIR>"
        stub = "-stub" if os.environ.get("RUN_INTEGRATION_DIR") else ""
        self.qowner = f"{self.tree}/integration-logs{stub}/.run-owner"

    @staticmethod
    def tmpdir_check(base: str) -> None:
        """axl_test_tmpdir_check: BASE/axl-ctest.XXXXXXXX/ plus a 32-byte
        socket name must fit sun_path (107 bytes)."""
        b = base
        while b.endswith("/") and b != "/":
            b = b[:-1]
        b = b[:-1] if b.endswith("/") else b
        path = f"{b}/axl-ctest.XXXXXXXX/"
        n = len(shell.enc(path)) + 32
        if n > 107:
            err(f"ERROR: AXL_QEMU_TMPDIR is too long for a UNIX socket path: {path}<32-byte socket "
                f"name> is {n} bytes; the limit is 107 (sun_path holds 108 including the NUL).",
                f"       Shorten AXL_QEMU_TMPDIR by at least {n - 107} byte(s).")
            raise _Exit(1)

    def print_or_list(self) -> int:
        o = self.o
        self.select_names()
        if o.list_only:
            if self.names:
                out(*self.names)
            return 0
        env, argv = self.build_argv(self.print_logdir)
        if self.unset:
            out(*(f"ctest-unset: {u}" for u in self.unset))
        out(*(f"ctest-env: {e}" for e in env))
        for p in self.prep_tests():
            out(*(f"ctest-prep-tests: {x}" for x in p.split("\n")))
        if self.names:
            out(*(f"ctest-test: {n}" for n in self.names))
        if o.ci:
            out(f"ctest-check: {self.repo}/scripts/check-test-est.py", f"ctest-cwd: {self.repo}")
        out(self.ctest_line(argv))
        return 0

    def make_logdir(self) -> None:
        o = self.o
        if o.logdir:
            return
        d = shell.mktemp("-d", "-t", f"{self.family}.XXXXXXXX")
        if d is None:
            self.die(f"{self.who}: cannot make a log directory")
            return
        o.logdir = d
        self.logdir_ours = True
        rtree = str(Path(self.repo).resolve())
        session.run_mark(Path(d), rtree)
        session.run_prune(Path(d).parent, self.family, 20, 8, rtree)

    def real_run(self) -> int:
        o = self.o
        self.make_logdir()
        owner = treemod.tree_busy(Path(self.qowner))
        if owner is not None:
            self.refuse(f"{self.who}: another ctest run (pid {owner}) is using {self.tree}",
                        f"{_IND}(owner record {self.qowner}). One run per tree at a time;",
                        f"{_IND}wait for it, or use the other arch's tree.")
        try:
            os.makedirs(o.logdir, exist_ok=True)
        except OSError as e:
            err(f"mkdir: cannot create directory '{o.logdir}': {e.strerror}")
        if not session.tree_current(Path(self.tree), f"{self.make_arch}-debug", Path(self.repo),
                                    Path(o.logdir, "_configure.txt"), self.who, out, err):
            self.bail(2)
        self.select_names()
        if not self.names:
            out(f"{self.tag}: 0 passed, 0 failed ({o.arch})",
                f"{self.tag}: no test was selected -- nothing ran.")
            if self.logdir_ours:
                shutil.rmtree(o.logdir, ignore_errors=True)
            else:
                out(f"logs: {o.logdir}")
            return 0
        if o.ci:
            self.est_gate()
        env, argv = self.build_argv(o.logdir)
        full = session.child_env(os.environ, self.unset, env)
        tb = session.tree_base(Path(self.tree), full)
        if not tb.ok:
            raw = tb.raw or "<nothing>"
            self.refuse(f"{self.who}: cannot read {self.tree}'s temp-base fixture "
                        f"(integration.tmp-setup)",
                        f"{_IND}-- is the tree's integration registration broken? ctest -N -V "
                        f"says:", "\n".join(_IND21 + x for x in raw.split("\n")))
        if tb.owner != self.qowner:
            self.refuse(f"{self.who}: the registration's owner record ({tb.owner}) is not the one",
                        f"{_IND}this script checked ({self.qowner}) -- the two have drifted.")
        ld = Path(o.logdir)
        (ld / "_selected.txt").write_bytes(b"".join(shell.enc(n) + b"\n" for n in self.names))
        try:
            os.unlink(ld / "ctest-junit.xml")
        except OSError:
            pass
        for f in ("_durations.txt", "_skipped.txt", "_cached.txt"):
            (ld / f).write_bytes(b"")
        env.append("AXL_PREP_TESTS=" + "\n".join(self.prep_tests()))
        return self.run_ctest(env, argv, tb.base, tb.foreign)

    def est_gate(self) -> None:
        """--ci: CI's line is `check-test-est.py && ctest --preset x64-ci`."""
        env = dict(os.environ, AXL_EST_IT_DIR=os.environ.get("RUN_INTEGRATION_DIR", ""),
                   AXL_EST_PYTEST_DIR=os.environ.get("AXL_PYTEST_DIR", ""))
        try:
            r = subprocess.run(["python3", f"{self.repo}/scripts/check-test-est.py"], env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
            est, rc = shell.captured(r.stdout), shell.status(r.returncode)
        except OSError as e:
            est, rc = f"python3: {e.strerror}", 127
        if rc != 0:
            self.refuse(est, f"{self.who}: --ci REFUSES to start: scripts/check-test-est.py failed "
                             f"(exit {rc})")
        out(est)

    def interrupt_line(self, sig: str) -> str:
        return f"{self.who}: interrupted (SIG{sig}) -- logs: {self.o.logdir}"

    def run_ctest(self, env: list[str], argv: list[str], base: str, foreign: str) -> int:
        ld = Path(self.o.logdir)
        return self.guarded(lambda: self._run_held(env, argv, base, foreign, ld))

    def _run_held(self, env: list[str], argv: list[str], base: str, foreign: str,
                  ld: Path) -> int:
        o = self.o
        if o.ci:
            os.chdir(self.repo)
            if "PWD" in os.environ:
                os.environ["PWD"] = self.repo
        t0 = int(time.time())
        out(self.ctest_line(argv))
        self.sessions.own("run", self.qowner, base, foreign)
        self.sessions.start("run", ld / "_ctest.txt",
                            session.child_env(os.environ, self.unset, env), argv)
        done = threading.Event()
        tail = threading.Thread(target=_progress, args=(ld / "_ctest.txt", done), daemon=True)
        # Started with the trapped signals blocked, so it never takes one
        # (a thread inherits its creator's mask): delivered there, a
        # signal would run its handler only when this thread's wait for
        # ctest returned -- the run would go on until ctest ended.
        mask = signal.pthread_sigmask(signal.SIG_BLOCK, session.TRAPPED)
        try:
            tail.start()
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, mask)
        ct_rc = self.sessions.wait("run")
        done.set()
        tail.join()
        session.reap_after(ld / "ctest-junit.xml", base)
        return self.report(ct_rc, t0)

    def _report(self, mode: str, expect: Path) -> int:
        ld = Path(self.o.logdir)
        return shell.status(subprocess.run(
            ["python3", f"{self.repo}/scripts/ctest-report.py", mode, "--junit",
             str(ld / "ctest-junit.xml"), "--arch", self.o.arch, "--expect", str(expect)],
            check=False).returncode)

    def report(self, ct_rc: int, t0: int) -> int:
        o = self.o
        ld = Path(o.logdir)
        out("")
        units = self.unit_names
        tests = [n for n in self.names if kind_of(n) != "unit"]
        rep_rc = unit_rc = 0
        if not units:
            rep_rc = self._report("runner", ld / "_selected.txt")
        else:
            if tests:
                (ld / "_expect-tests.txt").write_bytes(b"".join(shell.enc(n) + b"\n" for n in tests))
                rep_rc = self._report("runner", ld / "_expect-tests.txt")
            (ld / "_expect-units.txt").write_bytes(b"".join(shell.enc(n) + b"\n" for n in units))
            if rep_rc != 2:
                unit_rc = self._report("units", ld / "_expect-units.txt")
        if rep_rc == 2 or unit_rc == 2:
            err(f"{self.who}: ctest left no report it could read (ctest exit {ct_rc}) -- see "
                f"{ld}/_ctest.txt", *("    " + x for x in _tail12(ld / "_ctest.txt")))
            return 1
        failc = 0 if rep_rc in (0, 3) and unit_rc == 0 else 1
        if ct_rc != 0:
            failc = 1
            if rep_rc == 0 and unit_rc == 0:
                out(f"{self.tag}: ctest exited {ct_rc} although every test passed -- a fixture? "
                    f"see {ld}/_ctest.txt")
        wall = int(time.time()) - t0
        work = _awk_sum(ld / "_durations.txt")
        line = f"{self.tag}: {wall}s wall, -j {o.jobs}, {work}s of test work"
        if re.fullmatch(r"-?[0-9]+", work) and int(work) > 0 and wall > 0:
            line += f" ({(int(work) + wall // 2) // wall}x packing)"
        out(line)
        nc = _count_lines(ld / "_cached.txt")
        if o.cache_dir and nc > 0:
            out(f"{self.tag}: PARTIAL -- cache: {nc} test(s) SKIPPED as unchanged since their "
                f"last green run. Inputs only; the host environment is not in the key. "
                f"--no-cache is for certifying a release; the uncached suite in CI runs on "
                f"dispatch (gh workflow run ci.yml --ref main).")
        if o.only_local:
            out(f"{self.tag}: PARTIAL -- only-local: ran the {len(self.names)} test(s) CI cannot, "
                f"SKIPPED everything CI does run. Not a pre-push gate.")
        elif o.ci:
            out(f"{self.tag}: PARTIAL -- --ci: local-only tests were SKIPPED.")
        n = len(self.names)
        if o.sel == "for":
            out(f"{self.tag}: PARTIAL -- --for: ran the {n} test(s) derived from {o.for_paths}, "
                f"not the suite.")
        elif o.sel == "affected":
            more = (f"; not in this run: {len(self.dropped)} more it reaches (named above)"
                    if self.dropped else "")
            out(f"{self.tag}: PARTIAL -- --affected: ran the {n} test(s) the change since "
                f"{o.affected_base} reaches, not the suite{more}.")
        elif o.sel == "rerun-failed":
            out(f"{self.tag}: PARTIAL -- --rerun-failed: ran the {n} test(s) the last run on "
                f"this tree failed, not the suite.")
        elif o.sel == "only":
            out(f"{self.tag}: PARTIAL -- --only: ran {n} named test(s), not the suite.")
        elif o.sel == "names":
            out(f"{self.tag}: PARTIAL -- NAME: ran {n} named test(s), not the suite.")
        if self.unit_partial:
            out(self.unit_partial_line())
        out(f"logs: {o.logdir}")
        if failc == 0 and not o.only_local and not o.ci and not o.cache_dir and not o.sel:
            out("integration: this run does not certify a release -- scripts/release-suite.sh does")
        if failc:
            return 1
        return 3 if rep_rc == 3 else 0

    def unit_partial_line(self) -> str:
        """What a partial unit run did not prove, said (verify --apps's note,
        for a run that names its units)."""
        binaries = sum(1 for n in self.tree_all if _UNIT_BINARY.match(n))
        return (f"unit: PARTIAL -- ran ONLY {' '.join(self.unit_names)}, not all {binaries} unit "
                f"binaries. The total ratchet and the wall-clock budget were NOT applied, and no "
                f"baseline was written; each binary is held only to its own floor "
                f"(.last-pass-counts).")

    def main(self, argv: Sequence[str]) -> int:
        self.setup(argv)
        if self.o.list_only or self.o.print_ctest:
            return self.print_or_list()
        return self.real_run()


# The trapped signals ignored when the process started (they cannot be
# trapped, bash's rule), and the signal mask it started with -- what a
# foreground child gets back (entry()).
IGNORED_AT_ENTRY: set[signal.Signals] = set()
# Plain ints: pthread_sigmask reports a signal with no signal.Signals member
# (a real-time one a caller blocked) as an int, and takes ints back.
ENTRY_MASK: set[int] = set()
_SIGNAME = {signal.SIGHUP: "HUP", signal.SIGINT: "INT", signal.SIGTERM: "TERM"}
_SIGCODE = {"HUP": 129, "INT": 130, "TERM": 143}
# The caller's LC_COLLATE is C (or POSIX, or unusable): ranges by byte.
_collate_is_c = True


def _progress(path: Path, done: threading.Event) -> None:
    """`tail -n +1 --pid=CTEST -F OUT | grep --line-buffered -E '^ *[0-9]+/[0-9]+ Test +#'`:
    ctest's own `N/M Test #k: ...` lines, as it reports each test done."""
    pos, buf = 0, b""

    def drain() -> None:
        nonlocal pos, buf
        try:
            with open(path, "rb") as f:
                f.seek(pos)
                chunk = f.read()
        except OSError:
            return
        pos += len(chunk)
        buf += chunk
        *lines, buf = buf.split(b"\n")
        hits = [x + b"\n" for x in lines if _PROGRESS.match(x)]
        if hits:
            _write(1, b"".join(hits))

    while not done.wait(0.2):
        drain()
    drain()
    if buf and _PROGRESS.match(buf):
        _write(1, buf + b"\n")


def _tail12(path: Path) -> list[str]:
    """`tail -12 FILE`."""
    try:
        data = path.read_bytes()
    except OSError:
        return []
    lines = data.split(b"\n")
    if data.endswith(b"\n"):
        lines.pop()
    return [shell.dec(x) for x in lines[-12:]] if data else []


def _awk_sum(path: Path) -> str:
    """`awk '{ s += $1 } END { print s + 0 }' FILE 2>/dev/null || echo 0`."""
    try:
        text = shell.dec(path.read_bytes())
    except OSError:
        return "0"
    s = 0.0
    for line in text.split("\n"):
        f = line.split()
        if f:
            m = re.match(r"[ \t]*[-+]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][-+]?[0-9]+)?", f[0])
            if m:
                s += float(m.group(0))
    if s.is_integer() and abs(s) < 2**53:
        return str(int(s))
    return f"{s:.6g}"


def _count_lines(path: Path) -> int:
    """`wc -l < FILE`: its newlines."""
    try:
        return path.read_bytes().count(b"\n")
    except OSError:
        return 0


def foreground_mask() -> None:
    """A foreground child's preexec: the signal mask the process STARTED
    with, as bash's children had it -- not the trapped signals a deferred
    command blocks around it, nor an empty one."""
    signal.pthread_sigmask(signal.SIG_SETMASK, ENTRY_MASK)


def release_traps() -> None:
    """A front end's last step: the trapped signals back to their default
    action, so one landing after main returned ends the process by the signal
    (128+N to its caller) -- the shell's own death at that point -- and never
    raises into a traceback. Blocked across the switch: one already pending
    is delivered to the default action, not to a handler. A signal ignored
    at entry stays ignored."""
    signal.pthread_sigmask(signal.SIG_BLOCK, session.TRAPPED)
    for sig in session.TRAPPED:
        if sig not in IGNORED_AT_ENTRY:
            signal.signal(sig, signal.SIG_DFL)
    signal.pthread_sigmask(signal.SIG_SETMASK, ENTRY_MASK)


def entry() -> None:
    """What every front end does first, as the shell had it: the signals
    ignored at entry recorded (they cannot be trapped); a Ctrl-C before ctest
    runs ending the process by the signal, as it ended the shell, and a closed
    stdout by SIGPIPE; and the caller's LC_COLLATE read, for bash's ranges.
    The signal mask the process started with is kept (ENTRY_MASK)."""
    ENTRY_MASK.clear()
    ENTRY_MASK.update(int(s) for s in signal.pthread_sigmask(signal.SIG_BLOCK, set()))
    for sig in session.TRAPPED:
        if signal.getsignal(sig) == signal.SIG_IGN:
            IGNORED_AT_ENTRY.add(sig)
    if signal.getsignal(signal.SIGINT) is signal.default_int_handler:
        signal.signal(signal.SIGINT, signal.SIG_DFL)
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    global _collate_is_c
    try:
        _collate_is_c = locale.setlocale(locale.LC_COLLATE, "") in ("C", "POSIX")
    except locale.Error:
        _collate_is_c = True


def main(argv: Sequence[str], root: str = shell.REAL_ROOT) -> int:
    """`axltest test ARGS` in the checkout @root (logical); run-integration.sh
    when the shim's marker (AXL_TEST_AS_RUN_INTEGRATION) is set -- removed
    before anything runs, and REFUSED when the directory it names is not the
    test/integration of a checkout of this command (only the shim sets it)."""
    entry()
    marker = os.environ.pop(AS_RUN_INTEGRATION, None)
    if marker is not None:
        if not shell.is_checkout(os.path.normpath(f"{marker}/../..")):
            err(f"axltest: {AS_RUN_INTEGRATION}={marker} is not the test/integration of a "
                f"checkout of this axltest -- it is run-integration.sh's to set; refusing")
            return 2
        r = _Runner("run-integration", marker)
    else:
        r = _Runner("axltest", f"{root}/test/integration")
    try:
        return r.main(argv)
    except _Exit as e:
        return e.code
    except _Interrupted:
        # The handlers outlive the run: a first signal after it returned,
        # before the exit, holds nothing -- its exit code, as bash's trap.
        return r._interrupted()   # pyright: ignore[reportPrivateUsage]
