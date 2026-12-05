"""axltest.ssh_rekey: the server's rekey and tx lines, and the pause audit
that judges them -- ported from lib/ssh-hostile-lib.sh's SSH_REKEY_*_TAIL /
SSH_TX_*_TAIL, ssh_tx_pause_audit and ssh_tx_pause_seen (gone with their
last bash user), against fixed logs."""
from __future__ import annotations

import re

from axltest.ssh_rekey import (DBG, DONE_TAIL, HELD_TAIL, OURS_TAIL, PEER_TAIL, SEND_TAIL,
                               ExchangeAudit, PathAudit, PauseAudit, client_rekeys,
                               rekey_exchange_audit, rekey_late_turnaround, rekey_paths_audit,
                               stream_pattern, tx_pause_audit, tx_pause_seen)

P = "12:34:56.789 [DEBUG] ssh:pump:1234: "
LOW, PMAX, SLACK = 65536, 35000, 2048

START_PEER = P + "rekey: started by the peer"
START_OURS = P + "rekey: started by us on read, 100 bytes out, 70000 in"
HELD = P + "rekey: sealed 3500 held after our NEWKEYS, 154000 bytes"
HELD_SMALL = P + "rekey: sealed 10 held after our NEWKEYS, 3000 bytes"


def done(queue: int, tail: str = "") -> str:
    return (P + f"rekey: complete, 154232 bytes out under the new key, 0 when its NEWKEYS "
            f"arrived, queue {queue} at our NEWKEYS, peaked at 154232{tail}")


def pause(n: int) -> str:
    return P + f"tx: pausing input, {n} bytes queued"


def resume(before: int, after: int) -> str:
    return P + f"tx: input resumes on a send completion, {before} bytes queued before it, {after} after"


RESUME_NONE = P + "tx: input resumes with no send completing, 70000 bytes queued"


def audit(*lines: str) -> PauseAudit:
    return tx_pause_audit(list(lines), LOW, PMAX, SLACK)


def test_every_tail_matches_its_real_line_whole_behind_dbg() -> None:
    for tail, line in ((PEER_TAIL, START_PEER), (OURS_TAIL, START_OURS), (HELD_TAIL, HELD),
                       (DONE_TAIL, done(1000, ", input held by backpressure")),
                       (SEND_TAIL, P + "rekey: started by us on send, 1 bytes out, 2 in")):
        assert re.fullmatch(DBG + tail, line), tail
    # SEND is OURS with its path fixed: a read start is not a send start.
    assert not re.fullmatch(DBG + SEND_TAIL, START_OURS)
    assert not re.fullmatch(DBG + HELD_TAIL, P + "rekey: sealed 0 held after our NEWKEYS, 0 bytes")


def test_a_pause_from_the_held_flush_resumed_under_low_is_clean() -> None:
    assert audit(START_PEER, HELD, pause(154232), done(1000), resume(90000, 60000)) \
        == PauseAudit(0, 0, 1, 1, 0)


def test_a_pause_outside_an_exchange_or_before_any_held_output_is_bad() -> None:
    assert audit(pause(70000)) == PauseAudit(1, 0, 1, 0, 0)
    assert audit(START_OURS, pause(70000), done(0)) == PauseAudit(1, 0, 1, 0, 0)
    assert audit(START_PEER, HELD, done(0), pause(70000)) == PauseAudit(1, 0, 1, 0, 0)


def test_a_pause_past_what_the_held_flush_can_queue_is_bad() -> None:
    # max(N + H, LOW + PMAX) + SLACK. N + H the larger: 1000 + 154000 + 2048.
    assert audit(START_PEER, HELD, pause(157048), done(1000)) == PauseAudit(0, 0, 1, 0, 0)
    assert audit(START_PEER, HELD, pause(157049), done(1000)) == PauseAudit(1, 0, 1, 0, 0)
    # LOW + PMAX the larger: 65536 + 35000 + 2048.
    assert audit(START_PEER, HELD_SMALL, pause(102584), done(1000)) == PauseAudit(0, 0, 1, 0, 0)
    assert audit(START_PEER, HELD_SMALL, pause(102585), done(1000)) == PauseAudit(1, 0, 1, 0, 0)


def test_a_pause_whose_exchange_never_completed_is_bad() -> None:
    assert audit(START_PEER, HELD, pause(90000)) == PauseAudit(1, 0, 1, 0, 0)
    assert audit(START_PEER, HELD, pause(90000), START_OURS, HELD, done(0)) \
        == PauseAudit(1, 0, 1, 0, 0)


def test_a_resume_must_take_the_queue_from_low_or_above_to_under_it() -> None:
    assert audit(resume(LOW, LOW - 1)) == PauseAudit(0, 0, 0, 1, 0)
    assert audit(resume(LOW - 1, 0)) == PauseAudit(0, 1, 0, 1, 0)
    assert audit(resume(90000, LOW)) == PauseAudit(0, 1, 0, 1, 0)
    assert audit(RESUME_NONE) == PauseAudit(0, 1, 0, 1, 0)


def test_pause_seen_counts_whole_lines_behind_dbg() -> None:
    lines = [pause(1), resume(LOW, 0), RESUME_NONE, "x " + pause(2), pause(3) + " x"]
    assert tx_pause_seen(lines) == (1, 2)


def test_the_audit_reads_a_line_only_when_its_tail_ends_it() -> None:
    # Anchored at the end, as the awk's `$0 ~ (tail "$")`: trailing text is
    # another line's, never this kind's.
    assert audit(pause(70000) + " x", resume(90000, 0) + " x", RESUME_NONE + " x") \
        == PauseAudit(0, 0, 0, 0, 0)


# --- the path audit, the turnaround witness, the exchange audit -------------
# test_ssh_rekey.py's rekey_audit_paths / late_turnaround / rekey_audit
# / client_rekeys / stream_file, each rule pinned on fixed lines.

LIM = 65536


def ours(path: str, out: int, inn: int) -> str:
    return P + f"rekey: started by us on {path}, {out} bytes out, {inn} in"


def held(nbytes: int) -> str:
    return P + f"rekey: sealed 3 held after our NEWKEYS, {nbytes} bytes"


def comp(w: int, arrival: str, queue: int, peak: int, tail: str = "") -> str:
    return (P + f"rekey: complete, {w} bytes out under the new key, {arrival}, "
            f"queue {queue} at our NEWKEYS, peaked at {peak}{tail}")


def arr(a: int) -> str:
    return f"{a} when its NEWKEYS arrived"


LATE_PARSE = "its NEWKEYS parsed after its receive"


def paths(*lines: str) -> PathAudit:
    return rekey_paths_audit(list(lines), LIM, PMAX, LOW, SLACK)


def test_a_clean_send_start_held_and_completed_promptly_is_all_zero() -> None:
    a = paths(ours("send", 70000, 10), held(4000), comp(70000, arr(69000), 1000, 5000))
    assert a == PathAudit(early=0, late=0, unheld=0, slow=0, over=0, ours=1, held=1, done=1)


def test_a_start_with_no_count_over_the_limit_is_early() -> None:
    # A send start judges its outbound count alone; a read start either.
    assert paths(ours("send", LIM, 99999)).early == 1
    assert paths(ours("read", LIM, LIM)).early == 1
    assert paths(ours("read", 10, LIM + 1)).early == 0
    assert paths(ours("read", LIM + 1, 0)).early == 0


def test_a_start_past_one_packet_beyond_its_due_point_is_late() -> None:
    assert paths(ours("send", LIM + PMAX, 0)).late == 0
    assert paths(ours("send", LIM + PMAX + 1, 0)).late == 1
    # Past the previous key's W, when that is the larger.
    w = 200000
    assert paths(comp(w, arr(w), 0, 0), ours("send", w + PMAX, 0)).late == 0
    assert paths(comp(w, arr(w), 0, 0), ours("send", w + PMAX + 1, 0)).late == 1
    # A read start: its inbound count, one packet past the limit.
    assert paths(ours("read", 0, LIM + PMAX)).late == 0
    assert paths(ours("read", 0, LIM + PMAX + 1)).late == 1
    # A send start is never late on its inbound count.
    assert paths(ours("send", LIM + 1, LIM + PMAX + 1)).late == 0


def test_a_send_start_whose_exchange_completed_unheld_is_unheld() -> None:
    assert paths(ours("send", 70000, 0), comp(1, arr(1), 0, 0)).unheld == 1
    # A read start holds nothing, so is never unheld.
    assert paths(ours("read", 70000, 0), comp(1, arr(1), 0, 0)).unheld == 0
    # A peer start in between clears it.
    assert paths(ours("send", 70000, 0), START_PEER, comp(1, arr(1), 0, 0)).unheld == 0


def test_a_completion_this_side_delayed_is_slow() -> None:
    assert paths(comp(1, arr(1), 0, 0, ", input held by a channel hook")).slow == 1
    assert paths(comp(1, arr(1), 0, 0, ", input held by the server")).slow == 1
    assert paths(comp(1, LATE_PARSE, 0, 0)).slow == 1
    assert paths(comp(1, LATE_PARSE, 0, 0, ", input held by backpressure")).slow == 0
    # More than one packet out after its NEWKEYS arrived.
    assert paths(comp(1000 + PMAX, arr(1000), 0, 0)).slow == 0
    assert paths(comp(1001 + PMAX, arr(1000), 0, 0)).slow == 1


def test_a_queue_past_what_the_flush_and_exchange_can_put_there_is_over() -> None:
    nb = LOW + PMAX + 512 + SLACK
    assert paths(comp(1, arr(1), nb, nb)).over == 0
    assert paths(comp(1, arr(1), nb + 1, nb + 1)).over == 1
    # The peak: max(N + H, LOW + PMAX) + SLACK, H the held flush's bytes.
    assert paths(comp(1, arr(1), 0, LOW + PMAX + SLACK)).over == 0
    assert paths(comp(1, arr(1), 0, LOW + PMAX + SLACK + 1)).over == 1
    big = LOW + PMAX + 50000
    assert paths(held(big), comp(1, arr(1), 0, big + SLACK)).over == 0
    assert paths(held(big), comp(1, arr(1), 0, big + SLACK + 1)).over == 1
    # A start forgets the previous held flush: its H is not this exchange's.
    assert paths(held(big), ours("send", 70000, 0), comp(1, arr(1), 0, big + SLACK)).over == 1
    assert paths(held(big), START_PEER, comp(1, arr(1), 0, big + SLACK)).over == 1


def test_the_turnaround_witness_is_late_past_t_out_or_a_late_parse_under_backpressure() -> None:
    t = 565800
    assert rekey_late_turnaround([comp(1, arr(t), 0, 0)], t) is False
    assert rekey_late_turnaround([comp(1, arr(t + 1), 0, 0)], t) is True
    assert rekey_late_turnaround([comp(1, LATE_PARSE, 0, 0, ", input held by backpressure")],
                                 t) is True
    # A late parse with no backpressure is this side's (SLOW), not the peer's.
    assert rekey_late_turnaround([comp(1, LATE_PARSE, 0, 0)], t) is False
    # This side's own delays are never the peer's excuse.
    assert rekey_late_turnaround([comp(1, arr(t + 1), 0, 0, ", input held by the server")],
                                 t) is False
    # A completion line not whole (no console prefix) is not one.
    assert rekey_late_turnaround([comp(1, arr(t + 1), 0, 0).removeprefix(P)], t) is False


def test_the_exchange_audit_counts_unfinished_starts_open_and_after_our_close() -> None:
    close = P + "chan 3: our CLOSE queued"
    # Every start completed: nothing open.
    assert rekey_exchange_audit([START_PEER, comp(1, arr(1), 0, 0)], LIM) == \
        ExchangeAudit(open=0, tail=0, indone=0, starts=1, dones=1)
    # A start followed by another before completing, channel open: open.
    assert rekey_exchange_audit([START_PEER, START_PEER, comp(1, arr(1), 0, 0)], LIM).open == 1
    # The last start, after our CLOSE, never completed: tail, not open.
    a = rekey_exchange_audit([START_PEER, comp(1, arr(1), 0, 0), close, START_PEER], LIM)
    assert (a.open, a.tail) == (0, 1)
    # Open or tail is the channel's state at the START, not at the next one.
    a = rekey_exchange_audit([START_PEER, close, START_PEER], LIM)
    assert (a.open, a.tail) == (1, 1)
    # An inbound-count start (I over the limit) that completed.
    assert rekey_exchange_audit([ours("read", 0, LIM + 1), comp(1, arr(1), 0, 0)],
                                LIM).indone == 1
    assert rekey_exchange_audit([ours("read", 0, LIM), comp(1, arr(1), 0, 0)], LIM).indone == 0


def test_client_rekeys_counts_kexinits_sent_after_authentication() -> None:
    log = ("debug1: SSH2_MSG_KEXINIT sent\r\nAuthenticated to 127.0.0.1 ([127.0.0.1]:2222)"
           " using \"publickey\".\r\ndebug1: SSH2_MSG_KEXINIT sent\r\n"
           "debug1: SSH2_MSG_KEXINIT sent x\r\ndebug1: SSH2_MSG_KEXINIT sent\r\n")
    assert client_rekeys(log) == 2
    assert client_rekeys("debug1: SSH2_MSG_KEXINIT sent\n") == 0


def test_the_stream_pattern_is_bytes_0_to_250_repeating() -> None:
    assert stream_pattern(3) == b"\x00\x01\x02"
    p = stream_pattern(600)
    assert len(p) == 600 and p[250] == 250 and p[251] == 0 and p[502] == 0
