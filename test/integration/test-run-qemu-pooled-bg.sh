#!/bin/bash
# test-meta: arch=none needs=python3 est=123 local-only=0 guest=none
# guest=none: harness test: run-qemu.sh's pooled --background mode and its
#   booted fallbacks, against a stub pool CLI and stub QEMU.
# test-run-qemu-pooled-bg.sh -- scripts/run-qemu.sh's pooled --background
# run (its header, "Pooled mode"; docs/AXL-Test-Guest-Pool-Design.md §6.9),
# host-only. The rest of pooled mode is test-run-qemu-pooled.sh's; the two
# share their fake lease and stubs (lib/run-qemu-pooled-lib.sh). Split from
# it so neither runs near CI's per-test limit.
# Pinned, exactly:
#   - the console handed to a Shell (`axlpool console`), the share found in
#     THAT Shell's mapping table, the run's script typed there by full path;
#     the calls in order, the typed bytes and the script exactly;
#   - a --serial-socket client's reads and writes byte for byte, as QEMU's
#     socket: half-close, a stale socket file, a path with a space, the last
#     bytes at a kill;
#   - the stand-in's end (the hand-over over, a reset, --timeout rc 124), and
#     kill -9 / TERM leaving nothing of the run, a client connected or not;
#   - every pool failure before or after the hand-over boots the run, said,
#     the guest restored again once the console was handed over;
#   - the lease's live-run marker: one run at a time, a stale marker ignored,
#     two callers at once, common-test.sh refusing to restore under it;
#   - --hostfwd: the forward added before the console is handed over, the
#     HOSTFWD_<G>= line where a booted run prints it; a refused one fails the
#     run (exit 1, no QEMU_PID=, the lease free); a pool failure after it
#     restores once more and boots on the same port.
#
# Host-only: no guest boots.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"
source "$SCRIPT_DIR/lib/run-qemu-pooled-lib.sh"
RQ=("$PROJECT_DIR/scripts/run-qemu.sh" --timeout 20)

echo "=== --background on a lease: the console handed to a Shell, the run's script typed there ==="
# A booted --background run leaves a Shell at the console after its script and
# takes typed input (QEMU's serial: --serial-socket, else its stdin). Pooled,
# the console is handed to a Shell (`axlpool console`), the share found in
# THAT Shell's mapping table by the device path the agent's `map -sfo` gives
# it, and the run's script typed there by full path. QEMU_PID= is the run's
# stand-in (`axlpool console --watch`): it ends when the hand-over does, and
# killing it ends the run. GUEST_QEMU_PID= is the QEMU to sample.
# bgwait COND: up to 5 s for COND (a shell test, eval'd).
bgwait() { local i; for ((i = 0; i < 100; i++)); do eval "$1" && return 0; sleep 0.05; done; return 1; }
# bgclean NAME: the run's output with its stand-in pid as P and temp dir as T.
bgclean() {
    local p t
    p=$(sed -n 's/^QEMU_PID=//p' "$WORK/$1.out")
    t=$(sed -n 's/^TMPDIR=//p' "$WORK/$1.out")
    sed -e "s|^QEMU_PID=${p:-NONE}\$|QEMU_PID=P|" -e "s|${t:-NONE}|T|g" "$WORK/$1.out"
}
# clientout FILE: what a socket client read, escapes and CRs dropped.
clientout() { axl_strip_escapes "$1" | tr -d '\r'; }
source "$PROJECT_DIR/scripts/axl-common.sh"
rm -f "$WORK/type.fail"
: > "$WORK/typed.bin"
# Earlier output in the lease's serial log, as a lease that served runs
# before has: the hand-over must watch, and the client read, from the
# run's own offset -- with an empty log that offset is 0, and a bridge that
# streamed from byte 0 would read the same.
printf 'EARLIER-RUN-OUTPUT\r\nRAN: earlier\r\nAXL-AGENT-CONSOLE-END\r\n' >> "$WORK/serial.log"
pre=$(stat -c %s "$WORK/serial.log")
same "the lease's serial log holds earlier output (a control for the offset checks below)" \
    "$([[ "$pre" -gt 0 ]] && echo earlier)" "earlier"
# Its lifetime (--timeout) a backstop only: this case ends the run itself
# (the hand-over over, below), and its steps -- a booted run beside it among
# them -- took over the 20 s the other runs get with four copies of this test
# at once; the run then ended at its own bound (rc 124), not where the case
# ends it.
AXL_RQPOOL_RUN="bg-$$" rq bg --background --timeout 300 --serial-socket "$WORK/bg.sock" "$WORK/probe.efi" one two
BG_PID=$(sed -n 's/^QEMU_PID=//p' "$WORK/bg.out")
same "exit 0; a booted --background run's lines: the stand-in, the guest's QEMU, the socket" \
    "$RC|$(bgclean bg)" \
"0|QEMU_PID=P
GUEST_QEMU_PID=$IDLE_PID
SERIAL_LOG=T/serial.log
SERIAL_SOCKET=$WORK/bg.sock
TMPDIR=T"
same "...and the stand-in is running" "$(kill -0 "${BG_PID:-0}" 2>/dev/null && echo alive)" "alive"
same "...and its processes carry the run's mark (a control for the check at its end)" \
    "$([[ $(rqpool_procs "AXL_RQPOOL_RUN=bg-$$" | wc -l) -ge 3 ]] && echo marked)" "marked"
bgwait 'grep -q "^console --watch" "$WORK/stub.log"'
# The lease is fresh (its guest-used mark not set): no restore first.
same "a fresh lease, so no restore: the share's device path asked, the console handed over, the script typed, the hand-over watched" \
    "$(cat "$WORK/stub.log")" \
"exec --timeout 30 -- map -sfo
console --timeout 60
type
console --watch --since $pre --timeout 300"
RQN=$(cd "$WORK/lease" && ls -d rq-* 2>/dev/null)
same "typed: the script's full path on the console Shell's own volume for the share (FS2:), and CR" \
    "$(od -An -c "$WORK/typed.bin" | tr -s ' ')" \
    "$(printf 'FS2:\\lease-1\\%s\\run-qemu.nsh\r' "$RQN" | od -An -c | tr -s ' ')"
same "the script: that volume and directory, its path, the probe, the sentinel, the app" \
    "$(cat "$WORK/script.nsh" 2>/dev/null)" \
"@echo -off
FS2:
cd \\lease-1\\$RQN
set -v path FS2:\\lease-1\\$RQN\\efi\\tools\\;FS2:\\lease-1\\$RQN\\efi\\boot\\;FS2:\\lease-1\\$RQN\\
if not exist FS2:\\lease-1\\$RQN\\probe.efi then
  echo AXL-POOL-NO-APP
endif
echo ___AXL_APP_OUTPUT_BEGIN___
probe.efi one two
@cd ."
# A client of the socket: the console from the hand-over on (as a booted
# guest's waits for its client), and what it writes typed, byte for byte.
mkfifo "$WORK/bgc.in"
exec 8<>"$WORK/bgc.in"
socat - "UNIX-CONNECT:$WORK/bg.sock" < "$WORK/bgc.in" > "$WORK/bgc.out" 2>&1 &
BGC_PID=$!
bgwait 'grep -q "RAN: probe.efi one two" "$WORK/bgc.out"'
same "the socket's client reads the console from the hand-over on, exactly" "$(clientout "$WORK/bgc.out")" \
"AXL-AGENT-CONSOLE
UEFI Interactive Shell v2.2
Mapping table
      FS1: Alias(s):F1:
          VenHw(DISK)
      FS2: Alias(s):F2:
          VenHw(SHARE)
Shell> FS2:\\lease-1\\$RQN\\run-qemu.nsh
___AXL_APP_OUTPUT_BEGIN___
RAN: probe.efi one two"
: > "$WORK/typed.bin"
printf '\003echo hi\r' >&8
bgwait '[[ $(stat -c %s "$WORK/typed.bin") -ge 9 ]]'
same "the client's bytes typed into the guest, unchanged and in order (a Ctrl-C first)" \
    "$(od -An -tx1 "$WORK/typed.bin" | tr -s ' ')" "$(printf '\003echo hi\r' | od -An -tx1 | tr -s ' ')"
# While it is live, a pooled call would restore the guest under it: it boots.
# (The marker names the run's owner, which outlives the stand-in.)
booted bglive2 "an earlier --background run holds the leased guest (pid $(cut -d" " -f1 "$WORK/lease/.rq-bg-live"))" "$WORK/probe.efi"
# The hand-over over (a typed `exit`, a reset, QEMU gone): the stand-in ends,
# and with it the socket's client, the run's TIMING line and its temp dir.
BG_TMP=$(sed -n 's/^TMPDIR=//p' "$WORK/bg.out")
printf 'AXL-AGENT-CONSOLE-END\r\n' >> "$WORK/serial.log"
bgwait '! kill -0 "$BG_PID" 2>/dev/null && ! kill -0 "$BGC_PID" 2>/dev/null && [[ ! -e "$BG_TMP" ]]'
exec 8>&-
same "the hand-over over: stand-in and client gone, the temp dir removed, the lease free again" \
    "${BG_PID:+ran}${BG_TMP:+:tmp} $(kill -0 "$BG_PID" 2>/dev/null && echo standin) $(kill -0 "$BGC_PID" 2>/dev/null && echo client) $([[ -e "$BG_TMP" ]] && echo tmp) $([[ -e "$WORK/lease/.rq-bg-live" ]] && echo marker)" \
    "ran:tmp    "
same "...and its TIMING line: pooled, no restore (restore=-), rc 0" "$(timing bg)" \
    'TIMING: run-qemu mode=pooled guest=S boot=- restore=- rc=0'
# Every process of the run (each carries the mark its run-qemu.sh was given)
# ended with it -- the typing loop's read of the socket's FIFO too: one that
# held the FIFO open itself never read EOF, and lived on at ppid 1 with its
# owner and bridge waiting on it.
bgwait '[[ -z "$(rqpool_procs "AXL_RQPOOL_RUN=bg-$$")" ]]'
same "...and nothing of the run left: its owner, the socket's bridge, the typing loop" \
    "$(for p in $(rqpool_procs "AXL_RQPOOL_RUN=bg-$$"); do tr '\0' ' ' 2>/dev/null < "/proc/$p/cmdline" | cut -c1-60; echo; done | grep -v '^$')" ""

# No socket: the console written to SERIAL_LOG as it comes (a booted run's
# serial file), from the hand-over on. Killed (kill -9, as callers end a
# booted guest): nothing of the run is left, and its TIMING line says so.
mark="RQPOOL_BG_$$"
env "$mark=1" AXL_TEST_TIMING_LOG="$WORK/bgk.timing" timeout 60 "${RQ[@]}" --background \
    --serial-log "$WORK/bgk.log" "$WORK/probe.efi" > "$WORK/bgk.out" 2>&1
RC=$?
BGK_PID=$(sed -n 's/^QEMU_PID=//p' "$WORK/bgk.out")
same "no socket: exit 0, the caller's --serial-log named" "$RC|$(bgclean bgk)" \
"0|QEMU_PID=P
GUEST_QEMU_PID=$IDLE_PID
SERIAL_LOG=$WORK/bgk.log
TMPDIR=T"
bgwait 'grep -q "RAN: probe.efi" "$WORK/bgk.log"'
same "...the console in it from the hand-over on, as it comes" "$(clientout "$WORK/bgk.log" | tail -2)" \
'___AXL_APP_OUTPUT_BEGIN___
RAN: probe.efi'
same "...whose run is live (a control for the check below)" \
    "$([[ $(grep -l "$mark=1" /proc/[0-9]*/environ 2>/dev/null | wc -l) -gt 0 ]] && echo live)" "live"
kill -9 "$BGK_PID" 2>/dev/null
bgwait '[[ $(grep -l "$mark=1" /proc/[0-9]*/environ 2>/dev/null | wc -l) == 0 ]]'
same "killed: no process of the run left" "$(grep -l "$mark=1" /proc/[0-9]*/environ 2>/dev/null | wc -l)" "0"
same "...its TIMING line: rc 137" "$(timing bgk)" \
    'TIMING: run-qemu mode=pooled guest=S boot=- restore=S rc=137'
same "...and the caller's --serial-log kept" "$(clientout "$WORK/bgk.log" | tail -1)" "RAN: probe.efi"

# A refused type while the run is live (the lease taken back): the run is
# over -- the stand-in ends, as a booted guest's QEMU going would -- and why
# is said on the TIMING channel.
rq bgt --background --serial-socket "$WORK/bgt.sock" "$WORK/probe.efi"
BGT_PID=$(sed -n 's/^QEMU_PID=//p' "$WORK/bgt.out")
socat - "UNIX-CONNECT:$WORK/bgt.sock" < <(sleep 0.3; touch "$WORK/type.fail"; printf 'x'; sleep 3) > /dev/null 2>&1 &
bgwait '! kill -0 "$BGT_PID" 2>/dev/null'
same "a refused type ends the run, said" \
    "$(kill -0 "$BGT_PID" 2>/dev/null && echo alive)|$(grep -c '^run-qemu: pooled --background run: could not type into the guest (exit 1: axlpool type: permission: no held lease L1 with that restore token); the run is over$' "$WORK/bgt.timing")" \
    "|1"
rm -f "$WORK/type.fail"
bgwait '[[ ! -e "$WORK/lease/.rq-bg-live" ]]'

# A pool failure before the hand-off boots the run, as in the foreground.
# bgfail NAME REASON ARGS...: the run booted (the stub QEMU's QEMU_PID=), the
# reason said.
bgfail() {
    local name="$1" reason="$2"
    shift 2
    rq "$name" --background "$@" "$WORK/probe.efi"
    same "--background, a pool failure boots: $reason" \
        "$RC|$(grep -c '^QEMU_PID=' "$WORK/$name.out")|$(grep -cxF "run-qemu: booted inside a plain lease: $reason" "$WORK/$name.timing")" \
        "0|1|1"
    # Whatever ran -- the booted guest, or a stand-in if the run wrongly
    # pooled -- ends here, so it cannot hold the lease for the next case.
    kill "$(sed -n 's/^QEMU_PID=//p' "$WORK/$name.out")" 2>/dev/null
    bgwait '[[ ! -e "$WORK/lease/.rq-bg-live" ]]'
}
STUB_MAP_RC=1 bgfail bgmap "the agent could not list its volumes (map -sfo, exit 1)"
STUB_SHARE_DP='VenHw(ELSEWHERE)' bgfail bgdp \
    "the console's Shell mapped no volume at the share's device path (VenHw(ELSEWHERE))"
STUB_CONSOLE_RC=77 bgfail bgcon \
    "the pool could not hand the console to a Shell (exit 77: axlpool console: the agent answered 404 '' (it predates protocol 4: rebuild the agent))"
# restored NAME N: the run's restores (the first; then one more once the
# console had been handed over, so the app is not left running on the guest
# beside the boot), and the last pool call.
restored() {
    same "$1: restores, and the last pool call" \
        "$(grep -c '^restore$' "$WORK/stub.log")|$(tail -1 "$WORK/stub.log")" "$2"
}
restored "a failure before the hand-over (bgcon): no second restore" "1|console --timeout 60"
STUB_TYPE_RC=1 bgfail bgtyp \
    "could not type the run's script at the console's Shell (exit 1: axlpool type: permission: no held lease L1 with that restore token)"
STUB_APP_MISSING=1 bgfail bgapp "the guest did not find probe.efi in its run directory"
restored "the no-app probe after the hand-over: the guest restored again" "2|restore"
STUB_SILENT=1 bgfail bgsil "no sentinel on the console within 1 s of typing the run's script" --boot-timeout 1
restored "no sentinel after the hand-over: the guest restored again" "2|restore"
# Booted, GUEST_QEMU_PID= is QEMU itself -- QEMU_PID= is its `timeout`
# wrapper, which reads ~0% CPU whatever the guest does.
AXL_RUN_QEMU_POOL=0 STUB_QEMU_LINGER=5 rq bgboot --background "$WORK/probe.efi"
gp=$(sed -n 's/^GUEST_QEMU_PID=//p' "$WORK/bgboot.out")
qp=$(sed -n 's/^QEMU_PID=//p' "$WORK/bgboot.out")
same "booted --background: GUEST_QEMU_PID= is the QEMU process, not QEMU_PID='s wrapper" \
    "$([[ -n "$gp" && "$gp" != "$qp" ]] && echo distinct)|$(tr '\0' ' ' < "/proc/${gp:-0}/cmdline" 2>/dev/null | grep -c "$WORK/stub/qemu-system-x86_64")" \
    "distinct|1"
kill "$qp" 2>/dev/null
# ...and when the `timeout`'s child has not exec'd yet as the launcher asks.
# With no forward the launcher looks ~0.2 s after launch, early enough to
# find `timeout`'s fork still named `timeout`: taken for a `timeout` to
# descend through, it led to a child of a process about to become QEMU,
# which forks nothing -- and GUEST_QEMU_PID= went missing, silently. The
# stand-in `timeout` (a script named timeout, first on PATH, so its comm is
# `timeout`) forks a child that waits 1.5 s without forking before it execs
# QEMU; any other command it runs as the real one.
mkdir -p "$WORK/tstub"
mkfifo "$WORK/tstub.fifo"
cat > "$WORK/tstub/timeout" <<EOF
#!/bin/bash
[[ " \$* " == *"/qemu-system-"* ]] || exec $(command -v timeout) "\$@"
while [[ "\${1:-}" == -* ]]; do case "\$1" in -s|-k) shift 2 ;; *) shift ;; esac; done
shift
( read -r -t 1.5 _ <> "$WORK/tstub.fifo"; exec "\$@" ) &
c=\$!
trap 'kill -TERM "\$c" 2>/dev/null' TERM INT HUP
while :; do wait "\$c"; rc=\$?; kill -0 "\$c" 2>/dev/null || exit "\$rc"; done
EOF
chmod +x "$WORK/tstub/timeout"
PATH="$WORK/tstub:$PATH" AXL_RUN_QEMU_POOL=0 STUB_QEMU_LINGER=5 rq bgslow --background "$WORK/probe.efi"
gp=$(sed -n 's/^GUEST_QEMU_PID=//p' "$WORK/bgslow.out")
qp=$(sed -n 's/^QEMU_PID=//p' "$WORK/bgslow.out")
same "booted --background, a timeout slow to exec QEMU: GUEST_QEMU_PID= still names the QEMU" \
    "$RC|$(tr '\0' ' ' < "/proc/${qp:-0}/cmdline" 2>/dev/null | grep -c "$WORK/tstub/timeout")|$([[ -n "$gp" && "$gp" != "$qp" ]] && echo distinct)|$(tr '\0' ' ' < "/proc/${gp:-0}/cmdline" 2>/dev/null | grep -c "$WORK/stub/qemu-system-x86_64")" \
    "0|1|distinct|1"
kill "$qp" 2>/dev/null
# A signal to the owner before the hand-over ends the guest, even when the
# TERM it passes to the guest's `timeout` is lost -- as one landing in that
# fork's pre-exec span is (it runs the owner's own trap there, see the
# owner's axl_trap_exit). The stand-in `timeout` (first on PATH) loses every
# TERM for its first ~1.6 s, names its parent (the owner) once it does, then
# execs the real one. One TERM, sent once, left the guest to its 30 s linger.
# The launcher is held 3 s before its hand-over (AXL_RQ_TEST_HANDOVER_DELAY),
# so the signal lands before it: a loaded host once let the hand-over come
# first, and a signal after it rightly leaves the guest to its caller.
mkdir -p "$WORK/lstub"
mkfifo "$WORK/lstub.fifo"
cat > "$WORK/lstub/timeout" <<EOF
#!/bin/bash
[[ " \$* " == *"/qemu-system-"* ]] || exec $(command -v timeout) "\$@"
trap ':' TERM
echo "\$PPID" > "$WORK/lstub.ready"
for (( i = 0; i < 8; i++ )); do read -r -t 0.2 _ <> "$WORK/lstub.fifo"; done
trap - TERM
exec $(command -v timeout) "\$@"
EOF
chmod +x "$WORK/lstub/timeout"
lguest() { rqpool_procs "AXL_RQPOOL_RUN=bglost-$$" | while read -r p; do
    grep -qsF "$WORK/stub/qemu-system-" "/proc/$p/cmdline" && echo "$p"; done; }
AXL_RQPOOL_RUN="bglost-$$" PATH="$WORK/lstub:$PATH" AXL_RUN_QEMU_POOL=0 AXL_RQ_TEST_HANDOVER_DELAY=3 STUB_QEMU_LINGER=30 \
    rq bglost --background "$WORK/probe.efi" &
rqp=$!
# Up to 30 s: a booted run's start to its guest's fork, under load.
for (( k = 0; k < 300; k++ )); do [[ -s "$WORK/lstub.ready" ]] && break; sleep 0.1; done
kill -TERM "$(cat "$WORK/lstub.ready" 2>/dev/null)" 2>/dev/null
wait "$rqp"
# Up to 10 s for the guest's end: the stand-in holds the TERMs ~1.6 s; one
# that kept the guest lives its 30 s.
for (( k = 0; k < 100; k++ )); do [[ -z "$(lguest)" ]] && break; sleep 0.1; done
same "booted --background, the owner signalled before the hand-over, its TERM to the guest lost: the guest ends" \
    "$([[ -s "$WORK/lstub.ready" ]] && echo signalled)|$(lguest | wc -l)" "signalled|0"
for p in $(rqpool_procs "AXL_RQPOOL_RUN=bglost-$$"); do kill -KILL "$p" 2>/dev/null; done
# ...and a guest deaf to TERM for good is KILLed, its whole process group
# (the real `timeout` leads one, QEMU in it). This stand-in leads its own
# (setsid) and runs QEMU there with TERM ignored, which QEMU inherits.
mkdir -p "$WORK/dstub"
cat > "$WORK/dstub/timeout" <<EOF
#!/bin/bash
[[ " \$* " == *"/qemu-system-"* ]] || exec $(command -v timeout) "\$@"
echo "\$PPID" > "$WORK/dstub.ready"
exec setsid bash -c 'trap "" TERM
while [[ "\${1:-}" == -* ]]; do case "\$1" in -s|-k) shift 2 ;; *) shift ;; esac; done
shift
"\$@"' timeout "\$@"
EOF
chmod +x "$WORK/dstub/timeout"
dguest() { rqpool_procs "AXL_RQPOOL_RUN=bgdeaf-$$" | while read -r p; do
    grep -qsF "$WORK/stub/qemu-system-" "/proc/$p/cmdline" && echo "$p"; done; }
AXL_RQPOOL_RUN="bgdeaf-$$" PATH="$WORK/dstub:$PATH" AXL_RUN_QEMU_POOL=0 AXL_RQ_TEST_HANDOVER_DELAY=3 STUB_QEMU_LINGER=30 \
    rq bgdeaf --background "$WORK/probe.efi" &
rqp=$!
# Up to 30 s: a booted run's start to its guest's fork, under load.
for (( k = 0; k < 300; k++ )); do [[ -s "$WORK/dstub.ready" ]] && break; sleep 0.1; done
kill -TERM "$(cat "$WORK/dstub.ready" 2>/dev/null)" 2>/dev/null
wait "$rqp"
# The KILL is due 5 s after the signal: up to 15 s for the guest's end.
for (( k = 0; k < 150; k++ )); do [[ -z "$(dguest)" ]] && break; sleep 0.1; done
same "booted --background, the owner signalled before the hand-over, the guest deaf to TERM: KILLed, all of it" \
    "$([[ -s "$WORK/dstub.ready" ]] && echo signalled)|$(dguest | wc -l)" "signalled|0"
for p in $(rqpool_procs "AXL_RQPOOL_RUN=bgdeaf-$$"); do kill -KILL "$p" 2>/dev/null; done
# A booted --background guest that ends during the launch -- QEMU refusing a
# hostfwd, on its serial log in TMPDIR (no --serial-log) -- leaves the dir to
# the launcher until it is done with it: the refusal is reported, exit 1.
# The owner removed the dir once the guest was gone and its timing watcher
# stopped (~1 s), so a launcher slower than that to read the log -- a loaded
# host -- read none and handed over a dead guest, exit 0. The seam (the first
# tick of the launcher's hostfwd wait, its `grep -qa` of the refusal, through
# BASH_ENV) is that slow launcher: it waits up to 4 s for TMPDIR to go, and
# says what it saw. The run asks for a forward: a refusal needs one, and a
# run with none has no hostfwd wait to slow down.
cat > "$WORK/slow-launcher-seam.sh" <<'SEAM'
grep() {
    if [[ -n "${SEAM_MARK:-}" && ! -e "$SEAM_MARK" && "${1:-}" == -qa \
          && "${2:-}" == "Could not set up host forwarding rule" ]]; then
        local i
        for (( i = 0; i < 40; i++ )); do [[ -d "$TMPDIR" ]] || break; sleep 0.1; done
        if [[ -d "$TMPDIR" ]]; then echo kept > "$SEAM_MARK"; else echo gone > "$SEAM_MARK"; fi
    fi
    command grep "$@"
}
SEAM
mkdir -p "$WORK/bgref"
BASH_ENV="$WORK/slow-launcher-seam.sh" SEAM_MARK="$WORK/bgref.mark" \
    AXL_QEMU_TMPDIR="$WORK/bgref" AXL_RUN_QEMU_POOL=0 \
    STUB_QEMU_REFUSE="qemu-system-x86_64: -netdev user,id=net0,hostfwd=tcp::18000-:7000: Could not set up host forwarding rule 'tcp::18000-:7000'" \
    rq bgref --background --net --hostfwd auto:7000 "$WORK/probe.efi"
same "booted --background, the guest gone at its launch: TMPDIR kept for a slow launcher, its refusal read, exit 1" \
    "$(cat "$WORK/bgref.mark" 2>/dev/null)|$RC|$(grep -cxF 'ERROR: run-qemu.sh --background — QEMU refused its network device: a host port is already in use.' "$WORK/bgref.out")|$(grep -c '^QEMU_PID=' "$WORK/bgref.out")" \
    "kept|1|1|0"
for (( k = 0; k < 50; k++ )); do [[ -z "$(ls -A "$WORK/bgref")" ]] && break; sleep 0.1; done
same "...and its TMPDIR removed by its owner" "$(ls -A "$WORK/bgref")" ""

echo "=== booted --background: the hostfwd wait, only for a run that forwards ==="
# QEMU refuses its whole -netdev when one hostfwd cannot bind, so a launcher
# must not hand a guest over before that verdict. It waited for it (2 s at
# most) on every booted --background run, forwards or none -- a healthy
# guest with no forward paid the whole 2 s. Now only a run that forwards
# waits: until the refusal, QEMU's exit, or the bound. The poll seam
# (BASH_ENV: every bash of the run) logs a line per tick of that wait (its
# `grep -qa` of the refusal, the wait's alone) and per `pgrep -P PID`
# (qemu_child_pid's look for a child).
cat > "$WORK/poll-seam.sh" <<'SEAM'
grep() {
    if [[ -n "${SEAM_POLL_LOG:-}" && "${1:-}" == -qa \
          && "${2:-}" == "Could not set up host forwarding rule" ]]; then
        builtin printf 'tick\n' >> "$SEAM_POLL_LOG"
    fi
    command grep "$@"
}
pgrep() {
    if [[ -n "${SEAM_POLL_LOG:-}" && "${1:-}" == -P ]]; then
        builtin printf 'pgrep %s\n' "$2" >> "$SEAM_POLL_LOG"
    fi
    command pgrep "$@"
}
SEAM
# prq NAME ARGS...: a booted --background run under the poll seam.
prq() {
    local name="$1"
    shift
    : > "$WORK/$name.poll"
    BASH_ENV="$WORK/poll-seam.sh" SEAM_POLL_LOG="$WORK/$name.poll" AXL_RUN_QEMU_POOL=0 \
        rq "$name" --background "$@"
}
# ticks NAME: the run's hostfwd-wait ticks. bgpid NAME: its QEMU_PID=.
ticks() { grep -c '^tick$' "$WORK/$1.poll"; }
bgpid() { sed -n 's/^QEMU_PID=//p' "$WORK/$1.out"; }
BOUND=${AXL_HOSTFWD_WAIT_TICKS:-20}
# No forward: nothing can refuse, so no wait.
STUB_QEMU_LINGER=5 prq pnofwd "$WORK/probe.efi"
same "no host forward asked for: handed over with no hostfwd wait at all" \
    "$RC|$(ticks pnofwd)|$(grep -c '^QEMU_PID=' "$WORK/pnofwd.out")" "0|0|1"
kill "$(bgpid pnofwd)" 2>/dev/null
# A forward, QEMU alive and refusing nothing: the wait runs to its bound (so
# the seam counts ticks), then hands over.
STUB_QEMU_LINGER=5 prq pfwd --net --hostfwd auto:7000 "$WORK/probe.efi"
same "a forward asked for: waits out the bound, then hands over" \
    "$RC|$(ticks pfwd)|$(grep -c '^QEMU_PID=' "$WORK/pfwd.out")" "0|$BOUND|1"
kill "$(bgpid pfwd)" 2>/dev/null
# A forward the run's own --hostfwd did not add -- a --qemu-arg -netdev, in
# QEMU's keyval form, its JSON form ("hostfwd":), or inside a -readconfig
# file this script cannot see into -- waits just the same.
# qfwd NAME WHAT ARG...: the run, with ARG... as --qemu-args, waits out the bound.
qfwd() {
    local name="$1" what="$2" a qa=()
    shift 2
    for a in "$@"; do qa+=(--qemu-arg "$a"); done
    STUB_QEMU_LINGER=5 prq "$name" "${qa[@]}" "$WORK/probe.efi"
    same "a forward in a --qemu-arg ($what): waits out the bound, then hands over" \
        "$RC|$(ticks "$name")|$(grep -c '^QEMU_PID=' "$WORK/$name.out")" "0|$BOUND|1"
    kill "$(bgpid "$name")" 2>/dev/null
}
qfwd pqkv "keyval -netdev" -netdev "user,id=n9,hostfwd=tcp:127.0.0.1:1-:7000"
qfwd pqjson "JSON -netdev" -netdev '{"type":"user","id":"n9","hostfwd":[{"str":"tcp:127.0.0.1:1-:7000"}]}'
qfwd pqcfg "-readconfig" -readconfig "$WORK/none.cfg"
# A forward on a port another process LISTENs on: QEMU's bind fails, and its
# refusal comes after its start (0.5 s here) -- still read, exit 1, no guest
# handed over.
hport=""
axl_alloc_host_port hport
python3 -c 'import socket,sys,time
s=socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("0.0.0.0", int(sys.argv[1]))); s.listen(1); time.sleep(30)' "$hport" &
HOLDER=$!
for (( k = 0; k < 50; k++ )); do [[ -n "$(ss -Hltn "sport = :$hport" 2>/dev/null)" ]] && break; sleep 0.1; done
STUB_QEMU_START_DELAY=0.5 \
    STUB_QEMU_REFUSE="qemu-system-x86_64: -netdev user,id=net0,hostfwd=tcp::$hport-:7000: Could not set up host forwarding rule 'tcp::$hport-:7000'" \
    prq pheld --net --hostfwd "$hport:7000" "$WORK/probe.efi"
same "a forward on a port another process holds: the late refusal reported, exit 1, no QEMU_PID=" \
    "$RC|$(grep -cxF 'ERROR: run-qemu.sh --background — QEMU refused its network device: a host port is already in use.' "$WORK/pheld.out")|$(grep -c '^QEMU_PID=' "$WORK/pheld.out")" \
    "1|1|0"
kill "$HOLDER" 2>/dev/null
wait "$HOLDER" 2>/dev/null
# A guest dead at its start (a forward asked for, so there is a wait): the
# wait ends with it (a zombie `timeout` is gone), and qemu_child_pid looks
# for a child of that dead `timeout` once -- not five times over a second.
prq pdead --net --hostfwd auto:7000 "$WORK/probe.efi"
dp=$(bgpid pdead)
same "a guest dead at its start: the wait ends with it, one look for its child" \
    "$RC|$(( $(ticks pdead) < BOUND ))|$(grep -cxF "pgrep ${dp:-NONE}" "$WORK/pdead.poll")" "0|1|1"
# The same guest on a loaded host: it forked late and died between two of the
# launcher's looks for it, so no look saw it -- QEMU_PID= then named the owner,
# alive until the hand-over, and the wait ran to its bound. The hook holds the
# owner's fork past where those looks ended; the guest's `timeout` is still
# the QEMU_PID=, the owner's own record of its fork.
AXL_RQ_TEST_GUEST_FORK_DELAY=3 prq pdlate --net --hostfwd auto:7000 "$WORK/probe.efi"
dp=$(bgpid pdlate)
same "a guest forked late and dead at its start: still its own QEMU_PID=, the wait ends with it" \
    "$RC|$(( $(ticks pdlate) < BOUND ))|$(grep -cxF "pgrep ${dp:-NONE}" "$WORK/pdlate.poll")" "0|1|1"
# The owner stops the launcher's boot watcher (named in .timing.wpid) when
# its guest ends, and again before it removes TMPDIR, for a watcher started
# after that. The second stop read the same file and TERMed the same pid
# again -- by then possibly a stranger's. The seam (BASH_ENV: every bash of
# the run inherits it) logs each process's watcher stops, `kill -s TERM PID`
# being axl_timing_unwatch's alone; a pid TERMed twice by one process is the
# defect, and the control is that the owner stopped one at all.
cat > "$WORK/unwatch-seam.sh" <<'SEAM'
kill() {
    if [[ -n "${SEAM_LOG:-}" && "${1:-}" == -s && "${2:-}" == TERM ]]; then
        builtin printf '%s %s\n' "$BASHPID" "$3" >> "$SEAM_LOG"
    fi
    builtin kill "$@"
}
SEAM
mkdir -p "$WORK/bguw"
: > "$WORK/bguw.log"
BASH_ENV="$WORK/unwatch-seam.sh" SEAM_LOG="$WORK/bguw.log" \
    AXL_QEMU_TMPDIR="$WORK/bguw" AXL_RUN_QEMU_POOL=0 STUB_QEMU_LINGER=2 \
    rq bguw --background "$WORK/probe.efi"
for (( k = 0; k < 100; k++ )); do [[ -z "$(ls -A "$WORK/bguw")" ]] && break; sleep 0.1; done
same "booted --background: the owner stops the boot watcher once, never its pid twice" \
    "$RC|$(ls -A "$WORK/bguw")|$(wc -l < "$WORK/bguw.log")|$(sort "$WORK/bguw.log" | uniq -d | wc -l)" \
    "0||1|0"

echo "=== --background on a lease: its end, its edges and its guards ==="
# standins: this test's stand-ins still running.
standins() { local n; n=$(pgrep -fc "$WORK/axlpoo[l] console --watch" 2>/dev/null) || true; echo "${n:-0}"; }
# bgend NAME: end the run NAME started (its stand-in), and wait for its owner.
bgend() {
    kill "$(sed -n 's/^QEMU_PID=//p' "$WORK/$1.out")" 2>/dev/null
    bgwait '[[ ! -e "$WORK/lease/.rq-bg-live" ]]'
}
# timed NAME: its TIMING line written (the owner writes it as the run ends).
# ...and the run fully over: its owner gone, the marker with it.
timed() {
    bgwait "grep -q '^TIMING: run-qemu' '$WORK/$1.timing'"
    bgwait '[[ ! -e "$WORK/lease/.rq-bg-live" ]]'
}
same "(no stand-in left by the cases above)" "$(standins)" "0"

# The stand-in ends at --timeout with 124, as a booted guest's `timeout`
# ends it, and when the console shows an agent starting again (a reset).
rq bgto --background --timeout 2 "$WORK/probe.efi"
timed bgto
same "--timeout: the run ends at it, rc 124" "$(timing bgto)" \
    'TIMING: run-qemu mode=pooled guest=S boot=- restore=S rc=124'
# The run before is over when its owner is (the marker gone), not its stand-in.
bgwait '[[ ! -e "$WORK/lease/.rq-bg-live" ]]'
rq bgrs --background "$WORK/probe.efi"
printf 'AXL-AGENT-READY 4 127.0.0.1:1\r\n' >> "$WORK/serial.log"
timed bgrs
same "a reset (an agent starting again): the run ends, rc 0" "$(timing bgrs)" \
    'TIMING: run-qemu mode=pooled guest=S boot=- restore=S rc=0'

# A long mapping table -- ~200 KB past the share's rows, in the agent's
# `map -sfo` and in the console Shell's table: the share still found, and
# nothing in the pipeline killed by a reader that stopped early (SIGPIPE
# under pipefail would end run-qemu.sh silently).
STUB_TABLE_PAD=2000 rq bglong --background "$WORK/probe.efi"
bgwait 'grep -q "^console --watch" "$WORK/stub.log"'
same "a long mapping table: pooled, exit 0" \
    "$RC|$(grep -c '^QEMU_PID=' "$WORK/bglong.out")|$(grep -c '^console --watch' "$WORK/stub.log")" "0|1|1"
bgend bglong

# The run's socket never appearing (here: its directory does not exist)
# boots the run -- and the pooled attempt's owner ends its stand-in rather
# than leaving it to --timeout, and prints no TIMING line for it.
# The stand-in is gone BEFORE the boot (the owner is waited for), and the run
# is not held up: ~7 s (the 5 s socket wait, the boot); left running, the
# stand-in held it to its own --timeout (20 s here), 35 s.
t0=$SECONDS
rq bgab --background --serial-socket "$WORK/nodir/x.sock" "$WORK/probe.efi"
t1=$SECONDS
same "the socket never appeared: booted, said; the attempt's stand-in already gone, no pooled TIMING line" \
    "$(grep -cxF "run-qemu: booted inside a plain lease: the run's serial socket never appeared" "$WORK/bgab.timing")|$(standins)|$(grep -c 'mode=pooled' "$WORK/bgab.timing")|$(( t1 - t0 < 15 ))" \
    "1|0|0|1"
kill "$(sed -n 's/^QEMU_PID=//p' "$WORK/bgab.out")" 2>/dev/null

# Killed (kill -9) with a socket client connected: nothing typed after it,
# and no process of the run left -- socat, the tails, the typing loop.
mark="RQPOOL_BGS_$$"
env "$mark=1" AXL_TEST_TIMING_LOG="$WORK/bgs.timing" timeout 60 "${RQ[@]}" --background \
    --serial-socket "$WORK/bgs.sock" "$WORK/probe.efi" > "$WORK/bgs.out" 2>&1
BGS_PID=$(sed -n 's/^QEMU_PID=//p' "$WORK/bgs.out")
mkfifo "$WORK/bgs.in"
exec 7<>"$WORK/bgs.in"
socat - "UNIX-CONNECT:$WORK/bgs.sock" < "$WORK/bgs.in" > "$WORK/bgs.client" 2>&1 &
bgwait 'grep -q "RAN: probe.efi" "$WORK/bgs.client"'
same "...a client connected, and the run's processes live (a control for the checks below)" \
    "$([[ $(grep -l "$mark=1" /proc/[0-9]*/environ 2>/dev/null | wc -l) -ge 3 ]] && echo live)" "live"
: > "$WORK/typed.bin"
kill -9 "$BGS_PID"
printf 'late' >&7
# Read once nothing of the run is left -- a `type` in flight carries the mark
# too -- so no typing can follow the read (a fixed 1.5 s once stood here).
bgwait '[[ $(grep -l "$mark=1" /proc/[0-9]*/environ 2>/dev/null | wc -l) == 0 ]]'
same "killed with a client connected: what the client wrote after it is not typed" \
    "$(cat "$WORK/typed.bin")" ""
same "...and socat, the tails and the typing loop are gone" \
    "$(grep -l "$mark=1" /proc/[0-9]*/environ 2>/dev/null | wc -l)" "0"
exec 7>&-

# The socket as QEMU's: a client that half-closes (sends, then EOF) has what
# it sent typed and is disconnected, and the socket takes the next client,
# which reads the console from when it connected and types.
rq bgre --background --serial-socket "$WORK/bgre.sock" "$WORK/probe.efi"
: > "$WORK/typed.bin"
printf 'one' | timeout 5 socat -t 0.2 - "UNIX-CONNECT:$WORK/bgre.sock" > "$WORK/bgre.c1" 2>&1
bgwait '[[ "$(cat "$WORK/typed.bin")" == one ]]'
sleep 0.5
mkfifo "$WORK/bgre.in"
exec 6<>"$WORK/bgre.in"
socat - "UNIX-CONNECT:$WORK/bgre.sock" < "$WORK/bgre.in" > "$WORK/bgre.c2" 2>&1 &
sleep 0.5
printf 'LATER-OUTPUT\r\n' >> "$WORK/serial.log"
printf 'two' >&6
bgwait '[[ "$(cat "$WORK/typed.bin")" == onetwo ]] && grep -q LATER-OUTPUT "$WORK/bgre.c2"'
same "half-closed: typed, disconnected; the next client reads on from its connect and types" \
    "$(cat "$WORK/typed.bin")|$(grep -c 'LATER-OUTPUT' "$WORK/bgre.c2")|$(grep -c 'RAN: probe.efi' "$WORK/bgre.c2")" \
    "onetwo|1|0"
exec 6>&-
bgend bgre

# The live-run marker: a stale one -- its pid now some other process -- is
# ignored; two --background calls at once in one lease: exactly one pools.
echo "$IDLE_PID" > "$WORK/lease/.rq-bg-live"
rq bgstale --background "$WORK/probe.efi"
same "a stale marker (its pid not a stand-in): pooled" \
    "$RC|$(grep -c '^restore$' "$WORK/stub.log")|$(cat "$WORK/bgstale.timing" 2>/dev/null | grep -c 'holds the leased guest')" "0|1|0"
bgend bgstale
: > "$WORK/stub.log"
ccp=()
for n in 1 2; do
    AXL_TEST_TIMING_LOG="$WORK/bgcc$n.timing" timeout 60 "${RQ[@]}" --background "$WORK/probe.efi" \
        > "$WORK/bgcc$n.out" 2>&1 &
    ccp+=($!)
done
wait "${ccp[@]}"
same "two --background calls at once: one restores and pools, the other boots, saying why" \
    "$(grep -c '^restore$' "$WORK/stub.log")|$(cat "$WORK"/bgcc[12].timing 2>/dev/null | grep -c 'booted inside a plain lease: an earlier --background run holds the leased guest')" \
    "1|1"
bgend bgcc1
bgend bgcc2

# The guest's console log gone during the start: a pool failure, said --
# never a silent exit.
STUB_RM_SERIAL=1 rq bgnolog --background "$WORK/probe.efi"
same "the console log gone: booted, said" \
    "$RC|$(grep -c '^QEMU_PID=' "$WORK/bgnolog.out")|$(grep -c "^run-qemu: booted inside a plain lease: the leased guest's console log is gone" "$WORK/bgnolog.timing")" \
    "0|1|1"
restored "the console log gone after the hand-over: the guest restored again" "2|restore"
kill "$(sed -n 's/^QEMU_PID=//p' "$WORK/bgnolog.out")" 2>/dev/null
: > "$WORK/serial.log"

# run-qemu.sh killed (TERM, KILL) before the handover: the caller never got
# QEMU_PID=, so the run ends -- nothing of it left. (The hook holds the run
# just before the handover.)
# A socket file left at the path (a killed run's, here a dead listener's):
# removed first, so the run's own listener is what the client reaches.
socat UNIX-LISTEN:"$WORK/bgst.sock" - < /dev/null > /dev/null 2>&1 &
stp=$!
bgwait '[[ -S "$WORK/bgst.sock" ]]'
kill -9 "$stp" 2>/dev/null
wait "$stp" 2>/dev/null
same "(control) a stale socket file is there, no one listening" \
    "$([[ -S "$WORK/bgst.sock" ]] && echo file)|$(timeout 2 socat -u UNIX-CONNECT:"$WORK/bgst.sock" - < /dev/null > /dev/null 2>&1 || echo refused)" "file|refused"
rq bgst --background --serial-socket "$WORK/bgst.sock" "$WORK/probe.efi"
timeout 5 socat -u "UNIX-CONNECT:$WORK/bgst.sock" - > "$WORK/bgst.c" 2>&1 &
bgwait 'grep -q "RAN: probe.efi" "$WORK/bgst.c"'
same "a stale socket file: the client still connects and reads the console" \
    "$(grep -c 'RAN: probe.efi' "$WORK/bgst.c")|$(grep -c 'Connection refused' "$WORK/bgst.c")" "1|0"
bgend bgst
# ...and readiness is the kernel's LISTENING socket, never the file: a
# stale file the run cannot replace (its directory read-only) is no listener
# -- the run boots, said, rather than handing over a socket that refuses.
mkdir "$WORK/rosock"
socat UNIX-LISTEN:"$WORK/rosock/s" - < /dev/null > /dev/null 2>&1 &
stp=$!
bgwait '[[ -S "$WORK/rosock/s" ]]'
kill -9 "$stp" 2>/dev/null
wait "$stp" 2>/dev/null
chmod a-w "$WORK/rosock"
rq bgrost --background --serial-socket "$WORK/rosock/s" "$WORK/probe.efi"
chmod u+w "$WORK/rosock"
same "a stale socket file it cannot replace: booted, said (no hand-over of a dead socket)" \
    "$(grep -cxF "run-qemu: booted inside a plain lease: the run's serial socket never appeared" "$WORK/bgrost.timing")|$(standins)" \
    "1|0"
kill "$(sed -n 's/^QEMU_PID=//p' "$WORK/bgrost.out")" 2>/dev/null

# A Ctrl-C client, then at once a reader: the reader is served -- the typing
# (~0.2 s a call) never holds the socket shut -- and reads nothing from
# before it connected.
rq bgcr --background --serial-socket "$WORK/bgcr.sock" "$WORK/probe.efi"
: > "$WORK/typed.bin"
printf '\003' | timeout 5 socat -t 0.2 - "UNIX-CONNECT:$WORK/bgcr.sock" > /dev/null 2>&1
printf 'BEFORE-READER\r\n' >> "$WORK/serial.log"
mkfifo "$WORK/bgcr.in"
exec 5<>"$WORK/bgcr.in"
socat - "UNIX-CONNECT:$WORK/bgcr.sock" < "$WORK/bgcr.in" > "$WORK/bgcr.c2" 2>&1 &
sleep 1
printf 'AFTER-READER\r\n' >> "$WORK/serial.log"
bgwait 'grep -q AFTER-READER "$WORK/bgcr.c2"'
same "a Ctrl-C client then a reader at once: typed; the reader connects and reads only what followed" \
    "$(od -An -tx1 "$WORK/typed.bin" | tr -d ' ')|$(grep -c 'Connection refused' "$WORK/bgcr.c2")|$(grep -c AFTER-READER "$WORK/bgcr.c2")|$(grep -c 'BEFORE-READER\|RAN: probe.efi' "$WORK/bgcr.c2")" \
    "03|0|1|0"
# The console's last bytes before the run ends reach the client.
printf 'LAST-BYTES\r\nAXL-AGENT-CONSOLE-END\r\n' >> "$WORK/serial.log"
bgwait '! kill -0 "$(sed -n "s/^QEMU_PID=//p" "$WORK/bgcr.out")" 2>/dev/null'
sleep 0.5
same "the run ending: its last console bytes reached the client" "$(grep -c LAST-BYTES "$WORK/bgcr.c2")" "1"
exec 5>&-
bgwait '[[ ! -e "$WORK/lease/.rq-bg-live" ]]'
# The same at the closest it gets -- the bytes written the instant the run
# is ended (kill -9) -- five times. Where tail must poll (0.1 s, no inotify)
# the bridge's 0.2 s drain is what delivers them; where it follows by inotify
# (this host, sabotage-checked 2026-11-14) they arrive regardless, so this
# pins the property, not the drain.
lost=0
for n in 1 2 3 4 5; do
    rq "bgdr$n" --background --serial-socket "$WORK/bgdr$n.sock" "$WORK/probe.efi"
    timeout 15 socat -u "UNIX-CONNECT:$WORK/bgdr$n.sock" - > "$WORK/bgdr$n.c" 2>&1 &
    bgwait "grep -q 'RAN: probe.efi' '$WORK/bgdr$n.c'"
    printf 'LAST-%s\r\n' "$n" >> "$WORK/serial.log"
    kill -9 "$(sed -n 's/^QEMU_PID=//p' "$WORK/bgdr$n.out")" 2>/dev/null
    bgwait '[[ ! -e "$WORK/lease/.rq-bg-live" ]]'
    grep -q "LAST-$n" "$WORK/bgdr$n.c" || lost=$(( lost + 1 ))
done
same "the last bytes at a kill -9, five runs: none lost" "$lost" "0"

# Two callers at once over a STALE marker: exactly one takes it.
echo "$IDLE_PID" > "$WORK/lease/.rq-bg-live"
: > "$WORK/stub.log"
ccp=()
for n in 1 2; do
    AXL_TEST_TIMING_LOG="$WORK/bgsc$n.timing" timeout 60 "${RQ[@]}" --background "$WORK/probe.efi" \
        > "$WORK/bgsc$n.out" 2>&1 &
    ccp+=($!)
done
wait "${ccp[@]}"
same "two calls at once over a stale marker: one restores and pools, the other boots" \
    "$(grep -c '^restore$' "$WORK/stub.log")|$(cat "$WORK"/bgsc[12].timing 2>/dev/null | grep -c 'booted inside a plain lease: an earlier --background run holds the leased guest')" \
    "1|1"
# While a run is live the marker names its OWNER -- a run-qemu.sh that
# outlives every process of the run, a `type` in flight included -- not the
# stand-in a caller may kill.
# (The pooled one of the two has no TIMING line yet: its owner writes it at
# the run's end; the booted one said why it booted.)
mk=$(cut -d" " -f1 "$WORK/lease/.rq-bg-live" 2>/dev/null)
sp_n=""
for n in 1 2; do grep -q 'booted inside' "$WORK/bgsc$n.timing" 2>/dev/null || sp_n=$n; done
same "...the marker names the live run's owner (a run-qemu.sh), not its stand-in" \
    "$([[ -n "$mk" && "$mk" != "$(sed -n 's/^QEMU_PID=//p' "$WORK/bgsc${sp_n:-1}.out")" ]] && echo other)|$(tr '\0' ' ' 2>/dev/null < "/proc/${mk:-0}/cmdline" | grep -c 'run-qemu.sh')" \
    "other|1"
bgend bgsc1
bgend bgsc2

# A stand-in that dies as it starts is no run to hand over: it boots.
# The launcher held 1 s before its handover check (the test hook), so the
# owner -- seeing its stand-in gone -- gets there first: it must still leave
# the temp dir to the launcher's abandon (which writes into it) and print no
# TIMING line of its own. It once removed the dir under the launcher, whose
# write then ended run-qemu.sh with rc 1 and no word.
STUB_WATCH_DIE=1 AXL_RQ_TEST_HANDOVER_DELAY=1 rq bgdie --background "$WORK/probe.efi"
# The owner removes the marker LAST: gone, it can write nothing more.
bgwait '[[ ! -e "$WORK/lease/.rq-bg-live" ]]'
same "a stand-in dead at the start: booted, said; no pooled TIMING line" \
    "$RC|$(grep -cxF "run-qemu: booted inside a plain lease: the run's stand-in ended before its handover" "$WORK/bgdie.timing")|$(grep -c 'mode=pooled' "$WORK/bgdie.timing")" \
    "0|1|0"
kill "$(sed -n 's/^QEMU_PID=//p' "$WORK/bgdie.out")" 2>/dev/null

# A share where the marker cannot be written: booted, saying so (not "held").
chmod a-w "$WORK/lease"
rq bgro --background "$WORK/probe.efi"
chmod u+w "$WORK/lease"
same "the marker not writable: booted, said" \
    "$RC|$(grep -c "^run-qemu: booted inside a plain lease: could not take the lease's live-run marker" "$WORK/bgro.timing")" "0|1"
kill "$(sed -n 's/^QEMU_PID=//p' "$WORK/bgro.out")" 2>/dev/null

# common-test.sh does not restore the guest under a live run-qemu.sh
# --background run: its test_run_* FAILS, saying why.
rq bgct --background "$WORK/probe.efi"
printf 'echo hi\n' > "$WORK/child-bl.nsh"
cat > "$WORK/child-bl.sh" <<EOF
#!/bin/bash
source '$SCRIPT_DIR/common-test.sh'
TEST_ARCH=X64
test_setup
test_use_nsh
test_build_image
test_run_foreground 10 > /dev/null
EOF
chmod +x "$WORK/child-bl.sh"
: > "$WORK/stub.log"
AXL_POOL_CLASS=standard AXL_TEST_TIMING_LOG="$WORK/bl.timing" "$WORK/child-bl.sh" > "$WORK/bl.out" 2>&1
blrc=$?
same "common-test.sh under a live run-qemu.sh --background run: FAIL, said, nothing restored" \
    "$blrc|$(grep -c 'still holds the leased guest' "$WORK/bl.out")|$(grep -c '^restore$' "$WORK/stub.log")" "1|1|0"
bgend bgct
# ...and says so when the holder has nothing running under it (its owner
# ending): `ps --ppid` selecting nothing fails, which under pipefail and
# set -e once ended the test with no FAIL line at all.
bash -c 'exec -a "run-qemu.sh --background" sleep 30' &
hold=$!
bgwait "grep -q 'run-qemu.sh --background' /proc/$hold/cmdline"
echo "$hold $(awk '{ sub(/.*\) /, ""); print $20 }' "/proc/$hold/stat")" > "$WORK/lease/.rq-bg-live"
: > "$WORK/stub.log"
AXL_POOL_CLASS=standard AXL_TEST_TIMING_LOG="$WORK/bl2.timing" "$WORK/child-bl.sh" > "$WORK/bl2.out" 2>&1
blrc=$?
same "a holder with nothing under it: the FAIL line still said, naming it" \
    "$blrc|$(grep -c "its owner, pid $hold, running: nothing (ending)" "$WORK/bl2.out")|$(grep -c '^restore$' "$WORK/stub.log")" "1|1|0"
kill "$hold" 2>/dev/null
wait "$hold" 2>/dev/null
rm -f "$WORK/lease/.rq-bg-live"

# A run its caller has just ended (kill -9 of QEMU_PID=) holds the marker a
# moment longer while its owner stops; the caller's NEXT run waits for it
# and pools -- it does not boot for that (a test's runs one after another,
# yield-ctrlc's three).
rq bgq1 --background "$WORK/probe.efi"
kill -9 "$(sed -n 's/^QEMU_PID=//p' "$WORK/bgq1.out")" 2>/dev/null
rq bgq2 --background "$WORK/probe.efi"
same "the run after one just killed: pooled, not booted" \
    "$RC|$(grep -c '^restore$' "$WORK/stub.log")|$(cat "$WORK/bgq2.timing" 2>/dev/null | grep -c 'booted inside')" "0|1|0"
bgend bgq2

# The marker names its process by pid AND start time: a live run-qemu.sh
# --background under the right pid but another start time is a reused pid,
# stale -- the next call pools.
rq bgsp1 --background "$WORK/probe.efi"
read -r spid _ < "$WORK/lease/.rq-bg-live"
echo "$spid 1" > "$WORK/lease/.rq-bg-live"
: > "$WORK/stub.log"
AXL_TEST_TIMING_LOG="$WORK/bgsp2.timing" timeout 60 "${RQ[@]}" --background "$WORK/probe.efi" > "$WORK/bgsp2.out" 2>&1
same "a marker whose pid is live but whose start time is not its process's: stale, the call pools" \
    "$(grep -c '^restore$' "$WORK/stub.log")|$(cat "$WORK/bgsp2.timing" 2>/dev/null | grep -c 'booted inside')" "1|0"
same "...and the marker now names the new run's process, by pid and start time" \
    "$(read -r p s < "$WORK/lease/.rq-bg-live"; [[ "$s" == "$(awk '{ sub(/.*\) /, ""); print $20 }' "/proc/$p/stat" 2>/dev/null)" && "$p" != "$spid" ]] && echo named)" "named"
kill "$(sed -n 's/^QEMU_PID=//p' "$WORK/bgsp1.out")" "$(sed -n 's/^QEMU_PID=//p' "$WORK/bgsp2.out")" 2>/dev/null
bgwait '[[ ! -e "$WORK/lease/.rq-bg-live" ]]'

# The marker changed under the run as it starts (another writer): the hand
# to the owner fails, and the run boots, said -- it does not go on under a
# marker naming a process that is about to exit.
STUB_MARKER_CLOBBER=1 rq bgmc --background "$WORK/probe.efi"
same "the marker changed under the starting run: booted, said; its stand-in ended" \
    "$RC|$(grep '^run-qemu: booted inside' "$WORK/bgmc.timing")|$(standins)" \
    "0|run-qemu: booted inside a plain lease: could not hand the lease's live-run marker to the run's owner|0"
kill "$(sed -n 's/^QEMU_PID=//p' "$WORK/bgmc.out")" 2>/dev/null
rm -f "$WORK/lease/.rq-bg-live"
# The same, its stand-in outliving the owner's first TERM (the stub's knob;
# seen under load, 2 runs in ~100): the owner ended it all the same, at once
# -- one TERM and an unbounded wait held it to the launcher's 10 s bound,
# whose signal then said so in the reason. The reason line itself, so a miss
# names the reason it got.
STUB_WATCH_TERM_ONCE=1 STUB_MARKER_CLOBBER=1 rq bgmc1 --background "$WORK/probe.efi"
same "the marker changed, its stand-in deaf to one TERM: booted, the same reason; the stand-in ended" \
    "$RC|$(grep '^run-qemu: booted inside' "$WORK/bgmc1.timing")|$(standins)" \
    "0|run-qemu: booted inside a plain lease: could not hand the lease's live-run marker to the run's owner|0"
kill "$(sed -n 's/^QEMU_PID=//p' "$WORK/bgmc1.out")" 2>/dev/null
rm -f "$WORK/lease/.rq-bg-live"

# A service hung in a `type` call (10 s here; the CLI's own bound is 30 s):
# the run killed, the call is ended with it, and the lease is free within a
# second -- not when the call gives up.
rq bght --background --serial-socket "$WORK/bght.sock" "$WORK/probe.efi"
touch "$WORK/type.slow"
exec {hf}< <(printf 'x'; exec sleep 12); hfp=$!   # the client's input: a byte, then held open
timeout 15 socat - "UNIX-CONNECT:$WORK/bght.sock" <&"$hf" > /dev/null 2>&1 &
exec {hf}<&-
# Killed once the call is hung in the "service" (the stub says so as it
# starts the hang), not after a guess at how long that takes.
bgwait 'grep -qx type-hung "$WORK/stub.log"'
t0=$SECONDS
kill -9 "$(sed -n 's/^QEMU_PID=//p' "$WORK/bght.out")" 2>/dev/null
bgwait '[[ ! -e "$WORK/lease/.rq-bg-live" ]]'
same "a type call hung in the service: ended with the run, the lease free at once" \
    "$([[ -e "$WORK/lease/.rq-bg-live" ]] && echo held)|$(( SECONDS - t0 <= 3 ))|$(grep -cx type-hung "$WORK/stub.log")" "|1|1"
rm -f "$WORK/type.slow"
kill "$hfp" 2>/dev/null

# A run that boots anyway does not wait the 5 s for a live run's marker: it
# never looks at it. Counted, not timed (a booted run's own start under load
# took over the 4 s this once allowed): the seam (BASH_ENV: every bash of the
# run) logs each look at a live marker's holder -- the `tr` of its cmdline,
# axl_pool_bg_live_pid's alone -- and the wait looks every 0.1 s.
cat > "$WORK/live-seam.sh" <<'SEAM'
tr() {
    if [[ -n "${SEAM_LIVE_LOG:-}" && "${1:-}" == '\0' && "${2:-}" == ' ' ]]; then
        builtin printf 'look\n' >> "$SEAM_LIVE_LOG"
    fi
    command tr "$@"
}
SEAM
rq bgw1 --background "$WORK/probe.efi"
# The control, through the same `rq`: a run that does not boot anyway waits
# out the live run's marker (5 s), looking at it each 0.1 s -- the seam sees
# those looks, so it reaches run-qemu.sh at all.
: > "$WORK/bgw0.looks"
BASH_ENV="$WORK/live-seam.sh" SEAM_LIVE_LOG="$WORK/bgw0.looks" \
    rq bgw0 --background "$WORK/probe.efi"
same "(a control: beside a live run, a run's looks at its marker are counted)" \
    "$([[ $(grep -c '^look$' "$WORK/bgw0.looks") -ge 1 ]] && echo looked)|$(grep '^run-qemu: booted inside' "$WORK/bgw0.timing")" \
    "looked|run-qemu: booted inside a plain lease: an earlier --background run holds the leased guest (pid $(cut -d' ' -f1 "$WORK/lease/.rq-bg-live"))"
kill "$(sed -n 's/^QEMU_PID=//p' "$WORK/bgw0.out")" 2>/dev/null
: > "$WORK/bgw2.looks"
BASH_ENV="$WORK/live-seam.sh" SEAM_LIVE_LOG="$WORK/bgw2.looks" \
    rq bgw2 --background --boot-target "$WORK/probe.efi"
same "a run that boots anyway (--boot-target) beside a live run: booted without a look at its marker, for its own reason" \
    "$(grep -c '^look$' "$WORK/bgw2.looks")|$(grep '^run-qemu: booted inside' "$WORK/bgw2.timing")" \
    "0|run-qemu: booted inside a plain lease: --boot-target: not done on a pooled guest"
kill "$(sed -n 's/^QEMU_PID=//p' "$WORK/bgw2.out")" 2>/dev/null
bgend bgw1

# A socket path with a space in it: listening is read off the kernel's
# table whole, not by its last word.
mkdir -p "$WORK/sp ace"
rq bgspc --background --serial-socket "$WORK/sp ace/s.sock" "$WORK/probe.efi"
timeout 5 socat -u "UNIX-CONNECT:$WORK/sp ace/s.sock" - > "$WORK/bgspc.c" 2>&1 &
bgwait 'grep -q "RAN: probe.efi" "$WORK/bgspc.c"'
same "a socket path with a space: pooled, the client reads the console" \
    "$(cat "$WORK/bgspc.timing" 2>/dev/null | grep -c 'booted inside')|$(grep -c 'RAN: probe.efi' "$WORK/bgspc.c")" "0|1"
bgend bgspc

for sig in TERM KILL; do
    mark="RQPOOL_BGH_${sig}_$$"
    env "$mark=1" AXL_RQ_TEST_HANDOVER_DELAY=30 AXL_TEST_TIMING_LOG="$WORK/bgh.timing" \
        "${RQ[@]}" --background "$WORK/probe.efi" > "$WORK/bgh.out" 2>&1 &
    hp=$!
    bgwait '[[ $(standins) == 1 ]]'
    same "$sig before the handover: (control) the run's stand-in started" "$(standins)" "1"
    kill -"$sig" "$hp"
    wait "$hp" 2>/dev/null
    bgwait '[[ $(grep -l "$mark=1" /proc/[0-9]*/environ 2>/dev/null | wc -l) == 0 ]]'
    same "$sig before the handover: the run ends, nothing of it left" \
        "$(grep -l "$mark=1" /proc/[0-9]*/environ 2>/dev/null | wc -l)|$(standins)" "0|0"
done

echo "=== --background --hostfwd on a lease: the forward added before the hand-over ==="
# The forward goes in after the restore and before the console is handed
# over, so it is there before the run's server starts; the run's lines are a
# booted --background run's, HOSTFWD_<G>= among them in the same place (and
# the port said on stderr first, as booted).
same "(no run holds the lease: a control for the cases below)" \
    "$(standins)|$([[ -e "$WORK/lease/.rq-bg-live" ]] && echo marker)" "0|"
QSTR="qmp $WORK/qmp.sock human-monitor-command"
rq bgfwd --background --net --hostfwd auto:7000 "$WORK/probe.efi"
FP=$(sed -n 's/^HOSTFWD_7000=//p' "$WORK/bgfwd.out")
bgwait 'grep -q "^console --watch" "$WORK/stub.log"'
same "auto: exit 0, a booted --background run's lines, HOSTFWD_7000= among them" \
    "$RC|$(bgclean bgfwd | sed "s/=${FP:-NONE}\$/=FP/")" \
"0|[run-qemu] HOSTFWD_7000=FP
QEMU_PID=P
GUEST_QEMU_PID=$IDLE_PID
SERIAL_LOG=T/serial.log
HOSTFWD_7000=FP
TMPDIR=T"
same "...restored, the forward added, then the console handed over" \
    "$(sed -e "s/:${FP:-NONE}-:/:FP-:/" -e 's/--since [0-9]*/--since N/' "$WORK/stub.log")" \
"restore
$QSTR {\"command-line\": \"hostfwd_add net0 tcp:127.0.0.1:FP-:7000\"}
exec --timeout 30 -- map -sfo
console --timeout 60
type
console --watch --since N --timeout 20"
bgend bgfwd
timed bgfwd
same "...its TIMING line: pooled" "$(timing bgfwd)" \
    'TIMING: run-qemu mode=pooled guest=S boot=- restore=S rc=143'
# A host port another process holds: the run FAILS, as a booted --background
# run does (exit 1, its ERROR line, no QEMU_PID=) -- and leaves the lease free.
FIXED=""
axl_alloc_host_port FIXED
STUB_FWD_REFUSE="$FIXED" rq bgfwr --background --net --hostfwd "$FIXED:8080" "$WORK/probe.efi"
same "a host port taken: exit 1, the refusal reported as booted, no run handed over, the lease free" \
    "$RC|$(head -2 "$WORK/bgfwr.out")|$(grep -c '^QEMU_PID=' "$WORK/bgfwr.out")|$(cat "$WORK/stub.log")|$([[ -e "$WORK/lease/.rq-bg-live" ]] && echo marker)|$(timing bgfwr)" \
"1|
ERROR: run-qemu.sh --background — QEMU refused its network device: a host port is already in use.|0|restore
$QSTR {\"command-line\": \"hostfwd_add net0 tcp:127.0.0.1:$FIXED-:8080\"}||TIMING: run-qemu mode=pooled guest=S boot=- restore=S rc=1"
# (A run wrongly handed over is ended here, so it cannot hold the lease.)
kill "$(sed -n 's/^QEMU_PID=//p' "$WORK/bgfwr.out")" 2>/dev/null
bgwait '[[ ! -e "$WORK/lease/.rq-bg-live" ]]'
# A pool failure after the forward and the hand-over: ONE more restore (it
# drops the forward too), and the boot forwards the same port, said once.
AXL_RQPOOL_RUN="bgfwm-$$" STUB_SILENT=1 rq bgfwm --background --boot-timeout 1 --net --hostfwd auto:7000 "$WORK/probe.efi"
FP=$(grep -oP 'tcp:127\.0\.0\.1:\K[0-9]+(?=-:7000)' "$WORK/stub.log" | head -1)
same "a pool failure after the forward: restored once more, booted, the same port said once on each stream" \
    "$RC|$(grep -c '^QEMU_PID=' "$WORK/bgfwm.out")|$(grep -c '^restore$' "$WORK/stub.log")|$(grep -cx "HOSTFWD_7000=${FP:-NONE}" "$WORK/bgfwm.out")|$(grep -cx "\[run-qemu\] HOSTFWD_7000=${FP:-NONE}" "$WORK/bgfwm.out")|$(grep -c 'HOSTFWD_' "$WORK/bgfwm.out")" \
    "0|1|2|1|1|2"
kill "$(sed -n 's/^QEMU_PID=//p' "$WORK/bgfwm.out")" 2>/dev/null
# The booted run ends with its guest: nothing of it left (the cleanup sweep
# would otherwise find its owner still on its way out).
for (( k = 0; k < 300; k++ )); do [[ -z "$(rqpool_procs "AXL_RQPOOL_RUN=bgfwm-$$")" ]] && break; sleep 0.05; done
same "...and nothing of that run left once its guest is killed" "$(rqpool_procs "AXL_RQPOOL_RUN=bgfwm-$$" | wc -l)" "0"

echo "=== the knob unset: a background run's calls, through the default client axlvmpool ==="
# bgcalls NAME RUNNER: one --background run with a socket client (RUNNER is
# rq or rq_unset): the hand-over (map, console, type), the watch, and one
# typed byte string through the typing loop; then the hand-over ended. Prints
# the stub's calls, the watch's offset as N.
bgcalls() {
    local name="$1" runner="$2" pid cpid base
    : > "$WORK/typed.bin"
    AXL_RQPOOL_RUN="$name-$$" "$runner" "$name" --background --serial-socket "$WORK/$name.sock" "$WORK/probe.efi"
    pid=$(sed -n 's/^QEMU_PID=//p' "$WORK/$name.out")
    bgwait 'grep -q "^console --watch" "$WORK/stub.log"'
    # The hand-over's own type (the script's path) is in typed.bin already:
    # wait for the typing loop's bytes AFTER it. A size check alone was met
    # by the script's path, so the hand-over could end before the loop had
    # read the client's bytes -- and whether its type call ran was a race
    # (lost under load, on either run).
    base=$(stat -c %s "$WORK/typed.bin")
    mkfifo "$WORK/$name.in"
    exec 9<>"$WORK/$name.in"
    socat - "UNIX-CONNECT:$WORK/$name.sock" < "$WORK/$name.in" > /dev/null 2>&1 &
    cpid=$!
    printf 'kn\r' >&9
    bgwait '[[ "$(tail -c "+$(( base + 1 ))" "$WORK/typed.bin")" == $'"'"'kn\r'"'"' ]]' \
        || echo "  (bgcalls $name: the client's bytes were not typed within the wait)"
    printf 'AXL-AGENT-CONSOLE-END\r\n' >> "$WORK/serial.log"
    bgwait '! kill -0 "$pid" 2>/dev/null && ! kill -0 "$cpid" 2>/dev/null'
    exec 9>&-
    rm -f "$WORK/$name.in"
    calls_norm | sed -E 's/--since [0-9]+/--since N/'
}
k=$(bgcalls bgkn rq)
u=$(bgcalls bgun rq_unset)
same "the same calls both ways: console, type (twice: the script, then the typing loop's bytes), the watch" \
    "$k" "$u"
same "...which are these (a control: the comparison is of something)" "$k" \
"restore
exec --timeout 30 -- map -sfo
console --timeout 60
type
console --watch --since N --timeout 20
type"
same "...every unset call from the caller's own directory" "$(sort -u "$WORK/shim-cwd.log")" "$PWD"

echo "=== --background --mount: MOUNT_DIR= names the directory the guest writes ==="
# A --background run's caller reads the mount while the guest is live (and
# after), which no copy at the run's end could serve: it reads MOUNT_DIR=,
# the directory the guest's fs1: is. Booted, that is DIR itself; on a mount
# class's lease it is the lease's mount (AXL_POOL_MOUNT_HOST_DIR), filled from
# DIR and never copied back -- DIR stays the run's input.
mkdir -p "$WORK/bmdir/sub" "$WORK/bmnt"
printf 'a\n' > "$WORK/bmdir/a.txt"
printf 'b\n' > "$WORK/bmdir/sub/b.txt"
mtree() { (cd "$1" && find . | LC_ALL=C sort | paste -sd' '); }
bmlease() {
    AXL_POOL_CLASS=mount AXL_POOL_GUEST_DIR='fs2:\lease-1' AXL_POOL_MOUNT_HOST_DIR="$WORK/bmnt" \
        AXL_POOL_MOUNT_VOLUME=fs1: STUB_MOUNT_DP='VenHw(MOUNT)' "$@"
}
bmlease rq bgm --background --mount "$WORK/bmdir" "$WORK/probe.efi"
same "pooled: exit 0, a --background run's lines, MOUNT_DIR= the lease's mount" \
    "$RC|$(bgclean bgm)" \
"0|QEMU_PID=P
GUEST_QEMU_PID=$IDLE_PID
SERIAL_LOG=T/serial.log
MOUNT_DIR=$WORK/bmnt
TMPDIR=T"
same "...the lease's mount filled from DIR" "$(mtree "$WORK/bmnt")" '. ./a.txt ./sub ./sub/b.txt'
# What the guest writes there while the run is live, and the run ended.
printf 'w\n' > "$WORK/bmnt/w.txt"
bgend bgm
same "...ended: DIR still the run's input (no copy back), the write on the mount" \
    "$(mtree "$WORK/bmdir")|$(mtree "$WORK/bmnt")" \
    '. ./a.txt ./sub ./sub/b.txt|. ./a.txt ./sub ./sub/b.txt ./w.txt'
# The console's Shell numbers the volumes afresh: a mount it does not map at
# fs1:, where a test's script names it, boots.
STUB_CONSOLE_MOUNT_FS=FS3: bmlease rq bgmfs --background --mount "$WORK/bmdir" "$WORK/probe.efi"
same "the console's Shell maps the mount elsewhere: booted, said" \
    "$RC|$(grep -c '^QEMU_PID=' "$WORK/bgmfs.out")|$(grep -cxF "run-qemu: booted inside a mount lease: the console's Shell maps the lease's mount (VenHw(MOUNT)) as FS3:, a boot's is fs1:" "$WORK/bgmfs.timing")|$(sed -n 's/^MOUNT_DIR=//p' "$WORK/bgmfs.out")" \
    "0|1|1|$WORK/bmdir"
kill "$(sed -n 's/^QEMU_PID=//p' "$WORK/bgmfs.out")" "$(sed -n 's/^VIRTIOFSD_PID=//p' "$WORK/bgmfs.out")" 2>/dev/null
bgwait '[[ ! -e "$WORK/lease/.rq-bg-live" ]]'
# Booted: MOUNT_DIR= is DIR, beside the VIRTIOFSD_PID= the caller owns.
AXL_RUN_QEMU_POOL=0 STUB_QEMU_LINGER=5 rq bgmb --background --mount "$WORK/bmdir" "$WORK/probe.efi"
same "booted: MOUNT_DIR= is DIR, after VIRTIOFSD_PID=" \
    "$RC|$(sed -n -e 's/^VIRTIOFSD_PID=[0-9]*$/VIRTIOFSD_PID=V/p' -e '/^MOUNT_DIR=/p' "$WORK/bgmb.out")" \
"0|VIRTIOFSD_PID=V
MOUNT_DIR=$WORK/bmdir"
kill "$(sed -n 's/^QEMU_PID=//p' "$WORK/bgmb.out")" "$(sed -n 's/^VIRTIOFSD_PID=//p' "$WORK/bgmb.out")" 2>/dev/null

printf 'run-qemu-pooled-bg: %d passed, %d failed\n' "$PASS" "$FAIL"
[[ $FAIL -eq 0 && $PASS -gt 0 ]]
