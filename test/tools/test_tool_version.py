"""Every tool reports the SDK release version uniformly, so a field report says
which build it is: `--version` (and `-V`) prints "<tool> <VERSION>", and `-h` /
`--help` heads its help "<tool> <VERSION> - <tagline>". Ported from
test-tool-version-qemu.sh and test-tool-help-qemu.sh.

The version rows come from the `tools` goal (cmake/AxlGoals.cmake), so a tool
added there gets a row without anyone remembering to write one.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from axltest import SDK_VERSION, Case, Guest, case_params, run_tool_case
from axltest import tool_case as tc
from axltest.cases import for_arch

pytestmark = [pytest.mark.guest("plain"),
              pytest.mark.arch("x64", "aa64"), pytest.mark.builds("tools")]

GOALS = Path(__file__).resolve().parents[2] / "cmake" / "AxlGoals.cmake"
# Resident drivers staged in tools/: loaded, never run, so no argument path.
DRIVERS = {"kbtune-drv", "SftpServer"}
# The name a tool's --version line carries where it is not the file's stem.
NAME = {"sshd-full": "sshd"}


def goal_tools() -> list[str]:
    """The tools/<name>.efi images the `tools` goal builds."""
    goal = re.search(r"axl_goal\(tools IMAGES (.*?)\)", GOALS.read_text(), re.S)
    assert goal, f"{GOALS}: no tools goal"
    return re.findall(r"\btools/([\w-]+)\.efi", goal.group(1))


def help_rows(tool: str, tagline: str) -> list[Case]:
    want = f"{tool} {SDK_VERSION} - {tagline}"
    return [tc(f"{tool}{flag}", f"{tool}.efi {flag}", lines=(want,), absent=("invalid option",))
            for flag in ("-h", "--help")]


HELP = {
    "ata": "List ATA/SATA devices with identity + SMART health",
    "nvme": "List NVMe controllers with identity, SMART health + namespaces",
    "scsi": "List SCSI/SAS logical units with identity, capacity + health",
    "smart": "Scan all storage (NVMe/ATA/SCSI) for normalized health",
    "kbtune": "Interactive keyboard debounce tuner (needs a GOP console)",
    "axbench": "AP task-pool micro-benchmark",
    "sed": "Stream editor (POSIX sed + common GNU extensions)",
    "fbcon": "Framebuffer console take-over (resident driver)",
    "fwtool": "Firmware image (.fd / SPI) FV/FFS explorer",
}

CASES = [
    *(tc(f"{t}--version", f"{t}.efi --version", stdout=f"{NAME.get(t, t)} {SDK_VERSION}\n", stderr="")
      for t in goal_tools() if t not in DRIVERS),
    tc("mkrd-V", "mkrd.efi -V", stdout=f"mkrd {SDK_VERSION}\n", stderr=""),
    # dmidecode's old -V (the SMBIOS spec version) moved here: the firmware's
    # version, each arch's own (ARCH), never the tool's
    tc("dmidecode--smbios-version", "dmidecode.efi --smbios-version", stderr=""),
    *(row for tool, tagline in HELP.items() for row in help_rows(tool, tagline)),
]


# What each arch's firmware reports (OVMF, ArmVirt).
ARCH = {"dmidecode--smbios-version": {"X64": {"stdout": "SMBIOS 2.8 present.\n"},
                                      "AARCH64": {"stdout": "SMBIOS 3.0 present.\n"}}}


@case_params(CASES)
def test_tool_version(guest: Guest, axl_build: Path, axl_arch: str, case: Case) -> None:
    run_tool_case(guest, axl_build, for_arch(case, axl_arch, ARCH), CASES)
