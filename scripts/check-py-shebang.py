#!/usr/bin/env python3
"""check-py-shebang.py -- a Python script runs without a `python3` prefix.

Every TRACKED .py with an `if __name__ == "__main__":` entry point (at the
start of a line) is a script: it must start `#!/usr/bin/env python3` and be
committed executable (git mode 100755). Both forms then work --
`scripts/x.py` and `python3 scripts/x.py` -- and a caller may use either.

Exempt: a package's `__main__.py`. It runs as `python3 -m <package>` and
cannot run by path (its `from <package> import ...` needs the package's
parent on sys.path, not its own directory), so the direct form would be a
broken promise, not a convenience.

The mode AND the content are read from git's INDEX (`git ls-files -s`, then
`git cat-file --batch` on each blob), which is what a checkout gets: a
`chmod +x` or a shebang never staged is not yet fixed, and is reported.

A gate that read nothing cannot be clean: git failing, or a tree with no
entry point at all, is a FAILURE (this repo has dozens).

Usage: scripts/check-py-shebang.py [--root DIR]   (default: this checkout)
Exit:  0 clean, 1 offenders or nothing read.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

SHEBANG = "#!/usr/bin/env python3"
EXEC_MODE = "100755"
MAIN_RE = re.compile(r"""^if __name__ == (['"])__main__\1:""", re.M)


def tracked_py(root: Path) -> list[tuple[str, str, str]] | str:
    """(mode, blob, path) of every tracked .py, as the index has it, or why
    git could not say."""
    try:
        # -z: NUL-separated and never C-quoted, so a path is named exactly.
        res = subprocess.run(["git", "-C", str(root), "ls-files", "-s", "-z", "--", "*.py"],
                             capture_output=True, text=True, check=False)
    except OSError as e:
        return f"git could not run: {e}"
    if res.returncode != 0:
        return f"git ls-files failed (exit {res.returncode}): {res.stderr.strip()}"
    out: list[tuple[str, str, str]] = []
    for line in res.stdout.split("\0"):
        if not line:
            continue
        meta, _, path = line.partition("\t")
        fields = meta.split(" ")
        out.append((fields[0], fields[1], path))
    return out


def blobs(root: Path, shas: list[str]) -> dict[str, bytes] | str:
    """Each blob's content, by id, from one `git cat-file --batch`, or why not."""
    try:
        res = subprocess.run(["git", "-C", str(root), "cat-file", "--batch"],
                             input="".join(f"{s}\n" for s in shas).encode(),
                             capture_output=True, check=False)
    except OSError as e:
        return f"git could not run: {e}"
    if res.returncode != 0:
        return f"git cat-file failed (exit {res.returncode}): {res.stderr.decode(errors='replace').strip()}"
    out: dict[str, bytes] = {}
    data, pos = res.stdout, 0
    while pos < len(data):
        nl = data.index(b"\n", pos)
        head = data[pos:nl].decode().split(" ")
        if len(head) != 3:
            return f"git cat-file answered {data[pos:nl][:80]!r}"
        size = int(head[2])
        out[head[0]] = data[nl + 1:nl + 1 + size]
        pos = nl + 1 + size + 1
    return out


def problems(files: list[tuple[str, str, str]], content: dict[str, bytes]) -> tuple[list[str], int]:
    """Each entry-point script's problems, and how many scripts were read."""
    bad: list[str] = []
    scripts = 0
    for mode, blob, rel in files:
        if Path(rel).name == "__main__.py":
            continue
        if blob not in content:
            bad.append(f"{rel}: its blob {blob} is not in the object store")
            continue
        text = content[blob].decode("utf-8", errors="replace")
        if not MAIN_RE.search(text):
            continue
        scripts += 1
        first = text.split("\n", 1)[0]
        if first != SHEBANG:
            bad.append(f"{rel}: line 1 is {first[:60]!r}, not {SHEBANG!r}")
        if mode != EXEC_MODE:
            bad.append(f"{rel}: git mode {mode}, not {EXEC_MODE} (git update-index --chmod=+x {rel})")
    return bad, scripts


def main() -> int:
    ap = argparse.ArgumentParser(description="every Python entry point runs by path")
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    root: Path = ap.parse_args().root.resolve()
    files = tracked_py(root)
    if isinstance(files, str):
        print(f"check-py-shebang: FAIL -- {files}")
        return 1
    content = blobs(root, sorted({b for _, b, _ in files}))
    if isinstance(content, str):
        print(f"check-py-shebang: FAIL -- {content}")
        return 1
    bad, scripts = problems(files, content)
    if scripts == 0:
        print(f"check-py-shebang: FAIL -- no tracked .py with a __main__ entry point under {root}: "
              "nothing was checked")
        return 1
    if bad:
        print(f"check-py-shebang: FAIL -- {len(bad)} problem(s) in {scripts} entry-point script(s):")
        for b in bad:
            print(f"    {b}")
        return 1
    print(f"check-py-shebang: clean -- {scripts} entry-point script(s) start {SHEBANG!r} "
          f"and are mode {EXEC_MODE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
