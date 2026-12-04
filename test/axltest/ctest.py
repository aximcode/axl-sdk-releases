"""ctest.py -- the CTest registration of the collected pytest tests.

`pytest --collect-only --axl-emit-ctest FILE --axl-arch ARCH` writes CMake
that cmake/AxlPytest.cmake includes at ctest time -- discovery the way
gtest_discover_tests does it, with the test's own markers turned into each
CTest test's LABELS, COST and pool class (which pytest-cmake cannot: its
options apply to every test of a call). Two forms
(docs/AXL-Pytest-Test-Framework-Design.md §6):

  pytest.<file>              BUNDLED: every test of the file, one lease
                             (--axl-bundle). Labels integration, pytest,
                             bundle, bundle:<module>, and the file's
                             requirements -- what a full suite run selects
                             (-L integration).
  pytest.<file>::<test>      ONE test, its own lease. Labels pytest, case,
                             module:<module>, its requirements and its own
                             labels (tool:grep) -- what a selection by name or
                             label runs (-R, -L module:tools, -L tool:grep).
                             Not `integration`, so a full run does not run
                             every test twice.

A file of module `harness` (the framework's own tests) is registered bundled
only (--axl-bundle, never retried), labelled pytest and selftest -- not
integration.

Each test is appended to AXL_PYTEST_ALL, its est (the est() marker, else
DEFAULT_EST; a bundle's is its tests' sum) to AXL_PYTEST_COST as NAME=SECONDS
-- COST only until ctest has measured it, as the bash registration does --
and a pooled one to AXL_PYTEST_GUEST as NAME=CLASS[,CLASS...] (a bundle: every class
its tests name); AxlPytest.cmake gives them the properties
that are the run's (timeout, environment, pool slots, fixtures). The command
is ${AXL_PYTEST_CMD} (the interpreter, pytest and the run's options), so this
output names nothing of the host. Every builds() goal is listed in
AXL_PYTEST_BUILDS for the pytest.prep fixture.
"""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from axltest.plugin import arch_label, ctest_name, item_arches, item_module, marker_args, rel_file

DEFAULT_EST = 2               # one test on its own lease (§7: ~1-2 s)
HARNESS = "harness"


class EmitError(Exception):
    """A file that cannot be registered as written."""


def _b(s: str) -> str:
    """@s as a CMake bracket argument (no character needs escaping)."""
    eq = "=="
    while f"]{eq}]" in s:
        eq += "="
    return f"[{eq}[{s}]{eq}]"


def _requirements(items: Sequence[pytest.Item]) -> list[str]:
    """The labels @items' requirements give (in the bash registration's
    order: arch, local-only, needs, guest), then sdk."""
    labels = [f"arch:{arch_label(a for it in items for a in item_arches(it))}"]
    if any(it.get_closest_marker("local_only") is not None for it in items):
        labels.append("local-only")
    needs = sorted({str(n) for it in items for n in marker_args(it, "needs")})
    labels += [f"needs:{n}" for n in needs]
    guests = sorted({str(marker_args(it, "guest")[0]) for it in items if marker_args(it, "guest")})
    labels += [f"guest:{g}" for g in guests]
    if any(it.get_closest_marker("sdk") is not None for it in items):
        labels.append("sdk")   # what selects it on an SDK-side change (affected.sdk_changes)
    return labels


def case_labels(item: pytest.Item) -> list[str]:
    """The CTest labels of @item's own (per-test) registration -- also what
    `pytest --axl-label` selects by, so the two cannot disagree."""
    own = [str(lb) for m in item.iter_markers("labels") for lb in m.args]
    labels = ["pytest", "case", f"module:{item_module(item)}", *_requirements([item])]
    return labels + [lb for lb in dict.fromkeys(own) if lb not in labels]


def _est(item: pytest.Item) -> int:
    e = marker_args(item, "est")
    return int(str(e[0])) if e else DEFAULT_EST


def _guest(item: pytest.Item) -> str | None:
    g = marker_args(item, "guest")
    return str(g[0]) if g else None


def _register(name: str, args: list[str], labels: list[str], cost: int, guest: str | None) -> list[str]:
    out = [f"add_test({_b(name)} ${{AXL_PYTEST_CMD}} {' '.join(_b(a) for a in args)})",
           f"set_tests_properties({_b(name)} PROPERTIES LABELS {_b(';'.join(labels))})",
           f"list(APPEND AXL_PYTEST_ALL {_b(name)})",
           f"list(APPEND AXL_PYTEST_COST {_b(f'{name}={cost}')})"]
    if guest is not None:
        out.append(f"list(APPEND AXL_PYTEST_GUEST {_b(f'{name}={guest}')})")
    return out


def emit(items: Sequence[pytest.Item], root: Path, arch: str) -> str:
    """The registration of @items (collected under @root, for @arch) as CMake."""
    files: dict[str, list[pytest.Item]] = {}
    for it in items:
        files.setdefault(rel_file(it.path), []).append(it)
    out = [f"# axltest's CTest registration for {arch} (test/axltest/ctest.py)."]
    builds = sorted({str(g) for it in items for g in marker_args(it, "builds")})
    for file, its in files.items():
        mod = item_module(its[0])
        # Bundled, a file holds one lease per class its tests name (plugin
        # Leases), so the bundle takes one slot of each.
        guests = sorted({g for it in its if (g := _guest(it)) is not None})
        if len({item_module(it) for it in its}) > 1:
            raise EmitError(f"{file}: names more than one module")
        cost = sum(_est(it) for it in its)
        guest = ",".join(guests) if guests else None
        if mod == HARNESS:
            # Never retried: a selftest that passes only the second time fails.
            # Bundled: one CTest test, so one result line under its name.
            out += _register(ctest_name(file), ["--axl-bundle", "--axl-retry=0", file],
                             ["pytest", "selftest"], cost, guest)
            continue
        out += _register(ctest_name(file), ["--axl-bundle", file],
                         ["integration", "pytest", "bundle", f"bundle:{mod}", *_requirements(its)],
                         cost, guest)
        for it in its:
            out += _register(ctest_name(it.nodeid), [it.nodeid], case_labels(it), _est(it), _guest(it))
    out += [f"list(APPEND AXL_PYTEST_BUILDS {_b(g)})" for g in builds]
    if any(it.get_closest_marker("sdk") is not None for it in items):
        out.append("set(AXL_PYTEST_SDK 1)")
    return "\n".join(out) + "\n"
