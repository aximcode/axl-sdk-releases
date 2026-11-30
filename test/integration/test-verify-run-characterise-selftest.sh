#!/bin/bash
# test-verify-run-characterise-selftest.sh -- CHARACTERISATION of
# scripts/verify.sh's RUN PHASE, which no other test drives past
# --print-ctest: the two trees at once and the quiet slot after them, the
# summary lines, the report's argv and exit, the logs kept or removed,
# interrupts, a busy tree and a configure that fails. Host-only: a stub
# checkout (lib/verify-stub.sh) runs the REAL verify.sh against a stub ctest
# that records what it was handed and does what its ctl/ knobs say.
#
# WHAT IT IS FOR: the same as test-verify-characterise-selftest.sh (its
# header): docs/AXL-Test-Runner-Inventory-verify.md §8's unpinned items,
# pinned EXACTLY as verify.sh behaves today, so the Python port is held to
# them. Each item is headed with its inventory number (§8 #N).
#
# TIMING. A few cases are about time itself -- the two trees overlapping, the
# quiet slot starting a second after both, the 5 s search for a ctest, the 10 s
# kill grace -- and assert ORDER or a floor with slack, never a tight figure.
#
# (No selftest-schedule line: it runs in parallel with the other self-tests.
# It reads no build/ tree; its processes, trees and owner records are all
# under its own mktemp directory.)
#
# VC_ONLY=<section,...> runs only those sections (for a quick sabotage loop).
#
# Usage: ./test/integration/test-verify-run-characterise-selftest.sh
source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$SCRIPT_DIR/../.." && pwd)"
source "$REPO/test/integration/lib/ctest-session.sh"
while IFS= read -r _v; do unset "$_v"; done < <(cts_inherited)
unset CI AXL_VERIFY_POOL AXL_VERIFY_POOL_AGENT AXL_VERIFY_UNIT_BUDGET AXL_VERIFY_KEEP \
      AXL_VERIFY_PRINT_FAILURES TEST_TIMEOUT_SCALE
source "$REPO/test/integration/lib/verify-stub.sh"

W="$(mktemp -d -t axl-verify-runchar.XXXXXXXX)"
W="$(cd "$W" && pwd -P)"
# Every process a case started (a fake guest, a stub ctest that outlived a
# defect) is listed in $W/pids and killed on the way out.
_cleanup() {
    local p
    if [[ -f "$W/pids" ]]; then
        while IFS= read -r p; do kill -KILL "$p" 2>/dev/null; done < "$W/pids"
    fi
    axl_rm_tree "$W"
}
axl_trap_exit _cleanup
trap 'exit 130' INT
trap 'exit 143' TERM

PASS=0
FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
bad()  { echo "  FAIL: $1"; FAIL=$((FAIL + 1)); }
check() {   # check NAME GOT WANT -- exact
    if [[ "$2" == "$3" ]]; then
        pass "$1"
    else
        bad "$1"
        diff <(printf '%s\n' "$3") <(printf '%s\n' "$2") | sed 's/^/      /'
    fi
}
section() {   # section NAME -> run it?
    [[ -z "${VC_ONLY:-}" || ",$VC_ONLY," == *",$1,"* ]] || return 1
    echo ""
    echo "--- $1"
}

N=0
fresh() {   # -> R (the stub checkout), T (its TMPDIR), O (output prefix)
    N=$((N + 1))
    R="$W/c$N/repo"; T="$W/c$N/tmp"; O="$W/c$N/o"
    vs_make_stub "$R" || { echo "cannot build the stub checkout" >&2; exit 1; }
}
run() { vs_run "$R" "$T" "$O" "$@"; }
out() { vs_norm "$R" "$T" "$O.out"; }
err() { vs_norm "$R" "$T" "$O.err"; }
tmp_left() { ls -A "$T"; }
argv() { vs_norm "$R" "$T" "$R/ctl/report.argv"; }
recf() {   # recf RUN KEY -> the value the stub ctest recorded
    sed -n "/^$2=/{s/^$2=//p;q}" "$R/ctl/$1.rec"
}
alive() { kill -0 "$1" 2>/dev/null && echo alive || echo gone; }
track() { echo "$1" >> "$W/pids"; }
# Wall times are whole SECONDS deltas: a 0.02 s run reads 0 or 1. Where the
# figure is not the point it is normalised; where it is, a case pins it.
walls() { sed -E 's/, [0-9]+s wall$/, Ns wall/'; }
# Wait (bounded) for FILE to hold a line starting KEY=.
wait_rec() {   # wait_rec FILE KEY SECONDS
    local i
    for ((i = 0; i < $3 * 20; i++)); do
        grep -q "^$2=" "$1" 2>/dev/null && return 0
        sleep 0.05
    done
    return 1
}
fge() { awk -v a="$1" -v b="$2" 'BEGIN { exit !(a >= b) }'; }   # float a >= b

echo "=== verify.sh characterisation: the run phase ==="

# ---------------------------------------------------------------------------
if section green; then
# §8 #1, #3, #6: the default run, every run green. The summary line's
# format ("<run>=<n> ... tests)", the run order x64 aa64 qloop), one exit
# line per run, the report's argv (no --apps, --known-apps 0, no verdict
# file), and a green run's logs removed. An inherited harness knob never
# reaches the ctest; TEST_TIMEOUT_SCALE does.
fresh
AXL_IT_Z=1 TEST_MAX_DURATION=9 TEST_TIMEOUT_SCALE=3 run
check "green: rc" "$VRC" 0
check "green: stdout" "$(out | walls)" \
"verify: running x64 aa64 qloop (x64=5 aa64=3 qloop=1 tests)
verify: x64 ctest exit 0, Ns wall
verify: aa64 ctest exit 0, Ns wall
verify: qloop ctest exit 0, Ns wall
stub report: the table"
check "green: the report's argv" "$(argv)" \
"verify
--jobs
x64,aa64,lint,gates,imggates,qloop,docs
--logs
@O@
--known-apps
0
--x64
@O@/x64.xml
--ctest-rc
x64=0
--aa64
@O@/aa64.xml
--ctest-rc
aa64=0
--qloop
@O@/qloop.xml
--ctest-rc
qloop=0"
check "green: the logs are removed" "$(tmp_left)" ""
check "green: x64 ctest's run settings" "$(recf x64 axlenv)" \
      "AXL_IT_LOGDIR AXL_IT_POOL AXL_PREP_TESTS AXL_UNIT_BUDGET_SCALE AXL_UNIT_TIMEOUT_SCALE TEST_TIMEOUT_SCALE"
check "green: qloop ctest's run settings" "$(recf qloop axlenv)" \
      "AXL_IT_LOGDIR AXL_IT_POOL AXL_PREP_TESTS TEST_TIMEOUT_SCALE"
# §8 #10: each ctest runs as `setsid --fork --wait` makes it -- a session
# leader whose parent is setsid -- and is found by its name, ctest.
check "green: ctest leads its own session under setsid" \
      "$(recf x64 sid)=$(recf x64 pid) $(recf x64 parent) $(recf x64 comm)" \
      "$(recf x64 pid)=$(recf x64 pid) setsid ctest"
check "green: no warning about finding a ctest" "$(err)" \
"verify: x64 units: one boot (no pool service (AXL_IT_POOL=auto))
verify: aa64 units: one boot (no pool service (AXL_IT_POOL=auto))"
fi

# ---------------------------------------------------------------------------
if section keep; then
# §8 #6: AXL_VERIFY_KEEP=1 keeps a green run's logs and names them, LAST.
fresh
AXL_VERIFY_KEEP=1 run --only=x64,aa64,qloop
OUTD="$(vs_out_dir "$T")"
check "keep: rc" "$VRC" 0
check "keep: the last line" "$(out | tail -1)" "logs: @O@ (kept: AXL_VERIFY_KEEP=1)"
check "keep: what the log directory holds" "$(ls -A "$OUTD" | LC_ALL=C sort | paste -sd' ')" \
      ".axl-run .qloop-start _prep-users.err aa64-ctest.txt aa64-listing.json aa64-selected.txt aa64.xml qloop-ctest.txt qloop-selected.txt qloop.xml x64-ctest.txt x64-listing.json x64-selected.txt x64.xml"
check "keep: the retention marker names this checkout" "$(sed -n 's/^tree=//p' "$OUTD/.axl-run")" \
      "$(cd "$R" && pwd -P)"
# AXL_VERIFY_KEEP is exactly 1: any other value removes them.
fresh
AXL_VERIFY_KEEP=yes run --only=x64
check "keep: AXL_VERIFY_KEEP=yes is not 1" "$VRC: $(tmp_left)" "0: "
fi

# ---------------------------------------------------------------------------
if section verdicts; then
# §8 #3, #4, #6: a failed run keeps its logs and prints no logs line of its
# own (the table does); the report's exit is verify's, but 2 -- a report it
# could not read -- reads 1, said; 3 (UNJUDGED) is kept and passed through.
fresh
echo 1 > "$R/ctl/x64.rc"; echo 1 > "$R/ctl/report.rc"
run --only=x64
check "failed: rc" "$VRC" 1
check "failed: stdout" "$(out | walls)" \
"verify: running x64 (x64=1 tests)
verify: x64 ctest exit 1, Ns wall
stub report: the table"
check "failed: the report is told x64's ctest status" "$(argv | sed -n '/^--ctest-rc$/{n;p}')" "x64=1"
check "failed: the logs are kept" "$(tmp_left | sed 's/^axl-verify\.......$/axl-verify.XXXXXX/')" "axl-verify.XXXXXX"
fresh
echo 2 > "$R/ctl/report.rc"
run --only=x64
check "report exit 2: rc 1" "$VRC" 1
check "report exit 2: said" "$(err)" \
"verify: x64 units: one boot (no pool service (AXL_IT_POOL=auto))
verify.sh: a run left no report it could read -- see @O@"
check "report exit 2: the logs are kept" "$(tmp_left | wc -l)" 1
fresh
echo 3 > "$R/ctl/report.rc"
run --only=x64
check "report exit 3: rc 3, kept" "$VRC $(tmp_left | wc -l)" "3 1"
check "report exit 3: nothing more said" "$(err)" \
      "verify: x64 units: one boot (no pool service (AXL_IT_POOL=auto))"
fi

# ---------------------------------------------------------------------------
if section printfail; then
# §8 #5: AXL_VERIFY_PRINT_FAILURES=1 on a non-zero rc prints every run's
# ctest output after the table, in run order, with a header -- and a run whose
# output file is gone gets the fallback line.
fresh
echo 1 > "$R/ctl/report.rc"; : > "$R/ctl/aa64.rmout"
AXL_VERIFY_PRINT_FAILURES=1 run --only=x64,aa64
check "print failures: rc" "$VRC" 1
check "print failures: stdout" "$(out | walls)" \
"verify: running x64 aa64 (x64=1 aa64=1 tests)
verify: x64 ctest exit 0, Ns wall
verify: aa64 ctest exit 0, Ns wall
stub report: the table
=== verify: the x64 run's ctest output (with each failing test's) ===
stub ctest output for x64
  the second line of x64's output
=== verify: the aa64 run's ctest output (with each failing test's) ===
(no output file: @O@/aa64-ctest.txt)"
# ...only when asked, and only on a failure.
fresh
echo 1 > "$R/ctl/report.rc"
run --only=x64
check "print failures: not asked" "$(out | tail -1)" "stub report: the table"
fresh
AXL_VERIFY_PRINT_FAILURES=1 run --only=x64
check "print failures: a green run prints none" "$VRC: $(out | tail -1)" "0: stub report: the table"
fi

# ---------------------------------------------------------------------------
if section concurrency; then
# §8 #2: x64 and aa64 start together; each wall is measured to ITS run's
# end (x64 3 s, aa64 1 s: a fixed-order wait would time aa64 to x64's end);
# the quiet slot starts only after BOTH, a second after .qloop-start.
fresh
echo 3 > "$R/ctl/x64.sleep"; echo 1 > "$R/ctl/aa64.sleep"
echo "qloop-verdict: judged" > "$R/ctl/qloop.verdict"
AXL_VERIFY_KEEP=1 run --only=x64,aa64,qloop
OUTD="$(vs_out_dir "$T")"
xs=$(recf x64 start); xe=$(recf x64 end); as=$(recf aa64 start); ae=$(recf aa64 end)
qs=$(recf qloop start); qm=$(stat -c '%.9Y' "$OUTD/.qloop-start")
check "concurrency: rc" "$VRC" 0
if fge "$xe" "$as" && fge "$ae" "$xs"; then pass "concurrency: x64 and aa64 overlap"
else bad "concurrency: x64 ($xs-$xe) and aa64 ($as-$ae) did not overlap"; fi
if fge "$qm" "$xe" && fge "$qm" "$ae"; then pass "concurrency: .qloop-start is touched after both trees end"
else bad "concurrency: .qloop-start ($qm) before an arch run ended (x64 $xe, aa64 $ae)"; fi
if fge "$qs" "$(awk -v a="$qm" 'BEGIN { printf "%.9f", a + 1 }')"; then
    pass "concurrency: qloop starts a second after .qloop-start"
else bad "concurrency: qloop started at $qs, under a second after .qloop-start ($qm)"; fi
_w() { sed -n "s/^verify: $1 ctest exit 0, \([0-9]*\)s wall$/\1/p" "$O.out"; }
case "$(_w x64)/$(_w aa64)" in
    3/1|4/1|3/2|4/2) pass "concurrency: each wall is its own run's ($(_w x64)s, $(_w aa64)s)" ;;
    *) bad "concurrency: walls x64=$(_w x64)s aa64=$(_w aa64)s, expected ~3 and ~1" ;;
esac
check "concurrency: a fresh verdict is passed, last" "$(argv | tail -2)" \
"--qloop-verdict
@R@/build/x64-debug/qloop-logs/qloop-verdict.txt"
# A verdict NOT newer than .qloop-start -- one written while the arch runs
# went, or one left from before -- is not this run's: not passed.
fresh
echo "qloop-verdict: stale" > "$R/ctl/x64.verdict"
run --only=x64,qloop
check "concurrency: an older verdict is not passed" "$VRC: $(argv | grep -c -- --qloop-verdict)" "0: 0"
# No qloop selected: there is no .qloop-start, and `-nt` a missing file is
# TRUE -- so any verdict file there is passed, though no quiet slot ran.
fresh
echo "qloop-verdict: judged" > "$R/ctl/x64.verdict"
run --only=x64
check "concurrency: no qloop run, yet a verdict file is passed" "$(argv | tail -2)" \
"--qloop-verdict
@R@/build/x64-debug/qloop-logs/qloop-verdict.txt"
fi

# ---------------------------------------------------------------------------
if section report-argv; then
# §8 #3, #15, #19: an --affected run's report argv: --known-apps the suite's
# count, --apps, and --expect-<arch> files holding the tests job's names; the
# ctest is handed AXL_PREP_TESTS NEWLINE-joined (the print shows spaces).
fresh
printf '%s\n' unit.AxlTestAlpha integration.test-foo integration.test-bar > "$R/ctl/sel-X64.out"
printf '%s\n' integration.test-foo > "$R/ctl/sel-AARCH64.out"
AXL_VERIFY_KEEP=1 run --only=x64,aa64,tests --affected
OUTD="$(vs_out_dir "$T")"
check "affected run: rc" "$VRC" 0
check "affected run: the report's argv" "$(argv)" \
"verify
--jobs
x64,aa64,tests
--logs
@O@
--known-apps
3
--apps
AxlTestAlpha
--x64
@O@/x64.xml
--ctest-rc
x64=0
--aa64
@O@/aa64.xml
--ctest-rc
aa64=0
--expect-x64
@O@/x64-expect.txt
--expect-aa64
@O@/aa64-expect.txt"
check "affected run: x64-expect.txt" "$(cat "$OUTD/x64-expect.txt")" \
"integration.test-foo
integration.test-bar"
check "affected run: aa64-expect.txt" "$(cat "$OUTD/aa64-expect.txt")" "integration.test-foo"
check "affected run: AXL_PREP_TESTS reaches ctest newline-joined" \
      "$(vs_norm "$R" "$T" <(recf x64 'env AXL_PREP_TESTS'))" \
      "\$'@R@/test/integration/test-foo.sh\\n@R@/test/integration/test-bar.sh'"
check "affected run: the summary counts each tree's selection" "$(out | sed -n 2p)" \
      "verify: running x64 aa64 (x64=5 aa64=3 tests)"
# --apps with a duplicate: passed to the report as given.
fresh
run --only=x64 --apps=AxlTestAlpha,AxlTestAlpha
check "--apps=A,A: the report is handed the duplicate" "$(argv | sed -n '6,10p')" \
"--known-apps
3
--apps
AxlTestAlpha,AxlTestAlpha
--x64"
fi

# ---------------------------------------------------------------------------
if section signals; then
# §8 #7, #11, #26: a signal during the runs takes them down and exits
# 130/143/129, saying so with the logs' path, logs kept. An OWNED run (the
# owner record names its ctest) whose base was readable (tmp-setup's
# command) has its escaped guest reaped, its base and its record removed.
sig_case() {   # sig_case SIG -> starts verify --only=x64, waits, signals it
    vs_spawn "$R" "$T" "$O" --only=x64
    track "$VPID"
    if ! wait_rec "$R/ctl/x64.rec" pid 20; then
        bad "$1: the stub ctest never started"; kill -KILL "$VPID" 2>/dev/null; return 1
    fi
    if [[ -f "$R/ctl/x64.guest" ]]; then
        for ((i = 0; i < 100; i++)); do [[ -s "$R/ctl/x64.guestpid" ]] && break; sleep 0.05; done
    fi
    sleep 0.2   # past cts_start's search for the ctest
    CT=$(recf x64 pid); track "$CT"
    GP=""; [[ -f "$R/ctl/x64.guestpid" ]] && { GP=$(cat "$R/ctl/x64.guestpid"); track "$GP"; }
    kill -"$1" "$VPID"
    wait "$VPID"; VRC=$?
}
for s in INT:130 TERM:143 HUP:129; do
    fresh
    echo 30 > "$R/ctl/x64.sleep"; : > "$R/ctl/x64.own"
    mkdir -p "$W/base$N"; echo "$W/base$N" > "$R/ctl/x64.guest"
    echo "$W/base$N" > "$R/ctl/base-x64-debug"
    sig_case "${s%%:*}" || continue
    check "SIG${s%%:*}: rc" "$VRC" "${s#*:}"
    check "SIG${s%%:*}: said, with the logs" "$(err | tail -1)" "verify.sh: interrupted (SIG${s%%:*}) -- logs: @O@"
    check "SIG${s%%:*}: the ctest, the guest, the base, the owner record" \
          "$(alive "$CT") $(alive "$GP") $([[ -d "$W/base$N" ]] && echo base || echo no-base) $([[ -f "$R/build/x64-debug/integration-logs/.run-owner" ]] && echo record || echo no-record)" \
          "gone gone no-base no-record"
    check "SIG${s%%:*}: the logs are kept" "$(tmp_left | wc -l)" 1
    check "SIG${s%%:*}: no summary, no report" "$(out)|$([[ -f "$R/ctl/report.argv" ]] && echo report)" \
          "verify: running x64 (x64=1 tests)|"
done
# §8 #11: a base it cannot read (no tmp-setup command) is FOREIGN: the record
# goes, but nothing is reaped and no base is removed -- it has no name.
fresh
echo 30 > "$R/ctl/x64.sleep"; : > "$R/ctl/x64.own"
mkdir -p "$W/base$N"; echo "$W/base$N" > "$R/ctl/x64.guest"
if sig_case TERM; then
    check "unreadable base: rc" "$VRC" 143
    check "unreadable base: the ctest, the guest, the base, the owner record" \
          "$(alive "$CT") $(alive "$GP") $([[ -d "$W/base$N" ]] && echo base || echo no-base) $([[ -f "$R/build/x64-debug/integration-logs/.run-owner" ]] && echo record || echo no-record)" \
          "gone alive base no-record"
fi
# ...and one the registration passes --foreign (the caller's own base) is
# reaped, but never removed.
fresh
echo 30 > "$R/ctl/x64.sleep"; : > "$R/ctl/x64.own"
mkdir -p "$W/base$N"; echo "$W/base$N" > "$R/ctl/x64.guest"
echo "$W/base$N" > "$R/ctl/base-x64-debug"; : > "$R/ctl/foreign-x64-debug"
if sig_case TERM; then
    check "a --foreign base: the ctest, the guest, the base, the owner record" \
          "$(alive "$CT") $(alive "$GP") $([[ -d "$W/base$N" ]] && echo base || echo no-base) $([[ -f "$R/build/x64-debug/integration-logs/.run-owner" ]] && echo record || echo no-record)" \
          "gone gone base no-record"
fi
# §8 #26: a run this script does NOT own (the record names another pid, a
# dead one, so the tree was not busy) is killed, but nothing of the tree's
# is touched.
fresh
echo 30 > "$R/ctl/x64.sleep"
mkdir -p "$W/base$N"; echo "$W/base$N" > "$R/ctl/x64.guest"
echo "$W/base$N" > "$R/ctl/base-x64-debug"
echo 2147483646 > "$R/build/x64-debug/integration-logs/.run-owner"
if sig_case TERM; then
    check "not owned: the ctest, the guest, the base, the owner record" \
          "$(alive "$CT") $(alive "$GP") $([[ -d "$W/base$N" ]] && echo base || echo no-base) $(cat "$R/build/x64-debug/integration-logs/.run-owner")" \
          "gone alive base 2147483646"
fi
# §8 #7: BEFORE the runs (here: the selector is still deciding) no handler is
# set: the default action ends verify (143) with no message -- but bash still
# runs the EXIT trap on the way, and no run has started, so the log directory
# goes.
fresh
echo 30 > "$R/ctl/sel.sleep"; printf '%s\n' unit.AxlTestAlpha > "$R/ctl/sel-X64.out"
vs_spawn "$R" "$T" "$O" --only=x64 --affected
track "$VPID"
for ((i = 0; i < 100; i++)); do [[ -s "$R/ctl/sel.pid" ]] && break; sleep 0.05; done
track "$(cat "$R/ctl/sel.pid")"
sleep 0.2
kill -TERM "$VPID"; wait "$VPID"; VRC=$?
kill -KILL "$(cat "$R/ctl/sel.pid")" 2>/dev/null
check "a TERM before the runs: rc" "$VRC" 143
check "a TERM before the runs: nothing said" "$(err)" ""
check "a TERM before the runs: the log directory is removed" "$(tmp_left)" ""
fi

# ---------------------------------------------------------------------------
if section grace; then
# §8 #10: a ctest that ignores TERM is KILLed after the 10 s grace
# (40 x 0.25 s): verify exits no sooner, and the ctest is gone.
fresh
echo 60 > "$R/ctl/x64.sleep"; : > "$R/ctl/x64.noterm"
vs_spawn "$R" "$T" "$O" --only=x64
track "$VPID"
if wait_rec "$R/ctl/x64.rec" pid 20; then
    CT=$(recf x64 pid); track "$CT"
    t0=$(date +%s.%N)
    kill -TERM "$VPID"; wait "$VPID"; VRC=$?
    t1=$(date +%s.%N)
    check "grace: rc" "$VRC" 143
    check "grace: the ctest is gone" "$(alive "$CT")" gone
    if fge "$(awk -v a="$t1" -v b="$t0" 'BEGIN { printf "%.3f", a - b }')" 9.5; then
        pass "grace: verify waited the grace out ($(awk -v a="$t1" -v b="$t0" 'BEGIN { printf "%.1f", a - b }') s)"
    else
        bad "grace: verify exited after $(awk -v a="$t1" -v b="$t0" 'BEGIN { printf "%.1f", a - b }') s, under the 10 s grace"
    fi
else
    bad "grace: the stub ctest never started"
fi
fi

# ---------------------------------------------------------------------------
if section discover; then
# §8 #10: a ctest not NAMED ctest is not found: after 100 polls 0.05 s
# apart (5 s of sleeps; ~7 s with each poll's pgrep) cts_start warns and goes
# on, with x64 still running -- so aa64 starts that long after x64.
fresh
echo 12 > "$R/ctl/x64.sleep"; : > "$R/ctl/x64.rename"
run --only=x64,aa64
check "discover: rc" "$VRC" 0
check "discover: the warning" "$(err | sed -E 's/setsid pid [0-9]+\)/setsid pid N)/')" \
"verify: x64 units: one boot (no pool service (AXL_IT_POOL=auto))
verify: aa64 units: one boot (no pool service (AXL_IT_POOL=auto))
verify.sh: warning: could not find the ctest of run 'x64' (under setsid pid N); an interrupt resolves it then"
check "discover: the x64 ctest ran under another name" "$(recf x64 comm)" notctest
gap=$(awk -v a="$(recf aa64 start)" -v b="$(recf x64 start)" 'BEGIN { printf "%.2f", a - b }')
if fge "$gap" 4.5 && fge 11 "$gap"; then pass "discover: aa64 started ${gap} s after x64 (the search)"
else bad "discover: aa64 started ${gap} s after x64, expected 5 s of polling and x64 still running"; fi
fi

# ---------------------------------------------------------------------------
if section reap-after; then
# §8 #11: after a normal run, a guest that outlived its test is reaped --
# only when that run's own tmp-setup ran (its JUnit says so).
fresh
mkdir -p "$W/base$N"; echo "$W/base$N" > "$R/ctl/x64.guest"
echo "$W/base$N" > "$R/ctl/base-x64-debug"; : > "$R/ctl/x64.setup-ran"
run --only=x64
GP=$(cat "$R/ctl/x64.guestpid"); track "$GP"
check "reap after: its setup ran, the guest is reaped" "$VRC $(alive "$GP")" "0 gone"
fresh
mkdir -p "$W/base$N"; echo "$W/base$N" > "$R/ctl/x64.guest"
echo "$W/base$N" > "$R/ctl/base-x64-debug"
run --only=x64
GP=$(cat "$R/ctl/x64.guestpid"); track "$GP"
check "reap after: no setup ran, the guest is left" "$VRC $(alive "$GP")" "0 alive"
kill -KILL "$GP" 2>/dev/null
fi

# ---------------------------------------------------------------------------
if section busy; then
# §8 #8: one run per tree. A live pid in the owner record refuses, naming it
# -- for qloop too, which checks the x64 tree again -- and nothing runs.
# --print-ctest does not ask.
fresh
sleep 60 & holder=$!; track "$holder"
echo "$holder" > "$R/build/x64-debug/integration-logs/.run-owner"
run --only=x64
check "busy: the refusal, before the tree is even listed" "$VRC: $(err)" \
"2: verify.sh: another ctest run (pid $holder) is using @R@/build/x64-debug; one run per tree at a time."
check "busy: nothing ran, no logs left" "$(ls "$R/ctl" | grep -c '\.rec$')|$(tmp_left)" "0|"
run --only=qloop
check "busy: qloop checks the x64 tree" "$VRC: $(err)" \
      "2: verify.sh: another ctest run (pid $holder) is using @R@/build/x64-debug; one run per tree at a time."
echo "$holder" > "$R/build/aa64-debug/integration-logs/.run-owner"
rm "$R/build/x64-debug/integration-logs/.run-owner"
run --only=x64,aa64
check "busy: aa64's tree, after x64 was listed" "$VRC: $(err)" \
"2: verify: x64 units: one boot (no pool service (AXL_IT_POOL=auto))
verify.sh: another ctest run (pid $holder) is using @R@/build/aa64-debug; one run per tree at a time."
run --print-ctest --only=aa64
check "busy: --print-ctest does not ask" "$VRC" 0
kill "$holder" 2>/dev/null
fi

# ---------------------------------------------------------------------------
if section configure; then
# §8 #9: an unconfigured tree is configured first (said on stdout); one that
# fails is refused twice over -- the library's line, then verify's -- and the
# configure log is KEPT. --print-ctest never configures.
fresh
rm "$R/build/x64-debug/CTestTestfile.cmake"; echo 1 > "$R/ctl/cmake.rc"
run --only=x64
OUTD="$(vs_out_dir "$T")"
check "configure fails: rc" "$VRC" 2
check "configure fails: stdout" "$(out)" "verify.sh: configuring @R@/build/x64-debug (cmake --preset x64-debug)..."
check "configure fails: stderr" "$(err)" \
"verify.sh: cannot configure @R@/build/x64-debug -- see @O@/_configure-x64.txt
verify.sh: configuring @R@/build/x64-debug failed -- see @O@/_configure-x64.txt"
check "configure fails: the log is kept" "$(cat "$OUTD/_configure-x64.txt" 2>&1)" \
"stub cmake: configuring --preset x64-debug
stub cmake: CMake Error: the stub was told to fail"
check "configure fails: nothing ran" "$(ls "$R/ctl" | grep -c '\.rec$')" 0
# A registration OLDER than its template is reconfigured too; this one works.
fresh
touch "$R/cmake/AxlIntegrationTests.cmake.in"
run --only=aa64
check "stale registration: reconfigured, then run" "$VRC: $(out | walls)" \
"0: verify.sh: configuring @R@/build/aa64-debug (cmake --preset aa64-debug)...
verify: running aa64 (aa64=1 tests)
verify: aa64 ctest exit 0, Ns wall
stub report: the table"
check "stale registration: cmake was run once" "$(cat "$R/ctl/cmake.calls")" "--preset aa64-debug"
fresh
rm "$R/build/x64-debug/CTestTestfile.cmake"
run --print-ctest --only=x64
check "--print-ctest does not configure" "$VRC $([[ -f "$R/ctl/cmake.calls" ]] && echo called || echo not-called)" "0 not-called"
fi

# ---------------------------------------------------------------------------
# §8 #1's `? (not collected)` / `?s` and #3's `--ctest-rc <t>=?` are NOT
# reachable from outside: the run loop breaks with a run uncollected only when
# `wait -n` returns no pid, which only a TRAPPED signal does, and verify's
# trapped signals all exit. They stay pinned by reading (verify.sh:853, 861-862,
# 872) until the port can be driven past that point; see the P0 report.

echo ""
echo "verify run-phase characterisation: $PASS passed, $FAIL failed"
(( FAIL == 0 && PASS > 0 ))
