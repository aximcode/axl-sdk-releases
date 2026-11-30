#!/bin/bash
# test-meta: arch=both needs= est=50 local-only=0 builds=sshd,release-drivers,driver guest=sshd_sweep_linkdown
# guest=sshd_sweep_linkdown: a firmware NIC link-down from the boot on,
#   beside a ROM-less e1000 (x64) only a swept driver binds -- a class of its
#   own in axlvmpool.toml (P6 slice 5), its agent off the guest's network
#   (axlvmpool's resident agent, on the serial channel alone). axlpool cannot
#   serve it: on axlpool the registration boots the test, as before, and says
#   so. The boot's NIC set is lib/sshd-pool-nics.sh's (sshd_boot_nics), which
#   test-sshd-pool-nics.sh holds equal to the class's.
# test-sshd-sweep-linkdown-qemu.sh -- one part of the sshd sweep suite (boot
# A); the setup, the helpers and the suite's shape are
# lib/sshd-sweep-lib.sh.
#
# Boot and scenarios:
#   A (a link-down firmware NIC; drivers\<arch> beside \sshd.efi, with a
#      netload-drivers.json5 naming Comp.efi as the companion of Aaa.efi
#      and of the e1000 driver;
#      `netload --_mark Bbb.efi` leaves the breadcrumb a crash would)
#     ctrl-c   \cc\sshd.efi, whose drivers\<arch> holds twenty dummies: a
#              serial Ctrl-C while it sweeps them stops it at once, with its
#              message, before the last dummy; nothing is deployed and the
#              Shell runs the next command
#     sweep    \sshd.efi -v names the drivers directory, the firmware pass,
#              the link-down firmware NIC, the companion it co-loads, each
#              driver it tries, the quarantined one it skips (netload's
#              quarantine) -- exactly, in order; the companion stays when
#              the winner needs it, else is unloaded. x64: then
#              the e1000 driver, DHCP on its NIC, and it serves. aarch64:
#              fails, saying no NIC has a link
#
# Usage: ./test/integration/test-sshd-sweep-linkdown-qemu.sh [--arch X64|AARCH64]

SSHD_SWEEP_PART=linkdown
source "$(dirname "$0")/lib/sshd-sweep-lib.sh"

# --- boot A -------------------------------------------------------------------
# The stick: sshd.efi and netload.efi at the root, with drivers\<arch> beside
# them; a second sshd.efi in \cc with twenty dummies beside it.
test_add_efi "$TEST_BUILD_DIR/tools/netload.efi"
DRV="$TEST_STAGING/drivers/$NAT"
mkdir -p "$DRV" "$TEST_STAGING/cc/drivers/$NAT"
cp "$TEST_BUILD_DIR/driver.efi" "$DRV/Comp.efi"
cp "$RDRV/UsbCdcNcm.efi" "$DRV/Aaa.efi"
cp "$RDRV/UsbCdcNcm.efi" "$DRV/Bbb.efi"
printf '%s\n' "{ schema: 1, drivers: [ { name: 'Aaa.efi', requires: [ 'Comp.efi' ] }, { name: 'ipxe-e1000.efi', requires: [ 'Comp.efi' ] } ] }" \
    > "$DRV/netload-drivers.json5"
[[ -n "$E1000" ]] && cp "$E1000" "$DRV/ipxe-e1000.efi"
cp "$TEST_BUILD_DIR/tools/sshd.efi" "$TEST_STAGING/cc/sshd.efi"
for i in $(seq -w 1 20); do
    cp "$RDRV/UsbCdcNcm.efi" "$TEST_STAGING/cc/drivers/$NAT/D$i.efi"
done

# The NIC set: lib/sshd-pool-nics.sh, booted; the class, on a lease, which
# downs NIC 0 itself. Booted, x-link-down or a QMP set_link before the
# firmware runs (sshd_linkdown_net), and neither available is a missing tool.
if ! sshd_linkdown_net sshd_sweep_linkdown n0; then
    missing_tool "a link-down NIC needs the QEMU x-link-down patch or the pool CLI's QMP (axlvmpool qmp)"
fi
sshd_boot "$(printf 'netload --clear\nnetload --_mark Bbb.efi')"

# Run from \cc, so the Shell finds THAT sshd.efi first (send() reads
# backslash escapes, so no `\c` can be typed in a path).
send 'cd cc\r'
send "sshd.efi -v -P $PW\\r"
wait_guest "$STARTING" 1 30 || true
check "A/ctrl-c: the sweep starts on the dummies beside \\cc\\sshd.efi" \
    wait_guest_re "${DBG_MSG_RE}trying driver D02\\.efi\$" 1 40
t0=$(now)
send '\003'
check "A/ctrl-c: a serial Ctrl-C stops the sweep, with its message" \
    wait_guest "sshd: network bring-up stopped (Ctrl-C)" 1 15
t1=$(now)
el=$(secs "$t0" "$t1")
check "A/ctrl-c: at once ($el s)" test "$el" -le 3
TRIED=$(guest_re "${DBG_MSG_RE}trying driver D[0-9]+\\.efi\$")
check "A/ctrl-c: the sweep stopped part-way ($TRIED of 20 dummies tried)" \
    test "$TRIED" -ge 2 -a "$TRIED" -lt 20
check "A/ctrl-c: the launcher then says the server did not start" wait_guest "$NOSTART" 1 10
RAND=$(rand_tag)
send "echo %T%-after-cc-$RAND\\r"
check "A/ctrl-c: the Shell runs the next command" wait_guest "p4f-after-cc-$RAND" 1 20
send 'sshd status\r'
check "A/ctrl-c: nothing was deployed" wait_guest "sshd: stopped" 1 20
send 'cd ..\r'

RAND=$(rand_tag)
send "echo %T%-v-$RAND\\r"
wait_guest "p4f-v-$RAND" 1 20 || true
send "sshd -v -P $PW\\r"
PHASES=(
    'bringing up the network (NIC auto, up to 60 s)'
    "drivers directory: $SSHD_GUEST_DIR\\drivers\\$NAT"
    "firmware pass: connecting the firmware's NIC drivers"
    'NIC 52:54:00:aa:00:00 link down -- skipping'
    'firmware pass: no NIC with a link'
    'loaded companion driver Comp.efi'
    'trying driver Aaa.efi'
    'driver Aaa.efi: no NIC with a link -- unloaded'
    "skipping driver Bbb.efi -- quarantined (it crashed a prior run; 'netload --clear' retries it)"
)
if [[ -n "$E1000" ]]; then
    check "A/sweep: serves on the swept NIC's address" \
        wait_guest "sshd: serving the UEFI Shell on 10.0.2.15 port 22" 1 60
    check_phases "A/sweep: -v names each step, exactly and in order" \
        "p4f-v-$RAND" "sshd: serving the UEFI Shell on" \
        "$(printf '%s\n' "${PHASES[@]}" \
            'trying driver ipxe-e1000.efi' \
            'DHCP on NIC 52:54:00:ee:00:01 (up to N s)' \
            'driver ipxe-e1000.efi brought NIC 52:54:00:ee:00:01 up with 10.0.2.15' \
            'taking over the console' \
            'building the server (host key, authorized keys)' \
            'listening on port 22' \
            "$SSHD_NOLOG")"
    send 'sshd status\r'
    check "A/sweep: \`sshd status\` names the address" \
        wait_guest "sshd: running on 10.0.2.15" 1 20
    send 'sshd stop\r'
    wait_guest "sshd: stopped" 2 30 || true
else
    skip "A/sweep: serving on the swept NIC needs the e1000 driver ($WHY_NO_E1000)"
    check "A/sweep: with no driver for a cabled NIC, fails saying no NIC has a link" \
        wait_guest "sshd: no network: no NIC has a link (1 link down)" 1 60
    check_phases "A/sweep: -v names each step, exactly and in order" \
        "p4f-v-$RAND" "sshd: no network:" "$(printf '%s\n' "${PHASES[@]}")"
fi
# Comp.efi is a companion of both Aaa.efi (which brings nothing up) and the
# e1000 driver: loaded once, reused, and kept only when the winner needs it.
if [[ -n "$E1000" ]]; then
    check "A/sweep: the winner's companion stays resident (loaded once, never unloaded)" \
        test "$(guest_re 'PASS: driver-unload$')" = 0 -a \
             "$(guest_re "${DBG_MSG_RE}loaded companion driver Comp\\.efi\$")" = 1
else
    check "A/sweep: with no winner, the companion is unloaded at the sweep's end" \
        test "$(guest_re 'PASS: driver-unload$')" = 1
fi
ld_inject_stop "$INJ"
end_boot A

sshd_sweep_finish 13
