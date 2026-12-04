"""axltest.runner.verify against the bash verify.sh it replaced (host-only).

scripts/verify.sh is a shim over `scripts/axltest verify` since the port
(docs/AXL-Test-Runner-Port-Design.md §7 P5), which must be byte-identical to
the bash body. Each row of fixtures/verify-corpus.txt is run once per locale it
names, by the shim, in a stub checkout (lib/verify-stub.sh) built afresh for
each run, and must give its RECORDED answer (parity.py) on stdout, stderr and
status, byte for byte; record_goldens.py holds the recording to that bash. A
row over the REAL checkout (a mirror of this one's scripts, tests and build
trees) has no recordable answer: it runs the bash from git history beside the
shim. The log directory's random suffix (TMPDIR/axl-verify.XXXXXX) and the work
directory are made the same first; and, against the bash alone, a tree's concurrency words (the bash's `-j (nproc+4)/2 --test-load
nproc-2`; since 2026-12-02 verify says `-j nproc`, which the recording holds).

The rows are --print-ctest and refusals: what runs nothing. The run phase
(both trees, the quiet slot, the report, signals) is held by
test-verify-run-characterise-selftest.sh, which runs the shim itself.

LOCAL ONLY: CI's integration job checks out one commit, where the bash is not
in history to compare against.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from axltest.runner.tree import pinned_cmake

import parity
from parity import Answer

pytestmark = [pytest.mark.arch("x64"), pytest.mark.local_only]

REPO = Path(__file__).resolve().parents[2]
VERIFY = REPO / "scripts" / "verify.sh"
STUB_LIB = REPO / "test" / "integration" / "lib" / "verify-stub.sh"
CORPUS = Path(__file__).resolve().parent / "fixtures" / "verify-corpus.txt"
NAME = "verify"
SHIM_MARK = '/axltest" verify'
TIMEOUT_S = 300
# What either side would scrub (a ctest-env `-u` pair), were it inherited.
SCRUBBED = ("AXL_IT_", "AXL_PREP_", "AXL_ONE_", "AXL_UNIT_", "AXL_VERIFY_")
SCRUBBED_NAMES = ("AXL_TEST_CACHE", "TEST_APPS_ONLY", "TEST_SKIP_RATCHET", "TEST_MAX_DURATION",
                  "TEST_TIMEOUT_SCALE", "RUN_INTEGRATION_DIR", "AXL_WHICH_GATES",
                  "AXL_AFFECTED_TESTS", "AXL_TEST_AS_VERIFY", "AXL_TEST_AS_RUN_INTEGRATION", "CI")
LOCALE_VARS = ("LC_ALL", "LC_CTYPE", "LC_COLLATE", "LC_MESSAGES", "LANG", "LANGUAGE")
_OUT = re.compile(rb"axl-verify\.[A-Za-z0-9]{6}")
# A tree run's concurrency words, as each side wrote them: the bash's
# `-j N --test-load L`, the shim's `-j N`. Each is made `-j J` only as that side
# wrote it, so a --test-load in the shim's answer still shows; the recording
# holds the shim's own number (the stub checkout's nproc is fixed). qloop's own
# `-j 1` is compared as it is.
BASH_JOBS = re.compile(rb"(/(?:x64|aa64)-selected\.txt'?) -j \d+ --test-load \d+ --no-tests")
SHIM_JOBS = re.compile(rb"(/(?:x64|aa64)-selected\.txt'?) -j \d+ --no-tests")
_ESCAPES = {"n": "\n", "s": " ", "q": "'", "\\": "\\"}


@dataclass(frozen=True)
class Row:
    """One corpus line: the locales, the §6 fixes that make the shim differ
    from the bash there, the checkout, the words, the arguments."""
    locales: tuple[str, ...]
    fixes: tuple[str, ...]
    checkout: str
    words: tuple[str, ...]
    args: tuple[str, ...]


def unescape(s: str) -> str:
    """A corpus value: \\n a newline, \\s a space, \\q a single quote."""
    return re.sub(r"\\(.)", lambda m: _ESCAPES.get(m.group(1), m.group(0)), s)


def corpus() -> list[Row]:
    rows: list[Row] = []
    for line in CORPUS.read_text(encoding="utf-8").split("\n"):
        if not line.strip() or line.startswith("#"):
            continue
        head, checkout, rest = (x.strip() for x in line.split(" | ", 2))
        locales, *marks = head.split()
        assert all(m.startswith("!") for m in marks), f"corpus: not a !<fix>: {line}"
        words = rest.split()
        cut = words.index("--")
        rows.append(Row(tuple(locales.split(",")), tuple(m[1:] for m in marks), checkout,
                        tuple(words[:cut]), tuple(words[cut + 1:])))
    return rows


ROWS = corpus()


def reference_bash() -> str:
    """The newest committed verify.sh that is still the bash."""
    return parity.reference_bash("scripts/verify.sh", SHIM_MARK)


def _script(path: Path, body: str) -> None:
    path.write_text(f"#!/bin/bash\n{body}", encoding="utf-8")
    path.chmod(0o755)


def make_work(w: Path) -> Path:
    """{W} at @w: the cwd, the checkout ({W}/repo), the which-gates stand-ins."""
    (w / "cwd").mkdir()
    _script(w / "wg-fail.sh", "echo 'which-gates: boom' >&2\necho jobs=lint\nexit 3\n")
    _script(w / "wg-nojobs.sh", "echo cover=stub\n")
    return w


@pytest.fixture(scope="module")
def work() -> Iterator[Path]:
    """{W}, made once for the module and removed after it."""
    with parity.work_dir("verify") as w:
        yield make_work(w)


def stub_checkout(d: Path, row: Row) -> None:
    """lib/verify-stub.sh's stub checkout at @d, then the row's ctl: and put: words."""
    r = subprocess.run(["bash", "-c", 'source "$1" && vs_make_stub "$2"', "corpus", str(STUB_LIB),
                        str(d)], capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr
    for w in row.words:
        for prefix, base in (("ctl:", d / "ctl"), ("put:", d)):
            if w.startswith(prefix):
                name, _, text = w[len(prefix):].partition("=")
                f = base / name
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text(unescape(text), encoding="utf-8")


def real_checkout(d: Path) -> None:
    """A mirror of THIS checkout at @d: its scripts linked one by one (verify.sh
    is the side's own), and test/, cmake/, include/ and build/ linked whole."""
    (d / "scripts").mkdir(parents=True)
    for f in (REPO / "scripts").iterdir():
        if f.name != "verify.sh":
            (d / "scripts" / f.name).symlink_to(f)
    for name in ("test", "cmake", "include", "build"):
        (d / name).symlink_to(REPO / name)


def checkout(w: Path, row: Row, body: str) -> Path:
    """The row's checkout at {W}/repo, afresh, its scripts/verify.sh @body."""
    d = w / "repo"
    if d.exists():
        shutil.rmtree(d)
    if row.checkout == "stub":
        stub_checkout(d, row)
    else:
        real_checkout(d)
    v = d / "scripts" / "verify.sh"
    v.unlink(missing_ok=True)
    v.write_text(body, encoding="utf-8")
    v.chmod(0o755)
    return d


def environment(w: Path, d: Path, row: Row, lc: str) -> dict[str, str]:
    stub = row.checkout == "stub"
    pinned = str(pinned_cmake(REPO).bin_dir)
    if lc == "ENV-I":
        env = {"PATH": f"{d / 'bin'}:/usr/bin:/bin" if stub else f"{pinned}:/usr/bin:/bin"}
    else:
        env = {k: v for k, v in parity.clean_env().items()
               if not k.startswith(SCRUBBED) and k not in SCRUBBED_NAMES}
        if stub:
            env["PATH"] = f"{d / 'bin'}:{env.get('PATH', '/usr/bin:/bin')}"
        if lc == "LANG=C":
            env = {k: v for k, v in env.items() if k not in LOCALE_VARS}
            env["LANG"] = "C"
        else:
            env["LC_ALL"] = lc
    tmp = w / "tmp"
    env.update(PWD=str(w / "cwd"), TMPDIR=str(tmp),
               AXL_SDK_PREFIX="/nonexistent/axl-verify-corpus-no-stage",
               AXL_POOL_DEFAULT_SOCK=str(w / "none" / "pool.sock"))
    if stub:
        env.update(AXL_WHICH_GATES=str(d / "bin" / "which-gates"),
                   AXL_AFFECTED_TESTS=str(d / "bin" / "selector"),
                   GIT_DIR="/nonexistent/axl-verify-corpus-no-git")
    for word in row.words:
        if word.startswith(("ctl:", "put:")):
            continue
        word = unescape(word).replace("{W}", str(w)).replace("{S}", str(d))
        if word.startswith("-"):
            env.pop(word[1:], None)
        else:
            k, _, v = word.partition("=")
            env[k] = v
    Path(env["TMPDIR"]).mkdir(parents=True, exist_ok=True)
    return env


def answer(w: Path, row: Row, lc: str, body: str) -> Answer:
    d = checkout(w, row, body)
    args = [a.replace("{W}", str(w)) for a in row.args]
    r = subprocess.run([str(d / "scripts" / "verify.sh"), *args], cwd=w / "cwd",
                       env=environment(w, d, row, lc), stdin=subprocess.DEVNULL, capture_output=True,
                       check=False, timeout=TIMEOUT_S)
    return (r.returncode, _OUT.sub(b"axl-verify.XXXXXX", r.stdout),
            _OUT.sub(b"axl-verify.XXXXXX", r.stderr))


def alike(answer: Answer, jobs: re.Pattern[bytes]) -> Answer:
    """@answer with a tree's concurrency words as `-j J`, where they read as
    @jobs: to compare the bash's (BASH_JOBS) with the shim's (SHIM_JOBS)."""
    rc, out, err = answer
    return rc, jobs.sub(rb"\1 -j J --no-tests", out), jobs.sub(rb"\1 -j J --no-tests", err)


def bash_answer(w: Path, row: Row, lc: str) -> Answer:
    return answer(w, row, lc, reference_bash())


def shim_answer(w: Path, row: Row, lc: str) -> Answer:
    return answer(w, row, lc, VERIFY.read_text(encoding="utf-8"))


def _real_trees() -> bool:
    return all((REPO / "build" / t / "CTestTestfile.cmake").is_file()
               for t in ("x64-debug", "aa64-debug"))


def key(row: Row, lc: str) -> str:
    """A row's name in the recording: the locale and the corpus line's words."""
    return f"{lc} | {' '.join(row.words)} -- {' '.join(row.args)}"


def recordable(row: Row) -> bool:
    """False for a row over the real checkout (the module docstring)."""
    return row.checkout == "stub"


def portable(w: Path, answer: Answer) -> Answer:
    """@answer without the work directory this run chose."""
    return parity.substitute(answer, {w: "{W}"})


@pytest.mark.est(1)
@pytest.mark.parametrize("row", ROWS, ids=[f"{i:03d}" for i in range(len(ROWS))])
def test_the_shim_answers_as_the_bash_did(work: Path, row: Row) -> None:
    if row.checkout == "real":
        assert _real_trees(), "the real rows need both configured trees (scripts/axl-build.sh)"
    for lc in row.locales:
        parity.require_locale(lc)
        shim = shim_answer(work, row, lc)
        what = f"{lc} {row.checkout} {' '.join(row.words)} verify.sh {' '.join(row.args)}"
        if recordable(row):
            assert portable(work, shim) == parity.goldens(NAME)[key(row, lc)], what
        else:
            assert not row.fixes, f"{what}: a row over the real checkout cannot be marked"
            assert alike(shim, SHIM_JOBS) == alike(bash_answer(work, row, lc), BASH_JOBS), what


def test_every_row_is_recorded_once_and_nothing_else_is() -> None:
    want = [key(r, lc) for r in ROWS if recordable(r) for lc in r.locales]
    assert len(set(want)) == len(want), "two rows with one key"
    assert sorted(parity.goldens(NAME)) == sorted(want), "run harness/record_goldens.py"


def test_the_corpus_is_at_least_forty_print_rows() -> None:
    n = sum(1 for r in ROWS if "--print-ctest" in r.args)
    assert n >= 40, n


def test_control_the_reference_is_the_bash_and_the_shim_is_not() -> None:
    ref = reference_bash()
    shim = VERIFY.read_text(encoding="utf-8")
    assert SHIM_MARK in shim
    assert "select_tests()" in ref and len(ref.split("\n")) > 800


def test_control_the_comparison_sees_order_and_content(work: Path) -> None:
    # The same bash under two locales quotes a non-ASCII TMPDIR differently,
    # and two different flag sets differ: an equality between bash and shim
    # is not two empty or identical-by-construction outputs.
    row = Row(("C",), (), "stub", ("TMPDIR={W}/é",), ("--print-ctest", "--only=x64"))
    c, us = bash_answer(work, row, "C"), bash_answer(work, row, "en_US.UTF-8")
    assert c[0] == us[0] == 0
    assert c[1] != us[1]
    assert b"\\303\\251" in c[1].split(b"\n")[-2]
    assert "/é/".encode() in us[1].split(b"\n")[-2]
    other = Row(("C",), (), "stub", ("TMPDIR={W}/é",), ("--print-ctest", "--only=aa64"))
    assert bash_answer(work, other, "C") != shim_answer(work, row, "C")


def _axltest(*args: str, **env: str) -> tuple[int, str, str]:
    e = {k: v for k, v in os.environ.items() if k not in SCRUBBED_NAMES} | env
    r = subprocess.run([str(REPO / "scripts" / "axltest"), "verify", *args], env=e,
                       capture_output=True, text=True, check=False, timeout=TIMEOUT_S)
    return r.returncode, r.stdout, r.stderr


def test_axltest_verify_names_itself_where_the_shim_says_verify_sh() -> None:
    # Only the shim's marker makes the run verify.sh: run as the command, its
    # refusals say `axltest verify:`.
    assert _axltest("--only=bogus") == (
        2, "", "axltest verify: --only names unknown job 'bogus' (known: x64 aa64 lint gates "
               "imggates qloop docs tests)\n")


def test_a_marker_naming_no_checkout_is_refused(tmp_path: Path) -> None:
    # AXL_TEST_AS_VERIFY is verify.sh's to set, to its own scripts/ directory.
    assert _axltest("--help", AXL_TEST_AS_VERIFY=str(tmp_path)) == (
        2, "", f"axltest: AXL_TEST_AS_VERIFY={tmp_path} is not the scripts/ of a checkout of "
               f"this axltest -- it is verify.sh's to set; refusing\n")
