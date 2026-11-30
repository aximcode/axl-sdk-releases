#!/bin/bash
# test-meta: arch=both needs= est=30 local-only=0 builds=sshd guest=sshd_start_race
# guest=sshd_start_race: two NICs on two slirp networks, neither configured
#   before sshd brings both up -- a class of its own in axlvmpool.toml (P6
#   slice 5), its agent off the guest's network (axlvmpool's resident agent,
#   on the serial channel alone). axlpool cannot serve it: on axlpool the
#   registration boots the test, as before, and says so. The boot's NIC set
#   is lib/sshd-pool-nics.sh's (sshd_boot_nics), which test-sshd-pool-nics.sh
#   holds equal to the class's.
# test-sshd-start-race-qemu.sh -- one part of the sshd start suite: which
# NIC wins a DHCP race.
#
# The setup and the helpers are lib/sshd-start-lib.sh, whose header says
# how the suite is split and why.
#
# Boot and scenarios, in run order:
#   race       two NICs that both lease, neither configured before sshd.
#              first     `sshd -v` runs DHCP on BOTH at once (both DHCP lines
#                        before the result) and serves on the first to lease,
#                        only; the other NIC's DHCP is stopped -- `ifconfig
#                        -l` shows its policy static again and no address --
#                        and the winner's stays dhcp
#
# Usage: ./test/integration/test-sshd-start-race-qemu.sh [--arch X64|AARCH64]

source "$(dirname "$0")/lib/sshd-start-lib.sh"

echo "=== sshd-start race ($TEST_ARCH) ==="

# --- race -----------------------------------------------------------------------
# Two NICs on two slirp networks, both leasing, nothing configured first. New
# MACs: when the two boots were one test, "two" left DHCP policies for its
# NICs in NVRAM -- kept, so the set is what it was.
SSHD_NO_DHCP=1
# The NIC set: lib/sshd-pool-nics.sh, booted; the class, on a lease.
sshd_boot_nics sshd_start_race
SSHD_NET=("${SSHD_NIC_ARGS[@]}")
sshd_boot ""

# ifconfig_policy MAC -- "<policy> <ipv4>" of the NIC with that MAC, as
# `ifconfig -l` prints it.
ifconfig_policy() {
    local tag
    tag=$(rand_tag)
    send "echo %T%-if-$tag\\r"
    send 'ifconfig -l\r'
    send "echo %T%-if-end-$tag\\r"
    wait_guest "p4f-if-end-$tag" 1 20 || true
    test_clean_log
    test_slice_log "p4f-if-$tag" "p4f-if-end-$tag" "$TEST_TMPDIR/if.txt" || return 0
    awk -v mac="$1" '
        /^name +:/          { pol = ""; hit = 0 }
        /^policy +:/        { pol = $3 }
        /^mac addr +:/      { hit = ($4 == mac) }
        hit && /^ipv4 address +:/ { print pol, $4; exit }' "$TEST_TMPDIR/if.txt"
}

RAND=$(rand_tag)
send "echo %T%-v-$RAND\\r"
wait_guest "p4f-v-$RAND" 1 20 || true
send "sshd -v -P $PW\\r"
check "race/first: serves on one NIC" \
    wait_guest_re '^sshd: serving the UEFI Shell on 10\.0\.[23]\.15 port 22$' 1 60
test_clean_log
WIN_IP=$({ grep -aoE '^sshd: serving the UEFI Shell on 10\.0\.[23]\.15 port 22$' "$TEST_CLEAN_LOG" \
           || true; } | head -1 | sed -E 's/.* on (10\.0\.[23]\.15) port.*/\1/')
if [[ "$WIN_IP" == 10.0.3.15 ]]; then
    WIN_MAC=52:54:00:12:00:12; LOSE_MAC=52:54:00:12:00:11
else
    WIN_MAC=52:54:00:12:00:11; LOSE_MAC=52:54:00:12:00:12
fi
check_phases "race/first: -v runs DHCP on both NICs at once, then names the first to lease" \
    "p4f-v-$RAND" "sshd: serving the UEFI Shell on" \
    "$(printf '%s\n' \
        'bringing up the network (NIC auto, up to 60 s)' \
        "no drivers directory found -- sweeping \\drivers\\$NAT on every volume" \
        "firmware pass: connecting the firmware's NIC drivers" \
        'DHCP on NIC 52:54:00:12:00:11 (up to N s)' \
        'DHCP on NIC 52:54:00:12:00:12 (up to N s)' \
        "firmware pass: NIC $WIN_MAC up with $WIN_IP" \
        'taking over the console' \
        'building the server (host key, authorized keys)' \
        'listening on port 22' \
        "$SSHD_NOLOG")"
got=$(ifconfig_policy "$LOSE_MAC")
check "race/first: the losing NIC's DHCP is stopped: policy static, no address ($got)" \
    test "$got" = "static 0.0.0.0"
got=$(ifconfig_policy "$WIN_MAC")
check "race/first: the winner keeps DHCP and its lease ($got)" \
    test "$got" = "dhcp $WIN_IP"
send 'sshd stop\r'
wait_guest "sshd: stopped" 1 30 || true
end_boot race

sshd_start_finish "sshd-start race" 6
