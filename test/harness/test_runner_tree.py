"""axltest.runner.tree: a tree's ctest, the pinned CMake, the listing, the
configure checks and the owner record (host-only).

Fake trees in tmp_path, with stub cmake/ctest the tests write as fixture
files. Where the shell already answers the same question (axl-cmake-pin.sh's
axl_cmake_tree_foreign, ctest-session.sh's _cts_tree_ok and cts_tree_busy),
the answer is checked for PARITY against the shell function itself, run in
bash on the same fixture.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from axltest.runner.tree import (CTestEntry, PinError, PinnedCMake, TreeError, list_tests,
                                 lister_argv, owner_record_path, parse_listing, pinned_cmake,
                                 pinned_version, read_owner, tree_busy, tree_configured,
                                 tree_ctest, tree_current, tree_foreign)


REPO = Path(__file__).resolve().parents[2]
SESSION_SH = REPO / "test" / "integration" / "lib" / "ctest-session.sh"
PIN_SH = REPO / "scripts" / "axl-cmake-pin.sh"
LISTING = Path(__file__).resolve().parent / "fixtures" / "show-only-json-v1.json"
SYS_PATH = "/usr/bin:/bin"


def bash() -> str:
    b = shutil.which("bash")
    assert b is not None, "no bash on PATH"
    return b


def stub(path: Path, body: str) -> Path:
    """An executable /bin/sh script at @path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}")
    path.chmod(0o755)
    return path


def version_stubs(bindir: Path, version: str) -> Path:
    """A cmake and a ctest in @bindir that report @version."""
    stub(bindir / "cmake", f'echo "cmake version {version}"\n')
    stub(bindir / "ctest", f'echo "ctest version {version}"\n')
    return bindir


def write_cache(tree: Path, **values: str) -> None:
    """@tree/CMakeCache.txt holding KEY:INTERNAL=value for each of @values."""
    tree.mkdir(parents=True, exist_ok=True)
    lines = ["# This is the CMakeCache file.", "CMAKE_GENERATOR:INTERNAL=Ninja"]
    lines += [f"{k}:INTERNAL={v}" for k, v in values.items()]
    (tree / "CMakeCache.txt").write_text("\n".join(lines) + "\n")


@pytest.fixture(scope="module")
def version() -> str:
    return pinned_version(REPO)


@pytest.fixture
def xdg(tmp_path: Path) -> Path:
    return tmp_path / "xdg"


@pytest.fixture
def pin_bin(xdg: Path, version: str) -> Path:
    """The per-user pinned install, stubbed where axl_use_pinned_cmake puts it."""
    return version_stubs(
        xdg / "axl-sdk" / "cmake" / version / f"cmake-{version}-linux-{platform.machine()}" / "bin",
        version)


@pytest.fixture
def pin(pin_bin: Path, version: str) -> PinnedCMake:
    return PinnedCMake(version=version, bin_dir=pin_bin)


# ---------------------------------------------------------------------------
# The pinned CMake
# ---------------------------------------------------------------------------

def test_the_pinned_version_is_ci_cmake_sh_s(version: str) -> None:
    r = subprocess.run([str(REPO / "scripts" / "ci-cmake.sh"), "--version"],
                       capture_output=True, text=True, check=True)
    assert version == r.stdout.strip()
    assert re.fullmatch(r"\d+\.\d+\.\d+", version)


def test_the_pin_is_the_per_user_install_when_path_has_none(
        tmp_path: Path, xdg: Path, pin_bin: Path, version: str) -> None:
    p = pinned_cmake(REPO, env={"PATH": SYS_PATH, "XDG_CACHE_HOME": str(xdg), "HOME": "/nonexistent"})
    assert p == PinnedCMake(version=version, bin_dir=pin_bin)
    assert (p.cmake, p.ctest) == (pin_bin / "cmake", pin_bin / "ctest")


def test_home_cache_is_used_without_xdg(tmp_path: Path, version: str) -> None:
    home = tmp_path / "home"
    b = version_stubs(home / ".cache" / "axl-sdk" / "cmake" / version
                      / f"cmake-{version}-linux-{platform.machine()}" / "bin", version)
    assert pinned_cmake(REPO, env={"PATH": SYS_PATH, "HOME": str(home)}).bin_dir == b


def test_the_pin_is_path_s_when_path_already_has_it(
        tmp_path: Path, xdg: Path, pin_bin: Path, version: str) -> None:
    on_path = version_stubs(tmp_path / "ci-bin", version)
    env = {"PATH": f"{on_path}:{SYS_PATH}", "XDG_CACHE_HOME": str(xdg)}
    assert pinned_cmake(REPO, env=env).bin_dir == on_path


@pytest.mark.parametrize("shape", ["other-version", "split-dirs", "ctest-other"])
def test_a_path_cmake_that_is_not_the_pin_is_passed_over(
        tmp_path: Path, xdg: Path, pin_bin: Path, version: str, shape: str) -> None:
    a = tmp_path / "a"
    if shape == "other-version":
        version_stubs(a, "3.31.6")
        path = f"{a}:{SYS_PATH}"
    elif shape == "split-dirs":       # cmake and ctest from two directories
        b = version_stubs(tmp_path / "b", version)
        (b / "cmake").unlink()
        version_stubs(a, version)
        (a / "ctest").unlink()
        path = f"{a}:{b}:{SYS_PATH}"
    else:
        version_stubs(a, version)
        stub(a / "ctest", 'echo "ctest version 3.31.6"\n')
        path = f"{a}:{SYS_PATH}"
    assert pinned_cmake(REPO, env={"PATH": path, "XDG_CACHE_HOME": str(xdg)}).bin_dir == pin_bin


def test_a_missing_pin_is_an_error_and_nothing_is_downloaded(tmp_path: Path, version: str) -> None:
    xdg = tmp_path / "empty-xdg"
    with pytest.raises(PinError) as e:
        pinned_cmake(REPO, env={"PATH": SYS_PATH, "XDG_CACHE_HOME": str(xdg)})
    base = xdg / "axl-sdk" / "cmake" / version
    assert str(e.value) == (
        f"the pinned CMake {version} is not installed (no cmake and ctest reporting it on PATH "
        f"or in {base}/cmake-{version}-linux-{platform.machine()}/bin); install it: "
        f"{REPO}/scripts/ci-cmake.sh install {base} (or run scripts/axl-build.sh once)")
    assert not xdg.exists(), "the lookup created the cache: it must only look"


def test_a_pin_reporting_another_version_is_not_the_pin(tmp_path: Path, version: str) -> None:
    xdg = tmp_path / "x"
    version_stubs(xdg / "axl-sdk" / "cmake" / version
                  / f"cmake-{version}-linux-{platform.machine()}" / "bin", "4.0.0")
    with pytest.raises(PinError):
        pinned_cmake(REPO, env={"PATH": SYS_PATH, "XDG_CACHE_HOME": str(xdg)})


def test_no_cache_root_is_an_error(version: str) -> None:
    with pytest.raises(PinError) as e:
        pinned_cmake(REPO, env={"PATH": SYS_PATH})
    assert str(e.value) == (f"neither XDG_CACHE_HOME nor HOME is set -- nowhere to keep the "
                            f"pinned CMake {version}")


# ---------------------------------------------------------------------------
# The tree's ctest, and the configure checks
# ---------------------------------------------------------------------------

def test_the_tree_s_ctest_is_its_cache_s(tmp_path: Path, pin: PinnedCMake) -> None:
    write_cache(tmp_path / "t", CMAKE_CTEST_COMMAND="/opt/own/bin/ctest")
    assert tree_ctest(tmp_path / "t", pin) == Path("/opt/own/bin/ctest")


@pytest.mark.parametrize("cache", ["none", "no-key", "empty-value"])
def test_without_one_it_falls_back_to_the_pin(tmp_path: Path, pin: PinnedCMake, cache: str) -> None:
    """As ctest-session.sh's bare `ctest` does once axl_use_pinned_cmake put
    the pin first on PATH."""
    t = tmp_path / "t"
    t.mkdir()
    if cache == "no-key":
        write_cache(t, CMAKE_COMMAND="/x/cmake")
    elif cache == "empty-value":
        write_cache(t, CMAKE_CTEST_COMMAND="")
    assert tree_ctest(t, pin) == pin.ctest


def test_without_one_or_a_pin_it_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(TreeError) as e:
        tree_ctest(tmp_path, None)
    assert str(e.value) == (f"{tmp_path} names no ctest (CMakeCache.txt has no "
                            f"CMAKE_CTEST_COMMAND) and no pinned CMake was given")


def test_configured_means_a_cmake_cache(tmp_path: Path) -> None:
    assert not tree_configured(tmp_path / "nope")
    assert not tree_configured(tmp_path)
    write_cache(tmp_path)
    assert tree_configured(tmp_path)


def shell_foreign(tree: Path, pin: PinnedCMake) -> tuple[int, str]:
    """axl_cmake_tree_foreign's status and AXL_CMAKE_TREE_WAS, with the pin
    first on PATH (as after axl_use_pinned_cmake)."""
    r = subprocess.run([bash(), "-c", 'source "$1" && { axl_cmake_tree_foreign "$2"; '
                        'printf "%s %s" "$?" "$AXL_CMAKE_TREE_WAS"; }', "bash", str(PIN_SH), str(tree)],
                       env={"PATH": f"{pin.bin_dir}:{SYS_PATH}"}, capture_output=True, text=True,
                       check=True)
    rc, _, was = r.stdout.partition(" ")
    return int(rc), was


FOREIGN_CASES = ["no-cache", "no-command", "the-pin", "symlink-to-pin", "same-version-elsewhere",
                 "other-version", "gone"]


@pytest.mark.parametrize("case", FOREIGN_CASES)
def test_foreign_matches_axl_cmake_tree_foreign(tmp_path: Path, pin: PinnedCMake, version: str,
                                                case: str) -> None:
    t = tmp_path / "tree"
    t.mkdir()
    other = tmp_path / "other"
    was = {"the-pin": str(pin.cmake), "symlink-to-pin": str(tmp_path / "link" / "cmake"),
           "same-version-elsewhere": str(other / "cmake"), "other-version": str(other / "cmake"),
           "gone": str(tmp_path / "gone" / "cmake")}.get(case)
    if case == "symlink-to-pin":
        (tmp_path / "link").mkdir()
        (tmp_path / "link" / "cmake").symlink_to(pin.cmake)
    elif case == "same-version-elsewhere":
        version_stubs(other, version)
    elif case == "other-version":
        version_stubs(other, "3.31.6")
    if case == "no-command":
        write_cache(t, CMAKE_CTEST_COMMAND="/x/ctest")
    elif was is not None:
        write_cache(t, CMAKE_COMMAND=was)
    expect_foreign = case in ("other-version", "gone")
    got = tree_foreign(t, pin)
    rc, shell_was = shell_foreign(t, pin)
    assert (rc == 0) == expect_foreign, "the shell's own answer changed: re-read axl-cmake-pin.sh"
    assert got == (Path(shell_was) if rc == 0 else None)


def shell_tree_ok(tree: Path, repo: Path, pin: PinnedCMake) -> bool:
    r = subprocess.run([bash(), "-c", 'source "$1" && source "$2" && _cts_tree_ok "$3" "$4"',
                        "bash", str(PIN_SH), str(SESSION_SH), str(tree), str(repo)],
                       env={"PATH": f"{pin.bin_dir}:{SYS_PATH}"}, capture_output=True, text=True)
    assert r.returncode in (0, 1), r.stderr
    return r.returncode == 0


@pytest.mark.parametrize("case", ["current", "no-testfile", "template-newer", "no-registration",
                                  "foreign", "same-mtime"])
def test_current_matches_cts_tree_ok(tmp_path: Path, pin: PinnedCMake, case: str) -> None:
    repo, t = tmp_path / "repo", tmp_path / "tree"
    (repo / "cmake").mkdir(parents=True)
    tmpl = repo / "cmake" / "AxlIntegrationTests.cmake.in"
    tmpl.write_text("x\n")
    write_cache(t, CMAKE_COMMAND=str(pin.cmake) if case != "foreign" else "/gone/cmake")
    if case != "no-testfile":
        (t / "CTestTestfile.cmake").write_text("")
    reg = t / "axl-integration-ctest.cmake"
    if case != "no-registration":
        reg.write_text("")
    os.utime(tmpl, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
    if reg.exists():
        later = {"template-newer": 1_699_999_999_000_000_000,
                 "same-mtime": 1_700_000_000_000_000_000}.get(case, 1_700_000_001_000_000_000)
        os.utime(reg, ns=(later, later))
    want = case in ("current", "same-mtime")
    assert shell_tree_ok(t, repo, pin) == want, "the shell's own answer changed: re-read it"
    assert tree_current(t, repo, pin) == want


# ---------------------------------------------------------------------------
# The listing
# ---------------------------------------------------------------------------

@pytest.fixture
def stub_tree(tmp_path: Path) -> Iterator[tuple[Path, Path, Path]]:
    """(tree, the tree's stub ctest, a decoy ctest first on PATH). The stub
    records its argv and AXL_IT_POOL, then prints the recorded listing."""
    own = stub(tmp_path / "own" / "ctest",
               'd=$(dirname "$0")\n'
               'printf "%s\\n" "$@" > "$d/argv"\n'
               'printf "%s" "${AXL_IT_POOL-<unset>}" > "$d/pool"\n'
               f'cat "{LISTING}"\n')
    decoy = stub(tmp_path / "decoy" / "ctest", 'touch "$(dirname "$0")/ran"\nexit 1\n')
    t = tmp_path / "tree"
    write_cache(t, CMAKE_CTEST_COMMAND=str(own))
    yield t, own, decoy


def test_the_lister_runs_the_tree_s_ctest_with_the_pool_off(
        stub_tree: tuple[Path, Path, Path]) -> None:
    t, own, decoy = stub_tree
    tests = list_tests(t, env={"PATH": f"{decoy.parent}:{SYS_PATH}", "AXL_IT_POOL": "auto"})
    assert (own.parent / "argv").read_text().splitlines() == [
        "--test-dir", str(t), "-N", "--show-only=json-v1"]
    assert (own.parent / "pool").read_text() == "off"
    assert not (decoy.parent / "ran").exists(), "PATH's ctest ran, not the tree's"
    assert len(tests) == 5
    assert lister_argv(own, t) == [str(own), "--test-dir", str(t), "-N", "--show-only=json-v1"]


def test_the_lister_sets_the_pool_off_when_the_caller_has_none(
        stub_tree: tuple[Path, Path, Path]) -> None:
    t, own, _ = stub_tree
    list_tests(t, env={"PATH": SYS_PATH})
    assert (own.parent / "pool").read_text() == "off"


def test_the_recorded_listing_parses_to_typed_entries() -> None:
    tests = parse_listing(LISTING.read_text(), str(LISTING))
    assert [t.name for t in tests] == [
        "integration.test-9p-qemu", "integration.tmp-setup", "unit.AxlTestMem",
        "gate.check-ascii", "pytest.tools/test_tools.py"]
    nine, setup, unit, gate, py = tests
    assert nine.labels == ("arch:both", "guest:standard", "integration")
    assert nine.fixtures_required == ("integration.pool", "integration.prep", "integration.tmp")
    assert nine.fixtures_setup == ()
    assert nine.command == ("/usr/bin/bash", "/REPO/test/integration/lib/run-one.sh", "--retry",
                            "/REPO/test/integration/test-9p-qemu.sh")
    assert nine.cost == 20.0
    assert nine.depends == ("integration.pool", "integration.prep", "integration.tmp-setup")
    assert "AXL_ONE_ARCH=X64" in nine.environment
    assert nine.environment[-1] == "AXL_IT_POOL_SOCK="
    assert nine.processors is None
    assert setup.fixtures_setup == ("integration.tmp",)
    assert setup.labels == ("prep",)
    assert setup.command[3:5] == ("/dev/shm/axl-ct-0123456789", "/TREE/integration-logs/.run-owner")
    assert unit.labels == ("arch:x64", "unit")
    assert gate.labels == ("check", "gate", "verify:gates")
    assert gate.environment == ()
    assert gate.cost is None
    assert py.labels == ("arch:both", "bundle", "bundle:tools", "guest:plain", "integration",
                         "pytest")
    assert py.properties["WORKING_DIRECTORY"] == "/REPO/test"
    assert isinstance(py, CTestEntry)


def test_a_listing_with_no_command_and_scalar_values_parses() -> None:
    doc = {"kind": "ctestInfo", "version": {"major": 1, "minor": 0}, "tests": [
        {"name": "a", "properties": [{"name": "LABELS", "value": "solo"},
                                     {"name": "PROCESSORS", "value": 4}]},
        {"name": "b"}]}
    a, b = parse_listing(json.dumps(doc), "doc")
    assert (a.command, a.labels, a.processors) == ((), ("solo",), 4)
    assert (b.labels, b.properties) == ((), {})


@pytest.mark.parametrize(("text", "why"), [
    ("not json", "is not JSON"),
    ('{"kind": "other", "version": {"major": 1}, "tests": []}', "is not a ctestInfo document"),
    ('{"kind": "ctestInfo", "version": {"major": 2}, "tests": []}', "is ctestInfo version 2, not 1"),
    ('{"kind": "ctestInfo", "version": {"major": 1}}', "has no tests list"),
    ('{"kind": "ctestInfo", "version": {"major": 1}, "tests": [{"nom": "x"}]}', "test 0 has no name"),
    ('{"kind": "ctestInfo", "version": {"major": 1}, "tests": [{"name": "x", "properties": [1]}]}',
     "test x: a property is not a name/value pair"),
])
def test_a_malformed_listing_is_an_error(text: str, why: str) -> None:
    with pytest.raises(TreeError) as e:
        parse_listing(text, "WHERE")
    assert str(e.value) == f"the listing (WHERE) {why}"


def test_a_failing_ctest_is_an_error(tmp_path: Path) -> None:
    bad = stub(tmp_path / "bad" / "ctest", 'echo "no such dir" >&2\nexit 8\n')
    write_cache(tmp_path / "t", CMAKE_CTEST_COMMAND=str(bad))
    with pytest.raises(TreeError) as e:
        list_tests(tmp_path / "t", env={"PATH": SYS_PATH})
    assert str(e.value) == (f"cannot list {tmp_path / 't'}'s tests ({bad} -N "
                            f"--show-only=json-v1, exit 8): no such dir")


def test_a_ctest_that_cannot_start_is_an_error(tmp_path: Path) -> None:
    write_cache(tmp_path / "t", CMAKE_CTEST_COMMAND=str(tmp_path / "gone" / "ctest"))
    with pytest.raises(TreeError) as e:
        list_tests(tmp_path / "t", env={"PATH": SYS_PATH})
    assert str(e.value).startswith(f"cannot run {tmp_path / 'gone' / 'ctest'}: ")


def ctest_n_names(ctest: Path, tree: Path) -> list[str]:
    r = subprocess.run([str(ctest), "--test-dir", str(tree), "-N"],
                       env={**os.environ, "AXL_IT_POOL": "off"}, capture_output=True, text=True,
                       check=True)
    return re.findall(r"^\s*Test\s+#\d+: (.*)$", r.stdout, re.MULTILINE)


def test_the_real_tree_lists_what_ctest_n_lists() -> None:
    tree = REPO / "build" / "x64-debug"
    if not (tree / "CTestTestfile.cmake").is_file():
        pytest.skip(f"{tree} is not configured")
    pin = pinned_cmake(REPO)
    names = [t.name for t in list_tests(tree, pin=pin)]
    assert names == ctest_n_names(pin.ctest, tree)
    assert len(names) > 100


# ---------------------------------------------------------------------------
# The owner record
# ---------------------------------------------------------------------------

def test_the_owner_record_is_the_tree_s() -> None:
    t = Path("/b/x64-debug")
    assert owner_record_path(t) == Path("/b/x64-debug/integration-logs/.run-owner")
    assert owner_record_path(t, stub=True) == Path("/b/x64-debug/integration-logs-stub/.run-owner")


@pytest.fixture(scope="module")
def live_pid() -> Iterator[int]:
    p = subprocess.Popen(["sleep", "300"])
    yield p.pid
    p.kill()
    p.wait()


@pytest.fixture(scope="module")
def dead_pid() -> int:
    p = subprocess.Popen(["true"])
    p.wait()
    return p.pid


def shell_busy(owner: Path) -> tuple[str, int]:
    """cts_tree_busy's output and status on @owner."""
    r = subprocess.run([bash(), "-c", 'source "$1"; cts_tree_busy "$2"', "bash", str(SESSION_SH),
                        str(owner)], capture_output=True)
    return r.stdout.decode("utf-8", "surrogateescape"), r.returncode


OWNER_CASES: dict[str, bytes | None] = {
    "live": b"{live}\n", "live-no-newline": b"{live}", "live-many-newlines": b"{live}\n\n\n",
    "live-leading-zero": b"0{live}\n", "live-nul": b"\0{live}\n",
    "stale": b"{dead}\n", "group-zero": b"0\n",
    "empty": b"", "newline-only": b"\n", "letters": b"abc\n", "leading-space": b" {live}\n",
    "trailing-space": b"{live} \n", "cr": b"{live}\r\n", "two-lines": b"{live}\n{live}\n",
    "signed": b"+{live}\n", "negative": b"-1\n", "past-pid_t": b"2147483648\n",
    "past-intmax": b"99999999999999999999\n", "not-utf8": b"\xff\n", "arabic-digit": "١\n".encode(),
    "init-eperm": b"1\n", "missing": None,
}


@pytest.mark.parametrize("case", list(OWNER_CASES))
def test_busy_matches_cts_tree_busy(tmp_path: Path, live_pid: int, dead_pid: int, case: str) -> None:
    owner = tmp_path / "integration-logs" / ".run-owner"
    raw = OWNER_CASES[case]
    if raw is not None:
        owner.parent.mkdir()
        owner.write_bytes(raw.replace(b"{live}", str(live_pid).encode())
                          .replace(b"{dead}", str(dead_pid).encode()))
    out, rc = shell_busy(owner)
    got = tree_busy(owner)
    assert (got or "", 0 if got is not None else 1) == (out, rc)
    rec = read_owner(owner)
    assert rec.live == (got is not None)
    if case.startswith("live"):
        assert rec.live and rec.pid == live_pid
    if case == "stale":
        assert not rec.live and rec.pid == dead_pid


@pytest.mark.parametrize("raw", [b"0\n", b"00\n", b"0", b"000\n"])
def test_an_owner_record_of_zero_is_no_owner(tmp_path: Path, raw: bytes) -> None:
    # §5 trap 13 (refused, Mike 2026-12-01): `kill -0 0` signals the
    # caller's own process group, so a 0 read as a live owner and the tree
    # as busy forever. Neither reader takes it now.
    owner = tmp_path / ".run-owner"
    owner.write_bytes(raw)
    assert shell_busy(owner) == ("", 1)
    assert tree_busy(owner) is None
    rec = read_owner(owner)
    assert (rec.pid, rec.live) == (None, False)


def test_a_directory_or_unreadable_record_is_not_busy(tmp_path: Path, live_pid: int) -> None:
    d = tmp_path / "dir"
    d.mkdir()
    assert tree_busy(d) is None and shell_busy(d) == ("", 1)
    u = tmp_path / "unreadable"
    u.write_text(f"{live_pid}\n")
    u.chmod(0)
    try:
        want = shell_busy(u)
        assert (tree_busy(u) or "", 0 if tree_busy(u) is not None else 1) == want
    finally:
        u.chmod(0o644)


def test_the_record_s_fields(tmp_path: Path, live_pid: int) -> None:
    o = tmp_path / ".run-owner"
    o.write_text(f"0{live_pid}\n")
    rec = read_owner(o)
    assert (rec.path, rec.text, rec.pid, rec.live) == (o, f"0{live_pid}", live_pid, True)
    o.write_text("junk\n")
    rec = read_owner(o)
    assert (rec.text, rec.pid, rec.live) == ("junk", None, False)
    rec = read_owner(tmp_path / "none")
    assert (rec.text, rec.pid, rec.live) == (None, None, False)
