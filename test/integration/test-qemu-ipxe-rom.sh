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
# THE FIX is a ROM built from a newer iPXE: the distribution's own
# (ipxe-roms-qemu on Fedora/RHEL/AlmaLinux, ipxe-qemu on Debian/Ubuntu),
# which scripts/qemu-patches/install-ipxe-roms.sh judges and installs
# (docs/DEBUGGING.md, "Locally carried QEMU patches").
#
# WHAT IT ASKS. The ROM a QEMU loads is the first `efi-<nic>.rom` in its data
# directories, in the order `qemu -L help` prints them (QEMU resolves them
# relative to its own binary). This test asks the QEMU find_qemu resolves
# (QEMU_DIR first, as every booted test does) for that list, finds each ROM
# the same way QEMU does, and judges the iPXE its x64 driver carries -- the
# driver expanded in-tree, its version string read
# (lib/efi-rom-image.py --ipxe-verdict, the judge the installer uses):
#   - older than v1.21.1, the first release holding e10a40d41f (QEMU 10.0.0's
#     are 1.20.1+)                                       -> FAIL, naming the fix;
#   - v1.21.1 or newer, or an unversioned (tarball) build naming a commit
#     known to hold the fix (AlmaLinux's 1.0.0+ (de8a0821))  -> PASS;
#   - an unversioned build of a commit not known here        -> SKIP, naming it;
#   - a ROM it cannot judge (no EFI image, a driver that does not expand, no
#     iPXE version in it)                                    -> FAIL: QEMU
#     would load it, and a judge that cannot see proves nothing.
# Judged by version, not by a list of builds' sha256, so a distribution's
# rebuild of a fixed iPXE passes without this file learning its bytes.
# No QEMU at all is a SKIP (another box, CI without one). A QEMU that cannot
# list its data directories is a FAIL: its ROM cannot be found.
#
# ITS CONTROLS. Before judging the real QEMU: the same resolution runs
# against a stub QEMU whose `-L help` lists two directories, the ROM only in
# the second: it must find that one, and then the first once it has one. The
# judge runs on stub ROMs (efi-rom-image.py --stub-rom) carrying QEMU
# 10.0.0's iPXE version, a fixed one and an unknown tarball build, and must
# say stale, fixed and unknown. And the installer must refuse a directory
# holding only a stale ROM, changing nothing, and install the fixed one from
# the next directory it is given, byte for byte. (QEMU 10.0.0's real ROMs
# are judged stale by test/harness/test_efi_rom_image.py on a host that has
# them.)
#
# Usage: ./test/integration/test-qemu-ipxe-rom.sh

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
source "$PROJECT_DIR/scripts/axl-trap.sh"     # axl_trap_exit
source "$PROJECT_DIR/scripts/axl-common.sh"   # find_qemu

JUDGE="$PROJECT_DIR/test/integration/lib/efi-rom-image.py"
INSTALL="$PROJECT_DIR/scripts/qemu-patches/install-ipxe-roms.sh"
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

# --- control: the judge sees a stale, a fixed and an unknown iPXE ----------
mkdir -p "$WORK/stale" "$WORK/fixed" "$WORK/unknown"
for v in "stale:1.20.1+ (g4bd0)" "fixed:1.21.1+ (g969c)" "unknown:1.0.0+ (0123abcd)"; do
    d=${v%%:*}
    for nic in e1000 e1000e; do
        python3 -I "$JUDGE" --stub-rom "${v#*:}" "$WORK/$d/efi-$nic.rom"
    done
    got=$(python3 -I "$JUDGE" --ipxe-verdict "$WORK/$d/efi-e1000.rom" 2>&1)
    if [[ "$got" == "$d: ${v#*:}" ]]; then
        pass "control: a ROM carrying iPXE ${v#*:} is judged $d"
    else
        fail "control: a ROM carrying iPXE ${v#*:}: expected '$d: ${v#*:}', judged '$got'"
    fi
done

# --- control: the installer refuses a stale ROM and installs a fixed one ---
mkdir -p "$WORK/prefix/share/qemu"
echo stock > "$WORK/prefix/share/qemu/efi-e1000.rom"
echo stock > "$WORK/prefix/share/qemu/efi-e1000e.rom"
out=$("$INSTALL" --from "$WORK/stale" "$WORK/prefix" 2>&1); rc=$?
if [[ $rc -eq 1 && "$(cat "$WORK/prefix/share/qemu/efi-e1000.rom")" == stock ]] \
        && grep -qxF "install-ipxe-roms: no fixed efi-e1000.rom in $WORK/stale -- found: $WORK/stale/efi-e1000.rom (stale: 1.20.1+ (g4bd0))" <<< "$out"; then
    pass "control: the installer refuses a directory holding only a stale ROM, and changes nothing"
else
    fail "control: the installer given only a stale ROM (rc=$rc, want 1 and the ROM untouched): $out"
fi
out=$("$INSTALL" --from "$WORK/stale" --from "$WORK/fixed" "$WORK/prefix" 2>&1); rc=$?
if [[ $rc -eq 0 ]] && cmp -s "$WORK/fixed/efi-e1000.rom" "$WORK/prefix/share/qemu/efi-e1000.rom" \
        && cmp -s "$WORK/fixed/efi-e1000e.rom" "$WORK/prefix/share/qemu/efi-e1000e.rom" \
        && grep -qxF "install-ipxe-roms: $WORK/prefix/share/qemu/efi-e1000e.rom <- $WORK/fixed/efi-e1000e.rom (fixed: 1.21.1+ (g969c))" <<< "$out"; then
    pass "control: the installer passes over the stale ROM and installs the fixed one, byte for byte"
else
    fail "control: the installer given a stale then a fixed ROM (rc=$rc, want 0 and the fixed bytes): $out"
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
    if ! v=$(python3 -I "$JUDGE" --ipxe-verdict "$path" 2>&1); then
        fail "$rom: $path cannot be judged ($v) -- QEMU would load it, and its iPXE cannot be seen"
        continue
    fi
    case "$v" in
        fixed:*)
            pass "$rom: $path is iPXE ${v#fixed: }, which restores the TPL it was entered at" ;;
        stale:*)
            fail "$rom: $path is iPXE ${v#stale: }, older than v1.21.1 -- its iPXE drops below the caller's TPL inside SNP calls and corrupts MnpDxe on x64 guests; install the distribution's ROM over it: scripts/qemu-patches/install-ipxe-roms.sh <qemu-install> (docs/DEBUGGING.md, \"Locally carried QEMU patches\")" ;;
        *)
            echo "  SKIP: $rom: $path is an unversioned iPXE build (${v#*: }) of a commit this test does not know -- cannot tell whether it holds e10a40d41f"
            SKIP=$((SKIP + 1)) ;;
    esac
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
