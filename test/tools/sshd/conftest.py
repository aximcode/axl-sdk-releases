"""The sshd tests' own fixture: the launcher's guest, its network brought up
the way lib/sshd-lib.sh's sshd_boot brought it up, as agent lines (guest.run).
Every test here leases a class of its own (its NICs: link down, no lease, two
leases, ...), so the machine is the class's.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from axltest import Guest
from axltest.plugin import TREE
from axltest.run import HEAP_CORRUPT_RE, LEAK_MARKER
from sshdlib import E1000, Net


@pytest.fixture
def sshd_net(guest: Guest, axl_build: Path) -> Net:
    """A setter-up: stage sshd and the two tools the bring-up runs, connect
    the drivers, DHCP eth0 (unless @no_dhcp; waiting with @dhcp_wait), run
    @extra, and put @conf as sshd.conf."""
    def net(*, no_dhcp: bool = False, dhcp_wait: str = "netinfo.efi wait",
            extra: Sequence[str] = (), conf: str | None = None) -> Guest:
        for tool in ("sshd", "sleep", "netinfo"):
            guest.stage(axl_build / "tools" / f"{tool}.efi")
        if conf is not None:
            guest.put("sshd.conf", conf)
        # The Shell refuses `connect -r` under any redirect, and the agent
        # captures by one (edk2 UpdateStdInStdOutStdErr): to the console.
        steps = [("connect -r", True), ("sleep.efi 1", False)]
        if not no_dhcp:
            steps += [("ifconfig -s eth0 dhcp", False), (dhcp_wait, False)]
        steps += [(ln, False) for ln in extra]
        for line, console in steps:
            r = guest.run(line, console=console)
            # end_boot judged every program of the boot: each bring-up line
            # ran, succeeded (a DHCP wait that got no address fails here, not
            # later for a reason nobody can read), leaked nothing, and
            # corrupted no heap.
            bad = [ln for ln in r.output.split("\n") if HEAP_CORRUPT_RE.search(ln)]
            if r.outcome != "ran" or r.status != 0 or LEAK_MARKER in r.output or bad:
                pytest.fail(f"a bring-up line failed: {r.describe()}", pytrace=False)
        return guest
    return net


# Where a QEMU install keeps the ROM, after the one beside the QEMU on PATH.
E1000_ROMS = (Path("/usr/share/qemu/efi-e1000.rom"), Path("/usr/share/ipxe/qemu/efi-e1000.rom"))
ROM_CUTTER = TREE / "test" / "integration" / "lib" / "efi-rom-image.py"


def find_qemu_x64() -> Path | None:
    """scripts/axl-common.sh find_qemu X64's answer: $QEMU_DIR's, PATH's, then
    the legacy custom build's -- each only when it is executable."""
    name = "qemu-system-x86_64"
    tiers = [Path(os.environ["QEMU_DIR"]) / name] if os.environ.get("QEMU_DIR") else []
    on_path = shutil.which(name)
    tiers += [Path(on_path)] if on_path else []
    tiers.append(Path.home() / "projects" / "qemu" / "install" / "bin" / name)
    return next((q for q in tiers if q.is_file() and os.access(q, os.X_OK)), None)


def _e1000(arch: str, work: Path) -> E1000:
    if arch != "X64":
        return E1000(None, "QEMU ships no aarch64 e1000 driver")
    qemu = find_qemu_x64()
    beside = (qemu.parent.parent / "share" / "qemu" / "efi-e1000.rom",) if qemu else ()
    roms = (*beside, *E1000_ROMS)
    rom = next((r for r in roms if r.is_file()), None)
    if rom is None:
        return E1000(None, "no efi-e1000.rom beside QEMU or in /usr/share")
    payload, out = work / "e1000.payload", work / "ipxe-e1000.efi"
    cut = subprocess.run([sys.executable, "-I", str(ROM_CUTTER), str(rom), "8664", str(payload)],
                         capture_output=True, text=True, check=False)
    if cut.returncode != 0:
        return E1000(None, f"cannot cut the EFI image from {rom}: {cut.stderr.strip()}")
    if cut.stdout.strip() == "raw":
        shutil.copyfile(payload, out)
        return E1000(out, "")
    if shutil.which("TianoCompress") is None:
        return E1000(None, f"no TianoCompress to expand {rom}'s driver")
    if subprocess.run(["TianoCompress", "-d", "--uefi", "-o", str(out), str(payload)],
                      capture_output=True, check=False).returncode != 0:
        return E1000(None, f"TianoCompress could not expand {rom}'s driver")
    return E1000(out, "")


@pytest.fixture(scope="session")
def e1000(axl_arch: str, axl_build: Path) -> E1000:
    """The e1000 driver, or why there is none. Under CI an x64 run without it
    FAILS: the lease it exists for must run there (e1000_required_in_ci).
    Cut into the build tree, so the staged file has the same path every
    session and the skip cache can re-hash it."""
    work = axl_build / "fixtures" / "e1000"
    work.mkdir(parents=True, exist_ok=True)
    d = _e1000(axl_arch, work)
    if d.path is None and axl_arch == "X64" and "true" in (os.environ.get("CI"),
                                                           os.environ.get("GITHUB_ACTIONS")):
        pytest.fail(f"the e1000 driver fixture: {d.why} (CI must run the lease)", pytrace=False)
    return d
