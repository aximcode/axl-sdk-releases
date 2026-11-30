#!/bin/bash
# test-meta: arch=none needs= est=45 local-only=0 guest=none
# guest=none: harness test -- it starts QEMU itself and reads its argv.
# test-run-qemu-name.sh -- the name a run-qemu.sh guest shows in ps / top -c.
#
# Every QEMU run-qemu.sh starts shows qemu-<arch>/<name> as its argv[0], so a
# box running a dozen guests can tell them apart; its comm (what the harness
# and the pool match) stays the binary's, qemu-system-*. The name is, in
# order: --name NAME; AXL_QEMU_NAME (common-test.sh exports the test's, the
# pool pool/<class>); the runner's AXL_TEST_PROFILE_NAME; else the app's
# basename without .efi. --no-name keeps the binary's path there, for a
# script that finds QEMU by its command line.
#
# Each case starts the guest with --background and reads /proc before
# killing it: the name is the process's, so the guest need not boot.

set -uo pipefail
PROJECT_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
source "$PROJECT_DIR/scripts/axl-common.sh"

WORK=$(mktemp -d)
LIVE=()
cleanup() {
    local p
    for p in ${LIVE[@]+"${LIVE[@]}"}; do kill "$p" 2>/dev/null; done
    for p in ${LIVE[@]+"${LIVE[@]}"}; do
        while kill -0 "$p" 2>/dev/null; do sleep 0.1; done
    done
    rm -rf "$WORK"
}
axl_trap_exit cleanup

PASS=0
FAIL=0
same() {
    if [[ "$2" == "$3" ]]; then echo "  PASS: $1"; PASS=$((PASS + 1))
    else echo "  FAIL: $1"; echo "    got:  $2"; echo "    want: $3"; FAIL=$((FAIL + 1)); fi
}

# The app is never run: the guest is killed before its Shell starts.
: > "$WORK/hello-name.efi"
: > "$WORK/UPPER.EFI"

# start ARGS...: run-qemu.sh --background ARGS, with neither name variable
# inherited (run-one.sh exports AXL_TEST_PROFILE_NAME for THIS test). Sets
# ARGV0 and COMM of the guest's QEMU, and BIN to the binary run-qemu.sh found.
start() {
    local out handle qpid
    ARGV0="" COMM="" BIN="" SERIAL=""
    out=$(env -u AXL_QEMU_NAME -u AXL_TEST_PROFILE_NAME ${ENV_EXTRA[@]+"${ENV_EXTRA[@]}"} \
          "$PROJECT_DIR/scripts/run-qemu.sh" --background --timeout 60 --headless "$@" 2>&1)
    handle=$(sed -n 's/^QEMU_PID=//p' <<<"$out" | sed -n 1p)
    BIN=$(sed -n 's/^QEMU_BIN=//p' <<<"$out" | sed -n 1p)
    SERIAL=$(sed -n 's/^SERIAL_LOG=//p' <<<"$out" | sed -n 1p)
    if [[ -z "$handle" ]]; then
        echo "    run-qemu.sh started no guest:"; tail -5 <<<"$out" | sed 's/^/      /'
        return 1
    fi
    LIVE+=("$handle")
    if qpid=$(qemu_real_pid "$handle"); then
        ARGV0=$(tr '\0' '\n' < "/proc/$qpid/cmdline" | sed -n 1p)
        COMM=$(cat "/proc/$qpid/comm")
    fi
    kill "$handle" 2>/dev/null
}
ENV_EXTRA=()

echo "=== run-qemu.sh: the guest's process name ==="

start --name my-guest "$WORK/hello-name.efi"
same "--name NAME: argv[0] is qemu-x64/NAME" "$ARGV0" "qemu-x64/my-guest"
same "CONTROL: its comm stays the binary's" "${COMM:0:12}" "qemu-system-"

start "$WORK/hello-name.efi"
same "no name given: the app's basename (qemu-x64/hello-name)" "$ARGV0" "qemu-x64/hello-name"

ENV_EXTRA=(AXL_QEMU_NAME=from-env)
start "$WORK/hello-name.efi"
same "AXL_QEMU_NAME names it when --name does not" "$ARGV0" "qemu-x64/from-env"
start --name from-option "$WORK/hello-name.efi"
same "--name wins over AXL_QEMU_NAME" "$ARGV0" "qemu-x64/from-option"
ENV_EXTRA=(AXL_TEST_PROFILE_NAME=test-from-runner.sh)
start "$WORK/hello-name.efi"
same "AXL_TEST_PROFILE_NAME, its .sh dropped, names it when nothing else does" \
    "$ARGV0" "qemu-x64/test-from-runner"
ENV_EXTRA=(AXL_TEST_PROFILE_NAME=test-from-runner.sh AXL_QEMU_NAME=from-env)
start "$WORK/hello-name.efi"
same "AXL_QEMU_NAME wins over AXL_TEST_PROFILE_NAME" "$ARGV0" "qemu-x64/from-env"
# An exported xtrace would trace the naming bash's exec into the serial log.
ENV_EXTRA=(SHELLOPTS=xtrace)
start --name traced "$WORK/hello-name.efi"
same "an exported xtrace leaves no trace of the naming exec in the serial log" \
    "$ARGV0|$(grep -ac '^+.*exec' "$SERIAL" 2>/dev/null)" "qemu-x64/traced|0"
ENV_EXTRA=()

start "$WORK/UPPER.EFI"
same "an app named .EFI: that dropped too (qemu-x64/UPPER)" "$ARGV0" "qemu-x64/UPPER"

start --no-name "$WORK/hello-name.efi"
same "--no-name: argv[0] is the binary run-qemu.sh found (QEMU_BIN)" "$ARGV0" "$BIN"
same "CONTROL: QEMU_BIN was reported (${BIN:-none})" "${BIN:+set}" "set"

# find_firmware's stderr kept: a refused firmware is said, not a quiet SKIP.
if find_qemu AARCH64 >/dev/null 2>&1 && find_firmware AARCH64 >/dev/null; then
    start --arch AARCH64 --name my-guest "$WORK/hello-name.efi"
    same "on AARCH64 the prefix is qemu-aa64/" "$ARGV0" "qemu-aa64/my-guest"
else
    echo "  SKIP: on AARCH64 the prefix is qemu-aa64/ (no AARCH64 QEMU or firmware here)"
fi

echo ""
printf "run-qemu-name: %d passed, %d failed\n" "$PASS" "$FAIL"
[[ $FAIL -eq 0 && $PASS -gt 0 ]]
