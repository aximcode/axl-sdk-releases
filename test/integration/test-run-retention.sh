#!/bin/bash
# test-meta: arch=none needs= est=5 local-only=0
# test-run-retention.sh -- scripts/axl-run-retention.sh keeps the newest N of
# a family of run directories (the runner's logs, verify.sh's), and touches
# nothing else.
#
# The runner and verify.sh keep each run's logs for reading afterwards, so
# they piled up without bound: 1334 runner logdirs and 78 verify dirs in
# /tmp in ten days. Each run now marks its directory and prunes its family
# to the newest N. Other Claude sessions and other worktrees share /tmp, so
# the prune is held to exactly what is safe: only directories this TREE
# marked; never one whose owner is still running -- a live owner is a pid
# that exists AND started when the marker says, so a reused pid is not
# mistaken for it; and never an unmarked directory, whatever its name.
#
# Usage: ./test/integration/test-run-retention.sh
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/common-test.sh"
set +e
set -uo pipefail
source "$PROJECT_DIR/scripts/axl-run-retention.sh"

B="$(mktemp -d -t axl-retention.XXXXXXXX)"; axl_trap_exit 'rm -rf "$B"'
want() {
    if [[ "$2" == "$3" ]]; then test_host_pass "$1"
    else test_host_fail "$1: got
$2
want
$3"; fi
}
# fake NAME TREE PID START AGE_MIN -- a marked run dir, AGE_MIN minutes old.
fake() {
    mkdir -p "$B/$1"
    printf 'tree=%s\npid=%s\nstart=%s\n' "$2" "$3" "$4" > "$B/$1/.axl-run"
    touch -d "-$5 min" "$B/$1/.axl-run" "$B/$1"
}
names() { (cd "$B" && ls -d "$1".* 2>/dev/null | LC_ALL=C sort | paste -sd' '); }

echo "=== run retention ==="
ME="$(cd "$PROJECT_DIR" && pwd -P)"   # the helper records the physical path
DEAD=999999999   # no such pid
# 25 of this tree's runs, all finished, 1..25 minutes old: the 20 newest stay.
for i in $(seq -w 1 25); do fake "fam.$i" "$ME" "$DEAD" 1 "$((10#$i))"; done
axl_run_prune "$B" fam 20
want "keeps the newest 20 of this tree's finished runs, removes the 5 oldest" \
    "$(names fam)" "$(printf 'fam.%02d ' $(seq 1 20) | sed 's/ $//')"

# Another worktree's runs (another session's): never touched, however many.
for i in 1 2 3; do fake "oth.$i" /some/other/tree "$DEAD" 1 "$((100 + i))"; done
fake oth.mine "$ME" "$DEAD" 1 1
axl_run_prune "$B" oth 0
want "another tree's runs are left alone (only this tree's are pruned)" \
    "$(names oth)" "oth.1 oth.2 oth.3"

# A LIVE owner -- this shell, with its real start time -- is kept even past N.
mystart=$(axl_run_starttime $$)
fake live.old "$ME" $$ "$mystart" 500
fake live.new "$ME" "$DEAD" 1 1
axl_run_prune "$B" live 1
want "a run whose owner is still alive is kept, even beyond N" \
    "$(names live)" "live.new live.old"

# A REUSED pid: alive, but started at another time -- that run is over.
fake reuse.old "$ME" $$ 12345 500
fake reuse.new "$ME" "$DEAD" 1 1
axl_run_prune "$B" reuse 1
want "a live pid with another start time is a finished run (pid reuse)" \
    "$(names reuse)" "reuse.new"

# Unmarked directories of the same name: not ours to judge. The control, a
# dead marked run beside them, shows the prune ran.
mkdir -p "$B/bare.1" "$B/bare.2"; touch -d '-1 day' "$B/bare.1" "$B/bare.2"
fake bare.3 "$ME" "$DEAD" 1 1
axl_run_prune "$B" bare 0
want "an unmarked directory is never removed (the marked one beside it is: the control)" \
    "$(names bare)" "bare.1 bare.2"

# A SYMLINK in the family -- to somewhere else, with a marker there: the link
# is not a run of ours, and what it points at must survive.
mkdir -p "$B/elsewhere"; fake target "$ME" "$DEAD" 1 1
mv "$B/target" "$B/elsewhere/target"
ln -s "$B/elsewhere/target" "$B/sym.1"
fake sym.2 "$ME" "$DEAD" 1 1
axl_run_prune "$B" sym 0
want "a symlinked run dir is left alone, and its target survives" \
    "$(names sym) $([[ -f "$B/elsewhere/target/.axl-run" ]] && echo target-kept)" "sym.1 target-kept"

# A marker that is a FIFO (anyone can make one in a shared /tmp) must not
# hang the prune -- every runner and verify start would block on it.
mkdir -p "$B/fifo.1"; mkfifo "$B/fifo.1/.axl-run"
fake fifo.2 "$ME" "$DEAD" 1 1
timeout 10 bash -c 'source "$1/scripts/axl-run-retention.sh"; axl_run_prune "$2" fifo 0' _ "$PROJECT_DIR" "$B"
want "a FIFO marker neither hangs the prune nor is removed (the plain dead run is)" \
    "$? $(names fifo)" "0 fifo.1"

# Only mktemp's shape (FAMILY. plus LEN characters) is a run: a user's copy
# under another name, marker and all, is theirs.
fake shape.AbCd1234 "$ME" "$DEAD" 1 1
fake shape.AbCd1234.keep "$ME" "$DEAD" 1 2
axl_run_prune "$B" shape 0 8
want "only FAMILY.<8 chars> is a run: a copy named otherwise is kept" \
    "$(names shape)" "shape.AbCd1234.keep"

# axl_run_mark writes what the prune reads: this tree, this owner.
mkdir "$B/mk.1"; axl_run_mark "$B/mk.1"
want "axl_run_mark records the tree and the owner (pid and its start time)" \
    "$(cat "$B/mk.1/.axl-run")" "tree=$ME
pid=$$
start=$mystart"
axl_run_prune "$B" mk 0
want "...and a freshly marked run of a live owner survives a prune to 0" "$(names mk)" "mk.1"

test_host_summary "run-retention"
