#!/bin/bash
# test-meta: arch=none needs= est=1 local-only=0
# test-pkg-outage-verdict.sh -- when is a consumer-install arm's package
# failure UNJUDGED (the mirror did not answer) rather than a FAIL?
#
# test-consumer-install.sh exits 77 with an `UNJUDGED:` line only when
# pkg_outage_unjudged says so, so this pins the rule on every shape of log an
# arm can leave: the wall clock firing with nothing failed before it is the
# ONLY unjudged case; an exit status, a kill, an AXL check that failed before
# the install, a missing marker and a missing log all stay FAIL.
#
# Usage: ./test/integration/test-pkg-outage-verdict.sh

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=/dev/null
source "$SCRIPT_DIR/common-test.sh"
# shellcheck source=/dev/null
source "$SCRIPT_DIR/lib/pkg-outage.sh"
set +e
set -uo pipefail

TMP="$(mktemp -d -t axl-pkg-outage.XXXXXXXX)"; axl_trap_exit 'rm -rf "$TMP"'

# verdict <label> <want: 0 unjudged | 1 fail> <log text>
verdict() {
    local f="$TMP/$((++_n)).log"
    printf '%s\n' "$3" > "$f"
    pkg_outage_unjudged "$f"
    local got=$?
    if [[ "$got" -eq "$2" ]]; then test_host_pass "$1"
    else test_host_fail "$1: pkg_outage_unjudged exited $got, want $2"; fi
}
_n=0

MARK_TIMEOUT='AXL-PKG-FAIL: dnf install curl xz failed (timed out after 60s)
  likely cause: the package mirror or the network, not AXL (mirrors: https://mirrors.fedoraproject.org)'

echo "=== pkg outage verdict ==="

verdict "a timed-out install with nothing failed before it is UNJUDGED" 0 \
"$MARK_TIMEOUT"
verdict "an earlier PASS does not change that" 0 \
"  PASS axl --version: 5.1.0
AXL-PKG-FAIL: apt-get install python3 failed (timed out after 60s)"
verdict "a package manager that EXITED with an error is a FAIL" 1 \
'AXL-PKG-FAIL: dnf install curl xz failed (exit 1)'
verdict "one killed by something else (exit 137 inside the wall) is a FAIL" 1 \
'AXL-PKG-FAIL: apt-get update failed (killed, exit 137)'
verdict "an AXL check that failed BEFORE the timed-out install is a FAIL" 1 \
"  FAIL axl-cc could not compile hello.c
AXL-PKG-FAIL: apt-get install python3 failed (timed out after 60s)"
verdict "a want() mismatch before it is a FAIL" 1 \
"  FAIL axl --version: got \"x\", want \"5.1.0\"
AXL-PKG-FAIL: apt-get install python3 failed (timed out after 60s)"
verdict "an unindented FAIL: before it is a FAIL" 1 \
"FAIL: install.sh exited 1
AXL-PKG-FAIL: apt-get install python3 failed (timed out after 60s)"
verdict "a PRECONDITION-FAIL before it is a FAIL" 1 \
"PRECONDITION-FAIL: gcc already present
$MARK_TIMEOUT"
verdict "a failure AFTER the marker does not undo it (the arm exited there)" 0 \
"$MARK_TIMEOUT
  FAIL something the arm printed on its way out"
verdict "only the FIRST marker counts: exit first, timeout second, is a FAIL" 1 \
"AXL-PKG-FAIL: apt-get update failed (exit 100)
AXL-PKG-FAIL: apt-get install curl failed (timed out after 60s)"
verdict "a log with no marker is a FAIL" 1 \
"  FAIL axl-cc could not compile hello.c"
verdict "an indented marker (the display copy, not the raw log) is not one" 1 \
"    AXL-PKG-FAIL: dnf install curl xz failed (timed out after 60s)"

if pkg_outage_unjudged "$TMP/no-such.log" 2>/dev/null; then
    test_host_fail "a log that cannot be read reads UNJUDGED"
else
    test_host_pass "a log that cannot be read is a FAIL, not UNJUDGED"
fi

test_host_summary "pkg-outage-verdict"
