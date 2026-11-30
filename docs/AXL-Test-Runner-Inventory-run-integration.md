# run-integration.sh: behaviour inventory for the Python port

Scope: `test/integration/run-integration.sh` (819 lines, HEAD 49de8cd9 plus the
uncommitted tree as of 2026-11-30), and the libraries it sources other than
`lib/ctest-session.sh`:
- `lib/discover.sh`: only `suite_cpu_slots` is used.
- `scripts/axl-common.sh`: only `axl_test_tmpdir_check` is used; `axl-trap.sh` comes in through it.
- `scripts/axl-run-retention.sh`
- `scripts/axl-cmake-pin.sh`

For `ctest-report.py`, `which-gates.sh`, `affected-tests.py` and `check-test-est.py` this records only the
interface the runner uses. `RI:N` means run-integration.sh line N.

Method: everything here comes from reading the code. The only commands run were `--help`, which falls into the
unknown-option refusal, and two `--print-ctest --only=...` calls, which build nothing.

---

## 0. Control flow (order matters for the port)

| step | RI lines | runs under --list / --print-ctest? |
|---|---|---|
| 1. source discover.sh, axl-common.sh (and axl-trap.sh through it), axl-run-retention.sh | 91-96 | yes |
| 2. parse argv (refusals exit 2) | 141-196 | yes |
| 3. normalise `--arch`; `--ci` cross-checks | 198-219 | yes |
| 4. `JOBS` default | 220 | yes |
| 5. absolutise paths (LOGDIR, CACHE_DIR, RUN_TEST_CACHE_DIR, RUN_INTEGRATION_DIR, RUN_PROJECT_DIR, AXL_QEMU_TMPDIR, POOL) | 224-231 | yes |
| 6. PROJECT_DIR / IT_DIR / MAKE_ARCH / REPO_DIR (`pwd -P`) / TREE | 232-238 | yes |
| 7. `axl_use_pinned_cmake \|\| exit 2` (**can DOWNLOAD ~50 MB on first use**) | 240-241 | **yes** |
| 8. source ctest-session.sh; `CTS_WHO=run-integration` | 243-245 | yes |
| 9. `axl_test_tmpdir_check "$AXL_QEMU_TMPDIR" \|\| exit 1` | 249-251 | **no** (skipped) |
| 10. scrub list `CT_UNSET` from `cts_inherited` | 256-258 | yes |
| 11. `--list`/`--print-ctest`: `_select_names` (listing + selection), print, exit 0 | 632-649 | this IS that path |
| 12. make the logdir (mktemp, mark, prune) unless `--logdir` | 657-662 | no |
| 13. one-run-per-tree check (`cts_tree_busy`) | 663-667 | no |
| 14. `mkdir -p LOGDIR`; `cts_tree_current` (reconfigure stale/foreign tree) `\|\| _bail 2` | 668-669 | **no**: a listing never reconfigures |
| 15. `_select_names` | 670 | — |
| 16. empty selection: print 2 lines and exit 0 | 674-679 | — |
| 17. `--ci`: check-test-est.py gate | 683-691 | — |
| 18. `_build_argv`; `cts_tree_base` (temp base + owner record) and drift check | 693-707 | — |
| 19. write `_selected.txt`; rm `ctest-junit.xml`; truncate `_durations.txt _skipped.txt _cached.txt` | 708-712 | — |
| 20. append `AXL_PREP_TESTS=...` to CT_ENV | 715 | — |
| 21. traps: INT/TERM/HUP to `_on_signal`; EXIT to `axl_trap_exit 'cts_kill_all'` | 720-731 | — |
| 22. `--ci`: `cd "$REPO_DIR"` | 734 | — |
| 23. print `ctest:` argv line; `cts_own`; `cts_start`; tail progress; `cts_wait`; `cts_reap_after` | 735-748 | — |
| 24. `ctest-report.py runner`; failc logic; wall line; PARTIAL banners; `logs:`; release line; exit | 750-819 | — |

---

## 1. Flags

### 1.1 Parse-loop semantics (RI:141-196)

| flag | form(s) | effect | default | notes and quirks |
|---|---|---|---|---|
| `--arch X` | two words only (no `--arch=`) | `ARCH="${2-}"`; `shift $(( $# >= 2 ? 2 : 1 ))` | `X64` | Consumes the NEXT token whatever it is (`--arch --list` makes ARCH `--list`, which is then refused). Normalised at RI:198-203, case-insensitively through `${ARCH,,}`: `x64\|x86_64` becomes `X64`, `aa64\|aarch64` becomes `AARCH64`. |
| `--timeout N` | two words only | `TIMEOUT=$2; TIMEOUT_SET=1`; must match `^[1-9][0-9]*$` | `900` | Validated immediately. A missing value gives `''`, which is refused. It consumes the next token (`--timeout --list` gives the refusal naming `'--list'`). `TIMEOUT_SET` makes `--ci` refuse even `--timeout 900`. |
| `--list` | | `LIST_ONLY=1` | | It beats `--print-ctest` when both are given (RI:634). |
| `--only=L` / `--only L` | both | `_select only`; `ONLY_TESTS`; `_value --only` | | The space form does `shift 2`, but `_value` exits first when the value is empty. |
| `--for=P` / `--for P` | both | `_select for`; `FOR_PATHS`; `_value --for` | | |
| `--affected` / `--affected=REF` | | `_select affected`; `AFFECTED_BASE` | `HEAD` | There is no space form: `--affected REF` makes REF an unknown option. `--affected=` is refused. |
| `--rerun-failed` | | `_select rerun-failed` | | |
| `--logdir D` | two words only | `LOGDIR="${2-}"` | `""`, which means a fresh marked dir | A missing value gives empty, which means the default. A relative path is resolved against `$PWD` (RI:225). |
| `--no-build` | | `export RUN_NO_BUILD=1` | | Exported because the prep (lib/suite-prep.sh) is a child process. |
| `--ci` | | `CI_MODE=1; CACHE_DIR=""` | | |
| `--only-local` | | `ONLY_LOCAL=1` | | |
| `--no-cache` | | `CACHE_DIR=""` | `CACHE_DIR=${RUN_TEST_CACHE_DIR:-$SCRIPT_DIR/.test-cache}` (RI:106) | |
| `-j N` / `-jN` | both | `JOBS` | `0`, replaced by `suite_cpu_slots` | Anything not matching `^[0-9]+$` and `>0` SILENTLY becomes the default (RI:220): `-j0`, `-jx` and a bare `-j` all do. The space form consumes the next token (`-j --list` loses `--list`). `-j03` passes and prints as `03`. |
| `--pool` | | `_pool 1 --pool` | `POOL=auto` | |
| `--pool=SOCK` | | `_pool "$SOCK" --pool`; `_value --pool` | | `1`, `auto` and `off` are keywords. Any other value, `0` included, is absolutised against `$PWD` (RI:231), so `--pool=0` becomes `$PWD/0`. That is a quirk: `AXL_IT_POOL=0` is a registration opt-out per CLAUDE.md. |
| `--no-pool` | | `_pool off --no-pool` | | |
| `--print-ctest` | | `PRINT_CTEST=1` | | |
| `--check-est` | | refused (dropped flag) | | |
| `--shard`, `--shard=*` | | refused (dropped flag) | | `--shard 0/2` is refused on `--shard` itself, before `0/2` is read. |
| `--cache` | | refused (dropped flag) | | |
| anything else (`--help` and `-h` included) | | refused | | There is **no `--help`**; it gets the unknown-option text. |

`_pool` contradiction (RI:134-140): `POOL_FLAG` records `--pool` or `--no-pool`. A second call with the other flag is refused.
- Repeats of the same flag are allowed, and the last value wins (`--pool --pool=x` gives `x`).
- `--pool=off --no-pool` is refused even though both mean "off".

### 1.2 Refusals, verbatim (all to stderr, exit 2 unless noted)

| trigger | RI | exact text |
|---|---|---|
| a second selection, the same one twice (affected) | 113 | `run-integration: --affected given twice; name one base.` |
| the same selection twice (only/for/rerun-failed) | 115 | `run-integration: --$1 given twice; name one comma list.` (e.g. `--only given twice; ...`, `--rerun-failed given twice; ...`) |
| two different selections | 117 | `run-integration: --$SEL and --$1 each name a selection; pick one.` (first-given flag first) |
| empty `--only`/`--for`/`--pool` value | 127-129 | three lines: `run-integration: $1= was given an EMPTY value. That is a typo` / `                 (or an unset variable), not a request to run the` / `                 whole suite. Drop the flag if that is what you want.` (`$1` is `--only`, `--for` or `--pool`, so it reads `--only=` even for the space form) |
| `--pool`/`--no-pool` mixed | 136 | `run-integration: --pool and --no-pool contradict each other` |
| bad `--timeout` | 146 | `run-integration: --timeout '$TIMEOUT': want a whole number of seconds` |
| `--affected=` | 159 | `run-integration: --affected= was given an EMPTY base; drop the = for HEAD, or name one.` |
| `--check-est` | 177-178 | one line: `run-integration.sh: --check-est moved -- run scripts/check-test-est.py (gate.check-test-est), which grades ctest --preset x64-ci.` |
| `--shard*` | 181-182 | `run-integration.sh: --shard was dropped (docs/AXL-Test-Phase2-Design.md §4.2.1): nothing calls it since CI stopped sharding. Name tests with --only.` |
| `--cache` | 185-186 | `run-integration.sh: --cache was dropped: the skip cache is on by default (--no-cache turns it off).` |
| unknown | 190-193 | line 1 is `run-integration.sh: unknown option '$1'.`; line 2 is `  known: --arch --timeout --list --only --for --affected[=REF] --rerun-failed -j --logdir --no-build --ci --only-local --print-ctest --no-cache --pool[=SOCK] --no-pool` |
| bad arch | 201 | `run-integration: --arch $ARCH: not an arch (X64 or AARCH64; x64, aa64 and aarch64 are accepted too)` (ARCH as typed) |
| `--ci` with non-X64 | 206-207 | `run-integration: --ci is CI's x64 run (the x64-ci test preset); there is` / `                 no aa64 CI run to stand in for. Drop --ci for AARCH64.` |
| `--ci` with `--timeout` | 211-212 | `run-integration: --ci runs ctest --preset x64-ci, whose AXL_IT_TIMEOUT wins over` / `                 --timeout (a preset's environment overrides the caller's). Drop one.` |
| `--ci` with `--only-local` | 216 | `run-integration: --ci runs no local-only test and --only-local only those; pick one.` |
| pinned cmake unavailable | 241 | (axl-cmake-pin.sh's own `axl: ...` lines), **exit 2** |
| `AXL_QEMU_TMPDIR` too long | 250 | axl-common's `ERROR: AXL_QEMU_TMPDIR is too long for a UNIX socket path: <base>/axl-ctest.XXXXXXXX/<32-byte socket name> is N bytes; the limit is 107 (sun_path holds 108 including the NUL).` / `       Shorten AXL_QEMU_TMPDIR by at least K byte(s).`, **exit 1** (not 2) |

Precedence:
- Parse refusals fire in argv order.
- Then the arch check.
- Then the `--ci` checks, in the order arch, timeout, only-local.
- Then the cmake pin.

Selection and run-time refusals (sections 3 and 4) go through `_refuse` (RI:269). It prints each argument as its own line to stderr, then `_bail 2`, which first removes the logdir if the runner made it.

---

## 2. Environment

### 2.1 Read by the runner

| var | where | use |
|---|---|---|
| `RUN_TEST_CACHE_DIR` | 106, 227, 606 | Private cache root. Absolutised. Only when set does the env get `AXL_IT_CACHE_DIR`. |
| `RUN_INTEGRATION_DIR` | 228, 233, 264, 267, 282, 611, 684 | Stub test dir. It becomes `AXL_IT_DIR`, the logdir family `axl-runlog-stub`, the owner record under `integration-logs-stub/`, and `AXL_EST_IT_DIR`. |
| `RUN_PROJECT_DIR` | 229, 232, 283, 612 | Stub project. It becomes PROJECT_DIR (which-gates, affected-tests, the `--tree` passed to affected-tests) and is passed to ctest as `RUN_PROJECT_DIR`. |
| `AXL_QEMU_TMPDIR` | 230, 249, 613 | Caller's temp base. Checked once, then passed as `AXL_IT_QEMU_TMPDIR`. Not scrubbed itself, so it also reaches ctest as is; the registration overrides it per test. |
| `RUN_NO_BUILD` | 610 | The ctest env gets `RUN_NO_BUILD=1` if the value is `1`, **including a caller's own**, not only the one `--no-build` exports. Not scrubbed, so any caller value also rides along. |
| `AXL_WHICH_GATES` | 433 | Seam: replaces `$PROJECT_DIR/scripts/which-gates.sh`. |
| `AXL_AFFECTED_TESTS` | 516 | Seam: replaces `$PROJECT_DIR/scripts/affected-tests.py`. |
| `AXL_PYTEST_DIR` | 684 | Passed to check-test-est as `AXL_EST_PYTEST_DIR`. Otherwise it reaches ctest unchanged (not scrubbed), which is how the stub pytest root works. |
| `TMPDIR` | 294, 658 | `mktemp -t` for the listing JUnit file and the default logdir. |
| `PWD` | 224 | `_abs`. |
| `PATH`, `XDG_CACHE_HOME`, `HOME` | cmake-pin | pinned-cmake lookup and cache |

### 2.2 Set by the runner

- `PATH`: the pinned cmake bin is prepended and exported (axl-cmake-pin.sh, `axl_use_pinned_cmake`).
- `RUN_NO_BUILD=1` is exported by `--no-build`.
- From sourcing axl-common.sh: shell globals (AXL_DIR default, colours, `AXL_PORT_*`, `CPU_*`, ...), none exported by the runner itself.

### 2.3 Scrubbed (`env -u`) through `cts_inherited` (ctest-session.sh:154-167)

- Every name the caller's environment holds matching `AXL_IT_*`, `AXL_PREP_*`, `AXL_ONE_*` or `AXL_UNIT_*`. Bash `${!PREFIX@}` order: sorted within each prefix, prefixes in that order.
- Then, if set, `AXL_TEST_CACHE`, `TEST_APPS_ONLY`, `TEST_SKIP_RATCHET` and `TEST_MAX_DURATION`, in that order.
- The scrub is applied to the listing calls (RI:281), the real run (RI:697/737) and `cts_tree_base` (RI:698).
- It is **NOT** applied to check-test-est.py, which-gates.sh or affected-tests.py; those get the caller's full environment.

Consequences:
- A caller's `AXL_IT_POOL` never reaches ctest; the runner always sets its own.
- A caller's `AXL_IT_POOL_DEFAULT` and `AXL_IT_POOL_AGENT` are scrubbed too, and **the runner never sets either**:
  - Without `--ci`: `AXL_IT_POOL_DEFAULT` is moot, because `AXL_IT_POOL` is always non-empty and wins (AxlIntegrationTests.cmake.in:97-103). `AXL_IT_POOL_AGENT` is absent, so lib/pool-or-boot.sh uses its default agent.
  - With `--ci`: the x64-ci preset adds `AXL_IT_POOL_DEFAULT=auto` and `AXL_IT_POOL_AGENT=tree`, along with `AXL_IT_TIMEOUT=240`, `AXL_IT_CACHE=0` and `AXL_PREP_SKIP_LOCAL=1` (CMakePresets.json x64-ci). The preset wins over the caller's environment for those keys.

### 2.4 Passed to ctest: `CT_ENV`, built in `_build_argv` (RI:599-622), in this exact order

| # | entry | condition |
|---|---|---|
| 1 | `AXL_IT_LOGDIR=<ld>` | always. `<ld>` is LOGDIR, or under --print-ctest without `--logdir` the literal placeholder `<a fresh axl-runlog.* in $TMPDIR>` (`axl-runlog-stub.*` when RUN_INTEGRATION_DIR is set). `$TMPDIR` is literal text. |
| 2 | `AXL_IT_TIMEOUT=$TIMEOUT` | not `--ci` |
| 3a | `AXL_IT_CACHE=0` | cache off (`--no-cache`) and not `--ci` |
| 3b | `AXL_IT_CACHE_DIR=$CACHE_DIR` | cache on and `RUN_TEST_CACHE_DIR` set (an absolute path) |
| 4 | `AXL_IT_POOL=$POOL` | always: `auto`, `1`, `off` or an absolute socket path |
| 5 | `RUN_NO_BUILD=1` | `RUN_NO_BUILD == 1` |
| 6 | `AXL_IT_DIR=$RUN_INTEGRATION_DIR` | set |
| 7 | `RUN_PROJECT_DIR=$RUN_PROJECT_DIR` | set |
| 8 | `AXL_IT_QEMU_TMPDIR=$AXL_QEMU_TMPDIR` | set |
| 9 | `AXL_PREP_TESTS=<paths joined by \n>` | **real run only**, appended at RI:715. It holds `$IT_DIR/<name>.sh` for each selected `integration.test-*`, with no trailing newline; it is empty when there are none. Not shown by --print-ctest, which prints `ctest-prep-tests:` lines instead. |

The listing env (`_list_env`, RI:279-285) is the unset args, then `AXL_IT_POOL=off`, then `AXL_IT_DIR=…` if set, then `RUN_PROJECT_DIR=…` if set. It has no LOGDIR, TIMEOUT or cache entries.

The real run hands the environment over as `env -u V... K=V... setsid --fork --wait <argv>` (cts_start, ctest-session.sh:14-16).

### 2.5 Read by the registration from what the runner hands it (context, not runner logic)

- `AXL_IT_TIMEOUT` becomes each test's `AXL_TEST_TIMEOUT`; the ctest TIMEOUT is `3*t+36`.
- `AXL_IT_CACHE=0` means no `AXL_TEST_CACHE`.
- `AXL_IT_CACHE_DIR` defaults to `<src>/test/integration/.test-cache`.
- `AXL_IT_LOGDIR` becomes `AXL_ONE_LOGDIR`.
- `AXL_IT_QEMU_TMPDIR` becomes `AXL_QEMU_TMPDIR`.
- `AXL_IT_DIR` and `RUN_PROJECT_DIR` are read too.
- `PROCESSORS`/`COST` are registration properties (discover.sh:760, 841; AxlIntegrationTests.cmake.in:396-428): the cost comes from `cpu=` and `est=`, or from CTestCostData. **The runner passes only `-j`.**

---

## 3. Building the list and checking it against CTest

### 3.1 Listings (`_load_listings`, RI:320-337)

1. If `$TREE/CTestTestfile.cmake` is missing, refuse:
   `run-integration: $TREE is not configured -- build it first` / `                 (scripts/axl-build.sh ARCH=$MAKE_ARCH all).`
2. `TREE_ALL` is filled from `ctest --test-dir "$TREE" -N --show-only=json-v1 --output-junit "$jx"`. It is always the tree's own listing, even under `--ci`.
3. `RUNNABLE` (and `RUN_ORDER`, in registration order) is filled as follows:
   - Without `--ci`: the same command again.
   - With `--ci`: `(cd "$REPO_DIR" && ctest --preset x64-ci -N --show-only=json-v1 --output-junit "$jx")`. The preset's filters include the `^integration$` label and exclude `^local-only$`.
4. With `--only-local`, every RUNNABLE entry whose labels lack `local-only` is dropped.

Listing details (`_listing`, RI:288-319):
- `jx=$(mktemp -t axl-listing-junit.XXXXXXXX)`, removed afterwards. This keeps a listing from overwriting the tree's JUnit file; `/dev/null` is not used because ctest writes NAME.tmp and renames it. Failure to create it is refused: `run-integration: cannot make a temporary file`.
- stdout and stderr are **merged** (`2>&1`) into the JSON capture, then parsed with `jq -r '.tests[] | [.name, ([.properties[]? | select(.name == "LABELS") | .value[]] | join(","))] | @tsv'`. The labels are stored as `",l1,l2,"`.
- Failure (ctest rc≠0 or jq failure) is refused with:
  `run-integration: cannot list $TREE's tests (ctest -N --show-only=json-v1[, --preset x64-ci], exit $rc):`
  followed by the first 5 lines of output, each indented 21 spaces.

### 3.2 Selectors (`_select_names`, RI:586-595)

Helpers:
- `_take NAME` (RI:354-359): if the name is in RUNNABLE, add it to NAMES; else if it is in TREE_ALL, add it to DROPPED; else return 1.
- `_take_sel NAME` (RI:364-374): a `pytest.<f>::<node>` that is registered but not runnable (`--ci` runs bundles only) is replaced by its bundle `pytest.<f>` when that is runnable, added once (`_BUNDLED`). Otherwise it behaves as `_take`.
- `_mode_note` (RI:346-352) prints:
  - `--ci`: ` (--ci runs the x64-ci preset's selection: no local-only test, and each pytest file as its bundle)`
  - `--only-local`: ` (--only-local runs only the tests labelled local-only)`
  - otherwise nothing
- `_ctest_name WORD` (RI:393-398): a `pytest.*` word is kept as is. Anything else becomes `integration.` plus the basename with a trailing `.sh` removed. So `foo.py` would become `integration.foo.py`.
- `_split_names` (RI:377-390): splits on commas, except a comma inside `[...]` (depth-counted) stays in the name. Empty pieces are dropped.

| selection | logic | refusals (exit 2) | informational (stdout) |
|---|---|---|---|
| **none** (`_sel_all`, 579-585) | Takes RUN_ORDER entries in RUNNABLE whose labels contain `,integration,`, in registration order. | none | none |
| **--only** (`_sel_only`, 399-423) | Each word goes through `_ctest_name` and `_take` (NOT `_take_sel`, so no bundling). Order and **duplicates are kept as given**. | Zero words: `run-integration: --only=$ONLY_TESTS names no test (only commas): a typo or unset` / `                 variables, not a request to run nothing.` A word starting `integration.`: `run-integration: --only=$w: name a bash test by its script, ${w#integration.} or ${w#integration.}.sh` (the first such word, checked in order). Unregistered words: `run-integration: --only names test(s) the $MAKE_ARCH tree does not register:`, then each original word indented 17 spaces, then `                 (--arch $ARCH; see --list)`. Registered but excluded by the mode: `run-integration: --only names test(s) this run excludes<mode_note>:` then the CTest names indented 17 spaces. | none |
| **--for** (`_sel_for`, 429-510) | Splits FOR_PATHS on `,` (`IFS=, read -a`: an empty middle element is kept, a trailing comma dropped). The paths are NOT absolutised; which-gates cds to the repo root, so a relative path is relative to the repo root, not the caller's directory. Runs `"$wg" --porcelain --files "${paths[@]}" 2>&1` and parses the key= lines. Each `ctest=$ARCH:<name>` goes through `_take_sel`, in which-gates' order. Each `cover=` path whose `_ctest_name` is not in TREE_ALL goes into `nottest`. | `wg` not executable: `run-integration: --for needs $wg, which is not executable.` which-gates exit≠0: `run-integration: --for: the covering-test lookup FAILED (exit $rc).` / `                 That is not 'no test covers this' -- the question` / `                 was never answered. Its output:` / output indented 21 spaces. Any `missing=`: `run-integration: --for names path(s) that are not in the worktree:` / the paths indented 21 / `                 (a typo'd path covers nothing, which would` / `                  otherwise read as 'no test covers this')`. `unlisted=$ARCH <why>` for THIS arch only: `run-integration: --for: <basename wg> could not list the $MAKE_ARCH tree <why>:` / `                 its covering tests are unknown, not none.` No `cover=` and no `ctest=` for this arch: `run-integration: --for=$FOR_PATHS resolved to NO covering test.` / (only when there is no `vague`:) `                 No file under test/ names any of those paths.` / `                 Refusing to widen to the whole suite:` / `                 run it deliberately if that is what you want.` A ctest= name not registered: `run-integration: --for: <basename wg> named $n, which the $MAKE_ARCH tree does not register`. Nothing runnable: `run-integration: --for: covering file(s) or test(s) found, but none is a runnable test in this run (--arch $ARCH<mode_note>):` / nottest+DROPPED indented 21 / `                 A lib/ helper is not a test; a *-selftest.sh runs` / `                 under scripts/run-selftests.sh, not here. Run those,` / `                 or name a real test with --only.` | To **stderr** when there is `vague`: `run-integration: --for: CANNOT ATTRIBUTE a covering test for these` / `                 -- the name is too common to grep for, and a list` / `                 that broad would not be coverage:` / vague lines indented 21 / `                 Find the real consumer by grepping the SYMBOL or` / `                 STRING you changed, and name it with --only.` To stdout: `for: N path(s) -> M covering test(s), derived by <basename wg> --porcelain:` then the names indented 4. If nottest+DROPPED: `for: K covering file(s) DROPPED -- not a test this run has: a lib/ helper, a *-selftest.sh (scripts/run-selftests.sh runs those), or a test this tree or run excludes<mode_note>:` then the entries indented 4. If vague: `for: and the path(s) above that could not be attributed are NOT covered by` / `     this run -- it is narrower than the N path(s) you named.` |
| **--affected** (`_sel_affected`, 514-544) | Runs `"$sel" --tree "$PROJECT_DIR/build/$MAKE_ARCH-debug" --arch "$ARCH" --base "$AFFECTED_BASE" --format=ctest`. Only stdout is captured; **stderr passes through to the user**. No `--no-build` is passed, so the selector BUILDS, even under --print-ctest/--list. `unit.*`, `unit-mp.*` and `gate.*` lines are skipped (verify.sh's half of the answer). `integration.*` and `pytest.*` go through `_take_sel`. Blank lines are skipped. | rc≠0: `run-integration: --affected: the selector could not judge (exit $rc) -- refusing rather than running nothing or everything`. Any other line: `run-integration: --affected: the selector printed a line it does not speak: $c`. Unregistered: `run-integration: --affected: the selector named $c, which the $MAKE_ARCH tree does not register`. Nothing runnable but DROPPED>0: `run-integration: --affected: the change reaches N test(s), but none is in this run (--arch $ARCH)` | If DROPPED: `affected: N selected test(s) this run does not include<mode_note> --` then the names indented 4. If nothing at all: `run-integration: --affected: no integration test affected (base $AFFECTED_BASE <git -C PROJECT_DIR rev-parse --short BASE, or ?>)` to stdout, then **`_bail 0`** (exit 0; an owned logdir is removed; no `logs:` line). Otherwise: `affected: N test(s) reached by the change since $AFFECTED_BASE:` then the names indented 4. |
| **--rerun-failed** (`_sel_rerun`, 548-578) | Reads `$TREE/Testing/Temporary/LastTestsFailed.log` (lines `N:name`; strips up to the first `:`). A missing file means empty. Skips a name whose TREE_ALL labels contain `,prep,` (fixtures). `integration.*`/`pytest.*` go through `_take` (NOT `_take_sel`: no bundling under --ci, so a pytest case is DROPPED). Everything else goes to `other`, including an `integration.*` name no longer registered. | Nothing runnable but DROPPED>0: `run-integration: --rerun-failed: N failed test(s) to rerun, but none is in this run (--arch $ARCH)` | `rerun-failed: N failed test(s) are not this runner's (verify.sh's units and gates), or no longer registered:` then the names indented 4. `rerun-failed: N failed test(s) this run does not include<mode_note> --` then the names indented 4. Nothing: `run-integration: --rerun-failed: no failed integration or pytest test to rerun in $TREE ($log)`, then `_bail 0`. Otherwise: `rerun-failed: N test(s) the last ctest run on $TREE failed:` then the names indented 4. |

**`--list` output is not purely names.** The selectors' informational lines (`for:`, `affected:`, `rerun-failed:`) go to stdout BEFORE the names, both for `--list` and for `--print-ctest`. This is pinned for `--for --list` (selftest:1506) and for `--rerun-failed --print-ctest` (selftest:1551).

### 3.3 Empty selection in a real run (RI:674-679)

The output is these lines, then exit 0, and ctest is never started:
```
integration: 0 passed, 0 failed ($ARCH)
integration: no test was selected -- nothing ran.
```
An owned logdir is removed. A `--logdir` one is kept and announced with `logs: $LOGDIR`.

Under `--print-ctest`, an empty selection still prints the env lines and the `ctest:` line, with no `ctest-test:` lines, and exits 0. Under `--list` it prints nothing and exits 0.

---

## 4. The ctest call

### 4.1 argv (`_build_argv`, RI:614-621)

- Without `--ci`:
  `ctest --test-dir $TREE --tests-from-file $ld/_selected.txt -j $JOBS --no-tests=error --output-junit $ld/ctest-junit.xml --test-output-size-passed 65536 --test-output-size-failed 65536`
- With `--ci`: the same, except `ctest --preset x64-ci` replaces `ctest --test-dir $TREE`. The call runs with cwd `$REPO_DIR` (RI:734). The preset carries `outputJUnitFile`, but the explicit `--output-junit` is also passed.

Paths in the argv:
- `TREE = $REPO_DIR/build/{x64,aa64}-debug`, where `REPO_DIR` comes from `pwd -P`, the physical path.
- `PROJECT_DIR` and `IT_DIR` are logical (`pwd`, no `-P`). They are used for the affected `--tree` argument and for `ctest-prep-tests` paths.

### 4.2 CPU budget

- `JOBS` defaults to `suite_cpu_slots` (discover.sh:108-111), i.e. `$(( $(nproc 2>/dev/null || echo 1) * 2 ))`.
- There is no `--test-load`.
- PROCESSORS (from `cpu=`, default 1, capped at 8) and COST are set by the registration (discover.sh `--emit-ctest`; AxlIntegrationTests.cmake.in). **The runner does nothing about them.**

### 4.3 `--print-ctest` format (RI:638-648): stdout, exit 0

```
[ctest-unset: <NAME>]...           # one per CT_UNSET, only if any
ctest-env: <K=V>...                # CT_ENV order, section 2.4 (no AXL_PREP_TESTS)
[ctest-prep-tests: <IT_DIR>/<t>.sh]...   # each selected integration.test-*
[ctest-test: <name>]...            # NAMES, in selection order
[ctest-check: $REPO_DIR/scripts/check-test-est.py]   # --ci only
[ctest-cwd: $REPO_DIR]                                # --ci only
ctest: <argv, each word as bash printf ' %q'>
```

**Byte-exactness hazard: the argv line uses bash `printf %q` quoting**, not POSIX `shlex.quote`. The golden matrix pins it: the placeholder logdir renders as `\<a\ fresh\ axl-runlog-stub.\*\ in\ \$TMPDIR\>/_selected.txt` (selftest:1364). The same `ctest:` line is printed before a real run starts (RI:736).

### 4.4 The real run (RI:657-748)

**Logdir** (`--logdir` not given):
- `mktemp -d -t "$_RUNLOG_FAMILY.XXXXXXXX"`; the family is `axl-runlog`, or `axl-runlog-stub` when RUN_INTEGRATION_DIR is set. The base is `$TMPDIR` or `/tmp`.
- `axl_run_mark` writes `<dir>/.axl-run` containing `tree=<checkout of axl-run-retention.sh, pwd -P>\npid=$$\nstart=<field 22 of /proc/$$/stat>`.
- `axl_run_prune <parent> <family> 20 8` keeps the newest 20 by marker mtime. A run is pruned only if all of these hold:
  - it is a real directory with a regular marker file, both owned by the user;
  - the suffix is exactly 8 characters;
  - the marker's tree equals this one;
  - the owner is dead (pid and start time no longer match).
- On failure: `run-integration: cannot make a log directory`, exit 2.

**One run per tree:**
- `QOWNER=$TREE/integration-logs[-stub]/.run-owner`.
- If `cts_tree_busy "$QOWNER"` prints an owner pid, refuse:
  `run-integration: another ctest run (pid $_owner) is using $TREE` / `                 (owner record $QOWNER). One run per tree at a time;` / `                 wait for it, or use the other arch's tree.`
- The refusal happens before anything asks the pool.

**Tree current:** `cts_tree_current "$TREE" "${MAKE_ARCH}-debug" "$REPO_DIR" "$LOGDIR/_configure.txt" || _bail 2`. Its messages, such as `run-integration: configuring $TREE`, belong to ctest-session.sh and are printed under `CTS_WHO`.

**`--ci` gate:**
- Runs `AXL_EST_IT_DIR="${RUN_INTEGRATION_DIR:-}" AXL_EST_PYTEST_DIR="${AXL_PYTEST_DIR:-}" python3 "$REPO_DIR/scripts/check-test-est.py" 2>&1`.
  - There are no arguments.
  - The cwd is the caller's, since the `cd` comes later.
  - The full caller environment is passed; the two vars are set to empty strings when unset, which the script treats as absent (`os.environ.get(...)` is falsy).
- rc≠0: refuse with its whole output, then `run-integration: --ci REFUSES to start: scripts/check-test-est.py failed (exit $rc)`.
- rc 0: its output goes to stdout (the clean line plus any WARN).

**Temp base** (`cts_tree_base "$TREE" _CT_FULLENV`):
- Failure:
  `run-integration: cannot read $TREE's temp-base fixture (integration.tmp-setup)` / `                 -- is the tree's integration registration broken? ctest -N -V says:` / `${CTS_BASE_RAW:-<nothing>}` indented 21.
- If `CTS_OWNER_REG != QOWNER`:
  `run-integration: the registration's owner record ($CTS_OWNER_REG) is not the one` / `                 this script checked ($QOWNER) -- the two have drifted.`

**Files in LOGDIR:**

| file | written by | meaning |
|---|---|---|
| `_selected.txt` | runner | NAMES, one per line |
| `_configure.txt` | cts_tree_current | configure output |
| `_ctest.txt` | cts_start | ctest's stdout and stderr |
| `ctest-junit.xml` | ctest | removed before the run |
| `_durations.txt` | tests (run-one.sh), through AXL_ONE_LOGDIR | first column is seconds; truncated by the runner |
| `_skipped.txt` | tests | truncated by the runner |
| `_cached.txt` | tests | line count = cached tests; truncated by the runner |
| `<test>.sh.log`, `<test>.sh.attemptN.log`, `*pool-miss.log`, `_prebuilt`, ... | tests and the prep | |
| `.axl-run` | runner | marker; default logdir only |

**Signals:**
- `trap '_on_signal INT' INT`, and the same for TERM and HUP.
- `_on_signal` runs `cts_take_down`, then prints `run-integration: interrupted (SIG$sig) -- logs: $LOGDIR` to stderr, then exits 130 (INT), 129 (HUP) or 143 (TERM).
- `axl_trap_exit 'cts_kill_all'` guards every other exit while ctest runs. axl_trap_exit (axl-trap.sh) makes the EXIT trap conditional on `$BASHPID`.

**Running ctest:**
- Start: `cts_own run "$QOWNER" "$QBASE" "$CTS_BASE_FOREIGN"`, then `cts_start run "$LOGDIR/_ctest.txt" _CT_FULLENV CT_ARGS`.
- Progress to stdout while it runs: `tail -n +1 --pid=<ctest> -F _ctest.txt | grep --line-buffered -E '^ *[0-9]+/[0-9]+ Test +#'` (ctest's own `N/M Test #k: ...` lines).
- When it ends: `cts_wait run` gives `_ct_rc`, then `cts_reap_after "$LOGDIR/ctest-junit.xml" "$QBASE"`. The reap happens only if the JUnit file says `integration.tmp-setup` has `status="run"`.

**Report:** a blank line, then `python3 "$REPO_DIR/scripts/ctest-report.py" runner --junit "$LOGDIR/ctest-junit.xml" --arch "$ARCH" --expect "$LOGDIR/_selected.txt"`. Its stdout is printed unchanged.

---

## 5. Outputs and exit codes

### 5.1 Lines from ctest-report.py runner (ctest-report.py:218-289): stdout

1. Pool lines: each non-blank line of output from passing fixtures `integration.pool`, `integration.pool-keys` and `integration.pool-unserved`, printed as `integration: pool: ...`. The `pool: ` prefix is added if the line lacks it.
2. For each failed fixture, sorted: `integration: <fixture> FAILED:` followed by its last 12 output lines as `    | <line>`.
3. For each test in sorted(tests ∪ expected), printed by its own name:
   - `test-foo.sh` for bash tests;
   - the CTest name for pytest tests.

   Each test's lines are whatever its run-one.sh/axltest line says, preceded by its notes: `  <name> PASS|FAIL|TIMEOUT|SKIP|UNJUDGED|CACHED <n>s [...]`. A test that was expected but never run prints `  <sh> NOT RUN (ctest never ran it -- not registered?)` and counts as failed.
4. A blank line, then `integration: P passed, F failed[, K SKIPPED][, U UNJUDGED] (<ARCH>)`.
5. `    skipped: <name>` for each skip, then `    unjudged: <name>` for each UNJUDGED test.
6. If nothing failed and something is UNJUDGED:
   `integration: NOT GREEN: UNJUDGED -- <who> ran but reached no verdict (<its|their> UNJUDGED <line says|lines say> why: CPU starvation, or a package mirror that did not answer). Not a pass; re-run <it|them> once that has cleared.`

ctest-report.py runner exits:
- 0 when green;
- 1 when anything failed;
- 2 when the JUnit file is unreadable (`ctest-report: cannot read ...` on stderr), or when it holds no test and none was expected;
- 3 when there were UNJUDGED tests and no failures.

### 5.2 Runner tail (RI:754-819)

**Report rc 2:**
- To stderr: `run-integration: ctest left no report it could read (ctest exit $_ct_rc) -- see $LOGDIR/_ctest.txt`, then `tail -12 _ctest.txt` indented 4.
- **Exit 1.** No wall, `logs:` or PARTIAL lines.

**failc:** 0 when the report rc is 0 or 3, else 1. If `_ct_rc != 0`, failc becomes 1, and if the report rc was 0 the runner also prints `integration: ctest exited $_ct_rc although every test passed -- a fixture? see $LOGDIR/_ctest.txt`.

**Wall line:** `integration: ${wall}s wall, -j $JOBS, ${work}s of test work`, plus ` (Nx packing)` when work>0 and wall>0, where N = `(work + wall/2) / wall` in integer arithmetic.
- `wall` is `$SECONDS` measured from just before the `ctest:` line.
- `work` is the sum of column 1 of `_durations.txt` (awk `s+0`).

**PARTIAL banners,** in this order:
1. The cache banner is printed only when `CACHE_DIR` is non-empty and `_cached.txt` has more than 0 lines:
   `integration: PARTIAL -- cache: $_nc test(s) SKIPPED as unchanged since their last green run. Inputs only; the host environment is not in the key. --no-cache is for certifying a release; the uncached suite in CI runs on dispatch (gh workflow run ci.yml --ref main).`
2. `--only-local`: `integration: PARTIAL -- only-local: ran the ${#NAMES[@]} test(s) CI cannot, SKIPPED everything CI does run. Not a pre-push gate.`
   `--ci` (elif): `integration: PARTIAL -- --ci: local-only tests were SKIPPED.`
3. One banner per selection:
   - for: `integration: PARTIAL -- --for: ran the N test(s) derived from $FOR_PATHS, not the suite.`
   - affected: `integration: PARTIAL -- --affected: ran the N test(s) the change since $AFFECTED_BASE reaches, not the suite[; not in this run: D more it reaches (named above)].`
   - rerun-failed: `integration: PARTIAL -- --rerun-failed: ran the N test(s) the last run on this tree failed, not the suite.`
   - only: `integration: PARTIAL -- --only: ran N named test(s), not the suite.`

**Then:**
- `logs: $LOGDIR`
- If failc==0, not `--only-local`, not `--ci`, CACHE_DIR empty (`--no-cache`) and no selection: `integration: this run does not certify a release -- scripts/release-suite.sh does`

### 5.3 Exit codes

| code | when |
|---|---|
| 0 | Green. Also `--list`, `--print-ctest`, an empty selection, and "nothing affected" or "nothing to rerun". |
| 1 | Any failure: the report rc was 1, ctest rc≠0, or the report was unreadable (report rc 2). Also `AXL_QEMU_TMPDIR` too long (RI:250). |
| 2 | Every refusal: parsing, the cmake pin, listing, selection, the tree busy, tree_current, the est gate, the temp base, drift, and failing to make the logdir. |
| 3 | Nothing failed, the report rc was 3 (UNJUDGED), and ctest's rc was 0. |
| 130 / 129 / 143 | SIGINT / SIGHUP / SIGTERM during the run. |

---

## 6. External interfaces

| tool | exact invocation | output read | exit handling |
|---|---|---|---|
| `which-gates.sh` (`${AXL_WHICH_GATES:-$PROJECT_DIR/scripts/which-gates.sh}`, must be `-x`) | `"$wg" --porcelain --files <path>...` with `2>&1` merged, run in the caller's cwd (the script cds to the repo root itself, which-gates.sh:70) | key=value lines (which-gates.sh:40-56, 150-152, 522-536): `jobs=`, `cover=<path>`, `vague=<path> (<n>)`, `missing=<path>`, `ctest=<ARCH>:<name>` (X64 first, then AARCH64), `unlisted=<ARCH> (<why>)`. With only missing paths it prints `missing=` lines and `jobs=`, then exits 0 (lines 150-166). | rc≠0 is a refusal. Its own exit 2 covers a bad option and `--files` with no paths. `--files` stops collecting at the next `--*` word. |
| `affected-tests.py` (`${AXL_AFFECTED_TESTS:-$PROJECT_DIR/scripts/affected-tests.py}`, executed directly) | `--tree $PROJECT_DIR/build/<x64\|aa64>-debug --arch <X64\|AARCH64> --base <REF> --format=ctest` (pinned exactly, test-affected-frontends.sh:88, 100) | stdout: one CTest name per line, sorted (`unit.`, `unit-mp.`, `integration.`, `pytest.`). stderr passes through. | 0 judged (empty = nothing); 3 no base manifest; 2 could not judge. The runner treats any non-zero as the same refusal and quotes the code. |
| `check-test-est.py` | `python3 $REPO_DIR/scripts/check-test-est.py` (no args) with env `AXL_EST_IT_DIR`, `AXL_EST_PYTEST_DIR` | combined output, shown on stdout or in the refusal | non-zero refuses |
| `ctest-report.py` | `python3 $REPO_DIR/scripts/ctest-report.py runner --junit $LOGDIR/ctest-junit.xml --arch $ARCH --expect $LOGDIR/_selected.txt` | its stdout, passed through | 0/1/2/3, section 5.1 |
| ctest-session.sh (another agent's) | `cts_inherited`, `cts_tree_busy QOWNER`, `cts_tree_current TREE PRESET REPO LOG`, `cts_tree_base TREE ENVARR` (sets `CTS_BASE`, `CTS_OWNER_REG`, `CTS_BASE_FOREIGN`, `CTS_BASE_RAW`), `cts_own run QOWNER QBASE FOREIGN`, `cts_start run OUT ENVARR ARGVARR` (`CTS_PID[run]`), `cts_wait run`, `cts_reap_after JUNIT BASE`, `cts_take_down`, `cts_kill_all`; global `CTS_WHO` | | |
| axl-cmake-pin.sh | `axl_use_pinned_cmake`: version from `scripts/ci-cmake.sh --version`; a no-op if the cmake and ctest on PATH report it and share a directory; else `${XDG_CACHE_HOME:-$HOME/.cache}/axl-sdk/cmake/<v>/cmake-<v>-linux-$(uname -m)/bin` is prepended, installing it first under a flock if missing. Failure gives the `axl: refusing to fall back...` / `axl: retry: ...` lines and rc 1, which the runner turns into exit 2. | | |

---

## 7. What the tests pin, and what they don't

### 7.1 Golden `--print-ctest` matrix (test-runner-selftest.sh:1220-1380)

Stubs:
- `test-tra-qemu` (both arches, est=5)
- `test-trb-qemu` (both arches, est=1)
- `test-trl-qemu` (x64 only, local-only)

The tests set `AXL_POOL_DEFAULT_SOCK` to a nonexistent socket and `RUN_INTEGRATION_DIR=$S`. Output is sed-normalised: `$S`, `$L`, `$B/`, `$R`, and ` -j $J ` (the last only when it equals nproc*2). The `rc=` value is pinned too.

| # | flags | what is pinned (exact) | lines |
|---|---|---|---|
| 1 | `--logdir L` | LOGDIR, TIMEOUT=900, POOL=auto, IT_DIR; 3 prep lines; 3 tests in registration order; argv with `-j $J` | 1255-1266 |
| 2 | `--logdir L -j3 --timeout 7 --no-build --no-cache` | TIMEOUT=7, CACHE=0, POOL=auto, RUN_NO_BUILD=1, IT_DIR order; `-j 3` | 1267-1280 |
| 3 | `--logdir L --only=test-trb-qemu` | one prep line, one test | 1281-1288 |
| 4 | `--logdir L --ci` | no TIMEOUT, no CACHE; trl excluded; `ctest-check:` / `ctest-cwd:`; `ctest --preset x64-ci ...` | 1289-1299 |
| 5 | `--logdir L --only-local` | trl only | 1300-1307 |
| 6 | `--logdir L --pool=/x/s.sock` | `AXL_IT_POOL=/x/s.sock` | 1308-1319 |
| 7 | `--logdir L --pool` | `AXL_IT_POOL=1` | 1320-1331 |
| 8 | `--logdir L --no-pool` | `AXL_IT_POOL=off` | 1332-1343 |
| 9 | `--logdir L --arch AARCH64` | aa64-debug tree; trl absent | 1344-1353 |
| 10 | (no flags) | placeholder LOGDIR `<a fresh axl-runlog-stub.* in $TMPDIR>`, and its `%q` rendering in argv | 1354-1365 |
| — | `--ci --list`, `--ci --print-ctest`, `--list` | the tree's `ctest-junit.xml` is untouched (content and mtime) | 1366-1378 |

### 7.2 Other runner checks in test-runner-selftest.sh

**Translation and env:**

| behaviour | lines |
|---|---|
| exact `-j3 --no-cache --logdir` | 1398-1409 |
| `--timeout 7 --no-build` with the cache on emits no `AXL_IT_CACHE=` | 1410-1413 |
| no `-j` gives nproc*2 and no `--test-load` | 1416-1418 |
| `--ci --only` emits no TIMEOUT or CACHE, and one test | 1419-1422 |
| ctest itself selects exactly the selection plus its fixtures | 1424-1430 |
| `ctest-unset:` set for AXL_TEST_CACHE, AXL_IT_POOL, AXL_PREP_SKIP_LOCAL, AXL_ONE_POOL_SOCK and TEST_MAX_DURATION (**compared sorted; the order is not pinned**) | 1436-1438 |

**pytest:**

| behaviour | lines |
|---|---|
| `--only` with a comma inside brackets keeps the given order; only the bash test is prepped | 1463-1468 |
| `--list` gives the bundles | 1469-1473 |
| unregistered pytest name: exact refusal | 1474-1478 |
| pytest.prep comes in through ctest | 1482-1488 |
| a real pytest run | 1490-1493 |

**`--for` through a which-gates stub:**

| behaviour | lines |
|---|---|
| exact `for:` lines, the DROPPED block, then the names | 1504-1513 |
| another arch's `unlisted=` is ignored | 1515-1517 |
| `--ci` bundles the cases once | 1519-1521 |
| unregistered name: exact refusal | 1522-1524 |
| this arch `unlisted`: exact refusal | 1525-1528 |

**`--rerun-failed`:**

| behaviour | lines |
|---|---|
| exact info lines, prep skipped, unit listed as other | 1550-1556 |
| a real rerun, exact PARTIAL | 1557-1560 |
| no record: exact message, rc 0 | 1562-1564 |
| `--ci` with only a local-only failure: exact refusal | 1569-1571 |
| `--rerun-failed --only`: exact refusal | 1573-1575 |

**Refusals and the tree:**

| behaviour | lines |
|---|---|
| `--ci --arch AARCH64`: prefix only | 1583-1585 |
| tree busy: first line by `grep -F`, and no `ctest:` line | 1586-1595 |
| control: the run goes ahead once the owner is gone | 1597-1599 |
| a stale registration is reconfigured (`run-integration: configuring`) | 1602-1606 |
| a current registration is not reconfigured | 1608-1609 |
| empty selection: `integration: 0 passed, 0 failed (X64)` and no `ctest:` | 1612-1614 |
| relative `--logdir` gives `logs: $PWD/rel` | 1616-1620 |
| aa64 omits arch=none tests and refuses `--only` of one (first line exact) | 1621-1633 |
| reap only when this run owned the tree (tmp-setup FAILED gives rc 1) | 1638-1652 |

**Verdicts and the cache:**

| behaviour | lines |
|---|---|
| PASS, FAIL, TIMEOUT and SKIP verdicts, rc≠0 (serial and -j4) | 49-61, 148-154 |
| retry gives PASS | 158-167 |
| UNJUDGED lines, headline, `unjudged:` and rc 3, plus the mixed retry cases | 174-233 |
| default logdir family and the retention of 20 | 72-90 |
| an empty selection removes the logdir it made and prints no `logs:` | 94-102 |
| cache on by default; off under `--no-cache` and `--ci`; an inherited AXL_TEST_CACHE is ignored | 119-145 |
| no cache PARTIAL banner with 0 cached | 143 |
| the cache PARTIAL banner prefix with a CACHED test | 359 |
| a CACHED test still pre-builds its fixture | 344-364 |
| builds= `VAR=VALUE` and `ARCH=` | 365-385 |
| the `_prebuilt` manifest | 391-409 |
| prep failure stops the run (`integration.prep FAILED`, rc 1) | 410-419 |
| an unbuildable fixture stops the run | 425-433 |

**Dropped flags:**

| behaviour | lines |
|---|---|
| `--shard`, `--shard=0/2`, `--shard 0/2`, `--cache`: exact text, rc 2 | 443-453 |
| `--check-est`: exact text, rc 2 | 713-715 |

**Signals:** `sig_check TERM` and `sig_check HUP`: guests reaped, tree removed, tmpfs reclaimed (467-586, 966-969). SIGINT is not driven (noted at 960-965).

**`--only`:**

| behaviour | lines |
|---|---|
| `--only=x.sh` and `--only=x` | 596-602 |
| `--only=integration.x`: exact refusal | 603-605 |
| exact refusals: `--only=,`, `--only` twice, `--timeout x`, a bare `--timeout`, `--ci --only-local`, `--for --only` | 609-619 |
| two names | 621-622 |
| unknown name: rc≠0 and the name mentioned (loose) | 628-629 |
| PARTIAL (loose, just `PARTIAL`) | 632-633 |

**Release line:** exact text on a complete green uncached run; absent with `--only`; no stamp written (644-657).

**`--ci` limit:**

| behaviour | lines |
|---|---|
| the preset's limit reaches the test | 682-683 |
| `--ci --timeout` in both orders: exact | 687-693 |
| a plain run uses a different limit | 697-701 |
| est over the limit: exact refusal line and the est line; nothing runs | 704-711 |
| no `CI_TIMEOUT` copy in the script | 674 |

**Pool:**

| behaviour | lines |
|---|---|
| `--pool=stub.sock` (relative) is absolutised to `$PWD/stub.sock` | 1055 |
| down, noarch, ok, miss, own-77, harness-miss | 1054-1077 |
| cache split between pooled and booted, and leases= | 1079-1119 |
| default pool lines: none, ok, down, `--no-pool`, `--ci`, noarch | 1138-1161 |
| `--print-ctest` with the default, with `--pool=/x/asked.sock`, and `--ci --pool=` | 1166-1177 |
| `--no-pool --pool=`: refused (count only) | 1178-1181 |
| tree busy prints no pool line | 1184-1193 |

**`--no-build`:** reaches the prep (no shared build, empty manifest), with a control (1196-1218).

### 7.3 Other tests

**test-run-integration-arch.sh:**
- X64 and AARCH64 lists differ, both rc 0.
- `x64` and `x86_64` list the same as X64; `aa64`, `aarch64` and `Aa64` the same as AARCH64.
- `--arch bogus` gives exact text and rc 2.
- It uses the real trees, so the aa64 tree must be configured.

**test-affected-frontends.sh** (`--print-ctest`, through the AXL_AFFECTED_TESTS stub):

| behaviour | lines |
|---|---|
| unit lines filtered out; integration names become ctest-test lines | 82-86 |
| exact selector argv (x64, default base) | 88 |
| a 139-name selection in under 30 s | 96 |
| aa64 with `--affected=@{upstream}`: argv and selection | 100-104 |
| `--ci` with all names dropped: exact refusal | 105-109 |
| aa64 name not registered: exact | 110-114 |
| x64 name not registered: exact | 115-119 |
| pytest names (case and bundle) pass and `gate.*` is skipped; no prep lines | 120-125 |
| bogus line: exact | 126-130 |
| `--affected` twice: exact | 131-134 |
| `--affected --for`: exact | 135-138 |
| nothing affected: exact message, no ctest lines, rc 0 | 139-143 |
| selector rc 3: the stderr passes through, plus the exact refusal | 144-149 |
| `--affected --only`: exact | 150-154 |
| `--affected=`: exact | 155-158 |

**test-affected-frontends-selftest.sh** (a real run): `--ci --no-build --affected`, one test runs, rc 0, and the exact affected PARTIAL banner with "not in this run: 1 more".

**test-gate-scoping-selftest.sh** (`--for` against the real which-gates):

| behaviour | lines |
|---|---|
| derives a narrow set (1 to 5) and mentions `which-gates` | 1386-1398 |
| a dropped lib/ helper is named (loose) | 1408-1411 |
| empty resolution gives rc≠0 and `no covering test` (loose, case-insensitive) | 1440-1445 |
| `none is a runnable test`, `selftest.sh`, `run-selftests.sh` (loose) | 1470-1476 |
| vague: rc≠0, not "No file under test/ names", too common or cannot attribute (loose); mixed: names the path and says narrower or NOT covered | 1498-1517 |
| missing path: rc≠0, names it | 1522-1526 |
| `--for --only`: rc≠0 | 1530-1533 |
| `--for=` and `--only=`: rc≠0, no names, the word `empty` (loose) | 1540-1548 |
| `--for` run: `PARTIAL -- --for` (loose); only the derived test runs; no release line; the control prints it | 1573-1593 |
| `--list` names cross-checked against which-gates prose | 1152-1162, 1257 |

**Other files:**
- test-run-qemu-flags.sh:568-572: a too-long `AXL_QEMU_TMPDIR` gives the exact two-line error and **rc 1**.
- test-pool-default-socket.sh:78-90: `--print-ctest --pool --only=test-pool-cli-knob.sh` env, read back through the registration's `AXL_IT_POOL_SOCK`.
- test-release-suite.sh:503-508: static checks that the script has no `release_gate_write` and has the release line once.
- test-pinned-cmake.sh:452+: a static scan that every cmake/ctest-running script calls `axl_use_pinned_cmake`. A Python port will need its own equivalent, or an entry in this scan.
- test-ctest-session.sh:66-76: `cts_inherited`'s list. That is library-owned.
- test-ctest-integration.sh: **does not call run-integration.sh** (grep finds no reference); it covers the registration.

### 7.4 Not pinned anywhere (port at risk: decide whether to add goldens first)

**Arg parsing:**
- [ ] The unknown-option text and its `known:` line, and the absence of `--help` (`--help` exits 2).
- [ ] `--only` and `--for` in their space-separated form; the space forms of `--arch`, `--timeout`, `--logdir` and `-j` swallowing the next flag.
- [ ] The exact text of the EMPTY-value refusal, including that it reads `--only=` for the space form. Only `empty` is grepped.
- [ ] `--pool=` given empty.
- [ ] `--for` twice (`--for given twice; name one comma list.`).
- [ ] `--rerun-failed` twice.
- [ ] Mixed selection pairs other than for/only, rerun-failed/only, affected/for and affected/only.
- [ ] `-j0`, `-jx` and a bare `-j` silently falling back to nproc*2; `-j03` printed as given.
- [ ] `--pool=auto`, `--pool=off` and `--pool=1` as keywords; `--pool=0` being absolutised; `--pool=off --no-pool` being refused; `--pool --pool=x` taking the last value.
- [ ] `--list` together with `--print-ctest` (list wins).
- [ ] `--ci --arch AARCH64`: second line of the text.
- [ ] `--pool`/`--no-pool` contradiction: exact text (counted only).

**Env translation (none in the goldens):**
- [ ] `AXL_IT_CACHE_DIR` (from RUN_TEST_CACHE_DIR), `RUN_PROJECT_DIR=` and `AXL_IT_QEMU_TMPDIR=`, and their position in the order.
- [ ] `RUN_NO_BUILD=1` coming from the caller's env without `--no-build`.
- [ ] The `ctest-unset:` order.
- [ ] `AXL_PREP_TESTS` value format in a real run: newline-joined, empty when only pytest tests are selected.
- [ ] Passing `AXL_PYTEST_DIR` and `AXL_POOL_DEFAULT_SOCK` through unscrubbed (only exercised indirectly).
- [ ] check-test-est getting the unscrubbed env and empty `AXL_EST_*`.
- [ ] `--affected` passing no `--no-build`.

**Listing and selection:**
- [ ] The `not configured -- build it first` refusal.
- [ ] The `cannot list ... (ctest -N ...)` refusal, its 5-line excerpt, and the stderr merge.
- [ ] `--only` naming a test this mode excludes (`this run excludes<mode_note>:`), e.g. a local-only test or a pytest case under `--ci`.
- [ ] `--only` duplicates kept.
- [ ] `--for` messages, exact:
  - not executable;
  - lookup FAILED;
  - missing-path block;
  - NO covering test block;
  - none runnable block;
  - vague stderr block;
  - "narrower" lines;
  - mode note in the DROPPED line.
- [ ] `--for` paths relative to the repo root rather than the caller's cwd; empty middle elements.
- [ ] `_ctest_name` on a `cover=` `.py` (it would wrongly list it as "not a test"; a latent quirk).
- [ ] `affected:` and `rerun-failed:` informational lines (only the rerun ones are exact); the affected DROPPED info line.
- [ ] `--rerun-failed` under `--ci` dropping pytest cases rather than bundling them.
- [ ] `--rerun-failed` lines with no colon.

**Real run:**
- [ ] The tree-busy refusal's second and third lines.
- [ ] Logdir creation failure; check-test-est's success output being echoed.
- [ ] The temp-base refusal; the owner-record drift refusal.
- [ ] The `ctest:` line printed before the run.
- [ ] The progress tail filter regex.
- [ ] Report rc 2: `ctest left no report ...` plus the tail; exit 1.
- [ ] `ctest exited N although every test passed -- a fixture?`
- [ ] The wall/packing line, its format and its rounding.
- [ ] The `--ci` and `--only-local` PARTIAL banners; the exact `--only` and `--for` banners.
- [ ] Exit 3 being overridden to 1 when ctest's rc≠0.
- [ ] Signal exit codes 143 and 129 and the `interrupted (SIG…)` message; SIGINT entirely.
- [ ] Retention details beyond the 20-run count: the `len=8` suffix check, ownership and symlink rules, a live owner kept past 20 (covered by `axl-run-retention.sh`'s own users, if any; not checked here).

**Interfaces:**
- [ ] That a selector stub's stderr reaches the user verbatim (only checked for the rc-3 case).
- [ ] The `git rev-parse --short` fallback `?` in the "no integration test affected" line.

---

## 8. Port hazards (summary)

1. **Bash `%q` quoting** on the `ctest:` line is pinned byte-for-byte (golden #10). Python's `shlex.quote` gives a different result, so implement bash's `%q` rules.
2. **`pwd` vs `pwd -P`:**
   - TREE and REPO_DIR are physical.
   - PROJECT_DIR (the affected `--tree`, which-gates, affected-tests) and IT_DIR (prep paths) are logical.
   - The golden sed substitutes `$gbuild` (logical) for both. On a symlinked checkout the two diverge, and the tests would notice.
3. **Ordering:**
   - The env order in section 2.4.
   - The unset order: the four prefixes, sorted within each, then the four fixed names.
   - `_sel_all` uses registration order; `--only` uses the given order; `--for` uses which-gates order.
   - Informational lines are printed before the names, even under `--list`.
4. **A listing never reconfigures** (`cts_tree_current` runs only in a real run), but a listing **does** run `axl_use_pinned_cmake`, which can download. `--affected` builds even under `--print-ctest`.
5. **Two exit-1 refusals** that are not 2: the `AXL_QEMU_TMPDIR` length check and an unreadable report.
6. **Empty-value detection** happens per flag (`_value`), but `-j`, `--logdir` and `--arch` with empty values fall back silently or are refused later.
7. `--pool=0` is absolutised. It is probably a latent bug; whether to keep it byte-identical is your decision.
