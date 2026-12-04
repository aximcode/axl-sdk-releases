"""`axltest test`'s own additions (host-only): NAMEs, --kind, unit binaries by
name, what a PARTIAL unit run says it did not judge, the labels of a run that
is not run-integration's, and how the command finds its checkout
(docs/AXL-Test-Runner-Port-Design.md §4.1, §12; axltest.runner.test's
docstring).

No golden held these before the port -- they are new -- so each is pinned here
exactly. HERMETIC: every case runs a MIRROR checkout in tmp (its scripts/ and
run-integration.sh links to this one's, its build/x64-debug a stub with no
registration of its own) under a stand-in ctest and cmake that report the
pinned version and pass nothing to a real one. The stand-in ctest answers a
listing with LISTING below, the temp-base question with a base and owner record
in tmp, and a run by recording the AXL_UNIT_*/AXL_PREP_* environment it was
handed and writing the JUnit report (each named test PASS, or FAIL when
STUB_FAIL names it, plus the ratchet fixture's own line). Nothing boots; no
real tree is read and no CMake binary runs. What IS read from this checkout:
its code (the mirror's links, and a COPY of scripts/axltest and the axltest
package for the case that must resolve to a checkout of its own), and the
pinned version STRING, from scripts/ci-cmake.sh --version, which the
stand-ins report.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from axltest.runner.tree import pinned_version

pytestmark = [pytest.mark.arch("x64")]

REPO = Path(__file__).resolve().parents[2]
KNOWN = ("  known: --arch --timeout --list --only --for --affected[=REF] --rerun-failed -j "
         "--logdir --no-build --ci --only-local --print-ctest --no-cache --pool[=SOCK] --no-pool "
         "--help --kind NAME...")
IND = " " * 17
SCRUB = ("AXL_IT_", "AXL_PREP_", "AXL_ONE_", "AXL_UNIT_", "RUN_")
SCRUB_NAMES = ("AXL_TEST_CACHE", "TEST_APPS_ONLY", "TEST_SKIP_RATCHET", "TEST_MAX_DURATION",
               "AXL_QEMU_TMPDIR", "AXL_WHICH_GATES", "AXL_AFFECTED_TESTS", "AXL_PYTEST_DIR",
               "AXL_TEST_AS_RUN_INTEGRATION")

# The registration the stand-in lists: names and labels, in its order.
TESTS: list[tuple[str, list[str]]] = [
    ("integration.prep", ["prep"]),
    ("integration.test-x", ["integration"]),
    ("unit.AxlTestMem", ["arch:x64", "unit"]),
    ("unit.AxlTestString", ["arch:x64", "unit"]),
    ("unit.AxlTestTask", ["arch:x64", "unit"]),
    ("unit.ratchet", ["unit"]),
    ("unit-mp.AxlTestTask", ["arch:x64", "unit-mp", "verify:x64"]),
    ("unit.one-boot", ["arch:x64", "unit-boot", "verify:x64"]),
    ("gate.check-nul", ["gate", "check"]),
    ("pytest.tools/test_x.py", ["integration", "pytest", "bundle"]),
    ("pytest.tools/test_x.py::test_a", ["pytest"]),
]
LISTING = {"kind": "ctestInfo", "version": {"major": 1, "minor": 0},
           "tests": [{"name": n, "properties": [{"name": "LABELS", "value": labs}]}
                     for n, labs in TESTS]}

STUB_CTEST = r"""#!/bin/bash
[[ "${1:-}" == --version ]] && { echo "ctest version $STUB_V"; exit 0; }
listing=0; verbose=0; sel=""; junit=""; prev=""
for a in "$@"; do
    case "$prev" in --tests-from-file) sel="$a" ;; --output-junit) junit="$a" ;; esac
    [[ "$a" == -N ]] && listing=1
    [[ "$a" == -V ]] && verbose=1
    prev="$a"
done
if (( listing && verbose )); then
    printf '5: Test command: /usr/bin/bash "/x/lib/ctest-tmpbase.sh" "setup" "%s" "%s"\n' \
        "$STUB_BASE" "$STUB_OWNER"
    exit 0
fi
if (( listing )); then cat "$STUB_LISTING"; exit 0; fi
[[ -n "$sel" ]] || { echo "stand-in ctest: an unscripted call: $*" >&2; exit 99; }
env | grep -E '^AXL_(UNIT|PREP)_' | LC_ALL=C sort > "$STUB_REC"
echo "  1/2 Test  #1: unit.AxlTestMem ...   Passed    3.00 sec"
{
    echo '<?xml version="1.0" encoding="UTF-8"?>'
    echo '<testsuite name="units">'
    while IFS= read -r n; do
        [[ -n "$n" ]] || continue
        case "$n" in
            integration.*) lab=integration; line="  ${n#integration.}.sh PASS 0s" ;;
            *)             lab=unit; line="ok" ;;
        esac
        if [[ " ${STUB_FAIL:-} " == *" $n "* ]]; then
            printf '<testcase name="%s" status="fail" time="2.4"><properties><property name="cmake_labels" value="%s"/></properties><failure message="Failed"/><system-out>boom</system-out></testcase>\n' "$n" "$lab"
        else
            printf '<testcase name="%s" status="run" time="3.1"><properties><property name="cmake_labels" value="%s"/></properties><system-out>%s</system-out></testcase>\n' "$n" "$lab" "$line"
        fi
    done < "$sel"
    printf '<testcase name="unit.ratchet" status="run" time="0.1"><properties><property name="cmake_labels" value="unit"/></properties><system-out>unit ratchet: PARTIAL run -- per-binary floors held</system-out></testcase>\n'
    echo '</testsuite>'
} > "$junit"
exit "${STUB_RC:-0}"
"""


@dataclass(frozen=True)
class Result:
    rc: int
    out: str
    err: str


@dataclass(frozen=True)
class Mirror:
    """A checkout of links (M), its stub tree, and the stand-ins' bin/."""
    root: Path
    bin: Path

    @property
    def tree(self) -> Path:
        return self.root / "build" / "x64-debug"


def _exe(path: Path, text: str) -> None:
    path.write_text(text)
    path.chmod(0o755)


@pytest.fixture(scope="module")
def mirror(tmp_path_factory: pytest.TempPathFactory) -> Mirror:
    top = tmp_path_factory.mktemp("units")
    m = top / "m"
    for d in ("scripts", "test/integration", "build/x64-debug"):
        (m / d).mkdir(parents=True)
    for f in ("scripts/axltest", "scripts/ci-cmake.sh", "scripts/ctest-report.py",
              "test/integration/run-integration.sh"):
        (m / f).symlink_to(REPO / f)
    (m / "build" / "x64-debug" / "CTestTestfile.cmake").write_text("")
    (top / "listing.json").write_text(json.dumps(LISTING))
    b = top / "bin"
    b.mkdir()
    _exe(b / "ctest", STUB_CTEST)
    _exe(b / "cmake", '#!/bin/bash\n[[ "${1:-}" == --version ]] && { echo "cmake version $STUB_V"; '
                      'exit 0; }\necho "stand-in cmake: an unscripted call: $*" >&2\nexit 99\n')
    return Mirror(m, b)


def run(m: Mirror, tmp: Path, argv: list[str], **env: str) -> Result:
    e = {k: v for k, v in os.environ.items() if not k.startswith(SCRUB) and k not in SCRUB_NAMES}
    e.update(PATH=f"{m.bin}:/usr/bin:/bin", AXL_POOL_DEFAULT_SOCK=str(tmp / "none.sock"),
             STUB_REC=str(tmp / "rec"), STUB_V=pinned_version(REPO),
             STUB_LISTING=str(m.root.parent / "listing.json"), STUB_BASE=str(tmp / "base"),
             STUB_OWNER=str(m.tree / "integration-logs" / ".run-owner"), LC_ALL="C", PWD=str(tmp))
    e.update(env)
    r = subprocess.run(argv, cwd=tmp, env=e, capture_output=True, text=True, timeout=300,
                       check=False)
    return Result(r.returncode, r.stdout, r.stderr)


def axltest(m: Mirror, tmp: Path, *args: str, **env: str) -> Result:
    return run(m, tmp, [str(m.root / "scripts" / "axltest"), "test", *args], **env)


def ctline(m: Mirror, logdir: str, jobs: str) -> str:
    return (f"ctest: ctest --test-dir {m.tree} --tests-from-file {logdir}/_selected.txt -j {jobs} "
            f"--no-tests=error --output-junit {logdir}/ctest-junit.xml "
            f"--test-output-size-passed 65536 --test-output-size-failed 65536")


BINARIES = sum(1 for n, _ in TESTS if n.startswith("unit.AxlTest"))


def partial_line(names: str) -> str:
    return (f"unit: PARTIAL -- ran ONLY {names}, not all {BINARIES} unit binaries. The total "
            f"ratchet and the wall-clock budget were NOT applied, and no baseline was written; "
            f"each binary is held only to its own floor (.last-pass-counts).")


def _wall(tag: str, out: str) -> str:
    m = re.search(rf"^{tag}: ([0-9]+)s wall,", out, re.M)
    assert m, out
    return m.group(1)


def test_a_unit_binary_by_name_is_a_partial_unit_run(mirror: Mirror, tmp_path: Path) -> None:
    r = axltest(mirror, tmp_path, "unit.AxlTestMem", "--print-ctest", "--logdir", "/L", "-j2")
    assert r == Result(0, "\n".join([
        "ctest-env: AXL_IT_LOGDIR=/L", "ctest-env: AXL_IT_TIMEOUT=900",
        "ctest-env: AXL_IT_POOL=auto", "ctest-env: AXL_UNIT_BUDGET_SCALE=1",
        "ctest-env: AXL_UNIT_NO_WRITE=1", "ctest-test: unit.AxlTestMem",
        ctline(mirror, "/L", "2")]) + "\n", "")


def test_the_whole_unit_kind_is_the_registration_s_verify_set(mirror: Mirror,
                                                               tmp_path: Path) -> None:
    r = axltest(mirror, tmp_path, "--kind", "unit", "--list")
    assert r == Result(0, "unit-mp.AxlTestTask\nunit.one-boot\n", "")
    r = axltest(mirror, tmp_path, "--kind=unit", "--print-ctest", "--logdir", "/L", "-j2")
    assert r.rc == 0 and r.err == ""
    env = [x for x in r.out.split("\n") if x.startswith("ctest-env: AXL_UNIT")]
    assert env == ["ctest-env: AXL_UNIT_BUDGET_SCALE=1"]   # judged whole: no NO_WRITE


def test_the_default_kinds_take_units_and_the_integration_label(mirror: Mirror,
                                                                tmp_path: Path) -> None:
    every = axltest(mirror, tmp_path, "--list")
    it = axltest(mirror, tmp_path, "--kind", "integration,pytest", "--list")
    assert every == Result(0, "integration.test-x\nunit-mp.AxlTestTask\nunit.one-boot\n"
                              "pytest.tools/test_x.py\n", "")
    assert it == Result(0, "integration.test-x\npytest.tools/test_x.py\n", "")
    # ...and --kind integration,pytest is run-integration.sh's own selection.
    ri = run(mirror, tmp_path, [str(mirror.root / "test" / "integration" / "run-integration.sh"),
                                "--list"])
    assert ri == it


def test_kinds_narrow_and_refuse(mirror: Mirror, tmp_path: Path) -> None:
    r = axltest(mirror, tmp_path, "--kind", "integration", "unit.AxlTestMem", "--list")
    assert r == Result(2, "", "axltest test: NAME names test(s) this run's kinds exclude "
                              "(--kind integration; a gate.* is verify's):\n"
                              f"{IND}unit.AxlTestMem\n")
    r = axltest(mirror, tmp_path, "gate.check-nul", "--list")
    assert r == Result(2, "", "axltest test: NAME names test(s) this run's kinds exclude "
                              "(--kind unit,integration,pytest; a gate.* is verify's):\n"
                              f"{IND}gate.check-nul\n")
    r = axltest(mirror, tmp_path, "--kind", "units", "--list")
    assert r == Result(2, "", "axltest test: --kind units: not a kind list (unit, integration, "
                              "pytest, comma-separated)\n")
    r = axltest(mirror, tmp_path, "--kind", "unit", "--kind", "pytest")
    assert r == Result(2, "", "axltest test: --kind given twice; name one comma list.\n")
    r = axltest(mirror, tmp_path, "--kind", "pytest", "--list")
    assert r == Result(0, "pytest.tools/test_x.py\n", "")


def test_names_refusals(mirror: Mirror, tmp_path: Path) -> None:
    r = axltest(mirror, tmp_path, "unit.AxlTestNope", "unit.AxlTestMem", "--list")
    assert r == Result(2, "", "axltest test: NAME names test(s) the x64 tree does not register:\n"
                              f"{IND}unit.AxlTestNope\n{IND}(--arch X64; see --list)\n")
    r = axltest(mirror, tmp_path, "unit.AxlTestMem", "--only=test-x")
    assert r == Result(2, "", "axltest test: NAME and --only each name a selection; pick one.\n")
    r = axltest(mirror, tmp_path, "--bogus")
    assert r == Result(2, "", f"axltest test: unknown option '--bogus'.\n{KNOWN}\n")
    # §6 R6: --help prints the command's usage (axltest.runner.test's
    # docstring, the shim's header for run-integration.sh), exit 0.
    from axltest.runner import test as runner_test
    r = axltest(mirror, tmp_path, "--help")
    assert r == Result(0, (runner_test.__doc__ or "").rstrip("\n") + "\n", "")
    r = axltest(mirror, tmp_path, "unit.AxlTestMem", "integration.test-x", "--list")
    assert r == Result(0, "unit.AxlTestMem\nintegration.test-x\n", "")
    # §6 R5: a NAME given twice is refused as --only's duplicate is.
    r = axltest(mirror, tmp_path, "unit.AxlTestMem", "integration.test-x", "unit.AxlTestMem",
                "--list")
    assert r == Result(2, "", "axltest test: NAME names the same test more than once:\n"
                              f"{IND}unit.AxlTestMem\n")


def test_a_partial_unit_run_says_what_it_did_not_judge(mirror: Mirror, tmp_path: Path) -> None:
    ld = tmp_path / "logs"
    r = axltest(mirror, tmp_path, "unit.AxlTestMem", "unit.AxlTestString", "-j2", "--no-cache",
                "--logdir", str(ld))
    # A run of units alone is labelled unit:, not integration:.
    assert r == Result(0, "\n".join([
        ctline(mirror, str(ld), "2"),
        "  1/2 Test  #1: unit.AxlTestMem ...   Passed    3.00 sec",
        "",
        "  unit.AxlTestMem PASS 3s",
        "  unit.AxlTestString PASS 3s",
        "unit ratchet: PARTIAL run -- per-binary floors held",
        "unit: 2 passed, 0 failed (X64)",
        f"unit: {_wall('unit', r.out)}s wall, -j 2, 0s of test work",
        "unit: PARTIAL -- NAME: ran 2 named test(s), not the suite.",
        partial_line("unit.AxlTestMem unit.AxlTestString"),
        f"logs: {ld}"]) + "\n", "")
    # What ctest was handed: the floors judge, no baseline is written, and
    # the prep is told no bash test was selected.
    assert (tmp_path / "rec").read_text() == \
        "AXL_PREP_TESTS=\nAXL_UNIT_BUDGET_SCALE=1\nAXL_UNIT_NO_WRITE=1\n"


def test_a_mixed_run_is_labelled_test(mirror: Mirror, tmp_path: Path) -> None:
    ld = tmp_path / "logs"
    r = axltest(mirror, tmp_path, "unit.AxlTestMem", "integration.test-x", "-j2", "--no-cache",
                "--logdir", str(ld))
    assert r.rc == 0, r
    lines = r.out.split("\n")
    assert f"test: {_wall('test', r.out)}s wall, -j 2, 0s of test work" in lines
    assert "test: PARTIAL -- NAME: ran 2 named test(s), not the suite." in lines
    assert "integration: 1 passed, 0 failed (X64)" in lines and \
        "unit: 1 passed, 0 failed (X64)" in lines
    assert not any(x.startswith(("integration: PARTIAL", "unit: PARTIAL -- NAME")) for x in lines)


def test_a_failed_unit_fails_the_run_by_name(mirror: Mirror, tmp_path: Path) -> None:
    ld = tmp_path / "logs"
    r = axltest(mirror, tmp_path, "unit.AxlTestMem", "unit.AxlTestString", "-j2", "--no-cache",
                "--logdir", str(ld), STUB_FAIL="unit.AxlTestString", STUB_RC="8")
    lines = r.out.split("\n")
    assert r.rc == 1
    assert lines[3:7] == ["  unit.AxlTestMem PASS 3s", "  unit.AxlTestString FAIL 2s",
                          "unit ratchet: PARTIAL run -- per-binary floors held",
                          "unit: 1 passed, 1 failed (X64)"]
    # ctest's own exit is not "although every test passed" when one did not.
    assert not any("although every test passed" in x for x in lines)
    assert partial_line("unit.AxlTestMem unit.AxlTestString") in lines


def test_control_a_whole_unit_run_is_not_partial(mirror: Mirror, tmp_path: Path) -> None:
    ld = tmp_path / "logs"
    r = axltest(mirror, tmp_path, "--kind", "unit", "-j2", "--no-cache", "--logdir", str(ld))
    assert r.rc == 0, r
    assert not any(x.startswith("unit: PARTIAL") for x in r.out.split("\n"))
    assert "unit: 2 passed, 0 failed (X64)" in r.out.split("\n")
    assert (tmp_path / "rec").read_text() == "AXL_PREP_TESTS=\nAXL_UNIT_BUDGET_SCALE=1\n"


def test_a_spoofed_run_integration_marker_is_refused(mirror: Mirror, tmp_path: Path) -> None:
    # The marker is run-integration.sh's to set, naming its own directory:
    # one naming another checkout (or none) is refused, not believed.
    fake = tmp_path / "elsewhere" / "test" / "integration"
    fake.mkdir(parents=True)
    r = axltest(mirror, tmp_path, "--list", AXL_TEST_AS_RUN_INTEGRATION=str(fake))
    assert r == Result(2, "", f"axltest: AXL_TEST_AS_RUN_INTEGRATION={fake} is not the "
                              f"test/integration of a checkout of this axltest -- it is "
                              f"run-integration.sh's to set; refusing\n")
    # Control: the mirror's own run-integration.sh sets it, and is believed.
    ri = run(mirror, tmp_path, [str(mirror.root / "test" / "integration" / "run-integration.sh"),
                                "--list"])
    assert ri.rc == 0 and ri.err == ""


def copied_checkout(top: Path) -> Path:
    """A checkout whose command and package are COPIES (so the code resolves
    to it, not to this one), with the mirror's stub tree."""
    c = top / "copy"
    (c / "scripts").mkdir(parents=True)
    (c / "test").mkdir(parents=True)
    (c / "build" / "x64-debug").mkdir(parents=True)
    shutil.copy2(REPO / "scripts" / "axltest", c / "scripts" / "axltest")
    for f in ("scripts/ci-cmake.sh", "scripts/ctest-report.py"):
        (c / f).symlink_to(REPO / f)
    shutil.copytree(REPO / "test" / "axltest",
                    c / "test" / "axltest",
                    ignore=shutil.ignore_patterns("__pycache__"))
    (c / "build" / "x64-debug" / "CTestTestfile.cmake").write_text("")
    return c


def test_a_command_linked_from_outside_a_checkout_runs_its_own(mirror: Mirror,
                                                               tmp_path: Path) -> None:
    # ~/bin/axltest -> a checkout's scripts/axltest: the link's directory is
    # no checkout, so the command is the file the link names, and the
    # checkout the one that file lives in (a copy here: the real target is
    # not this checkout's tree).
    c = copied_checkout(tmp_path)
    outside = tmp_path / "bin"
    outside.mkdir()
    (outside / "axltest").symlink_to(c / "scripts" / "axltest")
    r = run(mirror, tmp_path, [str(outside / "axltest"), "test", "--kind", "unit", "--print-ctest",
                               "--logdir", "/L", "-j2"])
    assert r.rc == 0 and r.err == "", r
    assert r.out.split("\n")[-2] == ctline(Mirror(c, mirror.bin), "/L", "2")
    # Control: run through a link TO the checkout (a symlinked checkout),
    # the checkout is the path it was run by: the prep's test paths are the
    # link's, ctest's tree the physical one.
    (tmp_path / "lnk").symlink_to(c)
    r = run(mirror, tmp_path, [str(tmp_path / "lnk" / "scripts" / "axltest"), "test",
                               "integration.test-x", "--print-ctest", "--logdir", "/L", "-j2"])
    assert r.rc == 0 and r.err == "", r
    assert f"ctest-prep-tests: {tmp_path}/lnk/test/integration/test-x.sh" in r.out.split("\n")
    assert r.out.split("\n")[-2] == ctline(Mirror(c, mirror.bin), "/L", "2")


def test_the_stand_ins_answer_no_real_tool(mirror: Mirror, tmp_path: Path) -> None:
    # Hermeticity, shown: an unscripted call to the stand-ins fails loudly.
    r = run(mirror, tmp_path, [str(mirror.bin / "cmake"), "--preset", "x"])
    assert (r.rc, r.err) == (99, "stand-in cmake: an unscripted call: --preset x\n")
