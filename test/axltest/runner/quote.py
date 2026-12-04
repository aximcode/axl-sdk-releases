"""bash's `printf %q`, byte for byte (GNU bash 5.2).

The goldens pin the runner's `ctest:` line as bash prints it, and
shlex.quote differs (it single-quotes; bash backslash-escapes), so the port
needs bash's own rules (docs/AXL-Test-Runner-Port-Design.md §5, trap 1).
They are those of bash's printf.def (`%q`) and lib/sh: shquote.c
(sh_backslash_quote) and strtrans.c (ansic_shouldquote, ansic_quote):

1. The empty string is `''`.
2. A string holding any character that is not PRINTABLE -- a control byte,
   DEL, an invalid UTF-8 sequence, a non-printable character -- is quoted
   whole as $'...' (ansic_quote): ESC, BEL, VT, BS, FF, LF, CR and TAB are
   \\E \\a \\v \\b \\f \\n \\r \\t; a backslash and a single quote get a
   backslash; any other non-printable byte is \\ooo (three octal digits), one
   BYTE at a time, so a non-printable multibyte character, or an invalid
   lead byte, is octal for each of its bytes; everything printable is
   literal, a printable multibyte character included.
3. Otherwise each byte of
       space ! " $ & ' ( ) * , ; < > ? [ \\ ] ^ ` { | }
   gets a backslash; so does `#` as the FIRST byte, and `~` as the first
   byte or right after `:` or `=` (bash's tilde-expansion positions; flags 1
   of sh_backslash_quote). `=`, `:`, `~` and `#` elsewhere, `%`, `+`, `-`,
   `.`, `/`, `@` and a printable multibyte character are literal.

PRINTABLE depends on the locale's LC_CTYPE, and that is a trap of its own:
- Under C (POSIX) every byte above 0x7f is non-printable: `é` is $'\\303\\251'.
- Under UTF-8, a character is printable when the C library's iswprint says
  so. glibc derives that from Unicode: every ASSIGNED code point except the
  controls (Cc) and U+2028/U+2029. This module asks Python's unicodedata,
  which can lag the C library's Unicode version: Python 3.12 has Unicode
  15.0, glibc 2.39 15.1, whose 627 new code points are added here when the
  unicodedata in hand is older. test_runner_quote.py sweeps every code point
  against bash, so a host whose versions drift apart fails there, not in a
  golden.
Only C and UTF-8 are modelled; any other codeset (Latin-1, EUC-JP) is
treated as C.

Strings carry raw bytes as os.fsdecode does (surrogateescape, U+DC80-U+DCFF),
so a path that is not valid UTF-8 quotes as bash quotes its bytes. A NUL or
any other lone surrogate cannot be an argument at all: ValueError.
"""
from __future__ import annotations

import locale
import unicodedata

# sh_backslash_quote's table (bstab), the printable ASCII it escapes everywhere.
_BACKSLASHED = frozenset(b" !\"$&'()*,;<>?[\\]^`{|}")

# ansic_quote's named escapes.
_ANSIC_NAMED = {0x1B: "E", 0x07: "a", 0x0B: "v", 0x08: "b", 0x0C: "f", 0x0A: "n", 0x0D: "r",
                0x09: "t", 0x5C: "\\", 0x27: "'"}

# Unicode 15.1's additions, for a unicodedata older than the C library.
_UNICODE_15_1 = ((0x2FFC, 0x2FFF), (0x31EF, 0x31EF), (0x2EBF0, 0x2EE5D))
_UNIDATA = tuple(int(p) for p in unicodedata.unidata_version.split("."))


def _printable(cp: int) -> bool:
    """glibc's iswprint in a UTF-8 locale, for a decoded code point >= 0x80."""
    if cp in (0x2028, 0x2029):
        return False
    cat = unicodedata.category(chr(cp))
    if cat == "Cn":
        return _UNIDATA < (15, 1) and any(lo <= cp <= hi for lo, hi in _UNICODE_15_1)
    return cat != "Cc"


def _decode(b: bytes, i: int) -> int:
    """The length of the valid UTF-8 character at b[i] (a byte >= 0x80), or 0
    when it is not one: mbrtowc's rules, so overlong forms, surrogates and
    code points past U+10FFFF are invalid."""
    lead = b[i]
    if 0xC2 <= lead <= 0xDF:
        n, lo, hi = 2, 0x80, 0xBF
    elif 0xE0 <= lead <= 0xEF:
        n = 3
        lo, hi = {0xE0: (0xA0, 0xBF), 0xED: (0x80, 0x9F)}.get(lead, (0x80, 0xBF))
    elif 0xF0 <= lead <= 0xF4:
        n = 4
        lo, hi = {0xF0: (0x90, 0xBF), 0xF4: (0x80, 0x8F)}.get(lead, (0x80, 0xBF))
    else:
        return 0
    if i + n > len(b) or not lo <= b[i + 1] <= hi:
        return 0
    if any(not 0x80 <= c <= 0xBF for c in b[i + 2:i + n]):
        return 0
    return n


def _units(b: bytes, utf8: bool) -> list[tuple[int, int, bool]]:
    """@b as (offset, length, printable): ASCII bytes, valid UTF-8 characters
    (under @utf8), and single invalid bytes. A byte that starts no printable
    character is a unit of its own, as ansic_quote steps over it."""
    out: list[tuple[int, int, bool]] = []
    i = 0
    while i < len(b):
        c = b[i]
        if c < 0x80:
            out.append((i, 1, 0x20 <= c <= 0x7E))
            i += 1
            continue
        n = _decode(b, i) if utf8 else 0
        if n and _printable(ord(b[i:i + n].decode("utf-8"))):
            out.append((i, n, True))
            i += n
        else:
            out.append((i, 1, False))
            i += 1
    return out


def _locale_is_utf8() -> bool:
    """This process's LC_CTYPE codeset is UTF-8: Python's startup setlocale
    resolved LC_ALL, LC_CTYPE and LANG as a bash started from here would
    (and a coerced C locale exports its C.UTF-8 to that bash too)."""
    return locale.nl_langinfo(locale.CODESET) == "UTF-8"


def bash_q(s: str, *, utf8: bool | None = None) -> str:
    """@s quoted as bash's builtin `printf %q` quotes it (the module's rules),
    under a UTF-8 LC_CTYPE when @utf8 is true, C when false, and this
    process's own LC_CTYPE when None.

    Raises ValueError for a string no bash argument can hold: a NUL, or a
    lone surrogate outside surrogateescape's U+DC80-U+DCFF.
    """
    if "\0" in s:
        raise ValueError(f"bash_q: a NUL cannot be a bash argument: {s!r}")
    try:
        b = s.encode("utf-8", "surrogateescape")
    except UnicodeEncodeError as e:
        raise ValueError(f"bash_q: {s!r} is not bytes bash could hold ({e.reason})") from None
    if not b:
        return "''"
    units = _units(b, _locale_is_utf8() if utf8 is None else utf8)
    out: list[str] = []
    if not all(p for _, _, p in units):
        out.append("$'")
        for i, n, p in units:
            c = b[i]
            if n == 1 and c in _ANSIC_NAMED:
                out.append("\\" + _ANSIC_NAMED[c])
            elif p:
                out.append(b[i:i + n].decode("utf-8"))
            else:
                out.append(f"\\{c:03o}")
        out.append("'")
        return "".join(out)
    for i, n, _ in units:
        c = b[i]
        if n == 1 and (c in _BACKSLASHED
                       or (c == 0x23 and i == 0)
                       or (c == 0x7E and (i == 0 or b[i - 1] in b":="))):
            out.append("\\")
        out.append(b[i:i + n].decode("utf-8"))
    return "".join(out)
