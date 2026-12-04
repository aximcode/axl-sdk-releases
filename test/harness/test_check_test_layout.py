"""gate.check-test-layout (scripts/check-test-layout.py): the test tree laid
out module first (docs/AXL-Test-Runner-Port-Design.md §17), host-only.

A clean fixture checkout is the control (exactly clean, counted); each other
row puts one file in one wrong place and pins the exact complaint; the real
tree is clean.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
GATE = REPO / "scripts" / "check-test-layout.py"

CLEAN: dict[str, str] = {
    "src/gfx/a.c": "", "src/net/b.c": "", "src/data/c.c": "",
    "tools/grep.c": "", "tools/sshd.c": "",
    "test/conftest.py": "", "test/pytest.ini": "", "test/README.md": "",
    "test/CMakeLists.txt": "", "test/axl-test.h": "",
    "test/axltest/__init__.py": "",
    "test/harness/test_h.py": "", "test/harness/helper.sh": "", "test/harness/fixtures/g.json": "",
    "test/gfx/axl-test-gfx.c": "", "test/gfx/test_gfx.py": "", "test/gfx/fixtures/img.png": "",
    "test/data/axl-test-data.c": "", "test/data/corpus.h": "",
    "test/net/axl-test-net.c": "", "test/net/jose/test_jose.py": "",
    "test/net/crypto/fixtures/v.h": "",
    "test/tools/test_tools.py": "", "test/tools/sshd/axl-test-sshd.c": "",
    "test/integration/test-a.sh": "", "test/integration/test-b-selftest.sh": "",
    "test/integration/fixture.c": "", "test/integration/lib/x.sh": "",
    "scripts/check-test-layout.frozen": ("# test/integration/ at the move\n"
                                         "test/integration/test-a.sh\n"
                                         "test/integration/test-b-selftest.sh\n"
                                         "test/integration/fixture.c\n"
                                         "test/integration/lib/x.sh\n"),
    "test/fuzz/f.c": "", "test/pool/p.py": "", "test/fixtures/hw/dump.bin": "",
}
CLEAN_LINE = ("check-test-layout: clean -- 4 unit sources and 4 pytest files in 7 test "
              "directories; 2 of 2 bash tests left in test/integration/\n")


def tree(root: Path, extra: dict[str, str] | None = None, drop: tuple[str, ...] = ()) -> Path:
    for rel, text in {**CLEAN, **(extra or {})}.items():
        if rel in drop:
            continue
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return root


def gate(root: Path) -> tuple[int, str, str]:
    r = subprocess.run([sys.executable, str(GATE), "--root", str(root)],
                       capture_output=True, text=True, check=False)
    return r.returncode, r.stdout, r.stderr


def fails(*lines: str) -> tuple[int, str, str]:
    return (1, f"check-test-layout: FAIL -- {len(lines)} problem(s):\n"
               + "".join(f"  {ln}\n" for ln in lines), "")


def test_control_a_tree_laid_out_module_first_is_clean(tmp_path: Path) -> None:
    assert gate(tree(tmp_path)) == (0, CLEAN_LINE, "")


@pytest.mark.parametrize(("extra", "want"), [
    ({"test/bogus/test_x.py": ""},
     "test/bogus/: no src/ module, and not one of axltest, harness, tools, net, "
     "integration, fuzz, pool, fixtures"),
    ({"test/test_root.py": ""},
     "test/test_root.py: only conftest.py, pytest.ini, pyrightconfig.json, requirements.txt, "
     "README.md, CMakeLists.txt, axl-test.h, axl-test-flushfail-fs.h belong at the root "
     "of test/ -- a test goes in its module's directory"),
    ({"test/net/smtp/test_s.py": ""},
     "test/net/smtp/: no net feature (ssh, http, tcp, udp, tls, crypto, jose, url) "
     "-- a new one is added to layout.NET_FEATURES with the design"),
    ({"test/tools/nope/test_n.py": ""},
     "test/tools/nope/: no tool tools/nope.c or tools/nope/"),
    ({"test/gfx/img2.png": ""},
     "test/gfx/img2.png: data in a module directory -- it belongs in test/gfx/fixtures/"),
    ({"test/net/crypto/v.bin": ""},
     "test/net/crypto/v.bin: data in a module directory -- it belongs in test/net/crypto/fixtures/"),
    ({"test/gfx/fixtures/test_hidden.py": ""},
     "test/gfx/fixtures/test_hidden.py: pytest never collects a test under fixtures/ "
     "(pytest.ini norecursedirs)"),
    ({"test/axltest/axl-test-x.c": ""},
     "test/axltest/axl-test-x.c: a unit test source outside a module directory"),
    ({"test/integration/test-new.sh": ""},
     "test/integration/test-new.sh: new in test/integration/ since the move -- a new test is "
     "written in pytest, in its module's directory; the bash tree only shrinks"),
    ({"test/integration/new-fixture.c": ""},
     "test/integration/new-fixture.c: new in test/integration/ since the move -- a new test is "
     "written in pytest, in its module's directory; the bash tree only shrinks"),
    ({"test/axltest/sub/test_x.py": ""},
     "test/axltest/sub/test_x.py: a pytest file outside a module directory"),
    ({"test/gfx/.blob.bin": ""},
     "test/gfx/.blob.bin: data in a module directory -- it belongs in test/gfx/fixtures/"),
])
def test_each_file_in_a_wrong_place_is_named(tmp_path: Path, extra: dict[str, str], want: str) -> None:
    assert gate(tree(tmp_path, extra)) == fails(want)


def test_a_deleted_bash_test_needs_no_edit(tmp_path: Path) -> None:
    # P9 deletes a converted test and touches nothing else: one fewer.
    root = tree(tmp_path, drop=("test/integration/test-a.sh",))
    assert gate(root) == (0, CLEAN_LINE.replace("2 of 2 bash", "1 of 2 bash"), "")


@pytest.mark.parametrize(("drop", "why"), [
    (("scripts/check-test-layout.frozen",), "no {root}/scripts/check-test-layout.frozen"),
    (tuple(f for f in CLEAN if f.startswith("src/")), "no {root}/src: no module to judge by"),
    (tuple(f for f in CLEAN if f.startswith("test/")), "no {root}/test"),
], ids=["no-snapshot", "no-src", "no-test"])
def test_what_it_cannot_judge_is_a_refusal(tmp_path: Path, drop: tuple[str, ...], why: str) -> None:
    root = tree(tmp_path, drop=drop)
    assert gate(root) == (2, "", f"check-test-layout: CANNOT RUN -- {why.format(root=root)}\n")


def test_nothing_counted_is_a_refusal_not_clean(tmp_path: Path) -> None:
    root = tree(tmp_path, drop=tuple(f for f in CLEAN if f.startswith("test/")
                                     and not f.startswith("test/integration/")))
    assert gate(root) == (2, "", "check-test-layout: CANNOT RUN -- no unit source or pytest "
                                 "file under test/: it could not have looked\n")


def test_the_real_tree_is_clean() -> None:
    rc, out, err = gate(REPO)
    assert (rc, err) == (0, ""), out + err
    # Every unit binary the build lists, no more and no fewer.
    units = (REPO / "test" / "CMakeLists.txt").read_text().count("\n    AxlTest")
    assert out.startswith(f"check-test-layout: clean -- {units} unit sources and "), out


def jobs(path: str) -> set[str]:
    r = subprocess.run([str(REPO / "scripts" / "which-gates.sh"), "--porcelain", "--files", path],
                       cwd=REPO, capture_output=True, text=True, check=False)
    line = next(ln for ln in r.stdout.splitlines() if ln.startswith("jobs="))
    return set(filter(None, line.removeprefix("jobs=").split(",")))


@pytest.mark.parametrize("path", ["test/gfx/foo.png", "test/integration/new-thing.txt",
                                  "test/README.md"])
def test_a_change_it_judges_routes_the_gates_job(path: str) -> None:
    # A file dropped in the wrong place is this gate's to find; routed to no
    # job, verify.sh --affected would never run it for exactly that change.
    assert "gates" in jobs(path)


def test_control_a_change_outside_test_does_not_route_it_for_layout() -> None:
    assert "gates" not in jobs("/".join(("docs", "ROADMAP.md")))
