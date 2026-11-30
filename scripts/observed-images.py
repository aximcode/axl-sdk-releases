#!/usr/bin/env python3
"""observed-images.py -- record which build-tree images a test run staged.

The staging points (axl_observe_staged: a test's test_build_image, both of
run-qemu.sh's paths, stage-lib.sh's img_put; axl_observe_mount: a --mount)
append `<sha256>  <path>` for every image they stage, or `UNOBSERVABLE
<path>` for one they could not see whole; lib/run-one.sh then calls `record`
after a GREEN attempt. An image
is credited by CONTENT -- a copy staged under another name counts -- against
the tree's registry (<tree>/axl-images.txt), so what is recorded is what the
test booted, not what a static read of its shell could find
(docs/AXL-Test-Selection-Design.md §4.3).

  record --tree DIR --arch A --test NAME --script PATH --staged FILE --store DIR

writes <store>/<NAME>@<A>.txt: `# script <sha256 of the test script>`, then
the images, sorted. A run of the same script MERGES with the record (a test
stages different things on different paths); a changed script starts over.
A green run that staged NOTHING records that it stages none (record is
called after GREEN attempts only, so an early crash never gets here); a run
that staged files none of which is an image of this tree, or one with an
UNOBSERVABLE line, records nothing, so the test stays unknown and the
selector runs it.

Exit 0 recorded or declined (saying why); 2 could not (no registry, an
unreadable file).
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from pathlib import Path


class RecordError(Exception):
    """The record could not be made; the message names the cause."""


def sha_file(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as e:
        raise RecordError(f"{path}: cannot read: {e.strerror}") from None


def registry_by_hash(tree: Path) -> dict[str, list[str]]:
    reg = tree / "axl-images.txt"
    try:
        paths = [p for p in reg.read_text(encoding="utf-8").splitlines() if p]
    except OSError as e:
        raise RecordError(f"{reg}: cannot read: {e.strerror}") from None
    out: dict[str, list[str]] = {}
    for rel in paths:
        f = tree / rel
        if f.is_file():
            out.setdefault(sha_file(f), []).append(rel)
    return out


UNOBSERVABLE = "UNOBSERVABLE "


def staged_lines(staged: Path) -> list[str]:
    try:
        return staged.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return []
    except OSError as e:
        raise RecordError(f"{staged}: cannot read: {e.strerror}") from None


def record(tree: Path, arch: str, test: str, script: Path, staged: Path, store: Path,
           by_hash: dict[str, list[str]] | None = None) -> str:
    """Record @test's run (see the module doc). @test may hold a `/`: the
    record is then in that subdirectory of @store (axltest's per-node records,
    pytest/<name>). @by_hash: the tree's registry by content, when the caller
    records many runs against one tree (registry_by_hash)."""
    lines = staged_lines(staged)
    # axl_observe_mount: a mount too big to hash. The run staged things nobody
    # saw, so any record would be a subset.
    unseen = [ln[len(UNOBSERVABLE):] for ln in lines if ln.startswith(UNOBSERVABLE)]
    if unseen:
        return (f"observed-images: {test}: staged {', '.join(unseen)} without observing it "
                f"(too many images) -- no record")
    hashes = {ln.split("  ", 1)[0] for ln in lines if "  " in ln}
    # Called after a GREEN attempt only (lib/run-one.sh), so a run that staged
    # NOTHING (a host-only test) genuinely stages none, and is recorded so:
    # else it would stay unknown forever and be selected by every image
    # change. A run that staged files none of which is an image of this tree
    # (a release-tree image, a packed copy, one rebuilt mid-run) records
    # nothing -- "none" would be a guess. The environment's Shell and
    # firmware drivers ride along with tree images and do not block a record
    # of those.
    if not hashes:
        by_hash = {}
    elif by_hash is None:
        by_hash = registry_by_hash(tree)
    images = {p for h in hashes for p in by_hash.get(h, [])}
    if hashes and not images:
        return (f"observed-images: {test}: staged {len(hashes)} file(s), none an image of "
                f"{tree} -- no record")
    head = f"# script {sha_file(script)}"
    dest = store / f"{test}@{arch}.txt"
    try:
        old = dest.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        old = []
    except OSError as e:
        raise RecordError(f"{dest}: cannot read: {e.strerror}") from None
    if old and old[0] == head:
        images |= {ln for ln in old[1:] if ln}
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{os.getpid()}")
    try:
        tmp.write_text("".join(f"{ln}\n" for ln in [head, *sorted(images)]), encoding="utf-8")
        tmp.replace(dest)
    except OSError as e:
        raise RecordError(f"{dest}: cannot write: {e.strerror}") from None
    finally:
        tmp.unlink(missing_ok=True)
    return f"observed-images: {test}: {len(images)} image(s) recorded"


def main() -> int:
    ap = argparse.ArgumentParser(description="record which images a test run staged")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record")
    r.add_argument("--tree", type=Path, required=True)
    r.add_argument("--arch", required=True, choices=["X64", "AARCH64"])
    r.add_argument("--test", required=True)
    r.add_argument("--script", type=Path, required=True)
    r.add_argument("--staged", type=Path, required=True)
    r.add_argument("--store", type=Path, required=True)
    args = ap.parse_args()
    try:
        print(record(args.tree, args.arch, args.test, args.script, args.staged, args.store))
    except RecordError as e:
        print(f"observed-images: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
