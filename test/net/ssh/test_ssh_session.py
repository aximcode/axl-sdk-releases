"""AxlSsh session channels, driven by a real ssh(1): `ssh host cmd`,
`ssh -tt host`, stdin through `cat`, several sessions on one connection
through ControlMaster, and the ways a channel ends -- the client leaving, the
application closing it from inside its own hook, and the server being freed
from inside one.

The guest runs ssh-server-selftest.efi with `channels=1` (the fixture shell:
see that file's "THE FIXTURE SHELL") and `stale=1` (every close hook arms a
timer that writes to the closed handle 200 ms later). The teardown is
SelftestServer.finish(): the heartbeat, the finish timer, one principal
release per successful login, the heap-corruption verdict, the re-entry
tripwire and the leak verdict.

Scenarios, in run order on one boot (free-in-hook frees the server, so it
is LAST):
  accessors        the open hook's view of its channel, read back through
                   every accessor: user, peer, principal, user data
  stale            a write to a closed channel's handle from a timer is
                   AXL_NOT_FOUND, and the heap stays clean
  exec-echo        `ssh host 'echo hello'`, written INSIDE the exec hook
  exec-status      exit codes 1, 3 (with stderr) and 127
  exec-stdin       stdin through `cat`, EOF ends it
  interactive      `ssh -tt`: a pty, the line shell, `exit 3`
  quit             the application closes from INSIDE the data hook: the
                   close hook runs once, after it
  gate             the parse gate: input that arrives while a hook of its
                   connection dispatches the loop is held, not parsed under
                   that hook -- no hook nests in another of its channel, and
                   every line arrives once, in order
  backlog          300 KB of input while a hook runs the loop: the receive
                   is parked, not buffered toward the input-backlog limit
  forward          real `ssh -W` and `ssh -L`: a non-session open is refused
                   with UNKNOWN_CHANNEL_TYPE and the session lives
  open-shapes      an RFC-shaped x11 open is refused, the connection up; a
                   `session` open with trailing bytes ends it (sshd)
  close-oom        axl_ssh_channel_close whose CLOSE cannot be built: the
                   close hook follows the call, never runs inside it
  two-sessions     two connections at once, distinct handles
  controlmaster    ten sessions on one connection, the eleventh refused with
                   RESOURCE_SHORTAGE, the connection still up
  no-close-for-refused
                   an open the application refuses never gets a close hook
  kill-client      a master with two sessions killed: two close hooks, both
                   before the connection's release_principal
  free-in-hook     axl_ssh_server_free from inside the data hook: the close
                   hook runs after that hook returns, exactly once, and the
                   stale handle is refused

Every ssh(1) string pinned below was MEASURED from a real transcript
(OpenSSH 9.9p1), not assumed.

Ported from test-ssh-session-qemu.sh.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
import signal
import socket
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from axltest import Guest
from axltest.run import GuestError
from axltest.ssh import peer_tool
from axltest.ssh_selftest import HOST_AS_SEEN, GuestLog, SelftestServer, transcript_is

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.builds("ssh-server-selftest", "tools")]

# Seconds each scenario may take, summed into the fixture's deadline.
# Measured on the slower arch (aa64, TCG), plus the scenario's own fixed waits.
BUDGETS = {"accessors": 8, "stale": 6, "exec-echo": 5, "exec-status": 12, "exec-stdin": 5,
           "interactive": 6, "quit": 6, "gate": 12, "backlog": 16, "forward": 12,
           "open-shapes": 6, "close-oom": 6, "two-sessions": 10, "controlmaster": 24,
           "no-close-for-refused": 6, "kill-client": 12, "free-in-hook": 8}
GRACE_SEC = 60

CLOSE_RE = r"SERVER: CHANNEL-CLOSE ud=[0-9]+"
OPEN_RE = r"SERVER: CHANNEL-OPEN [0-9]+ .*"
STALE_RE = r"SERVER: STALE-WRITE [0-9]+ -?[0-9]+"
HELD_RE = re.compile(r"ssh:[a-z_]+:[0-9]+: chan: input held while a channel hook runs$")
UNKNOWN_TYPE = r"channel [0-9]+: open failed: unknown channel type: "
Send = Callable[[bytes], None]


def first_at(lines: list[str], regex: str) -> int:
    """The 1-based position in @lines of the first line @regex matches
    whole, 0 when none."""
    rx = re.compile(regex)
    return next((i for i, ln in enumerate(lines, 1) if rx.fullmatch(ln)), 0)


def last_at(lines: list[str], regex: str) -> int:
    """The 1-based position of the LAST whole match, 0 when none."""
    rx = re.compile(regex)
    return max((i for i, ln in enumerate(lines, 1) if rx.fullmatch(ln)), default=0)


def log_line(path: Path, regex: str) -> bool:
    """ssh(1)'s -E log holds a line @regex matches whole. Its logit lines end
    in CRLF (measured), so the CR is dropped first. An unreadable log is not
    a match."""
    try:
        text = path.read_text(errors="replace").replace("\r", "")
    except OSError:
        return False
    rx = re.compile(regex)
    return any(rx.fullmatch(ln) for ln in text.split("\n"))


def without(path: Path, chars: str) -> str:
    """@path's text with every one of @chars dropped (the bash `tr -d`); ""
    when it cannot be read."""
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return ""
    return text.translate({ord(c): None for c in chars})


def rc_of(rc: int | None) -> int:
    """An exit for a comparison: -1 for a run that outlived its limit (that
    miss is already recorded)."""
    return -1 if rc is None else rc


def read(path: Path) -> str:
    """@path's text, "" when it cannot be read."""
    return without(path, "")


def held_count(lines: list[str]) -> int:
    return sum(1 for ln in lines if HELD_RE.search(ln))


def open_handle(lines: list[str]) -> str:
    """The handle in the first CHANNEL-OPEN line, "" when none."""
    rx = re.compile(OPEN_RE)
    ln = next((ln for ln in lines if rx.fullmatch(ln)), "")
    f = ln.split()
    return f[2] if len(f) > 2 else ""


def free_port() -> int:
    """A host port nothing listens on now, for ssh -L's listener."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.mark.guest("standard")
@pytest.mark.est(60)
def test_session_channels_against_a_real_client(guest: Guest, axl_build: Path,
                                                tmp_path: Path) -> None:
    if shutil.which("ssh") is None:
        pytest.fail("needs ssh(1) on the host -- every scenario here is a real session",
                    pytrace=False)
    with SelftestServer(guest, axl_build, tmp_path, budgets=BUDGETS, grace=GRACE_SEC,
                        extra_args="channels=1 stale=1 sshloglevel=debug") as srv:
        srv.boot()
        check, log = srv.check, srv.guest_log()
        boot_mark = log.mark()
        t = tmp_path

        _accessors(srv, log, t)
        _stale(srv, log)
        _exec(srv, t)
        _interactive(srv, log, t)
        _gate(srv, log, t)
        _backlog(srv, log, t)
        _forward(srv, log, t)
        _open_shapes(srv)
        _close_oom(srv, log, t)
        _two_sessions(srv, log)
        _controlmaster(srv, log, t)
        _no_close_for_refused(srv, log, t)
        _kill_client(srv, log, t)
        _free_in_hook(srv, log, t)

        # No hook of any channel ran nested in another of the same channel's,
        # in the whole boot -- the close hook included.
        boot = log.since(boot_mark)
        check("every scenario: no channel hook nested inside another of its channel's",
              sum(1 for ln in boot if ln == "SERVER: HOOK-NESTED") == 0)
        # Every stale write of the boot -- stale=1 arms one per close while
        # the loop runs -- was refused; at least one (the stale scenario's
        # own), so "none was anything else" cannot pass on a log with none.
        st_rx = re.compile(STALE_RE)
        stale = [ln for ln in boot if st_rx.fullmatch(ln)]
        st_bad = [ln for ln in stale if not ln.endswith(" -5")]
        check(f"stale (whole boot): every stale write was AXL_NOT_FOUND "
              f"({len(stale)} writes, {len(st_bad)} otherwise)",
              len(stale) >= 1 and not st_bad)
        srv.finish()


def _accessors(srv: SelftestServer, log: GuestLog, t: Path) -> None:
    """FIRST, so its channel is the boot's first and its user data is ud=1. A
    PASSWORD login, so the principal is the one the fixture's password path
    adopts (principal=1), and the user is pwuser. The peer is the address the
    guest really sees (HOST_AS_SEEN); its port is the client's ephemeral one,
    so it is matched by shape. The handle is the image-wide counter's, so it
    too is matched by shape here and compared between channels in
    two-sessions."""
    check = srv.check
    m = log.mark()
    count = t / "acc.count"
    count.write_text("")
    rc = srv.bounded("ssh accessors", 60,
                     ["ssh", "-v", "-E", str(t / "ssh-accessors.log"), "-p", str(srv.port),
                      "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                      "-o", "ConnectTimeout=20", "-o", "PubkeyAuthentication=no",
                      "-o", "KbdInteractiveAuthentication=no",
                      "-o", "PreferredAuthentications=password", "pwuser@127.0.0.1", "true"],
                     stdout=t / "accessors.out", stderr=t / "accessors.err",
                     env=srv.askpass_env(srv.passwords["pwuser"], count))
    srv.dump(t / "ssh-accessors.log")
    log.wait_since(m, 1, 10, CLOSE_RE)
    check("accessors: ssh pwuser@host true exits 0 with no output",
          transcript_is(rc_of(rc), 0, read(t / "accessors.out"), []))
    peer = re.escape(HOST_AS_SEEN)
    check("accessors: the open line reads user, peer, principal and user data back exactly",
          log.match_since(m, rf"SERVER: CHANNEL-OPEN [0-9]+ pwuser peer={peer}:[0-9]+ "
                             r"principal=1 ud=1") == 1)
    check("accessors: the hook's principal argument equals the accessor's",
          log.exact_since(m, "SERVER: PRINCIPAL-MISMATCH") == 0)
    check("accessors: the close hook got the user data back (ud=1), once",
          log.exact_since(m, "SERVER: CHANNEL-CLOSE ud=1") == 1)
    check("accessors: inside the close hook the handle is already retired (NOT_FOUND)",
          log.exact_since(m, "SERVER: CLOSE-LOOKUP -5") == 1)


def _stale(srv: SelftestServer, log: GuestLog) -> None:
    """The realistic application mistake -- a handle kept past its channel's
    close, written to from the application's own timer. With an integer
    handle it is AXL_NOT_FOUND (-5) and touches nothing; the heap's verdict
    at teardown is the evidence that nothing was written through."""
    m = log.mark()
    rc = srv.session("stale", "root", cmd="true")
    h = open_handle(log.since(m))
    log.wait_since(m, 1, 10, f"SERVER: STALE-WRITE {re.escape(h) or 'x'} -?[0-9]+")
    srv.check("stale: ssh host true exits 0", rc == 0)
    srv.check(f"stale: a write to the closed handle {h or '?'} from a timer is AXL_NOT_FOUND",
              h != "" and log.exact_since(m, f"SERVER: STALE-WRITE {h} -5") == 1)


def _exec(srv: SelftestServer, t: Path) -> None:
    """exec-echo: the exec hook writes INSIDE itself, before its
    CHANNEL_SUCCESS is sealed. This checks the OUTPUT only: ssh(1) accepts
    exec data that arrives before the CHANNEL_SUCCESS, so it cannot see
    whether the reply left first -- the packet order is pinned by
    ssh-peer.py's transcripts in the channel-hostile suite (exit-order,
    open-hook). Then exec-status's exit codes, and exec-stdin: stdin reaches
    the data hook in order, EOF reaches the eof hook once, and the channel
    stays writable after it -- `cat` exits only at EOF."""
    check = srv.check
    rc = srv.session("exec-echo", "root", cmd="echo hello")
    check("exec-echo: stdout is exactly 'hello', rc 0",
          transcript_is(rc_of(rc), 0, read(t / "exec-echo.out"), ["hello"]))
    check("exec-echo: nothing on stderr", transcript_is(0, 0, read(t / "exec-echo.err"), []))

    rc = srv.session("exec-false", "root", cmd="false")
    check("exec-status: false exits 1, no output",
          transcript_is(rc_of(rc), 1, read(t / "exec-false.out"), []))
    rc = srv.session("exec-err", "root", cmd="err boom")
    check("exec-status: 'err boom' exits 3 with stdout empty",
          transcript_is(rc_of(rc), 3, read(t / "exec-err.out"), []))
    check("exec-status: ...and stderr exactly 'boom'",
          transcript_is(0, 0, read(t / "exec-err.err"), ["boom"]))
    rc = srv.session("exec-unknown", "root", cmd="no-such-command")
    check("exec-status: an unknown command exits 127, stdout empty",
          transcript_is(rc_of(rc), 127, read(t / "exec-unknown.out"), []))
    check("exec-status: ...with stderr exactly 'unknown command'",
          transcript_is(0, 0, read(t / "exec-unknown.err"), ["unknown command"]))

    log = srv.guest_log()
    stdin = t / "stdin-ab"
    stdin.write_text("a\nb\n")
    m = log.mark()
    rc = srv.session("exec-stdin", "root", cmd="cat", stdin=stdin)
    log.wait_since(m, 1, 10, CLOSE_RE)
    check("exec-stdin: printf 'a\\nb\\n' | ssh host cat prints exactly a, b; rc 0",
          transcript_is(rc_of(rc), 0, read(t / "exec-stdin.out"), ["a", "b"]))
    check("exec-stdin: the eof hook ran once", log.exact_since(m, "SERVER: EOF") == 1)


def _interactive(srv: SelftestServer, log: GuestLog, t: Path) -> None:
    """interactive: `ssh -tt` with a pipe on stdin -- a pty-req (TERM pinned
    to xterm, so the line does not depend on the runner's environment), the
    shell, and the fixture shell's echo, every byte echoed, a line end as
    \\r\\n. quit: axl_ssh_channel_close from INSIDE the channel's own data
    hook -- the close hook must run once, and never nested inside the data
    hook (the fixture's QUIT line is printed by the data hook after the close
    returned, so a nested close hook would print CHANNEL-CLOSE before it)."""
    check = srv.check
    stdin = t / "stdin-interactive"
    stdin.write_text("echo hi\nexit 3\n")
    m = log.mark()
    rc = srv.session("interactive", "root", "-tt", stdin=stdin, term="xterm")
    log.wait_since(m, 1, 10, CLOSE_RE)
    check("interactive: ssh -tt exits with the shell's status, 3", rc == 3)
    check("interactive: the transcript is the echo, the output, the echo",
          transcript_is(0, 0, without(t / "interactive.out", "\r"), ["echo hi", "hi", "exit 3"]))
    # 0x0: ssh(1) reads the size from its own stdin, a pipe here, and sends
    # zeros when that fails (measured).
    check("interactive: the guest saw the pty-req: xterm, 0x0",
          log.exact_since(m, "SERVER: PTY xterm 0x0") == 1)

    stdin = t / "stdin-quit"
    stdin.write_text("quit\n")
    m = log.mark()
    rc = srv.session("quit", "root", "-tt", stdin=stdin, term="xterm")
    log.wait_since(m, 1, 10, CLOSE_RE)
    lines = log.since(m)
    q_at, c_at = first_at(lines, "SERVER: QUIT 0"), first_at(lines, CLOSE_RE)
    check("quit: the close from inside the data hook returned AXL_OK",
          log.exact_since(m, "SERVER: QUIT 0") == 1)
    check("quit: the close hook ran exactly once", log.match_since(m, CLOSE_RE) == 1)
    check("quit: ...after the data hook's own line (never nested inside it)",
          q_at > 0 and c_at > q_at, f"QUIT at {q_at}, CHANNEL-CLOSE at {c_at}")
    check("quit: ssh(1) saw the channel end without an exit status (rc 255)", rc == 255)


def _gate(srv: SelftestServer, log: GuestLog, t: Path) -> None:
    """The data hook is handed a pointer INTO the connection's payload
    buffer, so while any hook of a connection is on the stack the server
    parses nothing for it -- the parse gate. "slowflood" makes the WRITABLE
    hook dispatch the loop (200 ms) before each refill, and the feed sends a
    line every 150 ms meanwhile, so lines land while a hook of their own
    channel is running: the gate must hold them (the DEBUG line proves it
    engaged) and they must come out once each, in order, with no hook nested
    inside another of the channel's (SERVER: HOOK-NESTED). "pause" then
    dispatches from INSIDE the data hook and goes on reading the rest of its
    buffer ("echo after" comes from the same packet as the pause): a
    liveness check on a data hook that runs the loop. The flood's '.' bytes
    are stripped before the transcript is compared."""
    check = srv.check
    m = log.mark()

    def feed(send: Send) -> None:
        send(b"slowflood 1000000\r")
        for i in range(1, 9):
            time.sleep(0.15)
            send(f"echo {i}\r".encode())
        time.sleep(0.15)
        send(b"pause 400\recho after\r")
        time.sleep(0.1)
        send(b"echo 9\r")
        # Not before the flood is done: an exit ends the channel, and on a
        # slow guest a fixed sleep ended it mid-flood.
        log.wait_since(m, 1, 50, "SERVER: FLOOD-DONE 1000000")
        send(b"exit 0\r")
    rc = srv.session("gate", "root", "-tt", feed=feed, term="xterm")
    log.wait_since(m, 1, 10, CLOSE_RE)
    lines = log.since(m)
    held = held_count(lines)
    check("gate PRECONDITION: the flood ran through writable hooks and finished",
          log.exact_since(m, "SERVER: FLOOD-DONE 1000000") == 1
          and log.exact_since(m, "SERVER: WRITABLE") >= 2)
    check(f"gate PRECONDITION: input arrived under a hook and was held ({held} holds)", held >= 1)
    check("gate: no hook of a channel ran inside another of its hooks",
          log.exact_since(m, "SERVER: HOOK-NESTED") == 0)
    check("gate: every line came through once, in order, the paused buffer intact; rc 0",
          transcript_is(rc_of(rc), 0, without(t / "gate.out", ".\r"),
                        ["slowflood 1000000", "echo 1", "1", "echo 2", "2", "echo 3", "3",
                         "echo 4", "4", "echo 5", "5", "echo 6", "6", "echo 7", "7",
                         "echo 8", "8", "pause 400", "echo after", "after", "echo 9", "9",
                         "exit 0"]))


def _backlog(srv: SelftestServer, log: GuestLog, t: Path) -> None:
    """A hook that dispatches the loop must make its connection WAIT, not
    buffer: the peer may send up to its 2 MB window meanwhile, and input
    buffered past RX_BACKLOG_MAX (70,000 bytes) ends the connection as
    "input backlog". So the gate parks the receive, as output backpressure
    does, and the held input stays in TCP. "sinkflood" floods 2 MB through
    slowflood's loop-running writable hook while 300 KB of input arrives (a
    second in, so it lands during those hooks), and reports the input's byte
    count and SHA-256 once both are done: all of it, in order, on a
    connection that stayed up."""
    check = srv.check
    data = os.urandom(300000)
    digest = hashlib.sha256(data).hexdigest()
    m = log.mark()

    def feed(send: Send) -> None:
        time.sleep(1)
        send(data)
    rc = srv.session("backlog", "root", cmd="sinkflood", feed=feed)
    log.wait_since(m, 1, 10, CLOSE_RE)
    lines = log.since(m)
    held = held_count(lines)
    check(f"backlog PRECONDITION: input arrived while a hook ran the loop ({held} holds)",
          held >= 1)
    check("backlog: no input-backlog disconnect",
          sum(1 for ln in lines if "disconnect: input backlog" in ln) == 0)
    check("backlog: all 300000 bytes arrived, in order (SHA-256), rc 0",
          transcript_is(rc_of(rc), 0, without(t / "backlog.out", "."),
                        ["", f"sink 300000 {digest}"]))


def _forward(srv: SelftestServer, log: GuestLog, t: Path) -> None:
    """Every channel type but `session` carries type-specific fields after
    max packet (RFC 4254 sections 6.3.2 and 7.2), and must be REFUSED with
    UNKNOWN_CHANNEL_TYPE -- the connection, and any session on it, stays up,
    as sshd refuses a type it does not serve. `ssh -W` opens direct-tcpip at
    once; `ssh -L` opens one per forwarded connection, here in the middle of
    a live shell that must carry on afterwards. No disconnect line in the
    guest."""
    check = srv.check
    m = log.mark()
    fw_rc = srv.bounded("ssh -W", 30,
                        ["ssh", "-v", "-E", str(t / "ssh-forward-w.log"), *srv.pk_opts(),
                         "-W", "127.0.0.1:1", "root@127.0.0.1"],
                        stdout=t / "forward-w.out")
    srv.dump(t / "ssh-forward-w.log")
    lport = free_port()
    lout = t / "forward-l.out"

    def feed(send: Send) -> None:
        send(b"echo before\r")
        # Until the shell has answered `before`, bounded at 30 s: ssh(1) sets
        # its -L listener up before it starts the session, so that line says
        # the forward is listening. A fixed sleep lost that race under load.
        for _ in range(150):
            if "before" in without(lout, "\r").split("\n"):
                break
            time.sleep(0.2)
        # One connection through the forward: the client opens direct-tcpip
        # for it, which the server refuses.
        try:
            with socket.create_connection(("127.0.0.1", lport), timeout=5):
                time.sleep(1)
        except OSError:
            pass
        time.sleep(1)
        send(b"echo after\r")
        time.sleep(0.5)
        send(b"exit 0\r")
    rc = srv.session("forward-l", "root", "-tt", "-L", f"127.0.0.1:{lport}:127.0.0.1:1",
                     feed=feed, term="xterm")
    check("forward: ssh -W is refused with UNKNOWN_CHANNEL_TYPE",
          log_line(t / "ssh-forward-w.log", UNKNOWN_TYPE))
    check("forward: ssh -W exits 255 (its only channel was refused)", fw_rc == 255)
    check("forward: ssh -L's forwarded connection is refused the same way",
          log_line(t / "ssh-forward-l.log", UNKNOWN_TYPE))
    check("forward: ...and the shell on that connection carries on (rc 0)",
          transcript_is(rc_of(rc), 0, without(lout, "\r"),
                        ["echo before", "before", "echo after", "after", "exit 0"]))
    check("forward: the guest disconnected nobody",
          sum(1 for ln in log.since(m) if re.search("disconnect: ", ln)) == 0)


def _open_shapes(srv: SelftestServer) -> None:
    """The same rule at the byte level, through ssh-peer.py: an x11 open in
    RFC 4254 section 6.3.2's full shape (originator address and port
    included) draws OPEN_FAILURE and the connection answers a global request
    after it; a `session` open with a byte after max packet ends the
    connection, as sshd's sshpkt_get_end does for the one type it accepts."""
    check = srv.check
    try:
        x11, x11_err = peer_tool("x11-open-hex"), ""
    except GuestError as e:   # the bash recorded its exit and carried on
        x11, x11_err = "", str(e)
    pw = srv.passwords["pwuser"]
    os_rc, os_log = srv.peer("login", "--user", "pwuser", "--password", pw, "--script",
                             f"send:90:{x11},expect:92,global:keepalive@openssh.com:1,expect:82",
                             name="open-x11", timeout=30)
    trail = "0000000773657373696f6e000000000000800000008000" "00"
    ot_rc, ot_log = srv.peer("login", "--user", "pwuser", "--password", pw, "--script",
                             f"send:90:{trail},expect:91", name="open-trail", timeout=30)
    check("open-shapes PRECONDITION: x11-open-hex printed the 36-byte body",
          not x11_err and len(x11) == 72, x11_err or f"{len(x11)} hex digits")
    check("open-shapes: an RFC-shaped x11 open is refused and the connection answers after it",
          transcript_is(os_rc, 0, os_log, ["peer: authenticated", "peer: sent 90 seq=2",
                                           "peer: got 92 reason=3", "peer: sent 80 seq=3",
                                           "peer: got 82"]))
    check("open-shapes: a session open with a trailing byte ends the connection",
          transcript_is(ot_rc, 4, ot_log, ["peer: authenticated", "peer: sent 90 seq=2",
                                           "peer: closed"]))


def _close_oom(srv: SelftestServer, log: GuestLog, t: Path) -> None:
    """The header promises the close hook is never called from inside an
    axl_ssh_channel_* call. "closeoom" closes from a timer -- no hook of the
    connection on the stack -- with the CLOSE packet's allocation failing, so
    the connection must end; the close hook must still come AFTER the call
    returned (the timer's own CLOSE-OOM-AFTER line), exactly once."""
    check = srv.check
    stdin = t / "stdin-closeoom"
    stdin.write_text("closeoom\n")
    m = log.mark()
    srv.session("close-oom", "root", "-tt", stdin=stdin, term="xterm")
    log.wait_since(m, 1, 10, CLOSE_RE)
    lines = log.since(m)
    after, close = first_at(lines, "SERVER: CLOSE-OOM-AFTER"), first_at(lines, CLOSE_RE)
    check("close-oom: the close returned AXL_OK", log.exact_since(m, "SERVER: CLOSE-OOM 0") == 1)
    check("close-oom: the close hook ran exactly once", log.match_since(m, CLOSE_RE) == 1)
    check("close-oom: ...after the call returned, never inside it",
          after > 0 and close > after, f"CLOSE-OOM-AFTER at {after}, CHANNEL-CLOSE at {close}")


def _two_sessions(srv: SelftestServer, log: GuestLog) -> None:
    check = srv.check
    m = log.mark()
    rcs: dict[str, int | None] = {}

    def one(name: str) -> None:
        rcs[name] = srv.session(name, "root", cmd="hold 2000")
    ths = [threading.Thread(target=one, args=(n,)) for n in ("two-a", "two-b")]
    for th in ths:
        th.start()
    for th in ths:
        th.join()
    log.wait_since(m, 2, 10, CLOSE_RE)
    rx = re.compile(OPEN_RE)
    handles = {ln.split()[2] for ln in log.since(m) if rx.fullmatch(ln)}
    check("two-sessions: both sessions ran concurrently and exited 0",
          rcs.get("two-a") == 0 and rcs.get("two-b") == 0, str(rcs))
    check("two-sessions: two opens with DISTINCT handles",
          log.match_since(m, OPEN_RE) == 2 and len(handles) == 2)
    check("two-sessions: two close hooks", log.match_since(m, CLOSE_RE) == 2)
    check("two-sessions: neither hold's exit was refused",
          log.match_since(m, r"SERVER: HOLD-EXIT .*") == 0)


def _master(srv: SelftestServer, name: str, path: Path) -> int | None:
    """A ControlMaster on @path, logged in and backgrounded (-fN)."""
    srv.dump(srv.tmp / f"ssh-{name}.log")
    return srv.bounded(f"ssh master {name}", 30,
                       ["ssh", "-v", "-E", str(srv.tmp / f"ssh-{name}.log"), *srv.pk_opts(),
                        "-o", "ControlMaster=yes", "-o", f"ControlPath={path}", "-fN",
                        "root@127.0.0.1"], stdout=srv.tmp / f"{name}.out")


def _reap(procs: list[subprocess.Popen[bytes]]) -> None:
    """Kill and wait for every client still running, on any path out."""
    for p in procs:
        if p.poll() is None:
            p.kill()
            p.wait()


def _master_exit(path: Path) -> None:
    """Ask a master to exit (nothing when none listens, or it does not
    answer: a cleanup, never the scenario's verdict)."""
    with contextlib.suppress(subprocess.TimeoutExpired):
        subprocess.run(["ssh", "-o", f"ControlPath={path}", "-O", "exit", "root@127.0.0.1"],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=15, check=False)


def _controlmaster(srv: SelftestServer, log: GuestLog, t: Path) -> None:
    """Every session multiplexed through one master is a channel on ONE
    connection, so ten at once fill the default session cap (sshd's
    MaxSessions, 10) and the eleventh draws OPEN_FAILURE RESOURCE_SHORTAGE --
    and the connection stays up: a twelfth, after the ten end, succeeds."""
    check = srv.check
    cm = t / "cm"
    m = log.mark()
    cm_rc = _master(srv, "cm-master", cm)
    # The clients go through the master. One the master cannot serve FALLS
    # BACK to a direct connection (measured), so these options make that
    # fallback fail before authenticating, the same way every run: no known
    # host key and no prompt to accept one.
    client = ["-o", "ControlMaster=no", "-o", f"ControlPath={cm}", "-p", str(srv.port),
              "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
              "-o", "UserKnownHostsFile=/dev/null"]
    procs: list[subprocess.Popen[bytes]] = []
    try:
        for i in range(1, 12):
            with (t / f"cm-{i}.out").open("wb") as o, (t / f"cm-{i}.err").open("wb") as e:
                procs.append(subprocess.Popen(
                    ["ssh", "-v", "-E", str(t / f"cm-{i}.log"), *client, "root@127.0.0.1",
                     "hold 3000"], stdin=subprocess.DEVNULL, stdout=o, stderr=e))
        # One 60 s bound for the eleven, as the bash's concurrent `timeout 60`s.
        ok = bad = bad_i = 0
        end = time.monotonic() + 60
        for i, p in enumerate(procs, 1):
            try:
                r = p.wait(timeout=max(end - time.monotonic(), 0.1))
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
                r = -1
            if r == 0:
                ok += 1
            else:
                bad, bad_i = bad + 1, i
        if bad_i:
            srv.dump(t / f"cm-{bad_i}.log")
        m12 = log.mark()
        r12 = srv.bounded("ssh cm-12", 60, ["ssh", *client, "root@127.0.0.1", "echo twelfth"],
                          stdout=t / "cm-12.out", stderr=t / "cm-12.err")
    finally:
        _reap(procs)
        _master_exit(cm)
    log.wait_since(m, 11, 10, CLOSE_RE)
    print(f"  controlmaster: master rc={cm_rc}; {ok} ok, {bad} refused (#{bad_i}); the refused "
          f"one's stderr: '{read(t / f'cm-{bad_i}.err').replace(chr(10), '|')}'")
    check("controlmaster: the master logged in and backgrounded (rc 0)", cm_rc == 0)
    check("controlmaster: ten sessions at once on one connection exit 0", ok == 10, f"{ok} did")
    check("controlmaster: the eleventh is refused", bad == 1, f"{bad} were")
    check("controlmaster: ...with RESOURCE_SHORTAGE, as the master logs it",
          log_line(t / "ssh-cm-master.log", r"channel [0-9]+: open failed: resource shortage: "))
    check("controlmaster: ...and as the refused client reports it",
          bad_i > 0 and log_line(t / f"cm-{bad_i}.log",
                                 "mux_client_request_session: session request failed: "
                                 "Session open refused by peer"))
    opens = log.match_since(m, OPEN_RE) - log.match_since(m12, OPEN_RE)
    check("controlmaster: the guest opened exactly ten channels for the eleven", opens == 10,
          f"{opens} opened")
    check("controlmaster: the connection stayed up -- a twelfth session succeeds",
          transcript_is(rc_of(r12), 0, read(t / "cm-12.out"), ["twelfth"]))
    check("controlmaster: every opened channel got its close hook (eleven)",
          log.match_since(m, CLOSE_RE) == 11)


def _no_close_for_refused(srv: SelftestServer, log: GuestLog, t: Path) -> None:
    """An open the application refuses is ADMINISTRATIVELY_PROHIBITED, and
    since the channel was never opened, its close hook is never called."""
    check = srv.check
    m = log.mark()
    rc = srv.session("refused", "refuse", cmd="true")
    log.wait_since(m, 1, 10, r"SERVER: CHANNEL-REFUSED [0-9]+")
    time.sleep(1)
    check("no-close-for-refused: the open hook refused",
          log.match_since(m, r"SERVER: CHANNEL-REFUSED [0-9]+") == 1)
    check("no-close-for-refused: ssh(1) reports ADMINISTRATIVELY_PROHIBITED",
          log_line(t / "ssh-refused.log", "channel 0: open failed: administratively prohibited: "))
    check("no-close-for-refused: ssh(1) exits 255", rc == 255)
    check("no-close-for-refused: no close hook ran for it", log.match_since(m, CLOSE_RE) == 0)


def _kill_client(srv: SelftestServer, log: GuestLog, t: Path) -> None:
    """A master holding two sessions is killed outright: the connection drops
    with both channels open. Each gets its close hook, exactly once, and both
    BEFORE the connection's release_principal -- a principal a channel holds
    is still valid in its close hook."""
    check = srv.check
    cm2 = t / "cm2"
    km = log.mark()
    _master(srv, "kill-master", cm2)
    procs: list[subprocess.Popen[bytes]] = []
    try:
        for _ in range(2):
            procs.append(subprocess.Popen(
                ["ssh", "-o", "ControlMaster=no", "-o", f"ControlPath={cm2}", "-p",
                 str(srv.port), "root@127.0.0.1", "hold 20000"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL))
        log.wait_since(km, 2, 15, OPEN_RE)
        try:
            chk = subprocess.run(["ssh", "-o", f"ControlPath={cm2}", "-O", "check",
                                  "root@127.0.0.1"], stdin=subprocess.DEVNULL,
                                 capture_output=True, text=True, timeout=15, check=False)
            said = chk.stdout + chk.stderr
        except subprocess.TimeoutExpired:
            said = ""   # no pid: the PRECONDITION names it
        pid_m = re.search(r"pid=([0-9]+)", said)
        master_pid = int(pid_m.group(1)) if pid_m else 0
        m = log.mark()
        if master_pid:
            try:
                os.kill(master_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        end = time.monotonic() + 60
        for p in procs:
            with contextlib.suppress(subprocess.TimeoutExpired):
                p.wait(timeout=max(end - time.monotonic(), 0.1))
    finally:
        _reap(procs)
        _master_exit(cm2)
    log.wait_since(m, 1, 10, "SERVER: PRINCIPAL-RELEASED")
    lines = log.since(m)
    c_last, r_at = last_at(lines, CLOSE_RE), first_at(lines, "SERVER: PRINCIPAL-RELEASED")
    check("kill-client PRECONDITION: two sessions were open on the master",
          log.match_since(km, OPEN_RE) == 2 and master_pid > 0,
          f"master pid {master_pid or 'unknown'}")
    check("kill-client: exactly two close hooks", log.match_since(m, CLOSE_RE) == 2)
    check("kill-client: the connection's principal released once",
          log.exact_since(m, "SERVER: PRINCIPAL-RELEASED") == 1)
    check("kill-client: every close hook ran before release_principal",
          c_last > 0 and r_at > c_last, f"last close at {c_last}, release at {r_at}")


def _free_in_hook(srv: SelftestServer, log: GuestLog, t: Path) -> None:
    """axl_ssh_server_free from INSIDE the data hook (the fixture shell's
    `freeserver`). The free returns with that hook still on the stack; the
    channel's close hook must wait for the hook to return -- so it follows
    the fixture's FREE-RETURNED and AFTER-FREE lines -- and run exactly once;
    and the handle, used right after the free, is refused without the freed
    server being read. LAST: the server is gone after it. The heartbeat, the
    finish timer and the leak verdict in finish() are what show the deferred
    free completed.

    The close is matched by THIS channel's own ud, from its CHANNEL-OPEN
    line: the free closes every channel the server still holds, so a
    connection an earlier scenario left open closes here too, and counted by
    CLOSE_RE it would read as a double close of this one. It is reported as
    itself instead, by the last check."""
    check = srv.check
    stdin = t / "stdin-free"
    stdin.write_text("freeserver\n")
    m = log.mark()
    srv.session("free-in-hook", "root", "-tt", stdin=stdin, term="xterm")
    rx = re.compile(OPEN_RE)
    first = next((ln for ln in log.since(m) if rx.fullmatch(ln)), "")
    ud_m = re.search(r" ud=([0-9]+)$", first)
    ud = ud_m.group(1) if ud_m else ""
    close = f"SERVER: CHANNEL-CLOSE ud={ud or 'none'}"
    log.wait_since(m, 1, 10, re.escape(close))
    lines = log.since(m)
    f_at = first_at(lines, "SERVER: FREE-RETURNED")
    a_at = first_at(lines, "SERVER: AFTER-FREE -5")
    c_at = first_at(lines, re.escape(close))
    # Sampled after a short settle: another channel's close hook landing a
    # moment after this one's must be in the log when the line is read, or
    # the check below could pass by reading too early.
    time.sleep(1)
    crx = re.compile(CLOSE_RE)
    others = [ln for ln in log.since(m) if crx.fullmatch(ln) and ln != close]
    check(f"free-in-hook PRECONDITION: its channel opened, ud {ud or 'unknown'}", ud != "")
    check("free-in-hook: the free returned inside the hook",
          log.exact_since(m, "SERVER: FREE-RETURNED") == 1)
    check("free-in-hook: the handle is refused right after the free (NOT_FOUND)", a_at > f_at,
          f"AFTER-FREE -5 at {a_at}, FREE-RETURNED at {f_at}")
    check("free-in-hook: the close hook ran exactly once", log.exact_since(m, close) == 1)
    check("free-in-hook: ...after the hook returned (after FREE-RETURNED and AFTER-FREE)",
          c_at > a_at > 0, f"close at {c_at}, AFTER-FREE at {a_at}")
    check(f"free-in-hook: no other channel was still open when the server was freed "
          f"({' '.join(others) or 'none'})", not others)
