"""sshd alone getting a box online the way `netload -a` would: the firmware's
NICs first, then a crash-safe sweep of the drivers in drivers\\<arch> BESIDE
sshd.efi (or, with none there, on every volume), under the one deadline.

The guests are the shape of a lab server with a USB NIC dongle: the
firmware has an IP stack and a NIC driver, but its NIC cannot get an address
(link down, no lease, three racing for none), and the NIC that is cabled
needs a driver the firmware lacks, which is on the stick. On x64 that NIC is
a ROM-less e1000 whose driver -- iPXE's, cut from QEMU's efi-e1000.rom (the
e1000 fixture) -- is only where the sweep looks (beside sshd, or on the USB
stick). QEMU ships no aarch64 e1000 driver, so on aarch64 the sweep finds no
NIC and each test checks the failure instead; an x64 run without the driver
checks the same failure and then reports a SKIP naming why, never a green
that tested no serving. The dummy candidates are copies of UsbCdcNcm.efi, which
binds no NIC; the companion is sdk/examples' driver.efi, which prints
`PASS: driver-unload` when it is unloaded.

Each `sshd ...` is ONE agent line, judged on its own output, status,
duration, -v phase list and memory verdict. The one exception is the
serial Ctrl-C mid-sweep: it must land between the second dummy and the
last, a window no fixed delay can hit, so that line runs on the console
(its keyboard is the subject) and the key is typed when the console shows
the second dummy tried.

Not tested here: the reverse quarantine direction (a driver sshd's sweep
crashed on is skipped by netload). It needs a driver that resets the box
mid-load and a second boot on the same NVRAM; netload's --_mark seam only
writes the breadcrumb from netload's side. Both sides bind the namespace
through the one net_drvq_init(), which is what makes it one quarantine.

Ported from test-sshd-sweep-{linkdown,nolease,race}-qemu.sh and
lib/sshd-sweep-lib.sh.
"""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path

import pytest

from axltest import Guest, Run
from axltest.run import GuestError
from axltest.shell import wait_for
from axltest.transport import LINE_TIMEOUT_S, SerialTail
from sshdlib import (DEBUG_RE, NAT, NOLOG, NOSTART, SERVING, Checks, E1000, Net, count, err, out,
                     phases, secs)

pytestmark = [pytest.mark.arch("x64", "aa64"),
              pytest.mark.builds("sshd", "tools", "release-drivers", "driver")]

PW = "sweep-pw"
STARTING = "sshd: starting -- bringing up the network (up to 60 s)"
SERVES = f"{SERVING} 10.0.2.15 port 22"
DUMMIES = 20
# What the sweep prints after the e1000 driver wins, every test alike.
E1000_WINS = [
    "trying driver ipxe-e1000.efi",
    "DHCP on NIC 52:54:00:ee:00:01 (up to N s)",
    "driver ipxe-e1000.efi brought NIC 52:54:00:ee:00:01 up with 10.0.2.15",
    "taking over the console",
    "building the server (host key, authorized keys)",
    "listening on port 22",
    NOLOG,
]


def sshd(g: Guest, args: str = f"-v -P {PW}") -> Run:
    return g.run(f"sshd.efi {args}")


def release_driver(build: Path, arch: str, name: str) -> Path:
    return build / "release-drivers" / NAT[arch] / name


def shell_dir(g: Guest) -> str:
    """The working directory as sshd prints it: the Shell upper-cases a
    volume name (the lease names it `fs1:`, sshd prints `FS1:`)."""
    vol, _, rest = g.guest_dir.partition(":")
    return f"{vol.upper()}:{rest.rstrip(chr(92))}"


def stop(check: Checks, g: Guest, label: str) -> Run:
    r = check.ran(f"{label} stop", sshd(g, "stop"), teardowns=2)
    check(f"{label}: stops", out(r, "sshd: stopped") == 1)
    return r


def done(check: Checks, e1000: E1000, arch: str) -> None:
    """The test's verdict: every miss named; then, on x64 without the e1000
    driver, a SKIP naming why -- the failure path ran, the serving one did
    not (the bash test's counted SKIP), so it must not read as green."""
    check.done()
    if e1000.path is None and arch == "X64":
        pytest.skip(f"serving on the swept NIC needs the e1000 driver ({e1000.why})")


def ctrl_c_mid_sweep(check: Checks, g: Guest) -> None:
    """\\cc\\sshd.efi, whose drivers\\<arch> holds twenty dummies: a serial
    Ctrl-C while it sweeps them stops it at once, with its message, before
    the last dummy; nothing is deployed and the Shell runs the next
    command."""
    # Run from \cc, so the Shell finds THAT sshd.efi first.
    check("ctrl-c: cd cc", g.run("cd cc").status == 0)
    tail = SerialTail(g.serial_log)
    tail.mark()
    box: list[Run | BaseException] = []

    def line() -> None:
        try:
            box.append(g.run(f"sshd.efi -v -P {PW}", console=True))
        except BaseException as e:  # handed to the main thread, which fails on it
            box.append(e)

    th = threading.Thread(target=line)
    th.start()
    try:
        wait_for(tail, rf"{DEBUG_RE}trying driver D02\.efi$", 1, 40)
    except GuestError as e:
        check("ctrl-c: the sweep starts on the dummies beside \\cc\\sshd.efi", False, str(e))
    t0 = time.monotonic()
    g.type("\x03")
    try:
        t1 = wait_for(tail, r"^sshd: network bring-up stopped \(Ctrl-C\)$", 1, 15)
        check("ctrl-c: the stop message came at once", int(t1 - t0) <= 3, f"{t1 - t0:.1f} s")
    except GuestError as e:
        check("ctrl-c: the console shows the stop message after the key", False, str(e))
    th.join(timeout=LINE_TIMEOUT_S + 30)
    if th.is_alive():
        # The agent is still busy with the line: every later line would be
        # refused, or answered for the wrong one.
        check("ctrl-c: the sshd line came back after the Ctrl-C", False)
        check.done()
        return
    if isinstance(box[0], BaseException):
        check("ctrl-c: the line came back", False, f"{type(box[0]).__name__}: {box[0]}")
    else:
        r = check.ran("ctrl-c", box[0], ok=False)
        check("ctrl-c: says it is starting, with the deadline",
              count(r, rf"^{re.escape(STARTING)}$") == 1)
        check("ctrl-c: the line says the Ctrl-C stopped the sweep, once",
              count(r, r"^sshd: network bring-up stopped \(Ctrl-C\)$") == 1)
        tried = count(r, rf"{DEBUG_RE}trying driver D[0-9]+\.efi$")
        check(f"ctrl-c: the sweep stopped part-way ({tried} of {DUMMIES} dummies tried)",
              2 <= tried < DUMMIES)
        check("ctrl-c: the launcher then says the server did not start",
              count(r, rf"^{re.escape(NOSTART)}$") == 1)
    check("ctrl-c: the Shell runs the next command", g.run("echo next").stdout == "next\n")
    r = check.ran("ctrl-c status", sshd(g, "status"))
    check("ctrl-c: nothing was deployed", out(r, "sshd: stopped") == 1)
    check("ctrl-c: cd ..", g.run("cd ..").status == 0)


@pytest.mark.guest("sshd_sweep_linkdown")
@pytest.mark.est(26)
def test_sweep_past_a_link_down_nic(sshd_net: Net, guest: Guest, axl_build: Path, axl_arch: str,
                                    e1000: E1000) -> None:
    """A link-down firmware NIC; drivers\\<arch> beside sshd.efi, with a
    netload-drivers.json5 naming Comp.efi as the companion of Aaa.efi and of
    the e1000 driver; `netload --_mark Bbb.efi` leaves the breadcrumb a
    crash would. sshd -v names the drivers directory, the firmware pass, the
    link-down NIC, the companion it co-loads, each driver it tries and the
    quarantined one it skips -- exactly, in order; the companion stays when
    the winner needs it, else is unloaded. First, from \\cc, the serial
    Ctrl-C mid-sweep (ctrl_c_mid_sweep)."""
    check = Checks()
    nat = NAT[axl_arch]
    ncm = release_driver(axl_build, axl_arch, "UsbCdcNcm.efi")
    guest.stage(axl_build / "tools" / "netload.efi")
    guest.stage(axl_build / "driver.efi", f"drivers/{nat}/Comp.efi")
    guest.stage(ncm, f"drivers/{nat}/Aaa.efi")
    guest.stage(ncm, f"drivers/{nat}/Bbb.efi")
    guest.put(f"drivers/{nat}/netload-drivers.json5",
              "{ schema: 1, drivers: [ { name: 'Aaa.efi', requires: [ 'Comp.efi' ] }, "
              "{ name: 'ipxe-e1000.efi', requires: [ 'Comp.efi' ] } ] }\n")
    if e1000.path is not None:
        guest.stage(e1000.path, f"drivers/{nat}/ipxe-e1000.efi")
    guest.stage(axl_build / "tools" / "sshd.efi", "cc/sshd.efi")
    for i in range(1, DUMMIES + 1):
        guest.stage(ncm, f"cc/drivers/{nat}/D{i:02d}.efi")
    g = sshd_net(no_dhcp=True, extra=("netload.efi --clear", "netload.efi --_mark Bbb.efi"))

    ctrl_c_mid_sweep(check, g)

    expect = [
        "bringing up the network (NIC auto, up to 60 s)",
        f"drivers directory: {shell_dir(g)}\\drivers\\{nat}",
        "firmware pass: connecting the firmware's NIC drivers",
        "NIC 52:54:00:aa:00:00 link down -- skipping",
        "firmware pass: no NIC with a link",
        "loaded companion driver Comp.efi",
        "trying driver Aaa.efi",
        "driver Aaa.efi: no NIC with a link -- unloaded",
        "skipping driver Bbb.efi -- quarantined (it crashed a prior run; "
        "'netload --clear' retries it)",
    ]
    if e1000.path is not None:
        r = check.ran("sweep", sshd(g))
        check("sweep: says it is starting, with the deadline", out(r, STARTING) == 1)
        check("sweep: serves on the swept NIC's address", out(r, SERVES) == 1)
        got = phases(r)
        check("sweep: -v names each step, exactly and in order", got == expect + E1000_WINS,
              f"{got}")
        s = check.ran("sweep status", sshd(g, "status"))
        check("sweep: `sshd status` names the address", out(s, "sshd: running on 10.0.2.15") == 1)
        # Comp.efi is a companion of both Aaa.efi (which brings nothing up)
        # and the e1000 driver: loaded once, reused, and kept resident --
        # `sshd stop` stops the server, not the drivers it brought up.
        x = stop(check, g, "sweep")
        check("sweep: the winner's companion stays resident (loaded once, never unloaded)",
              sum(count(y, r"PASS: driver-unload$") for y in (r, s, x)) == 0
              and count(r, rf"{DEBUG_RE}loaded companion driver Comp\.efi$") == 1)
    else:
        r = check.ran("sweep", sshd(g), ok=False)
        check("sweep: says it is starting, with the deadline", out(r, STARTING) == 1)
        check("sweep: with no driver for a cabled NIC, fails saying no NIC has a link",
              err(r, "sshd: no network: no NIC has a link (1 link down)") == 1)
        got = phases(r, "sshd: no network:")
        check("sweep: -v names each step, exactly and in order", got == expect, f"{got}")
        check("sweep: with no winner, the companion is unloaded at the sweep's end",
              count(r, r"PASS: driver-unload$") == 1)
        check("sweep: the launcher then says the server did not start", err(r, NOSTART) == 1)
    done(check, e1000, axl_arch)


@pytest.mark.guest("sshd_sweep_nolease")
@pytest.mark.est(31)
def test_sweep_every_volume_after_no_lease(sshd_net: Net, guest: Guest, axl_build: Path,
                                           axl_arch: str, e1000: E1000) -> None:
    """A link-up firmware NIC no DHCP server answers; nothing beside sshd.efi,
    the drivers on a USB stick: -v shows the firmware NIC's DHCP giving up,
    then the sweep of \\drivers\\<arch> on every volume."""
    check = Checks()
    nat = NAT[axl_arch]
    stick = {f"drivers/{nat}/Zz.efi": release_driver(axl_build, axl_arch, "UsbCdcNcm.efi")}
    if e1000.path is not None:
        stick[f"drivers/{nat}/ipxe-e1000.efi"] = e1000.path
    guest.stage(axl_build / "tools" / "netload.efi")
    expect = [
        "bringing up the network (NIC auto, up to 60 s)",
        f"no drivers directory found -- sweeping \\drivers\\{nat} on every volume",
        "firmware pass: connecting the firmware's NIC drivers",
        "DHCP on NIC 52:54:00:12:00:03 (up to N s)",
        "firmware pass: NIC 52:54:00:12:00:03 got no address",
        "trying driver Zz.efi",
        "driver Zz.efi: no NIC with a link -- unloaded",
    ]
    guest.usb_stick(stick, label="D2")
    g = sshd_net(no_dhcp=True)
    if e1000.path is not None:
        r = check.ran("nolease", sshd(g))
        check("nolease: says it is starting, with the deadline", out(r, STARTING) == 1)
        check("nolease: serves on the swept NIC's address", out(r, SERVES) == 1)
        check("nolease: within the deadline", secs(r.ms) <= 60, f"{r.ms} ms")
        got = phases(r)
        check("nolease: -v shows the firmware NIC's DHCP giving up, then the sweep of every "
              "volume", got == expect + E1000_WINS, f"{got}")
        stop(check, g, "nolease")
    else:
        r = check.ran("nolease", sshd(g), ok=False)
        check("nolease: says it is starting, with the deadline", out(r, STARTING) == 1)
        check("nolease: fails, saying no NIC with a link got a lease",
              err(r, "sshd: no network: no DHCP lease on any NIC with a link (1 tried)") == 1)
        got = phases(r, "sshd: no network:")
        check("nolease: -v shows the firmware NIC's DHCP giving up, then the sweep of every "
              "volume", got == expect, f"{got}")
        check("nolease: the launcher then says the server did not start", err(r, NOSTART) == 1)
    done(check, e1000, axl_arch)


@pytest.mark.guest("sshd_sweep_race")
@pytest.mark.est(30)
def test_three_firmware_nics_dhcp_at_once(sshd_net: Net, guest: Guest, axl_arch: str,
                                          e1000: E1000) -> None:
    """Three link-up firmware NICs no DHCP server answers: -v runs DHCP on the
    three at once -- one DHCP budget, not three -- then sweeps."""
    check = Checks()
    nat = NAT[axl_arch]
    if e1000.path is not None:
        guest.stage(e1000.path, f"drivers/{nat}/ipxe-e1000.efi")
    # The directory beside sshd.efi exists either way (the phase list names
    # it), and an empty one is nothing stage() can send.
    (guest.host_dir / "drivers" / nat).mkdir(parents=True, exist_ok=True)
    g = sshd_net(no_dhcp=True)
    expect = [
        "bringing up the network (NIC auto, up to 60 s)",
        f"drivers directory: {shell_dir(g)}\\drivers\\{nat}",
        "firmware pass: connecting the firmware's NIC drivers",
        "DHCP on NIC 52:54:00:12:00:03 (up to N s)",
        "DHCP on NIC 52:54:00:12:00:04 (up to N s)",
        "DHCP on NIC 52:54:00:12:00:05 (up to N s)",
        "firmware pass: NIC 52:54:00:12:00:05 got no address",
    ]
    if e1000.path is not None:
        r = check.ran("race", sshd(g))
        check("race: says it is starting, with the deadline", out(r, STARTING) == 1)
        check("race: serves on the swept NIC's address", out(r, SERVES) == 1)
        check("race: after one DHCP budget, not three", secs(r.ms) <= 35, f"{r.ms} ms")
        got = phases(r)
        check("race: -v runs DHCP on the three firmware NICs at once, then sweeps",
              got == expect + E1000_WINS, f"{got}")
        stop(check, g, "race")
    else:
        r = check.ran("race", sshd(g), ok=False)
        check("race: says it is starting, with the deadline", out(r, STARTING) == 1)
        check("race: fails, saying no NIC with a link leased",
              err(r, "sshd: no network: no DHCP lease on any NIC with a link (3 tried)") == 1)
        check("race: after one DHCP budget, not three", secs(r.ms) <= 30, f"{r.ms} ms")
        got = phases(r, "sshd: no network:")
        check("race: -v runs DHCP on the three firmware NICs at once", got == expect, f"{got}")
        check("race: the launcher then says the server did not start", err(r, NOSTART) == 1)
    done(check, e1000, axl_arch)
