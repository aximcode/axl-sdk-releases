#!/bin/bash
# test-meta: arch=both needs= est=34 local-only=0 builds=sshd guest=sshd_start_two
# guest=sshd_start_two: two NICs on two slirp networks (10.0.2.0/24,
#   10.0.3.0/24) -- a class of its own in axlvmpool.toml (P6 slice 5), its
#   agent off the guest's network (axlvmpool's resident agent, on the serial
#   channel alone). axlpool cannot serve it: on axlpool the registration
#   boots the test, as before, and says so. The boot's NIC set is
#   lib/sshd-pool-nics.sh's (sshd_boot_nics), which test-sshd-pool-nics.sh
#   holds equal to the class's.
# test-sshd-start-two-qemu.sh -- one part of the sshd start suite: where it
# serves with two leased NICs.
#
# The setup and the helpers are lib/sshd-start-lib.sh, whose header says
# how the suite is split and why.
#
# Boot and scenarios, in run order:
#   two        two leased NICs (10.0.2.15, 10.0.3.15).
#              plain     `sshd -T` says AxlNetworkTimeout is 60 s by
#                        default; `sshd` says it is starting (with that
#                        deadline) before anything else, then serves ON BOTH
#                        addresses -- the launcher's line, the driver's log
#                        line (`--log-port console`: the console's own port,
#                        asked for, since by default nothing is written to a
#                        port the console draws on) and `sshd status` -- and
#                        logs no DEBUG line
#              verbose   `sshd -v`: the driver names each step at DEBUG
#                        before it runs, exactly and in order, including
#                        the NIC it uses
#
# Usage: ./test/integration/test-sshd-start-two-qemu.sh [--arch X64|AARCH64]

source "$(dirname "$0")/lib/sshd-start-lib.sh"

echo "=== sshd-start two ($TEST_ARCH) ==="

# --- two ------------------------------------------------------------------------
# ROM-less like every other boot here: the firmware's own virtio-net driver
# binds the NICs. QEMU's default efi-virtio.rom is x64-only -- on aarch64 the
# firmware only rejects it (510 cold boots with it showed no hang; a single
# earlier hang stays unexplained) -- and on x64 it would swap iPXE's driver
# in, which nothing here is about.
# The NIC set: lib/sshd-pool-nics.sh, booted; the class, on a lease.
sshd_boot_nics sshd_start_two
SSHD_NET=("${SSHD_NIC_ARGS[@]}")
sshd_boot "$(printf 'ifconfig -s eth1 dhcp\nsleep.efi 3')"
ADDRS="10.0.2.15, 10.0.3.15"

send 'sshd -T\r'
check "two/-T: AxlNetworkTimeout is 60 s by default" \
    wait_guest "axlnetworktimeout 60" 1 20

send "sshd $SSHD_LOG_HERE -P $PW\\r"
check "two/plain: the launcher serves on both addresses" \
    wait_guest "sshd: serving the UEFI Shell on $ADDRS port 22" 1 60
check "two/plain: it said it was starting, with the deadline, once" \
    test "$(guest_lines "$STARTING")" = 1
check "two/plain: the driver's log line names both addresses" \
    test "$(guest_re "${LOG_PFX}sshd: serving the UEFI Shell on 10\\.0\\.2\\.15, 10\\.0\\.3\\.15 port 22 \\(console [0-9]+x[0-9]+\\)\$")" = 1
check "two/plain: without -v the driver logs no DEBUG line" \
    test "$(guest_re "$DBG_MSG_RE")" = 0
send 'sshd status\r'
check "two/plain: \`sshd status\` names both addresses" \
    wait_guest "sshd: running on $ADDRS" 1 20
send 'sshd stop\r'
wait_guest "sshd: stopped" 1 30 || true

RAND=$(rand_tag)
send "echo %T%-v-$RAND\\r"
wait_guest "p4f-v-$RAND" 1 20 || true
send "sshd -v -P $PW\\r"
check "two/verbose: \`sshd -v\` serves" \
    wait_guest "sshd: serving the UEFI Shell on $ADDRS port 22" 2 60
check_phases "two/verbose: the driver names each step before it runs, in order" \
    "p4f-v-$RAND" "sshd: serving the UEFI Shell on $ADDRS" \
    "$(printf '%s\n' \
        'bringing up the network (NIC auto, up to 60 s)' \
        'NIC 52:54:00:12:00:01 has 10.0.2.15 -- using it' \
        'taking over the console' \
        'building the server (host key, authorized keys)' \
        'listening on port 22' \
        "$SSHD_NOLOG")"
send 'sshd stop\r'
wait_guest "sshd: stopped" 2 30 || true
end_boot two

sshd_start_finish "sshd-start two" 10
