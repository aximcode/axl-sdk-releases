#!/bin/bash
# pool-cases-lib.sh -- what a test driving a Python cases script against real
# guests it starts itself shares: the arch, a scratch
# dir whose leftovers die with it, and the count of the cases' PASS/FAIL
# lines. (Written for the retired Python pool's own tests, deleted at the P7
# cutover; test-run-one-leftovers.sh still pins run_cases.)
#
# Each test keeps, in its own text, the two things a gate or the skip cache
# reads there: its `scripts/axl-build.sh` line (gate.check-test-meta matches
# it against `builds=`) and the literal "$PROJECT_DIR/test/pool/<x>.py" it
# runs (the cache keys on the paths a test names).
#
#   source "$SCRIPT_DIR/lib/pool-cases-lib.sh" "$@"   # TEST_ARCH, NATIVE
#   <the test's axl-build.sh line, FAILing on error>
#   pool_cases_setup <mktemp-tag> [--summary ERE] [--strict]   # PREFIX, WORK
#   run_cases python3 "$PROJECT_DIR/test/pool/x-cases.py" ...
#   pool_cases_result <name>                          # the summary; its status
#
# --summary ERE (default pool-cases) names the summary line a cases script
# prints last -- its absence is a crash, never silence. --strict also fails
# on an exception the cases' output shows (the service's asyncio only logs
# one, every case still passing). Arguments, not environment: an exported
# setting must not weaken a test that never asked for it.

source "$(dirname "${BASH_SOURCE[0]}")/../../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only
source "$(dirname "${BASH_SOURCE[0]}")/../../../scripts/axl-common.sh"   # axl_sock_path_check

export TEST_SKIP_RATCHET=1
TEST_ARCH="X64"
# Read from a copy, never shifted: sourced without arguments, `shift` would
# consume the CALLER's positional parameters.
_pool_args=("$@")
for ((_pool_i = 0; _pool_i < ${#_pool_args[@]}; _pool_i++)); do
    [[ "${_pool_args[_pool_i]}" == --arch ]] && TEST_ARCH="${_pool_args[_pool_i + 1]:-X64}"
done
unset _pool_args _pool_i
declare -A _POOL_NATIVE=([X64]=x64 [AARCH64]=aa64)
NATIVE="${_POOL_NATIVE[$TEST_ARCH]:-x64}"
POOL_CASES_SUMMARY=pool-cases
POOL_CASES_STRICT=0
# The Python pool is what this tests, so its own client: never the caller's
# AXL_POOL_CLI. A suite run with AXL_POOL_CLI=axlvmpool (the axlvmpool parity
# runs) otherwise drives the fake and private Python services here through
# the Rust client (test-pool-or-boot.sh, which says the same, failed 19
# checks that way).
unset AXL_POOL_CLI

PASS=0
FAIL=0
WORK=""

# pool_cases_setup TAG [--summary ERE] [--strict]: sets PREFIX (the build
# prefix), and WORK (axl-<TAG>.XXXXXXXX), removed on exit.
pool_cases_setup() {
    local tag="$1"
    shift
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --summary) POOL_CASES_SUMMARY="$2"; shift 2 ;;
            --strict) POOL_CASES_STRICT=1; shift ;;
            *) echo "  FAIL: pool_cases_setup: unknown argument $1"; exit 1 ;;
        esac
    done
    PREFIX="$("$PROJECT_DIR/scripts/build-prefix.sh" --abs "$NATIVE")"
    WORK="$(mktemp -d -t "axl-$tag.XXXXXXXX")"
    axl_trap_exit _pool_cases_cleanup
    # THE GUESTS' SOCKETS LIVE UNDER WORK, the deepest 69 bytes below it
    # (/<case dir, up to 17>/<16 hex key>/g<8 hex>/state/run/virtiofs.sock),
    # and sun_path holds 107. An overflow once surfaced as a guest that never
    # finished booting -- virtiofsd could not bind -- reported as a boot
    # timeout, which is what a too-long TMPDIR did to every pool test. The
    # pool now refuses such a state dir itself, by name (guest.py
    # check_sock_paths); this checks the whole budget once, up front, naming
    # TMPDIR, before any case has built anything.
    if ! axl_sock_path_check TMPDIR "$WORK" 69; then
        echo "  FAIL: the work dir $WORK is too long for its guests' UNIX sockets (TMPDIR=${TMPDIR:-/tmp})"
        exit 1
    fi
}

# Anything the cases left running (they assert there is none) dies before
# its directory goes: found by PATH, not by pids the cases recorded.
_pool_cases_cleanup() {
    local pid
    [[ -n "$WORK" ]] || return 0
    for pid in $(ps -eo pid=,args= | awk -v w="$WORK" '($2 ~ /qemu-system|^qemu-(x64|aa64)\/|virtiofsd/) && index($0, w) {print $1}'); do
        kill -9 "$pid" 2>/dev/null
    done
    rm -rf "$WORK"
}

# run_cases CMD...: run one cases script (600 s at most), show its lines but
# the summary AS THEY COME, and count its PASS/FAIL lines into PASS and FAIL.
# Streamed (unbuffered, through a file in WORK), never captured whole: a run
# killed from outside then shows the cases it finished, which names the one
# it was in. `--foreground` keeps the bound in the TEST's process group, so
# the runner's kill of that group reaches the cases too -- a plain `timeout`
# moves itself into a new group and ran on, cases and guests, beside the
# retry (test-run-one-leftovers.sh). The price: when the 600 s bound ITSELF
# expires, only the cases script is signalled, not its children -- the
# EXIT trap's sweep (qemu/virtiofsd under WORK) and, under the runner,
# run-one.sh's end_leftovers end what it started.
run_cases() {
    local out file
    file=$(mktemp "$WORK/.cases.XXXXXX")
    PYTHONUNBUFFERED=1 timeout --foreground 600 "$@" 2>&1 | tee "$file" \
        | grep --line-buffered -vE "^($POOL_CASES_SUMMARY):"
    out=$(< "$file")
    rm -f "$file"
    PASS=$((PASS + $(grep -c '^  PASS:' <<< "$out")))
    FAIL=$((FAIL + $(grep -c '^  FAIL:' <<< "$out")))
    # A crash before the summary is a failure, never silence.
    grep -qE "^($POOL_CASES_SUMMARY): " <<< "$out" || { echo "  FAIL: $2 printed no summary"; FAIL=$((FAIL + 1)); }
    if [[ "$POOL_CASES_STRICT" == 1 ]] \
            && grep -qE '^Traceback|Unhandled exception|socket\.send\(\) raised exception' <<< "$out"; then
        echo "  FAIL: $2 printed an unhandled exception"
        FAIL=$((FAIL + 1))
    fi
}

# pool_cases_result NAME: the test's summary line; 0 only with no failure
# and at least one pass.
pool_cases_result() {
    echo "$1 ($TEST_ARCH): $PASS passed, $FAIL failed"
    (( FAIL == 0 && PASS > 0 ))
}
