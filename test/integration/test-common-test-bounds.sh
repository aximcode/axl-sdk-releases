#!/bin/bash
# test-meta: arch=none needs= est=66 local-only=0 guest=none
# guest=none: harness test: common-test.sh's booted bounds against a stub QEMU.
# test-common-test-bounds.sh -- common-test.sh's booted launches split their
# clock as run-qemu.sh's foreground does (axl-common.sh, "THE BOOT BOUND AND
# THE SCRIPT BOUND"): the run limit counts from the sentinel the harness puts
# at the top of the staged startup.nsh, and the boot before it has its own
# bound (TEST_BOOT_TIMEOUT, default axl_boot_timeout_default). Pinned:
#
#   - the sentinel is staged as the first command after a leading
#     `@echo -off` (first line otherwise), once;
#   - test_run_foreground: a slow boot does not eat the run limit; a boot past
#     the boot bound is cut off there, with the ERROR block; a script that
#     never ends is cut at the run limit from the sentinel, not after the boot
#     allowance as well; with no startup.nsh staged the run limit bounds the
#     whole run, as before;
#   - a test killed (SIGTERM) mid-boot says what its guest was doing, for how
#     long (naming the default boot bound, 60 s on X64), and how the console
#     ended;
#   - test_wait_boot: the boot gets the boot bound and the wait counts from
#     the sentinel; a boot past the bound fails the wait at once, said.
#
# A stub stands in for QEMU (named qemu-system-x86_64, so the harness's pid
# lookups find it): FIRMWARE-START, STUB_BOOT seconds, BdsDxe's "starting"
# line, the Shell banner, the sentinel, STUB_RUN seconds, STUB-END, and
# STUB_LINGER seconds more. Host-only: no guest boots.

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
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

WORK="$(mktemp -d -t axl-ctbounds.XXXXXXXX)"
axl_trap_exit 'pkill -f "[q]emu-system-x86_64 .*$WORK" 2>/dev/null; [[ -n "${KEEP_WORK:-}" ]] || rm -rf "$WORK"'

mkdir -p "$WORK/stub"
STUB="$WORK/stub/qemu-system-x86_64"
cat > "$STUB" <<'EOF'
#!/bin/bash
echo "FIRMWARE-START"
sleep "${STUB_BOOT:-0}"
echo 'BdsDxe: starting Boot0001 "UEFI QEMU HARDDISK"'
echo "UEFI Interactive Shell v2.2"
[[ "${STUB_NO_SENTINEL:-0}" == 1 ]] || echo "___AXL_APP_OUTPUT_BEGIN___"
sleep "${STUB_RUN:-0}"
echo "STUB-END"
sleep "${STUB_LINGER:-0}"
EOF
chmod +x "$STUB"

# child NAME NSH BODY: a test script that sources common-test.sh, stages NSH
# as its startup.nsh ("" stages none), builds its image, puts the stub in
# place of QEMU and runs BODY. No launcher: AXL_SHELL_LAUNCHER=0.
child() {
    {
        echo '#!/bin/bash'
        echo "source '$SCRIPT_DIR/common-test.sh'"
        echo 'TEST_ARCH=X64'
        echo 'test_setup'
        echo 'mkdir -p "$TEST_STAGING"'
        [[ -n "$2" ]] && printf "printf '%s' > \"\$TEST_STAGING/startup.nsh\"\n" "$2"
        echo 'test_build_image'
        echo 'cp "$TEST_STAGING/startup.nsh" "'"$WORK"'/$(basename "$0").nsh" 2>/dev/null || true'
        echo 'test_build_qemu_cmd; TEST_QEMU_CMD[0]='"'$STUB'"
        echo "$3"
    } > "$WORK/$1"
    chmod +x "$WORK/$1"
}
# run NAME [ENV...]: run a child; stdout in NAME.out, stderr in NAME.err, exit
# in RC, wall seconds in SECS.
run() {
    local name="$1" t0
    shift
    t0=$SECONDS
    env -u AXL_POOL_AGENT -u AXL_TEST_TIMING_LOG AXL_SHELL_LAUNCHER=0 "$@" \
        timeout 120 "$WORK/$name" > "$WORK/$name.out" 2> "$WORK/$name.err"
    RC=$?
    SECS=$(( SECONDS - t0 ))
}
# err NAME: the child's stderr lines from the harness's diagnosis, seconds as N.
err() { grep -aE '^(\[[a-z0-9]+\.sh\]|  \| )' "$WORK/$1.err" | sed -E 's/[0-9]+\.[0-9]{3}s/Ns/g'; }
# log NAME: the child's console log, ts stamps gone.
FG='test_run_foreground "$LIMIT"; echo "TIMED_OUT=$TEST_RUN_TIMED_OUT"; grep -ac STUB-END "$TEST_LOG" || true'

echo "=== the sentinel is staged ==="
child stage.sh '@echo -off\nfs0:\necho hi\n' ':'
run stage.sh
same "after a leading @echo -off" "$(cat "$WORK/stage.sh.nsh")" '@echo -off
echo ___AXL_APP_OUTPUT_BEGIN___
fs0:
echo hi'
child stage2.sh 'fs0:\necho hi\n' 'test_build_image; cp "$TEST_STAGING/startup.nsh" "'"$WORK"'/stage2.again"'
run stage2.sh
same "as the first line with no @echo -off, and only once however often the image is built" \
    "$(cat "$WORK/stage2.again")" 'echo ___AXL_APP_OUTPUT_BEGIN___
fs0:
echo hi'

echo "=== test_run_foreground ==="
NSH='@echo -off\nfs0:\n'
CLEANCHK='test_clean_log; echo "CLEAN: sentinel $(grep -c ___AXL_APP_OUTPUT_BEGIN___ "$TEST_CLEAN_LOG" || true), STUB-END $(grep -c STUB-END "$TEST_CLEAN_LOG" || true)"'
child slow.sh "$NSH" "LIMIT=4; $FG
$CLEANCHK"
run slow.sh STUB_BOOT=6 STUB_RUN=2
same "a 6 s boot does not eat a 4 s run limit: the script ends, not cut off" \
    "$RC|$(sed -n 1,2p "$WORK/slow.sh.out")" "0|TIMED_OUT=0
1"
same "test_clean_log drops the harness's sentinel line, as run-qemu.sh's output does, and keeps the rest" \
    "$(sed -n 3p "$WORK/slow.sh.out")" "CLEAN: sentinel 0, STUB-END 1"

child bootb.sh "$NSH" "LIMIT=30; $FG"
run bootb.sh STUB_BOOT=100 TEST_BOOT_TIMEOUT=3
same "a boot past the boot bound: cut off there (124), the ERROR block said" \
    "$RC|$(cat "$WORK/bootb.sh.out")|$(err bootb.sh)|$(( SECS < 20 ))" "0|TIMED_OUT=1
0|[bootb.sh] ERROR: the guest did not reach its startup script within boot bound 3s
[bootb.sh]   (no ___AXL_APP_OUTPUT_BEGIN___ on its console: the firmware or the Shell never ran startup.nsh)
[bootb.sh]   its console ends:
  | FIRMWARE-START|1"

child hang.sh "$NSH" "LIMIT=3; $FG"
run hang.sh STUB_RUN=100 TEST_BOOT_TIMEOUT=60
same "a script that never ends: cut at the run limit from the sentinel, not after the boot allowance too" \
    "$RC|$(cat "$WORK/hang.sh.out")|$(err hang.sh)|$(( SECS < 20 ))" "0|TIMED_OUT=1
0||1"

child nonsh.sh "" "LIMIT=3; $FG"
run nonsh.sh STUB_BOOT=100 TEST_BOOT_TIMEOUT=60
same "no startup.nsh staged: the run limit bounds the whole run, as before, and no boot ERROR" \
    "$RC|$(cat "$WORK/nonsh.sh.out")|$(err nonsh.sh)|$(( SECS < 20 ))" "0|TIMED_OUT=1
0||1"

# The image's startup.nsh is what counts, not what was staged: a test that
# swaps its own (no sentinel) into the image after test_build_image
# (lib/stage-lib.sh's img_put) gets the whole-run limit, not a boot bound
# waiting on a sentinel its script never echoes.
child swap.sh "$NSH" 'printf "@echo -off\r\nfs0:\r\n" > "$TEST_TMPDIR/plain.nsh"
mcopy -o -i "$TEST_DISK" "$TEST_TMPDIR/plain.nsh" ::/startup.nsh'"
LIMIT=3; $FG"
run swap.sh STUB_NO_SENTINEL=1 STUB_RUN=100 TEST_BOOT_TIMEOUT=30
same "a startup.nsh swapped into the image after the build: the run limit bounds the whole run, no boot ERROR" \
    "$RC|$(cat "$WORK/swap.sh.out")|$(err swap.sh)|$(( SECS < 20 ))" "0|TIMED_OUT=1
0||1"

# A UCS-2 startup.nsh (BOM FF FE) is left byte for byte: an ASCII line in it
# would corrupt it. No sentinel, so no split -- and a note says so.
cat > "$WORK/ucs.sh" <<EOF
#!/bin/bash
source '$SCRIPT_DIR/common-test.sh'
TEST_ARCH=X64
test_setup
mkdir -p "\$TEST_STAGING"
{ printf '\xff\xfe'; printf '@echo -off\r\nfs0:\r\n' | iconv -f UTF-8 -t UTF-16LE; } > "\$TEST_STAGING/startup.nsh"
cp "\$TEST_STAGING/startup.nsh" "\$TEST_TMPDIR/ucs.orig"
test_build_image
cmp -s "\$TEST_STAGING/startup.nsh" "\$TEST_TMPDIR/ucs.orig" && echo UCS-INTACT || echo UCS-CHANGED
EOF
chmod +x "$WORK/ucs.sh"
run ucs.sh
same "a UCS-2 startup.nsh: untouched, and said" "$RC|$(cat "$WORK/ucs.sh.out")|$(grep -a 'UCS-2' "$WORK/ucs.sh.err")" \
    "0|UCS-INTACT|[harness] startup.nsh is UCS-2: no sentinel staged, so its run limit bounds the whole run (boot included)"

echo "=== a test killed mid-boot ==="
child term.sh "$NSH" 'test_run_foreground 30'
env -u AXL_POOL_AGENT -u AXL_TEST_TIMING_LOG AXL_SHELL_LAUNCHER=0 STUB_BOOT=100 \
    "$WORK/term.sh" > "$WORK/term.sh.out" 2> "$WORK/term.sh.err" &
tpid=$!
for _ in $(seq 1 100); do pgrep -f "[q]emu-system-x86_64 .*$WORK" > /dev/null && break; sleep 0.1; done
sleep 1
kill -TERM "$tpid"
wait "$tpid"; RC=$?
same "SIGTERM mid-boot: the phase, the time, the default boot bound (60 s), the console" \
    "$RC|$(err term.sh)" "143|[term.sh] stopped by SIGTERM after Ns, booting: in the firmware, no boot loader started yet (boot bound 60s)
[term.sh]   its console ends:
  | FIRMWARE-START"

echo "=== the background wait (test_wait_boot) ==="
# (Each expectation is written BEFORE its wait: test-duration-budget-
# selftest.sh scans the lines after each such wait for a literal limit.)
W_SLOW_MSG="a slow boot (STUB_BOOT=6) does not eat the wait (limit 3): it counts from the sentinel"
W_BOUND_MSG="a boot past the boot bound (TEST_BOOT_TIMEOUT=3) fails the wait there, said"
W_BOUND_WANT="0|WAIT=1|[waitb.sh] ERROR: the guest did not reach its startup script within boot bound 3s
[waitb.sh]   (no ___AXL_APP_OUTPUT_BEGIN___ on its console: the firmware or the Shell never ran startup.nsh)
[waitb.sh]   its console ends:
  | FIRMWARE-START|1"
child wait.sh "$NSH" 'test_run_background; w=0; test_wait_boot STUB-END 3 || w=$?; echo "WAIT=$w"'
run wait.sh STUB_BOOT=6 STUB_RUN=1 STUB_LINGER=30
same "$W_SLOW_MSG" "$RC|$(cat "$WORK/wait.sh.out")" "0|WAIT=0"

child waitb.sh "$NSH" 'test_run_background; w=0; test_wait_boot STUB-END 30 || w=$?; echo "WAIT=$w"'
run waitb.sh STUB_BOOT=100 TEST_BOOT_TIMEOUT=3
same "$W_BOUND_MSG" "$RC|$(cat "$WORK/waitb.sh.out")|$(err waitb.sh)|$(( SECS < 20 ))" "$W_BOUND_WANT"

echo
echo "----------------------------------------"
echo "  $PASS passed, $FAIL failed"
echo "----------------------------------------"
[[ "$FAIL" -eq 0 ]]
