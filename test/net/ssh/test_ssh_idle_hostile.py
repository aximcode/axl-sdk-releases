"""AxlSsh's idle rules -- sshd's UnusedConnectionTimeout and
ClientAliveInterval / ClientAliveCountMax (spec
docs/superpowers/specs/2026-08-21-axl-ssh-design.md section 12a.5) --
against HOSTILE byte-level peers (ssh-peer.py): above all the peer that
output backpressure has paused and that then half-closes, which held its
slot for as long as it did not read until the idle rules bounded it.
test_ssh_idle.py proves the same rules against a real ssh(1).

THREE PARTS, ONE BOOT EACH (a boot is what the pool parallelises; this was
one boot of all five scenarios):
  pause    paused-half-close keepalive-held-in-rekey pause-mid-rekey
  control  paused-half-close-control
  churn    channel-churn-unused
A part's scenarios follow BUDGETS' order, and the parts together run every
one (both asserted at import). Every part boots all five servers, so each
scenario keeps its server and its place in that server's history. NOT its
place in the BOOT's: several counts read every server's lines --
keepalive-held-in-rekey's probes_between, and pause-mid-rekey's pause, resume
and rekey counts since its mark. keepalive-held-in-rekey follows
paused-half-close directly, and the holders that scenario ended are still
probed for a few seconds, so it waits for a quiet boot first
(wait_probe_quiet). pause-mid-rekey follows keepalive-held-in-rekey, whose
rekey lines on B all come before its own mark.

ONE BOOT, FIVE SERVERS. Each scenario's settings leave ONE mechanism that can
end it; a peer that answers keepalives is immune to client-alive.

  server  port  settings                      scenarios
  A       2222  channels=1 rekeylimit=65536   channel-churn-unused
                unused=3 alive=5:2 (tick
                1500 ms)
  B       2223  unused 0, alive 2:3,          keepalive-held-in-rekey
                rekeylimit 65536 (tick 1000)
  C       2224  unused 0, alive 2:2 (1000),   paused-half-close
                channels3=1
  D       2225  unused 0, alive 0:0,          paused-half-close-control
                channels4=1
  E       2226  unused 0, alive 2:10 (1000),  pause-mid-rekey
                channels5=1

B to E are the fixture's password-only servers (port2, port3=, port4=,
port5=); B has no channel hooks, so every CHANNEL_OPEN there is refused.

THE DROP BOUND is (count_max + 1) x (interval + tick) after the peer was last
heard: 9 s for C, 33 s for E. Every bound is read off the SERVER's clock (the
DEBUG `idle: dropping, ... for N ms` lines, axltest.ssh_idle); host waits are
loose sanity limits. The bound already spends a whole tick per probe
interval; what it cannot contain is a tick the loop DISPATCHES late, and C's
check allows 1 s for that across its three deciding ticks, as
test_ssh_idle.py does: the window holds fifteen connected holders, and a
loaded host delays a dispatch whatever they are doing.

THE ONE-FREE-SLOT SERVER. C and D are each filled with fifteen real `ssh -N`
holders before their scenario (SlotHolders): an authenticated connection is
never evicted and ssh(1) answers every probe, so the paused peer takes the
sixteenth slot and a later arrival gets in only if the paused peer's slot was
freed. The holders log in by public key, which these servers accept with NO
principal (no publickey hook), so their transcripts are hold-*.log rather
than ssh-*.log: finish() counts one principal release per ssh-*.log login,
and so is the follow-up `ssh host true` kept out of that count
(followup-*.log).

sshloglevel=debug for the whole boot: the pause, probe, rekey and drop lines
are DEBUG, and at the default level a DEBUG line is ABSENT.

Ported from test-ssh-idle-hostile-{pause,control,churn}-qemu.sh and
lib/ssh-idle-hostile-cases.sh. SSH_HOSTILE_ONLY and the SSH_HOSTILE_ABUSE=0
control are not ported, as in the earlier batches.
"""
from __future__ import annotations

import functools
import hashlib
import re
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest

from axltest import Guest
from axltest.load_witness import (STARVE_MAX_MS, HostLoadSampler, thread_run_delays,
                                  window_max_ms)
from axltest.ssh import peer_tool
from axltest.ssh_channel import RCPT, got91
from axltest.ssh_idle import (DBG, DISC_RE, INACTIVE, PROBE_CHAN_RE, PROBE_GLOB_RE, RESTART_RE,
                              SILENT, SILENT_FOR, UNUSED_FOR, SlotHolders, Stamped, above_within,
                              accepted_port, answered, chan_probes_around_pause,
                              chans_open_at_line, drop_ms, idle_count, info_line_count, line_of,
                              norm, pause_ms, paused_transcript, peer_ts, probes_between,
                              stream_sends, ts_gap, wait_probe_quiet, within)
from axltest.ssh_rekey import (DONE_TAIL, HELD_TAIL, OURS_TAIL, PEER_TAIL, TX_PAUSE_TAIL,
                               stream_pattern)
from axltest.ssh_selftest import PEER, SelftestServer, chan_open, chan_req, exec_req

# The one-free-slot holders are real ssh(1): without it there is nothing to
# run (the bash exited 77, a SKIP, the same way).
pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.builds("ssh-server-selftest", "tools"),
              pytest.mark.needs("ssh")]

# Seconds each scenario may take, summed into its part's deadline: the
# CEILING the boot ends at only when the host's finish signal never comes, so
# a passing run does not pay it. Measured 2026-10-10 at host load 0-1, x64 and
# aa64 within 1 s of each other: paused-half-close 16, control 27,
# held-in-rekey 4-5, churn 14-15; mid-rekey 21 (both arches, host load 2-3,
# two suites at once). Each budget is about 1.5x that, and at least twice it
# where the scenario is a few seconds. keepalive-held-in-rekey's also covers
# the >= 4 s of quiet it waits for before it begins. The order is the one
# boot's (module docstring).
BUDGETS = {"paused-half-close": 24, "paused-half-close-control": 36,
           "keepalive-held-in-rekey": 15, "channel-churn-unused": 22, "pause-mid-rekey": 32}
PARTS = {"pause": ("paused-half-close", "keepalive-held-in-rekey", "pause-mid-rekey"),
         "control": ("paused-half-close-control",),
         "churn": ("channel-churn-unused",)}


def _in_order(part: tuple[str, ...]) -> bool:
    order = list(BUDGETS)
    at = [order.index(s) if s in order else -1 for s in part]
    return -1 not in at and at == sorted(set(at))


# Every scenario runs, and each part in the one boot's order: a name dropped
# from a part would otherwise never run and nothing would say so, and the
# counts that read every server's lines hold only in that order.
assert {s for part in PARTS.values() for s in part} == set(BUDGETS), "PARTS must cover BUDGETS"
assert all(_in_order(p) for p in PARTS.values()), "each part must follow BUDGETS' order"

GRACE_SEC = 60
REKEY_LIMIT = 65536
PORT_B, PORT_C, PORT_D, PORT_E = 2223, 2224, 2225, 2226
EXTRA_ARGS = (f"{PORT_B} {GRACE_SEC} channels=1 sshloglevel=debug rekeylimit={REKEY_LIMIT} "
              f"unused=3 alive=5:2 unused2=0 alive2=2:3 rekeylimit2={REKEY_LIMIT} "
              f"port3={PORT_C} unused3=0 alive3=2:2 channels3=1 port4={PORT_D} unused4=0 "
              f"alive4=0:0 channels4=1 port5={PORT_E} unused5=0 alive5=2:10 channels5=1")

ACCEPTED_PK = r".*Accepted publickey for root from .*"
PAUSE_RE = DBG + TX_PAUSE_TAIL
RESUME_RE = DBG + r"tx: resuming input, peak [0-9]+ bytes queued"
OURS_RE = DBG + OURS_TAIL
DONE_RE = DBG + DONE_TAIL
HELD_RE = DBG + HELD_TAIL
STARTED_PEER_RE = DBG + PEER_TAIL
CLOSED_RE = DBG + r"chan [0-9]+: closed"
SILENT_ANY_RE = rf".*ssh(:[a-z_]+:[0-9]+)?: {SILENT} from user pwuser .*"
IDLE_ANY = f"({INACTIVE}|{SILENT})"
# One message of 16,000 zero bytes: an IGNORE's body.
IGN = "00" * 16000

# THE PAUSED PEER -- a dead reader, built the way one really goes dead. A
# flood of requests alone does not hold the server paused: its replies
# (8,000 or 24,000 OPEN_FAILUREs, 0.35-1 MB) drain into QEMU's host socket
# and the peer's receive buffer within milliseconds whether or not the peer
# reads (measured: every pause resumed 11-38 ms later, with default buffers
# and with a 4 KB SO_RCVBUF), and a half-close then reaches a server that is
# reading again. So the host's buffers are filled FIRST:
#   1. a session with the largest window (2^32-1) and an exec "stream" of
#      STREAM_BYTES, after which the peer reads nothing;
#   2. the host waits until the server's stream output stops leaving -- no
#      send of a stream-sized run (8 KB or more) for QUIET_SEC -- with the
#      host side full, the transmit queue then sits at or above TXQ_LOW,
#      which stops channel output (rule 7 in axl-ssh-server.c);
#   3. only then the 8,000 opens: their replies go straight onto that queue,
#      past TXQ_HIGH, and the input pause engages and STAYS.
# The peer sends an IGNORE every second while it waits (`chatter`): it has
# stopped reading, not talking, and client-alive would otherwise end it
# before the flood -- correctly, but that is not the path under test. After
# the pause it half-closes and holds, reading nothing.
#
# STREAM_BYTES: measured 2026-10-10, the stream stops leaving after 2,886,824
# bytes on both arches (44 stream-sized sends; run to run the same figure,
# the host's buffers being what fills). 16 MiB is over five times that, so
# the stream is still running -- never finished -- when it stalls.
STREAM_BYTES = 16777216
QUIET_SEC = 2
FILL_POLL_S = 0.25
FILL_CAP_S = 60


@functools.cache
def nosuch() -> str:
    """A CHANNEL_OPEN of a type no server knows (ssh-peer.py open-hex): what
    the floods send, each drawing an OPEN_FAILURE."""
    return peer_tool("open-hex", "--type", "nosuch")


def pw_login(srv: SelftestServer) -> list[str]:
    """ssh-peer.py login's arguments as pwuser, after the address."""
    return ["--user", "pwuser", "--password", srv.passwords["pwuser"]]


def read(path: Path) -> str:
    return path.read_text(errors="replace") if path.is_file() else ""


def lines_of(path: Path, line: str) -> int:
    """How many lines of host file @path are exactly @line."""
    return read(path).split("\n").count(line)


def transcript(text: str) -> str:
    """A transcript's text as a shell's $(cat) holds it: trailing newlines
    gone, so it compares with a list of lines joined."""
    return text.rstrip("\n")


def secs(a: float, b: float) -> float:
    """Seconds, to 0.1, from host clock reading @a to @b."""
    return round(b - a, 1)


def slot_login(srv: SelftestServer, port: int, name: str) -> tuple[int, str]:
    """A password login to host @port that does nothing more, kept as
    ssh-peer-@name.log (a success owes a principal release): its exit and
    transcript."""
    return srv.peer("login", *pw_login(srv), name=name, timeout=30, port=port)


@dataclass
class Paused:
    """What pause_peer saw: the mark before it; whether the stream stopped
    leaving (@filled), its stream-sized sends and their bytes so far
    (@fill), how long that took on the host (@fill_secs); the host's clock
    as the flood was let go (@t_flood) and, then, the run delays of the
    QEMU process's threads and the peer's (@delays, run_delays); whether the
    pause line came (@paused), and the host's clock at it (@t_pause); the
    peer itself."""
    mark: int
    filled: bool
    fill: tuple[int, int]
    fill_secs: float
    t_flood: float
    delays: tuple[dict[int, int] | None, dict[int, int] | None]
    paused: bool
    t_pause: float
    proc: subprocess.Popen[bytes]
    started: float

    def end(self) -> None:
        """End the peer, if it still runs, and reap it."""
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()

    def wait(self, limit: float = 120) -> int | None:
        """The peer's exit, waited for until @limit seconds after it
        started; None (killed) past that."""
        try:
            return self.proc.wait(max(self.started + limit - time.monotonic(), 0))
        except subprocess.TimeoutExpired:
            self.end()
            return None


def run_delays(srv: SelftestServer,
               peer: int) -> tuple[dict[int, int] | None, dict[int, int] | None]:
    """The run delays so far of the guest's QEMU threads and of the peer's
    (thread_run_delays); either None when unreadable."""
    qpid = srv.guest.qemu_pid
    return (thread_run_delays(qpid) if qpid else None), thread_run_delays(peer)


def pause_peer(srv: SelftestServer, port: int, name: str, *, open_body: str | None = None,
               stream: int = STREAM_BYTES, flood: str | None = None,
               tail: str = "shutdown,hold:60", extra: Sequence[str] = ()) -> Paused:
    """The paused peer's whole choreography (above) against the server on
    host @port, its transcript ssh-@name.log. @open_body replaces the session
    open (OPEN_BIG), @stream the stream's length, @flood the flood action(s)
    (8,000 opens), @tail what the peer does once the pause line was seen
    (half-close and hold); @extra adds login options."""
    log = srv.guest_log()
    g1, g2 = srv.tmp / f"{name}.fill", srv.tmp / f"{name}.pause"
    if open_body is None:
        open_body = chan_open(0, window=4294967295, maxpkt=32768)
    if flood is None:
        flood = f"flood:8000:90:{nosuch()}"
    m = log.mark()
    t0 = time.monotonic()
    out = srv.tmp / f"ssh-{name}.log"
    srv.dump(out)
    script = (f"send:90:{open_body},expect:91,send:98:{exec_req(f'stream {stream}')},"
              f"chatter:1:{g1},{flood},await:{g2},{tail}")
    with out.open("wb") as o:
        proc = subprocess.Popen([sys.executable, "-I", "-u", str(PEER), "login", "127.0.0.1",
                                 str(port), *pw_login(srv), *extra, "--script", script],
                                stdin=subprocess.DEVNULL, stdout=o, stderr=subprocess.STDOUT)
    try:
        # Until no stream-sized send has left for QUIET_SEC; at most
        # FILL_CAP_S.
        filled, last, quiet = False, (0, 0), 0
        for _ in range(int(FILL_CAP_S / FILL_POLL_S)):
            time.sleep(FILL_POLL_S)
            cur = stream_sends(log.since(m))
            if cur[0] > 0 and cur == last:
                quiet += 1
                if quiet >= QUIET_SEC / FILL_POLL_S:
                    filled = True
                    break
            else:
                quiet = 0
            last = cur
        fill_secs = secs(t0, time.monotonic())
        t_flood = time.monotonic()
        delays = run_delays(srv, proc.pid)
        g1.touch()
        paused = log.wait_since(m, 1, 30, PAUSE_RE)
        t_pause = time.monotonic()
        g2.touch()
    except BaseException:
        # The bash's `timeout 120` and its cleanup: never left running.
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        raise
    return Paused(m, filled, last, fill_secs, t_flood, delays, paused, t_pause, proc, t0)


@pytest.mark.guest("standard")
@pytest.mark.parametrize("part", [pytest.param("pause", marks=pytest.mark.est(84)),
                                  pytest.param("control", marks=pytest.mark.est(71)),
                                  pytest.param("churn", marks=pytest.mark.est(55))])
def test_the_idle_rules_bound_hostile_peers(part: str, guest: Guest, axl_build: Path,
                                            tmp_path: Path) -> None:
    scenarios = PARTS[part]
    with SelftestServer(guest, axl_build, tmp_path, grace=GRACE_SEC, extra_args=EXTRA_ARGS,
                        forwards=(PORT_B, PORT_C, PORT_D, PORT_E),
                        budgets={s: BUDGETS[s] for s in scenarios}) as srv:
        srv.boot()
        for s in scenarios:
            t0 = time.monotonic()
            SCENARIOS[s](srv)
            # What the budgets were sized from: shown with -s, or on a failure.
            print(f"  {s} took {time.monotonic() - t0:.0f}s")
        srv.finish()


def _paused_half_close(srv: SelftestServer) -> None:
    """Server C (unused 0, alive 2:2), one free slot: fifteen holders, then
    the paused peer (pause_peer), which half-closes as soon as the pause line
    is seen. Paused, the server parses nothing and reads nothing more, so the
    peer is never heard again and nothing it sends can answer a probe: the
    bound holds from the last bytes heard, where the receive parked at the
    pause. The pause must PERSIST up to the drop -- no resume line. A probe
    due while the output is paused is COUNTED but not queued (spec 12a.7
    deviation 8), so no probe of its channel follows the pause line, and the
    third due tick ends it with the unresponsive line.

    THE PEER IS HEARD UNTIL THE PAUSE: its chatter, then its flood, keep
    bytes arriving, so its silence clock starts at the pause. It once did
    not: ssh-peer.py sealed the whole flood (8000 packets of pure-Python
    chacha20-poly1305) before writing a byte, and on a loaded host that took
    1.9-6.6 s -- past the 2 s keepalive interval, so the guest probed the
    peer's channel before the pause and the silence that ends it began early
    (measured 2026-11-14 on the wire). The flood is still sealed whole before
    it is written, but meanwhile its first packet's bytes trickle out one at
    a time (Conn.seal_heard): any byte restarts the silence clock, and the
    server parses nothing until the packet is whole. The pre-pause probes
    are still counted and printed; nothing excuses a check by them.

    Which probes are the peer's rests on it holding the one open channel:
    the CONTROL counts the channels open at the drop (chans_open_at_line)."""
    check, log = srv.check, srv.guest_log()
    port = srv.fwd[PORT_C]
    ssh_c = srv.pk_opts(port)
    m = log.mark()
    with SlotHolders(srv) as holders:
        holders.fill(15, ACCEPTED_PK, "hold-c", *ssh_c, "-N", "root@127.0.0.1")
        # fill() has already waited for all fifteen accept lines (its last
        # wave); this only stands where the bash's fixed second was, the
        # same condition, which holds at once.
        log.wait_since(m, 15, 10, ACCEPTED_PK)
        held = log.match_since(m, ACCEPTED_PK)
        pp = pause_peer(srv, port, "halfclose")
        try:
            full_rc, full = srv.peer("kexwait", "--hold", "1", name="full-c", timeout=20,
                                     port=port)
            dropped = log.wait_since(pp.mark, 1, 25, SILENT_ANY_RE)
            t_drop = time.monotonic()
            chans = chans_open_at_line(log.lines(), pp.mark,
                                       DBG + r"idle: dropping, nothing heard for [0-9]+ ms")
            since = log.since(pp.mark)
            ms = drop_ms(since, SILENT_FOR)
            hc_port = accepted_port(since, "password", "pwuser")
            resumed = log.match_since(pp.mark, RESUME_RE)
            around = chan_probes_around_pause(since)
            pre: int | str = around[0] if around is not None else "unseen"
            post: int | None = around[1] if around is not None else None
            host_gap = secs(pp.t_pause, t_drop)
            print(f"  paused-half-close: stream stopped leaving after {pp.fill_secs}s (sends "
                  f"bytes: {pp.fill[0]} {pp.fill[1]}); dropped after {ms} ms of silence (server "
                  f"clock), {host_gap}s after the pause (host); resumes {resumed}; channel probes "
                  f"{pre} before the pause, {post} after")
            follow = srv.tmp / "followup-c.log"
            srv.dump(follow)
            follow_rc = srv.bounded("followup-c", 30, ["ssh", "-v", "-E", str(follow), *ssh_c,
                                                       "root@127.0.0.1", "true"],
                                    stdout=srv.tmp / "followup-c.out")
            check(f"paused-half-close PRECONDITION: 15 holders logged in ({held})", held == 15)
            check("paused-half-close GUARD (the proof is the persisted pause below): the stream "
                  "stopped leaving -- host buffers full", pp.filled)
            check("paused-half-close PRECONDITION: the server paused the peer's input",
                  pp.paused and log.match_since(pp.mark, PAUSE_RE) == 1)
            check("paused-half-close PRECONDITION: the server was full while it was paused "
                  "(peer: refused, rc 5)", full_rc == 5 and transcript(full) == "peer: refused",
                  f"rc {full_rc}")
            check(f"paused-half-close CONTROL: the paused peer's was the boot's one open channel "
                  f"when it was dropped ({chans} open), so the channel probes counted are its "
                  f"own", chans == 1)
            check("paused-half-close: the peer opened, streamed, flooded once the stream "
                  "stalled, and half-closed",
                  paused_transcript(read(srv.tmp / "ssh-halfclose.log")))
            check("paused-half-close: the pause persisted until the drop (no resume line)",
                  resumed == 0)
            check("paused-half-close: the unresponsive line at INFO, once, for the peer's port",
                  dropped and hc_port is not None
                  and info_line_count(log.since(pp.mark), SILENT, "pwuser", hc_port) == 1,
                  f"port {hc_port}")
            check(f"paused-half-close: dropped within the 9 s bound + 1 s, no sooner than the "
                  f"third due tick (server clock, {ms})", within(ms, 6000, 10000))
            check(f"paused-half-close: sanity -- the drop came within the bound + 3 s of the "
                  f"pause on the host ({host_gap}s)", within(host_gap, 0, 12))
            check(f"paused-half-close: no probe was queued while paused (no probe of the peer's "
                  f"channel after the pause line; {pre} before it)", post == 0)
            check("paused-half-close: no disconnect: line (abortive, as sshd's cleanup_exit)",
                  log.match_since(pp.mark, DISC_RE) == 0)
            check(f"paused-half-close: the follow-up ssh host true got the freed slot (rc "
                  f"{follow_rc})", follow_rc == 0)
        finally:
            pp.end()


def _paused_half_close_control(srv: SelftestServer) -> None:
    """The same peer against server D (unused 0, alive 0:0): nothing may end
    it, so the drop above is the idle rules' and nothing else's. First the
    control for `--keepalive ignore` itself: against a server that never
    probes, a peer that ignores keepalives prints no `ignored keepalive` line
    -- the lines the other scenarios count are the server's probes, not
    something the peer makes up. Then, with one slot free, the paused peer
    takes it; past the bound + 5 s the pause has not resumed and the next
    arrival is REFUSED. Ending the peer gives the slot back."""
    check, log = srv.check, srv.guest_log()
    port = srv.fwd[PORT_D]
    rc, _ = peer_ts(srv, "ignorectl", "login", *pw_login(srv), "--keepalive", "ignore",
                    "--script", "idle:5", port=port)
    check("paused-half-close-control: --keepalive ignore prints no ignored line against a "
          "server that never probes",
          rc == 0 and transcript(read(srv.tmp / "ssh-ignorectl.log")) == "peer: authenticated",
          f"rc {rc}")
    # D has no unused timeout, so freeing its last started session restarts
    # nothing and says nothing. The answered global request after the CLOSE
    # orders the check after the slot was freed: the server handles them in
    # turn on one connection.
    m0 = log.mark()
    rc, _ = peer_ts(srv, "unusedoff", "login", *pw_login(srv), "--script",
                    f"send:90:{chan_open(0)},expect:91,send:98:{chan_req('shell', 1)},expect:99,"
                    f"expect:93,send:97:{RCPT},expect:97,global:x@y:1,expect:82", port=port)
    check("paused-half-close-control: a started session opened and closed on D (unused off), "
          "then a global request answered", rc == 0 and log.match_since(m0, CLOSED_RE) == 1,
          f"rc {rc}")
    check("paused-half-close-control: ...and freeing it restarted no unused clock (no restart "
          "line)", log.match_since(m0, RESTART_RE) == 0)
    ssh_d = srv.pk_opts(port)
    m1 = log.mark()
    with SlotHolders(srv) as holders:
        holders.fill(15, ACCEPTED_PK, "hold-d", *ssh_d, "-N", "root@127.0.0.1")
        log.wait_since(m1, 15, 10, ACCEPTED_PK)
        held = log.match_since(m1, ACCEPTED_PK)
        pp = pause_peer(srv, port, "halfclose-ctl")
        try:
            # The bound (9 s) + 5 s, on the HOST clock from the pause line.
            # D runs no idle rule, so the guest writes no line that times
            # this wait: its LENGTH is the subject. The host's elapsed
            # reading at the refused arrival is printed as information; it
            # is not checked: after this sleep it cannot be less.
            time.sleep(14)
            resumed = log.match_since(pp.mark, RESUME_RE)
            refused_rc, refused = slot_login(srv, port, "control-refused")
            el = secs(pp.t_pause, time.monotonic())
            m3 = log.mark()
        finally:
            pp.end()
        gone = log.wait_since(m3, 1, 20, "SERVER: PRINCIPAL-RELEASED")
        print(f"  paused-half-close-control: stream stopped leaving after {pp.fill_secs}s (sends "
              f"bytes: {pp.fill[0]} {pp.fill[1]}); resumes in 14 s: {resumed}")
        back_rc, back = slot_login(srv, port, "control-back")
        check(f"paused-half-close-control PRECONDITION: 15 holders logged in ({held})",
              held == 15)
        check("paused-half-close-control GUARD (the proof is the persisted pause below): the "
              "stream stopped leaving -- host buffers full", pp.filled)
        check("paused-half-close-control PRECONDITION: the server paused the peer's input",
              pp.paused and log.match_since(pp.mark, PAUSE_RE) == 1)
        check("paused-half-close-control: the peer opened, streamed, flooded once the stream "
              "stalled, and half-closed",
              paused_transcript(read(srv.tmp / "ssh-halfclose-ctl.log")))
        print(f"  paused-half-close-control: the refused arrival came {el}s after the pause "
              f"line (host)")
        check("paused-half-close-control: the pause persisted past C's 9 s bound + 5 s (no "
              "resume line)", resumed == 0)
        check(f"paused-half-close-control: ...and the peer still held the slot -- the next "
              f"arrival was refused ({el}s after the pause line, host)",
              refused_rc == 5 and transcript(refused) == "peer: refused", f"rc {refused_rc}")
        since = log.since(pp.mark)
        check("paused-half-close-control: no idle line and no probe meanwhile",
              idle_count(since, "pwuser", IDLE_ANY) == 0
              and log.match_since(pp.mark, f"({PROBE_GLOB_RE}|{PROBE_CHAN_RE})") == 0)
        check("paused-half-close-control: ending the peer released its connection", gone)
        check("paused-half-close-control: ...and the slot came back",
              back_rc == 0 and transcript(back) == "peer: authenticated", f"rc {back_rc}")


def _keepalive_held_in_rekey(srv: SelftestServer) -> None:
    """Server B (alive 2:3, rekeylimit 65536). Five 16,000-byte IGNOREs carry
    the server's inbound count past the limit, so the SERVER starts an
    exchange; the peer answers its KEXINIT at once and then holds its
    KEX_ECDH_INIT for 3.5 s, past one probe interval (a probe comes due 2-3 s
    after the peer was last heard, at a 1 s tick). That probe falls between
    the server's KEXINIT and its NEWKEYS, so it must be HELD -- the peer's
    wire check ends the run as `peer: got 80 inside the server's exchange`
    if it is not -- and sealed after the server's NEWKEYS, where the peer,
    which ignores keepalives, reads it. Every KEX packet the server decodes
    resets the count (sshd's packet.c:1814), and the stall is far inside the
    drop bound, (3 + 1) x (2 + 1) = 12 s."""
    check, log = srv.check, srv.guest_log()
    # The probes it counts are anyone's: run it on a quiet boot. The longest
    # probe interval + tick of a server with connections before it is C's
    # 2 s + 1 s (paused-half-close's holders), so 4 s of quiet.
    quiet = wait_probe_quiet(log, 4, 20)
    m = log.mark()
    rc, stamped = peer_ts(srv, "heldka", "login", *pw_login(srv), "--keepalive", "ignore",
                          "--script", f"burst:5:2:{IGN},rekey:server:3.5,idle:1,global:x@y:1,"
                          f"expect:82", port=srv.fwd[PORT_B])
    tr = srv.tmp / "ssh-heldka.log"
    ign = lines_of(tr, "peer: ignored keepalive 80")
    inside = probes_between(log.since(m), OURS_RE, DONE_RE)
    x = ts_gap(stamped, "peer: sent burst 5 x 2 seqs=2..6", "peer: rekeyed, started by the server")
    print(f"  keepalive-held-in-rekey: {ign} ignored after the exchange; {inside} probe(s) inside "
          f"it; exchange {x}s (host) against the 12 s bound")
    want = ["peer: authenticated", "peer: sent burst 5 x 2 seqs=2..6",
            "peer: rekeyed, started by the server", *["peer: ignored keepalive 80"] * ign,
            "peer: sent 80 seq=0", "peer: got 82"]
    check("keepalive-held-in-rekey PRECONDITION: no other connection was being probed as it "
          "began (4 s quiet)", quiet)
    check("keepalive-held-in-rekey: nothing 50+ inside the server's exchange; the held "
          "keepalive came after its NEWKEYS",
          rc == 0 and transcript(read(tr)) == "\n".join(want), f"rc {rc}")
    check(f"keepalive-held-in-rekey: at least one probe fell inside the exchange, and each "
          f"reached the peer after it ({inside} in, {ign} after)", inside >= 1 and ign == inside)
    check("keepalive-held-in-rekey: one exchange, the server's, completed, holding output",
          log.match_since(m, OURS_RE) == 1 and log.match_since(m, DONE_RE) == 1
          and log.match_since(m, HELD_RE) >= 1)
    srv.settle(m, 1, "keepalive-held-in-rekey")
    check("keepalive-held-in-rekey: no idle drop line",
          idle_count(log.since(m), "pwuser", IDLE_ANY) == 0)


def _still(stamped: Sequence[Stamped]) -> tuple[float | None, float | None]:
    """From the churn peer's stamped run: seconds, to 0.1, from its second
    `peer: got 97` (the last channel released) to its last `peer: got 82`,
    and to its last `peer: closed`; (None, None) unless all three are
    there."""
    got97 = [t for t, ln in stamped if ln == "peer: got 97"]
    b = [t for t, ln in stamped if ln == "peer: got 82"]
    c = [t for t, ln in stamped if ln == "peer: closed"]
    if len(got97) < 2 or not b or not c:
        return None, None
    return round(b[-1] - got97[1], 1), round(c[-1] - got97[1], 1)


def _channel_churn_unused(srv: SelftestServer) -> None:
    """Server A (unused 3, tick 1500 ms). Client-alive is ON here (5:2)
    because A also serves the boot's other settings; this peer answers every
    probe, so alive cannot end it, and what is graded is the server's exact
    restart line, not drop timing alone (a tick that divides the unused
    period hides a missed restart from timing).

    Two started sessions, held 5 s -- past the unused period, but in use.
    The SECOND is closed first: one is still in use, so the clock must NOT
    restart. `pick:0` points the peer back at the first, which it then
    closes: the last channel in use is freed, and the clock restarts there
    -- exactly one `unused clock restarts, 3000 ms` line. Two seconds on the
    peer is still connected (its global request is answered), and the drop
    comes more than 3000 ms after the restart, within a tick plus slack.

    The variant: one started session, half-closed (EOF, no CLOSE), held 5 s
    -- still in use, as sshd never closes a session channel on EOF alone, so
    the peer is still connected; then it closes and leaves."""
    check, log = srv.check, srv.guest_log()
    co, co1, shell = chan_open(0), chan_open(1), chan_req("shell", 1)
    m = log.mark()
    rc, stamped = peer_ts(srv, "churn", "login", *pw_login(srv), "--script",
                          f"send:90:{co},expect:91,send:98:{shell},expect:99,expect:93,"
                          f"send:90:{co1},expect:91,send:98:{shell},expect:99,expect:93,"
                          f"hold:5,send:97:{RCPT},expect:97,pick:0,send:97:{RCPT},expect:97,"
                          f"idle:2,global:x@y:1,expect:82,idle:8")
    since = log.since(m)
    ms = drop_ms(since, UNUSED_FOR)
    still = _still(stamped)
    shown = "none none" if still[0] is None else f"{still[0]:.1f} {still[1]:.1f}"
    print(f"  channel-churn-unused: restart lines {log.match_since(m, RESTART_RE)}; dropped "
          f"{ms} ms after the restart (server clock); 82 / closed at {shown}s after the "
          f"release (host)")
    since = log.since(m)
    text = read(srv.tmp / "ssh-churn.log")
    want = ["peer: authenticated", "peer: sent 90", got91(text), "peer: sent 98", "peer: got 99",
            "peer: got 93 bytes=2097152", "peer: sent 90", got91(text, 2), "peer: sent 98",
            "peer: got 99", "peer: got 93 bytes=2097152", "peer: sent 97", "peer: got 97",
            "peer: sent 97", "peer: got 97", "peer: sent 80", "peer: got 82", "peer: closed"]
    check("channel-churn-unused: two sessions, the second closed, then the first; connected 2 s "
          "on; then ended (rc 4)",
          rc == 4 and norm(text) == want and log.match_since(m, CLOSED_RE) == 2, f"rc {rc}")
    # Where it sits: the server logs `chan N: closed` before it frees the
    # slot (chan_close_slot), so the LAST release's restart line follows the
    # SECOND closed line; a restart at the first release falls between the
    # two. Counting alone cannot tell those apart.
    closed_at = [i + 1 for i, ln in enumerate(since) if re.fullmatch(CLOSED_RE, ln)]
    closed2 = closed_at[1] if len(closed_at) >= 2 else None
    restart = line_of(since, RESTART_RE)
    check(f"channel-churn-unused: one restart line -- at the LAST channel's release, not the "
          f"first's (restart at line {restart or 'none'}, the second closed at "
          f"{closed2 or 'none'})",
          log.match_since(m, RESTART_RE) == 1 and closed2 is not None and restart is not None
          and restart > closed2)
    check("channel-churn-unused: ...and it set exactly the unused period, 3000 ms",
          log.match_since(m, DBG + r"idle: last channel freed; unused clock restarts, 3000 ms")
          == 1)
    check(f"channel-churn-unused: dropped more than 3000 ms after the restart, within a tick + "
          f"1 s (server clock, {ms})", above_within(ms, 3000, 5500))
    check("channel-churn-unused: one inactive line for pwuser, no unresponsive line, no "
          "disconnect: line",
          idle_count(since, "pwuser", INACTIVE) == 1 and idle_count(since, "pwuser", SILENT) == 0
          and log.match_since(m, DISC_RE) == 0)
    check(f"channel-churn-unused: sanity -- still answered 2 s after the release (host: "
          f"{still[0] if still[0] is not None else 'none'}s)", within(still[0], 2, 8))
    check(f"channel-churn-unused: sanity -- ended within 8 s of the release (host: "
          f"{still[1] if still[1] is not None else 'none'}s)", within(still[1], 2, 8))
    m2 = log.mark()
    rc, _ = peer_ts(srv, "churneof", "login", *pw_login(srv), "--script",
                    f"send:90:{co},expect:91,send:98:{shell},expect:99,expect:93,"
                    f"send:96:{RCPT},hold:5,global:x@y:1,expect:82,send:97:{RCPT},expect:97")
    srv.settle(m2, 1, "channel-churn-unused (eof)")
    text = read(srv.tmp / "ssh-churneof.log")
    want = ["peer: authenticated", "peer: sent 90", got91(text), "peer: sent 98", "peer: got 99",
            "peer: got 93 bytes=2097152", "peer: sent 96", "peer: sent 80", "peer: got 82",
            "peer: sent 97", "peer: got 97"]
    check("channel-churn-unused (eof): a half-closed session held 5 s is still in use -- "
          "connected, then closed by the peer (rc 0)", rc == 0 and norm(text) == want, f"rc {rc}")
    check("channel-churn-unused (eof): the server saw the EOF, and logged no idle drop",
          log.exact_since(m2, "SERVER: EOF") == 1
          and idle_count(log.since(m2), "pwuser", IDLE_ANY) == 0)


# THE STREAM MUST OUTLAST THE HOST'S BUFFERS (pause-mid-rekey). The fill is
# the stream stopping because QEMU's host socket and the peer's are full; a
# stream the host can swallow whole just ends, nothing piles up behind the
# flood, and no pause comes. A 4 MiB stream was once not enough: 1 run in 15
# had all of it absorbed (64 sends, 4,231,364 bytes) and the peer timed out
# waiting for a pause that could not come.
#
# THE PEER'S RECEIVE BUFFER IS NOT PINNED. It was (--rcvbuf 256 KB, to bound
# what the host absorbs), and on Linux 7.0 the pin wedged the peer for
# good. A pinned buffer cannot grow when what it holds overshoots it
# (tcp_clamp_window() skips a SOCK_RCVBUF_LOCK socket), so the kernel
# RETRACTS the window it advertised; QEMU's host socket still has stream data
# inside the old window, and 7.0's tcp_sequence() drops whole every
# segment that ends past the CURRENT window -- pure ACKs included -- while the
# receive queue is non-empty. So nothing the peer sends is ACKed any more: it
# retransmits one segment with its RTO doubling (cwnd 1; 6.7, 13, 27 s),
# everything after it queues, and the guest hears nothing until the server's
# idle rule, correctly, drops the silent peer -- no pause line at all. Linux
# 7.1 fixes it (0e24d17bd966, "tcp: implement RFC 7323 window retraction
# receiver requirements"), with no stable tag; 6.12 checks only a segment's
# START. Measured on Ubuntu 26.04's 7.0 with 6 parallel aa64 runs and
# stress-ng on every CPU: 14 of 54 runs wedged (a pcap: slirp delivered
# nothing past the stuck segment; bpftrace on skb:kfree_skb:
# TCP_INVALID_END_SEQUENCE at the peer, TCP_OLD_DATA at QEMU, one
# connection), while paused-half-close's unpinned dead reader -- the same
# choreography, chatter included -- passed 177 of 177, its fill stopping at
# 2,886,824 bytes (aa64) or 4,395,808 (x64) every time: an unpinned buffer
# grows instead of retracting. The pin never made the scenario hostile;
# sshd's queue reaches TXQ_HIGH either way.
#
# So the stream is a fixed MR_STREAM, about twice the most an unpinned host
# was ever seen to absorb, and the PRECONDITION that the fill stopped short of
# it says so by name if a host ever absorbs more. Not STREAM_BYTES' 16 MiB:
# the peer reads the whole stream back through pure-Python decryption in 4 KB
# packets, ~2 s a MiB.
MR_STREAM = 8388608
MR_OPENS = 2000
# The input pause's bound on an idle box, on the server's clock; it scales
# with the measured host contention.
MR_PAUSE_MS = 5000


def _pause_mid_rekey(srv: SelftestServer) -> None:
    """Server E (alive 2:10, the default rekey limit). The input pause with
    a key exchange's message waiting behind it: pause_peer's dead reader, but
    with a flood sized to pause the server ONCE and a rekey KEXINIT of the
    peer's queued right behind the flood's last open, so it is necessarily
    still unparsed in the server's input when the pause engages. The peer
    then reads again: the server drains, resumes, parses what was left of the
    flood and then the KEXINIT, and the exchange runs to completion; the
    stream, held while it runs, then finishes and the session closes.

    WHY THE PEER STARTS IT. A SERVER-started exchange cannot be open across
    an input pause: from its KEXINIT to its NEWKEYS every reply the flood
    draws is HELD (rekey: send_packet -> held_push), not queued, so the
    transmit queue stops growing and never reaches TXQ_HIGH -- the 128 KB
    held cap ends the connection first. And the pause check comes before the
    trigger on every packet. So the input pause can only find the PEER's kex
    message waiting, which is the case P4d's review asked for. A small server
    rekeylimit would in any case end the fill: the server's KEXINIT,
    unanswered by a peer that has stopped reading, holds the stream.

    ONE PAUSE, BY ARITHMETIC. An OPEN_FAILURE is 44 bytes sealed (17-byte
    payload). With maxpkt 4096 the fill leaves the queue between TXQ_LOW and
    TXQ_LOW + one 4 KB packet (rule 7), so MR_OPENS x 44 = 88,000 bytes of
    replies always cross TXQ_HIGH (needs > 64 KB), and what is left of the
    flood after the pause -- at most 88,000 - (128 - 68.2) KB, about 26.8 KB
    -- cannot cross it again on top of a refilled 68.2 KB. At maxpkt 32768 no
    flood size does both, which is why this open differs.

    WHY SERVER E. This scenario grades a pause during a rekey, not
    client-alive, so it runs where client-alive cannot end it first: E's drop
    bound is (10 + 1) x (2 + 1) = 33 s. On C's 9 s, a peer starved of CPU
    while it decrypts the stream back in pure Python went 7.2 s without
    answering a probe and was dropped -- a correct drop, and C's own
    scenario, paused-half-close, is the one that grades it.

    THE MARGIN. Paused, the server hears nothing. The pause lasts as long as
    the host takes to see the pause line and the peer to start reading. It is
    graded on the SERVER's clock -- its own monotonic measure, the DEBUG
    `tx: input was paused for N ms` line it logs as the pause ends -- at 5
    s, the bound it had on C (4 s inside C's 9 s); E's longer bound is not
    spent on it. A host-side reading (the flood let go to
    the resume line seen) also counts the host's polls and the peer's start,
    and measured 5.2 s at host load ~15 while the server's own pause was
    4.3 s. The host reading is still reported. And no idle line at all.
    Never the pause and resume lines' STAMPS: their seconds are the RTC's
    and their fractions a monotonic counter's, so a sub-second span can read
    backwards -- on Ubuntu 26.04 a sub-second pause read as 86,399,704 ms (a
    day less 296 ms; axltest.ssh_idle.server_secs).

    THE BOUND SCALES WITH MEASURED LOAD (Mike, 2026-11-07): 5000 ms on an
    idle box -- a regression there still fails at 5 s -- widened by the
    host's contention factor over the scenario (mean runnable / CPUs, floor
    1, cap 3x; axltest.load_witness). Unmeasured is 1.00: no widening. The
    pause ends only once the host-side peer has decrypted the piled-up stream
    back in pure Python, so its length is partly the peer's CPU.

    A MISS UNDER STARVATION IS UNJUDGED. The load factor is a mean, and a
    mean does not see one process kept off a CPU: on Ubuntu 26.04 with six
    parallel aa64 runs and stress-ng on every CPU the factor read 1.22-1.29
    while pauses ran 8.5-10.1 s. So the run delays of QEMU's threads and the
    peer's are read as the flood is let go and as the resume is seen, and a
    pause over its bound while either waited over STARVE_MAX_MS for a CPU is
    UNJUDGED, as scripts/qloop-verdict.sh judges a timing bound -- never a
    pass, and never a FAIL made only of load. A pause that never ended is
    not a timing miss and stays FAIL.

    THE TRANSCRIPT HAS TWO LEGITIMATE ORDERS. The KEXINIT action seals its
    packet and queues it behind the flood if the flood's writer thread is
    still running (ssh-peer.py Conn.send, from_read), printing `sent 20`
    before the writer's `wrote` line; if the writer has already finished it
    joins the writer first, which prints `wrote`, then writes and prints
    `sent 20`. Either way the KEXINIT is on the wire right behind the last
    open, which is what the server-side checks grade. Both orders are pinned
    whole."""
    check, log = srv.check, srv.guest_log()
    stream = MR_STREAM
    with HostLoadSampler(interval=0.25) as load:
        pp = pause_peer(srv, srv.fwd[PORT_E], "midrekey",
                        open_body=chan_open(0, window=4294967295, maxpkt=4096), stream=stream,
                        flood=f"flood:{MR_OPENS}:90:{nosuch()},kexinit",
                        tail=f"rekey,expect:99,expectsum:{stream}:{MR_OPENS}:92,expect:98,"
                             f"expect:96,expect:97,send:97:{RCPT}")
        try:
            resumed = log.wait_since(pp.mark, 1, 30, RESUME_RE)
            t_res = time.monotonic()
            res_delays = run_delays(srv, pp.proc.pid)
            rc = pp.wait()
            t_done = time.monotonic()
        finally:
            pp.end()
        srv.settle(pp.mark, 1, "pause-mid-rekey")
        since = log.since(pp.mark)
        at_pause, at_resume = line_of(since, PAUSE_RE), line_of(since, RESUME_RE)
        at_kex, at_done = line_of(since, STARTED_PEER_RE), line_of(since, DONE_RE)
        figs = " ".join(m.group(1) for ln in since if (m := re.search(
            r"(?:pausing input, |resuming input, peak )([0-9]+)", ln)))
        ms = pause_ms(since)
    measured = load.factor()
    factor = measured if measured is not None else 1.0
    bound = int(MR_PAUSE_MS * factor)
    text = read(srv.tmp / "ssh-midrekey.log")
    print(f"  pause-mid-rekey: stream stopped leaving after {pp.fill_secs}s (sends bytes: "
          f"{pp.fill[0]} {pp.fill[1]}); queue at pause / peak: {figs}; lines pause {at_pause} "
          f"resume {at_resume} kex {at_kex} done {at_done}; paused {ms} ms (server clock); host: "
          f"flood let go to resume seen {secs(pp.t_flood, t_res)}s, pause seen to resume seen "
          f"{secs(pp.t_pause, t_res)}s, to peer done {secs(pp.t_pause, t_done)}s; "
          f"{answered(text)} keepalive(s) answered")
    k = next((int(mm.group(1)) for ln in text.split("\n")
              if (mm := re.fullmatch(r"peer: chattered ([0-9]+)", ln))), 0)
    check("pause-mid-rekey GUARD (the proof is the one pause below): the stream stopped leaving "
          "-- host buffers full", pp.filled)
    check(f"pause-mid-rekey PRECONDITION: the fill stopped short of the stream's end "
          f"({pp.fill[1]} bytes sent of {stream}; a host that absorbs it all needs a longer "
          f"MR_STREAM)", pp.fill[1] < stream)
    check("pause-mid-rekey: exactly one input pause, then one resume",
          pp.paused and log.match_since(pp.mark, PAUSE_RE) == 1
          and log.match_since(pp.mark, RESUME_RE) == 1 and at_pause is not None
          and at_resume is not None and at_resume > at_pause)
    check(f"pause-mid-rekey: the peer's KEXINIT waited out the pause -- parsed only after the "
          f"resume (lines {at_resume} < {at_kex})",
          at_kex is not None and at_kex > (at_resume or 0)
          and log.match_since(pp.mark, STARTED_PEER_RE) == 1
          and log.match_since(pp.mark, OURS_RE) == 0)
    check("pause-mid-rekey: the exchange completed (rekey: complete, once, after it began)",
          at_done is not None and at_done > (at_kex or 0)
          and log.match_since(pp.mark, DONE_RE) == 1)
    sha = hashlib.sha256(stream_pattern(stream)).hexdigest()
    wrote = f"peer: wrote {MR_OPENS} x 90"
    orders = [("peer: sent 20", wrote), (wrote, "peer: sent 20")]
    got = norm(text)
    ok = any(got == ["peer: authenticated", "peer: sent 90", got91(text), "peer: sent 98",
                     f"peer: chattered {k}",
                     f"peer: writing {MR_OPENS} x 90 seqs={4 + k}..{4 + k + MR_OPENS - 1}",
                     a, b, "peer: rekeyed, started by us", "peer: got 99",
                     f"peer: sum out={stream} err=0 sha256={sha}", f"peer: got {MR_OPENS} x 92",
                     "peer: got 98 name=exit-status want=0 rest=00000000", "peer: got 96",
                     "peer: got 97", "peer: sent 97"] for a, b in orders)
    check(f"pause-mid-rekey: the peer flooded, rekeyed, then read all {stream} bytes byte-exact "
          f"and every reply, and closed (rc 0)", rc == 0 and ok, f"rc {rc}")
    check(f"pause-mid-rekey: the stream ran to its end (SERVER: STREAM-DONE {stream})",
          log.exact_since(pp.mark, f"SERVER: STREAM-DONE {stream}") == 1)
    check("pause-mid-rekey: no idle drop line, no disconnect: line",
          idle_count(since, "pwuser", IDLE_ANY) == 0 and log.match_since(pp.mark, DISC_RE) == 0)
    qwait = window_max_ms(pp.delays[0], res_delays[0]) if resumed else None
    pwait = window_max_ms(pp.delays[1], res_delays[1]) if resumed else None
    waits = (f"the most one thread waited for a CPU, flood let go to resume seen: QEMU "
             f"{'unmeasured' if qwait is None else f'{qwait} ms'}, peer "
             f"{'unmeasured' if pwait is None else f'{pwait} ms'}")
    # The bound is a timing bound: missed while QEMU or the peer waited over
    # STARVE_MAX_MS for a CPU, it is UNJUDGED (the qloop rule), never FAIL. A
    # pause that never ended (ms None) is not timing and stays FAIL.
    starve = (f"a wait over the {STARVE_MAX_MS} ms limit -- load, not a verdict"
              if ms is not None and any(w is not None and w > STARVE_MAX_MS
                                        for w in (qwait, pwait)) else "")
    check.judge(starve, f"pause-mid-rekey: paused at most {MR_PAUSE_MS} ms x host load "
                f"{factor:.2f} = {bound} ms on the server's clock "
                f"({ms if ms is not None else 'none'}); {waits}",
                resumed and ms is not None and ms <= bound)


SCENARIOS: dict[str, Callable[[SelftestServer], None]] = {
    "paused-half-close": _paused_half_close,
    "paused-half-close-control": _paused_half_close_control,
    "keepalive-held-in-rekey": _keepalive_held_in_rekey,
    "channel-churn-unused": _channel_churn_unused,
    "pause-mid-rekey": _pause_mid_rekey}
assert set(SCENARIOS) == set(BUDGETS), "every scenario needs its body"
