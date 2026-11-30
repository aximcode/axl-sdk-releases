# AXL Test Cases: Selecting and Running Individual Integration Test Cases

Status: **SUPERSEDED (2026-11-23) -- not live guidance.** The definition
layer is pytest: `docs/AXL-Pytest-Test-Framework-Design.md` replaces this
bash per-case design. Its measurements (§7), prior-art table (§4) and the
per-case vs bundled reasoning (§7.2) are folded into that document. Nothing
below is to be built; it is kept as the record of the spike (branch
`spike/test-cases`) and of why pytest was chosen (§10).

## 1. Intent

The question that started this was simple: *is there a test for
`grep.efi`, and can I run it?* There was, in four scripts, and the
answer to "run it" was "run four whole scripts". The main one,
`test-tools-qemu.sh`, holds 18 cases for 8 tools; running its grep cases
means running all 18, plus two legacy-shell boots.

The goal is one way to define, select and run **individual test cases**
across most of the integration suite, on the pooled guests (axlpool
today, axlvmpool after the cutover) and through CTest, which is already
the suite's engine. A developer asks for what they want by name or by
label, `ctest -L tool:grep`, `ctest -R 'test-tools-qemu/grep_'` or
`run-integration.sh --only=test-tools-qemu.sh@grep_*`, and gets exactly
that, each case on its own leased guest, in parallel when the pool has
guests free.

A second, smaller goal: a test's **requirements** (arch, pool class,
CI or local, what it builds) should read as their own block after the
test's docstring, not as a line squeezed between the shebang and the
prose.

## 2. How it works today (read from the code, 2026-11-23)

- **One reader.** `test/integration/lib/discover.sh` `test_meta_get`
  reads `# test-meta: key=value ...` lines from the script's leading
  comment block, stopping at the first line of code; the first line
  naming a key wins. Several `# test-meta:` lines are already allowed,
  anywhere in that block. Every shell consumer (the runner, run-one.sh,
  which-gates.sh, the skip cache, build-products.sh, check-test-est.py
  through a bash call) goes through it.
- **One exception.** `scripts/test-images.py` parses headers itself
  (`META_RE`, whole file, `re.M`), so it would read a `# test-meta:`
  line inside a heredoc that discovery ignores. Pre-existing; fix with
  this work (§5.1).
- **The lint cannot see two mistakes.** `discover.sh --lint`
  (`gate.check-test-meta`) checks that a `# test-meta:` line exists
  *anywhere* in the file (`grep -q '^# test-meta:'`) while the reader
  only looks at the leading block, so a header moved below the first
  line of code passes the lint and is ignored. And no key is checked
  against a list: `gest=plain` is silently no class.
- **The unit of everything is the script.** `discover_emit_ctest`
  registers one CTest test per script, `integration.<script>`. run-one.sh
  names its log, verdict, timing line, observed-images record and skip
  cache entry by `basename` of the script, and the skip cache
  (`lib/test-cache.sh`) turns that name back into `test/integration/<name>`
  to find the file it hashes.
- **The pool class is a name, not a machine.** `guest=plain` names a
  class in `test/pool/classes.toml` (later axlvmpool's config, which
  includes it); the class holds the QEMU arguments. The registration gives
  a `guest=` test one slot of `guest_<class>_<arch>` (CTest
  `RESOURCE_GROUPS`), and run-one.sh leases (`lib/pool-or-boot.sh`).
- **Scripts bundled cases to amortise a boot.** A booted guest costs
  13.5–14 s. A warm pooled lease costs 135–162 ms to start (axlpool and
  axlvmpool A/B, 2026-11-21). The lease is no longer a reason to run 18
  cases in one guest -- but §7 found the per-process cost around it is
  (~1.3 s and 0.6 s of CPU per case), so bundling stays the full run's
  form.
- **Registration is cached.** The generated CTest include is rewritten
  only when a test script, discover.sh or the set of scripts changes, so
  per-case listing at registration time costs nothing on an unchanged
  tree.

## 3. Goals, non-goals, anti-goals

Goals:
- A case is selectable by name and by label, from CTest and from the
  runner, and runs alone on its own leased guest.
- Labels that cross scripts: `tool:grep` finds every grep test, whether
  it is a case or a whole script.
- Requirements as their own commented block after the docstring.
- Incremental: a script that has not opted in behaves exactly as today.
- No second copy of any list: the case table lives in the test, and is
  asked, never mirrored.

Non-goals:
- Splitting the unit-test binaries per assertion (they are already one
  CTest test per binary on a leased `unit` guest).
- Rewriting the bash suite in another framework.
- Splitting scenario tests whose steps depend on each other (the sshd
  and HTTP suites' `check` sequences in one boot). They stay one test.

Anti-goals (would make this a failure even if it worked):
- A selection that matches nothing and reports green.
- A case run that is cached against the wrong inputs.
- A suite that gets slower or flakier because cases fight for slots.

## 4. Prior art

| Implementation | What it offers | Verdict here |
|---|---|---|
| CMake `gtest_discover_tests` | CTest asks the test binary for its cases (`--gtest_list_tests`) and registers one test per case; the list lives only in the test | **Adopted.** `--list-cases` is the same contract for a bash test; our registration is already "discovery at ctest time, cached" in the same shape |
| LLVM lit | `REQUIRES:`/`UNSUPPORTED:`/`RUN:` comment lines in the test file, `--filter` selection | Confirms in-file metadata; **borrowed** its one-key-per-line readability for the requirements block |
| pytest (markers + fixtures + `-k`) | Per-test markers (`@pytest.mark.guest("plain")`), a fixture that would lease, `-k grep` selection, xdist for parallelism | The best per-case model, but a rewrite of ~400 bash tests. **Rejected** as a migration; the right home for a future Python test family |
| QEMU `tests/functional` | Python unittest per test method, requirements declared in code (`set_machine`, `require_netdev`), tags for selection | Same lesson as pytest: requirements per test, not per file. **Borrowed** the idea that a case may narrow its file's requirements (§5.7) |
| Central manifest (Meson `test()`, LAVA job YAML) | Every test and its needs in one file | **Rejected.** Moves the requirement away from the code that needs it; with ~400 tests it drifts, and we already pay to keep the test-meta copies honest |

## 5. Design

### 5.1 The requirements block

After the docstring, its own commented block, read by the unchanged
reader (it is still inside the leading comment block):

```bash
# ---------------------------------------------------------------------------
# Requirements: the test's contract with the runner, CTest and the pool, read
# by lib/discover.sh, which documents every key. guest= is the pool class
# each run leases (test/pool/classes.toml); cases=list has CTest register one
# test per case, as --list-cases prints them.
# test-meta: arch=both est=31 local-only=1
# test-meta: guest=plain cases=list
# ---------------------------------------------------------------------------
```

The prose explains, the `# test-meta:` lines state; no value is repeated
in prose, so the two cannot disagree. The lint gains two checks it lacks
today (§2): every key is one discover.sh documents (an allowlist in
discover.sh, the reader's own file), and a `# test-meta:` line outside the
leading block is an error, not ignored. `scripts/test-images.py` gets its
headers from discover.sh, as check-test-est.py does, instead of its own
regex. Moving the 400 existing headers is a mechanical sweep with no
behaviour change (bucket C), done when a file is touched or in one pass.

New keys:
- `cases=list` — the script lists its cases (§5.2) and CTest registers one
  test per case instead of one per script.
- `labels=a,b` — extra CTest labels for the script (or for every case of
  it), e.g. `tool:grep`. Derived labels (`arch:`, `guest:`, `needs:`,
  `local-only`) stay derived.

### 5.2 The case contract

A `cases=list` script answers `--list-cases [--arch X64|AARCH64]`:
one line per case, `<name>TAB<label;label...>`, in the order the cases
run, and exits 0. It builds nothing and boots nothing, and must be fast:
discovery calls it at registration (the spike's takes 20 ms). An arch the
case cannot run on omits it from that arch's list.

Case names are `[A-Za-z0-9_.-]+`, unique in the script. A case's labels
are its own; it also inherits the script's.

The script runs a selection given as `AXL_TEST_CASES` (comma-separated
globs; the runner and CTest set it) or `--case` (by hand), and:
- runs every selected case and the cases they need first (`tc_after B A`:
  B reads the archive A created; selecting B runs A too, and asserts both);
- **refuses** (exit 2) a selection that matches nothing;
- **SKIPs** (77) when every selected case is one this host cannot run (a
  legacy-shell case without `Shell106.efi`), never passes with nothing
  asserted;
- with no selection, runs everything, as today.

The table and selection helpers move to `lib/cases-lib.sh` (`tc`,
`tc_after`, `cases_list`, `cases_select`) once a second script adopts
them; the spike keeps them inline in test-tools-qemu.sh.

### 5.3 Registration

For a `cases=list` script, `discover_emit_ctest` registers, per case:

- name `integration.<script>/<case>` (CTest allows `/`; `-R` reads it
  naturally: `-R 'test-tools-qemu/grep_'`);
- command `run-one.sh --retry --case <case> <script>`;
- labels: the script's, plus `case`, plus the case's own;
- its own `guest_<class>_<arch>:1` slot, so CTest runs as many cases at
  once as the class has guests;
- `COST`: the script's `est=` shared over its cases (minimum 5 s) until
  CTest has measured each case.

Beside them, the whole script stays registered as `integration.<script>`,
labelled `bundle`, every case in one lease (§7.2): a full suite run selects
`-LE case` and executes each case once, in the cheap form; a selection by
name or label selects `-L case`. (The spike registers only the per-case
form.) A listing that fails or lists nothing fails the
registration (the existing `integration.discovery-failed` path), never a
script with no tests.

### 5.4 run-one.sh and the runner

- `run-one.sh --case NAME` exports `AXL_TEST_CASES=NAME`, and names
  everything it writes `<script>@<case>` (log, verdict, attempt-1 and
  pool-miss logs, timing, observed images).
- `run-integration.sh --only=` takes `<script>` (every case of it) or
  `<script>@<glob>`, and a new `--label=<label>` passes `-L` through.
  Its `_names` expands a `cases=list` script into its registered case
  names, so `--only=test-tools-qemu.sh` still works.
- which-gates.sh routes a change to a script, as now; the runner then
  runs all of that script's cases. Routing to a single case (a change to
  `tools/grep.c` selecting only `tool:grep` cases) is a later refinement
  on top of the observed-images map, not part of this.

### 5.5 Skip cache

The cache key's inputs are the script's (its file, the files it names,
its recorded inputs) plus the case name, and the key file is
`<script>@<case>`. `lib/test-cache.sh` splits the name at `@` to find the
script. Until then (the spike), a case run is uncached and says so on
its verdict line.

### 5.6 Cases that must stay batched

Some groups cannot be split cheaply: test-tools-qemu.sh's legacy-shell
battery boots `Shell106.efi`, which `run-qemu.sh` refuses on a pooled
guest (`--shell`), so one case per row would be eighteen boots. Such a
group is **one case** (`legacy`) carrying the labels of everything it
covers (`shell:legacy;tool:grep;...`), so `-L tool:grep` still includes
it.

### 5.7 A case that needs a different machine

A case may name its own class (`tc ... guest=gpu`, listed as a
`guest:gpu` label that the registration turns into that class's slot).
Not in the spike; it is what lets a script group cases by subject rather
than by machine.

## 6. Migration

1. Land §5.1's lint fixes and `labels=` (small, no behaviour change).
2. Land `cases=list` with test-tools-qemu.sh, run-one `--case`, the
   runner's `--only=script@glob` and `--label`, and the cache split.
3. Extract `lib/cases-lib.sh`; convert the other table-driven scripts
   (`test-installer-cli.sh`, `test-toolchain-mirror.sh`,
   `test-webdav-inplace-qemu.sh` use the same `tc` shape), then scripts
   whose checks are independent, judged one at a time.
4. Sweep the remaining headers into the block form (§5.1).

Order relative to the axlvmpool cutover: independent. This sits above
the lease; both pools serve the same classes and the same client.

## 7. Measurements

Measured 2026-11-23, X64, host idle (load 0.7-3.1, nothing else running;
axlvmpool's session held its own work for the window). Each mode runs
test-tools-qemu.sh's 18 modern-shell cases on class `plain` (4 slots per
arch); the legacy-shell cases are excluded (they boot either way, §5.6).
"whole" is run-one.sh on the script, one lease; "case-jN" is CTest over
the 18 case tests at -jN. CTest's prep, temp and pool fixtures are given
apart: a suite run pays them once whatever the split. One unrecorded
warm-up rep per pool first, so all four guests were warm; then three
recorded reps. Every rep of every mode passed 18/18.

| pool | mode | wall (3 reps) | of which fixtures | per-case median |
|---|---|---|---|---|
| axlpool | whole | 2.7 / 2.9 / 2.9 s | - | - |
| axlpool | case-j1 | 33.1 / 34.7 / 34.1 s | 6.0 s | 1.5 s |
| axlpool | case-j4 | 15.6 / 16.5 / 15.3 s | 6.0 s | 1.9 s |
| axlvmpool | whole | 2.7 / 2.9 / 2.9 s | - | - |
| axlvmpool | case-j1 | 31.2 / 31.4 / 30.7 s | 6.0 s | 1.4 s |
| axlvmpool | case-j4 | 14.5 / 14.5 / 14.8 s | 6.0 s | 1.6 s |

Net of fixtures: whole 2.8 s, per case serially ~27 s, per case on four
guests ~9 s. The two pools are within 10 % of each other; axlvmpool is
slightly faster in every per-case mode, as its 2026-11-21 A/B found.

### 7.1 Where a case's 1.3-1.5 s goes

One case on axlvmpool, medians over the 18 cases of the last serial rep
(the TIMING lines run-one.sh and run-qemu.sh write), plus direct timings
of the pieces:

| step | time | source |
|---|---|---|
| CTest launching the test, run-one.sh bookkeeping | ~0.15 s | CTest's per-test time minus run-one's `wall=1.24` |
| `axlpool lease` client: grant + release | ~0.09 s | `lease -- true`, 5 runs, each 0.09 s |
| the test script before its run (source common-test.sh, a no-op `axl-build.sh tools` at 0.05 s, the case table) | ~0.17 s | `bash -x` timestamps: 1.07 s traced, 0.90 s of it in run-qemu.sh |
| run-qemu.sh outside the guest (start, staging into the share, input records) | ~0.14 s | 0.90 s minus its `guest=0.756` |
| the restore before the run | 0.26 s | its `restore=` field |
| the agent's exec of the script, the run, the serial drain | ~0.50 s | `guest=` minus `restore=` (not split further) |
| of which, the tool's own command | ~0.07 s | whole mode: ~1.7 s of guest time over 18 rows |

Host CPU: 0.63 s per case (run-one's `cpu=`), against 0.94 s for the whole
script's 18 rows -- about 12x. The full suite is CPU-bound (§10.14 of
docs/AXL-Build-System-Design.md: `-j nproc*2` slots), so this, not the
wall time, is what a per-case default would cost the suite.

### 7.2 What the measurements decide

- **The restore was redundant.** run-qemu.sh restored before every pooled
  run, a lease's first included, though the pool grants every guest clean.
  Fixed on main in aed295ec (the guest-used mark: a host-only file
  `axlpool lease` names in AXL_POOL_USED_MARK_FILE, contract in
  test/pool/poolclient/client.py): a lease's first run skips it
  (`restore=-`); any later run, or one after anything else used the
  guest, restores. That takes ~0.26 s off every pooled test, cases or
  not. Full X64 suite on the fix: 399 passed, 0 failed (one run; a later
  run's two load-timing misses passed alone).
- **The rest of a case's cost is per process, not per lease.** Even
  without the restore a case costs ~1 s and ~0.5 s of CPU, nearly all of
  it starting bash, run-qemu.sh and the agent round trip. Leases are not
  the bottleneck (0.09 s; four warm guests kept up with -j4).
- **So: a case is the unit of selection, a script stays the unit of a
  full run.** When a developer asks for cases by name or label, each runs
  alone on its own lease (what they asked for, in ~1-2 s each, in
  parallel). In a full suite run, a `cases=list` script runs as one CTest
  test with every case in one lease, as today: 2.8 s instead of ~27 s of
  slot time and 1 s of CPU instead of 11. This is the same switch
  pytest-cmake calls BUNDLE_TESTS (§10). The registration gives both forms
  (`integration.<script>` labelled `bundle`, and `integration.<script>/<case>`
  labelled `case`); the suite selects `-LE case`, a selection `-L case`.

## 8. Spike

Branch `spike/test-cases`:
- `test-tools-qemu.sh`: requirements block after the docstring; the case
  table moved above everything else; `--list-cases`, `--case`,
  `AXL_TEST_CASES`, `tc_after`; `legacy` and `mkrd_path` as batched cases.
- `lib/discover.sh`: `cases=list` registration (`_discover_emit_cases`)
  and `labels=`.
- `lib/run-one.sh`: `--case`, `<script>@<case>` naming, cache off for a
  case run (said).
- `test-shell-pipe.sh`: requirements block with `labels=tool:grep`.

Verified: `ctest -L tool:grep` selects the five grep cases, `legacy` and
test-shell-pipe.sh; a booted `--case tar_list_f,grep_badargs` runs three
cases (tar_create_f pulled in) and passes; `--case legacy` without
Shell106 exits 77; `--case nosuch` exits 2; `--list-cases` takes 20 ms;
check-test-meta is clean.

Not in the spike: the bundled registration beside the per-case one
(§7.2), the lint's key allowlist and position check, the runner's
`--only=script@glob`/`--label`, the cache split, cases-lib.sh,
test-images.py's reader.

## 9. Decisions for the owner

- **The definition layer: bash or pytest (§10).** This decides most of
  what follows; the CTest side is the same either way.
- Bundled for a full run, per case on request (§7.2)? The measurements
  say yes; it is the recommendation.
- `plain` stays at 4 slots: four guests kept up with -j4 and the lease
  was never the wait, so no change is needed for this.
- Header sweep (§5.1 step 4) in one pass, or as files are touched (moot
  for any test that moves to pytest).

## 10. pytest as the definition layer

The owner's preference (2026-11-23): requirements as code, not comments
in bash, with pytest the likely shape. Can it sit under CTest? Yes, three
ways, and the CTest side of this design does not change:

| Implementation | What it offers | Verdict here |
|---|---|---|
| pytest-cmake `pytest_discover_tests()` | Runs `pytest --collect-only`, registers one CTest test per pytest node, modelled on `gtest_discover_tests`; `BUNDLE_TESTS` registers the whole collection as one test instead | **Borrow the shape, probably not the module.** Its options (ENVIRONMENT, EXTRA_ARGS, DEPENDS, naming) apply to every test of a call; nothing in its documented API turns a test's markers into that test's LABELS or RESOURCE_GROUPS, which is the part we need (a `guest=` slot per case) |
| Our own discovery (discover.sh's role, for pytest) | A small pytest plugin, `--collect-only` with a JSON line per node: node id, markers (`guest`, `arch`, `local_only`, `needs`, labels), est; the registration emits add_test + properties from it exactly as `_discover_emit_cases` does | **Recommended.** Same registration cache, same run-one.sh wrapper (retry, skip cache, verdict, timing, leak gate), same pool slots |
| One CTest test running pytest + pytest-xdist | xdist parallelises inside pytest | **Rejected**: CTest sees one test, so its `-L`/`-R` selection, its resource accounting of pool slots and its JUnit all go blind -- the thing this design exists to fix |

What pytest gives that bash does not:
- **Requirements as typed code.** `pytestmark = [pytest.mark.guest("plain"),
  pytest.mark.arch("x64", "aa64")]` at module level, overridable per test;
  `--strict-markers` makes an unknown or misspelt marker an error at
  collection -- the typo the bash lint cannot catch today (§2).
- **Cases as parametrisation.** The `tc` table becomes
  `@pytest.mark.parametrize`, each row a node id
  (`test_tools.py::test_tool[grep_match]`); prerequisites become fixtures.
- **The lease as a fixture.** The pool client is already Python
  (test/pool/poolclient/client.py), so `guest` is a fixture over PoolClient:
  `scope="function"` for one lease per case, `scope="module"` for the
  bundled form -- the §7.2 switch as one word. A test reaches the guest
  through AgentClient (test/integration/lib/axl_agent.py) with no bash,
  run-qemu.sh or staging script in the way, which is where §7.1 found most
  of a case's cost.

What it costs:
- **A second harness until the first is gone.** common-test.sh (3,300
  lines) and run-qemu.sh carry the staging, image building, serial-log
  handling, leak verdict, TIMING lines, skip-cache inputs and observed
  images. A pytest test needs each of them, by calling into them or by a
  Python equivalent; every one is a contract other gates read
  (`test_check_leaks`, the cache key, test selection's observed images).
- **Process start per case** if each node is its own CTest test: Python +
  pytest import is ~0.3 s before the test runs (to measure). Still under
  today's ~1 s of bash per case, and the bundled form pays it once.
- **Migration is not free**: ~400 bash tests. Not all should move: the
  scenario suites (sshd, HTTP) are long dependent sequences in one boot,
  where pytest's per-test model buys little.

Recommendation: pilot it on the same subject. Rewrite test-tools-qemu.sh
as `test/integration/py/test_tools.py` with a `guest` fixture over
PoolClient + AgentClient, register it through a collect-only plugin and
run-one.sh, and measure it against §7 (per case and bundled). If it beats
the bash case cost and the harness contracts (leak gate, cache, observed
images) carry over cleanly, new tests go to pytest and table-driven bash
tests move as they are touched; if not, §5's bash design stands.

Sources: pytest-cmake API reference
(https://python-cmake.github.io/pytest-cmake/api_reference.html), its
tutorial (https://python-cmake.github.io/pytest-cmake/_sources/tutorial.rst.txt),
and PyPI (https://pypi.org/project/pytest-cmake/).
