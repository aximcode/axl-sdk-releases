#!/bin/bash
# test-meta: arch=x64 needs=script,python3 est=100 local-only=0 guest=none
# guest=none: harness test: run-qemu.sh's argument parsing (--help,
#   refusals, QEMU_DRYRUN); no guest boots.
# test-run-qemu-flags.sh -- argument-parsing tests for run-qemu.sh.
#
# These run on the host (no QEMU), so they're cheap and live outside
# the QEMU integration matrix. They cover the bits of run-qemu.sh
# that don't need a guest:
#   - bash -n syntax pass
#   - --help exits 0 and advertises the flags we care about
#   - --interactive rejects --background and --screenshot
#   - missing EFI file is reported
#   - --monitor-socket / --qmp-socket: --background only, unix sockets in CMD
#   - the boot bound (--boot-timeout) and the script bound (--timeout, from
#     the startup script's sentinel), against a stub QEMU that sleeps

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -euo pipefail

# The runner case below names THIS test. Should the runner ever fail to refuse,
# it would run us again, and we would call it again -- forever.
if [[ -n "${AXL_FLAGS_TEST_NESTED:-}" ]]; then
    echo "test-run-qemu-flags: nested under its own runner check; not recursing"
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
RUN_QEMU="$PROJECT_DIR/scripts/run-qemu.sh"

PASS=0
FAIL=0

check() {
    local name="$1" expected_rc="$2" expected_pat="$3"
    shift 3
    local out rc=0
    out=$("$@" 2>&1) || rc=$?
    if [[ "$rc" != "$expected_rc" ]]; then
        echo "FAIL: $name -- expected rc=$expected_rc, got $rc"
        echo "  output: $out"
        FAIL=$((FAIL + 1))
        return
    fi
    if [[ -n "$expected_pat" ]] && ! grep -qE "$expected_pat" <<< "$out"; then
        echo "FAIL: $name -- output did not match /$expected_pat/"
        echo "  output: $out"
        FAIL=$((FAIL + 1))
        return
    fi
    echo "PASS: $name"
    PASS=$((PASS + 1))
}

# --- syntax ---------------------------------------------------------------
if bash -n "$RUN_QEMU"; then
    echo "PASS: bash -n"
    PASS=$((PASS + 1))
else
    echo "FAIL: bash -n"
    FAIL=$((FAIL + 1))
fi

# --- --help ---------------------------------------------------------------
check "--help exits 0 and lists --interactive" 0 \
    "(-i|--interactive)" \
    "$RUN_QEMU" --help

# --- mutually-exclusive guards --------------------------------------------
DUMMY="$(mktemp --suffix=.efi)"
# A fixture firmware for EVERY run below, pinned (AXL_FIRMWARE_SEARCH): the
# host's installed firmware -- with a Shell or not, with the drivers or not --
# is no input of this test (lib/fw-fixture.sh).
FX="$(mktemp -d)"
axl_trap_exit 'rm -f "$DUMMY"; rm -rf "$FX"'
source "$PROJECT_DIR/test/integration/lib/fw-fixture.sh"   # fw_fixture_xdg: no host firmware in this test
fw_fixture_xdg "$FX" || { echo "FAIL: could not write the fixture firmware"; exit 1; }
export AXL_FIRMWARE_SEARCH="$FX/qemu/firmware"

check "--interactive + --background rejected" 1 \
    "cannot be combined with --background" \
    "$RUN_QEMU" -i --background "$DUMMY"

check "--interactive + --screenshot rejected" 1 \
    "cannot be combined with --screenshot" \
    "$RUN_QEMU" --interactive --screenshot /tmp/x.png "$DUMMY"

# --- missing file guard (sanity, also exercises arg parsing) --------------
check "missing EFI file rejected" 1 \
    "file not found" \
    "$RUN_QEMU" -i /nonexistent/missing.efi

# --- bare-shell mode requires --interactive -------------------------------
check "no EFI + no -i rejected" 1 \
    "or: .* --interactive" \
    "$RUN_QEMU"

# --- --mount validation ---------------------------------------------------
check "--mount rejects missing dir" 1 \
    "is not a directory" \
    "$RUN_QEMU" -i --mount /nonexistent/dir/abc

check "--mount help text mentions virtiofs" 0 \
    "virtiofs" \
    "$RUN_QEMU" --help

# --- --cpu-report ---------------------------------------------------------
check "--help advertises --cpu-report" 0 \
    "cpu-report" \
    "$RUN_QEMU" --help

# --- --qemu-arg passthrough -----------------------------------------------
check "--help advertises --qemu-arg" 0 \
    "qemu-arg" \
    "$RUN_QEMU" --help

# Smoke-test --qemu-arg by enabling QEMU_DRYRUN — a small extension
# we'll add concurrently that prints the constructed CMD and exits
# without launching QEMU. Falling back to a "missing file" check
# when DRYRUN isn't supported keeps this test a useful arg-shape
# regression even on older run-qemu.sh.
# Each --qemu-arg is ONE literal token, appended verbatim (no word-
# split): two flags → two tokens in order, AND a token may contain a
# space (the property programmatic callers like axl-emulate rely on for
# device specs whose file paths contain spaces).
DRYRUN_OUT=$(QEMU_DRYRUN=1 "$RUN_QEMU" --qemu-arg "axl-flag-A" \
                                       --qemu-arg "axl-flag-B" \
                                       --qemu-arg "tok with space" \
                                       "$DUMMY" 2>&1 || true)
if grep -q "QEMU_DRYRUN: " <<< "$DRYRUN_OUT"; then
    if grep -qE "^QEMU_DRYRUN: axl-flag-A$" <<< "$DRYRUN_OUT" \
       && grep -qE "^QEMU_DRYRUN: axl-flag-B$" <<< "$DRYRUN_OUT"; then
        echo "PASS: --qemu-arg tokens reach CMD in order"
        PASS=$((PASS + 1))
    else
        echo "FAIL: --qemu-arg tokens not in CMD"
        echo "  output: $DRYRUN_OUT"
        FAIL=$((FAIL + 1))
    fi
    # The space-containing token must survive as ONE line, intact.
    if grep -qE "^QEMU_DRYRUN: tok with space$" <<< "$DRYRUN_OUT"; then
        echo "PASS: --qemu-arg preserves a space-containing token verbatim"
        PASS=$((PASS + 1))
    else
        echo "FAIL: --qemu-arg split a space-containing token"
        echo "  output: $DRYRUN_OUT"
        FAIL=$((FAIL + 1))
    fi
else
    echo "SKIP: --qemu-arg dryrun (QEMU_DRYRUN not supported by this run-qemu.sh)"
fi

# --- HF4: --mac ADDR ------------------------------------------------------
# Replay a captured NIC's hardware address. Sets the QEMU NIC device's
# mac= property and implies --net (like --nic-model). aa64 supports
# virtio-net too, so no arch gating here.
check "--help advertises --mac" 0 \
    "mac " \
    "$RUN_QEMU" --help

DRYRUN_MAC=$(QEMU_DRYRUN=1 "$RUN_QEMU" --arch X64 \
                                       --mac "de:ad:be:ef:00:01" \
                                       "$DUMMY" 2>&1 || true)
if grep -qE "^QEMU_DRYRUN: virtio-net-pci,netdev=net0,mac=de:ad:be:ef:00:01$" \
        <<< "$DRYRUN_MAC"; then
    echo "PASS: --mac sets the NIC device mac= and implies --net"
    PASS=$((PASS + 1))
else
    echo "FAIL: --mac did not wire mac= onto the NIC device"
    echo "  output: $DRYRUN_MAC"
    FAIL=$((FAIL + 1))
fi

# --mac composes with --nic-model (mac= on the chosen model).
DRYRUN_MAC_E1000=$(QEMU_DRYRUN=1 "$RUN_QEMU" --arch X64 \
                                             --nic-model e1000 \
                                             --mac "52:54:00:ab:cd:ef" \
                                             "$DUMMY" 2>&1 || true)
if grep -qE "^QEMU_DRYRUN: e1000,netdev=net0,mac=52:54:00:ab:cd:ef$" \
        <<< "$DRYRUN_MAC_E1000"; then
    echo "PASS: --mac composes with --nic-model"
    PASS=$((PASS + 1))
else
    echo "FAIL: --mac did not compose with --nic-model"
    echo "  output: $DRYRUN_MAC_E1000"
    FAIL=$((FAIL + 1))
fi

# Malformed MAC rejected up-front (clear error, not an opaque QEMU one).
check "--mac rejects malformed address" 1 \
    "MAC" \
    "$RUN_QEMU" --arch X64 --mac "not-a-mac" "$DUMMY"

check "--mac rejects too-few octets" 1 \
    "MAC" \
    "$RUN_QEMU" --arch X64 --mac "de:ad:be:ef:00" "$DUMMY"

# --- a headless --sendmouse adds the absolute virtio tablet ---------------
# Its QMP moves need a device the firmware binds: virtio-tablet-pci
# (VirtioInput -> EFI_ABSOLUTE_POINTER), never a usb-tablet, which binds
# nothing (test-sendmouse-qemu.sh boots it).
DRYRUN_MOUSE=$(QEMU_DRYRUN=1 "$RUN_QEMU" --arch X64 --screenshot "$DUMMY.ppm" \
                   --sendmouse 0.5,0.5 "$DUMMY" 2>&1 || true)
if [[ "$(grep -E '^QEMU_DRYRUN: (virtio-tablet-pci|virtio-mouse-pci|usb-tablet|qemu-xhci)' <<< "$DRYRUN_MOUSE")" \
        == "QEMU_DRYRUN: virtio-tablet-pci,id=axl_tablet" ]]; then
    echo "PASS: a headless --sendmouse adds virtio-tablet-pci, and no relative mouse, USB tablet or its xHCI"
    PASS=$((PASS + 1))
else
    echo "FAIL: a headless --sendmouse's pointer device is not exactly virtio-tablet-pci"
    echo "  output: $(grep -E '^QEMU_DRYRUN: ' <<< "$DRYRUN_MOUSE" | grep -iE 'tablet|xhci|mouse')"
    FAIL=$((FAIL + 1))
fi

# --- --sendmouse rel:DX,DY and wheel:N: a relative virtio mouse ----------
# Relative motion and the wheel go to virtio-mouse-pci (VirtioInput ->
# EFI_SIMPLE_POINTER, RelativeMovementZ the wheel), added only when such a
# step is present; the tablet only when an absolute step is. Both arches.
# The mouse is BOUND to the display (display=axl_display, after it: a device
# binds as it is realized), and its events name that display: QMP
# input-send-event's `device` names a display's console, never an input
# device, and gives an event to a handler bound to it first, an unbound one
# (the tablet) only otherwise -- so a wheel's btn events cannot land on the
# tablet, and an absolute move, naming none, reaches only the unbound tablet.
# pointer_devs ARGS...: the dry run's display and pointer device lines, in order.
pointer_devs() {
    QEMU_DRYRUN=1 "$RUN_QEMU" --screenshot "$DUMMY.ppm" "$@" "$DUMMY" 2>&1 \
        | grep -E '^QEMU_DRYRUN: (VGA|virtio-gpu-pci|virtio-tablet-pci|virtio-mouse-pci|usb-tablet|usb-mouse|qemu-xhci)' || true
}
declare -A DISPLAY_DEV=([X64]=VGA [AARCH64]=virtio-gpu-pci)
for arch in X64 AARCH64; do
    got=$(pointer_devs --arch "$arch" --sendmouse rel:100,60 --sendmouse wheel:-2)
    if [[ "$got" == "QEMU_DRYRUN: ${DISPLAY_DEV[$arch]},id=axl_display"$'\n'"QEMU_DRYRUN: virtio-mouse-pci,id=axl_mouse,display=axl_display" ]]; then
        echo "PASS: $arch: rel: and wheel: steps alone add virtio-mouse-pci, and no tablet"
        PASS=$((PASS + 1))
    else
        echo "FAIL: $arch: rel:/wheel: pointer devices: [$got]"
        FAIL=$((FAIL + 1))
    fi
    got=$(pointer_devs --arch "$arch" --sendmouse 0.5,0.5 --sendmouse wheel:3)
    if [[ "$got" == "QEMU_DRYRUN: ${DISPLAY_DEV[$arch]},id=axl_display"$'\n'"QEMU_DRYRUN: virtio-mouse-pci,id=axl_mouse,display=axl_display"$'\n'"QEMU_DRYRUN: virtio-tablet-pci,id=axl_tablet" ]]; then
        echo "PASS: $arch: an absolute step and a wheel step add the tablet and the mouse"
        PASS=$((PASS + 1))
    else
        echo "FAIL: $arch: abs + wheel pointer devices: [$got]"
        FAIL=$((FAIL + 1))
    fi
done
# rel:08,1 (a leading zero) and an out-of-range count would reach QMP as
# JSON QEMU's lexer rejects -- and the step would do nothing, silently.
for bad in rel:5 rel:a,b rel:1,2,3 rel:08,1 rel:1,-01 rel:1234567,0 wheel:0 wheel:x wheel: wheel:1.5 wheel:007 wheel:12345; do
    check "--sendmouse $bad is refused, naming the forms" 1 \
        "^ERROR: --sendmouse '$bad': want FX,FY\\[,click\\], rel:DX,DY or wheel:N \\(DX, DY integers, \\|DX\\|,\\|DY\\| <= 99999; N an integer, 1 <= \\|N\\| <= 999\\)$" \
        "$RUN_QEMU" --arch X64 --screenshot "$DUMMY.ppm" --sendmouse "$bad" "$DUMMY"
done
check "--sendmouse at the bounds is taken (rel:-99999,99999 wheel:-999 rel:0,-0)" 0 "" \
    env QEMU_DRYRUN=1 "$RUN_QEMU" --arch X64 --screenshot "$DUMMY.ppm" \
        --sendmouse rel:-99999,99999 --sendmouse wheel:-999 --sendmouse rel:0,-0 "$DUMMY"
check "--help documents rel: and wheel:" 0 'rel:DX,DY.*wheel:N|--sendmouse "rel:DX,DY"' "$RUN_QEMU" --help

# --- --tpm / --tpm-state: a swtpm TPM 2.0 the run starts -------------------
# tpm-tis on X64, tpm-tis-device on AARCH64 (the pool's TPM class's devices),
# over a swtpm socket in the run's temp dir. A dry run starts no swtpm.
WORK_TPM_STATE="$FX/tpmstate"   # (in the fixture dir the EXIT trap removes)
mkdir -p "$WORK_TPM_STATE"
# tpm_devs ARCH ARGS...: the dry run's TPM lines.
tpm_devs() {
    local arch="$1"
    shift
    QEMU_DRYRUN=1 "$RUN_QEMU" --arch "$arch" "$@" "$DUMMY" 2>&1 \
        | grep -A1 -E '^QEMU_DRYRUN: -(chardev|tpmdev|device)$' \
        | grep -E '^QEMU_DRYRUN: (socket,id=axl_tpmsock|emulator,id=axl_tpm|tpm-tis)' \
        | sed -E 's#path=[^,]*swtpm\.sock#path=SOCK#' || true
}
for arch in X64 AARCH64; do
    dev=tpm-tis; [[ "$arch" == AARCH64 ]] && dev=tpm-tis-device
    got=$(tpm_devs "$arch" --tpm)
    if [[ "$got" == $'QEMU_DRYRUN: socket,id=axl_tpmsock,path=SOCK\nQEMU_DRYRUN: emulator,id=axl_tpm,chardev=axl_tpmsock'$'\n'"QEMU_DRYRUN: $dev,tpmdev=axl_tpm" ]]; then
        echo "PASS: $arch: --tpm adds the swtpm chardev, its tpmdev and $dev"
        PASS=$((PASS + 1))
    else
        echo "FAIL: $arch: --tpm's TPM lines: [$got]"
        FAIL=$((FAIL + 1))
    fi
done
got=$(tpm_devs X64)
if [[ -z "$got" ]]; then
    echo "PASS: no --tpm, no TPM"
    PASS=$((PASS + 1))
else
    echo "FAIL: a run with no --tpm has TPM lines: [$got]"
    FAIL=$((FAIL + 1))
fi
got=$(tpm_devs X64 --tpm-state "$WORK_TPM_STATE")
if [[ -n "$got" ]]; then
    echo "PASS: --tpm-state implies --tpm"
    PASS=$((PASS + 1))
else
    echo "FAIL: --tpm-state added no TPM"
    FAIL=$((FAIL + 1))
fi
# WHERE swtpm's socket goes. Ubuntu's AppArmor profile for /usr/bin/swtpm
# lets it create files under /tmp, /var/tmp and $HOME, not /dev/shm -- the
# default temp base -- so there a booted --tpm run died "swtpm did not create
# its socket" (Permission denied). A --tpm run whose base is under /dev/shm
# takes TMPDIR's instead; any other base is kept. The mktemp X's read as N.
mkdir -p "$FX/tt" "$FX/qq"
tpm_sock() {
    env "$@" QEMU_DRYRUN=1 "$RUN_QEMU" --arch X64 --tpm "$DUMMY" 2>&1 \
        | grep -oE 'path=[^,]*swtpm\.sock' \
        | sed -E 's#\.[A-Za-z0-9]{8,10}/swtpm\.sock$#.N/swtpm.sock#' || true
}
for shm in unset /dev/shm /dev/shm/; do
    if [[ "$shm" == unset ]]; then
        got=$(tpm_sock -u AXL_QEMU_TMPDIR TMPDIR="$FX/tt")
    else
        got=$(tpm_sock AXL_QEMU_TMPDIR="$shm" TMPDIR="$FX/tt")
    fi
    if [[ "$got" == "path=$FX/tt/tmp.N/swtpm.sock" ]]; then
        echo "PASS: --tpm with AXL_QEMU_TMPDIR $shm: the swtpm socket is in TMPDIR, off /dev/shm"
        PASS=$((PASS + 1))
    else
        echo "FAIL: --tpm with AXL_QEMU_TMPDIR $shm: the swtpm socket is [$got], not in TMPDIR ($FX/tt)"
        FAIL=$((FAIL + 1))
    fi
done
got=$(tpm_sock AXL_QEMU_TMPDIR="$FX/qq" TMPDIR="$FX/tt")
if [[ "$got" == "path=$FX/qq/axl-qemu.N/swtpm.sock" ]]; then
    echo "PASS: --tpm with an AXL_QEMU_TMPDIR off /dev/shm keeps it"
    PASS=$((PASS + 1))
else
    echo "FAIL: --tpm with AXL_QEMU_TMPDIR=$FX/qq: the swtpm socket is [$got]"
    FAIL=$((FAIL + 1))
fi
check "--tpm-state names a directory" 1 \
    "^ERROR: --tpm-state: '/nonexistent/tpm' is not a directory$" \
    "$RUN_QEMU" --arch X64 --tpm-state /nonexistent/tpm "$DUMMY"
# An explicit SWTPM is the only place looked: never a quiet fall-back to
# another swtpm.
check "--tpm with SWTPM naming no program is refused, naming it" 1 \
    "^ERROR: --tpm: SWTPM=/nonexistent/swtpm is not an executable file$" \
    env SWTPM=/nonexistent/swtpm "$RUN_QEMU" --arch X64 --tpm "$DUMMY"
check "--help documents --tpm and --tpm-state" 0 ' --tpm-state DIR' "$RUN_QEMU" --help

# --- HF4: --cpu SPEC ------------------------------------------------------
# Replay a captured CPU identity by overriding QEMU's -cpu model. The
# override replaces the default model (host under KVM, cortex-a57 on
# aa64) — a single -cpu token, not an extra one.
check "--help advertises --cpu" 0 \
    "guest CPU model" \
    "$RUN_QEMU" --help

DRYRUN_CPU=$(QEMU_DRYRUN=1 "$RUN_QEMU" --arch X64 \
                                       --cpu "qemu64,vendor=GenuineIntel,family=6,model=42,stepping=7" \
                                       "$DUMMY" 2>&1 || true)
if grep -qE "^QEMU_DRYRUN: -cpu$" <<< "$DRYRUN_CPU" \
   && grep -qE "^QEMU_DRYRUN: qemu64,vendor=GenuineIntel,family=6,model=42,stepping=7$" <<< "$DRYRUN_CPU"; then
    echo "PASS: --cpu overrides the x86 -cpu model"
    PASS=$((PASS + 1))
else
    echo "FAIL: --cpu did not set the -cpu model"
    echo "  output: $DRYRUN_CPU"
    FAIL=$((FAIL + 1))
fi

# The override must REPLACE the default — exactly one -cpu in the CMD,
# not the default plus the override.
cpu_count=$(grep -cE "^QEMU_DRYRUN: -cpu$" <<< "$DRYRUN_CPU" || true)
if [[ "$cpu_count" -eq 1 ]]; then
    echo "PASS: --cpu yields exactly one -cpu (replaces the default)"
    PASS=$((PASS + 1))
else
    echo "FAIL: expected one -cpu, got $cpu_count"
    echo "  output: $DRYRUN_CPU"
    FAIL=$((FAIL + 1))
fi

# aa64: override the cortex-a57 default (e.g. MIDR replay via -cpu max).
DRYRUN_CPU_AA64=$(QEMU_DRYRUN=1 "$RUN_QEMU" --arch AARCH64 \
                                            --cpu "max,midr=0x410fd0b0" \
                                            "$DUMMY" 2>&1 || true)
if grep -qE "^QEMU_DRYRUN: max,midr=0x410fd0b0$" <<< "$DRYRUN_CPU_AA64" \
   && ! grep -qE "^QEMU_DRYRUN: cortex-a57$" <<< "$DRYRUN_CPU_AA64"; then
    echo "PASS: --cpu overrides the aa64 default model"
    PASS=$((PASS + 1))
else
    echo "FAIL: --cpu did not override the aa64 model"
    echo "  output: $DRYRUN_CPU_AA64"
    FAIL=$((FAIL + 1))
fi

# --- --monitor-socket / --qmp-socket --------------------------------------
# A caller-owned monitor for a --background guest it drives for its whole
# life (screendump on demand). Only --background hands that life over.
check "--help advertises --monitor-socket" 0 "[-]-monitor-socket PATH" \
    "$RUN_QEMU" --help
check "--help advertises --qmp-socket" 0 "[-]-qmp-socket PATH" \
    "$RUN_QEMU" --help
check "--monitor-socket without --background rejected" 1 \
    "need --background" \
    "$RUN_QEMU" --monitor-socket /nonexistent/mon.sock "$DUMMY"
check "--qmp-socket without --background rejected" 1 \
    "need --background" \
    "$RUN_QEMU" --qmp-socket /nonexistent/qmp.sock "$DUMMY"
DRYRUN_MON=$(QEMU_DRYRUN=1 "$RUN_QEMU" --background \
                                       --monitor-socket /x/mon.sock \
                                       --qmp-socket /x/qmp.sock \
                                       "$DUMMY" 2>&1 || true)
# Exactly the two tokens each, adjacent and in order.
if grep -qxF "QEMU_DRYRUN: unix:/x/mon.sock,server,nowait" \
       <<< "$(grep -A1 -xF "QEMU_DRYRUN: -monitor" <<< "$DRYRUN_MON")" \
   && grep -qxF "QEMU_DRYRUN: unix:/x/qmp.sock,server,nowait" \
       <<< "$(grep -A1 -xF "QEMU_DRYRUN: -qmp" <<< "$DRYRUN_MON")"; then
    echo "PASS: --monitor-socket/--qmp-socket reach CMD as unix sockets"
    PASS=$((PASS + 1))
else
    echo "FAIL: --monitor-socket/--qmp-socket not in CMD"
    echo "  output: $DRYRUN_MON"
    FAIL=$((FAIL + 1))
fi

# --- UNIX socket path length ------------------------------------------------
# sun_path is 108 bytes INCLUDING the NUL, so 107 is the longest usable path.
# Over it, QEMU refuses the socket with one line in its own log, and a
# screenshot suite reports every case failed with zero PNGs -- which reads as
# a render regression. run-qemu.sh must refuse first, before it makes any
# scratch dir, naming the setting to change.
# -p /tmp, not $TMPDIR: an inherited long TMPDIR would eat the very bytes
# these cases count.
SOCK_ROOT=$(mktemp -d -p /tmp)
axl_trap_exit 'rm -f "$DUMMY"; rm -rf "$SOCK_ROOT"'

# A directory whose path is exactly LEN bytes.
sock_base() {
    local len="$1" d="$SOCK_ROOT/"
    while (( ${#d} < len )); do d+="p"; done
    mkdir -p "$d"
    printf '%s' "$d"
}

# A file path of exactly LEN bytes (the socket itself, which need not exist).
sock_path() {
    local len="$1" p="$SOCK_ROOT/s"
    while (( ${#p} < len - 5 )); do p+="p"; done
    printf '%s' "$p.sock"
}

# check_exact NAME RC EXPECTED CMD... -- exit status AND the whole combined
# output, exactly. A substring would pass on a message that lost its numbers.
check_exact() {
    local name="$1" expected_rc="$2" expected="$3" out rc=0
    shift 3
    out=$("$@" 2>&1) || rc=$?
    if [[ "$rc" == "$expected_rc" && "$out" == "$expected" ]]; then
        echo "PASS: $name"
        PASS=$((PASS + 1))
    else
        echo "FAIL: $name -- rc=$rc (want $expected_rc)"
        echo "  got:  $out"
        echo "  want: $expected"
        FAIL=$((FAIL + 1))
    fi
}

# swtpm's option values have no escape: a comma in DIR would split them.
mkdir -p "$FX/a,b"
check_exact "--tpm-state with a comma is refused before anything starts" 1 \
"ERROR: --tpm-state: '$FX/a,b' has a comma (swtpm's option values have no escape)" \
    "$RUN_QEMU" --arch X64 --tpm-state "$FX/a,b" "$DUMMY"
# swtpm starts on a directory it cannot write, and the TPM fails only as QEMU
# starts it; one it cannot search made the script exit with no word.
mkdir -p "$FX/ro"
chmod 500 "$FX/ro"
check_exact "--tpm-state on a directory swtpm cannot write is refused" 1 \
"ERROR: --tpm-state: '$FX/ro' is not a directory this account can write and search" \
    "$RUN_QEMU" --arch X64 --tpm-state "$FX/ro" "$DUMMY"
chmod 700 "$FX/ro"
# <base>/axl-qemu.XXXXXXXX/swtpm.sock is base + 29 bytes: a --tpm run alone
# names its socket too.
T108=$(sock_base 79)
check_exact "--tpm refuses a 108-byte swtpm.sock path" 1 \
"ERROR: AXL_QEMU_TMPDIR is too long for a UNIX socket path: $T108/axl-qemu.XXXXXXXX/swtpm.sock is 108 bytes; the limit is 107 (sun_path holds 108 including the NUL).
       Shorten AXL_QEMU_TMPDIR by at least 1 byte(s)." \
    env AXL_QEMU_TMPDIR="$T108" QEMU_DRYRUN=1 "$RUN_QEMU" --tpm "$DUMMY"
# <base>/axl-qemu.XXXXXXXX/monitor.sock is base + 31 bytes.
B108=$(sock_base 77)
check_exact "--screenshot refuses a 108-byte monitor.sock path" 1 \
"ERROR: AXL_QEMU_TMPDIR is too long for a UNIX socket path: $B108/axl-qemu.XXXXXXXX/monitor.sock is 108 bytes; the limit is 107 (sun_path holds 108 including the NUL).
       Shorten AXL_QEMU_TMPDIR by at least 1 byte(s)." \
    env AXL_QEMU_TMPDIR="$B108" QEMU_DRYRUN=1 \
        "$RUN_QEMU" --screenshot "$SOCK_ROOT/x.png" "$DUMMY"
# Refused BEFORE mktemp: nothing may be left behind.
if [[ -z "$(find "$B108" -mindepth 1 -print -quit)" ]]; then
    echo "PASS: a refused run leaves no scratch dir"
    PASS=$((PASS + 1))
else
    echo "FAIL: a refused run left: $(find "$B108" -mindepth 1)"
    FAIL=$((FAIL + 1))
fi

# The boundary: 107 bytes leaves exactly room for the NUL, and runs.
B107=$(sock_base 76)
OUT107=$(AXL_QEMU_TMPDIR="$B107" QEMU_DRYRUN=1 \
         "$RUN_QEMU" --screenshot "$SOCK_ROOT/x.png" "$DUMMY" 2>&1) && rc=0 || rc=$?
if [[ "$rc" == 0 ]] && grep -q "^QEMU_DRYRUN: " <<< "$OUT107" \
   && ! grep -q "too long" <<< "$OUT107"; then
    echo "PASS: --screenshot runs with a 107-byte monitor.sock path"
    PASS=$((PASS + 1))
else
    echo "FAIL: --screenshot at the 107-byte boundary (rc=$rc)"
    echo "  output: $OUT107"
    FAIL=$((FAIL + 1))
fi

# Only sockets the run USES count: without --screenshot/--mount this run makes
# none, so the same over-long base is fine.
OUTNS=$(AXL_QEMU_TMPDIR="$B108" QEMU_DRYRUN=1 "$RUN_QEMU" "$DUMMY" 2>&1) \
    && rc=0 || rc=$?
if [[ "$rc" == 0 ]] && ! grep -q "too long" <<< "$OUTNS"; then
    echo "PASS: a run with no socket is not refused over AXL_QEMU_TMPDIR"
    PASS=$((PASS + 1))
else
    echo "FAIL: a socket-less run was refused (rc=$rc)"
    echo "  output: $OUTNS"
    FAIL=$((FAIL + 1))
fi

# The caller's own sockets, named by the option that set them.
for opt in --monitor-socket --qmp-socket --serial-socket; do
    P108=$(sock_path 108)
    check_exact "$opt refuses a 108-byte path" 1 \
"ERROR: $opt is too long for a UNIX socket path: $P108 is 108 bytes; the limit is 107 (sun_path holds 108 including the NUL).
       Shorten $opt by at least 1 byte(s)." \
        env QEMU_DRYRUN=1 "$RUN_QEMU" --background "$opt" "$P108" "$DUMMY"
    P107=$(sock_path 107)
    OUTP=$(QEMU_DRYRUN=1 "$RUN_QEMU" --background "$opt" "$P107" "$DUMMY" 2>&1) \
        && rc=0 || rc=$?
    if [[ "$rc" == 0 ]] && ! grep -q "too long" <<< "$OUTP"; then
        echo "PASS: $opt accepts a 107-byte path"
        PASS=$((PASS + 1))
    else
        echo "FAIL: $opt at the 107-byte boundary (rc=$rc)"
        echo "  output: $OUTP"
        FAIL=$((FAIL + 1))
    fi
done

check "--help documents the socket path limit under AXL_QEMU_TMPDIR" 0 \
    "are capped at 107 bytes \\(sun_path is 108 with the" \
    "$RUN_QEMU" --help
# The figure the help gives a user is DERIVED: the limit, less run-qemu's
# deepest per-run path (/axl-qemu.XXXXXXXX/virtiofs.sock, 32 bytes). Computed
# here, so a renamed socket or template fails this rather than leaving the
# help quietly wrong.
_rq_tail="/axl-qemu.XXXXXXXX/virtiofs.sock"
check "--help gives the longest AXL_QEMU_TMPDIR that fits ($(( 107 - ${#_rq_tail} )) bytes)" 0 \
    "keep this base to $(( 107 - ${#_rq_tail} )) bytes or less" \
    "$RUN_QEMU" --help

# mktemp drops EVERY trailing slash, so they cost nothing: the 107-byte base
# written with two of them still fits.
OUTSL=$(AXL_QEMU_TMPDIR="$B107//" QEMU_DRYRUN=1 \
        "$RUN_QEMU" --screenshot "$SOCK_ROOT/x.png" "$DUMMY" 2>&1) && rc=0 || rc=$?
if [[ "$rc" == 0 ]] && ! grep -q "too long" <<< "$OUTSL"; then
    echo "PASS: trailing slashes on AXL_QEMU_TMPDIR are not counted"
    PASS=$((PASS + 1))
else
    echo "FAIL: trailing slashes counted against the limit (rc=$rc)"
    echo "  output: $OUTSL"
    FAIL=$((FAIL + 1))
fi

# The integration side: common-test.sh's test_setup makes its scratch one
# level deeper (<base>/axl-ctest.XXXXXXXX/<socket name>) and reserves
# AXL_TEST_SOCK_NAME_MAX (32) bytes for the name: base + 52 bytes.
C108=$(sock_base 56)
check_exact "test_setup refuses an AXL_QEMU_TMPDIR with no room for a socket" 1 \
"ERROR: AXL_QEMU_TMPDIR is too long for a UNIX socket path: $C108/axl-ctest.XXXXXXXX/<32-byte socket name> is 108 bytes; the limit is 107 (sun_path holds 108 including the NUL).
       Shorten AXL_QEMU_TMPDIR by at least 1 byte(s)." \
    env AXL_QEMU_TMPDIR="$C108" TEST_ARCH=X64 \
        bash -c "source '$SCRIPT_DIR/common-test.sh'; test_setup"
if [[ -z "$(find "$C108" -mindepth 1 -print -quit)" ]]; then
    echo "PASS: a refused test_setup leaves no scratch dir"
    PASS=$((PASS + 1))
else
    echo "FAIL: a refused test_setup left: $(find "$C108" -mindepth 1)"
    FAIL=$((FAIL + 1))
fi
# With no /dev/shm, test_setup falls back to a plain `mktemp -d` under $TMPDIR
# (tmp.XXXXXXXXXX), and names THAT knob. The branch itself needs an unusable
# /dev/shm to reach, so the check it calls is pinned here directly.
T108=$(sock_base 60)
check_exact "the TMPDIR fallback names TMPDIR" 1 \
"ERROR: TMPDIR is too long for a UNIX socket path: $T108/tmp.XXXXXXXXXX/<32-byte socket name> is 108 bytes; the limit is 107 (sun_path holds 108 including the NUL).
       Shorten TMPDIR by at least 1 byte(s)." \
    bash -c "source '$PROJECT_DIR/scripts/axl-common.sh'; axl_test_tmpdir_check '$T108' TMPDIR tmp.XXXXXXXXXX"
# ...and the runner refuses ONCE, up front, rather than failing every test.
# --no-pool: the runner pools by default, and its "pool:" line is not what
# this check is about (nor should it depend on this host's service).
check_exact "run-integration.sh refuses the same base before running anything" 1 \
"ERROR: AXL_QEMU_TMPDIR is too long for a UNIX socket path: $C108/axl-ctest.XXXXXXXX/<32-byte socket name> is 108 bytes; the limit is 107 (sun_path holds 108 including the NUL).
       Shorten AXL_QEMU_TMPDIR by at least 1 byte(s)." \
    env AXL_QEMU_TMPDIR="$C108" AXL_FLAGS_TEST_NESTED=1 \
        "$SCRIPT_DIR/run-integration.sh" --no-build --no-pool --only=test-run-qemu-flags.sh

# The reservation must cover what the tests actually create. Literal names
# only: a name built at runtime (test-ssh-hostile's "$2.sock", 26 bytes today;
# lib/sshd-tmux-lib.sh's "tmux-$name.sock", short names today) is not seen
# here, which is why the reserve keeps headroom over the longest.
# shellcheck source=../../scripts/axl-common.sh
source "$PROJECT_DIR/scripts/axl-common.sh"
# longest_sock_name FILE... -- the longest literal "/<name>.sock" in FILEs.
longest_sock_name() {
    local n longest=""
    while IFS= read -r n; do
        n="${n#/}"
        (( ${#n} > ${#longest} )) && longest="$n"
    done < <(grep -ohE '/[A-Za-z0-9._-]+\.sock\b' "$@" | sort -u)
    printf '%s' "$longest"
}
# The control: the scan must flag a name it is shown, or its silence below
# means nothing.
printf 'S="$TEST_TMPDIR/%s.sock"\n' "$(printf 'n%.0s' {1..40})" \
    > "$SOCK_ROOT/control.sh"
CTL=$(longest_sock_name "$SOCK_ROOT/control.sh")
LONGEST=$(longest_sock_name "$SCRIPT_DIR"/*.sh "$SCRIPT_DIR"/lib/*.sh)
if (( ${#CTL} == 45 )) && [[ -n "$LONGEST" ]] \
   && (( ${#LONGEST} <= AXL_TEST_SOCK_NAME_MAX )); then
    echo "PASS: every literal socket name fits the reserve (longest '$LONGEST', ${#LONGEST} <= $AXL_TEST_SOCK_NAME_MAX; the scan sees a 45-byte control)"
    PASS=$((PASS + 1))
else
    echo "FAIL: socket-name reserve -- control seen as '$CTL' (want 45 bytes), longest '$LONGEST' (${#LONGEST} bytes) against AXL_TEST_SOCK_NAME_MAX=$AXL_TEST_SOCK_NAME_MAX"
    FAIL=$((FAIL + 1))
fi

# --qcow2: the OVMF vars pflash AND the boot disk on qcow2, so a QEMU
# snapshot captures (and a restore reverts) the UEFI variables and the files
# a test wrote -- and so -loadvm can start a new QEMU from the snapshot,
# which refuses while any writable disk cannot hold one. The guest pool's
# requirement (docs/AXL-Test-Guest-Pool-Design.md §6.3). Both lines are
# matched WHOLE, and the raw forms must be gone, not merely joined.
check "--help advertises --qcow2" 0 "[-]-qcow2 " "$RUN_QEMU" --help
VQ=$(QEMU_DRYRUN=1 "$RUN_QEMU" --qcow2 "$DUMMY" 2>&1) || true
VR=$(QEMU_DRYRUN=1 "$RUN_QEMU" "$DUMMY" 2>&1) || true
vq_vars=$(grep -cE '^QEMU_DRYRUN: if=pflash,format=qcow2,file=/[^ ]*/vars\.qcow2$' <<< "$VQ" || true)
vq_disk=$(grep -cE '^QEMU_DRYRUN: format=qcow2,file=/[^ ]*/disk\.qcow2$' <<< "$VQ" || true)
vq_raw=$(grep -cE '^QEMU_DRYRUN: (if=pflash,)?format=raw,file=[^ ]*(vars|disk)' <<< "$VQ" || true)
vr_raw=$(grep -cE '^QEMU_DRYRUN: (if=pflash,format=raw,file=/[^ ]*/vars\.fd|format=raw,file=/[^ ]*/disk\.img)$' <<< "$VR" || true)
if [[ "$vq_vars" == 1 && "$vq_disk" == 1 && "$vq_raw" == 0 && "$vr_raw" == 2 ]]; then
    echo "PASS: --qcow2 puts the vars pflash and the boot disk on qcow2 (and only with it)"
    PASS=$((PASS + 1))
else
    echo "FAIL: --qcow2 -- qcow2 vars $vq_vars, qcow2 disk $vq_disk (want 1 each), raw vars/disk with it $vq_raw (want 0), raw without it $vr_raw (want 2)"
    grep -E 'pflash|disk' <<< "$VQ" | sed 's/^/  /'
    FAIL=$((FAIL + 1))
fi

# AARCH64's boot disk is an explicit virtio-blk-pci created BEFORE any
# --qemu-arg device (qemu_boot_disk_args): a legacy -drive is realized after
# every -device, so a caller's NIC took the lower PCI slot and the firmware
# tried PXE on it first. Its device line comes before the NIC's.
BA=$(QEMU_DRYRUN=1 "$RUN_QEMU" --arch AARCH64 \
        --qemu-arg -device --qemu-arg "virtio-net-pci,netdev=nx,romfile=" \
        --qemu-arg -netdev --qemu-arg "hubport,id=nx,hubid=9" "$DUMMY" 2>&1) || true
ba_disk=$(grep -nxF "QEMU_DRYRUN: virtio-blk-pci,drive=axl_boot" <<< "$BA" | cut -d: -f1 || true)
ba_nic=$(grep -nxF "QEMU_DRYRUN: virtio-net-pci,netdev=nx,romfile=" <<< "$BA" | cut -d: -f1 || true)
if [[ -n "$ba_disk" && -n "$ba_nic" && "$ba_disk" -lt "$ba_nic" ]]; then
    echo "PASS: AARCH64's boot disk is a virtio-blk-pci created before a caller's NIC"
    PASS=$((PASS + 1))
else
    echo "FAIL: AARCH64's boot disk device line (${ba_disk:-absent}) must come before the NIC's (${ba_nic:-absent})"
    grep -E 'axl_boot|netdev=nx' <<< "$BA" | sed 's/^/  /'
    FAIL=$((FAIL + 1))
fi

# --state-dir DIR (with --qcow2): the qcow2 vars and disk live in DIR and
# OUTLIVE the run -- a pooled class restarts a new QEMU from them. Without
# --qcow2 it is refused (a raw image cannot hold the snapshot it is for).
SD="$(mktemp -d)"
check "--help advertises --state-dir" 0 "[-]-state-dir DIR" "$RUN_QEMU" --help
check_exact "--state-dir without --qcow2 is refused" 1 \
"ERROR: --state-dir needs --qcow2: the state it keeps is the qcow2 vars and disk a snapshot lives in" \
    env QEMU_DRYRUN=1 "$RUN_QEMU" --state-dir "$SD" "$DUMMY"
SQ=$(QEMU_DRYRUN=1 "$RUN_QEMU" --qcow2 --state-dir "$SD" "$DUMMY" 2>&1) || true
sd_vars=$(grep -cxF "QEMU_DRYRUN: if=pflash,format=qcow2,file=$SD/vars.qcow2" <<< "$SQ" || true)
sd_disk=$(grep -cxF "QEMU_DRYRUN: format=qcow2,file=$SD/disk.qcow2" <<< "$SQ" || true)
sd_kept=0
for f in vars disk; do
    qemu-img info --output=json "$SD/$f.qcow2" 2>/dev/null | grep -q '"format": "qcow2"' && sd_kept=$((sd_kept + 1))
done
if [[ "$sd_vars" == 1 && "$sd_disk" == 1 && "$sd_kept" == 2 ]]; then
    echo "PASS: --state-dir puts both qcow2 images in DIR, and they outlive the run"
    PASS=$((PASS + 1))
else
    echo "FAIL: --state-dir -- vars line $sd_vars, disk line $sd_disk (want 1 each), qcow2 images left in DIR $sd_kept (want 2)"
    FAIL=$((FAIL + 1))
fi
rm -rf "$SD"

# A dry run starts NO process: a stub virtiofsd first on PATH (run-qemu.sh
# looks there first) records any invocation. The guest pool keys its
# classes from dry runs with --mount, and each used to leave a daemon.
DR="$(mktemp -d)"
mkdir -p "$DR/bin" "$DR/share"
printf '#!/bin/bash\necho "$@" >> "%s/invoked"\nsleep 30\n' "$DR" > "$DR/bin/virtiofsd"
chmod +x "$DR/bin/virtiofsd"
PATH="$DR/bin:$PATH" QEMU_DRYRUN=1 "$RUN_QEMU" --mount "$DR/share" "$DUMMY" > "$DR/out" 2>&1 || true
if [[ ! -e "$DR/invoked" ]] && grep -q '^QEMU_DRYRUN: vhost-user-fs-pci' "$DR/out"; then
    echo "PASS: a dry run with --mount starts no virtiofsd (and still shows the device)"
    PASS=$((PASS + 1))
else
    echo "FAIL: a dry run with --mount -- virtiofsd invoked: $(cat "$DR/invoked" 2>/dev/null || echo no); device shown: $(grep -c '^QEMU_DRYRUN: vhost-user-fs-pci' "$DR/out")"
    FAIL=$((FAIL + 1))
fi

# The dry run names its temp dir, the staged disk's content and the inputs
# outside the argv -- what the guest pool's class key needs to be exact.
D1=$(QEMU_DRYRUN=1 "$RUN_QEMU" --qcow2 "$DUMMY" 2>&1) || true
tmpd=$(sed -n 's/^AXL_DRYRUN_TMPDIR=//p' <<< "$D1")
if [[ -n "$tmpd" ]] && grep -qxF "QEMU_DRYRUN: if=pflash,format=qcow2,file=$tmpd/vars.qcow2" <<< "$D1"; then
    echo "PASS: AXL_DRYRUN_TMPDIR names the run's temp dir, the one the argv uses"
    PASS=$((PASS + 1))
else
    echo "FAIL: AXL_DRYRUN_TMPDIR -- got '$tmpd', not the vars image's directory"
    FAIL=$((FAIL + 1))
fi
cp "$DUMMY" "$DR/extra.bin"
st1=$(QEMU_DRYRUN=1 "$RUN_QEMU" --extra "$DR/extra.bin" "$DUMMY" 2>&1 | sed -n 's/^AXL_DRYRUN_STAGED=//p')
st2=$(QEMU_DRYRUN=1 "$RUN_QEMU" --extra "$DR/extra.bin" "$DUMMY" 2>&1 | sed -n 's/^AXL_DRYRUN_STAGED=//p')
printf 'x' >> "$DR/extra.bin"
st3=$(QEMU_DRYRUN=1 "$RUN_QEMU" --extra "$DR/extra.bin" "$DUMMY" 2>&1 | sed -n 's/^AXL_DRYRUN_STAGED=//p')
if [[ "$st1" =~ ^[0-9a-f]{64}$ && "$st1" == "$st2" && "$st3" =~ ^[0-9a-f]{64}$ && "$st3" != "$st1" ]]; then
    echo "PASS: AXL_DRYRUN_STAGED is the staged disk's content: stable, and a changed file changes it"
    PASS=$((PASS + 1))
else
    echo "FAIL: AXL_DRYRUN_STAGED -- '$st1' / '$st2' (want equal digests) then '$st3' (want different)"
    FAIL=$((FAIL + 1))
fi
# What a booted run records as the skip cache's inputs (AXL_RQ_CACHE_INPUT,
# one line per file; printed from the same list the launch records). It once
# recorded the image and firmware only, while the pooled path recorded --extra
# and --nsh too: a booted test such as test-lsusb-qemu.sh, whose ids file
# reaches the guest by --extra, read FRESH after an edit to that file.
printf 'echo hi\r\n' > "$DR/custom.nsh"
CI=$(QEMU_DRYRUN=1 "$RUN_QEMU" --extra "$DR/extra.bin:ids.json5" --nsh "$DR/custom.nsh" "$DUMMY" 2>&1 \
    | sed -n 's/^AXL_RQ_CACHE_INPUT=//p' | LC_ALL=C sort)
want=$(printf '%s\n' "$DUMMY" "$DR/extra.bin" "$DR/custom.nsh" | LC_ALL=C sort)
if [[ "$(grep -xF -e "$DUMMY" -e "$DR/extra.bin" -e "$DR/custom.nsh" <<< "$CI")" == "$want" ]] \
        && ! grep -qF ':ids.json5' <<< "$CI"; then
    echo "PASS: a booted run's cache inputs include its --extra files (source path, not :dest) and its --nsh"
    PASS=$((PASS + 1))
else
    echo "FAIL: AXL_RQ_CACHE_INPUT -- got [$(tr '\n' ' ' <<< "$CI")], want it to include [$(tr '\n' ' ' <<< "$want")]"
    FAIL=$((FAIL + 1))
fi
fwcode=$(sed -n 's/^QEMU_DRYRUN: if=pflash,format=raw,readonly=on,file=//p' <<< "$D1")
cp "$fwcode" "$DR/fw_CODE.fd"
# The vars template this run chose itself (its AXL_DRYRUN_INPUT), never a name
# guessed from the code file's: find_firmware's pick is QEMU's descriptors'.
cp "$(sed -n 's/^AXL_DRYRUN_INPUT=//p' <<< "$D1")" "$DR/fw_VARS.fd"
D2=$(OVMF_CODE="$DR/fw_CODE.fd" QEMU_DRYRUN=1 "$RUN_QEMU" "$DUMMY" 2>&1) || true
if [[ "$(grep '^AXL_DRYRUN_INPUT=' <<< "$D2")" == "AXL_DRYRUN_INPUT=$DR/fw_VARS.fd" ]]; then
    echo "PASS: AXL_DRYRUN_INPUT names the vars template the run copies"
    PASS=$((PASS + 1))
else
    echo "FAIL: AXL_DRYRUN_INPUT -- got '$(grep '^AXL_DRYRUN_INPUT=' <<< "$D2")', want AXL_DRYRUN_INPUT=$DR/fw_VARS.fd"
    FAIL=$((FAIL + 1))
fi

# --mem SIZE: the guest's RAM, for a pool class whose tests need more than the
# 512M default (the unit class: its FAT RAM disk is taken from guest RAM).
# Both QEMU's -m and the virtio-fs memory backend (which must match it) follow.
MM=$(QEMU_DRYRUN=1 "$RUN_QEMU" --mem 768M --mount "$(dirname "$DUMMY")" "$DUMMY" 2>&1) || true
MD=$(QEMU_DRYRUN=1 "$RUN_QEMU" --mount "$(dirname "$DUMMY")" "$DUMMY" 2>&1) || true
if grep -qxF 'QEMU_DRYRUN: 768M' <<< "$(grep -A1 -xF 'QEMU_DRYRUN: -m' <<< "$MM")" \
   && grep -q 'memory-backend-file,id=axlmem,size=768M,' <<< "$MM" \
   && grep -qxF 'QEMU_DRYRUN: 512M' <<< "$(grep -A1 -xF 'QEMU_DRYRUN: -m' <<< "$MD")"; then
    echo "PASS: --mem 768M sets -m and the memory backend's size (default 512M unchanged)"
    PASS=$((PASS + 1))
else
    echo "FAIL: --mem -- with: $(grep -A1 -- '-m$' <<< "$MM" | tail -1) $(grep -o 'axlmem,size=[^,]*' <<< "$MM"); without: $(grep -A1 -- '-m$' <<< "$MD" | tail -1)"
    FAIL=$((FAIL + 1))
fi
MB=$(QEMU_DRYRUN=1 "$RUN_QEMU" --mem lots "$DUMMY" 2>&1) && MBR=0 || MBR=$?
if [[ $MBR -ne 0 ]] && grep -q 'mem.*lots' <<< "$MB"; then
    echo "PASS: --mem refuses a size that is not <N>M or <N>G"
    PASS=$((PASS + 1))
else
    echo "FAIL: --mem lots -- rc=$MBR $(head -1 <<< "$MB")"
    FAIL=$((FAIL + 1))
fi
# --guestfwd SPEC: a guest-initiated TCP connection to an address on slirp's
# network, forwarded -- with `cmd:` to a program spawned per connection on
# its stdin/stdout. What a pool class's fixed arguments use for the unit
# suite's echo and sink peers: no host port, no server to manage. Appended
# to the netdev in order, after the hostfwds; implies --net.
GF=$(QEMU_DRYRUN=1 "$RUN_QEMU" --guestfwd 'tcp:10.0.2.100:9999-cmd:cat' "$DUMMY" 2>&1) || true
GF2=$(QEMU_DRYRUN=1 "$RUN_QEMU" --net --hostfwd 18999:8080 --guestfwd 'tcp:10.0.2.100:9999-cmd:cat' \
      --guestfwd 'tcp:10.0.2.100:9997-cmd:sh -c "cat > /dev/null"' "$DUMMY" 2>&1) || true
if grep -qxF 'QEMU_DRYRUN: user,id=net0,guestfwd=tcp:10.0.2.100:9999-cmd:cat' <<< "$GF" \
   && grep -qxF 'QEMU_DRYRUN: user,id=net0,hostfwd=tcp::18999-:8080,guestfwd=tcp:10.0.2.100:9999-cmd:cat,guestfwd=tcp:10.0.2.100:9997-cmd:sh -c "cat > /dev/null"' <<< "$GF2"; then
    echo "PASS: --guestfwd appends each forward to the netdev, in order, after the hostfwds (implies --net)"
    PASS=$((PASS + 1))
else
    echo "FAIL: --guestfwd -- alone: $(grep -i 'net0\|guestfwd' <<< "$GF"); with others: $(grep -i 'net0\|guestfwd' <<< "$GF2")"
    FAIL=$((FAIL + 1))
fi
# A comma would end the guestfwd option and start another netdev option --
# QEMU would read the rest as garbage or, worse, as a different option.
GC=$(QEMU_DRYRUN=1 "$RUN_QEMU" --guestfwd 'tcp:10.0.2.100:9999-cmd:a,b' "$DUMMY" 2>&1) && GCR=0 || GCR=$?
GT=$(QEMU_DRYRUN=1 "$RUN_QEMU" --tap tap-nosuch --guestfwd 'tcp:10.0.2.100:9999-cmd:cat' "$DUMMY" 2>&1) && GTR=0 || GTR=$?
if [[ $GCR -ne 0 ]] && grep -q 'guestfwd.*comma' <<< "$GC" && [[ $GTR -ne 0 ]] && grep -q 'guestfwd.*--tap' <<< "$GT"; then
    echo "PASS: --guestfwd refuses a comma in its spec, and refuses --tap (no slirp to forward from)"
    PASS=$((PASS + 1))
else
    echo "FAIL: --guestfwd refusals -- comma: rc=$GCR $(head -1 <<< "$GC"); tap: rc=$GTR $(head -1 <<< "$GT")"
    FAIL=$((FAIL + 1))
fi
# --hostfwd-bind ADDR: the forwarded ports listen on ADDR only (the guest
# pool's agent runs whatever it is sent, so it is loopback); unchanged
# (every interface) without it.
HB=$(QEMU_DRYRUN=1 "$RUN_QEMU" --net --hostfwd 18999:8080 --hostfwd-bind 127.0.0.1 "$DUMMY" 2>&1) || true
HD=$(QEMU_DRYRUN=1 "$RUN_QEMU" --net --hostfwd 18999:8080 "$DUMMY" 2>&1) || true
if grep -qxF 'QEMU_DRYRUN: user,id=net0,hostfwd=tcp:127.0.0.1:18999-:8080' <<< "$HB" \
   && grep -qxF 'QEMU_DRYRUN: user,id=net0,hostfwd=tcp::18999-:8080' <<< "$HD"; then
    echo "PASS: --hostfwd-bind 127.0.0.1 binds the forward to loopback (default unchanged)"
    PASS=$((PASS + 1))
else
    echo "FAIL: --hostfwd-bind -- with: $(grep hostfwd <<< "$HB"); without: $(grep hostfwd <<< "$HD")"
    FAIL=$((FAIL + 1))
fi
check_exact "--hostfwd-bind refuses a non-IPv4 address" 1 \
"ERROR: --hostfwd-bind needs an IPv4 address, got 'localhost'" \
    env QEMU_DRYRUN=1 "$RUN_QEMU" --net --hostfwd 18999:8080 --hostfwd-bind localhost "$DUMMY"
rm -rf "$DR"

# --- a run that ends before its guest leaves NOTHING behind -----------------
# The temp dir is made early; a --background run handed it to the detached
# owner only at the fork, and armed no cleanup before then. So every exit in
# between leaked it: the QEMU_DRYRUN exit (the guest pool dry-runs every boot
# and every class key with --background -- seven leaked dirs in one suite
# run), and any validation failure after the mktemp. With --mount, the
# virtiofsd started before such a failure leaked too.
LB=$(mktemp -d /tmp/rqlk.XXXXXX)
# Also on an abort mid-block: the base, the share, and any virtiofsd a
# refused run leaked before its lb_check could end it.
axl_trap_exit 'rm -f "$DUMMY"; rm -rf "$SOCK_ROOT"; v=$(lb_virtiofsd); [[ -z "$v" ]] || kill $v 2>/dev/null; rm -rf "$LB" "$LB.share"'
leftovers() { find "$LB" -mindepth 1 -maxdepth 1 -print; }
lb_virtiofsd() {   # virtiofsd processes whose argv names this base
    local p
    for p in /proc/[0-9]*; do
        [[ "$(cat "$p/comm" 2>/dev/null)" == virtiofsd ]] || continue
        # A test, not `tr | grep -q`: under pipefail a grep that exits on
        # its match can leave tr with SIGPIPE, reading a hit as a miss.
        [[ "$(tr '\0' ' ' < "$p/cmdline" 2>/dev/null)" == *"$LB/"* ]] && echo "${p#/proc/}"
    done
    return 0
}
lb_check() {   # NAME: the run just made left no dir and no virtiofsd under $LB
    local left v
    left=$(leftovers); v=$(lb_virtiofsd)
    if [[ -z "$left" && -z "$v" ]]; then
        echo "PASS: $1"
        PASS=$((PASS + 1))
    else
        echo "FAIL: $1 -- left: ${left:-no dir}; virtiofsd: ${v:-none}"
        FAIL=$((FAIL + 1))
        if [[ -n "$v" ]]; then kill $v 2>/dev/null || true; fi
        rm -rf "${LB:?}"/*
    fi
}
# Control: the check SEES a leftover (and its cleanup empties the base).
mkdir "$LB/axl-qemu.control"
if [[ "$(leftovers)" == "$LB/axl-qemu.control" ]]; then
    echo "PASS: leak check sees a leftover dir (control)"
    PASS=$((PASS + 1))
else
    echo "FAIL: leak check control -- saw '$(leftovers)'"
    FAIL=$((FAIL + 1))
fi
rm -rf "$LB/axl-qemu.control"

AXL_QEMU_TMPDIR="$LB" QEMU_DRYRUN=1 "$RUN_QEMU" "$DUMMY" >/dev/null 2>&1 || true
lb_check "a foreground dry run leaves no temp dir"
AXL_QEMU_TMPDIR="$LB" QEMU_DRYRUN=1 "$RUN_QEMU" --background "$DUMMY" >/dev/null 2>&1 || true
lb_check "a --background dry run leaves no temp dir"
check_exact "--background with an unwritable --serial-log is refused" 1 \
"ERROR: cannot write --serial-log '$LB/no/such/dir/s.log' (missing dir?)" \
    env AXL_QEMU_TMPDIR="$LB" "$RUN_QEMU" --background --serial-log "$LB/no/such/dir/s.log" "$DUMMY"
lb_check "a refused --background run leaves no temp dir"
if command -v virtiofsd >/dev/null 2>&1 || [[ -x /usr/libexec/virtiofsd ]]; then
    mkdir -p "$LB.share"
    check_exact "--background --mount with a bad --mac is refused" 1 \
"ERROR: --mac: 'bogus' is not a valid MAC address (expect XX:XX:XX:XX:XX:XX)" \
        env AXL_QEMU_TMPDIR="$LB" "$RUN_QEMU" --background --mount "$LB.share" \
            --net --mac bogus "$DUMMY"
    lb_check "a refused --background --mount run leaves no temp dir and no virtiofsd"
else
    echo "SKIP: --background --mount refusal (no virtiofsd)"
fi
# --tpm: the swtpm a run starts goes with a run that ends before its guest
# (a refusal after it started), and a swtpm that fails takes the virtiofsd
# started before it with it. lb_swtpm: swtpm processes whose argv names this
# base (each run's state and socket are under it).
lb_swtpm() {
    local p
    for p in /proc/[0-9]*; do
        [[ "$(cat "$p/comm" 2>/dev/null)" == swtpm ]] || continue
        [[ "$(tr '\0' ' ' < "$p/cmdline" 2>/dev/null)" == *"$LB/"* ]] && echo "${p#/proc/}"
    done
    return 0
}
if command -v swtpm > /dev/null 2>&1 || [[ -x /usr/bin/swtpm ]]; then
    for bg in "" --background; do
        check_exact "--tpm${bg:+ $bg} with a bad --mac (after swtpm started) is refused" 1 \
"ERROR: --mac: 'bogus' is not a valid MAC address (expect XX:XX:XX:XX:XX:XX)" \
            env AXL_QEMU_TMPDIR="$LB" "$RUN_QEMU" $bg --tpm --net --mac bogus "$DUMMY"
        sleep 0.3
        s=$(lb_swtpm)
        if [[ -z "$s" ]]; then
            echo "PASS: a refused --tpm${bg:+ $bg} run leaves no swtpm"
            PASS=$((PASS + 1))
        else
            echo "FAIL: a refused --tpm${bg:+ $bg} run left swtpm: $s"
            FAIL=$((FAIL + 1))
            kill $s 2>/dev/null || true
        fi
        lb_check "a refused --tpm${bg:+ $bg} run leaves no temp dir"
    done
else
    echo "SKIP: --tpm refusal (no swtpm)"
fi
if command -v virtiofsd >/dev/null 2>&1 || [[ -x /usr/libexec/virtiofsd ]]; then
    # A swtpm that fails as it starts: the virtiofsd already running goes too.
    printf '#!/bin/sh\necho "stub swtpm: refusing" >&2\nexit 1\n' > "$LB.swtpm-fail"
    chmod +x "$LB.swtpm-fail"
    mkdir -p "$LB.share"
    out=$(env SWTPM="$LB.swtpm-fail" AXL_QEMU_TMPDIR="$LB" "$RUN_QEMU" --tpm --mount "$LB.share" "$DUMMY" 2>&1) && rc=0 || rc=$?
    if [[ "$rc" == 1 && "$out" == *"ERROR: --tpm: swtpm did not create its socket"* ]]; then
        echo "PASS: a swtpm that fails ends the run, said"
        PASS=$((PASS + 1))
    else
        echo "FAIL: a failing swtpm: rc=$rc out=[$out]"
        FAIL=$((FAIL + 1))
    fi
    lb_check "a run whose swtpm failed leaves no temp dir and no virtiofsd"
    rm -f "$LB.swtpm-fail"
fi
rm -rf "$LB" "$LB.share"

# --- the boot bound and the script bound (foreground) ----------------------
# --timeout bounds the guest's SCRIPT: it counts from the staged startup.nsh's
# sentinel, not from QEMU's start. The firmware boot before it has its own
# bound, --boot-timeout. A loaded host once took 6-12 s of a 15 s --timeout to
# boot, and the tar tests were cut off mid-script making steady progress.
# A stub QEMU (found through QEMU_DIR, as test-run-qemu-pooled.sh's is) plays
# the guest: FIRMWARE-START and STUB_BOOT_S of "firmware", then the Shell banner and the sentinel
# (unless STUB_NO_SENTINEL=1), SCRIPT-RUNNING, STUB_RUN_S of "script", then
# SCRIPT-END. STUB_QUIET=1: the app prints nothing after the sentinel.
# AXL_SHELL_LAUNCHER=0 throughout: a run with no sentinel would otherwise
# record a launcher fault against the REAL firmware in the user's memo.
BT="$(mktemp -d)"
axl_trap_exit 'rm -f "$DUMMY"; rm -rf "$SOCK_ROOT" "$BT" "$FX"'
mkdir -p "$BT/stub"
cat > "$BT/stub/qemu-system-x86_64" <<'EOF'
#!/bin/bash
# say LINE: LINE on the console, and in STUB_TRACE once it is there (the
# point a test fires its outer timeout at).
say() { echo "$1"; [[ -z "${STUB_TRACE:-}" ]] || echo "$1" >> "$STUB_TRACE"; }
say "FIRMWARE-START"
sleep "${STUB_BOOT_S:-0}"
# Taken before the launch line, which the banner's deadline counts from: the
# hang below cannot then read shorter than that deadline.
hung=$EPOCHREALTIME
echo 'BdsDxe: starting Boot0001 "UEFI QEMU HARDDISK"'
# A launcher that loads and never chains the Shell -- on the first attempt
# only: a run-qemu.sh retry exports AXL_SHELL_LAUNCHER_RETRIED=1.
if [[ "${STUB_LAUNCHER_HANG:-0}" == 1 && "${AXL_SHELL_LAUNCHER_RETRIED:-0}" != 1 ]]; then
    echo "LAUNCHER-HUNG"
    # How long the hang lasted until the run ended it (STUB_HANG_LOG): which
    # deadline did, read off the hang itself, not off the whole run's wall.
    trap 'kill "$!" 2>/dev/null; echo "$hung $EPOCHREALTIME" > "${STUB_HANG_LOG:-/dev/null}"; exit 143' TERM
    sleep 100 &
    wait "$!"
fi
# STUB_OLD_SHELL=1: the EFI 1.x Shell's banner (Shell106, measured), then
# STUB_SHELL_S seconds before the script -- its startup countdown, which it
# runs even under the launcher (it does not honour "-delay 0").
if [[ "${STUB_OLD_SHELL:-0}" == 1 ]]; then
    echo "EFI Shell version 2.70 [1.0]"
else
    echo "UEFI Interactive Shell v2.2"
fi
sleep "${STUB_SHELL_S:-0}"
[[ "${STUB_NO_SENTINEL:-0}" == 1 ]] || echo "___AXL_APP_OUTPUT_BEGIN___"
[[ "${STUB_QUIET:-0}" == 1 ]] && exit 0
say "SCRIPT-RUNNING"
sleep "${STUB_RUN_S:-0}"
echo "SCRIPT-END"
EOF
chmod +x "$BT/stub/qemu-system-x86_64"
cp "$BT/stub/qemu-system-x86_64" "$BT/stub/qemu-system-aarch64"
# What a run stages as the Shell launcher (AXL_SHELL_LAUNCHER_BIN): the stub
# never runs it, so any PE header will do.
printf 'MZ' > "$BT/launcher.efi"
BT_LEFT=0   # watcher processes found alive as run-qemu.sh returned, summed
# bt NAME ENV... -- ARGS...: one stub-booted run; its output (less the Shell
# extraction notes a booted run prints) in $BT/NAME.out, exit in BT_RC, wall
# seconds in BT_S, its TIMING line's rc= in BT_TRC. Bounded: a run the bounds
# fail to end is this test's FAIL -- or BT_OUTER seconds, an outer `timeout`
# as ~140 callers wrap the script in. Every run also counts the processes
# still carrying run-qemu.sh's argv (it names $DUMMY) the instant it returns:
# a watcher that outlives the script can write into a directory its cleanup
# is removing.
bt() {
    local name="$1" t0 t1
    shift
    local -a envs=()
    while [[ "$1" != -- ]]; do envs+=("$1"); shift; done
    shift
    t0=$(date +%s)
    BT_RC=0
    : > "$BT/$name.trace"
    env -u AXL_POOL_AGENT AXL_TEST_TIMING_LOG="$BT/$name.timing" AXL_SHELL_LAUNCHER=0 QEMU_DIR="$BT/stub" \
        AXL_QEMU_TMPDIR="$BT" STUB_TRACE="$BT/$name.trace" ${envs[@]+"${envs[@]}"} \
        timeout "${BT_OUTER:-120}" "$RUN_QEMU" --no-cpu-warn "$@" "$DUMMY" > "$BT/$name.raw" 2>&1 &
    local tp=$! k
    # BT_FIRE=LINE: the outer `timeout` expires once the guest has said LINE
    # (ALRM is its own expiry: it TERMs run-qemu.sh, exits 124) -- at a point
    # in the guest's life, not after fixed seconds that a slow start eats.
    # BT_FIRE_SENT=1: and once the boot watcher has recorded the sentinel
    # (its .sentinel in the run's TMPDIR), for a diagnosis that reads it.
    if [[ -n "${BT_FIRE:-}" ]]; then
        for (( k = 0; k < 600; k++ )); do
            if grep -qxF -- "$BT_FIRE" "$BT/$name.trace" \
               && { [[ -z "${BT_FIRE_SENT:-}" ]] || compgen -G "$BT/axl-qemu.*/.sentinel" > /dev/null; }; then
                break
            fi
            kill -0 "$tp" 2>/dev/null || break
            sleep 0.1
        done
        kill -s ALRM "$tp" 2>/dev/null || true
    fi
    wait "$tp" || BT_RC=$?
    BT_LEFT=$(( BT_LEFT + $( { pgrep -f -- "$DUMMY" || true; } | wc -l) ))
    t1=$(date +%s)
    BT_S=$(( t1 - t0 ))
    grep -v 'Extracted Shell.efi' "$BT/$name.raw" > "$BT/$name.out" || true
    # Not a bare $(sed ...) under set -e: a run ended before it wrote a TIMING
    # line leaves no file, and sed's exit 2 ended this whole test, unreported.
    BT_TRC=$(sed -n 's/^TIMING: run-qemu .* rc=//p' "$BT/$name.timing" 2>/dev/null) \
        || BT_TRC="(no TIMING line)"
}
bt_verdict() {   # NAME OK DETAIL
    if [[ "$2" == 1 ]]; then
        echo "PASS: $1"
        PASS=$((PASS + 1))
    else
        echo "FAIL: $1 -- $3"
        sed 's/^/  | /' "$BT/$4.out"
        FAIL=$((FAIL + 1))
    fi
}

# A 6 s boot against a 4 s --timeout: the script still gets its 4 s (it needs
# 2). Before the split, the run was killed during the boot and printed nothing.
bt slowboot STUB_BOOT_S=6 STUB_RUN_S=2 -- --timeout 4
ok=0; [[ "$BT_RC" == 0 && "$(cat "$BT/slowboot.out")" == $'SCRIPT-RUNNING\nSCRIPT-END' ]] && ok=1
bt_verdict "a slow boot does not eat --timeout: the script after a 6 s boot gets its 4 s" \
    "$ok" "rc=$BT_RC, ${BT_S}s, output not exactly SCRIPT-RUNNING, SCRIPT-END" slowboot

# A boot past --boot-timeout fails, saying which bound and why -- and at the
# boot bound, not at boot + script.
bt bootbound STUB_BOOT_S=100 -- --timeout 30 --boot-timeout 3
want="[run-qemu] ERROR: the guest did not reach its startup script within --boot-timeout 3s
[run-qemu]   (no ___AXL_APP_OUTPUT_BEGIN___ on its console: the firmware or the Shell never ran startup.nsh)
[run-qemu]   its console ends:
  | FIRMWARE-START"
got=$(cat "$BT/bootbound.out")
ok=0; [[ "$BT_RC" == 1 && "$got" == "$want" && "$BT_S" -lt 20 && "$BT_TRC" == 124 ]] && ok=1
bt_verdict "a boot past --boot-timeout fails with exit 1, names the boot bound, shows the console" \
    "$ok" "rc=$BT_RC (want 1), ${BT_S}s (want < 20), TIMING rc=$BT_TRC (want 124), or output not exactly the message" bootbound

# A guest that hangs AFTER its sentinel (a negative test's never-exiting
# script) is killed at --timeout from the sentinel, not after the boot
# allowance as well: --boot-timeout 60 must not make this run take 60 s.
bt hang STUB_RUN_S=100 -- --timeout 3 --boot-timeout 60
# rc=124 in its TIMING line, as a fixed `timeout` expiring gave: the watcher
# ends the guest through its `timeout` (SIGALRM), not around it.
ok=0; [[ "$BT_RC" == 0 && "$BT_S" -lt 20 && "$(cat "$BT/hang.out")" == SCRIPT-RUNNING && "$BT_TRC" == 124 ]] && ok=1
bt_verdict "a script that never ends is killed at --timeout, not --timeout + --boot-timeout" \
    "$ok" "rc=$BT_RC (want 0), ${BT_S}s (want < 20), TIMING rc=$BT_TRC (want 124), or output not exactly SCRIPT-RUNNING" hang

# No sentinel staged (--boot-target: BDS runs the app, no startup.nsh): there
# is nothing to split on, so --timeout bounds the whole run as it always did,
# and the missing sentinel is NOT a boot failure.
bt bootTarget STUB_NO_SENTINEL=1 STUB_RUN_S=100 -- --boot-target --timeout 3 --boot-timeout 60
ok=0; [[ "$BT_RC" == 0 && "$BT_S" -lt 20 ]] && ! grep -qF -- '--boot-timeout' "$BT/bootTarget.out" && ok=1
bt_verdict "--boot-target (no sentinel): --timeout bounds the whole run, no boot-bound failure" \
    "$ok" "rc=$BT_RC (want 0), ${BT_S}s (want < 20), or a boot-bound message" bootTarget

# An app that prints NOTHING is a run like any other: exit 0, no output. The
# output filter was a grep chain under pipefail, and a grep that selects no
# line exits 1 -- so a silent app failed the run.
bt quiet STUB_QUIET=1 -- --timeout 10
ok=0; [[ "$BT_RC" == 0 && ! -s "$BT/quiet.out" ]] && ok=1
bt_verdict "an app that prints nothing: exit 0, empty output" \
    "$ok" "rc=$BT_RC (want 0), output not empty" quiet

# AN OUTER `timeout` STILL GETS A DIAGNOSIS. A caller's wrapper can end the
# run before either bound does -- and a TERM'd run used to print nothing at
# all. It now says what the guest was doing, for how long, and how its console
# ended. No --boot-timeout here: the line names the DEFAULT, pinning it (x64
# 60 s, AARCH64 120 s).
bt_norm() { sed -E 's/[0-9]+\.[0-9]{3}s/Ns/g' "$BT/$1.out"; }
BT_FIRE=FIRMWARE-START bt sigboot STUB_BOOT_S=100 -- --timeout 30
want='[run-qemu] stopped by SIGTERM after Ns, booting: in the firmware, no boot loader started yet (--boot-timeout 60s)
[run-qemu]   its console ends:
  | FIRMWARE-START'
ok=0; [[ "$BT_RC" == 124 && "$(bt_norm sigboot)" == "$want" ]] && ok=1
bt_verdict "an outer timeout during the boot: the phase, the time, the console (x64 default 60 s)" \
    "$ok" "rc=$BT_RC (want 124), output not exactly the diagnosis" sigboot
BT_FIRE=FIRMWARE-START bt sigboota STUB_BOOT_S=100 -- --arch AARCH64 --timeout 30
want='[run-qemu] stopped by SIGTERM after Ns, booting: in the firmware, no boot loader started yet (--boot-timeout 120s)
[run-qemu]   its console ends:
  | FIRMWARE-START'
ok=0; [[ "$BT_RC" == 124 && "$(bt_norm sigboota)" == "$want" ]] && ok=1
bt_verdict "...on AARCH64, whose default boot bound is 120 s" \
    "$ok" "rc=$BT_RC (want 124), output not exactly the diagnosis" sigboota
BT_FIRE=SCRIPT-RUNNING BT_FIRE_SENT=1 bt sigrun STUB_RUN_S=100 -- --timeout 30
want='[run-qemu] stopped by SIGTERM after Ns, running its startup script for Ns (--timeout 30s)
[run-qemu]   its console ends:
  | FIRMWARE-START
  | BdsDxe: starting Boot0001 "UEFI QEMU HARDDISK"
  | UEFI Interactive Shell v2.2
  | ___AXL_APP_OUTPUT_BEGIN___
  | SCRIPT-RUNNING'
ok=0; [[ "$BT_RC" == 124 && "$(bt_norm sigrun)" == "$want" ]] && ok=1
bt_verdict "an outer timeout during the script: the phase, the time, the console" \
    "$ok" "rc=$BT_RC (want 124), output not exactly the diagnosis" sigrun

# THE LAUNCHER SELF-HEAL keys on the Shell banner, not on the boot bound. A
# launcher that started (BdsDxe's "starting" line) and never chained the Shell
# is retried as soon as the banner is overdue -- a quarter of --boot-timeout,
# here 5 s of 20 -- and the healed run carries no ERROR line. A boot that
# never got as far as the launcher is not the launcher's fault: it fails on
# the boot bound with no retry and no memo, so a slow firmware can never mark
# a healthy launcher bad.
memos() { find "$1" -type f 2>/dev/null | wc -l; }
bt lhang STUB_LAUNCHER_HANG=1 STUB_HANG_LOG="$BT/lhang.hang" AXL_SHELL_LAUNCHER=auto AXL_SHELL_LAUNCHER_BIN="$BT/launcher.efi" \
    XDG_CACHE_HOME="$BT/cache-l" -- --timeout 10 --boot-timeout 20
want='[run-qemu] shell launcher did not reach the Shell on this firmware;
[run-qemu] retrying with a direct Shell boot (recorded, so later runs skip it).
SCRIPT-RUNNING
SCRIPT-END'
# Which deadline ended the hang, from the hang itself: the banner's (5 s from
# the watcher's read of the launch line, which the stub's clock starts
# before) and not the boot bound's (20 s from QEMU's start). The whole run's
# wall time also holds the retry -- Shell extraction, a second launch --
# which a loaded host stretched to 21 s. No log (a stub ended by KILL, or
# never hung) reads empty -- a FAIL, never an abort under set -e.
hang_s=$(awk '{ printf "%.1f", $2 - $1 }' "$BT/lhang.hang" 2>/dev/null) || hang_s=""
ok=0; [[ "$BT_RC" == 0 && "$(cat "$BT/lhang.out")" == "$want" \
         && -n "$hang_s" && "${hang_s%.*}" -ge 5 && "${hang_s%.*}" -lt 15 \
         && "$(memos "$BT/cache-l/axl-sdk/shell-launcher-blocklist")" == 1 ]] && ok=1
bt_verdict "a hung launcher: retried once the banner is overdue (not at the boot bound), one memo, no ERROR" \
    "$ok" "rc=$BT_RC (want 0), hung ${hang_s:-?}s before the run ended it (want 5-15: the banner's deadline, not the boot bound's 20), memos $(memos "$BT/cache-l/axl-sdk/shell-launcher-blocklist") (want 1), or output not exactly the retry" lhang
bt slowfw STUB_BOOT_S=100 AXL_SHELL_LAUNCHER=auto AXL_SHELL_LAUNCHER_BIN="$BT/launcher.efi" \
    XDG_CACHE_HOME="$BT/cache-s" -- --timeout 10 --boot-timeout 3
want="[run-qemu] ERROR: the guest did not reach its startup script within --boot-timeout 3s
[run-qemu]   (no ___AXL_APP_OUTPUT_BEGIN___ on its console: the firmware or the Shell never ran startup.nsh)
[run-qemu]   its console ends:
  | FIRMWARE-START"
ok=0; [[ "$BT_RC" == 1 && "$(cat "$BT/slowfw.out")" == "$want" \
         && "$(memos "$BT/cache-s/axl-sdk/shell-launcher-blocklist")" == 0 ]] && ok=1
bt_verdict "a firmware too slow for the boot bound: fails, no retry, no launcher memo" \
    "$ok" "rc=$BT_RC (want 1), memos $(memos "$BT/cache-s/axl-sdk/shell-launcher-blocklist") (want 0), or output not exactly the boot failure" slowfw

# An EFI 1.x Shell (`--shell Shell106.efi`) prints "EFI Shell version", not
# "UEFI Interactive Shell", and still counts down 5 s under the launcher: its
# banner must stop the launcher deadline, or a slow countdown reads as a
# launcher that never chained -- a memo keyed on the firmware, and every
# later run of it paying the countdown.
bt oldshell STUB_OLD_SHELL=1 STUB_SHELL_S=8 AXL_SHELL_LAUNCHER=auto AXL_SHELL_LAUNCHER_BIN="$BT/launcher.efi" \
    XDG_CACHE_HOME="$BT/cache-o" -- --timeout 10 --boot-timeout 20
ok=0; [[ "$BT_RC" == 0 && "$(cat "$BT/oldshell.out")" == $'SCRIPT-RUNNING\nSCRIPT-END' \
         && "$(memos "$BT/cache-o/axl-sdk/shell-launcher-blocklist")" == 0 ]] && ok=1
bt_verdict "an EFI 1.x Shell's banner counts: its countdown is not a launcher fault, no memo" \
    "$ok" "rc=$BT_RC (want 0), memos $(memos "$BT/cache-o/axl-sdk/shell-launcher-blocklist") (want 0), or output not exactly SCRIPT-RUNNING, SCRIPT-END" oldshell
# A --shell override is the caller's own Shell, not evidence about this
# firmware and launcher: a missing banner under it fails loudly, never a memo.
bt override STUB_LAUNCHER_HANG=1 AXL_SHELL_LAUNCHER=auto AXL_SHELL_LAUNCHER_BIN="$BT/launcher.efi" \
    XDG_CACHE_HOME="$BT/cache-v" -- --shell "$BT/launcher.efi" --timeout 10 --boot-timeout 6
want="[run-qemu] using shell override: $BT/launcher.efi
[run-qemu] ERROR: the guest did not reach its startup script within --boot-timeout 6s
[run-qemu]   (no ___AXL_APP_OUTPUT_BEGIN___ on its console: the firmware or the Shell never ran startup.nsh)
[run-qemu]   its console ends:
  | FIRMWARE-START
  | BdsDxe: starting Boot0001 \"UEFI QEMU HARDDISK\"
  | LAUNCHER-HUNG"
ok=0; [[ "$BT_RC" == 1 && "$(cat "$BT/override.out")" == "$want" \
         && "$(memos "$BT/cache-v/axl-sdk/shell-launcher-blocklist")" == 0 ]] && ok=1
bt_verdict "--shell: no launcher retry and no memo, a loud boot failure instead" \
    "$ok" "rc=$BT_RC (want 1), memos $(memos "$BT/cache-v/axl-sdk/shell-launcher-blocklist") (want 0), or output not exactly the boot failure" override

# A sentinel already on the console when the boot bound comes due is not a
# boot failure, however late the watcher reads it. AXL_RQ_TEST_SENTINEL_LAG (a
# test hook) holds the watcher that long on the sentinel's line, past the
# 2 s bound; the bound must look at the log before it fires. The script runs
# 6 s, past the lag, so a false boot expiry would cut it short.
bt lag STUB_BOOT_S=1 STUB_RUN_S=6 AXL_RQ_TEST_SENTINEL_LAG=3 -- --timeout 10 --boot-timeout 2
ok=0; [[ "$BT_RC" == 0 && "$(cat "$BT/lag.out")" == $'SCRIPT-RUNNING\nSCRIPT-END' ]] && ok=1
bt_verdict "a sentinel read late is not a boot failure: the bound re-reads the log first" \
    "$ok" "rc=$BT_RC (want 0), output not exactly SCRIPT-RUNNING, SCRIPT-END" lag

# The watcher is STOPPED, not left to notice the guest is gone: here the
# guest exits right after its sentinel while the hook holds the watcher 3 s
# on that line -- only _rq_phase_unwatch can end it before the cleanup, and
# the linger count below sees it if not.
bt lagquiet STUB_QUIET=1 AXL_RQ_TEST_SENTINEL_LAG=3 -- --timeout 10
ok=0; [[ "$BT_RC" == 0 && ! -s "$BT/lagquiet.out" ]] && ok=1
bt_verdict "a guest that ends while its watcher is busy: a clean run (the watcher is stopped, see below)" \
    "$ok" "rc=$BT_RC (want 0), output not empty" lagquiet

# The same busy watcher when an outer timeout ends the run inside its lag
# (just after the script started): the phase comes from the console, as the
# watcher had not recorded the sentinel yet.
BT_FIRE=SCRIPT-RUNNING bt siglag STUB_RUN_S=100 AXL_RQ_TEST_SENTINEL_LAG=4 -- --timeout 30
want='[run-qemu] stopped by SIGTERM after Ns, running its startup script (--timeout 30s)
[run-qemu]   its console ends:
  | FIRMWARE-START
  | BdsDxe: starting Boot0001 "UEFI QEMU HARDDISK"
  | UEFI Interactive Shell v2.2
  | ___AXL_APP_OUTPUT_BEGIN___
  | SCRIPT-RUNNING'
ok=0; [[ "$BT_RC" == 124 && "$(bt_norm siglag)" == "$want" ]] && ok=1
bt_verdict "an outer timeout while the watcher is busy: the phase from the console" \
    "$ok" "rc=$BT_RC (want 124), output not exactly the diagnosis" siglag

# --gdb lifts the boot bound with --timeout (to an hour): a --gdb-halt guest
# waits before the firmware's first instruction for a debugger to attach, so
# a boot bound would end the session it exists for. (The stub ignores -gdb.)
bt gdb STUB_BOOT_S=5 -- --gdb 1234 --boot-timeout 2
ok=0; [[ "$BT_RC" == 0 && "$(cat "$BT/gdb.out")" == $'SCRIPT-RUNNING\nSCRIPT-END' ]] && ok=1
bt_verdict "--gdb lifts the boot bound: a 5 s boot outlives --boot-timeout 2" \
    "$ok" "rc=$BT_RC (want 0), ${BT_S}s, output not exactly SCRIPT-RUNNING, SCRIPT-END" gdb
# Summed over every run above: none left a watcher behind.
if [[ "$BT_LEFT" == 0 ]]; then
    echo "PASS: no watcher outlives run-qemu.sh (checked as each run returned)"
    PASS=$((PASS + 1))
else
    echo "FAIL: $BT_LEFT process(es) with run-qemu.sh's argv were alive as it returned"
    FAIL=$((FAIL + 1))
fi
rm -rf "$BT"

check_exact "--boot-timeout 0 is refused" 1 \
"ERROR: --boot-timeout: '0' is not a positive whole number of seconds" \
    "$RUN_QEMU" --boot-timeout 0 "$DUMMY"
check_exact "--boot-timeout abc is refused" 1 \
"ERROR: --boot-timeout: 'abc' is not a positive whole number of seconds" \
    "$RUN_QEMU" --boot-timeout abc "$DUMMY"
check "--help documents --boot-timeout and its defaults" 0 \
    " --boot-timeout SECS +Bound on the firmware boot \(default: 60; 120 on AARCH64\)" \
    "$RUN_QEMU" --help
check "--help says --timeout counts from the startup script" 0 \
    " --timeout SECS +Bound on the guest's startup script, counted from" \
    "$RUN_QEMU" --help

# --- an interactive run fits the console to the terminal -----------------
# The largest text mode the firmware offers for the run's display (its
# release's measured list) that the terminal holds; one fit, for both the
# startup.nsh `mode` line and the host's scroll region (printed by the dry
# run as AXL_DRYRUN_CONSOLE). A real pty of a set size (script(1)), so
# run-qemu.sh's own `stty size` reads it -- no knob for the test.
TMR="$(mktemp -d)"
axl_trap_exit 'rm -f "$DUMMY"; rm -rf "$SOCK_ROOT" "$BT" "$FX" "$TMR"'
mkdir -p "$TMR/rel/x64" "$TMR/rel/aa64" "$TMR/desc" "$TMR/bad/x64" "$TMR/bad-desc"
cp "$FX/images/x64-code.fd" "$TMR/rel/x64/code.fd"; : > "$TMR/rel/x64/vars.fd"
cp "$FX/images/aa64-code.fd" "$TMR/rel/aa64/code.fd"; : > "$TMR/rel/aa64/vars.fd"
cp "$PROJECT_DIR/test/integration/fixtures/firmware-text-modes/manifest.json" "$TMR/rel/manifest.json"
# A release whose manifest does not parse: the selector cannot answer, which
# is warned -- never read as "no list".
cp "$FX/images/x64-code.fd" "$TMR/bad/x64/code.fd"; : > "$TMR/bad/x64/vars.fd"
echo 'not json' > "$TMR/bad/manifest.json"
tmr_desc() {   # tmr_desc FILE CODE VARS QARCH MACHINE FEATURES
    cat > "$1" <<EOF
{ "interface-types": ["uefi"],
  "mapping": { "device": "flash", "mode": "split",
    "executable": { "filename": "$2", "format": "raw" },
    "nvram-template": { "filename": "$3", "format": "raw" } },
  "targets": [ { "architecture": "$4", "machines": ["$5"] } ],
  "features": [ $6 ] }
EOF
}
tmr_desc "$TMR/desc/01-tmr-x64.json" "$TMR/rel/x64/code.fd" "$TMR/rel/x64/vars.fd" x86_64 'pc-q35-*' ''
tmr_desc "$TMR/desc/01-tmr-aa64.json" "$TMR/rel/aa64/code.fd" "$TMR/rel/aa64/vars.fd" aarch64 'virt-*' '"verbose-static"'
tmr_desc "$TMR/bad-desc/01-bad-x64.json" "$TMR/bad/x64/code.fd" "$TMR/bad/x64/vars.fd" x86_64 'pc-q35-*' ''
printf 'echo custom\n' > "$TMR/custom.nsh"
fit_run() {   # fit_run ROWS COLS SEARCH [run-qemu args...] -> the dry run's output, plain
    local rows="$1" cols="$2" search="$3" cmd
    shift 3
    printf -v cmd '%q ' env AXL_FIRMWARE_SEARCH="$search" QEMU_DRYRUN=1 AXL_RUN_QEMU_POOL=0 \
        "$RUN_QEMU" "$@" "$DUMMY"
    script -qec "stty rows $rows cols $cols; $cmd" /dev/null 2>&1 | tr -d '\r' | sed 's/\x1b\[[0-9;]*m//g'
}
fit_of() {   # fit_of ROWS COLS SEARCH [run-qemu args...] -> AXL_DRYRUN_CONSOLE's value, "none", or "dryrun-failed"
    local out
    out=$(fit_run "$@")
    # The dry run prints its temp dir just before the console line: without
    # it the run failed, and "none" would be a crash read as a pass.
    if ! grep -q '^AXL_DRYRUN_TMPDIR=' <<< "$out"; then
        echo dryrun-failed
        return
    fi
    sed -n 's/^AXL_DRYRUN_CONSOLE=//p' <<< "$out" | grep . || echo none
}
same_fit() {   # same_fit NAME GOT WANT
    if [[ "$2" == "$3" ]]; then
        echo "PASS: $1"; PASS=$((PASS + 1))
    else
        echo "FAIL: $1 -- got '$2', want '$3'"; FAIL=$((FAIL + 1))
    fi
}
same_fit "-i on a 130x50 terminal: the largest std-vga mode it holds, by area (128 40)" \
    "$(fit_of 50 130 "$TMR/desc" -i)" "128 40"
same_fit "-i on 300x80: X64's display is std-vga by default (160 42; serial's would be 240 56)" \
    "$(fit_of 80 300 "$TMR/desc" -i)" "160 42"
same_fit "...and with --gpu (160 42)" \
    "$(fit_of 80 300 "$TMR/desc" -i --gpu)" "160 42"
same_fit "-i on 300x80 with --no-gpu: the serial list (240 56)" \
    "$(fit_of 80 300 "$TMR/desc" -i --no-gpu)" "240 56"
same_fit "-i on a terminal exactly 160x42: 160 42" \
    "$(fit_of 42 160 "$TMR/desc" -i)" "160 42"
same_fit "AARCH64 -i on 300x80: serial (240 56)" \
    "$(fit_of 80 300 "$TMR/desc" --arch AARCH64 -i)" "240 56"
same_fit "AARCH64 -i --gpu on 300x80: the virtio-gpu list (200 50)" \
    "$(fit_of 80 300 "$TMR/desc" --arch AARCH64 -i --gpu)" "200 50"
same_fit "-i with a custom --nsh: no mode is set, so the firmware's own (std-vga starts 160 42)" \
    "$(fit_of 50 130 "$TMR/desc" -i --nsh "$TMR/custom.nsh")" "160 42"
same_fit "...and with --no-gpu, serial's (240 56)" \
    "$(fit_of 50 130 "$TMR/desc" -i --no-gpu --nsh "$TMR/custom.nsh")" "240 56"
same_fit "-i on a firmware with no measured list: the old rule, 100 31" \
    "$(fit_of 50 130 "$FX/qemu/firmware" -i)" "100 31"
same_fit "...and 80 25 on a terminal under 31 rows" \
    "$(fit_of 28 120 "$FX/qemu/firmware" -i)" "80 25"
same_fit "...and no list is not warned about (it is the earlier rule, not a failure)" \
    "$(fit_run 50 130 "$FX/qemu/firmware" -i | grep -F 'console fit' || echo none)" "none"
same_fit "a manifest the selector cannot read falls back to the old rule (100 31)..." \
    "$(fit_of 50 130 "$TMR/bad-desc" -i)" "100 31"
same_fit "...and is WARNED, not read as 'no list'" \
    "$(fit_run 50 130 "$TMR/bad-desc" -i | grep -F 'console fit')" \
    "[WARN] run-qemu: console fit: axl-firmware-select.py exited 3: $TMR/bad/manifest.json is not a release manifest -- the earlier rule decides"
same_fit "a run that is not interactive sets no console mode" \
    "$(fit_of 50 130 "$TMR/desc")" "none"

echo
echo "----------------------------------------"
echo "  $PASS passed, $FAIL failed"
echo "----------------------------------------"

[[ "$FAIL" -eq 0 ]]
