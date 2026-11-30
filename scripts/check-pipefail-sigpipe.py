#!/usr/bin/env python3
"""check-pipefail-sigpipe.py — no shell value or `<` file piped into an
early-exit reader.

WHY THIS EXISTS. `echo "$RESP" | grep -q PAT` under `set -o pipefail` can
report FAILURE for a MATCH: grep -q exits at its first hit, echo -- still
writing a large $RESP, or a write split across chunks -- dies of SIGPIPE
(141), and pipefail makes 141 the pipeline's status. test-http.sh failed so
once, `fail "... (got: HTTP/1.1 207 Multi-Status)"` -- a correct response
reported wrong -- and passed on the retry. The negated form inverts the
other way: `! echo "$X" | grep -q PAT` reads a SIGPIPE'd match as "absent".
Under `set -e` a bare `printf '%s\n' "$out" | head -5 | sed ...` in a
failure path aborts the whole script with 141 instead of reporting. The
same expression passes when tried by hand: whether the writer has finished
depends on how much it writes and how fast the reader leaves.

The fix leaves no writer to kill: `grep -q PAT <<< "$RESP"`,
`head -1 <<< "$RESP" | grep -q PAT` (head reading a here-string has no
producer; its own output is one line), `head -5 <<< "$out" | sed ...`
(sed reads to EOF, so head is never cut off).

WHICH FILES: every tracked shell file -- `*.sh`, or a `#!` line running bash
or sh (axl_shell_lex.is_shell, the selection check-exit-trap.py uses). NOT
only files that set pipefail: pipefail is inherited -- a lib/ file or a
function sourced by common-test.sh's `set -euo pipefail` has no `set` line
of its own, and a file can set it halfway down -- so a per-file reading of
"is pipefail on here" would be a guess. The rewrite costs nothing where it
is off: a here-string reader reads the same bytes as `echo "$X" |` (one
trailing newline), and forks one process fewer.

WHAT IT FLAGS: a pipeline in which an EARLY-EXIT READER at stage 2 or later
reads, directly or through other stages, from a stage 1 that is
  - `echo`, `printf` or `cat` (a value or file the shell is writing), or
  - any command reading a here-string or heredoc (`tr <<< "$X" | grep -q`
    -- the half-fix, tr is as killable as echo was), or
  - any command reading a FILE through `<` (`tr -d '\r' < log | grep -q`,
    the shape test-shell-status-qemu.sh failed CI with: it is `cat log |`
    with a different writer; `0< f` too, and a loop's `done < f |`),
unless stage 1 is `head -1` / `head -n 1` (one line, written before any
line-reading reader can have finished with it). Early-exit readers:
  - grep/egrep/fgrep with -q, -l, -L, -m N, --quiet, --silent,
    --files-with-matches, --files-without-match, --max-count (options are
    read wherever they sit: GNU grep permutes them past the pattern);
  - head, unless its count is negative (`head -n -1` reads to EOF);
  - sed whose script has a `q`/`Q` command;
  - awk whose program says `exit`.
Pipelines inside $(...), "$(...)", <(...) and >(...) are read too.

A site that is genuinely safe says why, on its pipeline's first line or on
a comment line directly above it, and the reason must be non-empty:
    # pipefail-sigpipe: ok -- <why>

WHAT IT DOES NOT SEE: any OTHER producer -- `cmd | grep -q`, `tar t | head
-1`, `grep pat file | head -1` (a file named as an ARGUMENT, not through
`<`; nor `<&N` or `<>`): the same trap, but a here-string is not
the fix there (capture to a file first, or read to EOF), and the tree has
hundreds; this gate holds the shell-value class at zero. That includes a
compound command as the writer: `{ echo ...; } | head -1`, `for ...; done |
grep -q` (a `( ... )` subshell IS read: its last command is the stage).
Nor a reader whose early exit it cannot read: `sed -f FILE`, `awk -f FILE`,
options in a variable (`grep $OPTS`), a reader behind a wrapper (`timeout 5
grep -q`, `env`, `sudo`), `read`, `cmp`, `diff -q`. Nor what the shared
lexer does not lex: backquotes, `eval`/`bash -c` strings, aliases, and a
`case` pattern's `)` inside `$(...)` (it ends the substitution early).

KNOWN FALSE POSITIVES (mark them): awk's `exit` is matched anywhere, so an
`END { exit ... }` that reads to EOF is flagged; a `case` pattern list or a
`[[ =~ (a|b) ]]` group naming echo/head reads as a pipeline.

IT PROVES IT CAN SEE, EVERY RUN: before judging the tree it lexes CONTROL, a
fixture holding each flagged shape and each permitted one, and fails unless
it flags exactly the expected lines. Over the tree it fails on an empty or
unreadable file list, on any of REQUIRED_IN_SCOPE missing from the
selection, on a file it cannot lex, and when it finds fewer than
READER_FLOOR pipelines with an early-exit reader -- a lexer that reads
almost nothing reads as clean otherwise.

Usage: scripts/check-pipefail-sigpipe.py [FILE...]   (no FILE: the tracked
       tree; with FILEs the tree-only floors are not applied)
"""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from axl_shell_lex import LexError, ShellLexer, Stage, tracked_shell_files

ROOT = Path(__file__).resolve().parent.parent
NAME = "check-pipefail-sigpipe"
# Files the selection must contain: the file the bug was found in, the file
# that installs pipefail for the tests, an extensionless entry point.
REQUIRED_IN_SCOPE: tuple[str, ...] = (
    "test/integration/test-http.sh", "test/integration/common-test.sh",
    "scripts/axl-common.sh", "scripts/axl-cc",
)
# The tree has 653 pipelines with an early-exit reader (2026-11-17).
READER_FLOOR = 400
PRODUCERS: frozenset[str] = frozenset({"echo", "printf", "cat"})
GREPS: frozenset[str] = frozenset({"grep", "egrep", "fgrep"})
INLINE_INPUT: frozenset[str] = frozenset({"<<<", "<<", "<<-"})
# A stage 1 reading a FILE through a redirect (`tr -d '\r' < log | grep -q`)
# is the same writer as `cat log |`: it is still writing when the reader
# leaves. Only plain `<`; `<&N` and `<>` are not file reads it can judge.
FILE_INPUT = "<"
MARK_RE = re.compile(r"#\s*pipefail-sigpipe:\s*ok\s*--\s*(\S.*)?$")
# grep's short options that take an argument (the rest of the cluster, or
# the next word), and its long options that do when given no `=`.
GREP_ARG_SHORT = "efmABCdD"
GREP_ARG_LONG: frozenset[str] = frozenset({
    "--regexp", "--file", "--max-count", "--after-context",
    "--before-context", "--context", "--directories", "--devices",
    "--label", "--binary-files", "--include", "--exclude", "--exclude-dir",
    "--exclude-from", "--color", "--colour",
})
GREP_EARLY_LONG: frozenset[str] = frozenset({
    "--quiet", "--silent", "--files-with-matches", "--files-without-match",
    "--max-count",
})
HEAD_NEG_RE = re.compile(r"^(-[nc]-|--(lines|bytes)=-)\d")
HEAD_ONE_RE = re.compile(r"^(-1|-n1|--lines=1)$")
# One sed command: an optional address (a line number, `$`, or a /regex/),
# an optional `!`, then q or Q with an optional exit code.
SED_Q_RE = re.compile(
    r"^\s*(\d+|\$|/(?:\\.|[^/\\])*/I?)?\s*!?\s*[qQ]\s*\d*\s*$")
AWK_EXIT_RE = re.compile(r"\bexit\b")


def words(stage: Stage) -> list[str]:
    return [w.value for w in stage.words]


def grep_early(args: list[str]) -> bool:
    """grep with an option that stops reading early, wherever it sits."""
    k = 0
    while k < len(args):
        a = args[k]
        k += 1
        if a == "--":
            return False
        if a.startswith("--"):
            name = a.split("=", 1)[0]
            if name in GREP_EARLY_LONG:
                return True
            if "=" not in a and name in GREP_ARG_LONG:
                k += 1
            continue
        if not a.startswith("-") or a == "-":
            continue
        for j, ch in enumerate(a[1:], 1):
            if ch in "qlLm":
                return True
            if ch in GREP_ARG_SHORT:
                if j == len(a) - 1:
                    k += 1          # its argument is the next word
                break
    return False


def head_early(args: list[str]) -> bool:
    """head stops reading early unless its count is negative."""
    joined: list[str] = []
    k = 0
    while k < len(args):
        a = args[k]
        if a in ("-n", "-c") and k + 1 < len(args):
            joined.append(a + args[k + 1])
            k += 2
            continue
        joined.append(a)
        k += 1
    return not any(HEAD_NEG_RE.match(a) for a in joined)


def head_one_line(args: list[str]) -> bool:
    """`head -1` / `head -n 1`: one line out, and nothing else asked."""
    opts = [a for a in args if a.startswith("-")]
    if len(args) == 2 and args[0] == "-n" and args[1] == "1":
        return True
    return len(args) == 1 and bool(HEAD_ONE_RE.match(opts[0] if opts else ""))


def sed_early(args: list[str]) -> bool:
    """sed whose script has a q or Q command."""
    scripts: list[str] = []
    k = 0
    explicit = False
    operand: str | None = None
    while k < len(args):
        a = args[k]
        k += 1
        if a in ("-e", "--expression") and k < len(args):
            scripts.append(args[k])
            k += 1
            explicit = True
        elif a.startswith("--expression="):
            scripts.append(a.split("=", 1)[1])
            explicit = True
        elif re.match(r"^-[a-zA-Z]*e", a):
            # -e, -eSCRIPT, or a cluster ending in it (`-ne SCRIPT`).
            rest = a[a.index("e", 1) + 1:]
            if rest:
                scripts.append(rest)
            elif k < len(args):
                scripts.append(args[k])
                k += 1
            explicit = True
        elif a in ("-f", "--file", "-l", "--line-length"):
            k += 1
        elif a.startswith("-") and a != "-":
            continue
        elif operand is None:
            operand = a
    if not explicit and operand is not None:
        scripts.append(operand)
    for s in scripts:
        for cmd in re.split(r"[;\n{}]", s):
            if SED_Q_RE.match(cmd):
                return True
    return False


def awk_early(args: list[str]) -> bool:
    """awk whose program says exit."""
    k = 0
    while k < len(args):
        a = args[k]
        k += 1
        if a in ("-F", "-v", "-f") and k < len(args):
            if a == "-f":
                return False        # the program is in a file it cannot read
            k += 1
            continue
        if a.startswith("-") and a != "-":
            continue
        return bool(AWK_EXIT_RE.search(a))
    return False


def early_reader(stage: Stage) -> bool:
    w = words(stage)
    if not w:
        return False
    cmd, args = w[0].rsplit("/", 1)[-1], w[1:]
    if cmd in GREPS:
        return grep_early(args)
    if cmd == "head":
        return head_early(args)
    if cmd == "sed":
        return sed_early(args)
    if cmd in ("awk", "gawk", "mawk"):
        return awk_early(args)
    return False


def byte_reader(stage: Stage) -> bool:
    """`head -c N`: it can finish inside a line, so a one-line writer
    before it is as killable as any other."""
    w = words(stage)
    return bool(w) and w[0].rsplit("/", 1)[-1] == "head" and any(
        a.startswith(("-c", "--bytes")) for a in w[1:])


def shell_value_source(pipe: list[Stage]) -> bool:
    """A stage 1 writing a value the shell holds: echo/printf/cat, or any
    command reading a here-string, a heredoc or a `<` FILE -- unless it
    is `head -1` feeding only line readers (they wait for the newline, so the line is
    written before any of them can have finished with it)."""
    stage = pipe[0]
    w = words(stage)
    if not w:
        return False
    cmd = w[0].rsplit("/", 1)[-1]
    if cmd == "head" and head_one_line(w[1:]) \
            and not any(byte_reader(s) for s in pipe[1:]):
        return False
    if cmd in PRODUCERS:
        return True
    return any(op in INLINE_INPUT or op == FILE_INPUT
               for op, _ in stage.redirs)


@dataclass
class FileScan:
    bad: list[int]          # first lines of unmarked flagged pipelines
    readers: int            # pipelines with an early-exit reader, any source
    marked: int             # flagged pipelines carrying a justified marker


def marked(lines: list[str], line: int) -> bool:
    """The pipeline's first line, or a comment line directly above it,
    carries a marker with a reason."""
    for n in (line, line - 1):
        if 1 <= n <= len(lines):
            m = MARK_RE.search(lines[n - 1])
            if m and m.group(1):
                if n == line or lines[n - 1].lstrip().startswith("#"):
                    return True
    return False


def scan(text: str) -> FileScan:
    lx = ShellLexer(text)
    lx.run()
    lines = text.split("\n")
    bad: list[int] = []
    readers = 0
    n_marked = 0
    for pipe in lx.pipelines:
        if not any(early_reader(s) for s in pipe[1:]):
            continue
        readers += 1
        if not shell_value_source(pipe):
            continue
        if marked(lines, pipe[0].line):
            n_marked += 1
            continue
        bad.append(pipe[0].line)
    return FileScan(sorted(set(bad)), readers, n_marked)


# The detector's control: every line ending in `# BAD` must be flagged, and
# nothing else; a line `# BAD-BELOW` expects the line after it (a pipeline
# whose line cannot end in a comment).
CONTROL = r"""#!/bin/bash
echo "$R" | grep -q 'HTTP/1.1 207'                         # BAD
echo "$R" | head -1 | grep -q '207'                        # BAD
! echo "$R" | grep -q 'x|y'                                # BAD
if echo "$R" | grep -qE '^HTTP/1\.[01] 200'; then :; fi    # BAD
printf '%s\n' "$out" | head -5 | sed 's/^/  /'             # BAD
printf '%s' "$list" | grep -qiE 'a|b'                      # BAD
echo "$x" | grep -E -q y                                   # BAD
echo "$x" | grep y -q                                      # BAD
echo "$x" | grep --quiet y                                 # BAD
echo "$x" | grep -l y                                      # BAD
echo "$x" | grep -m1 y                                     # BAD
echo "$x" | grep -m 1 y                                    # BAD
echo "$x" | grep --max-count=2 y                           # BAD
echo "$x" | egrep -q y                                     # BAD
echo "$x" | tr -d '\r' | grep -q y                         # BAD
echo "$x" | sed -n '1p;q'                                  # BAD
echo "$x" | sed 1q                                         # BAD
echo "$x" | sed -n '/re/{p;q}'                             # BAD
echo "$x" | awk '/y/ {print; exit}'                        # BAD
echo "$x" | head                                           # BAD
echo "$x" |& grep -q y                                     # BAD
echo "$x" | grep -L y                                      # BAD
echo "$x" | grep --silent y                                # BAD
echo "$x" | grep --files-with-matches y                    # BAD
echo "$x" | fgrep -q y                                     # BAD
echo "$x" | sed 1Q                                         # BAD
echo "$x" | sed -ne q -e p                                 # BAD
/bin/echo "$x" | grep -q y                                 # BAD
head -1 <<< "$x" | head -c 3                               # BAD
tee >(echo "$x" | grep -q y) < f                           # BAD
cat <<-EOF | head -1                                       # BAD
	y
	EOF
echo "$x" | head -c 10                                     # BAD
cat "$f" | head -3                                         # BAD
cat -A "$f" | sed 's/^/ /' | head -4                       # BAD
v=$(echo "$x" | head -1)                                   # BAD
v="$(echo "$x" | grep -o 'a' | head -1)"                   # BAD
[[ "$(printf '%s\n' "$a" "$b" | sort -V | head -1)" == x ]] # BAD
diff <(echo "$x" | head -2) f                              # BAD
tr -d '\r' <<< "$x" | grep -q y                            # BAD
grep -o 'a.' <<< "$x" | head -1                            # BAD
cat <<EOF | grep -q y                                      # BAD
y
EOF
echo "$x" |                                                # BAD
    grep -q y
# BAD-BELOW
echo "$x" \
    | grep -q y
f() { echo "$1" | grep -q y; }                             # BAD
tr -d '\r' < f | grep -q x                                  # BAD
sed 's/a/b/' < f | head -1                                 # BAD
tr -d '\r' < "$log" | grep -qx 'y'                         # BAD
v=$(tr -d '\r' < "$f" | head -1)                           # BAD
sort <"$f" | uniq | grep -q y                              # BAD
cut -d: -f1 < f | awk '/y/ {exit}'                         # BAD
while read -r l; do echo "$l"; done < f | grep -q y        # BAD
# pipefail-sigpipe: ok --
echo "$x" | grep -q y                                      # BAD
echo "$x" | grep -q y   # pipefail-sigpipe: ok -- a fixed 8-byte write
# pipefail-sigpipe: ok -- the status is discarded
echo "$x" | grep -q y || true
grep -q y <<< "$x"
! grep -q y <<< "$x"
head -1 <<< "$x" | grep -q y
head -n 1 <<< "$x" | grep -q y
head -n1 <<< "$x" | grep -q y
head --lines=1 <<< "$x" | grep -q y
echo "$x" | head --lines=-2
head -5 <<< "$x" | sed 's/^/  /'
grep -m2 y <<< "$x" | sed 's/^/  /'
echo "$x" | grep y
echo "$x" | grep -c y
echo "$x" | grep -e -q
echo "$x" | grep -- -q
echo "$x" | head -n -1
echo "$x" | head -n-1
echo "$x" | sed 's/q/Q/'
echo "$x" | awk '{print}'
echo "$x" | tr a b
cmd | grep -q y
grep y file | head -1
echo "$x" || grep -q y
echo "$x" && head -1 f
echo "echo \"$x\" | grep -q y"
s='echo "$x" | grep -q y'
# echo "$x" | grep -q y
cat > t.sh <<'EOF'
echo "$x" | grep -q y
EOF
echo "$x" > f; head -1 f
tr -d '\r' < f | sort
tr -d '\r' < f | grep y
head -1 < f | grep -q y
grep -q y < f
tr -d '\r' < f > g; grep -q y g
tr -d '\r' 2> e | grep -q y
tr -d '\r' <&3 | grep -q y
"""


def control_ok() -> bool:
    lines = CONTROL.split("\n")
    want = sorted(
        [n for n, ln in enumerate(lines, 1) if ln.rstrip().endswith("# BAD")]
        + [n + 1 for n, ln in enumerate(lines, 1)
           if ln.strip() == "# BAD-BELOW"])
    try:
        got = scan(CONTROL).bad
    except LexError as e:
        print(f"{NAME}: FAIL — the detector cannot lex its own control: {e}")
        return False
    if got != want:
        print(f"{NAME}: FAIL — the detector's control: it must flag lines "
              f"{want} of its fixture and flagged {got}. Its silence over "
              "the tree would mean nothing.")
        return False
    return True


def main(argv: list[str]) -> int:
    if not control_ok():
        return 1
    tree = not argv
    try:
        files = ([Path(a).resolve() for a in argv] if argv
                 else tracked_shell_files(ROOT))
    except (OSError, subprocess.CalledProcessError) as e:
        print(f"{NAME}: CANNOT RUN — listing the tree failed: {e}")
        return 1
    if not files:
        print(f"{NAME}: CANNOT RUN — no shell files under {ROOT}")
        return 1
    errors: list[str] = []
    scans: dict[str, FileScan] = {}
    texts: dict[str, list[str]] = {}
    for path in files:
        rel = str(path.relative_to(ROOT) if path.is_relative_to(ROOT)
                  else path)
        try:
            text = path.read_text(encoding="utf-8", errors="surrogateescape")
            scans[rel] = scan(text)
        except OSError as e:
            errors.append(f"  {rel}: unreadable: {e}")
            continue
        except LexError as e:
            errors.append(f"  {rel}: cannot lex: {e}")
            continue
        texts[rel] = text.split("\n")
    if errors:
        print(f"{NAME}: CANNOT RUN — files it could not judge:")
        print("\n".join(errors))
        return 1
    if tree:
        missing = [r for r in REQUIRED_IN_SCOPE if r not in scans]
        if missing:
            print(f"{NAME}: FAIL — the file selection missed {missing}: it "
                  "is not reading the shell it must.")
            return 1
    bad = [f"  {rel}:{n}: {texts[rel][n - 1].strip()}"
           for rel, fs in scans.items() for n in fs.bad]
    if bad:
        print(f"{NAME}: FAIL — a shell value or a `<` file piped into an "
              "early-exit reader:")
        print("\n".join(bad))
        print("\n  Under pipefail the writer's SIGPIPE (141) becomes the "
              "pipeline's status: a\n  match reads as a failure, and `!` "
              "reads it as absent. Read the value\n  directly: "
              "`grep -q PAT <<< \"$X\"`, `head -1 <<< \"$X\" | grep -q PAT`,"
              "\n  `head -5 <<< \"$X\" | sed ...`; a file by its name: "
              "`grep -q PAT FILE`, or\n  a `tr < FILE > COPY` first. If a "
              "site is genuinely safe, say why:\n  "
              "`# pipefail-sigpipe: ok -- <why>`.")
        return 1
    readers = sum(fs.readers for fs in scans.values())
    n_marked = sum(fs.marked for fs in scans.values())
    if tree and readers < READER_FLOOR:
        print(f"{NAME}: FAIL — read {len(files)} files and found {readers} "
              f"pipelines with an early-exit reader (floor {READER_FLOOR}); "
              "the tree has far more, so this read almost nothing.")
        return 1
    print(f"{NAME}: clean ({len(files)} files, {readers} pipelines with an "
          f"early-exit reader, none fed a shell value or a `<` file; "
          f"{n_marked} marked "
          "ok).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
