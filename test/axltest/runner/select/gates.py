#!/usr/bin/env python3
"""which-gates: read a change, print the gates and tests it reaches. PRINTS,
NEVER RUNS. Standard library only.

The port of scripts/which-gates.sh (docs/AXL-Test-Runner-Port-Design.md §7
P3), which is now its shim: `exec python3 -X utf8 <this file> "$@"` after the
shell's own `cd` to the repository root. What the command does, and why, is
that shim's header comment -- which is also `--help`'s text, read from it, so
there is one copy. The behaviour is the shell's, byte for byte, but for the
§6 fixes P6 made, each its own commit (the design's §14; the parity corpus
marks each row one changes): S1 (a fixture source routes lint), S2 (the test
infrastructure routes the gates that read it; the runner routes every job),
S4 (the tree's own ctest lists it, through runner.tree's one lister) and S5
(the change set is read --no-renames, as affected-tests reads it).

How it stays byte-identical, where a straight translation would not:

- **ORDER follows the caller's LC_COLLATE, as sort(1) does** (§5 trap 8).
  Every `sort` and `sort -u` of the shell is `sort_lines` / `sort_unique`:
  glibc's own strcoll (Python's locale.strcoll, wcscoll underneath) with
  sort(1)'s last-resort byte comparison, and, for `-u`, the first of each run
  that strcoll calls EQUAL. Not locale.strxfrm: glibc's strxfrm disagrees
  with its strcoll at the fourth level (`1-1a+/` against `1_/1/a`), and sort
  uses strcoll. A locale that is not installed falls back to C, as sort's
  does; under C (or POSIX) the order is the bytes'.
- **Everything else is byte semantics -- the C locale's**, whatever the
  caller's: the removed-strings regex, grep -w's word characters,
  `[[:space:]]`, `${#b}`. For ASCII text that is every locale's answer. For
  NON-ASCII text under a UTF-8 locale it is not, and cannot cheaply be: GNU
  grep's `[A-Za-z]` there is glibc's collation-sequence range (911 code
  points for A-Z, so `"xébcdefgh"` is a removed string to grep and not to
  this), its `\\w` is iswalnum (about 3,000 code points away from
  str.isalnum), and a line that is not valid UTF-8 is dropped by grep with a
  `binary file matches` notice. Those need non-ASCII bytes in a changed
  path, beside a path in a test, or in a removed quoted string -- this
  repository's paths are ASCII, and gate.check-ascii keeps emitted strings
  ASCII.
- **Output is bytes**: every external byte (argv, git, files, ctest, jq,
  symbol-estimate.py) is carried as UTF-8 with surrogateescape and written
  back the same way, so the output is the shell's bytes in any locale.
- **The external tools are the shell's**: git, the tree's ctest (its
  CMakeCache.txt's, run as runner.tree lists: §6 S4), jq (a jq that fails is `unlisted=`, as a test pins), bash for
  scripts/axl-cmake-pin.sh's `axl_use_pinned_cmake` (the repository's own
  helper, which a stub repository replaces), python3 for
  scripts/symbol-estimate.py.
- **test-meta and discovery's name rule** are axltest.meta's, held equal to
  lib/discover.sh by harness/test_meta.py -- this checkout's, not the
  discover.sh of the root it runs in (a stub repository links the real one).

Known differences, all off any path a user takes (an independent review
found them; harness/test_runner_select_gates.py holds the rest equal):
a changed path that starts with `-` (bash's basename took it for an option
and said so); a NUL byte in a diff line (grep stopped reading as binary); the
wording of a failure inside the pin helper (`bash: line 1:` for the shell's
own line number) or of a tool that is not installed; a SIGPIPE ignored by
the caller (this process dies of a closed stdout; bash wrote errors and went
on); the text of another write error; bundles nested inside bundles (bash
collapsed them in hash order); extended globs and `[[:class:]]` in a
size-gate-exclude=; NULs a tool printed (bash warned that it dropped them).
"""
from __future__ import annotations

import sys
from pathlib import Path

if __name__ == "__main__":
    # Run as a script (the shim): the package root on the path, in place of
    # this directory.
    sys.path[0] = str(Path(__file__).resolve().parents[3])

import functools
import glob
import importlib.util
import locale
import os
import re
import signal
import stat
import subprocess
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field

from axltest import meta
from axltest.runner import shell, tree as treelib
from axltest.runner.select import layout
from axltest.runner.shell import captured as _captured
from axltest.runner.shell import dec as _dec
from axltest.runner.shell import enc as _enc

# The repository this file belongs to (its shim's, and --help's source).
REPO = Path(__file__).resolve().parents[4]
SHIM = REPO / "scripts" / "which-gates.sh"

ALL_JOBS = "x64,aa64,lint,gates,imggates,qloop,docs"
GATE_REGISTRATION = "cmake/AxlIntegrationTests.cmake.in"
SYMBOL_ESTIMATE = "scripts/symbol-estimate.py"
PIN_SCRIPT = "scripts/axl-cmake-pin.sh"

# A path that can reach a pytest test (or the tree listing at all).
_REACH = re.compile(r"(tools/|src/|include/axl/|deps/|cmake/|(.*/)?CMakeLists\.txt$)")


def _reaches_pytest(f: str) -> bool:
    """Can a change to @f reach a pytest test (or the tree listing at all)?"""
    return bool(_REACH.match(f)) or layout.in_py_tree(f)
# The removed-strings check's string: a quote, a letter, six or more of the
# class, a quote. Bytes: the C locale's classes (the module docstring).
_REMOVED = re.compile(rb'"[A-Za-z][A-Za-z0-9 :._/+-]{6,}"')
_COMMENT = re.compile(rb"[ \t\n\v\f\r]*#")
_SIZE_GATE_LINE = re.compile(rb"^# test-meta:.*[ \t\v\f\r]size-gate=", re.M)
_WORD = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_")

# The listing, as jq reads it: one `name<TAB>label,label...` line per test.
_JQ_FILTER = ('.tests[] | [.name, ([.properties[]? | select(.name == "LABELS")'
              ' | .value[]] | join(","))] | @tsv')

# The case arms of the classification, in the shell's order (every arm is
# `;;&`: a path may set several).
_QLOOP = ("src/loop/*", "src/backend/native/axl-backend-native-event.c",
          "src/backend/native/axl-backend-native.c", "src/backend/axl-backend.h",
          "include/uefi/axl-uefi-extra.h", "src/util/axl-time.c",
          "test/loop/axl-test-loop.c", "test/axl-test.h")
_SHELL = ("scripts/axl", "scripts/axl-cc", "scripts/axl-c++", "scripts/install.sh",
          "scripts/install-toolchain.sh", "scripts/axl-prune.sh", "packaging/install.sh",
          "scripts/*.sh")
_BUILD = ("CMakeLists.txt", "*/CMakeLists.txt", "CMakePresets.json", "cmake/*")
_NOT_THE_BUILD = ("sdk/examples/*", "deps/*/*")
# THE RUNNER (§6 S2, extended): axltest.runner, the package __init__ every
# import of it runs, the test-meta parser its selection reads, and the shims
# that exec it. It runs every job verify runs, so a change to it routes every
# job -- it left scripts/ in the port, and with it the routing a harness
# change has (it once routed nothing: verify --affected ran no lint, gate or
# qloop for it).
_RUNNER = ("test/axltest/runner/*", "test/axltest/__init__.py",
           "test/axltest/meta.py", "scripts/axltest", "scripts/verify.sh",
           "scripts/which-gates.sh", "scripts/affected-tests.py", "scripts/ctest-report.py",
           "test/integration/run-integration.sh",
           # ...and the selector's own readers, which decide what is selected
           # as the runner does (the review's M1).
           "scripts/test-images.py", "scripts/image-manifest.py",
           "test/integration/lib/test-cache.sh", "test/integration/lib/build-products.sh",
           # the key's readers test-cache.sh runs and the selector imports,
           # and the staging parser test-images.py imports
           "scripts/axl_cache_keys.py", "scripts/axl_test_inputs.py")
# TEST INFRASTRUCTURE the gates READ (§6 S2): check-test-meta, -test-inputs,
# -exit-trap, -pipefail-sigpipe and -test-est read the test scripts and their
# helpers, check-size-gate-paths (an artifact gate) a test's size-gate-paths=.
_TEST_INFRA = ("test/integration/*.sh", "test/integration/lib/*", "test/pool/*")
# A FIXTURE SOURCE beside the tests (§6 S1): lint lints it; the image built
# from it is judged by its bytes, so it is no harness.
_FIXTURE_SRC = ("test/integration/*.c", "test/integration/*.cpp", "test/integration/*.h")

_DROP_EXPLANATION = (
    "discovery does not select them: a lib/ or fixture",
    "helper is not a test; a *-selftest.sh belongs to scripts/run-selftests.sh;",
    "test-axl.sh is verify.sh's; and an arch= or local-only= gate can exclude",
    "one for this run only (an arch=none test runs in the x64 tree only).",
)
_NOTHING_MD = (
    "    (nothing — no docs/sphinx/*.rst includes this file, so the docs",
    "     job cannot see it and --only=docs would run Sphinx over content",
    "     it does not read. NOTE what it DOES include: the root README.md,",
    "     src/*/README.md, and twelve docs/*.md such as AXL-Design.md and",
    "     ROADMAP.md — those DO get --only=docs, and this line is not about",
    "     them. Read yours yourself; that is the only review prose gets.)",
)


# ---------------------------------------------------------------------------
# Bytes, lines and order, as the shell has them
# ---------------------------------------------------------------------------

def _lines(text: str) -> list[str]:
    """The lines `printf '%s' "$text" | cmd` gives cmd: no line for a final
    newline, none at all for an empty text."""
    if not text:
        return []
    parts = text.split("\n")
    if parts[-1] == "":
        parts.pop()
    return parts


def _strcoll_order(a: str, b: str) -> int:
    c = locale.strcoll(a, b)
    if c:
        return c
    ab, bb = _enc(a), _enc(b)
    return (ab > bb) - (ab < bb)


class Collation:
    """sort(1)'s order under the caller's LC_COLLATE (the module docstring)."""

    def __init__(self) -> None:
        # sort(1) calls setlocale(LC_ALL, ""), which fails WHOLE when any
        # category names a locale that is not installed (an ssh-forwarded
        # LC_CTYPE=UTF-8): it then sorts in C order, whatever LC_COLLATE says.
        try:
            locale.setlocale(locale.LC_ALL, "")
            name = locale.setlocale(locale.LC_COLLATE)
        except locale.Error:
            name = locale.setlocale(locale.LC_COLLATE, "C")
        self.bytewise = name in ("C", "POSIX")

    def sort_lines(self, lines: Iterable[str]) -> list[str]:
        """`sort`: strcoll, ties broken by the bytes."""
        if self.bytewise:
            return sorted(lines, key=_enc)
        return sorted(lines, key=functools.cmp_to_key(_strcoll_order))

    def sort_unique(self, lines: Iterable[str]) -> list[str]:
        """`sort -u`: the first line of each run strcoll calls equal."""
        if self.bytewise:
            return sorted(set(lines), key=_enc)
        out: list[str] = []
        for s in sorted(lines, key=functools.cmp_to_key(locale.strcoll)):
            if not out or locale.strcoll(out[-1], s) != 0:
                out.append(s)
        return out


class Output:
    """stdout and stderr as bytes, written straight to fds 1 and 2 (the
    shell's echo is a write(2)), so lines interleave with each other and with
    a child's stderr as the shell's do, and nothing is left buffered to fail
    at exit."""

    def out(self, *lines: str) -> None:
        """Lines to stdout. A reader that went away ends the process by
        SIGPIPE, as it ended the shell; any other write error is said and
        the run goes on, as the shell's echo did (no traceback)."""
        try:
            _write_all(1, b"".join(_enc(line) + b"\n" for line in lines))
        except BrokenPipeError:
            signal.signal(signal.SIGPIPE, signal.SIG_DFL)
            os.kill(os.getpid(), signal.SIGPIPE)
        except OSError as e:
            self.err(f"which-gates: write error: {e.strerror}")

    def err(self, *lines: str) -> None:
        """Lines to stderr."""
        try:
            _write_all(2, b"".join(_enc(line) + b"\n" for line in lines))
        except OSError:
            pass


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]


def _run(argv: Sequence[str], *, stdout: int | None = subprocess.PIPE,
         stderr: int | None = None, input_: bytes | None = None,
         env: dict[str, str] | None = None) -> tuple[int, bytes]:
    """Run a command as the shell would: its status (127 when it cannot be
    found, 126 when it cannot be run, 128+N for a signal) and its stdout."""
    try:
        r = subprocess.run(list(argv), stdout=stdout, stderr=stderr, input=input_,
                           env=env, check=False)
    except FileNotFoundError:
        return 127, b""
    except PermissionError:
        return 126, b""
    rc = shell.status(r.returncode)
    out: bytes = r.stdout if stdout == subprocess.PIPE else b""
    return rc, out


# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------

def _case(path: str, *patterns: str) -> bool:
    """A bash `case` arm of literal-and-`*` patterns: `*` crosses `/`."""
    return any(_glob(p).fullmatch(path) for p in patterns)


@functools.lru_cache(maxsize=None)
def _glob(pattern: str) -> re.Pattern[str]:
    """A bash pattern (`*`, `?`, `[...]` with `!`/`^`, backslash quoting) as
    a regex. Extended globs and `[[:class:]]` are not translated: no
    size-gate-exclude= in the tree uses one."""
    out: list[str] = []
    i, n = 0, len(pattern)
    while i < n:
        c = pattern[i]
        if c == "\\" and i + 1 < n:
            out.append(re.escape(pattern[i + 1]))
            i += 2
            continue
        if c == "*":
            out.append(".*")
        elif c == "?":
            out.append(".")
        elif c == "[":
            j = i + 1
            neg = j < n and pattern[j] in "!^"
            if neg:
                j += 1
            k = j + 1 if j < n and pattern[j] == "]" else j
            while k < n and pattern[k] != "]":
                k += 1
            if k >= n:
                out.append(re.escape(c))
            else:
                body = "".join("\\" + ch if ch in "\\[]^" else ch for ch in pattern[j:k])
                out.append(f"[{'^' if neg else ''}{body}]")
                i = k + 1
                continue
        else:
            out.append(re.escape(c))
        i += 1
    return re.compile("".join(out), re.S)


def _basename(p: str) -> str:
    """basename(1)."""
    if not p:
        return ""
    s = p.rstrip("/")
    return s.rsplit("/", 1)[-1] if s else "/"


def _csv_lines(value: str) -> list[str]:
    """discover_csv_lines: the comma list's items, empty ones dropped."""
    return [v for v in value.split(",") if v]


def size_gate_routes(script: str, path: str) -> bool:
    """discover.sh's size_gate_routes: under a size-gate-paths= prefix and not
    matched by a size-gate-exclude= glob."""
    sp = Path(script)
    if not any(path.startswith(p) for p in _csv_lines(meta.field(sp, "size-gate-paths"))):
        return False
    return not any(_glob(g).fullmatch(path)
                   for g in _csv_lines(meta.field(sp, "size-gate-exclude")))


# ---------------------------------------------------------------------------
# grep -r, as the covering lookup uses it
# ---------------------------------------------------------------------------

class Tree:
    """The regular files under one directory, as `grep -r DIR/` reads them:
    every file, hidden ones too, symbolic links below the top not followed,
    an unreadable one skipped. Read once, on first use."""

    def __init__(self, top: str, keep: Callable[[str], bool] | None = None) -> None:
        self.top = top
        self.keep = keep
        self._files: dict[str, bytes] | None = None

    def files(self) -> dict[str, bytes]:
        """Path (as grep prints it) -> contents."""
        if self._files is None:
            self._files = {}
            for root, _dirs, names in os.walk(self.top):
                for name in names:
                    p = os.path.join(root, name)
                    if self.keep is not None and not self.keep(p):
                        continue
                    try:
                        st = os.lstat(p)
                        if not stat.S_ISREG(st.st_mode):
                            continue
                        with open(p, "rb") as f:
                            self._files[p] = f.read()
                    except OSError:
                        continue
        return self._files

    def names_fixed(self, needle: str) -> list[str]:
        """`grep -rlF -- NEEDLE TOP`."""
        nb = _enc(needle)
        return [p for p, data in self.files().items() if nb in data]

    def names_word(self, needle: str) -> list[str]:
        """`grep -rlwF -- NEEDLE TOP`."""
        nb = _enc(needle)
        return [p for p, data in self.files().items() if _has_word(data, nb)]


def _has_word(data: bytes, needle: bytes) -> bool:
    """grep -wF: an occurrence with no word byte on either side."""
    if not needle:
        return False
    i = data.find(needle)
    while i >= 0:
        j = i + len(needle)
        if (i == 0 or data[i - 1] not in _WORD) and (j == len(data) or data[j] not in _WORD):
            return True
        i = data.find(needle, i + 1)
    return False


def _uncommented_lines(data: bytes, match: Callable[[bytes], bool]) -> int:
    """`grep [-w]F -- X FILE | grep -cv '^[[:space:]]*#'`. A file grep calls
    binary (a NUL) prints no lines."""
    if b"\0" in data:
        return 0
    lines = data.split(b"\n")
    if lines[-1] == b"":
        lines.pop()
    return sum(1 for line in lines if match(line) and not _COMMENT.match(line))


# ---------------------------------------------------------------------------
# The CTest names (`_ct_arch`)
# ---------------------------------------------------------------------------

@dataclass
class Listing:
    """One arch's picked CTest names, and the trees that could not list."""
    picked: dict[str, set[str]] = field(default_factory=lambda: {"X64": set(), "AARCH64": set()})
    unlisted: list[str] = field(default_factory=lambda: [])


def _label_table(tsv: str) -> dict[str, str]:
    """`while IFS=$'\\t' read -r n l; do lab[$n]=",$l,"`: tabs are IFS
    whitespace, so edge tabs are trimmed and a run of them is one split."""
    lab: dict[str, str] = {}
    for line in tsv.split("\n"):
        line = line.strip("\t")
        n, _, rest = line.partition("\t")
        if n:
            lab[n] = f",{rest.lstrip(chr(9))},"
    return lab


def _ct_arch(arch: str, files: list[str], covering: list[str], listing: Listing,
             out: Output) -> None:
    picked = listing.picked[arch]
    tree = f"build/{'x64' if arch == 'X64' else 'aa64'}-debug"
    if not os.path.isfile(f"{tree}/CTestTestfile.cmake"):
        listing.unlisted.append(f"{arch} ({tree} is not configured)")
        return
    # ONE lister (§6 S4): the ctest that configured the tree, never the
    # PATH's.
    ctest = treelib.cache_value(Path(tree), "CMAKE_CTEST_COMMAND")
    if ctest is None:
        listing.unlisted.append(f"{arch} ({tree} names no ctest: its CMakeCache.txt has no "
                                f"CMAKE_CTEST_COMMAND)")
        return
    jx = shell.mktemp("-t", "axl-wg-junit.XXXXXXXX")   # its own complaint on stderr
    if jx is None:
        listing.unlisted.append(f"{arch} (mktemp failed)")
        return
    # The real tree, whatever this process carries (a stub AXL_IT_DIR would
    # list stubs); the pool off, so a listing asks no service and holds what
    # it holds whatever the caller's AXL_IT_POOL. Its own JUnit file: a
    # listing must not overwrite the tree's last report.
    rc, raw = _run([*treelib.lister_argv(Path(ctest), Path(tree)), "--output-junit", jx],
                   stderr=subprocess.DEVNULL, env=treelib.selection_env())
    try:
        os.unlink(jx)
    except OSError:
        pass
    if rc != 0:
        listing.unlisted.append(f"{arch} (ctest -N on {tree} failed, exit {rc})")
        return
    jrc, tsv = _run(["jq", "-r", _JQ_FILTER], input_=_enc(_captured(raw)) + b"\n",
                    stderr=subprocess.DEVNULL)
    if jrc != 0:
        listing.unlisted.append(f"{arch} (the listing of {tree} could not be read)")
        return
    lab = _label_table(_captured(tsv))
    # The bash covering tests this tree registers.
    for f in covering:
        b = f.rsplit("/", 1)[-1]
        if _case(b, "test-*.sh") and f"integration.{b[:-3]}" in lab:
            picked.add(f"integration.{b[:-3]}")
    # The pytest tests.
    reach = any(_reaches_pytest(f) for f in files)
    if "pytest.discovery-failed" in lab and reach:
        listing.unlisted.append(f"{arch} (its pytest registration failed: pytest.discovery-failed)")
        return
    every = False
    for f in files:
        if _case(f, "cmake/*", "CMakeLists.txt", "*/CMakeLists.txt"):
            every = True
        elif layout.in_py_tree(f) and f.endswith(".md"):
            pass
        elif layout.in_py_tree(f):
            name = f"pytest.{f[len(layout.PY_ROOT):]}"
            if name in lab:
                picked.add(name)
            else:
                every = True
        elif _case(f, "tools/agent*"):
            picked.update(n for n, ls in lab.items() if ",case," in ls and ",guest:" in ls)
        elif _case(f, "tools/*"):
            t = f[len("tools/"):].split("/", 1)[0]
            t = t[:-2] if t.endswith(".c") else t
            picked.update(n for n, ls in lab.items() if ",case," in ls and f",tool:{t}," in ls)
        elif _case(f, "src/*", "include/axl/*", "deps/*"):
            m = f[len("src/"):].split("/", 1)[0] if f.startswith("src/") else ""
            # Every image a case runs links libaxl: a tool's, or a build-root
            # image's (a self-test, a fixture: image_case).
            picked.update(n for n, ls in lab.items() if ",case," in ls and (
                ",tool:" in ls or ",image:" in ls or (m != "" and f",module:{m}," in ls)))
    # pytest.unavailable stands for every pytest test this tree could not
    # register: named whenever one would be.
    if "pytest.unavailable" in lab and reach:
        picked.add("pytest.unavailable")
    if every:
        picked.update(n for n, ls in lab.items() if n.startswith("pytest.") and ",pytest," in ls)
    # A file all of whose nodes are reached: its bundle.
    for b, ls in lab.items():
        if ",bundle," not in ls:
            continue
        nodes = [n for n in lab if n.startswith(f"{b}::")]
        if not nodes or any(n not in picked for n in nodes):
            continue
        picked.difference_update([n for n in picked if n.startswith(f"{b}::")])
        picked.add(b)


def _pin_error() -> str | None:
    """None when axl_use_pinned_cmake succeeds, else the last line of what it
    said. The shell ran it in a command substitution, so the PATH it sets
    never reached the listing (which runs the tree's own ctest, §6 S4): only
    its verdict, and its install, count."""
    # BASH_ENV unset: the shell read it once, at its own start.
    env = {k: v for k, v in os.environ.items() if k != "BASH_ENV"}
    rc, said = _run(["bash", "-c", "set -uo pipefail; source " + PIN_SCRIPT
                     + "; axl_use_pinned_cmake 2>&1 >/dev/null"], env=env)
    if rc == 0:
        return None
    return _captured(said).split("\n")[-1]


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------

def _help() -> list[str]:
    """The shim's header comment, `# ` stripped (the shell's awk)."""
    try:
        text = _dec(SHIM.read_bytes())
    except OSError:
        return []
    out: list[str] = []
    for line in _lines(text)[1:]:
        if not line.startswith("#"):
            break
        out.append(line[2:] if line.startswith("# ") else line[1:])
    return out


def _gate_calls() -> str:
    """The text of every `_axl_gate(...)` call in the gate registration
    (calls span lines; collected up to the paren that closes each)."""
    if not os.access(GATE_REGISTRATION, os.R_OK):
        return ""
    try:
        text = _dec(Path(GATE_REGISTRATION).read_bytes())
    except OSError:
        return ""
    kept: list[str] = []
    on, depth = False, 0
    for line in _lines(text):
        if "_axl_gate(" in line and "macro(_axl_gate" not in line:
            on, depth = True, 0
        if on:
            kept.append(line)
            depth += line.count("(") - line.count(")")
            if depth <= 0:
                on = False
    return "\n".join(kept)


def _git_lines(*argv: str) -> bytes:
    _rc, raw = _run(["git", *argv])
    return raw


@dataclass
class Classified:
    """What the classification found."""
    want_docs: bool = False
    want_lint_make: bool = False
    want_gates: bool = False
    want_full_verify: bool = False
    want_code: bool = False
    want_qloop: bool = False
    want_gates_job: bool = False
    note_ci: bool = False
    note_release: bool = False
    changed_shell: bool = False
    changed_c: bool = False
    changed_md: bool = False
    covering: list[str] = field(default_factory=lambda: [])
    vague: list[str] = field(default_factory=lambda: [])
    affected_src: list[str] = field(default_factory=lambda: [])
    sized: list[str] = field(default_factory=lambda: [])


@functools.lru_cache(maxsize=1)
def _is_shell() -> Callable[[str, bytes], bool]:
    """The shell gates' own predicate (scripts/axl_shell_lex.py is_shell:
    `*.sh`, or a #! line that runs bash or sh), from this checkout --
    asked, never copied. Standard library only."""
    mod = sys.modules.get("axl_shell_lex")
    if mod is None:
        path = REPO / "scripts" / "axl_shell_lex.py"
        spec = importlib.util.spec_from_file_location("axl_shell_lex", path)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load {path}")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["axl_shell_lex"] = mod   # its dataclasses look it up
        spec.loader.exec_module(mod)
    fn: Callable[[str, bytes], bool] = mod.is_shell
    return fn


def _head(path: str) -> bytes:
    """A file's first line, as the shell gates read it (b"" when there is
    none to read: a deleted or missing path is judged by its name)."""
    try:
        with open(path, "rb") as fh:
            return fh.readline(256)
    except OSError:
        return b""


def _classify(files: list[str], gate_calls: str, test_tree: Tree, sphinx: Tree) -> Classified:
    c = Classified()
    for raw in files:
        f = raw.strip(" \t")      # `while read -r f`: default IFS trims
        if not f:
            continue
        if _case(f, "docs/sphinx/*", "include/axl/*.h", "include/axl/*.hpp"):
            c.want_docs = True
        if _case(f, "*.md"):
            c.changed_md = True
        if _case(f, "src/*", "include/*", "tools/*", "sdk/examples/*") or layout.is_unit_c(f):
            c.want_code = c.want_full_verify = c.changed_c = True
        if _case(f, "src/*", "include/*", "tools/*") or layout.is_unit_c(f):
            c.affected_src.append(f)
        if _case(f, "scripts/*.py"):
            c.want_lint_make = True
        if _case(f, *_RUNNER):
            c.want_full_verify = True
        if _case(f, *_TEST_INFRA):
            c.want_gates = True
        # A fixture source (§6 S1): lint lints test/integration/*.c.
        if _case(f, *_FIXTURE_SRC):
            c.want_lint_make = True
        # EVERY tracked shell file and every .py, wherever it is (Mike,
        # 2026-12-01): check-exit-trap and check-pipefail-sigpipe read each
        # file is_shell() takes, check-py-shebang every tracked .py -- all
        # in the gates job.
        if f.endswith(".py") or _is_shell()(f, _head(f)):
            c.want_gates_job = True
        # ...and any file in the test tree but the fuzz build and the pool
        # client: gate.check-test-layout judges where each one sits (a data
        # file in a module directory, anything new in test/integration/).
        if layout.under_layout_gate(f):
            c.want_gates_job = True
        if _case(f, *_SHELL):
            c.changed_shell = True
        # A gate's own implementation maps to the gate it implements.
        if f == "scripts/build-docs.sh":
            c.want_docs = True
        if _case(f, *_QLOOP):
            c.want_qloop = True
        if f in ("scripts/lint.sh", "scripts/check-clang-warnings.py", ".clang-tidy"):
            c.want_lint_make = True
        build = _case(f, *_BUILD) and not _case(f, *_NOT_THE_BUILD)
        if build:
            c.want_lint_make = True
        if _case(f, ".github/workflows/*"):
            c.note_ci = True
        if f in ("VERSION", "CHANGELOG.md"):
            c.note_release = True
        # THE GATES' OWN IMPLEMENTATION: the registration, the compile-only
        # gates' helper, and the build (a build edit can add a link input to
        # a size-capped image).
        if build or f in (GATE_REGISTRATION, "scripts/compile-like.py"):
            c.want_gates = True
        # ...and any file a GATE runs, read off the registration.
        if gate_calls and f"/{f}\"" in gate_calls:
            c.want_gates = True
        # Is this markdown file an input to the docs job? DERIVED: what
        # docs/sphinx/ names.
        if f.endswith(".md") and sphinx.names_fixed(f):
            c.want_docs = True

        # DERIVED covering tests: who names this file? The path first, the
        # basename (8 bytes or more) only as a fallback; a ceiling on both.
        b = _basename(f)
        hits = test_tree.names_fixed(f)
        if not hits and len(_enc(b)) >= 8:
            hits = test_tree.names_word(b)
        # PROSE is the one case where a mention in a comment is not
        # attribution.
        if f.endswith(".md") and hits:
            fb, bb = _enc(f), _enc(b)
            files_ = test_tree.files()
            hits = [t for t in hits
                    if _uncommented_lines(files_[t], lambda line: fb in line) > 0
                    or _uncommented_lines(files_[t], lambda line: _has_word(line, bb)) > 0]
        if len(hits) > 12:
            c.vague.append(f"{f} ({len(hits)})")
        elif hits:
            c.covering.extend(hits)
    # SIZE GATES: a test that caps an image's size covers every file its
    # declared size-gate-paths= reach.
    for sg in sorted(glob.glob("test/integration/test-*.sh")):
        try:
            with open(sg, "rb") as fh:
                if not _SIZE_GATE_LINE.search(fh.read()):
                    continue
        except OSError:
            continue
        if not meta.field(Path(sg), "size-gate"):
            continue
        hit = False
        for f in files:
            if size_gate_routes(sg, f):
                c.sized.append(f"{sg} <- {f}")
                hit = True
        if hit:
            c.covering.append(sg)
    return c


def _jobs(c: Classified) -> str:
    """ONE decision, two renderings: the verify.sh --only= list -- plus the
    gates job when a file the shell or Python gates read changed."""
    jobs = _jobs_routed(c)
    if c.want_gates_job and "gates" not in jobs.split(","):
        have = set(jobs.split(",")) | {"gates"}
        jobs = ",".join(j for j in ALL_JOBS.split(",") if j in have)
    return jobs


def _jobs_routed(c: Classified) -> str:
    if c.want_code and c.want_docs:
        return ALL_JOBS
    if c.want_code:
        return "x64,aa64,lint,gates,imggates" + (",qloop" if c.want_qloop else "")
    if c.want_full_verify:
        return ALL_JOBS
    if c.want_lint_make and c.want_docs:
        return ALL_JOBS
    if c.want_gates and c.want_docs:
        return ALL_JOBS
    if c.want_lint_make and c.want_gates:
        return "lint,gates,imggates"
    if c.want_lint_make:
        return "lint,gates"
    if c.want_gates:
        return "gates,imggates"
    if c.want_docs:
        return "docs"
    return ""


def _removed_strings(pos: list[str], coll: Collation) -> list[str]:
    """The quoted strings the diff REMOVES: the first eight, sorted."""
    if not pos:
        diffs = [("diff", "HEAD"), ("diff", "--cached")]
    elif len(pos) == 1:
        diffs = [("diff", pos[0])]
    else:
        diffs = [("diff", pos[0], pos[1])]
    found: list[str] = []
    for argv in diffs:
        _rc, raw = _run(["git", *argv], stderr=subprocess.DEVNULL)
        for line in raw.split(b"\n"):
            if line.startswith(b"-") and not line.startswith(b"---"):
                found.extend(_dec(m.group(0)) for m in _REMOVED.finditer(line))
    return coll.sort_unique(found)[:8]


def main(argv: Sequence[str]) -> int:
    """which-gates.sh's command line; returns its exit status."""
    shell.restore_coercion()
    # A Ctrl-C ends the process as it ended the shell's, by the signal, with
    # no traceback. (An INT ignored at entry -- a background job's -- stays
    # ignored: Python then installs no handler.) SIGPIPE stays ignored, as
    # Python leaves it, so a child that will not read (a jq that exits) does
    # not kill this process; Output.out dies of it for a closed stdout.
    if signal.getsignal(signal.SIGINT) is signal.default_int_handler:
        signal.signal(signal.SIGINT, signal.SIG_DFL)
    out = Output()
    args = [_dec(os.fsencode(a)) for a in argv]
    porcelain = False
    files_seen = False
    pos: list[str] = []
    explicit: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--porcelain":
            porcelain = True
            i += 1
        elif a == "--files":
            # FILES_SEEN apart from the list: `--files` with nothing after it
            # must not fall through to the diff, a DIFFERENT question.
            i += 1
            files_seen = True
            while i < len(args) and not args[i].startswith("--"):
                explicit.append(args[i])
                i += 1
        elif a in ("-h", "--help"):
            out.out(*_help())
            return 0
        elif a.startswith("-"):
            out.err(f"which-gates: unknown option {a}")
            return 2
        else:
            pos.append(a)
            i += 1

    if files_seen and not explicit:
        out.err("which-gates: --files was given no paths. Reading the git diff instead "
                "would answer a different question than the one asked.")
        return 2

    coll = Collation()
    # A path that is not in the worktree is NOT the same fact as a path
    # nothing covers: collected before classification, every bad one named.
    missing: list[str] = []
    if explicit:
        missing = [f for f in explicit if not os.path.exists(f)]
        file_lines = "\n".join(explicit).split("\n")
    else:
        # RESOLVE EVERY REF FIRST, and refuse one this repository does not
        # have (a shallow clone has no HEAD~1).
        for r in pos:
            rc, _ = _run(["git", "rev-parse", "--verify", "--quiet", f"{r}^{{commit}}"],
                         stdout=subprocess.DEVNULL)
            if rc != 0:
                out.err(f"which-gates: cannot resolve '{r}' in this repository.",
                        "  A shallow clone (actions/checkout defaults to fetch-depth: 1) "
                        "has no history to diff against.",
                        "  Name paths instead: which-gates.sh --files <paths>")
                return 2
        # --no-renames (§6 S5), as affected-tests reads the change: a rename
        # is its old path deleted and its new one added -- folded, a
        # gate-routed file moved away routed nothing.
        if not pos:
            raw = (_git_lines("diff", "--name-only", "--no-renames", "HEAD")
                   + _git_lines("diff", "--cached", "--name-only", "--no-renames")
                   + _git_lines("ls-files", "--others", "--exclude-standard"))
        elif len(pos) == 1:
            raw = (_git_lines("diff", "--name-only", "--no-renames", pos[0])
                   + _git_lines("ls-files", "--others", "--exclude-standard"))
        else:
            raw = _git_lines("diff", "--name-only", "--no-renames", pos[0], pos[1])
        file_lines = _captured(raw).split("\n")
    # ONE SPELLING per path, before anything compares them.
    pwd = shell.bash_pwd()
    norm: list[str] = []
    for f in file_lines:
        if not f:
            continue
        if f.startswith(f"{pwd}/"):
            f = f[len(pwd) + 1:]
        while f.startswith("./"):
            f = f[2:]
        norm.append(f)
    files = [f for f in coll.sort_unique(norm) if f]
    missing = [m for m in coll.sort_unique(_lines("".join(f"{x}\n" for x in missing))) if m]

    if missing and porcelain:
        out.out(*(f"missing={m}" for m in missing))
    if missing and not porcelain:
        out.out("which-gates: WARNING — not in the worktree (typo?):",
                *(f"    {m}" for m in missing), "")

    if not files:
        if porcelain:
            out.out("jobs=")
            return 0
        out.out("which-gates: no changes — nothing to gate.")
        return 0

    gate_calls = _gate_calls()
    if not gate_calls:
        out.err("which-gates: WARNING: no _axl_gate call read from "
                "cmake/AxlIntegrationTests.cmake.in -- a gate's own files route to nothing")

    test_tree = Tree("test/", keep=lambda p: p.endswith(".sh"))
    c = _classify(files, gate_calls, test_tree, Tree("docs/sphinx/"))
    covering = [x for x in coll.sort_unique(c.covering) if x]

    # THE CTEST NAMES: the covering tests as each arch tree registers them.
    listing = Listing()
    if covering or any(_reaches_pytest(f) for f in files):
        pin_err = _pin_error()
        if pin_err is None:
            _ct_arch("X64", files, covering, listing, out)
            _ct_arch("AARCH64", files, covering, listing, out)
        else:
            listing.unlisted = [f"X64 (no pinned ctest: {pin_err})",
                                f"AARCH64 (no pinned ctest: {pin_err})"]

    def ctest_names(arch: str, pytest_only: bool = False) -> list[str]:
        names = coll.sort_lines(listing.picked[arch])
        return [n for n in names if n.startswith("pytest.")] if pytest_only else names

    jobs = _jobs(c)
    if porcelain:
        out.out(f"jobs={jobs}", *(f"cover={x}" for x in covering),
                *(f"vague={v}" for v in c.vague if v))
        for arch in ("X64", "AARCH64"):
            out.out(*(f"ctest={arch}:{n}" for n in ctest_names(arch)))
        out.out(*(f"unlisted={u}" for u in listing.unlisted if u))
        return 0

    _prose(out, coll, files, c, jobs, covering, listing, ctest_names, explicit, pos)
    return 0


def _prose(out: Output, coll: Collation, files: list[str], c: Classified, jobs: str,
           covering: list[str], listing: Listing,
           ctest_names: Callable[[str, bool], list[str]], explicit: list[str],
           pos: list[str]) -> None:
    out.out(f"which-gates — {len(files)} file(s) changed", "",
            *(f"    {f}" for f in files), "", "RUN:",
            "    ./scripts/verify.sh --affected    # THE ONE COMMAND: the units, integration",
            "                                      # and pytest tests and gates the change",
            "                                      # reaches, both arches. Narrower looks:")
    if c.want_code and c.want_docs:
        out.out("    ./scripts/verify.sh            # code AND a doc input (a public header",
                "                                   # or a src/*/README.md) — every job")
    elif c.want_code:
        out.out(f"    ./scripts/verify.sh --only={jobs}",
                "                                   # every job but docs: Doxygen reads only",
                "                                   # include/axl/*.h and src/*/README.md,",
                "                                   # so Sphinx cannot see this change")
    elif c.want_full_verify:
        out.out("    ./scripts/verify.sh            # every job")
    elif c.want_lint_make and c.want_docs:
        out.out("    ./scripts/verify.sh            # gates AND prose both reachable")
    elif c.want_lint_make or c.want_gates:
        out.out(f"    ./scripts/verify.sh --only={jobs}")
    elif c.want_docs:
        out.out(f"    ./scripts/verify.sh --only={jobs}   # ~57s vs 111s for the full run")

    # A source change: what it REACHES, judged by image bytes after a build,
    # plus a pre-build ESTIMATE from the last build's symbols.
    if c.affected_src:
        out.out("    # (verify.sh --affected judges this change by image bytes against HEAD,",
                "    # after building both trees)")
        rc, raw = _run(["python3", SYMBOL_ESTIMATE, "--tree", "build/x64-debug",
                        *c.affected_src], stderr=subprocess.STDOUT)
        est = _captured(raw)
        if rc == 0:
            out.out(f"    # estimate (no build): {est}")
        elif rc == 3:
            out.out(f"    # estimate unavailable: {est.removeprefix('unavailable: ')}")
        else:
            # A crash is not "unavailable": said, and every line indented.
            out.out(f"    # estimate FAILED ({SYMBOL_ESTIMATE} exit {rc}):",
                    *(f"    #   {line}" for line in est.split("\n")))

    # The prose list is what a human pastes into `run-integration.sh --only=`:
    # split with discovery's own name predicate.
    runnable = [x for x in covering if meta.is_test_name(x) and os.path.isfile(x)]
    notrunnable = [x for x in covering if not (meta.is_test_name(x) and os.path.isfile(x))]
    if runnable:
        out.out("    # covering tests (they NAME a file you changed, or size-gate an image",
                "    # that links it -- see SIZE GATE below) — run these directly,",
                "    # not the whole suite. Either run them directly, or name them:",
                "    #   ./test/integration/run-integration.sh --only=a.sh,b.sh",
                "    # ...or have the runner ask this script for the same list:",
                "    #   ./test/integration/run-integration.sh --for=<the paths you changed>",
                *(f"    ./{x}" for x in runnable))
    if c.sized:
        out.out("    # SIZE GATE -- these tests cap an image that can LINK a file you changed",
                "    # (the test's size-gate-paths=, held to the build by",
                "    # gate.check-size-gate-paths):",
                *(f"    #   {s}" for s in coll.sort_unique(c.sized)))

    py_x64 = ",".join(ctest_names("X64", True))
    py_aa64 = ",".join(ctest_names("AARCH64", True))
    if py_x64 or py_aa64:
        out.out("    # PYTEST tests this reaches (verify.sh --affected runs them; by name, each",
                "    # file's bundle when every test of it is):")
        if py_x64:
            out.out(f"    ./test/integration/run-integration.sh --only='{py_x64}'")
        if py_aa64:
            out.out(f"    ./test/integration/run-integration.sh --arch AARCH64 --only='{py_aa64}'")
    if listing.unlisted:
        out.out("    # CANNOT NAME the CTest tests on a tree that did not list -- not 'none':",
                *(f"    #   {u}" for u in listing.unlisted))
    if notrunnable:
        out.out("    # also NAME a file you changed, but run-integration.sh cannot run them;",
                "    # do NOT put these in --only:",
                *(f"    #   {line}" for line in _DROP_EXPLANATION),
                *(f"    #   ./{x}" for x in notrunnable))
    if c.vague:
        out.out("    # CANNOT ATTRIBUTE a covering test for these — the name is too common",
                "    # to grep for, and a list that broad would not be coverage. Find the",
                "    # real consumer by grepping the SYMBOL or STRING you changed:",
                *(f"    #   {v}" for v in c.vague))
    if not (c.want_full_verify or c.want_docs or c.want_lint_make or c.want_gates
            or covering or c.vague):
        if c.changed_md:
            out.out(*_NOTHING_MD)
        else:
            out.out("    (nothing matched — say so rather than running everything by reflex,",
                    "     and if that is wrong, the classifier above is what to fix)")

    out.out("", "DO NOT:",
            "    ./scripts/build-docs.sh       # runs INSIDE verify.sh (the docs job) — Sphinx twice")
    if not c.want_full_verify:
        # Discovery's NAME rule, then the run this line names -- the X64
        # suite, so an arch=aa64 test is not in it.
        tests = sorted(glob.glob("test/integration/test-*.sh")) or ["test/integration/test-*.sh"]
        n = sum(1 for t in tests
                if meta.is_test_name(t) and meta.field(Path(t), "arch") != "aa64")
        out.out(f"    ./test/integration/run-integration.sh   # full suite: {n} tests. "
                "Only when verify.sh --affected selects everything, a release, or Mike asks.")

    # The trap that cost this tree a real regression: strings the diff
    # REMOVES. Not in --files mode: the caller named paths, not a range.
    if not explicit and (c.changed_shell or c.changed_c):
        removed = _removed_strings(pos, coll)
        if removed:
            out.out("", "CHECK — your diff REMOVES these strings. Output text is an interface:",
                    "a test in an unrelated file may exact-match one (that is how",
                    "test-install-lifecycle.sh:546 broke). grep before you scope a suite out:",
                    *(f"    {s}" for s in removed),
                    "    grep -rn <string> test/ scripts/ .github/")

    out.out("", "Pre-push: ./scripts/verify.sh --affected=@{upstream}   (everything not pushed)")
    if c.note_release:
        out.out("Release cut: add --no-cache. See docs/RELEASING.md.")
    if c.note_ci:
        out.out("NOTE: you changed a workflow — it only runs on push/tag, so a local gate "
                "cannot see it.")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
