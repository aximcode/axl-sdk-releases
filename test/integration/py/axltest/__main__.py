"""`python3 -m axltest ...`: the same command as scripts/axltest
(axltest.runner.__main__ is the one dispatcher). Under a C locale this
interpreter has already coerced LC_CTYPE to C.UTF-8 for its children (PEP
538); scripts/axltest, which starts Python itself, is the byte-exact form."""
from __future__ import annotations

import sys

from axltest.runner.__main__ import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
