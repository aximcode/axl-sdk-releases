#!/bin/bash
# verify.sh — the pre-commit gate set.
# Shim to `axltest verify`; see docs/AXL-Test-Runner-Port-Design.md §7.
# Full docs: CLAUDE.md "Build gates"; axltest verify --help
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 1
export AXL_TEST_AS_VERIFY="$SCRIPT_DIR"
exec "$SCRIPT_DIR/axltest" verify "$@"
