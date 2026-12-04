"""The standard containers under UEFI, end to end, with NO flag (there is no
hosted mode any more: `axl-c++ --hosted` is rejected, naming its removal).
The toolchain's libstdc++.a -- not AXL -- defines the hooks the container
headers call, and `ld -y` proves the link took the rehash pair and
__throw_length_error FROM it (both rehash members or neither: they share
_M_next_resize); `ld -t` shows libstdc++.a opened and the retired
libaxl-cxx.a gone; the containers image has no ungated AVX (the distro
hashtable code once carried 49 VEX instructions). Booted: the containers,
RTTI, the axl::result example, global constructors in order, unique_handle,
and the __throw_* stubs halting with a diagnosable message. Ported from
test-cxx-hosted-qemu.sh. Its check that a DEFAULT link names libstdc++.a is
cxxrt/test_cxx_iostreams.py's; its nm -C check (that the mangled names still
demangle) is gone, because a missing name now fails the hook check outright.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from axltest import Case, Guest, case_params, run_case
from axltest.cases import image_case
from axltest.images import ar_defined_symbols
from axltest.sdk import Build, Sdk

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.sdk]

SRC = "test/integration/cxx-hosted-selftest.cpp"
THROW_SRC = "test/integration/cxx-hosted-throw.cpp"
BADALLOC_SRC = "test/integration/cxx-hosted-badalloc.cpp"
NEWFORMS_SRC = "test/integration/cxx-new-forms.cpp"
ERRORS_SRC = "sdk/examples/cxx-errors.cpp"
CTOR_SRC = "test/integration/cxx-ctor-selftest.cpp"
RTTI_SRC = "test/integration/cxx-rtti-selftest.cpp"
HANDLE_SRC = "test/integration/cxx-handle-selftest.cpp"
THROW_SYMS = ["_ZSt17__throw_bad_allocv", "_ZSt28__throw_bad_array_new_lengthv",
              "_ZSt20__throw_length_errorPKc", "_ZSt19__throw_logic_errorPKc", "_ZSt24__throw_out_of_range_fmtPKcz"]
REHASH_SYMS = ["_ZNKSt8__detail20_Prime_rehash_policy11_M_next_bktEm",
               "_ZNKSt8__detail20_Prime_rehash_policy14_M_need_rehashEmmm"]
TREE_SYMS = ["_ZSt18_Rb_tree_incrementPSt18_Rb_tree_node_base", "_ZSt18_Rb_tree_decrementPSt18_Rb_tree_node_base",
             "_ZSt29_Rb_tree_insert_and_rebalancebPSt18_Rb_tree_node_baseS0_RS_",
             "_ZSt28_Rb_tree_rebalance_for_erasePSt18_Rb_tree_node_baseRS_", "_ZSt11_Hash_bytesPKvmm",
             "_ZNSt8__detail15_List_node_base7_M_hookEPS0_", "_ZNSt8__detail15_List_node_base9_M_unhookEv",
             "_ZNSt8__detail15_List_node_base11_M_transferEPS0_S1_",
             "_ZNSt8__detail15_List_node_base10_M_reverseEv", "_ZNSt8__detail15_List_node_base4swapERS0_S1_",
             "_ZNSt19_Sp_make_shared_tag5_S_eqERKSt9type_info"]
TRACED = ["_ZSt20__throw_length_errorPKc", *REHASH_SYMS]


@pytest.fixture(scope="module")
def builds(axl_sdk: Sdk, axl_tree: Path) -> dict[str, Build]:
    trace = [f"-Wl,-y,{s}" for s in TRACED]
    rel = {"hosted": (SRC, (*trace,)), "tracelink": (SRC, ("-Wl,-t",)), "newforms": (NEWFORMS_SRC, ()),
           "rtti": (RTTI_SRC, ("-frtti", "--verbose")), "errors": (ERRORS_SRC, ()), "ctor": (CTOR_SRC, ()),
           "handle": (HANDLE_SRC, ()), "throw": (THROW_SRC, ()), "badalloc": (BADALLOC_SRC, ())}
    out = {n: axl_sdk.compile(axl_tree / src, n, "--release", *flags, cxx=True) for n, (src, flags) in rel.items()}
    for n, b in out.items():
        assert b.rc == 0, f"{n}: {b.log[-2000:]}"
    return out


def test_hosted_is_rejected_naming_its_removal(axl_sdk: Sdk, axl_tree: Path) -> None:
    b = axl_sdk.compile(axl_tree / SRC, "hosted-rejected", "--hosted", "-c", cxx=True)
    assert (b.rc != 0, "was removed" in b.log, b.efi.exists()) == (True, True, False), b.log[-1000:]


def toolchain_libstdcxx(axl_tree: Path, arch: str) -> Path:
    """The libstdc++.a axl-cc links: its g++ as axl-toolchains.conf resolves it."""
    var = "AXL_AA64_GXX" if arch == "aa64" else "AXL_X64_GXX"
    gxx = subprocess.run(["bash", "-c", f'source scripts/axl-toolchains.conf; echo "${{{var}:-${var}_DEFAULT}}"'],
                         cwd=axl_tree, capture_output=True, text=True, check=True).stdout.strip()
    return Path(subprocess.run([gxx, "-print-file-name=libstdc++.a"], capture_output=True, text=True,
                               check=True).stdout.strip())


def test_libstdcxx_defines_the_hooks_and_the_link_takes_them_from_it(
        builds: dict[str, Build], axl_sdk: Sdk, axl_tree: Path) -> None:
    lib = toolchain_libstdcxx(axl_tree, axl_sdk.arch)
    assert set(THROW_SYMS + REHASH_SYMS + TREE_SYMS) - ar_defined_symbols(lib) == set()
    # ld prints "<archive>(<member>): definition of <sym>" for the member that supplied it
    from_where = {s: [ln for ln in builds["hosted"].log.splitlines() if ln.endswith(f": definition of {s}")]
                  for s in TRACED}
    taken = {s: bool(lns) and all("libstdc++.a" in ln for ln in lns) for s, lns in from_where.items()}
    assert taken == dict.fromkeys(TRACED, True), from_where


def test_the_link_opens_libstdcxx_and_not_the_retired_archive(builds: dict[str, Build], axl_tree: Path) -> None:
    t = builds["tracelink"].log
    assert ("libstdc++.a" in t, "libaxl-cxx.a" in t, "libaxl.a" in t) == (True, False, True)
    assert "libstdc++.a" in builds["rtti"].log and "libaxl.a" in builds["rtti"].log   # -frtti is not special
    avx = subprocess.run([sys.executable, str(axl_tree / "scripts" / "check-no-avx.py"), str(builds["hosted"].so)],
                         capture_output=True, text=True, check=False)
    assert avx.returncode == 0, avx.stdout + avx.stderr


# Each image's whole output (--release: no teardown verdict). shape/bh read the
# real node graph, so a rebalancing bug that leaves order/find right still
# fails; a list is a RING, walked both ways.
OUT = {
    "hosted": ["cxx: vec 1 3 5 9", "cxx: str axl-sdk len=7", "cxx: map 3 apple=1 fig=2 pear=3",
               "cxx: umap 200 sq13=169 sq199=39601", "cxx: umap grow bkt>=200 ok lf<=mlf ok",
               "cxx: umap reserve bkt>=500 ok", "cxx: umap mlf 400 intact", "cxx: umap mlf bkt>=800 ok lf<=mlf ok",
               "cxx: umap churn 400 u[7]=8", "cxx: arena vec 1000 av[999]=1998", "cxx: arena drew ok regrew no",
               "cxx: arena align32 ok", "cxx: arena map 50 am[17]=51", "cxx: arena swap 22 11 alloc followed",
               "cxx: arena guard toobig ok overflow ok", "cxx: arena guard sound ok", "cxx: arena zero ok",
               "cxx: arena reset ok", "cxx: new overaligned ok", "cxx: nothrow null", "cxx: ceil 2 3 -2 1",
               "cxx: rb steps ok size ok shape ok order ok rev ok find ok bh ok", "cxx: rb multi ok set ok",
               "cxx: list steps ok size ok ring ok order ok sort ok rev ok splice ok selfsplice ok swap ok "
               "both ok merge ok", "cxx: shared ok", "cxx: done"],
    "rtti": ["rtti: name=7Derived cast=42 neg=1"],
    "errors": ["cxx-errors: parsing", '  "443"      ok    port=443', '  ""         error status=-4 fallback=8080',
               '  "70000"    error status=-4 fallback=8080', '  "8o8"      error status=-4 fallback=8080',
               "cxx-errors: pair ok=1 packed=0x005001bb", "cxx-errors: pair ok=0 status=-4",
               "cxx-errors: arena block=1 remaining=3840", "cxx-errors: arena released by scope exit",
               "cxx-errors: done"],
    "ctor": ["ctor: First ran", "ctor: Second ran", "ctor: magic=0x1BCD order=1,2 count=2", "ctor: done"],
    "handle": ["handle: scope alive=1", "handle: scope freed=1", "handle: move alive=1", "handle: move src-empty=1",
               "handle: move freed=1", "handle: member alive=1", "handle: member usable=1",
               "handle: member freed=1", "handle: release disarmed=1", "handle: release freed=1",
               "handle: empty null=1", "handle: done"],
}
# The __throw_* stubs HALT (status 1), naming the type and what() -- never
# falling through into code the optimizer proved unreachable.
HALT = {
    "throw": ["cxx-throw: about to call vector::at(99) on a 3-element vector",
              "terminate: uncaught exception of type St12out_of_range",
              "  what(): vector::_M_range_check: __n (which is 99) >= this->size() (which is 3)"],
    "badalloc": ["cxx-badalloc: max_size=2305843009213693951 request=35184372088832",
                 "cxx-badalloc: about to allocate more than any heap can serve",
                 "terminate: uncaught exception of type St9bad_alloc", "  what(): std::bad_alloc"],
}
CASES = [*(image_case(n, f"{n}.efi", stdout="".join(f"{ln}\n" for ln in out), stderr="", verdict=None)
           for n, out in OUT.items()),
         *(image_case(n, f"{n}.efi", 1, stdout="".join(f"{ln}\n" for ln in out), stderr="", verdict=None)
           for n, out in HALT.items())]


@pytest.mark.guest("plain")
@case_params(CASES)
def test_cxx_hosted_run(guest: Guest, builds: dict[str, Build], case: Case) -> None:
    guest.stage(builds[case.name].efi)
    run_case(guest, case, CASES)
