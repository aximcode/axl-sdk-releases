"""axltest.runner.__main__ -- the `axltest` command line: one dispatcher.

    scripts/axltest verify ...           the pre-commit gate set: every job, both
                                         trees, the quiet slot (axltest.runner.verify;
                                         verify.sh)
    scripts/axltest test ...             CTest tests: units, integration, pytest
                                         (axltest.runner.test; run-integration.sh)
    scripts/axltest select gates ...     which jobs and covering tests a change
                                         needs (which-gates.sh)
    scripts/axltest select affected ...  the tests a change reaches, by image
                                         bytes (affected-tests.py)
    scripts/axltest report MODE ...      render a ctest JUnit file (ctest-report.py)
    scripts/axltest covers PATH...       the tests that run a source file (select/covers.py)

Run as a FILE by scripts/axltest (a shell trampoline: its header says why
only it can keep Python's locale coercion out of the children), which hands
over the caller's PYTHONCOERCECLOCALE and the path it was run by; or as
`python3 -m axltest`, the same dispatcher, which cannot undo the coercion its
own interpreter already applied -- scripts/axltest is the byte-exact form.
Interpreter flags (-I, -E, -O, -W) reach only the -m form, the one whose
interpreter the caller starts.

os.path for the checkout's logical path: `..` taken lexically (normpath),
as bash's `cd` takes it, where Path.resolve() would follow links.
"""
from __future__ import annotations

import os
import signal
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

if __name__ == "__main__" and not __package__:
    # Run as a file (scripts/axltest): the package root on the path, in place
    # of this directory.
    sys.path[0] = str(Path(__file__).resolve().parents[2])

from axltest.runner import shell  # noqa: E402

# The path scripts/axltest was run by (its $0), handed over by it.
ARGV0 = "AXL_RUNNER_ARGV0"

USAGE = """usage: axltest verify [verify.sh's flags]
       axltest test [NAME...] [--kind unit,integration,pytest] [run-integration.sh's flags]
       axltest select gates [which-gates.sh's arguments]
       axltest select affected [affected-tests.py's arguments]
       axltest report runner|units|unjudged|verdict|verify ...
       axltest covers [--tree DIR] [--arch A] PATH...

  verify   the pre-commit gate set (verify.sh is `verify`); axltest.runner.verify's
           docstring is the contract
  test     run CTest tests -- unit binaries, integration and pytest tests --
           through one ctest call (run-integration.sh is `test --kind
           integration,pytest`); axltest.runner.test's docstring is the contract
  select   what a change reaches: `gates` (which-gates.sh), `affected`
           (affected-tests.py)
  report   render a ctest JUnit file (ctest-report.py)
  covers   the tests that run a source file: the preview's upper bound for it"""


def root_of(argv0: str | None) -> str:
    """The checkout the command works in: the one it was run from (logical,
    `cd "$(dirname "$0")/.." && pwd`), when that is a checkout of this
    command; else (no $0 -- `python3 -m axltest` -- or a link from outside,
    ~/bin/axltest) the checkout this code lives in."""
    if argv0:
        root = os.path.normpath(f"{shell.logical_dir(argv0)}/..")
        if shell.is_checkout(root):
            return root
    return shell.REAL_ROOT


def _front(run: Callable[[], int]) -> int:
    """A front end that traps signals (test, verify): its own guard turns a
    signal into its exit code; a FIRST one that lands after that guard --
    between its return and here -- is the same code, 128+N, never a
    traceback. Its traps are released last either way (release_traps), so
    nothing after can raise into one."""
    from axltest.runner import test as core
    try:
        try:
            return run()
        except core.Interrupted as e:
            return 128 + int(signal.Signals[f"SIG{e.args[0]}"])
    finally:
        core.release_traps()


def main(argv: Sequence[str]) -> int:
    """The command line @argv (subcommand first)."""
    shell.restore_coercion()
    root = root_of(os.environ.pop(ARGV0, None))
    if not argv:
        print(USAGE, file=sys.stderr)
        return 2
    if argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0
    cmd, rest = argv[0], list(argv[1:])
    if cmd == "test":
        from axltest.runner import test
        return _front(lambda: test.main(rest, root))
    if cmd == "verify":
        from axltest.runner import verify
        return _front(lambda: verify.main(rest, root))
    if cmd == "select" and rest[:1] == ["gates"]:
        # From the checkout's root, its logical path in PWD -- what the
        # which-gates.sh shim hands the same body.
        from axltest.runner.select import gates
        os.chdir(root)
        os.environ["PWD"] = root
        return gates.main(rest[1:])
    if cmd == "select" and rest[:1] == ["affected"]:
        from axltest.runner.select import affected
        return affected.main(rest[1:])
    if cmd == "covers":
        from axltest.runner.select import covers
        return covers.main(rest, root)
    if cmd == "report":
        from axltest.runner import report
        return report.main(rest)
    print(f"axltest: unknown command {' '.join(argv[:2])!r}\n{USAGE}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
