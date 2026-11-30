#!/bin/bash
# ctest-tmpbase.sh -- own a CTest run's temp base, and refuse a second run on
# the same build tree while the first is live.
#
# The integration tests' setup / cleanup fixture pair (integration.tmp-setup,
# integration.tmp-cleanup; cmake/AxlIntegrationTests.cmake.in) runs this. The
# base is what run-integration.sh made with mktemp per run: run-qemu.sh's
# scratch (disk images, pflash copies, sockets) goes under it, and it is
# removed when the run ends.
#
# ONE RUN PER TREE. A run's tests share more than the base -- the build tree
# a prep writes, the registration, the make prefix -- so a second concurrent
# ctest on the same tree would corrupt the first. The owner is the ctest
# process (this script's parent), recorded in OWNER_FILE, which the
# registration keys on the TREE (its .run-owner), not on the base: a caller's
# own temp base (AXL_IT_QEMU_TMPDIR) separates nothing the refusal protects.
# Setup refuses while the recorded owner is alive, and takes over from one
# that is gone (an interrupted run). Cleanup removes only what its own ctest
# owns.
#
# --foreign: DIR is the caller's (the runner's rule for an AXL_QEMU_TMPDIR it
# was handed). It must exist, and it is never emptied, created or removed --
# only the owner record is managed.
#
# --scratch SDIR: the tree's scratch root, which IS every test's TMPDIR (the
# registration's AXL_IT_ENV). Every `mktemp -d` a test runs lands in it, so a
# run killed outright -- SIGKILL, which no trap survives -- leaves nothing
# behind in /tmp that the next run of this tree does not clear. Named
# axl-<6 hex> and nothing else: setup wipes it, so a wrong argument must
# never point that at anything else, and short, because tests make UNIX
# sockets deep inside their work dirs (sun_path holds 107 bytes). A tag that
# short can be shared by two trees, so the root names its tree in
# SDIR/.axl-scratch-owner (this tree's OWNER_FILE path): setup REFUSES a
# root another tree's marker names -- or a marker that is not a regular file,
# which is no tree's record and is never read (a FIFO would hang the read) --
# and neither setup nor cleanup touches it. The WHOLE path is matched, so no
# other spelling (a trailing slash) gets through, and a root that is a
# symlink is refused: the wipe must not follow it. The root is CLAIMED with a
# plain mkdir (its parent must exist) and then by its MARKER, written
# exclusively, so of two colliding trees setting up at once exactly one wins
# and nothing is emptied before the claim; a root that is this tree's is
# emptied IN PLACE, keeping its marker.
# Always the tree's own (--foreign governs only DIR); never touched while
# another live run owns this tree.
#
# Usage: ctest-tmpbase.sh setup|cleanup DIR OWNER_FILE [--foreign] [--scratch SDIR]
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/../../../scripts/axl-trap.sh"   # axl_rm_tree; defines functions only

mode="${1:-}" dir="${2:-}" owner_file="${3:-}" foreign=0 scratch="" scratch_given=0
shift 3 2>/dev/null || shift $#
while [[ $# -gt 0 ]]; do
    case "$1" in
        --foreign) foreign=1; shift ;;
        --scratch) scratch="${2:-}"; scratch_given=1; shift 2 2>/dev/null || shift ;;
        *) echo "ctest-tmpbase.sh: unknown option $1" >&2; exit 2 ;;
    esac
done
# Absolute, and named as the registration names it: setup wipes it, so a
# wrong argument must never point that at anything else.
[[ ( $scratch_given -eq 0 && -z "$scratch" ) || "$scratch" =~ ^/(.+/)?axl-[0-9a-f]{6}$ ]] \
    || { echo "ctest-tmpbase.sh: --scratch must be an absolute path to an axl-<6 hex> directory" >&2; exit 2; }
scratch_marker="${scratch:+$scratch/.axl-scratch-owner}"
# scratch_ours -- the root is absent, unmarked (made by no tree), or marked
# with THIS tree's owner record: anything else is another tree's. A marker
# that is not a regular file is another tree's too, and is not read.
scratch_ours() {
    [[ -e "$scratch" || -L "$scratch" ]] || return 0
    [[ -e "$scratch_marker" || -L "$scratch_marker" ]] || return 0
    scratch_marked_ours
}
scratch_marked_ours() {   # the marker is a regular file naming THIS tree
    [[ -f "$scratch_marker" && ! -L "$scratch_marker" \
        && "$(head -c 4096 "$scratch_marker" 2>/dev/null)" == "$owner_file" ]]
}
scratch_marker_text() {   # -> what the marker says, for a refusal: never blocks
    if [[ -f "$scratch_marker" && ! -L "$scratch_marker" ]]; then
        head -c 4096 "$scratch_marker" 2>/dev/null
    else
        printf 'its marker is not a regular file'
    fi
}
[[ -n "$dir" && "$dir" == /* && -n "$owner_file" && "$owner_file" == /* ]] \
    || { echo "ctest-tmpbase.sh: DIR and OWNER_FILE must be absolute paths" >&2; exit 2; }
me=$PPID   # the ctest running this fixture

# mounts_under DIR -- the mount points at or under DIR (mountinfo field 5).
mounts_under() {
    awk -v r="$1" 'index($5, r "/") == 1 || $5 == r { print $5 }' /proc/self/mountinfo
}

# sweep_orphans -- remove, beside this tree's root, every scratch root a
# DELETED tree left: a run killed outright leaves its root for the next run
# of the same tree to clear, and a deleted worktree has no next run. With it
# goes that tree's temp base, whose exact path the marker gives (the tag is
# sha256 of the logs dir the marker names -- the registration's own key, and
# the root's 6 hex must be its prefix, or the link is not trusted). Only what
# is provably orphaned and idle:
#   - the exact axl-<6 hex> name, a real directory this user owns, a regular
#     marker naming an absolute .run-owner;
#   - the build tree above it GONE, by a bounded stat: "no such file" only.
#     A path that cannot be stat'ed for another reason, or whose stat hangs
#     (a hard NFS mount whose server is gone), is not proof;
#   - NOTHING in the root touched for a day: a run in another mount
#     namespace or container shares /tmp but not the tree path, so the tree
#     looks gone from here; a day of total silence is what is left to tell;
#   - nothing mounted in it;
#   - CLAIMED by a rename, then checked again: a tree recreated in between
#     (its run about to use the root) gets the root back, whole.
# Anything else is left (the host's age-based /tmp sweep has the rest).
# Best effort, logged in the setup fixture's output: it never fails setup.
ORPHAN_IDLE_MIN=1440
tree_gone() {   # tree_gone PATH -- 0 only when PATH provably does not exist
    local out rc
    out=$(LC_ALL=C timeout -k 2 5 stat -- "$1" 2>&1); rc=$?
    [[ $rc -eq 1 && "$out" == *"No such file or directory"* ]]
}
tree_idle() {   # tree_idle DIR -- 0 when nothing in DIR changed for ORPHAN_IDLE_MIN
    [[ -z "$(find "$1" -xdev -mmin "-$ORPHAN_IDLE_MIN" -print -quit 2>/dev/null)" ]]
}
sweep_orphans() {
    local parent r m rec logs tree tag b claim
    parent=$(dirname "$scratch")
    for r in "$parent"/axl-[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]; do
        [[ "$r" != "$scratch" && -d "$r" && ! -L "$r" && -O "$r" ]] || continue
        m="$r/.axl-scratch-owner"
        [[ -f "$m" && ! -L "$m" ]] || continue
        rec=$(head -c 4096 "$m" 2>/dev/null)
        [[ "$rec" == /*/.run-owner && "$rec" != *$'\n'* ]] || continue
        logs=$(dirname "$rec"); tree=$(dirname "$logs")
        tag=$(printf '%s' "$logs" | sha256sum | cut -c1-10)
        [[ "${r##*/axl-}" == "${tag:0:6}" ]] || continue
        tree_gone "$tree" || continue
        if [[ -n "$(mounts_under "$r")" ]]; then
            echo "ctest-tmpbase.sh: the orphaned scratch root $r has a filesystem still mounted in it -- left"
            continue
        fi
        tree_idle "$r" || continue
        claim="$parent/.axl-sweep.${r##*/}.$$"
        mv -T -- "$r" "$claim" 2>/dev/null || continue
        if ! tree_gone "$tree" || ! tree_idle "$claim"; then
            mv -T -- "$claim" "$r" 2>/dev/null \
                || echo "ctest-tmpbase.sh: could not put back $r (claimed as $claim; the host's age-based /tmp sweep has it now)"
            continue
        fi
        if ! axl_rm_tree "$claim"; then
            echo "ctest-tmpbase.sh: the orphaned scratch root $r was only partly removed -- what is left is $claim (the host's age-based /tmp sweep has it now)"
            continue
        fi
        echo "ctest-tmpbase.sh: removed the orphaned scratch root $r (its tree $tree is gone)"
        for b in "/dev/shm/axl-ct-$tag" "/tmp/axl-ct-$tag"; do
            [[ -d "$b" && ! -L "$b" && -O "$b" && -z "$(mounts_under "$b")" ]] || continue
            axl_rm_tree "$b" && echo "ctest-tmpbase.sh: ...and its temp base $b"
        done
    done
    return 0
}

live_owner() {   # -> the recorded owner's pid when it is a live process, else nothing
    local p
    p=$(cat "$owner_file" 2>/dev/null) || return 0
    [[ "$p" =~ ^[0-9]+$ ]] && kill -0 "$p" 2>/dev/null && printf '%s\n' "$p"
    return 0
}

case "$mode" in
    setup)
        o=$(live_owner)
        if [[ -n "$o" && "$o" != "$me" ]]; then
            echo "ctest-tmpbase.sh: another ctest run (pid $o) is using this build tree's" \
                 "integration tests (owner record $owner_file). One run per tree: the" \
                 "build tree and the registration are shared. Wait for it, or stop it." >&2
            exit 1
        fi
        if (( foreign )); then
            [[ -d "$dir" ]] || { echo "ctest-tmpbase.sh: no directory $dir (AXL_IT_QEMU_TMPDIR)" >&2; exit 1; }
        else
            # A base left by an interrupted run is taken over, emptied first.
            axl_rm_tree "${dir:?}" || exit 1
            mkdir -p "$dir" || exit 1
        fi
        if [[ -n "$scratch" ]]; then
            if [[ -L "$scratch" ]]; then
                echo "ctest-tmpbase.sh: the scratch root $scratch is a symbolic link -- left alone;" \
                     "remove it if it is stale." >&2
                exit 1
            fi
            if ! scratch_ours; then
                echo "ctest-tmpbase.sh: the scratch root $scratch belongs to another tree" \
                     "($(scratch_marker_text)) -- its short tag collides with this" \
                     "tree's. Left alone; remove it if that tree is gone." >&2
                exit 1
            fi
            if [[ ! -d "$scratch" ]]; then
                mkdir "$scratch" || { echo "ctest-tmpbase.sh: cannot claim the scratch root $scratch" >&2; exit 1; }
            fi
            # THE MARKER IS THE CLAIM: written exclusively (noclobber, O_EXCL)
            # unless it already names this tree, so of two colliding trees
            # setting up at once exactly one claims the root, and nothing is
            # emptied before that.
            if ! scratch_marked_ours && ! (set -o noclobber; printf '%s\n' "$owner_file" > "$scratch_marker") 2>/dev/null; then
                echo "ctest-tmpbase.sh: the scratch root $scratch was claimed by another tree" \
                     "($(scratch_marker_text)) as this one set up -- left alone." >&2
                exit 1
            fi
            # Fresh on every run: the orphan sweep reads silence as orphaned.
            touch -- "$scratch_marker" || exit 1
            # Left by an interrupted run of this tree: emptied in place.
            # A filesystem still mounted in the root (a loop mount a SIGKILLed
            # test left) cannot be wiped by anything: refused, by name,
            # before removing anything. mountinfo field 5 is the mount point.
            mounted=$(mounts_under "$scratch")
            if [[ -n "$mounted" ]]; then
                echo "ctest-tmpbase.sh: in the scratch root $scratch a filesystem is still mounted:" \
                     "$(paste -sd' ' <<< "$mounted") -- left by a killed test; unmount it" \
                     "(sudo umount PATH), then run again." >&2
                exit 1
            fi
            # axl_rm_tree, not rm -rf: a test killed while part of its work
            # tree was read-only or 000 must not refuse every later run.
            find "$scratch" -mindepth 1 -maxdepth 1 ! -name .axl-scratch-owner -print0 \
                | while IFS= read -r -d '' e; do axl_rm_tree "$e" || exit 1; done || exit 1
        fi
        [[ -z "$scratch" ]] || sweep_orphans
        mkdir -p "$(dirname "$owner_file")" && printf '%s\n' "$me" > "$owner_file"
        ;;
    cleanup)
        o=$(cat "$owner_file" 2>/dev/null || true)
        if [[ "$o" == "$me" ]]; then
            (( foreign )) || axl_rm_tree "${dir:?}"
            [[ -n "$scratch" && ! -L "$scratch" ]] && scratch_ours && axl_rm_tree "${scratch:?}"
            rm -f "$owner_file"
        else
            echo "ctest-tmpbase.sh: this tree's run is not this ctest's (owner '${o:-none}', this run $me) -- left alone"
        fi
        ;;
    *)
        echo "usage: ctest-tmpbase.sh setup|cleanup DIR OWNER_FILE [--foreign] [--scratch SDIR]" >&2
        exit 2 ;;
esac
