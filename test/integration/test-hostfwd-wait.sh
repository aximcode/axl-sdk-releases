#!/bin/bash
# test-meta: arch=none needs=python3 est=10 local-only=0 guest=none
# guest=none: harness test: real `-M none` QEMU processes with a slirp
#   -netdev, no firmware, no UEFI guest.
# test-hostfwd-wait.sh -- the hostfwd verdict test_run_background waits for
# (axl_hostfwd_wait in scripts/axl-common.sh), against REAL QEMU.
#
# QEMU refuses its whole -netdev when one hostfwd cannot bind, so a launcher
# must not hand a guest over before that verdict. Launchers waited for it
# (2 s at most) forwards or none; now only a guest that forwards waits.
# Pinned, exactly:
#   nofwd     no forward: no wait at all, the guest running
#   fwd       a forward QEMU binds: the wait runs to its bound, the guest
#             running
#   fwdjson   the same forward in a JSON -netdev ("hostfwd":)
#   fwdcfg    the same forward in a -readconfig file
#   held      a forward on a port another process LISTENs on: QEMU's
#             refusal is reported, return 1, and the QEMU is gone
# run-qemu.sh's own --background launch is pinned against a stub QEMU in
# test-run-qemu-pooled-bg.sh (its timing seams need the stub).
#
# Host-only: nothing is built. Every QEMU this starts is killed by PID.
#
# Usage: ./test/integration/test-hostfwd-wait.sh

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"

WORK="$(mktemp -d -t axl-hfwait.XXXXXXXX)"
PIDS=()
cleanup() {
    local p
    for p in "${PIDS[@]}"; do kill -9 "$p" 2>/dev/null; done
    rm -rf "$WORK"
}
axl_trap_exit cleanup

PASS=0; FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL + 1)); }
same() {
    if [[ "$2" == "$3" ]]; then
        pass "$1"
    else
        fail "$1"
        diff <(printf '%s\n' "$2") <(printf '%s\n' "$3") | sed 's/^/      /'
    fi
}

# shellcheck source=scripts/axl-common.sh
source "$PROJECT_DIR/scripts/axl-common.sh"
QEMU=$(find_qemu X64) || { echo "  FAIL: no qemu-system-x86_64"; exit 1; }
IDLE_QEMU=("$QEMU" -M none -display none -S -monitor none -serial none -nodefaults)

# run_bg NAME [QEMU-ARG...]: test_run_background in a child shell over an
# idle QEMU with QEMU-ARG... appended (none = no -netdev). Writes NAME.res:
# "<rc>|<wait ticks>|<QEMU alive after>", and
# the QEMU pid to NAME.qpid. A tick is one `grep -qa` of QEMU's refusal --
# the wait's alone -- counted by a grep that shadows the real one.
run_bg() {
    local name="$1"
    shift
    local netdev=("$@")
    cat > "$WORK/$name.sh" << EOF
source "$PROJECT_DIR/test/integration/common-test.sh"
set +e
CPU_WARN=false
CPU_REPORT=false
TEST_TMPDIR="$WORK/$name.d"
TEST_LOG="$WORK/$name.log"
mkdir -p "\$TEST_TMPDIR"
TEST_QEMU_CMD=($(printf '%q ' "${IDLE_QEMU[@]}" ${netdev[@]+"${netdev[@]}"}))
TICKS=0
grep() {
    [[ "\${1:-}" == -qa && "\${2:-}" == "Could not set up host forwarding rule" ]] && TICKS=\$((TICKS + 1))
    command grep "\$@"
}
test_run_background; rc=\$?
alive=no
kill -0 "\$TEST_QEMU_PID" 2>/dev/null && alive=yes
echo "\$TEST_QEMU_PID" > "$WORK/$name.qpid"
echo "\$rc|\$TICKS|\$alive" > "$WORK/$name.res"
kill -9 "\$TEST_QEMU_PID" 2>/dev/null
EOF
    timeout 30 bash "$WORK/$name.sh" > "$WORK/$name.out" 2>&1
    local q
    q=$(cat "$WORK/$name.qpid" 2>/dev/null) && [[ -n "$q" ]] && PIDS+=("$q")
    cat "$WORK/$name.res" 2>/dev/null || echo "no result"
}

echo "=== nofwd: test_run_background, no forward ==="
same "no forward: no wait at all, the guest running" "$(run_bg nofwd)" "0|0|yes"

echo "=== fwd: test_run_background, a forward QEMU binds ==="
fport=""
axl_alloc_host_port fport
same "a forward QEMU binds: the wait runs to its bound, the guest running" \
    "$(run_bg fwd -netdev "user,id=n0,hostfwd=tcp:127.0.0.1:$fport-:7000")" "0|$AXL_HOSTFWD_WAIT_TICKS|yes"

# QEMU takes a -netdev as JSON too, and a whole -netdev from a -readconfig
# file: neither has a `hostfwd=` in the command line, and either forward can
# be refused, so each waits as the keyval form does. QEMU alive after the
# wait is the control that it took the forward rather than refusing the
# argument.
echo "=== fwd-json: test_run_background, a forward in a JSON -netdev ==="
jport=""
axl_alloc_host_port jport
same "a JSON -netdev forward QEMU binds: the wait runs to its bound, the guest running" \
    "$(run_bg fwdjson -netdev "{\"type\":\"user\",\"id\":\"n0\",\"hostfwd\":[{\"str\":\"tcp:127.0.0.1:$jport-:7000\"}]}")" \
    "0|$AXL_HOSTFWD_WAIT_TICKS|yes"

echo "=== fwd-readconfig: test_run_background, a forward in a -readconfig file ==="
cport=""
axl_alloc_host_port cport
printf '[netdev "n0"]\n  type = "user"\n  hostfwd = "tcp:127.0.0.1:%s-:7000"\n' "$cport" > "$WORK/fwd.cfg"
same "a -readconfig forward QEMU binds: the wait runs to its bound, the guest running" \
    "$(run_bg fwdcfg -readconfig "$WORK/fwd.cfg")" "0|$AXL_HOSTFWD_WAIT_TICKS|yes"

echo "=== held: test_run_background, a forward on a port another process holds ==="
hport=""
axl_alloc_host_port hport
python3 -c 'import socket,sys,time
s=socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", int(sys.argv[1]))); s.listen(1); time.sleep(30)' "$hport" &
HOLDER=$!
PIDS+=("$HOLDER")
for (( k = 0; k < 50; k++ )); do [[ -n "$(ss -Hltn "sport = :$hport" 2>/dev/null)" ]] && break; sleep 0.1; done
# rc 1, the QEMU gone, the refusal said.
res=$(run_bg held -netdev "user,id=n0,hostfwd=tcp:127.0.0.1:$hport-:7000")
IFS='|' read -r rc n alive <<< "$res"
same "a port another process LISTENs on: the refusal reported, return 1, the QEMU gone" \
    "$rc|$alive|$(grep -cxF "ERROR: held.sh — QEMU refused its network device: a host port is already in use." "$WORK/held.out")" \
    "1|no|1"
kill "$HOLDER" 2>/dev/null

echo
echo "hostfwd-wait: $PASS passed, $FAIL failed"
[[ $FAIL -eq 0 && $PASS -gt 0 ]]
