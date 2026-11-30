# shellcheck shell=bash
# axl-trap.sh -- the EXIT trap and signal helpers, alone: axl_trap_exit,
# axl_trap_cleanup, axl_exit_on_signal, axl_die_by_signal, axl_exit_trap_cmd,
# and axl_rm_tree, the removal a cleanup runs.
#
# SELF-CONTAINED AND WITHOUT SIDE EFFECTS: sourcing it defines functions (and
# its own source guard) and nothing else -- no trap, no subshell. axl-common.sh sources it,
# so every harness script has it; a standalone script that needs only a safe
# EXIT trap sources THIS, not the whole harness library (its colours, CPU and
# port defaults and AXL_DIR). Builtins only, so it runs wherever bash does --
# but for axl_rm_tree, which needs chmod, find, stat and rm.

# Source guard -- safe to source multiple times
[[ -n "${_AXL_TRAP_SH_SOURCED:-}" ]] && return 0
_AXL_TRAP_SH_SOURCED=1

# --------------------------------------------------------------------------
# axl_trap_cleanup / axl_exit_on_signal / axl_die_by_signal — a signal ENDS
# the script, and runs its cleanup on the way
#
#   axl_trap_cleanup 'rm -rf "$WORK"'  # EXIT trap + INT/TERM handlers
#   axl_trap_cleanup 'rm -rf "$D"' INT TERM HUP    # choose the signals
#   axl_trap_exit 'rm -rf "$OTHER"'    # replacing the EXIT trap later is
#                                      # fine: handlers read it on arrival
#
# THE EXIT TRAP IS ITS SETTER'S ALONE (axl_trap_exit). A child bash has just
# forked still holds the parent's traps until it resets them, and a signal
# that reaches it in that window runs the PARENT's EXIT trap -- in the child
# (bash 5.2: about half of `( cmd ) & kill -TERM $!` pairs; and a child that
# inherited axl_die_by_signal as a handler evals the same command through
# axl_exit_trap_cmd). A run-qemu.sh that TERMed its just-started phase watcher
# had that watcher remove the run's temp dir while the run went on (CI,
# 2026-11-15, under load). So axl_trap_exit makes the command conditional on
# $BASHPID being the process that set it; a child running it does nothing.
# A bare `trap CMD EXIT` has no such guard: use axl_trap_exit, and plain
# `trap` only to restore a command captured with axl_exit_trap_cmd (it
# carries its own guard) or to clear one (`trap - EXIT`).
# gate.check-exit-trap (scripts/check-exit-trap.py) fails a bare one.
#
# THE SHAPE THIS REPLACES, and why it is wrong: `trap cleanup EXIT INT TERM`.
# A bash trap handler that does not exit RESUMES the script where the signal
# interrupted it, so a `timeout` kill ran the cleanup (deleting the script's
# own work dir) and then carried on running against the deleted files. In a
# test that meant polling a deleted serial log until its wait expired and then
# reporting a verdict -- CI read "the event loop never reached its deadline --
# it is wedged" for a test the runner had killed.
#
# THE OBVIOUS FIX IS ALSO WRONG: re-raise the signal with its default action
# and trust bash to run the EXIT trap on the way out. It does that for a
# signal that was never trapped -- but a signal trapped BEFORE any EXIT trap
# existed has SIG_DFL recorded as its original disposition, so `trap - TERM;
# kill -TERM $$` kills the shell outright and skips every EXIT trap (measured,
# bash 5.2). So the handler runs the EXIT trap ITSELF, clears it so it cannot
# run twice, and only then dies by the signal -- whose death, not an exit
# status, is what a caller waiting on Ctrl-C needs to see.
#
# It reads the EXIT trap at signal time, so a script may install or replace
# its EXIT trap after this, any number of times. $BASHPID, not $$: in a
# subshell $$ is the PARENT, which this must never signal. If the re-raise
# does not end the shell (the signal was ignored when the script started), it
# exits with 128 + the signal number, so it can never resume either way.
#
# HARDENED AGAINST THREE MORE EDGE CASES (review finding N-1), none of which
# any shipped trap hits today, but the eval-in-a-function shape invites them
# for the next one that does:
#   - a second signal landing DURING the cleanup below used to kill the shell
#     outright, mid-cleanup (`trap - EXIT "$sig"` cleared this signal's trap
#     before running the cleanup it guards). INT/TERM/HUP are ignored for the
#     cleanup's own duration instead.
#   - a bare `return` in a captured EXIT trap, eval'd inline, would return
#     from axl_die_by_signal ITSELF -- skipping the kill below and resuming
#     the script, the exact bug class this file exists to fix, reopened one
#     level down. The eval now runs inside a nested wrapper function, so
#     `return` only returns from that.
#   - `exit $?` in a captured EXIT trap exited 0, because $? by that point was
#     whatever axl_die_by_signal's OWN prior command left it as (normally 0),
#     not the signal death this function reports. A subshell exit right
#     before the eval presets $? to the conventional 128+n first.
# --------------------------------------------------------------------------

# The current EXIT trap's command, or nothing. `trap -p` prints
# `trap -- '<cmd>' EXIT`, quoted for re-reading, so this recovers <cmd>
# exactly -- also from inside $(...), where bash still reports the parent's
# traps.
axl_exit_trap_cmd() {
    local t
    t=$(trap -p EXIT)
    [[ -n "$t" ]] || return 0
    eval "set -- $t"
    printf '%s' "$3"
}

# axl_die_by_signal's helper: eval CMD ($1) with $? preset to RC ($2). A
# nested function rather than eval'ing CMD directly in axl_die_by_signal so a
# bare `return` inside CMD returns only from here.
_axl_run_exit_trap() {
    ( exit "$2" )
    eval "$1"
}

axl_die_by_signal() {
    local sig="$1" on_exit rc
    # IGNORE INT/TERM/HUP -- every signal this file's trap helpers install by
    # default -- and the one that came, FIRST, before anything forks, and for the whole cleanup.
    # The signal that brought us here rarely comes alone: coreutils `timeout`
    # sends it to its child AND then to the child's whole process group, and
    # a runner or a user may send more. A handler (even `:`) is reset to the
    # default action in every subshell, so a repeat landing while one of the
    # $(...) below runs KILLED that subshell: an empty `kill -l` made the
    # arithmetic a syntax error, which aborted this function and RESUMED the
    # script -- a run-qemu.sh then dropped the guard that kills its guest and
    # exited leaving the guest running to its --timeout (measured: 8 runs in
    # 48 under parallel load, and 9 in 10 under a TERM storm). An empty
    # capture of the EXIT trap skipped the cleanup outright; a truncated one
    # failed to parse. SIG_IGN, unlike a handler, is inherited by subshells
    # and commands, so the captures and the cleanup's own children (an
    # `rm -rf` cut short left the state dir behind) run to completion. The
    # cost, deliberate: a command the cleanup starts cannot be stopped by a
    # repeat INT/TERM/HUP either -- a cleanup must not wait on anything
    # unbounded (KILL still ends it).
    trap '' INT TERM HUP "$sig"
    rc=$(( 128 + $(kill -l "$sig") ))
    on_exit=$(axl_exit_trap_cmd)
    trap - EXIT
    # `|| true`: under set -e a failing cleanup step must not cut the rest of
    # the cleanup short.
    if [[ -n "$on_exit" ]]; then _axl_run_exit_trap "$on_exit" "$rc" || true; fi
    trap - INT TERM HUP "$sig"
    kill -s "$sig" "$BASHPID"
    exit "$rc"
}

axl_exit_on_signal() {
    local sig
    [[ $# -gt 0 ]] || set -- INT TERM
    for sig in "$@"; do
        # shellcheck disable=SC2064  # $sig is meant to expand NOW
        trap "axl_die_by_signal $sig" "$sig"
    done
}

# axl_trap_exit CMD -- CMD as the EXIT trap, run only by THIS process (see
# "THE EXIT TRAP IS ITS SETTER'S ALONE" above). $BASHPID is expanded now, so
# the trap names its owner; at run time it is compared with the running
# process's own (BASHPID is read from getpid(), so a child sees its own). The
# status the trap starts with ($?: the exit status, or 128+n preset by
# axl_die_by_signal) reaches CMD unchanged, through _axl_trap_rc -- the
# test alone would leave it 0. `&& :` because a trap runs under the script's
# set -e: a bare non-zero return there would end the shell before CMD ran,
# and a command left of `&&` is exempt.
_axl_trap_rc() { return "$1"; }
axl_trap_exit() {
    # shellcheck disable=SC2064  # the owner's pid is meant to expand NOW
    # exit-trap: bare -- this IS the guard every other EXIT trap goes through
    trap "_axl_trap_st=\$?; if [[ \$BASHPID == $BASHPID ]]; then _axl_trap_rc \$_axl_trap_st && :; $1
fi" EXIT
}

# axl_trap_cleanup CMD [SIG...] -- CMD as the EXIT trap, and the signals
# (default INT TERM) running it once and ending the script. The drop-in for
# `trap CMD EXIT INT TERM`.
axl_trap_cleanup() {
    axl_trap_exit "$1"
    shift
    axl_exit_on_signal "$@"
}

# axl_rm_tree PATH... -- remove each PATH and everything under it, as a
# cleanup must: even when part of the tree is read-only or 000. A test that
# makes such a directory on purpose (a read-only socket dir, an unreadable
# receipt) and is killed inside that window leaves a tree a plain `rm -rf`
# cannot remove. So the owner gets its read, write and search bits back
# first, on directories only and only on the tree's own filesystem.
#   - It follows no symlink: not one inside the tree (find does not), and not
#     PATH itself, even written with a trailing slash (`rm -rf lnk/` would
#     empty the link's TARGET).
#   - It never crosses into another filesystem mounted inside the tree (a
#     loop mount a killed test left): nothing on it is touched, and the
#     removal FAILS, since the tree is not gone.
# Takes several PATHs, as rm -rf does. 0 when every PATH is gone (or never
# existed), 1 when one is left; 2 for an empty PATH, before removing
# anything. Needs chmod, find, stat and rm.
axl_rm_tree() {
    local p dev rc=0
    for p in "$@"; do [[ -n "$p" ]] || return 2; done
    (( $# )) || return 2
    for p in "$@"; do
        while [[ "$p" == */ && "$p" != / ]]; do p="${p%/}"; done
        if [[ -d "$p" && ! -L "$p" ]]; then
            dev=$(stat -c %d -- "$p")
            # Per directory (\;), so a 000 one is opened before find reads it.
            find "$p" -xdev -type d ! -perm -u=rwx \
                -exec sh -c '[ "$(stat -c %d -- "$1")" = "$0" ] && chmod u+rwx -- "$1"' "$dev" {} \; 2>/dev/null
        fi
        rm -rf --one-file-system -- "$p" || rc=1
    done
    return "$rc"
}
