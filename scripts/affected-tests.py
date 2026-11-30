#!/usr/bin/env python3
"""affected-tests.py -- the unit binaries and integration tests a change reaches.

The command only: the selector is axltest.runner.select.affected
(test/integration/py; docs/AXL-Test-Runner-Port-Design.md §4), and its
docstring is the contract -- the CLI, the output and the exit codes.

runs_on is re-exported for the callers that load THIS file by path and ask
it the arch rule (scripts/symbol-estimate.py, test/integration/lib/
runs-on-probe.py).
"""

from __future__ import annotations

import sys
from pathlib import Path

# First on the path, so this checkout's axltest wins over any other one.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "test" / "integration" / "py"))

from axltest.runner.select.affected import main, runs_on  # noqa: E402

__all__ = ["main", "runs_on"]

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
