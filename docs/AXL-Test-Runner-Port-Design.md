# AXL Test Runner Port — Design

**Status:** approved 2026-11-30 (Mike): the design, the `axltest` command with
its `test` subcommand, and all §6 fixes (nineteen, with V5). P0-P3 done; P4 next.

## 1. Intent

Running the checks is one job, but six files in two languages do it:

| File | Lines | What it does |
|---|---|---|
| `scripts/verify.sh` | 902 | the gate front end: jobs, both trees, qloop, the table |
| `test/integration/run-integration.sh` | 819 | the integration front end: a list, one ctest call, the report |
| `test/integration/lib/ctest-session.sh` | 319 | shared by both: tree checks, env scrub, owner records |
| `scripts/which-gates.sh` | 711 | which jobs a change reaches (bash) |
| `scripts/affected-tests.py` | 533 | which tests a change reaches (Python) |
| `scripts/ctest-report.py` | 797 | renders JUnit into result lines and the table |

The split already bit. Today a fixture `.c` under `test/integration/` made
`affected-tests.py` select the WHOLE suite ("because harness"), while
`which-gates.sh` routed it NO job, so lint, which reads that file, did not run.
test-meta is parsed by two parsers with different rules. Two scripts list a
tree's tests, and two compute the change set, each differently.

**Decided (Mike, 2026-11-30):**
- one Python package with one entry point, divided by goal;
- CTest stays the engine;
- the existing `--print-ctest` golden matrices are the safety net;
- tests move to pytest incrementally (§9), not in one go;
- the port starts after the `--tpm` work lands.

## 2. Goals, non-goals, anti-goals

**Goals:**
- The runner joins the test framework, as one command, `scripts/axltest`
  (Mike, 2026-11-30): subcommands `verify`, `test`, `select` and `report`. Its
  code is `axltest.runner`, a subpackage of `test/integration/py/axltest/`,
  with modules `select`, `plan`, `run`, `report`.
- `axltest test` runs ANY registered test -- unit, integration, pytest -- by
  CTest name, kind or selection (§4.1); `run-integration.sh` becomes its shim.
- Byte-identical `--print-ctest` output for every flag set the goldens pin,
  before any shell body is deleted.
- Every behaviour the inventories found UNPINNED gets a characterisation test
  against today's shell first. Those tests then hold the port to it.
- One test-meta parser, one tree lister and one change-set computation.
- Pyright strict, zero errors (the repo's Python standard).

**Non-goals:**
- Changing what CTest runs, or the registration (`cmake/AxlIntegrationTests.cmake.in`).
- Porting the 411 bash tests (§9 is separate and incremental).
- Porting `common-test.sh` or `run-qemu.sh`.

**Anti-goals** (a port that does these has failed even if it "works"):
- A behaviour change hidden inside the port. Every fix is its own commit,
  test-first, after the byte-identical port (§7).
- A port that passes because a check could not see. Each characterisation
  test gets a sabotage control, per CLAUDE.md.
- The entry points moving. `scripts/verify.sh` and
  `test/integration/run-integration.sh` stay as two-line `exec` shims. CI,
  CLAUDE.md, memory, docs and the release scripts all name them.

## 3. Prior art (decided)

| | Taken | Not taken |
|---|---|---|
| CTest | the engine: labels, fixtures, resource spec, scheduling | — |
| nox | its shape: one subcommand per goal, a Python function each | nox itself (a venv per session; another dependency) |
| pre-commit | — | the gates are already CTest tests |
| Bazel / Pants | — | the byte-manifest selector already does dependency-aware selection |

## 4. Package layout

The runner is part of the test framework, not a separate package (Mike,
2026-11-30). The runner and `axltest` share the test names, labels, arches,
the CTest registration (`axltest/ctest.py`, `--axl-emit-ctest`) and the
selector (axltest's own harness test loads `affected-tests.py` by PATH today
to call `select_pytest`), so one package has one test-meta parser, one naming
rule and one strict pyright config.

```
test/integration/py/axltest/
  __init__.py        LAZY re-exports (a module __getattr__, PEP 562): `from axltest
                     import Case, Guest` works as today, but importing the runner
                     no longer imports pytest
  cases.py, guest.py, plugin.py, ctest.py, ...   the framework, as today
  meta.py            THE test-meta parser, shared by both (header block only; §6 S3)
  runner/            STANDARD LIBRARY ONLY -- it runs where pytest is absent (it
                     is what registers `pytest.unavailable` there)
    __main__.py      the CLI: verify | test | select | report
  __main__.py        `python3 -m axltest ...` -> runner.__main__ (one dispatcher)
    quote.py         bash `printf %q` rules (the goldens pin %q, not shlex.quote)
    tree.py          tree listing (ctest --show-only=json-v1, the tree's own ctest,
                     AXL_IT_POOL=off), configure checks, owner records, the cmake pin
    select/          what a change reaches (a subpackage, so P3's two ports never
                     shared a file): affected.py (affected-tests.py, moved,
                     P3a) and gates.py (which-gates.sh, ported, P3b; sort order
                     follows the caller's locale through strcoll, as sort(1))
    plan.py          jobs -> ctest calls: argv, env (order kept), scales, scrub list
    run.py           concurrency (x64 || aa64, then qloop), signals, logs, locks
    report.py        ctest-report.py, unchanged in behaviour
scripts/axltest                        THE command: `#!/usr/bin/env python3`, mode
                                       100755 (gate.check-py-shebang); puts
                                       test/integration/py on sys.path, calls
                                       axltest.runner's main. No .py extension, so
                                       Python can never import it in place of the
                                       axltest package.
scripts/verify.sh                      exec "$ROOT/scripts/axltest" verify "$@"
test/integration/run-integration.sh   exec "$ROOT/scripts/axltest" test --kind integration,pytest "$@"
scripts/which-gates.sh, affected-tests.py, ctest-report.py: shims to `axltest select|report`
```

The subpackage is an internal boundary, not the command's name: everything
under `runner/` is standard-library only (the no-pytest import test below
targets that subtree), and the user types `scripts/axltest`, never
`python -m` or `.runner`.

### 4.1 `axltest test`: unit, integration and pytest tests alike

Units are already CTest tests in the same trees (x64: 54 `unit.*` -- one per
binary, `unit.AxlTestMem`, plus the one-boot and multi-CPU runs -- beside 400
`integration.*`, 21 `pytest.*` and 44 `gate.*`), so one subcommand runs them
all:

```
scripts/axltest test [NAME...] [--kind unit,integration,pytest]
                     [--for PATHS] [--affected[=REF]] [--rerun-failed]
                     [--arch X64|AARCH64] [-j N] [--no-cache] [--no-build] [--pool...]
                     [--list] [--print-ctest]
```

- NAMEs are CTest names; `--kind` takes whole kinds; `--for`/`--affected`
  select across every kind. A name the tree does not register is refused, as
  `run-integration.sh` refuses one today.
- `run-integration.sh` is `test --kind integration,pytest`: the ten-set golden
  holds it byte-identical through the port.
- `verify` keeps orchestration only -- gates, both trees, qloop alone, the
  totals -- and calls the same test core for its unit and integration jobs,
  so the run logic exists once.
- **What a partial unit run proves, said:** a few unit binaries are each held
  to their own floor (`.last-pass-counts`), as `verify --apps` holds them
  today; the TOTAL ratchet and the wall-clock budget need the whole unit set,
  so a partial run prints that it did not judge them. With no pool, every
  unit binary at once takes the one-boot path (`unit.one-boot`), never fifty
  boots.

### 4.2 One test-metadata model, two sources (Mike, 2026-11-30)

A test's requirements -- arch, the pool class, builds, needs, cost, cpu,
local-only, size gates -- are ONE model, `axltest.meta.TestMeta`, whatever kind
of test it is. It has two sources:
- **a pytest test's markers** (`module`, `guest(<class>)`, `arch`, `builds`,
  ...), the destination: the way `test_tools.py` states them, read through the
  framework's own requirement parsing;
- **a bash test's `# test-meta:` header**, read by `meta.parse` with
  discover.sh's header-block rule (P1: 5,408 comparisons, all equal).

Selection, cost, the pool class and the registration see only `TestMeta`, never
which source filled it. The header source is a BRIDGE: it shrinks as P9
converts the bash tests and is deleted with the last of them -- there is no
second metadata system to keep in step.

**The runner must import without pytest**, proven by a test: `axltest.runner`
imports with pytest made unimportable, and a control in the same test shows
`axltest.cases` failing the same way, so the check can see an import that
drags pytest in.

**Interface constraints the inventories found:**
- `py/harness/test_axltest.py` loads `affected-tests.py` by path and calls
  `select_pytest` positionally. With the runner inside `axltest` that becomes
  a plain import, and the test changes with it.
- `test-pinned-cmake.sh` requires every script that runs cmake/ctest to call
  `axl_use_pinned_cmake`. `tree.py` gets the Python equivalent, and that test
  learns to check the package.
- The package stays the standard library only, with no `jq`. The shell's
  `jq`, `setsid`, `pgrep` and `flock` uses become stdlib calls.

## 5. Byte-identity: what the goldens hold, and the traps

**Pinned today:**
- run-integration: ten flag sets (`test-runner-selftest.sh:1255-1365`).
- verify:
  - the job sets of `--only=` and `--apps` (`test-gate-scoping-selftest.sh:452-580`, `vgolden`, with a jq oracle);
  - `--affected` (`test-affected-frontends.sh:164-341`).
- ctest-report: almost line for line (`test-ctest-report.sh`).

**Traps a straight translation falls into** (each gets a test before porting):
1. Bash `printf %q`. The placeholder logdir must render as
   `\<a\ fresh\ axl-runlog-stub.\*\ in\ \$TMPDIR\>/_selected.txt`.
   Python's `shlex.quote` differs.
2. Environment order:
   - x64/aa64 put `AXL_IT_POOL_AGENT` before `AXL_IT_POOL`; qloop puts it after.
   - run-integration orders LOGDIR, TIMEOUT, cache, POOL, RUN_NO_BUILD, AXL_IT_DIR, RUN_PROJECT_DIR, AXL_IT_QEMU_TMPDIR.
3. The scrub list prints as two lines per name (`-u`, then the name),
   bash-sorted within each group. The goldens run with nothing inherited, so
   neither the form nor the order is pinned.
4. Newlines in `AXL_PREP_TESTS` print as spaces.
5. `pwd -P` (tree, repo) versus `pwd` (project path, prep test paths): these
   differ on a symlinked checkout.
6. `--affected` builds even under `--print-ctest` (no `--no-build` is passed to the selector).
7. With `--for`, `--affected` or `--rerun-failed`, `--list` prints the selector's
   `for:`, `affected:` or `rerun-failed:` lines before the names.

8. Locale. which-gates' `sort`/`sort -u` follow the caller's `LC_COLLATE`:
   under en_US.UTF-8 `CHANGELOG.md` sorts before `.github/...` and `u10.sh`
   before `u1.sh`. Python's `sorted()` matches only the C locale, so the port
   chooses one order, says which, and the characterisation tests (run under
   `LC_ALL=C`) hold it.
9. Signals. SIGINT CAN be driven from a test: `env --default-signal=INT`
   restores the disposition a background job starts with (P0 drives it;
   test-runner-selftest.sh's comment saying it cannot is out of date).
10. `%q` depends on the locale (P1): under C, `é` prints `$'\303\251'`, under
    UTF-8 as `é`; within UTF-8, "printable" is glibc's rule, which disagrees
    with Python's on characters such as U+00A0 and U+200B. `runner.quote`
    follows the process's own codeset, as bash does.
11. Unicode versions differ (P1): Python 3.12 has Unicode 15.0, this host's
    glibc 15.1 -- 627 code points apart. `runner.quote` carries the
    difference, and its full code-point sweep fails the day either side moves
    (a new Python, an older glibc): that failure is the signal to update it.
12. `AXL_IT_POOL` changes WHAT a listing contains, not only whether it waits
    (P1, measured): off 526 tests, unset 525 (no `integration.pool`), `auto`
    527 (adds `integration.pool-keys`). affected-tests lists without setting
    it, so it already sees a different set from run-integration.sh -- §6 S4 is
    a correctness fix, not a tidy-up.
13. An owner record of `0` reads as live (`kill -0 0` signals the caller's own
    group); leading zeros are accepted as written; a pid over 2^31-1 is never
    live; another user's live process reads as not busy (`kill -0` gets
    EPERM). `runner.tree` matches all of it; P6 may refuse `0`.
14. CMakeCache lines split on `\n` only, as `sed` reads them -- not Python's
    `splitlines()`, which also splits on `\r`, `\x0b`, U+2028 and others.

**Unpinned** (§8 of the verify inventory: 27 items; §7.4 of the
run-integration inventory: ~15):
- verify's whole run phase: the concurrency, the qloop freshness rule, the
  `ctest-report.py` argv, report exit 2 remapped to 1, `AXL_VERIFY_KEEP`, log
  retention, signals 130/129/143, a busy tree, a failed configure;
- run-integration's refusal texts, PARTIAL banners, the wall/packing line,
  "ctest left no report", SIGINT.

Each gets a host-only characterisation test (§7, phase P0).

## 6. Decisions that are Mike's: keep, or fix after the port

Each is current behaviour, found by the inventories and pinned by no test. The
port keeps all of them byte-identical. A "fix" is its own commit afterwards
(P6), test-first.

**Decided (Mike, 2026-11-30): fix all nineteen** -- the eighteen below and V5,
added after P0 found it -- as the last column says. P0
pins each one's CURRENT behaviour too (the port must match it), each test
marked with its id, and P6 inverts that test as the fix's RED.

| # | Behaviour | Recommend |
|---|---|---|
| V1 | `verify --no-docs` is silently ignored with `--only` | refuse the pair |
| V2 | a repeated `--only` / `--apps` takes the last value | refuse a repeat |
| V3 | under `--affected`, the aa64 selector's `unit.*` lines are collected per run, not per arch | fix: per arch |
| V4 | qloop's selection is the literal `gate.qloop`, never checked against the registration | check it |
| V5 | `--qloop-verdict` is passed whenever the verdict file exists and `.qloop-start` does not (`-nt` against a missing file is true), so a run with no qloop job (`--only=x64`) reports a stale verdict left in the tree (found by P0) | pass it only when this run's qloop wrote it |
| R1 | `-j0`, `-jx`, a bare `-j` silently become nproc*2 | refuse |
| R2 | a value-taking flag swallows the next flag (`-j --list` loses `--list`) | refuse a value starting with `-` |
| R3 | `--pool=0` becomes the path `$PWD/0` | refuse |
| R4 | `--pool=off --no-pool` is refused though both mean off | accept: compare MEANINGS (P0: a value-only fix also accepted `--pool --no-pool`) |
| R5 | `--only` keeps duplicate names | refuse, naming them |
| R6 | no `--help` (exit 2, unknown option) | add one |
| S1 | a fixture `.c/.cpp/.h` under `test/integration/` counts as harness (selects everything) although its image is byte-judged | fix: not harness |
| S2 | an edit to a `test-*.sh`, `lib/*.sh`, `common-test.sh` or `test/pool/*` routes NO gate, so check-test-meta, check-test-inputs, check-exit-trap, check-pipefail-sigpipe and check-test-est never run under `--affected` | route them |
| S3 | test-meta is parsed by bash (header block) and Python (whole file: heredoc "ghost" lines leak in, e.g. `test-ctest-integration.sh:285`); a missing `arch=` means `both` in one and `x64` in the other | one parser, header rule, x64 |
| S4 | affected-tests lists a tree without `AXL_IT_POOL=off` (it can wait on the pool); which-gates uses the PATH ctest, not the tree's | one lister: the tree's ctest, pool off |
| S5 | which-gates detects renames (the old path vanishes); affected-tests uses `--no-renames` | `--no-renames` everywhere |
| S6 | a harness change with no base manifest exits 3 (unjudged) though "everything" needs no images | answer everything |
| S7 | affected-tests and ctest-report can exit 1 with a traceback (OSError, an unreadable `--expect`), outside their documented codes | exit 2, said |
| S8 | `affected-tests.py:373`'s companion-`.nsh` rule can never fire (harness wins first) | follows S1 |

## 7. Phases

Every phase lands as its own commits, each green under `verify.sh --affected`.
The selector routes a harness change to everything, so each harness phase pays
one full suite; phases are batched to keep that to one per phase.

- **P0 — characterise.** Host-only tests for every unpinned item in §5,
  written against today's shell and each sabotaged once. No behaviour change.
- **P1 — foundations.** The lazy `axltest/__init__.py` and its no-pytest
  import test; `axltest/meta.py` and `axltest/runner/{quote,tree}.py` with unit tests (pytest,
  host-only): bash `%q` parity against bash itself, over a corpus of awkward
  strings; meta parity against `discover.sh` over every test file in the tree.
- **P2 — report.** Move `ctest-report.py` into `report.py`, behind a shim.
  `test-ctest-report.sh` passes unchanged.
- **P3 — select.** `which-gates.sh` and `affected-tests.py` behind shims, ported
  byte-identical, S1-S8 not yet fixed. Their tests pass unchanged.
- **P4 — `test`.** The subcommand (integration and pytest first, as
  `run-integration.sh` runs them, then units by name and kind) plus
  `scripts/axltest` and the run-integration shim. The ten-set golden, the P0
  characterisation tests, the unit floors and a full suite are green.
- **P5 — verify.** The subcommand plus shim, its unit and integration jobs
  through P4's test core. vgolden, `--affected`, the P0 tests and a full suite
  are green.
- **P6 — fixes.** The §6 items Mike chose to fix, one commit each, test-first.
- **P8 — the no-build preview (§10).** Linker maps in the trees, and
  `select --preview`. After P6, because it reads the one change set and the
  one test-meta parser that P3 and P6 settle.
- **P7 — delete.** The shell bodies go. The shims and the docs remain; CLAUDE.md's
  "Build gates" prose is rewritten to the package.
- **P9 — convert the existing bash tests to pytest, on the `test_tools.py`
  model (§9).** After P7, so every converted test is selected, registered and
  run by the ported runner, and its metadata comes from markers (§4.2). In
  batches, each one commit (or a few), each deleting the bash scripts it
  replaces in the same change (the conversion rule); the batch order is §9's.
  The reset-class tests (axlvmpool item 120: the service-stage family,
  sshd-hostkey, console-device-errout, service-teardown-fail, crashhandler,
  efi-pack-crash) are written STRAIGHT into pytest here, never converted in
  bash first (Mike, 2026-11-30). P9 ends when no `test/integration/test-*.sh`
  is left that a pytest test could express; what remains is said, each with its
  reason, and the header source of §4.2 is deleted with the last of them.

**Subagents:**
- P0 splits by script, three agents in parallel.
- P1-P3 run in parallel in one git worktree (separate modules, separate tests).
- P4 and P5 are sequential, each by one agent, with the controller reviewing.
- Every full suite, cut-over and commit to `main` is the controller's, run in
  a quiet slot agreed with axlvmpool.

## 8. Verification

- **The goldens:** `test-runner-selftest.sh`, `test-gate-scoping-selftest.sh`,
  `test-affected-frontends*.sh`, `test-ctest-report.sh` and
  `test-affected-tests.sh`. Each passes against the shell before the port, and
  against the shim after it.
- **The P0 characterisation tests:** the same rule.
- **A sabotage per phase:** a planted defect in the package fails a golden.
- **Pyright strict** on the package, plus `gate.check-py-shebang` for the shims.
- **A full `verify.sh --affected`** at P4, P5 and P7.

## 9. Tests to pytest (separate, incremental)

**The model is `test/integration/py/tools/test_tools.py`** (Mike, 2026-11-30):
tests run on pool guests and are written the way that file is.
- **Requirements are markers, never code:** `module`, `guest(<class>)`,
  `arch`, `builds`. The pool class comes from the marker, and the `guest`
  fixture leases it. No pool is a FAIL, never a skip.
- **The test is a table of `Case` rows:** a name, the command, the exact exit
  code, and the exact `stdout` / `stderr` or exact `lines`, plus `requires` for
  ordering and `labels`. Exact strings, never substrings (CLAUDE.md's rule).
- **One CTest test per case**, which the selector judges by the images each case
  observed, so a change to `tools/grep.c` runs grep's cases alone.
- **What a row cannot express** (a background server, a host-side client,
  typed serial input, a mounted volume read mid-run) becomes a reusable
  `axltest` fixture the next row uses, never a bespoke script inside one test.

How the move proceeds (phase P9, §7):
- New tests are written in pytest, to that model, from now on.
- **Batch order:**
  1. table-shaped tests: tool exit codes and output formats (as `test_tools.py`
     was), one batch per tool family;
  2. tests a leased guest already runs whose only blocker is a fixture --
     a background server, a host-side client, typed serial input, a mount read
     mid-run -- each fixture built once in `axltest`, then its batch;
  3. the reset classes (axlvmpool item 120 is live): straight into pytest on
     `guest_resets = "allowed"` classes, with a warm-reset case (r5's fix has
     no axl-sdk test today);
  4. the harness's own bash selftests, once the runner they test is Python
     (P7) -- each becomes a pytest of the module it tests;
  5. last, the `guest=none` tests, as axltest phase 3 (booted guests) or
     axlvmpool's R3 (a class's boot Shell) makes each possible.
- **Per batch:** the pytest tests carry the bash test's every assertion, exact
  strings kept exact; each is sabotaged once (the same defect the bash test
  caught must fail the pytest one); the bash script is deleted in the same
  change; `verify.sh --affected` green.
- `test/integration/lib/*.sh` helpers that only bash tests used go when their
  last caller does.

**Inputs:** the inventories (full detail, file:line, as of 2026-11-30):
[verify](AXL-Test-Runner-Inventory-verify.md),
[run-integration](AXL-Test-Runner-Inventory-run-integration.md),
[select and report](AXL-Test-Runner-Inventory-select-report.md).

## 10. A no-build preview: the Ninja graph plus linker maps

**What Mike asked (2026-11-30):** can `--affected` be decided from the change
alone, with no build, through Ninja's source graph?

**Measured** (x64 tree, 678 images, 2026-11-30):
- `ninja -t inputs <image>` costs about 40 ms per image, 17 s for all 678. It
  needs no build: a configured tree is enough. Headers come from Ninja's deps
  log through `ninja -t deps` (`scripts/size-gate-inputs.sh` does both today).
- An image's OWN sources map exactly: `tools/grep.c` reaches 6 images, grep
  and its packaged variants.
- A LIBRARY source maps to everything: `src/fs/axl-fs.c` reaches 672 of 678
  images, because nearly every image links `libaxl.a`. The graph sees "links
  the archive". It cannot see that the linker pulls in only the objects an image
  references, or that `--gc-sections` drops more. Most changes are under
  `src/`, so the graph alone would say "everything" for most commits.

**The missing piece is a linker map.** No image records one today. A map from
the last link (`-Wl,-Map=<image>.map`) names exactly which `libaxl.a` objects
each image pulled in. From it a source-to-image table follows with no rebuild:
- `src/*.c` -> its object, through the graph;
- object -> the images whose map lists it.

The graph covers everything else: image-own sources, headers through the deps
log, link scripts, staged files.

**Design:**
- The trees' links write `<image>.map` beside each image. The x64-debug and
  aa64-debug presets only, never `axl-cc`, the installed CMake package or a
  release build.
- `select --preview` (and `verify --affected --print-ctest --no-build`) answers
  "AT MOST these tests" from graph + maps, says it is a preview, and builds
  nothing.
- The byte comparison stays THE judge before tests run. The preview never
  chooses what runs.

**Coarser than bytes, by design:**
- A comment-only or formatting change to a library file selects every image
  that links that object. Bytes select none.
- Maps describe the LAST link. An edit that makes an image pull in a new
  object shows only after relinking. That is harmless for an upper bound when
  the maps are current, so the preview says when a map is older than its image.

**Constraints to settle when building it:**
- `gate.check-flag-parity` compares link flags across the build paths. A
  tree-only `-Map` needs a deliberate, recorded carve-out there, never a quiet
  difference.
- The maps' disk cost (678 images per arch) is to be measured first.
- A test for the preview: for a sample of changes, the preview's set must
  CONTAIN the byte judge's set. A preview that ever misses a test the bytes
  select is a defect, not a coarseness.

## 11. What P0 found (2026-11-30)

P0 pinned every unpinned behaviour of the five files in four selftests
(`test-verify-characterise-selftest.sh` 64 checks and
`test-verify-run-characterise-selftest.sh` 85; `test-select-characterise-
selftest.sh` 92; `test-report-characterise-selftest.sh` 15;
`test-run-integration-characterise-selftest.sh` 92), each check sabotaged
once (about 240 in all, every one caught). Corrections to the inventories:
- verify: a TERM before the handlers are set still runs the EXIT trap (exit
  143, no message, the log dir removed); the foreign flag on an unreadable
  base has no observable effect except that an escaped guest is not reaped;
  the ctest search window is ~7 s, not 5; the busy check runs before each
  run's listing; LOGDIR's `<t>/` dirs exist only if the registration makes
  them. Three outputs (`? (not collected)`, `?s`, `--ctest-rc <t>=?`) cannot be
  reached from outside -- only a trapped non-exiting signal makes them.
- select: the `-v` reasons `unknown (no observed run...)` and `pytest
  framework` were already pinned; a `vague=` path triggers no listing; the
  map's `?` rule is a THIRD test-meta divergence (no `arch=` and no record is
  never unknown, while discovery says x64); the removed-strings regex also
  drops a removed line that begins with `--`.
- run-integration: `_CT_PID` is the `setsid --fork --wait` process, not ctest;
  an unreadable report prints ctest-report's own `cannot read` line before
  the runner's; the listing's "cannot make a temporary file" refusal exists.
- And a pre-existing red it surfaced: which-gates' DO NOT line counted every
  test name (398) where the X64 run it names has 397 (ca7fd280 fixed it).


## 12. What P4 found (2026-11-30)

`scripts/axltest test` is run-integration.sh's body (`runner/test.py`, with
`runner/run.py` for ctest-session.sh's session, tree and retention functions,
and `tree.use_pinned_cmake` for axl_use_pinned_cmake); run-integration.sh is
`exec scripts/axltest test --kind integration,pytest "$@"`, naming itself
through `AXL_TEST_AS_RUN_INTEGRATION` (its logical directory), so its
messages, its flags and its R1-R6 stay the shell's while `axltest test` adds
NAMEs and `--kind` and says `axltest test:`. Held by the golden matrix, the
P0 characterisation (92 checks), and `harness/test_runner_test.py`: 103 rows
of `--print-ctest`, `--list` and refusals, under `LC_ALL=C` and
`en_US.UTF-8`, against the bash read from git history.
- **A trap §5 did not list: bash's `=~` ranges collate.** Under
  `en_US.UTF-8`, `[0-9]` takes `٣`, `³`, `½` and `①` (and not `٩`), so
  `--timeout ٣` was accepted. The port matches by `strcoll`, as glibc does (a
  sweep of ASCII and other digits agreed with bash).
- **Python's locale coercion** (PEP 538) would export `LC_CTYPE=C.UTF-8` to
  every child and change `%q`. Only the process that STARTS Python can stop
  it (a re-exec from Python carries the coerced value on -- the review's
  `LANG=C` reproduction), so `scripts/axltest` is a `#!/bin/sh` trampoline:
  it execs the tracked `runner/__main__.py` under `PYTHONCOERCECLOCALE=0 -X
  utf8`, the caller's value carried in `AXL_RUNNER_PYTHONCOERCECLOCALE` (the
  name which-gates.sh now shares) and restored by `runner/shell.py`. The
  run-integration.sh shim does not do it again: it execs the trampoline, and
  a second wrapper would carry `0` as the caller's value. `python3 -m
  axltest` keeps the coercion its own interpreter applied, and is the one
  form that takes interpreter flags (-I, -E, -O, -W): nothing re-executes
  them away now.
- **The session is ctest's own** (`start_new_session`): no `setsid --fork
  --wait` waiter and no pgrep for ctest, so the "could not find the ctest"
  warning is unreachable; `pkill -s`, `pgrep -f` and `flock` are `/proc` and
  `fcntl` reads. `mktemp` and `nproc` are still the tools themselves (their
  messages and OMP_* rules come with them).
- **Not reproduced** (bash's interpreter, not the script): the `line N: [[:
  ...` diagnostic of an arithmetic it could not evaluate (`-j08`, `-j٣`;
  both still fall back to the default), and a death of ctest by a signal it
  did not send (`setsid --wait` turned that into its own exit and message;
  the port reports 128+N). `SHLVL` and `_` in ctest's environment differ (the
  shim's `exec` does not count as a shell level).
- **Units by name** run with `AXL_UNIT_BUDGET_SCALE=1 AXL_UNIT_NO_WRITE=1`
  (verify `--apps`'s settings) and end with `unit: PARTIAL -- ran ONLY ...`;
  `--kind unit` with no names is the registration's `verify:<arch>` set,
  listed with the pool off (unit.one-boot and the unit-mp pass). A pooled
  whole-unit run is verify's until P5 routes it through this core.
  `ctest-report.py units` renders them (`harness/test_runner_test_units.py`).

**The P4 review (2026-11-30)**, each fixed test-first and sabotaged:
- A second INT/TERM/HUP during the take-down raised inside it: a traceback,
  exit 1, and the session never KILLed, the temp base and owner record left.
  The first fix blocked the signals in the handler, which came too late when
  CPython had tripped two at once (the second review: `kill -TERM; kill -INT`
  back to back, 8/8). The handler is now IDEMPOTENT: the first trapped signal
  raises, every later one is only recorded, in the order the handlers run;
  Sessions.kill holds a run until it is gone; the progress thread is started
  with the signals blocked, so a signal never lands where the main thread's
  wait for ctest would not see it. The line and the exit are the LAST
  signal's -- bash runs each signal's trap inside the one running and exits
  from the innermost, so three signals a second apart end on the third (TERM,
  HUP, INT is 130), and two that land together start in signal-number order
  (its pending traps; CPython runs pending handlers the same way), so the
  higher-numbered one ends it (TERM+INT back to back is 143). Every case
  pinned against the bash body (the characterisation's multisig), the run
  still taken down whole. (The first fix's "lowest-numbered pending first"
  was wrong: it matched bash only when the pending signals were simultaneous
  and the lowest was also the last.) The third review closed two edges: the
  handler decides "first" BEFORE it appends, because CPython can run another
  handler at the check right after the append, and two handlers deciding by
  the record's length after it would both see two and neither raise -- the
  run would carry on; and a first signal while the traps go in, or in the
  final kill_all, is now an exit code (an outer catch around the run), not a
  traceback. Both pinned in harness/test_runner_signals.py (`nested`,
  `outside`). The fourth review's two older edges went the same way: the
  traps go in with the signals blocked (all of them, or a signal waits --
  `partial`), and a first signal after the run returned, before the exit,
  reaches module main, which answers it with the signal's code (`after`).
- A signal while ctest was being started orphaned it: the start blocks them
  from the fork until the run is held, and the child gets the caller's mask
  back. After a hangup the interrupted line to a dead tty is not fatal.
- ctest gets the caller's open descriptors (close_fds=False), as bash's did,
  and starts with no signal blocked and INT and QUIT ignored (a background
  job's), which the characterisation reads from its /proc status.
- A link to scripts/axltest from outside a checkout (~/bin) runs the
  checkout it points into; run through a checkout's own scripts/ (a
  symlinked one, a mirror of links), the checkout is the path it was run by.
- `AXL_TEST_AS_RUN_INTEGRATION` naming anything but the test/integration of
  a checkout of this command is REFUSED (exit 2): only the shim sets it.
- A run that is not run-integration's labels its own lines by what ran:
  `unit:` for unit binaries alone, `test:` for both kinds.
- The listing is read by tree.parse_listing (with the shell's refusal text
  around it): a document jq would have read but that is no ctestInfo 1.x
  listing -- two JSON texts, another kind -- is now refused, where the bash
  took its `.tests`; no output at all is still no test.
- One copy each (`runner/shell.py`): bytes and `$(...)` values, bash's $PWD
  and a script's logical directory, the coercion restore, and mktemp -- the
  tool itself for which-gates too, whose Python imitation of its message
  went. tree_current and tree_foreign are tree.py's, run.py's configure
  calls them.
- test-pinned-cmake.sh's Python scan asks the parser for a CALL
  (`lib/py-calls.py`): a docstring that names the helper no longer counts.
