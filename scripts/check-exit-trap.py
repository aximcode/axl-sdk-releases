#!/usr/bin/env python3
"""check-exit-trap.py — no bare `trap CMD EXIT` in the tree's shell.

WHY THIS EXISTS. bash forks a child that keeps its parent's traps until it
resets them, and a signal landing in that window runs the PARENT's EXIT trap
in the CHILD. run-qemu.sh TERMed its just-started phase watcher, the watcher
ran the inherited `rm -rf "$TMPDIR"`, and the run went on in a deleted
directory (CI, 2026-11-15, under load; `( exec sleep 5 ) & kill -TERM $!`
removed the parent's dir in 151 of 300 runs). axl_trap_exit (axl-trap.sh)
installs CMD guarded by the setter's $BASHPID, so a child running it does
nothing (0 of 300). A bare `trap CMD EXIT` has no such guard -- and the tests
that fork and kill helpers most are exactly the ones that set one: about 57
tests replaced common-test.sh's guarded test_cleanup trap with a bare one.

WHICH FILES: every tracked file that is shell -- named `*.sh`, or starting
with a `#!` line that runs bash or sh (so the extensionless entry points,
scripts/axl, axl-cc, axl-c++, are read too). A POSIX-sh script is judged by
the same lexer: it cannot use the bash helper, so a bare trap there must be
in EXCLUSIONS below, by file and with its reason -- and an exclusion whose
file no longer has a bare trap FAILS (a stale exemption is a hole waiting).

WHAT IT FLAGS:
  1. A `trap` command (at a command position: a line start, after ; & | ( )
     { && || or then/do/else/..., after `builtin`/`command`, and as the
     first word of a `function NAME {` body) whose signal list names EXIT
     (bash takes it in any case: `exit`, `Exit`), SIGEXIT, or signal 0 (any
     all-zero number: `0`, `00`, `+0`), and whose handler SETS a command.
     It is not flagged when the handler is:
       - `-` (clears the trap) or empty (`''`, `""`: ignores it);
       - a lone parameter expansion (`"$prev"`, `"${prev}"`) of a variable
         the SAME FILE assigns from `$(axl_exit_trap_cmd)` -- the restore
         of a captured trap, which carries its owner's guard with it. Tied
         to the capture rather than to a marker because the gate can SEE a
         capture and only read a marker: `cmd='rm -rf x'; trap "$cmd" EXIT`
         is as bare as the literal, and a lone `$1`/`$@` is whatever the
         caller passed. (The one real restore is run-qemu.sh's
         _rq_unguard_guest.)
     A site that genuinely needs a bare trap says why on its own line or the
     line above, and the reason must be non-empty:
         # exit-trap: bare -- <why>
  2. A file that CALLS axl_trap_exit or axl_trap_cleanup without the file
     that defines them: it must `source`/`.` axl-trap.sh, axl-common.sh or
     common-test.sh (by any path), or another tracked file that does (one
     level is enough: lib/sshd-lib.sh sources common-test.sh), or define
     them itself (axl-trap.sh). A file that relies on its CALLER having
     sourced one -- a lib/ file sourced after another -- says so, naming
     the file it relies on, which must itself be one of those:
         # exit-trap: helpers-from <file> -- <why>
     Without it an undefined axl_trap_exit is a `command not found` under
     `set -uo pipefail` that installs NO trap: the cleanup silently never
     runs (test-ci-cmake.sh leaked its temp dir every run that way).

HOW IT READS: a small shell lexer (scripts/axl_shell_lex.py, shared with
check-pipefail-sigpipe.py), not a line grep, because the shapes that
matter are not line-shaped -- a handler spanning several lines, a heredoc
body holding a FIXTURE script's trap (data, not this file's code; skipped), a
quoted string that mentions `trap ... EXIT` (skipped), a comment (skipped).
A file it cannot lex to the end (an unterminated quote or heredoc) FAILS the
gate rather than being skipped: a file it cannot read is a file it cannot
vouch for.

WHAT IT DOES NOT SEE (exotic spellings, none in the tree; a reviewer's eye,
not this gate, catches them): `\trap` or `'trap'` / `"trap"` (a quoted or
escaped command word -- bash runs it, the lexer reads it as a different
word); `eval "trap ... EXIT"` and `bash -c 'trap ... EXIT'` (the trap is
data until run); a trap inside backquotes (`` `trap ...` `` is skipped as a
word, not lexed); a `coproc` body; a trap set through a variable holding
the word (`t=trap; $t cmd EXIT`) or an alias; `trap` split by a
backslash-newline INSIDE the word.

IT PROVES IT CAN SEE, EVERY RUN: before judging the tree it lexes CONTROL, a
fixture holding each bare shape and each permitted one, and fails unless it
flags exactly the expected lines; it judges SOURCE_CONTROL, a set of small
files for rule 2, and SCOPE_CONTROL, first lines for the file selection,
against their expected verdicts. Over the tree it fails on an empty or
unreadable file list; on any of REQUIRED_IN_SCOPE missing from the
selection; and when it finds fewer than CALL_FLOOR helper calls or no EXIT
trap at all -- a lexer that reads almost nothing reads as clean otherwise.

Usage: scripts/check-exit-trap.py [FILE...]   (no FILE: the tracked tree;
       with FILEs the tree-only floors are not applied)
"""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from axl_shell_lex import (
    LexError, ShellLexer, Stage, Word, is_shell, tracked_shell_files,
)

ROOT = Path(__file__).resolve().parent.parent
# Files whose bare EXIT traps are accepted, each with its reason. Rule 1
# only; an entry whose file is gone or no longer has a bare trap FAILS.
EXCLUSIONS: dict[str, str] = {
    "packaging/install.sh": (
        "POSIX /bin/sh, the one script that runs before anything of ours is "
        "installed: it cannot source the bash-only helper, and sh has no "
        "$BASHPID to guard a trap with ($$ names the parent in a subshell). "
        "Its die_by_signal is the portable half of axl_die_by_signal; the "
        "fork-window guard has no portable equivalent and is accepted "
        "missing there"),
}
# Files the selection must contain: the extensionless entry points (found
# only by their #! line), a POSIX-sh script, the helper itself.
REQUIRED_IN_SCOPE: tuple[str, ...] = (
    "scripts/axl", "scripts/axl-cc", "scripts/axl-c++",
    "scripts/axl-trap.sh", "test/integration/common-test.sh",
    "packaging/install.sh", "toolchain/x86_64-elf/build-toolchain.sh",
)
# The tree has ~220 axl_trap_exit/axl_trap_cleanup calls (2026-11-15).
CALL_FLOOR = 100
HELPERS: frozenset[str] = frozenset({"axl_trap_exit", "axl_trap_cleanup"})
PROVIDERS: frozenset[str] = frozenset(
    {"axl-trap.sh", "axl-common.sh", "common-test.sh"})
SIG0_RE = re.compile(r"^\s*[+-]?0+\s*$")
CAPTURE_RE = re.compile(
    r'^([A-Za-z_][A-Za-z0-9_]*)="?\$\(axl_exit_trap_cmd\)"?$')
RESTORE_RE = re.compile(
    r'^"?\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))"?$')
MARK_RE = re.compile(r"#\s*exit-trap:\s*bare\s*--\s*(\S.*)?$")
HELPERS_FROM_RE = re.compile(
    r"^\s*#\s*exit-trap:\s*helpers-from\s+(\S+)\s*--\s*(\S.*)?$")


def names_exit(sig: str) -> bool:
    """bash's EXIT: the name in any case, SIGEXIT, or any all-zero number."""
    return sig.upper() in ("EXIT", "SIGEXIT") or bool(SIG0_RE.match(sig))


@dataclass
class Trap:
    line: int
    words: list[Word] = field(default_factory=lambda: list[Word]())


class Lexer(ShellLexer):
    """The shared lexer, watching for `trap` commands and their words, the
    trap helpers' calls, and what a file sources."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.traps: list[Trap] = []
        self.calls: list[int] = []          # lines calling a HELPERS name
        self.defines = False                # defines a HELPERS name
        self.sources: list[str] = []        # `source`/`.` operands
        self.captures: set[str] = set()     # NAME=$(axl_exit_trap_cmd)

    def on_word(self, w: Word) -> None:
        m = CAPTURE_RE.match(w.raw)
        if m:
            self.captures.add(m.group(1))

    def command(self, w: Word, i: int, stage: Stage) -> tuple[int, bool]:
        if w.raw == "trap":
            trap = Trap(w.line)
            i = self._cmd_words(i, trap.words)
            stage.words += trap.words
            self.traps.append(trap)
            return i, False
        if w.raw == "function":
            # `function NAME [()] {`: the name is not a command, and the
            # body's first word is one (a `{` NAME would otherwise hide
            # the trap in `function f { trap ... EXIT; }`).
            i, name = self._word(self._skip_blank(i))
            if name.raw in HELPERS:
                self.defines = True
            return i, True
        if w.raw in HELPERS:
            if self._skip_blank(i) < self.n \
                    and self.s[self._skip_blank(i)] == "(":
                self.defines = True       # NAME() { ...; }
                return i, True
            self.calls.append(w.line)
            return i, False
        if w.raw in ("source", "."):
            args: list[Word] = []
            i = self._cmd_words(i, args)
            stage.words += args
            ops = [a for a in args if a.value != "--"]
            if ops:
                self.sources.append(ops[0].value)
            return i, False
        return i, False


def exit_trap_verdict(trap: Trap, captures: set[str]) -> str | None:
    """None when the trap does not set an EXIT command, else 'bare'/'ok'."""
    words = trap.words
    if words and words[0].value == "--":
        words = words[1:]
    if len(words) < 2:
        return None
    handler, sigs = words[0], words[1:]
    if handler.raw.startswith("-") and handler.raw != "-":
        return None                       # trap -p / trap -l
    if not any(names_exit(s.value) for s in sigs):
        return None
    if handler.value in ("-", ""):
        return "ok"
    m = RESTORE_RE.match(handler.raw)
    if m and (m.group(1) or m.group(2)) in captures:
        return "ok"
    return "bare"


def marked(lines: list[str], line: int) -> bool:
    """True if the trap's line or the line above carries a justified marker."""
    for n in (line, line - 1):
        if 1 <= n <= len(lines):
            m = MARK_RE.search(lines[n - 1])
            if m and m.group(1):
                if n == line or lines[n - 1].lstrip().startswith("#"):
                    return True
    return False


@dataclass
class FileScan:
    bare: list[int]                 # lines of unmarked bare EXIT traps
    seen: int                       # EXIT traps that set or clear a command
    calls: list[int]                # lines calling axl_trap_exit/_cleanup
    defines: bool                   # defines one of them
    sources: list[str]              # basenames it sources
    helpers_from: list[tuple[int, str, str | None]]   # line, file, reason


def scan(text: str) -> FileScan:
    lx = Lexer(text)
    lx.run()
    lines = text.split("\n")
    bad: list[int] = []
    seen = 0
    for trap in lx.traps:
        v = exit_trap_verdict(trap, lx.captures)
        if v is None:
            continue
        seen += 1
        if v == "bare" and not marked(lines, trap.line):
            bad.append(trap.line)
    hf: list[tuple[int, str, str | None]] = []
    for n, ln in enumerate(lines, 1):
        m = HELPERS_FROM_RE.match(ln)
        if m:
            hf.append((n, m.group(1), m.group(2)))
    return FileScan(bad, seen, lx.calls, lx.defines,
                    [src.rsplit("/", 1)[-1] for src in lx.sources], hf)


def direct_provider(fs: FileScan) -> bool:
    """The file defines the helpers or sources a file that does."""
    return fs.defines or any(b in PROVIDERS for b in fs.sources)


def provider_names(scans: dict[str, FileScan]) -> set[str]:
    """Basenames a file may source (or name in helpers-from) to get the
    helpers: PROVIDERS, and every scanned file that is a direct provider --
    unless another scanned file of the same basename is not one."""
    by_base: dict[str, list[bool]] = {}
    for rel, fs in scans.items():
        by_base.setdefault(rel.rsplit("/", 1)[-1], []).append(
            direct_provider(fs))
    return set(PROVIDERS) | {b for b, v in by_base.items() if all(v)}


def source_problem(fs: FileScan, names: set[str]) -> str | None:
    """Why a file's helper calls have no definition behind them, or None."""
    for n, name, why in fs.helpers_from:
        if not why:
            return f"line {n}: `exit-trap: helpers-from {name}` gives no reason"
        if name not in names:
            return (f"line {n}: `exit-trap: helpers-from {name}` names a "
                    f"file that does not provide the trap helpers")
    if not fs.calls or direct_provider(fs) or fs.helpers_from:
        return None
    if any(b in names for b in fs.sources):
        return None
    return (f"line {fs.calls[0]}: calls axl_trap_exit/axl_trap_cleanup but "
            "sources none of " + ", ".join(sorted(PROVIDERS)) +
            " (nor a file that does): the call is `command not found` and "
            "installs NO trap. Source one, or say what provides it: "
            "`# exit-trap: helpers-from <file> -- <why>`")


# The detector's control: every line ending in `# BARE` must be flagged, and
# nothing else; a line `# BARE-BELOW` expects the line after it (a trap whose
# line cannot end in a comment). A handler spanning lines is flagged at its
# first line.
CONTROL = r"""#!/bin/bash
trap 'rm -rf "$W"' EXIT                                   # BARE
trap "rm -rf '$W'" EXIT                                   # BARE
trap cleanup EXIT                                         # BARE
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT                   # BARE
trap -- 'test_cleanup' EXIT                               # BARE
trap 'cleanup' INT EXIT TERM                              # BARE
if true; then trap 'a; b' EXIT; fi                        # BARE
( trap cleanup 0 )                                        # BARE
f() { rm -rf "$W"; }; trap f SIGEXIT                      # BARE
trap 'test_cleanup                                        # BARE
      kill "$PID" 2>/dev/null' EXIT
trap $'echo \'x\'' EXIT                                   # BARE
# exit-trap: bare --
trap 'x' EXIT                                             # BARE
    trap "kill $(jobs -p)" EXIT                           # BARE
builtin trap 'x' EXIT                                     # BARE
command trap 'x' EXIT                                     # BARE
case "$1" in a) trap 'x' EXIT ;; esac                     # BARE
case "$1" in
    b) trap 'x' EXIT ;;                                   # BARE
esac
# BARE-BELOW
trap 'x' \
    EXIT
f() { trap 'x' EXIT; }                                    # BARE
f() {
    trap 'x' EXIT                                         # BARE
}
y=$(trap 'x' EXIT; echo)                                  # BARE
trap 'x' exit                                             # BARE
trap 'x' Exit                                             # BARE
trap 'x' 00                                               # BARE
trap 'x' +0                                               # BARE
function g { trap 'x' EXIT; }                             # BARE
function h() { trap 'x' EXIT; }                           # BARE
function k {
    trap 'x' EXIT                                         # BARE
}
cmd='rm -rf x'; trap "$cmd" EXIT                          # BARE
trap "$1" EXIT                                            # BARE
trap "$@" EXIT                                            # BARE
trap - EXIT
trap '' EXIT
trap "" EXIT
prev=$(axl_exit_trap_cmd)
trap "$prev" EXIT
_saved="$(axl_exit_trap_cmd)"
trap "${_saved}" EXIT
trap -p EXIT
trap 'cleanup' INT TERM
trap 'x' EXIT0
axl_trap_exit 'rm -rf "$W"'
# trap 'rm -rf "$W"' EXIT
echo "trap 'rm -rf x' EXIT"
s='trap cleanup EXIT'
x=$'1: trap \'cleanup\' EXIT'
cat > f.sh <<'EOF'
trap 'rm -rf "$W"' EXIT
EOF
cat > g.sh <<-EOF
	trap "rm -rf $W" EXIT
	EOF
trap 'x' EXIT   # exit-trap: bare -- the guard itself
# exit-trap: bare -- installed alone, no axl-common.sh beside it
trap "[[ \$BASHPID == $BASHPID ]] && cleanup" EXIT
grep trap file EXIT
echo function trap 'x' EXIT
echo done
"""

# Rule 2's control: each small file, and whether its helper calls are backed.
SOURCE_CONTROL: dict[str, tuple[str, bool]] = {
    "a.sh": ('source "$D/axl-trap.sh"\naxl_trap_exit x\n', True),
    "b.sh": ('. "$D/common-test.sh" || exit 1\naxl_trap_cleanup x\n', True),
    "c.sh": ('set -u\naxl_trap_exit x\n', False),
    "lib/d-lib.sh": ('source "$(dirname "$0")/../axl-common.sh"\n', True),
    "e.sh": ('source "$D/lib/d-lib.sh"\naxl_trap_exit x\n', True),
    "lib/f-lib.sh": ('# exit-trap: helpers-from d-lib.sh -- sourced after it\n'
                     'f() { axl_trap_exit x; }\n', True),
    "lib/g-lib.sh": ('# exit-trap: helpers-from d-lib.sh --\n'
                     'axl_trap_exit x\n', False),
    "lib/h-lib.sh": ('# exit-trap: helpers-from nothing.sh -- why\n'
                     'axl_trap_exit x\n', False),
    "i.sh": ('echo "source axl-trap.sh"\naxl_trap_exit x\n', False),
    "j.sh": ('# source "$D/axl-trap.sh"\naxl_trap_exit x\n', False),
    "k.sh": ('axl_trap_exit() { trap "$1" EXIT; }\naxl_trap_exit x\n', True),
    "l.sh": ('source "$D/lib/f-lib.sh"\naxl_trap_exit x\n', False),
    "m.sh": ("cat > t.sh <<'EOF'\naxl_trap_exit x\nEOF\n", True),
    "n.sh": ('x=1 axl_trap_exit y\n', False),
    "o.sh": ('if true; then axl_trap_cleanup x; fi\n', False),
}

# The file selection's control: (path, first line, read?).
SCOPE_CONTROL: tuple[tuple[str, bytes, bool], ...] = (
    ("lib/x.sh", b"# shellcheck shell=bash", True),
    ("bin/tool", b"#!/bin/bash", True),
    ("bin/tool2", b"#!/usr/bin/env bash", True),
    ("bin/tool3", b"#!/bin/sh -e", True),
    ("bin/tool4", b"#! /bin/bash", True),
    ("bin/tool5", b"#!/bin/dash", True),
    ("bin/py", b"#!/usr/bin/env python3", False),
    ("bin/zsh", b"#!/bin/zsh", False),
    ("bin/bashdb", b"#!/usr/bin/bashdb", False),
    ("README", b"hello", False),
)


def control_ok() -> bool:
    lines = CONTROL.split("\n")
    want = sorted(
        [n for n, ln in enumerate(lines, 1) if ln.rstrip().endswith("# BARE")]
        + [n + 1 for n, ln in enumerate(lines, 1)
           if ln.strip() == "# BARE-BELOW"])
    try:
        got = scan(CONTROL).bare
        scans = {rel: scan(t) for rel, (t, _) in SOURCE_CONTROL.items()}
    except LexError as e:
        print(f"check-exit-trap: FAIL — the detector cannot lex its own "
              f"control: {e}")
        return False
    ok = True
    if got != want:
        print("check-exit-trap: FAIL — the detector's control: it must flag "
              f"lines {want} of its fixture and flagged {got}. Its silence "
              "over the tree would mean nothing.")
        ok = False
    names = provider_names(scans)
    wrong = [rel for rel, (_, good) in SOURCE_CONTROL.items()
             if (source_problem(scans[rel], names) is None) != good]
    if wrong:
        print("check-exit-trap: FAIL — the detector's source control: wrong "
              f"verdict for {wrong}. It cannot tell a helper call with no "
              "definition behind it.")
        ok = False
    wrong = [rel for rel, head, read in SCOPE_CONTROL
             if is_shell(rel, head) != read]
    if wrong:
        print("check-exit-trap: FAIL — the detector's scope control: wrong "
              f"selection for {wrong}. It cannot tell which files are shell.")
        ok = False
    return ok


def main(argv: list[str]) -> int:
    if not control_ok():
        return 1
    tree = not argv
    try:
        files = [Path(a).resolve() for a in argv] if argv else tracked_shell_files(ROOT)
    except (OSError, subprocess.CalledProcessError) as e:
        print(f"check-exit-trap: CANNOT RUN — listing the tree failed: {e}")
        return 1
    if not files:
        print(f"check-exit-trap: CANNOT RUN — no shell files under {ROOT}")
        return 1
    errors: list[str] = []
    scans: dict[str, FileScan] = {}
    texts: dict[str, list[str]] = {}
    for path in files:
        rel = str(path.relative_to(ROOT) if path.is_relative_to(ROOT)
                  else path)
        try:
            text = path.read_text(encoding="utf-8", errors="surrogateescape")
        except OSError as e:
            errors.append(f"  {rel}: unreadable: {e}")
            continue
        try:
            scans[rel] = scan(text)
        except LexError as e:
            errors.append(f"  {rel}: cannot lex: {e}")
            continue
        texts[rel] = text.split("\n")
    if errors:
        print("check-exit-trap: CANNOT RUN — files it could not judge:")
        print("\n".join(errors))
        return 1
    if tree:
        missing = [r for r in REQUIRED_IN_SCOPE if r not in scans]
        if missing:
            print("check-exit-trap: FAIL — the file selection missed "
                  f"{missing}: it is not reading the shell it must.")
            return 1
    bad: list[str] = []
    excluded = 0
    for rel, why in EXCLUSIONS.items():
        if rel not in scans:
            if tree:
                bad.append(f"  {rel}: listed in EXCLUSIONS but not read "
                           "(gone, renamed or no longer shell)")
            continue
        if not scans[rel].bare:
            bad.append(f"  {rel}: listed in EXCLUSIONS but has no bare EXIT "
                       f"trap any more -- remove the entry (it read: {why})")
    for rel, fs in scans.items():
        if rel in EXCLUSIONS:
            excluded += len(fs.bare)
            continue
        bad += [f"  {rel}:{h}: {texts[rel][h - 1].strip()}" for h in fs.bare]
    names = provider_names(scans)
    unbacked = [f"  {rel}: {p}" for rel, fs in scans.items()
                if (p := source_problem(fs, names)) is not None]
    if bad:
        print("check-exit-trap: FAIL — a bare command EXIT trap:")
        print("\n".join(bad))
        print("\n  Use axl_trap_exit CMD (scripts/axl-trap.sh): a child forked "
              "before it resets\n  its traps runs a bare EXIT trap on a signal, "
              "in the child. If a site must\n  stay bare, say why: "
              "`# exit-trap: bare -- <why>`.")
    if unbacked:
        print("check-exit-trap: FAIL — a trap helper called with nothing "
              "defining it:")
        print("\n".join(unbacked))
    if bad or unbacked:
        return 1
    seen = sum(fs.seen for fs in scans.values())
    calls = sum(len(fs.calls) for fs in scans.values())
    relying = sum(1 for fs in scans.values() if fs.helpers_from)
    if tree and (seen == 0 or calls < CALL_FLOOR):
        print(f"check-exit-trap: FAIL — read {len(files)} files and found "
              f"{seen} EXIT traps and {calls} trap-helper calls (floor "
              f"{CALL_FLOOR}); the tree has far more, so this read almost "
              "nothing.")
        return 1
    print(f"check-exit-trap: clean ({len(files)} files, {seen} EXIT traps, "
          f"{calls} helper calls, none bare; {excluded} excluded in "
          f"{len(EXCLUSIONS)} file(s); {relying} file(s) rely on "
          "helpers-from).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
