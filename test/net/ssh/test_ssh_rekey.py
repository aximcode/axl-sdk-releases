"""AxlSsh key re-exchange in an authenticated session, driven by a real
ssh(1): the client starting it (`-o RekeyLimit=32K`), the server starting it
(rekeylimit=65536, the fixture's axl_ssh_server_set_rekey_limit), output,
input and an interactive shell flowing across every exchange byte-exact,
and a KEXINIT before authentication still ending the connection.

The guest runs ssh-server-selftest.efi with `channels=1` (the fixture shell)
and `sshloglevel=debug`, because every rekey line the server writes is
DEBUG -- sshd logs rekeying at debug level only.

ONE SERVER, rekeylimit=65536 for the whole boot. The client scenarios set
RekeyLimit=32K, half of it, so the CLIENT's count crosses first and starts
each of their exchanges ("rekey: started by the peer"); the server scenarios
set none, so ssh(1)'s own limit (1 GiB) is never reached and every exchange
there is the server's ("rekey: started by us").

Scenarios, in run order on one boot:
  client-rekey-interactive
                   `ssh -tt -o RekeyLimit=32K` into the line shell, 24000
                   `echo N` lines in eight chunks, every echo read back
                   byte-exact, `exit 7`
  alloc-across-rekey
                   the same shell: the allocator's live blocks and bytes (the
                   shell's `mem`) at a quiet point -- no exchange open --
                   after the first rekeys and again after several more,
                   across a window that did not grow the held storage --
                   equal, so an exchange allocates nothing it keeps
  client-rekey-bulk
                   `ssh -o RekeyLimit=32K host 'stream 1048576'`: 1 MiB of a
                   non-periodic pattern, exact, rc 0
  server-rekey     `ssh host 'stream 3145728'`: exchanges the SERVER started,
                   each on time by its path's rule, the first holding its
                   packet, output exact, rc 0; at least four when ssh(1)
                   turned each around in time (else UNJUDGED)
  server-rekey-stdin
                   `ssh host cat` with 192 KB in: echoed exact, every
                   exchange on time by its path's rule and completed
  auth-rekey-refused
                   ssh-peer.py sends KEXINIT after key exchange and before
                   USERAUTH_REQUEST: the server ends the connection
                   (deviation 1, spec section 12a.7)

THE AUDITS (axltest.ssh_rekey) judge the server's own rekey lines at ANY
rate: each start against its path's rule, every send-path start holding the
packet that started it, no peer NEWKEYS waiting on this side, no transmit
queue past what the flush and the exchange can put there, and every input
pause from an exchange's held flush. How MANY exchanges a stream starts is
the peer's rate, not a property: those counts are judged only when every
exchange in their range turned around in time (rekey_late_turnaround), and
otherwise UNJUDGED -- a skip, never a pass.

Every ssh(1) string pinned below was MEASURED from a real transcript
(OpenSSH 9.9p1), not assumed.

Ported from test-ssh-rekey-qemu.sh.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from axltest import Guest
from axltest.ssh_rekey import (DBG, DONE_TAIL, HELD_TAIL, OURS_TAIL, PEER_TAIL, SEND_TAIL,
                               client_rekeys, rekey_exchange_audit, rekey_late_turnaround,
                               rekey_paths_audit, stream_pattern, tx_pause_audit, tx_pause_seen)
from axltest.ssh_selftest import SelftestServer, transcript_is

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.builds("ssh-server-selftest", "tools")]

# Seconds each scenario may take, summed into the fixture's deadline.
# Measured 2026-10-09, standalone: interactive 5, alloc 3, bulk 2,
# server-rekey 1, stdin 1, auth 0 on aa64 (TCG), and the same to within a
# second on x64 -- the scenarios are bound by ssh(1) and the fixed waits.
# Two are sized from their WORST PASSING path (2026-11-14, aa64):
# alloc-across-rekey (up to ALLOC_WINDOWS extra windows and one retake per
# reading, ~35 s at worst) and server-rekey (3 MiB: 16 s with six busy loops
# on its three CPUs).
BUDGETS = {"client-rekey-interactive": 15, "alloc-across-rekey": 55, "client-rekey-bulk": 8,
           "server-rekey": 30, "server-rekey-stdin": 6, "auth-rekey-refused": 4}
GRACE_SEC = 60
REKEY_LIMIT = 65536

DONE_RE = DBG + DONE_TAIL
PEER_RE = DBG + PEER_TAIL
OURS_RE = DBG + OURS_TAIL
SEND_RE = DBG + SEND_TAIL
START_RE = f"{PEER_RE}|{OURS_RE}"
HELD_RE = DBG + HELD_TAIL
GREW_RE = DBG + r"rekey: held storage grew to [0-9]+ bytes"
CLOSE_RE = r"SERVER: CHANNEL-CLOSE ud=[0-9]+"
MEM_RE = r"SERVER: MEM [0-9]+ [0-9]+"
REFUSED_RE = DBG + "disconnect: key re-exchange before authentication"

# The server's packet ceiling (AXL_SSH_PACKET_MAX): the most one packet adds
# to a count; ssh(1) caps channel data at 32768.
PACKET_MAX = 35000
# axl-ssh-server.c's TXQ_LOW: the channel flush packetizes only below it,
# and a paused input resumes under it.
TXQ_LOW = 65536
# THE TURNAROUND WITNESS (axltest.ssh_rekey.rekey_late_turnaround): late
# when A > T_OUT. ADJ_SLACK covers three flushes' WINDOW_ADJUSTs and an
# idle tick's keepalive; three flushes can land before a ready receive is
# dispatched (the loop's rotor wrap). Below T_OUT, with SLOW 0, every key
# carries at most T_OUT + 2 x PACKET_MAX = 635800 before the next exchange
# starts, so a stream of S bytes starts at least ceil(S / 635800) - 1.
LATE_X = 4
ADJ_SLACK = 2048
T_OUT = LATE_X * REKEY_LIMIT + 3 * (TXQ_LOW + PACKET_MAX) + ADJ_SLACK
LATE_WHY = (f"the peer turned an exchange around late (A over {T_OUT} bytes out, or its "
            f"NEWKEYS parsed late under backpressure)")
# server-rekey's 3 MiB starts at least ceil(3145728 / 635800) - 1 = 4; each
# of alloc-across-rekey's 2 MiB floods at least 3.
SR_STREAM_BYTES = 3145728
FLOOD_BYTES = 2097152
# alloc-across-rekey compares across a window that did not grow the held
# storage; at most this many measured windows (drive_alloc).
ALLOC_WINDOWS = 2


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def shell_in(lo: int, hi: int) -> bytes:
    """The line shell's input for lines @lo..@hi: `echo N` and CR each."""
    return "".join(f"echo {i}\r" for i in range(lo, hi + 1)).encode()


def shell_out(lo: int, hi: int) -> bytes:
    """The exact output for that input: the echo of the line, CRLF, then N
    and CRLF."""
    return "".join(f"echo {i}\r\n{i}\r\n" for i in range(lo, hi + 1)).encode()


def wait_size(path: Path, size: int, timeout: float) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if path.is_file() and path.stat().st_size >= size:
            return True
        time.sleep(0.1)
    return False


class Rekey:
    """One boot's scenario helpers, over the fixture's log."""

    def __init__(self, srv: SelftestServer) -> None:
        self.srv, self.check, self.log = srv, srv.check, srv.guest_log()

    def lines(self, m: int, lo: int | None = None, hi: int | None = None) -> list[str]:
        """The log after mark @m; lines @lo..@hi of it (1-based, inclusive,
        as sed -n LO,HIp) when given."""
        got = self.log.since(m)
        return got[(lo or 1) - 1:hi] if lo is not None or hi is not None else got

    def count(self, m: int, regex: str, lo: int | None = None, hi: int | None = None) -> int:
        rx = re.compile(regex)
        return sum(1 for ln in self.lines(m, lo, hi) if rx.fullmatch(ln))

    def wait_close(self, m: int) -> None:
        self.log.wait_since(m, 1, 15, CLOSE_RE)

    def open_at(self, m: int, at: int) -> bool:
        """Was a key exchange open at line @at after @m -- is the last rekey
        start-or-complete line before it a start? A reading taken there holds
        what the exchange holds until it ends."""
        start, done = re.compile(START_RE), re.compile(DONE_RE)
        last = [ln for ln in self.lines(m, 1, at) if start.fullmatch(ln) or done.fullmatch(ln)]
        return bool(last) and start.fullmatch(last[-1]) is not None

    def audit_paths(self, name: str, m: int, lo: int | None = None,
                    hi: int | None = None) -> None:
        """rekey_paths_audit's faults as checks, judged at any rate, plus the
        pause audit -- each holding its matched-line counts equal to the
        shared patterns', so a reshaped line cannot read as nothing wrong."""
        check, sl = self.check, self.lines(m, lo, hi)
        a = rekey_paths_audit(sl, REKEY_LIMIT, PACKET_MAX, TXQ_LOW, ADJ_SLACK)
        n_o, n_h, n_d = (self.count(m, OURS_RE, lo, hi), self.count(m, HELD_RE, lo, hi),
                         self.count(m, DONE_RE, lo, hi))
        check(f"{name}: the path audit matched every start, held flush and completion "
              f"({a.ours}/{a.held}/{a.done} against {n_o}/{n_h}/{n_d})",
              (a.ours, a.held, a.done) == (n_o, n_h, n_d))
        check(f"{name}: each start came once a count was over the limit, within one packet of "
              f"when it could, by its path's rule ({a.early} early, {a.late} late)",
              self.count(m, OURS_RE) >= 1 and a.early == 0 and a.late == 0)
        check(f"{name}: every send-path start held the packet that started it "
              f"({a.unheld} did not)", a.unheld == 0)
        check(f"{name}: no peer NEWKEYS waited on this side -- parsed in its receive, within "
              f"one packet, no input held by a hook or the server ({a.slow} did)", a.slow == 0)
        check(f"{name}: no exchange's transmit queue, at our NEWKEYS or after, held more than "
              f"the flush, the exchange and its held output can put there ({a.over} did)",
              a.over == 0)
        p = tx_pause_audit(sl, TXQ_LOW, PACKET_MAX, ADJ_SLACK)
        seen = tx_pause_seen(sl, DBG)
        check(f"{name}: every pause, resume and completion line the pause audit read carried "
              f"its numbers ({p.unparsed} did not)", p.unparsed == 0)
        check(f"{name}: the pause audit matched every pause and resume ({p.pauses}/{p.resumes} "
              f"against {seen[0]}/{seen[1]})", (p.pauses, p.resumes) == seen)
        check(f"{name}: every input pause came from an exchange's held flush and was resumed on "
              f"the send completion that took the queue under TXQ_LOW ({p.bad_pause} pause(s), "
              f"{p.bad_resume} resume(s) not)", p.bad_pause == 0 and p.bad_resume == 0)

    def exchange_audit(self, name: str, m: int) -> tuple[int, int]:
        """rekey_exchange_audit after @m, with a check that it matched every
        start and completion the shared patterns count: (open, tail)."""
        a = rekey_exchange_audit(self.lines(m), REKEY_LIMIT)
        n_s, n_d = self.count(m, START_RE), self.count(m, DONE_RE)
        self.check(f"{name}: the exchange audit matched every start and completion "
                   f"({a.starts}/{a.dones} against {n_s}/{n_d})", (a.starts, a.dones) == (n_s, n_d))
        return a.open, a.tail

    def write_fails(self, m: int) -> int:
        return sum(1 for ln in self.lines(m) if "SERVER: WRITE-FAIL" in ln)


class ShellFeed:
    """The line shell driven through ssh -tt's stdin (the bash drive_shell /
    drive_alloc feeders): each chunk waits for its echo to come back whole
    before the next is written, so the channel's output queue never holds
    more than one chunk's echo (the fixture's shell does not retry an
    AXL_BUSY write). `expect` is the exact transcript the shell must have
    produced; `mem_at` the line number (after @m) of each `mem` reading, or
    "none" / "L open" for one that never came / never found a quiet point."""

    def __init__(self, r: Rekey, out: Path, m: int, send: Callable[[bytes], None]) -> None:
        self.r, self.out, self.m, self.send = r, out, m, send
        self.expect = bytearray()
        self.mem_at: list[str] = []

    def chunk(self, k: int, per: int) -> None:
        lo, hi = (k - 1) * per + 1, k * per
        self.send(shell_in(lo, hi))
        self.expect += shell_out(lo, hi)
        wait_size(self.out, len(self.expect), 60)

    def flood(self, n: int) -> None:
        """The shell's `flood N` (N bytes of 'x' in 4 KB writes, resumed from
        the writable hook): output-driven, so the server's own exchanges
        start on its send path and hold the packet that started them."""
        self.send(f"flood {n}\r".encode())
        self.expect += f"flood {n}\r\n".encode() + b"x" * n
        wait_size(self.out, len(self.expect), 60)

    def mem(self) -> int | None:
        """After a quiet moment, the shell's `mem`; the line number of its
        SERVER: MEM line after the mark, None when it never came."""
        log = self.r.log
        n = log.match_since(self.m, MEM_RE)
        time.sleep(1)
        self.send(b"mem\r")
        self.expect += b"mem\r\n"
        if not log.wait_since(self.m, n + 1, 20, MEM_RE):
            return None
        rx = re.compile(MEM_RE)
        at = [i for i, ln in enumerate(self.r.lines(self.m), 1) if rx.fullmatch(ln)]
        return at[n]

    def quiet_mem(self) -> None:
        """One reading at a QUIET point. A reading that met an open exchange
        is taken again once that exchange completes; one retake suffices (the
        exchange restarted both counts, and a `mem` and its echo are a few
        dozen bytes against REKEY_LIMIT)."""
        done = re.compile(DONE_RE)
        at: int | None = None
        for _ in range(2):
            at = self.mem()
            if at is None:
                self.mem_at.append("none")
                return
            if not self.r.open_at(self.m, at):
                self.mem_at.append(str(at))
                return
            for _ in range(100):
                if any(done.fullmatch(ln) for ln in self.r.lines(self.m, at + 1)):
                    break
                time.sleep(0.2)
        self.mem_at.append(f"{at} open")

    def exit(self) -> None:
        self.send(b"exit 7\r")
        self.expect += b"exit 7\r\n"


def read_log(path: Path) -> str:
    """An ssh -E log, or "" when ssh never made one (its checks then miss,
    rather than the test ending before finish())."""
    return path.read_text(errors="replace") if path.is_file() else ""


def mem_at(r: Rekey, m: int, at: int) -> str:
    """The MEM reading at line @at after @m, as "COUNT BYTES"."""
    return " ".join(r.lines(m, at, at)[0].split(" ")[2:])


@pytest.mark.guest("standard")
@pytest.mark.est(55)
def test_rekey_across_a_real_client(guest: Guest, axl_build: Path, tmp_path: Path) -> None:
    if shutil.which("ssh") is None:
        pytest.fail("needs ssh on the host -- every scenario here is a real session",
                    pytrace=False)
    with SelftestServer(guest, axl_build, tmp_path, budgets=BUDGETS, grace=GRACE_SEC,
                        extra_args=f"channels=1 sshloglevel=debug rekeylimit={REKEY_LIMIT}") \
            as srv:
        srv.boot()
        r = Rekey(srv)
        _client_rekey_interactive(r, tmp_path)
        _alloc_across_rekey(r, tmp_path)
        _client_rekey_bulk(r, tmp_path)
        _server_rekey(r, tmp_path)
        _server_rekey_stdin(r, tmp_path)
        _auth_rekey_refused(r)
        srv.finish()


def _client_rekey_interactive(r: Rekey, tmp: Path) -> None:
    """24000 lines (~250 KB in, ~430 KB out) in eight 3000-line chunks, so
    each chunk crosses the client's 32 KB limit at least once in each
    direction. The whole transcript is compared against the one the shell
    must have produced: a byte lost, repeated or reordered across an
    exchange changes it."""
    check, out = r.check, tmp / "interactive.out"
    m = r.log.mark()
    box: list[ShellFeed] = []

    def feed(send: Callable[[bytes], None]) -> None:
        f = ShellFeed(r, out, m, send)
        box.append(f)
        for k in range(1, 9):
            f.chunk(k, 3000)
            if k in (4, 8):
                f.mem()
        f.exit()
    rc = r.srv.session("interactive", "root", "-tt", "-o", "RekeyLimit=32K", feed=feed,
                       term="xterm", timeout=90)
    r.wait_close(m)
    log = read_log(tmp / "ssh-interactive.log")
    n_client, n_done, n_peer = client_rekeys(log), r.count(m, DONE_RE), r.count(m, PEER_RE)
    print(f"  interactive: ssh sent {n_client} KEXINIT(s) after login; the server completed "
          f"{n_done} exchange(s), {n_peer} started by ssh")
    want = bytes(box[0].expect) if box else b""
    got = out.read_bytes() if out.is_file() else b""
    check("client-rekey-interactive: ssh -tt exits with the shell's status, 7", rc == 7,
          f"exit {rc}")
    check(f"client-rekey-interactive: every echo came back byte-exact (SHA-256 of {len(want)} "
          f"bytes)", bool(want) and sha(got) == sha(want), f"{len(got)} bytes arrived")
    check(f"client-rekey-interactive: ssh started at least 3 exchanges after login ({n_client})",
          n_client >= 3)
    check(f"client-rekey-interactive: the server completed exactly as many as ssh sent "
          f"({n_done})", n_done == n_client)
    check(f"client-rekey-interactive: ...and ssh, not the server, started them ({n_peer})",
          n_peer == n_done)
    check("client-rekey-interactive: no fixture write was refused or failed",
          r.write_fails(m) == 0)


def _alloc_across_rekey(r: Rekey, tmp: Path) -> None:
    """Spec section 12a.4's "no second payload buffer": the allocator's live
    blocks and bytes at a quiet point after the first exchanges, and again
    after several more on the same connection, must be EQUAL.

    The SERVER starts the exchanges between the readings: no client
    RekeyLimit, and a 2 MiB `flood` carries its outbound count over 64 KB
    again and again from the send path, so the held path runs between the
    readings -- required, not assumed.

    WHAT MAKES A READING COMPARABLE is steady state, made real rather than
    assumed (both assumptions failed under load, 2026-11-14): a reading that
    met an open exchange is retaken once it completes (quiet_mem), and a
    window that grew the held storage -- allocated with the connection,
    grown once to the largest run an exchange held -- is followed by another,
    the comparison spanning one that did not. Each is a PRECONDITION, so an
    unmet one says so instead of reading as a leak."""
    check, out = r.check, tmp / "alloc.out"
    m = r.log.mark()
    box: list[ShellFeed] = []
    grew = re.compile(GREW_RE)

    def feed(send: Callable[[bytes], None]) -> None:
        f = ShellFeed(r, out, m, send)
        box.append(f)
        k = 1
        f.chunk(k, 1500)
        k += 1
        f.flood(FLOOD_BYTES)
        f.chunk(k, 1500)
        k += 1
        f.quiet_mem()
        for _ in range(ALLOC_WINDOWS):
            f.flood(FLOOD_BYTES)
            f.chunk(k, 1500)
            f.chunk(k + 1, 1500)
            k += 2
            f.quiet_mem()
            a, b = f.mem_at[-2].split(" ")[0], f.mem_at[-1].split(" ")[0]
            if not (a.isdigit() and b.isdigit()):
                break
            if not any(grew.fullmatch(ln) for ln in r.lines(m, int(a), int(b))):
                break
        f.exit()
    rc = r.srv.session("alloc", "root", "-tt", feed=feed, term="xterm", timeout=90)
    r.wait_close(m)
    ats = box[0].mem_at if box else []
    a_s, a_flag, b_s, b_flag = "none", "", "none", ""
    if len(ats) >= 2:
        a_s, _, a_flag = ats[-2].partition(" ")
        b_s, _, b_flag = ats[-1].partition(" ")
    ok = len(ats) >= 2 and a_s.isdigit() and b_s.isdigit()
    r1 = r2 = "?"
    before = between = n_held = n_grew = 0
    late = ""
    if ok:
        a, b = int(a_s), int(b_s)
        before = r.count(m, DONE_RE, 1, a)
        # Judged on the log itself, not on what quiet_mem recorded.
        if r.open_at(m, a):
            a_flag = "open"
        if r.open_at(m, b):
            b_flag = "open"
        r1, r2 = mem_at(r, m, a), mem_at(r, m, b)
        between = r.count(m, DONE_RE, a, b)
        n_held = r.count(m, HELD_RE, a, b)
        n_grew = r.count(m, GREW_RE, a, b)
        if rekey_late_turnaround(r.lines(m, a, b), T_OUT):
            late = LATE_WHY
    never_quiet = sum(1 for x in ats if x.endswith(" open"))
    print(f"  alloc: mem {r1} then {r2}, {between} exchange(s) between, {n_held} of them "
          f"holding output; {len(ats) - 1} window(s), {never_quiet} reading(s) never quiet")
    check("alloc-across-rekey PRECONDITION: both readings were taken, after at least one "
          "exchange", ok and before >= 1, f"readings {ats}")
    check(f"alloc-across-rekey PRECONDITION: each reading was taken with no key exchange open "
          f"({a_flag or 'quiet'} / {b_flag or 'quiet'})", ok and not a_flag and not b_flag)
    check(f"alloc-across-rekey PRECONDITION: the held storage was at its working size -- it did "
          f"not grow between the readings ({n_grew}), after {len(ats) - 1} of at most "
          f"{ALLOC_WINDOWS} window(s)", ok and n_grew == 0)
    check.judge(late, f"alloc-across-rekey PRECONDITION: at least 3 exchanges completed between "
                f"the readings ({between})", between >= 3)
    n_peer = r.count(m, PEER_RE)
    check(f"alloc-across-rekey PRECONDITION: the server started every exchange ({n_peer} by ssh)",
          n_peer == 0)
    hwhy = ""
    if ok and r.count(m, SEND_RE, int(a_s), int(b_s)) == 0:
        hwhy = "no exchange between the readings started on the send path (send_starts)"
    check.judge(hwhy, f"alloc-across-rekey PRECONDITION: an exchange between the readings held "
                f"output ({n_held})", n_held >= 1)
    r.audit_paths("alloc-across-rekey", m)
    check(f"alloc-across-rekey: live blocks and bytes are equal across them ({r1} / {r2})",
          ok and r1 == r2)
    want = bytes(box[0].expect) if box else b""
    got = out.read_bytes() if out.is_file() else b""
    check("alloc-across-rekey: the shell exited 7 with its transcript exact",
          rc == 7 and bool(want) and sha(got) == sha(want),
          f"exit {rc}, {len(got)} of {len(want)} bytes")


def _client_rekey_bulk(r: Rekey, tmp: Path) -> None:
    check = r.check
    m = r.log.mark()
    rc = r.srv.session("bulk", "root", "-o", "RekeyLimit=32K", cmd="stream 1048576", timeout=90)
    r.wait_close(m)
    n_client = client_rekeys(read_log(tmp / "ssh-bulk.log"))
    n_done = r.count(m, DONE_RE)
    print(f"  bulk: ssh sent {n_client} KEXINIT(s) after login; the server completed {n_done}")
    out = tmp / "bulk.out"
    check("client-rekey-bulk: ssh host 'stream 1048576' exits 0", rc == 0, f"exit {rc}")
    check("client-rekey-bulk: exactly 1 MiB of the pattern arrived (SHA-256)",
          out.is_file() and sha(out.read_bytes()) == sha(stream_pattern(1048576)))
    n_open, n_tail = r.exchange_audit("client-rekey-bulk", m)
    check(f"client-rekey-bulk: the output crossed at least one exchange ({n_done}), as many as "
          f"ssh sent but one started after our CLOSE ({n_client}, {n_tail})",
          n_done >= 1 and n_client == n_done + n_tail)
    check(f"client-rekey-bulk: every exchange started while the channel was open completed "
          f"({n_open} unfinished, {n_tail} after our CLOSE)", n_open == 0 and n_tail <= 1)
    check("client-rekey-bulk: the fixture queued all of it",
          r.log.exact_since(m, "SERVER: STREAM-DONE 1048576") == 1)


def _server_rekey(r: Rekey, tmp: Path) -> None:
    """3 MiB out against the server's 64 KB limit: the SERVER starts its
    exchanges, which ssh(1) answers. Every exchange started while the channel
    was open must complete; one more may start after the server queued its
    CLOSE (the last packet out carries the count over, the client's reply
    meets the read-side check) and go unanswered.

    ssh's stdin is held open and silent, so before ssh has consumed three
    maximum packets (its first WINDOW_ADJUST) it sends nothing, and the first
    crossing, at 64 KB, has only sends after it: one held packet, the hold
    path exercised -- not left to the timing of later starts.

    HOW MANY start rests on the peer's timing (2026-11-14, -j24: 2 started in
    512 KB; delaying ssh's packets 200 ms reproduces it). Below T_OUT, the
    stream starts at least 4, so "at least 4" is judged; above it, UNJUDGED."""
    check = r.check
    # ssh's stdin held open and silent (the bash's `sleep 300 > fifo`): an
    # O_RDWR open of a FIFO does not block on Linux and counts as a writer,
    # so the session's own open returns at once and never sees EOF.
    fifo = tmp / "srv.stdin"
    os.mkfifo(fifo)
    writer = os.open(fifo, os.O_RDWR)
    try:
        m = r.log.mark()
        rc = r.srv.session("srv", "root", cmd=f"stream {SR_STREAM_BYTES}", stdin=fifo,
                           timeout=90)
    finally:
        os.close(writer)
    r.wait_close(m)
    n_ours, n_done = r.count(m, OURS_RE), r.count(m, DONE_RE)
    n_send, n_held = r.count(m, SEND_RE), r.count(m, HELD_RE)
    n_client = client_rekeys(read_log(tmp / "ssh-srv.log"))
    late = LATE_WHY if rekey_late_turnaround(r.lines(m), T_OUT) else ""
    print(f"  server-rekey: the server started {n_ours} ({n_send} on the send path), completed "
          f"{n_done}; ssh answered {n_client}{'; ' + late if late else ''}")
    out = tmp / "srv.out"
    check(f"server-rekey: ssh host 'stream {SR_STREAM_BYTES}' exits 0 with the output exact "
          f"(SHA-256)", rc == 0 and out.is_file()
          and sha(out.read_bytes()) == sha(stream_pattern(SR_STREAM_BYTES)), f"exit {rc}")
    r.audit_paths("server-rekey", m)
    check(f"server-rekey: an exchange started on the send path, held the packet that started it "
          f"and sealed it after our NEWKEYS ({n_send}, {n_held} sealed)",
          n_send >= 1 and n_held >= 1)
    check.judge(late, f"server-rekey: the server started at least 4 exchanges ({n_ours})",
                n_ours >= 4)
    n_open, n_tail = r.exchange_audit("server-rekey", m)
    check(f"server-rekey: every exchange started while the channel was open completed "
          f"({n_open} unfinished)", n_open == 0)
    check(f"server-rekey: at most one, started after our CLOSE, was left unanswered ({n_tail}), "
          f"none started by ssh",
          n_tail <= 1 and n_done == n_ours - n_tail and r.count(m, PEER_RE) == 0)
    # The one started after our CLOSE may be answered too: ssh's KEXINIT for
    # it can cross the close (CI 2026-11-15, under load: started 9,
    # completed 8, ssh answered 9 -- twice), its exchange then never done.
    check(f"server-rekey: ssh answered each completed one with its own KEXINIT, and the "
          f"unanswered tail's at most ({n_client} for {n_done} done, {n_tail} tail)",
          n_done <= n_client <= n_done + n_tail)


def _server_rekey_stdin(r: Rekey, tmp: Path) -> None:
    """192 KB through `cat`, both directions past the 64 KB limit, echoed
    exact. 192 KB rather than 256: the fixture's cat writes each data hook's
    bytes straight back without retrying an AXL_BUSY, and the per-channel
    write limit is 256 KB.

    Judged at any rate: the echo, the path audit and every exchange
    completing. It makes NO count claim: how many start, and whether one
    starts on the inbound count, is the peer's rate. The inbound count's
    start is pinned where it IS deterministic: test_ssh_rekey_hostile.py's
    server-rekey-crossing and rekey-under-backpressure."""
    check = r.check
    data = os.urandom(196608)
    src = tmp / "stdin.in"
    src.write_bytes(data)
    m = r.log.mark()
    rc = r.srv.session("stdin", "root", cmd="cat", stdin=src, timeout=90)
    r.wait_close(m)
    rx = re.compile(OURS_RE)
    starts = [g for ln in r.lines(m) if (g := rx.fullmatch(ln)) is not None]
    n_in = sum(1 for g in starts if int(g["inn"]) > REKEY_LIMIT)
    print(f"  stdin: the server started {len(starts)} exchange(s), {n_in} on the inbound count")
    out = tmp / "stdin.out"
    check("server-rekey-stdin: 196608 bytes through cat came back exact; rc 0",
          rc == 0 and out.is_file() and sha(out.read_bytes()) == sha(data), f"exit {rc}")
    r.audit_paths("server-rekey-stdin", m)
    n_open, n_tail = r.exchange_audit("server-rekey-stdin", m)
    check(f"server-rekey-stdin: every exchange started while the channel was open completed "
          f"({n_open} unfinished)", n_open == 0 and n_tail <= 1)
    check("server-rekey-stdin: no fixture write was refused or failed", r.write_fails(m) == 0)


def _auth_rekey_refused(r: Rekey) -> None:
    """Deviation 1 (spec section 12a.7), unchanged by rekey: a KEXINIT after
    key exchange and before authentication ends the connection. The body is
    never parsed -- the refusal is on the message number -- so one byte
    does."""
    m = r.log.mark()
    rc, text = r.srv.peer("login", "--user", "pwuser", "--password",
                          r.srv.passwords["pwuser"], "--preauth", "send:20:00",
                          name="preauth", timeout=30)
    r.log.wait_since(m, 1, 10, REFUSED_RE)
    r.check("auth-rekey-refused: the peer is cut off, never authenticated (rc 4)",
            transcript_is(rc, 4, text, ["peer: sent 20 seq=0", "peer: closed"]))
    r.check("auth-rekey-refused: the guest names the refusal", r.count(m, REFUSED_RE) == 1)

