"""axltest.runner.select.layout: the test tree's layout as selection reads it
(docs/AXL-Test-Runner-Port-Design.md §17), host-only.

FRAMEWORK_READ_RE decides which BASH tests a pytest-framework change selects:
each row is a shape a real test/integration/*.sh uses to run the framework's
code, and each control a line that does not (a bare checkout path every bash
test names for its own fixtures).
"""
from __future__ import annotations

import re

import pytest

from axltest.runner.select import layout


READS = {
    # test-pool-default-socket.sh: python in the pytest root, importing it.
    "import": '(cd "$PROJECT_DIR/test" && python3 -c \'import axltest\')',
    "from-import": "from axltest.plugin import pool_socket",
    # test-check-test-est.sh: a stub root whose conftest loads the real plugin
    # as a dotted name, handed over as AXL_EST_PYTEST_DIR.
    "plugin-by-name": 'pytest_plugins = ("axltest.plugin",)',
    "est-pytest-dir": 'pygate() { AXL_EST_PYTEST_DIR="$PS" gate; }',
    # test-ctest-pool-resource.sh: the registration handed a pytest root.
    "pytest-dir": 'AXL_IT_CACHE=0 AXL_PYTEST_DIR="$PROJECT_DIR/test" \\',
    # test-release-suite.sh: the framework's files by path.
    "path": 'cp "$PROJECT_DIR/test/axltest/__init__.py" "$REPO/test/axltest/"',
    "conftest": 'cat "$PROJECT_DIR/test/conftest.py"',
    "harness": 'python3 "$PROJECT_DIR/test/harness/parity.py"',
}
NOT_READS = {
    "fixture": 'cp "$PROJECT_DIR/test/spd/fixtures/x.bin" "$TEST_STAGING/"',
    "bash-lib": 'source "$PROJECT_DIR/test/integration/lib/discover.sh"',
    "root-alone": 'cd "$PROJECT_DIR/test"',
    "word": "echo axltest is the framework",
    "longer-name": 'cp "$X/mytest/axltest/a" .',
    "other-dir-var": "MY_PYTEST_DIRS=1",
}


@pytest.mark.parametrize("line", READS.values(), ids=READS.keys())
def test_a_bash_test_that_runs_the_framework_is_a_reader(line: str) -> None:
    assert re.search(layout.FRAMEWORK_READ_RE, line), line


@pytest.mark.parametrize("line", NOT_READS.values(), ids=NOT_READS.keys())
def test_control_a_line_that_runs_none_of_it_is_not(line: str) -> None:
    assert not re.search(layout.FRAMEWORK_READ_RE, line), line


# -- the module is the path (§17 L2) ------------------------------------------

KNOWN = ["data", "gfx", "harness", "net", "spd", "tools", "util"]


@pytest.mark.parametrize(("rel", "want"), [
    ("tools/test_tools.py", "tools"),
    ("tools/sshd/test_sshd.py", "tools"),
    ("net/jose/test_jose_cc.py", "net"),
    ("net/test_net_live.py", "net"),
    ("harness/test_runner_layout.py", "harness"),
    ("util/test_time.py", "util"),
    ("test_at_the_root.py", None),
    ("axltest/test_x.py", None),
    ("integration/test_x.py", None),
    ("fixtures/test_x.py", None),
])
def test_a_tests_module_is_its_top_directory(rel: str, want: str | None) -> None:
    assert layout.module_of(rel) == want


MODULE_ROWS: list[tuple[str | None, tuple[object, ...], tuple[str | None, list[str]]]] = [
    # Under the tree's pytest root: the directory, and no marker.
    ("tools/test_a.py", (), ("tools", [])),
    ("net/jose/test_a.py", (), ("net", [])),
    ("tools/test_a.py", ("tools",),
     ("tools", ["module(...) is the directory here (tools): remove the marker"])),
    ("bogus/test_a.py", (),
     (None, ["bogus/ is no module directory: a src/ directory, tools, or harness "
             "(docs/AXL-Test-Runner-Port-Design.md §17)"])),
    ("test_a.py", (),
     (None, ["test_a.py is in no module directory: a src/ directory, tools, or harness "
             "(docs/AXL-Test-Runner-Port-Design.md §17)"])),
    # Elsewhere (a stub pytest root, a pytester file): it names its own.
    (None, ("tools",), ("tools", [])),
    (None, (), (None, ["needs exactly one module(NAME) marker"])),
    (None, ("nope",), (None, ["module 'nope' is not one of: " + ", ".join(KNOWN)])),
]


@pytest.mark.parametrize(("rel", "marker", "want"), MODULE_ROWS)
def test_the_module_comes_from_the_path_or_outside_the_tree_the_marker(
        rel: str | None, marker: tuple[object, ...],
        want: tuple[str | None, list[str]]) -> None:
    assert layout.module_errors(rel, marker, KNOWN) == want
