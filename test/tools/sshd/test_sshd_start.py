"""sshd's launcher bringing up the network, on machines built to defeat it:
every NIC's link down, one link down, no NIC at all, no DHCP lease, two
leases racing, two NICs leased. Each test leases its own class (axlvmpool.toml:
the off-network sshd classes only axlvmpool serves) and runs each `sshd ...`
as ONE agent line, judging that line alone: its captured output (the
launcher's and the service driver's), how long it took (a link wait is not a
DHCP), its -v phase list, and its own memory verdict.

Ported from test-sshd-start-{alldown,linkdown,nonic,nolease,race,two}-qemu.sh,
which typed the same lines at the pooled classes' console and read the boot
log. The serial Ctrl-C is still typed on the serial line, while its line runs.
"""
from __future__ import annotations

import re
import threading
import time

import pytest

from axltest import Guest, Run
from sshdlib import (DEBUG_RE, LOG_PFX, NAT, NOLOG, NOSTART, PW, SERVING, STARTING, STARTING25,
                     Checks, Net, count, err, err_re, ifconfig_policy, out, phases, secs)

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.builds("sshd", "tools")]


def sshd(guest: Guest, args: str) -> Run:
    return guest.run(f"sshd.efi {args}")


@pytest.mark.guest("sshd_nonet_alldown")
@pytest.mark.est(27)
def test_every_link_down(sshd_net: Net) -> None:
    check = Checks()
    g = sshd_net(dhcp_wait="sleep.efi 3")
    r = check.ran("alldown", sshd(g, f"-P {PW}"), ok=False)
    check("alldown: says it is starting, with the deadline", out(r, STARTING) == 1)
    check("alldown: fails, saying no NIC has a link",
          err(r, "sshd: no network: no NIC has a link (2 link down)") == 1)
    check("alldown: at once -- the link wait, not DHCP", secs(r.ms) <= 10, f"{r.ms} ms")
    check("alldown: the launcher then says the server did not start", err(r, NOSTART) == 1)
    r = check.ran("alldown -n 1", sshd(g, f"-n 1 -P {PW}"), ok=False)
    check("alldown: -n 1 with its link down names that NIC",
          err(r, "sshd: no network: NIC 1 (52:54:00:aa:00:01) has no link") == 1)
    check.done()


@pytest.mark.guest("sshd_nonet_linkdown")
@pytest.mark.est(18)
def test_one_link_down_is_skipped(sshd_net: Net) -> None:
    check = Checks()
    g = sshd_net(dhcp_wait="sleep.efi 3")
    r = check.ran("linkdown", sshd(g, f"-v -P {PW}"))
    check("linkdown/skip: serves on the link-up NIC's address", out(r, f"{SERVING} 10.0.2.15 port 22") == 1)
    check("linkdown/skip: without waiting on the link-down NIC", secs(r.ms) <= 10, f"{r.ms} ms")
    check("linkdown/skip: -v names the link-down NIC and skips it",
          err_re(r, rf"{DEBUG_RE}NIC 52:54:00:aa:00:00 link down -- skipping$") == 1)
    check("linkdown/skip: -v names the NIC it runs DHCP on",
          err_re(r, rf"{DEBUG_RE}DHCP on NIC 52:54:00:bb:00:01 \(up to 1[0-5] s\)$") == 1)
    r = check.ran("linkdown stop", sshd(g, "stop"), teardowns=2)
    check("linkdown: stops", out(r, "sshd: stopped") == 1)
    check.done()


@pytest.mark.guest("sshd_nonet_nonic")
@pytest.mark.est(36)
def test_no_nic(sshd_net: Net, axl_arch: str) -> None:
    check = Checks()
    # No DHCP: the class has no NIC, so `ifconfig -s eth0 dhcp` can only fail
    # (the bash test ran it anyway, ignoring that).
    g = sshd_net(no_dhcp=True)
    r = check.ran("nonic", sshd(g, f"-v -P {PW}"), ok=False)
    check("nonic: fails with the no-network message, naming what it searched",
          err(r, "sshd: no network: no NIC driver produced an interface (searched the firmware "
                 f"and \\drivers\\{NAT[axl_arch]} on every volume)") == 1)
    check("nonic: after the link wait, not a DHCP", secs(r.ms) <= 8, f"{r.ms} ms")
    got = phases(r, "sshd: no network:")
    want = ["bringing up the network (NIC auto, up to 60 s)",
            f"no drivers directory found -- sweeping \\drivers\\{NAT[axl_arch]} on every volume",
            "firmware pass: connecting the firmware's NIC drivers",
            "firmware pass: no NIC with a link"]
    check("nonic: -v names the drivers it would sweep, the firmware pass and its result",
          got == want, f"{got}")
    r = check.ran("nonic/options", sshd(g, f"-P {'!' * 1500}"), ok=False)
    check("nonic/options: options over the LoadOptions limit are refused, naming the cause",
          err_re(r, r"\[ERROR\] +service: service 'sshd': its options \(URL-encoded\) do not fit the "
                   r"4096-byte LoadOptions -- shorten a long path or string option$") == 1)
    check("nonic/options: the launcher then says the server did not start", err(r, NOSTART) == 1)
    check.done()


@pytest.mark.guest("sshd_nolease")
@pytest.mark.est(53)
def test_no_lease(sshd_net: Net, axl_arch: str) -> None:
    check = Checks()
    g = sshd_net(no_dhcp=True, conf="AxlNetworkTimeout 25\r\n")

    def policy_is(label: str, want: str) -> None:
        out = g.run("ifconfig -l eth0").stdout
        check(label, sum(1 for ln in out.split("\n") if re.match(rf"^policy +: {want}$", ln)) == 1, out)

    r = check.ran("nolease/-T", sshd(g, "-T"))
    check("nolease/-T: AxlNetworkTimeout is sshd.conf's 25 s", out(r, "axlnetworktimeout 25") == 1)
    r = check.ran("nolease/timeout", sshd(g, f"-v -P {PW}"), ok=False)
    check("nolease/timeout: says it is starting, with sshd.conf's deadline", out(r, STARTING25) == 1)
    check("nolease/timeout: gives up, saying no NIC with a link leased",
          err(r, "sshd: no network: no DHCP lease on any NIC with a link (2 tried)") == 1)
    check("nolease/timeout: after the one DHCP budget, not one per NIC: 14-24 s",
          14 <= secs(r.ms) <= 24, f"{r.ms} ms")
    check("nolease/timeout: the launcher then says the server did not start", err(r, NOSTART) == 1)
    got = phases(r, "sshd: no network:")
    want = ["bringing up the network (NIC auto, up to 25 s)",
            f"no drivers directory found -- sweeping \\drivers\\{NAT[axl_arch]} on every volume",
            "firmware pass: connecting the firmware's NIC drivers",
            "DHCP on NIC 52:54:00:12:00:03 (up to N s)",
            "DHCP on NIC 52:54:00:12:00:04 (up to N s)",
            "firmware pass: NIC 52:54:00:12:00:04 got no address"]
    check("nolease/timeout: -v named the drivers it would sweep, the firmware pass and each NIC "
          "it ran DHCP on, in order", got == want, f"{got}")
    check("nolease/timeout: both DHCPs share the one 15 s budget",
          err_re(r, rf"{DEBUG_RE}DHCP on NIC 52:54:00:12:00:0[34] \(up to 15 s\)$") == 2)
    check("nolease/timeout: the Shell runs the next command", g.run("echo next").stdout == "next\n")
    r = check.ran("nolease/timeout status", sshd(g, "status"))
    check("nolease/timeout: nothing was deployed", out(r, "sshd: stopped") == 1)
    policy_is("nolease/timeout: the DHCP it started is stopped (policy static again)", "static")
    r = check.ran("nolease/cut", sshd(g, f"-v --net-timeout 10 -P {PW}"), ok=False)
    check("nolease/cut: says it is starting, with --net-timeout's deadline",
          out(r, "sshd: starting -- bringing up the network (up to 10 s)") == 1)
    check("nolease/cut: --net-timeout 10 gives up at its deadline, with its message",
          err(r, "sshd: network bring-up timed out after 10 s") == 1)
    check("nolease/cut: after 9-15 s", 9 <= secs(r.ms) <= 15, f"{r.ms} ms")
    cut = [ln for ln in phases(r, "sshd: network bring-up timed out", raw=True)
           if re.match(r"^DHCP on NIC 52:54:00:12:00:0[34] \(up to (9|10) s\)$", ln)]
    check("nolease/cut: both DHCPs were cut to what the deadline left", len(cut) == 2, f"{cut}")
    policy_is("nolease/cut: the DHCP it started is stopped (policy static again)", "static")
    # The serial Ctrl-C: typed on the serial line while the line runs, ~3 s
    # into the bring-up (the bash test waited for "starting", then 3 s). Under
    # the agent nothing can watch the line's output while it runs, so the
    # line itself must show the Ctrl-C landed DURING the bring-up: -v, both
    # DHCPs named before the stop, and most of the line spent before the
    # keypress -- or it would prove only that an early Ctrl-C is honoured.
    box: list[Run] = []
    th = threading.Thread(target=lambda: box.append(sshd(g, f"-v -P {PW}")))
    th.start()
    time.sleep(3.5)
    t0 = time.monotonic()
    g.type("\x03")
    th.join(timeout=90)
    t1 = time.monotonic()
    check("nolease/ctrl-c: the line came back", bool(box))
    if box:
        r = check.ran("nolease/ctrl-c", box[0], ok=False)
        check("nolease/ctrl-c: says it is starting, with sshd.conf's deadline", out(r, STARTING25) == 1)
        before = [ln for ln in phases(r, "sshd: network bring-up stopped", raw=True)
                  if re.match(r"^DHCP on NIC 52:54:00:12:00:0[34] \(up to [0-9]+ s\)$", ln)]
        check("nolease/ctrl-c: both DHCPs were running when the Ctrl-C landed", len(before) == 2,
              f"{before}")
        check("nolease/ctrl-c: the line ran >= 2.5 s before the Ctrl-C",
              r.ms - (t1 - t0) * 1000 >= 2500, f"line {r.ms} ms, {t1 - t0:.1f} s after the key")
        check("nolease/ctrl-c: a serial Ctrl-C stops the bring-up, with its message",
              err(r, "sshd: network bring-up stopped (Ctrl-C)") == 1)
        check("nolease/ctrl-c: at once", int(t1 - t0) <= 3, f"{t1 - t0:.1f} s")
        check("nolease/ctrl-c: the launcher then says the server did not start", err(r, NOSTART) == 1)
    check("nolease/ctrl-c: the Shell runs the next command", g.run("echo next").stdout == "next\n")
    r = check.ran("nolease/ctrl-c status", sshd(g, "status"))
    check("nolease/ctrl-c: nothing was deployed", out(r, "sshd: stopped") == 1)
    policy_is("nolease/ctrl-c: the DHCP it started is stopped (policy static again)", "static")
    g.run("ifconfig -s eth0 dhcp")
    policy_is("nolease/control: `ifconfig -l` shows a DHCP policy as dhcp", "dhcp")
    check.done()


@pytest.mark.guest("sshd_start_race")
@pytest.mark.est(15)
def test_two_nics_race_for_the_lease(sshd_net: Net, axl_arch: str) -> None:
    check = Checks()
    g = sshd_net(no_dhcp=True)
    r = check.ran("race", sshd(g, f"-v -P {PW}"))
    serving = [ln for ln in r.stdout.split("\n") + r.stderr.split("\n")
               if re.match(r"^sshd: serving the UEFI Shell on 10\.0\.[23]\.15 port 22$", ln)]
    check("race/first: serves on one NIC", len(serving) == 1, f"{serving}")
    win_ip = serving[0].split(" on ")[1].split(" ")[0] if serving else ""
    win_mac, lose_mac = (("52:54:00:12:00:12", "52:54:00:12:00:11") if win_ip == "10.0.3.15"
                         else ("52:54:00:12:00:11", "52:54:00:12:00:12"))
    got = phases(r)
    want = ["bringing up the network (NIC auto, up to 60 s)",
            f"no drivers directory found -- sweeping \\drivers\\{NAT[axl_arch]} on every volume",
            "firmware pass: connecting the firmware's NIC drivers",
            "DHCP on NIC 52:54:00:12:00:11 (up to N s)",
            "DHCP on NIC 52:54:00:12:00:12 (up to N s)",
            f"firmware pass: NIC {win_mac} up with {win_ip}",
            "taking over the console",
            "building the server (host key, authorized keys)",
            "listening on port 22",
            NOLOG]
    check("race/first: -v runs DHCP on both NICs at once, then names the first to lease",
          got == want, f"{got}")
    got_lose = ifconfig_policy(g, lose_mac)
    check("race/first: the losing NIC's DHCP is stopped: policy static, no address",
          got_lose == "static 0.0.0.0", got_lose)
    got_win = ifconfig_policy(g, win_mac)
    check("race/first: the winner keeps DHCP and its lease", got_win == f"dhcp {win_ip}", got_win)
    r = check.ran("race stop", sshd(g, "stop"), teardowns=2)
    check("race: stops", out(r, "sshd: stopped") == 1)
    check.done()


@pytest.mark.guest("sshd_start_two")
@pytest.mark.est(20)
def test_two_nics_leased(sshd_net: Net) -> None:
    check = Checks()
    g = sshd_net(extra=("ifconfig -s eth1 dhcp",))
    # eth1's lease waited for, not slept for: the bash test's `sleep.efi 3`
    # was a race that a slower aa64 DHCP lost (an address only after ~5 s).
    w = check.tool("two: eth1's lease wait", g.run("netinfo.efi wait --nic 1 -t 30"))
    check("two: eth1 has its lease before sshd starts",
          w.stdout == "netinfo wait: address 10.0.3.15\n", w.describe())
    addrs = "10.0.2.15, 10.0.3.15"
    r = check.ran("two/-T", sshd(g, "-T"))
    check("two/-T: AxlNetworkTimeout is 60 s by default", out(r, "axlnetworktimeout 60") == 1)
    r = check.ran("two/plain", sshd(g, f"--log-port console -P {PW}"))
    check("two/plain: the launcher serves on both addresses", out(r, f"{SERVING} {addrs} port 22") == 1)
    check("two/plain: it said it was starting, with the deadline, once", out(r, STARTING) == 1)
    check("two/plain: the driver's log line names both addresses",
          count(r, rf"{LOG_PFX}sshd: serving the UEFI Shell on 10\.0\.2\.15, 10\.0\.3\.15 port 22 "
                   rf"\(console [0-9]+x[0-9]+\)$") == 1)
    check("two/plain: without -v the driver logs no DEBUG line", count(r, DEBUG_RE) == 0)
    r = check.ran("two/status", sshd(g, "status"))
    check("two/plain: `sshd status` names both addresses", out(r, f"sshd: running on {addrs}") == 1)
    r = check.ran("two/stop", sshd(g, "stop"), teardowns=2)
    check("two/plain: stops", out(r, "sshd: stopped") == 1)
    r = check.ran("two/verbose", sshd(g, f"-v -P {PW}"))
    check("two/verbose: `sshd -v` serves", out(r, f"{SERVING} {addrs} port 22") == 1)
    got = phases(r)
    want = ["bringing up the network (NIC auto, up to 60 s)",
            "NIC 52:54:00:12:00:01 has 10.0.2.15 -- using it",
            "taking over the console",
            "building the server (host key, authorized keys)",
            "listening on port 22",
            NOLOG]
    check("two/verbose: the driver names each step before it runs, in order", got == want, f"{got}")
    r = check.ran("two/stop again", sshd(g, "stop"), teardowns=2)
    check("two/verbose: stops", out(r, "sshd: stopped") == 1)
    check.done()
