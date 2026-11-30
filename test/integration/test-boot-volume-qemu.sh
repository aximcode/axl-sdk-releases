#!/bin/bash
# test-meta: arch=both needs= est=15 local-only=0 guest=none
# guest=none: harness test: what it checks is the BOOTED guest's mapping of
#   its own boot disk beside TEST_DISK2; a lease's volume is its share.
# test-boot-volume-qemu.sh -- a booted guest with TEST_DISK2 attached runs
# its startup script on the BOOT disk, the volume TEST_GUEST_CWD names.
#
# The harness's startup.nsh enters fs0:\ and TEST_GUEST_CWD is `FS0:\`, so
# the boot disk must be the Shell's FS0:. The Shell numbers its volumes in
# the order of their device paths' TEXT (EDK2 UefiSortLib DevicePathCompare),
# and TEST_DISK2's stick is on the xHCI at 00:03.0 -- `Pci(0x3,0x0)/USB(..)`.
# On X64 the boot disk is q35's AHCI, `Pci(0x1F,0x2)/Sata(..)`, which sorts
# first; on AARCH64 it was a virtio-blk QEMU placed at the first free slot,
# `Pci(0x4,0x0)`, which sorted second -- the stick became FS0: and every
# path relative to the boot disk failed (test-sshd-sftp-qemu.sh found its
# files by a marker to get by).
#
# The guest prints its mapping table (`map -sfo`), its current directory
# (`cd`) and a file read relatively from it, each between markers. Checked,
# exactly: the stick IS mapped (the control: without it every other check
# passes on any disk layout); the current directory is TEST_GUEST_CWD's
# volume; that volume is the boot disk (the only FS row not on USB); and the
# boot disk's own file reads relatively.
#
# Usage: ./test/integration/test-boot-volume-qemu.sh [--arch X64|AARCH64]

export TEST_SKIP_RATCHET=1
source "$(dirname "$0")/common-test.sh"

test_parse_args "$@"
test_setup

PASS=0 FAIL=0
check() {   # check NAME GOT WANT
    if [[ "$2" == "$3" ]]; then
        echo "  PASS: $1"; PASS=$((PASS + 1))
    else
        echo "  FAIL: $1 (got [$2], want [$3])"; FAIL=$((FAIL + 1))
    fi
}

test_use_nsh
printf 'bootdisk\r\n' > "$TEST_STAGING/onboot.txt"
mkdir -p "$TEST_TMPDIR/stick"
printf 'stick\r\n' > "$TEST_TMPDIR/stick/onstick.txt"
export TEST_DISK2="$TEST_TMPDIR/stick.img"
if ! qemu_stage_disk "$TEST_TMPDIR/stick" "$TEST_DISK2" STICK; then
    echo "FAIL: cannot build the stick's image"
    exit 1
fi
test_build_image
echo "=== the boot volume beside TEST_DISK2 ($TEST_ARCH) ==="
test_build_qemu_cmd
test_run_foreground 60 || true
test_clean_log

test_slice_log BOOTVOL-MAP BOOTVOL-CWD "$TEST_TMPDIR/map.txt"
test_slice_log BOOTVOL-CWD BOOTVOL-TYPE "$TEST_TMPDIR/cwd.txt"
test_slice_log BOOTVOL-TYPE BOOTVOL-END "$TEST_TMPDIR/type.txt"
tr -d '\r' < "$TEST_TMPDIR/map.txt" > "$TEST_TMPDIR/map.lf"
# `Mappings,"FS1:","PciRoot(0x0)/Pci(0x3,0x0)/USB(0x3,0x0)",""`: one row a
# mapping; the FSn ones are volumes.
fs_rows() { awk -F'"' '$1 == "Mappings," && $2 ~ /^FS[0-9]+:$/ { print $2 " " $4 }' "$TEST_TMPDIR/map.lf"; }
check "control: the stick is mapped, as the one volume on USB" \
    "$(fs_rows | grep -c '/USB(' || true)" "1"
check "two volumes: the boot disk and the stick" "$(fs_rows | wc -l)" "2"
# `cd` names a volume's root without its backslash (`FS0:`), which the
# prompt and TEST_GUEST_CWD (`FS0:\`) carry.
cwd=$(tr -d '\r' < "$TEST_TMPDIR/cwd.txt" | grep -v '^$' | tr '\n' '|')
check "the Shell's directory is TEST_GUEST_CWD" "$cwd" "${TEST_GUEST_CWD%\\}|"
vol=${TEST_GUEST_CWD%%\\*}
check "TEST_GUEST_CWD's volume is the boot disk, not the stick" \
    "$(fs_rows | awk -v v="$vol" '$1 == v { print ($2 ~ /\/USB\(/) ? "stick" : "boot disk" }')" "boot disk"
check "the boot disk's file reads relatively" \
    "$(tr -d '\r' < "$TEST_TMPDIR/type.txt" | grep -v '^$' | tr '\n' '|')" "bootdisk|"

echo "boot-volume ($TEST_ARCH): $PASS passed, $FAIL failed"
[[ $FAIL -eq 0 ]]
