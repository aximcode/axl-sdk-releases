"""AxlNet against a live NIC (the plain guest's virtio-net: on AARCH64 OVMF's
VirtioNetDxe -> SNP; on X64 the NIC's iPXE option ROM, which OVMF binds ahead
of VirtioNetDxe, -> NII3.1): the DHCP-lease / reverse-DNS primitives of
AxlTestNet's net-diag mode, and netinfo's driver-selection accessors (the
per-NIC bound driver and its bus location with the MAC tail trimmed, `try`
on a driver that cannot be found, `list-bundle`). Ported from
test-netdiag-qemu.sh and test-nic-qemu.sh. The iPXE-load-last, OEM child
handle and MediaPresent quirks are real-hardware-only and not asserted.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from axltest import Case, Guest, case_params, run_tool_case
from axltest.cases import for_arch, image_case
from axltest import tool_case as tc

pytestmark = [pytest.mark.guest("plain"),
              pytest.mark.arch("x64", "aa64"), pytest.mark.builds("tests", "tools")]

CASES = [
    # the bash test's two checks, and the footer: its count fails a dropped check
    # (stderr is AxlTestNet's timestamped log, its WARNs the negative checks')
    image_case("net_diag", "AxlTestNet.efi net-diag",
               lines=("PASS: dhcp-lease: address == 10.0.2.15 (SLIRP lease)",
                      "PASS: dhcp-lease: router == 10.0.2.2 (SLIRP gateway)",
                      "=== net-diag Results: 38 passed, 0 failed ==="), absent=("FAIL:",)),
    # the bus location is anchored on PCI topology, its MAC tail trimmed off
    tc("nic_list", "netinfo.efi -v list", stderr="", absent=("MAC(",)),
    tc("nic_try_missing", "netinfo.efi try axl-no-such-nic-driver-xyz.efi", 1, stderr="",
       stdout="Trying driver: axl-no-such-nic-driver-xyz.efi\n  not found on the driver search path\n"),
    tc("nic_list_bundle", "netinfo.efi list-bundle", stderr=""),
]
# What the firmware binds, and where: each arch's own (with the line both share).
IFACE = "  0    52:54:00:12:34:56  UP     10.0.2.15        1500"
ARCH = {
    "nic_list": {
        # the driver line is X64_IPXE_DRIVER's, checked in the test below
        "X64": {"lines": (IFACE, "         bus=PciRoot(0x0)/Pci(0x3,0x0)")},
        "AARCH64": {"lines": (IFACE, "  NIC[0] [SNP] driver=Virtio PCI Driver",
                              "         bus=PciRoot(0x0)/Pci(0x4,0x0)")},
    },
    "nic_list_bundle": {
        "X64": {"lines": ("=== Driver Bundle (drivers/x64/) ===", "  (no drivers staged)")},
        "AARCH64": {"lines": ("=== Driver Bundle (drivers/aa64/) ===", "  (no drivers staged)")},
    },
}


# X64's driver is the iPXE option ROM, and its image name is the ROM BUILD's:
# iPXE names an image by PCI id (QEMU's bundled efi-virtio.rom, AlmaLinux's
# ipxe-roms-qemu) or by driver (Debian/Ubuntu's ipxe-qemu). Which build a host
# installs is install-ipxe-roms.sh's business and test-qemu-ipxe-rom.sh's
# check; here either name is netinfo reporting the ROM correctly. Exactly one
# of these whole lines; any other name fails.
X64_IPXE_DRIVER = ("  NIC[0] [NII3.1] driver=1af41000.efidrv",
                   "  NIC[0] [NII3.1] driver=virtio-net.efidrv")


@case_params(CASES)
def test_net_live(guest: Guest, axl_build: Path, axl_arch: str, case: Case) -> None:
    run = run_tool_case(guest, axl_build, for_arch(case, axl_arch, ARCH), CASES)
    if case.name == "nic_list" and axl_arch == "X64":
        lines = run.stdout.splitlines()
        named = sorted({ln for ln in lines if ln.startswith("  NIC[0] ")})
        if len(named) != 1 or named[0] not in X64_IPXE_DRIVER:
            pytest.fail(f"nic_list: want one NIC[0] line, one of {X64_IPXE_DRIVER}; "
                        f"got {named}")
