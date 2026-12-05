"""cache.py -- the pytest skip cache: a CTest test whose inputs are identical
to its last green run's is not run again (docs/AXL-Test-Phase2-Design.md §4.3).

THE OVERRIDING RULE: NEVER A FALSE HIT. A key is written only after a green
run, from an uninterrupted session, and only when EVERY component below can
be computed; any other outcome deletes it. An input the run observed that is
gone, unreadable, or changed between being observed and the commit leaves no
key (lib/test-cache.sh's rule, and the defect 300c63af fixed there: a MISSING
input must never yield a committable key). At the decision the key is
recomputed in full from the recorded inputs; anything that cannot be
computed is a miss, and the test runs.

THE KEY: sha256 over these lines (key_lines), each a component:
  version=VERSION              a change to how the key is made misses every key
  name= arch= mode= nodes=     the CTest test (a test, or bundled its file and
                               the tests selected of it), its arch, pool|host.
                               name, arch and mode are also the key file's
                               ADDRESS (key_path).
  file conftest ini            the test file, every conftest.py from the
                               pytest root down to it, the ini file
  framework                    every file under axltest/ (a glob: the runner
                               is part of the key, Bazel's rule)
  args                         the invocation's options that change a run
                               (-p, -o, -W, --axl-retry; run_options)
  import                       every checkout file the session had imported
                               (sys.modules), recorded, re-hashed; at the
                               decision, an import the green run did not
                               make is a miss
  data                         classes.toml and requirements.txt (read, not
                               imported)
  env                          python's and pytest's versions and the loaded
                               plugins' (testmon's environment fingerprint)
  staged                       every stage() source by path and sha256. (Each
                               put()'s bytes are RECORDED, not keyed: a key
                               is made before the test runs, and a put's text
                               comes from the test file, the imports and the
                               files read, all keyed; a put of host state is
                               host state -- uncovered, as the bash cache
                               says.)
  opened absent                every checkout file opened for reading (an
                               audit hook; a .pyc counts as its source), and
                               one opened that did not exist (absent now too,
                               or the key moves)
  listed                       every checkout directory listed (os.listdir,
                               os.scandir: glob and the import system), by
                               its sorted names
  spawned harness              a checkout file a subprocess ran (a shell's -c
                               command parsed for them), and then the
                               whole bash harness (lib/test-cache.sh
                               --harness, asked, never copied)
  pool_code agent class-key    pool mode: the code the service runs at the
  class-file                   decision (its hello), the agent's sha256 for
                               the arch, each leased class's key as the
                               service would boot it now (`class-keys`: the
                               firmware, Shell, launcher and QEMU, which no
                               class argument need name -- none is no key),
                               and the sha256 of each file a class
                               argument names. (The class environment the
                               lease gave is RECORDED: it is the service's,
                               a function of its code -- keyed -- and of
                               classes.toml -- keyed as data.)
  pool-cli                     the default client, `axlvmpool` on PATH, by
                               content (AXL_POOL_CLI unset)
  allow                        AXL_POOL_CLI (and its file's sha256),
                               AXL_IT_POOL_AGENT, AXL_SHELL_LAUNCHER

UNCACHEABLE (the test runs every time; its log says why): a write under a
lease's share other than through stage()/put(); an open the hook could not
resolve to a path; a lease on which a subprocess staged a file (no source
path to re-hash); a lease from other code than the decision's, or no code
to pin to (plugin RunState.uncached, Q1).

CHANGED DURING THE RUN: at the commit every file the key hashes is refused
when it changed while hashed or after the session began (changed_since), and
every observed one when it differs from when it was first seen.

THE AUDIT HOOK is installed once per process (one cannot be removed); it
records into every active Observer (a nested session's and the one it runs
inside), and not on a thread inside quiet() -- the cache's own reads and
stage()/put()'s writes.

NOT COVERED, as in the bash cache: the host environment -- installed
libraries beyond the plugins' versions, a stat() or exists() the hook never
sees, a file a class argument names only indirectly.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import platform
import re
import shlex
import stat as stat_mod
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Generator, Iterable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import pytest

VERSION = 1
CACHE_ENV = "AXL_PYTEST_CACHE"     # the registration's: the cache directory; set and EMPTY: off
TREE = Path(__file__).resolve().parents[2]
PY_DIR = Path(__file__).resolve().parents[1]
FRAMEWORK_DIR = PY_DIR / "axltest"
DEFAULT_DIR = TREE / "test" / "integration" / ".test-cache"
# Read, not imported: keyed by content.
DATA_FILES: tuple[Path, ...] = (TREE / "test" / "pool" / "classes.toml", PY_DIR / "requirements.txt")
# Only what changes what a test does (Bazel's --test_env), never a log dir.
ENV_ALLOW = ("AXL_POOL_CLI", "AXL_IT_POOL_AGENT", "AXL_SHELL_LAUNCHER")
# Whose files are "checkout files" -- an open, import or spawn outside them
# is the host environment, not keyed. The framework's own tests add theirs.
ROOTS: tuple[Path, ...] = (TREE,)
HARNESS_SCRIPT = TREE / "test" / "integration" / "lib" / "test-cache.sh"


# The kernel stamps mtimes from a coarse clock that can lag time.time_ns()
# by a tick (measured under 1 ms here, CONFIG_HZ=1000): a session's start is
# taken this much early, so a file edited just after it still reads as edited.
MTIME_LAG_NS = 2_000_000


class NoKey(Exception):
    """A component that cannot be computed: no key, so the test runs."""


# ---------------------------------------------------------------------------
# What the session observes: an audit hook.
# ---------------------------------------------------------------------------

def _stat(p: str) -> tuple[int, int] | None:
    """(size, mtime_ns), or None when @p is not there."""
    try:
        s = os.stat(p)
    except OSError:
        return None
    return (s.st_size, s.st_mtime_ns)


def _under(p: str, roots: Iterable[str]) -> bool:
    return any(p == r or p.startswith(r + os.sep) for r in roots)


@dataclass
class Observer:
    """What one session read, listed, ran and wrote, as the audit hook saw it."""

    roots: list[str]
    excluded: list[str]
    shares: set[str] = field(default_factory=lambda: cast("set[str]", set()))
    # checkout path -> its (size, mtime_ns) when first seen (None: not there)
    opened: dict[str, tuple[int, int] | None] = field(
        default_factory=lambda: cast("dict[str, tuple[int, int] | None]", {}))
    spawned: dict[str, tuple[int, int] | None] = field(
        default_factory=lambda: cast("dict[str, tuple[int, int] | None]", {}))
    # checkout directories listed (os.listdir, os.scandir; glob scans), each
    # with its names' hash when first listed ("" when it could not be)
    listed: dict[str, str] = field(default_factory=lambda: cast("dict[str, str]", {}))
    uncacheable: list[str] = field(default_factory=lambda: cast("list[str]", []))
    # When the session began: a keyed file whose mtime is later changed
    # during the run (sha_file's `since`).
    session_ns: int = field(default_factory=lambda: time.time_ns() - MTIME_LAG_NS)

    def _checkout(self, p: str) -> bool:
        return _under(p, self.roots) and not _under(p, self.excluded)

    def open_event(self, raw: object, mode: object, flags: object) -> None:
        if isinstance(raw, int):
            return                  # an fd: already open (a pipe, a socket, a dup)
        try:
            p = os.path.realpath(os.fsdecode(cast("str | bytes | os.PathLike[str]", raw)))
        except (TypeError, ValueError):
            self.uncacheable.append(f"an open of {raw!r} that names no path")
            return
        if isinstance(mode, str):
            writes = any(c in mode for c in "wax+")
            reads = "r" in mode or "+" in mode
        else:
            f = flags if isinstance(flags, int) else 0
            writes = bool(f & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC))
            reads = not (f & os.O_WRONLY)
        if writes and self.shares and _under(p, self.shares):
            self.uncacheable.append(f"wrote {p} under the lease's share outside stage()/put()")
        if not reads:
            return
        # A module loaded from its warm bytecode opens only the .pyc: the
        # source it was compiled from is what the run used.
        if f"{os.sep}__pycache__{os.sep}" in p:
            if not p.endswith(".pyc"):
                return
            try:
                p = os.path.realpath(importlib.util.source_from_cache(p))
            except ValueError:
                return
        if not self._checkout(p) or p in self.opened:
            return
        try:
            s = os.stat(p)
        except OSError:
            self.opened[p] = None
            return
        if not stat_mod.S_ISDIR(s.st_mode):
            self.opened[p] = (s.st_size, s.st_mtime_ns)

    def list_event(self, raw: object) -> None:
        if isinstance(raw, int):
            return      # a directory already open (shutil.rmtree walks by fd)
        try:
            p = os.path.realpath(os.fsdecode(cast("str | bytes | os.PathLike[str]", raw))
                                 if raw is not None else ".")
        except (TypeError, ValueError):
            self.uncacheable.append(f"a listing of {raw!r} that names no path")
            return
        if self._checkout(p) and f"{os.sep}__pycache__" not in p and p not in self.listed:
            try:
                self.listed[p] = listing(p)
            except NoKey:
                self.listed[p] = ""

    def spawn_event(self, argv: Sequence[object], cwd: object = None) -> None:
        base = (os.fsdecode(cast("str | bytes | os.PathLike[str]", cwd))
                if isinstance(cwd, (str, bytes, os.PathLike)) else os.getcwd())
        words = [os.fsdecode(cast("str | bytes | os.PathLike[str]", a)) for a in argv
                 if isinstance(a, (str, bytes, os.PathLike))]
        # A shell's -c command (subprocess's shell=True, `bash -c ...`) names
        # what it runs inside one argument.
        shell = next((i for i, w in enumerate(words) if os.path.basename(w) in SHELLS), None)
        flag = next((i for i, w in enumerate(words)
                     if shell is not None and i > shell and re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", w)),
                    None)
        if flag is not None and flag + 1 < len(words):
            cmd = words[flag + 1]
            try:
                lex = shlex.shlex(cmd, posix=True, punctuation_chars=True)
                lex.whitespace_split = True
                toks = list(lex)
            except ValueError:
                toks = []
            # Only a plain command line is read: a cd, an expansion or a
            # second command could run a checkout file this cannot name.
            if not toks or any(t in SHELL_OPS or t in ("cd", "pushd", "popd", "exec", "source", ".")
                               or "$" in t or "`" in t for t in toks):
                self.uncacheable.append(f"a shell command this cannot read: {cmd!r}")
            words += toks
        for w in words:
            p = os.path.realpath(os.path.join(base, w))
            if self._checkout(p) and os.path.isfile(p) and p not in self.spawned:
                self.spawned[p] = _stat(p)


SHELLS = ("sh", "bash", "dash", "zsh")
SHELL_OPS = (";", "&&", "||", "|", "&", "(", ")", "<", ">", ">>", "<(", ">(", "\n")


class _State:
    """The process's one hook, and the Observers it records into: the
    active one and every one a nested session (the framework's own tests run
    one in process) stacked over -- each sees every event."""

    stack: list[Observer] = []
    hooked: bool = False
    local = threading.local()          # per thread: inside quiet()
    memo: dict[str, list[Path]] = {}   # per session: the globbed file lists


def _busy() -> bool:
    return bool(getattr(_State.local, "depth", 0))


def _hook(event: str, args: tuple[object, ...]) -> None:
    if not _State.stack or _busy():
        return
    a: list[object] = [*args, None, None, None]     # every event's arguments, padded
    for obs in _State.stack:
        _dispatch(obs, event, a[0], a[1], a[2])


def _dispatch(obs: Observer, event: str, x0: object, x1: object, x2: object) -> None:
    if event == "open":
        obs.open_event(x0, x1, x2)
    elif event in ("os.listdir", "os.scandir"):
        obs.list_event(x0)
    elif event == "subprocess.Popen":
        seq = list(cast("Sequence[object]", x1)) if isinstance(x1, (list, tuple)) else [x1]
        obs.spawn_event([x0, *seq] if x0 is not None else seq, x2)
    elif event in ("os.exec", "os.posix_spawn"):
        seq = list(cast("Sequence[object]", x1)) if isinstance(x1, (list, tuple)) else []
        obs.spawn_event([x0, *seq])
    elif event == "os.system":
        cmd = os.fsdecode(x0) if isinstance(x0, (str, bytes)) else str(x0)
        obs.spawn_event(["sh", "-c", cmd])


def observe(excluded: Iterable[Path]) -> Observer:
    """Start observing this process (installs the hook once)."""
    if not _State.hooked:
        sys.addaudithook(_hook)
        _State.hooked = True
    obs = Observer(roots=[os.path.realpath(r) for r in ROOTS],
                   excluded=[os.path.realpath(e) for e in excluded])
    # The import system listed every sys.path directory it has searched
    # (FileFinder caches the names) -- for the framework's own packages,
    # before this observer: a module added there could change an import
    # made later, inside a test.
    for d in list(sys.path_importer_cache):
        obs.list_event(d)
    _State.stack.append(obs)
    _State.memo.clear()
    return obs


def stop(obs: Observer) -> None:
    if obs in _State.stack:
        _State.stack.remove(obs)
    _State.memo.clear()


@contextmanager
def quiet() -> Generator[None]:
    """What runs inside, on this thread, is not the test's own I/O (the
    cache's reads, and stage()/put()'s writes into the share)."""
    _State.local.depth = getattr(_State.local, "depth", 0) + 1
    try:
        yield
    finally:
        _State.local.depth -= 1


def watch_share(path: str) -> None:
    """A lease's share: a write under it outside stage()/put() is uncacheable."""
    if path:
        for obs in _State.stack:
            obs.shares.add(os.path.realpath(path))


# ---------------------------------------------------------------------------
# The key.
# ---------------------------------------------------------------------------

@contextmanager
def changed_since(ns: int) -> Generator[None]:
    """sha_file, inside, refuses a file modified after @ns (the session's
    start): at the commit, a key over bytes the run may not have used is no
    key (lib/test-cache.sh 300c63af, carried to every hashed file)."""
    old = getattr(_State.local, "since", None)
    _State.local.since = ns
    try:
        yield
    finally:
        _State.local.since = old


def sha_file(p: Path | str, *, since_ok: bool = True) -> str:
    """A file's sha256; NoKey when it cannot be read, or changed while it was
    read or (under changed_since, unless @since_ok is False) since the
    session began. A staged image passes False: a bare pytest builds it
    after the start, and the commit holds it to its stage-time sha256."""
    try:
        with quiet():
            before = os.stat(p)
            digest_ = hashlib.sha256(Path(p).read_bytes()).hexdigest()
            after = os.stat(p)
    except OSError as e:
        raise NoKey(f"cannot read {p}: {e.strerror or e}") from None
    since = cast("int | None", getattr(_State.local, "since", None)) if since_ok else None
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or (
            since is not None and after.st_mtime_ns > since):
        raise NoKey(f"{p} changed during the run")
    return digest_


def _memo(name: str, fn: Callable[[], list[Path]]) -> list[Path]:
    """@fn's list, once per session (observe() clears it)."""
    if name not in _State.memo:
        _State.memo[name] = fn()
    return _State.memo[name]


def framework_files() -> list[Path]:
    return sorted(p for p in FRAMEWORK_DIR.rglob("*")
                  if p.is_file() and "__pycache__" not in p.parts)


def harness_files() -> list[Path]:
    """The bash harness, as lib/test-cache.sh's _tc_harness_files lists it
    (asked, never copied). NoKey when it cannot answer."""
    with quiet():
        p = subprocess.run(["bash", str(HARNESS_SCRIPT), "--harness"], cwd=TREE,
                           capture_output=True, text=True, check=False)
    if p.returncode != 0:
        raise NoKey(f"lib/test-cache.sh --harness failed (exit {p.returncode}): {p.stderr.strip()}")
    return [TREE / ln for ln in p.stdout.splitlines() if ln]


def environment(config: pytest.Config) -> list[str]:
    """testmon's environment fingerprint."""
    out = [f"env python={platform.python_version()}", f"env pytest={pytest.__version__}"]
    dists = {f"env plugin {d.project_name}={d.version}"
             for _p, d in config.pluginmanager.list_plugin_distinfo()}
    return out + sorted(dists)


def allow_lines() -> list[str]:
    """The env allowlist; AXL_POOL_CLI's file by content too."""
    out: list[str] = []
    for v in ENV_ALLOW:
        if v not in os.environ:
            continue
        val = os.environ[v]
        out.append(f"allow {v}={val}")
        if v == "AXL_POOL_CLI" and val:
            if "/" in val and not val.startswith("/"):
                raise NoKey(f"AXL_POOL_CLI={val} is relative (the harness refuses it)")
            import shutil
            found = shutil.which(val)
            if found is None:
                raise NoKey(f"AXL_POOL_CLI={val} names no executable file")
            out.append(f"allow AXL_POOL_CLI-file {sha_file(found)}")
    return out


def default_client() -> list[str]:
    """The pool client a lease op runs with AXL_POOL_CLI unset (Guest._cli):
    `axlvmpool` on PATH, outside the checkout, by content -- as
    lib/test-cache.sh's pool_cli. With the knob set it is allow_lines()'s."""
    if os.environ.get("AXL_POOL_CLI"):
        return []
    import shutil
    found = shutil.which("axlvmpool")
    return [f"pool-cli {sha_file(found) if found else '(none)'}"]


def conftests(test_file: Path, rootdir: Path) -> list[Path]:
    """Every conftest.py from @rootdir down to @test_file's directory."""
    out: list[Path] = []
    d = test_file.parent
    chain: list[Path] = []
    while True:
        chain.append(d)
        if d == rootdir or d == d.parent:
            break
        d = d.parent
    for c in reversed(chain):
        if (c / "conftest.py").is_file():
            out.append(c / "conftest.py")
    return out


def listing(d: str) -> str:
    """A listed directory, as the key holds it: the sha256 of its sorted
    names. NoKey when it cannot be listed."""
    try:
        with quiet():
            names = sorted(os.listdir(d))
    except OSError as e:
        raise NoKey(f"cannot list {d}: {e.strerror or e}") from None
    return hashlib.sha256("\n".join(names).encode()).hexdigest()


# The parsed options (config.option: the command line, the ini's addopts and
# PYTEST_ADDOPTS together) that change what a test does -- not the selection
# (`nodes=`), the logs or the pool.
RUN_OPTIONS = ("plugins", "override_ini", "pythonwarnings", "importmode", "axl_retry", "capture",
               "confcutdir", "noconftest", "assertmode", "strict_markers", "strict_config",
               "runxfail", "inifilename", "rootdir", "pyargs")


def run_options(option: object) -> list[str]:
    """The run's options that can change what a test does, as NAME=VALUE:
    a run given others is another key."""
    return [f"{k}={getattr(option, k, None)!r}" for k in RUN_OPTIONS]


def class_file_lines(env_text: str) -> list[str]:
    """The sha256 of each file a class argument names (a firmware image)."""
    out: list[str] = []
    for arg in env_text.splitlines():
        for tok in (arg, arg.split("=", 1)[-1]):
            p = Path(tok) if tok.startswith("/") else TREE / tok
            if tok and p.is_file():
                out.append(f"class-file {p} {sha_file(p)}")
                break
    return out


@dataclass
class Unit:
    """One CTest test: a test (its own lease), or bundled a file."""

    name: str                  # its CTest name
    nodeids: list[str]         # the tests of it this session selected
    path: Path                 # its file
    mode: str                  # pool | host


@dataclass
class Context:
    """What the run is, at the decision: the same for every unit."""

    arch: str
    rootdir: Path
    inifile: Path | None
    env: list[str]
    args: list[str]            # the options that change what runs (run_options)
    code: str | None = None    # pool mode: the decision code (None/"": none -- no key)
    agent: str | None = None   # pool mode: the agent's sha256 for the arch
    # pool mode: {class: key} -- the machine each class is NOW, as the
    # service would boot it (`axlvmpool class-keys`); None: unanswered (no key)
    class_keys: dict[str, str] | None = None


Record = dict[str, list[str]]


def key_lines(u: Unit, rec: Record, ctx: Context) -> list[str]:
    """Every component's lines for @u, from @rec (what its green run
    observed) and @ctx. NoKey when any cannot be computed."""
    lines = [f"version={VERSION}", f"name={u.name}", f"arch={ctx.arch}", f"mode={u.mode}",
             f"nodes={' '.join(sorted(u.nodeids))}", f"args={json.dumps(ctx.args)}",
             f"file {sha_file(u.path)}"]
    lines += [f"conftest {c} {sha_file(c)}" for c in conftests(u.path, ctx.rootdir)]
    lines.append(f"ini {sha_file(ctx.inifile) if ctx.inifile is not None else '-'}")
    lines += [f"framework {p.relative_to(FRAMEWORK_DIR)} {sha_file(p)}"
              for p in _memo("framework", lambda: framework_files())]
    lines += [f"data {p} {sha_file(p)}" for p in DATA_FILES]
    lines += ctx.env
    lines += allow_lines()
    lines += [f"import {p} {sha_file(p)}" for p in rec.get("imports", [])]
    lines += [f"opened {p} {sha_file(p)}" for p in rec.get("opened", [])]
    lines += [f"absent {p}" if not os.path.lexists(p) else f"present {p}" for p in rec.get("absent", [])]
    lines += [f"listed {d} {listing(d)}" for d in rec.get("listed", [])]
    lines += [f"staged {p} {sha_file(p, since_ok=False)}" for p in rec.get("staged", [])]
    spawned = rec.get("spawned", [])
    lines += [f"spawned {p} {sha_file(p)}" for p in spawned]
    if spawned:
        lines += [f"harness {p} {sha_file(p)}" for p in _memo("harness", lambda: harness_files())]
    if u.mode == "pool":
        if not ctx.code:
            raise NoKey("no pool code identity to key on")
        if not ctx.agent:
            raise NoKey(f"the pool names no agent for {ctx.arch}")
        lines += [f"pool_code={ctx.code}", f"agent={ctx.agent}", *default_client()]
        for c in rec.get("classes", []):
            name = c.split("\n", 1)[0]
            key = (ctx.class_keys or {}).get(name)
            if not key:
                raise NoKey(f"the pool gave no class key for {name}")
            lines.append(f"class-key {name} {key}")
            lines += class_file_lines(c.split("\n", 1)[1] if "\n" in c else "")
    return lines


def keyed_elsewhere(u: Unit, ctx: Context) -> set[str]:
    """The files key_lines keys by a component of their own (the test file,
    its conftests, the ini, the framework, the data): an open or import of
    one is not recorded as `opened` or `import` too, so each component alone
    carries its file -- and
    dropping one is a change the framework's own tests can see."""
    out = [u.path, *conftests(u.path, ctx.rootdir), *_memo("framework", lambda: framework_files()),
           *DATA_FILES]
    if ctx.inifile is not None:
        out.append(ctx.inifile)
    return {os.path.realpath(p) for p in out}


def digest(lines: list[str]) -> str:
    return hashlib.sha256(("\n".join(lines) + "\n").encode()).hexdigest()


# ---------------------------------------------------------------------------
# The store: <dir>/pytest/<log name>@<ARCH>@<mode>.json, and the green run's
# evidence beside it (.log).
# ---------------------------------------------------------------------------

def key_file(d: Path, u: Unit, arch: str, suffix: str = ".json") -> Path:
    """@u's key (.json) or evidence (.log) file. (Not Path.with_suffix: a
    node id holds dots.)"""
    stem = f"{u.name.replace('/', '.')}@{arch}@{u.mode}"
    if len(stem.encode()) > 200:     # a long parametrized id: NAME_MAX is 255
        stem = f"{stem[:120]}...{hashlib.sha256(stem.encode()).hexdigest()[:16]}@{arch}@{u.mode}"
    return d / "pytest" / f"{stem}{suffix}"


def load(d: Path, u: Unit, arch: str) -> tuple[str, Record, str, list[str]] | None:
    """The unit's committed key, record, evidence path and the key's lines
    (to say which moved); None: none."""
    try:
        with quiet():
            doc = json.loads(key_file(d, u, arch).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    d2 = cast("dict[str, object]", doc)
    key, rec, ev, lines = d2.get("key"), d2.get("record"), d2.get("evidence"), d2.get("lines", [])
    if not isinstance(key, str) or not isinstance(rec, dict) or not isinstance(ev, str) \
            or not isinstance(lines, list):
        return None
    out: Record = {}
    for k, v in cast("dict[str, object]", rec).items():
        if not isinstance(v, list) or not all(isinstance(x, str) for x in cast("list[object]", v)):
            return None
        out[k] = cast("list[str]", v)
    return key, out, ev, [str(x) for x in cast("list[object]", lines)]


def fresh(d: Path, u: Unit, ctx: Context, imported: Iterable[str] = ()) -> tuple[bool, str]:
    """Whether @u's inputs are its last green run's: (hit, the evidence or
    why not). @imported: the checkout modules imported by the decision (not
    keyed elsewhere) -- one the green run never imported (a fallback import
    that now finds its first choice) is a miss."""
    got = load(d, u, ctx.arch)
    if got is None:
        return False, "no key"
    key, rec, ev, old = got
    new = sorted(set(imported) - set(rec.get("imports", [])))
    if new:
        return False, f"imports {new[0]}, which its green run did not"
    try:
        lines = key_lines(u, rec, ctx)
    except NoKey as e:
        return False, str(e)
    if digest(lines) == key:
        return True, ev
    was = set(old)
    moved = next((ln for ln in lines if ln not in was), "")
    return False, f"inputs changed{f' ({moved})' if moved else ''}"


def commit(d: Path, u: Unit, rec: Record, ctx: Context, evidence: str, since_ns: int) -> str:
    """Write @u's key from @rec; "" when written, else why not (and the old
    key is gone either way). A file hashed for it that changed after
    @since_ns (the session's start) is no key."""
    why = invalidate(d, u, ctx.arch)
    if why:
        return why
    try:
        with changed_since(since_ns):
            lines = key_lines(u, rec, ctx)
    except NoKey as e:
        return str(e)
    kf, ev = key_file(d, u, ctx.arch), key_file(d, u, ctx.arch, ".log")
    doc = {"key": digest(lines), "record": rec, "evidence": str(ev), "lines": lines}
    tmp = ""
    try:
        with quiet():
            kf.parent.mkdir(parents=True, exist_ok=True)
            # The evidence first: a key is never left naming none.
            for target, text in ((ev, evidence), (kf, json.dumps(doc, indent=1))):
                fd, tmp = tempfile.mkstemp(dir=kf.parent, prefix=".tmp.")
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(text)
                os.replace(tmp, target)
                tmp = ""
    except OSError as e:
        if tmp:
            Path(tmp).unlink(missing_ok=True)
        invalidate(d, u, ctx.arch)
        return f"cannot write {kf}: {e.strerror or e}"
    return ""


def invalidate(d: Path, u: Unit, arch: str) -> str:
    """Drop @u's key and evidence; "" when done, else why not."""
    try:
        with quiet():
            for suf in (".json", ".log"):
                key_file(d, u, arch, suf).unlink(missing_ok=True)
    except OSError as e:
        return f"cannot remove {key_file(d, u, arch)}: {e.strerror or e}"
    return ""


def imports(roots: Iterable[str], excluded: Iterable[str]) -> dict[str, tuple[int, int] | None]:
    """Every checkout file the process has imported, with its stat now."""
    rs, ex = list(roots), list(excluded)
    out: dict[str, tuple[int, int] | None] = {}
    for m in list(sys.modules.values()):
        f = getattr(m, "__file__", None)
        if not isinstance(f, str):
            continue
        p = os.path.realpath(f)
        if _under(p, rs) and not _under(p, ex) and f"{os.sep}__pycache__{os.sep}" not in p:
            out[p] = _stat(p)
    return out


def unchanged_listings(seen: dict[str, str]) -> str:
    """Why a directory listed in the run cannot stand for what it listed
    ("" when every one can): its names are not the ones first listed."""
    for d, first in sorted(seen.items()):
        try:
            now = listing(d)
        except NoKey:
            now = ""
        if not first or now != first:
            return f"{d} changed during the run"
    return ""


def unchanged(seen: dict[str, tuple[int, int] | None]) -> str:
    """Why an observed input cannot stand for what the run used ("" when
    every one can): gone, appeared, or changed since it was seen."""
    for p, st in sorted(seen.items()):
        now = _stat(p)
        if st is None:
            if now is not None:
                return f"{p} appeared during the run"
            continue
        if now is None:
            return f"{p} vanished during the run"
        if now != st:
            return f"{p} changed during the run"
    return ""
