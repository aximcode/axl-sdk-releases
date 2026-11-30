#!/bin/bash
# test-meta: arch=none needs=python3 est=3 local-only=0
# test-poolclient.sh -- the pool client library (test/pool/poolclient), on the
# host: what axl-sdk keeps of the retired Python pool and still runs itself.
#
#   test/pool/classes-cases.py  the classes file (test/pool/classes.toml) and
#                               its loader: resolution, inheritance, per-arch
#                               arguments and every refusal, messages whole
#   test/pool/mark-cases.py     the guest-used mark helpers axltest takes
#                               aside around a restore
#
# (The registration's `code` and `resource-spec` queries are
# test-pool-resource-spec.sh's and test-pool-default-socket.sh's.) Boots
# nothing.
#
# Usage: ./test/integration/test-poolclient.sh

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
export TEST_SKIP_RATCHET=1

rc=0
# run CASES SUMMARY -- the cases script, its output shown; its summary line
# must be there (no summary is a crash, never silence) and its exit 0.
run() {
    local out st
    out=$(python3 -I "$1" 2>&1); st=$?
    printf '%s\n' "$out"
    if [[ $st -ne 0 ]] || ! grep -qE "^$2: [0-9]+ passed, 0 failed\$" <<< "$out"; then
        echo "  FAIL: $(basename "$1") (exit $st)"
        rc=1
    fi
}
echo "=== poolclient: the classes file ==="
run "$PROJECT_DIR/test/pool/classes-cases.py" classes-cases
echo "=== poolclient: the guest-used mark ==="
run "$PROJECT_DIR/test/pool/mark-cases.py" mark-cases
exit "$rc"
