#!/bin/bash
# test-meta: arch=none needs=cmake,ninja,ccache est=45 cpu=8 local-only=0
# test-cmake-ccache.sh -- the CMake build compiles through ccache, and a cached
# build is the SAME build.
#
# WHAT IS PINNED (cmake/AxlCcache.cmake):
#
#   - AXL_CCACHE=AUTO (the default) with ccache present puts it in front of
#     every C and C++ compile, and a rebuild after a clean is served from the
#     cache: every compile a HIT, none a miss. "ccache is configured" is not the
#     claim -- a launcher that never hits costs time and saves none.
#   - The cached build's images are BYTE-IDENTICAL to the cold build's. A cache
#     that returns a different object is a wrong build, however fast.
#   - compile_commands.json names the compiler, not ccache: clang-tidy and
#     scripts/cmake-parity.py read that database, and both would see `ccache`
#     as the compiler.
#   - AXL_CCACHE=OFF puts no launcher in build.ninja -- the CONTROL that shows
#     the launcher check below can see a launcher at all.
#   - AXL_CCACHE=ON with no ccache to be found FAILS the configure: asked for
#     and silently absent is the failure this tree is arranged against. AUTO
#     with none found configures without it.
#
# A private CCACHE_DIR, so the hit counts are this test's own and the user's
# cache is neither read nor filled.
#
# Host-only: no QEMU.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"
# `cmake --preset` reads CMakePresets.json from the cwd: run from the tree,
# whatever the caller's cwd (under ctest it was the build tree).
cd "$PROJECT_DIR" || exit 1
# shellcheck source=/dev/null
source "$SCRIPT_DIR/common-test.sh"
# The CMake CI and the release use, run alone or under the suite
# (scripts/axl-cmake-pin.sh): a local pass must be the one CI would see.
source "$PROJECT_DIR/scripts/axl-cmake-pin.sh"
axl_use_pinned_cmake || exit 1
set +e
set -uo pipefail
export TEST_SKIP_RATCHET=1

echo "=== CMake build through ccache ==="
echo ""

for t in cmake ninja ccache; do
    command -v "$t" >/dev/null || { echo "SKIP: $t not installed"; exit 77; }
done
# --print-stats, which the hit counts are read from, is ccache 4.
CCACHE_MAJOR="$(ccache --version | awk 'NR == 1 { split($3, v, "."); print v[1] }')"
if [[ ! "$CCACHE_MAJOR" =~ ^[0-9]+$ || "$CCACHE_MAJOR" -lt 4 ]]; then
    echo "SKIP: ccache 4 or later needed (found: $(ccache --version | head -1))"
    exit 77
fi

# The developer's own launcher and ccache switches would decide the result.
unset CMAKE_C_COMPILER_LAUNCHER CMAKE_CXX_COMPILER_LAUNCHER CCACHE_DISABLE CCACHE_RECACHE
WORK="$(mktemp -d -t axl-cclaunch.XXXXXXXX)"; axl_trap_exit 'wait; rm -rf "$WORK"'
export CCACHE_DIR="$WORK/cache"
B="$WORK/on"
# The launcher is matched by its RESOLVED PATH, never the bare word: build.ninja
# is full of absolute paths, and any of them may contain "ccache".
CCACHE_BIN="$(command -v ccache)"

# ccstat <key>: one counter from `ccache --print-stats` (tab-separated).
ccstat() { ccache --print-stats | awk -F'\t' -v k="$1" '$1 == k { print $2 }'; }
# Sorted "<sha256>  <relative path>" of every image in a tree.
images() { (cd "$1" && find . -name '*.efi' -type f -print0 | sort -z | xargs -0 sha256sum); }

if ! cmake --preset x64-debug -B "$B" -DAXL_CCACHE=AUTO >"$WORK/cfg.log" 2>&1; then
    test_host_fail "AUTO configures with ccache present"
    tail -5 "$WORK/cfg.log" | sed 's/^/      /'
    test_host_summary "cmake-ccache"; exit
fi
test_host_pass "AUTO configures with ccache present"

if grep -qF "$CCACHE_BIN" "$B/build.ninja"; then
    test_host_pass "AUTO puts ccache in front of the compiles"
else
    test_host_fail "AUTO puts ccache in front of the compiles"
fi

# The C/C++ compiles the tree declares -- what every warm compile must hit.
NCOMP="$(grep -cE '"file": ".*\.(c|cpp)"' "$B/compile_commands.json")"
if grep -q '"command": "[^"]*ccache' "$B/compile_commands.json"; then
    test_host_fail "compile_commands.json names the compiler, not ccache"
else
    test_host_pass "compile_commands.json names the compiler, not ccache ($NCOMP C/C++ entries)"
fi

if ! cmake --build "$B" >"$WORK/cold.log" 2>&1; then
    test_host_fail "the cold build succeeds"
    tail -5 "$WORK/cold.log" | sed 's/^/      /'
    test_host_summary "cmake-ccache"; exit
fi
images "$B" >"$WORK/cold.sums"
NIMG="$(wc -l <"$WORK/cold.sums")"
test_host_pass "the cold build succeeds ($NIMG images)"

ninja -C "$B" -t clean >/dev/null
ccache -z >/dev/null
cmake --build "$B" >"$WORK/warm.log" 2>&1 || test_host_fail "the warm build succeeds"
images "$B" >"$WORK/warm.sums"

HITS=$(( $(ccstat direct_cache_hit) + $(ccstat preprocessed_cache_hit) ))
MISS="$(ccstat cache_miss)"
if [[ "$NCOMP" -gt 0 && "$HITS" -ge "$NCOMP" && "$MISS" -eq 0 ]]; then
    test_host_pass "a rebuild after a clean is served from the cache ($HITS hits, 0 misses, $NCOMP compiles)"
else
    test_host_fail "a rebuild after a clean is served from the cache ($HITS hits, $MISS misses, $NCOMP compiles)"
fi

if [[ "$NIMG" -gt 0 ]] && cmp -s "$WORK/cold.sums" "$WORK/warm.sums"; then
    test_host_pass "the cached build's $NIMG images are byte-identical to the cold build's"
else
    test_host_fail "the cached build's images are byte-identical to the cold build's"
    diff "$WORK/cold.sums" "$WORK/warm.sums" | head -5 | sed 's/^/      /'
fi

# The configure-only checks, each a tree of its own, so they run side by side
# (six of them are full configures of ~4 s). cfg leaves <name>.log and <name>.rc.
cfg() {   # <name> <cmake -D arguments>...
    local n="$1"; shift
    cmake --preset x64-debug -B "$WORK/$n" "$@" >"$WORK/$n.log" 2>&1
    echo $? >"$WORK/$n.rc"
}
cfg_ok() { [[ "$(cat "$WORK/$1.rc" 2>/dev/null)" == 0 ]]; }
# A path no build line names otherwise; configure does not run it.
OTHER=/nonexistent/axl-test-launcher/sccache
cfg off -DAXL_CCACHE=OFF &
CMAKE_C_COMPILER_LAUNCHER="$CCACHE_BIN" CMAKE_CXX_COMPILER_LAUNCHER="$CCACHE_BIN" \
    cfg off-env -DAXL_CCACHE=OFF &
cfg user -DAXL_CCACHE=AUTO -DCMAKE_C_COMPILER_LAUNCHER="$OTHER" -DCMAKE_CXX_COMPILER_LAUNCHER="$OTHER" &
cfg user-on -DAXL_CCACHE=ON -DCMAKE_C_COMPILER_LAUNCHER="$OTHER" &
cfg user-cc -DAXL_CCACHE=ON -DAXL_CCACHE_PROGRAM=/nonexistent/ccache \
    -DCMAKE_C_COMPILER_LAUNCHER="$CCACHE_BIN" -DCMAKE_CXX_COMPILER_LAUNCHER="$CCACHE_BIN" &
cfg stale -DAXL_CCACHE=AUTO -DAXL_CCACHE_PROGRAM=/nonexistent/ccache -D_AXL_CCACHE_FOUND=/nonexistent/ccache &
cfg on-missing -DAXL_CCACHE=ON -DAXL_CCACHE_PROGRAM=/nonexistent/ccache &
cfg auto-missing -DAXL_CCACHE=AUTO -DAXL_CCACHE_PROGRAM=/nonexistent/ccache &
wait

# names/without/keeps: it configured, and build.ninja's launcher is as wanted.
# refused: the configure FAILED (an .rc that is not 0, never a missing one),
# its log naming the text.
judge() {   # <label> <log name> <command>...
    local label="$1" log="$2"; shift 2
    if "$@"; then
        test_host_pass "$label"
    else
        test_host_fail "$label"
        tail -5 "$WORK/$log.log" | sed 's/^/      /'
    fi
}
names()   { cfg_ok "$1" && grep -qF "$2" "$WORK/$1/build.ninja"; }
without() { cfg_ok "$1" && [[ -s "$WORK/$1/build.ninja" ]] && ! grep -qF "$CCACHE_BIN" "$WORK/$1/build.ninja"; }
keeps()   { names "$1" "$2" && without "$1"; }
refused() { [[ "$(cat "$WORK/$1.rc" 2>/dev/null)" =~ ^[1-9][0-9]*$ ]] && grep -q "$2" "$WORK/$1.log"; }

# The control: the same check over a tree with the launcher OFF must see none.
judge "OFF puts no launcher in build.ninja" off without off
# CMake (3.17+) seeds CMAKE_<LANG>_COMPILER_LAUNCHER from the environment
# variable of the same name, so OFF must clear it rather than merely not set it.
judge "OFF wins over a launcher exported in the environment" off-env without off-env
# A launcher the user chose is theirs: AUTO leaves it in place, and ON, which
# cannot have both, refuses to configure.
judge "AUTO keeps a launcher the user set" user keeps user "$OTHER"
judge "ON with another launcher set fails the configure, naming it" user-on refused user-on CMAKE_C_COMPILER_LAUNCHER
# A ccache the user named as the launcher IS the ccache, even where the
# search would not find one: ON accepts it.
judge "ON accepts a ccache named as the launcher" user-cc names user-cc "$CCACHE_BIN"
# A path find_program cached that has since gone (ccache moved or upgraded to
# another prefix) is searched for again, not reported as "none found". The
# internal record of what the search found stands in for the earlier configure.
judge "a cached ccache path that has gone is searched for again" stale names stale "$CCACHE_BIN"
# Asked for and not found. A program path that does not exist stands in for a
# host without ccache: the tool itself lives beside python3 and the compilers
# in /usr/bin, so hiding the directory would hide them too.
judge "ON with no ccache fails the configure, naming AXL_CCACHE=ON" on-missing refused on-missing 'AXL_CCACHE=ON'
judge "AUTO with no ccache configures without it" auto-missing without auto-missing

echo ""
test_host_summary "cmake-ccache"
