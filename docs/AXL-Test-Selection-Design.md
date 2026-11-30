# AXL Test Selection -- run what a change can reach, judged by image bytes

Status: **APPROVED 2026-11-17** (owner). Phases 1-3 to build now; phase 4
(harness narrowing) only after 1-3 have a measured track record.

## 1. The problem

The cost this attacks is the wall clock a developer spends building and
testing their OWN change locally -- not CI's (CI's dispatched suite stays the
full certification run, `docs/RELEASING.md`). A one-module bug fix today costs
every unit binary on both arches (`verify.sh`, ~190 s a tree) plus whatever
integration tests `scripts/which-gates.sh` names -- and it names them by
grepping `test/` for the changed file's basename, which is both too narrow (one
test for `src/data/axl-str.c`, which nearly every guest test runs) and too
broad elsewhere.

Owner decision 2026-11-17: **a narrow, change-derived selection is enough
before a push** -- no full `verify.sh` backstop.

## 2. What already exists, and what it cannot do

`test/integration/lib/test-cache.sh` (AXL-CI-Release-Speed-Design.md §12.15)
skips a test whose staged inputs are byte-identical to its last GREEN run --
Go's test-cache shape, observed inputs. It is right about the hard part: with
`--gc-sections` and selective archive-member linking, an image that never
linked the changed code comes out byte-identical, and a byte comparison sees
every kind of change -- headers, struct layout, macros, inline and `static`
functions, data files, renames. It has three gaps:

1. **It compares against the last green run of that test.** A test never
   green on this box -- every AARCH64 test (zero local keys on 2026-11-17),
   any test after a harness edit -- always runs.
2. **Its key holds all of `scripts/` and `test/pool/`.** Any harness edit
   reruns everything.
3. **Unit binaries are outside it.** `verify.sh` runs all 52, both arches.

## 3. Alternatives measured (spike, 2026-11-17)

Symbol selection -- which linked `.so` still DEFINES a changed file's global
functions after `--gc-sections` -- was measured over the x64 tree (325
images, 52 unit binaries, 187 integration tests with `builds=`):

| changed | images | unit binaries | integration tests |
|---|--:|--:|--:|
| `src/nvme/axl-nvme.c` | 4 | 0 | 6 |
| `src/fv/axl-fv.c` | 8 | 4 | 9 |
| `src/smbios/axl-smbios.c` | 12 | 3 | 11 |
| `src/data/axl-json-parse.c` | 18 | 7 | 31 |
| `src/net/axl-tcp-sync.c` | 44 | 3 | 99 |
| `src/data/axl-str.c` (whole file) | 270 | 52 | 179 |
| ...`axl_strv_equal` alone | 1 | 1 | 2 |

It narrows well and works before a build, but it is blind to a header, a
struct layout, a macro, an inlined or `static` function and a data file, and
it needs a source-to-object map a rename breaks. **Rejected as the selector;
kept as a pre-build ESTIMATE** (§4.5). Prior art weighed: Chromium
`gn analyze` / Bazel `rdeps()` (graph-derived affected targets -- the shape
taken here; their graph sees one archive as a dependency of everything, the
same blind spot `ninja -t inputs` has over `libaxl.a`), Nx/Turborepo
`affected` (package granularity -- too coarse, the library is one package),
coverage-based selection (testmon, Azure TIA -- most precise, but needs
coverage builds in UEFI guests). The byte comparison is this tree's
equivalent of coverage at zero runtime cost.

## 4. Design

### 4.1 The image registry (CMake)

Every image already passes through `axl_image_target(<path> <target>)`
(`cmake/AxlImages.cmake`). `axl_goals_finalize()` writes the registry to
`<tree>/axl-images.txt`, one build-tree-relative `.efi` path per line, sorted.
The list comes from CMake's own declarations, never a glob: a file nothing
declares is not an image.

### 4.2 The image manifest and its base

`scripts/image-manifest.py` hashes the registry's images: `sha256  path`, one
per line. Every successful FULL build (`scripts/axl-build.sh all`) records
one, **filed by the source content it was built from**:
`<tree>/.image-manifests/<content>.txt`, where `<content>` is the git tree
hash of the tracked files as they are in the work tree (`image-manifest.py
tree-id`, through a temporary index -- the developer's index is never
touched). A dirty tree is recorded under its own content; committing exactly
that content makes `HEAD^{tree}` the key, so the next selection has its base
with no rebuild (an amend or a rebase that keeps the content keeps it too).
`record` declines when the bytes may not be that content's: the content
changed during the build, a tracked file -- one inside a submodule too -- was
rewritten under it (a stash, an edit reverted), a submodule has uncommitted
changes (only its commit is in the key), or an untracked file is a build
input; a new file that is staged (`git add`) or intent-to-add (`add -N`) is
in no tree HEAD has, so it counts as untracked here.

**The default base is HEAD** -- what is not committed yet (owner decision
2026-11-17: this tree tests before it commits, so the untested code is the
uncommitted code). `--base @{upstream}` takes every unpushed commit too, for
a run of commits made without the loop.

**No base manifest is a loud answer, never an empty one**: the selector exits
3 naming the base's content and the way to record it (build that content
once), and the front ends fall back to the cache-on full run. An image
present in one manifest and absent from the other is CHANGED.

### 4.3 What each test stages -- observed first, read statically as a backstop

**Amended 2026-11-17 (owner-approved deviation).** The first build read each
test's shell statically and nothing else. Its review showed that read under-
maps whenever a staging idiom is new to it -- a lib sourced as
`$(dirname "$0")/lib/x.sh`, a companion `.nsh` whose tools are staged by a
name built at run time, `$TOOLS/$t.efi` in a loop -- and only the skip
cache's recorded inputs had been hiding it (without them, 192 tests lost the
agent, 117 `sleep.efi`, 104 `netinfo.efi`). Every miss is a test a change
silently skips. So:

**Observed (primary).** Every staging point calls `axl_observe_staged
PATH...` (`scripts/axl-common.sh`): a test's `test_build_image` (booted and
pooled), both of `run-qemu.sh`'s staging paths, and `lib/stage-lib.sh`'s
`img_put` (which puts an image on the disk between boots). It appends
`<sha256>  <path>` for every `.efi` file (any case, on PATH's filesystem,
under 64 MiB -- selection matches images and nothing else) to
`$AXL_STAGE_OBSERVE`, hashed into a temp file and appended under a lock in one
write, because parallel background guests of one test share the file. A
`run-qemu.sh --mount` directory is ANY host directory -- a test mounts /tmp,
where hashing every image took over a minute -- so `axl_observe_mount`
hashes it only when it holds at most 200 images found within 10 s
(following symlinks and crossing submounts, as virtiofs shows the guest),
and otherwise writes `UNOBSERVABLE <dir>`, which makes the run record nothing
(the test stays unknown, so it is selected). The same line is written for ANY
walk that did not finish cleanly -- an unreadable directory, the time limit,
a walk that could not start -- and when observing itself failed (no temp
file, no lock): each saw a subset, and a subset recorded as the whole is the
under-selection this design exists to prevent. A path that does not exist
staged nothing and is simply skipped. Both helpers keep every status to
themselves: their callers run under `set -euo pipefail`, and a walk stopped
at the limit (SIGPIPE) or one that met an unreadable directory once ended
`run-qemu.sh` silently, mid-run.
`lib/run-one.sh` sets that per test and, after a GREEN attempt only (as the
skip cache commits; never after a signal), runs `scripts/observed-images.py
record`: staged hashes are matched against the tree's images BY CONTENT (a
copy under another name counts), and the images are written to
`test/integration/.test-observed/<test>@<arch>.txt` (`AXL_TEST_OBSERVED`
overrides the directory) under a `# script <sha256>` header -- merged across
green runs of one script, started over when the script changes. Its own
output goes to `<name>.observed` beside the test's log, never into the log.
A failed or stopped attempt records nothing: it may have staged a SUBSET, and
a subset would stop the selector treating the test as unknown. A GREEN run
that staged NOTHING (a host-only test) records that it stages none:
otherwise it would stay unknown forever and be selected by every image
change (measured: 39 x64 tests were, on a one-line leaf change). A run that
staged files none of which is an image of this tree (a release-tree image, a
packed copy) records nothing -- "none" there would be a guess. The hook lives in axl-sdk's test
library, not in either pool, so the Rust `axlvmpool` cutover does not touch
it (§4.7).

**Static (backstop).** `scripts/test-images.py` unions, per test: the
observed record; its `builds=` products; its resolved staging sites (the
`gate.check-test-inputs` resolver, `scripts/axl_test_inputs.py`); every
registry image the test, its companion `.nsh` or a lib it sources names --
at a lib's top level for every test sourcing it, inside a function for the
tests that call it; and the agent (`tools/agent.efi`) for every pooled
`guest=` test.

Output values: an image; `*` OPAQUE (a staging site of its own the resolver
cannot resolve, whose file name is an expansion or ends `.efi`); `?` UNKNOWN
(an arch and no observed green run of the script as it is now -- a record
whose header names an older script still adds its images, but the edit may
stage more -- so it is selected); `@sdk` (builds against the SDK itself: `scripts/install.sh`,
`.../bin/axl-cc`/`axl-c++`, `find_package(axl`); `-` checked, stages nothing.
Over-selection costs only time; under-selection is the failure that matters.

**Out of scope:** the firmware (system OVMF) and the Shell (taken from it)
live outside the repo -- a commit diff cannot change them; like the host
environment in the skip cache's key, they are not "the change".

Measured over the x64 tree (2026-11-17, 392 tests, before any observed run):
static alone gives the agent to 207 tests (213 with the cache's records),
`sleep.efi` to 123 (140), `netinfo.efi` to 90 (119); 8 opaque, 52 `@sdk`, 303
unknown until their first observed run. 5.6 s warm (a versioned per-file parse
cache in the build tree; 10 s cold), 3.5 s of it the shared
`build-products.sh` graph walk.

### 4.4 The selection

`scripts/affected-tests.py --tree T --arch A [--base REF]` prints the unit
binaries and integration tests to run. "The change" is everything between
the base (default HEAD; `@{upstream}` for every unpushed commit) and now --
the working tree, by `git diff --no-renames` plus untracked files not ignored. The tree
must be BUILT from the current sources, or an edited, unbuilt file would read
as "nothing reached" -- so the selector BUILDS it first (`axl-build.sh all`,
incremental; `--no-build` for a caller that just built). It cannot ask:
CMake's glob check is an always-run edge, so `ninja -n` stops at the
regeneration and never sees a stale image. A failed build is exit 2. Selected:

- **everything, units included**, when a harness file changed -- exactly the
  skip cache's set (`_tc_harness_files`), plus the build system (`cmake/`,
  any `CMakeLists.txt`, `CMakePresets.json`), plus any DELETED path under
  `scripts/` or `test/` (the readers look at the tree as it is now, where it
  no longer exists);
- a unit binary when its own image changed, and **every** unit binary when
  the unit runner (`test-axl.sh`) or a file it names literally changed (data
  the binaries are handed);
- a test staging a changed image (§4.3's map), or -- `*` opaque or `?`
  unknown -- when any image changed;
- an `@sdk` test when something that can break installing, packaging or
  consuming the SDK changed: anything under `include/`, `sdk/` or
  `packaging/`; an SDK-only source no in-tree image links (`src/cxxrt/`, the
  stand-in C library's `axl-str-compat.c` and `axl-intrinsics.c`); a file the
  SDK or its archives ship that is not code (`share/`, `third_party/`, a
  `deps/` file that is not a source, the top-level notices); or the library's
  FILE SET (a file added or removed under `src/`, `tools/`, `deps/`) --
  **not** an edit inside an existing module (owner decision 2026-11-17). A consumer program links common code that
  every in-tree image links too, so a functional break there changes those
  images and their tests run; what only an `@sdk` test catches (a header that
  does not compile standalone, a missing archive member, a flag mismatch)
  comes from the interface, the file set or the build (harness), and
  `gate.check-flag-parity`/`gate.check-examples` cover part of it on every
  verify. The dispatched CI suite stays the backstop. Measured on a one-line
  change to `src/nvme/axl-nvme.c`: 50 of 74 x64 selections were `@sdk`, and
  they held the long poles (100-200 s each);
- a test whose own script, companion `.nsh`, a test it runs, or a tree file
  it names literally changed -- the cache's own readers
  (`_tc_named_tests`, `_tc_literal_inputs`), run line by line in the root.
  (A companion `.nsh` at the top of `test/integration/` is harness by the
  cache's rule, so in practice it selects everything until phase 4.)

`arch=none` tests run in the X64 selection only, as discovery runs them.
The universe is the tree's own registration, `ctest -N --show-only=json-v1`
(or `--listing FILE`), not a glob: its `integration.test-*` tests are the
bash tests, so arch filtering is the registration's (phase 2 S7; on both
trees the listing names exactly what the glob and the arch rule did).

**Pytest tests** (`--format=ctest`; `docs/AXL-Test-Phase2-Design.md` §4.1):
every `pytest.*` test when the framework changed -- anything under
`test/integration/py/` that is no registered test file and no `*.md`
(axltest/, every `conftest.py`, `pytest.ini`, `requirements.txt`, a helper
module), deleted or not -- and of the bash tests only those whose script
names `test/integration/py` (they run its code); a file's nodes when the file
changed; a node when an image its per-node record names changed, or it has
no record current for its file's sha (`?`) and any image changed, or it is
a guest test and `tools/agent.efi` changed; all of them when the bash
harness did. A file whose every node is selected is printed as its bundle.
`--format=ctest` prints CTest names (`unit.<App>` and its `unit-mp.<App>`,
`integration.<t>`, `pytest.*`), sorted -- what both front ends read since
phase 2 S8 (run-integration.sh) and S12 (verify.sh). The default
`--format=legacy` (`unit X` / `test Y`, bash tests only) has no reader left;
its removal is a follow-up.

Exit 0 judged (empty output = nothing reached); 3 no base manifest, named,
with the way to record one; 2 could not judge (not built, git or the cache's
readers failing, or a reader that named no harness file at all).

Front ends (built 2026-11-17; the one command since phase 2 S12,
`test-affected-frontends.sh`):

- **`verify.sh --affected[=REF]` is THE ONE COMMAND** (phase 2 §4.6, owner
  decision Q2): it asks `which-gates.sh --porcelain` for the jobs the same
  change reaches (gates, imggates, lint, docs, qloop), and the selector for
  BOTH arches; the union of the unit binaries runs on both through the
  `--apps` path, and the integration and pytest tests run in their own
  tree's ctest call as the `tests` job, on the pool -- one ctest call per
  tree, then qloop alone when routed. A binary on `test-axl.sh`'s skip list
  (a benchmark, a corpus run) is dropped by name. Nothing reached: said, and
  exit 0. `--only` narrows it: the unit binaries of the selected arches
  (and, with `tests` named, the tests).
- `run-integration.sh --affected[=REF]` runs the integration and pytest half
  on one arch. A name that is no test in the tree is refused; a selection
  this run's filters exclude entirely (`--ci`, `--only-local`, an
  `arch=none` test on aa64) is refused as "reaches N test(s), but none is in
  this run" -- never "nothing affected", which reads as safe to push.
- Both refuse (exit 2) when the selector (or which-gates) cannot judge,
  prints a line that is no CTest name they run, names a test the tree does
  not register, or `--affected` is given twice or beside another selection.
  `--print-ctest` still builds, to judge.
- `which-gates.sh` leads its RUN section with `verify.sh --affected` for
  every change, then the narrower looks (its `--only=<jobs>` line, the
  covering tests), with the estimate below for a change under `src/`,
  `include/`, `test/unit/` or `tools/`.

### 4.5 The pre-build estimate

`scripts/symbol-estimate.py` answers "roughly how big will the selection
be?" from the last build, without building: changed source to object via
`compile_commands.json` (never the basename), the object's GLOBAL definitions
looked up in every linked image (`.so`). The link localises everything but
the entry point, so the image's symbol table is read at any binding: a name
the object exports is there exactly when `--gc-sections` kept it. Images map
to tests through `test-images.py`, the selector's own map, with its arch rule
and its counting of opaque (`*`) and never-observed (`?`) tests -- so the
estimate tracks the selection (`src/nvme/axl-nvme.c`: ~24 x64 tests, as
selected). A header, a data file or a new source is "unavailable", with why:
only the build can say what it reaches. `which-gates.sh` prints it as
`# estimate (no build): ~N unit binaries, ~M tests`. ~7 s, most of it the
map.

### 4.6 The unit ratchet under a partial run

`lib/unit-ratchet.sh` exited 77 (unjudged) on a partial run, so a scoped run
never caught a falling count. Built 2026-11-17 (`test-unit-ratchet.sh`):

- `test/integration/.last-pass-counts` (`<App> <count>` lines, the
  baseline's name plus `s`) is rewritten by every whole, green run of the
  writing tree (x64) that passes the total -- not only one that raised it,
  since assertions move between binaries -- and each LOWERED floor is said
  (`unit ratchet: A floor lowered 62 -> 58`): a loss offset by new tests
  elsewhere is invisible to the total.
- A partial run holds each binary it ran to its floor:
  `FAIL: unit-ratchet: A: 59 < floor 60` (exit 1); otherwise it stays 77 and
  says how many held, or that a binary is new, or that there is no floors
  file. An unreadable, empty, duplicated or leading-zero line fails.
- The one-boot run (no pool) names suites, not binaries, and cannot write
  floors, nor see assertions move between binaries at an unchanged total; a
  green one REMOVES them, said, since stale floors could be too low as well as
  too high. The next pooled whole run writes them.
- `release-suite.sh` hands the ratchet a temp copy of the committed floors
  beside its temp baseline; a change is a NOTE to commit, and removed floors
  (a one-boot fallback) a NOTE to refresh them with a pooled whole run.

### 4.7 Independent of the pool that runs the tests

Selection decides WHICH tests run, from the build tree, the image manifests
and the test scripts; it reads nothing from a test-guest pool. The runner
leases guests from whichever pool serves the arch. The Python pool
(`test/pool/axlpool`) was to be replaced by the Rust `axlvmpool` (owner
direction), and was on 2026-11-27 (P7); nothing here depended on the Python
pool's internals, so the cutover left selection untouched. The one pool-shaped input -- a pooled
run's skip-cache key includes the pool's code identity (`AXL_POOL_CODE_ID`) --
belongs to the cache, not to selection.

### 4.8 Measured end to end (2026-11-18, pooled, the box otherwise idle)

From a clean commit with both base manifests recorded:

| change | `verify.sh --only=x64,aa64 --affected` | full `--only=x64,aa64` |
|---|---|---|
| a comment in `src/fv/axl-fv.c` | nothing selected on either front end (bytes identical); ~60 s of build and select for verify plus both integration selections | 136 s |
| one string in `src/fv/axl-fv.c` | 4 binaries x 2 arches (AxlTestPlatform among them, each held to its floor): **73 s** including ~50 s of build and select | 136 s, 50 binaries x 2 |

The same string reached 139 x64 and 120 aa64 integration tests -- genuinely:
it changes `tools/netinfo.efi`, which 69 tests stage, and `AxlTestNet.efi`
(55). A leaf like `src/nvme/axl-nvme.c` reaches 0 binaries and 24 tests.
Two defects only the end-to-end run could see, both fixed: the selector was
committed without its execute bit (every real run refused, exit 126 -- the
front-end test stubbed it), and the runner matched a selection against
discovery with a subshell per pair (73 s for those 139 names; 2 s now).
A selection is judged against HEAD's manifest, so a commit must be built
once (any `axl-build.sh` full build at a clean tree) before `--affected` can
judge the next change: without it the front ends refuse, as they should.

The aa64 selection narrows only once its tests have been OBSERVED: a test
never run green on a box is `?` and counts whenever any image changed. One
full pooled aa64 run (368 s, 168 passed) took the aa64 records from 102 to
159, and the `src/nvme/axl-nvme.c` leaf's aa64 reach from ~73 tests to ~17
(`axl-fv.c` ~120 to ~87); x64's was already 24. The records are per box
(`.test-observed/`, ignored by git), so a new checkout pays that run once
per arch.

## 5. Phase 4 (later): the harness key

Narrow "any harness file reruns everything" to the harness files a test
actually executes, observed as the cache observes inputs. Deferred: an
under-recorded harness file skips a test that had to run, so it needs a gate
in the shape of `gate.check-test-inputs` and phases 1-3's track record first.
