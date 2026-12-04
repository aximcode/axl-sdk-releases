"""A build tree, as the runner sees it: its ctest, the pinned CMake, its
registered tests, whether it is configured (and by whom), and its owner
record. Standard library only.

Each answer is the shell's own, ported (docs/AXL-Test-Runner-Port-Design.md
§4 tree.py), and test_runner_tree.py holds the ones the shell still answers
to PARITY with the shell function, run on the same fixture:

- pinned_cmake: axl_use_pinned_cmake's lookup (scripts/axl-cmake-pin.sh),
  without its install. It never downloads: when the pin is absent it raises
  PinError naming the install command.
- use_pinned_cmake: axl_use_pinned_cmake itself, install included -- what a
  Python entry point that runs cmake or ctest calls first (`axltest test`;
  test-pinned-cmake.sh holds it to that, as it holds the shell's).
- tree_ctest: the ctest that configured the tree (CMakeCache.txt's
  CMAKE_CTEST_COMMAND, as affected-tests.py and check-test-est.py read it),
  else the pinned one -- which is what ctest-session.sh's bare `ctest` is
  once axl_use_pinned_cmake has put the pin first on PATH.
- list_tests: ONE lister (§6 S4): `ctest --show-only=json-v1` with the
  TREE's ctest and AXL_IT_POOL=off, so a listing never waits on the pool.
- tree_configured, tree_foreign, tree_current: CMakeCache.txt present;
  axl_cmake_tree_foreign (configured by a cmake that is not the pin, the
  "reconfigure it --fresh" rule); ctest-session.sh's _cts_tree_ok.
- read_owner, tree_busy: the tree's owner record (lib/ctest-tmpbase.sh
  writes it, `<pid>\\n`) read as ctest-session.sh's cts_tree_busy reads it.
"""
from __future__ import annotations

import fcntl
import json
import os
import platform
import re
import shutil
import subprocess
from collections.abc import Callable, Mapping, MutableMapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

# What the lister sets over the caller's environment (§6 S4): a listing under
# AXL_IT_POOL=auto can stop to ask the pool, and the pool mode changes what
# the registration holds (off, unset and auto each register other fixtures).
LISTER_ENV: Mapping[str, str] = {"AXL_IT_POOL": "off"}
# ...and what a SELECTOR's listing drops besides (§6 S4): a stub test
# directory left exported in a shell must not become the universe. The
# runner keeps them -- a stub run lists its stubs on purpose.
SELECTION_DROP: tuple[str, ...] = ("AXL_IT_DIR", "AXL_PYTEST_DIR", "RUN_PROJECT_DIR")

# bash's kill builtin takes a pid only when it fits pid_t.
_PID_MAX = 2**31 - 1
# A --version answer that never comes is a cmake that is not the pin.
_VERSION_TIMEOUT_S = 30


class TreeError(Exception):
    """A tree question that could not be answered; the message says why."""


class PinError(TreeError):
    """The pinned CMake is not where axl_use_pinned_cmake would find it."""


@dataclass(frozen=True)
class PinnedCMake:
    """The pinned CMake: its version and the bin/ holding its cmake and ctest."""
    version: str
    bin_dir: Path

    @property
    def cmake(self) -> Path:
        """The pinned cmake."""
        return self.bin_dir / "cmake"

    @property
    def ctest(self) -> Path:
        """The pinned ctest."""
        return self.bin_dir / "ctest"


@dataclass(frozen=True)
class CTestEntry:
    """One registered test from `ctest --show-only=json-v1`: the properties
    the runner reads by name, and every property as listed. A list-valued
    property given as a scalar reads as a one-element tuple."""
    name: str
    command: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()
    environment: tuple[str, ...] = ()
    fixtures_required: tuple[str, ...] = ()
    fixtures_setup: tuple[str, ...] = ()
    depends: tuple[str, ...] = ()
    cost: float | None = None
    processors: int | None = None
    properties: Mapping[str, object] = field(default_factory=dict[str, object])


@dataclass(frozen=True)
class OwnerRecord:
    """A tree's owner record as cts_tree_busy reads it. @text is the content
    as `$(cat FILE)` gives it (NULs dropped, trailing newlines stripped), None
    when it cannot be read; @pid is set when @text is all ASCII digits and fits
    pid_t; @live when `kill -0 PID` succeeds -- which includes 0 (it signals
    the caller's own process group), and excludes a live process of another
    user (EPERM)."""
    path: Path
    text: str | None
    pid: int | None
    live: bool


# ---------------------------------------------------------------------------
# The pinned CMake
# ---------------------------------------------------------------------------

def pinned_version(repo: Path) -> str:
    """The pinned CMake version, from @repo's scripts/ci-cmake.sh --version
    (the one copy of it). Raises PinError when that cannot run."""
    script = repo / "scripts" / "ci-cmake.sh"
    try:
        r = subprocess.run([str(script), "--version"], capture_output=True, text=True,
                           check=False)
    except OSError as e:
        raise PinError(f"cannot read the pinned CMake version from {script}: {e.strerror}") from None
    v = r.stdout.strip()
    if r.returncode != 0 or not v:
        raise PinError(f"cannot read the pinned CMake version from {script} (exit {r.returncode})")
    return v


def first_line(argv: list[str], env: Mapping[str, str]) -> str:
    """The first line @argv prints, as `$(cmd 2>/dev/null | head -1)`; "" when
    it cannot run."""
    try:
        r = subprocess.run(argv, env=dict(env), capture_output=True, text=True, errors="replace",
                           timeout=_VERSION_TIMEOUT_S, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.partition("\n")[0]


def _reports(bindir: Path, version: str, env: Mapping[str, str]) -> bool:
    """@bindir's cmake AND ctest are executable and report @version
    (_axl_reports_pinned)."""
    cm, ct = bindir / "cmake", bindir / "ctest"
    return (os.access(cm, os.X_OK) and os.access(ct, os.X_OK)
            and first_line([str(cm), "--version"], env) == f"cmake version {version}"
            and first_line([str(ct), "--version"], env) == f"ctest version {version}")


def pinned_cmake(repo: Path, env: Mapping[str, str] | None = None) -> PinnedCMake:
    """The pinned CMake, found as axl_use_pinned_cmake finds it in @env
    (default: this process's environment):
    1. PATH's cmake and ctest, when both report the pinned version and sit in
       one directory (CI after ci-cmake.sh; a nested entry point);
    2. else the per-user install,
       ${XDG_CACHE_HOME:-$HOME/.cache}/axl-sdk/cmake/<v>/cmake-<v>-linux-<machine>/bin,
       when its cmake and ctest report the version.

    Raises PinError when neither holds -- naming the command that installs it
    -- or when there is no cache root. Never installs, never creates a
    directory.
    """
    e = os.environ if env is None else env
    v = pinned_version(repo)
    path = e.get("PATH", "")
    cur, ctst = shutil.which("cmake", path=path), shutil.which("ctest", path=path)
    if cur and ctst and Path(cur).parent == Path(ctst).parent and _reports(Path(cur).parent, v, e):
        return PinnedCMake(version=v, bin_dir=Path(cur).parent)
    xdg, home = e.get("XDG_CACHE_HOME", ""), e.get("HOME", "")
    if not xdg and not home:
        raise PinError(f"neither XDG_CACHE_HOME nor HOME is set -- nowhere to keep the pinned "
                       f"CMake {v}")
    base = Path(xdg or f"{home}/.cache") / "axl-sdk" / "cmake" / v
    bindir = base / f"cmake-{v}-linux-{platform.machine()}" / "bin"
    if _reports(bindir, v, e):
        return PinnedCMake(version=v, bin_dir=bindir)
    raise PinError(f"the pinned CMake {v} is not installed (no cmake and ctest reporting it on "
                   f"PATH or in {bindir}); install it: {repo / 'scripts' / 'ci-cmake.sh'} install "
                   f"{base} (or run scripts/axl-build.sh once)")


def use_pinned_cmake(repo: Path, env: MutableMapping[str, str],
                     err: Callable[[str], None]) -> bool:
    """axl_use_pinned_cmake (scripts/axl-cmake-pin.sh), ported: make the
    pinned cmake and ctest the first on @env's PATH, installing them into the
    per-user cache through `@repo/scripts/ci-cmake.sh install` on first use,
    under the same per-user lock and with the same one-line notice.

    - Already first on PATH (both report the pin, from one directory): @env
      is left alone and nothing is said.
    - Else ${XDG_CACHE_HOME:-$HOME/.cache}/axl-sdk/cmake/<v>/cmake-<v>-linux-
      <machine>/bin, installed when it does not report the pin, is put first.
    - False, each line said through @err exactly as the shell helper says it,
      when the version cannot be read, there is no cache root, or the install
      fails -- never a fall-back to another cmake.

    @repo is the checkout whose scripts/ holds ci-cmake.sh (the helper's own
    directory), as written, not resolved: its messages name it so."""
    scripts = repo / "scripts"
    ci = scripts / "ci-cmake.sh"
    try:
        r = subprocess.run([str(ci), "--version"], env=dict(env), stdout=subprocess.PIPE,
                           encoding="utf-8", errors="surrogateescape", check=False)
        v, ok = r.stdout.rstrip("\n"), r.returncode == 0
    except OSError:
        v, ok = "", False
    if not ok:
        err(f"axl: cannot read the pinned CMake version from {ci}")
        return False
    path = env.get("PATH", "")
    cur, ctst = shutil.which("cmake", path=path), shutil.which("ctest", path=path)
    if cur and ctst and _reports(Path(cur).parent, v, env) \
            and Path(ctst).parent == Path(cur).parent:
        return True
    xdg, home = env.get("XDG_CACHE_HOME", ""), env.get("HOME", "")
    if not xdg and not home:
        err(f"axl: neither XDG_CACHE_HOME nor HOME is set -- nowhere to keep the pinned CMake {v}")
        return False
    base = f"{xdg or home + '/.cache'}/axl-sdk/cmake/{v}"
    bindir = f"{base}/cmake-{v}-linux-{platform.machine()}/bin"
    if not _cache_install(ci, v, base, bindir, env, err):
        if cur:
            was = first_line([cur, "--version"], env)
            err(f"axl: refusing to fall back to {cur} ({was}): CI and the release build with {v}.")
        else:
            err(f"axl: refusing to go on without it: CI and the release build with {v}.")
        err(f"axl: retry: {ci} install {base}")
        return False
    env["PATH"] = f"{bindir}:{path}"
    return True


def _cache_install(ci: Path, v: str, base: str, bindir: str, env: Mapping[str, str],
                   err: Callable[[str], None]) -> bool:
    """_axl_cmake_cache_install for the pinned CMake: @bindir holds a cmake
    and ctest reporting @v, installed into @base under @base.lock when it did
    not. On failure the two lines saying what failed, and False."""
    if _reports(Path(bindir), v, env):
        return True
    try:
        os.makedirs(base, exist_ok=True)
    except OSError as e:
        err(f"mkdir: cannot create directory '{base}': {e.strerror}")
        err(f"axl: cannot create {base}")
        return False
    try:
        lock = open(f"{base}.lock", "w")   # noqa: SIM115 -- held to the end, below
    except OSError:
        err(f"axl: cannot lock {base}.lock to install the pinned CMake {v}")
        return False
    with lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        if _reports(Path(bindir), v, env):   # another one may have finished it
            return True
        err(f"axl: installing the pinned CMake {v} (first use) into {base} -- ~50 MB, once per user")
        try:
            r = subprocess.run([str(ci), "install", base], env=dict(env),
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                               encoding="utf-8", errors="surrogateescape", check=False)
            rc, text = r.returncode, r.stderr.rstrip("\n")
        except OSError as e:
            rc, text = 127, f"{ci}: {e.strerror}"
        if rc == 0 and not _reports(Path(bindir), v, env):
            rc, text = 1, f"ci-cmake.sh: installed, but {bindir} does not hold a cmake and ctest reporting {v}"
    if rc != 0:
        err(f"axl: could not install the pinned CMake {v} into {base}:")
        err(text.split("\n")[-1])
        return False
    return True


# ---------------------------------------------------------------------------
# The tree's cache, its ctest, and the configure checks
# ---------------------------------------------------------------------------

def cache_value(tree: Path, key: str) -> str | None:
    """@key's value in @tree/CMakeCache.txt (its first `KEY:INTERNAL=` line,
    as `sed -n 's/^KEY:INTERNAL=//p' | head -1` reads it); None when the
    cache is unreadable, has no such line, or the value is empty."""
    try:
        text = (tree / "CMakeCache.txt").read_bytes().decode("utf-8", "surrogateescape")
    except OSError:
        return None
    prefix = f"{key}:INTERNAL="
    for line in text.split("\n"):
        if line.startswith(prefix):
            return line[len(prefix):] or None
    return None


def tree_configured(tree: Path) -> bool:
    """@tree holds a CMakeCache.txt."""
    return (tree / "CMakeCache.txt").is_file()


def tree_ctest(tree: Path, pin: PinnedCMake | None) -> Path:
    """The ctest to run on @tree: the one that configured it
    (CMAKE_CTEST_COMMAND), else @pin's. Raises TreeError when there is
    neither."""
    v = cache_value(tree, "CMAKE_CTEST_COMMAND")
    if v is not None:
        return Path(v)
    if pin is not None:
        return pin.ctest
    raise TreeError(f"{tree} names no ctest (CMakeCache.txt has no CMAKE_CTEST_COMMAND) and no "
                    f"pinned CMake was given")


def tree_foreign(tree: Path, pin: PinnedCMake) -> Path | None:
    """The cmake that configured @tree when it is FOREIGN, else None
    (axl_cmake_tree_foreign with @pin first on PATH): foreign when the cache
    names a cmake that is neither @pin's (through any symlink) nor another
    binary reporting the pinned version -- one that is gone or reports
    another version is foreign, because ninja's regeneration edge runs
    exactly it. No cache, or no CMAKE_COMMAND, is not foreign."""
    was = cache_value(tree, "CMAKE_COMMAND")
    if was is None:
        return None
    if Path(was).resolve() == pin.cmake.resolve():
        return None
    if first_line([was, "--version"], os.environ) == f"cmake version {pin.version}":
        return None
    return Path(was)


def newer(a: Path, b: Path) -> bool:
    """bash's `A -nt B`: A exists, and B does not or is older (nanoseconds)."""
    try:
        ma = a.stat().st_mtime_ns
    except OSError:
        return False
    try:
        return ma > b.stat().st_mtime_ns
    except OSError:
        return True


def tree_current(tree: Path, repo: Path, pin: PinnedCMake) -> bool:
    """@tree needs no configure (ctest-session.sh's _cts_tree_ok): not
    foreign, a CTestTestfile.cmake, and its registration
    (axl-integration-ctest.cmake) no older than @repo's template
    (cmake/AxlIntegrationTests.cmake.in)."""
    return (tree_foreign(tree, pin) is None
            and (tree / "CTestTestfile.cmake").is_file()
            and not newer(repo / "cmake" / "AxlIntegrationTests.cmake.in",
                           tree / "axl-integration-ctest.cmake"))


# ---------------------------------------------------------------------------
# The listing
# ---------------------------------------------------------------------------

def lister_argv(ctest: Path, tree: Path) -> list[str]:
    """The listing command: @ctest on @tree, nothing run."""
    return [str(ctest), "--test-dir", str(tree), "-N", "--show-only=json-v1"]


def selection_env(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment a selector lists a tree in (which-gates,
    affected-tests: §6 S4): @env (default: this process's) without
    SELECTION_DROP, with LISTER_ENV over it."""
    base = os.environ if env is None else env
    return {**{k: v for k, v in base.items() if k not in SELECTION_DROP}, **LISTER_ENV}


def list_tests(tree: Path, *, pin: PinnedCMake | None = None,
               env: Mapping[str, str] | None = None) -> list[CTestEntry]:
    """@tree's registered tests, as registered (order kept): tree_ctest's
    ctest (@pin only as its fallback), in @env (default: this process's)
    with LISTER_ENV over it. Anything else the registration reads from the
    environment (AXL_IT_DIR, AXL_PYTEST_DIR) is the caller's to set or drop.
    Raises TreeError when ctest cannot run, fails, or prints no listing."""
    ctest = tree_ctest(tree, pin)
    run_env = {**(os.environ if env is None else env), **LISTER_ENV}
    try:
        r = subprocess.run(lister_argv(ctest, tree), env=run_env, capture_output=True,
                           encoding="utf-8", errors="surrogateescape", check=False)
    except OSError as e:
        raise TreeError(f"cannot run {ctest}: {e.strerror}") from None
    if r.returncode != 0:
        raise TreeError(f"cannot list {tree}'s tests ({ctest} -N --show-only=json-v1, exit "
                        f"{r.returncode}): {r.stderr.strip()[-300:]}")
    return parse_listing(r.stdout, f"ctest's listing of {tree}")


def _as_dict(x: object) -> dict[str, object] | None:
    return cast("dict[str, object]", x) if isinstance(x, dict) else None


def _as_list(x: object) -> list[object] | None:
    return cast("list[object]", x) if isinstance(x, list) else None


def _strs(v: object) -> tuple[str, ...]:
    items = _as_list(v)
    return tuple(str(i) for i in items) if items is not None else (str(v),)


def _number(v: object) -> float | None:
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else None


def parse_listing(text: str, where: str) -> list[CTestEntry]:
    """The tests of a `ctest --show-only=json-v1` document (ctestInfo 1.x);
    @where names it in errors. Raises TreeError on anything else."""
    def bad(why: str) -> TreeError:
        return TreeError(f"the listing ({where}) {why}")

    try:
        doc = _as_dict(json.loads(text))
    except json.JSONDecodeError:
        raise bad("is not JSON") from None
    if doc is None or doc.get("kind") != "ctestInfo":
        raise bad("is not a ctestInfo document")
    ver = _as_dict(doc.get("version")) or {}
    if ver.get("major") != 1:
        raise bad(f"is ctestInfo version {ver.get('major')}, not 1")
    tests = _as_list(doc.get("tests"))
    if tests is None:
        raise bad("has no tests list")
    out: list[CTestEntry] = []
    for i, raw in enumerate(tests):
        t = _as_dict(raw)
        name = t.get("name") if t is not None else None
        if t is None or not isinstance(name, str):
            raise bad(f"test {i} has no name")
        props: dict[str, object] = {}
        for p in _as_list(t.get("properties")) or []:
            pd = _as_dict(p)
            pname = pd.get("name") if pd is not None else None
            if pd is None or not isinstance(pname, str) or "value" not in pd:
                raise bad(f"test {name}: a property is not a name/value pair")
            props[pname] = pd["value"]
        procs = _number(props.get("PROCESSORS"))
        out.append(CTestEntry(
            name=name,
            command=_strs(t["command"]) if "command" in t else (),
            labels=_strs(props["LABELS"]) if "LABELS" in props else (),
            environment=_strs(props["ENVIRONMENT"]) if "ENVIRONMENT" in props else (),
            fixtures_required=(_strs(props["FIXTURES_REQUIRED"])
                               if "FIXTURES_REQUIRED" in props else ()),
            fixtures_setup=_strs(props["FIXTURES_SETUP"]) if "FIXTURES_SETUP" in props else (),
            depends=_strs(props["DEPENDS"]) if "DEPENDS" in props else (),
            cost=_number(props.get("COST")),
            processors=int(procs) if procs is not None else None,
            properties=props))
    return out


# ---------------------------------------------------------------------------
# The owner record
# ---------------------------------------------------------------------------

def owner_record_path(tree: Path, *, stub: bool = False) -> Path:
    """@tree's owner record (the registration's `.run-owner`): under
    integration-logs/, or integration-logs-stub/ for a stub test directory
    (run-integration.sh's RUN_INTEGRATION_DIR)."""
    return tree / ("integration-logs-stub" if stub else "integration-logs") / ".run-owner"


def _alive(pid: int) -> bool:
    """`kill -0 PID` succeeds."""
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError, OverflowError):
        return False
    return True


def read_owner(path: Path) -> OwnerRecord:
    """The owner record at @path, read as cts_tree_busy reads it."""
    try:
        data = path.read_bytes()
    except OSError:
        return OwnerRecord(path=path, text=None, pid=None, live=False)
    raw = data.replace(b"\0", b"").rstrip(b"\n")
    text = raw.decode("utf-8", "surrogateescape")
    # 0 is no owner (design §5 trap 13): `kill -0 0` signals the caller's
    # own process group, so it read as live and the tree as busy forever.
    pid = (int(raw) if re.fullmatch(rb"[0-9]+", raw) and 0 < int(raw) <= _PID_MAX
           else None)
    return OwnerRecord(path=path, text=text, pid=pid, live=pid is not None and _alive(pid))


def tree_busy(owner_file: Path) -> str | None:
    """cts_tree_busy: the record's text when it names a live process (one run
    per tree: ask before anything touches the tree), else None."""
    rec = read_owner(owner_file)
    return rec.text if rec.live else None
