"""The test tree's layout, as selection reads it (docs/AXL-Test-Runner-Port-Design.md
§17: module first). One copy: which-gates (gates.py) and the selector
(affected.py) both ask it, so a path is the same kind of file to each.

    test/<module>/          a module's unit C (axl-test-*.c), pytest files, fixtures/
    test/axltest/           the pytest framework (and the runner, axltest.runner)
    test/integration/       the bash tests and their harness, until P9 converts them
    test/fuzz/ pool/ fixtures/   their own builds and tools, and hardware dumps
"""
from __future__ import annotations

# A pytest test's CTest name is `pytest.<its path under PY_ROOT>`.
PY_ROOT = "test/"
# Under test/ but no part of the pytest tree: the bash tests and their
# harness, the fuzz build, the pool client, the hardware dumps.
NOT_PY = ("test/integration/", "test/fuzz/", "test/pool/", "test/fixtures/")
# C and C++: a unit binary's source or header (or a gate's compile fixture),
# judged by the bytes of the images it builds, never as pytest framework.
C_SUFFIXES = (".c", ".h", ".cpp", ".hpp")
# The unit build's own file is the build's (a CMakeLists.txt), not pytest's.
NOT_PY_FILES = ("test/CMakeLists.txt",)
# A bash test that runs the pytest framework's code: it names the framework
# (or the harness tests' helpers) by path, imports axltest or names one of its
# modules (a stub root's `pytest_plugins = ("axltest.plugin",)`), or hands
# the registration a pytest root (AXL_PYTEST_DIR=, or the est gate's
# AXL_EST_PYTEST_DIR=). Not a bare "$PROJECT_DIR/test": every bash test names
# that, for its own fixtures. harness/test_runner_layout.py holds each shape.
FRAMEWORK_READ_RE = (r"(?<![\w.-])test/(?:axltest|conftest\.py|pytest\.ini|harness)(?![\w.-])"
                     r"|(?<![\w.-])(?:import|from)\s+axltest\b"
                     r"|(?<![\w.-])axltest\.[A-Za-z_]"
                     r"|(?<![\w])AXL_(?:EST_)?PYTEST_DIR=")


def in_py_tree(path: str) -> bool:
    """Is @path (relative to the checkout) part of the pytest tree: a test
    file, prose, or the framework (any other file a test may import or read)?"""
    return (path.startswith(PY_ROOT) and not path.startswith(NOT_PY)
            and not path.endswith(C_SUFFIXES) and path not in NOT_PY_FILES)


def is_unit_c(path: str) -> bool:
    """Is @path C or C++ a unit binary (or a compile fixture) is built from:
    under test/, outside the bash tests and the fuzz build?"""
    return (path.startswith(PY_ROOT) and not path.startswith(("test/integration/", "test/fuzz/"))
            and path.endswith(C_SUFFIXES))


# The top-level directories of test/ that are no module: the framework, and
# the trees that are not pytest's (NOT_PY).
NOT_MODULE = ("axltest", "integration", "fuzz", "pool", "fixtures")
_WHERE = "a src/ directory, tools, or harness (docs/AXL-Test-Runner-Port-Design.md §17)"


def module_of(rel: str) -> str | None:
    """The module of a test file at @rel (relative to test/): its top
    directory (net/jose/x.py is net's, tools/sshd/x.py the tools'); None for a
    file at the root or in a directory that is no module."""
    parts = rel.split("/")
    if len(parts) < 2 or parts[0] in NOT_MODULE:
        return None
    return parts[0]


def module_errors(rel: str | None, marker: tuple[object, ...],
                  known: list[str]) -> tuple[str | None, list[str]]:
    """A test's module and what is wrong with how it is stated. Under the
    tree's pytest root (@rel, relative to test/) the directory IS the module,
    so a module(...) @marker there is refused: it could only disagree. A test
    elsewhere (@rel None: a stub pytest root, a pytester file) has no such
    directory and names its own, one of @known."""
    if rel is not None:
        m = module_of(rel)
        if m is None:
            return None, [f"{rel} is in no module directory: {_WHERE}"]
        if m not in known:
            return None, [f"{m}/ is no module directory: {_WHERE}"]
        return m, ([f"module(...) is the directory here ({m}): remove the marker"] if marker else [])
    if len(marker) != 1 or not isinstance(marker[0], str):
        return None, ["needs exactly one module(NAME) marker"]
    if marker[0] not in known:
        return None, [f"module {marker[0]!r} is not one of: {', '.join(known)}"]
    return marker[0], []


# What test/ may hold (§17), which gate.check-test-layout enforces.
# Its top-level directories besides the src/ modules:
KEPT_DIRS = ("axltest", "harness", "tools", "net", "integration", "fuzz", "pool", "fixtures")
# ...the files at its root:
ROOT_FILES = ("conftest.py", "pytest.ini", "pyrightconfig.json", "requirements.txt",
              "README.md", "CMakeLists.txt", "axl-test.h", "axl-test-flushfail-fs.h")
# ...net's features (test/net/<feature>/; test/net/ itself for a test that
# spans them):
NET_FEATURES = ("ssh", "http", "tcp", "udp", "tls", "crypto", "jose", "url")
# ...the directories pytest never enters, at any depth (pytest.ini's
# norecursedirs; at the top they are NOT_PY):
NO_RECURSE = ("integration", "fuzz", "pool", "fixtures")


def under_layout_gate(path: str) -> bool:
    """Does gate.check-test-layout judge where @path sits: anything under
    test/ but the fuzz build and the pool client?"""
    return path.startswith(PY_ROOT) and not path.startswith(("test/fuzz/", "test/pool/"))
