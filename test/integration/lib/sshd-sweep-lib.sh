# shellcheck shell=bash
# sshd-sweep-lib.sh -- the setup and helpers of the sshd sweep suite:
# `sshd` alone gets a box online the way `netload -a` would -- the
# firmware's NICs first, then a crash-safe sweep of the drivers in
# drivers\<arch> BESIDE sshd.efi, under the one deadline.
#
# THREE TESTS, THREE BOOTS. This was test-sshd-sweep-qemu.sh, boots A, B
# and C one after another; split one test per boot (P6 slice 5), as a lease
# is one machine and each boot's NIC set is a class of its own in
# axlvmpool.toml (lib/sshd-pool-nics.sh). Each part sets SSHD_SWEEP_PART,
# sources this, runs its boot exactly as before and ends with
# sshd_sweep_finish and its own count:
#
#   test-sshd-sweep-linkdown-qemu.sh  A  sshd_sweep_linkdown
#   test-sshd-sweep-nolease-qemu.sh   B  sshd_sweep_nolease
#   test-sshd-sweep-race-qemu.sh      C  sshd_sweep_race
#
# The guests are the shape of a lab server with a USB NIC dongle: the
# firmware has an IP stack and a NIC driver, but its NIC cannot get an
# address, and the NIC that is cabled needs a driver the firmware lacks,
# which is on the stick. On x64 that NIC is a ROM-less e1000 whose driver --
# iPXE's, cut from QEMU's efi-e1000.rom -- is staged only on the stick.
# QEMU ships no aarch64 e1000 driver, so on aarch64 the sweep finds no NIC
# and each boot checks the failure instead.
#
# The dummy candidates are copies of UsbCdcNcm.efi, which binds no NIC. The
# companion is sdk/examples/driver.efi, which prints `PASS: driver-unload`
# when it is unloaded.
#
# Not tested here: the reverse quarantine direction (a driver sshd's sweep
# crashed on is skipped by netload). It needs a driver that resets the box
# mid-load and a second boot on the same NVRAM; netload's --_mark seam only
# writes the breadcrumb from netload's side. Both sides bind the namespace
# through the one net_drvq_init(), which is what makes it one quarantine.

export TEST_SKIP_RATCHET=1

source "$(dirname "$0")/common-test.sh"
source "$(dirname "$0")/lib/sshd-lib.sh"
source "$(dirname "$0")/lib/linkdown-lib.sh"
source "$(dirname "$0")/lib/e1000-lib.sh"

test_parse_args "$@"
test_setup
declare -A _NAT=([X64]=x64 [AARCH64]=aa64)
NAT="${_NAT[$TEST_ARCH]:-x64}"

PW=sweep-pw
STARTING='sshd: starting -- bringing up the network (up to 60 s)'
NOSTART='sshd: could not start the server'
DBG_MSG_RE='\[DEBUG\] sshd:[a-z_0-9]+:[0-9]+: '
SKIPPED=0
skip() { echo "  SKIP: $1"; SKIPPED=$((SKIPPED + 1)); }

sshd_build
if ! "$PROJECT_DIR/scripts/axl-build.sh" ARCH="$NAT" \
        tools release-drivers driver > "$TEST_TMPDIR/make.log" 2>&1; then
    tail -20 "$TEST_TMPDIR/make.log"
    echo "FAIL: building netload, the release drivers and the companion"
    exit 1
fi
ld_setup "$TEST_ARCH" "$TEST_TMPDIR"
RDRV="$TEST_BUILD_DIR/release-drivers/$NAT"

e1000_driver || true
e1000_required_in_ci

now() { date +%s.%N; }
secs() { awk -v a="$1" -v b="$2" 'BEGIN { printf "%d", b - a }'; }

# The sshd-domain DEBUG messages between the line that is exactly $1 and the
# first line after it starting with $2, with a DHCP line's budget as N.
phases_between() {
    test_clean_log
    awk -v from="$1" -v stop="$2" '
        $0 == from { on = 1; next }
        on && index($0, stop) == 1 { exit }
        on { print }' "$TEST_CLEAN_LOG" \
        | { grep -aoE -- "${DBG_MSG_RE}.*\$" || true; } | sed -E "s/^${DBG_MSG_RE}//" \
        | sed -E 's/^(DHCP on NIC [0-9a-f:]+ \(up to )[0-9]+( s\))$/\1N\2/'
}
check_phases() {
    local got
    got=$(phases_between "$2" "$3")
    if [[ "$got" == "$4" ]]; then
        pass "$1"
    else
        fail "$1"
        diff <(printf '%s\n' "$4") <(printf '%s\n' "$got") | sed 's/^/    /' || true
    fi
}

# End a boot: power off, judge its leak verdicts, keep its log.
end_boot() {
    sshd_poweroff
    test_clean_log
    if test_check_leaks; then
        pass "$1: every leak verdict in the boot is clean"
    else
        fail "$1: a leak or a missing verdict"
        tail -40 "$TEST_CLEAN_LOG"
    fi
    n=$(heap_corruptions)
    check "$1: no heap corruption reported ($n)" test "$n" = 0
    cp -f "$TEST_LOG" "$TEST_TMPDIR/boot-$1.log"
}

echo "=== sshd sweep $SSHD_SWEEP_PART ($TEST_ARCH) ==="
[[ -z "$E1000" ]] && echo "  (no e1000 driver: $WHY_NO_E1000)"
SSHD_NO_DHCP=1

# sshd_sweep_finish WANT -- the summary line and the exit status: every
# check passed and exactly WANT less the SKIPs ran.
sshd_sweep_finish() {
    local want=$(($1 - SKIPPED))
    echo ""
    printf "sshd-sweep %s: %d passed, %d failed, %d skipped (%s)\n" "$SSHD_SWEEP_PART" "$PASS" "$FAIL" "$SKIPPED" "$TEST_ARCH"
    [[ $FAIL -eq 0 && $PASS -eq $want ]] && exit 0 || exit 1
}
