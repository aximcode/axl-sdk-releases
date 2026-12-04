"""AxlSsh survives malformed input, a connection flood, an ABUSIVE
AUTHENTICATION PHASE and a penalised source, from a peer that never
authenticates.

TWO PARTS, ONE BOOT EACH (a boot is what the pool parallelises, and auth-stall
alone is a minute of waiting): `main` runs bad-ident bad-length bad-padding
flood auth-cap auth-forge penalty; `stall` runs auth-stall. The P3
password-hook scenarios are test_ssh_hostile_hooks.py's.

WHY THIS EXISTS: the transport test drives one SUCCESSFUL ssh(1) session,
which only ever takes the passive close path. ssh(1) never sends anything
malformed, and a pre-auth remote denial of service shipped in exactly that
gap: an active graceful close from inside the receive callback never
returned, and ONE 18-byte connection wedged the event loop until reboot.

THE ASSERTION IS LIVENESS AFTER ABUSE, two ways, because either alone can
lie: the server still speaks first on a NEW connection (a wedged loop leaves
the port bound), and the guest's loop ends on its finish timer and prints
SERVER: DONE (SelftestServer.finish). Refusing a connection over a cap is
CORRECT, so the flood asserts nothing about how many are accepted.

THE AUTH SCENARIOS need a lever ssh-hostile.py lacks (it has no crypto, so it
never reaches userauth): a fake ssh-agent (ssh-fake-agent.py). A real ssh(1)
does the whole handshake and then asks the agent to sign; the agent forges
the signature or never answers.
  auth-cap    25 unauthorized keys on ONE connection; MAX_AUTH_REQUESTS (20)
              must cut the list, pinned exactly
  auth-forge  a signature over a key already answered PK_OK, after an
              ordinary refusal: never authenticates, the server ENDS the
              connection, and the forgery's audit line reaches INFO (its
              own rate limiter)
  auth-stall  key exchange done, then silence: the only check that the
              pre-auth deadline covers the window AFTER NEWKEYS
  penalty     per-source penalties on a SECOND server that exempts nothing
              (see _penalty)
Every auth scenario ends by requiring a good login to still succeed: the only
assertion that separates "refused the attack" from "died refusing it".

Ported from test-ssh-hostile-qemu.sh, test-ssh-hostile-stall-qemu.sh and
lib/ssh-hostile-cases.sh.
"""
from __future__ import annotations

import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from axltest import Guest
from axltest.ssh import PEER, ssh_keypair
from axltest.ssh_hostile import (est_to_port, hold_closed_ms, knock_fields, penalty_guest_times,
                                 proc_state)
from axltest.ssh_selftest import (CAP_LINE, ENDED_RE, HOST_AS_SEEN, PEN_AUTHFAIL, SUCCESS_PW_RE,
                                  SUCCESS_RE, SelftestServer, audit_line)

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.builds("ssh-server-selftest", "tools")]

AGENT = PEER.parent / "ssh-fake-agent.py"
# Seconds each scenario may take, summed into its part's deadline: the
# scenario's measured time on the slower arch plus what its pass bands allow
# (penalty waits out a ~24 s refusal; auth-stall's reap band is 50 s).
BUDGETS = {"bad-ident": 2, "bad-length": 2, "bad-padding": 2, "flood": 3, "auth-cap": 3,
           "auth-forge": 2, "penalty": 42, "auth-stall": 55}
PARTS = {"main": ("bad-ident", "bad-length", "bad-padding", "flood", "auth-cap", "auth-forge",
                  "penalty"),
         "stall": ("auth-stall",)}
# Every scenario runs, once, in BUDGETS' order: a name dropped from a part
# would otherwise never run and nothing would say so (the bash refused it).
assert [s for part in PARTS.values() for s in part] == list(BUDGETS), "PARTS must cover BUDGETS"
PROBES = ("bad-ident", "bad-length", "bad-padding")
# Below the pre-auth cap (10) every connection is accepted; above it each
# arrival evicts the oldest silent one -- different code. Admission grades
# the eviction; this only requires the server to survive it.
FLOOD_N = 70
# The login grace binds auth-stall alone; 40 is what its band [25, 50] and
# both of its sabotages were measured against.
GRACE_SEC = 40
# The penalty scenario's second server and its short grace (argv[9]).
PORT2 = 2223
GRACE2_SEC = 3
KNOCK_N = 40
KNOCK_BUDGET_MS = 8000
CAP_KEYS = 25
MAX_AUTH_REQUESTS = 20
# A refused connection ends during the identification exchange, in one of
# two forms depending on how QEMU's user network relays our RST.
PEN_REFUSED_RE = re.compile(r"kex_exchange_identification: (Connection closed by remote host"
                            r"|read: Connection reset by peer)")
ACT_RE = re.compile(r"ssh: activating penalty of [0-9]+ seconds for [0-9.]+: [a-z ]+")
# auth-stall: the agent must outlive the poll window by a margin in which
# only the server can end the connection -- that margin is the design; the
# zombie-state sample only confirms it.
STALL_AGENT_LIFETIME = 100
STALL_POLL_S = 70
STALL_BAND = (25, 50)


def ended_by_server(text: str) -> bool:
    return "Permission denied" not in text and ENDED_RE.search(text) is not None


def read(path: Path) -> str:
    return path.read_text(errors="replace").replace("\r", "") if path.is_file() else ""


class FakeAgent:
    """ssh-fake-agent.py in @mode on a socket of its own, its log @log."""

    def __init__(self, pub: Path, sock: Path, log: Path, mode: str, lifetime: float) -> None:
        self.log, self.sock = log, sock
        self._out = log.open("wb")
        self.proc = subprocess.Popen([sys.executable, "-I", str(AGENT), "--pub", str(pub),
                                      "--socket", str(sock), "--mode", mode, "--lifetime",
                                      str(lifetime)], stdout=self._out, stderr=subprocess.STDOUT)

    def ready(self) -> bool:
        deadline = time.monotonic() + 10
        while "agent: ready" not in read(self.log):
            if time.monotonic() >= deadline or self.proc.poll() is not None:
                return "agent: ready" in read(self.log)
            time.sleep(0.25)
        return True

    def stop(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self._out.close()


def pk_argv(srv: SelftestServer, *keys: Path, port: int | None = None,
            agent: Path | None = None) -> list[str]:
    """ssh(1) -vvv, publickey only, offering @keys (through @agent when
    given, else none), as root, running `true`."""
    ids = [a for k in keys for a in ("-i", str(k))]
    return ["ssh", "-vvv", "-p", str(port or srv.port), "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null", "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=20", "-o", "IdentitiesOnly=yes",
            "-o", f"IdentityAgent={agent or 'none'}", "-o", "PreferredAuthentications=publickey",
            *ids, "root@127.0.0.1", "true"]


def forge(srv: SelftestServer, name: str, port: int | None = None) -> tuple[str, str, bool]:
    """A forged signature over the AUTHORIZED key, through the fake agent:
    the transcript, the agent's log, and whether the agent bound its
    socket."""
    pub = srv.key.with_name("key.pub")
    agent = FakeAgent(pub, srv.tmp / f"{name}.sock", srv.tmp / f"{name}.agent", "forge", 40)
    try:
        ok = agent.ready()
        srv.bounded(f"forge {name}", 60, pk_argv(srv, pub, port=port, agent=agent.sock),
                    stdout=srv.tmp / f"ssh-{name}.log")
    finally:
        agent.stop()
    srv.dump(agent.log)
    return read(srv.tmp / f"ssh-{name}.log"), read(agent.log), ok


@pytest.mark.guest("standard")
@pytest.mark.parametrize("part", [pytest.param("main", marks=pytest.mark.est(94)),
                                  pytest.param("stall", marks=pytest.mark.est(95))])
def test_the_server_survives_a_hostile_peer(part: str, guest: Guest, axl_build: Path,
                                            tmp_path: Path) -> None:
    scenarios = PARTS[part]
    extra = f"{PORT2} {GRACE2_SEC}" + (" sshloglevel=debug" if "penalty" in scenarios else "")
    with SelftestServer(guest, axl_build, tmp_path, grace=GRACE_SEC, extra_args=extra,
                        forwards=(PORT2,),
                        budgets={s: BUDGETS[s] for s in scenarios}) as srv:
        srv.boot()
        # The .pub is also passed as `ssh -i` for the agent scenarios, and
        # ssh(1) refuses a world-readable IdentityFile.
        srv.key.with_name("key.pub").chmod(0o600)
        for s in scenarios:
            if s in PROBES:
                srv.probe(s, "--count", "5", name=f"{s}.log")
                srv.check(f"alive after 5x {s}", srv.probe("alive", name=f"alive-{s}.log")[0] == 0)
            elif s == "flood":
                srv.probe("flood", "--count", str(FLOOD_N), name="flood.log", timeout=60)
                srv.check(f"alive after a {FLOOD_N}-connection flood",
                          srv.probe("alive", name="alive-flood.log")[0] == 0)
            else:
                {"auth-cap": _auth_cap, "auth-forge": _auth_forge, "penalty": _penalty,
                 "auth-stall": _auth_stall}[s](srv)
        srv.finish()


def _auth_cap(srv: SelftestServer) -> None:
    """ssh(1) sends a `none` request and then one query per key: 25 keys is
    26 requests against a cap of 20, so the server must cut the list after
    exactly MAX_AUTH_REQUESTS offers -- pinned, not "fewer than 25", since
    this is the one place the value is recorded. Without the cap ssh walks
    all 25 and prints its own clean "Permission denied"."""
    check, log = srv.check, srv.guest_log()
    keys = [ssh_keypair(srv.tmp / f"cap{i}").path for i in range(1, CAP_KEYS + 1)]
    out = srv.tmp / "ssh-auth-cap.log"
    srv.bounded("auth-cap", 60, pk_argv(srv, *keys), stdout=out)
    text = read(out)
    offered = sum("Offering public key" in ln for ln in text.split("\n"))
    check(f"auth-cap: the server cut the list at MAX_AUTH_REQUESTS ({offered} of {CAP_KEYS} "
          f"offered, expected {MAX_AUTH_REQUESTS})", offered == MAX_AUTH_REQUESTS)
    check("auth-cap: ssh(1) printed the server's DISCONNECT, exactly",
          any(re.fullmatch(CAP_LINE, ln) for ln in text.split("\n")))
    # In sshd's words (its MaxAuthTries line), first of its kind: INFO.
    check("auth-cap: the audit log records the cut-off, with user and source",
          audit_line(log, "maximum authentication attempts exceeded for root"))
    check("auth-cap: the server still serves a good login afterwards", srv.good_login("auth-cap"))


def _auth_forge(srv: SelftestServer) -> None:
    """AN ORDINARY REFUSAL FIRST: failure lines are rate-limited, and with one
    limiter for every kind this refusal pushed the forgery's line down to
    DEBUG -- the evasion a holder of a stolen .pub has against anyone
    alerting on "bad signature". OpenSSH 9.9p1 forwards whatever the agent
    returns unchecked; if a future one validates locally, the PRECONDITION
    below says the forgery never reached the server."""
    check, log = srv.check, srv.guest_log()
    decoy = ssh_keypair(srv.tmp / "decoy").path
    out = srv.tmp / "ssh-auth-forge-decoy.log"
    srv.bounded("auth-forge decoy", 60, pk_argv(srv, decoy), stdout=out)
    lines = read(out).split("\n")
    # OFFERED AND REFUSED: ssh prints "Permission denied" for a key it never
    # sent too. The failure reply after the offer is the refusal.
    at = next((i for i, ln in enumerate(lines)
               if re.search(r"Offering public key: .*/decoy/key ED25519", ln)), None)
    check("auth-forge PRECONDITION: an ordinary refusal came first (the decoy key was offered "
          "and refused)", at is not None
          and any("Authentications that can continue" in ln for ln in lines[at + 1:])
          and any("Permission denied" in ln for ln in lines))
    text, agent_log, ready = forge(srv, "auth-forge")
    check("auth-forge: the fake agent bound its socket", ready)
    check("auth-forge PRECONDITION: the agent was asked to sign and forged it",
          "agent: returned a forged signature" in agent_log)
    check("auth-forge: the forged signature did not authenticate",
          SUCCESS_RE.search(text) is None)
    # END the connection, not FAILURE and a retry (spec section 9).
    check("auth-forge: the server ended the connection rather than refusing cleanly",
          ended_by_server(text))
    check("auth-forge: the audit log records the forgery, with user and source",
          audit_line(log, r"Failed publickey \(bad signature\) for root"))
    check("auth-forge: the server still serves a good login afterwards",
          srv.good_login("auth-forge"))


def _penalty(srv: SelftestServer) -> None:
    """Per-source penalties on the SECOND server, which exempts nothing:
      1. a FORGED signature: the server ends it without a failure reply and
         must still charge authfail (charged noauth, step 3 would be served)
      2. a wrong password, ended at the third guess: ONE failed connection is
         deferred, not refused
      3. the RIGHT password, refused at once: no identification, no prompt
      4. the same login retried until it gets in -- the penalty DECAYS -- and
         judged on the GUEST's clock: the whole penalty is enforced
      5. after it expired, one failed connection is deferred again
      6. a silent connection reaped by the short grace must accrue
         grace-exceeded: a second activation, and the next login refused
      7. KNOCK_N sequential knocks at the refusing source, the heartbeat
         sampled across them: none through, most refused, the loop keeping
         pace. Sequential and LAST: a burst overruns the accept backlog and
         QEMU retransmits the undelivered SYNs after the penalty expires.
    Then 1-3 against the FIRST server, which exempts the host: served.
    Nothing after this connects to the second server, which is left
    refusing; the first exempts the only address it sees."""
    check, log, pw = srv.check, srv.guest_log(), srv.passwords
    port2 = srv.fwd[PORT2]

    def login(name: str, password: str, port: int) -> tuple[str, int]:
        # NumberOfPasswordPrompts=5: 3 prompts can only mean the server
        # ended it.
        return srv.pw_try(f"ssh-{name}.log", "pwuser", password, port=port, verbose=True,
                          prompts=5, timeout=60)

    def served_3(r: tuple[str, int]) -> bool:
        return r[1] == 3 and "Remote protocol version" in r[0]

    def refused(r: tuple[str, int]) -> bool:
        return (PEN_REFUSED_RE.search(r[0]) is not None
                and "Remote protocol version" not in r[0] and r[1] == 0)

    def logged_in(r: tuple[str, int]) -> bool:
        return SUCCESS_PW_RE.search(r[0]) is not None

    f1, f1_agent, _ = forge(srv, "penalty-forge", port2)
    t1 = time.monotonic()
    f2 = login("penalty-fail2", pw["wrong"], port2)
    t2 = time.monotonic()
    ref = login("penalty-refused", pw["pwuser"], port2)
    refused_ms = int((time.monotonic() - t2) * 1000)
    gap_ms = int((t2 - t1) * 1000)
    # Two authfail accruals less the time between them is what fail2 left;
    # retrying stops a little past that, inside the scenario's budget. The
    # host's clock judges nothing here (a try can wait seconds to reach the
    # guest under load): the guest's own audit times do, below.
    expect_ms = 2 * PEN_AUTHFAIL * 1000 - gap_ms
    tries, ok = 0, False
    while (time.monotonic() - t2) * 1000 <= expect_ms + 5000:
        tries += 1
        if logged_in(login(f"penalty-poll-{tries}", pw["pwuser"], port2)):
            ok = True
            break
        time.sleep(1)
    f3 = login("penalty-fail3", pw["wrong"], port2)
    after = login("penalty-after", pw["pwuser"], port2)
    _, hold = srv.probe("hold", "--count", "20", name="penalty-hold.log", port=port2, timeout=40)
    after_grace = login("penalty-after-grace", pw["pwuser"], port2)
    tick0 = log.tick() or 0
    k0 = time.monotonic()
    _, knock = srv.probe("knock", "--count", str(KNOCK_N), "--deadline-ms",
                         str(KNOCK_BUDGET_MS), name="penalty-knock.log", port=port2, timeout=40)
    # At least 6 s, so an unloaded run (40 knocks in under a second) still
    # spans three heartbeats.
    while time.monotonic() - k0 < 6:
        time.sleep(0.25)
    tick1 = log.tick() or 0
    win_ms = int((time.monotonic() - k0) * 1000)
    check("penalty: the other server still speaks after the knocks at the penalised one",
          srv.probe("alive", name="alive-penalty.log")[0] == 0)
    ex_f1, ex_f1_agent, _ = forge(srv, "exempt-forge")
    ex_f2 = login("exempt-fail2", pw["wrong"], srv.port)
    ex_ok = login("exempt-ok", pw["pwuser"], srv.port)

    def forged(text: str, agent_log: str) -> bool:
        return ("agent: returned a forged signature" in agent_log
                and SUCCESS_RE.search(text) is None and ended_by_server(text))

    check("penalty PRECONDITION: the agent forged a signature, the server ended that "
          "connection, and it never authenticated", forged(f1, f1_agent))
    check("penalty: after a forgery the reconnect is still served -- deferred (3 prompts)",
          served_3(f2))
    check("penalty PRECONDITION: the refused attempt reached TCP (Connection established)",
          "Connection established" in ref[0])
    check("penalty: the next connection is refused during identification, even with the right "
          "password", PEN_REFUSED_RE.search(ref[0]) is not None)
    check("penalty: the refused connection saw no identification line",
          "Remote protocol version" not in ref[0])
    check(f"penalty: the refused connection was never asked for a password ({ref[1]})",
          ref[1] == 0)
    check("penalty: the refused connection never authenticated", not logged_in(ref))
    check(f"penalty: refused at once, no delay ({refused_ms} ms, want < 5000)", refused_ms < 5000)

    acts = [m.group(0) for ln in log.lines() if (m := ACT_RE.search(ln))]

    def act_is(i: int, cause: str) -> bool:
        return len(acts) > i and re.fullmatch(
            rf"ssh: activating penalty of [0-9]+ seconds for {re.escape(HOST_AS_SEEN)}: {cause}",
            acts[i]) is not None

    check(f"penalty: exactly two activations in the run ({acts})", len(acts) == 2)
    check(f"penalty: the first, for {HOST_AS_SEEN} (the address the first server exempts), was "
          "for failed authentication", act_is(0, "failed authentication"))
    # The WHOLE penalty, on the GUEST's clock (whole seconds): the penalty
    # had N-1 to N s left at activation, so admitted no earlier than N-2 s
    # after it, and nothing refused later than N+1 s. Missing evidence fails.
    g = penalty_guest_times(log.lines(), HOST_AS_SEEN)
    n, last_ref, acc, nref = g if g is not None else (-1, -1, -1, 0)
    check(f"penalty: allowed again once the penalty burned down (try {tries})", ok)
    check(f"penalty: refused for the WHOLE penalty, on the guest's clock (a {n} s penalty: "
          f"{nref} refusal(s), the last at +{last_ref} s, want <= +{n + 1}; admitted at "
          f"+{acc} s, want >= +{n - 2})",
          n > 0 and nref >= 1 and acc >= 0 and acc >= n - 2 and last_ref <= n + 1)
    check("penalty: after it expired, one failed connection is deferred again (3 prompts)",
          served_3(f3))
    check("penalty: ...and the connection after it is served and logs in", logged_in(after))
    # Ended by the SERVER at its short grace: the reaper cannot drop before
    # the deadline; 5 s past it is one reap tick and a loaded host.
    hold_ms = hold_closed_ms(hold)
    check(f"penalty PRECONDITION: the silent connection was reaped by the second server's "
          f"{GRACE2_SEC} s grace ({hold_ms} ms)", hold_ms is not None
          and GRACE2_SEC * 1000 - 500 <= hold_ms <= GRACE2_SEC * 1000 + 5000)
    check("penalty: the reaped connection accrued grace-exceeded -- the second activation names "
          "it", act_is(1, "login grace exceeded"))
    # In sshd's words, with NO reason tail: this connection never sent a
    # password, so it never waited its turn in the resume queue.
    check("penalty: the audit log records the reaped connection's timeout, with source and no "
          "reason", audit_line(log, "Timeout before authentication for connection"))
    check("penalty: ...and the connection after it is refused", refused(after_grace))

    # The knocks. The heartbeat is a PERIODIC timer: it sees STARVATION (a
    # refusal stalling after its RST lets the next knock's accept win every
    # wait), not an intermittent stall; latency is reported by the probe,
    # not graded.
    k = knock_fields(knock)
    done, closed, ident = k if k is not None else (0, 0, -1)
    want_closed = (done + 1) // 2
    want_ticks = win_ms * 3 // 8000
    check(f"penalty: no knock got through the second penalty ({done} knocks, ident={ident})",
          done >= 1 and ident == 0)
    check(f"penalty: the server itself refused most knocks ({closed} of {done} closed without a "
          f"byte, want >= {want_closed})", closed >= want_closed and closed >= 1)
    check(f"penalty: the guest's heartbeat kept pace across the knocks ({tick0} -> {tick1} in "
          f"{win_ms} ms, want +{want_ticks})", tick1 - tick0 >= want_ticks and want_ticks >= 2)
    check("penalty exempt PRECONDITION: an exempt source's forgery and wrong password were both "
          "served", forged(ex_f1, ex_f1_agent) and served_3(ex_f2))
    check("penalty exempt: the same sequence the second server refused leaves an exempt source "
          "logging in", logged_in(ex_ok))


def _auth_stall(srv: SelftestServer) -> None:
    """Key exchange done, then nothing. Graded on the host's socket table,
    not the transcript: OpenSSH's agent RPC is synchronous, so ssh never
    reads the socket while it waits and prints the same thing whether the
    server reaped the connection or not. The agent outlives the poll window
    by 30 s, so inside it only the server can end the connection; the
    process-state sample at the drop confirms that, it does not replace
    it."""
    check = srv.check
    pub = srv.key.with_name("key.pub")
    agent = FakeAgent(pub, srv.tmp / "agent-stall.sock", srv.tmp / "agent-stall.log", "stall",
                      STALL_AGENT_LIFETIME)
    out = srv.tmp / "ssh-auth-stall.log"
    srv.dump(out)
    srv.dump(agent.log)
    sink = out.open("wb")
    ssh: subprocess.Popen[bytes] | None = None
    try:
        check("auth-stall: the fake agent bound its socket", agent.ready())
        ssh = subprocess.Popen(pk_argv(srv, pub, agent=agent.sock), stdin=subprocess.DEVNULL,
                               stdout=sink, stderr=subprocess.STDOUT)
        # PK_OK coming back: past NEWKEYS and unauthenticated -- the state the
        # deadline covers; starting earlier would time the handshake too.
        deadline = time.monotonic() + 60
        while "Server accepts key" not in read(out) and time.monotonic() < deadline:
            time.sleep(0.5)
        check("auth-stall: ssh reached the auth phase (the server answered PK_OK)",
              "Server accepts key" in read(out))
        # THE DETECTOR'S CONTROL: a count of zero from looking at the wrong
        # thing reads like a reap.
        live = est_to_port(srv.port)
        check(f"auth-stall CONTROL: the held connection is visible ({live} established)",
              live >= 1)
        t0 = time.monotonic()
        dropped, state = False, None
        while time.monotonic() - t0 < STALL_POLL_S:
            if est_to_port(srv.port) == 0:
                dropped = True
                # AT the drop, and never via poll(): that would reap the
                # zombie a just-exited ssh is, and read it as gone.
                state = proc_state(ssh.pid)
                break
            time.sleep(0.5)
        elapsed = int(time.monotonic() - t0)
        check(f"auth-stall: the post-kex unauthenticated connection was reaped ({elapsed}s)",
              dropped)
        check(f"auth-stall PRECONDITION: ssh still held the connection when it vanished (state "
              f"{state or 'gone'})", state is not None and state != "Z")
        # The band is the sabotage's: a setter that ignores its argument
        # leaves the shipped 60 s grace and measures 57-65 s.
        check(f"auth-stall: reaped at the login grace, not before or long after ({elapsed}s, "
              f"want {STALL_BAND[0]}-{STALL_BAND[1]})", STALL_BAND[0] <= elapsed <= STALL_BAND[1])
    finally:
        agent.stop()
        if ssh is not None:
            # Released by the agent going away; bounded, since this scenario
            # exists because ssh can block on an agent indefinitely.
            try:
                ssh.wait(10)
            except subprocess.TimeoutExpired:
                ssh.kill()
                ssh.wait()
        sink.close()
    check("auth-stall: the server still serves a good login afterwards",
          srv.good_login("auth-stall"))
