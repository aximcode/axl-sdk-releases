"""The CLI tools' exit-code and failure-path contract, on the modern EDK2
Shell: a small-int status (%lasterror%), never the EFI_ABORTED collapse,
and a failure that says why. Ported from test-tools-qemu.sh's modern-shell
battery; its legacy-shell (Shell106) and mkrd halves stay in that script.

Each tool is invoked as `<tool>.efi`, so the TOOL's exit code and message are
under test, not the Shell's own handling of a bare name. Exit convention: 0
success, 1 a negative result (no match, a usage error), 2 trouble (a file it
could not open).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from axltest import Case, Guest, case_params, run_case

pytestmark = [pytest.mark.module("tools"), pytest.mark.guest("plain"),
              pytest.mark.arch("x64", "aa64"), pytest.mark.builds("tools")]

SAMPLE = "AximCode axl-sdk sample\nsecond line has axl in it\nthe quick brown fox\n"
HEXDUMP = ("00000000: 4178 696d 436f 6465 2061 786c 2d73 646b  AximCode axl-sdk\n"
           "00000010: 2073 616d 706c 650a 7365 636f 6e64 206c   sample.second l\n"
           "00000020: 696e 6520 6861 7320 6178 6c20 696e 2069  ine has axl in i\n"
           "00000030: 740a 7468 6520 7175 6963 6b20 6272 6f77  t.the quick brow\n"
           "00000040: 6e20 666f 780a                           n fox.\n")
DMI0 = ("BIOS Information", "1 structure(s) of the requested type")


def tc(name: str, rc: int, cmd: str, *, stdout: str | None = None, stderr: str | None = None,
       lines: tuple[str, ...] = (), requires: tuple[str, ...] = ()) -> Case:
    """A row, labelled with its tool (tool:grep)."""
    return Case(name, cmd, rc, stdout=stdout, stderr=stderr, lines=lines, requires=requires,
                labels=(f"tool:{cmd.split('.', 1)[0]}",))


CASES = [
    tc("grep_match", 0, "grep.efi axl sample.txt",
       stdout="AximCode axl-sdk sample\nsecond line has axl in it\n", stderr=""),
    tc("grep_nomatch", 1, "grep.efi zzznope sample.txt", stdout="", stderr=""),
    tc("grep_missing", 2, "grep.efi axl nosuch.txt", stdout="", stderr="grep: cannot open 'nosuch.txt'\n"),
    tc("grep_badargs", 1, "grep.efi", stderr="",
       lines=("grep: missing required argument <pattern>",
              "Usage: grep [flags] <pattern> [<files>...]")),
    # find: a nonexistent path is an error, never printed as if found
    tc("find_existing", 0, "find.efi sample.txt", stdout="sample.txt\n", stderr=""),
    tc("find_missing", 2, "find.efi MIKE", stdout="", stderr="find: 'MIKE': no such file or directory\n"),
    # generic tool failures explain themselves
    tc("hexdump_missing", 2, "hexdump.efi nosuch.txt", stdout="",
       stderr="hexdump: cannot open 'nosuch.txt'\n"),
    tc("cat_missing", 2, "cat.efi nosuch.txt", stdout="", stderr="cat: cannot open 'nosuch.txt'\n"),
    tc("sed_missing", 2, "sed.efi s/a/b/ nosuch.txt", stdout="", stderr="sed: cannot open 'nosuch.txt'\n"),
    # tar -f (GNU/BSD compat): the listing reads the archive the create wrote
    tc("tar_create_f", 0, "tar.efi -cf t.tar sample.txt", stdout="", stderr=""),
    tc("tar_list_f", 0, "tar.efi -tf t.tar", stdout="sample.txt\n", stderr="",
       requires=("tar_create_f",)),
    # dmidecode: records grouped by type; -b / --page accepted, and no hang.
    # The pool's agent runs from the guest's start script, so every line it
    # executes runs with BatchIsActive() TRUE, which suppresses the page break
    # (axl-backend-native.c); the captured lines also go to a file, not the
    # console. Measured: `dmidecode.efi -b` (72 lines) with its output sent to
    # the console instead (?output=console) returned in 145 ms, no keystroke.
    tc("dmi_type0", 0, "dmidecode.efi -t 0", stderr="", lines=DMI0),
    tc("pagebreak_b", 0, "dmidecode.efi -b -t 0", stderr="", lines=DMI0),
    tc("pagebreak_long", 0, "dmidecode.efi --page -t 0", stderr="", lines=DMI0),
    # smoke: common tools run clean
    tc("sysinfo_smoke", 0, "sysinfo.efi arch", stderr=""),
    tc("hexdump_smoke", 0, "hexdump.efi sample.txt", stdout=HEXDUMP, stderr=""),
    tc("cat_smoke", 0, "cat.efi sample.txt", stdout=SAMPLE, stderr=""),
    tc("grep_count", 0, "grep.efi -c axl sample.txt", stdout="2\n", stderr=""),
]


def tool_of(case: Case) -> str:
    """The tool a row runs: its tool:<name> label (tc)."""
    return next(lb for lb in case.labels if lb.startswith("tool:")).removeprefix("tool:")


def stage_for(guest: Guest, build: Path, case: Case) -> Guest:
    """@guest with the tools @case (and the rows it requires) runs, and the
    fixtures, in its share. Only those tools: each case's observed record then
    names its own tool alone, so a change to one tool selects just its cases
    (docs/AXL-Test-Phase2-Design.md §4.1.3). Bundled, a tool an earlier case
    staged is not sent again (Guest.stage), so one lease costs no more."""
    by_name = {c.name: c for c in CASES}
    for t in sorted({tool_of(c) for c in (case, *(by_name[r] for r in case.requires))}):
        guest.stage(build / "tools" / f"{t}.efi")
    guest.put("sample.txt", SAMPLE)
    guest.put("sub/nested.txt", "nested content\n")
    return guest


@case_params(CASES)
def test_tool(guest: Guest, axl_build: Path, case: Case) -> None:
    run_case(stage_for(guest, axl_build, case), case, CASES)
