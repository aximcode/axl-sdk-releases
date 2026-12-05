#!/bin/bash
# test-meta: arch=x64 needs= est=95 local-only=0 builds=ARCH=x64,hello-minimal,upgrade-svc-test guest=none
# test-meta: leases=standard,plain
# guest=none: harness test -- it drives run-one.sh and run-qemu.sh (and leases
# a guest itself), it is not a guest test. leases=: the two it leases, a
# standard (the nested run-one) and a plain (`axlvmpool lease`).
# test-observed-images.sh -- the images a test ACTUALLY staged, recorded per
# run (docs/AXL-Test-Selection-Design.md §4.3).
#
# Reading shell statically keeps missing staging idioms (a lib sourced as
# $(dirname "$0")/lib/x.sh, a companion .nsh whose tools are staged by name
# built at run time, `$TOOLS/$t.efi` in a loop), and every miss is a test a
# change silently skips. So the staging points record what they stage:
#
#   - axl_observe_staged appends `<sha256>  <path>` for every staged file to
#     $AXL_STAGE_OBSERVE, and does nothing when it is unset;
#   - observed-images.py record credits an image by CONTENT (a copy staged
#     under another name still counts), merges runs of one script, starts
#     over when the script changed, and records NOTHING for a run that
#     staged nothing -- an early crash must not read as "stages nothing";
#   - end to end, a real test run through lib/run-one.sh leaves a record
#     naming the image it booted.
#
# Usage: ./test/integration/test-observed-images.sh

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=/dev/null
source "$SCRIPT_DIR/common-test.sh"
set +e
set -uo pipefail

"$PROJECT_DIR/scripts/axl-build.sh" ARCH=x64 hello-minimal > /dev/null 2>&1 \
    || { echo "FAIL: could not build hello-minimal"; exit 1; }

OI="$PROJECT_DIR/scripts/observed-images.py"
TMP="$(mktemp -d -t axl-observed.XXXXXXXX)"; axl_trap_exit 'axl_rm_tree "$TMP"'

want() {
    if [[ "$2" == "$3" ]]; then test_host_pass "$1"
    else test_host_fail "$1: got
$2
want
$3"; fi
}
sha() { sha256sum "$1" | cut -d' ' -f1; }

echo "=== observed images ==="

# --- axl_observe_staged ------------------------------------------------------
D="$TMP/staging"; mkdir -p "$D/sub"
printf 'a' > "$D/a.efi"; printf 'b' > "$D/sub/b.nsh"; printf 'c' > "$D/sub/BOOTX64.EFI"
AXL_STAGE_OBSERVE="$TMP/obs.txt" axl_observe_staged "$D"
want "observe: every staged image (.efi, any case), sha256 then path, sorted -- not the .nsh: selection matches images only, and a staged dir (a --mount of /tmp) can hold anything" \
    "$(cat "$TMP/obs.txt")" \
"$(sha "$D/a.efi")  $D/a.efi
$(sha "$D/sub/BOOTX64.EFI")  $D/sub/BOOTX64.EFI"
printf 'f' > "$TMP/one.efi"
AXL_STAGE_OBSERVE="$TMP/obs-file.txt" axl_observe_staged "$TMP/one.efi" "$TMP/gone"
want "observe: a FILE argument is observed; a missing path adds nothing and is no error" \
    "$(cat "$TMP/obs-file.txt") rc=$?" "$(sha "$TMP/one.efi")  $TMP/one.efi rc=0"

# A --mount is ANY host directory (test-run-qemu-flags.sh mounts /tmp, 5,800
# images): one with more than 200 images is not hashed but marked
# UNOBSERVABLE, so the run records nothing and the test stays unknown.
B="$TMP/big"; mkdir -p "$B/x"; for i in $(seq 1 201); do printf '%s' "$i" > "$B/x/$i.efi"; done
AXL_STAGE_OBSERVE="$TMP/obs-big.txt" axl_observe_mount "$B"
want "observe: a mount with more than 200 images is marked UNOBSERVABLE, not hashed" \
    "$(cat "$TMP/obs-big.txt")" "UNOBSERVABLE $B"
# A walk the time limit cuts short found FEWER images than the mount holds:
# unobservable too, never a subset (a find that hangs, on PATH).
mkdir -p "$TMP/slowbin"; printf '#!/bin/bash\nsleep 30\n' > "$TMP/slowbin/find"; chmod +x "$TMP/slowbin/find"
( PATH="$TMP/slowbin:$PATH" AXL_OBSERVE_MOUNT_SECS=1 AXL_STAGE_OBSERVE="$TMP/obs-slow.txt" \
    axl_observe_mount "$D" )
want "observe: a mount whose walk timed out is UNOBSERVABLE, not a partial hash" \
    "$(cat "$TMP/obs-slow.txt")" "UNOBSERVABLE $D"
AXL_STAGE_OBSERVE="$TMP/obs-small.txt" axl_observe_mount "$D"
want "observe: a small mount is hashed like a staging dir" "$(cat "$TMP/obs-small.txt")" \
    "$(cat "$TMP/obs.txt")"

# The callers run under `set -euo pipefail` (run-qemu.sh does), so neither
# helper may let a status out: the early stop at the limit kills the walk with
# SIGPIPE (141), and an unreadable directory makes find exit 1 -- either one
# once ended run-qemu.sh silently, mid-run, printing nothing.
mkdir -p "$TMP/locked/x"; printf 'l' > "$TMP/locked/ok.efi"; chmod 000 "$TMP/locked/x"
( set -euo pipefail
  AXL_STAGE_OBSERVE="$TMP/obs-strict.txt" axl_observe_mount "$B"
  AXL_STAGE_OBSERVE="$TMP/obs-strict.txt" axl_observe_staged "$TMP/locked"
  AXL_STAGE_OBSERVE="$TMP/obs-strict.txt" axl_observe_mount "$TMP/locked"
  AXL_STAGE_OBSERVE="$TMP/obs-strict2.txt" axl_observe_staged "$TMP/gone" "$TMP/one.efi" "$TMP/gone2"
  echo survived ) > "$TMP/strict.out" 2>&1
chmod 755 "$TMP/locked/x"
want "observe: under set -euo pipefail, a SIGPIPE'd walk and an unreadable dir end nothing" \
    "$(tail -1 "$TMP/strict.out")" "survived"
want "observe: a walk that could not read everything is UNOBSERVABLE (staged and mount alike), never a subset" \
    "$(grep -c "^UNOBSERVABLE $TMP/locked$" "$TMP/obs-strict.txt")" "2"
( AXL_OBSERVE_MOUNT_SECS=abc AXL_STAGE_OBSERVE="$TMP/obs-badsecs.txt" axl_observe_mount "$D" )
want "observe: a mount walk that could not even start (a bad time limit) is UNOBSERVABLE" \
    "$(cat "$TMP/obs-badsecs.txt")" "UNOBSERVABLE $D"
L2="$TMP/linked"; mkdir -p "$L2"; ln -s "$TMP/one.efi" "$L2/via-link.efi"
AXL_STAGE_OBSERVE="$TMP/obs-link.txt" axl_observe_mount "$L2"
want "observe: a mount's symlinked image is observed (virtiofs shows the guest its target)" \
    "$(cut -d' ' -f1 "$TMP/obs-link.txt")" "$(sha "$TMP/one.efi")"

# img_put (lib/stage-lib.sh) puts an image on the disk BETWEEN boots, past
# test_build_image: it observes too.
mformat -C -f 1440 -i "$TMP/disk.img" :: 2>/dev/null
( source "$PROJECT_DIR/test/integration/lib/stage-lib.sh"
  TEST_DISK="$TMP/disk.img" AXL_STAGE_OBSERVE="$TMP/obs-put.txt" img_put "$TMP/one.efi" one.efi )
want "observe: stage-lib.sh img_put records the image it puts" \
    "$(cat "$TMP/obs-put.txt")" "$(sha "$TMP/one.efi")  $TMP/one.efi"

# --- record -------------------------------------------------------------------
T="$TMP/tree"; mkdir -p "$T/tools"
printf 'IMG-A' > "$T/AxlTestNet.efi"; printf 'IMG-B' > "$T/tools/sleep.efi"
printf 'AxlTestNet.efi\ntools/sleep.efi\n' > "$T/axl-images.txt"
S="$TMP/store"; TS="$TMP/test-fx.sh"; printf 'v1\n' > "$TS"
printf 'IMG-A' > "$TMP/renamed.efi"
printf '%s  %s\n' "$(sha "$TMP/renamed.efi")" "$TMP/renamed.efi" > "$TMP/run1.staged"
out=$(python3 "$OI" record --tree "$T" --arch X64 --test test-fx.sh --script "$TS" \
      --staged "$TMP/run1.staged" --store "$S" 2>&1); rc=$?
want "record: an image staged under another name is credited by content" \
    "$(tail -n +2 "$S/test-fx.sh@X64.txt") rc=$rc" "AxlTestNet.efi rc=0"
want "record: the record's first line is the script's hash" \
    "$(head -1 "$S/test-fx.sh@X64.txt")" "# script $(sha "$TS")"

printf '%s  %s\n' "$(sha "$T/tools/sleep.efi")" "$TMP/x/sleep.efi" > "$TMP/run2.staged"
python3 "$OI" record --tree "$T" --arch X64 --test test-fx.sh --script "$TS" \
    --staged "$TMP/run2.staged" --store "$S" >/dev/null 2>&1
want "record: a second run of the same script merges" \
    "$(tail -n +2 "$S/test-fx.sh@X64.txt")" "AxlTestNet.efi
tools/sleep.efi"

printf 'v2\n' > "$TS"
python3 "$OI" record --tree "$T" --arch X64 --test test-fx.sh --script "$TS" \
    --staged "$TMP/run2.staged" --store "$S" >/dev/null 2>&1
want "record: a changed script starts over" "$(tail -n +2 "$S/test-fx.sh@X64.txt")" "tools/sleep.efi"

: > "$TMP/empty.staged"
out=$(python3 "$OI" record --tree "$T" --arch X64 --test test-other.sh --script "$TS" \
      --staged "$TMP/empty.staged" --store "$S" 2>&1); rc=$?
# `record` runs after a GREEN attempt only (run-one.sh), so a run that
# staged no image of this tree -- a host-only test, or one staging only the
# environment's Shell -- genuinely stages nothing: recorded as such, or such
# a test would stay unknown forever and be selected by every image change.
want "record: a green run that staged nothing records that it stages nothing" \
    "$out rc=$rc $(cat "$S/test-other.sh@X64.txt")" \
    "observed-images: test-other.sh: 0 image(s) recorded rc=0 # script $(sha "$TS")"
printf '%s  /env/Shell.efi\n' "$(printf 'not-an-image-here' | sha256sum | cut -d' ' -f1)" > "$TMP/shell.staged"
out=$(python3 "$OI" record --tree "$T" --arch X64 --test test-shell.sh --script "$TS" \
      --staged "$TMP/shell.staged" --store "$S" 2>&1); rc=$?
# ...but a run that staged .efi files NONE of which this tree's registry
# knows (a release-tree image, a packed copy, one rebuilt mid-run) records
# NOTHING: "stages none" would be a guess, and the test stays unknown.
want "record: staged files none of which is an image of this tree: no record, said" \
    "$out rc=$rc $(ls "$S" | grep -c test-shell)" \
    "observed-images: test-shell.sh: staged 1 file(s), none an image of $T -- no record rc=0 0"
{ cat "$TMP/run2.staged"; echo "UNOBSERVABLE /tmp"; } > "$TMP/unobs.staged"
out=$(python3 "$OI" record --tree "$T" --arch X64 --test test-unobs.sh --script "$TS" \
      --staged "$TMP/unobs.staged" --store "$S" 2>&1); rc=$?
want "record: a run that staged something it could not observe records nothing, named" \
    "$out rc=$rc $(ls "$S" | grep -c unobs)" \
    "observed-images: test-unobs.sh: staged /tmp without observing it (too many images) -- no record rc=0 0"
out=$(python3 "$OI" record --tree "$TMP/no-tree" --arch X64 --test test-fx.sh --script "$TS" \
      --staged "$TMP/run2.staged" --store "$S" 2>&1); rc=$?
want "record: a tree with no registry is exit 2, named" "$out rc=$rc" \
    "observed-images: $TMP/no-tree/axl-images.txt: cannot read: No such file or directory rc=2"

# --- run-one.sh records GREEN attempts only, and beside the log -------------
# A fake test that stages a copy of a real image, then passes or fails.
HM="$(test_build_dir)/hello-minimal-c.efi"
F="$TMP/fake"; mkdir -p "$F/logs" "$F/stage"; cp "$HM" "$F/stage/"
for v in pass fail; do
    printf '#!/bin/bash\n# test-meta: arch=x64 needs= est=1 local-only=0\nsource %q\naxl_observe_staged %q\nexit %d\n' \
        "$PROJECT_DIR/scripts/axl-common.sh" "$F/stage" "$([[ $v == pass ]] && echo 0 || echo 1)" \
        > "$F/test-fake-$v.sh"
    AXL_ONE_LOGDIR="$F/logs" AXL_TEST_OBSERVED="$F/store" AXL_TEST_CACHE="" \
        bash "$PROJECT_DIR/test/integration/lib/run-one.sh" "$F/test-fake-$v.sh" > /dev/null 2>&1
done
want "run-one: a green attempt records what it staged" \
    "$(tail -n +2 "$F/store/test-fake-pass.sh@X64.txt" 2>/dev/null)" "hello-minimal-c.efi"
want "run-one: a FAILED attempt records nothing (it may have staged a subset)" \
    "$(ls "$F/store" 2>/dev/null | grep -c fake-fail)" "0"
want "run-one: the record's own output is beside the log, never in it" \
    "$(grep -c observed-images "$F/logs/test-fake-pass.sh.log") $(grep -c observed-images "$F/logs/test-fake-pass.sh.observed")" "0 1"

# --- end to end: run-one.sh records what a real test booted ------------------
E="$TMP/e2e"; mkdir -p "$E/logs"
AXL_ONE_LOGDIR="$E/logs" AXL_TEST_OBSERVED="$E/store" AXL_TEST_CACHE="" \
    bash "$PROJECT_DIR/test/integration/lib/run-one.sh" \
    "$PROJECT_DIR/test/integration/test-hello-minimal-qemu.sh" > "$E/out.txt" 2>&1
erc=$?
want "end to end: the real test passed" "$erc" "0"
want "end to end: run-one.sh left a record naming the image it booted" \
    "$(grep -c '^hello-minimal-c\.efi$' "$E/store/test-hello-minimal-qemu.sh@X64.txt" 2>/dev/null)" "1"

# run-qemu.sh called directly -- the booted staging path, then (below) the
# pooled one inside a lease -- observes too: a test that boots its images
# through run-qemu.sh (`--extra`, a loop of tools) never reaches
# test_build_image.
env -u AXL_POOL_HOST_DIR AXL_STAGE_OBSERVE="$TMP/rq-boot.staged" \
    "$PROJECT_DIR/scripts/run-qemu.sh" --timeout 60 "$HM" > "$TMP/rq-boot.out" 2>&1
want "run-qemu.sh booted: the image it staged is observed" \
    "$(grep -c "^$(sha "$HM")  " "$TMP/rq-boot.staged" 2>/dev/null)" "1"

# A --mount directory reaches the guest too (virtiofs, booted): observed.
M="$TMP/mnt"; mkdir -p "$M"; printf 'mounted' > "$M/m.efi"
env -u AXL_POOL_HOST_DIR AXL_STAGE_OBSERVE="$TMP/rq-mount.staged" \
    "$PROJECT_DIR/scripts/run-qemu.sh" --timeout 60 --mount "$M" "$HM" > "$TMP/rq-mount.out" 2>&1
want "run-qemu.sh --mount: the mounted directory's files are observed" \
    "$(grep -c "^$(sha "$M/m.efi")  $M/m.efi$" "$TMP/rq-mount.staged" 2>/dev/null)" "1"

# A DRY run (QEMU_DRYRUN) boots no guest, so it stages nothing to observe --
# and test-run-qemu-flags.sh makes dozens of them with --mount /tmp, each of
# which cost ~2 s of walking /tmp (95 s -> 127 s for that test).
: > "$TMP/rq-dry.staged"
QEMU_DRYRUN=1 AXL_STAGE_OBSERVE="$TMP/rq-dry.staged" \
    "$PROJECT_DIR/scripts/run-qemu.sh" --mount "$M" "$HM" > /dev/null 2>&1
want "run-qemu.sh dry run: nothing observed (no guest is booted)" "$(cat "$TMP/rq-dry.staged")" ""
# The control: only QEMU_DRYRUN=1 is dry (run-qemu.sh's own reading);
# QEMU_DRYRUN=0 boots for real, and is observed.
: > "$TMP/rq-dry0.staged"
QEMU_DRYRUN=0 env -u AXL_POOL_HOST_DIR AXL_STAGE_OBSERVE="$TMP/rq-dry0.staged" \
    "$PROJECT_DIR/scripts/run-qemu.sh" --timeout 60 "$HM" > /dev/null 2>&1
want "run-qemu.sh QEMU_DRYRUN=0 (a real boot): the image it staged is observed" \
    "$(grep -c "^$(sha "$HM")  " "$TMP/rq-dry0.staged")" "1"

# ...and pooled, when the pool serves: the lease's staging path records too.
# On the RUN's pool (AXL_IT_POOL_SOCK, from the ctest registration): empty
# when the run is not pooled, which skips these; a socket that is not there
# is a pooled run that cannot keep its promise, which FAILS them (the run's
# pool check normally fails first). Unset only when this script runs
# directly: then the user service's socket, and a SKIP without one.
PROMISED=0
if [[ -n "${AXL_IT_POOL_SOCK+set}" ]]; then
    SOCK="$AXL_IT_POOL_SOCK"
    if [[ -n "$SOCK" ]]; then PROMISED=1; NOPOOL="the run's pool is not at $SOCK"
    else NOPOOL="this run is not pooled"; fi
else
    SOCK=$(axl_pool_default_socket) || exit 1
    NOPOOL="no pool service at $SOCK"
fi
if [[ -n "$SOCK" && -S "$SOCK" ]]; then
    P="$TMP/e2e-pool"; mkdir -p "$P/logs"
    AXL_ONE_LOGDIR="$P/logs" AXL_TEST_OBSERVED="$P/store" AXL_TEST_CACHE="" \
        AXL_ONE_POOL_SOCK="$SOCK" AXL_TEST_CACHE_MODE=pool \
        bash "$PROJECT_DIR/test/integration/lib/run-one.sh" \
        "$PROJECT_DIR/test/integration/test-hello-minimal-qemu.sh" > "$P/out.txt" 2>&1
    prc=$?
    want "end to end, pooled: the test ran on a lease and passed" \
        "$prc $(grep -c 'via=pool .*rc=0' "$P/logs/test-hello-minimal-qemu.sh.log")" "0 1"
    want "end to end, pooled: the record names the image the lease booted" \
        "$(grep -c '^hello-minimal-c\.efi$' "$P/store/test-hello-minimal-qemu.sh@X64.txt" 2>/dev/null)" "1"
    # The plain class with --net: the machine must MATCH, or run-qemu.sh
    # boots inside the lease and this proves the booted path a second time --
    # so the mode it ran in is asserted, not assumed.
    # The harness's own client (the default, or AXL_POOL_CLI), the run's
    # agent choice and the service code the run's key names
    # (lib/pool-or-boot.sh's lease, by hand): a lease from a service
    # restarted on other code must miss, not pass under a key that names the
    # old code.
    # The lease IS lib/pool-or-boot.sh's pool_attempt (its argv pinned by
    # test-pool-cli-knob.sh), the agent and code identity included.
    : > "$TMP/rq-pool.timing"
    ( source "$PROJECT_DIR/test/integration/lib/pool-or-boot.sh"
      export AXL_TEST_TIMING_LOG="$TMP/rq-pool.timing" AXL_STAGE_OBSERVE="$TMP/rq-pool.staged"
      pool_attempt "$SOCK" "$PROJECT_DIR" plain X64 "$TMP/rq-pool.out" 0 \
          "$PROJECT_DIR/scripts/run-qemu.sh" --net --timeout 60 "$HM" ) > /dev/null 2>&1
    # Twice: the pooled path stages each .efi as .EFI too (the share is
    # case-sensitive and the Shell asks for tool.EFI) -- same bytes, two names.
    got="$(grep -c "^$(sha "$HM")  " "$TMP/rq-pool.staged" 2>/dev/null) $(grep -c '^TIMING: run-qemu mode=pooled ' "$TMP/rq-pool.timing")"
    want "run-qemu.sh pooled: the image it staged into the lease is observed (and it ran pooled)" "$got" "2 1"
    # A miss (a service restarted on other code, no slot) stages nothing,
    # and its reason is in the lease's own output, which $TMP takes with it
    # on exit: said here, or the count above is all the log ever shows.
    if [[ "$got" != "2 1" ]]; then
        why=$(grep -m1 'AXLPOOL-MISS:' "$TMP/rq-pool.out")
        echo "      the lease said: ${why:-(no AXLPOOL-MISS line; its last lines follow)}"
        [[ -n "$why" ]] || tail -5 "$TMP/rq-pool.out" | sed 's/^/        /'
    fi
elif (( PROMISED )); then
    test_host_fail "end to end, pooled: the test ran on a lease and passed ($NOPOOL)"
    test_host_fail "end to end, pooled: the record names the image the lease booted ($NOPOOL)"
    test_host_fail "run-qemu.sh pooled: the image it staged into the lease is observed ($NOPOOL)"
else
    # Said, all three: a run without a pool proves the booted path only.
    echo "  SKIP: end to end, pooled: the test ran on a lease and passed ($NOPOOL)"
    echo "  SKIP: end to end, pooled: the record names the image the lease booted ($NOPOOL)"
    echo "  SKIP: run-qemu.sh pooled: the image it staged into the lease is observed ($NOPOOL)"
fi

test_host_summary "observed-images"
