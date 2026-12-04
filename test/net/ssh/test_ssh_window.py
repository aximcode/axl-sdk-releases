"""Consume-driven channel windows inside a real server: the fixture's
`hoard` command holds what it reads, reports it consumed in the ways each
scenario names, and the peer (ssh-peer.py, or ssh(1)) sees the
WINDOW_ADJUSTs that follow.

  held-then-consumed   no adjust while 2 MB is held; one for the whole window
                       once the timer reports it consumed
  held-then-arrival    switching back to ON_ARRIVAL releases the held window,
                       then ON_ARRIVAL's own adjusts follow
  split-one-adjust     eight reports in one timer make ONE WINDOW_ADJUST
  overrun-empty        window + grace held, an empty packet, then one byte
                       past the window ends the connection, once
  real-client-blocks   ssh(1) blocks on the held window and resumes: every
                       byte's sink report exact, three timers
  inline-consume       consumed from inside the hook: nothing held at EOF

All six share one boot, as the bash did; each starts from its own mark and
settles its connection before its counts are read.

Ported from test-ssh-window-qemu.sh.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
from pathlib import Path

import pytest

from axltest import Guest
from axltest.ssh_channel import EXIT0, KEEP, OPENED, RCPT, got91, sink_len, sink_line
from axltest.ssh_selftest import SelftestServer, chan_data, chan_open, exec_req, transcript_is

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.builds("ssh-server-selftest", "tools")]

HOARD_LINE = "SERVER: HOARD mode=0 same=0 bad=-4 idle=0,0 nullout=-4 zero=0 one=-4"
TIMER_2M = "SERVER: HOARD-TIMER unconsumed=0,2097152 over=-4 huge=-4 act=0 after=0,0"
EOF_NONE = "SERVER: HOARD-EOF unconsumed=0,0"
DISC_PAST = r"ssh:[a-z_]+:[0-9]+: disconnect: channel: data past the window$"
BUDGETS = {"held-then-consumed": 12, "held-then-arrival": 14, "split-one-adjust": 12,
           "overrun-empty": 14, "real-client-blocks": 20, "inline-consume": 16}


def file_sink(path: Path) -> bytes:
    """The sink report the fixture prints for @path's bytes."""
    data = path.read_bytes()
    return f"\nsink {len(data)} {hashlib.sha256(data).hexdigest()}\n".encode()


@pytest.mark.guest("standard")
@pytest.mark.est(45)
def test_consume_driven_channel_windows(guest: Guest, axl_build: Path, tmp_path: Path) -> None:
    missing = [t for t in ("ssh", "ssh-keygen") if shutil.which(t) is None]
    if missing:
        pytest.fail(f"needs {', '.join(missing)} on the host (real-client-blocks needs a real "
                    f"session)", pytrace=False)
    with SelftestServer(guest, axl_build, tmp_path, budgets=BUDGETS, grace=60,
                        extra_args="channels=1 sshloglevel=debug") as srv:
        srv.boot()
        check, log = srv.check, srv.guest_log()
        opn = chan_open()

        def lines(m: int, line: str) -> int:
            return log.exact_since(m, line)

        # --- held-then-consumed ---
        m = log.mark()
        rc, text = srv.login("held-then-consumed",
                           f"send:90:{opn},expect:91,send:98:{exec_req('hoard 2097152 all')},"
                           f"expect:99,expect:93,pour:2097152:32768,expect:93,send:96:{RCPT},"
                           f"expectdata:{sink_len(2097152)},expect:98,expect:96,expect:97,"
                           f"send:97:{RCPT}")
        check("held-then-consumed: no adjust while held; one for the whole window after the report",
              transcript_is(rc, 0, text, [
                  "peer: authenticated", OPENED, got91(text),
                  "peer: sent 98 seq=3", "peer: got 99", "peer: got 93 bytes=2097152",
                  "peer: poured 2097152 in 64 packets seqs=4..67",
                  "peer: got 93 bytes=2097152", "peer: sent 96 seq=68", sink_line(2097152),
                  EXIT0, "peer: got 96", "peer: got 97", "peer: sent 97 seq=69"]),
              f"exit {rc}")
        srv.settle(m, 1, "held-then-consumed")
        got = (lines(m, HOARD_LINE), lines(m, TIMER_2M),
               log.match_since(m, r"SERVER: HOARD-TIMER .*"), lines(m, EOF_NONE))
        check("held-then-consumed: the hook's window calls, the timer's 2 MB held, nothing at EOF",
              got == (1, 1, 1, 1), f"{got}")

        # --- held-then-arrival ---
        m = log.mark()
        rc, text = srv.login("held-then-arrival",
                           f"send:90:{opn},expect:91,send:98:{exec_req('hoard 2097152 arrival')},"
                           f"expect:99,expect:93,pour:2097152:32768,expect:93,"
                           f"pour:1048577:32768,{','.join(['expect:93'] * 8)},send:96:{RCPT},"
                           f"expectdata:{sink_len(3145729)},expect:98,expect:96,expect:97,"
                           f"send:97:{RCPT}")
        check("held-then-arrival: switching back releases the window; then ON_ARRIVAL's own adjust",
              transcript_is(rc, 0, text, [
                  "peer: authenticated", OPENED, got91(text),
                  "peer: sent 98 seq=3", "peer: got 99", "peer: got 93 bytes=2097152",
                  "peer: poured 2097152 in 64 packets seqs=4..67",
                  "peer: got 93 bytes=2097152",
                  "peer: poured 1048577 in 33 packets seqs=68..100",
                  *["peer: got 93 bytes=131072"] * 8,
                  "peer: sent 96 seq=101", sink_line(3145729),
                  EXIT0, "peer: got 96", "peer: got 97", "peer: sent 97 seq=102"]),
              f"exit {rc}")
        srv.settle(m, 1, "held-then-arrival")
        got = (lines(m, TIMER_2M), lines(m, EOF_NONE))
        check("held-then-arrival: the timer found 2 MB held and left none; none at EOF",
              got == (1, 1), f"{got}")

        # --- split-one-adjust ---
        m = log.mark()
        rc, text = srv.login("split-one-adjust",
                           f"send:90:{opn},expect:91,send:98:{exec_req('hoard 2097152 split')},"
                           f"expect:99,expect:93,pour:2097152:32768,expect:93,send:96:{RCPT},"
                           f"expectdata:{sink_len(2097152)},expect:98,expect:96,expect:97,"
                           f"send:97:{RCPT}")
        check("split-one-adjust: eight reports in one timer, one WINDOW_ADJUST",
              transcript_is(rc, 0, text, [
                  "peer: authenticated", OPENED, got91(text),
                  "peer: sent 98 seq=3", "peer: got 99", "peer: got 93 bytes=2097152",
                  "peer: poured 2097152 in 64 packets seqs=4..67",
                  "peer: got 93 bytes=2097152", "peer: sent 96 seq=68", sink_line(2097152),
                  EXIT0, "peer: got 96", "peer: got 97", "peer: sent 97 seq=69"]),
              f"exit {rc}")
        srv.settle(m, 1, "split-one-adjust")
        check("split-one-adjust: the timer's eight reports all accepted", lines(m, TIMER_2M) == 1,
              f"{lines(m, TIMER_2M)}")

        # --- overrun-empty ---
        m = log.mark()
        empty = chan_data("")
        rc, text = srv.login("overrun-empty",
                           f"send:90:{opn},expect:91,send:98:{exec_req('hoard 0 none')},"
                           f"expect:99,expect:93,pour:2306867:32768,{KEEP},send:94:{empty},"
                           f"{KEEP},pour:1:32768,expect:82")
        check("overrun-empty: window + grace held, an empty packet, then one byte ends it",
              transcript_is(rc, 4, text, [
                  "peer: authenticated", OPENED, got91(text),
                  "peer: sent 98 seq=3", "peer: got 99", "peer: got 93 bytes=2097152",
                  "peer: poured 2306867 in 71 packets seqs=4..74",
                  "peer: sent 80 seq=75", "peer: got 82", "peer: sent 94 seq=76",
                  "peer: sent 80 seq=77", "peer: got 82",
                  "peer: poured 1 in 1 packets seqs=78..78", "peer: closed"]),
              f"exit {rc}")
        srv.settle(m, 1, "overrun-empty")
        disc = sum(1 for ln in log.since(m)
                   if re.search(DISC_PAST, ln))
        check("overrun-empty: the guest ended it for data past the window, once", disc == 1,
              f"{disc}")

        # --- real-client-blocks ---
        m = log.mark()
        rcb = tmp_path / "rcb.in"
        rcb.write_bytes(os.urandom(6292456))
        rc = srv.session("real-client-blocks", "root", cmd="hoard 2097152 all", stdin=rcb,
                         timeout=90)
        check("real-client-blocks: ssh(1) exits 0 with every byte's sink report", rc == 0,
              f"exit {rc}")
        check("real-client-blocks: the sink report is exact",
              (tmp_path / "real-client-blocks.out").read_bytes() == file_sink(rcb))
        srv.settle(m, 1, "real-client-blocks")
        got = (lines(m, TIMER_2M), log.match_since(m, r"SERVER: HOARD-TIMER .*"))
        check("real-client-blocks: three timers, each found exactly one window held",
              got == (3, 3), f"{got}")
        check("real-client-blocks: EOF with the last 1000 bytes held",
              lines(m, "SERVER: HOARD-EOF unconsumed=0,1000") == 1)

        # --- inline-consume ---
        m = log.mark()
        ic = tmp_path / "ic.in"
        ic.write_bytes(os.urandom(8388608))
        rc = srv.session("inline-consume", "root", cmd="hoard 0 inline", stdin=ic, timeout=90)
        check("inline-consume: ssh(1) exits 0 with every byte's sink report", rc == 0, f"exit {rc}")
        check("inline-consume: the sink report is exact",
              (tmp_path / "inline-consume.out").read_bytes() == file_sink(ic))
        srv.settle(m, 1, "inline-consume")
        got = (lines(m, EOF_NONE), log.match_since(m, r"SERVER: HOARD-INLINE -?[0-9]+"))
        check("inline-consume: nothing held at EOF, no report refused", got == (1, 0), f"{got}")

        nested = lines(0, "SERVER: HOOK-NESTED")
        check("every scenario: no channel hook nested inside another of its channel's",
              nested == 0, f"{nested}")
        got3 = (log.match_since(0, r"SERVER: (WRITE|EXIT)-FAIL -?[0-9]+"),
                log.match_since(0, r"SERVER: FAIL .*"), lines(0, "SERVER: HOARD-TIMER gone"))
        check("every scenario: no fixture write, exit or timer failed", got3 == (0, 0, 0),
              f"{got3}")
        srv.finish()
