"""axltest.meta against the parser it replaces: discover.sh's test_meta_field.

Host-only. The parity test asks bash itself (meta-fields.sh sources the tree's
discover.sh) for every field of every test-*.sh in the tree and requires
meta.py's answer to be the same string. The fixture table pins the header
rules by EXACT value -- each row is checked against bash too, so a row cannot
pin a behaviour discover.sh does not have.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from axltest import meta
from axltest.plugin import TREE


DISCOVER = TREE / "test" / "integration" / "lib" / "discover.sh"
HELPER = Path(__file__).resolve().parent / "meta-fields.sh"

# Every field discover.sh reads: test_meta_get / test_meta_field calls in
# discover.sh itself (arch, cpu, builds, guest, leases, size-gate*,
# build-backend, local-only), run-integration.sh and the CTest emitter (est,
# needs, local-only), check-test-est.py (est).
FIELDS = ("arch", "needs", "est", "cpu", "local-only", "builds", "guest", "leases",
          "size-gate", "size-gate-paths", "size-gate-exclude", "build-backend")


def bash_answers(paths: list[Path], fields: tuple[str, ...] = FIELDS) -> list[list[str]]:
    """discover.sh's answer for each path: one value per field, then the
    guest=none reason."""
    r = subprocess.run(["bash", str(HELPER), str(DISCOVER), ",".join(fields),
                        *[str(p) for p in paths]],
                       capture_output=True, check=False)
    assert r.returncode == 0, r.stderr.decode(errors="replace")
    lines = r.stdout.decode("utf-8", errors="surrogateescape").split("\n")
    assert lines[-1] == "", "the helper's output does not end in a newline"
    lines.pop()
    per = len(fields) + 1
    assert len(lines) == len(paths) * per, \
        f"{len(lines)} lines from bash for {len(paths)} files x {per}"
    return [lines[i * per:(i + 1) * per] for i in range(len(paths))]


def py_answers(path: Path, fields: tuple[str, ...] = FIELDS) -> list[str]:
    """meta.py's answer, in bash_answers' shape: the raw field read for each
    field, then the guest=none reason."""
    return [*(meta.field(path, f) for f in fields), meta.guest_none_reason(path)]


# ---------------------------------------------------------------------------
# Parity over the tree
# ---------------------------------------------------------------------------

def test_every_field_of_every_test_matches_discover_sh() -> None:
    tests = sorted((TREE / "test" / "integration").glob("test-*.sh"))
    assert len(tests) > 300, f"only {len(tests)} test-*.sh found under {TREE}"
    want = bash_answers(tests)
    diffs: list[str] = []
    for path, bash in zip(tests, want, strict=True):
        got = py_answers(path)
        for name, b, p in zip((*FIELDS, "guest=none reason"), bash, got, strict=True):
            if b != p:
                diffs.append(f"{path.name} {name}: bash {b!r}, meta.py {p!r}")
    assert diffs == []
    # The control: bash really answered from the files, not only defaults.
    # Values the tree holds today that no default produces.
    by_name = {p.name: dict(zip((*FIELDS, "reason"), a, strict=True))
               for p, a in zip(tests, want, strict=True)}
    assert sum(1 for a in by_name.values() if a["builds"]) > 100
    assert sum(1 for a in by_name.values() if a["arch"] == "both") > 100
    assert sum(1 for a in by_name.values() if a["reason"]) > 10
    assert by_name["test-ctest-integration.sh"]["arch"] == "none"


def test_parse_is_the_raw_reads() -> None:
    """parse() carries exactly the raw reads, field by field."""
    path = TREE / "test" / "integration" / "test-ctest-integration.sh"
    m = meta.parse(path)
    assert [getattr(m, meta.ATTRS[f]) for f in FIELDS] == [meta.field(path, f) for f in FIELDS]
    assert m.guest_none_reason == meta.guest_none_reason(path)
    assert tuple(meta.ATTRS) == FIELDS


# ---------------------------------------------------------------------------
# The rules, pinned on fixtures (and each row against bash)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Row:
    id: str
    text: bytes
    want: dict[str, str]          # field -> exact value; unnamed fields: their default


DEFAULT = {"arch": "x64", "est": "20", "cpu": "1", "local-only": "0"}

ROWS = (
    Row("ghost-heredoc-line-is-not-header",
        b"#!/bin/bash\n# test-meta: arch=aa64 est=7\nset -e\ncat > f <<SH\n"
        b"# test-meta: arch=both local-only=1 guest=plain builds=x leases=plain\nSH\n",
        {"arch": "aa64", "est": "7"}),
    Row("missing-arch-is-x64",
        b"#!/bin/bash\n# test-meta: needs=swtpm est=3 local-only=1\n",
        {"needs": "swtpm", "est": "3", "local-only": "1"}),
    Row("no-header-at-all-is-every-default", b"#!/bin/bash\necho hi\n", {}),
    Row("empty-file", b"", {}),
    Row("field-without-equals-is-absent",
        b"#!/bin/bash\n# test-meta: arch est=5 cpu\n", {"est": "5"}),
    Row("unknown-field-is-ignored",
        b"#!/bin/bash\n# test-meta: bogus=1 arch=both\n", {"arch": "both"}),
    Row("empty-value-is-absent-and-a-later-line-may-fill-it",
        b"#!/bin/bash\n# test-meta: arch= needs= est=4\n# test-meta: arch=aa64\n",
        {"arch": "aa64", "est": "4"}),
    Row("first-header-line-naming-a-field-wins",
        b"#!/bin/bash\n# test-meta: est=5\n# test-meta: est=9 cpu=2\n",
        {"est": "5", "cpu": "2"}),
    Row("a-blank-or-comment-line-keeps-the-block-open",
        b"#!/bin/bash\n# a comment\n\n   \n\t# indented\n# test-meta: guest=plain\n",
        {"guest": "plain"}),
    Row("a-code-line-ends-the-block",
        b"#!/bin/bash\nset -e\n# test-meta: arch=aa64\n", {}),
    Row("the-prefix-is-exact",
        b"#!/bin/bash\n #test-meta: est=1\n # test-meta: est=2\n#  test-meta: est=3\n"
        b"#test-meta: est=4\n", {}),
    Row("a-field-is-anchored-at-a-word-boundary",
        b"#!/bin/bash\n# test-meta: builds=manifest=1,xest=3 size-gate-paths=src/\n",
        {"builds": "manifest=1,xest=3", "size-gate-paths": "src/"}),
    Row("size-gate-is-not-size-gate-paths",
        b"#!/bin/bash\n# test-meta: size-gate-paths=src/ size-gate-exclude=*.md\n",
        {"size-gate-paths": "src/", "size-gate-exclude": "*.md"}),
    Row("a-value-ends-at-a-space-only",
        b"#!/bin/bash\n# test-meta: needs=a,b\tx est=6\r\n",
        {"needs": "a,b\tx", "est": "6\r"}),
    Row("a-field-glued-to-the-prefix-is-absent",
        b"#!/bin/bash\n# test-meta:arch=aa64\n", {}),
    Row("a-tab-before-a-field-is-a-boundary",
        b"#!/bin/bash\n# test-meta: est=8\tcpu=3\n", {"est": "8\tcpu=3", "cpu": "3"}),
    Row("a-last-line-without-newline-is-read",
        b"#!/bin/bash\n# test-meta: leases=plain,smp", {"leases": "plain,smp"}),
    Row("a-nul-byte-is-dropped-as-bash-read-drops-it",
        b"#!/bin/bash\n# test-meta: gu\0est=plain build-backend=make\n",
        {"guest": "plain", "build-backend": "make"}),
    Row("guest-none-reason-from-the-header-only",
        b"#!/bin/bash\n# test-meta: guest=none\n#   guest=none:  boots its own  \ntrue\n"
        b"# guest=none: ghost\n",
        {"guest": "none", "reason": "boots its own"}),
    Row("guest-none-reason-first-wins",
        b"#!/bin/bash\n# guest=none: one\n# guest=none: two\n", {"reason": "one"}),
)


@pytest.mark.parametrize("row", ROWS, ids=[r.id for r in ROWS])
def test_header_rule(row: Row, tmp_path: Path) -> None:
    path = tmp_path / "test-fixture.sh"
    path.write_bytes(row.text)
    want = [row.want.get(f, DEFAULT.get(f, "")) for f in FIELDS] + [row.want.get("reason", "")]
    assert bash_answers([path]) == [want], "the row does not pin discover.sh's behaviour"
    assert py_answers(path) == want


def test_a_missing_file_is_every_default(tmp_path: Path) -> None:
    path = tmp_path / "absent.sh"
    want = [DEFAULT.get(f, "") for f in FIELDS] + [""]
    assert bash_answers([path]) == [want]
    assert py_answers(path) == want


def test_parse_types_the_header() -> None:
    m = meta.parse(TREE / "test" / "integration" / "test-ctest-integration.sh")
    assert isinstance(m, meta.TestMeta)
    assert m.arch == "none"
    assert m.local_only == meta.field(TREE / "test" / "integration" /
                                      "test-ctest-integration.sh", "local-only")


def test_defaults_are_discover_sh_s() -> None:
    assert meta.DEFAULTS == {"arch": "x64", "est": "20", "cpu": "1", "local-only": "0"}


def test_a_field_name_that_is_not_a_name_is_refused(tmp_path: Path) -> None:
    """bash interpolates the name into a regex unescaped; meta.py refuses a
    name that would make that a different question."""
    path = tmp_path / "t.sh"
    path.write_text("# test-meta: a.b=1\n")
    with pytest.raises(ValueError, match=r"^not a test-meta field name: 'a\.b'$"):
        meta.field(path, "a.b")


# ---------------------------------------------------------------------------
# Discovery's NAME rule
# ---------------------------------------------------------------------------

NAMES = ("test-a.sh", "test-axl.sh", "test-all.sh", "test-x-selftest.sh", "test-selftest.sh",
         "test--selftest.sh", "test-.sh", "tes-a.sh", "test-a.bash", "test-a.sh.bak",
         "test/integration/test-a.sh", "test/integration/lib/test-cache.sh",
         "/abs/test/integration/test-a.sh", "x/test/integration/test-a.sh",
         "xtest/integration/test-a.sh", "test/integration/test-axl.sh",
         "test/integration/test-a-selftest.sh", "test/integration/", "", "/",
         "test/integration/test-a b.sh", "test/integration/test-é.sh",
         "./test/integration/test-a.sh", "test/integration//test-a.sh")


def test_is_test_name_is_discover_sh_s() -> None:
    r = subprocess.run(["bash", "-c", 'source "$1"; shift; for n in "$@"; do '
                        'if discover_is_test_name "$n"; then echo 1; else echo 0; fi; done',
                        "is-test-name", str(DISCOVER), *NAMES],
                       capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr
    bash = [line == "1" for line in r.stdout.split("\n")[:-1]]
    assert [meta.is_test_name(n) for n in NAMES] == bash
    # The control: both answers occur, so the comparison can disagree.
    assert sorted(set(bash)) == [False, True]


# ---------------------------------------------------------------------------
# No ghost reads as a header (docs/AXL-Test-Runner-Port-Design.md §6 S3)
# ---------------------------------------------------------------------------

def _whole_file(path: Path, name: str) -> str | None:
    """The value a WHOLE-FILE reader would take (every `# test-meta:` line,
    a heredoc's too, joined; the first naming @name wins) -- the reader S3
    removed, kept here only as the thing a ghost would fool."""
    lines = [ln for ln in path.read_text(encoding="utf-8", errors="replace").split("\n")
             if ln.startswith("# test-meta:")]
    for ln in lines:
        for word in ln.split(" "):
            if word.startswith(f"{name}=") and word != f"{name}=":
                return word[len(name) + 1:]
    return None


def _header_value(path: Path, name: str) -> str | None:
    for ln in meta.header(path):
        if not ln.startswith("# test-meta:"):
            continue
        for word in ln.split(" "):
            if word.startswith(f"{name}=") and word != f"{name}=":
                return word[len(name) + 1:]
    return None


def test_no_test_file_s_arch_reads_differently_whole_file() -> None:
    # A test-*.sh whose header names no arch= but whose fixture heredoc
    # does would read as THAT arch to any whole-file reader (three selftests
    # did: their first heredoc said arch=both or x64). Each states its own.
    bad = [f"{p.name}: whole-file {_whole_file(p, 'arch')}, header {_header_value(p, 'arch')}"
           for p in sorted((TREE / "test" / "integration").glob("test-*.sh"))
           if _whole_file(p, "arch") != _header_value(p, "arch")]
    assert bad == []


def test_no_discovered_test_has_a_ghost_field() -> None:
    # For a test discovery runs, EVERY field: its fixtures' lines must not
    # supply what its header does not say.
    bad: list[str] = []
    for p in sorted((TREE / "test" / "integration").glob("test-*.sh")):
        if not meta.is_test_name(str(p)):
            continue
        bad += [f"{p.name}: {f}" for f in FIELDS if _whole_file(p, f) != _header_value(p, f)]
    assert bad == []


def test_control_the_ghost_check_sees_a_ghost(tmp_path: Path) -> None:
    t = tmp_path / "test-ghost-qemu.sh"
    t.write_text("#!/bin/bash\necho\ncat <<'X'\n# test-meta: arch=both\nX\n", encoding="utf-8")
    assert (_whole_file(t, "arch"), _header_value(t, "arch")) == ("both", None)
