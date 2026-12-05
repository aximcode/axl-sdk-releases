"""The axltest framework's own tests: host-only, no guest (pytester runs an
inner pytest in a temporary directory with the plugin loaded).

Each pins an exact result: the registration text, a requirement error's
words, a verdict's exit status, a Run's fields.
"""
from __future__ import annotations

import hashlib
import http.server
import json
import os
import re
import signal
import socket
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from collections.abc import Callable, Generator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import pytest

from axl_agent import ExecResult
from axltest import (SDK_VERSION, Case, CaseTableError, Guest, GuestError, Run, case_params, check_table,
                     failures, parse_exec, run_case, run_tool_case, tool_case, tool_of, transport_for)
from axltest.cases import for_arch, image_case
from _pytest.nodes import Node

from poolclient.client import class_env, class_env_for
from axltest.guest import LeaseTiming, PoolMiss, shipped_shell
from axltest.plugin import PY_DIR, TREE, modules
from axltest.transport import LINE_TIMEOUT_S, HttpAgent, PoolCliAgent, Transport, transport_for
from axltest.runner.select.affected import select_pytest


PLUGIN = ("-p", "axltest.plugin", "-p", "no:cacheprovider")


def inner(pytester: pytest.Pytester, *args: str) -> pytest.RunResult:
    return pytester.runpytest_inprocess(*PLUGIN, "--strict-markers", *args)


def write(pytester: pytest.Pytester, name: str, src: str) -> None:
    """@src (dedented) as the inner run's <name>.py."""
    (pytester.path / f"{name}.py").write_text(textwrap.dedent(src))


def inline(pytester: pytest.Pytester, *args: str) -> pytest.HookRecorder:
    """An inner run whose reports can be read (Pytester.inline_run, which is
    typed with Any)."""
    run = cast("Callable[..., pytest.HookRecorder]", getattr(pytester, "inline_run"))
    return run(*args)


# ---------------------------------------------------------------------------
# Requirements
# ---------------------------------------------------------------------------

def test_the_real_ini_makes_a_misspelt_marker_an_error(pytester: pytest.Pytester) -> None:
    write(pytester, "test_m", """
        import pytest
        @pytest.mark.module("tools")
        @pytest.mark.gest("plain")
        def test_a(): pass
    """)
    r = pytester.runpytest_inprocess(*PLUGIN, f"--config-file={PY_DIR / "pytest.ini"}",
                                     f"--rootdir={pytester.path}", "test_m.py")
    assert r.ret == pytest.ExitCode.INTERRUPTED
    assert "ERROR test_m.py - Failed: 'gest' not found in `markers` configuration option" \
        in r.stdout.lines


def test_requirements_stated_wrongly_are_one_usage_error(pytester: pytest.Pytester) -> None:
    write(pytester, "test_r", """
        import pytest
        @pytest.mark.module("nosuch")
        @pytest.mark.guest("plian")
        @pytest.mark.arch("x86")
        def test_a(guest): pass
        def test_b(guest): pass
        @pytest.mark.module("tools")
        @pytest.mark.est(0)
        @pytest.mark.needs("a;b")
        def test_c(): pass
    """)
    r = inner(pytester)
    assert r.ret == pytest.ExitCode.USAGE_ERROR
    assert r.stderr.lines[:8] == [
        "ERROR: axltest: requirements stated wrongly:",
        f"  test_r.py::test_a: module 'nosuch' is not one of: {', '.join(modules())}",
        "  test_r.py::test_a: arch 'x86' is not x64 or aa64",
        "  test_r.py::test_a: guest class 'plian' is not in test/pool/classes.toml",
        "  test_r.py::test_b: needs exactly one module(NAME) marker",
        "  test_r.py::test_b: uses the guest fixture but has no guest(CLASS) marker",
        "  test_r.py::test_c: est() takes one whole number of seconds",
        "  test_r.py::test_c: needs() value 'a;b' must be a non-empty string without ';'",
    ]


def test_a_class_that_does_not_serve_the_arch_is_refused(pytester: pytest.Pytester) -> None:
    write(pytester, "test_g", """
        import pytest
        @pytest.mark.module("tools")
        @pytest.mark.guest("plain")
        @pytest.mark.arch("x64", "aa64")
        def test_a(guest): pass
    """)
    # Every class in classes.toml that is X64-only (a GPU class is): one is
    # enough to prove the check; none means the tree gives nothing to test.
    from poolclient import classes
    from axltest.plugin import TREE
    cs = classes.load(TREE / classes.CLASSES_FILE)
    x64_only = [n for n in cs.names() if cs.get(n).arches == ("X64",)]
    if not x64_only:
        pytest.skip("no X64-only class in classes.toml")
    (pytester.path / "test_g.py").write_text(
        (pytester.path / "test_g.py").read_text().replace('"plain"', f'"{x64_only[0]}"'))
    r = inner(pytester)
    assert r.ret == pytest.ExitCode.USAGE_ERROR
    assert r.stderr.lines[1] == f"  test_g.py::test_a: guest class '{x64_only[0]}' does not serve AARCH64"


def test_a_test_not_for_the_runs_arch_is_deselected(pytester: pytest.Pytester) -> None:
    write(pytester, "test_d", """
        import pytest
        pytestmark = pytest.mark.module("tools")
        @pytest.mark.arch("aa64")
        def test_a(): pass
    """)
    r = inner(pytester, "--axl-arch", "X64")
    # Nothing ran: pytest's own "no tests", a failure to CTest -- never green.
    assert r.ret == pytest.ExitCode.NO_TESTS_COLLECTED
    assert r.parseoutcomes() == {"deselected": 1}


@pytest.mark.parametrize("arch", ["X64", "AARCH64"])
def test_axl_arch_is_the_runs_arch(pytester: pytest.Pytester, arch: str) -> None:
    # A row whose output is the firmware's (a bus number, a spec version) pins
    # each arch's own value: the test reads which one it is running.
    write(pytester, "test_r", f"""
        import pytest
        pytestmark = pytest.mark.module("tools")
        def test_a(axl_arch):
            assert axl_arch == "{arch}"
    """)
    r = inner(pytester, "--axl-arch", arch)
    assert (r.ret, r.parseoutcomes()) == (pytest.ExitCode.OK, {"passed": 1})


# ---------------------------------------------------------------------------
# Verdicts
# ---------------------------------------------------------------------------

def test_a_run_whose_every_test_skipped_exits_77(pytester: pytest.Pytester) -> None:
    write(pytester, "test_s", """
        import pytest
        pytestmark = pytest.mark.module("tools")
        def test_a(): pytest.skip("cannot here")
    """)
    assert inner(pytester).ret == 77


def test_one_pass_beside_a_skip_is_a_pass(pytester: pytest.Pytester) -> None:
    write(pytester, "test_s", """
        import pytest
        pytestmark = pytest.mark.module("tools")
        def test_a(): pytest.skip("cannot here")
        def test_b(): pass
    """)
    assert inner(pytester).ret == pytest.ExitCode.OK


GUEST_TEST = """
    import pytest
    pytestmark = [pytest.mark.module("tools"), pytest.mark.guest("plain")]
    def test_a(guest): pass
"""


def _fail_text(reprec: pytest.HookRecorder) -> list[str]:
    """Each failed report's message (a pytest.fail without its traceback)."""
    out: list[str] = []
    for rep in reprec.getreports("pytest_runtest_logreport"):
        if rep.failed:
            out.append(rep.longreprtext)
    return out


POOL_HINT = ("Check it with `axlvmpool status` and start it with "
             "`systemctl --user start axlvmpool.socket`, or name another pool with --axl-pool "
             "or AXL_PYTEST_POOL_SOCK.")


def test_a_run_with_the_pool_turned_off_fails_saying_so(pytester: pytest.Pytester,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    write(pytester, "test_n", GUEST_TEST)
    monkeypatch.setenv("AXL_PYTEST_POOL_SOCK", "")
    monkeypatch.setenv("AXL_PYTEST_POOL_OFF", "AXL_IT_POOL=off")
    rec = inline(pytester, *PLUGIN)
    assert rec.ret == pytest.ExitCode.TESTS_FAILED
    assert _fail_text(rec) == [
        "axltest: the pool is turned off (AXL_IT_POOL=off), and a guest test cannot run without "
        "one: there is no booted fallback. Unset AXL_IT_POOL, or set it to auto, to use the "
        "user's pool service."]


def test_an_empty_pool_socket_with_no_reason_still_fails(pytester: pytest.Pytester,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    write(pytester, "test_n", GUEST_TEST)
    monkeypatch.setenv("AXL_PYTEST_POOL_SOCK", "")
    monkeypatch.delenv("AXL_PYTEST_POOL_OFF", raising=False)
    rec = inline(pytester, *PLUGIN)
    assert rec.ret == pytest.ExitCode.TESTS_FAILED
    assert _fail_text(rec)[0].startswith("axltest: the pool is turned off (AXL_PYTEST_POOL_SOCK "
                                         "is empty), and")


def test_a_pool_that_is_not_there_fails_naming_it(pytester: pytest.Pytester) -> None:
    write(pytester, "test_n", GUEST_TEST)
    sock = pytester.path / "none.sock"
    rec = inline(pytester, *PLUGIN, f"--axl-pool={sock}")
    assert rec.ret == pytest.ExitCode.TESTS_FAILED
    assert _fail_text(rec) == [
        f"axltest: no pool service answers on {sock}: [Errno 2] No such file or directory. "
        f"A guest test cannot run without a pool guest. {POOL_HINT}"]


HOSTED_SKIP = ("pytest guest tests skipped: a GitHub-hosted runner has no pool and the booted "
               "fallback is not built yet (docs/AXL-Pytest-Test-Framework-Design.md phase 3)")


def _skip_reasons(rec: pytest.HookRecorder) -> list[str]:
    out: list[str] = []
    for rep in rec.getreports("pytest_runtest_logreport"):
        if rep.skipped and isinstance(rep.longrepr, tuple):
            out.append(str(rep.longrepr[2]))
    return out


def test_a_hosted_runner_with_no_pool_skips_its_guest_tests_and_runs_the_rest(
        pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> None:
    write(pytester, "test_n", GUEST_TEST + """
    def test_host_only(): pass
""")
    monkeypatch.setenv("AXL_PYTEST_HOSTED_RUNNER", "1")
    sock = pytester.path / "none.sock"
    rec = inline(pytester, *PLUGIN, f"--axl-pool={sock}")
    assert (rec.ret, _skip_reasons(rec)) == (pytest.ExitCode.OK, [f"Skipped: {HOSTED_SKIP}"])
    passed, _skipped, failed = rec.listoutcomes()
    assert ([r.nodeid for r in passed], failed) == (["test_n.py::test_host_only"], [])  # host-only runs
    rec2 = inline(pytester, *PLUGIN, f"--axl-pool={sock}", "-k", "test_a")
    assert (rec2.ret, _skip_reasons(rec2)) == (77, [f"Skipped: {HOSTED_SKIP}"])


@pytest.mark.parametrize("hosted", ["", "0", "yes"])
def test_without_the_hosted_signal_no_pool_still_fails(
        pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, hosted: str) -> None:
    write(pytester, "test_n", GUEST_TEST)
    if hosted:
        monkeypatch.setenv("AXL_PYTEST_HOSTED_RUNNER", hosted)
    else:
        monkeypatch.delenv("AXL_PYTEST_HOSTED_RUNNER", raising=False)
    rec = inline(pytester, *PLUGIN, f"--axl-pool={pytester.path / 'none.sock'}")
    assert rec.ret == pytest.ExitCode.TESTS_FAILED


def test_the_hosted_signal_does_not_excuse_a_pool_turned_off(
        pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> None:
    write(pytester, "test_n", GUEST_TEST)
    monkeypatch.setenv("AXL_PYTEST_HOSTED_RUNNER", "1")
    monkeypatch.setenv("AXL_PYTEST_POOL_SOCK", "")
    assert inline(pytester, *PLUGIN).ret == pytest.ExitCode.TESTS_FAILED


class FakePool:
    """A pool service on a UNIX socket that says hello, then answers a lease
    with @lease_reply -- or, None, closes the connection (the service gone)."""

    def __init__(self, path: Path, lease_reply: dict[str, object] | None) -> None:
        self.path = path
        self.lease_reply = lease_reply
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(str(path))
        self.srv.listen(4)
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        conn, _ = self.srv.accept()
        with conn:
            f = conn.makefile("rwb")
            for raw in f:
                req = cast("dict[str, object]", json.loads(raw))
                if req.get("op") == "hello":
                    reply: dict[str, object] = {"ok": True, "instance": "fake", "agents": {}}
                elif self.lease_reply is None:
                    return
                else:
                    reply = self.lease_reply
                f.write(json.dumps({**reply, "id": req["id"]}).encode() + b"\n")
                f.flush()

    def close(self) -> None:
        self.srv.close()


@pytest.mark.parametrize(("reply", "why"), [
    ({"ok": False, "error": "no-agent", "detail": "no agent for AARCH64"},
     "no-agent: no agent for AARCH64"),
    ({"ok": False, "error": "unknown-class", "detail": "no class nosuch"},
     "unknown-class: no class nosuch"),
    (None, "eof: the service closed the connection"),
])
def test_a_lease_the_pool_cannot_give_fails_with_its_reason(
        pytester: pytest.Pytester, reply: dict[str, object] | None, why: str) -> None:
    write(pytester, "test_n", GUEST_TEST)
    sock = Path(tempfile.mkdtemp(prefix="axlfp.")) / "p.sock"   # short: sun_path holds 107
    pool = FakePool(sock, reply)
    try:
        rec = inline(pytester, *PLUGIN, f"--axl-pool={sock}", "--axl-arch", "X64")
    finally:
        pool.close()
    assert rec.ret == pytest.ExitCode.TESTS_FAILED
    assert _fail_text(rec) == [
        f"axltest: the pool on {sock} gave no plain/X64 guest: {why}. "
        f"A guest test cannot run without a pool guest. {POOL_HINT}"]


RETRY_TEST = """
    import pytest
    from pathlib import Path
    pytestmark = pytest.mark.module("tools")
    def test_flaky():
        f = Path(__file__).with_name("count")
        n = int(f.read_text()) if f.exists() else 0
        f.write_text(str(n + 1))
        assert n >= 1, "first attempt fails"
"""


def test_a_retry_that_passes_is_a_pass_and_attempt_1_is_logged(pytester: pytest.Pytester) -> None:
    write(pytester, "test_f", RETRY_TEST)
    logs = pytester.path / "logs"
    r = inner(pytester, "--axl-retry", "1", "--axl-logdir", str(logs))
    assert r.ret == pytest.ExitCode.OK
    assert r.parseoutcomes() == {"passed": 1}
    log = (logs / "pytest.test_f.py::test_flaky.log").read_text().splitlines()
    runner = [ln for ln in log if ln.startswith("TIMING: runner")]
    assert len(runner) == 2
    for ln, (attempt, rc) in zip(runner, ((1, 1), (2, 0)), strict=True):
        assert re.fullmatch(rf"TIMING: runner test=pytest\.test_f\.py::test_flaky attempt={attempt} "
                            rf"via=pool wall=[0-9]+\.[0-9]{{3}} cpu=[0-9]+\.[0-9]{{3}} rc={rc}", ln), ln
    assert "axltest: attempt 1 of test_f.py::test_flaky failed (call); retrying:" in log


def test_without_a_retry_the_first_failure_stands(pytester: pytest.Pytester) -> None:
    write(pytester, "test_f", RETRY_TEST)
    r = inner(pytester)
    assert r.ret == pytest.ExitCode.TESTS_FAILED
    assert r.parseoutcomes() == {"failed": 1}


# ---------------------------------------------------------------------------
# The result lines: one `  <ctest-name> PASS|FAIL|SKIP|UNJUDGED|CACHED <n>s`
# per CTest test at session end, the line scripts/ctest-report.py reads
# (docs/AXL-Test-Phase2-Design.md §4.2.3). Pinned whole.
# ---------------------------------------------------------------------------

VERDICT_TEST = """
    import pytest
    from pathlib import Path
    import axltest
    pytestmark = pytest.mark.module("tools")
    def test_pass(): pass
    def test_fail(): assert False, "boom"
    def test_skip(): pytest.skip("no widget here")
    def test_unjudged(): axltest.unjudged("1 timing bound missed while starved")
    def test_flaky():
        f = Path(__file__).with_name("count")
        n = int(f.read_text()) if f.exists() else 0
        f.write_text(str(n + 1))
        assert n >= 1, "first attempt fails"
"""
RESULT_RE = re.compile(r"^  pytest\.\S+ (PASS|FAIL|TIMEOUT|SKIP|UNJUDGED|CACHED) ")
DURATION_RE = re.compile(r"^(  pytest\.\S+ (?:PASS|FAIL|TIMEOUT|SKIP|UNJUDGED|CACHED)) \d+s")
FAIL_EXCERPT = """\
    --- {name} failure (last 25 lines) ---
    | >   def test_fail(): assert False, "boom"
    |                      ^^^^^^^^^^^^^^^^^^^^
    | E   AssertionError: boom
    | E   assert False
    |
    | test_v.py:7: AssertionError
    --- end {name} ---"""


def _result_lines(r: pytest.RunResult) -> list[str]:
    """The result lines and the excerpt lines under each (as ctest-report.py
    reads them: a result line, then the lines indented four)."""
    out: list[str] = []
    for ln in r.stdout.lines:
        if RESULT_RE.match(ln):
            # The seconds are the run's wall time, not the subject: under
            # load an inner run took 1s, and an exact "0s" failed a verify.
            # The format of the seconds is pinned on fixed values
            # (test_result_line_*, a stopped bundle's line).
            out.append(DURATION_RE.sub(r"\1 Ns", ln))
        elif out and ln.startswith("    ") and out[-1].startswith("  "):
            out.append(ln)
    return out


def test_each_test_prints_its_result_line(pytester: pytest.Pytester) -> None:
    write(pytester, "test_v", VERDICT_TEST)
    logs = pytester.path / "logs"
    r = inner(pytester, "--axl-retry=1", f"--axl-logdir={logs}")
    fail = "pytest.test_v.py::test_fail"
    assert _result_lines(r) == [
        "  pytest.test_v.py::test_pass PASS Ns",
        f"  {fail} FAIL Ns (after retry)",
        *FAIL_EXCERPT.format(name=fail).splitlines(),
        "  pytest.test_v.py::test_skip SKIP Ns (SKIP: no widget here)",
        "  pytest.test_v.py::test_unjudged UNJUDGED Ns (after retry; UNJUDGED: 1 timing bound "
        "missed while starved)",
        "  pytest.test_v.py::test_flaky PASS Ns (retry; attempt 1 failed -- see "
        "pytest.test_v.py::test_flaky.log)",
    ]
    assert r.ret == pytest.ExitCode.TESTS_FAILED


def test_without_a_retry_or_logs_the_lines_say_less(pytester: pytest.Pytester) -> None:
    write(pytester, "test_v", VERDICT_TEST)
    r = inner(pytester, "-k", "unjudged or flaky or fail")
    assert _result_lines(r) == [
        "  pytest.test_v.py::test_fail FAIL Ns",
        *FAIL_EXCERPT.format(name="pytest.test_v.py::test_fail").splitlines(),
        "  pytest.test_v.py::test_unjudged UNJUDGED Ns (UNJUDGED: 1 timing bound missed while "
        "starved)",
        "  pytest.test_v.py::test_flaky FAIL Ns",
        "    --- pytest.test_v.py::test_flaky failure (last 25 lines) ---",
        "    | def test_flaky():",
        "    |         f = Path(__file__).with_name(\"count\")",
        "    |         n = int(f.read_text()) if f.exists() else 0",
        "    |         f.write_text(str(n + 1))",
        "    | >       assert n >= 1, \"first attempt fails\"",
        "    | E       AssertionError: first attempt fails",
        "    | E       assert 0 >= 1",
        "    |",
        "    | test_v.py:14: AssertionError",
        "    --- end pytest.test_v.py::test_flaky ---",
    ]


def test_a_retry_after_unjudged_that_passes_says_so(pytester: pytest.Pytester) -> None:
    write(pytester, "test_u", """
        import pytest
        from pathlib import Path
        import axltest
        pytestmark = pytest.mark.module("tools")
        def test_starved():
            f = Path(__file__).with_name("count")
            n = int(f.read_text()) if f.exists() else 0
            f.write_text(str(n + 1))
            if n == 0:
                axltest.unjudged("starved")
    """)
    r = inner(pytester, "--axl-retry=1")
    assert (_result_lines(r), r.ret) == (
        ["  pytest.test_u.py::test_starved PASS Ns (retry; attempt 1 UNJUDGED)"], pytest.ExitCode.OK)


@pytest.mark.parametrize(("first", "line"), [
    # A judged FAIL stands over a retry that only skipped (lib/run-one.sh's rule).
    ("assert False", "FAIL Ns (after retry)"),
    # UNJUDGED, then a plain skip: still no verdict.
    ('axltest.unjudged("starved")', "UNJUDGED Ns (after retry, which skipped; UNJUDGED: starved)"),
], ids=["fail-then-skip", "unjudged-then-skip"])
def test_a_retry_that_only_skips_keeps_the_first_attempts_verdict(
        pytester: pytest.Pytester, first: str, line: str) -> None:
    second = 'pytest.skip("gone")'
    write(pytester, "test_r", f"""
        import pytest
        from pathlib import Path
        import axltest
        pytestmark = pytest.mark.module("tools")
        def test_r():
            f = Path(__file__).with_name("count")
            n = int(f.read_text()) if f.exists() else 0
            f.write_text(str(n + 1))
            if n == 0:
                {first}
            {second}
    """)
    r = inner(pytester, "--axl-retry=1")
    assert _result_lines(r)[0] == f"  pytest.test_r.py::test_r {line}"
    assert r.ret == (pytest.ExitCode.TESTS_FAILED if line.startswith("FAIL") else 77)


def test_a_session_whose_only_verdict_is_unjudged_exits_77(pytester: pytest.Pytester) -> None:
    write(pytester, "test_v", VERDICT_TEST)
    r = inner(pytester, "-k", "unjudged or pass")
    assert r.ret == 77            # nothing failed, something reached no verdict: not green


def test_a_bundle_prints_one_line_for_its_file(pytester: pytest.Pytester) -> None:
    write(pytester, "test_v", VERDICT_TEST)
    write(pytester, "test_ok", """
        import pytest
        pytestmark = pytest.mark.module("tools")
        def test_a(): pass
        def test_b(): pytest.skip("not here")
        def test_c(): pass
    """)
    write(pytester, "test_uj", """
        import pytest
        import axltest
        pytestmark = pytest.mark.module("tools")
        def test_a(): pass
        def test_b(): axltest.unjudged("starved")
    """)
    write(pytester, "test_sk", """
        import pytest
        pytestmark = pytest.mark.module("tools")
        def test_a(): pytest.skip("no widget")
        def test_b(): pytest.skip("no gadget")
    """)
    r = inner(pytester, "--axl-bundle", "--axl-retry=1", "test_ok.py", "test_sk.py",
              "test_uj.py", "test_v.py")
    assert _result_lines(r) == [
        "  pytest.test_ok.py PASS Ns (2 passed, 1 skipped)",
        "  pytest.test_sk.py SKIP Ns (SKIP: no widget)",
        "  pytest.test_uj.py UNJUDGED Ns (1 of 2 unjudged; UNJUDGED: starved)",
        "  pytest.test_v.py FAIL Ns (1 of 5 failed: test_fail)",
        *FAIL_EXCERPT.format(name="pytest.test_v.py::test_fail").splitlines(),
    ]


def test_a_stopped_bundle_keeps_the_excerpts_of_what_failed_before() -> None:
    from axltest.plugin import RunState, Verdict, result_lines
    st = RunState(arch="X64", logdir=None)
    st.results["pytest.t.py"] = [Verdict("t.py::test_a", "FAIL", "", 1.0, ["boom"]),
                                 Verdict("t.py::test_b", "PASS", "", 1.0, [])]
    st.stopped = ("pytest.t.py", "SIGTERM", 3.5)
    assert result_lines(st, bundled=True) == [
        "  pytest.t.py FAIL 3s (stopped by SIGTERM from outside -- not a verdict)",
        "    --- pytest.t.py::test_a failure (last 25 lines) ---",
        "    | boom",
        "    --- end pytest.t.py::test_a ---",
    ]


def test_a_stop_between_tests_still_reads_as_stopped() -> None:
    # A TERM that lands outside a test's protocol (between items, while its
    # reports are logged): the CTest test the session is running is still
    # the one stopped, not a PASS line under pytest's exit 2.
    from axltest.plugin import RunState, Verdict, mark_stopped
    st = RunState(arch="X64", logdir=None)
    st.results["pytest.t.py"] = [Verdict("t.py::test_a", "PASS", "", 1.2, [])]
    mark_stopped(st, "SIGTERM")
    assert st.stopped == ("pytest.t.py", "SIGTERM", 1.2)
    st.stopped = ("pytest.t.py", "SIGHUP", 2.0)
    mark_stopped(st, "SIGTERM")               # stopped inside a test: kept as it was
    assert st.stopped == ("pytest.t.py", "SIGHUP", 2.0)


def test_the_result_line_formatter_covers_cached() -> None:
    from axltest.plugin import result_line
    assert result_line("pytest.t.py::test_a", "CACHED", 0.4,
                       "inputs identical to its last green run: logs/x.log") == \
        "  pytest.t.py::test_a CACHED 0s (inputs identical to its last green run: logs/x.log)"
    assert result_line("pytest.t.py", "PASS", 2.9, "") == "  pytest.t.py PASS 2s"


# ---------------------------------------------------------------------------
# The CTest registration
# ---------------------------------------------------------------------------

EMIT_TEST = """
    import pytest
    from axltest import Case, case_params
    pytestmark = [pytest.mark.module("tools"), pytest.mark.guest("plain"), pytest.mark.builds("tools")]
    T = [Case("a", "x.efi", labels=("tool:x",)), Case("b", "y.efi")]
    @case_params(T)
    def test_t(case): pass
    @pytest.mark.arch("x64")
    @pytest.mark.local_only
    @pytest.mark.est(7)
    @pytest.mark.needs("jq")
    def test_u(): pass
"""


def test_the_registration_is_exactly_this(pytester: pytest.Pytester) -> None:
    write(pytester, "test_e", EMIT_TEST)
    out = pytester.path / "reg.cmake"
    r = inner(pytester, "--collect-only", "-q", "--axl-arch", "X64", "--axl-emit-ctest", str(out))
    assert r.ret == pytest.ExitCode.OK
    assert out.read_text().splitlines() == [
        "# axltest's CTest registration for X64 (test/axltest/ctest.py).",
        "add_test([==[pytest.test_e.py]==] ${AXL_PYTEST_CMD} [==[--axl-bundle]==] [==[test_e.py]==])",
        "set_tests_properties([==[pytest.test_e.py]==] PROPERTIES LABELS "
        "[==[integration;pytest;bundle;bundle:tools;arch:both;local-only;needs:jq;guest:plain]==])",
        "list(APPEND AXL_PYTEST_ALL [==[pytest.test_e.py]==])",
        "list(APPEND AXL_PYTEST_COST [==[pytest.test_e.py=11]==])",
        "list(APPEND AXL_PYTEST_GUEST [==[pytest.test_e.py=plain]==])",
        "add_test([==[pytest.test_e.py::test_t[a]]==] ${AXL_PYTEST_CMD} [==[test_e.py::test_t[a]]==])",
        "set_tests_properties([==[pytest.test_e.py::test_t[a]]==] PROPERTIES LABELS "
        "[==[pytest;case;module:tools;arch:both;guest:plain;tool:x]==])",
        "list(APPEND AXL_PYTEST_ALL [==[pytest.test_e.py::test_t[a]]==])",
        "list(APPEND AXL_PYTEST_COST [==[pytest.test_e.py::test_t[a]=2]==])",
        "list(APPEND AXL_PYTEST_GUEST [==[pytest.test_e.py::test_t[a]=plain]==])",
        "add_test([==[pytest.test_e.py::test_t[b]]==] ${AXL_PYTEST_CMD} [==[test_e.py::test_t[b]]==])",
        "set_tests_properties([==[pytest.test_e.py::test_t[b]]==] PROPERTIES LABELS "
        "[==[pytest;case;module:tools;arch:both;guest:plain]==])",
        "list(APPEND AXL_PYTEST_ALL [==[pytest.test_e.py::test_t[b]]==])",
        "list(APPEND AXL_PYTEST_COST [==[pytest.test_e.py::test_t[b]=2]==])",
        "list(APPEND AXL_PYTEST_GUEST [==[pytest.test_e.py::test_t[b]=plain]==])",
        "add_test([==[pytest.test_e.py::test_u]==] ${AXL_PYTEST_CMD} [==[test_e.py::test_u]==])",
        "set_tests_properties([==[pytest.test_e.py::test_u]==] PROPERTIES LABELS "
        "[==[pytest;case;module:tools;arch:x64;local-only;needs:jq;guest:plain]==])",
        "list(APPEND AXL_PYTEST_ALL [==[pytest.test_e.py::test_u]==])",
        "list(APPEND AXL_PYTEST_COST [==[pytest.test_e.py::test_u=7]==])",
        "list(APPEND AXL_PYTEST_GUEST [==[pytest.test_e.py::test_u=plain]==])",
        "list(APPEND AXL_PYTEST_BUILDS [==[tools]==])",
    ]


def test_a_test_that_reads_the_staged_sdk_asks_the_prep_to_restage_it(pytester: pytest.Pytester) -> None:
    write(pytester, "test_s", """
        import pytest
        pytestmark = pytest.mark.module("tools")
        @pytest.mark.sdk
        def test_a(): pass
    """)
    out = pytester.path / "reg.cmake"
    r = inner(pytester, "--collect-only", "-q", "--axl-arch", "X64", "--axl-emit-ctest", str(out))
    assert r.ret == pytest.ExitCode.OK
    lines = out.read_text().splitlines()
    # ...and its labels say so, for the selector (an SDK-side change picks it)
    assert [ln for ln in lines if "PROPERTIES LABELS" in ln] == [
        "set_tests_properties([==[pytest.test_s.py]==] PROPERTIES LABELS "
        "[==[integration;pytest;bundle;bundle:tools;arch:both;sdk]==])",
        "set_tests_properties([==[pytest.test_s.py::test_a]==] PROPERTIES LABELS "
        "[==[pytest;case;module:tools;arch:both;sdk]==])"]
    assert lines[-1] == "set(AXL_PYTEST_SDK 1)"


@pytest.mark.parametrize(("marked", "prebuilt", "staged"),
                         [(True, False, True), (False, False, False), (True, True, False)],
                         ids=["sdk", "control-no-sdk", "control-prep-staged-it"])
def test_a_direct_run_restages_the_sdk_for_a_test_that_reads_it(
        pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch,
        marked: bool, prebuilt: bool, staged: bool) -> None:
    import axltest.plugin
    flag = pytester.path / "staged"
    monkeypatch.setattr(axltest.plugin, "STAGE_SDK", ["touch", str(flag)])
    monkeypatch.setenv("AXL_PYTEST_PREBUILT", "1" if prebuilt else "0")
    write(pytester, "test_s", f"""
        import pytest
        pytestmark = pytest.mark.module("tools")
        {"@pytest.mark.sdk" if marked else ""}
        def test_a(): pass
    """)
    r = inner(pytester, "--axl-arch", "X64")
    assert (r.ret, flag.exists()) == (pytest.ExitCode.OK, staged)


def test_the_aa64_registration_leaves_an_x64_only_test_out(pytester: pytest.Pytester) -> None:
    write(pytester, "test_e", EMIT_TEST)
    out = pytester.path / "reg.cmake"
    inner(pytester, "--collect-only", "-q", "--axl-arch", "AARCH64", "--axl-emit-ctest", str(out))
    names = [ln for ln in out.read_text().splitlines() if ln.startswith("list(APPEND AXL_PYTEST_ALL")]
    assert names == ["list(APPEND AXL_PYTEST_ALL [==[pytest.test_e.py]==])",
                     "list(APPEND AXL_PYTEST_ALL [==[pytest.test_e.py::test_t[a]]==])",
                     "list(APPEND AXL_PYTEST_ALL [==[pytest.test_e.py::test_t[b]]==])"]


def test_a_bundle_of_two_classes_takes_a_slot_of_each(pytester: pytest.Pytester) -> None:
    write(pytester, "test_two", """
        import pytest
        pytestmark = pytest.mark.module("tools")
        @pytest.mark.guest("plain")
        def test_a(): pass
        @pytest.mark.guest("standard")
        def test_b(): pass
    """)
    out = pytester.path / "o"
    r = inner(pytester, "--collect-only", "-q", "--axl-arch", "X64", "--axl-emit-ctest", str(out))
    assert r.ret == pytest.ExitCode.OK
    text = out.read_text().splitlines()
    assert text[1:6] == [
        "add_test([==[pytest.test_two.py]==] ${AXL_PYTEST_CMD} [==[--axl-bundle]==] [==[test_two.py]==])",
        "set_tests_properties([==[pytest.test_two.py]==] PROPERTIES LABELS "
        "[==[integration;pytest;bundle;bundle:tools;arch:both;guest:plain;guest:standard]==])",
        "list(APPEND AXL_PYTEST_ALL [==[pytest.test_two.py]==])",
        "list(APPEND AXL_PYTEST_COST [==[pytest.test_two.py=4]==])",
        "list(APPEND AXL_PYTEST_GUEST [==[pytest.test_two.py=plain,standard]==])",
    ]


# ---------------------------------------------------------------------------
# A bundle on a real lease (the pool must be up): a test's own guest marker,
# and a clean guest after a test that failed.
# ---------------------------------------------------------------------------

def _leases(log: Path) -> list[str]:
    return [ln for ln in log.read_text().splitlines() if ln.startswith("axltest lease: leased ")]


def test_a_bundle_leases_the_class_each_test_names(pytester: pytest.Pytester) -> None:
    write(pytester, "test_own", """
        import pytest
        pytestmark = pytest.mark.module("tools")
        @pytest.mark.guest("plain")
        def test_a(guest):
            assert guest.run("cd").status == 0
        @pytest.mark.guest("plain")
        def test_b(guest):
            assert guest.run("cd").status == 0
    """)
    logs = pytester.path / "logs"
    r = inner(pytester, "--axl-bundle", "--axl-logdir", str(logs))
    assert (r.ret, r.parseoutcomes()) == (pytest.ExitCode.OK, {"passed": 2})
    assert len(_leases(logs / "pytest.test_own.py.log")) == 1      # one lease per class per file


def test_a_bundle_restores_the_guest_after_a_failed_test(pytester: pytest.Pytester) -> None:
    write(pytester, "test_fail", """
        import pytest
        pytestmark = [pytest.mark.module("tools"), pytest.mark.guest("plain")]
        def test_a(guest):
            guest.run("cd")
            assert False, "fails, leaving its guest used"
        def test_b(guest):
            assert guest.timing.restores == 1
        def test_c(guest):
            assert guest.timing.restores == 1   # b passed: no second restore
    """)
    r = inner(pytester, "--axl-bundle")
    assert (r.ret, r.parseoutcomes()) == (pytest.ExitCode.TESTS_FAILED, {"failed": 1, "passed": 2})


def test_a_bundle_restores_the_guest_after_a_test_added_a_usb_stick(pytester: pytest.Pytester) -> None:
    # The pool's sweep removes a stick only at release or restore: a test
    # that PASSED after adding one must not hand the next test its volume.
    # standard: the machine with the xHCI a stick goes on (plain has none).
    write(pytester, "test_stick", """
        import pytest
        pytestmark = [pytest.mark.module("tools"), pytest.mark.guest("standard")]
        def test_a(guest, tmp_path):
            f = tmp_path / "f.txt"
            f.write_text("x")
            guest.usb_stick({"f.txt": f})
            assert guest.devices_added
        def test_b(guest):
            assert (guest.timing.restores, guest.devices_added) == (1, False)
        def test_c(guest):
            assert guest.timing.restores == 1   # b added nothing: no second restore
    """)
    r = inner(pytester, "--axl-bundle")
    assert (r.ret, r.parseoutcomes()) == (pytest.ExitCode.OK, {"passed": 3})


# ---------------------------------------------------------------------------
# A Run, read from the agent's answer
# ---------------------------------------------------------------------------

def _exec(stdout: str, stderr: str, status: str = "0x0") -> ExecResult:
    return ExecResult(http_status=200, outcome="ran", status=status, stdout=stdout,
                      stdout_state="captured", stderr=stderr, stderr_state="captured", ms=5)


CLEAN = "22:23:27.310735 [INFO]  mem: no leaks detected"


def test_a_run_has_lf_line_ends_and_its_clean_verdict_taken_out() -> None:
    r = parse_exec("t.efi", _exec("a\r\nb\r\n", f"oops\r\n{CLEAN}\r\n", "0x2"),
                  b"\x1b[1m\x1b[33mhi\x1b[0m\r\n", 9)
    assert (r.status, r.stdout, r.stderr, r.console, r.verdict) == (2, "a\nb\n", "oops\n", "hi\n", "clean")


def test_a_verdict_alone_leaves_stderr_empty() -> None:
    assert parse_exec("t.efi", _exec("", f"{CLEAN}\r\n"), b"", 1).stderr == ""


def test_a_leak_report_is_a_leak() -> None:
    err = "1:2:3.4 [WARN]  === AxlMem leak report: 1 allocations, 16 bytes ===\r\n"
    assert parse_exec("t.efi", _exec("", err), b"", 1).verdict == "leaked"


def test_two_clean_verdicts_for_one_line_are_not_trusted() -> None:
    assert parse_exec("t.efi", _exec("", f"{CLEAN}\r\n{CLEAN}\r\n"), b"", 1).verdict == "leaked"


def test_no_verdict_is_none() -> None:
    assert parse_exec("cd", _exec("", ""), b"", 1).verdict == "none"


def test_an_efi_status_keeps_its_high_bit() -> None:
    assert parse_exec("x", _exec("", "", "0x8000000000000015"), b"", 1).status == 0x8000000000000015


# ---------------------------------------------------------------------------
# Case tables
# ---------------------------------------------------------------------------

def _run(cmd: str, status: int = 0, stdout: str = "", stderr: str = "", console: str = "",
         verdict: str = "clean") -> Run:
    return Run(line=cmd, outcome="ran", status=status, stdout=stdout, stderr=stderr,
               console=console, verdict=verdict, stdout_state="captured",
               stderr_state="captured", ms=1, clean_verdicts=1 if verdict == "clean" else 0)


class StubShell:
    """Answers each line from a table, and remembers the order."""

    def __init__(self, answers: dict[str, Run]) -> None:
        self.answers = answers
        self.lines: list[str] = []

    def run(self, line: str, console: bool = False) -> Run:
        self.lines.append(line)
        return self.answers[line]


@pytest.mark.parametrize(("table", "message"), [
    ([Case("a", "x"), Case("a", "y")], "case a: named twice"),
    ([Case("a b", "x")], "case name 'a b': use [A-Za-z0-9_.-]"),
    ([Case("a", "x", requires=("z",))], "case a: requires z, which is no case"),
    ([Case("a", "x", requires=("b",)), Case("b", "y", requires=("a",))],
     "case a: requires itself (a -> b -> a)"),
    ([Case("a", "x", verdict="dirty")], "case a: verdict 'dirty' is not clean, none or None"),
])
def test_a_bad_table_names_its_row(table: list[Case], message: str) -> None:
    with pytest.raises(CaseTableError) as e:
        check_table(table)
    assert str(e.value) == message


def test_requires_run_first_once_each_on_the_same_shell() -> None:
    table = [Case("mk", "mk.efi"), Case("ls", "ls.efi", stdout="f\n", requires=("mk",)),
             Case("rm", "rm.efi", requires=("mk", "ls"))]
    sh = StubShell({"mk.efi": _run("mk.efi"), "ls.efi": _run("ls.efi", stdout="f\n"),
                    "rm.efi": _run("rm.efi")})
    run_case(sh, table[2], table)
    assert sh.lines == ["mk.efi", "ls.efi", "rm.efi"]


def test_a_failing_prerequisite_is_named_as_setup() -> None:
    table = [Case("mk", "mk.efi"), Case("ls", "ls.efi", requires=("mk",))]
    sh = StubShell({"mk.efi": _run("mk.efi", status=2), "ls.efi": _run("ls.efi")})
    with pytest.raises(pytest.fail.Exception) as e:
        run_case(sh, table[1], table)
    assert str(e.value).splitlines()[0] == "mk (setup for ls): status 2 (0x2), want 0"
    assert sh.lines == ["mk.efi"]


def test_every_miss_is_named() -> None:
    c = Case("c", "c.efi", rc=0, stdout="x\n", stderr="", lines=("hdr",), absent=("Aborted",))
    r = _run("c.efi", status=1, stdout="y\n", stderr="e\n", console="Aborted\n", verdict="none")
    assert failures(c, r) == [
        "status 1 (0x1), want 0",
        "stdout 'y\\n', want 'x\\n'",
        "stderr 'e\\n', want ''",
        "no stdout line 'hdr'",
        "console 'Aborted\\n', want ''",
        "'Aborted' in the output",
        "leak verdict none, want clean",
    ]


class StubStager(StubShell):
    """A StubShell that also records what it was asked to stage and put."""

    def __init__(self, answers: dict[str, Run]) -> None:
        super().__init__(answers)
        self.calls: list[str] = []

    def run(self, line: str, console: bool = False) -> Run:
        self.calls.append(f"run {line}")
        return super().run(line)

    def stage(self, src: Path, dest: str | None = None) -> None:
        self.calls.append(f"stage {src}")

    def put(self, dest: str, text: str) -> None:
        self.calls.append(f"put {dest}")


def test_a_tool_case_is_labelled_with_the_tool_its_line_runs() -> None:
    c = tool_case("g", "grep.efi -c axl s.txt", 1, stdout="0\n")
    assert (c.labels, tool_of(c), c.rc, c.stdout) == (("tool:grep",), "grep", 1, "0\n")


@pytest.mark.parametrize(("cmd", "tool"), [
    ("echo a:b | cut.efi -d: -f2", "cut"),
    ('ver | grep.efi "UEFI x"', "grep"),
    ("sed.efi -n 2p nums.txt", "sed"),
    ("echo x | sha256sum.efi", "sha256sum"),
])
def test_a_tool_case_is_labelled_with_the_efi_its_line_runs_even_behind_a_pipe(cmd: str, tool: str) -> None:
    assert tool_of(tool_case("t", cmd)) == tool


def test_run_tool_case_stages_only_the_tools_its_row_and_prerequisites_run() -> None:
    table = [tool_case("mk", "tar.efi -cf t"), tool_case("mid", "cat.efi t", requires=("mk",)),
             tool_case("ls", "cat.efi -n t", requires=("mid",)), tool_case("other", "grep.efi x")]
    sh = StubStager({c.cmd: _run(c.cmd) for c in table})
    run_tool_case(sh, Path("/b"), table[2], table, files={"s.txt": "hi\n"})
    assert sh.calls == ["stage /b/tools/cat.efi", "stage /b/tools/tar.efi", "put s.txt",
                        "run tar.efi -cf t", "run cat.efi t", "run cat.efi -n t"]


def test_case_params_labels_a_row_with_every_tool_its_prerequisites_run() -> None:
    # A row stages the tools of its prerequisites too (run_tool_case), so a
    # change to one of them must select it: label selection (which-gates,
    # run-integration --for) reads exactly these labels.
    table = [tool_case("set", "echo x | clip.efi"), tool_case("get", "paste.efi", requires=("set",)),
             tool_case("other", "grep.efi x")]
    params = cast("pytest.MarkDecorator", case_params(table)).mark.args[1]
    labels = {p.id: sorted(lb for m in p.marks for lb in m.args) for p in params}
    assert labels == {"set": ["tool:clip"], "get": ["tool:clip", "tool:paste"], "other": ["tool:grep"]}


def test_an_image_case_is_labelled_with_its_build_root_image() -> None:
    assert image_case("a", "exit-status-selftest.efi 34", 0x34).labels == ("image:exit-status-selftest",)
    assert image_case("b", "run.nsh", image="timer-res-selftest").labels == ("image:timer-res-selftest",)
    with pytest.raises(CaseTableError):
        image_case("c", "run.nsh")


def test_run_tool_case_stages_an_image_from_the_build_root_and_a_tool_from_tools() -> None:
    table = [image_case("img", "probe.efi"), tool_case("t", "echo x | cut.efi -c1", requires=("img",))]
    sh = StubStager({c.cmd: _run(c.cmd) for c in table})
    run_tool_case(sh, Path("/b"), table[1], table)
    assert sh.calls == ["stage /b/probe.efi", "stage /b/tools/cut.efi", "run probe.efi", "run echo x | cut.efi -c1"]


def test_for_arch_replaces_the_fields_a_row_has_for_this_arch() -> None:
    row = tool_case("smbios", "dmidecode.efi --smbios-version", stdout="", stderr="")
    arch = {"smbios": {"X64": {"stdout": "2.8\n"}, "AARCH64": {"stdout": "3.0\n", "lines": ("x",)}}}
    assert (for_arch(row, "AARCH64", arch).stdout, for_arch(row, "AARCH64", arch).lines) == ("3.0\n", ("x",))
    assert for_arch(row, "X64", arch).stdout == "2.8\n"
    other = tool_case("other", "cat.efi x")
    assert for_arch(other, "X64", arch) is other


def test_sdk_version_is_the_trees_release_version() -> None:
    assert SDK_VERSION == (TREE / "VERSION").read_text().strip() != ""


def test_a_run_that_meets_its_row_has_no_misses() -> None:
    c = Case("c", "c.efi", stdout="hdr\nbody\n", lines=("hdr",))
    assert failures(c, _run("c.efi", stdout="hdr\nbody\n")) == []


def test_case_params_gives_one_node_per_row_with_its_labels(pytester: pytest.Pytester) -> None:
    write(pytester, "test_p", """
        import pytest
        from axltest import Case, case_params
        pytestmark = pytest.mark.module("tools")
        T = [Case("a", "x.efi", labels=("tool:x",)), Case("b", "y.efi")]
        @case_params(T)
        def test_t(case):
            assert case.name in ("a", "b")
    """)
    r = inner(pytester, "-v", "-m", "labels")
    assert r.ret == pytest.ExitCode.OK
    assert r.parseoutcomes() == {"passed": 1, "deselected": 1}
    assert [ln.split(" ")[0] for ln in r.stdout.lines if " PASSED" in ln] == ["test_p.py::test_t[a]"]


# ---------------------------------------------------------------------------
# A TERM (CTest's backstop) tears fixtures down: the lease goes back.
# ---------------------------------------------------------------------------

def test_a_term_runs_every_fixture_teardown(pytester: pytest.Pytester) -> None:
    write(pytester, "test_t", """
        import time
        from pathlib import Path
        import pytest
        pytestmark = pytest.mark.module("tools")
        @pytest.fixture(scope="module")
        def held():
            Path("started").write_text("1")
            yield
            Path("released").write_text("1")
        def test_hang(held):
            time.sleep(60)
    """)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    proc = subprocess.Popen([sys.executable, "-m", "pytest", *PLUGIN, "-q"], cwd=pytester.path,
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    deadline = time.monotonic() + 20
    while not (pytester.path / "started").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    proc.send_signal(signal.SIGTERM)
    out, _ = proc.communicate(timeout=20)
    assert (proc.returncode, (pytester.path / "released").exists()) == (2, True), out.decode()
    # Its result line says it was stopped, not that it failed on its own.
    lines = [ln for ln in out.decode().splitlines() if RESULT_RE.match(ln)]
    assert len(lines) == 1 and re.fullmatch(
        r"  pytest\.test_t\.py::test_hang FAIL [0-9]+s \(stopped by SIGTERM from outside -- "
        r"not a verdict\)", lines[0]), out.decode()


def test_axl_label_selects_by_the_registrations_labels(pytester: pytest.Pytester) -> None:
    write(pytester, "test_l", EMIT_TEST)
    r = inner(pytester, "--collect-only", "-q", "--axl-label", "tool:x", "--axl-label", "module:tools")
    assert [ln for ln in r.stdout.lines if "::" in ln] == ["test_l.py::test_t[a]"]
    assert r.parseoutcomes()["deselected"] == 2


# ---------------------------------------------------------------------------
# On a real lease (the pool must be up): the guest-used mark and a restore.
# ---------------------------------------------------------------------------

@pytest.mark.guest("plain")
def test_the_guest_used_mark_and_a_restore(guest: Guest) -> None:
    env = guest.env
    # What a lease client adds, as poolclient's class_env adds it.
    from poolclient import classes
    from axltest.plugin import TREE
    cs = classes.load(TREE / classes.CLASSES_FILE)
    assert (env["AXL_POOL_SOCKET"], env["AXL_POOL_CLASS_ARGS"], env["AXL_POOL_AGENT_LATENCY"],
            env["AXL_POOL_LEASE_MS"]) == (
        str(guest.sock), "\n".join(cs.machine_args("plain", guest.arch)),
        cs.get("plain").agent_latency, str(guest.timing.lease_ms))
    mark = Path(env["AXL_POOL_USED_MARK_FILE"])
    vol, _, gdir = env["AXL_POOL_GUEST_DIR"].partition(":")
    assert mark.name == f"guest-used.{env['AXL_POOL_LEASE']}"
    assert (mark.exists(), guest.used) == (False, False)  # a snapshot class's fresh grant
    r = guest.run("cd")
    assert (r.status, r.stdout, mark.exists()) == (0, f"{vol.upper()}:{gdir}\n", True)
    guest.restore()
    assert (mark.exists(), guest.used) == (False, False)  # clean again
    r = guest.run("cd")                                   # enters the share again, marked
    assert (r.status, r.stdout, mark.exists()) == (0, f"{vol.upper()}:{gdir}\n", True)


# ---------------------------------------------------------------------------
# The transport seam: a Guest drives ONE replaceable channel.
# ---------------------------------------------------------------------------

class FakeTransport:
    """A channel that remembers every call and answers each line from a table."""

    name = "fake"

    def __init__(self, answers: dict[str, Run]) -> None:
        self.answers = answers
        self.calls: list[str] = []
        self.files: dict[str, bytes] = {}

    def enter(self) -> None:
        self.calls.append("enter")

    def run(self, line: str, console: bool = False, timeout: float = LINE_TIMEOUT_S) -> Run:
        self.calls.append(f"run {line}" if timeout == LINE_TIMEOUT_S else f"run {line} @{timeout:g}")
        return self.answers[line]

    def put(self, dest: str, data: bytes) -> None:
        self.calls.append(f"put {dest}")
        self.files[dest] = data

    def reset(self) -> None:
        self.calls.append("reset")

    def close(self) -> None:
        self.calls.append("close")


def test_a_case_table_runs_unchanged_over_another_transport(tmp_path: Path) -> None:
    table = [Case("mk", "mk.efi"), Case("ls", "ls.efi", stdout="f\n", requires=("mk",))]
    fake = FakeTransport({"mk.efi": _run("mk.efi"), "ls.efi": _run("ls.efi", stdout="f\n")})
    g = Guest(sock=tmp_path / "unused.sock", tree=tmp_path, class_name="plain", arch="X64")
    g.attach(fake)
    src = tmp_path / "t.efi"
    src.write_bytes(b"MZ-image")
    g.stage(src)
    g.stage(src)                          # unchanged: not sent again
    g.put("sample.txt", "hi\n")
    run_case(g, table[1], table)
    assert fake.calls == ["put t.efi", "put sample.txt", "enter", "run mk.efi", "run ls.efi"]
    assert fake.files == {"t.efi": b"MZ-image", "sample.txt": b"hi\n"}
    # Every stage(), sent or not, is in the lease's set -- what a node is
    # credited with (sha256, the name it was staged as).
    assert g.staged == {(hashlib.sha256(b"MZ-image").hexdigest(), "t.efi")}


def test_a_line_may_wait_longer_than_the_line_limit(tmp_path: Path) -> None:
    # A fixture that serves until its own deadline (ssh-server-selftest) is
    # one line that outlives LINE_TIMEOUT_S: its wait is the caller's.
    fake = FakeTransport({"srv.efi": _run("srv.efi"), "ls": _run("ls")})
    g = Guest(sock=tmp_path / "unused.sock", tree=tmp_path, class_name="plain", arch="X64")
    g.attach(fake)
    g.run("srv.efi", console=True, timeout=300)
    g.run("ls")
    assert fake.calls == ["enter", "run srv.efi @300", "run ls"]


EXEC_CLI = r"""#!/bin/bash
# `axlvmpool exec ...`: records its argv, answers a line that ran.
printf '%s\n' "$*" >> "$EXEC_LOG"
echo out
"""


def test_the_socket_agent_asks_the_pool_for_the_lines_own_limit(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cli = tmp_path / "axlvmpool-stub"
    cli.write_text(EXEC_CLI)
    cli.chmod(0o755)
    log = tmp_path / "exec.log"
    monkeypatch.setenv("AXL_POOL_CLI", str(cli))
    monkeypatch.setenv("EXEC_LOG", str(log))
    ch = PoolCliAgent({"AXL_POOL_GUEST_DIR": "fs0:\\w", "AXL_POOL_HOST_DIR": str(tmp_path),
                       "AXL_POOL_SERIAL": str(tmp_path / "serial.log")})
    ch.run("a.efi")
    ch.run("b.efi", console=True, timeout=300)
    assert log.read_text().split("\n") == ["exec --timeout 60 -- a.efi",
                                           "exec --timeout 300 --console -- b.efi", ""]


def test_the_http_agent_waits_the_lines_own_limit(tmp_path: Path) -> None:
    # An agent that answers after 1 s: a line given 0.3 s is a GuestError
    # (no answer), one given 5 s gets its answer.
    body = json.dumps({"outcome": "ran", "status": "0", "execute": "", "reset_ok": True, "ms": 1,
                       "stdout": "", "stdout_state": "captured", "stderr": "",
                       "stderr_state": "captured", "shell_exiting": False,
                       "canary": ""}).encode()

    class Slow(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 -- the stdlib's name
            self.rfile.read(int(self.headers["Content-Length"]))
            time.sleep(1)
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        ch = HttpAgent({"AXL_POOL_AGENT": f"127.0.0.1:{srv.server_address[1]}",
                        "AXL_POOL_GUEST_DIR": "fs0:\\w", "AXL_POOL_HOST_DIR": str(tmp_path),
                        "AXL_POOL_SERIAL": str(tmp_path / "serial.log")})
        with pytest.raises(GuestError):
            ch.run("a.efi", timeout=0.3)
        assert ch.run("b.efi", timeout=5).outcome == "ran"
        ch.close()
    finally:
        srv.shutdown()
        srv.server_close()


DISK_CLI = r"""#!/bin/bash
# `axlvmpool disk IMAGE`: recorded with a copy of the image as the pool saw
# it; answers a device id, or ($DISK_REFUSE) refuses as the pool would.
printf '%s\n' "$*" >> "$DISK_LOG"
[[ "$1" == disk ]] || { echo "unexpected op $1" >&2; exit 2; }
[[ -n "${DISK_REFUSE:-}" ]] && { echo "axlvmpool disk: $DISK_REFUSE" >&2; exit 1; }
cp "$2" "$DISK_LOG.img"
echo qp_disk0
"""


@pytest.fixture
def disk_guest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Guest, FakeTransport, Path]:
    cli = tmp_path / "axlvmpool-stub"
    cli.write_text(DISK_CLI)
    cli.chmod(0o755)
    log = tmp_path / "disk.log"
    monkeypatch.setenv("AXL_POOL_CLI", str(cli))
    monkeypatch.setenv("DISK_LOG", str(log))
    fake = FakeTransport({"map -u": _run("map -u")})
    g = Guest(sock=tmp_path / "unused.sock", tree=tmp_path, class_name="plain", arch="X64")
    g.attach(fake)
    g._lease = {"env": {}}  # pyright: ignore[reportPrivateUsage]
    return g, fake, log


def test_a_usb_stick_is_the_pools_disk_then_mapped(disk_guest: tuple[Guest, FakeTransport, Path],
                                                   tmp_path: Path) -> None:
    # The pool attaches it (`axlvmpool disk`, removed by its own sweep at
    # release and restore); the guest maps it (`map -u`, which keeps every
    # existing fsN:).
    g, fake, log = disk_guest
    src = tmp_path / "Zz.efi"
    src.write_bytes(b"MZ-zz")
    image = g.usb_stick({"drivers/x64/Zz.efi": src}, label="D2")
    assert log.read_text().splitlines() == [f"disk {image}"]
    assert fake.calls == ["enter", "run map -u"]
    seen = Path(f"{log}.img")
    got = subprocess.run(["mtype", "-i", str(seen), "::/drivers/x64/Zz.efi"],
                         capture_output=True, check=True).stdout
    assert got == b"MZ-zz"
    label = subprocess.run(["mlabel", "-s", "-i", str(seen), "::"], capture_output=True,
                           text=True, check=True).stdout.strip()
    assert label == "Volume label is D2"
    sha = hashlib.sha256(b"MZ-zz").hexdigest()
    # Keyed and credited as a staged image is.
    assert (sha, "usb/drivers/x64/Zz.efi") in g.staged
    assert ("staged", str(src.resolve()), sha) in g.inputs
    # The image outlives the call (the guest reads it until the lease
    # ends) and goes with the release.
    assert image.is_file()
    g.release()
    assert not image.exists()


class _ReleasePool:
    """A pool connection that records whether the stick's image still
    existed when the pool released the lease (the pool may read it until
    then)."""

    def __init__(self, image: list[Path]) -> None:
        self.image = image
        self.seen: list[bool] = []

    def release(self, _lease: object) -> dict[str, str]:
        self.seen.append(self.image[0].is_file())
        return {"outcome": "released"}

    def restore(self, _lease_id: str, _token: str) -> None:
        pass

    def close(self) -> None:
        pass


def test_a_usb_stick_lives_until_the_pool_released_the_lease(
        disk_guest: tuple[Guest, FakeTransport, Path], tmp_path: Path) -> None:
    g, _fake, _log = disk_guest
    g._lease = {"id": "L1", "env": {"AXL_POOL_RESTORE_TOKEN": "t"}}  # pyright: ignore[reportPrivateUsage]
    src = tmp_path / "a.txt"
    src.write_text("a")
    holder: list[Path] = []
    pool = _ReleasePool(holder)
    g._pc = cast("Any", pool)  # pyright: ignore[reportPrivateUsage]
    holder.append(g.usb_stick({"a.txt": src}))
    assert g.devices_added
    # A restore drops the stick (the pool's sweep) but not the image, and
    # the guest is clean again.
    g.restore()
    assert (holder[0].is_file(), g.devices_added) == (True, False)
    g.release()
    assert pool.seen == [True]               # still there when the pool let go
    assert not holder[0].exists()            # gone after


def test_two_usb_sticks_are_two_disks(disk_guest: tuple[Guest, FakeTransport, Path],
                                      tmp_path: Path) -> None:
    g, _fake, log = disk_guest
    src = tmp_path / "a.txt"
    src.write_text("a")
    one, two = g.usb_stick({"a.txt": src}), g.usb_stick({"a.txt": src})
    assert one != two
    assert log.read_text().splitlines() == [f"disk {one}", f"disk {two}"]


def test_a_usb_stick_the_pool_refuses_is_a_guest_error(disk_guest: tuple[Guest, FakeTransport, Path],
                                                       tmp_path: Path,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    g, fake, _log = disk_guest
    monkeypatch.setenv("DISK_REFUSE", "no free xHCI port")
    src = tmp_path / "a.txt"
    src.write_text("a")
    with pytest.raises(GuestError, match="axlvmpool disk exited 1: axlvmpool disk: no free xHCI port"):
        g.usb_stick({"a.txt": src})
    assert fake.calls == []                  # nothing to map


def test_a_usb_stick_whose_map_fails_is_a_guest_error(disk_guest: tuple[Guest, FakeTransport, Path],
                                                      tmp_path: Path) -> None:
    g, fake, _log = disk_guest
    fake.answers["map -u"] = _run("map -u", status=1, stdout="map: failed\n")
    src = tmp_path / "a.txt"
    src.write_text("a")
    with pytest.raises(GuestError, match="`map -u` after attaching the USB stick"):
        g.usb_stick({"a.txt": src})


def test_a_usb_stick_image_that_cannot_be_made_is_a_guest_error(
        disk_guest: tuple[Guest, FakeTransport, Path], tmp_path: Path) -> None:
    g, _fake, log = disk_guest
    with pytest.raises(GuestError, match="mcopy .*nosuch"):
        g.usb_stick({"a.txt": tmp_path / "nosuch"})
    assert not log.exists()                  # nothing reached the pool


class _RestorePool:
    def __init__(self, log: Path) -> None:
        self.log = log

    def restore(self, _lease_id: str, _token: str) -> None:
        with self.log.open("a") as f:
            f.write("- restore -\n")


FWD_CLI = r"""#!/bin/bash
# `axlvmpool forward GUEST_PORT`: recorded; prints the host port (one more
# each call), or ($FWD_REFUSE) refuses as the pool does: exit 1, its reason.
printf '%s\n' "$*" >> "$FWD_LOG"
[[ "$1" == forward ]] || { echo "unexpected op $1" >&2; exit 2; }
[[ -n "${FWD_REFUSE:-}" ]] && { echo "axlvmpool forward: $FWD_REFUSE" >&2; exit 1; }
n=$(wc -l < "$FWD_LOG")
echo $((40000 + n))
"""


@pytest.fixture
def fwd_guest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Guest, Path]:
    cli = tmp_path / "axlvmpool-stub"
    cli.write_text(FWD_CLI)
    cli.chmod(0o755)
    log = tmp_path / "fwd.log"
    monkeypatch.setenv("AXL_POOL_CLI", str(cli))
    monkeypatch.setenv("FWD_LOG", str(log))
    g = Guest(sock=tmp_path / "unused.sock", tree=tmp_path, class_name="plain", arch="X64")
    g.attach(FakeTransport({}))
    g._lease = {"id": "L1", "env": {"AXL_POOL_RESTORE_TOKEN": "t"}}  # pyright: ignore[reportPrivateUsage]
    return g, log


def test_a_forward_is_the_pools_once_per_guest_state(fwd_guest: tuple[Guest, Path]) -> None:
    # `axlvmpool forward` picks the port under the pool's port locks and
    # drops the rule at release and restore.
    g, log = fwd_guest
    port = g.forward(22)
    assert port == 40001
    assert g.forward(22) == port                 # asked once per guest state
    assert log.read_text().splitlines() == ["forward 22"]
    g._pc = cast("Any", _RestorePool(log.with_suffix(".restore")))  # pyright: ignore[reportPrivateUsage]
    g.restore()                                  # the pool dropped it: ask again
    assert g.forward(22) == 40002
    assert log.read_text().splitlines() == ["forward 22", "forward 22"]
    # The release takes the lease's forwards with it (no pool connection
    # to hand back: the release's own bookkeeping alone).
    g._pc = None  # pyright: ignore[reportPrivateUsage]
    g.release()
    assert g._forwards == {}  # pyright: ignore[reportPrivateUsage]


def test_a_forward_the_pool_refuses_is_a_guest_error_naming_why(
        fwd_guest: tuple[Guest, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    g, _log = fwd_guest
    monkeypatch.setenv("FWD_REFUSE", "QEMU refused three host ports")
    with pytest.raises(GuestError, match="axlvmpool forward exited 1: axlvmpool forward: "
                                         "QEMU refused three host ports"):
        g.forward(22)


SHELL_CLI = r"""#!/bin/bash
# `axlvmpool firmware --arch A --shell`: the shipped Shell's path, or exit 4.
printf '%s\n' "$*" >> "$SHELL_LOG"
[[ -n "${SHELL_NONE:-}" ]] && { echo "axlvmpool firmware: no UEFI Shell shipped beside /fw/code.fd: /fw/Shell_X64.efi: missing" >&2; exit 4; }
echo "/fw/Shell_$3.efi"
"""


@pytest.fixture
def shell_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    cli = tmp_path / "axlvmpool-stub"
    cli.write_text(SHELL_CLI)
    cli.chmod(0o755)
    log = tmp_path / "shell.log"
    monkeypatch.setenv("AXL_POOL_CLI", str(cli))
    monkeypatch.setenv("SHELL_LOG", str(log))
    return log


def test_the_shipped_shell_is_the_pools_answer(shell_cli: Path) -> None:
    # The Shell a boot of the pool's firmware pick stages (beside it), from
    # the pool's own discovery -- no lease needed.
    assert shipped_shell("AARCH64") == Path("/fw/Shell_AARCH64.efi")
    assert shell_cli.read_text().splitlines() == ["firmware --arch AARCH64 --shell"]


def test_no_shipped_shell_is_a_guest_error_in_the_pools_words(
        shell_cli: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHELL_NONE", "1")
    with pytest.raises(GuestError, match="no UEFI Shell shipped beside /fw/code.fd: "
                                         "/fw/Shell_X64.efi: missing"):
        shipped_shell("X64")


def test_the_http_agent_stages_into_the_share(tmp_path: Path) -> None:
    env = {"AXL_POOL_AGENT": "127.0.0.1:1", "AXL_POOL_GUEST_DIR": "fs1:\\lease-x",
           "AXL_POOL_HOST_DIR": str(tmp_path), "AXL_POOL_SERIAL": str(tmp_path / "serial.log")}
    t = transport_for(env)
    t.put("sub/f.txt", b"data")
    assert (t.name, (tmp_path / "sub" / "f.txt").read_bytes()) == ("http-agent", b"data")


@pytest.mark.parametrize(("env", "message"), [
    ({"AXL_POOL_QGA_SOCKET": "/x/qga.sock"},
     "the lease offers only a qemu-ga channel (AXL_POOL_QGA_SOCKET), and axltest's QemuGa "
     "transport is not built yet (axltest/transport.py)"),
    ({}, "the lease names no channel to its guest (no AXL_POOL_AGENT)"),
])
def test_a_lease_with_no_usable_channel_is_refused_by_name(env: dict[str, str], message: str) -> None:
    with pytest.raises(GuestError) as e:
        transport_for(env)
    assert str(e.value) == message


def test_the_frameworks_own_tests_register_without_a_retry(pytester: pytest.Pytester) -> None:
    write(pytester, "test_self", """
        import pytest
        pytestmark = pytest.mark.module("harness")
        def test_a(): pass
    """)
    out = pytester.path / "o"
    inner(pytester, "--collect-only", "-q", "--axl-arch", "X64", "--axl-emit-ctest", str(out))
    # The last --axl-retry wins over the registration's own --axl-retry=1: a
    # selftest that passes only on a retry is a selftest that fails. Bundled:
    # the file is ONE CTest test, so it prints one result line, by its name.
    assert out.read_text().splitlines()[1:3] == [
        "add_test([==[pytest.test_self.py]==] ${AXL_PYTEST_CMD} [==[--axl-bundle]==] "
        "[==[--axl-retry=0]==] [==[test_self.py]==])",
        "set_tests_properties([==[pytest.test_self.py]==] PROPERTIES LABELS [==[pytest;selftest]==])",
    ]


def test_the_last_axl_retry_wins(pytester: pytest.Pytester) -> None:
    write(pytester, "test_f", RETRY_TEST)
    r = inner(pytester, "--axl-retry=1", "--axl-retry=0")
    assert r.ret == pytest.ExitCode.TESTS_FAILED


OBS_TEST = """
    import pytest
    pytestmark = [pytest.mark.module("tools"), pytest.mark.guest("plain")]
    def test_a(guest, axl_build):
        guest.stage(axl_build / "tools" / "grep.efi")
        assert guest.run("cd").status == 0
    def test_b(guest):
        assert guest.run("cd").status == 0
"""


@pytest.mark.parametrize(("args", "recorded"), [
    ((), True),                                  # the whole file: recorded
    (("-k", "test_a"), False),                  # a subset: never under the file's name
    (("test_obs.py::test_a",), False),           # one node: likewise
])
def test_observed_images_are_recorded_for_a_whole_file_only(
        pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, args: tuple[str, ...],
        recorded: bool) -> None:
    write(pytester, "test_obs", OBS_TEST)
    store = pytester.path / "store"
    monkeypatch.setenv("AXL_TEST_OBSERVED", str(store))
    r = inner(pytester, "--axl-bundle", "--axl-arch", "X64", *args)
    assert r.ret == pytest.ExitCode.OK
    rec = store / "pytest.test_obs.py@X64.txt"
    assert rec.exists() == recorded
    if recorded:
        assert rec.read_text().splitlines()[1:] == ["tools/grep.efi"]


def test_a_skip_beside_passes_is_not_a_whole_green_file(
        pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> None:
    write(pytester, "test_obs", OBS_TEST + """
    def test_c(guest):
        pytest.skip("not here")
""")
    store = pytester.path / "store"
    monkeypatch.setenv("AXL_TEST_OBSERVED", str(store))
    r = inner(pytester, "--axl-bundle", "--axl-arch", "X64")
    assert (r.ret, r.parseoutcomes()) == (pytest.ExitCode.OK, {"passed": 2, "skipped": 1})
    assert not (store / "pytest.test_obs.py@X64.txt").exists()


def test_a_maxfail_stop_records_nothing(pytester: pytest.Pytester,
                                        monkeypatch: pytest.MonkeyPatch) -> None:
    # test_a passes and stages, test_b fails, test_c never runs: a subset.
    write(pytester, "test_obs", OBS_TEST.replace(
        'def test_b(guest):\n        assert guest.run("cd").status == 0',
        'def test_b(guest):\n        assert False\n    def test_c(guest):\n        pass'))
    store = pytester.path / "store"
    monkeypatch.setenv("AXL_TEST_OBSERVED", str(store))
    r = inner(pytester, "--axl-bundle", "--axl-arch", "X64", "-x")
    assert r.parseoutcomes() == {"passed": 1, "failed": 1}
    assert not (store / "pytest.test_obs.py@X64.txt").exists()


def test_a_term_mid_bundle_records_nothing(pytester: pytest.Pytester) -> None:
    write(pytester, "test_obs", OBS_TEST + """
    def test_c(guest):
        from pathlib import Path
        import time
        Path(__file__).with_name("c-started").write_text("1")
        time.sleep(60)
""")
    store = pytester.path / "store"
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path), "AXL_TEST_OBSERVED": str(store)}
    proc = subprocess.Popen([sys.executable, "-m", "pytest", *PLUGIN, "-q", "--axl-bundle",
                             "--axl-arch=X64"], cwd=pytester.path, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    deadline = time.monotonic() + 60
    while not (pytester.path / "c-started").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    proc.send_signal(signal.SIGTERM)
    out, _ = proc.communicate(timeout=30)
    assert proc.returncode == 2, out.decode()
    assert not (store / "pytest.test_obs.py@X64.txt").exists(), out.decode()
    assert not (store / "pytest").exists(), out.decode()     # nor any node's


@pytest.mark.parametrize("first", [
    """
@pytest.mark.xfail(reason="ran on the guest, then failed as expected")
def test_a(guest):
    guest.run("cd")
    assert False
""",
    """
@pytest.fixture
def after(guest):
    yield
    raise RuntimeError("a teardown error in a fixture set up after guest")
def test_a(guest, after):
    guest.run("cd")
""",
], ids=["xfail", "teardown-error"])
def test_anything_but_a_clean_pass_restores_the_bundle_guest(pytester: pytest.Pytester,
                                                             first: str) -> None:
    head = ('import pytest\n'
            'pytestmark = [pytest.mark.module("tools"), pytest.mark.guest("plain")]\n')
    tail = 'def test_b(guest):\n    assert guest.timing.restores == 1\n'
    (pytester.path / "test_dirty.py").write_text(head + first + tail)
    r = inner(pytester, "--axl-bundle", "-rA")
    assert "PASSED test_dirty.py::test_b" in r.stdout.lines, r.stdout.str()


def test_one_lease_failing_to_release_does_not_hold_the_others() -> None:
    from axltest.plugin import Leases

    class G:
        def __init__(self, boom: bool) -> None:
            self.boom, self.released = boom, False
            self.timing = LeaseTiming()
            self.staged: set[tuple[str, str]] = set()

        def observed(self) -> set[tuple[str, str]]:
            return set(self.staged)

        def release(self) -> None:
            self.released = True
            if self.boom:
                raise OSError("close failed")

    class Cfg:
        def __init__(self) -> None:
            from axltest.plugin import RUN_KEY, RunState
            self.stash = pytest.Stash()
            self.stash[RUN_KEY] = RunState(arch="X64", logdir=None)

    leases = Leases.__new__(Leases)
    a, b = G(True), G(False)
    leases.config = cast("pytest.Config", Cfg())
    leases.node = cast("Node", type("N", (), {"path": Path("x.py")})())
    leases.target = "pytest.x.py"
    leases.by_class = cast("dict[str, Guest]", {"a": a, "b": b})
    with pytest.raises(OSError):
        leases.release_all()
    assert (a.released, b.released) == (True, True)


def test_the_hosted_signal_does_not_excuse_a_pool_that_refused(
        pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> None:
    write(pytester, "test_n", GUEST_TEST)
    monkeypatch.setenv("AXL_PYTEST_HOSTED_RUNNER", "1")
    sock = Path(tempfile.mkdtemp(prefix="axlfp.")) / "p.sock"
    pool = FakePool(sock, {"ok": False, "error": "no-agent", "detail": "no agent for X64"})
    try:
        rec = inline(pytester, *PLUGIN, f"--axl-pool={sock}", "--axl-arch", "X64")
    finally:
        pool.close()
    assert rec.ret == pytest.ExitCode.TESTS_FAILED


# ---------------------------------------------------------------------------
# The lease reply's class fields (docs/AXL-Test-Phase2-Design.md §4.5.3):
# class_args, agent_latency and reset come from the reply when the service
# sends them -- a class only it defines has none in classes.toml -- and from
# the tree's classes.toml, as before, when it does not.
# ---------------------------------------------------------------------------

def _granted(**fields: object) -> dict[str, object]:
    """A lease reply granting lease-1, with @fields on the lease."""
    return {"ok": True, "lease": {"id": "lease-1", "token": "t", "guest": "g1",
                                  "env": {"AXL_POOL_LEASE": "lease-1"}, **fields}}


def _lease_from(reply: dict[str, object], tree: Path, class_name: str) -> Guest:
    """A Guest leased from a fake pool answering @reply, on a stand-in channel."""
    sock = Path(tempfile.mkdtemp(prefix="axlfp.")) / "p.sock"   # short: sun_path holds 107
    pool = FakePool(sock, reply)
    try:
        g = Guest(sock=sock, tree=tree, class_name=class_name, arch="X64",
                  transport_factory=lambda _env: FakeTransport({}))
        g.lease()
    finally:
        pool.close()
    return g


@pytest.mark.parametrize(("fields", "args", "latency", "used"), [
    # A class only the service defines (no classes.toml here at all).
    ({"class_args": ["--mem", "768M"], "agent_latency": "firmware", "reset": "snapshot"},
     "--mem\n768M", "firmware", False),
    # [] is a class with NO options: set and empty, which run-qemu.sh reads
    # as such -- not absent.
    ({"class_args": [], "agent_latency": "window", "reset": "snapshot"}, "", "window", False),
    # Any reset but a snapshot restore starts the guest-used mark SET.
    ({"class_args": [], "agent_latency": "window", "reset": "reuse"}, "", "window", True),
    ({"class_args": [], "agent_latency": "window", "reset": "reset"}, "", "window", True),
])
def test_the_lease_replys_class_fields_are_used_when_present(
        tmp_path: Path, fields: dict[str, object], args: str, latency: str, used: bool) -> None:
    g = _lease_from(_granted(**fields), tmp_path, "vmonly")
    try:
        assert (g.env.get("AXL_POOL_CLASS_ARGS"), g.env.get("AXL_POOL_AGENT_LATENCY"), g.used) == \
            (args, latency, used)
    finally:
        g.release()


def test_absent_class_fields_come_from_classes_toml_as_before() -> None:
    g = _lease_from(_granted(), TREE, "plain")
    try:
        want_env, want_reset, why = class_env(TREE, "plain", "X64")
        assert why is None
        assert ({k: g.env.get(k) for k in want_env}, g.used) == (want_env, want_reset != "snapshot")
    finally:
        g.release()


def test_a_reply_with_only_some_fields_takes_the_rest_from_classes_toml() -> None:
    g = _lease_from(_granted(agent_latency="always"), TREE, "plain")
    try:
        want_env, _reset, _why = class_env(TREE, "plain", "X64")
        assert (g.env.get("AXL_POOL_CLASS_ARGS"), g.env.get("AXL_POOL_AGENT_LATENCY")) == \
            (want_env["AXL_POOL_CLASS_ARGS"], "always")
    finally:
        g.release()


def test_a_reply_with_only_a_reset_uses_it_over_classes_toml() -> None:
    _env, toml_reset, _why = class_env(TREE, "plain", "X64")
    assert toml_reset == "snapshot"           # the premise: classes.toml alone leaves the mark clear
    g = _lease_from(_granted(reset="reuse"), TREE, "plain")
    try:
        assert g.used is True
    finally:
        g.release()


@pytest.mark.parametrize(("fields", "missing"), [
    ({"class_args": []}, "agent_latency or reset"),
    ({"class_args": [], "reset": "snapshot"}, "agent_latency"),
    ({}, "class_args, agent_latency or reset"),
])
def test_why_names_the_fields_the_reply_lacks_and_the_file_that_failed(
        tmp_path: Path, fields: dict[str, object], missing: str) -> None:
    _env, _reset, why = class_env_for(fields, tmp_path, "vmonly", "X64")
    assert why == (f"the lease reply has no {missing}, and the classes file could not be read: "
                   f"[Errno 2] No such file or directory: '{tmp_path / 'test/pool/classes.toml'}'")


@pytest.mark.parametrize(("fields", "why"), [
    ({"class_args": "--mem 768M"}, "the lease's class_args is not a list of strings: '--mem 768M'"),
    ({"class_args": ["--mem", 768]}, "the lease's class_args is not a list of strings: ['--mem', 768]"),
    ({"agent_latency": 1}, "the lease's agent_latency is not a string: 1"),
    ({"reset": None}, "the lease's reset is not a string: None"),
])
def test_a_class_field_of_the_wrong_type_is_a_bad_reply_never_a_fallback(
        tmp_path: Path, fields: dict[str, object], why: str) -> None:
    sock_dir = Path(tempfile.mkdtemp(prefix="axlfp."))
    sock = sock_dir / "p.sock"
    pool = FakePool(sock, _granted(**fields))
    g = Guest(sock=sock, tree=tmp_path, class_name="vmonly", arch="X64",
              transport_factory=lambda _env: FakeTransport({}))
    try:
        with pytest.raises(PoolMiss) as e:
            g.lease()
    finally:
        pool.close()
    assert (str(e.value), g.leased) == (
        f"the pool on {sock} sent a malformed lease: bad-reply: {why}", False)


# ---------------------------------------------------------------------------
# Per-node observed records (docs/AXL-Test-Phase2-Design.md §4.1.3): a node
# is credited with everything its LEASE had staged when it ended -- re-stages
# the Guest skipped and earlier nodes' stages on a bundled lease included --
# and recorded from its own green run, whatever else the session selected.
# Over a fake pool and a stand-in transport: no guest.
# ---------------------------------------------------------------------------

class ManyPool:
    """A pool service that grants a lease on every connection (hello, lease,
    release), as many connections as come."""

    def __init__(self, path: Path, code: str | list[str] | None = None, *,
                 agents: dict[str, dict[str, str]] | None = None,
                 fields: dict[str, object] | None = None, env: dict[str, str] | None = None,
                 class_keys: dict[str, str] | None = None) -> None:
        self.path = path
        # class-keys' answer (None: the op is unknown -- a service older
        # than it).
        self.class_keys = class_keys
        # The hello's agents (None: no such field), the lease's own fields
        # (class_args, ...) and extra lease environment (AXL_POOL_HOST_DIR).
        self.agents = agents
        self.fields = fields or {}
        self.env = env or {}
        # The hello's code identity (None: no such field); a list is one per
        # connection, in turn -- a service restarted with other code mid-run.
        self.codes = list(code) if isinstance(code, list) else None
        self.code = code if isinstance(code, str) else None
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(str(path))
        self.srv.listen(8)
        self.leases = 0
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        with conn:
            f = conn.makefile("rwb")
            for raw in f:
                req = cast("dict[str, object]", json.loads(raw))
                if req.get("op") == "hello":
                    reply: dict[str, object] = {"ok": True, "instance": "fake", "agents": {}}
                    code = self.codes.pop(0) if self.codes else self.code
                    if code is not None:
                        reply["code"] = code
                    if self.agents is not None:
                        reply["agents"] = self.agents
                elif req.get("op") == "class-keys":
                    reply = ({"ok": True, "keys": self.class_keys} if self.class_keys is not None
                             else {"ok": False, "error": "unknown-op", "detail": "no op 'class-keys'"})
                elif req.get("op") == "lease":
                    self.leases += 1
                    reply = _granted(**self.fields)
                    lease = cast("dict[str, dict[str, str]]", reply["lease"])
                    lease["env"].update(self.env)
                else:
                    reply = {"ok": True, "outcome": "returned"}
                f.write(json.dumps({**reply, "id": req["id"]}).encode() + b"\n")
                f.flush()

    def close(self) -> None:
        self.srv.close()


NODE_TEST = """
    import pytest
    pytestmark = [pytest.mark.module("tools"), pytest.mark.guest("plain")]
    def test_a(guest, axl_build):
        guest.stage(axl_build / "tools" / "grep.efi")
    def test_b(guest):
        pass                      # stages nothing itself
    def test_c(guest, axl_build):
        guest.stage(axl_build / "tools" / "cat.efi")
        assert False, "after staging"
    def test_d(guest):
        pytest.skip("not here")
"""


@pytest.fixture
def fake_pool(monkeypatch: pytest.MonkeyPatch) -> Generator[Path]:
    """A ManyPool's socket, every lease's channel a stand-in transport."""
    import axltest.plugin
    def stand_in(_env: dict[str, str]) -> FakeTransport:
        return FakeTransport({})
    monkeypatch.setattr(axltest.plugin, "TRANSPORT_FACTORY", stand_in)
    sock = Path(tempfile.mkdtemp(prefix="axlfp.")) / "p.sock"   # short: sun_path holds 107
    pool = ManyPool(sock)
    try:
        yield sock
    finally:
        pool.close()


def _node_record(store: Path, node: str) -> list[str] | None:
    """The images a node's record names (None: no record)."""
    rec = store / "pytest" / f"pytest.{node}@X64.txt"
    return rec.read_text().splitlines()[1:] if rec.exists() else None


def _records(store: Path) -> dict[str, list[str] | None]:
    return {n: _node_record(store, f"test_n.py::{n}") for n in ("test_a", "test_b", "test_c", "test_d")}


def test_a_bundled_node_is_credited_with_its_leases_images(
        pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, fake_pool: Path) -> None:
    write(pytester, "test_n", NODE_TEST)
    store = pytester.path / "store"
    monkeypatch.setenv("AXL_TEST_OBSERVED", str(store))
    r = inner(pytester, "--axl-bundle", "--axl-arch=X64", f"--axl-pool={fake_pool}")
    assert r.parseoutcomes() == {"passed": 2, "failed": 1, "skipped": 1}
    # test_b staged nothing, on a lease test_a had staged grep.efi on: credited
    # (over-crediting is the safe direction). The failed and the skipped node
    # record nothing.
    assert _records(store) == {"test_a": ["tools/grep.efi"], "test_b": ["tools/grep.efi"],
                               "test_c": None, "test_d": None}
    # The header is the file's sha, as a script's record is: an edit to the
    # file makes every node unknown again.
    head = (store / "pytest" / "pytest.test_n.py::test_a@X64.txt").read_text().splitlines()[0]
    assert head == f"# script {hashlib.sha256((pytester.path / 'test_n.py').read_bytes()).hexdigest()}"
    assert not (store / "pytest.test_n.py@X64.txt").exists()     # the file failed: no file record


def test_a_lone_green_node_records_and_a_fresh_lease_credits_only_its_own(
        pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, fake_pool: Path) -> None:
    write(pytester, "test_n", NODE_TEST)
    store = pytester.path / "store"
    monkeypatch.setenv("AXL_TEST_OBSERVED", str(store))
    r = inner(pytester, "--axl-arch=X64", f"--axl-pool={fake_pool}", "-k", "test_a or test_b")
    assert r.ret == pytest.ExitCode.OK
    # Per-test leases: test_b's own lease staged nothing, so it stages none.
    assert _records(store) == {"test_a": ["tools/grep.efi"], "test_b": [], "test_c": None,
                               "test_d": None}
    assert not (store / "pytest.test_n.py@X64.txt").exists()     # a subset: no file record


def test_a_node_named_alone_records(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch,
                                    fake_pool: Path) -> None:
    write(pytester, "test_n", NODE_TEST)
    store = pytester.path / "store"
    monkeypatch.setenv("AXL_TEST_OBSERVED", str(store))
    r = inner(pytester, "--axl-arch=X64", f"--axl-pool={fake_pool}", "test_n.py::test_a")
    assert r.ret == pytest.ExitCode.OK
    assert _records(store)["test_a"] == ["tools/grep.efi"]


def test_a_host_only_node_takes_no_record(pytester: pytest.Pytester,
                                          monkeypatch: pytest.MonkeyPatch) -> None:
    # It took no lease, so nothing observed what it read: unknown, never "none"
    # (a host test may read an image straight from the build tree).
    write(pytester, "test_h", """
        import pytest
        pytestmark = pytest.mark.module("tools")
        def test_host(): pass
    """)
    store = pytester.path / "store"
    monkeypatch.setenv("AXL_TEST_OBSERVED", str(store))
    assert inner(pytester, "--axl-arch=X64").ret == pytest.ExitCode.OK
    assert _node_record(store, "test_h.py::test_host") is None


def test_what_a_subprocess_stages_on_the_lease_is_credited(
        pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, fake_pool: Path) -> None:
    # run-qemu.sh or `axlvmpool exec` run on the lease (guest.env) stage through
    # axl_observe_staged, which appends to AXL_STAGE_OBSERVE: the node is
    # credited with those too -- and an UNOBSERVABLE one leaves it unknown.
    write(pytester, "test_s", """
        import hashlib
        from pathlib import Path
        import pytest
        pytestmark = [pytest.mark.module("tools"), pytest.mark.guest("plain")]
        def test_sub(guest, axl_build):
            img = axl_build / "tools" / "cat.efi"
            with Path(guest.env["AXL_STAGE_OBSERVE"]).open("a") as f:
                f.write(f"{hashlib.sha256(img.read_bytes()).hexdigest()}  cat.efi\\n")
        def test_blind(guest):
            with Path(guest.env["AXL_STAGE_OBSERVE"]).open("a") as f:
                f.write("UNOBSERVABLE big-dir\\n")
    """)
    store = pytester.path / "store"
    monkeypatch.setenv("AXL_TEST_OBSERVED", str(store))
    r = inner(pytester, "--axl-arch=X64", f"--axl-pool={fake_pool}")
    assert r.ret == pytest.ExitCode.OK
    assert (_node_record(store, "test_s.py::test_sub"), _node_record(store, "test_s.py::test_blind")) \
        == (["tools/cat.efi"], None)


@pytest.mark.parametrize("other", ["x.efi", "data.json5"])
def test_a_staged_file_the_tree_holds_no_image_of_leaves_the_node_unknown(
        pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, fake_pool: Path,
        other: str) -> None:
    # An .efi whose bytes no registry image has (rebuilt mid-run, from another
    # tree), or a data file (a tree fixture: no record could name it, so an
    # edit to it would select nothing): a record of the images alone would
    # be a subset.
    write(pytester, "test_x", f"""
        import pytest
        pytestmark = [pytest.mark.module("tools"), pytest.mark.guest("plain")]
        def test_x(guest, axl_build, tmp_path):
            guest.stage(axl_build / "tools" / "grep.efi")
            (tmp_path / "{other}").write_bytes(b"not an image of the tree")
            guest.stage(tmp_path / "{other}")
    """)
    store = pytester.path / "store"
    monkeypatch.setenv("AXL_TEST_OBSERVED", str(store))
    assert inner(pytester, "--axl-arch=X64", f"--axl-pool={fake_pool}").ret == pytest.ExitCode.OK
    assert _node_record(store, "test_x.py::test_x") is None


# ---------------------------------------------------------------------------
# tools/test_tools.py stages only the tool each case runs (S8): so each node's
# record names that tool alone, and one tool's change selects just its cases
# (scripts/affected-tests.py) instead of the whole file. The REAL file, every
# line answered as its row pins it, over the fake pool -- no guest.
# ---------------------------------------------------------------------------

TOOLS_FILE = PY_DIR / "tools" / "test_tools.py"


def tools_file_elsewhere() -> str:
    """tools/test_tools.py as a file OUTSIDE this tree runs it (a pytester
    root): there its directory is no module, so it states its own -- in the
    tree the directory is the module and the marker is refused."""
    text = TOOLS_FILE.read_text()
    assert text.count("pytestmark = [") == 1, "tools/test_tools.py's pytestmark changed shape"
    return text.replace("pytestmark = [", 'pytestmark = [pytest.mark.module("tools"), ', 1)


def _tools_cases() -> list[Case]:
    import importlib.util
    spec = importlib.util.spec_from_file_location("axl_harness_tools_table", TOOLS_FILE)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return cast("list[Case]", getattr(mod, "CASES"))


@pytest.fixture
def tools_pool(monkeypatch: pytest.MonkeyPatch, fake_pool: Path) -> tuple[Path, list[FakeTransport]]:
    """The fake pool, each lease's channel answering every row of the real
    table exactly as the row pins it; the channels, in lease order."""
    import axltest.plugin
    answers = {c.cmd: _run(c.cmd, c.rc or 0,
                           c.stdout if c.stdout is not None else "".join(f"{ln}\n" for ln in c.lines),
                           c.stderr or "")
               for c in _tools_cases()}
    made: list[FakeTransport] = []
    def answering(_env: dict[str, str]) -> FakeTransport:
        made.append(FakeTransport(answers))
        return made[-1]
    monkeypatch.setattr(axltest.plugin, "TRANSPORT_FACTORY", answering)
    monkeypatch.setenv("AXL_PYTEST_PREBUILT", "1")      # the tree is built; build nothing
    return fake_pool, made


def test_each_tools_case_records_only_the_tool_it_runs(
        pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
        tools_pool: tuple[Path, list[FakeTransport]]) -> None:
    sock, leases = tools_pool
    cases = _tools_cases()
    (pytester.path / "tools").mkdir()
    (pytester.path / "tools" / "test_tools.py").write_text(tools_file_elsewhere())
    store = pytester.path / "store"
    monkeypatch.setenv("AXL_TEST_OBSERVED", str(store))
    r = inner(pytester, "--axl-arch=X64", f"--axl-pool={sock}", "tools/test_tools.py")
    assert (r.ret, r.parseoutcomes()) == (pytest.ExitCode.OK, {"passed": len(cases)})
    assert len(leases) == len(cases)                    # one lease per case
    node = {c.name: f"tools/test_tools.py::test_tool[{c.name}]" for c in cases}
    by_name = {c.name: c for c in cases}
    want = {c.name: sorted({f"tools/{tool_of(c)}.efi"}
                           | {f"tools/{tool_of(by_name[q])}.efi" for q in c.requires})
            for c in cases}
    assert {c.name: _node_record(store, node[c.name].replace("/", ".")) for c in cases} == want
    # ...so the selector (axltest.runner.select.affected, scripts/affected-tests.py's
    # code), over those records, takes a change to grep.efi to grep's cases
    # alone -- not the file, not its bundle.
    root = tmp_path / "root"
    (root / "test/tools").mkdir(parents=True)
    # The file the records were made from: its sha is in each record.
    (root / "test/tools/test_tools.py").write_text(tools_file_elsewhere())
    listed = {"pytest.tools/test_tools.py": ["integration", "pytest", "bundle", "guest:plain"],
              **{f"pytest.{n}": ["pytest", "case", "guest:plain"] for n in node.values()}}
    picked = select_pytest(root, set(), "X64", store, listed, {"tools/grep.efi"}, set(), set(), "")
    assert sorted(n for n, _why in picked) == sorted(
        f"pytest.{node[c.name]}" for c in cases if tool_of(c) == "grep")


def test_bundled_tools_cases_share_one_lease_and_send_each_tool_once(
        pytester: pytest.Pytester, tools_pool: tuple[Path, list[FakeTransport]]) -> None:
    sock, leases = tools_pool
    cases = _tools_cases()
    (pytester.path / "test_tools.py").write_text(tools_file_elsewhere())
    r = inner(pytester, "--axl-bundle", "--axl-arch=X64", f"--axl-pool={sock}", "test_tools.py")
    assert (r.ret, r.parseoutcomes()) == (pytest.ExitCode.OK, {"passed": len(cases)})
    assert len(leases) == 1
    # Each case stages its tool; one already in the share is not sent again.
    sent = [c for c in leases[0].calls if c.startswith("put ") and c.endswith(".efi")]
    assert sorted(sent) == sorted({f"put {tool_of(c)}.efi" for c in cases})


# ---------------------------------------------------------------------------
# The code-id pin (docs/AXL-Test-Phase2-Design.md §4.4, S10). The decision's
# code is the registration's (AXL_POOL_CODE_ID) when it set one, else the
# first lease's; every lease is held to it. A mismatch -- or no code at all --
# does NOT fail the test (Q1: a pool restart mid-run must not turn tests
# red): the verdict stands, the node is never cached, and its log says so.
# ---------------------------------------------------------------------------

CODE_TEST = """
    import pytest
    pytestmark = [pytest.mark.module("tools"), pytest.mark.guest("plain")]
    def test_a(guest): pass
"""


@pytest.mark.parametrize(("registered", "served", "line"), [
    ("c0de0123456789ab", "c0de0123456789ab", None),
    ("c0de0123456789ab", "beef0123456789ab",
     "axltest: the pool's code changed during this run (c0de01234567 -> beef01234567): "
     "the verdict stands, not cached"),
    (None, None, "axltest: no pool code identity to pin this run to: the verdict stands, not cached"),
    ("", "c0de0123456789ab", "axltest: no pool code identity to pin this run to: the verdict stands, not cached"),
    (None, "c0de0123456789ab", None),
], ids=["same", "changed", "none-reported", "registration-had-none", "bare-pytest-first-lease"])
def test_each_lease_is_held_to_the_runs_pool_code(
        pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch,
        registered: str | None, served: str | None, line: str | None) -> None:
    import axltest.plugin
    from axltest.plugin import RUN_KEY
    def stand_in(_env: dict[str, str]) -> FakeTransport:
        return FakeTransport({})
    monkeypatch.setattr(axltest.plugin, "TRANSPORT_FACTORY", stand_in)
    if registered is None:
        monkeypatch.delenv("AXL_POOL_CODE_ID", raising=False)
    else:
        monkeypatch.setenv("AXL_POOL_CODE_ID", registered)
    sock = Path(tempfile.mkdtemp(prefix="axlcd.")) / "p.sock"
    pool = ManyPool(sock, served)
    try:
        write(pytester, "test_c", CODE_TEST)
        logs = pytester.path / "logs"
        rec = inline(pytester, *PLUGIN, "--axl-arch=X64", f"--axl-pool={sock}", f"--axl-logdir={logs}")
    finally:
        pool.close()
    assert rec.ret == pytest.ExitCode.OK               # the verdict stands, whatever the code
    log = (logs / "pytest.test_c.py::test_a.log").read_text().splitlines()
    said = [x for x in log if x.startswith("axltest: ") and "code" in x]
    config = cast("pytest.Session", rec.getcall("pytest_sessionfinish").session).config
    uncached = config.stash[RUN_KEY].uncached
    if line is None:
        assert (said, uncached) == ([], {})
    else:
        assert (said, uncached) == ([line], {"test_c.py::test_a": line})


def test_a_pool_restarted_mid_run_is_caught_on_the_lease_after(
        pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> None:
    # A bare pytest (no registration's code): the first lease pins the run, and
    # the second -- from a service restarted with other code -- is held to it.
    # Said once, on that lease's log; only its test is uncached.
    import axltest.plugin
    from axltest.plugin import RUN_KEY
    def stand_in(_env: dict[str, str]) -> FakeTransport:
        return FakeTransport({})
    monkeypatch.setattr(axltest.plugin, "TRANSPORT_FACTORY", stand_in)
    monkeypatch.delenv("AXL_POOL_CODE_ID", raising=False)
    sock = Path(tempfile.mkdtemp(prefix="axlcd.")) / "p.sock"
    pool = ManyPool(sock, ["aaaa0123456789ab", "bbbb0123456789ab"])
    try:
        write(pytester, "test_c", CODE_TEST + "    def test_b(guest): pass\n")
        logs = pytester.path / "logs"
        rec = inline(pytester, *PLUGIN, "--axl-arch=X64", f"--axl-pool={sock}", f"--axl-logdir={logs}")
    finally:
        pool.close()
    assert rec.ret == pytest.ExitCode.OK
    def said(test: str) -> list[str]:
        return [x for x in (logs / f"pytest.test_c.py::{test}.log").read_text().splitlines()
                if x.startswith("axltest: ") and "code" in x]
    line = ("axltest: the pool's code changed during this run (aaaa01234567 -> bbbb01234567): "
            "the verdict stands, not cached")
    config = cast("pytest.Session", rec.getcall("pytest_sessionfinish").session).config
    assert (said("test_a"), said("test_b"), config.stash[RUN_KEY].uncached) \
        == ([], [line], {"test_c.py::test_b": line})


# ---------------------------------------------------------------------------
# THE SKIP CACHE (axltest.cache; docs/AXL-Test-Phase2-Design.md §4.3). Never
# a false hit: for each key component, a green run then a CACHED one, then a
# change to that component alone makes the test RUN (§4.3.6) -- and
# scripts/sabotage.sh drops each component from cache.py in turn, which must
# fail its test here. Committed only after a green run; deleted on any other
# outcome; no key when an input cannot be computed.
# ---------------------------------------------------------------------------

RESULT_WORD = re.compile(r"^  (pytest\.\S+) (PASS|FAIL|SKIP|UNJUDGED|CACHED) ")

CACHE_HOST = """
    import os, subprocess, sys
    from pathlib import Path
    import pytest
    import axltest
    import helper_k
    pytestmark = pytest.mark.module("tools")
    HERE = Path(__file__).parent
    def test_h():
        assert helper_k.VALUE == 1
        v = (HERE / "data_k.txt").read_text().strip()
        try:
            (HERE / "sub" / "absent_k.txt").read_text()
        except FileNotFoundError:
            pass
        subprocess.run([sys.executable, str(HERE / "tool_k.py")], check=True)
        if v == "fail":
            assert False, "asked to fail"
        if v == "skip":
            pytest.skip("asked to skip")
        if v == "xfail":
            pytest.xfail("asked to xfail")
        if v == "unjudged":
            axltest.unjudged("asked")
        if v == "interrupt":
            raise KeyboardInterrupt
        if v == "A":
            (HERE / "data_k.txt").write_text("B")        # read A, left B
        if v == "vanish":
            (HERE / "data_k.txt").unlink()
    def test_i():
        pass
"""


@dataclass
class CacheRig:
    """An inner tree whose test exercises every host-side key component."""

    pytester: pytest.Pytester
    monkeypatch: pytest.MonkeyPatch
    logs: Path

    def run(self, *args: str) -> dict[str, str]:
        """An inner run: each CTest test's result word."""
        r = inner(self.pytester, "--axl-arch=X64", f"--axl-logdir={self.logs}", *args)
        return {m.group(1): m.group(2) for ln in r.outlines if (m := RESULT_WORD.match(ln))}

    def file(self, name: str) -> Path:
        return self.pytester.path / name


@pytest.fixture(autouse=True)
def no_outer_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """An inner session never inherits the outer run's cache (CTest sets it
    for this file's own run): each test here turns it on when it means to."""
    monkeypatch.delenv("AXL_PYTEST_CACHE", raising=False)
    monkeypatch.delenv("AXL_PYTEST_LOGDIR", raising=False)
    for v in ("AXL_POOL_CLI", "AXL_IT_POOL_AGENT", "AXL_SHELL_LAUNCHER", "AXL_POOL_CODE_ID"):
        monkeypatch.delenv(v, raising=False)


@pytest.fixture
def rig(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> CacheRig:
    import axltest.cache
    write(pytester, "test_k", CACHE_HOST)
    (pytester.path / "helper_k.py").write_text("VALUE = 1\n")
    (pytester.path / "data_k.txt").write_text("pass\n")
    (pytester.path / "tool_k.py").write_text("pass\n")
    (pytester.path / "pytest.ini").write_text("[pytest]\n")
    (pytester.path / "conftest.py").write_text("# the inner root's conftest\n")
    (pytester.path / "sub").mkdir()       # never listed: only absent_k.txt's absence keys it
    fw = tmp_path / "framework"
    fw.mkdir()
    (fw / "f.py").write_text("x = 1\n")
    data = tmp_path / "classes.toml"
    data.write_text("# data\n")
    harness = tmp_path / "h.sh"
    harness.write_text("# harness\n")
    monkeypatch.setattr(axltest.cache, "ROOTS", (TREE, pytester.path))
    monkeypatch.setattr(axltest.cache, "FRAMEWORK_DIR", fw)
    monkeypatch.setattr(axltest.cache, "DATA_FILES", (data,))
    monkeypatch.setattr(axltest.cache, "harness_files", lambda: [harness])
    monkeypatch.setenv("AXL_PYTEST_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("AXL_TEST_OBSERVED", str(tmp_path / "store"))
    return CacheRig(pytester, monkeypatch, tmp_path / "logs")


H = "pytest.test_k.py::test_h"
HN = H.removeprefix("pytest.")
I = "pytest.test_k.py::test_i"


def _append(p: Path, text: str = "# changed\n") -> None:
    p.write_text(p.read_text() + text)


def _change_version(r: CacheRig) -> None:
    import axltest.cache
    r.monkeypatch.setattr(axltest.cache, "VERSION", 2)


def _change_env(r: CacheRig) -> None:
    import axltest.cache
    r.monkeypatch.setattr(axltest.cache.platform, "python_version", lambda: "0.0.0")


def _change_harness(r: CacheRig) -> None:
    import axltest.cache
    _append(axltest.cache.harness_files()[0])


def _change_data(r: CacheRig) -> None:
    import axltest.cache
    _append(axltest.cache.DATA_FILES[0])


def _change_framework(r: CacheRig) -> None:
    import axltest.cache
    _append(axltest.cache.FRAMEWORK_DIR / "f.py")


HOST_COMPONENTS: dict[str, Callable[[CacheRig], object]] = {
    "version": _change_version,
    "file": lambda r: _append(r.file("test_k.py")),
    "conftest": lambda r: _append(r.file("conftest.py")),
    "ini": lambda r: _append(r.file("pytest.ini")),
    "framework": _change_framework,
    "import": lambda r: _append(r.file("helper_k.py")),
    "data": _change_data,
    "env": _change_env,
    "allow": lambda r: r.monkeypatch.setenv("AXL_SHELL_LAUNCHER", "0"),
    "opened": lambda r: r.file("data_k.txt").write_text("pass\n\n"),
    "absent": lambda r: r.file("sub/absent_k.txt").write_text("now here\n"),
    "spawned": lambda r: _append(r.file("tool_k.py")),
    "harness": _change_harness,
}


@pytest.mark.parametrize("component", list(HOST_COMPONENTS))
def test_each_host_key_component_moves_the_key(rig: CacheRig, component: str) -> None:
    assert rig.run(HN) == {H: "PASS"}
    assert rig.run(HN) == {H: "CACHED"}
    HOST_COMPONENTS[component](rig)
    assert rig.run(HN) == {H: "PASS"}, f"a change to {component} alone was a CACHED hit"
    assert rig.run(HN) == {H: "CACHED"}


def test_the_cached_line_names_the_green_runs_evidence(rig: CacheRig, tmp_path: Path) -> None:
    rig.run()
    r = inner(rig.pytester, "--axl-arch=X64", f"--axl-logdir={rig.logs}")
    ev = tmp_path / "cache" / "pytest" / "pytest.test_k.py::test_h@X64@host.log"
    assert r.ret == pytest.ExitCode.OK              # every test cached: green, not pytest's 5
    assert [ln for ln in r.outlines if RESULT_WORD.match(ln)] == [
        f"  {H} CACHED 0s (inputs identical to its last green run: {ev})",
        f"  {I} CACHED 0s (inputs identical to its last green run: "
        f"{ev.with_name('pytest.test_k.py::test_i@X64@host.log')})"]
    assert ev.read_text().splitlines()[-1] == f"  {H} PASS 0s"
    assert (rig.logs / "_cached.txt").read_text() == f"{H}\n{I}\n"


def test_a_bundle_is_one_key_and_a_partial_bundle_is_another(rig: CacheRig) -> None:
    b = "pytest.test_k.py"
    assert rig.run("--axl-bundle") == {b: "PASS"}
    assert rig.run("--axl-bundle") == {b: "CACHED"}
    assert rig.run("--axl-bundle", "-k", "test_h") == {b: "PASS"}     # the nodes component
    assert rig.run(HN) == {H: "PASS"}                  # a test is not its bundle


def test_another_arch_is_another_key(rig: CacheRig) -> None:
    rig.run(HN)
    assert rig.run(HN) == {H: "CACHED"}
    r = inner(rig.pytester, "--axl-arch=AARCH64", HN)
    assert [ln.split()[1] for ln in r.outlines if RESULT_WORD.match(ln)] == ["PASS"]


@pytest.mark.parametrize("outcome", ["fail", "skip", "xfail", "unjudged"])
def test_any_outcome_but_green_deletes_the_key(rig: CacheRig, outcome: str) -> None:
    assert rig.run(HN) == {H: "PASS"}
    rig.file("data_k.txt").write_text(f"{outcome}\n")
    rig.run(HN)
    rig.file("data_k.txt").write_text("pass\n")       # the green run's inputs again
    assert rig.run(HN) == {H: "PASS"}, f"a {outcome} left the earlier green key standing"


def test_an_interrupted_run_deletes_the_key(rig: CacheRig) -> None:
    # In a subprocess: an in-process inner run's KeyboardInterrupt would stop
    # THIS session too. There the inner tree is outside the checkout, so the
    # data file is no key component: the interrupted run is made to run by an
    # allowlisted variable, and then the deletion alone stops the next hit.
    rig.monkeypatch.setenv("PYTHONPATH", os.pathsep.join(sys.path))
    def run() -> list[str]:
        r = rig.pytester.runpytest_subprocess(*PLUGIN, "--axl-arch=X64", f"--axl-logdir={rig.logs}", HN)
        return [m.group(2) for ln in r.outlines if (m := RESULT_WORD.match(ln))]
    assert (run(), run()) == (["PASS"], ["CACHED"])
    rig.file("data_k.txt").write_text("interrupt\n")
    rig.monkeypatch.setenv("AXL_SHELL_LAUNCHER", "other")
    assert run() == ["FAIL"]                           # "stopped ... not a verdict"
    rig.file("data_k.txt").write_text("pass\n")
    rig.monkeypatch.delenv("AXL_SHELL_LAUNCHER")
    assert run() == ["PASS"], "an interrupted run left the earlier green key standing"


def test_an_input_changed_during_the_run_leaves_no_key(rig: CacheRig) -> None:
    # The test reads A and leaves B: a key over B would name bytes it never
    # ran on. The next run reads B, and that one may be cached.
    rig.file("data_k.txt").write_text("A")
    assert rig.run(HN) == {H: "PASS"}
    assert rig.run(HN) == {H: "PASS"}, "a key was committed over an input the run changed"
    assert rig.run(HN) == {H: "CACHED"}
    log = (rig.logs / f"{H}.log").read_text()
    assert f"axltest: cache: not cached: {rig.file('data_k.txt')} changed during the run" in log


def test_an_input_that_vanished_before_the_commit_leaves_no_key(rig: CacheRig) -> None:
    # lib/test-cache.sh's 300c63af: a MISSING input must never key.
    rig.file("data_k.txt").write_text("vanish\n")
    assert rig.run(HN) == {H: "PASS"}
    rig.file("data_k.txt").write_text("vanish\n")      # the same bytes back
    assert rig.run(HN) == {H: "PASS"}, "a key was committed over an input that was gone"
    assert f"axltest: cache: not cached: {rig.file('data_k.txt')} vanished during the run" \
        in (rig.logs / f"{H}.log").read_text()


def test_a_recorded_input_gone_at_the_decision_runs_the_test(rig: CacheRig) -> None:
    assert rig.run(HN) == {H: "PASS"}
    rig.file("tool_k.py").unlink()
    rig.file("tool_k.py").write_text("pass\n")           # same bytes: a hit is right
    assert rig.run(HN) == {H: "CACHED"}
    rig.file("tool_k.py").unlink()                       # cannot be hashed: no key, it RUNS
    assert rig.run(HN) == {H: "FAIL"}


def test_the_cache_is_off_for_a_bare_pytest_unless_asked(rig: CacheRig, tmp_path: Path) -> None:
    import axltest.cache
    rig.monkeypatch.delenv("AXL_PYTEST_CACHE")
    rig.monkeypatch.setattr(axltest.cache, "DEFAULT_DIR", tmp_path / "default")
    assert (rig.run(HN), rig.run(HN)) == ({H: "PASS"}, {H: "PASS"})
    assert not (tmp_path / "default").exists()
    assert (rig.run(HN, "--axl-cache"), rig.run(HN, "--axl-cache")) == ({H: "PASS"}, {H: "CACHED"})
    # Set and EMPTY: the run turned it off (AXL_IT_CACHE=0), which a flag
    # does not undo.
    rig.monkeypatch.setenv("AXL_PYTEST_CACHE", "")
    assert rig.run(HN, "--axl-cache") == {H: "PASS"}


def test_the_real_harness_list_is_lib_test_caches() -> None:
    from axltest.cache import harness_files
    got = harness_files()
    assert TREE / "scripts" / "axl-common.sh" in got
    assert TREE / "test" / "integration" / "lib" / "test-cache.sh" in got
    assert not [p for p in got if p.match("test-*.sh") and p.parent.name == "integration"]


CACHE_POOL = """
    from pathlib import Path
    import pytest
    pytestmark = [pytest.mark.module("tools"), pytest.mark.guest("plain")]
    HERE = Path(__file__).parent
    def test_p(guest):
        guest.stage(HERE / "img_k.efi")
        guest.put("t.txt", "text")
        v = (HERE / "data_k.txt").read_text().strip()
        if v == "share":
            (Path(guest.env["AXL_POOL_HOST_DIR"]) / "x.txt").write_text("behind its back")
        if v == "mutate":
            (HERE / "img_k.efi").write_bytes(b"MZ rebuilt mid-run")
        if v == "substage":
            with Path(guest.env["AXL_STAGE_OBSERVE"]).open("a") as f:
                f.write("0" * 64 + "  sub.efi\\n")
"""
P = "pytest.test_q.py::test_p"


@dataclass
class PoolRig:
    """A CacheRig's inner tree with a pooled test, over a fake pool."""

    rig: CacheRig
    sock: Path
    agents: dict[str, dict[str, str]]
    fields: dict[str, object]
    env: dict[str, str]
    code: str = "c0de0123456789ab"
    # What the service answers class-keys with (None: it knows no such op).
    class_keys: dict[str, str] | None = field(default_factory=lambda: {"plain": "k1"})

    def run(self) -> str:
        self.rig.monkeypatch.setenv("AXL_POOL_CODE_ID", self.code)
        pool = ManyPool(self.sock, self.code, agents=self.agents, fields=self.fields, env=self.env,
                        class_keys=self.class_keys)
        try:
            got = self.rig.run(f"--axl-pool={self.sock}", P.removeprefix("pytest."))
        finally:
            pool.close()
            self.sock.unlink(missing_ok=True)
        return got[P]


@pytest.fixture
def prig(rig: CacheRig, tmp_path: Path) -> PoolRig:
    import axltest.plugin
    def stand_in(_env: dict[str, str]) -> FakeTransport:
        return FakeTransport({})
    rig.monkeypatch.setattr(axltest.plugin, "TRANSPORT_FACTORY", stand_in)
    write(rig.pytester, "test_q", CACHE_POOL)
    rig.file("img_k.efi").write_bytes(b"MZ image")
    fw = tmp_path / "fw.fd"
    fw.write_bytes(b"firmware")
    share = tmp_path / "share"
    share.mkdir()
    sock = Path(tempfile.mkdtemp(prefix="axlck.")) / "p.sock"
    return PoolRig(rig, sock, {"X64": {"path": "/a", "sha256": "a" * 64}},
                   {"class_args": ["--fw-code", str(fw)], "agent_latency": "window",
                    "reset": "snapshot"},
                   {"AXL_POOL_HOST_DIR": str(share), "AXL_POOL_CLASS_KEY": "k1"})


def _change_fw(p: PoolRig) -> None:
    args = cast("list[str]", p.fields["class_args"])
    _append(Path(args[1]), "more")


def _change_cli(p: PoolRig) -> None:
    cli = p.rig.pytester.path / "cli"
    if not cli.exists():
        cli.write_text("#!/bin/sh\n")
        cli.chmod(0o755)
        p.rig.monkeypatch.setenv("AXL_POOL_CLI", str(cli))
    else:
        _append(cli)


def _change_default_cli(p: PoolRig) -> None:
    """The client with no knob set: `axlvmpool` on PATH (Guest._cli runs it)."""
    cli = p.rig.pytester.path / "bin" / "axlvmpool"
    if not cli.exists():
        cli.parent.mkdir()
        cli.write_text("#!/bin/sh\n")
        cli.chmod(0o755)
        p.rig.monkeypatch.setenv("PATH", f"{cli.parent}{os.pathsep}{os.environ['PATH']}")
    else:
        _append(cli)


def _change_machine(p: PoolRig) -> None:
    """A new machine for the class: the service keys it anew AND its leases
    report the new key -- they move together."""
    cast("dict[str, str]", p.class_keys)["plain"] = "k2"
    p.env["AXL_POOL_CLASS_KEY"] = "k2"


POOL_COMPONENTS: dict[str, Callable[[PoolRig], object]] = {
    "staged": lambda p: p.rig.file("img_k.efi").write_bytes(b"MZ image 2"),
    "pool_code": lambda p: setattr(p, "code", "beef0123456789ab"),
    "agent": lambda p: p.agents.__setitem__("X64", {"path": "/a", "sha256": "b" * 64}),
    "class-file": _change_fw,
    # The machine the class is NOW -- a firmware installed on the host, which
    # no class argument names, changes it (`axlvmpool class-keys`).
    "class-key": _change_machine,
    "allow-cli": _change_cli,
    "default-cli": _change_default_cli,
}


@pytest.mark.parametrize("component", list(POOL_COMPONENTS))
def test_each_pool_key_component_moves_the_key(prig: PoolRig, component: str) -> None:
    if component in ("allow-cli", "default-cli"):
        POOL_COMPONENTS[component](prig)          # the client there from the start, then its file changed
    assert prig.run() == "PASS"
    assert prig.run() == "CACHED"
    POOL_COMPONENTS[component](prig)
    assert prig.run() == "PASS", f"a change to {component} alone was a CACHED hit"
    assert prig.run() == "CACHED"


@pytest.mark.parametrize("keys", [{}, {"other": "k1"}, None],
                         ids=["no-keys", "not-its-class", "no-such-op"])
def test_no_class_key_for_its_class_is_never_cached(prig: PoolRig,
                                                     keys: dict[str, str] | None) -> None:
    # The decision cannot say what machine the class is now: no key, so the
    # test runs every time -- never a key over less.
    prig.class_keys = keys
    assert (prig.run(), prig.run()) == ("PASS", "PASS")


def test_a_lease_on_another_machine_is_never_cached(prig: PoolRig) -> None:
    # The run decided under plain=k1 (class-keys); the lease's guest was k9 --
    # a service restarted or revalidated mid-run (a firmware install). The
    # test runs, its verdict stands, and it is not committed.
    prig.env["AXL_POOL_CLASS_KEY"] = "k9"
    assert (prig.run(), prig.run()) == ("PASS", "PASS")
    log = (prig.rig.logs / f"{P}.log").read_text()
    assert ("axltest: cache: not cached: axltest: the pool's plain machine changed during "
            "this run (leased k9, decided under k1)") in log


@pytest.mark.parametrize(("data", "why"), [
    ("share", "wrote {share}/x.txt under the lease's share outside stage()/put()"),
    ("substage", "a subprocess staged sub.efi on the lease: no source to re-hash"),
    ("mutate", "{tree}/img_k.efi changed during the run"),
])
def test_what_the_cache_cannot_see_is_never_cached(prig: PoolRig, data: str, why: str) -> None:
    prig.rig.file("data_k.txt").write_text(f"{data}\n")
    assert (prig.run(), prig.run()) == ("PASS", "PASS")
    log = (prig.rig.logs / f"{P}.log").read_text()
    assert f"axltest: cache: not cached: " \
        f"{why.format(share=prig.env['AXL_POOL_HOST_DIR'], tree=prig.rig.pytester.path)}" in log


def test_a_lease_from_other_code_is_never_cached(prig: PoolRig, monkeypatch: pytest.MonkeyPatch) -> None:
    # Q1: the decision's hello said c0de... (the registration's), the lease's
    # beef... -- the pool restarted between them: the test runs, its verdict
    # stands, and it is not committed, so the next run (all c0de) runs too.
    def run(codes: list[str]) -> str:
        pool = ManyPool(prig.sock, codes, agents=prig.agents, fields=prig.fields, env=prig.env,
                        class_keys=prig.class_keys)
        try:
            return prig.rig.run(f"--axl-pool={prig.sock}", P.removeprefix("pytest."))[P]
        finally:
            pool.close()
            prig.sock.unlink(missing_ok=True)
    monkeypatch.setenv("AXL_POOL_CODE_ID", "c0de0123456789ab")
    assert run(["c0de0123456789ab", "beef0123456789ab"]) == "PASS"
    assert run(["c0de0123456789ab"] * 2) == "PASS", "a run on other code was committed"
    assert run(["c0de0123456789ab"] * 2) == "CACHED"


# What the S11 review found the first cut could not see: each a false hit
# it reproduced (a CACHED line over a change that makes the test fail).
REVIEW_CASES: dict[str, tuple[str, dict[str, str], Callable[[CacheRig], object]]] = {
    # r+ reads too.
    "read-write-open": ("""
        from pathlib import Path
        def test_x():
            with open(Path(__file__).parent / "d_x.txt", "r+") as f:
                assert f.read().strip() == "good"
    """, {"d_x.txt": "good\n"}, lambda r: r.file("d_x.txt").write_text("bad\n")),
    # subprocess's shell=True runs `/bin/sh -c '<command>'`: the command names the file.
    "shell-command": ("""
        import subprocess
        from pathlib import Path
        def test_x():
            subprocess.run("sh tool_x.sh", shell=True, check=True, cwd=Path(__file__).parent)
    """, {"tool_x.sh": "exit 0\n"}, lambda r: r.file("tool_x.sh").write_text("exit 1\n")),
    # A directory listed is keyed by its names.
    "listing": ("""
        import os
        from pathlib import Path
        def test_x():
            assert os.listdir(Path(__file__).parent / "cases") == ["a.txt"]
    """, {"cases/a.txt": "x"}, lambda r: r.file("cases/b.txt").write_text("y")),
    # A fallback import that now finds its first choice.
    "import-set": ("""
        try:
            import fast_x as impl
        except ImportError:
            import slow_x as impl
        def test_x():
            assert impl.OK
    """, {"slow_x.py": "OK = True\n"}, lambda r: r.file("fast_x.py").write_text("OK = False\n")),
    # A module loaded from its WARM bytecode opens only the .pyc, and a
    # spec-loaded one never enters sys.modules (observed-images.py's way).
    "warm-pyc": ("""
        import importlib.util
        from pathlib import Path
        def test_x():
            spec = importlib.util.spec_from_file_location("h_x", Path(__file__).parent / "h-x.py")
            assert spec is not None and spec.loader is not None
            m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(m)
            assert m.OK
    """, {"h-x.py": "OK = True\n"}, lambda r: r.file("h-x.py").write_text("OK = 0\n")),
}


@pytest.mark.parametrize("case", list(REVIEW_CASES))
def test_what_the_first_cut_missed_is_keyed(rig: CacheRig, case: str) -> None:
    src, files, change = REVIEW_CASES[case]
    write(rig.pytester, "test_x", 'import pytest\npytestmark = pytest.mark.module("tools")\n'
          + textwrap.dedent(src))
    for name, text in files.items():
        rig.file(name).parent.mkdir(parents=True, exist_ok=True)
        rig.file(name).write_text(text)
    n = "pytest.test_x.py::test_x"
    for _ in range(2):            # the second green run is the one from a warm .pyc
        rig.monkeypatch.setenv("AXL_SHELL_LAUNCHER", str(_))
        assert rig.run("test_x.py::test_x") == {n: "PASS"}
    assert rig.run("test_x.py::test_x") == {n: "CACHED"}
    change(rig)
    assert rig.run("test_x.py::test_x") == {n: "FAIL"}, f"{case}: a change that fails the test hit"


def test_a_keyed_file_changed_during_the_run_leaves_no_key(rig: CacheRig) -> None:
    # Not only what the hook observed: anything the key hashes (here a data
    # file, read before the run by nobody) that changed after the session began.
    import axltest.cache
    data = axltest.cache.DATA_FILES[0]
    rig.monkeypatch.setenv("AXL_X_DATA", str(data))
    write(rig.pytester, "test_x", """
        import os
        import pytest
        pytestmark = pytest.mark.module("tools")
        def test_x():
            with open(os.environ["AXL_X_DATA"], "a") as f:
                f.write("# edited mid-run\\n")
    """)
    n = "pytest.test_x.py::test_x"
    assert rig.run("test_x.py::test_x") == {n: "PASS"}
    assert rig.run("test_x.py::test_x") == {n: "PASS"}, "a key over a file changed mid-run"
    assert f"axltest: cache: not cached: {data} changed during the run" \
        in (rig.logs / f"{n}.log").read_text()


def test_a_stale_registration_code_is_no_key(prig: PoolRig) -> None:
    # §4.4: ctest told the tests c0de..., the pool has restarted on beef...: a
    # hit would stand for code the test would not run on.
    assert (prig.run(), prig.run()) == ("PASS", "CACHED")
    pool = ManyPool(prig.sock, "beef0123456789ab", agents=prig.agents, fields=prig.fields, env=prig.env,
                        class_keys=prig.class_keys)
    try:
        prig.rig.monkeypatch.setenv("AXL_POOL_CODE_ID", prig.code)
        got = prig.rig.run(f"--axl-pool={prig.sock}", P.removeprefix("pytest."))[P]
    finally:
        pool.close()
    assert got == "PASS"


def test_a_long_parametrized_id_still_keys(rig: CacheRig) -> None:
    write(rig.pytester, "test_x", """
        import pytest
        pytestmark = pytest.mark.module("tools")
        @pytest.mark.parametrize("v", ["x" * 300])
        def test_x(v): pass
    """)
    n = f"pytest.test_x.py::test_x[{'x' * 300}]"
    assert rig.run("test_x.py") == {n: "PASS"}        # its own log file too: no ENAMETOOLONG
    assert rig.run("test_x.py") == {n: "CACHED"}


@pytest.mark.parametrize("opts", [("-p", "no:warnings"), ("--override-ini", "xfail_strict=true"),
                                  ("-o", "xfail_strict=true")])
def test_options_that_change_a_run_are_another_key(rig: CacheRig, opts: tuple[str, str]) -> None:
    assert rig.run(HN) == {H: "PASS"}
    assert rig.run(HN, *opts) == {H: "PASS"}
    assert rig.run(HN, *opts) == {H: "CACHED"}
    rig.monkeypatch.setenv("PYTEST_ADDOPTS", "-W error::DeprecationWarning")
    assert rig.run(HN, *opts) == {H: "PASS"}, "PYTEST_ADDOPTS was no key component"


def test_a_listing_changed_during_the_run_leaves_no_key(rig: CacheRig) -> None:
    write(rig.pytester, "test_x", """
        import os
        from pathlib import Path
        import pytest
        pytestmark = pytest.mark.module("tools")
        def test_x():
            d = Path(__file__).parent / "cases"
            os.listdir(d)
            (d / "added.txt").write_text("after the listing")
    """)
    (rig.pytester.path / "cases").mkdir()
    n = "pytest.test_x.py::test_x"
    assert rig.run("test_x.py::test_x") == {n: "PASS"}
    assert rig.run("test_x.py::test_x") == {n: "PASS"}, "a key over a listing the run changed"


@pytest.mark.parametrize("cmd", ["cd sub && sh ../tool_x.sh", "sh tool_x.sh; true", "sh $T"])
def test_a_shell_command_it_cannot_read_is_never_cached(rig: CacheRig, cmd: str) -> None:
    write(rig.pytester, "test_x", f"""
        import os, subprocess
        from pathlib import Path
        import pytest
        pytestmark = pytest.mark.module("tools")
        def test_x():
            subprocess.run({cmd!r}, shell=True, check=True, cwd=Path(__file__).parent,
                           env={{**os.environ, "T": "tool_x.sh"}})
    """)
    rig.file("tool_x.sh").write_text("exit 0\n")
    n = "pytest.test_x.py::test_x"
    assert (rig.run("test_x.py::test_x"), rig.run("test_x.py::test_x")) == ({n: "PASS"}, {n: "PASS"})
    assert f"axltest: cache: not cached: a shell command this cannot read: {cmd!r}" \
        in (rig.logs / f"{n}.log").read_text()


def test_a_wider_run_is_no_new_import(rig: CacheRig) -> None:
    write(rig.pytester, "test_y", """
        import pytest
        pytestmark = pytest.mark.module("tools")
        def test_y(): pass
    """)
    assert rig.run(HN) == {H: "PASS"}
    assert rig.run(HN, "test_y.py") == {H: "CACHED", "pytest.test_y.py::test_y": "PASS"}


def test_an_image_rebuilt_before_it_was_staged_still_keys(prig: PoolRig) -> None:
    # A bare pytest builds its images after the session began: a staged
    # file is held to its stage-time sha256, not to the session's start.
    write(prig.rig.pytester, "test_q", CACHE_POOL.replace(
        '        guest.stage(HERE / "img_k.efi")',
        '        (HERE / "img_k.efi").write_bytes(b"MZ image")   # the same bytes, a new mtime\n'
        '        guest.stage(HERE / "img_k.efi")'))
    assert (prig.run(), prig.run()) == ("PASS", "CACHED")


def test_a_class_only_axlvmpool_serves_is_known() -> None:
    # The off-network sshd classes live in axlvmpool.toml alone (it includes
    # classes.toml and adds them): a test may lease one, as the bash lint
    # (discover.sh) allows. Its arches are its parent's.
    from poolclient import classes
    from axltest.plugin import TREE, known_classes
    known = known_classes(TREE)
    plain = classes.load(TREE / "test" / "pool" / "classes.toml").get("plain").arches
    assert known["sshd_nonet_alldown"] == plain
    assert known["plain"] == plain
    # ...and the control: a name neither file defines is not.
    assert "sshd_no_such_class" not in known


# -- a lease whose agent is on a socket (axlvmpool's resident agent) ----------

STUB_CLI = r'''#!/bin/bash
# `axlvmpool exec --timeout N -- LINE`, as the real one answers (measured
# 2026-12-02; its exit is 0 or 1 for a line that ran, crates/axlvmpool exec.rs).
[[ "$1" == exec && "$2" == --timeout && "$3" =~ ^[0-9]+$ ]] || { echo "stub: $*" >&2; exit 2; }
shift 3
console=0; [[ "$1" == --console ]] && { console=1; shift; }
[[ "$1" == -- ]] || { echo "stub: no --" >&2; exit 2; }
# edk2's Shell refuses `connect -r` under a redirect, and exec captures by one.
if [[ "$2" == "connect -r" ]]; then
  [[ $console == 1 ]] && exit 0
  # The hint 784dc50 added (axlvmpool DESIGN §11 item 124), after the outcome.
  echo 'axlvmpool exec: outcome not-run: the UEFI Shell refuses a redirect on a line with "connect -r", and exec captures by redirecting -- run it with --console' >&2
  exit 77
fi
case "$2" in
  "warn") printf 'ok\r\n'; printf 'w: careful\r\n' >&2 ;;
  "echo hi") printf 'hi\r\n'; printf '12:00:00.000 [INFO]  mem: no leaks detected\r\n' ;;
  "ls nosuch") printf "ls: File Not Found\r\n"; exit 1 ;;
  "nosuch.efi") echo "axlvmpool exec: outcome not-run" >&2; exit 77 ;;
  "lost") echo "AXLPOOL-MISS: the lease is gone" >&2; exit 77 ;;
  "reset -s") echo "axlvmpool exec: outcome ran, the Shell is exiting" >&2; exit 77 ;;
esac
'''


@pytest.fixture
def socket_agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Transport:
    cli = tmp_path / "axlvmpool-stub"
    cli.write_text(STUB_CLI)
    cli.chmod(0o755)
    monkeypatch.setenv("AXL_POOL_CLI", str(cli))
    (tmp_path / "share").mkdir()
    (tmp_path / "serial.log").write_bytes(b"")
    env = {"AXL_POOL_AGENT_SOCKET": str(tmp_path / "agent.sock"), "AXL_POOL_GUEST_DIR": "FS0:\\t",
           "AXL_POOL_HOST_DIR": str(tmp_path / "share"), "AXL_POOL_SERIAL": str(tmp_path / "serial.log")}
    t = transport_for(env)
    assert t.name == "pool-cli-agent"
    return t


def test_a_socket_agent_line_that_ran_is_its_status_and_output(socket_agent: Transport) -> None:
    r = socket_agent.run("echo hi")
    assert (r.outcome, r.status, r.stdout, r.verdict, r.stderr_state) == (
        "ran", 0, "hi\n", "clean", "captured")
    r = socket_agent.run("ls nosuch")
    assert (r.outcome, r.status, r.stdout) == ("ran", 1, "ls: File Not Found\n")


def test_a_socket_agent_lines_stderr_is_its_stderr(socket_agent: Transport) -> None:
    r = socket_agent.run("warn")
    assert (r.outcome, r.status, r.stdout, r.stderr, r.stderr_state) == (
        "ran", 0, "ok\n", "w: careful\n", "captured")


def test_a_socket_agent_outcome_is_the_runs_and_a_pool_failure_raises(socket_agent: Transport) -> None:
    r = socket_agent.run("nosuch.efi")
    assert (r.outcome, r.stdout) == ("not-run", "")
    with pytest.raises(GuestError, match="AXLPOOL-MISS: the lease is gone"):
        socket_agent.run("lost")


def test_a_socket_agent_line_to_the_console_is_not_captured(socket_agent: Transport) -> None:
    # connect -r runs only uncaptured (the Shell refuses it under a redirect).
    assert socket_agent.run("connect -r").outcome == "not-run"
    r = socket_agent.run("connect -r", console=True)
    assert (r.outcome, r.status, r.stdout, r.stderr, r.stdout_state, r.stderr_state) == (
        "ran", 0, "", "", "console", "console")


def test_a_socket_agent_outcome_keeps_its_name_whatever_follows(socket_agent: Transport) -> None:
    assert socket_agent.run("reset -s").outcome == "ran"


def test_a_socket_agent_puts_into_the_share(socket_agent: Transport, tmp_path: Path) -> None:
    socket_agent.put("sub/x.txt", b"data")
    assert (tmp_path / "share" / "sub" / "x.txt").read_bytes() == b"data"


@pytest.mark.parametrize(("vm", "want"), [
    ('[class.lone]\nslots = 1\n', {"lone": ("AARCH64", "X64")}),
    ('[class.kid]\nextends = "plain"\n', {"kid": ("X64",)}),
    ('[class.both]\narches = ["AARCH64"]\nextends = "plain"\n', {"both": ("AARCH64",)}),
    ('[class.a]\nextends = "b"\n[class.b]\nextends = "a"\n',
     "axlvmpool.toml: classes extend in a cycle: a -> b -> a"),
    ('[class.c]\nextends = "nope"\n', "axlvmpool.toml: class `c` extends `nope`, which neither it nor "
                                      "test/pool/classes.toml defines"),
    ('[class.d]\narches = ["RISCV"]\n', "axlvmpool.toml: class `d`: unknown arch `RISCV`"),
], ids=["no-parent-all-arches", "parents-arches", "its-own", "cycle", "unknown-parent", "bad-arch"])
def test_axlvmpool_classes_resolve_as_classes_toml_would(tmp_path: Path, vm: str,
                                                         want: dict[str, tuple[str, ...]] | str) -> None:
    from axltest.plugin import known_classes
    (tmp_path / "test" / "pool").mkdir(parents=True)
    (tmp_path / "test" / "pool" / "classes.toml").write_text('[class.plain]\narches = ["X64"]\n')
    (tmp_path / "axlvmpool.toml").write_text(vm)
    if isinstance(want, str):
        with pytest.raises(ValueError) as e:
            known_classes(tmp_path)
        assert str(e.value).replace(str(tmp_path) + "/", "") == want
    else:
        got = known_classes(tmp_path)
        assert {k: v for k, v in got.items() if k != "plain"} == want


def test_a_run_counts_its_clean_verdicts() -> None:
    # A line that unloads a driver prints two teardowns (the driver's, the
    # launcher's): `verdict` cannot call that clean, the count can say it.
    from axltest.run import make_run
    v = "12:00:00.000 [INFO]  mem: no leaks detected"
    one = make_run("x", outcome="ran", status=0, stdout="", stderr=v, console=b"", ms=1)
    two = make_run("x", outcome="ran", status=0, stdout="", stderr=f"{v}\n{v}", console=b"", ms=1)
    none = make_run("x", outcome="ran", status=0, stdout="", stderr="", console=b"", ms=1)
    assert [(r.verdict, r.clean_verdicts) for r in (one, two, none)] == [
        ("clean", 1), ("leaked", 2), ("none", 0)]


QMP_CLI = r"""#!/bin/bash
# `axlvmpool qmp SOCK COMMAND [ARGS]`: recorded; ($QMP_REFUSE_DEL) refuses an
# object-del as QEMU does when there is no such object.
printf '%s\n' "$*" >> "$QMP_LOG"
[[ "$1" == qmp ]] || { echo "unexpected op $1" >&2; exit 2; }
[[ "$3" == object-del && -n "${QMP_REFUSE_DEL:-}" ]] && { echo "object not found" >&2; exit 1; }
echo '{}'
"""


@pytest.fixture
def qmp_guest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Guest, Path]:
    cli = tmp_path / "axlvmpool-stub"
    cli.write_text(QMP_CLI)
    cli.chmod(0o755)
    log = tmp_path / "qmp.log"
    monkeypatch.setenv("AXL_POOL_CLI", str(cli))
    monkeypatch.setenv("QMP_LOG", str(log))
    g = Guest(sock=tmp_path / "unused.sock", tree=tmp_path, class_name="plain", arch="X64")
    g.attach(FakeTransport({}))
    env = {"AXL_POOL_QMP": "/q.sock", "AXL_POOL_QEMU_PID": str(os.getpid())}
    g._lease = {"id": "L1", "env": env}  # pyright: ignore[reportPrivateUsage]
    return g, log


def test_a_net_dump_is_added_over_qmp_and_removed_after(qmp_guest: tuple[Guest, Path],
                                                       tmp_path: Path,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    # A leftover from a killed test is removed first (its refusal is no
    # error), then the capture is added, and removed on the way out.
    g, log = qmp_guest
    monkeypatch.setenv("QMP_REFUSE_DEL", "1")
    dump = tmp_path / "x.pcap"
    with g.net_dump(dump):
        monkeypatch.delenv("QMP_REFUSE_DEL")
    add = json.dumps({"qom-type": "filter-dump", "id": "axl_dump0", "netdev": "net0",
                      "file": str(dump)})
    assert log.read_text().splitlines() == [
        'qmp /q.sock object-del {"id": "axl_dump0"}', f"qmp /q.sock object-add {add}",
        'qmp /q.sock object-del {"id": "axl_dump0"}']


def test_the_qemu_pid_is_the_leases_and_only_a_qemu(qmp_guest: tuple[Guest, Path]) -> None:
    # This process is no qemu-system-*: the witness must not read it.
    g, _ = qmp_guest
    assert g.qemu_pid is None
    g._lease = {"id": "L1",  # pyright: ignore[reportPrivateUsage]
                "env": {"AXL_POOL_QEMU_PID": "x"}}
    assert g.qemu_pid is None


def test_a_qemu_named_process_is_the_witness(qmp_guest: tuple[Guest, Path],
                                             tmp_path: Path) -> None:
    # The positive control: a process whose comm reads qemu-system-* is taken
    # (a copy of sleep under that name: comm is the executable's name).
    g, _ = qmp_guest
    exe = tmp_path / "qemu-system-x86"
    shutil.copy2(str(shutil.which("sleep")), exe)
    p = subprocess.Popen([str(exe), "30"])
    try:
        g._lease = {"id": "L1",  # pyright: ignore[reportPrivateUsage]
                    "env": {"AXL_POOL_QEMU_PID": str(p.pid)}}
        assert g.qemu_pid == p.pid
    finally:
        p.kill()
        p.wait()


def test_a_capture_that_cannot_be_removed_does_not_replace_the_verdict(
        qmp_guest: tuple[Guest, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    # The pool drops it at release anyway: said, never raised over the
    # block's own outcome.
    g, _ = qmp_guest
    with g.net_dump(tmp_path / "x.pcap"):
        monkeypatch.setenv("QMP_REFUSE_DEL", "1")
    assert "could not remove the packet capture" in capsys.readouterr().err
