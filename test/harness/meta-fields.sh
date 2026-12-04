#!/bin/bash
# meta-fields.sh DISCOVER FIELDS FILE... -- discover.sh's own answer for
# every FILE x FIELD, for harness/test_meta.py's parity test of
# axltest/meta.py.
#
# DISCOVER is the discover.sh to source (the test passes the tree's own),
# FIELDS a comma list of test-meta field names. Prints, file-major, one line
# per field -- test_meta_field's answer, default included -- then one line of
# test_meta_guest_none_reason. A value never holds a newline: the parser reads
# the file a line at a time.
set -uo pipefail

if [[ $# -lt 2 ]]; then
    echo "usage: meta-fields.sh DISCOVER FIELDS FILE..." >&2
    exit 2
fi
# shellcheck source=../integration/lib/discover.sh
source "$1" || { echo "meta-fields.sh: cannot source $1" >&2; exit 2; }
IFS=',' read -r -a fields <<< "$2"
shift 2

for f in "$@"; do
    for k in "${fields[@]}"; do
        test_meta_field "$f" "$k"
    done
    reason=$(test_meta_guest_none_reason "$f") || reason=""
    printf '%s\n' "$reason"
done
