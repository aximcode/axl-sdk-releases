#!/bin/bash
# test-meta: arch=both needs= est=40 local-only=0 builds=sshd guest=sshd_nonet_linkdown
# guest=sshd_nonet_linkdown: NIC 0 link-down from the boot on, NIC 1 leasing
#   -- a class of its own in axlvmpool.toml (P6 slice 5), its agent off the
#   guest's network (axlvmpool's resident agent, on the serial channel
#   alone). axlpool cannot serve it: on axlpool the registration boots the
#   test, as before, and says so. The boot's NIC set is
#   lib/sshd-pool-nics.sh's (sshd_boot_nics), which test-sshd-pool-nics.sh
#   holds equal to the class's.
# test-sshd-start-linkdown-qemu.sh -- one part of the sshd start suite:
# how it starts when one NIC's link is down.
#
# The setup and the helpers are lib/sshd-start-lib.sh, whose header says
# how the suite is split and why.
#
# Boot and scenarios:
#   linkdown   NIC 0 link-down, NIC 1 leasing.
#              skip      `sshd -v` names NIC 0 as link-down and skips it,
#                        runs DHCP on NIC 1 and serves on its address,
#                        without waiting on NIC 0
#
# Usage: ./test/integration/test-sshd-start-linkdown-qemu.sh [--arch X64|AARCH64]

source "$(dirname "$0")/lib/sshd-start-lib.sh"

echo "=== sshd-start linkdown ($TEST_ARCH) ==="

# --- linkdown --------------------------------------------------------------------
# Link-down from the boot on: the class downs it on a lease; booted,
# x-link-down or a QMP set_link before the firmware runs (sshd_linkdown_net).
if sshd_linkdown_net sshd_nonet_linkdown n0; then
    SKIPPED=0
    SSHD_DHCP_WAIT="sleep.efi 3" sshd_boot ""
    send "sshd -v -P $PW\\r"
    wait_guest "$STARTING" 1 30 || true
    t0=$(now)
    check "linkdown/skip: serves on the link-up NIC's address" \
        wait_guest "sshd: serving the UEFI Shell on 10.0.2.15 port 22" 1 40
    t1=$(now)
    el=$(secs "$t0" "$t1")
    check "linkdown/skip: without waiting on the link-down NIC ($el s)" test "$el" -le 10
    check "linkdown/skip: -v names the link-down NIC and skips it" \
        test "$(guest_re "${DBG_MSG_RE}NIC 52:54:00:aa:00:00 link down -- skipping\$")" = 1
    check "linkdown/skip: -v names the NIC it runs DHCP on" \
        test "$(guest_re "${DBG_MSG_RE}DHCP on NIC 52:54:00:bb:00:01 \\(up to 1[0-5] s\\)\$")" = 1
    send 'sshd stop\r'
    wait_guest "sshd: stopped" 1 30 || true
    ld_inject_stop "$INJ"
    end_boot linkdown
else
    # Balanced: as many SKIPs as the boot's checks.
    for i in $(seq 1 6); do
        echo "SKIP: link-down boots need the QEMU x-link-down patch or the pool CLI's QMP (axlvmpool qmp)"
    done
    SKIPPED=6
fi

sshd_start_finish "sshd-start linkdown" $((6 - SKIPPED))
