"""AxlSsh key re-exchange driven at the byte level by ssh-peer.py's rekey
engine (its module doc, REKEY): the orders ssh(1) never produces -- data
behind the peer's KEXINIT, a second KEXINIT, a wrong guess, a second
KEX_ECDH_INIT, a packet sealed under the old key right before NEWKEYS,
crossed KEXINITs, a rekey with a zero window -- and the one thing ssh(1)
cannot SEE: the server's held output staying off the wire until its
NEWKEYS. test_ssh_rekey.py drives the same server with a real ssh(1).

EVERY EXPECTATION FOLLOWS sshd (OpenSSH 9.9p1), not the RFC's strictest
reading: after the peer's KEXINIT channel messages are still PROCESSED
(kex_reset_dispatch resets 1-49 only); a second KEXINIT, a second
KEX_ECDH_INIT and a transport message outside the exchange's set draw
UNIMPLEMENTED and the exchange carries on (kex_protocol_error, kex.c and
kexgen.c); the server's own messages 50+ (and 5, 6, 7) are held from its
KEXINIT to its NEWKEYS (packet.c ssh_packet_send2). src/net/axl-ssh-rekey.h
cites each.

THE WIRE CHECK. Between the server's KEXINIT and its NEWKEYS the peer
accepts only what sshd may send there (ssh-peer.py's sendable_mid_kex);
anything else ends it as `peer: got T inside the server's exchange`, exit
3. Every scenario runs under it; held-on-the-wire exists to drive it with
real held output. ssh(1) processes channel messages mid-exchange, so a
server that flushed its held packets under the OLD key before its NEWKEYS
looked healthy to the ssh(1) suite.

The guest runs ssh-server-selftest.efi with `channels=1` (the fixture
shell), `sshloglevel=debug` (every rekey line is DEBUG, as sshd logs
rekeying at debug only) and rekeylimit=65536. All twelve share one boot, in
the bash's order; each starts from its own mark and waits for its
connection's principal release before its counts are read.

  rekey-control     THE CONTROL for the peer's engine: `--tamper hash` (the
                    first exchange's KEXINITs hashed) must fail the
                    signature check, `--tamper sid` (this exchange's H as
                    the session id) must kill the connection -- so the
                    engine's own checks are seen to fail before any of its
                    passes is trusted
  peer-rekey-then-data
                    two peer-started exchanges, an echo answered after each
  data-after-peer-kexinit
                    KEXINIT, then CHANNEL_DATA and SERVICE_REQUEST before
                    KEX_ECDH_INIT: the data reaches the shell (its echo
                    arrives after the server's NEWKEYS), SERVICE_REQUEST
                    draws UNIMPLEMENTED, the exchange completes
  server-rekey-crossing
                    the server's inbound count crosses the limit inside a
                    96 KB pour that the peer's KEXINIT follows in the
                    stream: both KEXINITs cross on the wire, ONE exchange
  rekey-under-backpressure
                    a zero-window channel holding queued output, a
                    server-started rekey (IGNOREs carry the inbound count
                    over), then the adjust drains it all
  in-flight-across-switch
                    CHANNEL_DATA sealed under the old key and NEWKEYS in
                    ONE write: delivered
  second-kexinit-while-active
                    a second KEXINIT mid-exchange: UNIMPLEMENTED naming it,
                    the exchange completes
  held-on-the-wire  1 MB of shell output across several server-started
                    exchanges, each holding output, under the wire check
  wrong-guess-rekey a rekey KEXINIT with a wrong guess and the guessed
                    packet: that packet is dropped, the exchange completes
  kex-replied-guard a second KEX_ECDH_INIT after the REPLY: UNIMPLEMENTED,
                    the exchange completes
  held-flush-pause  the peer's KEXINIT, then 3500 CHANNEL_OPENs whose
                    refusals are held, then the exchange: the held flush
                    takes the queue past TXQ_HIGH, input pauses, and
                    resumes on the send completion that brings it under
                    TXQ_LOW; the completion says backpressure held it
  held-cap          the peer's KEXINIT, then 8000 CHANNEL_OPENs and never
                    its KEX_ECDH_INIT: the held replies pass 128 KiB and the
                    connection is dropped -- logged, no leak, no crash

Ported from test-ssh-rekey-hostile-qemu.sh.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

import pytest

from axltest import Guest
from axltest.ssh import peer_tool
from axltest.ssh_channel import OPENED, RCPT, got91
from axltest.ssh_rekey import (DBG, DONE_TAIL, HELD_TAIL, OURS_TAIL, PEER_TAIL, TX_PAUSE_TAIL,
                               TX_RESUME_TAIL, tx_pause_audit, tx_pause_seen)
from axltest.ssh_selftest import (SelftestServer, chan_adjust, chan_data, chan_open, exec_req,
                                  nsum)

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.builds("ssh-server-selftest", "tools")]

REKEY_LIMIT = 65536
# Seconds each scenario may take, summed into the fixture's deadline.
# Measured 2026-10-09, standalone: every scenario 0-3 s on aa64 (TCG), 0-2 s
# on x64 -- the peer's pure-Python crypto and the logins, not the guest.
# Each budget is at least twice its measurement and at least 3 s.
BUDGETS = {"rekey-control": 4, "peer-rekey-then-data": 3, "data-after-peer-kexinit": 3,
           "server-rekey-crossing": 4, "rekey-under-backpressure": 6,
           "in-flight-across-switch": 3, "second-kexinit-while-active": 3,
           "held-on-the-wire": 6, "wrong-guess-rekey": 3, "kex-replied-guard": 3,
           "held-flush-pause": 8, "held-cap": 8}

DONE_RE = DBG + DONE_TAIL
PEER_RE = DBG + PEER_TAIL
OURS_RE = DBG + OURS_TAIL
HELD_RE = DBG + HELD_TAIL
SERVER_REKEYED = "peer: rekeyed, started by the server"
ECHO_LEN = 11   # the line shell's answer to `echo T`, T one character


def refused_re(msg: int) -> str:
    return DBG + f"rekey: message {msg} refused mid-exchange"


def echo_line(t: str) -> str:
    """The line shell's answer to `echo T`: the input echoed, CRLF, T, CRLF."""
    return f'peer: data out "echo {t}\\r\\n{t}\\r\\n"'


def text_lines(text: str) -> list[str]:
    return text.rstrip("\n").split("\n")


def last_field_but(line: str, back: int) -> int:
    """awk's $(NF-back+1) + 0: the field's leading digits, 0 when none."""
    f = line.split()
    m = re.match(r"[0-9]+", f[-back]) if len(f) >= back else None
    return int(m.group()) if m else 0


def tx_lines(lines: list[str]) -> list[str]:
    """The pause and resume lines from `tx:` on, for a reader of a failed run."""
    rx = re.compile(r"tx: (pausing input|input resumes).*")
    return [m.group() for m in map(rx.search, lines) if m is not None]


def disc_tail(line: str) -> str:
    """A `rekey: complete, ...` / `disconnect: ...` / `rekey: held ...` line
    from `rekey:` or `disconnect:` on, a completion cut to its first words."""
    s = re.sub(r"^.*: (rekey|disconnect): ", r"\1: ", line)
    return re.sub(r"^(rekey: complete), .*", r"\1", s)


@pytest.mark.guest("standard")
@pytest.mark.est(40)
def test_rekey_against_hostile_peers(guest: Guest, axl_build: Path, tmp_path: Path) -> None:
    with SelftestServer(guest, axl_build, tmp_path, budgets=BUDGETS, grace=60,
                        extra_args=f"channels=1 sshloglevel=debug rekeylimit={REKEY_LIMIT}") as srv:
        srv.boot()
        check, log = srv.check, srv.guest_log()
        opn = chan_open()
        shell_req = peer_tool("chan-req-hex", "--recipient", "@", "--name", "shell", "--want", "1")
        shell_start = f"send:90:{opn},expect:91,send:98:{shell_req},expect:99,expect:93"

        def peer(name: str, script: str, *extra: str) -> tuple[int, str]:
            return srv.peer("login", "--user", "pwuser", "--password", srv.passwords["pwuser"],
                            "--script", script, *extra, name=name, timeout=90)

        def shell_transcript(rc: int, text: str, want: int, *lines: str) -> bool:
            """Exactly: authenticated, the shell's start, then @lines; exit @want."""
            return rc == want and text_lines(text) == [
                "peer: authenticated", OPENED, got91(text), "peer: sent 98 seq=3",
                "peer: got 99", "peer: got 93 bytes=2097152", *lines]

        def without_server_rekeys(text: str) -> list[str]:
            return [ln for ln in text_lines(text) if ln != SERVER_REKEYED]

        def n(m: int, regex: str) -> int:
            return log.match_since(m, regex)

        def settled(m: int, label: str) -> None:
            # The connection's principal release is the last line it prints,
            # so its rekey lines are all in the log by then.
            check(f"{label}: the connection ended and released its principal",
                  log.wait_since(m, 1, 10, "SERVER: PRINCIPAL-RELEASED"))

        def took(label: str, t0: float) -> None:
            print(f"  {label} took {time.monotonic() - t0:.0f}s")

        # --- rekey-control ---
        # `--tamper hash` hashes the FIRST exchange's two KEXINITs -- what a
        # peer that never replaced them would hash -- and the server's
        # signature, made over THIS exchange's, must not verify. `--tamper
        # sid` derives the new keys with this exchange's H where the ORIGINAL
        # session id belongs: both sides then send under keys the other does
        # not hold, and the server ends it on the peer's first packet.
        t0, m = time.monotonic(), log.mark()
        rc, text = peer("tamper-hash", f"{shell_start},rekey", "--tamper", "hash")
        check("rekey-control: a rekey hashed over the first exchange's KEXINITs fails the host "
              "signature (exit 6)", shell_transcript(rc, text, 6, "peer: bad host signature"),
              f"exit {rc}")
        rc, text = peer("tamper-sid", f"{shell_start},rekey,send:94:{chan_data('echo s\r')},"
                        f"expectdata:{ECHO_LEN}", "--tamper", "sid")
        print(f"  rekey-control: --tamper sid ended with rc {rc}: {text_lines(text)[-1]}")
        check("rekey-control: keys derived with the wrong session id end the connection "
              "(exit 3 or 4, never 0)", rc in (3, 4), f"exit {rc}")
        check("rekey-control: both connections ended and released their principals",
              log.wait_since(m, 2, 10, "SERVER: PRINCIPAL-RELEASED"))
        ends = [disc_tail(ln) for ln in log.since(m)
                if re.fullmatch(DBG + r"(rekey: complete, .*|disconnect: .*)", ln)]
        check("rekey-control: ...the server's side: the exchange completed, then the peer's "
              "first packet under its keys ended it",
              ends == ["rekey: complete", "disconnect: protocol error"], f"{ends}")
        took("rekey-control", t0)

        # --- peer-rekey-then-data ---
        t0, m = time.monotonic(), log.mark()
        rc, text = peer("peer-rekey",
                        f"{shell_start},rekey,send:94:{chan_data('echo a\r')},"
                        f"expectdata:{ECHO_LEN},rekey,send:94:{chan_data('echo b\r')},"
                        f"expectdata:{ECHO_LEN},send:97:{RCPT},expect:97")
        settled(m, "peer-rekey-then-data")
        check("peer-rekey-then-data: two exchanges, an echo answered after each",
              shell_transcript(rc, text, 0, "peer: rekeyed, started by us",
                               "peer: sent 94 seq=0", echo_line("a"),
                               "peer: rekeyed, started by us",
                               "peer: sent 94 seq=0", echo_line("b"),
                               "peer: sent 97 seq=1", "peer: got 97"), f"exit {rc}")
        got = (n(m, PEER_RE), n(m, DONE_RE), n(m, OURS_RE))
        check("peer-rekey-then-data: the server saw both started by the peer and completed both",
              got == (2, 2, 0), f"peer/done/ours {got}")
        took("peer-rekey-then-data", t0)

        # --- data-after-peer-kexinit ---
        # sshd processes the data -- its kex resets only the 1-49 dispatch
        # entries -- and the shell's echo of it is HELD behind the server's
        # KEXINIT, so it arrives after the server's NEWKEYS (the wire check
        # enforces that). SERVICE_REQUEST is a transport message outside the
        # exchange's set: UNIMPLEMENTED naming its seq, sent at once (a
        # transport message is not held), and the connection goes on.
        t0, m = time.monotonic(), log.mark()
        svc = f"{len('ssh-userauth'):08x}{b'ssh-userauth'.hex()}"
        rc, text = peer("data-after",
                        f"{shell_start},kexinit,send:94:{chan_data('echo y\r')},send:5:{svc},"
                        f"rekey,expect:3,expectdata:{ECHO_LEN},send:94:{chan_data('echo z\r')},"
                        f"expectdata:{ECHO_LEN},send:97:{RCPT},expect:97")
        settled(m, "data-after-peer-kexinit")
        check("data-after-peer-kexinit: the data was processed, SERVICE_REQUEST drew "
              "UNIMPLEMENTED (its seq), the exchange completed, the session goes on",
              shell_transcript(rc, text, 0, "peer: sent 20 seq=4",
                               "peer: sent 94 seq=5", "peer: sent 5 seq=6",
                               "peer: rekeyed, started by us", "peer: got 3 seq=6",
                               echo_line("y"), "peer: sent 94 seq=0", echo_line("z"),
                               "peer: sent 97 seq=1", "peer: got 97"), f"exit {rc}")
        got = (n(m, refused_re(5)), n(m, PEER_RE), n(m, DONE_RE))
        check("data-after-peer-kexinit: the guest refused message 5 mid-exchange, once, and "
              "completed one exchange the peer started", got == (1, 1, 1),
              f"refused/peer/done {got}")
        took("data-after-peer-kexinit", t0)

        # --- server-rekey-crossing ---
        # Both KEXINITs in flight at once. The peer pours 96 KB into `sink`
        # and writes its KEXINIT right behind it; the server's INBOUND count
        # passes 65536 inside the pour, so it sends its own KEXINIT before it
        # reads the peer's -- and the peer has sent its own before reading
        # the server's. Each side then takes the other's as the answer
        # (sshd's kex_input_kexinit sends its own only if not already sent):
        # ONE exchange, started by the server's count, none by the peer's.
        t0, m = time.monotonic(), log.mark()
        sink = nsum("x", 98304)
        sink_report = f"\nsink 98304 {sink}\n"
        rc, text = peer("crossing",
                        f"send:90:{opn},expect:91,send:98:{exec_req('sink')},expect:99,"
                        f"expect:93,pour:98304:16384,kexinit,rekey,send:96:{RCPT},"
                        f"expectdata:{len(sink_report)},expect:98,"
                        f"expect:96,expect:97,send:97:{RCPT}")
        settled(m, "server-rekey-crossing")
        check("server-rekey-crossing: the pour, the crossed KEXINITs, one exchange, then the "
              "sink's count of every byte",
              rc == 0 and text_lines(text) == [
                  "peer: authenticated", OPENED, got91(text), "peer: sent 98 seq=3",
                  "peer: got 99", "peer: got 93 bytes=2097152",
                  "peer: poured 98304 in 6 packets seqs=4..9", "peer: sent 20 seq=10",
                  "peer: rekeyed, started by us", "peer: sent 96 seq=0",
                  f'peer: data out "\\nsink 98304 {sink}\\n"',
                  "peer: got 98 name=exit-status want=0 rest=00000000",
                  "peer: got 96", "peer: got 97", "peer: sent 97 seq=1"], f"exit {rc}")
        cr_in = sum(1 for ln in log.since(m)
                    if re.fullmatch(OURS_RE, ln) and last_field_but(ln, 2) > REKEY_LIMIT)
        got = (n(m, OURS_RE), cr_in, n(m, PEER_RE), n(m, DONE_RE))
        check(f"server-rekey-crossing: exactly one exchange, the server's (on its inbound count, "
              f"{cr_in}), none started by the peer's KEXINIT", got == (1, 1, 0, 1),
              f"ours/on-inbound/peer/done {got}")
        took("server-rekey-crossing", t0)

        # --- rekey-under-backpressure ---
        # A channel opened with window 0: the shell's `flood 300000` queues
        # up to the per-channel limit and nothing can leave. Five 16,000-byte
        # IGNOREs carry the server's INBOUND count past the limit, so the
        # server starts an exchange with that output stuck behind a closed
        # window; the exchange must complete anyway (`rekey:server` waits for
        # and answers it), and only then does the peer's adjust let all of
        # it out, exact.
        t0, m = time.monotonic(), log.mark()
        rc, text = peer("backpressure",
                        f"send:90:{chan_open(window=0, maxpkt=16384)},expect:91,"
                        f"send:98:{shell_req},expect:99,expect:93,"
                        f"send:94:{chan_data('flood 300000\r')},hold:1,"
                        f"burst:5:2:{'00' * 16000},rekey:server,"
                        f"send:93:{chan_adjust(1048576)},expectsum:300014,"
                        f"send:97:{RCPT},expect:97")
        settled(m, "rekey-under-backpressure")
        bp_more = text_lines(text).count(SERVER_REKEYED)
        print(f"  backpressure: {bp_more} exchange(s) the server started, the peer's lines")
        check("rekey-under-backpressure: the server's exchange completed with the window shut, "
              "then the adjust drained all 300014 bytes",
              rc == 0 and without_server_rekeys(text) == [
                  "peer: authenticated", OPENED, got91(text), "peer: sent 98 seq=3",
                  "peer: got 99", "peer: got 93 bytes=2097152", "peer: sent 94 seq=4",
                  "peer: sent burst 5 x 2 seqs=5..9", "peer: sent 93 seq=0",
                  f"peer: sum out=300014 err=0 sha256={nsum('x', 300000, 'flood 300000\r\n')}",
                  "peer: sent 97 seq=0", "peer: got 97"], f"exit {rc}")
        sl = log.since(m)
        bp_first = next((i for i, ln in enumerate(sl, 1) if re.fullmatch(DONE_RE, ln)), None)
        bp_flood = next((i for i, ln in enumerate(sl, 1) if ln == "SERVER: FLOOD-DONE 300000"),
                        None)
        # The first start's own counts: " B bytes out, I in" with I past the
        # limit is what "on its inbound count" means.
        bp_in = next((last_field_but(ln, 2) for ln in sl if re.fullmatch(OURS_RE, ln)), None)
        check(f"rekey-under-backpressure: the first exchange was the server's, on its inbound "
              f"count ({bp_in} in), and completed before the flood could finish (lines "
              f"{bp_first} < {bp_flood})",
              bp_first is not None and bp_flood is not None and bp_first < bp_flood
              and n(m, PEER_RE) == 0 and bp_in is not None and bp_in > REKEY_LIMIT)
        got = (n(m, OURS_RE), n(m, DONE_RE))
        check(f"rekey-under-backpressure: every exchange the server started completed, and the "
              f"peer answered each ({bp_more} after the first)",
              got[0] == got[1] == bp_more, f"ours/done {got}")
        took("rekey-under-backpressure", t0)

        # --- in-flight-across-switch ---
        # After the server's REPLY the peer seals CHANNEL_DATA under its OLD
        # key and NEWKEYS right behind it, in ONE write -- a legal order, a
        # pipelining client's. The server must open the data with the old
        # key (its staged one is for after the peer's NEWKEYS) and deliver it.
        t0, m = time.monotonic(), log.mark()
        rc, text = peer("in-flight",
                        f"{shell_start},kexinit,rekey:reply,batch:94:{chan_data('echo w\r')}+21:,"
                        f"rekey,expectdata:{ECHO_LEN},send:94:{chan_data('echo v\r')},"
                        f"expectdata:{ECHO_LEN},send:97:{RCPT},expect:97")
        settled(m, "in-flight-across-switch")
        check("in-flight-across-switch: data sealed under the old key just before NEWKEYS was "
              "delivered",
              shell_transcript(rc, text, 0, "peer: sent 20 seq=4",
                               "peer: rekey reply verified", "peer: sent batch 94+21 seqs=6..7",
                               "peer: rekeyed, started by us", echo_line("w"),
                               "peer: sent 94 seq=0", echo_line("v"),
                               "peer: sent 97 seq=1", "peer: got 97"), f"exit {rc}")
        got = (n(m, PEER_RE), n(m, DONE_RE))
        check("in-flight-across-switch: one exchange, the peer's, completed", got == (1, 1),
              f"peer/done {got}")
        took("in-flight-across-switch", t0)

        # --- second-kexinit-while-active ---
        # sshd: kex_input_kexinit sets the KEXINIT entry to kex_protocol_error
        # (kex.c:623), which answers UNIMPLEMENTED and, outside the strict
        # initial exchange, goes on. The first KEXINIT is the one hashed.
        t0, m = time.monotonic(), log.mark()
        rc, text = peer("second-kexinit",
                        f"{shell_start},kexinit,kexinit,rekey,expect:3,"
                        f"send:94:{chan_data('echo k\r')},expectdata:{ECHO_LEN},"
                        f"send:97:{RCPT},expect:97")
        settled(m, "second-kexinit-while-active")
        check("second-kexinit-while-active: UNIMPLEMENTED names the second KEXINIT, and the "
              "exchange completes",
              shell_transcript(rc, text, 0, "peer: sent 20 seq=4", "peer: sent 20 seq=5",
                               "peer: rekeyed, started by us", "peer: got 3 seq=5",
                               "peer: sent 94 seq=0", echo_line("k"),
                               "peer: sent 97 seq=1", "peer: got 97"), f"exit {rc}")
        got = (n(m, refused_re(20)), n(m, DONE_RE))
        check("second-kexinit-while-active: the guest refused message 20 mid-exchange, once, "
              "and completed one exchange", got == (1, 1), f"refused/done {got}")
        took("second-kexinit-while-active", t0)

        # --- held-on-the-wire ---
        # 1 MB of shell output against the 64 KB limit: the server starts
        # exchange after exchange from its SEND path, so each holds the
        # packet whose sending started it (and whatever else it produces)
        # until its NEWKEYS. The peer answers each as ssh(1) would, mid-read,
        # under the wire check. Holding is REQUIRED, not assumed: at least
        # one exchange must have sealed held output. 1 MB, not 300 KB: no
        # exchange starts while one runs, and the output held during one is
        # sent -- and counted -- under the NEXT key, so a slower exchange
        # absorbs more and the count falls with load. 300 KB gave 2 under a
        # full suite; 1 MB still gives ~6, twice the floor. (2026-11-17)
        t0, m = time.monotonic(), log.mark()
        rc, text = peer("held-wire",
                        f"{shell_start},send:94:{chan_data('flood 1000000\r')},"
                        f"expectsum:1000015,send:97:{RCPT},expect:97")
        settled(m, "held-on-the-wire")
        hw_peer = text_lines(text).count(SERVER_REKEYED)
        hw_ours, hw_done, hw_held = n(m, OURS_RE), n(m, DONE_RE), n(m, HELD_RE)
        print(f"  held-on-the-wire: the server started {hw_ours}, completed {hw_done}, "
              f"{hw_held} holding output; the peer answered {hw_peer}")
        check("held-on-the-wire: no message 50+ (or 5, 6, 7) crossed the wire inside any of "
              "the server's exchanges; output exact",
              rc == 0 and without_server_rekeys(text) == [
                  "peer: authenticated", OPENED, got91(text), "peer: sent 98 seq=3",
                  "peer: got 99", "peer: got 93 bytes=2097152", "peer: sent 94 seq=4",
                  f"peer: sum out=1000015 err=0 sha256="
                  f"{nsum('x', 1000000, 'flood 1000000\r\n')}",
                  "peer: sent 97 seq=0", "peer: got 97"], f"exit {rc}")
        check(f"held-on-the-wire: at least 3 exchanges, all the server's, all completed, each "
              f"answered by the peer ({hw_ours} / {hw_done} / {hw_peer})",
              hw_ours >= 3 and hw_done == hw_ours and hw_peer == hw_ours
              and n(m, PEER_RE) == 0)
        check(f"held-on-the-wire: an exchange held output and sealed it after its NEWKEYS "
              f"({hw_held})", hw_held >= 1)
        took("held-on-the-wire", t0)

        # --- wrong-guess-rekey ---
        # first_kex_packet_follows set and a guess the server rejects (a
        # method it lacks listed first), and the guessed packet behind it: a
        # type-30 group14 KEXDH_INIT. RFC 4253 section 7 and sshd
        # (dispatch_skip_packets, kex.c kex_choose_conf) drop exactly that
        # one packet; taken as a KEX_ECDH_INIT it is malformed and would end
        # the connection. The real KEX_ECDH_INIT follows and completes it.
        t0, m = time.monotonic(), log.mark()
        rc, text = peer("wrong-guess",
                        f"{shell_start},kexinit:guess,rekey,send:94:{chan_data('echo g\r')},"
                        f"expectdata:{ECHO_LEN},send:97:{RCPT},expect:97")
        settled(m, "wrong-guess-rekey")
        check("wrong-guess-rekey: the guessed packet was dropped and the exchange completed",
              shell_transcript(rc, text, 0, "peer: sent 20 seq=4", "peer: sent 30 seq=5",
                               "peer: rekeyed, started by us", "peer: sent 94 seq=0",
                               echo_line("g"), "peer: sent 97 seq=1", "peer: got 97"),
              f"exit {rc}")
        got = (n(m, PEER_RE), n(m, DONE_RE),
               n(m, DBG + r"rekey: message [0-9]+ refused mid-exchange"))
        check("wrong-guess-rekey: one exchange, the peer's, completed; nothing refused",
              got == (1, 1, 0), f"peer/done/refused {got}")
        took("wrong-guess-rekey", t0)

        # --- kex-replied-guard ---
        # sshd re-arms the message as kex_protocol_error on RECEIPT of the
        # first INIT (kexgen.c:288), so the second is UNIMPLEMENTED and the
        # exchange goes on. Here that is the kex_replied guard; without it
        # the second INIT would be a second do_kex on a connection with a key
        # already staged.
        t0, m = time.monotonic(), log.mark()
        rc, text = peer("kex-replied",
                        f"{shell_start},kexinit,rekey:reply,send:30:00000020{'1' * 64},rekey,"
                        f"expect:3,send:94:{chan_data('echo r\r')},expectdata:{ECHO_LEN},"
                        f"send:97:{RCPT},expect:97")
        settled(m, "kex-replied-guard")
        check("kex-replied-guard: the second KEX_ECDH_INIT drew UNIMPLEMENTED naming it, and the "
              "exchange completed",
              shell_transcript(rc, text, 0, "peer: sent 20 seq=4",
                               "peer: rekey reply verified", "peer: sent 30 seq=6",
                               "peer: rekeyed, started by us", "peer: got 3 seq=6",
                               "peer: sent 94 seq=0", echo_line("r"),
                               "peer: sent 97 seq=1", "peer: got 97"), f"exit {rc}")
        got = (n(m, refused_re(30)), n(m, DONE_RE))
        check("kex-replied-guard: the guest refused message 30 mid-exchange, once, and "
              "completed one exchange", got == (1, 1), f"refused/done {got}")
        took("kex-replied-guard", t0)

        # --- held-flush-pause ---
        # The one way the queue gets past TXQ_HIGH after our NEWKEYS, made on
        # purpose: the peer's KEXINIT, 3500 CHANNEL_OPENs of a type nobody
        # serves -- each refusal HELD (21 bytes with its length prefix,
        # 73,500 in all, under REKEY_HELD_MAX) -- then its KEX_ECDH_INIT. Our
        # NEWKEYS flushes them: 44 bytes each on the wire, ~154,000, past
        # TXQ_HIGH, so pump pauses input with the peer's NEWKEYS still to
        # come, and resumes once the peer reads the queue under TXQ_LOW.
        # Deterministic, so it is where the pause audit's rules are shown to
        # SEE a pause and a resume (they judge test_ssh_rekey.py's runs,
        # which on a well-behaved server never pause), and where the
        # completion's backpressure witness is pinned.
        #
        # DETERMINISTIC ON ONE TRANSPORT PROPERTY: pump pauses only if, when
        # it next runs, the 154,232-byte run is still in flight -- its send
        # completes only once the peer has read most of it (~90 KB, the part
        # past TcpDxe's send buffer). A transport that took the whole send at
        # once would complete it at once, the queue would be under TXQ_LOW
        # before pump looked, and there would be no pause: then "input paused
        # once" fails here, loudly, rather than the audits passing for having
        # seen nothing.
        t0, m = time.monotonic(), log.mark()
        nosuch = peer_tool("open-hex", "--type", "nosuch")
        rc, text = peer("held-pause", f"kexinit,flood:3500:90:{nosuch},rekey,expectn:3500:92")
        settled(m, "held-flush-pause")
        sl = log.since(m)
        # TXQ_LOW, AXL_SSH_PACKET_MAX and test_ssh_rekey.py's ADJ_SLACK.
        a = tx_pause_audit(sl, 65536, 35000, 2048)
        hp_pauses, hp_resumes = n(m, DBG + TX_PAUSE_TAIL), n(m, DBG + TX_RESUME_TAIL)
        seen = tx_pause_seen(sl)
        print(f"  held-flush-pause: rc {rc}; {hp_pauses} pause(s), {hp_resumes} resume(s) on a "
              f"completion; {';'.join(tx_lines(sl))}")
        check("held-flush-pause: the exchange completed and every refusal arrived (rc 0, "
              "3500 x 92)",
              rc == 0 and [ln for ln in text_lines(text) if ln != "peer: wrote 3500 x 90"] == [
                  "peer: authenticated", "peer: sent 20 seq=2",
                  "peer: writing 3500 x 90 seqs=3..3502", "peer: rekeyed, started by us",
                  "peer: got 3500 x 92"], f"exit {rc}")
        check("held-flush-pause: input paused once and resumed once, on a send completion",
              (hp_pauses, hp_resumes) == (1, 1), f"{hp_pauses}/{hp_resumes}")
        check(f"held-flush-pause: every line the pause audit read carried its numbers "
              f"({a.unparsed} did not)", a.unparsed == 0)
        check(f"held-flush-pause: the pause audit matched the pause and the resume "
              f"({a.pauses}/{a.resumes} against {seen})", (a.pauses, a.resumes) == seen)
        check(f"held-flush-pause: the pause came from the held flush, and the resume on the "
              f"completion that took the queue under TXQ_LOW ({a.bad_pause}, {a.bad_resume} not)",
              a.bad_pause == 0 and a.bad_resume == 0)
        got = (n(m, DBG + r"rekey: complete, .*, input held by backpressure"), n(m, DONE_RE))
        check("held-flush-pause: the completion names backpressure as what held its input",
              got == (1, 1), f"backpressure/done {got}")
        took("held-flush-pause", t0)

        # --- held-cap ---
        # The 128 KiB bound on held output (REKEY_HELD_MAX, axl-ssh-server.c),
        # which sshd does not have. The peer sends its KEXINIT -- the server
        # answers and holds from there -- then 8000 CHANNEL_OPENs of a type
        # nobody serves, and its KEX_ECDH_INIT only queues behind them, so
        # the cap is reached first. Each open draws a held
        # CHANNEL_OPEN_FAILURE, 21 bytes with its length prefix, so the
        # 6,242nd passes the bound and the server drops the connection.
        # Logged, at DEBUG; finish()'s leak and heap verdicts cover what the
        # drop freed.
        #
        # A LEGITIMATE CLIENT CANNOT REACH THIS. OpenSSH queues its own
        # non-kex output from its KEXINIT until its NEWKEYS
        # (ssh_packet_send2), so the only replies a conforming client can
        # make the server hold are to what it sent before it saw the server's
        # KEXINIT -- bounded by the server's own window, a few small adjusts
        # and replies.
        t0, m = time.monotonic(), log.mark()
        rc, text = peer("held-cap", f"kexinit,flood:8000:90:{nosuch},rekey")
        settled(m, "held-cap")
        print(f"  held-cap: rc {rc}, last line: {text_lines(text)[-1]}")
        check("held-cap: the peer was cut off mid-exchange (rc 4, `peer: closed`)",
              rc == 4 and [ln for ln in text_lines(text) if ln != "peer: wrote 8000 x 90"] == [
                  "peer: authenticated", "peer: sent 20 seq=2",
                  "peer: writing 8000 x 90 seqs=3..8002", "peer: closed"], f"exit {rc}")
        cap = DBG + "rekey: held output past 131072 bytes"
        ends = [disc_tail(ln) for ln in log.since(m)
                if re.fullmatch(DBG + r"(rekey: held output past 131072 bytes|disconnect: .*)",
                                ln)]
        check("held-cap: the guest logged the bound, once, and then ended the connection",
              n(m, cap) == 1
              and ends == ["rekey: held output past 131072 bytes", "disconnect: protocol error"],
              f"{ends}")
        check("held-cap: the exchange never completed", n(m, DONE_RE) == 0)
        took("held-cap", t0)

        srv.finish()
