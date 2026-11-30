"""axltest.runner.test against the bash run-integration.sh it replaced (host-only).

test/integration/run-integration.sh is a shim over `scripts/axltest test
--kind integration,pytest` since the port (docs/AXL-Test-Runner-Port-Design.md
§7 P4), which must be byte-identical to the bash body. Each row of
fixtures/run-integration-corpus.txt is run once per locale it names -- by that
bash, read from git history (the newest commit whose run-integration.sh is
not the shim), and by the shim -- and the two must agree on stdout, stderr and
status, byte for byte. Both run against this checkout, its build trees and
the same stub tests, so they see the same registration and listing.

The rows are --print-ctest, --list and refusals: what runs nothing. A real
run's tail (the progress filter, the report, the banners, signals) is held by
test-run-integration-characterise-selftest.sh and test-runner-selftest.sh,
which run the shim itself.

LOCAL ONLY: CI's integration job checks out one commit, where the bash is not
in history to compare against.
"""
from __future__ import annotations

import os
import shlex
import subprocess
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import pytest

from axltest.runner.tree import pinned_cmake

pytestmark = [pytest.mark.module("harness"), pytest.mark.arch("x64"), pytest.mark.local_only]

REPO = Path(__file__).resolve().parents[4]
RI = REPO / "test" / "integration" / "run-integration.sh"
CORPUS = Path(__file__).resolve().parent / "fixtures" / "run-integration-corpus.txt"
SHIM_MARK = "scripts/axltest"
TIMEOUT_S = 300
# What either side would print a ctest-unset line for, were it inherited.
SCRUBBED = ("AXL_IT_", "AXL_PREP_", "AXL_ONE_", "AXL_UNIT_")
SCRUBBED_NAMES = ("AXL_TEST_CACHE", "TEST_APPS_ONLY", "TEST_SKIP_RATCHET", "TEST_MAX_DURATION",
                  "RUN_INTEGRATION_DIR", "RUN_PROJECT_DIR", "RUN_TEST_CACHE_DIR", "RUN_NO_BUILD",
                  "AXL_QEMU_TMPDIR", "AXL_WHICH_GATES", "AXL_AFFECTED_TESTS", "AXL_PYTEST_DIR",
                  "AXL_TEST_AS_RUN_INTEGRATION")


@dataclass(frozen=True)
class Row:
    """One corpus line: the locales, the environment changes, the arguments."""
    locales: tuple[str, ...]
    env: tuple[str, ...]
    args: tuple[str, ...]


def corpus() -> list[Row]:
    rows: list[Row] = []
    for line in CORPUS.read_text(encoding="utf-8").split("\n"):
        if not line.strip() or line.startswith("#"):
            continue
        locales, _, rest = line.partition(" | ")
        words = shlex.split(rest)
        cut = words.index("--")
        rows.append(Row(tuple(locales.split(",")), tuple(words[:cut]), tuple(words[cut + 1:])))
    return rows


ROWS = corpus()


@cache
def reference_bash() -> str:
    """The newest committed run-integration.sh that is still the bash."""
    log = subprocess.run(["git", "-C", str(REPO), "log", "--format=%H", "--",
                          "test/integration/run-integration.sh"],
                         capture_output=True, text=True, check=False)
    assert log.returncode == 0, log.stderr
    for sha in log.stdout.split():
        text = subprocess.run(["git", "-C", str(REPO), "show",
                               f"{sha}:test/integration/run-integration.sh"],
                              capture_output=True, text=True, check=False).stdout
        if text and SHIM_MARK not in text:
            return text
    pytest.fail("no pre-port run-integration.sh in this clone's history "
                "(a shallow clone has none): nothing to compare the port against")


def _script(path: Path, body: str, mode: int = 0o755) -> None:
    path.write_text(f"#!/bin/bash\n{body}", encoding="utf-8")
    path.chmod(mode)


@pytest.fixture(scope="module")
def work(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """{W}: the stub tests ({W}/stub), the cwd, and the selector stand-ins."""
    w = tmp_path_factory.mktemp("ri-corpus")
    s = w / "stub"
    s.mkdir()
    for name, meta in (("tra", "arch=both est=5"), ("trb", "arch=both est=1"),
                       ("trl", "arch=x64 est=2 local-only=1")):
        _script(s / f"test-{name}-qemu.sh", f"# test-meta: {meta}\nexit 0\n")
    (w / "cwd").mkdir()
    (w / "proj").mkdir()

    def says(*lines: str) -> str:
        return "".join(f"printf '%s\\n' {shlex.quote(x)}\n" for x in lines)

    _script(w / "aff-names.sh", "echo 'sel: a note' >&2\n" + says(
        "unit.AxlTestMem", "integration.test-tra-qemu", "", "gate.check-x", "unit-mp.AxlTestMp",
        "integration.test-trb-qemu"))
    _script(w / "aff-local.sh", says("integration.test-trl-qemu", "integration.test-tra-qemu"))
    _script(w / "aff-localonly.sh", says("integration.test-trl-qemu"))
    _script(w / "aff-none.sh", "exit 0\n")
    _script(w / "aff-bogus.sh", says("integration.test-tra-qemu", "bogus.line"))
    _script(w / "aff-rc3.sh", "echo 'affected-tests: no image manifest' >&2\nexit 3\n")
    _script(w / "aff-unreg.sh", says("integration.test-nope"))
    _script(w / "wg-noexec.sh", "exit 0\n", 0o644)
    _script(w / "wg-fail.sh", says("boom", "bang") + "exit 3\n")
    _script(w / "wg-missing.sh", says("missing=a/b.c", "missing=c.h", "jobs="))
    _script(w / "wg-none.sh", says("jobs="))
    _script(w / "wg-vagueonly.sh", says("jobs=", "vague=src/common.h (812)"))
    _script(w / "wg-vague.sh", says("jobs=", "vague=src/common.h (812)",
                                    "ctest=X64:integration.test-tra-qemu"))
    _script(w / "wg-norun.sh", says("jobs=", "cover=test/integration/lib/h.sh",
                                    "cover=test/integration/test-x-selftest.sh"))
    _script(w / "wg-ok.sh", says("jobs=", "cover=test/integration/py/tools/test_x.py",
                                 "ctest=X64:integration.test-tra-qemu",
                                 "ctest=X64:integration.test-trl-qemu",
                                 "ctest=AARCH64:integration.test-trb-qemu"))
    _script(w / "wg-unlisted.sh", says("jobs=", "unlisted=X64 (the listing could not be read)",
                                       "unlisted=AARCH64 (no tree)"))
    _script(w / "wg-unreg.sh", says("jobs=", "ctest=X64:integration.test-nope"))
    return w


# The locale columns beyond an LC_ALL value: LANG=C with no other locale
# variable (the C locale Python's start would coerce to C.UTF-8, PEP 538), and
# ENV-I -- `env -i` with a PATH of the pinned CMake and the system's tools.
LOCALE_VARS = ("LC_ALL", "LC_CTYPE", "LC_COLLATE", "LC_MESSAGES", "LANG", "LANGUAGE")


def environment(w: Path, row: Row, lc_all: str) -> dict[str, str]:
    if lc_all == "ENV-I":
        env = {"PATH": f"{pinned_cmake(REPO).bin_dir}:/usr/bin:/bin"}
    else:
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(SCRUBBED) and k not in SCRUBBED_NAMES}
        if lc_all == "LANG=C":
            env = {k: v for k, v in env.items() if k not in LOCALE_VARS}
            env["LANG"] = "C"
        else:
            env["LC_ALL"] = lc_all
    env.update(PWD=str(w / "cwd"), RUN_INTEGRATION_DIR=str(w / "stub"),
               AXL_POOL_DEFAULT_SOCK=str(w / "none" / "pool.sock"))
    for e in row.env:
        e = e.replace("{W}", str(w)).replace("{S}", str(w / "stub"))
        if e.startswith("-"):
            env.pop(e[1:], None)
        else:
            k, _, v = e.partition("=")
            env[k] = v
    return env


def run(argv: list[str], env: dict[str, str], cwd: Path) -> tuple[int, bytes, bytes]:
    r = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, check=False,
                       timeout=TIMEOUT_S)
    return r.returncode, r.stdout, r.stderr


def bash_answer(w: Path, row: Row, lc_all: str) -> tuple[int, bytes, bytes]:
    # `bash -c BODY NAME`: $0 is the script's own path, so its SCRIPT_DIR is
    # this checkout's test/integration, as the shim's is.
    args = [a.replace("{W}", str(w)) for a in row.args]
    return run(["bash", "-c", reference_bash(), str(RI), *args], environment(w, row, lc_all),
               w / "cwd")


def shim_answer(w: Path, row: Row, lc_all: str) -> tuple[int, bytes, bytes]:
    args = [a.replace("{W}", str(w)) for a in row.args]
    return run([str(RI), *args], environment(w, row, lc_all), w / "cwd")


def locale_installed(name: str) -> bool:
    r = subprocess.run(["locale", "-a"], capture_output=True, text=True, check=False)
    want = name.lower().replace("-", "")
    return any(line.lower().replace("-", "") == want for line in r.stdout.split("\n"))


@pytest.mark.est(30)
@pytest.mark.parametrize("row", ROWS, ids=[f"{i:03d}" for i in range(len(ROWS))])
def test_the_shim_answers_as_the_bash_did(work: Path, row: Row) -> None:
    for lc in row.locales:
        assert lc in ("C", "LANG=C", "ENV-I") or locale_installed(lc), \
            f"locale {lc} is not installed (locale -a)"
        bash = bash_answer(work, row, lc)
        shim = shim_answer(work, row, lc)
        assert shim == bash, f"LC_ALL={lc} {' '.join(row.env)} run-integration.sh {shlex.join(row.args)}"


def test_the_corpus_is_at_least_forty_print_and_list_rows() -> None:
    n = sum(1 for r in ROWS if "--print-ctest" in r.args or "--list" in r.args)
    assert n >= 40, n


def test_control_the_reference_is_the_bash_and_the_shim_is_not() -> None:
    ref = reference_bash()
    shim = RI.read_text(encoding="utf-8")
    assert SHIM_MARK in shim
    assert "_sel_for()" in ref and len(ref.split("\n")) > 700


def test_control_the_comparison_sees_order_and_content(work: Path) -> None:
    # The same bash under two locales quotes a non-ASCII logdir differently,
    # and two different flag sets differ: an equality between bash and shim
    # is not two empty or identical-by-construction outputs.
    row = Row(("C",), (), ("--print-ctest", "--only=test-tra-qemu", "--logdir", "{W}/é"))
    c, us = bash_answer(work, row, "C"), bash_answer(work, row, "en_US.UTF-8")
    assert c[0] == us[0] == 0
    assert c[1] != us[1]
    assert b"\\303\\251" in c[1].split(b"\n")[-2]
    assert "/é/".encode() in us[1].split(b"\n")[-2]
    other = Row(("C",), (), ("--print-ctest", "--only=test-trb-qemu", "--logdir", "{W}/é"))
    assert bash_answer(work, other, "C") != shim_answer(work, row, "C")
