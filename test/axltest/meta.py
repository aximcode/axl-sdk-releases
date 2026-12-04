"""THE test-meta parser: an integration test's `# test-meta:` header.

Standard library only -- the runner imports it where pytest is absent. It
answers exactly as `test_meta_field` in test/integration/lib/discover.sh
does, field for field and default for default (harness/test_meta.py holds the
two equal over every test-*.sh in the tree, by asking bash).

The rules:

- **The header, not the file.** Only the contiguous block at the top counts:
  lines that are empty, whitespace, or (after optional whitespace) begin with
  `#`. The first other line -- the first line of code -- ends it. A
  `# test-meta:` line in a heredoc further down (a fixture script the test
  writes) is a ghost and supplies nothing: read whole-file, a ghost
  `local-only=1` drops the real test out of CI selection silently
  (docs/AXL-Test-Runner-Port-Design.md §6 S3).
- **A header line** starts exactly `# test-meta:` (no leading space, one
  space after `#`). Every such line in the block is read, not only the first.
- **A field** is `NAME=VALUE`, preceded by start of line or whitespace (so
  `est` is not the `est=` inside `builds=manifest=1,est=3`), and its value is
  every character up to the next SPACE -- a tab or a carriage return is part
  of the value, as bash's `[^ ]+` has it. An empty value (`needs=`) or a
  name with no `=` is no value at all.
- **The first header line naming a field wins**; later lines are not read
  for it.
- **Unknown fields are ignored** -- nothing here validates the header;
  `discover.sh --lint` (gate.check-test-meta) does.
- **A field with no value takes its default**: `arch` x64, `est` 20,
  `cpu` 1, `local-only` 0, everything else the empty string. A file that is
  missing, unreadable or not a regular file has every default.
- **Values are strings, unvalidated**, as bash returns them: `cpu=x` is
  "x". Range and form checks (test_meta_cpu_bad, test_meta_arch_bad) are the
  lint's, and a consumer's.
- The file is read as bash's `read` reads it: lines split on newline only,
  a last line without one still read, NUL bytes dropped.

`guest_none_reason` reads the header's `# guest=none: <why>` comment from the
same block, as `test_meta_guest_none_reason` does.

`is_test_name` is discovery's NAME rule, `discover_is_test_name`: the one
question a caller that lists covering files asks without reading a header.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

# Every field discover.sh reads, in header order, and the TestMeta attribute
# each lands in. `build-backend` is retired (5.0.0): parsed only so the lint
# can refuse it.
ATTRS: dict[str, str] = {
    "arch": "arch",
    "needs": "needs",
    "est": "est",
    "cpu": "cpu",
    "local-only": "local_only",
    "builds": "builds",
    "guest": "guest",
    "leases": "leases",
    "size-gate": "size_gate",
    "size-gate-paths": "size_gate_paths",
    "size-gate-exclude": "size_gate_exclude",
    "build-backend": "build_backend",
}

# test_meta_get's `case` of defaults; any other field defaults to "".
DEFAULTS: dict[str, str] = {"arch": "x64", "est": "20", "cpu": "1", "local-only": "0"}

PREFIX = "# test-meta:"

# bash's [[:space:]] in the C class: space, \t, \n, \v, \f, \r.
_SPACE = " \t\n\v\f\r"
_HEADER_LINE = re.compile(rf"[{_SPACE}]*(?:#|\Z)")
_GUEST_NONE = re.compile(rf"#[{_SPACE}]*guest=none:[{_SPACE}]*(.*[^{_SPACE}])[{_SPACE}]*\Z")
_NAME = re.compile(r"[a-z][a-z0-9-]*\Z")
# discover_is_test_name's `case` patterns.
_TEST_NAME = re.compile(r"test-.*\.sh", re.S)
_SELFTEST = re.compile(r"test-.*-selftest\.sh", re.S)


@dataclass(frozen=True)
class TestMeta:
    """One test's header, every field as discover.sh answers it (default
    included). The field docs are discover.sh's header comment."""

    __test__: ClassVar[bool] = False  # a class named Test*, not a pytest test class

    arch: str
    needs: str
    est: str
    cpu: str
    local_only: str
    builds: str
    guest: str
    leases: str
    size_gate: str
    size_gate_paths: str
    size_gate_exclude: str
    build_backend: str
    guest_none_reason: str


def header(path: Path) -> list[str]:
    """The header block's lines (newline stripped, NULs dropped), or [] for a
    file that is missing, unreadable or not a regular file."""
    if not path.is_file() or not os.access(path, os.R_OK):
        return []
    try:
        data = path.read_bytes()
    except OSError:
        return []
    lines = data.replace(b"\0", b"").decode("utf-8", errors="surrogateescape").split("\n")
    if lines[-1] == "":
        lines.pop()          # the empty "line" after a final newline: bash reads none
    block: list[str] = []
    for line in lines:
        if not _HEADER_LINE.match(line):
            break
        block.append(line)
    return block


def _value(block: list[str], name: str) -> str:
    if not _NAME.match(name):
        raise ValueError(f"not a test-meta field name: {name!r}")
    want = re.compile(rf"(?:^|[{_SPACE}]){re.escape(name)}=([^ ]+)")
    for line in block:
        if line.startswith(PREFIX):
            m = want.search(line)
            if m:
                return m.group(1)
    return DEFAULTS.get(name, "")


def field(path: Path, name: str) -> str:
    """One field's value, or its default: `test_meta_field <path> <name>`.

    Any name may be asked (an unknown one defaults to ""), but it must look
    like a field name -- bash builds its regex from the name unescaped, so a
    `.` or `+` there asks a different question; this refuses it instead.

    Raises:
        ValueError: @name is not lower-case letters, digits and dashes.
    """
    return _value(header(path), name)


def guest_none_reason(path: Path) -> str:
    """The text of the header's first `# guest=none: <why>` comment, trimmed,
    or ""."""
    return _reason(header(path))


def _reason(block: list[str]) -> str:
    for line in block:
        m = _GUEST_NONE.match(line)
        if m:
            return m.group(1)
    return ""


def parse(path: Path) -> TestMeta:
    """Every field of @path's header, read once."""
    block = header(path)
    values = {attr: _value(block, name) for name, attr in ATTRS.items()}
    return TestMeta(**values, guest_none_reason=_reason(block))


def is_test_name(path: str) -> bool:
    """`discover_is_test_name`: does the NAME alone make a runnable
    integration test? `test-*.sh`, but not test-axl.sh (verify.sh's), not
    test-all.sh, not a `*-selftest.sh` (scripts/run-selftests.sh's); and a
    path must sit directly in test/integration (lib/test-cache.sh is a
    helper). A bare name has no directory to judge. A string, not a Path:
    the rule is about the spelling, which a Path would normalise."""
    base = path.rsplit("/", 1)[-1]
    if "/" in path:
        d = path.rsplit("/", 1)[0]
        if d != "test/integration" and not d.endswith("/test/integration"):
            return False
    if base in ("test-axl.sh", "test-all.sh") or _SELFTEST.fullmatch(base):
        return False
    return bool(_TEST_NAME.fullmatch(base))

