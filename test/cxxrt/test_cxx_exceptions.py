"""Real try/catch under UEFI (`axl-c++ -fexceptions`), AXL's terminate handler,
and the price a C image does NOT pay. Ported from test-cxx-exceptions-qemu.sh,
whose header gives the history; in brief:

  - booted, seven cases pass: a global constructor that throws and catches
    before main (the frame table is registered ahead of .init_array), a catch
    across three frames, every destructor on the unwind path exactly once, a
    rethrow keeping the object, catch(...), a non-matching handler declining,
    container elements destructing mid-unwind;
  - the terminate handler is AXL's and speaks, MANGLED type names and what()
    for each of its three branches -- and libstdc++'s silent one is out, so
    __cxa_demangle and newlib stdio (~112 KB) are not in the image;
  - a C image carries NO unwind sections, and the shared linker scripts keep
    none (+16.8% on a C image, measured); a C++ image WITHOUT -fexceptions
    does carry them, since libstdc++ throws whatever the caller compiled with.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from axltest import Case, Guest, case_params, run_case
from axltest.cases import image_case
from axltest.images import elf_defined_symbols, pe_sections
from axltest.sdk import Build, Sdk

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.sdk]

EH_SRC = "test/integration/cxx-exceptions-selftest.cpp"
TERM_SRC = "test/integration/cxx-terminate-selftest.cpp"
NOEH_SRC = "test/integration/cxx-ctor-selftest.cpp"
C_SRC = "sdk/examples/hello.c"
UNWIND = {".eh_fram", ".gcc_exc"}       # .eh_frame, .gcc_except_table: PE keeps 8 bytes of a name


@pytest.fixture(scope="module")
def builds(axl_sdk: Sdk, axl_tree: Path) -> dict[str, Build]:
    out = {"eh": axl_sdk.compile(axl_tree / EH_SRC, "eh", "--release", "-fexceptions", cxx=True),
           "noeh": axl_sdk.compile(axl_tree / NOEH_SRC, "noeh", "--release", cxx=True),
           "hello": axl_sdk.compile(axl_tree / C_SRC, "hello", "--release")}
    for n in (1, 2, 3):
        out[f"term{n}"] = axl_sdk.compile(axl_tree / TERM_SRC, f"term{n}", "--release", "-fexceptions",
                                          f"-DTERM_CASE={n}", cxx=True)
    for name, b in out.items():
        assert b.rc == 0, f"{name}: {b.log[-2000:]}"
    return out


def test_an_exceptions_image_keeps_its_tables_and_leaves_the_demangler_out(builds: dict[str, Build]) -> None:
    eh = builds["eh"]
    assert "not implemented and will always fail" not in eh.log          # no libnosys stubs
    assert UNWIND & set(pe_sections(eh.efi)) != set()
    syms = elf_defined_symbols(eh.so)
    assert ("__gxx_personality_v0" in syms, {"__cxa_demangle", "fputs", "fwrite"} & syms) == (True, set())


def test_a_c_image_pays_nothing_and_a_cxx_image_carries_the_tables(builds: dict[str, Build]) -> None:
    assert UNWIND & set(pe_sections(builds["hello"].efi)) == set()
    assert UNWIND & set(pe_sections(builds["noeh"].efi)) != set()


@pytest.mark.parametrize(("script", "keeps"), [
    ("elf_x86_64_efi.lds", False), ("elf_aarch64_efi.lds", False),     # the shared scripts: never
    ("elf_x86_64_efi_eh.lds", True), ("elf_aarch64_efi_eh.lds", True),  # the _eh variants: must
])
def test_only_the_eh_linker_scripts_keep_eh_frame(axl_tree: Path, script: str, keeps: bool) -> None:
    assert ("KEEP(*(.eh_frame))" in (axl_tree / "scripts" / script).read_text()) == keeps


EH = ["  PASS: a global constructor threw and caught, before main",
      "  PASS: caught by exact type across three frames", "  dtors=3",
      "  PASS: every destructor on the unwind path ran exactly once",
      "  PASS: a rethrow preserves the original exception object",
      "  PASS: catch(...) catches a non-class type", "  PASS: a non-matching handler does not intercept",
      "  vec_dtors=3", "  PASS: container elements destruct during unwind", "=== 7 passed, 0 failed ==="]
# One image per branch of the handler (each ends its image, status 1). The
# type names are MANGLED: a demangled "std::runtime_error" would mean the
# 112 KB demangler came back.
TERMINATE = {
    "term1": ["cxx-terminate: throwing a std::runtime_error with no handler",
              "terminate: uncaught exception of type St13runtime_error", "  what(): a deliberate uncaught error"],
    "term2": ["cxx-terminate: throwing a bare int with no handler", "terminate: uncaught exception of type i",
              "  no what(): not derived from std::exception"],
    "term3": ["cxx-terminate: calling std::terminate with nothing in flight",
              "terminate: called with no exception in flight"],
}
# --release images print no teardown verdict.
CASES = [image_case("eh", "eh.efi", stdout="".join(f"{ln}\n" for ln in EH), stderr="", verdict=None),
         *(image_case(n, f"{n}.efi", 1, stdout="".join(f"{ln}\n" for ln in out), stderr="", verdict=None)
           for n, out in TERMINATE.items())]


@pytest.mark.guest("plain")
@case_params(CASES)
def test_cxx_exceptions_run(guest: Guest, builds: dict[str, Build], case: Case) -> None:
    guest.stage(builds[case.name].efi)
    run_case(guest, case, CASES)
