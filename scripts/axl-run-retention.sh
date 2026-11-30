# shellcheck shell=bash
# axl-run-retention.sh -- keep the newest N of a family of run directories.
#
#   axl_run_mark DIR              mark DIR as this tree's, owned by this process
#   axl_run_prune BASE FAMILY N [LEN]  keep the newest N of BASE/FAMILY.*
#                                 (LEN: only FAMILY.<LEN chars>, mktemp's shape)
#   axl_run_starttime PID         a process's start time (clock ticks since boot)
#
# The integration runner and verify.sh keep each run's logs for reading
# afterwards (test/integration/run-integration.sh: axl-runlog.*, 20 kept;
# scripts/verify.sh: axl-verify.*, 10 kept). Without a bound they piled up:
# 1334 runner logdirs and 78 verify dirs in /tmp in ten days.
#
# /tmp IS SHARED -- other worktrees, other Claude sessions, other projects --
# so a prune removes only what it can prove is a finished run of THIS tree:
#   - a directory carrying the marker (.axl-run) -- never one by name alone;
#   - whose marker names this tree (the checkout this file sits in);
#   - whose owner is gone. Alive means the pid exists AND started when the
#     marker recorded (/proc/PID/stat field 22): a reused pid is not the
#     owner, and a live run of another session is never pulled out from
#     under it.
#   - a real directory and a regular marker file, both this user's: a
#     symlink (to anywhere) is not a run, a FIFO posing as a marker is never
#     opened (it would block the read for good), and a copy someone made
#     under another name than mktemp's (LEN) is theirs.
# Newest first by the marker's mtime; the N newest stay whatever their
# owner, and a live run stays even past N.
#
# Sourced, never executed. Builtins and coreutils only: verify.sh and the
# runner both source it.

[[ -n "${_AXL_RUN_RETENTION_SOURCED:-}" ]] && return 0
_AXL_RUN_RETENTION_SOURCED=1
_AXL_RUN_TREE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"

axl_run_starttime() {
    local s IFS=$' \t\n'   # a caller's IFS would pick the wrong field
    s=$(cat "/proc/$1/stat" 2>/dev/null) || return 1
    s=${s##*) }   # past the comm field, which may hold spaces or ')'
    # shellcheck disable=SC2086  # word-split the remaining fields on purpose
    set -- $s
    printf '%s\n' "${20}"   # field 22 overall: 2 (pid, comm) were dropped
}

axl_run_mark() {
    printf 'tree=%s\npid=%s\nstart=%s\n' "$_AXL_RUN_TREE" "$$" "$(axl_run_starttime $$)" \
        > "$1/.axl-run"
}

# _axl_run_field FILE KEY -- KEY's value in a marker.
_axl_run_field() {
    local l
    while IFS= read -r l; do
        [[ "$l" == "$2="* ]] && { printf '%s\n' "${l#*=}"; return 0; }
    done < "$1"
    return 1
}

axl_run_prune() {
    local base="$1" family="$2" keep="$3" len="${4:-}" d m pid start i=0 rest
    local -a mine=()
    [[ -d "$base" && ! -L "$base" ]] || return 0
    # This tree's marked runs: walked as a glob, never by parsing ls (a
    # crafted name holding a newline would point the loop elsewhere).
    for d in "$base/$family".*; do
        rest="${d#"$base/$family".}"
        [[ -n "$len" && ${#rest} -ne $len ]] && continue
        [[ "$rest" == */* || "$rest" == *$'\n'* ]] && continue
        m="$d/.axl-run"
        [[ -d "$d" && ! -L "$d" && -O "$d" && -f "$m" && ! -L "$m" && -O "$m" ]] || continue
        [[ "$(_axl_run_field "$m" tree 2>/dev/null)" == "$_AXL_RUN_TREE" ]] || continue
        mine+=("$(stat -c '%Y' "$m") $d")
    done
    (( ${#mine[@]} )) || return 0
    while IFS= read -r d; do
        d="${d#* }"
        i=$((i + 1))
        (( i > keep )) || continue
        pid=$(_axl_run_field "$d/.axl-run" pid 2>/dev/null)
        start=$(_axl_run_field "$d/.axl-run" start 2>/dev/null)
        if [[ "$pid" =~ ^[0-9]+$ ]] && [[ "$(axl_run_starttime "$pid" 2>/dev/null)" == "$start" ]]; then
            continue   # its owner is still running
        fi
        rm -rf -- "$d"
    done < <(printf '%s\n' "${mine[@]}" | sort -rn -k1,1)
    return 0
}
