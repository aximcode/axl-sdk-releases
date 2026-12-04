"""ssh.py -- the OpenSSH client a test drives a leased guest's sshd with:
lib/sshd-lib.sh's ssh_argv / ssh_open, ported.

A session is one `ssh -tt` to a host port that reaches the guest's sshd
(Guest.forward(22)), key-authenticated,
with what it receives collected by a reader thread: raw (received()) and as
terminal text (lines(), vt_lines's cleaning). type() writes to it, wait_for()
and count() read it, wait_exit() waits for ssh to end, and leaving the `with`
block ends it on every path -- a session left running would outlive the
lease it talks to.
"""
from __future__ import annotations

import contextlib
import fcntl
import os
import re
import shlex
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType

from axltest.run import GuestError

POLL_S = 0.1
# TmuxSsh: the smallest window, how long sshd's console-size banner may take,
# and every tmux call's bound (a tmux that hangs fails its step, not the run).
TMUX_MIN = (132, 60)
BANNER_TIMEOUT_S = 30.0
TMUX_TIMEOUT_S = 5.0
# The raw-SSH peer the tests script (a protocol tool, run as one).
PEER = Path(__file__).resolve().parents[1] / "integration" / "ssh-peer.py"
_PEER_DATA_RE = re.compile(r'^peer: data out "(.*)"$')
_PEER_ESC_RE = re.compile(r"\\(x[0-9a-f]{2}|.)")
_BANNER_RE = re.compile(r"sshd: the console is ([0-9]+)x([0-9]+);")
USER = "anyone"
HOST = "127.0.0.1"
# vt_lines: a cursor position starts a row; every other CSI, a charset
# designation and a CR go (a CR as a row break); trailing blanks are cut.
_CUP_RE = re.compile(r"\x1b\[[0-9;]*[Hf]")
_CSI_RE = re.compile(r"\x1b\[[0-9;?=]*[A-Za-z]")
_CHARSET_RE = re.compile(r"\x1b[()][0-9A-Za-z]")

__all__ = ["Peer", "SshKey", "SshSession", "TmuxSsh", "joined_count", "peer_adjust", "peer_data", "peer_open",
           "peer_req", "peer_tool", "peer_unescape", "ssh_keypair", "vt_lines"]


def joined_count(data: bytes, fixed: str) -> int:
    """How many times @fixed occurs in @data's rows joined back into one
    string (sshd-lib.sh's session_joined_count): the console breaks a long
    line with cursor moves, so an exact check of it joins the rows."""
    return "".join(vt_lines(data.decode("latin-1"))).count(fixed)


def vt_lines(text: str) -> list[str]:
    """@text as rows, as lib/sshd-lib.sh's vt_lines cleaned a session."""
    text = _CUP_RE.sub("\n", text)
    text = _CHARSET_RE.sub("", _CSI_RE.sub("", text)).replace("\r", "\n")
    return [ln.rstrip() for ln in text.split("\n")]


@dataclass(frozen=True)
class SshKey:
    """A client key pair: the private key's @path and the public key line."""

    path: Path
    pub: str


def ssh_keypair(directory: Path) -> SshKey:
    """The ed25519 key pair in @directory (`key`, `key.pub`), made on first
    use; a guest authorizes @pub (an authorized_keys file, `sshd -k`)."""
    key = directory / "key"
    if not key.is_file():
        directory.mkdir(parents=True, exist_ok=True)
        try:
            r = subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "axltest",
                                "-f", str(key)], capture_output=True, text=True, check=False,
                               stdin=subprocess.DEVNULL)
        except OSError as e:
            raise GuestError(f"cannot run ssh-keygen (OpenSSH): {e.strerror}") from None
        if r.returncode != 0:
            raise GuestError(f"ssh-keygen exited {r.returncode}: {r.stderr.strip()}")
    key.chmod(0o600)
    return SshKey(key, (directory / "key.pub").read_text().strip())


def ssh_argv(port: int, key: Path, log: Path, *, opts: Sequence[str] = (),
             ssh: str = "ssh") -> list[str]:
    """lib/sshd-lib.sh's ssh_argv: `ssh -tt`, the key only, no host check,
    its -v log in @log."""
    return [ssh, "-tt", "-v", "-E", str(log), "-p", str(port),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", "-o", "IdentitiesOnly=yes",
            "-o", "IdentityAgent=none", "-i", str(key), *opts, f"{USER}@{HOST}"]


class SshSession:
    """One `ssh -tt` session, as ssh_open opened one: stdin a pipe held open
    (the pty-req carries 0x0), stdout collected, ssh's own -v log in
    @log_dir/ssh-@name.log and its stderr in @log_dir/@name.err."""

    def __init__(self, port: int, key: Path, log_dir: Path, name: str, *,
                 opts: Sequence[str] = (), ssh: str = "ssh",
                 size: tuple[int, int] | None = None) -> None:
        self.name = name
        self.log = log_dir / f"ssh-{name}.log"
        self.argv = ssh_argv(port, key, self.log, opts=opts, ssh=ssh)
        self._err_path = log_dir / f"{name}.err"
        self._err = self._err_path.open("wb")
        self._buf = bytearray()
        self._lock = threading.Lock()
        # @size (COLS, ROWS): ssh on a terminal of that size (ssh_open_sized's
        # script(1)), so its pty-req carries it -- a pipe stdin sends 0x0.
        self._master: int | None = None
        try:
            if size is None:
                self._proc = subprocess.Popen(self.argv, stdin=subprocess.PIPE,
                                              stdout=subprocess.PIPE, stderr=self._err)
                assert self._proc.stdout is not None
                self._out_fd = self._proc.stdout.fileno()
            else:
                master, slave = os.openpty()
                try:
                    fcntl.ioctl(slave, termios.TIOCSWINSZ,
                                struct.pack("HHHH", size[1], size[0], 0, 0))
                    self._proc = subprocess.Popen(self.argv, stdin=slave, stdout=slave,
                                                  stderr=self._err, start_new_session=True)
                except OSError:
                    os.close(master)
                    raise
                finally:
                    os.close(slave)
                self._master = master
                self._out_fd = master
        except OSError as e:
            self._err.close()
            raise GuestError(f"session {name}: cannot run {ssh}: {e.strerror}") from None
        self._reader = threading.Thread(target=self._read, name=f"ssh-{name}", daemon=True)
        self._reader.start()

    @property
    def pid(self) -> int:
        return self._proc.pid

    def _read(self) -> None:
        while True:
            try:
                chunk = os.read(self._out_fd, 65536)
            except OSError:          # a pty's master reads EIO once ssh has gone
                return
            if not chunk:
                return
            with self._lock:
                self._buf += chunk

    def received(self) -> bytes:
        """Every byte the session received so far."""
        with self._lock:
            return bytes(self._buf)

    def lines(self) -> list[str]:
        """What it received, as terminal rows (vt_lines)."""
        return vt_lines(self.received().decode(errors="replace"))

    def joined_count(self, fixed: str) -> int:
        """How many times @fixed occurs in what it received, its rows joined."""
        return joined_count(self.received(), fixed)

    def count(self, pattern: str) -> int:
        """How many rows match /@pattern/."""
        rx = re.compile(pattern)
        return sum(1 for ln in self.lines() if rx.search(ln))

    def type(self, text: str) -> None:
        """@text written to the session as it is (`\\r` ends a line)."""
        try:
            if self._master is not None:
                os.write(self._master, text.encode())
            else:
                assert self._proc.stdin is not None
                self._proc.stdin.write(text.encode())
                self._proc.stdin.flush()
        except (BrokenPipeError, OSError):
            # ssh has gone (a refused key, a forward to nothing): why, from
            # its own stderr -- not a traceback from the pipe.
            rc = self._proc.wait(timeout=5)
            # Its stderr, else -- the usual case, since ssh_argv's -E sends
            # ssh's own messages there -- the tail of its -v log.
            why = self._err_path.read_text(errors="replace").strip().splitlines()[-3:]
            if not why and self.log.exists():
                why = self.log.read_text(errors="replace").strip().splitlines()[-3:]
            raise GuestError(f"session {self.name}: ssh exited {rc} -- "
                             f"{' / '.join(why) or 'no stderr, no log'}") from None

    def wait_for(self, pattern: str, count: int, timeout: float) -> None:
        """Wait until @count rows match /@pattern/; GuestError naming what
        the session showed at @timeout."""
        deadline = time.monotonic() + timeout
        while True:
            seen = self.count(pattern)
            if seen >= count:
                return
            if time.monotonic() >= deadline:
                tail = "\n".join(self.lines()[-20:])
                raise GuestError(f"session {self.name} showed /{pattern}/ {seen} of {count} times "
                                 f"within {timeout:.0f} s:\n{tail}")
            time.sleep(POLL_S)

    def wait_repaint(self, timeout: float) -> bool:
        """Whether the session's first bytes (the server's repaint) came
        within @timeout."""
        deadline = time.monotonic() + timeout
        while not self.received():
            if time.monotonic() >= deadline:
                return False
            time.sleep(POLL_S)
        return True

    def wait_exit(self, timeout: float) -> int | None:
        """ssh's exit status once it ends within @timeout (everything it
        printed read first); None while it still runs."""
        try:
            rc = self._proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return None
        self._reader.join(timeout=5)
        return rc

    def close(self) -> None:
        """End the session: ssh terminated (killed if it lingers), its
        pipes and log closed. Safe to call twice."""
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                # A process SIGKILL cannot end in 5 s is the kernel's; never
                # mask the exception a `with` block is leaving with.
                with contextlib.suppress(subprocess.TimeoutExpired):
                    self._proc.wait(timeout=5)
        if self._proc.stdin is not None and not self._proc.stdin.closed:
            with contextlib.suppress(BrokenPipeError):
                self._proc.stdin.close()
        self._reader.join(timeout=5)
        # A reader still blocked would read a closed (or reused) fd: leave
        # the pipe to the process's end, which EOFs it.
        if not self._reader.is_alive():
            if self._proc.stdout is not None:
                self._proc.stdout.close()
            if self._master is not None:
                os.close(self._master)
                self._master = None
        self._err.close()

    def __enter__(self) -> SshSession:
        return self

    def __exit__(self, _t: type[BaseException] | None, _e: BaseException | None,
                 _tb: TracebackType | None) -> None:
        self.close()


class TmuxSsh:
    """An ssh session that types and draws like a TERMINAL (sshd-tmux-lib.sh's
    tmux_ssh_open): ssh_argv's session in a tmux window, xterm-256color, no
    escape delay, no status line, each @conf line more of the server's
    configuration. A key sent is what a terminal sends for it (`C-End` is
    ESC[1;5F), and the screen read is what a terminal drew.

    The window is at least 132x60 and never smaller than the console: sshd
    holds a terminal smaller than the console behind a notice, and the
    console's size is the firmware's choice, so it is READ from the banner
    every connection gets before it authenticates ("sshd: the console is
    WxH;"), and the window enlarged to fit. No banner within
    BANNER_TIMEOUT_S is a GuestError: a session that may be held is no
    session. Each session is its own tmux server on a socket of its own (a
    tmux the user runs is never touched), ended on every path."""

    def __init__(self, port: int, key: Path, log_dir: Path, name: str, *,
                 conf: Sequence[str] = (), ssh: str = "ssh",
                 size: tuple[int, int] | None = None) -> None:
        self.name = name
        self.err = log_dir / f"{name}.err"
        self._dir = tempfile.TemporaryDirectory(prefix="axl-tmux.")
        self.socket = Path(self._dir.name) / "s"
        self._env = {k: v for k, v in os.environ.items() if k != "TMUX"}
        try:
            conf_file = log_dir / f"tmux-{name}.conf"
            conf_file.write_text("".join(f"{ln}\n" for ln in (
                "set -g default-terminal xterm-256color", "set -s escape-time 0",
                "set -g status off", *conf)))
            argv = ssh_argv(port, key, log_dir / f"ssh-{name}.log", ssh=ssh)
            cmd = f"exec {shlex.join(argv)} 2> {shlex.quote(str(self.err))}"
            # @size (COLS, ROWS): that window, no banner waited for
            # (tmux_ssh_open_sized).
            first = size or TMUX_MIN
            self._tmux("-f", str(conf_file), "new-session", "-d", "-s", name,
                       "-x", str(first[0]), "-y", str(first[1]), cmd)
            if size is not None:
                return
            cols, rows = self._banner()
            if cols > TMUX_MIN[0] or rows > TMUX_MIN[1]:
                self._tmux("resize-window", "-t", name, "-x", str(max(cols, TMUX_MIN[0])),
                           "-y", str(max(rows, TMUX_MIN[1])))
        except BaseException:
            self.close()
            raise

    def _tmux(self, *args: str) -> str:
        try:
            r = subprocess.run(["tmux", "-S", str(self.socket), *args], env=self._env,
                               capture_output=True, text=True, check=False,
                               timeout=TMUX_TIMEOUT_S, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise GuestError(f"session {self.name}: tmux {args[0]}: {e}") from None
        if r.returncode != 0:
            raise GuestError(f"session {self.name}: tmux {args[0]} exited {r.returncode}: "
                             f"{r.stderr.strip()}")
        return r.stdout

    def _banner(self) -> tuple[int, int]:
        deadline = time.monotonic() + BANNER_TIMEOUT_S
        while True:
            text = self.err.read_text(errors="replace") if self.err.exists() else ""
            found = _BANNER_RE.findall(text)
            if found:
                return int(found[-1][0]), int(found[-1][1])
            if time.monotonic() >= deadline:
                raise GuestError(f"session {self.name}: no console-size banner within "
                                 f"{BANNER_TIMEOUT_S:.0f} s ({self.err})")
            time.sleep(POLL_S)

    def size(self) -> tuple[int, int]:
        """The window's columns and rows."""
        w, _, h = self._tmux("display", "-p", "-t", self.name,
                             "#{window_width}x#{window_height}").strip().partition("x")
        return int(w), int(h)

    def text(self, text: str) -> None:
        """Type @text literally."""
        self._tmux("send-keys", "-t", self.name, "-l", "--", text)

    def keys(self, *keys: str) -> None:
        """Press tmux-named keys (`Enter`, `C-End`, `M-x`)."""
        self._tmux("send-keys", "-t", self.name, *keys)

    def screen(self) -> list[str]:
        """The visible screen, one row per line, trailing blanks cut."""
        return [ln.rstrip() for ln in self._tmux("capture-pane", "-p", "-t", self.name).split("\n")]

    def wait_screen(self, fixed: str, timeout: float) -> bool:
        """Whether a row contains @fixed within @timeout -- a wait, not an
        assertion: callers assert exact rows."""
        deadline = time.monotonic() + timeout
        while True:
            try:
                if any(fixed in ln for ln in self.screen()):
                    return True
            except GuestError:
                pass
            if time.monotonic() >= deadline:
                return False
            time.sleep(POLL_S)

    def close(self) -> None:
        """The tmux server (and the ssh it runs) ended, its socket removed.
        Safe to call twice."""
        if self.socket.exists():
            with contextlib.suppress(GuestError):
                self._tmux("kill-server")
        self._dir.cleanup()

    def __enter__(self) -> TmuxSsh:
        return self

    def __exit__(self, _t: type[BaseException] | None, _e: BaseException | None,
                 _tb: TracebackType | None) -> None:
        self.close()


def peer_unescape(text: str) -> bytes:
    """ssh-peer.py's escaped form (`\\xHH`, `\\\\`, `\\"`, `\\n`, `\\r`, `\\t`,
    printable ASCII as itself) as the bytes it stands for."""
    def one(m: re.Match[str]) -> str:
        e = m.group(1)
        if e.startswith("x"):
            return chr(int(e[1:], 16))
        return {"n": "\n", "r": "\r", "t": "\t"}.get(e, e)
    return _PEER_ESC_RE.sub(one, text).encode("latin-1")


def peer_data(data: bytes) -> str:
    """A CHANNEL_DATA body for the confirmed channel (`@`): the recipient
    placeholder, then @data as an SSH string (sshd-lib.sh's peer_data)."""
    return f"@00000000{len(data):08x}{data.hex()}"


def peer_req(name: str, want_reply: int) -> str:
    """A CHANNEL_REQUEST body: recipient placeholder, @name, want_reply, no data."""
    return f"@00000000{len(name):08x}{name.encode().hex()}{want_reply:02x}"


def peer_tool(*args: str) -> str:
    """One of ssh-peer.py's message helpers (chan-open-hex, ...): its output."""
    r = subprocess.run([sys.executable, "-I", str(PEER), *args], capture_output=True, text=True,
                       timeout=30, check=False)
    if r.returncode != 0:
        raise GuestError(f"ssh-peer.py {args[0]} exited {r.returncode}: {r.stderr.strip()}")
    return r.stdout.strip()


def peer_open(window: int) -> str:
    """The session-open body (sender 0) with @window, maximum packet 32768."""
    return peer_tool("chan-open-hex", "--sender", "0", "--window", str(window), "--maxpkt", "32768")


def peer_adjust(nbytes: int) -> str:
    """A WINDOW_ADJUST body for the confirmed channel adding @nbytes."""
    return peer_tool("chan-adjust-hex", "--recipient", "@", "--bytes", str(nbytes))


class Peer:
    """ssh-peer.py logging in to 127.0.0.1:@port with @password and running
    @script, in the background (sshd-lib.sh's peer_start); its lines in @log.
    Stopped on leaving the `with` block."""

    def __init__(self, port: int, password: str, script: str, log: Path, user: str = USER) -> None:
        self.log = log
        self._out = log.open("wb")
        self._proc = subprocess.Popen(
            [sys.executable, "-I", str(PEER), "login", "127.0.0.1", str(port), "--user", user,
             "--password", password, "--script", script],
            stdin=subprocess.DEVNULL, stdout=self._out, stderr=subprocess.STDOUT)

    def lines(self) -> list[str]:
        return self.log.read_text(errors="replace").splitlines()

    def has(self, line: str) -> bool:
        """Whether the peer printed exactly @line."""
        return line in self.lines()

    def wait_line(self, line: str, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while not self.has(line):
            if time.monotonic() >= deadline:
                return False
            time.sleep(POLL_S)
        return True

    def alive(self) -> bool:
        return self._proc.poll() is None

    def wait(self, timeout: float) -> int | None:
        """Its exit status once it ends within @timeout; None while it runs."""
        try:
            return self._proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return None

    def escaped(self) -> str:
        """What its `expectdata` received, as ONE string in the escaped form
        (escaping is per byte, so a sequence split across messages is whole
        here) -- sshd-lib.sh's peer_stream."""
        return "".join(m.group(1) for ln in self.lines() if (m := _PEER_DATA_RE.match(ln)))

    def stream(self) -> bytes:
        """The same, as the raw bytes (peer_save)."""
        return peer_unescape(self.escaped())

    def stop(self) -> None:
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    self._proc.wait(timeout=5)
        self._out.close()

    def __enter__(self) -> Peer:
        return self

    def __exit__(self, _t: type[BaseException] | None, _e: BaseException | None,
                 _tb: TracebackType | None) -> None:
        self.stop()
