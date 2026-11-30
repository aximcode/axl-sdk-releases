#!/bin/bash
# axl-desc: print which gates a change actually needs (advisory; runs nothing)
#
# which-gates.sh — read a diff, print the gate to run. PRINTS, NEVER RUNS.
#
# WHY THIS EXISTS. `CLAUDE.md`'s Build gates section says "prefer verify.sh over
# hand-running these individually", which is right about not typing 27 gate
# names and was read as "always run everything". Stacked with the integration
# suite and a separate docs build, a prose fix cost what a library change costs:
# the suite was 204 tests and its ten dearest declared ~1,260 s between them.
#
# The judgement "which gate can SEE this change?" is correct but is made dozens
# of times a session, often by someone with no memory of the last time. This
# turns it into a command.
#
# IT PRINTS AND EXITS. A gate that decides what to check is a gate that can
# decide wrong, and this tree has paid repeatedly for checks that could not see
# (`feedback_a_gate_that_cannot_see`). The human keeps the veto; the output is
# a suggestion with its reasoning attached, not an instruction.
#
# THE COVERING-TEST LOOKUP IS DERIVED, NOT A TABLE. A hardcoded map of
# file -> test is a second source of truth that drifts the moment a test is
# renamed. Instead we grep `test/` for the changed file's basename, which is
# how the covering test actually refers to it. A table would have been wrong
# about `test-install-lifecycle.sh` twice during the host-toolchain work.
#
# OUTPUT TEXT IS AN INTERFACE. A changed message string can be exact-matched by
# a test in a completely unrelated file: `test-install-lifecycle.sh:546` did
# `[ "$tcstate" = "MISSING" ]` against a label another commit relabelled to
# `g++:MISSING`, and the fix wave had scoped that suite out on the honest but
# wrong grounds that it had touched no podman code. So for shell and C changes
# this also greps for *quoted strings the diff removed*, which is the cheap
# approximation of "what consumes what I changed".
#
# Usage:
#   scripts/which-gates.sh              # working tree vs HEAD (staged + unstaged)
#   scripts/which-gates.sh <base>       # everything since <base>, e.g. origin/main
#   scripts/which-gates.sh <base> <head>
#   scripts/which-gates.sh --files a.c b.sh     # ask about these paths, no diff
#   scripts/which-gates.sh --porcelain ...      # key=value, for another program
#
# --porcelain is the machine-readable rendering of the SAME decision the prose
# makes -- not a second classifier. It exists because
# `run-integration.sh --for=<paths>` needs this lookup and the alternative was
# regexing the prose, which makes every wording change a breaking change.
# The keys:
#
#   jobs=x64,aa64,...   the verify.sh --only= list for these files ("" = none)
#   cover=<path>        a file under test/ that NAMES one of these files
#   vague=<path> (<n>)  too common a name to attribute coverage from
#   missing=<path>      a path that is not in the worktree at all
#   ctest=<ARCH>:<name> a covering test as that arch's tree registers it
#                       (integration.<script>, pytest.<file>[::<node>]); a
#                       file all of whose tests are reached is its bundle
#   unlisted=<ARCH> (<why>)  that tree could not be listed: its ctest= lines
#                       are unknown, never "none"
#
# `cover=` also names a size-gated test for a path under its declared
# `size-gate-paths=` prefixes, though the test names no such path -- see
# SIZE GATES below.
#
# `cover=` IS NOT FILTERED to what a runner can run, deliberately. It reports
# what covers the file -- which legitimately includes lib/*.sh helpers and
# *-selftest.sh files, both of which a human should know about and neither of
# which lib/discover.sh selects. Deciding what is RUNNABLE belongs to the
# runner, which owns discovery; doing it here would be a second, drifting copy
# of that judgement.
set -uo pipefail

# THE BODY IS PYTHON: test/integration/py/axltest/runner/select/gates.py
# (docs/AXL-Test-Runner-Port-Design.md §7 P3), byte-identical to the bash
# this file held -- the header above is still the command's documentation,
# and --help prints it. This file stays because verify.sh, run-integration.sh
# --for, CI, the docs and every reader call it by this path.
#
# The body is found through this file's RESOLVED path (a stub repository
# links the real one in), the root through the path it was RUN by -- the
# repository it was invoked in, as `cd "$(dirname "$0")/.."` always gave.
# PWD is exported so the body sees the logical path bash's $PWD held.
# -X utf8: bytes in, bytes out, whatever the locale. PYTHONCOERCECLOCALE=0
# keeps Python from writing LC_CTYPE=C.UTF-8 into the environment its
# children inherit; the caller's own value travels beside it, and the body
# restores it before running anything.
_wg_body="$(dirname "$(readlink -f "$0")")/../test/integration/py/axltest/runner/select/gates.py"
cd "$(dirname "$0")/.." || exit 1
export PWD
if [[ -n "${PYTHONCOERCECLOCALE+set}" ]]; then
    export AXL_RUNNER_PYTHONCOERCECLOCALE="set:$PYTHONCOERCECLOCALE"
else
    export AXL_RUNNER_PYTHONCOERCECLOCALE=unset
fi
PYTHONCOERCECLOCALE=0 exec python3 -X utf8 "$_wg_body" "$@"
