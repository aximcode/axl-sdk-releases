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
manifest (named, with the way to record one) -- never for a harness change,
which selects everything and needs no image (§6 S6); 2 could not judge (a tree not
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
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

from axltest import meta
from axltest.runner import tree as treelib
from axltest.runner.select import layout

# The checkout this module is part of: runner/select/ is four levels under it.
# The selector still runs two scripts/ helpers (image-manifest.py,
# test-images.py) and scripts/axl-build.sh from there.
ROOT = Path(__file__).resolve().parents[4]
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
# at the tree as it is now, where it no longer exists. In the pytest tree
# (layout.in_py_tree) only the runner's files are (_tc_harness_files): the
# rest is the pytest framework's.
DELETED_HARNESS = ("scripts/", "test/")
# ...but a deleted fixture source, test .nsh or test script is judged as an
# edit to it is (the review's M2): by the tests that name it
# (_tc_literal_refs), or its own test -- never as harness, which an edit to one
# is not (§6 S1, S8; lib/test-cache.sh's harness list leaves out test-*.sh).
# A deleted test script is the usual shape of a pytest conversion (P9).
DELETED_FIXTURE_RE = re.compile(r"^test/integration/(?:[^/]+\.(?:c|cpp|h)|test-[^/]+\.(?:nsh|sh))$")
DELETED_RUNNER = ("test/axltest/runner/", "test/axltest/__init__.py", "test/axltest/meta.py")
UNIT_RUNNER = "test-axl.sh"
# The pytest tests (docs/AXL-Test-Phase2-Design.md §4.1). In the pytest tree
# (layout.in_py_tree: test/ but the bash tests, fuzz, pool and C), a path is a
# registered test file (its nodes), prose (nothing), or the FRAMEWORK --
# axltest/, every conftest.py, pytest.ini, requirements.txt, and any other
# file a test may import or read -- which selects every pytest test and no
# other. A glob, so a new framework module is covered the day it lands.
PY_ROOT = layout.PY_ROOT
PY_PROSE = (".md",)
PY_UNAVAILABLE = "pytest.unavailable"
PY_DISCOVERY_FAILED = "pytest.discovery-failed"
BASH_DISCOVERY_FAILED = "integration.discovery-failed"
# A bash test that runs the pytest framework's code (layout.FRAMEWORK_READ_RE:
# imports axltest, loads its plugin, hands over a pytest root, names its
# files): selected by a framework change too.
PY_READER_RE = re.compile(layout.FRAMEWORK_READ_RE)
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
    (other tests, literal refs) -- read by the cache's own readers
    (scripts/axl_cache_keys.py, which lib/test-cache.sh calls) over @root, so
    selection and the cache cannot disagree on either."""
    keys = load("axl_cache_keys")
    names: dict[str, set[str]] = {}
    try:
        harness = set(keys.harness_files(root))
        for t in tests:
            named = keys.named_tests(root, t)
            names[t] = {*named, *keys.literal_paths(root, t, named, refs=True)}
    except keys.KeyReadError as e:
        raise SelectError(f"the skip cache's key readers (scripts/axl_cache_keys.py): {e}") from None
    if not harness:
        raise SelectError("the skip cache's key readers (scripts/axl_cache_keys.py) named no "
                          "harness file -- they cannot have looked")
    return harness, names


def ctest_of(tree: Path) -> str | None:
    """The ctest beside the cmake that configured @tree, from its cache
    (never whichever is first on PATH: scripts/axl-cmake-pin.sh)."""
    return treelib.cache_value(tree, "CMAKE_CTEST_COMMAND")


def read_listing(tree: Path, listing: Path | None) -> dict[str, list[str]]:
    """The tree's registered tests and their labels: @listing (a saved
    `ctest --show-only=json-v1`), else that command on @tree. Run after the
    build, so the registration is the sources'."""
    if listing is not None:
        try:
            text = listing.read_text(encoding="utf-8")
        except OSError as e:
            raise SelectError(f"the listing {listing}: cannot read: {e.strerror}") from None
        except UnicodeDecodeError:
            raise SelectError(f"the listing {listing}: cannot read: not UTF-8 text") from None
        where = str(listing)
    else:
        ctest = ctest_of(tree)
        if ctest is None:
            raise SelectError(f"{tree} is not configured (its CMakeCache.txt names no ctest) -- "
                              f"build it once")
        # ONE lister (§6 S4, runner.tree): the tree's ctest, the pool off --
        # its mode changes what the registration holds -- and no stub test
        # directory left exported in a shell.
        try:
            r = subprocess.run(treelib.lister_argv(Path(ctest), tree),
                               capture_output=True, text=True, env=treelib.selection_env())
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


def runs_on(script: Path, arch: str) -> bool:
    """Whether the test @script runs on @arch (X64 or AARCH64), by its
    header's arch= as discovery reads it (axltest.meta: a missing one is
    x64; none runs in the x64 tree only)."""
    a = meta.field(script, "arch")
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
    # No base manifest is a refusal only for a question the images answer:
    # a harness change selects everything, which needs none (§6 S6).
    mpath = tree / ".image-manifests" / f"{base_tree}.txt"
    have_base = mpath.is_file()
    try:
        now = im.snapshot(tree)
        changed_imgs = set(im.changed(im.parse(mpath), now)) if have_base else set[str]()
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
    harness, names = cache_readers(root, [*tests, UNIT_RUNNER])
    units = sorted(m.group(1) for p in now if (m := UNIT_RE.match(p)))
    if fmt == "ctest":
        # A unit is its registered test(s): unit.<App>, and its MP pass.
        units = [u for u in units if f"unit.{u}" in listed]

    out: list[tuple[str, str]] = []
    # A deleted path in the pytest tree is the pytest framework's (below), not
    # the bash harness's.
    touched_harness = sorted((paths & harness)
                             | {p for p in deleted if p.startswith(DELETED_HARNESS)
                                and not DELETED_FIXTURE_RE.match(p)
                                and (not layout.in_py_tree(p) or p.startswith(DELETED_RUNNER))}
                             | {p for p in paths if p.startswith(BUILD_PREFIXES)
                                or Path(p).name in BUILD_FILES})
    if not touched_harness and not have_base:
        raise SelectError(f"no image manifest for {base_ref}'s content ({base_tree}) -- build "
                          f"that content once to record it", code=3)
    py = (select_pytest(root, set(ti.read_registry(tree)), arch, store, listed, changed_imgs,
                        paths, deleted, f"harness: {touched_harness[0]}" if touched_harness else "",
                        sdk_changes(paths, added, deleted))
          if fmt == "ctest" else [])
    if touched_harness:
        why = f"harness: {touched_harness[0]}"
        out = [(f"unit {u}", why) for u in units] + [(f"test {t}", why) for t in tests]
        return as_format(out, listed, fmt, py)
    try:
        mapping: dict[str, set[str]] = ti.map_tests(root, tree, arch, tests, store) if tests else {}
    except ti.MapError as e:
        raise SelectError(str(e)) from None
    # The unit runner, or what it hands the binaries: every unit, image or not.
    runner = sorted(({f"test/integration/{UNIT_RUNNER}"} | names.get(UNIT_RUNNER, set())) & paths)
    for u in units:
        if runner:
            out.append((f"unit {u}", f"unit runner: {runner[0]}"))
        elif f"{u}.efi" in changed_imgs:
            out.append((f"unit {u}", f"image: {u}.efi"))
    sdk_change = sdk_changes(paths, added, deleted)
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
            why = f"pytest framework (it reads the framework under {PY_ROOT}): {framework[0]}"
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
                  if layout.in_py_tree(p) and p not in test_files and not p.endswith(PY_PROSE))


# A checkout path written as a string literal in a pytest file (a source it
# compiles at test time, a fixture it reads): what the bash reader
# (_tc_literal_refs) finds in a script's $PROJECT_DIR/<file>.
PY_LITERAL_RE = re.compile(r"""["']((?:[\w.+-]+/)+[\w.+-]+)["']""")


def py_literal_refs(root: Path, script: Path, deleted: set[str]) -> set[str]:
    """The checkout files @script names literally: those that exist, and
    those the change deleted (a deleted input is still a change to it)."""
    try:
        text = script.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set()
    return {m for m in PY_LITERAL_RE.findall(text) if m in deleted or (root / m).is_file()}


def sdk_changes(paths: set[str], added: set[str], deleted: set[str]) -> list[str]:
    """What in the change can break installing, packaging or consuming the SDK
    (SDK_PREFIXES' comment): what selects an @sdk bash test, and a pytest case
    labelled sdk."""
    return sorted({p for p in paths if p.startswith(SDK_PREFIXES) or p in SDK_FILES
                   or (p.startswith("deps/") and not p.endswith(SOURCE_SUFFIXES))}
                  | {p for p in added | deleted if p.startswith(SDK_FILESET_PREFIXES)})


def deps_log(root: Path, tree: Path) -> dict[str, set[str]]:
    """Ninja's deps log for @tree: each object's base name, and the files
    (relative to @root; ones outside it left out) it was last compiled
    against. Asked of the ninja the tree was configured with."""
    try:
        cache = (tree / "CMakeCache.txt").read_text(encoding="utf-8", errors="replace")
    except OSError:
        cache = ""
    m = re.search(r"^CMAKE_MAKE_PROGRAM:[A-Z]+=(.+)$", cache, re.M)
    ninja = m.group(1) if m else None
    if ninja is None:
        raise SelectError(f"{tree} names no ninja (CMAKE_MAKE_PROGRAM): it is not configured")
    out: dict[str, set[str]] = {}
    cur: set[str] | None = None
    prefix = f"{root.resolve()}/"
    for line in run([ninja, "-C", str(tree), "-t", "deps"], "ninja -t deps").splitlines():
        if line and not line[0].isspace():
            cur = out.setdefault(Path(line.split(":", 1)[0]).name, set())
        elif cur is not None and line.strip().startswith(prefix):
            cur.add(line.strip()[len(prefix):])
    if not out:
        raise SelectError(f"ninja -t deps in {tree} named no object: it cannot have looked")
    return out


def select_pytest(root: Path, regset: set[str], arch: str, store: Path, listed: dict[str, list[str]],
                  changed_imgs: set[str], paths: set[str], deleted: set[str],
                  everything: str, sdk_change: Sequence[str] = ()) -> list[tuple[str, str]]:
    """The pytest tests a change reaches, as CTest names (the module doc's
    PYTEST). @regset: the tree's images; @everything: the bash harness's
    reason, when it changed; @sdk_change: what could break the staged SDK
    (sdk_changes), which selects a case labelled sdk as it does an @sdk test."""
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
        named = sorted(py_literal_refs(root, root / own, deleted) & (paths | deleted))
        if reason_all or own in paths or named:
            if bundle in listed:
                out.append((bundle, reason_all or f"input: {own if own in paths else named[0]}"))
            continue
        sdk_nodes = {n for n in nodes if "sdk" in listed[n]} if sdk_change else set[str]()
        if not nodes or not (changed_imgs or sdk_nodes):
            continue                 # the framework's own file: no image selects it
        script = root / own
        picked: list[tuple[str, str]] = []
        for n in nodes:
            if n in sdk_nodes:
                picked.append((n, f"sdk: {sdk_change[0]}"))
                continue
            if not changed_imgs:
                continue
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


# ---------------------------------------------------------------------------
# Preview (§10 of docs/AXL-Test-Runner-Port-Design.md):
# a no-build upper bound from linker maps and the Ninja graph.
# ---------------------------------------------------------------------------

def parse_map_library_objs(map_path: Path, libaxl_path: str) -> set[str]:
    """The libaxl.a archive-member basenames that @map_path records.

    Reads the "Archive member included" section only; stops at the next
    section ("Discarded input sections", "Linker script and memory map").
    Returns names like ``axl-mem.c.obj``."""
    prefix = libaxl_path + "("
    objs: set[str] = set()
    in_archive = False
    try:
        for line in map_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if "Archive member included" in line:
                in_archive = True
                continue
            if not in_archive:
                continue
            if line.startswith("Discarded") or line.startswith("Linker script"):
                break
            # Lines of the form: "/path/to/libaxl.a(axl-mem.c.obj)"
            if line.startswith(prefix) and line.endswith(")"):
                objs.add(line[len(prefix):-1])
    except OSError:
        pass
    return objs


def _build_so_to_efis(tree: Path) -> dict[str, set[str]]:
    """Map each non-stub .so path (relative to @tree) to the .efi names in
    the registry that derive from it.

    The registry lists ``tools/grep.efi`` and ``tools/raw/grep.efi``, both
    produced from ``tools/grep.so``.  Pack-stub images are excluded: they
    link differently and have no map."""
    reg = tree / "axl-images.txt"
    try:
        entries = [e for e in reg.read_text(encoding="utf-8").splitlines() if e.endswith(".efi")]
    except OSError as e:
        raise SelectError(f"cannot read {reg}: {e.strerror}") from None
    result: dict[str, set[str]] = {}
    for efi in entries:
        p = Path(efi)
        # Direct: tools/grep.efi → tools/grep.so
        candidate = str(p.parent / (p.stem + ".so"))
        if (tree / candidate).is_file():
            result.setdefault(candidate, set()).add(efi)
            continue
        # Raw variant: tools/raw/grep.efi → tools/grep.so
        if p.parent.name == "raw":
            candidate2 = str(p.parent.parent / (p.stem + ".so"))
            if (tree / candidate2).is_file():
                result.setdefault(candidate2, set()).add(efi)
    return result


def _check_maps_fresh(tree: Path, so_to_efis: dict[str, set[str]]) -> list[str]:
    """Return a list of problems (stale or missing maps).

    A pack stub (.stub.so) legitimately has no map; skip it.  Any other
    .so that has a map file must have it at least as new as the .so itself."""
    problems: list[str] = []
    for so_rel in so_to_efis:
        so_path = tree / so_rel
        map_path = Path(str(so_path) + ".map")
        if not map_path.is_file():
            problems.append(f"{so_rel}: map missing (rebuild the tree)")
        elif map_path.stat().st_mtime < so_path.stat().st_mtime:
            problems.append(f"{so_rel}: map older than image (rebuild the tree)")
    return problems


def preview(root: Path, tree: Path, arch: str, base_ref: str,
            store: Path, listing: Path | None = None,
            fmt: str = "legacy",
            change: tuple[set[str], set[str], set[str]] | None = None) -> list[tuple[str, str]]:
    """Like select() but no build; uses linker maps for library sources and
    the Ninja graph for image-own sources (§10). @change, when given, is the
    change (changed, deleted, added) instead of git's since @base_ref --
    `axltest covers` asks this of named files.

    Returns an UPPER BOUND: the preview may select more tests than bytes
    would, but never fewer.  Callers should print the PREVIEW header."""
    ti = load("test-images")
    base = "" if change is not None else run(
        ["git", "-C", str(root), "rev-parse", "--verify", f"{base_ref}^{{commit}}"],
        f"git rev-parse {base_ref}").strip()

    if not (tree / "CMakeCache.txt").is_file():
        raise SelectError(f"{tree} is not configured (no CMakeCache.txt) -- build it once first")

    # Build the so → efi-names mapping from the registry
    so_to_efis = _build_so_to_efis(tree)

    # Check map freshness: stale maps make the preview unreliable.
    problems = _check_maps_fresh(tree, so_to_efis)
    if problems:
        raise SelectError(
            f"maps stale or missing -- rebuild with ARCH=x64 BUILD=DEBUG all; "
            f"first issue: {problems[0]}"
        )

    # Build the libaxl.a object → {so_rel} mapping from all map files.
    lib_obj_to_sos: dict[str, set[str]] = {}
    libaxl = str(tree / "lib" / "libaxl.a")
    for so_rel, _efis in so_to_efis.items():
        map_path = Path(str(tree / so_rel) + ".map")
        for obj in parse_map_library_objs(map_path, libaxl):
            lib_obj_to_sos.setdefault(obj, set()).add(so_rel)

    # Build a source-basename → repo-relative-source-path table from src/.
    # This covers only files whose object basename (axl-mem.c → axl-mem.c.obj)
    # matches the map entry.  Headers are covered by the deps log (Ninja
    # inputs) and are not in this table.
    src_root = root / "src"
    basename_to_src: dict[str, str] = {}  # "axl-mem.c" → "src/mem/axl-mem.c"
    for p in src_root.rglob("*"):
        if p.suffix in SOURCE_SUFFIXES and p.is_file():
            basename_to_src[p.name] = str(p.relative_to(root))

    # source → {so_rel}: combines the library map route and the Ninja inputs
    # route for image-own sources.
    src_to_sos: dict[str, set[str]] = {}
    for obj_name, sos in lib_obj_to_sos.items():
        # "axl-mem.c.obj" → "axl-mem.c"
        src_name = obj_name.removesuffix(".obj")
        src_path = basename_to_src.get(src_name)
        if src_path:
            src_to_sos.setdefault(src_path, set()).update(sos)

    # For non-library sources, we need a Ninja inputs lookup.  Build a
    # source-basename → {so_rel} table from build.ninja by scanning which
    # CUSTOM_COMMAND rules (linking .so files) list which .obj files.
    # Key detail: the COMMAND line in build.ninja names absolute obj paths,
    # so we match by basename (grep.c.obj → tools/grep.so).
    # For image-own sources (not in libaxl.a), read build.ninja to find which
    # .so files compile each source, using two maps built in a single pass:
    #   obj_base → {so_rel}  (from CUSTOM_COMMAND rules)
    #   obj_base → src_path  (from C_COMPILER rules)
    build_ninja = tree / "build.ninja"
    ninja_obj_to_sos: dict[str, set[str]] = {}
    if build_ninja.is_file():
        obj_to_src: dict[str, str] = {}
        c_compiler_re = re.compile(r"^build\s+\S+\.obj\s*:\s*C_COMPILER\S*\s+(\S+)")
        try:
            for raw_line in build_ninja.read_text(encoding="utf-8",
                                                  errors="replace").splitlines():
                line = raw_line.strip()
                # CUSTOM_COMMAND rule: "build a.so b.so.map | ph: CUSTOM_COMMAND objs..."
                if line.startswith("build ") and ": CUSTOM_COMMAND " in line:
                    targets_part, _, after = line.partition(": CUSTOM_COMMAND ")
                    new_sos = [t for t in targets_part.removeprefix("build ").split()
                               if t.endswith(".so") and not t.endswith(".stub.so")]
                    for obj_tok in after.split("||")[0].split():
                        if obj_tok.endswith(".obj"):
                            ob = Path(obj_tok).name
                            for s in new_sos:
                                ninja_obj_to_sos.setdefault(ob, set()).add(s)
                    continue
                # C_COMPILER rule: "build <obj>: C_COMPILER__* <source>"
                m = c_compiler_re.match(line)
                if m:
                    # line.split()[1] is "path/to/foo.c.obj:" -- strip the colon
                    obj_base = Path(line.split()[1].rstrip(":")).name
                    src_abs = m.group(1).split("||")[0]
                    try:
                        src_rel = str(Path(src_abs).relative_to(root))
                    except ValueError:
                        src_rel = src_abs
                    obj_to_src[obj_base] = src_rel
        except OSError:
            pass

        # Apply: obj_base → sos and obj_base → src_path → extend src_to_sos
        for obj_base, sos in ninja_obj_to_sos.items():
            src_path = obj_to_src.get(obj_base)
            if src_path:
                src_to_sos.setdefault(src_path, set()).update(sos)

    # Compute affected .efi image names from the changed paths.
    paths, deleted, added = change if change is not None else changed_paths(root, base)

    # A header -- any input no map entry names (a .h, an .inc, what a .S
    # includes) -- reaches the objects compiled against it, by Ninja's deps
    # log, and so their images. Without it a header reached nothing at all.
    unmapped = {p for p in paths if p not in src_to_sos}
    if unmapped:
        for obj, deps in deps_log(root, tree).items():
            hit = unmapped & deps
            if hit:
                sos = lib_obj_to_sos.get(obj, set()) | ninja_obj_to_sos.get(obj, set())
                for h in hit:
                    src_to_sos.setdefault(h, set()).update(sos)
    it = root / "test" / "integration"
    listed = read_listing(tree, listing)
    if BASH_DISCOVERY_FAILED in listed:
        raise SelectError(f"the tree's bash test registration failed ({BASH_DISCOVERY_FAILED} is "
                          f"registered) -- run that test to see why")
    tests: list[str] = []
    for n in sorted(listed):
        if n.startswith("integration.test-"):
            script = f"{n.removeprefix('integration.')}.sh"
            if not (it / script).is_file():
                raise SelectError(f"the listing names {n}, but {it / script} is not there")
            tests.append(script)
    harness, names = cache_readers(root, [*tests, UNIT_RUNNER])

    im = load("image-manifest")
    try:
        now_manifest = im.snapshot(tree)
    except im.ManifestError as e:
        raise SelectError(str(e)) from None
    units = sorted(m.group(1) for p in now_manifest if (m := UNIT_RE.match(p)))
    if fmt == "ctest":
        units = [u for u in units if f"unit.{u}" in listed]

    touched_harness = sorted((paths & harness)
                             | {p for p in deleted if p.startswith(DELETED_HARNESS)
                                and not DELETED_FIXTURE_RE.match(p)
                                and (not layout.in_py_tree(p) or p.startswith(DELETED_RUNNER))}
                             | {p for p in paths if p.startswith(BUILD_PREFIXES)
                                or Path(p).name in BUILD_FILES})
    # From the changed source paths, derive the affected .efi names.
    preview_efis: set[str] = set()  # names as they appear in the registry
    for path in paths:
        sos = src_to_sos.get(path)
        if sos:
            for so_rel in sos:
                preview_efis.update(so_to_efis.get(so_rel, set()))

    # The pytest tests: the byte judge's own rule (select_pytest), over the
    # images the maps say could change -- so a case whose observed record
    # names one of them is selected as the bytes would select it. (It once had
    # a rule of its own that read no image at all: a tools/grep.c edit
    # previewed no grep case, under the byte judge -- no upper bound.)
    py = (select_pytest(root, set(ti.read_registry(tree)), arch, store, listed, preview_efis,
                        paths, deleted, f"harness: {touched_harness[0]}" if touched_harness else "",
                        sdk_changes(paths, added, deleted))
          if fmt == "ctest" else [])
    if touched_harness:
        why = f"harness: {touched_harness[0]}"
        out: list[tuple[str, str]] = ([(f"unit {u}", why) for u in units]
                                      + [(f"test {t}", why) for t in tests])
        return as_format(out, listed, fmt, py)

    # Build the test → {efi} mapping (same as select(), but driven by
    # preview_efis instead of byte-changed images).
    try:
        mapping: dict[str, set[str]] = (ti.map_tests(root, tree, arch, tests, store)
                                        if tests else {})
    except ti.MapError as e:
        raise SelectError(str(e)) from None

    runner = sorted(({f"test/integration/{UNIT_RUNNER}"} | names.get(UNIT_RUNNER, set())) & paths)
    out = []
    for u in units:
        if runner:
            out.append((f"unit {u}", f"unit runner: {runner[0]}"))
        elif f"{u}.efi" in preview_efis:
            out.append((f"unit {u}", f"preview: {u}.efi"))
    sdk_change = sdk_changes(paths, added, deleted)
    framework = py_framework(listed, paths, deleted)
    for t in tests:
        vals = mapping[t]
        hit = sorted(vals & preview_efis)
        own = sorted(({f"test/integration/{t}", f"test/integration/{Path(t).stem}.nsh"}
                      | names.get(t, set())) & paths)
        why = ""
        if hit:
            why = f"preview: {hit[0]}"
        elif own:
            why = f"input: {own[0]}"
        elif preview_efis and "*" in vals:
            why = "opaque: images in preview"
        elif preview_efis and "?" in vals:
            why = "unknown (no observed run): images in preview"
        elif "@sdk" in vals and sdk_change:
            why = f"sdk: {sdk_change[0]}"
        elif framework and PY_READER_RE.search(ti.strip_comments(
                (it / t).read_text(encoding="utf-8", errors="replace"))):
            why = f"pytest framework (it reads the framework under {PY_ROOT}): {framework[0]}"
        if why:
            out.append((f"test {t}", why))
    return as_format(out, listed, fmt, py)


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
    ap.add_argument("--preview", action="store_true",
                    help="upper-bound mode: answer from linker maps + Ninja graph, no build "
                         "(§10 of docs/AXL-Test-Runner-Port-Design.md); implies --no-build; "
                         "result is a superset of the byte judge's output")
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
        if args.preview:
            print("affected-tests: PREVIEW -- upper bound from linker maps + Ninja graph; "
                  "may be coarser than the byte judge", file=sys.stderr)
            picked = preview(root, args.tree.resolve(), args.arch, args.base, store,
                             listing=args.listing, fmt=args.format)
        else:
            picked = select(root, args.tree.resolve(), args.arch, args.base, store,
                            build=not args.no_build, listing=args.listing, fmt=args.format)
    except SelectError as e:
        print(f"affected-tests: {e}", file=sys.stderr)
        return e.code
    except OSError as e:
        # A file a reader did not expect to fail on (a cache record that is
        # a directory): could not judge, said -- not exit 1 and a traceback
        # (§6 S7), which reads as a failure of what was judged.
        what = f"cannot read {e.filename}: {e.strerror}" if e.filename else str(e)
        print(f"affected-tests: {what}", file=sys.stderr)
        return 2
    except UnicodeDecodeError as e:
        print(f"affected-tests: a file it read is not UTF-8 text ({e.reason})", file=sys.stderr)
        return 2
    for item, why in picked:
        print(item)
        if args.verbose:
            print(f"  because {why}")
    return 0

