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

from axltest import Case, Guest, case_params, run_tool_case
from axltest import tool_case as tc

pytestmark = [pytest.mark.guest("plain"),
              pytest.mark.arch("x64", "aa64"), pytest.mark.builds("tools")]

SAMPLE = "AximCode axl-sdk sample\nsecond line has axl in it\nthe quick brown fox\n"
HEXDUMP = ("00000000: 4178 696d 436f 6465 2061 786c 2d73 646b  AximCode axl-sdk\n"
           "00000010: 2073 616d 706c 650a 7365 636f 6e64 206c   sample.second l\n"
           "00000020: 696e 6520 6861 7320 6178 6c20 696e 2069  ine has axl in i\n"
           "00000030: 740a 7468 6520 7175 6963 6b20 6272 6f77  t.the quick brow\n"
           "00000040: 6e20 666f 780a                           n fox.\n")
DMI0 = ("BIOS Information", "1 structure(s) of the requested type")
FILES = {"sample.txt": SAMPLE, "sub/nested.txt": "nested content\n"}

CASES = [
    tc("grep_match", "grep.efi axl sample.txt", 0,
       stdout="AximCode axl-sdk sample\nsecond line has axl in it\n", stderr=""),
    tc("grep_nomatch", "grep.efi zzznope sample.txt", 1, stdout="", stderr=""),
    tc("grep_missing", "grep.efi axl nosuch.txt", 2, stdout="", stderr="grep: cannot open 'nosuch.txt'\n"),
    tc("grep_badargs", "grep.efi", 1, stderr="",
       lines=("grep: missing required argument <pattern>",
              "Usage: grep [flags] <pattern> [<files>...]")),
    # find: a nonexistent path is an error, never printed as if found
    tc("find_existing", "find.efi sample.txt", 0, stdout="sample.txt\n", stderr=""),
    tc("find_missing", "find.efi MIKE", 2, stdout="", stderr="find: 'MIKE': no such file or directory\n"),
    # generic tool failures explain themselves
    tc("hexdump_missing", "hexdump.efi nosuch.txt", 2, stdout="",
       stderr="hexdump: cannot open 'nosuch.txt'\n"),
    tc("cat_missing", "cat.efi nosuch.txt", 2, stdout="", stderr="cat: cannot open 'nosuch.txt'\n"),
    tc("sed_missing", "sed.efi s/a/b/ nosuch.txt", 2, stdout="", stderr="sed: cannot open 'nosuch.txt'\n"),
    # tar -f (GNU/BSD compat): the listing reads the archive the create wrote
    tc("tar_create_f", "tar.efi -cf t.tar sample.txt", 0, stdout="", stderr=""),
    tc("tar_list_f", "tar.efi -tf t.tar", 0, stdout="sample.txt\n", stderr="",
       requires=("tar_create_f",)),
    # dmidecode: records grouped by type; -b / --page accepted, and no hang.
    # The pool's agent runs from the guest's start script, so every line it
    # executes runs with BatchIsActive() TRUE, which suppresses the page break
    # (axl-backend-native.c); the captured lines also go to a file, not the
    # console. Measured: `dmidecode.efi -b` (72 lines) with its output sent to
    # the console instead (?output=console) returned in 145 ms, no keystroke.
    tc("dmi_type0", "dmidecode.efi -t 0", 0, stderr="", lines=DMI0),
    tc("pagebreak_b", "dmidecode.efi -b -t 0", 0, stderr="", lines=DMI0),
    tc("pagebreak_long", "dmidecode.efi --page -t 0", 0, stderr="", lines=DMI0),
    # smoke: common tools run clean
    tc("sysinfo_smoke", "sysinfo.efi arch", 0, stderr=""),
    tc("hexdump_smoke", "hexdump.efi sample.txt", 0, stdout=HEXDUMP, stderr=""),
    tc("cat_smoke", "cat.efi sample.txt", 0, stdout=SAMPLE, stderr=""),
    tc("grep_count", "grep.efi -c axl sample.txt", 0, stdout="2\n", stderr=""),
]


@case_params(CASES)
def test_tool(guest: Guest, axl_build: Path, case: Case) -> None:
    run_tool_case(guest, axl_build, case, CASES, FILES)
