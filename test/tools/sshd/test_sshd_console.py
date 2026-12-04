"""While `sshd` serves, the machine's serial console -- its only serial port
-- behaves exactly as it did before: sshd writes nothing to it.

Why it matters: the serial terminal driver draws by absolute cursor position
from a cursor model of its own. A line it did not write -- sshd's log, and
with -v one per packet -- scrolls the operator's terminal under it, and from
then on the Shell's typed line and its output are painted on the wrong rows,
over the log lines, and scroll away. On a server watched over
serial-over-LAN that read as "the Shell's output stopped".

The console is this test's subject, so it runs in the console's own Shell
(guest.console()), typed at on the serial line as an operator would, and
sshd serves THAT Shell. The operator's screen is the oracle: the serial
stream is fed to a real terminal (tmux, at the console's size) and its rows
are matched exactly. Sessions are real OpenSSH clients (axltest.ssh) on a
host port forwarded to the guest's 22 (Guest.forward).

  default  `sshd -v` says the log is not written while serving, because
           every port carries the console; with a session open and typing
           (a packet each way per key), no log line reaches the serial
           console, and a command typed on it reads on the operator's screen
           exactly: the prompt and the command on one row, its output on the
           next. The log is kept in memory: `sshd status` and `sshd log`
           print the session's login line. After `sshd stop` the console is
           still the Shell's, and `sshd log` says sshd is not running.
  none     `AxlLogPort none` in sshd.conf: `sshd -v` says so.
  missing  `--log-port 7` names a port the machine does not have: sshd
           refuses to start, saying so.
  opt-in   `--log-port 0` puts the log on the console's own port when asked:
           the session's login line reaches the serial console.

Ported from test-sshd-console-qemu.sh (lib/sshd-console-lib.sh); the
second-port machine is test-sshd-console-com2-qemu.sh, still bash.
"""
from __future__ import annotations

import os
import re
import secrets
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

from axltest import Guest
from axltest.run import CLEAN_VERDICT_RE, HEAP_CORRUPT_RE, LEAK_MARKER, GuestError
from axltest.ssh import SshSession, ssh_keypair
from sshdlib import DEBUG_RE, LOG_PFX, NOLOG, NOSTART, Checks, Console, Net

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.builds("sshd", "tools")]

PW = "con-pw"
NOLOG_NONE = "the log is not written while serving: AxlLogPort none"
SERVING_RE = r"^sshd: serving the UEFI Shell on 10\.0\.2\.15 port 22$"
ANY_LOG_RE = r"\[(DEBUG|INFO|WARNING|ERROR)\] "
ACCEPTED_RE = rf"{LOG_PFX}ssh: Accepted publickey for anyone from 10\.0\.2\.2 port [0-9]+$"
# `sshd status`/`sshd log`'s copy of a log line: a positioned indent, an ISO
# time, the padded level.
LOGGED_LOGIN_RE = (r"^ *[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]{15} \[INFO \] ssh: Accepted publickey "
                   r"for anyone from 10\.0\.2\.2 port [0-9]+$")


def between(lines: list[str], start: str, end: str) -> list[str]:
    """The lines after the first exactly @start, up to the first exactly
    @end after it (test_slice_log)."""
    if start not in lines:
        return []
    rest = lines[lines.index(start) + 1:]
    return rest[:rest.index(end)] if end in rest else rest


def render_until(raw: bytes, fixed: str, cols: int, rows: int, work: Path) -> list[str]:
    """The operator's screen when @fixed was printed: the serial stream up to
    the end of @fixed's first occurrence, drawn by tmux at @cols x @rows, one
    row per line, trailing blanks cut ([] when @fixed is not in the stream)."""
    at = raw.find(fixed.encode())
    if at < 0:
        return []
    stream = work / "render.raw"
    stream.write_bytes(raw[:at + len(fixed)])
    conf = work / "tmux-render.conf"
    conf.write_text("set -g status off\n")
    env = {k: v for k, v in os.environ.items() if k != "TMUX"}
    # A socket path of its own, short: a unix socket's is at most 107 bytes,
    # which a test's own directory can exceed.
    sockdir = tempfile.TemporaryDirectory(prefix="axl-tmux.")
    tmux = ["tmux", "-S", str(Path(sockdir.name) / "s"), "-f", str(conf)]
    screen, prev = "", None
    try:
        subprocess.run([*tmux, "new-session", "-d", "-x", str(cols), "-y", str(rows),
                        f"cat {stream}; sleep 60"], env=env, check=True, timeout=10)
        # Settled when two captures 0.2 s apart agree and @fixed is drawn.
        for _ in range(50):
            screen = subprocess.run([*tmux, "capture-pane", "-p"], env=env, capture_output=True,
                                    text=True, check=False, timeout=5).stdout
            if screen == prev and fixed in screen:
                break
            prev = screen
            time.sleep(0.2)
    finally:
        subprocess.run([*tmux, "kill-server"], env=env, capture_output=True, check=False,
                       timeout=5)
        sockdir.cleanup()
    return [ln.rstrip() for ln in screen.split("\n")]


@pytest.mark.guest("standard")
@pytest.mark.est(12)
def test_sshd_leaves_the_serial_console_alone(sshd_net: Net, guest: Guest, tmp_path: Path) -> None:
    missing = [t for t in ("tmux", "ssh", "ssh-keygen") if shutil.which(t) is None]
    if missing:
        pytest.fail(f"needs {', '.join(missing)} on the host", pytrace=False)
    check = Checks()
    key = ssh_keypair(tmp_path / "ssh")
    guest.put("authorized_keys", f"{key.pub}\n")
    guest.put("none.conf", "AxlLogPort none\r\n")
    g = sshd_net()
    port = g.forward(22)
    con = Console(g)
    try:
        body(check, g, con, key.path, port, tmp_path)
    except GuestError as e:
        # A step that cannot go on ends the steps, not the verdict: every
        # miss before it is reported with it.
        check("the steps ran to their end", False, str(e))
    finally:
        # What the operator saw, kept beside the test's other files.
        (tmp_path / "console.txt").write_text(con.text())
    check.done()


def body(check: Checks, g: Guest, con: Console, key: Path, port: int, tmp_path: Path) -> None:
    """The steps (the module docstring's list), on the console's Shell."""
    prompt = con.start()
    r = secrets.token_hex(4)

    def mark(tag: str) -> str:
        con.send(f"echo %T%-{tag}-{r}")
        return f"p4f-{tag}-{r}"

    def debug_msgs(lines: list[str]) -> list[str]:
        return [m.group(1) for ln in lines if (m := re.search(DEBUG_RE + r"(.*)$", ln))]

    # --- default: the only serial port is the console's ---------------------
    con.send(f"sshd.efi -v -P {PW}")
    check("one/default: `sshd -v` serves", con.wait_re(SERVING_RE, 1, 60))
    check("one/default: it says the log is not written, and why, once",
          debug_msgs(con.lines()).count(NOLOG) == 1)
    size = re.findall(r"console device installed \(([0-9]+)x([0-9]+),", con.text())
    cols, rows = (int(size[-1][0]), int(size[-1][1])) if size else (0, 0)
    check("one/default: the take-over names the console's size", bool(size))
    a = mark("a")
    check("one/default: the console runs a command while serving", con.wait(a, 1, 20))
    # A session that types: every key is a packet each way, the per-packet
    # DEBUG lines that once flooded the console.
    with SshSession(port, key, tmp_path, "s1") as s1:
        s1.wait_repaint(30)
        s1.type(f"echo %T%-s-{r}\r")
        try:
            s1.wait_for(rf"^p4f-s-{r}$", 1, 30)
        except GuestError as e:
            check("one/default: the session runs a command", False, str(e))
        b = mark("b")
        check("one/default: a command typed on the console runs", con.wait(b, 1, 20))
        window = between(con.lines(), a, b)
        # The window holds the session's own command (it drives this Shell):
        # it covers the packets, so an empty or missing one proves nothing.
        check("one/default: the window between the marks covers the session's command",
              f"p4f-s-{r}" in window, f"{window}")
        quiet = [ln for ln in window if re.search(ANY_LOG_RE, ln)]
        check("one/default: no log line reached the serial console while serving", not quiet,
              f"{quiet}")
        try:
            screen = render_until(con.raw(), b, cols, rows, tmp_path) if cols else []
        except (subprocess.SubprocessError, OSError) as e:
            screen = [f"tmux could not draw the screen: {e}"]
        cmd = f"{prompt} echo %T%-b-{r}"
        ok = cmd in screen and b in screen and screen.index(b) == screen.index(cmd) + 1
        check("one/default: the operator's screen shows the prompt and command on one row, "
              "the output on the next", ok, "\n".join(f"    | {ln}" for ln in screen))
        # `sshd status` first, while the log is short: this server logs at
        # DEBUG, a line per packet, so -n 1000 asks for all it kept; `sshd
        # log`'s copy is then the SECOND occurrence.
        con.send("sshd.efi status -n 1000")
        check("one/default: `sshd status` shows the login line under the state",
              con.wait_re(LOGGED_LOGIN_RE, 1, 20))
        con.send("sshd.efi log")
        check("one/default: `sshd log` prints the session's login line from memory",
              con.wait_re(LOGGED_LOGIN_RE, 2, 20))
        con.send("sshd.efi stop")
        check("one/default: `sshd stop` stops", con.wait("sshd: stopped", 1, 30))
        s1.wait_exit(20)
    c = mark("c")
    check("one/default: after `sshd stop` the console runs commands", con.wait(c, 1, 20))
    nr = con.exact("sshd: not running")
    con.send("sshd.efi log")
    check("one/default: `sshd log` with no server says so", con.wait("sshd: not running", nr + 1, 20))

    # --- none: the file turns the log off; -v says so -----------------------
    con.send("sshd.efi -T -f none.conf")
    check("one/none: `sshd -T` shows axllogport none", con.wait("axllogport none", 1, 20))
    n = mark("n")
    con.wait(n, 1, 20)
    con.send(f"sshd.efi -v -f none.conf -P {PW}")
    check("one/none: `sshd -v -f none.conf` serves", con.wait_re(SERVING_RE, 2, 60))
    after_n = con.lines()[con.lines().index(n) + 1:] if n in con.lines() else []
    check("one/none: `sshd -v` says the file turned the log off",
          debug_msgs(after_n).count(NOLOG_NONE) == 1)
    con.send("sshd.efi stop")
    check("one/none: `sshd stop` stops", con.wait("sshd: stopped", 2, 30))

    # --- missing: a port the machine does not have is refused, by number ----
    con.send(f"sshd.efi --log-port 7 -P {PW}")
    check("one/missing: `--log-port 7` is refused, naming the port",
          con.wait_re(r"\[ERROR\] +sshd: AxlLogPort/--log-port 7: no such serial port \(1 here\)$",
                      1, 60))
    check("one/missing: the launcher says the server did not start", con.wait(NOSTART, 1, 10))

    # --- opt-in: the console's own port, asked for by number ----------------
    con.send(f"sshd.efi --log-port 0 -P {PW}")
    check("one/opt-in: `--log-port 0` serves", con.wait_re(SERVING_RE, 3, 60))
    n0 = con.match(ACCEPTED_RE)
    with SshSession(port, key, tmp_path, "s2") as s2:
        s2.wait_repaint(30)
        check("one/opt-in: `--log-port 0` puts the login line on the console's port",
              con.wait_re(ACCEPTED_RE, n0 + 1, 30))
        con.send("sshd.efi stop")
        check("one/opt-in: `sshd stop` stops", con.wait("sshd: stopped", 3, 30))
        s2.wait_exit(20)
    done = mark("done")

    # end_boot: every program printed its memory verdict, each clean, and
    # no heap corruption. One teardown per sshd.efi line, and one more for
    # each stop that unloaded the service driver (three).
    check("one: the steps ended on the console", con.wait(done, 1, 20))
    text = con.text()
    check("one: no leak report on the console", LEAK_MARKER not in text)
    verdicts = sum(1 for ln in con.lines() if CLEAN_VERDICT_RE.match(ln))
    check(f"one: every program's verdict is clean ({con.programs} sshd lines + 3 unloads)",
          verdicts == con.programs + 3, f"{verdicts} clean verdicts")
    bad = [ln for ln in con.lines() if HEAP_CORRUPT_RE.search(ln)]
    check("one: no heap corruption reported", not bad, f"{bad}")
