"""AxlSsh session channels driven at the byte level by ssh-peer.py: channel
flow control in both directions, and a peer that breaks the rules a real
client keeps. test_ssh_session.py drives the same fixture with a real
ssh(1); this file is what ssh(1) cannot do -- send before a window exists,
ignore a window, address a channel that does not exist, read nothing for
seconds, cross a CLOSE.

The guest runs ssh-server-selftest.efi with `channels=1` (its fixture shell;
see that file's "THE FIXTURE SHELL") and a second server (guest 2223) with
the channel hooks but WITHOUT the subsystem hook (`channels2=1`). Every peer
runs a --script (see ssh-peer.py's module doc); its transcript is compared
WHOLE, line by line, with its exit code (axltest.ssh_channel).

Scenarios, in run order on one boot:
  exit-order        exec "echo hi": SUCCESS, the window, the data, then
                    exit-status, EOF, CLOSE -- in that order
  open-hook         the open hook writes, closes, exits, or closes and
                    refuses from inside itself: each in the header's order,
                    and no close hook for the refused open
  second-shell      a second shell, an exec and a pty-req after the start
                    are refused (100); the session still answers
  refused-requests  env, subsystem, x11-req, auth-agent-req, signal, break:
                    each refused, the channel still usable
  resize            pty-req, then window-change without a reply asked
                    (RESIZE, no reply) and with one (SUCCESS); without a pty
                    a window-change is answered but reaches no hook
  before-start      data before the shell -- more than the 10% grace -- is
                    discarded uncounted; the session then works
  pipelined-exec    data, exec "cat", data in ONE write: the first is before
                    the start (discarded), the second right behind it
                    (delivered, after the reply and the window)
  after-eof         data after the peer's EOF is discarded; extended data
                    after it ends the connection
  oversize-packet   a 32 KB + 1 data packet is dropped uncounted
  adjust-past-three-packets
                    three maximum packets (96 KB) below the window draws no
                    adjust; one byte more draws ONE, for exactly what was
                    consumed (OpenSSH's channel_check_window)
  adjust-oom        the inline WINDOW_ADJUST cannot be built (its one
                    allocation rigged to fail): the connection ends, cleanly
  window-violation  2 MB + 10% + 1 sent without reading a single adjust (the
                    server's own adjusts cover it)
  zero-window       a peer that grants no window: the flood is refused at the
                    per-channel limit, nothing moves and nothing spins for
                    6 s; an adjust releases ONE writable and every byte
  turn-rearm        a hook that runs the loop from a resume turn, with input
                    received and held under it: the receive is re-armed
                    afterwards, so later input is still read
  close-immediate   the application closes a channel holding 258 KB the peer
                    never let out: CLOSE, and none of the data
  close-race        the application closes while the peer is still sending:
                    everything that crossed our CLOSE is ignored, and a
                    second channel on the connection works
  unknown-recipient WINDOW_ADJUST to a channel never opened is ignored; DATA
                    to one ends the connection
  subsys-accept     subsystem "cat": SUCCESS, the window, data copied back,
                    then exit-status, EOF, CLOSE at the peer's EOF
  subsys-refuse     a name the hook refuses draws 100 and starts nothing;
                    "cat" with ONE trailing NUL then starts it (len 3)
  subsys-after-start
                    after a shell starts, subsystem is refused UNPARSED -- a
                    malformed one too -- and the hook never runs
  subsys-malformed  before the start, a NUL inside the name, or bytes after
                    it, ends the connection; the hook never runs
  subsys-no-hook    a server with NO subsystem hook (the fixture's second
                    server): refused unparsed, and the channel then starts a
                    shell

Ported from test-ssh-channel-hostile-qemu.sh.
"""
from __future__ import annotations

import hashlib
import re
import threading
import time
from pathlib import Path

import pytest

from axltest import Guest
from axltest.load_witness import cpu_mcores
from axltest.ssh import peer_tool
from axltest.ssh_channel import (EXIT0, KEEP, OPENED, RCPT, channel_transcript,
                                 disc_count, got91, rep, sink_len, sink_line)
from axltest.ssh_selftest import (SelftestServer, chan_adjust, chan_data, chan_open, chan_req,
                                  exec_req, nsum, sstr, u32)

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.builds("ssh-server-selftest", "tools")]

# Seconds each scenario may take, summed into the fixture's deadline. Measured
# on aa64 (TCG), standalone, 2026-10-09: every scenario 1-2 s but
# window-violation (4) and zero-window (about 9: its 2 s idle sample and 6 s
# hold). Each budget is about three times its measurement; open-hook is four
# logins of ~1-2 s each.
BUDGETS = {"exit-order": 4, "open-hook": 12, "second-shell": 4, "refused-requests": 4,
           "resize": 4, "before-start": 4, "pipelined-exec": 4, "after-eof": 4,
           "oversize-packet": 5, "adjust-past-three-packets": 5, "adjust-oom": 5,
           "window-violation": 8, "zero-window": 17, "turn-rearm": 20, "close-immediate": 4,
           "close-race": 4, "unknown-recipient": 5, "subsys-accept": 4, "subsys-refuse": 4,
           "subsys-after-start": 4, "subsys-malformed": 8, "subsys-no-hook": 4}
GRACE_SEC = 60
GUEST_PORT_B = 2223
CLOSE_RE = r"SERVER: CHANNEL-CLOSE ud=[0-9]+"
# An ON_ARRIVAL steady-state adjust (128 KB, every fourth 32 KB packet).
ADJ128 = "peer: got 93 bytes=131072"
WIN2M = "peer: got 93 bytes=2097152"
# "ca\0t": a NUL inside the name.
SUB_NUL = u32(4) + "63610074"
# An idle AXL guest measured 9-56 milli-cores on BOTH arches; a server that
# polls its flush from an idle source while output is queued measured 997
# (x64) and 996 (aa64) and fails the bound (sabotage, 2026-10-09).
IDLE_MCORES = 500


class Hostile:
    """One boot's scenario helpers."""

    def __init__(self, srv: SelftestServer) -> None:
        self.srv, self.check, self.log = srv, srv.check, srv.guest_log()
        self.open = chan_open()
        self.open1 = chan_open(sender=1)
        self.open_z = chan_open(window=0, maxpkt=16384)
        self.shell = chan_req("shell", 1)
        self.pty = chan_req("pty-req", 1, sstr("xterm") + u32(80) + u32(24) + u32(0) + u32(0)
                            + sstr(""))
        self.adjust_1m = chan_adjust(1048576)

    def settle(self, m: int, conns: int, label: str) -> None:
        self.srv.settle(m, conns, label)

    def lines(self, m: int, regex: str) -> int:
        return self.log.match_since(m, regex)

    def exact(self, m: int, line: str) -> int:
        return self.log.exact_since(m, line)

    def disc(self, m: int, reason: str) -> int:
        return disc_count(self.log.since(m), reason)

    def wait_disc(self, m: int, reason: str, timeout: float) -> None:
        end = time.monotonic() + timeout
        while self.disc(m, reason) < 1 and time.monotonic() < end:
            time.sleep(0.2)


@pytest.mark.guest("standard")
@pytest.mark.est(77)
def test_channels_against_hostile_peers(guest: Guest, axl_build: Path, tmp_path: Path) -> None:
    with SelftestServer(guest, axl_build, tmp_path, budgets=BUDGETS, grace=GRACE_SEC,
                        forwards=[GUEST_PORT_B],
                        extra_args=f"{GUEST_PORT_B} {GRACE_SEC} channels=1 channels2=1 "
                                   "sshloglevel=debug") as srv:
        srv.boot()
        h = Hostile(srv)
        boot_mark = h.log.mark()
        _exit_order(h)
        _open_hook(h)
        _second_shell(h)
        _refused_requests(h)
        _resize(h)
        _before_start(h)
        _pipelined_exec(h)
        _after_eof(h)
        _oversize_packet(h)
        _adjust_past_three_packets(h)
        _adjust_oom(h)
        _window_violation(h)
        _zero_window(h, guest)
        _turn_rearm(h)
        _close_immediate(h)
        _close_race(h)
        _unknown_recipient(h)
        _subsystem(h)
        # Whole boot: no data hook ran where the library promised it would
        # not, and no hook of a channel nested inside another of its own.
        boot = h.log.since(boot_mark)
        bad = re.compile(r"SERVER: DATA-(BEFORE-START|AFTER-EOF|NO-STATE) ")
        h.check("every scenario: no data before a start, after an EOF, or on a retired handle",
                sum(1 for ln in boot if bad.match(ln)) == 0)
        h.check("every scenario: no channel hook nested inside another of its channel's",
                sum(1 for ln in boot if ln == "SERVER: HOOK-NESTED") == 0)
        srv.finish()


def _exit_order(h: Hostile) -> None:
    """The reply to exec, the 2 MB window behind it, then what the exec hook
    wrote INSIDE itself, then exit-status, EOF and CLOSE: the order sshd
    produces and the header promises. ssh(1) cannot see this (it accepts
    data before the reply); only a transcript can."""
    m = h.log.mark()
    rc, t = h.srv.login("exit-order", f"send:90:{h.open},expect:91,send:98:{exec_req('echo hi')},"
                        f"expect:99,expect:93,expectdata:3,expect:98,expect:96,expect:97,"
                        f"send:97:{RCPT}")
    h.check("exit-order: 99, 93 (2 MB), the data, exit-status 0, EOF, CLOSE -- in order",
            channel_transcript(rc, 0, t, [OPENED, got91(t), "peer: sent 98 seq=3",
                                          "peer: got 99", WIN2M, 'peer: data out "hi\\n"', EXIT0,
                                          "peer: got 96", "peer: got 97", "peer: sent 97 seq=4"]))
    h.check("exit-order: the confirmation carries window 0 and max packet 32768", got91(t) != "")
    h.settle(m, 1, "exit-order")
    h.check("exit-order: one close hook", h.lines(m, CLOSE_RE) == 1)


def _open_hook(h: Hostile) -> None:
    """The open hook acting on its channel from INSIDE itself, keyed on the
    user (the fixture's "openwrite", "openclose", "opencloserefuse",
    "openexit"; the header's open hook says what each must produce). A
    message out of order is `peer: unexpected T` (exit 3), so each transcript
    pins the order whole. On the guest, each connection's PRINCIPAL-RELEASED
    is waited for first: release_principal runs after every close hook of the
    connection, so a close hook missing after it is absent, not late. Then
    the connection's channel lines are compared whole, in order.

    The window opens only once every EARLIER login has released its
    principal: a release line carries no connection, so one landing after
    the next mark would satisfy that login's wait. Counting rests on ONE
    `PRINCIPAL-RELEASED` per `Accepted`: the fixture prints that exact line
    only for the principal every login here adopts."""
    life = re.compile(r"SERVER: (CHANNEL-OPEN .*|OPEN-[A-Z-]+ -?[0-9]+|CHANNEL-CLOSE ud=[0-9]+|"
                      r"PRINCIPAL-RELEASED)")

    def lifecycle(m: int) -> list[str]:
        out: list[str] = []
        for ln in h.log.since(m):
            if life.fullmatch(ln):
                ln = "SERVER: CHANNEL-OPEN" if ln.startswith("SERVER: CHANNEL-OPEN ") else ln
                out.append(re.sub(r"ud=[0-9]+$", "ud=N", ln))
        return out

    def all_released() -> bool:
        lines = h.log.lines()
        acc = sum(1 for ln in lines if "ssh: Accepted " in ln)
        return sum(1 for ln in lines if ln == "SERVER: PRINCIPAL-RELEASED") >= acc

    def oh(name: str, user: str, script: str) -> tuple[int, int, str]:
        end = time.monotonic() + 10
        while not all_released() and time.monotonic() < end:
            time.sleep(0.2)
        h.check(f"open-hook {name}: every earlier login released its principal first",
                all_released())
        m = h.log.mark()
        rc, t = h.srv.login(name, script, user=user)
        h.check(f"open-hook {name}: the connection's release_principal ran",
                h.log.wait_since(m, 1, 10, "SERVER: PRINCIPAL-RELEASED"))
        return m, rc, t

    m, rc, t = oh("open-write", "openwrite", f"send:90:{h.open},expect:91,expectdata:7,"
                  f"send:97:{RCPT},expect:97")
    h.check("open-hook openwrite: OPEN_CONFIRMATION, THEN the data written inside the hook",
            channel_transcript(rc, 0, t, [OPENED, got91(t), 'peer: data out "opened\\n"',
                                          "peer: sent 97 seq=3", "peer: got 97"]))
    h.check("open-hook openwrite: write 0, one close hook, before release_principal",
            lifecycle(m) == ["SERVER: CHANNEL-OPEN", "SERVER: OPEN-WRITE 0",
                             "SERVER: CHANNEL-CLOSE ud=N", "SERVER: PRINCIPAL-RELEASED"],
            str(lifecycle(m)))

    m, rc, t = oh("open-close", "openclose", f"send:90:{h.open},expect:91,expect:97,"
                  f"send:97:{RCPT},{KEEP}")
    h.check("open-hook openclose: OPEN_CONFIRMATION, then CLOSE",
            channel_transcript(rc, 0, t, [OPENED, got91(t), "peer: got 97", "peer: sent 97 seq=3",
                                          "peer: sent 80 seq=4", "peer: got 82"]))
    h.check("open-hook openclose: close 0, then ONE close hook -- after the open hook, before "
            "release_principal",
            lifecycle(m) == ["SERVER: CHANNEL-OPEN", "SERVER: OPEN-CLOSE 0",
                             "SERVER: CHANNEL-CLOSE ud=N", "SERVER: PRINCIPAL-RELEASED"],
            str(lifecycle(m)))

    m, rc, t = oh("open-close-refuse", "opencloserefuse", f"send:90:{h.open},expect:92,{KEEP}")
    h.check("open-hook opencloserefuse: the open failure alone, ADMINISTRATIVELY_PROHIBITED (1), "
            "no CLOSE",
            channel_transcript(rc, 0, t, [OPENED, "peer: got 92 reason=1", "peer: sent 80 seq=3",
                                          "peer: got 82"]))
    h.check("open-hook opencloserefuse: close 0, and NO close hook for the refused open",
            lifecycle(m) == ["SERVER: OPEN-CLOSE-REFUSE 0", "SERVER: PRINCIPAL-RELEASED"],
            str(lifecycle(m)))

    m, rc, t = oh("open-exit", "openexit", f"send:90:{h.open},expect:91,expect:98,expect:96,"
                  f"expect:97,send:97:{RCPT},{KEEP}")
    h.check("open-hook openexit: OPEN_CONFIRMATION, exit-status 0, EOF, CLOSE -- in order",
            channel_transcript(rc, 0, t, [OPENED, got91(t), EXIT0, "peer: got 96",
                                          "peer: got 97", "peer: sent 97 seq=3",
                                          "peer: sent 80 seq=4", "peer: got 82"]))
    h.check("open-hook openexit: exit 0, one close hook, before release_principal",
            lifecycle(m) == ["SERVER: CHANNEL-OPEN", "SERVER: OPEN-EXIT 0",
                             "SERVER: CHANNEL-CLOSE ud=N", "SERVER: PRINCIPAL-RELEASED"],
            str(lifecycle(m)))


def _second_shell(h: Hostile) -> None:
    """One shell or exec per channel (RFC 4254 6.5), and pty-req only before
    the start: after it, all three are refused UNPARSED -- the exec's command
    is not even read -- and the session goes on answering."""
    m = h.log.mark()
    rc, t = h.srv.login("second-shell", f"send:90:{h.open},expect:91,send:98:{h.shell},expect:99,"
                        f"expect:93,send:98:{h.shell},expect:100,send:98:{exec_req('true')},"
                        f"expect:100,send:98:{h.pty},expect:100,"
                        f"send:94:{chan_data('echo x' + chr(13))},expectdata:11")
    h.check("second-shell: a second shell, an exec and a pty-req are refused; echo answers",
            channel_transcript(rc, 0, t, [OPENED, got91(t), "peer: sent 98 seq=3", "peer: got 99",
                                          WIN2M, "peer: sent 98 seq=4", "peer: got 100",
                                          "peer: sent 98 seq=5", "peer: got 100",
                                          "peer: sent 98 seq=6", "peer: got 100",
                                          "peer: sent 94 seq=7",
                                          'peer: data out "echo x\\r\\nx\\r\\n"']))
    h.settle(m, 1, "second-shell")


def _refused_requests(h: Hostile) -> None:
    """Requests the server does not offer, each well-formed as its RFC
    section shapes it, each asking for a reply: CHANNEL_FAILURE, and the
    channel lives. subsystem reaches the fixture's hook, which serves only
    "cat"."""
    m = h.log.mark()
    reqs = [chan_req("env", 1, sstr("LANG") + sstr("C")), chan_req("subsystem", 1, sstr("sftp")),
            chan_req("x11-req", 1, "00" + sstr("MIT-MAGIC-COOKIE-1")
                     + sstr("00112233445566778899aabbccddeeff") + u32(0)),
            chan_req("auth-agent-req@openssh.com", 1), chan_req("signal", 1, sstr("INT")),
            chan_req("break", 1, u32(500))]
    script = f"send:90:{h.open},expect:91,send:98:{h.shell},expect:99,expect:93"
    script += "".join(f",send:98:{r},expect:100" for r in reqs)
    script += f",send:94:{chan_data('echo ok' + chr(13))},expectdata:13"
    rc, t = h.srv.login("refused-requests", script)
    want = [OPENED, got91(t), "peer: sent 98 seq=3", "peer: got 99", WIN2M]
    for seq in range(4, 10):
        want += [f"peer: sent 98 seq={seq}", "peer: got 100"]
    want += ["peer: sent 94 seq=10", 'peer: data out "echo ok\\r\\nok\\r\\n"']
    h.check("refused-requests: env, subsystem, x11-req, auth-agent, signal, break each draw 100; "
            "echo answers", channel_transcript(rc, 0, t, want))
    h.settle(m, 1, "refused-requests")


def _resize(h: Hostile) -> None:
    """RFC 4254 6.7 sends window-change with want_reply FALSE: the hook runs
    and nothing is answered -- the keepalive's 82 is the next message. A peer
    that asks anyway is answered SUCCESS, as sshd answers it. On a channel
    with no pty the request is answered and reaches no hook."""
    def winch(c: int, r: int, want: int) -> str:
        return chan_req("window-change", want, u32(c) + u32(r) + u32(0) + u32(0))
    m = h.log.mark()
    rc, t = h.srv.login("resize", f"send:90:{h.open},expect:91,send:98:{h.pty},expect:99,"
                        f"send:98:{winch(100, 40, 0)},{KEEP},send:98:{winch(120, 50, 1)},"
                        f"expect:99,send:90:{h.open1},expect:91,send:98:{winch(90, 30, 1)},"
                        f"expect:99")
    h.check("resize: the pty, a reply-less window-change, one asking a reply, and one with no pty",
            channel_transcript(rc, 0, t, [OPENED, got91(t), "peer: sent 98 seq=3", "peer: got 99",
                                          "peer: sent 98 seq=4", "peer: sent 80 seq=5",
                                          "peer: got 82", "peer: sent 98 seq=6", "peer: got 99",
                                          "peer: sent 90 seq=7", got91(t, 2),
                                          "peer: sent 98 seq=8", "peer: got 99"]))
    h.settle(m, 1, "resize")
    h.check("resize: the guest saw the pty (xterm 80x24) and both resizes on it",
            h.exact(m, "SERVER: PTY xterm 80x24") == 1
            and h.exact(m, "SERVER: RESIZE 100x40") == 1
            and h.exact(m, "SERVER: RESIZE 120x50") == 1)
    h.check("resize: ...and no resize hook for the channel without a pty",
            h.lines(m, r"SERVER: RESIZE .*") == 2)


def _before_start(h: Hostile) -> None:
    """Inside the window-0 gap between the confirmation and the shell: 7 x
    32 KB (229,376 bytes, past the 10% grace of 209,715) and a command line.
    sshd ignores data on a channel that has not started and does not count
    it, so none of it reaches the data hook, none of it is fatal, and the
    shell then answers only what is sent after it."""
    m = h.log.mark()
    rc, t = h.srv.login("before-start", f"send:90:{h.open},expect:91,pour:229376:32768,"
                        f"send:94:{chan_data('echo early' + chr(13))},send:98:{h.shell},"
                        f"expect:99,expect:93,send:94:{chan_data('echo ok' + chr(13))},"
                        f"expectdata:13")
    h.check("before-start: 224 KB before the start is not fatal; the session answers only later "
            "input",
            channel_transcript(rc, 0, t, [OPENED, got91(t),
                                          "peer: poured 229376 in 7 packets seqs=3..9",
                                          "peer: sent 94 seq=10", "peer: sent 98 seq=11",
                                          "peer: got 99", WIN2M, "peer: sent 94 seq=12",
                                          'peer: data out "echo ok\\r\\nok\\r\\n"']))
    h.settle(m, 1, "before-start")
    h.check("before-start: the data hook never saw the early data",
            h.lines(m, r"SERVER: DATA-BEFORE-START [0-9]+") == 0)


def _pipelined_exec(h: Hostile) -> None:
    """One write carries data "z", exec "cat" and data "y": "z" is BEFORE the
    start (discarded), "y" right BEHIND it -- delivered after the exec hook
    returned, as sshd counts it against the window it has just set. So the
    peer reads the reply, the window, then "y" (output never leaves ahead of
    the reply), then, for a later write of "a","b","c", "abc"; and "z"
    never."""
    m = h.log.mark()
    d = chan_data
    rc, t = h.srv.login("pipelined-exec",
                        f"send:90:{h.open},expect:91,batch:94:{d('z')}+98:{exec_req('cat')}"
                        f"+94:{d('y')},expect:99,expect:93,expectdata:1,batch:94:{d('a')}"
                        f"+94:{d('b')}+94:{d('c')},expectdata:3,send:96:{RCPT},expect:98,"
                        f"expect:96,expect:97,send:97:{RCPT}")
    h.check('pipelined-exec: the reply, the window, "y", "abc" -- never "z" -- then cat\'s exit',
            channel_transcript(rc, 0, t, [OPENED, got91(t), "peer: sent batch 94+98+94 seqs=3..5",
                                          "peer: got 99", WIN2M, 'peer: data out "y"',
                                          "peer: sent batch 94+94+94 seqs=6..8",
                                          'peer: data out "abc"', "peer: sent 96 seq=9", EXIT0,
                                          "peer: got 96", "peer: got 97",
                                          "peer: sent 97 seq=10"]))
    h.settle(m, 1, "pipelined-exec")
    h.check('pipelined-exec: the data hook never saw the pre-start "z"',
            h.lines(m, r"SERVER: DATA-BEFORE-START [0-9]+") == 0)


def _after_eof(h: Hostile) -> None:
    """THE CONTROL first: extended data BEFORE the EOF is counted and
    discarded and the connection stays up -- so what ends it later is the EOF
    rule, not extended data as such. After the peer's EOF, plain data is
    counted and discarded (the two keepalives come back with nothing ahead
    of them -- the second after the loop has run any flush the first could
    have raced) and extended data ends the connection, both as sshd does."""
    m = h.log.mark()
    ext = peer_tool("chan-data-hex", "--recipient", "@", "--text", "x", "--stream", "err")
    rc, t = h.srv.login("after-eof", f"send:90:{h.open},expect:91,send:98:{h.shell},expect:99,"
                        f"expect:93,send:95:{ext},{KEEP},send:94:{chan_data('echo a' + chr(13))},"
                        f"expectdata:11,send:96:{RCPT},send:94:{chan_data('echo b' + chr(13))},"
                        f"{KEEP},{KEEP},send:95:{ext},expect:82")
    h.check("after-eof: extended data before EOF is harmless; after EOF data draws nothing and "
            "extended data ends it",
            channel_transcript(rc, 4, t, [OPENED, got91(t), "peer: sent 98 seq=3", "peer: got 99",
                                          WIN2M, "peer: sent 95 seq=4", "peer: sent 80 seq=5",
                                          "peer: got 82", "peer: sent 94 seq=6",
                                          'peer: data out "echo a\\r\\na\\r\\n"',
                                          "peer: sent 96 seq=7", "peer: sent 94 seq=8",
                                          "peer: sent 80 seq=9", "peer: got 82",
                                          "peer: sent 80 seq=10", "peer: got 82",
                                          "peer: sent 95 seq=11", "peer: closed"]))
    why = "channel: extended data past the window or EOF"
    h.wait_disc(m, why, 10)
    h.settle(m, 1, "after-eof")
    h.check("after-eof: the eof hook ran once, and no data hook after it",
            h.exact(m, "SERVER: EOF") == 1
            and h.lines(m, r"SERVER: DATA-AFTER-EOF [0-9]+") == 0)
    h.check("after-eof: the guest ended it for the extended data", h.disc(m, why) == 1)


def _oversize_packet(h: Hostile) -> None:
    """One data packet of 32 KB + 1 -- past the 32 KB maximum packet the
    server confirmed -- is dropped, as sshd drops it: not delivered (the sink
    counts exactly what follows) and not counted: the adjusts come every
    fourth 32 KB packet of what follows, for 128 KB each -- eight of them,
    and nothing for the last byte."""
    m = h.log.mark()
    rc, t = h.srv.login("oversize-packet", f"send:90:{h.open},expect:91,send:98:{exec_req('sink')},"
                        f"expect:99,expect:93,pour:32769:32769,pour:1048577:32768,"
                        f"{rep(8, 'expect:93')},send:96:{RCPT},expectdata:{sink_len(1048577)},"
                        f"expect:98,expect:96,expect:97,send:97:{RCPT}")
    h.check("oversize-packet: dropped uncounted and undelivered; the channel carries on",
            channel_transcript(rc, 0, t, [OPENED, got91(t), "peer: sent 98 seq=3", "peer: got 99",
                                          WIN2M, "peer: poured 32769 in 1 packets seqs=4..4",
                                          "peer: poured 1048577 in 33 packets seqs=5..37",
                                          *[ADJ128] * 8, "peer: sent 96 seq=38",
                                          sink_line(1048577), EXIT0, "peer: got 96",
                                          "peer: got 97", "peer: sent 97 seq=39"]))
    h.settle(m, 1, "oversize-packet")


def _adjust_past_three_packets(h: Hostile) -> None:
    """The window is re-opened once it has fallen MORE than three maximum
    packets below its size (OpenSSH's channel_check_window): exactly 98,304
    bytes draws nothing (the keepalive's 82 is next), one byte more draws one
    adjust for exactly 98,305 -- what was consumed -- and nothing after it."""
    m = h.log.mark()
    rc, t = h.srv.login("adjust-past-three-packets",
                        f"send:90:{h.open},expect:91,send:98:{exec_req('sink')},expect:99,"
                        f"expect:93,pour:98304:32768,{KEEP},pour:1:32768,expect:93,{KEEP},"
                        f"send:96:{RCPT},expectdata:{sink_len(98305)},expect:98,expect:96,"
                        f"expect:97,send:97:{RCPT}")
    h.check("adjust-past-three-packets: none at exactly 96 KB, one for exactly 96 KB + 1 past it",
            channel_transcript(rc, 0, t, [OPENED, got91(t), "peer: sent 98 seq=3", "peer: got 99",
                                          WIN2M, "peer: poured 98304 in 3 packets seqs=4..6",
                                          "peer: sent 80 seq=7", "peer: got 82",
                                          "peer: poured 1 in 1 packets seqs=8..8",
                                          "peer: got 93 bytes=98305", "peer: sent 80 seq=9",
                                          "peer: got 82", "peer: sent 96 seq=10",
                                          sink_line(98305), EXIT0, "peer: got 96", "peer: got 97",
                                          "peer: sent 97 seq=11"]))
    h.settle(m, 1, "adjust-past-three-packets")


def _adjust_oom(h: Hostile) -> None:
    """The ON_ARRIVAL adjust is built and sent inline as the packet that
    makes it due is parsed. 98,303 bytes go first (no adjust). Then ONE write
    carries two 1-byte packets: the first takes the window to exactly 98,304
    below its size, and the fixture's `adjoom 98304` -- inside that packet's
    data hook -- rigs the second allocation from then on to fail. The second
    packet takes one allocation to decrypt and then makes an adjust of
    98,305 due whose message cannot be built. That ends the connection: the
    peer reads no adjust, only the close. The allocator's own DEBUG line
    names the failed allocation (an AxlString's) and the server's line says
    the adjust was not sent, so the failure is the one under test. The
    control is adjust-past-three-packets: the same bytes, one adjust."""
    m = h.log.mark()
    rc, t = h.srv.login("adjust-oom", f"send:90:{h.open},expect:91,"
                        f"send:98:{exec_req('adjoom 98304')},expect:99,expect:93,"
                        f"pour:98303:32768,hold:1,pour:2:1,expect:93")
    h.check("adjust-oom: the adjust that cannot be built ends the connection, no adjust sent",
            channel_transcript(rc, 4, t, [OPENED, got91(t), "peer: sent 98 seq=3", "peer: got 99",
                                          WIN2M, "peer: poured 98303 in 3 packets seqs=4..6",
                                          "peer: poured 2 in 2 packets seqs=7..8",
                                          "peer: closed"]))
    h.settle(m, 1, "adjust-oom")
    since = h.log.since(m)
    line = re.compile(r"ssh:chan_on_data:[0-9]+: chan [0-9]+: WINDOW_ADJUST of 98305 not sent; "
                      r"failing the connection$")
    oom = re.compile(r"mem:[a-z_]+:[0-9]+: axl_malloc\([0-9]+\) injected OOM at "
                     r"src/data/axl-string\.c:[0-9]+$")
    n_line = sum(1 for ln in since if line.search(ln))
    n_oom = sum(1 for ln in since if oom.search(ln))
    h.check("adjust-oom: the rigged allocation was the adjust's -- an AxlString's, and the "
            "adjust's own failure line, once each", (n_line, n_oom) == (1, 1),
            f"failure lines {n_line}, AxlString OOM lines {n_oom}")
    h.check("adjust-oom: armed once, the close hook ran once, the connection failed as a protocol "
            "error",
            h.exact(m, "SERVER: ADJOOM armed") == 1 and h.lines(m, CLOSE_RE) == 1
            and h.disc(m, "protocol error") == 1)


def _window_violation(h: Hostile) -> None:
    """"2 MB + 10% + 1 sent without waiting for an adjust ends the
    connection" CANNOT HAPPEN against this server, and this pins why. On an
    ON_ARRIVAL channel the server re-opens the window as data arrives --
    every fourth 32 KB packet -- so what the peer may send always stays
    nearly 2 MB ahead of what it has sent; sshd judges the same way. The
    grace check stays (what a server whose adjust lagged would need), and the
    unit test pins it in the pure table (AxlTestSsh "chan in: one byte beyond
    the grace is AXL_ERR"); this suite cannot.

    So: 2,306,868 bytes in 32 KB packets, blind. Every byte arrives (the
    sink's count and SHA-256), the connection stays up, and the server
    granted exactly seventeen adjusts of 131,072 -- none for the last three
    packets."""
    m = h.log.mark()
    wv = 2306868
    rc, t = h.srv.login("window-violation", f"send:90:{h.open},expect:91,"
                        f"send:98:{exec_req('sink')},expect:99,expect:93,pour:{wv}:32768,"
                        f"{rep(17, 'expect:93')},{KEEP},send:96:{RCPT},"
                        f"expectdata:{sink_len(wv)},expect:98,expect:96,expect:97,"
                        f"send:97:{RCPT}")
    h.check("window-violation: 2 MB + 10% + 1 blind is inside the granted window: all of it, "
            "seventeen adjusts",
            channel_transcript(rc, 0, t, [OPENED, got91(t), "peer: sent 98 seq=3", "peer: got 99",
                                          WIN2M, f"peer: poured {wv} in 71 packets seqs=4..74",
                                          *[ADJ128] * 17, "peer: sent 80 seq=75", "peer: got 82",
                                          "peer: sent 96 seq=76", sink_line(wv), EXIT0,
                                          "peer: got 96", "peer: got 97",
                                          "peer: sent 97 seq=77"]))
    h.settle(m, 1, "window-violation")


def _zero_window(h: Hostile, guest: Guest) -> None:
    """A reader that reads nothing: the peer opens with window 0 (and a 16 KB
    maximum packet, so a server that ignored it is caught by the peer's own
    check). `flood 300000` queues 4 KB writes until the per-channel limit
    refuses one: after the 14-byte echo of the command line, 63 writes
    (258,048 bytes) fit under 262,144 and the 64th does not. For 6 s NOTHING
    may move -- no data, no writable, and no busy loop (the guest's CPU,
    sampled at 10 Hz for 2 s while the peer holds 6 s). Then a 1 MB adjust:
    every byte, in order, and the writable fires ONCE.

    A flush that merely re-defers itself does NOT spin -- the loop drains
    deferred work once per 10 ms poll tick -- and stays at idle level."""
    pid = guest.qemu_pid
    base = cpu_mcores(pid, 2)
    m = h.log.mark()
    box: list[tuple[int, str] | BaseException] = []
    script = (f"send:90:{h.open_z},expect:91,send:98:{h.shell},expect:99,expect:93,"
              f"send:94:{chan_data('flood 300000' + chr(13))},hold:6,send:93:{h.adjust_1m},"
              f"expectsum:300014,send:97:{RCPT},expect:97")

    def peer() -> None:
        try:
            box.append(h.srv.login("zero-window", script))
        except BaseException as e:  # noqa: BLE001 -- boxed, reported below, never lost
            box.append(e)
    th = threading.Thread(target=peer, name="zero-window-peer", daemon=True)
    th.start()
    busy = h.log.wait_since(m, 1, 15, r"SERVER: BUSY [0-9]+")
    time.sleep(0.2)
    writable_pre = h.exact(m, "SERVER: WRITABLE")
    hold = cpu_mcores(pid, 2)
    writable_post = h.exact(m, "SERVER: WRITABLE")
    # The window the two samples bracket must END before the peer's adjust
    # leaves (its hold is 6 s, the samples ~3 s in): the adjust's line not
    # yet in the transcript proves it, rather than a timing argument.
    log = h.srv.tmp / "ssh-peer-zero-window.log"
    adjust_sent = (log.read_text(errors="replace") if log.is_file() else "").count("peer: sent 93")
    th.join()
    got = box[0] if box else RuntimeError("the peer thread returned nothing")
    h.check("zero-window PRECONDITION: the peer ran", not isinstance(got, BaseException),
            repr(got))
    rc, t = got if not isinstance(got, BaseException) else (-1, "")
    h.settle(m, 1, "zero-window")
    print(f"  zero-window: guest QEMU CPU, milli-cores avg/max-100ms: idle before {base}, "
          f"during the hold {hold}")
    h.check("zero-window PRECONDITION: the flood was refused while the window was shut", busy)
    h.check("zero-window: refused at exactly 258048 bytes (the per-channel limit), once",
            h.lines(m, r"SERVER: BUSY [0-9]+") == 1 and h.exact(m, "SERVER: BUSY 258048") == 1)
    h.check("zero-window PRECONDITION: the samples ended before the peer's adjust was sent",
            adjust_sent == 0)
    h.check("zero-window: no writable while the peer read nothing (before and after the CPU "
            "sample)", writable_pre == 0 and writable_post == 0)
    h.check("zero-window: after a 1 MB adjust, every byte in order, within the window and 16 KB "
            "packets",
            channel_transcript(rc, 0, t, [OPENED, got91(t), "peer: sent 98 seq=3", "peer: got 99",
                                          WIN2M, "peer: sent 94 seq=4", "peer: sent 93 seq=5",
                                          f"peer: sum out=300014 err=0 sha256="
                                          f"{nsum('x', 300000, 'flood 300000' + chr(13) + chr(10))}",
                                          "peer: sent 97 seq=6", "peer: got 97"]))
    h.check("zero-window: the writable fired exactly once, and the flood finished",
            h.exact(m, "SERVER: WRITABLE") == 1 and h.exact(m, "SERVER: FLOOD-DONE 300000") == 1)
    h.check(f"zero-window: the guest idled during the hold ({hold[0] if hold else 'no sample'} "
            f"milli-cores < {IDLE_MCORES})", hold is not None and hold[0] < IDLE_MCORES)


def _turn_rearm(h: Hostile) -> None:
    """Input the parse gate held is handed back on a resume TURN: the
    receive is re-armed, then the held bytes are parsed. When those bytes
    run a hook that dispatches the loop, the receive the turn just re-armed
    can complete INSIDE that hook and be held again. Leaving, the hook
    queues the connection for another turn; but the parse still on the stack
    beneath it parses the newly held bytes itself, and that consumes the
    queued turn. Something must still re-arm the receive afterwards, or the
    connection never reads again.

    Ordered by the fixture, not by timing: "holdflood" and "holdpause" run
    the loop until the gate has held the peer's next packet (SERVER: HELD).
    "exit 0", sent last, is read only if the receive was re-armed; a server
    that lost the wakeup never reads it, and the peer times out waiting."""
    digest = hashlib.sha256(b"holdflood 300000\r\n" + b"x" * 300000
                            + b"holdpause\r\necho z\r\nz\r\nexit 0\r\n").hexdigest()
    m = h.log.mark()
    cr = chr(13)
    rc, t = h.srv.login("turn-rearm", f"send:90:{h.open_z},expect:91,send:98:{h.shell},expect:99,"
                        f"expect:93,send:94:{chan_data('holdflood 300000' + cr)},hold:1,"
                        f"send:93:{h.adjust_1m},idle:2,send:94:{chan_data('holdpause' + cr)},"
                        f"idle:2,send:94:{chan_data('echo z' + cr)},idle:2,"
                        f"send:94:{chan_data('exit 0' + cr)},expectsum:300048,expect:98,"
                        f"expect:96,expect:97,send:97:{RCPT}")
    h.settle(m, 1, "turn-rearm")
    h.check("turn-rearm PRECONDITION: the flood was refused at the limit, and ONE writable hook "
            "finished it",
            h.exact(m, "SERVER: BUSY 258048") == 1 and h.exact(m, "SERVER: WRITABLE") == 1
            and h.exact(m, "SERVER: FLOOD-DONE 300000") == 1)
    h.check("turn-rearm PRECONDITION: both hooks saw the gate hold a packet received under them",
            h.exact(m, "SERVER: HELD") == 2
            and h.lines(m, r"SERVER: HOLD-WAIT-FAIL -?[0-9]+") == 0)
    h.check("turn-rearm: no hook of the channel ran inside another of its hooks",
            h.exact(m, "SERVER: HOOK-NESTED") == 0)
    h.check("turn-rearm: input sent after the turn's hook is read -- every byte, exit 0, EOF, "
            "CLOSE",
            channel_transcript(rc, 0, t, [OPENED, got91(t), "peer: sent 98 seq=3", "peer: got 99",
                                          WIN2M, "peer: sent 94 seq=4", "peer: sent 93 seq=5",
                                          "peer: sent 94 seq=6", "peer: sent 94 seq=7",
                                          "peer: sent 94 seq=8",
                                          f"peer: sum out=300048 err=0 sha256={digest}", EXIT0,
                                          "peer: got 96", "peer: got 97",
                                          "peer: sent 97 seq=9"]))


def _close_immediate(h: Hostile) -> None:
    """The same shut window and 258,048 queued bytes, then `quit`: the
    application's axl_ssh_channel_close. CLOSE is the next message, none of
    the queued data follows it -- not even once the peer opens a 1 MB window
    on the closed channel (two keepalives: the second after any flush the
    adjust could have scheduled) -- and the close hook runs once, when the
    peer's own CLOSE arrives."""
    m = h.log.mark()
    cr = chr(13)
    rc, t = h.srv.login("close-immediate", f"send:90:{h.open_z},expect:91,send:98:{h.shell},"
                        f"expect:99,expect:93,send:94:{chan_data('flood 300000' + cr)},"
                        f"send:94:{chan_data('quit' + cr)},expect:97,send:93:{h.adjust_1m},"
                        f"{KEEP},{KEEP},send:97:{RCPT}")
    h.check("close-immediate: CLOSE, and none of the queued data, even into an opened window",
            channel_transcript(rc, 0, t, [OPENED, got91(t), "peer: sent 98 seq=3", "peer: got 99",
                                          WIN2M, "peer: sent 94 seq=4", "peer: sent 94 seq=5",
                                          "peer: got 97", "peer: sent 93 seq=6",
                                          "peer: sent 80 seq=7", "peer: got 82",
                                          "peer: sent 80 seq=8", "peer: got 82",
                                          "peer: sent 97 seq=9"]))
    h.settle(m, 1, "close-immediate")
    h.check("close-immediate: the flood was holding 258048 bytes when the close came",
            h.exact(m, "SERVER: BUSY 258048") == 1 and h.exact(m, "SERVER: QUIT 0") == 1)
    h.check("close-immediate: one close hook, no writable, the flood never finished",
            h.lines(m, CLOSE_RE) == 1 and h.exact(m, "SERVER: WRITABLE") == 0
            and h.lines(m, r"SERVER: FLOOD-DONE [0-9]+") == 0)


def _close_race(h: Hostile) -> None:
    """RFC 4254 5.3 lets messages cross a CLOSE. In ONE write the peer sends
    `quit` -- the application closes from its data hook -- and behind it
    more data, a WINDOW_ADJUST, a request asking a reply, and EOF, all of
    which reach the server after its CLOSE. None is answered and none ends
    the connection (the CLOSE is the next message, then two keepalives). The
    peer's CLOSE completes it, and a second channel opened on the same
    connection works."""
    m = h.log.mark()
    cr = chr(13)
    env = chan_req("env", 1, sstr("LANG") + sstr("C"))
    adj = chan_adjust(4096)
    rc, t = h.srv.login("close-race", f"send:90:{h.open},expect:91,send:98:{h.shell},expect:99,"
                        f"expect:93,batch:94:{chan_data('quit' + cr)}"
                        f"+94:{chan_data('echo lost' + cr)}+93:{adj}+98:{env}+96:{RCPT},"
                        f"expect:97,{KEEP},{KEEP},send:97:{RCPT},send:90:{h.open1},expect:91,"
                        f"send:98:{h.shell},expect:99,expect:93,"
                        f"send:94:{chan_data('echo again' + cr)},expectdata:19,"
                        f"send:97:{RCPT},expect:97")
    h.check("close-race: nothing that crossed the CLOSE is answered; a second channel works",
            channel_transcript(rc, 0, t, [OPENED, got91(t), "peer: sent 98 seq=3", "peer: got 99",
                                          WIN2M, "peer: sent batch 94+94+93+98+96 seqs=4..8",
                                          "peer: got 97", "peer: sent 80 seq=9", "peer: got 82",
                                          "peer: sent 80 seq=10", "peer: got 82",
                                          "peer: sent 97 seq=11", "peer: sent 90 seq=12",
                                          got91(t, 2), "peer: sent 98 seq=13", "peer: got 99",
                                          WIN2M, "peer: sent 94 seq=14",
                                          'peer: data out "echo again\\r\\nagain\\r\\n"',
                                          "peer: sent 97 seq=15", "peer: got 97"]))
    h.settle(m, 1, "close-race")
    h.check("close-race: two close hooks, one per channel; no data reached a closed one",
            h.lines(m, CLOSE_RE) == 2
            and h.lines(m, r"SERVER: DATA-(NO-STATE|AFTER-EOF) [0-9]+") == 0
            and h.exact(m, "SERVER: QUIT 0") == 1)
    h.check("close-race: the guest disconnected nobody", h.disc(m, ".*") == 0)


def _unknown_recipient(h: Hostile) -> None:
    """A channel number the server never confirmed: a WINDOW_ADJUST to it is
    ignored (sshd's "Received window adjust for non-open channel"),
    CHANNEL_DATA to it ends the connection (sshd's "referred to nonexistent
    channel"). And the peer's own control: an `@` body before any
    confirmation is refused by the peer, not sent."""
    m = h.log.mark()
    adj = peer_tool("chan-adjust-hex", "--recipient", "999", "--bytes", "1")
    data = peer_tool("chan-data-hex", "--recipient", "999", "--text", "x")
    rc, t = h.srv.login("unknown-recipient", f"send:93:{adj},{KEEP},send:94:{data},expect:82")
    h.check("unknown-recipient: an adjust to channel 999 is ignored, data to it ends the "
            "connection",
            channel_transcript(rc, 4, t, ["peer: sent 93 seq=2", "peer: sent 80 seq=3",
                                          "peer: got 82", "peer: sent 94 seq=4",
                                          "peer: closed"]))
    why = "channel: nonexistent channel"
    h.wait_disc(m, why, 10)
    h.check("unknown-recipient: the guest ended it as a nonexistent channel", h.disc(m, why) == 1)
    rc, t = h.srv.login("unknown-recipient-control", f"send:94:{chan_data('x')}")
    h.check("unknown-recipient CONTROL: the peer refuses an @ body with no channel confirmed "
            "(rc 3)", channel_transcript(rc, 3, t, ["peer: no channel confirmed"]))
    h.settle(m, 2, "unknown-recipient")


def _subsystem(h: Hostile) -> None:
    """The subsystem hook (RFC 4254 6.5). The fixture's first server serves
    only "cat" (copies data back, exits 0 at EOF) and prints SERVER:
    SUBSYSTEM <name> <len> for every call; its second server has no
    subsystem hook."""
    def sub(rest: str) -> str:
        return chan_req("subsystem", 1, rest)
    cr = chr(13)
    any_sub = r"SERVER: SUBSYSTEM .*"

    m = h.log.mark()
    rc, t = h.srv.login("subsys-accept", f"send:90:{h.open},expect:91,send:98:{sub(sstr('cat'))},"
                        f"expect:99,expect:93,send:94:{chan_data('hello')},expectdata:5,"
                        f"send:96:{RCPT},expect:98,expect:96,expect:97,send:97:{RCPT}")
    h.check("subsys-accept: 99, 93 (2 MB), the data copied back, then exit-status 0, EOF, CLOSE",
            channel_transcript(rc, 0, t, [OPENED, got91(t), "peer: sent 98 seq=3", "peer: got 99",
                                          WIN2M, "peer: sent 94 seq=4", 'peer: data out "hello"',
                                          "peer: sent 96 seq=5", EXIT0, "peer: got 96",
                                          "peer: got 97", "peer: sent 97 seq=6"]))
    h.settle(m, 1, "subsys-accept")
    h.check('subsys-accept: the hook saw "cat", 3 bytes, once',
            h.exact(m, "SERVER: SUBSYSTEM cat 3") == 1 and h.lines(m, any_sub) == 1)

    m = h.log.mark()
    rc, t = h.srv.login("subsys-refuse", f"send:90:{h.open},expect:91,"
                        f"send:98:{sub(sstr('nope'))},expect:100,"
                        f"send:98:{sub(u32(4) + '63617400')},expect:99,expect:93,"
                        f"send:94:{chan_data('x')},expectdata:1,send:97:{RCPT},expect:97")
    h.check('subsys-refuse: "nope" draws 100 and starts nothing; "cat\\0" then starts the channel',
            channel_transcript(rc, 0, t, [OPENED, got91(t), "peer: sent 98 seq=3",
                                          "peer: got 100", "peer: sent 98 seq=4", "peer: got 99",
                                          WIN2M, "peer: sent 94 seq=5", 'peer: data out "x"',
                                          "peer: sent 97 seq=6", "peer: got 97"]))
    h.settle(m, 1, "subsys-refuse")
    subs = [ln for ln in h.log.since(m) if re.fullmatch(any_sub, ln)]
    h.check('subsys-refuse: the hook saw "nope" (4) then "cat" (3, the trailing NUL dropped)',
            subs == ["SERVER: SUBSYSTEM nope 4", "SERVER: SUBSYSTEM cat 3"], str(subs))

    m = h.log.mark()
    rc, t = h.srv.login("subsys-after-start", f"send:90:{h.open},expect:91,send:98:{h.shell},"
                        f"expect:99,expect:93,send:98:{sub(sstr('cat'))},expect:100,"
                        f"send:98:{sub(SUB_NUL)},expect:100,"
                        f"send:94:{chan_data('echo ok' + cr)},expectdata:13")
    h.check("subsys-after-start: subsystem, well-formed or not, draws 100; echo answers",
            channel_transcript(rc, 0, t, [OPENED, got91(t), "peer: sent 98 seq=3", "peer: got 99",
                                          WIN2M, "peer: sent 98 seq=4", "peer: got 100",
                                          "peer: sent 98 seq=5", "peer: got 100",
                                          "peer: sent 94 seq=6",
                                          'peer: data out "echo ok\\r\\nok\\r\\n"']))
    h.settle(m, 1, "subsys-after-start")
    h.check("subsys-after-start: the hook never ran", h.lines(m, any_sub) == 0)

    m = h.log.mark()
    rc, t = h.srv.login("subsys-malformed-nul", f"send:90:{h.open},expect:91,"
                        f"send:98:{sub(SUB_NUL)},expect:99")
    h.check("subsys-malformed: a NUL inside the name ends the connection",
            channel_transcript(rc, 4, t, [OPENED, got91(t), "peer: sent 98 seq=3",
                                          "peer: closed"]))
    rc, t = h.srv.login("subsys-malformed-tail", f"send:90:{h.open},expect:91,"
                        f"send:98:{sub(sstr('cat') + '00')},expect:99")
    h.check("subsys-malformed: a byte after the name ends the connection",
            channel_transcript(rc, 4, t, [OPENED, got91(t), "peer: sent 98 seq=3",
                                          "peer: closed"]))
    h.settle(m, 2, "subsys-malformed")
    h.check("subsys-malformed: the hook never ran", h.lines(m, any_sub) == 0)

    m = h.log.mark()
    rc, t = h.srv.login("subsys-no-hook", f"send:90:{h.open},expect:91,"
                        f"send:98:{sub(sstr('cat'))},expect:100,send:98:{sub(SUB_NUL)},"
                        f"expect:100,send:98:{h.shell},expect:99,expect:93,"
                        f"send:94:{chan_data('echo ok' + cr)},expectdata:13",
                        port=h.srv.fwd[GUEST_PORT_B])
    h.check("subsys-no-hook: refused unparsed, malformed or not; the channel then starts a shell",
            channel_transcript(rc, 0, t, [OPENED, got91(t), "peer: sent 98 seq=3",
                                          "peer: got 100", "peer: sent 98 seq=4", "peer: got 100",
                                          "peer: sent 98 seq=5", "peer: got 99", WIN2M,
                                          "peer: sent 94 seq=6",
                                          'peer: data out "echo ok\\r\\nok\\r\\n"']))
    h.settle(m, 1, "subsys-no-hook")
    h.check("subsys-no-hook: no hook ran", h.lines(m, any_sub) == 0)

