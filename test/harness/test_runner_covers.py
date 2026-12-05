"""axltest covers PATH...: the tests that run a source file (port design §17,
L3), host-only.

It is the no-build preview (select affected --preview: the linker maps, the
Ninja graph, the observed records) with the paths given instead of read from
git, so its answer is the selector's own upper bound. Pinned: that it IS the
preview's (the real tree), how it reads (exact, over a fixed answer), and
what it refuses.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

import axltest.runner.select.affected as affected
from axltest.runner.select import covers

pytestmark = [pytest.mark.arch("x64"), pytest.mark.local_only]

REPO = Path(__file__).resolve().parents[2]
TREE = REPO / "build" / "x64-debug"
STORE = REPO / "test" / "integration" / ".test-observed"
GREP_CASE = "pytest.tools/test_tools.py::test_tool[grep_match]"
GREP_FILE = "pytest.tools/test_tools.py"


def configured() -> None:
    if not (TREE / "CMakeCache.txt").is_file() or not any(TREE.rglob("*.so.map")):
        pytest.fail(f"{TREE} is not configured and built (maps): scripts/axl-build.sh ARCH=x64 all")


def run(capsys: pytest.CaptureFixture[str], argv: list[str],
        picked: list[tuple[str, str]] | None = None) -> tuple[int, str, str]:
    """covers.main(@argv) in-process, over @picked as the preview's answer
    (None: the real preview); its exit, stdout and stderr."""
    capsys.readouterr()
    if picked is None:
        rc = covers.main(argv, str(REPO))
    else:
        with patch.object(affected, "preview", return_value=picked):
            rc = covers.main(argv, str(REPO))
    got = capsys.readouterr()
    return rc, got.out, got.err


def snapshot_store(dest: Path) -> Path:
    """A copy of the observed-record STORE at @dest, to hold it still.

    The store is live: every green test (re)writes its record as it ends, so
    under a concurrent run (verify.sh) a node with no record at one preview
    has one at the next -- and the two previews of one test then judged two
    different stores (a test_ssh_policy.py bundle in one answer and not the
    other). A writer's temporary (a dot file) is left out, and a record that
    vanishes mid-copy is absent from the copy: each file is whole, as the
    writer's rename makes it."""
    dest.mkdir()
    for p in sorted(STORE.rglob("*")) if STORE.is_dir() else []:
        if p.name.startswith(".") or not p.is_file():
            continue
        q = dest / p.relative_to(STORE)
        q.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copyfile(p, q)
        except FileNotFoundError:
            continue
    return dest


def test_its_answer_is_the_previews_for_those_paths(tmp_path: Path) -> None:
    configured()
    store = snapshot_store(tmp_path / "store")
    paths = ({"tools/grep.c"}, set[str](), set[str]())
    with patch.object(affected, "changed_paths", return_value=paths):
        by_git = affected.preview(REPO, TREE, "X64", "HEAD", store, fmt="ctest")
    given = affected.preview(REPO, TREE, "X64", "HEAD", store, fmt="ctest", change=paths)
    assert given == by_git
    # ...and the control: it is no empty agreement -- grep's case (or, when
    # every node of the file is selected, its bundle) is in it.
    assert {n for n, _ in given} & {GREP_CASE, GREP_FILE}


def test_each_test_and_why(capsys: pytest.CaptureFixture[str]) -> None:
    picked = [("unit.AxlTestNet", "preview: AxlTestNet.efi"),
              ("pytest.tools/test_tools.py::test_tool[grep_match]", "preview: tools/grep.efi")]
    assert run(capsys, ["tools/grep.c"], picked) == (0, (
        "covers: tools/grep.c -- 2 test(s) on X64 (an upper bound: the linker maps, the Ninja "
        "graph and the observed records)\n"
        "unit.AxlTestNet\n  because preview: AxlTestNet.efi\n"
        "pytest.tools/test_tools.py::test_tool[grep_match]\n  because preview: tools/grep.efi\n"), "")


def test_a_harness_file_runs_everything_said_once(capsys: pytest.CaptureFixture[str]) -> None:
    picked = [("unit.AxlTestNet", "harness: scripts/run-qemu.sh"),
              ("integration.test-a", "harness: scripts/run-qemu.sh")]
    assert run(capsys, ["scripts/run-qemu.sh"], picked) == (0, (
        "covers: scripts/run-qemu.sh -- harness: every test runs it (2 on X64)\n"), "")


def test_a_file_nothing_runs_says_so(capsys: pytest.CaptureFixture[str]) -> None:
    doc = "/".join(("docs", "ROADMAP.md"))   # pieces: whole, this file would name it
    assert run(capsys, [doc], []) == (0, (
        f"covers: {doc} -- no test runs it on X64 (an upper bound: the linker maps, the "
        "Ninja graph and the observed records)\n"), "")


def test_no_path_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    rc, out, err = run(capsys, [])
    assert (rc, out) == (2, "")
    assert err.startswith("usage: axltest covers"), err


def test_an_unconfigured_tree_is_refused_by_name(capsys: pytest.CaptureFixture[str],
                                                 tmp_path: Path) -> None:
    rc, out, err = run(capsys, ["--tree", str(tmp_path), "--arch", "X64", "tools/grep.c"])
    assert (rc, out, err) == (2, "", f"covers: {tmp_path} is not configured (no CMakeCache.txt) "
                                     f"-- build it once first\n")


def test_the_command_end_to_end() -> None:
    configured()
    r = subprocess.run([str(REPO / "scripts" / "axltest"), "covers", "tools/grep.c"],
                       capture_output=True, text=True, check=False)
    assert (r.returncode, r.stderr) == (0, ""), r.stderr
    names = {ln for ln in r.stdout.splitlines() if not ln.startswith((" ", "covers:"))}
    assert names & {GREP_CASE, GREP_FILE}, r.stdout
    # ...and the control: a file no image is built from reaches none of it.
    # (Assembled from pieces: written whole, this file would name it, and a
    # file a test names is that test's input.)
    doc = "/".join(("docs", "ROADMAP.md"))
    r = subprocess.run([str(REPO / "scripts" / "axltest"), "covers", doc],
                       capture_output=True, text=True, check=False)
    assert (r.returncode, r.stderr) == (0, ""), r.stderr
    assert r.stdout.startswith(f"covers: {doc} -- no test runs it on X64"), r.stdout


@pytest.mark.parametrize(("path", "why"), [
    ("tools/nope.c", "tools/nope.c is no file in the checkout (a deleted one is judged by "
                     "verify.sh --affected, which sees the deletion)"),
    ("../elsewhere.c", "../elsewhere.c is outside the checkout"),
])
def test_a_path_it_cannot_judge_is_refused_by_name(capsys: pytest.CaptureFixture[str],
                                                   path: str, why: str) -> None:
    assert run(capsys, [path], []) == (2, "", f"covers: {why}\n")


def test_an_absolute_path_is_the_checkout_relative_one(capsys: pytest.CaptureFixture[str]) -> None:
    picked = [("unit.AxlTestNet", "preview: AxlTestNet.efi")]
    rel = run(capsys, ["tools/grep.c"], picked)
    assert rel[0] == 0
    assert run(capsys, [str(REPO / "tools" / "grep.c")], picked) == rel


def test_a_tree_whose_name_says_no_arch_needs_one(capsys: pytest.CaptureFixture[str],
                                                 tmp_path: Path) -> None:
    assert run(capsys, ["--tree", str(tmp_path), "tools/grep.c"]) == (
        2, "", f"covers: {tmp_path} names no arch (x64-* or aa64-*): give --arch\n")
