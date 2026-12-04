"""A password login gets in WHILE a connection flood is still running against
the same server (spec docs/superpowers/specs/2026-08-21-axl-ssh-design.md
section 12a.2, and axl_ssh_server_set_max_startups in
include/axl/axl-ssh-server.h).

The admission test proves admission against floods that have STOPPED. Two
mechanisms only show while a flood keeps going:
  1. The victim clock. With age as the only rank, an honest client survives
     about max_startups further arrivals, so a flood of R connections a second
     evicts it unless its key exchange ends within roughly max_startups / R.
     Ranking by protocol progress (eviction_victim) takes that clock away from
     any client that has sent its KEXINIT.
  2. Loop starvation: the listener ready on every loop iteration would starve
     the login's receives; AxlLoop's round-robin wait gives them a turn. It
     did NOT reproduce at this rate (the guest keeps up); the loop fix rests on
     its unit test (axl-test-loop.c's fairness checks), not on this one.

ONE SCENARIO. ssh-hostile.py's `churn` keeps FLOOD_WIDTH silent connections
going, each closed FLOOD_HOLD seconds after it connected and replaced at once.
Once the server has started evicting, a peer stops where ssh(1) waits for its
user to accept the host key (the server holds it in ST_NEWKEYS), and five
ssh(1) password logins run, 1.5 s apart, inside the flood. Every login must
get in and the waiting peer must never be evicted.

WHAT IT DISCRIMINATES, measured on both arches (2026-10-08, default shape):
26-28 connections a second achieved (32 nominal), 15-30 evictions a second.
Shipped code: every login in, each in ~0.2 s, the waiting peer held. Victim
ranked by age alone: the waiting peer evicted within 0.52 s in all three runs;
the logins lost to the same clock only once in five (a login is exposed only
for its own ~0.2 s key exchange) -- which is why the waiting peer is the
discriminating check.

THE CEILING OF THIS HARNESS IS ABOUT 40 A SECOND. Past it, QEMU's user network
accepts a login's connection on the host side at once, but the SYN it sends
on to the guest is discarded while the firmware TCP's accept backlog of ten is
full (TcpDxe: `SockCreate: Socket parent has reached its connection limit`),
and only the user network's own TCP retries it, seconds later. Above the
ceiling this test measures the network path, not admission; the default
(16 wide) stays well below it on both arches.

A LOST LOGIN IS UNJUDGED ONLY WITH ITS OWN WINDOW'S EVIDENCE. Discards happen
in passing runs too, so a lost login is excused (UNJUDGED, a skip) only when
ALL of these hold over that login's own window: ssh(1) says it never reached
the server ("Connection timed out during banner exchange", no identification
line); the capture shows two or more SYNs to the guest on ITS OWN port and no
SYN-ACK, its first SYN aligned with its connect; the firmware discarded SYNs
at a full backlog at least twice; the server evicted at least once; and from
its first SYN to its last retransmit one guest QEMU thread waited for a CPU
for at least half of that stretch (axltest.load_witness). At most ONE login is
excused; a second lost login, one the server answered and then lost, or one
without all of these FAILs.

THE FLOOD IS EXEMPT FROM PENALTIES: every connection shares QEMU's gateway as
its source, so this runs on the fixture's FIRST server, which exempts it, with
the shipped max_startups (10). No penalty activating is the evidence the
exemption held. sshloglevel=debug: eviction lines past the first a minute are
DEBUG, and counting the flood's evictions needs both levels.

Ported from test-ssh-live-flood-qemu.sh.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from axltest import Guest
from axltest.load_witness import (STARVE_MAX_MS, Readings, span_wait, starved, thread_run_delays,
                                  window_max_ms)
from axltest.ssh_selftest import (GUEST_PORT, HOST_AS_SEEN, PEER, PROBE, GuestLog, SelftestServer,
                                  transcript_is)

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.builds("ssh-server-selftest", "tools")]

LOGINS = 5
LOGIN_GAP_S = 1.5
LOGIN_TIMEOUT_S = 20
# Up to ~2 s for the flood to reach the cap, then each login a gap (rounded
# up to 2 s) and up to its timeout: a login whose SYN the guest discarded
# takes ~6 s, and under a suite's load several in a row can.
BUDGET_S = 2 + LOGINS * (2 + LOGIN_TIMEOUT_S)
# The flood's shape; the overrides are for measuring the ceiling (header).
FLOOD_WIDTH = int(os.environ.get("LIVE_FLOOD_WIDTH", "16"))
FLOOD_HOLD = float(os.environ.get("LIVE_FLOOD_HOLD", "0.5"))
FLOOD_DURATION_S = BUDGET_S + 10      # outlasts the slowest passing run; stopped at once
PROMPT_HOLD_S = 4
GUEST_IP = "10.0.2.15"
SUCCESS_PW_RE = re.compile(r'Authenticated to .* using "password"')
EVICT_WHY = ": past MaxStartups, key exchange unfinished"
FW_BACKLOG_LINE = "SockCreate: Socket parent has reached its connection limit"


def audit_count(log: GuestLog, what: str, why: str = "") -> int:
    """The audit lines `ssh[:fn:line]: <what> from <host> port N<why>`."""
    rx = re.compile(rf"ssh(:[a-z_]+:[0-9]+)?: {re.escape(what)} from "
                    rf"{re.escape(HOST_AS_SEEN)} port [0-9]+{re.escape(why)}$")
    return sum(1 for ln in log.lines() if rx.search(ln))


def fw_backlog_full(fw_log: Path) -> int | None:
    """SYNs the firmware turned away at a full accept backlog so far; None
    when its DEBUG log cannot be read (not measured, never 0)."""
    try:
        return fw_log.read_bytes().count(FW_BACKLOG_LINE.encode())
    except OSError:
        return None


def local_port(pid: int, port: int) -> str:
    """The local port of @pid's connection to @port (ss), or ""."""
    try:
        r = subprocess.run(["ss", "-Htnp", f"dport = :{port}"], capture_output=True, text=True,
                           check=False, timeout=10)
    except subprocess.TimeoutExpired:
        return ""           # unseen this round, as the bash read it
    for ln in r.stdout.splitlines():
        if f"pid={pid}," in ln:
            return ln.split()[3].rsplit(":", 1)[-1]
    return ""


@dataclass
class Login:
    """One password login's outcome and the readings taken through it."""
    log: Path
    t0_ms: int = 0
    t1_ms: int = 0
    login_ms: int | None = None
    connect_ms: int | None = None
    lport: str = ""
    readings: Readings = field(default_factory=Readings)

    @property
    def conn_at_ms(self) -> int:
        return -1 if self.connect_ms is None else self.t0_ms + self.connect_ms


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def pw_login(srv: SelftestServer, qpid: int | None, log: Path) -> Login:
    """ssh(1) -vvv -N logging in as pwuser, stopped as soon as its transcript
    says it is in (no channel exists, so it would sit logged in): how long
    it took to authenticate and to connect (the CONTROL that a slow login's
    time went after the host-side connect), its local port, and the guest
    QEMU's run delay read ten times a second through it."""
    out = Login(log=log)
    srv.dump(log)
    out.t0_ms = now_ms()
    with log.open("wb") as f:
        p = subprocess.Popen(
            ["ssh", "-vvv", "-N", "-p", str(srv.port), "-o", "StrictHostKeyChecking=no",
             "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=15",
             "-o", "PubkeyAuthentication=no", "-o", "KbdInteractiveAuthentication=no",
             "-o", "PreferredAuthentications=password", "pwuser@127.0.0.1"],
            stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT,
            env=srv.askpass_env(srv.passwords["pwuser"], log.with_suffix(".count")))
        try:
            for _ in range((LOGIN_TIMEOUT_S + 1) * 10):
                out.readings.add(now_ms(), thread_run_delays(qpid) if qpid else None)
                if not out.lport:
                    out.lport = local_port(p.pid, srv.port)
                text = log.read_text(errors="replace")
                if out.connect_ms is None and "debug1: Connection established." in text:
                    out.connect_ms = now_ms() - out.t0_ms
                if SUCCESS_PW_RE.search(text):
                    out.login_ms = now_ms() - out.t0_ms
                    break
                if p.poll() is not None or now_ms() - out.t0_ms >= LOGIN_TIMEOUT_S * 1000:
                    break
                time.sleep(0.1)
        finally:
            p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
    out.t1_ms = now_ms()
    out.readings.add(out.t1_ms, thread_run_delays(qpid) if qpid else None)
    return out


@dataclass
class Wire:
    """lib/ssh-pcap-syns.py's report for one login's own connection."""
    syns: int
    answered: bool
    aligned: bool
    first_ms: int
    last_ms: int


def wire(dump: Path, lg: Login) -> Wire | None:
    """The SYNs QEMU's user network sent the guest for @lg's own connection
    (its local port), read from the capture while the flood still runs (the
    script's clock alignment needs it); None without the port, or when the
    capture cannot be read or does not reach back to the window."""
    if not lg.lport:
        return None
    try:
        r = subprocess.run([sys.executable, "-I", str(PEER.parent / "lib" / "ssh-pcap-syns.py"),
                            str(dump), GUEST_IP, str(GUEST_PORT), lg.lport, str(lg.t0_ms),
                            str(lg.t1_ms), str(lg.conn_at_ms), "now"],
                           capture_output=True, text=True, timeout=30, check=False)
    except subprocess.TimeoutExpired:
        return None
    m = re.match(r"syns=([0-9]+) .*answered=([01]) .*covered=([01]) .*aligned=([01]) "
                 r".*first_syn_ms=(-?[0-9]+) .*last_syn_ms=(-?[0-9]+)", r.stdout)
    if r.returncode != 0 or m is None or m.group(3) != "1":
        return None
    return Wire(int(m.group(1)), m.group(2) == "1", m.group(4) == "1", int(m.group(5)),
                int(m.group(6)))


def never_served(transcript: Path) -> bool:
    """ssh(1)'s own words for a login that never reached the server
    (OpenSSH 9.9p1): connected at QEMU's user network, then nothing from the
    guest until its ConnectTimeout. Any other ending is not this. Lines split
    on \\n alone, as grep -x reads them: it can EXCUSE a lost login."""
    text = transcript.read_bytes().decode(errors="replace")
    return ("Connection timed out during banner exchange" in
            (ln.removesuffix("\r") for ln in text.split("\n"))
            and "Remote protocol version" not in text)


@pytest.mark.guest("standard")
@pytest.mark.est(45)          # 28-30 s pooled on each arch (the bash declared 55)
def test_a_password_login_gets_in_during_a_live_flood(guest: Guest, axl_build: Path,
                                                      tmp_path: Path) -> None:
    missing = [t for t in ("ssh", "ssh-keygen", "ss") if shutil.which(t) is None]
    if missing:
        pytest.fail(f"needs {', '.join(missing)} on the host", pytrace=False)
    dump = tmp_path / "live-flood.pcap"
    unjudged = ""
    with SelftestServer(guest, axl_build, tmp_path, budgets={"live-flood": BUDGET_S}, grace=60,
                        extra_args="sshloglevel=debug") as srv, guest.net_dump(dump), \
            ThreadPoolExecutor(max_workers=1) as bg:
        srv.boot()
        check, log = srv.check, srv.guest_log()
        qpid = guest.qemu_pid
        lf_out, lf_err = tmp_path / "live-flood.out", tmp_path / "live-flood.err"
        srv.dump(lf_err)
        with lf_out.open("wb") as o, lf_err.open("wb") as e:
            flood = subprocess.Popen(
                [sys.executable, "-I", str(PROBE), "churn", "127.0.0.1", str(srv.port),
                 "--count", str(FLOOD_WIDTH), "--hold", str(FLOOD_HOLD),
                 "--duration", str(FLOOD_DURATION_S)], stdin=subprocess.DEVNULL, stdout=o,
                stderr=e)
        try:
            deadline = time.monotonic() + 30
            while ("churn: started" not in lf_err.read_text(errors="replace").splitlines()
                   and time.monotonic() < deadline):
                time.sleep(0.1)
            # PRESSING admission once the server has evicted: from then on it
            # holds max_startups unauthenticated connections and every arrival
            # displaces one. Logging in before that would test an idle server.
            pressed = log.wait("Evicted connection", 20)
            ev0 = audit_count(log, "Evicted connection", EVICT_WHY)
            # The client that makes the victim clock DETERMINISTIC: it has the
            # server's KEX_ECDH_REPLY and then waits, as ssh(1) does at the
            # host-key prompt.
            prompt = bg.submit(srv.peer, "kexwait", "--stage", "reply", "--hold",
                               str(PROMPT_HOLD_S), name="live-flood-prompt")
            ok = 0
            times: list[str] = []
            lost: list[str] = []
            wire_seen = wire_read = excusable = 0
            for n in range(1, LOGINS + 1):
                time.sleep(LOGIN_GAP_S)
                mark = thread_run_delays(qpid) if qpid else None
                fw0, evc0 = fw_backlog_full(guest.firmware_log), log.count("Evicted connection")
                lg = pw_login(srv, qpid, tmp_path / f"ssh-live-flood-{n}.log")
                times.append(f"{lg.login_ms if lg.login_ms is not None else '-'}/"
                             f"{lg.connect_ms if lg.connect_ms is not None else '-'}")
                # The window's own readings first: the capture's parse below
                # must not fall inside them.
                wait = window_max_ms(mark, thread_run_delays(qpid) if qpid else None)
                fw1 = fw_backlog_full(guest.firmware_log)
                evd = log.count("Evicted connection") - evc0
                w = wire(dump, lg)
                wire_read += w is not None
                if lg.login_ms is not None:
                    ok += 1
                    wire_seen += w is not None and w.answered and w.aligned
                    continue
                disc = None if fw0 is None or fw1 is None else fw1 - fw0
                served = not never_served(lg.log)
                sw = (span_wait(lg.readings, w.first_ms, w.last_ms)
                      if w is not None and w.syns >= 2 and w.aligned else None)
                lost.append(
                    f"login {n} {'served' if served else 'never served'}, port "
                    f"{lg.lport or 'unseen'}: "
                    + (f"{w.syns} SYN(s) to the guest, answered {int(w.answered)}, aligned "
                       f"{int(w.aligned)}" if w else "unmeasured SYN(s) to the guest")
                    + f", QEMU's most-delayed thread waited "
                    f"{sw[0] if sw else 'unmeasured'} ms of the {sw[1] if sw else '?'} ms "
                    f"from its first SYN to its last, "
                    f"{disc if disc is not None else 'unmeasured'} SYN(s) discarded, {evd} "
                    f"eviction(s), QEMU waited {wait if wait is not None else 'unmeasured'} ms "
                    f"in its window")
                if (not served and w is not None and w.syns >= 2 and not w.answered
                        and w.aligned and disc is not None and disc >= 2 and evd >= 1
                        and starved(sw)):
                    excusable += 1
            prompt_rc, prompt_text = prompt.result()
            alive = flood.poll() is None      # still flooding when the logins ended?
        finally:
            flood.terminate()
            try:
                flood.wait(10)
            except subprocess.TimeoutExpired:
                flood.kill()
                flood.wait()
        acc = log.match_since(0, rf"[0-9:.]+ \[INFO\]  ssh: Accepted password for pwuser from "
                                 rf"{re.escape(HOST_AS_SEEN)} port [0-9]+")
        ev = audit_count(log, "Evicted connection", EVICT_WHY) - ev0
        detail = "; ".join(lost)
        print(f"  live-flood: witness QEMU pid {qpid or 'none'}; "
              f"{lf_out.read_text(errors='replace').strip()}; guest evictions "
              f"{ev0} before the logins, {ev} during them; logins in {ok}/{LOGINS} (ms, "
              f"login/connect: {','.join(times)}){f' [{detail}]' if detail else ''}; Accepted "
              f"lines {acc}; host-key-prompt client '{prompt_text.replace(chr(10), '|')}' "
              f"rc={prompt_rc}")

        check("live-flood PRECONDITION: the flood started",
              "churn: started" in lf_err.read_text(errors="replace").splitlines())
        check("live-flood PRECONDITION: the flood reached the cap before the logins", pressed)
        check("live-flood PRECONDITION: the flood outlasted every login", alive)
        check("live-flood CONTROL: the server kept evicting while the logins ran", ev >= LOGINS,
              f"{ev}")
        check(f"live-flood CONTROL: the capture shows the guest answering each login that got "
              f"in, on that login's own port, its first SYN aligned with its connect "
              f"({wire_seen} of {ok}; {wire_read} of {LOGINS} read)",
              wire_seen == ok and ok >= 1)
        check("live-flood CONTROL: no penalty activated (the exemption held)",
              log.count("activating penalty") == 0)
        # UNJUDGED only for ONE lost login with its own window's evidence;
        # anything else lost FAILs.
        if LOGINS - ok == 1 and excusable == 1:
            unjudged = (f"live-flood: every password login got in during the flood: {detail} "
                        f"(limit {STARVE_MAX_MS} ms) -- resting on a login reaching a guest whose "
                        f"full accept backlog discarded it while starved of CPU -- load, not a "
                        f"verdict")
        else:
            check(f"live-flood: every password login got in during the flood ({ok} of "
                  f"{LOGINS}{f'; {detail}' if detail else ''})", ok == LOGINS)
        check(f"live-flood: one INFO Accepted password line per login that got in ({ok})",
              acc == ok, f"{acc}")
        check("live-flood: the server still answers once the flood has stopped",
              srv.probe("alive", name="live-flood-alive.log")[0] == 0)
        check("live-flood: a client held at the host-key prompt was never evicted",
              transcript_is(prompt_rc, 0, prompt_text,
                            ["peer: host key verified", "peer: held rx=0"]), f"rc {prompt_rc}")
        srv.finish()
    if unjudged:
        pytest.skip(f"UNJUDGED: {unjudged}")
