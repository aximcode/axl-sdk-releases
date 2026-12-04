#!/bin/bash
# lib/private-tree.sh -- a harness self-test's PRIVATE project, so several
# self-tests that drive the runner and ctest can run at once
# (scripts/run-selftests.sh runs them in parallel). Sourced; defines one
# function.
#
#   private_project DIR [PRESET...]
#                         makes DIR a project the runner treats as its own
#                         when run from DIR/test/integration: every checkout
#                         entry a symlink to this checkout, and a FRESHLY
#                         CONFIGURED tree of its own per PRESET (default both
#                         debug presets, configure only, side by side: ~6 s,
#                         ~14 MB, nothing built). Prints DIR's x64 tree; on a
#                         failed configure, says why and returns 1.
#
# Why a configured tree and not a symlink farm of the real one: what a run
# writes is the TREE's -- ctest's Testing/, the registration's integration-logs*
# (owner record, discovery cache), its resource spec -- and the registration
# bakes its tree's path in at configure time. A farm still wrote all of that
# into the real tree, and a reconfigure (which the runner's own self-test
# provokes on purpose) would write CMakeCache.txt through the farm's link.
# A tree configured here is private by construction -- and NO tree may be a
# link: the runner's aa64 cases reconfigured a linked build/aa64-debug through
# its link (2026-12-01), rewriting the real tree's CMakeCache.txt with this
# project's temporary paths.
# shellcheck source=../../../scripts/axl-trap.sh
source "$(dirname "${BASH_SOURCE[0]}")/../../../scripts/axl-trap.sh"   # axl_trap_cleanup; functions only
private_project() {   # private_project DIR [PRESET...]
    local dir=$1 real e
    shift
    local presets=("$@")
    (( ${#presets[@]} )) || presets=(x64-debug aa64-debug)
    real="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
    mkdir -p "$dir/build" || return 1
    for e in "$real"/* "$real"/.[!.]*; do
        [[ -e "$e" && "${e##*/}" != build ]] && ln -s "$e" "$dir/${e##*/}"
    done
    local preset pids=() bad=0
    for preset in "${presets[@]}"; do
        # shellcheck source=../../../scripts/axl-cmake-pin.sh
        (cd "$real" && source scripts/axl-cmake-pin.sh && axl_use_pinned_cmake \
             && cmake --preset "$preset" -B "$dir/build/$preset") > "$dir/build/$preset.log" 2>&1 &
        pids+=($!)
    done
    for preset in "${presets[@]}"; do
        if ! wait "${pids[0]}"; then
            echo "private_project: configuring $dir/build/$preset failed:" >&2
            tail -5 "$dir/build/$preset.log" >&2
            bad=1
        fi
        pids=("${pids[@]:1}")
    done
    (( bad == 0 )) || return 1
    echo "$dir/build/x64-debug"
}

#   private_reexec SCRIPT ARGS...
#                         at the top of a self-test: unless already in one,
#                         make a private project, run SCRIPT again from inside
#                         it (so its $PROJECT_DIR/build/x64-debug is the
#                         private tree, with no edit to its body), remove the
#                         project and exit with SCRIPT's status. Returns only
#                         inside the private project. PRIVATE_PRESETS (an
#                         array, set by the caller first) names the presets to
#                         configure: a script that reads one tree should not
#                         pay for two.
PRIVATE_PRESETS=()
private_reexec() {   # private_reexec "$0" "$@"
    [[ -n "${AXL_PRIVATE_PROJECT:-}" ]] && return 0
    local script=$1 work rc
    shift
    work=$(mktemp -d -t axl-private-project.XXXXXXXX) || exit 2
    # A signal ends this shell too: the project goes with it.
    axl_trap_cleanup "rm -rf '$work'"
    if ! private_project "$work/proj" "${PRIVATE_PRESETS[@]}" > /dev/null; then
        exit 2
    fi
    AXL_PRIVATE_PROJECT="$work/proj" "$work/proj/test/integration/${script##*/}" "$@"
    rc=$?
    exit "$rc"
}
