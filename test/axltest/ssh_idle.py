"""Readers and helpers for the AxlSsh idle suites (test/net/ssh/test_ssh_idle*.py):
the server's idle-drop lines, the guest's view of a login's port, ssh-peer.py
runs stamped by the host's clock, and a server's slots held full by real
ssh(1) sessions.

EVERY DROP TIMING IS READ OFF THE SERVER'S OWN CLOCK: at each idle drop the
server writes, at DEBUG, how long the silence or the unused stretch was by
the monotonic clock that timed it (`idle: dropping, nothing heard for N ms`,
`idle: dropping, no channel in use for N ms`; drop_ms). The host's clock
does not keep pace with the guest's under load, and the guest console's
timestamps are an RTC second with a fraction from an unrelated counter
(src/log/axl-log.c says so). Host-clock gaps (ts_gap) are loose sanity
limits only, never a rule's bound.

Each reader reads exactly one shape and returns None (or counts nothing)
for any other, so a reshaped line reads as missing, never as a value."""
from __future__ import annotations

import contextlib
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Sequence
from pathlib import Path

from axltest.ssh_selftest import HOST_AS_SEEN, PEER, SelftestServer

__all__ = ["above_within", "accepted_port", "DBG", "DISC_RE", "drop_ms", "idle_count",
           "INACTIVE", "info_line_count", "peer_ts", "PROBE_CHAN_RE", "PROBE_GLOB_RE",
           "RESTART_RE", "run_stamped", "SILENT", "SILENT_FOR", "SlotHolders", "Stamped",
           "ts_gap", "UNUSED_FOR", "within"]

# Guest DEBUG lines: timestamp, level, `ssh:func:line: ` (measured).
DBG = r"[0-9:.]+ \[DEBUG\] ssh:[a-z_0-9]+:[0-9]+: "
PROBE_CHAN_RE = DBG + r"idle: keepalive probe [0-9]+, as a channel request"
PROBE_GLOB_RE = DBG + r"idle: keepalive probe [0-9]+, as a global request"
DISC_RE = DBG + r"disconnect: .*"
RESTART_RE = DBG + r"idle: last channel freed; unused clock restarts, [0-9]+ ms"
# The two idle audit texts (sshd's own), and the two drop reasons drop_ms reads.
INACTIVE = "terminating inactive connection"
SILENT = "Timeout, client not responding"
UNUSED_FOR = "no channel in use"
SILENT_FOR = "nothing heard"

_HOST = re.escape(HOST_AS_SEEN)

# One line of a stamped run: the host's monotonic clock when it was read, and
# the line as the program printed it.
Stamped = tuple[float, str]


def idle_count(lines: Sequence[str], user: str, what: str) -> int:
    """The idle audit lines at EITHER level -- the INFO line (`ssh: `) and
    its DEBUG copies (`ssh:func:NNN: `), the rate limiter's "(and N more
    ...)" tail allowed -- for @user (a regex fragment) and @what (a regex
    fragment: INACTIVE, SILENT, or an alternation of them), each ending the
    line."""
    rx = re.compile(rf"ssh(:[a-z_]+:[0-9]+)?: {what} from user {user} {_HOST} port [0-9]+"
                    rf"( \(and [0-9]+ more since the previous line, at debug level only\))?\Z")
    return sum(1 for ln in lines if rx.search(ln))


def info_line_count(lines: Sequence[str], what: str, user: str, port: int | None) -> int:
    """How many of @lines are, WHOLE, the INFO idle audit line @what for
    @user from the host's @port -- no DEBUG copy, no rate-limiter tail, no
    other port. 0 when @port is None (the port was never seen)."""
    if port is None:
        return 0
    rx = re.compile(rf"[0-9:.]+ \[INFO\]  ssh: {re.escape(what)} from user {re.escape(user)} "
                    rf"{_HOST} port {port}")
    return sum(1 for ln in lines if rx.fullmatch(ln))


def accepted_port(lines: Sequence[str], method: str, user: str) -> int | None:
    """The host port of the LAST `Accepted <@method> for <@user>` audit line
    in @lines (auth_succeed's INFO line, the address the guest sees), or
    None when there is none."""
    rx = re.compile(rf"Accepted {re.escape(method)} for {re.escape(user)} from {_HOST} "
                    rf"port ([0-9]+)\Z")
    ports = [int(m.group(1)) for ln in lines if (m := rx.search(ln))]
    return ports[-1] if ports else None


def drop_ms(lines: Sequence[str], why: str) -> int | None:
    """The N of the server's ONE `idle: dropping, <@why> for N ms` DEBUG
    line in @lines, or None when there is not exactly one."""
    rx = re.compile(rf"{DBG}idle: dropping, {re.escape(why)} for ([0-9]+) ms\Z")
    found = [int(m.group(1)) for ln in lines if (m := rx.search(ln))]
    return found[0] if len(found) == 1 else None


def ts_gap(stamped: Sequence[Stamped], a: str, b: str) -> float | None:
    """Seconds, to 0.1, from the first line that is exactly @a to the first
    that is exactly @b in a stamped run; None when either is missing."""
    ta = next((t for t, ln in stamped if ln == a), None)
    tb = next((t for t, ln in stamped if ln == b), None)
    return None if ta is None or tb is None else round(tb - ta, 1)


def within(x: float | None, lo: float, hi: float) -> bool:
    """@x is a value in [@lo, @hi]; a missing value is not."""
    return x is not None and lo <= x <= hi


def above_within(x: float | None, lo: float, hi: float) -> bool:
    """@x is a value in (@lo, @hi] -- strictly above @lo, for "more than
    3 s": sshd's rule is strict (now > expiry)."""
    return x is not None and lo < x <= hi


def run_stamped(argv: Sequence[str], log: Path, timeout: float) -> tuple[int | None,
                                                                         list[Stamped]]:
    """Run @argv, its stdout and stderr together, each line stamped with the
    host's monotonic clock as it is READ (run it unbuffered) and kept bare
    in @log: its exit, or None when it outlived @timeout (killed), and the
    stamped lines."""
    stamped: list[Stamped] = []
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT)
    out = proc.stdout
    assert out is not None

    def read() -> None:
        for raw in out:
            stamped.append((time.monotonic(), raw.decode(errors="replace").rstrip("\n")))
    reader = threading.Thread(target=read, name="run_stamped", daemon=True)
    reader.start()
    rc: int | None = None
    try:
        rc = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        pass
    finally:
        # Past @timeout, and on any other way out of the wait (an
        # interrupt): never leave the child running.
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        reader.join(timeout=10)
        out.close()
    log.write_text("".join(f"{ln}\n" for _, ln in stamped))
    return rc, stamped


def peer_ts(srv: SelftestServer, name: str, *args: str, port: int | None = None,
            timeout: float = 60) -> tuple[int | None, list[Stamped]]:
    """One ssh-peer.py @args[0] run against the server (or host @port), the
    rest of @args after the address, its lines stamped (run_stamped) and
    kept bare in ssh-@name.log, where finish() counts `peer:
    authenticated`. Its exit, or None past @timeout (a recorded miss)."""
    log = srv.tmp / f"ssh-{name}.log"
    srv.dump(log)
    rc, stamped = run_stamped([sys.executable, "-I", "-u", str(PEER), args[0], "127.0.0.1",
                               str(port or srv.port), *args[1:]], log, timeout)
    if rc is None:
        srv.check(f"ssh-peer.py {args[0]} ({name}): ended within {timeout:g} s", False,
                  f"its log: {log.name}")
    return rc, stamped


class SlotHolders:
    """Real ssh(1) sessions holding a server's slots (the bash
    hostile_fill_slots / hostile_release_slots): fill() starts them; leaving
    the block ends every one -- SIGTERM to its session, so ssh(1) closes its
    connection, then SIGKILL past @grace -- and reaps them."""

    def __init__(self, srv: SelftestServer, grace: float = 10) -> None:
        self._srv = srv
        self._grace = grace
        self.procs: list[subprocess.Popen[bytes]] = []

    def fill(self, n: int, wait_re: str, prefix: str, *argv: str) -> None:
        """Start @n holders, each `ssh -v -E <prefix><i>.log @argv...` (a
        login finish() counts when @prefix starts `ssh-`), in waves of five,
        each waited for (up to 20 s) until the guest has logged @wait_re
        once per holder so far: fifteen key exchanges at once would pass
        max_startups (10), and admission would EVICT some of them. A
        server's sixteenth slot is then the only one free -- an
        authenticated connection is never evicted -- so a later arrival gets
        in only if something freed a slot."""
        log = self._srv.guest_log()
        m = log.mark()
        for i in range(1, n + 1):
            holder_log = self._srv.tmp / f"{prefix}{i}.log"
            self._srv.dump(holder_log)
            self.procs.append(subprocess.Popen(["ssh", "-v", "-E", str(holder_log), *argv],
                                               stdin=subprocess.DEVNULL,
                                               stdout=subprocess.DEVNULL,
                                               stderr=subprocess.DEVNULL,
                                               start_new_session=True))
            if i % 5 == 0:
                log.wait_since(m, i, 20, wait_re)

    def release(self) -> None:
        """End and reap every holder (idempotent)."""
        for p in self.procs:
            if p.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(p.pid, signal.SIGTERM)
        for p in self.procs:
            try:
                p.wait(self._grace)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(p.pid, signal.SIGKILL)
                p.wait()
        self.procs.clear()

    def __enter__(self) -> SlotHolders:
        return self

    def __exit__(self, _t: type[BaseException] | None, _e: BaseException | None,
                 _tb: object) -> None:
        self.release()
