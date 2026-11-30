"""The pytest root of the integration tests written in Python (axltest).

Puts the pool client (test/pool) and the agent client (test/integration/lib)
on the import path and loads the axltest plugin, for every way pytest is run
here: by hand from this directory or the checkout's root, or by CTest.
"""
from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
for _p in (_HERE.parent.parent / "pool", _HERE.parent / "lib"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytest_plugins = ("axltest.plugin", "pytester")
