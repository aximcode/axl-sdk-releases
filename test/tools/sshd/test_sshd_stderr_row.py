"""In an ssh session, standard error shares the console's one cursor with
standard output: what test-stderr-row-qemu.sh shows on the serial terminal,
on the screen an ssh(1) user sees.

The session is a console device in both the ConOut and the StdErr fan-out,
and never ConOut's first device: the Shell draws its prompt from the first
device's cursor record, which a line written through StdErr does not move,
so the prompt was drawn over the session's error lines. What keeps them in
step is that libaxl writes an error line through the ConOut fan-out (the
backend's console_write_err, its mErrSplitter) whenever StdErr is the
console -- so the session gets it as a ConOut device, cursor and all; its
StdErr tag is not on that path.

The oracle is the session's screen as a terminal draws it (ssh(1) in tmux,
axltest.ssh.TmuxSsh), every row matched exactly, a log line's clock as `T`:
a tool's interleaved stdout, stderr and log lines and the teardown's leak
verdict, then the pack stub's lines for a corrupt packed image, each
command's prompt on its own row; then lines measured against the console's
width, each line exactly that wide followed by the next on the very next
row.

sshd serves the console's own Shell (guest.console()): the session types
into an interactive Shell, which an agent-run line has none of.

Ported from test-sshd-stderr-row-qemu.sh (lib/wrap-rows-lib.sh's rows).
"""
from __future__ import annotations

import difflib
import re
import shutil
import time
from pathlib import Path

import pytest

from axltest import Guest
from axltest.images import pack_corrupt_copy
from axltest.run import CLEAN_VERDICT_RE, HEAP_CORRUPT_RE, LEAK_MARKER, GuestError
from axltest.ssh import TmuxSsh, ssh_keypair
from sshdlib import Checks, Console, Net

pytestmark = [pytest.mark.arch("x64", "aa64"),
              pytest.mark.builds("sshd", "stderr-row", "pack-fixture-w")]

PE_MACHINE = {"X64": 34404, "AARCH64": 43620}
SERVING = "sshd: serving the UEFI Shell on 10.0.2.15 port 22"
# The screen after stderr-row.efi, `echo`, the corrupt packed image and
# `echo`, written with a boot's prompt; the lease's replaces it.
EXPECTED = """FS0:\\> stderr-row.efi
SR-partial SR-line
SR-err-1
SR-out-2
SR-mix SR-err-2
T [ERROR] stderr-row: SR-log-1
SR-out-3
T [INFO]  mem: no leaks detected
FS0:\\> echo %T%-after
p4f-after
FS0:\\> pack-corrupt.efi
axl-pack: packed image is corrupt -- re-reading from the volume (attempt 1 of 2)
axl-pack: packed image is corrupt -- re-reading from the volume (attempt 2 of 2)
axl-pack: packed image is corrupt
FS0:\\> echo %T%-done
p4f-done
FS0:\\>"""
# stderr-row.c's SR_LOG_PREFIX_LEN: a log line's prefix, clock included.
LOG_PREFIX_LEN = 36


def wrap_text(tag: str, length: int) -> str:
    """@tag then dots, @length characters in all (stderr-row.c's wrap_text)."""
    return (tag + "." * length)[:length]


def wrap_rows(cols: int) -> list[str]:
    """What `stderr-row.efi wrap` writes at @cols columns, as @cols-wide rows:
    each line on the row after the one before it, the one past the width
    taking two; a log line's clock as `T` (wrap-rows-lib.sh's wrap_rows)."""
    lines = [wrap_text("SR-W1", cols), wrap_text("SR-W2", cols - 1), wrap_text("SR-W3", cols + 1),
             wrap_text("SR-W4", cols), wrap_text("SR-W5", cols), wrap_text("SR-W6", cols),
             "T [ERROR] stderr-row: " + wrap_text("SR-W7", cols - LOG_PREFIX_LEN),
             wrap_text("SR-W8", cols), wrap_text("SR-W9", cols), "", "SR-W-END",
             "T [INFO]  mem: no leaks detected"]
    rows: list[str] = []
    for ln in lines:
        rows += [ln[:cols], ln[cols:]] if len(ln) > cols else [ln]
    return rows


def session_screen(t: TmuxSsh) -> list[str]:
    """The session's screen: a log line's clock as `T`, blank trailing rows
    dropped (sshd-stderr-row's session_screen)."""
    rows = [re.sub(r"^[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)? \[", "T [", ln) for ln in t.screen()]
    while rows and rows[-1] == "":
        rows.pop()
    return rows


def diff(want: list[str], got: list[str]) -> str:
    """The screens' difference, as the bash test's diff showed it: the rows
    that differ, not every row after the first that moved."""
    return "\n".join(f"    | {ln}" for ln in difflib.unified_diff(want, got, "expected", "screen",
                                                                     lineterm=""))


@pytest.mark.guest("standard")
@pytest.mark.est(18)
def test_stderr_shares_the_sessions_cursor(sshd_net: Net, guest: Guest, axl_build: Path,
                                           axl_arch: str, tmp_path: Path) -> None:
    missing = [t for t in ("tmux", "ssh", "ssh-keygen") if shutil.which(t) is None]
    if missing:
        pytest.fail(f"needs {', '.join(missing)} on the host", pytrace=False)
    check = Checks()
    key = ssh_keypair(tmp_path / "ssh")
    corrupt = tmp_path / "pack-corrupt.efi"
    pack_corrupt_copy(axl_build / "pack-fixture-w.efi", corrupt, PE_MACHINE[axl_arch])
    guest.stage(axl_build / "stderr-row.efi")
    guest.stage(corrupt)
    guest.put("authorized_keys", f"{key.pub}\n")
    g = sshd_net()
    port = g.forward(22)
    con = Console(g)
    try:
        body(check, con, key.path, port, tmp_path)
    except GuestError as e:
        # A step that cannot go on ends the steps, not the verdict.
        check("the steps ran to their end", False, str(e))
    finally:
        (tmp_path / "console.txt").write_text(con.text())
    check.done()


def body(check: Checks, con: Console, key: Path, port: int, tmp_path: Path) -> None:
    """The steps, the session typing into the Shell sshd serves."""
    prompt = con.start()
    con.send("sshd.efi")
    if not con.wait(SERVING, 1, 60):
        raise GuestError("sshd did not start")
    with TmuxSsh(port, key, tmp_path, "S") as t:
        if not t.wait_screen(prompt, 40):
            log = (tmp_path / "ssh-S.log").read_text(errors="replace").splitlines()[-20:]
            raise GuestError("the ssh session never showed the Shell:\n" + "\n".join(t.screen())
                             + f"\n--- ssh's log (tail; its stderr: {t.err}) ---\n"
                             + "\n".join(log))

        def cmd(line: str) -> None:
            t.text(line)
            t.keys("Enter")

        # 80x25, set here rather than taken from the firmware (whose default
        # text mode is its own choice): at 80 columns the pack stub's
        # 80-character re-read lines are exactly a row wide, the edge this
        # suite exists to show. Set once the session has joined: a console
        # device joining makes the console pick its mode again.
        cmd("mode 80 25")
        time.sleep(1)
        cmd("stderr-row.efi size")
        check("the guest reports its console size", con.wait_re(r"SR-SIZE [0-9]+x[0-9]+$", 1, 30))
        sizes = re.findall(r"SR-SIZE ([0-9]+)x", con.text())
        cols = int(sizes[-1]) if sizes else 0
        check(f"the console is the 80 columns `mode 80 25` set ({cols})", cols == 80)

        cmd("cls")
        time.sleep(1)
        cmd("stderr-row.efi")
        check("session: stderr-row.efi runs", con.wait("SR-out-3", 1, 30))
        time.sleep(1)
        cmd("echo %T%-after")
        con.wait("p4f-after", 1, 20)
        time.sleep(1)
        cmd("pack-corrupt.efi")
        con.wait_re(r"axl-pack: packed image is corrupt$", 1, 30)
        time.sleep(1)
        cmd("echo %T%-done")
        con.wait("p4f-done", 1, 20)
        time.sleep(1)
        want = EXPECTED.replace("FS0:\\>", prompt).split("\n")
        got = session_screen(t)
        check("session: the screen reads every stdout and stderr line in order, each prompt on "
              "its own row", got == want, diff(want, got))

        # Lines measured against the width: exactly it (stdout, two in a
        # row, stderr, a log line), one short of it and one past it.
        cmd("cls")
        time.sleep(1)
        cmd("stderr-row.efi wrap")
        con.wait_re("SR-W-END", 1, 30)
        time.sleep(1)
        cmd("echo %T%-wrapped")
        con.wait("p4f-wrapped", 1, 20)
        time.sleep(1)
        want = [f"{prompt} stderr-row.efi wrap", *wrap_rows(80), f"{prompt} echo %T%-wrapped",
                "p4f-wrapped", prompt]
        got = session_screen(t)
        check("session: a line exactly the width is followed by the next on the very next row",
              got == want, diff(want, got))
    # end_boot: no leak report, no heap corruption, and every program's
    # clean verdict: sshd.efi's, stderr-row.efi's three. The corrupt packed
    # image never runs its payload, so it prints none.
    text = con.text()
    check("boot: no leak report", LEAK_MARKER not in text)
    verdicts = sum(1 for ln in con.lines() if CLEAN_VERDICT_RE.search(ln))
    check("boot: every program printed a clean verdict (sshd and three stderr-row runs)",
          verdicts == 4, f"{verdicts} clean verdicts")
    bad = [ln for ln in con.lines() if HEAP_CORRUPT_RE.search(ln)]
    check("boot: no heap corruption reported", not bad, f"{bad}")
