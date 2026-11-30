#!/bin/bash
# test-meta: arch=both needs=socat est=21 local-only=0 guest=plain
# guest=plain (2026-11-14): the idle and defer-chain runs are run-qemu.sh
#   --background --serial-socket calls, which run on the leased guest
#   (run-qemu.sh's pooled --background: the console handed to a Shell, the
#   socket's bytes typed into the guest's serial input -- the 0x03 is a real
#   serial Ctrl-C there too). defer-chain-boot boots inside the lease, said
#   on the TIMING channel: --boot-target (no Shell at all) is its subject.
# arch=both since 2026-08-19 -- but the script ignored --arch until
# 2026-11-14, so that "AARCH64" pass built and booted X64; it now builds and
# runs the arch it is given.
# test-yield-ctrlc.sh — end-to-end proof that Ctrl-C routes through
# the axl_yield → default-exit → atexit path for a UEFI app running
# in QEMU.
#
# Timings: on a modern laptop + TCG the demo reaches the idle marker
# within ~12-18 s of launch (firmware + shell boot dominate); the
# CPU-idle check, Ctrl-C delivery, and clean-exit marker detection
# add ~3-4 s. The whole test completes in well under 30 s on success.
#
# The demo at test/integration/yield-test.c does a CPU-bound
# axl_array_sort (instrumented with axl_yield every 1024 outer iters),
# then enters axl_loop_run on the default loop. An axl_atexit
# callback prints a unique SHUTDOWN-MARKER line. The harness:
#
#   1. Builds the demo via axl-cc (requires scripts/install.sh first).
#   2. Launches QEMU in background with serial on a UNIX socket.
#   3. Waits for "entering idle" to appear in the serial log.
#   4. Samples the QEMU process's CPU in the app's idle loop (2 s) before
#      sending anything, and after the exit holds it to the same guest's
#      idle floor at its Shell prompt plus IDLE_MARGIN.
#   5. Writes a single 0x03 byte to the socket (Ctrl-C).
#   6. Greps for SHUTDOWN-MARKER in the log; that marker proves the
#      atexit callback ran, which proves the whole signal path:
#      shell break → backend notify → axl_signal on_break →
#      g_axl_interrupted set → loop observes → axl_loop_run returns →
#      main returns → _axl_cleanup → atexit list fires.
#
# It runs three times. YIELD_MODE=idle is the sequence above.
# YIELD_MODE=defer-chain runs the demo with a deferred callback that re-queues
# itself for ever, so the loop never waits -- it only CHECKS its events each
# iteration -- and the QEMU CPU must be BUSY (>= 50%) rather than idle before
# the 0x03 is sent: the serial Ctrl-C must still end the program. Under the
# Shell, the Shell itself turns a serial 0x03 into its break, which the loop
# reads every iteration, so that run passes even without the loop checking
# the console. YIELD_MODE=defer-chain-boot boots the demo AS the boot loader
# (--boot-target), with no Shell: there the only way a serial 0x03 is seen is
# the loop's own check of ConIn for it.
#
# Usage:
#   scripts/install.sh --arch x64     # one-time, produces stage/bin/axl-cc
#   test/integration/test-yield-ctrlc.sh
#
# Requires: socat, a staged SDK at out/ (from scripts/install.sh).

set -e

# --arch X64|AARCH64, as the runner passes it. Until 2026-11-14 the script
# ignored it, so its "AARCH64" run built and booted X64 (arch=both since
# 2026-08-19 rested on that run).
ARCH=X64
args=("$@")
while [[ $# -gt 0 ]]; do
    case "$1" in
        --arch) ARCH="$2"; shift 2 ;;
        *) echo "ERROR: unknown arg '$1'" >&2; exit 2 ;;
    esac
done
case "$ARCH" in
    X64)     NATIVE=x64 ;;
    AARCH64) NATIVE=aa64 ;;
    *) echo "ERROR: --arch X64|AARCH64" >&2; exit 2 ;;
esac
set -- "${args[@]}"

if [[ -z "${YIELD_MODE:-}" ]]; then
    rc=0
    YIELD_MODE=idle "$0" "$@" || rc=1
    YIELD_MODE=defer-chain "$0" "$@" || rc=1
    YIELD_MODE=defer-chain-boot "$0" "$@" || rc=1
    exit $rc
fi
echo "=== yield-ctrlc: $YIELD_MODE ==="
EFI_ARGS=()
QEMU_MODE=()
CC_DEFS=()
case "$YIELD_MODE" in
    defer-chain)      EFI_ARGS=(defer-chain) ;;
    defer-chain-boot) QEMU_MODE=(--boot-target); CC_DEFS=(-DYIELD_TEST_DEFER_CHAIN) ;;
esac

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
# shellcheck source=../../scripts/axl-common.sh
source "$PROJECT_DIR/scripts/axl-common.sh"

AXL_CC="$("$PROJECT_DIR/scripts/sdk-prefix.sh" --abs)/bin/axl-cc"
RUN_QEMU="$PROJECT_DIR/scripts/run-qemu.sh"
DEMO_C="$SCRIPT_DIR/yield-test.c"

TMP=$(mktemp -d)
EFI="$TMP/yield-test.efi"
SOCK="$TMP/serial.sock"
QIN="$TMP/stdin.fifo"
LOG="$TMP/serial.log"
RUN_LOG="$TMP/run.out"

cleanup() {
    [[ -n "$BRIDGE_PID"     ]] && kill "$BRIDGE_PID"     2>/dev/null || true
    [[ -n "$QEMU_PID"       ]] && kill -9 "$QEMU_PID"    2>/dev/null || true
    exec 9>&- 2>/dev/null || true
    rm -rf "$TMP"
}
axl_trap_exit cleanup

# Prereqs
if ! command -v socat >/dev/null 2>&1; then
    echo "ERROR: socat is required for this test" >&2
    exit 2
fi
if [[ ! -x "$AXL_CC" ]]; then
    echo "ERROR: $AXL_CC not found; run scripts/install.sh --arch $NATIVE first" >&2
    exit 2
fi
if [[ ! -f "$DEMO_C" ]]; then
    echo "ERROR: demo source missing: $DEMO_C" >&2
    exit 2
fi

# Build the demo (debug so AXL_MEM_DEBUG final leak report appears in
# the serial log as an additional exit-path signal).
"$AXL_CC" --arch "$NATIVE" --debug "${CC_DEFS[@]}" "$DEMO_C" -o "$EFI" >/dev/null

# Launch QEMU in background. --serial-socket exposes the guest serial
# as a UNIX socket. QEMU's chardev with server=on,wait=off accepts a
# SINGLE bidirectional client connection — that's why the previous
# two-socat split (one for reading, one for writing) couldn't work:
# the second connection was rejected, and 0x03 never reached the
# guest. We now run a single bidirectional socat that reads from a
# control FIFO AND tees the socket output to the log file.
# QEMU's outer timeout: 60 s on KVM, 240 s on TCG. The test's own
# inner polling (idle_wait_iters etc.) gives up earlier on success
# paths; this just keeps QEMU alive long enough for slow TCG boots.
qemu_timeout=60
if [[ "$ARCH" == AARCH64 || ! -r /dev/kvm || ! -w /dev/kvm ]]; then   # TCG
    qemu_timeout=240
fi
"$RUN_QEMU" \
    --arch "$ARCH" --background --timeout "$qemu_timeout" "${QEMU_MODE[@]}" \
    --serial-socket "$SOCK" \
    "$EFI" "${EFI_ARGS[@]}" > "$RUN_LOG" 2>&1

QEMU_PID=$(grep -oP '^QEMU_PID=\K\d+' "$RUN_LOG")
if [[ -z "$QEMU_PID" ]]; then
    echo "ERROR: could not capture QEMU pid"; cat "$RUN_LOG"; exit 1
fi
echo "launched QEMU pid=$QEMU_PID (socket=$SOCK)"
# run-qemu.sh's QEMU_PID is its `timeout` wrapper booted, and the run's
# stand-in on a lease -- not QEMU: sampling it reads ~0% whatever the guest
# does, which once made the idle check below pass without looking.
# GUEST_QEMU_PID= is the QEMU process itself (the leased guest's, pooled).
CPU_PID=$(grep -oP '^GUEST_QEMU_PID=\K\d+' "$RUN_LOG" || true)
if [[ -z "$CPU_PID" || "$(cat "/proc/$CPU_PID/comm" 2>/dev/null)" != qemu-system* ]]; then
    echo "ERROR: no QEMU process to sample (GUEST_QEMU_PID=${CPU_PID:-none})"
    cat "$RUN_LOG"
    exit 1
fi

# Wait for QEMU to create the socket (should be sub-second)
for _ in $(seq 1 50); do
    [[ -S "$SOCK" ]] && break
    sleep 0.1
done
[[ -S "$SOCK" ]] || { echo "ERROR: serial socket never appeared"; exit 1; }

mkfifo "$QIN"

# Hold the FIFO writer open in the shell BEFORE starting socat so
# socat's stdin doesn't see EOF immediately when no other writer is
# attached. fd 9 is the long-lived writer; the cleanup trap closes
# it on exit. Opening O_RDWR (<>) avoids the no-reader block on the
# named pipe.
exec 9<>"$QIN"

# Single bidirectional bridge using socat's stdio mode.
#   stdin   ← QIN ← shell fd 9 ← printf '\x03' (host control)
#   stdout  → tee → LOG (guest serial output)
# socat copies stdin → socket, socket → stdout. tee appends socat's
# stdout (the guest's serial output) to LOG. Drops tee's stdout
# because nothing further consumes it.
socat - "UNIX-CONNECT:$SOCK" < "$QIN" | tee -a "$LOG" > /dev/null &
BRIDGE_PID=$!

# Wait briefly for socat to actually open the socket — if it fails
# we'd hang forever waiting for the idle marker.
for _ in $(seq 1 30); do
    grep -q "" "$LOG" 2>/dev/null && break    # any byte means it's running
    [[ -n $(lsof -tU "$SOCK" 2>/dev/null) ]] && break
    sleep 0.1
done

# Wait for the "entering idle" marker. KVM finishes the sort+boot
# inside ~12-18 s; TCG (CI runners with no /dev/kvm access) needs
# ~3-4x longer because the array sort runs slower. Bump the budget
# accordingly.
idle_wait_iters=100   # 25 s at 0.25 s/iter
if [[ "$ARCH" == AARCH64 || ! -r /dev/kvm || ! -w /dev/kvm ]]; then   # TCG
    idle_wait_iters=480   # 120 s for TCG
fi
echo "waiting for idle marker..."
for _ in $(seq 1 "$idle_wait_iters"); do
    grep -q "entering idle" "$LOG" 2>/dev/null && break
    sleep 0.25
done
if ! grep -q "entering idle" "$LOG" 2>/dev/null; then
    echo "ERROR: idle marker never appeared; showing first 80 log lines:"
    sed -n '1,80p' "$LOG"
    exit 1
fi
echo "idle marker seen"

# cpu_pct SECS: the guest QEMU's CPU over SECS, in percent of one core, one
# decimal (proc_cpu_cores, axl-common.sh: utime+stime over the window). The
# window sets the resolution -- a jiffy is 1/CLK_TCK s, so at 100 Hz 0.4 s
# made one jiffy 2.5%, and the old "<5%" idle check allowed ONE jiffy: inside
# a leased guest's idle floor (its NIC, the agent's tick), a coin flip. 2 s
# gives 0.5% a jiffy; proc_cpu_cores reports hundredths of a core, so 1%.
cpu_pct() {
    local cores
    cores=$(proc_cpu_cores "$CPU_PID" "$1") || return 1
    awk -v c="$cores" 'BEGIN { printf "%.1f", c * 100 }'
}
# THE IDLE CONTRACT. The app idles in axl_loop_run, blocked in WaitForEvent
# as the Shell at its prompt is, so the two read the same: the floor is the
# machine's, not the app's (its NIC and timers; higher on a lease, where the
# agent's network stack is up). So:
#   - PASS when the app's idle loop reads <= the prompt's (the baseline) +
#     IDLE_MARGIN points. Measured 2026-11-14 (8 runs, both arches, booted
#     and leased, a loaded host): app and prompt within 1 point of each
#     other, at 1-4%. 5 points keeps 5x that spread as headroom and still
#     catches a PARTIAL regression -- a loop waking on a 1 ms timer poll
#     reads well above it -- where a spin (~100%, the defer-chain runs'
#     control) is caught by any margin.
#   - FAIL, never pass, when the baseline itself is over BASE_CEILING: a
#     guest whose idle Shell burns that much is no floor to judge against
#     (anything sits within a margin of it).
IDLE_MARGIN=5
BASE_CEILING=25

if [[ "$YIELD_MODE" == defer-chain* ]]; then
    # The control: the chain really keeps the loop from waiting -- and so
    # the sampler shows it sees a busy guest.
    for attempt in 1 2 3; do
        cpu=$(cpu_pct 1) || { echo "ERROR: cannot sample pid $CPU_PID"; exit 1; }
        echo "  CPU sample $attempt: ${cpu}% of one core"
        if awk -v c="$cpu" 'BEGIN { exit !(c >= 50) }'; then
            echo "CPU confirmed busy (>=50%, the chain is running); sending Ctrl-C"
            break
        fi
    done
    if ! awk -v c="$cpu" 'BEGIN { exit !(c >= 50) }'; then
        echo "ERROR: QEMU CPU stayed <50% for 3 samples; the defer chain is not running"
        tail -30 "$LOG"
        exit 1
    fi
else
    # Judged after the Ctrl-C, against this guest at its Shell prompt.
    IDLE_CPU=$(cpu_pct 2) || { echo "ERROR: cannot sample pid $CPU_PID"; exit 1; }
    echo "  CPU in the app's idle loop: ${IDLE_CPU}% of one core (2 s)"
fi

# Inject Ctrl-C (0x03, ETX) via the FIFO held open on fd 9.
printf '\x03' > "$QIN"
echo "Ctrl-C (0x03) sent"

# Wait for SHUTDOWN-MARKER — shutdown path should complete in <2 s.
echo "waiting for SHUTDOWN-MARKER..."
for _ in $(seq 1 20); do
    grep -q "SHUTDOWN-MARKER" "$LOG" 2>/dev/null && break
    sleep 0.25
done

echo ""
if ! grep -q "SHUTDOWN-MARKER" "$LOG"; then
    echo "=== FAIL: SHUTDOWN-MARKER never appeared ==="
    echo ""
    tail -40 "$LOG"
    exit 1
fi
# The default (no-handler) break path must print the universal interrupt
# notice on stderr — proof every tool self-announces a Ctrl-C exit.
if ! grep -qF "Interrupted (Ctrl-C)" "$LOG"; then
    echo "=== FAIL: Ctrl-C shutdown ran but the 'Interrupted (Ctrl-C)' notice is missing ==="
    echo ""
    tail -40 "$LOG"
    exit 1
fi
if [[ "$YIELD_MODE" == idle ]]; then
    # The baseline: this guest's own idle floor, at the Shell prompt the run
    # leaves once the app has exited (booted, the startup script's end;
    # pooled, the typed script's) -- the same machine, NIC and tick, nothing
    # of the app left. A booted guest boots straight into the app, so there
    # is no prompt BEFORE it: taken after, on both paths. The prompt
    # (`FS0:\>`, a lease's `FS2:\lease-1\rq-1\>`) ends in `\>`.
    for _ in $(seq 1 40); do
        sed -n '/SHUTDOWN-MARKER/,$p' "$LOG" | grep -c -aF '\>' > /dev/null && break
        sleep 0.25
    done
    if ! sed -n '/SHUTDOWN-MARKER/,$p' "$LOG" | grep -c -aF '\>' > /dev/null; then
        echo "=== FAIL: no Shell prompt after the app exited (for the idle baseline) ==="
        tail -20 "$LOG"
        exit 1
    fi
    sleep 1
    BASE_CPU=$(cpu_pct 2) || { echo "ERROR: cannot sample pid $CPU_PID"; exit 1; }
    echo "  CPU at the Shell prompt after it (the baseline): ${BASE_CPU}% of one core (2 s)"
    if ! awk -v b="$BASE_CPU" -v c="$BASE_CEILING" 'BEGIN { exit !(b <= c) }'; then
        echo "=== FAIL: the guest's idle floor is too high to judge the app against: ${BASE_CPU}% at its Shell prompt, over ${BASE_CEILING}% ==="
        exit 1
    fi
    if ! awk -v i="$IDLE_CPU" -v b="$BASE_CPU" -v m="$IDLE_MARGIN" 'BEGIN { exit !(i <= b + m) }'; then
        echo "=== FAIL: the app was not idle: ${IDLE_CPU}% in its idle loop, over the prompt's ${BASE_CPU}% + ${IDLE_MARGIN} ==="
        exit 1
    fi
    echo "CPU confirmed idle: ${IDLE_CPU}% <= ${BASE_CPU}% + ${IDLE_MARGIN}"
fi
echo "=== PASS ($YIELD_MODE): Ctrl-C routed through yield → auto-exit → atexit, notice printed ==="
echo ""
grep -E "yield-test:|SHUTDOWN-MARKER|Interrupted \(Ctrl-C\)|mem: no leaks" "$LOG" || true
exit 0
