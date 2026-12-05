"""Readers and helpers for the AxlSsh idle suites (test/net/ssh/test_ssh_idle*.py):
the server's idle-drop lines, the guest's view of a login's port, ssh-peer.py
runs stamped by the host's clock, a server's slots held full by real ssh(1)
sessions, and what the hostile-idle suite reads around a paused peer (its
stream's sends, the probes and channels around its pause, its transcript).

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

from axltest.ssh_channel import GOT91
from axltest.ssh_rekey import TX_PAUSE_TAIL
from axltest.ssh_selftest import HOST_AS_SEEN, PEER, GuestLog, SelftestServer

__all__ = ["above_within", "accepted_port", "answered", "chan_probes_around_pause",
           "chans_open_at_line", "DBG", "DISC_RE", "drop_ms", "idle_count", "INACTIVE",
           "info_line_count", "line_of", "norm", "pause_ms", "paused_transcript", "peer_ts",
           "PROBE_CHAN_RE", "PROBE_GLOB_RE", "PROBE_RE", "probes_between", "RESTART_RE",
           "run_stamped", "server_secs", "SILENT", "SILENT_FOR", "SlotHolders", "Stamped",
           "stream_sends", "ts_gap", "UNUSED_FOR", "wait_probe_quiet", "within"]

# Guest DEBUG lines: timestamp, level, `ssh:func:line: ` (measured).
DBG = r"[0-9:.]+ \[DEBUG\] ssh:[a-z_0-9]+:[0-9]+: "
PROBE_CHAN_RE = DBG + r"idle: keepalive probe [0-9]+, as a channel request"
PROBE_GLOB_RE = DBG + r"idle: keepalive probe [0-9]+, as a global request"
PROBE_RE = DBG + r"idle: keepalive probe [0-9]+, as a (global|channel) request"
DISC_RE = DBG + r"disconnect: .*"
RESTART_RE = DBG + r"idle: last channel freed; unused clock restarts, [0-9]+ ms"
PAUSED_FOR_RE = re.compile(DBG + r"tx: input was paused for ([0-9]+) ms")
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


# --- around a paused peer (test_ssh_idle_hostile.py) ---------------------------------

_TX_RUN = re.compile(DBG + r"tx: [0-9]+ frames, ([0-9]+) bytes")
# A send of at least this many bytes is the stream's, not a reply's.
STREAM_SEND_MIN = 8192


def stream_sends(lines: Sequence[str]) -> tuple[int, int]:
    """The stream-sized sends in @lines -- whole `tx: F frames, B bytes`
    DEBUG lines with B >= STREAM_SEND_MIN -- as (how many, their bytes)."""
    sizes = [int(m.group(1)) for ln in lines if (m := _TX_RUN.fullmatch(ln))]
    big = [b for b in sizes if b >= STREAM_SEND_MIN]
    return len(big), sum(big)


def probes_between(lines: Sequence[str], a: str, b: str) -> int:
    """The probe lines (either kind) strictly between the first line
    matching regex @a whole and the first after it matching @b whole (or
    the end); 0 without an @a line."""
    ra, rb, rp = re.compile(a), re.compile(b), re.compile(PROBE_RE)
    n, inside = 0, False
    for ln in lines:
        if not inside:
            inside = ra.fullmatch(ln) is not None
        elif rb.fullmatch(ln):
            break
        elif rp.fullmatch(ln):
            n += 1
    return n


def chan_probes_around_pause(lines: Sequence[str]) -> tuple[int, int] | None:
    """The channel-request probes in @lines before the first whole input
    pause line, and those after it; None without a pause line -- there is
    then no after to count, and a check must not read one as 0."""
    rp, rq = re.compile(PROBE_CHAN_RE), re.compile(DBG + TX_PAUSE_TAIL)
    before, after, paused = 0, 0, False
    for ln in lines:
        if not paused and rq.fullmatch(ln):
            paused = True
        elif rp.fullmatch(ln):
            if paused:
                after += 1
            else:
                before += 1
    return (before, after) if paused else None


def chans_open_at_line(lines: Sequence[str], mark: int, at: str) -> int | None:
    """How many channels the boot's servers held open at the first line
    after @mark that regex @at matches (anywhere in the line): the whole
    `chan N: open` DEBUG lines before it, from the log's start, less the
    whole `chan N: closed` lines (a channel the application refused logs
    neither); None when no line after @mark matches. At the line itself, not
    after it: a drop frees its channel in the lines that follow."""
    ro, rc, ra = (re.compile(DBG + r"chan [0-9]+: open"), re.compile(DBG + r"chan [0-9]+: closed"),
                  re.compile(at))
    n = 0
    for i, ln in enumerate(lines):
        if i >= mark and ra.search(ln):
            return n
        if ro.fullmatch(ln):
            n += 1
        elif rc.fullmatch(ln):
            n -= 1
    return None


# A stamp's whole seconds: HH:MM:SS. Its fraction is never read (server_secs).
_STAMP = re.compile(r"([0-9]+):([0-9]+):([0-9]+)(?:\.[0-9]+)? ")


def _stamp_secs(line: str) -> int | None:
    m = _STAMP.match(line)
    if m is None:
        return None
    return (int(m.group(1)) * 60 + int(m.group(2))) * 60 + int(m.group(3))


def server_secs(lines: Sequence[str], a: str, b: str) -> int | None:
    """Whole seconds on the SERVER's clock from the first line matching regex
    @a whole to the first matching @b whole, read off the HH:MM:SS of their
    stamps; None unless both are found and stamped, and None for a span
    inside one second. A span across midnight wraps once.

    WHOLE SECONDS ONLY. A stamp's seconds are the RTC's and its fraction a
    monotonic counter's, with an unrelated epoch (AxlLog: precision, not an
    ordering key), so two fractions cannot be diffed: a sub-second pause once
    read as 86,399,704 ms. Each end is good to a second, so the span is too;
    one inside a single second is refused, not guessed. Time a short span
    with a line that carries the server's own monotonic measure, as
    pause_ms does."""
    ra, rb = re.compile(a), re.compile(b)
    ta = next((_stamp_secs(ln) for ln in lines if ra.fullmatch(ln)), None)
    tb = next((_stamp_secs(ln) for ln in lines if rb.fullmatch(ln)), None)
    if ta is None or tb is None or ta == tb:
        return None
    return tb - ta if tb > ta else tb - ta + 86_400


def pause_ms(lines: Sequence[str]) -> int | None:
    """The N of the server's ONE `tx: input was paused for N ms` DEBUG line
    in @lines -- an input pause's length on its monotonic clock, logged as
    the pause ends -- or None when there is not exactly one."""
    found = [int(m.group(1)) for ln in lines if (m := PAUSED_FOR_RE.fullmatch(ln))]
    return found[0] if len(found) == 1 else None


def line_of(lines: Sequence[str], regex: str) -> int | None:
    """The 1-based number of the first of @lines @regex matches whole."""
    rx = re.compile(regex)
    return next((i + 1 for i, ln in enumerate(lines) if rx.fullmatch(ln)), None)


def wait_probe_quiet(log: GuestLog, quiet: float, cap: float) -> bool:
    """Until the guest has written no keepalive probe line, on any server,
    for @quiet seconds; False at @cap. A probe line names no connection, so
    a scenario that COUNTS them needs the boot quiet first: holders just
    ended are still probed for a few seconds, until the guest has processed
    their closes (measured: two probed 2.7 s after the kill, X64). @quiet
    must exceed every running server's probe interval plus its reaper tick.
    Timed on the host's clock from the last change seen, so the stretch is
    never shorter than @quiet whatever a poll costs."""
    m = log.mark()
    t0 = time.monotonic()
    last, since = -1, t0
    while True:
        now = time.monotonic()
        cur = log.match_since(m, PROBE_RE)
        if cur != last:
            last, since = cur, now
        elif now - since >= quiet:
            return True
        if now - t0 >= cap:
            return False
        time.sleep(0.2)


_GOT91_RE = re.compile(GOT91)
_CHATTERED = re.compile(r"peer: chattered ([0-9]+)")
FLOOD_OPENS = 8000


def paused_transcript(text: str) -> bool:
    """The paused peer's transcript (ssh-peer.py login, test_ssh_idle_hostile's
    pause_peer) is exactly its lines: it opened, streamed, chattered K
    IGNOREs, flooded FLOOD_OPENS opens on the seqs right after them, and
    half-closed. Whether the flood's write finished before the half-close
    depends on how much of it the socket buffers took, so that line is
    either form -- each pinned whole."""
    lines = text.split("\n")
    k = next((int(m.group(1)) for ln in lines if (m := _CHATTERED.fullmatch(ln))), None)
    if k is None:
        return False
    got91 = next((ln for ln in lines if _GOT91_RE.fullmatch(ln)), "")
    head = ["peer: authenticated", "peer: sent 90 seq=2", got91, "peer: sent 98 seq=3",
            f"peer: chattered {k}",
            f"peer: writing {FLOOD_OPENS} x 90 seqs={4 + k}..{4 + k + FLOOD_OPENS - 1}"]
    return any(text.rstrip("\n") == "\n".join([*head, w, "peer: shut down writing"])
               for w in (f"peer: wrote {FLOOD_OPENS} x 90", "peer: flood cut short"))


_ANSWERED = re.compile(r"peer: answered keepalive (80|98)")
_NORM_DROP = re.compile(r"peer: answered keepalive (80|98)|peer: rekeyed, started by the server")
_SENT_SEQ = re.compile(r"(peer: sent [0-9]+) seq=[0-9]+")


def norm(text: str) -> list[str]:
    """A peer's transcript with the lines a probe adds taken out and the
    seqs dropped: a keepalive answer is a packet, so how many the server's
    probes drew (a timing matter) moves every later seq. What the answers
    were is graded separately (answered)."""
    out: list[str] = []
    for ln in text.rstrip("\n").split("\n"):
        if _NORM_DROP.fullmatch(ln):
            continue
        m = _SENT_SEQ.fullmatch(ln)
        out.append(m.group(1) if m else ln)
    return out


def answered(text: str) -> int:
    """How many keepalives a peer's transcript says it answered."""
    return sum(1 for ln in text.split("\n") if _ANSWERED.fullmatch(ln))
