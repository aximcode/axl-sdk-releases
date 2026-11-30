#!/usr/bin/env python3
"""ctest-report.py -- render a ctest JUnit file the way the front ends print.

A shim: the code is axltest.runner.report
(test/integration/py/axltest/runner/report.py, whose docstring is the
reference -- the modes, what each prints, the exit codes). The path, the
arguments, the output and the exit status are unchanged, so verify.sh,
run-integration.sh and release-suite.sh call it as they always have
(docs/AXL-Test-Runner-Port-Design.md §7 P2).

  ctest-report.py runner   --junit FILE --arch ARCH [--expect FILE]
  ctest-report.py unjudged --junit FILE
  ctest-report.py verdict  --junit FILE --test NAME
  ctest-report.py verify   --jobs CSV [--x64 F] [--aa64 F] [--qloop F] ...

Exit: 0 nothing failed; 1 something failed or did not run; 2 the report
could not be made; 3 nothing failed, but something could not judge.
"""

from __future__ import annotations

import sys
from pathlib import Path

if __name__ == "__main__":
    # The package lives beside the tests that use it; the resolved path, so
    # a symlinked shim still finds the tree it belongs to.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "test" / "integration" / "py"))
    from axltest.runner.report import main
    sys.exit(main(sys.argv[1:]))
