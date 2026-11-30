# shellcheck shell=bash
# webdav-disk.sh -- the served volume of the serve-davfs tests
# (lib/webdav-fs-lib.sh's three parts and test-webdav-inplace-qemu.sh).
#
# The served volume is the test's own FAT image (TEST_DISK2), not the boot
# disk: attached at boot, or hot-plugged on a lease (common-test.sh
# _test_pool_disk2_attach) -- the host cannot read a pool guest's boot disk
# back, and these tests read the volume with mtools before (read-only
# attributes) and after (what a PUT left). It is FAT on both, so FAT's
# names and attributes stay what is tested. Its fsN: differs between the
# two, so the script finds it by the marker webdav_disk stages on it and
# names it to `serve-davfs VOLUME`.
#
# Sourced after test_setup. Sets DAV_STAGING (stage the served tree under
# $DAV_STAGING/davroot); webdav_use_nsh writes the startup script;
# webdav_disk, after the staging, builds TEST_DISK2 from it; webdav_volume,
# once the server is up, sets DAV_VOL.

DAV_STAGING="$TEST_TMPDIR/davdisk"
mkdir -p "$DAV_STAGING"

webdav_use_nsh() {
    test_use_nsh_text "$(basename "$0" .sh)" << 'NSHEOF'
@echo -off
set -v DAVFOUND 0
echo Connecting drivers...
connect -r
sleep.efi 1
echo Configuring network via DHCP...
ifconfig -s eth0 dhcp
netinfo.efi wait
for %v in fs0 fs1 fs2 fs3 fs4 fs5 fs6 fs7 fs8 fs9
  if exist %v:\davmark.txt then
    set -v DAVFOUND 1
    echo Starting WebDAV file server on %v:
    AxlTestNet.efi serve-davfs %v:
    echo DAVFS-SERVER-EXITED
  endif
endfor
if %DAVFOUND% == 0 then
  echo DAVFS-NO-VOLUME
endif
NSHEOF
}

# webdav_volume: DAV_VOL, the fsN: the script found the image on (its
# "Starting WebDAV file server on" line), for checks that match the paths
# the server logs. Call once the server is up.
webdav_volume() {
    test_clean_log
    DAV_VOL=$(grep -aoE 'Starting WebDAV file server on fs[0-9]+:' "$TEST_CLEAN_LOG" \
                  | head -1 | grep -oE 'fs[0-9]+:' || true)
    if [[ -z "$DAV_VOL" ]]; then
        echo "FAIL: the startup script named no volume for the server"
        exit 1
    fi
}

webdav_disk() {
    printf 'davmark\r\n' > "$DAV_STAGING/davmark.txt"
    export TEST_DISK2="$TEST_TMPDIR/dav.img"
    if ! qemu_stage_disk "$DAV_STAGING" "$TEST_DISK2" DAV; then
        echo "FAIL: cannot build the served volume's image"
        exit 1
    fi
}
