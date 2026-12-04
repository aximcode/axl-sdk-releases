"""The server-wide write total, the fair-share floor and the cross-connection
writable wake of AxlSsh session channels, inside a real server: two
connections driven by ssh-peer.py.

The unit tests pin the write table's arithmetic (AxlTestSsh "chan budget"
groups); what only a running server can show is the WIRING -- that bytes
leaving one connection reach a channel on ANOTHER connection that a refusal
on the total left waiting. At the shipped 4 MB total no output reaches the
total, so this boot runs `writelimit=98304,131072`: a 96 KB per-channel
limit, a 128 KB total, and so a floor of 131072 / 160 = 819 bytes. It cannot
share a boot with the channel-hostile suite, whose zero-window scenario pins
the SHIPPED 256 KB per-channel limit.

total-and-floor: connection A opens two channels with window 0 -- nothing it
is sent can leave -- and runs exec "blob" on each, ONE write apiece: X holds
32,768 and Y 98,304 (Y's whole per-channel limit), together the total
exactly. Connection B then, while A holds it all:
  B2  exec "blob 819": the floor. Past the total, so only the floor admits
      it -- and it does: accepted, and its bytes arrive.
  B1  exec "blob 16384": past the floor, onto a full total: refused on the
      TOTAL with B1's own queue empty, so only the total easing can release
      it. Nothing B does can ease it.
Then A's peer adjusts Y's window by 1 MB: Y's bytes leave, the total falls to
X's 32,768, and B1 -- on ANOTHER connection -- must get exactly one
writable, retry, and deliver all 16,384 bytes.

WHAT MAKES THE WAKE CROSS-CONNECTION. A's peer holds Y open for 4 s after
reading its CLOSE. The peer's CLOSE retires Y's slot and that path also
re-examines every connection, so a server that only woke channels of the
connection whose bytes left would still wake B1 -- late, at A's CLOSE. B1's
WRITABLE arriving before A sent that CLOSE is what tells the two apart.

Ported from test-ssh-channel-budget-qemu.sh (and lib/ssh-channel-lib.sh).
"""
from __future__ import annotations

import re
import shutil
import time
from pathlib import Path

import pytest

from axltest import Guest
from axltest.ssh import Peer
from axltest.ssh_channel import EXIT0, GOT91, OPENED, RCPT
from axltest.ssh_selftest import (SelftestServer, chan_adjust, chan_open, exec_req, nsum,
                                  transcript_is)

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.builds("ssh-server-selftest", "tools")]

PEER_WAIT_S = 90            # the bash peer's own `timeout 90`


def has_count(p: Peer, fixed: str) -> int:
    """grep -c: the peer's lines that contain @fixed."""
    return sum(1 for ln in p.lines() if fixed in ln)


def nth(p: Peer, regex: str, n: int) -> str:
    """The peer's @n-th line (from 0) that @regex matches whole, or ""."""
    hits = [ln for ln in p.lines() if re.fullmatch(regex, ln)]
    return hits[n] if len(hits) > n else ""


@pytest.mark.guest("standard")
@pytest.mark.est(40)
def test_the_write_total_floor_and_cross_connection_wake(guest: Guest, axl_build: Path,
                                                         tmp_path: Path) -> None:
    missing = [t for t in ("ssh", "ssh-keygen") if shutil.which(t) is None]
    if missing:
        pytest.fail(f"needs {', '.join(missing)} on the host", pytrace=False)
    # total-and-floor is mostly its own fixed waits: A's 8 s hold before its
    # adjust and 4 s after its CLOSE arrives, plus four logins of pure-Python
    # crypto.
    with SelftestServer(guest, axl_build, tmp_path, budgets={"total-and-floor": 40}, grace=60,
                        extra_args="channels=1 sshloglevel=debug writelimit=98304,131072") as srv:
        srv.boot()
        check, log = srv.check, srv.guest_log()
        opn, opn1 = chan_open(), chan_open(sender=1)
        opn_z = chan_open(window=0, maxpkt=16384)
        opn_z1 = chan_open(sender=1, window=0, maxpkt=16384)
        adj = chan_adjust(1048576)
        m = log.mark()
        with srv.peer_bg("budget-a", f"send:90:{opn_z},expect:91,send:98:{exec_req('blob 32768')},"
                         f"expect:99,expect:93,send:90:{opn_z1},expect:91,"
                         f"send:98:{exec_req('blob 98304')},expect:99,expect:93,hold:8,"
                         f"send:93:{adj},expectsum:98304,expect:98,expect:96,expect:97,hold:4,"
                         f"send:97:{RCPT}") as a:
            check("total-and-floor PRECONDITION: A's two blobs (32768 + 98304) were queued -- the "
                  "total, exactly", log.wait_since(m, 2, 20, r"SERVER: BLOB-DONE (32768|98304)"))
            mb = log.mark()
            with srv.peer_bg("budget-b", f"send:90:{opn},expect:91,send:98:{exec_req('blob 819')},"
                             f"expect:99,expect:93,expectsum:819,expect:98,expect:96,expect:97,"
                             f"send:97:{RCPT},send:90:{opn1},expect:91,"
                             f"send:98:{exec_req('blob 16384')},expect:99,expect:93,"
                             f"expectsum:16384,expect:98,expect:96,expect:97,"
                             f"send:97:{RCPT}") as b:
                # B2's verdict, read the moment it lands -- with A's adjust not
                # yet sent, so the total was still full when the floor admitted it.
                floor = "none"
                if log.wait_since(mb, 1, 20, r"SERVER: BLOB-(DONE|BUSY) 819"):
                    floor = next(ln for ln in log.since(mb)
                                 if re.fullmatch(r"SERVER: BLOB-(DONE|BUSY) 819", ln)).split()[1]
                adjust_at_floor = has_count(a, "peer: sent 93")
                busy = log.wait_since(mb, 1, 20, r"SERVER: BLOB-BUSY 16384")
                time.sleep(0.5)
                # Sampled while A still holds Y: its adjust not yet in its transcript.
                writable_pre = log.exact_since(m, "SERVER: WRITABLE")
                adjust_sent = has_count(a, "peer: sent 93")
                # The wake, and whether A had answered Y's CLOSE by then.
                woken = log.wait_since(m, 1, 30, r"SERVER: WRITABLE")
                a_closed = has_count(a, "peer: sent 97")
                a_rc, b_rc = a.wait(PEER_WAIT_S), b.wait(PEER_WAIT_S)
        srv.settle(m, 2, "total-and-floor")

        check("total-and-floor PRECONDITION: B1's 16384 was refused while A held the total", busy)
        check("total-and-floor PRECONDITION: the samples were taken before A's adjust was sent",
              adjust_sent == 0, f"{adjust_sent}")
        check("total-and-floor: the floor -- B2's 819 bytes accepted onto a full total (A's adjust "
              "not yet sent)", floor == "BLOB-DONE" and adjust_at_floor == 0,
              f"{floor}, adjust sent {adjust_at_floor}")
        busy_b, busy_all = (log.exact_since(mb, "SERVER: BLOB-BUSY 16384"),
                            log.match_since(m, r"SERVER: BLOB-BUSY [0-9]+"))
        check("total-and-floor: B1 refused once, on the total, and no writable while A held it",
              busy_b == 1 and busy_all == 1 and writable_pre == 0,
              f"B1 busy {busy_b}, all busy {busy_all}, writable before {writable_pre}")
        check("total-and-floor: A's bytes leaving woke B1 on the OTHER connection, before A's "
              "CLOSE",
              woken and a_closed == 0, f"woken {woken}, A's CLOSE sent {a_closed}")
        writable, done = (log.exact_since(m, "SERVER: WRITABLE"),
                          log.exact_since(mb, "SERVER: BLOB-DONE 16384"))
        check("total-and-floor: exactly one writable, and B1's retry was accepted whole",
              writable == 1 and done == 1, f"writable {writable}, B1 done {done}")
        a_text, b_text = "\n".join(a.lines()), "\n".join(b.lines())
        check("total-and-floor: A -- two windowless blobs, then after its adjust all of Y, exit 0, "
              "EOF, CLOSE",
              a_rc is not None and transcript_is(a_rc, 0, a_text, [
                  "peer: authenticated", OPENED, nth(a, GOT91, 0),
                  "peer: sent 98 seq=3", "peer: got 99", "peer: got 93 bytes=2097152",
                  "peer: sent 90 seq=4", nth(a, GOT91, 1),
                  "peer: sent 98 seq=5", "peer: got 99", "peer: got 93 bytes=2097152",
                  "peer: sent 93 seq=6", f"peer: sum out=98304 err=0 sha256={nsum('b', 98304)}",
                  EXIT0, "peer: got 96", "peer: got 97", "peer: sent 97 seq=7"]),
              f"exit {a_rc}")
        check("total-and-floor: B -- the floor blob at once, then the refused blob whole after the "
              "wake",
              b_rc is not None and transcript_is(b_rc, 0, b_text, [
                  "peer: authenticated", OPENED, nth(b, GOT91, 0),
                  "peer: sent 98 seq=3", "peer: got 99", "peer: got 93 bytes=2097152",
                  f"peer: sum out=819 err=0 sha256={nsum('b', 819)}",
                  EXIT0, "peer: got 96", "peer: got 97", "peer: sent 97 seq=4",
                  "peer: sent 90 seq=5", nth(b, GOT91, 1),
                  "peer: sent 98 seq=6", "peer: got 99", "peer: got 93 bytes=2097152",
                  f"peer: sum out=16384 err=0 sha256={nsum('b', 16384)}",
                  EXIT0, "peer: got 96", "peer: got 97", "peer: sent 97 seq=7"]),
              f"exit {b_rc}")

        nested, failed = (log.exact_since(0, "SERVER: HOOK-NESTED"),
                          log.match_since(0, r"SERVER: (WRITE|EXIT)-FAIL -?[0-9]+"))
        check("every scenario: no channel hook nested inside another of its channel's", nested == 0,
              f"{nested}")
        check("every scenario: no fixture write or exit failed", failed == 0, f"{failed}")
        srv.finish()
