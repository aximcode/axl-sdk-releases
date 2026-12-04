#!/bin/bash
# test-meta: arch=none needs= est=3 local-only=0
# test-ctest-report.sh -- scripts/ctest-report.py, the report helper the
# CTest front ends render their output with (slice 5a step 6, decision 1;
# docs/AXL-Build-System-Design.md §10.8).
#
# It is a pure function of a ctest JUnit file, so it is pinned on FIXTURES
# CAPTURED FROM REAL ctest RUNS (test/integration/fixtures/ctest-report/),
# never hand-written ones -- the schema is ctest's, and a hand-written file
# would encode my belief about it:
#   stubs.xml        five stub integration tests through the real
#                    registration and run-one.sh --retry: pass, fail, a
#                    timeout, a 77 skip, a fail-then-pass flake
#   prep-failed.xml  the prep fixture failing, its dependents Not Run
#   pytest.xml       real pytest sessions with the axltest plugin, per node
#                    and bundled (make-pytest-fixtures.sh)
#
# Exact output, line for line (CLAUDE.md: substrings lie).
#
# Usage: ./test/integration/test-ctest-report.sh

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
R="$PROJECT_DIR/scripts/ctest-report.py"
FX="$SCRIPT_DIR/fixtures/ctest-report"

WORK="$(mktemp -d -t axl-ctreport.XXXXXXXX)"
axl_trap_exit 'rm -rf "$WORK"'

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

echo "=== runner: the per-test lines and the headline ==="
out=$(python3 "$R" runner --junit "$FX/stubs.xml" --arch X64); rc=$?
check "each test's own run-one line, sorted by name, a failure's excerpt under it; skips count as passed and are named" "$out" \
"  test-cr-fail.sh FAIL 3s (after retry)
    --- test-cr-fail.sh output (last 25 lines) ---
    | stub fail
    --- end test-cr-fail.sh ---
  test-cr-flaky.sh PASS 3s (retry; attempt 1 failed — see test-cr-flaky.sh.attempt1.log)
  test-cr-hang.sh TIMEOUT 9s (after retry; test declares est=1s, limit was 3s)
    --- test-cr-hang.sh output (last 25 lines) ---
    --- end test-cr-hang.sh ---
  test-cr-pass.sh PASS 0s
  test-cr-skip.sh SKIP 0s (SKIP: no widget on this box)

integration: 3 passed, 2 failed, 1 SKIPPED (X64)
    skipped: test-cr-skip.sh"
check "a failure exits 1" "$rc" "1"

echo "=== runner: a fixture that failed is the cause, not 'N failed' ==="
out=$(python3 "$R" runner --junit "$FX/prep-failed.xml" --arch X64); rc=$?
check "the failed fixture is named with its output, and its dependents read NOT RUN" "$out" \
"integration: integration.prep FAILED:
    | pre-build FAILED -- see _prebuild.log
  test-fx-a.sh NOT RUN (Fixture dependency failed: integration.prep)
  test-fx-b.sh NOT RUN (Fixture dependency failed: integration.prep)

integration: 0 passed, 2 failed (X64)"
check "...and exits 1" "$rc" "1"

echo "=== runner: what the pool check said is said once, before the tests ==="
# run-integration.sh keeps no pool decision of its own (docs/AXL-Test-Phase2-
# Design.md §4.2.1): the registration's integration.pool fixture says which
# pool the run has and why, and a run that PASSED it must still say so.
pool_case() {   # pool_case OUTPUT -> stubs.xml with an integration.pool fixture that printed OUTPUT
    sed -e '/<testcase name="integration.prep"/i\
\t<testcase name="integration.pool" classname="integration.pool" time="0.1" status="run">\
\t\t<properties>\
\t\t\t<property name="cmake_labels" value="prep"/>\
\t\t</properties>\
\t\t<system-out>'"$1"'\
</system-out>\
\t</testcase>' "$FX/stubs.xml"
}
pool_case 'pool: none (no service at /x/y.sock) -- guest= tests boot' > "$WORK/pool-none.xml"
check "a said reason is printed as it was said" \
    "$(python3 "$R" runner --junit "$WORK/pool-none.xml" --arch X64 | head -2)" \
"integration: pool: none (no service at /x/y.sock) -- guest= tests boot
  test-cr-fail.sh FAIL 3s (after retry)"
# lib/pool-check.sh's line names the service neutrally (`pool: service <id>
# on <socket>`), whichever pool CLI answered; an older bare status line is
# still named as the pool's.
pool_case 'pool: service stub on stub.sock, agents: AARCH64 X64' > "$WORK/pool-ok.xml"
check "a passing check's status line is the pool's, as said" \
    "$(python3 "$R" runner --junit "$WORK/pool-ok.xml" --arch X64 | head -1)" \
    "integration: pool: service stub on stub.sock, agents: AARCH64 X64"
# The class keys (lib/pool-keys.sh, the integration.pool-keys fixture): what
# it said follows the pool's line -- above all a "no class keys" reason, for
# a run whose pooled tests are then all uncached.
sed -e '/<testcase name="integration.prep"/i\
\t<testcase name="integration.pool-keys" classname="integration.pool-keys" time="0.1" status="run">\
\t\t<properties>\
\t\t\t<property name="cmake_labels" value="prep"/>\
\t\t</properties>\
\t\t<system-out>pool: no class keys (X64, exit 1: axlpool class-keys: refused: bad-tree: x) -- pooled tests are not cached this run\
</system-out>\
\t</testcase>' "$WORK/pool-ok.xml" > "$WORK/pool-keys.xml"
check "what the class-keys fixture said is printed, after the pool's line" \
    "$(python3 "$R" runner --junit "$WORK/pool-keys.xml" --arch X64 | head -2)" \
"integration: pool: service stub on stub.sock, agents: AARCH64 X64
integration: pool: no class keys (X64, exit 1: axlpool class-keys: refused: bad-tree: x) -- pooled tests are not cached this run"
# The guest= tests whose class the pool does not serve, booted
# (integration.pool-unserved): said after the pool's lines.
sed -e '/<testcase name="integration.prep"/i\
\t<testcase name="integration.pool-unserved" classname="integration.pool-unserved" time="0.0" status="run">\
\t\t<properties>\
\t\t\t<property name="cmake_labels" value="prep"/>\
\t\t</properties>\
\t\t<system-out>pool: classes this pool does not serve, so booted: test-x-qemu (sshd_x)\
</system-out>\
\t</testcase>' "$WORK/pool-keys.xml" > "$WORK/pool-unserved.xml"
check "what pool-unserved said is printed, after the class keys" \
    "$(python3 "$R" runner --junit "$WORK/pool-unserved.xml" --arch X64 | head -3)" \
"integration: pool: service stub on stub.sock, agents: AARCH64 X64
integration: pool: no class keys (X64, exit 1: axlpool class-keys: refused: bad-tree: x) -- pooled tests are not cached this run
integration: pool: classes this pool does not serve, so booted: test-x-qemu (sshd_x)"
check "control: no pool fixture, no pool line" \
    "$(python3 "$R" runner --junit "$FX/stubs.xml" --arch X64 | grep -c 'pool')" "0"

echo "=== runner: ctest's verdict and the test's own line must agree ==="
# A passing ctest status with a FAIL line (or a line missing altogether) is a
# disagreement, and a disagreement is a FAIL -- never resolved in the test's
# favour.
sed -e 's|<system-out>  test-cr-pass.sh PASS 0s|<system-out>  test-cr-pass.sh FAIL 0s|' \
    "$FX/stubs.xml" > "$WORK/disagree.xml"
out=$(python3 "$R" runner --junit "$WORK/disagree.xml" --arch X64 | grep 'test-cr-pass')
check "status passed + a FAIL line reads FAIL, saying both" "$out" \
"  test-cr-pass.sh FAIL (ctest: passed; the test's own line: test-cr-pass.sh FAIL 0s)"
sed -e 's|<system-out>  test-cr-pass.sh PASS 0s|<system-out>nothing useful|' \
    "$FX/stubs.xml" > "$WORK/noline.xml"
out=$(python3 "$R" runner --junit "$WORK/noline.xml" --arch X64 | grep 'test-cr-pass')
check "no result line at all reads FAIL" "$out" \
"  test-cr-pass.sh FAIL (ctest: passed; the test printed no result line)"

echo "=== runner: run-one's notices about a test are shown with it ==="
# A pool miss is said by run-one ("  <name>.sh: pool miss (...); running it
# booted") inside the test's own output; the runner printed it live, and a
# test that ran booted for a reason should still say so.
sed -e 's|<system-out>  test-cr-pass.sh PASS 0s|<system-out>  test-cr-pass.sh: pool miss (no guest: miss); running it booted\n  test-cr-pass.sh PASS 0s|' \
    "$FX/stubs.xml" > "$WORK/notice.xml"
out=$(python3 "$R" runner --junit "$WORK/notice.xml" --arch X64 | grep 'test-cr-pass')
check "the notice comes first, then the result line" "$out" \
"  test-cr-pass.sh: pool miss (no guest: miss); running it booted
  test-cr-pass.sh PASS 0s"

# ctest's own backstop (TIMEOUT) kills run-one before it prints a line: say
# what ctest said, not merely that the line is missing.
sed -e 's|<testcase name="integration.test-cr-pass" classname="integration.test-cr-pass" time="0.0111433" status="run">|<testcase name="integration.test-cr-pass" classname="integration.test-cr-pass" time="756" status="fail"><failure message="Timeout"/>|' \
    -e 's|<system-out>  test-cr-pass.sh PASS 0s|<system-out>partial output|' "$FX/stubs.xml" > "$WORK/backstop.xml"
out=$(python3 "$R" runner --junit "$WORK/backstop.xml" --arch X64 | grep 'test-cr-pass')
check "a test ctest killed reads FAIL with ctest's reason" "$out" \
"  test-cr-pass.sh FAIL (ctest: failed (Timeout); the test printed no result line)"
# ...but the backstop SIGTERMs run-one first (TIMEOUT_SIGNAL_NAME, design
# §10.15), and run-one, stopped, prints a line of its own: shown as it is,
# with its excerpt -- ctest's Timeout agrees with a FAIL.
sed -e 's|<testcase name="integration.test-cr-pass" classname="integration.test-cr-pass" time="0.0111433" status="run">|<testcase name="integration.test-cr-pass" classname="integration.test-cr-pass" time="759" status="fail"><failure message="Timeout"/>|' \
    -e 's|<system-out>  test-cr-pass.sh PASS 0s|<system-out>  test-cr-pass.sh FAIL 756s (stopped by SIGTERM from outside -- not its own 240s limit, and not a verdict)\n    --- test-cr-pass.sh output (last 25 lines) ---\n    \| KILLED: test-cr-pass.sh received SIGTERM 5s in\n    --- end test-cr-pass.sh ---|' \
    "$FX/stubs.xml" > "$WORK/stopped.xml"
out=$(python3 "$R" runner --junit "$WORK/stopped.xml" --arch X64 \
    | sed -n '/^  test-cr-pass\.sh /,/--- end test-cr-pass\.sh ---/p')
check "a test the backstop's SIGTERM stopped reads run-one's own line and excerpt" "$out" \
"  test-cr-pass.sh FAIL 756s (stopped by SIGTERM from outside -- not its own 240s limit, and not a verdict)
    --- test-cr-pass.sh output (last 25 lines) ---
    | KILLED: test-cr-pass.sh received SIGTERM 5s in
    --- end test-cr-pass.sh ---"
# A result line must be THIS test's: another test's line in its output (a
# nested run, say) is not its result.
sed -e 's|<system-out>  test-cr-pass.sh PASS 0s|<system-out>  test-other.sh PASS 0s|' "$FX/stubs.xml" > "$WORK/foreign.xml"
out=$(python3 "$R" runner --junit "$WORK/foreign.xml" --arch X64 | grep 'test-cr-pass')
check "another test's result line is not this test's" "$out" \
"  test-cr-pass.sh FAIL (ctest: passed; the test printed no result line)"

echo "=== runner: an UNJUDGED test is counted apart, never as a pass ==="
# run-one.sh prints `<name>.sh UNJUDGED` for a 77 that carried an
# `UNJUDGED: <why>` line (a timing test whose guest the host starved); ctest
# saw the 77 as a skip. It is not a pass, not a skip, not a failure: named,
# counted on its own, and the exit is 3 -- nothing failed, not green.
sed -e 's|<system-out>  test-cr-skip.sh SKIP 0s (SKIP: no widget on this box)|<system-out>  test-cr-skip.sh UNJUDGED 0s (after retry; UNJUDGED: 1 timing bound missed while starved)|' \
    "$FX/stubs.xml" > "$WORK/unjudged.xml"
out=$(python3 "$R" runner --junit "$WORK/unjudged.xml" --arch X64 | grep -E 'test-cr-skip|^integration:|^    unjudged:')
check "the UNJUDGED line is shown, counted apart from passes and skips, and named" "$out" \
"  test-cr-skip.sh UNJUDGED 0s (after retry; UNJUDGED: 1 timing bound missed while starved)
integration: 2 passed, 2 failed, 1 UNJUDGED (X64)
    unjudged: test-cr-skip.sh"
sed -e '/<testcase name="integration.test-cr-fail"/,/<\/testcase>/d' \
    -e '/<testcase name="integration.test-cr-hang"/,/<\/testcase>/d' \
    "$WORK/unjudged.xml" > "$WORK/unjudged-only.xml"
out=$(python3 "$R" runner --junit "$WORK/unjudged-only.xml" --arch X64); rc=$?
check "nothing failed but something UNJUDGED: the headline says so" "$(tail -3 <<<"$out")" \
"integration: 2 passed, 0 failed, 1 UNJUDGED (X64)
    unjudged: test-cr-skip.sh
integration: NOT GREEN: UNJUDGED -- test-cr-skip.sh ran but reached no verdict (its UNJUDGED line says why: CPU starvation, or a package mirror that did not answer). Not a pass; re-run it once that has cleared."
check "...and the runner exits 3" "$rc" "3"
# An UNJUDGED line under a PASSING ctest status is a disagreement, like any.
sed -e 's|<system-out>  test-cr-pass.sh PASS 0s|<system-out>  test-cr-pass.sh UNJUDGED 0s|' \
    "$FX/stubs.xml" > "$WORK/uj-disagree.xml"
out=$(python3 "$R" runner --junit "$WORK/uj-disagree.xml" --arch X64 | grep 'test-cr-pass')
check "status passed + an UNJUDGED line reads FAIL, saying both" "$out" \
"  test-cr-pass.sh FAIL (ctest: passed; the test's own line: test-cr-pass.sh UNJUDGED 0s)"
# ...and under a FAILING one: the test's line says UNJUDGED, ctest says it
# failed -- a disagreement, so FAIL.
sed -e 's|<system-out>  test-cr-fail.sh FAIL 3s (after retry)|<system-out>  test-cr-fail.sh UNJUDGED 3s (after retry)|' \
    "$FX/stubs.xml" > "$WORK/uj-failed.xml"
out=$(python3 "$R" runner --junit "$WORK/uj-failed.xml" --arch X64 | grep 'test-cr-fail')
check "status failed + an UNJUDGED line reads FAIL, saying both" "$out" \
"  test-cr-fail.sh FAIL (ctest: failed; the test's own line: test-cr-fail.sh UNJUDGED 3s (after retry))"
echo "=== verdict: one test's judged result, for the quiet re-run ==="
# PASS only when ctest ran it and its own line says PASS; anything else --
# a skip, UNJUDGED, a failure, a test the report does not hold -- is named.
for v in "test-cr-pass.sh|$FX/stubs.xml|PASS|0" \
         "test-cr-skip.sh|$FX/stubs.xml|SKIP|1" \
         "test-cr-skip.sh|$WORK/unjudged.xml|UNJUDGED|1" \
         "test-cr-fail.sh|$FX/stubs.xml|FAIL|1" \
         "test-cr-gone.sh|$FX/stubs.xml|MISSING|1" \
         "test-cr-pass.sh|$WORK/uj-disagree.xml|FAIL|1"; do
    IFS='|' read -r t f want wrc <<<"$v"
    out=$(python3 "$R" verdict --junit "$f" --test "$t"); rc=$?
    check "verdict $t in ${f##*/} -> $want, exit $wrc" "$out|$rc" "$want|$wrc"
done
out=$(python3 "$R" verdict --junit "$WORK/nonexistent.xml" --test test-cr-pass.sh 2>/dev/null); rc=$?
check "verdict of an unreadable file is exit 2" "$out|$rc" "|2"

echo "=== unjudged: the names a release run must re-run alone ==="
out=$(python3 "$R" unjudged --junit "$WORK/unjudged.xml"); rc=$?
check "one script name per UNJUDGED test" "$out|$rc" "test-cr-skip.sh|0"
out=$(python3 "$R" unjudged --junit "$FX/stubs.xml"); rc=$?
check "none: empty, exit 0 (a SKIP is not UNJUDGED)" "$out|$rc" "|0"
out=$(python3 "$R" unjudged --junit "$WORK/nonexistent.xml" 2>/dev/null); rc=$?
check "an unreadable file is exit 2, not an empty answer" "$out|$rc" "|2"

echo "=== runner: every requested test must be in the results ==="
printf '%s\n' integration.test-cr-pass integration.test-cr-gone > "$WORK/expect"
out=$(python3 "$R" runner --junit "$FX/stubs.xml" --arch X64 --expect "$WORK/expect" \
      | grep -E 'test-cr-gone|^integration:')
check "a requested test ctest never ran reads NOT RUN and counts as failed" "$out" \
"  test-cr-gone.sh NOT RUN (ctest never ran it -- not registered?)
integration: 3 passed, 3 failed, 1 SKIPPED (X64)"

echo "=== runner: pytest tests, by their CTest names (docs/AXL-Test-Phase2-Design.md §4.2.3) ==="
# pytest.xml: real pytest sessions with the axltest plugin, registered as
# AxlPytest.cmake registers them -- six per-node tests and two bundles
# (fixtures/ctest-report/make-pytest-fixtures.sh). The plugin prints one
# `  <ctest-name> WORD <n>s` line per CTest test; the name is the CTest name
# itself, brackets and `::` included.
PE="    --- pytest.test_cr.py::test_fail failure (last 25 lines) ---
    | >   def test_fail(): assert False, \"boom\"
    |                      ^^^^^^^^^^^^^^^^^^^^
    | E   AssertionError: boom
    | E   assert False
    |
    | test_cr.py:6: AssertionError
    --- end pytest.test_cr.py::test_fail ---"
out=$(python3 "$R" runner --junit "$FX/pytest.xml" --arch X64); rc=$?
check "each pytest test's own line, a bundle's and a node's apart, a failure's excerpt under it" "$out" \
"  pytest.test_cr.py FAIL 0s (1 of 6 failed: test_fail)
$PE
  pytest.test_cr.py::test_fail FAIL 0s (after retry)
$PE
  pytest.test_cr.py::test_flaky PASS 0s (retry; attempt 1 failed)
  pytest.test_cr.py::test_pass PASS 0s
  pytest.test_cr.py::test_skip SKIP 0s (SKIP: no widget here)
  pytest.test_cr.py::test_tool[grep_match] PASS 0s
  pytest.test_cr.py::test_unjudged UNJUDGED 0s (after retry; UNJUDGED: 1 timing bound missed while starved)
  pytest.test_ok.py PASS 0s (1 passed, 1 skipped)

integration: 5 passed, 2 failed, 1 SKIPPED, 1 UNJUDGED (X64)
    skipped: pytest.test_cr.py::test_skip
    unjudged: pytest.test_cr.py::test_unjudged"
check "...and exits 1" "$rc" "1"
sed -e 's|  pytest.test_cr.py::test_pass PASS 0s|  pytest.test_cr.py::test_pass CACHED 0s (inputs identical to its last green run: run-1/pytest.test_cr.py::test_pass.log)|' \
    "$FX/pytest.xml" > "$WORK/py-cached.xml"
out=$(python3 "$R" runner --junit "$WORK/py-cached.xml" --arch X64 | grep -E 'test_pass|^integration:')
check "a pytest CACHED line is shown and counted as passed" "$out" \
"  pytest.test_cr.py::test_pass CACHED 0s (inputs identical to its last green run: run-1/pytest.test_cr.py::test_pass.log)
integration: 5 passed, 2 failed, 1 SKIPPED, 1 UNJUDGED (X64)"
sed -e 's|  pytest.test_cr.py::test_pass PASS 0s|  pytest.test_cr.py::test_pass FAIL 0s|' \
    "$FX/pytest.xml" > "$WORK/py-disagree.xml"
out=$(python3 "$R" runner --junit "$WORK/py-disagree.xml" --arch X64 | grep 'test_pass')
check "a pytest FAIL line under ctest's pass is a disagreement: FAIL, saying both" "$out" \
"  pytest.test_cr.py::test_pass FAIL (ctest: passed; the test's own line: pytest.test_cr.py::test_pass FAIL 0s)"
# A bundle's name is a prefix of each node's: neither may stand for the other.
sed -e 's|  pytest.test_cr.py FAIL 0s (1 of 6 failed: test_fail)|  pytest.test_cr.py::test_fail FAIL 0s|' \
    "$FX/pytest.xml" > "$WORK/py-prefix.xml"
out=$(python3 "$R" runner --junit "$WORK/py-prefix.xml" --arch X64 | grep '^  pytest.test_cr.py ')
check "a node's line in a bundle's output is not the bundle's line" "$out" \
"  pytest.test_cr.py FAIL (ctest: failed; the test printed no result line)"
sed -e 's|  pytest.test_cr.py::test_pass PASS 0s|  pytest.test_cr.py::test_pass_more PASS 0s|' \
    "$FX/pytest.xml" > "$WORK/py-longer.xml"
out=$(python3 "$R" runner --junit "$WORK/py-longer.xml" --arch X64 | grep 'test_pass')
check "a longer name's line is not this test's" "$out" \
"  pytest.test_cr.py::test_pass FAIL (ctest: passed; the test printed no result line)"
for v in "pytest.test_cr.py::test_pass|PASS|0" "pytest.test_cr.py::test_tool[grep_match]|PASS|0" \
         "pytest.test_cr.py::test_unjudged|UNJUDGED|1" "pytest.test_cr.py::test_skip|SKIP|1" \
         "pytest.test_cr.py|FAIL|1" "pytest.test_ok.py|PASS|0" "pytest.test_gone.py|MISSING|1"; do
    IFS='|' read -r t want wrc <<<"$v"
    out=$(python3 "$R" verdict --junit "$FX/pytest.xml" --test "$t"); rc=$?
    check "verdict $t -> $want, exit $wrc" "$out|$rc" "$want|$wrc"
done
out=$(python3 "$R" unjudged --junit "$FX/pytest.xml"); rc=$?
check "unjudged names a pytest test by its CTest name" "$out|$rc" "pytest.test_cr.py::test_unjudged|0"
printf '%s\n' pytest.test_cr.py::test_pass 'pytest.test_cr.py::test_gone' > "$WORK/py-expect"
out=$(python3 "$R" runner --junit "$FX/pytest.xml" --arch X64 --expect "$WORK/py-expect" | grep 'test_gone')
check "a requested pytest test ctest never ran reads NOT RUN" "$out" \
"  pytest.test_cr.py::test_gone NOT RUN (ctest never ran it -- not registered?)"

echo "=== verify: the table, from the three runs' JUnit files ==="

# verify-*.xml come from real ctest runs of stand-in tests
# (fixtures/ctest-report/make-verify-fixtures.sh): the one-boot unit run (a
# full verify), the unit binaries and their ratchet (--apps), the gates (one
# labelled artifact), lint, docs, qloop.
V="$WORK/verdict.txt"
echo "qloop-verdict: AxlTestLoop alone on x64 (quiet slot): 173 passed, 0 failed (X64) in 27s; the guest's QEMU waited 5 ms for a CPU" > "$V"
vr() {   # vr ARGS... -> output, then "rc=N"
    python3 "$R" verify --logs /logs/here --known-apps 2 "$@" 2>&1; echo "rc=$?"
}
# THE tests JOB (docs/AXL-Test-Phase2-Design.md §4.6, S12): the integration
# and pytest tests `verify.sh --affected` runs in each tree, judged as the
# runner judges them (each test's own line, ctest's status the cross-check):
# a failure names each test (an aa64 one as such), an UNJUDGED one is the
# verdict's exit 3, a green row counts them.
FX2="$(dirname "$0")/fixtures/ctest-report"
keep() {   # keep FILE NAME... -> FILE with only the testcases NAME... (and its fixtures)
    python3 - "$@" <<'PY'
import sys, xml.etree.ElementTree as ET
src, names = sys.argv[1], set(sys.argv[2:])
tree = ET.parse(src)
for suite in tree.getroot().iter("testsuite"):
    for tc in list(suite.findall("testcase")):
        if tc.get("name", "").startswith(("integration.", "pytest.")) and tc.get("name") not in names:
            suite.remove(tc)
tree.write(sys.stdout, encoding="unicode")
PY
}
trow() { grep -E '^tests ' <<< "$1" | sed -E 's/^(tests +[^ ]+ +)[0-9]+s /\1Ns /'; }
out=$(vr --jobs tests --x64 "$FX2/stubs.xml" --aa64 "$FX2/pytest.xml")
check "tests: a failure in either tree is named, aa64's as one, and the run FAILED" \
    "$(trow "$out")|$(tail -2 <<< "$out" | paste -sd'|')" \
    "tests    1       Ns FAILED: test-cr-fail.sh test-cr-hang.sh aa64:pytest.test_cr.py aa64:pytest.test_cr.py::test_fail|SOMETHING FAILED|rc=1"
keep "$FX2/pytest.xml" pytest.test_cr.py::test_pass pytest.test_cr.py::test_unjudged pytest.test_ok.py > "$WORK/t-unj.xml"
keep "$FX2/stubs.xml" integration.test-cr-pass integration.test-cr-skip > "$WORK/t-green.xml"
out=$(vr --jobs tests --x64 "$WORK/t-green.xml" --aa64 "$WORK/t-unj.xml")
check "tests: an UNJUDGED test is neither green nor red -- exit 3, named" \
    "$(trow "$out")|$(tail -2 <<< "$out" | paste -sd'|')" \
    "tests    UNJ      Ns 4 passed, 1 skipped, 1 UNJUDGED: aa64:pytest.test_cr.py::test_unjudged|NOT GREEN: UNJUDGED -- tests: aa64:pytest.test_cr.py::test_unjudged ran but reached no verdict (its UNJUDGED line says why). Re-run it once that has cleared.|rc=3"
out=$(vr --jobs tests --x64 "$WORK/t-green.xml")
check "tests: green counts what passed and skipped" "$(trow "$out")|$(tail -1 <<< "$out")" \
    "tests    0        Ns 2 passed, 1 skipped|rc=0"
printf '%s\n' integration.test-cr-pass integration.test-cr-skip integration.test-cr-gone > "$WORK/t-expect.txt"
out=$(vr --jobs tests --x64 "$WORK/t-green.xml" --expect-x64 "$WORK/t-expect.txt")
check "tests: a selected test ctest never ran is NOT RUN, not one fewer green" "$(trow "$out")|$(tail -1 <<< "$out")" \
    "tests    1        Ns FAILED: test-cr-gone.sh (ctest never ran it)|rc=1"
out=$(vr --jobs tests,qloop --x64 "$WORK/t-green.xml" --aa64 "$WORK/t-unj.xml" --qloop "$FX/verify-qloop-unjudged.xml" --qloop-verdict "$V")
check "tests and qloop both UNJUDGED: the verdict names both" "$(tail -2 <<< "$out" | sed -n 1p)" \
    "NOT GREEN: UNJUDGED -- tests: aa64:pytest.test_cr.py::test_unjudged ran but reached no verdict (its UNJUDGED line says why). Re-run it once that has cleared; qloop: $(sed 's/^qloop-verdict: //' "$V"). Re-run --only=qloop on a quiet box."
out=$(vr --jobs tests --x64 "$FX/verify-x64.xml")
check "tests: a run that held none of them is not a pass" "$(trow "$out")|$(tail -1 <<< "$out")" \
    "tests    1        Ns FAILED: no integration or pytest test ran|rc=1"
ALL=(--jobs x64,aa64,lint,gates,imggates,qloop,docs --x64 "$FX/verify-x64.xml" --aa64 "$FX/verify-aa64.xml")
out=$(vr "${ALL[@]}" --qloop "$FX/verify-qloop-judged.xml" --qloop-verdict "$V")
check "every job green: the table, the cross-arch line, ALL GREEN" "$out" \
"JOB      RC     TIME DETAIL
x64      0        0s 14824 passed, 0 failed, 12 group(s) SKIPPED (84 assertions) (X64) in 105.504s
aa64     0        0s 14841 passed, 0 failed, 16 group(s) SKIPPED (67 assertions) (AARCH64) in 107.490s
lint     0        0s lint: clean (clang-tidy over the x64-lint preset)
gates    0        0s 2 gate(s) clean
imggates 0        0s 1 image gate(s) clean
qloop    0        0s AxlTestLoop alone on x64 (quiet slot): 173 passed, 0 failed (X64) in 27s; the guest's QEMU waited 5 ms for a CPU
docs     0        0s 0 warnings/errors
cross-arch: both 14908  OK
ALL GREEN
rc=0"
# A gate that passes can still WARN (check-test-est's est drift): the row names
# it, or no one reads it -- verify shows a passing gate's output nowhere else.
sed 's/>check-a: clean$/>check-a: clean\ncheck-a: WARN -- 1 test(s) take over twice their est=/' \
    "$FX/verify-x64.xml" > "$WORK/verify-x64-warn.xml"
out=$(vr --jobs gates --x64 "$WORK/verify-x64-warn.xml" --aa64 "$FX/verify-aa64.xml")
check "a passing gate's WARN line is named on the gates row, still green" \
    "$(grep '^gates' <<< "$out")|$(tail -1 <<< "$out")" \
    "gates    0        0s 2 gate(s) clean; WARN from gate.check-a (its log has why)|rc=0"
out=$(vr --jobs x64,aa64,gates --x64 "$FX/verify-x64-failed.xml" --aa64 "$FX/verify-aa64.xml")
check "a failure names the failed tests, keeps the logs, says SOMETHING FAILED" "$out" \
"JOB      RC     TIME DETAIL
x64      1        0s FAILED: 14823 passed, 1 failed, 12 group(s) SKIPPED (84 assertions) (X64) in 104.100s
aa64     0        0s 14841 passed, 0 failed, 16 group(s) SKIPPED (67 assertions) (AARCH64) in 107.490s
gates    1        0s FAILED: check-b
cross-arch: MISMATCH x64=14907 aa64=14908
logs: /logs/here
SOMETHING FAILED
rc=1"
out=$(vr --jobs=gates --x64 "$FX/verify-x64.xml" --aa64 "$FX/verify-aa64-gate-failed.xml" | grep -E '^gates|^rc=')
check "the gates job reads BOTH trees, and names an aa64 gate as one" "$out" \
"gates    1        0s FAILED: aa64:check-c
rc=1"
out=$(vr --jobs x64,aa64 --x64 "$FX/verify-x64.xml" --aa64 "$FX/verify-aa64-diverged.xml" | grep -E '^cross-arch|^rc=')
check "a cross-arch divergence of the one-boot totals (passed + skipped) fails" "$out" \
"cross-arch: MISMATCH x64=14908 aa64=14907
rc=1"
out=$(vr --jobs x64 --x64 "$FX/verify-x64-truncated.xml" | grep -E '^x64|^rc=')
check "a one-boot run that passed but left no Results line is a FAIL, not green" "$out" \
"x64      1        0s FAILED: unit.one-boot printed no Results line (its output cut short by --test-output-size?)
rc=1"
out=$(vr --jobs x64,aa64 --apps AxlTestB --x64 "$FX/verify-x64-apps.xml" --aa64 "$FX/verify-aa64-apps.xml")
check "--apps: the subset, compared, each binary held to its own floor; the total ratchet and the budget NOT applied, and said so" "$out" \
"JOB      RC     TIME DETAIL
x64      0        0s 1 of 1 --apps unit binaries passed (1 of 1 binaries run held their own floors; the total ratchet and the wall-clock budget do not judge a subset)
aa64     0        0s 1 of 1 --apps unit binaries passed (1 of 1 binaries run held their own floors; the total ratchet and the wall-clock budget do not judge a subset)
cross-arch: both 5  OK (--apps subset only: AxlTestB -- NOT the full suite)
apps: PARTIAL -- x64/aa64 ran ONLY AxlTestB, not all 2 unit binaries. The total ratchet and the wall-clock budget were NOT applied, and no baseline was written; each row says what the per-binary floors (.last-pass-counts) judged.
ALL GREEN (partial run -- NOT RUN: lint gates imggates qloop docs; the unit binaries other than AxlTestB; the total ratchet and the wall-clock budget (no baseline written))
rc=0"
# --affected, per arch (§6 V3, the review's I1): each arch ran its OWN
# selector's binaries -- x64 A and B, aa64 B -- so each row is judged by its
# own list, the cross-arch compare is over the binaries both ran, and the
# PARTIAL line names each arch's. Handed the union alone, the aa64 row
# failed "not registered: AxlTestA" and the compare was a MISMATCH.
out=$(vr --jobs x64,aa64 --apps AxlTestA,AxlTestB --apps-x64 AxlTestA,AxlTestB --apps-aa64 AxlTestB \
      --x64 "$FX/verify-x64-apps-ab.xml" --aa64 "$FX/verify-aa64-apps.xml")
check "--apps per arch: each row by its own list, compared over the binaries both ran" "$out" \
"JOB      RC     TIME DETAIL
x64      0        0s 2 of 2 --apps unit binaries passed (no per-binary floor judged them; the total ratchet and the wall-clock budget do not judge a subset)
aa64     0        0s 1 of 1 --apps unit binaries passed (1 of 1 binaries run held their own floors; the total ratchet and the wall-clock budget do not judge a subset)
cross-arch: both 5  OK (--apps subset only: AxlTestB, which both arches ran -- NOT the full suite)
apps: PARTIAL -- x64 ran ONLY AxlTestA,AxlTestB and aa64 ONLY AxlTestB, not all 2 unit binaries. The total ratchet and the wall-clock budget were NOT applied, and no baseline was written; each row says what the per-binary floors (.last-pass-counts) judged.
ALL GREEN (partial run -- NOT RUN: lint gates imggates qloop docs; the unit binaries other than x64's AxlTestA,AxlTestB and aa64's AxlTestB; the total ratchet and the wall-clock budget (no baseline written))
rc=0"
out=$(vr --jobs x64,aa64 --apps AxlTestA,AxlTestB --apps-x64 AxlTestA --apps-aa64 AxlTestB \
      --x64 "$FX/verify-x64-apps-ab.xml" --aa64 "$FX/verify-aa64-apps.xml" | grep -E '^(cross-arch|rc=)')
check "--apps per arch with no binary in common: not compared, not a MISMATCH" "$out" \
"cross-arch: not compared (the arches ran no unit binary in common)
rc=0"
out=$(vr --jobs x64,aa64 --apps AxlTestB --x64 "$FX/verify-x64-apps-belowfloor.xml" --aa64 "$FX/verify-aa64-apps.xml" | grep -E '^(x64 |rc=)')
check "--apps with a binary below its own floor: the row fails and quotes the floor" "$out" \
"x64      1        0s FAILED: unit.ratchet -- FAIL: unit-ratchet: AxlTestB: 5 < floor 6
rc=1"
out=$(vr --jobs x64,aa64 --apps AxlTestB --x64 "$FX/verify-x64-apps-nofloors.xml" --aa64 "$FX/verify-aa64-apps-nofloors.xml" | grep -E '^(x64|aa64|apps:) ')
check "--apps with NO floors file: the rows say no binary was judged, and nothing claims a floor held" "$out" \
"x64      0        0s 1 of 1 --apps unit binaries passed (no floors file (/t/.last-pass-counts) -- no binary judged; the total ratchet and the wall-clock budget do not judge a subset)
aa64     0        0s 1 of 1 --apps unit binaries passed (no floors file (/t/.last-pass-counts) -- no binary judged; the total ratchet and the wall-clock budget do not judge a subset)
apps: PARTIAL -- x64/aa64 ran ONLY AxlTestB, not all 2 unit binaries. The total ratchet and the wall-clock budget were NOT applied, and no baseline was written; each row says what the per-binary floors (.last-pass-counts) judged."
out=$(vr --jobs x64,aa64 --x64 "$FX/verify-x64-pooled.xml" --aa64 "$FX/verify-aa64-pooled.xml")
check "a full POOLED run: the ratchet AND its budget verdict, judged or not, in the row" "$out" \
"JOB      RC     TIME DETAIL
x64      0        0s unit ratchet: 10 assertions across 2 binaries (baseline 10; 0 red); unit budget: 61.2 s of pooled guest time across 2 binaries (budget 110 s)
aa64     0        0s unit ratchet: 10 assertions across 2 binaries (baseline 10; 0 red); unit budget: not judged -- a judge-only tree (WRITE 0), as its one-boot run skips the budget too
cross-arch: both 10  OK
ALL GREEN (partial run -- NOT RUN: lint gates imggates qloop docs)
rc=0"
out=$(vr --jobs x64,aa64 --x64 "$FX/verify-x64-pooled-unjudged.xml" --aa64 "$FX/verify-aa64-pooled.xml" | tail -2)
check "...the x64 budget NOT judged: the verdict says what the run no longer proves" "$out" \
"ALL GREEN (partial run -- NOT RUN: lint gates imggates qloop docs; the x64 unit budget (not judged -- 1 of 2 binaries ran booted (its guest time includes its own boot)))
rc=0"
out=$(vr --jobs x64,aa64 --x64 "$FX/verify-x64-pooled-nobudget.xml" --aa64 "$FX/verify-aa64-pooled.xml" | tail -2)
check "...a ratchet that printed NO budget line: unjudged, said -- never silently green" "$out" \
"ALL GREEN (partial run -- NOT RUN: lint gates imggates qloop docs; the x64 unit budget (the ratchet printed no budget line))
rc=0"
out=$(vr --jobs x64,aa64 --apps AxlTestA,AxlTestB --x64 "$FX/verify-x64-apps-whole.xml" --aa64 "$FX/verify-aa64-pooled.xml" | tail -2 | head -1)
check "...--apps naming every binary: the --apps note covers the budget, said ONCE" \
    "$(grep -c 'the x64 unit budget' <<< "$out") $(grep -c 'the total ratchet and the wall-clock budget' <<< "$out")" "0 1"
out=$(vr --jobs x64,aa64 --x64 "$FX/verify-x64-pooled-over.xml" --aa64 "$FX/verify-aa64-pooled.xml" | grep -E '^x64|^rc=')
check "...OVER budget: the failed ratchet's row quotes its FAIL line" "$out" \
"x64      1        0s FAILED: unit.ratchet -- FAIL: unit budget: 120.0 s of pooled guest time across 2 binaries is over the 110 s budget
rc=1"
out=$(vr --jobs x64,aa64 --x64 "$FX/verify-x64-pooled-partial.xml" --aa64 "$FX/verify-aa64-pooled.xml" | grep -E '^x64|^rc=|GREEN|FAILED$')
check "...a full pooled run whose ratchet judged no whole run is a FAIL, not '2 of 0 --apps'" "$out" \
"x64      1        0s FAILED: the ratchet did not judge a whole run -- PARTIAL: 1 of 2 unit binaries left a count this run (the others did not run, or failed before reporting); the ratchet judges only a whole run
SOMETHING FAILED
rc=1"
# The unit-mp pass rides on the x64 row: green, a note after the unit detail;
# red, the row fails naming it -- a test the row cannot see cannot fail it.
out=$(vr --jobs x64,aa64 --x64 "$FX/verify-x64-pooled-mp.xml" --aa64 "$FX/verify-aa64-pooled.xml" | grep -E '^x64|^cross-arch|^rc=')
check "the unit-mp pass, green: its binaries and its balance on the x64 row" "$out" \
"x64      0        0s unit ratchet: 10 assertions across 2 binaries (baseline 10; 0 red); unit budget: 61.2 s of pooled guest time across 2 binaries (budget 110 s); unit-mp: 2 binaries passed on 4 vCPUs (2 of 2 binaries count the same on one vCPU and four)
cross-arch: both 10  OK
rc=0"
out=$(vr --jobs x64,aa64 --x64 "$FX/verify-x64-pooled-mp-failed.xml" --aa64 "$FX/verify-aa64-pooled.xml" | grep -E '^x64|^rc=')
check "...a unit-mp binary RED: the row fails and names it" "$out" \
"x64      1        0s FAILED: unit-mp: AxlTestTask
rc=1"
out=$(vr --jobs x64,aa64 --x64 "$FX/verify-x64-pooled-mp-unbalanced.xml" --aa64 "$FX/verify-aa64-pooled.xml" | grep -E '^x64|^rc=')
check "...the counts diverging between one vCPU and four: the balance fails the row" "$out" \
"x64      1        0s FAILED: unit-mp: balance
rc=1"
out=$(vr --jobs x64 --x64 "$FX/verify-x64-mp-uncompared.xml" | grep -E '^x64|^rc=')
check "...beside a one-boot run: passed, the balance NOT judged, and said" "$out" \
"x64      0        0s 14824 passed, 0 failed, 12 group(s) SKIPPED (84 assertions) (X64) in 105.504s; unit-mp: 2 binaries passed on 4 vCPUs (count balance not judged (SKIP: no binary had a one-vCPU count to compare with this run))
rc=0"
out=$(vr --jobs x64,aa64 --apps AxlTestB --x64 "$FX/verify-x64-apps.xml" --aa64 "$FX/verify-aa64-apps-diverged.xml" | grep -E '^cross-arch|^rc=')
check "--apps: a per-binary divergence names the binary" "$out" \
"cross-arch: MISMATCH x64=5 aa64=4 (AxlTestB: x64 5, aa64 4)
rc=1"
out=$(vr --jobs x64 --apps AxlTestB --x64 "$FX/verify-x64-apps-none.xml" | grep -E '^x64|^rc=')
check "--apps: fewer binaries ran than were named is a FAIL, not \"0 passed\" green" "$out" \
"x64      1        0s FAILED: 0 of 1 --apps unit binaries ran (not registered in the tree: AxlTestB)
rc=1"
echo "qloop-verdict: UNJUDGED (probe: 4 gaps) -- no 'LOOP-TIMING: judged' line; the box was not quiet; the guest's QEMU waited 5 ms for a CPU" > "$V"
out=$(vr --jobs qloop --qloop "$FX/verify-qloop-unjudged.xml" --qloop-verdict "$V")
check "a skipped gate.qloop is UNJUDGED -- not green, exit 3 -- with its verdict" "$out" \
"JOB      RC     TIME DETAIL
qloop    UNJ      0s UNJUDGED (probe: 4 gaps) -- no 'LOOP-TIMING: judged' line; the box was not quiet; the guest's QEMU waited 5 ms for a CPU
cross-arch: not compared (both arches were not run)
logs: /logs/here
NOT GREEN: UNJUDGED -- qloop: UNJUDGED (probe: 4 gaps) -- no 'LOOP-TIMING: judged' line; the box was not quiet; the guest's QEMU waited 5 ms for a CPU. Re-run --only=qloop on a quiet box.
rc=3"
out=$(vr --jobs qloop --qloop "$FX/verify-qloop-unjudged.xml" | grep -E '^qloop|^rc=')
check "...but a skip with NO fresh verdict is a FAIL: it did not judge, and nothing says why" "$out" \
"qloop    1        0s FAILED: gate.qloop was skipped and left no verdict
rc=1"
# ctest's OWN status is a cross-check: a fixture the table never shows (the
# temp base's cleanup) can fail with every row green. The runner checks it;
# verify must too. A run whose status was never collected is not a pass.
out=$(vr --jobs x64,aa64 --x64 "$FX/verify-x64.xml" --aa64 "$FX/verify-aa64.xml" \
         --ctest-rc x64=8 --ctest-rc aa64=0 | grep -E '^ctest|^logs|FAILED$|GREEN|^rc=')
check "every row green but a ctest exited non-zero: FAILED, the run named" "$out" \
"ctest: the x64 run exited 8 although every row above passed -- a test or fixture outside the table failed (see x64-ctest.txt in the logs)
logs: /logs/here
SOMETHING FAILED
rc=1"
out=$(vr --jobs x64,aa64 --x64 "$FX/verify-x64.xml" --aa64 "$FX/verify-aa64.xml" \
         --ctest-rc x64=0 --ctest-rc 'aa64=?' | grep -E '^ctest|FAILED$|GREEN|^rc=')
check "a run whose ctest status was never collected is a FAIL" "$out" \
"ctest: the aa64 run left no exit status -- it was not waited for
SOMETHING FAILED
rc=1"
out=$(vr --jobs x64,aa64 --x64 "$FX/verify-x64.xml" --aa64 "$FX/verify-aa64.xml" \
         --ctest-rc x64=0 --ctest-rc aa64=0 | grep -E '^ctest|GREEN|^rc=')
check "control: zero statuses and green rows are ALL GREEN" "$out" \
"ALL GREEN (partial run -- NOT RUN: lint gates imggates qloop docs)
rc=0"
echo "qloop-verdict: FAILED: 1 passed, 1 failed (X64) in 3s; the guest's QEMU waited 6 ms for a CPU" > "$V"
out=$(vr --jobs qloop --qloop "$FX/verify-qloop-failed.xml" --qloop-verdict "$V" | grep -E '^qloop|^rc=|FAILED$')
check "a failed gate.qloop is a FAIL row carrying its verdict" "$out" \
"qloop    1        0s FAILED: 1 passed, 1 failed (X64) in 3s; the guest's QEMU waited 6 ms for a CPU
SOMETHING FAILED
rc=1"
out=$(vr --jobs gates --x64 "$FX/verify-x64.xml" | grep -E '^ALL GREEN')
check "a partial run names what it did NOT run" "$out" \
"ALL GREEN (partial run -- NOT RUN: x64 aa64 lint imggates qloop docs)"

echo "=== verify: a setup fixture that failed is the cause, not 'FAILED: <every name>' ==="
# Observed 2026-11-14: a stale stage failed integration.prep, and the table read
# `FAILED: unit.AxlTestMem unit.AxlTestString ...` (all 50, 0 s) per arch, every
# image gate FAILED, and `cross-arch: MISMATCH x64=? aa64=?` -- the cause was
# only in the ctest log. The rows that were never run say WHY, quoting the
# fixture's first `***` line; the cross-arch line says it could not compare.
out=$(vr --jobs x64,aa64,lint,gates,imggates,docs \
         --x64 "$FX/verify-x64-prep-failed.xml" --aa64 "$FX/verify-aa64-prep-failed.xml" \
         --ctest-rc x64=8 --ctest-rc aa64=8)
check "a failed prep: each job it blocked reads NOT RUN with the prep's cause; what ran is judged as before" "$out" \
"JOB      RC     TIME DETAIL
x64      1        0s NOT RUN: prep failed -- STAGED SDK IS STALE — run: ./scripts/install.sh --arch all --cpp (3 tests not run)
aa64     1        0s NOT RUN: prep failed -- STAGED SDK IS STALE — run: ./scripts/install.sh --arch all --cpp (3 tests not run)
lint     0        0s lint: clean (clang-tidy over the x64-lint preset)
gates    0        0s 1 gate(s) clean
imggates 1        0s NOT RUN: prep failed -- STAGED SDK IS STALE — run: ./scripts/install.sh --arch all --cpp (2 tests not run)
docs     0        0s 0 warnings/errors
cross-arch: not compared -- prep failed on x64 and aa64, so no unit test ran
logs: /logs/here
SOMETHING FAILED
rc=1"
out=$(vr --jobs x64 --x64 "$FX/verify-x64-prep-failed-mp.xml" | grep -E '^x64|^rc=')
check "...the unit-mp pass behind the same prep: counted with the units it was withheld with" "$out" \
"x64      1        0s NOT RUN: prep failed -- STAGED SDK IS STALE — run: ./scripts/install.sh --arch all --cpp (5 tests not run)
rc=1"
out=$(vr --jobs x64,aa64 --x64 "$FX/verify-x64-oneboot-prep-failed.xml" \
         --aa64 "$FX/verify-aa64-oneboot-prep-failed.xml" | grep -E '^x64|^aa64|^cross-arch|^rc=')
check "...ANY cause: the one-boot run behind a failed build, and a prep with no *** line (its last line)" "$out" \
"x64      1        0s NOT RUN: prep failed -- pre-build FAILED — see /logs/_prebuild.log (1 test not run)
aa64     1        0s NOT RUN: prep failed -- suite-prep.sh: line 9: syntax error (1 test not run)
cross-arch: not compared -- prep failed on x64 and aa64, so no unit test ran
rc=1"
out=$(vr --jobs x64,aa64 --x64 "$FX/verify-x64-prep-failed.xml" --aa64 "$FX/verify-aa64.xml" | grep -E '^cross-arch|^rc=')
check "...ONE arch blocked: the cross-arch line names that one" "$out" \
"cross-arch: not compared -- prep failed on x64, so no unit test ran
rc=1"
# A job over both trees: withheld in one, a gate that RAN and FAILED in the
# other -- the failure must not hide behind the NOT RUN cause.
out=$(vr --jobs imggates --x64 "$FX/verify-x64-prep-failed.xml" --aa64 "$FX/verify-aa64-imggate-failed.xml" | grep -E '^imggates|^rc=')
check "...one tree withheld, the other's gate FAILED: both named, the failure with its tree" "$out" \
"imggates 1        0s NOT RUN: prep failed -- STAGED SDK IS STALE — run: ./scripts/install.sh --arch all --cpp (1 test not run); also FAILED: aa64:check-img
rc=1"
out=$(vr --jobs imggates --x64 "$FX/verify-x64-prep-failed.xml" --aa64 "$FX/verify-aa64-prep-failed-build.xml" | grep -E '^imggates|^rc=')
check "...both trees withheld for DIFFERENT causes: each named, aa64's marked as aa64's" "$out" \
"imggates 1        0s NOT RUN: prep failed -- STAGED SDK IS STALE — run: ./scripts/install.sh --arch all --cpp; aa64:prep failed -- pre-build FAILED — see /logs/_prebuild.log (2 tests not run)
rc=1"
out=$(vr --jobs qloop --qloop "$FX/verify-qloop-pool-failed.xml" --qloop-verdict "$V" | grep -E '^qloop|^rc=')
check "...not only the prep: a failed pool check names itself as the quiet slot's cause" "$out" \
"qloop    1        0s NOT RUN: integration.pool failed -- pool: unavailable (axlpool: no pool service) -- AXL_IT_POOL=1 asked for one (1 test not run)
rc=1"

echo "=== refusals ==="
o=$(python3 "$R" verify --jobs make --x64 "$FX/verify-x64.xml" 2>&1); rc=$?
check "an unknown job (make, before 5.0.0's rename) is exit 2, not a green partial run" "$rc $o" \
    "2 ctest-report: unknown job(s) make (known: x64 aa64 lint gates imggates qloop docs tests)"
python3 "$R" runner --junit "$WORK/no-such.xml" --arch X64 > "$WORK/o" 2>&1; rc=$?
check "an unreadable JUnit file is exit 2, named" "$rc $(grep -c 'cannot read' "$WORK/o")" "2 1"
printf '<testsuite name="(empty)" tests="0"></testsuite>\n' > "$WORK/empty.xml"
python3 "$R" runner --junit "$WORK/empty.xml" --arch X64 > "$WORK/o" 2>&1; rc=$?
check "a run with no integration test in it is exit 2, not a clean 0 passed" \
    "$rc $(grep -c 'no integration test' "$WORK/o")" "2 1"

echo ""
echo "ctest-report: $PASS passed, $FAIL failed"
[[ $FAIL -eq 0 ]]
