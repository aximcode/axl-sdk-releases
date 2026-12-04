"""The UEFI Shell's `edit` driven over ssh through several open / modify /
save (F2) / exit (F3) cycles, with the file changed from the Shell between
them, and the file's EXACT bytes asserted after every step.

Every key goes through a real ssh(1) in a tmux window (axltest.ssh.TmuxSsh,
an xterm): tmux sends the F-keys, arrows, Home/End and Delete as a terminal
does, and the take-over turns them back into the keys a USB keyboard reports.
F2/F3, never ^S/^Q: ^S is also the Shell's output-halt key. sshd serves the
console's own Shell (an agent line has no prompt to type at).

Two oracles for the bytes:
  guest  after every step the session types `echo %T%-s<N>`, `hexdump.efi
         FILE`, `echo %T%-e<N>`, and the serial console's lines between the
         two markers that match `^[0-9a-f]{8}: ` are compared, whole lines
         and all of them, with xxd(1) of the expected bytes (hexdump.efi
         prints xxd's format; its leak-verdict line does not match the
         pattern). The per-step oracle: the file is live in the guest.
  host   at the end rt2.txt, new.txt and u.txt are read straight off the
         lease's working directory on the host and compared with the
         expected bytes: a second oracle that does not go through the guest.
         The directory is listed too: rt.txt is not in it, and rt2.txt is
         (the control that the listing sees the directory). Read with the
         guest still up, and safely: the directory is a virtio-fs share, not
         a FAT image whose cache could hold unwritten blocks (the bash test
         had to power a booted guest off first), and every write it holds
         was read back by a later hexdump before the host looks. Run only
         when every step ran: after a stop, the files of the steps that
         never ran would read as misses of their own.

Each edit session ends at the Shell: after F3 the session types `echo
%T%-x<N>` and the console must show its output line. A key left in the
queue by the editor, or an editor still running, breaks that line -- and
ends the steps: every later one would type into the editor.

The expectations follow EDK2's FileBuffer rules: a file without a BOM saves
as ASCII, a NEW file and one with FF FE as UCS-2 with a BOM; every line keeps
its own line ending and a new line takes the previous one's; nothing follows
the last line, so a file ending in CRLF reloads with an empty last line and
saves back as it was. `echo >> FILE` on an ASCII file fails ("Unable to
redirect file."), so the Shell side appends with `>>a`.

Steps (rt.txt starts as `alpha\\r\\nbeta\\r\\n`, written by the host):
  s0   control: rt.txt as staged (proves the comparator reads bytes)
  s1   edit rt.txt, type X, save                    Xalpha\\r\\nbeta\\r\\n
  s2   Shell: echo gamma >>a rt.txt                 ...\\r\\ngamma\\r\\n
  s3   edit, Down End, type !, save                 beta! on line 2
  s4   edit, Down Down Home Enter, save             an empty line 3
  s5   edit, Delete, Down End BSpace, save          X and ! gone
  s6   Shell: cp -q rt.txt rt2.txt, del -q rt.txt   rt2.txt as s5; `ls rt.txt`
       fails with %lasterror% 0xE (SHELL_NOT_FOUND)
  s7   edit new.txt (absent), type hi, save         FF FE h\\0 i\\0
  s8a  Shell: echo hi > u.txt                       UCS-2, CRLF
  s8b  edit u.txt, type o, save                     FF FE o\\0 h\\0 i\\0 CR\\0 LF\\0
  s9a  edit rt2.txt, F3 with no change              unchanged
  s9b  edit rt2.txt, type Z, F3, "File modified", n unchanged

Ported from test-sshd-edit-qemu.sh.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from axltest import Guest
from axltest.run import CLEAN_VERDICT_RE, HEAP_CORRUPT_RE, LEAK_MARKER, GuestError
from axltest.ssh import TmuxSsh, ssh_keypair
from sshdlib import Checks, Console, Net

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.builds("sshd", "tools")]

SERVING = "sshd: serving the UEFI Shell on 10.0.2.15 port 22"
HEX_RE = re.compile(r"^[0-9a-f]{8}: ")
CPU_EXCEPTION_RE = re.compile(r"Exception Type|Synchronous Exception")
S5 = b"alpha\r\nbeta\r\n\r\ngamma\r\n"


class Stop(Exception):
    """The session is not at the Shell: every later step would type into
    whatever holds the keyboard, and fail on a timeout that proves nothing."""


def xxd(data: bytes) -> list[str]:
    """xxd(1)'s lines for @data: hexdump.efi prints its format."""
    out = subprocess.run(["xxd"], input=data, capture_output=True, check=True).stdout
    return out.decode().splitlines()


class Edit:
    """The steps' vocabulary: lines typed in the session, waits on the
    console, and each step's two byte oracles."""

    def __init__(self, check: Checks, con: Console, t: TmuxSsh) -> None:
        self.check = check
        self.con = con
        self.t = t
        self.want: dict[str, bytes] = {}
        self.hexdumps = 0

    def cmd(self, line: str) -> None:
        self.t.text(line)
        self.t.keys("Enter")

    def mark(self, tag: str) -> bool:
        """The session's `echo %T%-TAG` ran: its line is on the console."""
        self.cmd(f"echo %T%-{tag}")
        return self.con.wait(f"p4f-{tag}", 1, 30)

    def expect_bytes(self, step: str, file: str, want: bytes) -> None:
        """The guest's hexdump of @file, between this step's markers, is
        exactly xxd of @want."""
        self.want[step] = want
        self.cmd(f"echo %T%-s{step}")
        self.cmd(f"hexdump.efi {file}")
        self.hexdumps += 1
        self.cmd(f"echo %T%-e{step}")
        if not self.con.wait(f"p4f-e{step}", 1, 30):
            self.check(f"{step}: {file} -- the read-back finished", False)
            return
        lines = self.con.lines()
        start, end = f"p4f-s{step}", f"p4f-e{step}"
        if start not in lines or end not in lines[lines.index(start):]:
            self.check(f"{step}: {file} -- both read-back markers are on the console", False)
            return
        i = lines.index(start)
        window = lines[i + 1:i + lines[i:].index(end)]
        got = [ln for ln in window if HEX_RE.match(ln)]
        self.check(f"{step}: {file} is exactly {want!r}", got == xxd(want),
                   "want:\n" + "\n".join(xxd(want)) + "\ngot:\n" + "\n".join(got or ["(nothing)"]))

    def edit_open(self, step: str, file: str) -> None:
        """`edit FILE`, waiting for the editor's title bar. The previous
        editor cleared the screen on its way out, so a title still showing
        would make the wait vacuous: a miss of its own."""
        screen = self.t.screen()
        if any("UEFI EDIT" in ln for ln in screen):
            self.check(f"{step}: no editor on the screen before `edit {file}`", False,
                       "\n".join(screen))
            return
        self.cmd(f"edit {file}")
        self.check(f"{step}: edit opens {file}", self.t.wait_screen(f"UEFI EDIT {file} ", 30))

    def edit_save(self, step: str, file: str, lines: int) -> None:
        """F2; the prompt names FILE and Enter keeps that name; the status
        bar reports LINES lines written (EDK2's own count)."""
        self.t.keys("F2")
        ok = self.t.wait_screen(f"File to Save: [{file}]", 20)
        if ok:
            self.t.keys("Enter")
            ok = self.t.wait_screen(f" {lines} Lines Written", 20)
        self.check(f"{step}: F2 saves {lines} line{'s' if lines > 1 else ''}", ok)

    def at_shell(self, label: str, tag: str) -> None:
        """The session's next command runs exactly, or the steps end here."""
        if self.mark(tag):
            return
        self.check(label, False, "the session's screen:\n" + "\n".join(self.t.screen()))
        raise Stop(tag)

    def edit_exit(self, step: str) -> None:
        """F3 out of an unmodified (or just-saved) buffer, then the next
        command runs exactly: the editor is gone and left no key behind."""
        self.t.keys("F3")
        self.at_shell(f"{step}: after F3 the Shell runs the next command exactly", f"x{step}")


@pytest.mark.guest("standard")
@pytest.mark.est(15)
def test_edit_round_trips_over_ssh(sshd_net: Net, guest: Guest, axl_build: Path,
                                   tmp_path: Path) -> None:
    missing = [t for t in ("tmux", "ssh", "ssh-keygen", "xxd") if shutil.which(t) is None]
    if missing:
        pytest.fail(f"needs {', '.join(missing)} on the host", pytrace=False)
    check = Checks()
    key = ssh_keypair(tmp_path / "ssh")
    guest.stage(axl_build / "tools" / "hexdump.efi")
    guest.put("authorized_keys", f"{key.pub}\n")
    guest.put("rt.txt", "alpha\r\nbeta\r\n")
    g = sshd_net()
    port = g.forward(22)
    con = Console(g)
    ed: Edit | None = None
    completed = False
    try:
        prompt = con.start()
        con.send("sshd.efi")
        if not con.wait(SERVING, 1, 60):
            raise GuestError("sshd did not start")
        with TmuxSsh(port, key.path, tmp_path, "E") as t:
            if not t.wait_screen(prompt, 40):
                raise GuestError("the ssh session never showed the Shell:\n" + "\n".join(t.screen()))
            ed = Edit(check, con, t)
            steps(ed)
            completed = True
    except Stop:
        pass
    except GuestError as e:
        check("the steps ran to their end", False, str(e))
    finally:
        (tmp_path / "console.txt").write_text(con.text())
    if ed is not None and completed:
        host_oracle(check, g, ed)
    # end_boot: every program printed its verdict, each clean (sshd's, and
    # each hexdump's -- `edit`, `cp`, `del`, `ls` and `echo` are the
    # Shell's own); no heap corruption, no CPU exception.
    lines = con.lines()
    check("leak gate: no leak report", LEAK_MARKER not in con.text())
    want = 1 + (ed.hexdumps if ed else 0)
    verdicts = sum(1 for ln in lines if CLEAN_VERDICT_RE.search(ln))
    check(f"leak gate: every program's verdict is clean (sshd + {want - 1} hexdumps)",
          verdicts == want, f"{verdicts} clean verdicts")
    bad = [ln for ln in lines if HEAP_CORRUPT_RE.search(ln)]
    check("no heap corruption reported in the run", not bad, f"{bad}")
    exc = [ln for ln in lines if CPU_EXCEPTION_RE.search(ln)]
    check("no CPU exception reported in the run", not exc, f"{exc}")
    check.done()


def steps(ed: Edit) -> None:
    """s0..s9b, in order (the module docstring's table)."""
    ed.check("session: a command typed in tmux runs on the Shell", ed.mark("ready"))
    # s0 -- the comparator, on bytes the host wrote.
    ed.expect_bytes("s0", "rt.txt", b"alpha\r\nbeta\r\n")
    # s1 -- an existing ASCII file stays ASCII.
    ed.edit_open("s1", "rt.txt")
    ed.t.text("X")
    ed.edit_save("s1", "rt.txt", 3)
    ed.edit_exit("s1")
    ed.expect_bytes("s1", "rt.txt", b"Xalpha\r\nbeta\r\n")
    # s2 -- the Shell appends between edits.
    ed.cmd("echo gamma >>a rt.txt")
    ed.expect_bytes("s2", "rt.txt", b"Xalpha\r\nbeta\r\ngamma\r\n")
    # s3 -- a key at the end of line 2.
    ed.edit_open("s3", "rt.txt")
    ed.t.keys("Down", "End")
    ed.t.text("!")
    ed.edit_save("s3", "rt.txt", 4)
    ed.edit_exit("s3")
    ed.expect_bytes("s3", "rt.txt", b"Xalpha\r\nbeta!\r\ngamma\r\n")
    # s4 -- Enter splits a line: the new one takes CRLF.
    ed.edit_open("s4", "rt.txt")
    ed.t.keys("Down", "Down", "Home", "Enter")
    ed.edit_save("s4", "rt.txt", 5)
    ed.edit_exit("s4")
    ed.expect_bytes("s4", "rt.txt", b"Xalpha\r\nbeta!\r\n\r\ngamma\r\n")
    # s5 -- Delete and Backspace.
    ed.edit_open("s5", "rt.txt")
    ed.t.keys("DC", "Down", "End", "BSpace")
    ed.edit_save("s5", "rt.txt", 5)
    ed.edit_exit("s5")
    ed.expect_bytes("s5", "rt.txt", S5)
    # s6 -- copy then delete from the Shell; the old name is gone.
    ed.cmd("cp -q rt.txt rt2.txt")
    ed.cmd("del -q rt.txt")
    ed.expect_bytes("s6", "rt2.txt", S5)
    ed.cmd("ls rt.txt")
    ed.cmd("echo %T%-ls%lasterror%")
    ed.check("s6: `ls rt.txt` fails with %lasterror% 0xE", ed.con.wait("p4f-ls0xE", 1, 30))
    # s7 -- a new file is UCS-2 with a BOM, and no newline after its last line.
    ed.edit_open("s7", "new.txt")
    ed.t.text("hi")
    ed.edit_save("s7", "new.txt", 1)
    ed.edit_exit("s7")
    ed.expect_bytes("s7", "new.txt", b"\xff\xfeh\x00i\x00")
    # s8 -- the Shell's `>` writes UCS-2; edit keeps it UCS-2.
    ed.cmd("echo hi > u.txt")
    ed.expect_bytes("s8a", "u.txt", b"\xff\xfeh\x00i\x00\r\x00\n\x00")
    ed.edit_open("s8b", "u.txt")
    ed.t.text("o")
    ed.edit_save("s8b", "u.txt", 2)
    ed.edit_exit("s8b")
    ed.expect_bytes("s8b", "u.txt", b"\xff\xfeo\x00h\x00i\x00\r\x00\n\x00")
    # s9 -- leaving without saving changes nothing.
    ed.edit_open("s9a", "rt2.txt")
    ed.edit_exit("s9a")
    ed.expect_bytes("s9a", "rt2.txt", S5)
    ed.edit_open("s9b", "rt2.txt")
    ed.t.text("Z")
    ed.t.keys("F3")
    # The prompt is "... (Yes/No/Cancel) ? " -- capture-pane drops the
    # trailing space. Its 'n' takes no Enter (a one-character input bar): an
    # Enter would be a stray key for the Shell.
    ed.check("s9b: F3 on a modified buffer asks to save",
             ed.t.wait_screen("File modified. Save (Yes/No/Cancel) ?", 20))
    ed.t.text("n")
    ed.at_shell("s9b: answering n returns to the Shell, which runs the next command exactly",
                "xs9b")
    ed.expect_bytes("s9b", "rt2.txt", S5)


def host_oracle(check: Checks, g: Guest, ed: Edit) -> None:
    """The lease's working directory read on the host, never through the
    guest: each file is its step's bytes, and the listing has rt2.txt and
    not rt.txt."""
    for name, step in (("rt2.txt", "s9b"), ("new.txt", "s7"), ("u.txt", "s8b")):
        want = ed.want.get(step)
        path = g.host_dir / name
        got = path.read_bytes() if path.is_file() else None
        check(f"host: {name} in the working directory is exactly the bytes of {step}",
              want is not None and got == want, f"{got!r}")
    names = {p.name.lower() for p in g.host_dir.iterdir()}
    check("host: rt.txt is gone from the working directory, and rt2.txt is there",
          "rt2.txt" in names and "rt.txt" not in names, f"{sorted(names)}")
