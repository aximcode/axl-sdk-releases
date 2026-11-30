#!/bin/bash
# test-meta: arch=none needs= est=2 local-only=0
# test-trap-helper-staging.sh -- what happens when scripts/axl-trap.sh is NOT
# beside a script that needs it. Every copy site stages it (HOST_TOOL_FILES,
# the fixture copies, the host-tools tarball); this pins the failure when one
# does not, so a missing copy is a loud error and never a script running on
# with no EXIT trap:
#   - axl-common.sh refuses to load, and keeps refusing: its source guard is
#     cleared, so a second `source` does not take the guard for a library
#     that is there;
#   - install-toolchain.sh stops at that refusal, naming the file, instead of
#     ignoring source's status and failing later on an undefined function.
# (ci-cmake.sh's lone copy is test-ci-cmake.sh's.)
#
# Host-only. Usage: ./test/integration/test-trap-helper-staging.sh

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"

PASS=0
FAIL=0
check() {   # check NAME GOT WANT
    if [[ "$2" == "$3" ]]; then
        echo "  PASS: $1"; PASS=$((PASS + 1))
    else
        echo "  FAIL: $1"; echo "    got:  $2"; echo "    want: $3"; FAIL=$((FAIL + 1))
    fi
}

WORK="$(mktemp -d -t axl-trapstage.XXXXXXXX)"
axl_trap_exit 'rm -rf "$WORK"'

echo "=== axl-common.sh without axl-trap.sh ==="
mkdir -p "$WORK/common"
cp "$PROJECT_DIR/scripts/axl-common.sh" "$WORK/common/"
msg="ERROR: axl-common.sh: cannot source axl-trap.sh beside it ($WORK/common)"
# One shell, two sources: the second must refuse as the first did.
out="$(bash -c '
    source "$1/axl-common.sh" 2>/dev/null; a=$?
    source "$1/axl-common.sh" 2>/dev/null; b=$?
    printf "%s %s %s" "$a" "$b" "$(type -t axl_trap_exit || echo none)"' _ "$WORK/common")"
check "it refuses twice in one shell, and defines no trap helper" "$out" "1 1 none"
out="$(bash -c 'source "$1/axl-common.sh" 2>&1 >/dev/null' _ "$WORK/common")"
check "...saying which file and where" \
    "$(grep -v ': No such file or directory$' <<< "$out")" "$msg"

echo "=== install-toolchain.sh beside that axl-common.sh ==="
mkdir -p "$WORK/it"
cp "$PROJECT_DIR/scripts/install-toolchain.sh" "$PROJECT_DIR/scripts/axl-common.sh" "$WORK/it/"
out="$("$WORK/it/install-toolchain.sh" --version 2>&1)"; rc=$?
check "it stops at the refusal, exit 1, naming the file it could not load" \
    "$rc|$(grep -v ': No such file or directory$' <<< "$out")" \
    "1|ERROR: axl-common.sh: cannot source axl-trap.sh beside it ($WORK/it)
ERROR: $WORK/it/axl-common.sh failed to load (see above)"
cp "$PROJECT_DIR/scripts/axl-trap.sh" "$WORK/it/"
out="$("$WORK/it/install-toolchain.sh" --version 2>&1)"; rc=$?
check "control: with axl-trap.sh beside it, --version answers" \
    "$rc|$(sed 's/ [^ ]*$/ V/' <<< "$out")" "0|axl-install-toolchain V"

echo ""
echo "trap-helper-staging: $PASS passed, $FAIL failed"
[[ $FAIL -eq 0 ]]
