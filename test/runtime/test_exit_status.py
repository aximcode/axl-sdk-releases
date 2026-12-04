"""axl_set_exit_status sets the Shell's %lasterror% to a caller-chosen,
VERBATIM status: the self-test arms argv[1] (hex) and returns a NONZERO rc,
which the runtime would otherwise collapse to EFI_ABORTED (0x15). 0x34 is a
consumer's parity case (no rc collapse produces it), 0x0 an armed success
overriding the rc, 0xff any byte. Both runtimes: the --minimal-runtime entry
returns from main instead of calling axl_exit, and that path once ignored the
armed status while the full one passed. Ported from test-exit-status-qemu.sh
(six booted guests there; here six rows on one lease, on both arches).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from axltest import Case, Guest, case_params, run_tool_case
from axltest.cases import image_case

pytestmark = [pytest.mark.guest("plain"),
              pytest.mark.arch("x64", "aa64"),
              pytest.mark.builds("exit-status-selftest", "exit-status-selftest-minimal")]

CASES = [image_case(f"{runtime}_{arg}", f"{image}.efi {arg}", int(arg, 16), stderr="",
                    stdout=f"exit-status-selftest: arming 0x{arg}, returning rc=1\n")
         for runtime, image in (("full", "exit-status-selftest"),
                                ("minimal", "exit-status-selftest-minimal"))
         for arg in ("34", "0", "ff")]


@case_params(CASES)
def test_exit_status(guest: Guest, axl_build: Path, case: Case) -> None:
    run_tool_case(guest, axl_build, case, CASES)
