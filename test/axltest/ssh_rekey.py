"""ssh_rekey.py -- the AxlSsh server's rekey and tx lines, the one copy
(ported from lib/ssh-hostile-lib.sh's SSH_REKEY_*_TAIL and SSH_TX_*_TAIL,
which went with their last bash user), and the pause audit that judges them
(its ssh_tx_pause_audit / ssh_tx_pause_seen).

Each TAIL is the part after the console's `[DEBUG] ssh:func:line: `
prefix; a test puts DBG in front and matches the line WHOLE:
  rekey: started by us on send|read, B bytes out, I in
  rekey: complete, W bytes out under the new key, A when its NEWKEYS
      arrived|its NEWKEYS parsed after its receive, queue N at our
      NEWKEYS, peaked at Q[, input held by backpressure|a channel
      hook|the server]
  rekey: sealed N held after our NEWKEYS, B bytes
  tx: pausing input, N bytes queued
  tx: input resumes on a send completion, B bytes queued before it, Q after
  tx: input resumes with no send completing, Q bytes queued

THE AUDIT READS THESE TAILS, never its own copy, and reports how many lines
of each kind it matched, for its caller to hold equal to tx_pause_seen's
count: an audit that matched nothing -- a line reshaped in the library and
not here -- otherwise reads as an audit that found nothing wrong."""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

__all__ = ["DBG", "DONE_TAIL", "HELD_TAIL", "OURS_TAIL", "PEER_TAIL", "SEND_TAIL",
           "TX_PAUSE_TAIL", "TX_RESUME_NONE_TAIL", "TX_RESUME_TAIL", "ExchangeAudit",
           "PathAudit", "PauseAudit", "client_rekeys", "rekey_exchange_audit",
           "rekey_late_turnaround", "rekey_paths_audit", "stream_pattern", "tx_pause_audit",
           "tx_pause_seen"]

# A DEBUG line, whole: the console timestamp, the level, `ssh:func:line: `.
DBG = r"[0-9:.]+ \[DEBUG\] ssh:[a-z_0-9]+:[0-9]+: "
PEER_TAIL = r"rekey: started by the peer"
OURS_TAIL = (r"rekey: started by us on (?P<path>send|read), (?P<out>[0-9]+) bytes out, "
             r"(?P<inn>[0-9]+) in")
# The send-path starts: OURS_TAIL with its path fixed, derived, not copied.
SEND_TAIL = OURS_TAIL.replace("(?P<path>send|read)", "(?P<path>send)")
HELD_TAIL = r"rekey: sealed [1-9][0-9]* held after our NEWKEYS, (?P<held>[0-9]+) bytes"
DONE_TAIL = (r"rekey: complete, (?P<w>[0-9]+) bytes out under the new key, "
             r"((?P<arrived>[0-9]+) when its NEWKEYS arrived|its NEWKEYS parsed after its receive), "
             r"queue (?P<queue>[0-9]+) at our NEWKEYS, peaked at (?P<peak>[0-9]+)"
             r"(, input held by (?P<who>backpressure|a channel hook|the server))?")
TX_PAUSE_TAIL = r"tx: pausing input, [0-9]+ bytes queued"
TX_RESUME_TAIL = (r"tx: input resumes on a send completion, [0-9]+ bytes queued before it, "
                  r"[0-9]+ after")
TX_RESUME_NONE_TAIL = r"tx: input resumes with no send completing, [0-9]+ bytes queued"

_START_RE = re.compile(f"(?:{PEER_TAIL}|{OURS_TAIL})$")
_HELD_RE = re.compile(f"{HELD_TAIL}$")
_DONE_RE = re.compile(f"{DONE_TAIL}$")
_PAUSE_RE = re.compile(f"{TX_PAUSE_TAIL}$")
_RESUME_RE = re.compile(f"{TX_RESUME_TAIL}$")
_RESUME_NONE_RE = re.compile(f"{TX_RESUME_NONE_TAIL}$")


@dataclass(frozen=True)
class PauseAudit:
    """What tx_pause_audit found: the bad pauses and resumes, the pause and
    resume lines it matched, and the matched lines a required number could
    not be read from."""
    bad_pause: int
    bad_resume: int
    pauses: int
    resumes: int
    unparsed: int


def _field(line: str, back: int) -> str | None:
    """The whitespace field @back from the end (awk's $(NF-back+1))."""
    f = line.split()
    return f[-back] if len(f) >= back else None


def tx_pause_audit(lines: Sequence[str], low: int, packet_max: int, slack: int) -> PauseAudit:
    """The input pauses and resumes in @lines against the rule that makes a
    pause the PEER's doing (axl-ssh-server.c: pump pauses past TXQ_HIGH;
    on_sent resumes on the send completion that brings the queue under
    TXQ_LOW = @low):
      a BAD PAUSE is one outside an open exchange that has sealed held
        output ("rekey: sealed ..., H bytes" since its start) -- the one way
        the queue gets past TXQ_HIGH when the channel flush stops at TXQ_LOW
        -- or one with more queued than that way can put there:
        max(N + H, @low + @packet_max) + @slack, N the queue as our NEWKEYS
        went in (its completion's "queue N at our NEWKEYS"); a pause whose
        exchange never completes is bad too;
      a BAD RESUME is one not on a send completion, or on one that did not
        take the queue from @low or above to under it.
    For a test whose peer floods no requests: replies to requests are the
    other way past TXQ_HIGH, which this does not admit."""
    bad_p = bad_r = n_pause = n_res = unparsed = 0
    pending: list[int] = []
    open_ = False
    held = -1
    for ln in lines:
        if _START_RE.search(ln):
            bad_p += len(pending)
            pending, open_, held = [], True, -1
        elif _HELD_RE.search(ln):
            b = _field(ln, 2)
            if b is None or not b.isdigit():
                unparsed += 1
            elif open_:
                held = int(b)
        elif _DONE_RE.search(ln):
            m = re.search(r"queue ([0-9]+) at our NEWKEYS", ln)
            if m is None:
                unparsed += 1
            n = int(m.group(1)) if m else 0
            bound = max(n + held, low + packet_max) + slack
            bad_p += sum(1 for v in pending if v > bound)
            pending, open_, held = [], False, -1
        elif _PAUSE_RE.search(ln):
            n_pause += 1
            v = _field(ln, 3)
            if v is None or not v.isdigit():
                unparsed += 1
            if not open_ or held < 0:
                bad_p += 1
            else:
                pending.append(int(v) if v and v.isdigit() else 0)
        elif _RESUME_RE.search(ln):
            n_res += 1
            m = re.search(r"([0-9]+) bytes queued before it", ln)
            q = _field(ln, 2)
            if m is None or q is None or not q.isdigit():
                unparsed += 1
            before = int(m.group(1)) if m else 0
            after = int(q) if q and q.isdigit() else 0
            if before < low or after >= low:
                bad_r += 1
        elif _RESUME_NONE_RE.search(ln):
            n_res += 1
            bad_r += 1
    return PauseAudit(bad_p + len(pending), bad_r, n_pause, n_res, unparsed)


def tx_pause_seen(lines: Sequence[str], dbg: str = DBG) -> tuple[int, int]:
    """(pauses, resumes) in @lines, counted whole behind @dbg with the shared
    tails: what tx_pause_audit's own counts must equal."""
    p = re.compile(dbg + TX_PAUSE_TAIL)
    r = re.compile(f"{dbg}(?:{TX_RESUME_TAIL}|{TX_RESUME_NONE_TAIL})")
    return (sum(1 for ln in lines if p.fullmatch(ln)), sum(1 for ln in lines if r.fullmatch(ln)))


# --- the path audit, the turnaround witness, the exchange audit -------------
# test_ssh_rekey.py's (ported from the bash rekey_audit_paths, late_turnaround
# and rekey_audit). Each reads its numbers from the shared TAIL's own named
# groups, so a line the TAIL matches always carries them: there is no second
# pattern to drift from it.

_OURS_TAIL_RE = re.compile(f"{OURS_TAIL}$")
_PEER_TAIL_RE = re.compile(f"{PEER_TAIL}$")
_OUR_CLOSE = re.compile(r" chan [0-9]+: our CLOSE queued$")


@dataclass(frozen=True)
class PathAudit:
    """rekey_paths_audit's verdict: the five faults (each 0 at any rate) and
    the start, held-flush and completion lines it matched."""
    early: int
    late: int
    unheld: int
    slow: int
    over: int
    ours: int
    held: int
    done: int


def rekey_paths_audit(lines: Sequence[str], limit: int, packet_max: int, txq_low: int,
                      adj_slack: int) -> PathAudit:
    """The server's own starts and completions, each against the rule for
    its path (test_ssh_rekey.py says why each is the rule):
      EARLY  a start with no count over @limit (a send start: its outbound
             count alone);
      LATE   a start past max(W, @limit) + @packet_max out (W the previous
             completion's), or a read start past @limit + @packet_max in;
      UNHELD a send start whose exchange completed with no held flush;
      SLOW   a completion whose input this side held (a channel hook, the
             server), one parsed after its receive for any reason but
             backpressure, or one more than @packet_max out after its
             NEWKEYS arrived;
      OVER   a queue at our NEWKEYS past @txq_low + @packet_max + 512 +
             @adj_slack, or a peak past max(N + H, @txq_low + @packet_max)
             + @adj_slack, H the held flush's bytes."""
    early = late = unheld = slow = over = n_ours = n_held = n_done = 0
    w = sealed = 0
    pend = False
    for ln in lines:
        if (m := _OURS_TAIL_RE.search(ln)) is not None:
            n_ours += 1
            send, b, i = m["path"] == "send", int(m["out"]), int(m["inn"])
            if (b <= limit) if send else (b <= limit and i <= limit):
                early += 1
            if b > max(w, limit) + packet_max or (not send and i > limit + packet_max):
                late += 1
            pend, sealed = send, 0
        elif _PEER_TAIL_RE.search(ln):
            pend, sealed = False, 0
        elif (m := _HELD_RE.search(ln)) is not None:
            n_held += 1
            pend, sealed = False, int(m["held"])
        elif (m := _DONE_RE.search(ln)) is not None:
            n_done += 1
            if pend:
                unheld += 1
            pend = False
            n, q = int(m["queue"]), int(m["peak"])
            if n > txq_low + packet_max + 512 + adj_slack \
                    or q > max(n + sealed, txq_low + packet_max) + adj_slack:
                over += 1
            sealed = 0
            w = int(m["w"])
            who = m["who"]
            if who in ("a channel hook", "the server"):
                slow += 1
            elif m["arrived"] is None:
                if who != "backpressure":
                    slow += 1
            elif w - int(m["arrived"]) > packet_max:
                slow += 1
    return PathAudit(early, late, unheld, slow, over, n_ours, n_held, n_done)


def rekey_late_turnaround(lines: Sequence[str], t_out: int, dbg: str = DBG) -> bool:
    """THE TURNAROUND WITNESS: did the peer turn any exchange around late --
    its NEWKEYS arriving more than @t_out bytes out after ours, or parsed
    late under backpressure (no arrival to read)? A completion whose input
    THIS side held (a hook, the server) is never the peer's excuse."""
    whole = re.compile(dbg + DONE_TAIL)
    for ln in lines:
        m = whole.fullmatch(ln)
        if m is None or m["who"] in ("a channel hook", "the server"):
            continue
        if m["arrived"] is None:
            if m["who"] == "backpressure":
                return True
        elif int(m["arrived"]) > t_out:
            return True
    return False


@dataclass(frozen=True)
class ExchangeAudit:
    """rekey_exchange_audit's verdict: unfinished starts while the channel
    was open, unfinished starts after our CLOSE, inbound-count starts that
    completed, and the start and completion lines it matched."""
    open: int
    tail: int
    indone: int
    starts: int
    dones: int


def rekey_exchange_audit(lines: Sequence[str], limit: int) -> ExchangeAudit:
    """The order of the rekey lines against our CLOSE (`chan N: our CLOSE
    queued`): a start not completed before the next start (or the end) is
    OPEN when the channel was open at that start, TAIL when after our CLOSE;
    INDONE counts completed starts made on the inbound count (I over
    @limit)."""
    n_open = n_tail = indone = starts = dones = 0
    pend = popen = pin = closed = False
    for ln in lines:
        ours = _OURS_TAIL_RE.search(ln)
        if ours is not None or _PEER_TAIL_RE.search(ln):
            starts += 1
            if pend:
                if popen:
                    n_open += 1
                else:
                    n_tail += 1
            pend, popen, pin = True, not closed, ours is not None and int(ours["inn"]) > limit
        if _DONE_RE.search(ln):
            dones += 1
            if pend:
                if pin:
                    indone += 1
                pend = False
        if _OUR_CLOSE.search(ln):
            closed = True
    if pend:
        if popen:
            n_open += 1
        else:
            n_tail += 1
    return ExchangeAudit(n_open, n_tail, indone, starts, dones)


def client_rekeys(log: str) -> int:
    """How many of ssh(1)'s `debug1: SSH2_MSG_KEXINIT sent` lines in its -v
    log come AFTER its `Authenticated to ` line: one per exchange after
    login, whoever started it (OpenSSH 9.9p1, measured; CRLF-ended)."""
    n, authed = 0, False
    for ln in log.replace("\r", "").split("\n"):
        if ln.startswith("Authenticated to "):
            authed = True
        elif authed and ln == "debug1: SSH2_MSG_KEXINIT sent":
            n += 1
    return n


def stream_pattern(n: int) -> bytes:
    """The fixture's `stream N` output: bytes 0..250 repeating, @n long (a
    period no power of two divides, so a dropped or repeated block shows)."""
    period = bytes(range(251))
    return (period * (n // 251 + 1))[:n]
