"""AxlSsh survives the P3 password-hook hazards: a verdict that outlives its
client, a hook that dispatches the loop while the login grace runs out under
it, hooks that would nest, and the server freed from inside a hook.

TWO PARTS, ONE BOOT EACH (a boot is what the pool parallelises, and
auth-hook-reenter alone is most of a minute): `hooks` runs auth-pending-drop
auth-hook-nest auth-hook-free; `reenter` runs auth-hook-reenter. Malformed
input, the flood, the auth-phase abuse and the penalties are
test_ssh_hostile.py's.

WHAT EACH ONE WOULD MISS IF IT WERE DROPPED:
  auth-pending-drop  a password verdict answered ~3 s after its hook, with
                     the client killed inside that window: the late
                     completion must be refused as stale, and the server must
                     still log the next user in.
  auth-hook-reenter  a password hook that runs the server's loop from INSIDE
                     itself (the nested wait include/axl/axl-loop.h documents
                     as safe) while the login grace runs out, so the reaper
                     fires against the connection whose hook is on the stack.
                     Without the deferral that frees memory every frame below
                     the hook still uses. It also carries THE WHOLE HOOK
                     WATCHDOG (NEW-1): a 20 s hook holds the one-hook slot
                     long enough to be reported, a second client queued
                     behind it is reaped in the one state the reaper used to
                     be silent about, and a login ahead of both BLOCKS
                     without dispatching -- the case the watchdog cannot see,
                     asserted as unseen with the 20 s hook as its control.
  auth-hook-nest     three clients whose hooks each dispatch the loop, their
                     passwords delivered so the hooks would nest: the server
                     runs one hook at a time, the rest in arrival order.
  auth-hook-free     the server freed from inside a hook's dispatch: without
                     the deferred free it spins for ever, or frees memory
                     every frame under the hook still uses. It ends the
                     server, so it runs LAST, after the post-abuse login.

Every scenario but auth-hook-free ends by requiring a good login to still
succeed: the only assertion that separates "refused the attack" from "died
refusing it". auth-hook-free cannot -- it frees the server -- so its
liveness evidence is the heartbeat, SERVER: DONE and the leak verdict
(SelftestServer.finish).

Ported from test-ssh-hostile-hooks-qemu.sh, test-ssh-hostile-hooks-reenter-
qemu.sh and lib/ssh-hostile-hooks-cases.sh.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

import pytest

from axltest import Guest
from axltest.ssh_selftest import (SUCCESS_PW_RE, SelftestServer, audit_line, audit_text_count)

# Every scenario is a real ssh(1) login: without it there is nothing to run
# (the bash exited 77, a SKIP, the same way).
pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.builds("ssh-server-selftest", "tools"),
              pytest.mark.needs("ssh")]

# Seconds each scenario may take, summed into its part's deadline: the
# measured time on the slower arch (2026-09-18) plus what its own waits still
# allow -- pending-drop 4 s (a prompt, 0.5 s, the ~3 s slow verdict, a
# login); reenter 52 s (the 30 s askpass sleep, the 20 s dispatch, the login
# after) +6 for a slow handshake and +8 for the blocking login first; nest
# 19 s (three handshakes, 3 x NEST_US in series, 1.5 s between releases);
# free 4 s (a control login, the 3 s FREE_US dispatch). The post-abuse login
# rides the base margin.
BUDGETS = {"auth-pending-drop": 8, "auth-hook-reenter": 66, "auth-hook-nest": 25,
           "auth-hook-free": 8}
PARTS = {"hooks": ("auth-pending-drop", "auth-hook-nest", "auth-hook-free"),
         "reenter": ("auth-hook-reenter",)}
# Every scenario runs, once; a name dropped from a part would otherwise never
# run and nothing would say so.
assert sorted(s for part in PARTS.values() for s in part) == sorted(BUDGETS), \
    "PARTS must cover BUDGETS"
# The login grace is LOAD-BEARING twice: auth-hook-reenter's margins are
# written against it (_hook_reenter), and auth-hook-nest's B must finish
# inside its own grace after waiting out A's whole hook and C's handshake.
# The reap tick stays the 5 s default (a grace of 10 s or more).
GRACE_SEC = 40
# NEW-1's hook budget for this boot (hookbudget=): five seconds takes the race
# out of the mid-hook line (it rides the reaper's 5 s sweep, so the earliest
# is hook + 5 s, when the queued client has been queued for seconds), and it
# is the floor the blocking hook's BLOCK_MS (6 s) clears. The shipped default
# is AxlTestSsh's and every other boot's.
HOOK_BUDGET_MS = 5000
# ...and the ssh domain at DEBUG: the audit log writes one INFO line a minute
# per kind and the rest at DEBUG, ABSENT at the default level -- so "ONE
# mid-hook line per hook call" was unobservable until this (the review's
# sabotage of the latch went green at the default level).
EXTRA_ARGS = f"hookbudget={HOOK_BUDGET_MS} sshloglevel=debug"
REENTER_ASKPASS_SLEEP = 30
CLIENT_LIMIT_S = 100        # each reenter client (the bash `timeout 100`)
NEST_LIMIT_S = 90           # each nest client


def read(path: Path) -> str:
    return path.read_text(errors="replace") if path.is_file() else ""


def logged_in(srv: SelftestServer, name: str) -> bool:
    return SUCCESS_PW_RE.search(read(srv.tmp / name)) is not None


def wait_prompt(srv: SelftestServer, name: str, timeout: float) -> int:
    """Up to @timeout for the login kept as @name to be prompted; how many
    times it was. A client that never is fails its PRECONDITION, not this."""
    deadline = time.monotonic() + timeout
    while srv.pw_count(name) < 1 and time.monotonic() < deadline:
        time.sleep(0.1)
    return srv.pw_count(name)


@pytest.mark.guest("standard")
@pytest.mark.parametrize("part", [pytest.param("hooks", marks=pytest.mark.est(70)),
                                  pytest.param("reenter", marks=pytest.mark.est(111))])
def test_the_server_survives_its_password_hooks(part: str, guest: Guest, axl_build: Path,
                                                tmp_path: Path) -> None:
    scenarios = PARTS[part]
    with SelftestServer(guest, axl_build, tmp_path, grace=GRACE_SEC, extra_args=EXTRA_ARGS,
                        budgets={s: BUDGETS[s] for s in scenarios}) as srv:
        srv.boot()
        for s in scenarios:
            if s == "auth-hook-free":
                # Not a scenario of its own: the last login the server can
                # take, since auth-hook-free ends it.
                srv.check("ssh(1) still authenticates after all of the above",
                          srv.good_login("after-all"))
            {"auth-pending-drop": _pending_drop, "auth-hook-reenter": _hook_reenter,
             "auth-hook-nest": _hook_nest, "auth-hook-free": _hook_free}[s](srv)
        if "auth-hook-free" not in scenarios:
            srv.check("ssh(1) still authenticates after all of the above",
                      srv.good_login("after-all"))
        # One hook on the stack at a time: only where auth-hook-nest's
        # precondition proves hooks were delivered to overlap.
        srv.finish(hook_depth=1 if "auth-hook-nest" in scenarios else None)


def _pending_drop(srv: SelftestServer) -> None:
    """The fixture answers slowuser's password ~3 s after on_password returns
    (TICKS_SLOW); the client is killed well inside that window. A completion
    that finds nobody waiting must be refused as stale rather than written
    through freed connection memory."""
    check, log, pw = srv.check, srv.guest_log(), srv.passwords
    with srv.pw_clients() as clients:
        drop = clients.add(srv.pw_start("ssh-pending-drop.log", "slowuser", pw["slowuser"]),
                           "auth-pending-drop's killed client", 10)
        # Kill only once the password was really asked for -- otherwise
        # nothing is pending and the stale check fails for the wrong reason.
        asked = wait_prompt(srv, "ssh-pending-drop.log", 10)
        time.sleep(0.5)
        drop.terminate()
    # The stale completion itself, not a fixed guess (~3 s after the hook
    # returned); the exact count below is the assertion.
    log.wait("SERVER: COMPLETE-STALE", 10)
    after, _ = srv.pw_try("ssh-after-drop.log", "pwuser", pw["pwuser"], verbose=True,
                          timeout=60)
    check("auth-pending-drop PRECONDITION: the password was sent before the kill", asked == 1,
          f"prompted {asked} time(s)")
    check("auth-pending-drop: the late verdict was refused as stale, once",
          log.count("SERVER: COMPLETE-STALE") == 1)
    check("auth-pending-drop: no completion reported an error",
          log.count("SERVER: COMPLETE-ERR") == 0)
    check("auth-pending-drop: the server still logs the next user in",
          SUCCESS_PW_RE.search(after) is not None)


def _hook_reenter(srv: SelftestServer) -> None:
    """A hook (hookuser, ITERATE_US = 20 s) that dispatches the server's loop
    while the login grace expires underneath it. A hook reached from a
    connection's own on_recv cannot see that connection's reset, and ssh(1)
    never pipelines a password behind a pending failure, so the grace is the
    lever.

    THE MARGIN ARITHMETIC, from the guest's accept (t = 0, deadline at
    GRACE_SEC = 40 s): kex and the "none" query take ~1-3 s, askpass sleeps
    30 s, so the password reaches the hook at ~31-33 s, >= 7 s before the
    deadline; the hook dispatches 20 s (~31-33 -> ~51-53 s); on_reap ticks
    every 5 s, so the first tick past the deadline lands in (40, 45] s, >= 6 s
    inside the window. Shrinking either number can move the tick outside it,
    and then the recorded ACCEPT is applied and ssh AUTHENTICATES -- which
    the never-authenticated check turns into a red.

    THE WATCHDOG RIDES THE SAME WINDOW with a second client, Q, gated so its
    password lands just INSIDE A's hook (released when the guest reports
    A's hook entered: SERVER: PW-ALLOC ... hookuser) and can only be queued.
    The first sweep that can write the mid-hook line (hook + 5 s) finds Q
    queued, so that line's depth is 1; Q's own grace runs out at 40 s and
    the tick in (40, 45] reaps it STILL QUEUED; A's hook returns >= 6 s
    after Q is gone, so the slow-RETURN line's depth is a real 0. A login
    AHEAD of all of this blocks for BLOCK_MS without dispatching: a
    slow-RETURN line and, necessarily, no mid-hook line.

    THE PROOF IS TWO OBSERVATIONS TOGETHER: ITERATE-DONE 0 says the
    connection was still listed when the hook answered, so the verdict was
    recorded; ssh never authenticating says that recorded ACCEPT was not
    applied -- true only if the connection was marked for its drop DURING
    the hook."""
    check, log, pw = srv.check, srv.guest_log(), srv.passwords
    # FIRST, before anything else in this boot holds a hook: the login whose
    # hook BLOCKS for BLOCK_MS (6 s, over HOOK_BUDGET_MS) with axl_msleep,
    # dispatching nothing -- so the sweep that writes the mid-hook line
    # cannot run while it is held. First because of the rate limiter: its
    # slow-RETURN line is the first of the HOOK_SLOW kind (INFO), and the
    # HOOK_STALLED window is untouched, so a mid-hook line it must NOT
    # produce would land at INFO if a regression wrote one.
    block, _ = srv.pw_try("ssh-hook-block.log", "blockuser", pw["blockuser"], verbose=True,
                          timeout=60)
    log.wait("SERVER: BLOCK-DONE", 30)

    gate = srv.tmp / "reenter-gate-q"
    with srv.pw_clients() as clients:
        clients.add(srv.pw_start("ssh-hook-reenter.log", "hookuser", pw["hookuser"],
                                 sleep=REENTER_ASKPASS_SLEEP),
                    "auth-hook-reenter's client", CLIENT_LIMIT_S)
        # Q: pwuser, whose hook would answer at once -- if the server ever
        # parsed this password instead of queueing it, Q would AUTHENTICATE.
        clients.add(srv.pw_start("ssh-reenter-queued.log", "pwuser", pw["pwuser"], gate=gate),
                    "the queued client", CLIENT_LIMIT_S)
        # A's hook ENTERED (on_password prints PW-ALLOC before
        # check_password): only then is Q's password released, which makes
        # "queued, never parsed" structural rather than a race between two
        # sleeps. A guest that never enters fails the ITERATE rows.
        log.wait_since(0, 1, 90, r".*SERVER: PW-ALLOC .* hookuser.*")
        gate.touch()
        # The hook's own report ends the window, DONE or FAIL alike.
        log.wait("SERVER: ITERATE-", 90)
    asked = srv.pw_count("ssh-hook-reenter.log")
    q_asked = srv.pw_count("ssh-reenter-queued.log")
    after, _ = srv.pw_try("ssh-after-reenter.log", "pwuser", pw["pwuser"], verbose=True,
                          timeout=60)

    check("auth-hook-reenter PRECONDITION: the password was asked for once", asked == 1,
          f"prompted {asked} time(s)")
    check("auth-hook-reenter PRECONDITION: the hook dispatched the loop and answered, once",
          log.count("SERVER: ITERATE-DONE") == 1)
    check("auth-hook-reenter: the in-hook verdict was recorded (SERVER: ITERATE-DONE 0)",
          log.exact("SERVER: ITERATE-DONE 0") == 1)
    check("auth-hook-reenter: the connection reaped during its hook never authenticated",
          not logged_in(srv, "ssh-hook-reenter.log"))
    check("auth-hook-reenter: the recorded principal was released exactly once",
          log.count("SERVER: ITERATE-PRINCIPAL-RELEASED") == 1)
    check("auth-hook-reenter: no completion reported an error",
          log.count("SERVER: COMPLETE-ERR") == 0)
    check("auth-hook-reenter: the server still logs the next user in",
          SUCCESS_PW_RE.search(after) is not None)

    # --- the hook watchdog, NEW-1: every line is the FIRST of its kind in
    # this boot, so at INFO and asserted whole (audit_line).
    check("auth-hook-reenter PRECONDITION: the queued client asked for its password once",
          q_asked == 1, f"prompted {q_asked} time(s)")
    check("auth-hook-reenter PRECONDITION: the queued client never authenticated -- its "
          "password was queued, not parsed", not logged_in(srv, "ssh-reenter-queued.log"))
    # DEPTH 1, pinned: the one place a real, non-zero queue depth is seen (a
    # field nothing writes reads 0 for ever and looks healthy).
    check("auth-hook-reenter: the hook STILL RUNNING over budget is reported mid-hook, with "
          "the queue behind it",
          audit_line(log, r"Stalled password hook: authentication held [0-9]+ ms so far, "
                          r"1 connections waiting, for hookuser"))
    check("auth-hook-reenter: the reaper says the queued connection was starved behind a hook",
          audit_line(log, "Timeout before authentication for connection",
                     r" after waiting [0-9]+ ms behind another connection's authentication "
                     r"hook"))
    # The hook's OWN connection was never queued: the unchanged line, no
    # reason -- audit_line's anchoring asserts the absence.
    check("auth-hook-reenter: the connection that was NOT queued keeps the unchanged timeout "
          "line", audit_line(log, "Timeout before authentication for connection"))

    # THE UNDETECTABLE CASE, asserted as undetectable with its control: the
    # blocking hook's slow-RETURN line says the watchdog SAW it go over; the
    # 20 s hook's mid-hook line above says a dispatching hook gets one in
    # this very boot; only then does a count of 0 mean what it says.
    block_slow = audit_text_count(log, r"Slow password hook: authentication was held [0-9]+ "
                                       r"ms, 0 connections waiting, for blockuser")
    block_stalled = audit_text_count(log, r"Stalled password hook: authentication held [0-9]+ "
                                          r"ms so far, [0-9]+ connections waiting, for blockuser")
    # BLOCK-DONE 0 rather than the login alone: every other mode also ends
    # in a successful login.
    check("auth-hook-reenter PRECONDITION: the blocking hook ran its no-dispatch branch "
          "(SERVER: BLOCK-DONE 0)", log.exact("SERVER: BLOCK-DONE 0") == 1)
    check("auth-hook-reenter CONTROL: ...and the client whose hook blocked still logged in",
          SUCCESS_PW_RE.search(block) is not None)
    check(f"auth-hook-reenter: a hook that blocks without dispatching is still reported when it "
          f"RETURNS over budget ({block_slow})", block_slow == 1)
    check(f"auth-hook-reenter: ...and produces no mid-hook line at all, which nothing in this "
          f"process can ({block_stalled})", block_stalled == 0)

    # --- and the two things only the DEBUG level makes observable. The
    # control first: a line only the raised level can produce.
    debug_on = re.compile(r"ssh:[a-z_]+:[0-9]+: listening on port [0-9]+")
    check("auth-hook-reenter CONTROL: the ssh domain really is at DEBUG for this boot",
          any(debug_on.search(ln) for ln in log.lines()))
    # ONE mid-hook line for the 20 s hook: it spans three or four 5 s sweeps,
    # each past the budget, so an unlatched version writes one per sweep.
    hook_stalled = audit_text_count(log, r"Stalled password hook: authentication held [0-9]+ "
                                         r"ms so far, [0-9]+ connections waiting, for hookuser")
    check(f"auth-hook-reenter: ONE mid-hook line for the whole 20 s hook, not one per sweep "
          f"({hook_stalled})", hook_stalled == 1)
    # Its own slow-RETURN line, second of its kind inside the minute: DEBUG
    # only. A real 0: the queued client was reaped >= 6 s before it returned.
    hook_slow = audit_text_count(log, r"Slow password hook: authentication was held [0-9]+ ms, "
                                      r"0 connections waiting, for hookuser")
    check(f"auth-hook-reenter: the hook that DISPATCHED is reported on return too ({hook_slow})",
          hook_slow == 1)
    # The budget is LATCHED at hook entry: the blocking hook raised it to the
    # maximum from inside itself, so a version reading the CURRENT field at
    # report time writes no slow-return line (block_slow pins that). These
    # say the raise really happened and was undone.
    check("auth-hook-reenter PRECONDITION: the blocking hook raised the budget from inside "
          "itself (SERVER: BUDGET-SET 0)", log.exact("SERVER: BUDGET-SET 0") == 1)
    check("auth-hook-reenter PRECONDITION: ...and it was put back once that hook returned "
          "(SERVER: BUDGET-RESTORED 0)", log.exact("SERVER: BUDGET-RESTORED 0") == 1)


def _hook_nest(srv: SelftestServer) -> None:
    """THE ARRANGEMENT (P3 security review MED-3). B and then C connect and
    stop at their password prompts (gated); A connects last and answers at
    once; its hook dispatches for NEST_US (6 s). Inside that window the host
    releases B's password, and 1.5 s later C's. Without the one-hook rule
    B's hook runs inside A's and C's inside B's (HOOK-DEPTH-MAX 3); with it
    they run after A, one at a time, entering A, B, C -- FIFO, and that
    discriminates: on_accept pushes a new connection at the HEAD of the
    server's list, so a queue served in list order would run C before B.
    PRECONDITION: both released while A's hook was still on the stack (no
    NEST-DONE yet), or depth 1 proves nothing."""
    check, log, pw = srv.check, srv.guest_log(), srv.passwords
    gate_b, gate_c = srv.tmp / "nest-gate-b", srv.tmp / "nest-gate-c"
    with srv.pw_clients() as clients:
        clients.add(srv.pw_start("ssh-nest-b.log", "nestb", pw["nestb"], gate=gate_b),
                    "auth-hook-nest's client B", NEST_LIMIT_S)
        wait_prompt(srv, "ssh-nest-b.log", 30)
        clients.add(srv.pw_start("ssh-nest-c.log", "nestc", pw["nestc"], gate=gate_c),
                    "auth-hook-nest's client C", NEST_LIMIT_S)
        wait_prompt(srv, "ssh-nest-c.log", 30)
        clients.add(srv.pw_start("ssh-nest-a.log", "nesta", pw["nesta"]),
                    "auth-hook-nest's client A", NEST_LIMIT_S)
        log.wait("SERVER: NEST-ENTER", 30)
        done_at_b = log.count("SERVER: NEST-DONE")
        gate_b.touch()
        time.sleep(1.5)
        done_at_c = log.count("SERVER: NEST-DONE")
        gate_c.touch()
        # Three hooks report, DONE or FAIL: 3 x NEST_US in series plus margin.
        deadline = time.monotonic() + 60
        while (log.count("SERVER: NEST-DONE") + log.count("SERVER: NEST-FAIL") < 3
               and time.monotonic() < deadline):
            time.sleep(1)
    order = [ln.removeprefix("SERVER: NEST-ENTER ") for ln in log.lines()
             if ln.startswith("SERVER: NEST-ENTER ")]
    prompts = [srv.pw_count(f"ssh-nest-{c}.log") for c in "abc"]
    check("auth-hook-nest PRECONDITION: each client asked for its password once",
          prompts == [1, 1, 1], f"a, b, c prompted {prompts}")
    check(f"auth-hook-nest PRECONDITION: B's and C's passwords were released while A's hook "
          f"ran (NEST-DONE lines then: {done_at_b}, {done_at_c})",
          done_at_b == 0 and done_at_c == 0)
    check("auth-hook-nest: the hooks entered in arrival order (nesta nestb nestc)",
          order == ["nesta", "nestb", "nestc"], f"entered as: {' '.join(order) or '<none>'}")
    check("auth-hook-nest: all three hooks dispatched and answered (SERVER: NEST-DONE 0, x3)",
          log.exact("SERVER: NEST-DONE 0") == 3)
    check("auth-hook-nest: A logged in", logged_in(srv, "ssh-nest-a.log"))
    check("auth-hook-nest: B logged in after waiting, not dropped by the grace",
          logged_in(srv, "ssh-nest-b.log"))
    check("auth-hook-nest: C logged in after waiting, not dropped by the grace",
          logged_in(srv, "ssh-nest-c.log"))


def _hook_free(srv: SelftestServer) -> None:
    """The server freed from inside a hook's dispatch (P3 security review
    MED-1). The fixture's "free" hook arms a 1 s timer and dispatches 3 s;
    the timer calls axl_ssh_server_free(), which STOPS the server but cannot
    free it while this hook is on the stack; the hook then completes against
    the stopped-but-intact server. What proves what:
      FREED-IN-HOOK         the free RETURNED inside the dispatch -- no spin;
      BANNER-AFTER-FREE -1  set_banner on that address refused (AXL_ERR)
                            from the live-server table alone, never reading
                            the server (a store through it would also leak
                            its copy, which the leak verdict would show);
      FREE-DONE -5          the hook's completion refused (AXL_NOT_FOUND)
                            against the stopped server -- not a dangling
                            read (re-review NEW-6): the freed case is the
                            unit test test_ssh_auth_complete_after_free;
      finish()              the heartbeat and SERVER: DONE (the loop ran
                            on), MEM-CORRUPTION 0, and the leak verdict (only
                            the deferred step frees the server itself).
    The CONTROL login first proves SUCCESS_PW_RE matches in THIS run."""
    check, log, pw = srv.check, srv.guest_log(), srv.passwords
    control, _ = srv.pw_try("ssh-before-free.log", "pwuser", pw["pwuser"], verbose=True,
                            timeout=60)
    # Bounded: against a server that spins inside the free, nothing ever
    # closes this client's socket.
    freed, asked = srv.pw_try("ssh-hook-free.log", "freeuser", pw["freeuser"], verbose=True,
                              timeout=60)
    # The hook's own report ends the window (FREE-DONE or FREE-FAIL).
    log.wait("SERVER: FREE-", 30)
    check("auth-hook-free CONTROL: a password login succeeds before the free",
          SUCCESS_PW_RE.search(control) is not None)
    check("auth-hook-free PRECONDITION: the password was asked for once", asked == 1,
          f"prompted {asked} time(s)")
    check("auth-hook-free: the free returned inside the hook's dispatch (SERVER: FREED-IN-HOOK)",
          log.exact("SERVER: FREED-IN-HOOK") == 1)
    check("auth-hook-free: the hook's completion after the free was refused "
          "(SERVER: FREE-DONE -5)", log.exact("SERVER: FREE-DONE -5") == 1)
    # -1 is AXL_ERR, the "not live" answer: exactly, since AXL_INVALID would
    # also be non-zero and would mean something else.
    check("auth-hook-free: set_banner on the freed server is refused "
          "(SERVER: BANNER-AFTER-FREE -1)", log.exact("SERVER: BANNER-AFTER-FREE -1") == 1)
    check("auth-hook-free: the connection whose hook freed the server never authenticated",
          SUCCESS_PW_RE.search(freed) is None)
