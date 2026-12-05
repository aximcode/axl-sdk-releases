"""ssh_selftest.py -- ssh-server-selftest.efi, the AxlSsh library's server
fixture, run on a leased guest and judged from the host: the core of
test/integration/lib/ssh-hostile-lib.sh's hostile_boot and hostile_finish.

THE FIXTURE serves SSH on guest port 2222 until a timer quits its loop, then
tears down and prints `SERVER: DONE`, its heap's verdict and its leak
verdict. It is ONE agent line run on the console (its SERVER: lines are the
evidence, read from the serial log) on a thread of its own, so the host can
drive peers at it while it runs.

ITS DEADLINE is the ceiling, summed from the selected scenarios' budgets (the
longest passing run of each) plus BASE_SEC: the heartbeat window, the wait for
`ssh: listening`, and margin. A passing run never waits for it: finish()
connects to the fixture's control port (2299, a plain AxlTcp listener), the
fixture prints SERVER: FINISH-ARMED and arms a FINISH_SEC one-shot, and THAT
timer quits the loop. So "the loop ran a one-shot timer and returned" is
still proved, and the deadline ending the loop instead is a failure.

finish() is every boot's teardown verdict (lib/ssh-hostile-lib.sh's argument
for each check is kept beside it):
  the heartbeat advances over 6 s (a loop stuck in a callback stops it);
  the loop quits on the finish timer, never the deadline;
  one SERVER: PRINCIPAL-RELEASED per login the HOST saw succeed (the
    fixture's hooks give every login a principal: too few is a leak, too
    many a double release);
  SERVER: MEM-CORRUPTION 0 (a use-after-free write that did not crash);
  conn_drop never re-entered (the tripwire refuses the nested drop, so
    nothing else can see one);
  exactly one leak verdict, clean, and no leak report.

ending="deadline" is the other ending (hostile_wait_deadline, and the
bash's SSH_HOSTILE_ABUSE=0 control): no finish signal; the fixture's own
deadline must quit the loop -- SERVER: DEADLINE once, SERVER: DONE once, no
SERVER: FINISH -- waited for as long as the deadline has left plus the
teardown's 20 s. It skips the heartbeat window, whose 6 s would straddle a
deadline meant to fire (the deadline's timer firing is itself the loop
dispatching). census=False drops the principal census for a test whose
logins the host cannot see (ssh(1) prints `Authenticated to` only at -v,
and a test that measures default-level stderr cannot add it).

finish(hook_depth=N) adds the fixture's teardown count of the most hooks
ever on the stack at once (SERVER: HOOK-DEPTH-MAX), for a test whose
precondition proves hooks were delivered to overlap. NOT PORTED from the
bash lib: SSH_HOSTILE_ONLY and the parts' scenario-order checks (a test
asserts at import that its own parts cover its scenarios, in order). (Extra
forwards are `forwards=`, the
askpass helper `askpass_env`/`pw_try`, and `pw_start` in a `pw_clients`
block for a login run in the background; the load witness is
axltest.load_witness, and a test's UNJUDGED a skip taken after finish().)

Every connection reaches the guest from QEMU's host address, HOST_AS_SEEN;
the server exempts it from penalties unless a test says otherwise.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import IO, Literal

import pytest

from axltest.guest import Guest
from axltest.plugin import unjudged
from axltest.run import CLEAN_VERDICT_RE, HEAP_CORRUPT_RE, LEAK_MARKER, GuestError, Run
from axltest.ssh import PEER, Peer, peer_adjust, peer_tool, ssh_keypair

__all__ = ["askpass_environ", "audit_line", "audit_text_count", "BASE_SEC", "CAP_LINE",
           "chan_adjust", "chan_data", "chan_open", "chan_req", "credentials",
           "deadline_ending_ok", "deadline_left_s", "deadline_ms", "exec_req", "Feed",
           "FeedError", "GUEST_PORT", "GuestLog", "heartbeat_advanced", "HOST_AS_SEEN",
           "host_logins", "nsum", "PEER", "PEN_SPEC", "PROBE", "pw_argv", "PwClients",
           "run_bounded", "SelftestServer", "sstr", "transcript_is", "u32", "USERS",
           "Verdicts", "write_askpass"]

HOST_AS_SEEN = "10.0.2.2"
GUEST_PORT = 2222
CTL_GUEST_PORT = 2299
# Per-source penalties, AUTHFAIL:NOAUTH:GRACE:MIN:MAX seconds (the fixture's
# argv[6]): seconds rather than OpenSSH's minutes so a penalty scenario costs
# seconds; the shipped defaults are test-ssh-auth-qemu.sh's.
PEN_AUTHFAIL = 12
PEN_MIN = 14
PEN_SPEC = f"{PEN_AUTHFAIL}:1:10:{PEN_MIN}:40"
BASE_SEC = 30
FINISH_SEC = 2              # ssh-server-selftest.c's FINISH_MS
TEARDOWN_S = 20             # a deadline ending's wait past the deadline
HEARTBEAT_S = 6             # the fixture ticks every 2 s
LISTEN_TIMEOUT_S = 90
# The fixture's users, "name:password:mode" in its credentials file (it holds
# CREDS_MAX, 16; one more fails the boot with SERVER: FAIL creds-overflow).
# "ok" logs in; the others are the hook hazards' and the channel suite's.
USERS: tuple[tuple[str, str], ...] = (
    ("pwuser", "ok"), ("slowuser", "slow"), ("hookuser", "iterate"), ("nesta", "nest"),
    ("nestb", "nest"), ("nestc", "nest"), ("freeuser", "free"), ("blockuser", "block"),
    ("openwrite", "ok"), ("openclose", "ok"), ("opencloserefuse", "ok"), ("openexit", "ok"))
# OpenSSH 9.9p1's summary line on success (it prints no "Authentication
# succeeded"), verified against captured transcripts; lib/ssh-hostile-lib.sh
# carries second copies of the two success lines for its bash parts.
SUCCESS_RE = re.compile(r'Authenticated to .* using "publickey"')
SUCCESS_PW_RE = re.compile(r'Authenticated to .* using "password"')
# "The server ended the connection" is a disjunction, kept for NEGATIVE checks
# and for endings nothing pins (a forgery's); never ssh(1)'s own clean refusal.
ENDED_RE = re.compile(r"Received disconnect from|Connection reset|Connection closed by"
                      r"|Broken pipe|connection unexpectedly closed")
REENTRY = "conn_drop re-entered"
_TICK_RE = re.compile(r"SERVER: TICK ([0-9]+)")
# axl_strip_escapes's two expressions, and test_clean_log's stamp.
_ESC_RE = re.compile(r"\x1b\[[0-9;:<=>?]*[a-zA-Z@`{|}~]|\x1b[()][A-Za-z0-9]")
_STAMP_RE = re.compile(r"^\[[0-9]+\.[0-9]+\] ")


def deadline_ms(budgets: Mapping[str, int], selected: Sequence[str]) -> int:
    """The fixture's deadline for @selected scenarios: BASE_SEC plus each
    one's budget. ValueError for a scenario with none -- it would count as
    zero and quietly shorten the deadline under it."""
    for s in selected:
        if s not in budgets:
            raise ValueError(f"scenario {s} has no budget")
    return (BASE_SEC + sum(budgets[s] for s in selected)) * 1000


def deadline_left_s(deadline: int, elapsed_s: float) -> float:
    """How long a deadline ending waits for SERVER: DONE: what @deadline (ms)
    has left after @elapsed_s since `ssh: listening`, plus the teardown's
    20 s, and never less than those 20 s. Sized from the deadline rather
    than a fixed guess: too short gives up on a healthy deadline, the whole
    deadline reports a real wedge a deadline late."""
    return max(deadline / 1000 - elapsed_s, 0) + TEARDOWN_S


def deadline_ending_ok(done: int, deadline: int, finish: int) -> bool:
    """A deadline ending's verdict from the counts of SERVER: DONE, SERVER:
    DEADLINE and SERVER: FINISH: the deadline quit the loop, once, the
    teardown finished, and no finish timer ran."""
    return (done, deadline, finish) == (1, 1, 0)


def credentials(extra: Sequence[str] = ()) -> tuple[str, dict[str, str]]:
    """The credentials file for USERS (then @extra lines) with a fresh
    password each, and the passwords by user -- plus "wrong", which no user
    has. Hex: no ':' (the file's separator), nothing a Shell would expand."""
    pw = {u: secrets.token_hex(8) for u, _ in USERS}
    pw["wrong"] = secrets.token_hex(8)
    rows = [f"{u}:{pw[u]}:{mode}" for u, mode in USERS] + list(extra)
    return "".join(f"{r}\n" for r in rows), pw


def host_logins(directory: Path) -> int:
    """How many logins the host saw succeed: ssh(1)'s `Authenticated to `
    lines and ssh-peer.py's `peer: authenticated`, over every ssh-*.log in
    @directory (a login that must never succeed contributes none)."""
    n = 0
    for f in sorted(directory.glob("ssh-*.log")):
        n += sum(1 for ln in f.read_text(errors="replace").split("\n")
                 if "Authenticated to " in ln or ln == "peer: authenticated")
    return n


def heartbeat_advanced(t0: int | None, t1: int | None) -> bool:
    """Whether the heartbeat moved over a window from tick @t0 (None: none
    printed yet) to @t1: a tick printed inside the window is the loop
    dispatching; no tick at its end, or the same one, is a stall."""
    return t1 is not None and (t0 is None or t1 > t0)


def transcript_is(rc: int, want: int, text: str, lines: Sequence[str]) -> bool:
    """A peer exited @want and printed exactly @lines -- the right line with
    the wrong exit, or the reverse, is a miss."""
    return rc == want and text.rstrip("\n") == "\n".join(lines)


def nsum(char: str, n: int, prefix: str = "") -> str:
    """sha256 of @prefix then @n bytes of @char: what ssh-peer.py's
    `expectsum` reports for them, and the fixture's `sink` for a `pour`."""
    return hashlib.sha256(prefix.encode() + char.encode() * n).hexdigest()


def chan_open(sender: int = 0, window: int | None = None, maxpkt: int | None = None) -> str:
    """A session CHANNEL_OPEN body (ssh-peer.py chan-open-hex; its own
    window and packet defaults unless given)."""
    args = ["chan-open-hex", "--sender", str(sender)]
    args += ["--window", str(window)] if window is not None else []
    args += ["--maxpkt", str(maxpkt)] if maxpkt is not None else []
    return peer_tool(*args)


def chan_adjust(nbytes: int) -> str:
    """A WINDOW_ADJUST body for the confirmed channel adding @nbytes."""
    return peer_adjust(nbytes)


def chan_data(text: str) -> str:
    """A CHANNEL_DATA body for the confirmed channel carrying @text."""
    return peer_tool("chan-data-hex", "--recipient", "@", "--text", text)


def u32(n: int) -> str:
    """An SSH uint32 as hex: eight digits, big-endian."""
    return f"{n:08x}"


def sstr(text: str) -> str:
    """An SSH string as hex: its UTF-8 byte length, then its bytes."""
    data = text.encode()
    return u32(len(data)) + data.hex()


def chan_req(name: str, want: int, rest: str = "") -> str:
    """A CHANNEL_REQUEST body for the confirmed channel: @name, want_reply
    @want, then @rest (hex) -- the type-specific fields."""
    return peer_tool("chan-req-hex", "--recipient", "@", "--name", name, "--want", str(want),
                     "--rest", rest)


def exec_req(command: str) -> str:
    """An exec CHANNEL_REQUEST (want reply) running the fixture's @command."""
    return chan_req("exec", 1, sstr(command))


# ssh(1) reads a password from SSH_ASKPASS when SSH_ASKPASS_REQUIRE=force.
# Each call appends a line to $ASKPASS_COUNT first: the count of prompts is
# the evidence the password was really asked for. ASKPASS_GATE holds the
# answer until that file exists, ASKPASS_SLEEP delays it (bounded at 60 s, so
# an aborted run leaves no helper looping).
_ASKPASS = """#!/bin/sh
echo x >> "$ASKPASS_COUNT"
if [ -n "${ASKPASS_GATE:-}" ]; then
    n=0
    while [ ! -e "$ASKPASS_GATE" ] && [ "$n" -lt 600 ]; do
        sleep 0.1
        n=$((n + 1))
    done
fi
if [ -n "${ASKPASS_SLEEP:-}" ]; then sleep "$ASKPASS_SLEEP"; fi
if [ "${ASKPASS_EMPTY_FIRST:-0}" = 1 ] && [ "$(wc -l < "$ASKPASS_COUNT")" -eq 1 ]; then
    printf '\\n'
else
    printf '%s\\n' "$ASKPASS_PASSWORD"
fi
"""
PROBE = PEER.parent / "ssh-hostile.py"
# ssh(1)'s line for the server's cap DISCONNECT, whole: the password cap and
# the 20-request cap send sshd's one text for both (auth.c:343) with RFC
# 4253's code 14. Only the port varies; `ssh -vvv` transcripts carry a CR.
CAP_LINE = (r"Received disconnect from 127\.0\.0\.1 port [0-9]+:14: Too many authentication "
            r"failures\r?")


def askpass_environ(helper: Path, password: str, count: Path, *, empty_first: bool = False,
                    gate: Path | None = None, sleep: int | None = None) -> dict[str, str]:
    """The environment that makes ssh(1) take @password from @helper, each
    prompt counted in @count; @empty_first answers the FIRST prompt with an
    empty password (how a real ssh(1) sends a zero-length one --
    sshconnect2.c's userauth_passwd does not check what read_passphrase
    returned); @gate holds the answer until that file exists; @sleep delays
    it, in seconds."""
    env = {**os.environ, "SSH_ASKPASS": str(helper), "SSH_ASKPASS_REQUIRE": "force",
           "ASKPASS_PASSWORD": password, "ASKPASS_COUNT": str(count),
           "ASKPASS_EMPTY_FIRST": "1" if empty_first else "0"}
    if gate is not None:
        env["ASKPASS_GATE"] = str(gate)
    if sleep is not None:
        env["ASKPASS_SLEEP"] = str(sleep)
    return env


def pw_argv(port: int, user: str, *, verbose: bool, prompts: int) -> list[str]:
    """ssh(1) as @user to @port, the password method alone (askpass), at
    -v when @verbose, @prompts its NumberOfPasswordPrompts, running `true`."""
    return ["ssh", *(["-v"] if verbose else []), "-p", str(port),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "ConnectTimeout=15", "-o", "PubkeyAuthentication=no",
            "-o", "KbdInteractiveAuthentication=no", "-o", "PreferredAuthentications=password",
            "-o", f"NumberOfPasswordPrompts={prompts}", f"{user}@127.0.0.1", "true"]


def audit_line(log: GuestLog, text: str, tail: str = "") -> bool:
    """ONE audit line, WHOLE: the stamp, INFO, the source the guest sees,
    the port, and @tail (none: asserts there is no tail) -- so a DEBUG copy
    or a rate limiter's "(and N more ...)" cannot satisfy it. @text and
    @tail are regexes."""
    rx = re.compile(rf"[0-9:.]+ \[INFO\]  ssh: {text} from {re.escape(HOST_AS_SEEN)} "
                    rf"port [0-9]+{tail}")
    return any(rx.fullmatch(ln) for ln in log.lines())


def audit_text_count(log: GuestLog, text: str, tail: str = "") -> int:
    """How many audit lines of @text there are at ANY level: an INFO line
    (`ssh: `) and its DEBUG copies (`ssh:func:NNNN: `) alike, each ending
    at @tail -- a count, zero included, which audit_line cannot say."""
    rx = re.compile(rf"ssh(:[a-z_]+:[0-9]+)?: {text} from {re.escape(HOST_AS_SEEN)} "
                    rf"port [0-9]+{tail}$")
    return sum(1 for ln in log.lines() if rx.search(ln))


def write_askpass(directory: Path) -> Path:
    """The askpass helper, written executable into @directory."""
    helper = directory / "askpass.sh"
    helper.write_text(_ASKPASS)
    helper.chmod(0o755)
    return helper


# A stdin writer for run_bounded: called on a thread of its own with a send()
# that writes and flushes; stdin closes when it returns.
Feed = Callable[[Callable[[bytes], None]], None]


class FeedError(RuntimeError):
    """run_bounded's feed failed, or was still running after the client
    ended; @rc is the client's own exit (None past its limit)."""

    def __init__(self, message: str, rc: int | None) -> None:
        super().__init__(message)
        self.rc = rc


def run_bounded(argv: Sequence[str], *, stdout: Path, stderr: Path | None = None,
                stdin: Path | None = None, feed: Feed | None = None,
                env: Mapping[str, str] | None = None, timeout: float) -> int | None:
    """Run @argv, its output to @stdout (its stderr too unless @stderr), its
    stdin from @stdin, from @feed (a writer on its own thread, the bash's
    `{ ...; } > fifo &`), or /dev/null: its exit, or None when it outlived
    @timeout (killed). A feed is waited for after the process ends, as the
    bash waited for its feeder, for at most @timeout more. One whose reader
    has gone stops quietly -- the client exiting first is the run's result,
    not the harness's error; any other exception in it, or a feed still
    running after that wait (it would go on reading the guest log beside
    the test), is a FeedError: on its thread it would be a warning at
    most."""
    if stdin is not None and feed is not None:
        raise ValueError("run_bounded takes stdin or feed, not both")
    with contextlib.ExitStack() as st:
        o = st.enter_context(stdout.open("wb"))
        e = st.enter_context(stderr.open("wb")) if stderr is not None else subprocess.STDOUT
        if stdin is not None:
            i: int | IO[bytes] = st.enter_context(stdin.open("rb"))
        else:
            i = subprocess.PIPE if feed is not None else subprocess.DEVNULL
        p = subprocess.Popen(argv, stdin=i, stdout=o, stderr=e,
                             env=dict(env) if env is not None else None)
        t: threading.Thread | None = None
        failed: list[BaseException] = []
        if feed is not None and p.stdin is not None:
            pipe = p.stdin

            def send(data: bytes) -> None:
                pipe.write(data)
                pipe.flush()

            def run_feed() -> None:
                try:
                    feed(send)
                except BrokenPipeError:
                    pass
                except Exception as ex:  # noqa: BLE001 -- carried back to the caller
                    failed.append(ex)
                finally:
                    with contextlib.suppress(OSError):
                        pipe.close()
            t = threading.Thread(target=run_feed, name="run_bounded-feed", daemon=True)
            t.start()
        try:
            rc: int | None = p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
            rc = None
        if t is not None:
            t.join(timeout=timeout)
            if t.is_alive():
                raise FeedError(f"its stdin feed was still running {timeout:g} s after the "
                                f"client ended", rc)
            if failed:
                ex = failed[0]
                raise FeedError(f"its stdin feed failed: {type(ex).__name__}: {ex}", rc) from ex
        return rc


class GuestLog:
    """The serial log from a mark, as COMPLETE lines (a half-written line
    waits for its newline), cleaned as test_clean_log cleans: every escape
    axl_strip_escapes takes, the `[sec.frac] ` stamp, the CRs. Read
    incrementally. A log that cannot be read, or that shrank below what was
    read, is a GuestError -- never zero lines, which every "no such line"
    check would read as a pass."""

    def __init__(self, serial: Path) -> None:
        self.path = serial
        try:
            self._off = serial.stat().st_size
        except OSError as e:
            raise GuestError(f"cannot mark the serial log {serial}: {e.strerror}") from None
        self._partial = b""
        self._lines: list[str] = []

    def lines(self) -> list[str]:
        try:
            size = self.path.stat().st_size
            if size < self._off:
                raise GuestError(f"the serial log {self.path} shrank below its mark "
                                 f"({self._off} > {size} bytes)")
            with self.path.open("rb") as f:
                f.seek(self._off)
                data = f.read(size - self._off)
        except OSError as e:
            raise GuestError(f"cannot read the serial log {self.path}: {e.strerror}") from None
        self._off += len(data)
        *done, self._partial = (self._partial + data).split(b"\n")
        for raw in done:
            ln = _ESC_RE.sub("", raw.decode(errors="replace")).replace("\r", "")
            ln = _STAMP_RE.sub("", ln)
            if ln:
                self._lines.append(ln)
        return list(self._lines)

    def count(self, fixed: str) -> int:
        """Lines that contain @fixed."""
        return sum(1 for ln in self.lines() if fixed in ln)

    def exact(self, line: str) -> int:
        """Lines that are exactly @line -- for one that carries a value."""
        return sum(1 for ln in self.lines() if ln == line)

    def tick(self) -> int | None:
        """The heartbeat's last tick, or None before the first."""
        ticks = [m.group(1) for ln in self.lines() if (m := _TICK_RE.search(ln))]
        return int(ticks[-1]) if ticks else None

    def wait(self, fixed: str, timeout: float, alive: Callable[[], bool] = lambda: True) -> bool:
        """Whether a line contains @fixed within @timeout; gives up early
        when @alive says the writer is gone (one last read first)."""
        deadline = time.monotonic() + timeout
        while self.count(fixed) == 0:
            if time.monotonic() >= deadline:
                return False
            if not alive():
                return self.count(fixed) > 0
            time.sleep(0.1)
        return True

    def mark(self) -> int:
        """A point to count from: the lines read so far."""
        return len(self.lines())

    def since(self, mark: int) -> list[str]:
        return self.lines()[mark:]

    def exact_since(self, mark: int, line: str) -> int:
        """Lines after @mark that are exactly @line."""
        return sum(1 for ln in self.since(mark) if ln == line)

    def match_since(self, mark: int, regex: str) -> int:
        """Lines after @mark that @regex matches WHOLE (grep -cxE)."""
        rx = re.compile(regex)
        return sum(1 for ln in self.since(mark) if rx.fullmatch(ln))

    def wait_since(self, mark: int, n: int, timeout: float, regex: str) -> bool:
        """Whether @n lines after @mark match @regex whole within @timeout."""
        deadline = time.monotonic() + timeout
        while self.match_since(mark, regex) < n:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.2)
        return True

    def tail(self, n: int = 30) -> str:
        return "\n".join(f"      {ln}" for ln in self.lines()[-n:])


class Verdicts:
    """Every check runs; the test fails once, naming each miss, then the
    guest log's tail and the transcripts a reader needs."""

    def __init__(self) -> None:
        self.missed: list[str] = []
        self.unjudged: list[str] = []
        self.passed = 0

    def __call__(self, label: str, ok: bool, detail: str = "") -> bool:
        if ok:
            self.passed += 1
        else:
            self.missed.append(f"{label}{': ' + detail if detail else ''}")
        return ok

    def judge(self, why: str, label: str, ok: bool, detail: str = "") -> bool:
        """A check resting on a rate this run may not have had (the bash
        judge): passing it is a pass; failing it is a miss, unless @why says
        which rate did not hold -- then UNJUDGED, which finish() turns into
        a skip when nothing was missed, never a pass."""
        if ok or not why:
            return self(label, ok, detail)
        self.unjudged.append(f"{label}{': ' + detail if detail else ''} -- {why}")
        return ok

    def conclude(self, report: Callable[[], str]) -> None:
        """The verdict: a FAIL naming every miss and every UNJUDGED check,
        then @report() (built only for a failure); else UNJUDGED when any
        check was (plugin.unjudged: a skip that is never a pass); else a
        pass."""
        if self.missed:
            pytest.fail("\n".join([*self.missed, *(f"UNJUDGED: {u}" for u in self.unjudged)])
                        + report(), pytrace=False)
        if self.unjudged:
            unjudged("; ".join(self.unjudged))


class PwClients:
    """Background ssh(1) logins (SelftestServer.pw_start), each reaped on
    leaving the block. Normally each gets the rest of ITS OWN @limit from
    its own start -- the bash's per-client `timeout N` -- and one still
    running then is killed with everything in its session (the askpass
    helper's sleep or gate loop too) and recorded as a miss: a server that
    died never closes its socket. Leaving on an exception kills them all at
    once and records nothing, since the exception is already the verdict."""

    def __init__(self, check: Verdicts) -> None:
        self._check = check
        self._clients: list[tuple[subprocess.Popen[bytes], str, float, float]] = []

    def add(self, proc: subprocess.Popen[bytes], what: str,
            limit: float) -> subprocess.Popen[bytes]:
        """Reap @proc (named @what in a miss) within @limit seconds of now."""
        self._clients.append((proc, what, limit, time.monotonic()))
        return proc

    def __enter__(self) -> PwClients:
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                 tb: object) -> None:
        for proc, what, limit, started in self._clients:
            if exc_type is None:
                try:
                    proc.wait(max(started + limit - time.monotonic(), 0))
                    continue
                except subprocess.TimeoutExpired:
                    self._check(f"{what}: ssh(1) ended within {limit:g} s", False)
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, 9)
            proc.wait()


class SelftestServer:
    """One boot of the fixture on @guest (see the module docstring).
    @budgets: each scenario's seconds, in run order; @grace the login grace;
    @extra_args the fixture's arguments past its seventh; @exempt the
    penalty-exempt source ("-" for none); @extra_creds more credential lines;
    @bare: the fixture as P1 ran it -- port, deadline, authorized_keys, no
    credentials (so no hooks, publickey alone) -- plus the ctl= option every
    boot gets, which is what lets finish() end it early. @forwards: more
    guest ports (a second server's) whose host ports boot() puts in @fwd.
    @deadline: the fixture's deadline in ms, in place of the one summed from
    @budgets. @ending: "finish" (the host's finish signal) or "deadline"
    (the fixture's own deadline, module docstring); @census: hold the
    principal releases to the logins the host saw.

    A context manager: leaving it, by any path, signals the fixture to finish
    and waits for its line, so no line outlives the lease. While the fixture
    runs, the guest's agent is busy with its line: a scenario never calls
    guest.run (the agent answers one line at a time, and the line's console
    slice would take the other's output)."""

    def __init__(self, guest: Guest, build: Path, tmp: Path, *, budgets: Mapping[str, int],
                 grace: int, extra_args: str = "", exempt: str = HOST_AS_SEEN,
                 pen_spec: str = PEN_SPEC, extra_creds: Sequence[str] = (),
                 bare: bool = False, forwards: Sequence[int] = (), deadline: int | None = None,
                 ending: Literal["finish", "deadline"] = "finish", census: bool = True) -> None:
        self.guest, self.build, self.tmp = guest, build, tmp
        self.deadline_ms = deadline if deadline is not None else deadline_ms(budgets, list(budgets))
        self.ending, self.census = ending, census
        self.grace, self.extra_args = grace, extra_args
        self.exempt, self.pen_spec = exempt, pen_spec
        self.extra_creds = extra_creds
        self.bare = bare
        self.forwards = forwards
        self.fwd: dict[int, int] = {}
        self.check = Verdicts()
        self.passwords: dict[str, str] = {}
        self.key = tmp / "ssh" / "key"
        self.port = 0
        self._ctl = 0
        self.log: GuestLog | None = None
        self._box: list[Run | Exception] = []
        self._t_listen = 0.0
        self._thread: threading.Thread | None = None
        self._dump: list[Path] = []
        self._askpass: Path | None = None

    # -- the boot -----------------------------------------------------------

    def boot(self) -> None:
        """Stage the fixture, its authorized key and credentials, bring the
        network up (agent lines), start the fixture on its own thread, and
        wait for `ssh: listening`. pytest.fail when a step does not."""
        g = self.guest
        g.stage(self.build / "ssh-server-selftest.efi")
        for tool in ("sleep", "netinfo"):
            g.stage(self.build / "tools" / f"{tool}.efi")
        # The private half is kept: every boot ends by requiring a good login
        # to still work, which is what separates "refused the attack" from
        # "died refusing it".
        key = ssh_keypair(self.tmp / "ssh")
        g.put("authorized_keys", f"# generated per run by axltest.ssh_selftest\n{key.pub}\n")
        if not self.bare:
            text, self.passwords = credentials(self.extra_creds)
            g.put("credentials", text)
        # The Shell refuses `connect -r` under a redirect: on the console.
        for line, console in (("connect -r", True), ("sleep.efi 1", False),
                              ("ifconfig -s eth0 dhcp", False), ("netinfo.efi wait", False)):
            r = g.run(line, console=console)
            corrupt = [ln for ln in r.output.split("\n") if HEAP_CORRUPT_RE.search(ln)]
            if r.outcome != "ran" or r.status != 0 or LEAK_MARKER in r.output or corrupt:
                pytest.fail(f"a bring-up line failed: {r.describe()}", pytrace=False)
        self.port = g.forward(GUEST_PORT)
        self._ctl = g.forward(CTL_GUEST_PORT)
        self.fwd = {p: g.forward(p) for p in self.forwards}
        argv = (f"ssh-server-selftest.efi {GUEST_PORT} {self.deadline_ms} authorized_keys"
                + ("" if self.bare else
                   f" credentials {self.grace} {self.pen_spec} {self.exempt}")
                + (f" {self.extra_args}" if self.extra_args else "") + f" ctl={CTL_GUEST_PORT}")
        self.log = GuestLog(g.serial_log)
        # The line ends when the fixture does: its limit is the deadline, the
        # teardown and margin.
        limit = self.deadline_ms / 1000 + 60

        def serve() -> None:
            try:
                self._box.append(g.run(argv, console=True, timeout=limit))
            except Exception as e:  # noqa: BLE001 -- boxed for finish(), never lost in the thread
                self._box.append(e)
        self._thread = threading.Thread(target=serve, name="ssh-server-selftest", daemon=True)
        self._thread.start()
        th = self._thread
        if not self.log.wait("ssh: listening", LISTEN_TIMEOUT_S, alive=th.is_alive):
            pytest.fail(f"the SSH server did not start listening within {LISTEN_TIMEOUT_S} s "
                        f"(its line: {self._line_said()})\n"
                        f"--- guest serial log (tail) ---\n{self.log.tail()}", pytrace=False)
        self._t_listen = time.monotonic()

    def __enter__(self) -> SelftestServer:
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._thread is not None and self._thread.is_alive():
            if self.log is not None and self.log.count("SERVER: FINISH-ARMED") == 0:
                self._signal_finish()
            self._join()

    def _line_said(self) -> str:
        if not self._box:
            return "still running" if self._thread and self._thread.is_alive() else "no answer"
        r = self._box[0]
        return r.describe() if isinstance(r, Run) else f"{type(r).__name__}: {r}"

    def _join(self) -> bool:
        """Wait for the fixture's line: what its deadline has left, plus the
        teardown's 15 s. Whether it came back."""
        if self._thread is None:
            return False
        left = self.deadline_ms / 1000 - (time.monotonic() - self._t_listen)
        self._thread.join(timeout=max(left, 0) + 15)
        return not self._thread.is_alive()

    def _signal_finish(self) -> None:
        try:
            with socket.create_connection(("127.0.0.1", self._ctl), timeout=5):
                time.sleep(0.5)
        except OSError:
            pass

    # -- during the scenarios -------------------------------------------------

    def dump(self, transcript: Path) -> None:
        """Print @transcript's tail if the run fails."""
        self._dump.append(transcript)

    def good_login(self, name: str) -> bool:
        """THE one spelling of "the server still works": a publickey login
        that runs `true`; its -vvv transcript is ssh-live-@name.log (counted
        by finish()'s principal census). IdentitiesOnly and IdentityAgent=none
        keep the host's own keys and agent out of it."""
        log = self.tmp / f"ssh-live-{name}.log"
        if self.bounded(f"good login {name}", 60,
                        ["ssh", "-vvv", *self.pk_opts(), "root@127.0.0.1", "true"],
                        stdout=log) is None:
            return False
        return SUCCESS_RE.search(log.read_text(errors="replace")) is not None

    def bounded(self, what: str, timeout: float, argv: Sequence[str], *, stdout: Path,
                stderr: Path | None = None, stdin: Path | None = None,
                feed: Feed | None = None, env: Mapping[str, str] | None = None) -> int | None:
        """run_bounded, each output dumped on failure: its exit, or None -- a
        recorded miss, the run carrying on to finish() -- when it outlived
        @timeout. A FeedError is a recorded miss naming it, and the exit
        still comes back."""
        for f in (stdout, stderr):
            if f is not None:
                self.dump(f)
        try:
            rc = run_bounded(argv, stdout=stdout, stderr=stderr, stdin=stdin, feed=feed, env=env,
                             timeout=timeout)
        except FeedError as ex:
            self.check(f"{what}: {ex}", False, f"its log: {stdout.name}")
            return ex.rc
        if rc is None:
            self.check(f"{what}: ended within {timeout:g} s", False, f"its log: {stdout.name}")
        return rc

    def pk_opts(self, port: int | None = None) -> list[str]:
        """THE publickey login's options (the bash SSH_PK) to the server (or
        host @port, a forward of another): the staged key only, the
        developer's own keys and agent kept out, no host-key prompt, never a
        password."""
        return ["-p", str(port or self.port), "-o", "StrictHostKeyChecking=no",
                "-o", "UserKnownHostsFile=/dev/null", "-o", "BatchMode=yes",
                "-o", "ConnectTimeout=20", "-o", "IdentitiesOnly=yes",
                "-o", "IdentityAgent=none", "-o", "PreferredAuthentications=publickey",
                "-i", str(self.key)]

    def session(self, name: str, user: str, *opts: str, cmd: str | None = None,
                stdin: Path | None = None, feed: Feed | None = None, term: str | None = None,
                timeout: float = 60) -> int | None:
        """One ssh(1) publickey session as @user (the bash `sess`): stdout to
        @name.out and stderr to @name.err, EXACTLY as the remote end wrote
        them; ssh's own -v log to ssh-@name.log with -E, so those two carry
        nothing else -- and its `Authenticated to` line lands where finish()
        counts it. @cmd is the remote command (none: a shell), stdin is
        @stdin or @feed (neither: /dev/null), @term the TERM it sends with
        a pty. Its exit, or None past @timeout (a recorded miss)."""
        env = {**os.environ, "TERM": term} if term is not None else None
        self.dump(self.tmp / f"ssh-{name}.log")
        return self.bounded(f"ssh {name}", timeout,
                            ["ssh", "-v", "-E", str(self.tmp / f"ssh-{name}.log"),
                             *self.pk_opts(), *opts, f"{user}@127.0.0.1",
                             *([cmd] if cmd is not None else [])],
                            stdout=self.tmp / f"{name}.out", stderr=self.tmp / f"{name}.err",
                            stdin=stdin, feed=feed, env=env)

    def peer(self, *args: str, name: str, timeout: float = 60,
             port: int | None = None) -> tuple[int, str]:
        """ssh-peer.py @args against the server (or host @port); its exit and
        its stdout and stderr together, kept as ssh-peer-@name.log (a login
        it makes is counted by finish())."""
        log = self.tmp / f"ssh-peer-{name}.log"
        rc = self.bounded(f"ssh-peer.py {args[0]} ({name})", timeout,
                          [sys.executable, "-I", str(PEER), args[0], "127.0.0.1",
                           str(port or self.port), *args[1:]], stdout=log)
        return (-1 if rc is None else rc), log.read_text(errors="replace")

    def login(self, name: str, script: str, *, user: str = "pwuser",
              port: int | None = None) -> tuple[int, str]:
        """One scripted ssh-peer.py login as @user (its staged password)
        running @script (the bash channel suites' `peer`, its 90 s bound):
        its exit and transcript."""
        return self.peer("login", "--user", user, "--password", self.passwords[user],
                         "--script", script, name=name, timeout=90, port=port)

    def askpass_env(self, password: str, count: Path, *, empty_first: bool = False,
                    gate: Path | None = None, sleep: int | None = None) -> dict[str, str]:
        """askpass_environ over this run's helper."""
        if self._askpass is None:
            # Written once: a rewrite while another ssh(1) execs it would
            # hand that one an empty (or busy) helper.
            self._askpass = write_askpass(self.tmp)
        return askpass_environ(self._askpass, password, count, empty_first=empty_first,
                               gate=gate, sleep=sleep)

    def pw_try(self, name: str, user: str, password: str, *, port: int | None = None,
               verbose: bool = False, timeout: float = 30, prompts: int = 3,
               empty_first: bool = False) -> tuple[str, int]:
        """A password login by ssh(1) as @user with @password (askpass) to
        @port (the server's own by default): its transcript, CRs dropped,
        kept as @name, and how many times it was prompted. @verbose adds -v
        (name it ssh-*.log and finish() counts its login); @prompts is ssh's
        NumberOfPasswordPrompts -- above the server's cap of 3, a count of
        3 can only mean the server ended it; @empty_first: askpass_env."""
        log = self.tmp / name
        count = self.tmp / f"{name}.count"
        count.write_text("")
        raw = self.tmp / f"{name}.raw"
        env = self.askpass_env(password, count, empty_first=empty_first)
        self.dump(log)
        with raw.open("wb") as o:
            try:
                subprocess.run(pw_argv(port or self.port, user, verbose=verbose, prompts=prompts),
                               stdin=subprocess.DEVNULL, stdout=o, stderr=subprocess.STDOUT,
                               env=env, timeout=timeout, check=False)
            except subprocess.TimeoutExpired:
                self.check(f"{name}: ssh(1) ended within {timeout:g} s", False)
        log.write_bytes(raw.read_bytes().replace(b"\r", b""))
        raw.unlink()
        return log.read_text(errors="replace"), len(count.read_text().splitlines())

    def pw_start(self, name: str, user: str, password: str, *, gate: Path | None = None,
                 sleep: int | None = None) -> subprocess.Popen[bytes]:
        """pw_try's login, at -v (name it ssh-*.log: finish() counts it), in
        the BACKGROUND: its output to @name, its prompts counted in
        @name.count (pw_count), @gate and @sleep as askpass_environ's. The
        caller reaps it, in a pw_clients() block; it runs in a session of
        its own, so that reaps its askpass helper too."""
        log, count = self.tmp / name, self.tmp / f"{name}.count"
        count.write_text("")
        self.dump(log)
        with log.open("wb") as o:
            return subprocess.Popen(pw_argv(self.port, user, verbose=True, prompts=3),
                                    stdin=subprocess.DEVNULL, stdout=o,
                                    stderr=subprocess.STDOUT,
                                    env=self.askpass_env(password, count, gate=gate,
                                                         sleep=sleep),
                                    start_new_session=True)

    def pw_count(self, name: str) -> int:
        """How many times the login kept as @name was prompted so far."""
        return len((self.tmp / f"{name}.count").read_text().splitlines())

    def pw_clients(self) -> PwClients:
        """A block that reaps its pw_start logins (PwClients), its misses
        this server's."""
        return PwClients(self.check)

    def probe(self, *args: str, name: str, port: int | None = None,
              timeout: float = 30) -> tuple[int, str]:
        """ssh-hostile.py @args[0] against the server (or @port), the rest
        of @args after the address: its exit (-1 past @timeout, a recorded
        miss) and its output, kept as @name."""
        log = self.tmp / name
        rc = self.bounded(f"ssh-hostile.py {args[0]} ({name})", timeout,
                          [sys.executable, "-I", str(PROBE), args[0], "127.0.0.1",
                           str(port or self.port), *args[1:]], stdout=log)
        return (-1 if rc is None else rc), log.read_text(errors="replace")

    def peer_bg(self, name: str, script: str, user: str = "pwuser") -> Peer:
        """ssh-peer.py logging in as @user (its staged password) and running
        @script in the background; its transcript ssh-@name.log (a login
        finish() counts)."""
        log = self.tmp / f"ssh-{name}.log"
        self.dump(log)
        return Peer(self.port, self.passwords[user], script, log, user=user)

    def settle(self, mark: int, conns: int, label: str) -> None:
        """As a check: @conns connections finished their teardown after
        @mark (that many SERVER: PRINCIPAL-RELEASED, the last line a
        connection prints) -- so a later absence or count cannot miss a line
        still in flight, nor take the previous scenario's late one."""
        self.check(f"{label}: {conns} connection(s) finished their teardown (PRINCIPAL-RELEASED)",
                   self.guest_log().wait_since(mark, conns, 20, "SERVER: PRINCIPAL-RELEASED"))

    # -- the teardown -----------------------------------------------------------

    def guest_log(self) -> GuestLog:
        if self.log is None:
            raise GuestError("the fixture was never booted")
        return self.log

    def _heartbeat(self) -> None:
        log, check = self.guest_log(), self.check
        # A deadline that fired before or during the window is an overrun of
        # the summed budgets, not a stall: the ticks legitimately stop.
        overran = log.count("SERVER: DEADLINE") > 0
        t0 = t1 = None
        if not overran:
            t0 = log.tick()
            time.sleep(HEARTBEAT_S)
            t1 = log.tick()
            overran = log.count("SERVER: DEADLINE") > 0
        if overran:
            check("the scenarios finished inside their summed budgets", False,
                  "the fixture's deadline fired before the heartbeat window closed "
                  "(SERVER: DEADLINE is in the log) -- an overrun, not a stall")
        else:
            check(f"the event loop is still dispatching (heartbeat {t0} -> {t1} in {HEARTBEAT_S}s)",
                  heartbeat_advanced(t0, t1),
                  "the loop is inside a callback that never returned")

    def _end_early(self) -> None:
        log, check = self.guest_log(), self.check
        if log.count("SERVER: DEADLINE") > 0:
            # Already failed as an overrun: collect the teardown the deadline way.
            log.wait("SERVER: DONE", 15)
            check("the loop ended on its deadline, after an overrun", False,
                  f"DEADLINE {log.exact('SERVER: DEADLINE')}, DONE {log.exact('SERVER: DONE')}")
            return
        # QEMU's forward accepts a connection whether or not the guest
        # listens: FINISH-ARMED is the acknowledgement, retried until seen.
        armed, tries = False, 0
        while tries < 5 and not armed:
            if log.count("SERVER: REAPING") > 0 or (self._thread and not self._thread.is_alive()):
                break
            tries += 1
            try:
                with socket.create_connection(("127.0.0.1", self._ctl), timeout=5):
                    time.sleep(0.5)
            except OSError:
                pass
            armed = log.wait("SERVER: FINISH-ARMED", 3)
        if not armed:
            check("the fixture acknowledged the finish signal", False,
                  f"no SERVER: FINISH-ARMED after {tries} connect(s) to host :{self._ctl}; "
                  f"CTL-FAIL {log.count('SERVER: CTL-FAIL')}, finish-timer failures "
                  f"{log.count('SERVER: FAIL finish-timer')}, "
                  f"REAPING {log.count('SERVER: REAPING')}")
            return
        log.wait("SERVER: DONE", FINISH_SEC + 15)
        n_done, n_fin, n_dl = (log.exact("SERVER: DONE"), log.exact("SERVER: FINISH"),
                               log.exact("SERVER: DEADLINE"))
        check("the event loop quit on its finish timer and tore down (never wedged)",
              (n_done, n_fin, n_dl) == (1, 1, 0),
              f"FINISH {n_fin}, DEADLINE {n_dl}, DONE {n_done} "
              f"{FINISH_SEC + 15}s after the signal")

    def _wait_deadline(self) -> None:
        log, th = self.guest_log(), self._thread
        # Stops early when the fixture's line has ended (a crash prints no
        # DONE; there is nothing left to wait for).
        log.wait("SERVER: DONE",
                 deadline_left_s(self.deadline_ms, time.monotonic() - self._t_listen),
                 alive=th.is_alive if th is not None else lambda: False)
        n = (log.exact("SERVER: DONE"), log.exact("SERVER: DEADLINE"), log.exact("SERVER: FINISH"))
        # The last tick says which wedge a DONE 0 is: ticks up to the end, a
        # loop whose timer never quit it; ticks stopping early, one stuck in a
        # callback (the heartbeat window's question, this mode's answer).
        self.check("the event loop reached its own deadline and tore down (never wedged)",
                   deadline_ending_ok(*n),
                   f"DONE {n[0]}, DEADLINE {n[1]}, FINISH {n[2]}, last tick {log.tick()}")

    def finish(self, *, hook_depth: int | None = None) -> None:
        """The teardown checks every boot ends with (module docstring), then
        the verdict: pytest.fail naming every miss. @hook_depth: the one
        SERVER: HOOK-DEPTH-MAX value the teardown must print."""
        log, check = self.guest_log(), self.check
        if self.ending == "deadline":
            self._wait_deadline()
        else:
            self._heartbeat()
            self._end_early()
        came = self._join()
        r = self._box[0] if self._box else None
        check("the fixture's line came back, ran, status 0",
              came and isinstance(r, Run) and r.outcome == "ran" and r.status == 0,
              self._line_said() if came else "its line was still running when its deadline "
              "and the teardown's 15 s had passed")
        if hook_depth is not None:
            said = [ln for ln in log.lines() if ln.startswith("SERVER: HOOK-DEPTH-MAX")]
            check(f"auth-hook-nest: exactly {hook_depth} hook(s) on the stack at a time "
                  f"(SERVER: HOOK-DEPTH-MAX {hook_depth})",
                  log.exact(f"SERVER: HOOK-DEPTH-MAX {hook_depth}") == 1,
                  said[0] if said else "no HOOK-DEPTH-MAX line")
        # The same verdict through the line's own channel: its console slice.
        verdicts = sum(1 for ln in r.console.split("\n") if CLEAN_VERDICT_RE.match(ln)) \
            if isinstance(r, Run) else 0
        check(f"teardown: the fixture's line printed one clean verdict ({verdicts})", verdicts == 1)
        if self.census:
            host_ok = host_logins(self.tmp)
            released = log.count("SERVER: PRINCIPAL-RELEASED")
            check("teardown: one principal release per successful login", released == host_ok,
                  f"the host saw {host_ok} successful login(s), the guest released {released}")
        check("teardown: the heap recorded no corruption (SERVER: MEM-CORRUPTION 0)",
              log.exact("SERVER: MEM-CORRUPTION 0") == 1)
        bad = [ln for ln in log.lines() if HEAP_CORRUPT_RE.search(ln)]
        check("teardown: no heap corruption line", not bad, bad[0] if bad else "")
        n = log.count(REENTRY)
        check(f"teardown: conn_drop was never re-entered ({n})", n == 0)
        # The leak verdict is printed after main returns: the line has ended.
        n_leak, n_ok = log.count(LEAK_MARKER), log.count("mem: no leaks detected")
        check(f"teardown: the fixture leaked nothing ({n_leak} leak reports)", n_leak == 0)
        check(f"teardown: the fixture printed exactly one leak verdict, clean ({n_ok})", n_ok == 1)
        check.conclude(lambda: "\n--- guest serial log (tail) ---\n" + log.tail() + "".join(
            f"\n--- {p.name} (tail) ---\n"
            + "\n".join(p.read_text(errors="replace").split("\n")[-25:])
            for p in self._dump if p.is_file()))
