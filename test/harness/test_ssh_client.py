"""axltest.ssh -- the OpenSSH client a test drives a guest's sshd with: its
argv, what it receives (raw and as terminal text), typing, waits, and that a
session is always ended. A stub `ssh` stands in for OpenSSH here; the sshd
tests drive the real one.
"""
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

import pytest

from axltest.run import GuestError
from axltest.ssh import (Peer, SshSession, TmuxSsh, joined_count, peer_adjust, peer_data, peer_open,
                         peer_req, peer_unescape, ssh_keypair, vt_lines)

# Records its argv, then answers: a repaint (escapes, a CR), then each line
# typed at it echoed as "got: <line>", and exits 3 on "bye".
STUB_SSH = r'''#!/bin/bash
printf '%s\n' "$@" > "$SSH_ARGV_LOG"
printf '\033[2J\033[1;1HFS0:\\> \r\n'
# A terminal's Enter is a CR, so a line ends at one.
while IFS= read -r -d $'\r' ln; do
  [[ $ln == bye ]] && { printf 'goodbye\r\n'; exit 3; }
  printf 'got: %s\r\n' "$ln"
done
'''


@pytest.fixture
def stub_ssh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    ssh = tmp_path / "ssh"
    ssh.write_text(STUB_SSH)
    ssh.chmod(0o755)
    monkeypatch.setenv("SSH_ARGV_LOG", str(tmp_path / "argv"))
    return ssh


def test_a_session_runs_openssh_as_the_bash_harness_did(stub_ssh: Path, tmp_path: Path) -> None:
    key = tmp_path / "key"
    with SshSession(2222, key, tmp_path, "s1", ssh=str(stub_ssh)) as s:
        assert s.wait_repaint(5)
    assert (tmp_path / "argv").read_text().splitlines() == [
        "-tt", "-v", "-E", str(tmp_path / "ssh-s1.log"), "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", "-o", "IdentitiesOnly=yes",
        "-o", "IdentityAgent=none", "-i", str(key), "anyone@127.0.0.1"]


def test_a_session_types_and_reads_terminal_text(stub_ssh: Path, tmp_path: Path) -> None:
    with SshSession(1, tmp_path / "key", tmp_path, "s1", ssh=str(stub_ssh)) as s:
        assert s.wait_repaint(5)
        s.type("echo hi\r")
        s.wait_for(r"^got: echo hi$", 1, 5)
        # The repaint's cursor move starts a row; escapes and CRs are gone.
        assert s.lines()[:2] == ["", "FS0:\\>"]
        assert s.count(r"^got: echo hi$") == 1
        assert b"\x1b[2J" in s.received()


def test_a_wait_that_is_not_met_names_what_it_saw(stub_ssh: Path, tmp_path: Path) -> None:
    with SshSession(1, tmp_path / "key", tmp_path, "s1", ssh=str(stub_ssh)) as s:
        t0 = time.monotonic()
        with pytest.raises(GuestError, match=r"(?s)session s1 showed /never/ 0 of 1 times within 1 s.*FS0:"):
            s.wait_for("never", 1, 1)
        assert time.monotonic() - t0 < 3


def test_a_session_that_ends_gives_its_exit_status(stub_ssh: Path, tmp_path: Path) -> None:
    with SshSession(1, tmp_path / "key", tmp_path, "s1", ssh=str(stub_ssh)) as s:
        s.type("bye\r")
        assert s.wait_exit(5) == 3
        s.wait_for(r"^goodbye$", 1, 5)        # everything it printed was read


def test_a_session_still_running_is_ended_on_leaving(stub_ssh: Path, tmp_path: Path) -> None:
    with SshSession(1, tmp_path / "key", tmp_path, "s1", ssh=str(stub_ssh)) as s:
        pid = s.pid
        assert s.wait_exit(0.2) is None       # still running
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_vt_lines_cleans_as_the_bash_harness_did() -> None:
    raw = "\x1b[5;1Hab\x1b[0m c  \r\n\x1b(Bd\x1b[?25l\r"
    assert vt_lines(raw) == ["", "ab c", "", "d", ""]


def test_a_key_pair_is_made_once_per_directory(tmp_path: Path) -> None:
    k = ssh_keypair(tmp_path)
    again = ssh_keypair(tmp_path)
    assert k == again
    assert k.path.is_file() and k.pub.startswith("ssh-ed25519 ")
    assert (k.path.stat().st_mode & 0o077) == 0       # ssh refuses a readable private key


def test_typing_at_a_session_ssh_has_left_names_why(tmp_path: Path) -> None:
    # ssh that refuses at once (a key the server will not take): typing at it
    # is a GuestError naming its exit and its stderr, never a BrokenPipeError.
    ssh = tmp_path / "ssh"
    ssh.write_text("#!/bin/bash\necho 'anyone@127.0.0.1: Permission denied (publickey).' >&2\nexit 255\n")
    ssh.chmod(0o755)
    with SshSession(1, tmp_path / "key", tmp_path, "s1", ssh=str(ssh)) as s:
        assert s.wait_exit(5) == 255
        with pytest.raises(GuestError, match=r"session s1: ssh exited 255 -- .*Permission denied"):
            s.type("x" * 70000 + "\r")


def test_a_session_whose_ssh_cannot_start_is_a_guest_error(tmp_path: Path) -> None:
    with pytest.raises(GuestError, match=r"session s1: cannot run .*nosuch-ssh"):
        SshSession(1, tmp_path / "key", tmp_path, "s1", ssh=str(tmp_path / "nosuch-ssh"))


def test_a_key_pair_without_ssh_keygen_is_a_guest_error(tmp_path: Path,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    with pytest.raises(GuestError, match="ssh-keygen"):
        ssh_keypair(tmp_path / "k")


# sshd's pre-auth banner on stderr (the console's size), then the Shell's
# prompt; each line typed is answered under it. $STUB_BANNER: the size, or
# "none" for no banner. The stub's pty is in cooked mode (real ssh -tt makes
# it raw): it echoes the typed text and turns the Enter into a newline.
TMUX_STUB = r"""#!/bin/bash
printf '%s\n' "$@" > "$SSH_ARGV_LOG"
[[ "${STUB_BANNER:-}" != none ]] && echo "sshd: the console is ${STUB_BANNER}; resize to see all of it" >&2
printf 'FS0:\\> '
while IFS= read -r ln; do printf 'got: %s\r\nFS0:\\> ' "$ln"; done
"""


@pytest.fixture
def tmux_stub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    if shutil.which("tmux") is None:
        pytest.fail("needs tmux", pytrace=False)
    ssh = tmp_path / "ssh"
    ssh.write_text(TMUX_STUB)
    ssh.chmod(0o755)
    monkeypatch.setenv("SSH_ARGV_LOG", str(tmp_path / "argv"))
    return ssh


@pytest.mark.parametrize(("banner", "size"), [("200x70", (200, 70)), ("80x25", (132, 60)),
                                              ("100x90", (132, 90))])
def test_a_tmux_session_fits_the_console_the_banner_names(tmux_stub: Path, tmp_path: Path,
                                                          monkeypatch: pytest.MonkeyPatch,
                                                          banner: str, size: tuple[int, int]) -> None:
    # sshd holds a terminal smaller than the console behind a notice: the
    # window is at least 132x60 and never smaller than the console.
    monkeypatch.setenv("STUB_BANNER", banner)
    with TmuxSsh(1, tmp_path / "key", tmp_path, "t1", ssh=str(tmux_stub)) as t:
        assert t.size() == size
        assert t.wait_screen("FS0:\\>", 5)


def test_a_tmux_session_types_and_reads_its_screen(tmux_stub: Path, tmp_path: Path,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STUB_BANNER", "80x25")
    with TmuxSsh(1, tmp_path / "key", tmp_path, "t1", ssh=str(tmux_stub)) as t:
        assert t.wait_screen("FS0:\\>", 5)
        t.text("echo hi")
        t.keys("Enter")
        assert t.wait_screen("got: echo hi", 5)
        assert t.screen()[:3] == ["FS0:\\> echo hi", "got: echo hi", "FS0:\\>"]
        # The same argv as an ssh_open session, under the window's terminal.
        assert (tmp_path / "argv").read_text().splitlines()[0] == "-tt"
        sock = t.socket
    assert not sock.exists()                      # the server and its socket are gone


def test_a_tmux_session_with_no_banner_is_a_guest_error(tmux_stub: Path, tmp_path: Path,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STUB_BANNER", "none")
    monkeypatch.setattr("axltest.ssh.BANNER_TIMEOUT_S", 1.0)
    with pytest.raises(GuestError, match="session t1: no console-size banner within 1 s"):
        TmuxSsh(1, tmp_path / "key", tmp_path, "t1", ssh=str(tmux_stub))


def test_a_sized_session_runs_ssh_on_a_terminal_of_that_size(tmp_path: Path,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    # The pty-req carries COLSxROWS only when ssh reads them from a tty (a
    # FIFO stdin sends 0x0): ssh_open_sized's script(1), here a pty.
    ssh = tmp_path / "ssh"
    ssh.write_text("#!/bin/bash\nprintf 'size %s\\r\\n' \"$(stty size)\"\nsleep 5\n")
    ssh.chmod(0o755)
    with SshSession(1, tmp_path / "key", tmp_path, "s1", ssh=str(ssh), size=(132, 43)) as s:
        s.wait_for(r"^size 43 132$", 1, 5)


# The peer's escaped bytes (`\xHH`, `\\`, `\"`, `\n`, `\r`, `\t`, printable
# ASCII as itself), decoded.
@pytest.mark.parametrize(("text", "raw"), [
    (r'ab\x1b[2J\r\n', b"ab\x1b[2J\r\n"), (r'q\"x\\y', b'q"x\\y'), (r'\t\x00\xff', b"\t\x00\xff"),
    (r'\\x41', b"\\x41")])
def test_the_peers_escaped_bytes_decode_exactly(text: str, raw: bytes) -> None:
    assert peer_unescape(text) == raw


def test_the_peers_message_bodies_are_the_bash_helpers_bytes() -> None:
    # peer_data / peer_req: the recipient placeholder, then SSH strings.
    assert peer_data(b"hi") == "@00000000" + "00000002" + "6869"
    assert peer_req("shell", 1) == "@00000000" + "00000005" + "7368656c6c" + "01"
    # peer_open / peer_adjust: ssh-peer.py's own encoders.
    assert peer_open(2048) == ("00000007" + "73657373696f6e" + "00000000" + "00000800"
                               + "00008000")
    assert peer_adjust(4000000) == "@" + "00000000" + "003d0900"


def test_a_peer_run_records_its_lines_and_stream(tmp_path: Path) -> None:
    # A peer that cannot connect: its own refusal line, and an empty stream.
    with Peer(1, "pw", "", tmp_path / "peer.log") as p:
        assert p.wait(30) is not None
    assert p.lines()[-1].startswith("peer: ")
    assert p.stream() == b""


def test_every_byte_round_trips_through_the_peers_own_escaper() -> None:
    # ssh-peer.py's escape() is the other half of peer_unescape: all 256
    # bytes, and the sequences that need escaping, come back exactly.
    import importlib.util
    from axltest.ssh import PEER
    spec = importlib.util.spec_from_file_location("ssh_peer", PEER)
    assert spec is not None and spec.loader is not None
    peer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(peer)
    raw = bytes(range(256)) + b'\\x41 "q" \\\\ \x1b[2J'
    assert peer_unescape(peer.escape(raw)) == raw


def test_a_session_whose_ssh_logged_only_to_its_v_log_names_that(tmp_path: Path) -> None:
    # ssh -E sends its messages (kex_exchange_identification ...) to the -v
    # log, not stderr: a dead session quotes that log's tail.
    ssh = tmp_path / "ssh"
    ssh.write_text("#!/bin/bash\nwhile [[ $1 != -E ]]; do shift; done\n"
                   "echo 'kex_exchange_identification: read: Connection reset by peer' > \"$2\"\n"
                   "exit 255\n")
    ssh.chmod(0o755)
    with SshSession(1, tmp_path / "key", tmp_path, "s1", ssh=str(ssh)) as s:
        assert s.wait_exit(5) == 255
        with pytest.raises(GuestError, match=r"ssh exited 255 -- kex_exchange_identification: "
                                             r"read: Connection reset by peer"):
            s.type("x" * 70000 + "\r")


def test_a_line_wrapped_across_rows_is_counted_joined(stub_ssh: Path, tmp_path: Path) -> None:
    # The console breaks a long line with cursor moves: an exact check of it
    # joins the rows back up (sshd-lib.sh's session_joined_count).
    with SshSession(1, tmp_path / "key", tmp_path, "s1", ssh=str(stub_ssh)) as s:
        s.wait_repaint(5)
        s.type("aaaa\x1b[5;1Hbbbb\r")
        s.wait_for(r"^bbbb$", 1, 5)
        # The echo `got: aaaa`, a cursor move, `bbbb`: one line, joined.
        assert s.joined_count("got: aaaabbbb") == 1
        assert joined_count(b"x-12\x1b[2;1H34-y x-1234-y", "x-1234-y") == 2


def test_a_sized_tmux_session_is_that_size_and_reads_no_banner(tmux_stub: Path, tmp_path: Path,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    # tmux_ssh_open_sized: the window the caller names, no banner waited for.
    monkeypatch.setenv("STUB_BANNER", "none")
    with TmuxSsh(1, tmp_path / "key", tmp_path, "t1", ssh=str(tmux_stub), size=(90, 30)) as t:
        assert t.size() == (90, 30)
        assert t.wait_screen("FS0:\\>", 5)
