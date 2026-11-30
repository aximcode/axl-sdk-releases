# Inventory: which-gates.sh / affected-tests.py / ctest-report.py (for the `select` + `report` port)

Repo: /home/mgosha/projects/aximcode/axl-sdk, read at 49de8cd9 + dirty tree (2026-11-30).
Nothing modified. Commands run: `which-gates.sh --porcelain --files <p>` / `--files <p>` (a few paths),
and `_tc_harness_files` (a `find`). No affected-tests.py run, no build, no ctest run.
Side effect to know about: the which-gates calls whose paths had a covering test ran
`ctest -N --show-only=json-v1` on build/x64-debug and build/aa64-debug with `AXL_IT_POOL=off`
(which-gates.sh:401-402). A listing runs the tree's include script, and that script rewrites
`<tree>/axl-resource-spec.json` atomically (cmake/AxlIntegrationTests.cmake.in:115-140). Every
ctest load does this.

Section numbers follow the task: 1 which-gates, 2 affected-tests, 3 ctest-report, 4 shared concepts,
5 pins, 6 gaps and bugs. Section 6 is separate from the behaviour inventory and is labelled as such.

---------------------------------------------------------------------------------------------------

## 1. scripts/which-gates.sh (711 lines, bash, `set -uo pipefail`, line 68)

### 1.1 What it sources and calls
| dependency | where | used for |
|---|---|---|
| `test/integration/lib/discover.sh` | sourced :347 | `test_meta_field` (:349), `size_gate_routes` (:352), `discover_is_test_name` (:602, :679), `discover_drop_explanation` (:646) |
| `scripts/axl-cmake-pin.sh` | sourced :478, only when `_ct_reach` | `axl_use_pinned_cmake` puts the pinned ctest first on PATH |
| `ctest` (pinned, from PATH) + `jq` | :401-410 | per-tree listing `ctest --test-dir build/<x64|aa64>-debug -N --show-only=json-v1 --output-junit <mktemp>` |
| `scripts/symbol-estimate.py` | :578, prose mode only, only when `affected_src` is non-empty | pre-build estimate, `--tree build/x64-debug` ONLY (X64 default) |
| `cmake/AxlIntegrationTests.cmake.in` | :197-202 (awk) | text of every `_axl_gate(...)` call (GATE_CALLS) |
| `git` | :119, :131-134, :691-695 | the change set; the removed-string diff |
| `grep -rlF` over `test/` | :293-295, :316-318 | covering-test lookup |

`cd "$(dirname "$0")/.." || exit 1` (:70): it always runs at the repo root of ITS OWN checkout.

### 1.2 Inputs and modes
| invocation | change set (FILES) | source |
|---|---|---|
| no positional | `git diff --name-only HEAD; git diff --cached --name-only; git ls-files --others --exclude-standard` | :131-132 |
| `<base>` | `git diff --name-only <base>; git ls-files --others --exclude-standard` | :133 |
| `<base> <head>` (more are ignored) | `git diff --name-only <base> <head>` (no untracked) | :134 |
| `--files P...` | exactly those paths; takes every following arg not starting `--` | :84-85, :108 |
| `--porcelain` | rendering switch, combinable with any of the above | :77 |
| `-h`/`--help` | prints the header comment (lines 2-67, `# ` stripped), exit 0 | :86-87 |

- Every positional ref is checked with `git rev-parse --verify --quiet "$_r^{commit}"` BEFORE any diff (:118-126).
- When `--files` names paths, positional refs are IGNORED silently (EXPLICIT wins, :104).
- Diff mode uses git's default rename detection and no `-z` (contrast affected-tests, §2.3).
- Normalisation (:140-148): strips a `$PWD/` prefix and leading `./`, then `sort -u`, drops empty lines.
- Missing paths (`--files` only, :103-107): `[[ -e "$f" ]]`. They are reported AND still classified.

### 1.3 Classification (rules table). Every arm is `;;&`, so a file can land in several buckets.
| path pattern (case arm) | sets | line |
|---|---|---|
| `docs/sphinx/*` | want_docs | :209 |
| `include/axl/*.h`, `include/axl/*.hpp` | want_docs | :210 |
| `*.md` | changed_md | :211 |
| `src/*`, `include/*`, `test/unit/*`, `tools/*`, `sdk/examples/*` | want_code, want_full_verify, changed_c | :212-213 |
| `src/*`, `include/*`, `test/unit/*`, `tools/*` | appended to `affected_src` (estimate input) | :214 |
| `scripts/*.py` | want_lint_make | :215 |
| `scripts/axl`, `scripts/axl-cc`, `scripts/axl-c++`, `scripts/install.sh`, `scripts/install-toolchain.sh`, `scripts/axl-prune.sh`, `packaging/install.sh`, `scripts/*.sh` | changed_shell | :216-218 |
| `scripts/build-docs.sh` | want_docs | :226 |
| `src/loop/*`, `src/backend/native/axl-backend-native-event.c`, `src/backend/native/axl-backend-native.c`, `src/backend/axl-backend.h`, `include/uefi/axl-uefi-extra.h`, `src/util/axl-time.c`, `test/unit/axl-test-loop.c`, `test/unit/axl-test.h` | want_qloop | :227-231 |
| `scripts/lint.sh`, `scripts/check-clang-warnings.py`, `.clang-tidy` | want_lint_make | :232-233 |
| `CMakeLists.txt`, `*/CMakeLists.txt`, `CMakePresets.json`, `cmake/*`, EXCEPT `sdk/examples/*` and `deps/*/*` | want_lint_make | :238-243 |
| `.github/workflows/*` | note_ci | :244 |
| `VERSION`, `CHANGELOG.md` | note_release | :245 |
| `cmake/AxlIntegrationTests.cmake.in`, `scripts/compile-like.py`, the CMake set above (same exceptions) | want_gates | :250-255 |
| any path where GATE_CALLS contains the literal `/<path>"` | want_gates | :263-265 |
| `*.md` that appears (`grep -rqF`) anywhere under `docs/sphinx/` | want_docs | :279-281 |

Paths that match NO arm, so they route no job (checked by running it, see §6):
`test/integration/*.c|*.cpp|*.h|*.nsh|*.py`, `test/integration/lib/*` (except discover.sh, which a gate runs),
`test/integration/test-*.sh`, `test/integration/common-test.sh`, `test/pool/*`, `test/integration/py/*`,
`scripts/*.sh` (unless a gate runs it), `.github/workflows/*` (a note only), `test/fuzz/*` (except its CMakeLists.txt).

### 1.4 Job routing (one decision, rendered twice: :495-520)
`ALL_JOBS=x64,aa64,lint,gates,imggates,qloop,docs` (:499). Checked in this order (first match wins):
| condition | `jobs=` |
|---|---|
| want_code && want_docs | all seven |
| want_code | `x64,aa64,lint,gates,imggates` plus `,qloop` if want_qloop |
| want_full_verify | all seven (unreachable: want_full_verify is only ever set together with want_code, :213) |
| want_lint_make && want_docs | all seven |
| want_gates && want_docs | all seven |
| want_lint_make && want_gates | `lint,gates,imggates` |
| want_lint_make | `lint,gates` |
| want_gates | `gates,imggates` |
| want_docs | `docs` |
| otherwise | empty |

Observed answers (run this session): `test/integration/volume-map-test.c`, `test/integration/test-volume-map-qemu.sh`,
`test/integration/lib/run-one.sh`, `test/integration/common-test.sh`, `test/pool/classes.toml`, `scripts/run-qemu.sh`,
`scripts/axl-common.sh`, `test/integration/py/axltest/plugin.py` and `.github/workflows/ci.yml` all give `jobs=`.
`test/unit/axl-test-mem.c` gives `jobs=x64,aa64,lint,gates,imggates`. `test/fuzz/CMakeLists.txt` gives `jobs=lint,gates,imggates`.
`scripts/check-test-est.py` gives `jobs=lint,gates` (the `scripts/*.py` arm, because foreach-registered gates spell
their script as `${_script}`, cmake/AxlIntegrationTests.cmake.in:746).

### 1.5 Covering-test lookup (:283-329)
1. `hits = grep -rlF -- "$f" test/ | grep '\.sh$'`. The full path, in .sh files only.
2. If that finds nothing and the basename is 8 characters or longer: `grep -rlwF -- "$b" test/ | grep '\.sh$'`.
3. For `*.md`, keep a hit only when the file has a non-comment line (`^[[:space:]]*#` excluded) naming the path or
   basename. It counts with `grep -c` (the comment at :309-315 explains the pipefail trap).
4. More than 12 hits gives `vague="$f ($n)"`; otherwise the hits are appended to `covering`.
5. SIZE GATES (:345-357): every `test/integration/test-*.sh` with a line matching `^# test-meta:.*[[:space:]]size-gate=`
   whose header `size-gate` is non-empty. For each changed path where `size_gate_routes` passes
   (discover.sh:289-291: string-prefix match against `size-gate-paths=` and not matching a `size-gate-exclude=` glob),
   the test is added to `covering` and `"<test> <- <file>"` is added to `sized`.
6. `covering` is `sort -u`. It deliberately includes lib/ helpers, `*-selftest.sh` and fixtures (:62-67).

### 1.6 CTest names (`_ct_arch`, :383-493)
- It asks only when `_ct_reach`: `covering` is non-empty, OR some path matches
  `^(tools/|src/|include/axl/|deps/|test/integration/py/|cmake/|(.*/)?CMakeLists\.txt$)` (:386-388).
  The same regex appears three times (:388, :421, :453).
- Tree: `build/x64-debug` for X64, `build/aa64-debug` otherwise (:393). Release trees are never used.
- Environment for the listing: `env -u AXL_IT_DIR -u AXL_PYTEST_DIR -u RUN_PROJECT_DIR AXL_IT_POOL=off`, plus its
  own temporary JUnit file (:401-403).
- UNLISTED reasons, verbatim:
  - `<ARCH> (<tree> is not configured)` (:395)
  - `<ARCH> (mktemp failed)` (:397)
  - `<ARCH> (ctest -N on <tree> failed, exit <rc>)` (:405)
  - `<ARCH> (the listing of <tree> could not be read)` (:409, when jq fails)
  - `<ARCH> (its pytest registration failed: pytest.discovery-failed)` (:422, only if a path can reach pytest)
  - `X64 (no pinned ctest: <last stderr line>)` and the same for `AARCH64` (:485)
- Bash: for each covering file named `test-*.sh` (basename only, directory not checked) whose
  `integration.<stem>` is listed, pick `integration.<stem>` (:413-417).
- Pytest rules (labels wrapped as `,<labels>,`):
  | path | picks | line |
  |---|---|---|
  | `cmake/*`, `CMakeLists.txt`, `*/CMakeLists.txt` | all=1: every `pytest.*` labelled `pytest` | :426, :456-459 |
  | `test/integration/py/*.md` | nothing | :427 |
  | `test/integration/py/<rel>` registered as `pytest.<rel>` | that bundle | :428-431 |
  | other `test/integration/py/*` | all=1 | :432 |
  | `tools/agent*` | every node with labels `case` and `guest:*` | :434-437 |
  | `tools/<t>[/...]` (`t` loses its `.c` suffix) | every `case` node labelled `tool:<t>` | :438-442 |
  | `src/<m>/*`, `include/axl/*`, `deps/*` | every `case` node labelled `tool:*`, plus `module:<m>` for src | :443-448 |
  | `pytest.unavailable` listed and a path matching the reach regex | `pytest.unavailable` | :453-455 |
- Bundle collapse (:462-473): a name labelled `bundle` all of whose `<bundle>::` nodes were picked replaces them.

### 1.7 Porcelain output (exact, in this order; exits 0, :522-536)
```
missing=<path>                   (one per missing path; printed BEFORE jobs=, :150-152)
jobs=<csv>                       (always present; just "jobs=" when FILES is empty, :164-166)
cover=<path>                     (sorted covering, incl. helpers/selftests/size gates)
vague=<path> (<n>)
ctest=X64:<name>                 (sorted)
ctest=AARCH64:<name>             (sorted)
unlisted=<ARCH> (<why>)
```
Consumers: `verify.sh --affected` reads only `^jobs=` (scripts/verify.sh:289-293). `run-integration.sh --for`
reads `missing=`, `cover=`, `vague=`, `unlisted=$ARCH `, `ctest=$ARCH:` (test/integration/run-integration.sh:434-467).
The self-test also allows `note=` (test-gate-scoping-selftest.sh:994), but nothing emits it.

### 1.8 Prose output (sections, in order)
1. `which-gates: WARNING — not in the worktree (typo?):` + the paths indented 4 (:157-161).
2. Empty change: `which-gates: no changes — nothing to gate.` exit 0 (:168-169).
3. `which-gates — <n> file(s) changed`, a blank line, each path indented 4, a blank line, then `RUN:` (:539-543).
4. Always first: `    ./scripts/verify.sh --affected    # THE ONE COMMAND: the units, integration` + 2 continuation lines (:546-548).
5. One verify line, chosen by the same conditions as §1.4 (:550-566). Variants:
   `    ./scripts/verify.sh            # code AND a doc input ...`; `    ./scripts/verify.sh --only=$JOBS_CSV` +
   3 lines `# every job but docs: ...`; `    ./scripts/verify.sh            # every job`;
   `    ./scripts/verify.sh            # gates AND prose both reachable`;
   `    ./scripts/verify.sh --only=$JOBS_CSV`; `    ./scripts/verify.sh --only=$JOBS_CSV   # ~57s vs 111s for the full run`.
6. If affected_src: `    # (verify.sh --affected judges this change by image bytes against HEAD,` and `    # after building both trees)`,
   then one of `    # estimate (no build): <out>` (rc 0) / `    # estimate unavailable: <out minus "unavailable: ">` (rc 3) /
   `    # estimate FAILED (scripts/symbol-estimate.py exit N):` + every line as `    #   ...` (:572-588).
   The text says "against HEAD" even when a base was given.
7. Runnable covering tests (`discover_is_test_name` and the file exists): a 6-line `# covering tests ...` header, then
   `    ./<path>` (:610-618).
8. `    # SIZE GATE -- ...` 3 header lines + `    #   <test> <- <file>` (:620-625).
9. Pytest: `    # PYTEST tests this reaches ...` 2 lines, then
   `    ./test/integration/run-integration.sh --only='<csv>'` and
   `    ./test/integration/run-integration.sh --arch AARCH64 --only='<csv>'` (:630-637).
10. `    # CANNOT NAME the CTest tests on a tree that did not list -- not 'none':` + `    #   <unlisted>` (:638-641).
11. Not runnable: 2 header lines, `discover_drop_explanation` prefixed `    #   `, then `    #   ./<path>` (:643-648).
12. Vague: 3 header lines `# CANNOT ATTRIBUTE ...` + `    #   <path> (<n>)` (:650-655).
13. Nothing at all: either the `.md` text `    (nothing — no docs/sphinx/*.rst includes this file, ...` (6 lines) or
    `    (nothing matched — say so rather than running everything by reflex,` + 1 line (:657-669).
14. `DO NOT:` + `    ./scripts/build-docs.sh       # runs INSIDE verify.sh (the docs job) — Sphinx twice`. Unless want_full_verify:
    `    ./test/integration/run-integration.sh   # full suite: $_n tests. Only when ...`, where `_n` counts
    `discover_is_test_name` over `test/integration/test-*.sh` (:671-681). It counts names only; arch and local-only are
    ignored. This session it printed 398.
15. Removed-strings check (:690-705), only when there are NO explicit paths and changed_shell or changed_c is set. It reads
    the same diff (`git diff HEAD; git diff --cached` | `<base>` | `<base> <head>`), keeps `^-` lines that are not `^---`,
    extracts `"[A-Za-z][A-Za-z0-9 :._/+-]{6,}"` matches, `sort -u | head -8`. Prints
    `CHECK — your diff REMOVES these strings. Output text is an interface:` + 2 lines + the strings + `    grep -rn <string> test/ scripts/ .github/`.
    It is NOT in porcelain, so verify never sees it.
16. Footer: `Pre-push: ./scripts/verify.sh --affected=@{upstream}   (everything not pushed)`;
    note_release adds `Release cut: add --no-cache. See docs/RELEASING.md.`;
    note_ci adds `NOTE: you changed a workflow — it only runs on push/tag, so a local gate cannot see it.` (:707-710).

### 1.9 Exit codes and refusals (verbatim, all on stderr)
| exit | text | line |
|---|---|---|
| 2 | `which-gates: unknown option $1` | :88 |
| 2 | `which-gates: --files was given no paths. Reading the git diff instead would answer a different question than the one asked.` | :94-96 |
| 2 | `which-gates: cannot resolve '$_r' in this repository.` / `  A shallow clone (actions/checkout defaults to fetch-depth: 1) has no history to diff against.` / `  Name paths instead: which-gates.sh --files <paths>` | :120-124 |
| 1 | `cd` to the repo root failed | :70 |
| 0 | everything else, including missing paths, unlisted trees, an estimate failure, and an empty or unreadable gate registration (`which-gates: WARNING: no _axl_gate call read from cmake/AxlIntegrationTests.cmake.in -- a gate's own files route to nothing`, stderr, :203-204) | |

Failures that read as "no change": in mode 0/1/2 a `git diff` that fails after the ref check (no HEAD in a fresh repo,
a corrupt index) gives empty FILES and `no changes — nothing to gate.` with exit 0.

---------------------------------------------------------------------------------------------------

## 2. scripts/affected-tests.py (533 lines)

### 2.1 Dependencies
| dependency | how | used for |
|---|---|---|
| `scripts/image-manifest.py` | `load("image-manifest")` via importlib (:118-124, :295) | `snapshot`, `parse`, `changed`, `ManifestError` |
| `scripts/test-images.py` | `load("test-images")` (:296) | `map_tests`, `read_registry`, `strip_comments`, `MapError` |
| `scripts/axl_test_inputs.py` | plain `from axl_test_inputs import ...` inside test-images.py:47 | staging-site resolver. It works only because `scripts/` is `sys.path[0]` when affected-tests.py is the main script |
| `test/integration/lib/test-cache.sh` | `bash -c` script sourcing it (:202-216) | `_tc_harness_files`, `_tc_named_tests`, `_tc_literal_inputs` |
| `test/integration/lib/build-products.sh` | run by test-images.py:202 when a test's meta contains `builds=` | builds= products (which reads the header with discover.sh's `test_meta_field`, build-products.sh:236-242) |
| `scripts/axl-build.sh ARCH=.. BUILD=.. all` | `build_tree` (:161-193); `AXL_AFFECTED_BUILD` overrides it | building the tree before judging |
| the tree's ctest | `CMAKE_CTEST_COMMAND:INTERNAL=` read from `<tree>/CMakeCache.txt` (:230-240) | the listing |
| imported BY | `scripts/symbol-estimate.py:180` (`sel.runs_on`), `test/integration/py/harness/test_axltest.py:1518-1527` (calls `select_pytest(root, set(), "X64", store, listed, {...}, set(), set(), "")` positionally) | |

### 2.2 CLI (:498-529)
| flag | default | notes |
|---|---|---|
| `--tree PATH` | required | resolved |
| `--arch {X64,AARCH64}` | required | |
| `--base REF` | `HEAD` | |
| `--root PATH` | `HERE.parent` | |
| `--observed PATH` | `<root>/test/integration/.test-observed` | there is NO `AXL_TEST_OBSERVED` env fallback, unlike plugin.py:314/:1181 |
| `-v/--verbose` | off | adds `  because <why>` under each line |
| `--no-build` | off | skips `build_tree` |
| `--listing FILE` | ask ctest | a saved `ctest -N --show-only=json-v1` |
| `--format {legacy,ctest}` | `legacy` | |

### 2.3 Order of operations (`select`, :292-391)
1. `git rev-parse --verify <base>^{commit}`, then `<base>^{tree}` (:300-306). A bad base fails here, before any build.
2. `build_tree(tree)` unless `--no-build` (:307-308). The tree name must match `^(x64|aa64)-(debug|release)$` (:158). Without
   `AXL_AFFECTED_BUILD`, the tree must resolve to `HERE.parent/build/<name>` (:179-182).
3. Base manifest `<tree>/.image-manifests/<base^{tree}>.txt` must exist, otherwise exit 3 (:309-312).
4. `now = im.snapshot(tree)` (sha256 of every path in `<tree>/axl-images.txt`). `changed_imgs = im.changed(parse(base), now)`,
   which covers modified, added and removed images (:313-317).
5. `changed_paths` (:137-155), each git call with `--name-only --no-renames -z`:
   - paths = `git diff <base>` ∪ `git ls-files --others --exclude-standard`
   - deleted = `git diff --diff-filter=D <base>`
   - added = `git diff --diff-filter=A <base>` ∪ untracked
6. Listing (`read_listing`, :243-282): it strips `AXL_IT_DIR` and `AXL_PYTEST_DIR`, and does NOT set `AXL_IT_POOL=off`.
   Returns `{name: [labels]}`.
7. If `integration.discovery-failed` is listed, exit 2 (:321-325).
8. Bash universe: every listed `integration.test-*`, mapped to `<stem>.sh`. The script must exist, else exit 2 (:327-333).
9. `ti.map_tests(root, tree, arch, tests, store)`: test -> set of `{image paths, "*", "?", "@sdk", "-"}`.
10. `cache_readers(root, [*tests, "test-axl.sh"])` -> (harness set, per-test named files) (:338).
11. units = every `AxlTest<word>.efi` in the snapshot (`UNIT_RE`, :63), sorted. With `--format=ctest` only those whose
    `unit.<App>` is listed (:339-342).

### 2.4 Harness classification: what selects EVERYTHING (:347-358)
`touched_harness` = sorted union of:
| set | rule | source |
|---|---|---|
| A | `paths ∩ _tc_harness_files` | test-cache.sh:100-114: `find scripts test/pool test/integration/lib -type f ! -name '.*' ! -path '*/__pycache__/*'`; `find test/integration -maxdepth 1 -type f ! -name '.*' ! -name 'test-*.sh'`; `find test/integration/data test/integration/fixtures -type f ! -name '.*' ! -path '*/__pycache__/*'` (only those that exist). Read from the FILESYSTEM, so untracked and ignored files are in it too |
| B | a DELETED path starting `scripts/` or `test/` but not `test/integration/py/` | :92, :348-349 |
| C | a path starting `cmake/`, or any path whose basename is `CMakeLists.txt` or `CMakePresets.json` | :88-89, :350-351 |

Effect: every unit (legacy `unit X`; ctest `unit.<App>` plus `unit-mp.<App>` where listed), every bash test, and (ctest
format) every pytest bundle, plus `pytest.unavailable` if listed. All carry the reason `harness: <first sorted path>`.

The set measured this session is 866 files: 140 under `scripts/`, 9 `test/pool/`, 80 `test/integration/lib/`,
372 `test/integration/fixtures/`, and 265 at the top of `test/integration/`. Those 265 include 124 C/C++/header fixture
sources (`*.c|*.cpp|*.h`), 114 `test-*.nsh`, `CMakeLists.txt`, `common-test.sh`, `run-integration.sh`, the `*.py` helper
servers, `installer-help.expected`, `release-fixture.sh` and `profile-run.sh`.

Why (stated): the selector reuses "exactly the cache's harness rule" (affected-tests.py:20-21; design
AXL-Test-Selection-Design.md §4.4, l.193-196). The cache rule keys "what a test can run without recording it as an input",
by GLOB, because a hand-kept list missed files (test-cache.sh:85-99). Design §4.4 l.222-223 acknowledges that a top-level
`.nsh` "in practice selects everything until phase 4". No doc mentions the fixture `.c`/`.cpp`/`.h` case.

### 2.5 Per-test rules (when no harness path changed, :359-391)
Units: if `test/integration/test-axl.sh` or any file it names (`names["test-axl.sh"]`) is in paths, every unit is selected
with `unit runner: <first>`. Otherwise a unit is selected when `<App>.efi` is in changed_imgs: `image: <App>.efi`.

`sdk_change` (:366-368) = paths starting with `include/`, `sdk/`, `packaging/`, `src/cxxrt/`, `share/` or `third_party/`;
paths in {`src/data/axl-str-compat.c`, `src/mem/axl-intrinsics.c`, `README.md`, `LICENSE`, `NOTICE`, `CHANGELOG.md`,
`THIRD_PARTY.md`}; `deps/*` paths not ending in a SOURCE_SUFFIX (`.c .h .cpp .cc .hpp .S .s .inc`); and any added or
deleted path under `src/`, `tools/` or `deps/`.

Each bash test takes the FIRST matching reason:
| order | condition | `because` text |
|---|---|---|
| 1 | `vals ∩ changed_imgs` | `image: <first>` |
| 2 | `{test/integration/<t>, test/integration/<stem>.nsh} ∪ names[t]` ∩ paths | `input: <first>` |
| 3 | changed_imgs non-empty and `*` in vals | `opaque: images changed` |
| 4 | changed_imgs non-empty and `?` in vals | `unknown (no observed run of this script): images changed` |
| 5 | `@sdk` in vals and sdk_change | `sdk: <first>` |
| 6 | the pytest framework changed and the comment-stripped script matches `test/integration/py(?![\w.-])` | `pytest framework (it reads test/integration/py): <first>` |

`names[t]` = `_tc_named_tests` (every `test-[A-Za-z0-9_-]+\.(sh|nsh)` the script names, transitively, that exists,
test-cache.sh:123-140) ∪ `_tc_literal_inputs` (every `$PROJECT_DIR/...` or `${PROJECT_DIR}/...` literal that is an existing
file outside build/out/stage, test-cache.sh:159-180).

The map values (`test-images.py` map_tests, :242-327) are the union of: builds= products in the registry; registry images
whose basename appears as a whole word in the comment-stripped script or its `.nsh`; `tools/agent.efi` when the meta has
`guest=<not none>` or `leases=`; the observed record `<store>/<test>@<ARCH>.txt`; cache-recorded inputs from
`test/integration/.test-cache/<test>@<ARCH>*.inputs`; images named by sourced libs (top level always, function bodies when
the test names the function); and resolved staging sites. An unresolvable site that could name an image makes the whole
set `{"*"}`. `?` is added when the observed record is missing or stale AND the meta has an `arch=` that is not `none`.
`@sdk` is added when the script or a sourced lib matches SDK_RE. An empty set becomes `{"-"}`.

### 2.6 Pytest (`--format=ctest` only, :394-476)
- If `pytest.discovery-failed` is listed, exit 2 (:435-437).
- py_tests = names starting `pytest.` with label `pytest`, excluding `pytest.unavailable`. files = their `<file>` part.
- framework = changed or deleted paths under `test/integration/py/` that are not a registered test file and not `*.md` (:421-426).
- reason_all = the bash harness reason, else `pytest framework: <first>`.
- `pytest.unavailable` is listed and (reason_all or a test file changed): `pytest.unavailable` with reason_all or `a pytest test file changed`.
- Per file: reason_all, or its own file changed, gives the bundle `pytest.<f>` (only if the bundle is listed) with reason_all
  or `input: <own>`. Otherwise, only if the file has nodes and some image changed, each node's record
  `<store>/pytest/<name with / as .>@<ARCH>.txt` is read. It counts only if line 1 is `# script <sha256 of the file>`;
  otherwise the node is `?`. Guest nodes (any `guest:*` label) also depend on `tools/agent.efi` if it is in the registry.
  Hit gives `image: <img>`; `?` gives `unknown (no current observed run of this node): images changed`.
- If every node is picked and the bundle is listed: `(bundle, "every node selected (first: <reason>)")`.

### 2.7 Output formats
- `legacy` (default; design says "no reader left", AXL-Test-Selection-Design.md l.245-247): `unit <App>` lines, then
  `test <script>.sh` lines, in selection order. Units are emitted first and the tests list is sorted, so the result is
  effectively sorted. Bash tests only; no pytest.
- `ctest`: `unit.<App>`, `unit-mp.<App>` (when listed), `integration.<stem>`, `pytest.*`, all `sorted()` together (:479-495).
- `-v`: `  because <why>` after every line.
- Errors go to stderr as `affected-tests: <msg>`.

### 2.8 Exit codes
| exit | meaning | messages (verbatim templates) |
|---|---|---|
| 0 | judged; empty output = nothing reached | |
| 3 | no base manifest | `no image manifest for {base_ref}'s content ({base_tree}) -- build that content once to record it` (:311) |
| 2 | could not judge | `{what}: cannot run {argv0}: {strerror}`; `{what}: {stderr or 'exit N'}` (git); `{tree}: not a build/<x64\|aa64>-<debug\|release> tree -- cannot build it (pass --no-build to judge it as it is)`; `{tree} is not {own} -- scripts/axl-build.sh would build that one, not this (pass --no-build to judge it as it is)`; `building {tree}: cannot run {cmd}: ...`; `building {tree} failed ({goal}) -- nothing judged[: tail1 \| tail2 \| tail3]`; `lib/test-cache.sh named no harness file -- it cannot have looked`; `the listing {listing}: cannot read: ...`; `{tree} is not configured (its CMakeCache.txt names no ctest) -- build it once`; `the listing: cannot run {ctest}: ...`; ``the listing (`ctest -N --show-only=json-v1` on {tree}) failed (exit N): <last 300 chars>``; `the listing ({where}) is not ctest's json-v1: {e}`; `the tree's bash test registration failed (integration.discovery-failed is registered) -- run that test to see why`; `the listing names {n}, but {path} is not there`; `the tree's pytest registration failed (pytest.discovery-failed is registered) -- run that test to see why`; `{rec}: cannot read: ...`; `{script}: cannot read: ...`; plus ManifestError (`{reg}: cannot read: ...`, `{rel}: in axl-images.txt but not built`, `{path}:{n}: not a manifest line: ...`) and MapError (`{reg}: cannot read`, `{t}: no such test under {it}`, `build-products.sh could not answer (exit N): ...`, `{rec}: cannot read`) texts; argparse usage errors |
| 1 (undocumented) | an uncaught exception: an OSError from test-images (its own main catches it at test-images.py:346, affected-tests does not), the `read_text` at :386-387, ScanCache.scan's `stat` | Python traceback |

Consumers treat any non-zero exit as a refusal (`verify.sh:315-319`, `run-integration.sh:517-521`). Neither front end
quotes the selector's message itself; the selector's stderr passes through.

### 2.9 Overlap and disagreement with which-gates.sh
Which tool decides what in `verify.sh --affected` (no `--only`, verify.sh:285-393):
| decision | owner |
|---|---|
| lint, gates, imggates, qloop, docs jobs | which-gates `jobs=` (its `x64`/`aa64` entries are DISCARDED, verify.sh:300-302) |
| the x64/aa64 unit jobs and which binaries | affected-tests `unit.*` union over both arches (then test-axl.sh's skip list is removed) |
| the `tests` job (integration and pytest) | affected-tests per arch |
| `cover=` / `ctest=` / `vague=` / `unlisted=` / the prose / the removed-strings check | not used by verify; `--for` uses `ctest=` |

Concrete cases (the which-gates answers were run this session; the affected-tests answers are derived from the code):
| change | which-gates `jobs=` / ctest= | affected-tests | verify --affected runs |
|---|---|---|---|
| `test/integration/volume-map-test.c` (fixture C, linked into `volume-map-test.efi`; test-volume-map-qemu.sh has `builds=volume-map-test`) | `jobs=`; no cover (the basename grep with `-w` looks for `volume-map-test.c` and the test only says `volume-map-test`/`.efi`); prose says `(nothing matched — ...)` | **harness: test/integration/volume-map-test.c**, so EVERYTHING | every unit on both arches plus the whole integration and pytest suite on both trees, but NO lint (x64-lint lints `test/integration/*.c`, cmake/AxlLint.cmake:161) and no gates/imggates |
| `test/integration/test-http.nsh` | `jobs=`; cover = lib/http-test-lib.sh, test-observed-images.sh | harness, so everything (pinned as intended, test-affected-tests.sh:324-328) | everything, no gates |
| `test/integration/lib/run-one.sh` | `jobs=`; cover = test-observed-images.sh | harness, so everything | everything, no gates |
| `test/integration/test-volume-map-qemu.sh` | `jobs=` | `input:` that test | that test only; gate.check-test-meta, check-test-inputs, check-exit-trap, check-pipefail-sigpipe and check-test-est (which all read test scripts) do NOT run |
| `scripts/run-qemu.sh` | `jobs=` | harness, so everything | everything, no gates |
| `test/integration/py/axltest/plugin.py` | `jobs=`; every pytest bundle | every pytest test plus bash tests that read py/ (PY_READER_RE); not harness | |
| `src/<m>/x.c` | code jobs; ctest = every `tool:*` case (static) plus `module:<m>` | image bytes per node record | image-driven |
| `deps/mbedtls/CMakeLists.txt` | no lint/gates (excluded, :238-243); every tool case (deps/) | basename `CMakeLists.txt`, so everything | everything; no lint |
| `CHANGELOG.md` / `README.md` | CHANGELOG adds note_release; README gives docs | `@sdk` tests (SDK_FILES) | @sdk tests (and docs for README) |
| a rename `a -> b` | default rename detection: only `b` | `--no-renames`: both `a` and `b` (a renamed harness file counts by its old path, pinned at test-affected-tests.sh:299-301) | |
| base `<b>` with staged-only edits | `git diff <b>` includes the index | the same | consistent |

---------------------------------------------------------------------------------------------------

## 3. scripts/ctest-report.py (797 lines; pure function of JUnit files)

### 3.1 What it reads
- JUnit (`ET.parse`): each `<testcase>` gives `name`, `status` (`run|fail|notrun`), `time` (float, 0 if bad),
  labels from `<property name="cmake_labels" value="a;b">`, message from `<failure message>` or `<skipped message>`
  (the later tag wins), and `<system-out>` text (:122-147). Timing is the JUnit `time` attribute only; it reads no
  duration file. run-integration's wall/work figures come from its own `_durations.txt`, not from here.
- From system-out it reads:
  - the test's own result line `^  <shown> (PASS|FAIL|TIMEOUT|SKIP|UNJUDGED|CACHED)\b.*$` (:99, :167-174)
  - notices `  <shown>: ...` (:192)
  - excerpt lines starting with 4 spaces after a FAIL line (:207-211)
  - `Failed test dependencies: (.+)` (:187, :398)
  - for fixtures: the first `***` line, else the last non-blank line (:410-420)
  - `unit-counts: App=N ...` (:332-340), `Results:` (:371-386), `unit ratchet:`, `unit budget:`, `FAIL: ` and
    `PARTIAL:` lines from unit.ratchet (:543-569, :585-587)
  - `unit-mp balance:`, `SKIP:` and `PARTIAL:` from unit-mp.balance (:360-367)
  - `lint: clean` (:599), `^[\w.-]+: WARN -- ` (gates, :618)
- A ctest `notrun` with message `SKIP_RETURN_CODE=\d+` is a skip (:107, :184-185).
- AGREES (:102-106): run allows {PASS, CACHED}; fail allows {FAIL, TIMEOUT}; skip allows {SKIP, UNJUDGED}.
- Optional files: `--expect` / `--expect-x64` / `--expect-aa64` (whitespace-split names) and `--qloop-verdict` (text,
  prefix `qloop-verdict: ` stripped). These are read without try/except.

### 3.2 Name mapping
`shown_name`: `integration.test-foo` becomes `test-foo.sh`; anything else is kept as is (:150-155).
`is_test`: label `integration` or `pytest`; everything else is a fixture (:158-161).
`tree_tag`: `aa64:` prefix for aa64, `gate.` dropped (:469-471).
`fixture_label`: `integration.prep` becomes `prep` (:423-425).

### 3.3 Mode `runner --junit F --arch A [--expect F]` (:218-289)
Lines, in order:
1. For each of `integration.pool`, `integration.pool-keys`, `integration.pool-unserved` that is present and not `fail`:
   every non-blank stripped line, as `integration: <line>` if it starts `pool:`, else `integration: pool: <line>`.
2. For each failed fixture (sorted): `integration: <name> FAILED:`, then the last 12 output lines as `    | <line>`.
3. For each name in sorted(tests ∪ expected), the `judge()` lines:
   - expected but never run: `  <shown> NOT RUN (ctest never ran it -- not registered?)` (fail)
   - notrun (not a skip): `  <shown> NOT RUN (<message>[: <deps>] or 'ctest did not run it')` (fail)
   - no result line: notices, then `  <shown> FAIL (ctest: <word>; the test printed no result line)`
   - result line disagrees with ctest: `  <shown> FAIL (ctest: <word>; the test's own line: <line>)`, where word is
     `passed|failed|skipped`, plus ` (<ctest message>)` for a fail whose message is not `Failed`
   - fail: notices, the result line, the excerpt
   - UNJUDGED: notices and the line (counted apart)
   - otherwise notices and the line (pass or skip; a skip counts as passed)
4. A blank line, then `integration: P passed, F failed[, K SKIPPED][, U UNJUDGED] (<ARCH>)`, then `    skipped: <shown>`
   per skip and `    unjudged: <shown>` per unjudged test.
5. If unjudged and nothing failed:
   `integration: NOT GREEN: UNJUDGED -- <who> ran but reached no verdict (<its|their> UNJUDGED <line says|lines say> why: CPU starvation, or a package mirror that did not answer). Not a pass; re-run <it|them> once that has cleared.`

Exits: 2 when there is no test and no expected name (`ctest-report: no integration test in <F> (none labelled integration or pytest)`)
or the JUnit is unreadable (`ctest-report: cannot read <F>: <exc>`); 1 when anything failed; 3 when something is
unjudged; 0 otherwise. A FAILED FIXTURE alone does NOT make the exit non-zero. run-integration cross-checks ctest's own
rc for that (run-integration.sh:761-765).

The `integration: PARTIAL -- ...` banners are printed by run-integration.sh itself (:782-806), NOT by ctest-report.

### 3.4 Mode `unjudged --junit F` (:292-305)
Prints the `shown_name` of each test that is a ctest skip and whose result line says `UNJUDGED`, one per line, exit 0
(exit 2 when the file is unreadable). Caller: release-suite.sh:234.

### 3.5 Mode `verdict --junit F --test NAME` (:312-329)
Prints one word: `PASS`, `SKIP`, `UNJUDGED`, `CACHED`, `FAIL` (TIMEOUT, a disagreement or a missing line) or `MISSING`.
Exit 0 only for `PASS`, else 1 (2 when the file is unreadable). Caller: release-suite.sh:260.

### 3.6 Mode `verify --jobs CSV [--x64 F] [--aa64 F] [--qloop F] [--qloop-verdict F] [--expect-x64 F] [--expect-aa64 F] [--apps CSV] [--known-apps N] [--logs DIR] [--ctest-rc RUN=RC]...` (:474-755)
- `ALL_JOBS = x64 aa64 lint gates imggates qloop docs tests` (:308). An unknown job is exit 2:
  `ctest-report: unknown job(s) <..> (known: <..>)`.
- Header line `f"{'JOB':<8} {'RC':<4} {'TIME':>6} DETAIL"`; each row `f"{job:<8} {rc:<4} {round(t):>5}s {detail}"`.
  RC is `0`, `1` or `UNJ`.
- Job membership (`job_cases`, :453-466):
  - x64/aa64 = `unit.*` and `unit-mp.*` of that tree
  - lint/docs = x64's `gate.lint` / `gate.docs`
  - gates/imggates = `gate.check-*` from both trees, split on the `artifact` label
  - tests = every `is_test` case from both trees
  - qloop = `gate.qloop` from the qloop run
- Row details (verbatim templates):
  - withheld by a fixture: `NOT RUN: <prep|fixture> failed -- <cause>[; aa64:...] (N test[s] not run)[; also FAILED: ...]`
  - x64/aa64 with `unit.one-boot`: `FAILED: <Results line or message or unit.one-boot>` |
    `FAILED: unit.one-boot printed no Results line (its output cut short by --test-output-size?)` | `<Results line>`
  - pooled units: `FAILED: no unit test ran` | `FAILED: <bad...>[ -- <ratchet FAIL line>]` |
    `<unit ratchet: line or "the ratchet passed">[; <unit budget: line>]` |
    `FAILED: the ratchet did not judge a whole run[ -- PARTIAL:...]` |
    (with --apps) `FAILED: X of Y --apps unit binaries ran (not registered in the tree: ..)` |
    `N of M --apps unit binaries passed (<notes or "no per-binary floor judged them">; the total ratchet and the wall-clock budget do not judge a subset)`
  - unit-mp, appended to its tree's row: `FAILED: unit-mp: <bad>[; also <detail>]` or
    `<detail>; unit-mp: N binar(y|ies) passed on 4 vCPUs (<balance or "count balance not judged[ (SKIP:/PARTIAL: line)]">)`
  - lint/docs: `FAILED: gate.<job> (<did not run|message|status>)`, `lint: clean...`, `0 warnings/errors`
  - gates/imggates: `FAILED: no gate ran` | `FAILED: <tags>` |
    `N gate(s) clean` / `N image gate(s) clean`, plus `; WARN from <names> (its log has why)`
  - tests: `FAILED: no integration or pytest test ran` | `FAILED: <names>[ <tag> (ctest never ran it)]` |
    RC `UNJ`: `<n> passed[, k skipped], U UNJUDGED: <names>` | `<n> passed[, k skipped]`
  - qloop: `FAILED: gate.qloop did not run` | RC `UNJ` with `<verdict>` (a notrun with exactly `SKIP_RETURN_CODE=3` and a
    verdict file) | `FAILED: gate.qloop was skipped and left no verdict` | `<verdict or "judged">` | `<verdict or FAILED: gate.qloop (...)>`
- Cross-arch line (only when both x64 and aa64 are in jobs):
  - `cross-arch: not compared -- <label> failed on <arches>, so no unit test ran` (fails)
  - `cross-arch: both <N>  OK` (one-boot: passed plus SKIPPED assertions)
  - `cross-arch: MISMATCH x64=<n|?> aa64=<n|?>` (fails)
  - pooled: `cross-arch: both <N>  OK[ (--apps subset only: <apps> -- NOT the full suite)]` or
    `cross-arch: MISMATCH x64=.. aa64=..[ (<App>: x64 a, aa64 b; ...)]`
  - otherwise `cross-arch: not compared (both arches were not run)`
- `apps: PARTIAL -- x64/aa64 ran ONLY <apps>, not all <known-apps> unit binaries. The total ratchet and the wall-clock budget were NOT applied, and no baseline was written; each row says what the per-binary floors (.last-pass-counts) judged.`
- `--ctest-rc`: `ctest: the <run> run left no exit status -- it was not waited for` (rc `?` or non-digit), and
  `ctest: the <run> run exited <rc> although every row above passed -- a test or fixture outside the table failed (see <run>-ctest.txt in the logs)`. Both fail.
- Verdict:
  - `logs: <dir>` + `SOMETHING FAILED`, exit 1
  - `logs: <dir>` + `NOT GREEN: UNJUDGED -- <whys joined by "; ">.`, exit 3
  - `ALL GREEN[ (partial run -- NOT RUN: <missing jobs>; <apps note>; the x64 unit budget (<why>))]`, exit 0.
    "missing jobs" means ALL_JOBS minus `tests` minus the jobs run.

### 3.7 Exit-code summary
0 green; 1 failed or not run; 2 report not makeable (an unreadable JUnit, no test in runner mode, an unknown verify job);
3 nothing failed but unjudged (runner: an UNJUDGED test; verify: qloop or tests UNJ). Main's fallback `return 2` (:793) is
unreachable. An unreadable `--expect`, `--expect-*` or `--qloop-verdict` file raises a traceback (exit 1), not 2.

---------------------------------------------------------------------------------------------------

## 4. Shared concepts duplicated across the three (and their helpers)

### 4.1 Test names
| concept | where |
|---|---|
| `integration.<stem>` from a script | which-gates.sh:415-416 (`${b%.sh}`, basename only); affected-tests.py:329-333 (`integration.test-` prefix -> `<stem>.sh`), :494; run-integration.sh:393-398 `_ctest_name`; discover.sh `discover_emit_ctest` (registration) |
| inverse `integration.X` -> `X.sh` | ctest-report.py:150-155 `shown_name` |
| `pytest.<relpath>[::node]` | which-gates :429-431 (`${f#test/integration/py/}`); affected-tests :417-418, :449; plugin.py:699 (`/` -> `.` for records), affected-tests :399 (same transform, a second copy) |
| unit names | affected-tests UNIT_RE `^(AxlTest\w+)\.efi$` (:63) + `unit.`/`unit-mp.` (:490-492); ctest-report UNIT_FIXTURES {`unit.counts-reset`, `unit.ratchet`, `unit.inventory`}, MP_FIXTURES {`unit-mp.counts-reset`, `unit-mp.balance`}, `unit.one-boot`; symbol-estimate UNIT_RE |
| sentinel tests | `integration.discovery-failed`, `pytest.discovery-failed`, `pytest.unavailable` (affected-tests :101-103; which-gates :420, :453); fixtures `integration.prep`, `integration.pool`, `integration.pool-keys`, `integration.pool-unserved` (ctest-report :236, :425) |
| "is a test name" | discover.sh:308-321 `discover_is_test_name` (excludes `test-axl.sh`, `test-all.sh`, `test-*-selftest.sh`, and requires the dir to be test/integration); test-images.py:256-257 (its own glob: excludes `-selftest.sh` and `test-axl.sh` but NOT `test-all.sh`); which-gates :416 (`test-*.sh` by basename, any dir) |

### 4.2 Arch naming and arch -> tree
| form | where |
|---|---|
| `X64`/`AARCH64` (CLI, records `@<ARCH>`, labels) | affected-tests `--arch`; test-images `--arch`; symbol-estimate; ctest-report `--arch` (headline only); which-gates `_ct_arch X64|AARCH64` |
| `x64`/`aa64` (tree dir, verify job, `arch=` meta) | which-gates :393; verify.sh:322; run-integration.sh:234 `MAKE_ARCH`; affected-tests TREE_RE :158 (parses the tree name back into `ARCH=`/`BUILD=`); ctest-report job names and `aa64:` tags |
| arch= semantics | discover.sh: default `x64`, values `x64 aa64 both none`; `none` = X64 tree only (discover.sh:780-796). affected-tests `runs_on` (:285-289): MISSING = `both`; `none` = X64 only. test-images :320-322: `?` only when an `arch=` exists and is not `none`. Since registration owns arch, `runs_on` is used only by symbol-estimate.py:197-198 |

### 4.3 Labels
| reader | labels it reads | source of labels |
|---|---|---|
| which-gates | `case`, `guest:*`, `tool:<t>`, `module:<m>`, `bundle`, `pytest` | json-v1 `LABELS` via jq |
| affected-tests | `pytest`, `guest:*` | json-v1 `LABELS` via json |
| ctest-report | `integration`, `pytest`, `artifact` | JUnit `cmake_labels` (`;`-joined) |

### 4.4 Listing the tree (two implementations)
| | which-gates `_ct_arch` | affected-tests `read_listing` |
|---|---|---|
| ctest binary | pinned on PATH (`axl_use_pinned_cmake`) | `CMAKE_CTEST_COMMAND` from CMakeCache.txt |
| env stripped | `AXL_IT_DIR`, `AXL_PYTEST_DIR`, `RUN_PROJECT_DIR` | `AXL_IT_DIR`, `AXL_PYTEST_DIR` |
| pool | `AXL_IT_POOL=off` | not set (the include script may contact the pool service, 5 s bound, cmake/AxlIntegrationTests.cmake.in:79-85) |
| JUnit guard | own `--output-junit` tmpfile | none |
| trees | `build/{x64,aa64}-debug` hard-coded | `--tree` |
| failure | `unlisted=` (exit 0) | exit 2 |
| parser | jq `@tsv` | json |

### 4.5 Change-set computation (three implementations)
- which-gates :131-134 (renames detected, no `-z`, `<base> <head>` form, mode 0 = `diff HEAD` + `diff --cached` + untracked).
- affected-tests :137-155 (`--no-renames -z`, split into deleted and added).
- image-manifest `content_state` (temp index, `add -u`; untracked files via `ls-files --others`).

### 4.6 test-meta parsing: YES, more than one parser
| # | parser | lang | scope | rules |
|---|---|---|---|---|
| 1 | `test_meta_get`/`test_meta_field` (discover.sh:114-155) | bash | the contiguous comment/blank block at the TOP only; stops at the first code line | prefix exactly `# test-meta:`; field `(^|[[:space:]])<f>=([^ ]+)`; first header line naming the field wins; defaults arch=x64, est=20, cpu=1, local-only=0. Used by discovery and registration, which-gates (size-gate*), build-products.sh:236-242 (builds=), suite-prep.sh:173 (`test_meta_builds`), check-test-est.py:216-230 (shells out to it), size-gate-inputs.sh, `--lint` (gate.check-test-meta) |
| 2 | `grep -l '^# test-meta:.*[[:space:]]size-gate='` | bash | WHOLE file (a pre-filter; parser 1 confirms) | which-gates.sh:357; size-gate-inputs.sh:207 (two copies) |
| 3 | `META_RE = ^#\s*test-meta:(.*)$` re.M (test-images.py:50) | python | EVERY matching line in the WHOLE file, joined | `GUEST_RE (?:^|\s)guest=(\S+)`, `LEASES_RE`, `ARCH_RE (?:^|\s)arch=(\S+)` (first match); `"builds=" in m` substring check (:198-199). Used by map_tests (so by affected-tests) and by symbol-estimate.py:197 |
| 4 | `runs_on` (affected-tests.py:285-289) | python | over parser 3's string | arch semantics differ from parser 1 (§4.2) |

Concrete divergence between parsers 1 and 3 in today's tree: test-ctest-integration.sh has a heredoc
`# test-meta: arch=both ...` at :285 (the header at :2 says `arch=none`); test-test-images.sh has 7 heredoc meta lines
(:63-102); test-runner-selftest.sh has 8. Parser 3 joins them. `ARCH_RE` takes the first match, so arch agrees today. But a
heredoc `guest=`, `leases=` or `builds=` in a test whose header lacks it changes test-images' answer (agent added; or
build-products.sh invoked). discover.sh:126-131 records this exact "ghost heredoc" hazard for parser 1.

### 4.7 builds=
- Declared via parser 1. `test_meta_builds` (discover.sh:375-380) is one per line.
- Products: lib/build-products.sh (bash, ninja graph walk; memoised in `$AXL_TEST_CACHE/.products/`), used by
  test-cache.sh (key), test-images.py (map) and check-test-inputs.py.
- Pre-build: lib/suite-prep.sh:173.
- Cross-check: gate.check-test-meta (`discover.sh --lint`, `test_make_args`).

### 4.8 Records and stores
| store | bash test | pytest node |
|---|---|---|
| observed | `<store>/<test>.sh@<ARCH>.txt` with `# script <sha256>` first line (test-images.py:226-239) | `<store>/pytest/pytest.<node with / as .>@<ARCH>.txt` (affected-tests :399; plugin.py `_record_observed`) |
| cache inputs | `test/integration/.test-cache/<test>@<ARCH>*.inputs` (test-images.py:216-223) | |

plugin.py also writes a FILE-level record (`pytest.<file>`, plugin.py:1167-1171) that affected-tests never reads.

---------------------------------------------------------------------------------------------------

## 5. Pins: what each test fixes, and what is NOT pinned

### 5.1 Tests that pin these scripts
| test | kind | pins |
|---|---|---|
| test/integration/test-affected-tests.sh (502 lines; fixture repo, `--listing`, `AXL_AFFECTED_BUILD` stub) | integration, arch=none | nothing changed gives `rc=0` (:159); builds the tree first (:160), `--no-build` (:163); refuses a foreign tree (:171) and an RTK tree (:177); bad base fails before the build (:181); failed build exit 2 (:185); image, opaque and unknown selection, and NOT @sdk on an in-module edit (:191); control: identical images select nothing (:201); @sdk add/remove/committed/SDK-only/tools/deps (:209-252); own script (:258); literal input (:262); harness `scripts/run-qemu.sh` with exact `-v` output (:267-289); deleted harness (:294); renamed harness, old path (:299); unit runner (:304) and its data (:309); cmake/ everything (:315); named test (:319); `.nsh` gives everything (:326); pytest framework, new module, prose, deleted py/, test file, node records, stale record, agent, bash harness (:342-406); ctest format (:423); superset vs the old glob on the real trees (:436-458); ghost listing (:464); bash discovery failed (:469); pytest discovery failed (:475); non-JSON listing (:479); no harness file (:490); default base (:495); no base manifest exit 3 (:499) |
| test/integration/test-affected-frontends.sh (344 lines; selector and which-gates stubbed through `AXL_AFFECTED_TESTS`/`AXL_WHICH_GATES`) | integration | affected-tests is executable (:78); run-integration --affected (:83-156); verify --affected and the one command (:169-337): which-gates jobs routing, `--no-docs`, `--only=tests`, refusals, skip-listed units dropped |
| test/integration/test-affected-frontends-selftest.sh | run-selftests | one real run-integration --affected |
| test/integration/test-gate-scoping-selftest.sh (1598 lines; against the REAL repo and real trees) | run-selftests | porcelain format and key set (:985-997); CMakeLists/cmake/gate-impl routing exact `jobs=` (:1002-1033); exact porcelain for tools/grep.c, plugin.py, test_tools.py, src/data/axl-str.c (:1043-1084); agent/header/CMakeLists pytest reach (:1085-1091); mkrd control, no ctest= in prose, prose `--only='...'`, fake jq gives `unlisted=X64 (the listing of build/x64-debug could not be read)` (:1093-1102); `--files` with no paths refused (:1110-1113); `missing=` (:1118-1121); prose header (:1133-1137); runnable vs helpers (:1148-1164); README.md under 2 s (:1183-1187); untracked file counted (:1195-1206); `--affected` leads plus estimate lines (:1212-1260); size-gate routing, exclusions, env independence, SIZE GATE prose (:1276-1310); unresolvable ref refused (:1377-1382); cover/vague outcomes (:1433-1500) |
| test/integration/test-runner-selftest.sh | run-selftests | `--for` consuming `ctest=`/`unlisted=`/`cover=` through a which-gates stub (:1494-1528); `integration: pool:` and UNJUDGED lines |
| test/integration/test-ctest-report.sh (597 lines; JUnit captured from real runs in test/integration/fixtures/ctest-report/) | integration, arch=none | runner lines, sorting, excerpt (:47), exit 1 (:61), failed fixture and NOT RUN (:65), pool lines (:89-130), disagreement and missing line (:140-145), notices first (:155), ctest kill (:164), SIGTERM (:174), another test's line (:183), UNJUDGED counting, headline and exit 3 (:194-218), verdict matrix (:231), unreadable file (:234, :242), `unjudged` (:238-240), expected never ran (:248), pytest lines, bundles, CACHED, nodes (:267-316), verify tests job (:350-370), green table (:374), WARN (:391), failure (:395), gates both trees (:405), cross-arch (:409), no Results line (:413), --apps (:417-430, :482-486), pooled budget (:435-458), unit-mp (:465-478), qloop UNJ, FAIL and no verdict (:491-525), ctest rc (:507-520), partial run (:530), prep blocking variants (:542-580), unknown job exit 2 (:586), unreadable exit 2 (:589), no test exit 2 (:592) |
| test/integration/test-ctest-integration.sh:773 | integration | runner over a JUnit without pytest |
| test/integration/test-release-suite.sh:44 | integration | copies ctest-report.py; `unjudged`/`verdict` modes via release-suite.sh |
| test/integration/test-test-images.sh, test-image-manifest.sh, test-observed-images.sh | integration | the helpers: map values `*`, `@sdk`, `-`, `?`; manifest snapshot, diff and record |
| test/integration/py/harness/test_axltest.py:1516-1528 | pytest | `select_pytest` called positionally on per-node records |

### 5.2 NOT pinned (no test asserts it; checked by grepping for the string or behaviour)
which-gates.sh:
- [ ] qloop routing (`want_qloop`, :227-231; no `jobs=...,qloop` without docs is asserted anywhere)
- [ ] `vague=` threshold `> 12` (:325) as a number; the `.md` comment filter (:305-323)
- [ ] the removed-strings `CHECK —` block (:690-705), regex and `head -8`
- [ ] footer lines `Pre-push:`, `Release cut:`, `NOTE: you changed a workflow` (:707-710)
- [ ] `WARNING — not in the worktree` prose (:157-161) (only porcelain `missing=` is pinned)
- [ ] `which-gates: WARNING: no _axl_gate call read from ...` (:203)
- [ ] `estimate (no build):` and `estimate FAILED` (only `estimate unavailable` is pinned)
- [ ] `CANNOT ATTRIBUTE` prose; `(nothing matched — ...)` prose; the `.md` nothing-text
- [ ] the `<base> <head>` two-ref form; positional refs ignored under `--files`; rename behaviour
- [ ] `unlisted=` reasons other than the jq one (not configured, ctest failed, mktemp, pytest.discovery-failed, no pinned ctest)
- [ ] `--help`; `unknown option` text
- [ ] anything about `test/integration/*.c` (fixtures), `test/integration/lib/*`, `test/pool/*` routing to no job

affected-tests.py:
- [ ] `-v` reasons `unit runner:`, `sdk:`, `unknown (no observed run of this script): images changed`, `pytest framework (it reads test/integration/py):` (by exact text)
- [ ] `pytest.unavailable` selection (:445-446)
- [ ] `unit-mp.<App>` emission (:491-492)
- [ ] `is not configured (its CMakeCache...` / `the listing: cannot run` / `failed (exit N)` (the real-ctest path is used only by the superset case)
- [ ] a FIXTURE SOURCE (`test/integration/*.c|*.cpp|*.h`) as harness: the fixture repo has no such file, so the behaviour that surprised you is implied by `_tc_harness_files`, not asserted
- [ ] `test/integration/fixtures/*` or `test/integration/data/*` as harness
- [ ] deleted `test/unit/*` or `test/fuzz/*` giving everything (DELETED_HARNESS `test/`)
- [ ] `deps/*/CMakeLists.txt` and `sdk/examples/CMakeLists.txt` giving everything
- [ ] the AARCH64 path; `--arch AARCH64` records
- [ ] exit 1 tracebacks

ctest-report.py:
- [ ] `FAILED: no gate ran`, `FAILED: gate.<job> (did not run)`, `FAILED: gate.qloop did not run`
- [ ] an unreadable `--expect` or `--qloop-verdict` (a traceback)

symbol-estimate.py: no test of its own; only `estimate unavailable` is reached, via the gate-scoping selftest.

---------------------------------------------------------------------------------------------------

## 6. GAPS / BUGS (not behaviour; candidates for the port to fix; each flagged)

1. **BUG: fixture sources are "harness".** `_tc_harness_files`' `find test/integration -maxdepth 1 ! -name 'test-*.sh'`
   makes the 124 `*.c|*.cpp|*.h` fixtures, the 114 `test-*.nsh` and every other top-level file select EVERYTHING
   (affected-tests.py:347-358), although a fixture source's effect is fully visible in image bytes (it is a
   `ninja -t inputs` input of a registered image). Fix in the port: exclude build-graph inputs from the harness set (or
   exclude sources by suffix and let the image diff judge them). For `.nsh`, route by the companion rule that already
   exists but is dead (affected-tests.py:373, the `<stem>.nsh` in `own`, never reached because harness wins first).
   Decide whether the cache key's rule (test-cache.sh) narrows too, or the selector stops claiming "exactly the cache's rule".
2. **BUG: which-gates routes no job for test infrastructure.** `test/integration/test-*.sh`, `lib/*.sh`, `common-test.sh`,
   `scripts/*.sh` (non-gate) and `test/pool/*` give `jobs=`, so `verify --affected` runs no `gates`, although
   gate.check-test-meta, check-test-inputs, check-exit-trap, check-pipefail-sigpipe and check-test-est all read them.
   A fixture `.c` gets no `lint`, although x64-lint lints `test/integration/*.c` (cmake/AxlLint.cmake:161). Result for
   `volume-map-test.c`: the whole suite runs, and lint and gates do not. Opposite errors at once.
3. **Gap: which-gates' covering lookup cannot see a fixture by its target.** The basename grep uses `-w` on `volume-map-test.c`,
   so test-volume-map-qemu.sh (`builds=volume-map-test`) is missed. The port can map a source to its `builds=` targets
   from the build graph (build-products/ninja), or drop the static grep for anything the image diff already judges.
4. **Inconsistency: test-meta is parsed twice with different rules** (§4.6). Python's `META_RE` reads every line in the
   file (heredoc ghosts), accepts `#test-meta:` without the space, uses a substring `"builds=" in m`, and `runs_on`
   treats a missing `arch=` as `both` where discovery says `x64`. The port should have ONE Python parser with
   discover.sh's header-block rule. A bash/Python parity test would then replace the bash shell-out in check-test-est.py.
5. **Inconsistency: two tree listers** (§4.4). affected-tests does not set `AXL_IT_POOL=off`, so a selection can
   socket-activate or wait on the pool service and rewrite the resource spec. which-gates uses the PATH ctest, not the
   tree's. Unify (tree's ctest, pool off, own JUnit).
6. **Inconsistency: change sets differ** (§4.5). which-gates uses rename detection (the old path of a rename vanishes; a
   renamed gate script routes only by its new name) and no `-z`. `git diff --cached` is redundant after `git diff HEAD`.
   The port should compute the change set once (`--no-renames -z`, deleted/added) and share it between `jobs` and the selection.
7. **Order bug: a harness change with no base manifest exits 3** (the manifest check, :309-312, runs before the harness
   check). The harness verdict needs no images. The port could short-circuit "everything" before the manifest, still
   building first.
8. **DRY: the pytest "reach" regex is repeated three times** in which-gates.sh (:388, :421, :453). Arch -> tree mapping
   exists in 4 places; `pytest.<name>` -> record name in 2 (affected-tests :399, plugin.py:699).
9. **Dead code.** `want_full_verify` (which-gates :213, :506, :558); `--format=legacy` (no reader, design says remove);
   `runs_on` (affected-tests :285, used only by symbol-estimate); the `.nsh` arm of `own` (point 1); the `note=` key the
   self-test permits but nothing emits.
10. **Loose naming in which-gates' bash ctest mapping** (:415-416): basename only, so a `lib/test-<x>.sh` helper whose name
    equals a registered test would be mapped to that test. discover.sh:313-316 guards the directory; this does not.
11. **Undocumented exit 1** in affected-tests (uncaught OSError) and ctest-report (unreadable `--expect`/`--qloop-verdict`).
    Both are treated as refusals or failures by callers, but the contract says 0/2/3.
12. **ctest-report runner returns 0 with a failed CLEANUP fixture.** Callers must cross-check ctest's rc
    (run-integration.sh:761-765; verify's `--ctest-rc`). This is documented, but the "verdict" lives in two places.
    The PARTIAL banners live in run-integration.sh (:782-806), not in the report module.
13. **which-gates' estimate is X64-only** (:578) though the text says "both arches", and says "against HEAD" (:575) even
    for a base ref.
14. **The removed-strings check** (`CHECK —`) runs only in prose, only for scripts/src/include/test/unit/tools/sdk changes
    (not `test/integration/*.sh` or `*.py`), so `verify --affected`, the one command, never surfaces it.
15. **Gate registration lookup is literal**: foreach-registered gates (`${_script}`, AxlIntegrationTests.cmake.in:733-746)
    are routed only by the generic `scripts/*.py` arm (giving `lint,gates`), not by the GATE_CALLS lookup. A future bash
    gate registered by variable would route nowhere.
16. **deps/ and sdk/examples CMakeLists.txt**: which-gates deliberately excludes them from the build-system arms; affected-tests
    treats ANY `CMakeLists.txt` basename as the build system (everything). Pick one rule.
17. **Observed-store override**: plugin.py honours `AXL_TEST_OBSERVED`; affected-tests and test-images only `--observed`.
    The file-level pytest record is written but never read by selection.
