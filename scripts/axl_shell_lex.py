# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AximCode
"""Just enough of bash's lexer for the shell-reading gates.

Shared by check-exit-trap.py and check-pipefail-sigpipe.py, which judge the
same files and must agree on what a command, a quote, a heredoc and a
comment are. A line grep cannot: the shapes that matter span lines (a quoted
handler, a pipeline continued after `|`), hide in heredoc bodies that are a
FIXTURE's code rather than this file's (skipped), or sit inside a quoted
string or a comment (skipped).

ShellLexer.run() walks a file and records every PIPELINE of two or more
commands -- each Stage with its words and its redirections -- including
those inside `$(...)` at any depth. A subclass watches each command word
through command() and each word through on_word(). A file it cannot lex to
the end (an unterminated quote, heredoc or substitution) raises LexError:
the gates FAIL on it rather than skip it, because a file they cannot read is
a file they cannot vouch for.

What it does not lex: backquotes (skipped as one word), arithmetic `((..))`,
`coproc`, aliases, and a word built by `eval` or `bash -c` (data until run).
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

# A `#!` line that runs bash or sh (dash too): directly, or through env.
SHEBANG_RE = re.compile(
    rb"^#![ \t]*(/usr/bin/env[ \t]+)?(\S*/)?(ba|da)?sh([ \t]|$)")
# Words after which the next word is again a command.
KEYWORDS: frozenset[str] = frozenset({
    "then", "do", "else", "elif", "if", "while", "until", "!", "time", "{",
    "builtin", "command", "exec",
})
ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\[[^]]*\])?\+?=")
OPS = ";&|()<>"


class LexError(Exception):
    """The file could not be lexed to its end."""


@dataclass
class Word:
    raw: str        # source text of the word
    value: str      # the word with its quoting removed (expansions kept raw)
    line: int       # 1-based line the word starts on


@dataclass
class Stage:
    """One command of a pipeline: its words from the command word on, and
    its redirections as (operator, target) -- a heredoc's target is its
    delimiter, its body is not kept."""
    line: int
    words: list[Word] = field(default_factory=lambda: list[Word]())
    redirs: list[tuple[str, str]] = field(
        default_factory=lambda: list[tuple[str, str]]())


class ShellLexer:
    """Walks a shell file; records its pipelines in `pipelines`."""

    def __init__(self, text: str) -> None:
        self.s = text
        self.n = len(text)
        self.line = 1
        self.heredocs: list[tuple[str, bool]] = []
        self.pipelines: list[list[Stage]] = []

    # -- hooks --------------------------------------------------------------

    def on_word(self, w: Word) -> None:
        """Every word run() reads, command word or not."""

    def command(self, w: Word, i: int, stage: Stage) -> tuple[int, bool]:
        """A word at a command position that is not a keyword or an
        assignment. Return the index to resume at and whether the NEXT word
        is again at a command position. Words a hook consumes itself (with
        _cmd_words) belong in stage.words."""
        del w, stage
        return i, False

    # -- low-level ----------------------------------------------------------

    def _adv(self, i: int, k: int = 1) -> int:
        self.line += self.s.count("\n", i, i + k)
        return i + k

    def _single(self, i: int) -> tuple[int, str]:
        """At an opening ', return (index past the closing ', contents)."""
        j = self.s.find("'", i + 1)
        if j < 0:
            raise LexError(f"line {self.line}: unterminated single quote")
        body = self.s[i + 1:j]
        return self._adv(i, j + 1 - i), body

    def _ansi(self, i: int) -> tuple[int, str]:
        """At $', return (index past the closing ', rough contents)."""
        j = i + 2
        out: list[str] = []
        while j < self.n:
            c = self.s[j]
            if c == "\\" and j + 1 < self.n:
                out.append(self.s[j + 1])
                j += 2
                continue
            if c == "'":
                return self._adv(i, j + 1 - i), "".join(out)
            out.append(c)
            j += 1
        raise LexError(f"line {self.line}: unterminated $'...'")

    def _double(self, i: int) -> tuple[int, str]:
        """At an opening ", return (index past the closing ", contents)."""
        j = i + 1
        out: list[str] = []
        start_line = self.line
        while j < self.n:
            c = self.s[j]
            if c == "\\" and j + 1 < self.n:
                out.append(self.s[j:j + 2])
                j = self._adv(j, 2)
                continue
            if c == '"':
                return j + 1, "".join(out)
            if c == "$" and self.s.startswith("$(", j):
                k = self._cmdsub(j)
                out.append(self.s[j:k])
                j = k
                continue
            if c == "`":
                k = self._backtick(j)
                out.append(self.s[j:k])
                j = k
                continue
            out.append(c)
            j = self._adv(j)
        raise LexError(f"line {start_line}: unterminated double quote")

    def _backtick(self, i: int) -> int:
        j = i + 1
        while j < self.n:
            c = self.s[j]
            if c == "\\":
                j = self._adv(j, 2)
                continue
            if c == "`":
                return j + 1
            j = self._adv(j)
        raise LexError(f"line {self.line}: unterminated backquote")

    def _braced(self, i: int) -> int:
        """At ${, return the index past the matching }."""
        depth = 0
        j = i + 1
        while j < self.n:
            c = self.s[j]
            if c == "\\":
                j = self._adv(j, 2)
                continue
            if c == "'":
                j, _ = self._single(j)
                continue
            if c == '"':
                j, _ = self._double(j)
                continue
            if c == "$" and self.s.startswith("$(", j):
                j = self._cmdsub(j)
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return j + 1
            j = self._adv(j)
        raise LexError(f"line {self.line}: unterminated ${{...}}")

    def _arith(self, i: int) -> int:
        """At ((, return the index past the matching )). Arithmetic is not
        lexed as commands: its `<<` is a shift, not a heredoc."""
        depth = 0
        j = i
        while j < self.n:
            c = self.s[j]
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    return j + 1
            j = self._adv(j)
        raise LexError(f"line {self.line}: unterminated ((...))")

    def _cmdsub(self, i: int) -> int:
        """At $( or $((, return the index past the matching )."""
        if self.s.startswith("$((", i):
            return self._arith(i + 1)
        return self.run(i + 2, until_paren=True)

    # -- words --------------------------------------------------------------

    def _word(self, i: int) -> tuple[int, Word]:
        start, line = i, self.line
        val: list[str] = []
        while i < self.n:
            c = self.s[i]
            if c in " \t\n" or c in OPS:
                break
            if c == "\\":
                if self.s.startswith("\\\n", i):
                    i = self._adv(i, 2)
                    continue
                val.append(self.s[i + 1:i + 2])
                i = self._adv(i, 2)
                continue
            if c == "'":
                i, body = self._single(i)
                val.append(body)
                continue
            if c == '"':
                i, body = self._double(i)
                val.append(body)
                continue
            if c == "$" and self.s.startswith("$'", i):
                i, body = self._ansi(i)
                val.append(body)
                continue
            if c == "$" and self.s.startswith("$(", i):
                k = self._cmdsub(i)
                val.append(self.s[i:k])
                i = k
                continue
            if c == "$" and self.s.startswith("${", i):
                k = self._braced(i)
                val.append(self.s[i:k])
                i = k
                continue
            if c == "`":
                k = self._backtick(i)
                val.append(self.s[i:k])
                i = k
                continue
            val.append(c)
            i += 1
        return i, Word(self.s[start:i], "".join(val), line)

    def _heredoc_bodies(self, i: int) -> int:
        """At the start of a line after heredoc operators: skip their bodies."""
        for delim, strip_tabs in self.heredocs:
            while True:
                if i >= self.n:
                    raise LexError(f"unterminated heredoc <<{delim}")
                j = self.s.find("\n", i)
                end = self.n if j < 0 else j
                body = self.s[i:end]
                if strip_tabs:
                    body = body.lstrip("\t")
                i = self._adv(i, (end - i) + (0 if j < 0 else 1))
                if body == delim:
                    break
        self.heredocs = []
        return i

    # -- commands -----------------------------------------------------------

    def _skip_blank(self, i: int) -> int:
        while i < self.n:
            if self.s[i] in " \t":
                i += 1
            elif self.s.startswith("\\\n", i):
                i = self._adv(i, 2)
            else:
                break
        return i

    def _cmd_words(self, i: int, out: list[Word]) -> int:
        """Collect a simple command's remaining words, up to its terminator."""
        while True:
            i = self._skip_blank(i)
            if i >= self.n or self.s[i] in "\n#" or self.s[i] in OPS:
                return i
            i, w = self._word(i)
            self.on_word(w)
            out.append(w)

    def run(self, i: int = 0, until_paren: bool = False) -> int:
        cmd = True
        depth = 0
        # The pipeline being read, the command being read, and whether the
        # next command is piped into (a `|` was read and no command since:
        # it survives a newline, `a |\n b` being one pipeline).
        pipe: list[Stage] = []
        stage: Stage | None = None
        piped = False

        def close() -> None:
            if len(pipe) > 1:
                self.pipelines.append(list(pipe))
            pipe.clear()

        while i < self.n:
            c = self.s[i]
            if c in " \t":
                i += 1
                continue
            if self.s.startswith("\\\n", i):
                i = self._adv(i, 2)
                continue
            if c == "\n":
                i = self._adv(i)
                cmd = True
                stage = None
                if self.heredocs:
                    i = self._heredoc_bodies(i)
                continue
            if c == "#":
                j = self.s.find("\n", i)
                i = self.n if j < 0 else j
                continue
            if c == "<" and self.s.startswith("<<", i) \
                    and not self.s.startswith("<<<", i):
                strip_tabs = self.s.startswith("<<-", i)
                i = self._skip_blank(i + (3 if strip_tabs else 2))
                i, w = self._word(i)
                if not w.value:
                    raise LexError(f"line {w.line}: heredoc with no delimiter")
                self.heredocs.append((w.value, strip_tabs))
                if stage is not None:
                    stage.redirs.append(("<<-" if strip_tabs else "<<",
                                         w.value))
                continue
            if c in "<>" and self.s.startswith("(", i + 1):
                # A process substitution: its commands are its own, as in a
                # $(...) -- not this stage's, and not a subshell joining
                # this pipeline.
                line = self.line
                k = self.run(i + 2, until_paren=True)
                if stage is not None:
                    stage.words.append(Word(self.s[i:k], self.s[i:k], line))
                i = k
                continue
            if c in "<>":
                k = i + 1
                while k < self.n and self.s[k] in "<>&|":
                    k += 1
                op = self.s[i:k]
                i = self._skip_blank(k)
                target = ""
                if i < self.n and self.s[i] not in "\n" + OPS:
                    i, w = self._word(i)
                    target = w.raw
                if stage is not None:
                    stage.redirs.append((op, target))
                continue
            if c == "(" and cmd and self.s.startswith("((", i):
                i = self._arith(i)
                cmd = False
                continue
            if c == "(":
                depth += 1
                i += 1
                cmd = True
                stage = None
                continue
            if c == ")":
                if until_paren and depth == 0:
                    close()
                    return i + 1
                depth -= 1
                i += 1
                cmd = True
                stage = None
                continue
            if c in ";&|":
                if self.s.startswith("||", i) or self.s.startswith("&&", i):
                    i += 2
                    piped = False
                elif self.s.startswith("|&", i) or c == "|":
                    i += 2 if self.s.startswith("|&", i) else 1
                    piped = True
                else:
                    i += 1
                    piped = False
                cmd = True
                stage = None
                continue
            i, w = self._word(i)
            self.on_word(w)
            if not cmd:
                if stage is not None:
                    stage.words.append(w)
                continue
            if w.value in KEYWORDS or ASSIGN_RE.match(w.raw):
                cmd = True
                continue
            stage = Stage(w.line, [w])
            if not piped:
                close()
            pipe.append(stage)
            piped = False
            i, cmd = self.command(w, i, stage)
        close()
        if until_paren:
            raise LexError(f"line {self.line}: unterminated $(...)")
        if self.heredocs:
            raise LexError(f"unterminated heredoc <<{self.heredocs[0][0]}")
        return i


def is_shell(rel: str, head: bytes) -> bool:
    """A file the shell gates read: `*.sh`, or a #! line that runs bash or
    sh."""
    return rel.endswith(".sh") or bool(SHEBANG_RE.match(head))


def tracked_shell_files(root: Path) -> list[Path]:
    """Every tracked file under ROOT that is_shell() selects."""
    out = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=root, check=True, stdout=subprocess.PIPE,
    ).stdout
    files: list[Path] = []
    for n in out.split(b"\0"):
        if not n:
            continue
        path = root / n.decode()
        if not path.is_file():          # a submodule's gitlink, a dead link
            continue
        with path.open("rb") as f:
            head = f.readline(256)
        if is_shell(n.decode(), head):
            files.append(path)
    return files
