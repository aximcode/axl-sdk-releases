"""axltest -- integration tests in pytest, on leased pool guests.

A test states its requirements as markers (module, guest, arch, local_only,
needs, builds, labels, est -- axltest.plugin documents each), takes the
`guest` fixture (a leased Guest: stage files, run Shell lines), and, for a
table of cases, declares rows (Case) and runs each with run_case; a test that
ran but could not judge (its guest starved of CPU) ends with unjudged(why). The CTest
registration (axltest.ctest) makes every test, and every file bundled, a
CTest test with its own pool slot.

Running them (from test/; the pool service must be up):
  pytest                                  everything, one lease per test
  pytest tools                            one group (a directory is a module)
  pytest -k grep_                         by name
  pytest "tools/test_tools.py::test_tool[grep_match]"   one test
  pytest --axl-label tool:grep            by CTest label (the same labels)
  pytest --axl-bundle tools               one lease per FILE (a full run's form)
  pytest --axl-arch AARCH64 ...           the other arch
Through CTest (a debug tree; AXL_IT_POOL=auto, or a preset, pools them):
  ctest --test-dir build/x64-debug -L module:tools -j4    the group, a lease per test
  ctest --test-dir build/x64-debug -L tool:grep           every grep test
  ctest --test-dir build/x64-debug -R 'grep_match'        one test
  ctest --test-dir build/x64-debug -L bundle:tools        the group, bundled
  ctest --preset x64-integration                          the suite: bundles only

docs/AXL-Pytest-Test-Framework-Design.md is the design; test/README.md the how-to.

The names above are re-exported LAZILY (PEP 562): `from axltest import Case`
imports axltest.cases on first use, so importing a pytest-free subpackage
(axltest.runner, which runs where pytest is absent) never imports pytest.
harness/test_runner_imports.py proves it.
"""
from __future__ import annotations

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from axltest.cases import (SDK_VERSION, Case, CaseTableError, case_params, check_table, failures,
                               run_case, run_tool_case, tool_case, tool_of)
    from axltest.guest import Guest, PoolMiss
    from axltest.plugin import unjudged
    from axltest.run import GuestError, Run, make_run
    from axltest.transport import HttpAgent, Transport, parse_exec, transport_for

__all__ = ["SDK_VERSION", "Case", "CaseTableError", "Guest", "GuestError", "HttpAgent", "PoolMiss",
           "Run", "Transport", "case_params", "check_table", "failures", "make_run", "parse_exec",
           "run_case", "run_tool_case", "tool_case", "tool_of", "transport_for", "unjudged"]

# Each re-exported name -> the submodule that defines it.
_SOURCES: dict[str, str] = {
    "SDK_VERSION": "cases", "Case": "cases", "CaseTableError": "cases", "case_params": "cases",
    "check_table": "cases", "failures": "cases", "run_case": "cases",
    "run_tool_case": "cases", "tool_case": "cases", "tool_of": "cases",
    "Guest": "guest", "PoolMiss": "guest",
    "unjudged": "plugin",
    "GuestError": "run", "Run": "run", "make_run": "run",
    "HttpAgent": "transport", "Transport": "transport", "parse_exec": "transport",
    "transport_for": "transport",
}


def __getattr__(name: str) -> object:
    # An AttributeError for any other name is load-bearing: `from axltest
    # import cache` falls back to importing the submodule only after it.
    source = _SOURCES.get(name)
    if source is None:
        raise AttributeError(f"module 'axltest' has no attribute {name!r}")
    value = getattr(importlib.import_module(f"axltest.{source}"), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})
