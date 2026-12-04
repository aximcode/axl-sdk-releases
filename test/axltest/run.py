"""run.py -- one Shell line's result, whichever channel carried it.

A transport (axltest.transport) hands make_run the raw pieces -- outcome,
status, the two streams as the guest wrote them, the console bytes -- and
gets back a Run with LF line ends, the AXL_APP leak verdict read out of
stderr, and terminal escapes taken off the console. Every transport reads a
line the same way because this is the only place that does it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# The AXL_APP teardown verdicts (src/mem/axl-mem.c dump_leaks): the clean one
# is an INFO log record, timestamped; a leak report's first line is a WARNING
# with this text (common-test.sh TEST_LEAK_MARKER, which the bash gate greps).
CLEAN_VERDICT_RE = re.compile(r"^[0-9:.]+ \[INFO\] +mem: no leaks detected$")
LEAK_MARKER = "=== AxlMem leak report:"
# What a guest's memory debugging prints when the heap was corrupted.
HEAP_CORRUPT_RE = re.compile(r"fence corrupt|use-after-free write|double free of")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


class GuestError(Exception):
    """The guest could not do what the harness asked (enter its working
    directory, answer a line, take a file): the harness's failure, said
    exactly."""


@dataclass(frozen=True)
class Run:
    """One Shell line's result.

    `status` is the line's status as the Shell keeps it in %lasterror%: a
    tool's exit code (0..255), or an EFI status with the high bit. Line ends
    are LF. `stderr` has the leak verdict line taken out; `verdict` says what
    it was: "clean", "leaked" (a leak report anywhere in the output) or
    "none" (no verdict: a Shell builtin, or an image that never reached its
    teardown). A stream's state is "captured" when the string is all of it."""

    line: str
    outcome: str
    status: int
    stdout: str
    stderr: str
    console: str
    verdict: str
    stdout_state: str
    stderr_state: str
    ms: int
    # How many clean teardown verdicts the line printed: a line that unloads
    # a driver prints two (the driver's and its own), which `verdict` cannot
    # call clean; a test that knows its line's teardowns compares this.
    clean_verdicts: int

    @property
    def output(self) -> str:
        """Everything the line printed, in stream order unknown: stdout, then
        stderr, then the console."""
        return self.stdout + self.stderr + self.console

    def describe(self) -> str:
        """The run as a failure message shows it."""
        return (f"line: {self.line}\n  outcome={self.outcome} status=0x{self.status:X} "
                f"verdict={self.verdict} ({self.ms} ms)\n"
                f"  stdout ({self.stdout_state}): {self.stdout!r}\n"
                f"  stderr ({self.stderr_state}): {self.stderr!r}\n"
                f"  console: {self.console!r}")


def _lf(text: str | None) -> str:
    return (text or "").replace("\r\n", "\n")


def make_run(line: str, *, outcome: str, status: int, stdout: str | None, stderr: str | None,
             console: bytes, ms: int, stdout_state: str = "captured",
             stderr_state: str = "captured") -> Run:
    """The Run for @line from what a transport read."""
    out = _lf(stdout)
    err_lines = _lf(stderr).split("\n")
    kept = [ln for ln in err_lines if not CLEAN_VERDICT_RE.match(ln)]
    clean = len(err_lines) - len(kept)
    con = ANSI_RE.sub("", console.decode("utf-8", errors="replace")).replace("\r\n", "\n")
    err = "\n".join(kept)
    if LEAK_MARKER in out + err + con:
        verdict = "leaked"
    elif clean == 1:
        verdict = "clean"
    elif clean > 1:
        verdict = "leaked"   # two teardowns for one line: not a verdict any reader can trust
    else:
        verdict = "none"
    return Run(line=line, outcome=outcome, status=status, stdout=out, stderr=err, console=con,
               verdict=verdict, stdout_state=stdout_state, stderr_state=stderr_state, ms=ms,
               clean_verdicts=clean)
