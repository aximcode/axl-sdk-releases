#!/bin/bash
# test-meta: arch=x64 needs=python3 est=6 local-only=0 guest=none
# guest=none: no guest boots -- run-qemu.sh runs only as a dry run (QEMU_DRYRUN)
# against a stub QEMU, for the firmware and Shell it would choose.
# test-firmware-select.sh -- which UEFI firmware a guest boots, chosen from
# QEMU's firmware descriptors (docs/interop/firmware.json, as libvirt reads
# them) by FEATURE, not by filename order alone.
#
# scripts/axl-firmware-select.py is the rule; find_firmware
# (scripts/axl-common.sh) runs it, and axlvmpool applies the same rule to
# pooled guests, so a booted and a pooled guest boot the same image. The
# rule, the same on both sides (axlvmpool DESIGN item 101):
#   keep    interface uefi; a target of the arch whose machine glob matches
#           q35 (x86_64) / virt (aarch64); flash, split, executable and
#           nvram template both raw, both files present
#   drop    features secure-boot, enrolled-keys, requires-smm, intel-tdx,
#           amd-sev-snp, host-uefi-vars -- NOT amd-sev / amd-sev-es: the
#           distro's no-secure-boot OVMF lists those ("can run under SEV")
#   pick    aarch64: a verbose-static one first (the harness reads the
#           firmware's DEBUG output there); then the lowest filename
#   search  in the given order; a basename in an earlier directory hides the
#           same basename in a later one (the spec's override rule)
#
# Synthetic descriptors in a temp directory; boots nothing. arch=x64 for the
# --mount checks alone, which dry-run the host's x64 QEMU (run-qemu.sh's
# find_qemu).
#
# Usage: ./test/integration/test-firmware-select.sh

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -uo pipefail
# The caller's own pin would decide every unpinned check below (a pinned
# search reads only its own directories): each check that pins says so.
unset AXL_FIRMWARE_SEARCH

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SEL="$SCRIPT_DIR/../../scripts/axl-firmware-select.py"

WORK="$(mktemp -d -t axl-fwsel.XXXXXXXX)"
axl_trap_exit 'rm -rf "$WORK"'

PASS=0
FAIL=0
check() {   # check NAME GOT WANT
    if [[ "$2" == "$3" ]]; then
        echo "  PASS: $1"; PASS=$((PASS + 1))
    else
        echo "  FAIL: $1"; echo "    got:  $2"; echo "    want: $3"; FAIL=$((FAIL + 1))
    fi
}

# desc DIR NAME ARCH DEVICE FORMAT FEATURES MACHINE [CODE] -- one descriptor.
# FEATURES is comma-separated (may be empty); CODE defaults to a file that
# exists (FW/<NAME>.code); "missing" names one that does not.
FW="$WORK/fw"
mkdir -p "$FW"
MKFV="$SCRIPT_DIR/lib/make-fv-fixture.py"
# The drivers the rule requires (VirtioFsDxe, VirtioGpuDxe), by FFS file GUID.
# A descriptor's executable holds both unless DRIVERS says otherwise.
FS=7BD9DDF7-8B83-488E-AEC9-24C78610289C
GPU=D6099B94-CD97-4CC5-8714-7F6312701A8A
REQ=(--require "VirtioFsDxe=$FS" --require "VirtioGpuDxe=$GPU")
desc() {
    local dir="$1" name="$2" arch="$3" device="$4" fmt="$5" feats="$6" machine="$7"
    local code="${8:-$FW/$name.code}" vars="$FW/$name.vars" f fj=""
    [[ "$code" == missing ]] && code="$FW/$name.absent"
    # shellcheck disable=SC2086 # DRIVERS: GUIDs, one per word
    [[ "$code" == "$FW/$name.absent" ]] || "$MKFV" "$code" ${DRIVERS-$FS $GPU}
    : > "$vars"
    mkdir -p "$dir"
    for f in ${feats//,/ }; do fj+="${fj:+, }\"$f\""; done
    if [[ "$device" == memory ]]; then
        cat > "$dir/$name.json" <<EOF
{ "interface-types": ["uefi"],
  "mapping": { "device": "memory", "filename": "$code" },
  "targets": [ { "architecture": "$arch", "machines": ["$machine"] } ],
  "features": [ $fj ] }
EOF
    else
        cat > "$dir/$name.json" <<EOF
{ "interface-types": ["uefi"],
  "mapping": { "device": "$device", "mode": "split",
    "executable": { "filename": "$code", "format": "$fmt" },
    "nvram-template": { "filename": "$vars", "format": "$fmt" } },
  "targets": [ { "architecture": "$arch", "machines": ["$machine"] } ],
  "features": [ $fj ] }
EOF
    fi
}

# pick ARCH DIR... -> "<exit> <descriptor basename, or ->"
pick() {
    local arch="$1" out rc
    shift
    out=$("$SEL" --arch "$arch" "${REQ[@]}" "$@" 2>/dev/null); rc=$?
    if [[ $rc -eq 0 ]]; then
        printf '%s %s\n' "$rc" "$(basename "$(cut -f3 <<< "$out")" .json)"
    else
        printf '%s -\n' "$rc"
    fi
}

echo "=== x86_64 ==="
D="$WORK/x1"
desc "$D" 30-sb-enrolled x86_64 flash raw acpi-s3,enrolled-keys,requires-smm,secure-boot 'pc-q35-*'
desc "$D" 40-sb x86_64 flash raw acpi-s3,requires-smm,secure-boot 'pc-q35-*'
desc "$D" 50-nosb x86_64 flash raw acpi-s3,amd-sev,amd-sev-es,verbose-dynamic 'pc-q35-*'
desc "$D" 60-amdsev x86_64 memory raw amd-sev,amd-sev-es,amd-sev-snp 'pc-q35-*'
check "secure-boot images sort first, the no-secure-boot one is picked -- amd-sev and all" \
    "$(pick X64 "$D")" "0 50-nosb"
out=$("$SEL" --arch X64 "${REQ[@]}" "$D" 2>/dev/null)
check "it prints the CODE, the VARS template and the descriptor, tab-separated" \
    "$out" "$FW/50-nosb.code"$'\t'"$FW/50-nosb.vars"$'\t'"$D/50-nosb.json"

D="$WORK/x2"
desc "$D" 50-a x86_64 flash raw '' 'pc-q35-*'
desc "$D" 60-b x86_64 flash raw '' 'pc-q35-*'
check "two that qualify: the lowest filename" "$(pick X64 "$D")" "0 50-a"

D="$WORK/x3"
desc "$D" 40-i440fx x86_64 flash raw '' 'pc-i440fx-*'
desc "$D" 50-q35 x86_64 flash raw '' 'pc-q35-*'
check "a target for another machine type is passed over" "$(pick X64 "$D")" "0 50-q35"

D="$WORK/x4"
desc "$D" 40-gone x86_64 flash raw '' 'pc-q35-*' missing
desc "$D" 50-here x86_64 flash raw '' 'pc-q35-*'
check "a descriptor whose executable is missing is passed over" "$(pick X64 "$D")" "0 50-here"

D="$WORK/x5"
desc "$D" 50-arm aarch64 flash raw '' 'virt-*'
check "only another arch's: none (exit 3)" "$(pick X64 "$D")" "3 -"

D="$WORK/x6"
desc "$D" 50-ok x86_64 flash raw '' 'pc-q35-*'
printf '{ not json' > "$D/40-broken.json"
check "a descriptor that is not JSON is passed over, not fatal" "$(pick X64 "$D")" "0 50-ok"

D="$WORK/x7"
desc "$D" 40-tdx x86_64 flash raw intel-tdx 'pc-q35-*'
desc "$D" 41-snp x86_64 flash raw amd-sev-snp 'pc-q35-*'
desc "$D" 42-hostvars x86_64 flash raw host-uefi-vars 'pc-q35-*'
desc "$D" 43-smm x86_64 flash raw requires-smm 'pc-q35-*'
desc "$D" 50-plain x86_64 flash raw '' 'pc-q35-*'
check "intel-tdx, amd-sev-snp, host-uefi-vars and requires-smm are each passed over" \
    "$(pick X64 "$D")" "0 50-plain"

echo "=== aarch64 ==="
D="$WORK/a1"
desc "$D" 51-silent-raw aarch64 flash raw '' 'virt-*'
desc "$D" 53-verbose-raw aarch64 flash raw verbose-static 'virt-*'
check "a verbose image beats a silent one with a lower filename" "$(pick AARCH64 "$D")" "0 53-verbose-raw"

D="$WORK/a2"
desc "$D" 50-qcow2 aarch64 flash qcow2 '' 'virt-*'
desc "$D" 52-verbose-qcow2 aarch64 flash qcow2 verbose-static 'virt-*'
check "only qcow2 images: none (exit 3)" "$(pick AARCH64 "$D")" "3 -"

D="$WORK/a3"
desc "$D" 51-silent-raw aarch64 flash raw '' 'virt-*'
desc "$D" 52-verbose-qcow2 aarch64 flash qcow2 verbose-static 'virt-*'
check "no verbose RAW image: the silent raw one" "$(pick AARCH64 "$D")" "0 51-silent-raw"

echo "=== directories ==="
E="$WORK/etc"; U="$WORK/usr"
desc "$U" 50-shared x86_64 flash raw '' 'pc-q35-*'
desc "$E" 50-shared x86_64 flash raw secure-boot 'pc-q35-*'
desc "$U" 60-later x86_64 flash raw '' 'pc-q35-*'
check "a basename in an earlier directory hides the later one (the override)" \
    "$(pick X64 "$E" "$U")" "0 60-later"
check "...control: the later directory alone picks its own" "$(pick X64 "$U")" "0 50-shared"
check "a directory that does not exist is skipped" "$(pick X64 "$WORK/nope" "$U")" "0 50-shared"
check "NO directory exists: exit 4, not 3 -- nothing was asked, as against none qualified" \
    "$(pick X64 "$WORK/nope" "$WORK/nope2")" "4 -"
mkdir -p "$WORK/empty"
check "an EXISTING directory with no descriptor: none qualified (exit 3)" \
    "$(pick X64 "$WORK/empty")" "3 -"

echo "=== the reasons ==="
D="$WORK/r1"
desc "$D" 30-sb x86_64 flash raw secure-boot 'pc-q35-*'
err=$("$SEL" --arch X64 "${REQ[@]}" "$D" 2>&1 >/dev/null)
check "with none, each descriptor is named with why it was passed over" \
    "$err" "axl-firmware-select: no X64 firmware among 1 descriptor(s) in $D
  $D/30-sb.json: feature secure-boot"
check "an unknown arch is a usage error (exit 2)" "$("$SEL" --arch RISCV "$D" >/dev/null 2>&1; echo $?)" "2"

echo "=== the drivers a guest needs ==="
# Descriptors do not say which drivers an image holds, and RHEL-family OVMF
# and AAVMF are built without VirtioFsDxe -- a lease's share, a virtio-fs
# --mount -- so the rule reads the image's own FFS files (axlvmpool DESIGN
# item 101): one without a required driver is passed over by name.
D="$WORK/d1"
DRIVERS="$GPU" desc "$D" 40-nofs x86_64 flash raw '' 'pc-q35-*'
desc "$D" 50-both x86_64 flash raw '' 'pc-q35-*'
check "an image without VirtioFsDxe is passed over" "$(pick X64 "$D")" "0 50-both"
D="$WORK/d2"
DRIVERS="$FS" desc "$D" 40-nogpu x86_64 flash raw '' 'pc-q35-*'
check "...as is one without VirtioGpuDxe (alone: none)" "$(pick X64 "$D")" "3 -"
err=$("$SEL" --arch X64 "${REQ[@]}" "$D" 2>&1 >/dev/null)
check "...naming the driver it lacks" "$(tail -1 <<< "$err")" "  $D/40-nogpu.json: lacks VirtioGpuDxe"
D="$WORK/d3"
desc "$D" 40-plain x86_64 flash raw '' 'pc-q35-*'
printf 'no firmware volume here' > "$FW/40-plain.code"
err=$("$SEL" --arch X64 "${REQ[@]}" "$D" 2>&1 >/dev/null)
check "an image with no firmware volume in it is passed over, said as unparseable, not as lacking" \
    "$(tail -1 <<< "$err")" "  $D/40-plain.json: cannot parse $FW/40-plain.code: no firmware volume"
D="$WORK/d4"
desc "$D" 40-trunc x86_64 flash raw '' 'pc-q35-*'
"$MKFV" "$FW/40-trunc.code" --truncated-large "$FS" "$GPU"
check "an image ending in a truncated LARGE_FILE header: read up to it, the drivers found" \
    "$(pick X64 "$D")" "0 40-trunc"
# Real AAVMF's DXE volume ends in exactly 24 erased bytes, whose attrib byte
# (0xFF) has LARGE_FILE set: erased space, the END of the files -- never a
# malformed LARGE file, which would make an image missing a driver CANNOT.
"$MKFV" "$FW/erased-tail.code" --erased-tail "$FS"
check "a volume ending in 24 erased bytes (real AAVMF's shape) is read whole: a missing driver is 'lacks'" \
    "$("$SEL" "${REQ[@]}" --lacks "$FW/erased-tail.code" 2>&1)" "VirtioGpuDxe"
"$MKFV" "$FW/trunc-nogpu.code" --truncated-large "$FS"
check "...while a non-erased LARGE_FILE header cut short is malformed: a part not read, never 'lacks'" \
    "$("$SEL" "${REQ[@]}" --lacks "$FW/trunc-nogpu.code" 2>&1)" \
    "CANNOT a LARGE_FILE header's 8-byte size runs past its firmware volume"
D="$WORK/d5"
desc "$D" 40-short x86_64 flash raw '' 'pc-q35-*'
DRIVERS="$FS" desc "$D" 40-short x86_64 flash raw '' 'pc-q35-*'
"$MKFV" "$FW/40-short.code" --short-guided "$FS"
desc "$D" 50-good x86_64 flash raw '' 'pc-q35-*'
check "a malformed image missing a driver (a section shorter than its header) is passed over: the next is picked" \
    "$(pick X64 "$D")" "0 50-good"
rm "$D/50-good.json"
err=$("$SEL" --arch X64 "${REQ[@]}" "$D" 2>&1 >/dev/null)
check "...said as unparseable, not as lacking its drivers" \
    "$(tail -1 <<< "$err")" "  $D/40-short.json: cannot parse $FW/40-short.code: a GUID_DEFINED section is shorter than its header"
check "...and --lacks on it answers CANNOT, never NONE or a list" \
    "$("$SEL" "${REQ[@]}" --lacks "$FW/40-short.code" 2>&1; echo "rc=$?")" \
    "CANNOT a GUID_DEFINED section is shorter than its header
rc=0"
"$MKFV" "$FW/40-short2.code" --short-guided "$FS" "$GPU"
check "...while one with both drivers beside the malformed section qualifies (what is needed was found)" \
    "$("$SEL" "${REQ[@]}" --lacks "$FW/40-short2.code" 2>&1; echo "rc=$?")" "NONE
rc=0"
echo "=== --fallback: the booted side's answer when no image has the drivers ==="
# A stock RHEL-family host has only distro edk2, none with VirtioFsDxe. The
# pool refuses such a host (strict); a booted run boots the best image the
# rest of the rule allows and SAYS what it lacks -- only a virtio-fs mount and
# the display are affected, and they fail visibly in the guest.
D="$WORK/f1"
DRIVERS="$GPU" desc "$D" 40-nofs x86_64 flash raw '' 'pc-q35-*'
DRIVERS="" desc "$D" 50-neither x86_64 flash raw '' 'pc-q35-*'
desc "$D" 30-sb x86_64 flash raw secure-boot 'pc-q35-*'
out=$("$SEL" --arch X64 "${REQ[@]}" --fallback "$D" 2>"$WORK/f1.err"); rc=$?
check "with --fallback and no image carrying the drivers: the best the rest of the rule allows" \
    "$rc $(cut -f3 <<< "$out")" "0 $D/40-nofs.json"
check "...and it says so, naming what that image lacks" \
    "$(cat "$WORK/f1.err")" "axl-firmware-select: WARNING: no X64 image carries every required driver; using $D/40-nofs.json, which lacks VirtioFsDxe"
check "...never a secure-boot image: the rest of the rule still holds" \
    "$([[ "$out" == *30-sb* ]] && echo took-it || echo no)" "no"
check "without --fallback the same directory is none (exit 3): strict stays the default" \
    "$(pick X64 "$D")" "3 -"
D="$WORK/f2"
DRIVERS="$GPU" desc "$D" 40-nofs x86_64 flash raw '' 'pc-q35-*'
desc "$D" 60-both x86_64 flash raw '' 'pc-q35-*'
check "with --fallback, an image that HAS the drivers still wins over an earlier one without" \
    "$("$SEL" --arch X64 "${REQ[@]}" --fallback "$D" 2>/dev/null | cut -f3)" "$D/60-both.json"
check "...silently: nothing to warn about" \
    "$("$SEL" --arch X64 "${REQ[@]}" --fallback "$D" 2>&1 >/dev/null)" ""

echo "=== candidates beyond the descriptors: --image CODE:VARS, after them, in order ==="
# QEMU's bundled image and a distribution's fixed paths have no descriptor
# where QEMU ships none: one list with the descriptors' picks first (as
# axlvmpool's discovery), so a descriptor image lacking the drivers loses to a
# fixed-path one that has them.
D="$WORK/i1"
DRIVERS="$GPU" desc "$D" 40-nofs x86_64 flash raw '' 'pc-q35-*'
"$MKFV" "$FW/bundled.code" "$FS" "$GPU"; : > "$FW/bundled.vars"
out=$("$SEL" --arch X64 "${REQ[@]}" --fallback "$D" --image "$FW/bundled.code:$FW/bundled.vars" 2>"$WORK/i1.err")
check "a descriptor image without the drivers loses to an --image with them" \
    "$out" "$FW/bundled.code"$'\t'"$FW/bundled.vars"$'\t'"$FW/bundled.code"
check "...silently" "$(cat "$WORK/i1.err")" ""
check "an --image that does not exist is no candidate" \
    "$("$SEL" --arch X64 "${REQ[@]}" --fallback "$D" --image "$WORK/absent.code:$WORK/absent.vars" 2>/dev/null | cut -f3)" \
    "$D/40-nofs.json"

echo "=== what the driver check says it could not read, and all it lacks ==="
D="$WORK/r2"
DRIVERS="" desc "$D" 40-neither x86_64 flash raw '' 'pc-q35-*'
err=$("$SEL" --arch X64 "${REQ[@]}" "$D" 2>&1 >/dev/null)
check "an image lacking both drivers names both" "$(tail -1 <<< "$err")" "  $D/40-neither.json: lacks VirtioFsDxe, VirtioGpuDxe"
D="$WORK/r3"
desc "$D" 40-noread x86_64 flash raw '' 'pc-q35-*'
chmod 000 "$FW/40-noread.code"
err=$("$SEL" --arch X64 "${REQ[@]}" "$D" 2>&1 >/dev/null)
chmod 644 "$FW/40-noread.code"
check "an image it cannot read is 'cannot read', never 'lacks'" \
    "$(tail -1 <<< "$err" | sed -E 's/: Permission denied.*//')" "  $D/40-noread.json: cannot read $FW/40-noread.code"

echo "=== the driver check's cost: lazy, and cached ==="
# Reading an image's drivers decompresses its volumes (~0.5 s for a real
# AAVMF), and find_firmware runs for every booted test: so only the
# candidates in preference order are read, stopping at the first that has
# them, and what an image holds is cached by path, size and mtime.
D="$WORK/c1"; CD="$WORK/fwcache"
desc "$D" 40-first x86_64 flash raw '' 'pc-q35-*'
desc "$D" 50-second x86_64 flash raw '' 'pc-q35-*'
"$SEL" --arch X64 "${REQ[@]}" --cache "$CD" "$D" >/dev/null 2>&1
check "lazy: only the pick's drivers were read -- one cache entry, not one per candidate" \
    "$(find "$CD" -type f | wc -l)" "1"
# Same size and mtime, other bytes (no volume at all): only a cache answers it.
touch -r "$FW/40-first.code" "$WORK/stamp"
head -c "$(stat -c %s "$FW/40-first.code")" /dev/zero > "$FW/40-first.code"
touch -r "$WORK/stamp" "$FW/40-first.code"
check "a cached image is answered from the cache, its bytes not read again" \
    "$("$SEL" --arch X64 "${REQ[@]}" --cache "$CD" "$D" 2>/dev/null | cut -f3)" "$D/40-first.json"
check "...control: without the cache those bytes lack the drivers" \
    "$("$SEL" --arch X64 "${REQ[@]}" "$D" 2>/dev/null | cut -f3)" "$D/50-second.json"
touch -d '2001-01-01' "$FW/40-first.code"
check "...and a changed mtime is another key: read again, passed over" \
    "$("$SEL" --arch X64 "${REQ[@]}" --cache "$CD" "$D" 2>/dev/null | cut -f3)" "$D/50-second.json"

D="$WORK/d3"
check "with nothing required, the driver check is off" \
    "$("$SEL" --arch X64 "$D" 2>/dev/null | cut -f3)" "$D/40-plain.json"
check "a requirement that is not NAME=GUID is a usage error (exit 2)" \
    "$("$SEL" --arch X64 --require VirtioFsDxe "$D" >/dev/null 2>&1; echo $?)" "2"

echo "=== axlvmpool's golden fixtures (vendored: fixtures/firmware-descriptors/README.md) ==="
# Each scenario a filesystem root searched in the shared order; every line of
# both answer files is a check, so a pick axlvmpool's discovery makes and
# ours does not fails here by name.
GD="$SCRIPT_DIR/fixtures/firmware-descriptors"
GV="$SCRIPT_DIR/fixtures/firmware-volumes"
while read -r arch scen want; do
    [[ -z "$arch" || "$arch" == \#* ]] && continue
    r="$GD/$scen"
    out=$("$SEL" --arch "$arch" --root "$r" "$r/data/axl-firmware/descriptors" \
          "$r/data/axlvmpool/firmware/descriptors" \
          "$r/xdg/qemu/firmware" "$r/etc/qemu/firmware" "$r/qemu/share/qemu/firmware" \
          "$r/usr/share/qemu/firmware" 2>/dev/null); rc=$?
    got=$(cut -f3 <<< "$out")
    # NONE is exit 3 (none qualified), never an empty stdout from a crash.
    check "golden $arch $scen" "$rc ${got:+${got#"$r/"}}" "$([[ "$want" == NONE ]] && echo "3 " || echo "0 $want")"
done < "$GD/expected-picks.txt"
while read -r img want; do
    [[ -z "$img" || "$img" == \#* ]] && continue
    check "golden drivers $img" "$("$SEL" "${REQ[@]}" --lacks "$GV/$img" 2>/dev/null)" "$want"
done < "$GV/expected-drivers.txt"
# A verdict answered from the driver cache is the walk's whole verdict: an
# image whose drivers could not be read stays CANNOT, never a "lacks" list.
for i in 1 2; do
    cached=$("$SEL" "${REQ[@]}" --cache "$WORK/golden-cache" --lacks "$GV/tiano.fd" 2>&1)
done
check "a CANNOT verdict answered from the cache keeps its kind" \
    "$(find "$WORK/golden-cache" -name '*.txt' | wc -l) $cached" "1 CANNOT a Tiano-compressed section"
# The decode budget where no small golden image reaches (the 128 MiB total,
# a broken section's spending): the walker's own cases.
walk_out=$(python3 "$SCRIPT_DIR/lib/fv-walk-cases.py" 2>&1)
check "the walker's decode-budget cases (lib/fv-walk-cases.py)" \
    "$(tail -1 <<< "$walk_out")" "fv-walk-cases: 10 passed, 0 failed"
[[ "$(tail -1 <<< "$walk_out")" == "fv-walk-cases: 10 passed, 0 failed" ]] || sed 's/^/    /' <<< "$walk_out"

echo "=== find_firmware (scripts/axl-common.sh) ==="
# Run in a child bash so its globals and the sourced library stay out of this
# shell. XDG_CONFIG_HOME's qemu/firmware is searched FIRST, so a fixture there
# with a low filename is the pick whatever the host has installed.
# The real axlvmpool on PATH would answer for these checks: a stub stands in,
# exiting 2 (an axlvmpool without the `firmware` verb) unless a case sets
# VMP_RC / VMP_OUT / VMP_ERR.
mkdir -p "$WORK/vmp"
cat > "$WORK/vmp/axlvmpool" <<'EOS'
#!/bin/bash
[[ "$1 $2" == "firmware --arch" ]] || exit 9
printf '%s\n' "$3" >> "${VMP_LOG:-/dev/null}"
[[ -n "${VMP_ERR:-}" ]] && printf '%s\n' "$VMP_ERR" >&2
[[ -n "${VMP_OUT:-}" ]] && printf '%s\n' "$VMP_OUT"
exit "${VMP_RC:-2}"
EOS
chmod +x "$WORK/vmp/axlvmpool"
ff() {   # ff ARCH [VAR=VALUE...] -> "<rc> <FW_CODE> <FW_VARS>"
    local arch="$1"
    shift
    # XDG_DATA_HOME: axlvmpool's own installed firmware is searched first, and
    # is no input of these checks unless one names it.
    env -u OVMF_CODE -u OVMF_VARS -u AAVMF_CODE -u AAVMF_VARS XDG_CACHE_HOME="$WORK/ff-cache" \
        XDG_DATA_HOME="$WORK/no-data" PATH="$WORK/vmp:$PATH" "$@" bash -c '
        source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1
        find_firmware "$2" >/dev/null 2>&1; rc=$?
        echo "$rc ${FW_CODE:-} ${FW_VARS:-}"' _ "$SCRIPT_DIR" "$arch"
}
X="$WORK/xdg"
desc "$X/qemu/firmware" 01-fixture x86_64 flash raw '' 'pc-q35-*'
desc "$X/qemu/firmware" 01-fixture-arm aarch64 flash raw verbose-static 'virt-*'
check "find_firmware X64 boots the descriptor rule's pick" \
    "$(ff X64 XDG_CONFIG_HOME="$X")" "0 $FW/01-fixture.code $FW/01-fixture.vars"
check "find_firmware AARCH64 too" \
    "$(ff AARCH64 XDG_CONFIG_HOME="$X")" "0 $FW/01-fixture-arm.code $FW/01-fixture-arm.vars"
# The neutral path an axl-firmware release installs to is searched first,
# then axlvmpool's own install, then QEMU's: one basename in all three, each
# naming its own image, is the earliest directory's.
N="$WORK/neutral"
for d in "$N/data/axl-firmware/descriptors:neutral" "$N/data/axlvmpool/firmware/descriptors:own" \
         "$N/cfg/qemu/firmware:cfg"; do
    desc "${d%:*}" 10-rel x86_64 flash raw '' 'pc-q35-*' "$FW/10-rel-${d##*:}.code"
done
check "find_firmware searches \$XDG_DATA_HOME/axl-firmware/descriptors first" \
    "$(ff X64 XDG_CONFIG_HOME="$N/cfg" XDG_DATA_HOME="$N/data")" "0 $FW/10-rel-neutral.code $FW/10-rel.vars"
rm "$N/data/axl-firmware/descriptors/10-rel.json"
check "...then axlvmpool's own install, before \$XDG_CONFIG_HOME" \
    "$(ff X64 XDG_CONFIG_HOME="$N/cfg" XDG_DATA_HOME="$N/data")" "0 $FW/10-rel-own.code $FW/10-rel.vars"
: > "$WORK/env.code"; : > "$WORK/env.vars"
X2="$WORK/xdg2"
DRIVERS="$GPU" desc "$X2/qemu/firmware" 01-nofs x86_64 flash raw '' 'pc-q35-*'
desc "$X2/qemu/firmware" 02-both x86_64 flash raw '' 'pc-q35-*'
check "find_firmware requires the drivers too: a first-in-line image without VirtioFsDxe loses to one with" \
    "$(ff X64 XDG_CONFIG_HOME="$X2")" "0 $FW/02-both.code $FW/02-both.vars"
X3="$WORK/xdg3"
DRIVERS="$GPU" desc "$X3/qemu/firmware" 01-only-nofs x86_64 flash raw '' 'pc-q35-*'
check "AXL_FIRMWARE_SEARCH pins the search: those directories alone, no host image" \
    "$(ff X64 AXL_FIRMWARE_SEARCH="$X3/qemu/firmware")" "0 $FW/01-only-nofs.code $FW/01-only-nofs.vars"
# An empty component ("a::b", a trailing ":") is no directory -- never ".",
# which would make the current directory's descriptors part of the pin --
# and a relative one is refused: a pin names its directories exactly.
CWDD="$WORK/cwd-desc"
desc "$CWDD" 00-cwd x86_64 flash raw '' 'pc-q35-*'
check "an empty AXL_FIRMWARE_SEARCH component is skipped, never the current directory" \
    "$(cd "$CWDD" && ff X64 AXL_FIRMWARE_SEARCH="$X3/qemu/firmware::")" "0 $FW/01-only-nofs.code $FW/01-only-nofs.vars"
check "a relative AXL_FIRMWARE_SEARCH component is refused, said" \
    "$(cd "$WORK" && env XDG_CACHE_HOME="$WORK/ff-cache" AXL_FIRMWARE_SEARCH="cwd-desc" bash -c '
        source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; find_firmware X64; echo "rc=$?"' _ "$SCRIPT_DIR" 2>&1 \
        | sed 's/\x1b\[[0-9;]*m//g')" \
    "[ERROR] find_firmware: AXL_FIRMWARE_SEARCH names a relative directory (cwd-desc); a pin names absolute ones
rc=1"
check "...so the fallback's WARNING is the host's no matter: printed once, naming what it lacks" \
    "$(env XDG_CACHE_HOME="$WORK/ff-cache" AXL_FIRMWARE_SEARCH="$X3/qemu/firmware" bash -c '
        source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; find_firmware X64 2>&1 >/dev/null' _ "$SCRIPT_DIR")" \
    "axl-firmware-select: WARNING: no X64 image carries every required driver; using $X3/qemu/firmware/01-only-nofs.json, which lacks VirtioFsDxe"
mkdir -p "$WORK/badpy"
printf '#!/bin/sh\nexit 1\n' > "$WORK/badpy/python3"; chmod +x "$WORK/badpy/python3"
out=$(env XDG_CACHE_HOME="$WORK/ff-cache" AXL_FIRMWARE_SEARCH="$X3/qemu/firmware" PATH="$WORK/badpy:$PATH" bash -c '
        source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; find_firmware X64; echo "rc=$?"' _ "$SCRIPT_DIR" 2>&1 \
        | sed 's/\x1b\[[0-9;]*m//g')
check "a selector that FAILED (not 'none qualified') is said as such, never as a firmware verdict" \
    "$(head -1 <<< "$out")" "[ERROR] find_firmware: axl-firmware-select failed (exit 1) -- AXL_FIRMWARE_SEARCH ($X3/qemu/firmware) cannot be read"
check "...and a pinned search is refused for it: no host image decides instead" "$(tail -1 <<< "$out")" "rc=1"
out=$(env XDG_CACHE_HOME="$WORK/ff-cache" XDG_DATA_HOME="$WORK/no-data" XDG_CONFIG_HOME="$X" \
        PATH="$WORK/badpy:$WORK/vmp:$PATH" bash -c '
        source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; find_firmware X64; echo "rc=$?"' _ "$SCRIPT_DIR" 2>&1 \
        | sed 's/\x1b\[[0-9;]*m//g')
check "unpinned, the same failure is said, and the fixed paths decide" \
    "$(head -1 <<< "$out")" "[WARN] find_firmware: axl-firmware-select failed (exit 1) -- using the fixed paths"
# "None qualified" (exit 3) is a verdict on every candidate -- the fixed
# images are candidates of the same rule (--image) -- so nothing below it may
# boot one of them anyway: it is an error naming the reasons, pinned or not.
mkdir -p "$WORK/nonepy"
printf '#!/bin/sh\necho "axl-firmware-select: no X64 firmware among 1 descriptor(s) in /d" >&2\nexit 3\n' \
    > "$WORK/nonepy/python3"
chmod +x "$WORK/nonepy/python3"
check "unpinned, none qualified (exit 3) is an error, not a fixed image the rule rejected" \
    "$(env XDG_CACHE_HOME="$WORK/ff-cache" XDG_DATA_HOME="$WORK/no-data" XDG_CONFIG_HOME="$X" \
        PATH="$WORK/nonepy:$WORK/vmp:$PATH" bash -c '
        source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; find_firmware X64 2>&1 >/dev/null
        echo "rc=${PIPESTATUS[0]} FW=${FW_CODE:-}"' _ "$SCRIPT_DIR" | sed 's/\x1b\[[0-9;]*m//g')" \
    "axl-firmware-select: no X64 firmware among 1 descriptor(s) in /d
[ERROR] find_firmware: no usable X64 firmware (each candidate's reason above)
rc=1 FW="
check "the fixed images, in axlvmpool's candidate order (distribution's, then QEMU's bundled): ONE list" \
    "$(bash -c 'source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; _firmware_fixed_pairs X64 /S; _firmware_fixed_pairs AARCH64 /S' _ "$SCRIPT_DIR")" \
    "/usr/share/edk2/ovmf/OVMF_CODE.fd:/usr/share/edk2/ovmf/OVMF_VARS.fd
/usr/share/OVMF/OVMF_CODE.fd:/usr/share/OVMF/OVMF_VARS.fd
/usr/share/OVMF/OVMF_CODE_4M.fd:/usr/share/OVMF/OVMF_VARS_4M.fd
/usr/share/edk2-ovmf/x64/OVMF_CODE.fd:/usr/share/edk2-ovmf/x64/OVMF_VARS.fd
/S/edk2-x86_64-code.fd:/S/edk2-i386-vars.fd
/usr/share/edk2/aarch64/QEMU_EFI-pflash.raw:/usr/share/edk2/aarch64/vars-template-pflash.raw
/usr/share/AAVMF/AAVMF_CODE.fd:/usr/share/AAVMF/AAVMF_VARS.fd
/S/edk2-aarch64-code.fd:/S/edk2-arm-vars.fd"
echo "=== find_firmware asks axlvmpool first, when it is installed (its DESIGN item 101) ==="
# Its discovery holds the known-bad catalog; one answer for booted and pooled
# guests, not two copies of the rule.
: > "$WORK/vmp-code.fd"; : > "$WORK/vmp-vars.fd"
check "axlvmpool's pick (exit 0) is the firmware" \
    "$(ff X64 XDG_CONFIG_HOME="$X" VMP_RC=0 VMP_OUT="$WORK/vmp-code.fd"$'\t'"$WORK/vmp-vars.fd"$'\t'bundled)" \
    "0 $WORK/vmp-code.fd $WORK/vmp-vars.fd"
kb='axlvmpool: WARN known-bad edk2: /x/code.fd: no VirtioRng fix; fix: rebuild'
check "...its known-bad WARNING reaches the run" \
    "$(env XDG_CACHE_HOME="$WORK/ff-cache" PATH="$WORK/vmp:$PATH" VMP_RC=0 VMP_ERR="$kb" \
        VMP_OUT="$WORK/vmp-code.fd"$'\t'"$WORK/vmp-vars.fd"$'\t'bundled bash -c '
        source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; find_firmware X64 2>&1 >/dev/null' _ "$SCRIPT_DIR")" "$kb"
: > "$WORK/vmp.log"
check "axlvmpool finds none (exit 4): our own rule decides (the booted fallback)" \
    "$(ff X64 XDG_CONFIG_HOME="$X" VMP_RC=4 VMP_LOG="$WORK/vmp.log" VMP_ERR='axlvmpool firmware: none')" "0 $FW/01-fixture.code $FW/01-fixture.vars"
check "...it was asked" "$(wc -l < "$WORK/vmp.log")" "1"
check "axlvmpool answering without its fields (exit 0, no tab): no answer, said; our own rule" \
    "$(env XDG_CACHE_HOME="$WORK/ff-cache" XDG_DATA_HOME="$WORK/no-data" XDG_CONFIG_HOME="$X" PATH="$WORK/vmp:$PATH" \
        VMP_RC=0 VMP_OUT="$WORK/vmp-code.fd" bash -c '
        source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; find_firmware X64 2>&1 >/dev/null; echo "FW=$FW_CODE VARS=$FW_VARS"' _ "$SCRIPT_DIR" \
        | sed 's/\x1b\[[0-9;]*m//g')" \
    "[WARN] find_firmware: axlvmpool firmware answered '$WORK/vmp-code.fd', not code<TAB>vars<TAB>how -- choosing by QEMU's descriptors
FW=$FW/01-fixture.code VARS=$FW/01-fixture.vars"
: > "$WORK/vmp.log"
check "an axlvmpool without the verb (exit 2): our own rule, said nothing about it" \
    "$(env XDG_CACHE_HOME="$WORK/ff-cache" XDG_DATA_HOME="$WORK/no-data" XDG_CONFIG_HOME="$X" PATH="$WORK/vmp:$PATH" \
        VMP_LOG="$WORK/vmp.log" bash -c '
        source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; find_firmware X64 2>&1 >/dev/null' _ "$SCRIPT_DIR" | grep -c axlvmpool)" "0"
check "...though it was asked" "$(wc -l < "$WORK/vmp.log")" "1"
check "...nor with two of its three fields: the shape is the contract (code<TAB>vars<TAB>how)" \
    "$(ff X64 XDG_CONFIG_HOME="$X" VMP_RC=0 VMP_OUT="$WORK/vmp-code.fd"$'\t'"$WORK/vmp-vars.fd")" \
    "0 $FW/01-fixture.code $FW/01-fixture.vars"
out=$(env -u OVMF_CODE -u OVMF_VARS -u AAVMF_CODE -u AAVMF_VARS XDG_CACHE_HOME="$WORK/ff-cache" XDG_DATA_HOME="$WORK/no-data" XDG_CONFIG_HOME="$X" PATH="$WORK/vmp:$PATH" VMP_RC=1 bash -c '
        source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; find_firmware X64 2>&1 >/dev/null; echo "FW=$FW_CODE"' _ "$SCRIPT_DIR" \
        | sed 's/\x1b\[[0-9;]*m//g')
check "axlvmpool failing otherwise (exit 1): said once, with no empty reason" \
    "$(head -n -1 <<< "$out")" "[WARN] find_firmware: axlvmpool firmware failed (exit 1) -- choosing by QEMU's descriptors"
check "...then our own rule" "$(tail -1 <<< "$out")" "FW=$FW/01-fixture.code"
# Exit 5: axlvmpool's config file does not load (its DESIGN item 105). That
# file may PIN the firmware, so no firmware is chosen around it: an error
# naming axlvmpool's own line, never our rule's pick.
cfgerr="axlvmpool firmware: $WORK/cfg/axlvmpool/config.toml: line 3: expected '='"
ff5() {   # ff5 ARCH [VAR=VALUE...] -> find_firmware's stderr, then "rc=<rc> FW=<FW_CODE>"
    local arch="$1"
    shift
    env -u OVMF_CODE -u OVMF_VARS -u AAVMF_CODE -u AAVMF_VARS XDG_CACHE_HOME="$WORK/ff-cache" \
        XDG_DATA_HOME="$WORK/no-data" XDG_CONFIG_HOME="$X" PATH="$WORK/vmp:$PATH" VMP_RC=5 "$@" bash -c '
        source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; find_firmware "$2" 2>&1 >/dev/null
        echo "rc=$? FW=${FW_CODE:-}"' _ "$SCRIPT_DIR" "$arch" | sed 's/\x1b\[[0-9;]*m//g'
}
check "axlvmpool's config file does not load (exit 5): an error naming its line, no firmware chosen" \
    "$(ff5 X64 VMP_ERR="$cfgerr")" "[ERROR] find_firmware: $cfgerr -- axlvmpool's config file does not load, and it may pin the firmware: fix it, or set OVMF_CODE/OVMF_VARS
rc=1 FW="
check "...on AARCH64 too, naming its own override" \
    "$(ff5 AARCH64 VMP_ERR="$cfgerr")" "[ERROR] find_firmware: $cfgerr -- axlvmpool's config file does not load, and it may pin the firmware: fix it, or set AAVMF_CODE/AAVMF_VARS
rc=1 FW="
check "...and with nothing on its stderr, still said as what it is" \
    "$(ff5 X64)" "[ERROR] find_firmware: axlvmpool firmware exited 5 saying nothing -- axlvmpool's config file does not load, and it may pin the firmware: fix it, or set OVMF_CODE/OVMF_VARS
rc=1 FW="
: > "$WORK/vmp.log"
ff X64 AXL_FIRMWARE_SEARCH="$X/qemu/firmware" VMP_RC=0 VMP_LOG="$WORK/vmp.log" VMP_OUT="$WORK/vmp-code.fd"$'\t'"$WORK/vmp-vars.fd"$'\t'x >/dev/null
check "a pinned search (AXL_FIRMWARE_SEARCH) does not ask axlvmpool" "$(wc -l < "$WORK/vmp.log")" "0"
ff X64 XDG_CONFIG_HOME="$X" VMP_RC=0 VMP_LOG="$WORK/vmp.log" VMP_OUT="$WORK/vmp-code.fd"$'\t'"$WORK/vmp-vars.fd"$'\t'x >/dev/null
check "...control: the same call unpinned does" "$(wc -l < "$WORK/vmp.log")" "1"
check "OVMF_CODE / OVMF_VARS still win over every descriptor" \
    "$(ff X64 XDG_CONFIG_HOME="$X" OVMF_CODE="$WORK/env.code" OVMF_VARS="$WORK/env.vars")" \
    "0 $WORK/env.code $WORK/env.vars"
check "AAVMF_CODE / AAVMF_VARS too" \
    "$(ff AARCH64 XDG_CONFIG_HOME="$X" AAVMF_CODE="$WORK/env.code" AAVMF_VARS="$WORK/env.vars")" \
    "0 $WORK/env.code $WORK/env.vars"

echo "=== find_shell_efi's cache, for a firmware directory it cannot write ==="
# The distro firmware lives in a root-owned directory, so the Shell extracted
# from it is cached under XDG_CACHE_HOME -- keyed by the firmware it came
# from, found again on the next run, and written atomically (parallel tests
# extract at once, and a half-written Shell hangs the guest that boots it).
RO="$WORK/ro-fw"; mkdir -p "$RO"
printf 'not a firmware volume' > "$RO/CODE.fd"
chmod 555 "$RO"
CACHE="$WORK/cache"
sh_efi() {   # sh_efi [VAR=VALUE...] -> what find_shell_efi X64 prints last
    env XDG_CACHE_HOME="$CACHE" EDK2_DIR= "$@" bash -c '
        source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1
        FW_CODE="$2"
        key=$(_shell_cache_key)
        mkdir -p "$XDG_CACHE_HOME/axl"
        printf "MZ-seeded" > "$XDG_CACHE_HOME/axl/Shell_X64-$key.efi"
        find_shell_efi X64 2>/dev/null | tail -1' _ "$SCRIPT_DIR" "$RO/CODE.fd"
}
key=$(bash -c 'source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; FW_CODE="$2"; _shell_cache_key' _ "$SCRIPT_DIR" "$RO/CODE.fd")
check "a Shell cached for THIS firmware is found again, not re-extracted" \
    "$(sh_efi)" "$CACHE/axl/Shell_X64-$key.efi"
touch -d '2001-01-01' "$RO/CODE.fd" 2>/dev/null || true
key2=$(bash -c 'source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; FW_CODE="$2"; _shell_cache_key' _ "$SCRIPT_DIR" "$RO/CODE.fd")
check "...the key follows the firmware: a changed file is another key" \
    "$([[ -n "$key" && "$key" != "$key2" ]] && echo differs)" "differs"
chmod 755 "$RO"
# The write path: a firmware WITH a Shell in a read-only directory -- the
# Shell is extracted, cached under the user cache by THAT firmware's key, and
# the next call returns the cached file without extracting again.
RW="$WORK/ro-fw2"; mkdir -p "$RW"
"$MKFV" "$RW/CODE.fd" 7C04A583-9E3E-4F1C-AD65-E05268D0B4D1 "$FS" "$GPU"
chmod 555 "$RW"
first=$(env XDG_CACHE_HOME="$WORK/cache2" EDK2_DIR= bash -c '
    source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; FW_CODE="$2"
    find_shell_efi X64 2>/dev/null | tail -1' _ "$SCRIPT_DIR" "$RW/CODE.fd")
k2=$(bash -c 'source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; FW_CODE="$2"; _shell_cache_key' _ "$SCRIPT_DIR" "$RW/CODE.fd")
check "extracted from a read-only firmware: cached by that firmware's key" \
    "$first $(head -c2 "$first" 2>/dev/null)" "$WORK/cache2/axl/Shell_X64-$k2.efi MZ"
check "...no temp file left beside it" "$(find "$WORK/cache2/axl" -name '*.tmp' | wc -l)" "0"
touch -d '2001-01-01' "$first"
second=$(env XDG_CACHE_HOME="$WORK/cache2" EDK2_DIR= bash -c '
    source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; FW_CODE="$2"
    find_shell_efi X64 2>/dev/null | tail -1' _ "$SCRIPT_DIR" "$RW/CODE.fd")
check "...and found again, not re-extracted (the file is the one cached, untouched)" \
    "$second $(stat -c %Y "$second" | cut -c1-3)" "$first 978"
# A relative XDG_CACHE_HOME is ignored (the XDG spec): $HOME/.cache, never a
# directory under wherever the run happens to stand.
mkdir -p "$WORK/relcwd" "$WORK/h"
rel=$(cd "$WORK/relcwd" && env HOME="$WORK/h" XDG_CACHE_HOME=relcache EDK2_DIR= bash -c '
    source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; FW_CODE="$2"
    find_shell_efi X64 2>/dev/null | tail -1' _ "$SCRIPT_DIR" "$RW/CODE.fd")
check "a relative XDG_CACHE_HOME is \$HOME/.cache, not a directory under the cwd" \
    "$rel $([[ -e "$WORK/relcwd/relcache" ]] && echo cwd-written || echo cwd-clean)" \
    "$WORK/h/.cache/axl/Shell_X64-$k2.efi cwd-clean"
chmod 755 "$RW"
# A Shell taken from ANOTHER firmware (QEMU's bundled image, when FW_CODE holds
# none) is not FW_CODE's: never cached under its key or beside it.
NS="$WORK/noshell"; mkdir -p "$NS" "$WORK/q/bin" "$WORK/q/share/qemu"
"$MKFV" "$NS/CODE.fd" "$FS" "$GPU"
"$MKFV" "$WORK/q/share/qemu/edk2-x86_64-code.fd" 7C04A583-9E3E-4F1C-AD65-E05268D0B4D1
chmod 555 "$NS"
env XDG_CACHE_HOME="$WORK/cache3" EDK2_DIR= QEMU_DIR="$WORK/q/bin" bash -c '
    source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; FW_CODE="$2"
    find_shell_efi X64 >/dev/null 2>&1' _ "$SCRIPT_DIR" "$NS/CODE.fd"
k3=$(bash -c 'source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; FW_CODE="$2"; _shell_cache_key' _ "$SCRIPT_DIR" "$NS/CODE.fd")
check "a Shell extracted from another firmware is not cached as FW_CODE's" \
    "$([[ -e "$WORK/cache3/axl/Shell_X64-$k3.efi" ]] && echo cached-as-FW_CODE || echo not)" "not"
kb3=$(bash -c 'source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; _shell_cache_key "$2"' \
    _ "$SCRIPT_DIR" "$WORK/q/share/qemu/edk2-x86_64-code.fd")
check "...it is cached under THAT firmware's key" \
    "$([[ -f "$WORK/cache3/axl/Shell_X64-$kb3.efi" ]] && echo cached || echo absent)" "cached"
touch -d '2001-01-01' "$WORK/cache3/axl/Shell_X64-$kb3.efi"
again=$(env XDG_CACHE_HOME="$WORK/cache3" EDK2_DIR= QEMU_DIR="$WORK/q/bin" bash -c '
    source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; FW_CODE="$2"
    find_shell_efi X64 2>/dev/null | tail -1' _ "$SCRIPT_DIR" "$NS/CODE.fd")
check "...and found there again, not re-extracted (the file is the one cached, untouched)" \
    "$again $(stat -c %Y "$again" 2>/dev/null | cut -c1-3)" "$WORK/cache3/axl/Shell_X64-$kb3.efi 978"
pinned=$(env XDG_CACHE_HOME="$WORK/cache3" EDK2_DIR= QEMU_DIR="$WORK/q/bin" AXL_FIRMWARE_SEARCH="$WORK/none" bash -c '
    source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; FW_CODE="$2"
    find_shell_efi X64 2>/dev/null | tail -1; echo "rc=${PIPESTATUS[0]}"' _ "$SCRIPT_DIR" "$NS/CODE.fd")
check "pinned, QEMU's bundled image is the host's: neither its cached Shell nor an extraction" \
    "$(tr '\n' ' ' <<< "$pinned")" "rc=1 "
chmod 755 "$NS"
# FW_CODE's OWN Shell comes before one cached from QEMU's bundled image: that
# one is for a firmware with none of its own, never a stand-in for a Shell not
# extracted yet.
OWN="$WORK/own-fw"; mkdir -p "$OWN"
"$MKFV" "$OWN/CODE.fd" 7C04A583-9E3E-4F1C-AD65-E05268D0B4D1 "$FS" "$GPU"
chmod 555 "$OWN"
mkdir -p "$WORK/cache5/axl"
printf 'MZ-bundled' > "$WORK/cache5/axl/Shell_X64-$kb3.efi"
own=$(env XDG_CACHE_HOME="$WORK/cache5" EDK2_DIR= QEMU_DIR="$WORK/q/bin" bash -c '
    source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; FW_CODE="$2"
    find_shell_efi X64 2>/dev/null | tail -1' _ "$SCRIPT_DIR" "$OWN/CODE.fd")
ko=$(bash -c 'source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; _shell_cache_key "$2"' _ "$SCRIPT_DIR" "$OWN/CODE.fd")
check "a firmware with its own Shell gets it, not one cached from QEMU's bundled image" \
    "$own" "$WORK/cache5/axl/Shell_X64-$ko.efi"
chmod 755 "$OWN"

echo "=== find_shell_efi beside a writable firmware: keyed, the shipped name only read ==="
# Shell_<ARCH>.efi beside a firmware is one SHIPPED with it (a firmware
# release installs one); what is extracted is cached under the firmware's
# own key, so a firmware rebuilt in place is never served the old Shell.
WR="$WORK/wr-fw"; mkdir -p "$WR"
"$MKFV" "$WR/CODE.fd" 7C04A583-9E3E-4F1C-AD65-E05268D0B4D1 "$FS" "$GPU"
sh_wr() {   # sh_wr -> what find_shell_efi X64 prints last, for $WR/CODE.fd
    env XDG_CACHE_HOME="$WORK/cache4" EDK2_DIR= QEMU_DIR="$WORK/nowhere/bin" bash -c '
        source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; FW_CODE="$2"
        find_shell_efi X64 2>/dev/null | tail -1' _ "$SCRIPT_DIR" "$WR/CODE.fd"
}
kw=$(bash -c 'source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; _shell_cache_key "$2"' _ "$SCRIPT_DIR" "$WR/CODE.fd")
check "extracted beside a writable firmware: under its key, never the shipped name" \
    "$(sh_wr) $([[ -e "$WR/Shell_X64.efi" ]] && echo shipped-name || echo no-shipped-name)" \
    "$WR/Shell_X64-$kw.efi no-shipped-name"
"$MKFV" "$WR/CODE.fd" 7C04A583-9E3E-4F1C-AD65-E05268D0B4D1 "$FS"
touch -d '2002-02-02' "$WR/CODE.fd"
kw2=$(bash -c 'source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; _shell_cache_key "$2"' _ "$SCRIPT_DIR" "$WR/CODE.fd")
check "...the firmware rebuilt in place gets its own, not the old one" "$(sh_wr)" "$WR/Shell_X64-$kw2.efi"
# A Shell_X64.efi no release vouches for is not a shipped one: the extraction
# code before keying wrote exactly that name beside any writable firmware, and
# it would outlive every rebuild.
printf 'MZ-legacy' > "$WR/Shell_X64.efi"
check "an old unkeyed Shell_X64.efi beside a firmware is not taken as shipped" "$(sh_wr)" "$WR/Shell_X64-$kw2.efi"
# A release's manifest.json names its Shell, for its code image, with the
# Shell's sha256 (axl-firmware's docs/RELEASE-FORMAT.md): that one is used.
REL="$WORK/rel"; mkdir -p "$REL/x64"
"$MKFV" "$REL/x64/code.fd" 7C04A583-9E3E-4F1C-AD65-E05268D0B4D1 "$FS" "$GPU"
printf 'MZ-shipped' > "$REL/x64/Shell_X64.efi"
cat > "$REL/manifest.json" <<EOF
{ "format": 2, "release": "rel",
  "images": { "x64": { "arch": "x64", "flavour": "DEBUG",
    "code": { "path": "x64/code.fd" }, "vars": { "path": "x64/vars.fd" },
    "shell": { "path": "x64/Shell_X64.efi", "sha256": "$(sha256sum < "$REL/x64/Shell_X64.efi" | cut -c1-64)" } } } }
EOF
sh_rel() {
    env XDG_CACHE_HOME="$WORK/cache6" EDK2_DIR= QEMU_DIR="$WORK/nowhere/bin" bash -c '
        source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; FW_CODE="$2"
        find_shell_efi X64 2>/dev/null | tail -1' _ "$SCRIPT_DIR" "$REL/x64/code.fd"
}
check "a Shell its release's manifest names for that image is the one used" "$(sh_rel)" "$REL/x64/Shell_X64.efi"
printf 'MZ-changed' > "$REL/x64/Shell_X64.efi"
kr=$(bash -c 'source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; _shell_cache_key "$2"' _ "$SCRIPT_DIR" "$REL/x64/code.fd")
check "...not once its bytes differ from the manifest's sha256: extracted instead" "$(sh_rel)" "$REL/x64/Shell_X64-$kr.efi"
check "...and that is WARNED (a damaged or altered install), not passed over in silence" \
    "$(env XDG_CACHE_HOME="$WORK/cache6" EDK2_DIR= QEMU_DIR="$WORK/nowhere/bin" bash -c '
        source "$1/../../scripts/axl-common.sh" >/dev/null 2>&1; FW_CODE="$2"
        find_shell_efi X64 2>&1 >/dev/null' _ "$SCRIPT_DIR" "$REL/x64/code.fd" | sed 's/\x1b\[[0-9;]*m//g' | grep -F WARN)" \
    "[WARN] find_shell_efi: $REL/x64/Shell_X64.efi does not match the sha256 $REL/manifest.json lists -- using the firmware's own Shell, extracted"

echo "=== the console's text modes, from a release's manifest, and the fit to a terminal ==="
# An interactive run fits the guest console to the user's terminal: the
# largest of the firmware's text modes for that display that the terminal
# holds (by area: 130x50 gets 128x40, not 80x50), from the measured list in
# its release's manifest.json (images.<dir>.measured.text_modes.<display>).
TM="$WORK/tm"; mkdir -p "$TM/x64"
"$MKFV" "$TM/x64/code.fd" "$FS" "$GPU"
cp "$SCRIPT_DIR/fixtures/firmware-text-modes/manifest.json" "$TM/manifest.json"
tmodes() { "$SEL" --text-modes "$TM/x64/code.fd" "$@" 2>&1; echo "rc=$?"; }
check "--text-modes lists a display's modes, one 'C R' a line" \
    "$(tmodes --display std-vga)" "80 25
100 31
128 40
160 42
rc=0"
check "--fit picks the largest mode the terminal holds, by area (130x50: 128x40, not 80x50)" \
    "$(tmodes --display serial --fit 130x50)" "128 40
rc=0"
check "...a terminal exactly a mode's size gets that mode" \
    "$(tmodes --display std-vga --fit 160x42)" "160 42
rc=0"
check "...one column short of it, the next smaller" \
    "$(tmodes --display std-vga --fit 159x42)" "128 40
rc=0"
check "...a terminal smaller than every mode gets the smallest (the best there is)" \
    "$(tmodes --display serial --fit 60x20)" "80 25
rc=0"
check "a display the manifest has no list for is said (exit 3), never a guess" \
    "$(tmodes --display virtio-gpu --fit 200x60)" "no text modes for display virtio-gpu in $TM/manifest.json
rc=3"
check "...as is an image no release manifest names (exit 3)" \
    "$("$SEL" --text-modes "$FW/40-plain.code" --display serial 2>&1; echo "rc=$?")" "no release manifest above $FW/40-plain.code
rc=3"
check "...and a --fit that is not COLSxROWS is a usage error (exit 2)" \
    "$(tmodes --display serial --fit 130)" "axl-firmware-select: --fit '130' is not COLSxROWS
rc=2"
check "a display that is not one a release measures is a usage error (exit 2), not 'no list'" \
    "$(tmodes --display std_vga 2>&1 | sed -n '$p;/invalid choice/{s/.*argument --display: //;p}')" \
    "invalid choice: 'std_vga' (choose from serial, std-vga, virtio-gpu, bochs-display)
rc=2"
check "a mode that is not two positive integers is skipped (a JSON true is not 1)" \
    "$(tmodes --display bochs-display)" "80 25
100 31
rc=0"
check "--current: the mode the console starts in (a run that sets none)" \
    "$(tmodes --display std-vga --current)" "160 42
rc=0"
check "...and a display with no recorded current mode says so (exit 3)" \
    "$(tmodes --display bochs-display --current)" "no current text mode for display bochs-display for $TM/x64/code.fd
rc=3"
check "...--current with --fit is a usage error (exit 2)" \
    "$(tmodes --display std-vga --current --fit 130x50)" "axl-firmware-select: --fit and --current are exclusive
rc=2"

echo "=== run-qemu.sh --mount: no driver hunt when the firmware carries VirtioFsDxe ==="
# --mount stages a standalone VirtioFsDxe.efi found beside the firmware, and
# warns when there is none -- noise when the firmware has it built in, which
# the driver check already knows.
MNT="$WORK/mnt"; mkdir -p "$MNT"
: > "$WORK/app.efi"; printf 'MZ' > "$WORK/app.efi"
# A stub QEMU: the dry run reads no host QEMU (or its bundled firmware).
mkdir -p "$WORK/mq/bin"
printf '#!/bin/sh\nexit 0\n' > "$WORK/mq/bin/qemu-system-x86_64"
chmod +x "$WORK/mq/bin/qemu-system-x86_64"
mount_warns() {   # mount_warns CODE -> how many no-driver warning lines a dry run on that firmware prints
    env OVMF_CODE="$1" OVMF_VARS="$FW/mount.vars" XDG_CACHE_HOME="$WORK/ff-cache" QEMU_DIR="$WORK/mq/bin" \
        QEMU_DRYRUN=1 "$SCRIPT_DIR/../../scripts/run-qemu.sh" --mount "$MNT" "$WORK/app.efi" 2>&1 \
        | grep -c 'no standalone VirtioFsDxe.efi found' || true
}
: > "$FW/mount.vars"
"$MKFV" "$FW/mount-hasfs.fd" "$FS" "$GPU"
"$MKFV" "$FW/mount-nofs.fd" "$GPU"
check "a firmware carrying VirtioFsDxe: --mount does not warn" "$(mount_warns "$FW/mount-hasfs.fd")" "0"
check "...control: one without it still warns" "$(mount_warns "$FW/mount-nofs.fd")" "1"
head -c 4096 /dev/zero > "$FW/mount-unread.fd"
check "...and one whose volumes could not be read (CANNOT, not a driver list) warns too" \
    "$(mount_warns "$FW/mount-unread.fd")" "1"

echo "=== run-qemu.sh: no Shell is a named error, not a boot that waits ==="
# The staged startup.nsh needs a Shell on the boot volume. Firmware once
# supplied one (Boot0002 "EFI Internal Shell" with no bootable disk);
# edk2-stable202602 waits at "No bootable option or device was found"
# instead, so a run with no Shell would hang until its timeout. A pinned
# search (AXL_FIRMWARE_SEARCH) takes nothing from the host's install -- its
# packaged Shell neither -- so a fixture firmware with no Shell has none.
NSQ="$WORK/nsq"; mkdir -p "$NSQ/q/bin"
printf '#!/bin/sh\nexit 0\n' > "$NSQ/q/bin/qemu-system-x86_64"
chmod +x "$NSQ/q/bin/qemu-system-x86_64"
"$MKFV" "$NSQ/code.fd" "$FS" "$GPU"
"$MKFV" "$NSQ/shell.fd" 7C04A583-9E3E-4F1C-AD65-E05268D0B4D1 "$FS" "$GPU"
: > "$NSQ/vars.fd"
noshell_run() {   # noshell_run CODE -> "<rc>|<the run's ERROR lines>"
    local out rc
    out=$(env -u EDK2_DIR OVMF_CODE="$1" OVMF_VARS="$NSQ/vars.fd" XDG_CACHE_HOME="$NSQ/cache" \
        QEMU_DIR="$NSQ/q/bin" AXL_FIRMWARE_SEARCH="$NSQ/none" QEMU_DRYRUN=1 \
        timeout 60 "$SCRIPT_DIR/../../scripts/run-qemu.sh" --no-cpu-warn --timeout 5 \
        "$WORK/app.efi" 2>&1)
    rc=$?
    printf '%s|%s' "$rc" "$(grep '^ERROR' <<< "$out")"
}
check "a pinned search and a firmware with no Shell: exit 1, naming it" \
    "$(noshell_run "$NSQ/code.fd")" \
    "1|ERROR: no UEFI Shell found for X64 and firmware $NSQ/code.fd (find_shell_efi above says where it looked); pass --shell FILE"
check "...control: the same run on a firmware carrying a Shell boots" \
    "$(noshell_run "$NSQ/shell.fd")" "0|"

echo ""
printf "firmware-select: %d passed, %d failed\n" "$PASS" "$FAIL"
[[ $FAIL -eq 0 ]]
