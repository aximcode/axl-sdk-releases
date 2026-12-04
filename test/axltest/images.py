"""images.py -- reading a built image's section table, the same on every arch
(no per-arch objdump or size): a PE .efi's, and the ELF .so it was made from.
"""
from __future__ import annotations

from pathlib import Path


def pe_sections(image: Path) -> dict[str, tuple[int, int, int]]:
    """Each section of PE @image: name -> (virtual size, raw size, characteristics)."""
    data = image.read_bytes()
    pe = int.from_bytes(data[0x3C:0x40], "little")
    count = int.from_bytes(data[pe + 6:pe + 8], "little")
    table = pe + 24 + int.from_bytes(data[pe + 20:pe + 22], "little")
    out: dict[str, tuple[int, int, int]] = {}
    for i in range(count):
        s = data[table + 40 * i:table + 40 * (i + 1)]
        out[s[:8].rstrip(b"\0").decode()] = (int.from_bytes(s[8:12], "little"),
                                              int.from_bytes(s[16:20], "little"),
                                              int.from_bytes(s[36:40], "little"))
    return out


def elf_section_sizes(image: Path) -> dict[str, int]:
    """Each section of 64-bit little-endian ELF @image: name -> size (sh_size)."""
    data = image.read_bytes()
    if data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
        raise ValueError(f"{image}: not a 64-bit little-endian ELF")
    shoff = int.from_bytes(data[0x28:0x30], "little")
    shentsize = int.from_bytes(data[0x3A:0x3C], "little")
    shnum = int.from_bytes(data[0x3C:0x3E], "little")
    shstrndx = int.from_bytes(data[0x3E:0x40], "little")
    headers = [data[shoff + i * shentsize:shoff + (i + 1) * shentsize] for i in range(shnum)]
    strtab = int.from_bytes(headers[shstrndx][0x18:0x20], "little")
    out: dict[str, int] = {}
    for h in headers:
        name_off = strtab + int.from_bytes(h[0:4], "little")
        name = data[name_off:data.index(b"\0", name_off)].decode()
        out[name] = int.from_bytes(h[0x20:0x28], "little")
    return out


def elf_symbols(data: bytes) -> tuple[set[str], set[str]]:
    """The symbols 64-bit little-endian ELF @data DEFINES and leaves UNDEFINED
    (.symtab entries with a section, and without one): what `nm
    --defined-only` and `nm -u` list, the names alone."""
    if data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
        raise ValueError("not a 64-bit little-endian ELF")
    shoff = int.from_bytes(data[0x28:0x30], "little")
    shentsize = int.from_bytes(data[0x3A:0x3C], "little")
    shnum = int.from_bytes(data[0x3C:0x3E], "little")
    headers = [data[shoff + i * shentsize:shoff + (i + 1) * shentsize] for i in range(shnum)]
    defined: set[str] = set()
    undefined: set[str] = set()
    for h in headers:
        if int.from_bytes(h[4:8], "little") != 2:          # SHT_SYMTAB
            continue
        off, size = int.from_bytes(h[0x18:0x20], "little"), int.from_bytes(h[0x20:0x28], "little")
        strtab = int.from_bytes(headers[int.from_bytes(h[0x28:0x2C], "little")][0x18:0x20], "little")
        for e in range(off, off + size, 24):
            name_off = int.from_bytes(data[e:e + 4], "little")
            shndx = int.from_bytes(data[e + 6:e + 8], "little")
            kind = data[e + 4] & 0xF       # STT_SECTION 3, STT_FILE 4: not names nm lists
            if not name_off or kind in (3, 4):
                continue
            name = data[strtab + name_off:data.index(b"\0", strtab + name_off)].decode()
            if not name.startswith("$"):                    # AArch64 mapping symbols ($x, $d)
                (defined if shndx != 0 else undefined).add(name)
    return defined, undefined


def elf_defined_symbols(image: Path) -> set[str]:
    """The symbols ELF @image defines (elf_symbols)."""
    return elf_symbols(image.read_bytes())[0]


def _ar_headers(data: bytes) -> list[tuple[str, int, int]]:
    """Each member of ar @data as (raw name, data offset, size)."""
    if not data.startswith(b"!<arch>\n"):
        raise ValueError("not an ar archive")
    out: list[tuple[str, int, int]] = []
    pos = 8
    while pos + 60 <= len(data):
        h = data[pos:pos + 60]
        size = int(h[48:58].decode().strip())
        out.append((h[0:16].decode().rstrip(), pos + 60, size))
        pos += 60 + size + (size & 1)
    return out


def ar_members(archive: Path) -> list[tuple[str, bytes]]:
    """The object members of ar @archive as (name, bytes), GNU long names
    resolved; its symbol index and name table are not members."""
    data = archive.read_bytes()
    heads = _ar_headers(data)
    names = next((data[o:o + n] for raw, o, n in heads if raw == "//"), b"")
    out: list[tuple[str, bytes]] = []
    for raw, o, n in heads:
        if raw in ("/", "//", "/SYM64/"):
            continue
        if raw.startswith("/") and raw[1:].isdigit():
            start = int(raw[1:])
            name = names[start:names.index(b"/\n", start)].decode()
        else:
            name = raw.rstrip("/")
        out.append((name, data[o:o + n]))
    return out


def ar_defined_symbols(archive: Path) -> set[str]:
    """The globals ar @archive defines, from its symbol index (the armap the
    linker searches): GNU's 32-bit `/` or 64-bit `/SYM64/` form."""
    data = archive.read_bytes()
    for raw, o, n in _ar_headers(data):
        if raw in ("/", "/SYM64/"):
            width = 4 if raw == "/" else 8
            count = int.from_bytes(data[o:o + width], "big")
            table = data[o + width + count * width:o + n]
            return {s.decode() for s in table.split(b"\0")[:count]}
    raise ValueError(f"{archive}: no symbol index (ranlib it)")


# A wrapped (packed) image's payload header: the magic, then a u16 version at
# +8 and the u16 PE machine at +10 (src/pack; 34404 x64, 43620 aa64). The
# LZMA stream starts 40 bytes in.
PACK_MAGIC = b"AXLPACK1"
PACK_HEADER_LEN = 40


def pack_header_offset(image: Path, machine: int) -> int | None:
    """Where @image's packed payload header is; None when it has none. The
    magic may also sit in the stub's own .rodata, so a candidate counts only
    when version 1 and @machine follow it. ValueError on two."""
    data = image.read_bytes()
    found: int | None = None
    at = data.find(PACK_MAGIC)
    while at >= 0:
        ver = int.from_bytes(data[at + 8:at + 10], "little")
        mach = int.from_bytes(data[at + 10:at + 12], "little")
        if ver == 1 and mach == machine:
            if found is not None:
                raise ValueError(f"{image}: two packed payload headers ({found}, {at})")
            found = at
        at = data.find(PACK_MAGIC, at + 1)
    return found


def pack_corrupt_copy(src: Path, dst: Path, machine: int) -> None:
    """@dst is @src with one byte 256 into the LZMA stream flipped: the
    header intact, the stream damaged. ValueError when @src carries no
    packed payload (a copy then would damage nothing)."""
    hdr = pack_header_offset(src, machine)
    if hdr is None:
        raise ValueError(f"{src}: no packed payload for machine {machine} to damage")
    data = bytearray(src.read_bytes())
    data[hdr + PACK_HEADER_LEN + 256] ^= 0xFF
    dst.write_bytes(bytes(data))
