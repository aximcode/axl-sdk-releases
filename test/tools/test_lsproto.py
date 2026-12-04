"""lsproto names protocols by their canonical spec identifiers (EFI_*_PROTOCOL),
resolving name -> GUID (-p), carrying the full dictionary (-a, present or not)
and emitting JSON (-j). Ported from test-lsproto-qemu.sh.

The GUIDs are spec-assigned, identical on every arch and firmware. A row that
prints a handle count names EFI_HII_DATABASE_PROTOCOL: a firmware singleton,
one handle on every boot, so even the count column is exact.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from axltest import SDK_VERSION, Case, Guest, case_params, run_tool_case
from axltest import tool_case as tc

pytestmark = [pytest.mark.guest("plain"),
              pytest.mark.arch("x64", "aa64"), pytest.mark.builds("tools")]

HII = "EFI_HII_DATABASE_PROTOCOL"
HII_GUID = "ef9fc172-a1b2-4693-b327-6d32fc416042"
TCP4 = '{"name":"EFI_TCP4_PROTOCOL","guid":"65530bc7-a359-410f-b010-5aadc7ec2b62"}'

CASES = [
    # present view: name (44 wide), GUID, handle count -- the count column is
    # what tells it from the -p header
    tc("present", f"lsproto.efi {HII}", stdout=f"{HII:<44} {HII_GUID}  1\n", stderr=""),
    # -p resolves a spec NAME to its GUID and its handles
    tc("by_name", f"lsproto.efi -p {HII}", stdout=f"{HII}  {HII_GUID}\n1 handle\n  [0]\n", stderr=""),
    # -a is the whole dictionary: TCP4 is named though nothing installs it on a bare boot
    tc("dictionary", "lsproto.efi -j -a EFI_TCP4_PROTOCOL", stdout=f"[{TCP4}]\n", stderr=""),
    tc("by_name_json", f"lsproto.efi -j -p {HII}", stderr="",
       stdout=f'{{"name":"{HII}","guid":"{HII_GUID}","count":1,"handles":[{{"index":0}}]}}\n'),
    tc("version", "lsproto.efi --version", stdout=f"lsproto {SDK_VERSION}\n", stderr=""),
]


@case_params(CASES)
def test_lsproto(guest: Guest, axl_build: Path, case: Case) -> None:
    run_tool_case(guest, axl_build, case, CASES)
