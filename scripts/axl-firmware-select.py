#!/usr/bin/env python3
# axl-desc: show which UEFI firmware run-qemu boots, chosen from QEMU's descriptors
"""Choose the UEFI firmware a guest boots from QEMU's firmware descriptors.

QEMU's firmware descriptors (docs/interop/firmware.json; libvirt reads the
same files) say what each installed image is. This picks by FEATURE, not by
filename order alone: on a distro install the lowest filename is a
secure-boot image with enrolled keys, which an unsigned test image cannot
boot. axlvmpool applies the same rule to pooled guests (its DESIGN item 101),
so booted and pooled guests boot one image.

Usage: axl-firmware-select.py --arch X64|AARCH64 [--require NAME=GUID]...
                              [--cache DIR] [--fallback] DIR...

--require: the image must carry an FFS file of that GUID -- a driver the
guest needs. Descriptors do not say which drivers an image holds, and
RHEL-family OVMF/AAVMF are built without VirtioFsDxe, so the image's own
firmware volumes are read (scripts/extract-fv-shell.py's walker), by the
rule the shared golden pins (fixtures/firmware-volumes/expected-drivers.txt):
an image with every required driver qualifies; one missing a driver is
passed over naming it ("lacks") only when every part of it was read -- else
"cannot parse <image>: <the first part not read>", and one with no firmware
volume at all is "cannot parse <image>: no firmware volume".
Only candidates in preference order are read, stopping at the first that
qualifies; --cache keeps what each image holds, keyed by path, size and
mtime, so a run reads none. --fallback (the BOOTED side; the pool stays
strict): when no image carries every required driver, pick the most
preferred anyway and print a WARNING naming what it lacks (or that its
drivers could not be read) -- a stock
RHEL-family host has no image with VirtioFsDxe, and a boot that needs no
virtio-fs mount still works there.

DIRs in override order: a descriptor basename in an earlier directory hides
the same basename in a later one. A DIR that does not exist is skipped.

--debug-ovmf RELEASE_DIR (find_debug_ovmf's question, not a selection):
is that installed axl-firmware release's X64 image a DEBUG OVMF -- DEBUG,
ASSERTs compiled in, freed memory cleared, as its manifest.json records
(axl-firmware's docs/RELEASE-FORMAT.md)? Exit 0 prints CODE<TAB>VARS; exit 3
prints the one reason it is not.

--text-modes CODE [--display D] [--fit COLSxROWS] (an interactive run's
question): the console text modes the image's release measured for display
D (serial, std-vga, virtio-gpu, bochs-display; default serial), one "C R" a
line -- or, with --fit, the one mode a COLSxROWS terminal should show (the
largest by area it holds, else the smallest); with --current, the mode the
console starts in (a run that sets none). Exit 3 prints why there is no
list (no release manifest, none for that display, no current mode).

--shipped-shell CODE (find_shell_efi's question): the UEFI Shell shipped
with the firmware image CODE, as the axl-firmware release that holds it
vouches for it -- the release's manifest.json, in a directory above CODE,
names CODE as an image's code and lists that image's Shell with its sha256,
which the file must match. Exit 0 prints the Shell's path; exit 3 prints why
there is none (no manifest names CODE, no Shell listed, a sha256 mismatch).

Exit 0: prints CODE<TAB>VARS<TAB>DESCRIPTOR. Exit 3: descriptors were read
and none qualified (each is named on stderr with why). Exit 4: no DIR
exists, so nothing was asked -- the caller decides what that means, rather
than reading it as "none qualified". Exit 2: usage.

--lacks IMAGE (the shared golden test of the driver check): the golden's
outcome for IMAGE, exit 0 -- NONE, the required drivers it lacks
(comma-separated in --require order, only when every part was read), or
CANNOT <kind> (no firmware volume, or a part not read). Exit 1, saying why
on stderr, when the file cannot be opened at all.

test/integration/test-firmware-select.sh pins the rule.
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import importlib.util
import json
import os
import re
import stat
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import cast

ARCHES: dict[str, tuple[str, str]] = {
    # arch -> (descriptor architecture, the machine family's own name, which
    # a target's machine glob must match TAKEN LITERALLY -- axlvmpool's rule,
    # so a glob naming one version never matches)
    "X64": ("x86_64", "pc-q35-*"),
    "AARCH64": ("aarch64", "virt-*"),
}

# Images an unsigned test guest cannot boot, or that need a host setup the
# harness does not make. NOT amd-sev / amd-sev-es: the distro's
# no-secure-boot OVMF lists them, meaning "can run under SEV".
EXCLUDED_FEATURES: tuple[str, ...] = (
    "secure-boot",
    "enrolled-keys",
    "requires-smm",
    "intel-tdx",
    "amd-sev-snp",
    "host-uefi-vars",
)

# axl_version.py and extract-fv-shell.py are staged beside this script, which
# runs as a script (python3 -I), not from a package: its directory is not
# otherwise on sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from axl_version import version_string  # noqa: E402

EXIT_NONE = 3
EXIT_NO_DIR = 4
# The displays an axl-firmware release measures text modes on.
DISPLAYS = ("serial", "std-vga", "virtio-gpu", "bochs-display")


@dataclass
class Contents:
    """What a walk of one image found (extract-fv-shell.py's Walk): its FFS
    file GUIDs, how many FFS volumes, and the first part it could not read."""
    guids: set[uuid.UUID]
    volumes: int
    unread: str | None


def _ffs_lister() -> Callable[[Path], Contents]:
    """extract-fv-shell.py's walk_image, the one firmware-volume walker
    (its file name has dashes, so it is loaded by path, not imported)."""
    spec = importlib.util.spec_from_file_location(
        "extract_fv_shell", Path(__file__).with_name("extract-fv-shell.py"))
    if spec is None or spec.loader is None:
        raise ImportError("extract-fv-shell.py")
    mod = importlib.util.module_from_spec(spec)
    # Registered before it runs: its @dataclass looks its own module up there.
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    walk_image: Callable[[Path], object] = mod.walk_image

    def lister(code: Path) -> Contents:
        w = walk_image(code)
        guids = cast("set[uuid.UUID]", getattr(w, "guids"))
        return Contents(set(guids), int(getattr(w, "volumes")),
                        cast("str | None", getattr(w, "unread")))
    return lister


def judge_drivers(have: Contents, need: dict[str, uuid.UUID]) -> tuple[str, str]:
    """The shared golden rule (fixtures/firmware-volumes/expected-drivers.txt),
    in its order: no FFS volume at all is ("CANNOT", "no firmware volume");
    every required driver found is ("NONE", ""), whatever else was not read;
    a driver not found where part was not read is ("CANNOT", the first kind),
    never "missing"; else ("LACKS", the missing drivers, comma-separated in
    @need's order)."""
    if have.volumes == 0:
        return "CANNOT", "no firmware volume"
    missing = [d for d, g in need.items() if g not in have.guids]
    if not missing:
        return "NONE", ""
    if have.unread is not None:
        return "CANNOT", have.unread
    return "LACKS", ",".join(missing)


def glob_match(glob: str, name: str) -> bool:
    """@glob matches @name with only `*` (any run) and `?` (one character)
    special -- `[` and backslash are literal, unlike fnmatch's."""
    pattern = "".join(".*" if ch == "*" else "." if ch == "?" else re.escape(ch) for ch in glob)
    return re.fullmatch(pattern, name, re.DOTALL) is not None


def rooted(name: str, root: Path | None) -> Path:
    """A descriptor's image path, an absolute one resolved under @root (a
    fixture's filesystem root) when one is given."""
    if root is not None and name.startswith("/"):
        return root / name.lstrip("/")
    return Path(name)


@dataclass
class Candidate:
    """A descriptor that qualified."""

    descriptor: Path
    code: Path
    vars: Path
    verbose: bool


def _str_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    items: list[str] = []
    for v in value:  # pyright: ignore[reportUnknownVariableType]
        if isinstance(v, str):
            items.append(v)
    return items


def _dict(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        return {}
    out: dict[str, object] = {}
    for k, v in value.items():  # pyright: ignore[reportUnknownVariableType]
        if isinstance(k, str):
            out[k] = v
    return out


def judge(path: Path, arch: str, root: Path | None = None) -> Candidate | str:
    """A Candidate, or why @path does not qualify for @arch -- everything
    but its drivers, which select() reads lazily (they cost a decompress)."""
    want_arch, machine = ARCHES[arch]
    try:
        doc = _dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return f"unreadable ({exc.__class__.__name__})"
    if "uefi" not in _str_list(doc.get("interface-types")):
        return "not a UEFI image"
    targeted = False
    targets = doc.get("targets")
    for target in targets if isinstance(targets, list) else []:  # pyright: ignore[reportUnknownVariableType]
        t = _dict(target)  # pyright: ignore[reportUnknownArgumentType]
        if t.get("architecture") != want_arch:
            continue
        if any(glob_match(g, machine) for g in _str_list(t.get("machines"))):
            targeted = True
    if not targeted:
        return f"no {want_arch} target for machine {machine}"
    features = _str_list(doc.get("features"))
    for bad in EXCLUDED_FEATURES:
        if bad in features:
            return f"feature {bad}"
    mapping = _dict(doc.get("mapping"))
    if mapping.get("device") != "flash":
        return f"device {mapping.get('device')}, not flash"
    if mapping.get("mode", "split") != "split":
        return f"mode {mapping.get('mode')}, not split"
    files: list[Path] = []
    for key in ("executable", "nvram-template"):
        entry = _dict(mapping.get(key))
        if entry.get("format") != "raw":
            return f"{key} format {entry.get('format')}, not raw"
        name = entry.get("filename")
        if not isinstance(name, str):
            return f"{key} {name} is missing"
        state = _file_state(rooted(name, root))
        if state is not None:
            return f"{key} {name} is missing" if state == "" else f"cannot read {rooted(name, root)}: {state}"
        files.append(rooted(name, root))
    return Candidate(path, files[0], files[1], "verbose-static" in features)


def _walker_id() -> str:
    """The walker's own bytes, hashed: a cache entry another walker wrote
    (one that could not decode some codec, say) is never trusted."""
    return hashlib.sha256(Path(__file__).with_name("extract-fv-shell.py").read_bytes()).hexdigest()


def drivers_of(code: Path, lister: Callable[[Path], Contents],
               cache: Path | None) -> Contents | str:
    """What a walk of @code found, from @cache when it holds it for this
    path, size, mtime and walker; walked (and cached, atomically) otherwise.
    A file that cannot be opened is a str saying why -- not "no drivers",
    which a volume the walker reads and finds none in is."""
    entry: Path | None = None
    try:
        st = code.stat()
        with code.open("rb"):
            pass
    except OSError as exc:
        return f"cannot read {code}: {exc.strerror}"
    if cache is not None:
        key = hashlib.sha256(
            f"{code.resolve()}:{st.st_size}:{st.st_mtime_ns}:{_walker_id()}".encode()).hexdigest()
        entry = cache / f"{key[:24]}.txt"
        try:
            # "volumes N", "unread <kind>" when there was one, then a GUID a line.
            lines = entry.read_text(encoding="ascii").splitlines()
            volumes = int(lines[0].removeprefix("volumes "))
            unread = lines[1].removeprefix("unread ") if len(lines) > 1 \
                and lines[1].startswith("unread ") else None
            guids = {uuid.UUID(g) for g in lines[2 if unread is not None else 1:]}
            return Contents(guids, volumes, unread)
        except (OSError, ValueError, IndexError):
            pass
    try:
        have = lister(code)
    except OSError as exc:
        return f"cannot read {code}: {exc.strerror}"
    if entry is not None:
        try:
            entry.parent.mkdir(parents=True, exist_ok=True)
            tmp = entry.with_name(f"{entry.name}.{os.getpid()}.tmp")
            body = f"volumes {have.volumes}\n"
            if have.unread is not None:
                body += f"unread {have.unread}\n"
            body += "".join(f"{g}\n" for g in sorted(have.guids, key=str))
            tmp.write_text(body, encoding="ascii")
            tmp.replace(entry)
        except OSError:
            pass  # an unwritable cache costs a re-read next time, nothing else
    return have


def select(arch: str, dirs: list[Path], required: dict[str, uuid.UUID] | None = None,
           cache: Path | None = None, fallback: bool = False, root: Path | None = None,
           images: list[tuple[Path, Path]] | None = None
           ) -> tuple[int, Candidate | None, list[str], str]:
    """(exit code, the pick, one reason line per descriptor passed over, and
    -- only on a @fallback pick -- what the pick falls short in: "which
    lacks ..." or "whose drivers could not be read (...)").

    Drivers are read only from candidates in preference order, stopping at
    the first that has them: a later one is never read (nor reported). With
    @fallback and none having them all, the most preferred is picked anyway."""
    seen: dict[str, Path] = {}
    any_dir = False
    for d in dirs:
        if not d.is_dir():
            continue
        any_dir = True
        for p in sorted(d.glob("*.json")):
            seen.setdefault(p.name, p)
    extra = [Candidate(c, c, v, False) for c, v in images or []
             if _file_state(c) is None and _file_state(v) is None]
    if not any_dir and not extra:
        return EXIT_NO_DIR, None, [], ""
    passed: list[Candidate] = []
    reasons: list[str] = []
    for name in sorted(seen):
        verdict = judge(seen[name], arch, root)
        if isinstance(verdict, Candidate):
            passed.append(verdict)
        else:
            reasons.append(f"  {seen[name]}: {verdict}")
    if arch == "AARCH64":
        passed.sort(key=lambda c: not c.verbose)  # stable: filename order within each
    # The fixed paths after every descriptor's pick (axlvmpool's one list);
    # an image an earlier candidate already offered, by any path, is skipped.
    for e in extra:
        if not any(os.path.samefile(e.code, c.code) for c in passed):
            passed.append(e)
    need = required or {}
    lister = _ffs_lister() if need else None
    first_short = ""
    first_short_cand: Candidate | None = None
    for cand in passed:
        if lister is not None:
            have = drivers_of(cand.code, lister, cache)
            if isinstance(have, str):
                reasons.append(f"  {cand.descriptor}: {have}")
                continue
            verdict, what = judge_drivers(have, need)
            if verdict != "NONE":
                if verdict == "LACKS":
                    reasons.append(f"  {cand.descriptor}: lacks {what.replace(',', ', ')}")
                    short = f"which lacks {what.replace(',', ', ')}"
                else:
                    reasons.append(f"  {cand.descriptor}: cannot parse {cand.code}: {what}")
                    short = f"whose drivers could not be read ({what})"
                if first_short_cand is None:
                    first_short, first_short_cand = short, cand
                continue
        return 0, cand, reasons, ""
    if fallback and first_short_cand is not None:
        return 0, first_short_cand, reasons, first_short
    return EXIT_NONE, None, reasons, ""


def _file_state(path: Path) -> str | None:
    """None when @path is a regular file this account can read; "" when it
    is not there; else why it cannot be read (a strerror) -- "not there" and
    "could not look" are different facts, and each caller says which.

    stat() itself, not Path.is_file(): from Python 3.14 is_file() answers
    False for EVERY OSError, so a file inside a directory this account may
    not search read as "not there" (Ubuntu 26.04's python3)."""
    try:
        st = path.stat()
    except OSError as exc:
        # The errors 3.12's is_file() itself read as "not there".
        if exc.errno in (errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP):
            return ""
        return exc.strerror or "cannot be read"
    if not stat.S_ISREG(st.st_mode):
        return ""
    return None if os.access(path, os.R_OK) else os.strerror(errno.EACCES)


def _inside(release: Path, rel: str) -> Path | None:
    """@release / @rel when that stays inside @release (a manifest's paths
    are relative to its own release), else None."""
    path = (release / rel).resolve()
    return path if path.is_relative_to(release.resolve()) else None


def debug_ovmf(release: Path) -> tuple[int, str]:
    """Whether @release's X64 image is a DEBUG OVMF: (0, "CODE<TAB>VARS")
    or (EXIT_NONE, why not). Only the manifest's own record is read."""
    man = release / "manifest.json"
    missing = _file_state(man)
    if missing is not None:
        return EXIT_NONE, "no manifest.json" if missing == "" else f"manifest.json is unreadable ({missing})"
    try:
        data: object = json.loads(man.read_text(encoding="utf-8"))
    except OSError as exc:
        return EXIT_NONE, f"manifest.json is unreadable ({exc.strerror})"
    except (UnicodeDecodeError, ValueError):
        return EXIT_NONE, "manifest.json is not a release manifest"
    img = _field(data, "images", "x64")
    code = _field(img, "code", "path")
    vars_ = _field(img, "vars", "path")
    flavour = _field(img, "flavour")
    if not isinstance(code, str) or not isinstance(vars_, str) or not isinstance(flavour, str):
        return EXIT_NONE, "manifest.json is not a release manifest"
    if flavour != "DEBUG":
        return EXIT_NONE, f"its x64 image is {flavour}, not DEBUG"
    if _field(img, "debug", "asserts_compiled") is not True:
        return EXIT_NONE, "its x64 image has no ASSERTs compiled in"
    if _field(img, "debug", "clear_memory") is not True:
        return EXIT_NONE, "its x64 image does not clear freed memory"
    code_path, vars_path = _inside(release, code), _inside(release, vars_)
    if code_path is None or vars_path is None:
        return EXIT_NONE, "manifest.json names an image outside its release"
    for path, what in ((code_path, "CODE"), (vars_path, "VARS")):
        state = _file_state(path)
        if state is not None:
            return EXIT_NONE, f"no {what} file" if state == "" else f"its {what} file is unreadable ({state})"
    return 0, f"{release / code}\t{release / vars_}"


def release_image(code: Path) -> tuple[Path, Path, object] | str:
    """The axl-firmware release that holds the image @code: (its directory,
    its manifest.json, the manifest's image entry whose code is @code), or
    why there is none. The manifest is looked for in the directories above
    @code, nearest first (an image is <release>/<dir>/ or
    <release>/release/<dir>/)."""
    try:
        real = code.resolve(strict=True)
    except OSError:
        return f"{code} does not exist"
    for release in list(real.parents)[:3]:
        man = release / "manifest.json"
        state = _file_state(man)
        if state == "":
            continue
        if state is not None:
            return f"{man} is unreadable ({state})"
        try:
            data: object = json.loads(man.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            return f"{man} is not a release manifest"
        images = _field(data, "images")
        if not isinstance(images, dict):
            return f"{man} is not a release manifest"
        for img in cast("dict[str, object]", images).values():
            path = _field(img, "code", "path")
            if isinstance(path, str) and (release / path).resolve() == real:
                return release, man, img
        return f"{man} names no image whose code is {code}"
    return f"no release manifest above {code}"


def shipped_shell(code: Path) -> tuple[int, str]:
    """The Shell an axl-firmware release ships for its image @code:
    (0, path) or (EXIT_NONE, why not)."""
    found = release_image(code)
    if isinstance(found, str):
        return EXIT_NONE, found
    release, man, img = found
    shell = _field(img, "shell", "path")
    want = _field(img, "shell", "sha256")
    if not isinstance(shell, str) or not isinstance(want, str):
        return EXIT_NONE, f"{man} lists no Shell for {code}"
    shell_path = _inside(release, shell)
    if shell_path is None:
        return EXIT_NONE, f"{man} lists a Shell outside its release for {code}"
    try:
        got = hashlib.sha256(shell_path.read_bytes()).hexdigest()
    except OSError:
        return EXIT_NONE, f"{shell_path}, which {man} lists, cannot be read"
    if got != want.lower():
        return EXIT_NONE, f"{shell_path} does not match the sha256 {man} lists"
    return 0, str(shell_path)


def _mode(obj: object) -> tuple[int, int] | None:
    """A manifest mode, [cols, rows] of positive integers (a JSON true is not
    1), or None."""
    if not isinstance(obj, list) or len(cast("list[object]", obj)) != 2:
        return None
    c, r = cast("list[object]", obj)
    if isinstance(c, bool) or isinstance(r, bool):
        return None
    if isinstance(c, int) and isinstance(r, int) and c > 0 and r > 0:
        return c, r
    return None


def text_modes(code: Path, display: str) -> tuple[list[tuple[int, int]], tuple[int, int] | None] | str:
    """The console text modes the image @code offers on @display (serial,
    std-vga, virtio-gpu, bochs-display), as its release measured them
    (images.<dir>.measured.text_modes.<display>): ([(cols, rows), ...], the
    mode it starts in or None), or why there are none."""
    found = release_image(code)
    if isinstance(found, str):
        return found
    _, man, img = found
    raw = _field(img, "measured", "text_modes", display, "modes")
    modes: list[tuple[int, int]] = []
    if isinstance(raw, list):
        for m in cast("list[object]", raw):
            mode = _mode(m)
            if mode is not None:
                modes.append(mode)
    if not modes:
        return f"no text modes for display {display} in {man}"
    return modes, _mode(_field(img, "measured", "text_modes", display, "current"))


def fit_mode(modes: list[tuple[int, int]], cols: int, rows: int) -> tuple[int, int]:
    """The mode a @cols x @rows terminal should show: the largest by area that
    it holds (then the more rows), else -- a terminal smaller than every mode
    -- the smallest, the best there is. @modes is never empty."""
    fits = [m for m in modes if m[0] <= cols and m[1] <= rows]
    if fits:
        return max(fits, key=lambda m: (m[0] * m[1], m[1]))
    return min(modes, key=lambda m: (m[0] * m[1], m[1]))


def _field(obj: object, *keys: str) -> object:
    """@obj[keys[0]][keys[1]]..., or None where any level is not an object."""
    for key in keys:
        if not isinstance(obj, dict):
            return None
        obj = cast("dict[str, object]", obj).get(key)
    return obj


def main(argv: list[str]) -> int:
    """Parse @argv, select, print; the exit code is the contract above."""
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--version", action="version",
                    version=f"axl-firmware-select {version_string()}")
    ap.add_argument("--arch")
    ap.add_argument("--root", type=Path, default=None, metavar="DIR")
    ap.add_argument("--lacks", type=Path, default=None, metavar="IMAGE")
    ap.add_argument("--debug-ovmf", type=Path, default=None, metavar="RELEASE_DIR")
    ap.add_argument("--shipped-shell", type=Path, default=None, metavar="CODE")
    ap.add_argument("--text-modes", type=Path, default=None, metavar="CODE")
    ap.add_argument("--display", default="serial", choices=DISPLAYS)
    ap.add_argument("--fit", default=None, metavar="COLSxROWS")
    ap.add_argument("--current", action="store_true")
    ap.add_argument("--require", action="append", default=[], metavar="NAME=GUID")
    ap.add_argument("--cache", type=Path, default=None, metavar="DIR")
    ap.add_argument("--fallback", action="store_true")
    ap.add_argument("--image", action="append", default=[], metavar="CODE:VARS")
    ap.add_argument("dirs", nargs="*", type=Path)
    args = ap.parse_args(argv)
    required: dict[str, uuid.UUID] = {}
    reqs: list[str] = args.require
    for req in reqs:
        name, _, guid = req.partition("=")
        try:
            required[name] = uuid.UUID(guid)
        except ValueError:
            print(f"axl-firmware-select: --require '{req}' is not NAME=GUID", file=sys.stderr)
            return 2
        if not name:
            print(f"axl-firmware-select: --require '{req}' is not NAME=GUID", file=sys.stderr)
            return 2
    modes_for: Path | None = args.text_modes
    if modes_for is not None:
        fit: str | None = args.fit
        size = None
        if fit is not None:
            size = re.fullmatch(r"([1-9][0-9]*)x([1-9][0-9]*)", fit)
            if size is None:
                print(f"axl-firmware-select: --fit '{fit}' is not COLSxROWS", file=sys.stderr)
                return 2
        if size is not None and args.current:
            print("axl-firmware-select: --fit and --current are exclusive", file=sys.stderr)
            return 2
        found = text_modes(modes_for, str(args.display))
        if isinstance(found, str):
            print(found)
            return EXIT_NONE
        modes, current = found
        if args.current:
            if current is None:
                print(f"no current text mode for display {args.display} for {modes_for}")
                return EXIT_NONE
            modes = [current]
        elif size is not None:
            modes = [fit_mode(modes, int(size[1]), int(size[2]))]
        for c, r in modes:
            print(f"{c} {r}")
        return 0
    shipped_for: Path | None = args.shipped_shell
    if shipped_for is not None:
        rc, line = shipped_shell(shipped_for)
        print(line)
        return rc
    release: Path | None = args.debug_ovmf
    if release is not None:
        rc, line = debug_ovmf(release)
        print(line)
        return rc
    lacks: Path | None = args.lacks
    if lacks is not None:
        # The required drivers one image lacks, comma-separated in --require
        # order, or NONE: the shared golden test of the driver check.
        have = drivers_of(lacks, _ffs_lister(), args.cache)
        if isinstance(have, str):
            print(f"axl-firmware-select: {have}", file=sys.stderr)
            return 1
        verdict, what = judge_drivers(have, required)
        print({"NONE": "NONE", "CANNOT": f"CANNOT {what}"}.get(verdict, what))
        return 0
    arch: str | None = args.arch
    if arch not in ARCHES:
        print(f"axl-firmware-select: unknown arch '{arch}' (X64 or AARCH64)", file=sys.stderr)
        return 2
    dirs: list[Path] = args.dirs
    if not dirs and not args.image:
        print("axl-firmware-select: no descriptor directory or --image given", file=sys.stderr)
        return 2
    cache: Path | None = args.cache
    images: list[tuple[Path, Path]] = []
    image_args: list[str] = args.image
    for spec in image_args:
        code_s, sep, vars_s = spec.partition(":")
        if not sep or not code_s or not vars_s:
            print(f"axl-firmware-select: --image '{spec}' is not CODE:VARS", file=sys.stderr)
            return 2
        images.append((Path(code_s), Path(vars_s)))
    rc, pick, reasons, short = select(arch, dirs, required, cache, args.fallback, args.root, images)
    if rc == EXIT_NO_DIR:
        print("axl-firmware-select: none of the descriptor directories exists", file=sys.stderr)
        return rc
    if pick is None:
        where = " ".join(str(d) for d in dirs if d.is_dir())
        print(f"axl-firmware-select: no {arch} firmware among {len(reasons)} descriptor(s) in {where}",
              file=sys.stderr)
        print("\n".join(reasons), file=sys.stderr)
        return rc
    if short:
        print(f"axl-firmware-select: WARNING: no {arch} image carries every required driver;"
              f" using {pick.descriptor}, {short}", file=sys.stderr)
    print(f"{pick.code}\t{pick.vars}\t{pick.descriptor}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
