#!/bin/bash
# axl-desc: print which gates and tests a change actually needs (advisory; runs nothing)
# Shim to `axltest select which-gates`; see docs/AXL-Test-Runner-Port-Design.md §7.
# Full docs: CLAUDE.md "Build gates"; axltest select which-gates --help
set -uo pipefail
_wg_body="$(dirname "$(readlink -f "$0")")/../test/axltest/runner/select/gates.py"
cd "$(dirname "$0")/.." || exit 1
export PWD
if [[ -n "${PYTHONCOERCECLOCALE+set}" ]]; then
    export AXL_RUNNER_PYTHONCOERCECLOCALE="set:$PYTHONCOERCECLOCALE"
else
    export AXL_RUNNER_PYTHONCOERCECLOCALE=unset
fi
PYTHONCOERCECLOCALE=0 exec python3 -X utf8 "$_wg_body" "$@"
