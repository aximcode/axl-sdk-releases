"""axltest.runner.select.affected -- the unit binaries and integration tests a
change reaches. scripts/affected-tests.py is its command (a shim calling
main()); every message still names it `affected-tests`.

Test selection (docs/AXL-Test-Selection-Design.md §4.4). "The change" is
everything between --base and now -- by default HEAD, so what is not
committed yet (this tree tests before it commits); `--base @{upstream}`
takes every unpushed commit too. Judged by image BYTES: the base is the
image manifest axl-build.sh recorded for the base commit's source content
(filed by tree hash, so committing what was built needs no rebuild); now is
the tree as built.

A test is selected when:
  - an image it stages changed (scripts/test-images.py's map);
  - it is opaque (*) or unknown (?) and ANY image changed;
  - it builds against the SDK (@sdk) and something that can break installing,
    packaging or consuming the SDK changed (the interface, a shipped file, an
    SDK-only source, the library's file set -- not an edit inside a module);
  - its own script, a test it names, or a tree file it names literally
    changed (the skip cache's own readers, lib/test-cache.sh);
  - a HARNESS file changed -- exactly the cache's harness rule: then every
    test and every unit binary.
A unit binary (AxlTest*.efi) is selected when its own image changed.

The universe is the tree's own CTest registration (`ctest -N
--show-only=json-v1`, or --listing FILE): its integration.* tests are the
bash tests, its unit.* the unit binaries, its pytest.* the pytest tests --
so arch, and which tests exist, are decided where they are registered.

PYTEST (--format=ctest only; docs/AXL-Test-Phase2-Design.md §4.1). A node
(pytest.<file>::<node>) is selected when an image its per-node record names
changed (.test-observed/pytest/pytest.<node, / as .>@<ARCH>.txt, current for
the file's sha), or it has no current record (?) and any image changed, or
it is a guest test and the agent changed, or its file changed; every pytest
test when the framework changed (PY_ROOT); everything when the harness did.
A file all of whose nodes are selected is printed as its bundle
(pytest.<file>) instead. The framework's own file (a bundle with no nodes)
by the framework, or its own file.

Output, --format=legacy (the default; no front end reads it since phase 2
S12 -- its removal is a follow-up):
`unit <App>` lines, then `test <script>` lines, each sorted -- bash tests
only. --format=ctest: one CTest test name per line, sorted (unit.<App>,
unit-mp.<App>, integration.<t>, pytest.*). -v adds `  because <reason>`
under each. Exit 0 judged (empty output = nothing reached); 3 no base
manifest (named, with the way to record one); 2 could not judge (a tree not
built, a listing that failed, git or the cache's readers failing).
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType

# The checkout this module is part of: runner/select/ is six levels under it.
# The selector still runs two scripts/ helpers (image-manifest.py,
# test-images.py) and scripts/axl-build.sh from there.
ROOT = Path(__file__).resolve().parents[6]
SCRIPTS = ROOT / "scripts"
UNIT_RE = re.compile(r"^(AxlTest\w+)\.efi$")
# What can break installing, packaging or consuming the SDK (an @sdk test):
# the interface and the SDK/packaging trees, any change at all; the library's
# FILE SET (a file added or removed). Not an edit inside an existing module:
# a consumer program links common code every in-tree image links too, so a
# functional break there changes those images and their tests run; what only
# an @sdk test catches (a header that does not compile standalone, a missing
# archive member) comes from the interface or the file set. Owner decision
# 2026-11-17 -- the dispatched CI suite stays the backstop.
#
# Content edits that DO count, because no in-tree image covers them:
#   - the interface and the SDK/packaging trees;
#   - SDK-only sources: src/cxxrt/ (the C++ runtime glue the SDK ships; only
#     part of it is linked in-tree -- axl-cxxrt-nothrow.cpp by no image) and
#     the stand-in C library's two (libaxl-standin.a, "linked by no image");
#   - files the SDK and its archives ship that are not code: share/,
#     third_party/, a deps/ file that is not a source (its LICENSE), and the
#     top-level notices (cmake/AxlPackage.cmake, AxlInstall.cmake).
SDK_PREFIXES = ("include/", "sdk/", "packaging/", "src/cxxrt/", "share/", "third_party/")
SDK_FILES = frozenset({"src/data/axl-str-compat.c", "src/mem/axl-intrinsics.c", "README.md",
                       "LICENSE", "NOTICE", "CHANGELOG.md", "THIRD_PARTY.md"})
SOURCE_SUFFIXES = (".c", ".h", ".cpp", ".cc", ".hpp", ".S", ".s", ".inc")
SDK_FILESET_PREFIXES = ("src/", "tools/", "deps/")
# The build system reaches every test (a flag, a link rule, a registration):
# a harness change in all but name.
BUILD_PREFIXES = ("cmake/",)
BUILD_FILES = ("CMakeLists.txt", "CMakePresets.json")
# A DELETED path here was harness or a test's input: the readers below look
# at the tree as it is now, where it no longer exists.
DELETED_HARNESS = ("scripts/", "test/")
UNIT_RUNNER = "test-axl.sh"
# The pytest tests (docs/AXL-Test-Phase2-Design.md §4.1). Under PY_ROOT, a
# path is a registered test file (its nodes), prose (nothing), or the
# FRAMEWORK -- axltest/, every conftest.py, pytest.ini, requirements.txt, and
# any other file a test may import or read -- which selects every pytest test
# and no other. A glob, so a new framework module is covered the day it lands.
PY_ROOT = "test/integration/py/"
PY_PROSE = (".md",)
PY_UNAVAILABLE = "pytest.unavailable"
PY_DISCOVERY_FAILED = "pytest.discovery-failed"
BASH_DISCOVERY_FAILED = "integration.discovery-failed"
# A bash test that runs the pytest framework's code (imports axltest, runs
# python from py/, reads its pytest.ini): selected by a framework change too.
PY_READER_RE = re.compile(r"test/integration/py(?![\w.-])")
AGENT = "tools/agent.efi"


class SelectError(Exception):
    """Selection could not be judged; the message names the cause."""

    def __init__(self, msg: str, code: int = 2) -> None:
        super().__init__(msg)
        self.code = code


def load(name: str) -> ModuleType:
    """scripts/@name.py, loaded by path. test-images.py imports its sibling
    axl_test_inputs plainly, which works only with scripts/ on the import path:
    the shim's own directory is, run as a command; imported, it is put there."""
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), SCRIPTS / f"{name}.py")
    if spec is None or spec.loader is None:
        raise SelectError(f"cannot load scripts/{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run(argv: list[str], what: str, cwd: Path | None = None) -> str:
    try:
        r = subprocess.run(argv, capture_output=True, text=True, cwd=cwd)
    except OSError as e:
        raise SelectError(f"{what}: cannot run {argv[0]}: {e.strerror}") from None
    if r.returncode != 0:
        raise SelectError(f"{what}: {r.stderr.strip() or f'exit {r.returncode}'}")
    return r.stdout


def changed_paths(root: Path, base: str) -> tuple[set[str], set[str], set[str]]:
    """Tracked files that differ from @base (commits and work tree) and
    untracked ones not ignored (a new test, a new fixture); and, of those,
    the ones DELETED and the ones ADDED (the library's file set). --no-renames:
    a rename is its old path deleted and its new one added -- folded, only the
    new name shows (kept on the first call for clarity; the deletion call's
    --no-renames already catches every old path, which is why no test can tell
    the first one's apart). -z: a quoted non-ASCII name would never match."""
    diff = run(["git", "-C", str(root), "diff", "--name-only", "--no-renames", "-z", base],
               "git diff")
    gone = run(["git", "-C", str(root), "diff", "--name-only", "--no-renames", "-z",
                "--diff-filter=D", base], "git diff")
    added = run(["git", "-C", str(root), "diff", "--name-only", "--no-renames", "-z",
                 "--diff-filter=A", base], "git diff")
    new = run(["git", "-C", str(root), "ls-files", "--others", "--exclude-standard", "-z"],
              "git ls-files")
    return ({p for p in (diff + new).split("\0") if p},
            {p for p in gone.split("\0") if p},
            {p for p in (added + new).split("\0") if p})


TREE_RE = re.compile(r"^(x64|aa64)-(debug|release)$")


def build_tree(tree: Path) -> None:
    """Build @tree (all) before judging: its images must be the current
    sources' -- else an edited, unbuilt file reads as "nothing reached". It
    cannot be ASKED instead: CMake's glob check is an always-run edge, so
    `ninja -n` stops at the regeneration and never sees a stale image. The
    build is incremental (seconds when current) and also records a manifest
    for the content it built -- the base, when that content is committed. AXL_AFFECTED_BUILD replaces
    scripts/axl-build.sh (the selector's own test)."""
    m = TREE_RE.match(tree.name)
    if m is None:
        raise SelectError(f"{tree}: not a build/<x64|aa64>-<debug|release> tree -- cannot "
                          f"build it (pass --no-build to judge it as it is)")
    goal = [f"ARCH={m.group(1)}", f"BUILD={m.group(2).upper()}", "all"]
    cmd = os.environ.get("AXL_AFFECTED_BUILD")
    if not cmd:
        # axl-build.sh builds THIS checkout's build/<preset>: any other tree
        # (another worktree's) would be judged stale after its neighbour was
        # built -- the very "nothing reached" this build exists to prevent.
        own = (ROOT / "build" / tree.name).resolve()
        if tree.resolve() != own:
            raise SelectError(f"{tree} is not {own} -- scripts/axl-build.sh would build that "
                              f"one, not this (pass --no-build to judge it as it is)")
        cmd = str(SCRIPTS / "axl-build.sh")
    if sys.stderr.isatty():
        print(f"affected-tests: building {tree} ({' '.join(goal)})...", file=sys.stderr)
    try:
        r = subprocess.run([cmd, *goal], capture_output=True, text=True)
    except OSError as e:
        raise SelectError(f"building {tree}: cannot run {cmd}: {e.strerror}") from None
    if r.returncode != 0:
        tail = (r.stderr.strip() or r.stdout.strip()).splitlines()[-3:]
        raise SelectError(f"building {tree} failed ({' '.join(goal)}) -- nothing judged"
                          + (f": {' | '.join(tail)}" if tail else ""))


def cache_readers(root: Path, tests: list[str]) -> tuple[set[str], dict[str, set[str]]]:
    """The skip cache's harness files, and per test the tree files it names
    (other tests, literal inputs) -- read by the cache's own functions, run
    in @root, so selection and the cache cannot disagree on either."""
    # Line by line, quoted: a path with a space is one path, and an empty
    # answer is no line at all (so the guard below can fire).
    script = ('source "$1"; cd "$2" || exit 1; shift 2\n'
              'h=$(_tc_harness_files) || exit 1\n'
              'while IFS= read -r p; do [[ -n "$p" ]] && printf "H\\t%s\\n" "$p"; done <<< "$h"\n'
              'for t in "$@"; do\n'
              '  n=$(_tc_named_tests "$t") || exit 1\n'
              '  mapfile -t na <<< "$n"\n'
              '  for p in "${na[@]}"; do [[ -n "$p" ]] && printf "N\\t%s\\t%s\\n" "$t" "$p"; done\n'
              '  l=$(_tc_literal_inputs "$t" "${na[@]}") || exit 1\n'
              '  while IFS= read -r p; do\n'
              '    [[ -n "$p" ]] && printf "L\\t%s\\t%s\\n" "$t" "$p"; done <<< "$l"\n'
              'done\n'
              'exit 0\n')
    out = run(["bash", "-c", script, "selection",
               str(ROOT / "test" / "integration" / "lib" / "test-cache.sh"),
               str(root), *tests], "lib/test-cache.sh's readers")
    harness: set[str] = set()
    names: dict[str, set[str]] = {}
    for line in out.splitlines():
        parts = line.split("\t")
        if parts[0] == "H" and len(parts) == 2:
            harness.add(parts[1])
        elif parts[0] in ("N", "L") and len(parts) == 3:
            names.setdefault(parts[1], set()).add(parts[2])
    if not harness:
        raise SelectError("lib/test-cache.sh named no harness file -- it cannot have looked")
    return harness, names


def ctest_of(tree: Path) -> str | None:
    """The ctest beside the cmake that configured @tree, from its cache
    (never whichever is first on PATH: scripts/axl-cmake-pin.sh)."""
    try:
        text = (tree / "CMakeCache.txt").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("CMAKE_CTEST_COMMAND:INTERNAL="):
            return line.split("=", 1)[1] or None
    return None


def read_listing(tree: Path, listing: Path | None) -> dict[str, list[str]]:
    """The tree's registered tests and their labels: @listing (a saved
    `ctest --show-only=json-v1`), else that command on @tree. Run after the
    build, so the registration is the sources'."""
    if listing is not None:
        try:
            text = listing.read_text(encoding="utf-8")
        except OSError as e:
            raise SelectError(f"the listing {listing}: cannot read: {e.strerror}") from None
        where = str(listing)
    else:
        ctest = ctest_of(tree)
        if ctest is None:
            raise SelectError(f"{tree} is not configured (its CMakeCache.txt names no ctest) -- "
                              f"build it once")
        # A stub test directory left exported in a shell must not become the
        # universe (check-test-est.py strips the same two).
        env = {k: v for k, v in os.environ.items() if k not in ("AXL_IT_DIR", "AXL_PYTEST_DIR")}
        try:
            r = subprocess.run([ctest, "--test-dir", str(tree), "-N", "--show-only=json-v1"],
                               capture_output=True, text=True, env=env)
        except OSError as e:
            raise SelectError(f"the listing: cannot run {ctest}: {e.strerror}") from None
        if r.returncode != 0:
            raise SelectError(f"the listing (`ctest -N --show-only=json-v1` on {tree}) failed "
                              f"(exit {r.returncode}): {r.stderr.strip()[-300:]}")
        text, where = r.stdout, f"ctest's listing of {tree}"
    try:
        doc = json.loads(text)
        tests = doc["tests"]
        out: dict[str, list[str]] = {}
        for t in tests:
            labels: list[str] = []
            for prop in t.get("properties", []):
                if prop.get("name") == "LABELS":
                    labels = [str(x) for x in prop.get("value", [])]
            out[str(t["name"])] = labels
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise SelectError(f"the listing ({where}) is not ctest's json-v1: {e}") from None
    return out


def runs_on(meta: str, arch_re: re.Pattern[str], arch: str) -> bool:
    m = arch_re.search(meta)
    a = m.group(1) if m else "both"
    return (a == "both" or (a in ("x64", "none") and arch == "X64")
            or (a == "aa64" and arch == "AARCH64"))


def select(root: Path, tree: Path, arch: str, base_ref: str,
           store: Path, build: bool = True, listing: Path | None = None,
           fmt: str = "legacy") -> list[tuple[str, str]]:
    im = load("image-manifest")
    ti = load("test-images")
    # The base resolves first (a mistyped --base costs no build); then the
    # build, BEFORE the base manifest is looked for: the build records one for
    # the content it built, which is the base's when nothing is uncommitted.
    base = run(["git", "-C", str(root), "rev-parse", "--verify", f"{base_ref}^{{commit}}"],
               f"git rev-parse {base_ref}").strip()
    # Snapshots are filed by the SOURCE CONTENT they were built from
    # (image-manifest.py tree-id), so the base's is its commit's tree: a
    # commit of exactly what was last built already has one.
    base_tree = run(["git", "-C", str(root), "rev-parse", "--verify", f"{base}^{{tree}}"],
                    f"git rev-parse {base}^{{tree}}").strip()
    if build:
        build_tree(tree)
    mpath = tree / ".image-manifests" / f"{base_tree}.txt"
    if not mpath.is_file():
        raise SelectError(f"no image manifest for {base_ref}'s content ({base_tree}) -- build "
                          f"that content once to record it", code=3)
    try:
        now = im.snapshot(tree)
        changed_imgs = set(im.changed(im.parse(mpath), now))
    except im.ManifestError as e:
        raise SelectError(str(e)) from None
    paths, deleted, added = changed_paths(root, base)
    it = root / "test" / "integration"
    listed = read_listing(tree, listing)
    if BASH_DISCOVERY_FAILED in listed:
        # The bash tests are not in the listing at all: "none reached" would
        # be a guess (the glob this replaced could not fail this way).
        raise SelectError(f"the tree's bash test registration failed ({BASH_DISCOVERY_FAILED} is "
                          f"registered) -- run that test to see why")
    # The bash tests are the registration's: discovery already applied arch.
    tests: list[str] = []
    for n in sorted(listed):
        if n.startswith("integration.test-"):
            script = f"{n.removeprefix('integration.')}.sh"
            if not (it / script).is_file():
                raise SelectError(f"the listing names {n}, but {it / script} is not there")
            tests.append(script)
    try:
        mapping: dict[str, set[str]] = ti.map_tests(root, tree, arch, tests, store) if tests else {}
    except ti.MapError as e:
        raise SelectError(str(e)) from None
    harness, names = cache_readers(root, [*tests, UNIT_RUNNER])
    units = sorted(m.group(1) for p in now if (m := UNIT_RE.match(p)))
    if fmt == "ctest":
        # A unit is its registered test(s): unit.<App>, and its MP pass.
        units = [u for u in units if f"unit.{u}" in listed]

    out: list[tuple[str, str]] = []
    # A deleted path under py/ is the pytest framework's (below), not the
    # bash harness's.
    touched_harness = sorted((paths & harness)
                             | {p for p in deleted if p.startswith(DELETED_HARNESS)
                                and not p.startswith(PY_ROOT)}
                             | {p for p in paths if p.startswith(BUILD_PREFIXES)
                                or Path(p).name in BUILD_FILES})
    py = (select_pytest(root, set(ti.read_registry(tree)), arch, store, listed, changed_imgs,
                        paths, deleted, f"harness: {touched_harness[0]}" if touched_harness else "")
          if fmt == "ctest" else [])
    if touched_harness:
        why = f"harness: {touched_harness[0]}"
        out = [(f"unit {u}", why) for u in units] + [(f"test {t}", why) for t in tests]
        return as_format(out, listed, fmt, py)
    # The unit runner, or what it hands the binaries: every unit, image or not.
    runner = sorted(({f"test/integration/{UNIT_RUNNER}"} | names.get(UNIT_RUNNER, set())) & paths)
    for u in units:
        if runner:
            out.append((f"unit {u}", f"unit runner: {runner[0]}"))
        elif f"{u}.efi" in changed_imgs:
            out.append((f"unit {u}", f"image: {u}.efi"))
    sdk_change = sorted({p for p in paths if p.startswith(SDK_PREFIXES) or p in SDK_FILES
                         or (p.startswith("deps/") and not p.endswith(SOURCE_SUFFIXES))}
                        | {p for p in added | deleted if p.startswith(SDK_FILESET_PREFIXES)})
    framework = py_framework(listed, paths, deleted)
    for t in tests:
        vals = mapping[t]
        hit = sorted(vals & changed_imgs)
        own = sorted(({f"test/integration/{t}", f"test/integration/{Path(t).stem}.nsh"}
                      | names.get(t, set())) & paths)
        why = ""
        if hit:
            why = f"image: {hit[0]}"
        elif own:
            why = f"input: {own[0]}"
        elif changed_imgs and "*" in vals:
            why = "opaque: images changed"
        elif changed_imgs and "?" in vals:
            why = "unknown (no observed run of this script): images changed"
        elif "@sdk" in vals and sdk_change:
            why = f"sdk: {sdk_change[0]}"
        elif framework and PY_READER_RE.search(ti.strip_comments(
                (it / t).read_text(encoding="utf-8", errors="replace"))):
            why = f"pytest framework (it reads {PY_ROOT.rstrip('/')}): {framework[0]}"
        if why:
            out.append((f"test {t}", why))
    return as_format(out, listed, fmt, py)


def node_record(store: Path, name: str, arch: str, script: Path) -> set[str] | None:
    """The images a pytest node's record names, or None when it has none
    CURRENT for @script (axltest's, plugin.py RECORDS): an edit to the file
    makes every node of it unknown again -- its parameter table may have
    changed."""
    rec = store / "pytest" / f"{name.replace('/', '.')}@{arch}.txt"
    try:
        lines = rec.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return None
    except OSError as e:
        raise SelectError(f"{rec}: cannot read: {e.strerror}") from None
    try:
        sha = hashlib.sha256(script.read_bytes()).hexdigest()
    except OSError as e:
        raise SelectError(f"{script}: cannot read: {e.strerror}") from None
    if not lines or lines[0] != f"# script {sha}":
        return None
    return {ln for ln in lines[1:] if ln}


def py_test_files(listed: dict[str, list[str]]) -> list[str]:
    """The pytest test files the registration holds, relative to PY_ROOT."""
    return sorted({n.removeprefix("pytest.").split("::", 1)[0] for n, labels in listed.items()
                   if n.startswith("pytest.") and "pytest" in labels and n != PY_UNAVAILABLE})


def py_framework(listed: dict[str, list[str]], paths: set[str], deleted: set[str]) -> list[str]:
    """The changed paths (deleted or not) that are the pytest FRAMEWORK: under
    PY_ROOT, no registered test file, no prose."""
    test_files = {PY_ROOT + f for f in py_test_files(listed)}
    return sorted(p for p in paths | deleted
                  if p.startswith(PY_ROOT) and p not in test_files and not p.endswith(PY_PROSE))


def select_pytest(root: Path, regset: set[str], arch: str, store: Path, listed: dict[str, list[str]],
                  changed_imgs: set[str], paths: set[str], deleted: set[str],
                  everything: str) -> list[tuple[str, str]]:
    """The pytest tests a change reaches, as CTest names (the module doc's
    PYTEST). @regset: the tree's images; @everything: the bash harness's
    reason, when it changed."""
    if PY_DISCOVERY_FAILED in listed:
        raise SelectError(f"the tree's pytest registration failed ({PY_DISCOVERY_FAILED} is "
                          f"registered) -- run that test to see why")
    py_tests = [n for n, labels in listed.items()
                if n.startswith("pytest.") and "pytest" in labels and n != PY_UNAVAILABLE]
    files = py_test_files(listed)
    test_files = {PY_ROOT + f for f in files}
    framework = py_framework(listed, paths, deleted)
    reason_all = everything or (f"pytest framework: {framework[0]}" if framework else "")
    out: list[tuple[str, str]] = []
    if PY_UNAVAILABLE in listed and (reason_all or test_files & paths):
        out.append((PY_UNAVAILABLE, reason_all or "a pytest test file changed"))
    for f in files:
        own = PY_ROOT + f
        bundle = f"pytest.{f}"
        nodes = sorted(n for n in py_tests if n.startswith(f"{bundle}::"))
        if reason_all or own in paths:
            if bundle in listed:
                out.append((bundle, reason_all or f"input: {own}"))
            continue
        if not nodes or not changed_imgs:
            continue                 # the framework's own file: no image selects it
        script = root / own
        picked: list[tuple[str, str]] = []
        for n in nodes:
            rec = node_record(store, n, arch, script)
            vals = set(rec) if rec is not None else {"?"}
            # The guest half of the channel: no record holds it (it is not
            # staged), so every guest test depends on it.
            if any(lb.startswith("guest:") for lb in listed[n]) and AGENT in regset:
                vals.add(AGENT)
            hit = sorted(vals & changed_imgs)
            if hit:
                picked.append((n, f"image: {hit[0]}"))
            elif "?" in vals:
                picked.append((n, "unknown (no current observed run of this node): images changed"))
        if picked and len(picked) == len(nodes) and bundle in listed:
            # Every node: the bundle, one lease for all of them.
            out.append((bundle, f"every node selected (first: {picked[0][1]})"))
        else:
            out += picked
    return out


def as_format(picked: list[tuple[str, str]], listed: dict[str, list[str]],
              fmt: str, py: list[tuple[str, str]] | None = None) -> list[tuple[str, str]]:
    """@picked (`unit X` / `test Y`) as --format names it: legacy as is;
    ctest as CTest names, a unit's MP pass beside it when registered, and
    the pytest tests @py, sorted."""
    if fmt != "ctest":
        return picked
    out: list[tuple[str, str]] = []
    for item, why in picked:
        kind, name = item.split(" ", 1)
        if kind == "unit":
            out.append((f"unit.{name}", why))
            if f"unit-mp.{name}" in listed:
                out.append((f"unit-mp.{name}", why))
        else:
            out.append((f"integration.{name.removesuffix('.sh')}", why))
    return sorted(out + (py or []))


def main(argv: list[str] | None = None) -> int:
    """The command: @argv as scripts/affected-tests.py takes it (None: sys.argv[1:])."""
    ap = argparse.ArgumentParser(description="the tests a change reaches")
    ap.add_argument("--tree", type=Path, required=True)
    ap.add_argument("--arch", required=True, choices=["X64", "AARCH64"])
    ap.add_argument("--base", default="HEAD",
                    help="what the change is measured from (default HEAD: what is not "
                         "committed yet; @{upstream}: everything not pushed)")
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--observed", type=Path)
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--no-build", action="store_true",
                    help="judge the tree as it is (a caller that has just built it)")
    ap.add_argument("--listing", type=Path,
                    help="the tree's tests as `ctest -N --show-only=json-v1` printed them "
                         "(default: ask the tree's ctest)")
    ap.add_argument("--format", choices=["legacy", "ctest"], default="legacy",
                    help="legacy: `unit X` / `test Y` lines (bash tests only); ctest: CTest "
                         "test names, pytest tests included")
    args = ap.parse_args(argv)
    root = args.root.resolve()
    store = args.observed or root / "test" / "integration" / ".test-observed"
    try:
        picked = select(root, args.tree.resolve(), args.arch, args.base, store,
                        build=not args.no_build, listing=args.listing, fmt=args.format)
    except SelectError as e:
        print(f"affected-tests: {e}", file=sys.stderr)
        return e.code
    for item, why in picked:
        print(item)
        if args.verbose:
            print(f"  because {why}")
    return 0

