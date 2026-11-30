#!/usr/bin/env python3
"""py-calls.py -- which Python files do NOT call a function (test-pinned-cmake.sh).

    py-calls.py --call NAME [--shell WORD] FILE...

A file calls NAME when its syntax tree holds a call of NAME -- `NAME(...)` or
`x.NAME(...)` -- or, with --shell, when it hands WORD (as a word) to a SHELL
to run: inside the command of an argv list that starts `bash -c` or `sh -c`
(a path to either too), or in a string argument of an exec call --
subprocess.* or os.exec* / os.spawn* / os.system / os.popen. A docstring, a
comment, or a message string (`print("call WORD first")`) only NAMES it and
calls nothing, which is the point: a grep for the name was satisfied by one.

Prints each file that does not, one per line. Exit 0 when every file does, 1
when one does not, 2 when a file could not be read or parsed (said on stderr:
an unread file is not a file that calls nothing).
"""
from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path


def _strings(node: ast.AST) -> list[str]:
    return [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


_SHELLS = ("bash", "sh")
_EXEC = re.compile(r"^(subprocess\.\w+|os\.(exec\w*|spawn\w*|system|popen))$")


def _dotted(f: ast.expr) -> str:
    """`a.b.c` for a Name/Attribute chain, else ""."""
    parts: list[str] = []
    while isinstance(f, ast.Attribute):
        parts.append(f.attr)
        f = f.value
    if not isinstance(f, ast.Name):
        return ""
    parts.append(f.id)
    return ".".join(reversed(parts))


def _shell_command(node: ast.AST) -> ast.expr | None:
    """The command of an argv list literal `[bash|sh, "-c", COMMAND, ...]`."""
    if not isinstance(node, ast.List | ast.Tuple) or len(node.elts) < 3:
        return None
    sh, c = node.elts[0], node.elts[1]
    if (isinstance(sh, ast.Constant) and isinstance(sh.value, str)
            and sh.value.rsplit("/", 1)[-1] in _SHELLS
            and isinstance(c, ast.Constant) and c.value == "-c"):
        return node.elts[2]
    return None


def calls(tree: ast.AST, name: str, shell: str | None) -> bool:
    """@tree calls @name, or hands @shell to a shell (the module docstring)."""
    word = re.compile(rf"(?<![\w-]){re.escape(shell)}(?![\w-])") if shell else None
    for node in ast.walk(tree):
        if word is not None:
            cmd = _shell_command(node)
            if cmd is not None and any(word.search(s) for s in _strings(cmd)):
                return True
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if (isinstance(f, ast.Name) and f.id == name) or (isinstance(f, ast.Attribute)
                                                         and f.attr == name):
            return True
        if word is not None and _EXEC.match(_dotted(f)):
            args: list[ast.AST] = [*node.args, *(k.value for k in node.keywords)]
            if any(word.search(s) for a in args for s in _strings(a)):
                return True
    return False


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="which Python files do not call a function")
    ap.add_argument("--call", required=True, help="the function's name")
    ap.add_argument("--shell", help="a shell word that, in a string handed to a call, counts too")
    ap.add_argument("files", nargs="*", type=Path)
    a = ap.parse_args(argv)
    rc = 0
    for f in a.files:
        try:
            tree = ast.parse(f.read_bytes(), filename=str(f))
        except (OSError, SyntaxError, ValueError) as e:
            print(f"py-calls: cannot read {f}: {e}", file=sys.stderr)
            return 2
        if not calls(tree, a.call, a.shell):
            print(f)
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
