"""axltest.runner.shell (host-only): mktemp says why it could not RUN, apart
from mktemp running and failing (P4 review: an empty answer is two facts)."""
from __future__ import annotations

from pathlib import Path

import pytest

from axltest.runner import shell

pytestmark = pytest.mark.module("harness")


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
