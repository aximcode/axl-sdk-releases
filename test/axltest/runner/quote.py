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
  so, and this module asks the C library itself (iswprint_l, through ctypes,
  under the same locale bash would use), never Python's unicodedata: the two
  carry their own Unicode versions and move independently (Python 3.12 has
  15.0 against glibc 2.39's 15.1, 627 code points apart; Python 3.14 has 16.0
  against glibc 2.43's 17.0, 4803 apart). A model of glibc's rule in Python
  is right only until either side updates. test_runner_quote.py sweeps every
  code point against bash, so a quoter that stopped asking the C library
  fails there, not in a golden.
Only C and UTF-8 are modelled; any other codeset (Latin-1, EUC-JP) is
treated as C.

Strings carry raw bytes as os.fsdecode does (surrogateescape, U+DC80-U+DCFF),
so a path that is not valid UTF-8 quotes as bash quotes its bytes. A NUL or
any other lone surrogate cannot be an argument at all: ValueError.
"""
from __future__ import annotations

import ctypes
import functools
import locale
from collections.abc import Callable

# sh_backslash_quote's table (bstab), the printable ASCII it escapes everywhere.
_BACKSLASHED = frozenset(b" !\"$&'()*,;<>?[\\]^`{|}")

# ansic_quote's named escapes.
_ANSIC_NAMED = {0x1B: "E", 0x07: "a", 0x0B: "v", 0x08: "b", 0x0C: "f", 0x0A: "n", 0x0D: "r",
                0x09: "t", 0x5C: "\\", 0x27: "'"}

# The locale bash_q(utf8=True) asks: glibc's own UTF-8 locale (upstream since
# 2.35), the one the sweep in test_runner_quote.py runs bash under.
_UTF8_LOCALE = "C.UTF-8"


@functools.cache
def _iswprint(name: str) -> Callable[[int], bool]:
    """The C library's iswprint under the LC_CTYPE of locale @name, over a
    locale_t made once and kept for the process: iswprint_l is thread-safe,
    and this process's own setlocale is never touched.

    Raises OSError when the C library has no such locale or no iswprint_l.
    """
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        newlocale = libc.newlocale
        iswprint_l = libc.iswprint_l
    except (OSError, AttributeError) as e:
        raise OSError(f"bash_q: the C library has no newlocale/iswprint_l ({e})") from None
    newlocale.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p]
    newlocale.restype = ctypes.c_void_p
    iswprint_l.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    iswprint_l.restype = ctypes.c_int
    # glibc and musl both define LC_<cat>_MASK as 1 << LC_<cat>.
    loc = newlocale(1 << locale.LC_CTYPE, name.encode(), None)
    if not loc:
        raise OSError(ctypes.get_errno(), f"bash_q: the C library cannot load the {name!r} locale")

    def printable(cp: int) -> bool:
        return iswprint_l(cp, loc) != 0
    return printable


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


def _units(b: bytes, ctype: str | None) -> list[tuple[int, int, bool]]:
    """@b as (offset, length, printable): ASCII bytes, valid UTF-8 characters
    (when @ctype names a UTF-8 locale, printable as its iswprint says; None is
    C), and single invalid bytes. A byte that starts no printable
    character is a unit of its own, as ansic_quote steps over it."""
    out: list[tuple[int, int, bool]] = []
    i = 0
    while i < len(b):
        c = b[i]
        if c < 0x80:
            out.append((i, 1, 0x20 <= c <= 0x7E))
            i += 1
            continue
        n = _decode(b, i) if ctype is not None else 0
        if n and _iswprint(ctype)(ord(b[i:i + n].decode("utf-8"))):
            out.append((i, n, True))
            i += n
        else:
            out.append((i, 1, False))
            i += 1
    return out


def _own_utf8_ctype() -> str | None:
    """This process's LC_CTYPE locale name when its codeset is UTF-8, else
    None: Python's startup setlocale resolved LC_ALL, LC_CTYPE and LANG as a
    bash started from here would (and a coerced C locale exports its C.UTF-8
    to that bash too)."""
    if locale.nl_langinfo(locale.CODESET) != "UTF-8":
        return None
    return locale.setlocale(locale.LC_CTYPE)


def bash_q(s: str, *, utf8: bool | None = None) -> str:
    """@s quoted as bash's builtin `printf %q` quotes it (the module's rules),
    under C.UTF-8 when @utf8 is true, C when false, and this process's own
    LC_CTYPE when None. Printability of a non-ASCII character is this host's
    C library's, as it is for the bash on this host.

    Raises ValueError for a string no bash argument can hold: a NUL, or a
    lone surrogate outside surrogateescape's U+DC80-U+DCFF; OSError when a
    UTF-8 character needs the C library's iswprint and the C library cannot
    answer (no such locale, no iswprint_l) -- never a guess.
    """
    if "\0" in s:
        raise ValueError(f"bash_q: a NUL cannot be a bash argument: {s!r}")
    try:
        b = s.encode("utf-8", "surrogateescape")
    except UnicodeEncodeError as e:
        raise ValueError(f"bash_q: {s!r} is not bytes bash could hold ({e.reason})") from None
    if not b:
        return "''"
    if utf8 is None:
        ctype = _own_utf8_ctype()
    else:
        ctype = _UTF8_LOCALE if utf8 else None
    units = _units(b, ctype)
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
