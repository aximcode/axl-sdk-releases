#!/usr/bin/env python3
"""sshd_pool_nics.py -- is an off-network sshd boot's NIC set its class's?

Usage: sshd_pool_nics.py TOML ARCH CLASS -- BOOTED_ARGS...

TOML is axlvmpool.toml; CLASS one of its sshd_* classes; BOOTED_ARGS the QEMU
arguments lib/sshd-pool-nics.sh's sshd_boot_nics gives that boot booted
(with LD_XLD="x-link-down=on," so a link-down NIC is marked). Both are
reduced to one line per NIC, in order --

    model=<device> mac=<MAC|-> link=<up|down> netdev=<type[,options]> forward=<ports|-> rom=<none|default>

-- the class's from its `nics` (`arch.<ARCH>.nics` first, along `extends`,
defaults as axlvmpool's: virtio-net-pci, link up, netdev user), the boot's
from each -device paired with its -netdev by id (the id and a hub's hubid
dropped: names, not the machine). Exit 0 and nothing printed when they are
equal; 1 with both lists when not; 2 on a usage error or a class it cannot
resolve.
"""
from __future__ import annotations

import sys
import tomllib
from pathlib import Path
from typing import Any, cast

HOSTFWD = "@HOSTFWD@"


def class_nics(doc: dict[str, Any], name: str, arch: str) -> list[dict[str, Any]]:
    """@name's NIC set for @arch: the first `arch.<ARCH>.nics` or `nics`
    found walking `extends` from @name up. KeyError: no such class, or
    none in its chain defines a set."""
    classes = cast("dict[str, dict[str, Any]]", doc.get("class", {}))
    seen: set[str] = set()
    cur: str | None = name
    while cur is not None and cur not in seen:
        seen.add(cur)
        c = classes[cur]
        per_arch = cast("dict[str, dict[str, Any]]", c.get("arch", {})).get(arch, {})
        if "nics" in per_arch:
            return cast("list[dict[str, Any]]", per_arch["nics"])
        if "nics" in c:
            return cast("list[dict[str, Any]]", c["nics"])
        ext = c.get("extends")
        cur = ext if isinstance(ext, str) else None
    raise KeyError(f"no `nics` along {name}'s extends")


def rom_of(value: object) -> str:
    """A NIC's ROM as one word: none (``rom = ""`` / ``romfile=``), default
    (unset), or the path named."""
    if value is None:
        return "default"
    return "none" if value == "" else str(value)


def toml_lines(nics: list[dict[str, Any]]) -> list[str]:
    out: list[str] = []
    for n in nics:
        fwd = cast("list[int]", n.get("forward", []))
        out.append(f"model={n.get('model', 'virtio-net-pci')} mac={n.get('mac', '-')} "
                   f"link={n.get('link', 'up')} netdev={n.get('netdev', 'user')} "
                   f"forward={','.join(str(p) for p in fwd) or '-'} rom={rom_of(n.get('rom'))}")
    return out


# The -device properties a boot's NIC may set: any other (a PCI address, a
# speed) is a difference the class does not have, kept in the line.
DEVICE_KEYS = ("netdev", "mac", "x-link-down", "romfile")


def booted_lines(args: list[str]) -> list[str]:
    """One line per -device, its -netdev found by id. ValueError for a
    wiring the class could not be: a -netdev no device uses, two devices on
    one -netdev, two hubports on one hub, an argument that is no NIC's."""
    devices: list[str] = []
    netdevs: dict[str, str] = {}
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("-device", "-netdev") and i + 1 < len(args):
            v = args[i + 1]
            if a == "-device":
                devices.append(v)
            else:
                ident = next((p[3:] for p in v.split(",") if p.startswith("id=")), "")
                netdevs[ident.replace(HOSTFWD, "")] = v
            i += 2
            continue
        if a == "-nic" and i + 1 < len(args) and args[i + 1] == "none":
            i += 2
            continue
        raise ValueError(f"an argument the boot's NIC set should not have: {a}")
    out: list[str] = []
    used: list[str] = []
    hubs: list[str] = []
    for d in devices:
        parts = d.split(",")
        model = parts[0]
        opts: dict[str, str] = {}
        for p in parts[1:]:
            k, _, v = p.partition("=")
            opts[k] = v
        ident = opts.get("netdev", "")
        if ident in used:
            raise ValueError(f"two devices on netdev {ident}")
        used.append(ident)
        nd = netdevs.get(ident, "")
        fwd = "22" if HOSTFWD in nd else "-"
        nparts: list[str] = []
        for p in nd.replace(HOSTFWD, "").split(","):
            if p.startswith("hubid="):
                if p in hubs:
                    raise ValueError(f"two hubports on one hub ({p})")
                hubs.append(p)
            elif p and not p.startswith("id="):
                nparts.append(p)
        extra = ",".join(f"{k}={v}" for k, v in opts.items() if k not in DEVICE_KEYS)
        out.append(f"model={model} mac={opts.get('mac', '-')} "
                   f"link={'down' if opts.get('x-link-down') == 'on' else 'up'} "
                   f"netdev={','.join(nparts) or '-'} forward={fwd} "
                   f"rom={rom_of(opts.get('romfile'))}" + (f" extra={extra}" if extra else ""))
    unused = sorted(set(netdevs) - set(used))
    if unused:
        raise ValueError(f"a -netdev no device uses: {', '.join(unused)}")
    return out


def main(argv: list[str]) -> int:
    if len(argv) < 4 or argv[3] != "--":
        print((__doc__ or "usage: sshd_pool_nics.py TOML ARCH CLASS -- ARGS...").split("\n\n", 1)[0],
              file=sys.stderr)
        return 2
    toml, arch, name = Path(argv[0]), argv[1], argv[2]
    try:
        doc = tomllib.loads(toml.read_text(encoding="utf-8"))
        want = toml_lines(class_nics(doc, name, arch))
        got = booted_lines(argv[4:])
    except (OSError, tomllib.TOMLDecodeError, KeyError, ValueError) as e:
        print(f"sshd_pool_nics: {name}/{arch}: {e}", file=sys.stderr)
        return 2
    if want == got:
        return 0
    print(f"{name}/{arch}: the class's NICs are not the boot's")
    print("  class:\n" + "\n".join(f"    {x}" for x in want))
    print("  boot:\n" + "\n".join(f"    {x}" for x in got))
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
