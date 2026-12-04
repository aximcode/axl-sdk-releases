"""axltest.runner.shell -- what a bash entry point had for free, once, for
every ported one (test, select gates): bytes as the shell carries them, a
command substitution's value, bash's $PWD and a script's logical directory,
Python's locale coercion undone, and mktemp. Standard library only.

os.path, not pathlib, for the logical paths: `cd DIR/..` and `pwd` are
LEXICAL (normpath), where Path.resolve() would follow the links bash keeps.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

# The caller's PYTHONCOERCECLOCALE ("set:<value>" or "unset"), carried by the
# entry point that ran Python with PYTHONCOERCECLOCALE=0 (scripts/axltest,
# scripts/which-gates.sh).
COERCE_SAVED = "AXL_RUNNER_PYTHONCOERCECLOCALE"


def enc(s: str) -> bytes:
    """A str carrying bytes (surrogateescape) back to its bytes."""
    return s.encode("utf-8", "surrogateescape")


def dec(b: bytes) -> str:
    """Bytes as a str that carries every one of them (surrogateescape)."""
    return b.decode("utf-8", "surrogateescape")


def captured(b: bytes) -> str:
    """`$(cmd)`: NULs dropped, trailing newlines stripped."""
    return dec(b.replace(b"\0", b"")).rstrip("\n")


def status(rc: int) -> int:
    """`$?` of a foreground child whose subprocess returncode is @rc: a
    death by signal N is 128+N to the shell, where subprocess says -N."""
    return rc if rc >= 0 else 128 - rc


def bash_pwd() -> str:
    """bash's $PWD: the inherited logical path when it names this directory,
    else the physical one."""
    pwd = os.environ.get("PWD", "")
    if pwd.startswith("/"):
        try:
            if os.path.samefile(pwd, "."):
                return pwd
        except OSError:
            pass
    return os.getcwd()


def logical_dir(path: str) -> str:
    """`cd "$(dirname PATH)" && pwd`: PATH's directory, logical -- a
    relative PATH from bash's $PWD, `..` taken lexically."""
    if not path.startswith("/"):
        path = f"{bash_pwd()}/{path}"
    return os.path.normpath(os.path.dirname(path))


def restore_coercion() -> None:
    """Hand children the caller's environment, not Python's: under a C locale
    Python's start sets LC_CTYPE=C.UTF-8 in its own environment (PEP 538),
    which every child would inherit. The entry point ran Python with
    PYTHONCOERCECLOCALE=0 and carried the caller's own value (or its absence)
    in COERCE_SAVED; restored here, before anything runs."""
    saved = os.environ.pop(COERCE_SAVED, None)
    if saved is None:
        return
    if saved.startswith("set:"):
        os.environ["PYTHONCOERCECLOCALE"] = saved[len("set:"):]
    else:
        os.environ.pop("PYTHONCOERCECLOCALE", None)


def mktemp(*args: str) -> str | None:
    """`mktemp ARGS` -- the tool itself, so its path (a relative TMPDIR stays
    relative) and its complaint (on stderr, in the caller's locale) are the
    shell's; None when it failed. One that could not RUN says why too, in
    the form the shell's `command not found` takes -- an empty answer is
    otherwise the same for "could not run" and "ran and failed"."""
    try:
        r = subprocess.run(["mktemp", *args], stdout=subprocess.PIPE, check=False)
    except OSError as e:
        os.write(2, enc(f"mktemp: {e.strerror}\n"))
        return None
    return captured(r.stdout) if r.returncode == 0 else None


# This code's own checkout, and its command.
REAL_ROOT = str(Path(__file__).resolve().parents[3])
COMMAND = Path(REAL_ROOT) / "scripts" / "axltest"


def is_checkout(root: str) -> bool:
    """@root is a checkout of THIS command: its scripts/axltest is this
    code's (the checkout itself, a symlinked one, a mirror of links)."""
    try:
        return Path(root, "scripts", "axltest").samefile(COMMAND)
    except OSError:
        return False
