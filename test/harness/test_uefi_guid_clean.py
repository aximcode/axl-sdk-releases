"""scripts/generate-uefi-headers.py's clean_guid_value: the spec's GUID
initializers as printed, repaired into the nested EFI_GUID form (host-only).

The spec HTML transcribes some GUIDs with their braces wrong. Each repair is
pinned to the exact value it must produce, and a value that cannot be a GUID
must still be refused (None), never "repaired" into a wrong one.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest


GENERATOR = Path(__file__).resolve().parents[2] / "scripts" / "generate-uefi-headers.py"


def _generator() -> ModuleType:
    spec = importlib.util.spec_from_file_location("generate_uefi_headers", GENERATOR)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GEN = _generator()


def test_the_nested_form_is_kept() -> None:
    val = "{0x42881c98, 0xa4f3, 0x44b0, {0xa3, 0x9d, 0xdf, 0xa1, 0x86, 0x67, 0xd8, 0xcd}}"
    assert GEN.clean_guid_value(val) == val


def test_a_flat_eleven_part_guid_gets_its_inner_braces() -> None:
    # UEFI 2.11 37.7.1 prints EFI_MEMORY_ATTRIBUTE_PROTOCOL_GUID this way.
    flat = ("{ 0xf4560cf6 , 0x40ec , 0x4b4a , 0xa1 , 0x92 , 0xbf , 0x1d , 0x57 , "
            "0xd0 , 0xb1 , 0x89 }")
    assert GEN.clean_guid_value(flat) == (
        "{0xf4560cf6, 0x40ec, 0x4b4a, {0xa1, 0x92, 0xbf, 0x1d, 0x57, 0xd0, 0xb1, 0x89}}")


@pytest.mark.parametrize("val", [
    "{ 0xf4560cf6 , 0x40ec , 0x4b4a , 0xa1 , 0x92 , 0xbf , 0x1d , 0x57 , 0xd0 , 0xb1 }",
    "{ 0xf4560cf6 , 0x40ec , 0x4b4a , 0xa1 , 0x92 , 0xbf , 0x1d , 0x57 , 0xd0 , 0xb1 , 0x89 , 0x00 }",
    "{ 0xf4560cf6 , 0x40ec , 0x4b4a , 0xa1 , 0x92 , 0xbf , 0x1d , 0x57 , 0xd0 , 0xb1 , zz }",
], ids=["ten-parts", "twelve-parts", "not-hex"])
def test_a_flat_value_that_is_not_eleven_hex_parts_is_refused(val: str) -> None:
    assert GEN.clean_guid_value(val) is None


def test_extract_finds_a_flat_guid_in_its_block() -> None:
    block = ("#define EFI_MEMORY_ATTRIBUTE_PROTOCOL_GUID \\\n"
             "  { 0xf4560cf6 , 0x40ec , 0x4b4a , 0xa1 , 0x92 , 0xbf , 0x1d , 0x57 ,\n"
             "    0xd0 , 0xb1 , 0x89 }\n")
    assert GEN.extract_guids([block]) == [(
        "EFI_MEMORY_ATTRIBUTE_PROTOCOL_GUID",
        "{0xf4560cf6, 0x40ec, 0x4b4a, {0xa1, 0x92, 0xbf, 0x1d, 0x57, 0xd0, 0xb1, 0x89}}")]


def test_extract_keeps_the_nested_form_and_its_neighbours_apart() -> None:
    # A flat GUID followed by a nested one: neither swallows the other.
    block = ("#define A_PROTOCOL_GUID \\\n"
             "  { 0x1 , 0x2 , 0x3 , 0x4 , 0x5 , 0x6 , 0x7 , 0x8 , 0x9 , 0xa , 0xb }\n"
             "#define B_PROTOCOL_GUID \\\n"
             "  {0x42881c98, 0xa4f3, 0x44b0, {0xa3, 0x9d, 0xdf, 0xa1, 0x86, 0x67, 0xd8, 0xcd}}\n")
    assert GEN.extract_guids([block]) == [
        ("A_PROTOCOL_GUID", "{0x1, 0x2, 0x3, {0x4, 0x5, 0x6, 0x7, 0x8, 0x9, 0xa, 0xb}}"),
        ("B_PROTOCOL_GUID",
         "{0x42881c98, 0xa4f3, 0x44b0, {0xa3, 0x9d, 0xdf, 0xa1, 0x86, 0x67, 0xd8, 0xcd}}"),
    ]


def test_a_flat_guid_closed_with_a_paren_is_rebuilt() -> None:
    # PI: EFI_PCI_PLATFORM_PROTOCOL_GUID closes its flat initializer with `)`.
    assert GEN.clean_guid_value(
        "{ 0x7d75280, 0x27d4, 0x4d69, 0x90, 0xd0, 0x56, 0x43, 0xe2, 0x38, 0xb3, 0x41)"
    ) == "{0x7d75280, 0x27d4, 0x4d69, {0x90, 0xd0, 0x56, 0x43, 0xe2, 0x38, 0xb3, 0x41}}"


def test_extract_takes_a_nested_guid_with_a_backslash_before_its_last_brace() -> None:
    block = ("#define EFI_PARTITION_INFO_PROTOCOL_GUID \\\n"
             "  { 0x8cf2f62c, 0xbc9b, 0x4821, { 0x80, 0x8d, 0xec, 0x9e, 0xc4, 0x21, \\\n"
             "    0xa1, 0xa0 } \\\n"
             "  }\n")
    # A nested value keeps the spec's spacing (as the nested-form case pins).
    assert [(n, "".join(v.split())) for n, v in GEN.extract_guids([block])] == [(
        "EFI_PARTITION_INFO_PROTOCOL_GUID",
        "{0x8cf2f62c,0xbc9b,0x4821,{0x80,0x8d,0xec,0x9e,0xc4,0x21,0xa1,0xa0}}")]


@pytest.mark.parametrize("val", [
    "{0x123456789, 0x1, 0x2, {0x1, 0x2, 0x3, 0x4, 0x5, 0x6, 0x7, 0x8}}",
    "{0x1, 0x12345, 0x2, {0x1, 0x2, 0x3, 0x4, 0x5, 0x6, 0x7, 0x8}}",
    "{0x1, 0x2, 0x3, {0x1, 0x2, 0x3, 0x4, 0x5, 0x6, 0x7, 0x100}}",
    "{ 0x1 , 0x2 , 0x3 , 0x4 , 0x5 , 0x6 , 0x7 , 0x8 , 0x9 , 0xa , 0xabc }",
], ids=["data1-wide", "data2-wide", "byte-wide", "flat-byte-wide"])
def test_a_field_wider_than_its_type_is_refused(val: str) -> None:
    assert GEN.clean_guid_value(val) is None
