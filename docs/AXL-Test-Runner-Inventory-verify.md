# verify.sh behaviour inventory (for the Python port)

Scope: `scripts/verify.sh` (902 lines) and `test/integration/lib/ctest-session.sh`
(319 lines), plus the interfaces they call. Rendering of the table lives in
`scripts/ctest-report.py verify` (the future `report` module), so it is covered here too.
All `V:` refs are `scripts/verify.sh:<line>`, `S:` refs are
`test/integration/lib/ctest-session.sh:<line>`, `R:` refs are `scripts/ctest-report.py:<line>`.
Nothing was run except `scripts/verify.sh --help` (exits at V:198-199, before mktemp).

**`--print-ctest` side effects.** It is not a pure dry run. It still does all of the following:
- runs `axl_use_pinned_cmake`, which may download CMake (V:478);
- creates and then removes `$TMPDIR/axl-verify.XXXXXX`;
- prunes old `axl-verify.*` dirs (V:210-218);
- runs `ctest --show-only=json-v1` per tree (V:595);
- runs `test-axl.sh --list-apps[-skipped]` and `sdk_stage_check`;
- with `--affected`, runs the selector, which BUILDS (no `--no-build` is passed, V:323).

It skips the busy check and the configure (V:693).

---

## 1. CLI flags and arguments

Parsing is one pass over `"$@"` (V:165-202). There is NO positional argument; anything not listed is refused.
Settings start from the defaults at V:159-163.

| Flag | Meaning | Default | Notes / refusals |
|---|---|---|---|
| `--no-docs` | drop `docs` from the default job set | WANT_DOCS=1 | Ignored when `--only=` is given (V:231-250: JOBS comes from ONLY, docs or not). In one-command `--affected` it drops a routed docs job and says so on stdout: `verify: --affected: --no-docs: the docs job which-gates routed is not run` (V:305-308). Not pinned when combined with `--only`. |
| `--print-ctest` | print each run's env/tests/argv and exit 0 (V:808-817) | 0 | Refusals still apply (stale stage, unknown apps, ...). |
| `--only=CSV` | run only these jobs | unset | Last one wins (no "given twice" refusal). It is validated, not silently ignored. Empty value: exit 2 `verify.sh: --only= was given an EMPTY value. That is a typo (or an unset variable), not a request to run every job.` (V:204-208). Old names, exit 2: `verify.sh: the 'make' job is 'gates' since 5.0.0 (the Makefile is gone)` and `verify.sh: the 'makeimg' job is 'imggates' since 5.0.0 (the Makefile is gone)` (V:238-239). Unknown name, exit 2: `verify.sh: --only names unknown job '<j>' (known: x64 aa64 lint gates imggates qloop docs tests)` (V:243-244). `--only=a,,b` yields job `''`, which is refused as unknown. Validation happens AFTER mktemp, so OUT is created and then removed by the EXIT trap. |
| `--apps=CSV` | x64/aa64 run only these unit binaries | unset | APPS_SEEN is tracked apart from the value. Last one wins. Checks run in this order (V:403-466): **(1)** an empty value, exit 2: `verify.sh: --apps= was given an EMPTY value. That is a typo (or an unset variable), not a request to run everything.` **(2)** no arch job selected, exit 2: `verify.sh: --apps=<APPS> names unit binaries, but neither the x64 nor the aa64 job is selected -- it would narrow nothing. Add x64 and/or aa64 to --only, or drop --apps.` **(3)** `test-axl.sh --list-apps` failed, exit 2: `verify.sh: refusing to run -- 'test-axl.sh --list-apps' FAILED (exit N). --apps was never validated against anything; this is not 'the list is empty'.` **(4)** `--list-apps-skipped` failed, exit 2: `verify.sh: refusing to run -- 'test-axl.sh --list-apps-skipped' FAILED; --apps cannot tell an excluded binary from an unknown one.` **(5)** the list is empty, exit 2: `verify.sh: refusing to run -- 'test-axl.sh --list-apps' succeeded but named NO binaries, so --apps cannot be validated.` **(6)** a skip-listed name, exit 2: `verify.sh: --apps names '<a>', which the suite deliberately does NOT run (TEST_APPS_SKIP in test-axl.sh records why). It is excluded, not unknown; run its own test instead.` **(7)** an unknown name, exit 2, two lines: `verify.sh: --apps names unknown unit binary '<a>'.` then `           known: <space-joined list>`. **(8)** later, per tree whose unit job runs (V:729-740), exit 2: `verify.sh: --apps names <missing...>, not registered in <TREE> (a binary added since the tree was configured? reconfigure: cmake --preset <x64-debug\|aa64-debug>)`. Multi-word messages are echo'd as separate args, so each line is space-joined. Duplicates (`A,A`) are not refused, and the report then counts 2 named. |
| `--affected` / `--affected=REF` | the selector picks units and tests; with no `--only`, which-gates picks the jobs ("one command") | base `HEAD` | **(a)** Twice, exit 2: `verify.sh: --affected given twice; name one base.` (V:179-182). **(b)** `--affected=` (empty), exit 2: `verify.sh: --affected= was given an EMPTY base; drop the = for HEAD, or name one.` (V:185-188). **(c)** With `--apps`, exit 2: `verify.sh: --affected and --apps each name the unit binaries; pick one.` (V:280-283). **(d)** With `--only` that names none of x64, aa64 or tests, exit 2: `verify.sh: --affected chooses unit binaries and tests, but none of x64, aa64 and tests is selected -- it would narrow nothing.` (V:309-312). Selection details are in §3. |
| `--lint-files=*` | removed | | exit 2, one line: `verify.sh: --lint-files is gone. The lint job is incremental: it re-checks exactly the TUs a change can reach, headers included, which a file list never did.` (V:189-193). It is refused at its position in the loop. |
| `-h`, `--help` | print the header comment (line 2 up to the first non-`#` line, with `# ?` stripped) and exit 0 | | It is derived by awk (V:198-199) and is 150 lines today. It is handled at its position in the loop, so an unknown option BEFORE it exits 2 first. |
| anything else | | | exit 2: `verify.sh: unknown option <a>` (V:200) |

Other refusals that come from the jobs and flags:
- **The `tests` job without `--affected`**, exit 2 (V:275-278): `verify.sh: the tests job is the integration and pytest tests --affected selects; give --affected`.
- **Cross-flag conflicts are refused at parse time.** `--affected` with `--apps` is one example. Parse-loop errors exit before mktemp. `--only`/`--apps`/`--affected` semantic errors exit after mktemp; the EXIT trap removes OUT.

## 2. Environment variables

### Read by verify.sh

| Var | Where | Use |
|---|---|---|
| `AXL_VERIFY_POOL` | V:529 | VERIFY_POOL, default `auto`. Passed as `AXL_IT_POOL` to the arch runs (unless `--apps` without `--affected`) and to qloop. |
| `AXL_VERIFY_POOL_AGENT` | V:558, 561 | If non-empty, `AXL_IT_POOL_AGENT=<v>` is added to EVERY run (x64, aa64, qloop) |
| `AXL_VERIFY_UNIT_BUDGET` | V:530-535, 572 | Non-empty must match `^[0-9]+$`. Otherwise exit 2: `verify.sh: AXL_VERIFY_UNIT_BUDGET='<v>' -- whole seconds expected`. When valid, prints to stderr `verify: unit budget declared by the caller: <v> s (AXL_VERIFY_UNIT_BUDGET)` and adds `TEST_MAX_DURATION=<v>` to the x64/aa64 runs only. Empty counts as undeclared (release-suite passes `""` outside CI). |
| `AXL_VERIFY_KEEP` | V:896 | `1`: keep OUT on a green run and print `logs: <OUT> (kept: AXL_VERIFY_KEEP=1)` |
| `AXL_VERIFY_PRINT_FAILURES` | V:888 | `1` and rc≠0: for each run, print `=== verify: the <t> run's ctest output (with each failing test's) ===` then cat `<t>-ctest.txt`, or `(no output file: <OUT>/<t>-ctest.txt)` |
| `AXL_WHICH_GATES` | V:287 | Test seam. Default `scripts/which-gates.sh` (relative to the repo root). |
| `AXL_AFFECTED_TESTS` | V:314 | Test seam. Default `scripts/affected-tests.py`, executed directly. |
| `TMPDIR` | V:210 | `mktemp -d -t axl-verify.XXXXXX` |
| `PATH` | V:478 | The pinned cmake/ctest are prepended (exported) |
| `XDG_CACHE_HOME`, `HOME` | through `axl-cmake-pin.sh` | The pinned CMake's cache root |
| `AXL_SDK_PREFIX`, `RUN_INTEGRATION_DIR` | through `sdk_stage_check` (lib/sdk-stage.sh:26-27, `scripts/sdk-prefix.sh`) | The stage location; with `RUN_INTEGRATION_DIR` set, the stage check is skipped |

### Set or passed to ctest (TENV, `tree_env` V:543-587)

Each value is an `env` argument, applied as `env TENV... setsid --fork --wait ctest ...`. The ORDER is byte-significant in `--print-ctest`.

**Every run:**
1. The SCRUB pairs `-u NAME` for each name in `cts_inherited` (see below).
2. `AXL_IT_LOGDIR=$OUT/<run>`.
3. `AXL_PREP_TESTS=<paths>`. These are the absolute paths `$REPO/test/integration/<n#integration.>.sh` for each tests-job name matching `integration.test-*` on that tree, newline-joined. Pytest names are excluded. The value is set but EMPTY when there are none, and it is always empty for qloop.

**qloop run** (V:556-560): then `AXL_IT_POOL=$VERIFY_POOL` (the MODE, never the resolved socket), then `AXL_IT_POOL_AGENT=...` if declared. It stops there.

**x64 / aa64 run**, in this order:
4. `AXL_IT_POOL_AGENT=<v>` if declared. **NOTE: this comes BEFORE AXL_IT_POOL here, AFTER it on qloop.**
5. `AXL_IT_POOL=${POOL_RESOLVED[tree]:-$VERIFY_POOL}`, only when APPS is empty or AFFECTED=1 (V:565-567). POOL_RESOLVED is the first `AXL_ONE_POOL_SOCK=` value in the ENVIRONMENT of any `unit.AxlTest*` test in the listing, set only when the listing pooled the units (V:622-625). So with a live pool and `auto`, the run gets the socket PATH, not `auto`.
6. `TEST_MAX_DURATION=<AXL_VERIFY_UNIT_BUDGET>` if declared.
7. `AXL_UNIT_TIMEOUT_SCALE=2` when `conc > 1`. conc counts the selected jobs among {x64, aa64, lint, gates, imggates, docs}; qloop and tests do NOT count (V:573-575).
8. `AXL_UNIT_BUDGET_SCALE=1.40` if any of lint/gates/imggates/docs is selected, else `AXL_UNIT_BUDGET_SCALE=1`. It is ALWAYS present on an arch run (V:578-582), even when only `--only=docs` brings the x64 tree in.
9. `AXL_UNIT_NO_WRITE=1` when APPS is non-empty (this includes `--affected` with units) (V:585).

These env rules apply to the tree NAME, so an x64 tree brought in only for lint/docs/gates still gets items 4-8 (pinned by the golden matrix, gate-scoping-selftest:515-548).

The same TENV is also used for the listing call (`select_tests`, V:594-596) and for `cts_tree_base` (V:840).

**--print-ctest rendering of env:** one line per TENV ELEMENT. So a scrub prints as two lines, `x64-ctest-env: -u` and `x64-ctest-env: AXL_FOO`. Newlines inside a value become spaces (V:811), so a multi-path AXL_PREP_TESTS prints space-joined.

### Scrubbed: `cts_inherited` (S:154-167)

Names printed one per line:
- every var matching `${!AXL_IT_@}`, `${!AXL_PREP_@}`, `${!AXL_ONE_@}`, `${!AXL_UNIT_@}`, in that group order. Within a group the order is bash's sorted order (confirmed: AXL_IT_A, AXL_IT_M, AXL_IT_Z);
- then, if set (even empty), in this fixed order: `AXL_TEST_CACHE`, `TEST_APPS_ONLY`, `TEST_SKIP_RATCHET`, `TEST_MAX_DURATION`.

It returns 0. `${!prefix@}` also sees unexported shell vars, but verify defines none before V:489.

**Deliberately NOT scrubbed:** `TEST_TIMEOUT_SCALE` (a documented knob; pinned as not scrubbed in test-ctest-session.sh:66-75).

Everything else passes through unchanged. Examples are `TEST_BASELINE_FILE` (release-suite relies on it), `AXL_POOL_DEFAULT_SOCK`, `CI`, `AXL_SDK_PREFIX`, `TMPDIR` and `AXL_VERIFY_*`.

### Shell-level

`CTS_WHO=verify.sh` (V:481, not exported) prefixes the library's warnings.

## 3. Job model

**ALL_JOBS** = `x64 aa64 lint gates imggates qloop docs tests` (V:164; the same list is at R:308).

**Default JOBS** (no `--only`) = `x64 aa64 lint gates imggates qloop`, plus `docs` unless `--no-docs` (V:248-249). `tests` is never a default.

### `--affected` without `--only`: ONE_COMMAND (V:285-308)

1. Run `$AXL_WHICH_GATES --porcelain [BASE]`. BASE is passed only when it is not the literal `HEAD`.
2. Parse `jobs=` with `sed -n 's/^jobs=//p'`.
3. If rc≠0 OR there is no `^jobs=` line, exit 2 on stderr: `verify: --affected: which-gates could not judge the change (exit <rc>) -- refusing rather than running nothing or everything`.
4. Build JOBS = `x64 aa64`, plus which-gates' jobs except x64/aa64, in its order, plus `tests`.
5. Apply `--no-docs` (above).

### Selector (all `--affected`, V:314-340)

The arches asked, in this order:
- X64 if x64 or tests is wanted;
- AARCH64 if aa64 or tests is wanted.

Each call is `"$_sel" --tree $PWD/build/{x64,aa64}-debug --arch {X64,AARCH64} --base <BASE> --format=ctest`. If rc≠0, exit 2: `verify: --affected: the selector could not judge (exit <rc>) -- refusing rather than running nothing or everything`. The selector's own stderr passes through; its exit 3 means "no image manifest".

Each output line is handled as follows:
- `""` is ignored;
- `unit.X` is collected if x64 or aa64 is wanted;
- `unit-mp.*` is ignored;
- `integration.*` and `pytest.*` go to TESTS_X64 or TESTS_AA64 by arch, only if tests is wanted;
- anything else, exit 2: `verify: --affected: the selector printed a line it does not speak: <line>`.

The units are the UNION of both arches, `sort -u`.

### Dropping skip-listed units (V:344-361)

This needs `test-axl.sh --list-apps-skipped`. If that fails, exit 2: `verify.sh: refusing to run -- 'test-axl.sh --list-apps-skipped' FAILED; --affected cannot tell a skipped binary from a unit test.`

Each skip-listed unit is dropped with a stdout line: `verify: --affected: <U> is not run by the suite (test-axl.sh's skip list) -- dropped`.

APPS = the remaining names, comma-joined, sorted.

### Status lines (stdout)

| Condition | Line(s) |
|---|---|
| No APPS | `verify: --affected: no unit binary changed (base <BASE> <short-sha or ?>)`, or `no unit binary the suite runs changed` when something was dropped. It prints only if x64 or aa64 is wanted, and x64/aa64 are removed from JOBS. |
| APPS non-empty | `verify: --affected: <APPS> (the change since <BASE>)` |
| No tests reached, tests wanted | `verify: --affected: no integration or pytest test reached (base <BASE> <short>)`. It is printed only when NOT ONE_COMMAND; tests is removed from JOBS either way. |
| ONE_COMMAND, JOBS empty | `verify: --affected: the change reaches nothing verify runs (which-gates: jobs=<raw>)`, then exit 0 |
| ONE_COMMAND, otherwise | `verify: --affected: runs <JOBS space-joined> (which-gates: jobs=<raw>; the selector: N unit binary\|binaries, N x64 test\|tests, N aa64 test\|tests)` |
| `--only` mode, JOBS empty | exit 0 silently (V:393) |

After this, APPS goes through the same `--apps` validation as user-given `--apps` (§1). Validation therefore also calls `--list-apps`.

### Trees and runs (V:485-498, 685-688)

| Run | Tree | Starts if |
|---|---|---|
| x64 | `$REPO/build/x64-debug` (REPO = `pwd -P`) | x64, lint, gates, imggates or docs is selected, or tests is selected and TESTS_X64 is non-empty |
| aa64 | `$REPO/build/aa64-debug` | aa64, gates or imggates is selected, or tests is selected and TESTS_AA64 is non-empty |
| qloop | the x64 tree, -j 1 | qloop is selected |

The RUNS order is always x64, aa64, qloop.

### Selection per tree (`select_tests`, V:592-654)

1. **The listing.** Run `env TENV ctest --test-dir D --show-only=json-v1 --output-junit /dev/null 2>/dev/null` and save it to `$OUT/<t>-listing.json`. If ctest fails, exit 2: `verify.sh: cannot list <TREE>'s tests (ctest --show-only)`.
2. **Flags.** On x64: u = want x64, l = lint, d = docs, m = gates, mi = imggates. On aa64: u = want aa64, m, mi.
3. **The units line** (stderr), when u and APPS is empty. The units count as **pooled** if any `unit.AxlTest*` test carries the label `verify:<t>`.
   - Pooled: `verify: <t> units: pooled, one leased guest per binary (AXL_IT_POOL=<VERIFY_POOL>)`.
   - Not pooled: `verify: <t> units: one boot (<why>)`. `<why>` is extracted from the `integration.pool` test's command: its `.command` is joined by spaces and run through the sed `s/^[^ ]*bash -c echo '\(.*\)'$/\1/p`. The fallback is `no pool service (AXL_IT_POOL=<VERIFY_POOL>)`.
4. **want_labels**:
   - `verify:<t>` if u and APPS is empty;
   - `verify:lint` if l, `verify:docs` if d;
   - `verify:gates` if m, `verify:imggates` if mi.
5. **The jq select.** A test is selected if any of its LABELS is a `verify:*` in want_labels. Or, when u and APPS is non-empty: its name is `unit.inventory`, or its name starts `unit.` or `unit-mp.` and the stripped name is in APPS. The names come out in listing order.
6. **The tests-job names** are appended in selector order. Each must exist in the listing (`jq -e any(.tests[]; .name == $n)`); otherwise exit 2: `verify.sh: --affected: the selector named <n>, which the <t> tree does not register`.
7. **An empty selection**, exit 2: `verify.sh: the <t> tree registers none of the selected tests -- an empty selection is not a pass`.
8. **qloop's selection** is the literal `gate.qloop`, written without checking the listing (V:707).

### The stale-stage pre-check (V:760-806)

1. For the x64 and aa64 runs only, a jq over the listing maps each selected test that requires `integration.prep` to a job. The requirement can be direct, or one level down: it requires a fixture whose FIXTURES_SETUP test requires the prep.
   - `unit.*` and `unit-mp.*` map to the tree's own job;
   - the `artifact` label maps to imggates;
   - `gate.check-*` maps to gates;
   - `integration.*` and `pytest.*` map to tests;
   - anything else is a jq `error(...)`. Exit 2: `verify.sh: cannot tell which of <t>'s selected tests need integration.prep: <jq stderr>`.
2. If any job needs the prep, run `sdk_stage_check $REPO >&2`. If it fails:
   - blocked = the JOBS that need it, free = the rest, both in JOBS order;
   - exit 2: `verify.sh: refusing to run -- <blocked...> need[s] the integration.prep fixture, which refuses a stale stage; restage as above[, or run only what does not need it: --only=<free,csv>[ --affected=<BASE>]]`. It reads `needs` when exactly one job is blocked.

### Concurrency (V:670-672, 847-859)

- `NCPU=$(nproc || echo 2)`.
- `J_TREE=(NCPU+4)/2` (≥1); `J_LOAD=NCPU-2` (≥1).
- x64 and aa64 each run at `-j J_TREE --test-load J_LOAD`. qloop runs at `-j 1` with no `--test-load`.
- **Order:** start x64, then aa64, at the same time. `cts_wait_any` collects them in the order they END, and each wall time is measured to its own end.
- **The qloop-alone rule:** qloop runs only after BOTH trees have returned, whatever their results. Before it: `touch $OUT/.qloop-start; sleep 1`. Then `start_run qloop; cts_wait qloop`.

## 4. ctest invocations

### Listing calls (no tests run)

- **select_tests:** `env TENV ctest --test-dir D --show-only=json-v1 --output-junit /dev/null` (stderr dropped).
- **cts_tree_base** (S:305-319): `env TENV ctest --test-dir TREE -N -V -R '^integration\.tmp-setup$'`.
  - It greps the first `Test command:` line and parses `"setup" "<base>" "<owner>"` into CTS_BASE and CTS_OWNER_REG.
  - CTS_BASE_FOREIGN=1 if the line contains `"--foreign"`.
  - It fails (status 1) unless both values were found, and the caller then uses `foreign=1`.

### Run calls (`tree_argv`, V:673-683)

Exact argv:
```
ctest --test-dir <TREE> --tests-from-file <OUT>/<run>-selected.txt -j <J> [--test-load <J_LOAD>  (not qloop)]
      --no-tests=error --output-on-failure --output-junit <OUT>/<run>.xml
      --test-output-size-passed 8388608 --test-output-size-failed 8388608
```
It is launched as `env TENV... setsid --fork --wait <argv> > <OUT>/<run>-ctest.txt 2>&1 &` (S:49), with the cwd at the repo root.

There is no `-L` or `-R`. Selection is only `--tests-from-file`, and labels are resolved by verify's jq.

### --print-ctest output (V:808-817)

For each run, in RUNS order:
- every TENV element: `<run>-ctest-env: <el>`;
- every selected name: `<run>-ctest-test: <name>`;
- `<run>-ctest:` followed by ` %q` of each argv word (bash printf `%q`: backslash escaping such as `a\ b`, NOT `shlex.quote`).

Then `rm -rf OUT` and exit 0. The stderr units lines and the stdout `--affected` lines come earlier.

### Scales (where the TEST_* values come from)

- verify only declares `AXL_UNIT_TIMEOUT_SCALE=2` (conc>1) and `AXL_UNIT_BUDGET_SCALE=1.40|1`.
- The registration's one-boot wrapper maps them to `TEST_TIMEOUT_SCALE="${AXL_UNIT_TIMEOUT_SCALE:-1}" TEST_BUDGET_SCALE="${AXL_UNIT_BUDGET_SCALE:-1}"` (cmake/AxlIntegrationTests.cmake.in:609).
- The per-binary `unit.<App>` and `unit-mp.<App>` tests get `TEST_TIMEOUT_SCALE=2` from the REGISTRATION (cmake/AxlIntegrationTests.cmake.in:499, 558), not from verify.
- The pooled ratchet reads AXL_UNIT_BUDGET_SCALE directly (lib/unit-ratchet.sh:52-54; it must be a decimal 1-3).
- The budget figures in the comments (110 s, x1.40, pooled 150 s) are the harness's, not verify's.

## 5. Outputs

### stdout/stderr lines emitted by verify itself

| Stream | Line | Ref |
|---|---|---|
| stdout | `verify: running <runs> (<run>=<n> <run>=<n> ...tests)`. Format: `printf '%s ' "$t=$(grep -c . selected)"` and then `tests)`, e.g. `verify: running x64 aa64 (x64=12 aa64=9 tests)` | V:847 |
| stdout | `verify: <t> ctest exit <rc\|? (not collected)>, <secs\|?>s wall`, one per run, in RUNS order | V:862 |
| stderr | `verify.sh: interrupted (SIG<INT\|TERM\|HUP>) -- logs: <OUT>` | V:827 |
| stderr | `verify.sh: a run left no report it could read -- see <OUT>` (when ctest-report exits 2, which becomes rc 1) | V:883 |
| stdout | `logs: <OUT> (kept: AXL_VERIFY_KEEP=1)` | V:899 |
| stdout | the PRINT_FAILURES block | V:889-892 |
| stdout | the library's `verify.sh: configuring <tree> (cmake --preset <p>)...` or `verify.sh: <tree> was configured by <was>, not the pinned <cmake> -- reconfiguring it --fresh` | S:280, 284 |

### Table (R:474-755), from `python3 $REPO/scripts/ctest-report.py verify <REP>`

REP order (V:870-879):
1. `--jobs <JOBS csv> --logs <OUT> --known-apps <#KNOWN_APPS>`. The count is 0 when `--apps` was not used.
2. `[--apps <APPS>]`.
3. For each run in RUNS: `--<run> <OUT>/<run>.xml --ctest-rc <run>=<rc|?>`.
4. For x64 then aa64, if that run is in RUNS and has tests-job names: `--expect-<t> <OUT>/<t>-expect.txt`.
5. `--qloop-verdict <x64 tree>/qloop-logs/qloop-verdict.txt`, only if that file exists and is newer (`-nt`) than `$OUT/.qloop-start`.

**Header:** `f"{'JOB':<8} {'RC':<4} {'TIME':>6} DETAIL"`. The width is the longest name in ALL_JOBS, which is 8 (`imggates`).

**Rows:** `f"{job:<8} {rc:<4} {round(t):>5}s {detail}"`, one row per job in `--jobs` order. RC is `0`, `1` or `UNJ`.

**Row detail rules** (all pinned in test-ctest-report.sh; see §8):
- **A withheld fixture** (R:503-516): `NOT RUN: <prep|fixture> failed -- <cause> (N test[s] not run)[; also FAILED: ...]`. Causes are `; `-joined, and `aa64:` marks a cause seen only on aa64 in a gates, imggates or tests job.
- **One-boot:** the Results line; or `FAILED: <Results line\|message>`; or `FAILED: unit.one-boot printed no Results line (its output cut short by --test-output-size?)`.
- **Pooled full run:** `<unit ratchet: line>; <unit budget: line>`; or `FAILED: <names> -- <FAIL: line>`; or `FAILED: the ratchet did not judge a whole run[ -- PARTIAL:...]`; or `FAILED: no unit test ran`.
- **--apps:** `<n> of <m> --apps unit binaries passed (<per-binary notes \| no per-binary floor judged them>; the total ratchet and the wall-clock budget do not judge a subset)`; or `FAILED: <k> of <m> --apps unit binaries ran (not registered in the tree: ...)`.
- **unit-mp suffix:** `; unit-mp: N binar(y|ies) passed on 4 vCPUs (<balance>)`, or `FAILED: unit-mp: ...`.
- **lint:** the `lint: clean...` line, or `FAILED: gate.lint (<why>)`. **docs:** `0 warnings/errors`.
- **gates/imggates:** `<n> gate(s) clean` or `<n> image gate(s) clean`, with `; WARN from <names> (its log has why)` when a gate printed `^[\w.-]+: WARN -- `. Failures read `FAILED: <names, aa64: prefixed>`, or `FAILED: no gate ran`.
- **tests:** `<p+s> passed[, <s> skipped]`; `UNJ` reads `<counts>, <k> UNJUDGED: <names>`. Failures read `FAILED: <names> [<t> (ctest never ran it)]`, or `FAILED: no integration or pytest test ran`.
- **qloop:** `judged` or the verdict text. A skip (SKIP_RETURN_CODE=3) with a verdict gives `UNJ <verdict>`; without a fresh verdict it is `FAILED: gate.qloop was skipped and left no verdict`. Other outcomes: `FAILED: gate.qloop did not run`, or `<verdict \| FAILED: gate.qloop (<msg>)>`.

**After the rows, in this order:**
1. **The cross-arch line** (R:686-716). Only when x64 AND aa64 are both in jobs; otherwise `cross-arch: not compared (both arches were not run)`.
   - `cross-arch: not compared -- <label> failed on <arch[ and arch]>; ..., so no unit test ran` (fails the run).
   - `cross-arch: both <N>  OK` (two spaces). For one-boot, N is passed + SKIPPED assertions. Per-binary, N is the sum of `unit-counts:`, with the suffix ` (--apps subset only: <APPS> -- NOT the full suite)`.
   - `cross-arch: MISMATCH x64=<n|?> aa64=<n|?>[ (<App>: x64 a, aa64 b; ...)]` (fails the run).
2. **The --apps line:** `apps: PARTIAL -- x64/aa64 ran ONLY <APPS>, not all <known> unit binaries. The total ratchet and the wall-clock budget were NOT applied, and no baseline was written; each row says what the per-binary floors (.last-pass-counts) judged.`
3. **The ctest status cross-check, per `--ctest-rc`:**
   - `ctest: the <run> run left no exit status -- it was not waited for` (rc `?` or non-digit; fails the run);
   - `ctest: the <run> run exited <rc> although every row above passed -- a test or fixture outside the table failed (see <run>-ctest.txt in the logs)`. This is printed only if nothing has failed yet, and it fails the run.
4. **The verdict:**
   - failed: `logs: <OUT>` then `SOMETHING FAILED`, exit 1;
   - unjudged: `logs: <OUT>` then `NOT GREEN: UNJUDGED -- <reasons; -joined>.`, exit 3. The reasons are `qloop: <verdict>. Re-run --only=qloop on a quiet box` and/or `tests: <names> ran but reached no verdict (its|their UNJUDGED line says|lines say why). Re-run it|them once that has cleared`;
   - otherwise `ALL GREEN`, or `ALL GREEN (partial run -- NOT RUN: <missing full jobs space-joined>; <apps note>; the x64 unit budget (<why>))`. The "full" set is ALL_JOBS minus tests. The apps note is `the unit binaries other than <APPS>; the total ratchet and the wall-clock budget (no baseline written)`. The budget item appears when the x64 pooled ratchet's budget line is `unit budget: not judged...` or absent, and `--apps` was not used.

**ctest-report exits:** 0 green, 1 failed, 2 unreadable or unknown job (`ctest-report: unknown job(s) ...`; `ctest-report: cannot read <path>: <exc>`), 3 unjudged.

### verify.sh exit codes

| Code | Meaning |
|---|---|
| 0 | green; `--help`; `--print-ctest`; `--affected` that reaches nothing |
| 1 | a job failed, arches mismatched, ctest-report exit 1, or ctest-report exit 2 (remapped, V:882-885); also a `cd` failure at V:157 |
| 2 | any refusal above; a pinned-cmake failure (V:478); a tree busy; a configure failure; a listing failure |
| 3 | UNJUDGED: nothing failed, but qloop or a tests-job test could not judge |
| 130 / 129 / 143 | SIGINT / SIGHUP / SIGTERM (any other trapped signal: 143) |

### Logs directory `$OUT` (= `$TMPDIR/axl-verify.XXXXXX`)

| File | Contents |
|---|---|
| `.axl-run` | the retention marker: `tree=`, `pid=`, `start=` |
| `<x64\|aa64>-listing.json` | the `--show-only` JSON |
| `<x64\|aa64\|qloop>-selected.txt` | the tests-from-file input |
| `<t>-expect.txt` | the tests-job names (only when present) |
| `_configure-<t>.txt` | the cmake configure log (only when cts_tree_current configured) |
| `_prep-users.err` | the stale-stage jq's stderr |
| `<t>-ctest.txt` | ctest stdout+stderr |
| `<t>.xml` | JUnit |
| `.qloop-start` | the timestamp file the verdict must be newer than |
| `<t>/` | `AXL_IT_LOGDIR` for each run; the registration writes there |

**Retention:**
- Removed on a refusal (before `_verify_started=1`), on `--print-ctest`, and on green without KEEP.
- Kept on any non-zero rc (including 3), on a configure failure, and on a signal after V:835.
- The family is pruned to the newest 10 of this tree's `axl-verify.*` runs with a 6-char suffix and no live owner (V:218; scripts/axl-run-retention.sh:59-87).

**Not written by verify:** `$TREE_X64/qloop-logs/qloop-verdict.txt` is written by gate.qloop and only read.

## 6. Signals, cleanup, locking, time and load

**EXIT traps:**
- First, `axl_trap_exit _verify_cleanup` (V:230). `_verify_cleanup` does `rm -rf OUT` unless `_verify_started`.
- Then it is replaced by `axl_trap_exit 'cts_kill_all; _verify_cleanup'` (V:833).
- `axl_trap_exit` guards on `$BASHPID`, so a forked child never runs it (scripts/axl-trap.sh).

**INT/TERM/HUP:** trapped only from V:830 on, which is after selection and `--print-ctest`. Before that the dispositions are default.

**`_on_signal`** (V:824-829) runs `cts_take_down`, then the stderr message, then exit 130/129/143.

**`cts_take_down`** (S:120-138):
1. For each held run, resolve its ctest pid. It counts as OWNED if the owner record file (`<tree>/integration-logs/.run-owner`) contains that pid; this is read BEFORE the kill.
2. Run `cts_kill_all`.
3. For each owned run: `reap_pool <base>`, then `rm -rf <base>` if not FOREIGN, then `rm -f <owner file>`.

**`cts_kill`** (S:169-184):
1. Resolve the sid.
2. `kill -TERM <waiter>`.
3. `pkill -TERM -s <sid>`.
4. Poll `pgrep -s sid` up to 40×0.25 s.
5. `pkill -KILL -s sid`.

**`reap_pool`** (S:213-228): pgrep -f `<base>`, keeping only processes whose `/proc/pid/comm` is `qemu-system*` or `virtiofsd`. It sends TERM, waits up to 40×0.25 s, then KILL and `sleep 0.2`.

**After a normal run**, `cts_reap_after <t>.xml <base>` reaps (S:144-147) only if the JUnit file has `<testcase name="integration.tmp-setup"...status="run"`.

**Ownership registration:** `cts_own <run> <tree>/integration-logs/.run-owner <base> <foreign>` happens BEFORE `cts_start` (V:843). Foreign defaults to 1 when cts_tree_base cannot read the base.

**One run per tree** (V:693-698):
- Before configure, `cts_tree_busy <tree>/integration-logs/.run-owner` checks that the file holds a numeric pid that is alive (`kill -0`). If so, exit 2: `verify.sh: another ctest run (pid <p>) is using <TREE>; one run per tree at a time.`
- The check is made for each run, so qloop checks the x64 tree a second time.
- verify writes no record itself. The registration's tmp-setup fixture writes it, so a check-then-run race is closed by the fixture, not by verify.
- `--print-ctest` skips the check.

**Configure** (`cts_tree_current`, S:249-296):
1. A tree is OK if it is not foreign (axl_cmake_tree_foreign), `CTestTestfile.cmake` exists, and `cmake/AxlIntegrationTests.cmake.in` is NOT newer than `<tree>/axl-integration-ctest.cmake`.
2. Otherwise `mkdir -p tree`, then `flock` on fd → `<tree>.axl-build.lock` (blocking). Lock failure: `verify.sh: cannot lock <tree>.axl-build.lock to configure <tree>`.
3. Re-check under the lock.
4. If foreign: print the reason, `rm -f build.ninja CTestTestfile.cmake axl-integration-ctest.cmake`, and use `--fresh`.
5. Run `(cd repo && cmake [--fresh] --preset <p>) > log 2>&1`. On failure the library prints `verify.sh: cannot configure <tree> -- see <log>` (stderr), then verify adds `verify.sh: configuring <TREE> failed -- see <OUT>/_configure-<t>.txt` and exits 2 with OUT kept.
6. On success, `touch axl-integration-ctest.cmake`.
7. Skipped under `--print-ctest`.

**cts_start finding ctest** (S:46-60): it polls `pgrep -P <waiter> -x ctest` up to 100×0.05 s. On a miss, stderr: `verify.sh: warning: could not find the ctest of run '<name>' (under setsid pid <pid>); an interrupt resolves it then`. The ctest process must be NAMED `ctest`.

**cts_wait_any** (S:80-100): an already-dead waiter is collected first with a plain `wait`. Otherwise it uses `wait -n -p` (bash ≥5.1), and it returns 127 when nothing is held. The verify loop breaks if CTS_DONE is empty, which leaves `RC` unset and makes the report see `?`.

**Time- and load-dependent behaviour:**
- `nproc`-derived `-j` and `--test-load`; ctest gates starts on the 1-min load average.
- `SECONDS`-based wall times.
- `sleep 1` plus the `-nt` mtime comparison for the qloop verdict's freshness.
- The 5 s window for finding ctest; the 10 s kill and reap graces.
- `axl_run_prune` keys on marker mtime and `/proc/<pid>/stat` start time.

## 7. Callouts and their interfaces

| Callee | Invocation | Output parsed | Exit handling |
|---|---|---|---|
| `scripts/axl-trap.sh` | sourced at V:152 | | |
| `scripts/axl-run-retention.sh` | `axl_run_mark $OUT`; `axl_run_prune "$(dirname $OUT)" axl-verify 10 6` | | |
| `scripts/which-gates.sh` (`AXL_WHICH_GATES`) | `--porcelain [BASE]`, from the repo root; only in ONE_COMMAND | the first `^jobs=` value, CSV (it may be empty: `jobs=`) | rc≠0 or no `jobs=` line → exit 2. Its other porcelain keys (cover=, ctest=, ...) are ignored. |
| `scripts/affected-tests.py` (`AXL_AFFECTED_TESTS`) | `--tree <abs> --arch X64\|AARCH64 --base <BASE> --format=ctest`, executed directly (shebang) | one CTest name per line, sorted: `unit.<App>`, `unit-mp.<App>`, `integration.<t>`, `pytest.*` | 0 judged (empty output = nothing reached); 3 no base manifest; 2 cannot judge. Any non-zero → exit 2. It builds the tree unless `--no-build`, which verify never passes. |
| `test/integration/test-axl.sh` | `--list-apps`, `--list-apps-skipped` (cwd = repo) | one name per line | rc checked separately from the output |
| `scripts/axl-cmake-pin.sh` | `axl_use_pinned_cmake \|\| exit 2`; the library also calls `axl_cmake_tree_foreign` and `axl_cmake_foreign_reason` | | |
| `test/integration/lib/sdk-stage.sh` | `sdk_stage_check "$REPO" >&2` | its message (stdout, redirected to stderr) | 0 ok or nothing to compare; 1 stale or cannot compare |
| `ctest` | see §4 | `--show-only=json-v1`: `.tests[].name`, `.properties[] {name: LABELS\|ENVIRONMENT\|FIXTURES_REQUIRED\|FIXTURES_SETUP, value: [..]}`, `.command[]` | non-zero listing → exit 2 |
| `jq` | external dependency for every listing query | | |
| `scripts/ctest-report.py verify` | `python3 <abs path> verify <REP>` | it prints the table | 0/1/2/3; 2 → 1 |
| `scripts/qloop-verdict.sh` | NOT called by verify. It is gate.qloop's command (cmake/AxlIntegrationTests.cmake.in:780-782: `--dir <bin>/qloop-logs`, SKIP_RETURN_CODE 3, RUN_SERIAL; pooled: TIMEOUT 780, `AXL_ONE_POOL_SOCK`, RESOURCE_GROUPS `guest_unit_<ARCH>:1`, requires `integration.pool`, :1038-1043) | verify reads `qloop-logs/qloop-verdict.txt`, a single line `qloop-verdict: <detail>` (qloop-verdict.sh:265); the report strips that prefix | |
| `setsid`, `pgrep`, `pkill`, `flock`, `env`, `mktemp`, `nproc` | util-linux / procps / coreutils | | |

## 8. What is pinned, and what is NOT

### Pinned

**test/integration/test-gate-scoping-selftest.sh**

*Refusals via a stub tree:*
- an unknown `--apps` name: rc 2, plus regexes for the name, `unknown unit binary` and the known list; nothing ran (272-277);
- a skip-listed name: `deliberately|excluded, not unknown`, case-insensitive regex (281-284);
- a name the tree does not register: regex `not registered` only (298-302);
- `--apps` with no arch job: rc 2 and regex `x64|aa64` (921-923);
- `--apps=` empty: rc only (932-934);
- `--lint-files`: rc 2 and regex `incremental` (967-969).

*Cleanup:*
- refusals and `--print-ctest` leave no `axl-verify.*` in TMPDIR (309-319).

*Stale stage:*
- the EXACT refusal, single-job and all-jobs forms with the `--only=` remedy, and that nothing runs (346-358);
- controls: a fresh stage, lint/gates/docs not refused, no stage (360-368);
- `sdk_stage_check` seams and the CANNOT COMPARE text (371-388);
- the one-level-down fixture rule with a stub CTestTestfile, and its control (393-422).

*THE VERIFY GOLDEN MATRIX* (vgolden 452-580): the exact env lines, argv and units lines (stderr merged), with `$O`, `$R`, `$J`, `$L` and `$N` substituted, for:
- the default (477-495), `--no-docs` (496-514);
- `--only=docs` (515), `lint` (521), `gates` (527), `imggates` (538), `qloop` (549), `x64` (554), `aa64` (561);
- `--only=x64,aa64 --apps=AxlTestMem,AxlTestString` (568-580).

Each selection is also checked against an independent ORACLE jq (433-451, 469-474). Every golden case runs with NO pool service, NO inherited knobs (55-56 unset cts_inherited), and no pool agent or budget.

*Selection and env:*
- `--apps` selection and its fixtures (594-609);
- the full one-boot selection plus unit-mp (615-619);
- the units lines: no service (631), a dead socket (644), an explicit socket pooled with `AXL_IT_POOL=<sock>` (648-659), `AXL_VERIFY_POOL=0` (660-663);
- `AXL_VERIFY_POOL_AGENT` and `AXL_VERIFY_UNIT_BUDGET` reaching TENV, an inherited TEST_MAX_DURATION scrubbed, and the announce line (668-672);
- the bad budget's exact text (673-675);
- nothing leaking when undeclared, plus `--output-on-failure` present (676-679);
- `--apps` gets no AXL_IT_POOL (680-681).

*Scales and gates:*
- the scale matrix (687-713): x64 alone; x64,aa64; +lint,gates,docs; x64,imggates; aa64,gates;
- AXL_UNIT_NO_WRITE only under `--apps` (708-710);
- gate selection per tree against the registration (716-737);
- `--only=x64,gates --apps` (740-744);
- the make/makeimg rename texts (747-751);
- qloop: alone, `-j 1`, no test-load, AXL_IT_POOL=auto/0 (752-759).

**test/integration/test-affected-frontends.sh** (an integration test, not a selftest; `vf` = `verify.sh ... --print-ctest`, 164-341)

*Selector and refusals:*
- the selector's argv per arch (166-181, 194-196, 313-318);
- the union of units on both arches (166-176);
- the no-units line (182-186);
- the selector rc 3 refusal text (187-192);
- the skip-list drop lines (197-210);
- nothing-to-run exit 0 (211-215);
- exact refusal texts: `--only=lint --affected` (216-219), `--affected=` (220-223), twice (224-227), a bogus line (228-232), `--apps` (234-237), `--only=tests` (238-241).

*The one command:*
- the jobs from which-gates;
- AXL_PREP_TESTS and AXL_IT_POOL on both trees;
- the "runs ..." summary line exact (259-285);
- qloop routed (286-288);
- docs-only (289-294);
- `jobs=` empty (296-301);
- which-gates rc 2 (302-306);
- an unregistered test name (307-311);
- `--no-docs` (319-324);
- `--only=tests` cases (326-341).

**test/integration/test-ctest-session.sh**
- cts_wait_any ordering and the already-ended run (33-63);
- the cts_inherited set and that it excludes TEST_TIMEOUT_SCALE (65-78);
- cts_take_down owned vs foreign vs another run's (80-117);
- cts_tree_base FOREIGN parsing (~119-133);
- cts_reap_after (~135-141).

**test/integration/test-pinned-cmake.sh**
- cts_tree_current: reconfigures a foreign tree `--fresh` with its reason; a failed `--fresh` leaves no registration; a lock wait; no build/ yet (385-449);
- every entry point calls axl_use_pinned_cmake, verify included (458-488).

**test/integration/test-ctest-report.sh** (319-593): the full `ctest-report.py verify` rendering, from fixtures captured from real ctest runs. Every row form listed in §5, plus:
- the cross-arch forms; ALL GREEN; the partial line; the apps PARTIAL line;
- UNJUDGED exit 3; the ctest-rc cross-checks;
- NOT RUN fixture rows; an unknown job → 2; an unreadable JUnit → 2.

**Registration side, not verify:**
- test-ctest-integration.sh pins the one-boot wrapper's mapping of the AXL_UNIT_* scales (486), the per-binary TEST_TIMEOUT_SCALE, and the `verify:<job>` labels (692-728);
- test-unit-ratchet.sh pins how AXL_UNIT_NO_WRITE and AXL_UNIT_BUDGET_SCALE are consumed;
- test-run-retention.sh pins axl_run_prune;
- test-release-suite.sh pins release-suite's CALL to verify (`--only=x64` plus env), with verify stubbed.

**Not covered:** test-runner-selftest.sh's golden matrix (1220-1380) covers ONLY run-integration.sh. It does not touch verify.sh.

### NOT pinned — a port could change these silently

**The run phase.** No test runs verify.sh past `--print-ctest`; the stub vrun cases are all refusals. Unpinned:
1. The `verify: running ... (x64=N ... tests)` line format (V:847) and `verify: <t> ctest exit <rc>, <s>s wall` / `? (not collected)` / `?s` (V:862).
2. The concurrency itself: x64 and aa64 started together; qloop strictly after both; the `touch .qloop-start; sleep 1` and `-nt` freshness rule (V:856-879). Wall times measured to each run's own end, which is only pinned at the library level.
3. The ctest-report argv verify builds (V:870-880): the order, `--known-apps 0` in non-`--apps` runs, `--ctest-rc <t>=?` for an uncollected run, which `--expect-*` files are passed, and when `--qloop-verdict` is passed.
4. Report exit 2 remapped to 1, with its message (V:882-885).
5. AXL_VERIFY_PRINT_FAILURES output, including its header and fallback strings (V:888-893). release-suite.sh:159 sets it, but test-release-suite stubs verify.
6. AXL_VERIFY_KEEP behaviour and the `logs: ... (kept: ...)` line (V:895-901). Retention of OUT on failure, on exit 3, and on a configure failure. The pruning call's family and arguments (`axl-verify`, 10, 6).
7. Signal handling: the trap set only after `--print-ctest`; the `verify.sh: interrupted (SIG...) -- logs:` text; exit codes 130/129/143; cts_take_down being called from verify; the EXIT trap `cts_kill_all; _verify_cleanup`. The OUT removal on a signal between V:830 and V:835 is an edge case.
8. The busy-tree refusal text and behaviour (V:694-698), including the redundant second x64 check for qloop.
9. The configure-failure path, its double message, and that OUT is kept (V:699-704).
10. `cts_start`'s 5 s ctest discovery and its warning text; the cts_kill/reap_pool timings (10 s graces); `setsid --fork --wait` and the process-name requirement (`ctest`).
11. The `cts_own` and `cts_tree_base` call order before start; foreign=1 when the base is unreadable; `cts_reap_after` per run after the wait (V:865).

**Env and argv details the golden matrix does not reach:**
12. The SCRUB rendering in `--print-ctest`. The goldens run with nothing inherited, so the `-u` / NAME two-line form, its position first in TENV, and its ordering (sorted within the IT/PREP/ONE/UNIT groups, then the fixed four) are only pinned as a SET (test-ctest-session.sh:66-75).
13. The ORDER of `AXL_IT_POOL_AGENT` relative to `AXL_IT_POOL`: before it on arch runs, after it on qloop (V:557-566). Pinned only by grep -c, not position (669).
14. `AXL_IT_POOL=<resolved socket>` when a LIVE pool pools the units under `auto`. Only the explicit-socket case is pinned; the jq that extracts `AXL_ONE_POOL_SOCK` from ENVIRONMENT is unpinned for `auto`.
15. AXL_PREP_TESTS with MORE than one test: newline-joined in the real env, space-joined in the print (V:548, 811). Only one path is pinned (affected-frontends:276).
16. Scales under `--affected`: conc excludes `tests` and `qloop`; TEST_MAX_DURATION position; AXL_UNIT_NO_WRITE=1 under `--affected` with units; AXL_IT_POOL present with `--apps` from `--affected`.
17. `%q` quoting of argv when paths contain special characters. The goldens use plain paths.
18. NCPU fallback 2 and the clamps (`J_TREE`/`J_LOAD` ≥1) (V:670-672). `$J` and `$L` are substituted from the host's nproc, so only the formula on this host is pinned.

**Parsing and refusal edge cases:**
19. `--only` given twice (last wins); `--apps` given twice; `--no-docs` silently ignored with `--only`; `--help` ordering relative to other args; `--only=a,,b` (an empty job name); `--apps=A,A` duplicates.
20. `--apps` "unknown" text beyond the regexes (the exact `known:` line with its 11-space indent); the "not registered" refusal's exact text with `cmake --preset <p>`; the `--list-apps` / `--list-apps-skipped` failure texts (V:425-427, 439-441, 446-447); the `--affected --list-apps-skipped` failure text (V:346-347).
21. The stale-stage jq error path (`cannot tell which of <t>'s selected tests need integration.prep: ...`, V:784-786); the `--affected=<BASE>` suffix on the remedy (V:800); the `needs` singular form is pinned, but `need` with tests/qloop in JOBS is not.
22. `verify.sh: cannot list <TREE>'s tests (ctest --show-only)` (V:710); `the <t> tree registers none of the selected tests -- an empty selection is not a pass` (V:721); qloop's `gate.qloop` written without checking the registration.
23. Help-text derivation (an awk over the header).
24. Stream placement (stdout vs stderr) of the `--affected` status lines (stdout), the units lines (stderr) and the budget announce (stderr). Tests merge `2>&1`, so the split is unpinned.
25. `axl_use_pinned_cmake` failure → exit 2 (V:478). The pinned-cmake test checks the call exists, not the exit code.
26. The interrupt-time `cts_take_down` ownership rule when driven by verify (only the library is unit-tested).
27. The `--affected` with `--only` units-path selection under `want tests` for an arch whose unit job is not selected. For example, `--only=x64,tests`: aa64 is asked because tests is wanted, but its `unit.*` lines are still collected into APPS (V:331 checks `want x64 || want aa64`, not the arch). Unpinned.
