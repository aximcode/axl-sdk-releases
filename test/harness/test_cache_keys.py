"""The skip cache's key readers (scripts/axl_cache_keys.py), host-only.

What a bash test's skip-cache key reads besides its own script: the harness
files, the other tests it names, and the tree files it (or a lib it sources)
spells as a literal path. lib/test-cache.sh's `_tc_*` functions, the
selector (axltest.runner.select.affected) and scripts/check-test-inputs.py
all ask these readers, so they cannot disagree.

Every row runs through BOTH doors: the CLI (what the bash wrappers and the
gate call) and lib/test-cache.sh's own functions (the wrappers themselves),
over one fixture tree that holds every rule the readers state -- each answer
exact.
"""
from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest


REPO = Path(__file__).resolve().parents[2]
CLI = REPO / "scripts" / "axl_cache_keys.py"
TEST_CACHE = REPO / "test" / "integration" / "lib" / "test-cache.sh"

# path -> content (None: a symlink, given as the target in LINKS)
FILES: dict[str, str] = {
    "scripts/a.sh": "",
    "scripts/.hidden": "",
    "scripts/__pycache__/x.pyc": "",
    "scripts/sub/b.py": "",
    "scripts/.dotdir/c.sh": "",
    "test/pool/p.py": "",
    "test/integration/README.md": "",
    "test/integration/common-test.sh": "",
    "test/integration/.last-run-stamp": "",
    "test/integration/fix.c": "",
    "test/integration/fix.cpp": "",
    "test/integration/fix.h": "",
    "test/integration/data.bin": "",
    "test/integration/data/d.json": "",
    "test/integration/data/__pycache__/d.pyc": "",
    "test/integration/fixtures/f.bin": "",
    "test/axltest/__init__.py": "",
    "test/axltest/meta.py": "",
    "test/axltest/other.py": "",
    "test/axltest/runner/r.py": "",
    "test/axltest/runner/.r.swp": "",
    "test/axltest/runner/__pycache__/r.pyc": "",
    "test/integration/lib/x.sh": (
        'source "$SCRIPT_DIR/lib/y.sh"\n'
        '. "${SCRIPT_DIR}/lib/nonexistent.sh"\n'
        'cat "$PROJECT_DIR/libfile.txt"\n'),
    "test/integration/lib/y.sh": 'cat "$PROJECT_DIR/yfile.txt"\n',
    "test/integration/lib/z.sh": 'cat "$PROJECT_DIR/zfile.txt"\n',
    "test/integration/test-a.sh": (
        '#!/bin/bash\n'
        'source "$(dirname "$0")/lib/x.sh"\n'
        '    source "$TESTS_DIR/lib/x.sh"   # twice: one lib\n'
        'echo source "$SCRIPT_DIR/lib/z.sh"   # not a source line\n'
        '"$SCRIPT_DIR/test-b.sh"   # it runs b\n'
        '# test-missing.sh is gone; test-x.nsh is its script\n'
        'cp "$PROJECT_DIR/tools/sshd.conf" "$TEST_STAGING/"\n'
        'cat ${PROJECT_DIR}/docs/a.md\n'
        'X="$PROJECT_DIR/deps/corpus/"\n'
        'Y=$PROJECT_DIR/share/$n\n'
        'Z=$PROJECT_DIR/newdir/$n\n'
        'ls $PROJECT_DIR/build/x64-debug/foo.efi $PROJECT_DIR/build $PROJECT_DIR/out/x\n'
        'ls $PROJECT_DIR/stage/y $PROJECT_DIR/../etc/z $PROJECT_DIR/a/../b $PROJECT_DIR/a/..\n'
        'gcc "$SCRIPT_DIR/fix.c"\n'
        'cat "$(dirname "$0")"/data.bin $(dirname $0)/fix.h\n'
        'cat ${TESTS_DIR}/gone.txt $PROJECT_DIR/dangling $PROJECT_DIR/spaced\\ name\n'),
    "test/integration/test-b.sh": 'cat "$PROJECT_DIR/bfile.txt"   # then test-c.sh\n',
    "test/integration/test-c.sh": 'test-a.sh and test-b.sh again\n',
    "test/integration/test-x.nsh": 'echo $PROJECT_DIR/nshfile.txt\ntest-y.nsh\n',
    "test/integration/test-y.nsh": '',
    "test/integration/test-lone.sh": 'nothing here\n',
    "tools/sshd.conf": "",
    "docs/a.md": "",
    "deps/corpus/one.json": "",
    "share/s.txt": "",
    "libfile.txt": "",
    "yfile.txt": "",
    "zfile.txt": "",
    "bfile.txt": "",
    "nshfile.txt": "",
}
LINKS: dict[str, str] = {
    "scripts/link.sh": "a.sh",              # a symlink is not a harness FILE
    "dangling": "nowhere",                  # names no file: a ref, not an input
}

HARNESS = [
    "scripts/.dotdir/c.sh",
    "scripts/a.sh",
    "scripts/sub/b.py",
    "test/axltest/__init__.py",
    "test/axltest/meta.py",
    "test/axltest/runner/r.py",
    "test/integration/README.md",
    "test/integration/common-test.sh",
    "test/integration/data.bin",
    "test/integration/data/d.json",
    "test/integration/fixtures/f.bin",
    "test/integration/lib/x.sh",
    "test/integration/lib/y.sh",
    "test/integration/lib/z.sh",
    "test/pool/p.py",
]
NAMED_A = [
    "test/integration/test-b.sh",
    "test/integration/test-c.sh",
    "test/integration/test-x.nsh",
    "test/integration/test-y.nsh",
]
INPUTS_A = [
    "bfile.txt",
    "docs/a.md",
    "libfile.txt",
    "nshfile.txt",
    "test/integration/data.bin",
    "test/integration/fix.c",
    "test/integration/fix.h",
    # A path through the test's own directory names a file wherever it is
    # written: the libs it sources, the test it runs.
    "test/integration/lib/x.sh",
    "test/integration/lib/y.sh",
    "test/integration/lib/z.sh",
    "test/integration/test-b.sh",
    "tools/sshd.conf",
    "yfile.txt",
]
# A ref also names what is not there (a deleted fixture); never a directory.
# `spaced\ name` ends at the backslash: the name is cut, never joined.
REFS_A = sorted([*INPUTS_A, "dangling", "newdir", "spaced", "test/integration/gone.txt",
                 "test/integration/lib/nonexistent.sh"])

Run = Callable[..., tuple[int, list[str]]]


@pytest.fixture(scope="module")
def tree(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("keys")
    for rel, text in FILES.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    for rel, target in LINKS.items():
        (root / rel).symlink_to(target)
    return root


def _lines(r: subprocess.CompletedProcess[str]) -> tuple[int, list[str]]:
    return r.returncode, [ln for ln in r.stdout.split("\n") if ln]


def run_cli(root: Path, verb: str, *args: str) -> tuple[int, list[str]]:
    argv = {"harness": ["harness"], "named": ["named"],
            "inputs": ["literals", "inputs"], "refs": ["literals", "refs"]}[verb]
    return _lines(subprocess.run([sys.executable, str(CLI), *argv, *args], cwd=root,
                                 capture_output=True, text=True, check=False,
                                 stdin=subprocess.DEVNULL))


def run_bash(root: Path, verb: str, *args: str) -> tuple[int, list[str]]:
    fn = {"harness": "_tc_harness_files", "named": "_tc_named_tests",
          "inputs": "_tc_literal_inputs", "refs": "_tc_literal_refs"}[verb]
    return _lines(subprocess.run(
        ["bash", "-c", 'source "$1" || exit 99; cd "$2" || exit 98; shift 2; "$@"', "keys",
         str(TEST_CACHE), str(root), fn, *args],
        capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL))


@pytest.fixture(params=["cli", "bash"])
def run(request: pytest.FixtureRequest) -> Run:
    return run_cli if request.param == "cli" else run_bash


def test_harness(tree: Path, run: Run) -> None:
    assert run(tree, "harness") == (0, HARNESS)


def test_harness_refuses_a_missing_root(tree: Path, tmp_path: Path, run: Run) -> None:
    # A find that cannot read is no list: test/pool absent is an error.
    (tmp_path / "scripts").mkdir()
    (tmp_path / "test" / "integration" / "lib").mkdir(parents=True)
    assert run(tmp_path, "harness")[0] != 0
    # ...and the control: the same tree with it present answers.
    (tmp_path / "test" / "pool").mkdir()
    assert run(tmp_path, "harness") == (0, [])


def test_named_follows_the_chain(tree: Path, run: Run) -> None:
    assert run(tree, "named", "test-a.sh") == (0, NAMED_A)
    # c names a and b; a names the rest -- but never c itself.
    assert run(tree, "named", "test-c.sh") == (0, [
        "test/integration/test-a.sh", "test/integration/test-b.sh",
        "test/integration/test-x.nsh", "test/integration/test-y.nsh"])


@pytest.mark.parametrize("test", ["test-lone.sh", "test-nothere.sh"])
def test_named_none(tree: Path, run: Run, test: str) -> None:
    assert run(tree, "named", test) == (0, [])


def test_literal_inputs(tree: Path, run: Run) -> None:
    assert run(tree, "inputs", "test-a.sh", *NAMED_A) == (0, INPUTS_A)


def test_literal_refs(tree: Path, run: Run) -> None:
    assert run(tree, "refs", "test-a.sh", *NAMED_A) == (0, REFS_A)


def test_literal_inputs_of_the_test_alone(tree: Path, run: Run) -> None:
    # No named tests passed: only its own script and the libs it sources.
    assert run(tree, "inputs", "test-a.sh") == (0, [
        "docs/a.md", "libfile.txt", "test/integration/data.bin", "test/integration/fix.c",
        "test/integration/fix.h", "test/integration/lib/x.sh", "test/integration/lib/y.sh",
        "test/integration/lib/z.sh", "test/integration/test-b.sh", "tools/sshd.conf",
        "yfile.txt"])


@pytest.mark.parametrize("verb", ["inputs", "refs"])
def test_literals_of_a_test_not_in_the_tree(tree: Path, run: Run, verb: str) -> None:
    assert run(tree, verb, "test-nothere.sh") == (0, [])


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a mode-000 file")
def test_literals_refuse_an_unreadable_file(tree: Path, tmp_path: Path, run: Run) -> None:
    # grep's 2 is "could not read": no answer, never "no literal".
    root = tmp_path / "t"
    (root / "test" / "integration").mkdir(parents=True)
    script = root / "test" / "integration" / "test-u.sh"
    script.write_text('cat "$PROJECT_DIR/u.txt"\n')
    (root / "u.txt").write_text("")
    assert run(root, "inputs", "test-u.sh") == (0, ["u.txt"])   # the control
    script.chmod(0)
    try:
        assert run(root, "inputs", "test-u.sh")[0] != 0
    finally:
        script.chmod(0o644)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a mode-000 file")
def test_named_refuses_an_unreadable_test(tmp_path: Path, run: Run) -> None:
    # A test it cannot read names no tests it KNOWS of: no answer, so no key
    # (the bash read that as "names nothing" -- a false hit).
    it = tmp_path / "test" / "integration"
    it.mkdir(parents=True)
    (it / "test-p.sh").write_text("test-q.sh\n")
    (it / "test-q.sh").write_text("")
    assert run(tmp_path, "named", "test-p.sh") == (0, ["test/integration/test-q.sh"])  # control
    (it / "test-q.sh").chmod(0)
    try:
        assert run(tmp_path, "named", "test-p.sh")[0] != 0
    finally:
        (it / "test-q.sh").chmod(0o644)


def test_table_is_each_tests_literal_inputs(tree: Path) -> None:
    # test-cache.sh --literals (the gate and the census; its bash door is
    # theirs to test, since it runs in the real checkout): TEST<TAB>PATH, each
    # test by its base name, the literals of the tests it names included --
    # b names c, which names a: both chains reach a's, so their inputs are a's;
    # test-lone names nothing and spells no path, so it prints no line.
    r = subprocess.run([sys.executable, str(CLI), "table", "test-b.sh",
                        "test/integration/test-c.sh", "test-lone.sh"],
                       cwd=tree, capture_output=True, text=True, check=False)
    assert (r.returncode, r.stderr) == (0, "")
    assert r.stdout == "".join(f"{t}\t{p}\n" for t in ("test-b.sh", "test-c.sh") for p in INPUTS_A)


def test_a_name_that_is_not_utf8_is_printed_as_its_bytes(tmp_path: Path) -> None:
    for d in ("scripts", "test/pool", "test/integration/lib"):
        (tmp_path / d).mkdir(parents=True)
    (tmp_path / os.fsdecode(b"scripts/bad\xff")).write_text("")
    r = subprocess.run([sys.executable, str(CLI), "harness"], cwd=tmp_path,
                       capture_output=True, check=False)
    assert (r.returncode, r.stdout, r.stderr) == (0, b"scripts/bad\xff\n", b"")
