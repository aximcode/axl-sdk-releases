#!/bin/bash
# unit-mp-balance.sh -- the unit-mp pass's COUNT check.
#
# The unit-mp pass (unit-mp.<App>, cmake/AxlIntegrationTests.cmake.in) runs
# the MP-sensitive unit binaries (test-axl.sh TEST_APPS_MP) a second time, on
# the four-vCPU `unit_smp4` guest. Each binary runs the SAME assertions on one
# vCPU and on four -- every count-dependent one states the answer for both --
# so its assertion count (passes + declared skips) must be the same on each.
# A count that differs is the drift the SKIP-balancing rule exists for: an
# assertion added on one branch only, which the one-vCPU ratchet cannot see
# because it never runs the other. This is the unit.counts-style cleanup of
# the unit-mp.counts fixture: it reads each unit-mp.<App>'s TEST_COUNT_FILE
# and compares it with the same binary's one-vCPU count from this run
# (unit.<App>'s, which unit.ratchet consumes AFTER this: the registration
# makes this test require unit.counts and depend on those unit.<App> tests).
#
# - The unit-mp counts are CONSUMED once read (as unit-ratchet.sh's are); the
#   one-vCPU counts are only read -- unit.ratchet owns them.
# - A count that differs FAILS, whatever else did not run.
# - A unit-mp binary with no count did not run or failed before reporting,
#   and one RED on either guest has a count short by its failures (its own
#   test is red either way): not compared; with no mismatch elsewhere, 77.
# - A binary whose one-vCPU count this run did not produce (a unit.one-boot
#   run, `ctest -R unit-mp`) is not compared, and said; none compared is 77.
# - A count either side cannot read is a FAILURE, named.
#
# Usage: lib/unit-mp-balance.sh MP_COUNTS_DIR UNIT_COUNTS_DIR APP...
set -uo pipefail

usage="usage: unit-mp-balance.sh MP_COUNTS_DIR UNIT_COUNTS_DIR APP..."
mpdir="${1:?$usage}"
unitdir="${2:?$usage}"
shift 2
(( $# > 0 )) || { echo "unit-mp-balance.sh: no unit binaries named" >&2; exit 2; }

# count_of FILE -> "<count> green|red" from its first line.
count_of() {
    local line
    line=$(head -1 "$1" 2>/dev/null) || return 1
    [[ "$line" =~ ^([0-9]+)\ (green|red)( |$) ]] || return 1
    echo "${BASH_REMATCH[1]} ${BASH_REMATCH[2]}"
}

missing=() uncompared=() bad=() red=()
compared=0
for app in "$@"; do
    f="$mpdir/$app"
    if [[ ! -f "$f" ]]; then
        missing+=("$app")
        continue
    fi
    mp=$(count_of "$f") || { echo "FAIL: unit-mp.$app wrote no count it could read ('$(head -1 "$f")')"; exit 1; }
    rm -f "$f"   # consumed
    u="$unitdir/$app"
    if [[ ! -f "$u" ]]; then
        uncompared+=("$app")
        continue
    fi
    one=$(count_of "$u") || { echo "FAIL: unit.$app wrote no count it could read ('$(head -1 "$u")')"; exit 1; }
    # A RED run's count is passes + declared skips: its failures are in
    # neither, so it is short by them and says nothing about balance. That
    # binary's own test is red already.
    if [[ "$mp" == *red || "$one" == *red ]]; then
        red+=("$app")
        continue
    fi
    mp=${mp%% *} one=${one%% *}
    compared=$((compared + 1))
    if [[ "$mp" == "$one" ]]; then
        printf '  %-24s %s assertions on one vCPU and on four\n' "$app" "$one"
    else
        printf '  %-24s %s on one vCPU, %s on four\n' "$app" "$one" "$mp"
        bad+=("$app")
    fi
done

# A mismatch first: a count that differs is a failure whatever else did not
# run -- a missing count elsewhere must not turn it into a SKIP.
(( ${#uncompared[@]} > 0 )) && echo "not compared (no one-vCPU count this run): ${uncompared[*]}"
(( ${#red[@]} > 0 )) && echo "not compared (red on one vCPU or four, so its count is short by its failures): ${red[*]}"
if (( ${#bad[@]} > 0 )); then
    (( ${#missing[@]} > 0 )) && echo "no unit-mp count from ${missing[*]} (did not run, or failed before reporting)"
    echo "FAIL: ${bad[*]}: the assertion count differs between one vCPU and four -- an MP-dependent" \
         "assertion on one branch only (state both answers in ONE assertion, or balance with test_skip_n)"
    exit 1
fi
if (( ${#missing[@]} > 0 || ${#red[@]} > 0 )); then
    echo "PARTIAL: ${missing[*]:+no unit-mp count from ${missing[*]} (did not run, or failed before reporting); }${red[*]:+red: ${red[*]}; }the others agree"
    exit 77
fi
if (( compared == 0 )); then
    echo "SKIP: no binary had a one-vCPU count to compare with this run"
    exit 77
fi
echo "unit-mp balance: $compared of $# binaries count the same on one vCPU and four"
exit 0
