"""sshd's `sftp` subsystem as the host's own OpenSSH clients see it: sftp(1)
in batch mode and scp(1), which speaks SFTP since OpenSSH 9.0.

sshd.efi, SftpServer.efi, the shipped sshd.conf (its `Subsystem sftp
SftpServer.efi` uncommented) and the other confs sit in the lease's working
directory; every `sshd ...` is an agent line (SFTP is a subsystem: no Shell
is typed at), and the paths sshd prints for them start with that directory.
The TREE is on a FAT stick of its own (Guest.usb_stick, the pool's disk):
SftpServer does its file I/O in sshd's TPL_CALLBACK tick, and the working
directory is a virtio-fs share, which VirtioFsDxe cannot serve from there
(it is not reentrant; docs/AXL-Test-Guest-Pool-Design.md 6.12). The guest
finds the stick by its marker: sftptest\\hello.txt (a known line),
sftptest\\big.bin (1 MiB of random bytes), sftptest\\ro.txt (given the
read-only attribute before sshd starts) and sftptest\\sub\\inner.txt. A RAM
disk made by mkrd (label XVOL) holds an empty sftptest directory. `ls -1 /`
is compared, exactly, with the volumes the guest's Shell maps (`map -sfo`).
The driver's log goes to the console's port (--log-port console), where the
helper's life (loaded, unloaded, serving) is read.

Scenarios, in run order (fsN / FSn: is the stick's volume):
  load         sshd loads the helper as it starts, before its serving line
  ls-root      `ls -1 /`: the virtual root lists the mapped volumes, exactly
  ls-dir       `ls -1 /fsN/sftptest`: exactly its four entries
  get          hello.txt and the 1 MiB file: SHA-256 equal to the staged ones
  scp          `scp host:/fsN/...`, and the Shell form `host:FSn:...` with `/`
               and with `\\\\` (scp(1) globs the remote path: a single `\\` is an
               escape): the same bytes
  sftp-shell   from `/`, `FSn:/...` and `FSn:\\\\...` fetch the same bytes;
               `FSn:\\...` asks for another name
  cd-root      `cd /`, `cd ..`, `pwd`: `..` never climbs above /
  missing      `get` of a file that is not there: sftp(1)'s exact error
  write        put, rename, mkdir, rm, rmdir, then get: the same bytes, and ls
               shows exactly what is left
  put-past-window  a 6 MiB put, about three SSH windows (ON_CONSUME: the
               session's per-request reports reopen the window)
  move, times  rename between directories; put -p / get -p / scp -p keep the
               mtime (an epoch-stamped file stores FAT's first time)
  write-refused  a read-only file's put, rm and rename; a rename across
               volumes; rmdir of a non-empty directory: sftp(1)'s exact errors
  extensions   raw requests (sftp-raw.py): VERSION advertises posix-rename and
               limits, and limits reports this server's four numbers
  posix-rename onto an existing file replaces it; onto its own 8.3 alias
               nothing changes, a case-only rename takes the new spelling;
               `rename -l` never replaces; across volumes it is Failure
  grow         a growth past 16 MiB (SFTP_GROW_MAX) is Failure, exactly 16 MiB
               done, two pipelined growths both answered after a yield
  cancel-on-close  ssh-peer.py sends INIT + a growing SETSTAT and the CLOSE in
               one write: the close cancels the pending resume, in order
  scp-up       up to the canonical and both Shell forms, back byte for byte
  unload       one load per start before it serves, one unload per stop
  sftp-read-only  AxlSftpReadOnly yes, --sftp-read-only and -R: get works;
               put and rm refused; VERSION leaves posix-rename out
  no-helper    SftpServer.efi renamed away: sshd's exact stderr line, exit 255
  disabled     no Subsystem line: SFTP off, said once; refused in ssh(1)'s words
  bad-helper   a helper that is no image, and one whose entry fails
  full         sshd-full.efi: the embedded helper, loaded as it starts
  stop-open    `sshd stop` with an sftp(1) session open: the connection drops

Ported from test-sshd-sftp-qemu.sh.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

from axltest import Guest, Run
from axltest.plugin import TREE
from axltest.run import HEAP_CORRUPT_RE, LEAK_MARKER, GuestError
from axltest.ssh import Peer, peer_open, ssh_keypair
from sshdlib import LOG_PFX, Checks, Console, Net, out

pytestmark = [pytest.mark.arch("x64", "aa64"),
              pytest.mark.builds("sshd", "sshd-full", "sftp-server", "svc-startfail", "tools")]

PW = "sftp-cancel-pw"
SFTP_RAW = TREE / "test" / "integration" / "sftp-raw.py"
SFTP_PFX = r"(^|[0-9:.]+ )\[INFO\]  sftp: "
SERVING_LOG = (rf"{LOG_PFX}sshd: serving the UEFI Shell on 10\.0\.2\.15 port 22 "
               r"\(console [0-9]+x[0-9]+\)( read-only)?$")
YIELD_RE = (r"(^|[0-9:.]+ )\[DEBUG\] sftp: yielding after a zero-fill until the loop resumes "
            r"the session$")
RESUME_RE = r"\[DEBUG\] sftp:[a-z_0-9]+:[0-9]+: resuming a yielded session$"
CANCEL_RE = r"\[DEBUG\] sftp:[a-z_0-9]+:[0-9]+: cancelling a pending resume: its channel closed$"
CLOSED_RE = r"\[DEBUG\] ssh:[a-z_0-9]+:[0-9]+: chan [0-9]+: closed$"
VERSION = "VERSION 3 posix-rename@openssh.com=1 limits@openssh.com=1"
BS2 = "\\\\"


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else ""


@dataclass
class Result:
    rc: int
    out: str
    err: str


class Sftp:
    """The host's clients against the lease: every run's key, no host-key
    store, no agent, never a prompt, LogLevel ERROR (stderr holds only the
    errors under test); downloads land in @dl. Every run's output is kept in
    @tmp for the triage of a red run."""

    def __init__(self, port: int, key: Path, dl: Path, tmp: Path) -> None:
        self.port, self.dl, self.tmp = port, dl, tmp
        self.opts = ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                     "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", "-o", "IdentitiesOnly=yes",
                     "-o", "IdentityAgent=none", "-o", "LogLevel=ERROR", "-i", str(key)]

    def _run(self, name: str, argv: list[str], stdin: str | None = None) -> Result:
        # In a process group of its own, killed whole at the deadline, as
        # timeout(1) does: the ssh under sftp, scp or sftp-raw.py goes too.
        p = subprocess.Popen(argv, cwd=self.dl, text=True, start_new_session=True,
                             stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            o, e = p.communicate(stdin, timeout=120)
            r = Result(p.returncode, o.replace("\r", ""), e.replace("\r", ""))
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(p.pid, signal.SIGKILL)
            p.communicate()
            r = Result(124, "", "timed out")
        (self.tmp / f"{name}.out").write_text(r.out)
        (self.tmp / f"{name}.err").write_text(r.err)
        return r

    def batch(self, name: str, cmds: str) -> Result:
        """sftp -b on @cmds."""
        b = self.tmp / f"{name}.batch"
        b.write_text(cmds)
        return self._run(name, ["sftp", "-b", str(b), "-P", str(self.port), *self.opts,
                                "anyone@127.0.0.1"])

    def raw(self, name: str, reqs: str) -> Result:
        """The requests in @reqs over one `ssh -s ... sftp` channel (sftp-raw.py)."""
        return self._run(name, [sys.executable, "-I", str(SFTP_RAW), "--", "ssh", "-s", "-p",
                                str(self.port), *self.opts, "anyone@127.0.0.1", "sftp"], reqs)

    def scp(self, name: str, *args: str) -> Result:
        return self._run(name, ["scp", "-P", str(self.port), *self.opts, *args])


def lines(*ls: str) -> str:
    return "\n".join(ls)


@pytest.mark.guest("standard")
@pytest.mark.est(45)
def test_sshd_sftp(sshd_net: Net, guest: Guest, axl_build: Path, tmp_path: Path) -> None:
    missing = [t for t in ("ssh", "ssh-keygen", "sftp", "scp") if shutil.which(t) is None]
    if missing:
        pytest.fail(f"needs {', '.join(missing)} on the host", pytrace=False)
    check = Checks()
    key = ssh_keypair(tmp_path / "ssh")
    tools = axl_build / "tools"
    for name in ("SftpServer.efi", "sshd-full.efi", "mkrd.efi"):
        guest.stage(tools / name)
    # A driver whose entry point fails, as a helper that cannot start; and a
    # file that is no image at all, as one that cannot load.
    guest.stage(axl_build / "svc_startfail-dxe.efi", "badstart.efi")
    garbage = tmp_path / "garbage.efi"
    garbage.write_bytes(secrets.token_bytes(4096))
    guest.stage(garbage)
    crlf = "\r\n"
    guest.put("badstart.conf", f"Subsystem sftp badstart.efi{crlf}")
    guest.put("garbage.conf", f"Subsystem sftp garbage.efi{crlf}")
    guest.put("authorized_keys", f"{key.pub}\n")
    guest.put("nosftp.conf", f"# no Subsystem line: SFTP off, as in OpenSSH{crlf}Port 22{crlf}")
    guest.put("sftpro.conf", f"Subsystem sftp SftpServer.efi{crlf}AxlSftpReadOnly yes{crlf}")
    # The tree, on a FAT stick of its own.
    stick = tmp_path / "stick"
    (stick / "sftptest" / "sub").mkdir(parents=True)
    (stick / "sftpmark.txt").write_bytes(b"sftpmark\r\n")
    (stick / "sftptest" / "hello.txt").write_bytes(b"hello over sftp\n")
    (stick / "sftptest" / "big.bin").write_bytes(secrets.token_bytes(1048576))
    (stick / "sftptest" / "sub" / "inner.txt").write_bytes(b"inner\n")
    (stick / "sftptest" / "ro.txt").write_bytes(b"locked\n")
    guest.usb_stick({str(p.relative_to(stick)): p for p in stick.rglob("*") if p.is_file()},
                    label="SFTP")
    g = sshd_net(conf=(TREE / "tools" / "sshd.conf").read_text())
    dl = tmp_path / "dl"
    dl.mkdir()
    (dl / "up.txt").write_bytes(b"uploaded over sftp\n")
    (dl / "big-up.bin").write_bytes(secrets.token_bytes(1048576))
    con = Console(g)
    try:
        steps(check, g, con, Sftp(g.forward(22), key.path, dl, tmp_path), stick, dl, tmp_path)
    except Exception as e:  # noqa: BLE001 -- a step that cannot go on: a miss, not a lost report
        check("the steps ran to their end", False, f"{type(e).__name__}: {e}")
    finally:
        (tmp_path / "console.txt").write_text(con.text())
    bad = [ln for ln in con.lines() if HEAP_CORRUPT_RE.search(ln)]
    check("boot: no heap corruption reported", not bad, f"{bad}")
    # Each sshd line's own verdicts are judged by Checks.ran; a leak report
    # printed after its line returned (a stop's unload trails it) is here.
    check("boot: no leak report on the console", LEAK_MARKER not in con.text())
    check.done()


def steps(check: Checks, g: Guest, con: Console, c: Sftp, stick: Path, dl: Path,
          tmp: Path) -> None:
    sum_hello = sha(stick / "sftptest" / "hello.txt")
    sum_big = sha(stick / "sftptest" / "big.bin")
    sum_up, sum_big_up = sha(dl / "up.txt"), sha(dl / "big-up.bin")
    vol, _, path = g.guest_dir.partition(":")
    cwd = f"{vol.upper()}:{path.rstrip(chr(92))}{chr(92)}"

    def tool(label: str, line: str) -> Run:
        return check.tool(label, g.run(line))

    # The stick by its marker: its fsN is not the boot's.
    sv = ""
    for n in range(10):
        if g.run(f"ls fs{n}:\\sftpmark.txt").status == 0:
            sv = f"fs{n}"
            break
    if not sv:
        raise GuestError("the guest found no stick (no fsN:\\sftpmark.txt)")
    t, sh = f"/{sv}/sftptest", f"{sv.upper()}:"
    tool("boot: attrib +r ro.txt", f"attrib +r {sv}:\\sftptest\\ro.txt")
    tool("boot: mkrd XVOL", "mkrd.efi XVOL")
    tool("boot: mkdir XVOL:\\sftptest", "mkdir XVOL:\\sftptest")
    # `mkrd -l`: one row a disk, `FS20:        XVOL:              4MB  FAT16`.
    rows = [ln.split() for ln in tool("boot: mkrd -l", "mkrd.efi -l").stdout.split("\n")]
    xv = next((r[0].rstrip(":").lower() for r in rows
               if len(r) > 1 and r[1] == "XVOL:" and re.fullmatch(r"[Ff][Ss][0-9]+:", r[0])), "")
    if not xv:
        raise GuestError("mkrd -l listed no XVOL disk")
    xt = f"/{xv}/sftptest"
    # `map -sfo`: one `Mappings,"FS1:","<device path>",...` row a mapping;
    # the FSn ones are the volumes. `ls -1 /` lists them, sorted bytewise.
    mapped = tool("boot: map -sfo", "map -sfo").stdout
    root = sorted({f"/{m.group(1).lower()}" for m in
                   re.finditer(r'^Mappings,"(FS[0-9]+):"', mapped, re.M)})
    check(f"boot: the Shell's map lists the stick ({sv}) and the RAM disk ({xv})",
          f"/{sv}" in root and f"/{xv}" in root, f"{root}")

    # The driver's log reaches the run two ways: what it logs while the
    # launcher still runs (the helper's load, why SFTP is off or read-only
    # or the helper missing) is bridged into that line's captured stderr;
    # from its serving line on, the log is on the console's port. A line
    # in a start's stderr was therefore logged BEFORE the server served.
    starts: list[Run] = []

    def logged(regex: str) -> int:
        """How many lines match @regex in the sshd lines' captured output
        and on the console."""
        rx = re.compile(regex)
        own = sum(1 for r in starts for ln in (r.stdout + "\n" + r.stderr).split("\n")
                  if rx.search(ln))
        return own + con.match(regex)

    loaded_re = rf"{SFTP_PFX}SFTP helper loaded from .*$"
    unloaded_re = rf"{SFTP_PFX}SFTP helper unloaded$"
    # The helper's life, as the starts and stops saw it: L for a load (in
    # the start's own output, so before its serving line), S for its serving
    # line, U for an unload (at a stop).
    seq: list[str] = []

    def start(cmd: str) -> None:
        r = check.ran(f"start '{cmd}'", g.run(f"{cmd} --log-port console"))
        starts.append(r)
        if not con.wait_re(SERVING_LOG, seq.count("S") + 1, 60):
            raise GuestError(f"'{cmd}' did not start serving: {r.describe()}")
        loads = sum(1 for ln in r.stderr.split("\n") if re.search(loaded_re, ln))
        seq.extend(["L"] * loads + ["S"])

    stops = 0

    def stop(unloads: int = 1) -> None:
        """`sshd stop`, @unloads of the helper expected (none when the start
        loaded none)."""
        nonlocal stops
        stops += 1
        u0 = logged(unloaded_re)
        r = check.ran(f"sshd stop ({stops})", g.run("sshd.efi stop"), teardowns=2)
        starts.append(r)
        check(f"sshd stop ({stops}): stopped", out(r, "sshd: stopped") == 1)
        # The unload's line can trail `sshd: stopped`: waited for when one is
        # due (a stray one is caught by seq_is's totals).
        deadline = time.monotonic() + 10
        while logged(unloaded_re) < u0 + unloads and time.monotonic() < deadline:
            time.sleep(0.2)
        seq.extend(["U"] * (logged(unloaded_re) - u0))

    def helper_seq() -> str:
        return "".join(seq)

    def seq_is(want: str) -> bool:
        """The starts' and stops' sequence is exactly @want, and no load or
        unload line is anywhere else (a session's would be)."""
        return (helper_seq() == want and logged(loaded_re) == seq.count("L")
                and logged(unloaded_re) == seq.count("U"))

    start("sshd.efi")
    # The helper is loaded as sshd starts -- from the driver's entry point,
    # at TPL_APPLICATION -- never from a session (a session runs in an event
    # callback the firmware can dispatch from inside an exiting
    # application's FreePages, where a loaded image's pages then get NX).
    check("load: sshd loads the helper as it starts, before it serves", seq_is("LS"),
          helper_seq())

    # --- ls-root, ls-dir ----------------------------------------------------
    r = c.batch("ls", f"ls -1 /\nls -1 {t}\n")
    check(f"ls: sftp exits 0 ({r.rc})", r.rc == 0)
    want = lines("sftp> ls -1 /", *root, f"sftp> ls -1 {t}", f"{t}/big.bin", f"{t}/hello.txt",
                 f"{t}/ro.txt", f"{t}/sub")
    check(f"ls-root + ls-dir: / lists the volumes, {t} its four entries, exactly",
          r.out.rstrip("\n") == want, r.out)
    check("ls: nothing on stderr", r.err == "", r.err)

    # --- get ----------------------------------------------------------------
    r = c.batch("get", f"get {t}/hello.txt\nget {t}/big.bin\n")
    check(f"get: sftp exits 0 ({r.rc})", r.rc == 0)
    check("get: hello.txt arrives byte for byte", sha(dl / "hello.txt") == sum_hello)
    check("get: the 1 MiB file arrives byte for byte", sha(dl / "big.bin") == sum_big)
    for f in ("hello.txt", "big.bin"):
        (dl / f).unlink(missing_ok=True)

    # --- scp -----------------------------------------------------------------
    r = c.scp("scp1", f"anyone@127.0.0.1:{t}/hello.txt", str(dl / "scp-posix.txt"))
    check(f"scp host:{t}/hello.txt: exit 0 ({r.rc}), the same bytes",
          r.rc == 0 and sha(dl / "scp-posix.txt") == sum_hello)
    r = c.scp("scp2", f"anyone@127.0.0.1:{sh}/sftptest/big.bin", str(dl / "scp-shell.bin"))
    check(f"scp host:'{sh}/sftptest/big.bin' (the Shell form): exit 0 ({r.rc}), the same 1 MiB",
          r.rc == 0 and sha(dl / "scp-shell.bin") == sum_big)
    r = c.scp("scp3", f"anyone@127.0.0.1:{sh}{BS2}sftptest{BS2}hello.txt", str(dl / "scp-bs.txt"))
    check(f"scp host:'{sh}{BS2}sftptest{BS2}hello.txt' (backslashes, escaped for glob): exit 0 "
          f"({r.rc}), the same bytes", r.rc == 0 and sha(dl / "scp-bs.txt") == sum_hello)

    # --- sftp-shell ------------------------------------------------------------
    r = c.batch("sftp-shell", f"get {sh}/sftptest/hello.txt sf-slash.txt\n"
                f"get {sh}{BS2}sftptest{BS2}hello.txt sf-bs.txt\n")
    check(f"sftp-shell: from /, {sh}/... and {sh}{BS2}... both fetch hello.txt ({r.rc})",
          r.rc == 0 and sha(dl / "sf-slash.txt") == sum_hello and sha(dl / "sf-bs.txt") == sum_hello)
    r = c.batch("sftp-shell-single", f"get {sh}\\sftptest\\hello.txt\n")
    check(f"sftp-shell: a single backslash never reaches the server, in sftp(1)'s words ({r.rc})",
          r.err.rstrip("\n") == f'File "/{sh}sftptesthello.txt" not found.', r.err)

    # --- cd-root ------------------------------------------------------------------
    r = c.batch("cd", f"cd /\ncd ..\npwd\ncd {t}/sub\ncd ../../..\npwd\n")
    check(f"cd-root: .. at / stays at /, and climbing past the volume lands at / (rc {r.rc})",
          r.out.rstrip("\n") == lines("sftp> cd /", "sftp> cd ..", "sftp> pwd",
                                      "Remote working directory: /", f"sftp> cd {t}/sub",
                                      "sftp> cd ../../..", "sftp> pwd",
                                      "Remote working directory: /"), r.out)

    # --- missing -------------------------------------------------------------------
    r = c.batch("missing", f"get {t}/nope.txt\n")
    check(f"missing: sftp exits 1 ({r.rc})", r.rc == 1)
    check("missing: sftp(1)'s exact error for a file that is not there",
          r.err.rstrip("\n") == f'File "{t}/nope.txt" not found.', r.err)

    # --- write ---------------------------------------------------------------------
    cmds = [f"put up.txt {t}/up.txt", f"rename {t}/up.txt {t}/renamed.txt", f"mkdir {t}/newdir",
            f"put up.txt {t}/newdir/inside.txt", f"rm {t}/newdir/inside.txt", f"rmdir {t}/newdir",
            f"put big-up.bin {t}/big-up.bin", f"get {t}/big-up.bin big-back.bin",
            f"get {t}/renamed.txt renamed-back.txt", f"rm {t}/renamed.txt", f"ls -1 {t}"]
    r = c.batch("write", "".join(f"{x}\n" for x in cmds))
    check(f"write: sftp exits 0 ({r.rc})", r.rc == 0)
    check("write: put, rename, mkdir, rm, rmdir leave exactly the uploaded 1 MiB file new",
          r.out.rstrip("\n") == lines(*(f"sftp> {x}" for x in cmds), f"{t}/big-up.bin",
                                      f"{t}/big.bin", f"{t}/hello.txt", f"{t}/ro.txt", f"{t}/sub"),
          r.out)
    check("write: nothing on stderr", r.err == "", r.err)
    check("write: the 1 MiB upload comes back byte for byte", sha(dl / "big-back.bin") == sum_big_up)
    check("write: the renamed upload comes back byte for byte",
          sha(dl / "renamed-back.txt") == sum_up)

    # --- put-past-window: ON_CONSUME, so a 6 MiB put (about three 2 MB
    # windows of WRITEs, sftp's 64 in flight) completes only if the
    # session's per-request reports reach the wire.
    (dl / "win-up.bin").write_bytes(secrets.token_bytes(6291456))
    sum_win = sha(dl / "win-up.bin")
    r = c.batch("put-past-window", f"put win-up.bin {t}/win-up.bin\n"
                f"get {t}/win-up.bin win-back.bin\nrm {t}/win-up.bin\n")
    check(f"put-past-window: sftp exits 0 ({r.rc})", r.rc == 0)
    check("put-past-window: a 6 MiB put, three windows past the first, comes back byte for byte",
          sha(dl / "win-back.bin") == sum_win)
    check("put-past-window: nothing on stderr", r.err == "", r.err)
    for f in ("win-up.bin", "win-back.bin"):
        (dl / f).unlink(missing_ok=True)

    # --- move ------------------------------------------------------------------------
    r = c.batch("move", f"rename {t}/big-up.bin {t}/sub/big-up.bin\nls -1 {t}/sub\n"
                f"rename {t}/sub/big-up.bin {t}/big-up.bin\nls -1 {t}/sub\n"
                f"get {t}/big-up.bin moved-back.bin\n")
    check(f"move: sftp exits 0 ({r.rc}), nothing on stderr", r.rc == 0 and r.err == "")
    check("move: rename into sub/ and back, exactly", r.out.rstrip("\n") == lines(
        f"sftp> rename {t}/big-up.bin {t}/sub/big-up.bin", f"sftp> ls -1 {t}/sub",
        f"{t}/sub/big-up.bin", f"{t}/sub/inner.txt",
        f"sftp> rename {t}/sub/big-up.bin {t}/big-up.bin", f"sftp> ls -1 {t}/sub",
        f"{t}/sub/inner.txt", f"sftp> get {t}/big-up.bin moved-back.bin"), r.out)
    check("move: the 1 MiB file is the same after two moves", sha(dl / "moved-back.bin") == sum_big_up)

    # --- times: put -p / get -p / scp -p keep the mtime; 1000000000 is even
    # (FAT keeps it); the epoch is before FAT's range: 1981-01-01 (347155200).
    (dl / "stamped.txt").write_bytes(b"stamped\n")
    os.utime(dl / "stamped.txt", (1000000000, 1000000000))
    (dl / "epoch.txt").write_bytes(b"epoch\n")
    os.utime(dl / "epoch.txt", (0, 0))
    r = c.batch("times", f"put -p stamped.txt {t}/stamped.txt\nget -p {t}/stamped.txt "
                f"stamped-back.txt\nrm {t}/stamped.txt\nput -p epoch.txt {t}/epoch.txt\n"
                f"get -p {t}/epoch.txt epoch-back.txt\nrm {t}/epoch.txt\n")

    def mtime(name: str) -> int:
        p = dl / name
        return int(p.stat().st_mtime) if p.is_file() else -1

    check(f"times: put -p and get -p, sftp exits 0 ({r.rc}), nothing on stderr",
          r.rc == 0 and r.err == "")
    check(f"times: put -p keeps the mtime ({mtime('stamped-back.txt')})",
          mtime("stamped-back.txt") == 1000000000)
    check(f"times: put -p of an epoch-stamped file stores 1981-01-01 ({mtime('epoch-back.txt')})",
          mtime("epoch-back.txt") == 347155200)
    rs = c.scp("scp-p", "-p", str(dl / "stamped.txt"), f"anyone@127.0.0.1:{t}/stamped-scp.txt")
    r = c.batch("times-scp", f"get -p {t}/stamped-scp.txt stamped-scp-back.txt\n"
                f"rm {t}/stamped-scp.txt\n")
    check(f"times: scp -p exits 0 ({rs.rc}) and keeps the mtime ({mtime('stamped-scp-back.txt')})",
          rs.rc == 0 and r.rc == 0 and mtime("stamped-scp-back.txt") == 1000000000)

    write_refused(check, c, t, xt)
    extensions(check, c, t, xt, dl, sum_up, sum_hello)
    stop()
    start(f"sshd.efi -v -P {PW}")
    grow_and_cancel(check, con, c, t, tmp)
    stop()
    start("sshd.efi")

    # --- scp-up ----------------------------------------------------------------------
    for i, dest in enumerate((f"{t}/scp-posix.txt", f"{sh}/sftptest/scp-shell.txt",
                              f"{sh}{BS2}sftptest{BS2}scp-bs.txt")):
        r = c.scp(f"scpup{i}", str(dl / "up.txt"), f"anyone@127.0.0.1:{dest}")
        check(f"scp-up host:'{dest}': exit 0 ({r.rc}), nothing on stderr", r.rc == 0 and r.err == "")
    r = c.batch("scpback", f"get {t}/scp-posix.txt scp-posix-back.txt\nget {t}/scp-shell.txt "
                f"scp-shell-back.txt\nget {t}/scp-bs.txt scp-bs-back.txt\n")
    check(f"scp-up: all three uploads come back byte for byte ({r.rc})",
          r.rc == 0 and all(sha(dl / f) == sum_up for f in
                            ("scp-posix-back.txt", "scp-shell-back.txt", "scp-bs-back.txt")))

    # --- unload: three starts so far (sshd, sshd -P, sshd): one load per
    # start, before it serves, one unload per stop, none for a session.
    check("unload: one load per start and one unload per stop, none per session",
          seq_is("LSULSULS"), helper_seq())

    # --- sftp-read-only -------------------------------------------------------------------
    forced_re = rf"{SFTP_PFX}read-only \(AxlReadOnly\)$"
    for name, cmd in (("conf", "sshd.efi -f sftpro.conf"), ("flag", "sshd.efi --sftp-read-only"),
                      ("R", "sshd.efi -R")):
        stop()
        start(cmd)
        (dl / "ro-hello.txt").unlink(missing_ok=True)
        r = c.batch(f"ro-{name}", f"get {t}/hello.txt ro-hello.txt\nput up.txt {t}/ro-up.txt\n")
        check(f"sftp-read-only ({cmd}): the put fails, sftp exits 1 ({r.rc})", r.rc == 1)
        check(f"sftp-read-only ({cmd}): ...refused Permission denied, in sftp(1)'s exact words",
              r.err.rstrip("\n") == f'dest open "{t}/ro-up.txt": Permission denied', r.err)
        check(f"sftp-read-only ({cmd}): ...while a get still reads",
              sha(dl / "ro-hello.txt") == sum_hello)
        r = c.batch(f"ro-rm-{name}", f"rm {t}/hello.txt\n")
        check(f"sftp-read-only ({cmd}): an rm is refused ({r.rc}), in sftp(1)'s exact words",
              r.err.rstrip("\n") == f"remote delete {t}/hello.txt: Permission denied", r.err)
        r = c.raw(f"ro-raw-{name}", f"init\nposix-rename {t}/hello.txt {t}/hello2.txt\nlimits\n")
        check(f"sftp-read-only ({cmd}): VERSION leaves posix-rename out, one sent anyway is "
              f"Permission denied, limits still answers ({r.rc})",
              r.out.rstrip("\n") == lines("VERSION 3 limits@openssh.com=1",
                                          "STATUS 3 Permission denied",
                                          "LIMITS 262144 32768 261120 16"), r.out)
        r = c.batch(f"ro-ls-{name}", f"ls -1 {t}\n")
        check(f"sftp-read-only ({cmd}): nothing was created or removed",
              r.out.rstrip("\n") == lines(f"sftp> ls -1 {t}", f"{t}/big-up.bin", f"{t}/big.bin",
                                          f"{t}/hello.txt", f"{t}/ro.txt", f"{t}/scp-bs.txt",
                                          f"{t}/scp-posix.txt", f"{t}/scp-shell.txt",
                                          f"{t}/sub"), r.out)
        if name == "flag":
            # Only -R's implied read-only is announced: the other two were asked for.
            n = logged(forced_re)
            check(f"sftp-read-only: AxlSftpReadOnly and the flag log no AxlReadOnly line ({n})",
                  n == 0)
    n = logged(forced_re)
    check(f"sftp-read-only: -R logs once why SFTP is read-only ({n})", n == 1)
    stop()

    # --- no-helper -----------------------------------------------------------------------
    tool("no-helper: mv SftpServer.efi away", "mv SftpServer.efi SftpServer.off")
    start("sshd.efi")
    r = c.batch("nohelper", "ls /\n")
    check(f"no-helper: sftp exits 255 ({r.rc})", r.rc == 255)
    check("no-helper: sshd's stderr line, then sftp(1)'s Connection closed",
          r.err.rstrip("\n") == lines(f"sshd: subsystem sftp: {cwd}SftpServer.efi not found",
                                      "Connection closed"), r.err)
    check("no-helper: the start loaded nothing, the session loaded nothing",
          seq_is("LSULSULSULSULSULSUS"), helper_seq())
    n = logged(rf"{SFTP_PFX}SFTP helper {re.escape(cwd)}SftpServer\.efi not found; sftp "
               r"sessions are refused$")
    check(f"no-helper: the start logs once that the helper is missing ({n})", n == 1)

    # --- disabled ------------------------------------------------------------------------
    stop(unloads=0)          # the no-helper start loaded none
    start("sshd.efi -f nosftp.conf")
    r = c.batch("disabled", "ls /\n")
    n = logged(rf"{SFTP_PFX}off \(nosftp\.conf has no Subsystem line\)$")
    check(f"disabled: sshd logs that SFTP is off, and why, once ({n})", n == 1)
    n = logged(rf"{SFTP_PFX}off .*$")
    check(f"disabled: ...and no such line for the shipped sshd.conf, which has one ({n})", n == 1)
    check("disabled: the refusal is logged in sshd's words, naming the user",
          con.wait_re(rf"{SFTP_PFX}subsystem request for sftp by user anyone failed, subsystem "
                      r"not found$", 1, 10))
    check(f"disabled: sftp exits 255 ({r.rc})", r.rc == 255)
    check("disabled: the subsystem request is refused, in ssh(1)'s and sftp(1)'s words",
          r.err.rstrip("\n") == lines("subsystem request failed on channel 0",
                                      "Connection closed"), r.err)

    # --- bad-helper ----------------------------------------------------------------------
    for conf, what, why in (("garbage", "a helper that is no image", "cannot load"),
                            ("badstart", "a helper whose entry fails", "failed to start")):
        stop(unloads=0)      # the disabled start, then the garbage one, loaded none
        start(f"sshd.efi -f {conf}.conf")
        r = c.batch(conf, "ls /\n")
        check(f"bad-helper: {what} -- sftp exits 255 ({r.rc})", r.rc == 255)
        check(f"bad-helper: ...told on stderr that it {why}",
              r.err.rstrip("\n") == lines(f"sshd: subsystem sftp: {cwd}{conf}.efi {why}",
                                          "Connection closed"), r.err)

    # --- full ----------------------------------------------------------------------------
    stop(unloads=0)          # the badstart start loaded none
    start("sshd-full.efi")
    (dl / "big.bin").unlink(missing_ok=True)
    r = c.batch("full", f"get {t}/big.bin\n")
    check(f"full: sftp exits 0 ({r.rc}) with no SftpServer.efi on the volume", r.rc == 0)
    check("full: the 1 MiB file arrives byte for byte", sha(dl / "big.bin") == sum_big)
    check("full: the helper came from the embedded copy",
          logged(rf"{SFTP_PFX}SFTP helper loaded from \(embedded\)$") == 1)
    check("full: ...loaded as sshd-full started, before it served; the session left it loaded",
          seq_is("LSULSULSULSULSULSUSSSSLS"), helper_seq())

    # --- stop-open: an interactive sftp(1) held open on a pipe, its session
    # open when `sshd stop` comes.
    subsys = rf"{SFTP_PFX}subsystem request for sftp by user anyone$"
    s1 = con.match(subsys)
    err = (tmp / "hold.err").open("wb")
    hold = subprocess.Popen(["sftp", "-P", str(c.port), *c.opts, "anyone@127.0.0.1"], cwd=dl,
                            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=err)
    try:
        check("stop-open: the held session opened the subsystem", con.wait_re(subsys, s1 + 1, 30))
        stop()
        check("stop-open: the helper was unloaded as sshd stopped",
              seq_is("LSULSULSULSULSULSUSSSSLSU"), helper_seq())
        # The connection drops under the session, as OpenSSH's sshd ending
        # takes its sftp-server with it; ssh(1) says so, exactly.
        deadline = time.monotonic() + 10
        dropped = False
        while not dropped and time.monotonic() < deadline:
            dropped = "Connection to 127.0.0.1 closed by remote host." in \
                (tmp / "hold.err").read_text(errors="replace").replace("\r", "").split("\n")
            time.sleep(0.2)
        check("stop-open: ssh(1) reports the connection closed by the remote host", dropped)
    finally:
        hold.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            hold.wait(timeout=10)
        err.close()


def write_refused(check: Checks, c: Sftp, t: str, xt: str) -> None:
    # A file with the read-only attribute is mode 0444 to a client.
    r = c.batch("roattr", f"put up.txt {t}/ro.txt\n")
    check(f"write-refused: sftp exits 1 ({r.rc})", r.rc == 1)
    check("write-refused: a put over a read-only file is Permission denied, exactly",
          r.err.rstrip("\n") == f'dest open "{t}/ro.txt": Permission denied', r.err)
    r = c.batch("roattr-rm", f"rm {t}/ro.txt\n")
    check(f"write-refused: rm of a read-only file is Permission denied, exactly ({r.rc})",
          r.err.rstrip("\n") == f"remote delete {t}/ro.txt: Permission denied", r.err)
    r = c.batch("roattr-mv", f"rename {t}/ro.txt {t}/ro2.txt\n")
    check(f"write-refused: rename of a read-only file is Permission denied, exactly ({r.rc})",
          r.err.rstrip("\n") == f'remote rename "{t}/ro.txt" to "{t}/ro2.txt": Permission denied',
          r.err)
    # Across volumes: EXDEV, which sftp-server reports as Failure.
    r = c.batch("xvol", f"rename {t}/hello.txt {xt}/hello.txt\n")
    check(f"write-refused: a rename across volumes fails ({r.rc}), in sftp(1)'s words",
          r.err.rstrip("\n") == f'remote rename "{t}/hello.txt" to "{xt}/hello.txt": Failure', r.err)
    r = c.batch("xvol-ls", f"ls -1 {t}/hello.txt\nls -1 {xt}\n")
    check("write-refused: ...and nothing moved", r.out.rstrip("\n") == lines(
        f"sftp> ls -1 {t}/hello.txt", f"{t}/hello.txt", f"sftp> ls -1 {xt}"), r.out)
    r = c.batch("rmdirfull", f"rmdir {t}/sub\n")
    check(f"write-refused: rmdir of a non-empty directory fails ({r.rc}), in sftp(1)'s words",
          r.err.rstrip("\n") == f'remote rmdir "{t}/sub": Failure', r.err)


def extensions(check: Checks, c: Sftp, t: str, xt: str, dl: Path, sum_up: str,
               sum_hello: str) -> None:
    r = c.raw("ext", "init\nlimits\n")
    check(f"extensions: VERSION names posix-rename and limits; limits is 256 KB packet, 32 KB "
          f"read, 256 KB - 1024 write, 16 handles, exactly ({r.rc})",
          r.out.rstrip("\n") == lines(VERSION, "LIMITS 262144 32768 261120 16"), r.out)
    # sftp(1)'s `rename` sends posix-rename once advertised: it replaces.
    cmds = [f"put up.txt {t}/pr-a.txt", f"put big-up.bin {t}/pr-b.bin",
            f"rename {t}/pr-a.txt {t}/pr-b.bin", f"get {t}/pr-b.bin pr-back.txt", f"ls -1 {t}"]
    r = c.batch("prename", "".join(f"{x}\n" for x in cmds) + f"rm {t}/pr-b.bin\n")
    check(f"posix-rename: sftp exits 0 ({r.rc}), nothing on stderr", r.rc == 0 and r.err == "")
    check("posix-rename: rename onto an existing file replaces it, nothing set aside is left",
          r.out.rstrip("\n") == lines(*(f"sftp> {x}" for x in cmds), f"{t}/big-up.bin",
                                      f"{t}/big.bin", f"{t}/hello.txt", f"{t}/pr-b.bin",
                                      f"{t}/ro.txt", f"{t}/sub", f"sftp> rm {t}/pr-b.bin"), r.out)
    check("posix-rename: the replaced file holds the renamed one's bytes",
          sha(dl / "pr-back.txt") == sum_up)
    # One entry under two spellings: onto its own 8.3 alias changes
    # nothing; a change of letter case alone is made (upper sorts first).
    r = c.batch("prename-alias", f"put up.txt {t}/longfilename.txt\n"
                f"rename {t}/longfilename.txt {t}/LONGFI~1.TXT\nls -1 {t}\n"
                f"rename {t}/longfilename.txt {t}/LongFileName.TXT\nls -1 {t}\n"
                f"get {t}/LongFileName.TXT alias-back.txt\nrm {t}/LongFileName.TXT\n")
    check(f"posix-rename: sftp exits 0 for the alias and the case-only rename ({r.rc}), nothing "
          "on stderr", r.rc == 0 and r.err == "")
    check("posix-rename: onto its 8.3 alias changes nothing; a case-only rename takes the new "
          "spelling, exactly", r.out.rstrip("\n") == lines(
              f"sftp> put up.txt {t}/longfilename.txt",
              f"sftp> rename {t}/longfilename.txt {t}/LONGFI~1.TXT", f"sftp> ls -1 {t}",
              f"{t}/big-up.bin", f"{t}/big.bin", f"{t}/hello.txt", f"{t}/longfilename.txt",
              f"{t}/ro.txt", f"{t}/sub", f"sftp> rename {t}/longfilename.txt {t}/LongFileName.TXT",
              f"sftp> ls -1 {t}", f"{t}/LongFileName.TXT", f"{t}/big-up.bin", f"{t}/big.bin",
              f"{t}/hello.txt", f"{t}/ro.txt", f"{t}/sub",
              f"sftp> get {t}/LongFileName.TXT alias-back.txt", f"sftp> rm {t}/LongFileName.TXT"),
          r.out)
    check("posix-rename: ...and the file kept its bytes through both",
          sha(dl / "alias-back.txt") == sum_up)
    # `rename -l` sends the original SSH_FXP_RENAME, which never replaces.
    r = c.batch("prename-legacy", f"rename -l {t}/hello.txt {t}/big.bin\n")
    check(f"posix-rename: rename -l onto an existing file fails ({r.rc}), in sftp(1)'s words",
          r.err.rstrip("\n") == f'remote rename "{t}/hello.txt" to "{t}/big.bin": Failure', r.err)
    # Onto an existing file on another volume: EXDEV, Failure, neither
    # file touched.
    r = c.batch("prename-xvol", f"put up.txt {xt}/pr-x.txt\nrename {t}/hello.txt {xt}/pr-x.txt\n")
    check(f"posix-rename: onto a file on another volume fails ({r.rc}), in sftp(1)'s words",
          r.err.rstrip("\n") == f'remote rename "{t}/hello.txt" to "{xt}/pr-x.txt": Failure', r.err)
    # A directory onto that file: rename(2) answers EXDEV before it looks
    # at the types, so it is Failure too.
    r = c.raw("prename-xvol-dir", f"init\nposix-rename {t}/sub {xt}/pr-x.txt\n")
    check(f"posix-rename: a directory onto a file on another volume is Failure (EXDEV first), "
          f"exactly ({r.rc})", r.out.rstrip("\n") == lines(VERSION, "STATUS 4 Failure"), r.out)
    for f in ("prx-back.txt", "prx-hello.txt"):
        (dl / f).unlink(missing_ok=True)
    r = c.batch("prename-xvol-back", f"get {xt}/pr-x.txt prx-back.txt\n"
                f"get {t}/hello.txt prx-hello.txt\nrm {xt}/pr-x.txt\n")
    check(f"posix-rename: ...and both files are as they were ({r.rc})",
          r.rc == 0 and sha(dl / "prx-back.txt") == sum_up
          and sha(dl / "prx-hello.txt") == sum_hello)


def sstr(b: bytes) -> str:
    """An SFTP/SSH string, as hex."""
    return f"{len(b):08x}{b.hex()}"


def grow_and_cancel(check: Checks, con: Console, c: Sftp, t: str, tmp: Path) -> None:
    # --- grow: 16777216 is SFTP_GROW_MAX; the file starts at 5 bytes, so
    # the limit is measured from its end. Then two pipelined growths: the
    # second is answered only after sshd's loop resumes the session. Served
    # by `sshd -v`, so the helper's yield line reaches the log.
    r = c.raw("grow", f"init\nopen {t}/grow.bin 1a\nwrite 0 5\nfsetstat-size 16777222\n"
              "fsetstat-size 16777221\nfsetstat-size 5\nwrite 16777222 1\nwrite 16777221 1\n"
              f"fsetstat-size 0\nclose\nopen {t}/grow2.bin 1a\nclose\n"
              f"pipe-setstat-size 1048576 {t}/grow.bin {t}/grow2.bin\n")
    check(f"grow: from 5 bytes, a size or a WRITE gap of 16 MiB + 1 is Failure, of 16 MiB done, "
          f"exactly ({r.rc})", r.out.rstrip("\n") == lines(
              VERSION, "HANDLE 0000000000000001", "STATUS 0 Success", "STATUS 4 Failure",
              "STATUS 0 Success", "STATUS 0 Success", "STATUS 4 Failure", "STATUS 0 Success",
              "STATUS 0 Success", "STATUS 0 Success", "HANDLE 0000000000000002",
              "STATUS 0 Success", "STATUS 0 Success", "STATUS 0 Success"), r.out)
    r = c.batch("grow-rm", f"rm {t}/grow.bin\nrm {t}/grow2.bin\n")
    check(f"grow: the file is removed ({r.rc})", r.rc == 0)
    n = con.match(YIELD_RE)
    check(f"grow: each of the four growths yielded the loop once, by the exact debug line ({n})",
          n == 4)

    # --- cancel-on-close: a session that yields and whose channel closes
    # before the resume runs. ssh-peer.py sends, in ONE write, the data
    # (INIT and a growing SETSTAT) AND the CHANNEL_CLOSE: the server parses
    # both in one pass, so the close comes between the yield and the next
    # drain; the debug lines give the order.
    path = f"{t}/cc.bin"
    r = c.raw("cc-make", f"init\nopen {path} 1a\nclose\n")
    check(f"cancel: an empty file to grow is made, exactly ({r.rc})",
          r.out.rstrip("\n") == lines(VERSION, "HANDLE 0000000000000001", "STATUS 0 Success"),
          r.out)
    cc_set = f"0900000001{sstr(path.encode())}000000010000000000100000"
    cc_sftp = f"000000050100000003{len(cc_set) // 2:08x}{cc_set}"
    cc_data = f"@00000000{len(cc_sftp) // 2:08x}{cc_sftp}"
    cc_subsys = f"@00000000{sstr(b'subsystem')}01{sstr(b'sftp')}"
    y0, r0, k0 = con.match(YIELD_RE), con.match(RESUME_RE), con.match(CANCEL_RE)
    script = (f"send:90:{peer_open(1048576)},expect:91,send:98:{cc_subsys},expect:99,"
              f"batch:94:{cc_data}+97:@00000000,idle:2")
    with Peer(c.port, PW, script, tmp / "peer-cc.log") as p:
        rc = p.wait(90)
    check(f"cancel: ssh-peer.py sent the data and the close in one batch (rc {rc})",
          any(re.match(r"^peer: sent batch 94\+97 seqs=", ln) for ln in p.lines()))
    time.sleep(1)
    y, rs, k = con.match(YIELD_RE) - y0, con.match(RESUME_RE) - r0, con.match(CANCEL_RE) - k0
    if (y, rs, k) == (1, 1, 0):
        print("  NOTE: the batch arrived split -- the resume ran before the close, so the cancel "
              "was not exercised (a host-side split, not a server defect)")
    check(f"cancel: the growth yielded once, the close cancelled its resume, and no resume ran "
          f"(yield {y}, cancel {k}, resume {rs})", (y, k, rs) == (1, 1, 0))
    ls = con.lines()

    def last(rx: str) -> int:
        hits = [i for i, ln in enumerate(ls) if re.search(rx, ln)]
        return hits[-1] if hits else -1

    yl, cl = last(YIELD_RE), last(CANCEL_RE)
    xl = next((i for i, ln in enumerate(ls) if i > cl and re.search(CLOSED_RE, ln)), -1)
    check(f"cancel: in the log the yield ({yl}) comes before the cancel ({cl}), and a channel "
          f"close ({xl}) after it", 0 <= yl < cl < xl)
    r = c.batch("cc-after", f"ls -1 {path}\nrm {path}\n")
    check(f"cancel: a following session works ({r.rc})",
          r.out.rstrip("\n") == lines(f"sftp> ls -1 {path}", path, f"sftp> rm {path}"), r.out)
    exc = con.match(r"Exception Type|Synchronous Exception")
    heap = sum(1 for ln in con.lines() if HEAP_CORRUPT_RE.search(ln))
    check(f"cancel: no CPU exception and no heap corruption ({exc}, {heap})", exc == 0 and heap == 0)

