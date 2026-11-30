"""axltest.runner.select.gates against the bash it replaced (host-only).

scripts/which-gates.sh is a shim over gates.py since the port (docs/
AXL-Test-Runner-Port-Design.md §7 P3), which must be byte-identical to the
bash body. Each row of fixtures/which-gates-corpus.txt is run twice per
locale it names -- by that bash, read from git history (the newest commit
whose scripts/which-gates.sh is not the shim), and by the shim -- and the two
must agree on stdout, stderr and status, byte for byte. Both run against this
checkout and its build trees, so they see the same tests, registration and
listing.

LOCAL ONLY: CI's integration job checks out one commit, where the bash is
not in history to compare against. The corpus is not the only pin:
test-select-characterise-selftest.sh, test-gate-scoping-selftest.sh and the
frontends' goldens run the shim itself.
"""
from __future__ import annotations

import os
import shlex
import subprocess
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import pytest

pytestmark = [pytest.mark.module("harness"), pytest.mark.arch("x64"), pytest.mark.local_only]

REPO = Path(__file__).resolve().parents[4]
CORPUS = Path(__file__).resolve().parent / "fixtures" / "which-gates-corpus.txt"
SHIM_MARK = "runner/select/gates.py"
TIMEOUT_S = 300


@dataclass(frozen=True)
class Row:
    """One corpus line: the locales to run it in, and the arguments."""
    locales: tuple[str, ...]
    args: tuple[str, ...]


def corpus() -> list[Row]:
    rows: list[Row] = []
    for line in CORPUS.read_text(encoding="utf-8").split("\n"):
        if not line.strip() or line.startswith("#"):
            continue
        locales, _, args = line.partition(" | ")
        rows.append(Row(tuple(locales.split(",")), tuple(shlex.split(args))))
    return rows


ROWS = corpus()


@cache
def reference_bash() -> str:
    """The newest committed scripts/which-gates.sh that is still the bash."""
    log = subprocess.run(["git", "-C", str(REPO), "log", "--format=%H", "--",
                          "scripts/which-gates.sh"],
                         capture_output=True, text=True, check=False)
    assert log.returncode == 0, log.stderr
    for sha in log.stdout.split():
        text = subprocess.run(["git", "-C", str(REPO), "show", f"{sha}:scripts/which-gates.sh"],
                              capture_output=True, text=True, check=False).stdout
        if text and SHIM_MARK not in text:
            return text
    pytest.fail("no pre-port scripts/which-gates.sh in this clone's history "
                "(a shallow clone has none): nothing to compare the port against")


def run(argv: list[str], lc_all: str, path_first: Path | None = None) -> tuple[int, bytes, bytes]:
    env = dict(os.environ, LC_ALL=lc_all)
    if path_first is not None:
        env["PATH"] = f"{path_first}:{env.get('PATH', '')}"
    r = subprocess.run(argv, cwd=REPO, env=env, capture_output=True, check=False,
                       timeout=TIMEOUT_S)
    return r.returncode, r.stdout, r.stderr


def bash_answer(args: tuple[str, ...], lc_all: str) -> tuple[int, bytes, bytes]:
    # `bash -c BODY NAME`: $0 is NAME, so its `cd "$(dirname "$0")/.."` lands
    # at the repository root, and --help reads the (shared) header there.
    return run(["bash", "-c", reference_bash(), "scripts/which-gates.sh", *args], lc_all)


def shim_answer(args: tuple[str, ...], lc_all: str) -> tuple[int, bytes, bytes]:
    return run([str(REPO / "scripts" / "which-gates.sh"), *args], lc_all)


def locale_installed(name: str) -> bool:
    r = subprocess.run(["locale", "-a"], capture_output=True, text=True, check=False)
    want = name.lower().replace("-", "")
    return any(line.lower().replace("-", "") == want for line in r.stdout.split("\n"))


@pytest.mark.est(20)
@pytest.mark.parametrize("row", ROWS, ids=[f"{i:02d}" for i in range(len(ROWS))])
def test_the_shim_answers_as_the_bash_did(row: Row) -> None:
    for lc in row.locales:
        assert lc == "C" or locale_installed(lc), f"locale {lc} is not installed (locale -a)"
        bash = bash_answer(row.args, lc)
        shim = shim_answer(row.args, lc)
        assert shim == bash, f"LC_ALL={lc} which-gates.sh {shlex.join(row.args)}"


def test_control_the_reference_is_the_bash_and_the_shim_is_not() -> None:
    ref = reference_bash()
    shim = (REPO / "scripts" / "which-gates.sh").read_text(encoding="utf-8")
    assert SHIM_MARK in shim
    assert "_ct_arch()" in ref and len(ref.split("\n")) > 500


def test_control_the_comparison_sees_order_and_content() -> None:
    # The same bash under two locales orders a path list differently, and a
    # different path list differs: an equality between bash and shim is not
    # two empty or identical-by-construction outputs.
    args = ("--files", "CHANGELOG.md", ".github/workflows/ci.yml")
    c, us = bash_answer(args, "C"), bash_answer(args, "en_US.UTF-8")
    assert c[1] != us[1]
    assert c[1].split(b"\n")[2:4] == [b"    .github/workflows/ci.yml", b"    CHANGELOG.md"]
    assert us[1].split(b"\n")[2:4] == [b"    CHANGELOG.md", b"    .github/workflows/ci.yml"]
    assert bash_answer(("--porcelain", "--files", "VERSION"), "C") \
        != shim_answer(("--porcelain", "--files", "scripts/lint.sh"), "C")


def test_a_listing_jq_cannot_read_is_said_alike(tmp_path: Path) -> None:
    # A jq that exits without reading its input: the port must neither die
    # of the SIGPIPE its write takes (it once did, exit 141) nor say anything
    # but the bash's unlisted= lines.
    fake = tmp_path / "jq"
    fake.write_text("#!/bin/bash\nexit 1\n", encoding="utf-8")
    fake.chmod(0o755)
    args = ("--porcelain", "--files", "tools/grep.c")
    bash = run(["bash", "-c", reference_bash(), "scripts/which-gates.sh", *args], "C", tmp_path)
    shim = run([str(REPO / "scripts" / "which-gates.sh"), *args], "C", tmp_path)
    assert shim == bash
    assert b"unlisted=X64 (the listing of build/x64-debug could not be read)\n" in bash[1]
