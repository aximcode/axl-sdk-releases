#!/usr/bin/env python3
"""test-images.py -- which build-tree images does each integration test stage?

Test selection (docs/AXL-Test-Selection-Design.md §4.3) runs a test when an
image it stages changed. A test this map UNDER-maps is a test a change
skips, so it over-approximates, unioning:

  - the images its builds= targets produce (lib/build-products.sh);
  - its resolved staging sites (scripts/axl_test_inputs.py, the resolver
    gate.check-test-inputs uses);
  - every registry image the test NAMES (its file name is enough), and every
    one a lib it sources names -- at the lib's top level for every test that
    sources it, inside a lib function for the tests that call that function;
  - the inputs the skip cache recorded on its last run, when there is one.

Output, one `<test><TAB><value>` line per value, tests and values sorted:

  <image>   a build-tree image (a path in <tree>/axl-images.txt)
  *         OPAQUE: a staging site of its own the resolver cannot resolve --
            selected whenever any image changed
  @sdk      it builds against the SDK itself (install.sh, axl-cc, the CMake
            package): selected on any library change
  ?         UNKNOWN: a test with an arch and no observed run yet (the staging
            points record what a run staged -- scripts/observed-images.py);
            the selector runs it, since a static read can miss what it stages
  -         checked, and it stages no image (not the same as never looked at)

The observed record (<observed>/<test>@<arch>.txt) is the primary source: a
static read of shell misses idioms (a name built at run time, a loop of
tools). The static half is the backstop.

Usage: test-images.py --tree DIR --arch X64|AARCH64 [--root DIR] [--observed DIR] [TEST...]
Exit 0 answered; 2 could not (no registry, a named test that does not exist,
build-products.sh failing) -- never an empty map in place of an answer.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import pickle
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType

from axl_test_inputs import (Scan, classify, expand, normalize, product_re, scan_file,
                             staged_sources)


def _load_meta() -> ModuleType:
    """THE test-meta parser (§6 S3 of docs/AXL-Test-Runner-Port-Design.md):
    axltest.meta reads the header block as discovery does -- never a
    heredoc's `# test-meta:` line further down -- and a missing arch= is x64.
    This checkout's, loaded by its path (as affected-tests loads this file):
    the one already imported when the selector loads this module, else its
    own copy under the same name. Standard library only, so no package is
    needed around it."""
    mod = sys.modules.get("axltest.meta")
    if mod is not None:
        return mod
    path = (Path(__file__).resolve().parent.parent / "test" / "axltest"
            / "meta.py")
    spec = importlib.util.spec_from_file_location("axltest.meta", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["axltest.meta"] = mod
    spec.loader.exec_module(mod)
    return mod


meta = _load_meta()

# Any path ending in lib/<x>.sh or common-test.sh, whatever precedes it:
# `"$SCRIPT_DIR/lib/x.sh"`, `"$(dirname "$0")/lib/x.sh"` (the commonest),
# a bare `lib/x.sh`.
SOURCE_RE = re.compile(r"""^\s*(?:source|\.)\s+[^\n]*?(?<![\w-])(lib/[\w.-]+\.sh|common-test\.sh)""",
                       re.M)
AGENT = "tools/agent.efi"
FUNC_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*\(\)\s*\{", re.M)
# Invocations, not mentions: a log line quoting "axl-cc could not compile" is
# not a test that builds against the SDK.
SDK_RE = re.compile(r"scripts/install\.sh|/bin/axl-c(?:c|\+\+)(?![\w+])|find_package\(axl|"
                    r"make-release-assets\.sh|/stage/bin/")


class ScanCache:
    """scan_file's result per file, keyed by (mtime_ns, size): the parse is
    ~85% of this map's run time and depends on nothing but the file. Kept in
    the build tree; an unreadable cache is simply rebuilt."""

    # Bumped with any change to what scan_file returns: an entry from another
    # resolver is not this one's answer (2: each Line carries its tokens).
    VERSION = 2

    def __init__(self, path: Path) -> None:
        self.path = path
        self.entries: dict[str, tuple[int, int, Scan]] = {}
        self.dirty = False
        try:
            ver, loaded = pickle.loads(path.read_bytes())
            if ver == self.VERSION and isinstance(loaded, dict):
                self.entries = loaded  # pyright: ignore[reportUnknownMemberType]
        except Exception:  # noqa: BLE001 -- any unreadable cache is rebuilt
            self.entries = {}

    def scan(self, f: Path) -> Scan:
        st = f.stat()
        hit = self.entries.get(str(f))
        if hit is not None and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            return hit[2]
        sc = scan_file(f)[0]
        self.entries[str(f)] = (st.st_mtime_ns, st.st_size, sc)
        self.dirty = True
        return sc

    def save(self) -> None:
        if not self.dirty:
            return
        tmp = self.path.with_name(f".{self.path.name}.tmp")
        try:
            tmp.write_bytes(pickle.dumps((self.VERSION, self.entries)))
            tmp.replace(self.path)
        except OSError:
            tmp.unlink(missing_ok=True)


class MapError(Exception):
    """The map could not be made; the message names the cause."""


def read_registry(tree: Path) -> list[str]:
    reg = tree / "axl-images.txt"
    try:
        return [p for p in reg.read_text(encoding="utf-8").splitlines() if p]
    except OSError as e:
        raise MapError(f"{reg}: cannot read: {e.strerror}") from None


def strip_comments(text: str) -> str:
    return "\n".join("" if ln.lstrip().startswith("#") else ln for ln in text.splitlines())


_NAME_RES: dict[int, re.Pattern[str]] = {}


def named_images(text: str, by_base: dict[str, list[str]]) -> set[str]:
    """Registry images whose file name appears in @text as a whole word."""
    pat = _NAME_RES.get(id(by_base))
    if pat is None:
        alts = "|".join(re.escape(b) for b in sorted(by_base, key=len, reverse=True))
        pat = re.compile(rf"(?<![\w.-])({alts})(?![\w.-])")
        _NAME_RES[id(by_base)] = pat
    found: set[str] = set()
    for base in set(pat.findall(text)):
        found.update(by_base[base])
    return found


class Lib:
    """A sourced lib: images at its top level, and per function."""

    def __init__(self, path: Path, by_base: dict[str, list[str]]) -> None:
        text = strip_comments(path.read_text(encoding="utf-8", errors="replace"))
        self.sources: list[str] = SOURCE_RE.findall(text)
        self.functions: dict[str, set[str]] = {}
        top: list[str] = []
        lines = text.splitlines()
        i = 0
        while i < len(lines):
            m = FUNC_RE.match(lines[i])
            if not m:
                top.append(lines[i])
                i += 1
                continue
            body: list[str] = []
            rest = lines[i][m.end():].rstrip()
            i += 1
            if rest.endswith("}"):
                # A one-line function (`f() { ...; }`): its body is this line;
                # reading on to the next column-0 `}` would swallow the
                # top-level lines after it.
                body.append(rest[:-1])
            else:
                while i < len(lines) and lines[i] != "}":
                    body.append(lines[i])
                    i += 1
                i += 1
            self.functions[m.group(1)] = named_images("\n".join(body), by_base)
        self.top = named_images("\n".join(top), by_base)
        self.sdk = bool(SDK_RE.search(text))


def lib_closure(it: Path, start: list[str], libs: dict[str, Lib],
                by_base: dict[str, list[str]]) -> list[Lib]:
    """The libs @start names, and the libs they source, once each."""
    out: list[Lib] = []
    todo = list(start)
    seen: set[str] = set()
    while todo:
        rel = todo.pop()
        if rel in seen:
            continue
        seen.add(rel)
        path = it / rel
        if not path.is_file():
            continue
        if rel not in libs:
            libs[rel] = Lib(path, by_base)
        out.append(libs[rel])
        todo.extend(libs[rel].sources)
    return out


def builds_products(it: Path, tree: Path, arch: str, tests: list[Path]) -> dict[str, list[str]]:
    with_builds = [t for t in tests if meta.field(t, "builds")]
    if not with_builds:
        return {}
    r = subprocess.run(["bash", str(it / "lib" / "build-products.sh"), "--tree", str(tree), arch,
                        *[str(t) for t in with_builds]], capture_output=True, text=True)
    if r.returncode != 0:
        raise MapError(f"build-products.sh could not answer (exit {r.returncode}): "
                       f"{r.stderr.strip()}")
    out: dict[str, list[str]] = {}
    root = str(tree.resolve())
    for line in r.stdout.splitlines():
        t, _, p = line.partition("\t")
        if p.startswith(f"{root}/"):
            out.setdefault(Path(t).name, []).append(p[len(root) + 1:])
    return out


def cache_inputs(it: Path, tree: Path, test: str, arch: str) -> set[str]:
    root = f"{tree.resolve()}/"
    found: set[str] = set()
    for f in (it / ".test-cache").glob(f"{test}@{arch}*.inputs"):
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith(root):
                found.add(line[len(root):])
    return found


def observed(store: Path, test: Path, arch: str) -> tuple[set[str], bool] | None:
    """What green runs of @test observed it staging, and whether the record
    belongs to the script as it is now (its `# script <sha256>` header); None
    when none was recorded. A record of an older script still adds its
    images, but the test is unknown again: the edit may stage more."""
    rec = store / f"{test.name}@{arch}.txt"
    try:
        lines = rec.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return None
    except OSError as e:
        raise MapError(f"{rec}: cannot read: {e.strerror}") from None
    current = f"# script {hashlib.sha256(test.read_bytes()).hexdigest()}"
    return {ln for ln in lines[1:] if ln}, bool(lines) and lines[0] == current


def map_tests(root: Path, tree: Path, arch: str, names: list[str],
              store: Path) -> dict[str, set[str]]:
    it = root / "test" / "integration"
    registry = read_registry(tree)
    regset = set(registry)
    by_base: dict[str, list[str]] = {}
    for p in registry:
        by_base.setdefault(Path(p).name, []).append(p)
    if names:
        tests = [it / n for n in names]
        for t in tests:
            if not t.is_file():
                raise MapError(f"{t.name}: no such test under {it}")
    else:
        tests = sorted(p for p in it.glob("test-*.sh")
                       if not p.name.endswith("-selftest.sh") and p.name != "test-axl.sh")
    products = builds_products(it, tree, arch, tests)
    libs: dict[str, Lib] = {}
    cache = ScanCache(tree / ".test-images-scan.pickle")
    lib_assigns: dict[str, list[str]] = {}
    for path in [it / "common-test.sh", *sorted((it / "lib").glob("*.sh"))]:
        if path.is_file():
            for k, v in cache.scan(path).assigns.items():
                lib_assigns.setdefault(k, []).extend(v)

    out: dict[str, set[str]] = {}
    for t in tests:
        raw = t.read_text(encoding="utf-8", errors="replace")
        text = strip_comments(raw)
        vals: set[str] = set(p for p in products.get(t.name, []) if p in regset)
        vals |= named_images(text, by_base)
        nsh = t.with_suffix(".nsh")
        if nsh.is_file():
            vals |= named_images(nsh.read_text(encoding="utf-8", errors="replace"), by_base)
        # A guest=none test that leases pooled guests itself (lib/discover.sh)
        # boots the agent as surely as a guest= one does.
        guest = meta.field(t, "guest")
        if ((guest and guest != "none") or meta.field(t, "leases")) and AGENT in regset:
            vals.add(AGENT)
        seen = observed(store, t, arch)
        if seen is not None:
            vals |= seen[0] & regset
        vals |= {p for p in cache_inputs(it, tree, t.name, arch) if p in regset}
        sdk = bool(SDK_RE.search(text))
        for lib in lib_closure(it, SOURCE_RE.findall(text), libs, by_base):
            vals |= lib.top
            sdk = sdk or lib.sdk
            for fn, imgs in lib.functions.items():
                if imgs and re.search(rf"(?<![\w-]){re.escape(fn)}(?![\w-])", text):
                    vals |= imgs
        # A copy: the cached parse must not carry this test's merged assigns.
        base = cache.scan(t)
        scan = Scan(lines=base.lines, assigns={**lib_assigns, **base.assigns},
                    records=base.records, mount_dirs=base.mount_dirs)
        opaque = False
        for site in staged_sources(scan, t):
            kind, words = classify(site.word, scan, root)
            if kind == "unresolved":
                # Opaque only when it could name an image: a file name that
                # is an expansion (product_re None) or ends in .efi. A
                # runtime temp file ($TEST_TMPDIR/key.pub) is not one.
                last = normalize(site.word).rsplit("/", 1)[-1].strip('"')
                if product_re(normalize(site.word)) is None or ".efi" in last:
                    opaque = True
            elif kind == "build":
                for w in words:
                    pat = product_re(w)
                    hits = [p for p in registry if pat is not None and pat.fullmatch(p)]
                    if hits:
                        vals.update(hits)
                    elif w.endswith(".efi") or pat is None:
                        opaque = True
        # Expansions a staging site names that resolve to registry images.
        for w in scan.records:
            for e in expand(w, scan.assigns) | {normalize(w)}:
                vals |= named_images(e, by_base)
        if opaque:
            vals = {"*"}
        else:
            if (seen is None or not seen[1]) and meta.field(t, "arch") != "none":
                vals.add("?")
        if sdk:
            vals.add("@sdk")
        out[t.name] = vals or {"-"}
    cache.save()
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="which build-tree images each test stages")
    ap.add_argument("--tree", type=Path, required=True)
    ap.add_argument("--arch", required=True, choices=["X64", "AARCH64"])
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    ap.add_argument("--observed", type=Path,
                    help="observed records (default: <root>/test/integration/.test-observed)")
    ap.add_argument("tests", nargs="*")
    args = ap.parse_args()
    root = args.root.resolve()
    store = args.observed or root / "test" / "integration" / ".test-observed"
    try:
        m = map_tests(root, args.tree.resolve(), args.arch, args.tests, store)
    except MapError as e:
        print(f"test-images: {e}", file=sys.stderr)
        return 2
    except OSError as e:
        print(f"test-images: {e}", file=sys.stderr)
        return 2
    for t in sorted(m):
        for v in sorted(m[t]):
            print(f"{t}\t{v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
