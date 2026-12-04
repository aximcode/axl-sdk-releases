"""cases.py -- table-driven cases: a test file that is nearly pure data.

A Case is one row of the table test-tools-qemu.sh's `tc` built: a name, one
Shell line, and what the line must leave. `case_params(TABLE)` makes each row
its own pytest node (`test_x[<name>]`) with the row's labels as markers;
`run_case(shell, case, TABLE)` runs the row's prerequisites, then the row, and
asserts.

A row that needs another first (tar_list_f reads the archive tar_create_f
writes) names it in `requires`: it is SETUP, run on the row's own guest every
time, never an ordering between nodes -- a node on its own lease must stand
alone, and a bundled run must read the same.

What a row can pin, every one exact:
  rc       the status (%lasterror%); None skips the check
  stdout   the whole stdout (LF line ends); None skips it
  stderr   the whole stderr, the leak verdict line taken out; None skips it
  lines    lines that must each be a whole line of stdout -- for output whose
           rest is not this test's to pin (the firmware's SMBIOS tables)
  console  what the Shell itself printed to the console meanwhile; "" (the
           default) is "nothing": a status the Shell reports in words
           ("Aborted", "is not recognized") fails it
  absent   text that must appear nowhere in the output -- only beside an
           output that is not pinned whole
  verdict  the AXL_APP leak verdict: "clean" (the default) | "none" | None
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol, TypeVar

import pytest

from axltest.run import Run

_F = TypeVar("_F", bound=Callable[..., object])
NAME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-")
SDK_VERSION = (Path(__file__).resolve().parents[2] / "VERSION").read_text().strip()
"""The tree's release version: what every tool's --version prints."""


class Shell(Protocol):
    """What run_case needs of a guest: one line in, one Run out."""

    def run(self, line: str, console: bool = False) -> Run: ...


class ToolShell(Shell, Protocol):
    """What run_tool_case needs: a Shell that files can be staged into."""

    def stage(self, src: Path, dest: str | None = None) -> None: ...

    def put(self, dest: str, text: str) -> None: ...


@dataclass(frozen=True)
class Case:
    """One table row (the module docstring says what each field pins)."""

    name: str
    cmd: str
    rc: int | None = 0
    stdout: str | None = None
    stderr: str | None = None
    lines: tuple[str, ...] = ()
    console: str | None = ""
    absent: tuple[str, ...] = ()
    verdict: str | None = "clean"
    requires: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()


class CaseTableError(ValueError):
    """A table that cannot be run as written; the message names the row."""


def check_table(table: Sequence[Case]) -> dict[str, Case]:
    """The table by name. CaseTableError for a bad or repeated name, a
    `requires` naming no row or forming a cycle, or a bad verdict."""
    by_name: dict[str, Case] = {}
    for c in table:
        if not c.name or not set(c.name) <= NAME_CHARS:
            raise CaseTableError(f"case name {c.name!r}: use [A-Za-z0-9_.-]")
        if c.name in by_name:
            raise CaseTableError(f"case {c.name}: named twice")
        if c.verdict not in ("clean", "none", None):
            raise CaseTableError(f"case {c.name}: verdict {c.verdict!r} is not clean, none or None")
        by_name[c.name] = c
    for c in table:
        for r in c.requires:
            if r not in by_name:
                raise CaseTableError(f"case {c.name}: requires {r}, which is no case")
        _order(c, by_name, [])
    return by_name


def _order(case: Case, by_name: dict[str, Case], chain: list[str]) -> list[Case]:
    """@case's prerequisites, depth first, each once, then @case."""
    if case.name in chain:
        raise CaseTableError(f"case {case.name}: requires itself ({' -> '.join([*chain, case.name])})")
    out: list[Case] = []
    for r in case.requires:
        for p in _order(by_name[r], by_name, [*chain, case.name]):
            if p not in out:
                out.append(p)
    out.append(case)
    return out


def case_params(table: Sequence[Case]) -> Callable[[_F], _F]:
    """Parametrize a test over @table: one node per row, id = the row's name,
    the row's labels as a `labels` marker (CTest labels) -- with the tool:
    labels of every row it requires, whose tools it runs (and run_tool_case
    stages) too, so selecting by a tool's label reaches it."""
    by_name = check_table(table)
    params: list[object] = []
    for c in table:
        pre = [lb for p in _order(c, by_name, [])[:-1] for lb in p.labels
               if lb.partition(":")[0] in STAGED_KINDS]
        labels = list(dict.fromkeys([*c.labels, *pre]))
        params.append(pytest.param(c, id=c.name, marks=[pytest.mark.labels(*labels)] if labels else []))
    return pytest.mark.parametrize("case", params)


def failures(case: Case, run: Run) -> list[str]:
    """Every way @run misses what @case pins, as sentences; empty when it
    meets them all."""
    why: list[str] = []
    if run.outcome != "ran":
        why.append(f"the line did not run (outcome {run.outcome})")
    if case.rc is not None and run.status != case.rc:
        why.append(f"status {run.status} (0x{run.status:X}), want {case.rc}")
    if case.stdout is not None and run.stdout != case.stdout:
        why.append(f"stdout {run.stdout!r}, want {case.stdout!r}")
    if case.stderr is not None and run.stderr != case.stderr:
        why.append(f"stderr {run.stderr!r}, want {case.stderr!r}")
    have = run.stdout.split("\n")
    why += [f"no stdout line {ln!r}" for ln in case.lines if ln not in have]
    if case.console is not None and run.console != case.console:
        why.append(f"console {run.console!r}, want {case.console!r}")
    why += [f"{a!r} in the output" for a in case.absent if a in run.output]
    if case.verdict is not None and run.verdict != case.verdict:
        why.append(f"leak verdict {run.verdict}, want {case.verdict}")
    for st, state in (("stdout", run.stdout_state), ("stderr", run.stderr_state)):
        if state != "captured":
            why.append(f"{st} not all captured ({state})")
    return why


def run_case(shell: Shell, case: Case, table: Iterable[Case]) -> Run:
    """Run @case's prerequisites (each asserted as its own row) and then
    @case on @shell; fail naming every miss. The row's Run is returned."""
    by_name = check_table(list(table))
    run: Run | None = None
    for c in _order(case, by_name, []):
        run = shell.run(c.cmd)
        why = failures(c, run)
        if why:
            role = "" if c is case else f" (setup for {case.name})"
            pytest.fail(f"{c.name}{role}: " + "; ".join(why) + "\n" + run.describe(), pytrace=False)
    assert run is not None
    return run


# The staged-image label kinds, and where each kind's image is built.
STAGED_KINDS = {"tool": Path("tools"), "image": Path(".")}


def _staged_case(kind: str, name: str, cmd: str, rc: int | None, image: str | None,
                 stdout: str | None, stderr: str | None, lines: tuple[str, ...],
                 absent: tuple[str, ...], requires: tuple[str, ...],
                 verdict: str | None = "clean") -> Case:
    if image is None:
        found = re.search(r"([\w-]+)\.efi\b", cmd)
        if found is None:
            raise CaseTableError(f"case {name}: {cmd!r} runs no <name>.efi (say which: image=)")
        image = found.group(1)
    return Case(name, cmd, rc, stdout=stdout, stderr=stderr, lines=lines, absent=absent,
                verdict=verdict, requires=requires, labels=(f"{kind}:{image}",))


def tool_case(name: str, cmd: str, rc: int | None = 0, *, stdout: str | None = None,
              stderr: str | None = None, lines: tuple[str, ...] = (),
              absent: tuple[str, ...] = (), requires: tuple[str, ...] = ()) -> Case:
    """A row whose line runs one tool (`<tool>.efi ...`, or behind a pipe:
    `echo x | <tool>.efi ...`), labelled tool:<tool> for the first such image:
    the label run_tool_case stages it by and CTest selects it by."""
    return _staged_case("tool", name, cmd, rc, None, stdout, stderr, lines, absent, requires)


def image_case(name: str, cmd: str, rc: int | None = 0, *, image: str | None = None,
               stdout: str | None = None, stderr: str | None = None,
               lines: tuple[str, ...] = (), absent: tuple[str, ...] = (),
               requires: tuple[str, ...] = (), verdict: str | None = "clean") -> Case:
    """A tool_case for an image built at the tree's root (a self-test, a
    fixture), labelled image:<name>. @image names it when the line does not
    (a staged script that runs it); such a line runs several images, each with
    its own teardown verdict, so it takes verdict=None and LEAK_MARKER absent."""
    return _staged_case("image", name, cmd, rc, image, stdout, stderr, lines, absent, requires,
                        verdict)


def for_arch(case: Case, arch: str, table: Mapping[str, Mapping[str, Mapping[str, object]]]) -> Case:
    """@case with the fields @table gives it for @arch (X64 or AARCH64)
    replaced -- for output that is the firmware's own (a bus number, an SMBIOS
    version). A row @table does not name is returned as it is."""
    fields = table.get(case.name, {}).get(arch)
    return replace(case, **fields) if fields else case


def tool_of(case: Case) -> str:
    """The tool a tool_case row runs."""
    return next(lb for lb in case.labels if lb.startswith("tool:")).removeprefix("tool:")


def _staged(case: Case) -> set[Path]:
    """The images @case's labels stage, relative to the build tree."""
    out: set[Path] = set()
    for lb in case.labels:
        kind, _, img = lb.partition(":")
        if kind in STAGED_KINDS:
            out.add(STAGED_KINDS[kind] / f"{img}.efi")
    return out


def run_tool_case(shell: ToolShell, build: Path, case: Case, table: Iterable[Case],
                  files: Mapping[str, str] | None = None) -> Run:
    """run_case for tool_case and image_case rows: stage from @build exactly the
    images @case and its prerequisites run (tools/ for a tool, the root for an
    image) -- so each case's observed record names its own images alone and a
    change to one selects just its cases (docs/AXL-Test-Phase2-Design.md
    §4.1.3) -- put @files, then run."""
    rows = list(table)
    for rel in sorted({rel for c in _order(case, check_table(rows), []) for rel in _staged(c)}):
        shell.stage(build / rel)
    for dest, text in (files or {}).items():
        shell.put(dest, text)
    return run_case(shell, case, rows)
