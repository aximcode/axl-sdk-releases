"""Readers for the AxlSsh hostile suites (test/net/ssh/test_ssh_hostile*.py):
the guest's penalty times, ssh-hostile.py's knock and hold lines, the host's
own socket table and a process's state. Each reads exactly one shape and
returns None for anything else, so a reshaped line reads as missing, never
as a value."""
from __future__ import annotations

import re
from pathlib import Path

_CLOCK = re.compile(r"([0-9]{2}):([0-9]{2}):([0-9]{2})(\.[0-9]+)?")
_KNOCK = re.compile(r"knock: count=([0-9]+) closed=([0-9]+) ident=([0-9]+)(?: .*)?")
_HOLD = re.compile(r"hold: closed after_ms=([0-9]+)")


def _secs(stamp: str) -> int:
    m = _CLOCK.fullmatch(stamp)
    return -1 if m is None else int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))


def penalty_guest_times(lines: list[str], host: str) -> tuple[int, int, int, int] | None:
    """From the guest's clean log: the first penalty activated on @host for
    failed authentication -- its seconds N -- then, in whole seconds after
    it, the last refusal of @host for that cause before the first `Accepted
    password for pwuser` after it (-1 if none), that login (-1 if none),
    and how many refusals there were. None without an activation. Every
    field is matched exactly; a stamp below the activation's crossed
    midnight."""
    act = n = 0
    ref, nref, on = -1, 0, False

    def rel(t: str) -> int:
        v = _secs(t)
        return (v + 86400 if v < act else v) - act

    for ln in lines:
        f = ln.split()
        if not f or _secs(f[0]) < 0:
            continue
        if not on:
            if (len(f) == 12 and f[1:6] == ["[INFO]", "ssh:", "activating", "penalty", "of"]
                    and re.fullmatch(r"[0-9]+", f[6]) and f[7:10] == ["seconds", "for", f"{host}:"]
                    and f[10:] == ["failed", "authentication"]):
                on, act, n = True, _secs(f[0]), int(f[6])
            continue
        if (len(f) == 10 and f[1] == "[DEBUG]" and re.fullmatch(r"ssh:[a-z_0-9]+:[0-9]+:", f[2])
                and f[3:6] == ["drop", "connection", "from"] and f[6].startswith(f"{host}:")
                and f[7:] == ["penalty:", "failed", "authentication"]):
            ref, nref = rel(f[0]), nref + 1
        elif (len(f) == 11 and f[1:8] == ["[INFO]", "ssh:", "Accepted", "password", "for",
                                          "pwuser", "from"] and f[8] == host and f[9] == "port"):
            return n, ref, rel(f[0]), nref
    return (n, ref, -1, nref) if on else None


def knock_fields(text: str) -> tuple[int, int, int] | None:
    """ssh-hostile.py knock's line: (count, closed, ident), or None."""
    for ln in text.split("\n"):
        if m := _KNOCK.fullmatch(ln):
            return int(m.group(1)), int(m.group(2)), int(m.group(3))
    return None


def hold_closed_ms(text: str) -> int | None:
    """ssh-hostile.py hold's `hold: closed after_ms=N`: N, or None for any
    other ending (a timeout, no identification line)."""
    for ln in text.split("\n"):
        if m := _HOLD.fullmatch(ln):
            return int(m.group(1))
    return None


def est_to_port(port: int) -> int:
    """How many ESTABLISHED IPv4 connections this host holds TO @port: the
    CLIENT side only (the REMOTE address carries the port), so a forward's
    own listening and accepted sockets are not counted. /proc, not ss(1):
    no privilege and no package."""
    want = f":{port:04X}"
    n = 0
    for ln in Path("/proc/net/tcp").read_text().split("\n")[1:]:
        f = ln.split()
        if len(f) > 3 and f[2].endswith(want) and f[3] == "01":
            n += 1
    return n


def proc_state(pid: int) -> str | None:
    """A process's state letter from /proc/PID/stat, read past the
    parenthesised name (which may hold spaces); None once it is gone.
    Not `kill -0`: that succeeds on a zombie."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    rest = stat[stat.rfind(")") + 1:].split()
    return rest[0] if rest else None
