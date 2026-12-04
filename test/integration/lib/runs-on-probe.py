#!/usr/bin/env python3
"""runs-on-probe.py -- ask scripts/affected-tests.py's runs_on() one question.

Usage: runs-on-probe.py AFFECTED_TESTS_PY TEST_SCRIPT ARCH

Passes TEST_SCRIPT and ARCH to runs_on(), which reads the script's header
(axltest.meta), and prints True or False. Used by
test-select-characterise-selftest.sh to pin the missing-arch= default
(docs/AXL-Test-Runner-Port-Design.md §6 S3: x64, as discovery has it).
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Callable

RunsOn = Callable[[Path, str], bool]


def load_runs_on(path: Path) -> RunsOn:
    """runs_on from the script at @path, loaded as a module."""
    spec = importlib.util.spec_from_file_location("affected_tests", path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"runs-on-probe: cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    fn: RunsOn = getattr(mod, "runs_on")
    return fn


def main(argv: list[str]) -> int:
    """Print runs_on(TEST_SCRIPT, ARCH)."""
    if len(argv) != 3:
        print("usage: runs-on-probe.py AFFECTED_TESTS_PY TEST_SCRIPT ARCH", file=sys.stderr)
        return 2
    runs_on = load_runs_on(Path(argv[0]))
    print(runs_on(Path(argv[1]), argv[2]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
