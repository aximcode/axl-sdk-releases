#!/usr/bin/env python3
"""The pool socket every client in this tree defaults to: its ONE definition.

Every reader asks this file -- the client (`default_socket`), axltest, the
CTest registration, run-integration.sh and the shell helper
`axl_pool_default_socket` (scripts/axl-common.sh) -- so moving the tree to
another pool service is the one line DEFAULT_SOCKET_REL
(docs/AXL-Test-Phase2-Design.md §4.5.1); it moved to axlvmpool's at the P7
cutover. A per-run choice of pool is AXL_IT_POOL=PATH (or a client's own
--socket), not this.

STDLIB ONLY, and nothing else of the poolclient package: `python3 -P
defaults.py socket` prints the path without importing the package (a CMake
execute_process and a shell helper call it on every run).

AXL_POOL_DEFAULT_SOCK, an ABSOLUTE socket path, overrides the definition:
the seam a self-test points at a socket of its own instead of rebuilding the
path. A relative one is refused, not resolved: each reader runs from its own
working directory, so a relative path would name a different socket to each.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

DEFAULT_SOCKET_REL = "axlvmpool/pool.sock"   # under $XDG_RUNTIME_DIR: the clients' default (P7)
OVERRIDE_ENV = "AXL_POOL_DEFAULT_SOCK"
EXIT_USAGE = 2


def default_socket() -> Path:
    """$AXL_POOL_DEFAULT_SOCK when set, else DEFAULT_SOCKET_REL under
    $XDG_RUNTIME_DIR (/run/user/<uid> when a CI job's environment lacks it).
    Raises ValueError for a relative override."""
    over = os.environ.get(OVERRIDE_ENV, "")
    if over:
        if not over.startswith("/"):
            raise ValueError(f"{OVERRIDE_ENV}={over}: not an absolute path")
        return Path(over)
    return _runtime_dir() / DEFAULT_SOCKET_REL


def _runtime_dir() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")


def main(argv: list[str]) -> int:
    """`defaults.py socket`: print default_socket()."""
    if argv != ["socket"]:
        print("usage: defaults.py socket", file=sys.stderr)
        return EXIT_USAGE
    try:
        print(default_socket())
    except ValueError as e:
        print(f"defaults.py: {e}", file=sys.stderr)
        return EXIT_USAGE
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
