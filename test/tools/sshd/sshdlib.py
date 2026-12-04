"""The sshd tests' shared words and readers (lib/sshd-start-lib.sh's, ported):
what the launcher prints, the -v phase list, and each run's own verdicts.

Every `sshd ...` is ONE agent line (guest.run): its stdout and stderr
captured, its status, its duration, and its own memory verdict -- judged on
that line alone, never on a window of the console.
"""
from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from axltest import Guest, Run
from axltest.run import CLEAN_VERDICT_RE, HEAP_CORRUPT_RE, LEAK_MARKER
from axltest.shell import ANSI_RE, POLL_S
from axltest.transport import SerialTail

STARTING = "sshd: starting -- bringing up the network (up to 60 s)"
STARTING25 = "sshd: starting -- bringing up the network (up to 25 s)"
SERVING = "sshd: serving the UEFI Shell on"
NOLOG = "the log is not written while serving: every serial port carries the console"
# An INFO log line's prefix (a timestamp, or none at a line start).
LOG_PFX = r"(^|[0-9:.]+ )\[INFO\]  "
NOSTART = "sshd: could not start the server"
# A -v line: its [DEBUG] prefix, then the phase.
DEBUG_RE = r"\[DEBUG\] sshd:[a-z_0-9]+:[0-9]+: "
PW = "start-pw"
NAT = {"X64": "x64", "AARCH64": "aa64"}
# The sshd_net fixture (conftest.py): keyword options to a guest whose
# network is brought up as sshd_boot brought it up.
Net = Callable[..., Guest]


@dataclass(frozen=True)
class E1000:
    """iPXE's e1000 driver, cut from QEMU's efi-e1000.rom (lib/e1000-lib.sh's,
    ported): @path, or None and @why. A ROM-less e1000 only it binds is the
    NIC the sweep tests' classes cable (x64 only: QEMU ships no aarch64
    e1000 driver)."""

    path: Path | None
    why: str


def lines(r: Run) -> list[str]:
    """Every line @r printed: stdout, stderr, then the console during it
    (the order between them unknown -- for presence and counts only)."""
    return [ln for ln in (r.stdout + "\n" + r.stderr + "\n" + r.console).split("\n")]


def has(r: Run, exact: str) -> int:
    """How many lines of @r are exactly @exact."""
    return sum(1 for ln in lines(r) if ln == exact)


def out(r: Run, exact: str) -> int:
    """How many lines of @r's STDOUT are exactly @exact (the launcher's own
    lines: starting, serving, status, stop, -T)."""
    return sum(1 for ln in r.stdout.split("\n") if ln == exact)


def err(r: Run, exact: str) -> int:
    """How many lines of @r's STDERR are exactly @exact (the refusals, the
    service driver's own lines, which reach it through the stdio bridge)."""
    return sum(1 for ln in r.stderr.split("\n") if ln == exact)


def err_re(r: Run, regex: str) -> int:
    """How many lines of @r's STDERR match @regex (the -v DEBUG lines)."""
    rx = re.compile(regex)
    return sum(1 for ln in r.stderr.split("\n") if rx.search(ln))


def count(r: Run, regex: str) -> int:
    """How many lines of @r match @regex."""
    rx = re.compile(regex)
    return sum(1 for ln in lines(r) if rx.search(ln))


def phases(r: Run, stop_prefix: str = "", raw: bool = False) -> list[str]:
    """@r's -v phase lines (its stderr), in order, up to the first stderr
    line starting with @stop_prefix (a refusal or a timeout, both on stderr;
    none: every phase line -- a serving run's list ends at its last phase, and
    a stray one after it fails the comparison); their DEBUG prefix cut and a
    DHCP budget's seconds as N (sshd-start-lib.sh's check_phases) unless
    @raw."""
    out: list[str] = []
    for ln in r.stderr.split("\n"):
        if stop_prefix and ln.startswith(stop_prefix):
            break
        m = re.search(DEBUG_RE + r"(.*)$", ln)
        if m:
            out.append(m.group(1) if raw else
                       re.sub(r"^(DHCP on NIC [0-9a-f:]+ \(up to )[0-9]+( s\))$", r"\1N\2", m.group(1)))
    return out


def secs(ms: int) -> int:
    """A line's whole seconds, floored as the bash tests' `secs` (printf %d)
    floored them: a bound of N passes anything under N+1."""
    return ms // 1000


class Checks:
    """The bash tests' `check`: every assertion runs, and the test fails once,
    naming each miss (a lease is too dear to stop at the first)."""

    def __init__(self) -> None:
        self.missed: list[str] = []
        self.runs: list[Run] = []

    def __call__(self, label: str, ok: bool, detail: str = "") -> bool:
        if not ok:
            self.missed.append(f"{label}{': ' + detail if detail else ''}")
        return ok

    def tool(self, label: str, r: Run) -> Run:
        """A bring-up line (sleep, netinfo wait): ran, status 0, no leak
        report, no heap corruption -- end_boot judged the whole boot."""
        self.runs.append(r)
        bad = [ln for ln in lines(r) if HEAP_CORRUPT_RE.search(ln)]
        self(f"{label}: ran, status 0, no leak report, no heap corruption",
             r.outcome == "ran" and r.status == 0 and LEAK_MARKER not in r.output and not bad,
             r.describe())
        return r

    def ran(self, label: str, r: Run, teardowns: int = 1, ok: bool = True) -> Run:
        """@r ran to its own end, its status zero when @ok (non-zero when
        not), with exactly @teardowns clean memory verdicts and no leak report
        or heap corruption -- read from the console for a line run there
        (each sshd line's
        end_boot, judged on that line; `sshd stop` unloads the service
        driver, so it prints two); kept for the failure message."""
        self.runs.append(r)
        self(f"{label}: ran", r.outcome == "ran", r.describe())
        self(f"{label}: its status says it {'succeeded' if ok else 'failed'}",
             (r.status == 0) == ok, r.describe())
        # A line run on the console (its keyboard the subject) printed its
        # verdict there: counted from the console, as a captured one is.
        verdicts = r.clean_verdicts if r.stderr_state != "console" else \
            sum(1 for ln in r.console.split("\n") if CLEAN_VERDICT_RE.match(ln))
        clean = LEAK_MARKER not in r.output and verdicts == teardowns
        self(f"{label}: its {teardowns} memory verdict(s) are clean", clean, r.describe())
        bad = [ln for ln in lines(r) if HEAP_CORRUPT_RE.search(ln)]
        self(f"{label}: no heap corruption", not bad, bad[0] if bad else "")
        return r

    def done(self) -> None:
        if self.missed:
            pytest.fail("\n".join(self.missed) + "\n--- the lines ---\n"
                        + "\n".join(r.describe() for r in self.runs[-4:]), pytrace=False)


def ifconfig_policy(guest: Guest, mac: str) -> str:
    """`<policy> <ipv4>` of the interface with @mac in `ifconfig -l`
    (sshd-start-race's awk); "" when no interface has it."""
    pol, hit = "", False
    for ln in guest.run("ifconfig -l").stdout.split("\n"):
        if re.match(r"^name +:", ln):
            pol, hit = "", False
        elif m := re.match(r"^policy +: (\S+)", ln):
            pol = m.group(1)
        elif m := re.match(r"^mac addr +: (\S+)", ln):
            hit = m.group(1) == mac
        elif hit and (m := re.match(r"^ipv4 address +: (\S+)", ln)):
            return f"{pol} {m.group(1)}"
    return ""


class Console:
    """The guest's serial console from a mark: lines typed at its Shell, and
    its text read back as lines (escapes and CRs removed)."""

    def __init__(self, guest: Guest) -> None:
        self.guest = guest
        self.tail = SerialTail(guest.serial_log)
        self.tail.mark()
        self.programs = 0      # the sshd.efi lines typed: each tears down once

    def start(self) -> str:
        """Hand the guest's console to an interactive Shell (guest.console())
        in the working directory, with %T% set to `p4f` (a marker typed as
        `echo %T%-x` reads back as `p4f-x`, never as its own echo); the
        Shell's prompt, as it draws it."""
        self.guest.console()
        vol, _, path = self.guest.guest_dir.partition(":")
        for ln in (f"{vol}:", f"cd {path}", "set -v T p4f"):
            self.send(ln)
        # The directory with its trailing backslash, then `>`.
        return f"{vol.upper()}:{path.rstrip(chr(92))}{chr(92)}>"

    def send(self, line: str) -> None:
        # Any line that runs an sshd.efi (bare, with arguments, or by path).
        if re.match(r"^(\S*\\)?sshd\.efi( |$)", line):
            self.programs += 1
        self.guest.type(f"{line}\r")

    def raw(self) -> bytes:
        return self.tail.read()

    def text(self) -> str:
        return ANSI_RE.sub("", self.raw().decode(errors="replace"))

    def lines(self) -> list[str]:
        return [ln.rstrip() for ln in self.text().split("\n")]

    def exact(self, line: str) -> int:
        return sum(1 for ln in self.lines() if ln == line)

    def match(self, regex: str) -> int:
        rx = re.compile(regex)
        return sum(1 for ln in self.lines() if rx.search(ln))

    def wait(self, line: str, count: int, timeout: float) -> bool:
        """Whether @count lines are exactly @line within @timeout."""
        return self._wait(lambda: self.exact(line) >= count, timeout)

    def wait_re(self, regex: str, count: int, timeout: float) -> bool:
        return self._wait(lambda: self.match(regex) >= count, timeout)

    @staticmethod
    def _wait(ok: Callable[[], bool], timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while not ok():
            if time.monotonic() >= deadline:
                return False
            time.sleep(POLL_S)
        return True
