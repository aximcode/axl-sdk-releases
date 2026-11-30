#!/bin/bash
# test-meta: arch=both needs= est=34 local-only=0 builds=sshd guest=sshd_nonet_alldown
# guest=sshd_nonet_alldown: two NICs link-down from the boot on -- a class of
#   its own in axlvmpool.toml (P6 slice 5), its agent off the guest's network
#   (axlvmpool's resident agent, on the serial channel alone). axlpool cannot
#   serve it: on axlpool the registration boots the test, as before, and says
#   so. The boot's NIC set is lib/sshd-pool-nics.sh's (sshd_boot_nics), which
#   test-sshd-pool-nics.sh holds equal to the class's.
# test-sshd-start-alldown-qemu.sh -- one part of the sshd start suite:
# how it starts when every NIC's link is down.
#
# The setup and the helpers are lib/sshd-start-lib.sh, whose header says
# how the suite is split and why.
#
# Boot and scenarios:
#   alldown    two link-down NICs: `sshd` fails at once, saying so; with
#              `-n 1` it names that NIC
#
# Usage: ./test/integration/test-sshd-start-alldown-qemu.sh [--arch X64|AARCH64]

source "$(dirname "$0")/lib/sshd-start-lib.sh"

echo "=== sshd-start alldown ($TEST_ARCH) ==="

# --- alldown ---------------------------------------------------------------------
# Link-down from the boot on: the class downs it on a lease; booted,
# x-link-down or a QMP set_link before the firmware runs (sshd_linkdown_net).
if sshd_linkdown_net sshd_nonet_alldown n0 n1; then
    SKIPPED=0
    SSHD_DHCP_WAIT="sleep.efi 3" sshd_boot ""
    send "sshd -P $PW\\r"
    wait_guest "$STARTING" 1 30 || true
    t0=$(now)
    check "alldown: fails, saying no NIC has a link" \
        wait_guest "sshd: no network: no NIC has a link (2 link down)" 1 30
    t1=$(now)
    el=$(secs "$t0" "$t1")
    check "alldown: at once -- the link wait, not DHCP ($el s)" test "$el" -le 10
    send "sshd -n 1 -P $PW\\r"
    check "alldown: -n 1 with its link down names that NIC" \
        wait_guest "sshd: no network: NIC 1 (52:54:00:aa:00:01) has no link" 1 30
    ld_inject_stop "$INJ"
    end_boot alldown
else
    # Balanced: as many SKIPs as the boot's checks.
    for i in $(seq 1 5); do
        echo "SKIP: link-down boots need the QEMU x-link-down patch or the pool CLI's QMP (axlvmpool qmp)"
    done
    SKIPPED=5
fi

sshd_start_finish "sshd-start alldown" $((5 - SKIPPED))
