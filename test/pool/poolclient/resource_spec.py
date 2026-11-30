"""resource_spec.py -- the CTest resource spec of a tree's guest classes:
`python3 -m poolclient resource-spec --tree T`, and the check of one a
service sends (`--socket S`, shape_error).

CTest is the pool's allocator (design doc §6): the spec gives each class
and arch a resource type, `guest_<class>_<arch>`, with the class's slots;
a pooled test asks for one (RESOURCE_GROUPS "guest_standard_x64:1") and
CTest never runs more of them at once than the pool will keep. The format
is CTest's own, version 1.0.
"""
from __future__ import annotations

import re
from typing import cast

from poolclient.classes import ARCHES, ClassSet

ARCH_SUFFIX = {"X64": "x64", "AARCH64": "aa64"}
assert set(ARCH_SUFFIX) == set(ARCHES), "a new arch needs its CTest resource suffix"
_NOT_CTEST = re.compile(r"[^a-z0-9_]")     # CTest resource types: [a-z_][a-z0-9_]*


class SpecError(ValueError):
    """The spec cannot be written for these classes."""


def resource_type(class_name: str, arch: str) -> str:
    """The CTest resource type of @class_name on @arch."""
    return f"guest_{_NOT_CTEST.sub('_', class_name.lower())}_{ARCH_SUFFIX[arch]}"


def spec(classes: ClassSet) -> dict[str, object]:
    """The resource spec (CTest format 1.0) of @classes. Raises SpecError
    when two classes would share a resource type."""
    types: dict[str, list[dict[str, object]]] = {}
    owner: dict[str, str] = {}
    for name in sorted(classes.names()):
        k = classes.get(name)
        for arch in k.arches:
            rt = resource_type(name, arch)
            if rt in owner:
                raise SpecError(f"{classes.source}: classes {owner[rt]} and {name} both become "
                                f"CTest resource {rt}")
            owner[rt] = name
            types[rt] = [{"id": "0", "slots": k.slots}]
    return {"version": {"major": 1, "minor": 0}, "local": [types]}


def shape_error(spec_obj: object) -> str | None:
    """Why @spec_obj is not a resource spec CTest's version 1 reads -- a
    `version` of major 1, and `local` a list of ONE object whose every value
    is a list of {"id": string, "slots": count} -- or None when it is. For a
    spec a service sent (`poolclient resource-spec --socket`), which this tree
    did not compute."""
    if spec_obj is None:
        return "no spec in the reply"
    if not isinstance(spec_obj, dict):
        return f"not a JSON object: {spec_obj!r}"
    d = cast("dict[str, object]", spec_obj)
    version = d.get("version")
    if not (isinstance(version, dict) and _is_count(cast("dict[str, object]", version).get("major"))
            and cast("dict[str, object]", version).get("major") == 1):
        return f"its version is not major 1: {version!r}"
    local = d.get("local")
    if not (isinstance(local, list) and len(cast("list[object]", local)) == 1
            and isinstance(cast("list[object]", local)[0], dict)):
        return "its local is not a list of one object"
    for rtype, slots in cast("dict[str, object]", cast("list[object]", local)[0]).items():
        if not (isinstance(slots, list) and all(
                isinstance(e, dict) and isinstance(cast("dict[str, object]", e).get("id"), str)
                and _is_count(cast("dict[str, object]", e).get("slots"))
                for e in cast("list[object]", slots))):
            return f'{rtype}: not a list of {{"id": string, "slots": count}}'
    return None


def _is_count(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0
