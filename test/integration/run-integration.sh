#!/bin/bash
# run-integration.sh — integration and pytest tests through CTest.
# Shim to `axltest test`; see docs/AXL-Test-Runner-Port-Design.md §7.
# Full docs: CLAUDE.md "Build gates"; axltest test --help
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)" || exit 2
export AXL_TEST_AS_RUN_INTEGRATION="$SCRIPT_DIR"
exec "$SCRIPT_DIR/../../scripts/axltest" test --kind integration,pytest "$@"
