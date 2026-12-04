"""The `sshd` tool: the live UEFI Shell over SSH, as real ssh(1) sessions see
it.

The console's own Shell (guest.console()) is typed at over the serial line,
exactly as an operator would: `sshd` deploys its resident driver and returns
to the prompt, and from then on the same Shell is reachable two ways at
once -- the serial console, which keeps painting (the take-over is
passthrough), and real ssh(1) sessions (axltest.ssh). Lifecycle (stop with
sessions open, read-only, a stalled client, a second take-over, the
launcher's refusals) is test_sshd_lifecycle.py.

Scenarios, in run order:
  status-before   `sshd status` before any start prints `sshd: stopped`
  serial-paste-plain  the control: SQ_N command lines (far more than the
                  device's 63-key ring) typed on the serial console in ONE
                  write, before any take-over -- each runs exactly once
  ctrl-c-ahead-plain  the control: a Ctrl-C typed behind AHEAD_N keys of
                  type-ahead into a looping script breaks it
  start           `sshd` prints its serving line; the driver logs its own
                  serving line with the console size
  serial-paste    the same paste with sshd running: every line still runs
                  exactly once (the take-over's read timer moves keys into
                  the device ring only while it has room)
  ctrl-c-ahead    the same Ctrl-C with sshd running breaks the script
  shell-command   session A (the authorized_keys beside sshd.efi, no -k):
                  ssh(1) prints the geometry banner once, the session opens
                  with the repaint, and a command typed into it runs -- its
                  output line in the session and on the console exactly once
  stderr          `sshd -T -x bogus` typed in T (tmux, the console's size)
                  after a page of output: its StdErr line is on T's RENDERED
                  screen exactly once, whole, with the next prompt below it;
                  in A's stream and on the console exactly once; the control
                  (`ls` of a missing file, the Shell's own error) likewise;
                  and sshd's OWN log is not in the session, only on the console
  paste           a 200-character command line in ONE write runs exactly
  paste-lines     a several-KB paste of 70 command lines runs each once
  idle            a connected session on a quiet console receives no bytes
  two-sessions    both sessions type into, and watch, one console
  late-joiner     C joins: the banner once, the repaint's clear first, the
                  marker on screen exactly once
  late-joiner-stream  D (the raw peer) joins during a fast burst: the repaint
                  first, no line twice, the burst's end once
  ctrl-c          Ctrl-C typed in A breaks a looping script within CTRL_C_S
  ctrl-c-stall    the negative control: `stall` never polls the break flag
  ctrl-c-paste    Ctrl-C behind a paste longer than the key ring breaks the
                  script, then the paste runs whole
  ctrl-c-serial   the same break typed on the LOCAL serial console
  split-input     the raw peer sends what ssh(1) never splits on purpose: a
                  UTF-8 character and an escape sequence cut across packets,
                  LF and CRLF line endings (a CRLF split too), and a command
                  longer than the key ring in ONE packet
  exec-refused    `ssh host cmd` is refused with ssh(1)'s own message
  status-running  `sshd status` prints `sshd: running on 10.0.2.15`
  stop            `sshd stop` prints `sshd: stopped`, and the driver's own
                  unload prints the one clean verdict before that line
  status-after    `sshd status` prints `sshd: stopped` again

Ported from test-sshd-qemu.sh.
"""
from __future__ import annotations

import re
import secrets
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from axltest import Guest
from axltest.run import CLEAN_VERDICT_RE, HEAP_CORRUPT_RE, LEAK_MARKER, GuestError
from axltest.ssh import (Peer, SshSession, TmuxSsh, peer_data, peer_open, peer_req, ssh_keypair,
                         vt_lines)
from sshdlib import LOG_PFX, Checks, Console, Net

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.builds("sshd", "tools")]

PW = "p4f-demo-pw"
SERVING = "sshd: serving the UEFI Shell on 10.0.2.15 port 22"
IDLE_S = 8              # quiet console with a session attached
CTRL_C_S = 3            # the prompt is back this soon after a Ctrl-C
STALL_US = 5000000      # the negative control's stall ...
STALL_MIN_S = 4.5       # ... and the least time its prompt can take
SQ_N = 6                # command lines in each serial paste
# Keys typed ahead of a Ctrl-C into a script that never reads them: more
# than the device ring (63), fewer than OVMF TerminalDxe's own queue
# (measured: a plain Shell breaks behind 100, not behind 150).
AHEAD_N = 100
AHEAD_S = 10
# Lines in the burst a session joins in the middle of: long enough to
# outlast the join on a loaded host.
BURST_N = 3000
ERRLINE = "sshd: -x bogus is not an IPv4 address or CIDR range"
# `loop.nsh TAG`: every line carries TAG, which each scenario makes its own
# -- an untagged it3 left on screen by an earlier run would satisfy a later
# "the script is running" wait at once (the Shell resets its break before
# each command it reads, discarding a Ctrl-C sent too early).
LOOP_NSH = """@echo -off
for %a run (1 300)
  echo %T%-%1-it%a
  sleep.efi 0.1
endfor
echo %T%-%1-loopdone
"""


def session_count(data: bytes, line: str) -> int:
    """How many terminal rows of @data are exactly @line."""
    return vt_lines(data.decode("latin-1")).count(line)


def _waited(s: SshSession, pattern: str, timeout: float = 30) -> bool:
    try:
        s.wait_for(pattern, 1, timeout)
    except GuestError:
        return False
    return True


def _until(ok: Callable[[], bool], timeout: float) -> float:
    """Wait until @ok() holds (polling 0.2 s) or @timeout; the elapsed time."""
    t0 = time.monotonic()
    while not ok() and time.monotonic() - t0 < timeout:
        time.sleep(0.2)
    return time.monotonic() - t0


@pytest.mark.guest("standard")
@pytest.mark.est(95)
def test_sshd(sshd_net: Net, guest: Guest, axl_build: Path, tmp_path: Path) -> None:
    missing = [t for t in ("tmux", "ssh", "ssh-keygen") if shutil.which(t) is None]
    if missing:
        pytest.fail(f"needs {', '.join(missing)} on the host", pytrace=False)
    check = Checks()
    key = ssh_keypair(tmp_path / "ssh")
    # sshd finds the key beside sshd.efi with no -k: the default this proves.
    guest.put("authorized_keys", f"{key.pub}\n")
    guest.put("burst.nsh", f"@echo -off\nfor %a run (1 {BURST_N})\n  echo %T%-ls%a\nendfor\n")
    guest.put("fill.txt", "".join(f"fill-{i}\r\n" for i in range(1, 81)))
    guest.put("loop.nsh", LOOP_NSH)
    g = sshd_net()
    port = g.forward(22)
    con = Console(g)
    try:
        steps(check, g, con, key.path, port, tmp_path)
    except Exception as e:  # noqa: BLE001 -- a step that cannot go on: a miss, not a lost report
        check("the steps ran to their end", False, f"{type(e).__name__}: {e}")
    finally:
        (tmp_path / "console.txt").write_text(con.text())
    lines = con.lines()
    bad = [ln for ln in lines if HEAP_CORRUPT_RE.search(ln)]
    check("no heap corruption reported in the run", not bad, f"{bad}")
    # The bash's leak gate: no leak report, and verdicts were printed. Not
    # an exact count: loop.nsh runs sleep.efi (a verdict each) until a
    # Ctrl-C lands, at a point no test can name.
    check("leak gate: every verdict in the run is clean",
          LEAK_MARKER not in con.text() and any(CLEAN_VERDICT_RE.search(ln) for ln in lines))
    check.done()


def steps(check: Checks, g: Guest, con: Console, key: Path, port: int, tmp: Path) -> None:
    prompt = con.start()
    cwd = prompt[:-1]
    sq = secrets.token_hex(4)
    r = secrets.token_hex(4)

    def serial_paste(tag: str, label: str) -> None:
        """SQ_N command lines typed in ONE write on the serial console; each
        output line is 70 characters, whole on one row, matched exactly."""
        out = [f"p4f-{tag}{i}-{sq}-{i:050d}" for i in range(1, SQ_N + 1)]
        g.type("".join(f"echo %T%-{tag}{i}-{sq}-{i:050d}\r" for i in range(1, SQ_N + 1)))
        con.wait(out[-1], 1, 40)
        time.sleep(1)
        for i, ln in enumerate(out, 1):
            n = con.exact(ln)
            check(f"{label}: pasted line {i} of {SQ_N} ran exactly once ({n})", n == 1)

    def ctrl_c_ahead(tag: str, label: str) -> None:
        """A Ctrl-C behind AHEAD_N typed-ahead keys into loop.nsh breaks it."""
        con.send(f"loop.nsh {tag}{sq}")
        check(f"{label}: the looping script is running", con.wait(f"p4f-{tag}{sq}-it3", 1, 30))
        g.type("y" * AHEAD_N)
        g.type("\x03")
        t0 = time.monotonic()
        g.type("\x1b")
        con.send(f"echo %T%-{tag}{sq}")
        con.wait(f"p4f-{tag}{sq}", 1, 45)
        dt = time.monotonic() - t0
        check(f"{label}: a Ctrl-C behind {AHEAD_N} typed-ahead keys brings the prompt back "
              f"within {AHEAD_S}s ({dt:.1f}s)", dt <= AHEAD_S)
        n = con.exact(f"p4f-{tag}{sq}")
        check(f"{label}: the command typed after it runs exactly once ({n})", n == 1)
        n = con.exact(f"p4f-{tag}{sq}-loopdone")
        check(f"{label}: the script never finished ({n})", n == 0)

    # --- status-before / serial-paste-plain / ctrl-c-ahead-plain -----------
    con.send("sshd.efi status")
    check("status-before: `sshd status` prints 'sshd: stopped'", con.wait("sshd: stopped", 1, 20))
    serial_paste("sqp", "serial-paste-plain")
    ctrl_c_ahead("cap", "ctrl-c-ahead-plain")

    # --- start --------------------------------------------------------------
    con.send(f"sshd.efi --log-port console -P {PW} -x 10.0.2.2/32")
    check("start: the launcher prints its serving line", con.wait(SERVING, 1, 60))
    geo = re.findall(rf"{LOG_PFX}sshd: serving the UEFI Shell on 10\.0\.2\.15 port 22 "
                     r"\(console ([0-9]+)x([0-9]+)\)( read-only)?$", con.text(), re.M)
    check("start: the driver logs its serving line with the console size", bool(geo))
    cols, rows = (int(geo[-1][1]), int(geo[-1][2])) if geo else (80, 25)
    geom = f"sshd: the console is {cols}x{rows}; a smaller terminal waits until it is enlarged"

    def banner_count(name: str) -> int:
        err = (tmp / f"{name}.err").read_text(errors="replace").replace("\r", "").split("\n")
        return err.count(geom)

    # --- serial-paste / ctrl-c-ahead, with sshd running -------------------
    serial_paste("sqs", "serial-paste")
    ctrl_c_ahead("cas", "ctrl-c-ahead")

    with SshSession(port, key, tmp, "A") as a:
        try:
            shell_command(check, con, a, banner_count, r)
            stderr(check, con, a, key, port, tmp, cols, rows, prompt, cwd, r)
            pastes(check, a, r)
            idle(check, a)
            sessions(check, con, a, key, port, tmp, banner_count, r)
            late_stream(check, a, port, tmp, rows)
            ctrl_c(check, g, con, a, r)
            split_input(check, a, port, tmp, r)
            exec_refused(check, con, key, port, tmp, r)
        except Exception as e:  # noqa: BLE001 -- the session steps end; stop and its verdict still run
            check("the session steps ran to their end", False, f"{type(e).__name__}: {e}")
        finally:
            # What session A received, kept for the triage of a red run.
            (tmp / "A.out").write_bytes(a.received())

    # --- status-running / stop / status-after ---------------------------------
    running0 = con.exact("sshd: running on 10.0.2.15")
    con.send("sshd.efi status")
    check("status-running: `sshd status` prints 'sshd: running on 10.0.2.15'",
          con.wait("sshd: running on 10.0.2.15", running0 + 1, 20))
    con.send("echo %T%-stop-begin")
    con.wait("p4f-stop-begin", 1, 20)
    con.send("sshd.efi stop")
    check("stop: `sshd stop` prints 'sshd: stopped'", con.wait("sshd: stopped", 2, 30))
    time.sleep(1)
    # The driver's unload runs INSIDE `sshd stop`, before the launcher prints
    # its result: the verdicts between the marker and that line are the
    # driver's alone.
    lines = con.lines()
    window = lines[lines.index("p4f-stop-begin") + 1:] if "p4f-stop-begin" in lines else []
    window = window[:window.index("sshd: stopped")] if "sshd: stopped" in window else window
    n_ok = sum(1 for ln in window if re.search(rf"{LOG_PFX}mem: no leaks detected$", ln))
    n_leak = sum(1 for ln in window if LEAK_MARKER in ln)
    check(f"stop: the driver's own unload prints one clean leak verdict (clean={n_ok} "
          f"leak={n_leak})", n_ok == 1 and n_leak == 0)
    con.send("sshd.efi status")
    check("status-after: `sshd status` prints 'sshd: stopped' again",
          con.wait("sshd: stopped", 3, 20))


def shell_command(check: Checks, con: Console, a: SshSession,
                  banner_count: Callable[[str], int], r: str) -> None:
    a.wait_repaint(40)
    time.sleep(1)
    n = banner_count("A")
    check(f"shell-command: ssh(1) prints the console geometry banner once ({n})", n == 1)
    first = a.received()[:4]
    check(f"shell-command: the session's first bytes are the repaint's clear ({first!r})",
          first == b"\x1b[2J")
    a.type(f"echo %T%-{r}\r")
    check("shell-command: the command's output line arrives in the session",
          _waited(a, rf"^p4f-{r}$"))
    time.sleep(1)
    n = a.count(rf"^p4f-{r}$")
    check(f"shell-command: the output line arrives in the session exactly once ({n})", n == 1)
    n = con.exact(f"p4f-{r}")
    check(f"shell-command: the serial console shows the same line exactly once ({n})", n == 1)


def stderr(check: Checks, con: Console, a: SshSession, key: Path, port: int, tmp: Path,
           cols: int, rows: int, prompt: str, cwd: str, r: str) -> None:
    """A tool's StdErr line, judged on the RENDERED screen of a terminal the
    console's size (tmux) after the next prompt is drawn: at the bottom,
    where the error scrolled the screen, the prompt lands on a fresh row and
    the line stays whole -- the case asserted, after a page of output."""
    with TmuxSsh(port, key, tmp, "T", size=(cols, rows)) as t:
        t.wait_screen(prompt, 40)
        t.text("cls")
        t.keys("Enter")
        time.sleep(1)
        t.text("type fill.txt")
        t.keys("Enter")
        t.wait_screen("fill-80", 20)
        t.text("sshd.efi -T -x bogus")
        t.keys("Enter")
        _waited(a, rf"^{re.escape(ERRLINE)}$", 20)
        time.sleep(2)
        screen = t.screen()
        n = screen.count(ERRLINE)
        check(f"stderr: the session's screen shows the tool's error line exactly once ({n})",
              n == 1)
        last = [ln for ln in screen if ln][-1:] or [""]
        check(f"stderr: and the next prompt is drawn after it ('{last[0]}')", last[0] == prompt)
    n = a.count(rf"^{re.escape(ERRLINE)}$")
    check(f"stderr: a tool's error line reaches session A's stream exactly once ({n})", n == 1)
    n = con.exact(ERRLINE)
    check(f"stderr: the serial console shows it exactly once ({n})", n == 1)
    # sshd's OWN log is the operator's, never the user's terminal: A's login
    # was logged (on the console), and no line of the driver's log is in
    # the session. Another program's log line (a launcher's verdict) is the
    # session's to see, as a screen in ErrOut would.
    n = sum(1 for ln in a.lines() if "ssh: Accepted" in ln)
    check(f"sshd-log: the login's 'ssh: Accepted' log line is not in the session ({n})", n == 0)
    n = a.count(r"\[(ERROR|WARN|INFO|DEBUG|TRACE)\] +sshd?(:[a-z_0-9]+:[0-9]+)?: ")
    check(f"sshd-log: no line of the driver's log is in the session ({n})", n == 0)
    n = con.match(rf"{LOG_PFX}ssh: Accepted publickey for anyone from 10\.0\.2\.2 port [0-9]+$")
    check(f"sshd-log: the serial log has A's and T's 'ssh: Accepted publickey' lines ({n})",
          n == 2)
    # The control: a Shell command's own error (on StdOut), once either way.
    a.type(f"ls nosuch{r}\r")
    lserr = f"ls: File Not Found - '{cwd}'"
    _waited(a, rf"^{re.escape(lserr)}$", 20)
    time.sleep(1)
    n = a.count(rf"^{re.escape(lserr)}$")
    check(f"stderr: control -- a Shell error line reaches the session exactly once ({n})", n == 1)
    n = con.exact(lserr)
    check(f"stderr: control -- the serial console shows it exactly once ({n})", n == 1)


def pastes(check: Checks, a: SshSession, r: str) -> None:
    # --- paste: 200 bytes in one write: `echo %T%-<rand>-` (18), a 181-digit
    # payload, CR. Any key lost past the ring's 63 changes the payload or
    # loses the Enter.
    payload = "".join(str(i % 10) for i in range(181))
    line = f"echo %T%-{r}-{payload}"
    assert len(line) + 1 == 200, f"the paste fixture is {len(line) + 1} bytes, not 200"
    a.type(f"{line}\r")
    _until(lambda: a.joined_count(f"p4f-{r}-{payload}") >= 1, 30)
    time.sleep(1)
    n = a.joined_count(f"p4f-{r}-{payload}")
    check(f"paste: the pasted line's whole output arrives in the session exactly once ({n})",
          n == 1)
    # --- paste-lines: 70 command lines, ~4.6 KB, one write.
    tail40 = "0123456789" * 4
    a.type("".join(f"echo %T%-k{i:02d}-{r}-{tail40}\r" for i in range(1, 71)))
    _waited(a, rf"^p4f-k70-{r}-{tail40}$", 90)
    time.sleep(1)
    once = sum(1 for i in range(1, 71) if a.count(rf"^p4f-k{i:02d}-{r}-{tail40}$") == 1)
    check(f"paste-lines: all 70 pasted lines ran, each output exactly once ({once})", once == 70)


def idle(check: Checks, a: SshSession) -> None:
    """A connected session on a console nobody writes to receives NOTHING:
    a session stuck BEHIND, or a repaint that never completes, would resend
    the screen every tick."""
    time.sleep(1)
    size0 = len(a.received())
    time.sleep(IDLE_S)
    size1 = len(a.received())
    check(f"idle: {IDLE_S}s on a quiet console sends the session nothing ({size0} -> {size1} "
          "bytes)", size0 == size1)


def sessions(check: Checks, con: Console, a: SshSession, key: Path, port: int, tmp: Path,
             banner_count: Callable[[str], int], r: str) -> None:
    with SshSession(port, key, tmp, "B") as b:
        b.wait_repaint(40)
        time.sleep(1)
        a.type(f"echo %T%-a{r}\r")
        _waited(b, rf"^p4f-a{r}$", 20)
        time.sleep(1)
        n = b.count(rf"^p4f-a{r}$")
        check(f"two-sessions: what A runs shows in B exactly once ({n})", n == 1)
        b.type(f"echo %T%-b{r}\r")
        _waited(a, rf"^p4f-b{r}$", 20)
        time.sleep(1)
        n = a.count(rf"^p4f-b{r}$")
        check(f"two-sessions: what B types runs and shows in A exactly once ({n})", n == 1)
        n = con.exact(f"p4f-b{r}")
        check(f"two-sessions: and on the serial console exactly once ({n})", n == 1)
    a.type(f"echo %T%-lj{r}\r")
    _waited(a, rf"^p4f-lj{r}$", 20)
    time.sleep(0.5)
    with SshSession(port, key, tmp, "C") as c:
        c.wait_repaint(40)
        time.sleep(2)
        n = banner_count("C")
        check(f"late-joiner: ssh(1) prints the console geometry banner once ({n})", n == 1)
        check("late-joiner: the joiner's first bytes are the repaint's clear",
              c.received()[:4] == b"\x1b[2J")
        n = c.count(rf"^p4f-lj{r}$")
        check(f"late-joiner: the marker already on screen is in the repaint exactly once ({n})",
              n == 1)


def late_stream(check: Checks, a: SshSession, port: int, tmp: Path, rows: int) -> None:
    """D joins while the console is busy: the join must flush what is
    buffered to everyone BEFORE taking D's snapshot, or D gets those lines
    twice. D is the raw peer, logged in and waiting before the burst
    starts, so its shell request lands mid-burst on demand."""
    go = tmp / "d.go"
    script = (f"await:{go},send:90:{peer_open(1048576)},expect:91,"
              f"send:98:{peer_req('shell', 1)},expect:99,expectdata:100000000")
    with Peer(port, PW, script, tmp / "peer-D.log") as d:
        d.wait_line("peer: authenticated", 60)
        t0 = time.monotonic()
        a.type("burst.nsh\r")
        # Past a screenful, so the burst's first line has scrolled off before
        # D joins: what D sees is a window of the burst, never all of it.
        _waited(a, rf"^p4f-ls{rows + 20}$", 30)
        go.touch()
        t_go = time.monotonic()
        _waited(a, rf"^p4f-ls{BURST_N}$", 90)
        t_end = time.monotonic()
        time.sleep(1)
        d.stop()
        stream = d.stream()
    (tmp / "D.out").write_bytes(stream)
    burst = [ln for ln in vt_lines(stream.decode("latin-1")) if re.fullmatch(r"p4f-ls[0-9]+", ln)]
    distinct, dups = len(set(burst)), len(burst) - len(set(burst))
    # How a host-load flake on the mid-burst bound reads apart from a defect.
    with open("/proc/loadavg") as f:
        load = f.read().split()[0]
    print(f"  late-joiner-stream: D saw {distinct} distinct burst lines, from "
          f"{burst[0] if burst else '-'}; told to join at line {rows + 20} after "
          f"{t_go - t0:.2f}s, burst over after {t_end - t0:.2f}s; load {load}")
    check("late-joiner-stream: D's first bytes are the repaint's clear", stream[:4] == b"\x1b[2J")
    check(f"late-joiner-stream: D joined mid-burst (it saw more than a screen, less than all: "
          f"{distinct} of {BURST_N})", rows < distinct < BURST_N)
    check(f"late-joiner-stream: no burst line reached D twice ({dups} duplicated)", dups == 0)
    n = session_count(stream, f"p4f-ls{BURST_N}")
    check(f"late-joiner-stream: the burst's last line reached D exactly once ({n})", n == 1)


def ctrl_c(check: Checks, g: Guest, con: Console, a: SshSession, r: str) -> None:
    # --- ctrl-c: one iteration is a 0.1 s sleep.efi plus an echo, so 300
    # take 30 s or more: a prompt within CTRL_C_S of the Ctrl-C means the
    # break landed.
    a.type(f"loop.nsh lc{r}\r")
    check("ctrl-c: the looping script is running", _waited(a, rf"^p4f-lc{r}-it3$"))
    a.type("\x03")
    t0 = time.monotonic()
    a.type(f"echo %T%-ac{r}\r")
    _waited(a, rf"^p4f-ac{r}$", 40)
    dt = time.monotonic() - t0
    check(f"ctrl-c: the prompt is back and runs a command within {CTRL_C_S}s of Ctrl-C "
          f"({dt:.1f}s)", dt <= CTRL_C_S)
    n = a.count(rf"^p4f-ac{r}$")
    check(f"ctrl-c: the command typed after it runs exactly once ({n})", n == 1)
    n = a.count(rf"^p4f-lc{r}-loopdone$")
    check(f"ctrl-c: the script never finished ({n})", n == 0)
    a.type("sshd.efi status\r")
    check("ctrl-c: sshd is still running", con.wait("sshd: running on 10.0.2.15", 1, 20))
    # --- ctrl-c-stall: the negative control.
    a.type(f"stall {STALL_US}\r")
    t0 = time.monotonic()
    time.sleep(0.5)
    a.type("\x03")
    a.type(f"echo %T%-ns{r}\r")
    _waited(a, rf"^p4f-ns{r}$", 40)
    dt = time.monotonic() - t0
    check(f"ctrl-c-stall: a Ctrl-C does not cut a stall short (next command after {dt:.1f}s "
          f">= {STALL_MIN_S}s)", dt >= STALL_MIN_S)
    n = a.count(rf"^p4f-ns{r}$")
    check(f"ctrl-c-stall: the command typed behind it runs exactly once ({n})", n == 1)
    # --- ctrl-c-paste: the script never reads the console, so the paste
    # fills the 63-key ring and the rest waits in the session's queue. No
    # Enter in the paste: after the break the Shell reads the type-ahead as
    # its next line, and the Enter sent last completes it.
    pb = "".join(str(i % 10) for i in range(100))
    a.type(f"loop.nsh lp{r}\r")
    check("ctrl-c-paste: the looping script is running", _waited(a, rf"^p4f-lp{r}-it3$"))
    a.type(f"echo %T%-pb{r}-{pb}")
    time.sleep(1)
    a.type("\x03")
    t0 = time.monotonic()
    a.type("\r")
    dt = _until(lambda: a.joined_count(f"p4f-pb{r}-{pb}") >= 1, 40)
    check(f"ctrl-c-paste: Ctrl-C behind a {len(pb)}-digit paste breaks the script (the paste "
          f"ran {dt:.1f}s after it, <= {CTRL_C_S}s)", dt <= CTRL_C_S)
    time.sleep(1)
    n = a.joined_count(f"p4f-pb{r}-{pb}")
    check(f"ctrl-c-paste: the paste then runs whole, exactly once ({n})", n == 1)
    n = a.count(rf"^p4f-lp{r}-loopdone$")
    check(f"ctrl-c-paste: the script never finished ({n})", n == 0)
    # --- ctrl-c-serial: typed on the LOCAL serial console; session A idle.
    con.send(f"loop.nsh lsr{r}")
    check("ctrl-c-serial: the looping script is running", con.wait(f"p4f-lsr{r}-it3", 1, 30))
    g.type("\x03")
    t0 = time.monotonic()
    con.send(f"echo %T%-sc{r}")
    con.wait(f"p4f-sc{r}", 1, 40)
    dt = time.monotonic() - t0
    check(f"ctrl-c-serial: a local Ctrl-C brings the prompt back within {CTRL_C_S}s ({dt:.1f}s)",
          dt <= CTRL_C_S)
    n = con.exact(f"p4f-sc{r}")
    check(f"ctrl-c-serial: the command typed after it runs exactly once ({n})", n == 1)
    n = con.exact(f"p4f-lsr{r}-loopdone")
    check(f"ctrl-c-serial: the script never finished ({n})", n == 0)


def split_input(check: Checks, a: SshSession, port: int, tmp: Path, r: str) -> None:
    """Each `send:94` is its own SSH packet, and its own data callback in
    the server. Session A watches."""
    long = "".join(str(i % 10) for i in range(150))
    script = (f"send:90:{peer_open(1048576)},expect:91,send:98:{peer_req('shell', 1)},expect:99"
              # a UTF-8 character (e-acute, C3 A9) cut after its lead byte,
              # then an escape sequence (Left, ESC [ D) cut after its ESC:
              # `Y` lands before the `X`
              f",send:94:{peer_data(b'echo %T%-sp' + bytes([0xc3]))}"
              f",send:94:{peer_data(bytes([0xa9]) + r.encode() + b'X' + bytes([0x1b]))}"
              f",send:94:{peer_data(b'[DY' + bytes([0x0d]))}"
              # LF alone, and CRLF, are each one Enter
              f",send:94:{peer_data(f'echo %T%-lf{r}' .encode() + b'\n')}"
              f",send:94:{peer_data(f'echo %T%-cr{r}'.encode() + b'\r\n')}"
              # a CRLF cut between its CR and its LF: still one Enter, and the
              # next line starts clean
              f",send:94:{peer_data(f'echo %T%-cs{r}'.encode() + b'\r')}"
              f",send:94:{peer_data(b'\n' + f'echo %T%-cz{r}'.encode() + b'\r')}"
              # a command longer than the key ring, in one packet
              f",send:94:{peer_data(f'echo %T%-pp{r}-{long}'.encode() + b'\n')}"
              ",hold:15")
    with Peer(port, PW, script, tmp / "peer-split.log"):
        _until(lambda: a.joined_count(f"p4f-pp{r}-{long}") >= 1, 30)
        time.sleep(1)
        n = a.count(rf"^p4f-sp\xe9{r}YX$")
        check(f"split-input: a split UTF-8 character and a split Left arrow arrive as their keys "
              f"({n})", n == 1)
        n = a.count(rf"^p4f-lf{r}$")
        check(f"split-input: LF is Enter ({n})", n == 1)
        n = a.count(rf"^p4f-cr{r}$")
        check(f"split-input: CRLF is one Enter ({n})", n == 1)
        n = a.count(rf"^p4f-cs{r}$") * 10 + a.count(rf"^p4f-cz{r}$")
        check(f"split-input: a CRLF split across packets is one Enter, the next line clean ({n})",
              n == 11)
        n = a.joined_count(f"p4f-pp{r}-{long}")
        check(f"split-input: a {len(long)}-digit command in one packet runs whole ({n})", n == 1)


def exec_refused(check: Checks, con: Console, key: Path, port: int, tmp: Path, r: str) -> None:
    # ssh(1) as the bash ran it: no -tt, and no -v/-E, so its own message
    # is on its stderr.
    try:
        p = subprocess.run(["ssh", "-p", str(port), "-o", "StrictHostKeyChecking=no",
                            "-o", "UserKnownHostsFile=/dev/null", "-o", "BatchMode=yes",
                            "-o", "ConnectTimeout=20", "-o", "IdentitiesOnly=yes",
                            "-o", "IdentityAgent=none", "-i", str(key), "anyone@127.0.0.1",
                            f"echo ex{r}"], stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, timeout=60, check=False)
        rc, err = p.returncode, p.stderr
    except subprocess.TimeoutExpired as e:
        # As the bash's `timeout 60` gave 124: a miss, and the steps go on.
        # text=True decodes what ssh wrote, but a timeout's partial capture
        # is the raw bytes.
        rc, err = 124, (e.stderr or b"").decode(errors="replace")
    check(f"exec-refused: ssh(1) exits nonzero ({rc})", rc != 0)
    n = err.replace("\r", "").split("\n").count("exec request failed on channel 0")
    check(f"exec-refused: ssh(1) says 'exec request failed on channel 0' ({n})", n == 1)
    time.sleep(1)
    n = sum(1 for ln in con.lines() if f"ex{r}" in ln)
    check(f"exec-refused: nothing reached the console ({n} serial lines name the command)", n == 0)
