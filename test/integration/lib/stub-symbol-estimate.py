#!/usr/bin/env python3
"""stub-symbol-estimate.py -- a stand-in for scripts/symbol-estimate.py.

test-select-characterise-selftest.sh links this into a stub repo as
scripts/symbol-estimate.py, so which-gates.sh's three renderings of the
estimate can be pinned. It appends its argv to $WG_EST_LOG, prints
$WG_EST_OUT (default "unavailable: stub") and exits $WG_EST_RC (default 3).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    """Log the arguments, print the chosen output, return the chosen status."""
    log = Path(os.environ["WG_EST_LOG"])
    with log.open("a", encoding="utf-8") as f:
        f.write(" ".join(argv) + "\n")
    sys.stdout.write(os.environ.get("WG_EST_OUT", "unavailable: stub"))
    return int(os.environ.get("WG_EST_RC", "3"))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
