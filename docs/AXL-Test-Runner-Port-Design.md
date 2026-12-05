# AXL Test Runner Port — Design

**Status:** approved 2026-11-30 (Mike): the design, the `axltest` command with
its `test` subcommand, and all §6 fixes (nineteen, with V5). P0-P8 done
(P5: §13; P6: §14; P8: §10); P9 next.
P4's exit run (2026-11-30, main 97fda07c): the whole integration label,
uncached, through `run-integration.sh` -> `scripts/axltest test` -- 396
passed, 1 UNJUDGED (test-server-reject-stall-qemu.sh, starved), 1 failed
(test-cpu-spike-qemu.sh: its spin guest got 0.41 cores at load 25, so the
positive control could not spike; it passed alone through the same runner
and through ctest). The runner's own path -- the session, the report, the
UNJUDGED count, the exit status -- held across the real run.
P5's exit run (2026-11-30, main 135ac3b8): `verify.sh --affected=@{upstream}`
through `scripts/axltest verify` -- both arches 15241, 592 integration and
pytest tests passed -- and, because which-gates routes nothing for
runner/** yet (§6 S2), `verify.sh --only=lint,gates,imggates,qloop,docs`
through the port: all green, qloop judged (181).
P6's exit run (2026-12-01, main 64e4d420): `verify.sh --affected=@{upstream}`
-- all 7 jobs, 50 unit binaries, 509 x64 tests (413 integration+pytest + 96
unit), 241 aa64 tests -- all green except aa64:test-http-rebind-storm-qemu.sh
(pre-existing aa64 TCG timing issue: 8s RESET bound, no UNJUDGED path; not
touched by P6). Both arches 15241 assertions; ratchet, budget and cross-arch
OK.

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
11. Unicode versions differ (P1): Python 3.12 has Unicode 15.0 against
    glibc 2.39's 15.1 (627 code points apart); Python 3.14 has 16.0 against
    glibc 2.43's 17.0 (4803 apart, Ubuntu 26.04). A table of the difference
    was right only until either side moved, so `runner.quote` asks the C
    library's own `iswprint_l` (ctypes, one `newlocale` per locale name,
    cached) and holds no Unicode data of its own. Its full code-point sweep
    against bash is what fails if that ever stops being true.
12. `AXL_IT_POOL` changes WHAT a listing contains, not only whether it waits
    (P1, measured): off 526 tests, unset 525 (no `integration.pool`), `auto`
    527 (adds `integration.pool-keys`). affected-tests lists without setting
    it, so it already sees a different set from run-integration.sh -- §6 S4 is
    a correctness fix, not a tidy-up.
13. An owner record of `0` reads as live (`kill -0 0` signals the caller's own
    group); leading zeros are accepted as written; a pid over 2^31-1 is never
    live; another user's live process reads as not busy (`kill -0` gets
    EPERM). `runner.tree` matched all of it; `0` is refused since P6 (§14).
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
- **P8 — the no-build preview (§10). DONE (2026-12-01, main 8488f031).**
  Linker maps added to x64-debug and aa64-debug (`cmake/AxlImages.cmake`);
  `select --preview` wired; 7 harness tests, all sabotaged and verified.
- **P7 — delete.** The shell bodies go. The shims and the docs remain; CLAUDE.md's
  "Build gates" prose is rewritten to the package.
  DONE (2026-12-01, main c2a7ea24). Exit run: `verify.sh --affected=@{upstream}` —
  all 7 jobs green (594 integration, 50 unit binaries, 15241 assertions, docs, qloop).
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
  Each batch also looks for code its tests repeat and moves it into `axltest`
  (Mike, 2026-12-01: less code in each test).
  - Batch 1 (tools: lsproto, tool help, tool version) DONE 2026-12-01: three bash
    scripts -> `tools/test_lsproto.py` and `tools/test_tool_version.py`, 68 rows.
    Shared: `axltest.tool_case` / `tool_of` / `run_tool_case` (stage exactly the
    tools a row and its prerequisites run) and `SDK_VERSION`; `test_tools.py`
    moved onto them, so each tools file is a table plus a two-line test. The
    version rows come from the `tools` goal (`cmake/AxlGoals.cmake`), not a
    directory scan: a new tool gets a row, a stray `.efi` never does. Rows pin
    whole stdout where the bash test grepped (lsproto's handle-count rows name a
    firmware singleton, so the count is exact too). Sabotaged: the shared
    `--version` line, sed's tagline, lsproto's count column. Every batch deletes
    tests a frozen fixture may name: `test-affected-frontends.sh`'s
    `selection-139.txt` is now read as a size (names that no longer exist drop
    out, >= 120 must remain), so later batches do not break it.
  - Batch 2 (text tools: cut/tr, sed, shell pipes, clip/paste) DONE 2026-12-01:
    four bash scripts and three `.nsh` -> `tools/test_text_tools.py`, 47 rows,
    one table. `tool_case` now names the `.efi` behind a pipe
    (`echo x | cut.efi …` is cut). Whole-output pins showed what the bash
    tests' `\r`-stripping and substring greps hid: cut and tr keep the Shell
    echo's `\r` exactly as GNU does, and paste returns the pipe's UCS-2 bytes
    BOM and all (clip/paste are binary-clean). Shell pipes and clip/paste were
    x64-only in bash and now run on aa64 too. Sabotaged: cut reading the raw
    UCS-2 pipe, `clip --clear` a no-op, sed accepting line address 0.
  - Batch 3 (self-test images) DONE 2026-12-01: netdiag, nic, exit-status, time,
    timer-resolution and bss-probe -> `net/test_net_live.py`,
    `runtime/test_exit_status.py`, `util/test_time.py`, `crt0/test_bss.py` (one
    file per src/ module); test-pk-verify-qemu.sh REMOVED as redundant (it re-ran
    AxlTestCrypto, whose per-binary floor in `.last-pass-counts` already fails a
    vanished assertion). The six bash scripts declared ~160 s of booted x64
    guests (three x64-only); the pytest files take 9 s on x64 and 11 s on aa64,
    both arches covered. A self-test row pins its named checks and its FOOTER
    (`38 passed, 0 failed`): the count fails a dropped check, which bash's
    `0 failed` grep could not. New in axltest: `image_case` (a build-root image,
    or `image=` for a staged script that runs one), `axl_arch` and `for_arch`
    (each arch's firmware facts: a bus number, an SMBIOS version -- batch 1's
    SMBIOS row now pins it exactly). bss-probe's objdump checks read the PE
    section table directly. Sabotaged: the minimal runtime ignoring the armed
    exit status (the v1.7.0 regression), the MAC tail kept in a bus location, a
    timer end not restoring the period, an initialized (file-backed) .bss, a
    dropped net-diag check (caught by the footer's count alone).
  - Batch 4a (the staged-SDK fixture, then four C++/libc tests) DONE 2026-12-01:
    cxx-iostreams, cxx-exceptions, libc-alloc and libc-stdio ->
    `cxxrt/test_cxx_iostreams.py`, `cxxrt/test_cxx_exceptions.py`,
    `cxxrt/test_libc.py`. They compile with the STAGED SDK on purpose (the
    packaged toolchain is what they test), so the framework grew what that
    needs: an `sdk()` marker, whose run restages the SDK first
    (`pytest.prep.sdk`, the bash prep's own `install.sh --arch all --cpp`; a
    direct run does it too) -- without it a src/ edit leaves such a test grading
    the previous build; an `axl_sdk` fixture (`axltest.sdk`: compile once per
    session, refuse a stage whose headers are not the tree's); `axltest.images`
    (PE sections, ELF section sizes and defined symbols, equal to `size -A` and
    `nm --defined-only` on both arches: no per-arch binutils). Selection: a case
    labelled `sdk` is picked by an SDK-side change as an @sdk bash test is, and
    a pytest file is picked when a checkout file it names as a string literal
    changes (the bash reader's rule; the image it compiles at test time is in
    no tree manifest). ~84 s declared per arch in bash, 16 booted guests ->
    about 3 s per file per arch, compiles included. Sabotaged: `.init_array`
    not KEPT by the _eh script, the terminate handler's wording,
    AXL_LIBC_HEAP_MAX ignored.
  - Batch 4b DONE 2026-12-01: cxx-hosted, stack-guard and jose-cc ->
    `cxxrt/test_cxx_hosted.py`, `runtime/test_stack_guard.py`,
    `net/test_jose_cc.py`; ~118 s declared on x64 in bash (plus jose-cc's own
    install.sh) -> ~9 s per arch. Reviewed, not just moved: cxx-hosted's
    "a default link names libstdc++.a" was iostreams' already, and its `nm -C`
    demangle check guarded a silent no-match the pytest form cannot have;
    stack-guard's aa64 "check" was a constant pass, and its `%fs:0x28`
    disassembly check could not fail -- the hermetic bare-metal GCC reads the
    global canary by default, flag or not (sabotage proved it) -- so it now
    asserts the flag on every library compile command, which fails when the
    flag is lost; jose-cc staged a separate TLS SDK for a split that no longer
    exists. `axltest.images` reads an archive's index and members (equal to
    `nm` on both arches, harness/test_images.py), so the hook symbols come from
    the toolchain's libstdc++.a without binutils.
  - P9 step 4, partly forward (2026-12-01, Mike: drop the tree lane first):
    run-selftests.sh ran four harness self-tests one at a time because they
    write the real trees; each writer now re-runs itself in a private project
    with freshly configured trees (`lib/private-tree.sh`), and the run went
    513 s -> 251 s. No tree there may be a link to a real one -- a linked aa64
    tree was reconfigured through its link -- and run-selftests.sh fails on a
    real tree configured from a private project.
  - Batch 5 DONE 2026-12-01 (Mike: move QEMU boots to the pool): the four
    console-device tests (16 DEBUG-OVMF boots, ~460 s summed, local-only) ->
    `util/test_console_device.py` on one `gpu_input_debug` lease: 15 rows at
    1-11 s each (~90-105 s) plus fbcon's exit row, which stays booted -- on a lease
    the Shell is a nested one the agent started, and its exit leaves the
    agent's Shell protocol installed, so fbcon's "hosted Shell gone" restore
    cannot fire (measured). `Guest.console/type/keys/qmp/screendump` drive the
    lease as a person at the console does, and `axltest.screen` (ShotCase,
    capture, run_shot_case) is the table form; waits gate on the console
    (`RESTORED` x24, `console device installed`, the reap line) instead of
    SHOT_WAIT counted from QEMU's start. Reviewed by sabotage, not just moved:
    with the eviction removed the bash take-over scenario still PASSED -- `ver`
    prints no line wider than the 80-column grid, so x >= 660 stayed black
    either way; the row now types a 100-column `echo` (detected, 1642 px).
    Every row also requires its image's `Loading driver` line in the DEBUG
    log, so the firmware-fatal check is shown to see the window (the line
    keeps 32 characters of the name). A key read-ahead cut to one key fails
    fbcon_leave_busy alone; the restore removed fails all four restore rows.
    `axlvmpool keys` only QUEUES keys: the first full verify lost the lease on
    a 106-key row (a restore waits at most 10 s for them), and a frame taken
    before its line ran would have PASSED a row judged on an absence. So
    `Guest.keys` waits out what it queued, and take_over and wide_geometry end
    with a line that writes a file the host waits for (`prove_typed`). Read
    the pool's journal (`journalctl --user -u axlvmpool`), not only pytest's
    verdict: it had six refused resets from the green standalone runs.
    The independent review then found three more rows green on ink that was
    already there (the lease's long prompt and the debug line move the layout
    the analyzer's regions assume): input_relay now proves its typed line ran,
    fbcon_edit_type and fbcon_ctrlc compare a frame taken mid-run (SNAP) with
    the last (`changed`). Sabotaged: no key delivered fails the first two, and
    fbcon's loop opting IN to Ctrl+C fails fbcon_ctrlc. (REMOVING its opt-out
    is no defect since a driver-attached loop's default is to leave Ctrl+C
    alone -- that sabotage changes nothing, in the bash test either.) The
    skip cache now keys the default pool client, as the bash cache did.
  - Batch 6 (sshd, part 1: the launcher's network bring-up) DONE 2026-12-02:
    test-sshd-start-{alldown,linkdown,nonic,nolease,race,two}-qemu.sh and
    lib/sshd-start-lib.sh -> test/tools/sshd/test_sshd_start.py, one test per
    pool class, each assertion kept with its exact string, and the bounds on
    how long a refusal takes. 12 green (x64 and aa64, ~2 min each arch);
    three sabotages of tools/sshd-svc.c (the all-down message, the Ctrl-C
    message, a -v phase) each fail the row that names it. Built for it:
    - `axltest.shell.ShellSession`: a Shell at a leased guest's console --
      typed lines, the serial console line by line (exact and regex counts,
      waits that return WHEN, markers, the lines between two), the window's
      memory verdicts; `alias()` gives a staged program a bare name, as
      common-test.sh does (the Shell appends upper-case .EFI and the share
      is case-sensitive). screen.py takes its wait and text from it.
    - `PoolCliAgent` (axltest/transport.py): a lease whose agent is on a
      SOCKET alone (axlvmpool's resident agent; the off-network classes) is
      driven through `axlvmpool exec`, whose answers were measured (status,
      or exit 77 with `outcome <name>`); its one output stream is stdout.
    - The plugin knows the classes only axlvmpool.toml defines (with their
      parent's arches), as discover.sh's lint does.
    The sshd tests' fixture is test/tools/sshd/conftest.py (`sshd_boot`) with
    sshdlib.py; the comments in axlvmpool.toml, test-discover-selftest.sh and
    test/event/axl-test-event.c that name the deleted scripts wait for a
    batch that runs everything (axlvmpool.toml is keyed as data).
    **Reworked onto /exec the same day** (Mike: use the agents fully): each
    `sshd ...` is ONE agent line, judged on its own captured stdout/stderr,
    status, duration and leak verdict -- not the console scraped between
    markers, where an earlier program's verdict could stand in for sshd's.
    `connect -r` runs `console=True` (edk2's Shell refuses it under any
    redirect, ShellParametersProtocol.c; axlvmpool's exec now says so, its
    784dc50); the serial Ctrl-C is typed while its line runs. `sshd stop`
    prints two teardowns (the driver's, the launcher's): Run.clean_verdicts
    lets a test say so. two's `sleep.efi 3` for eth1's lease was a race the
    faster exec path lost on aa64 (an address only after ~5 s): it waits with
    `netinfo.efi wait --nic 1` and asserts the address. ~80 s an arch (was
    ~2 min). Conversions from here are /exec-first; the console is for a test
    whose subject it is. Its review: the bring-up lines (sleep, netinfo
    wait) are judged too (status 0, no leak report, no heap corruption --
    end_boot judged the whole boot); each message is asserted on the stream
    it belongs to (the launcher's on stdout, the refusals and the driver's
    lines on stderr) and each line's status; the Ctrl-C row runs -v and must
    show both DHCPs running and >= 2.5 s of the line before the key, or it
    would prove only that an early Ctrl-C is honoured. ShellSession went
    with its last caller (git history keeps it for a console-subject batch);
    Run.clean_verdicts is required; a console line's streams say "console".
  - **Batch 7, sshd-sweep** (2026-12-03): test-sshd-sweep-{linkdown,nolease,
    race}-qemu.sh and lib/sshd-sweep-lib.sh -> test/tools/sshd/
    test_sshd_sweep.py, /exec-first, ~20 s a test on both arches (the bash
    declared 40-50). They open no ssh session (their subject is sshd's own
    network bring-up), so the OpenSSH-client fixture waits for the first
    batch that does. Two pieces of infrastructure came with them:
    `Guest.usb_stick(files)` -- a FAT image attached as a USB stick on the
    lease, its files keyed and credited as stage()'s; the port of
    common-test.sh's TEST_DISK2 lease path, which seven more bash tests use
    (first built over raw QMP; moved onto the pool's own `axlvmpool disk`
    the same day, which the pool's sweep removes at release and restore:
    pool-shaped work belongs in axlvmpool, Mike 2026-12-03; a stick lasts
    the lease, so a bundled lease is restored before the next test after one
    was added -- Guest.devices_added) -- and the `e1000` fixture
    (tools/sshd/conftest.py; lib/e1000-lib.sh's, still failing an x64 CI run
    without it). The linkdown Ctrl-C must land between the second dummy
    driver and the last, a window no fixed delay hits: that one line runs
    `console=True` and the key is typed when the console shows `trying
    driver D02.efi`; the line itself then shows 2-19 of 20 tried, and its
    verdict is read from the console (Checks.ran). lib/e1000-lib.sh,
    efi-rom-image.py and sshd-pool-nics.sh stay: sshd-rtk uses them.
  - **Batch 8, sshd-stuck and sshd-console** (2026-12-03): sshd-stuck is
    nine agent lines (~1 s; the bash declared 13). sshd-console is the
    first test whose subject is the serial console itself: it runs in the
    console's own Shell (guest.console(), typed on serial), because sshd
    must serve THAT Shell, and the operator's screen is still rendered by
    tmux at the console's size (~7 s; the bash declared 25). It brought the
    OpenSSH client, `axltest.ssh` (SshSession: lib/sshd-lib.sh's ssh_argv
    and ssh_open, vt_lines; ssh_keypair) and `Guest.forward(port)` (first QMP
    hostfwd_add with its own port pick; since axlvmpool item 132 the pool's
    `axlvmpool forward`, under the pool's port locks, kept once per guest
    state and dropped by restore()). Its end_boot is exact: one clean
    verdict per sshd line typed plus one per unloading stop. A sabotage that
    forced the log's console output on changed nothing observable (no log
    port, nothing written): the one that models the defect -- auto-pick
    taking the console's port -- fails the quiet-window and screen rows.
  - **Batch 15, the AxlSsh library tests begin: send-teardown** (2026-12-03):
    `axltest.ssh_selftest` is lib/ssh-hostile-lib.sh's hostile_boot and
    hostile_finish. ssh-server-selftest.efi is ONE agent line on the console,
    on a thread, with a limit of its own (`Guest.run(timeout=)`: it serves
    until its finish timer, past the 60 s line limit); its SERVER: lines are
    read from the serial log. The teardown verdict (heartbeat, the finish
    timer through the control port, the principal census, MEM-CORRUPTION 0,
    no conn_drop re-entry, one clean leak verdict) is SelftestServer.finish().
    send-teardown runs in 13 s on each arch (the bash declared 40). The
    sabotage that removed only rule 3's ST_DEAD test changed nothing: tx_detach
    orphans the ticket too. The one that models the defect, the close BEFORE
    the connection is marked dead and detached, fails the re-entry row. The
    load witness and UNJUDGED (`judge`) come with the first test that judges
    a rate.
  - **Batch 16, channel-budget, transport and window** (2026-12-03): on
    `SelftestServer`, with lib/ssh-channel-lib.sh's helpers beside it
    (GuestLog's mark-relative counts, settle, chan_open/chan_adjust/exec_req,
    nsum; a background `Peer` as any staged user). channel-budget 23 s (the
    bash declared 53), transport 10 s (60), window 24-25 s (56). transport
    boots the fixture BARE (no credentials: P1's publickey-only server) and
    now grades the teardown it used to leave ungraded. The heartbeat counts a
    first tick printed inside its window as dispatching (a test that is done
    before the fixture's first 2 s tick read "no tick" as a stall). Sabotages,
    each failing its own row: a budget wake confined to its own connection
    (the cross-connection row), no fair-share floor (the floor row), a KDF
    letter swapped (SERVICE_ACCEPT), switching back to ON_ARRIVAL not
    releasing the held window, and the held bound unchecked (overrun-empty).
  - **Batch 17, disconnect** (2026-12-03): twelve scenarios on one boot, a
    second server forwarded beside the first (`forwards=`), ssh(1) password
    logins through the askpass helper (`pw_try`, written once per boot) and
    the raw probes of ssh-hostile.py (`probe`); background peers on a
    two-worker pool, each waited for before its log is read. 27-29 s on each
    arch (the bash declared 59). Sabotages, each failing its own rows: the
    `tx_broken` argument dropped from conn_drop's linger guard (brokenflush's
    no-linger row), a failed completion ignored on a lingering connection
    (cfail's lost-run, reset-at-once and no-linger rows), and a 3 s linger
    bound (the norecv and flood bands). Removing only on_sent's
    `tx_broken = true` is no defect there: the linger has already started,
    so the guard is false either way.
  - **Batch 18, live-flood** (2026-12-03): the first port that judges a
    rate, so the load witness moved to Python (`axltest.load_witness`: run
    delay per QEMU thread from /proc, the largest single thread's growth,
    never the sum; the starvation clause's bracket held to the bash
    self-check's six fixed cases as harness tests). The pool already carried
    everything else: the guest's QEMU pid in the lease's environment
    (`Guest.qemu_pid`, None unless it names a qemu-system-*), the capture as a
    QMP filter-dump (`Guest.net_dump`, removed after; the pool drops leftovers
    at release), the firmware DEBUG log. The judge's UNJUDGED -- exactly one
    lost login with its own window's evidence -- is a skip taken after the
    teardown verdict, so a failed check still fails. 28-30 s on each arch (the
    bash declared 55). Sabotage: the eviction victim ranked by age alone
    evicts the peer parked at the host-key prompt after 333 ms while all five
    logins still get in -- the bash header's prediction, and why that peer is
    the discriminating row.
  - **Batch 19, rekey-hostile** (2026-12-03): twelve byte-level rekey
    scenarios on one boot, every transcript and count kept exactly. The
    server's rekey and tx lines and the pause audit moved to Python
    (`axltest.ssh_rekey`, the one copy of lib/ssh-hostile-lib.sh's tails and
    ssh_tx_pause_audit, for test-ssh-rekey-qemu.sh and the idle suites
    next); harness tests pin each audit rule at its boundary, and four
    sabotages of the audit each fail the test aimed at that rule. 22 s on
    x64, 30 on aa64 (the bash declared 50). Sabotage: a server that never
    holds output mid-exchange is caught by the peer's wire check (`got 92
    inside the server's exchange`, exit 3) in five scenarios -- the check
    ssh(1) cannot make. A held cap four times larger fails only held-cap. A
    server that stops refusing messages mid-exchange fails only the guest's
    refusal counts: the peer still gets its UNIMPLEMENTED, so those counts,
    not the transcript, are what catch it (as in the bash).
  - **Batch 20, policy** (2026-12-03): the D4 cap and D9 banner graded by
    a real ssh(1), every byte comparison kept. It is the one AxlSsh boot that
    ends on the fixture's OWN deadline, so SelftestServer gained
    `ending="deadline"` (no finish signal; DONE 1, DEADLINE 1, FINISH 0,
    waited for as long as the deadline has left plus 20 s; no heartbeat
    window, whose 6 s would straddle a deadline meant to fire) and
    `census=False` (default-level ssh(1) prints no `Authenticated to`, and
    the render cells must run at the default level). That is also the bash's
    SSH_HOSTILE_ABUSE=0 control, now `ending="deadline"`. 62 s on each arch
    (the bash declared 110). Sabotage, each caught by its own row: the cap
    read live instead of fixed at accept (5 prompts, not 2); a failed
    set_banner that drops the old banner (the survivor's exact bytes); the
    banner sent on every request (3 banners in one connection); a deadline
    that no longer quits the loop (DONE 0).
  - **Batch 21, session** (2026-12-03): the 17 real-ssh(1) session
    scenarios on one boot, every check kept, 28 s on each arch alone and
    44 s with both running (est=60; the bash declared 60 and once measured
    204-210 s under load). SelftestServer
    gained `session()` (the bash `sess`: stdout and stderr exactly as the
    remote end wrote them, ssh's -v log beside them for the census),
    `pk_opts()` (the one publickey spelling, which good_login now uses too)
    and `run_bounded`'s `feed` (the bash's `{ ...; } > fifo &`, waited for
    after the client ends). The rekey and idle families' `sess` are its
    next callers. Sabotage, each caught by its own rows: the parse gate off
    (0 holds; a hook nested); a session open with trailing bytes accepted;
    the session cap one low (9 ok, 2 refused). The review's harness findings are fixed: a
    feed's own failure, or a feed still running after the client, is a
    FeedError recorded as a miss (on its thread it was a warning at most),
    and stdin with a feed is refused. A close that drops the
    connection in place puts the close hook before the call returns. A cap
    one HIGH is no defect at all: the table holds AXL_SSH_MAX_SESSIONS_MAX
    (10) slots, the same as the default, so an eleventh never fits.
  - **Batch 22, channel-hostile** (2026-12-03): the 22 byte-level
    scenarios on one boot, every transcript compared whole, 39 s on x64 and
    43 s on aa64 (est=77, as the bash declared). The channel suites' shared
    lines and helpers (lib/ssh-channel-lib.sh: RCPT, OPENED, EXIT0, KEEP,
    GOT91, got91, sink_line, rep, disc_count) are now ONE copy,
    `axltest.ssh_channel`, with harness tests of their own; the window,
    channel-budget and rekey-hostile ports dropped their private copies for
    it, and the window port's ssh(1) for `srv.session`. SelftestServer
    gained `login()` (the bash `peer`, any user, either server's port) and
    the body builders `u32`, `sstr`, `chan_req`. Sabotage, each caught by its
    own rows: the adjust rule at three packets made `>=`
    (adjust-past-three-packets, and every scenario whose adjusts move with
    it); data before the start delivered (before-start, pipelined-exec, the
    whole-boot check); a packet one byte over the maximum accepted
    (oversize-packet). zero-window's CPU sampler is
    `axltest.load_witness.cpu_mcores`, with a control that moves it: a
    spinning child reads busy, a sleeping one idle, a dead pid no sample
    (reading the children's fields instead read the spinner as (0, 0)).
    `test-affected-frontends.sh` now takes its 139-test
    selection from the x64 tree's own listing: the frozen
    `selection-139.txt` had fallen to 119 live names, under its floor of
    120, as batches deleted the bash tests it named.
  - **Batch 23, rekey** (2026-12-03): the six real-ssh(1) rekey scenarios
    on one boot, every check kept, 20 s on x64 and 28 s on aa64 (est=55).
    The bash's three awk audits -- the path audit (early, late, unheld,
    slow, over), the turnaround witness and the exchange audit -- are
    `axltest.ssh_rekey`'s rekey_paths_audit, rekey_late_turnaround and
    rekey_exchange_audit, with client_rekeys and stream_pattern, each rule
    pinned at its boundary by harness tests. The review's mutation pass
    found seven rules the first tests left unpinned; each now has its
    boundary row, and three of those mutants were re-run and caught. The
    audits read their numbers from the shared TAILs' own named groups, so
    the bash's UNPARSED count -- a check no line the TAIL matched could
    fail -- is gone rather than ported. `Verdicts.judge` is the bash
    `judge`: a check resting on the peer's turnaround rate that fails with
    that rate not held is UNJUDGED; `Verdicts.conclude` (harness-tested)
    fails naming every miss AND every UNJUDGED check, else ends UNJUDGED
    through plugin.unjudged, never a pass. The line shell is driven through
    `session(feed=)`; server-rekey's silent open stdin is a FIFO held by an
    O_RDWR descriptor. The port also drops a latent bash defect: alloc's
    MEM line numbers were recorded against one mark and read against
    another. Sabotage,
    each caught by its own rows: a pre-auth KEXINIT accepted; 64 bytes
    leaked per exchange (the alloc readings diverge, and the leak
    verdict); a send-path start not holding its packet (the unheld rows
    in three scenarios). The audits' harness file is
    `harness/test_ssh_rekey_audits.py`: pytest imports test files by
    basename, so the scenario file `net/ssh/test_ssh_rekey.py` beside a
    harness file of the same name failed the tree's collection
    (`pytest.discovery-failed`), and verify refused to select.
  - **Batch 24, auth** (2026-12-03): userauth against a real ssh(1),
    every check kept, 31 s on each arch (est=80). The boot runs the
    SHIPPED penalties with nothing exempt (pen and exempt `-`, the grace
    given as its shipped 60 s, since the fixture takes no `-` there), so
    the connection order stays load-bearing; ending through the control
    port costs no connection, which is what lets this suite wait for
    SERVER: DONE and grade the shutdown the bash left out. Stronger: the
    refused-key and refused-principal lines are pinned whole, the -R and
    channel-refused lines counted whole, ssh-peer's UNIMPLEMENTED
    transcript compared entire, and the burst's slice waited for rather
    than assumed. `pw_try` gained `prompts=` (5 here: at ssh's default 3 a
    server with no cap shows 3 prompts too) and `empty_first=`. Sabotage,
    each caught by its own rows: GLOBAL_REQUEST answered whatever
    want_reply says; the audit rate limiter off (11 lines); the empty
    password reaching the hook; an unauthorized key ending the connection
    (the key-list row); a password cap of 5.
  - **Batch 25, hostile** (2026-12-03): test-ssh-hostile-qemu.sh and its
    -stall part, and lib/ssh-hostile-cases.sh, as one parametrised test
    `test_the_server_survives_a_hostile_peer[main|stall]`, 55-58 s a part
    on each arch (est 94/95). The readers it needs (the guest's penalty
    times, ssh-hostile.py's knock and hold lines, the host's socket table,
    a process state) are `axltest.ssh_hostile`, each pinned by
    harness/test_ssh_hostile_readers.py and each returning None for any
    other shape. SUCCESS_PW_RE and ENDED_RE moved into `ssh_selftest`
    beside SUCCESS_RE, one copy for the auth and hostile ports. Deleting
    the parts is a harness change (test-gate-scoping-selftest.sh named
    test-ssh-hostile-qemu.sh as axl-ssh-server.c's covering test; it now
    names test-efi-pack-release-qemu.sh, which no batch converts), so the
    harness comments earlier batches left were taken in the same run, with
    the bash helpers only the cases used (est_to_host_port, ended_by_*,
    report_ending, never_authenticated, ENDED_RE, CAP_DISC_RE). The bash
    refused a part list that left a scenario unrun; the port asserts
    PARTS covers BUDGETS at import.
    Sabotage, each caught by its own rows: MAX_AUTH_REQUESTS 22 (auth-cap);
    the signature check skipped (auth-forge and penalty); the grace never
    expiring (the second activation, after-grace and knock rows); the
    grace setter ignoring its argument (the stall band, 64 s).
  - **Batch 26, hooks** (2026-12-03): test-ssh-hostile-hooks-qemu.sh, its
    -reenter part and lib/ssh-hostile-hooks-cases.sh, as
    `test_the_server_survives_its_password_hooks[hooks|reenter]` in
    net/ssh/test_ssh_hostile_hooks.py, 38 s and 68-69 s on each arch (est
    70/111). The password-client plumbing became `ssh_selftest`'s:
    askpass_environ (with the gate and sleep the hooks need), pw_argv,
    pw_start/pw_count/pw_end for a login run in the background, and
    audit_line/audit_text_count, one copy for the hostile and hooks ports;
    finish(hook_depth=) grades SERVER: HOOK-DEPTH-MAX, which the bash
    graded in ssh-hostile-lib.sh's teardown (that block went with it).
    Sabotage, each caught by its own row: the one-hook gate removed from
    auth_may_parse (HOOK-DEPTH-MAX 3); the mid-hook latch removed (three
    mid-hook lines for the 20 s hook); the budget latch bypassed (no RETURN
    line for the blocking hook).
  - **Batch 27, idle** (2026-12-04): test-ssh-idle-unused-qemu.sh, its
    -alive and -probe parts and lib/ssh-idle-cases.sh, as
    `test_the_server_applies_its_idle_rules[unused|alive|probe]` in
    net/ssh/test_ssh_idle.py, 37-51 s a part on each arch (est 69/70/80).
    The port asserts at import that the parts cover every scenario and
    follow the one boot's order (the INFO-line pins depend on it), which
    the bash refused at run time. The readers ssh-idle-lib.sh carried for
    both idle families (drop_ms, idle_count, accepted_port, the INFO pin,
    ts_gap, within/above_within), the host-stamped peer run and the slot
    holders are `axltest.ssh_idle`, pinned by
    harness/test_ssh_idle_readers.py, so the idle-hostile batch reuses
    them; ssh-idle-lib.sh stays for those parts until then. Every drop
    time is still read off the server's own clock.
    Sabotage, each caught by its own rows: the unused timeout never firing
    (the ssh -N, larval and after-close drop rows); the restart call
    removed (after-close's exactly-3000-ms row alone); every probe sent as
    a global request (the silent-channel peer's two ignored 98s); answers
    not counted as hearing the peer (alive-ssh-answers: 2 probes, dropped,
    exit 255); the silent drop a tick early (both 6000-10000 ms bands and
    probe counts).
  - **Batch 28, idle-hostile** (2026-12-04): test-ssh-idle-hostile-pause,
    -control and -churn-qemu.sh and lib/ssh-idle-hostile-cases.sh, as
    `test_the_idle_rules_bound_hostile_peers[pause|control|churn]` in
    net/ssh/test_ssh_idle_hostile.py: x64 49/36/25 s and aa64 53/38/25 s
    a part against the bash's 51/42/33 and 54/45/33 (est 84/71/55, the
    bash's). The parts are asserted at import to cover every scenario in
    the one boot's order, as batch 27's. It reuses `axltest.ssh_idle`, which
    gains the readers around a paused peer (stream_sends, probes_between,
    chan_probes_around_pause, chans_open_at_line, server_ms, line_of,
    wait_probe_quiet -- timed on the host's clock, so its quiet stretch is
    never shorter than asked -- paused_transcript, norm, answered), and
    `axltest.load_witness` gains host_load_sampler / host_contention_factor
    (HostLoadSampler, contention_factor) for pause-mid-rekey's load-scaled
    bound; each pinned in harness/. Their last bash users gone,
    ssh-idle-lib.sh and ssh-channel-lib.sh are deleted, and so are
    ssh-hostile-lib.sh's rekey and tx tails, its pause audit, stream_file
    and the HOSTILE_SCENARIOS_ALL check (axltest.ssh_rekey is the one copy).
    Every drop time is still read off the server's own clock.
    Sabotage, each caught by its own rows: the silent drop never firing
    (paused-half-close's band, INFO, CONTROL and follow-up rows); the
    silent drop a tick early (its 6000-10000 ms band alone, 4564 ms); a
    keepalive not held in our exchange (held-in-rekey: `got 80 inside
    the server's exchange`, rc 3); a probe queued while paused (the
    no-probe-after-the-pause row alone); the unused clock restarting on
    any started channel's free (churn's last-release and exactly-3000-ms
    rows); a half-closed session counted as unused (the eof variant's
    two rows, rc 4).
  - What boots cost, measured 2026-12-01 (the full verify of 10562942's
    parent): 2.5-3 s each, 22% of the booting tests' wall (x64 291 of 1294 s,
    aa64 225 of 1044 s); the rest is waits inside the tests. Half of the boot
    time is the service-stage family, whose subject is the boot. So a wait cut
    is the first lever, the pool the second: test-crashhandler.sh's crash boot
    now ends on the handler's last line instead of its 25/85 s timeout.
  - Where helpers live: in `axltest.cases` / `axltest.plugin`, imported from
    there. `axltest/__init__.py` is a HARNESS file (the runner imports the
    package), so a new re-export there selects every bash test; a framework
    file selects only the pytest tests.
  - Comments in harness files that name a converted bash test wait for a batch
    that runs everything anyway (classes.toml is keyed as data: even a comment
    there re-keys every cached pytest test); batch 4a, whose CMake change does,
    took the two batch 3 left.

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

**The model is `test/tools/test_tools.py`** (Mike, 2026-11-30):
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
- **Where a converted test goes:** its module's directory (§17, module first).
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

**P8 settled (2026-12-01):**

- **Map flag:** `ld`'s `-Map=<image>.so.map` (not `-Wl,-Map=`, which is for the
  GCC driver). Added as a `$<$<CONFIG:Debug>:...>` generator expression in
  `cmake/AxlImages.cmake`'s `axl_efi_image` with a matching `BYPRODUCTS`
  declaration. Pack-stub images (`.stub.so`, linked by `AxlWrapEfi.cmake`) have
  no maps.

- **Disk cost measured** (2026-12-01, 287 non-stub images per arch):
  - x64-debug: 287 map files, **268 MB** (the 287 `.so` files are 453 MB)
  - aa64-debug: 287 map files, **274 MB**
  - Combined overhead: ~542 MB per full debug build, ~59% of the `.so` size.

- **`check-flag-parity` carve-out** (`scripts/check-flag-parity.py`): `-Map=` is
  NOT in `CRITICAL_LD_FLAGS` and is NOT in `AXL_LDFLAGS_EFI` (it is a generator
  expression inside `add_custom_command`'s COMMAND, which `cmake_set()` never
  sees). The gate cannot observe it; a comment in the script records this
  intentional carve-out explicitly.

- **`select --preview`** (`axltest.runner.select.affected.preview()`): uses
  the maps for library sources (parse `Archive member included` section,
  `libaxl.a(<obj>.c.obj)`) and `build.ninja` for image-own sources (two maps:
  `obj_base → {so_rel}` from `CUSTOM_COMMAND` rules, `obj_base → src_path` from
  `C_COMPILER` rules). One notable trap: `line.split()[1]` from a Ninja
  `C_COMPILER` rule carries a trailing `:` (the rule separator), which must be
  stripped before `Path(...).name`.

- **Containment test** (`test/harness/test_runner_select_preview.py`,
  7 assertions): (A) harness change → both return everything; (B) library source
  (`src/mem/axl-mem.c`) → preview non-empty; (C) image-own source
  (`tools/grep.c`) → preview non-empty. Control sabotaged with `sabotage.sh
  --expect-fail`, each caught. Full bytes-vs-preview containment for a non-empty
  bytes set requires a build cycle; the test covers it via the current harness
  diff (both select everything, containment trivially holds) and notes the
  limitation.

- **Not wired yet:** `verify --affected --print-ctest --no-build` does not call
  `preview()` yet; that is a follow-up once the CLI interface stabilises.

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
`en_US.UTF-8`, against the bash read from git history (recorded since: §15).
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

## 13. What P5 found (2026-11-30)

`scripts/axltest verify` is verify.sh's body (`runner/verify.py`);
scripts/verify.sh keeps its header -- `--help` prints it, up to the blank
line before the shim's own paragraph -- and ends `exec "$SCRIPT_DIR/axltest"
verify "$@"`, naming itself through `AXL_TEST_AS_VERIFY` (its logical
directory), as run-integration.sh does through `AXL_TEST_AS_RUN_INTEGRATION`.
Run without it, the refusals and the interrupted line say `axltest verify:`.
Held by the P0 characterisation (64 checks, unchanged; the run phase's 85 plus
13 new ones, below), the golden matrix of test-gate-scoping-selftest.sh,
test-affected-frontends*.sh, and `harness/test_runner_verify.py`: 90 rows of
`--print-ctest` and refusals -- 86 in a stub checkout (lib/verify-stub.sh)
and 4 against this checkout's real trees -- under `LC_ALL=C`,
`en_US.UTF-8`, `LANG=C` and `env -i`, against the bash read from git history
(recorded since, §15, which lists today's normalisations). The one then: the log directory's random suffix, which `--print-
ctest` prints and no two runs share.

**What the jobs reuse, and the one refactor.** The run is the test core's:
`run.Sessions` (start, wait, kill, take-down, own; plus `wait_any`, new,
cts_wait_any), `run.tree_current` / `tree_base` / `reap_after` / `run_mark`
/ `run_prune` / `inherited` / `child_env`, `tree.use_pinned_cmake` /
`tree_busy`, `quote.bash_q`, the selector-line rules, and P4's signal
machinery. That machinery moved, under test protection, from `test._Runner`
into a base class, `test.Front` -- the idempotent handler, the traps
installed with the signals blocked, the take-down and the LAST signal's line
and code, and `guarded()`, the run phase with an exit code (never a
traceback) outside the wait; a front end supplies only `interrupt_line`.
`test.entry()` is main's old prologue (the signals ignored at entry, SIGINT
and SIGPIPE to their defaults, the caller's collation). The names the signal
simulator reaches (`_Interrupted`, `r.signals`, `r._install_traps`) are
unchanged (`IGNORED_AT_ENTRY` is public since the review, as `Exit` and
`Interrupted` are), and harness/test_runner_signals.py, the
run-integration characterisation (92) and test-runner-selftest.sh passed
unchanged. The table is still `ctest-report.py verify` (report.py), run as a
child as before (the stub python3 records its argv).

**Characterised against the bash first, then the port:**
- *Signals after the first* (`multisig`, 10 checks): during a take-down a
  TERM-ignoring ctest holds open, the line and the code are the last
  signal's; two sent at once end on the higher-numbered one; the session,
  the temp base and the owner record go either way -- P4's rule, held for
  verify.
- *A signal during a foreground command* (`deferred`, 2 checks): bash runs
  the trap only after the command it waits for, so a TERM during the report
  lets the report print its table, THEN exits 143, logs kept. The port blocks
  the trapped signals around the run phase's foreground commands (the report,
  the tree_base listing, the quiet slot's `sleep 1`, the reap) and the report
  starts with none blocked.
- *A signal before the traps*: bash's default action still ran its EXIT
  trap, so the log directory went and the exit was the signal's (P0's
  "TERM before the runs"). The port installs a handler at the same point (the
  log directory made) that removes it and dies by the signal itself.

**Not byte-identical, deliberately or because it cannot be:**
- *The session is ctest's own* (P4's model): a ctest is held by its pid, so
  the bash's 5 s search for a process named ctest under its setsid waiter --
  and its "could not find the ctest" warning, after which aa64 started ~5 s
  late -- is gone. Four checks of the run characterisation say so now (the
  `green` session check reads the runner as ctest's parent; `discover` pins
  no warning, aa64 starting with x64, and a renamed ctest still taken down).
- *bash's interpreter*: a command that cannot run is said as `verify.sh:
  CMD: why`, not bash's `line N:` diagnostic; an unquoted `$APPS_SPACED`'s
  glob expansion is reproduced (Python's glob, bash's collation order), not
  bash's every pathname-expansion option.
- *jq*: verify.sh read each listing with jq; the port reads it with `json`.
  The prep-users error keeps jq's text, `jq: error (at FILE:LINE): ...`, its
  LINE as jq counts it (the newlines up to the character after the
  document); a listing that is not JSON at all -- which ctest never writes --
  is refused as one that cannot be read, without jq's own parse messages.
- *A failed mktemp* is refused (`cannot make a log directory`, exit 2);
  the bash went on with an empty `$OUT`.
- *A SIGINT sent to verify alone* while a pre-run foreground command runs
  (the selector, a listing): bash waited for the command and, the command not
  having died of SIGINT, carried on; the port dies by the signal, as for TERM
  and HUP. A Ctrl-C (the whole process group) ends both the same way.
- `SHLVL` and `_` in ctest's environment (as P4: the shim's `exec` is not a
  shell level); `OLDPWD` is set as bash's `cd` set it.
- *A relative `--help`*: bash's awk read `${BASH_SOURCE[0]}` AFTER its `cd`
  to the checkout, so `../x/scripts/verify.sh --help` from elsewhere failed
  (awk's "cannot open", exit 0); the port reads the shim by its absolute path
  and prints the help.
- *The reap defers a signal for its whole length*: the port blocks the
  trapped signals around `reap_after` as one foreground command (up to its
  10 s grace); bash deferred a trap only per command (its `pgrep`s and
  `sleep 0.25`s) and could run it between them.
- *A later signal during an interrupted run's cleanup* is only recorded: the
  code is the interrupt's. bash ran a trap again inside its EXIT trap, so a
  signal there could change the code.

**Found by the P5 review, each fixed test-first (characterised against the
bash, then matched; the run characterisation's sections `multisession`,
`handover`, `cleanup-signal`, `fgstatus`, `sigmask`, `oserror`):**
- A first signal during the EXIT-trap cleanup (a green run's logs being
  removed) was a traceback, exit 1, the directory half removed. The cleanup
  now runs under the traps as a foreground command, as bash's `rm` was: it
  finishes, then the interrupted line and 143.
- A foreground child killed by signal N is `$?` 128+N (`shell.status`) at
  every foreground site of both front ends; subprocess's -N had made a
  report killed by SIGPIPE exit 243, not 141, and messages say `(exit -15)`.
- Signals with more than one session (both trees at once; aa64 collected
  while x64 runs; during qloop; during the 1 s before it) are pinned.
- Every foreground child -- the tree_base listing included, which inherited
  the deferred INT/TERM/HUP -- starts with the mask the process STARTED with
  (`test.ENTRY_MASK`), as bash's children did; not an empty one.
- The take-down asks ownership again for each run right after its kill,
  before reaping or removing anything: a run that ended during another's
  10 s grace may have had its tree claimed by another run, whose base and
  owner record bash then removed. A fix, not a port (bash had it too).
- A run-phase step that cannot write (the log directory gone) is said and
  the run goes on, as the shell's did: the expect file
  (`verify.sh: PATH: why`, bash's redirect message without its `line N:`),
  `.qloop-start` (the `touch` tool itself, its own words), a ctest whose
  output file cannot be opened (said, status 1). Any other OSError is said,
  exit 1, logs kept -- never a traceback.

**Left as it was (P6's):** V1-V5, each pinned by the characterisation as it
is today.

## 14. What P6 did (2026-11-30)

One commit per §6 fix, test-first: the characterisation check that pinned
the old behaviour (marked with the fix's id) is inverted in the same commit
and was the RED; a parity-corpus row the fix changes is marked `!<id>` and
asserts the port now DIFFERS from the bash (harness/test_runner_*.py; since §15,
the recording does).
- **S2, extended** -- which-gates routes the gates job (`gates,imggates`) for
  `test/integration/*.sh` (the tests, common-test.sh, their runners),
  `test/integration/lib/*` and `test/pool/*`, whose gates (check-test-meta,
  -test-inputs, -exit-trap, -pipefail-sigpipe, -test-est,
  -size-gate-paths) read them. And it routes EVERY job for the runner --
  `py/axltest/runner/**`, `py/axltest/__init__.py`, `py/axltest/meta.py`
  (its selection reads it) and the shims that exec it (scripts/axltest,
  verify.sh, which-gates.sh, affected-tests.py, ctest-report.py,
  run-integration.sh): the runner runs every job, and since it left
  scripts/ in P1-P5 a runner-only change had routed `jobs=` (the P5 exit
  run), so `verify --affected` ran no lint, gate, imggate or qloop job.
- **S1** -- a fixture source beside the tests (`test/integration/*.c`,
  `*.cpp`, `*.h`) is no longer harness (lib/test-cache.sh's
  `_tc_harness_files`, which the selector and both caches read): the image
  built from it is judged by its bytes, and a test that compiles one itself
  names it, an input. which-gates routes it to lint (`lint,gates`), which
  lints test/integration/*.c. **The review's C1:** "names it" was first
  true only of a literal `$PROJECT_DIR/...` path, while twelve tests
  compile ~20 fixtures as `$SCRIPT_DIR/x.cpp` -- so after S1 an edit to
  cxx-hosted-selftest.cpp selected no test at all. `_tc_literal_inputs`
  now also reads a test's own directory (`$SCRIPT_DIR/x`, `$TESTS_DIR/x`,
  `"$(dirname "$0")"/x`: test/integration/x). Those tests compile into a
  temporary directory and record that image (run-qemu.sh), which is gone by
  the next run, so they have no key before or after: never cached, now
  SELECTED by the fixture (`input: test/integration/<fixture>`).
- **S8** -- a test's companion `test-*.nsh` is no longer harness: the skip
  cache keys it for its own test (cache_key; `test_use_nsh` reads it by
  name, never a literal path), and the selector's companion rule
  (`input: test/integration/<stem>.nsh`) now fires -- that test alone, where
  every test ran before.
- **S3** -- one test-meta parser on the Python side: scripts/test-images.py
  (the image map: builds=, guest=, leases=, the `?` rule's arch=) and the
  selector's `runs_on` read a header through `axltest.meta`, discovery's
  rule -- the header block only, a missing `arch=` is x64. A heredoc's ghost
  `guest=` no longer ties a test to the agent, a test with no `arch=` no
  longer runs on AARCH64 to the selector, and with no current record it is
  unknown (`?`), as an `arch=x64` one is. `runs_on` takes the script
  (`runs_on(script, arch)`); scripts/symbol-estimate.py and
  lib/runs-on-probe.py call it so.
- **S3, the lint's presence check** -- `discover.sh --lint`
  (gate.check-test-meta) asked whether a test HAS a test-meta header with a
  whole-file `grep '^# test-meta:'`, so a test whose only such line was a
  heredoc's passed with no header at all. It asks `test_meta_has_header`
  now: the header block, as every field is read.
- **S3, the ghost `arch=` lines** -- three selftests (test-discover-,
  test-runner-, test-select-characterise-selftest.sh) had no header arch=,
  and their first fixture heredoc said `arch=both` or `x64`: what any
  whole-file reader would take for the file's own. Each states
  `# test-meta: arch=x64` now, and harness/test_meta.py holds that no
  test-*.sh reads a different arch= whole-file than through its header,
  nor a discovered test any field.
- **S4** -- one lister for both selectors: the tree's own ctest (its
  CMakeCache.txt's `CMAKE_CTEST_COMMAND`; which-gates ran the PATH's),
  `AXL_IT_POOL=off` (affected-tests inherited the caller's, and the pool
  mode changes what a listing HOLDS -- off, unset and auto each register
  other fixtures: 538/537/539 x64 tests here; the selection-relevant
  names and `guest:` labels were measured equal, so no selection moved,
  but nothing now depends on that), and `AXL_IT_DIR`, `AXL_PYTEST_DIR`,
  `RUN_PROJECT_DIR` dropped (affected-tests kept the last). The argv is
  `tree.lister_argv`, the environment `tree.selection_env`. A tree whose
  cache names no ctest is `unlisted=` to which-gates, said.
- **S5** -- which-gates reads the change set `--no-renames`, as
  affected-tests does: a rename is its old path deleted and its new one
  added, so a gate-routed file moved away still routes its gate (it routed
  nothing: `jobs=`). The removed-strings diff keeps git's rename detection
  on purpose: a moved file removes no string, and read `--no-renames` its
  every quoted string would read as removed.
- **S6** -- a harness change with no base image manifest selects
  everything (exit 0) where it was exit 3: everything needs no image. The
  manifest is looked for only when the answer needs the images (exit 3 is
  still the refusal there, its control pinned), and the image map is built
  only then too.
- **S7** -- an input neither front end expected to fail on is exit 2, said,
  never exit 1 and a traceback (exit 1 reads as "a test failed"):
  ctest-report's `--expect`, `--expect-x64/-aa64` and `--qloop-verdict`
  through `report.read_input` (`ctest-report: cannot read PATH: <why>`, as
  an unreadable `--junit` is said), and an OSError inside affected-tests'
  readers (`affected-tests: cannot read PATH: <why>`).
- **V2** -- verify refuses a repeated `--only` or `--apps` (`--only given
  twice; name every job in one.`, `--apps given twice; name every binary in
  one.`), as it already refused a second `--affected`: the last one won,
  silently dropping the first. The help says each is taken once.
- **V1** -- verify refuses `--no-docs` beside `--only` (`--no-docs and
  --only both choose the jobs; leave docs out of --only instead.`): it was
  silently ignored there, and a docs job `--only` named ran. `--no-docs`
  alone, and under `--affected` with no `--only`, is unchanged. The help
  and CLAUDE.md say so.
- **V3** -- under `--affected`, each arch runs its OWN selector's unit
  binaries (`Verify.apps_of`): they were collected per run, so the aa64
  selector's ran on x64 and x64's on aa64. When the arches' sets differ the
  line says each (`verify: --affected: x64 A; aa64 B (the change since
  ...)`); an arch whose selector names none runs no unit job and says so
  (`no aa64 unit binary changed`), as both arches with none already did.
  `--apps` (one list for both) is unchanged. The report is handed the
  union as `--apps` and, when the arches' lists differ, each as
  `--apps-x64`/`--apps-aa64` (the review's I1: handed the union alone,
  x64={A,B} aa64={B} failed the aa64 row "not registered: A" and called
  the compare a MISMATCH): each row is judged by its own list, the
  cross-arch compare is over the binaries both ran ("not compared" when
  none), and the PARTIAL and NOT RUN lines name each arch's.
  test-affected-frontends.sh and the run characterisation had
  pinned the union and are updated with it.
- **V4** -- qloop's selection, `gate.qloop`, is checked against the x64
  tree's registration (the x64 run's listing when there is one, else a
  listing of its own): a tree that cannot be listed is refused (`cannot
  list ...`), and one that does not register `gate.qloop` is refused by
  name, where both printed the literal and ran.
- **V5** -- the report is handed `--qloop-verdict` only when this run's
  qloop wrote it: qloop ran, its `.qloop-start` exists, and the verdict is
  newer. `-nt` against the missing `.qloop-start` of a run with no qloop
  job was true, so `--only=x64` reported a stale verdict left in the tree.
- **R1** -- `-j` refuses a budget that is not a whole number of 1 or more
  (`-j '0': want a whole number of CPU slots, 1 or more`): `-j0`, `-jx`,
  `-j 0`, `-j00`, `-j08` and a bare `-j` were the default budget, nproc*2,
  silently. The run-integration corpus learns the `!<fix>` mark.
- **R2** -- a value-taking flag (`--arch`, `--timeout`, `--logdir`, `-j`,
  the space forms of `--only`, `--for` and `--kind`) refuses a value that
  starts with `-` (`--arch takes a value, not the option '--list' after
  it`): it swallowed the next flag (`-j --list` lost `--list`, `--logdir
  --list` logged to `$PWD/--list`).
- **R3** -- `--pool=0` is refused (`--pool=0 is no socket and no keyword
  (1, auto, off) -- --no-pool turns the pool off`): it was the socket path
  `$PWD/0`, though `AXL_IT_POOL=0` means "boot" everywhere else.
- **R4** -- `--pool` beside `--no-pool` contradicts only when they MEAN
  different things: `--pool=off --no-pool` (either order) is accepted as
  off, where it was refused; `--pool`, `--pool=1|auto|SOCK` beside
  `--no-pool` is still refused (a value-only fix would have let
  `--pool --no-pool` through -- P0's finding, pinned).
- **R5** -- `--only` naming a test twice, in any of its spellings
  (`test-a`, `test-a.sh`, a path), is refused by its CTest name, every
  duplicate named once: it was selected, prepped and run twice. `axltest
  test`'s NAMEs take the same refusal.
- **R6** -- `--help` and `-h` print the usage and exit 0, at their position
  (an unknown option before refuses first; nothing after is read):
  run-integration.sh's header comment for the shim, as verify's `--help`
  reads its own, and `axltest.runner.test`'s docstring for `axltest test`.
  They were unknown options. `--help` joins the refusal's `known:` line.
- **S3, follow-on: the parser is runner code** -- with S3,
  scripts/test-images.py and the selector read `axltest.meta`, so
  lib/test-cache.sh's `_tc_harness_files` names `py/axltest/meta.py` beside
  the runner: an edit to it misses every skip-cache key and selects
  everything, as an edit to any other code a scripts/ tool runs does (it
  had been the pytest framework's: pytest tests only).
- **A deleted runner file is harness** (an edge P3 left): affected-tests'
  deleted-path rule took nothing under py/ for harness, so a DELETED
  runner file read as the pytest framework's -- pytest tests only, where an
  edit to the same file selects everything. The runner's paths
  (`DELETED_RUNNER`, the cache's rule for py/) count now; the rest of py/
  is still the framework's.
- **run-selftests.sh's failure report** -- a failed self-test's report
  prints every line of its log that says FAIL, numbered, then the tail: it
  printed only the tail, and deleted the log, so a flaky FAIL above the last
  20 lines (test-select-characterise-selftest.sh, 91/92 once) could not be
  read. test-run-selftests.sh drives it on a stub directory
  (`AXL_SELFTESTS_DIR`).

**Decided after P6 (Mike, 2026-12-01):**
- **Every shell and Python file routes the gates job.** check-exit-trap and
  check-pipefail-sigpipe read every tracked file that is shell -- named
  `*.sh`, or with a `#!` line that runs bash or sh, anywhere in the tree
  (axl_shell_lex.is_shell, which which-gates now asks rather than copies);
  check-py-shebang reads every tracked `.py`. So each routes `gates` on top
  of whatever its directory routed (scripts/build-docs.sh: `gates,docs`;
  a pytest file or the framework: `gates`). Found besides: check-nul reads
  EVERY tracked file, and check-awk-portability every file under scripts/
  and test/integration/ -- by that rule every change would route the gates
  job; not done, the owner's call.
- **An owner record of `0` is no owner** (§5 trap 13): `kill -0 0` signals
  the caller's own process group, so `0` read as live and the tree as busy.
  Refused in both readers (ctest-session.sh's `cts_tree_busy` and
  runner.tree's `read_owner`, held equal); a leading-zero pid (`0123`) is
  still that pid.
- **The runner keeps routing the docs job** (no change).

**Open, for P9:** record the host files each test actually opens
(testmon-style, per pytest case) so selection covers host-side inputs
without hand-declared lists; derived dependencies stay the source of truth,
every hand declaration gets a detector.
- **The review's M3** -- `_tc_literal_inputs` also reads every lib/*.sh a
  test sources (discover.sh's `test_sources`): a lib runs as the test, so a
  file it names is the test's input. lib/http-test-lib.sh compares
  test-http.nsh for test-http-client.sh, which S8's companion rule alone
  keyed for test-http.sh only.
- **The census S1 lacked** -- test-fixture-census.sh (lib/fixture-census.py)
  holds that every fixture beside the tests (`*.c`, `*.cpp`, `*.h`,
  `test-*.nsh`) is reached by some test's key or a build tree's graph
  (`ninja -t inputs all`, `-t deps`), and that every one a test -- or a lib
  it sources -- names through its own directory or `$PROJECT_DIR/test/
  integration/` is in THAT test's key, parsed independently of the reader.
  Its controls (a stub checkout: an orphan, a graph-only fixture, a reader
  that keys nothing, a reader or graph that cannot answer) show it can
  fail; reverting C1's or M3's reader change fails it on this tree.
- **The review's M2** -- a DELETED fixture source or test .nsh is judged
  as an edit to it is: by the tests that still name it (the selector reads
  `_tc_literal_refs`, the key reader's names whether or not the file is
  there) or by its own test -- no longer as harness (everything), which an
  edit to one is not since S1 and S8.
- **The review's M1** -- the selector's own readers (scripts/test-images.py,
  scripts/image-manifest.py, lib/test-cache.sh, lib/build-products.sh) route
  every job, as the runner does: they decide what is selected.
- **The review's M4** -- S7's refusals also take a file that is not UTF-8
  text (a UnicodeDecodeError was still a traceback): ctest-report says
  `cannot read PATH: not UTF-8 text`, affected-tests says so for a listing
  and for any file a reader meets mid-selection; and an OSError is said by
  its reason (`strerror`) once, where `{exc}` repeated the path.
- **The review's M7** -- test-run-selftests.sh runs the real
  run-selftests.sh inside the suite, whose host-wide stray-guest check
  would count every other test's guest: its stub run sets
  `AXL_SELFTESTS_NO_STRAY_CHECK`, which skips the check and its probes (so
  no decoy is started) and says so; it is refused without a stub
  `AXL_SELFTESTS_DIR`, since the real self-tests' verdict includes what
  they leave behind.

## 15. The parity corpora are recorded (2026-12-02)

Until now each row of the three parity corpora ran the old bash, read from git
history, beside the shim. With the Python the implementation, the bash run was
paid on every verify and proved the same thing each time. Each row's answer is
now RECORDED (harness/fixtures/<corpus>-golden.json, harness/parity.py) and the
tests run the shim alone:

| file | before (alone) | after (alone) |
|---|---|---|
| test_runner_select_gates.py | 190 s | 11 s |
| test_runner_test.py | 62 s | 37 s |
| test_runner_verify.py | 41 s | 28 s |

In a cold full verify (one run each way, 2026-12-02): x64 987 -> 890 s, its
runner tests 1,479 -> 715 s of slot time and all its tests 10,820 -> 9,925 s;
aa64, which runs none of the three, 552 -> 544 s.

- **What still compares with the bash:** harness/record_goldens.py, by hand. It
  runs both over the same inputs and records nothing for a corpus unless every
  unmarked row agrees byte for byte and every `!<fix>` row differs. The verify
  does not, so a recording made from a wrong shim would stand: a change of the
  JSON is reviewed as a change of the output.
- **A marked row is now exact.** It asserted only that the two answers differ.
  That hid one: `--pool=off --no-pool`, a refusal in the bash, has RUN the stub
  tests since R4 (the corpus says no row starts a run). It is a `--print-ctest`
  row now.
- **which-gates runs over frozen inputs**, or every new test would change its
  answers: one commit's files (FROZEN) as a repository of their own, the tree
  listings that commit registers, and a stub symbol estimate (the live one took
  up to 15 s a call, on both sides). FROZEN must stay in history, and be
  late enough to show every `!<fix>` (an earlier one lacks the labels !IMAGE
  reads). No longer covered: a real ctest's JSON, the real pin helper and
  symbol-estimate.py under which-gates, and the live tree's own paths
  (test-gate-scoping-selftest.sh runs the live checkout).
- **A run takes nothing from its caller that changes an answer:** no GIT_* (a
  GIT_DIR once sent the frozen repository's commit into the caller's branch),
  no LANGUAGE or OMP_*, a work directory under /tmp whatever TMPDIR is. The
  normalisations: the work directory, the checkout, the default `-j` (checked to
  be nproc*2), the log directory's suffix; and, against the bash alone, verify's concurrency words, so the recording holds its `-j`.
- **A stale mark is seen by the recorder only:** a mark is not part of a row's
  key, so adding or removing one changes no recorded answer.
- **Eight rows keep the bash** -- four of run-integration's over the real
  registration, four of verify's over the real checkout: their answer is the
  live tree's own listing, which no recording can hold.

## 16. The skip cache's key readers are Python (2026-12-02)

`cache_readers`, the harness/named/literal answer every selection asks for
each of ~400 bash tests, ran lib/test-cache.sh's readers in one bash process:
~20 ms of forks per test, 8 s of every `select` (both arches, every
`verify.sh --affected`), and 6-8 s of each `preview()` call. They are now
`scripts/axl_cache_keys.py`, stdlib-only, and the ONE copy: the `_tc_*`
functions are one-line calls to its CLI (so the bash key and its golden are
unchanged), `affected.py` imports it, and `test-cache.sh --literals` (the
gate, the fixture census) is its `table`. Measured on a quiet host:

| | before | after |
|---|---|---|
| the readers over every test (394) | 15.1 s | 0.6 s |
| `affected-tests.py --no-build` (a harness diff) | 8.4 s | 0.7 s |
| `gate.check-test-inputs` | 20.9 s | 11.5 s |
| harness/test_runner_select_preview.py | 61 s | 13 s |
| one key's readers (cache_key, per test) | ~54 ms | ~45 ms |

- **Parity before the switch:** every reader's answer for every test in the
  tree (10,456 lines) was byte-identical to the bash's; that comparison failed
  under each of three sabotages of the Python. The committed guard is
  harness/test_cache_keys.py: a fixture tree holding every rule the readers
  state (symlinks, dot directories, `__pycache__`, the chain of named tests,
  each literal spelling, build/out/stage/`..`, a directory, a deleted name, an
  unreadable file), each answer exact, run through the CLI AND the bash
  wrappers; six sabotages of the module fail it.
- **One behaviour changed:** `_tc_named_tests` read a test it could not open as
  naming nothing (its grep ran in a process substitution, whose failure is
  lost). That is now an error -- no key, so the test runs.
- **A fixture tree that copies lib/test-cache.sh copies the module** to its
  own `scripts/` (test-test-cache.sh, test-check-test-inputs.sh,
  test-fixture-census.sh); one that does not gets no key, as before (its
  `find scripts ...` failed there too). The reduced-PATH control in
  test-test-cache.sh caught that the key now needs `python3`.
- **Also:** each `Line` of a cached `Scan` keeps its shell tokens
  (scripts/axl_test_inputs.py; test-images.py's ScanCache VERSION 2), so
  `map_tests` no longer lexes every test twice (~1.4 s of each call).
- **Routed as the runner:** which-gates sends an edit to the module (and to
  scripts/axl_test_inputs.py, which test-images.py imports -- missing before
  this) to every job, as lib/test-cache.sh was (`_RUNNER`, pinned in
  test-select-characterise-selftest.sh). The review found it absent.
- **The review's other edges:** a file name that is not UTF-8 is printed as
  its bytes, as find printed it (it crashed the first cut, leaving no key for
  every test); and a test file grep would call binary now has its names read
  (more inputs, never fewer; none in the tree).
- **Not done, the next candidate:** lib/build-products.sh (the builds= graph
  walk, `ninja -t query` per level) is ~2.9 s of each `map_tests`, run as
  bash from Python; it is the other half of every bash key.

## 17. Test layout: module first (Mike, 2026-12-02)

**Why.** A developer who changes `src/<module>` should find its tests in one
place. Today they are laid out by kind and by history: ~650 files flat in
`test/integration/` (398 `.sh`, 111 `.nsh`, 122 fixture sources, 20 `.py`), the
unit binaries flat in `test/unit/`, the 15 converted pytest files under
`test/integration/py/<dir>/`, and stray fixtures at `test/` itself. No bash
test declares a module. Selection does not depend on the layout (`--affected`
judges by the images a test observed), so the layout exists for people, and
nothing has kept it in shape.

**Prior art, and what was taken.**

| Project | Layout | Taken |
|---|---|---|
| Linux kselftest (`tools/testing/selftests/<subsystem>/`) | a directory per subsystem, any language inside | module first, kind second |
| Zephyr (`tests/<area>/<feature>/`, `testcase.yaml`) | the directory carries the metadata | the module is the path, never a tag that can drift |
| GLib (`glib/tests/`, `gio/tests/`) | tests beside each library directory | the library's own module names |
| QEMU (`tests/unit/`, `tests/qtest/`, `tests/functional/<arch>/`) | kind first, module second | rejected: what we had, a module in two or three places |

**Decisions (Mike, 2026-12-02).**
1. **Module first:** one directory per `src/` module holds every kind of test
   for it: unit C, pytest, and their fixtures.
2. **`net` is split by feature**, not one ~100-test directory.
3. **Unit C tests move into their module.** `test/unit/` goes away.

**The layout.**

```
test/
  conftest.py  pytest.ini  pyrightconfig.json  requirements.txt  README.md
  axltest/                 the framework package (was test/integration/py/axltest)
  harness/                 the runner's and the harness's own tests
  <module>/                one per src/ directory: 9p acpi ata block data ... vterm
    axl-test-<x>.c         its unit binaries (AxlTest<X>)
    test_<feature>.py      its pytest tests
    fixtures/              sources and data only its tests use
  net/<feature>/           ssh http tcp udp tls crypto jose url
  net/                     a net test spanning features (AxlTestNet, the live NIC)
  tools/                   tool tests, one file per tool family (tools/*.c)
  tools/<tool>/            a tool with tests of its own code (tools/sshd/: AxlTestSshd*)
  axl-test.h               the C framework, and the shared C helpers beside it
  fuzz/  pool/  fixtures/  separate builds and tools, kept as they are
  integration/             bash only: shrinks to nothing through P9, then deleted
```

- **The module is the path** (L2; until then each file still states its
  `module(...)` marker, checked against the known modules). `test/conftest.py`
  sets each test's `module` from its TOP directory (`test/net/jose/x.py` is
  `net`'s, `test/tools/sshd/x.py` the `tools`'; CTest label `module:net`),
  and a hand-written `module(...)` marker is refused, so a file cannot claim a
  module it does not live in. The known modules are the `src/` directories,
  `tools` and `harness`; a net feature or a tool's subdirectory places a file,
  it is no module of its own.
- **`net` features:** `ssh` (client, server and transport), `http` (server,
  client, websocket), `tcp`, `udp`, `tls` (tls, mbedtls), `crypto` (pk, aead,
  cipher, ecdh, ed25519, consttime, scram), `jose`, `url` (url, inet, socket).
  A test spanning features sits in `test/net/` itself. **sshd is a tool**
  (`tools/sshd*.c`, not `src/net`), so its tests are `test/tools/sshd/`, as
  any tool with tests of its own code gets `test/tools/<tool>/`.
- **A unit binary's module is measured, not chosen.** Of the 52, a name such
  as `axl-test-platform`, `-cpu-idle` or `-file-view` does not say which
  module it tests. Each went to the `src/` module defining most of the
  libaxl symbols its object calls (`nm -u` against `libaxl.a`'s members,
  mem/log/format/runtime/posix/backend left out as what every test calls);
  for `net`, the feature by the defining file's family. The near calls:
  platform -> util (45 symbols against pci's 44), auth -> net/crypto (SCRAM),
  cpu-idle -> runtime (it calls only the infrastructure), AxlTestNet ->
  net/ (http, the NIC registry, tcp, socket, udp). `test/CMakeLists.txt`
  lists each binary by name and path (the names are not derivable:
  AxlTestIO is `stream/axl-test-io`), and a configure-time check refuses an
  `axl-test-*.c` no entry names: it would compile nothing and run nowhere.
- **Includes are depth-free:** the unit include path is the checkout and
  `test/`, so a test writes `"src/fs/axl-fs-internal.h"` or
  `"gfx/fixtures/test-font-dejavu-ascii.h"`, never `../../`.
- **No shared asset directory** (Mike, 2026-12-02). Every file of the old
  `test/data/` has one owning module, so each moves into that module's
  `fixtures/`, and `test/data/` becomes the AxlData module's directory like
  any other:
  - the SPD images and `gen-spd.py` go to `test/spd/fixtures/`;
  - `pci-class-test.json5` goes to `test/pci/fixtures/`;
  - the ECDSA vector goes to `test/net/crypto/fixtures/`;
  - the font and image files and `gen-test-image.py` go to
    `test/gfx/fixtures/`.

  A file a second module's tests also read stays with its owner and is named
  by path from there: the DDR4 SPD image is read by the i2c test and by the
  pool class that emulates the SPD EEPROM, whose `classes.toml` path moves
  with it (qemu-pool is told; the class's key changes once). Renaming
  `src/data` instead was rejected: it holds containers, strings, JSON,
  digests, compression and regex, so no specific name fits it. Splitting it
  is a library question of its own, not a test-layout one.
- **Bash stays in `test/integration/` until it converts.** Moving 376 scripts
  would churn every path the harness reads (discovery, the key readers,
  which-gates' patterns) for scripts P9 deletes. Each P9 batch writes its
  pytest file into the module directory and takes its bash test's fixtures
  (`.c`, `.cpp`, `.nsh`) with it.

**Enforced by a gate, `gate.check-test-layout`:**
- every `test_*.py` and `axl-test-*.c` sits in a known module directory;
- no new file appears in `test/integration/` except a deletion's companion
  (P9 only shrinks it);
- no fixture outside a module's `fixtures/` or a kept directory.

- the "not the pytest tree" boundary drawn the same everywhere: pytest.ini's
  `norecursedirs` skips a directory of those names at ANY depth, while
  `layout.NOT_PY`, AxlPytest.cmake's glob filter and pyright's `exclude` mean
  the top-level ones -- so a `test_*.py` under some `test/<m>/fixtures/`
  would be framework to selection and collected by nothing.

Its control is a fixture tree with one file in each wrong place.

**Finding the tests for a file:** `axltest covers src/net/axl-ssh-kex.c`. It
lists every test whose observed images link that object, from the same
records `--affected` reads. The layout answers "where are this module's
tests"; this answers "what runs this file", exactly, including tests in
other modules.

- **What else the move settled:** `test/axl-test.h` and
  `test/axl-test-flushfail-fs.h` (five modules and an integration driver use
  it) sit at the root as the C framework; the three compile fixtures that
  sat at `test/` went to `test/cxxrt/fixtures/`; `test/test-uefi-types.c`,
  which nothing compiled, was deleted. pytest's `norecursedirs` keeps it out
  of `integration/ fuzz/ pool/ fixtures/`, and the selector reads the same
  boundary from one module (`axltest.runner.select.layout`): the pytest tree
  is test/ outside those and outside C. A bash test reads the framework when
  it names `test/axltest|conftest.py|pytest.ini|harness`, imports axltest, or
  sets `AXL_PYTEST_DIR=` -- not a bare `$PROJECT_DIR/test`, which every one
  names.
- **What the review of the move found** (fixed in the next commit):
  `FRAMEWORK_READ_RE` missed test-check-test-est.sh, whose stub root loads
  `axltest.plugin` by name through `AXL_EST_PYTEST_DIR=` -- a plugin edit
  would no longer have selected it. It now matches a dotted `axltest.<module>`
  and `AXL_(EST_)?PYTEST_DIR=`; harness/test_runner_layout.py holds each shape
  a bash test uses (and controls), and over every bash test the new rule
  selects all the old one did (plus test-runner-selftest.sh, which does load
  the plugin). test-runner-selftest.sh's stub conftest still named
  `$PWD/py`. check-tautology.sh read zero files as clean; it now refuses.
- **Design records keep their paths.** The dated design docs and plans
  (Phase2, Selection, Test-Case, the Inventory files, docs/superpowers) cite
  `test/integration/py/` and `test/unit/` as they were when written; the
  documents people work from (CLAUDE.md, the READMEs, CONTRIBUTING,
  RELEASING) were moved with the tree.

**Phases.**
- **L1 -- the move.** One harness commit, then one full suite:
  - move `test/integration/py/*` and `test/unit/*.c` to the layout above;
  - change PY_ROOT, the pytest rootdir, the unit CMake glob, which-gates'
    patterns, and `scripts/axl_cache_keys.py`'s harness list
    (`test/axltest/{__init__,meta}.py`, `test/axltest/runner/`);
  - update the `scripts/axltest` import path, CLAUDE.md's layout and test
    buckets, and the docs.
  The pytest CTest names change with their paths (`pytest.<path from test/>`).
  A one-time rename of the `.test-observed` records keeps selection precise.
  Without it, every moved test is "unknown" until its next run, which is safe
  but selects too much.
- **L2 -- the gate**, with its control. DONE 2026-12-02:
  `gate.check-test-layout` (scripts/check-test-layout.py) holds every rule
  above, the any-depth `norecursedirs` boundary included. **The bash tree only
  shrinks** by a snapshot: `scripts/check-test-layout.frozen` holds every
  (non-dot) file `test/integration/` had at the move, and a file not in it
  fails -- a new bash test and a new fixture alike. A deletion needs no edit;
  adding a file means adding its line, a harness change in plain sight. (A
  first cut kept a dotfile list of the bash tests the directory had to equal:
  the review showed adding a test AND its line passed, and new non-test
  files were never checked -- "only shrinks" was not enforced.) Its
  registration names the snapshot, so which-gates routes an edit of it here.
  harness/test_check_test_layout.py: a clean fixture checkout (exact,
  counted), one wrong file per rule (exact message), a deletion needing no
  edit, the refusals (no snapshot, test/ or src/; nothing counted), the real
  tree (its unit count is test/CMakeLists.txt's list).
  The module is the path: `layout.module_errors`, the plugin's one source;
  the 33 files' markers removed, and the CTest registration is identical on
  both arches but the new test's own cost. A stub root or pytester file
  (outside this tree) still states its module.
- **L3 -- `axltest covers PATH...`** DONE 2026-12-02: the no-build preview
  with the paths given (`affected.preview(change=...)`), so it answers with
  the selector's own upper bound; a harness file is one line ("every test
  runs it"). harness/test_runner_covers.py pins that it IS the preview's
  answer, its output exactly, and its refusals. **It exposed a defect in the
  P8 preview:** pytest cases were selected only by file, framework or SDK,
  never by image, so a tools/grep.c edit previewed no grep case -- fewer than
  the byte judge, which an upper bound must never be (the containment test
  compared only a harness diff, where both sides take everything). The
  preview now asks the byte judge's own rule (select_pytest) with the images
  its maps reach; select_pytest_preview is gone.
- **Then P9 as §9 orders it**, each batch landing in its module.
  `test/integration/` and `test/integration/lib/` are deleted with their last
  bash test.
