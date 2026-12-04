"""axltest.runner.select.gates against the bash it replaced (host-only).

scripts/which-gates.sh is a shim over gates.py since the port (docs/
AXL-Test-Runner-Port-Design.md §7 P3), which must be byte-identical to the
bash body. Each row of fixtures/which-gates-corpus.txt is run per locale it
names, by the shim, and must give its RECORDED answer (parity.py) on stdout,
stderr and status, byte for byte; record_goldens.py holds the recording to
that bash.

What it runs over is frozen, so no new test or script changes an answer: the
files of one commit (FROZEN, from git history) as a repository of their own,
with the listings that commit's trees register (fixtures/which-gates-listing-*.txt, served by a
fake ctest), the pin a no-op, and lib/stub-symbol-estimate.py for the
estimate. The shim run there is this checkout's: the repository links it.

A FIX LANDED SINCE THE PORT (docs/AXL-Test-Runner-Port-Design.md §6, P6)
makes the shim differ from that bash on purpose. Its rows carry the fix's id
beside the locales (`C !S2 | ARGS`): the recording holds the shim's answer,
and record_goldens.py refuses a marked row whose two answers agree.

LOCAL ONLY: CI's integration job checks out one commit, where neither the
frozen one nor the bash is in history.
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

import parity
from parity import Answer

pytestmark = [pytest.mark.arch("x64"), pytest.mark.local_only]

REPO = Path(__file__).resolve().parents[2]
CORPUS = Path(__file__).resolve().parent / "fixtures" / "which-gates-corpus.txt"
NAME = "which-gates"
FROZEN = "805d735b329171422088b225a825e19b1c391721"
LISTING = "which-gates-listing-{}.txt"
# Lists only for the argv a lister may use: anything else would run the tests.
FAKE_CTEST = """#!/bin/bash
[[ $# -eq 6 && "$1" == --test-dir && "$3 $4 $5" == "-N --show-only=json-v1 --output-junit" ]] \\
    || { echo "fake ctest: not a listing: $*" >&2; exit 64; }
cat "$2/listing.json"
"""
SHIM_MARK = "runner/select/gates.py"
TIMEOUT_S = 300


@dataclass(frozen=True)
class Row:
    """One corpus line: the locales to run it in, the §6 fixes that make the
    shim differ from the bash there, and the arguments."""
    locales: tuple[str, ...]
    fixes: tuple[str, ...]
    args: tuple[str, ...]


def corpus() -> list[Row]:
    rows: list[Row] = []
    for line in CORPUS.read_text(encoding="utf-8").split("\n"):
        if not line.strip() or line.startswith("#"):
            continue
        head, _, args = line.partition(" | ")
        words = head.split()
        fixes = tuple(w[1:] for w in words[1:] if w.startswith("!"))
        assert len(fixes) == len(words) - 1, f"corpus: a word after the locales is not !<fix>: {line}"
        rows.append(Row(tuple(words[0].split(",")), fixes, tuple(shlex.split(args))))
    return rows


ROWS = corpus()


def reference_bash() -> str:
    """The newest committed scripts/which-gates.sh that is still the bash."""
    return parity.reference_bash("scripts/which-gates.sh", SHIM_MARK)


def _do(*argv: str, stdin: bytes | None = None, env: dict[str, str] | None = None) -> bytes:
    r = subprocess.run(argv, input=stdin, env=parity.clean_env() | (env or {}),
                       capture_output=True, check=False)
    assert r.returncode == 0, f"{shlex.join(argv)}: {r.stderr.decode(errors='replace')}"
    return r.stdout


def make_frozen(d: Path) -> Path:
    """The frozen repository (the module docstring) at @d/repo, the fake
    ctest at @d/bin."""
    repo = d / "repo"
    repo.mkdir(parents=True)
    _do("tar", "-x", "-C", str(repo), stdin=_do("git", "-C", str(REPO), "-c", "core.autocrlf=false",
                                                "archive", FROZEN))
    fake = d / "bin" / "ctest"
    fake.parent.mkdir()
    fake.write_text(FAKE_CTEST, encoding="utf-8")
    fake.chmod(0o755)
    for tree in ("x64-debug", "aa64-debug"):
        t = repo / "build" / tree
        t.mkdir(parents=True)
        (t / "CTestTestfile.cmake").touch()
        (t / "CMakeCache.txt").write_text(f"CMAKE_CTEST_COMMAND:INTERNAL={fake}\n", encoding="utf-8")
        lines = (parity.FIXTURES / LISTING.format(tree)).read_text(encoding="utf-8").splitlines()
        tests = [{"name": n, "properties": [{"name": "LABELS", "value": lab.split(",")}]}
                 for n, _, lab in (ln.partition("\t") for ln in lines)]
        (t / "listing.json").write_text(json.dumps({"kind": "ctestInfo", "tests": tests}),
                                        encoding="utf-8")
    for name, real in (("which-gates.sh", "scripts/which-gates.sh"),
                       ("symbol-estimate.py", "test/integration/lib/stub-symbol-estimate.py")):
        (repo / "scripts" / name).unlink()
        (repo / "scripts" / name).symlink_to(REPO / real)
    (repo / "scripts" / "axl-cmake-pin.sh").write_text("axl_use_pinned_cmake() { return 0; }\n",
                                                       encoding="utf-8")
    # git archive leaves a submodule's directory empty; a corpus row names this.
    (repo / "deps" / "mbedtls" / "CMakeLists.txt").touch()
    git = ("git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t",
           "-c", "core.hooksPath=/dev/null")
    for words in (("init", "-q"), ("add", "-A"), ("commit", "-q", "-m", "frozen")):
        _do(*git, *words, env=parity.NO_GIT_CONFIG)
    return d


@pytest.fixture(scope="module")
def frozen() -> Iterator[Path]:
    """The frozen repository, made once for the module and removed after it."""
    with parity.work_dir("gates") as d:
        yield make_frozen(d)


def run(d: Path, argv: list[str], lc_all: str, path_first: Path | None = None) -> Answer:
    path = [*([str(path_first)] if path_first else []), str(d / "bin"), os.environ["PATH"]]
    env = dict(parity.clean_env() | parity.NO_GIT_CONFIG, LC_ALL=lc_all, PATH=":".join(path), WG_EST_LOG=os.devnull,
               WG_EST_RC="0", WG_EST_OUT="2 unit binaries, 3 tests")
    r = subprocess.run(argv, cwd=d / "repo", env=env, stdin=subprocess.DEVNULL, capture_output=True,
                       check=False, timeout=TIMEOUT_S)
    return r.returncode, r.stdout, r.stderr


def bash_answer(d: Path, args: tuple[str, ...], lc_all: str,
                path_first: Path | None = None) -> Answer:
    # `bash -c BODY NAME`: $0 is NAME, so its `cd "$(dirname "$0")/.."` lands
    # at the repository root, and --help reads the (shared) header there.
    return run(d, ["bash", "-c", reference_bash(), "scripts/which-gates.sh", *args], lc_all,
               path_first)


def shim_answer(d: Path, args: tuple[str, ...], lc_all: str,
                path_first: Path | None = None) -> Answer:
    return run(d, [str(d / "repo" / "scripts" / "which-gates.sh"), *args], lc_all, path_first)


def key(row: Row, lc: str) -> str:
    """A row's name in the recording."""
    return f"{lc} | {shlex.join(row.args)}"


def portable(d: Path, answer: Answer) -> Answer:
    """@answer without the directory this run chose."""
    return parity.substitute(answer, {d: "{D}"})


@pytest.mark.est(1)
@pytest.mark.parametrize("row", ROWS, ids=[f"{i:02d}" for i in range(len(ROWS))])
def test_the_shim_answers_as_the_bash_did(frozen: Path, row: Row) -> None:
    for lc in row.locales:
        parity.require_locale(lc)
        assert portable(frozen, shim_answer(frozen, row.args, lc)) \
            == parity.goldens(NAME)[key(row, lc)], f"LC_ALL={lc} which-gates.sh {shlex.join(row.args)}"


def test_every_row_is_recorded_once_and_nothing_else_is() -> None:
    want = [key(r, lc) for r in ROWS for lc in r.locales]
    assert len(set(want)) == len(want), "two rows with one key"
    assert sorted(parity.goldens(NAME)) == sorted(want), "run harness/record_goldens.py"


def test_control_the_reference_is_the_bash_and_the_shim_is_not() -> None:
    ref = reference_bash()
    shim = (REPO / "scripts" / "which-gates.sh").read_text(encoding="utf-8")
    assert SHIM_MARK in shim
    assert "_ct_arch()" in ref and len(ref.split("\n")) > 500


def test_control_the_recording_sees_order_and_content() -> None:
    # The same arguments under two locales order a path list differently, and
    # a different path list differs: the recorded answers are not two empty or
    # identical-by-construction outputs, and a listing was read.
    g = parity.goldens(NAME)
    args = "--files CHANGELOG.md .github/workflows/ci.yml VERSION"
    c, us = g[f"C | {args}"], g[f"en_US.UTF-8 | {args}"]
    assert c[1].split(b"\n")[2:4] == [b"    .github/workflows/ci.yml", b"    CHANGELOG.md"]
    assert us[1].split(b"\n")[2:4] == [b"    CHANGELOG.md", b"    .github/workflows/ci.yml"]
    assert b"ctest=X64:pytest.tools/test_tools.py" in g["C | --porcelain --files tools/grep.c"][1]


def test_a_listing_jq_cannot_read_is_said(frozen: Path, tmp_path: Path) -> None:
    # A jq that exits without reading its input: the port must neither die
    # of the SIGPIPE its write takes (it once did, exit 141) nor say anything
    # but the bash's unlisted= lines.
    fake = tmp_path / "jq"
    fake.write_text("#!/bin/bash\nexit 1\n", encoding="utf-8")
    fake.chmod(0o755)
    args = ("--porcelain", "--files", "tools/grep.c")
    shim = shim_answer(frozen, args, "C", tmp_path)
    assert shim == bash_answer(frozen, args, "C", tmp_path)
    assert b"unlisted=X64 (the listing of build/x64-debug could not be read)\n" in shim[1]


# §6 S2, extended: the runner moved out of scripts/ in the port and, with
# it, lost the routing a harness change has -- the P5 exit run showed
# `which-gates: jobs=` for a runner-only change, so verify --affected ran no
# lint, gate, imggate or qloop job for it. Every job verify runs, now.
RUNNER_PATHS = ("test/axltest/runner/verify.py",
                "test/axltest/runner/select/affected.py",
                "test/axltest/runner/__main__.py",
                "test/axltest/__init__.py",
                "test/axltest/meta.py",
                "scripts/axltest", "scripts/verify.sh", "scripts/which-gates.sh",
                "scripts/affected-tests.py", "scripts/ctest-report.py",
                "test/integration/run-integration.sh",
                # the selector's own readers (the review's M1)
                "scripts/test-images.py", "scripts/image-manifest.py",
                "test/integration/lib/test-cache.sh", "test/integration/lib/build-products.sh")


@pytest.mark.parametrize("path", RUNNER_PATHS)
def test_a_runner_only_change_routes_every_job(frozen: Path, path: str) -> None:
    rc, out, err = shim_answer(frozen, ("--porcelain", "--files", path), "C")
    assert (rc, err) == (0, b""), err
    assert out.split(b"\n")[0] == b"jobs=x64,aa64,lint,gates,imggates,qloop,docs"


def test_control_the_pytest_framework_is_not_the_runner(frozen: Path) -> None:
    # plugin.py is the pytest framework: its tests are selected by the
    # selector, and it routes the gates job alone, as every .py does
    # (check-py-shebang) -- the runner's every-job rule must not swallow it.
    rc, out, _ = shim_answer(frozen, ("--porcelain", "--files",
                              "test/axltest/plugin.py"), "C")
    assert rc == 0
    assert out.split(b"\n")[0] == b"jobs=gates"
