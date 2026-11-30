#!/usr/bin/env python3
"""runs-on-probe.py -- ask scripts/affected-tests.py's runs_on() one question.

Usage: runs-on-probe.py AFFECTED_TESTS_PY TEST_SCRIPT ARCH

Reads TEST_SCRIPT's `# test-meta:` lines the way test-images.py does (every
matching line in the file, joined), passes them to runs_on() with
test-images.py's ARCH_RE, and prints True or False. Used by
test-select-characterise-selftest.sh to pin the missing-arch= default
(docs/AXL-Test-Runner-Port-Design.md §6 S3).
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from typing import Callable

META_RE = re.compile(r"^#\s*test-meta:(.*)$", re.M)
ARCH_RE = re.compile(r"(?:^|\s)arch=(\S+)")

RunsOn = Callable[[str, "re.Pattern[str]", str], bool]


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
    """Print runs_on(meta of TEST_SCRIPT, ARCH_RE, ARCH)."""
    if len(argv) != 3:
        print("usage: runs-on-probe.py AFFECTED_TESTS_PY TEST_SCRIPT ARCH", file=sys.stderr)
        return 2
    runs_on = load_runs_on(Path(argv[0]))
    meta = " ".join(META_RE.findall(Path(argv[1]).read_text(encoding="utf-8")))
    print(runs_on(meta, ARCH_RE, argv[2]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
