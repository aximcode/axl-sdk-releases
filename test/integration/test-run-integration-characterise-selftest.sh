#!/bin/bash
# test-run-integration-characterise-selftest.sh -- run-integration.sh's
# CURRENT behaviour, pinned exactly wherever nothing else pinned it.
# Runs in its OWN configured tree (lib/private-tree.sh: private_reexec): the
# fake owner it plants and the LastTestsFailed.log it rewrites are private.
#
# WHY. docs/AXL-Test-Runner-Port-Design.md §7 P0: the runner is ported to
# Python (`scripts/axltest test`) and run-integration.sh becomes a shim. The
# port is held byte-identical by test-runner-selftest.sh's golden matrix and by
# THIS file, which covers the unpinned list in
# docs/AXL-Test-Runner-Inventory-run-integration.md §7.4: refusal texts, the
# environment handed to ctest, the --for/--affected/--rerun-failed messages,
# and the real run's tail (the progress filter, the wall line, the PARTIAL
# banners, "ctest left no report", signals). It pins what the shell DOES, not
# what it should do: the §6 items (R1-R6) are pinned as they are, each marked,
# and P6 inverts those checks as the RED of each fix.
#
# HOST-ONLY. No guest boots and no pool is asked: listings run the real ctest
# against stub tests (RUN_INTEGRATION_DIR); a real run's ctest is a stand-in
# on PATH (`ctest` below) that passes every listing to the real one and
# scripts the run itself -- its progress lines, its JUnit report, its tallies,
# its exit status, or a sleep to be signalled. which-gates and the selector
# are stand-ins through their seams (AXL_WHICH_GATES, AXL_AFFECTED_TESTS).
# What only the checkout's own layout can show -- an unconfigured tree, the
# --ci estimate gate's call -- runs a MIRROR checkout: real directories of
# symlinks to this one, with the piece under test replaced.
#
# EXACT. Every check compares whole strings (exit status, stdout and stderr
# together for a refusal); none greps a substring. Each was sabotaged once
# (scripts/sabotage.sh --expect-fail) to show it can fail.
source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_cleanup; defines functions only
source "$(dirname "${BASH_SOURCE[0]}")/lib/private-tree.sh"
private_reexec "$0" "$@"   # its own configured tree: runs beside the other self-tests

set -uo pipefail
# Hermetic against the caller's run settings: the runner scrubs these
# (cts_inherited) and would print a ctest-unset line for each into every exact
# --print-ctest below. The scrub itself is checked by handing them explicitly.
for _v in "${!AXL_IT_@}" "${!AXL_PREP_@}" "${!AXL_ONE_@}" "${!AXL_UNIT_@}"; do unset "$_v"; done
unset AXL_TEST_CACHE TEST_APPS_ONLY TEST_SKIP_RATCHET TEST_MAX_DURATION
unset RUN_INTEGRATION_DIR RUN_PROJECT_DIR RUN_TEST_CACHE_DIR RUN_NO_BUILD AXL_QEMU_TMPDIR
unset AXL_WHICH_GATES AXL_AFFECTED_TESTS AXL_PYTEST_DIR

HERE="$(cd "$(dirname "$0")" && pwd)"   # logical: inside its private project (private_reexec)
R="$(cd "$HERE/../.." && pwd -P)"
RI="$HERE/run-integration.sh"
TREE="$R/build/x64-debug"
# shellcheck source=../../scripts/axl-cmake-pin.sh
source "$R/scripts/axl-cmake-pin.sh"
axl_use_pinned_cmake || exit 2
REAL_CTEST="$(command -v ctest)"; REAL_CMAKE="$(command -v cmake)"
J=$(( $(nproc) * 2 ))

if [[ ! -f "$TREE/CTestTestfile.cmake" ]]; then
    echo "characterise selftest: $TREE is not configured (scripts/axl-build.sh ARCH=x64 all)"
    exit 1
fi

W=$(mktemp -d)
LTF="$TREE/Testing/Temporary/LastTestsFailed.log"
OWNER="$TREE/integration-logs-stub/.run-owner"
LTF_KEEP=""; OWNER_KEEP=""
cleanup() {
    if [[ -n "$LTF_KEEP" ]]; then mv -f "$LTF_KEEP" "$LTF"; elif [[ -n "${LTF_TOUCHED:-}" ]]; then rm -f "$LTF"; fi
    if [[ -n "$OWNER_KEEP" ]]; then mv -f "$OWNER_KEEP" "$OWNER"; elif [[ -n "${OWNER_TOUCHED:-}" ]]; then rm -f "$OWNER"; fi
    [[ -n "${BUSY_PID:-}" ]] && kill "$BUSY_PID" 2>/dev/null
    rm -rf "$W"
}
axl_trap_cleanup 'cleanup'

# THE STUB TESTS: two for both arches, one x64-only local-only.
S="$W/stub"; mkdir -p "$S" "$W/cwd" "$W/rec" "$W/none"
printf '#!/bin/bash\n# test-meta: arch=both est=5\nexit 0\n' > "$S/test-tra-qemu.sh"
printf '#!/bin/bash\n# test-meta: arch=both est=1\nexit 0\n' > "$S/test-trb-qemu.sh"
printf '#!/bin/bash\n# test-meta: arch=x64 est=2 local-only=1\nexit 0\n' > "$S/test-trl-qemu.sh"
chmod +x "$S"/*.sh
# Every run starts here, so a path the runner makes absolute ($PWD/...) is
# known: $W/cwd.
cd "$W/cwd" || exit 1
C="$W/cwd"

# THE CTEST STAND-IN. axl_use_pinned_cmake leaves PATH alone when the first
# cmake and ctest on it share a directory and report the pinned version, so a
# directory holding both, each passing --version through, stays first.
SB="$W/bin"; mkdir -p "$SB"
printf '#!/bin/bash\nexec %q "$@"\n' "$REAL_CMAKE" > "$SB/cmake"
cat > "$SB/ctest" <<CTEST
#!/bin/bash
# A listing (-N), or anything that is not a run (--version), is the real
# ctest's -- unless CHAR_CTEST scripts that listing's failure. A run
# (--tests-from-file) is scripted.
real=$(printf '%q' "$REAL_CTEST")
CTEST
cat >> "$SB/ctest" <<'CTEST'
mode="${CHAR_CTEST:-pass}"
listing=0; sel=""; junit=""; prev=""
for a in "$@"; do
    case "$prev" in --tests-from-file) sel="$a" ;; --output-junit) junit="$a" ;; esac
    [[ "$a" == -N ]] && listing=1
    prev="$a"
done
if (( listing )); then
    verbose=0; [[ " $* " == *" -V "* ]] && verbose=1
    case "$mode" in
        listfail)
            for i in 1 2 3 4 5 6 7; do
                if (( i % 2 )); then echo "stderr line $i" >&2; else echo "stdout line $i"; fi
            done
            exit 4 ;;
        listfail-ci)
            if [[ " $* " == *" --preset x64-ci "* ]]; then echo "the preset broke" >&2; exit 6; fi ;;
        listjunk)
            (( verbose )) || { echo "this is not json"; exit 0; } ;;
        nobase)
            (( verbose )) && exit 0 ;;
        badbase)
            (( verbose )) && { echo "5: Test command: /usr/bin/true"; exit 0; } ;;
        drift)
            (( verbose )) && { echo '5: Test command: /usr/bin/bash "/x/lib/ctest-tmpbase.sh" "setup" "/dev/shm/axl-ct-char" "/elsewhere/.run-owner"'; exit 0; } ;;
        stubborn)
            (( verbose )) && { printf '5: Test command: /usr/bin/bash "/x/lib/ctest-tmpbase.sh" "setup" "%s" "%s"\n' "$CHAR_BASE" "$CHAR_OWNER"; exit 0; } ;;
    esac
    exec "$real" "$@"
fi
[[ -n "$sel" ]] || exec "$real" "$@"

# A RUN. What it was handed, recorded first.
rec="${CHAR_REC:?}"
printf '%s' "${AXL_PREP_TESTS-<unset>}" > "$rec/prep"
for v in $(compgen -e | LC_ALL=C sort); do
    case "$v" in
        AXL_PREP_TESTS) ;;
        AXL_IT_*|AXL_PREP_*|AXL_ONE_*|AXL_UNIT_*|AXL_TEST_CACHE|TEST_*|RUN_*|AXL_PYTEST_DIR|AXL_POOL_DEFAULT_SOCK|AXL_QEMU_TMPDIR)
            printf '%s=%s\n' "$v" "${!v}" ;;
    esac
done > "$rec/env"
# The descriptors the caller left open reach ctest (bash passes them through).
if [[ -e /proc/self/fd/7 ]]; then echo yes; else echo no; fi > "$rec/fd7"
# And the signal state it starts with: nothing BLOCKED (the runner blocks the
# trapped signals around the start; ctest must not inherit that), INT and
# QUIT ignored -- a background job's, as bash's `&` left them.
while read -r k v; do
    case "$k" in SigBlk:|SigIgn:) printf '%s %s\n' "$k" "$v" ;; esac
done < "/proc/$$/status" > "$rec/sigmask"
case "$mode" in
    stubborn)
        # The run as its setup fixture would leave it -- this ctest named in
        # the owner record, its temp base made -- and a ctest that IGNORES
        # TERM, children included: the take-down waits its 10 s, then KILLs.
        echo "$$" > "$CHAR_OWNER"
        mkdir -p "$CHAR_BASE"
        ign=TERM; trap '' "$ign"   # (built: run-selftests' lint reads a literal one as the file's own)
        echo "$$" > "$rec/stubborn.pid"
        echo started > "$rec/started"
        while :; do sleep 0.2; done ;;
    sleep)
        sleep 300 &
        echo "$!" > "$rec/sleep.pid"
        echo started > "$rec/started"
        wait
        exit 0 ;;
    noreport)
        for i in $(seq 1 14); do echo "ctest line $i"; done
        exit 5 ;;
esac
# ctest's progress, and lines the runner's filter must leave out.
printf '%s\n' "    Start 1: integration.test-tra-qemu" \
    "  1/2 Test  #1: integration.test-tra-qemu ...   Passed    0.01 sec" \
    "1/2 Tests #1: not a progress line" \
    "x 2/2 Test #2: nor this" \
    "2/2 Test #2: integration.test-trb-qemu" \
    "Test #3: nor this" \
    "100% tests passed, 0 tests failed out of 2"
[[ "${CHAR_WORK:-}" == 1 ]] && printf '5 test-tra-qemu.sh\n6 test-trb-qemu.sh\n' > "$AXL_IT_LOGDIR/_durations.txt"
[[ "${CHAR_CACHED:-}" == 1 ]] && echo test-tra-qemu.sh > "$AXL_IT_LOGDIR/_cached.txt"
{
    echo '<?xml version="1.0" encoding="UTF-8"?>'
    echo '<testsuite name="characterise">'
    while IFS= read -r n; do
        [[ -n "$n" ]] || continue
        case "$n" in
            integration.*) sh="${n#integration.}.sh"; lab=integration ;;
            *)             sh="$n"; lab=pytest ;;
        esac
        if [[ "${CHAR_UNJUDGED:-}" == "$n" ]]; then
            printf '<testcase name="%s" status="notrun"><properties><property name="cmake_labels" value="%s"/></properties><skipped message="SKIP_RETURN_CODE=77"/><system-out>  %s UNJUDGED 0s\n</system-out></testcase>\n' "$n" "$lab" "$sh"
        else
            printf '<testcase name="%s" status="run"><properties><property name="cmake_labels" value="%s"/></properties><system-out>  %s PASS 0s\n</system-out></testcase>\n' "$n" "$lab" "$sh"
        fi
    done < "$sel"
    echo '</testsuite>'
} > "$junit"
sleep "${CHAR_SLEEP:-0}"
exit "${CHAR_RC:-0}"
CTEST
chmod +x "$SB/cmake" "$SB/ctest"

fail=0
ok()  { echo "  PASS: $1"; }
bad() { echo "  FAIL: $1"; fail=1; }
# same LABEL WANT GOT -- exact, with a diff when not.
same() {
    if [[ "$3" == "$2" ]]; then ok "$1"; return 0; fi
    bad "$1"
    diff <(printf '%s\n' "$2") <(printf '%s\n' "$3") | sed 's/^/      /'
    return 1
}
# ri [VAR=VALUE...] -- ARGS... -- the runner over the stub tests: stdout in O,
# stderr in E, its exit in RC. The default pool socket points nowhere, so the
# host's live pool decides nothing.
ri() {
    local -a ev=()
    rm -f "$W/rec/prep" "$W/rec/env" "$W/rec/est"
    while [[ $# -gt 0 && "$1" != -- ]]; do ev+=("$1"); shift; done
    shift
    env AXL_POOL_DEFAULT_SOCK="$W/none/pool.sock" RUN_INTEGRATION_DIR="$S" ${ev[@]+"${ev[@]}"} \
        "$RI" "$@" > "$W/out" 2> "$W/err"
    RC=$?
    O=$(cat "$W/out"); E=$(cat "$W/err")
}
triple() { printf 'rc=%s\n[stdout]\n%s\n[stderr]\n%s' "$1" "$2" "$3"; }
# expect LABEL RC STDOUT STDERR -- the last ri, whole.
expect() { same "$1" "$(triple "$2" "$3" "$4")" "$(triple "$RC" "$O" "$E")"; }
# ctline LOGDIR [JOBS] -- the runner's argv line for the x64 tree.
ctline() {
    printf 'ctest: ctest --test-dir %s --tests-from-file %s/_selected.txt -j %s --no-tests=error --output-junit %s/ctest-junit.xml --test-output-size-passed 65536 --test-output-size-failed 65536' \
        "$TREE" "$1" "${2:-$J}" "$1"
}
L="$W/logs"
# base LOGDIR [JOBS] [POOL] -- the --print-ctest of the whole stub set.
base() {
    printf '%s\n' "ctest-env: AXL_IT_LOGDIR=$1" "ctest-env: AXL_IT_TIMEOUT=900" \
        "ctest-env: AXL_IT_POOL=${3:-auto}" "ctest-env: AXL_IT_DIR=$S" \
        "ctest-prep-tests: $S/test-tra-qemu.sh" "ctest-prep-tests: $S/test-trb-qemu.sh" \
        "ctest-prep-tests: $S/test-trl-qemu.sh" "ctest-test: integration.test-tra-qemu" \
        "ctest-test: integration.test-trb-qemu" "ctest-test: integration.test-trl-qemu"
    ctline "$1" "${2:-$J}"
}
CI_NOTE=" (--ci runs the x64-ci preset's selection: no local-only test, and each pytest file as its bundle)"
LOCAL_NOTE=" (--only-local runs only the tests labelled local-only)"

# A WARM-UP real run (the stand-in ctest), unchecked: a registration older
# than its template is reconfigured here, once, so no exact check below reads
# a "configuring" line -- and the mirror checkout further down never finds the
# tree stale (it would configure it from the MIRROR's source directory).
ri "PATH=$SB:$PATH" "CHAR_REC=$W/rec" -- -j2 --no-cache --logdir "$W/warm" --only=test-tra-qemu
if (( RC != 0 )); then
    echo "characterise selftest: the warm-up run failed (rc=$RC):"
    printf '%s\n%s\n' "$O" "$E" | sed 's/^/    /'
    exit 1
fi

# ===========================================================================
echo "-- argument refusals --"
KNOWN='  known: --arch --timeout --list --only --for --affected[=REF] --rerun-failed -j --logdir --no-build --ci --only-local --print-ctest --no-cache --pool[=SOCK] --no-pool --help'
ri -- --bogus
expect "an unknown option: its text and the known: line" 2 "" "run-integration.sh: unknown option '--bogus'.
$KNOWN"
# §6 R6 (fixed): --help (and -h) prints the shim's header comment -- line 2
# up to the first line that is not a comment, `# ` or `#` stripped -- and
# exits 0; it was an unknown option. Derived here by a bash loop.
help_want=""
{
    read -r _
    while IFS= read -r l; do
        [[ "$l" == \#* ]] || break
        l="${l#\#}"; l="${l# }"
        help_want+="$l"$'\n'
    done
} < "$RI"
for f in --help -h; do
    ri -- "$f"
    expect "§6 R6: $f prints the header comment (exit 0)" 0 "${help_want%$'\n'}" ""
done
ri -- --bogus --help
expect "§6 R6: an unknown option BEFORE --help is refused first" 2 "" "run-integration.sh: unknown option '--bogus'.
$KNOWN"
ri -- --help --bogus
expect "§6 R6: --help at its position: what follows is never read" 0 "${help_want%$'\n'}" ""

empty_msg() {
    printf '%s\n%s\n%s' "run-integration: $1= was given an EMPTY value. That is a typo" \
        "                 (or an unset variable), not a request to run the" \
        "                 whole suite. Drop the flag if that is what you want."
}
ri -- --only=;          expect "--only= is refused as EMPTY" 2 "" "$(empty_msg --only)"
ri -- --only '' --list; expect "--only '' (space form) is refused, read as --only=" 2 "" "$(empty_msg --only)"
ri -- --list --only;    expect "a trailing --only (no value) is refused as EMPTY" 2 "" "$(empty_msg --only)"
ri -- --for=;           expect "--for= is refused as EMPTY" 2 "" "$(empty_msg --for)"
ri -- --for '' --list;  expect "--for '' (space form) is refused, read as --for=" 2 "" "$(empty_msg --for)"
ri -- --pool=;          expect "--pool= is refused as EMPTY" 2 "" "$(empty_msg --pool)"

ri -- --for=a --for=b
expect "--for twice" 2 "" "run-integration: --for given twice; name one comma list."
ri -- --rerun-failed --rerun-failed
expect "--rerun-failed twice" 2 "" "run-integration: --rerun-failed given twice; name one comma list."
# Every ordered pair of two different selections, the first-given named first.
declare -A SELFLAG=([only]=--only=x [for]=--for=x [affected]=--affected [rerun-failed]=--rerun-failed)
pairs_bad=0
for a in only for affected rerun-failed; do
    for b in only for affected rerun-failed; do
        [[ "$a" == "$b" ]] && continue
        ri -- "${SELFLAG[$a]}" "${SELFLAG[$b]}"
        [[ "$(triple "$RC" "$O" "$E")" == "$(triple 2 "" "run-integration: --$a and --$b each name a selection; pick one.")" ]] \
            || { pairs_bad=1; echo "      --$a then --$b: $(triple "$RC" "$O" "$E" | paste -sd'|')"; }
    done
done
(( pairs_bad == 0 )) && ok "two selections, all 12 ordered pairs: refused, the first-given named first" \
    || bad "two selections: a pair was not refused exactly (above)"

ri -- --pool --no-pool
expect "--pool then --no-pool contradict" 2 "" "run-integration: --pool and --no-pool contradict each other"
ri -- --no-pool --pool=/s.sock
expect "--no-pool then --pool=SOCK contradict" 2 "" "run-integration: --pool and --no-pool contradict each other"
# §6 R4 (fixed): --pool=off and --no-pool MEAN the same, so together they
# are accepted (they were refused as a contradiction); a --pool that means
# on beside --no-pool is still refused.
for pf in "--pool=off --no-pool" "--no-pool --pool=off"; do
    # shellcheck disable=SC2086 # the words are the flags
    ri -- --print-ctest --logdir "$L" $pf
    same "§6 R4: $pf is off" "0 off" "$RC $(sed -n 's/^ctest-env: AXL_IT_POOL=//p' <<<"$O")"
done
ri -- --pool=auto --no-pool
expect "§6 R4: --pool=auto --no-pool still contradict" 2 "" "run-integration: --pool and --no-pool contradict each other"
ri -- --no-pool --pool=1
expect "§6 R4: --no-pool --pool=1 still contradict" 2 "" "run-integration: --pool and --no-pool contradict each other"

ri -- --ci --arch AARCH64
expect "--ci --arch AARCH64: both lines" 2 "" "run-integration: --ci is CI's x64 run (the x64-ci test preset); there is
                 no aa64 CI run to stand in for. Drop --ci for AARCH64."
# §6 R2 (fixed): a value-taking flag refuses a value that starts with `-`
# -- it swallowed the next flag, whatever it was.
for vf in --arch --timeout --only --for; do
    ri -- "$vf" --list
    expect "§6 R2: $vf --list is refused, the option named" 2 "" \
        "run-integration: $vf takes a value, not the option '--list' after it"
done
ri -- --timeout -5
expect "§6 R2: a negative number is an option too" 2 "" \
    "run-integration: --timeout takes a value, not the option '-5' after it"

# ===========================================================================
echo "-- --print-ctest translations --"
ri -- --print-ctest --logdir "$L"
expect "control: the whole stub set's --print-ctest" 0 "$(base "$L")" ""
# §6 R1 (fixed): -j0, -jx, -j 0, -j00, -j08 and a bare -j are refused --
# each was silently the default budget, nproc*2.
for jf in -j0:0 -jx:x "-j 0:0" -j00:00 -j08:08 -j:; do
    # shellcheck disable=SC2086 # the words are the flags
    ri -- --print-ctest --logdir "$L" ${jf%:*}
    expect "§6 R1: ${jf%:*} is refused" 2 "" \
        "run-integration: -j '${jf##*:}': want a whole number of CPU slots, 1 or more"
done
ri -- --print-ctest --logdir "$L" -j03
expect "-j03 is passed as typed (-j 03)" 0 "$(base "$L" 03)" ""
# §6 R2 (fixed): -j and --logdir too.
ri -- --print-ctest --logdir "$L" -j --list
expect "§6 R2: -j --list is refused, the option named" 2 "" \
    "run-integration: -j takes a value, not the option '--list' after it"
ri -- --print-ctest --logdir --list
expect "§6 R2: --logdir --list is refused, the option named" 2 "" \
    "run-integration: --logdir takes a value, not the option '--list' after it"
ri -- --list --only=test-trb-qemu --logdir "$L"
expect "§6 R2 control: a value that is no option is taken" 0 "integration.test-trb-qemu" ""

poolval() { ri -- --print-ctest --logdir "$L" "$@"; sed -n 's/^ctest-env: AXL_IT_POOL=//p' <<<"$O"; }
same "--pool=auto, --pool=off, --pool=1 are keywords" "auto off 1" \
    "$(poolval --pool=auto) $(poolval --pool=off) $(poolval --pool=1)"
# §6 R3 (fixed): 0 is no keyword here and no socket a caller means: refused
# -- it was the socket path $PWD/0.
ri -- --print-ctest --logdir "$L" --pool=0
expect "§6 R3: --pool=0 is refused" 2 "" \
    "run-integration: --pool=0 is no socket and no keyword (1, auto, off) -- --no-pool turns the pool off"
same "--pool then --pool=rel: the last wins, made absolute" "$C/rel.sock" "$(poolval --pool --pool=rel.sock)"
same "--pool=rel then --pool: the last wins (1)" "1" "$(poolval --pool=rel.sock --pool)"

ri -- --list --print-ctest --only=test-trb-qemu,test-tra-qemu
expect "--list beats --print-ctest (names only, in the order given)" 0 \
    "integration.test-trb-qemu
integration.test-tra-qemu" ""
ri -- --print-ctest --list --only=test-trb-qemu
expect "--print-ctest --list: --list still wins" 0 "integration.test-trb-qemu" ""
ri -- --list --only test-trb-qemu
expect "--only NAME (space form) selects as --only=NAME" 0 "integration.test-trb-qemu" ""
# §6 R5 (fixed): a test named twice -- in any of its spellings -- is
# refused, by its CTest name; it ran (and was prepped) twice.
ri -- --list --only=test-tra-qemu,test-tra-qemu.sh
expect "§6 R5: --only naming a test twice (two spellings) is refused" 2 "" \
    "run-integration: --only names the same test more than once:
                 integration.test-tra-qemu"
ri -- --print-ctest --logdir "$L" --only=test-trb-qemu,test-tra-qemu,test-trb-qemu,test-tra-qemu
expect "§6 R5: every duplicate named, once each, in the order given" 2 "" \
    "run-integration: --only names the same test more than once:
                 integration.test-trb-qemu
                 integration.test-tra-qemu"

# The environment, in its order, with every seam set: a relative cache, a
# relative QEMU temp base (both made absolute), a stub project, RUN_NO_BUILD
# from the caller's own environment (no --no-build).
P="$W/proj"; mkdir -p "$P"
ri RUN_TEST_CACHE_DIR=cache.d RUN_PROJECT_DIR="$P" AXL_QEMU_TMPDIR=qtmp RUN_NO_BUILD=1 -- \
    --print-ctest --logdir "$L" --only=test-trb-qemu
expect "the env order: LOGDIR TIMEOUT CACHE_DIR POOL RUN_NO_BUILD IT_DIR RUN_PROJECT_DIR QEMU_TMPDIR" 0 \
    "ctest-env: AXL_IT_LOGDIR=$L
ctest-env: AXL_IT_TIMEOUT=900
ctest-env: AXL_IT_CACHE_DIR=$C/cache.d
ctest-env: AXL_IT_POOL=auto
ctest-env: RUN_NO_BUILD=1
ctest-env: AXL_IT_DIR=$S
ctest-env: RUN_PROJECT_DIR=$P
ctest-env: AXL_IT_QEMU_TMPDIR=$C/qtmp
ctest-prep-tests: $S/test-trb-qemu.sh
ctest-test: integration.test-trb-qemu
$(ctline "$L")" ""
# --no-cache wins over RUN_TEST_CACHE_DIR; a RUN_NO_BUILD other than 1 is none.
ri RUN_TEST_CACHE_DIR=cache.d RUN_NO_BUILD=yes -- --print-ctest --logdir "$L" --no-cache --only=test-trb-qemu
expect "--no-cache beats RUN_TEST_CACHE_DIR; RUN_NO_BUILD=yes passes nothing" 0 \
    "ctest-env: AXL_IT_LOGDIR=$L
ctest-env: AXL_IT_TIMEOUT=900
ctest-env: AXL_IT_CACHE=0
ctest-env: AXL_IT_POOL=auto
ctest-env: AXL_IT_DIR=$S
ctest-prep-tests: $S/test-trb-qemu.sh
ctest-test: integration.test-trb-qemu
$(ctline "$L")" ""
# The scrub list's REAL order: the four prefixes in turn, each sorted, then
# the four fixed names in theirs -- set here in a scrambled order.
ri TEST_MAX_DURATION=9 AXL_UNIT_ZED=1 AXL_UNIT_ABC=1 TEST_SKIP_RATCHET=1 AXL_ONE_ZED=1 AXL_ONE_ABC=1 \
   AXL_TEST_CACHE=1 AXL_PREP_ZED=1 AXL_PREP_ABC=1 TEST_APPS_ONLY=x AXL_IT_ZED=1 AXL_IT_ABC=1 -- \
   --print-ctest --logdir "$L" --only=test-trb-qemu
expect "ctest-unset: the scrub list in its real order" 0 \
    "ctest-unset: AXL_IT_ABC
ctest-unset: AXL_IT_ZED
ctest-unset: AXL_PREP_ABC
ctest-unset: AXL_PREP_ZED
ctest-unset: AXL_ONE_ABC
ctest-unset: AXL_ONE_ZED
ctest-unset: AXL_UNIT_ABC
ctest-unset: AXL_UNIT_ZED
ctest-unset: AXL_TEST_CACHE
ctest-unset: TEST_APPS_ONLY
ctest-unset: TEST_SKIP_RATCHET
ctest-unset: TEST_MAX_DURATION
ctest-env: AXL_IT_LOGDIR=$L
ctest-env: AXL_IT_TIMEOUT=900
ctest-env: AXL_IT_POOL=auto
ctest-env: AXL_IT_DIR=$S
ctest-prep-tests: $S/test-trb-qemu.sh
ctest-test: integration.test-trb-qemu
$(ctline "$L")" ""

# --only naming a test this run's MODE excludes.
ri -- --ci --list --only=test-trl-qemu
expect "--ci --only of a local-only test: refused, with the mode note" 2 "" \
    "run-integration: --only names test(s) this run excludes$CI_NOTE:
                 integration.test-trl-qemu"
ri -- --only-local --list --only=test-tra-qemu,test-trb-qemu.sh
expect "--only-local --only of two CI tests: refused, both named" 2 "" \
    "run-integration: --only names test(s) this run excludes$LOCAL_NOTE:
                 integration.test-tra-qemu
                 integration.test-trb-qemu"

# THE LOGICAL/PHYSICAL SPLIT (design §5 trap 5): run through a symlink to the
# checkout, the tree (and so ctest's argv) is the PHYSICAL path, while the
# prep's test paths and the selector's --tree are the LOGICAL one.
ln -s "$R" "$W/link"
LR="$W/link"
env AXL_POOL_DEFAULT_SOCK="$W/none/pool.sock" "$LR/test/integration/run-integration.sh" \
    --print-ctest --logdir "$L" --only=test-axl-build-backend > "$W/out" 2> "$W/err"; RC=$?
O=$(cat "$W/out"); E=$(cat "$W/err")
expect "symlinked checkout: prep paths are logical, ctest's tree physical" 0 \
    "ctest-env: AXL_IT_LOGDIR=$L
ctest-env: AXL_IT_TIMEOUT=900
ctest-env: AXL_IT_POOL=auto
ctest-prep-tests: $LR/test/integration/test-axl-build-backend.sh
ctest-test: integration.test-axl-build-backend
$(ctline "$L")" ""
# mkaff RC STDERR LINE... -- the selector's stand-in: records its argv,
# writes STDERR to its stderr, prints the LINEs, exits RC.
mkaff() {
    local rc="$1" err="$2"; shift 2
    {
        echo '#!/bin/bash'
        printf 'printf "%%s\\n" "$@" > %q\n' "$W/aff.argv"
        [[ -n "$err" ]] && printf 'printf "%%s\\n" %q >&2\n' "$err"
        (( $# )) && printf 'printf "%%s\\n" %s\n' "$(printf '%q ' "$@")"
        echo "exit $rc"
    } > "$W/aff.sh"
    chmod +x "$W/aff.sh"
}
mkaff 0 "" integration.test-tra-qemu
env AXL_POOL_DEFAULT_SOCK="$W/none/pool.sock" RUN_INTEGRATION_DIR="$S" AXL_AFFECTED_TESTS="$W/aff.sh" \
    "$LR/test/integration/run-integration.sh" --print-ctest --logdir "$L" --affected > "$W/out" 2> "$W/err"; RC=$?
O=$(cat "$W/out"); E=$(cat "$W/err")
same "symlinked checkout: the selector's --tree is logical (and no --no-build), ctest's tree physical" \
    "--tree
$LR/build/x64-debug
--arch
X64
--base
HEAD
--format=ctest
rc=0
$(ctline "$L")" "$(cat "$W/aff.argv"; echo "rc=$RC"; grep '^ctest: ' "$W/out")"

# ===========================================================================
echo "-- listing refusals --"
SBP="PATH=$SB:$PATH"
ri "$SBP" CHAR_CTEST=listfail -- --list
expect "cannot list: ctest's exit, its first 5 lines (stdout and stderr merged), indented 21" 2 "" \
    "run-integration: cannot list $TREE's tests (ctest -N --show-only=json-v1, exit 4):
                     stderr line 1
                     stdout line 2
                     stderr line 3
                     stdout line 4
                     stderr line 5"
ri "$SBP" CHAR_CTEST=listfail-ci -- --ci --list
expect "cannot list under --ci: the preset named" 2 "" \
    "run-integration: cannot list $TREE's tests (ctest -N --show-only=json-v1, --preset x64-ci, exit 6):
                     the preset broke"
ri "$SBP" CHAR_CTEST=listjunk -- --list
expect "cannot list: ctest exit 0 but no JSON" 2 "" \
    "run-integration: cannot list $TREE's tests (ctest -N --show-only=json-v1, exit 0):
                     this is not json"

# A MIRROR CHECKOUT: real directories of symlinks to this one, so its
# REPO_DIR is its own. Its build/ is what each case needs.
M="$W/mirror"
mkdir -p "$M/test/integration" "$M/scripts"
ln -s "$RI" "$M/test/integration/run-integration.sh"
ln -s "$HERE/lib" "$M/test/integration/lib"
ln -s "$R/cmake" "$M/cmake"
ln -s "$R/CMakePresets.json" "$M/CMakePresets.json"
for f in "$R"/scripts/*; do
    [[ "$(basename "$f")" == check-test-est.py ]] && continue
    ln -s "$f" "$M/scripts/$(basename "$f")"
done
# The estimate gate's stand-in: the runner runs it with python3, so it is
# Python only far enough to hand over to a shell stub.
printf 'import os, sys\nos.execv("/bin/bash", ["bash", %s] + sys.argv[1:])\n' "'$W/est.sh'" > "$M/scripts/check-test-est.py"
cat > "$W/est.sh" <<'EST'
#!/bin/bash
{
    printf 'cwd=%s\nargc=%s\n' "$PWD" "$#"
    for v in AXL_EST_IT_DIR AXL_EST_PYTEST_DIR AXL_IT_CHARFOO; do printf '%s=%s\n' "$v" "${!v-<unset>}"; done
} > "$CHAR_REC/est"
echo "check-test-est: the stand-in's clean line"
echo "check-test-est: WARN -- the stand-in's warning"
EST
MRI="$M/test/integration/run-integration.sh"
env AXL_POOL_DEFAULT_SOCK="$W/none/pool.sock" RUN_INTEGRATION_DIR="$S" "$MRI" --list > "$W/out" 2> "$W/err"; RC=$?
O=$(cat "$W/out"); E=$(cat "$W/err")
expect "an unconfigured tree (x64): refused, naming the build" 2 "" \
    "run-integration: $M/build/x64-debug is not configured -- build it first
                 (scripts/axl-build.sh ARCH=x64 all)."
env AXL_POOL_DEFAULT_SOCK="$W/none/pool.sock" RUN_INTEGRATION_DIR="$S" "$MRI" --arch aa64 --print-ctest > "$W/out" 2> "$W/err"; RC=$?
O=$(cat "$W/out"); E=$(cat "$W/err")
expect "an unconfigured tree (aa64): refused, naming the build" 2 "" \
    "run-integration: $M/build/aa64-debug is not configured -- build it first
                 (scripts/axl-build.sh ARCH=aa64 all)."

# --ci's estimate gate: run with the caller's cwd and FULL environment (an
# AXL_IT_* the run scrubs reaches it), no arguments, AXL_EST_PYTEST_DIR set
# EMPTY when there is no pytest root, and its output shown. The mirror's tree
# is a symlink, so its owner record differs from the registration's and the
# run then stops at the drift refusal -- after the gate.
mkdir -p "$M/build"; ln -s "$TREE" "$M/build/x64-debug"
env AXL_POOL_DEFAULT_SOCK="$W/none/pool.sock" RUN_INTEGRATION_DIR="$S" CHAR_REC="$W/rec" AXL_IT_CHARFOO=kept \
    "$MRI" --ci --only=test-tra-qemu --logdir "$L" > "$W/out" 2> "$W/err"; RC=$?
O=$(cat "$W/out"); E=$(cat "$W/err")
expect "--ci: the gate's output is shown; then the owner record drift (a symlinked tree) refuses" 2 \
    "check-test-est: the stand-in's clean line
check-test-est: WARN -- the stand-in's warning" \
    "run-integration: the registration's owner record ($TREE/integration-logs-stub/.run-owner) is not the one
                 this script checked ($M/build/x64-debug/integration-logs-stub/.run-owner) -- the two have drifted."
same "--ci: the gate runs in the caller's cwd, no arguments, the unscrubbed env, an empty pytest dir" \
    "cwd=$C
argc=0
AXL_EST_IT_DIR=$S
AXL_EST_PYTEST_DIR=
AXL_IT_CHARFOO=kept" "$(cat "$W/rec/est" 2>/dev/null)"

# ===========================================================================
echo "-- --for, through a which-gates stand-in --"
# mkwg RC LINE... -- which-gates' stand-in: records its cwd and argv, prints
# the LINEs, exits RC.
mkwg() {
    local rc="$1"; shift
    {
        echo '#!/bin/bash'
        printf 'printf "%%s\\n" "$PWD" "$@" > %q\n' "$W/wg.argv"
        (( $# )) && printf 'printf "%%s\\n" %s\n' "$(printf '%q ' "$@")"
        echo "exit $rc"
    } > "$W/wg.sh"
    chmod +x "$W/wg.sh"
}
WG="AXL_WHICH_GATES=$W/wg.sh"
printf '#!/bin/bash\n' > "$W/wg-noexec.sh"
ri AXL_WHICH_GATES="$W/wg-noexec.sh" -- --for=x.c --list
expect "--for: which-gates not executable" 2 "" \
    "run-integration: --for needs $W/wg-noexec.sh, which is not executable."
mkwg 3 "boom" "bang"
ri "$WG" -- --for=x.c --list
expect "--for: the lookup FAILED, its output indented 21" 2 "" \
    "run-integration: --for: the covering-test lookup FAILED (exit 3).
                 That is not 'no test covers this' -- the question
                 was never answered. Its output:
                     boom
                     bang"
mkwg 0 "missing=a/b.c" "missing=c.h" "jobs="
ri "$WG" -- --for=a/b.c,c.h --list
expect "--for: paths not in the worktree" 2 "" \
    "run-integration: --for names path(s) that are not in the worktree:
                     a/b.c
                     c.h
                 (a typo'd path covers nothing, which would
                  otherwise read as 'no test covers this')"
mkwg 0 "jobs="
ri "$WG" -- --for=x.c --list
expect "--for: NO covering test (nothing vague)" 2 "" \
    "run-integration: --for=x.c resolved to NO covering test.
                 No file under test/ names any of those paths.
                 Refusing to widen to the whole suite:
                 run it deliberately if that is what you want."
VAGUE="run-integration: --for: CANNOT ATTRIBUTE a covering test for these
                 -- the name is too common to grep for, and a list
                 that broad would not be coverage:
                     src/common.h (812)
                 Find the real consumer by grepping the SYMBOL or
                 STRING you changed, and name it with --only."
mkwg 0 "jobs=" "vague=src/common.h (812)"
ri "$WG" -- --for=src/common.h --list
expect "--for: only vague paths -- the CANNOT ATTRIBUTE block, then NO covering test (no 'No file' line)" 2 "" \
    "$VAGUE
run-integration: --for=src/common.h resolved to NO covering test.
                 Refusing to widen to the whole suite:
                 run it deliberately if that is what you want."
mkwg 0 "jobs=" "vague=src/common.h (812)" "ctest=X64:integration.test-tra-qemu"
ri "$WG" -- --for=src/common.h,x.c --list
expect "--for: vague beside a covering test -- runs it, says it is narrower" 0 \
    "for: 2 path(s) -> 1 covering test(s), derived by wg.sh --porcelain:
    integration.test-tra-qemu
for: and the path(s) above that could not be attributed are NOT covered by
     this run -- it is narrower than the 2 path(s) you named.
integration.test-tra-qemu" "$VAGUE"
mkwg 0 "jobs=" "cover=test/integration/lib/h.sh" "cover=test/integration/test-x-selftest.sh"
ri "$WG" -- --for=x.c --list
expect "--for: covering files, none a runnable test" 2 "" \
    "run-integration: --for: covering file(s) or test(s) found, but none is a runnable test in this run (--arch X64):
                     test/integration/lib/h.sh
                     test/integration/test-x-selftest.sh
                 A lib/ helper is not a test; a *-selftest.sh runs
                 under scripts/run-selftests.sh, not here. Run those,
                 or name a real test with --only."
mkwg 0 "jobs=" "cover=test/integration/lib/h.sh" "ctest=X64:integration.test-trl-qemu"
ri "$WG" -- --ci --for=x.c --list
expect "--ci --for: none runnable, the mode note inside the arch, the excluded test after the helper" 2 "" \
    "run-integration: --for: covering file(s) or test(s) found, but none is a runnable test in this run (--arch X64$CI_NOTE):
                     test/integration/lib/h.sh
                     integration.test-trl-qemu
                 A lib/ helper is not a test; a *-selftest.sh runs
                 under scripts/run-selftests.sh, not here. Run those,
                 or name a real test with --only."
# A covering .py (a pytest file) is matched by the BASH test naming rule
# (integration.test_x.py), so it reads as "not a test": a latent quirk, pinned.
mkwg 0 "jobs=" "cover=test/tools/test_x.py" "ctest=X64:integration.test-tra-qemu" \
    "ctest=X64:integration.test-trl-qemu"
ri "$WG" -- --ci --for=x.c --list
expect "--ci --for: the DROPPED line's mode note; a covering .py counts as not a test" 0 \
    "for: 1 path(s) -> 1 covering test(s), derived by wg.sh --porcelain:
    integration.test-tra-qemu
for: 2 covering file(s) DROPPED -- not a test this run has: a lib/ helper, a *-selftest.sh (scripts/run-selftests.sh runs those), or a test this tree or run excludes$CI_NOTE:
    test/tools/test_x.py
    integration.test-trl-qemu
integration.test-tra-qemu" ""
# The paths are handed on as typed -- not made absolute, an empty middle one
# kept, a trailing comma dropped -- to a which-gates run in the CALLER's cwd
# (which-gates itself reads them from the repo root).
mkwg 0 "jobs=" "ctest=X64:integration.test-tra-qemu"
ri "$WG" -- --for=a,,b, --list
same "--for=a,,b,: argv as typed, an empty middle kept, run in the caller's cwd; 3 paths counted" \
    "$C
--porcelain
--files
a

b
for: 3 path(s) -> 1 covering test(s), derived by wg.sh --porcelain:" \
    "$(cat "$W/wg.argv"; head -1 <<<"$O")"
ri "$WG" -- --for x.c --list
expect "--for PATHS (space form) selects as --for=PATHS" 0 \
    "for: 1 path(s) -> 1 covering test(s), derived by wg.sh --porcelain:
    integration.test-tra-qemu
integration.test-tra-qemu" ""

# ===========================================================================
echo "-- --affected, through a selector stand-in --"
AF="AXL_AFFECTED_TESTS=$W/aff.sh"
mkaff 0 "" unit.AxlTestMem integration.test-tra-qemu "" gate.check-x unit-mp.AxlTestMp integration.test-trb-qemu
ri "$AF" -- --affected --list
expect "--affected: the reached line and names; units, gates and blanks skipped" 0 \
    "affected: 2 test(s) reached by the change since HEAD:
    integration.test-tra-qemu
    integration.test-trb-qemu
integration.test-tra-qemu
integration.test-trb-qemu" ""
same "--affected: the selector's exact argv (no --no-build)" "--tree
$R/build/x64-debug
--arch
X64
--base
HEAD
--format=ctest" "$(cat "$W/aff.argv")"
mkaff 0 $'sel: a note\nsel: another' integration.test-trl-qemu integration.test-tra-qemu
ri "$AF" -- --ci --affected=main --list
expect "--ci --affected: the DROPPED line with the mode note; the selector's stderr passes through" 0 \
    "affected: 1 selected test(s) this run does not include$CI_NOTE --
    integration.test-trl-qemu
affected: 1 test(s) reached by the change since main:
    integration.test-tra-qemu
integration.test-tra-qemu" "sel: a note
sel: another"
mkaff 0 ""
ri "$AF" -- --affected=no-such-ref-char --list
expect "--affected: nothing affected, a base git cannot resolve reads ?" 0 \
    "run-integration: --affected: no integration test affected (base no-such-ref-char ?)" ""
ri "$AF" -- --affected --list
expect "control: nothing affected since HEAD names HEAD's short hash" 0 \
    "run-integration: --affected: no integration test affected (base HEAD $(git -C "$R" rev-parse --short HEAD))" ""

# ===========================================================================
echo "-- --rerun-failed --"
[[ -f "$LTF" ]] && { LTF_KEEP="$W/ltf.keep"; cp -p "$LTF" "$LTF_KEEP"; }
LTF_TOUCHED=1; mkdir -p "$(dirname "$LTF")"
printf 'integration.test-trb-qemu\n' > "$LTF"
ri -- --rerun-failed --list
expect "--rerun-failed: a record line with no colon is a name" 0 \
    "rerun-failed: 1 test(s) the last ctest run on $TREE failed:
    integration.test-trb-qemu
integration.test-trb-qemu" ""
# A pytest root of its own (as test-runner-selftest.sh builds one).
PY="$W/pyst"; mkdir -p "$PY"
printf '[pytest]\nstrict = true\n' > "$PY/pytest.ini"
printf 'import sys\nsys.path[:0] = ["%s/..", "%s/../pool", "%s/lib"]\npytest_plugins = ("axltest.plugin",)\n' \
    "$HERE" "$HERE" "$HERE" > "$PY/conftest.py"
printf 'import pytest\npytestmark = pytest.mark.module("tools")\ndef test_a(): pass\n' > "$PY/test_p.py"
printf '1:pytest.test_p.py::test_a\n2:integration.test-trb-qemu\n' > "$LTF"
ri AXL_PYTEST_DIR="$PY" -- --ci --rerun-failed --list
expect "--ci --rerun-failed: a pytest case is DROPPED, not run as its bundle" 0 \
    "rerun-failed: 1 failed test(s) this run does not include$CI_NOTE --
    pytest.test_p.py::test_a
rerun-failed: 1 test(s) the last ctest run on $TREE failed:
    integration.test-trb-qemu
integration.test-trb-qemu" ""
rm -f "$LTF"

# ===========================================================================
echo "-- a real run, its ctest a stand-in --"
RUNENV=("$SBP" "CHAR_REC=$W/rec")
ONLY2=(--only=test-tra-qemu,test-trb-qemu)
# The wall line is checked against the run's OWN wall, read back from it: it
# is whole seconds (SECONDS), so a 2 s stand-in reads 2 or 3. 11 s of work
# makes the rounding visible at both: (11+1)/2 = 6 against 11/2 = 5, and
# (11+1)/3 = 4 against 11/3 = 3.
PROGRESS="  1/2 Test  #1: integration.test-tra-qemu ...   Passed    0.01 sec
2/2 Test #2: integration.test-trb-qemu"
ri "${RUNENV[@]}" CHAR_SLEEP=2 CHAR_WORK=1 -- -j2 --no-cache --logdir "$L" "${ONLY2[@]}"
wall=$(sed -nE 's/^integration: ([0-9]+)s wall, .*/\1/p' <<<"$O")
# (Up to 6: a loaded host stretches the runner's own start and report.)
case "$wall" in 2|3|4|5|6) pack=$(( (11 + wall / 2) / wall )) ;; *) wall="<$wall: not 2-6>"; pack="?" ;; esac
expect "a green run, whole: the ctest line, the progress filter, the report, the wall and packing line, PARTIAL, logs" 0 \
    "$(ctline "$L" 2)
$PROGRESS

  test-tra-qemu.sh PASS 0s
  test-trb-qemu.sh PASS 0s

integration: 2 passed, 0 failed (X64)
integration: ${wall}s wall, -j 2, 11s of test work (${pack}x packing)
integration: PARTIAL -- --only: ran 2 named test(s), not the suite.
logs: $L" ""
printf -v want_prep '%s\n%s' "$S/test-tra-qemu.sh" "$S/test-trb-qemu.sh"
same "AXL_PREP_TESTS in a real run: the bash tests' paths, newline-joined, no trailing newline" \
    "[$want_prep]" "[$(cat "$W/rec/prep"; echo "]")"
ri "${RUNENV[@]}" -- -j2 --no-cache --logdir "$L" "${ONLY2[@]}"
wall=$(sed -nE 's/^integration: ([0-9]+)s wall, .*/\1/p' <<<"$O")
same "no test work: the wall line has no packing" \
    "integration: ${wall}s wall, -j 2, 0s of test work" "$(grep '^integration: [0-9]*s wall' <<<"$O")"
# What ctest is handed, as it sees it: the caller's pytest root and default
# socket ride along; a caller's AXL_IT_* and TEST_MAX_DURATION do not.
ri "${RUNENV[@]}" AXL_PYTEST_DIR="$PY" AXL_IT_CHARFOO=1 TEST_MAX_DURATION=5 RUN_NO_BUILD=1 -- \
    -j2 --logdir "$L" --only=pytest.test_p.py::test_a
same "a pytest-only run: AXL_PREP_TESTS set and EMPTY" "[]" "[$(cat "$W/rec/prep"; echo "]")"
same "the run's environment: the runner's, plus the unscrubbed pytest root and default socket" \
    "AXL_IT_DIR=$S
AXL_IT_LOGDIR=$L
AXL_IT_POOL=auto
AXL_IT_TIMEOUT=900
AXL_POOL_DEFAULT_SOCK=$W/none/pool.sock
AXL_PYTEST_DIR=$PY
RUN_INTEGRATION_DIR=$S
RUN_NO_BUILD=1" "$(cat "$W/rec/env")"

ri "${RUNENV[@]}" CHAR_RC=8 -- -j2 --no-cache --logdir "$L" "${ONLY2[@]}"
wall=$(sed -nE 's/^integration: ([0-9]+)s wall, .*/\1/p' <<<"$O")
expect "every test passed but ctest exited 8: said, and exit 1" 1 \
    "$(ctline "$L" 2)
$PROGRESS

  test-tra-qemu.sh PASS 0s
  test-trb-qemu.sh PASS 0s

integration: 2 passed, 0 failed (X64)
integration: ctest exited 8 although every test passed -- a fixture? see $L/_ctest.txt
integration: ${wall}s wall, -j 2, 0s of test work
integration: PARTIAL -- --only: ran 2 named test(s), not the suite.
logs: $L" ""
ri "${RUNENV[@]}" CHAR_UNJUDGED=integration.test-tra-qemu -- -j2 --no-cache --logdir "$L" "${ONLY2[@]}"
same "control: an UNJUDGED test with ctest exit 0 is exit 3" "3" "$RC"
ri "${RUNENV[@]}" CHAR_UNJUDGED=integration.test-tra-qemu CHAR_RC=8 -- -j2 --no-cache --logdir "$L" "${ONLY2[@]}"
same "an UNJUDGED test with ctest exit 8: exit 1, and no 'although every test passed'" \
    "rc=1 although-lines=0" "rc=$RC although-lines=$(grep -c 'although every test passed' <<<"$O")"

ri "${RUNENV[@]}" CHAR_CTEST=noreport -- -j2 --no-cache --logdir "$L" "${ONLY2[@]}"
expect "ctest left no report: the report's error, the runner's line, the last 12 lines indented 4; exit 1" 1 \
    "$(ctline "$L" 2)" \
    "ctest-report: cannot read $L/ctest-junit.xml: No such file or directory
run-integration: ctest left no report it could read (ctest exit 5) -- see $L/_ctest.txt
    ctest line 3
    ctest line 4
    ctest line 5
    ctest line 6
    ctest line 7
    ctest line 8
    ctest line 9
    ctest line 10
    ctest line 11
    ctest line 12
    ctest line 13
    ctest line 14"

# The PARTIAL banners, in their order: the cache's, the mode's, the selection's.
partial() { grep '^integration: PARTIAL' <<<"$O"; }
ri "${RUNENV[@]}" RUN_TEST_CACHE_DIR="$W/cache" CHAR_CACHED=1 -- -j2 --logdir "$L" "${ONLY2[@]}"
same "PARTIAL: the cache banner, exact, then --only's" \
    "integration: PARTIAL -- cache: 1 test(s) SKIPPED as unchanged since their last green run. Inputs only; the host environment is not in the key. --no-cache is for certifying a release; the uncached suite in CI runs on dispatch (gh workflow run ci.yml --ref main).
integration: PARTIAL -- --only: ran 2 named test(s), not the suite." "$(partial)"
ri "${RUNENV[@]}" -- -j2 --no-cache --logdir "$L" --only-local
same "PARTIAL: --only-local (and no release line)" \
    "integration: PARTIAL -- only-local: ran the 1 test(s) CI cannot, SKIPPED everything CI does run. Not a pre-push gate.
logs: $L" "$(sed -n '/^integration: PARTIAL/,$p' <<<"$O")"
mkwg 0 "jobs=" "ctest=X64:integration.test-tra-qemu"
ri "${RUNENV[@]}" "$WG" -- -j2 --ci --logdir "$L" --for=x.c,y.c
same "PARTIAL: --ci, then --for's" \
    "integration: PARTIAL -- --ci: local-only tests were SKIPPED.
integration: PARTIAL -- --for: ran the 1 test(s) derived from x.c,y.c, not the suite." "$(partial)"

# ONE RUN PER TREE: the whole refusal, before anything else.
[[ -f "$OWNER" ]] && { OWNER_KEEP="$W/owner.keep"; cp -p "$OWNER" "$OWNER_KEEP"; }
OWNER_TOUCHED=1; mkdir -p "$(dirname "$OWNER")"
sleep 120 & BUSY_PID=$!
echo "$BUSY_PID" > "$OWNER"
ri -- -j2 --no-cache --logdir "$L" "${ONLY2[@]}"
expect "the tree is busy: all three lines" 2 "" \
    "run-integration: another ctest run (pid $BUSY_PID) is using $TREE
                 (owner record $OWNER). One run per tree at a time;
                 wait for it, or use the other arch's tree."
kill "$BUSY_PID" 2>/dev/null; wait "$BUSY_PID" 2>/dev/null; BUSY_PID=""
rm -f "$OWNER"
if [[ -n "$OWNER_KEEP" ]]; then mv -f "$OWNER_KEEP" "$OWNER"; OWNER_KEEP=""; fi
OWNER_TOUCHED=""

# A temporary file the LISTING cannot make (the same base, --list): its own
# refusal. As below, the first line is mktemp's.
ri TMPDIR="$W/no-such-dir" -- --list
same "no temporary file for the listing: refused, exit 2, nothing on stdout" \
    "rc=2 [] mktemp: | run-integration: cannot make a temporary file lines=2" \
    "rc=$RC [$O] $(head -1 <<<"$E" | cut -c1-8)| $(tail -1 <<<"$E") lines=$(wc -l <<<"$E")"
# A log directory that cannot be made. The line before the runner's is
# mktemp's own (coreutils' wording, not the runner's), so only its tool is
# pinned.
ri TMPDIR="$W/no-such-dir" -- -j2 --no-cache "${ONLY2[@]}"
same "no log directory: refused, exit 2, nothing on stdout" \
    "rc=2 [] mktemp: | run-integration: cannot make a log directory lines=2" \
    "rc=$RC [$O] $(head -1 <<<"$E" | cut -c1-8)| $(tail -1 <<<"$E") lines=$(wc -l <<<"$E")"

ri "${RUNENV[@]}" CHAR_CTEST=nobase -- -j2 --no-cache --logdir "$L" "${ONLY2[@]}"
expect "the temp base unreadable (ctest -N -V said nothing)" 2 "" \
    "run-integration: cannot read $TREE's temp-base fixture (integration.tmp-setup)
                 -- is the tree's integration registration broken? ctest -N -V says:
                     <nothing>"
ri "${RUNENV[@]}" CHAR_CTEST=badbase -- -j2 --no-cache --logdir "$L" "${ONLY2[@]}"
expect "the temp base unreadable (a command line with no setup arguments), quoted" 2 "" \
    "run-integration: cannot read $TREE's temp-base fixture (integration.tmp-setup)
                 -- is the tree's integration registration broken? ctest -N -V says:
                     5: Test command: /usr/bin/true"
ri "${RUNENV[@]}" CHAR_CTEST=drift -- -j2 --no-cache --logdir "$L" "${ONLY2[@]}"
expect "the registration's owner record drifted from the runner's" 2 "" \
    "run-integration: the registration's owner record (/elsewhere/.run-owner) is not the one
                 this script checked ($OWNER) -- the two have drifted."

# SIGNALS while ctest runs: the run taken down, the line, the exit by signal.
# SIGINT needs its default disposition back: a background job of a
# non-interactive shell starts with SIGINT ignored, and bash cannot trap a
# signal ignored on entry (env --default-signal undoes that).
sigrun() {   # sigrun SIG EXPECTED_RC
    local sig="$1" want="$2" rpid i got
    rm -f "$W/rec/started" "$W/rec/sleep.pid"
    env --default-signal=INT AXL_POOL_DEFAULT_SOCK="$W/none/pool.sock" RUN_INTEGRATION_DIR="$S" \
        "${RUNENV[@]}" CHAR_CTEST=sleep "$RI" -j2 --no-cache --logdir "$L" "${ONLY2[@]}" \
        > "$W/out" 2> "$W/err" &
    rpid=$!
    for ((i = 0; i < 150; i++)); do [[ -f "$W/rec/started" ]] && break; sleep 0.1; done
    sleep 0.3
    kill -"$sig" "$rpid" 2>/dev/null
    for ((i = 0; i < 200; i++)); do kill -0 "$rpid" 2>/dev/null || break; sleep 0.1; done
    kill -0 "$rpid" 2>/dev/null && { kill -9 "$rpid"; bad "SIG$sig: the runner did not exit within 20 s"; }
    wait "$rpid"; RC=$?
    O=$(cat "$W/out"); E=$(cat "$W/err")
    expect "SIG$sig during the run: the interrupted line, exit $want" "$want" "$(ctline "$L" 2)" \
        "run-integration: interrupted (SIG$sig) -- logs: $L"
    got=$(cat "$W/rec/sleep.pid" 2>/dev/null)
    if [[ -n "$got" ]] && ! kill -0 "$got" 2>/dev/null; then
        ok "SIG$sig: the run's ctest session was taken down"
    else
        bad "SIG$sig: the stand-in ctest's sleep (${got:-never started}) is still running"
        [[ -n "$got" ]] && kill "$got" 2>/dev/null
    fi
}
sigrun TERM 143
sigrun HUP 129
sigrun INT 130

# SIGNALS DURING THE TAKE-DOWN (ctest ignores TERM, so the take-down waits
# its 10 s before the KILL): the run is still taken down whole -- the session
# killed, the temp base and the owner record removed -- and one line and one
# exit, the LAST trap's: bash runs a signal's trap inside the one running
# (when two are pending at once, the lower-numbered trap starts first) and
# the innermost exits. Pinned against the bash body (P4 reviews).
multisig() {   # multisig WANT_SIG DELAY SIG... -- the SIGs DELAY s apart (0: at once)
    local want="$1" delay="$2" rpid i got s label
    shift 2
    label="SIG${*// /,SIG} (${delay}s apart)"
    rm -f "$W/rec/started" "$W/rec/stubborn.pid"
    rm -rf "$W/base2"
    [[ -f "$OWNER" ]] && { OWNER_KEEP="$W/owner.keep"; cp -p "$OWNER" "$OWNER_KEEP"; }
    OWNER_TOUCHED=1; mkdir -p "$(dirname "$OWNER")"
    env --default-signal=INT AXL_POOL_DEFAULT_SOCK="$W/none/pool.sock" RUN_INTEGRATION_DIR="$S" \
        "${RUNENV[@]}" CHAR_CTEST=stubborn CHAR_BASE="$W/base2" CHAR_OWNER="$OWNER" \
        "$RI" -j2 --no-cache --logdir "$L" "${ONLY2[@]}" > "$W/out" 2> "$W/err" &
    rpid=$!
    for ((i = 0; i < 150; i++)); do [[ -f "$W/rec/started" ]] && break; sleep 0.1; done
    sleep 0.3
    # DELAY 0 is AT ONCE, not merely back to back: two kills in a row can
    # land a handler apart on a loaded host (each order is then right, and
    # the check would flake). The runner is stopped while they are sent, so
    # it wakes with all of them pending.
    [[ "$delay" == 0 ]] && kill -STOP "$rpid" 2>/dev/null
    for s in "$@"; do
        kill -"$s" "$rpid" 2>/dev/null
        [[ "$delay" == 0 ]] || sleep "$delay"
    done
    [[ "$delay" == 0 ]] && kill -CONT "$rpid" 2>/dev/null
    for ((i = 0; i < 600; i++)); do kill -0 "$rpid" 2>/dev/null || break; sleep 0.1; done
    kill -0 "$rpid" 2>/dev/null && { kill -9 "$rpid"; bad "$label: the runner did not exit within 60 s"; }
    wait "$rpid"; RC=$?
    O=$(cat "$W/out"); E=$(cat "$W/err")
    local rc=143; case "$want" in INT) rc=130 ;; HUP) rc=129 ;; esac
    expect "$label during the take-down: SIG$want's line and exit ($rc)" \
        "$rc" "$(ctline "$L" 2)" "run-integration: interrupted (SIG$want) -- logs: $L"
    got=$(cat "$W/rec/stubborn.pid" 2>/dev/null)
    same "$label: the session KILLed, the temp base and the owner record removed" \
        "ctest gone|base gone|owner gone" \
        "$( { [[ -n "$got" ]] && ! kill -0 "$got" 2>/dev/null; } && echo "ctest gone" || echo "ctest ${got:-never started} alive")|$([[ -e "$W/base2" ]] && echo "base left" || echo "base gone")|$([[ -e "$OWNER" ]] && echo "owner left" || echo "owner gone")"
    [[ -n "$got" ]] && kill -9 "$got" 2>/dev/null
    rm -f "$OWNER"
    if [[ -n "$OWNER_KEEP" ]]; then mv -f "$OWNER_KEEP" "$OWNER"; OWNER_KEEP=""; fi
    OWNER_TOUCHED=""
}
multisig INT 1 TERM INT
multisig TERM 1 TERM TERM
multisig HUP 1 INT HUP
multisig HUP 1 TERM INT HUP
multisig INT 1 HUP TERM INT
multisig INT 1 TERM HUP INT
multisig TERM 1 INT HUP TERM
multisig TERM 0 TERM INT
multisig TERM 0 INT TERM

# An open descriptor the caller left ctest (a jobserver, a status fd):
# bash passed it through, so must the runner.
exec 7> "$W/fd7.held"
ri "${RUNENV[@]}" -- -j2 --no-cache --logdir "$L" "${ONLY2[@]}"
exec 7>&-
same "an inherited fd (7) reaches ctest" "rc=0 fd7=yes" "rc=$RC fd7=$(cat "$W/rec/fd7" 2>/dev/null)"
same "ctest starts with no signal blocked, INT and QUIT ignored" \
    "SigBlk: 0000000000000000|SigIgn: 0000000000000006" "$(paste -sd'|' "$W/rec/sigmask" 2>/dev/null)"

[[ $fail -eq 0 ]] && echo "run-integration characterisation: OK" \
    || { echo "run-integration characterisation: FAILED"; exit 1; }
