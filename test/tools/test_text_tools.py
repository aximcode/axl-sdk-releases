"""The text tools on the Shell's own plumbing: cut, tr and sed match GNU for the
common option set, fed `echo X | tool` -- a pipe the Shell delivers as UCS-2,
so each must decode it (a raw read stopped at the first NUL byte); grep and
hexdump read that stdin too; clip and paste share one clipboard across
separate invocations. Ported from test-cut-tr-qemu.sh, test-sed.sh,
test-shell-pipe.sh and test-clip-paste.sh.

Every cut/tr expectation was captured from the host's GNU cut/tr: the rows pin
GNU parity, not whatever the tool happens to print. The Shell's `echo` ends its
line "\r\n", so the \r is input: cut and tr keep it wherever GNU would (it is
part of the last field), while sed takes "\r\n" as the line's end. A kept \r
right before the line's \n is one CRLF once axl_stdout writes it to a pipe or
`>` file (a \r then a \n are one line end there, wherever the tool's writes
fall), so those rows read as
"...\n". The *_keeps_cr rows pin the \r with nothing after it to fold
into: cut on a field holding one mid-line, tr deleting the \n.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from axltest import Case, Guest, case_params, run_tool_case
from axltest import tool_case as tc

pytestmark = [pytest.mark.guest("plain"),
              pytest.mark.arch("x64", "aa64"), pytest.mark.builds("tools")]

FILES = {"nums.txt": "1\n2\n3\n4\n", "pairs.txt": "a\nb\nc\nd\n",
         "f1.txt": "a\nb\n", "f2.txt": "c\nd\n", "nulrecs.bin": "a\0b\0c",
         "crmid.txt": "a\r:b:c\n"}


def out(name: str, cmd: str, stdout: str, rc: int = 0) -> Case:
    """A row that prints @stdout and nothing on stderr."""
    return tc(name, cmd, rc, stdout=stdout, stderr="")


CASES = [
    # cut: fields, open and reordered ranges, chars, bytes, complement, -s
    out("cut_f24", "echo a:b:c:d | cut.efi -d: -f2,4", "b:d\n"),
    out("cut_fopen", "echo a:b:c:d | cut.efi -d: -f2-", "b:c:d\n"),
    out("cut_reorder", "echo a:b:c:d | cut.efi -d: -f3,1", "a:c\n"),
    out("cut_char", "echo hello | cut.efi -c2-4", "ell\n"),
    out("cut_byte", "echo hello | cut.efi -b1,3,5", "hlo\n"),
    out("cut_comp", "echo a:b:c | cut.efi -d: -f2 --complement", "a:c\n"),
    out("cut_charcomp", "echo hello | cut.efi -c2-4 --complement", "ho\n"),
    out("cut_od", "echo a:b:c | cut.efi -d: -f1,3 --output-delimiter=-", "a-c\n"),
    out("cut_nodelim", "echo nodelim | cut.efi -d: -f2", "nodelim\n"),
    out("cut_suppress", "echo nodelim | cut.efi -d: -f2 -s", ""),
    # tr: ranges, delete, squeeze, classes, complement, octal escapes
    out("cut_keeps_cr", "cut.efi -d: -f1,3 crmid.txt", "a\r:c\n"),
    # The LAST field's \r, with tr deleting the \n after it. Two images, so
    # cut's leak verdict reaches the console: that is not pinned (stdout is,
    # whole, so a stage that did not run still fails the row).
    replace(tc("cut_keeps_last_cr", r"echo a:b | cut.efi -d: -f2 | tr.efi -d \012",
               stdout="b\r", stderr="", requires=("tr_keeps_cr",)), console=None),
    out("tr_keeps_cr", r"echo hello | tr.efi -d \012", "hello\r"),
    out("tr_up", "echo hello | tr.efi a-z A-Z", "HELLO\n"),
    out("tr_del", "echo hello | tr.efi -d l", "heo\n"),
    out("tr_sq", "echo aabbcc | tr.efi -s a-c", "abc\n"),
    out("tr_sqab", "echo aaabbb | tr.efi -s ab", "ab\n"),
    out("tr_space", 'echo hello world | tr.efi " " "_"', "hello_world\n"),
    out("tr_class", "echo hello | tr.efi [:lower:] [:upper:]", "HELLO\n"),
    out("tr_xlt", "echo abcdef | tr.efi abc xyz", "xyzdef\n"),
    out("tr_range", "echo abcdef | tr.efi b-d X", "aXXXef\n"),
    out("tr_ds", "echo aabbcc | tr.efi -ds a b", "bcc\n"),
    out("tr_cmulti", r"echo bcd | tr.efi -c \000-\141 xy", "xyy\n"),
    out("tr_octal", r"echo hi | tr.efi i \055", "h-\n"),
    # sed: zero-width $ (a heap-underflow regression), BRE/ERE groups, y, nth,
    # I, addresses and ranges, N, hold space, -s, a, the 0-address error, -z
    out("sed_dollar", 'echo a | sed.efi "s/$/X/"', "aX\n"),
    out("sed_subg", 'echo hello | sed.efi "s/l/L/g"', "heLLo\n"),
    out("sed_brehead", r'echo Tag: HELLO | sed.efi "s/.*:\x20//"', "HELLO\n"),
    out("sed_bregrp", r'echo foobar | sed.efi "s/\(o\+\)/[\1]/"', "f[oo]bar\n"),
    out("sed_eregrp", r'echo foobar | sed.efi -E "s/(o+)/[\1]/"', "f[oo]bar\n"),
    out("sed_y", 'echo abcabc | sed.efi "y/abc/xyz/"', "xyzxyz\n"),
    out("sed_nth", 'echo abcabc | sed.efi "s/a/X/2"', "abcXbc\n"),
    out("sed_icase", 'echo HELLO | sed.efi "s/hello/Q/I"', "Q\n"),
    out("sed_print2", 'sed.efi -n "2p" nums.txt', "2\n"),
    out("sed_range", 'sed.efi -n "2,3p" nums.txt', "2\n3\n"),
    out("sed_njoin", r'sed.efi "N;s/\n/-/" pairs.txt', "a-b\nc-d\n"),
    out("sed_hold", 'sed.efi -n "1h;2{G;p}" pairs.txt', "b\na\n"),
    out("sed_sep", 'sed.efi -s -n "$p" f1.txt f2.txt', "b\nd\n"),
    out("sed_append", 'echo x | sed.efi "a APP_SENTINEL"', "x\nAPP_SENTINEL\n"),
    tc("sed_zero_addr", 'echo x | sed.efi "0d"', 2, stdout="", stderr="sed: invalid use of line address 0\n"),
    out("sed_z_input", "sed.efi -zn l nulrecs.bin", "a$\nb$\nc$\n"),
    # grep and hexdump read the Shell's UCS-2 pipe
    out("hexdump_stdin", "echo hello | hexdump.efi",
        "00000000: fffe 6800 6500 6c00 6c00 6f00 0d00 0a00  ..h.e.l.l.o.....\n"),
    out("grep_stdin", "echo line-with-needle | grep.efi needle", "line-with-needle\n"),
    out("grep_stdin_nomatch", "echo nomatch | grep.efi needle", "", rc=1),
    tc("grep_stdin_multiline", "ver | grep.efi UEFI", stderr="", lines=("UEFI Interactive Shell v2.2",)),
    # clip and paste: the clipboard outlives the app that set it
    out("clip_set", "echo axl-cross-app-clip | clip.efi", ""),
    # clip and paste are binary-clean: paste returns the pipe's UCS-2 bytes,
    # BOM and all, which the capture decodes as the Shell's own text
    tc("paste", "paste.efi", stdout="\ufeffaxl-cross-app-clip\n", stderr="", requires=("clip_set",)),
    out("clip_set_mime", "echo tagged | clip.efi -m application/x-axl-test", ""),
    tc("paste_mime", "paste.efi --mime", stdout="application/x-axl-test\n", stderr="", requires=("clip_set_mime",)),
    tc("clip_clear", "clip.efi --clear", stdout="", stderr="", requires=("clip_set",)),
    tc("paste_cleared", "paste.efi", stdout="", stderr="", requires=("clip_clear",)),
]


@case_params(CASES)
def test_text_tool(guest: Guest, axl_build: Path, case: Case) -> None:
    run_tool_case(guest, axl_build, case, CASES, FILES)
