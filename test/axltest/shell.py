"""shell.py -- reading a leased guest's serial console as text, line by
line: what it gained since a mark (ANSI and carriage returns removed), and a
wait for a pattern to appear a number of times. screen.py's captures use it.
"""
from __future__ import annotations

import re
import time

from axltest.run import GuestError
from axltest.transport import SerialTail

ANSI_RE = re.compile(r"\x1b\[[0-9;?=]*[A-Za-z]|\r")
POLL_S = 0.1

__all__ = ["ANSI_RE", "POLL_S", "console_text", "wait_for"]


def console_text(tail: SerialTail) -> str:
    """What @tail gained since its mark, as text, ANSI and \\r removed."""
    return ANSI_RE.sub("", tail.read().decode(errors="replace"))


def wait_for(tail: SerialTail, pattern: str, count: int, timeout: float) -> float:
    """Wait until /@pattern/ occurs @count times in @tail's text; the
    monotonic time it did. GuestError, with the text's tail, at @timeout."""
    rx = re.compile(pattern, re.M)
    deadline = time.monotonic() + timeout
    while True:
        seen = len(rx.findall(console_text(tail)))
        if seen >= count:
            return time.monotonic()
        if time.monotonic() >= deadline:
            raise GuestError(f"the console showed /{pattern}/ {seen} of {count} times within "
                             f"{timeout:.0f} s:\n{console_text(tail)[-2000:]}")
        time.sleep(POLL_S)
