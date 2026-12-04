"""The `sshd` tool's life around its sessions: the launcher's refusals and
options, read-only sessions, a client that stops reading, `sshd stop` with
sessions open, and a second console take-over. What a session sees while it
runs is test_sshd.py; a typed `exit` (the boot manager's part) is
test-sshd-remote-exit-qemu.sh.

sshd serves the console's own Shell (guest.console()), typed at on the
serial line; sessions are real OpenSSH clients (axltest.ssh) and the
scripted raw peer (ssh-peer.py, axltest.ssh.Peer). The run's authorized_keys
is keys\\ak, in a subdirectory and not beside sshd.efi, so a start without
-k or -P has no way to log in. Expected paths are the directory the Shell
runs in (FS<n>:\\lease-...\\); a typed path names it from the volume's root.

Scenarios, in run order:
  refusals        the launcher refuses, with its own line and deploying
                  nothing: no way to log in (no -k, no default file, no -P);
                  a -k file it cannot read; more than 8 -x ranges
  explicit-k      `sshd -k \\...\\keys\\ak` serves, says it found no sshd.conf
                  (naming the path beside sshd.efi), and the key logs in
  already-running a second `sshd` says the running server was not
                  reconfigured
  exempt-second   `-x A -x B` crosses to the driver as one list and BOTH
                  ranges apply: four failed logins at once from the host (B)
                  would activate a penalty that refuses the fifth connection,
                  and with B exempt the fifth logs in
  readonly        `sshd -R`: the launcher says (read-only); what a session
                  types never reaches the console -- not even the Shell's
                  echo -- while the console's output still reaches it
  stalled-client  the peer opens a shell with a 2 KB window and stops
                  reading, then `type` of a file whose VT stream is far past a
                  channel's 16 KB runs: a real ssh(1) session receives the
                  trailing sentinel line, the console shows it, and sshd logs
                  (DEBUG) that a session fell behind. When the stalled client
                  reads again it gets what was queued -- at most the window
                  plus the channel's 16 KB -- and then a repaint (`ESC[2J`)
                  holding the sentinel; nothing it missed is replayed
  stop-sessions   three sessions open (one larger than the console, so
                  confined to a scroll region), `sshd stop`: every ssh(1)
                  exits, the larger session's region is reset before the last
                  word, the console still runs commands, the driver's unload
                  prints one clean leak verdict, and `sshd` starts again
  conflict        a console-device fixture driver holds the take-over: `sshd`
                  refuses with its message and status 1, and deploys nothing
  nested-shell    `sshd` started from a Shell run inside the Shell, then
                  `sshd stop`: it stops cleanly and the outer Shell runs
                  commands. Each Shell registers 8 key notifies through
                  ConSplitter, which re-registers its whole list on the
                  take-over device when it adds it -- 17 with two Shells. A
                  device that refused one failed ConSplitter's ConInEx add,
                  its ConIn binding could then never be stopped, and `sshd
                  stop` reported it could not stop the server

Ported from test-sshd-lifecycle-qemu.sh (lib/sshd-lifecycle-lib.sh).
"""
from __future__ import annotations

import re
import secrets
import shutil
import time
from pathlib import Path

import pytest

from axltest import Guest
from axltest.guest import shipped_shell
from axltest.run import CLEAN_VERDICT_RE, HEAP_CORRUPT_RE, LEAK_MARKER, GuestError
from axltest.ssh import (Peer, SshSession, peer_adjust, peer_open, peer_req, ssh_keypair,
                         vt_lines)
from sshdlib import DEBUG_RE, LOG_PFX, Checks, Console, Net

pytestmark = [pytest.mark.arch("x64", "aa64"),
              pytest.mark.builds("sshd", "console-device-hold")]

PW = "p4f-demo-pw"
# A documentation range (RFC 5737) first: the host is in the SECOND range.
EXEMPT = "-x 192.0.2.0/24 -x 10.0.2.2/32"
LOG_HERE = "--log-port console"
SERVING = "sshd: serving the UEFI Shell on 10.0.2.15 port 22"
# The channel limit sshd sets, and the stalled peer's window.
CHAN_LIMIT = 16384
STALL_WINDOW = 2048
# Lines `type` prints while the peer is stalled: 800 x 46 bytes, about 36 KB
# of TEXT, twice the window plus the channel's limit. The text alone must
# be: the encoder sends an SGR only when the pen changes.
BIG_N = 800
BIG_LAST = f"big-{BIG_N:03d}-abcdefghijklmnopqrstuvwxyz0123456789"
BEHIND_RE = (rf"{DEBUG_RE}a session fell behind \(its client is not reading\); it will be "
             r"repainted \([0-9]+ more since the last report\)$")


def session_count(data: bytes, line: str) -> int:
    """How many terminal rows of @data are exactly @line (session_count)."""
    return vt_lines(data.decode("latin-1")).count(line)


@pytest.mark.guest("standard")
@pytest.mark.est(72)
def test_sshd_lifecycle(sshd_net: Net, guest: Guest, axl_build: Path, axl_arch: str,
                        tmp_path: Path) -> None:
    missing = [t for t in ("ssh", "ssh-keygen") if shutil.which(t) is None]
    if missing:
        pytest.fail(f"needs {', '.join(missing)} on the host", pytrace=False)
    check = Checks()
    key = ssh_keypair(tmp_path / "ssh")
    guest.put("keys/ak", f"{key.pub}\n")
    guest.put("big.txt", "".join(f"big-{i:03d}-abcdefghijklmnopqrstuvwxyz0123456789\r\n"
                                 for i in range(1, BIG_N + 1)))
    guest.stage(axl_build / "drivers" / "console-device-hold.efi", "console-device-hold.efi")
    # nested-shell runs a second Shell from the first: a standalone one.
    guest.stage(shipped_shell(axl_arch), "nested-shell.efi")
    g = sshd_net()
    port = g.forward(22)
    con = Console(g)
    try:
        steps(check, g, con, key.path, port, tmp_path)
    except Exception as e:  # noqa: BLE001 -- any step that cannot go on: a miss, not a lost report
        check("the steps ran to their end", False, f"{type(e).__name__}: {e}")
    finally:
        (tmp_path / "console.txt").write_text(con.text())
    lines = con.lines()
    check("leak gate: no leak report in the run", LEAK_MARKER not in con.text())
    # Every program typed printed its verdict: one per sshd.efi line, and
    # the driver's own at each of the five stops that unloaded it.
    verdicts = sum(1 for ln in lines if CLEAN_VERDICT_RE.search(ln))
    check(f"leak gate: every program's verdict is clean ({con.programs} sshd lines + 5 unloads)",
          verdicts == con.programs + 5, f"{verdicts} clean verdicts")
    bad = [ln for ln in lines if HEAP_CORRUPT_RE.search(ln)]
    check("no heap corruption reported in the run", not bad, f"{bad}")
    check.done()


def steps(check: Checks, g: Guest, con: Console, key: Path, port: int, tmp: Path) -> None:
    con.start()
    path = g.guest_dir.partition(":")[2].rstrip("\\")
    vol = g.guest_dir.partition(":")[0]
    cwd = f"{vol.upper()}:{path}\\"
    keyopt = f"-k {path}\\keys\\ak"
    serve = f"sshd.efi {LOG_HERE} {keyopt} -P {PW} {EXEMPT}"
    r = secrets.token_hex(4)

    # --- refusals -------------------------------------------------------------
    con.send("sshd.efi")
    check("refusals: no -k, no default file and no -P is refused",
          con.wait(f"sshd: no way to log in - give -k with an authorized_keys file, put one at "
                   f"{cwd}authorized_keys, or give -P", 1, 20))
    con.send(f"sshd.efi -k {path}\\nokeys")
    check("refusals: a -k file that is not there is refused",
          con.wait(f"sshd: cannot read {cwd}nokeys", 1, 20))
    con.send("sshd.efi -P x " + " ".join(f"-x 1.0.0.{i}/32" for i in range(1, 10)))
    check("refusals: a ninth -x range is refused", con.wait("sshd: at most 8 -x ranges", 1, 20))
    con.send("sshd.efi status")
    check("refusals: none of them deployed anything", con.wait("sshd: stopped", 1, 20))

    # --- explicit-k -------------------------------------------------------------
    con.send(serve)
    check("explicit-k: `sshd -k` serves", con.wait(SERVING, 1, 60))
    check("explicit-k: with no sshd.conf, the start names the file it looked for",
          con.exact(f"sshd: no {cwd}sshd.conf; using defaults") == 1)
    geo = re.findall(rf"{LOG_PFX}sshd: serving the UEFI Shell on 10\.0\.2\.15 port 22 "
                     r"\(console ([0-9]+)x([0-9]+)\)( read-only)?$", con.text(), re.M)
    # The console's size (R below is sized from it): a missing serving line
    # is a failure here, not a default that might be smaller than the console.
    check("explicit-k: the driver's serving line gives the console size", bool(geo))
    cols, rows = (int(geo[-1][1]), int(geo[-1][2])) if geo else (0, 0)
    with SshSession(port, key, tmp, "K") as k:
        k.wait_repaint(40)
        k.type(f"echo %T%-k{r}\r")
        check("explicit-k: the key in the -k file logs in, and the session runs a command",
              _waited(k, rf"^p4f-k{r}$"))

    # --- already-running ----------------------------------------------------------
    con.send("sshd.efi -P other")
    check("already-running: a second `sshd` leaves the running server as it is",
          con.wait("sshd: already running - the running server was not reconfigured; run 'sshd "
                   "stop' then 'sshd' again to change its options", 1, 20))

    # --- exempt-second ------------------------------------------------------------
    # Four failed logins together accrue 4 x 5 s, past the 15 s at which a
    # penalty activates (sshd's defaults): unless the host's range is
    # exempt, the fifth connection is refused at accept.
    bad = [Peer(port, f"wrong-{i}", "", tmp / f"peer-bad{i}.log") for i in range(1, 5)]
    for p in bad:
        p.wait(90)
        p.stop()
    nbad = sum(1 for p in bad if p.has("peer: auth failed"))
    check(f"exempt-second: four wrong passwords are each refused ({nbad})", nbad == 4)
    with Peer(port, PW, "hold:1", tmp / "peer-good.log") as good:
        good.wait(90)
    check("exempt-second: the fifth connection logs in -- the second -x range is exempt",
          good.has("peer: authenticated"))

    # --- readonly -------------------------------------------------------------------
    con.send("sshd.efi stop")
    con.wait("sshd: stopped", 2, 30)
    con.send(f"sshd.efi -R {LOG_HERE} {keyopt} {EXEMPT}")
    check("readonly: the launcher says the server is read-only",
          con.wait(f"{SERVING} (read-only)", 1, 60))
    with SshSession(port, key, tmp, "R") as ro:
        ro.wait_repaint(40)
        time.sleep(1)
        ro.type(f"echo %T%-ro{r}\r")
        con.send(f"echo %T%-rw{r}")
        check("readonly: the console's output still reaches the session",
              _waited(ro, rf"^p4f-rw{r}$"))
        time.sleep(2)
        n = sum(1 for ln in con.lines() if f"ro{r}" in ln)
        check(f"readonly: what the session typed never reached the console ({n} serial lines)",
              n == 0)
    con.send("sshd.efi stop")
    con.wait("sshd: stopped", 3, 30)

    # --- stalled-client ---------------------------------------------------------------
    # DEBUG for the sshd domain, read by the new driver image at its first log line.
    con.send("set AXL_LOG_LEVEL sshd:debug")
    con.send(serve)
    con.wait(SERVING, 2, 60)
    go = tmp / "s.go"
    script = (f"send:90:{peer_open(STALL_WINDOW)},expect:91,send:98:{peer_req('shell', 1)},"
              f"expect:99,await:{go},send:93:{peer_adjust(4000000)},expectdata:100000000")
    with Peer(port, PW, script, tmp / "peer-S.log") as s:
        s.wait_line("peer: got 99", 60)
        with SshSession(port, key, tmp, "W") as w:
            w.wait_repaint(40)
            time.sleep(1)
            behind0 = con.match(BEHIND_RE)
            con.send("type big.txt")
            con.send(f"echo %T%-sent{r}")
            check("stalled-client: a live session receives the sentinel after the burst",
                  _waited(w, rf"^p4f-sent{r}$", 60))
            check("stalled-client: the serial console shows it", con.wait(f"p4f-sent{r}", 1, 20))
            n = con.match(BEHIND_RE)
            check(f"stalled-client: sshd logs that a session fell behind ({behind0} -> {n})",
                  n > behind0)
            check("stalled-client: the stalled client is still connected", s.alive())
            # Output has stopped: the stalled client now reads.
            time.sleep(1)
            go.touch()
            deadline = time.monotonic() + 30
            while (session_count(s.stream(), f"p4f-sent{r}") < 1
                   and time.monotonic() < deadline):
                time.sleep(0.2)
            time.sleep(2)
            s.stop()
            stream = s.stream()
            last = stream.rfind(b"\x1b[2J")
            before, after = (stream[:last], stream[last:]) if last >= 0 else (stream, b"")
            clears = stream.count(b"\x1b[2J")
            check(f"stalled-client: the stalled session is repainted (a second clear: {clears})",
                  clears >= 2)
            check(f"stalled-client: only the window plus the channel's limit came before the "
                  f"repaint ({len(before)} <= {STALL_WINDOW + CHAN_LIMIT})",
                  len(before) <= STALL_WINDOW + CHAN_LIMIT)
            n, m = session_count(stream, f"p4f-sent{r}"), session_count(after, f"p4f-sent{r}")
            check(f"stalled-client: the sentinel reaches it once, in the repaint ({n}, {m} after "
                  "the last clear)", n == 1 and m == 1)
            n, m = session_count(before, BIG_LAST), session_count(after, BIG_LAST)
            check(f"stalled-client: the burst's last line is not replayed, only repainted ({n} "
                  f"before the last clear, {m} after)", n == 0 and m == 1)

    # --- stop-sessions ------------------------------------------------------------------
    # R is LARGER than the console both ways (its size, from the serving
    # line, is the firmware's choice): sshd confines it to the console's
    # rows with a scroll region, which `sshd stop` must reset.
    with (SshSession(port, key, tmp, "P") as sp, SshSession(port, key, tmp, "Q") as sq,
          SshSession(port, key, tmp, "R2", size=(cols + 20, rows + 10)) as sr):
        for x in (sp, sq, sr):
            x.wait_repaint(40)
        time.sleep(1)
        con.send("echo %T%-stop-begin")
        con.wait("p4f-stop-begin", 1, 20)
        stopped0 = con.exact("sshd: stopped")
        con.send("sshd.efi stop")
        check("stop-sessions: `sshd stop` with two sessions open prints 'sshd: stopped'",
              con.wait("sshd: stopped", stopped0 + 1, 30))
        for nm, x in (("P", sp), ("Q", sq), ("R", sr)):
            check(f"stop-sessions: session {nm}'s ssh(1) exits", x.wait_exit(20) is not None)
        n = len(re.findall(rb"\x1b\[1;\d+r", sr.received()))
        check(f"stop-sessions: the larger session R was confined to a scroll region ({n})", n >= 1)
        n = len(re.findall(rb"\x1b7\x1b\[r\x1b8\r\n\[sshd\] stopped\x1b\[K\r\n", sr.received()))
        check(f"stop-sessions: R's region is reset, cursor kept, before the last word, once ({n})",
              n == 1)
        n1 = len(re.findall(rb"(?<!\x1b8)\r\n\[sshd\] stopped\x1b\[K\r\n", sp.received()))
        n2 = len(re.findall(rb"\x1b\[r", sp.received()))
        check(f"stop-sessions: P (no region) is told, with no region reset ({n1}, {n2})",
              n1 == 1 and n2 == 0)
    con.send(f"echo %T%-local{r}")
    check("stop-sessions: the local console still runs commands", con.wait(f"p4f-local{r}", 1, 20))
    lines = con.lines()
    i = lines.index("p4f-stop-begin") if "p4f-stop-begin" in lines else len(lines)
    window = lines[i + 1:]
    window = window[:window.index("sshd: stopped")] if "sshd: stopped" in window else window
    n_ok = sum(1 for ln in window if re.search(rf"{LOG_PFX}mem: no leaks detected$", ln))
    n_leak = sum(1 for ln in window if LEAK_MARKER in ln)
    check(f"stop-sessions: the driver's own unload prints one clean leak verdict (clean={n_ok} "
          f"leak={n_leak})", n_ok == 1 and n_leak == 0)
    con.send("set -d AXL_LOG_LEVEL")
    serving0 = con.exact(SERVING)
    con.send(serve)
    check("stop-sessions: `sshd` starts again cleanly", con.wait(SERVING, serving0 + 1, 60))
    stopped0 = con.exact("sshd: stopped")
    con.send("sshd.efi stop")
    con.wait("sshd: stopped", stopped0 + 1, 30)

    # --- conflict -----------------------------------------------------------------------
    con.send("load console-device-hold.efi")
    check("conflict: the fixture driver holds the console take-over",
          con.wait("HOLD-READY", 1, 30))
    con.send(f"sshd.efi -P {PW}")
    check("conflict: `sshd` refuses with its message",
          con.wait("sshd: another console take-over is active (fbcon or a BMC application)", 1, 30))
    con.send("echo %T%-rc%lasterror%")
    check("conflict: and exits with status 1", con.wait("p4f-rc0x1", 1, 20))
    stopped0 = con.exact("sshd: stopped")
    con.send("sshd.efi status")
    check("conflict: nothing was deployed", con.wait("sshd: stopped", stopped0 + 1, 20))
    con.send("echo cdh-release")
    con.wait("HOLD-RELEASED", 1, 20)

    # --- nested-shell -------------------------------------------------------------------
    # -nostartup: no startup.nsh to run again. The variable T is volatile
    # and the nested Shell reads the same store. The outer Shell runs nothing
    # while the nested one is up, so the marker can only come from the nested
    # Shell: type it until that Shell answers.
    con.send("nested-shell.efi -nostartup -noversion")
    for _ in range(30):
        con.send(f"echo %T%-nested{r}")
        if con.wait(f"p4f-nested{r}", 1, 1):
            break
    check("nested-shell: a Shell runs inside the Shell", con.exact(f"p4f-nested{r}") >= 1)
    # Into the directory the outer Shell runs in.
    con.send(f"{vol}:")
    con.send(f"cd {path or chr(92)}")
    serving0 = con.exact(SERVING)
    con.send(serve)
    check("nested-shell: `sshd` serves the nested Shell", con.wait(SERVING, serving0 + 1, 60))
    with SshSession(port, key, tmp, "X") as nx:
        nx.wait_repaint(40)
        nx.type(f"echo %T%-nx{r}\r")
        check("nested-shell: a session runs a command in the nested Shell",
              _waited(nx, rf"^p4f-nx{r}$"))
    stopped0 = con.exact("sshd: stopped")
    refused0 = con.exact("sshd: could not stop the server")
    con.send("sshd.efi stop")
    check("nested-shell: `sshd stop` stops the server", con.wait("sshd: stopped", stopped0 + 1, 30))
    n = con.exact("sshd: could not stop the server") - refused0
    check(f"nested-shell: and does not report that it could not ({n})", n == 0)
    # `exit 7`: only the OUTER Shell sees 7 as %lasterror% -- the status of
    # the Shell.efi it ran -- so the marker proves the nested Shell is gone.
    con.send("exit 7")
    time.sleep(2)
    con.send("echo %T%-outer%lasterror%")
    check("nested-shell: the outer Shell runs commands after the nested one exits",
          con.wait("p4f-outer0x7", 1, 30))


def _waited(s: SshSession, pattern: str, timeout: float = 30) -> bool:
    try:
        s.wait_for(pattern, 1, timeout)
    except GuestError:
        return False
    return True
