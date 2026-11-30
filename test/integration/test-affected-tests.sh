#!/bin/bash
# test-meta: arch=none needs=jq est=33 local-only=0 guest=none
# guest=none: host-only -- its test_add_efi lines are fixture TEXT, never run.
# test-affected-tests.sh -- which unit binaries and integration tests does a
# change reach? (scripts/affected-tests.py, docs/AXL-Test-Selection-Design.md
# §4.4)
#
# Pinned on a fixture repo (a git history, a build tree with a base image
# manifest at the base commit, test scripts, an observed record):
#
#   - a changed image selects the unit binary that IS it and every test that
#     stages it, nothing else;
#   - an opaque (*) or unknown (?) test is selected when any image changed,
#     and not when none did;
#   - an @sdk test is selected by what can break installing, packaging or
#     consuming the SDK -- the interface, shipped files, SDK-only sources, the
#     library's file set -- and NOT by an edit inside an existing module;
#   - a test whose own script changed, or a tree file it names literally, is
#     selected;
#   - a harness change (scripts/...) selects every test and every unit;
#   - nothing changed prints nothing, exit 0; a missing base manifest is
#     exit 3, named -- never an empty selection;
#   - the CONTROL: the same changed source with byte-identical images selects
#     nothing image-driven;
#   - the universe is the tree's CTest listing (--listing stands in for
#     `ctest -N --show-only=json-v1`), and --format=ctest prints CTest names;
#   - PYTEST (docs/AXL-Test-Phase2-Design.md §4.1): a framework edit selects
#     every pytest test and nothing else; a test file edit its file; an image
#     change the nodes whose per-node record names it; a node with no
#     current record is unknown (?); every node selected collapses to the
#     bundle; a bash-harness edit includes them;
#   - SUPERSET: on each synthetic change the bash selection through the
#     listing is the old one, name for name, and on the real trees the
#     listing's bash tests are exactly what the old glob selected from.
#
# Usage: ./test/integration/test-affected-tests.sh

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=/dev/null
source "$SCRIPT_DIR/common-test.sh"
set +e
set -uo pipefail

AT="$PROJECT_DIR/scripts/affected-tests.py"
IM="$PROJECT_DIR/scripts/image-manifest.py"
TMP="$(mktemp -d -t axl-affected.XXXXXXXX)"; axl_trap_exit 'rm -rf "$TMP"'

want() {
    if [[ "$2" == "$3" ]]; then test_host_pass "$1"
    else test_host_fail "$1: got
$2
want
$3"; fi
}

# --- the fixture -------------------------------------------------------------
R="$TMP/repo"; I="$R/test/integration"; T="$R/build/x64-debug"
mkdir -p "$I/lib" "$R/scripts" "$R/src" "$R/test/pool" "$R/test/fixtures" "$T/tools"
git -C "$R" init -q
printf 'build/\n' > "$R/.gitignore"
printf 'echo qemu\n' > "$R/scripts/run-qemu.sh"
printf 'int f(void){return 1;}\n' > "$R/src/x.c"
printf '{a: 1}\n' > "$R/test/fixtures/x.json5"
printf '# common\n' > "$I/common-test.sh"
printf '# test-meta: arch=x64 needs= est=1 local-only=0\ntest_add_efi "$TEST_BUILD_DIR/AxlTestNet.efi"\n' > "$I/test-net.sh"
printf '# test-meta: arch=x64 needs= est=1 local-only=0\ntest_add_efi "$TEST_BUILD_DIR/AxlTestData.efi"\n' > "$I/test-data.sh"
printf '# test-meta: arch=x64 needs= est=1 local-only=0\ncp "$(pick)" "$TEST_STAGING/"\n' > "$I/test-opaque.sh"
printf '# test-meta: arch=none needs= est=1 local-only=0\n"$PROJECT_DIR/scripts/install.sh" --prefix x\n' > "$I/test-sdk.sh"
printf '# test-meta: arch=none needs= est=1 local-only=0\ngrep -q a "$PROJECT_DIR/test/fixtures/x.json5"\n' > "$I/test-fixture.sh"
printf '# test-meta: arch=x64 needs= est=1 local-only=0\ntest_add_efi "$TEST_BUILD_DIR/tools/cat.efi"\n' > "$I/test-unknown.sh"
# test-axl.sh is the unit runner (no `unit` is a test-*.sh it maps); the data
# it hands the binaries is named literally.
mkdir -p "$R/test/data"; printf 'd\n' > "$R/test/data/units.json5"
printf '# unit runner\ncp "$PROJECT_DIR/test/data/units.json5" "$TEST_STAGING/"\n' > "$I/test-axl.sh"
# A test that runs another (named), and one with a companion .nsh.
printf '# test-meta: arch=x64 needs= est=1 local-only=0\nbash "$SCRIPT_DIR/test-data.sh"\n' > "$I/test-wrap.sh"
printf '# test-meta: arch=x64 needs= est=1 local-only=0\ntest_use_nsh\n' > "$I/test-nsh.sh"
# A bash test that runs the pytest framework's code (test-check-test-est.sh
# imports axltest; test-pool-default-socket.sh runs python from py/).
printf '# test-meta: arch=none needs= est=1 local-only=0\n(cd "$PROJECT_DIR/test/integration/py" && python3 -c x)\n' > "$I/test-py.sh"
printf 'echo hi\n' > "$I/test-nsh.nsh"
mkdir -p "$R/cmake"; printf '# cmake\n' > "$R/cmake/X.cmake"
printf 'rm -rf x\n' > "$R/test/integration/lib/fx-lib.sh"
printf '# stays\n' > "$R/test/integration/lib/keep.sh"
# The pytest tests: the framework, a tool file of three nodes, the framework's
# own file, and prose.
P="$I/py"; mkdir -p "$P/axltest" "$P/tools" "$P/harness"
printf '# plugin\n' > "$P/axltest/plugin.py"
printf '# root\n' > "$P/conftest.py"
printf '[pytest]\n' > "$P/pytest.ini"
printf 'pytest==9.0.2\n' > "$P/requirements.txt"
printf '# how to\n' > "$P/README.md"
printf 'CASES = ["grep.efi a", "cat.efi b"]\ndef test_b(): pass\n' > "$P/tools/test_t.py"
printf 'def test_h(): pass\n' > "$P/harness/test_h.py"
git -C "$R" add -A && git -C "$R" -c user.email=t@t -c user.name=t commit -q -m base
base=$(git -C "$R" rev-parse HEAD)
btree=$(git -C "$R" rev-parse 'HEAD^{tree}')   # snapshots are filed by source content

# Observed records for every guest test but test-unknown (which stays ?).
O="$TMP/observed"; mkdir -p "$O"
for t in test-net test-data test-opaque test-wrap test-nsh; do
    printf '# script %s\n' "$(sha256sum "$I/$t.sh" | cut -d' ' -f1)" > "$O/$t.sh@X64.txt"
done
printf 'AxlTestNet.efi\n' >> "$O/test-net.sh@X64.txt"
# Per-node pytest records (axltest, §4.1.3): test_a[grep] staged grep.efi,
# test_a[cat] cat.efi, test_b nothing.
mkdir -p "$O/pytest"
PYSHA=$(sha256sum "$P/tools/test_t.py" | cut -d' ' -f1)
noderec() {   # noderec NODE [IMAGE...] -- its record, for the file as committed
    local n="$1"; shift
    { printf '# script %s\n' "$PYSHA"; [[ $# -eq 0 ]] || printf '%s\n' "$@"; } \
        > "$O/pytest/pytest.tools.test_t.py::$n@X64.txt"
}
noderec 'test_a[grep]' tools/grep.efi
noderec 'test_a[cat]' tools/cat.efi
noderec test_b

# The tree's CTest listing (`ctest -N --show-only=json-v1`): the registration
# decides the universe -- arch, the pytest nodes, the fixtures.
# listing OUT NAME|LABEL,LABEL... -- a json-v1 listing of those tests.
listing() {
    local out="$1"; shift
    jq -n '{kind: "ctestInfo", tests: ($ARGS.positional | map(split("|")
           | {name: .[0], properties: [{name: "LABELS", value: (.[1] | split(","))}]}))}' \
       --args "$@" > "$out"
}
BASH_TESTS=()
for t in test-net test-data test-opaque test-sdk test-fixture test-unknown test-wrap test-nsh test-py; do
    BASH_TESTS+=("integration.$t|arch:x64,integration")
done
PY_TESTS=("pytest.harness/test_h.py|pytest,selftest"
          "pytest.tools/test_t.py|integration,pytest,bundle,bundle:tools,guest:plain"
          "pytest.tools/test_t.py::test_a[grep]|pytest,case,module:tools,guest:plain"
          "pytest.tools/test_t.py::test_a[cat]|pytest,case,module:tools,guest:plain"
          "pytest.tools/test_t.py::test_b|pytest,case,module:tools,guest:plain")
L="$TMP/listing.json"
listing "$L" "integration.prep|prep" "${BASH_TESTS[@]}" "unit.AxlTestNet|arch:x64,unit" \
    "unit.AxlTestData|arch:x64,unit" "unit.ratchet|unit" "${PY_TESTS[@]}" "pytest.prep|prep"

# The tree: its registry, its images, and the base manifest at the base commit.
printf '%s\n' AxlTestNet.efi AxlTestData.efi tools/cat.efi tools/grep.efi tools/agent.efi > "$T/axl-images.txt"
printf 'net-1' > "$T/AxlTestNet.efi"; printf 'data-1' > "$T/AxlTestData.efi"; printf 'cat-1' > "$T/tools/cat.efi"
printf 'grep-1' > "$T/tools/grep.efi"; printf 'agent-1' > "$T/tools/agent.efi"
mkdir -p "$T/.image-manifests"
python3 "$IM" snapshot --tree "$T" --out "$T/.image-manifests/$btree.txt"

# The selector BUILDS the tree before judging (an edited, unbuilt file must
# not read as nothing reached). Here a stub stands in for axl-build.sh and
# logs what it was asked to build.
BUILDSTUB="$TMP/build-stub.sh"
printf '#!/bin/bash\necho "$*" >> %q\n' "$TMP/builds.log" > "$BUILDSTUB"; chmod +x "$BUILDSTUB"
sel() { AXL_AFFECTED_BUILD="$BUILDSTUB" python3 "$AT" --tree "$T" --root "$R" --observed "$O" \
            --listing "$L" --arch X64 --base "$base" "$@" 2>&1; }
selc() { sel --format=ctest "$@"; }

echo "=== affected tests ==="

out=$(sel); rc=$?
want "nothing changed: nothing selected, exit 0" "$out rc=$rc" " rc=0"
want "it built the tree first, by the tree's own arch and build type" "$(cat "$TMP/builds.log")" \
    "ARCH=x64 BUILD=DEBUG all"
: > "$TMP/builds.log"; sel --no-build > /dev/null
want "--no-build builds nothing (a front end that just built)" "$(cat "$TMP/builds.log")" ""
# The build script's name, kept out of the literal text: gate.check-test-meta
# reads `scripts/<that name>` as a build line, even inside a quoted message.
AB="axl-build.sh"
# With the REAL build script it may only build the tree it judges:
# axl-build.sh builds this checkout's build/<preset>, so any other tree
# would be judged stale after building its neighbour.
out=$(python3 "$AT" --tree "$T" --root "$R" --observed "$O" --arch X64 --base "$base" 2>&1); rc=$?
want "the real build script and a tree that is not this checkout's: refused, nothing built" \
    "$out rc=$rc" \
    "affected-tests: $T is not $PROJECT_DIR/build/x64-debug -- scripts/$AB would build that one, not this (pass --no-build to judge it as it is) rc=2"
mkdir -p "$TMP/build/x64-debug-rtk"
out=$(AXL_AFFECTED_BUILD="$BUILDSTUB" python3 "$AT" --tree "$TMP/build/x64-debug-rtk" --root "$R" \
      --observed "$O" --arch X64 --base "$base" 2>&1); rc=$?
want "a tree no preset names (the RTK tree): refused" "$out rc=$rc" \
    "affected-tests: $TMP/build/x64-debug-rtk: not a build/<x64|aa64>-<debug|release> tree -- cannot build it (pass --no-build to judge it as it is) rc=2"
: > "$TMP/builds.log"
out=$(sel --base no-such-ref); rc=$?
want "a bad --base fails before any build" "$(cat "$TMP/builds.log") rc=$rc" " rc=2"
printf '#!/bin/bash\necho "error: the link failed" >&2\nexit 1\n' > "$TMP/build-fails.sh"; chmod +x "$TMP/build-fails.sh"
out=$(AXL_AFFECTED_BUILD="$TMP/build-fails.sh" python3 "$AT" --tree "$T" --root "$R" --observed "$O" \
      --arch X64 --base "$base" 2>&1); rc=$?
want "a build that fails is exit 2, named -- never a selection over stale images" "$out rc=$rc" \
    "affected-tests: building $T failed (ARCH=x64 BUILD=DEBUG all) -- nothing judged: error: the link failed rc=2"

# A source change that rebuilt AxlTestNet.efi (and nothing else).
printf 'int f(void){return 2;}\n' > "$R/src/x.c"; printf 'net-2' > "$T/AxlTestNet.efi"
out=$(sel); rc=$?
want "a changed image: its unit, the tests staging it, the opaque and the unknown -- NOT the @sdk test (an edit inside an existing module)" \
    "$out rc=$rc" \
"unit AxlTestNet
test test-net.sh
test test-opaque.sh
test test-unknown.sh rc=0"

# CONTROL: the same source change, images byte-identical to the base.
printf 'net-1' > "$T/AxlTestNet.efi"
out=$(sel); rc=$?
want "control: a source change that left every image identical selects nothing" \
    "$out rc=$rc" " rc=0"
git -C "$R" checkout -q src/x.c

# @sdk tests are reached by what can break installing, packaging or consuming
# the SDK: the interface (include/), the SDK and packaging trees, and the
# FILE SET under src/ -- not an edit inside an existing module.
mkdir -p "$R/include"; printf '#pragma once\n' > "$R/include/x.h"
want "a public header added: the @sdk test" "$(sel)" "test test-sdk.sh"
rm -rf "$R/include"
printf 'int g(void){return 0;}\n' > "$R/src/new.c"
want "a source file added under src/: the @sdk test" "$(sel)" "test test-sdk.sh"
rm -f "$R/src/new.c"
git -C "$R" rm -q src/x.c
want "a source file removed under src/: the @sdk test" "$(sel)" "test test-sdk.sh"
git -C "$R" reset -q --hard

# Every other trigger, one at a time, each against a clean tree. A COMMITTED
# add first (the --diff-filter=A path; the adds above are untracked).
mkdir -p "$R/src/cxxrt" "$R/src/data" "$R/src/mem" "$R/deps/lib" "$R/share" "$R/sdk" "$R/packaging" \
    "$R/third_party/x" "$R/include" "$R/tools"
for f in src/cxxrt/axl-cxxrt-nothrow.cpp src/data/axl-str-compat.c src/mem/axl-intrinsics.c \
         deps/lib/LICENSE deps/lib/lib.c share/pci-ids.json5 sdk/hello.c packaging/install.sh \
         third_party/x/LICENSE include/axl.h tools/cat.c README.md LICENSE NOTICE CHANGELOG.md \
         THIRD_PARTY.md; do
    printf 'v1\n' > "$R/$f"
done
git -C "$R" add -A && git -C "$R" -c user.email=t@t -c user.name=t commit -q -m more
base2=$(git -C "$R" rev-parse HEAD)
cp "$T/.image-manifests/$btree.txt" "$T/.image-manifests/$(git -C "$R" rev-parse 'HEAD^{tree}').txt"
sel2() { AXL_AFFECTED_BUILD="$BUILDSTUB" python3 "$AT" --tree "$T" --root "$R" --observed "$O" \
             --listing "$L" --arch X64 --base "$base2" 2>&1; }
printf 'int h(void){return 0;}\n' > "$R/src/added.c"; git -C "$R" add src/added.c
want "a COMMITTED/staged source add under src/: the @sdk test" "$(sel2)" "test test-sdk.sh"
git -C "$R" reset -q --hard
for f in src/cxxrt/axl-cxxrt-nothrow.cpp src/data/axl-str-compat.c src/mem/axl-intrinsics.c \
         deps/lib/LICENSE share/pci-ids.json5 sdk/hello.c packaging/install.sh \
         third_party/x/LICENSE include/axl.h README.md LICENSE NOTICE CHANGELOG.md THIRD_PARTY.md; do
    printf 'v2\n' > "$R/$f"
    want "an edit to $f (SDK-only source or shipped file): the @sdk test" "$(sel2)" "test test-sdk.sh"
    git -C "$R" checkout -q -- "$f"
done
for f in deps/lib/lib.c tools/cat.c; do
    printf 'v2\n' > "$R/$f"
    want "an edit inside an existing module ($f), images unchanged: nothing" "$(sel2)" ""
    git -C "$R" checkout -q -- "$f"
done
printf 'new\n' > "$R/tools/new.c"
want "a file added under tools/: the @sdk test" "$(sel2)" "test test-sdk.sh"
rm -f "$R/tools/new.c"
printf 'new\n' > "$R/deps/lib/new.c"
want "a file added under deps/: the @sdk test" "$(sel2)" "test test-sdk.sh"
rm -f "$R/deps/lib/new.c"
# Back to the first base for the cases below.
git -C "$R" reset -q --hard "$base"

printf '# test-meta: arch=x64 needs= est=1 local-only=0\ntest_add_efi "$TEST_BUILD_DIR/AxlTestNet.efi"\n# edited\n' > "$I/test-net.sh"
want "a test's own script changed: that test" "$(sel)" "test test-net.sh"
git -C "$R" checkout -q test/integration/test-net.sh

printf '{a: 2}\n' > "$R/test/fixtures/x.json5"
want "a tree file a test names literally changed: that test" "$(sel)" "test test-fixture.sh"
git -C "$R" checkout -q test/fixtures/x.json5

printf 'echo qemu2\n' > "$R/scripts/run-qemu.sh"
out=$(sel -v); rc=$?
want "a harness change: every test and every unit, and -v says why" "$out rc=$rc" \
"unit AxlTestData
  because harness: scripts/run-qemu.sh
unit AxlTestNet
  because harness: scripts/run-qemu.sh
test test-data.sh
  because harness: scripts/run-qemu.sh
test test-fixture.sh
  because harness: scripts/run-qemu.sh
test test-net.sh
  because harness: scripts/run-qemu.sh
test test-nsh.sh
  because harness: scripts/run-qemu.sh
test test-opaque.sh
  because harness: scripts/run-qemu.sh
test test-py.sh
  because harness: scripts/run-qemu.sh
test test-sdk.sh
  because harness: scripts/run-qemu.sh
test test-unknown.sh
  because harness: scripts/run-qemu.sh
test test-wrap.sh
  because harness: scripts/run-qemu.sh rc=0"
git -C "$R" checkout -q scripts/run-qemu.sh

# --- the review's cases ------------------------------------------------------
git -C "$R" rm -q test/integration/lib/fx-lib.sh
want "a DELETED harness file is still a harness change: everything" \
    "$(sel | wc -l)" "$(( 2 + 9 ))"
git -C "$R" reset -q --hard

git -C "$R" mv scripts/run-qemu.sh src/run-qemu.sh
want "a RENAMED harness file: its old path counts (no rename folding) -- everything" \
    "$(sel | wc -l)" "$(( 2 + 9 ))"
git -C "$R" reset -q --hard

printf '# unit runner, edited\ncp "$PROJECT_DIR/test/data/units.json5" "$TEST_STAGING/"\n' > "$I/test-axl.sh"
want "the unit runner changed: every unit, no image needed" "$(sel | grep '^unit ')" \
    "unit AxlTestData
unit AxlTestNet"
git -C "$R" checkout -q test/integration/test-axl.sh
printf 'd2\n' > "$R/test/data/units.json5"
want "data the unit runner hands the binaries changed: every unit" "$(sel | grep '^unit ')" \
    "unit AxlTestData
unit AxlTestNet"
git -C "$R" checkout -q test/data/units.json5

printf '# cmake 2\n' > "$R/cmake/X.cmake"
want "a build-system change (cmake/): everything" "$(sel | wc -l)" "$(( 2 + 9 ))"
git -C "$R" checkout -q cmake/X.cmake

printf '# test-meta: arch=x64 needs= est=1 local-only=0\ntest_add_efi "$TEST_BUILD_DIR/AxlTestData.efi"\n# edited\n' > "$I/test-data.sh"
want "a test another test runs changed: both" "$(sel)" "test test-data.sh
test test-wrap.sh"
git -C "$R" checkout -q test/integration/test-data.sh

# A companion .nsh sits at the top of test/integration, which the skip
# cache's rule calls harness -- selection follows it (phase 4 narrows it).
printf 'echo bye\n' > "$I/test-nsh.nsh"
want "a test's companion .nsh changed: harness by the cache's own rule -- everything" \
    "$(sel | wc -l)" "$(( 2 + 9 ))"
git -C "$R" checkout -q test/integration/test-nsh.nsh


echo "=== pytest: the framework, a test file, an image, the records ==="
# THE LIVE DEFECT (phase 1): an edit under test/integration/py/ selected
# NOTHING -- _tc_harness_files never looks there, and no test is named after
# a .py -- so `run-integration.sh --affected` said "no integration test
# affected" after an axltest edit.
ALLPY="integration.test-py
pytest.harness/test_h.py
pytest.tools/test_t.py"
for f in axltest/plugin.py conftest.py pytest.ini requirements.txt; do
    printf '# edited\n' >> "$P/$f"
    out=$(selc -v); rc=$?
    want "a framework edit ($f): every pytest test (each file's nodes collapsed to its bundle), the bash test that runs py/ code, nothing else" \
        "$out rc=$rc" \
"integration.test-py
  because pytest framework (it reads test/integration/py): test/integration/py/$f
pytest.harness/test_h.py
  because pytest framework: test/integration/py/$f
pytest.tools/test_t.py
  because pytest framework: test/integration/py/$f rc=0"
    git -C "$R" checkout -q -- "test/integration/py/$f"
done
printf 'def helper(): pass\n' > "$P/tools/helpers.py"
want "a new module under py/ that is no test file (a helper a test may import): every pytest test" \
    "$(selc)" "$ALLPY"
rm -f "$P/tools/helpers.py"
printf 'more prose\n' >> "$P/README.md"
want "prose under py/ (README.md): nothing" "$(selc)" ""
want "...and the legacy form names the bash test a framework edit reaches" \
    "$(printf '# e\n' >> "$P/pytest.ini"; sel; git -C "$R" checkout -q -- test/integration/py/pytest.ini)" "test test-py.sh"
git -C "$R" checkout -q -- test/integration/py/README.md
git -C "$R" rm -q test/integration/py/conftest.py
want "a DELETED path under py/: every pytest test and test-py -- not every test" "$(selc)" "$ALLPY"
git -C "$R" reset -q --hard

printf '# edited\n' >> "$P/tools/test_t.py"
want "a test file edit: its file, as the bundle (a test FILE is no framework: not test-py)" "$(selc -v)" "pytest.tools/test_t.py
  because input: test/integration/py/tools/test_t.py"
git -C "$R" checkout -q -- test/integration/py/tools/test_t.py
printf '# edited\n' >> "$P/harness/test_h.py"
want "the framework's own file edited: just it" "$(selc)" "pytest.harness/test_h.py"
git -C "$R" checkout -q -- test/integration/py/harness/test_h.py

printf 'grep-2' > "$T/tools/grep.efi"
want "one tool's image changed: just the node whose record names it (and the bash opaque/unknown)" \
    "$(selc -v)" \
"integration.test-opaque
  because opaque: images changed
integration.test-unknown
  because unknown (no observed run of this script): images changed
pytest.tools/test_t.py::test_a[grep]
  because image: tools/grep.efi"
mv "$O/pytest/pytest.tools.test_t.py::test_b@X64.txt" "$TMP/test_b.rec"
want "a node with NO record is unknown (?): selected by any image change" \
    "$(selc -v | grep -A1 '^pytest')" \
"pytest.tools/test_t.py::test_a[grep]
  because image: tools/grep.efi
pytest.tools/test_t.py::test_b
  because unknown (no current observed run of this node): images changed"
printf '# script %s\n' "$(printf stale | sha256sum | cut -d' ' -f1)" > "$O/pytest/pytest.tools.test_t.py::test_b@X64.txt"
want "a node whose record is for another version of its file is unknown too" \
    "$(selc | grep '^pytest')" \
"pytest.tools/test_t.py::test_a[grep]
pytest.tools/test_t.py::test_b"
mv "$TMP/test_b.rec" "$O/pytest/pytest.tools.test_t.py::test_b@X64.txt"
printf 'grep-1' > "$T/tools/grep.efi"
want "control: the records back, the images back: nothing" "$(selc)" ""

printf 'agent-2' > "$T/tools/agent.efi"
want "the agent changed: every guest node, so all of the file's nodes -- collapsed to the bundle" \
    "$(selc -v | grep -A1 '^pytest')" \
"pytest.tools/test_t.py
  because every node selected (first: image: tools/agent.efi)"
printf 'agent-1' > "$T/tools/agent.efi"

printf 'echo qemu2\n' > "$R/scripts/run-qemu.sh"
want "a bash-harness edit: everything, the pytest tests included, by CTest name" "$(selc)" \
"integration.test-data
integration.test-fixture
integration.test-net
integration.test-nsh
integration.test-opaque
integration.test-py
integration.test-sdk
integration.test-unknown
integration.test-wrap
pytest.harness/test_h.py
pytest.tools/test_t.py
unit.AxlTestData
unit.AxlTestNet"
git -C "$R" checkout -q scripts/run-qemu.sh

printf 'net-2' > "$T/AxlTestNet.efi"
want "--format=ctest: the unit as unit.<App>, a bash test as integration.<name>" "$(selc)" \
"integration.test-net
integration.test-opaque
integration.test-unknown
unit.AxlTestNet"
printf 'net-1' > "$T/AxlTestNet.efi"

echo "=== superset: through the listing, the bash selection is the old one ==="
# The old universe was the glob (test-images.py); the new is the listing.
# Each synthetic change: the legacy lines, as CTest names, must be exactly the
# --format=ctest output's unit/integration lines.
as_ctest() { sed -e 's/^unit /unit./' -e 's/^test \(.*\)\.sh$/integration.\1/' | LC_ALL=C sort; }
same() {   # same LABEL -- after the change is made
    want "superset ($1): the bash selection through the listing is the legacy one" \
        "$(selc | grep -E '^(unit|integration)\.')" "$(sel | as_ctest)"
}
printf 'net-2' > "$T/AxlTestNet.efi"; same "an image"; printf 'net-1' > "$T/AxlTestNet.efi"
printf '# edited\n' >> "$I/test-data.sh"; same "a script another runs"; git -C "$R" checkout -q -- test/integration/test-data.sh
printf '{a: 3}\n' > "$R/test/fixtures/x.json5"; same "a literal input"; git -C "$R" checkout -q -- test/fixtures/x.json5
printf 'echo q\n' > "$R/scripts/run-qemu.sh"; same "a harness file"; git -C "$R" checkout -q -- scripts/run-qemu.sh
printf '# c\n' >> "$R/cmake/X.cmake"; same "the build system"; git -C "$R" checkout -q -- cmake/X.cmake
mkdir -p "$R/include"; printf '#pragma once\n' > "$R/include/y.h"; same "the SDK interface"; rm -rf "$R/include"
printf 'd3\n' > "$R/test/data/units.json5"; same "the unit runner's data"; git -C "$R" checkout -q -- test/data/units.json5
# The real trees: the listing's bash tests are exactly the old glob's, by arch.
for a in x64 aa64; do
    td="$PROJECT_DIR/build/$a-debug"
    ct=$(sed -n 's/^CMAKE_CTEST_COMMAND:INTERNAL=//p' "$td/CMakeCache.txt" 2>/dev/null)
    if [[ -z "$ct" ]]; then test_host_fail "superset ($a): $td is not configured -- configure it"; continue; fi
    new=$("$ct" --test-dir "$td" -N --show-only=json-v1 2>/dev/null \
          | jq -r '.tests[].name | select(startswith("integration.test-")) | ltrimstr("integration.")' | LC_ALL=C sort)
    old=$(for f in "$PROJECT_DIR"/test/integration/test-*.sh; do
              n=${f##*/}; [[ "$n" == *-selftest.sh || "$n" == test-axl.sh ]] && continue
              arch=$(sed -n 's/^# *test-meta:.*[[:space:]]arch=\([^[:space:]]*\).*/\1/p' "$f" | head -1)
              case "$a:${arch:-both}" in x64:both|x64:x64|x64:none|aa64:both|aa64:aa64) echo "${n%.sh}" ;; esac
          done | LC_ALL=C sort)
    want "superset ($a): the tree's listed bash tests are the old glob's ($(wc -l <<< "$old") tests)" "$new" "$old"
done

echo "=== the listing: what it names must be there, and must be readable ==="
listing "$TMP/ghost.json" "integration.test-ghost|integration"
out=$(sel --listing "$TMP/ghost.json"); rc=$?
want "a listed bash test with no script here is exit 2, named" "$out rc=$rc" \
    "affected-tests: the listing names integration.test-ghost, but $I/test-ghost.sh is not there rc=2"
listing "$TMP/bfailed.json" "integration.prep|prep" "integration.discovery-failed|integration"
for f in legacy ctest; do
    out=$(sel --format=$f --listing "$TMP/bfailed.json"); rc=$?
    want "a registration whose bash discovery failed cannot be judged ($f): exit 2, never 'nothing reached'" \
        "$out rc=$rc" \
        "affected-tests: the tree's bash test registration failed (integration.discovery-failed is registered) -- run that test to see why rc=2"
done
listing "$TMP/failed.json" "${BASH_TESTS[@]}" "pytest.discovery-failed|integration,pytest"
out=$(selc --listing "$TMP/failed.json"); rc=$?
want "a registration whose pytest discovery failed cannot be judged: exit 2" "$out rc=$rc" \
    "affected-tests: the tree's pytest registration failed (pytest.discovery-failed is registered) -- run that test to see why rc=2"
printf 'not json' > "$TMP/bad.json"
out=$(sel --listing "$TMP/bad.json"); rc=$?
want "a listing that is not JSON is exit 2" "$(grep -c '^affected-tests: the listing' <<< "$out") rc=$rc" "1 rc=2"


E="$TMP/empty"; mkdir -p "$E/scripts" "$E/test/pool" "$E/test/integration/lib"
git -C "$E" init -q && git -C "$E" -c user.email=t@t -c user.name=t commit -q --allow-empty -m e
printf '# test-meta: arch=x64 needs= est=1 local-only=0\n' > "$E/test/integration/test-e.sh"
ebase=$(git -C "$E" rev-parse HEAD)
cp "$T/.image-manifests/$btree.txt" "$T/.image-manifests/$(git -C "$E" rev-parse 'HEAD^{tree}').txt"
listing "$TMP/e-listing.json" "integration.test-e|integration"
out=$(python3 "$AT" --no-build --tree "$T" --root "$E" --observed "$O" --listing "$TMP/e-listing.json" \
      --arch X64 --base "$ebase" 2>&1); rc=$?
want "a root whose cache reader names no harness file is exit 2 -- the guard can fire" \
    "$(grep -c 'named no harness file' <<< "$out") rc=$rc" "1 rc=2"

# The default base is HEAD: what is not committed yet.
out=$(AXL_AFFECTED_BUILD="$BUILDSTUB" python3 "$AT" --tree "$T" --root "$R" --observed "$O" --listing "$L" --arch X64 2>&1); rc=$?
want "no --base: HEAD is the base (nothing uncommitted here: nothing selected)" "$out rc=$rc" " rc=0"

rm "$T/.image-manifests/$btree.txt"
out=$(sel); rc=$?
want "no base manifest: exit 3, named -- never an empty selection" "$out rc=$rc" \
    "affected-tests: no image manifest for $base's content ($btree) -- build that content once to record it rc=3"

test_host_summary "affected-tests"
