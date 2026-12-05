"""test/integration/lib/efi-rom-image.py: the EFI driver cut from a PCI option
ROM, expanded by the in-tree UEFI/Tiano decompressor, and the iPXE verdict
test-qemu-ipxe-rom.sh and the e1000 driver fixtures stand on (host-only).

The decompressor is held to EDK2's own: the vectors under
fixtures/efi-compress/ are `TianoCompress -e [--uefi]` (edk2-tools
20260221) output of the inputs generated below, and each real ROM's expanded
driver sha256 is what `TianoCompress -d --uefi` produced from it.
"""
from __future__ import annotations

import hashlib
import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "test" / "integration" / "lib" / "efi-rom-image.py"
VECTORS = Path(__file__).resolve().parent / "fixtures" / "efi-compress"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("efi_rom_image", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rom = _load()


def _text() -> bytes:
    return b"".join(f"{i:05d} the quick brown fox jumps over the lazy dog\n".encode()
                    for i in range(600))


def _noise() -> bytes:
    # Literal-heavy halves between runs of a repeating pattern: three blocks.
    x, out = 12345, bytearray()
    for i in range(80000):
        x = (x * 1103515245 + 12345) & 0x7FFFFFFF
        out.append(b"abcdefghijklmnop"[(x >> 16) & 15] if (i // 512) % 2 == 0 else 0x20 + ((i * 7) & 15))
    return bytes(out)


INPUTS = {"text": _text, "noise": _noise, "one": lambda: b"A", "zeros": lambda: bytes(70000)}


@pytest.mark.parametrize(("vector", "version"), [
    ("text-uefi.bin", 1), ("text-tiano.bin", 2), ("noise-uefi.bin", 1), ("one-uefi.bin", 1),
    ("zeros-tiano.bin", 2)])
def test_a_vector_expands_to_the_bytes_edk2_compressed(vector: str, version: int) -> None:
    assert rom.decompress((VECTORS / vector).read_bytes(), version) == INPUTS[vector.split("-")[0]]()


def test_the_wrong_algorithm_is_refused_not_misread() -> None:
    # A UEFI stream read with Tiano's 5-bit position count desynchronises at
    # once: its first position table cannot fill the code space.
    with pytest.raises(ValueError, match=r"^a Huffman table that does not fill its code space$"):
        rom.decompress((VECTORS / "text-uefi.bin").read_bytes(), 2)


@pytest.mark.parametrize(("data", "why"), [
    (b"\x01\x00\x00", "a 3-byte stream is shorter than its 8-byte header"),
    (b"\x10\x00\x00\x00\x05\x00\x00\x00abc", "the header names 16 compressed bytes; 3 follow it"),
])
def test_a_short_stream_is_refused_by_name(data: bytes, why: str) -> None:
    with pytest.raises(ValueError) as e:
        rom.decompress(data)
    assert str(e.value) == why


def test_a_stream_cut_short_is_refused_not_padded_out() -> None:
    # Its header cut to match: only running out of bits can tell.
    data = (VECTORS / "noise-uefi.bin").read_bytes()
    cut = (4000).to_bytes(4, "little") + data[4:8] + data[8:8 + 4000]
    with pytest.raises(ValueError) as e:
        rom.decompress(cut)
    assert str(e.value).startswith("the stream ran out ")
    assert str(e.value).endswith(" bytes before its 80000-byte output was complete")


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-I", str(SCRIPT), *args], capture_output=True,
                          text=True, check=False)


def test_the_cli_decompresses_as_tianocompress_does(tmp_path: Path) -> None:
    out = tmp_path / "out"
    r = _cli("--decompress", str(VECTORS / "text-uefi.bin"), str(out))
    assert (r.returncode, r.stderr, out.read_bytes()) == (0, "", _text())
    r = _cli("--decompress", "--tiano", str(VECTORS / "text-tiano.bin"), str(out))
    assert (r.returncode, r.stderr, out.read_bytes()) == (0, "", _text())


def test_the_cli_names_what_it_cannot_read(tmp_path: Path) -> None:
    missing = tmp_path / "missing.rom"
    r = _cli("--ipxe-verdict", str(missing))
    assert (r.returncode, r.stdout) == (1, "")
    assert r.stderr.startswith(f"{missing}: [Errno 2] No such file or directory")
    r = _cli("--decompress")
    assert (r.returncode, r.stderr) == (2, rom.USAGE + "\n")


@pytest.mark.parametrize(("version", "verdict"), [
    ("1.20.1+ (g4bd0)", "stale"),                                   # QEMU 10.0.0's bundled ROMs
    ("1.20.99", "stale"),
    ("1.21.1", "fixed"),                                            # the first release with e10a40d41f
    ("1.21.1+git-20250829.969ce2c55+dfsg-3ubuntu2", "fixed"),       # Ubuntu 26.04's ipxe-qemu
    ("2.0.0+ (g1234)", "fixed"),
    ("1.0.0+ (de8a0821)", "fixed"),                                 # Alma's tarball build, known commit
    ("1.0.0+ (gde8a0821)", "fixed"),
    ("1.0.0+ (0123abcd)", "unknown"),                               # a tarball build of a commit not known
    ("1.0.0+", "unknown"),
    ("garbage", "unknown"),
])
def test_the_verdict_is_the_version_or_the_known_commit(version: str, verdict: str) -> None:
    assert rom.ipxe_verdict(version) == verdict


def test_a_stub_rom_is_judged_through_the_whole_path(tmp_path: Path) -> None:
    out = tmp_path / "stub.rom"
    for version, line in (("1.20.1+ (g4bd0)", "stale: 1.20.1+ (g4bd0)"),
                          ("1.21.1+ (g969c)", "fixed: 1.21.1+ (g969c)"),
                          ("1.0.0+ (0123abcd)", "unknown: 1.0.0+ (0123abcd)")):
        assert _cli("--stub-rom", version, str(out)).returncode == 0
        r = _cli("--ipxe-verdict", str(out))
        assert (r.returncode, r.stdout, r.stderr) == (0, line + "\n", "")


def test_a_driver_with_no_ipxe_version_is_refused(tmp_path: Path) -> None:
    out = tmp_path / "stub.rom"
    out.write_bytes(rom.stub_rom("1.21.1").replace(b"iPXE", b"iPXF"))
    r = _cli("--ipxe-verdict", str(out))
    assert (r.returncode, r.stderr) == (1, f"{out}: no iPXE version string in its driver\n")


# Each ROM this tree has met, by its sha256: what it is, and the sha256 of its
# x64 driver as `TianoCompress -d --uefi` expands it, and its iPXE verdict.
KNOWN_ROMS = {
    "f37222fcdf0481bfbaf7a16d9aaf740aeb41d3d24c187801eb6e9a628cec0fc8":
        ("efi-e1000.rom of QEMU 10.0.0",
         "85834620658490dfc7cdb9f143ed71648616a2274da17342fc3107995ff6efd0", "stale: 1.20.1+ (g4bd0)"),
    "102c20348be2d0ebe45a77b076b31848182c2f7b4364775b6bc2ece6e97b4024":
        ("efi-e1000e.rom of QEMU 10.0.0",
         "2d120b5d422df467ddcb88d12aa7b717e365194d60a489840cba798eb50c8291", "stale: 1.20.1+ (g4bd0)"),
    "6a96abd6265172b16e5963bea3f96a8cb89876d8f01a4ac0a6f731d123e99158":
        ("8086100e.rom of ipxe-roms-qemu-20240119-5.gitde8a0821.el10.alma.1",
         "1a2ecebea06d803d2fff881f40d31be45adf3e17e5618312aed0a80c8fff002e", "fixed: 1.0.0+ (de8a0821)"),
    "30beb76dfd5496a3bd4c864952d7eccfe9a05df349c844ddebb9abbf3690a0ac":
        ("808610d3.rom of ipxe-roms-qemu-20240119-5.gitde8a0821.el10.alma.1",
         "445d2ae9c7c89d121775579d30d3da2627667233c2a191f77e25f48de86f0d88", "fixed: 1.0.0+ (de8a0821)"),
    "73e68ac2bde85830847d087724f848f286d3691ae2440100a5a13e7337100c40":
        ("efi-e1000.rom of ipxe-qemu 1.21.1+git-20250829.969ce2c55+dfsg-3ubuntu2",
         "b4ca56aaf9e89be94ebf2c29c098eca4f9848d0a8c89a269499e9e100626f6d3",
         "fixed: 1.21.1+git-20250829.969ce2c55+dfsg-3ubuntu2"),
    "906f3dda016547c44608cd1ed7c8192d7dc15e536571324ceab1367ac86abe3a":
        ("efi-e1000e.rom of ipxe-qemu 1.21.1+git-20250829.969ce2c55+dfsg-3ubuntu2",
         "0cbd1ca45707438db77bf986761247fe5e05991f0fe451be29b3c3100a4e9bec",
         "fixed: 1.21.1+git-20250829.969ce2c55+dfsg-3ubuntu2"),
}
# Where the distributions and the maintainers' QEMU keep them.
ROM_PATHS = [Path(d) / f"efi-{nic}.rom"
             for d in ("/usr/share/ipxe/qemu", "/usr/share/qemu",
                       str(Path.home() / "projects/qemu/install/share/qemu"),
                       str(Path.home() / "projects/qemu/qemu-10.0.0/pc-bios"))
             for nic in ("e1000", "e1000e")]


def _known_on_this_host() -> dict[str, Path]:
    found: dict[str, Path] = {}
    for p in ROM_PATHS:
        if p.is_file():
            found.setdefault(hashlib.sha256(p.read_bytes()).hexdigest(), p.resolve())
    return {sha: p for sha, p in found.items() if sha in KNOWN_ROMS}


def test_every_known_rom_on_this_host_expands_as_edk2_expands_it() -> None:
    have = _known_on_this_host()
    if not have:
        pytest.skip(f"none of the {len(KNOWN_ROMS)} known ROMs is at {', '.join(map(str, ROM_PATHS))}")
    for sha, path in sorted(have.items()):
        what, driver_sha, verdict = KNOWN_ROMS[sha]
        driver = rom.efi_driver(path.read_bytes(), rom.MACHINE_X64)
        assert (what, hashlib.sha256(driver).hexdigest()) == (what, driver_sha), path
        assert driver[:2] == b"MZ", path
        version = rom.ipxe_version(driver)
        assert f"{rom.ipxe_verdict(version)}: {version}" == verdict, path
