"""What the runner's parity tests share: the corpora's recorded answers, and
the bash they were recorded against.

test_runner_{select_gates,test,verify}.py hold the runner to the bash it
replaced, over the rows of fixtures/*-corpus.txt. Each row's answer (status,
stdout, stderr) is RECORDED in fixtures/<corpus>-golden.json by
record_goldens.py, which runs the old bash from git history beside the shim and
writes nothing unless every unmarked row agrees byte for byte and every row
marked !<fix> differs. So the tests run the shim alone, and one command re-runs
the comparison with the bash.

The rows whose answer is this checkout's own registration (a real tree's
listing) cannot be recorded -- any new test changes them: those still run the
bash beside the shim.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from functools import cache
from pathlib import Path
from typing import TypedDict

REPO = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parent / "fixtures"

Answer = tuple[int, bytes, bytes]


class _Recorded(TypedDict):
    status: int
    stdout: list[str]
    stderr: list[str]


def golden_path(name: str) -> Path:
    """The file holding corpus @name's recorded answers."""
    return FIXTURES / f"{name}-golden.json"


def _bytes(text: str) -> bytes:
    return text.encode("utf-8", "surrogateescape")


def _text(raw: bytes) -> str:
    return raw.decode("utf-8", "surrogateescape")


@cache
def goldens(name: str) -> dict[str, Answer]:
    """Corpus @name's recorded answers, by row key."""
    data: dict[str, _Recorded] = json.loads(golden_path(name).read_text(encoding="utf-8"))
    return {key: (v["status"], _bytes("\n".join(v["stdout"])), _bytes("\n".join(v["stderr"])))
            for key, v in data.items()}


def write_goldens(name: str, answers: dict[str, Answer]) -> bool:
    """Record @answers as corpus @name's; True when the file changed. One line
    of output per JSON string, so a diff of the file reads as the output's."""
    data = {k: {"status": rc, "stdout": _text(o).split("\n"), "stderr": _text(e).split("\n")}
            for k, (rc, o, e) in answers.items()}
    text = json.dumps(data, indent=1) + "\n"
    p = golden_path(name)
    if p.is_file() and p.read_text(encoding="utf-8") == text:
        return False
    p.write_text(text, encoding="utf-8")
    return True


def clean_env() -> dict[str, str]:
    """This process's environment without what would change an answer from
    outside: git's (a GIT_DIR would also send a fixture's commit into the
    caller's repository), the message language, OpenMP's say over nproc."""
    return {k: v for k, v in os.environ.items()
            if not k.startswith(("GIT_", "OMP_")) and k != "LANGUAGE"}


# Added to clean_env() for a fixture's own repository: no one's git config. Not
# for a read of REPO, which may need its safe.directory.
NO_GIT_CONFIG = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}


@contextmanager
def work_dir(name: str) -> Iterator[Path]:
    """A directory under /tmp whatever TMPDIR is, removed after: a path a row
    prints must be one `printf %q` leaves as it is, or {W} would not be found."""
    d = Path(tempfile.mkdtemp(prefix=f"axl-parity-{name}-", dir="/tmp"))
    try:
        yield d
    finally:
        shutil.rmtree(d)


def substitute(answer: Answer, paths: Mapping[Path, str]) -> Answer:
    """@answer with each of @paths named by its tag."""
    rc, out, err = answer
    for p, tag in paths.items():
        assert re.fullmatch(r"[\w/.+-]+", str(p), re.ASCII), \
            f"{p}: the answers print this path, and %q would not leave it as it is"
        out, err = (b.replace(os.fsencode(p), tag.encode()) for b in (out, err))
    return rc, out, err


def nproc() -> int:
    """The CPU count the runner sees (its affinity's), as it asks: nproc."""
    return int(subprocess.run(["nproc"], env=clean_env(), capture_output=True, text=True,
                              check=True).stdout)


def require_locale(name: str) -> None:
    """Fail when @name is not installed: both sides would fall back to C."""
    assert locale_installed(name), f"locale {name} is not installed (locale -a)"


@cache
def reference_bash(script: str, shim_mark: str) -> str:
    """The newest committed @script that is still the bash (no @shim_mark)."""
    log = subprocess.run(["git", "-C", str(REPO), "log", "--format=%H", "--", script],
                         env=clean_env(), capture_output=True, text=True, check=False)
    assert log.returncode == 0, log.stderr
    for sha in log.stdout.split():
        text = subprocess.run(["git", "-C", str(REPO), "show", f"{sha}:{script}"],
                              env=clean_env(), capture_output=True, text=True, check=False).stdout
        if text and shim_mark not in text:
            return text
    raise AssertionError(f"no pre-port {script} in this clone's history (a shallow clone has none): "
                         "nothing to compare the port against")


@cache
def locale_installed(name: str) -> bool:
    """Whether @name is an installed locale."""
    if name in ("C", "LANG=C", "ENV-I"):   # the C locale, by any of its columns
        return True
    r = subprocess.run(["locale", "-a"], capture_output=True, text=True, check=False)
    want = name.lower().replace("-", "")
    return any(line.lower().replace("-", "") == want for line in r.stdout.split("\n"))
