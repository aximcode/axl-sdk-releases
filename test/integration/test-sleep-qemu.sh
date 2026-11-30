#!/bin/bash
# test-meta: arch=both needs= est=40 local-only=0 builds=sleep guest=standard
# test-sleep-qemu.sh -- tools/sleep.efi: the UEFI Shell's `stall` without the
# spin.
#
# The Shell's `stall N` is gBS->Stall, which busy-waits: the vCPU runs flat out
# for the whole wait. `sleep DURATION...` waits on a timer event
# (axl_wait_ms), so the vCPU halts. Its operands are GNU sleep(1)'s:
# NUMBER[SUFFIX], NUMBER a decimal (0.5), SUFFIX s (the default), m, h -- plus
# ms -- and several operands sleep for their sum.
#
# Pinned, against the host's clock, on one guest:
#   - `sleep 3` takes 3 s (not less, and not much more);
#   - the guest's QEMU is near idle through it, while through `stall 3000000`
#     it is busy -- the CONTROL: it proves the CPU reading sees a spinning
#     guest, so the idle reading means something;
#   - `sleep 1500ms 1.5` sleeps their sum, 3 s (either alone is 1.5);
#   - `sleep 0` returns at once, status 0;
#   - no operand, and a malformed one, fail with GNU's words and status 1;
#   - no clean leak verdict from a sleep (a wait must not vouch for the
#     program a harness judges), except with --verdict.
#
# LOAD IS NOT A VERDICT -- BUT ONLY LOAD THAT COULD EXPLAIN THE MISS. The
# upper bounds (4.5 s for a 3 s sleep, 1.5 s for `sleep 0`) are timing bounds a
# starved host can break: a guest whose QEMU is kept off the CPU runs its
# timer late, and `sleep 3` took 5165 ms in a loaded full suite (its retry,
# 3541). So each timed window carries test-e1000-upload-stall-qemu.sh's
# witness: the LARGEST ONE THREAD's wait for a CPU among the guest's QEMU
# threads over that window (thread_run_delays, read by the stamper as each
# marker line arrives; run_delay_window_max_ms), never the sum. A miss is
# UNJUDGED (an UNJUDGED-CHECK line; the test exits 77 with an UNJUDGED: line,
# which lib/run-one.sh retries) only when that wait is at least the miss's
# excess over the bound (run_delay_explains_miss): starvation alone could
# account for it. Otherwise -- a smaller wait, an unmeasured one, or any other
# failure in the run -- it is a FAIL. The LOWER bound (a sleep too SHORT) is
# never excused: load lengthens a wait, it cannot shorten one. The rule is
# checked against fixed figures before booting. The witness does not see the
# host-side relay (the console's pipe, the stamper) starved alone; a miss
# that only that explains stays a FAIL.
#
# Usage: ./test/integration/test-sleep-qemu.sh [--arch X64|AARCH64]

export TEST_SKIP_RATCHET=1
source "$(dirname "$0")/common-test.sh"

UPPER_MS=4500        # sleep 3, and sleep 1500ms 1.5: not much more than 3 s
ZERO_MAX_MS=1499     # sleep 0, with its image load: under 1.5 s

# The rule, against fixed figures relative to the bound, before anything is
# set up (so a failure here leaves nothing to clean up): a rule that excused
# everything (or nothing) would only show under load. The
# observed miss, 5165 ms, needs one thread to have waited 665 ms; 664,
# unmeasured, and four threads +300 ms each (readings as thread_run_delays
# prints them, which read 300 ms) must not excuse a 5700 ms one -- where
# their SUM, 1200 ms, would have.
_b4=$'11 1000000000\n12 1000000000\n13 1000000000\n14 1000000000'
_a4=$'11 1300000000\n12 1300000000\n13 1300000000\n14 1300000000'
_w4=$(run_delay_window_max_ms "$_b4" "$_a4") || _w4=""
if ! run_delay_explains_miss 5165 "$UPPER_MS" 665 || run_delay_explains_miss 5165 "$UPPER_MS" 664 \
   || run_delay_explains_miss 5165 "$UPPER_MS" "" || run_delay_explains_miss "" "$UPPER_MS" 665 \
   || run_delay_explains_miss 5700 "$UPPER_MS" "$_w4" \
   || ! run_delay_explains_miss 5700 "$UPPER_MS" "$(run_delay_window_ms "$_b4" "$_a4")"; then
    echo "FAIL: the starvation rule misjudges its fixed cases (5165 ms against $UPPER_MS: 665 must excuse it,"
    echo "      664 and unmeasured must not; an unread interval is no miss; 5700 ms: 4 threads x 300 ms"
    echo "      (read as ${_w4:-nothing}) must not excuse it, that window's sum must)"
    exit 1
fi

test_parse_args "$@"
test_setup

declare -A _NATIVE_ARCH_MAP=([X64]=x64 [AARCH64]=aa64)
_native_arch="${_NATIVE_ARCH_MAP[$TEST_ARCH]:-x64}"
"$PROJECT_DIR/scripts/axl-build.sh" ARCH="$_native_arch" sleep 2>&1 | tail -2
# Staged explicitly: sleep.efi is this test's SUBJECT, so its leak verdicts
# are the program's own -- asked for with --verdict, since a wait is quiet
# (test-mem-verdict-quiet-qemu.sh pins axl_mem_set_verdict_quiet itself).
test_add_efi "$(test_build_dir "$_native_arch")/tools/sleep.efi"

PASS=0
FAIL=0
UNJUDGED=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL + 1)); }
check() {
    local desc="$1"; shift
    if "$@"; then pass "$desc"; else fail "$desc"; fi
}

echo "=== sleep.efi ($TEST_ARCH) ==="

test_use_nsh
test_build_image
test_build_qemu_cmd
test_run_background

# The guest's QEMU itself (booted, the pid may be the `timeout` around it).
real_qemu() {
    local p="$1" c
    [[ "$(cat "/proc/$p/comm" 2>/dev/null)" == qemu-system* ]] && { echo "$p"; return; }
    for c in $(pgrep -P "$p"); do
        [[ "$(cat "/proc/$c/comm" 2>/dev/null)" == qemu-system* ]] && { echo "$c"; return; }
    done
    return 1
}
# Empty once QEMU has gone: a booted guest ends its script with `reset -s`, and
# can be gone before the host reads its last markers (only the CPU windows
# need the reading, and they fall while it runs -- checked below).
cpu_ticks() { awk '{print $14 + $15}' "/proc/$1/stat" 2>/dev/null || true; }
now_ms() { echo $(( $(date +%s%N) / 1000000 )); }
# Every console line, stamped as it ARRIVES with the host's ms and the
# guest's CPU ticks, by one reader blocked on the log (tail -F) -- not by a
# poll that re-reads the whole log every 50 ms, which under load noticed a
# marker 1.5 s late and measured `sleep 3` as 1.5 s (2026-11-11). Each stamped
# line is "<ms> <cpu ticks|-> <marker|-> <line>": the marker field is
# line_marker's, the ONE matcher -- mark() finds a marker by that field, so
# the stamper and mark() cannot disagree about which line is which. A timed
# window's marker also gets the QEMU threads' run delays, read right after
# its stamp, into $TEST_TMPDIR/rd.<marker> (its first sighting): the load
# witness's readings, taken at the window's own two ends.
STAMPED="$TEST_TMPDIR/stamped.log"
# line_marker LINE: set LM to the line's marker -- its first word, after the
# "[<seconds>] " stamp the console's relay may add -- or "-" for none.
line_marker() {
    LM=${1#\[* }; LM=${LM%% *}
    [[ -n "$LM" ]] || LM=-
}
stamp_lines() {
    local line st ms cpu LM
    while IFS= read -r line; do
        ms=${EPOCHREALTIME/./}; ms=${ms:0:-3}
        st=""
        { read -r -a st < "/proc/$QPID/stat"; } 2>/dev/null || st=()
        line=${line%$'\r'}
        cpu=-
        (( ${#st[@]} > 14 )) && cpu=$(( st[13] + st[14] ))
        line_marker "$line"
        printf '%s %s %s %s\n' "$ms" "$cpu" "$LM" "$line"
        case "$LM" in
            SLEEP-GO|SLEEP-DONE|STALL-DONE|SUM-GO|SUM-DONE|ZERO-GO|ZERO)
                [[ -e "$TEST_TMPDIR/rd.$LM" ]] \
                    || thread_run_delays "$QPID" > "$TEST_TMPDIR/rd.$LM" 2>/dev/null || true ;;
        esac
    done
}
# window_wait FROM TO: one QEMU thread's largest wait for a CPU between the
# two markers' readings, in ms; empty when either was not read.
window_wait() {
    local b a
    b=$(cat "$TEST_TMPDIR/rd.$1" 2>/dev/null) && a=$(cat "$TEST_TMPDIR/rd.$2" 2>/dev/null) || return 0
    run_delay_window_max_ms "$b" "$a" || true
}
# upper NAME MS BOUND WAIT: an UPPER timing bound -- PASS within it; a miss is
# UNJUDGED when WAIT (window_wait) explains its excess
# (run_delay_explains_miss), otherwise FAIL.
upper() {
    local fig="one QEMU thread waited at most $4 ms for a CPU"
    [[ -n "$4" ]] || fig="QEMU's CPU wait not measured"
    if (( $2 <= $3 )); then
        pass "$1 ($2 ms, <= $3) -- $fig"
    elif run_delay_explains_miss "$2" "$3" "$4"; then
        echo "  UNJUDGED-CHECK: $1 ($2 ms, <= $3) -- $fig, at least the $(( $2 - $3 )) ms excess: load could explain it"
        UNJUDGED=$((UNJUDGED + 1))
    else
        fail "$1 ($2 ms, <= $3) -- $fig"
    fi
}
# mark MARKER: wait (120 s at most) for the first stamped line whose marker
# field (line_marker) is MARKER, and set AT_MS and AT_CPU from its stamp.
MISSED=""
mark() {
    local i hit
    AT_MS=0 AT_CPU=0
    for (( i = 0; i < 2400; i++ )); do
        hit=$(awk -v m="$1" '$3 == m { print; exit }' "$STAMPED" 2>/dev/null) || hit=""
        if [[ -n "$hit" ]]; then
            read -r AT_MS AT_CPU _ <<< "$hit"
            [[ "$AT_CPU" == - ]] && AT_CPU=""
            return 0
        fi
        sleep 0.05
    done
    MISSED+=" $1"   # a window measured from a missed mark would be another's
    return 1
}

if ! test_wait_boot "SLEEP-READY" 90; then
    fail "the guest reached SLEEP-READY within ${TEST_WAITED_S} s"
    test_clean_log; tail -20 "$TEST_CLEAN_LOG"
    test_cleanup
    exit 1
fi
QPID=$(real_qemu "$(test_guest_qemu_pid)") || QPID=""
# From the top of the log: SLEEP-GO may already be in it. tail is bounded by
# THIS script (--pid=$$), never the guest's QEMU -- a leased one outlives the
# test -- and ended with the reader below.
( tail -n +1 -F --pid=$$ "$TEST_LOG" 2>/dev/null | stamp_lines > "$STAMPED" ) &
STAMPER=$!
# The guest's QEMU shows whose it is (ps, top -c): argv[0] is
# qemu-<arch>/<this test> -- while its comm, which the harness matches, stays
# the binary's.
ARGV0=""; COMM=""
if [[ -n "$QPID" ]]; then
    ARGV0=$(tr '\0' '\n' < "/proc/$QPID/cmdline" | sed -n 1p)
    COMM=$(cat "/proc/$QPID/comm")
fi
HZ=$(getconf CLK_TCK)
# The boot wait polls once a second; the guest waits 2 s more before SLEEP-GO,
# which is caught at 0.05 s.
mark SLEEP-GO;      t0=$AT_MS c0=$AT_CPU
mark "SLEEP-DONE";  t1=$AT_MS c1=$AT_CPU
mark "STALL-DONE";  t2=$AT_MS c2=$AT_CPU
# The summed sleep is timed from SUM-GO, printed after a quiet second, not
# from the stall's end, whose output a poll can catch late.
mark "SUM-GO";      t3=$AT_MS
mark "SUM-DONE";    t4=$AT_MS
mark "ZERO-GO";     t5=$AT_MS
mark "ZERO";        t6=$AT_MS
# (SCRIPT-END, not ALL-DONE: test_wait_for greps a substring, and ALL-DONE is
# inside STALL-DONE.)
test_wait_for "SCRIPT-END" 90 || true
# (|| true: a killed reader's wait is 143, which set -e would make the test's.)
pkill -P "$STAMPER" 2>/dev/null || true
kill "$STAMPER" 2>/dev/null || true
wait "$STAMPER" 2>/dev/null || true
test_clean_log
grep -aE '^(SLEEP|STALL|SUM|ZERO|NOARG|BADARG|SCRIPT|sleep:|Try )' "$TEST_CLEAN_LOG" | sed 's/^/    guest: /'

# CPU as a share of one core over a window (the host's sampling marks).
pct() { echo $(( ($2 - $1) * 100 * 1000 / HZ / ($4 - $3 > 0 ? $4 - $3 : 1) )); }
SLEEP_MS=$(( t1 - t0 )); STALL_MS=$(( t2 - t1 )); SUM_MS=$(( t4 - t3 )); ZERO_MS=$(( t6 - t5 ))
# (An empty reading counts as 0 here; the control check below names it.)
SLEEP_CPU=$(pct "${c0:-0}" "${c1:-0}" "$t0" "$t1"); STALL_CPU=$(pct "${c1:-0}" "${c2:-0}" "$t1" "$t2")
SLEEP_W=$(window_wait SLEEP-GO SLEEP-DONE); STALL_W=$(window_wait SLEEP-DONE STALL-DONE)
SUM_W=$(window_wait SUM-GO SUM-DONE); ZERO_W=$(window_wait ZERO-GO ZERO)
echo "  sleep 3: ${SLEEP_MS} ms, guest CPU ${SLEEP_CPU}%; stall 3000000: ${STALL_MS} ms, guest CPU ${STALL_CPU}%; sleep 1500ms 1.5: ${SUM_MS} ms; sleep 0: ${ZERO_MS} ms"
wfig() { if [[ -n "$1" ]]; then echo "$1 ms"; else echo unmeasured; fi; }
echo "  one QEMU thread's largest CPU wait: sleep 3 $(wfig "$SLEEP_W"); stall $(wfig "$STALL_W") (not judged); sleep 1500ms 1.5 $(wfig "$SUM_W"); sleep 0 $(wfig "$ZERO_W")"

check "CONTROL: every marker was seen (missed:${MISSED:- none})" test -z "$MISSED"
# (Booted only: a leased guest is the pool's, which names it pool/<class> --
# axlvmpool's own tests pin that.)
if [[ -z "${AXL_POOL_CLASS:-}" ]]; then
    check "the guest's QEMU is named for its test ($ARGV0), its comm the binary's ($COMM)" \
        test "$ARGV0" = "qemu-${_native_arch}/test-sleep-qemu" -a "${COMM#qemu-system-}" != "$COMM"
else
    check "CONTROL: the leased guest's QEMU has a comm of the binary's ($COMM)" \
        test "${COMM#qemu-system-}" != "$COMM"
fi
check "CONTROL: the guest's QEMU was found and read through both windows (pid ${QPID:-none})" \
    test -n "$QPID" -a -n "$c0" -a -n "$c1" -a -n "$c2"
check "CONTROL: through \`stall 3000000\` the guest is busy (${STALL_CPU}% of a core, >= 40)" \
    test "$STALL_CPU" -ge 40
# A witness that cannot read turns every load miss into a FAIL and hides that
# it went blind: its own check.
check "CONTROL: QEMU's CPU wait was measured over every timed window (sleep 3 $(wfig "$SLEEP_W"), sum $(wfig "$SUM_W"), zero $(wfig "$ZERO_W"))" \
    test -n "$SLEEP_W" -a -n "$SUM_W" -a -n "$ZERO_W"
check "sleep 3 waits 3 s, not less (${SLEEP_MS} ms, >= 2900)" test "$SLEEP_MS" -ge 2900
upper "sleep 3 waits 3 s, not much more" "$SLEEP_MS" "$UPPER_MS" "$SLEEP_W"
check "...and the guest idles through it (${SLEEP_CPU}% of a core, <= 25)" test "$SLEEP_CPU" -le 25
check "sleep 1500ms 1.5 sleeps the sum, 3 s -- not either operand's 1.5 (${SUM_MS} ms, >= 2900)" \
    test "$SUM_MS" -ge 2900
upper "sleep 1500ms 1.5 sleeps the sum, not much more than 3 s" "$SUM_MS" "$UPPER_MS" "$SUM_W"
# (ZERO-GO follows a quiet second, so the host sees it at once: a late read
# could otherwise see ZERO-GO and ZERO together and time nothing.)
upper "sleep 0 returns at once, with the image load" "$ZERO_MS" "$ZERO_MAX_MS" "$ZERO_W"
check "sleep 3 returns status 0 (SLEEP-DONE rc=0x0)" \
    test "$(grep -acx 'SLEEP-DONE rc=0x0' "$TEST_CLEAN_LOG")" = 1
check "sleep 0 returns at once, status 0 (ZERO rc=0x0)" \
    test "$(grep -acx 'ZERO rc=0x0' "$TEST_CLEAN_LOG")" = 1
check "no operand: GNU's words, status 1" \
    test "$(grep -aA2 -x 'NOARG-BEGIN' "$TEST_CLEAN_LOG" | tail -2 | tr '\n' '|')" \
         = "sleep: missing operand|Try 'sleep --help' for more information.|"
check "...(NOARG rc=0x1)" test "$(grep -acx 'NOARG rc=0x1' "$TEST_CLEAN_LOG")" = 1
check "a malformed operand: GNU's words, status 1" \
    test "$(grep -aA2 -x 'BADARG-BEGIN' "$TEST_CLEAN_LOG" | tail -2 | tr '\n' '|')" \
         = "sleep: invalid time interval '2x'|Try 'sleep --help' for more information.|"
check "...(BADARG rc=0x1)" test "$(grep -acx 'BADARG rc=0x1' "$TEST_CLEAN_LOG")" = 1
check "the script ran to its end (SCRIPT-END)" test "$(grep -acx 'SCRIPT-END' "$TEST_CLEAN_LOG")" = 1
# A wait prints no clean teardown verdict -- it must not vouch for the
# program a harness judges (axl_mem_set_verdict_quiet) -- unless asked:
# --verdict, for a test whose subject is sleep. Six runs above print none.
check "a sleep prints no clean leak verdict; only the --verdict run does (1 in the log)" \
    test "$(grep -acE 'mem: no leaks detected$' "$TEST_CLEAN_LOG")" = 1
check "...and it is the --verdict run's" \
    test "$(sed -n '/^VERDICT-BEGIN$/,/^VERDICT-END$/p' "$TEST_CLEAN_LOG" | grep -acE 'mem: no leaks detected$')" = 1
check "no leaks at teardown" test_check_leaks
test_cleanup

echo ""
# Any failure is the verdict. Otherwise a miss load could explain is not one,
# either way: UNJUDGED, exit 77.
if (( FAIL == 0 && UNJUDGED > 0 )); then
    echo "UNJUDGED: $UNJUDGED timing bound(s) missed while one of the guest's QEMU threads waited at least the excess for a CPU -- load, not a verdict"
    printf "sleep: UNJUDGED -- %d passed, %d timing bound(s) missed under CPU starvation (%s)\n" "$PASS" "$UNJUDGED" "$TEST_ARCH"
    exit 77
fi
printf "sleep: %d passed, %d failed (%s)\n" "$PASS" "$FAIL" "$TEST_ARCH"
[[ $FAIL -eq 0 && $PASS -gt 0 ]] && exit 0 || exit 1
