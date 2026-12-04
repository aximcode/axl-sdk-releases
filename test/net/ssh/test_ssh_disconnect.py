"""AxlSsh P5's disconnect hygiene: a DISCONNECT sent on a healthy stream is
DELIVERED, or the connection is reset within AXL_SSH_DISCONNECT_LINGER_MS
(1 s).

Before P5 every DISCONNECT was followed by an abortive close on the same
stack, and the reset raced the packet: ssh(1) printed the reason or
"Connection reset", and the suites that read it had to accept either. Now the
server sends nothing after the DISCONNECT, keeps reading (and discarding)
until the peer hangs up, and resets it then -- or at the bound, if it never
does. So the reason is pinned here EXACTLY.

Scenarios, in run order:
  cap          a wrong password at a cap of 1: ssh(1) prints `Received
               disconnect ...:14: Too many authentication failures` -- sshd's
               own text (auth.c:343) -- and the guest logs the delivery
  change       a CHANGE_FIRST verdict at a cap of 1: the banner AND the
               DISCONNECT both reach ssh(1) (contract review H2)
  brokenflush  a "txfail" hook (cap 1) arms the fixture's seam, which then
               refuses the run carrying the cap's DISCONNECT: a stream that
               lost its last run is reset at once -- no linger -- since the
               peer could not decrypt anything after the hole (review M7)
  cfail        a "txcfail" login arms the seam that reports the COMPLETION of
               the next lingering connection's run as failed; a raw peer then
               provokes a DISCONNECT and never hangs up. The linger ends at
               once in a reset, with no linger line of its own. Not driven by
               ssh(1) at the cap: ssh(1) hangs up the moment it reads the
               DISCONNECT, its FIN can be dispatched before the completion,
               and the seam would then fire on norecv's connection instead
  norecv       a raw peer provokes a DISCONNECT, reads it, never closes: the
               server resets it at the bound -- not before 1 s, not long after
  flood        the same peer writing junk the whole time: input does not move
               the deadline
  close        a raw peer that hangs up 200 ms after reading the DISCONNECT:
               the guest logs it delivered
  earlyfin     the provoking bytes and a FIN in one go: the server still
               sends its DISCONNECT, sees the hang-up, and resets at once
               (contract review H3)
  chandata     an authenticated session streaming output, ended by a protocol
               error: the DISCONNECT arrives behind the output already in
               flight, with its reason, and NOTHING follows it (H2 rule 1)
  evict        16 lingering connections -- the whole connection cap -- then a
               login: the lingerers are the first eviction candidates (M6)
  penalty      on the SECOND server, which penalises this host: a protocol
               error that lingers, then a knock inside its linger second is
               refused -- the penalty accrued at the DISCONNECT (M6)
  free         the server freed (from a password hook) while connections
               linger: they are reset, and the leak verdict stays clean

WHICH LINE A HANG-UP GETS. The guest logs `linger: peer closed after N ms,
disconnect sent` only when the send carrying the DISCONNECT had completed
before the peer's FIN was dispatched -- "sent", not "read": EDK2 completes a
Transmit when it takes the data, and a peer that hangs up within a
millisecond of reading it can race that completion. So the scenarios whose
peer hangs up at once (cap, change, and earlyfin, whose FIN races the same
completion) accept either hang-up line and pin the delivery from the
CLIENT's side; `close`, whose peer waits 200 ms, pins "delivered". What H3
promised is kept: the line is never "delivered" unless the send had completed
first, and the hang-up ends in a reset, never a FIN. What is never right is
the reset at the bound.

RESET, NEVER FIN, IS BY CONSTRUCTION, NOT GRADED. Every exit of the linger is
conn_drop(..., AXL_TEARDOWN_RESET), and QEMU's user network can surface a
guest RST to the host as either a reset or an EOF, so the raw peers cannot
tell them apart; the guarantee is the code's, held by review.

AUTHENTICATED LINGERERS ARE NOT A SCENARIO OF THEIR OWN (review T6(f)):
linger_victim and preauth_count never look at authentication state; what is
authentication-specific -- releasing channels and the principal at the
DISCONNECT -- is chandata's, and its settle.

ONE GUARD, AT THE DROP (final review F2): whether a DISCONNECT lingers is
decided in conn_drop's axl_ssh_linger_due(..., tx_broken). brokenflush fails
if that argument is dropped, and cfail fails if on_sent stops treating a
failed completion on a lingering connection as broken. MP1's own window -- a
run AHEAD of the DISCONNECT that fails between disconnect() and a DEFERRED
drop -- passes through that same call; no fixture stages the deferred drop on
demand (at cap 1 the banner and the DISCONNECT seal into ONE run), so the
predicate's full truth table is AxlTestSsh's (test_ssh_linger_due). MP2 (conn_linger setting
the deadline before conn_release_app) is held by code review, not graded
(final review F13).

The guest runs with sshloglevel=debug: the `linger:` lines are DEBUG, and
each one is graded exactly. They carry their own prefix so that no
`disconnect:` matcher in another suite sees them (contract review M5).

Ported from test-ssh-disconnect-qemu.sh.
"""
from __future__ import annotations

import re
import secrets
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from axltest import Guest
from axltest.ssh import peer_tool
from axltest.ssh_selftest import (CAP_LINE, HOST_AS_SEEN, SelftestServer, chan_open,
                                  exec_req)

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.builds("ssh-server-selftest", "tools")]

# Seconds each scenario may take, summed into the fixture's deadline. The raw
# peers wait at most their --hold; the logins are one key exchange each.
BUDGETS = {"cap": 5, "change": 5, "brokenflush": 6, "cfail": 6, "norecv": 8, "flood": 8,
           "close": 4, "earlyfin": 8, "chandata": 20, "evict": 12, "penalty": 10, "free": 14}
# AUTHFAIL:NOAUTH:GRACE:MIN:MAX. NOAUTH at or above MIN: ONE connection that
# ends unauthenticated activates a penalty -- on the second server, the only
# one that does not exempt this host.
PEN_SPEC = "12:15:10:14:40"
PORT_B = 2223
GRACE_SEC = 60
# maxstartups=16: evict needs all sixteen of its peers ADMITTED, so that the
# connection cap -- not MaxStartups' eviction of silent peers -- is what the
# login meets.
EXTRA_ARGS = f"{PORT_B} {GRACE_SEC} maxpwfail=1 maxstartups=16 channels=1 sshloglevel=debug"

# The guest's DEBUG lines carry "ssh:<function>:<line>: " ahead of the text.
DBG = r".*\[DEBUG\] ssh:[a-z_]+:[0-9]+: "
LINGER_DELIVERED = DBG + r"linger: peer closed after [0-9]+ ms, disconnect sent"
LINGER_RESET = DBG + r"linger: no close within 1000 ms; reset"
LINGER_EVICTED = DBG + r"linger: evicted for a new arrival; reset"
LINGER_FREED = DBG + r"linger: server freed; reset"
ANY_LINGER = DBG + r"linger: .*"
# Either hang-up line (see WHICH LINE A HANG-UP GETS); never the bound.
PEER_CLOSED = DBG + (r"linger: peer closed (after [0-9]+ ms, disconnect sent|before the "
                     r"disconnect was sent)")
PEER_DISC = 'linger: disconnect 2 "protocol error"'

# The bound is 1000 ms from the DISCONNECT; the peer measures from the write
# that provoked it, through QEMU's user network both ways. Not before 900 ms
# (a reset at once is the pre-P5 behaviour); not after 2500 ms (a 1 s bound
# that is not enforced, or a deadline that input moved).
BAND_LO, BAND_HI = 900, 2500


def line_count(text: str, regex: str) -> int:
    """grep -cxE: the lines of @text that @regex matches whole."""
    rx = re.compile(regex)
    return sum(1 for ln in text.split("\n") if rx.fullmatch(ln))


def ended_ms(text: str) -> int:
    """The raw peer's `linger: ended after S s`, in whole ms; -1 if absent."""
    m = re.search(r"^linger: ended after ([0-9.]*) s$", text, re.MULTILINE)
    return int(float(m.group(1)) * 1000) if m and m.group(1) else -1


def wait_file_line(path: Path, line: str, timeout: float) -> bool:
    """Whether @path (a background peer's log) holds the line @line within
    @timeout."""
    deadline = time.monotonic() + timeout
    while True:
        if path.exists() and line in path.read_text(errors="replace").split("\n"):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)


@pytest.mark.guest("standard")
@pytest.mark.est(60)
def test_a_disconnect_is_delivered_or_reset_within_the_bound(guest: Guest, axl_build: Path,
                                                             tmp_path: Path) -> None:
    missing = [t for t in ("ssh", "ssh-keygen") if shutil.which(t) is None]
    if missing:
        pytest.fail(f"needs {', '.join(missing)} on the host", pytrace=False)
    creds = {"changeme": "change", "brokenuser": "txfail", "cfailuser": "txcfail"}
    pw = {u: secrets.token_hex(8) for u in creds}
    with SelftestServer(guest, axl_build, tmp_path, budgets=BUDGETS, grace=GRACE_SEC,
                        pen_spec=PEN_SPEC, extra_args=EXTRA_ARGS, forwards=(PORT_B,),
                        extra_creds=[f"{u}:{pw[u]}:{mode}" for u, mode in creds.items()]) as srv, \
            ThreadPoolExecutor(max_workers=2) as bg:
        srv.boot()
        check, log = srv.check, srv.guest_log()
        port_b = srv.fwd[PORT_B]

        def linger_peer(mode: str, name: str, *, port: int | None = None,
                        hold: int = 6) -> str:
            return srv.probe(f"linger-{mode}", "--hold", str(hold), name=name, port=port)[1]

        def in_band(text: str, lo: int, hi: int) -> bool:
            return lo <= ended_ms(text) <= hi

        # --- cap
        m = log.mark()
        text, prompts = srv.pw_try("cap.log", "pwuser", srv.passwords["wrong"])
        check("cap: one prompt at a cap of 1", prompts == 1, f"{prompts}")
        check("cap: ssh(1) prints the reason, exactly (CAP_LINE)",
              line_count(text, CAP_LINE) == 1)
        check("cap: the guest saw the peer hang up, not the bound",
              log.wait_since(m, 1, 10, PEER_CLOSED))
        check("cap: and no other linger line", log.match_since(m, ANY_LINGER) == 1)

        # --- change: the banner has no final newline, so ssh(1) prints the
        # DISCONNECT's line straight after it -- one line, banner first, is
        # both arriving in order.
        m = log.mark()
        text, _ = srv.pw_try("change.log", "changeme", pw["changeme"])
        check("change: the CHANGE_FIRST banner, then the DISCONNECT, reach ssh(1), exactly",
              line_count(text, "password change required: use the web UI" + CAP_LINE) == 1)
        check("change: the guest saw the peer hang up, not the bound",
              log.wait_since(m, 1, 10, PEER_CLOSED))
        check("change: and no other linger line", log.match_since(m, ANY_LINGER) == 1)

        # --- brokenflush
        m = log.mark()
        text, _ = srv.pw_try("brokenflush.log", "brokenuser", pw["brokenuser"])
        check("brokenflush: the seam refused the run carrying the DISCONNECT "
              "(SERVER: TX-REFUSED)", log.wait_since(m, 1, 10, "SERVER: TX-REFUSED"))
        check("brokenflush: the guest queued the cap's DISCONNECT",
              log.wait_since(m, 1, 5, DBG + "disconnect: Too many authentication failures"))
        time.sleep(2)       # a linger would end at its 1 s bound and say so
        check("brokenflush: no linger on a broken stream", log.match_since(m, ANY_LINGER) == 0)
        check("brokenflush: ssh(1) never read the DISCONNECT", line_count(text, CAP_LINE) == 0)

        # --- cfail: the login arms the seam and ends normally; no connection
        # lingers yet. Named ssh-*.log, with -v: finish() counts its login.
        m = log.mark()
        text, _ = srv.pw_try("ssh-cfail-login.log", "cfailuser", pw["cfailuser"], verbose=True)
        check("cfail: the arming login was let in",
              re.search(r"^Authenticated to 127\.0\.0\.1 ", text, re.MULTILINE) is not None)
        check("cfail: the seam was still armed when the raw peer came (no TX-COMPLETE-FAILED "
              "yet)", log.exact_since(m, "SERVER: TX-COMPLETE-FAILED") == 0)
        # A raw peer that never hangs up: the completion of its DISCONNECT's
        # run cannot be beaten by a FIN, so the seam fires on THIS connection.
        m = log.mark()
        text = linger_peer("norecv", "cfail.log")
        check("cfail: the seam failed the completion of the DISCONNECT's run "
              "(SERVER: TX-COMPLETE-FAILED)",
              log.wait_since(m, 1, 10, "SERVER: TX-COMPLETE-FAILED"))
        check("cfail: the server took the completion as a lost run, exactly",
              log.wait_since(m, 1, 5, DBG + r"tx: send failed \(-1\)"))
        # Whether the peer read the DISCONNECT is not graded: the reset that
        # follows at once can discard the bytes before they leave.
        check(f"cfail: and was reset at once, not at the bound ({ended_ms(text)} ms)",
              in_band(text, 0, BAND_LO - 1))
        check("cfail: no linger line", log.match_since(m, ANY_LINGER) == 0)

        # --- norecv
        m = log.mark()
        text = linger_peer("norecv", "norecv.log")
        check("norecv: the peer read the DISCONNECT, exactly", PEER_DISC in text.split("\n"))
        check(f"norecv: the server closed it inside [{BAND_LO}, {BAND_HI}] ms "
              f"({ended_ms(text)} ms)", in_band(text, BAND_LO, BAND_HI))
        check("norecv: the guest logged the reset at the bound",
              log.wait_since(m, 1, 5, LINGER_RESET))

        # --- flood
        m = log.mark()
        text = linger_peer("flood", "flood.log")
        check("flood: the peer read the DISCONNECT", PEER_DISC in text.split("\n"))
        check(f"flood: input does not move the deadline: closed inside [{BAND_LO}, {BAND_HI}] "
              f"ms ({ended_ms(text)} ms)", in_band(text, BAND_LO, BAND_HI))
        check("flood: the guest logged the reset at the bound",
              log.wait_since(m, 1, 5, LINGER_RESET))
        check("flood: the server still answers", srv.probe("alive", name="flood-alive.log")[0] == 0)

        # --- close
        m = log.mark()
        text = linger_peer("close", "close.log")
        check("close: the peer read the DISCONNECT and closed",
              text.rstrip("\n") == f"{PEER_DISC}\nlinger: closed by us")
        check("close: the guest logged it delivered (the peer waited 200 ms to hang up)",
              log.wait_since(m, 1, 5, LINGER_DELIVERED))

        # --- earlyfin
        m = log.mark()
        text = linger_peer("earlyfin", "earlyfin.log")
        check("earlyfin: the guest saw the hang-up, not the bound",
              log.wait_since(m, 1, 5, PEER_CLOSED))
        check("earlyfin: and no other linger line", log.match_since(m, ANY_LINGER) == 1)
        check("earlyfin: the peer still read the DISCONNECT, exactly",
              PEER_DISC in text.split("\n"))

        # --- chandata: 4 MB of output, then DATA to a channel never opened
        # while it is still streaming: the DISCONNECT is sealed behind output
        # already queued or in flight, and nothing may be sealed after it.
        m = log.mark()
        stray = peer_tool("chan-data-hex", "--recipient", "999", "--text", "x")
        rc, text = srv.peer("login", "--user", "pwuser", "--password", srv.passwords["pwuser"],
                            "--script", f"send:90:{chan_open()},expect:91,"
                            f"send:98:{exec_req('stream 4000000')},hold:0.5,send:94:{stray},"
                            "idle:15", "--report-disconnect", name="chandata", timeout=90)
        check("chandata: the DISCONNECT arrives behind the streamed output, and nothing after "
              "it", text.rstrip("\n").split("\n")[-3:] == [
                  'peer: disconnect 2 "channel: nonexistent channel"',
                  "peer: 0 packet(s) after the disconnect", "peer: closed"])
        check("chandata: the peer's run ended as a close (exit 4)", rc == 4, f"{rc}")
        # The peer reads on after the DISCONNECT to count what follows it, so
        # it waits for the SERVER to close: the bound ends it.
        check("chandata: the guest reset the draining peer at the bound",
              log.wait_since(m, 1, 10, LINGER_RESET))
        srv.settle(m, 1, "chandata")

        # --- evict: the arrival must come while all sixteen linger -- inside
        # a second -- so the holder makes it itself, the moment it has
        # provoked them. It is served only if a lingerer makes room: at the
        # connection cap with no other candidate it would be refused.
        m = log.mark()
        hold_log = tmp_path / "evict-hold.log"
        holder = bg.submit(srv.probe, "linger-hold", "--count", "16", "--hold", "4",
                           name=hold_log.name)
        holder.result()
        held = hold_log.read_text(errors="replace")
        # How many had read their DISCONNECT before the knock is printed for
        # the reader, not graded: the eviction line is what says a lingerer
        # made the room.
        print(f"  evict: {' '.join(ln for ln in held.splitlines() if 'disconnected' in ln)}")
        check("evict: an arrival at the connection cap is served (the server speaks first)",
              "linger-hold: knock ident" in held.split("\n"))
        check("evict: and a login still works afterwards", srv.good_login("evict"))
        check("evict: the guest evicted at least one lingerer to make room",
              log.match_since(m, LINGER_EVICTED) >= 1)
        check("evict: no arrival was refused",
              log.exact_since(m, f"Refused connection from {HOST_AS_SEEN}") == 0)

        # --- penalty: a lingerer on the SECOND server, held open for 3 s, so
        # its linger runs the whole second; the knock goes in while it does.
        m = log.mark()
        pen_log = tmp_path / "pen-linger.log"
        pen = bg.submit(srv.probe, "linger-norecv", "--hold", "3", name=pen_log.name,
                        port=port_b)
        wait_file_line(pen_log, PEER_DISC, 10)
        knock = srv.probe("knock", "--count", "1", name="pen-knock.log", port=port_b)[1]
        pen.result()
        # BY ORDER IN THE GUEST LOG, not by the clock (midpoint review MP4):
        # the knock's refusal must come BEFORE the lingerer's reset -- a knock
        # after the reset would be refused by an accrual at the END of the
        # linger too, and prove nothing.
        after = log.since(m)
        refused = next((i for i, ln in enumerate(after)
                        if re.search(r"drop connection from .* penalty: ", ln)), None)
        reset = next((i for i, ln in enumerate(after) if re.search(LINGER_RESET, ln)), None)
        check("penalty: the knock was refused INSIDE the linger (before its reset, in the guest "
              "log)", refused is not None and reset is not None and refused < reset,
              f"refused at {refused}, reset at {reset}")
        check("penalty: ...and was refused: the penalty accrued at the DISCONNECT",
              re.search(r"^knock: count=1 closed=1 ident=0 ", knock, re.MULTILINE) is not None)

        # --- free, LAST: the server is gone afterwards. freeuser's hook
        # dispatches the loop and frees the server FREE_AFTER_MS (1 s) into
        # it; two lingerers are provoked inside that second, the first at once.
        m = log.mark()
        freer = bg.submit(srv.pw_try, "free.log", "freeuser", srv.passwords["freeuser"],
                          timeout=60)
        log.wait_since(m, 1, 20, "SERVER: PW-LEN 16")
        free_a = bg.submit(linger_peer, "norecv", "free-a.log", hold=4)
        time.sleep(0.3)
        linger_peer("norecv", "free-b.log", hold=4)
        free_a.result()
        freer.result()
        log.wait("SERVER: FREE-", 30)
        check("free: the server was freed inside the hook (SERVER: FREED-IN-HOOK)",
              log.exact_since(m, "SERVER: FREED-IN-HOOK") == 1)
        check("free: the free found a connection lingering and reset it",
              log.match_since(m, LINGER_FREED) >= 1)
        srv.finish()
