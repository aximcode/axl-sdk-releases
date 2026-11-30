#!/bin/bash
# test-meta: arch=none needs= est=20 local-only=0
# test-run-one-leftovers.sh -- lib/run-one.sh ends what an attempt left
# running BEFORE it retries, and before it returns.
#
# The shape that needs it: a test that runs a command under its OWN
# `timeout` (test/integration/lib/pool-cases-lib.sh's run_cases did). GNU
# timeout puts itself in a new process group, so when the runner's timeout
# kills the test's group the inner one is not in it: it and its command run
# on, reparented to run-one.sh (the subreaper). Before this, run-one.sh
# started the retry beside them -- test-pool-state-qemu.sh's first attempt's
# cases kept booting guests through its second attempt in CI (a guest that
# lived 299 s in a 240 s attempt) -- and returned with them still running,
# handed to init, to load the rest of the suite.
#
# Usage: ./test/integration/test-run-one-leftovers.sh
source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="$(mktemp -d -t axl-rol.XXXXXXXX)"

# Anything this test's fakes started that is still alive dies with it: by
# the PIDs they recorded, never by pattern.
_rol_cleanup() {
    local f
    for f in "$WORK"/pid.*; do
        [[ -e "$f" ]] && kill -9 "$(cat "$f")" 2>/dev/null
    done
    rm -rf "$WORK"
}
axl_trap_exit _rol_cleanup

PASS=0
FAIL=0
check() {   # check NAME GOT WANT
    if [[ "$2" == "$3" ]]; then
        echo "  PASS: $1"; PASS=$((PASS + 1))
    else
        echo "  FAIL: $1"; echo "    got:  $2"; echo "    want: $3"; FAIL=$((FAIL + 1))
    fi
}
alive() {   # alive PIDFILE -> "alive" | "gone" | "no pid"
    [[ -s "$1" ]] || { echo "no pid"; return; }
    if kill -0 "$(cat "$1")" 2>/dev/null; then echo alive; else echo gone; fi
}

# run_one_fake ARGS... -- lib/run-one.sh into $WORK/logs, with none of the
# outer run's cache, profile or pool settings: under ctest this test
# inherits them, and the fakes must not write into the real ones.
run_one_fake() {
    env -u AXL_TEST_CACHE -u AXL_TEST_PROFILE -u AXL_ONE_POOL_SOCK -u AXL_TEST_TIMING_LOG \
        AXL_ONE_LOGDIR="$WORK/logs" AXL_TEST_OBSERVED="$WORK/observed" "$SCRIPT_DIR/lib/run-one.sh" "$@"
}

# Each attempt records its inner command's PID, and whether the PREVIOUS
# attempt's was still alive when it began.
cat > "$WORK/fake-nested.sh" <<EOF
#!/bin/bash
n=1; [[ -e "$WORK/pid.1" ]] && n=2
if [[ \$n == 2 ]] && kill -0 "\$(cat "$WORK/pid.1")" 2>/dev/null; then
    echo overlap > "$WORK/overlap"
fi
out=\$(timeout 600 bash -c 'echo \$\$ > "$WORK/pid.'\$n'"; exec sleep 300')
EOF
chmod +x "$WORK/fake-nested.sh"

echo "=== an attempt's leftovers (its own nested timeout) ==="
AXL_TEST_TIMEOUT=2 run_one_fake --retry "$WORK/fake-nested.sh" > "$WORK/run.out" 2>&1
check "the fake ran twice (it recorded both attempts' inner PIDs)" \
    "$([[ -s "$WORK/pid.1" && -s "$WORK/pid.2" ]] && echo both)" "both"
check "the retry began only after attempt 1's leftover had ended" \
    "$(cat "$WORK/overlap" 2>/dev/null || echo none)" "none"
check "attempt 1's leftover is gone once run-one.sh returns" "$(alive "$WORK/pid.1")" "gone"
check "attempt 2's leftover is gone once run-one.sh returns" "$(alive "$WORK/pid.2")" "gone"
# Each attempt's log names what it left: the processes reparented to the
# runner -- here the inner timeout, whose sleep goes with it (the PID
# normalised to P).
leftover_line() {   # leftover_line LOG
    grep -a '^run-one: attempt' "$1" | sed -E 's/ [0-9]+\(/ P(/g'
}
check "attempt 1's log names what it left running" \
    "$(leftover_line "$WORK/logs/fake-nested.sh.attempt1.log")" \
    "run-one: attempt 1 (rc=124) left 1 process(es) running; ended before going on: P(timeout)"
check "attempt 2's log names what it left running" \
    "$(leftover_line "$WORK/logs/fake-nested.sh.log")" \
    "run-one: attempt 2 (rc=124) left 1 process(es) running; ended before going on: P(timeout)"
# Ended BEFORE the attempt's TIMING line, so their CPU is in its cpu=.
check "...and the attempt's TIMING line comes after it, last" \
    "$(tail -n 1 "$WORK/logs/fake-nested.sh.attempt1.log" | cut -d' ' -f1-4)" \
    "TIMING: runner test=fake-nested.sh attempt=1"

# The control: a test that leaves nothing gets no such line.
printf '#!/bin/bash\necho fine\n' > "$WORK/fake-clean.sh"
chmod +x "$WORK/fake-clean.sh"
run_one_fake "$WORK/fake-clean.sh" > /dev/null 2>&1
check "a test that leaves nothing running: no leftover line" \
    "$(grep -ac '^run-one: attempt' "$WORK/logs/fake-clean.sh.log")" "0"
# The grace: a child still on its way out when the test returns -- the
# shape of a `run-qemu.sh --background` owner writing its guest's line --
# is let finish: not named, not signalled.
cat > "$WORK/fake-exiting.sh" <<EOF
#!/bin/bash
( sleep 0.4; echo finished > "$WORK/exiting.done" ) &
EOF
chmod +x "$WORK/fake-exiting.sh"
run_one_fake "$WORK/fake-exiting.sh" > /dev/null 2>&1
check "a child exiting just after its test returns: no leftover line" \
    "$(grep -ac '^run-one: attempt' "$WORK/logs/fake-exiting.sh.log")" "0"
check "...and it was let finish, not signalled" "$(cat "$WORK/exiting.done" 2>/dev/null)" "finished"

echo "=== lib/pool-cases-lib.sh: a cases script killed mid-run ==="
# The pool tests run their cases under the lib's own bound. Killed by an
# outer `timeout` -- no runner, so nothing reaps for it -- the cases script
# must die with the test, and the lines it printed before the kill must be
# in the test's output: they name the case it was stuck in. Before, the
# bound was a `timeout` in its own group (it ran on) and the output was
# captured whole, so a killed attempt showed only its header.
cat > "$WORK/fake-cases.py" <<EOF
import os, sys, time
open("$WORK/pid.cases", "w").write(str(os.getpid()))
print("  PASS: the first case")
print("  PASS: the second case")
time.sleep(300)
EOF
cat > "$WORK/fake-pool-test.sh" <<EOF
#!/bin/bash
source "$SCRIPT_DIR/lib/pool-cases-lib.sh"
WORK="$WORK/cases-work"; mkdir -p "\$WORK"
echo "=== fake cases ==="
run_cases python3 "$WORK/fake-cases.py"
pool_cases_result fake
EOF
chmod +x "$WORK/fake-pool-test.sh"
timeout 3 bash "$WORK/fake-pool-test.sh" > "$WORK/fake-pool.out" 2>&1
check "the test's output keeps the lines printed before the kill" \
    "$(cat "$WORK/fake-pool.out")" "=== fake cases ===
  PASS: the first case
  PASS: the second case"
check "the cases script died with the test" "$(alive "$WORK/pid.cases")" "gone"

echo "run-one leftovers: $PASS passed, $FAIL failed"
(( FAIL == 0 && PASS > 0 ))
