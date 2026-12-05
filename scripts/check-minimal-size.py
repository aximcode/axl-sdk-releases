#!/usr/bin/env python3
"""check-minimal-size.py -- gate.check-minimal-size: a minimal-runtime image
carries no library code it never calls, and does not quietly grow.

A consumer's thin launcher, built with identical source and
`axl-cc --release --minimal-runtime=args,log`, measured 66,048 B under 4.7.5
and 92,160 B under 5.2.0. Most of that was real features of the calls it makes
(the driver loader's own file read and self-load refusal, the console line
handling, stderr identity), but some was code reached by an EDGE, not a call:
axl_guid_v5 hashing through the run-time AxlChecksum dispatcher, which links
MD5, SHA-256 and mbedTLS's SHA-512 beside the SHA-1 it uses (~8 KB);
axl_stream_init publishing the raw console pair and their decoder (~2 KB);
argv's volume prefix formatted with axl_asprintf, which links the AxlString
builder (~1.7 KB). Nothing failed when they arrived, so nothing noticed.

WHAT A LINK MAP'S "member included ... (symbol)" LINE DOES NOT SAY. It names
the FIRST reference that selected an archive member, not what keeps its bytes:
member selection runs before --gc-sections. Two members such a launcher keeps,
~1.4 KB each, read as edges in a map and are not (traced with
--trace-symbol and the kept sections, both arches, debug and
`axl-cc --release`):

  - axl-fs-replace: the map names axl-cxxrt-stubs.o's rename() stub
    (axl_file_replace). But rename() and axl_file_replace are COLLECTED; what
    stays is axl_fs_path_canonical and its resolver, which axl-driver.o's
    self-load refusal calls (axl_driver_load -> driver_path_is_self). With the
    stub's reference made weak the member is selected by axl-fs.o instead and
    the image is byte-identical. FORBIDDEN holds the line that matters:
    axl_file_replace (~20 KB with what it reaches) must not survive in an
    image that calls nothing that replaces a file -- rename(), or axl-fs's
    atomic write and copy-move.
  - axl-pack-format: the map names axl_pack_status_str, but axl-driver.o also
    calls axl_pack_find_payload and axl_pack_parse, and those three with the
    header checks under them (pack_check_header, axl_pack_crc32, byte
    readers) are all that stays -- the packed-image detection
    gate.check-pack-optin requires, and the status strings its refusal
    warning prints. Moving the strings to their own object would still link
    them.

The probe is test/runtime/fixtures/minimal-size-probe.c, linked as axl-cc links
`--minimal-runtime=args,log` (the minimal CRT0, `-u _axl_args_init`,
`-u _axl_log_vdispatch`): argv, the log engine, printf, and the shared-driver
locate / load / dispatch path. This fails when

  - the probe does not hold what it calls (a probe whose call was optimised
    away would pass for the wrong reason);
  - the probe holds one of FORBIDDEN -- the edges above re-grown, or
    axl_file_replace kept;
  - the probe's .efi is over its arch's CEILING;

and, to show it can SEE the last two, when the control (the probe built with
MINIMAL_SIZE_PROBE_CONTROL, which names the forbidden pieces) does NOT hold
every FORBIDDEN symbol, or is NOT over the ceiling.

THE CEILING IS THE DEBUG TREE'S (-Og, AXL_MEM_DEBUG), because that is the tree
verify builds; it moves with the release image, not to it. Raising one is
"raise and notify": put the new number in CEILINGS with a line in its history
saying what grew and why, and say so in the change. Headroom is ~3 KB, below
the control, so the control check also fails when a raise swallows the very
growth this gate exists to see.

Reads the `.so` for symbols (every `.efi` is stripped) and the `.efi` for size.

Usage: check-minimal-size.py --tree DIR --arch x64|aa64 --binutils-prefix P
Exit: 0 clean; 1 a finding, each named; 2 usage, or it could not look.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

PROBE = "minimal-size-probe"
CONTROL = "minimal-size-probe-ctl"

# arch -> .efi bytes the probe may reach, DEBUG tree. History, newest first:
#   x64 104,960 / aa64 105,984: introduced at 101,888 / 102,912 (+3 KB), after
#       axl_guid_v5, the raw console pair and argv's volume prefix stopped
#       linking code they never call (from 114,176 / 117,760).
CEILINGS: dict[str, int] = {"x64": 104_960, "aa64": 105_984}

# arch -> the toolchain CEILINGS was measured with: `<prefix>gcc --version`
# and `<prefix>ld --version`, first lines (axl-toolchains.conf's defaults).
# Another compiler or linker moves a -Og image by more than the headroom for
# reasons that are not the code, so under one the size verdict is not given
# (a named WARN); the symbol checks do not depend on it and always run.
TOOLCHAINS: dict[str, tuple[str, str]] = {
    "x64": ("x86_64-elf-gcc (GCC) 14.3.0", "GNU ld (GNU Binutils) 2.43"),
    "aa64": ("aarch64-none-elf-gcc (Arm GNU Toolchain 14.3.Rel1 (Build arm-14.174)) 14.3.1 20250623",
             "GNU ld (Arm GNU Toolchain 14.3.Rel1 (Build arm-14.174)) 2.44.0.20250616"),
}

# What the probe calls, so must hold.
REQUIRED: tuple[str, ...] = (
    "_axl_args_init",
    "_axl_log_vdispatch",
    "axl_stream_init",
    "axl_shared_driver_locate_sibling",
    "axl_shared_driver_dispatch",
    "axl_driver_load",
    "axl_guid_v5",
    "sha1_update",
)

# symbol regex -> what linked it, and where it belongs.
FORBIDDEN: dict[str, str] = {
    r"^axl_checksum_new$": "the AxlChecksum dispatcher (axl_guid_v5 takes SHA-1 alone: src/data/axl-sha1.h)",
    r"^md5_update$": "MD5, by way of the AxlChecksum dispatcher",
    r"^mbedtls_sha512_update$": "mbedTLS SHA-512, by way of the AxlChecksum dispatcher",
    r"^_axl_stream_raw_init$": "the raw console pair (src/stream/axl-stream-console.h)",
    r"^axl_console_decode$": "the raw console pair's decoder",
    r"^axl_string_new_size$": "the AxlString builder (axl_asprintf)",
    r"^axl_file_replace$": ("axl_file_replace (axl-cxxrt-stubs.o's rename() names it on every link; "
                            "--gc-sections must drop it unless something replaces a file)"),
}


def symbols(nm: str, so: Path) -> set[str]:
    """Defined symbol names in @so; raises RuntimeError when nm cannot read it."""
    try:
        r = subprocess.run([nm, "--defined-only", str(so)], capture_output=True, text=True, check=False)
    except OSError as e:
        raise RuntimeError(f"{nm} could not run: {e}") from e
    if r.returncode != 0:
        raise RuntimeError(f"{nm} could not read {so}: {r.stderr.strip()}")
    names = {line.split()[-1] for line in r.stdout.splitlines() if len(line.split()) >= 3}
    if not names:
        raise RuntimeError(f"{nm} listed no symbols in {so}")
    return names


def matching(names: set[str], pattern: str) -> list[str]:
    """The names @pattern matches, sorted."""
    rx = re.compile(pattern)
    return sorted(n for n in names if rx.search(n))


def first_line(argv: list[str]) -> str:
    """@argv's first output line; raises RuntimeError when it cannot run."""
    try:
        r = subprocess.run(argv, capture_output=True, text=True, check=False)
    except OSError as e:
        raise RuntimeError(f"{argv[0]} could not run: {e}") from e
    lines = r.stdout.splitlines()
    if r.returncode != 0 or not lines:
        raise RuntimeError(f"{' '.join(argv)} exited {r.returncode}: {r.stderr.strip()}")
    return lines[0].strip()


def main() -> int:
    ap = argparse.ArgumentParser(description="gate.check-minimal-size")
    ap.add_argument("--tree", required=True, type=Path)
    ap.add_argument("--arch", required=True, choices=sorted(CEILINGS))
    ap.add_argument("--binutils-prefix", required=True, dest="prefix")
    a = ap.parse_args()
    nm = f"{a.prefix}nm"
    ceiling = CEILINGS[a.arch]

    syms: dict[str, set[str]] = {}
    size: dict[str, int] = {}
    for img in (PROBE, CONTROL):
        so, efi = a.tree / f"{img}.so", a.tree / f"{img}.efi"
        if not so.is_file() or not efi.is_file():
            print(f"check-minimal-size: FAIL -- {img}.so / {img}.efi not built under {a.tree}.")
            print("  Build the tree first (scripts/axl-build.sh ARCH=.. all).")
            return 2
        try:
            syms[img] = symbols(nm, so)
        except RuntimeError as e:
            print(f"check-minimal-size: FAIL -- {e}. A gate that cannot see reports clean forever.")
            return 2
        size[img] = efi.stat().st_size
    try:
        toolchain = (first_line([f"{a.prefix}gcc", "--version"]),
                     first_line([f"{a.prefix}ld", "--version"]))
    except RuntimeError as e:
        print(f"check-minimal-size: FAIL -- {e}. A gate that cannot see reports clean forever.")
        return 2
    judge_size = toolchain == TOOLCHAINS[a.arch]

    bad: list[str] = []
    for name in REQUIRED:
        if name not in syms[PROBE]:
            bad.append(f"{PROBE}: does not link {name}, which it calls -- it passes for the wrong reason")
    for pattern, why in FORBIDDEN.items():
        hit = matching(syms[PROBE], pattern)
        if hit:
            bad.append(f"{PROBE}: links {', '.join(hit)} -- {why}, which it never calls")
        if not matching(syms[CONTROL], pattern):
            bad.append(f"CONTROL {CONTROL}: no symbol matches {pattern} -- the gate cannot see {why}")
    if judge_size and size[PROBE] > ceiling:
        bad.append(f"{PROBE}.efi is {size[PROBE]:,} B, over the {a.arch} ceiling of {ceiling:,} B "
                   f"(+{size[PROBE] - ceiling:,}). Find what the probe links and never calls; "
                   "raise CEILINGS only for a real feature of a call it makes (raise and notify)")
    if judge_size and size[CONTROL] <= ceiling:
        bad.append(f"CONTROL {CONTROL}.efi is {size[CONTROL]:,} B, not over the {a.arch} ceiling of "
                   f"{ceiling:,} B -- the ceiling no longer sees the growth it exists to catch")

    if bad:
        for b in bad:
            print(f"check-minimal-size: FAIL -- {b}")
        return 1
    if not judge_size:
        print(f"check-minimal-size: WARN -- {a.arch} size NOT judged: the ceiling was measured with "
              f"{' / '.join(TOOLCHAINS[a.arch])}, this tree builds with {' / '.join(toolchain)}. "
              f"Symbols clean; {PROBE}.efi {size[PROBE]:,} B, control {size[CONTROL]:,} B.")
        return 0
    print(f"check-minimal-size: clean -- {a.arch} {PROBE}.efi {size[PROBE]:,} B "
          f"(ceiling {ceiling:,} B, {ceiling - size[PROBE]:,} B headroom); "
          f"control {size[CONTROL]:,} B holds all {len(FORBIDDEN)} forbidden symbols.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
