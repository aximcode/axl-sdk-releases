"""`python3 -m poolclient` -- the two queries the CTest registration makes of
the pool service (cmake/AxlIntegrationTests.cmake.in), on every ctest load:

  code           the code identity the service runs (a run keys its pooled
                 tests on it, and holds each lease to it)
  resource-spec  the CTest resource spec of a tree's classes: the service's
                 when it answers, else computed from test/pool/classes.toml

They speak the pool's wire (protocol 2) rather than run its CLI: they need no
binary, so a host with no pool still registers, and reads "no service". The
pool's own command line is axlvmpool's (scripts/axl-common.sh axl_pool_cli).

Exit status: code: 0 printed; 1 no service; 3 the service reports no code
identity; 2 a usage error. resource-spec: 0 printed; 1 when it cannot be.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import cast

from poolclient.classes import CLASSES_FILE, ClassError, load
from poolclient.client import PoolClient, PoolError, find_tree
from poolclient.defaults import default_socket
from poolclient.resource_spec import SpecError, shape_error, spec

EXIT_NO_CODE = 3                # code: the service answered, but reports no code identity
# resource-spec --socket: a CTest registration waits on this every time it is
# read, so a listener that accepts and never answers costs 2 s, not ten.
RESOURCE_SPEC_TIMEOUT_S = 2.0
# ...and when the pool was ASKED for (--asked: AXL_IT_POOL=1 or a socket, as
# verify.sh's pooled trees and run-integration.sh --pool are): there silence
# fails the run's pool check, so a loaded box's slow answer must not -- 15 s.
RESOURCE_SPEC_ASKED_TIMEOUT_S = 15.0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="poolclient", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    cd = sub.add_parser("code", help="print the code identity the service runs")
    cd.add_argument("--socket", default=None, help="the service's socket")
    rs = sub.add_parser("resource-spec", help="print the CTest resource spec of a tree's classes")
    rs.add_argument("--tree", help="the tree (default: the one around the current directory)")
    rs.add_argument("--socket", help="ask the service on this socket first; computed from the "
                    "tree's classes.toml when none answers or it has no resource-spec op")
    rs.add_argument("--asked", action="store_true",
                    help="the pool was asked for (AXL_IT_POOL=1 or a socket): a service that is "
                         "there but does not answer in time is a failure, not a fallback")
    rs.add_argument("--timeout", type=float, default=None,
                    help=f"seconds to wait for the service's answer (default "
                         f"{RESOURCE_SPEC_TIMEOUT_S:g}, or {RESOURCE_SPEC_ASKED_TIMEOUT_S:g} with --asked)")
    ns = ap.parse_args(argv)
    if ns.command == "code":
        if ns.socket is None:
            try:
                ns.socket = str(default_socket())
            except ValueError as e:
                print(f"poolclient: {e}", file=sys.stderr)
                return 2
        return _code(Path(ns.socket))
    return _resource_spec(ap, ns)


def _code(sock: Path) -> int:
    """The service's code identity alone on stdout -- what a run asks ONCE
    (cmake/AxlIntegrationTests.cmake.in) and keys its pooled tests on."""
    try:
        with PoolClient(sock, timeout=5.0) as pc:
            if not pc.code:
                print(f"poolclient code: the service on {sock} reports no code identity "
                      "(it predates it: restart it)", file=sys.stderr)
                return EXIT_NO_CODE
            print(pc.code)
            return 0
    except (OSError, PoolError, ValueError) as e:
        print(f"poolclient code: no pool service on {sock}: {e}", file=sys.stderr)
        return 1


def _resource_spec(ap: argparse.ArgumentParser, ns: argparse.Namespace) -> int:
    tree = Path(ns.tree).resolve() if ns.tree else find_tree(Path.cwd())
    if tree is None:
        ap.error("resource-spec: no --tree, and no test/pool/classes.toml above the current directory")
    if ns.socket:
        limit = cast("float | None", ns.timeout)
        if limit is None:
            limit = RESOURCE_SPEC_ASKED_TIMEOUT_S if ns.asked else RESOURCE_SPEC_TIMEOUT_S
        asked = _service_spec(Path(ns.socket), tree, ns.asked, limit)
        if asked is not None:
            return asked
    path = tree / CLASSES_FILE
    if not path.is_file():
        print(f"poolclient resource-spec: {tree} has no test/pool/classes.toml", file=sys.stderr)
        return 1
    try:
        print(json.dumps(spec(load(path)), indent=2, sort_keys=True))
    except (ClassError, SpecError, OSError) as e:
        print(f"poolclient resource-spec: {e}", file=sys.stderr)
        return 1
    return 0


def _service_spec(sock: Path, tree: Path, asked: bool, limit: float) -> int | None:
    """`resource-spec --socket`: the service's spec for @tree, printed (0);
    1 when it refused, or sent one CTest cannot read; None -- computed from
    classes.toml instead, said on stderr -- when no service answers (no
    socket, the connection refused or reset, a listener that hangs up or
    stays silent past @limit seconds: a run may have no pool, and
    systemd keeps a failed service's socket listening) or it predates the
    op (unknown-op). @asked (the pool was asked for): silence after the
    connect is 1 instead -- a slow service must not quietly lose its own
    classes."""
    who = "poolclient resource-spec"
    try:
        with PoolClient(sock, timeout=limit) as pc:
            got = pc.resource_spec(tree)
    except TimeoutError:
        # Connected (a UNIX connect does not wait), then no answer in time.
        late = f"{who}: the service on {sock} did not answer within {limit:g} s"
        if asked:
            print(late, file=sys.stderr)
            return 1
        print(f"{late}: computed from classes.toml", file=sys.stderr)
        return None
    except (FileNotFoundError, ConnectionError) as e:
        print(f"{who}: no service on {sock} ({e}): computed from classes.toml", file=sys.stderr)
        return None
    except PoolError as e:
        if e.code == "eof":           # a listener with no service behind it
            print(f"{who}: no service on {sock} ({e}): computed from classes.toml", file=sys.stderr)
            return None
        if e.code == "unknown-op":
            print(f"{who}: the service on {sock} has no resource-spec op (unknown-op): computed "
                  "from classes.toml", file=sys.stderr)
            return None
        print(f"{who}: the service on {sock} refused it: {e}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as e:
        print(f"{who}: the service on {sock} could not be asked: {e}", file=sys.stderr)
        return 1
    why = shape_error(got)
    if why is not None:
        print(f"{who}: the service on {sock} answered a malformed spec: {why}", file=sys.stderr)
        return 1
    print(json.dumps(got, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
