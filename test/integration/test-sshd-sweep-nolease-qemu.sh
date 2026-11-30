#!/bin/bash
# test-meta: arch=both needs= est=45 local-only=0 builds=sshd,release-drivers,driver guest=sshd_sweep_nolease
# guest=sshd_sweep_nolease: a link-up firmware NIC on a hub no DHCP server
#   answers, beside a ROM-less e1000 (x64) only a swept driver binds; the
#   drivers are on a second disk (TEST_DISK2: a USB stick hot-plugged on a
#   lease) -- a class of its own in axlvmpool.toml (P6 slice 5), its agent
#   off the guest's network (axlvmpool's resident agent, on the serial
#   channel alone). axlpool cannot serve it: on axlpool the registration
#   boots the test, as before, and says so. The boot's NIC set is
#   lib/sshd-pool-nics.sh's (sshd_boot_nics), which test-sshd-pool-nics.sh
#   holds equal to the class's.
# test-sshd-sweep-nolease-qemu.sh -- one part of the sshd sweep suite (boot
# B); the setup, the helpers and the suite's shape are
# lib/sshd-sweep-lib.sh.
#
# Boot and scenarios:
#   B (a link-UP firmware NIC no DHCP server answers; NO drivers directory
#      on sshd.efi's volume -- the drivers are on a second disk)
#     nolease  the firmware NIC's DHCP gives up after its 15 s and the sweep
#              runs: the driver, started from memory, sweeps every volume's
#              drivers\<arch>. x64: the e1000 driver on the second disk
#              brings its NIC up and sshd serves, within the deadline.
#              aarch64: fails, saying no NIC leased
#
# Usage: ./test/integration/test-sshd-sweep-nolease-qemu.sh [--arch X64|AARCH64]

SSHD_SWEEP_PART=nolease
source "$(dirname "$0")/lib/sshd-sweep-lib.sh"

# --- boot B -------------------------------------------------------------------
# Nothing on the stick's volume but the tools; the drivers on a second disk.
test_add_efi "$TEST_BUILD_DIR/tools/netload.efi"
mkdir -p "$TEST_TMPDIR/disk2/drivers/$NAT"
cp "$RDRV/UsbCdcNcm.efi" "$TEST_TMPDIR/disk2/drivers/$NAT/Zz.efi"
[[ -n "$E1000" ]] && cp "$E1000" "$TEST_TMPDIR/disk2/drivers/$NAT/ipxe-e1000.efi"
export TEST_DISK2="$TEST_TMPDIR/disk2.img"
qemu_stage_disk "$TEST_TMPDIR/disk2" "$TEST_DISK2" D2 || { echo "FAIL: staging the second disk"; exit 1; }

# The NIC set: lib/sshd-pool-nics.sh, booted; the class, on a lease.
sshd_boot_nics sshd_sweep_nolease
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
    "no drivers directory found -- sweeping \\drivers\\$NAT on every volume"
    "firmware pass: connecting the firmware's NIC drivers"
    'DHCP on NIC 52:54:00:12:00:03 (up to N s)'
    'firmware pass: NIC 52:54:00:12:00:03 got no address'
    'trying driver Zz.efi'
    'driver Zz.efi: no NIC with a link -- unloaded'
)
if [[ -n "$E1000" ]]; then
    check "B/nolease: serves on the swept NIC's address" \
        wait_guest "sshd: serving the UEFI Shell on 10.0.2.15 port 22" 1 90
    t1=$(now)
    el=$(secs "$t0" "$t1")
    check "B/nolease: within the deadline ($el s)" test "$el" -le 60
    check_phases "B/nolease: -v shows the firmware NIC's DHCP giving up, then the sweep of every volume" \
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
    skip "B/nolease: serving on the swept NIC needs the e1000 driver ($WHY_NO_E1000)"
    check "B/nolease: fails, saying no NIC with a link got a lease" \
        wait_guest "sshd: no network: no DHCP lease on any NIC with a link (1 tried)" 1 90
    check_phases "B/nolease: -v shows the firmware NIC's DHCP giving up, then the sweep of every volume" \
        "p4f-v-$RAND" "sshd: no network:" "$(printf '%s\n' "${PHASES[@]}")"
fi
end_boot B

sshd_sweep_finish 5
