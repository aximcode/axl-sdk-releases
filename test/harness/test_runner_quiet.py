"""verify's quiet re-run (host-only): a test of the tests job that the run's
own load left UNJUDGED is run again alone once the trees and qloop have ended
(as scripts/release-suite.sh does), and the report reads that verdict in its
place -- a judged PASS passes and is named, a failure fails, and one still
UNJUDGED, or with no verdict at all, stays UNJUDGED (exit 3).

The run half drives the real scripts/verify.sh in lib/verify-stub.sh's stub
checkout; the report half the real scripts/ctest-report.py on JUnit files.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

pytestmark = [pytest.mark.arch("x64")]

REPO = Path(__file__).resolve().parents[2]
STUB_LIB = REPO / "test" / "integration" / "lib" / "verify-stub.sh"
REPORT = REPO / "scripts" / "ctest-report.py"
LABELS = '<properties><property name="cmake_labels" value="integration"/></properties>'


def case(name: str, word: str, secs: float = 1.0) -> str:
    """One integration test's testcase: PASS, FAIL, SKIP or UNJUDGED (both a 77)."""
    shown = name.removeprefix("integration.") + ".sh"
    status, extra = {"PASS": ("run", ""), "FAIL": ("fail", '<failure message="Failed"/>'),
                     "SKIP": ("notrun", '<skipped message="SKIP_RETURN_CODE=77"/>'),
                     "UNJUDGED": ("notrun", '<skipped message="SKIP_RETURN_CODE=77"/>')}[word]
    return (f'<testcase name="{name}" status="{status}" time="{secs}">{extra}{LABELS}'
            f"<system-out>  {shown} {word} 1s</system-out></testcase>")


def junit(*cases: str) -> str:
    return f"<testsuite>{''.join(cases)}</testsuite>\n"


FOO, BAR = "integration.test-foo", "integration.test-bar"


# -- the report --------------------------------------------------------------

def report(tmp: Path, main: str, quiet: str | None, names: tuple[str, ...] = (FOO, BAR),
           quiet_rc: str = "0") -> tuple[int, str, str]:
    """ctest-report.py verify on an x64 tests job: exit, the tests row's
    detail, the last line."""
    (tmp / "x64.xml").write_text(main, encoding="utf-8")
    (tmp / "expect").write_text("\n".join(names) + "\n", encoding="utf-8")
    argv = ["python3", str(REPORT), "verify", "--jobs", "tests", "--x64", str(tmp / "x64.xml"),
            "--ctest-rc", "x64=0", "--expect-x64", str(tmp / "expect")]
    if quiet is not None:
        (tmp / "q.xml").write_text(quiet, encoding="utf-8")
        argv += ["--quiet-x64", str(tmp / "q.xml"), "--ctest-rc", f"x64-quiet={quiet_rc}"]
    r = subprocess.run(argv, capture_output=True, text=True, check=False)
    row = next((ln for ln in r.stdout.splitlines() if ln.startswith("tests ")), r.stdout + r.stderr)
    return r.returncode, " ".join(row.split()), r.stdout.strip().splitlines()[-1]


MAIN = junit(case(FOO, "UNJUDGED"), case(BAR, "PASS"))


def test_a_judged_pass_alone_is_a_pass_and_is_named(tmp_path: Path) -> None:
    rc, row, _last = report(tmp_path, MAIN, junit(case(FOO, "PASS")))
    assert (rc, row) == (0, "tests 0 2s 2 passed; judged alone after the run left them UNJUDGED: test-foo.sh")


def test_a_failure_alone_fails(tmp_path: Path) -> None:
    rc, row, _last = report(tmp_path, MAIN, junit(case(FOO, "FAIL")))
    assert (rc, row) == (1, "tests 1 2s FAILED: test-foo.sh")


def test_still_unjudged_alone_is_unjudged(tmp_path: Path) -> None:
    rc, row, last = report(tmp_path, MAIN, junit(case(FOO, "UNJUDGED")))
    assert (rc, row) == (3, "tests UNJ 2s 1 passed, 1 UNJUDGED: test-foo.sh")
    assert last.startswith("NOT GREEN: UNJUDGED -- tests: test-foo.sh ran but reached no verdict")


def test_a_lone_skip_judged_nothing(tmp_path: Path) -> None:
    assert report(tmp_path, MAIN, junit(case(FOO, "SKIP")))[:2] == \
        (3, "tests UNJ 2s 1 passed, 1 UNJUDGED: test-foo.sh")


@pytest.mark.parametrize("rc", ["8", "?"])
def test_a_quiet_run_that_did_not_exit_0_is_not_green(tmp_path: Path, rc: str) -> None:
    assert report(tmp_path, MAIN, junit(case(FOO, "PASS")), quiet_rc=rc)[0] == 1


def test_a_fixture_the_quiet_run_lost_is_the_one_named(tmp_path: Path) -> None:
    withheld = (f'<testcase name="{FOO}" status="notrun" time="0">'
                f'<skipped message="Fixture dependency failed"/>{LABELS}'
                "<system-out>Failed test dependencies: integration.prep</system-out></testcase>")
    prep = ('<testcase name="integration.prep" status="{}" time="1">{}'
            "<system-out>{}</system-out></testcase>")
    main = junit(prep.format("run", "", "built"), case(FOO, "UNJUDGED"), case(BAR, "PASS"))
    quiet = junit(prep.format("fail", '<failure message="Failed"/>', "*** the quiet prep broke"), withheld)
    rc, row, _last = report(tmp_path, main, quiet)
    assert (rc, "the quiet prep broke" in row) == (1, True), row


def test_an_unjudged_alone_says_it_was_tried_alone(tmp_path: Path) -> None:
    assert "even run again alone" in report(tmp_path, MAIN, junit(case(FOO, "UNJUDGED")))[2]
    assert "even run again alone" not in report(tmp_path, MAIN, None)[2]


def test_no_quiet_run_leaves_it_unjudged(tmp_path: Path) -> None:
    assert report(tmp_path, MAIN, None)[:2] == (3, "tests UNJ 2s 1 passed, 1 UNJUDGED: test-foo.sh")


def test_a_quiet_run_that_wrote_no_verdict_leaves_it_unjudged(tmp_path: Path) -> None:
    assert report(tmp_path, MAIN, junit())[0] == 3


def test_a_quiet_run_replaces_only_what_the_run_left_unjudged(tmp_path: Path) -> None:
    main = junit(case(FOO, "FAIL"), case(BAR, "UNJUDGED"))
    rc, row, _last = report(tmp_path, main, junit(case(FOO, "PASS"), case(BAR, "PASS")))
    assert (rc, row) == (1, "tests 1 2s FAILED: test-foo.sh")


# -- verify's run phase --------------------------------------------------------

def run_verify(tmp: Path, x64: str | None, aa64: str | None = None,
               quiet_rc: str = "") -> tuple[Path, int]:
    """The real verify.sh --affected in a stub checkout whose x64 and aa64
    ctest write these JUnit files: its ctl directory and status."""
    d, t = tmp / "repo", tmp / "t"
    ctl = d / "ctl"
    script = 'source "$1" && vs_make_stub "$2"'
    r = subprocess.run(["bash", "-c", script, "q", str(STUB_LIB), str(d)], capture_output=True,
                       text=True, check=False)
    assert r.returncode == 0, r.stderr
    (ctl / "sel-X64.out").write_text(f"{FOO}\n{BAR}\n", encoding="utf-8")
    (ctl / "sel-AARCH64.out").write_text(f"{FOO}\n", encoding="utf-8")
    for tree, text in (("x64", x64), ("aa64", aa64)):
        if text is not None:
            (ctl / f"{tree}.junit").write_text(text, encoding="utf-8")
    if quiet_rc:
        (ctl / "x64-quiet.rc").write_text(quiet_rc, encoding="utf-8")
    run = 'source "$1" && vs_run "$2" "$3" "$4" --only=tests,qloop --affected; exit "$VRC"'
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AXL_", "TEST_", "CI"))}
    p = subprocess.run(["bash", "-c", run, "q", str(STUB_LIB), str(d), str(t), str(tmp / "out")],
                       env={**env, "AXL_VERIFY_KEEP": "1"}, capture_output=True, text=True, check=False)
    return ctl, p.returncode


def rec(ctl: Path, run: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for ln in (ctl / f"{run}.rec").read_text(encoding="utf-8").splitlines():
        k, _, v = ln.partition("=")
        out.setdefault(k, []).append(v)
    return out


def test_verify_re_runs_an_unjudged_test_alone_after_everything(tmp_path: Path) -> None:
    ctl, _rc = run_verify(tmp_path, junit(case(FOO, "UNJUDGED"), case(BAR, "PASS")))
    q = rec(ctl, "x64-quiet")
    assert q["selected"] == [FOO]
    args = q["arg"]
    assert args[args.index("-j") + 1] == "1"
    assert float(q["start"][0]) >= float(rec(ctl, "qloop")["end"][0])
    assert float(q["start"][0]) >= float(rec(ctl, "aa64")["end"][0])
    argv = (ctl / "report.argv").read_text(encoding="utf-8").splitlines()
    assert argv[argv.index("--quiet-x64") + 1].endswith("/x64-quiet.xml")
    assert "--quiet-aa64" not in argv


def test_verify_hands_the_report_the_quiet_runs_status(tmp_path: Path) -> None:
    ctl, _rc = run_verify(tmp_path, junit(case(FOO, "UNJUDGED")), quiet_rc="8")
    argv = (ctl / "report.argv").read_text(encoding="utf-8").splitlines()
    assert "x64-quiet=8" in argv


def test_a_signal_ends_the_quiet_run_too(tmp_path: Path) -> None:
    d, t = tmp_path / "repo", tmp_path / "t"
    script = """set -u
source "$1"; vs_make_stub "$2" || exit 99
printf '%s\\n' integration.test-foo > "$2/ctl/sel-X64.out"
cat "$5" > "$2/ctl/x64.junit"; echo 60 > "$2/ctl/x64-quiet.sleep"
vs_spawn "$2" "$3" "$4" --only=tests --affected
for ((i = 0; i < 200; i++)); do grep -q '^pid=' "$2/ctl/x64-quiet.rec" 2>/dev/null && break; sleep 0.1; done
q=$(sed -n 's/^pid=//p' "$2/ctl/x64-quiet.rec")
kill -TERM "$VPID"; wait "$VPID"; echo "rc=$?"
for ((i = 0; i < 100; i++)); do kill -0 "$q" 2>/dev/null || break; sleep 0.1; done
kill -0 "$q" 2>/dev/null && echo alive || echo gone"""
    f = tmp_path / "j.xml"
    f.write_text(junit(case(FOO, "UNJUDGED")), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AXL_", "TEST_", "CI"))}
    r = subprocess.run(["bash", "-c", script, "q", str(STUB_LIB), str(d), str(t), str(tmp_path / "out"),
                        str(f)], env=env, capture_output=True, text=True, check=False, timeout=60)
    assert r.stdout.split() == ["rc=143", "gone"], r.stdout + r.stderr


def test_verify_re_runs_each_trees_own(tmp_path: Path) -> None:
    ctl, _rc = run_verify(tmp_path, junit(case(BAR, "UNJUDGED")), junit(case(FOO, "UNJUDGED")))
    assert (rec(ctl, "x64-quiet")["selected"], rec(ctl, "aa64-quiet")["selected"]) == ([BAR], [FOO])
    assert float(rec(ctl, "aa64-quiet")["start"][0]) >= float(rec(ctl, "x64-quiet")["end"][0])


def test_verify_runs_nothing_more_when_everything_was_judged(tmp_path: Path) -> None:
    ctl, _rc = run_verify(tmp_path, junit(case(FOO, "PASS"), case(BAR, "FAIL")), junit(case(FOO, "PASS")))
    assert not list(ctl.glob("*-quiet.rec"))
    assert "--quiet-x64" not in (ctl / "report.argv").read_text(encoding="utf-8")
