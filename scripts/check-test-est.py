#!/usr/bin/env python3
"""check-test-est.py -- every test CI runs must fit the limit CI runs it under.

CI runs the integration suite as `ctest --preset x64-ci` (through
`scripts/release-suite.sh --ci`). The per-test limit is the preset's
AXL_IT_TIMEOUT, which the CTest include script hands each test as
AXL_TEST_TIMEOUT -- so this gate does not keep a copy of the limit, or of the
selection. It asks CTest: `ctest --preset x64-ci --show-only=json-v1` lists
exactly the tests that invocation would run, each with the limit it would
run under. A second copy is how this gate's predecessor came to grade 900 s
while CI killed at 240 s (test-ssh-hostile-qemu.sh, est=250).

Two halves, both of which must hold:

  1. EVERY SELECTED TEST'S est= FITS ITS LIMIT -- a bash test's from its
     test-meta header, a pytest test's (cmake/AxlPytest.cmake: its est()
     marker, a bundle's sum) from the AXL_PYTEST_EST its registration sets. The bar is est itself, not a
     multiple of it: est is set from a POOLED run, x1.3 + 2 for headroom, so
     the pool is already inside the number. An est that is not a number cannot
     be said to fit. It grades what a test DECLARES, not what it takes; an est
     that understates its test is invisible here, and the convention is the
     only defence.
  2. CI ACTUALLY RUNS UNDER THAT LIMIT, GRADED. A workflow step that runs the
     suite must call release-suite.sh (or run-integration.sh) with --ci and
     no --timeout, or run `check-test-est.py && ctest --preset x64-ci`. The
     gate must come first because ctest has no run-time refusal of an est its
     limit cannot hold (the runner's --ci had one). release-suite.sh's own
     x64-ci call must be graded the same way: `--ci` there is only as good as
     what it reaches. (No override check on a ctest line: a preset's
     environment wins over the caller's, and every test has a TIMEOUT, which
     ctest's --timeout does not touch.)

  3. WHAT CI MEASURED, against both (what half 1 cannot see), as WARNINGS.
     release-suite.sh keeps ctest's cost data across CI checkouts
     (`ctest-cost-x64-ci.txt`, docs/AXL-CI-Release-Speed-Design.md §15.4).
     A test whose measured average exceeds its limit, or takes over twice
     its est= (and DRIFT_FLOOR_S or more), is named with both figures: its est
     misorders a hosted run and hides it from half 1. Never a failure: ctest
     records a cost only on a PASS (a run CI killed never reaches the store),
     a retried pass records both attempts as one, and the figure is a mean
     over every run -- so it cannot say "CI kills this", only "look at
     this". verify names a gate that warned on its gates row. No store is
     said ("not measured"), never read as no drift.
An empty answer is not a pass: a selection CTest could not list, or listed as
empty, graded nothing, and a workflow that runs no suite shows nothing about
the limit. Each is a FAILURE, named.

It never configures CMake (it runs beside builds; see ctest_listing): an
unconfigured tree is a FAILURE that says so.

Environment (for the gate's own tests):
  AXL_CI_WORKFLOW_DIR  the workflows to read (default .github/workflows)
  AXL_RELEASE_SUITE    the release-suite script to read
  AXL_EST_IT_DIR       a stub test directory, handed to CTest as AXL_IT_DIR
                       (an AXL_IT_DIR already exported is ignored)
  AXL_EST_PYTEST_DIR   a stub pytest root, handed to CTest as AXL_PYTEST_DIR
                       (an AXL_PYTEST_DIR already exported is ignored)
  AXL_EST_BUILD_DIR    the tree to list (default build/x64-debug)
  AXL_EST_COST_FILE    the cost store to read (default
                       ${AXL_CI_COST_DIR:-${XDG_CACHE_HOME:-~/.cache}/axl-ci}/ctest-cost-x64-ci.txt)

Usage: scripts/check-test-est.py   (run from anywhere)
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import cast

PRESET = "x64-ci"
CONFIGURE_PRESET = "x64-debug"
TIMEOUT_VAR = "AXL_TEST_TIMEOUT"
# A pytest test (cmake/AxlPytest.cmake) carries its est -- its est() marker,
# or a bundle's tests' sum -- here, where a bash test's is its test-meta est=.
PYTEST_EST_VAR = "AXL_PYTEST_EST"
PYTEST_PREFIX = "pytest."
# Tests that ARE a broken registration: graded nothing, so the gate fails.
BROKEN = ("integration.bad-timeout", "integration.discovery-failed", "pytest.discovery-failed",
          "pytest.unavailable")
# Below this, twice an est is noise (a 3 s est taking 7 s orders nothing).
DRIFT_FLOOR_S = 20.0


def cost_store() -> Path:
    """The CI suite's cost data, as release-suite.sh keeps it."""
    explicit = os.environ.get("AXL_EST_COST_FILE")
    if explicit:
        return Path(explicit)
    # As release-suite.sh's cost_store() finds it.
    cache = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    base = os.environ.get("AXL_CI_COST_DIR") or str(Path(cache) / "axl-ci")
    return Path(base) / f"ctest-cost-{PRESET}.txt"


def measured_times(path: Path) -> dict[str, tuple[int, float]]:
    """NAME -> (runs, average seconds), read as ctest reads the file: it stops
    at the first line with fewer than three fields (the `---` before its
    failed-test list)."""
    out: dict[str, tuple[int, float]] = {}
    for line in path.read_text(errors="replace").splitlines():
        f = line.split()
        if len(f) < 3:
            break
        try:
            out[f[0]] = (int(f[1]), float(f[2]))
        except ValueError:
            continue
    return out


def fail(msg: str) -> int:
    """Print a FAIL line and return the gate's failing status."""
    print(f"check-test-est: FAIL -- {msg}")
    return 1


def ctest_of(build_dir: Path) -> str | None:
    """The ctest beside the cmake that configured BUILD_DIR, from its cache."""
    try:
        text = (build_dir / "CMakeCache.txt").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("CMAKE_CTEST_COMMAND:INTERNAL="):
            return line.split("=", 1)[1] or None
    return None


def ctest_listing(repo: Path, build_dir: Path) -> tuple[list[dict[str, object]] | None, str]:
    """The tests `ctest --preset x64-ci` would run, or None and why not.

    It never configures: this is a lint gate, run beside builds (verify.sh's
    gates job beside its x64 job), and a second configure of one binary
    directory races the first. The listing writes no JUnit file -- the preset
    names one, and inside a running ctest (CI runs this gate's own test under
    that preset) it would replace the outer run's. It does rewrite
    Testing/Temporary/LastTest.log, as every ctest invocation does; nothing
    here relies on that file.
    """
    if not (build_dir / "CTestTestfile.cmake").is_file():
        return None, (f"{build_dir} is not configured: configure it first "
                      f"(`cmake --preset {CONFIGURE_PRESET}`, or any build through "
                      f"scripts/axl-build.sh), then re-run")
    # The ctest that CONFIGURED the tree, never whichever is first on PATH:
    # run by hand from a shell whose PATH has the box's ctest first, that one
    # would read a registration the pinned CMake wrote
    # (scripts/axl-cmake-pin.sh; docs/AXL-Build-System-Design.md §10.13).
    ctest = ctest_of(build_dir)
    if ctest is None:
        return None, (f"{build_dir / 'CMakeCache.txt'} names no CMAKE_CTEST_COMMAND: "
                      f"reconfigure it (scripts/axl-build.sh), then re-run")
    # Only a stub directory the CALLER names for this gate is registered: an
    # AXL_IT_DIR left exported in a shell would grade stubs and read clean.
    env = {k: v for k, v in os.environ.items() if k not in ("AXL_IT_DIR", "AXL_PYTEST_DIR")}
    if os.environ.get("AXL_EST_IT_DIR"):
        env["AXL_IT_DIR"] = os.environ["AXL_EST_IT_DIR"]
    if os.environ.get("AXL_EST_PYTEST_DIR"):
        env["AXL_PYTEST_DIR"] = os.environ["AXL_EST_PYTEST_DIR"]
    res = subprocess.run(
        [ctest, "--preset", PRESET, "--test-dir", str(build_dir),
         "--show-only=json-v1", "--output-junit", os.devnull],
        cwd=repo, env=env, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        return None, (f"`ctest --preset {PRESET} --show-only=json-v1` could "
                      f"not list the tests (exit {res.returncode}): "
                      f"{res.stderr.strip()[-300:]}")
    try:
        doc: object = json.loads(res.stdout)
    except json.JSONDecodeError as exc:
        return None, f"ctest's listing is not JSON ({exc})"
    tests = as_list(as_dict(doc).get("tests"))
    if tests is None:
        return None, "ctest's listing has no tests array"
    return [d for d in (as_dict(t) for t in tests) if d], ""


def as_dict(value: object) -> dict[str, object]:
    """A JSON object, or {} for anything else."""
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


def as_list(value: object) -> list[object] | None:
    """A JSON array, or None for anything else."""
    return cast("list[object]", value) if isinstance(value, list) else None


def prop(test: dict[str, object], name: str) -> object:
    """A CTest property's value, or None."""
    for p in as_list(test.get("properties")) or []:
        d = as_dict(p)
        if d.get("name") == name:
            return d.get("value")
    return None


def env_value(test: dict[str, object], var: str) -> str | None:
    """@var's value in the test's ENVIRONMENT, or None."""
    for e in as_list(prop(test, "ENVIRONMENT")) or []:
        if isinstance(e, str) and e.startswith(f"{var}="):
            return e.split("=", 1)[1]
    return None


def inner_limit(test: dict[str, object]) -> int | None:
    """The limit the test itself runs under (its AXL_TEST_TIMEOUT)."""
    val = env_value(test, TIMEOUT_VAR)
    return int(val) if val is not None and val.isdigit() else None


def declared_ests(repo: Path, scripts: list[Path]) -> dict[Path, str]:
    """Each script's est= as its test-meta header declares it.

    Read by lib/discover.sh's own test_meta_field -- the parser the
    registration used -- in one shell, so this gate cannot disagree with
    discovery about what a header says.
    """
    lib = repo / "test" / "integration" / "lib" / "discover.sh"
    res = subprocess.run(
        ["bash", "-c",
         'source "$1" || exit 2; shift; '
         'for f in "$@"; do printf "%s\\t%s\\n" "$f" "$(test_meta_field "$f" est)"; done',
         "check-test-est", str(lib), *[str(s) for s in scripts]],
        capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"could not read the test-meta headers "
                           f"(exit {res.returncode}): {res.stderr.strip()[-300:]}")
    out: dict[Path, str] = {}
    for line in res.stdout.splitlines():
        path, _, est = line.partition("\t")
        out[Path(path)] = est
    return out


def joined_lines(path: Path) -> list[tuple[int, str]]:
    """(first line number, text) per logical line: `\\` continuations joined,
    so an override on the next line is still seen; comments dropped."""
    out: list[tuple[int, str]] = []
    buf = ""
    start = 0
    for n, raw in enumerate(path.read_text(errors="replace").splitlines(), 1):
        if not buf:
            start = n
        stripped = raw.rstrip()
        if stripped.endswith("\\"):
            buf += stripped[:-1] + " "
            continue
        line = buf + raw
        buf = ""
        if re.match(r"^\s*#", line):
            continue
        out.append((start, line))
    return out


RUNNER = re.compile(r"(^|\s)\S*(run-integration|release-suite)\.sh(\s|$)")
# ctest has no run-time refusal of an est its limit cannot hold (the runner's
# --ci had one), so a direct call must run this gate first, on the same line,
# joined by `&&` -- `;` or `|| true` would run the suite over a failing gate.
GRADED_CTEST = re.compile(
    rf"(^|[\s;&|(])\S*check-test-est\.py\s*&&\s*ctest\s(.*\s)?--preset[\s=]{re.escape(PRESET)}(\s|$)")
CTEST_PRESET = re.compile(r"(^|[\s;&|(])ctest\s.*--preset[\s=]")
OVERRIDE = re.compile(r"(^|\s)(--timeout([\s=]|$)|AXL_IT_TIMEOUT=)")
CI_FLAG = re.compile(r"(^|\s)--ci(\s|$)")
CI_PRESET = re.compile(rf"--preset[\s=]{re.escape(PRESET)}(\s|$)")


def workflow_problems(wf_dir: Path) -> tuple[list[str], int]:
    """Problems with how the workflows run the suite, and how many runs."""
    problems: list[str] = []
    runs = 0
    files = sorted([*wf_dir.glob("*.yml"), *wf_dir.glob("*.yaml")])
    for f in files:
        for n, line in joined_lines(f):
            cmd = line.strip()
            loc = f"{f.name}:{n}"
            if RUNNER.search(line):
                runs += 1
                if OVERRIDE.search(line):
                    problems.append(f"{loc} overrides the limit: {cmd}")
                elif not CI_FLAG.search(line):
                    problems.append(f"{loc} runs the suite without --ci, so not under the x64-ci limit: {cmd}")
            elif CTEST_PRESET.search(line):
                # No override check here: a preset's environment wins over the
                # caller's, and every test has a TIMEOUT, which --timeout does
                # not touch.
                runs += 1
                if not CI_PRESET.search(line):
                    problems.append(f"{loc} runs ctest with a preset other than {PRESET}: {cmd}")
                elif not GRADED_CTEST.search(line):
                    problems.append(f"{loc} runs ctest --preset {PRESET} without "
                                    f"scripts/check-test-est.py before it: {cmd}")
    if runs == 0:
        problems.append(f"no workflow in {wf_dir} runs the suite (release-suite.sh --ci, "
                        f"or check-test-est.py && ctest --preset {PRESET}), so nothing shows "
                        f"CI uses its limit")
    return problems, runs


def release_suite_problems(path: Path) -> list[str]:
    """release-suite.sh --ci must reach the x64-ci preset, graded first."""
    if not path.is_file():
        return [f"{path} does not exist, so nothing shows what --ci runs"]
    problems: list[str] = []
    ci_runs = 0
    for n, line in joined_lines(path):
        if not re.search(r"(^|[\s;&|(])ctest(\s|$)", line):
            continue
        if not CI_PRESET.search(line):
            continue
        ci_runs += 1
        if not GRADED_CTEST.search(line):
            problems.append(f"{path.name}:{n} runs ctest --preset {PRESET} without "
                            f"scripts/check-test-est.py before it: {line.strip()}")
    if ci_runs == 0:
        problems.append(f"{path.name} never runs ctest --preset {PRESET}, so --ci does not reach CI's limit")
    return problems


def main() -> int:
    """Run the gate."""
    repo = Path(__file__).resolve().parent.parent
    wf_dir = Path(os.environ.get("AXL_CI_WORKFLOW_DIR") or repo / ".github" / "workflows")
    rs_path = Path(os.environ.get("AXL_RELEASE_SUITE") or repo / "scripts" / "release-suite.sh")

    build_dir = Path(os.environ.get("AXL_EST_BUILD_DIR") or repo / "build" / CONFIGURE_PRESET)
    tests, why = ctest_listing(repo, build_dir)
    if tests is None:
        return fail(why)
    broken = [str(t.get("name")) for t in tests
              if t.get("name") in BROKEN]
    if broken:
        return fail(f"the registration itself is broken: {', '.join(broken)} -- run "
                    f"`ctest --preset {PRESET} -R '{broken[0]}' -V` for why")

    selected: list[tuple[str, Path, int | None]] = []
    py_ests: dict[str, str] = {}
    for t in tests:
        if "integration" not in (as_list(prop(t, "LABELS")) or []):
            continue
        name = str(t.get("name"))
        if name.startswith(PYTEST_PREFIX):
            py_ests[name] = env_value(t, PYTEST_EST_VAR) or ""
            selected.append((name, Path(name), inner_limit(t)))
            continue
        cmd = as_list(t.get("command")) or []
        script = cmd[-1] if cmd else None
        if not isinstance(script, str):
            return fail(f"{t.get('name')} has no command to read a script from")
        selected.append((str(t.get("name")), Path(script), inner_limit(t)))
    if not selected:
        return fail(f"the {PRESET} selection is EMPTY, so nothing was graded")

    try:
        ests = declared_ests(repo, [s for n, s, _ in selected if n not in py_ests])
    except RuntimeError as exc:
        return fail(str(exc))

    store = cost_store()
    times = measured_times(store) if store.is_file() else None
    drift: list[str] = []
    measured = 0
    offenders: list[str] = []
    limits: set[int] = set()
    largest = (-1, "")
    for name, script, limit in selected:
        base = name if name in py_ests else script.name
        if limit is None:
            offenders.append(f"{base}: CTest gives it no {TIMEOUT_VAR} ({name})")
            continue
        limits.add(limit)
        est = py_ests[name] if name in py_ests else ests.get(script, "")
        got = times.get(name) if times is not None else None
        if got is not None:
            measured += 1
            runs, avg = got
            if avg > limit:
                drift.append(f"{base}: measured {avg:.1f}s > its {limit}s limit over {runs} run(s)")
            elif est.isdigit() and avg >= DRIFT_FLOOR_S and avg > 2 * int(est):
                drift.append(f"{base}: est={est}s, measured {avg:.1f}s over {runs} run(s)")
        if not est.isdigit():
            offenders.append(f"{base}: est={est} is not a number")
        elif int(est) > limit:
            offenders.append(f"{base}: est={est}s > {limit}s")
        elif int(est) > largest[0]:
            largest = (int(est), base)

    wf_probs, runs = workflow_problems(wf_dir)
    rs_probs = release_suite_problems(rs_path)
    lim = "/".join(f"{x}s" for x in sorted(limits)) or "?"
    status = 0
    if offenders:
        status = fail(f"{len(offenders)} test(s) declare an est= the {lim} per-test limit cannot hold:")
        for o in offenders:
            print(f"    {o}")
        print("  Split the test, or measure it and correct its est (pooled time x1.3 + 2).")
        print(f"  Raising the limit is a CI decision: AXL_IT_TIMEOUT in the {PRESET} test preset (CMakePresets.json).")
    if wf_probs or rs_probs:
        status = fail("CI does not run the suite under the graded limit:")
        for p in [*wf_probs, *rs_probs]:
            print(f"    {p}")
    if status == 0:
        print(f"check-test-est: clean -- {len(selected)} test(s) ({PRESET}) fit the {lim} per-test "
              f"limit; largest est={largest[0]}s ({largest[1]}); {runs} workflow invocation(s) take it")
    if times is None:
        print(f"check-test-est: est drift: not measured -- no cost store at {store}")
    elif drift:
        print(f"check-test-est: WARN -- {len(drift)} test(s) measured past their est= or limit ({store}):")
        for d in drift:
            print(f"    {d}")
        print("  Correct each est (pooled time x1.3 + 2); one past its limit needs a split, "
              "or its retries looked at.")
    else:
        print(f"check-test-est: est drift: none -- {measured} of {len(selected)} selected test(s) "
              f"measured ({store})")
    return status


if __name__ == "__main__":
    sys.exit(main())
