# Integration tests in pytest (axltest)

`test/` is laid out **module first** (`docs/AXL-Test-Runner-Port-Design.md`
§17): `test/<module>/` holds everything that tests that `src/` module -- its
unit C (`axl-test-*.c`, listed in `test/CMakeLists.txt`), its pytest files
(`test_*.py`) and its `fixtures/`. `net` is split by feature
(`test/net/ssh/`, `test/net/crypto/`, `test/net/jose/`; `test/net/` itself for
a test spanning features), the tools' tests are in `test/tools/`, and the
runner's own in `test/harness/`. Only the bash tests remain in
`test/integration/`, until they are converted.

Tests here run UEFI tools on guests leased from the test-guest pool, talk to
the guest directly from Python, and register in CTest one test per pytest
node plus one bundled test per file. The design, measurements and migration
plan are in `docs/AXL-Pytest-Test-Framework-Design.md`.

Dependencies, pinned in `requirements.txt` here (pytest 9.0.2):
`python3 -m pip install --user -r test/requirements.txt`. CI
installs that file wherever a runner lacks it and checks it on a self-hosted
one.

The pool service, axlvmpool, must be running (`systemctl --user status
axlvmpool.socket`; `axlvmpool status`). There is no booted fallback: a
guest test that cannot lease FAILS, saying why and what to do. The one
exception is CI on a GitHub-hosted runner (it sets
`AXL_PYTEST_HOSTED_RUNNER=1`), where a missing pool service SKIPS the guest
tests until the booted fallback exists.

Each lease is held to the pool's code identity: CTest tells a guest test the
code the service runs (`AXL_POOL_CODE_ID`, asked once at registration); a
bare pytest takes its first lease's. A lease from other code -- a pool
restarted mid-run -- does not fail the test: its verdict stands, its log
says `axltest: the pool's code changed during this run (...)`, and it is
never cached.

Which pool: `--axl-pool=PATH`, else CTest's `AXL_PYTEST_POOL_SOCK`, else the
tree's default socket, defined once in `test/pool/poolclient/defaults.py`
(`python3 -P test/pool/poolclient/defaults.py socket` prints it: axlvmpool's
since the P7 cutover). Every client in the tree uses that definition -- the
CTest registration (and so run-integration.sh --pool) too -- and an absolute
`AXL_POOL_DEFAULT_SOCK` overrides it for all of them at once. axltest leases
through `test/pool/poolclient`, the client library left of the retired
Python pool, which speaks the pool's wire.

## Write a test

A file lives in the directory of the module it covers: the `src/` module
(`data/`, `loop/`, `ipmi/`, ...; `net/<feature>/` for net), `tools/`, or
`harness/`. **That directory IS its module** (CTest label `module:<dir>`):
there is no `module(...)` marker, and one is refused. `gate.check-test-layout`
fails a test anywhere else, and data outside the directory's `fixtures/`.
`scripts/axltest covers <file>` lists the tests that run a source file, from
any module (no build: the linker maps and each case's observed images).
Its other requirements are markers, checked at collection (a misspelt marker
or an unknown value is an error):

| marker | meaning |
|---|---|
| `guest("plain")` | the pool class the `guest` fixture leases (`test/pool/classes.toml`) |
| `arch("x64", "aa64")` | the arches it runs on (default both) |
| `builds("tools")` | `scripts/axl-build.sh` goals it needs, built once per run |
| `local_only` | not in CI's `x64-ci` preset |
| `needs("jq")` | host tools; one missing SKIPS the test |
| `labels("tool:grep")` | extra CTest labels |
| `est(5)` | expected seconds (CTest's COST, and what `gate.check-test-est` grades) |

A table-driven file is data plus a few lines. `tools/test_tools.py` is the
model:

```python
pytestmark = [pytest.mark.guest("plain"), pytest.mark.builds("tools")]

CASES = [
    Case("grep_missing", "grep.efi axl nosuch.txt", 2,
         stdout="", stderr="grep: cannot open 'nosuch.txt'\n", labels=("tool:grep",)),
    Case("tar_list_f", "tar.efi -tf t.tar", 0, stdout="sample.txt\n",
         requires=("tar_create_f",)),     # setup on the same guest, never an ordering
    ...
]

@pytest.fixture
def tools(guest: Guest, axl_build: Path) -> Guest:
    guest.stage(axl_build / "tools" / "grep.efi")
    guest.put("sample.txt", SAMPLE)
    return guest

@case_params(CASES)
def test_tool(tools: Guest, case: Case) -> None:
    run_case(tools, case, CASES)
```

A `Case` pins, all exactly:
- `rc`: the status.
- `stdout` and `stderr`: the whole streams, LF line ends, with the leak
  verdict line taken out of stderr.
- `lines`: whole lines of stdout, for output whose rest is the firmware's.
- `console`: what the Shell itself printed (default `""`).
- `absent`: text that must not appear anywhere in the output.
- `verdict`: the AXL_APP leak verdict (default `"clean"`).

A test that is not a table uses the fixture directly: `r = guest.run("cmd")`
gives a `Run` with `status`, `stdout`, `stderr`, `console` and `verdict`.

A test that ran but could not judge -- a timing bound missed while the host
starved its guest of CPU -- ends with `axltest.unjudged("why")`. That is
neither a pass nor a skip: it is retried like a failure, and a run whose only
non-pass is UNJUDGED exits 77 (not green), as a bash test's `UNJUDGED:` line
does.

Each run ends with one result line per CTest test it ran (each test, or with
`--axl-bundle` each file), the line `scripts/ctest-report.py` reads:
`  pytest.tools/test_tools.py::test_tool[grep_match] PASS 0s`, a FAIL followed
by the last 25 lines of its failure report.

## The skip cache

Under CTest (and so run-integration.sh and verify.sh) a test whose inputs are
byte-identical to its last green run's is not run again: its line reads
`  pytest.<id> CACHED 0s (inputs identical to its last green run: <log>)`,
naming the green run's evidence, kept beside its key in
`test/integration/.test-cache/pytest/`. The key covers the test file, its
conftests, `pytest.ini`, all of `axltest/`, every checkout file the session
imported or opened, what it staged, the scripts it ran (and then the whole
bash harness), python/pytest/plugin versions, and for a guest test the pool's
code identity, its agent and the files its class names
(`axltest/cache.py` lists every component). Anything it cannot hash leaves
no key, and a test that writes into the share behind `stage()`/`put()` is
never cached. `--no-cache` (`AXL_IT_CACHE=0`) turns it off with the bash
cache. A bare `pytest` has it OFF; `--axl-cache` turns it on.

## Run with pytest

From `test/`:

| what | command |
|---|---|
| everything | `pytest` |
| one group | `pytest tools`, or `pytest --axl-label module:tools` |
| everything for one tool | `pytest --axl-label tool:grep` |
| by name | `pytest -k grep_` |
| one test | `pytest "tools/test_tools.py::test_tool[grep_match]"` |
| one lease per file (a full run's form) | `pytest --axl-bundle tools` |
| the other arch | add `--axl-arch AARCH64` |
| another pool | add `--axl-pool=/run/user/$UID/axlvmpool/pool.sock` |
| the framework's own tests | `pytest harness` |

Give option values with `=` (`--axl-pool=PATH`). pytest takes a bare value
that looks like a path as a candidate root, and walks it.

## Run with CTest

From the checkout. With no `AXL_IT_POOL` set, the tests lease from the user's
service. `AXL_IT_POOL=PATH` names another pool, and `AXL_IT_POOL=off` makes
every guest test fail.

| what | command |
|---|---|
| one group, a lease per test, 4 at once | `ctest --test-dir build/x64-debug -L module:tools -j4` |
| every grep test | `ctest --test-dir build/x64-debug -L tool:grep` |
| one test | `ctest --test-dir build/x64-debug -R grep_match` |
| one group, bundled | `ctest --test-dir build/x64-debug -L bundle:tools` |
| the suite (bundles only) | `ctest --preset x64-integration` |

The names are `pytest.<file>::<test>` (per test, label `case`) and
`pytest.<file>` (bundled, label `bundle`). `-R` takes a regex, where `[...]`
is a character class: escape the brackets of a full node name,
`ctest --test-dir build/x64-debug -R 'test_tools.py::test_tool\[grep_match\]$'`,
or match a part that has none (`-R grep_match`).

**run-integration.sh runs them** (phase 2, S8): by name,
`./test/integration/run-integration.sh --only='pytest.tools/test_tools.py::test_tool[grep_match]'`
(a bash test beside it by script name; a comma inside an id's brackets is part
of the id), and by what a change reaches, `run-integration.sh --affected` --
`scripts/affected-tests.py --format=ctest` names every pytest test a change
reaches (an edit to the framework selects them all; an image change only the
nodes whose observed record names it: a `tools/grep.c` change, grep's cases
alone, since each case stages only the tool it runs), and by the paths you
changed, `run-integration.sh --for=tools/grep.c` (`scripts/which-gates.sh
--porcelain` names the covering tests by CTest name). Its whole run holds
each file's bundle. `--rerun-failed` reruns what the tree's last ctest run
failed. **`scripts/verify.sh --affected` runs them too** -- the one command
after any change (phase 2, S12): the pytest and bash tests the change reaches,
beside the unit binaries and gates, on both arches.
By hand, a label: `ctest --test-dir build/x64-debug -L '^tool:grep$' --no-tests=error -j4`
(`--no-tests=error`: a label that matches nothing would otherwise run only
`pytest.prep` and read green). Each CTest test's log, with its
TIMING lines, is in the run's log directory (`build/x64-debug/integration-logs`
by default).
