"""plugin.py -- the pytest plugin: requirements as markers, the leased guest
as a fixture, CTest's verdict conventions, and the run's records.

MARKERS (validated: pytest.ini sets `strict = true`, so a misspelt marker is
a collection error, and every value is checked here -- an unknown module,
class or arch is a usage error naming the test):
  module(NAME)       the group the test belongs to: a src/ directory (data,
                     loop, ipmi, ...), `tools`, or `harness` (the framework's
                     own tests). CTest label module:NAME. In THIS tree it is the
                     test file's directory (test/<module>/..., layout.module_of)
                     and the marker is refused -- it could only disagree; a
                     test elsewhere (a stub pytest root) states it.
  guest(CLASS)       the pool class (test/pool/classes.toml) the `guest`
                     fixture leases. Label guest:CLASS.
  arch(A, ...)       x64 and/or aa64 (default both); a test whose arch is not
                     the run's (--axl-arch) is deselected. Label arch:<x64|aa64|both>.
  local_only         not for CI's x64-ci preset. Label local-only.
  needs(TOOL, ...)   host tools the test runs; one missing SKIPs it. Labels needs:TOOL.
  builds(GOAL, ...)  scripts/axl-build.sh goals the test needs built; built
                     once per session (under CTest, once per run: pytest.prep).
  sdk                the test reads the STAGED SDK (scripts/sdk-prefix.sh: its
                     axl-cc, libaxl.a, headers); the run restages it first --
                     install.sh --arch all --cpp, after the builds (under CTest,
                     once per run: pytest.prep.sdk) -- or it would grade the
                     previous build's library after a src/ edit.
  labels(L, ...)     extra CTest labels (case_params gives a row's own).
  est(SECONDS)       the test's expected seconds (CTest COST before ctest has
                     measured it).

FIXTURES:
  guest      the leased Guest (axltest.guest), of the class the test's
             closest guest() marker names. Its lease is per test by default;
             with --axl-bundle it is per FILE and CLASS (one lease per class
             for every test in the file -- a full run's cheap form). A shared
             lease is restored first after a test on it failed, and for a
             retry (Leases).
  axl_tree   the checkout (Path).
  axl_build  the arch's build tree (scripts/axl-build.sh --print-prefix).
  axl_arch   the run's arch, X64 or AARCH64 (a firmware-specific expectation).
  axl_sdk    the STAGED SDK compiling for the run's arch (axltest.sdk.Sdk), for
             an sdk() test; it refuses a stage whose headers are not the tree's
             or that has no compiler, naming the restage.

VERDICTS: pytest's own exit codes, except that a session whose every
selected test SKIPPED exits 77 (CTest's SKIP_RETURN_CODE): a selection that
ran nothing is never green -- and one that matched nothing is pytest's 5, a
failure. A test that calls axltest.unjudged(why) ran but reached no verdict
(a timing bound missed while the host starved its guest, say): it is a skip
whose reason starts `UNJUDGED: `, RETRIED like a failure, and a session with
one and no failure exits 77 too -- not red, not green (lib/run-one.sh's
rule). A judged FAIL stands over a retry that only skipped or UNJUDGED.

RESULT LINES: at session end, one line per CTest test the session ran --
each test (`pytest.<node id>`), or bundled each file (`pytest.<file>`) --
the line scripts/ctest-report.py reads, as lib/run-one.sh prints a script's:
  `  <ctest-name> PASS|FAIL|SKIP|UNJUDGED|CACHED <n>s[ (<note>)]`
a FAIL followed by its failure report's last 25 lines, indented four.

NO POOL IS A FAILURE, never a skip: a guest test has no booted fallback, so
a run that cannot lease would otherwise report nothing tested as "skipped".
The pool is --axl-pool, else AXL_PYTEST_POOL_SOCK (CTest's; set and EMPTY
means the run turned the pool off, AXL_PYTEST_POOL_OFF saying who), else the
user's service socket. Turned off, no service, a lease refused (class or arch
not served, no guest in time) or the service gone: the test FAILS with the
reason and what to do (POOL_HINT). The one exception: with
AXL_PYTEST_HOSTED_RUNNER=1 (ci.yml's GitHub-hosted path sets it, and nothing
else does), NO SERVICE answering SKIPS a guest test with HOSTED_SKIP's
reason; a host-only test still runs.

--axl-retry N re-runs a failed test up to N more times (the CTest
registration passes 1, as run-one.sh --retry). The final attempt's reports
are the verdict; an earlier failure is written to the test's log.

RECORDS: with --axl-logdir (CTest's: the run's log directory), each CTest
test's log holds the TIMING lines lib/timing-report.py reads (scripts/
axl-common.sh "Wall-time accounting"): `axltest lease: leased/released`,
`TIMING: guest kind=pooled`, `TIMING: runner`. After an uninterrupted run
(scripts/observed-images.py record, as lib/run-one.sh does for a script):
every test that passed records what its LEASE had staged when it ended, as
pytest/pytest.<node id with / as .> -- a bundled test is credited with what
earlier tests on its lease staged, the safe direction -- and every file whose
selected tests all passed and that ran whole records the images its leases
staged, as pytest.<path with / as .>.

THE SKIP CACHE (axltest.cache documents the key): a CTest test -- each test,
or bundled each file -- whose inputs are identical to its last green run's is
not run: it prints `  <name> CACHED 0s (inputs identical to its last green
run: <evidence>)` and is appended to the log directory's _cached.txt. On under
CTest (AXL_PYTEST_CACHE, the bash cache's directory; set and EMPTY when the
run turned it off), off for a bare pytest unless --axl-cache asks (Q4).
Decided after collection and the build, before any lease; a key is committed
only after a green run of an uninterrupted session and deleted on any other
outcome. A session whose every test was cached exits 0.

--axl-emit-ctest FILE (with --collect-only) writes the CTest registration
(axltest.ctest).
"""
from __future__ import annotations

import fcntl
import functools
import hashlib
import importlib.util
import os
import resource
import shutil
import signal
import subprocess
import tempfile
import time
import tomllib
from collections.abc import Generator, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import FrameType, ModuleType
from typing import Literal, NoReturn, cast

import pytest
from _pytest.nodes import Node
from _pytest.reports import TestReport
from _pytest.runner import runtestprotocol

from poolclient import classes
from poolclient.classes import CLASSES_FILE
from poolclient.defaults import default_socket

from poolclient.client import PoolClient, PoolError

from axltest import cache
from axltest.guest import LEASE_AGENT, UNOBSERVABLE, Guest, PoolMiss, TransportFactory
from axltest.run import GuestError
from axltest.runner.select import layout
from axltest.sdk import Sdk
from axltest.transport import transport_for

TREE = Path(__file__).resolve().parents[2]
PY_DIR = Path(__file__).resolve().parents[1]
ARCHES = {"x64": "X64", "aa64": "AARCH64"}
EXTRA_MODULES = ("tools", "harness")
SKIP_ALL_EXIT = 77
UNJUDGED_PREFIX = "UNJUDGED: "          # a skip with this reason is no verdict (unjudged())
EXCERPT_LINES = 25
POOL_ENV = "AXL_PYTEST_POOL_SOCK"      # set by CTest; set and EMPTY: this run has no pool
PREBUILT_ENV = "AXL_PYTEST_PREBUILT"   # 1: CTest's pytest.prep built every builds() goal
# What restages the SDK for an sdk() test: the bash prep's own command
# (lib/suite-prep.sh), run rather than imitated. A module constant, so the
# harness's own test can stand in for it.
STAGE_SDK = [str(Path(__file__).resolve().parents[2] / "scripts" / "install.sh"),
             "--arch", "all", "--cpp"]
LOGDIR_ENV = "AXL_PYTEST_LOGDIR"
POOL_OFF_ENV = "AXL_PYTEST_POOL_OFF"
# Set to 1 by ci.yml on a GitHub-hosted runner ONLY: there, a pool service
# that is not there SKIPS a guest test (77) instead of failing it, until the
# booted fallback exists. A pool turned off, a refused lease, a self-hosted
# runner or a developer's box: still a FAILURE.
HOSTED_ENV = "AXL_PYTEST_HOSTED_RUNNER"
# The pool's code identity, as the registration asked it (cmake/AxlPytest.cmake):
# set and EMPTY when the service gave none. Every lease is held to it.
CODE_ENV = "AXL_POOL_CODE_ID"
HOSTED_SKIP = ("pytest guest tests skipped: a GitHub-hosted runner has no pool and the booted "
               "fallback is not built yet (docs/AXL-Pytest-Test-Framework-Design.md phase 3)")   # with POOL_ENV empty: who turned the pool off
POOL_HINT = ("Check it with `axlvmpool status` and start it with "
             "`systemctl --user start axlvmpool.socket`, or name another pool with --axl-pool "
             "or AXL_PYTEST_POOL_SOCK.")

# The channel each lease's guest is driven over, chosen from its environment.
# A module attribute, read at each lease, so the framework's own tests can
# put a stand-in transport under a whole inner session.
TRANSPORT_FACTORY: TransportFactory = transport_for

MARKERS = {
    "module": "module(NAME): the test's group -- a src/ directory, tools, or harness",
    "guest": "guest(CLASS): the pool class the guest fixture leases",
    "arch": "arch(A, ...): x64 and/or aa64 (default both)",
    "local_only": "local_only: not for CI's x64-ci preset",
    "needs": "needs(TOOL, ...): host tools the test runs",
    "builds": "builds(GOAL, ...): scripts/axl-build.sh goals the test needs",
    "sdk": "sdk: the test reads the staged SDK; the run restages it first",
    "labels": "labels(L, ...): extra CTest labels",
    "est": "est(SECONDS): expected seconds (CTest COST)",
}


@dataclass
class Attempt:
    """One run of a test's protocol: its reports and what they come to."""

    word: str                  # PASS FAIL SKIP UNJUDGED
    why: str                   # a SKIP's or UNJUDGED's reason ("" otherwise)
    reports: list[TestReport]
    secs: float


@dataclass
class Verdict:
    """A test's verdict over its attempts (verdict()), for its result line."""

    nodeid: str
    word: str                  # PASS FAIL SKIP UNJUDGED
    note: str                  # what the line says in parentheses ("" for none)
    secs: float                # every attempt's
    excerpt: list[str]         # a FAIL's report, its last EXCERPT_LINES lines
    why: str = ""              # a SKIP's or UNJUDGED's reason


@dataclass
class RunState:
    """The session's state (config.stash)."""

    arch: str
    logdir: Path | None
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    failed_files: set[str] = field(default_factory=lambda: cast("set[str]", set()))
    passed_files: set[str] = field(default_factory=lambda: cast("set[str]", set()))
    images: dict[str, set[tuple[str, str]]] = field(
        default_factory=lambda: cast("dict[str, set[tuple[str, str]]]", {}))
    build_dir: Path | None = None
    # Files this run did not run whole (a -k, -m, --axl-label or node-id
    # selection): their observed images are a subset, never recorded.
    partial_files: set[str] = field(default_factory=lambda: cast("set[str]", set()))
    arch_dropped: set[str] = field(default_factory=lambda: cast("set[str]", set()))
    paths: dict[str, Path] = field(default_factory=lambda: cast("dict[str, Path]", {}))
    # Per file: the tests this session selected, and how many of them passed.
    # A file is green only when the two agree, and nothing interrupted the run.
    selected: dict[str, int] = field(default_factory=lambda: cast("dict[str, int]", {}))
    passed_n: dict[str, int] = field(default_factory=lambda: cast("dict[str, int]", {}))
    old_signals: dict[int, object] = field(default_factory=lambda: cast("dict[int, object]", {}))
    unjudged: int = 0
    # Per node: what its leases had staged when it ended (the guest fixture),
    # and, for each node whose verdict is a clean PASS, its file and the CTest
    # test whose log says what was recorded.
    node_images: dict[str, set[tuple[str, str]]] = field(
        default_factory=lambda: cast("dict[str, set[tuple[str, str]]]", {}))
    green_nodes: dict[str, tuple[Path, str]] = field(
        default_factory=lambda: cast("dict[str, tuple[Path, str]]", {}))
    # Per CTest test (the test, or bundled its file), in run order: the
    # verdict of each of its tests -- the result lines.
    results: dict[str, list[Verdict]] = field(
        default_factory=lambda: cast("dict[str, list[Verdict]]", {}))
    # The CTest test a TERM or Ctrl-C stopped mid-run: (its name, what stopped
    # it, its seconds so far).
    stopped: tuple[str, str, float] | None = None
    # THE CODE PIN (docs/AXL-Test-Phase2-Design.md §4.4): the code this run's
    # cache decisions are made against -- the registration's AXL_POOL_CODE_ID
    # when it set one, else the first lease's; None until then. Per node that
    # held a lease reporting other code (or there was none to pin to): why it
    # must never be committed to the skip cache. Its verdict stands (Q1).
    decision_code: str | None = None
    uncached: dict[str, str] = field(default_factory=lambda: cast("dict[str, str]", {}))
    # THE SKIP CACHE (axltest.cache; docs/AXL-Test-Phase2-Design.md §4.3): its
    # directory (None: off), what the session observes, the decision's
    # context, the CTest tests that ran (by name) and those found cached
    # (name, the evidence of their last green run), and per node what its
    # leases were given and which classes they were.
    cache_dir: Path | None = None
    observer: cache.Observer | None = None
    ctx: cache.Context | None = None
    units: dict[str, cache.Unit] = field(default_factory=lambda: cast("dict[str, cache.Unit]", {}))
    cached: list[tuple[str, str]] = field(default_factory=lambda: cast("list[tuple[str, str]]", []))
    node_inputs: dict[str, set[tuple[str, str, str]]] = field(
        default_factory=lambda: cast("dict[str, set[tuple[str, str, str]]]", {}))
    node_classes: dict[str, set[str]] = field(default_factory=lambda: cast("dict[str, set[str]]", {}))


RUN_KEY = pytest.StashKey[RunState]()
ATTEMPT_KEY = pytest.StashKey[int]()
LEASE_KEY = pytest.StashKey[tuple["Leases", str]]()   # the test's lease holder and class
CALL_RC_KEY = pytest.StashKey[str]()   # the test's own outcome, for its guest's TIMING line


def pytest_addoption(parser: pytest.Parser) -> None:
    g = parser.getgroup("axltest")
    g.addoption("--axl-arch", default=os.environ.get("AXL_ONE_ARCH", "X64"),
                choices=["X64", "AARCH64"], help="the guest arch (default X64)")
    g.addoption("--axl-bundle", action="store_true",
                help="one lease per FILE instead of per test (a full run's form)")
    g.addoption("--axl-pool", default=None, help="the pool service's socket")
    g.addoption("--axl-retry", type=int, default=0, help="re-run a failed test up to N times")
    g.addoption("--axl-logdir", default=os.environ.get(LOGDIR_ENV) or None,
                help="write each CTest test's log (its TIMING lines, an earlier attempt's failure) here")
    g.addoption("--axl-label", action="append", default=[], metavar="LABEL",
                help="only tests with this CTest label (module:tools, tool:grep); repeat: all of them")
    g.addoption("--axl-no-build", action="store_true", help="do not build the builds() goals")
    g.addoption("--axl-emit-ctest", default=None, help="with --collect-only: write the CTest registration")
    g.addoption("--axl-cache", action="store_true",
                help="skip a test whose inputs are identical to its last green run's (on under CTest)")


def pytest_configure(config: pytest.Config) -> None:
    for line in MARKERS.values():
        config.addinivalue_line("markers", line)
    logdir = cast("str | None", config.getoption("axl_logdir"))
    st = RunState(arch=cast("str", config.getoption("axl_arch")), logdir=Path(logdir) if logdir else None)
    config.stash[RUN_KEY] = st
    if st.logdir is not None:
        st.logdir.mkdir(parents=True, exist_ok=True)
    st.cache_dir = cache_dir(config)
    if st.cache_dir is not None and not config.option.collectonly:
        st.observer = cache.observe([st.cache_dir, observed_store(),
                                     *([st.logdir] if st.logdir is not None else [])])
    # A TERM (CTest's backstop, TIMEOUT_SIGNAL_NAME) or HUP ends the run as a
    # Ctrl-C does: pytest then tears every fixture down, so the lease goes
    # back. (A KILL cannot be caught; the service takes a lease back when its
    # connection closes -- service.py "LEASES ARE BOUND TO THEIR CONNECTION".)
    if not config.option.collectonly:
        for s in (signal.SIGTERM, signal.SIGHUP):
            try:
                st.old_signals[s] = signal.signal(s, _interrupt)
            except ValueError:
                pass                # not the main thread (an in-process pytester run)


def pytest_unconfigure(config: pytest.Config) -> None:
    st = config.stash.get(RUN_KEY, None)
    if st is None:
        return
    for s, h in st.old_signals.items():
        signal.signal(s, cast("signal.Handlers", h))
    if st.observer is not None:
        cache.stop(st.observer)


def cache_dir(config: pytest.Config) -> Path | None:
    """The skip cache's directory, or None when it is off: CTest's
    AXL_PYTEST_CACHE (set and EMPTY: the run turned it off), else, for a
    bare pytest, the tree's when --axl-cache asks for it (Q4: off by hand)."""
    if cache.CACHE_ENV in os.environ:
        v = os.environ[cache.CACHE_ENV]
        return Path(v) if v else None
    return cache.DEFAULT_DIR if config.getoption("axl_cache") else None


def observed_store() -> Path:
    return Path(os.environ.get("AXL_TEST_OBSERVED", str(TREE / "test" / "integration" / ".test-observed")))


def _interrupt(signum: int, _frame: FrameType | None) -> None:
    raise KeyboardInterrupt(f"signal {signal.Signals(signum).name}")


def mark_stopped(st: RunState, what: str) -> None:
    """An interrupted session whose stop landed outside a test's protocol
    (between tests, while reports were logged): the CTest test it was running
    -- the last with a verdict -- is the one stopped, so its line does not
    read PASS under pytest's exit 2. A stop inside a test is already marked."""
    if st.stopped is None and st.results:
        name, vs = next(reversed(st.results.items()))
        st.stopped = (name, what, sum(v.secs for v in vs))


# ---------------------------------------------------------------------------
# Requirements: validated at collection.
# ---------------------------------------------------------------------------

@functools.cache
def modules() -> list[str]:
    """The groups a test may name: every src/ directory, plus EXTRA_MODULES."""
    src = TREE / "src"
    return sorted([p.name for p in src.iterdir() if p.is_dir()] + list(EXTRA_MODULES))


VM_CLASSES_FILE = Path("axlvmpool.toml")


def known_classes(tree: Path) -> dict[str, tuple[str, ...]]:
    """Every class a test may lease, with its arches: classes.toml's, and
    the ones only axlvmpool.toml adds (it includes classes.toml; the
    off-network sshd boots), each with its arches or its parent's -- the
    classes discover.sh's lint accepts."""
    cs = classes.load(tree / CLASSES_FILE)
    out = {n: cs.get(n).arches for n in cs.names()}
    vm = tree / VM_CLASSES_FILE
    if not vm.is_file():
        return out
    raw = cast("dict[str, dict[str, object]]", tomllib.loads(vm.read_text()).get("class", {}))

    def arches(name: str, chain: tuple[str, ...]) -> tuple[str, ...]:
        # classes.py's rule: its own arches, else its parent's, else all.
        if name in out:
            return out[name]
        if name in chain:
            cycle = [*chain[chain.index(name):], name]
            raise ValueError(f"{vm}: classes extend in a cycle: {' -> '.join(cycle)}")
        if name not in raw:
            raise ValueError(f"{vm}: class `{chain[-1]}` extends `{name}`, which neither it nor "
                             f"{CLASSES_FILE} defines")
        body = raw[name]
        if "arches" in body:
            own = tuple(str(a) for a in cast("list[object]", body["arches"]))
            bad = [a for a in own if a not in classes.ARCHES]
            if bad:
                raise ValueError(f"{vm}: class `{name}`: unknown arch `{bad[0]}`")
            return own
        if "extends" not in body:
            return tuple(classes.ARCHES)
        return arches(str(body["extends"]), (*chain, name))

    for name in raw:
        out[name] = arches(name, ())
    return out


def _tree_rel(item: pytest.Item) -> str | None:
    """@item's file relative to this tree's pytest root (PY_DIR), or None for
    a file elsewhere (a stub root, a pytester file)."""
    p = Path(item.path)
    return p.relative_to(PY_DIR).as_posix() if p.is_relative_to(PY_DIR) else None


def item_module(item: pytest.Item) -> str:
    """@item's module (layout.module_errors: its directory in this tree, its
    marker elsewhere); "" when it has none, which collection refuses."""
    return layout.module_errors(_tree_rel(item), marker_args(item, "module"), modules())[0] or ""


def marker_args(item: pytest.Item, name: str) -> tuple[object, ...]:
    """The closest @name marker's arguments (a test's own over its file's)."""
    m = item.get_closest_marker(name)
    return tuple(m.args) if m is not None else ()


def item_arches(item: pytest.Item) -> tuple[str, ...]:
    args = marker_args(item, "arch")
    return tuple(str(a) for a in args) if args else ("x64", "aa64")


def arch_label(arches: Iterable[str]) -> str:
    a = set(arches)
    return "both" if a == {"x64", "aa64"} else next(iter(sorted(a)))


def requirement_errors(item: pytest.Item, known_modules: list[str],
                       known_classes: dict[str, tuple[str, ...]]) -> list[str]:
    """Every requirement @item states wrongly, as sentences."""
    why = layout.module_errors(_tree_rel(item), marker_args(item, "module"), known_modules)[1]
    for a in item_arches(item):
        if a not in ARCHES:
            why.append(f"arch {a!r} is not x64 or aa64")
    g = marker_args(item, "guest")
    if item.get_closest_marker("guest") is not None:
        if len(g) != 1 or not isinstance(g[0], str):
            why.append("guest() takes one class name")
        elif g[0] not in known_classes:
            why.append(f"guest class {g[0]!r} is not in {CLASSES_FILE}")
        else:
            for a in item_arches(item):
                if a in ARCHES and ARCHES[a] not in known_classes[g[0]]:
                    why.append(f"guest class {g[0]!r} does not serve {ARCHES[a]}")
    elif "guest" in getattr(item, "fixturenames", ()):
        why.append("uses the guest fixture but has no guest(CLASS) marker")
    est = marker_args(item, "est")
    if item.get_closest_marker("est") is not None and (
            len(est) != 1 or not isinstance(est[0], int) or isinstance(est[0], bool) or est[0] < 1):
        why.append("est() takes one whole number of seconds")
    if item.get_closest_marker("sdk") is not None and marker_args(item, "sdk"):
        why.append("sdk takes no arguments")
    for name in ("needs", "builds", "labels"):
        for v in marker_args(item, name):
            if not isinstance(v, str) or not v or ";" in v:
                why.append(f"{name}() value {v!r} must be a non-empty string without ';'")
    return why


def pytest_collection_modifyitems(session: pytest.Session, config: pytest.Config,
                                  items: list[pytest.Item]) -> None:
    st = config.stash[RUN_KEY]
    known = modules()
    try:
        known_cls = known_classes(TREE)
    except (OSError, classes.ClassError, ValueError) as e:
        raise pytest.UsageError(f"axltest: cannot read the pool classes: {e}") from None
    errors = [f"{it.nodeid}: {w}" for it in items for w in requirement_errors(it, known, known_cls)]
    if errors:
        raise pytest.UsageError("axltest: requirements stated wrongly:\n  " + "\n  ".join(errors))
    want = next(k for k, v in ARCHES.items() if v == st.arch)
    keep = [it for it in items if want in item_arches(it)]
    drop = [it for it in items if want not in item_arches(it)]
    # Not for this arch: the file is still run whole, for this arch.
    st.arch_dropped.update(it.nodeid for it in drop)
    want_labels = set(cast("list[str]", config.getoption("axl_label")))
    if want_labels:
        from axltest.ctest import case_labels   # the registration's own labels
        unlabelled = [it for it in keep if not want_labels <= set(case_labels(it))]
        keep = [it for it in keep if it not in unlabelled]
        drop += unlabelled
    if drop:
        config.hook.pytest_deselected(items=drop)
        items[:] = keep


def pytest_deselected(items: Sequence[pytest.Item]) -> None:
    for it in items:
        st = it.config.stash[RUN_KEY]
        if it.nodeid not in st.arch_dropped:
            st.partial_files.add(rel_file(it.path))


def pytest_collection_finish(session: pytest.Session) -> None:
    config = session.config
    st = config.stash[RUN_KEY]
    # A node id on the command line runs part of its file.
    named = {Path(a.split("::", 1)[0]).resolve() for a in config.args if "::" in a}
    st.partial_files.update(rel_file(it.path) for it in session.items if it.path in named)
    for it in session.items:
        f = rel_file(it.path)
        st.selected[f] = st.selected.get(f, 0) + 1
    out = cast("str | None", config.getoption("axl_emit_ctest"))
    if out is not None:
        from axltest.ctest import EmitError, emit   # only a registration needs it
        try:
            text = emit(session.items, PY_DIR, config.stash[RUN_KEY].arch)
        except EmitError as e:
            raise pytest.UsageError(f"axltest: {e}") from None
        Path(out).write_text(text, encoding="utf-8")
        return
    if config.option.collectonly:
        return
    if not config.getoption("axl_no_build") and os.environ.get(PREBUILT_ENV) != "1":
        goals = sorted({str(g) for it in session.items for g in marker_args(it, "builds")})
        if goals:
            _build(config, goals)
        if any(it.get_closest_marker("sdk") is not None for it in session.items):
            _stage_sdk()
    # After the build: the key hashes what this run will stage.
    if config.stash[RUN_KEY].cache_dir is not None:
        _decide(session)


def _stage_sdk() -> None:
    p = subprocess.run(STAGE_SDK, capture_output=True, text=True, check=False)
    if p.returncode != 0:
        tail = "\n".join((p.stdout + p.stderr).splitlines()[-15:])
        raise pytest.UsageError(f"axltest: restaging the SDK ({' '.join(STAGE_SDK)}) failed "
                                f"(exit {p.returncode}):\n{tail}")


# ---------------------------------------------------------------------------
# The skip cache (axltest.cache): decided after collection and the build,
# before any lease; committed at the end of an uninterrupted session.
# ---------------------------------------------------------------------------

def _units(session: pytest.Session) -> dict[str, cache.Unit]:
    """The CTest tests the selected items make: each test, or bundled each file."""
    bundled = bool(session.config.getoption("axl_bundle"))
    out: dict[str, cache.Unit] = {}
    for it in session.items:
        name = ctest_name(rel_file(it.path)) if bundled else ctest_name(it.nodeid)
        mode = "pool" if it.get_closest_marker("guest") is not None else "host"
        u = out.setdefault(name, cache.Unit(name, [], it.path, mode))
        u.nodeids.append(it.nodeid)
        if mode == "pool":
            u.mode = "pool"
    return out


def _pool_context(config: pytest.Config, ctx: cache.Context) -> None:
    """The pool half of the decision's context: the code (the registration's,
    else the service's) and the agent for the arch, from ONE hello. No
    answer leaves them None: every pooled test then has no key, and runs."""
    st = config.stash[RUN_KEY]
    sock = pool_socket(config)
    hello_code: str | None = None
    if sock is not None:
        try:
            with cache.quiet(), PoolClient(sock, timeout=5.0) as pc:
                hello_code = pc.code
                ctx.agent = str(pc.agents.get(st.arch, {}).get("sha256", "")) or None
                # The machine each class is NOW (`class-keys`): a firmware
                # installed on the host is in no class argument. Unanswered
                # (an older service) leaves None: every pooled test runs.
                try:
                    ctx.class_keys = pc.class_keys(TREE, st.arch, LEASE_AGENT)
                except (OSError, PoolError, ValueError):
                    ctx.class_keys = None
        except (OSError, PoolError, ValueError):
            pass
    # The key names the code the service runs NOW (none answering: no key),
    # never the registration's: a pool restarted on other code since ctest
    # asked misses, as §4.4 says. The leases are held to the registration's
    # (st.decision_code), so a run on other code is uncached.
    ctx.code = hello_code
    if st.decision_code is None and CODE_ENV in os.environ:
        st.decision_code = os.environ[CODE_ENV]
    elif st.decision_code is None and ctx.code is not None:
        st.decision_code = ctx.code      # every lease is held to the code the key names


def _decide(session: pytest.Session) -> None:
    config = session.config
    st = config.stash[RUN_KEY]
    assert st.cache_dir is not None
    units = _units(session)
    ctx = cache.Context(arch=st.arch, rootdir=Path(config.rootpath), inifile=config.inipath,
                        env=cache.environment(config),
                        args=cache.run_options(config.option))
    if any(u.mode == "pool" for u in units.values()):
        _pool_context(config, ctx)
    st.ctx = ctx
    hit: set[str] = set()
    obs = st.observer
    imported = set(cache.imports(obs.roots, obs.excluded)) if obs is not None else set[str]()
    # The session's other test files (and their conftests) are imported by
    # collection, not by the unit: a wider run is not a new import for it.
    collected = {p for x in units.values() for p in cache.keyed_elsewhere(x, ctx)}
    for u in units.values():
        fresh, why = cache.fresh(st.cache_dir, u, ctx, imported - collected)
        if fresh:
            st.cached.append((u.name, why))
            hit.update(u.nodeids)
        else:
            st.units[u.name] = u
            if why != "no key":
                _log(config, u.name, f"axltest: cache: runs: {why}")
    if st.logdir is not None and st.cached:
        with cache.quiet(), (st.logdir / "_cached.txt").open("a", encoding="utf-8") as f:
            f.writelines(f"{name}\n" for name, _ev in st.cached)
    if hit:
        gone = [it for it in session.items if it.nodeid in hit]
        session.items[:] = [it for it in session.items if it.nodeid not in hit]
        config.hook.pytest_deselected(items=gone)


def _record(st: RunState, u: cache.Unit) -> tuple[cache.Record, str]:
    """What @u's run observed, as the key file records it, and why it cannot
    stand for what the run used ("" when it can)."""
    obs = st.observer
    assert obs is not None
    why = next(iter(obs.uncacheable), "")
    why = why or next((st.uncached[n] for n in u.nodeids if n in st.uncached), "")
    why = why or cache.unchanged({**obs.opened, **obs.spawned})
    why = why or cache.unchanged_listings(obs.listed)
    # Every other file the key hashes is refused at the commit when it
    # changed after the session began (cache.changed_since).
    imports = cache.imports(obs.roots, obs.excluded)
    assert st.ctx is not None
    elsewhere = cache.keyed_elsewhere(u, st.ctx)
    staged: dict[str, set[str]] = {}
    puts: set[str] = set()
    for n in u.nodeids:
        for kind, path, sha in st.node_inputs.get(n, set()):
            if kind == "staged":
                staged.setdefault(path, set()).add(sha)
            else:
                puts.add(f"{path} {sha}")
    for path, shas in sorted(staged.items()):
        try:
            now = cache.sha_file(path)
        except cache.NoKey as e:
            why = why or f"{e} (staged during the run)"
            continue
        if shas != {now}:
            why = why or f"{path} changed during the run"
    rec: cache.Record = {
        "imports": sorted(p for p, s in imports.items() if s is not None and p not in elsewhere),
        "opened": sorted(p for p, s in obs.opened.items()
                         if s is not None and p not in imports and p not in elsewhere),
        "absent": sorted(p for p, s in obs.opened.items() if s is None),
        "spawned": sorted(obs.spawned),
        "listed": sorted(obs.listed),
        "staged": sorted(staged),
        "puts": sorted(puts),
        "classes": sorted({c for n in u.nodeids for c in st.node_classes.get(n, set())}),
    }
    return rec, why


def _evidence(config: pytest.Config, st: RunState, name: str) -> str:
    """What a CACHED line points at: the green run's own log (when the run
    kept one) and its result line."""
    text = ""
    if st.logdir is not None:
        try:
            with cache.quiet():
                text = log_file(st.logdir, name).read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass
    bundled = bool(config.getoption("axl_bundle"))
    lines = result_lines(RunState(arch=st.arch, logdir=None, results={name: st.results.get(name, [])}),
                         bundled)
    return text + "".join(f"{ln}\n" for ln in lines)


def _commit_cache(config: pytest.Config, st: RunState, interrupted: bool) -> None:
    """Every unit that ran: its key committed after a green run, deleted on
    any other outcome (the bash cache's cache_commit / cache_invalidate)."""
    if st.cache_dir is None or st.ctx is None:
        return
    assert st.observer is not None
    ran = {v.nodeid for vs in st.results.values() for v in vs}
    for u in st.units.values():
        # A unit a stop (-x, an interrupt) never reached keeps its key: its
        # inputs were not run on, so nothing about them is known to be wrong.
        if not (ran & set(u.nodeids)) and (st.stopped is None or st.stopped[0] != u.name):
            continue
        green = not interrupted and all(n in st.green_nodes for n in u.nodeids)
        if not green:
            why = cache.invalidate(st.cache_dir, u, st.arch)
            if why:
                _log(config, u.name, f"axltest: cache: {why}")
            continue
        rec, why = _record(st, u)
        if not why:
            why = cache.commit(st.cache_dir, u, rec, st.ctx, _evidence(config, st, u.name),
                               st.observer.session_ns)
        else:
            why = cache.invalidate(st.cache_dir, u, st.arch) or why
        if why:
            _log(config, u.name, f"axltest: cache: not cached: {why}")


def _arch_lc(arch: str) -> str:
    return "aa64" if arch == "AARCH64" else "x64"


def _build(config: pytest.Config, goals: list[str]) -> None:
    arch = _arch_lc(config.stash[RUN_KEY].arch)
    p = subprocess.run([str(TREE / "scripts" / "axl-build.sh"), f"ARCH={arch}", *goals],
                       capture_output=True, text=True, check=False)
    if p.returncode != 0:
        tail = "\n".join((p.stdout + p.stderr).splitlines()[-15:])
        raise pytest.UsageError(f"axltest: axl-build.sh ARCH={arch} {' '.join(goals)} failed "
                                f"(exit {p.returncode}):\n{tail}")


# ---------------------------------------------------------------------------
# Fixtures.
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def axl_tree() -> Path:
    return TREE


@pytest.fixture(scope="session")
def axl_arch(pytestconfig: pytest.Config) -> str:
    """The arch this run targets, X64 or AARCH64: for a row whose expected
    output is the firmware's (a bus number, an SMBIOS version)."""
    return pytestconfig.stash[RUN_KEY].arch


@pytest.fixture(scope="session")
def axl_sdk(axl_arch: str, tmp_path_factory: pytest.TempPathFactory) -> Sdk:
    p = subprocess.run([str(TREE / "scripts" / "sdk-prefix.sh"), "--abs"],
                       capture_output=True, text=True, check=False)
    if p.returncode != 0 or not p.stdout.strip():
        pytest.fail(f"axltest: sdk-prefix.sh failed (exit {p.returncode}): {p.stderr.strip()}",
                    pytrace=False)
    sdk = Sdk(Path(p.stdout.strip()), _arch_lc(axl_arch), tmp_path_factory.mktemp("sdk"))
    remedy = f"restage it: {' '.join(STAGE_SDK)} (an sdk() test's run does)"
    if not (sdk.prefix / "bin" / "axl-cc").is_file():
        pytest.fail(f"axltest: no staged SDK at {sdk.prefix} -- {remedy}", pytrace=False)
    stale = sdk.stale_headers(TREE)
    if stale:
        pytest.fail(f"axltest: the staged SDK's headers are not the tree's ({', '.join(stale[:5])}"
                    f"{' ...' if len(stale) > 5 else ''}) -- {remedy}", pytrace=False)
    return sdk


@pytest.fixture(scope="session")
def axl_build(pytestconfig: pytest.Config) -> Path:
    st = pytestconfig.stash[RUN_KEY]
    if st.build_dir is None:
        p = subprocess.run([str(TREE / "scripts" / "axl-build.sh"), "--print-prefix", "--abs",
                            f"ARCH={_arch_lc(st.arch)}"], capture_output=True, text=True, check=False)
        if p.returncode != 0 or not p.stdout.strip():
            raise GuestError(f"axl-build.sh --print-prefix failed (exit {p.returncode}): {p.stderr.strip()}")
        st.build_dir = Path(p.stdout.strip())
    return st.build_dir


def _lease_scope(fixture_name: str, config: pytest.Config) -> Literal["module", "function"]:
    return "module" if config.getoption("axl_bundle") else "function"


def pool_socket(config: pytest.Config) -> Path | None:
    """The pool to lease from: --axl-pool, else CTest's AXL_PYTEST_POOL_SOCK
    (set and empty: the run has none), else the user service's."""
    opt = cast("str | None", config.getoption("axl_pool"))
    if opt:
        return Path(opt)
    if POOL_ENV in os.environ:
        return Path(os.environ[POOL_ENV]) if os.environ[POOL_ENV] else None
    return default_socket()


def _log(config: pytest.Config, name: str, text: str) -> None:
    st = config.stash[RUN_KEY]
    if st.logdir is None:
        return
    with log_file(st.logdir, name).open("a", encoding="utf-8") as f:
        f.write(text if text.endswith("\n") else text + "\n")


def log_file(logdir: Path, name: str) -> Path:
    """A CTest test's log file: <log_name>.log, or for a name past NAME_MAX
    (a long parametrized id) a stem cut short with a hash of the whole."""
    stem = log_name(name)
    if len(stem.encode()) > 200:
        stem = f"{stem.encode()[:120].decode(errors='ignore')}...{hashlib.sha256(stem.encode()).hexdigest()[:16]}"
    return logdir / f"{stem}.log"


def log_name(ctest_name: str) -> str:
    """A CTest test's log file stem: its name, `/` made `.`."""
    return ctest_name.replace("/", ".")


def rel_file(path: Path) -> str:
    """@path as a node id names it: relative to the pytest root (PY_DIR)
    when under it."""
    return str(path.relative_to(PY_DIR)) if path.is_relative_to(PY_DIR) else path.name


def ctest_name(nodeid: str) -> str:
    """The CTest test a pytest node id (or a file path) is registered as."""
    return f"pytest.{nodeid}"


def _node(request: pytest.FixtureRequest) -> Node:
    """The node a fixture serves: its test, or (a wider scope) its file.
    (FixtureRequest.node is untyped.)"""
    return cast("Node", getattr(request, "node"))


def _log_target(request: pytest.FixtureRequest) -> str:
    """Whose log a lease writes to: the test's, or (bundled) its file's."""
    node = _node(request)
    if request.config.getoption("axl_bundle"):
        return ctest_name(rel_file(node.path))
    return ctest_name(node.nodeid)


class Leases:
    """The leases one scope holds: a test's own (the default), or -- bundled --
    its file's, ONE PER CLASS, each leased when the first test that names
    that class asks for it and held until the file is done. A test's class is
    its closest guest() marker, so a file may name a class per test."""

    def __init__(self, request: pytest.FixtureRequest) -> None:
        self.config = request.config
        self.node = _node(request)          # the test, or (bundled) its file
        self.target = _log_target(request)
        self.by_class: dict[str, Guest] = {}
        # A test that ended any way but a clean pass -- a failure, an xfail, a
        # skip after it ran, an error in any phase -- leaves its guest as it
        # was then: the next test on that lease gets it restored (marked
        # from the protocol's reports, which see every phase).
        self.dirty: set[str] = set()
        # Who holds the lease, as `axlvmpool ps` shows it: the test, or (bundled)
        # the file.
        self.holder = self.node.nodeid

    def get(self, class_name: str, holder: str) -> Guest:
        if class_name in self.by_class:
            return self.by_class[class_name]
        st = self.config.stash[RUN_KEY]
        sock = pool_socket(self.config)
        if sock is None:
            why = os.environ.get(POOL_OFF_ENV) or f"{POOL_ENV} is empty"
            pytest.fail(f"axltest: the pool is turned off ({why}), and a guest test cannot run "
                        "without one: there is no booted fallback. Unset AXL_IT_POOL, or set it to "
                        "auto, to use the user's pool service.", pytrace=False)
        guest = Guest(sock=sock, tree=TREE, class_name=class_name, arch=st.arch, holder=holder,
                      transport_factory=TRANSPORT_FACTORY)
        miss = ""
        no_service = False
        try:
            guest.lease()
        except PoolMiss as e:
            miss, no_service = str(e), e.no_service   # failed below: no chained traceback
        if miss and no_service and os.environ.get(HOSTED_ENV) == "1":
            # The ONE exception to the no-pool rule, by name: a GitHub-hosted
            # CI runner (ci.yml's hosted step sets HOSTED_ENV) has no pool
            # service, and there is no booted fallback yet.
            pytest.skip(HOSTED_SKIP)
        if miss:
            pytest.fail(f"axltest: {miss}. A guest test cannot run without a pool guest. {POOL_HINT}",
                        pytrace=False)
        tm = guest.timing
        _log(self.config, self.target, f"axltest lease: leased {tm.guest} {guest.class_name}/"
                                       f"{guest.arch} ({tm.start}, pool start {tm.pool_start_ms} ms) "
                                       f"in {tm.lease_ms} ms")
        _pin_code(self.config, self.target, guest)
        self.by_class[class_name] = guest
        return guest

    def release_all(self) -> None:
        """Every lease back, each on its own: one that raises must not keep
        the other classes' guests held (the first error is re-raised after)."""
        st = self.config.stash[RUN_KEY]
        first: BaseException | None = None
        for guest in self.by_class.values():
            tm = guest.timing
            st.images.setdefault(rel_file(self.node.path), set()).update(guest.observed())
            try:
                guest.release()
            except BaseException as e:  # noqa: BLE001 -- the next lease is released first
                first = first or e
            finally:
                _log(self.config, self.target,
                     f"axltest lease: released {tm.guest} ({tm.outcome}) in {tm.release_ms} ms")
        self.by_class.clear()
        if first is not None:
            raise first


def code_mismatch(decision: str, code: str) -> str:
    """Why a lease reporting @code cannot stand for a run pinned to
    @decision -- "" when it can."""
    if not decision:
        return "axltest: no pool code identity to pin this run to: the verdict stands, not cached"
    if code != decision:
        return (f"axltest: the pool's code changed during this run ({decision[:12]} -> "
                f"{code[:12] or '(none)'}): the verdict stands, not cached")
    return ""


def _pin_code(config: pytest.Config, target: str, guest: Guest) -> None:
    """Hold @guest's lease to the run's code: the first lease decides it when
    the registration did not (a bare pytest). A mismatch is SAID, on the
    lease's log, once per lease; the tests on it are marked when they end."""
    st = config.stash[RUN_KEY]
    if st.decision_code is None:
        st.decision_code = os.environ.get(CODE_ENV, guest.code)
    why = code_mismatch(st.decision_code, guest.code)
    if why:
        _log(config, target, why)


@pytest.fixture(scope=_lease_scope)
def axl_leases(request: pytest.FixtureRequest) -> Generator[Leases]:
    leases = Leases(request)
    try:
        yield leases
    finally:
        leases.release_all()


@pytest.fixture
def guest(request: pytest.FixtureRequest, axl_leases: Leases) -> Generator[Guest]:
    item = cast("pytest.Item", _node(request))
    want = str(marker_args(item, "guest")[0])
    g = axl_leases.get(want, axl_leases.holder)
    item.stash[LEASE_KEY] = (axl_leases, want)
    # A shared (bundled) lease something used: clean it first when the test
    # before failed on it, this is a retry, or the test before added a device
    # to the machine (a USB stick: only a restore removes it). A per-test
    # lease is new anyway.
    if g.used and (want in axl_leases.dirty or item.stash.get(ATTEMPT_KEY, 1) > 1
                   or g.devices_added):
        g.restore()
    axl_leases.dirty.discard(want)
    item.stash[CALL_RC_KEY] = "unfinished"
    tm = g.timing
    lines0, ms0, t0 = tm.lines, tm.line_ms + tm.enter_ms, time.monotonic()
    yield g
    # The node is credited with everything its lease has staged by now: on a
    # bundled lease, what earlier tests staged too (over-credit is the safe
    # direction; a test that re-staged nothing still needed it).
    st = request.config.stash[RUN_KEY]
    st.node_images.setdefault(item.nodeid, set()).update(g.observed())
    # A node that held a lease the run's code does not pin is never cached.
    why = code_mismatch(st.decision_code or "", g.code)
    if why:
        st.uncached.setdefault(item.nodeid, why)
    # What the skip cache keys: what the lease was given, and which class.
    st.node_inputs.setdefault(item.nodeid, set()).update(g.inputs)
    st.node_classes.setdefault(item.nodeid, set()).add(g.class_text)
    # ...or whose guest was another machine than the run decided under (a
    # service restarted or revalidated mid-run: a firmware install).
    if st.ctx is not None and st.ctx.class_keys is not None and g.class_key:
        want = st.ctx.class_keys.get(g.class_name, "")
        if g.class_key != want:
            st.uncached.setdefault(item.nodeid, f"axltest: the pool's {g.class_name} machine changed "
                                                f"during this run (leased {g.class_key}, decided "
                                                f"under {want or 'no key'})")
    if st.ctx is not None and st.ctx.agent is not None and g.agent != st.ctx.agent:
        st.uncached.setdefault(item.nodeid, f"axltest: the pool's agent changed during this run "
                                            f"({st.ctx.agent[:12]} -> {g.agent[:12] or '(none)'})")
    sub = g.subprocess_staged()
    if sub:
        st.uncached.setdefault(item.nodeid, f"a subprocess staged {', '.join(sorted(p for _s, p in sub))} "
                                            "on the lease: no source to re-hash")
    rc = item.stash.get(CALL_RC_KEY, "unfinished")
    n = tm.lines - lines0
    guest_s = (tm.line_ms + tm.enter_ms - ms0) / 1000
    _log(request.config, _log_target(request),
         f"TIMING: guest kind=pooled via=fg guest={guest_s:.3f} boot=- "
         f"rc={rc} lines={n} test={item.nodeid} wall={time.monotonic() - t0:.3f}")


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]
                              ) -> Generator[None, TestReport, TestReport]:
    rep = yield
    if rep.when == "call":
        item.stash[CALL_RC_KEY] = "0" if rep.passed else ("77" if rep.skipped else "1")
    return rep


# ---------------------------------------------------------------------------
# The protocol: retries, TIMING: runner lines, the verdict counts.
# ---------------------------------------------------------------------------

def _cpu_s() -> float:
    a = resource.getrusage(resource.RUSAGE_SELF)
    b = resource.getrusage(resource.RUSAGE_CHILDREN)
    return a.ru_utime + a.ru_stime + b.ru_utime + b.ru_stime


def _runner_line(item: pytest.Item, attempt: int, t0: float, c0: float, rc: str) -> str:
    """The attempt's `TIMING: runner` line (lib/run-one.sh's format); cpu is
    this process's and its reaped children's, not the pool's guest."""
    return (f"TIMING: runner test={ctest_name(item.nodeid)} attempt={attempt} via=pool "
            f"wall={time.monotonic() - t0:.3f} cpu={_cpu_s() - c0:.3f} rc={rc}")


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_protocol(item: pytest.Item, nextitem: pytest.Item | None) -> bool:
    config = item.config
    st = config.stash[RUN_KEY]
    retries = max(0, cast("int", config.getoption("axl_retry")))
    target = _log_target_item(item)
    ihook = item.ihook
    ihook.pytest_runtest_logstart(nodeid=item.nodeid, location=item.location)
    attempts: list[Attempt] = []
    for attempt in range(1, retries + 2):
        item.stash[ATTEMPT_KEY] = attempt
        t0, c0 = time.monotonic(), _cpu_s()
        try:
            reports = runtestprotocol(item, nextitem=nextitem, log=False)
        except KeyboardInterrupt as e:
            # Stopped from outside (a TERM, Ctrl-C): no verdict, said as one.
            _log(config, target, _runner_line(item, attempt, t0, c0, "stopped"))
            done = sum(a.secs for a in attempts) + sum(
                v.secs for v in st.results.get(target, []))
            st.stopped = (target, str(e).removeprefix("signal ") or "an interrupt",
                          done + time.monotonic() - t0)
            raise
        word, why = attempt_word(reports)
        attempts.append(Attempt(word, why, reports, time.monotonic() - t0))
        rc = {"FAIL": 1, "PASS": 0}.get(word, SKIP_ALL_EXIT)
        _log(config, target, _runner_line(item, attempt, t0, c0, str(rc)))
        # An UNJUDGED attempt reached no verdict: retried like a failure.
        if word not in ("FAIL", "UNJUDGED") or attempt == retries + 1 or item.session.shouldstop:
            break
        for r in reports:
            if r.failed:
                _log(config, target, f"axltest: attempt {attempt} of {item.nodeid} failed ({r.when}); "
                                     f"retrying:\n{r.longreprtext}")
        if word == "UNJUDGED":
            _log(config, target, f"axltest: attempt {attempt} of {item.nodeid} UNJUDGED ({why}); "
                                 f"retrying")
    v, shown = verdict(item.nodeid, attempts, log_file(st.logdir, target).name if st.logdir else None)
    st.results.setdefault(target, []).append(v)
    _count(st, item, v.word)
    if v.word == "PASS" and not any(hasattr(r, "wasxfail") for r in shown.reports):
        st.green_nodes[item.nodeid] = (item.path, target)
    # What ran LAST on the guest is what it was left by.
    held = item.stash.get(LEASE_KEY, None)
    if held is not None and not all(r.passed for r in attempts[-1].reports):
        held[0].dirty.add(held[1])
    for r in shown.reports:
        ihook.pytest_runtest_logreport(report=r)
    ihook.pytest_runtest_logfinish(nodeid=item.nodeid, location=item.location)
    return True


def unjudged(reason: str) -> NoReturn:
    """End the running test with NO verdict: it ran, and what it missed was
    not the code under test (a timing bound missed while the host starved the
    guest of CPU). A skip whose reason starts UNJUDGED_PREFIX: retried like a
    failure, and never a pass -- the session exits 77 when nothing else
    failed (lib/run-one.sh's UNJUDGED)."""
    pytest.skip(f"{UNJUDGED_PREFIX}{reason}")


def _skip_reason(rep: TestReport) -> str:
    """A skipped report's reason: pytest.skip's message, or an xfail's."""
    if hasattr(rep, "wasxfail"):
        return f"xfail: {getattr(rep, 'wasxfail')}".rstrip(": ")
    lr = rep.longrepr
    if isinstance(lr, tuple):
        return str(cast("tuple[object, object, object]", lr)[2]).removeprefix("Skipped: ")
    return rep.longreprtext


def attempt_word(reports: Sequence[TestReport]) -> tuple[str, str]:
    """What one attempt's reports come to: FAIL, UNJUDGED, SKIP or PASS, and
    a skip's reason."""
    if any(r.failed for r in reports):
        return "FAIL", ""
    for r in reports:
        if r.skipped:
            why = _skip_reason(r)
            return ("UNJUDGED" if why.startswith(UNJUDGED_PREFIX) else "SKIP"), why
    return "PASS", ""


def _excerpt(reports: Sequence[TestReport]) -> list[str]:
    text = "\n".join(r.longreprtext for r in reports if r.failed)
    return text.splitlines()[-EXCERPT_LINES:]


def verdict(nodeid: str, attempts: list[Attempt], log: str | None) -> tuple[Verdict, Attempt]:
    """A test's verdict over its attempts (only a FAIL or UNJUDGED attempt is
    retried), and the attempt whose reports stand for it -- lib/run-one.sh's
    rule: the retry's verdict stands, except that a judged FAIL stands over a
    retry that only skipped, and an UNJUDGED one over a retry that skipped is
    still UNJUDGED. @log names the test's log, where an earlier attempt is."""
    last, earlier = attempts[-1], attempts[:-1]
    secs = sum(a.secs for a in attempts)
    see = f" -- see {log}" if log else ""
    if last.word == "PASS":
        note = ""
        if earlier:
            word = "failed" if earlier[-1].word == "FAIL" else "UNJUDGED"
            note = f"retry; attempt {len(earlier)} {word}{see}"
        return Verdict(nodeid, "PASS", note, secs, []), last
    if last.word == "FAIL":
        return Verdict(nodeid, "FAIL", "after retry" if earlier else "", secs,
                       _excerpt(last.reports)), last
    failed = [a for a in earlier if a.word == "FAIL"]
    if failed:
        return Verdict(nodeid, "FAIL", "after retry", secs, _excerpt(failed[-1].reports)), failed[-1]
    if last.word == "UNJUDGED":
        return Verdict(nodeid, "UNJUDGED", f"{'after retry; ' if earlier else ''}{last.why}", secs,
                       [], last.why), last
    if earlier:                  # UNJUDGED before, a plain skip now: still no verdict
        return Verdict(nodeid, "UNJUDGED", f"after retry, which skipped; {earlier[-1].why}", secs,
                       [], earlier[-1].why), earlier[-1]
    return Verdict(nodeid, "SKIP", f"SKIP: {last.why}", secs, [], last.why), last


def _log_target_item(item: pytest.Item) -> str:
    if item.config.getoption("axl_bundle"):
        return ctest_name(rel_file(item.path))
    return ctest_name(item.nodeid)


def _count(st: RunState, item: pytest.Item, word: str) -> None:
    """The verdict, counted for the session's exit and for the
    observed-images record (a file is green when no test of it failed)."""
    file = rel_file(item.path)
    if word == "FAIL":
        st.failed += 1
        st.failed_files.add(file)
    elif word == "UNJUDGED":
        st.unjudged += 1
    elif word == "SKIP":
        st.skipped += 1
    else:
        st.passed += 1
        st.passed_files.add(file)
        st.passed_n[file] = st.passed_n.get(file, 0) + 1
    st.paths[file] = item.path


def result_line(name: str, word: str, secs: float, note: str) -> str:
    """One CTest test's result line (lib/run-one.sh's shape): whole seconds,
    rounded down, as bash's SECONDS counts them."""
    return f"  {name} {word} {int(secs)}s" + (f" ({note})" if note else "")


def _excerpt_lines(name: str, excerpt: list[str]) -> list[str]:
    return [f"    --- {name} failure (last {EXCERPT_LINES} lines) ---",
            *(f"    | {ln}".rstrip() for ln in excerpt), f"    --- end {name} ---"]


def bundle_lines(name: str, vs: list[Verdict]) -> list[str]:
    """A bundled file's ONE result line, from its tests' verdicts: FAIL when
    any failed, else UNJUDGED when any reached no verdict, else SKIP when
    every one skipped, else PASS -- the session's exit says the same."""
    secs = sum(v.secs for v in vs)
    n = len(vs)
    by = {w: [v for v in vs if v.word == w] for w in ("PASS", "FAIL", "SKIP", "UNJUDGED")}
    short = [v.nodeid.split("::", 1)[-1] for v in by["FAIL"]]
    if by["FAIL"]:
        out = [result_line(name, "FAIL", secs, f"{len(short)} of {n} failed: {', '.join(short)}")]
        for v in by["FAIL"]:
            out += _excerpt_lines(ctest_name(v.nodeid), v.excerpt)
        return out
    if by["UNJUDGED"]:
        return [result_line(name, "UNJUDGED", secs, f"{len(by['UNJUDGED'])} of {n} unjudged; "
                                                    f"{by['UNJUDGED'][0].why}")]
    if not by["PASS"]:
        return [result_line(name, "SKIP", secs, f"SKIP: {by['SKIP'][0].why}")]
    note = f"{len(by['PASS'])} passed" + (f", {len(by['SKIP'])} skipped" if by["SKIP"] else "")
    return [result_line(name, "PASS", secs, note)]


def result_lines(st: RunState, bundled: bool) -> list[str]:
    """Every CTest test's result line, in run order (a FAIL's excerpt under it)."""
    out: list[str] = []
    for name, vs in st.results.items():
        if st.stopped is not None and st.stopped[0] == name:
            continue
        if bundled:
            out += bundle_lines(name, vs)
            continue
        v = vs[0]
        out.append(result_line(name, v.word, v.secs, v.note))
        if v.word == "FAIL":
            out += _excerpt_lines(name, v.excerpt)
    if st.stopped is not None:
        name, what, secs = st.stopped
        out.append(result_line(name, "FAIL", secs, f"stopped by {what} from outside -- not a verdict"))
        # What failed in it before the stop is still said.
        for v in st.results.get(name, []):
            if v.word == "FAIL":
                out += _excerpt_lines(ctest_name(v.nodeid), v.excerpt)
    return out


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter, config: pytest.Config) -> None:
    st = config.stash.get(RUN_KEY, None)
    if st is None or config.option.collectonly:
        return
    lines = [result_line(name, "CACHED", 0, f"inputs identical to its last green run: {ev}")
             for name, ev in st.cached]
    lines += result_lines(st, bool(config.getoption("axl_bundle")))
    if lines:
        terminalreporter.write_line("")
    for ln in lines:
        terminalreporter.write_line(ln)


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session: pytest.Session, exitstatus: int | pytest.ExitCode) -> None:
    config = session.config
    st = config.stash[RUN_KEY]
    if config.option.collectonly:
        return
    # An interrupted run (a TERM, Ctrl-C) ran a subset, whatever passed in it.
    interrupted = int(exitstatus) == pytest.ExitCode.INTERRUPTED
    _commit_cache(config, st, interrupted)
    if not interrupted:
        _record_observed(config, st)
    else:
        mark_stopped(st, "an interrupt")
    # Every selected test was cached: nothing ran, and that is green.
    if int(exitstatus) == pytest.ExitCode.NO_TESTS_COLLECTED and st.cached and not session.items:
        session.exitstatus = pytest.ExitCode.OK
    # Nothing failed, and something reached no verdict (UNJUDGED) or nothing
    # passed (every test skipped): never green.
    if int(exitstatus) == 0 and st.failed == 0 and (
            st.unjudged > 0 or (st.passed == 0 and st.skipped > 0)):
        session.exitstatus = SKIP_ALL_EXIT


def _observed_images() -> ModuleType:
    spec = importlib.util.spec_from_file_location("axl_observed_images",
                                                  TREE / "scripts" / "observed-images.py")
    if spec is None or spec.loader is None:
        raise ImportError("scripts/observed-images.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _record_observed(config: pytest.Config, st: RunState) -> None:
    """The run's observed images, for test selection, as lib/run-one.sh
    records a green script's (uninterrupted runs only; the caller checks):

      - each NODE whose own verdict is a clean PASS, under
        pytest/pytest.<node id, / as .>: what its leases had staged when it
        ended. A node's run is the whole node, so it is recorded whatever
        else the session selected; a failed, skipped, xfailed or UNJUDGED
        node records nothing.
      - each FILE run WHOLE whose every selected test ran and passed (a skip,
        or a test a -x never reached, is not a pass), under pytest.<file>:
        everything its leases staged. A part of a file (one test, a -k)
        staged a subset, and a file record of a subset would stop the
        selector treating the file as unknown.

    Writers are serialised on the store's lock: observed-images.py merges by
    read, merge, replace, and two runs of one record would lose one's merge."""
    files = sorted(f for f in st.passed_files - st.failed_files - st.partial_files
                   if f in st.images and st.passed_n.get(f, 0) == st.selected.get(f, -1))
    # (record name, script, staged, the log to say it in)
    todo: list[tuple[str, Path, set[tuple[str, str]], str]] = [
        (log_name(ctest_name(f)), st.paths[f], st.images[f], ctest_name(f)) for f in files]
    # Only a node that took a lease: nothing observes what a host-only test
    # reads (an image straight from the build tree), so it stays unknown.
    todo += [(f"pytest/{log_name(ctest_name(n))}", path, st.node_images[n], target)
             for n, (path, target) in st.green_nodes.items() if n in st.node_images]
    if not todo:
        return
    oi = _observed_images()
    store = Path(os.environ.get("AXL_TEST_OBSERVED", str(TREE / "test" / "integration" / ".test-observed")))
    try:
        build = config.stash[RUN_KEY].build_dir or Path(subprocess.run(
            [str(TREE / "scripts" / "axl-build.sh"), "--print-prefix", "--abs",
             f"ARCH={_arch_lc(st.arch)}"], capture_output=True, text=True, check=True).stdout.strip())
    except (OSError, subprocess.CalledProcessError):
        return
    try:
        # Hashed once, for every record.
        registry = cast("dict[str, list[str]]", oi.registry_by_hash(build))
    except Exception as e:  # noqa: BLE001 -- said, never the run's failure
        for name, _script, _images, target in todo:
            _log(config, target, f"observed-images: {name}: not recorded: {e}")
        return
    for name, script, images, target in todo:
        _log(config, target, _record_one(oi, build, st.arch, store, name, script, images, registry))


def _record_one(oi: ModuleType, build: Path, arch: str, store: Path, name: str, script: Path,
                images: set[tuple[str, str]], registry: dict[str, list[str]]) -> str:
    """One record (observed-images.py record), or why not: said, never raised."""
    # A staged file whose bytes no image of the tree has -- an .efi rebuilt
    # since, or another tree's; a data file (a fixture), which no record can
    # name, so an edit to it would select nothing: a record of the images
    # alone would be a subset, so none (the node stays unknown).
    alien = sorted(p for sha, p in images if sha != UNOBSERVABLE.rstrip() and sha not in registry)
    if alien:
        return (f"observed-images: {name}: staged {', '.join(alien)}, no image of {build} -- "
                f"no record")
    lines = "".join(f"{UNOBSERVABLE}{p}\n" if sha == UNOBSERVABLE.rstrip() else f"{sha}  {p}\n"
                    for sha, p in sorted(images))
    tmp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".staged", delete=False) as f:
            tmp = Path(f.name)
            f.write(lines)
        store.mkdir(parents=True, exist_ok=True)
        with (store / ".axltest.lock").open("a") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            return cast("str", oi.record(build, arch, name, script, tmp, store, by_hash=registry))
    except Exception as e:  # noqa: BLE001 -- the record's failure is said, never the run's
        return f"observed-images: {name}: not recorded: {e}"
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def needs_missing(item: pytest.Item) -> list[str]:
    return [str(t) for t in marker_args(item, "needs") if shutil.which(str(t)) is None]


def pytest_runtest_setup(item: pytest.Item) -> None:
    missing = needs_missing(item)
    if missing:
        pytest.skip(f"needs {', '.join(missing)} (not on PATH)")
