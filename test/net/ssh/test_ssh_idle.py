"""AxlSsh's idle rules against a real ssh(1) and ssh-peer.py: sshd's
UnusedConnectionTimeout and ClientAliveInterval / ClientAliveCountMax
(axl_ssh_server_set_unused_timeout and axl_ssh_server_set_client_alive,
include/axl/axl-ssh-server.h; spec docs/superpowers/specs/2026-08-21-axl-ssh-
design.md section 12a.5). The hostile byte-level peers are
test-ssh-idle-hostile-*-qemu.sh's.

THREE PARTS, ONE BOOT EACH (a boot is what the pool parallelises; this was
one boot of all twelve scenarios in ~113 s):
  unused  answers-are-not-unimplemented unused-ssh-N unused-larval
          unused-with-session unused-after-close disconnect-control
  alive   alive-ssh-answers alive-ssh-bulk-quiet-client
  probe   hook-gated-not-dropped peer-silent-channel-probe
          chatty-peer-not-probed peer-silent-dropped disconnect-control
A part's scenarios follow SCENARIOS' order (asserted at import): the
INFO-line pins below depend on which scenario runs first on each server in a
boot. disconnect-control -- the proof that the `disconnect:` DEBUG line is
visible at this log level -- ends every part that has a "no disconnect:
line" check, so each such absence has its control in the same boot; it is
the one scenario in more than one part.

ONE BOOT, TWO SERVERS. Each scenario's settings leave ONE mechanism that can
end it; a peer that answers keepalives (ssh(1), and ssh-peer.py by default)
is immune to client-alive, so those may share an alive-on server.

  server  port     settings                  scenarios
  A       2222     unused=3 alive=2:2,       answers-are-not-unimplemented
                   channels=1                unused-ssh-N unused-larval
                                             unused-with-session
                                             unused-after-close
                                             alive-ssh-answers
                                             alive-ssh-bulk-quiet-client
                                             hook-gated-not-dropped
                                             peer-silent-channel-probe
  B       2223     unused2=0 alive2=2:2,     chatty-peer-not-probed
                   no channels               peer-silent-dropped
                                             disconnect-control

Both servers' reaper tick is 1000 ms (axl_ssh_reap_tick_ms: half of the 2 s
alive interval). THE DROP BOUND for alive=2:2 is (2 + 1) x (2 + 1) = 9 s
after the peer was last heard; the unused drop lands between 3 s and 3 s +
one tick after the last channel in use was freed, or after login.

EVERY DROP TIMING IS READ OFF THE SERVER'S OWN CLOCK (axltest.ssh_idle says
why). The host's does not keep pace with the guest's under load (measured
slow on x64), and the guest CONSOLE's timestamps are an RTC second with a
fraction from an unrelated counter: measured, they put drops 2.3 s after a
3 s timeout's start. The few host-clock waits left are loose sanity limits
(a peer or ssh that must END, within 20 s), never a rule's bound. Each UPPER
bound allows 1 s past the rule for a tick the loop dispatches late
(measured: a busy loop after fifteen holders' teardown); none allows
anything BELOW the rule.

no-disconnect-on-drop is not a scenario of its own: every scenario that
drops asserts the guest wrote no `disconnect:` DEBUG line from its mark on,
and disconnect-control proves that line is visible at this log level (a
KEXINIT before authentication, which disconnect() ends).

The idle audit lines are rate-limited to one INFO line per KIND per minute
per SERVER, the rest at DEBUG. The order makes unused-ssh-N server A's first
unused line, peer-silent-channel-probe A's first unresponsive line and
peer-silent-dropped B's -- in their parts' boots as in the one boot this
was: those three pin the whole INFO line; every other count reads either
level.

sshloglevel=debug (the whole boot): the probe lines and `disconnect:` are
DEBUG, and at the default level a DEBUG line is ABSENT, not demoted.

Every ssh(1) string pinned below was MEASURED from a real OpenSSH 9.9p1
-vvv transcript; each carries its source in a comment.

Ported from test-ssh-idle-unused-qemu.sh, test-ssh-idle-alive-qemu.sh,
test-ssh-idle-probe-qemu.sh and lib/ssh-idle-cases.sh.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from axltest import Guest
from axltest.ssh_idle import (DBG, DISC_RE, INACTIVE, PROBE_CHAN_RE, PROBE_GLOB_RE, RESTART_RE,
                              SILENT, SILENT_FOR, UNUSED_FOR, SlotHolders, above_within,
                              accepted_port, drop_ms, idle_count, info_line_count, peer_ts,
                              ts_gap, within)
from axltest.ssh_rekey import stream_pattern
from axltest.ssh_selftest import SelftestServer, chan_open, exec_req, transcript_is

# Every scenario but the peer ones is a real ssh(1) session: without it there
# is nothing to run (the bash exited 77, a SKIP, the same way).
pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.builds("ssh-server-selftest", "tools"),
              pytest.mark.needs("ssh")]

# Seconds each scenario may take, summed into its part's deadline: the
# CEILING the boot ends at only when the host's finish signal never comes, so
# a passing run does not pay it. Measured 2026-10-09 (aa64 TCG / x64, at host
# load 1-3 and 13-15): answers 0-1, unused-ssh-N 6-10, larval 3-4,
# with-session 6 (a 6 s hold then; 9 s now), after-close 5, alive 20 (20 s
# quiet then; until ssh(1) has logged 5 keepalives now, 10-15 s), bulk 40 MiB
# 8-10 s at low load and 27 s on aa64 at load 14, gated 14, silent-channel
# 7-9, chatty 6, silent 7-9, control 0. Each budget is about the slowest run
# seen; bulk's is under its one 27 s outlier, which its part's margins cover
# -- one overrun borrows from the rest of its part, and only each part's sum
# has to hold. The order is the one boot's (module docstring).
BUDGETS = {"answers-are-not-unimplemented": 2, "unused-ssh-N": 10, "unused-larval": 5,
           "unused-with-session": 11, "unused-after-close": 7, "alive-ssh-answers": 28,
           "alive-ssh-bulk-quiet-client": 22, "hook-gated-not-dropped": 15,
           "peer-silent-channel-probe": 9, "chatty-peer-not-probed": 7,
           "peer-silent-dropped": 8, "disconnect-control": 1}
PARTS = {"unused": ("answers-are-not-unimplemented", "unused-ssh-N", "unused-larval",
                    "unused-with-session", "unused-after-close", "disconnect-control"),
         "alive": ("alive-ssh-answers", "alive-ssh-bulk-quiet-client"),
         "probe": ("hook-gated-not-dropped", "peer-silent-channel-probe",
                   "chatty-peer-not-probed", "peer-silent-dropped", "disconnect-control")}


def _in_order(part: tuple[str, ...]) -> bool:
    order = list(BUDGETS)
    at = [order.index(s) if s in order else -1 for s in part]
    return -1 not in at and at == sorted(set(at))


# Every scenario runs, and each part in the one boot's order: a name dropped
# from a part would otherwise never run and nothing would say so, and the
# INFO-line pins hold only in that order.
assert {s for part in PARTS.values() for s in part} == set(BUDGETS), "PARTS must cover BUDGETS"
assert all(_in_order(p) for p in PARTS.values()), "each part must follow BUDGETS' order"

GRACE_SEC = 60
PORT_B = 2223
EXTRA_ARGS = (f"{PORT_B} {GRACE_SEC} channels=1 sshloglevel=debug unused=3 alive=2:2 unused2=0 "
              f"alive2=2:2")
# 40 MiB: about 10 s on aa64 (4 MB/s measured), the brief's floor.
BULK_BYTES = 41943040
# ssh(1)'s line for each probe, MEASURED (OpenSSH 9.9p1 -vvv, clientloop.c
# client_input_channel_req's debug()).
KA_CLIENT_RE = re.compile(r"debug1: client_input_channel_req: channel 0 rtype "
                          r"keepalive@openssh\.com reply 1")
# MEASURED (OpenSSH 9.9p1, its stderr when the reset arrives; printed by
# clientloop.c:805's quit_message): this exact line, and rc 255.
CLOSED_LINE = "Connection to 127.0.0.1 closed by remote host."


def read(path: Path) -> str:
    return path.read_text(errors="replace").replace("\r", "") if path.is_file() else ""


def lines_of(path: Path, line: str) -> int:
    """How many lines of host file @path are exactly @line."""
    return read(path).split("\n").count(line)


def last_line(path: Path) -> str:
    lines = read(path).rstrip("\n").split("\n")
    return lines[-1]


@pytest.mark.guest("standard")
@pytest.mark.parametrize("part", [pytest.param("unused", marks=pytest.mark.est(69)),
                                  pytest.param("alive", marks=pytest.mark.est(70)),
                                  pytest.param("probe", marks=pytest.mark.est(80))])
def test_the_server_applies_its_idle_rules(part: str, guest: Guest, axl_build: Path,
                                           tmp_path: Path) -> None:
    scenarios = PARTS[part]
    with SelftestServer(guest, axl_build, tmp_path, grace=GRACE_SEC, extra_args=EXTRA_ARGS,
                        forwards=(PORT_B,),
                        budgets={s: BUDGETS[s] for s in scenarios}) as srv:
        srv.boot()
        for s in scenarios:
            t0 = time.monotonic()
            SCENARIOS[s](srv)
            # What the budgets were sized from: shown with -s, or on a failure.
            print(f"  {s} took {time.monotonic() - t0:.0f}s")
        srv.finish()


def _pw_login(srv: SelftestServer) -> list[str]:
    """ssh-peer.py login's arguments as pwuser, after the address."""
    return ["--user", "pwuser", "--password", srv.passwords["pwuser"]]


def _answers(srv: SelftestServer) -> None:
    """The four answers a keepalive (or any request) draws -- REQUEST_SUCCESS
    81, REQUEST_FAILURE 82, CHANNEL_SUCCESS 99, CHANNEL_FAILURE 100 -- are
    accepted silently after authentication, as sshd's dispatch sends them to
    server_input_keep_alive (serverloop.c:380-390). The next message the peer
    reads is the REQUEST_FAILURE for its own global request; an UNIMPLEMENTED
    for any of the four would arrive first and print `peer: unexpected 3`.
    The peer closes right after, inside the 3 s unused timeout."""
    m = srv.guest_log().mark()
    rc, _ = peer_ts(srv, "answers", "login", *_pw_login(srv), "--script",
                    "send:82,send:81,send:100:00000000,send:99:00000000,global:x@y:1,expect:82")
    srv.check("answers-are-not-unimplemented: 81/82/99/100 draw nothing; the next message is "
              "the global's REQUEST_FAILURE",
              rc is not None and transcript_is(rc, 0, read(srv.tmp / "ssh-answers.log"),
                                               ["peer: authenticated", "peer: sent 82 seq=2",
                                                "peer: sent 81 seq=3", "peer: sent 100 seq=4",
                                                "peer: sent 99 seq=5", "peer: sent 80 seq=6",
                                                "peer: got 82"]), f"rc {rc}")
    srv.settle(m, 1, "answers-are-not-unimplemented")


def _unused_ssh_n(srv: SelftestServer) -> None:
    """`ssh -N` opens no channel, so after 3 s (+ one 1 s tick) it is ended.
    The server's 16 slots are filled first -- 15 holders, each a real ssh(1)
    with a STARTED session (`hold`), so neither the unused timeout nor
    client-alive (ssh(1) answers) can end them, and an authenticated
    connection is never evicted -- so a 17th arrival is refused while `ssh
    -N` is in, and the follow-up `ssh host true` can succeed only if the drop
    freed its slot."""
    check, log = srv.check, srv.guest_log()
    m = log.mark()
    with SlotHolders(srv) as holders:
        holders.fill(15, r".*SERVER: CHANNEL-OPEN .*", "ssh-holder", *srv.pk_opts(),
                     "root@127.0.0.1", "hold 60000")
        time.sleep(1)
        un_open = log.match_since(m, r".*SERVER: CHANNEL-OPEN .*")
        m2 = log.mark()
        t0 = time.monotonic()
        err = srv.tmp / "unusedN.err"
        srv.dump(srv.tmp / "ssh-unusedN.log")
        srv.dump(err)
        with err.open("wb") as e:
            ssh_n = subprocess.Popen(["ssh", "-vvv", "-N", "-E", str(srv.tmp / "ssh-unusedN.log"),
                                      *srv.pk_opts(), "root@127.0.0.1"],
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=e)
        try:
            # The 17th, while ssh -N is still in: refused before
            # identification.
            log.wait_since(m2, 1, 20, r".*Accepted publickey for root from .*")
            full_rc, full = srv.peer("kexwait", "--hold", "1", name="full", timeout=20)
            try:
                un_rc: int | None = ssh_n.wait(max(30 - (time.monotonic() - t0), 0))
            except subprocess.TimeoutExpired:
                un_rc = None
                check("unused-ssh-N: ssh -N ended within 30 s", False)
        finally:
            if ssh_n.poll() is None:
                ssh_n.kill()
                ssh_n.wait()
        un_dt = round(time.monotonic() - t0, 1)
        since = log.since(m2)
        un_port = accepted_port(since, "publickey", "root")
        err_lines = read(err).split("\n")
        un_close = err_lines[0] if err_lines else ""
        print(f"  unused-ssh-N: ssh -N rc {un_rc} after {un_dt}s; port {un_port}; dropped "
              f"after {drop_ms(since, UNUSED_FOR)} ms with no channel (server clock)")
        check(f"unused-ssh-N PRECONDITION: 15 holders each started a session ({un_open})",
              un_open == 15)
        check("unused-ssh-N PRECONDITION: the server was full -- a 17th arrival was refused "
              "(peer: refused, rc 5)", transcript_is(full_rc, 5, full, ["peer: refused"]),
              f"rc {full_rc}")
        check(f"unused-ssh-N: the inactive line at INFO, exactly once, for ssh -N's own port "
              f"({un_port})", info_line_count(since, INACTIVE, "root", un_port) == 1)
        un_ms = drop_ms(since, UNUSED_FOR)
        check(f"unused-ssh-N: dropped more than 3000 ms after login, within a tick (server "
              f"clock, {un_ms})", above_within(un_ms, 3000, 5000))
        check(f"unused-ssh-N: sanity -- ssh -N ended within 20 s on the host ({un_dt}s)",
              within(un_dt, 0, 20))
        check(f"unused-ssh-N: ssh -N exits 255 with '{CLOSED_LINE}' ({un_rc})",
              un_rc == 255 and un_close == CLOSED_LINE, f"close line: {un_close or '<none>'}")
        check("unused-ssh-N: no disconnect: line around the drop (abortive, as sshd's "
              "cleanup_exit)", log.match_since(m2, DISC_RE) == 0)
        check("unused-ssh-N: the follow-up ssh host true got the freed slot",
              srv.good_login("unused-followup"))
    srv.settle(m, 17, "unused-ssh-N")


def _unused_larval(srv: SelftestServer) -> None:
    """A session opened and never started (no shell, no exec) is NOT in use
    -- sshd's channel_still_open skips a LARVAL channel -- so it is ended by
    the unused timeout exactly as a connection with no channel is. The peer
    answers keepalives (the larval channel is the probe target, so they come
    as CHANNEL_REQUESTs), which leaves the unused timeout the one
    mechanism."""
    check, log = srv.check, srv.guest_log()
    m = log.mark()
    rc, _ = peer_ts(srv, "larval", "login", *_pw_login(srv), "--script",
                    f"send:90:{chan_open(0)},expect:91,idle:12")
    since = log.since(m)
    lv_ms = drop_ms(since, UNUSED_FOR)
    print(f"  unused-larval: dropped after {lv_ms} ms with no channel in use (server clock)")
    check("unused-larval: the peer was ended (rc 4) holding a larval channel",
          rc == 4 and lines_of(srv.tmp / "ssh-larval.log", "peer: closed") == 1, f"rc {rc}")
    check(f"unused-larval: more than 3000 ms after login, within a tick (server clock, {lv_ms})",
          above_within(lv_ms, 3000, 5000))
    check("unused-larval: the guest logged one inactive line for pwuser",
          idle_count(since, "pwuser", INACTIVE) == 1)
    check("unused-larval: and no unresponsive line", idle_count(since, "pwuser", SILENT) == 0)
    check("unused-larval: no disconnect: line", log.match_since(m, DISC_RE) == 0)
    srv.settle(m, 1, "unused-larval")


def _unused_with_session(srv: SelftestServer) -> None:
    """A started session holds the connection past the unused timeout: `hold
    9000` runs three times the 3 s timeout on a LOOP timer, and the reaper's
    own probe lines during it (ssh(1) is silent and answers) prove the
    reaper ticked while it ran -- the test cannot pass by the reaper being
    starved. A probe goes out at most interval + tick = 3 s after the last
    bytes heard (the exec), so two come by 6 s of the 9 s hold: a 3 s
    margin."""
    check, log = srv.check, srv.guest_log()
    m = log.mark()
    ws_rc = srv.session("withsess", "root", cmd="hold 9000", timeout=40)
    ws_probes = log.match_since(m, PROBE_CHAN_RE)
    print(f"  unused-with-session: rc {ws_rc}, {ws_probes} probe(s) during the hold")
    check(f"unused-with-session: ssh host 'hold 9000' exits 0 ({ws_rc})", ws_rc == 0)
    check(f"unused-with-session: the reaper ticked during it (>= 2 channel probes, {ws_probes})",
          ws_probes >= 2)
    check("unused-with-session: no idle drop line",
          idle_count(log.since(m), "root", f"({INACTIVE}|{SILENT})") == 0)
    srv.settle(m, 1, "unused-with-session")


def _unused_after_close(srv: SelftestServer) -> None:
    """The unused clock runs from the moment the LAST channel in use is
    freed, not from the reaper's previous tick (sshd's loop refreshes the
    expiry on the pass the CLOSE wakes, serverloop.c:246-247). The peer first
    opens a session and closes it UNSTARTED (a larval slot freed: nothing
    restarts), then starts a second, closes it itself, and stays.

    A drop TIME cannot detect the restart: run from the previous tick
    instead, the expiry is that tick + 3 s, itself a tick boundary, so the
    drop moves only when the later tick reads the clock a millisecond late
    (measured: a sabotage removing the call passed at 3.479 s). So the
    server says what the restart set, from the same clock reading, at DEBUG
    (`idle: last channel freed; unused clock restarts, N ms`): exactly one
    such line, N exactly 3000 -- a missing call prints another N, a missing
    branch none, and a restart on ANY slot free a second line for the larval
    one. The drop's own server-clock line stays beside it as the guarantee:
    more than 3000 ms after the restart, never sooner."""
    check, log = srv.check, srv.guest_log()
    m = log.mark()
    co = chan_open(0)
    rc, _ = peer_ts(srv, "afterclose", "login", *_pw_login(srv), "--script",
                    f"send:90:{co},expect:91,send:97:@00000000,expect:97,send:90:{co},expect:91,"
                    f"send:98:{exec_req('hold 20000')},expect:99,expect:93,hold:1,"
                    f"send:97:@00000000,idle:8")
    ac_ms = drop_ms(log.since(m), UNUSED_FOR)
    closed = log.match_since(m, DBG + r"chan [0-9]+: closed")
    print(f"  unused-after-close: restart lines: {log.match_since(m, RESTART_RE)}; dropped after "
          f"{ac_ms} ms with no channel in use (server clock)")
    check("unused-after-close: the peer closed a larval and then a started session, and was "
          "ended (rc 4)", rc == 4 and last_line(srv.tmp / "ssh-afterclose.log") == "peer: closed"
          and closed == 2, f"rc {rc}, {closed} chan closed line(s)")
    check("unused-after-close: one restart line, for the started session only",
          log.match_since(m, RESTART_RE) == 1, f"{log.match_since(m, RESTART_RE)} restart lines")
    check("unused-after-close: ...and it set exactly the unused period, 3000 ms",
          log.match_since(m, DBG + r"idle: last channel freed; unused clock restarts, 3000 ms")
          == 1)
    check(f"unused-after-close: dropped more than 3000 ms after the restart, never sooner "
          f"(server clock, {ac_ms})", above_within(ac_ms, 3000, 5000))
    srv.settle(m, 1, "unused-after-close")


def _alive_ssh_answers(srv: SelftestServer) -> None:
    """A session the client never speaks in is NOT dropped, because ssh(1)
    answers every probe. `ssh -tt` into the line shell, stdin quiet until
    ssh(1) has logged its 5th keepalive request (at most 40 s of HOST time),
    then `exit 5`. A probe goes out at most every 3 s of guest time, so the
    5th comes by ~15 s. What discriminates is the COUNT: a server that did
    not take ssh's answers as hearing from it drops the connection at the
    third due tick, after only 2 probes, so 5 answered probes on a live
    session can only come from a server that counts answers. Waiting for
    those lines rather than sleeping a fixed 26 s changes when the session
    ends, not what it must show; the 40 s cap leaves the count check (and the
    exit status) to fail on a server that never probes or drops."""
    check, log = srv.check, srv.guest_log()
    m = log.mark()
    ka_log = srv.tmp / "ssh-alive.log"

    def kas() -> int:
        return sum(1 for ln in read(ka_log).split("\n") if KA_CLIENT_RE.fullmatch(ln))

    def feed(send: Callable[[bytes], None]) -> None:
        for _ in range(400):
            if kas() >= 5:
                break
            time.sleep(0.1)
        send(b"exit 5\r")
        time.sleep(2)
    aa_rc = srv.bounded("alive-ssh-answers", 60,
                        ["ssh", "-vvv", "-tt", "-E", str(ka_log), *srv.pk_opts(),
                         "root@127.0.0.1"], stdout=srv.tmp / "alive.out", feed=feed,
                        env={**os.environ, "TERM": "xterm"})
    srv.dump(ka_log)
    aa_ka = kas()
    print(f"  alive-ssh-answers: rc {aa_rc}, ssh logged {aa_ka} keepalive request(s)")
    check(f"alive-ssh-answers: ssh -tt exits with the shell's status, 5 ({aa_rc})", aa_rc == 5)
    check(f"alive-ssh-answers: ssh received >= 5 keepalive@openssh.com requests ({aa_ka})",
          aa_ka >= 5)
    check("alive-ssh-answers: the guest never logged the unresponsive line",
          idle_count(log.since(m), "root", SILENT) == 0)
    srv.settle(m, 1, "alive-ssh-answers")


def _alive_bulk(srv: SelftestServer) -> None:
    """Bulk output to a client that sends nothing of its own: the server
    probes whenever the interval has passed since the client was last heard
    (spec section 12a.7 deviation 9), ssh(1) answers, and the output is
    exact."""
    check, log = srv.check, srv.guest_log()
    m = log.mark()
    want = hashlib.sha256(stream_pattern(BULK_BYTES)).hexdigest()
    t0 = time.monotonic()
    bq_rc = srv.session("bulk", "root", cmd=f"stream {BULK_BYTES}", timeout=90)
    print(f"  alive-ssh-bulk-quiet-client: {BULK_BYTES} bytes in {time.monotonic() - t0:.0f}s, "
          f"rc {bq_rc}")
    out = srv.tmp / "bulk.out"
    got = hashlib.sha256(out.read_bytes()).hexdigest() if out.is_file() else ""
    # 40 MiB is no transcript: gone before a failure's dump could read it.
    out.unlink(missing_ok=True)
    check(f"alive-ssh-bulk-quiet-client: ssh host 'stream {BULK_BYTES}' exits 0 with the output "
          f"exact (SHA-256)", bq_rc == 0 and got == want, f"rc {bq_rc}, sha256 {got or '<none>'}")
    check("alive-ssh-bulk-quiet-client: no idle drop line",
          idle_count(log.since(m), "root", f"({INACTIVE}|{SILENT})") == 0)
    srv.settle(m, 1, "alive-ssh-bulk-quiet-client")


def _hook_gated(srv: SelftestServer) -> None:
    """A hook that runs the loop past the drop bound: the line shell's `pause
    12000` dispatches the loop from INSIDE the data hook for 12 s -- past the
    9 s drop bound -- while the peer's input waits behind the parse gate. The
    server must neither probe nor count meanwhile (the answers would sit
    unread because of OUR hook), so a live ssh(1) is not dropped."""
    check, log = srv.check, srv.guest_log()
    m = log.mark()

    def feed(send: Callable[[bytes], None]) -> None:
        time.sleep(1)
        send(b"pause 12000\r")
        time.sleep(13)
        send(b"exit 6\r")
        time.sleep(2)
    hg_rc = srv.session("gated", "root", "-tt", feed=feed, term="xterm", timeout=60)
    check(f"hook-gated-not-dropped: ssh -tt survived the 12 s hook and exits 6 ({hg_rc})",
          hg_rc == 6)
    check("hook-gated-not-dropped: no idle drop line",
          idle_count(log.since(m), "root", f"({INACTIVE}|{SILENT})") == 0)
    check("hook-gated-not-dropped: no PAUSE-FAIL (the hook really dispatched for 12 s)",
          sum("SERVER: PAUSE-FAIL" in ln for ln in log.since(m)) == 0)
    srv.settle(m, 1, "hook-gated-not-dropped")


def _silent_channel_probe(srv: SelftestServer) -> None:
    """A started session, and a peer that has stopped answering: the probes
    are CHANNEL_REQUESTs on that channel (sshd's channel_find_open), two go
    out, and the third due tick ends it (3 > 2), within the 9 s drop
    bound."""
    check, log = srv.check, srv.guest_log()
    m = log.mark()
    rc, stamped = peer_ts(srv, "silentchan", "login", *_pw_login(srv), "--keepalive", "ignore",
                          "--script", f"send:90:{chan_open(0)},expect:91,"
                          f"send:98:{exec_req('hold 30000')},expect:99,expect:93,idle:14")
    since = log.since(m)
    sc_port = accepted_port(since, "password", "pwuser")
    sc_ms = drop_ms(since, SILENT_FOR)
    sc_host = ts_gap(stamped, "peer: got 93 bytes=2097152", "peer: closed")
    tr = srv.tmp / "ssh-silentchan.log"
    print(f"  peer-silent-channel-probe: dropped after {sc_ms} ms of silence (server clock); "
          f"{sc_host}s (host); port {sc_port}")
    check("peer-silent-channel-probe: two channel probes ignored, then closed (rc 4)",
          rc == 4 and lines_of(tr, "peer: ignored keepalive 98") == 2
          and lines_of(tr, "peer: ignored keepalive 80") == 0
          and last_line(tr) == "peer: closed", f"rc {rc}")
    check("peer-silent-channel-probe: the guest sent them as channel requests (2), none global",
          log.match_since(m, PROBE_CHAN_RE) == 2 and log.match_since(m, PROBE_GLOB_RE) == 0)
    # The third due tick: no sooner than 3 x 2 s, no later than the bound.
    check(f"peer-silent-channel-probe: dropped within the 9 s bound, no sooner than the third "
          f"due tick (server clock, {sc_ms})", within(sc_ms, 6000, 10000))
    check(f"peer-silent-channel-probe: sanity -- the peer was closed within 20 s on the host "
          f"({sc_host})", within(sc_host, 0, 20))
    check(f"peer-silent-channel-probe: the unresponsive line at INFO, once, for the peer's port "
          f"({sc_port})", info_line_count(since, SILENT, "pwuser", sc_port) == 1)
    check("peer-silent-channel-probe: no disconnect: line", log.match_since(m, DISC_RE) == 0)
    # The drop frees the started session in teardown. That is not the last
    # channel in use being RELEASED -- nothing is left to time -- so no
    # restart line. The connection's PRINCIPAL-RELEASED follows every close
    # of the teardown, so the absence is checked after it.
    srv.settle(m, 1, "peer-silent-channel-probe")
    check("peer-silent-channel-probe: ...and restarted no unused clock freeing the session (no "
          "restart line)", log.match_since(m, RESTART_RE) == 0)


def _chatty_not_probed(srv: SelftestServer) -> None:
    """Server B (no unused timeout): a peer that sends an IGNORE every second
    is HEARD every second, so the 2 s probe never comes due -- any bytes
    restart the silence clock (serverloop.c:239-240). A server that restarted
    it only on a probe would send one every interval."""
    check, log = srv.check, srv.guest_log()
    m = log.mark()
    rc, _ = peer_ts(srv, "chatty", "login", *_pw_login(srv), "--script",
                    ",".join(["send:2:,hold:1"] * 6), port=srv.fwd[PORT_B])
    sent = sum(1 for ln in read(srv.tmp / "ssh-chatty.log").split("\n")
               if ln.startswith("peer: sent 2 seq="))
    check(f"chatty-peer-not-probed: the peer ran its 6 s of IGNOREs (rc 0, {sent} sent)",
          rc == 0 and sent == 6, f"rc {rc}")
    check("chatty-peer-not-probed: the guest sent it no probe",
          log.match_since(m, f"({PROBE_GLOB_RE}|{PROBE_CHAN_RE})") == 0)
    srv.settle(m, 1, "chatty-peer-not-probed")


def _silent_dropped(srv: SelftestServer) -> None:
    """Server B (no unused timeout): a peer logs in, opens nothing, and stops
    answering. The probes are GLOBAL_REQUESTs; exactly two are ignored, the
    third due tick drops it (sshd increments before it compares, 3 > 2)."""
    check, log = srv.check, srv.guest_log()
    m = log.mark()
    rc, stamped = peer_ts(srv, "silent", "login", *_pw_login(srv), "--keepalive", "ignore",
                          "--script", "idle:14", port=srv.fwd[PORT_B])
    since = log.since(m)
    sd_port = accepted_port(since, "password", "pwuser")
    sd_ms = drop_ms(since, SILENT_FOR)
    sd_host = ts_gap(stamped, "peer: authenticated", "peer: closed")
    print(f"  peer-silent-dropped: dropped after {sd_ms} ms of silence (server clock); "
          f"{sd_host}s (host); port {sd_port}")
    check("peer-silent-dropped: exactly two keepalives ignored, then closed (rc 4)",
          rc is not None and transcript_is(rc, 4, read(srv.tmp / "ssh-silent.log"),
                                           ["peer: authenticated", "peer: ignored keepalive 80",
                                            "peer: ignored keepalive 80", "peer: closed"]),
          f"rc {rc}")
    check(f"peer-silent-dropped: dropped within the 9 s bound, no sooner than the third due tick "
          f"(server clock, {sd_ms})", within(sd_ms, 6000, 10000))
    check(f"peer-silent-dropped: sanity -- the peer was closed within 20 s on the host "
          f"({sd_host})", within(sd_host, 0, 20))
    check("peer-silent-dropped: the guest sent them as global requests (2)",
          log.match_since(m, PROBE_GLOB_RE) == 2)
    check(f"peer-silent-dropped: the unresponsive line at INFO, once, for the peer's port "
          f"({sd_port})", info_line_count(since, SILENT, "pwuser", sd_port) == 1)
    check("peer-silent-dropped: no disconnect: line", log.match_since(m, DISC_RE) == 0)
    srv.settle(m, 1, "peer-silent-dropped")


def _disconnect_control(srv: SelftestServer) -> None:
    """The control for every "no disconnect: line" above: a KEXINIT before
    authentication is ended by disconnect(), whose DEBUG line must be visible
    at this log level -- otherwise those checks could not fail."""
    log = srv.guest_log()
    m = log.mark()
    dc_rc, _ = srv.peer("login", *_pw_login(srv), "--preauth", "send:20:00", name="dctl",
                        timeout=30, port=srv.fwd[PORT_B])
    log.wait_since(m, 1, 10, DISC_RE)
    srv.check(f"disconnect-control: the guest's disconnect: line is visible (CONTROL) (rc "
              f"{dc_rc})", dc_rc == 4 and log.match_since(
                  m, DBG + r"disconnect: key re-exchange before authentication") == 1)


SCENARIOS: dict[str, Callable[[SelftestServer], None]] = {
    "answers-are-not-unimplemented": _answers, "unused-ssh-N": _unused_ssh_n,
    "unused-larval": _unused_larval, "unused-with-session": _unused_with_session,
    "unused-after-close": _unused_after_close, "alive-ssh-answers": _alive_ssh_answers,
    "alive-ssh-bulk-quiet-client": _alive_bulk, "hook-gated-not-dropped": _hook_gated,
    "peer-silent-channel-probe": _silent_channel_probe,
    "chatty-peer-not-probed": _chatty_not_probed, "peer-silent-dropped": _silent_dropped,
    "disconnect-control": _disconnect_control}
assert set(SCENARIOS) == set(BUDGETS), "every scenario needs its body"
