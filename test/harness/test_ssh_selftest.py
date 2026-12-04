"""axltest.ssh_selftest's host-side arithmetic: the fixture's deadline, the
host's census of logins, the guest log's counts and the credentials it
stages -- the parts of lib/ssh-hostile-lib.sh a run cannot show wrong
(a short deadline or a login counted twice reads as a guest defect)."""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from axltest.run import GuestError
from axltest.ssh_selftest import (CAP_LINE, HOST_AS_SEEN, USERS, FeedError, GuestLog, PwClients,
                                  Verdicts, askpass_environ, audit_line, audit_text_count,
                                  chan_adjust, chan_data, chan_open, credentials,
                                  deadline_ending_ok, deadline_left_s, deadline_ms, exec_req,
                                  heartbeat_advanced, host_logins, nsum, pw_argv, run_bounded,
                                  transcript_is, write_askpass)


def test_the_deadline_is_the_base_plus_each_selected_budget() -> None:
    assert deadline_ms({"a": 8, "b": 37}, ["a", "b"]) == (30 + 8 + 37) * 1000
    assert deadline_ms({"a": 8, "b": 37}, ["b"]) == (30 + 37) * 1000
    assert deadline_ms({"a": 8}, []) == 30 * 1000


def test_a_scenario_with_no_budget_is_refused() -> None:
    # A missing budget would count as zero and shorten the deadline under it.
    with pytest.raises(ValueError) as e:
        deadline_ms({"a": 8}, ["a", "b"])
    assert str(e.value) == "scenario b has no budget"


def test_the_host_counts_each_successful_login_once(tmp_path: Path) -> None:
    # ssh(1)'s summary line and ssh-peer.py's own line; a refused one and a
    # file that is no ssh transcript count nothing.
    (tmp_path / "ssh-live-a.log").write_text(
        'debug1: x\nAuthenticated to 127.0.0.1 ([127.0.0.1]:5) using "publickey".\n')
    (tmp_path / "ssh-peer-b.log").write_text("peer: kexinit\npeer: authenticated\n")
    (tmp_path / "ssh-refused.log").write_text("Permission denied (publickey).\n")
    (tmp_path / "other.log").write_text('Authenticated to x using "publickey".\n')
    (tmp_path / "ssh-c.log").write_text("peer: authenticated twice\n")
    assert host_logins(tmp_path) == 2


def test_the_guest_log_is_read_clean_from_its_mark(tmp_path: Path) -> None:
    serial = tmp_path / "serial.log"
    serial.write_bytes(b"before\r\n")
    log = GuestLog(serial)
    with serial.open("ab") as f:
        f.write(b"\x1b[1mSERVER: TICK 3\x1b[0m\r\nSERVER: DONE\r\nx SERVER: DONE y\r\n"
                b"SERVER: TICK 4\r\n")
    assert log.lines() == ["SERVER: TICK 3", "SERVER: DONE", "x SERVER: DONE y", "SERVER: TICK 4"]
    assert (log.count("SERVER: DONE"), log.exact("SERVER: DONE"), log.count("before")) == (2, 1, 0)
    assert log.tick() == 4


def test_the_guest_log_is_cleaned_as_test_clean_log_cleans(tmp_path: Path) -> None:
    # Every escape axl_strip_escapes takes (a charset select, a CSI with
    # :<=> parameters or an @ final) and the [sec.frac] stamp.
    serial = tmp_path / "serial.log"
    serial.write_bytes(b"")
    log = GuestLog(serial)
    serial.write_bytes(b"\x1b(BSERVER: DONE\x1b[=3h\r\n[12.5] SERVER: FINISH\x1b[2@\r\n")
    assert log.lines() == ["SERVER: DONE", "SERVER: FINISH"]


def test_a_half_written_line_is_not_read_until_its_newline(tmp_path: Path) -> None:
    serial = tmp_path / "serial.log"
    serial.write_bytes(b"")
    log = GuestLog(serial)
    with serial.open("ab") as f:
        f.write(b"SERVER: DO")
        f.flush()
        assert log.lines() == []
        f.write(b"NE\r\n")
    assert log.exact("SERVER: DONE") == 1


def test_a_log_that_cannot_be_read_is_an_error_never_zero(tmp_path: Path) -> None:
    # Empty is not an answer: "no re-entry line" must not be read from a log
    # that was never there, or that shrank under the mark.
    with pytest.raises(GuestError) as e:
        GuestLog(tmp_path / "absent.log")
    assert str(e.value).startswith("cannot mark the serial log ")
    serial = tmp_path / "serial.log"
    serial.write_bytes(b"one\r\n")
    log = GuestLog(serial)
    serial.write_bytes(b"")
    with pytest.raises(GuestError) as e:
        log.count("x")
    assert str(e.value) == f"the serial log {serial} shrank below its mark (5 > 0 bytes)"
    serial.unlink()
    with pytest.raises(GuestError):
        log.count("x")


def test_no_tick_yet_is_none(tmp_path: Path) -> None:
    serial = tmp_path / "serial.log"
    serial.write_bytes(b"")
    assert GuestLog(serial).tick() is None


def test_the_credentials_name_every_user_with_a_fresh_password() -> None:
    text, pw = credentials(["extra:pw1:ok"])
    lines = text.split("\n")
    assert lines[:-2] == [f"{u}:{pw[u]}:{mode}" for u, mode in USERS]
    assert lines[-2:] == ["extra:pw1:ok", ""]
    # 16 hex digits each, every one different, and a wrong one no user has.
    assert all(re.fullmatch(r"[0-9a-f]{16}", p) for p in pw.values())
    assert len(set(pw.values())) == len(pw) == len(USERS) + 1
    assert "wrong" in pw
    assert credentials()[1]["pwuser"] != pw["pwuser"]


def test_a_transcript_is_its_exit_and_exactly_its_lines() -> None:
    assert transcript_is(0, 0, "a\nb\n", ["a", "b"])
    assert not transcript_is(1, 0, "a\nb\n", ["a", "b"])
    assert not transcript_is(0, 0, "a\nb\nc\n", ["a", "b"])
    assert not transcript_is(0, 0, "a\n", ["a", "b"])


def test_the_source_the_guest_sees_is_qemus_host() -> None:
    assert HOST_AS_SEEN == "10.0.2.2"


def test_counts_since_a_mark_read_only_the_lines_after_it(tmp_path: Path) -> None:
    serial = tmp_path / "serial.log"
    serial.write_bytes(b"")
    log = GuestLog(serial)
    serial.write_bytes(b"SERVER: WRITABLE\r\nSERVER: BLOB-BUSY 9\r\n")
    m = log.mark()
    with serial.open("ab") as f:
        f.write(b"SERVER: WRITABLE\r\nSERVER: WRITABLE x\r\nSERVER: BLOB-DONE 819\r\n")
    assert m == 2
    assert log.exact_since(m, "SERVER: WRITABLE") == 1
    assert log.exact_since(0, "SERVER: WRITABLE") == 2
    assert log.match_since(m, r"SERVER: BLOB-(DONE|BUSY) [0-9]+") == 1
    assert log.match_since(0, r"SERVER: BLOB-(DONE|BUSY) [0-9]+") == 2
    assert log.since(m) == ["SERVER: WRITABLE", "SERVER: WRITABLE x", "SERVER: BLOB-DONE 819"]
    assert log.wait_since(m, 1, 0.3, r"SERVER: BLOB-DONE 819")
    assert not log.wait_since(m, 2, 0.3, r"SERVER: BLOB-DONE 819")


def test_nsum_is_the_sha256_of_n_bytes_of_a_character() -> None:
    assert nsum("b", 3) == hashlib.sha256(b"bbb").hexdigest()
    assert nsum("b", 2, "x:") == hashlib.sha256(b"x:bb").hexdigest()


def test_the_channel_messages_are_ssh_peers_own() -> None:
    # The same bodies lib/ssh-channel-lib.sh built with ssh-peer.py's helpers.
    assert exec_req("blob 819") == ("@00000000" + "00000004" + b"exec".hex() + "01"
                                    + "00000008" + b"blob 819".hex())
    assert chan_open(sender=1, window=0, maxpkt=16384).startswith("00000007" + b"session".hex())
    assert chan_open() != chan_open(sender=1)
    assert chan_adjust(1048576) == "@00000000" + f"{1048576:08x}"


@pytest.mark.parametrize(("t0", "t1", "ok"), [
    (3, 6, True), (None, 2, True),       # a first tick inside the window is dispatching
    (3, 3, False), (None, None, False),  # stuck, or no tick ever
])
def test_the_heartbeat_advances(t0: int | None, t1: int | None, ok: bool) -> None:
    assert heartbeat_advanced(t0, t1) is ok


def test_an_exec_command_is_sized_in_bytes() -> None:
    # An SSH string's length counts bytes: "é" is two.
    assert exec_req("é").endswith("00000002" + "é".encode().hex())
    assert chan_data("hi") == "@00000000" + "00000002" + b"hi".hex()


def test_the_askpass_helper_counts_each_prompt_and_answers(tmp_path: Path) -> None:
    helper = write_askpass(tmp_path)
    count = tmp_path / "n.count"
    env = {**os.environ, "ASKPASS_PASSWORD": "s3cret", "ASKPASS_COUNT": str(count)}
    for _ in range(2):
        r = subprocess.run([str(helper), "prompt:"], env=env, capture_output=True, text=True,
                           check=True)
        assert r.stdout == "s3cret\n"
    assert count.read_text() == "x\nx\n"


def test_the_askpass_helper_can_answer_the_first_prompt_empty(tmp_path: Path) -> None:
    helper = write_askpass(tmp_path)
    count = tmp_path / "n.count"
    env = {**os.environ, "ASKPASS_PASSWORD": "s3cret", "ASKPASS_COUNT": str(count),
           "ASKPASS_EMPTY_FIRST": "1"}
    said = [subprocess.run([str(helper), "prompt:"], env=env, capture_output=True, text=True,
                           check=True).stdout for _ in range(3)]
    assert said == ["\n", "s3cret\n", "s3cret\n"]
    assert count.read_text() == "x\nx\nx\n"


def test_the_askpass_environment_names_the_helper_and_each_knob(tmp_path: Path) -> None:
    helper, count, gate = tmp_path / "askpass.sh", tmp_path / "n.count", tmp_path / "gate"
    env = askpass_environ(helper, "pw", count, gate=gate, sleep=30)
    assert {k: env[k] for k in ("SSH_ASKPASS", "SSH_ASKPASS_REQUIRE", "ASKPASS_PASSWORD",
                                "ASKPASS_COUNT", "ASKPASS_EMPTY_FIRST", "ASKPASS_GATE",
                                "ASKPASS_SLEEP")} == {
        "SSH_ASKPASS": str(helper), "SSH_ASKPASS_REQUIRE": "force", "ASKPASS_PASSWORD": "pw",
        "ASKPASS_COUNT": str(count), "ASKPASS_EMPTY_FIRST": "0", "ASKPASS_GATE": str(gate),
        "ASKPASS_SLEEP": "30"}


def test_the_askpass_environment_leaves_out_a_knob_not_asked_for(tmp_path: Path) -> None:
    env = askpass_environ(tmp_path / "a", "pw", tmp_path / "n", empty_first=True)
    assert env["ASKPASS_EMPTY_FIRST"] == "1"
    assert "ASKPASS_GATE" not in env and "ASKPASS_SLEEP" not in env


def test_the_askpass_helper_holds_its_answer_until_the_gate_exists(tmp_path: Path) -> None:
    helper, count, gate = write_askpass(tmp_path), tmp_path / "n.count", tmp_path / "gate"
    env = askpass_environ(helper, "s3cret", count, gate=gate)
    proc = subprocess.Popen([str(helper), "prompt:"], env=env, stdout=subprocess.PIPE,
                            text=True)
    try:
        time.sleep(0.5)
        assert proc.poll() is None and count.read_text() == "x\n"   # asked, not answered
        gate.touch()
        out, _ = proc.communicate(timeout=5)
    finally:
        proc.kill()
    assert out == "s3cret\n"


def test_a_password_login_is_one_argv_in_the_foreground_and_the_background() -> None:
    assert pw_argv(2222, "pwuser", verbose=True, prompts=3) == [
        "ssh", "-v", "-p", "2222", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=15",
        "-o", "PubkeyAuthentication=no", "-o", "KbdInteractiveAuthentication=no",
        "-o", "PreferredAuthentications=password", "-o", "NumberOfPasswordPrompts=3",
        "pwuser@127.0.0.1", "true"]
    assert pw_argv(2, "u", verbose=False, prompts=5)[1:3] == ["-p", "2"]


def _audit_log(tmp_path: Path, *lines: str) -> GuestLog:
    serial = tmp_path / "serial.log"
    serial.write_bytes(b"")
    log = GuestLog(serial)
    serial.write_text("".join(f"{ln}\r\n" for ln in lines))
    return log


INFO_STALL = ("10:00:01.5 [INFO]  ssh: Stalled password hook: authentication held 5012 ms so far, "
              "1 connections waiting, for hookuser from 10.0.2.2 port 50123")
DEBUG_STALL = ("10:00:06.5 [DEBUG] ssh:log_audit:812: Stalled password hook: authentication held "
               "10012 ms so far, 1 connections waiting, for hookuser from 10.0.2.2 port 50123")
STALL = (r"Stalled password hook: authentication held [0-9]+ ms so far, [0-9]+ connections "
         r"waiting, for hookuser")


def test_an_audit_line_is_matched_whole_at_info(tmp_path: Path) -> None:
    assert audit_line(_audit_log(tmp_path, INFO_STALL), STALL)


@pytest.mark.parametrize("line", [
    DEBUG_STALL,                                                  # a DEBUG copy
    INFO_STALL + " (and 3 more in the last minute)",              # a tail not asked for
    INFO_STALL.replace("10.0.2.2", "10.0.2.3"),                   # another source
    INFO_STALL.replace("for hookuser", "for pwuser"),             # another user
])
def test_an_audit_line_refuses_anything_but_that_line(tmp_path: Path, line: str) -> None:
    assert not audit_line(_audit_log(tmp_path, line), STALL)


def test_an_audit_line_takes_its_tail_when_asked(tmp_path: Path) -> None:
    line = ("10:00:01.5 [INFO]  ssh: Timeout before authentication for connection from 10.0.2.2 "
            "port 5 after waiting 812 ms behind another connection's authentication hook")
    log = _audit_log(tmp_path, line)
    assert audit_line(log, "Timeout before authentication for connection",
                      r" after waiting [0-9]+ ms behind another connection's authentication hook")
    assert not audit_line(log, "Timeout before authentication for connection")


def test_an_audit_count_counts_every_level_and_nothing_else(tmp_path: Path) -> None:
    log = _audit_log(tmp_path, INFO_STALL, DEBUG_STALL, DEBUG_STALL.replace("hookuser", "x"),
                     INFO_STALL + " (and 3 more)")
    assert audit_text_count(log, STALL) == 2
    assert audit_text_count(log, STALL.replace("hookuser", "blockuser")) == 0


def test_the_cap_line_is_ssh1s_disconnect_line_whole() -> None:
    line = "Received disconnect from 127.0.0.1 port 2222:14: Too many authentication failures"
    assert re.fullmatch(CAP_LINE, line) and re.fullmatch(CAP_LINE, line + "\r")
    assert not re.fullmatch(CAP_LINE, line + ".")
    assert not re.fullmatch(CAP_LINE, line.replace(":14:", ":2:"))


@pytest.mark.parametrize(("deadline", "elapsed", "want"), [
    (60000, 10.0, 70.0),      # what the deadline has LEFT, plus the teardown's 20 s
    (60000, 59.5, 20.5),
    (60000, 75.0, 20.0),      # past it: never less than the teardown's 20 s
])
def test_a_deadline_ending_waits_for_what_the_deadline_has_left(deadline: int, elapsed: float,
                                                                 want: float) -> None:
    assert deadline_left_s(deadline, elapsed) == want


@pytest.mark.parametrize(("done", "dl", "fin", "ok"), [
    (1, 1, 0, True),
    (0, 1, 0, False),         # the deadline fired and the teardown never finished
    (1, 0, 0, False),         # done without the deadline: some other path quit the loop
    (1, 1, 1, False),         # the finish timer ran: this boot was meant to prove the deadline
    (2, 1, 0, False),
])
def test_a_deadline_ending_is_one_deadline_one_done_no_finish(done: int, dl: int, fin: int,
                                                              ok: bool) -> None:
    assert deadline_ending_ok(done, dl, fin) is ok


def test_a_bounded_run_feeds_its_stdin_in_order_then_closes_it(tmp_path: Path) -> None:
    # cat ends only at EOF: a feed that never closed stdin would time out.
    out = tmp_path / "out"

    def feed(send: Callable[[bytes], None]) -> None:
        send(b"a\n")
        time.sleep(0.2)
        send(b"b\n")
    assert run_bounded(["cat"], stdout=out, feed=feed, timeout=10) == 0
    assert out.read_bytes() == b"a\nb\n"


def test_a_bounded_run_keeps_stderr_apart_when_asked(tmp_path: Path) -> None:
    out, err = tmp_path / "out", tmp_path / "err"
    rc = run_bounded(["sh", "-c", "echo o; echo e >&2; exit 3"], stdout=out, stderr=err,
                     timeout=10)
    assert (rc, out.read_text(), err.read_text()) == (3, "o\n", "e\n")


def test_a_bounded_run_reads_stdin_from_a_file_and_takes_an_environment(tmp_path: Path) -> None:
    src, out = tmp_path / "in", tmp_path / "out"
    src.write_text("x\n")
    rc = run_bounded(["sh", "-c", 'cat; echo "$AXL_T"'], stdout=out, stdin=src,
                     env={**os.environ, "AXL_T": "t1"}, timeout=10)
    assert (rc, out.read_text()) == (0, "x\nt1\n")


def test_a_bounded_run_past_its_limit_is_none_and_killed(tmp_path: Path) -> None:
    t0 = time.monotonic()
    assert run_bounded(["sleep", "30"], stdout=tmp_path / "out", timeout=0.5) is None
    assert time.monotonic() - t0 < 10


def test_a_feed_whose_reader_has_gone_does_not_raise(tmp_path: Path) -> None:
    # The client exiting first (a refused session) closes the pipe under the
    # feed: that is the run's result, not the harness's error. (Any OTHER
    # feed error raises FeedError, below -- so this can fail.)
    def feed(send: Callable[[bytes], None]) -> None:
        time.sleep(0.3)
        for _ in range(64):
            send(b"x" * 65536)
    assert run_bounded(["true"], stdout=tmp_path / "out", feed=feed, timeout=10) == 0


def test_a_feed_is_waited_for_after_the_client_ends(tmp_path: Path) -> None:
    # The bash waited for its feeder: a feed still running when the client
    # ends must not outlive the call (it may be polling the guest log).
    done: list[bool] = []

    def feed(send: Callable[[bytes], None]) -> None:
        time.sleep(0.5)
        done.append(True)
    assert run_bounded(["true"], stdout=tmp_path / "out", feed=feed, timeout=10) == 0
    assert done == [True]


def test_a_feed_that_fails_is_a_feed_error_carrying_the_exit(tmp_path: Path) -> None:
    # On its own thread a feed's exception would be a warning at most: it is
    # carried back, with the client's exit, so the run names the real cause.
    def feed(send: Callable[[bytes], None]) -> None:
        raise RuntimeError("the guest log could not be read")
    with pytest.raises(FeedError) as e:
        run_bounded(["cat"], stdout=tmp_path / "out", feed=feed, timeout=10)
    assert (e.value.rc, str(e.value)) == (0, "its stdin feed failed: RuntimeError: "
                                             "the guest log could not be read")


def test_a_feed_still_running_after_the_limit_is_a_feed_error(tmp_path: Path) -> None:
    # Left running it would read the guest log beside the test's own reads.
    def feed(send: Callable[[bytes], None]) -> None:
        time.sleep(3)
    with pytest.raises(FeedError) as e:
        run_bounded(["true"], stdout=tmp_path / "out", feed=feed, timeout=0.5)
    assert (e.value.rc, str(e.value)) == (0, "its stdin feed was still running 0.5 s "
                                             "after the client ended")


def test_stdin_and_a_feed_together_are_refused(tmp_path: Path) -> None:
    src = tmp_path / "in"
    src.write_text("")
    with pytest.raises(ValueError) as e:
        run_bounded(["cat"], stdout=tmp_path / "out", stdin=src, feed=lambda send: None,
                    timeout=10)
    assert str(e.value) == "run_bounded takes stdin or feed, not both"


def test_a_judged_check_with_no_excuse_is_a_pass_or_a_miss() -> None:
    v = Verdicts()
    assert v.judge("", "holds", True) is True
    assert v.judge("", "fails", False, "3 of 4") is False
    assert (v.passed, v.missed, v.unjudged) == (1, ["fails: 3 of 4"], [])


def test_a_judged_check_that_failed_with_an_excuse_is_unjudged_never_a_miss() -> None:
    # The bash judge: passing it is a pass even with a WHY; failing it with a
    # WHY is UNJUDGED -- the rate it rests on did not hold.
    v = Verdicts()
    assert v.judge("the peer was late", "four exchanges", True) is True
    assert v.judge("the peer was late", "four exchanges", False, "2") is False
    assert (v.passed, v.missed, v.unjudged) == (1, [], ["four exchanges: 2 -- the peer was late"])


def test_concluding_with_nothing_missed_or_unjudged_is_a_pass() -> None:
    v = Verdicts()
    v("holds", True)
    v.conclude(lambda: "no report")


def test_concluding_with_only_unjudged_checks_is_unjudged_never_a_pass() -> None:
    v = Verdicts()
    v.judge("the peer was late", "four exchanges", False, "2")
    with pytest.raises(pytest.skip.Exception) as e:
        v.conclude(lambda: "")
    assert str(e.value.msg) == "UNJUDGED: four exchanges: 2 -- the peer was late"


def test_a_failed_run_lists_its_unjudged_checks_beside_its_misses() -> None:
    v = Verdicts()
    v("fails", False, "3 of 4")
    v.judge("the peer was late", "four exchanges", False, "2")
    with pytest.raises(pytest.fail.Exception) as e:
        v.conclude(lambda: "\n--- report ---")
    assert str(e.value.msg) == ("fails: 3 of 4\nUNJUDGED: four exchanges: 2 -- the peer was late"
                                "\n--- report ---")


def _sleeper(seconds: float) -> subprocess.Popen[bytes]:
    """A client stand-in in a session of its own, as pw_start's are, with a
    child of its own -- the askpass helper's place."""
    return subprocess.Popen(["sh", "-c", f"sleep {seconds} & wait"], start_new_session=True)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_a_client_past_its_own_limit_is_killed_with_its_children_and_recorded() -> None:
    check = Verdicts()
    with PwClients(check) as clients:
        proc = clients.add(_sleeper(30), "the slow client", 0.3)
    assert proc.returncode is not None
    assert not _alive(proc.pid)
    assert check.missed == ["the slow client: ssh(1) ended within 0.3 s"]
    assert subprocess.run(["pgrep", "-s", str(proc.pid)], check=False,
                          capture_output=True).stdout == b""


def test_a_client_that_ends_inside_its_limit_is_no_miss() -> None:
    check = Verdicts()
    with PwClients(check) as clients:
        proc = clients.add(_sleeper(0.1), "the quick client", 10)
    assert proc.returncode == 0 and check.missed == []


def test_each_client_s_limit_runs_from_its_own_start() -> None:
    check = Verdicts()
    with PwClients(check) as clients:
        clients.add(_sleeper(1.2), "the first", 1.5)
        time.sleep(1.0)
        clients.add(_sleeper(1.2), "the second", 1.5)   # a shared clock would cut it short
    assert check.missed == []


def test_leaving_on_an_exception_kills_every_client_at_once_and_records_nothing() -> None:
    check = Verdicts()
    procs: list[subprocess.Popen[bytes]] = []
    t0 = time.monotonic()
    with pytest.raises(RuntimeError), PwClients(check) as clients:
        procs.append(clients.add(_sleeper(30), "a", 60))
        procs.append(clients.add(_sleeper(30), "b", 60))
        raise RuntimeError("the scenario failed")
    assert time.monotonic() - t0 < 5
    assert all(p.returncode is not None and not _alive(p.pid) for p in procs)
    assert check.missed == []
