"""AxlSsh userauth (publickey and password), graded by a real ssh(1).

WHY ssh(1): the same argument as the transport test. A signature scheme we
implement self-consistently verifies against itself and against nothing
else; RFC 4252 section 7's signed blob has six length-prefixed fields and a
session id, and being wrong in any of them still round-trips through our own
code. OpenSSH does not agree with a blob we got wrong.

THE KEY-LIST CHECK IS THE POINT. Spec section 9 originally said any failed
auth attempt costs the connection. `ssh -i bad -i good` is what proves that
reading was wrong and the amended one is right: OpenSSH offers candidate keys
in sequence on ONE connection and never reconnects, so a server that drops
on the first miss cannot log in a user whose good key is second.

THE BOOT RUNS THE SHIPPED PENALTIES, and every connection comes from one
address with nothing exempt -- so the ORDER below is load-bearing (see the
note above the password scenarios). The fixture's own finish signal is its
control port, not an ssh connection, which is why the teardown checks cost no
penalty: this suite now waits for SERVER: DONE and grades the shutdown the
bash version left out.

sshloglevel=debug for the whole boot: the transmit checks count the server's
per-send DEBUG line ("tx: F frames, B bytes"), and at the library's default
level a DEBUG line is not demoted in the guest log, it is ABSENT. Nothing
else is loosened by it -- the audit count matches "ssh: Failed", which the
rate limiter's DEBUG copies ("ssh:log_audit:<line>:") do not.

No key material is committed: both pairs are made per run, and only the
public half of one reaches the guest.

Ported from test-ssh-auth-qemu.sh.
"""
from __future__ import annotations

import re
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from axltest import Guest
from axltest.ssh import PEER, peer_tool, ssh_keypair
from axltest.ssh_selftest import (CAP_LINE, ENDED_RE, HOST_AS_SEEN, SUCCESS_PW_RE, SUCCESS_RE,
                                  GuestLog, SelftestServer, transcript_is)

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.builds("ssh-server-selftest", "tools")]

# Seconds each part may take, summed (with the base) into the fixture's
# deadline -- 90 s, the bash's.
BUDGETS = {"peer": 15, "publickey": 20, "password": 25}
# "-": the SHIPPED penalties (authfail 5 s, refused once over 15 s) and no
# exempt source. The fixture takes no "-" for the login grace, so it is given
# the shipped value, AXL_SSH_LOGIN_GRACE_DEFAULT_SEC.
SHIPPED = "-"
SHIPPED_GRACE = 60
EXTRA_ARGS = "sshloglevel=debug"

# The post-auth boundary: this boot installs no channel hooks, so a session
# open is refused as UNKNOWN_CHANNEL_TYPE -- the WHOLE line ssh(1) prints for
# our reason code (the description is empty, so it ends with ": ").
OPEN_REFUSED = r"channel 0: open failed: unknown channel type: \s*"
CHANGE_BANNER = "password change required: use the web UI"
# The audit log, guest-side (10.0.2.2 is the host as the guest sees it).
SRC = re.escape(HOST_AS_SEEN)
AUDIT_FAILED = re.compile(rf"ssh: Failed .* for .* from {SRC} port [0-9]")
AUDIT_PK_OK = re.compile(rf"ssh: Accepted publickey for root from {SRC} port [0-9]")
AUDIT_PW_OK = re.compile(rf"ssh: Accepted password for pwuser from {SRC} port [0-9]")
AUDIT_PW_CAP = (rf"[0-9:.]+ \[INFO\]  ssh: maximum authentication attempts exceeded for pwuser "
                rf"from {SRC} port [0-9]+")
# The server's per-send DEBUG line; its prefix carries the function and
# source line, which move with every edit, so only the tail is compared.
TX_RE = re.compile(r"[0-9:.]+ \[DEBUG\] ssh:[A-Za-z_]+:[0-9]+: (tx: ([0-9]+) frames, [0-9]+ bytes)")
TX_AT_INFO = re.compile(r"\[INFO\] .*tx: [0-9]+ frames, [0-9]+ bytes")
PW_ALLOC_RE = re.compile(r"SERVER: PW-ALLOC ([0-9]+) ([0-9]+) changeme")
# The removed per-packet payload buffer was AXL_SSH_PACKET_MAX (35,000
# bytes). One further packet on a live connection measures ~1,647 bytes
# (+/-144); 10,000 is 6x that and still fails on any packet-sized buffer.
PAYLOAD_REGRESSION_MAX = 10000
# Every generated password is 8 bytes as hex.
PW_LEN = 16


def text_lines(path: Path) -> list[str]:
    """@path's lines, CRs dropped (ssh(1) ends every line CRLF)."""
    return path.read_text(errors="replace").replace("\r", "").split("\n")


def has(path: Path, regex: str | re.Pattern[str]) -> bool:
    """grep -qE: a line of @path holds @regex."""
    rx = re.compile(regex)
    return any(rx.search(ln) for ln in text_lines(path))


def count_whole(path: Path, regex: str) -> int:
    """grep -cxE: the lines of @path that @regex matches whole."""
    rx = re.compile(regex)
    return sum(1 for ln in text_lines(path) if rx.fullmatch(ln))


def tx_tail(lines: list[str]) -> list[str]:
    """The `tx:` lines among @lines, reduced to their pinned tail."""
    return [m.group(1) for ln in lines if (m := TX_RE.fullmatch(ln))]


def tx_frames(tail: str) -> int:
    return int(tail.split()[1])


def pk_ssh(srv: SelftestServer, name: str, *opts: str, user: str = "root") -> Path:
    """One ssh(1) -vvv publickey login running `true`, with every pk_opts
    option but its `-i` (@opts names the keys): its transcript,
    ssh-@name.log, where finish() counts a login."""
    log_path = srv.tmp / f"ssh-{name}.log"
    srv.bounded(f"ssh {name}", 60, ["ssh", "-vvv", *srv.pk_opts()[:-2], *opts,
                                    f"{user}@127.0.0.1", "true"], stdout=log_path)
    return log_path


def after_accept(lines: list[str]) -> list[str]:
    """@lines from the pwuser `Accepted password` record on (the burst's
    USERAUTH_SUCCESS and its replies), or none."""
    for i, ln in enumerate(lines):
        if AUDIT_PW_OK.search(ln):
            return lines[i:]
    return []


def payload_deltas(allocs: list[tuple[int, int]]) -> list[int]:
    """The bytes each further password hook cost on ONE connection, from the
    fixture's cumulative (count, bytes) readings."""
    return [b1 - b0 for (_, b0), (_, b1) in zip(allocs, allocs[1:])]


@pytest.mark.guest("standard")
@pytest.mark.est(80)
def test_userauth_against_a_real_client(guest: Guest, axl_build: Path, tmp_path: Path) -> None:
    missing = [t for t in ("ssh", "ssh-keygen") if shutil.which(t) is None]
    if missing:
        pytest.fail(f"needs {', '.join(missing)} on the host -- OpenSSH is this test's oracle",
                    pytrace=False)
    pw_change = secrets.token_hex(8)
    with SelftestServer(guest, axl_build, tmp_path, budgets=BUDGETS, grace=SHIPPED_GRACE,
                        pen_spec=SHIPPED,
                        exempt=SHIPPED, extra_args=EXTRA_ARGS,
                        extra_creds=[f"changeme:{pw_change}:change"]) as srv:
        srv.boot()
        log = srv.guest_log()
        bad_key = ssh_keypair(tmp_path / "bad").path
        _peer_proofs(srv, log)
        _publickey(srv, log, bad_key)
        _password(srv, log, pw_change)
        srv.finish()


def _peer_proofs(srv: SelftestServer, log: GuestLog) -> None:
    """ssh-peer.py, which later suites are built on, proves it can SEE: its
    own selftest with a failing control, a good password authenticating, a
    wrong one refused, `burst:`/`expectn:` (50 pre-sealed x11 opens in ONE
    sendall draw 50 CHANNEL_OPEN_FAILUREs, and expectn told to expect 82
    refuses the 92s), and kexwait holding a connection after key exchange.

    FIRST, AND FOLLOWED BY A SLEEP: the wrong password accrues 5 s at t0 and
    the kexwait holder 1 s no earlier than t0 + 3, so at most 3 s remain;
    `sleep 4` empties the table and everything after starts clean. The burst
    also yields the transmit-queue checks, from its slice of the guest log."""
    check = srv.check
    pw_ok = srv.passwords["pwuser"]
    r = subprocess.run([sys.executable, "-I", str(PEER), "selftest"], capture_output=True,
                       text=True, timeout=60, check=False)
    check("peer: selftest vectors and control", r.stdout == "selftest: ok\n",
          f"rc {r.returncode}: {r.stdout!r} {r.stderr.strip()!r}")
    m_ok = log.mark()
    rc, out = srv.peer("login", "--user", "pwuser", "--password", pw_ok, name="ok")
    check("peer: a good password authenticates", transcript_is(rc, 0, out, ["peer: authenticated"]),
          f"rc {rc}: {out!r}")
    # The burst's slice starts at ITS `Accepted password` record: this
    # login's must already be in the log, or the slice would start here.
    check("peer: the good login's audit record is in before the burst's slice opens",
          log.wait_since(m_ok, 1, 10, ".*" + AUDIT_PW_OK.pattern + ".*"))
    # The x11 open is RFC 4254 section 6.3.2's whole body, 36 bytes, PRINTED
    # by the peer; checked before use, since b'' would send an empty open the
    # checks below would blame on the server.
    x11 = peer_tool("x11-open-hex")
    if not re.fullmatch(r"[0-9a-f]{72}", x11):
        pytest.fail(f"ssh-peer.py x11-open-hex printed {x11!r} -- want 72 hex characters",
                    pytrace=False)
    m0 = log.mark()
    rc, out = srv.login("burst", f"burst:50:90:{x11},expectn:50:92")
    check("peer: a 50-packet burst draws 50 CHANNEL_OPEN_FAILUREs",
          transcript_is(rc, 0, out, ["peer: authenticated", "peer: sent burst 50 x 90 seqs=2..51",
                                     "peer: got 50 x 92"]), f"rc {rc}: {out!r}")
    # Every reply's tx line precedes its send, so they are in once the peer
    # has read the replies; waited for (bounded) rather than assumed.
    deadline = time.monotonic() + 10
    while (sum(tx_frames(t) for t in tx_tail(after_accept(log.since(m0)))[1:]) < 50
           and time.monotonic() < deadline):
        time.sleep(0.2)
    m1 = log.mark()
    burst = tx_tail(after_accept(log.lines()[m0:m1]))
    rc, out = srv.login("notn", f"burst:2:90:{x11},expectn:2:82")
    check("peer: expectn CONTROL refuses a type it was not told to expect",
          transcript_is(rc, 3, out, ["peer: authenticated", "peer: sent burst 2 x 90 seqs=2..3",
                                     "peer: unexpected 92"]), f"rc {rc}: {out!r}")
    rc, out = srv.peer("login", "--user", "pwuser", "--password", srv.passwords["wrong"],
                       name="bad")
    check("peer: a wrong password is refused", transcript_is(rc, 2, out, ["peer: auth failed"]),
          f"rc {rc}: {out!r}")
    rc, out = srv.peer("kexwait", "--hold", "3", name="kexwait")
    check("peer: kexwait completes key exchange and is held",
          transcript_is(rc, 0, out, ["peer: kex complete", "peer: held rx=0"]),
          f"rc {rc}: {out!r}")
    time.sleep(4)

    # The burst's replies: USERAUTH_SUCCESS alone first (the peer waits for
    # it before bursting), then fifty 44-byte replies in a few sends --
    # exactly 50 frames, none lost, duplicated or borrowed, the largest send
    # carrying at least 10 (about fifteen fit one MSS). Per-packet sending
    # gives fifty lines of 1.
    check(f"tx: USERAUTH_SUCCESS leaves on its own before the burst (got "
          f"{burst[0] if burst else 'none'!r})", burst[:1] == ["tx: 1 frames, 28 bytes"])
    frames = [tx_frames(t) for t in burst[1:]]
    check(f"tx: the burst's replies total exactly 50 frames (got {sum(frames)} in "
          f"{len(frames)} sends)", sum(frames) == 50)
    check(f"tx: the burst's largest send carries at least 10 frames (got {max(frames, default=0)})",
          max(frames, default=0) >= 10)


def _publickey(srv: SelftestServer, log: GuestLog, bad_key: Path) -> None:
    """The query and signed forms, a refused key, the bad-then-good key
    list, GLOBAL_REQUEST from a real client (-R and keepalive) and from the
    peer (want_reply both ways, UNIMPLEMENTED's sequence echo), and ssh(1)'s
    own connection's first two sends."""
    check, tmp = srv.check, srv.tmp
    no_key = srv.pk_opts()[:-2]       # every option but `-i <the good key>`

    def ssh(name: str, *opts: str) -> Path:
        return pk_ssh(srv, name, *opts)

    m0 = log.mark()
    good = ssh("good", "-i", str(srv.key))
    m1 = log.mark()
    bad = ssh("bad", "-i", str(bad_key))
    seq = ssh("seq", "-i", str(bad_key), "-i", str(srv.key))
    # -R: GLOBAL_REQUEST "tcpip-forward" right after auth, refused (AxlSsh
    # opens no forward; ExitOnForwardFailure is off, so the session carries
    # on to the channel open).
    unimpl = ssh("unimpl", "-i", str(srv.key), "-R", "127.0.0.1:0:127.0.0.1:9")
    # keepalive@openssh.com every second for 8 s: still connected when
    # timeout(1) ends it (124).
    keepalive = tmp / "ssh-keepalive.log"
    ka_rc = srv.bounded("ssh keepalive", 30,
                        ["timeout", "8", "ssh", "-vvv", *no_key, "-o", "ServerAliveInterval=1",
                         "-o", "ServerAliveCountMax=2", "-N", "-i", str(srv.key),
                         "root@127.0.0.1"], stdout=keepalive)

    check("query form: ssh(1) reports the server accepted its key",
          has(good, r"Server accepts key: .*/ssh/key ED25519 "))
    check("signed form: authentication succeeded by public key", has(good, SUCCESS_RE))
    check("post-auth boundary: the session channel is refused cleanly",
          count_whole(good, OPEN_REFUSED) == 1)
    check("wrong key: refused, exactly",
          count_whole(bad, r"root@127\.0\.0\.1: Permission denied \(publickey,password\)\.") == 1)
    check("wrong key: never authenticated", not has(bad, SUCCESS_RE))
    check("key list: ssh offering bad then good still authenticates", has(seq, SUCCESS_RE))
    # NOT a server assertion: it guards the premise of the one above -- the
    # bad key really is offered first. If OpenSSH reorders identities, this
    # tells us the amendment check went hollow.
    offers = [ln for ln in text_lines(seq) if "Offering public key: " in ln]
    check("key list PRECONDITION: ssh offered the bad key first",
          bool(offers) and re.search(r"/bad/key ED25519 ", offers[0]) is not None,
          offers[0] if offers else "no offer at all")

    # Measured RED: the pre-P4a server's UNIMPLEMENTED stand-in never reaches
    # the global-request callback, so this line is absent there.
    check("GLOBAL_REQUEST: -R draws a real REQUEST_FAILURE",
          count_whole(unimpl, r"Warning: remote port forwarding failed for listen port 0\s*") == 1)
    check("GLOBAL_REQUEST: the session carries on to the channel open",
          count_whole(unimpl, OPEN_REFUSED) == 1)
    # Does NOT cover the DISCONNECT exclusion (ssh sends type 1 last and
    # closes; a reply is never read): AxlTestSsh's "DISCONNECT is never
    # answered" does.
    n = sum("Received SSH2_MSG_UNIMPLEMENTED for" in ln for ln in text_lines(unimpl))
    check(f"GLOBAL_REQUEST: the -R session draws no UNIMPLEMENTED (got {n})", n == 0)
    check("UNIMPLEMENTED: an ordinary session draws none at all",
          not has(good, "Received SSH2_MSG_UNIMPLEMENTED for"))

    check(f"keepalive: still connected when the client's own timeout ends it (rc={ka_rc})",
          ka_rc == 124)
    check("keepalive: authenticated", has(keepalive, SUCCESS_RE))
    # The discriminator (the rc above is not one: OpenSSH's liveness check
    # is satisfied by ANY reply, the pre-P4a stand-in included).
    n82 = sum("receive packet: type 82" in ln for ln in text_lines(keepalive))
    check(f"keepalive: at least two REQUEST_FAILURE replies (got {n82})", n82 >= 2)
    check("keepalive: the client never reports the server unresponsive",
          not has(keepalive, r"Timeout, server .* not responding"))
    n = sum("Received SSH2_MSG_UNIMPLEMENTED for" in ln for ln in text_lines(keepalive))
    check(f"GLOBAL_REQUEST: the keepalive session draws no UNIMPLEMENTED (got {n})", n == 0)

    # ssh(1) has no way to send an unrecognised message or a GLOBAL_REQUEST
    # with want_reply FALSE: the peer brackets one of each want_reply with
    # two probes (200, 201). Strict KEX restarts the peer's sequence at
    # NEWKEYS, so the first probe is seq 2.
    rc, out = srv.login("unimpl", "send:200,expect:3,global:x@example.org:0,send:201,expect:3,"
                        "global:keepalive@openssh.com:1,expect:82")
    got = out.rstrip("\n").split("\n")
    check("UNIMPLEMENTED: the reply echoes the probe's sequence number",
          got[2:3] == ["peer: got 3 seq=2"], f"rc {rc}: {out!r}")
    # Measured RED: pre-P4a answered every GLOBAL_REQUEST, so this read seq=3.
    check("GLOBAL_REQUEST want_reply 0 is answered by silence", got[5:6] == ["peer: got 3 seq=4"])
    check("GLOBAL_REQUEST want_reply 1 draws REQUEST_FAILURE", got[7:8] == ["peer: got 82"])
    check("UNIMPLEMENTED: the peer's whole transcript, exactly",
          transcript_is(rc, 0, out, ["peer: authenticated", "peer: sent 200 seq=2",
                                     "peer: got 3 seq=2", "peer: sent 80 seq=3",
                                     "peer: sent 201 seq=4", "peer: got 3 seq=4",
                                     "peer: sent 80 seq=5", "peer: got 82"]))

    # ONE TCP SEND CARRIES MANY FRAMES: ssh(1)'s first send is the
    # identification line and KEXINIT together (20 + 200 bytes), its second
    # KEX_ECDH_REPLY with NEWKEYS. Also the control for the burst count: the
    # extraction really sees a multi-frame send.
    sends = tx_tail(log.lines()[m0:m1])
    check(f"tx: ssh(1)'s first send is identification + KEXINIT "
          f"(got {sends[0] if sends else 'none'!r})", sends[:1] == ["tx: 2 frames, 220 bytes"])
    check(f"tx: ssh(1)'s second send is KEX_ECDH_REPLY + NEWKEYS "
          f"(got {sends[1] if len(sends) > 1 else 'none'!r})",
          sends[1:2] == ["tx: 2 frames, 208 bytes"])


def _password(srv: SelftestServer, log: GuestLog, pw_change: str) -> None:
    """The password method, the audit log, the payload buffer.

    THIS SITS EXACTLY ON THE SHIPPED PENALTY THRESHOLD. Four connections
    fail authentication: the bad key above, then pw-bad, pw-change and
    pk-nokey. The first three reach at most 3 x 5 = 15 s, not over 15, so
    pk-nokey is still served -- and it is the LAST ssh connection, so its
    own accrual refuses nothing (the finish signal is the control port).
    Another failing connection before it, or any connection after it, is
    REFUSED at accept with a transcript that has nothing to do with what it
    tested."""
    check, pw = srv.check, srv.passwords
    # NumberOfPasswordPrompts=5, load-bearing: ssh's default 3 equals the
    # server's cap, so a server with NO cap would also show 3 prompts.
    good, good_n = srv.pw_try("ssh-pw-good.log", "pwuser", pw["pwuser"], verbose=True, prompts=5)
    bad, bad_n = srv.pw_try("ssh-pw-bad.log", "pwuser", pw["wrong"], verbose=True, prompts=5)
    # The empty password rides an EXISTING failing connection: a fifth would
    # be refused at accept. It is refused before any hook and takes none of
    # the three cap slots, so the CHANGE_FIRST verdicts land at prompts 2-4.
    change, change_n = srv.pw_try("ssh-pw-change.log", "changeme", pw_change, verbose=True,
                                  prompts=5, empty_first=True)
    nokey = pk_ssh(srv, "pk-nokey", "-i", str(srv.key), user="nokey")

    # pwuser's verdict comes two timer ticks after the hook returned: the
    # ASYNCHRONOUS completion path, end to end.
    check("password: authenticates with an asynchronously delivered verdict",
          SUCCESS_PW_RE.search(good) is not None)
    check(f"password: exactly one prompt for a right password ({good_n})", good_n == 1)
    check("wrong password: never authenticated", SUCCESS_PW_RE.search(bad) is None)
    check(f"wrong password: the server ends the connection after 3 attempts ({bad_n})",
          bad_n == 3)
    check("wrong password: ssh(1) printed the server's DISCONNECT, exactly",
          any(re.fullmatch(CAP_LINE, ln) for ln in bad.split("\n")))
    check("change-required: the banner reaches the client", CHANGE_BANNER in change)
    check("change-required: never authenticated", SUCCESS_PW_RE.search(change) is None)
    # The empty answer went on the wire: four prompts against the three
    # hooks below (PW-ALLOC), so the first was refused BEFORE any hook.
    check(f"empty password PRECONDITION: ssh(1) sent it, then three real ones (prompts "
          f"{change_n})", change_n == 4)
    # A refused publickey PRINCIPAL is an ordinary failure, not forgery.
    check("publickey principal refused: denied, exactly",
          count_whole(nokey, r"nokey@127\.0\.0\.1: Permission denied \(publickey,password\)\.")
          == 1)
    check("publickey principal refused: failure, not disconnect", not has(nokey, ENDED_RE))

    # THE EMPTY PASSWORD, from the GUEST: refused before the hook and refused
    # inside it look the same to a client. The fixture prints PW-LEN on every
    # hook entry (the length only); the positive anchors the negative.
    lines = log.lines()
    check(f"empty password PRECONDITION: the password hook really reports lengths "
          f"(PW-LEN {PW_LEN})", f"SERVER: PW-LEN {PW_LEN}" in lines)
    check("empty password: never reaches the application hook", "SERVER: PW-LEN 0" not in lines)

    # THE INBOUND PAYLOAD BUFFER IS PER CONNECTION: the fixture prints the
    # allocator's cumulative totals on every hook entry, and changeme's three
    # hooks are ONE connection. (The same address every packet is no
    # substitute: free then malloc of 35,000 bytes hands it back.)
    allocs = [(int(m.group(1)), int(m.group(2)))
              for ln in lines if (m := PW_ALLOC_RE.fullmatch(ln))]
    check(f"payload buffer PRECONDITION: three password hooks on one connection "
          f"(got {len(allocs)})", len(allocs) == 3)
    # CONTROL: the graded column is bytes. Every allocation is at least one
    # byte and the mean is tens, so bytes always exceed the count -- and
    # swapping the two columns inverts it.
    check("payload buffer CONTROL: the graded column is bytes, not the allocation count",
          bool(allocs) and all(b > c for c, b in allocs))
    deltas = payload_deltas(allocs)
    check(f"payload buffer: a further packet on one connection costs no 35 KB allocation "
          f"(deltas {deltas})", bool(deltas) and all(d < PAYLOAD_REGRESSION_MAX for d in deltas))

    # THE AUTHENTICATION AUDIT LOG -- the server's record; both method
    # spellings, since drift between them is what an audit consumer trips on.
    check("audit log: a publickey login is recorded with user and source",
          any(AUDIT_PK_OK.search(ln) for ln in lines))
    check("audit log: a password login is recorded with user and source",
          any(AUDIT_PW_OK.search(ln) for ln in lines))
    check("audit log: a FAILURE is recorded", any(AUDIT_FAILED.search(ln) for ln in lines))
    # pw-bad's third wrong password is the first cap this server hits: INFO,
    # no suppressed count, pinned whole.
    check("audit log: the third wrong password's disconnect is recorded, with user and source",
          sum(1 for ln in lines if re.fullmatch(AUDIT_PW_CAP, ln)) == 1)
    # THE RATE LIMIT: eleven refused attempts across six connections; the
    # honest expectation is 1 line in the 60 s window, 3 allows a loaded run
    # crossing a window boundary, and without the limiter it is 11.
    n_fail = sum(1 for ln in lines if AUDIT_FAILED.search(ln))
    check(f"audit log: eleven refused attempts, at most 3 INFO lines (got {n_fail})",
          1 <= n_fail <= 3)
    check("tx: the per-send line is never written at INFO",
          not any(TX_AT_INFO.search(ln) for ln in lines))
