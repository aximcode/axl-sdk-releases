"""axltest.runner.run -- run ctest in a session of its own, and take it down;
the tree a run uses (made current, its temp base read); and the run's log
directory (marked, the family pruned). Standard library only.

The port of test/integration/lib/ctest-session.sh and scripts/axl-run-
retention.sh (docs/AXL-Test-Runner-Port-Design.md §4 run.py), function for
function, each named after the shell one it replaces, for both ported front
ends (`axltest test`, `axltest verify`); the shell libraries stay for
release-suite.sh, which still sources ctest-session.sh, and the tests that
drive them directly (test-ctest-session.sh).

THE SESSION. ctest does not pass a SIGTERM on to its tests, and run-one runs
each test under GNU timeout, which moves it into a process group of its own,
so neither a signal to ctest nor a group kill reaches them. A SESSION does:
everything ctest starts stays in its session unless it calls setsid itself,
and the guests that do are reaped by path (reap_pool). Here ctest is started
as its session's leader (start_new_session), so the session id IS its pid --
the shell needed `setsid --fork --wait` and a pgrep to find the ctest under
the waiter. Started as the shell starts a background job: stdin /dev/null,
SIGINT and SIGQUIT ignored.

  Sessions.start NAME OUT ENV ARGV   ctest, its output (stdout and stderr) in OUT
  Sessions.wait NAME                 its exit status (the shell's: 128+N by signal)
  Sessions.wait_any                  whichever run ends first: its name and status
  Sessions.kill NAME / kill_all      TERM the session, wait <= 10 s, KILL it
  Sessions.own NAME OWNER BASE FOREIGN   what the run's tree would clean up
  Sessions.take_down                 an interrupt: ownership asked, kill, clean
  reap_after JUNIT BASE              reap leftover guests if this run's setup ran
  reap_pool BASE                     guests (qemu-system*, virtiofsd) naming BASE
  inherited ENV                      the run settings a front end must not pass on
  tree_current / tree_base           cts_tree_current / cts_tree_base
  run_mark / run_prune / starttime   axl_run_mark / axl_run_prune / axl_run_starttime
"""
from __future__ import annotations

import fcntl
import functools
import os
import re
import shutil
import signal
import stat
import subprocess
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from axltest.runner import shell
from axltest.runner import tree as treemod

# The prefixes and names cts_inherited scrubs, in its order.
SCRUB_PREFIXES = ("AXL_IT_", "AXL_PREP_", "AXL_ONE_", "AXL_UNIT_")
# The signals a front end traps (INT, TERM, HUP).
TRAPPED = {signal.SIGINT, signal.SIGTERM, signal.SIGHUP}
SCRUB_NAMES = ("AXL_TEST_CACHE", "TEST_APPS_ONLY", "TEST_SKIP_RATCHET", "TEST_MAX_DURATION")

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_KILL_POLLS = 40          # x 0.25 s: how long a TERMed session may take
_SETUP_RUN = re.compile(r'<testcase name="integration\.tmp-setup"[^>]*status="run"')
_SETUP_ARGS = re.compile(r'.*"setup" "([^"]+)" "([^"]+)".*')

Say = Callable[[str], None]


def inherited(env: Mapping[str, str]) -> list[str]:
    """cts_inherited: the run settings @env holds that a front end must NOT
    pass on -- every AXL_IT_*, AXL_PREP_*, AXL_ONE_* and AXL_UNIT_* name
    (bash's ${!PREFIX@}: a shell variable's name, byte-sorted within each
    prefix, the prefixes in that order), then AXL_TEST_CACHE, TEST_APPS_ONLY,
    TEST_SKIP_RATCHET and TEST_MAX_DURATION when set (empty counts)."""
    names = [n for n in env if _IDENT.fullmatch(n)]
    out: list[str] = []
    for p in SCRUB_PREFIXES:
        out += sorted((n for n in names if n.startswith(p)), key=lambda s: s.encode())
    out += [n for n in SCRUB_NAMES if n in env]
    return out


def child_env(base: Mapping[str, str], unset: Sequence[str],
              assign: Sequence[str]) -> dict[str, str]:
    """`env -u U... K=V...` over @base: each of @unset dropped, then each
    K=V of @assign set in order (a later one wins)."""
    env = {k: v for k, v in base.items() if k not in set(unset)}
    for kv in assign:
        k, _, v = kv.partition("=")
        env[k] = v
    return env


# ---------------------------------------------------------------------------
# Processes: a session's members, a guest by its command line
# ---------------------------------------------------------------------------

def _stat_fields(pid: int | str) -> list[str] | None:
    """/proc/PID/stat's fields after the comm (field 3 on), or None."""
    try:
        s = Path(f"/proc/{pid}/stat").read_bytes().decode("ascii", "replace")
    except OSError:
        return None
    _, sep, rest = s.rpartition(") ")
    return rest.split() if sep else None


def session_pids(sid: int) -> list[int]:
    """`pgrep -s SID`: the live processes of session @sid (this one
    excluded). Not a zombie: ctest is this process's own child (the shell's
    was setsid's, reaped by init once the waiter died), so once killed it
    stays a zombie of session @sid until it is waited for -- and a session
    that never empties is the full 10 s wait, every time."""
    out: list[int] = []
    me = os.getpid()
    for d in os.listdir("/proc"):
        if not d.isdigit() or int(d) == me:
            continue
        f = _stat_fields(int(d))
        # Fields 3 and 6 overall, the state and the session: the first and
        # the fourth after the comm.
        if f is not None and len(f) > 3 and f[3] == str(sid) and f[0] != "Z":
            out.append(int(d))
    return out


def _signal_all(pids: Sequence[int], sig: int) -> None:
    for p in pids:
        try:
            os.kill(p, sig)
        except OSError:
            pass


def kill_session(sid: int) -> None:
    """pkill -TERM -s SID, up to 10 s for it to empty, then pkill -KILL."""
    _signal_all(session_pids(sid), signal.SIGTERM)
    for _ in range(_KILL_POLLS):
        if not session_pids(sid):
            break
        time.sleep(0.25)
    _signal_all(session_pids(sid), signal.SIGKILL)


def guest_pids(base: str) -> list[int]:
    """_guest_pids: the processes whose command line holds @base (pgrep -f,
    an ERE) AND that are guests (comm qemu-system* or virtiofsd) -- never an
    editor or a shell that merely names the path."""
    try:
        pat = re.compile(base)
    except re.error:
        pat = re.compile(re.escape(base))
    out: list[int] = []
    me = os.getpid()
    for d in os.listdir("/proc"):
        if not d.isdigit() or int(d) == me:
            continue
        try:
            cmd = Path(f"/proc/{d}/cmdline").read_bytes()
            comm = Path(f"/proc/{d}/comm").read_bytes().decode("utf-8", "replace").rstrip("\n")
        except OSError:
            continue
        line = cmd.rstrip(b"\0").replace(b"\0", b" ").decode("utf-8", "surrogateescape")
        if pat.search(line) and (comm.startswith("qemu-system") or comm == "virtiofsd"):
            out.append(int(d))
    return out


def reap_pool(base: str) -> None:
    """reap_pool: TERM every guest naming @base, wait up to 10 s, then KILL
    -- BEFORE its disks are removed, never after (a guest outliving its disk
    keeps it open as a deleted inode that tmpfs cannot reclaim)."""
    if not base:
        return
    pids = guest_pids(base)
    if not pids:
        return
    _signal_all(pids, signal.SIGTERM)
    for _ in range(_KILL_POLLS):
        pids = guest_pids(base)
        if not pids:
            return
        time.sleep(0.25)
    _signal_all(pids, signal.SIGKILL)
    time.sleep(0.2)


def reap_after(junit: Path, base: str) -> None:
    """cts_reap_after: reap a guest that outlived its test, only if THIS
    run's own setup fixture ran (its JUnit file says integration.tmp-setup
    status="run") -- another run's base sits at the same path."""
    try:
        data = junit.read_bytes().decode("utf-8", "surrogateescape")
    except OSError:
        return
    if any(_SETUP_RUN.search(line) for line in data.split("\n")):
        reap_pool(base)


# ---------------------------------------------------------------------------
# The ctest runs
# ---------------------------------------------------------------------------

def _as_background_job(mask: Iterable[signal.Signals | int]) -> None:
    """A child's start as bash starts a job `&` without job control: SIGINT
    and SIGQUIT ignored -- and the signal mask the caller had (@mask), not
    the one Sessions.start blocked the trapped signals with."""
    signal.pthread_sigmask(signal.SIG_SETMASK, mask)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGQUIT, signal.SIG_IGN)


@dataclass
class _Run:
    proc: subprocess.Popen[bytes]
    owner_file: str = ""
    tmpbase: str = ""
    foreign: str = "1"


@dataclass
class Sessions:
    """The ctest runs this process holds, by name (cts_start's CTS_PID)."""
    runs: dict[str, _Run] = field(default_factory=lambda: dict[str, _Run]())
    owned: dict[str, tuple[str, str, str]] = field(
        default_factory=lambda: dict[str, tuple[str, str, str]]())

    def own(self, name: str, owner_file: str, tmpbase: str, foreign: str) -> None:
        """cts_own: what run @name's tree would clean up -- its owner record
        and its temp base, unless the base is FOREIGN ("1"). Called BEFORE
        start: a signal right after the start must already know."""
        self.owned[name] = (owner_file, tmpbase, foreign)

    def start(self, name: str, out: Path, env: Mapping[str, str], argv: Sequence[str],
              cwd: Path | None = None) -> int:
        """cts_start: @argv (ctest, found on @env's PATH) in a session of its
        own, stdout and stderr to @out; its pid (= its session's id)."""
        # The trapped signals are BLOCKED from the fork until the run is held:
        # one arriving in between would leave a ctest no take-down knows of.
        # The descriptors the caller left open pass through, as bash's did
        # (close_fds=False: a jobserver, a status fd); Python's own are not
        # inheritable.
        mask = signal.pthread_sigmask(signal.SIG_BLOCK, TRAPPED)
        try:
            with open(out, "wb") as f:
                proc = subprocess.Popen(list(argv), env=dict(env), cwd=cwd,
                                        stdin=subprocess.DEVNULL, stdout=f,
                                        stderr=subprocess.STDOUT, start_new_session=True,
                                        close_fds=False,
                                        preexec_fn=functools.partial(_as_background_job, mask))
            owner, base, foreign = self.owned.get(name, ("", "", "1"))
            self.runs[name] = _Run(proc, owner, base, foreign)
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, mask)
        return proc.pid

    def pid(self, name: str) -> int | None:
        """The run's ctest pid, while it is held."""
        r = self.runs.get(name)
        return r.proc.pid if r is not None else None

    def wait(self, name: str) -> int:
        """cts_wait: wait for the run; its exit status as the shell gives it
        (128+N for a death by signal N)."""
        # Held while it is waited for: an interrupt then still takes it down.
        rc = self.runs[name].proc.wait()
        self.runs.pop(name, None)
        return shell.status(rc)

    def wait_any(self) -> tuple[str, int] | None:
        """cts_wait_any: wait for whichever held run ends first -- its name
        and its status, as wait gives it; None when none is held. Each run's
        end is its own: waiting in a fixed order would time every later run
        to the earlier one's end. Held while waited for, as wait holds one."""
        while self.runs:
            for name, r in list(self.runs.items()):
                rc = r.proc.poll()
                if rc is not None:
                    self.runs.pop(name, None)
                    return name, shell.status(rc)
            try:
                # Blocks until a child ends (not reaped: poll() above reaps it
                # as its own); interrupted by a trapped signal, as `wait -n`.
                os.waitid(os.P_ALL, 0, os.WEXITED | os.WNOWAIT)
            except ChildProcessError:
                pass
            # A child that is none of these runs would wake the wait at once.
            time.sleep(0.01)
        return None

    def kill(self, name: str) -> None:
        """cts_kill: TERM the ctest, then its whole session, then KILL what
        is left after 10 s. Held until it is gone: a take-down that a
        second signal interrupted would otherwise find nothing to KILL."""
        r = self.runs.get(name)
        if r is None:
            return
        try:
            r.proc.send_signal(signal.SIGTERM)
        except OSError:
            pass
        kill_session(r.proc.pid)
        try:
            r.proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass
        self.runs.pop(name, None)

    def kill_all(self) -> None:
        """cts_kill_all: every run still held."""
        for name in list(self.runs):
            self.kill(name)

    def take_down(self) -> None:
        """cts_take_down: an interrupt's cleanup, for every run still held --
        which runs this process OWNS (the owner record names its ctest) asked
        BEFORE the kill; every run killed; then, for an owned run only, its
        guests reaped, its temp base (never a FOREIGN one) and owner record
        removed, as the cleanup fixture would have.

        Ownership is asked again for each run right after ITS kill, before its
        guests are reaped, and once more after the reap, before its base and
        record are removed: a kill can take its 10 s grace and a reap up to
        ~10 s more, and a run whose tree went idle meanwhile may have had it
        claimed by another run, whose record and base then sit at the same
        paths. (bash asked once, before every kill.) What is NOT closed: a
        claim that lands DURING the reap can have its first guests matched by
        the reap's base path before the second ask sees it."""
        owned = [name for name, r in self.runs.items() if _owns(r)]
        for name in list(self.runs):
            r = self.runs[name]
            self.kill(name)
            if name not in owned or not _owns(r):
                continue
            reap_pool(r.tmpbase)
            if not _owns(r):
                continue
            if r.foreign == "0" and r.tmpbase:
                shutil.rmtree(r.tmpbase, ignore_errors=True)
            try:
                os.unlink(r.owner_file)
            except OSError:
                pass


def _owns(r: _Run) -> bool:
    """@r's owner record names its ctest (the tree is still that run's)."""
    if not r.owner_file:
        return False
    try:
        rec = Path(r.owner_file).read_bytes().replace(b"\0", b"").rstrip(b"\n")
    except OSError:
        return False
    return rec == str(r.proc.pid).encode()


# ---------------------------------------------------------------------------
# The tree
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TreeBase:
    """cts_tree_base's answer: the temp base and owner record the tree's
    setup fixture is handed, whether the base is FOREIGN (the caller's own),
    and the raw `Test command:` line they were read from ("" when none)."""
    base: str
    owner: str
    foreign: str
    raw: str

    @property
    def ok(self) -> bool:
        """Both were read."""
        return bool(self.base and self.owner)


def tree_base(tree: Path, env: Mapping[str, str],
              preexec: Callable[[], None] | None = None) -> TreeBase:
    """cts_tree_base: `ctest --test-dir TREE -N -V -R '^integration\\.tmp-setup$'`
    in @env (its stderr dropped), its first `Test command:` line read.
    @preexec runs in the child before it executes (its signal mask)."""
    try:
        r = subprocess.run(["ctest", "--test-dir", str(tree), "-N", "-V", "-R",
                            r"^integration\.tmp-setup$"], env=dict(env), stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, check=False, preexec_fn=preexec)
        text = r.stdout.decode("utf-8", "surrogateescape")
    except OSError:
        text = ""
    tb = next((line for line in text.split("\n") if "Test command:" in line), "")
    m = _SETUP_ARGS.match(tb)
    base, owner = (m.group(1), m.group(2)) if m else ("", "")
    return TreeBase(base, owner, "1" if '"--foreign"' in tb else "0", tb)


def tree_current(tree: Path, preset: str, repo: Path, log: Path, who: str,
                 out: Say, err: Say) -> bool:
    """cts_tree_current: configure @tree (`cmake --preset PRESET` from @repo,
    the PATH's cmake) when it has no registration, one OLDER than its
    template, or one a foreign cmake made (then --fresh, its build.ninja and
    registration removed first) -- under the tree's build lock, asked again
    once it is held. Says so on stdout through @out; False, said on stderr
    through @err, on failure. The pinned cmake must already be first on PATH
    (tree.use_pinned_cmake)."""
    now = shutil.which("cmake", path=os.environ.get("PATH", ""))
    if now is None:
        # Unreachable after use_pinned_cmake, which put one there.
        err(f"{who}: no cmake on PATH to configure {tree} with")
        return False
    # The PATH's cmake as the pin (axl_cmake_tree_foreign compares with
    # `command -v cmake`); a version that cannot be read matches no cmake, so
    # a tree another one configured reads foreign, as the shell's did.
    try:
        version = treemod.pinned_version(repo)
    except treemod.PinError:
        version = ""
    pin = treemod.PinnedCMake(version, Path(now).parent)

    def foreign() -> str | None:
        was = treemod.tree_foreign(tree, pin)
        return None if was is None else str(was)

    def ok() -> bool:
        return treemod.tree_current(tree, repo, pin)

    if ok():
        return True
    try:
        tree.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    try:
        lock = open(f"{tree}.axl-build.lock", "w")   # noqa: SIM115 -- held to the end, below
    except OSError:
        err(f"{who}: cannot lock {tree}.axl-build.lock to configure {tree}")
        return False
    with lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        if ok():
            return True
        was = foreign()
        fresh: list[str] = []
        if was is not None:
            out(f"{who}: {tree} was configured by {was}, not the pinned {now} -- reconfiguring it --fresh")
            for f in ("build.ninja", "CTestTestfile.cmake", "axl-integration-ctest.cmake"):
                try:
                    os.unlink(tree / f)
                except OSError:
                    pass
            fresh = ["--fresh"]
        else:
            out(f"{who}: configuring {tree} (cmake --preset {preset})...")
        try:
            with open(log, "wb") as f:
                rc = shell.status(subprocess.run(["cmake", *fresh, "--preset", preset],
                                                 cwd=repo, stdout=f, stderr=subprocess.STDOUT,
                                                 check=False).returncode)
        except OSError:
            rc = 127
    if rc != 0:
        err(f"{who}: cannot configure {tree} -- see {log}")
        return False
    # configure_file leaves an UNCHANGED output as it was, mtime included.
    reg = tree / "axl-integration-ctest.cmake"
    try:
        reg.touch()
    except OSError as e:
        err(f"touch: cannot touch '{reg}': {e.strerror}")
        return False
    return True


# ---------------------------------------------------------------------------
# The run's log directory
# ---------------------------------------------------------------------------

def starttime(pid: int | str) -> str | None:
    """axl_run_starttime: a process's start time (/proc/PID/stat field 22,
    clock ticks since boot), None when it is gone. A string pid is used as
    written (`007` names no process)."""
    f = _stat_fields(pid)
    return f[19] if f is not None and len(f) > 19 else None


def run_mark(d: Path, tree_root: str) -> None:
    """axl_run_mark: mark @d as @tree_root's run, owned by this process."""
    me = os.getpid()
    (d / ".axl-run").write_text(f"tree={tree_root}\npid={me}\nstart={starttime(me) or ''}\n")


def _marker_field(path: Path, key: str) -> str | None:
    try:
        text = path.read_bytes().decode("utf-8", "surrogateescape")
    except OSError:
        return None
    lines = text.split("\n")
    for line in lines[:-1] if not text.endswith("\n") else lines:
        if line.startswith(f"{key}="):
            return line.partition("=")[2]
    return None


def run_prune(base: Path, family: str, keep: int, length: int, tree_root: str) -> None:
    """axl_run_prune: keep the newest @keep of @base/@family.<@length chars>
    that are @tree_root's marked runs; remove an older one only when its
    owner is gone (pid and start time no longer match). A symlink, a marker
    that is not a regular file, or another user's is never touched."""
    if not base.is_dir() or base.is_symlink():
        return
    me = os.geteuid()
    mine: list[tuple[int, str]] = []
    try:
        entries = sorted(os.listdir(base))
    except OSError:
        return
    for name in entries:
        if not name.startswith(f"{family}."):
            continue
        rest = name[len(family) + 1:]
        if len(rest) != length or "\n" in rest:
            continue
        d = base / name
        m = d / ".axl-run"
        try:
            ds, ms = os.lstat(d), os.lstat(m)
        except OSError:
            continue
        if not (stat.S_ISDIR(ds.st_mode) and ds.st_uid == me and stat.S_ISREG(ms.st_mode)
                and ms.st_uid == me):
            continue
        if _marker_field(m, "tree") != tree_root:
            continue
        mine.append((int(ms.st_mtime), str(d)))
    for i, (_, d) in enumerate(sorted(mine, reverse=True), start=1):
        if i <= keep:
            continue
        pid = _marker_field(Path(d) / ".axl-run", "pid")
        start = _marker_field(Path(d) / ".axl-run", "start")
        if pid is not None and re.fullmatch(r"[0-9]+", pid) \
                and (starttime(pid) or "") == (start or ""):
            continue   # its owner is still running
        shutil.rmtree(d, ignore_errors=True)
