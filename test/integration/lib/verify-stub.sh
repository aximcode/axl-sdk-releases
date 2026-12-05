# shellcheck shell=bash
# lib/verify-stub.sh -- a STUB CHECKOUT that runs the REAL scripts/verify.sh
# host-only: no QEMU, no pool, no build, no CMake tree. Sourced by the verify
# characterisation self-tests (test-verify-*-selftest.sh), which pin verify's
# CURRENT behaviour for the Python port (docs/AXL-Test-Runner-Port-Design.md
# §7 P0; the unpinned items are docs/AXL-Test-Runner-Inventory-verify.md §8).
#
# WHY A COPY OF verify.sh, NOT THE TREE'S. verify.sh resolves its checkout from
# its own path ($SCRIPT_DIR/..), so a copy under a stub directory runs the
# real script against stub trees, stub tools and stub control files -- and a
# sabotage of the tree's verify.sh (scripts/sabotage.sh) reaches the copy,
# because every stub is built fresh from the tree's files.
#
#   vs_make_stub DIR
#       Build a stub checkout at DIR (any path, spaces and quotes included):
#       verify.sh and the scripts it sources, copied from the tree, and
#       scripts/axltest (verify.sh's body since the port) linked; and stubs
#       for everything verify calls out to:
#         bin/ctest      --show-only prints <tree>/stub-listing.json (fails
#                        with ctl/list-fail-<tree>); -N -V prints a tmp-setup
#                        "Test command:" when ctl/base-<tree> names a base
#                        (passing it --foreign with ctl/foreign-<tree>); a RUN
#                        records itself in ctl/<run>.rec and obeys ctl/<run>.*
#         bin/cmake      --version reports the pin; --preset records, then
#                        fails with ctl/cmake.rc or "configures" the tree
#         bin/python3    scripts/ctest-report.py: records its argv (one per
#                        line, ctl/report.argv), prints one line, exits
#                        ctl/report.rc (default 0) -- with ctl/report.sleep N,
#                        N s later, its pid in ctl/report.pid; anything else:
#                        the real one
#         bin/nproc      prints ctl/nproc (default 8); "fail": exits 1, silent
#         bin/selector   the AXL_AFFECTED_TESTS seam: prints ctl/sel-<ARCH>.out,
#                        exits ctl/sel.rc; each call's argv in ctl/sel.calls,
#                        its pid in ctl/sel.pid; with ctl/sel.sleep it only
#                        sleeps that long (a selector still deciding)
#         bin/which-gates  the AXL_WHICH_GATES seam: `jobs=` ctl/wg.jobs
#         test/integration/test-axl.sh  --list-apps (ctl/listapps.rc,
#                        ctl/listapps.empty), --list-apps-skipped (ctl/skipped.rc)
#       A run's knobs (RUN is x64, aa64 or qloop), each a file in ctl/:
#         <RUN>.sleep N     sleep N s (killable: `sleep & wait`)
#         <RUN>.rc N        exit N (default 0)
#         <RUN>.own         write its own pid to the tree's owner record, as
#                           the registration's tmp-setup fixture does
#         <RUN>.guest BASE  start a fake guest that escapes the session: a
#                           process whose comm is qemu-system-x86_64 and whose
#                           argv names BASE; its pid in ctl/<RUN>.guestpid
#         <RUN>.setup-ran   its JUnit (always written) says integration.tmp-setup
#                           ran; without it, status="notrun"
#         <RUN>.junit TXT   its whole JUnit file, instead
#         <RUN>.verdict TXT write the quiet slot's verdict file (qloop-logs/)
#         <RUN>.rmout       delete the run's own <RUN>-ctest.txt
#         <RUN>.rename      exec itself as alt/notctest (comm is not "ctest")
#         <RUN>.noterm      ignore SIGTERM (a ctest that will not go quietly)
#         <RUN>.files N     write N files into its log directory (a slow removal)
#         <RUN>.rmlogs      remove verify's whole log directory under it
#         <RUN>.handover    once its sleep ends, hand the tree to "another run":
#                           a detached sleep's pid in the owner record (and in
#                           ctl/<RUN>.handoverpid)
#       A tree listing (-N) records its SigBlk in ctl/sigblk-N-<tree>; the
#       report its own in ctl/report.sigblk, and ctl/report.selfkill SIG kills
#       it by SIG after its table, ctl/report.killparent "SIG DELAY" signals
#       its parent (verify) DELAY s after it exits.
#
#   vs_run DIR TMP OUT ARGS...
#       Run DIR's verify.sh with TMPDIR=TMP, stdout to OUT.out, stderr to
#       OUT.err; its status in VRC. The environment is hermetic: the stub bin
#       first on PATH, both seams, no stage, no git, no inherited CI.
#       VS_SDK_PREFIX names a stage instead; VS_PATH_PRE goes before the stub
#       bin on PATH. vs_spawn is the same in the background (its pid: VPID).
#
#   vs_norm DIR TMP FILE
#       FILE's text with DIR replaced by @R@ and TMP/axl-verify.XXXXXX by @O@.
#
#   vs_out_dir TMP
#       The one axl-verify.* directory under TMP (a run that kept its logs).

_VS_SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"

vs_make_stub() {
    local d="$1" v py
    v="$("$_VS_SRC/scripts/ci-cmake.sh" --version)" || return 1
    py="$(command -v python3)" || return 1
    mkdir -p "$d/scripts" "$d/test/integration/lib" "$d/cmake" "$d/include/axl" \
             "$d/bin" "$d/alt" "$d/ctl" || return 1
    cp "$_VS_SRC/scripts/verify.sh" "$_VS_SRC/scripts/axl-trap.sh" \
       "$_VS_SRC/scripts/axl-run-retention.sh" "$_VS_SRC/scripts/axl-cmake-pin.sh" \
       "$_VS_SRC/scripts/ci-cmake.sh" "$_VS_SRC/scripts/sdk-prefix.sh" "$d/scripts/" || return 1
    cp "$_VS_SRC/test/integration/lib/ctest-session.sh" \
       "$_VS_SRC/test/integration/lib/sdk-stage.sh" "$d/test/integration/lib/" || return 1
    # verify.sh is a shim over `scripts/axltest verify` (the runner port, P5):
    # the command LINKED, so the body is the tree's (a sabotage of it reaches
    # the stub) and the checkout it works in is the stub, a mirror of links.
    ln -s "$_VS_SRC/scripts/axltest" "$d/scripts/axltest" || return 1
    echo "/* stub */" > "$d/include/axl/axl.h"
    # Older than every registration below: the trees read as current.
    : > "$d/cmake/AxlIntegrationTests.cmake.in"
    touch -d '2000-01-01' "$d/cmake/AxlIntegrationTests.cmake.in"
    _vs_tree "$d/build/x64-debug" || return 1
    _vs_tree "$d/build/aa64-debug" || return 1
    _vs_listing_x64 > "$d/build/x64-debug/stub-listing.json"
    _vs_listing_aa64 > "$d/build/aa64-debug/stub-listing.json"

    cat > "$d/bin/ctest" <<'STUB'
#!/bin/bash
# Stub ctest: lists a tree from its stub-listing.json, answers the tmp-setup
# query from ctl/base-<tree>, and RUNS by recording itself in ctl/<run>.rec.
root="$(cd "$(dirname "$0")/.." && pwd)"
ctl="$root/ctl"
[[ "${1:-}" == --version ]] && { echo "ctest version @V@"; exit 0; }
td="" sel="" junit="" show=0 nmode=0
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do
    case "${args[i]}" in
        --test-dir) td="${args[i+1]}" ;;
        --tests-from-file) sel="${args[i+1]}" ;;
        --output-junit) junit="${args[i+1]}" ;;
        --show-only=json-v1) show=1 ;;
        -N) nmode=1 ;;
    esac
done
tn="$(basename "$td")"
if (( show )); then
    [[ -f "$ctl/list-fail-$tn" ]] && exit 1
    cat "$td/stub-listing.json"
    exit 0
fi
if (( nmode )); then
    grep '^SigBlk:' "/proc/$$/status" > "$ctl/sigblk-N-$tn"
    if [[ -f "$ctl/base-$tn" ]]; then
        fx=""; [[ -f "$ctl/foreign-$tn" ]] && fx=' "--foreign"'
        printf '399: Test command: /usr/bin/bash "%s" "setup" "%s" "%s"%s\n' \
            "$root/test/integration/lib/ctest-tmpbase.sh" "$(cat "$ctl/base-$tn")" \
            "$td/integration-logs/.run-owner" "$fx"
    fi
    exit 0
fi
run="$(basename "$sel")"; run="${run%-selected.txt}"
if [[ -f "$ctl/$run.rename" && "$(cat /proc/$$/comm)" == ctest ]]; then
    exec "$root/alt/notctest" "$@"
fi
rec="$ctl/$run.rec"
# TERM ignored BEFORE the record is written: a test that waits for the
# record's pid= and then TERMs the run (the grace case) must not reach this
# process before it ignores TERM -- under load it did, and the "will not go
# quietly" ctest died at once.
[[ -f "$ctl/$run.noterm" ]] && trap '' TERM
{
    echo "start=$(date +%s.%N)"
    echo "pid=$$"
    echo "sid=$(ps -o sid= -p $$ | tr -d ' ')"
    echo "comm=$(cat /proc/$$/comm)"
    echo "parent=$(cat /proc/$PPID/comm)"
    for a in "$@"; do printf 'arg=%q\n' "$a"; done
    printf 'env AXL_PREP_TESTS=%q\n' "${AXL_PREP_TESTS-<unset>}"
    printf 'env AXL_IT_POOL=%q\n' "${AXL_IT_POOL-<unset>}"
    printf 'env AXL_IT_LOGDIR=%q\n' "${AXL_IT_LOGDIR-<unset>}"
    printf 'selected=%s\n' "$(paste -sd' ' "$sel")"
    # The run settings it was handed, by name (what was scrubbed is absent).
    printf 'axlenv=%s\n' "$(compgen -e | grep -E '^(AXL_(IT|PREP|ONE|UNIT)_|AXL_TEST_CACHE$|TEST_)' | sort | paste -sd' ')"
} > "$rec"
[[ -f "$ctl/$run.own" ]] && echo "$$" > "$td/integration-logs/.run-owner"
if [[ -f "$ctl/$run.guest" ]]; then
    setsid "$root/alt/qemu-system-x86_64" -c 'sleep 60; :' qemu "$(cat "$ctl/$run.guest")/disk.img" \
        > /dev/null 2>&1 < /dev/null &
    echo "$!" > "$ctl/$run.guestpid"
fi
if [[ -n "$junit" ]]; then   # a JUnit always; its tmp-setup ran only when told
    st=notrun; [[ -f "$ctl/$run.setup-ran" ]] && st=run
    printf '<testsuite><testcase name="integration.tmp-setup" status="%s"/></testsuite>\n' "$st" > "$junit"
    [[ -f "$ctl/$run.junit" ]] && cat "$ctl/$run.junit" > "$junit"
fi
if [[ -f "$ctl/$run.verdict" ]]; then
    mkdir -p "$td/qloop-logs"
    cat "$ctl/$run.verdict" > "$td/qloop-logs/qloop-verdict.txt"
fi
echo "stub ctest output for $run"
echo "  the second line of $run's output"
[[ -f "$ctl/$run.rmout" ]] && rm -f "$(dirname "$sel")/$run-ctest.txt"
if [[ -f "$ctl/$run.files" ]]; then   # N files in its log directory
    mkdir -p "$AXL_IT_LOGDIR/many"
    (cd "$AXL_IT_LOGDIR/many" && seq 1 "$(cat "$ctl/$run.files")" | xargs touch)
fi
[[ -f "$ctl/$run.rmlogs" ]] && rm -rf "$(dirname "$sel")"
if [[ -f "$ctl/$run.sleep" ]]; then
    sleep "$(cat "$ctl/$run.sleep")" &
    # A TERM that is ignored must not end the wait either: wait again.
    while ! wait "$!"; do kill -0 "$!" 2>/dev/null || break; done
fi
if [[ -f "$ctl/$run.handover" ]]; then   # another run claims the tree now
    setsid sleep 60 > /dev/null 2>&1 < /dev/null &
    echo "$!" > "$ctl/$run.handoverpid"
    echo "$!" > "$td/integration-logs/.run-owner"
fi
echo "end=$(date +%s.%N)" >> "$rec"
exit "$(cat "$ctl/$run.rc" 2>/dev/null || echo 0)"
STUB
    sed -i "s/@V@/$v/" "$d/bin/ctest"

    cat > "$d/bin/cmake" <<'STUB'
#!/bin/bash
# Stub cmake: reports the pinned version; a configure records its argv and
# fails with ctl/cmake.rc, or writes the preset's tree's registration.
root="$(cd "$(dirname "$0")/.." && pwd)"
[[ "${1:-}" == --version ]] && { echo "cmake version @V@"; exit 0; }
printf '%s\n' "$*" >> "$root/ctl/cmake.calls"
echo "stub cmake: configuring $*"
if [[ -f "$root/ctl/cmake.rc" ]]; then
    echo "stub cmake: CMake Error: the stub was told to fail"
    exit "$(cat "$root/ctl/cmake.rc")"
fi
preset="${*: -1}"
mkdir -p "$PWD/build/$preset"
: > "$PWD/build/$preset/CTestTestfile.cmake"
: > "$PWD/build/$preset/axl-integration-ctest.cmake"
STUB
    sed -i "s/@V@/$v/" "$d/bin/cmake"

    cat > "$d/bin/python3" <<STUB
#!/bin/bash
# Stub python3: the report alone is stubbed (it records its argv); anything
# else is the real interpreter.
if [[ "\${1:-}" == */scripts/ctest-report.py ]]; then
    root="\$(cd "\$(dirname "\$0")/.." && pwd)"
    shift
    printf '%s\n' "\$@" > "\$root/ctl/report.argv"
    grep '^SigBlk:' "/proc/\$\$/status" > "\$root/ctl/report.sigblk"
    if [[ -f "\$root/ctl/report.sleep" ]]; then
        echo "\$\$" > "\$root/ctl/report.pid"
        sleep "\$(cat "\$root/ctl/report.sleep")"
    fi
    echo "stub report: the table"
    if [[ -f "\$root/ctl/report.killparent" ]]; then
        read -r ksig kdelay < "\$root/ctl/report.killparent"
        ( sleep "\$kdelay"; kill -"\$ksig" "\$PPID" ) > /dev/null 2>&1 < /dev/null &
    fi
    [[ -f "\$root/ctl/report.selfkill" ]] && kill -"\$(cat "\$root/ctl/report.selfkill")" "\$\$"
    exit "\$(cat "\$root/ctl/report.rc" 2>/dev/null || echo 0)"
fi
exec "$py" "\$@"
STUB

    cat > "$d/bin/nproc" <<'STUB'
#!/bin/bash
root="$(cd "$(dirname "$0")/.." && pwd)"
n="$(cat "$root/ctl/nproc" 2>/dev/null || echo 8)"
[[ "$n" == fail ]] && exit 1
echo "$n"
STUB

    cat > "$d/bin/selector" <<'STUB'
#!/bin/bash
# Stub affected-tests.py (--format=ctest): ctl/sel-<ARCH>.out, ctl/sel.rc.
root="$(cd "$(dirname "$0")/.." && pwd)"
arch=""
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do [[ "${args[i]}" == --arch ]] && arch="${args[i+1]}"; done
printf '%s\n' "$*" >> "$root/ctl/sel.calls"
echo "$$" > "$root/ctl/sel.pid"
[[ -f "$root/ctl/sel.sleep" ]] && exec sleep "$(cat "$root/ctl/sel.sleep")"
cat "$root/ctl/sel-$arch.out" 2>/dev/null
exit "$(cat "$root/ctl/sel.rc" 2>/dev/null || echo 0)"
STUB

    cat > "$d/bin/which-gates" <<'STUB'
#!/bin/bash
root="$(cd "$(dirname "$0")/.." && pwd)"
echo "cover=stub"
echo "jobs=$(cat "$root/ctl/wg.jobs" 2>/dev/null)"
STUB

    cat > "$d/test/integration/test-axl.sh" <<'STUB'
#!/bin/bash
# Stub test-axl.sh: the two lists verify validates --apps against.
root="$(cd "$(dirname "$0")/../.." && pwd)"
case "${1:-}" in
    --list-apps)
        [[ -f "$root/ctl/listapps.rc" ]] && exit "$(cat "$root/ctl/listapps.rc")"
        [[ -f "$root/ctl/listapps.empty" ]] && exit 0
        printf '%s\n' AxlTestAlpha AxlTestBeta AxlTestGamma ;;
    --list-apps-skipped)
        [[ -f "$root/ctl/skipped.rc" ]] && exit "$(cat "$root/ctl/skipped.rc")"
        printf '%s\n' AxlTestOmitted ;;
    *) echo "stub test-axl.sh: unexpected $*" >&2; exit 2 ;;
esac
STUB
    chmod +x "$d/bin/"* "$d/test/integration/test-axl.sh"
    ln -s ../bin/ctest "$d/alt/notctest"
    ln -s "$(command -v bash)" "$d/alt/qemu-system-x86_64"
}

_vs_tree() {   # a configured tree: registration current, no owner, no cache
    mkdir -p "$1/integration-logs" || return 1
    : > "$1/CTestTestfile.cmake"
    : > "$1/axl-integration-ctest.cmake"
}

# The listings: what `ctest --show-only=json-v1` says each tree registers --
# the shape verify's jq reads (.tests[].name, .properties[] LABELS /
# ENVIRONMENT / FIXTURES_*, .command).
_vs_test() {   # NAME [LABEL...] -> one test object
    local n="$1" l
    shift
    l=$(printf '"%s",' "$@"); l="[${l%,}]"
    (( $# )) || l="[]"
    printf '{"name":"%s","command":["/bin/true"],"properties":[{"name":"LABELS","value":%s}]}' "$n" "$l"
}
_vs_listing() {   # TEST-OBJECT... -> a listing
    local IFS=,
    printf '{"kind":"ctestInfo","tests":[%s]}\n' "$*"
}
_vs_listing_x64() {
    _vs_listing "$(_vs_test unit.one-boot verify:x64)" "$(_vs_test unit.AxlTestAlpha)" \
        "$(_vs_test unit.AxlTestBeta)" "$(_vs_test unit-mp.AxlTestAlpha)" \
        "$(_vs_test unit.inventory)" "$(_vs_test gate.lint verify:lint)" \
        "$(_vs_test gate.docs verify:docs)" "$(_vs_test gate.check-ascii verify:gates)" \
        "$(_vs_test gate.check-nx verify:imggates artifact)" "$(_vs_test gate.qloop)" \
        "$(_vs_test integration.test-foo)" "$(_vs_test integration.test-bar)" \
        "$(_vs_test pytest.tools/test_tools.py)"
}
_vs_listing_aa64() {
    _vs_listing "$(_vs_test unit.one-boot verify:aa64)" "$(_vs_test unit.AxlTestAlpha)" \
        "$(_vs_test unit.AxlTestBeta)" "$(_vs_test unit.inventory)" \
        "$(_vs_test gate.check-ascii verify:gates)" \
        "$(_vs_test gate.check-nx verify:imggates artifact)" \
        "$(_vs_test integration.test-foo)"
}

vs_run() {   # vs_run DIR TMP OUT ARGS...
    local d="$1" t="$2" o="$3"
    shift 3
    mkdir -p "$t"
    PATH="${VS_PATH_PRE:+$VS_PATH_PRE:}$d/bin:$PATH" TMPDIR="$t" \
        AXL_SDK_PREFIX="${VS_SDK_PREFIX:-/nonexistent/axl-verify-stub-no-stage}" \
        AXL_WHICH_GATES="$d/bin/which-gates" AXL_AFFECTED_TESTS="$d/bin/selector" \
        GIT_DIR=/nonexistent/axl-verify-stub-no-git \
        "$d/scripts/verify.sh" "$@" > "$o.out" 2> "$o.err"
    VRC=$?
}

vs_spawn() {   # vs_spawn DIR TMP OUT ARGS... -> as vs_run, in the background: VPID
    # verify starts with SIGINT at its DEFAULT, as a terminal's Ctrl-C finds
    # it: an asynchronous command of a shell without job control IGNORES
    # SIGINT, and verify (like the bash it ports) leaves a signal ignored at
    # entry ignored -- its INT handler would never run. `set -m` used to undo
    # that, but only the ignore THIS shell adds: a caller that itself started
    # with SIGINT ignored (a background job, as run-selftests.sh runs every
    # self-test, under a timeout that leaves the disposition alone -- uutils
    # timeout, Ubuntu 26.04's coreutils; GNU timeout resets it by accident)
    # hands that on to every child, and every SIGINT case failed.
    # env --default-signal sets the disposition whatever was inherited.
    local d="$1" t="$2" o="$3"
    shift 3
    mkdir -p "$t"
    PATH="${VS_PATH_PRE:+$VS_PATH_PRE:}$d/bin:$PATH" TMPDIR="$t" \
        AXL_SDK_PREFIX="${VS_SDK_PREFIX:-/nonexistent/axl-verify-stub-no-stage}" \
        AXL_WHICH_GATES="$d/bin/which-gates" AXL_AFFECTED_TESTS="$d/bin/selector" \
        GIT_DIR=/nonexistent/axl-verify-stub-no-git \
        env --default-signal=INT "$d/scripts/verify.sh" "$@" > "$o.out" 2> "$o.err" &
    VPID=$!
}

vs_norm() {   # vs_norm DIR TMP FILE -> FILE's text, DIR as @R@, OUT as @O@
    local s
    s=$(cat "$3")
    s="${s//"$2/axl-verify."??????/@O@}"
    s="${s//"$1"/@R@}"
    printf '%s' "$s"
}

vs_out_dir() {   # vs_out_dir TMP -> the one axl-verify.* under it
    local m=("$1"/axl-verify.*)
    (( ${#m[@]} == 1 )) && [[ -d "${m[0]}" ]] && printf '%s' "${m[0]}"
}
