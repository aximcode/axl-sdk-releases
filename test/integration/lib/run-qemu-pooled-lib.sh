#!/bin/bash
# run-qemu-pooled-lib.sh -- what test-run-qemu-pooled.sh and
# test-run-qemu-pooled-bg.sh share: the fake lease (AXL_POOL_* as `axlpool
# lease` sets them), the stub axlpool CLI and the stub QEMU, a scratch dir whose
# leftovers die with it, and the run/compare helpers. Host-only: no guest boots.
#
#   SCRIPT_DIR=...; PROJECT_DIR=...      # the caller's, set before sourcing
#   source "$SCRIPT_DIR/lib/run-qemu-pooled-lib.sh"
#   rq NAME ARGS...                      # one run-qemu.sh run (RQ), its exit in RC
#   same NAME GOT WANT                   # exact equality
#   printf '<name>: %d passed, %d failed\n' "$PASS" "$FAIL"
#
# The stub axlpool: every call logged; `exec` runs the staged script's `echo`
# lines and "runs" every other line by printing it (with ANSI codes, as a
# console has) into the lease's serial log; `restore` answers as told. The stub
# QEMU stands in for a boot: it prints the sentinel (from its startup.nsh) and
# BOOTED -- and, given a -monitor socket (a booted --screenshot run), serves
# it and any -qmp socket (a screendump writes a 1x1 PPM) and writes its console
# to the -serial file, as QEMU does, so the run's monitor calls and gates are
# answered rather than waited out against a socket nobody serves.
#
# Every process of a run carries AXL_RQPOOL_WORK in its environment; cleanup
# ends whatever still does and FAILS the test for it (on a signal too). A
# process that drops its environment (`env -i`, a clean exec) is invisible to
# that sweep -- nothing in run-qemu.sh does today; one that did would blind it.

set -uo pipefail
export TEST_SKIP_RATCHET=1

PASS=0 FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL + 1)); }
# same NAME GOT WANT: exact equality, a diff when not.
same() {
    if [[ "$2" == "$3" ]]; then
        pass "$1"
    else
        fail "$1"
        diff <(printf '%s\n' "$2") <(printf '%s\n' "$3") | sed 's/^/      /'
    fi
}

WORK="$(mktemp -d -t axl-rqpool.XXXXXXXX)"
# Every process this test starts carries this in its environment (a forked
# subshell of run-qemu.sh shows run-qemu.sh's exec-time environment; the
# test shell's own does not have it): what cleanup sweeps.
export AXL_RQPOOL_WORK="$WORK"
IDLE_PID="" SPIN_PID=""
# rqpool_procs [MARK]: the pids whose environment holds MARK (default: this
# test's), one per line.
source "$PROJECT_DIR/scripts/axl-common.sh"   # axl_trap_cleanup
rqpool_procs() {
    grep -lsxzF "${1:-AXL_RQPOOL_WORK=$WORK}" /proc/[0-9]*/environ 2>/dev/null \
        | sed -E 's#^/proc/([0-9]+)/environ$#\1#'
}
cleanup() {
    local left
    [[ -n "$IDLE_PID" ]] && kill "$IDLE_PID" 2>/dev/null
    [[ -n "$SPIN_PID" ]] && kill "$SPIN_PID" 2>/dev/null
    pkill -f "[q]emu-system-x86_64 .*$WORK" 2>/dev/null
    # The stub QEMU of either arch (a --screenshot one serves its sockets
    # until killed).
    pkill -f "$WORK/stu[b]/qemu-system-" 2>/dev/null
    # A pooled --background run's stand-in and the socket's clients.
    pkill -f "$WORK/axlpoo[l] console --watch" 2>/dev/null
    pkill -f "[U]NIX-CONNECT:$WORK/" 2>/dev/null
    # Whatever else of this test's runs is left -- a run's owner, its bridge
    # or typing loop that a failing case (or a defect) left behind lives on
    # at ppid 1 otherwise, as one blocked in a FIFO read once did for 14 h.
    # Named, so a passing run that leaves one is seen.
    local p desc=""
    for p in $(rqpool_procs); do
        [[ "$p" == "$IDLE_PID" || "$p" == "$SPIN_PID" ]] && continue
        left=$(tr '\0' ' ' 2>/dev/null < "/proc/$p/cmdline") || continue
        [[ -n "$left" ]] || continue        # the sweep's own grep, gone
        # Still this run's (its pid not reused since the list was read).
        grep -qsxzF "AXL_RQPOOL_WORK=$WORK" "/proc/$p/environ" || continue
        kill -KILL "$p" 2>/dev/null && desc+=" [$p: ${left:0:70}]"
    done
    axl_rm_tree "$WORK"   # a run killed while rosock or lease was read-only
    # A leak fails the run, as a passing case's leftover would otherwise go
    # unseen (CLAUDE.md: leaks fail the run).
    if [[ -n "$desc" ]]; then
        echo "  FAIL: the test left processes of its runs running (ended now):$desc"
        exit 1
    fi
}
axl_trap_cleanup cleanup

# The stub QEMU: a boot prints the sentinel (from its startup.nsh) and BOOTED.
# A booted --screenshot run (its -monitor socket) is answered as QEMU answers
# it: the monitor and any -qmp socket served until the run kills the "guest"
# (a screendump writes a 1x1 PPM), and the console -- STUB_APP_ECHO after it,
# as the app's own line -- in the -serial file, where --sendkey-after reads.
# Left unserved, each run waited out its monitor retries (3 s of screendump
# alone) -- none of it what the cases that boot this way check.
mkdir -p "$WORK/stub"
cat > "$WORK/stub/qemu-system-x86_64" <<'EOF'
#!/bin/bash
# QEMU's start before its -netdev is set up (STUB_QEMU_START_DELAY seconds).
[[ -z "${STUB_QEMU_START_DELAY:-}" ]] || sleep "$STUB_QEMU_START_DELAY"
# QEMU's own refusal of the run's machine: said, and gone at once.
if [[ -n "${STUB_QEMU_REFUSE:-}" ]]; then echo "$STUB_QEMU_REFUSE"; exit 1; fi
mon="" qmp="" ser="" a prev=""
for a in "$@"; do
    case "$prev|$a" in
        "-monitor|unix:"*) mon="${a#unix:}"; mon="${mon%%,*}" ;;
        "-qmp|unix:"*) qmp="${a#unix:}"; qmp="${qmp%%,*}" ;;
        "-serial|file:"*) ser="${a#file:}" ;;
        # Its user network, kept for a test that asks (STUB_NETDEV_LOG).
        "-netdev|"*) [[ -z "${STUB_NETDEV_LOG:-}" ]] || echo "$a" >> "$STUB_NETDEV_LOG" ;;
    esac
    prev="$a"
done
console() {
    echo "UEFI Interactive Shell v2.2"
    echo "___AXL_APP_OUTPUT_BEGIN___"
    [[ "${STUB_ONLY_SENTINEL:-0}" == 1 ]] || echo "BOOTED"
}
if [[ -z "$mon" ]]; then
    console
    sleep "${STUB_QEMU_LINGER:-0}"
    exit 0
fi
# The servers die with this process: the `timeout` with it, socat with the
# `timeout` (PR_SET_PDEATHSIG on each -- on the `timeout` alone, a stub
# ending as it signalled it KILLed the `timeout` before it passed the TERM
# on, and socat lived on at ppid 1, past the bound the `timeout` was); and
# within 60 s where setpriv cannot do that.
pd=()
setpriv --pdeathsig KILL true > /dev/null 2>&1 && pd=(setpriv --pdeathsig KILL)
session="$(dirname "$0")/monitor-session"
"${pd[@]}" timeout 60 "${pd[@]}" socat UNIX-LISTEN:"$mon",fork EXEC:"$session" > /dev/null 2>&1 &
[[ -z "$qmp" ]] || "${pd[@]}" timeout 60 "${pd[@]}" socat UNIX-LISTEN:"$qmp",fork EXEC:"$session" > /dev/null 2>&1 &
{ console; [[ -z "${STUB_APP_ECHO:-}" ]] || echo "$STUB_APP_ECHO"; } > "${ser:-/dev/null}"
# Up until the run kills it, as a guest is; then nothing of it left.
trap 'kill $(jobs -p) 2>/dev/null; exit 0' TERM INT
sleep 60 &
wait $!
kill $(jobs -p) 2>/dev/null
EOF
# One connection: a screendump writes its file; anything else (keys, QMP
# events) is read and dropped. Ends at the client's EOF, closing it.
cat > "$WORK/stub/monitor-session" <<'EOF'
#!/bin/bash
while read -r cmd arg; do
    [[ "$cmd" == screendump ]] && printf 'P6\n1 1\n255\n\x01\x02\x03' > "$arg"
done
EOF
chmod +x "$WORK/stub/qemu-system-x86_64" "$WORK/stub/monitor-session"
cp "$WORK/stub/qemu-system-x86_64" "$WORK/stub/qemu-system-aarch64"

# The stub axlpool: every call logged; exec "runs" the staged script, and so
# does a script's path typed at the console's Shell.
cat > "$WORK/axlpool" <<'EOF'
#!/bin/bash
# `type --file F`: F is a temp file, so the op alone is logged and its bytes
# kept (STUB_TYPED).
if [[ "$1" == type ]]; then echo type >> "$STUB_LOG"; else printf '%s\n' "$*" >> "$STUB_LOG"; fi
# run_script SCRIPT: SCRIPT "run" on the console, as the guest would.
run_script() {
    local script="$1" skip=0 l
    cp "$script" "$STUB_SCRIPT_COPY"
    if [[ "${STUB_ONLY_SENTINEL:-0}" == 1 ]]; then
        printf '___AXL_APP_OUTPUT_BEGIN___\r\n' >> "$AXL_POOL_SERIAL"
    elif [[ "${STUB_SILENT:-0}" != 1 ]]; then
        while IFS= read -r l; do
            # The probe block: its body runs only when the share did not
            # deliver the app (STUB_APP_MISSING=1).
            case "$l" in
                "if not exist "*) [[ "${STUB_APP_MISSING:-0}" == 1 ]] || skip=1; continue ;;
                endif) skip=0; continue ;;
            esac
            [[ $skip == 1 ]] && continue
            l="${l#  }"
            case "$l" in
                "echo "*) printf '%s\r\n' "${l#echo }" ;;
                ""|@echo*|@cd*|[fF][sS][0-9]:|"cd "*|"set "*) ;;
                *) printf '\e[1mRAN: %s\e[0m\r\n' "$l"
                   [[ -n "${STUB_APP_ECHO:-}" ]] && printf '%s\r\n' "$STUB_APP_ECHO" ;;
            esac
        done < "$script" >> "$AXL_POOL_SERIAL"
    fi
}
case "$1" in
    restore)
        # STUB_RESTORE_FAIL_AFTER=N: the restores after the first N fail.
        if [[ -n "${STUB_RESTORE_FAIL_AFTER:-}" ]] \
           && (( $(grep -c '^restore$' "$STUB_LOG") > STUB_RESTORE_FAIL_AFTER )); then
            echo "axlpool restore: no answer: the service is gone" >&2
            exit 77
        fi
        if [[ "${STUB_RESTORE_RC:-0}" == 0 ]]; then
            # A mount class's restore empties the lease's mount, as the pool's
            # does (axlvmpool DESIGN item 51): the directory kept, its
            # contents gone.
            [[ -z "${AXL_POOL_MOUNT_HOST_DIR:-}" ]] \
                || find "$AXL_POOL_MOUNT_HOST_DIR" -mindepth 1 -maxdepth 1 -exec rm -rf {} +
            echo "axlpool restore: restored in 5 ms"
            exit 0
        fi
        echo "axlpool restore: unknown-op: no op 'restore'" >&2
        exit "$STUB_RESTORE_RC" ;;
    exec)
        shift
        console=0
        while [[ "$1" != -- ]]; do [[ "$1" == --console ]] && console=1; shift; done
        shift
        line="$*"
        # The agent's own mapping table, captured: the share is its fs1: --
        # on a mount class (STUB_MOUNT_DP, the mount's device path) its fs2:,
        # the mount fs1:, as a real one's are.
        if [[ "$console" == 0 && "$line" == "map -sfo" ]]; then
            [[ "${STUB_MAP_RC:-0}" == 0 ]] || exit "$STUB_MAP_RC"
            if [[ -n "${STUB_MOUNT_DP:-}" ]]; then
                printf 'Mappings,"FS1:","%s",""\r\nMappings,"FS2:","%s",""\r\nMappings,"FS0:","VenHw(DISK)",""\r\n' \
                    "$STUB_MOUNT_DP" "${STUB_SHARE_DP:-VenHw(SHARE)}"
            else
                printf 'Mappings,"FS0:","VenHw(DISK)",""\r\nMappings,"FS1:","%s",""\r\n' \
                    "${STUB_SHARE_DP:-VenHw(SHARE)}"
            fi
            for (( i = 0; i < ${STUB_TABLE_PAD:-0}; i++ )); do
                printf 'Mappings,"BLK%d:","PciRoot(0x0)/Pci(0x1F,0x2)/Sata(0x%x,0xFFFF,0x0)/HD(1,GPT,0000)",""\r\n' "$i" "$i"
            done
            exit 0
        fi
        rel="${line#*\\lease-1\\}"
        run_script "$AXL_POOL_HOST_DIR/${rel//\\//}"
        # What the "guest" does while the script runs (a mount's writes).
        [[ -z "${STUB_EXEC_HOOK:-}" ]] || bash -c "$STUB_EXEC_HOOK"
        # The firmware's DEBUG output during the run: an AARCH64 guest's
        # debug UART, an X64 guest's debugcon (its log beside the console's).
        [[ -n "${STUB_FWDEBUG:-}" ]] \
            && printf '%s\r\n' "$STUB_FWDEBUG" >> "$(dirname "$AXL_POOL_SERIAL")/firmware-debug.log"
        # As the real client: one process, so a TERM ends all of it.
        trap 'kill $! 2>/dev/null; exit 143' TERM
        sleep "${STUB_EXEC_SLEEP:-0}" &
        wait $!
        [[ "${STUB_EXEC_RC:-0}" == 77 ]] && echo "axlpool exec: outcome not-run" >&2
        exit "${STUB_EXEC_RC:-0}" ;;
    type)
        # The bytes, kept as typed; a run's script path typed at the
        # console's Shell runs it.
        [[ "$2" == --file ]] || exit 2
        # As long as a real call takes (the CLI's start): an instant stub
        # hid a bridge that refused connects while it typed.
        sleep "${STUB_TYPE_SLEEP:-0.2}"
        # A service that hangs on the call (STUB_TYPE_SLOW exists).
        # (exec: the call is ONE process, as the real client is, so ending it
        # ends the hang -- a child `sleep` outlived it otherwise.)
        [[ -e "$STUB_TYPE_SLOW" ]] && { echo type-hung >> "$STUB_LOG"; exec sleep 10; }
        # The lease's marker changed under the run while it starts.
        [[ "${STUB_MARKER_CLOBBER:-0}" == 1 ]] && echo "1 1" > "$AXL_POOL_HOST_DIR/.rq-bg-live"
        if [[ "${STUB_TYPE_RC:-0}" != 0 || -e "$STUB_TYPE_FAIL" ]]; then
            echo "axlpool type: permission: no held lease L1 with that restore token" >&2
            exit "${STUB_TYPE_RC:-1}"
        fi
        cat "$3" >> "$STUB_TYPED"
        line=$(tr -d '\r' < "$3")
        if [[ "$line" == *'\lease-1\'*.nsh ]]; then
            # The Shell echoes the typed line after its prompt.
            printf '%s\r\n' "$line" >> "$AXL_POOL_SERIAL"
            rel="${line#*\\lease-1\\}"
            run_script "$AXL_POOL_HOST_DIR/${rel//\\//}"
            # The guest's console log gone under the run (a guest replaced).
            [[ "${STUB_RM_SERIAL:-0}" == 1 ]] && rm -f "$AXL_POOL_SERIAL"
        fi
        exit 0 ;;
    console)
        if [[ "$2" == --watch ]]; then
            # A stand-in that dies as it starts.
            [[ "${STUB_WATCH_DIE:-0}" == 1 ]] && exit 1
            # A stand-in that outlives the first TERM sent to it (the next
            # one ends it), as one was seen to under load.
            [[ "${STUB_WATCH_TERM_ONCE:-0}" == 1 ]] && trap 'trap - TERM' TERM
            # A background run's stand-in, as the real one: over when the
            # console after --since shows the Shell returning (ended) or an
            # agent starting again (reset); 124 at --timeout.
            since=0 tmo=86400
            shift 2
            while [[ $# -gt 0 ]]; do
                case "$1" in
                    --since) since="$2"; shift 2 ;;
                    --timeout) tmo="$2"; shift 2 ;;
                    *) shift ;;
                esac
            done
            end=$(( SECONDS + ${tmo%.*} ))
            while (( SECONDS < end )); do
                tail -c "+$(( since + 1 ))" "$AXL_POOL_SERIAL" 2>/dev/null > "$STUB_LOG.watch.$$"
                if grep -qa 'AXL-AGENT-CONSOLE-END' "$STUB_LOG.watch.$$"; then
                    echo "axlpool console: the hand-over is over (ended)"; exit 0
                fi
                if grep -qa 'AXL-AGENT-READY ' "$STUB_LOG.watch.$$"; then
                    echo "axlpool console: the hand-over is over (reset)"; exit 0
                fi
                sleep 0.05
            done
            echo "axlpool console: still handed over after $tmo s"
            exit 124
        fi
        if [[ "${STUB_CONSOLE_RC:-0}" != 0 ]]; then
            echo "axlpool console: the agent answered 404 '' (it predates protocol 4: rebuild the agent)" >&2
            exit "$STUB_CONSOLE_RC"
        fi
        # The console's Shell maps the volumes afresh, and its table numbers
        # the share FS2: -- not the agent's fs1:.
        {
            printf 'AXL-AGENT-CONSOLE\r\nUEFI Interactive Shell v2.2\r\nMapping table\r\n'
            # A mount class's (STUB_MOUNT_DP): the mount at
            # STUB_CONSOLE_MOUNT_FS, and the disk FS0:, as a real console's
            # Shell maps them (the mount FS1:).
            if [[ -n "${STUB_MOUNT_DP:-}" ]]; then
                printf '      FS0: Alias(s):F0:\r\n          VenHw(DISK)\r\n'
                printf '      %s Alias(s):\r\n          %s\r\n' "${STUB_CONSOLE_MOUNT_FS:-FS1:}" "$STUB_MOUNT_DP"
            else
                printf '      FS1: Alias(s):F1:\r\n          VenHw(DISK)\r\n'
            fi
            printf '\e[1m      FS2: Alias(s):F2:\e[0m\r\n          %s\r\n' "${STUB_CONSOLE_DP:-VenHw(SHARE)}"
            # A long table after the share's rows (many block devices).
            for (( i = 0; i < ${STUB_TABLE_PAD:-0}; i++ )); do
                printf '     BLK%d: Alias(s):\r\n          PciRoot(0x0)/Pci(0x1F,0x2)/Sata(0x%x,0xFFFF,0x0)/HD(1,GPT,0000)\r\n' "$i" "$i"
            done
            printf 'Shell> '
        } >> "$AXL_POOL_SERIAL"
        exit 0 ;;
    qmp)
        # HMP hostfwd_add: QEMU's answer -- "" when the rule went in, its
        # reason (as measured on a leased guest) when the host port is taken
        # (that host port is STUB_FWD_REFUSE); no answer at all, the QMP
        # session failed (STUB_QMP_RC: `axlvmpool qmp` exits 3 with no QEMU to
        # talk to).
        if [[ "$3" == human-monitor-command ]]; then
            if [[ -n "${STUB_QMP_RC:-}" ]]; then
                echo "axlpool qmp: cannot talk to $2: ConnectionRefusedError: [Errno 111] Connection refused" >&2
                exit "$STUB_QMP_RC"
            fi
            if [[ -n "${STUB_FWD_REFUSE:-}" && "$4" =~ hostfwd_add\ net0\ (tcp:[0-9.]*:([0-9]+)-:[0-9]+) \
                  && "${BASH_REMATCH[2]}" == "$STUB_FWD_REFUSE" ]]; then
                printf '"Could not set up host forwarding rule '"'"'%s'"'"'\\r\\n"\n' "${BASH_REMATCH[1]}"
            else
                echo '""'
            fi
            exit 0
        fi
        # query-tpm: the lease's TPM, as QEMU reports it -- STUB_TPM a model
        # (tpm-tis, as the pool's TPM class has on both arches) or none (an
        # empty list); STUB_TPM_RC: the session failed.
        if [[ "$3" == query-tpm ]]; then
            [[ -z "${STUB_TPM_RC:-}" ]] || { echo "axlpool qmp: no answer" >&2; exit "$STUB_TPM_RC"; }
            if [[ -n "${STUB_TPM:-}" ]]; then
                printf '[{"id": "qp_tpm0", "model": "%s", "options": {"data": {"chardev": "qp_tpm"}, "type": "emulator"}}]\n' "$STUB_TPM"
            else
                echo '[]'
            fi
            exit 0
        fi
        # A screendump writes the file it names (a 1x1 PPM), as QEMU does.
        if [[ "$3" == screendump ]]; then
            f=$(sed -E 's/.*"filename":"([^"]*)".*/\1/' <<< "$4")
            printf 'P6\n1 1\n255\n\x01\x02\x03' > "$f"
        fi
        echo '{}'
        exit 0 ;;
esac
exit 2
EOF
chmod +x "$WORK/axlpool"

printf 'MZ' > "$WORK/probe.efi"
printf 'extra\n' > "$WORK/data.txt"
sleep 3600 & IDLE_PID=$!

# A fixture firmware (AXL_FIRMWARE_SEARCH, below): the host's installed one is no
# input of a stub run (lib/fw-fixture.sh).
source "$PROJECT_DIR/test/integration/lib/fw-fixture.sh"   # fw_fixture_xdg: no host firmware in a stub run
fw_fixture_xdg "$WORK/fwxdg" || { echo "FAIL: could not write the fixture firmware"; exit 1; }
# The fake lease: a plain X64 guest (its class's run-qemu.sh options: none),
# its firmware DEBUG log (the debugcon) beside its console, as the pool's are.
export AXL_POOL_AGENT=127.0.0.1:1 AXL_POOL_ARCH=X64 AXL_POOL_CLASS=plain AXL_POOL_CLASS_ARGS= \
       AXL_POOL_GUEST_DIR='fs1:\lease-1' AXL_POOL_HOST_DIR="$WORK/lease" \
       AXL_POOL_SERIAL="$WORK/serial.log" AXL_POOL_SERIAL_OFFSET=0 \
       AXL_POOL_LEASE=L1 AXL_POOL_RESTORE_TOKEN=rt AXL_POOL_SOCKET="$WORK/none.sock" \
       AXL_POOL_QMP="$WORK/qmp.sock" AXL_POOL_AGENT_LATENCY=always \
       AXL_POOL_USED_MARK_FILE="$WORK/guest-used.L1" \
       AXL_POOL_QEMU_PID="$IDLE_PID" AXL_POOL_CLI="$WORK/axlpool" QEMU_DIR="$WORK/stub" \
       AXL_FIRMWARE_SEARCH="$WORK/fwxdg/qemu/firmware" \
       STUB_LOG="$WORK/stub.log" STUB_SCRIPT_COPY="$WORK/script.nsh" \
       STUB_TYPED="$WORK/typed.bin" STUB_TYPE_FAIL="$WORK/type.fail" STUB_TYPE_SLOW="$WORK/type.slow"
mkdir -p "$WORK/lease"
: > "$WORK/serial.log"
printf 'Loading driver at 0x1 EntryPoint=0x2 TcpDxe.efi\r\n' > "$WORK/firmware-debug.log"

RQ=("$PROJECT_DIR/scripts/run-qemu.sh" --no-cpu-warn --timeout 20)
# The knob UNSET (scripts/axl-common.sh axl_pool_cli): the default client,
# `axlvmpool` on PATH since the P7 cutover -- here a stand-in first on PATH
# that takes ARGS to the same stub, logging where it ran, so a run's calls
# can be compared, argv for argv, with the knob's.
mkdir -p "$WORK/vmshim"
{
    echo '#!/bin/bash'
    printf 'echo "$PWD" >> %q\n' "$WORK/shim-cwd.log"
    printf 'exec %q "$@"\n' "$WORK/axlpool"
} > "$WORK/vmshim/axlvmpool"
chmod +x "$WORK/vmshim/axlvmpool"
# rq_unset NAME ARGS...: rq with AXL_POOL_CLI unset and the shim on PATH;
# $WORK/shim-cwd.log holds each call's directory.
rq_unset() { : > "$WORK/shim-cwd.log"; AXL_POOL_CLI= PATH="$WORK/vmshim:$PATH" rq "$@"; }
# calls_norm: the stub's call log, a run's rq-<n> and host ports as N and P.
calls_norm() { sed -E -e 's/rq-[0-9]+/rq-N/g' -e 's/127\.0\.0\.1:[0-9]+/127.0.0.1:P/g' -e 's#"filename":"[^"]*"#"filename":"F"#g' "$WORK/stub.log"; }
# both NAME ARGS...: the run twice, the knob set then unset; prints "same"
# when the stub saw the same calls and every unset call ran from the
# caller's own directory (as a set knob's does), else both call logs and the
# directories.
both() {
    local name="$1" k u cwd
    shift
    rq "$name" "$@"
    k=$(calls_norm)
    rq_unset "$name-u" "$@"
    u=$(calls_norm)
    cwd=$(sort -u "$WORK/shim-cwd.log")
    if [[ -n "$k" && "$k" == "$u" && "$cwd" == "$PWD" ]]; then
        echo same
    else
        printf 'knob:\n%s\nunset:\n%s\ncwd: %s\n' "$k" "$u" "$cwd"
    fi
}
# rq NAME ARGS...: one run, its stdout+stderr in $WORK/NAME.out (as a caller
# captures it), its timing lines in $WORK/NAME.timing, its exit in RC.
rq() {
    local name="$1"
    shift
    : > "$WORK/stub.log"
    rm -f "$WORK/script.nsh"
    # Bounded: a sampler that never stopped (the leased guest outlives the
    # run) would hang the run, and must read as this test's failure.
    AXL_TEST_TIMING_LOG="$WORK/$name.timing" timeout 60 "${RQ[@]}" "$@" > "$WORK/$name.out" 2>&1
    RC=$?
}
# timing NAME: the run's timing lines, seconds as S -- and a booted run's boot
# reading as B, read or not (the stub's banner races its exit; a booted run's
# reading is test-timing-lines.sh's subject, not this test's). Less
# axl-build.sh's note that it waited for another build in the same tree: a
# run that builds (an --arch AARCH64 one) writes it there whenever the
# suite's aa64 tree is busy, and it is no part of the run's timing.
timing() {
    sed -E -e '/^axl-build\.sh: waited [0-9.]+ s for another build in /d' \
        -e 's/[0-9]+\.[0-9]{3}/S/g' -e '/mode=fg /s/ boot=(S|-) / boot=B /' "$WORK/$1.timing" 2>/dev/null
}
# out NAME: the run's captured output less the Shell-extraction notes a
# booted run prints when it finds the firmware's Shell (no part of this mode).
out() { grep -v 'Extracted Shell.efi' "$WORK/$1.out"; }
# booted NAME REASON ARGS...: the run boots (the stub QEMU's output, no
# axlpool call at all) and the timing log says REASON.
booted() {
    local name="$1" reason="$2"
    shift 2
    rq "$name" "$@"
    local got
    got="$RC|$(out "$name")|$(cat "$WORK/stub.log")|$(timing "$name")"
    same "boots: $reason" "$got" \
"0|BOOTED||run-qemu: booted inside a $AXL_POOL_CLASS lease: $reason
TIMING: run-qemu mode=fg guest=S boot=B rc=0"
}
