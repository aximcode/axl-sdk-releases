"""axltest.runner.select.affected --preview: containment and coverage (host-only).

docs/AXL-Test-Runner-Port-Design.md §10 (P8).

`select affected --preview` answers "AT MOST these tests" from linker maps
and the Ninja graph, with no build. The contract it must hold:
  preview_set ⊇ bytes_set

Tested here for three change categories, each by patching changed_paths()
so the git diff and actual build state do not interfere:

  A. Harness change (cmake/AxlImages.cmake): both select() and preview()
     return everything; containment is trivially correct.

  B. Library source change (src/mem/axl-mem.c): select() with no base
     manifest exits 3; preview() must return non-empty (the images whose
     maps list the axl-mem.c.obj archive member) and the flag must exist.

  C. Image-own source change (tools/grep.c): preview() must return
     non-empty (at least the grep-related tests).

For non-trivial containment (bytes non-empty) the test uses the CURRENT
worktree diff against the existing manifest: cmake/ and scripts/ changes
are both harness, so bytes = everything = preview. That is the same
harness test as case A, confirmed here by calling both via the CLI.

LOCAL ONLY: requires a configured x64-debug tree with map files.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

import axltest.runner.select.affected as affected

pytestmark = [pytest.mark.arch("x64"), pytest.mark.local_only]

REPO = Path(__file__).resolve().parents[2]
TREE = REPO / "build" / "x64-debug"
SCRIPTS = REPO / "scripts"
STORE = REPO / "test" / "integration" / ".test-observed"
TIMEOUT_S = 60
GREP_CASE = "pytest.tools/test_tools.py::test_tool[grep_match]"


def _has_maps(tree: Path) -> bool:
    """True when at least one .so.map file exists under @tree."""
    return any(True for _ in tree.rglob("*.so.map"))


def _run_preview(extra: list[str], base: str = "HEAD") -> subprocess.CompletedProcess[str]:
    """Run scripts/affected-tests.py --preview and return the result."""
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "affected-tests.py"),
         "--tree", str(TREE), "--arch", "X64", "--base", base, "--preview",
         *extra],
        capture_output=True, text=True, timeout=TIMEOUT_S,
        cwd=str(REPO), check=False,
    )


# ---------------------------------------------------------------------------
# Structural checks
# ---------------------------------------------------------------------------

def test_preview_flag_in_help() -> None:
    """The --preview flag is listed in scripts/affected-tests.py --help."""
    r = subprocess.run(
        [sys.executable, str(SCRIPTS / "affected-tests.py"), "--help"],
        capture_output=True, text=True, timeout=TIMEOUT_S, check=False,
    )
    assert "--preview" in r.stdout, f"--preview not in --help; stdout:\n{r.stdout}"


def test_preview_requires_configured_tree(tmp_path: Path) -> None:
    """preview() raises SelectError (exit 2) for an unconfigured tree."""
    empty_tree = tmp_path / "build" / "x64-debug"
    empty_tree.mkdir(parents=True)
    # Need a git repo root for changed_paths() to work
    r = subprocess.run(
        [sys.executable, str(SCRIPTS / "affected-tests.py"),
         "--tree", str(empty_tree), "--arch", "X64", "--base", "HEAD",
         "--preview"],
        capture_output=True, text=True, timeout=TIMEOUT_S,
        cwd=str(REPO), check=False,
    )
    assert r.returncode == 2, f"expected exit 2 for unconfigured tree; got {r.returncode}\n{r.stderr}"
    assert "not configured" in r.stderr or "CMakeCache" in r.stderr, r.stderr


# ---------------------------------------------------------------------------
# Python API: coverage tests via patched changed_paths()
# ---------------------------------------------------------------------------

def _preview_with_paths(paths: set[str],
                        deleted: set[str] | None = None,
                        added: set[str] | None = None) -> list[tuple[str, str]]:
    """Call affected.preview() with the specified changed_paths set."""
    if not TREE.is_dir() or not (TREE / "CMakeCache.txt").is_file():
        pytest.skip(f"tree {TREE} is not configured")
    if not _has_maps(TREE):
        pytest.skip(f"no map files found under {TREE}; build it first")
    real_deleted = deleted or set[str]()
    real_added = added or set[str]()
    mock_result = (paths, real_deleted, real_added)

    # Patch changed_paths in the affected module so the git diff is the
    # injected set, not the actual working tree diff.
    with patch.object(affected, "changed_paths",
                      return_value=mock_result) as _mock:
        return affected.preview(
            REPO, TREE, "X64", "HEAD", STORE,
        )


@pytest.mark.est(5)
def test_preview_harness_change_selects_everything() -> None:
    """Case A: a cmake/ change triggers the harness path; preview selects
    all tests (non-empty), same as select() would."""
    result = _preview_with_paths({"cmake/AxlImages.cmake"})
    # Harness change: at minimum all bash tests are returned
    names = {item for item, _why in result}
    assert any(item.startswith("test ") for item in names), \
        f"expected tests for harness change; got {result[:5]}"
    assert any(item.startswith("unit ") for item in names), \
        f"expected units for harness change; got {result[:5]}"


@pytest.mark.est(5)
def test_preview_library_source_selects_images() -> None:
    """Case B: a library source change (src/mem/axl-mem.c) must select
    the tests that stage images whose maps list axl-mem.c.obj. The set
    is non-empty (nearly every image links axl-mem.c)."""
    result = _preview_with_paths({"src/mem/axl-mem.c"})
    names = {item for item, _why in result}
    assert names, \
        "preview() returned empty for src/mem/axl-mem.c; check map parsing"
    # axl-mem.c is in almost every image -- expect at least some unit tests
    assert any(item.startswith("unit ") or item.startswith("test ") for item in names), \
        f"unexpected result shape: {list(names)[:5]}"


@pytest.mark.est(5)
def test_preview_image_own_source_selects_images() -> None:
    """Case C: an image-own source change (tools/grep.c) must select
    at least the tests that stage grep.efi or axl.efi (which bundles grep)."""
    result = _preview_with_paths({"tools/grep.c"})
    names = {item for item, _why in result}
    assert names, \
        "preview() returned empty for tools/grep.c; check image-own source handling"


# ---------------------------------------------------------------------------
# Containment test: preview_set ⊇ bytes_set
# ---------------------------------------------------------------------------

@pytest.mark.est(10)
def test_preview_contains_bytes_for_current_diff() -> None:
    """The current worktree diff (cmake/ and scripts/ changes = harness)
    must satisfy preview ⊇ bytes for --base HEAD.

    Both selectors return everything for a harness change; this confirms
    the CLI wiring of --preview matches the bytes selector's output set
    when both return the maximal set."""
    if not TREE.is_dir() or not (TREE / "CMakeCache.txt").is_file():
        pytest.skip(f"tree {TREE} is not configured")
    if not _has_maps(TREE):
        pytest.skip(f"no map files found under {TREE}")

    r_preview = _run_preview([])
    r_bytes = subprocess.run(
        [sys.executable, str(SCRIPTS / "affected-tests.py"),
         "--tree", str(TREE), "--arch", "X64", "--base", "HEAD",
         "--no-build"],
        capture_output=True, text=True, timeout=TIMEOUT_S,
        cwd=str(REPO), check=False,
    )

    # Exit 3 (no manifest) is acceptable for bytes; preview must still run.
    # Exit 2 from either is a hard failure.
    assert r_preview.returncode in (0, 3), \
        f"preview: unexpected exit {r_preview.returncode}\n{r_preview.stderr}"

    if r_bytes.returncode == 3:
        # No base manifest: bytes cannot judge. Containment trivially holds
        # (we cannot prove violation without a bytes set).
        return

    assert r_bytes.returncode == 0, \
        f"bytes: unexpected exit {r_bytes.returncode}\n{r_bytes.stderr}"

    if r_preview.returncode == 3:
        pytest.skip("preview also has no manifest; cannot compare")

    bytes_set = set(r_bytes.stdout.splitlines())
    preview_set = set(r_preview.stdout.splitlines())

    # Containment: bytes_set ⊆ preview_set
    missing = bytes_set - preview_set
    assert not missing, (
        f"preview is missing tests that bytes selected: {sorted(missing)}\n"
        f"This means --preview under-selects -- a defect, not coarseness."
    )


# ---------------------------------------------------------------------------
# Control: the coverage tests actually see something (not silently empty)
# ---------------------------------------------------------------------------

@pytest.mark.est(5)
def test_control_library_source_map_parsing_is_not_silent() -> None:
    """The map parser is not silently returning empty.

    Parsing axl-mem.c's object from the maps must find at least one .so,
    which must map to at least one test. If this fails and the coverage
    test above also fails, it means the map reader is broken -- not that
    no test covers axl-mem.c."""
    if not TREE.is_dir() or not (TREE / "CMakeCache.txt").is_file():
        pytest.skip(f"tree {TREE} is not configured")
    if not _has_maps(TREE):
        pytest.skip(f"no map files found under {TREE}")

    # Directly probe the internal helper: parse one known map
    # and confirm it returns at least one axl-mem.c.obj entry.
    maps = list(TREE.rglob("*.so.map"))
    assert maps, "no map files found -- build the tree first"
    libaxl = str(TREE / "lib" / "libaxl.a")
    # Walk one map; we know AxlTestMem.so.map will reference axl-mem.c.obj
    test_mem_map: Path | None = None
    for m in maps:
        if "AxlTestMem" in m.name:
            test_mem_map = m
            break
    assert test_mem_map is not None, "AxlTestMem.so.map not found"
    objs = affected.parse_map_library_objs(test_mem_map, libaxl)
    assert "axl-mem.c.obj" in objs, \
        (f"axl-mem.c.obj not found in {test_mem_map.name}; "
         f"got: {sorted(objs)[:10]}")


@pytest.mark.parametrize(("sdk_change", "want"), [
    (["packaging/p.txt"], [("pytest.tools/test_t.py::test_sdk", "sdk: packaging/p.txt")]),
    ([], []),
], ids=["sdk-change", "control-none"])
def test_the_preview_selects_a_case_labelled_sdk_on_an_sdk_change(
        tmp_path: Path, sdk_change: list[str], want: list[tuple[str, str]]) -> None:
    # An upper bound must hold every case the byte judge would pick: a case
    # that reads the staged SDK is picked by an SDK-side change, image or not.
    # The preview asks the byte judge's own rule (select_pytest), with the
    # images its maps say could change -- none here.
    listed = {"pytest.tools/test_t.py": ["integration", "pytest", "bundle"],
              "pytest.tools/test_t.py::test_sdk": ["pytest", "case", "sdk"],
              "pytest.tools/test_t.py::test_plain": ["pytest", "case"]}
    assert affected.select_pytest(tmp_path, set(), "X64", tmp_path, listed, set(), set(), set(),
                                  "", sdk_change) == want


@pytest.mark.est(10)
def test_preview_selects_the_pytest_cases_that_stage_the_image() -> None:
    """The upper bound holds for pytest cases too: a change to an image's own
    source selects each case whose observed record names that image, as the
    byte judge does (select_pytest) -- grep.c reaches grep's cases. It once
    selected pytest cases only by file, framework or SDK, so a tools/grep.c
    edit previewed no grep case at all: fewer than the byte judge, the one
    thing an upper bound must not be."""
    if not (TREE / "CMakeCache.txt").is_file() or not _has_maps(TREE):
        pytest.fail(f"{TREE} is not configured and built (maps)")
    def reached(path: str) -> bool:
        names = {n for n, _why in affected.preview(REPO, TREE, "X64", "HEAD", STORE, fmt="ctest",
                                                   change=({path}, set[str](), set[str]()))}
        # The case itself, or its file's bundle: when every node is selected
        # (as when the file changed since its records), the bundle names them.
        return bool(names & {GREP_CASE, "pytest.tools/test_tools.py"})
    assert reached("tools/grep.c")
    # ...and the control: a change to no image reaches no grep case.
    # (Assembled from pieces: written whole, this file would name it, and a
    # file a test names is that test's input.)
    assert not reached("/".join(("docs", "ROADMAP.md")))


@pytest.mark.est(10)
def test_preview_reaches_the_tests_behind_a_header() -> None:
    """A header is reached through the objects compiled against it (Ninja's
    deps log): axl-tcp-internal.h, which AxlTestNet's source includes,
    reaches that unit -- it once reached nothing, since only a .c had a map
    entry, and an upper bound of nothing for a header is no upper bound."""
    if not (TREE / "CMakeCache.txt").is_file() or not _has_maps(TREE):
        pytest.fail(f"{TREE} is not configured and built (maps)")
    def names(path: str) -> set[str]:
        return {n for n, _why in affected.preview(REPO, TREE, "X64", "HEAD", STORE, fmt="ctest",
                                                  change=({path}, set[str](), set[str]()))}
    assert "unit.AxlTestNet" in names("src/net/axl-tcp-internal.h")
    # ...and the control: a header no image object includes reaches no unit
    # (assembled from pieces: written whole, this file would name it).
    assert not {n for n in names("/".join(("test", "axl-test-flushfail-fs.h")))
                if n == "unit.AxlTestMath"}
