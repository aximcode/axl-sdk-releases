"""poolclient -- the test side of the guest pool's wire (protocol 2): the
client library axltest leases through, and the two queries the CTest
registration makes (`code`, `resource-spec`, __main__.py).

What is left of the retired Python service's client (test/pool/axlpool,
deleted at the P7 cutover to axlvmpool): its own CLI is axlvmpool's now.
PoolClient is synchronous and one request at a time: what a test or a
script needs. Every error the service answers is raised as PoolError(code,
detail, reason); a service that closes the connection is PoolError("eof").
Socket errors (no service, a timeout) are OSError.
"""
from __future__ import annotations

import itertools
import json
import os
import socket
from collections.abc import Mapping
from pathlib import Path
from types import TracebackType
from typing import Any, cast

from poolclient import classes
from poolclient.classes import CLASSES_FILE
from poolclient.defaults import default_socket

CLIENT_NAME = "poolclient/1"
PROTOCOL_VERSION = 2            # 2: hello's `agents` per arch (1 had one `agent`)
LEASE_REPLY_SLACK_S = 30.0     # a lease's answer may come this long after its own timeout


class PoolError(Exception):
    """An error the service answered (its `error` code), or "eof"."""

    def __init__(self, code: str, detail: str, reason: str = "") -> None:
        super().__init__(f"{code}{f' ({reason})' if reason else ''}: {detail}")
        self.code = code
        self.detail = detail
        self.reason = reason


class PoolClient:
    """One connection to the service, `hello` done. A context manager."""

    def __init__(self, sock: Path | None = None, *, client: str = CLIENT_NAME,
                 timeout: float = 10.0) -> None:
        self.sock = sock if sock is not None else default_socket()
        self._timeout = timeout
        self._s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._s.settimeout(timeout)
        self._buf = b""
        self._ids = itertools.count(1)
        try:
            self._s.connect(str(self.sock))
            # No `events`: this client reads none, so it asks for none (the
            # service sends unasked events only to a client that names them).
            hello = self._call({"op": "hello", "version": PROTOCOL_VERSION, "client": client})
        except BaseException:
            self._s.close()
            raise
        self.instance = str(hello.get("instance", ""))
        # The code the service runs (service.py `code_identity`); "" from a
        # service older than it.
        self.code = str(hello.get("code", ""))
        self.agents = cast("dict[str, dict[str, Any]]", hello.get("agents", {}))
        # The service's state directory: where its guests' paths are (`top`
        # tells its own boots from other pools' QEMUs by it); "" when unsaid.
        self.root = str(hello.get("root", ""))

    def __enter__(self) -> PoolClient:
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                 tb: TracebackType | None) -> None:
        self.close()

    def close(self) -> None:
        self._s.close()

    def fileno(self) -> int:
        return self._s.fileno()

    def lease(self, tree: Path, class_name: str, arch: str, *, timeout: float = 300.0,
              booted_after: float | None = None, agent: str = "service",
              traceparent: str | None = None, holder: str = "",
              est: float | None = None) -> dict[str, Any]:
        """A lease's wire fields (id, token, env, ...). PoolError on a miss."""
        req: dict[str, object] = {"op": "lease", "tree": str(tree.resolve()), "class": class_name,
                                  "arch": arch, "timeout": timeout, "agent": agent}
        if booted_after is not None:
            req["booted_after"] = booted_after
        if traceparent is not None:
            req["traceparent"] = traceparent
        if holder:
            req["holder"] = holder
        if est is not None:
            req["est"] = est
        resp = self._call(req, wait=timeout + LEASE_REPLY_SLACK_S)
        lease = cast("dict[str, Any]", resp.get("lease", {}))
        if not isinstance(lease.get("env"), dict):
            raise PoolError("bad-reply", "a lease without its env (a service older than this client?)")
        lease["trace_id"] = resp.get("trace_id", lease.get("trace_id", ""))
        return lease

    def release(self, lease: dict[str, Any], *, keep_files: bool = False) -> dict[str, Any]:
        """The release result: outcome, cause, loss, detail, kept, kept_mount
        (a mount class's kept files: a path, or None; axlvmpool item 119)."""
        resp = self._call({"op": "release", "lease": lease["id"], "token": lease["token"],
                           "keep_files": keep_files}, wait=LEASE_REPLY_SLACK_S * 4)
        return cast("dict[str, Any]", resp.get("result", {}))

    def restore(self, lease_id: str, restore_token: str, *, wait: float = LEASE_REPLY_SLACK_S * 2) -> int:
        """A held lease's guest back to clean (service.py `restore`); the
        milliseconds it took, waiting at most @wait seconds for the answer.
        PoolError when refused or failed."""
        resp = self._call({"op": "restore", "lease": lease_id, "restore_token": restore_token},
                          wait=wait)
        return int(cast("dict[str, Any]", resp.get("result", {})).get("duration_ms", 0))

    def resource_spec(self, tree: Path) -> object:
        """The service's CTest resource spec for @tree's guests (`resource-spec`,
        docs/AXL-Test-Phase2-Design.md §4.5.4): its `spec` as sent, None
        when the reply has none; unchecked (resource_spec.shape_error).
        PoolError("unknown-op") from a service older than the op."""
        resp = self._call({"op": "resource-spec", "tree": str(tree.resolve())})
        return cast("object", resp.get("spec"))

    def class_keys(self, tree: Path, arch: str, agent: str = "service",
                   wait: float = LEASE_REPLY_SLACK_S) -> dict[str, str]:
        """{class: key} a lease of each of @tree's classes with @arch would
        use now (service.py class-keys). @wait: a key not cached yet is a
        dry run, which can be a build. PoolError when refused."""
        resp = self._call({"op": "class-keys", "tree": str(tree.resolve()), "arch": arch,
                           "agent": agent}, wait=wait)
        keys: object = resp.get("keys")
        if not isinstance(keys, dict) or not all(
                isinstance(k, str) and isinstance(v, str) and v
                for k, v in cast("dict[object, object]", keys).items()):
            raise ValueError(f"the class-keys reply's keys is not a map of class to key: {keys!r}")
        return cast("dict[str, str]", keys)

    def _call(self, req: dict[str, object], wait: float | None = None) -> dict[str, Any]:
        rid = str(next(self._ids))
        self._s.settimeout(wait if wait is not None else self._timeout)
        self._s.sendall(json.dumps({**req, "id": rid}).encode() + b"\n")
        while True:
            resp = self._recv()
            if resp.get("id") == rid:
                break
            if resp.get("id") is None and not resp.get("ok"):
                break                    # an error about the connection itself (a refused peer)
            # Else: a late answer to a call that timed out, or an unasked
            # event -- not ours.
        if not resp.get("ok"):
            raise PoolError(str(resp.get("error", "")), str(resp.get("detail", "")),
                            str(resp.get("reason", "")))
        return resp

    def _recv(self) -> dict[str, Any]:
        while b"\n" not in self._buf:
            chunk = self._s.recv(65536)
            if not chunk:
                raise PoolError("eof", "the service closed the connection")
            self._buf += chunk
        line, self._buf = self._buf.split(b"\n", 1)
        try:
            resp: object = json.loads(line)
        except ValueError:
            resp = None
        if not isinstance(resp, dict):
            raise PoolError("bad-reply", f"not a JSON object: {line[:200]!r}")
        return cast("dict[str, Any]", resp)



def find_tree(start: Path) -> Path | None:
    """The nearest directory at or above @start with test/pool/classes.toml."""
    for d in (start.resolve(), *start.resolve().parents):
        if (d / CLASSES_FILE).is_file():
            return d
    return None


# THE GUEST-USED MARK: a file only the host can reach -- a lease client (the
# pool's CLI `lease`, or axltest) creates it in a private directory of its own for each lease and names it
# in AXL_POOL_USED_MARK_FILE (never in the lease's share, where the guest
# could delete it). Its name ends with the lease's id (`guest-used.<lease>`),
# so a mark inherited into ANOTHER lease (an inner lease client that keeps
# the variable) is never taken for that lease's: every reader treats a mark
# that does not name AXL_POOL_LEASE as "used", and no setter touches it.
# Absent means the guest is as the pool granted it: clean, for a
# `reset = "snapshot"` class (pool.py Start: restored, cold and booted all
# hand out the clean snapshot); for any other class, or one whose class
# could not be read, the lease starts with the mark already set. Every
# command that can change the guest sets it BEFORE it acts (exec, console,
# type, qmp inside a lease). A restore takes it aside first
# (`<mark>.restoring`, take_mark) and drops it AFTER it succeeds (put_mark),
# so a command that sets it again during the restore leaves a fresh mark
# that stays; a failed restore puts it back. run-qemu.sh's pooled mode
# restores only a guest whose mark (or one taken aside) is there, or whose
# lease names no mark of its own (another lease client: it restores every
# time, as before the mark). A stale mark costs a restore; a missing one
# would run a test on a used guest, so every setter refuses to act when it
# cannot write it. The bash side: scripts/axl-common.sh axl_pool_guest_used /
# axl_pool_mark_used.
USED_MARK_ENV = "AXL_POOL_USED_MARK_FILE"
USED_MARK_NAME = "guest-used"


def _own_mark() -> Path | None:
    """The lease's own mark file, or None: no mark named, or one that is not
    this lease's (AXL_POOL_LEASE)."""
    mark = os.environ.get(USED_MARK_ENV, "")
    lease = os.environ.get("AXL_POOL_LEASE", "")
    if not mark or not lease or Path(mark).name != f"{USED_MARK_NAME}.{lease}":
        return None
    return Path(mark)


def mark_guest_used() -> None:
    """Set the lease's guest-used mark (none of its own: nothing to set --
    every reader then takes the guest as used). OSError when it cannot be
    written: the caller must not go on to change a guest it could not mark."""
    mark = _own_mark()
    if mark is not None:
        mark.touch()


def take_mark(mark: Path | None = None) -> Path | None:
    """Before a restore: the lease's mark (@mark, else this process's own,
    from the environment) moved aside (`<mark>.restoring`), its new path
    returned -- None when there is none to take, or it cannot be moved (then
    nothing is cleared: a stale mark is the safe side)."""
    if mark is None:
        mark = _own_mark()
    if mark is None:
        return None
    aside = mark.with_name(mark.name + ".restoring")
    try:
        mark.rename(aside)
    except OSError:
        return None
    return aside


def put_mark(aside: Path | None, restored: bool) -> None:
    """After a restore: the mark @aside (take_mark) dropped when @restored,
    else put back -- unless a command set a fresh one meanwhile, which then
    stands for both. OSError when the file cannot be moved or removed."""
    if aside is None:
        return
    mark = aside.with_name(aside.name.removesuffix(".restoring"))
    if restored or mark.exists():
        aside.unlink(missing_ok=True)
    else:
        aside.rename(mark)


def lease_mark_file(mark_dir: Path, lease_id: str, reset: str | None) -> Path:
    """The new lease's mark file in @mark_dir, named for @lease_id, already
    set unless the class resets by snapshot (@reset None: its class could
    not be read)."""
    mark = mark_dir / f"{USED_MARK_NAME}.{lease_id}"
    if reset != "snapshot":
        mark.touch()
    return mark


def class_env(tree: Path, class_name: str, arch: str) -> tuple[dict[str, str], str | None, str | None]:
    """What a lease client adds to a lease's environment from @tree's classes
    file: AXL_POOL_CLASS_ARGS (the class's run-qemu.sh options for @arch, one
    per line) and AXL_POOL_AGENT_LATENCY; then the class's reset, and why
    they could not be read (None when they were). Unreadable, the variables
    are absent -- every run-qemu.sh call then boots, saying so."""
    try:
        cs = classes.load(tree / CLASSES_FILE)
        cls = cs.get(class_name)
        return ({"AXL_POOL_CLASS_ARGS": "\n".join(cs.machine_args(class_name, arch)),
                 "AXL_POOL_AGENT_LATENCY": cls.agent_latency}, cls.reset, None)
    except (OSError, classes.ClassError) as e:
        return {}, None, str(e)


def class_env_for(lease: Mapping[str, Any], tree: Path, class_name: str,
                  arch: str) -> tuple[dict[str, str], str | None, str | None]:
    """class_env, preferring what the lease reply says of its class
    (docs/AXL-Test-Phase2-Design.md §4.5.3): `class_args` (a list of
    strings: AXL_POOL_CLASS_ARGS, one per line, an empty list set and EMPTY),
    `agent_latency` and `reset` (strings, as classes.toml spells them) are
    used as given when present -- a class only the service defines is in no
    classes.toml -- and each one absent comes from @tree's classes file, as
    class_env reads it. A field present with the wrong type is
    PoolError("bad-reply"), never a silent fallback. Returns the variables,
    the reset (None when neither said), and why the classes file could not
    be read, naming the fields the reply lacked (None when it was read, or
    was not needed). A null is the wrong type too: a service that knows the
    class sends all three, one that does not sends none, so a null is a
    service defect to name, not an unknown to guess around."""
    env: dict[str, str] = {}
    reset: str | None = None
    if "class_args" in lease:
        args: object = lease["class_args"]
        if not isinstance(args, list) or not all(isinstance(a, str) for a in cast("list[object]", args)):
            raise PoolError("bad-reply", f"the lease's class_args is not a list of strings: {args!r}")
        env["AXL_POOL_CLASS_ARGS"] = "\n".join(cast("list[str]", args))
    for key, var in (("agent_latency", "AXL_POOL_AGENT_LATENCY"), ("reset", "")):
        if key not in lease:
            continue
        value: object = lease[key]
        if not isinstance(value, str):
            raise PoolError("bad-reply", f"the lease's {key} is not a string: {value!r}")
        if var:
            env[var] = value
        else:
            reset = value
    if "class_args" in lease and "agent_latency" in lease and "reset" in lease:
        return env, reset, None
    fenv, freset, why = class_env(tree, class_name, arch)
    for var, value in fenv.items():
        env.setdefault(var, value)
    if why is not None:
        missing = [k for k in ("class_args", "agent_latency", "reset") if k not in lease]
        names = (", ".join(missing[:-1]) + " or " + missing[-1]) if len(missing) > 1 else missing[0]
        why = f"the lease reply has no {names}, and the classes file could not be read: {why}"
    return env, (reset if "reset" in lease else freset), why
