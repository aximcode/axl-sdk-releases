#!/bin/bash
# make-pytest-fixtures.sh -- regenerate pytest.xml, the fixture
# test-ctest-report.sh renders pytest tests' result lines from.
#
# A REAL ctest run of REAL pytest sessions with the axltest plugin loaded
# (test/integration/py/axltest/plugin.py prints each CTest test's result
# line), registered the way cmake/AxlPytest.cmake registers them: one test
# per node (labels pytest;case) and one bundled file (labels
# integration;pytest;bundle, --axl-bundle), SKIP_RETURN_CODE 77,
# --axl-retry=1. So the JUnit schema is ctest's and the lines are the
# plugin's -- never a hand-written belief about either. Host-only: no test
# here takes a guest.
#
# Usage: test/integration/fixtures/ctest-report/make-pytest-fixtures.sh
source "$(dirname "${BASH_SOURCE[0]}")/../../../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TREE="$(cd "$HERE/../../../.." && pwd)"
# The CMake CI and the release use (scripts/axl-cmake-pin.sh).
source "$TREE/scripts/axl-cmake-pin.sh"
axl_use_pinned_cmake || exit 1
W=$(mktemp -d); axl_trap_exit 'rm -rf "$W"'

# Each test runs in its own copy of the files: test_flaky counts its attempts
# in the working directory, and the bundle runs it too.
cat > "$W/test_cr.py" <<'EOF'
import pytest
from pathlib import Path
import axltest
pytestmark = pytest.mark.module("tools")
def test_pass(): pass
def test_fail(): assert False, "boom"
def test_skip(): pytest.skip("no widget here")
def test_unjudged(): axltest.unjudged("1 timing bound missed while starved")
def test_flaky():
    n = int(Path("count").read_text()) if Path("count").exists() else 0
    Path("count").write_text(str(n + 1))
    assert n >= 1, "first attempt fails"
@pytest.mark.parametrize("tool", ["grep_match"])
def test_tool(tool): pass
EOF
cat > "$W/test_ok.py" <<'EOF'
import pytest
pytestmark = pytest.mark.module("tools")
def test_a(): pass
def test_b(): pytest.skip("not here")
EOF

py=$(command -v python3)
pp="$TREE/test/integration/py:$TREE/test/pool:$TREE/test/integration/lib"
n=0
# t NAME LABELS ARGS... -- one CTest test running pytest ARGS in a fresh copy.
t() {
    local name="$1" labels="$2"; shift 2
    n=$((n + 1)); mkdir -p "$W/run/$n"; cp "$W"/test_*.py "$W/run/$n/"
    printf 'add_test(NAME [==[%s]==] COMMAND [==[%s]==] -m pytest -q -p no:cacheprovider -p axltest.plugin --axl-arch=X64 --axl-retry=1' \
        "$name" "$py"
    printf ' [==[%s]==]' "$@"
    printf ')\nset_tests_properties([==[%s]==] PROPERTIES LABELS [==[%s]==] SKIP_RETURN_CODE 77 WORKING_DIRECTORY [==[%s]==] ENVIRONMENT [==[PYTHONPATH=%s]==])\n' \
        "$name" "$labels" "$W/run/$n" "$pp"
}
mkdir -p "$W/p"
{
    echo 'cmake_minimum_required(VERSION 3.29)'; echo 'project(fx NONE)'; echo 'enable_testing()'
    for node in test_pass test_fail test_skip test_unjudged test_flaky 'test_tool[grep_match]'; do
        t "pytest.test_cr.py::$node" "pytest;case;module:tools" "test_cr.py::$node"
    done
    t pytest.test_cr.py "integration;pytest;bundle;bundle:tools" --axl-bundle test_cr.py
    t pytest.test_ok.py "integration;pytest;bundle;bundle:tools" --axl-bundle test_ok.py
} > "$W/p/CMakeLists.txt"
cmake -S "$W/p" -B "$W/p/b" > /dev/null
ctest --test-dir "$W/p/b" --output-junit "$W/raw.xml" \
      --test-output-size-passed 65536 --test-output-size-failed 65536 > /dev/null 2>&1 || true
# The run's paths are this machine's: replace them, so the fixture is the
# same wherever it is regenerated (ctest records the command line and its
# working directory in the JUnit file).
sed -e "s|$W|/fx|g" -e "s|$TREE|/tree|g" -e "s|$py|python3|g" "$W/raw.xml" > "$HERE/pytest.xml"
echo "wrote $HERE/pytest.xml"
