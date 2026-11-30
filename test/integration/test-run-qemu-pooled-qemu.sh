#!/bin/bash
# test-meta: arch=both needs= est=42 local-only=0 builds=sha256sum,net-latency-selftest guest=plain
# test-run-qemu-pooled-qemu.sh -- scripts/run-qemu.sh's pooled mode on a REAL
# leased guest (design §6.9; test-run-qemu-pooled.sh pins the rest host-only).
#
# Leased (the runner gives it a `plain` guest), every run-qemu.sh call below
# runs on the lease; booted (no pool), every one boots. The checks are the
# same either way -- the pass count balances -- and each pooled answer is held
# to the BOOTED answer of the same call (AXL_RUN_QEMU_POOL=0), exactly:
#   - an app with an --extra file and arguments (sha256sum of the file): the
#     same output a boot prints, and the file's real digest in it;
#   - a --nsh script with the boot's boilerplate (`fs0:`, `cd \`, `reset -s`)
#     that sets a volatile Shell variable: the same output;
#   - the NEXT run reads that variable: unset, as on a fresh boot -- the
#     mid-lease restore gave it a fresh machine;
#   - a --nsh naming the tool bare (`sha256sum data.txt`): found through the
#     Shell's path, as a boot finds it on its disk's root;
#   - a --nsh whose script leaves %lasterror% at 0xE (a `type` of a missing
#     file, then an `echo`, which sets no status): it RAN -- the agent reads a
#     script whose last status is 0xE as "not run", which made such a call
#     boot instead -- with the output a boot prints;
#   - --hostfwd auto:7777, foreground and --background (a second run in the
#     lease): the host reaches the guest's echo server through the port the
#     run said (lib/tcp-rtt.py), and the first run's port is forwarded by no
#     QEMU once the second has started (on a lease, its restore dropped it);
#   - a fixed host port another process holds: the refusal a boot reports;
#   - each run says how it ran: `mode=pooled` leased, `mode=fg` booted.
#
# Usage: ./test/integration/test-run-qemu-pooled-qemu.sh [--arch X64|AARCH64]

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"
source "$PROJECT_DIR/scripts/axl-common.sh"   # axl_alloc_host_port
export TEST_SKIP_RATCHET=1

ARCH="X64"
while [[ $# -gt 0 ]]; do
    case "$1" in
        --arch) ARCH="$2"; shift 2 ;;
        *) echo "ERROR: unknown arg '$1'"; exit 2 ;;
    esac
done
case "$ARCH" in
    X64)     NATIVE=x64 ;;
    AARCH64) NATIVE=aa64 ;;
    *) echo "ERROR: --arch X64|AARCH64"; exit 2 ;;
esac

PASS=0 FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL + 1)); }
same() {   # same NAME GOT WANT
    if [[ "$2" == "$3" ]]; then
        pass "$1"
    else
        fail "$1"
        diff <(printf '%s\n' "$2") <(printf '%s\n' "$3") | sed 's/^/      /'
    fi
}

WORK="$(mktemp -d -t axl-rqpq.XXXXXXXX)"
axl_trap_exit 'rm -rf "$WORK"'

if ! "$PROJECT_DIR/scripts/axl-build.sh" ARCH="$NATIVE" sha256sum net-latency-selftest > "$WORK/build.log" 2>&1; then
    echo "  FAIL: sha256sum and net-latency-selftest did not build (ARCH=$NATIVE)"
    tail -20 "$WORK/build.log"
    exit 1
fi
TOOL="$("$PROJECT_DIR/scripts/build-prefix.sh" --abs "$NATIVE")/tools/sha256sum.efi"
NETLAT="$("$PROJECT_DIR/scripts/build-prefix.sh" --abs "$NATIVE")/net-latency-selftest.efi"
printf 'pooled run-qemu.sh\n' > "$WORK/data.txt"
DIGEST=$(sha256sum "$WORK/data.txt" | cut -d' ' -f1)

if [[ -n "${AXL_POOL_AGENT:-}" ]]; then MODE="pooled"; else MODE="fg"; fi
if [[ "$MODE" == pooled ]]; then
    echo "=== run-qemu.sh on a leased ${AXL_POOL_CLASS:-?} guest ($ARCH) ==="
else
    echo "=== run-qemu.sh on booted guests ($ARCH) ==="
fi

# rq NAME ARGS...: one run as a caller makes it (stdout+stderr captured), the
# DEBUG leak verdict's clock stamp normalised away; its TIMING lines kept in
# $WORK/NAME.timing (and appended to this test's own log).
rq() {
    local name="$1"
    shift
    AXL_TEST_TIMING_LOG="$WORK/$name.timing" timeout 120 "$PROJECT_DIR/scripts/run-qemu.sh" \
        --arch "$ARCH" --timeout 40 "$@" 2>&1 \
        | grep -v 'Extracted Shell.efi' | sed -E 's/^[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]+ //' \
        > "$WORK/$name.out"
    if [[ -n "${AXL_TEST_TIMING_LOG:-}" && -f "$WORK/$name.timing" ]]; then
        cat "$WORK/$name.timing" >> "$AXL_TEST_TIMING_LOG"
    fi
}
# how NAME: how the run went, from its TIMING line.
how() { grep -o '^TIMING: run-qemu mode=[a-z]*' "$WORK/$1.timing" 2>/dev/null | sed 's/.*mode=//'; }

printf '@echo -off\r\nfs0:\r\ncd \\\r\nset -v RQPOOL set\r\necho rq=[%%RQPOOL%%]\r\nreset -s\r\n' > "$WORK/set.nsh"
printf '@echo -off\r\necho rq=[%%RQPOOL%%]\r\n' > "$WORK/read.nsh"
# A bare tool name, as most scripts write it: a boot's Shell finds the .efi
# on its disk's root through `path` (and the file beside it once `fs0:`
# gives the script a current directory).
printf '@echo -off\r\nfs0:\r\nsha256sum data.txt\r\n' > "$WORK/bare.nsh"
# ...and without `fs0:`, a relative name finds nothing on a boot: the same
# on the lease (the run does not enter its directory).
printf '@echo -off\r\nsha256sum data.txt\r\n' > "$WORK/nocwd.nsh"
# A script whose last status is 0xE (not found): it still ran.
printf '@echo -off\r\ntype nosuch.txt\r\necho after-not-found\r\n' > "$WORK/notfound.nsh"

rq app --extra "$WORK/data.txt" "$TOOL" data.txt
rq set --nsh "$WORK/set.nsh" "$TOOL"
rq read --nsh "$WORK/read.nsh" "$TOOL"
rq bare --nsh "$WORK/bare.nsh" --extra "$WORK/data.txt" "$TOOL"
rq nocwd --nsh "$WORK/nocwd.nsh" --extra "$WORK/data.txt" "$TOOL"
rq notfound --nsh "$WORK/notfound.nsh" "$TOOL"
# The same calls booted: the answer each pooled one is held to.
AXL_RUN_QEMU_POOL=0 rq app-b --extra "$WORK/data.txt" "$TOOL" data.txt
AXL_RUN_QEMU_POOL=0 rq set-b --nsh "$WORK/set.nsh" "$TOOL"
AXL_RUN_QEMU_POOL=0 rq read-b --nsh "$WORK/read.nsh" "$TOOL"
AXL_RUN_QEMU_POOL=0 rq bare-b --nsh "$WORK/bare.nsh" --extra "$WORK/data.txt" "$TOOL"
AXL_RUN_QEMU_POOL=0 rq nocwd-b --nsh "$WORK/nocwd.nsh" --extra "$WORK/data.txt" "$TOOL"
AXL_RUN_QEMU_POOL=0 rq notfound-b --nsh "$WORK/notfound.nsh" "$TOOL"

same "the six runs ran $MODE" \
    "$(how app) $(how set) $(how read) $(how bare) $(how nocwd) $(how notfound)" \
    "$MODE $MODE $MODE $MODE $MODE $MODE"
same "the booted controls booted" \
    "$(how app-b) $(how set-b) $(how read-b) $(how bare-b) $(how nocwd-b) $(how notfound-b)" \
    "fg fg fg fg fg fg"
same "an app with an --extra file: the output a boot prints" "$(cat "$WORK/app.out")" \
    "$(cat "$WORK/app-b.out")"
if grep -qx "$DIGEST  data.txt" "$WORK/app.out"; then
    pass "...the staged file's real digest in it"
else
    fail "...the staged file's real digest in it ($DIGEST)"
    sed 's/^/      /' "$WORK/app.out"
fi
same "a --nsh with the boot's boilerplate: the output a boot prints" "$(cat "$WORK/set.out")" \
    "$(cat "$WORK/set-b.out")"
same "...which set the variable" "$(grep '^rq=' "$WORK/set.out")" "rq=[set]"
same "the next run: a fresh machine, the variable unset as on a boot" "$(cat "$WORK/read.out")" \
    "$(cat "$WORK/read-b.out")"
same "...not the earlier run's value" "$(grep -c '^rq=\[set\]' "$WORK/read.out")" "0"
same "a bare tool name in a --nsh: found as on a boot, the same output" "$(cat "$WORK/bare.out")" \
    "$(cat "$WORK/bare-b.out")"
same "...the digest, not 'is not recognized'" "$(grep -c "^$DIGEST  data.txt\$" "$WORK/bare.out")" "1"
same "a --nsh without fs0: the output a boot prints (no current directory there)" \
    "$(cat "$WORK/nocwd.out")" "$(cat "$WORK/nocwd-b.out")"

same "a --nsh whose last status is 0xE: the output a boot prints" \
    "$(cat "$WORK/notfound.out")" "$(cat "$WORK/notfound-b.out")"
same "...which ran to its last line" "$(grep -cx 'after-not-found' "$WORK/notfound.out")" "1"

echo "=== --hostfwd: the host reaches the guest's server through the forward ==="
# net-latency-selftest.efi `always async 7777`: a line echo server on guest
# port 7777 that serves ONE connection, printing LATENCY-READY once it listens
# and LATENCY-DONE once its client quits; lib/tcp-rtt.py is that client.
# rtt PORT: a few round trips through host port PORT. The forward's host side
# accepts at once; a guest whose network is not up yet answers nothing, so
# each reply is waited for up to 90 s (the connection reaches the server once
# it listens) -- never retried then, as the server serves ONE connection. Only
# a guest that REFUSED it (up, not listening yet: the echo comes back empty,
# or reset) is tried again.
rtt() {
    local out="" end=$(( SECONDS + 150 ))
    [[ "$1" =~ ^[1-9][0-9]*$ ]] || { echo "no port"; return; }
    # Bounded as a whole: a port nothing listens on (no forward) refuses
    # every attempt, for --connect-timeout each.
    while (( SECONDS < end )); do
        out=$(python3 "$SCRIPT_DIR/lib/tcp-rtt.py" 127.0.0.1 "$1" --count 5 --connect-timeout 10 \
                  --io-timeout 90 2>&1) && break
        [[ "$out" == *"was b''"* || "$out" == *"cannot connect"* || "$out" == *ConnectionResetError* ]] || break
        sleep 1
    done
    sed -E 's/ median_ms=.*//' <<< "$out"
}
# qemu_listens PORT: how many QEMU processes listen on host port PORT.
qemu_listens() { ss -Hltnp "sport = :$1" 2>/dev/null | grep -c 'qemu-system'; }
# A foreground run: the port said on stderr before the guest's server starts,
# the run's output after it ends (read as it is written).
AXL_TEST_TIMING_LOG="$WORK/fwfg.timing" timeout 120 "$PROJECT_DIR/scripts/run-qemu.sh" \
    --arch "$ARCH" --timeout 60 --net --hostfwd auto:7777 "$NETLAT" always async 7777 \
    > "$WORK/fwfg.out" 2>&1 &
FWFG=$!
P1=""
for (( k = 0; k < 600; k++ )); do
    P1=$(sed -n 's/^\[run-qemu\] HOSTFWD_7777=//p' "$WORK/fwfg.out")
    [[ -z "$P1" ]] || break
    kill -0 "$FWFG" 2>/dev/null || break
    sleep 0.1
done
same "a foreground run: the round trips through its auto port" "$(rtt "${P1:-0}")" "RTT n=5"
wait "$FWFG"
same "...the run ended 0 when its server did, ran $MODE" \
    "$?|$(grep -c '^LATENCY-DONE period=' "$WORK/fwfg.out")|$(how fwfg)" "0|1|$MODE"
[[ -n "${AXL_TEST_TIMING_LOG:-}" ]] && cat "$WORK/fwfg.timing" >> "$AXL_TEST_TIMING_LOG"
# The first run's port kept from the allocator from here (its own claim went
# with it): the next run must not draw it, or the check that no QEMU forwards
# it any more would read the next run's forward.
if [[ "$P1" =~ ^[0-9]+$ ]]; then
    exec {P1FD}>"$AXL_PORT_LOCK_DIR/$P1.lock"
    flock -n "$P1FD" || true
fi
# A --background run after it (on a lease, the second run of the lease: its
# restore drops the first run's forward).
printf '@echo -off\r\nnet-latency-selftest.efi always async 7777\r\n' > "$WORK/fwbg.nsh"
AXL_TEST_TIMING_LOG="$WORK/fwbg.timing" timeout 120 "$PROJECT_DIR/scripts/run-qemu.sh" \
    --arch "$ARCH" --background --timeout 120 --net --hostfwd auto:7777 --nsh "$WORK/fwbg.nsh" \
    "$NETLAT" > "$WORK/fwbg.out" 2>&1
BGQ=$(sed -n 's/^QEMU_PID=//p' "$WORK/fwbg.out")
BGS=$(sed -n 's/^SERIAL_LOG=//p' "$WORK/fwbg.out")
P2=$(sed -n 's/^HOSTFWD_7777=//p' "$WORK/fwbg.out")
for (( k = 0; k < 600; k++ )); do
    grep -aq 'LATENCY-READY' "$BGS" 2>/dev/null && break
    kill -0 "${BGQ:-0}" 2>/dev/null || break
    sleep 0.1
done
same "a --background run: HOSTFWD_7777= beside QEMU_PID=, the server up" \
    "$([[ "$P2" =~ ^[0-9]+$ ]] && echo port)|$([[ -n "$BGQ" ]] && echo pid)|$(grep -ac 'LATENCY-READY mode=always' "$BGS" 2>/dev/null)" \
    "port|pid|1"
same "...a QEMU listens on its port (a control for the check below)" "$(qemu_listens "${P2:-0}")" "1"
same "...and the first run's port is forwarded by no QEMU any more" "$(qemu_listens "${P1:-0}")" "0"
[[ -n "${P1FD:-}" ]] && exec {P1FD}>&-   # its job done
same "...the round trips through its port" "$(rtt "${P2:-0}")" "RTT n=5"
for (( k = 0; k < 100; k++ )); do
    grep -aq '^LATENCY-DONE' "$BGS" 2>/dev/null && break
    sleep 0.1
done
same "...its server done" "$(grep -ac '^LATENCY-DONE period=' "$BGS" 2>/dev/null)" "1"
[[ -n "$BGQ" ]] && kill "$BGQ" 2>/dev/null
for (( k = 0; k < 100; k++ )); do grep -q '^TIMING: run-qemu' "$WORK/fwbg.timing" 2>/dev/null && break; sleep 0.1; done
same "...it ran $MODE" "$(how fwbg | sed 's/^bg$/fg/')" "$MODE"
[[ -n "${AXL_TEST_TIMING_LOG:-}" ]] && cat "$WORK/fwbg.timing" >> "$AXL_TEST_TIMING_LOG"
# A fixed host port another process holds: the run fails as a booted one does.
HP=""
axl_alloc_host_port HP
python3 -c 'import socket,sys,time
s=socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("0.0.0.0", int(sys.argv[1]))); s.listen(1); time.sleep(120)' "$HP" &
HOLDER=$!
for (( k = 0; k < 50; k++ )); do [[ -n "$(ss -Hltn "sport = :$HP" 2>/dev/null)" ]] && break; sleep 0.1; done
rq fwheld --net --hostfwd "$HP:7777" "$NETLAT" always async 7777
AXL_RUN_QEMU_POOL=0 rq fwheld-b --net --hostfwd "$HP:7777" "$NETLAT" always async 7777
kill "$HOLDER" 2>/dev/null
wait "$HOLDER" 2>/dev/null
REFUSAL="ERROR: run-qemu.sh — QEMU refused its network device: a host port is already in use."
same "a host port taken: the refusal a boot reports, and nothing ran ($MODE)" \
    "$(grep -cxF "$REFUSAL" "$WORK/fwheld.out")|$(grep -c 'LATENCY-' "$WORK/fwheld.out")|$(how fwheld)" "1|0|$MODE"
same "...the booted control: the same" \
    "$(grep -cxF "$REFUSAL" "$WORK/fwheld-b.out")|$(grep -c 'LATENCY-' "$WORK/fwheld-b.out")" "1|0"

printf 'run-qemu-pooled-qemu (%s): %d passed, %d failed\n' "$ARCH" "$PASS" "$FAIL"
[[ $FAIL -eq 0 && $PASS -gt 0 ]]
