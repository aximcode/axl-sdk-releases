# AXL Pytest Test Framework (axltest)

Status: on main. Phase 2 (the runner and selection layer, the skip cache, the
code pin; `docs/AXL-Test-Phase2-Design.md`) DONE 2026-11-24; phase 3 next. It
runs the 18 modern-shell tool cases that test-tools-qemu.sh held, on both
pools and both arches, through pytest and through CTest. This document supersedes the bash per-case design
(`docs/AXL-Test-Case-Design.md`, now marked SUPERSEDED). That design's
measurements, prior-art table and per-case vs bundled reasoning are folded in
below (§7, §4, §6.3).

## 1. Intent

Every test in this tree moves to one framework, in Python, under pytest:
- the integration suite run-integration.sh drives (~400 bash scripts);
- the unit binaries verify.sh drives, with their ratchet and leak gate;
- the scenario suites (sshd, HTTP), whose steps depend on each other.

The CTest gates stay CTest gates: a gate is a check of the tree, not a test of
a guest.

The framework is chosen so that:
- **A test file is mostly data.** Requirements are markers, cases are a
  table, and a few lines run them.
- **A test is selectable on its own.** It can be selected by name, by group
  (module) or by label, from pytest and from CTest, and runs alone on its own
  leased guest.
- **A full run stays cheap.** One lease per file, the bash suite's cost model.
- **A test talks to the guest directly.** There is no bash, run-qemu.sh or
  staging script between the test and the guest's agent. That per-process
  layer was most of what a bash case cost (§7.1).

Non-goals for the pilot: a booted-guest fixture (guest=none tests), the unit
binaries, the scenario suites. Each has a phase in §11.

## 2. How it works

```
pytest (one process per CTest test, or per developer run)
  axltest.plugin   markers checked at collection; --axl-* options; the
                   retry protocol; TIMING lines; observed-images record
  guest fixture    Guest (axltest.guest): lease + guest-used mark + staging
      -> PoolClient (test/pool/poolclient/client.py)      the lease, unchanged
      -> Transport  (axltest.transport)                ONE channel
           HttpAgent: AgentClient (test/integration/lib/axl_agent.py) over
           the pool's port forward; the share is the working directory
           QemuGa:    planned (§9)
  Case / run_case  (axltest.cases)  table rows, prerequisites as setup
```

Files:

| path | what |
|---|---|
| `test/integration/py/conftest.py` | import path (test/pool, test/integration/lib), loads the plugin |
| `test/integration/py/pytest.ini` | `strict = true` |
| `axltest/plugin.py` | markers, fixtures, options, verdicts, records |
| `axltest/guest.py` | `Guest`, `PoolMiss`, `LeaseTiming` |
| `axltest/transport.py` | the `Transport` contract, `HttpAgent`, `transport_for` |
| `axltest/run.py` | `Run`, `make_run` (line ends, the leak verdict), `GuestError` |
| `axltest/cases.py` | `Case`, `case_params`, `run_case`, `failures` |
| `axltest/ctest.py` | the collect-only CTest emitter |
| `harness/test_axltest.py` | the framework's own tests (host-only, plus one lease) |
| `tools/test_tools.py` | the pilot port |
| `cmake/AxlPytest.cmake` | the CTest registration, included by the integration include |
| `README.md` (py/) | how to write and run a test |

## 3. API

### 3.1 Markers (requirements as code)

`strict = true` makes a misspelt marker a collection error. The plugin checks
every VALUE as well, and reports every mistake at once as one usage error
naming each test.

| marker | checked against | CTest |
|---|---|---|
| `module(NAME)` | required; a `src/` directory, `tools`, or `harness` | `module:NAME` (per test), `bundle:NAME` (bundle) |
| `guest(CLASS)` | `test/pool/classes.toml`, including the arches the class serves | `guest:CLASS`, a `guest_<class>_<arch>` slot |
| `arch(A, ...)` | `x64`, `aa64` (default both); others deselected | `arch:x64\|aa64\|both` |
| `local_only` | -- | `local-only` (out of `x64-ci`) |
| `needs(TOOL, ...)` | a missing tool SKIPS | `needs:TOOL` |
| `builds(GOAL, ...)` | -- | `pytest.prep` builds the union once |
| `labels(L, ...)` | no `;` | the labels |
| `est(SECONDS)` | whole number ≥ 1 | `COST` until measured; `AXL_PYTEST_EST` for the est gate |

A test that takes the `guest` fixture without a `guest()` marker is refused.

### 3.2 The guest fixture

`guest` is a `Guest`:
- `stage(path, dest=None)`, `put(dest, text)`: files into the working
  directory. An unchanged file is not resent. Every `.efi` is hashed for
  the observed-images record.
- `run(line) -> Run`: one Shell line.
- `restore()`: a clean guest mid-lease.
- `env`: the lease environment plus the guest-used mark, for a subprocess on
  the lease.
- `timing`: what the lease cost.

The lease is **per test** by default and **per file** with `--axl-bundle`
(dynamic fixture scope).

**Each test leases the class it names.** A test's class is its closest
`guest()` marker: its own, or its file's. Bundled, the file holds one lease
per class, leased when the first test naming that class asks for it and kept
until the file is done (`Leases` in plugin.py). The bundle's registration takes
a slot of each class.

**A shared lease is restored first** when the test before it on that lease
ended any way but a clean pass (a failure, an xfail, an error in any phase,
read from the protocol's reports), or when this is a retry, provided the
guest-used mark is set. A bundle therefore never runs a test on the guest a failure left behind
(a hung line included), and a passing test leaves its state for the next, as
the bash one-boot battery did. A per-test lease is new for every attempt
anyway.

**The guest-used mark** (test/pool/poolclient/client.py "THE GUEST-USED MARK")
is kept the way `axlpool lease` keeps it:
- a host-only file named for the lease, created set unless the class resets
  by snapshot;
- set BEFORE the first line enters the working directory and before every
  line;
- moved aside around a restore, and dropped only if the restore succeeded.

The working directory is entered lazily, at the first `run()`, so a lease
nothing ran on stays unmarked.

A TERM (CTest's backstop, `TIMEOUT_SIGNAL_NAME SIGTERM`) or HUP becomes an
interrupt. pytest then tears every fixture down, so the lease is released.
This was verified on the real pool: release "returned". A KILL cannot be
caught; the service takes back a lease whose connection closed.

### 3.3 Run

`Run.status` is the value the Shell keeps in `%lasterror%`. `stdout` and
`stderr` have LF line ends. `console` is the serial log's growth while the
line ran, escapes removed: the Shell's own words, such as "is not recognized"
or "Aborted". `verdict` is the AXL_APP teardown leak verdict read from stderr:

| verdict | when |
|---|---|
| `clean` | exactly one `mem: no leaks detected` line |
| `leaked` | `=== AxlMem leak report:` anywhere, or two verdicts for one line |
| `none` | no verdict line (a Shell builtin) |

The clean line is taken out of `stderr`, so a stderr assertion is exact.

### 3.4 Case tables

A `Case` is one row: `name`, `cmd`, and what it pins.

| field | pins |
|---|---|
| `rc` | the status |
| `stdout`, `stderr` | the whole stream |
| `lines` | whole lines of stdout (for output whose rest is the firmware's) |
| `console` | the Shell's own words; default `""` |
| `absent` | text that must appear nowhere |
| `verdict` | the leak verdict; default `"clean"` |
| `requires` | rows run first, as setup |
| `labels` | the row's CTest labels |

`case_params(TABLE)` gives one node per row (`test_x[<name>]`).
`run_case(guest, case, TABLE)` runs the row's `requires` (each asserted as its
own row) and then the row. Every miss is named in one message with the Run's
full description.

`requires` is setup, never an ordering between nodes. A node on its own lease
must stand alone, and a bundled run must read the same.

Every assertion is exact, as CLAUDE.md requires. The bash table checked
substrings; the port pins whole streams where the output is fixed, and whole
lines where it is not (dmidecode's firmware strings, the grep usage text that
carries a version).

## 4. Prior art

From the bash design's survey, with this pilot's verdicts:

| implementation | what it offers | verdict here |
|---|---|---|
| CMake `gtest_discover_tests` | CTest asks the binary for its cases and registers one test per case | **Adopted.** `pytest --collect-only --axl-emit-ctest` is the same contract, cached like the bash registration |
| pytest-cmake `pytest_discover_tests()` | one CTest test per pytest node; `BUNDLE_TESTS` for one test per collection | **Shape borrowed, module not used.** Its options apply to every test of a call, so it cannot turn one test's markers into that test's LABELS and RESOURCE_GROUPS |
| LLVM lit | `REQUIRES:`/`UNSUPPORTED:` lines, `--filter` | In-file requirements; here they are markers rather than comments |
| QEMU `tests/functional` | requirements in code per test (`set_machine`, `require_netdev`), tags | **Borrowed:** a test may narrow its file's requirements (a function-level marker overrides the module's) |
| One CTest test running pytest-xdist | parallelism inside pytest | **Rejected.** CTest would see one test, so `-L`/`-R`, the pool-slot accounting and JUnit go blind |
| Central manifest (Meson `test()`, LAVA YAML) | every test's needs in one file | **Rejected.** The requirement moves away from the code that needs it |

## 5. Selection

| what | pytest (in test/integration/py) | ctest |
|---|---|---|
| one test | `pytest "tools/test_tools.py::test_tool[grep_match]"` | `-R grep_match` |
| a group | `pytest tools` / `--axl-label module:tools` | `-L module:tools` |
| a label across files | `--axl-label tool:grep` | `-L tool:grep` |
| a group, bundled | `pytest --axl-bundle tools` | `-L bundle:tools` |
| the suite | `pytest --axl-bundle` | `--preset x64-integration` / `x64-ci` (label `integration`) |

`--axl-label` filters by the same `case_labels()` the registration emits, so
the two cannot disagree.

Selection exits:
- a selection that matches nothing exits 5, which is a failure;
- a run whose every test SKIPPED exits 77, which is CTest's skip;
- otherwise pytest's own codes.

## 6. CTest registration

### 6.1 Where

`cmake/AxlIntegrationTests.cmake.in`, the debug tree's generated integration
include, includes `cmake/AxlPytest.cmake` at its end. By then it has resolved
the pool, the limits and the log directories. The cost-data read matches
`pytest.` names too.

The registration is cached in the tree's log directory. It is regenerated
when the set of `.py` files changes, or any of them, `pytest.ini` or
AxlPytest.cmake is newer than the cached output.

A stub run (`AXL_IT_DIR`) registers no pytest tests, unless it names a stub
pytest root in `AXL_PYTEST_DIR` (gate.check-test-est's test does).

### 6.2 The two forms

| form | name | labels |
|---|---|---|
| per test | `pytest.<file>::<test>` | `pytest;case;module:<m>;arch:..;guest:..;[local-only;needs:..];<own labels>` |
| bundled | `pytest.<file>` (`--axl-bundle`) | `integration;pytest;bundle;bundle:<m>;arch:..;guest:..;...` |
| framework tests | `pytest.harness/<file>` | `pytest;selftest` |

The per-test form has no `integration` label, so a suite run does not run
every test twice. The bundle has no `module:` or `tool:` label, so
`-L module:tools` is a selection of per-test tests only. The whole-tree
presets (`x64-suite`, `aa64-suite`) exclude `case`, as they exclude
`unit.one-boot`. A bare `ctest` with no preset or label runs both forms,
the same trade unit.one-boot already makes.

Every test gets:
- `WORKING_DIRECTORY test/integration/py`;
- `SKIP_RETURN_CODE 77`;
- `TIMEOUT` = the test limit (`AXL_IT_TIMEOUT`), with `AXL_IT_TERM` (a TERM,
  then 30 s);
- `COST` = its est until ctest has measured it;
- `FIXTURES_REQUIRED pytest.prep`, which builds every `builds()` goal once,
  plus `integration.pool` when the run has one;
- a guest test also gets `RESOURCE_GROUPS guest_<class>_<arch>:1`, so `-jN`
  never asks for more guests than the class has;
- `ENVIRONMENT`:
  - `AXL_PYTEST_PREBUILT=1`;
  - `AXL_PYTEST_LOGDIR`, the run's logs;
  - `AXL_TEST_TIMEOUT`;
  - `AXL_PYTEST_EST`;
  - `AXL_PYTEST_POOL_SOCK` (§8), and `AXL_PYTEST_POOL_OFF` when off.

The pytest tests do not require `integration.prep` or `integration.tmp`. That
is why a pytest selection's fixtures cost 0.14 s against the bash per-case
selection's 6 s (§7).

A registration that cannot be made is a test that says so, never a silent
"no Python tests":
- `pytest.discovery-failed` FAILS;
- `pytest.unavailable` (no pytest for the interpreter) SKIPS on a developer's
  box and FAILS on CI (`CI` set at ctest time), where the self-hosted runners
  guarantee pytest 9.0.2.

`gate.check-test-est` treats both names as a broken registration.

### 6.3 Why two forms

The measurements decide it (§7). A per-test run costs ~0.6 s and ~0.23 s of
host CPU per test. A bundled file costs ~0.1 s and ~0.015 s per test. The
suite is CPU-bound (`-j nproc*2` slots), so the full run takes each file
bundled, and a selection takes each test alone. This is pytest-cmake's
BUNDLE_TESTS switch, made per run rather than per registration.

### 6.4 CI

pytest is installed, pinned (`pytest==9.0.2`), in every CI job whose ctest
reads the registration:
- the lint container (`ctest -L check`, and gate.check-test-est's listing);
- the suite job on a GitHub-hosted runner, `pip3 install --user`.

A self-hosted runner HAS pytest: it runs as a developer's account, whose own
pytest an install would overwrite, so its step only checks for 9.0 or later
and fails naming the fix.

`pytest.ini`'s `minversion = 9.0` refuses an older pytest, which would
otherwise run non-strict, since `strict` is a 9.x key. test-ci-plan.sh pins
all three. The build job only configures (the registration runs at ctest
time), and release.yml and docs.yml run no ctest.

**A GitHub-hosted dispatch** (`inputs.runner == 'hosted'`) has no pool
service. Its pytest guest tests SKIP there until the booted fallback exists
(Mike, 2026-11-23); the mechanism is §8's one exception.

`x64-ci` selects the bundles of every file that is not `local_only`. The
pilot's `tools/test_tools.py` is one of them. `gate.check-test-est` grades a
pytest test like a bash one: the est is `AXL_PYTEST_EST` (the `est()` marker,
a bundle's sum), the limit is its `AXL_TEST_TIMEOUT`. A stub pytest root
(`AXL_EST_PYTEST_DIR`) proves it fails over the limit and on a broken
registration.

## 7. Measurements

All on X64 against the class `plain` (4 slots), with one warm-up at -j4 first
and then three reps, unless noted. Every rep of every mode passed 18/18.

- **Bash:** test-tools-qemu.sh, the spike's numbers (2026-11-23, host idle).
- **pytest:** this pilot. The second pass, 17:41-17:44, load 1.5-3.2,
  interleaving the pools. CPU is user + sys from `/usr/bin/time`.
- **axlvmpool** is the installed service at **c462140**, which has no item-91
  guest-used mark of its own; axltest keeps the mark itself.

| harness | pool | mode | wall (3 reps) | per-test median | host CPU |
|---|---|---|---|---|---|
| bash | axlpool | whole (one lease, run-one.sh) | 2.7 / 2.9 / 2.9 s | - | 0.94 s |
| bash | axlpool | case -j1 (fixtures 6.0 s) | 33.1 / 34.7 / 34.1 s | 1.5 s | 0.63 s/case |
| bash | axlpool | case -j4 (fixtures 6.0 s) | 15.6 / 16.5 / 15.3 s | 1.9 s | |
| bash | axlvmpool | whole | 2.7 / 2.9 / 2.9 s | - | |
| bash | axlvmpool | case -j1 | 31.2 / 31.4 / 30.7 s | 1.4 s | |
| bash | axlvmpool | case -j4 | 14.5 / 14.5 / 14.8 s | 1.6 s | |
| pytest | axlpool | bundled (one lease) | 1.93 / 1.93 / 1.88 s | 0.072 s | 0.27 s |
| pytest | axlpool | ctest -j1 (fixtures 0.14 s) | 10.99 / 10.93 / 10.96 s | 0.57 s | 5.1 s (≈0.28/test) |
| pytest | axlpool | ctest -j4 | 4.04 / 3.76 / 3.89 s | 0.67 s | 6.0 s |
| pytest | axlpool | 18 per-test commands by hand | 10.58 s | 0.56 s | 4.34 s (0.24/process) |
| pytest | axlvmpool c462140 | bundled | 1.79 / 1.94 / 1.91 s | 0.063-0.072 s | 0.26 s |
| pytest | axlvmpool c462140 | ctest -j1 | 16.44 / 11.24 / 10.71 s | 0.57 s | 5.1 s |
| pytest | axlvmpool c462140 | ctest -j4 | 3.84 / 4.16 / 3.77 s | 0.67-0.73 s | 6.0 s |
| pytest | axlvmpool c462140 | 18 per-test commands by hand | 10.47 s | 0.55 s | 4.39 s |

The first axlvmpool -j1 rep (16.4 s) ran just after the warm-up, while the
pool's resident AARCH64 guests from the run before were still busy (load
2.7). Reps 2 and 3 are the steady state.

AARCH64, once each after one warm-up (17:39-17:40, load ~4.4, noisier):

| pool | bundled | ctest -j1 | ctest -j4 |
|---|---|---|---|
| axlpool | 4.71 s | 17.68 s | 13.89 s (a 5.4 s pool check in it) |
| axlvmpool c462140 | 5.72 s | 13.96 s | 5.85 s |

An earlier quiet pass (16:53, load 0.5, axlpool only, before the transport
refactor) agrees with the X64 rows: bundled 1.82-1.95 s, -j1 11.1-11.5 s, -j4
3.84-3.99 s.

### 7.1 Reading

- **pytest against bash.**
  - Bundled: 2.8 s → 1.9 s, and 0.94 s → 0.27 s of CPU.
  - Per test: the median 1.4-1.5 s → 0.57 s, and 0.63 s → 0.24 s of CPU.
  - A whole -j4 selection with fixtures: 15-16 s → 3.9 s.
  - Per test is now cheaper than one bash case was inside a bundle-less run.
- **The two pools are the same within noise** on X64, as the bash A/B found
  (axlvmpool slightly ahead there). axlvmpool did better on AARCH64 -j4 in the
  one noisy rep; that needs repeating on a quiet box before it means anything.
- **Where a per-test run's ~0.57 s goes** (-j1, from the TIMING lines):
  - ~0.16 s: Python, pytest import and collection;
  - ~0.13 s: the lease grant (median). At -j1 that is mostly the pool's
    background restore of the guest the previous test released;
  - ~0.05 s: entering the share (two lines);
  - ~0.06 s: the tool's line;
  - ~0.1 s: teardown, the observed-images record and ctest's launch.

  The bash case's ~1 s of bash, run-qemu.sh and staging is gone.

## 8. The pool, and the no-pool rule

A guest test has no booted fallback. A run that cannot lease must therefore
never read as "skipped"; it FAILS, with the reason and what to do.

Which pool a test leases from:

| case | pool |
|---|---|
| pytest by hand | `--axl-pool=PATH`, else `AXL_PYTEST_POOL_SOCK`, else the user's service socket (`$XDG_RUNTIME_DIR/axlvmpool/pool.sock` since the P7 cutover; `axlpool/pool.sock` before) |
| CTest, `AXL_IT_POOL` unset | the user's service socket, as `auto` resolves it |
| CTest, `AXL_IT_POOL=auto` and the service did not answer | the same socket, so the test leases, fails and says why |
| CTest, `AXL_IT_POOL=PATH` | that socket |
| CTest, `AXL_IT_POOL=0`/`off` | `AXL_PYTEST_POOL_SOCK` empty, and `AXL_PYTEST_POOL_OFF=AXL_IT_POOL=off`: every guest test FAILS saying the pool is turned off |

Each failure's message, exactly (harness/test_axltest.py pins them; a
fake pool service plays each refusal):
- `axltest: the pool is turned off (AXL_IT_POOL=off), and a guest test cannot
  run without one: there is no booted fallback. Unset AXL_IT_POOL, or set it
  to auto, to use the user's pool service.`
- `axltest: no pool service answers on <sock>: <OSError>. A guest test cannot
  run without a pool guest. <hint>`
- `axltest: the pool on <sock> gave no <class>/<arch> guest: <code>:
  <detail>. ...` -- a class or arch not served, no guest in time, the service
  gone (`eof`).

The hint is: Check it with `axlvmpool status` and start it with
`systemctl --user start axlvmpool.socket`, or name another pool with
--axl-pool or AXL_PYTEST_POOL_SOCK. (Until the P7 cutover it named the Python
service: `python3 -m axlpool status`, `axlpool.socket`.)

A service that dies mid-test fails that test, with the transport's
`GuestError`.

**The one exception: a GitHub-hosted CI runner.** ci.yml's hosted step (and
nothing else) exports `AXL_PYTEST_HOSTED_RUNNER=1`. With it set, and only when
NO pool service answers, a guest test SKIPS (77 when every selected test did)
with the reason:

`pytest guest tests skipped: a GitHub-hosted runner has no pool and the booted
fallback is not built yet (docs/AXL-Pytest-Test-Framework-Design.md phase 3)`

It does not excuse a pool turned off or a lease refused, and host-only tests
still run. test-ci-plan.sh pins that only the hosted step sets it. It goes
away with phase 3's booted fallback.

## 9. Transports and the qemu-ga plan

`Guest` drives ONE `Transport`, chosen from the lease's environment by
`transport_for()`. Tests, `Case` and `Run` never name it, so a new channel
changes no test. The contract (`axltest/transport.py`):

| call | does |
|---|---|
| `enter()` | make the working directory current; once per clean guest |
| `run(line) -> Run` | one Shell line there, built with `make_run`; `GuestError` for no answer |
| `put(dest, data)` | a file, exactly these bytes, under the working directory |
| `reset()` | after a restore: drop connections and per-guest state |
| `close()` | end of lease |

**HttpAgent (today).** tools/agent.c's HTTP protocol over the pool's port
forward (`AXL_POOL_AGENT`).
- The working directory is the virtio-fs share (`AXL_POOL_GUEST_DIR`).
- `put` is a host-side write into `AXL_POOL_HOST_DIR`.
- `enter` is `fs1:` then `cd \lease-…`.
- The console is the growth of `AXL_POOL_SERIAL`.

**QemuGa (planned; not built: nothing serves it yet).** axlvmpool's DESIGN
items 92/93 give UEFI guests a qemu-ga-protocol channel over virtio-serial,
reached through QEMU's chardev or a pool-proxied socket `AXL_POOL_QGA_SOCKET`.
It needs no guest network and no virtio-fs. Each call maps to:

| call | qemu-ga |
|---|---|
| connect | `guest-sync-delimited` with a random id, read to the 0xFF delimiter |
| `enter()` | `guest-exec` of the Shell's `mkdir` for a per-lease directory; later execs run there |
| `run(line)` | `guest-exec {path: <Shell>, arg: [line], capture-output: true}` → pid; poll `guest-exec-status` until `exited`. `exitcode` → `status`, `out-data`/`err-data` (base64) → stdout/stderr, `*-truncated` → stream state `truncated`; the console is still the serial log's growth |
| `put()` | `guest-file-open` (`wb`), `guest-file-write` (base64, chunks under the message limit), `guest-file-close` |
| `reset()` | drop the socket; resync on the next call |

`transport_for()` picks QemuGa when the lease names `AXL_POOL_QGA_SOCKET` and
no agent port. That choice belongs to the pool, not the test. Until then such
a lease is refused by name.

harness/test_axltest.py runs a case table, `requires` included, over a stand-in
transport through `Guest.attach()`. That pins the seam: a test that passes on
HttpAgent passes on any transport that keeps the contract.

## 10. What carried over from the bash harness, and what is deferred

| contract | state |
|---|---|
| a verdict per test | pytest's result and exit code; all-skipped → 77, nothing selected → 5. A result line per CTest test at session end, `  <ctest-name> PASS\|FAIL\|SKIP\|UNJUDGED\|CACHED <n>s (<note>)` (a bundle's one line counts its tests), which `scripts/ctest-report.py` reads by the CTest name (phase 2 S5, `docs/AXL-Test-Phase2-Design.md` §4.2.3). `axltest.unjudged(why)` is run-one.sh's UNJUDGED: retried like a failure, 77 with nothing failed |
| TIMING record | each CTest test's log under `AXL_IT_LOGDIR` carries `axlpool lease: leased/released … in N ms`, `TIMING: guest kind=pooled …`, `TIMING: runner … wall= cpu= rc=` (`rc=stopped` on a TERM), the formats lib/timing-report.py reads |
| retry | `--axl-retry=1` from the registration, as run-one.sh's `--retry`; attempt 1's failure goes to the log; a bundled retry restores first |
| leak gate | carried AND extended. `test_check_leaks` never applied to test-tools-qemu.sh (it reads the unit serial log in `test_count_results`). axltest checks every AXL_APP line's verdict from its stderr |
| observed images | through `scripts/observed-images.py record`, after an uninterrupted run, writers serialised on the store's lock: each test that PASSED on a lease records what the lease had staged when it ended (its stage() calls, and what a subprocess given `guest.env` staged through `AXL_STAGE_OBSERVE`; an UNOBSERVABLE line, or a staged `.efi` no image of the tree matches, records nothing; a host-only test, which took no lease, records nothing), as `pytest/pytest.<node id, / as .>@<ARCH>.txt` (a bundled test is credited with earlier tests' stages on its lease -- the safe direction; a failed, skipped, xfailed or UNJUDGED test records nothing), whatever else the session selected (phase 2 S6, `docs/AXL-Test-Phase2-Design.md` §4.1.3); and a file run WHOLE whose tests all passed as `pytest.<path>@<ARCH>.txt` (a skip, a test `-x` never reached or a subset selection records no file record). In CTest the file record is the bundle's |
| est vs CI limit | gate.check-test-est grades pytest tests (§6.4) |
| SIGTERM cleanup | carried (§3.2) |
| skip cache | **carried** (phase 2 S11, `axltest/cache.py`; `docs/AXL-Test-Phase2-Design.md` §4.3): a CTest test whose inputs are its last green run's prints `CACHED`, naming that run's evidence. The key is the test file, its conftests, the ini, all of `axltest/`, every checkout file the session imported, opened or listed (an audit hook), the scripts it ran (then the bash harness), the staged sources, the options and environment that change a run, and for a guest test the pool's code, agent and class files. Committed only after a green, uninterrupted run; no key when anything cannot be computed or changed during the run. On under CTest (the bash cache's directory, `AXL_IT_CACHE=0` turning both off); off for a bare pytest unless `--axl-cache` |
| booted fallback after a pool miss | **replaced** by the no-pool rule (§8); a booted-guest fixture is phase 3 |
| pinning a lease to the pool's code id | **carried** (phase 2 S10, §4.4 there): the registration tells each guest test the code (`AXL_POOL_CODE_ID`); a lease from other code keeps its verdict and is never cached, said in its log |
| run-integration.sh / verify.sh selection, which-gates routing | **carried** (phase 2 S7-S9, S12): `scripts/affected-tests.py --format=ctest` names the pytest tests a change reaches, by image through the per-node records, a framework change selecting every one; `verify.sh --affected` (the one command) and `run-integration.sh --affected`/`--for`/`--only` run them by CTest name; `which-gates.sh --porcelain` names them (`ctest=<ARCH>:<name>`) |
| check-test-meta | replaced by strict markers and value checks; `.py` files are not bash headers |

## 11. Migration plan

Rules (Mike, 2026-11-23):

1. **A converted test's old bash script is DELETED in the same change that
   lands its pytest replacement.** There is no period where both run. The
   pilot's own case is test-tools-qemu.sh: its modern-shell cases moved and
   were removed from it in the same round. What stays there is only what has
   no pytest form yet (the Shell106 battery and the mkrd scenario, which boot
   a different Shell).
2. **The phase order is:**
   1. **Land the pilot:** this round, an independent review, and the merge.
   2. **The runner and selection layer learns pytest** -- DONE 2026-11-24
      (`docs/AXL-Test-Phase2-Design.md`):
      - run-integration.sh and verify.sh selection (`--only`, `--for`,
        `--apps`);
      - which-gates routing;
      - affected selection from the observed records;
      - a Python skip cache;
      - the pool code-id pin.
   3. **A second pilot of the harder shapes:**
      - one unit binary, with its ratchet and leak gate;
      - one guest=none booted test, through a booted-guest fixture over
        run-qemu.sh;
      - one scenario test with network forwards.
   4. **Conversion by module group:** table-driven tests first, then the unit
      binaries, then the scenario tests. The gates stay CTest gates.
   5. **After the axlvmpool cutover,** the off-network tests move to its
      channel, and to qemu-ga when items 93/92 land (§9).

## 12. Decisions taken (2026-11-23)

- pytest is the definition layer. The bash per-case design is superseded.
- Bundled for a full run, per test for a selection.
- CI runs pytest tests. pytest is a runner prerequisite: its absence is a
  named failure on CI. The est gate grades them.
- No pool is a failure, not a skip -- except on a GitHub-hosted CI runner,
  where guest tests skip until phase 3 (§8). Unset means the user's service; only
  `AXL_IT_POOL=off` turns it off.
- The channel to the guest is a replaceable transport; qemu-ga is next.
