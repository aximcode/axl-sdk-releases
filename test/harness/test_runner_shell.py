"""axltest.runner.shell (host-only): mktemp says why it could not RUN, apart
from mktemp running and failing (P4 review: an empty answer is two facts)."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from axltest.runner import shell


def test_mktemp_that_cannot_run_says_so(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                        capfd: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert shell.mktemp("-t", "x.XXXXXXXX") is None
    assert capfd.readouterr() == ("", "mktemp: No such file or directory\n")


def test_control_mktemp_that_ran_and_failed_says_its_own_words(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capfd: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("TMPDIR", str(tmp_path / "no-such-dir"))
    assert shell.mktemp("-t", "x.XXXXXXXX") is None
    o, e = capfd.readouterr()
    assert o == "" and e.startswith("mktemp: failed to create file via template ")


@pytest.mark.parametrize(("rc", "want"), [(0, 0), (3, 3), (255, 255), (-9, 137), (-13, 141),
                                          (-15, 143)])
def test_status_is_the_shells(rc: int, want: int) -> None:
    # A child killed by signal N is $? 128+N in the shell; subprocess says -N.
    assert shell.status(rc) == want


def test_control_a_child_killed_by_a_signal_is_negative_to_subprocess() -> None:
    r = subprocess.run(["sh", "-c", "kill -PIPE $$"], check=False)
    assert (r.returncode, shell.status(r.returncode)) == (-13, 141)
