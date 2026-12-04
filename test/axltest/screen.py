"""screen.py -- a leased GPU guest driven as a person at its console drives
it: the console handed to an interactive Shell, lines typed at its prompt,
keys pressed on its keyboard, and the frame captured (QMP screendump) -- with
the serial console and the firmware's DEBUG log read over the same window.

For a test whose subject needs a Shell PROMPT reading the keyboard after a
program returns (a console take-over driver `load`ed, then `ver` typed into
the Shell it took over): a line the agent runs has none, since the agent
takes the console back when the line ends. The pool's hand-over gives one in
~0.3 s, and a restore puts the guest back in ~0.4 s, where each capture
booted its own QEMU (~25 s on DEBUG OVMF).

What differs from a boot, so a test whose subject is one stays booted: the
Shell is a nested one the agent's started (an `exit` returns to the agent,
whose Shell protocol stays installed -- not to the boot manager), and the
machine has the agent's NIC and the share.

A table of ShotCase rows is the test; run_shot_case runs one:
    stage its image, capture (capture()), then assert -- no firmware fatal in
    the DEBUG log, each @console regex on the console, and the frame's verdict
    from a host analyzer (exit 0) when the row names its arguments.
"""
from __future__ import annotations

import re
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest

from axltest.guest import Guest
from axltest.run import GuestError
from axltest.shell import POLL_S, console_text, wait_for
from axltest.transport import SerialTail

# A firmware fatal in a DEBUG OVMF log. Only the unambiguous ones: OVMF prints
# benign `InitializeExceptionStackSwitchHandlers` lines and AHCI/PciSioSerial
# errors on every boot, so no bare EXCEPTION/PANIC/error.
FIRMWARE_FATAL_RE = re.compile(r"ASSERT|Pool\.c\(721\)|Bad Signature|CpuDeadLoop|DeadLoop")
SNAP = "SNAP"      # a ShotCase.keys token: the mid-run frame @changed compares with
PDB_NAME_MAX = 32   # what OVMF's `Loading driver at` line keeps of an image's name

__all__ = ["FIRMWARE_FATAL_RE", "Screen", "ShotCase", "capture", "run_shot_case"]


@dataclass(frozen=True)
class Screen:
    """One capture: the frame, and what the serial console and the firmware's
    DEBUG log gained from the hand-over to the frame."""

    shot: Path
    console: str
    firmware: str

    def fatals(self) -> list[str]:
        """The firmware DEBUG lines that are fatals (FIRMWARE_FATAL_RE)."""
        return _fatals(self.firmware)


@dataclass(frozen=True)
class ShotCase:
    """One capture and its verdict. @image (relative to the build tree) is
    staged; @lines are typed at the prompt in the working directory; @ready
    is waited for on the console (@ready_count times), then @settle seconds;
    @keys are pressed (a number among them: a pause of that many seconds; a
    compiled regex: waited for on the console, anywhere since the hand-over;
    SNAP: the frame as it is then, for @changed); @done is waited for
    (@done_count times since the hand-over), then @key_settle seconds; the
    frame is captured. @changed: (y0, y1, least): at least that many pixels of
    those rows differ between SNAP and the final frame -- what the keys after
    SNAP drew, where a verdict on the final frame alone could be met by ink
    that was there before them. @prove_typed: the keys end with a line that writes a
    file in the working directory, waited for on the host -- for a row whose
    verdict is an ABSENCE (a frame with nothing in some region, no ASSERT),
    which an unread line would pass unseen. @analyze: the analyzer's arguments before the frame's
    path (None: the frame is not judged); @console: regexes the console must
    show, each with its least count."""

    name: str
    image: str
    lines: tuple[str, ...]
    settle: float = 0.0
    keys: tuple[str | float | re.Pattern[str], ...] = ()          # SNAP among them: see changed
    key_settle: float = 0.0
    ready: str = ""
    ready_count: int = 1
    done: str = ""
    done_count: int = 1
    changed: tuple[int, int, int] | None = None
    prove_typed: bool = False
    analyze: tuple[str, ...] | None = ()
    console: tuple[tuple[str, int], ...] = ()


def snap_of(shot: Path) -> Path:
    """Where capture() puts the SNAP frame of the capture at @shot."""
    return shot.with_suffix(".snap.ppm")


def _ppm(path: Path) -> tuple[int, int, bytes]:
    m = re.match(rb"P6\s+(\d+)\s+(\d+)\s+255\s", data := path.read_bytes())
    if m is None or len(data) - m.end() != int(m[1]) * int(m[2]) * 3:
        raise GuestError(f"{path}: not a whole P6 frame")
    return int(m[1]), int(m[2]), data[m.end():]


def changed_pixels(a: Path, b: Path, y0: int, y1: int) -> int:
    """How many pixels of rows @y0..@y1 differ between two frames (all of
    those rows, when the frames' sizes differ)."""
    (w, h, pa), (wb, hb, pb) = _ppm(a), _ppm(b)
    rows = range(y0, min(y1, h))
    if (w, h) != (wb, hb):
        return w * len(rows)
    return sum(pa[i:i + 3] != pb[i:i + 3] for y in rows for i in range(y * w * 3, (y + 1) * w * 3, 3))


def _text(tail: SerialTail) -> str:
    return console_text(tail)


def _fatals(firmware: str) -> list[str]:
    return [ln for ln in firmware.splitlines() if FIRMWARE_FATAL_RE.search(ln)]


def _wait_for(tail: SerialTail, pattern: str, count: int, timeout: float) -> None:
    wait_for(tail, pattern, count, timeout)


def capture(guest: Guest, shot: Path, case: ShotCase, stage: Sequence[Path] = (),
            timeout: float = 30.0) -> Screen:
    """Restore the guest if anything used it, stage @stage, hand its console
    to a Shell in the working directory, and drive @case (ShotCase) to its
    frame at @shot (a PPM). A gate not met within @timeout raises GuestError."""
    if guest.used:
        guest.restore()
    for src in stage:
        guest.stage(src)
    serial, firmware = SerialTail(guest.serial_log), SerialTail(guest.firmware_log)
    serial.mark()
    firmware.mark()
    try:
        guest.console()
        vol, _, path = guest.guest_dir.partition(":")
        guest.type("".join(f"{ln}\r" for ln in (f"{vol}:", f"cd {path}", *case.lines)))
        if case.ready:
            _wait_for(serial, case.ready, case.ready_count, timeout)
        time.sleep(case.settle)
        # A name of its own: the share outlives a restore, so a retry on this
        # lease must not meet the last attempt's file.
        proof = f"t{time.monotonic_ns() % 10**9}"
        typed = case.keys
        if case.prove_typed:
            typed = (*typed, *"echo", "spc", "x", "spc", "shift-dot", "spc", *proof, "ret")
        batch: list[str] = []
        for k in (*typed, 0.0):
            if isinstance(k, str) and k != SNAP:
                batch.append(k)
                continue
            if batch:
                guest.keys(*batch)
                batch = []
            if isinstance(k, str):
                guest.screendump(snap_of(shot))
            elif isinstance(k, re.Pattern):
                _wait_for(serial, k.pattern, 1, timeout)
            else:
                time.sleep(k)
        if case.done:
            _wait_for(serial, case.done, case.done_count, timeout)
        if case.prove_typed:
            deadline = time.monotonic() + timeout
            while not (guest.host_dir / proof).exists():
                if time.monotonic() >= deadline:
                    raise GuestError(f"{case.name}: the typed lines did not all run within {timeout:.0f} s "
                                     f"(no {proof} in the working directory)")
                time.sleep(POLL_S)
        time.sleep(case.key_settle)
    except GuestError as e:
        # A guest that died meets no gate: name what killed it.
        raise GuestError("\n".join([str(e), *(f"firmware fatal: {ln}" for ln in _fatals(_text(firmware)))])) \
            from None
    guest.screendump(shot)
    return Screen(shot, _text(serial), _text(firmware))


def run_shot_case(guest: Guest, build: Path, tmp: Path, case: ShotCase,
                  analyzer: Path | None = None) -> Screen:
    """capture() @case with its image from @build, then fail naming every miss:
    no `Loading driver` line for the image in the DEBUG log (the fatal check's
    control: it saw the window, and the image loaded), a firmware fatal, a @console regex short of its count, the analyzer's
    verdict (its output in the failure)."""
    scr = capture(guest, tmp / f"{case.name}.ppm", case, [build / case.image])
    why = [f"firmware fatal: {ln}" for ln in scr.fatals()]
    # The fatal check sees only what the DEBUG log gained: a window with
    # nothing in it (no debugcon, the wrong file) would pass it unseen.
    # The line names the image's PDB name, cut at OVMF's 32 characters.
    name = Path(case.image).stem[:PDB_NAME_MAX]
    if not re.search(rf"Loading driver at 0x[0-9A-F]+ EntryPoint=0x[0-9A-F]+ {re.escape(name)}",
                     scr.firmware):
        why.append(f"the firmware DEBUG log ({guest.firmware_log}) shows no load of {name} over "
                   "the capture: the fatal check could not see it")
    for rx, least in case.console:
        n = len(re.findall(rx, scr.console))
        if n < least:
            why.append(f"/{rx}/ on the console {n} times, want >= {least}")
    if case.changed is not None:
        y0, y1, least = case.changed
        n = changed_pixels(snap_of(scr.shot), scr.shot, y0, y1)
        if n < least:
            why.append(f"{n} pixels of rows {y0}..{y1} changed after SNAP, want >= {least}")
    if case.analyze is not None:
        if analyzer is None:
            raise ValueError(f"{case.name}: a row that judges its frame needs an analyzer")
        r = subprocess.run([sys.executable, str(analyzer), *case.analyze, str(scr.shot)],
                           capture_output=True, text=True, check=False)
        if r.returncode != 0:
            why.append(f"the frame's verdict (exit {r.returncode}):\n{r.stdout}{r.stderr}")
    if why:
        pytest.fail(f"{case.name}: " + "\n".join(why) + f"\n--- console ---\n{scr.console[-3000:]}",
                    pytrace=False)
    return scr
