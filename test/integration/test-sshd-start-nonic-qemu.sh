#!/bin/bash
# test-meta: arch=both needs= est=56 local-only=0 builds=sshd guest=sshd_nonet_nonic
# guest=sshd_nonet_nonic: a NIC no firmware driver binds (a ROM-less e1000)
#   -- a class of its own in axlvmpool.toml (P6 slice 5), its agent off the
#   guest's network (axlvmpool's resident agent, on the serial channel
#   alone). axlpool cannot serve it: on axlpool the registration boots the
#   test, as before, and says so. The boot's NIC set is
#   lib/sshd-pool-nics.sh's (sshd_boot_nics), which test-sshd-pool-nics.sh
#   holds equal to the class's.
# test-sshd-start-nonic-qemu.sh -- one part of the sshd start suite:
# how it starts with no NIC driver.
#
# The setup and the helpers are lib/sshd-start-lib.sh, whose header says
# how the suite is split and why.
#
# Boot and scenarios:
#   nonic      a NIC no firmware driver binds (a ROM-less e1000) and no NIC
#              driver on any volume: `sshd -v` names where it would sweep
#              and the firmware pass, and fails after the link wait (a NIC
#              may still appear during it) with the no-network message
#              naming what it searched
#
# Usage: ./test/integration/test-sshd-start-nonic-qemu.sh [--arch X64|AARCH64]

source "$(dirname "$0")/lib/sshd-start-lib.sh"

echo "=== sshd-start nonic ($TEST_ARCH) ==="

# --- nonic ------------------------------------------------------------------------
# The NIC set: lib/sshd-pool-nics.sh, booted; the class, on a lease.
sshd_boot_nics sshd_nonet_nonic
SSHD_NET=("${SSHD_NIC_ARGS[@]}")
sshd_boot ""
RAND=$(rand_tag)
send "echo %T%-v-$RAND\\r"
wait_guest "p4f-v-$RAND" 1 20 || true
send "sshd -v -P $PW\\r"
wait_guest "$STARTING" 1 30 || true
t0=$(now)
check "nonic: fails with the no-network message, naming what it searched" \
    wait_guest "sshd: no network: no NIC driver produced an interface (searched the firmware and \\drivers\\$NAT on every volume)" 1 30
t1=$(now)
el=$(secs "$t0" "$t1")
check "nonic: after the link wait, not a DHCP ($el s)" test "$el" -le 8
check_phases "nonic: -v names the drivers it would sweep, the firmware pass and its result" \
    "p4f-v-$RAND" "sshd: no network:" \
    "$(printf '%s\n' \
        'bringing up the network (NIC auto, up to 60 s)' \
        "no drivers directory found -- sweeping \\drivers\\$NAT on every volume" \
        "firmware pass: connecting the firmware's NIC drivers" \
        'firmware pass: no NIC with a link')"
# Options that do not fit the driver's LoadOptions are refused saying so: a
# 1500-character password of '!', each URL-encoded to the 3 bytes %21 --
# 4500 bytes against the 4088 LoadOptions holds after its 8-byte magic.
# Typing it costs ~15 s, but it cannot be shorter: under ~1360 characters
# it fits (600 would encode to 1800), and the check would prove nothing.
LONG=$(printf '!%.0s' $(seq 1 1500))
send "sshd -P $LONG\\r"
check "nonic/options: options over the LoadOptions limit are refused, naming the cause" \
    wait_guest_re "\\[ERROR\\] +service: service 'sshd': its options \\(URL-encoded\\) do not fit the 4096-byte LoadOptions -- shorten a long path or string option\$" 1 30
check "nonic/options: the launcher then says the server did not start" \
    wait_guest "$NOSTART" 2 10
end_boot nonic

sshd_start_finish "sshd-start nonic" 7
