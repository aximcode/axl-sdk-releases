#!/bin/bash
# test-meta: arch=none needs= est=3 local-only=0
# test-sdk-prefix.sh — the STAGED SDK has its own accessor, separate from the
# build directory's.
#
# WHY THIS EXISTS. Two different things once both lived under out/ and were
# both called "the prefix":
#
#   build/<arch>-<debug|release>        the BUILD directory -- intermediate
#                                       objects, a function of ARCH x BUILD.
#                                       Answered by build-prefix.sh.
#   stage/{bin,lib,include,share}       the STAGED SDK -- what
#                                       `install.sh --prefix` produces and what
#                                       a consumer actually consumes.
#
# AXL-Distribution-Design.md §4 is titled "a build directory is not an install
# prefix" and its P2 is the work of separating them. The two were conflated
# because they share a parent and a name, and that conflation is exactly why
# P2 and the CMake port's slice 3 looked like one 149-file sweep: measured,
# slice 3's surface is 155 make callers of which 139 already ask, P2's is the
# ~10 files below, and the genuine overlap is SEVEN files.
#
# So this is not a new indirection for its own sake -- it is the missing half
# of one that already exists, and it makes P2 a change to one script instead of
# a sweep. Same rationale as build-prefix.sh being a script rather than a
# sourced function: most callers here source nothing at all.
#
# Host-only: no QEMU, no build.
#
# Usage: ./test/integration/test-sdk-prefix.sh

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"
SDKP="$PROJECT_DIR/scripts/sdk-prefix.sh"

WORK="$(mktemp -d)"; cleanup() { rm -rf "$WORK"; }; axl_trap_exit cleanup

PASS=0; FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL + 1)); }

[[ -x "$SDKP" ]] || { echo "  FAIL: scripts/sdk-prefix.sh is not executable"; echo; echo "sdk-prefix: 0 passed, 1 failed"; exit 1; }

# 1. The default is `stage`, NOT `out` (O1, decided 2026-08-16).
#
#    The accessor deliberately kept `out` when it landed, so the separation
#    could be mechanical and reviewable on its own. This is the second half:
#    `out/` now holds build trees and Sphinx output, `stage/` holds the staged
#    SDK, and the two stop sharing a name as well as a parent.
#
#    It IS a break for anyone who typed `out/bin/axl-cc` — which is why it was
#    a decision rather than a cleanup, and why every doc that teaches the path
#    moves with it.
got="$("$SDKP")"
[[ "$got" == "stage" ]] && pass "default is 'stage', not the build root" \
                        || fail "default was '$got', expected 'stage'"

# 1b. And it must not be the build tree's parent any more. Asserted separately
#     because "the default changed" and "the two are no longer nested" are
#     different properties, and only the second is the point of O1.
bp_top="$("$PROJECT_DIR/scripts/build-prefix.sh" x64)"; bp_top="${bp_top%%/*}"
[[ "$got" != "$bp_top" ]] && pass "staged SDK is not under the build root ($bp_top)" \
                          || fail "staged SDK still shares the build root ($bp_top)"

# 2. --abs resolves against the repo, matching build-prefix.sh's flag exactly.
#    Same spelling on purpose: two accessors that disagree about their own flags
#    are worse than one accessor and a hardcoded path.
got="$("$SDKP" --abs)"
[[ "$got" == "$PROJECT_DIR/stage" ]] && pass "--abs is repo-rooted" \
                                     || fail "--abs was '$got'"

# 3. The point of the whole exercise: P2 becomes ONE variable, not a sweep.
got="$(AXL_SDK_PREFIX=/opt/axl-sdk "$SDKP")"
[[ "$got" == "/opt/axl-sdk" ]] && pass "AXL_SDK_PREFIX relocates the staged SDK" \
                               || fail "override gave '$got'"

# 4. An override that is already absolute must not be re-rooted under the repo.
got="$(AXL_SDK_PREFIX=/opt/axl-sdk "$SDKP" --abs)"
[[ "$got" == "/opt/axl-sdk" ]] && pass "--abs leaves an absolute override alone" \
                               || fail "--abs of an absolute override gave '$got'"

# 5. A relative override IS re-rooted, so `AXL_SDK_PREFIX=stage` behaves like
#    the default rather than depending on the caller's cwd -- these callers run
#    from wherever the test harness put them.
got="$(AXL_SDK_PREFIX=stage "$SDKP" --abs)"
[[ "$got" == "$PROJECT_DIR/stage" ]] && pass "--abs re-roots a relative override" \
                                     || fail "relative override --abs gave '$got'"

# 6. It answers about the STAGED SDK, never the build directory. Asserted
#    because the two are one character apart in practice and the whole defect
#    being fixed is that they were treated as the same thing.
bp="$("$PROJECT_DIR/scripts/build-prefix.sh" x64)"
sp="$("$SDKP")"
[[ "$bp" != "$sp" ]] && pass "build dir ($bp) and staged SDK ($sp) are distinct" \
                     || fail "both accessors returned '$sp'"

# 7. Unknown flags are refused rather than silently treated as a prefix -- the
#    failure mode otherwise is a staged SDK at ./--abs.
if "$SDKP" --nonsense >/dev/null 2>&1; then
    fail "an unknown flag was accepted"
else
    pass "an unknown flag is refused"
fi

# 8. The callers actually moved. A new accessor nothing uses is not a
#    separation, it is a second way to spell the same hardcoded path -- and
#    this suite has been bitten by exactly that shape before.
#    `|| true` is load-bearing: grep -rl exits 1 when it matches NOTHING, and
#    under `set -euo pipefail` that killed this script at exactly the moment
#    the sweep succeeded -- a test that can only survive its own failure.
hard=$(grep -rlE '\$(\{)?PROJECT_DIR(\})?/out/(bin|lib|include)' \
         "$SCRIPT_DIR" --include='test-*.sh' 2>/dev/null | wc -l || true)
[[ "$hard" -eq 0 ]] && pass "no integration test hand-composes \$PROJECT_DIR/out/{bin,lib,include}" \
                    || { fail "$hard integration test(s) still hand-compose the staged path"
                         grep -rlE '\$(\{)?PROJECT_DIR(\})?/out/(bin|lib|include)' \
                           "$SCRIPT_DIR" --include='test-*.sh' 2>/dev/null | head -5 | sed 's/^/      /'; }

echo
echo "sdk-prefix: $PASS passed, $FAIL failed"
[[ "$FAIL" -eq 0 ]]
