#!/bin/bash
# test-meta: arch=none needs= est=20 local-only=0
# test-temp-cleanup.sh -- temp trees are removed on the way out, whatever
# their permissions, and the gate scripts leave nothing in TMPDIR.
#
# /tmp is shared with other worktrees and other sessions, so a leak is
# everyone's clutter. Two leaks this pins:
#   - check-compile-fixtures.sh cb-noexcept ended with `exec python3 ...`,
#     and exec replaces the shell -- its EXIT trap never ran, so every gates
#     run left an axl-cfix.* dir behind.
#   - a test killed while a directory of its work tree is read-only (or 000:
#     several tests make one on purpose) left a tree a plain `rm -rf` cannot
#     remove. axl_rm_tree (scripts/axl-trap.sh) gives the owner its write and
#     search bits back first, never following a symlink out of the tree. The
#     scratch root's own wipe uses it too (test-ctest-integration.sh), or one
#     such leftover would refuse every later run of the tree.
#
# Usage: ./test/integration/test-temp-cleanup.sh
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/common-test.sh"
set +e
set -uo pipefail

B="$(mktemp -d -t axl-tmpclean.XXXXXXXX)"; axl_trap_exit 'axl_rm_tree "$B"'
want() {
    if [[ "$2" == "$3" ]]; then test_host_pass "$1"
    else test_host_fail "$1: got
$2
want
$3"; fi
}

echo "=== axl_rm_tree ==="
# A tree as a killed test leaves it: a read-only dir holding a file, a 000
# dir holding a file, a 000 file, and a symlink out to something that must
# survive (with its own permissions untouched).
T="$B/victim"
mkdir -p "$T/ro" "$T/locked/deep" "$B/outside"
: > "$T/ro/f"; : > "$T/locked/deep/f"; : > "$T/locked/f"; : > "$T/zero"
: > "$B/outside/keep"; chmod 500 "$B/outside"
ln -s "$B/outside" "$T/link"
chmod 000 "$T/zero"; chmod a-w "$T/ro"; chmod 000 "$T/locked/deep" "$T/locked"
control="$(rm -rf "$T" 2>/dev/null; [[ -e "$T" ]] && echo left || echo gone)"
want "control: a plain rm -rf cannot remove such a tree" "$control" "left"
axl_rm_tree "$T"; rc=$?
want "axl_rm_tree removes it (0)" "$rc $([[ -e "$T" ]] && echo left || echo gone)" "0 gone"
want "...without following the symlink out, or touching its target's mode" \
    "$([[ -e "$B/outside/keep" ]] && echo kept) $(stat -c %a "$B/outside")" "kept 500"
chmod 700 "$B/outside"
axl_rm_tree "$B/never-existed"; rc=$?
want "axl_rm_tree of nothing succeeds" "$rc" "0"
axl_rm_tree ""; rc=$?
want "axl_rm_tree refuses an empty path (2)" "$rc" "2"
# A symlink named with a trailing slash is still the LINK: removed, and
# what it points at kept (rm -rf lnk/ would empty the target instead).
mkdir -p "$B/tgt"; : > "$B/tgt/keep"; ln -s "$B/tgt" "$B/lnk"
axl_rm_tree "$B/lnk/"; rc=$?
want "axl_rm_tree PATH/ of a symlink removes the link, not the target's contents" \
    "$rc $([[ -L "$B/lnk" ]] && echo link-left || echo link-gone) $(ls "$B/tgt")" "0 link-gone keep"
# Another filesystem mounted inside the tree (a loop mount a killed test
# left) is not crossed: nothing on it is touched, and the removal FAILS
# (1) rather than reporting a tree it could not remove as gone. In a user
# mount namespace, so no root is needed.
if unshare -rm true 2>/dev/null; then
    mkdir -p "$B/mnt-tree/m" "$B/mnt-tree/own"; : > "$B/mnt-tree/own/f"
    got=$(unshare -rm bash -c 'mount -t tmpfs none "$1/mnt-tree/m" && : > "$1/mnt-tree/m/onmount" || exit 9
        source "$2/scripts/axl-trap.sh"; axl_rm_tree "$1/mnt-tree" 2>/dev/null; rc=$?
        echo "$rc $(ls "$1/mnt-tree/m") $([[ -e "$1/mnt-tree/own" ]] && echo own-left || echo own-gone)"' _ "$B" "$PROJECT_DIR")
    want "axl_rm_tree does not cross into a mounted filesystem, and says it failed" "$got" "1 onmount own-gone"
else
    test_host_skip "axl_rm_tree mount crossing (no user mount namespace here)"
fi
mkdir -p "$B/m1/ro" "$B/m2"; chmod a-w "$B/m1/ro"
axl_rm_tree "$B/m1" "$B/m2"; rc=$?
want "axl_rm_tree removes several paths" "$rc $(ls -d "$B"/m? 2>/dev/null | wc -l)" "0 0"

echo "=== the compile-fixture gates leave nothing in TMPDIR ==="
TREE="$PROJECT_DIR/build/x64-debug"
for which in cb-noexcept handle-exclusions; do
    t="$B/tmp-$which"; mkdir -p "$t"
    out=$(TMPDIR="$t" "$PROJECT_DIR/scripts/check-compile-fixtures.sh" "$which" \
        --tree "$TREE" --like test/integration/cxx-seam-selftest.cpp 2>&1); rc=$?
    want "check-$which passes" "$rc" "0"
    [[ $rc -eq 0 ]] || printf '%s\n' "$out" | tail -5
    want "check-$which leaves nothing in TMPDIR" "$(ls -A "$t")" ""
done

test_host_summary "temp-cleanup"
