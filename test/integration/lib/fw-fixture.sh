# shellcheck shell=bash
# fw-fixture.sh -- a firmware a stub-QEMU test's run-qemu.sh picks whatever
# the host has installed.
#
# find_firmware (scripts/axl-common.sh) chooses from QEMU's firmware
# descriptors, and a stub QEMU_DIR has none, so a stub test fell through to
# the HOST's /usr/share images: on a RHEL-family host those lack VirtioFsDxe,
# and run-qemu.sh then says so on stderr -- in the middle of output the test
# compares byte for byte. The host's firmware is no input of such a test.
#
# fw_fixture_xdg DIR -- write DIR/qemu/firmware/ with one descriptor per arch,
# each naming an image that carries the required drivers and a Shell; the
# caller sets AXL_FIRMWARE_SEARCH=DIR/qemu/firmware for its run-qemu.sh calls,
# which pins find_firmware's search to that directory alone -- no host
# descriptor and no fixed path can be the pick.

fw_fixture_xdg() {
    local dir="$1" arch qarch machine feats
    local mkfv
    mkfv="$(dirname "${BASH_SOURCE[0]}")/make-fv-fixture.py"
    mkdir -p "$dir/qemu/firmware" "$dir/images"
    for arch in x64 aa64; do
        if [[ "$arch" == x64 ]]; then
            qarch=x86_64; machine='pc-q35-*'; feats=''
        else
            qarch=aarch64; machine='virt-*'; feats='"verbose-static"'
        fi
        # The required drivers, and a Shell: find_shell_efi extracts the
        # firmware's own, and a firmware without one is warned about.
        "$mkfv" "$dir/images/$arch-code.fd" 7C04A583-9E3E-4F1C-AD65-E05268D0B4D1 \
            7BD9DDF7-8B83-488E-AEC9-24C78610289C D6099B94-CD97-4CC5-8714-7F6312701A8A || return 1
        : > "$dir/images/$arch-vars.fd"
        cat > "$dir/qemu/firmware/01-axl-test-$arch.json" <<EOF
{ "interface-types": ["uefi"],
  "mapping": { "device": "flash", "mode": "split",
    "executable": { "filename": "$dir/images/$arch-code.fd", "format": "raw" },
    "nvram-template": { "filename": "$dir/images/$arch-vars.fd", "format": "raw" } },
  "targets": [ { "architecture": "$qarch", "machines": ["$machine"] } ],
  "features": [ $feats ] }
EOF
    done
}
