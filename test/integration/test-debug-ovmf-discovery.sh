#!/bin/bash
# test-meta: arch=none needs=python3 est=3 local-only=0
# test-debug-ovmf-discovery.sh -- where a DEBUG OVMF is found, and what a
# test does without one.
#
# Tests that need a DEBUG OVMF (pool cleared on free, ASSERTs compiled in)
# find it through ONE point, find_debug_ovmf (scripts/axl-common.sh):
# $AXL_OVMF_DEBUG_DIR when it is set -- and then only there -- else the EDK2
# build tree under $EDK2_DIR, else an installed axl-firmware release whose
# manifest says DEBUG, else $HOME/uefi. Without one a test SKIPs, which
# passes a suite; with AXL_REQUIRE_DEBUG_OVMF=1 (release-suite.sh sets it) it
# FAILS, so a release is never certified by a run that skipped it.
#
# No firmware boots here: the DEBUG OVMF files are empty stand-ins, and
# test-stderr-stale-qemu.sh is only run where it stops for want of one.
source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -uo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"
export TEST_SKIP_RATCHET=1

PASS=0; FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS+1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }
check() { if [[ "$2" == "$3" ]]; then pass "$1"; else fail "$1 (got '$2', want '$3')"; fi; }

TMP=$(mktemp -d); axl_trap_exit 'axl_rm_tree "$TMP"'
mkdir -p "$TMP/dbg" "$TMP/empty" "$TMP/home/uefi/Build/OvmfX64/DEBUG_GCC5/FV" \
         "$TMP/edk2/Build/OvmfX64/DEBUG_GCC5/FV"
for d in "$TMP/dbg" "$TMP/home/uefi/Build/OvmfX64/DEBUG_GCC5/FV" \
         "$TMP/edk2/Build/OvmfX64/DEBUG_GCC5/FV"; do
    : > "$d/OVMF_CODE.fd"; : > "$d/OVMF_VARS.fd"
done

# find_debug_ovmf in a clean shell, with only the variables given (HOME
# included: probe_nohome leaves it unset); prints its status and the
# CODE/VARS it chose, or why each place it looked had none.
probe() { probe_nohome HOME="$TMP/home" "$@"; }
probe_nohome() {
    env -i PATH="$PATH" "$@" bash -c '
        source "$1/scripts/axl-common.sh" >/dev/null 2>&1
        if find_debug_ovmf; then echo "ok $DEBUG_OVMF_CODE $DEBUG_OVMF_VARS"
        else echo "none $DEBUG_OVMF_SEARCHED"; fi' _ "$PROJECT_DIR"
}

echo "=== find_debug_ovmf ==="
check "AXL_OVMF_DEBUG_DIR names the firmware" \
    "$(probe AXL_OVMF_DEBUG_DIR="$TMP/dbg")" \
    "ok $TMP/dbg/OVMF_CODE.fd $TMP/dbg/OVMF_VARS.fd"
check "...and only there: an empty one finds none, though \$HOME has one" \
    "$(probe AXL_OVMF_DEBUG_DIR="$TMP/empty")" "none $TMP/empty: no CODE file"
check "unset, the EDK2 build tree under \$EDK2_DIR comes first" \
    "$(probe EDK2_DIR="$TMP/edk2")" \
    "ok $TMP/edk2/Build/OvmfX64/DEBUG_GCC5/FV/OVMF_CODE.fd $TMP/edk2/Build/OvmfX64/DEBUG_GCC5/FV/OVMF_VARS.fd"
check "unset with no \$EDK2_DIR, \$HOME/uefi" \
    "$(probe)" \
    "ok $TMP/home/uefi/Build/OvmfX64/DEBUG_GCC5/FV/OVMF_CODE.fd $TMP/home/uefi/Build/OvmfX64/DEBUG_GCC5/FV/OVMF_VARS.fd"
check "a VARS without its CODE is none" \
    "$(rm "$TMP/dbg/OVMF_CODE.fd"; probe AXL_OVMF_DEBUG_DIR="$TMP/dbg")" \
    "none $TMP/dbg: no CODE file"

echo ""
echo "=== why none: \"not there\" is not \"could not look\" ==="
check "a directory that does not exist is 'missing'" \
    "$(probe AXL_OVMF_DEBUG_DIR="$TMP/nowhere")" "none $TMP/nowhere: missing"
mkdir -p "$TMP/codeonly"; : > "$TMP/codeonly/OVMF_CODE.fd"
check "a CODE without its VARS is 'no VARS file'" \
    "$(probe AXL_OVMF_DEBUG_DIR="$TMP/codeonly")" "none $TMP/codeonly: no VARS file"
mkdir -p "$TMP/locked"; : > "$TMP/locked/OVMF_CODE.fd"; : > "$TMP/locked/OVMF_VARS.fd"
chmod 000 "$TMP/locked"
check "a directory it may not read is 'unreadable', not missing" \
    "$(probe AXL_OVMF_DEBUG_DIR="$TMP/locked")" "none $TMP/locked: unreadable"
chmod 755 "$TMP/locked"
check "control: the same directory, readable, is found" \
    "$(probe AXL_OVMF_DEBUG_DIR="$TMP/locked")" \
    "ok $TMP/locked/OVMF_CODE.fd $TMP/locked/OVMF_VARS.fd"
chmod 000 "$TMP/locked/OVMF_CODE.fd"
check "a firmware file it may not read is 'unreadable'" \
    "$(probe AXL_OVMF_DEBUG_DIR="$TMP/locked")" "none $TMP/locked: unreadable"
chmod 644 "$TMP/locked/OVMF_CODE.fd"
check "every place looked is named, with its own reason" \
    "$(probe EDK2_DIR="$TMP/noedk2" HOME="$TMP/nohome")" \
    "none $TMP/noedk2/Build/OvmfX64/DEBUG_GCC5/FV: missing; $TMP/nohome/.local/share/axl-firmware: missing; $TMP/nohome/uefi/Build/OvmfX64/DEBUG_GCC5/FV: missing"
check "HOME unset: neither \$HOME default is searched, and that is said" \
    "$(probe_nohome)" \
    "none \$HOME/.local/share/axl-firmware: not searched, HOME is unset; \$HOME/uefi/Build/OvmfX64/DEBUG_GCC5/FV: not searched, HOME is unset"

echo ""
echo "=== an installed axl-firmware release (its manifest.json says DEBUG) ==="
# rel ROOT NAME FLAVOUR ASSERTS CLEAR -- a release as axl-firmware's install
# lays it out, with its manifest cut to the fields read here.
rel() {
    local d="$1/axl-firmware/$2"
    mkdir -p "$d/x64"
    : > "$d/x64/code.fd"; : > "$d/x64/vars.fd"
    cat > "$d/manifest.json" <<EOF
{ "format": 2, "release": "$2",
  "images": { "x64": { "arch": "x64", "flavour": "$3",
    "code": { "path": "x64/code.fd" }, "vars": { "path": "x64/vars.fd" },
    "debug": { "target": "$3", "asserts_compiled": $4, "clear_memory": $5 } } } }
EOF
}
R="$TMP/data/axl-firmware"
rel "$TMP/data" edk2-stable202611-r1 DEBUG true true
check "a DEBUG release under \$XDG_DATA_HOME/axl-firmware, before \$HOME/uefi" \
    "$(probe XDG_DATA_HOME="$TMP/data")" \
    "ok $R/edk2-stable202611-r1/x64/code.fd $R/edk2-stable202611-r1/x64/vars.fd"
# CI's pin (.github/workflows/ci.yml "Pin the runner's DEBUG OVMF") exports
# the directory the firmware was found in as AXL_OVMF_DEBUG_DIR, for every
# later step: that directory must name the SAME firmware -- a release's
# arch directory holds code.fd / vars.fd, not OVMF_*.fd.
check "AXL_OVMF_DEBUG_DIR at a release's arch directory (CI's pin) finds its code.fd and vars.fd" \
    "$(probe AXL_OVMF_DEBUG_DIR="$R/edk2-stable202611-r1/x64")" \
    "ok $R/edk2-stable202611-r1/x64/code.fd $R/edk2-stable202611-r1/x64/vars.fd"
mkdir -p "$TMP/both"; : > "$TMP/both/OVMF_CODE.fd"; : > "$TMP/both/OVMF_VARS.fd"
: > "$TMP/both/code.fd"; : > "$TMP/both/vars.fd"
check "...a directory holding both namings: OVMF_*.fd, the build tree's" \
    "$(probe AXL_OVMF_DEBUG_DIR="$TMP/both")" "ok $TMP/both/OVMF_CODE.fd $TMP/both/OVMF_VARS.fd"
mkdir -p "$TMP/relcode"; : > "$TMP/relcode/code.fd"
check "...a release directory with code.fd and no vars.fd: 'no VARS file'" \
    "$(probe AXL_OVMF_DEBUG_DIR="$TMP/relcode")" "none $TMP/relcode: no VARS file"
mkdir -p "$TMP/mixed"; : > "$TMP/mixed/OVMF_CODE.fd"; : > "$TMP/mixed/vars.fd"
check "...OVMF_CODE.fd beside a release's vars.fd: the build tree's naming, so 'no VARS file'" \
    "$(probe AXL_OVMF_DEBUG_DIR="$TMP/mixed")" "none $TMP/mixed: no VARS file"
# Only an EXPLICIT directory may be a release's: a build tree's FV holding a
# stray code.fd is still a build tree with no OVMF_CODE.fd.
SE="$TMP/stray/Build/OvmfX64/DEBUG_GCC5/FV"; mkdir -p "$SE"; : > "$SE/code.fd"; : > "$SE/vars.fd"
check "a build tree (\$EDK2_DIR) holding only code.fd/vars.fd is no DEBUG OVMF: 'no CODE file'" \
    "$(probe_nohome EDK2_DIR="$TMP/stray" | cut -d';' -f1)" "none $SE: no CODE file"
check "...control: the same directory named explicitly is taken" \
    "$(probe AXL_OVMF_DEBUG_DIR="$SE")" "ok $SE/code.fd $SE/vars.fd"
check "...after the EDK2 build tree under \$EDK2_DIR" \
    "$(probe XDG_DATA_HOME="$TMP/data" EDK2_DIR="$TMP/edk2")" \
    "ok $TMP/edk2/Build/OvmfX64/DEBUG_GCC5/FV/OVMF_CODE.fd $TMP/edk2/Build/OvmfX64/DEBUG_GCC5/FV/OVMF_VARS.fd"
rel "$TMP/data" edk2-stable202611-r9 DEBUG true true
rel "$TMP/data" edk2-stable202611-r10 DEBUG true true
check "the newest release first, by version (r10 after r9)" \
    "$(probe XDG_DATA_HOME="$TMP/data")" \
    "ok $R/edk2-stable202611-r10/x64/code.fd $R/edk2-stable202611-r10/x64/vars.fd"
rel "$TMP/home/.local/share" edk2-stable202611-r1 DEBUG true true
check "a relative \$XDG_DATA_HOME is \$HOME/.local/share" \
    "$(probe XDG_DATA_HOME=data)" \
    "ok $TMP/home/.local/share/axl-firmware/edk2-stable202611-r1/x64/code.fd $TMP/home/.local/share/axl-firmware/edk2-stable202611-r1/x64/vars.fd"
B="$TMP/bad/axl-firmware"
rel "$TMP/bad" rel-flavour RELEASE false false
rel "$TMP/bad" rel-noassert DEBUG false true
rel "$TMP/bad" rel-noclear DEBUG true false
mkdir -p "$B/rel-nomanifest"
mkdir -p "$B/rel-garbled"; echo '{ not json' > "$B/rel-garbled/manifest.json"
rel "$TMP/bad" rel-nocode DEBUG true true; rm "$B/rel-nocode/x64/code.fd"
check "each release that is no DEBUG OVMF is named, with its own reason" \
    "$(probe XDG_DATA_HOME="$TMP/bad" HOME="$TMP/nohome")" \
    "none $B/rel-nomanifest: no manifest.json; $B/rel-nocode: no CODE file; $B/rel-noclear: its x64 image does not clear freed memory; $B/rel-noassert: its x64 image has no ASSERTs compiled in; $B/rel-garbled: manifest.json is not a release manifest; $B/rel-flavour: its x64 image is RELEASE, not DEBUG; $TMP/nohome/uefi/Build/OvmfX64/DEBUG_GCC5/FV: missing"
# descriptors/ is find_firmware's descriptor directory beside the releases.
mkdir -p "$TMP/norel/axl-firmware/descriptors"
check "an axl-firmware directory holding no release (its descriptors/ is none) says so" \
    "$(probe XDG_DATA_HOME="$TMP/norel" HOME="$TMP/nohome")" \
    "none $TMP/norel/axl-firmware: no release; $TMP/nohome/uefi/Build/OvmfX64/DEBUG_GCC5/FV: missing"
E="$TMP/escape/axl-firmware/rel-escape"
rel "$TMP/escape" rel-escape DEBUG true true
mkdir -p "$TMP/escape/outside"; : > "$TMP/escape/outside/code.fd"
sed -i.bak 's|"x64/code.fd"|"../../outside/code.fd"|' "$E/manifest.json" && rm "$E/manifest.json.bak"
check "a manifest naming an image outside its own release is passed over, saying so" \
    "$(probe XDG_DATA_HOME="$TMP/escape" HOME="$TMP/nohome")" \
    "none $E: manifest.json names an image outside its release; $TMP/nohome/uefi/Build/OvmfX64/DEBUG_GCC5/FV: missing"
U="$TMP/unread/axl-firmware"
rel "$TMP/unread" rel-manifest DEBUG true true; chmod 000 "$U/rel-manifest/manifest.json"
rel "$TMP/unread" rel-dir DEBUG true true; chmod 000 "$U/rel-dir/x64"
check "a manifest or image it may not read is 'unreadable', not a verdict on what it holds" \
    "$(probe XDG_DATA_HOME="$TMP/unread" HOME="$TMP/nohome")" \
    "none $U/rel-manifest: manifest.json is unreadable (Permission denied); $U/rel-dir: its CODE file is unreadable (Permission denied); $TMP/nohome/uefi/Build/OvmfX64/DEBUG_GCC5/FV: missing"
chmod 755 "$U/rel-dir/x64"; chmod 644 "$U/rel-manifest/manifest.json"
mkdir -p "$TMP/badpy"; printf '#!/bin/sh\nexit 1\n' > "$TMP/badpy/python3"; chmod +x "$TMP/badpy/python3"
check "a manifest that could not be READ is said as such, not as 'no DEBUG OVMF'" \
    "$(probe XDG_DATA_HOME="$TMP/data" HOME="$TMP/nohome" PATH="$TMP/badpy:$PATH" | cut -d';' -f1)" \
    "none $R/edk2-stable202611-r10: not read (axl-firmware-select failed, exit 1)"

echo ""
echo "=== a test without one: SKIP, or FAIL when required ==="
STALE="$PROJECT_DIR/test/integration/test-stderr-stale-qemu.sh"
out=$(AXL_OVMF_DEBUG_DIR="$TMP/empty" AXL_REQUIRE_DEBUG_OVMF= "$STALE" 2>&1); rc=$?
check "test-stderr-stale-qemu.sh SKIPs (77) without a DEBUG OVMF" "$rc" "77"
check "...saying where it looked, and why it had none" "$(tail -1 <<< "$out")" \
    "SKIP: no DEBUG OVMF -- $TMP/empty: no CODE file (set AXL_OVMF_DEBUG_DIR)"
out=$(AXL_OVMF_DEBUG_DIR="$TMP/empty" AXL_REQUIRE_DEBUG_OVMF=1 "$STALE" 2>&1); rc=$?
check "...and FAILS (1) when a DEBUG OVMF is required" "$rc" "1"
check "...saying so" "$(tail -1 <<< "$out")" \
    "FAIL: no DEBUG OVMF -- $TMP/empty: no CODE file (set AXL_OVMF_DEBUG_DIR) -- this run requires one"

echo ""
echo "debug-ovmf-discovery: $PASS passed, $FAIL failed"
[[ $FAIL -eq 0 ]]
