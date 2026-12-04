#!/bin/bash
# test-meta: arch=none est=8 local-only=0
# test-run-selftests.sh -- scripts/run-selftests.sh's report of a FAILED
# self-test: every FAIL line it printed, wherever in its log, not a tail.
#
# A flaky failure was once unreadable: the report printed only the last 20
# lines of a failing file's log and then deleted the log, so a FAIL further
# up was gone for good. Driven on a stub directory (AXL_SELFTESTS_DIR) of two
# stub self-tests: one fails with its FAIL lines buried above 30 lines of
# other output, one passes.
#
# Usage: ./test/integration/test-run-selftests.sh
source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -uo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"

PASS=0; FAIL=0
check() {   # check NAME GOT WANT
    if [[ "$2" == "$3" ]]; then
        echo "  PASS: $1"; PASS=$((PASS + 1))
    else
        echo "  FAIL: $1"; echo "    got:"; sed 's/^/      |/' <<< "$2"
        echo "    want:"; sed 's/^/      |/' <<< "$3"; FAIL=$((FAIL + 1))
    fi
}

WORK="$(mktemp -d -t axl-run-selftests.XXXXXXXX)"
axl_trap_exit 'rm -rf "$WORK"'

D="$WORK/st"; mkdir -p "$D"
cat > "$D/test-buried-selftest.sh" <<'EOF'
#!/bin/bash
echo "  PASS: one"
echo "  FAIL: the first failure"
echo "    got: a"
for i in $(seq 1 12); do echo "  PASS: filler $i"; done
echo "  FAIL: the second failure"
for i in $(seq 1 30); do echo "  PASS: more filler $i"; done
echo "buried: 44 passed, 2 failed"
exit 1
EOF
cat > "$D/test-green-selftest.sh" <<'EOF'
#!/bin/bash
echo "  PASS: fine"
echo "  FAIL-worded prose in a PASSING file is not reported"
EOF
chmod +x "$D"/*.sh

# The stray-guest check is off for this stub run (AXL_SELFTESTS_NO_STRAY_CHECK):
# it measures the whole host, and inside the suite every other test's guest
# would read as one this run left behind (the review's M7).
out=$(AXL_SELFTESTS_DIR="$D" AXL_SELFTESTS_NO_STRAY_CHECK=1 timeout 120 \
      "$PROJECT_DIR/scripts/run-selftests.sh" 2>&1); rc=$?
check "a failed self-test fails the run" "$rc" "1"
# The report of the failing file: its verdict line, then EVERY line of its
# log that says FAIL (with its number), then its last lines.
check "every FAIL line of the failed self-test is printed, not a tail" \
    "$(sed -n '/FAIL: test-buried-selftest.sh exited 1/,/^  PASS: test-green-selftest.sh/p' <<< "$out" \
       | grep -F 'FAIL' | sed -E 's/after [0-9]+s/after Ns/')" \
"  FAIL: test-buried-selftest.sh exited 1 after Ns
      FAIL lines (2):
      2:  FAIL: the first failure
      16:  FAIL: the second failure"
check "control: the passing file's FAIL-worded prose is not reported" \
    "$(grep -c 'FAIL-worded' <<< "$out")" "0"
check "control: the failing file's log tail is still shown" \
    "$(grep -c '^      buried: 44 passed, 2 failed$' <<< "$out")" "1"
check "the stray-guest check is skipped, and says so" "$(grep -E 'stray|left behind' <<< "$out")" \
    "  stray-guest check: SKIPPED (AXL_SELFTESTS_NO_STRAY_CHECK) -- this run is not the judge of the host"
out=$(AXL_SELFTESTS_NO_STRAY_CHECK=1 timeout 60 "$PROJECT_DIR/scripts/run-selftests.sh" 2>&1); rc=$?
check "...and refused for the real self-tests, whose stray check is part of their verdict" "$out rc=$rc" \
    "run-selftests: AXL_SELFTESTS_NO_STRAY_CHECK is for a stub AXL_SELFTESTS_DIR only -- the real self-tests' verdict includes what they leave behind rc=2"

echo ""
echo "run-selftests report: $PASS passed, $FAIL failed"
(( FAIL == 0 && PASS > 0 ))
