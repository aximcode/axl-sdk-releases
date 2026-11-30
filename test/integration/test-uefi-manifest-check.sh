#!/bin/bash
# test-meta: arch=none needs= est=4 local-only=0
# test-uefi-manifest-check.sh -- can gate.check-uefi-manifest SEE a UEFI type
# the manifest does not cover, and does it run on a checkout with no spec?
#
# The manifest coverage check (generate-uefi-headers.py --check) ran only from
# scripts/build.sh, which nothing has called since the CMake port: the check
# was silently off while CLAUDE.md said the build ran it. It is now a CTest
# gate, and this pins what that gate depends on:
#
#   - a type used in source and absent from the manifest exits 1 and is named;
#   - a covered type exits 0 with the OK line;
#   - neither needs the spec HTML, which is not in git (deps/ is ignored), so
#     a CI checkout -- where the gate runs -- has none;
#   - a scan path that does not exist, or holds no .c/.h, is exit 2, named --
#     it used to be skipped, so a renamed directory read as "all covered".
#
# Usage: ./test/integration/test-uefi-manifest-check.sh

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=/dev/null
source "$SCRIPT_DIR/common-test.sh"
set +e
set -uo pipefail

GEN="$PROJECT_DIR/scripts/generate-uefi-headers.py"
TMP="$(mktemp -d -t axl-uefi-manifest.XXXXXXXX)"; axl_trap_exit 'rm -rf "$TMP"'

mkdir -p "$TMP/src"
cat > "$TMP/manifest.json5" <<'EOF'
{
  "console.h": [
    { "name": "EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL", "kind": "struct" },
  ],
}
EOF
: > "$TMP/extra.h"

# check <label> <want-exit> <want-output> [scan-path] -- runs --check over
# $TMP/src (or scan-path) with a spec directory that does not exist, from a
# directory with no deps/ at all.
check() {
    local out rc
    out=$(cd "$TMP" && python3 "$GEN" --check "${4:-$TMP/src}" \
        --manifest "$TMP/manifest.json5" --extra-header "$TMP/extra.h" \
        --input "$TMP/no-such-spec" 2>&1)
    rc=$?
    if [[ "$rc" -eq "$2" && "$out" == "$3" ]]; then
        test_host_pass "$1"
    else
        test_host_fail "$1: exit $rc, want $2; output:
$out
want:
$3"
    fi
}

echo "=== uefi manifest check ==="

printf 'EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *o;\n' > "$TMP/src/ok.c"
check "a covered type passes, with no spec present" 0 \
"OK: all UEFI types in $TMP/src are covered by $TMP/manifest.json5"

printf 'EFI_FROB_PROTOCOL *f;\n' > "$TMP/src/miss.c"
check "an uncovered type fails and is named, with no spec present" 1 \
"MISSING from $TMP/manifest.json5:

  EFI_FROB_PROTOCOL                             used in $TMP/src/miss.c

1 UEFI types used in source but not in manifest.
Add them to $TMP/manifest.json5 to generate their definitions."

check "a scan path that does not exist is an error, not an empty clean scan" 2 \
"generate-uefi-headers: --check $TMP/gone: no such file or directory -- a missing scan path would read as covered" \
"$TMP/gone"

mkdir -p "$TMP/empty"; printf 'not C\n' > "$TMP/empty/notes.txt"
check "a scan path with no .c/.h is an error" 2 \
"generate-uefi-headers: --check $TMP/empty: no .c or .h files -- nothing would be checked" \
"$TMP/empty"

test_host_summary "uefi-manifest-check"
