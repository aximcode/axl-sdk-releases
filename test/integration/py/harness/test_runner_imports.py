"""axltest.runner imports without pytest: it is what runs where pytest is
absent (docs/AXL-Test-Runner-Port-Design.md §4.1). Host-only.

Each check imports in a fresh interpreter (import_without_pytest.py) with
pytest made unimportable; the control shows the block SEES a module that
drags pytest in, so the runner's pass is not the block's silence.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

import axltest.cases

pytestmark = pytest.mark.module("harness")

HELPER = Path(__file__).resolve().parent / "import_without_pytest.py"


def import_without_pytest(*modules: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-E", str(HELPER), *modules],
                          capture_output=True, text=True, timeout=60, check=False)


def test_the_runner_imports_without_pytest() -> None:
    r = import_without_pytest("axltest.runner")
    assert (r.returncode, r.stdout, r.stderr) == (0, "imported: axltest.runner\n", "")


def test_every_runner_module_imports_without_pytest() -> None:
    # Each module under runner/, not just the package: a module the package
    # does not import (yet) is still the runner's, and holds its rule.
    mods = ("axltest.runner.quote", "axltest.runner.tree", "axltest.runner.report",
            "axltest.runner.select", "axltest.runner.select.affected",
            "axltest.runner.select.gates", "axltest.runner.run", "axltest.runner.test",
            "axltest.runner.__main__", "axltest.__main__", "axltest.runner.shell")
    r = import_without_pytest(*mods)
    assert (r.returncode, r.stdout, r.stderr) == (
        0, "".join(f"imported: {m}\n" for m in mods), "")


def test_the_test_meta_parser_imports_without_pytest() -> None:
    # The runner reads every test's header through it (axltest.meta: the one
    # test-meta parser), so it is held to the runner's own rule.
    r = import_without_pytest("axltest.meta")
    assert (r.returncode, r.stdout, r.stderr) == (0, "imported: axltest.meta\n", "")


def test_control_the_block_sees_a_module_that_imports_pytest() -> None:
    r = import_without_pytest("axltest.cases")
    assert (r.returncode, r.stdout, r.stderr) == (1, "ImportError: pytest is blocked\n", "")


def test_the_lazy_package_still_exports_the_framework() -> None:
    from axltest import Case
    assert Case is axltest.cases.Case
    missing = [n for n in axltest.__all__ if not hasattr(axltest, n)]
    assert missing == []
