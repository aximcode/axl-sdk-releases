# AXL Test Migration, Phase 2 -- the runner and selection layer learns pytest

Status: **APPROVED 2026-11-24** by the owner, with every §7 question answered as
recommended (Q1 run and skip the cache, Q2 yes, Q3 not yet, Q4 off by hand). Phase 2 of
`docs/AXL-Pytest-Test-Framework-Design.md` §11, plus the cutover's slice 0
agreed with axlvmpool (axlvmpool `docs/DESIGN.md` item 96). Written from
the code at `87427985`. Built: S1-S13 landed 2026-11-24 (each step's
Rulings record what was decided at implementation).

Companions: `docs/AXL-Test-Selection-Design.md` (selection by image bytes,
which this extends), `docs/AXL-Build-System-Design.md` §10.8 (the CTest front
ends), `docs/AXL-Test-Guest-Pool-Design.md` §6.7 and §6.10 (pooled runs, the
code identity).

## 1. Intent

The owner's rules (2026-11-23), which this document applies:

1. A converted test's bash script is deleted in the same change.
2. `verify.sh` and `run-integration.sh` become **thin wrappers** around
   ctest and pytest. They are not front ends with selection or runner logic
   of their own.
3. **The agent working on this repo stops running full suites.** Each change
   runs only the tests it can affect, and they are selected automatically. A
   full suite on this shared box makes Mike wait.

Phase 2 is where the first pytest file (`tools/test_tools.py`, 18 cases) stops
being invisible to everything except a hand-typed `ctest -L`. After it:

- the selector names pytest tests as precisely as bash tests, down to the
  single case;
- one command runs the affected set: units, bash tests, pytest tests and
  gates, on both arches;
- the pytest tests get a skip cache and a code-id pin as sound as the bash
  ones;
- the pool is chosen in one place, so axlvmpool's cutover is one line.

## 2. The problem, as the code stands

### 2.1 Pytest tests are invisible to every selector

| claim | where |
|---|---|
| `run-integration.sh` maps its selection to `integration.<name>` CTest names only, so it cannot select a `pytest.*` test | `test/integration/run-integration.sh:824` (`_names`) |
| its universe is bash discovery (`discover_tree_tests`), which globs `test-*.sh` | `run-integration.sh:338-344`, `lib/discover.sh:774-795` |
| the selector's map globs `test-*.sh` only | `scripts/test-images.py:256-257`, called from `scripts/affected-tests.py:230` |
| the plugin writes pytest observed records, but nothing reads them | `axltest/plugin.py:625-660` writes `pytest.<file>@<ARCH>.txt`; framework design §10 ("Deferred: affected-tests.py does not read pytest records yet") |
| **a change to the framework selects NOTHING, today.** `_tc_harness_files` finds `scripts`, `test/pool`, `test/integration/lib` and the top level of `test/integration` (`-maxdepth 1`). `test/integration/py/` is in none of them, and no test is named after a `.py` file, so `affected-tests.py` puts an `axltest/plugin.py` edit in no reason at all | `lib/test-cache.sh:88-101`; `affected-tests.py:240-275` |
| `which-gates.sh` names pytest commands as prose for a human to type, and says the runners do not select them | `scripts/which-gates.sh:473-513` |
| the runner's report requires a `<name>.sh PASS...` line. A pytest test run through it would read "FAIL (the test printed no result line)" | `scripts/ctest-report.py:82`, `:133-135`, `:191` |
| the records are per FILE, and only from a run of the whole file. A selection of one case records nothing | `plugin.py:634-636`. Bundled, `Guest.stage` skips a file already sent (`guest.py:226-227`), so which case needed which image is lost |

The third-from-top row is a live defect of phase 1, not a phase-2 nicety:
`run-integration.sh --affected` after an edit to `axltest/plugin.py` answers
"no integration test affected" (`run-integration.sh:539`).

### 2.2 What run-integration.sh does today, and who could do it instead

The file is 1020 lines. Its header already calls it "a front end over CTest"
that "CHOOSES and REFUSES" (`run-integration.sh:1-10`). Item by item:

| does | where | instead |
|---|---|---|
| parse, refuse empty values and unknown options | `:136-236`, `:255-262` | **stays.** A wrapper must still refuse. |
| normalise `--arch` to a tree | `:238-246` | **stays** (one `case`). |
| export `AXL_SHELL_LAUNCHER=1` | `:85` | **registration** (`AXL_IT_ENV`): every test gets it, and a bare `ctest` agrees with the wrapper |
| discover the tests in bash | `:335-344` | **ctest.** The tree's listing (`ctest -N --show-only=json-v1`) is the registered set, both forms, pytest included. A second discovery is a second answer. |
| `--only`: validate names against discovery | `:555-574` | **stays**, validated against the listing. `--tests-from-file` ignores a name it does not know, so the wrapper must refuse it; `ctest-report.py --expect` is the backstop (`ctest-report.py:162-166`). |
| `--for`: ask `which-gates.sh --porcelain`, intersect with discovery | `:388-496` | **which-gates** emits CTest names (`ctest=`); the wrapper only writes the list. |
| `--affected`: ask `affected-tests.py`, map `test ` lines | `:498-553` | **selector** emits CTest names; the wrapper only writes the list. |
| `--ci`: cache off, x64-ci's limit, est refusal | `:186`, `:270-281`, `:674-689` | **ctest preset `x64-ci`** plus `scripts/check-test-est.py`, the same line CI runs. The preset already sets the limit and cache off (`CMakePresets.json`, x64-ci). `gate.check-test-est` already refuses an unguarded x64-ci call. |
| `--only-local` | `:199` | **ctest** `-L '^local-only$'`. |
| `--shard i/K` (est-balanced) | `:263-269`, `:576-595` | **dropped.** No caller but its own self-test (`test-runner-selftest.sh:430-450`) and a comment in `profile-run.sh:26`. CI no longer shards. |
| LPT ordering | `:598-630` | **ctest** already schedules by `COST` (its own comment says so, `:616-619`). It orders only `--list` output. Dropped. |
| est warning for a hand-picked `--timeout` | `:631-689` (the non-`--ci` arm) | **dropped**; `gate.check-test-est` is the authority. |
| `-j` default `suite_cpu_slots` | `:293` | **stays** (one line; a preset cannot compute `nproc*2`). |
| pool decision: `--pool` pre-check, `_pool_decide` | `:315-331`, `:706-747`, `:858` | **registration.** `AXL_IT_POOL=auto|1|PATH|off` is decided there, and `integration.pool` prints the reason (`cmake/AxlIntegrationTests.cmake.in:722-815`). The wrapper's copy exists to print a line the fixture already prints. `--pool` maps to `AXL_IT_POOL=1`, whose failed pool check fails the fixture and every dependent. |
| log dir: mark, prune to 20 | `:776-795` | **stays** (retention is not ctest's). |
| scrub inherited run settings (`cts_inherited`) | `:803-806` | **stays** (shared with verify.sh). |
| one run per tree; reconfigure with the pinned CMake; temp base; signals take ctest down; reap stray guests | `:749-775`, `:858-886`, `:903-931` | **stays.** ctest cannot refuse a second ctest in its tree, cannot redo a tree configured by another cmake, and kills only its direct child. This is the part neither tool can do. |
| `AXL_PREP_TESTS`: the prep builds the SELECTION's fixtures | `:894` | **stays.** A fixture cannot learn which other tests were selected. |
| render JUnit; PARTIAL banners; totals; exit 3 for UNJUDGED | `:933-1020` | **stays**, in `ctest-report.py`, generalised to pytest names (§4.2.3). |

### 2.3 What verify.sh does today

| does | where | instead |
|---|---|---|
| jobs `x64 aa64 lint gates imggates qloop docs`, `--only` | `scripts/verify.sh:149`, `:218-247` | **labels.** The job is a label the registration gives (§4.2.2); the wrapper selects by label. |
| `select_tests`: a jq program over each tree's listing, which also decides pooled units against one-boot | `:502-565` | **registration.** The pool verdict is the registration's already (`:440-453` says so). Today it is read back by jq looking for `guest_unit_` in `RESOURCE_GROUPS`. A `verify:x64` label on whichever form the registration chose says the same thing directly. |
| `--apps`: validate against `test-axl.sh --list-apps`, run `unit.<App>` | `:323-386`, `:601-644` | **stays as a list** (`unit.<App>` names); validation against the listing. |
| `--affected`: union of the selector's `unit` lines | `:254-320` | **selector** emits names; widened to the one command (§4.6). |
| two trees at once, then qloop alone | `:746-758` | **stays.** Two ctest processes cannot coordinate, and qloop's quiet slot is the point (`:122-134`). |
| `-j (nproc+4)/2` plus `--test-load` | `:581-594` | stayed until 2026-12-02; now `-j nproc` and no gate (`AXL-CI-Release-Speed-Design.md` §15.5). |
| scales: `AXL_UNIT_TIMEOUT_SCALE`, `AXL_UNIT_BUDGET_SCALE`, `AXL_UNIT_NO_WRITE` | `:463-497` | **stays.** They depend on what else this run starts, which only the wrapper knows. |
| stale-SDK refusal up front | `:646-705` | **stays.** The fixture would refuse too, but only after the other jobs' minutes. |
| the table, the cross-arch comparison, the qloop verdict | `:767-795`, `ctest-report.py verify` | **stays.** |

### 2.4 Slice 0's starting point

| item | today |
|---|---|
| the default socket, spelled six times | `cmake/AxlIntegrationTests.cmake.in:737-744`; `cmake/AxlPytest.cmake:144-158`; `run-integration.sh:215` and `:716`; `test/pool/axlpool/service.py:292-296` (`default_socket`, which axltest imports, `plugin.py:87`); `test/integration/test-observed-images.sh:239`. The self-tests build fake ones the same way (`test-runner-selftest.sh:1081`, `test-ctest-pool-resource.sh`, `test-gate-scoping-selftest.sh:461`). `units.py:46,52` is the SERVICE's own listen socket, which is a different thing and stays. |
| `AXL_POOL_CLI` | honoured in `run-qemu.sh` (`_rq_axlpool`, `:1782-1790`, plus `:2281`, `:2484`, `:2697`) and in `common-test.sh:420` (restore) only. Hardcoded `python3 -m axlpool` at `common-test.sh:299` (exec), `:2062` (qmp), `:2094` and `:2575` (type), `:2128` and `:2183` (console); `lib/qmp-lib.sh:16`; `lib/pool-or-boot.sh:81` (lease); `lib/pool-check.sh:37` (status); `scripts/qloop-verdict.sh:111` (settle) |
| class options | `class_env` reads `classes.toml` only (`test/pool/axlpool/client.py:693-704`), from axltest (`guest.py:207`) and the CLI lease (`client.py:767-770`) |
| resource spec | computed from `classes.toml` (`__main__.py:943-957`), asked FIRST in the registration, before the socket is known (`AxlIntegrationTests.cmake.in:73-85` against `:737-744`) |
| code identity | asked once per run for the bash tests (`AxlIntegrationTests.cmake.in:850-875`; `pool-or-boot.sh:66-71` adds `--expect-code`). The pytest tests are not told it: `AxlPytest.cmake:171-176` sets no `AXL_POOL_CODE_ID`, and `_pool_code` is computed only when `_pool_mode` is set, which a pytest run on the default socket need not have. |

## 3. Prior art, judged against these constraints

The constraints:
- the code under test runs in a UEFI guest, not in the test process;
- the dependency that matters is an image's BYTES (selection design §2-3);
- one CTest registration per arch tree;
- the shared box, so CPU per test matters;
- a false cache hit is worse than any miss.

| implementation | what it offers | verdict here | the mechanism borrowed |
|---|---|---|---|
| **Bazel** `bazel test` with an affected-targets tool (bazel-diff, target-determinator) | the target graph hashed at two revisions, giving the affected targets; test results cached by the action key, which includes the test runner, the toolchain and the declared `--test_env` | **Not adopted.** It means a Bazel build, and its graph sees `libaxl.a` as a dependency of everything, the blind spot selection §3 already measured. The image manifest filed by tree hash is our bazel-diff. | (1) **The runner is part of the key**: the axltest package, the pytest version and the interpreter (§4.3). (2) **An env allowlist** in the key, as `--test_env`. Only variables that change what a test does are in it (`AXL_POOL_CLI`, `AXL_IT_POOL_AGENT`, `AXL_SHELL_LAUNCHER`), never the run's log dirs. |
| **pytest-testmon** | coverage per test, a fingerprint per test recorded in `.testmondata` (SQLite), the tests whose covered blocks changed re-selected, an environment fingerprint, and "no data: run it" | **Not adopted** as the selector. Host-side coverage sees the test's Python, never the guest, and coverage tracing costs CPU on every run. The image bytes are already our coverage at no runtime cost (selection §3). | (1) **Observed host-side dependencies, but from the import system** rather than coverage: `sys.modules` at session end gives every tree file the run loaded, exactly. (2) **Its environment fingerprint** (python, pytest, plugin versions) in the cache key. (3) Its known blind spot, data files read with `open()`, closed with a Python **audit hook** (PEP 578 `open` and `subprocess.Popen` events). This is also Go's test cache, which records the files and env vars a test reads (`lib/test-cache.sh` already takes Go's shape). |
| **Nx `affected` / Turborepo** | a project graph; per-task `inputs` globs; `globalDependencies` that invalidate every task; `--base`/`--head`; cached logs replayed on a hit | **Not adopted**: package granularity is too coarse, and the library is one package (selection §3). | (1) **Inputs per task type**: a framework edit selects the pytest tests, not every bash test. That is Turbo's task `inputs` against `globalDependencies` (§4.1.4). (2) **Log replay**: a CACHED test names the log of the green run it stands on, so a reader can see what was proven (§4.3.5). |
| **CTest** itself: `LABELS`/`-L`, `--tests-from-file` (3.29+), `--rerun-failed`, `FIXTURES_*`, `RESOURCE_GROUPS`, `COST`, presets | already the run layer of both wrappers | **Adopted as the whole execution layer.** | (1) **A dynamic selection is `--tests-from-file`, a static group is a label.** Labels are fixed at registration, so expressing "affected by this diff" as a label would rewrite the registration on every change and defeat its cache. (2) **`--rerun-failed`** exposed as-is (`run-integration.sh --rerun-failed`): ctest keeps `Testing/Temporary/LastTestsFailed.log` per tree, so nothing new is stored. (3) **Presets for modes.** `--ci` is `--preset x64-ci`, so the wrapper keeps no copy of a mode. |

## 4. Design

### 4.1 (a) Selection: change → affected CTest tests, one mechanism

#### 4.1.1 The universe is the tree's CTest listing

`affected-tests.py` stops globbing. Its universe is the arch tree's own
registration: `ctest --test-dir build/<arch>-debug -N --show-only=json-v1`.
That holds both bash forms (`integration.*`), both pytest forms (`pytest.*`),
the unit binaries (`unit.*`, `unit-mp.*`) and the gates, each with its labels.
Arch filtering, `local-only` and the registration's own refusals then come
from the one place that decides them. The listing runs both cached
registrations (discover.sh's and pytest's collect-only), so it costs a few
seconds on a warm tree. Like the build, it is a step the selector takes before
it judges. A listing that fails is exit 2, as a failed build is today
(`affected-tests.py:155-158`).

#### 4.1.2 Each test kind's record and backstop

| CTest test | selected when | record | static backstop |
|---|---|---|---|
| `unit.<App>`, `unit-mp.<App>` | `AxlTest<App>.efi` changed, or the unit runner or a file it names changed | the image itself | unchanged (`affected-tests.py:247-253`) |
| `integration.<t>` | unchanged: image, own input, `*`, `?`, `@sdk` | `.test-observed/<t>.sh@<A>.txt` | `test-images.py`, unchanged |
| `pytest.<file>::<node>` | an image its RECORD names changed; or `?` (no current record) and any image changed; or its file changed | **new: per node**, `.test-observed/pytest/<node-id>@<A>.txt` (§4.1.3) | the images named literally in the `.py` file (`named_images`, as for a script), the products of its `builds()` goals (`lib/build-products.sh`'s goal reader), and `tools/agent.efi` when it has a `guest()` marker |
| `pytest.<file>` (bundle) | any of its nodes is selected | the union of its nodes | the same |
| `pytest.harness/<file>` | any framework file changed (§4.1.4), or its own file | none needed | none needed |

A node record's header is `# script <sha256 of the .py file>`, as a
script's is (`observed-images.py:97`). An edit to the file makes every node
in it unknown again. That is right: the parameter table may have changed.

**Bundle collapse.** When every node of a file is selected, the selector
emits the bundle (`pytest.<file>`) instead of its nodes. A bundle costs 1.9 s
against 18 x 0.57 s per test (framework §7, §6.3). This is the "bundled for
a full run, per test for a selection" rule, applied per file.

Rulings (S7):
- **The static backstop does not join a recorded node's set.** A test file
  names every image any of its nodes uses, so unioning it would select every
  node for any of them and erase the per-node precision this step exists
  for. With no current record a node is `?`, which already selects it on any
  image change, so the static read cannot add to that either. The one static
  input kept is `tools/agent.efi` for every guest node (by its `guest:`
  label): no record holds it, since it is not staged.
- **The framework is every path under `py/` that is no registered test file
  and no `*.md`** -- the listed files plus a helper module or a data file a
  test reads, which the narrower list would have missed. Over-selection is
  the safe direction; the cost is 18 cheap tests.
- **`--format=legacy` stays bash-only.** Both front ends refuse a line they
  do not speak (`run-integration.sh:510-513`), so a pytest line there would
  turn every image change into a refusal. Until S8 and S12,
  `run-integration.sh --affected` still reports no pytest test; the
  selector's `--format=ctest` is what names them.
- A registered `pytest.discovery-failed` or `integration.discovery-failed` is
  exit 2 (that half of the universe cannot be seen -- the glob this replaced
  could not fail that way); a registered `pytest.unavailable` is selected
  whenever a pytest test would be, so the run says why none ran.
- **A framework change also selects the bash tests that run the framework's
  code** -- whose script, comments stripped, names `test/integration/py`
  (test-check-test-est.sh imports axltest, test-pool-default-socket.sh runs
  python there, test-ci-plan.sh reads its pytest.ini). Nothing else saw
  them: `_tc_harness_files` holds no `py/` path.
- **A node that staged a file no image of the tree matches is not recorded**
  (S7 review): an image rebuilt since, or a data file -- no record can name
  a non-image, so an edit to that fixture would have selected nothing. The
  node stays `?`.
- The universe change was proven by the superset check: on both real trees
  the listing's `integration.test-*` tests are exactly the glob's under the
  arch rule (408 on x64, 169 on aa64, 2026-11-24), and on each synthetic
  change the fixture's bash selection is the legacy one, name for name.

#### 4.1.3 Per-node observed records

Two changes in axltest. They are the only way a case can be selected alone.

1. **Attribute by lease, not by send.** `Guest` keeps, per lease, the set of
   `(sha256, source path)` it has staged so far (every `stage()` call,
   including the ones `guest.py:226-227` skips as unchanged, and every
   `put()`). When a node ends, the plugin credits it with the lease's whole
   set at that moment. On a per-test lease that is exact. In a bundle it
   over-credits a later node with an earlier node's images. That is the safe
   direction: over-selection costs time, under-selection is the failure.
2. **Record a node from its own green run**, whatever else the session
   selected. The rule "only a file run whole" (`plugin.py:634-636`) protects
   a FILE record from being a subset. A node's own run is the whole node, so
   it is not a subset of anything. The file record (the bundle's) keeps the
   whole-file rule. A node that skipped, failed, xfailed or was interrupted
   records nothing, as today.

The names follow `log_name` (`plugin.py:384-386`), with `/` turned into `.`,
under a `pytest/` subdirectory so a node id's brackets never meet a bash
glob over `.test-observed/*.txt`.

Ruling (S6): the lease's set holds every `stage()` (any file, not only
`.efi`: a staged file that is no image of the tree leaves the node
unrecorded, so `?`, the safe direction), by sha256 and the name it was staged
as. `put()` text is not in it: it comes from the test file, whose sha heads
the record, and the skip cache (S11) keys it separately. Measured on the
first real records: `tools/test_tools.py`'s `tools` fixture stages all eight
tools for every case, so every node records all eight images and one tool's
change selects the whole file (then the bundle). Per-case precision there
needs the fixture to stage only the case's tool -- a change to the test, not
the framework, left to the owner.

Ruling (S8): done, at the owner's request. Each case stages only the tools
it and the rows it requires run (`stage_for`); bundled, a tool an earlier case
staged is not sent again (`Guest.stage`'s unchanged check), so the bundle still
takes one lease and sends each tool once. `harness/test_axltest.py` runs the
REAL file over the fake pool: every node's record names its own tool alone,
and `affected-tests.py`'s `select_pytest` over those records takes a
`grep.efi` change to grep's cases only.

Ruling (S6 review): what a subprocess stages on the lease (run-qemu.sh,
`axlpool exec`, given `Guest.env`) is observed through `AXL_STAGE_OBSERVE`,
a per-lease file merged into the credit; a node that took no lease records
nothing (unknown, so `?`), since nothing observes what a host-only test reads;
and a staged `.efi` that no registry image matches leaves the node
unrecorded rather than recorded as a subset.

#### 4.1.4 What selects everything, and what selects only pytest

| path changed | selects | change from today |
|---|---|---|
| a bash harness file (`_tc_harness_files`: `scripts/`, `test/pool/`, `test/integration/lib/`, the top level of `test/integration/` except test scripts) | **everything**: units, bash, pytest | pytest is now included explicitly. It imports `test/pool/axlpool` and `lib/axl_agent.py`, and runs `scripts/observed-images.py`. |
| the build system (`cmake/`, any `CMakeLists.txt`, `CMakePresets.json`) | everything | unchanged (`affected-tests.py:64-68`) |
| a DELETED path under `scripts/` or `test/` | everything | unchanged |
| **the pytest framework**: `test/integration/py/axltest/**`, any `conftest.py`, `pytest.ini`, `requirements.txt` | **every `pytest.*` test** (both forms and the harness tests), no bash test, no unit | **new**: today this selects nothing (§2.1) |
| a pytest test file | every node of it, through the bundle | **new** |
| a DELETED path under `test/integration/py/` | every `pytest.*` test | **new** |

The framework set is a glob, as `_tc_harness_files` is, so a new framework
module is covered the day it is added. The pytest harness is NOT narrowed to
the modules a session actually loaded. That is the phase-4 narrowing, which
the selection design defers until there is a track record (§5 there).
Open question Q3.

#### 4.1.5 The output: CTest names

`affected-tests.py --format=ctest` prints one CTest test name per line, with
`-v` adding `  because <reason>` as now. The old `unit X` / `test Y` form
stays until both wrappers have moved (step S8, S12), then goes. Exit codes are
unchanged: 0 judged (empty = nothing reached), 3 no base manifest, 2 could not
judge. The wrapper writes the list to `--tests-from-file`. It never maps,
filters or reorders. A name that is not in the listing is the selector's
error, and the wrapper refuses it (exit 2), as today
(`run-integration.sh:518-522`).

`which-gates.sh --porcelain` gains `ctest=<arch>:<name>` lines for its
covering tests (bash and pytest), so `--for` is the same list-writing. Its
pytest prose block (then `which-gates.sh:473-513`) is replaced by the one command
(§4.6).

Rulings (S9):
- The names come from each arch tree's own listing (`ctest -N`, the pool
  off, a JUnit file of its own), asked only when a path can reach a test (a
  covering file, `tools/`, `src/`, `py/`, `cmake/AxlPytest.cmake`). A bash
  covering test is `integration.<script>` where that tree lists it. The
  pytest tests a path reaches are read off the listing's labels: a tool's
  `tool:<t>` cases; a `src/<m>` file every `tool:*` case and `module:<m>`
  (static: image routing is `--affected`'s); a registered test file its own
  name; anything else under `py/` but prose, or `cmake/AxlPytest.cmake`,
  every pytest test. A file all of whose cases are reached is its bundle.
- A tree that cannot be listed is `unlisted=<ARCH> (<why>)`, and `--for` on
  that arch refuses: an unknown, never "none".
- (S9 review) The pool agent (`tools/agent*`) reaches every `guest:` case,
  as the selector's agent rule; `include/axl/` and `deps/` reach every tool
  case like `src/`; the build system (`cmake/`, a `CMakeLists.txt`) every
  pytest test. A tree whose pytest registration failed is `unlisted=` for a
  path that can reach one; `pytest.unavailable` is named. Under `--ci`
  (bundles only) a selector's case runs as its bundle, once (`--for`,
  `--affected`). Not fixed: a tool built from several files
  (`tools/9p-common.c`) maps to a `tool:` label that does not exist; no
  pytest test has such a tool today.
- Until S12 the prose names the pytest tests as one
  `run-integration.sh --only='...'` per arch, not the one command (§4.6),
  which does not exist yet. The framework edit does not add the bash tests
  that run py/ code (the selector's S7 rule); `--affected` covers those.

### 4.2 (b) The thin wrappers

#### 4.2.1 run-integration.sh: what remains

The shape, every path through it:

```
parse + refuse  ->  name the list (--only / --for / --affected / --rerun-failed / the whole label)
                ->  validate against the listing  ->  ONE ctest call on the tree
                ->  ctest-report.py runner  ->  exit 0 | 1 | 2 | 3
```

Every current flag:

| flag | becomes |
|---|---|
| `--arch` | kept; picks `build/<arch>-debug` |
| `--timeout S` | kept; `AXL_IT_TIMEOUT=S` |
| `-jN` | kept; `-j N`, default `suite_cpu_slots` |
| `--list` | kept; the selected names from the listing (CTest names, not paths) |
| `--only a,b` | kept; bash names (`a` or `a.sh`) and pytest names (`pytest.<file>` or `pytest.<file>::<node>`), validated against the listing |
| `--for paths` | kept; `which-gates.sh --porcelain` `ctest=` lines |
| `--affected[=REF]` | kept; `affected-tests.py --format=ctest` |
| `--ci` | kept; `check-test-est.py && ctest --preset x64-ci` (the line CI runs), with the tree and logs handled as for any run. Refused on AARCH64 as today. |
| `--only-local` | kept; `-L '^local-only$'` |
| `--shard i/K` | **dropped** (no caller, §2.2), with its self-test cases |
| `--logdir DIR` | kept |
| `--no-build` | kept; `RUN_NO_BUILD=1` |
| `--no-cache` | kept; `AXL_IT_CACHE=0`, which now turns off the pytest cache too (§4.3) |
| `--cache` | **dropped** (a documented no-op, `:200-202`) |
| `--pool`, `--pool=SOCK`, `--no-pool` | kept; `AXL_IT_POOL=1`, `=SOCK`, `=off`. The wrapper's own pool check goes. The `integration.pool` fixture prints the reason and fails when asked for a pool it cannot get. |
| `--print-ctest` | kept |
| `--check-est` | kept as the refusal that names its successor |
| **`--rerun-failed`** | **new**; `ctest --rerun-failed` on the tree |
| `RUN_INTEGRATION_DIR`, `RUN_PROJECT_DIR`, `RUN_TEST_CACHE_DIR`, `AXL_WHICH_GATES`, `AXL_AFFECTED_TESTS` | kept (self-test seams) |

The pytest tests ride the same call: a list may hold `integration.*` and
`pytest.*` names together, and `AXL_PREP_TESTS` names the bash ones. The
pytest prep already builds the union of `builds()` goals (`AxlPytest.cmake:213-220`).

Rulings (S8):
- **The universe is two listings**: the tree's (`TREE_ALL`: is it a test at
  all) and the run's (the same, or `ctest --preset x64-ci -N` under `--ci`,
  narrowed to `local-only` under `--only-local`). A name outside the first is
  refused; inside it but outside the second it is dropped and said. Both are
  read with `AXL_IT_POOL=off`: a listing must ask no service, and the names
  do not depend on the pool. For a real run the listing comes after the
  one-run-per-tree check and the reconfigure, so a refusal of a name can no
  longer precede them.
- **The whole label is `integration`**: every bash test and each pytest
  file's bundle (the per-test `case` form is not labelled `integration`).
  `--list` prints CTest names, in the listing's order (LPT went).
- **`--only`** takes a bash test by script name (`a`, `a.sh`, a path) and a
  pytest test by CTest name; `integration.<a>` is refused, so one spelling
  per kind. A comma inside a node id's `[brackets]` belongs to the id.
- **`--ci` refuses `--timeout`** (and `--only-local`): the preset's
  environment overrides the caller's, so `--ci --timeout 7` would silently
  run at 240 s. `--print-ctest` adds `ctest-check:` (the gate it runs first)
  and `ctest-cwd:` (the preset is read from the checkout) for `--ci`.
- **No flag is `AXL_IT_POOL=auto` always**, with no socket probe; `--pool` is
  `AXL_IT_POOL=1`. Since the wrapper no longer says why a run is booted, the
  registration says `pool: none (no service at ...)` when `auto` is asked for
  BY NAME (a preset's `AXL_IT_POOL_DEFAULT` stays silent, as before), and
  `ctest-report.py runner` prints the passing `integration.pool` check's line
  (`integration: pool: ...`). verify.sh passes `AXL_IT_POOL=auto` too, so its
  units row now shows that line instead of its own "no pool service" words.
  `test-pool-default-socket.sh` reads the runner's `--pool` socket back
  through the registration.
- **`--rerun-failed` is translated, not passed through**: the wrapper reads
  `Testing/Temporary/LastTestsFailed.log` and runs those names through
  `--tests-from-file`, so the report's `--expect` and the prep see them; it
  keeps the integration and pytest tests, skips fixtures (they come back with
  their tests) and names the rest (a verify.sh run's units). ctest rewrites
  that record only when a run fails something: a green run leaves the last
  failures, which then rerun, and pass, again. Every ctest run on the tree
  writes it -- verify.sh's, and a self-test's stub runs too (the runner
  self-test puts the developer's record back). Under `--ci`, failures that
  are all outside the run are a refusal, as for `--affected`.
- (S8 review) A listing passes `--output-junit /dev/null`: the x64-ci preset
  names a JUnit file, and a `--ci --list` overwrote the tree's last report.
  `--only` refuses a list of only commas and `integration.<a>`; `--timeout`
  must be a number; a selection flag given twice is refused. `--ci` prints
  the est gate's output (its WARN lines) before the run.
- **`--for` still reads `cover=`** in S8; S9 moves it to `ctest=`, which is
  what lets it name pytest tests. A covering file is matched by name, as the
  registration names a script: a helper or self-test matches nothing.
- `AXL_SHELL_LAUNCHER=1` is no longer exported: the registration's default
  is the same value.

#### 4.2.2 verify.sh: what remains

- **Jobs become labels.** The registration adds a `verify:<job>` label:
  - `verify:x64` / `verify:aa64` on `unit.<App>`, `unit-mp.*` and
    `unit.inventory` when it pools the units, else on `unit.one-boot`;
  - `verify:lint` on `gate.lint`;
  - `verify:gates` on each source `gate.check-*`;
  - `verify:imggates` on each `artifact` gate;
  - `verify:docs` on `gate.docs`;
  - `verify:qloop` on `gate.qloop`.

  `select_tests`' jq (`verify.sh:502-565`) becomes `-L '^verify:(x64|lint|...)$'`.
  The decision does not move: the registration made it already, and verify
  read it back from `RESOURCE_GROUPS` (`:524-539`). Now it is stated.
- `--apps` and `--affected` write lists of names. Validating against
  `test-axl.sh --list-apps` and its skip list stays (`verify.sh:323-386`).
- Two trees concurrently, qloop alone after, the `-j` per tree, the scales,
  the stale-SDK refusal and the table all stay (§2.3).

Rulings (S12):
- **Labels name the jobs; the selection file stays.** verify.sh still runs
  ctest with `--tests-from-file`, filled from the listing by LABEL
  (`verify:<job>`) rather than by name -- so the `--print-ctest` argv is
  byte-identical (the golden matrix, pinned first) and `--apps` and
  `--affected` remain lists. `-L` would have changed every argv for no
  gain. The golden matrix holds each job set's environment and argv
  exactly, and its selection to the pre-S12 rule, kept in the self-test as
  the second answer.
- In ctest's script mode a second `set_tests_properties(... LABELS ...)`
  ADDS to the first: the gate macro sets its labels once per kind, and the
  unit job's label is added where the pool decision is made (`unit.<App>`
  and `unit.inventory` when pooled; `unit.one-boot` otherwise; `unit-mp.*`
  always).
- **The tests job** (`tests`, not `integration`: the table's columns are as
  wide as the longest job name) is the integration and pytest tests
  `--affected` selects, run in their own tree's ctest call and judged as the
  runner judges them (`ctest-report.py`'s `judge()`, now shared): a failure
  names each (an aa64 one as such); an UNJUDGED one is run again alone once the
  trees and qloop have ended (2026-12-02), and still UNJUDGED makes it exit 3;
  green counts them. It exists only under `--affected` (`--only=tests`
  without it is refused) and is never "not run" in a full run's banner.
- **`--affected` runs on the pool** (`AXL_IT_POOL`, as a full run): its tests
  are pooled, and a pooled tree then leases the affected unit binaries too.
  `--apps` alone stays booted, as before.
- The one command asks `which-gates.sh --porcelain [REF]` for the jobs; x64
  and aa64 are the selector's to keep (no unit binary reached: dropped,
  said), and `tests` is kept when it names any. which-gates or the selector
  that cannot judge is exit 2. A change that reaches nothing verify runs is
  said and exits 0.
- verify reads the selector's `--format=ctest` now; `unit-mp.<App>` follows
  its unit binary (verify selects it by name), so the selector's line for it
  is not a second list. The legacy format has no reader left; removing it
  from `affected-tests.py` is a follow-up, not done here.
- (cosmetic, folded in) `lib/pool-check.sh` names the service neutrally:
  `pool: service <id> on <socket>, agents: ...`, whatever CLI answered.
- (S12 review) `which-gates.sh` counts untracked, not-ignored files as part
  of the change (as `affected-tests.py` does): the one command routes its
  gate and docs jobs from that list, and a new doc or script reached
  nothing. `--only=tests --affected` runs the tests alone (a reached unit
  binary is not a stray `--apps`) and says when none was reached; `--no-docs`
  holds in the one command, said; the tests row is told the names verify
  asked each tree for, so one ctest never ran reads NOT RUN, not one fewer
  green; two UNJUDGED jobs are both named in the verdict; `unit.list-failed`
  and `unit-mp.list-failed` carry the unit job's label, so a listing that
  failed fails the job; the stale-stage refusal's suggestion keeps
  `--affected`.

#### 4.2.3 The verdicts survive

| verdict | how it survives |
|---|---|
| **UNJUDGED** (bash) | untouched: `run-one.sh` exits 77 with an `UNJUDGED:` line, `ctest-report.py` tells it from a SKIP (`ctest-report.py:206-208`), the runner exits 3. |
| **UNJUDGED** (pytest) | added, for the tests phase 3 ports (net latency): `axltest.unjudged(reason)` skips with `UNJUDGED: <reason>`, the plugin's `--axl-retry` retries it like a failure, and the session exits 77 with the line when no attempt judged. That is `run-one.sh`'s rule (`run-one.sh:33-41`). |
| **result lines** | the plugin prints one `  <ctest-name> PASS|FAIL|SKIP|UNJUDGED|CACHED <n>s` line per CTest test at session end. `ctest-report.py`'s `RESULT_LINE` and `script_name` take any CTest name, not only `*.sh` (`:82`, `:133-135`). Exact-string tests pin both (test-first, bucket B). |
| **the ratchet** | untouched. `unit.ratchet` is a `FIXTURES_CLEANUP` of every unit test (`AxlIntegrationTests.cmake.in:429`), so a list naming `unit.X` brings it. A whole x64 run writes the floors, a partial run holds each binary to its own floor (selection §4.6). `AXL_UNIT_NO_WRITE=1` for any list (as for `--apps`, `verify.sh:495`). |
| **the budget** | untouched; judged on a whole `unit.one-boot` run only, with the wrapper's scales. |
| **qloop** | untouched: its own third ctest call, alone, after both trees. Under `--affected` it runs when `which-gates.sh` routes the change there (`want_qloop`, `which-gates.sh:178`, `:211-222`). |
| **PARTIAL banners** | kept, and printed from the selection's provenance (`--for`, `--affected`, `--only`, `--rerun-failed`, cached count). |

Rulings (S5):
- A bundle prints ONE line counting its tests: FAIL `(F of N failed: <ids>)`
  with each failure's excerpt, else UNJUDGED `(U of N unjudged; UNJUDGED:
  <first why>)` -- a bundle with any UNJUDGED test and no failure exits 77,
  not green -- else SKIP when every test skipped, else PASS `(P passed[, S
  skipped])`.
- A judged FAIL stands over a retry that only skipped, and an UNJUDGED attempt
  before a plain skip stays UNJUDGED (`run-one.sh`'s rule); the attempt that
  stands is the one pytest reports, so its exit and the line agree.
- The framework's own file is registered `--axl-bundle`: it is one CTest test,
  so it prints one line under its CTest name.
- `pytest.unavailable` and `pytest.discovery-failed` print a result line too,
  and `release-suite.sh` re-runs a pytest UNJUDGED test by its escaped CTest
  name.

#### 4.2.4 The refactor's safety net

Both wrappers already print their exact ctest calls (`--print-ctest`), and
the self-tests pin the translation through it (`run-integration.sh:28-32`).
Before step S8 and step S12, capture the `--print-ctest` output for each
current flag combination as exact strings in the self-tests. After the
refactor, each must be unchanged, or changed only where this section says,
with that changed line pinned. This is bucket C (test-protected), and it
needs no guest.

### 4.3 (c) The Python skip cache

#### 4.3.1 Where it decides, and what a hit looks like

In the plugin, after collection and arch/label deselection, before any lease.
A test whose key matches is deselected and counted as cached. The plugin
prints `  <ctest-name> CACHED 0s (inputs identical to its last green run:
<log>)` and appends the name to `$AXL_PYTEST_LOGDIR/_cached.txt`, the file
`run-one.sh` appends to (`run-one.sh:375-378`). The runner's existing PARTIAL
banner then counts pytest hits too. A session whose every test was cached
exits 0, not pytest's 5.

A bundle is all or nothing. It is fresh only when its own key matches, and
then it runs nothing. Otherwise it runs every node, so its file record stays
a whole-file record.

#### 4.3.2 The key

One sha256 over sorted lines. Each component, and why it is there:

| component | why |
|---|---|
| `version=1` | a change to the key's own computation invalidates every key (the computation lives in `axltest/cache.py`, which the next line also covers) |
| the CTest name, the arch, `mode=pool|host` | a per-test run and a bundle are different tests; X64 and AARCH64 never share; a host-only test has no pool part |
| the test `.py` file, every `conftest.py` from the pytest root down to it, `pytest.ini` | the test's own definition |
| **every file under `test/integration/py/axltest/`** (a glob) | the framework is the runner. This is Bazel's runner-in-key. |
| **every tree file the session imported** (`sys.modules`, filtered to the checkout), recorded at commit and re-hashed at decision | `test/pool/axlpool/*`, `lib/axl_agent.py`, `scripts/observed-images.py`, and whatever they import next year, observed rather than listed (testmon's idea, from the import system) |
| `test/pool/classes.toml`, `requirements.txt` | read, not imported |
| python's version, pytest's version, the loaded plugins' names and versions | testmon's environment fingerprint |
| **every staged input**, by source path and sha256: each `stage()` source (each `put()`'s bytes are recorded, not keyed: Rulings (S11)) | what the guest was given |
| **every tree file opened for reading** during the session (an audit hook on `open`), outside the store, log and `__pycache__` directories | a data file a test reads without staging it: testmon's blind spot, Go's `testlog` |
| **the pool's code identity** (§4.4) | the service that ran the leases |
| **the agent's sha256** for the arch: from the session's `hello` (`PoolClient.agents`, `client.py:87`) -- always, since a pytest lease never passes `--agent tree` (Rulings (S11)) | the guest-side half of the channel. The bash pooled key does not cover it; this one does. |
| for every class argument that names an existing file (a firmware image), that file's sha256 (the options themselves are recorded: Rulings (S11)) | the machine the test ran on |
| the env allowlist: `AXL_POOL_CLI`, `AXL_IT_POOL_AGENT`, `AXL_SHELL_LAUNCHER` | Bazel's `--test_env`: only what changes behaviour |

**Subprocesses.** The audit hook also sees `subprocess.Popen`, `os.exec*`,
`os.posix_spawn` and `os.system`. If a test spawns a file under the checkout,
that file and the whole bash harness digest (`_tc_harness_files`, asked of
`lib/test-cache.sh`, never copied) join its key. That over-covers, which is
the safe direction. A host binary is the host environment, which is not
covered, exactly as the bash cache states (`lib/test-cache.sh:64-67`).

**What makes a test uncacheable** (it runs every time, and the log says why):
- a write under the lease's share by any path other than `stage()`/`put()`
  (the audit hook sees the open in write mode);
- an `open` the hook could not resolve to a path;
- a run with no code identity to key on (the service reports none);
- any lease whose code differs from the decision's (§4.4).

#### 4.3.3 Where it lives

`test/integration/.test-cache/`, the bash cache's directory. That keeps one
`--no-cache`, one `AXL_IT_CACHE=0` (the x64-ci preset already sets it) and one
`AXL_IT_CACHE_DIR`. The files are `pytest/<log_name>@<ARCH>@<mode>.json`, each
holding the key and the recorded input list. The registration passes the
directory as `AXL_PYTEST_CACHE`, set and empty when the cache is off. A bare
`pytest` by hand has the cache OFF unless `--axl-cache` is given (Q4).

#### 4.3.4 Invalidation

- **Committed only after a green final attempt**, and only from an
  uninterrupted session, as `cache_commit` (`test-cache.sh:302-308`).
- **Deleted on any other outcome** (fail, error, xfail, UNJUDGED, a SKIP after
  it ran), as `cache_invalidate`.
- **A miss is anything at all**: a recorded input missing or changed, the
  framework glob changed, the import set changed, a different code or agent.
  The key is recomputed in full; there is no partial reuse.
- **No guessing.** A component that cannot be computed (a read error, no pool
  answer for a pooled test) leaves no key, so the test runs. This is the bash
  cache's rule (`test-cache.sh:222-225`).

#### 4.3.5 Log replay

The green run's log is copied beside its key, and a CACHED line names that
copy (Rulings (S11): a copy, not run-log retention). So "CACHED" always points
at the evidence. (Turborepo replays the log; pointing at it costs nothing.)

#### 4.3.6 Proving it cannot false-hit

For each key component, one harness test (`harness/test_axltest.py`, a fake
pool and a stand-in transport):
1. the second run is CACHED;
2. changing only that component makes it run.

Then `scripts/sabotage.sh --expect-fail` drops each component from
`axltest/cache.py` in turn, and the harness test must fail. Every component
gets a test that can fail.

Rulings (S11):
- **The key is only what can move.** A key is made BEFORE the test runs, so
  a component replayed from the record cannot change it: `put()` bytes and
  the class environment the lease gave are RECORDED (evidence), not keyed. A
  put's text comes from the test file, the imports and the files read (all
  keyed); a put of host state is host state, uncovered as in bash. The class
  environment is the service's, a function of its code (keyed) and of
  `classes.toml` (keyed as data); the files a class argument names are keyed
  by content. axlvmpool's code identity must therefore cover its class
  configuration -- said to it with the S11 change list.
- **Each file is keyed by ONE component.** An open or import of a file
  another component already keys (the test file, its conftests, the ini,
  the framework, the data files) is not recorded again, so dropping any one
  component is a change the harness can see (four sabotages were undetected
  while the audit hook's `opened` set doubled them).
- **`name`, `arch` and `mode` are the key file's ADDRESS** as well as lines
  in it. `mode` follows from the test file (its `guest()` marker), so a mode
  change is a file change; the arch's sabotage removes both its line and its
  address. Not separately proven: `name` (a bundle and its node differ by
  `nodes=` too).
- **A pytest lease does not pass `--agent tree`** (`Guest.lease` never did),
  so the key takes the service's agent sha256 from the decision's ONE
  `hello`, always; `AXL_IT_POOL_AGENT` is keyed as an allowlisted variable. A
  lease reporting another agent is uncached, as one from other code is.
- **The decision is one `hello`**, after collection and AFTER the build (a
  bare pytest builds its `builds()` goals in `pytest_collection_finish`: a
  decision before it would hash images the build then replaces). It also
  sets the run's decision code when the registration gave none, so every
  lease is held to the code the keys name.
- **Changed during the run is no key**: every observed input's (size,
  mtime) is taken when first seen (an open, a spawn; imports at the
  decision, later ones by mtime), a staged file's sha256 when staged, and the
  commit refuses any that differs, appeared or vanished -- the 300c63af rule
  extended to a file the test itself rewrites (it read A, left B: a key over
  B would name bytes it never ran on).
- **A subprocess that staged on the lease** (`AXL_STAGE_OBSERVE`) leaves the
  test uncached: the observe file gives a sha256 and a destination, no source
  to re-hash at the next decision.
- **Log replay is a copy, not retention.** The green run's log (with its
  result line) is copied beside the key as `<stem>.log`, and the CACHED line
  names that copy: the evidence then outlives run-log retention and a `/tmp`
  sweep, and `axl-run-retention.sh` needs no knowledge of the cache.
- **`AXL_PYTEST_CACHE` set and EMPTY is off even with `--axl-cache`**: the
  run said `--no-cache`. The harness tests unset it (an autouse fixture), so
  an inner session never inherits the outer CTest run's cache.
- The harness's `--harness` mode of `lib/test-cache.sh` prints
  `_tc_harness_files`: the pytest key asks it, never copies the glob.
- (S11 review) Six false hits the review reproduced, each now a harness
  test that fails on it: a module loaded from its WARM bytecode opens only
  the `.pyc` (its source is now recorded -- `scripts/observed-images.py`,
  spec-loaded by the plugin itself, was unkeyed); a read-write open (`r+`)
  is a read; a shell's `-c` command (`shell=True`, `bash -c`) is parsed for
  the files it names; a directory listed (`os.listdir`/`os.scandir`, which
  `glob` and the import system use) is keyed by its sorted names; an import
  the green run did not make is a miss (§4.3.4's "the import set changed");
  and the key names the code the service runs AT THE DECISION (one `hello`),
  so a pool restarted since ctest asked misses, as §4.4 says. The options
  that change a run (`-p`, `-o`, `-W`, `--axl-retry`, ...; not the
  selection, the logs or the pool) are a component (`args=`).
- (S11 review) **Every file the key hashes is refused at the commit when it
  changed after the session began** (mtime later than the session's start,
  or changed while hashed) -- not only what the hook observed: the ini, the
  framework, the data, the harness, a class's firmware. A key never names
  bytes the run may not have used.
- (S11 review) Defence in depth, said: a directory listing also covers a new
  file in a listed directory, so the import-set check and the `listed`
  component are sabotaged together; the staged-sha check and the
  changed-since rule likewise. Every other component and check is sabotaged
  alone.
- (S11 second review, of the fixes) A directory listing is held to the names
  it had when the run first listed it (a file added mid-run is no key); a
  shell `-c` command (any `sh`/`bash` flag cluster with `c`) is read only
  when it is one plain command -- a `cd`, an expansion, a `;`/`&&`/pipe or a
  redirection makes the test uncacheable, said; the run options are read
  from the PARSED options (`config.option`: the command line, the ini's
  addopts and `PYTEST_ADDOPTS` alike), not argv; a staged image is held to
  its stage-time sha256, not to the session's start (a bare pytest builds it
  after); the session's start is taken 2 ms early (the kernel's mtime clock
  lags by under 1 ms here); the sys.path directories the import system
  listed before the session are keyed as listings; a wider run's other test
  files are no "new import"; the run's own log file name is hashed past
  NAME_MAX too. An fd-based listing (`rmtree`'s) is ignored, not refused:
  the lease's mark directory is removed that way on every release. 41
  sabotages, all detected (the staged-sha check with the changed-since
  rule, and the import-set check with listings, are sabotaged in pairs:
  each pair's members overlap by design).
- (S11 review) The hook dispatches to every stacked Observer (a nested
  session no longer blinds the outer one); `quiet()` is per thread; a write
  failure of a key is "not cached", never an INTERNALERROR; a long node id's
  key file name is hashed under NAME_MAX; a stop (`-x`, an interrupt) drops
  the keys of the units that ran only. Not fixed: the run's own log file has
  the same NAME_MAX limit for a node id over ~250 bytes (`log_name`, older).
- Real check (2026-11-24, x64): `ctest -L module:tools` ran 18 tests in
  12.3 s; the second run was 18 CACHED in 1.7 s; one byte appended to
  `grep.efi` ran grep's 5 cases and kept the other 13 CACHED.

### 4.4 (d) Pinning a lease to the pool's code id

- **The registration tells the pytest tests the code.** `AxlPytest.cmake`
  adds `AXL_POOL_CODE_ID=<code>` to every guest test's `ENVIRONMENT`. The
  code is asked once for the socket the test will lease from (`_py_sock`),
  through the same query the bash tests use (`AxlIntegrationTests.cmake.in:857-866`).
  That query moves into one CMake function both call. No answer is set and
  EMPTY, so a stray variable cannot stand in (`:854-856`).
- **The session asks once.** At its first lease the plugin reads the
  service's `hello` code (`PoolClient.code`, `client.py:84-86`). If
  `AXL_POOL_CODE_ID` is set and differs, the session's decision code is the
  registration's, and every cache decision made from it misses.
- **Every lease is checked.** `Guest.lease()` records `pc.code` for each
  lease. A test is committed to the cache only when every lease it held
  reported the decision code.
- **A mismatch does not fail the test** (Q1). In bash a mismatch is a pool
  miss that boots (`client.py:741-744`, pool design §6.10). The pin exists to
  keep a pooled key from naming code its test did not run on, and here the
  cache commit enforces that directly. A pytest test has no booted fallback,
  so failing it would turn a routine pool restart (pool memory: "restart
  freely, not mid-lease") into red tests. The test runs, its verdict stands,
  and its log says `axltest: the pool's code changed during this run
  (<old12> -> <new12>): the verdict stands, not cached`.

Rulings (S10):
- The one query is a CMake function, `axl_pool_code(<out> <sock>)`, in the
  registration; `AxlPytest.cmake` reuses the run's answer when its tests
  lease from the run's pool socket, asks the user's service socket itself
  when the run is not pooled (and the socket exists), and sets it EMPTY with
  the pool off. Only guest tests (and bundles naming a class) carry it.
- "Every cache decision misses" is recorded now, ahead of S11's cache: the
  plugin keeps `RunState.uncached` (node id -> why), filled when a node ends
  on a lease whose code is not the decision's, or when there is no code to
  pin to (the decision empty: the registration had none, or a bare pytest's
  first lease reported none). S11 reads it before committing a key.
- The line is logged once per lease, on the lease's log target (the test's,
  or bundled the file's); the "no code" case says `axltest: no pool code
  identity to pin this run to: the verdict stands, not cached`.
- (S10 review) The query is bounded (`TIMEOUT 5`), asked only when the tree
  registers a pytest guest test, and not of a service the run's pool check
  already found unavailable. The harness pins a mid-run restart: the second
  lease of a bare pytest, from other code, is the only one said and uncached.

**The machine, not only the code (2026-11-26).** The code identity says
which pool service ran a test; it does not say what machine the test's
guest was. A class key covers that -- firmware, Shell, launcher, QEMU and
its ROMs -- and none of it is in the tree, so after a new firmware release
was installed on the host every pooled test read FRESH and was never run on
it (the old release's files stay on disk, unchanged, so a key over their
recorded paths still matched). The service answers `class-keys` (the key a
lease of each class would use now; axlvmpool serves the same request, from
its 34ef246) and both caches key on it:

- **bash:** the `integration.pool-keys` fixture asks once per run AFTER
  `integration.prep` -- the prep rebuilds the agent, which a class key
  covers, so a key asked at registration named the previous run's machine --
  and writes the answer to a file in the run's scratch
  (`lib/pool-keys.sh`; integration.tmp empties the scratch every run).
  `lib/test-cache.sh` adds a `pool_class=` line per class the test's header
  names (guest=, leases=). No answer is said in the run's report
  (`pool: no class keys (...)`) and leaves no file: every pooled test runs.
- **pytest:** the plugin asks on its decision `hello` connection, with the
  agent its leases name (`guest.LEASE_AGENT`); `axltest.cache` adds a
  `class-key` line per class a node leased, NoKey when it has none.
- **the commit:** a lease reports its guest's key (`AXL_POOL_CLASS_KEY`);
  a run whose lease was another machine than it decided under -- a service
  restarted or revalidated mid-run -- is not committed, and says so. The
  runner records every lease IT holds (lib/run-one.sh, in the lease's child),
  common-test.sh's pooled block every one a test enters; the leases a
  `leases=` test takes for itself under other names are not checked, nor a
  lease from a service that sends no key (axlvmpool from its 60d8e37 does).
  The check matters one way only: a run deciding under the new machine on a
  lease of the old one; the other way the next run's key misses anyway.

A firmware install moves a key only once the service re-derives it -- a
restart or `axlpool revalidate` (owner, 2026-11-26: no automatic
revalidate; axlvmpool's `status` warns when discovery would now pick other
firmware).

### 4.5 (e) Slice 0

> **Since the P7 cutover (2026-11-27)** the values below are axlvmpool's: the
> definition is `test/pool/poolclient/defaults.py`, `DEFAULT_SOCKET_REL =
> "axlvmpool/pool.sock"`; `AXL_POOL_CLI` unset runs `axlvmpool` (no binary:
> a pool miss, `AXLPOOL-MISS: no pool service: axlvmpool is not installed
> ...`, exit 77); the registration's `code` and `resource-spec` are `python3
> -m poolclient`. The Python service these sections name is deleted
> (`docs/AXL-Test-Guest-Pool-Design.md`, "The cutover"). The mechanisms are
> as written.

#### 4.5.1 One default socket definition

- **The definition** is a module with no imports beyond the stdlib:
  `test/pool/axlpool/defaults.py`, `DEFAULT_SOCKET_REL = "axlpool/pool.sock"`
  resolved against `$XDG_RUNTIME_DIR` (else `/run/user/<uid>`).
  `python3 -P test/pool/axlpool/defaults.py socket` prints it in ~20 ms
  without importing the package.
  - It lives beside the client, which survives P7 as axl-sdk's small client
    library (item 96).
  - `service.default_socket()` and the client import it.
- **The readers:**
  - axltest, through `pool_socket` (`plugin.py:365-373`);
  - both CMake includes, one `execute_process` in the shared pool block,
    which `AxlPytest.cmake` then reuses;
  - `run-integration.sh` (the `--pool` default; `_pool_decide` goes, §4.2.1);
  - `test-observed-images.sh`;
  - the self-tests that build fake sockets, through an `AXL_POOL_DEFAULT_SOCK`
    override the definition honours. A test points it at a temp directory
    instead of rebuilding the path.
- **The switch to axlvmpool** is then the one line `DEFAULT_SOCKET_REL =
  "axlvmpool/pool.sock"`, and rolling back is the same line reverted.
  `AXL_IT_POOL=PATH` stays the per-run override.
- **`axlpool serve` does not follow the switch** (ruling at implementation):
  its `--socket` default is `SERVICE_SOCKET_REL`, the axlpool service's own
  socket (its unit's `ListenStream`), not `DEFAULT_SOCKET_REL`. Otherwise a
  hand-started `axlpool serve` after the switch would bind axlvmpool's socket.
  `AXL_POOL_DEFAULT_SOCK` does not move it either; `serve --help` says so.
- **A bad override is a usage error where it is needed, and only there**: a
  relative `AXL_POOL_DEFAULT_SOCK` makes a CLI command that needs the default
  exit 2 naming it (a command given `--socket`, `help`, `units` run as
  before), and makes the registration register one failing
  `integration.bad-pool-default`.
- **A relative `AXL_POOL_CLI` with a slash is refused** (status 2, said) by
  the helper and leaves no skip-cache key: it would name a different file
  from each caller's directory. A bare command name is found on `PATH`.
- **The resource-spec step uses the same socket.** It moves below the socket's
  resolution, and stays above every `return()`
  (`AxlIntegrationTests.cmake.in:62-71` says why it must).
- **A census assertion** greps the tree for the literal `axlpool/pool.sock`
  outside `defaults.py` and `units.py`, and must find none. Its control plants
  one literal in a temp copy and must find it.

#### 4.5.2 AXL_POOL_CLI everywhere

- **One helper**, `axl_pool_cli ARGS...` in `scripts/axl-common.sh`: run
  `$AXL_POOL_CLI ARGS` when it is set, else `(cd <tree>/test/pool && exec
  python3 -m axlpool ARGS)`. It keeps the `exec` that makes python the
  signalled process (`common-test.sh:297-298`).
  - `run-qemu.sh`'s `_rq_axlpool` (`:1782-1790`) and its three inline copies
    become calls to it.
  - So do the six hardcoded `common-test.sh` sites, the restore at `:420`,
    `lib/qmp-lib.sh:16`, `lib/pool-check.sh:37`, `scripts/qloop-verdict.sh:111`
    and `lib/pool-or-boot.sh:81`'s lease.
  - The helper is the only spelling. The same census asserts no
    `python3 -m axlpool` outside it and the CMake includes, with a control.
- **The bash pooled cache key gains `pool_cli=<value>`**, plus the sha256 of
  the file it names (`test-cache.sh:271-275`). A different client is a
  different path through the harness.
- **For axlvmpool** (not a question for the owner): item 96's slice-4 list of
  CLI forms has no `lease`, `status` or `settle --socket`. `pool-or-boot.sh`
  passes `lease --socket S --tree T --class C --arch A [--agent tree]
  [--expect-code X] -- CMD`, and `pool-check.sh` runs `status --socket S`.
  Those forms must be added to slice 4's precondition, or `AXL_POOL_CLI` must
  not reach the lease. This document adds them to the list it sends.

#### 4.5.3 The lease reply's class_args and agent_latency

One function, `class_env_for(lease, tree, class, arch)`, used by both callers
(`guest.py:207`, `client.py:767`):
- `"class_args" in lease` and it is a list of strings: `AXL_POOL_CLASS_ARGS =
  "\n".join(list)`. An EMPTY list sets the variable EMPTY, which `run-qemu.sh`
  already reads as "the class has no options" (`run-qemu.sh:508`, `+set`).
  That is not the same as absent.
- `"agent_latency" in lease`: used as given.
- **Absent keys: derive from `classes.toml`, as today.** A key present with the
  wrong type is a `PoolError` (`bad-reply`), never a silent fallback.
- **`reset`** is in the reply too (added at implementation; axlvmpool sends
  it): `snapshot`, `reuse` or `reset`, as `classes.py` spells them, used for
  the guest-used mark's pre-set (`lease_mark_file`). axlvmpool sends the three
  fields together whenever it knows the class, inside the reply's `lease`
  object, and none otherwise. Absent, the reset comes from `classes.toml`; a
  class neither names starts the mark SET (a stale mark costs a restore). A
  reset string the client does not know is used as given: anything but
  `snapshot` pre-sets the mark, the safe direction.
- **A `null` is the wrong type** (`bad-reply`), for all three fields -- not
  "absent", not "unknown". Ruling: the service sends all three or none, so a
  null is a service defect, and naming it beats guessing around it. When some
  fields come from `classes.toml` and it cannot be read, the client says which
  fields the reply lacked and why the file failed.

#### 4.5.4 resource-spec --socket

`axlpool resource-spec --tree T --socket S`:
1. Ask `{"op":"resource-spec","tree":"<abs T>"}`. The answer `{"spec": X}` is
   printed as `X`, after checking it is CTest's v1 shape (a `version` with
   major 1, and `local` a list of one object of `[{"id":..,"slots":N}]`
   arrays).
2. **Fall back** to computing from `classes.toml` only on `unknown-op` (an
   axlpool service), or when no service answers (no socket, or the connection
   refused: today's behaviour, since a run may have no pool). It says which,
   on stderr.
3. **Any other error reply, or a malformed spec, is exit 1.** The registration
   then writes the empty valid spec and its pool line says why, as today
   (`AxlIntegrationTests.cmake.in:80-82`, `:783-788`).
4. **Silence after the connect** is said as such. With `--asked` -- the
   registration passes it when the pool was asked for, `AXL_IT_POOL=1` or a
   socket, as verify.sh's pooled trees and `run-integration.sh --pool` are --
   it is exit 1 after `RESOURCE_SPEC_ASKED_TIMEOUT_S` (15 s), so a slow
   service does not quietly lose its own classes and a loaded box's slow
   answer does not fail the run's pool check; otherwise (auto, unset) the spec
   is computed from classes.toml after `RESOURCE_SPEC_TIMEOUT_S` (2 s), where
   silence costs only the fallback. `--timeout S` overrides either.
   A run with the pool OFF asks no service at all.

### 4.6 (f) What the agent runs per change

**The one command** (Q2): `scripts/verify.sh --affected` with no `--only`.
1. It builds both debug trees (the selector does already).
2. It asks `affected-tests.py --format=ctest` per arch, and
   `which-gates.sh --porcelain` for the gate jobs (`jobs=`) and qloop.
3. It makes one ctest call per tree, holding the selected units, bash tests,
   pytest tests and gates, then qloop alone when routed.
4. It prints what it did NOT run, and exits 0/1/2/3 as today.

`--print-ctest` previews it, building but running nothing.

**The rule:**

1. **After any change, run `scripts/verify.sh --affected`.** Nothing else by
   default: not `run-integration.sh`, not a hand-picked `ctest -L`.
2. **A refusal is answered, never widened.** Exit 2 names the cause. When it
   is the selector's `no image manifest` (its exit 3, quoted in the line):
   build the base content on both arches (`scripts/axl-build.sh ARCH=x64 all`
   and `ARCH=aa64 all` at a clean tree), then rerun the same command.
   Otherwise fix what it names. verify's own exit 3 is UNJUDGED.
3. **A full suite runs only when:**
   - the selector itself selected everything (a harness or build-system
     edit). It is then the affected set: say so first, with which-gates'
     estimate, and batch such edits so the run happens once
     (`--affected=@{upstream}`);
   - cutting a release (`scripts/release-suite.sh`);
   - Mike asks.
4. **Never re-run a selection green earlier in the session** unless something
   changed since. The selector cannot say (it judges against the base, not
   the last run): the integration and pytest tests come back CACHED, the unit
   binaries and gates run again.

## 5. Implementation plan

Each step lands alone, test-first. "Scoped" means the named tests, run
directly. Most steps need no guest. Steps S1-S4 are slice 0 and can land
before the rest.

| step | what | test first (RED, then GREEN) | covering tests | full run? |
|---|---|---|---|---|
| **S1** | one default socket (§4.5.1) | a new host-only `test-pool-default-socket.sh`: every reader prints the same path under a fake `XDG_RUNTIME_DIR` and under `AXL_POOL_DEFAULT_SOCK`; the census, with its control | that test; `test-ctest-integration.sh` and `test-ctest-pool-resource.sh`; `test-observed-images.sh`; `pytest harness`; `scripts/run-selftests.sh` for `test-runner-selftest.sh` and `test-gate-scoping-selftest.sh` (they build fake sockets) | no |
| **S2** | `AXL_POOL_CLI` everywhere (§4.5.2) | a stub CLI recording argv: each helper, when the knob is set, calls the stub with today's arguments; unset, the argv is byte-identical to today's `python3 -m axlpool ...` (bucket C equality); the census with a control; `test-test-cache.sh`: the pooled key changes with `AXL_POOL_CLI` | `test-pool-or-boot.sh`; `test-test-cache.sh`; `test-pool-cli.sh`; the stub test; then ONE real pooled test per helper (exec, qmp, type, console, restore), named by grep, about six tests | **No local full run.** `common-test.sh` reaches every pooled bash test, but the argv equality proves the default path unchanged. Slice 6 of item 96 runs the full local suite anyway, and covers this then. |
| **S3** | lease-reply fields (§4.5.3) | `harness/test_axltest.py`: a fake service that sends `class_args` (a list, and `[]`) and `agent_latency`, and one that omits them, plus a wrong type giving `bad-reply`; `client-cases.py`: the same for the CLI lease | `pytest harness`; `test-pool-client-qemu.sh` | no |
| **S4** | `resource-spec --socket` (§4.5.4) | `test-pool-resource-spec.sh`: a fake service answering the op; one answering `unknown-op`; none; a malformed spec giving exit 1; `test-ctest-pool-resource.sh`: the registration passes the socket | those two | no |
| **S5** | pytest result lines; generic `ctest-report.py` (§4.2.3) | `test-ctest-report.sh`: exact lines for a pytest PASS, FAIL, SKIP, CACHED and UNJUDGED; `harness/test_axltest.py`: the plugin prints exactly them | those two | no |
| **S6** | per-node records, lease attribution (§4.1.3) | `harness/test_axltest.py` over the stand-in transport: a bundled pair whose second node re-stages nothing is credited with the image; a lone green node records; a failed one does not | `pytest harness`; `test-observed-images.sh`; then one real `ctest -L module:tools` run on X64 and on AARCH64, which writes the first per-node records (about 4 s and 14 s) | no |
| **S7** | the selector learns pytest (§4.1) | **RED first, the live defect:** `test-affected-tests.sh` fixtures where an `axltest/` edit selects every `pytest.*` test and nothing else. Then: a test file edit selects its bundle; one tool's image change selects just its nodes by their records; an unrecorded node is `?`; a bash-harness edit includes pytest; every node selected collapses to the bundle; `--format=ctest` output exact. Plus a superset check: on synthetic changes the new bash selection equals the old. | `test-affected-tests.sh`; `test-test-images.sh`; `test-affected-frontends.sh` | no |
| **S8** | `run-integration.sh` thin (§4.2.1) | the golden `--print-ctest` matrix first (§4.2.4); then pytest names through `--only`, `--affected` and `--for`; `--rerun-failed`; the dropped flags refused by name | `test-runner-selftest.sh`, `test-affected-frontends-selftest.sh` (via `run-selftests.sh`); `test-affected-frontends.sh`; `test-ctest-integration.sh`; `test-run-integration-arch.sh`; `test-ctest-session.sh` | no. CI calls ctest directly, not this script, so its self-tests are its coverage. |
| **S9** | `which-gates.sh` `ctest=` lines; the pytest prose replaced (§4.1.5) | `test-gate-scoping-selftest.sh`: exact porcelain for a tool edit, a framework edit and a test-file edit | that self-test | no |
| **S10** | the code pin (§4.4) | `harness/test_axltest.py`: a fake service reporting the expected code, another code, and none; `test-ctest-pool-resource.sh`: each pytest guest test's ENVIRONMENT holds `AXL_POOL_CODE_ID` exactly once, and a stray variable cannot stand in (the pattern at its `cenv` cases) | those two | no |
| **S11** | the pytest skip cache (§4.3) | §4.3.6: per component, a CACHED-then-runs pair; a sabotage per component with `--expect-fail` | `pytest harness`; then a real check: `ctest -L module:tools` twice (the second all CACHED), rebuild `grep.efi` with one byte changed, then only `grep`'s nodes run | no |
| **S12** | `verify.sh` thin; `verify:<job>` labels; the one command (§4.2.2, §4.6; scope depends on Q2) | the golden `--print-ctest` matrix first; then the labels pinned in `test-ctest-integration.sh`; `--affected` without `--only` naming integration and pytest tests and the routed gates | `test-gate-scoping-selftest.sh`; `test-affected-frontends.sh`; `test-ctest-integration.sh`; then one real `verify.sh --affected` on a one-line `src/` change | no |
| **S13** | docs: CLAUDE.md's Build gates (the table, the one command), py/README's "What does not run them yet", selection design §4.4, framework design §10's deferred rows | `which-gates.sh` names what to run for each file (`--only=docs` for the Sphinx-built ones) | the docs gate where named | no |

Rulings (S13):
- The sweep: CLAUDE.md's Build gates opens with the one-command rule (§4.6)
  as the default and a full suite as the stated exception, its table's
  pytest and source rows folded into one "anything" row, and the job list
  names `tests` and `--affected`; `test/README.md` says
  verify.sh runs them and describes the skip cache; the selection design's
  §4.4 front ends describe the one command and that the legacy format has no
  reader; the framework design's §10 rows for the skip cache, the code pin
  and selection read carried.
- `which-gates.sh` LEADS its RUN section with the one command
  (`./scripts/verify.sh --affected`) for every change, then the narrower
  looks (its `--only=<jobs>` line, the covering tests); it no longer prints
  the three commands the one command replaced, its full-suite line says when
  one is warranted, and its pre-push line is `verify.sh
  --affected=@{upstream}` (the gate-scoping self-test pins each).
- (S13 review) Also swept: the root README's "Run tests" and the ROADMAP's
  selection entry (both Sphinx-built: the docs gate ran), verify.sh's,
  ctest-report.py's and affected-tests.py's own headers, the framework
  design's status line, and the remedy for a missing base manifest (verify
  exits 2 quoting the selector's 3; build BOTH arches).
- The first sweep's documents are not Sphinx-built; the review's (README.md,
  ROADMAP.md) are, and `verify.sh --only=docs` ran for them.
- Left stale on purpose, for the owner: the agent memory note "verify.sh
  runs NO integration test" is now wrong under `--affected` (it is outside
  the repository).

**Steps that truly need a full run: none locally.** S2 is the only step whose
reach is the whole pooled bash suite. Its default path is proven unchanged by
argv equality, and item 96's slice 6 runs that suite in full during the
cutover. One dispatched CI run is worth having after S8 and S12 land (a risky
landing, per CLAUDE.md), scheduled for when the box is quiet.

## 6. Risks

- **Under-selection of a pytest node.** Lease attribution over-credits by
  design, and a node with no current record is `?`. The remaining hole is a
  file the test hands the guest outside `stage()`/`put()`. For selection, the
  audit hook's write-under-share detection marks such a test `*` (opaque),
  just as it makes it uncacheable.
- **The listing costs a ctest registration read per selection.** Both
  registrations are cached, so this is seconds. If it measures worse, the
  selector can read the two cached registration files directly. It must not
  grow a third discovery.
- **`--tests-from-file` ignores unknown names silently.** The wrapper
  validates against the listing first, and `ctest-report.py --expect` names
  an expected test ctest never ran (`:162-166`).
- **A false cache hit.** Each key component is proven to move the key, and
  each is sabotaged (§4.3.6). Anything not computable leaves no key.
- **The jobs-as-labels move changes verify's selection mechanism.** The
  golden `--print-ctest` matrix holds the selection byte-identical for every
  flag set (§4.2.4).
- **P7 deletes `test/pool/axlpool`.** `defaults.py`, `client.py`'s
  `PoolClient`, the mark helpers and `class_env_for` must move together into
  the client library item 96 says axl-sdk keeps. Nothing here adds a
  dependency on the service's modules.

## 7. Decisions (the owner, 2026-11-24)

Each was a decision only the owner could make; each was decided as
recommended: Q1 run (keep the verdict, do not commit the cache, log it); Q2
`verify.sh --affected` becomes the one command; Q3 the pytest harness is not
narrowed in phase 2; Q4 the cache is off for a bare `pytest` (`--axl-cache`
opts in) and on under CTest and the wrappers. The flags §4.2 drops are
accepted as listed. The questions as they were asked:

- **Q1. A code-id mismatch on a pytest lease: run, or fail?** The bash
  pin boots. A pytest test cannot.
  *Recommended: run, keep the verdict, do not commit the cache, and say so
  (§4.4).* Failing would turn every pool restart during a run into red tests.
  The cache commit is what the pin protects, and it stays exact.
- **Q2. Does `verify.sh --affected` become the one command?** It would run
  the affected integration and pytest tests too, on both arches. That ends
  CLAUDE.md's "verify.sh runs NO integration test".
  *Recommended: yes.* Today the agent must remember three commands
  (`which-gates.sh:418-422`), so it sometimes runs one and calls the change
  tested, or runs the suite to be safe. One command whose default is the
  affected set is goal 3. If no, S12 shrinks to the label move, and the rule
  in §4.6 names the three commands.
- **Q3. Narrow the pytest harness now?** A bash-harness edit (`scripts/`,
  `lib/*.sh`) would then not select the pytest tests that never load it.
  The pytest side can be observed exactly (imports, audit hook), unlike a
  bash static read, but selection §5 defers all harness narrowing until there
  is a track record.
  *Recommended: not in phase 2.* Today pytest is 18 cheap tests, so over-
  selecting them costs seconds. Revisit when the first module group converts
  (phase 4 of the migration), with the observed data already being recorded.
- **Q4. Is the cache on for a bare `pytest` typed by hand?**
  *Recommended: off by default (`--axl-cache` turns it on), on under CTest
  and the wrappers.* Someone typing `pytest tools` wants it run. The agent
  goes through the wrappers (§4.6), where the cache is on, as the bash cache
  is (`run-integration.sh:123-133`).

Decided under "change APIs freely" (veto any): drop `--shard` and `--cache`,
the LPT `--list` ordering, the non-`--ci` est warning, and the wrapper's own
pool pre-check (§4.2.1). Add `--rerun-failed`.
