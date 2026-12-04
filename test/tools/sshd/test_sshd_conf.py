"""sshd.conf: the settings file beside sshd.efi, read in OpenSSH
sshd_config(5) syntax, with the command line's flags winning over it, `sshd
-T` printing the result, and the running server doing what the file says.

Expected outputs are written with a boot's paths -- `FS0:\\` -- which stand
for the directory the Shell runs in (the lease's working directory, as sshd
prints it), where every line names its files, relatively.

Two halves, as the server's state divides them:
  no server   every `sshd -T` and every refusal is ONE agent line: its
              stdout and stderr compared EXACTLY (every line `sshd -T`
              prints, every refusal, on the stream it belongs to, and
              nothing else) and its exit status.
  live        from the first `sshd` that serves on, the console's own Shell
              (guest.console()): sshd serves THAT Shell, and a session types
              into it. Each line is typed between marker lines, and the
              console's lines between them (less the Shell's echo of what
              was typed and the lines NOT_THE_CASE names) are compared
              EXACTLY, with its %lasterror%.

Staged (the .conf files written by the HOST, CRLF, as a Windows editor
leaves them): authorized_keys; good.conf (a comment, mixed case,
`Keyword=value`, a quoted path with a space, and `AxlLogPort 0`, which puts
the live server's log on the console's own port, where the live checks read
it); `my banner.txt`; bad1.conf (an unknown keyword on line 2); bad2.conf
(MaxSessions out of range); warn.conf (a keyword OpenSSH reads and ignores);
big.conf / big.txt (a Banner one byte over the limit); nokeys.conf (an
AuthorizedKeysFile that is not there); and more, each named where it is used.

Scenarios, in run order:
  t-defaults       no sshd.conf: `sshd -T` prints sshd's defaults, silently
  t-shipped        the sshd.conf the tools tarball ships (tools/sshd.conf):
                   as shipped and with every keyword line uncommented, it
                   reads as the defaults -- so each value it documents IS the
                   default; on the host, every keyword `sshd -T` prints is
                   documented there once, and nothing else is
  t-file           `sshd -T -f good.conf`: the file's values
  t-precedence     `-p 2223 -R` win over the file's Port and AxlReadOnly
  t-implied-*      a given -P / -k implies Password/PubkeyAuthentication yes
  t-flags-win      -P, -x, --read-only=false, -k, --net-timeout and
                   --tcp-linger each win over the file
  t-empty-pw/keys  an empty -P / -k is "none"
  t-loglevel*      OpenSSH's LogLevel names; -v and -d win over the file
  t-warn           an ignored OpenSSH keyword is said, with its line
  refuse-*         unknown keyword, out of range, the shipped placeholder
                   password, a missing -f file, an oversize or non-UTF-8
                   Banner, a missing AuthorizedKeysFile, a bad -x range
  ucs2-conf        a file the Shell wrote (`echo ... > u.conf`, UCS-2) reads
  live             good.conf as sshd.conf, plain `sshd`: it listens on the
                   file's port; a key logs in; ssh(1) shows the Banner
                   file's text once, then the console-size line; a password
                   login is refused (PasswordAuthentication no): ssh(1) is
                   offered publickey only, and ssh-peer.py sending the file's
                   own password is refused
  t-while-running  with the key session open: `sshd -T` still prints, a
                   broken -f file is refused at its line, plain `sshd` says
                   it is already running, and the session still works
  t-subdir         sshd.efi in tools\\ with its own sshd.conf and
                   authorized_keys, run from keys\\: `-T` shows the ones
                   beside it, never the working directory's
  live-limits      MaxAuthTries 1 ends a connection at its first wrong
                   password; LoginGraceTime 2 drops one that never
                   authenticates
  live-flag-pw     sshd.conf says PasswordAuthentication no; `sshd -P` still
                   serves the -P password, and only that one
  live-shell-banner  a Banner the Shell wrote (UTF-16LE + BOM) serves
  refuse-dir       sshd.conf a DIRECTORY: `sshd` refuses with `cannot read`

Ported from test-sshd-conf-qemu.sh.
"""
from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest

from axltest import Guest, Run
from axltest.plugin import TREE
from axltest.run import CLEAN_VERDICT_RE, HEAP_CORRUPT_RE, LEAK_MARKER, GuestError
from axltest.ssh import SshSession, ssh_keypair
from sshdlib import LOG_PFX, STARTING, Checks, Console, Net

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.builds("sshd", "tools")]

PW = "p4h-pw"
PORT = 2222
SHIPPED_CONF = TREE / "tools" / "sshd.conf"
PEER = TREE / "test" / "integration" / "ssh-peer.py"
SSH_OPTS = ("-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "ConnectTimeout=20", "-o", "IdentityAgent=none")

# sshd's defaults as `sshd -T` prints them, with the authorized_keys beside it.
DEFAULTS = """port 22
logingracetime 60
maxauthtries 3
maxsessions 10
clientaliveinterval 60
clientalivecountmax 3
unusedconnectiontimeout 300
pubkeyauthentication yes
passwordauthentication yes
banner none
persourcepenaltyexemptlist none
loglevel INFO
authorizedkeysfile FS0:\\authorized_keys
maxstartups 10
rekeylimit 1073741824 0
persourcepenalties authfail:5 noauth:1 grace-exceeded:10 max:600 min:15
subsystem sftp SftpServer.efi
axlnic auto
axlnetworktimeout 60
axlpassword none
axlreadonly no
axlsftpreadonly no
axlreportgeometry no
axllogport auto
axltcplinger 0
hostkey uefi-variable:AxlSshHostKeyEd25519""".split("\n")


def sub(block: Sequence[str], *pairs: tuple[str, str]) -> list[str]:
    """@block with each line matching a pair's regex (whole line) replaced."""
    out = list(block)
    for pat, rep in pairs:
        rx = re.compile(pat)
        hits = [i for i, ln in enumerate(out) if rx.fullmatch(ln)]
        assert len(hits) == 1, f"{pat} matches {len(hits)} lines of the block"
        out[hits[0]] = rep
    return out


# A file that does not list Subsystem serves none, as sshd_config does.
CONF = sub(DEFAULTS, (r"subsystem .*", "subsystem none"))
# good.conf's settings over the defaults.
FILE = sub(CONF, ("port 22", "port 2222"), ("logingracetime 60", "logingracetime 90"),
           ("maxauthtries 3", "maxauthtries 2"),
           ("passwordauthentication yes", "passwordauthentication no"),
           ("banner none", "banner FS0:\\my banner.txt"),
           ("persourcepenaltyexemptlist none", "persourcepenaltyexemptlist 10.0.2.2/32"),
           ("axlpassword none", "axlpassword set"), ("axllogport auto", "axllogport 0"))
# prec.conf's settings over the defaults: every one a flag also reaches.
PREC = sub(CONF, ("pubkeyauthentication yes", "pubkeyauthentication no"),
           ("passwordauthentication yes", "passwordauthentication no"),
           ("persourcepenaltyexemptlist none", "persourcepenaltyexemptlist 10.0.2.2/32"),
           ("axlpassword none", "axlpassword set"), ("axlreadonly no", "axlreadonly yes"),
           ("axlnetworktimeout 60", "axlnetworktimeout 30"), ("axltcplinger 0", "axltcplinger 9000"))
KEYS_AK = (r"authorizedkeysfile .*", "authorizedkeysfile FS0:\\keys\\ak")


def crlf(*lines: str) -> str:
    return "".join(f"{ln}\r\n" for ln in lines)


def shipped_variants() -> tuple[str, str, int]:
    """The shipped sshd.conf with every keyword line uncommented but two
    (examples, not defaults: AxlPassword's is a placeholder, HostKey's names
    a key FILE where the default is the UEFI variable); with EVERY one
    uncommented; and the placeholder's line number."""
    text = SHIPPED_CONF.read_text()
    unc = re.sub(r"(?m)^#(?!(?:AxlPassword|HostKey) )([A-Z][A-Za-z]+ )", r"\1", text)
    allunc = re.sub(r"(?m)^#([A-Z][A-Za-z]+ )", r"\1", text)
    line = next(i for i, ln in enumerate(text.split("\n"), 1) if ln.startswith("#AxlPassword "))
    return unc, allunc, line


@dataclass(frozen=True)
class Case:
    """One no-server line: what it prints on stdout and on stderr, exactly,
    and its exit status."""

    name: str
    line: str
    label: str
    status: int
    out: Sequence[str] = ()
    err: Sequence[str] = ()


def cases(placeholder_line: int) -> list[Case]:
    return [
        Case("t-defaults", "sshd.efi -T",
             "t-defaults: no sshd.conf, `sshd -T` prints the defaults and nothing else", 0, DEFAULTS),
        Case("t-shipped", "sshd.efi -T -f shipped.conf",
             "t-shipped: the shipped sshd.conf, as shipped, reads as the defaults", 0, DEFAULTS),
        Case("t-uncommented", "sshd.efi -T -f uncommented.conf",
             "t-shipped: uncommented, every value it documents is the default", 0, DEFAULTS),
        Case("t-file", "sshd.efi -T -f good.conf",
             "t-file: `sshd -T -f good.conf` prints the file's settings", 0, FILE),
        Case("t-precedence", "sshd.efi -T -f good.conf -p 2223 -R",
             "t-precedence: -p and -R win over the file", 0,
             sub(FILE, ("port 2222", "port 2223"), ("axlreadonly no", "axlreadonly yes"))),
        Case("t-implied-pw", "sshd.efi -T -f prec.conf -P cli-pw",
             "t-implied-pw: a given -P means PasswordAuthentication yes over the file's no", 0,
             sub(PREC, ("passwordauthentication no", "passwordauthentication yes"))),
        Case("t-implied-key", "sshd.efi -T -f prec.conf -k keys\\ak",
             "t-implied-key: a given -k means PubkeyAuthentication yes over the file's no", 0,
             sub(PREC, ("pubkeyauthentication no", "pubkeyauthentication yes"), KEYS_AK)),
        Case("t-flags-win", "sshd.efi -T -f prec.conf -P cli-pw -x 192.0.2.0/24 --read-only=false "
             "-k keys\\ak --net-timeout 45 --tcp-linger 0",
             "t-flags-win: -P, -x, --read-only=false, -k, --net-timeout and --tcp-linger each win "
             "over the file", 0,
             sub(PREC, ("pubkeyauthentication no", "pubkeyauthentication yes"),
                 ("passwordauthentication no", "passwordauthentication yes"),
                 (r"persourcepenaltyexemptlist .*", "persourcepenaltyexemptlist 192.0.2.0/24"),
                 ("axlreadonly yes", "axlreadonly no"),
                 ("axlnetworktimeout 30", "axlnetworktimeout 45"),
                 ("axltcplinger 9000", "axltcplinger 0"), KEYS_AK)),
        Case("t-empty-pw", 'sshd.efi -T -f prec.conf -P ""',
             "t-empty-pw: -P \"\" means no password -- the file's AxlPassword is cleared, "
             "PasswordAuthentication stays no", 0, sub(PREC, ("axlpassword set", "axlpassword none"))),
        Case("t-empty-keys", 'sshd.efi -T -f prec.conf -k ""',
             "t-empty-keys: -k \"\" means no keys file -- the file's AuthorizedKeysFile is cleared, "
             "PubkeyAuthentication stays no", 0,
             sub(PREC, (r"authorizedkeysfile .*", "authorizedkeysfile none"))),
        Case("t-loglevel", "sshd.efi -T -f loglevel.conf",
             "t-loglevel: the file's LogLevel VERBOSE is printed in OpenSSH's place", 0,
             sub(CONF, ("loglevel INFO", "loglevel VERBOSE"))),
        Case("t-loglevel-v", "sshd.efi -T -f loglevel.conf -v",
             "t-loglevel-v: -v wins over the file's LogLevel: DEBUG", 0,
             sub(CONF, ("loglevel INFO", "loglevel DEBUG"))),
        Case("t-loglevel-d", "sshd.efi -T -f loglevel.conf -d", "t-loglevel-d: -d is -v", 0,
             sub(CONF, ("loglevel INFO", "loglevel DEBUG"))),
        Case("refuse-loglevel", "sshd.efi -f badlog.conf",
             "refuse-loglevel: an unknown LogLevel refuses in OpenSSH's words", 1,
             err=["badlog.conf:1: unsupported log level 'bogus'"]),
        Case("t-warn", "sshd.efi -T -f warn.conf",
             "t-warn: an ignored OpenSSH keyword is said at its line, the rest applies", 0,
             sub(CONF, ("port 22", "port 2225")), ["warn.conf:1: Deprecated option UseLogin"]),
        Case("refuse-unknown", "sshd.efi -f bad1.conf",
             "refuse-unknown: an unknown keyword refuses to start, naming its line", 1,
             err=["bad1.conf:2: Bad configuration option: Bogus"]),
        Case("refuse-range", "sshd.efi -f bad2.conf",
             "refuse-range: a value out of range refuses with the range", 1,
             err=["bad2.conf:1: MaxSessions: 11 is out of range (1-10)"]),
        Case("refuse-placeholder", "sshd.efi -T -f placeholder.conf",
             "refuse-placeholder: the shipped AxlPassword placeholder is refused at its line", 1,
             err=[f"placeholder.conf:{placeholder_line}: AxlPassword: replace the placeholder "
                  "with a password"]),
        Case("refuse-missing", "sshd.efi -f nope.conf",
             "refuse-missing: a missing -f file is refused, not read as the defaults", 1,
             err=["sshd: cannot read FS0:\\nope.conf"]),
        Case("refuse-banner", "sshd.efi -T -f big.conf",
             "refuse-banner: a Banner over the limit refuses at its line", 1,
             err=["big.conf:1: Banner: FS0:\\big.txt is larger than 3968 bytes"]),
        Case("refuse-utf8", "sshd.efi -T -f latin1.conf",
             "refuse-utf8: a Banner that is not UTF-8 refuses at its line", 1,
             err=["latin1.conf:2: Banner: FS0:\\latin1.txt is not UTF-8 text"]),
        Case("refuse-keys", "sshd.efi -T -f nokeys.conf",
             "refuse-keys: a missing AuthorizedKeysFile refuses at its line", 1,
             err=["nokeys.conf:1: AuthorizedKeysFile: cannot read FS0:\\nokeys"]),
        Case("refuse-exempt", "sshd.efi -T -x 10.0.2.2/33",
             "refuse-exempt: a bad -x range is refused by the launcher, by the server's rule", 1,
             err=["sshd: -x 10.0.2.2/33 is not an IPv4 address or CIDR range"]),
        Case("ucs2-conf", "sshd.efi -T -f u.conf",
             "ucs2-conf: a file the Shell wrote in UCS-2 is read", 0,
             sub(CONF, ("port 22", "port 2224"))),
    ]


def here(lines: Sequence[str], cwd: str) -> list[str]:
    """@lines with the boot's `FS0:\\` as the Shell's directory."""
    return [ln.replace("FS0:\\", cwd) for ln in lines]


def stage(guest: Guest, key_pub: str, build: Path, tmp: Path) -> int:
    """Every file the cases read; the shipped placeholder's line number."""
    guest.put("authorized_keys", f"{key_pub}\n")
    guest.put("good.conf", crlf("# test sshd.conf", "port 2222", "PasswordAuthentication=no",
                                f"AxlPassword {PW}", "MaxAuthTries 2", "LoginGraceTime 1m30s",
                                'Banner "my banner.txt"', "PerSourcePenaltyExemptList 10.0.2.2/32",
                                "AxlLogPort 0"))
    guest.put("my banner.txt", crlf("Authorized use only."))
    guest.put("bad1.conf", crlf("# x", "Bogus 1"))
    guest.put("bad2.conf", crlf("MaxSessions 11"))
    guest.put("warn.conf", crlf("UseLogin no", "Port 2225"))
    guest.put("big.conf", crlf("Banner big.txt"))
    guest.put("big.txt", "b" * 3969)
    guest.put("nokeys.conf", crlf("AuthorizedKeysFile nokeys"))
    guest.put("loglevel.conf", crlf("LogLevel VERBOSE"))
    guest.put("badlog.conf", crlf("LogLevel bogus"))
    guest.put("prec.conf", crlf("PasswordAuthentication no", "PubkeyAuthentication no",
                                "AxlPassword file-pw", "PerSourcePenaltyExemptList 10.0.2.2/32",
                                "AxlReadOnly yes", "AuthorizedKeysFile authorized_keys",
                                "AxlNetworkTimeout 30", "AxlTcpLinger 9000"))
    guest.put("keys/ak", f"{key_pub}\n")
    guest.put("latin1.conf", crlf("# Latin-1, not UTF-8", "Banner latin1.txt"))
    latin1 = tmp / "latin1.txt"
    latin1.write_bytes(b"caf\xe9\r\n")
    guest.stage(latin1)
    guest.put("limits.conf", crlf("Port 2222", "MaxAuthTries 1", "LoginGraceTime 2",
                                  f"AxlPassword {PW}", "PerSourcePenaltyExemptList 10.0.2.2/32",
                                  "AxlLogPort 0"))
    guest.put("sbanner.conf", crlf("Port 2222", "Banner b.txt",
                                   "PerSourcePenaltyExemptList 10.0.2.2/32"))
    unc, allunc, line = shipped_variants()
    guest.stage(SHIPPED_CONF, "shipped.conf")
    guest.put("uncommented.conf", unc)
    guest.put("placeholder.conf", allunc)
    # A copy of sshd.efi in a directory, as a release tarball unpacks onto a
    # stick, with its own sshd.conf and authorized_keys beside it.
    guest.stage(build / "tools" / "sshd.efi", "tools/sshd.efi")
    guest.put("tools/sshd.conf", crlf("Port 2226"))
    guest.put("tools/authorized_keys", f"{key_pub}\n")
    return line


def shipped_checks(check: Checks, defaults_out: Sequence[str]) -> None:
    """On the host: tools/sshd.conf documents exactly the keywords `sshd -T`
    prints, once each, commented out but for Subsystem."""
    text = SHIPPED_CONF.read_text()
    lines = text.split("\n")
    check(f"t-shipped: the defaults list keywords to compare against ({len(defaults_out)})",
          len(defaults_out) >= 19)
    documented = sorted(m.group(1).lower() for ln in lines
                        if (m := re.match(r"^#?([A-Z][A-Za-z]+) ", ln)))
    check("t-shipped: tools/sshd.conf documents exactly the keywords sshd -T prints, once each",
          documented == sorted(ln.split(" ")[0] for ln in defaults_out), f"{documented}")
    others = [ln for ln in lines if not re.fullmatch(r"(#.*|Subsystem sftp SftpServer\.efi)?", ln)]
    check(f"t-shipped: every line of it is a comment or blank but the Subsystem line "
          f"({len(others)} others)", not others, f"{others}")
    n = lines.count("Subsystem sftp SftpServer.efi")
    check(f"t-shipped: Subsystem sftp SftpServer.efi ships uncommented, once ({n})", n == 1)
    unc = shipped_variants()[0].split("\n")
    check("t-shipped: control: the uncommenting kept AxlPassword commented",
          sum(1 for ln in lines if ln.startswith("#AxlPassword ")) == 1
          and any(ln.startswith("#") for ln in unc) and unc.count("Port 22") == 1)


def judge(check: Checks, c: Case, r: Run, cwd: str) -> None:
    """A no-server case: its streams exactly, its status, its one clean
    verdict."""
    check.ran(c.name, r, ok=c.status == 0)
    # Only the trailing newline goes: a blank line inside is a line.
    out = r.stdout.rstrip("\n").split("\n") if r.stdout.rstrip("\n") else []
    err = r.stderr.rstrip("\n").split("\n") if r.stderr.rstrip("\n") else []
    want_out, want_err = here(c.out, cwd), here(c.err, cwd)
    check(c.label, out == want_out and err == want_err,
          f"stdout {out!r} want {want_out!r}; stderr {err!r} want {want_err!r}")
    check(f"{c.name}: exits with status {c.status}", r.status == c.status, f"exit {r.status}")


# What a live case's window holds besides what it prints and is not this
# file's subject: the launcher's clean verdict, the driver's serving line
# (checked on its own), its `sftp: off (<file> has no Subsystem line)` (none
# of these files lists Subsystem; test-sshd-sftp pins that line), and the
# host key's lines, the launcher's and the driver's (sshd-hostkey grades them).
NOT_THE_CASE = [re.compile(p) for p in (
    r"^[0-9:.]+ \[INFO\]  mem: no leaks detected$",
    r"[0-9:.]+ \[INFO\]  sshd: serving the UEFI Shell on 10\.0\.2\.15 port [0-9]+ "
    r"\(console [0-9]+x[0-9]+\)$",
    r"[0-9:.]+ \[INFO\]  sftp: off \([^ ]+\.conf has no Subsystem line\)$",
    r"[0-9:.]+ \[INFO\]  sshd: (generated a new host key: |host key )ssh-ed25519 "
    r"SHA256:[A-Za-z0-9+/]+ \(UEFI variable AxlSshHostKeyEd25519\)$",
    r"^sshd: generated a new host key$",
    r"^sshd: host key ED25519 key fingerprint is SHA256:[A-Za-z0-9+/]+\.$",
    r"^FS[0-9]+:\\[^>]*> ")]


class Live:
    """The console half: lines typed between markers, each window judged."""

    def __init__(self, check: Checks, con: Console, cwd: str) -> None:
        self.check, self.con, self.cwd = check, con, cwd

    def run(self, name: str, line: str) -> None:
        """@line typed between marker lines, then its status. One step at a
        time: while sshd's take-over is in place, keys typed ahead of the
        Shell wait in the console's 63-key ring, and what overflows it is
        lost."""
        self.con.send(f"echo %T%-b-{name}")
        self.con.wait(f"p4f-b-{name}", 1, 30)
        self.con.send(line)
        self.con.send(f"echo %T%-rc-{name}-%lasterror%")
        self.con.wait_re(rf"^p4f-rc-{name}-0x[0-9A-Fa-f]+$", 1, 60)

    def window(self, name: str) -> tuple[list[str], str]:
        lines = self.con.lines()
        start = f"p4f-b-{name}"
        if start not in lines:
            return [], ""
        rest = lines[lines.index(start) + 1:]
        rc_rx = re.compile(rf"^p4f-rc-{name}-(0x[0-9A-Fa-f]+)$")
        end = next((i for i, ln in enumerate(rest) if rc_rx.match(ln)), None)
        body = rest if end is None else rest[:end]
        rc_m = rc_rx.match(rest[end]) if end is not None else None
        while body and body[-1] == "":
            body = body[:-1]
        kept = [ln for ln in body if not any(p.search(ln) for p in NOT_THE_CASE)]
        return kept, rc_m.group(1) if rc_m else ""

    def judge(self, name: str, label: str, status: str, want: Sequence[str]) -> None:
        got, rc = self.window(name)
        want_here = here(want, self.cwd)
        self.check(label, got == want_here, f"got {got!r} want {want_here!r}")
        self.check(f"{name}: exits with status {status} ({rc})", rc == status)


def serves(conf: str) -> list[str]:
    return [STARTING, f"sshd: settings from FS0:\\{conf}",
            f"sshd: serving the UEFI Shell on 10.0.2.15 port {PORT}"]


def ssh_password(port: int, askpass: Path, log: Path) -> None:
    """A real ssh(1) password login (askpass answers), its -v on @log."""
    env = {**os.environ, "SSH_ASKPASS": str(askpass), "SSH_ASKPASS_REQUIRE": "force"}
    with log.open("ab") as f:
        subprocess.run(["ssh", "-v", "-p", str(port), *SSH_OPTS, "-o", "PubkeyAuthentication=no",
                        "-o", "KbdInteractiveAuthentication=no",
                        "-o", "PreferredAuthentications=password",
                        "-o", "NumberOfPasswordPrompts=1", "anyone@127.0.0.1", "true"],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=f, env=env,
                       timeout=60, check=False)


def askpass(path: Path, password: str, mark_to: Path | None = None) -> Path:
    mark = f"printf 'ASKPASS-PROMPT\\n' >> '{mark_to}'\n" if mark_to else ""
    path.write_text(f"#!/bin/sh\n{mark}printf '%s\\n' {password}\n")
    path.chmod(0o755)
    return path


def peer(port: int, password: str, log: Path) -> str:
    """ssh-peer.py logging in with @password; its output."""
    r = subprocess.run([sys.executable, "-I", str(PEER), "login", "127.0.0.1", str(port),
                        "--user", "anyone", "--password", password, "--script", ""],
                       capture_output=True, text=True, timeout=90, check=False)
    log.write_text(r.stdout + r.stderr)
    return r.stdout + r.stderr


@pytest.mark.guest("standard")
@pytest.mark.est(25)
def test_sshd_conf(sshd_net: Net, guest: Guest, axl_build: Path, tmp_path: Path) -> None:
    missing = [t for t in ("ssh", "ssh-keygen") if shutil.which(t) is None]
    if missing:
        pytest.fail(f"needs {', '.join(missing)} on the host", pytrace=False)
    check = Checks()
    key = ssh_keypair(tmp_path / "ssh")
    placeholder_line = stage(guest, key.pub, axl_build, tmp_path)
    g = sshd_net()
    vol, _, path = g.guest_dir.partition(":")
    cwd = f"{vol.upper()}:{path.rstrip(chr(92))}{chr(92)}"

    # --- -T and the refusals, no server running: agent lines ---------------
    defaults_out: list[str] = []
    deployed = False
    for c in cases(placeholder_line):
        if c.name == "ucs2-conf":
            # The Shell's `>` writes UCS-2; on the console, since the agent
            # captures a line by a redirect of its own.
            check.tool("ucs2-conf: the Shell writes u.conf",
                       g.run("echo Port 2224 > u.conf", console=True))
        r = g.run(c.line)
        judge(check, c, r, cwd)
        if c.name == "t-defaults":
            defaults_out = [ln for ln in r.stdout.split("\n") if ln]
            shipped_checks(check, defaults_out)
        deployed |= f"sshd: serving the UEFI Shell on 10.0.2.15 port {PORT}" in r.output
    check("nothing above deployed the server", not deployed)

    # --- live: the console's own Shell ------------------------------------
    port = g.forward(PORT)
    con = Console(g)
    try:
        live(check, g, con, Live(check, con, cwd), key.path, port, tmp_path)
    except (GuestError, OSError, subprocess.TimeoutExpired) as e:
        # A step that cannot go on (a host tool that hung, a connection
        # refused) ends the steps, not the verdict.
        check("the steps ran to their end", False, f"{type(e).__name__}: {e}")
    finally:
        (tmp_path / "console.txt").write_text(con.text())
    text = con.text()
    check("leak gate: no leak report", LEAK_MARKER not in text)
    bad = [ln for ln in con.lines() if HEAP_CORRUPT_RE.search(ln)]
    check("no heap corruption reported in the run", not bad, f"{bad}")
    check.done()


def live(check: Checks, g: Guest, con: Console, lv: Live, key: Path, port: int,
         tmp: Path) -> None:
    con.start()
    con.send("cp good.conf sshd.conf")
    lv.run("live", "sshd.efi")
    lv.judge("live", "live: plain `sshd` serves on sshd.conf's port", "0x0", serves("sshd.conf"))
    geo = re.findall(rf"{LOG_PFX}sshd: serving the UEFI Shell on 10\.0\.2\.15 port {PORT} "
                     r"\(console ([0-9]+)x([0-9]+)\)( read-only)?$", con.text(), re.M)
    check("live: the driver logs its own serving line, on port 2222", bool(geo))
    geom = (f"sshd: the console is {geo[-1][1]}x{geo[-1][2]}; a smaller terminal waits until it "
            "is enlarged") if geo else ""
    with SshSession(port, key, tmp, "K") as k:
        k.wait_repaint(40)
        k.type("echo %T%-k1\r")
        try:
            k.wait_for(r"^p4f-k1$", 1, 30)
        except GuestError as e:
            check("live: a key logs in, and the session runs a command", False, str(e))
        err = [ln.rstrip("\r") for ln in (tmp / "K.err").read_text(errors="replace").split("\n")]
        shown = [ln for ln in err if ln in ("Authorized use only.", geom or "Authorized use only.")]
        check("live: ssh(1) shows the Banner file's text once, then the console-size line",
              bool(geom) and shown == ["Authorized use only.", geom], f"{shown}")
        r = subprocess.run(["ssh", "-p", str(port), *SSH_OPTS, "-o", "BatchMode=yes",
                            "-o", "PubkeyAuthentication=no", "-o", "PreferredAuthentications=password",
                            "anyone@127.0.0.1", "true"], stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=60, check=False)
        denied = [ln for ln in r.stderr.replace("\r", "").split("\n")
                  if ln == "anyone@127.0.0.1: Permission denied (publickey)."]
        check(f"live: PasswordAuthentication no -- ssh(1) is offered publickey only, exit "
              f"{r.returncode} ({len(denied)})", r.returncode == 255 and len(denied) == 1)
        out = peer(port, PW, tmp / "peer-pw.log")
        check("live: the file's own AxlPassword, sent anyway, is refused",
              "peer: auth failed" in out.split("\n"), out[-500:])

        # --- t-while-running ----------------------------------------------
        lv.run("t-running", "sshd.efi -T")
        lv.judge("t-running", "t-while-running: `sshd -T` prints sshd.conf's settings", "0x0",
                 sub(FILE, (r"authorizedkeysfile .*", "authorizedkeysfile FS0:\\authorized_keys")))
        lv.run("running-bad", "sshd.efi -f bad1.conf")
        lv.judge("running-bad", "t-while-running: a broken file is refused before the "
                 "already-running check", "0x1", ["bad1.conf:2: Bad configuration option: Bogus"])
        lv.run("running-again", "sshd.efi")
        lv.judge("running-again", "t-while-running: plain `sshd` says it is already running", "0x0",
                 ["sshd: already running - the running server was not reconfigured; run 'sshd "
                  "stop' then 'sshd' again to change its options"])
        k.type("echo %T%-k2\r")
        try:
            k.wait_for(r"^p4f-k2$", 1, 30)
        except GuestError:
            pass
        time.sleep(1)            # a duplicate would arrive after the first
        n = k.count(r"^p4f-k2$")
        check(f"t-while-running: the key session still works, its line arriving once ({n})", n == 1)

    # --- t-subdir: sshd.efi in tools, run from keys ------------------------
    # The directory from the volume's root (`\` for the root itself).
    path = g.guest_dir.partition(":")[2].rstrip("\\")
    con.send(f"cd {path}\\keys")
    lv.run("t-subdir", f"{path}\\tools\\sshd.efi -T")
    con.send(f"cd {path or chr(92)}")
    lv.judge("t-subdir", "t-subdir: sshd.efi in a directory reads the sshd.conf and "
             "authorized_keys beside it, not the root's", "0x0",
             sub(CONF, ("port 22", "port 2226"),
                 (r"authorizedkeysfile .*", "authorizedkeysfile FS0:\\tools\\authorized_keys")))

    # --- live-limits ------------------------------------------------------
    con.send("sshd.efi stop")
    con.wait("sshd: stopped", 1, 30)
    lv.run("limits", "sshd.efi -f limits.conf")
    lv.judge("limits", "live-limits: `sshd -f limits.conf` serves", "0x0", serves("limits.conf"))
    peer(port, f"not-{PW}", tmp / "peer-wrong.log")
    check("live-limits: MaxAuthTries 1 ends the connection at the first wrong password",
          con.wait_re(rf"{LOG_PFX}ssh: maximum authentication attempts exceeded for anyone from "
                      r"10\.0\.2\.2 port [0-9]+$", 1, 20))
    with socket.create_connection(("127.0.0.1", port), timeout=20):
        check("live-limits: LoginGraceTime 2 drops a connection that never authenticates",
              con.wait_re(rf"{LOG_PFX}ssh: Timeout before authentication for connection from "
                          r"10\.0\.2\.2 port [0-9]+$", 1, 20))
    con.send("sshd.efi stop")
    con.wait("sshd: stopped", 2, 30)

    # --- live-flag-pw -------------------------------------------------------
    lv.run("flag-pw", "sshd.efi -P cli-pw")
    lv.judge("flag-pw", "live-flag-pw: `sshd -P` serves despite the file's PasswordAuthentication "
             "no", "0x0", serves("sshd.conf"))
    log = tmp / "flagpw.log"
    ssh_password(port, askpass(tmp / "askpass.sh", "cli-pw"), log)
    auth = f'Authenticated to 127.0.0.1 ([127.0.0.1]:{port}) using "password".'
    n = log.read_text(errors="replace").replace("\r", "").split("\n").count(auth)
    check(f"live-flag-pw: a real ssh(1) password login with the -P password succeeds ({n})", n == 1)
    out = peer(port, PW, tmp / "peer-filepw.log")
    check("live-flag-pw: the file's AxlPassword is not accepted -- -P replaced it",
          "peer: auth failed" in out.split("\n"), out[-500:])
    con.send("sshd.efi stop")
    con.wait("sshd: stopped", 3, 30)

    # --- live-shell-banner ----------------------------------------------------
    # The Shell writes `echo` output as UTF-16LE with a BOM. The askpass
    # program appends its marker to the file ssh(1)'s stderr appends to, so
    # the order there is the order ssh(1) produced the lines in.
    con.send("echo Shell-written banner > b.txt")
    lv.run("shell-banner", "sshd.efi -f sbanner.conf -P cli-pw")
    lv.judge("shell-banner", "live-shell-banner: a Banner the Shell wrote is accepted, and sshd "
             "serves", "0x0", serves("sbanner.conf"))
    sb = tmp / "sbanner.log"
    sb.write_text("")
    ssh_password(port, askpass(tmp / "askpass-sb.sh", "cli-pw", sb), sb)
    keep = ("Shell-written banner", geom or "no geometry line", "ASKPASS-PROMPT", auth)
    got = [ln for ln in sb.read_text(errors="replace").replace("\r", "").split("\n") if ln in keep]
    check("live-shell-banner: ssh(1) shows the Shell-written text, then the size line, then asks "
          "for the password, and logs in", bool(geom) and got == list(keep), f"{got}")
    con.send("sshd.efi stop")
    con.wait("sshd: stopped", 4, 30)

    # --- refuse-dir -------------------------------------------------------------
    con.send("rm sshd.conf")
    con.send("mkdir sshd.conf")
    lv.run("refuse-dir", "sshd.efi")
    lv.judge("refuse-dir", "refuse-dir: sshd.conf a directory refuses rather than running on "
             "defaults", "0x1", ["sshd: cannot read FS0:\\sshd.conf"])
    # Every program typed printed its clean verdict: one per sshd.efi line,
    # and the driver's own at each of the four stops that unloaded it.
    verdicts = sum(1 for ln in con.lines() if CLEAN_VERDICT_RE.search(ln))
    check(f"leak gate: every program's verdict on the console is clean ({con.programs} sshd "
          "lines + 4 unloads)", verdicts == con.programs + 4, f"{verdicts} clean verdicts")
