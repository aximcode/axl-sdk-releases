#!/bin/bash
# test-meta: arch=both needs= est=40 local-only=0 builds=sshd,release-drivers,driver guest=sshd_sweep_race
# guest=sshd_sweep_race: three link-up firmware NICs on hubs no DHCP server
#   answers, beside a ROM-less e1000 (x64) only a swept driver binds -- a
#   class of its own in axlvmpool.toml (P6 slice 5), its agent off the
#   guest's network (axlvmpool's resident agent, on the serial channel
#   alone). axlpool cannot serve it: on axlpool the registration boots the
#   test, as before, and says so. The boot's NIC set is
#   lib/sshd-pool-nics.sh's (sshd_boot_nics), which test-sshd-pool-nics.sh
#   holds equal to the class's.
# test-sshd-sweep-race-qemu.sh -- one part of the sshd sweep suite (boot
# C); the setup, the helpers and the suite's shape are
# lib/sshd-sweep-lib.sh.
#
# Boot and scenarios:
#   C (THREE link-up firmware NICs no DHCP server answers; the e1000 driver
#      in drivers\<arch> beside sshd.efi)
#     race     the firmware pass runs DHCP on the three at once, under ONE 15 s
#              budget, so the sweep starts after one DHCP wait, not three: x64
#              -- the e1000 driver's NIC leases and sshd serves within 35 s
#              (one at a time it took over 50 s); aarch64 -- fails, saying no
#              NIC leased, within 30 s
#
# Usage: ./test/integration/test-sshd-sweep-race-qemu.sh [--arch X64|AARCH64]

SSHD_SWEEP_PART=race
source "$(dirname "$0")/lib/sshd-sweep-lib.sh"

# --- boot C -------------------------------------------------------------------
test_add_efi "$TEST_BUILD_DIR/tools/netload.efi"
mkdir -p "$TEST_STAGING/drivers/$NAT"
[[ -n "$E1000" ]] && cp "$E1000" "$TEST_STAGING/drivers/$NAT/ipxe-e1000.efi"
# The NIC set: lib/sshd-pool-nics.sh, booted; the class, on a lease.
sshd_boot_nics sshd_sweep_race
SSHD_NET=("${SSHD_NIC_ARGS[@]}")
sshd_boot ""
RAND=$(rand_tag)
send "echo %T%-v-$RAND\\r"
wait_guest "p4f-v-$RAND" 1 20 || true
send "sshd -v -P $PW\\r"
wait_guest "$STARTING" 1 30 || true
t0=$(now)
PHASES=(
    'bringing up the network (NIC auto, up to 60 s)'
    "drivers directory: $SSHD_GUEST_DIR\\drivers\\$NAT"
    "firmware pass: connecting the firmware's NIC drivers"
    'DHCP on NIC 52:54:00:12:00:03 (up to N s)'
    'DHCP on NIC 52:54:00:12:00:04 (up to N s)'
    'DHCP on NIC 52:54:00:12:00:05 (up to N s)'
    'firmware pass: NIC 52:54:00:12:00:05 got no address'
)
if [[ -n "$E1000" ]]; then
    check "C/race: serves on the swept NIC's address" \
        wait_guest "sshd: serving the UEFI Shell on 10.0.2.15 port 22" 1 90
    t1=$(now)
    el=$(secs "$t0" "$t1")
    check "C/race: after one DHCP budget, not three ($el s)" test "$el" -le 35
    check_phases "C/race: -v runs DHCP on the three firmware NICs at once, then sweeps" \
        "p4f-v-$RAND" "sshd: serving the UEFI Shell on" \
        "$(printf '%s\n' "${PHASES[@]}" \
            'trying driver ipxe-e1000.efi' \
            'DHCP on NIC 52:54:00:ee:00:01 (up to N s)' \
            'driver ipxe-e1000.efi brought NIC 52:54:00:ee:00:01 up with 10.0.2.15' \
            'taking over the console' \
            'building the server (host key, authorized keys)' \
            'listening on port 22' \
            "$SSHD_NOLOG")"
    send 'sshd stop\r'
    wait_guest "sshd: stopped" 1 30 || true
else
    check "C/race: fails, saying no NIC with a link leased" \
        wait_guest "sshd: no network: no DHCP lease on any NIC with a link (3 tried)" 1 90
    t1=$(now)
    el=$(secs "$t0" "$t1")
    check "C/race: after one DHCP budget, not three ($el s)" test "$el" -le 30
    check_phases "C/race: -v runs DHCP on the three firmware NICs at once" \
        "p4f-v-$RAND" "sshd: no network:" "$(printf '%s\n' "${PHASES[@]}")"
fi
end_boot C

sshd_sweep_finish 5
