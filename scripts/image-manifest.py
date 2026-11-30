#!/usr/bin/env python3
"""image-manifest.py -- hash a build tree's images; diff two manifests.

Test selection (docs/AXL-Test-Selection-Design.md §4.1-4.2) runs what a change
can reach by comparing image BYTES: an image that never linked the changed
code comes out byte-identical (--gc-sections, selective archive linking), and
a byte comparison sees every kind of change -- a header, a struct layout, an
inlined or static function, a rename -- that a symbol or file-name map
cannot.

  snapshot --tree DIR --out FILE    hash every image <DIR>/axl-images.txt
                                    declares (CMake's registry), sorted
  diff BASE NOW                     print the images that changed between two
                                    manifests: modified, added or removed
  tree-id --repo DIR                the source content key: the git tree hash of
                                    the tracked files as they are in the work tree
  record --tree DIR --repo DIR --content ID --since EPOCH
                                    snapshot to <DIR>/.image-manifests/<ID>.txt,
                                    filed by the source content it was built
                                    from -- only when the bytes are provably that
                                    content's: the content the build started at
                                    (--content) unchanged, no tracked file written
                                    since it started (--since: a stash or an edit
                                    reverted mid-build), no submodule with
                                    uncommitted changes, and no untracked (or
                                    staged-new) file among the build's inputs
                                    (ninja's -t inputs and -t deps). A snapshot
                                    filed under the wrong content makes the
                                    selector pick NOTHING for the change.

Exit 0 when the command did its job (record also exits 0 when it declines,
saying why); 2 when it could not: a declared image missing on disk, an
unreadable manifest, git failing. A missing answer is never an empty one.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REGISTRY = "axl-images.txt"
STORE = ".image-manifests"


class ManifestError(Exception):
    """A manifest could not be made or read; the message names the cause."""


def snapshot(tree: Path) -> dict[str, str]:
    """Hash every image the tree's registry declares: path -> sha256."""
    reg = tree / REGISTRY
    try:
        paths = [p for p in reg.read_text(encoding="utf-8").splitlines() if p]
    except OSError as e:
        raise ManifestError(f"{reg}: cannot read: {e.strerror}") from None
    out: dict[str, str] = {}
    for rel in paths:
        try:
            out[rel] = hashlib.sha256((tree / rel).read_bytes()).hexdigest()
        except FileNotFoundError:
            raise ManifestError(f"{rel}: in {REGISTRY} but not built") from None
        except OSError as e:
            raise ManifestError(f"{rel}: cannot read: {e.strerror}") from None
    return out


def render(manifest: dict[str, str]) -> str:
    return "".join(f"{h}  {p}\n" for p, h in sorted(manifest.items()))


HEX = frozenset("0123456789abcdef")


def parse(path: Path) -> dict[str, str]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        raise ManifestError(f"{path}: cannot read: {e.strerror}") from None
    out: dict[str, str] = {}
    for n, line in enumerate(text.splitlines(), 1):
        h, sep, p = line.partition("  ")
        if not sep or len(h) != 64 or not set(h) <= HEX or not p:
            raise ManifestError(f"{path}:{n}: not a manifest line: {line!r}")
        out[p] = h
    return out


def changed(base: dict[str, str], now: dict[str, str]) -> list[str]:
    """Images modified, added or removed between two manifests, sorted."""
    return sorted(p for p in base.keys() | now.keys() if base.get(p) != now.get(p))


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}")
    try:
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def run(argv: list[str], what: str, env: dict[str, str] | None = None) -> str:
    try:
        r = subprocess.run(argv, capture_output=True, text=True, env=env)
    except OSError as e:
        raise ManifestError(f"{what}: cannot run {argv[0]}: {e.strerror}") from None
    if r.returncode != 0:
        raise ManifestError(f"{what}: {r.stderr.strip() or f'exit {r.returncode}'}")
    return r.stdout


def git(repo: Path, *args: str) -> str:
    # --no-optional-locks: a status must not take .git/index.lock from under a
    # commit the developer runs meanwhile.
    return run(["git", "--no-optional-locks", "-C", str(repo), *args],
               f"git {' '.join(args)} in {repo}")


def build_inputs(tree: Path) -> set[Path]:
    """Every file the tree's build reads: explicit inputs and depfile headers."""
    found: set[Path] = set()
    for line in run(["ninja", "-C", str(tree), "-t", "inputs", "all"], f"ninja -t inputs in {tree}").splitlines():
        if line:
            found.add((tree / line).resolve())
    for line in run(["ninja", "-C", str(tree), "-t", "deps"], f"ninja -t deps in {tree}").splitlines():
        if line.startswith("    ") and line.strip():
            found.add((tree / line.strip()).resolve())
    return found


def content_state(repo: Path) -> tuple[str, set[str]]:
    """The git tree hash of the TRACKED files as they are in the work tree --
    what a build reads from the repository -- and every other file not
    ignored, relative to that same tree. Through a temporary index, so the
    developer's own index is never touched: read HEAD, take every tracked
    file's work-tree state (`add -u`: edits and deletions), write the tree.
    A commit of exactly this content has this as HEAD^{tree}. The "other"
    files are asked of the SAME temporary index, so a new file that is staged
    (`git add`) or intent-to-add (`add -N`) -- in no tree HEAD has -- counts
    as untracked here, not as part of the key. (A clean/eol filter would make
    the key the normalised bytes; this tree has none.)"""
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(d) / "index")}
        for args in (["read-tree", "HEAD"], ["add", "-u"]):
            run(["git", "--no-optional-locks", "-C", str(repo), *args],
                f"git {args[0]} (content of {repo})", env)
        key = run(["git", "--no-optional-locks", "-C", str(repo), "write-tree"],
                  f"git write-tree (content of {repo})", env).strip()
        others = run(["git", "--no-optional-locks", "-C", str(repo), "ls-files", "--others",
                      "--exclude-standard", "-z"], f"git ls-files (content of {repo})", env)
    return key, {rel for rel in others.split("\0") if rel}


def tree_id(repo: Path) -> str:
    """The source content key (content_state's tree hash)."""
    return content_state(repo)[0]


def dirty_submodule(repo: Path) -> str | None:
    """A submodule with uncommitted or untracked changes, or None. Its work
    tree is in no key -- only its commit is -- so a build of a dirty one would
    be filed under content that is not what was built."""
    out = git(repo, "status", "--porcelain=v2", "--ignore-submodules=none", "-z")
    recs = out.split("\0")
    i = 0
    while i < len(recs):
        rec = recs[i]
        i += 1
        # "1 XY sub mH mI mW hH hI path" (9 fields, the path last and free to
        # hold spaces) or "2 XY sub mH mI mW hH hI Xscore path" followed by
        # the ORIGINAL path as a record of its own -- skipped, so a file named
        # like a status line is never read as one. sub = "S<c><m><u>": m =
        # tracked changes inside it, u = untracked files inside it.
        kind = rec[:2]
        if kind == "2 ":
            i += 1
        if kind not in ("1 ", "2 "):
            continue
        f = rec.split(" ", 9 if kind == "2 " else 8)
        if len(f) < (10 if kind == "2 " else 9) or len(f[2]) != 4 or f[2][0] != "S":
            continue
        if f[2][2] == "M" or f[2][3] == "U":
            return f[-1]
    return None


def why_not_content(repo: Path, key: str, others: set[str], content_before: str | None,
                    since: float | None, tree: Path) -> str | None:
    """Why this build's bytes may not be those of the content @key, or None
    when they are."""
    if content_before is not None and content_before != key:
        return f"the sources changed during the build ({content_before} -> {key})"
    if since is not None:
        # The same content before and after does not prove the build read it:
        # an edit reverted mid-build compiled the edit. Any tracked file
        # rewritten since the build began is that, or a stash.
        # --recurse-submodules: a file inside one, edited and reverted, is
        # no change to the key (only the submodule's commit is) yet the
        # build compiled the edit.
        for rel in git(repo, "ls-files", "--recurse-submodules", "-z").split("\0"):
            try:
                if rel and (repo / rel).stat().st_mtime >= since:
                    return f"{rel} was written during the build; the bytes may not be {key}'s"
            except FileNotFoundError:
                continue
    sub = dirty_submodule(repo)
    if sub is not None:
        return f"submodule {sub} has uncommitted changes; the bytes are not any recorded content"
    untracked = {(repo / rel).resolve() for rel in others}
    if untracked:
        inputs = build_inputs(tree) & untracked
        if inputs:
            first = sorted(inputs)[0].relative_to(repo.resolve())
            return f"{first} is a build input git does not track"
    return None


def record(tree: Path, repo: Path, content_before: str | None = None,
           since: float | None = None) -> str:
    """Snapshot to the store under the source content it was built from,
    when the bytes are provably that content's; the line to print."""
    key, others = content_state(repo)
    why = why_not_content(repo, key, others, content_before, since, tree)
    if why is not None:
        return f"image-manifest: not recorded -- {why}"
    now = snapshot(tree)
    dest = tree / STORE / f"{key}.txt"
    lines: list[str] = []
    if dest.exists():
        try:
            differ = changed(parse(dest), now)
        except ManifestError as e:
            lines.append(f"image-manifest: WARNING: {key}: the earlier manifest was unreadable "
                         f"({e}); replaced")
            differ = []
        if differ:
            lines.append(f"image-manifest: WARNING: {key}: {len(differ)} image(s) differ from "
                         f"this content's last build -- a nondeterministic build")
    write_atomic(dest, render(now))
    lines.append(f"image-manifest: recorded {key} ({len(now)} images)")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="hash a build tree's images; diff two manifests")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("snapshot")
    s.add_argument("--tree", type=Path, required=True)
    s.add_argument("--out", type=Path, required=True)
    d = sub.add_parser("diff")
    d.add_argument("base", type=Path)
    d.add_argument("now", type=Path)
    r = sub.add_parser("record")
    r.add_argument("--tree", type=Path, required=True)
    r.add_argument("--repo", type=Path, required=True)
    # Both REQUIRED: record belongs right after a build (axl-build.sh). Run
    # on its own it would file whatever images are on disk -- possibly built
    # from older sources -- under the content as it is now.
    r.add_argument("--content", required=True,
                   help="the source content (tree-id) when the build started")
    i = sub.add_parser("tree-id")
    i.add_argument("--repo", type=Path, required=True)
    r.add_argument("--since", type=float, required=True,
                   help="when the build started (epoch seconds)")
    args = ap.parse_args()
    try:
        if args.cmd == "snapshot":
            write_atomic(args.out, render(snapshot(args.tree)))
        elif args.cmd == "diff":
            for p in changed(parse(args.base), parse(args.now)):
                print(p)
        elif args.cmd == "tree-id":
            print(tree_id(args.repo))
        else:
            print(record(args.tree, args.repo, args.content, args.since))
    except ManifestError as e:
        print(f"image-manifest: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
