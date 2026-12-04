#!/bin/bash
# test-report-characterise-selftest.sh -- CHARACTERISATION of
# scripts/ctest-report.py: what it does TODAY wherever test-ctest-report.sh
# does not pin it (docs/AXL-Test-Runner-Port-Design.md §7 P0; the list is
# docs/AXL-Test-Runner-Inventory-select-report.md §5.2 and §6).
# selftest-schedule: (parallel) -- host-only: JUnit files derived from the
# captured fixtures; no tree, no ctest, no guest.
#
# These pin CURRENT behaviour, not intended behaviour. The port
# (`axltest.runner` report) must reproduce every line; a fix is its own
# later commit. A §6 item is marked `# §6 S<n>: current behaviour; P6 fixes
# it` -- P6 inverts that check as the fix's RED.
#
# Inputs are the JUnit files test/integration/fixtures/ctest-report/ captured
# from real ctest runs, edited with sed where a case needs a variant -- the
# same rule test-ctest-report.sh follows (never a hand-written schema).
#
# Usage: ./test/integration/test-report-characterise-selftest.sh

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
R="$PROJECT_DIR/scripts/ctest-report.py"
FX="$SCRIPT_DIR/fixtures/ctest-report"

WORK="$(mktemp -d -t axl-report-char.XXXXXXXX)"
axl_trap_exit 'chmod -R u+rwX "$WORK" 2>/dev/null; rm -rf "$WORK"'

PASS=0
FAIL=0
check() {   # check NAME GOT WANT
    if [[ "$2" == "$3" ]]; then
        echo "  PASS: $1"; PASS=$((PASS + 1))
    else
        echo "  FAIL: $1"; echo "    got:"; sed 's/^/      |/' <<< "$2"
        echo "    want:"; sed 's/^/      |/' <<< "$3"; FAIL=$((FAIL + 1))
    fi
}
vr() {   # vr ARGS... -> verify mode's output, then "rc=N"
    python3 "$R" verify --logs /logs/here --known-apps 2 "$@" 2>&1; echo "rc=$?"
}

echo "=== runner: a failed CLEANUP fixture alone exits 0 ==="
# stubs.xml with its two failing tests dropped (all green), and its cleanup
# fixture (integration.tmp-cleanup) failed. The report names it, and still
# exits 0: run-integration.sh cross-checks ctest's own exit status for this
# (run-integration.sh, "ctest exited" after the report).
sed -e '/<testcase name="integration.test-cr-fail"/,/<\/testcase>/d' \
    -e '/<testcase name="integration.test-cr-hang"/,/<\/testcase>/d' \
    -e '/<testcase name="integration.tmp-cleanup"/,/<\/testcase>/{
            s/status="run">/status="fail">\n\t\t<failure message="Failed"\/>/
            s|<system-out></system-out>|<system-out>tmp-cleanup: could not remove /tmp/axl-x\n</system-out>|
        }' "$FX/stubs.xml" > "$WORK/cleanup-failed.xml"
out=$(python3 "$R" runner --junit "$WORK/cleanup-failed.xml" --arch X64 2>&1); rc=$?
check "the failed cleanup fixture is named with its output; the tests are green" "$out" \
"integration: integration.tmp-cleanup FAILED:
    | tmp-cleanup: could not remove /tmp/axl-x
  test-cr-flaky.sh PASS 3s (retry; attempt 1 failed — see test-cr-flaky.sh.attempt1.log)
  test-cr-pass.sh PASS 0s
  test-cr-skip.sh SKIP 0s (SKIP: no widget on this box)

integration: 3 passed, 0 failed, 1 SKIPPED (X64)
    skipped: test-cr-skip.sh"
check "...and the exit status is 0 (the cleanup failure does not fail the report)" "$rc" "0"
sed -e '/<testcase name="integration.test-cr-fail"/,/<\/testcase>/d' \
    -e '/<testcase name="integration.test-cr-hang"/,/<\/testcase>/d' \
    "$FX/stubs.xml" > "$WORK/green.xml"
out=$(python3 "$R" runner --junit "$WORK/green.xml" --arch X64 2>&1); rc=$?
check "control: the same run with the fixture green prints no FAILED line, exit 0" \
    "$(grep -c 'FAILED' <<< "$out") rc=$rc" "0 rc=0"

echo "=== verify: a job that has nothing to judge ==="
# No gate.* in the JUnit (stubs.xml is an integration run).
out=$(vr --jobs gates --x64 "$FX/stubs.xml")
check "gates with no gate.check-* in either tree: FAILED: no gate ran" "$out" \
"JOB      RC     TIME DETAIL
gates    1        0s FAILED: no gate ran
cross-arch: not compared (both arches were not run)
logs: /logs/here
SOMETHING FAILED
rc=1"
out=$(vr --jobs imggates --x64 "$FX/stubs.xml" --aa64 "$FX/stubs.xml")
check "imggates with no artifact gate: FAILED: no gate ran" "$out" \
"JOB      RC     TIME DETAIL
imggates 1        0s FAILED: no gate ran
cross-arch: not compared (both arches were not run)
logs: /logs/here
SOMETHING FAILED
rc=1"
out=$(vr --jobs lint,docs --x64 "$FX/stubs.xml")
check "lint and docs with no gate.lint / gate.docs: FAILED: gate.<job> (did not run)" "$out" \
"JOB      RC     TIME DETAIL
lint     1        0s FAILED: gate.lint (did not run)
docs     1        0s FAILED: gate.docs (did not run)
cross-arch: not compared (both arches were not run)
logs: /logs/here
SOMETHING FAILED
rc=1"
out=$(vr --jobs qloop)
check "qloop with no qloop run at all: FAILED: gate.qloop did not run" "$out" \
"JOB      RC     TIME DETAIL
qloop    1        0s FAILED: gate.qloop did not run
cross-arch: not compared (both arches were not run)
logs: /logs/here
SOMETHING FAILED
rc=1"
out=$(vr --jobs qloop --qloop "$FX/stubs.xml")
check "qloop whose run holds no gate.qloop: the same" "$(sed -n 2p <<< "$out")" \
    "qloop    1        0s FAILED: gate.qloop did not run"
out=$(vr --jobs lint,docs,gates,qloop --x64 "$FX/verify-x64.xml" --qloop "$FX/verify-qloop-judged.xml")
check "control: the same jobs over runs that hold them are green" "$(tail -n 2 <<< "$out")" \
"ALL GREEN (partial run -- NOT RUN: x64 aa64 imggates)
rc=0"

echo "=== exit 2, said: an input file it cannot read (§6 S7) ==="
# §6 S7 (fixed): --expect, --expect-x64/-aa64 and --qloop-verdict were read
# with no try/except: an unreadable one was an uncaught OSError -- exit 1
# (which reads as "a test failed") and a traceback. Now exit 2, "the report
# could not be made", said as an unreadable --junit is.
mkdir -p "$WORK/adir"
python3 "$R" runner --junit "$FX/stubs.xml" --arch X64 --expect "$WORK/adir" > "$WORK/s7a.txt" 2>&1; rc=$?
check "S7: runner --expect naming a directory: exit 2, said" "$(cat "$WORK/s7a.txt") rc=$rc" \
    "ctest-report: cannot read $WORK/adir: Is a directory rc=2"
python3 "$R" verify --jobs tests --x64 "$FX/stubs.xml" --expect-x64 "$WORK/adir" > "$WORK/s7b.txt" 2>&1; rc=$?
check "S7: verify --expect-x64 naming a directory: exit 2, said" "$(cat "$WORK/s7b.txt") rc=$rc" \
    "ctest-report: cannot read $WORK/adir: Is a directory rc=2"
python3 "$R" verify --jobs tests --aa64 "$FX/stubs.xml" --expect-aa64 "$WORK/adir" > "$WORK/s7c.txt" 2>&1; rc=$?
check "S7: verify --expect-aa64 naming a directory: exit 2, said" "$(cat "$WORK/s7c.txt") rc=$rc" \
    "ctest-report: cannot read $WORK/adir: Is a directory rc=2"
python3 "$R" units --junit "$FX/stubs.xml" --arch X64 --expect "$WORK/adir" > "$WORK/s7e.txt" 2>&1; rc=$?
check "S7: units --expect naming a directory: exit 2, said" "$(cat "$WORK/s7e.txt") rc=$rc" \
    "ctest-report: cannot read $WORK/adir: Is a directory rc=2"
# ...and one that is not UTF-8 text (the review's M4): a UnicodeDecodeError
# was a traceback too.
printf 'integration.test-a\n\377\376\n' > "$WORK/notutf8.txt"
python3 "$R" runner --junit "$FX/stubs.xml" --arch X64 --expect "$WORK/notutf8.txt" > "$WORK/s7f.txt" 2>&1; rc=$?
check "S7: runner --expect that is not UTF-8: exit 2, said" "$(cat "$WORK/s7f.txt") rc=$rc" \
    "ctest-report: cannot read $WORK/notutf8.txt: not UTF-8 text rc=2"
# A --junit that cannot be read: the reason, not the path again.
python3 "$R" runner --junit "$WORK/no-such.xml" --arch X64 > "$WORK/s7g.txt" 2>&1; rc=$?
check "an unreadable --junit: exit 2, its reason once" "$(cat "$WORK/s7g.txt") rc=$rc" \
    "ctest-report: cannot read $WORK/no-such.xml: No such file or directory rc=2"
# --qloop-verdict is is_file()-guarded: a directory is "no verdict", and
# only a file that exists and cannot be read raises.
out=$(vr --jobs qloop --qloop "$FX/verify-qloop-judged.xml" --qloop-verdict "$WORK/adir")
check "a directory as --qloop-verdict reads as no verdict: 'judged'" "$(sed -n 2p <<< "$out")" \
    "qloop    0        0s judged"
printf 'qloop-verdict: x\n' > "$WORK/noread.txt"; chmod 000 "$WORK/noread.txt"
if [[ -r "$WORK/noread.txt" ]]; then
    # Root reads a mode-000 file: the precondition, not the report, failed.
    check "control: a mode-000 file is unreadable to this user (not root)" "readable" "unreadable"
else
    python3 "$R" verify --jobs qloop --qloop "$FX/verify-qloop-judged.xml" \
        --qloop-verdict "$WORK/noread.txt" > "$WORK/s7d.txt" 2>&1; rc=$?
    check "S7: an unreadable --qloop-verdict file: exit 2, said" "$(cat "$WORK/s7d.txt") rc=$rc" \
        "ctest-report: cannot read $WORK/noread.txt: Permission denied rc=2"
fi
printf 'integration.test-cr-pass\n' > "$WORK/expect.txt"
out=$(python3 "$R" runner --junit "$WORK/green.xml" --arch X64 --expect "$WORK/expect.txt" 2>&1); rc=$?
check "control: a readable --expect is read, exit 0" "$(tail -n 2 <<< "$out") rc=$rc" \
"integration: 3 passed, 0 failed, 1 SKIPPED (X64)
    skipped: test-cr-skip.sh rc=0"

echo ""
echo "report characterisation: $PASS passed, $FAIL failed"
(( FAIL == 0 && PASS > 0 ))
