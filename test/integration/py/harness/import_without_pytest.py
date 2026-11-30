#!/usr/bin/env python3
"""Import modules with pytest made unimportable (harness/test_runner_imports.py).

    import_without_pytest.py MODULE...

Installs a sys.meta_path finder that refuses `pytest` and `_pytest` (and
their submodules), then imports each MODULE in order. Prints
`imported: MODULE` per success and exits 0; on the first ImportError prints
`ImportError: <message>` and exits 1. A tracked file rather than a
`python -c` string: the repo keeps no embedded Python.

test/integration/py is put on the import path, and so are the pool client and
the agent client (as conftest.py puts them), so a failure here is pytest's
and not a missing sibling's. Run it with `python3 -E` (no PYTHONPATH), never
`-I`: isolated mode also drops the user site-packages, where pytest is often
installed, and that would be a second block hiding whether this one works.
"""
from __future__ import annotations

import importlib
import sys
from collections.abc import Sequence
from importlib.abc import MetaPathFinder
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType

BLOCKED = ("pytest", "_pytest")
PY_DIR = Path(__file__).resolve().parent.parent


class BlockPytest(MetaPathFinder):
    """Refuses every module whose top-level package is in BLOCKED."""

    def find_spec(self, fullname: str, path: Sequence[str] | None,
                  target: ModuleType | None = None) -> ModuleSpec | None:
        if fullname.partition(".")[0] in BLOCKED:
            raise ImportError(f"{fullname} is blocked", name=fullname)
        return None


def main(modules: Sequence[str]) -> int:
    for p in (PY_DIR, PY_DIR.parent.parent / "pool", PY_DIR.parent / "lib"):
        sys.path.insert(0, str(p))
    sys.meta_path.insert(0, BlockPytest())
    for name in modules:
        try:
            importlib.import_module(name)
        except ImportError as e:
            print(f"ImportError: {e}")
            return 1
        print(f"imported: {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
