#!/bin/bash
# test-meta: arch=none needs=python3 est=75 local-only=0 guest=none
# guest=none: harness test: run-qemu.sh's pooled mode and its booted
#   fallbacks, against a stub pool CLI and stub QEMU.
# test-run-qemu-pooled.sh -- scripts/run-qemu.sh's pooled mode (its header,
# "Pooled mode"; docs/AXL-Test-Guest-Pool-Design.md §6.9), host-only. Its
# --background run is test-run-qemu-pooled-bg.sh's; the two share the fake
# lease and stubs it describes (lib/run-qemu-pooled-lib.sh).
#
# A fake lease stands in for the pool: AXL_POOL_* as `axlpool lease` sets them,
# and AXL_POOL_CLI pointing at a stub of the axlpool command line whose
# `exec` runs the staged script's `echo` lines and "runs" every other line
# by printing it (with ANSI codes, as a console has) into the lease's serial
# log, and whose `restore` answers as told. A stub QEMU stands in for a boot.
# Pinned, exactly:
#   - a pooled app run: the guest restored first, ONE exec of the script
#     staged in a fresh directory of the share, the script's text, the output
#     a booted run prints (ANSI-stripped, from the sentinel), exit 0, the
#     TIMING line mode=pooled -- and nothing of either in the caller's output;
#   - --setvar, --extra (both forms) and pci-ids.json5 staged beside the app;
#     a second run gets a new directory, the first one's removed;
#   - --raw: the console from the run's start, sentinel included;
#   - a --nsh script: the boilerplate dropped, the rest run as written;
#   - every machine or script the pool cannot give BOOTS, saying why, one
#     line each into the timing log -- the decision table in the header;
#   - a pool failure boots the run: a refused restore (an older service), the
#     exec's 77, no sentinel on the console;
#   - a run cut off at --timeout (exec 124) exits 0 with what it printed, as
#     a booted run does;
#   - --hostfwd: each forward added after the restore and before the script
#     (HMP hostfwd_add net0 tcp:127.0.0.1:H-:G over `axlpool qmp`), an auto
#     port claimed and said on stderr as booted; QEMU's refusal FAILS the run
#     as booted (exit 1, the same report, the forwards already added dropped
#     by a restore); a pool failure after a forward restores again and boots
#     on the same port, said once; no forward without --net; what cannot be a
#     forward on a lease boots;
#   - the CPU check samples AXL_POOL_QEMU_PID for the run only (a spinning
#     "guest" fails it with exit 8; an idle one reports 0 with no warm-up).
#
# Host-only: no guest boots.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"
source "$SCRIPT_DIR/lib/run-qemu-pooled-lib.sh"

echo "=== a pooled app run ==="
rq a --setvar AXL_LOG_LEVEL=debug --extra "$WORK/data.txt" --extra "$WORK/data.txt:sub/d.txt" \
    --extra "$WORK/probe.efi:sub/t.efi" "$WORK/probe.efi" one two
same "exit 0" "$RC" 0
# A fresh lease's guest is clean (the pool grants it so) and nothing has
# used it -- its mark file (AXL_POOL_USED_MARK_FILE) absent: no restore
# before the run, and the run marks the guest used for whatever runs next.
same "a fresh lease: NO restore, ONE exec of the staged script on the console; the guest marked used" \
    "$(cat "$WORK/stub.log"; [[ -e "$WORK/guest-used.L1" ]] && echo marked)" \
'exec --timeout 20 --console -- fs1:\lease-1\rq-1\run-qemu.nsh
marked'
# The path a boot's Shell has is its disk's root (FS0:\efi\tools\;
# FS0:\efi\boot\;FS0:\), so a bare `tool` finds tool.efi there: the run's
# own directory stands in for it.
same "the script: the volume, directory and path, the --setvar, the sentinel, the app" \
    "$(cat "$WORK/script.nsh" 2>/dev/null)" \
'@echo -off
fs1:
cd \lease-1\rq-1
set -v path fs1:\lease-1\rq-1\efi\tools\;fs1:\lease-1\rq-1\efi\boot\;fs1:\lease-1\rq-1\
set AXL_LOG_LEVEL debug
if not exist fs1:\lease-1\rq-1\probe.efi then
  echo AXL-POOL-NO-APP
endif
echo ___AXL_APP_OUTPUT_BEGIN___
probe.efi one two
@cd .'
same "the output a booted run prints: from the sentinel, ANSI-stripped" "$(cat "$WORK/a.out")" \
'RAN: probe.efi one two'
# The Shell finds a bare `tool` as tool.EFI -- the extension upper case --
# which FAT matches and the case-sensitive share does not: every staged .efi
# is reachable by that name too (a hard link), as on the boot disk.
same "staged beside the app: the --extra files (both forms), pci-ids.json5, each .efi as .EFI too" \
    "$(cd "$WORK/lease/rq-1" && find . -type f | LC_ALL=C sort)" \
'./data.txt
./pci-ids.json5
./probe.EFI
./probe.efi
./run-qemu.nsh
./sub/d.txt
./sub/t.EFI
./sub/t.efi'
same "the TIMING line says mode=pooled, restore=- (none was needed)" "$(timing a)" \
'TIMING: run-qemu mode=pooled guest=S boot=- restore=- rc=0'

echo "=== a second run: a fresh directory, the first removed ==="
rq b "$WORK/probe.efi"
same "rq-2 staged, rq-1 gone; restored again" \
    "$(ls "$WORK/lease"; cat "$WORK/stub.log")" \
'rq-2
restore
exec --timeout 20 --console -- fs1:\lease-1\rq-2\run-qemu.nsh'

echo "=== a fresh lease something else already used: restored first ==="
# `axlpool exec`/`type`/`console`/`qmp` and an earlier run each set the mark
# file; the guest is then not as the pool granted it, so the run restores it.
# Each case below has its own share and mark (the main lease's rq-<n>
# numbering is unchanged); rq_with VAR=VALUE... NAME ARGS: rq in a subshell
# with those variables, its exit in RC.
rq_with() {
    local -a vars=()
    while [[ "${1:-}" == *=* ]]; do vars+=("$1"); shift; done
    (( ${#vars[@]} > 0 && $# >= 2 )) || { echo "rq_with: VAR=VALUE... NAME ARGS" >&2; exit 2; }
    RC=$(export "${vars[@]}"; [[ "${UNSET_MARK:-0}" == 1 ]] && unset AXL_POOL_USED_MARK_FILE
         rq "$@"; echo "$RC")
}
mkdir -p "$WORK/lease-used" "$WORK/m-used" && : > "$WORK/m-used/guest-used.L1"
rq_with AXL_POOL_HOST_DIR="$WORK/lease-used" AXL_POOL_USED_MARK_FILE="$WORK/m-used/guest-used.L1" \
    used "$WORK/probe.efi"
same "marked used: restored, then exec; TIMING restore=S" \
    "$RC|$(cat "$WORK/stub.log")|$(timing used)" \
"0|restore
exec --timeout 20 --console -- fs1:\lease-1\rq-1\run-qemu.nsh|TIMING: run-qemu mode=pooled guest=S boot=- restore=S rc=0"

echo "=== a mark taken aside by a restore in progress: used, restored first ==="
mkdir -p "$WORK/lease-aside" "$WORK/m-aside" && : > "$WORK/m-aside/guest-used.L1.restoring"
rq_with AXL_POOL_HOST_DIR="$WORK/lease-aside" AXL_POOL_USED_MARK_FILE="$WORK/m-aside/guest-used.L1" \
    aside "$WORK/probe.efi"
same "a mark set aside (.restoring): restored, then exec" "$RC|$(head -1 "$WORK/stub.log")" "0|restore"

echo "=== a lease with no mark of its own: restored first, every time ==="
# Another lease client: no AXL_POOL_USED_MARK_FILE at all, or one inherited
# from an OUTER lease (its name is not guest-used.<this lease>). Whether the
# guest was used cannot be known, so every run restores, as before the mark
# existed -- and the outer lease's mark is not touched.
mkdir -p "$WORK/lease-nomark" "$WORK/lease-outer" "$WORK/m-outer"
UNSET_MARK=1 rq_with AXL_POOL_HOST_DIR="$WORK/lease-nomark" nomark "$WORK/probe.efi"
same "no mark file named: restored, then exec; TIMING restore=S" \
    "$RC|$(cat "$WORK/stub.log")|$(timing nomark)" \
"0|restore
exec --timeout 20 --console -- fs1:\lease-1\rq-1\run-qemu.nsh|TIMING: run-qemu mode=pooled guest=S boot=- restore=S rc=0"
rq_with AXL_POOL_HOST_DIR="$WORK/lease-outer" AXL_POOL_USED_MARK_FILE="$WORK/m-outer/guest-used.L9" \
    outer "$WORK/probe.efi"
same "an outer lease's mark (guest-used.L9 in lease L1): restored, and that mark left unset" \
    "$RC|$(head -1 "$WORK/stub.log")|$(ls -A "$WORK/m-outer")" "0|restore|"

echo "=== --raw ==="
rq raw --raw "$WORK/probe.efi"
same "--raw: the console from the run's start, sentinel included" "$(cat "$WORK/raw.out")" \
'___AXL_APP_OUTPUT_BEGIN___
RAN: probe.efi'

echo "=== a --nsh script ==="
printf '@echo -off\r\nfs0:\r\ncd \\\r\necho one\r\nprobe.efi x\r\n\r\nreset -s\r\n' > "$WORK/boiler.nsh"
rq n --nsh "$WORK/boiler.nsh" "$WORK/probe.efi"
same "the boilerplate dropped, the rest as written, the app staged beside it" \
    "$(cat "$WORK/script.nsh" 2>/dev/null; LC_ALL=C ls "$WORK/lease/rq-4")" \
'@echo -off
fs1:
cd \lease-1\rq-4
set -v path fs1:\lease-1\rq-4\efi\tools\;fs1:\lease-1\rq-4\efi\boot\;fs1:\lease-1\rq-4\
if not exist fs1:\lease-1\rq-4\probe.efi then
  echo AXL-POOL-NO-APP
endif
echo ___AXL_APP_OUTPUT_BEGIN___
echo one
probe.efi x

@cd .
pci-ids.json5
probe.EFI
probe.efi
run-qemu.nsh'
same "...and its output" "$(cat "$WORK/n.out")" \
'one
RAN: probe.efi x'
same "...pooled" "$(timing n)" 'TIMING: run-qemu mode=pooled guest=S boot=- restore=S rc=0'
# Without `fs0:` a boot's startup.nsh has no current directory on its disk (a
# relative name finds nothing), so the run does not enter its own either --
# the Shell stays where the clean guest left it; only the path finds the app.
printf '@echo -off\necho two\n' > "$WORK/nofs0.nsh"
rq n2 --nsh "$WORK/nofs0.nsh" "$WORK/probe.efi"
same "a --nsh without fs0: the run's directory on the path, not entered" \
    "$(cat "$WORK/script.nsh" 2>/dev/null)" \
'@echo -off
set -v path fs1:\lease-1\rq-5\efi\tools\;fs1:\lease-1\rq-5\efi\boot\;fs1:\lease-1\rq-5\
if not exist fs1:\lease-1\rq-5\probe.efi then
  echo AXL-POOL-NO-APP
endif
echo ___AXL_APP_OUTPUT_BEGIN___
echo two
@cd .'

echo "=== what boots, and says why ==="
# A machine is compared with the lease's class (AXL_POOL_CLASS_ARGS, parsed
# by run-qemu.sh's own option loop): the first fact that differs is said.
booted gpu "the machine is not the plain class's: the run has gpu=true, the class gpu=false" \
    --gpu "$WORK/probe.efi"
booted qarg "the machine is not the plain class's: the run has qemu-arg=-no-hpet, the class nothing" \
    --qemu-arg -no-hpet "$WORK/probe.efi"
booted cpu "the machine is not the plain class's: the run has cpu=qemu64, the class cpu=" \
    --cpu qemu64 "$WORK/probe.efi"
booted mem "the machine is not the plain class's: the run has mem=768M, the class mem=512M" \
    --mem 768M "$WORK/probe.efi"
booted bridges "the machine is not the plain class's: the run has bridges=true, the class bridges=false" \
    --bridges "$WORK/probe.efi"
booted std "the machine is not the plain class's: the run has bridges=true, the class bridges=false" \
    --bridges --net --nic-model e1000 "$WORK/probe.efi"
booted nic "the machine is not the plain class's: the run has nic=e1000, the class nic=virtio-net-pci" \
    --net --nic-model e1000 "$WORK/probe.efi"
booted mac "the machine is not the plain class's: the run has mac=52:54:00:12:34:99, the class mac=" \
    --mac 52:54:00:12:34:99 "$WORK/probe.efi"
# A run inside a lease with no class options to compare (a wrapper that does
# not export them) cannot be judged: it boots.
unset AXL_POOL_CLASS_ARGS
booted noargs "the lease names no machine (no AXL_POOL_CLASS_ARGS)" "$WORK/probe.efi"
export AXL_POOL_CLASS_ARGS=
booted arch "--arch AARCH64; the lease is X64" --arch AARCH64 "$WORK/probe.efi"
AXL_RUN_QEMU_POOL=0 booted optout "AXL_RUN_QEMU_POOL=0" "$WORK/probe.efi"
# common-test.sh's pooled background run is live: its server is on the guest,
# and the restore would end it.
AXL_POOL_BG_LIVE=1 booted bglive "the test's own background run holds the leased guest" "$WORK/probe.efi"
# A CHILD of the run that runs the run's EXIT trap removes nothing: the temp
# dir is its owner's. bash does run it there: a signal that reaches a child
# it has just forked, before the child has reset the traps it inherited, runs
# the PARENT's EXIT trap in the child. The booted run TERMs its phase watcher
# as the guest ends -- at once, for this test's stub QEMU -- so under load
# (CI, 2026-11-15, load 30-46) the watcher removed TMPDIR under the run: "No
# such file" for clean.log and serial.log, exit 1 (a bpftrace caught the
# `rm` as the watcher's child). The seam (sourced through BASH_ENV, so
# run-qemu.sh carries no hook) stands in for the signal: a child forked as
# the guest's timing watcher starts evals the inherited trap, every time.
cat > "$WORK/child-trap-seam.sh" <<'SEAM'
printf() {
    if [[ $BASHPID == "$$" && " ${FUNCNAME[*]} " == *" _rq_tm_watch "* && ! -e "$SEAM_MARK" ]]; then
        ( t=$(axl_exit_trap_cmd); builtin printf '%s\n' "$t" > "$SEAM_MARK"; eval "$t" )
    fi
    builtin printf "$@"
}
SEAM
BASH_ENV="$WORK/child-trap-seam.sh" SEAM_MARK="$WORK/child-trap.mark" \
    booted childtrap "the machine is not the plain class's: the run has gpu=true, the class gpu=false" \
    --gpu "$WORK/probe.efi"
# The control: the child ran the run's own cleanup, so a removal had its chance.
same "...a child ran the run's EXIT trap, its temp dir removal in it (the control)" \
    "$(grep -c 'rm -rf "\$TMPDIR"' "$WORK/child-trap.mark" 2>/dev/null)" 1
printf 'echo hi\n' > "$WORK/noecho.nsh"
booted noecho "its --nsh does not start with @echo -off (a boot echoes each command)" \
    --nsh "$WORK/noecho.nsh" "$WORK/probe.efi"
printf '@echo -off\necho hi\nreset\n' > "$WORK/reset.nsh"
booted reset "its --nsh runs reset (line 3)" --nsh "$WORK/reset.nsh" "$WORK/probe.efi"
printf '@echo -off\nif x == y then\n  exit 1\nendif\n' > "$WORK/exit.nsh"
booted exit "its --nsh runs exit (line 3)" --nsh "$WORK/exit.nsh" "$WORK/probe.efi"
printf '@echo -off\nfs0:\ncd \\\nFS0:\\probe.efi\n' > "$WORK/fs0.nsh"
booted fs0 "its --nsh names fs0: (line 4)" --nsh "$WORK/fs0.nsh" "$WORK/probe.efi"
# --net alone IS the plain machine (the class's NIC is run-qemu.sh's default).
rq net --net "$WORK/probe.efi"
same "--net alone: pooled on the plain class" "$RC|$(cat "$WORK/net.out")|$(timing net)" \
'0|RAN: probe.efi|TIMING: run-qemu mode=pooled guest=S boot=- restore=S rc=0'

echo "=== a one-off class: the run's machine IS the class's ==="
# pooled NAME ARGS...: the run pooled -- restored, executed, mode=pooled.
pooled() {
    local name="$1"
    shift
    rq "$name" "$@"
    same "pooled on the $AXL_POOL_CLASS class: $name" \
        "$RC|$(cat "$WORK/$name.out")|$(sed -n 1p "$WORK/stub.log")|$(timing "$name")" \
        '0|RAN: probe.efi|restore|TIMING: run-qemu mode=pooled guest=S boot=- restore=S rc=0'
}
SMP4=$'--qemu-arg\n-smp\n--qemu-arg\n4'
AXL_POOL_CLASS=smp4 AXL_POOL_CLASS_ARGS="$SMP4" pooled smp4 --qemu-arg -smp --qemu-arg 4 "$WORK/probe.efi"
# Controls: one word different, the words reordered, the option missing.
AXL_POOL_CLASS=smp4 AXL_POOL_CLASS_ARGS="$SMP4" booted smp2 \
    "the machine is not the smp4 class's: the run has qemu-arg=2, the class qemu-arg=4" \
    --qemu-arg -smp --qemu-arg 2 "$WORK/probe.efi"
AXL_POOL_CLASS=smp4 AXL_POOL_CLASS_ARGS="$SMP4" booted smpord \
    "the machine is not the smp4 class's: the run has qemu-arg=4, the class qemu-arg=-smp" \
    --qemu-arg 4 --qemu-arg -smp "$WORK/probe.efi"
AXL_POOL_CLASS=smp4 AXL_POOL_CLASS_ARGS="$SMP4" booted smpnone \
    "the machine is not the smp4 class's: the run has nothing, the class qemu-arg=-smp" \
    "$WORK/probe.efi"
AXL_POOL_CLASS=gpu AXL_POOL_CLASS_ARGS=--gpu pooled gpuc --gpu "$WORK/probe.efi"
AXL_POOL_CLASS=cpu AXL_POOL_CLASS_ARGS=$'--cpu\nHaswell' pooled cpuc --cpu Haswell "$WORK/probe.efi"
# A class extending standard: --bridges and X64's NIC. A run with --bridges
# names its NIC (no NIC there is another machine); --nic-model alone implies
# --net, as booted.
STD=$'--bridges\n--nic-model\ne1000'
AXL_POOL_CLASS=std AXL_POOL_CLASS_ARGS="$STD" pooled std1 --bridges --net --nic-model e1000 "$WORK/probe.efi"
AXL_POOL_CLASS=std AXL_POOL_CLASS_ARGS="$STD" pooled std2 --bridges --nic-model e1000 "$WORK/probe.efi"
AXL_POOL_CLASS=std AXL_POOL_CLASS_ARGS="$STD" booted stdnonic \
    "the machine is not the std class's: the run has nic=none, the class nic=e1000" \
    --bridges "$WORK/probe.efi"
AXL_POOL_CLASS=bad AXL_POOL_CLASS_ARGS=--mem booted badargs \
    "run-qemu.sh could not read the bad class's options" "$WORK/probe.efi"
# NIC_NO_ROM in the environment shapes a booted run's NIC: it is the run's
# machine, never inherited by the class's parse.
NIC_NO_ROM=true booted envrom \
    "the machine is not the plain class's: the run has nic-no-rom=true, the class nic-no-rom=false" \
    "$WORK/probe.efi"
GFW="tcp:10.0.2.100:9997-cmd:sh -c 'cat > /dev/null'"
AXL_POOL_CLASS=fwd AXL_POOL_CLASS_ARGS=$'--guestfwd\n'"$GFW" pooled gfw --guestfwd "$GFW" "$WORK/probe.efi"
# A firmware other than the class's is another machine (OVMF_CODE naming no
# build the pool knows reads as custom:<path>).
OVMF_CODE=/nowhere/CODE.fd booted ofw \
    "the machine is not the plain class's: the run has firmware=custom:/nowhere/CODE.fd:default, the class firmware=default" \
    "$WORK/probe.efi"
# ...and so is a VARS of its own beside the default CODE.
OVMF_VARS=/nowhere/VARS.fd booted ovars \
    "the machine is not the plain class's: the run has firmware=custom:default:/nowhere/VARS.fd, the class firmware=default" \
    "$WORK/probe.efi"
# --debugcon FILE on a lease: this run's part of the guest's DEBUG output --
# not the boot's lines already in the log (the Loading driver line above).
AXL_POOL_CLASS=gpu AXL_POOL_CLASS_ARGS=--gpu STUB_FWDEBUG="DCON-RUN" rq dcon \
    --gpu --debugcon "$WORK/d.log" "$WORK/probe.efi"
same "--debugcon pools: the file holds this run's DEBUG output, exactly" \
    "$RC|$(sed -n 1p "$WORK/stub.log")|$(tr -d '\r' < "$WORK/d.log" 2>/dev/null)" "0|restore|DCON-RUN"
# Input on its own is a booted mode; keys on a class whose agent ticks at
# 1 ms are lost, so they boot too.
AXL_POOL_CLASS=gpu AXL_POOL_CLASS_ARGS=--gpu booted keysonly \
    "--sendkey/--sendmouse/--holdkey without --screenshot: not done on a pooled guest" \
    --gpu --sendkey a "$WORK/probe.efi"
# (Only the reason and the absence of any pool call are compared: the capture
# is not the subject. Each --screenshot case below types once the app says
# it is up and settles 0 ms -- options that change nothing of the decision
# (the "neither" list below) -- against a stub that answers the monitor: at
# a fixed wait (SHOT_WAIT=1, its 3 s floor), the monitor retries and the
# 1.5 s settle, a booted one took ~10 s.)
GATED=(--sendkey-after APP-READY --sendkey-settle 0)
AXL_POOL_CLASS=gpu AXL_POOL_CLASS_ARGS=--gpu STUB_APP_ECHO=APP-READY rq keyslat "${GATED[@]}" --screenshot "$WORK/k.ppm" --sendkey a "$WORK/probe.efi"
same "boots: keys on a class whose agent ticks at 1 ms" \
    "$(cat "$WORK/stub.log")|$(grep -c '^run-qemu: booted inside a gpu lease: --sendkey/--holdkey on a class whose agent_latency is always, not firmware: not done on a pooled guest$' "$WORK/keyslat.timing")" \
    "|1"
# A held key needs the USB keyboard (UsbKbDxe's repeat; PS/2 has none), which
# run-qemu.sh adds: a machine fact, so a class without one does not take it.
AXL_POOL_CLASS=gpu AXL_POOL_CLASS_ARGS=--gpu AXL_POOL_AGENT_LATENCY=firmware STUB_APP_ECHO=APP-READY rq holdnokbd "${GATED[@]}" \
    --screenshot "$WORK/h.ppm" --holdkey a:100 "$WORK/probe.efi"
same "boots: a held key on a class without the USB keyboard" \
    "$(cat "$WORK/stub.log")|$(grep -c "^run-qemu: booted inside a gpu lease: the machine is not the gpu class's: the run has usb-keyboard=true, the class usb-keyboard=false\$" "$WORK/holdnokbd.timing")" \
    "|1"
# A headless --sendmouse adds the virtio tablet its events need: a machine fact.
AXL_POOL_CLASS=gpu AXL_POOL_CLASS_ARGS=--gpu AXL_POOL_AGENT_LATENCY=firmware STUB_APP_ECHO=APP-READY rq mousenotab "${GATED[@]}" \
    --screenshot "$WORK/m.ppm" --sendmouse 0.5,0.5 "$WORK/probe.efi"
same "boots: a mouse on a class without the tablet" \
    "$(cat "$WORK/stub.log")|$(grep -c "^run-qemu: booted inside a gpu lease: the machine is not the gpu class's: the run has tablet=true, the class tablet=false\$" "$WORK/mousenotab.timing")" \
    "|1"
# --no-ps2 (X64: no i8042, whose keyboard driver polls it 250 times a second
# on an idle guest): a run that does not type takes a class with or without
# it; one that asks for --no-ps2 takes only a class without it; one that types
# on PS/2 (X64 --sendkey, no USB keyboard) refuses a class without it.
AXL_POOL_CLASS=plain AXL_POOL_CLASS_ARGS=--no-ps2 rq ps2any "$WORK/probe.efi"
same "pools: a run that does not type, on a class with no PS/2" \
    "$RC|$(sed -n 1p "$WORK/stub.log")" "0|restore"
AXL_POOL_CLASS=plain AXL_POOL_CLASS_ARGS= booted ps2off \
    "the machine is not the plain class's: the run has ps2=off, the class ps2=any" \
    --no-ps2 "$WORK/probe.efi"
AXL_POOL_CLASS=gpu AXL_POOL_CLASS_ARGS=$'--gpu\n--no-ps2' AXL_POOL_AGENT_LATENCY=firmware STUB_APP_ECHO=APP-READY rq ps2keys "${GATED[@]}" \
    --screenshot "$WORK/p.ppm" --sendkey a "$WORK/probe.efi"
same "boots: keys typed on PS/2, on a class with no PS/2" \
    "$(cat "$WORK/stub.log")|$(grep -c "^run-qemu: booted inside a gpu lease: the machine is not the gpu class's: the run has ps2=needed, the class ps2=off\$" "$WORK/ps2keys.timing")" \
    "|1"
AXL_POOL_CLASS=gpu AXL_POOL_CLASS_ARGS=$'--gpu\n--no-ps2\n--usb-keyboard' AXL_POOL_AGENT_LATENCY=firmware \
    STUB_APP_ECHO=APP-READY rq ps2usb "${GATED[@]}" --screenshot "$WORK/u.ppm" --usb-keyboard --no-ps2 --sendkey a "$WORK/probe.efi"
same "pools: keys on the USB keyboard of a class with no PS/2" \
    "$RC|$(sed -n 1p "$WORK/stub.log")" "0|restore"
# Keys with no keyboard to take them are refused, not lost.
env -u AXL_POOL_CLASS_ARGS "${RQ[@]}" --no-ps2 --screenshot "$WORK/n.ppm" --sendkey a "$WORK/probe.efi" \
    > "$WORK/ps2none.out" 2>&1
same "--no-ps2 --sendkey with no USB keyboard: refused, its words" \
    "$?|$(grep -c '^ERROR: --sendkey with --no-ps2 types on no keyboard: add --usb-keyboard$' "$WORK/ps2none.out")" \
    "1|1"
# The machine itself: X64 merges i8042=off into -machine; AARCH64's virt has
# no i8042, so the option changes nothing there.
dry() { env -u AXL_POOL_CLASS_ARGS QEMU_DRYRUN=1 "${RQ[@]}" "$@" "$WORK/probe.efi" 2>/dev/null \
            | sed -n 's/^QEMU_DRYRUN: //p' | tr '\n' ' '; }
same "--no-ps2 on X64: -machine i8042=off; without it, none" \
    "$(dry --no-ps2 | grep -c -- '-machine i8042=off ')|$(dry | grep -c 'i8042')" "1|0"
same "--no-ps2 on AARCH64: no i8042 option at all" \
    "$(dry --arch AARCH64 --no-ps2 | grep -c 'i8042')" "0"

# --screenshot on a lease: gated on the console past the run's start, keys as
# QMP send-key (an HMP token's parts as qcodes, a hex part as a number), the
# capture by QMP screendump, written where the caller asked.
rm -f "$WORK/s.ppm"
AXL_POOL_CLASS=gpu AXL_POOL_CLASS_ARGS=--gpu AXL_POOL_AGENT_LATENCY=firmware STUB_APP_ECHO=APP-READY \
    rq shot --screenshot "$WORK/s.ppm" --sendkey-after APP-READY --sendkey-settle 0 \
    --sendkey "ctrl-alt-0x1c a" "$WORK/probe.efi"
same "--screenshot pools: the keys and the capture over QMP, in order" \
    "$RC|$(grep '^qmp ' "$WORK/stub.log" | sed -E 's#"filename":"[^"]*/screenshot.ppm"#"filename":"F"#')" \
'0|qmp '"$WORK"'/qmp.sock send-key {"keys":[{"type":"qcode","data":"ctrl"},{"type":"qcode","data":"alt"},{"type":"number","data":28}]}
qmp '"$WORK"'/qmp.sock send-key {"keys":[{"type":"qcode","data":"a"}]}
qmp '"$WORK"'/qmp.sock screendump {"filename":"F"}'
same "...the gate reports as a booted run's does (one shared helper)" \
    "$(grep -cE '^\[run-qemu\] --sendkey-after: guest ready after [0-9]+\.[0-9]{2}s \([0-9]+ ticks\)$' "$WORK/shot.out")" "1"
same "...and the capture is the caller's file, said as a boot says it" \
    "$(od -An -tx1 "$WORK/s.ppm" 2>/dev/null | tr -d ' \n')|$(grep -c '^Screenshot saved: ' "$WORK/shot.out")" \
    "50360a3120310a3235350a010203|1"

# A dry run never pools: it prints the command and launches nothing.
QEMU_DRYRUN=1 rq dry "$WORK/probe.efi"
same "QEMU_DRYRUN: no axlpool call" "$(cat "$WORK/stub.log")" ""

echo "=== a pool failure boots the run ==="
STUB_RESTORE_RC=1 rq norestore "$WORK/probe.efi"
same "a refused restore (an older service): booted, said, nothing executed" \
    "$RC|$(out norestore)|$(cat "$WORK/stub.log")|$(timing norestore)" \
"0|BOOTED|restore|run-qemu: booted inside a plain lease: the pool could not restore the guest (exit 1: axlpool restore: unknown-op: no op 'restore')
TIMING: run-qemu mode=fg guest=S boot=B rc=0"
STUB_EXEC_RC=77 rq miss77 "$WORK/probe.efi"
same "exec 77: booted, said" "$RC|$(out miss77)|$(timing miss77)" \
"0|BOOTED|run-qemu: booted inside a plain lease: the agent could not run the script (exit 77: axlpool exec: outcome not-run)
TIMING: run-qemu mode=fg guest=S boot=B rc=0"
# The run's `@cd .` hides the status a share that delivered no app would
# leave, so the script probes for the app itself: its marker is a pool miss.
STUB_APP_MISSING=1 rq noapp "$WORK/probe.efi"
same "the app missing on the guest (the marker): booted, said" "$RC|$(out noapp)|$(timing noapp)" \
"0|BOOTED|run-qemu: booted inside a plain lease: the guest did not find probe.efi in its run directory
TIMING: run-qemu mode=fg guest=S boot=B rc=0"
# A --nsh run names its app too, and probes it by full path (the run need not
# enter its directory).
STUB_APP_MISSING=1 rq noappnsh --nsh "$WORK/nofs0.nsh" "$WORK/probe.efi"
same "a --nsh run whose app is missing: booted, said" "$RC|$(out noappnsh)|$(timing noappnsh)" \
"0|BOOTED|run-qemu: booted inside a plain lease: the guest did not find probe.efi in its run directory
TIMING: run-qemu mode=fg guest=S boot=B rc=0"
# Only the probe's line BEFORE the sentinel counts: an app printing the same
# words is the app's output, not a pool failure.
STUB_APP_ECHO=AXL-POOL-NO-APP rq appecho "$WORK/probe.efi"
same "the marker in the app's own output: still pooled, printed" "$RC|$(out appecho)|$(timing appecho)" \
"0|RAN: probe.efi
AXL-POOL-NO-APP|TIMING: run-qemu mode=pooled guest=S boot=- restore=S rc=0"
STUB_SILENT=1 rq silent "$WORK/probe.efi"
same "no sentinel on the console: booted, said" "$RC|$(out silent)|$(timing silent)" \
"0|BOOTED|run-qemu: booted inside a plain lease: no sentinel on the guest's console
TIMING: run-qemu mode=fg guest=S boot=B rc=0"

echo "=== --timeout ==="
STUB_EXEC_RC=124 rq tmo "$WORK/probe.efi"
same "exec 124: exit 0 with what it printed, as a booted run cut off" \
    "$RC|$(cat "$WORK/tmo.out")|$(timing tmo)" \
'0|RAN: probe.efi|TIMING: run-qemu mode=pooled guest=S boot=- restore=S rc=124'

# --boot-timeout bounds a firmware boot; a lease boots nothing, so the run
# still pools, and the exec is bounded by --timeout alone (the script's
# bound on either path -- the header's --timeout).
rq bto --boot-timeout 1 "$WORK/probe.efi"
same "--boot-timeout: still pooled, the exec bounded by --timeout alone" \
    "$RC|$(cat "$WORK/bto.out")|$(timing bto)|$(grep -c '^exec --timeout 20 --console -- ' "$WORK/stub.log")" \
'0|RAN: probe.efi|TIMING: run-qemu mode=pooled guest=S boot=- restore=S rc=0|1'

echo "=== the CPU check samples the leased guest's QEMU ==="
RQ=("$PROJECT_DIR/scripts/run-qemu.sh" --timeout 20)
rq rep --cpu-report "$WORK/probe.efi"
same "an idle guest: reported idle, no boot warm-up" "$RC|$(cat "$WORK/rep.out")" \
'0|RAN: probe.efi
CPU-REPORT: mean 0.000 cores, peak 0.00 cores (after 0s warm-up)'
( while :; do :; done ) & SPIN_PID=$!
CPU_WARN=true AXL_POOL_QEMU_PID="$SPIN_PID" STUB_EXEC_SLEEP=2 rq spin --cpu-threshold 0.5 --cpu-sustain 1 "$WORK/probe.efi"
same "a spinning guest: exit 8, the WARN said -- and the run ends though the guest lives on" \
    "$RC|$(grep -c '^WARN: CPU spike' "$WORK/spin.out")" '8|1'
kill "$SPIN_PID" 2>/dev/null
SPIN_PID=""
# A pool failure after the pooled attempt began: the boot that follows keeps
# its real firmware warm-up (the pooled run's 0 is its own).
# (The stub QEMU lingers so the boot's sampler finds it.)
STUB_EXEC_RC=77 STUB_QEMU_LINGER=1.5 rq warm --cpu-report "$WORK/probe.efi"
same "a pool failure's boot keeps the boot warm-up" "$RC|$(grep '^CPU-REPORT' "$WORK/warm.out")" \
'0|CPU-REPORT: mean 0.000 cores, peak 0.00 cores (after 10s warm-up)'

echo "=== exit codes as booted ==="
# An app that prints nothing exits 0 on both paths: the output filter finding
# no line is not a failure. (It exited 1 on both until 2026-11-13, a grep
# chain under pipefail; this pinned that as parity.)
STUB_ONLY_SENTINEL=1 rq empty "$WORK/probe.efi"
rc_pooled=$RC
STUB_ONLY_SENTINEL=1 AXL_RUN_QEMU_POOL=0 rq empty-b "$WORK/probe.efi"
same "an app that prints nothing: pooled and booted both exit 0, with no output" \
    "$rc_pooled $(timing empty | grep -o 'mode=[a-z]*') $(out empty | wc -c) | $RC $(timing empty-b | grep -o 'mode=[a-z]*') $(out empty-b | wc -c)" \
    "0 mode=pooled 0 | 0 mode=fg 0"

echo "=== a signal mid-run leaves nothing behind ==="
# Every process the run starts carries this mark in its environment.
mark="RQPOOL_MARK_$$"
: > "$WORK/stub.log"
# run-qemu.sh ALONE is signalled (not a process group: a group signal would
# reach the sentinel too and prove nothing about the cleanup).
env "$mark=1" STUB_EXEC_SLEEP=30 "${RQ[@]}" "$WORK/probe.efi" > "$WORK/sig.out" 2>&1 &
sigpid=$!
for _ in $(seq 1 50); do grep -q '^exec ' "$WORK/stub.log" 2>/dev/null && break; sleep 0.1; done
kill -TERM "$sigpid" 2>/dev/null
for _ in $(seq 1 100); do kill -0 "$sigpid" 2>/dev/null || break; sleep 0.1; done
kill -KILL "$sigpid" 2>/dev/null
wait "$sigpid" 2>/dev/null
sleep 0.5
left=$(grep -l "$mark=1" /proc/[0-9]*/environ 2>/dev/null | wc -l)
same "killed mid-exec: no sentinel, sampler or exec client of it left" "$left" "0"

echo "=== common-test.sh's pooled run after a pooled run-qemu.sh run ==="
# The guest is as run-qemu.sh's run left it (its rq-<n> is in the share):
# common-test.sh restores it before its own run and streams the console from
# then on -- the earlier run's output is not this run's log.
mkdir -p "$WORK/lease/rq-9"
printf 'EARLIER-RUN-OUTPUT\r\n' >> "$WORK/serial.log"
printf 'echo hi\n' > "$WORK/child-ct.nsh"
cat > "$WORK/child-ct.sh" <<EOF
#!/bin/bash
source '$SCRIPT_DIR/common-test.sh'
TEST_ARCH=X64
test_setup
_test_pool_exec() { case "\$2" in axl-pool-run.nsh) printf 'THIS-RUN\r\n' >> "\$AXL_POOL_SERIAL"; cp "\$AXL_POOL_HOST_DIR/axl-pool-run.nsh" '$WORK/ct-wrapper.nsh' ;; esac; return 0; }
test_use_nsh
test_build_image
test_run_foreground 10 > /dev/null
cp "\$TEST_LOG" '$WORK/ct.log'
EOF
chmod +x "$WORK/child-ct.sh"
: > "$WORK/stub.log"
AXL_POOL_CLASS=standard AXL_TEST_TIMING_LOG="$WORK/ct.timing" "$WORK/child-ct.sh" > "$WORK/ct.out" 2>&1
same "restored first, the run-qemu.sh directory gone, the log only this run's" \
    "$?|$(cat "$WORK/stub.log")|$(ls -d "$WORK"/lease/rq-* 2>/dev/null | wc -l)|$(sed -E 's/^\[[0-9.]+\] //' "$WORK/ct.log" 2>/dev/null | tr -d '\r')" \
    "0|restore|0|THIS-RUN"
# The agent is given a wrapper, not the test's line: a script whose last
# status is 0xE reads "not run" to the agent, so the wrapper ends in `@cd .`
# (status 0) -- and says itself when the test's script is missing.
same "the agent runs the wrapper: the script probed, the test's line, @cd . last (CRLF)" \
    "$(cat "$WORK/ct-wrapper.nsh" 2>/dev/null)" \
    "$(printf '@echo -off\r\nif not exist child-ct.nsh then\r\n  echo AXL-POOL-NO-SCRIPT\r\nendif\r\nchild-ct.nsh\r\n@cd .\r\n')"
# The wrapper's marker (the guest found no test script): a pool miss, 77.
cp "$WORK/child-ct.nsh" "$WORK/child-ns.nsh"
cat > "$WORK/child-ns.sh" <<EOF
#!/bin/bash
source '$SCRIPT_DIR/common-test.sh'
TEST_ARCH=X64
test_setup
_test_pool_exec() { printf 'AXL-POOL-NO-SCRIPT\r\n' >> "\$AXL_POOL_SERIAL"; return 0; }
test_use_nsh
test_build_image
test_run_foreground 10 > /dev/null
echo NOT-REACHED
EOF
chmod +x "$WORK/child-ns.sh"
AXL_POOL_CLASS=standard AXL_TEST_TIMING_LOG="$WORK/ns.timing" "$WORK/child-ns.sh" > "$WORK/ns.out" 2>&1
same "no test script on the guest: a pool miss (77), named, the test not continued" \
    "$?|$(grep -c '^AXLPOOL-MISS: child-ns.sh: the guest did not find child-ns.nsh in ' "$WORK/ns.out")|$(grep -c NOT-REACHED "$WORK/ns.out")" \
    "77|1|0"

# ...and found the same behind the escapes a UEFI console emits (a charset
# designator, a DEC private mode, an attribute reset) -- the same set
# run-qemu.sh's clean log strips, through the one axl_strip_escapes.
sed 's/AXL-POOL-NO-SCRIPT/\\e(B\\e[=3h\\e[0mAXL-POOL-NO-SCRIPT/' "$WORK/child-ns.sh" > "$WORK/child-ne.sh"
chmod +x "$WORK/child-ne.sh"
cp "$WORK/child-ct.nsh" "$WORK/child-ne.nsh"
grep -cF '\e(B\e[=3h\e[0mAXL-POOL-NO-SCRIPT' "$WORK/child-ne.sh" > "$WORK/ne.edited"
# Its OWN serial log: the shared one still holds the plain marker the case
# above wrote, which would satisfy the check whatever it does with escapes.
: > "$WORK/serial-ne.log"
AXL_POOL_CLASS=standard AXL_POOL_SERIAL="$WORK/serial-ne.log" AXL_TEST_TIMING_LOG="$WORK/ne.timing" \
    "$WORK/child-ne.sh" > "$WORK/ne.out" 2>&1
same "the marker behind a terminal escape: still a pool miss (77), named" \
    "$?|$(cat "$WORK/ne.edited")|$(grep -c '^AXLPOOL-MISS: child-ne.sh: the guest did not find child-ne.nsh in ' "$WORK/ne.out")|$(grep -c NOT-REACHED "$WORK/ne.out")" \
    "77|1|1|0"

echo "=== --hostfwd on a lease: the forward added to the leased guest after its restore ==="
# Booted, --hostfwd is a -netdev hostfwd= (QEMU binds the host port at its
# start); `auto` claims a free port first and says it on stderr as
# `[run-qemu] HOSTFWD_<G>=<port>`. Pooled, the leased guest's QEMU is asked
# for the same forward at run time -- HMP hostfwd_add on its net0, on
# 127.0.0.1, through `axlpool qmp` (common-test.sh's shape, the one the Rust
# pool proxies) -- after the restore, which drops every earlier run's
# forwards, and before the run's script starts.
# fwdclean NAME P: the run's output, port P as P.
fwdclean() { out "$1" | sed "s/=${2:-NONE}\$/=P/"; }
# fwdlog P: the stub's calls, port P as P and the run directory as RQ.
fwdlog() {
    local rqn
    rqn=$(cd "$WORK/lease" && ls -d rq-* 2>/dev/null | head -1)
    sed -e "s/:${1:-NONE}-:/:P-:/" -e "s/\\\\${rqn:-NONE}\\\\/\\\\RQ\\\\/" "$WORK/stub.log"
}
QSTR="qmp $WORK/qmp.sock human-monitor-command"
rq fwa --net --hostfwd auto:7000 "$WORK/probe.efi"
FP=$(sed -n 's/^\[run-qemu\] HOSTFWD_7000=//p' "$WORK/fwa.out")
same "auto: restored, the forward added on a claimed port, then the script; the port said on stderr" \
    "$RC|$(fwdclean fwa "$FP")|$(fwdlog "$FP")|$(timing fwa)" \
"0|[run-qemu] HOSTFWD_7000=P
RAN: probe.efi|restore
$QSTR {\"command-line\": \"hostfwd_add net0 tcp:127.0.0.1:P-:7000\"}
exec --timeout 20 --console -- fs1:\\lease-1\\RQ\\run-qemu.nsh|TIMING: run-qemu mode=pooled guest=S boot=- restore=S rc=0"
same "...a port of the harness's range" \
    "$([[ "$FP" =~ ^[0-9]+$ ]] && (( FP >= AXL_PORT_LO && FP <= AXL_PORT_HI )) && echo in-range)" "in-range"
FIXED=""
axl_alloc_host_port FIXED
rq fwf --net --hostfwd "$FIXED:8080" --hostfwd auto:7000 "$WORK/probe.efi"
FP=$(sed -n 's/^\[run-qemu\] HOSTFWD_7000=//p' "$WORK/fwf.out")
same "a fixed HOST:GUEST and an auto one: each added, in order; only the auto one said" \
    "$RC|$(fwdclean fwf "$FP")|$(fwdlog "$FP")" \
"0|[run-qemu] HOSTFWD_7000=P
RAN: probe.efi|restore
$QSTR {\"command-line\": \"hostfwd_add net0 tcp:127.0.0.1:$FIXED-:8080\"}
$QSTR {\"command-line\": \"hostfwd_add net0 tcp:127.0.0.1:P-:7000\"}
exec --timeout 20 --console -- fs1:\\lease-1\\RQ\\run-qemu.nsh"
# The refusal QEMU gives a host port another process holds: the run FAILS as a
# booted one does (exit 1, the same ERROR line, the holder named) -- never a
# boot, which would hide it.
REFUSED="
ERROR: run-qemu.sh — QEMU refused its network device: a host port is already in use.

  Could not set up host forwarding rule 'tcp:127.0.0.1:$FIXED-:8080'

  The leased guest's QEMU refused the forward (hostfwd_add): nothing ran.
  Host port $FIXED is held by:
  Fix: let the harness pick the port instead of pinning it — unset
  TEST_PORT_BASE (test_port then claims a verified-free port), or use
  run-qemu.sh --hostfwd auto:<guest-port>."
STUB_FWD_REFUSE="$FIXED" rq fwr --net --hostfwd "$FIXED:8080" "$WORK/probe.efi"
same "a host port taken: exit 1, the refusal reported as booted, no script run, no boot" \
    "$RC|$(out fwr)|$(fwdlog)|$(timing fwr)" \
"1|$REFUSED|restore
$QSTR {\"command-line\": \"hostfwd_add net0 tcp:127.0.0.1:$FIXED-:8080\"}|TIMING: run-qemu mode=pooled guest=S boot=- restore=S rc=1"
STUB_FWD_REFUSE="$FIXED" rq fwr2 --net --hostfwd auto:7000 --hostfwd "$FIXED:8080" "$WORK/probe.efi"
FP=$(grep -oP 'tcp:127\.0\.0\.1:\K[0-9]+(?=-:7000)' "$WORK/stub.log" | head -1)
same "...the second of two refused: the first, already added, dropped by a restore; no port said" \
    "$RC|$(out fwr2)|$(fwdlog "$FP")" \
"1|$REFUSED|restore
$QSTR {\"command-line\": \"hostfwd_add net0 tcp:127.0.0.1:P-:7000\"}
$QSTR {\"command-line\": \"hostfwd_add net0 tcp:127.0.0.1:$FIXED-:8080\"}
restore"
# Booted, --hostfwd without --net forwards nothing (it is part of the user
# network --net makes); pooled, nothing either.
rq fwnonet --hostfwd auto:7000 "$WORK/probe.efi"
same "--hostfwd without --net: no forward, no port said, as booted" \
    "$RC|$(out fwnonet)|$(fwdlog)" \
"0|RAN: probe.efi|restore
exec --timeout 20 --console -- fs1:\\lease-1\\RQ\\run-qemu.nsh"
# A pool failure after the forward went in: the guest restored again (its
# forward would hold the host port against the boot), and the boot forwards
# the SAME port -- one HOSTFWD line, the one the run said.
# netdev NAME P: the boot's user network (the stub QEMU's -netdev), port P as P.
netdev() { sed "s/:${2:-NONE}-:/:P-:/" "$WORK/$1.netdev" 2>/dev/null; }
STUB_NETDEV_LOG="$WORK/fwmiss.netdev" STUB_EXEC_RC=77 rq fwmiss --net --hostfwd auto:7000 "$WORK/probe.efi"
FP=$(sed -n 's/^\[run-qemu\] HOSTFWD_7000=//p' "$WORK/fwmiss.out")
same "a pool failure after the forward: restored again, booted on the same port, said once" \
    "$RC|$(fwdclean fwmiss "$FP")|$(fwdlog "$FP")|$(netdev fwmiss "$FP")|$(timing fwmiss)" \
"0|[run-qemu] HOSTFWD_7000=P
BOOTED|restore
$QSTR {\"command-line\": \"hostfwd_add net0 tcp:127.0.0.1:P-:7000\"}
exec --timeout 20 --console -- fs1:\\lease-1\\RQ\\run-qemu.nsh
restore|user,id=net0,hostfwd=tcp::P-:7000|run-qemu: booted inside a plain lease: the agent could not run the script (exit 77: axlpool exec: outcome not-run)
TIMING: run-qemu mode=fg guest=S boot=B rc=0"
# No answer from the leased guest's QEMU (the session failed, perhaps after
# the command went in): a pool failure -- the guest restored in case it did,
# booted on the port already claimed, said once.
STUB_NETDEV_LOG="$WORK/fwnoqmp.netdev" STUB_QMP_RC=3 rq fwnoqmp --net --hostfwd auto:7000 "$WORK/probe.efi"
FP=$(sed -n 's/^\[run-qemu\] HOSTFWD_7000=//p' "$WORK/fwnoqmp.out")
same "the forward not answered: restored in case it went in, booted on the same port, said once" \
    "$RC|$(fwdclean fwnoqmp "$FP")|$(fwdlog "$FP")|$(netdev fwnoqmp "$FP")|$(timing fwnoqmp | sed "s/:${FP:-NONE}-:/:P-:/")" \
"0|[run-qemu] HOSTFWD_7000=P
BOOTED|restore
$QSTR {\"command-line\": \"hostfwd_add net0 tcp:127.0.0.1:P-:7000\"}
restore|user,id=net0,hostfwd=tcp::P-:7000|run-qemu: booted inside a plain lease: the pool could not add the forward tcp:127.0.0.1:P-:7000 (exit 3: axlpool qmp: cannot talk to $WORK/qmp.sock: ConnectionRefusedError: [Errno 111] Connection refused)
TIMING: run-qemu mode=fg guest=S boot=B rc=0"
# ...and that restore failing too: the guest may keep the port, so the boot
# claims another -- the only port said is the boot's.
STUB_NETDEV_LOG="$WORK/fwnoqmp2.netdev" STUB_RESTORE_FAIL_AFTER=1 STUB_QMP_RC=3 \
    rq fwnoqmp2 --net --hostfwd auto:7000 "$WORK/probe.efi"
FP=$(grep -oP 'tcp:127\.0\.0\.1:\K[0-9]+(?=-:7000)' "$WORK/stub.log" | head -1)
FB=$(sed -n 's/^\[run-qemu\] HOSTFWD_7000=//p' "$WORK/fwnoqmp2.out")
same "...its undo's restore failing: a new port for the boot, the only one said, why in the timing log" \
    "$RC|$(grep -c 'HOSTFWD_' "$WORK/fwnoqmp2.out")|$([[ -n "$FB" && "$FB" != "$FP" ]] && echo another)|$(netdev fwnoqmp2 "$FB")|$(grep -cxF "run-qemu: the leased guest's restore failed (axlpool restore: no answer: the service is gone); it may keep this run's forwards: any auto port is claimed afresh" "$WORK/fwnoqmp2.timing")" \
    "0|1|another|user,id=net0,hostfwd=tcp::P-:7000|1"
# After the port was said (every forward in, the script failed), a boot on
# another port would say a second one: the run fails instead.
STUB_RESTORE_FAIL_AFTER=1 STUB_EXEC_RC=77 rq fwmiss2 --net --hostfwd auto:7000 "$WORK/probe.efi"
same "a pool failure after the port was said, and the undo's restore failing: exit 1, said, no boot" \
    "$RC|$(grep -cxF "run-qemu: ended inside a plain lease, rc=1: the restore that drops this run's forwards failed after a pool failure (axlpool restore: no answer: the service is gone)" "$WORK/fwmiss2.timing")|$(grep -c '^BOOTED' "$WORK/fwmiss2.out")|$(grep -c '^\[run-qemu\] HOSTFWD_7000=' "$WORK/fwmiss2.out")|$(grep -cxF "ERROR: run-qemu.sh: a pool failure after this run's forwards went in, and the leased guest's restore failed (axlpool restore: no answer: the service is gone): it may still hold the host ports said above, so the run cannot boot on them" "$WORK/fwmiss2.out")" \
    "1|1|0|1|1"
# What cannot be a forward on a lease boots, and QEMU judges it.
booted fwbad "--hostfwd 18080: not HOST:GUEST port numbers (HOST may be auto)" --net --hostfwd 18080 "$WORK/probe.efi"
booted fwbig "--hostfwd 18080:70000: not HOST:GUEST port numbers (HOST may be auto)" --net --hostfwd 18080:70000 "$WORK/probe.efi"
booted fwbigh "--hostfwd 70000:8080: not HOST:GUEST port numbers (HOST may be auto)" --net --hostfwd 70000:8080 "$WORK/probe.efi"
AXL_POOL_QMP="" booted fwnosock "--hostfwd: the lease names no QMP socket (AXL_POOL_QMP)" \
    --net --hostfwd 18080:8080 "$WORK/probe.efi"

echo "=== --mount on a mount class's lease ==="
# A mount class (axlvmpool DESIGN item 51) boots the guest with a second
# virtio-fs volume, its fs1: (the share then fs2:), over a per-guest host
# directory the lease exports as AXL_POOL_MOUNT_HOST_DIR and the pool empties
# at the grant, a restore and the release. --mount DIR pools there: the run
# fills that directory from DIR after the guest is fresh, and once the run
# has run, DIR is made what the guest left -- written, changed and removed
# alike, as a booted run's virtiofs over DIR itself leaves it. A pool failure
# copies nothing back: the boot after it mounts DIR as it was.
# mlease ARGS...: rq on a mount class's lease (its mount at $WORK/mnt, fs1:).
mlease() {
    AXL_POOL_CLASS=mount AXL_POOL_GUEST_DIR='fs2:\lease-1' AXL_POOL_MOUNT_HOST_DIR="$WORK/mnt" \
        AXL_POOL_MOUNT_VOLUME=fs1: "$@"
}
# mdir_fresh: DIR ($WORK/mdir) as a test seeds it, the mount left dirty.
mdir_fresh() {
    chmod -R u+rwX "$WORK/mdir" 2>/dev/null || true
    rm -rf "${WORK:?}/mdir" "${WORK:?}/mnt"
    mkdir -p "$WORK/mdir/sub" "$WORK/mnt"
    printf 'a\n' > "$WORK/mdir/a.txt"
    printf 'b\n' > "$WORK/mdir/sub/b.txt"
    printf 'h\n' > "$WORK/mdir/.hidden"
    printf 'd\n' > "$WORK/mdir/del.txt"
    # Not the pool's contract (it empties the mount at the grant and a
    # restore), so the run's own: what it fills is DIR alone.
    printf 'stale\n' > "$WORK/mnt/stale.txt"
}
mtree() { (cd "$1" && find . | LC_ALL=C sort); }
MHOOK='cd "$AXL_POOL_MOUNT_HOST_DIR" && find . | LC_ALL=C sort > "$STUB_MOUNT_SEEN"
       printf "changed\n" > a.txt && rm del.txt && mkdir out && printf "x\n" > out/x.txt && printf "n\n" > new.txt'
export STUB_MOUNT_SEEN="$WORK/mount.seen"
mdir_fresh
rm -f "$WORK/guest-used.L1" "$WORK/mount.seen"
STUB_EXEC_HOOK="$MHOOK" mlease rq mnt --mount "$WORK/mdir" "$WORK/probe.efi"
same "pooled: ONE exec, no restore (a fresh lease), the output as booted, exit 0" \
    "$RC|$(calls_norm)|$(cat "$WORK/mnt.out")" \
'0|exec --timeout 20 --console -- fs2:\lease-1\rq-N\run-qemu.nsh|RAN: probe.efi'
same "the guest saw DIR's files on its mount -- dotfiles and subdirectories too -- and nothing else" \
    "$(cat "$WORK/mount.seen" 2>/dev/null)" \
'.
./.hidden
./a.txt
./del.txt
./sub
./sub/b.txt'
same "...and DIR is what the guest left: new files and directories, the changed one, the removed one gone" \
    "$(mtree "$WORK/mdir")|$(cat "$WORK/mdir/a.txt")" \
'.
./.hidden
./a.txt
./new.txt
./out
./out/x.txt
./sub
./sub/b.txt|changed'
same "...its TIMING line a pooled run's" "$(timing mnt)" \
    'TIMING: run-qemu mode=pooled guest=S boot=- restore=- rc=0'
# The host writes DIR during the run too (a caller's log in it, say): booted,
# virtiofs serves both writers, so what goes back is the GUEST's changes alone
# -- a file the host made, or changed, that the guest did not touch stays.
mdir_fresh
printf 'keep\n' > "$WORK/mdir/sub/host.txt"
STUB_EXEC_HOOK="$MHOOK"'
       printf "host-new\n" > "$MDIR_HOST/host-new.txt" && printf "host-changed\n" > "$MDIR_HOST/sub/host.txt"' \
    MDIR_HOST="$WORK/mdir" mlease rq mnthost --mount "$WORK/mdir" "$WORK/probe.efi"
same "the host's own writes to DIR during the run stay; the guest's changes go back beside them" \
    "$RC|$(mtree "$WORK/mdir" | paste -sd' ')|$(cat "$WORK/mdir/host-new.txt" "$WORK/mdir/sub/host.txt" "$WORK/mdir/a.txt")" \
    '0|. ./.hidden ./a.txt ./host-new.txt ./new.txt ./out ./out/x.txt ./sub ./sub/b.txt ./sub/host.txt|host-new
host-changed
changed'
# A path whose kind the guest changed (a file made a directory, and back).
mdir_fresh
mkdir "$WORK/mdir/d2f"
printf 'x\n' > "$WORK/mdir/d2f/in.txt"
STUB_EXEC_HOOK='cd "$AXL_POOL_MOUNT_HOST_DIR" && rm a.txt && mkdir a.txt && printf "in\n" > a.txt/in.txt && rm -r d2f && printf "f\n" > d2f' \
    mlease rq mntkind --mount "$WORK/mdir" "$WORK/probe.efi"
same "a file the guest made a directory, and a directory it made a file, come back so" \
    "$RC|$(mtree "$WORK/mdir" | paste -sd' ')|$(cat "$WORK/mdir/a.txt/in.txt" "$WORK/mdir/d2f")" \
    '0|. ./.hidden ./a.txt ./a.txt/in.txt ./d2f ./del.txt ./sub ./sub/b.txt|in
f'
# A symlink in DIR to a directory, which the guest replaced with a file: the
# link replaced, never written through (its target may be outside DIR).
mdir_fresh
rm -rf "$WORK/outside" && mkdir "$WORK/outside"
ln -s "$WORK/outside" "$WORK/mdir/ln"
STUB_EXEC_HOOK='cd "$AXL_POOL_MOUNT_HOST_DIR" && rm ln && printf "f\n" > ln' \
    mlease rq mntln --mount "$WORK/mdir" "$WORK/probe.efi"
same "a symlink the guest replaced with a file: DIR has the file, the link's target untouched" \
    "$RC|$([[ -f "$WORK/mdir/ln" && ! -L "$WORK/mdir/ln" ]] && cat "$WORK/mdir/ln")|$(ls -A "$WORK/outside")" \
    '0|f|'
# Nested directories the guest made where DIR has a file, or a symlink to a
# directory: made parent first, whatever their sizes, never through the link.
for nfiles in 9 12; do
    mdir_fresh
    rm -rf "$WORK/outside" && mkdir "$WORK/outside"
    ln -s "$WORK/outside" "$WORK/mdir/ln"
    STUB_EXEC_HOOK='cd "$AXL_POOL_MOUNT_HOST_DIR" && rm a.txt && mkdir -p a.txt/b && for i in $(seq 1 '"$nfiles"'); do printf "%s\n" "$i" > "a.txt/b/file-with-a-long-name-$i"; done
                    rm ln && mkdir -p ln/sub/deeper && printf "x\n" > ln/sub/deeper/f' \
        mlease rq "mntnest$nfiles" --mount "$WORK/mdir" "$WORK/probe.efi"
    same "nested directories over a file and a symlink ($nfiles files): made in DIR, parent first; the link's target untouched" \
        "$RC|$(ls "$WORK/mdir/a.txt/b" | wc -l)|$([[ -d "$WORK/mdir/ln" && ! -L "$WORK/mdir/ln" ]] && cat "$WORK/mdir/ln/sub/deeper/f")|$(ls -A "$WORK/outside")" \
        "0|$nfiles|x|"
done
# A rewrite of the same size whose mtime the guest set back (tar -x, a
# preserving cp, an sftp setstat do): still the guest's change.
mdir_fresh
printf 'aaaa\n' > "$WORK/mdir/same.txt"
touch -d @1000000000 "$WORK/mdir/same.txt"
STUB_EXEC_HOOK='cd "$AXL_POOL_MOUNT_HOST_DIR" && printf "bbbb\n" > same.txt && touch -d @1000000000 same.txt' \
    mlease rq mntsame --mount "$WORK/mdir" "$WORK/probe.efi"
same "a same-size rewrite with its mtime restored comes back" \
    "$RC|$(cat "$WORK/mdir/same.txt")" '0|bbbb'
# A run that --timeout cut off left what it wrote, as a booted one does.
mdir_fresh
STUB_EXEC_RC=124 STUB_EXEC_HOOK="$MHOOK" mlease rq mnt124 --mount "$WORK/mdir" "$WORK/probe.efi"
same "a run cut off at --timeout: exit 0, DIR what the guest left" \
    "$RC|$(mtree "$WORK/mdir" | paste -sd' ')" \
    '0|. ./.hidden ./a.txt ./new.txt ./out ./out/x.txt ./sub ./sub/b.txt'
# A pool failure: the guest's writes are not a run's, and the boot after it
# mounts DIR untouched.
mdir_fresh
STUB_EXEC_RC=77 STUB_EXEC_HOOK="$MHOOK" mlease rq mnt77 --mount "$WORK/mdir" "$WORK/probe.efi"
same "a pool failure: booted, said, DIR untouched" \
    "$RC|$(out mnt77)|$(timing mnt77)|$(mtree "$WORK/mdir" | paste -sd' ')" \
"0|BOOTED|run-qemu: booted inside a mount lease: the agent could not run the script (exit 77: axlpool exec: outcome not-run)
TIMING: run-qemu mode=fg guest=S boot=B rc=0|. ./.hidden ./a.txt ./del.txt ./sub ./sub/b.txt"
# DIR that cannot be read whole: no mount to run on -- the run boots, and
# virtiofs over DIR shows the guest what it can.
mdir_fresh
chmod 000 "$WORK/mdir/sub/b.txt"
STUB_EXEC_HOOK="$MHOOK" mlease rq mntin --mount "$WORK/mdir" "$WORK/probe.efi"
chmod 644 "$WORK/mdir/sub/b.txt"
same "DIR not copied in whole: booted, said, no exec" \
    "$RC|$(out mntin)|$(grep -c '^exec' "$WORK/stub.log")|$(timing mntin)" \
"0|BOOTED|0|run-qemu: booted inside a mount lease: could not fill the lease's mount ($WORK/mnt) from $WORK/mdir
TIMING: run-qemu mode=fg guest=S boot=B rc=0"
# What the guest wrote cannot go back: the run FAILS (exit 1), said -- a boot
# would rerun it, and the run's writes are gone with the release.
mdir_fresh
# The mount's mode as mdir_fresh made it: the umask's (755 under 022, 775
# under Ubuntu's 002), never a literal.
mnt_mode=$(stat -c %a "$WORK/mnt")
chmod 555 "$WORK/mdir"
STUB_EXEC_HOOK="$MHOOK" mlease rq mntout --mount "$WORK/mdir" "$WORK/probe.efi"
chmod 755 "$WORK/mdir"
# (The guest's writes above went in: the mount kept its own mode, not DIR's.)
same "a read-only DIR leaves the lease's mount writable: the guest's writes are there" \
    "$(stat -c %a "$WORK/mnt")|$(cat "$WORK/mnt/new.txt" 2>/dev/null)" "$mnt_mode|n"
same "DIR not writable after the run: exit 1, said, no boot" \
    "$RC|$(grep -c '^BOOTED' "$WORK/mntout.out")|$(grep -cxF "ERROR: run-qemu.sh: could not copy the lease's mount ($WORK/mnt) back into $WORK/mdir" "$WORK/mntout.out")|$(timing mntout)" \
    '1|0|1|TIMING: run-qemu mode=pooled guest=S boot=- restore=S rc=1'
# A lease that cannot serve the mount boots, naming why.
mdir_fresh
AXL_POOL_MOUNT_HOST_DIR= AXL_POOL_MOUNT_VOLUME= booted mntnone \
    "--mount: the lease's class has no mount (no AXL_POOL_MOUNT_HOST_DIR)" --mount "$WORK/mdir" "$WORK/probe.efi"
AXL_POOL_CLASS=mount AXL_POOL_MOUNT_HOST_DIR="$WORK/mnt" AXL_POOL_MOUNT_VOLUME=fs3: booted mntvol \
    "--mount: the lease's mount is fs3:, a boot's is fs1:" --mount "$WORK/mdir" "$WORK/probe.efi"
AXL_POOL_CLASS=mount AXL_POOL_MOUNT_HOST_DIR="$WORK/mnt" AXL_POOL_MOUNT_VOLUME=fs1: booted mnttag \
    "--mount DIR:other: the lease's mount has the pool's tag, not other" --mount "$WORK/mdir:other" "$WORK/probe.efi"
mkdir -p "$WORK/mnt/in"
AXL_POOL_CLASS=mount AXL_POOL_MOUNT_HOST_DIR="$WORK/mnt" AXL_POOL_MOUNT_VOLUME=fs1: booted mntself \
    "--mount $WORK/mnt/in: inside the lease's own mount, which the run's restore empties" --mount "$WORK/mnt/in" "$WORK/probe.efi"
rmdir "$WORK/mnt/in"
AXL_POOL_CLASS=mount AXL_POOL_MOUNT_HOST_DIR="$WORK/mdir/sub" AXL_POOL_MOUNT_VOLUME=fs1: booted mntparent \
    "--mount $WORK/mdir: it holds the lease's own mount" --mount "$WORK/mdir" "$WORK/probe.efi"
same "...and a refusal touched neither directory" "$(mtree "$WORK/mdir" | paste -sd' ')|$(mtree "$WORK/mnt" | paste -sd' ')" \
    '. ./.hidden ./a.txt ./del.txt ./sub ./sub/b.txt|. ./stale.txt'

echo "=== --tpm on a TPM class's lease ==="
# The pool's TPM class (axlvmpool DESIGN §11 item 53) boots its guests with a
# swtpm TPM 2.0 the lease exports nothing about: a --tpm run asks the lease's
# QEMU (query-tpm) and pools when it has a tpm-tis -- the device a booted
# --tpm run adds (tpm-tis-device on AARCH64, which QEMU reports as tpm-tis).
rm -f "$WORK/guest-used.L1"
STUB_TPM=tpm-tis AXL_POOL_CLASS=tpm rq tpm1 --tpm "$WORK/probe.efi"
same "a lease with a TPM: pooled, query-tpm asked first, then the run" \
    "$RC|$(calls_norm)|$(cat "$WORK/tpm1.out")" \
"0|qmp $WORK/qmp.sock query-tpm
exec --timeout 20 --console -- fs1:\\lease-1\\rq-N\\run-qemu.nsh|RAN: probe.efi"
# --tpm-state DIR: a booted run's TPM state across runs. A lease's TPM is its
# snapshot's: every run of the lease meets the same seeds (the same EK), and
# nothing a run writes reaches the next (the restore) -- so it pools, and the
# directory is not used.
mkdir -p "$WORK/tpmstate"
STUB_TPM=tpm-tis AXL_POOL_CLASS=tpm rq tpm2 --tpm-state "$WORK/tpmstate" "$WORK/probe.efi"
same "--tpm-state on a TPM lease: pooled, the state directory untouched" \
    "$RC|$(grep -c '^exec' "$WORK/stub.log")|$(ls -A "$WORK/tpmstate")" "0|1|"
# tpm_booted NAME REASON CALLS ARGS...: the run boots, says REASON, and its
# only pool call was CALLS (the query-tpm it asked, or none).
tpm_booted() {
    local name="$1" reason="$2" calls="$3"
    shift 3
    rq "$name" "$@"
    same "boots: $reason" "$RC|$(out "$name")|$(cat "$WORK/stub.log")|$(timing "$name")" \
"0|BOOTED|$calls|run-qemu: booted inside a $AXL_POOL_CLASS lease: $reason
TIMING: run-qemu mode=fg guest=S boot=B rc=0"
}
QT="qmp $WORK/qmp.sock query-tpm"
tpm_booted tpmnone "--tpm: the lease's machine has no TPM (query-tpm: [])" "$QT" --tpm "$WORK/probe.efi"
STUB_TPM=tpm-crb tpm_booted tpmcrb "--tpm: the lease's TPM is tpm-crb, not the tpm-tis a boot adds" "$QT" --tpm "$WORK/probe.efi"
AXL_POOL_QMP= tpm_booted tpmnoqmp "--tpm: the lease names no QMP socket (AXL_POOL_QMP)" "" --tpm "$WORK/probe.efi"
STUB_TPM_RC=3 tpm_booted tpmfail "--tpm: the lease's QEMU did not answer query-tpm (exit 3)" "$QT" --tpm "$WORK/probe.efi"

echo "=== every run-qemu.sh option is classified for pooled mode ==="
RQS="$PROJECT_DIR/scripts/run-qemu.sh"
# The option loop's case labels, one per line.
LABELS=$(awk '/^while \[\[ \$# -gt 0 \]\]; do/ { on = 1 } on && /^done/ { exit }
              on && /^        -[-a-z|]*\)/ { sub(/^ +/, ""); sub(/\).*/, ""); print }' "$RQS" \
         | tr '|' '\n' | LC_ALL=C sort -u)
MACHINE="--bridges --nic-model --mac --nic-no-rom --net --gpu --no-gpu --headless --cpu --mem --guestfwd --qemu-arg --firmware --usb-keyboard --no-ps2 --tpm --tpm-state"
DRIVEN="--display --gui --vnc --vnc-reverse -i --interactive --gdb --gdb-halt --monitor-socket --qmp-socket --reboot --boot-target --shell --qcow2 --state-dir --hostfwd-bind --tap"
# Ways of running a lease does over its QMP and logs (_rq_pool_shot), and
# over the console's hand-over (--background, its --serial-socket), and the
# forward added over its QMP (--hostfwd), and the mount a mount class's lease
# has (--mount).
LEASED="--screenshot --sendkey --sendmouse --holdkey --debugcon --background --serial-socket --hostfwd --mount"
NEITHER="--arch --timeout --boot-timeout --raw --extra --setvar --sendkey-after --sendkey-settle --screenshot-after --screenshot-after-count --nsh --name --no-name --serial-log --serial-log-raw --workload --max-duration --no-cpu-warn --cpu-report --cpu-threshold --cpu-sustain -h --help"
unclassified=""
for l in $LABELS; do
    n=0
    for w in $MACHINE $DRIVEN $LEASED $NEITHER; do [[ "$w" == "$l" ]] && n=$((n + 1)); done
    [[ $n -eq 1 ]] || unclassified+=" $l($n)"
done
same "each option is in exactly one list (machine, driven, leased, neither)" "${unclassified:-none}" "none"
same "...and the loop was read (a control: it has --qemu-arg and --screenshot)" \
    "$(grep -cxE -- '--qemu-arg|--screenshot' <<< "$LABELS")" "2"
# Every DRIVEN option really boots inside a lease (its refusal names it).
bad=""
for o in --reboot --boot-target --tap; do
    case "$o" in
        --tap) a=("$o" tap9) ;;
        *) a=("$o") ;;
    esac
    QEMU_DRYRUN=0 rq "drv${o//-/_}" "${a[@]}" "$WORK/probe.efi"
    grep -qF -- "booted inside a plain lease: $o: not done on a pooled guest" \
        "$WORK/drv${o//-/_}.timing" || bad+=" $o"
done
same "the driven options boot inside a lease, each naming itself" "${bad:-none}" "none"

echo "=== common-test.sh: a test that boots twice gets a fresh machine and disk each time ==="
# A booted test that calls test_setup / test_build_image / test_run_* again
# boots a NEW guest from a NEW disk. Pooled, each run after the first restores
# the leased guest (axlpool restore) and streams the console from then, and a
# rebuilt image replaces the share's files rather than adding to them.
printf 'echo hi\n' > "$WORK/child-two.nsh"
cat > "$WORK/child-two.sh" <<EOF
#!/bin/bash
source '$SCRIPT_DIR/common-test.sh'
TEST_ARCH=X64
_test_pool_exec() { case "\$2" in axl-pool-run.nsh) printf 'PHASE-%s\r\n' "\$PHASE" >> "\$AXL_POOL_SERIAL" ;; esac; return 0; }
for PHASE in 1 2; do
    test_setup
    test_use_nsh
    printf 'x' > "\$TEST_STAGING/only-\$PHASE.txt"
    test_build_image
    test_run_foreground 10 > /dev/null
    sed -E 's/^\[[0-9.]+\] //' "\$TEST_LOG" | tr -d '\r' > '$WORK/two-'\$PHASE'.log'
    (cd "\$AXL_POOL_HOST_DIR" && ls only-*) > '$WORK/two-'\$PHASE'.files'
done
PHASE=3
test_run_foreground 10 > /dev/null    # the same image again: a fresh machine still
sed -E 's/^\[[0-9.]+\] //' "\$TEST_LOG" | tr -d '\r' > '$WORK/two-3.log'
EOF
chmod +x "$WORK/child-two.sh"
: > "$WORK/stub.log"
: > "$WORK/serial.log"
rm -rf "${WORK:?}/lease" && mkdir -p "$WORK/lease"
AXL_POOL_CLASS=standard AXL_TEST_TIMING_LOG="$WORK/two.timing" timeout 60 "$WORK/child-two.sh" > "$WORK/two.out" 2>&1
same "three runs: each after the first restored once; each log only its own; the share only the rebuilt image's" \
    "$?|$(cat "$WORK/stub.log")|$(cat "$WORK/two-1.log")|$(cat "$WORK/two-2.log")|$(cat "$WORK/two-3.log")|$(cat "$WORK/two-1.files")|$(cat "$WORK/two-2.files")" \
    "0|restore
restore|PHASE-1|PHASE-2|PHASE-3|only-1.txt|only-2.txt"

echo "=== common-test.sh: a background run again, once the first is stopped ==="
# A booted test may stop its guest (test_guest_stop) and boot the next
# scenario. Pooled, the next background run restores the guest -- the first
# run's server, still running on it, goes with the restore -- and adds its
# host forwards again, which the pool's restore drops. A second background
# run while the first is LIVE is refused.
printf 'echo hi\n' > "$WORK/child-bg.nsh"
cat > "$WORK/child-bg.sh" <<EOF
#!/bin/bash
source '$SCRIPT_DIR/common-test.sh'
TEST_ARCH=X64
_test_pool_exec() { case "\$2" in axl-pool-run.nsh) printf 'BG-%s\r\n' "\$N" >> "\$AXL_POOL_SERIAL"; exec sleep 30 ;; esac; return 0; }
_test_pool_qmp() { printf '%s\n' "\$*" >> '$WORK/bg-qmp.log'; echo '""'; }
test_setup
test_use_nsh
test_build_image
test_build_qemu_cmd
test_add_port_forward 18081 8080
test_add_port_forward 18081 8080   # the same pair again (a test's boot() per scenario)
for N in 1 2; do
    test_run_background
    test_wait_boot "BG-\$N" 10 || echo "NO-BG-\$N"
    [[ "\${BG_TWICE:-0}" == 1 ]] || test_guest_stop
done
test_guest_stop
echo CHILD-DONE
EOF
chmod +x "$WORK/child-bg.sh"
: > "$WORK/stub.log"; : > "$WORK/serial.log"; : > "$WORK/bg-qmp.log"
AXL_POOL_QMP="$WORK/qmp.sock" AXL_POOL_CLASS=standard AXL_TEST_TIMING_LOG="$WORK/bg.timing" timeout 60 "$WORK/child-bg.sh" > "$WORK/bg.out" 2>&1
FWD="$WORK/qmp.sock human-monitor-command {\"command-line\": \"hostfwd_add net0 tcp:127.0.0.1:18081-:8080\"}"
same "stopped, then run again: restored once, the forward added per run, both runs seen" \
    "$?|$(cat "$WORK/stub.log")|$(cat "$WORK/bg-qmp.log")|$(grep -c '^NO-BG' "$WORK/bg.out")|$(grep -c CHILD-DONE "$WORK/bg.out")" \
    "0|restore|$FWD
$FWD|0|1"
: > "$WORK/serial.log"
BG_TWICE=1 AXL_POOL_QMP="$WORK/qmp.sock" AXL_POOL_CLASS=standard AXL_TEST_TIMING_LOG="$WORK/bg2.timing" timeout 60 "$WORK/child-bg.sh" > "$WORK/bg2.out" 2>&1
same "a second background run while the first is live: refused" \
    "$?|$(grep -F 'FAIL: child-bg.sh:' "$WORK/bg2.out")" \
    "1|  FAIL: child-bg.sh: a second background run while the first is live (test_run_background twice) is not available on a pooled guest (its machine is fixed); this test cannot declare guest="

echo "=== common-test.sh: a background run's log is live and raw, as a booted one's ==="
# A background test reads TEST_LOG while the guest runs, often for a prompt
# that ends in no newline. Booted, TEST_LOG is QEMU's raw output; pooled it
# was streamed through `ts`, which holds a line until its newline -- the
# prompt never arrived (test-stderr-row-qemu.sh's last `FS0:\>` row).
printf 'echo hi\n' > "$WORK/child-prompt.nsh"
cat > "$WORK/child-prompt.sh" <<EOF
#!/bin/bash
source '$SCRIPT_DIR/common-test.sh'
TEST_ARCH=X64
_test_pool_exec() { case "\$2" in axl-pool-run.nsh) printf 'UP\r\nFS0:\\\\> ' >> "\$AXL_POOL_SERIAL"; exec sleep 3600 ;; esac; return 0; }
_test_pool_qmp() { echo '""'; }
test_setup
test_use_nsh
test_build_image
test_build_qemu_cmd
test_run_background
test_wait_boot 'FS0:\\\\>' 10 || echo NO-PROMPT
kill -0 "\$TEST_POOL_BG_PID" 2>/dev/null || echo NOT-LIVE   # seen while it ran, not after
od -An -c "\$TEST_LOG" | tr -s ' \n' ' ' > '$WORK/prompt.bytes'
test_guest_stop
echo CHILD-DONE
EOF
chmod +x "$WORK/child-prompt.sh"
: > "$WORK/stub.log"; : > "$WORK/serial.log"
AXL_POOL_QMP="$WORK/qmp.sock" AXL_POOL_CLASS=standard AXL_TEST_TIMING_LOG="$WORK/prompt.timing" timeout 60 "$WORK/child-prompt.sh" > "$WORK/prompt.out" 2>&1
same "the prompt with no newline is seen while the run is live; the log is the guest's bytes exactly" \
    "$?|$(grep -c '^NO-PROMPT\|^NOT-LIVE' "$WORK/prompt.out")|$(cat "$WORK/prompt.bytes")|$(grep -c CHILD-DONE "$WORK/prompt.out")" \
    '0|0| U P \r \n F S 0 : \ > |1'

echo "=== common-test.sh: a packet capture on the guest's NIC (test_add_net_dump) ==="
# Booted, a -object filter-dump on net0 from QEMU's start; pooled, the same
# filter added to the leased guest's net0 over QMP before the run and removed
# when it stops -- a filter lives outside the snapshot, so one left behind
# would keep writing into the next lease.
printf 'echo hi\n' > "$WORK/child-dump.nsh"
cat > "$WORK/child-dump.sh" <<EOF
#!/bin/bash
source '$SCRIPT_DIR/common-test.sh'
TEST_ARCH=X64
_test_pool_exec() { case "\$2" in axl-pool-run.nsh) printf 'UP\r\n' >> "\$AXL_POOL_SERIAL"; exec sleep 30 ;; esac; return 0; }
_test_pool_qmp() { printf '%s\n' "\$*" >> '$WORK/dump-qmp.log'; [[ "\$2" == object-add ]] && echo '{}' || echo '""'; }
test_setup
test_use_nsh
test_build_image
test_build_qemu_cmd
test_add_net_dump "$WORK/cap.pcap"
echo "CMD=\${#TEST_QEMU_CMD[@]}"
test_run_background
test_wait_boot UP 10 || echo NO-UP
test_guest_stop
echo CHILD-DONE
EOF
chmod +x "$WORK/child-dump.sh"
: > "$WORK/stub.log"; : > "$WORK/serial.log"; : > "$WORK/dump-qmp.log"
AXL_POOL_QMP="$WORK/qmp.sock" AXL_POOL_CLASS=standard AXL_TEST_TIMING_LOG="$WORK/dump.timing" \
    timeout 60 "$WORK/child-dump.sh" > "$WORK/dump.out" 2>&1
same "pooled: no QEMU argument; the filter added over QMP before the run, removed at the stop" \
    "$?|$(grep -c '^CMD=0$' "$WORK/dump.out")|$(cat "$WORK/dump-qmp.log")|$(grep -c CHILD-DONE "$WORK/dump.out")" \
    "0|1|$WORK/qmp.sock object-del {\"id\": \"axl_dump0\"}
$WORK/qmp.sock object-add {\"qom-type\": \"filter-dump\", \"id\": \"axl_dump0\", \"netdev\": \"net0\", \"file\": \"$WORK/cap.pcap\"}
$WORK/qmp.sock object-del {\"id\": \"axl_dump0\"}|1"
# A foreground run, then the test exits (no test_guest_stop): removed by
# test_cleanup.
: > "$WORK/dump-qmp.log"; : > "$WORK/serial.log"
sed -e 's/^test_run_background$/test_run_foreground 10 > \/dev\/null/' -e 's/^test_wait_boot UP 10.*$/exit 0/' \
    -e 's/; exec sleep 30 ;;/ ;;/' \
    "$WORK/child-dump.sh" > "$WORK/child-dumpx.sh"
chmod +x "$WORK/child-dumpx.sh"; cp "$WORK/child-dump.nsh" "$WORK/child-dumpx.nsh"
AXL_POOL_QMP="$WORK/qmp.sock" AXL_POOL_CLASS=standard AXL_TEST_TIMING_LOG="$WORK/dumpx.timing" \
    timeout 60 "$WORK/child-dumpx.sh" > "$WORK/dumpx.out" 2>&1
same "a foreground run, then exit: the capture removed on the way out" \
    "$?|$(grep -c 'object-del' "$WORK/dump-qmp.log")|$(grep -c 'object-add' "$WORK/dump-qmp.log")" "0|2|1"
# Booted (no lease): the -object on the command line.
same "booted: the filter-dump on net0 as a QEMU argument" \
    "$(env -u AXL_POOL_AGENT bash -c "source '$SCRIPT_DIR/common-test.sh'; TEST_ARCH=X64; test_setup > /dev/null; TEST_DISK=/x.img; test_build_qemu_cmd; test_add_net_dump /c.pcap; printf '%s\n' \"\${TEST_QEMU_CMD[@]: -2}\"" 2>/dev/null)" \
    "-object
filter-dump,id=axl_dump0,netdev=net0,file=/c.pcap"

echo "=== common-test.sh: test_use_nsh --keep-up (the guest stays up after the script) ==="
# Booted, test_use_nsh's startup.nsh ends with `reset -s` -- unless the test
# needs the guest to keep running after its script returns (a resident driver
# serving the host), when it ends at the Shell prompt, as a pooled guest stays
# up after the agent's run.
printf 'echo hi\n' > "$WORK/child-keep.nsh"
cat > "$WORK/child-keep.sh" <<EOF
#!/bin/bash
source '$SCRIPT_DIR/common-test.sh'
TEST_ARCH=X64
test_setup > /dev/null
test_use_nsh \$KEEP one
cat "\$TEST_STAGING/startup.nsh"
EOF
chmod +x "$WORK/child-keep.sh"
same "booted: the startup ends with reset -s" "$(env -u AXL_POOL_AGENT KEEP= "$WORK/child-keep.sh" 2>&1)" \
    "$(printf '@echo -off\nfs0:\ncd \\\nchild-keep.nsh one\nreset -s')"
same "booted, --keep-up: it ends at the Shell prompt" "$(env -u AXL_POOL_AGENT KEEP=--keep-up "$WORK/child-keep.sh" 2>&1)" \
    "$(printf '@echo -off\nfs0:\ncd \\\nchild-keep.nsh one')"

echo "=== common-test.sh: a pooled test's own QEMU arguments are its class's machine ==="
# A test that adds a device (TEST_QEMU_CMD after test_build_qemu_cmd, or an
# adder such as test_add_ipmi_bmc_sim_kcs) runs pooled only on a class whose
# machine is the standard guest plus exactly those arguments -- compared by
# run-qemu.sh's own machine check; any other lease refuses it, loudly.
printf 'echo hi\n' > "$WORK/child-dev.nsh"
cat > "$WORK/child-dev.sh" <<EOF
#!/bin/bash
source '$SCRIPT_DIR/common-test.sh'
TEST_ARCH=X64
test_setup
_test_pool_exec() { printf 'RAN\r\n' >> "\$AXL_POOL_SERIAL"; return 0; }
test_use_nsh
test_build_image
test_build_qemu_cmd
TEST_QEMU_CMD+=(\$CHILD_ADD)
test_run_foreground 10 > /dev/null
echo CHILD-RAN
EOF
chmod +x "$WORK/child-dev.sh"
DEVCLASS=$'--bridges\n--qemu-arg\n-device\n--qemu-arg\nipmi-bmc-sim,id=bmc0\n--nic-model\ne1000'
REFUSED="is not available on a pooled guest (its machine is fixed); this test cannot declare guest="
# devrun NAME CLASS_ARGS ADDED: the child under a lease of class `dev`.
devrun() {
    : > "$WORK/stub.log"
    : > "$WORK/serial.log"     # the earlier children's console is not this run's
    AXL_POOL_CLASS=dev AXL_POOL_CLASS_ARGS="$2" CHILD_ADD="$3" \
        AXL_TEST_TIMING_LOG="$WORK/$1.timing" timeout 60 "$WORK/child-dev.sh" > "$WORK/$1.out" 2>&1
    RC=$?
}
devrun devok "$DEVCLASS" "-device ipmi-bmc-sim,id=bmc0"
same "the class's machine: run pooled (the agent ran it)" \
    "$RC|$(grep -c CHILD-RAN "$WORK/devok.out")|$(grep -c '^RAN' "$WORK/serial.log")" "0|1|3"
devrun devother "$DEVCLASS" "-device ipmi-bmc-sim,id=bmc1"
same "another device: refused, the difference named" \
    "$RC|$(grep -F 'FAIL: child-dev.sh:' "$WORK/devother.out")" \
    "1|  FAIL: child-dev.sh: its own QEMU arguments (a machine that is not the dev class's: the run has qemu-arg=ipmi-bmc-sim,id=bmc1, the class qemu-arg=ipmi-bmc-sim,id=bmc0) $REFUSED"
devrun devstd $'--bridges\n--nic-model\ne1000' "-device ipmi-bmc-sim,id=bmc0"
same "a device on a standard lease: refused" \
    "$RC|$(grep -F 'FAIL: child-dev.sh:' "$WORK/devstd.out")" \
    "1|  FAIL: child-dev.sh: its own QEMU arguments (a machine that is not the dev class's: the run has qemu-arg=-device, the class nothing) $REFUSED"
devrun devnone "$DEVCLASS" ""
same "a device class leased by a test that adds nothing: refused" \
    "$RC|$(grep -F 'FAIL: child-dev.sh:' "$WORK/devnone.out")" \
    "1|  FAIL: child-dev.sh: the standard guest (a machine that is not the dev class's: the run has nothing, the class qemu-arg=-device) $REFUSED"
# A test that brings its own NIC boots with no standard one beside it: a
# pooled guest always has the agent's, so that is never the class's machine.
devrun devnic $'--bridges\n--qemu-arg\n-netdev\n--qemu-arg\nuser,id=u0\n--nic-model\ne1000' "-netdev user,id=u0"
same "its own NIC (no standard one): refused" \
    "$RC|$(grep -F 'FAIL: child-dev.sh:' "$WORK/devnic.out")" \
    "1|  FAIL: child-dev.sh: its own QEMU arguments (a machine that is not the dev class's: the run has nic=none, the class nic=e1000) $REFUSED"
AXL_POOL_CLASS=dev CHILD_ADD="-device ipmi-bmc-sim,id=bmc0" AXL_TEST_TIMING_LOG="$WORK/devnoargs.timing" \
    timeout 60 env -u AXL_POOL_CLASS_ARGS "$WORK/child-dev.sh" > "$WORK/devnoargs.out" 2>&1
RC=$?
same "no class options to compare with: refused" \
    "$RC|$(grep -F 'FAIL: child-dev.sh:' "$WORK/devnoargs.out")" \
    "1|  FAIL: child-dev.sh: its own QEMU arguments (the lease names no machine to compare them with) $REFUSED"

for LARCH in AARCH64 X64; do
echo "=== an $LARCH lease: the firmware's DEBUG output (its debug UART / debugcon) ==="
printf 'ASSERT [DxeCore] stale.c(1): before the run\r\n' > "$WORK/firmware-debug.log"
AXL_POOL_ARCH=$LARCH STUB_FWDEBUG='ASSERT [TcpDxe] LinkedList.c(594): during' \
    rq aa --arch "$LARCH" --serial-log "$WORK/aa.log" "$WORK/probe.efi"
same "$LARCH: the run's ASSERT after its output, as a booted run prints it; not one from before the run" \
    "$RC|$(out aa)" '0|RAN: probe.efi
[firmware-debug] ASSERT [TcpDxe] LinkedList.c(594): during'
same "...and this run's part kept beside --serial-log, where a booted run keeps it" \
    "$(tr -d '\r' < "$WORK/aa-firmware-debug.log" 2>/dev/null)" 'ASSERT [TcpDxe] LinkedList.c(594): during'
rm -f "$WORK/aa-firmware-debug.log"
AXL_POOL_ARCH=$LARCH STUB_FWDEBUG='Loading driver at 0x1 EntryPoint=0x2 probe.efi' \
    rq aaquiet --arch "$LARCH" "$WORK/probe.efi"
same "$LARCH: a run with no ASSERT prints nothing of it" "$RC|$(out aaquiet)" '0|RAN: probe.efi'
AXL_POOL_ARCH=$LARCH STUB_FWDEBUG='ASSERT [TcpDxe] LinkedList.c(594): during' \
    rq aanull --arch "$LARCH" --serial-log /dev/null "$WORK/probe.efi"
same "$LARCH --serial-log /dev/null: no place beside it for the debug log, and the run still prints" \
    "$RC|$(out aanull)" '0|RAN: probe.efi
[firmware-debug] ASSERT [TcpDxe] LinkedList.c(594): during'
rm -f "$WORK/firmware-debug.log" "$WORK/aanolog.timing"   # the timing log appends
AXL_POOL_ARCH=$LARCH rq aanolog --arch "$LARCH" "$WORK/probe.efi"
same "an $LARCH lease with no debug log: the run boots, saying why (never a blind pooled run)" \
    "$RC|$(out aanolog)|$(cat "$WORK/stub.log")|$(sed -n 's/^run-qemu: //p' "$WORK/aanolog.timing")" \
    "0|BOOTED|restore|booted inside a plain lease: the leased $LARCH guest has no firmware debug log ($WORK/firmware-debug.log)"
done
printf 'boot\r\n' > "$WORK/firmware-debug.log"
AXL_POOL_ARCH=AARCH64 STUB_APP_ECHO='Synchronous Exception at 0x000000005C5E1234' \
    STUB_FWDEBUG='  SP 0x1  ELR 0x2' rq aaexc --arch AARCH64 "$WORK/probe.efi"
same "an exception on the console: the run's debug UART after its output (the dump's registers)" \
    "$RC|$(out aaexc)" '0|RAN: probe.efi
Synchronous Exception at 0x000000005C5E1234
[firmware-debug]   SP 0x1  ELR 0x2'

echo "=== the knob unset: the same calls, through the default client axlvmpool (scripts/axl-common.sh) ==="
printf 'boot\r\n' > "$WORK/firmware-debug.log"
same "a run (restore, then the exec in the background: _rq_axlpool and the exec site)" \
    "$(both kn1 "$WORK/probe.efi")" "same"
same "a forward (_rq_axlpool qmp hostfwd_add)" "$(both kn2 --net --hostfwd auto:7000 "$WORK/probe.efi")" "same"
same "keys and a capture (_rq_pq: qmp send-key, screendump)" \
    "$(AXL_POOL_CLASS=gpu AXL_POOL_CLASS_ARGS=--gpu AXL_POOL_AGENT_LATENCY=firmware STUB_APP_ECHO=APP-READY \
        both kn3 --screenshot "$WORK/kn.ppm" --sendkey-after APP-READY --sendkey-settle 0 \
        --sendkey "a" "$WORK/probe.efi")" "same"

echo "=== a lease whose agent is on a SOCKET (a serial-only class: no TCP agent) ==="
# A resident agent reached on the serial channel alone gives the lease
# AXL_POOL_AGENT_SOCKET and no AXL_POOL_AGENT: still a lease -- the run is
# pooled, never a boot beside the guest it holds.
( unset AXL_POOL_AGENT; export AXL_POOL_AGENT_SOCKET="$WORK/agent.sock"; rq sock "$WORK/probe.efi" )
same "run-qemu.sh in a lease whose agent is on a socket: pooled" "$(timing sock)" \
'TIMING: run-qemu mode=pooled guest=S boot=- restore=S rc=0'
same "common-test.sh's _test_pooled: a socket agent is a lease; no agent at all is none" \
    "$(env -u AXL_POOL_AGENT AXL_POOL_AGENT_SOCKET=/x bash -c "source '$SCRIPT_DIR/common-test.sh'; _test_pooled && echo lease || echo none" 2>/dev/null)|$(env -u AXL_POOL_AGENT -u AXL_POOL_AGENT_SOCKET bash -c "source '$SCRIPT_DIR/common-test.sh'; _test_pooled && echo lease || echo none" 2>/dev/null)" \
    "lease|none"

echo "=== a class whose NICs are its own (TEST_POOL_OWN_NICS) ==="
# A class that defines its NIC set itself (axlvmpool.toml `nics`: the
# off-network sshd boots) names no NIC option a run could compare: the test
# adds no NIC argument and says so, and the machine check compares the rest.
# Without the flag the same lease refuses the test -- its standard NIC is a
# machine the class is not.
mc() {   # mc OWN -> the machine check's verdict: ok, or the refusal's words
    env -u AXL_POOL_AGENT AXL_POOL_AGENT_SOCKET=/x AXL_POOL_CLASS=sshd_x \
        AXL_POOL_CLASS_ARGS=$'--no-ps2\n--bridges' TEST_POOL_OWN_NICS="$1" \
        bash -c "source '$SCRIPT_DIR/common-test.sh'; TEST_ARCH=X64; TEST_QEMU_CMD=(); _test_pool_machine_check && echo ok" 2>&1 \
        | sed -n 's/^  FAIL: [^:]*: //p; /^ok$/p'
}
same "own NICs: the standard machine less its NIC is the class's -- the check passes" "$(mc 1)" "ok"
same "...and without the flag, refused: the standard NIC is not the class's" \
    "$(mc 0 | grep -c 'is not available on a pooled guest')" "1"

printf 'run-qemu-pooled: %d passed, %d failed\n' "$PASS" "$FAIL"
[[ $FAIL -eq 0 && $PASS -gt 0 ]]
