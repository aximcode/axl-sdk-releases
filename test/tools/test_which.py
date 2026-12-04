"""which: what the UEFI Shell runs for a command name, against real shadowing
on the guest -- files in the working directory and on a `path` this test sets,
an alias, the Shell's own built-in aliases, built-ins, a drive change, a
directory named like a command -- with the exact output and exit status (GNU
which: 0 when every name is found, 1 when one is not, 2 for a usage error).

A file prints as its full path, so the expected text carries the working
directory as the Shell spells it (`%cwd%`, read from the guest), put in where
a row says `{cwd}`. The share is virtio-fs over a Linux directory, which
compares case: the fixtures' extensions are upper case because the Shell
appends ".NSH"/".EFI" so.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from axltest import SDK_VERSION, Case, Guest, case_params, run_tool_case
from axltest import tool_case as tc

pytestmark = [pytest.mark.guest("plain"),
              pytest.mark.arch("x64", "aa64"), pytest.mark.builds("tools")]

FILES = {
    "axlwx.EFI": "x",            # the working directory
    "p1/axlwx.EFI": "x",         # first on the path
    "p2/axlwx.NSH": "echo x\r\n",
    "p2/axlwdir.EFI": "x",
    "axlwdir/keep.txt": "x",     # a directory named like a command
}


def shell_line(name: str, cmd: str, requires: tuple[str, ...] = ()) -> Case:
    """A Shell line a row needs first; it prints nothing and is no AXL app."""
    return Case(name, cmd, 0, stdout="", stderr="", verdict=None, requires=requires)


def found(name: str, cmd: str, stdout: str) -> Case:
    """A which line that finds everything: @stdout, nothing on stderr."""
    return tc(name, cmd, stdout=stdout, stderr="", requires=("set_path",))


AXLWX_FILES = "{cwd}\\p2\\axlwx.NSH\n{cwd}\\axlwx.EFI\n{cwd}\\p1\\axlwx.EFI\n"

# A bundled run shares one guest across the rows, in table order, so a row
# that changes the Shell stays in place for every later row: the alias is set
# just before the one row that wants it and removed right after.
CASES = [
    shell_line("set_path", r"set -v path .\p1\;.\p2"),
    # The extension loop is outermost: a .NSH on the path beats the .EFI in
    # the working directory; -a lists every match in the Shell's order.
    found("first", "which.efi axlwx", "{cwd}\\p2\\axlwx.NSH\n"),
    found("all", "which.efi -a axlwx", AXLWX_FILES),
    # Built-ins, and the Shell's own built-in aliases.
    found("builtins", "which.efi cd ls", "cd: shell built-in\nls: shell built-in\n"),
    found("builtin_alias", "which.efi -a dir", 'dir: alias for "ls"\n'),
    found("drive", "which.efi fs0:", "fs0: change of current filesystem\n"),
    # A directory named like the command is skipped.
    found("directory", "which.efi -a axlwdir", "{cwd}\\p2\\axlwdir.EFI\n"),
    # Not found: said on stderr, status 1 -- even when another name is found.
    tc("missing", "which.efi -a axlwnone", 1, stdout="", stderr="which: axlwnone: not found\n"),
    tc("some_missing", "which.efi cd axlwnone", 1, stdout="cd: shell built-in\n",
       stderr="which: axlwnone: not found\n"),
    tc("no_operand", "which.efi", 2, stdout="",
       stderr="which: missing operand\nTry 'which --help' for more information.\n"),
    tc("version", "which.efi --version", stdout=f"which {SDK_VERSION}\n", stderr=""),
    # An alias comes before every file, and is what runs.
    shell_line("set_alias", 'alias -v axlwx "echo hi there"'),
    tc("alias_all", "which.efi -a axlwx", stderr="", requires=("set_path", "set_alias"),
       stdout='axlwx: alias for "echo hi there"\n' + AXLWX_FILES),
    shell_line("unset_alias", "alias -d axlwx", requires=("set_alias",)),
]


def with_cwd(case: Case, cwd: str) -> Case:
    """@case with `{cwd}` in its stdout replaced by @cwd."""
    return replace(case, stdout=case.stdout.replace("{cwd}", cwd)) if case.stdout else case


@case_params(CASES)
def test_which(guest: Guest, axl_build: Path, case: Case) -> None:
    echo = guest.run("echo %cwd%")
    cwd = echo.stdout.rstrip("\r\n")
    assert echo.status == 0 and cwd.startswith("FS"), f"the guest's %cwd%: {echo.describe()}"
    table = [with_cwd(c, cwd) for c in CASES]
    run_tool_case(guest, axl_build, with_cwd(case, cwd), table, FILES)
