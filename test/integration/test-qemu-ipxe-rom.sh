#!/bin/bash
# test-meta: arch=x64 needs= est=1 local-only=0 guest=none
# guest=none: host check: asks the QEMU binary for its data directories
#   (`-L help`) and hashes the ROMs there; no guest boots.
# test-qemu-ipxe-rom.sh -- the x64 QEMU the tests run must not load QEMU
# 10.0.0's bundled iPXE option ROM for e1000 or e1000e.
#
# THE DEFECT. QEMU 10.0.0 ships efi-e1000.rom and efi-e1000e.rom built from
# an iPXE older than upstream e10a40d41f ("[efi] Avoid dropping below TPL as
# at entry to iPXE", 2020). Its efi_currticks() does
# RestoreTPL(TPL_APPLICATION) / RaiseTPL(TPL_CALLBACK) on every timer read,
# so pending TPL_CALLBACK events run INSIDE SNP calls: MnpDxe's MnpSystemPoll
# re-enters MnpReceivePacket nested and corrupts its buffer lists. Under
# load, after a snapshot restore, a DEBUG OVMF ASSERTs; a release one spins a
# vCPU at 100% with a dead NIC and a deaf pool agent. The x64 guests' NIC is
# e1000 (common-test.sh _test_nic_device, the pool's X64 standard class), and
# iPXE's ROM is the driver OVMF binds to it. virtio-net guests load no iPXE.
#
# THE FIX is a ROM built from a newer iPXE: the maintainers' install carries
# AlmaLinux's ipxe-roms-qemu ROMs (docs/DEBUGGING.md, "Locally carried QEMU
# patches", where the reinstall after a QEMU rebuild is spelled out).
#
# WHAT IT ASKS. The ROM a QEMU loads is the first `efi-<nic>.rom` in its data
# directories, in the order `qemu -L help` prints them (QEMU resolves them
# relative to its own binary). This test asks the QEMU find_qemu resolves
# (QEMU_DIR first, as every booted test does) for that list, finds each ROM
# the same way QEMU does, and judges its sha256:
#   - one of QEMU 10.0.0's stock ROMs           -> FAIL, naming the fix;
#   - one of the known fixed ROMs               -> PASS;
#   - anything else (a distro's own iPXE build) -> SKIP, naming the sha: the
#     test cannot tell an unknown build's iPXE, and says so rather than pass.
# No QEMU at all is a SKIP (another box, CI without one). A QEMU that cannot
# list its data directories is a FAIL: its ROM cannot be found, so a missing
# stock sha would prove nothing.
#
# ITS CONTROL. Before judging the real QEMU, the same resolution runs against
# a stub QEMU whose `-L help` lists two directories, the ROM only in the
# second: it must find that one, and then the first once it has one. The
# stock-sha verdict needs the stock bytes, which the tree does not carry: it
# was shown by pointing QEMU_DIR at an install still holding them (FAIL on
# both ROMs).
#
# Usage: ./test/integration/test-qemu-ipxe-rom.sh

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
source "$PROJECT_DIR/scripts/axl-trap.sh"     # axl_trap_exit
source "$PROJECT_DIR/scripts/axl-common.sh"   # find_qemu

# QEMU 10.0.0's pc-bios ROMs: the iPXE that drops below the caller's TPL.
declare -A STOCK_SHA=(
    [f37222fcdf0481bfbaf7a16d9aaf740aeb41d3d24c187801eb6e9a628cec0fc8]="efi-e1000.rom of QEMU 10.0.0"
    [102c20348be2d0ebe45a77b076b31848182c2f7b4364775b6bc2ece6e97b4024]="efi-e1000e.rom of QEMU 10.0.0"
)
# ipxe-roms-qemu-20240119-5.gitde8a0821.el10.alma.1 (iPXE de8a0821).
declare -A FIXED_SHA=(
    [6a96abd6265172b16e5963bea3f96a8cb89876d8f01a4ac0a6f731d123e99158]="8086100e.rom of ipxe-roms-qemu-20240119-5.gitde8a0821.el10.alma.1"
    [30beb76dfd5496a3bd4c864952d7eccfe9a05df349c844ddebb9abbf3690a0ac]="808610d3.rom of ipxe-roms-qemu-20240119-5.gitde8a0821.el10.alma.1"
)
ROMS=(efi-e1000.rom efi-e1000e.rom)

PASS=0
FAIL=0
SKIP=0
pass() { echo "PASS: $*"; PASS=$((PASS + 1)); }
fail() { echo "FAIL: $*"; FAIL=$((FAIL + 1)); }

WORK=$(mktemp -d "${TMPDIR:-/tmp}/qemu-ipxe-rom.XXXXXX") || { echo "FAIL: mktemp"; exit 1; }
axl_trap_exit 'rm -rf "$WORK"'

# rom_dirs QEMU_BIN -- QEMU's data directories, one per line, in its search
# order. Fails (status 1) when the binary cannot list them.
rom_dirs() {
    local out
    out=$("$1" -L help 2>&1) || { printf '%s\n' "$out" >&2; return 1; }
    [[ -n "$out" ]] || return 1
    printf '%s\n' "$out"
}

# find_rom QEMU_BIN NAME -- the file QEMU would load for NAME (symlinks
# resolved), or nothing when no data directory has it. Status 1 when the
# directories cannot be listed.
find_rom() {
    local dirs d
    dirs=$(rom_dirs "$1") || return 1
    while IFS= read -r d; do
        if [[ -f "$d/$2" ]]; then
            readlink -f "$d/$2"
            return 0
        fi
    done <<< "$dirs"
    return 0
}

# --- control: the resolution finds the ROM QEMU would --------------------
mkdir -p "$WORK/stub/bin" "$WORK/stub/first" "$WORK/stub/second"
cat > "$WORK/stub/bin/qemu-system-x86_64" <<EOF
#!/bin/bash
[[ "\$*" == "-L help" ]] || exit 2
echo "$WORK/stub/first"
echo "$WORK/stub/second"
EOF
chmod +x "$WORK/stub/bin/qemu-system-x86_64"
echo control > "$WORK/stub/second/efi-e1000.rom"
got=$(find_rom "$WORK/stub/bin/qemu-system-x86_64" efi-e1000.rom)
if [[ "$got" == "$WORK/stub/second/efi-e1000.rom" ]]; then
    pass "control: the ROM is found in the second data directory when the first lacks it"
else
    fail "control: expected $WORK/stub/second/efi-e1000.rom, found '${got}' -- the resolution cannot see QEMU's ROM"
fi
echo first > "$WORK/stub/first/efi-e1000.rom"
got=$(find_rom "$WORK/stub/bin/qemu-system-x86_64" efi-e1000.rom)
if [[ "$got" == "$WORK/stub/first/efi-e1000.rom" ]]; then
    pass "control: the first data directory wins, as in QEMU's own search"
else
    fail "control: expected $WORK/stub/first/efi-e1000.rom, found '${got}'"
fi

# --- the real QEMU ---------------------------------------------------------
if ! QEMU_BIN=$(find_qemu X64 2>/dev/null); then
    echo "SKIP: no qemu-system-x86_64 found (find_qemu) -- no ROM to judge"
    exit 77
fi
echo "  QEMU: $QEMU_BIN"
if ! rom_dirs "$QEMU_BIN" > "$WORK/dirs" 2> "$WORK/dirs.err"; then
    fail "'$QEMU_BIN -L help' did not list its data directories -- cannot find the ROMs it loads"
    sed 's/^/      /' "$WORK/dirs.err" | head -5
    echo "Results: $PASS passed, $FAIL failed"
    exit 1
fi

for rom in "${ROMS[@]}"; do
    path=$(find_rom "$QEMU_BIN" "$rom")
    if [[ -z "$path" ]]; then
        echo "  SKIP: $rom: in none of QEMU's data directories ($(paste -sd' ' "$WORK/dirs")) -- QEMU would start that NIC without a ROM"
        SKIP=$((SKIP + 1))
        continue
    fi
    if ! sha=$(sha256sum "$path" 2>&1); then
        fail "$rom: $path could not be read: $sha"
        continue
    fi
    sha=${sha%% *}
    if [[ -n "${STOCK_SHA[$sha]:-}" ]]; then
        fail "$rom: $path is ${STOCK_SHA[$sha]} (sha256 $sha) -- its iPXE drops below the caller's TPL inside SNP calls and corrupts MnpDxe on x64 guests; install AlmaLinux's ipxe-roms-qemu ROM over it (docs/DEBUGGING.md, \"Locally carried QEMU patches\")"
    elif [[ -n "${FIXED_SHA[$sha]:-}" ]]; then
        pass "$rom: $path is ${FIXED_SHA[$sha]}"
    else
        echo "  SKIP: $rom: $path (sha256 $sha) is neither QEMU 10.0.0's stock ROM nor a known fixed one -- cannot tell its iPXE"
        SKIP=$((SKIP + 1))
    fi
done

echo "Results: $PASS passed, $FAIL failed, $SKIP skipped"
if (( FAIL > 0 )); then
    exit 1
fi
if (( SKIP > 0 )); then
    echo "SKIP: $SKIP of ${#ROMS[@]} ROMs could not be judged"
    exit 77
fi
exit 0
