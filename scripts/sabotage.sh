#!/bin/bash
# sabotage.sh — apply a deliberate defect, run a command, restore safely.
#
# CLAUDE.md requires sabotage verification: break the code on purpose and
# confirm the test notices. Doing that by hand has two footguns, and both have
# already produced a wrong answer in this tree:
#
#   1. RESTORE MTIME. `sed -i.bak file && mv file.bak file` gives the restored
#      source the BACKUP's mtime, which is older than the object built from the
#      sabotaged source. ninja then sees the .o as up to date and skips the
#      rebuild -- so the next run links the PREVIOUS sabotage and reports
#      failures belonging to an edit that is no longer in the file. This script
#      always `touch`es on restore.
#
#   2. A SABOTAGE THAT SABOTAGES NOTHING. A sed that matches no line leaves the
#      file untouched; the suite passes; the natural reading is "no test covers
#      this", which is the exact opposite of the truth. This script asserts the
#      file actually changed before running anything.
#
# Three more turned up building the AXL_TOOLCHAIN=auto/host feature
# (AXL-Host-Toolchain-Design.md), where this script's OWN mechanics were the
# trap rather than the sabotage's content:
#
#   3. NO SHELL ON THE COMMAND LINE. `"${CMD[@]}"` execs the argv array
#      directly -- there is no shell in between `--` and CMD. A bare STRING
#      meant as a shell one-liner (`-- 'foo && bar'`) is looked up as a
#      single executable NAMED "foo && bar", is not found, and exits 127 --
#      and `--expect-fail` reads 127 as "the sabotage was detected". A
#      sabotage that never RAN is indistinguishable from one the suite
#      caught unless you notice the 127. Pass `bash -c '...'` as CMD (or a
#      real executable) when the command needs shell syntax.
#
#   4. A SABOTAGED SOURCE THE COMMAND NEVER RUNS. `scripts/install.sh`
#      COPIES `scripts/axl-cc` and `scripts/axl` into the staged prefix a
#      test builds against; sabotaging the SOURCE does nothing to a test
#      that only re-runs the already-staged copy. Re-stage INSIDE the
#      sabotage command -- CMD as `bash -c 'install.sh ... && test-foo.sh'`
#      -- not before or after it, or the sabotage is restored before the
#      copy that matters ever gets rebuilt.
#
#   5. A SABOTAGE THAT PROVES LESS BY BREAKING MORE. Deleting a whole file or
#      archive that a build hard-refuses to run without fails EVERY caller
#      identically -- a strong-looking result that shows only "the thing
#      must exist", not that the SPECIFIC mechanism under test does its job.
#      Emptying its CONTENTS instead (e.g. the source list a stand-in
#      archive builds from, leaving an empty-but-present archive) isolates
#      the real mechanism and lets the suite discriminate which callers
#      actually needed it from which did not.
#
# It also restores on Ctrl-C / failure (trap), and verifies the restored file is
# byte-identical to the original via sha256 -- a restore that silently did not
# restore is worse than no restore at all.
#
# Usage:
#   scripts/sabotage.sh -s FILE:SED_EXPR [-s ...] [--expect-fail] -- CMD [ARGS...]
#   scripts/sabotage.sh -p PATCH_FILE    [-p ...] [--expect-fail] -- CMD [ARGS...]
#
# Options:
#   -s FILE:SED    apply SED_EXPR to FILE with `sed -i` (no .bak needed --
#                  this script keeps its own snapshot outside the tree)
#   -p PATCH       apply PATCH with `git apply`; every file it touches is
#                  snapshotted and restored
#   --expect-fail  invert the exit status: succeed only if CMD FAILED. This is
#                  what sabotage verification actually asserts -- "the suite
#                  must notice". Without it the script propagates CMD's status.
#   -k, --keep     leave the sabotage in place (skip restore); for debugging
#
# Examples:
#   scripts/sabotage.sh -s 'src/util/axl-tar.c:s/sum += hdr\[i\]/sum += 0/' \
#       --expect-fail -- ./test/integration/test-axl.sh
#
#   scripts/sabotage.sh -p /tmp/break-it.diff --expect-fail -- python3 scripts/check-nul.py
source "$(dirname "${BASH_SOURCE[0]}")/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT" || exit 1

SEDS=()
PATCHES=()
EXPECT_FAIL=0
KEEP=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        -s) SEDS+=("$2"); shift 2 ;;
        -p) PATCHES+=("$2"); shift 2 ;;
        --expect-fail) EXPECT_FAIL=1; shift ;;
        -k|--keep) KEEP=1; shift ;;
        -h|--help) sed -n '2,72p' "${BASH_SOURCE[0]}"; exit 0 ;;
        --) shift; break ;;
        *) echo "sabotage.sh: unknown option $1 (did you forget '--'?)" >&2; exit 2 ;;
    esac
done

CMD=("$@")
if [[ ${#CMD[@]} -eq 0 ]]; then
    echo "sabotage.sh: no command given (expected '-- CMD ...')" >&2; exit 2
fi
if [[ ${#SEDS[@]} -eq 0 && ${#PATCHES[@]} -eq 0 ]]; then
    echo "sabotage.sh: no sabotage given (expected -s or -p)" >&2; exit 2
fi

# A relative PYTHONPYCACHEPREFIX resolves against the cwd of each Python
# that imports -- the command's, which may cd anywhere -- so where its
# bytecode lands cannot be known here, and drop_bytecode could not clear it.
if [[ -n "${PYTHONPYCACHEPREFIX:-}" && "$PYTHONPYCACHEPREFIX" != /* ]]; then
    echo "sabotage.sh: PYTHONPYCACHEPREFIX='$PYTHONPYCACHEPREFIX' is relative: make it absolute" >&2
    exit 2
fi

# ---- collect the files this sabotage will touch ---------------------------
FILES=()
for spec in ${SEDS[@]+"${SEDS[@]}"}; do
    FILES+=("${spec%%:*}")
done
for patch in ${PATCHES[@]+"${PATCHES[@]}"}; do
    [[ -f "$patch" ]] || { echo "sabotage.sh: no such patch: $patch" >&2; exit 2; }
    while IFS= read -r f; do FILES+=("$f"); done \
        < <(git apply --numstat "$patch" | awk '{print $3}')
done

SNAP=$(mktemp -d -t axl-sabotage.XXXXXX)
declare -A ORIG_SUM=()

for f in "${FILES[@]}"; do
    [[ -f "$f" ]] || { echo "sabotage.sh: no such file: $f" >&2; rm -rf "$SNAP"; exit 2; }
    mkdir -p "$SNAP/$(dirname "$f")"
    cp -p -- "$f" "$SNAP/$f"
    ORIG_SUM["$f"]=$(sha256sum -- "$f" | cut -d' ' -f1)
done

# ---- restore is unconditional: normal exit, failure, or Ctrl-C -------------
# drop_bytecode: remove the cached bytecode of every sabotaged .py. Python
# trusts a .pyc whose recorded source size and mtime (WHOLE seconds) match, and
# a same-size edit whose mtime falls in the same second as the one the cache
# recorded matches both (back-to-back runs, a command under a second):
# the run then executes the PRISTINE bytecode (the sabotage is invisible, and
# reads as "no test covers this"), or the next run after the restore executes
# the SABOTAGED one. Called after applying and after restoring.
# Both places Python can keep it: __pycache__ beside the source, or the tree
# PYTHONPYCACHEPREFIX mirrors (<prefix>/<the source's absolute dir>/).
drop_bytecode() {
    local f stem dir
    for f in "${FILES[@]}"; do
        [[ "$f" == *.py ]] || continue
        stem=$(basename -- "$f" .py)
        dir=$(cd -- "$(dirname -- "$f")" && pwd)
        rm -f -- "$dir/__pycache__/$stem".*.pyc
        if [[ -n "${PYTHONPYCACHEPREFIX:-}" ]]; then
            # The mirror follows the path Python imported by: logical or
            # physical (a symlinked checkout), so clear both.
            rm -f -- "$PYTHONPYCACHEPREFIX/${dir#/}/$stem".*.pyc
            rm -f -- "$PYTHONPYCACHEPREFIX/$(cd -- "$dir" && pwd -P | sed 's|^/||')/$stem".*.pyc
        fi
    done
    return 0
}
restore() {
    if [[ $KEEP -eq 1 ]]; then
        echo "sabotage.sh: --keep given; sabotage LEFT IN PLACE"
        echo "sabotage.sh: restoring a .py by hand? delete its __pycache__/<name>.*.pyc too"
        return
    fi
    local bad=0
    for f in "${FILES[@]}"; do
        cp -- "$SNAP/$f" "$f"
        # touch AFTER the copy: cp preserves nothing here (no -p on purpose),
        # but be explicit -- ninja must see the restored source as NEWER than
        # any object built from the sabotaged one, or it skips the rebuild and
        # the next run silently tests the old sabotage.
        touch -- "$f"
        local now
        now=$(sha256sum -- "$f" | cut -d' ' -f1)
        if [[ "$now" != "${ORIG_SUM[$f]}" ]]; then
            echo "sabotage.sh: *** RESTORE FAILED for $f (sha mismatch) ***" >&2
            echo "sabotage.sh: original preserved at $SNAP/$f" >&2
            bad=1
        fi
    done
    drop_bytecode
    if [[ $bad -eq 0 ]]; then
        rm -rf "$SNAP"
        echo "sabotage.sh: restored ${#FILES[@]} file(s), byte-identical, mtime bumped"
    fi
}
axl_trap_exit restore
trap 'echo "sabotage.sh: interrupted"; exit 130' INT TERM

# ---- apply ----------------------------------------------------------------
for spec in ${SEDS[@]+"${SEDS[@]}"}; do
    f="${spec%%:*}"; expr="${spec#*:}"
    sed -i -e "$expr" -- "$f" || { echo "sabotage.sh: sed failed on $f" >&2; exit 2; }
done
for patch in ${PATCHES[@]+"${PATCHES[@]}"}; do
    git apply -- "$patch" || { echo "sabotage.sh: git apply failed: $patch" >&2; exit 2; }
done

# ---- assert the sabotage IS a sabotage ------------------------------------
unchanged=()
for f in "${FILES[@]}"; do
    now=$(sha256sum -- "$f" | cut -d' ' -f1)
    [[ "$now" == "${ORIG_SUM[$f]}" ]] && unchanged+=("$f")
done
if [[ ${#unchanged[@]} -eq ${#FILES[@]} ]]; then
    cat >&2 <<EOF
sabotage.sh: *** NO-OP SABOTAGE — nothing changed ***
  ${unchanged[*]}
  The edit matched nothing, so running the suite would prove nothing: a pass
  would read as "no test covers this" when the truth is "no defect was
  introduced". Fix the expression and re-run.
EOF
    exit 3
fi
# Also bump mtime forward now, so the sabotaged source is unambiguously newer
# than any object already built from the pristine one.
touch -- "${FILES[@]}"
drop_bytecode

echo "sabotage.sh: sabotaged ${#FILES[@]} file(s); running: ${CMD[*]}"
echo "---------------------------------------------------------------"
"${CMD[@]}"
rc=$?
echo "---------------------------------------------------------------"
echo "sabotage.sh: command exited $rc"

if [[ $EXPECT_FAIL -eq 1 ]]; then
    if [[ $rc -eq 0 ]]; then
        echo "sabotage.sh: *** FAIL — the sabotage was NOT detected ***" >&2
        echo "  The code is broken and the command still succeeded, so nothing" >&2
        echo "  here actually tests this path." >&2
        exit 1
    fi
    echo "sabotage.sh: OK — the sabotage was detected (expected failure)."
    exit 0
fi
exit $rc
