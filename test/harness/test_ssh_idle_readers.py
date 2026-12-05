"""axltest.ssh_idle: the idle suites' readers, pinned on literal lines."""
from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

from axltest.ssh_idle import (INACTIVE, SILENT, SILENT_FOR, UNUSED_FOR, SlotHolders,
                              above_within, accepted_port, answered, chan_probes_around_pause,
                              chans_open_at_line, drop_ms, idle_count, info_line_count, line_of,
                              norm, pause_ms, paused_transcript, probes_between, run_stamped,
                              server_secs, stream_sends, ts_gap, wait_probe_quiet, within)
from axltest.ssh_selftest import GuestLog, SelftestServer

INFO_UNUSED = "10:00:01.250 [INFO]  ssh: terminating inactive connection from user root 10.0.2.2 port 40001"
DEBUG_UNUSED = ("10:00:02.5 [DEBUG] ssh:log_audit:2571: terminating inactive connection from "
                "user root 10.0.2.2 port 40002")
INFO_SILENT_MORE = ("10:00:03.1 [INFO]  ssh: Timeout, client not responding from user pwuser "
                    "10.0.2.2 port 40003 (and 2 more since the previous line, at debug level only)")
DROP_SILENT = "10:00:04.0 [DEBUG] ssh:idle_tick_conn:6091: idle: dropping, nothing heard for 7012 ms"
DROP_UNUSED = "10:00:04.0 [DEBUG] ssh:idle_tick_conn:6099: idle: dropping, no channel in use for 3480 ms"
ACCEPTED = "10:00:00.9 [INFO]  ssh: Accepted {m} for {u} from 10.0.2.2 port {p}"


# --- idle_count -----------------------------------------------------------------

def test_idle_count_reads_either_level_and_the_rate_limiter_tail() -> None:
    lines = ["noise", INFO_UNUSED, DEBUG_UNUSED, INFO_SILENT_MORE]
    assert idle_count(lines, "root", INACTIVE) == 2
    assert idle_count(lines, "pwuser", SILENT) == 1
    assert idle_count(lines, "root", f"({INACTIVE}|{SILENT})") == 2
    assert idle_count(lines, "pwuser", f"({INACTIVE}|{SILENT})") == 1


@pytest.mark.parametrize("line", [
    INFO_UNUSED.replace("user root", "user rootx"),                      # another user
    INFO_UNUSED.replace("10.0.2.2", "10.0.2.3"),                         # another source
    INFO_UNUSED.replace("10.0.2.2", "10a0a2a2"),                         # dots are literal
    INFO_UNUSED + " extra",                                              # a longer line
    INFO_UNUSED.replace(" port 40001", ""),                              # no port
    INFO_UNUSED.replace("ssh: ", "ssh:log_audit: "),                     # func, no line no.
    INFO_UNUSED + " (and 2 more since the previous line)",               # a reshaped tail
])
def test_idle_count_counts_no_reshaped_line(line: str) -> None:
    assert idle_count([line], "root", INACTIVE) == 0


# --- info_line_count --------------------------------------------------------------

def test_info_line_count_takes_the_whole_info_line_for_its_port() -> None:
    lines = [INFO_UNUSED, DEBUG_UNUSED, INFO_UNUSED]
    assert info_line_count(lines, INACTIVE, "root", 40001) == 2
    assert info_line_count(lines, INACTIVE, "root", 40002) == 0     # only a DEBUG copy
    assert info_line_count(lines, INACTIVE, "root", None) == 0


@pytest.mark.parametrize("line", [
    INFO_UNUSED.replace("[INFO] ", "[DEBUG]"),                         # another level
    INFO_UNUSED.replace("port 40001", "port 400010"),                  # another port
    INFO_UNUSED + " (and 2 more since the previous line, at debug level only)",
    "x" + INFO_UNUSED,                                                 # anything before
    INFO_UNUSED.replace("10:00:01.250", "-"),                          # no clock
])
def test_info_line_count_counts_no_reshaped_line(line: str) -> None:
    assert info_line_count([line], INACTIVE, "root", 40001) == 0


# --- accepted_port -----------------------------------------------------------------

def test_accepted_port_is_the_last_match() -> None:
    lines = [ACCEPTED.format(m="publickey", u="root", p=1111),
             ACCEPTED.format(m="password", u="pwuser", p=2222),
             ACCEPTED.format(m="publickey", u="root", p=3333)]
    assert accepted_port(lines, "publickey", "root") == 3333
    assert accepted_port(lines, "password", "pwuser") == 2222
    assert accepted_port(lines, "password", "root") is None


@pytest.mark.parametrize("line", [
    ACCEPTED.format(m="publickey", u="root", p="1111 extra"),            # a longer line
    ACCEPTED.format(m="publickey", u="rootx", p=1111),                   # another user
    ACCEPTED.format(m="publickeyx", u="root", p=1111),                   # another method
    ACCEPTED.format(m="publickey", u="root", p=1111).replace("10.0.2.2", "10.0.2.3"),
    ACCEPTED.format(m="publickey", u="root", p=""),                      # no port
])
def test_accepted_port_reads_no_reshaped_line(line: str) -> None:
    assert accepted_port([line], "publickey", "root") is None


# --- drop_ms ------------------------------------------------------------------------

def test_drop_ms_reads_the_one_line_of_its_reason() -> None:
    assert drop_ms(["noise", DROP_SILENT, DROP_UNUSED], SILENT_FOR) == 7012
    assert drop_ms(["noise", DROP_SILENT, DROP_UNUSED], UNUSED_FOR) == 3480


def test_drop_ms_is_none_unless_exactly_one() -> None:
    assert drop_ms([], SILENT_FOR) is None
    assert drop_ms([DROP_SILENT, DROP_SILENT], SILENT_FOR) is None


@pytest.mark.parametrize("line", [
    DROP_SILENT.replace("[DEBUG]", "[INFO] "),                             # another level
    DROP_SILENT.replace("ssh:idle_tick_conn:6091: ", "ssh: "),            # no func:line
    DROP_SILENT + " extra",                                               # a longer line
    DROP_SILENT.replace("7012 ms", "7012ms"),                             # reshaped unit
    DROP_SILENT.replace("dropping, ", "dropping "),                       # reshaped text
])
def test_drop_ms_reads_no_reshaped_line(line: str) -> None:
    assert drop_ms([line], SILENT_FOR) is None


# --- ts_gap, within, above_within -------------------------------------------------

def test_ts_gap_is_first_to_first_to_a_tenth() -> None:
    st = [(10.0, "peer: authenticated"), (10.5, "peer: authenticated"),
          (17.26, "peer: closed"), (30.0, "peer: closed")]
    assert ts_gap(st, "peer: authenticated", "peer: closed") == 7.3


def test_ts_gap_matches_whole_lines_and_is_none_when_missing() -> None:
    st = [(1.0, "peer: authenticated x"), (2.0, "peer: closed")]
    assert ts_gap(st, "peer: authenticated", "peer: closed") is None
    assert ts_gap(st, "peer: closed", "peer: gone") is None


def test_within_is_inclusive_and_above_within_strict_below() -> None:
    assert within(6000, 6000, 10000) and within(10000, 6000, 10000)
    assert not within(5999, 6000, 10000) and not within(10001, 6000, 10000)
    assert not within(None, 0, 20)
    assert not above_within(3000, 3000, 5000) and above_within(3001, 3000, 5000)
    assert above_within(5000, 3000, 5000) and not above_within(5001, 3000, 5000)
    assert not above_within(None, 3000, 5000)


# --- run_stamped ---------------------------------------------------------------------

def test_run_stamped_stamps_each_line_as_it_is_read(tmp_path: Path) -> None:
    log = tmp_path / "ssh-x.log"
    prog = "import time; print('a', flush=True); time.sleep(0.6); print('b'); raise SystemExit(4)"
    rc, st = run_stamped([sys.executable, "-u", "-c", prog], log, 10)
    assert rc == 4
    assert [ln for _, ln in st] == ["a", "b"]
    gap = ts_gap(st, "a", "b")
    assert gap is not None and 0.5 <= gap <= 2.0
    assert log.read_text() == "a\nb\n"


def test_run_stamped_kills_a_run_past_its_timeout(tmp_path: Path) -> None:
    t0 = time.monotonic()
    rc, st = run_stamped([sys.executable, "-u", "-c",
                          "import time; print('up', flush=True); time.sleep(60)"],
                         tmp_path / "ssh-y.log", 1)
    assert rc is None
    assert [ln for _, ln in st] == ["up"]
    assert time.monotonic() - t0 < 10


class _Interrupted(Exception):
    pass


def test_run_stamped_kills_its_child_when_the_wait_is_interrupted(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Not only a timeout: any exception out of the wait (a KeyboardInterrupt,
    a test timeout's signal) still kills and reaps the child."""
    pid_file = tmp_path / "pid"
    real_wait: Callable[[subprocess.Popen[bytes], float | None], int] = \
        subprocess.Popen[bytes].wait

    def interrupted(self: subprocess.Popen[bytes], timeout: float | None = None) -> int:
        if timeout is not None and timeout > 5:
            deadline = time.monotonic() + 5
            while not pid_file.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            raise _Interrupted()
        return real_wait(self, timeout)
    monkeypatch.setattr(subprocess.Popen, "wait", interrupted)
    with pytest.raises(_Interrupted):
        # The child lets go of its output first, so nothing but the kill
        # can end it inside the test (a held pipe would block the close
        # until it exited of its own accord).
        run_stamped([sys.executable, "-c",
                     f"import os, time; os.close(1); os.close(2); "
                     f"open({str(pid_file)!r}, 'w').write(str(os.getpid())); time.sleep(60)"],
                    tmp_path / "ssh-z.log", 30)
    pid = int(pid_file.read_text())
    try:
        assert not Path(f"/proc/{pid}").exists()
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)


def _alive(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    return stat[stat.rfind(")") + 2] != "Z"


def _holder(tmp_path: Path, name: str, script: str) -> tuple[subprocess.Popen[bytes], Path]:
    """A stand-in for an ssh(1) holder: @script under sh in a session of its
    own, the pid of the grandchild it starts written to @name."""
    pid = tmp_path / name
    return subprocess.Popen(["sh", "-c", script.format(pid=pid)],
                            start_new_session=True), pid


def _wait_file(path: Path) -> int:
    deadline = time.monotonic() + 10
    while not path.exists() or not path.read_text().strip():
        assert time.monotonic() < deadline, f"{path} never written"
        time.sleep(0.05)
    return int(path.read_text())


def test_slot_holders_release_ends_each_whole_session(tmp_path: Path) -> None:
    """SIGTERM to the holder's process GROUP: a helper the holder started
    goes too, and the holder is reaped."""
    holders = SlotHolders(cast(SelftestServer, None))
    p, pid = _holder(tmp_path, "g1", "sleep 60 & echo $! > {pid}; wait")
    holders.procs.append(p)
    grandchild = _wait_file(pid)
    holders.release()
    assert p.returncode is not None
    deadline = time.monotonic() + 5
    while _alive(grandchild) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive(grandchild)
    assert holders.procs == []
    holders.release()       # idempotent


def test_slot_holders_kill_a_holder_that_ignores_sigterm(tmp_path: Path) -> None:
    holders = SlotHolders(cast(SelftestServer, None), grace=1)
    p, pid = _holder(tmp_path, "g2", "trap '' TERM; echo $$ > {pid}; "
                                     "while :; do sleep 0.1; done")
    holders.procs.append(p)
    _wait_file(pid)
    # On a thread, bounded: a release that never escalates waits for ever.
    t = threading.Thread(target=holders.release, daemon=True)
    try:
        t.start()
        t.join(10)
        assert not t.is_alive(), "release() still waiting on a holder that ignores SIGTERM"
        assert p.returncode == -9
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(p.pid, signal.SIGKILL)


# --- the hostile-idle readers --------------------------------------------------------

def _dbg(text: str, at: str = "10:00:00.000100") -> str:
    return f"{at} [DEBUG] ssh:f_x:12: {text}"


PROBE_G = _dbg("idle: keepalive probe 1, as a global request")
PROBE_C = _dbg("idle: keepalive probe 2, as a channel request")
PAUSE = _dbg("tx: pausing input, 140000 bytes queued")


def test_stream_sends_counts_the_stream_sized_sends_and_their_bytes() -> None:
    lines = [_dbg("tx: 3 frames, 8192 bytes"), _dbg("tx: 1 frames, 8191 bytes"),
             _dbg("tx: 9 frames, 65536 bytes"), "noise"]
    assert stream_sends(lines) == (2, 8192 + 65536)
    assert stream_sends([]) == (0, 0)


@pytest.mark.parametrize("line", [
    _dbg("tx: 3 frames, 8192 bytes") + " extra",                      # a longer line
    _dbg("tx: 3 frames, 8192 bytes").replace("[DEBUG]", "[INFO] "),   # another level
    _dbg("tx: 3 frames, 8192bytes"),                                  # reshaped
    "x" + _dbg("tx: 3 frames, 8192 bytes"),                           # anything before
])
def test_stream_sends_counts_no_reshaped_line(line: str) -> None:
    assert stream_sends([line]) == (0, 0)


def test_probes_between_counts_strictly_inside_the_first_span() -> None:
    a, b = _dbg("rekey: begin"), _dbg("rekey: end")
    lines = [PROBE_G, a, PROBE_G, PROBE_C, PROBE_G + " x", b, PROBE_C, a, PROBE_G, b]
    assert probes_between(lines, r".* rekey: begin", r".* rekey: end") == 2
    # No end: to the last line. No start: none.
    assert probes_between([a, PROBE_G, PROBE_C], r".* rekey: begin", r".* rekey: end") == 2
    assert probes_between([PROBE_G, b], r".* rekey: begin", r".* rekey: end") == 0


def test_chan_probes_around_pause_splits_at_the_first_pause_line() -> None:
    lines = [PROBE_C, PROBE_G, PROBE_C, PAUSE, PROBE_C, PAUSE, PROBE_C + " x"]
    assert chan_probes_around_pause(lines) == (2, 1)
    assert chan_probes_around_pause([PROBE_C, PAUSE]) == (1, 0)


def test_chan_probes_around_pause_is_none_without_a_pause_line() -> None:
    # "No after to count", never 0 after.
    assert chan_probes_around_pause([PROBE_C, PAUSE + " x"]) is None


def test_chans_open_at_line_counts_from_the_logs_start_to_the_line() -> None:
    o, c = _dbg("chan 0: open"), _dbg("chan 0: closed")
    at = r"idle: dropping, nothing heard for [0-9]+ ms"
    drop = _dbg("idle: dropping, nothing heard for 7000 ms")
    lines = [o, o, c, o, drop, c, c, drop]
    # Opens before the mark count; only a line AFTER the mark is the one.
    assert chans_open_at_line(lines, 0, at) == 2
    assert chans_open_at_line(lines, 5, at) == 0
    assert chans_open_at_line([o, _dbg("chan 0: open x"), drop], 0, at) == 1
    assert chans_open_at_line([o, drop], 2, at) is None


# A 300 ms input pause whose stamps run BACKWARDS, as one did on Ubuntu 26.04:
# a stamp's seconds are the RTC's and its fraction a monotonic counter's, so
# within one RTC second the fraction can wrap below an earlier line's
# (axl-log.c). Read off the stamps, this pause was 86,399,700 ms -- a day.
PAUSE_BACKWARDS = [_dbg("tx: pausing input, 131100 bytes queued", "12:00:00.900000"),
                   _dbg("tx: resuming input, peak 131100 bytes queued", "12:00:00.600000"),
                   _dbg("tx: input was paused for 300 ms", "12:00:00.600040")]
PAUSE_AT, RESUME_AT = r".* tx: pausing input, [0-9]+ bytes queued", r".* tx: resum.*"


def test_pause_ms_is_the_servers_own_monotonic_measure_not_its_stamps() -> None:
    assert pause_ms(PAUSE_BACKWARDS) == 300
    assert pause_ms(PAUSE_BACKWARDS[:2]) is None
    # One pause, one measure: a second line is not chosen between.
    assert pause_ms([*PAUSE_BACKWARDS, PAUSE_BACKWARDS[2]]) is None
    assert pause_ms([_dbg("tx: input was paused for 300 ms trailing")]) is None


def test_server_secs_reads_whole_seconds_and_refuses_a_sub_second_span() -> None:
    # The fraction is never read, so a span inside one RTC second is refused
    # -- never a day, never a guess.
    assert server_secs(PAUSE_BACKWARDS, PAUSE_AT, RESUME_AT) is None
    lines = [_dbg("tx: pausing input, 9 bytes queued", "23:59:58.900000"),
             _dbg("tx: resumes", "23:59:59.100000"), _dbg("tx: resumes", "00:00:09.0")]
    assert server_secs(lines, PAUSE_AT, RESUME_AT) == 1
    # A stamp whose fraction was 0 has none (axl-log.c), and still reads.
    assert server_secs([_dbg("tx: pausing input, 9 bytes queued", "10:00:00"),
                        _dbg("tx: resumes", "10:00:03.5")], PAUSE_AT, RESUME_AT) == 3
    # A span across midnight wraps once.
    assert server_secs([lines[0], lines[2]], PAUSE_AT, RESUME_AT) == 11
    assert server_secs(lines[:1], PAUSE_AT, RESUME_AT) is None
    assert server_secs(lines[1:], PAUSE_AT, RESUME_AT) is None


def test_line_of_is_the_first_whole_match_counted_from_one() -> None:
    assert line_of(["a", "bb", "b", "b"], "b") == 3
    assert line_of(["bb"], "b") is None


def test_wait_probe_quiet_needs_its_whole_quiet_stretch(tmp_path: Path) -> None:
    serial = tmp_path / "serial.log"
    serial.write_text("")
    log = GuestLog(serial)

    last_write = [0.0]

    def probe_for(secs: float) -> None:
        end = time.monotonic() + secs
        while time.monotonic() < end:
            # Stamped BEFORE the write, so it never postdates the line
            # wait_probe_quiet sees.
            last_write[0] = time.monotonic()
            with serial.open("a") as f:
                f.write(PROBE_G + "\n")
            time.sleep(0.1)
    t = threading.Thread(target=probe_for, args=(1.0,), daemon=True)
    t.start()
    assert wait_probe_quiet(log, 0.6, 5)
    done = time.monotonic()
    t.join()
    # Quiet only once the probes stopped, and for the whole stretch after
    # the LAST one -- not after the 1.0 s the thread was asked for: under
    # load its last write lands up to a sleep's overshoot before that.
    assert last_write[0] > 0.0
    assert done - last_write[0] >= 0.6
    t = threading.Thread(target=probe_for, args=(3.0,), daemon=True)
    t.start()
    assert not wait_probe_quiet(log, 0.6, 1.5)
    t.join()


PAUSED = ["peer: authenticated", "peer: sent 90 seq=2",
          "peer: got 91 sender=3 window=0 maxpkt=32768", "peer: sent 98 seq=3",
          "peer: chattered 4", "peer: writing 8000 x 90 seqs=8..8007", "peer: wrote 8000 x 90",
          "peer: shut down writing"]


def test_paused_transcript_takes_either_ending_of_the_flood_whole() -> None:
    assert paused_transcript("\n".join(PAUSED) + "\n")
    cut = [*PAUSED[:6], "peer: flood cut short", PAUSED[7]]
    assert paused_transcript("\n".join(cut) + "\n")


@pytest.mark.parametrize("lines", [
    [*PAUSED[:5], "peer: writing 8000 x 90 seqs=7..8006", *PAUSED[6:]],   # seqs off by one
    PAUSED[:-1],                                                         # no half-close
    [*PAUSED, "peer: closed"],                                           # anything more
    [ln for ln in PAUSED if not ln.startswith("peer: chattered")],       # no chatter count
    [*PAUSED[:2], "peer: got 91 sender=3 window=9 maxpkt=32768", *PAUSED[3:]],
])
def test_paused_transcript_refuses_any_other(lines: list[str]) -> None:
    assert not paused_transcript("\n".join(lines) + "\n")


def test_norm_drops_probe_answers_and_server_rekeys_and_every_seq() -> None:
    text = ("peer: authenticated\npeer: sent 90 seq=2\npeer: answered keepalive 98\n"
            "peer: rekeyed, started by the server\npeer: sent 97 seq=9\n"
            "peer: answered keepalive 80 x\npeer: sent 97 seq=x\n")
    assert norm(text) == ["peer: authenticated", "peer: sent 90", "peer: sent 97",
                          "peer: answered keepalive 80 x", "peer: sent 97 seq=x"]
    assert answered(text) == 1


def test_paused_transcript_refuses_a_second_chatter_count() -> None:
    lines = [*PAUSED[:5], "peer: chattered 4", *PAUSED[5:]]
    assert not paused_transcript("\n".join(lines) + "\n")
