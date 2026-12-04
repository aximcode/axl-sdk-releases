#!/bin/bash
# test-meta: arch=x64 needs= est=190 local-only=1 guest=none
# test-meta: builds=ARCH=x64,sd-sibling,fs-path-selftest,fs-read,io-streams,shell-status-selftest
# guest=none: the boot is the subject: the EFI 1.x Shell (--shell) as the
#   booted Shell, which no pool guest runs.
# test-old-shell — pins the SDK's old EFI 1.x shell support (no
# EDK2 EFI_SHELL_PROTOCOL) against the real EFI Toolkit "newshell"
# (Shell106.efi), which QEMU's bundled OVMF shell can't reproduce.
#
# Two things this proves that the modern-shell suites cannot:
#   1. Shell-independent sibling-locate (Finding 1): a shared-driver
#      launcher resolves its version-pinned sibling driver from its own
#      LoadedImage device path, with no EFI_SHELL_PROTOCOL. The
#      sd-sibling "beside" fixture: probe + driver-A co-staged in app/;
#      `probe beside` must report SDSIB:sibling=OK and dispatch tag A.
#   2. mkrd on a shell with no programmatic map (Finding 2): `mkrd
#      SCRATCH` creates + connects the disk, prints a `map -r` advisory,
#      and exits 0 (NOT EFI_ABORTED); after `map -r` the disk enumerates
#      as an fsN and a write+read round-trip on it succeeds. A re-run says
#      "reused" and asks for `map -r` only while the disk is unmounted,
#      and `mkrd -d` names `map -r`, never `map -u` (this shell has none).
#
# Later scenarios add the file layer, a resident driver's file read, the
# stdout/stderr split and (Scenario 8) this shell's `ifconfig` reading the
# pre-UEFI-2.4 IPv4 protocols AXL publishes once netload brings a NIC up.
# Scenarios 9 and 10 run `which` under this shell and under Dell's custom
# UEFI Shell (DellShel.efi beside it, or AXL_DELL_SHELL_EFI; a SKIP line
# when absent), each of which looks a command up its own way.
# Without a DEBUG OVMF one Scenario 8 check -- that the protocols outlive
# netload -- SKIPs: it prints a `SKIP:` line and counts in neither total of
# the summary, so "N passed" is then one short of a DEBUG-OVMF run's.
# AXL_REQUIRE_DEBUG_OVMF=1 turns that SKIP into a FAIL.
#
# The modern-shell regression halves of both findings are already
# covered by test-sd-sibling-qemu.sh and test-ramdisk-map-qemu.sh (both
# pass on X64 + AARCH64); this script is the old-shell-only complement.
#
# LOCAL-ONLY: needs Shell106.efi, an x86 EFI Toolkit binary not in this
# repo (nor redistributable here). Point AXL_OLD_SHELL_EFI at a copy, or
# stage it at the default corpus path below; absent it, the test SKIPs.
# Shell106 is x86 only, so this runs X64 exclusively.
#
# Ratchet-exempt (end-to-end scenario, not a unit binary's assertion count).
#
# Usage: AXL_OLD_SHELL_EFI=/path/to/Shell106.efi \
#            ./test/integration/test-old-shell-qemu.sh [--arch X64]

source "$(dirname "$0")/common-test.sh"

export TEST_SKIP_RATCHET=1

while [[ $# -gt 0 ]]; do
    case "$1" in
        --arch) TEST_ARCH="$2"; shift 2 ;;
        *)      echo "Usage: $0 [--arch X64]"; exit 1 ;;
    esac
done

# Shell106 is an x86 binary — the old-shell path is only reachable on X64.
if [[ "$TEST_ARCH" != "X64" ]]; then
    echo "old-shell test: SKIP (Shell106 is x86 only; $TEST_ARCH not supported)"
    exit 0
fi

OLD_SHELL="${AXL_OLD_SHELL_EFI:-$HOME/work/dell/delldiags/local/legacy-corpus/EFI/Boot/Shell106.efi}"
if [[ ! -f "$OLD_SHELL" ]]; then
    echo "WARN: old EFI 1.x shell not found at '$OLD_SHELL'."
    echo "      Set AXL_OLD_SHELL_EFI to a Shell106.efi to run this test."
    echo "old-shell test: SKIP"
    exit 0
fi

RUN_QEMU="$PROJECT_DIR/scripts/run-qemu.sh"
NATIVE_DIR="$(test_build_dir)"

# Build the fixtures: the sibling-locate probe + driver, mkrd, the file-layer
# path-resolution selftest, the resident-driver file-read + setenv fixture,
# and the shell-module fixture the `which` scenarios drive.
"$PROJECT_DIR/scripts/axl-build.sh" ARCH=x64 \
    sd-sibling tools fs-path-selftest fs-read io-streams shell-status-selftest 2>&1 | tail -2

PROBE="$NATIVE_DIR/sd-sibling-probe.efi"
DRIVER_A="$NATIVE_DIR/sd-sibling-driver-a.efi"
MKRD="$NATIVE_DIR/tools/mkrd.efi"
FSSELF="$NATIVE_DIR/fs-path-selftest.efi"
FSREAD_PROBE="$NATIVE_DIR/fs-read-probe.efi"
FSREAD_DRIVER="$NATIVE_DIR/fs-read-driver.efi"
IOSTREAMS="$NATIVE_DIR/io-streams.efi"
WHICH="$NATIVE_DIR/tools/which.efi"
SLEEP="$NATIVE_DIR/tools/sleep.efi"
SHSTAT="$NATIVE_DIR/shell-status-selftest.efi"

if [[ ! -f "$PROBE" || ! -f "$DRIVER_A" || ! -f "$MKRD" || ! -f "$FSSELF" \
   || ! -f "$FSREAD_PROBE" || ! -f "$FSREAD_DRIVER" || ! -f "$IOSTREAMS" \
   || ! -f "$WHICH" || ! -f "$SLEEP" || ! -f "$SHSTAT" ]]; then
    echo "WARN: fixtures not built on this box; skipping."
    echo "old-shell test: SKIP"
    exit 0
fi

WORK=$(mktemp -d)
axl_trap_exit 'rm -rf "$WORK"'

# Fixture files the file-layer selftest resolves (fs0:\dof_in.txt,
# fs0:\sub\nested.txt — staged into place by --extra at boot).
printf 'HELLO\n'  > "$WORK/dof_in.txt"
printf 'NESTED\n' > "$WORK/nested.txt"

# Run run-qemu.sh against the old shell with a custom startup.nsh, capturing
# the serial log. $1 = nsh file, $2 = positional .efi, rest = extra args.
# NOTE: startup.nsh runs the old shell in "backward compatible mode", which
# behaves differently from an interactive prompt (see run_old_shell_interactive).
run_old_shell() {
    run_shell "$OLD_SHELL" "$@"
}

# run_old_shell under the Shell binary $1 instead.
run_shell() {
    local shell="$1" nsh="$2" positional="$3"; shift 3
    timeout 150 "$RUN_QEMU" --arch X64 --shell "$shell" --timeout 60 \
        --nsh "$nsh" "$@" "$positional" 2>&1
}

DRIVE="$TESTS_DIR/drive-serial.py"

# Drive the old shell INTERACTIVELY over a serial socket. In --background mode
# run-qemu does NOT append `reset -s`, so the shell drops to the real
# interactive prompt = its FULL mode, where `map -r` generates the device-path
# aliases that `map <name> fsN:` needs. This is the ONLY way to test the
# label-alias path — under a startup.nsh (backward-compatible mode) those
# aliases don't exist and the alias silently can't resolve. Leading
# `--extra SRC:DST` pairs stage additional files; then $1 = positional .efi,
# rest = commands to type. Echoes the ANSI-stripped transcript.
run_old_shell_interactive() {
    local extras=()
    while [[ "$1" == "--extra" ]]; do
        extras+=(--extra "$2"); shift 2
    done
    local positional="$1"; shift
    local sock="$WORK/serial.sock"
    local nsh="$WORK/interactive.nsh"
    rm -f "$sock"
    printf '@echo -off\necho AXL-INTERACTIVE-READY\n' > "$nsh"
    timeout 60 "$RUN_QEMU" --arch X64 --shell "$OLD_SHELL" --background \
        --serial-socket "$sock" --timeout 90 --nsh "$nsh" \
        "${extras[@]}" "$positional" \
        >/dev/null 2>&1
    # --ready "Shell>": wait for the interactive prompt before typing, so a
    # command can't land while the shell is still in startup.nsh (backward-
    # compat) mode — that race is what flaked the label-alias assertion.
    python3 "$DRIVE" --ready "Shell>" "$sock" "$@" 2>/dev/null \
        | sed 's/\x1b\[[0-9;]*[A-Za-z]//g'
    # Stop the background QEMU (matched by its serial-socket path). The `reset
    # -s` the caller sends usually exits it already; this is the backstop.
    local pid
    for pid in $(ps -eo pid,cmd | grep -E 'qemu-system|qemu-(x64|aa64)/' | grep -F "$sock" \
                 | grep -v grep | awk '{print $1}'); do
        kill "$pid" 2>/dev/null
    done
    rm -f "$sock"
}

# ---------------------------------------------------------------------------
# Scenario 1: shell-independent sibling-locate (Finding 1).
# ---------------------------------------------------------------------------
echo "=== old-shell sibling-locate (beside) ==="

cat > "$WORK/beside.nsh" <<'NSH'
fs0:
cd \
echo SIB_BEGIN
app\probe.efi beside
echo SIB_DONE_MARKER
reset -s
NSH

SIB_LOG=$(run_old_shell "$WORK/beside.nsh" "$PROBE" \
    --extra "$PROBE:app/probe.efi" \
    --extra "$DRIVER_A:app/sd-sibling-driver.efi")

echo "$SIB_LOG" | sed -n '/SIB_BEGIN/,/SIB_DONE_MARKER/p' | sed 's/^/  /'

if grep -q '^SDSIB:sibling=OK$' <<< "$SIB_LOG"; then
    test_host_pass "sibling-locate resolves with no EFI_SHELL_PROTOCOL"
else
    test_host_fail "sibling-locate resolves with no EFI_SHELL_PROTOCOL"
fi
if grep -q '^SDSIB:tag=A$' <<< "$SIB_LOG"; then
    test_host_pass "sibling driver A dispatched (tag=A)"
else
    test_host_fail "sibling driver A dispatched (tag=A)"
fi

# ---------------------------------------------------------------------------
# Scenario 2: mkrd exit-0 + create/connect + `map -r` usability (Finding 2).
# ---------------------------------------------------------------------------
echo "=== old-shell mkrd + map -r round-trip ==="

# fs0 is the boot volume. mkrd creates and connects the disk but does NOT map
# it: this shell has no programmatic SetMap, and a create has no business
# running the shell's `map -r`. That command probes every physical block device
# so any can report a media change (re-installing its BlockIo), and on THIS
# shell SHELL_ENVIRONMENT.Execute runs in-context, so a map rebuild lands on the
# real map list rather than a nested shell's throwaway one. mkrd names the
# manual step; the SCRIPT runs `map -r` when it is ready for it.
cat > "$WORK/mkrd.nsh" <<'NSH'
fs0:
echo MARK_CREATE
mkrd SCRATCH
echo MKRD_RC=[%lasterror%]
echo MARK_RERUN_UNMOUNTED
mkrd SCRATCH
echo MARK_AFTER_CREATE
map -r
echo MARK_AFTER_MAPR
mkrd -l
fs1:
echo axl-old-shell-proof > proof.txt
type proof.txt
fs0:
echo MARK_RERUN_MOUNTED
mkrd SCRATCH
echo MARK_DESTROY
mkrd -d SCRATCH
echo MARK_END
reset -s
NSH

MKRD_LOG=$(run_old_shell "$WORK/mkrd.nsh" "$MKRD")

echo "$MKRD_LOG" | grep -iE 'RAM disk created|MKRD_RC|map -r|VirtualDisk|proof.txt|axl-old-shell-proof' \
    | sed 's/^/  /'

if grep -q '^RAM disk created:$' <<< "$MKRD_LOG"; then
    test_host_pass "mkrd reports the disk created (no doomed SetMap)"
else
    test_host_fail "mkrd reports the disk created (no doomed SetMap)"
fi
# EFI_ABORTED shows as 8000000000000015; a clean create must leave 0.
if grep -q 'MKRD_RC=\[0\]' <<< "$MKRD_LOG"; then
    test_host_pass "mkrd exits 0 on a shell-less create (not EFI_ABORTED)"
else
    test_host_fail "mkrd exits 0 on a shell-less create (not EFI_ABORTED)"
fi
# The disk is usable once the SCRIPT has run `map -r` — create + connect worked,
# only the naming was left to the caller.
if grep -q '^axl-old-shell-proof$' <<< "$MKRD_LOG"; then
    test_host_pass "disk usable after the script's own 'map -r'"
else
    test_host_fail "disk usable after the script's own 'map -r'"
fi
# REGRESSION (this is what changed): mkrd must name the manual step and must NOT
# claim the disk is already mapped. mkrd used to drive the shell's `map -r`
# itself from inside create — in-context on this shell, so the map rebuild hit
# the real map list, and the probe let every physical block device report a
# media change. Both assertions fail against that old build.
CREATE_OUT=$(echo "$MKRD_LOG" | sed -n '/MARK_CREATE/,/MARK_RERUN_UNMOUNTED/p')
# The negative checks cover the re-run before `map -r` too.
CREATE_ALL=$(echo "$MKRD_LOG" | sed -n '/MARK_CREATE/,/MARK_AFTER_CREATE/p')
if grep -qiF "Run 'map -r' to mount the disk" <<< "$CREATE_OUT"; then
    test_host_pass "mkrd names the manual 'map -r' instead of running it"
else
    test_host_fail "mkrd names the manual 'map -r' instead of running it"
fi
if grep -qiE "no 'map -r' needed" <<< "$CREATE_ALL"; then
    test_host_fail "mkrd no longer claims 'no map -r needed' on this shell"
else
    test_host_pass "mkrd no longer claims 'no map -r needed' on this shell"
fi
# create must not run the shell's `map -r` at all, so its output can't contain
# the "Device mapping table" that this shell's in-context Execute prints. Scoped
# to the create region: the script's OWN `map -r` (after MARK_AFTER_CREATE)
# prints that table legitimately.
if grep -qiF 'Device mapping table' <<< "$CREATE_ALL"; then
    test_host_fail "create runs no 'map -r' (no 'Device mapping table' in its output)"
else
    test_host_pass "create runs no 'map -r' (no 'Device mapping table' in its output)"
fi
# mkrd -l reverse-looks-up the fsN via SHELL_ENVIRONMENT.GetMap (the disk is in
# the shell's map once the SCRIPT ran `map -r` above): lowercase 'fs1:' (the old
# shell's own casing), NOT '(unmapped)'. The modern shell shows uppercase 'FS<n>:', so the
# listing stays consistent with whichever shell is in use.
if grep -qE '^fs1:' <<< "$MKRD_LOG"; then
    test_host_pass "mkrd -l shows lowercase fs1: on the old shell (GetMap reverse-lookup)"
else
    test_host_fail "mkrd -l shows lowercase fs1: on the old shell (GetMap reverse-lookup)"
fi
# A re-run says whether it made the disk or found it, and asks for `map -r`
# only while the disk is not mounted. Before the script's `map -r` it still
# needs one; after it, GetMap's reverse lookup finds the fs1 the shell gave the
# disk, so mkrd reports it and asks for nothing -- another `map -r` would
# re-probe every block device for no reason.
RERUN_UNMOUNTED=$(echo "$MKRD_LOG" | sed -n '/MARK_RERUN_UNMOUNTED/,/MARK_AFTER_CREATE/p')
if grep -q '^RAM disk reused:$' <<< "$RERUN_UNMOUNTED" \
   && grep -qiF "Run 'map -r' to mount the disk" <<< "$RERUN_UNMOUNTED"; then
    test_host_pass "re-run before map -r: reused, still asks for map -r"
else
    test_host_fail "re-run before map -r: reused, still asks for map -r"
fi
RERUN_MOUNTED=$(echo "$MKRD_LOG" | sed -n '/MARK_RERUN_MOUNTED/,/MARK_DESTROY/p')
if grep -q '^RAM disk reused:$' <<< "$RERUN_MOUNTED" \
   && grep -qF 'mapping : fs1:' <<< "$RERUN_MOUNTED" \
   && ! grep -qiF "Run 'map -r'" <<< "$RERUN_MOUNTED"; then
    test_host_pass "re-run after map -r: reports fs1, asks for no map -r"
else
    test_host_fail "re-run after map -r: reports fs1, asks for no map -r"
fi
# This shell cannot remove a name, so -d leaves fs1 behind and says to run
# `map -r`. It has no `map -u` at all, so the advice must not mention one.
DESTROY_OUT=$(echo "$MKRD_LOG" | sed -n '/MARK_DESTROY/,/MARK_END/p')
if grep -qF "run 'map -r' to clear it" <<< "$DESTROY_OUT" \
   && ! grep -qF "map -u" <<< "$DESTROY_OUT"; then
    test_host_pass "-d on this shell names map -r and not map -u"
else
    test_host_fail "-d on this shell names map -r and not map -u"
fi

# ---------------------------------------------------------------------------
# Scenario 3: INTERACTIVE mode — the label alias. The old shell only generates
# the device-path aliases that `map <label> fsN:` needs at the interactive
# prompt, not under a startup.nsh, so this MUST be driven interactively (over
# the serial socket) or it would falsely report the alias as broken. This is
# the dual-mode guard: Scenario 2 pins backward-compatible mode, this pins
# interactive mode, so no old-shell behavior is validated in only one mode.
# ---------------------------------------------------------------------------
echo "=== old-shell mkrd label-alias (interactive) ==="

# mkrd no longer maps anything on this shell, so the alias is the USER's to make
# with the shell's own `map <label> fsN:` (which needs the device-path aliases
# only interactive mode generates). The round-trip writes through FOOBAR: and
# reads back through fs1: — it cannot pass by silently landing on fs0, and the
# assertion is anchored so the echoed keystrokes cannot satisfy it either.
#
# NOTE: this scenario was axl_volume_alias_to_fsn()'s only exercise in the repo.
# mkrd no longer calls it (the shell's own `map` command is typed here instead),
# so that published API is now untested — deliberately, not by oversight.
INT_LOG=$(run_old_shell_interactive "$MKRD" \
    "mkrd FOOBAR" "map -r" "map FOOBAR fs1:" "FOOBAR:" \
    "echo axl-alias-round-trip > p.txt" "type fs1:\\p.txt" "fs0:" \
    "mkrd -l" "mkrd -d FOOBAR" "mkrd -l" "reset -s")

grep -m10 -aiE "mapping :|alias FOOBAR|axl-alias-round-trip|No RAM disks|^fs1:|Run 'map -r'" \
    <<< "$INT_LOG" | sed 's/^/  /'

if grep -qiF "Run 'map -r' to mount the disk" <<< "$INT_LOG"; then
    test_host_pass "mkrd advises 'map -r' interactively too (never runs it)"
else
    test_host_fail "mkrd advises 'map -r' interactively too (never runs it)"
fi
INT_CREATE=$(echo "$INT_LOG" | sed -n '/mkrd FOOBAR/,/map -r/p')
if grep -q 'alias FOOBAR:' <<< "$INT_CREATE"; then
    test_host_fail "mkrd claims no label alias it did not set on this shell"
else
    test_host_pass "mkrd claims no label alias it did not set on this shell"
fi
# NO "a user's map name survives mkrd" PROBE HERE, and the measurement is why.
# The obvious probe is `map PRESRV fs0:` before `mkrd FOOBAR`, then ask for it
# back. Measured on this shell (Shell106, interactive), a CONTROL that asks for
# it back BEFORE mkrd runs at all already answers:
#
#     Shell> map PRESRV fs0:   ->  Device mapping table ... PRESRV :BlockDevice
#     Shell> map PRESRV:       ->  map: Cannot find required map name.
#
# So `map <name> fsN:` here leaves nothing a later `map <name>:` finds, and the
# probe never establishes a name for mkrd to lose: it measures the shell, not
# us. (That wording also differs from the modern shell's "Cannot find mapped
# device" — don't reuse that grep here.) A real detector on this shell would
# need another way to create a name that persists. The modern-shell side of the
# same question is contract-checked in test-ramdisk-map-qemu.sh.
# fs1:\p.txt is on the RAM disk: the write went through the user's FOOBAR: alias.
if grep -qE '^axl-alias-round-trip[[:space:]]*$' <<< "$INT_LOG"; then
    test_host_pass "user-made FOOBAR: alias round-trips (write FOOBAR:, read fs1:)"
else
    test_host_fail "user-made FOOBAR: alias round-trips (write FOOBAR:, read fs1:)"
fi
if grep -qE '^fs1:' <<< "$INT_LOG"; then
    test_host_pass "mkrd -l shows the disk's fsN after the user's map -r"
else
    test_host_fail "mkrd -l shows the disk's fsN after the user's map -r"
fi
# The user's `map FOOBAR fs1:` made the label an alias of this disk; -l shows
# it as one (with the colon) only when the name maps to this disk, which this
# shell answers through SHELL_ENVIRONMENT.GetMap.
if grep -qE '^fs1:[[:space:]]+FOOBAR:[[:space:]]' <<< "$INT_LOG"; then
    test_host_pass "mkrd -l shows the user-made FOOBAR: as this disk's alias"
else
    test_host_fail "mkrd -l shows the user-made FOOBAR: as this disk's alias"
fi
if grep -q 'No RAM disks found' <<< "$INT_LOG"; then
    test_host_pass "mkrd -d destroys the disk interactively (map cleaned)"
else
    test_host_fail "mkrd -d destroys the disk interactively (map cleaned)"
fi

# ---------------------------------------------------------------------------
# Scenario 4: file-layer path resolution (fsN:-qualified + cwd-relative). The
# old shell has no EFI_SHELL_PROTOCOL, so the backend resolves paths itself
# through SHELL_ENVIRONMENT (GetMap/CurDir) + EFI_FILE_PROTOCOL. The selftest
# runs the SAME battery the modern shell passes; here we assert every check
# passes (fail=0) plus a couple of critical relative-path lines by name.
#
# The selftest reports twice: a root-cwd battery (fs0:\) and a sub-cwd battery
# (fs0:\sub) that pins relative resolution to the current directory. Relative
# resolution rides on CurDir, whose value could in principle differ between
# backward-compatible (startup.nsh) and interactive mode — so this runs in
# BOTH modes (Scenario 4 = startup.nsh, Scenario 5 = interactive).
# ---------------------------------------------------------------------------
echo "=== old-shell file-layer path resolution (startup.nsh) ==="

cat > "$WORK/fspath.nsh" <<'NSH'
fs0:
cd \
echo FS_ROOT_BEGIN
fs-path-selftest.efi
cd \sub
fs0:\fs-path-selftest.efi sub
fs0:
echo FS_DONE_MARKER
reset -s
NSH

FS_LOG=$(run_old_shell "$WORK/fspath.nsh" "$FSSELF" \
    --extra "$WORK/dof_in.txt:dof_in.txt" \
    --extra "$WORK/nested.txt:sub/nested.txt")

echo "$FS_LOG" | grep -aE 'FSSELF:(results|info-rel|get-rel|set-contents=)' \
    | sed 's/^/  /'

# Two "results" footers: root battery then sub battery. Both must be clean.
if [[ $(echo "$FS_LOG" | grep -c 'FSSELF:results pass=36 fail=0') -eq 1 \
   && $(echo "$FS_LOG" | grep -c 'FSSELF:results pass=7 fail=0') -eq 1 ]]; then
    test_host_pass "file layer resolves all paths on the old shell (startup.nsh)"
else
    test_host_fail "file layer resolves all paths on the old shell (startup.nsh)"
fi
# Name the relative-resolution lines explicitly — they are the field symptom
# (Mark's `do -f<relative>` scripts) and the RW-probe (`set-contents`).
if grep -q '^FSSELF:info-rel=PASS' <<< "$FS_LOG"; then
    test_host_pass "cwd-relative stat resolves (startup.nsh)"
else
    test_host_fail "cwd-relative stat resolves (startup.nsh)"
fi
if grep -q '^FSSELF:set-contents=PASS' <<< "$FS_LOG"; then
    test_host_pass "writable-volume probe succeeds (startup.nsh; the RW: ro fix)"
else
    test_host_fail "writable-volume probe succeeds (startup.nsh; the RW: ro fix)"
fi

# ---------------------------------------------------------------------------
# Scenario 5: the CurDir-dependent (relative-path) half of the battery driven
# INTERACTIVELY, to prove relative resolution behaves the same in full mode as
# under a startup.nsh. Only the sub-cwd battery is mode-DEPENDENT (it rides on
# CurDir); the fsN:-qualified and root paths are mode-invariant and already
# pinned deterministically by Scenario 4. Running just the 7-check sub battery
# also keeps the interactive transcript short enough for drive-serial to
# capture in full (a 30-line burst can outrun its per-command drain window).
# ---------------------------------------------------------------------------
echo "=== old-shell file-layer path resolution (interactive) ==="

FS_INT_LOG=$(run_old_shell_interactive \
    --extra "$WORK/dof_in.txt:dof_in.txt" \
    --extra "$WORK/nested.txt:sub/nested.txt" \
    "$FSSELF" \
    "fs0:" "cd \\sub" "fs0:\\fs-path-selftest.efi sub" "fs0:" "reset -s")

echo "$FS_INT_LOG" | grep -aE 'FSSELF:(results|sub-cwdrel)' | sed 's/^/  /'

if grep -q '^FSSELF:results pass=7 fail=0' <<< "$FS_INT_LOG"; then
    test_host_pass "cwd-relative battery resolves interactively (full mode)"
else
    test_host_fail "cwd-relative battery resolves interactively (full mode)"
fi
if grep -q '^FSSELF:sub-cwdrel-get=PASS' <<< "$FS_INT_LOG"; then
    test_host_pass "cwd-relative read from a subdir cwd resolves (interactive)"
else
    test_host_fail "cwd-relative read from a subdir cwd resolves (interactive)"
fi

# ---------------------------------------------------------------------------
# Scenario 6: file READ + setenv from a RESIDENT DRIVER (no SHELL_INTERFACE on
# its LoadedImage). This is the `-f<file> var` consumer pattern (fopen ->
# text-wrap -> readline -> setenv) that a standalone selftest can't cover — the
# read runs in a driver context, and the setenv drives the old shell's `set`
# command through Execute (the old shell has no programmatic SetEnv). The
# launcher reads the same file standalone ("app") too, so read parity is
# checked in one run. `dof_in.txt` holds a spaced line to prove the quoted
# `set` carries the whole value.
# ---------------------------------------------------------------------------
echo "=== old-shell resident-driver file read + setenv ==="

printf 'HELLO_LINE one two\n' > "$WORK/dof_line.txt"

cat > "$WORK/fsread.nsh" <<'NSH'
fs0:
cd \
echo FSREAD_BEGIN
app\fs-read-probe.efi fs0:\dof_line.txt
echo FSREAD_SHELL_APP
set FSRVAR_app
echo FSREAD_SHELL_DRV
set FSRVAR_drv
echo FSREAD_DONE_MARKER
reset -s
NSH

FSREAD_LOG=$(run_old_shell "$WORK/fsread.nsh" "$FSREAD_PROBE" \
    --extra "$WORK/dof_line.txt:dof_line.txt" \
    --extra "$FSREAD_PROBE:app/fs-read-probe.efi" \
    --extra "$FSREAD_DRIVER:app/fs-read-driver.efi")

echo "$FSREAD_LOG" | grep -aE 'FSREAD:(app|drv)-(line|setenv|getenv)|FSRVAR_(app|drv)' \
    | sed 's/^/  /'

# 1. The driver read matches the standalone read (both the full spaced line).
if grep -q '^FSREAD:drv-line=\[HELLO_LINE one two\]$' <<< "$FSREAD_LOG"; then
    test_host_pass "resident driver reads the file stream (fopen+readline)"
else
    test_host_fail "resident driver reads the file stream (fopen+readline)"
fi
# 2. setenv from the driver succeeds (drives the shell's `set` via Execute with
#    a SHELL_INTERFACE-bearing parent handle — a driver's own handle is rejected).
if grep -q '^FSREAD:drv-setenv=OK$' <<< "$FSREAD_LOG"; then
    test_host_pass "resident driver setenv succeeds on the old shell"
else
    test_host_fail "resident driver setenv succeeds on the old shell"
fi
if grep -q '^FSREAD:drv-getenv=\[HELLO_LINE one two\]$' <<< "$FSREAD_LOG"; then
    test_host_pass "resident driver getenv reflects the value it just set"
else
    test_host_fail "resident driver getenv reflects the value it just set"
fi
# unset must DELETE the var (parity with the modern shell's empty-value SetEnv),
# driven via the old shell's `set -d`, not leave an empty var behind.
if grep -q '^FSREAD:drv-unset=gone$' <<< "$FSREAD_LOG"; then
    test_host_pass "resident driver unsetenv deletes the var (set -d)"
else
    test_host_fail "resident driver unsetenv deletes the var (set -d)"
fi
# Unsetting a var that is not set prints nothing (the old shell's `set -d`
# says "set: NAME not found") and succeeds, for the app and the driver alike.
for ctx in app drv; do
    if [[ "$(awk -v b="FSREAD:$ctx-unset-absent-begin" '
            $0 == b { getline; print; exit }' <<< "${FSREAD_LOG//$'\r'/}")" == "FSREAD:$ctx-unset-absent=OK" ]]; then
        test_host_pass "$ctx unsetenv of an unset var is silent and OK"
    else
        test_host_fail "$ctx unsetenv of an unset var is silent and OK"
    fi
done
# 3. The var the driver set is visible to the SHELL afterward (persisted past
#    the launcher's exit) — the whole point of `do -f<file> var`.
if grep -qE '^\* +FSRVAR_drv : HELLO_LINE one two' <<< "$FSREAD_LOG"; then
    test_host_pass "driver-set var persists into the shell (do -f<file> var)"
else
    test_host_fail "driver-set var persists into the shell (do -f<file> var)"
fi

# ---------------------------------------------------------------------------
# Scenario 7: stdout and stderr redirected apart. This shell publishes no
# EFI_SHELL_PARAMETERS_PROTOCOL, so AXL cannot ask which stream is the
# console; standard error keeps going to gST->StdErr, and `>` -- which
# swaps gST->ConOut for the file -- must never receive it.
# ---------------------------------------------------------------------------
echo "=== old-shell stdout/stderr redirect ==="

cat > "$WORK/redir.nsh" <<'NSH'
fs0:
cd \
echo OUT_ONLY_BEGIN
io-streams.efi text > o.txt
echo OUT_ONLY_END
echo TYPE_O_BEGIN
type o.txt
echo TYPE_O_END
echo BOTH_BEGIN
io-streams.efi text > o2.txt 2> e2.txt
echo BOTH_END
echo TYPE_E2_BEGIN
type e2.txt
echo TYPE_E2_END
reset -s
NSH

REDIR_LOG=$(run_old_shell "$WORK/redir.nsh" "$IOSTREAMS" | sed 's/\x1b\[[0-9;]*[A-Za-z]//g' | tr -d '\r')
ow() { sed -n "/^$1_BEGIN\$/,/^$1_END\$/p" <<< "$REDIR_LOG"; }
oc() { local w; w=$(ow "$1"); echo "$1{stdout=$(grep -c OUT:stdout <<< "$w" || true) stderr=$(grep -c ERR:stderr <<< "$w" || true) log=$(grep -c LOG:warn <<< "$w" || true)}"; }
got="$(oc OUT_ONLY) $(oc TYPE_O) $(oc BOTH) $(oc TYPE_E2)"
want="OUT_ONLY{stdout=0 stderr=1 log=1} TYPE_O{stdout=1 stderr=0 log=0} BOTH{stdout=0 stderr=0 log=0} TYPE_E2{stdout=0 stderr=1 log=1}"
echo "  $got"
if [[ "$got" == "$want" ]]; then
    test_host_pass "stderr stays out of a > file and is captured by 2> on the old shell"
else
    test_host_fail "stderr stays out of a > file and is captured by 2> on the old shell (want $want)"
fi

# ---------------------------------------------------------------------------
# Scenario 8: the old shell's `ifconfig` shows the address AXL brought up.
# This shell's ifconfig predates UEFI 2.4: it lists the handles carrying
# EFI_IP4_CONFIG_PROTOCOL and reads each one's EFI NIC IP4 config protocol,
# neither of which current firmware produces -- so before AXL published them
# it printed "Not configured." for a NIC netload had just leased. netload is
# an APPLICATION that exits before ifconfig runs, so the protocols must live
# in a resident image; `ifconfig -l` runs twice to read them again, and on a
# DEBUG OVMF (its pool is cleared on free) a use-after-free would print
# garbage or fault rather than repeat the block. WITHOUT a DEBUG OVMF that
# check proves nothing, so it SKIPs (a visible `SKIP:` line, counted in
# neither summary total) -- or FAILs under AXL_REQUIRE_DEBUG_OVMF=1.
# `ifconfig -s` is the read-only boundary: it is refused, and the address is
# unchanged afterwards.
# ---------------------------------------------------------------------------
echo "=== old-shell ifconfig after netload ==="

NETLOAD="$NATIVE_DIR/tools/netload.efi"
# The second read proves the protocols outlive netload only on a DEBUG OVMF,
# whose pool is cleared on free: on a stock one a use-after-free can read back
# the same bytes and pass. So without one that assertion is a visible SKIP,
# not a PASS -- and a FAIL under AXL_REQUIRE_DEBUG_OVMF=1, through the same
# debug_ovmf_unavailable every DEBUG-OVMF test uses (it exits, so it runs in
# a subshell here: 77 = skip, anything else = this run required one). The
# other assertions in this scenario do not depend on it and still run.
LEGACY_OVMF=()
LEGACY_UAF=checked
if find_debug_ovmf; then
    LEGACY_OVMF=(env OVMF_CODE="$DEBUG_OVMF_CODE" OVMF_VARS="$DEBUG_OVMF_VARS")
    echo "  (DEBUG OVMF: freed pool is cleared, so a use-after-free shows)"
else
    LEGACY_UAF_RC=0
    LEGACY_UAF_WHY=$(debug_ovmf_unavailable) || LEGACY_UAF_RC=$?
    if [[ $LEGACY_UAF_RC -eq 77 ]]; then
        LEGACY_UAF=skip
    else
        LEGACY_UAF=required
    fi
fi

cat > "$WORK/legacy.nsh" <<'NSH'
fs0:
netload.efi
echo LEGACY_READ1
ifconfig -l
echo LEGACY_READ2
ifconfig -l
echo LEGACY_SET
ifconfig -s eth0 static 10.0.2.99 255.255.255.0 10.0.2.2
echo LEGACY_READ3
ifconfig -l
echo LEGACY_END
reset -s
NSH

# A guest fault makes run-qemu exit non-zero; keep going so the assertions
# below say WHICH read broke instead of `set -e` ending the script silently.
LEGACY_RC=0
LEGACY_LOG=$(timeout 300 "${LEGACY_OVMF[@]}" "$RUN_QEMU" --arch X64 --shell "$OLD_SHELL" \
    --net --timeout 240 --nsh "$WORK/legacy.nsh" "$NETLOAD" 2>&1 \
    | sed 's/\x1b\[[0-9;]*[A-Za-z]//g' | tr -d '\r') || LEGACY_RC=$?
if [[ $LEGACY_RC -ne 0 ]]; then
    echo "  run-qemu exited $LEGACY_RC; the end of its log:"
    tail -25 <<< "$LEGACY_LOG" | sed 's/^/  q| /'
fi
# A window between two echoed markers, minus the markers and the echoed
# commands. Empty when the guest died before $2 (grep -v then exits 1, which
# must not end the script under pipefail: the assertions report it).
lw() { sed -n "/^$1\$/,/^$2\$/p" <<< "$LEGACY_LOG" | sed '1d;$d' | grep -v '^startup.nsh> ' || true; }

# What this shell prints for a NIC leased by QEMU's user-mode network: the
# address, mask and gateway SLIRP hands out, and the two routes IP4Config2
# builds from them (the subnet, then the default route).
LEGACY_WANT='eth0
  MAC        : 52-54-00-12-34-56
  Media State: Media present
  Source     : DHCP
  Perment    : TRUE

  IP address : 10.0.2.15
  Mask       : 255.255.255.0
  Gateway    : 10.0.2.2

  Routes (2 entries):
    Entry[0]
      Subnet : 10.0.2.0
      Netmask: 255.255.255.0
      Gateway: 0.0.0.0

    Entry[1]
      Subnet : 0.0.0.0
      Netmask: 0.0.0.0
      Gateway: 10.0.2.2
'
READ1=$(lw LEGACY_READ1 LEGACY_READ2)
READ2=$(lw LEGACY_READ2 LEGACY_SET)
SETOUT=$(lw LEGACY_SET LEGACY_READ3)
READ3=$(lw LEGACY_READ3 LEGACY_END)
echo "$READ1" | sed 's/^/  | /'

if [[ "$READ1" == "${LEGACY_WANT%$'\n'}" ]]; then
    test_host_pass "old ifconfig -l shows the address netload brought up"
else
    test_host_fail "old ifconfig -l shows the address netload brought up"
fi
LEGACY_OUTLIVE="a second old ifconfig -l reads the same (protocols outlive netload)"
if [[ "$LEGACY_UAF" == skip ]]; then
    echo "  SKIP: $LEGACY_OUTLIVE -- ${LEGACY_UAF_WHY#SKIP: }"
elif [[ "$LEGACY_UAF" == required ]]; then
    test_host_fail "$LEGACY_OUTLIVE -- ${LEGACY_UAF_WHY#FAIL: }"
elif [[ -n "$READ1" && "$READ2" == "$READ1" ]]; then
    test_host_pass "$LEGACY_OUTLIVE"
else
    test_host_fail "$LEGACY_OUTLIVE"
    echo "$READ2" | sed 's/^/  2| /'
fi
if [[ "$SETOUT" == "IfConfig: Failed to set the NIC configure parameters, Unsupported" ]]; then
    test_host_pass "old ifconfig -s is refused cleanly (read-only)"
else
    test_host_fail "old ifconfig -s is refused cleanly (read-only)"
    echo "$SETOUT" | sed 's/^/  s| /'
fi
if [[ -n "$READ1" && "$READ3" == "$READ1" ]]; then
    test_host_pass "the refused -s left the NIC's configuration alone"
else
    test_host_fail "the refused -s left the NIC's configuration alone"
fi

# ---------------------------------------------------------------------------
# Scenarios 9 and 10: `which` answers with the HOSTING shell's own lookup.
# One tree serves both shells; each line of it shadows another, and the two
# shells disagree on most of them (axl_shell_which in <axl/axl-shell.h>):
#   cw\a1.efi + cw\a1.nsh       1.x: .efi first in one directory; UEFI: .NSH
#   cw\a2.nsh + p1\a2.efi       1.x: the directory loop is outermost
#   p1\a3.efi + p2\a3.nsh       a name with a `\` searches its own directory
#   p1\sub\a7.efi               ... and never the path: 1.x runs no `sub\a7`
#   cw\a4 (bare) + p1\a4.efi    1.x and Dell never run a bare name
#   cw\a5.efi (no PE) + a5.nsh  1.x passes over an .efi with no PE header
#   cw\a6.efi\ (a directory)    never a match
#   cw\a9.efi.nsh               1.x tries a typed x.efi as x.efi.nsh
#   cw\x.txt + cw\x.txt.nsh     Dell skips a typed name not ending .efi/.nsh
# Each script echoes its own place and the bare cw\a4 is sleep.efi (every
# other .efi is which.efi), so the SHELL is then made to run the names too:
# what it ran is the ground truth `which` must agree with, not a reading of
# its source.
# ---------------------------------------------------------------------------
nsh_marker() {   # $1 = marker; prints the staged script's path
    printf '@echo RAN-%s\n' "$1" > "$WORK/$1.nsh"
    printf '%s' "$WORK/$1.nsh"
}
printf 'not a PE image\n' > "$WORK/notpe.txt"
WHICH_TREE=(
    --extra "$WHICH:wt/cw/a1.efi"      --extra "$(nsh_marker cw-a1):wt/cw/a1.nsh"
    --extra "$(nsh_marker cw-a2):wt/cw/a2.nsh" --extra "$WHICH:wt/p1/a2.efi"
    --extra "$WHICH:wt/p1/a3.efi"      --extra "$(nsh_marker p2-a3):wt/p2/a3.nsh"
    --extra "$SLEEP:wt/cw/a4"          --extra "$WHICH:wt/p1/a4.efi"
    --extra "$WORK/notpe.txt:wt/cw/a5.efi" --extra "$(nsh_marker cw-a5):wt/cw/a5.nsh"
    --extra "$WORK/notpe.txt:wt/cw/a6.efi/keep.txt" --extra "$WHICH:wt/p1/a6.efi"
    --extra "$(nsh_marker cw-a9-efi):wt/cw/a9.efi.nsh"
    --extra "$WHICH:wt/p1/sub/a7.efi"
    --extra "$WORK/notpe.txt:wt/cw/x.txt" --extra "$(nsh_marker cw-xtxt):wt/cw/x.txt.nsh"
    --extra "$SHSTAT:shstat.efi"
)
# The lines between two markers, without them, the DEBUG build's own
# leak-verdict log line, and an image's version (`which 5.1.0` -> `which`:
# the name says which image ran).
which_window() {
    sed -n "/^$2\$/,/^$3\$/p" <<< "$1" | sed '1d;$d' | grep -v ' \[INFO\] ' \
        | sed -E 's/^(which|sleep) [0-9].*$/\1/' || true
}
# A shell's log, ANSI and CRs stripped. $1 = shell, $2 = nsh.
which_boot() {
    run_shell "$1" "$2" "$WHICH" "${WHICH_TREE[@]}" \
        | sed 's/\x1b\[[0-9;]*[A-Za-z]//g' | tr -d '\r'
}
# Assert window $2..$3 of log $1 is exactly $4; $5 names the check.
which_expect() {
    local got
    got=$(which_window "$1" "$2" "$3")
    echo "$got" | sed "s/^/  $2| /"
    if [[ "$got" == "$4" ]]; then
        test_host_pass "$5"
    else
        test_host_fail "$5"
    fi
}

echo "=== old-shell which (the EFI 1.x lookup) ==="

cat > "$WORK/which.nsh" <<'NSH'
@echo -off
fs0:
cd \wt\cw
set -v path fs0:\wt\p1;fs0:\wt\p2
alias -v wa a2
echo W_FIRST
\which.efi a1 a2 a4 a5 a6 a9.efi a1.nsh fs0:a1 \wt\p2\a3 ver VER endfor exit reset wa WA dir fs0:
echo W_RC=[%lasterror%]
echo W_ALL
\which.efi -a a1 a2 a3 a4 a5 wa
echo W_MISS
\which.efi zz9: axlnope a9 x\ :a1 sub\a7 sub/a7
echo W_RAN
a1 --version
a2
a4 --version
a5
a6 --version
a9.efi
\wt\p2\a3
wa
sub\a7 --version
echo SUB_BACKSLASH=[%lasterror%]
sub/a7 --version
echo SUB_SLASH=[%lasterror%]
echo W_OOM
\shstat.efi which-oom a1 a5 wa fs0:a1 ver \wt\p2\a3
echo W_EXIT
alias -v axlq exit
\shstat.efi line axlq
echo W_END
reset -s
NSH

W1_LOG=$(which_boot "$OLD_SHELL" "$WORK/which.nsh")
W1_RC=$(grep -o '^W_RC=\[[^]]*\]' <<< "$W1_LOG" || true)
if [[ "$W1_RC" == 'W_RC=[0]' ]]; then
    test_host_pass "which on EFI 1.x exits 0 when every name is found"
else
    test_host_fail "which on EFI 1.x exits 0 when every name is found (got '$W1_RC')"
fi
which_expect "$W1_LOG" W_FIRST 'W_RC=.*' 'fs0:\wt\cw\a1.efi
fs0:\wt\cw\a2.nsh
fs0:\wt\p1\a4.efi
fs0:\wt\cw\a5.nsh
fs0:\wt\p1\a6.efi
fs0:\wt\cw\a9.efi.nsh
fs0:\wt\cw\a1.nsh
fs0:\wt\cw\a1.efi
fs0:\wt\p2\a3.nsh
ver: shell built-in
VER: shell built-in
endfor: shell built-in
exit: shell built-in
reset: shell built-in
wa: alias for "a2"
WA: alias for "a2"
dir: alias for "ls"
fs0: change of current filesystem' \
    "which on the 1.x shell names what that shell runs"
which_expect "$W1_LOG" W_ALL W_MISS 'fs0:\wt\cw\a1.efi
fs0:\wt\cw\a1.nsh
fs0:\wt\cw\a2.nsh
fs0:\wt\p1\a2.efi
fs0:\wt\p1\a3.efi
fs0:\wt\p2\a3.nsh
fs0:\wt\p1\a4.efi
fs0:\wt\cw\a5.nsh
wa: alias for "a2"' \
    "which -a on the 1.x shell lists the shadowed matches in its order"
which_expect "$W1_LOG" W_MISS W_RAN 'which: zz9:: not found
which: axlnope: not found
which: a9: not found
which: x\: not found
which: :a1: not found
which: sub\a7: not found
which: sub/a7: not found' \
    "which on the 1.x shell finds no bare name, unmapped drive or bad path"
# What the shell itself ran for the names above -- the first answer each time.
# `sub\a7` is not found; `sub/a7` is not run either: FAT refuses the `/`
# (Invalid Parameter), so no place on the path holds it.
which_expect "$W1_LOG" W_RAN W_OOM 'which
RAN-cw-a2
which
RAN-cw-a5
which
RAN-cw-a9-efi
RAN-p2-a3
RAN-cw-a2
'"'"'sub\a7'"'"' is not recognized as an internal or external command, operable program, or batch file
Error reported: Not Found
SUB_BACKSLASH=[800000000000000E]
Error reported: Invalid Parameter
Error reported: Invalid Parameter
SUB_SLASH=[8000000000000002]' \
    "the 1.x shell runs what which named for it"
which_expect "$W1_LOG" W_OOM W_EXIT 'WHICHOOM|a1|2|fs0:\wt\cw\a1.efi|OK
WHICHOOM|a5|1|fs0:\wt\cw\a5.nsh|OK
WHICHOOM|wa|1|a2|OK
WHICHOOM|fs0:a1|2|fs0:\wt\cw\a1.efi|OK
WHICHOOM|ver|1|(no value)|OK
WHICHOOM|\wt\p2\a3|1|fs0:\wt\p2\a3.nsh|OK' \
    "which on the 1.x shell: out of memory anywhere is AXL_NO_RESOURCES, never a wrong answer"
which_expect "$W1_LOG" W_EXIT W_END 'CASE|line|DENIED' \
    "axl_shell_execute_status refuses an alias for exit on the 1.x shell"

echo "=== Dell custom Shell which (ExecuteAnyFile off) ==="

# Dell's ShellPkg-built Shell (UEFI kind) from the same corpus. Local-only
# like Shell106; absent, this scenario SKIPs and counts in neither total.
DELL_SHELL="${AXL_DELL_SHELL_EFI:-$(dirname "$OLD_SHELL")/DellShel.efi}"
if [[ ! -f "$DELL_SHELL" ]]; then
    echo "  SKIP: Dell's Shell not found at '$DELL_SHELL' (set AXL_DELL_SHELL_EFI)"
else
    cat > "$WORK/which-dell.nsh" <<'NSH'
@echo -off
fs0:
cd \wt\cw
set -v path fs0:\wt\p1;fs0:\wt\p2
echo W_FIRST
\which.efi a4 x.txt a1.efi A1.EFI a1 DellConfig ver
echo W_RC=[%lasterror%]
echo W_ALL
\which.efi -a a4 x.txt a1 a2
echo W_RAN
a4 --version
x.txt
a1
a2
echo W_OOM
\shstat.efi which-oom a4 x.txt
echo W_END
reset -s
NSH
    W2_LOG=$(which_boot "$DELL_SHELL" "$WORK/which-dell.nsh")
    W2_RC=$(grep -o '^W_RC=\[[^]]*\]' <<< "$W2_LOG" || true)
    if [[ "$W2_RC" == 'W_RC=[0x0]' ]]; then
        test_host_pass "which on Dell's Shell exits 0 when every name is found"
    else
        test_host_fail "which on Dell's Shell exits 0 when every name is found (got '$W2_RC')"
    fi
    which_expect "$W2_LOG" W_FIRST 'W_RC=.*' 'fs0:\wt\p1\a4.efi
FS0:\wt\cw\x.txt.nsh
FS0:\wt\cw\a1.efi
FS0:\wt\cw\a1.efi
FS0:\wt\cw\a1.nsh
DellConfig: shell built-in
ver: shell built-in' \
        "which on Dell's Shell skips a name not ending .efi/.nsh"
    which_expect "$W2_LOG" W_ALL W_RAN 'fs0:\wt\p1\a4.efi
FS0:\wt\cw\x.txt.nsh
FS0:\wt\cw\a1.nsh
FS0:\wt\cw\a1.efi
FS0:\wt\cw\a2.nsh
fs0:\wt\p1\a2.efi' \
        "which -a on Dell's Shell lists no bare or non-.efi/.nsh name"
    which_expect "$W2_LOG" W_RAN W_OOM 'which
RAN-cw-xtxt
RAN-cw-a1
RAN-cw-a2' \
        "Dell's Shell runs what which named for it"
    which_expect "$W2_LOG" W_OOM W_END 'WHICHOOM|a4|1|fs0:\wt\p1\a4.efi|OK
WHICHOOM|x.txt|1|FS0:\wt\cw\x.txt.nsh|OK' \
        "which on Dell's Shell: out of memory anywhere is AXL_NO_RESOURCES, never a wrong answer"
fi

test_host_summary "old-shell test (X64)"
