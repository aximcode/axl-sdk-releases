"""axltest.runner.quote: bash's `printf %q`, byte for byte (host-only).

The goldens pin the runner's `ctest:` line as bash prints it
(docs/AXL-Test-Runner-Port-Design.md §5, trap 1), so every case here is
judged against bash ITSELF: the string goes to bash as an argv element and
its builtin printf quotes it. The quoting depends on the locale (a valid
printable UTF-8 character is literal under a UTF-8 LC_CTYPE and octal under
C), so each case runs under both.
"""
from __future__ import annotations

import os
import random
import shutil
import subprocess
import unicodedata

import pytest

from axltest.runner.quote import bash_q


# The two locales bash_q models: (utf8, the LC_ALL bash runs under).
LOCALES = [pytest.param(False, "C", id="C"), pytest.param(True, "C.UTF-8", id="UTF-8")]

# The golden's own placeholder (test-runner-selftest.sh, the ten-set matrix).
GOLDEN = "<a fresh axl-runlog-stub.* in $TMPDIR>/_selected.txt"
GOLDEN_Q = r"\<a\ fresh\ axl-runlog-stub.\*\ in\ \$TMPDIR\>/_selected.txt"

CORPUS: list[str] = [
    "",
    "plain",
    "a b", " lead", "trail ", "two  spaces",
    "it's", "'", "''", 'say "hi"', '"', "mixed '\"",
    "$", "$HOME", "${x}", "a$b", "$(id)", "`id`",
    "\\", "a\\b", "\\\\", "trail\\",
    "*", "a*b", "?", "[abc]", "{a,b}", "a]b", "!", "!!", "^",
    "~", "~/x", "a~b", "x/~", ":~", "a:~b", "=~", "a=~", "k=v", "a==b",
    "#", "#a", "a#", "a #b",
    "&", ";", "|", "<", ">", "(", ")", "a,b", "%", "@", "+", "-", "--x", ".", "/",
    "\n", "a\nb", "\t", "a\tb", "\r", "\a", "\b", "\f", "\v", "\x1b", "\x1b[0m",
    "\x01", "\x1f", "\x7f", "a\x01b", "it's\n", "\\\n", "$'\x01'",
    "é", "日本", "é x", "café's", "a b", "​", "\u0085", " ", " ",
    "￾", "\U0001f600", "é", "́", "\U0010ffff", "\U000e0001",
    "é\x01", "日\n本",
    # Raw bytes (os.fsdecode's surrogateescape): invalid and truncated UTF-8.
    "\udce9", "a\udc80b", "\udcc3", "\udcc3(", "\udced\udca0\udc80", "\udcf4\udc90\udc80\udc80",
    "\udcc0\udcaf", "\udce2\udc82", "\udcff~",
    GOLDEN,
]


def bash_quotes(strings: list[str], locale: str) -> list[str]:
    """What bash's builtin `printf %q` prints for each of @strings, run under
    LC_ALL=@locale: one bash, the strings as its argv."""
    bash = shutil.which("bash")
    assert bash is not None, "no bash on PATH"
    r = subprocess.run([bash, "-c", 'printf "%q\\0" "$@"', "bash", *strings],
                       env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LC_ALL": locale},
                       capture_output=True, check=True)
    out = r.stdout.split(b"\0")
    assert out[-1] == b"", f"bash's output did not end in NUL: {r.stdout[-40:]!r}"
    got = [o.decode("utf-8", "surrogateescape") for o in out[:-1]]
    assert len(got) == len(strings)
    return got


def test_the_golden_placeholder_renders_as_the_golden_pins_it() -> None:
    assert bash_q(GOLDEN, utf8=False) == GOLDEN_Q
    assert bash_q(GOLDEN, utf8=True) == GOLDEN_Q


@pytest.mark.parametrize(("utf8", "locale"), LOCALES)
def test_the_corpus_quotes_as_bash_quotes_it(utf8: bool, locale: str) -> None:
    want = bash_quotes(CORPUS, locale)
    bad = [(s, bash_q(s, utf8=utf8), w) for s, w in zip(CORPUS, want) if bash_q(s, utf8=utf8) != w]
    assert bad == []


# Fixed: a failure names a seed that reproduces it.
FUZZ_SEED = 20261130
FUZZ_COUNT = 3000
# Every ASCII byte bash can hold (no NUL), the classes the rules split on
# (printable non-ASCII, non-printable non-ASCII, unassigned), and raw bytes.
_ALPHABET: list[str] = (
    [chr(c) for c in range(1, 128)]
    + list("é日 ​\u0085 ￾\U0001f600́⿼\U0002ebf0")
    + [chr(0xDC00 + b) for b in (0x80, 0xA0, 0xBF, 0xC3, 0xE2, 0xED, 0xF0, 0xF4, 0xFF)]
)


def fuzz_corpus() -> list[str]:
    rng = random.Random(FUZZ_SEED)
    weights = [3 if c.isascii() and c.isprintable() else 1 for c in _ALPHABET]
    return ["".join(rng.choices(_ALPHABET, weights, k=rng.randint(0, 12)))
            for _ in range(FUZZ_COUNT)]


@pytest.mark.parametrize(("utf8", "locale"), LOCALES)
def test_random_strings_quote_as_bash_quotes_them(utf8: bool, locale: str) -> None:
    strings = fuzz_corpus()
    want = bash_quotes(strings, locale)
    bad = [(s, bash_q(s, utf8=utf8), w) for s, w in zip(strings, want) if bash_q(s, utf8=utf8) != w]
    assert bad[:5] == [], f"{len(bad)} of {len(strings)} differ (seed {FUZZ_SEED})"


def test_every_code_point_is_printable_exactly_when_bash_says() -> None:
    """The whole of Unicode under UTF-8, after a printable ASCII byte (so the
    rule is which character forces $'...'): this is what catches a quoter
    that decides printability from anything but this host's C library --
    Python's unicodedata carries its own Unicode version, 4803 code points
    behind glibc 2.43's (Python 3.14, Ubuntu 26.04)."""
    cps = [cp for cp in range(0x80, 0x110000) if not 0xD800 <= cp <= 0xDFFF]
    bad: list[str] = []
    for i in range(0, len(cps), 20000):
        strings = ["x" + chr(cp) for cp in cps[i:i + 20000]]
        for s, w in zip(strings, bash_quotes(strings, "C.UTF-8")):
            if bash_q(s, utf8=True) != w:
                bad.append(f"U+{ord(s[1]):04X} {unicodedata.category(s[1])}: {w!r}")
    assert bad[:10] == [], f"{len(bad)} code points differ (unicodedata {unicodedata.unidata_version})"


def test_the_default_locale_is_this_process_ctype() -> None:
    """utf8=None reads the codeset Python's startup setlocale chose, the one
    a bash started from here would use."""
    strings = ["é", "a b", "\udce9"]
    bash = shutil.which("bash")
    assert bash is not None
    r = subprocess.run([bash, "-c", 'printf "%q\\0" "$@"', "bash", *strings],
                       capture_output=True, check=True)
    want = [o.decode("utf-8", "surrogateescape") for o in r.stdout.split(b"\0")[:-1]]
    assert [bash_q(s) for s in strings] == want


@pytest.mark.parametrize("s", ["a\0b", "\0", "\ud800"])
def test_a_string_bash_cannot_hold_is_refused(s: str) -> None:
    with pytest.raises(ValueError):
        bash_q(s)
