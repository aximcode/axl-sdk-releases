"""newlib's C library through the staged SDK: allocation reaches newlib's
dlmalloc (strdup, malloc, realloc) beside axl_malloc, and AXL_LIBC_HEAP_MAX
caps that heap; stdio (printf, fopen/fwrite/fread, rename, remove) works from
C++ and from plain C, over a raw file-descriptor layer. Ported from
test-libc-alloc-qemu.sh and test-libc-stdio-qemu.sh.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from axltest import Case, Guest, case_params, run_case
from axltest.cases import image_case
from axltest.images import elf_defined_symbols
from axltest.sdk import Build, Sdk

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.sdk]

ALLOC = "test/integration/libc-alloc-selftest.cpp"
STDIO = "test/integration/libc-stdio-selftest.cpp"
C_STDIO = "test/integration/libc-c-selftest.c"
FD = "test/integration/libc-fd-selftest.c"
DLMALLOC = {"__malloc_av_", "__malloc_trim_threshold", "__malloc_sbrk_base", "__malloc_top_pad"}
# A heap-filling probe: how many MiB it reached under the cap.
CAP = """#include <stdlib.h>
#include <string.h>
#include <axl.h>
int main(void) {
    static void *keep[512];
    size_t n = 0;
    for (; n < 512; n++) {
        keep[n] = malloc(1u << 20);
        if (keep[n] == NULL) break;
        memset(keep[n], 0xA5, 1u << 20);
    }
    axl_printf("cap: grew to %lu MiB\\r\\n", (unsigned long) n);
    for (size_t i = 0; i < n; i++) free(keep[i]);
    return 0;
}
"""


@pytest.fixture(scope="module")
def builds(axl_sdk: Sdk, axl_tree: Path, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Build]:
    cap = tmp_path_factory.mktemp("cap") / "cap.c"
    cap.write_text(CAP)
    return {"alloc": axl_sdk.compile(axl_tree / ALLOC, "alloc", "--release", "-fexceptions", cxx=True),
            "stdio": axl_sdk.compile(axl_tree / STDIO, "stdio", "--release", "-fexceptions", cxx=True),
            "cstdio": axl_sdk.compile(axl_tree / C_STDIO, "cstdio", "--release"),
            "fd": axl_sdk.compile(axl_tree / FD, "fd", "--release"),
            "cap": axl_sdk.compile(cap, "cap", "--release")}


@pytest.mark.parametrize(("name", "linked"), [
    ("alloc", {"_malloc_r", *DLMALLOC}),                  # newlib's dlmalloc, not a stand-in
    ("stdio", {"_vfprintf_r", "__smakebuf_r", *DLMALLOC}),  # newlib stdio, and its allocator
])
def test_newlib_is_linked(builds: dict[str, Build], name: str, linked: set[str]) -> None:
    b = builds[name]
    assert b.rc == 0, b.log[-2000:]
    assert linked - elf_defined_symbols(b.so) == set()


# The lines the bash test named and each self-test's footer, whose count fails
# a dropped check. --release images print no teardown verdict.
LINES = {
    "alloc": ("  PASS: strdup() returns memory (reaches _malloc_r)", "  PASS: strdup() copied the bytes",
              "  PASS: the heap still allocates after a free()",
              "  PASS: strdup() of a 55-byte string returns memory", "  PASS: the long copy is intact",
              "  PASS: malloc(16) from newlib's allocator", "  PASS: realloc(16 -> 4096) succeeds",
              "  PASS: realloc preserved the contents across the grow",
              "  PASS: axl_malloc still allocates independently", "=== 21 passed, 0 failed ==="),
    "stdio": ("stdio: printf 42 works", "  printf_ret=23", "  PASS: printf() returns the byte count it wrote",
              "stdio: fputs works", '  PASS: fopen("w") returns a FILE*', "  PASS: fwrite() reports 11 bytes written",
              "  PASS: fclose() succeeds", '  PASS: fopen("r") reopens the file just written',
              "  PASS: fread() returns the 11 bytes", "  PASS: fread() returns the right bytes",
              "  PASS: rename(x, x) is a no-op that keeps x",
              "  PASS: rename: a missing source is -1 with errno ENOENT",
              "  PASS: rename: a file onto a directory is -1 with errno EISDIR, file kept",
              "  PASS: rename: across volumes is -1 with errno EXDEV, nothing moved",
              "  PASS: remove() of an existing file returns 0 and it is gone",
              "  PASS: remove() of a missing file returns -1", "=== 22 passed, 0 failed ==="),
    "cstdio": ("cstdio: 7 ok", "  printf_ret=13", "  PASS: printf() works from plain C",
               "  PASS: malloc() works from plain C", "  PASS: strcpy/strcmp round-trip",
               "  PASS: axl_malloc still allocates independently", "=== 4 passed, 0 failed ==="),
    "fd": ("=== fd: 29 passed, 0 failed ===",),
}
CASES = [image_case(n, f"{n}.efi", stderr="", lines=lines, absent=("FAIL:",), verdict=None)
         for n, lines in LINES.items()]


@pytest.mark.guest("plain")
@case_params(CASES)
def test_libc_run(guest: Guest, builds: dict[str, Build], case: Case) -> None:
    b = builds[case.name]
    assert b.rc == 0, b.log[-2000:]
    guest.stage(b.efi)
    run_case(guest, case, CASES)


# A range, not a number: dlmalloc's own bookkeeping lives inside the cap, and
# pinning that overhead would fail a newlib bump for no defect.
@pytest.mark.guest("plain")
def test_libc_heap_max_caps_the_heap(guest: Guest, builds: dict[str, Build]) -> None:
    assert builds["cap"].rc == 0, builds["cap"].log[-2000:]
    guest.stage(builds["cap"].efi)
    grew: dict[int, int] = {}
    for cap in (8, 40):
        assert guest.run(f"set AXL_LIBC_HEAP_MAX {cap}").status == 0
        out = guest.run("cap.efi").stdout
        assert out.startswith("cap: grew to ") and out.endswith(" MiB\n"), out
        grew[cap] = int(out.removeprefix("cap: grew to ").removesuffix(" MiB\n"))
    assert (4 <= grew[8] <= 8, 30 <= grew[40] <= 40) == (True, True), grew
