#!/bin/bash
# check-pack-optin.sh -- a driver loader that never asked for packed images
# must not carry the LZMA decoder.
#
# AXL's loaders RECOGNISE an `axl-efi-pack` image by its section table
# (axl_pack_find_payload, a few hundred bytes), but only
# axl_driver_support_packed() (src/util/axl-driver-packed.c) links the
# unpacker -- axl_pack_unpack and the LzmaDec_* decoder, about 11 KB --
# into them. Any other reference from the common load path drags the decoder
# into every image that loads a driver or an application, which a consumer
# measured as most of a 31 KB growth in one release.
#
# The probes are test/integration/pack-optin-probe.c, linked as the build
# links any application:
#   pack-optin-load       axl_driver_load alone
#   pack-optin-image      axl_image_load alone
#   pack-optin-all        every public loader that reaches the buffer choke
#                         point (staging excepted: it reads packs itself)
# must each carry the loader they call, the detection (axl_pack_find_payload),
# and NO Lzma* symbol and no axl_pack_unpack. The controls
#   pack-optin-load-ctl   pack-optin-load + axl_driver_support_packed()
#   pack-optin-image-ctl  pack-optin-image + the same
# must carry both: they show the gate can see what it looks for.
#
# Usage: check-pack-optin.sh --tree DIR --binutils-prefix PREFIX
set -uo pipefail
TREE="" CROSS="" CROSS_SET=0
while [[ $# -gt 0 ]]; do
    case "$1" in
        --tree) TREE="$2"; shift 2 ;;
        --binutils-prefix) CROSS="$2"; CROSS_SET=1; shift 2 ;;
        *) echo "check-pack-optin: unknown argument '$1'" >&2; exit 2 ;;
    esac
done
# An EMPTY prefix is allowed (the host nm); an absent one is not.
[[ -n "$TREE" && "$CROSS_SET" == 1 ]] || { echo "usage: $0 --tree DIR --binutils-prefix P" >&2; exit 2; }

bad=0
declare -A SYMS
declare -A EFI_SIZE

# Read one probe's symbols into SYMS[$1] ("name size" lines). A probe that is
# missing, or that nm cannot read, is a FAILURE: an empty symbol list is
# indistinguishable from "no decoder" and would pass forever.
read_probe() {
    local name="$1" so="$TREE/$1.so" efi="$TREE/$1.efi" out
    if [[ ! -f "$so" || ! -f "$efi" ]]; then
        echo "check-pack-optin: FAIL -- $name.so / $name.efi not built under $TREE."
        echo "  Build the tree first (scripts/axl-build.sh ARCH=.. all)."
        return 1
    fi
    # stdout alone is the symbol list: a warning nm prints on a successful
    # run must not be parsed as a symbol. On failure, its reason is shown.
    if ! out=$("${CROSS}nm" -S --radix=d --defined-only "$so" 2>/dev/null); then
        echo "check-pack-optin: FAIL -- ${CROSS}nm could not read $so."
        echo "  A gate that cannot see reports clean forever."
        echo "  $("${CROSS}nm" -S --radix=d --defined-only "$so" 2>&1 >/dev/null)"
        return 1
    fi
    # Symbols with a size have four fields: value size type name.
    SYMS[$name]=$(awk 'NF == 4 { print $4, $2 + 0 } NF == 3 { print $3, 0 }' <<< "$out")
    if [[ -z "${SYMS[$name]}" ]]; then
        echo "check-pack-optin: FAIL -- ${CROSS}nm listed no symbols in $so."
        return 1
    fi
    EFI_SIZE[$name]=$(stat -c %s "$efi")
}

has() {     # has PROBE SYMBOL-ERE -> 0 when any symbol name matches
    awk -v re="$2" '$1 ~ re { found = 1 } END { exit !found }' <<< "${SYMS[$1]}"
}
bytes() {   # bytes PROBE SYMBOL-ERE -> summed sizes of the matching symbols
    awk -v re="$2" '$1 ~ re { s += $2 } END { print s + 0 }' <<< "${SYMS[$1]}"
}

DECODER='^(Lzma|axl_pack_unpack$)'

for p in pack-optin-load pack-optin-image pack-optin-all \
         pack-optin-load-ctl pack-optin-image-ctl; do
    read_probe "$p" || exit 1
done

# The probes must hold what they claim to call: a probe whose call was
# optimised away would pass for the wrong reason.
expect() {  # expect PROBE ERE yes|no WHAT
    local got=no
    has "$1" "$2" && got=yes
    if [[ "$got" != "$3" ]]; then
        echo "check-pack-optin: FAIL -- $1: $4 (want $3, got $got)"
        bad=$((bad + 1))
    fi
}
expect pack-optin-load '^axl_driver_load$' yes "links axl_driver_load"
expect pack-optin-image '^axl_image_load$' yes "links axl_image_load"
expect pack-optin-all '^axl_service_reload_buffer$' yes "links axl_service_reload_buffer"
for p in pack-optin-load pack-optin-image pack-optin-all; do
    expect "$p" '^axl_pack_find_payload$' yes "links the packed-image detection"
    expect "$p" "$DECODER" no "links the LZMA decoder or axl_pack_unpack without axl_driver_support_packed()"
    expect "$p" '^axl_driver_support_packed$' no "links axl_driver_support_packed, which it never calls"
done
for p in pack-optin-load-ctl pack-optin-image-ctl; do
    expect "$p" '^axl_pack_unpack$' yes "control: links axl_pack_unpack"
    expect "$p" '^Lzma' yes "control: links the LZMA decoder"
done

if (( bad )); then
    echo "  A reference to axl_pack_unpack from the common load path links the decoder"
    echo "  into every loader. It belongs behind the hook axl_driver_support_packed()"
    echo "  installs (src/util/axl-driver-packed.c, src/util/axl-driver-internal.h)."
    exit 1
fi
for p in load image; do
    off=pack-optin-$p on=pack-optin-$p-ctl
    echo "check-pack-optin: $off.efi ${EFI_SIZE[$off]} B; with axl_driver_support_packed()" \
         "${EFI_SIZE[$on]} B (+$(( EFI_SIZE[$on] - EFI_SIZE[$off] )));" \
         "decoder symbols $(bytes "$on" "$DECODER") B"
done
echo "check-pack-optin: clean -- 3 probes without the decoder, 2 controls with it."
