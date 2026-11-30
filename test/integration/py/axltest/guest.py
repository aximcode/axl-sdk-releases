"""guest.py -- one leased pool guest, driven from Python.

A Guest is a lease (axlpool's PoolClient) plus ONE Transport to the guest
(axltest.transport: the HTTP agent today, a qemu-ga channel later): files
go into the guest's working directory, Shell lines run there, and each line
comes back as a Run (axltest.run) -- its status (the value the Shell leaves
in %lasterror%), its captured stdout and stderr, what reached the serial
console meanwhile, and the AXL_APP leak verdict it printed. A test sees
Guest and Run only, so a new transport changes no test.

No bash, run-qemu.sh or staging script stands between a test and the guest:
that per-process cost was most of a bash per-case run
(docs/AXL-Pytest-Test-Framework-Design.md, the measurements).

THE GUEST-USED MARK (test/pool/poolclient/client.py, "THE GUEST-USED MARK"):
this class is a lease client, as `axlvmpool lease` is, so it keeps the mark the
same way -- a host-only file in a private directory, named for the lease,
created set unless the class resets by snapshot (lease_mark_file), set BEFORE
every line that can change the guest (entering the working directory, and
run()), taken aside around a restore and dropped only when the restore
succeeded (put_mark). `env` names it in AXL_POOL_USED_MARK_FILE, so a
subprocess a test starts on this lease (run-qemu.sh, `axlpool exec`) reads
and keeps the same mark.
"""
from __future__ import annotations

import hashlib
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from poolclient.client import (USED_MARK_ENV, PoolClient, PoolError, class_env_for,
                               lease_mark_file, put_mark, take_mark)

from axltest import cache
from axltest.run import GuestError, Run
from axltest.transport import Transport, transport_for

OBSERVE_ENV = "AXL_STAGE_OBSERVE"   # scripts/axl-common.sh axl_observe_staged appends here
UNOBSERVABLE = "UNOBSERVABLE "      # its line for what it could not hash (observed-images.py)
LEASE_TIMEOUT_S = 120.0       # the pool's wait for a guest (client.py DEFAULT_LEASE_TIMEOUT_S)
# Whose agent build a lease runs (`lease --agent`): the service's. The skip
# cache asks `class-keys` with the same one (plugin.py _pool_context), so its
# key names the machine the leases are.
LEASE_AGENT = "service"

__all__ = ["Guest", "GuestError", "LeaseTiming", "PoolMiss", "Run", "TransportFactory"]


class PoolMiss(Exception):
    """No guest: the service is absent, refused the lease, or went away. The
    pool's failure, never the test's own verdict. @no_service: no service
    answered at all (as against one that answered and gave no guest)."""

    def __init__(self, message: str, *, no_service: bool = False) -> None:
        super().__init__(message)
        self.no_service = no_service


@dataclass
class LeaseTiming:
    """What the lease cost, as this side measured it (the TIMING lines)."""

    guest: str = "?"
    start: str = "?"           # how the guest came to be clean: booted|restored|cold
    pool_start_ms: str = "?"   # the pool's own share of the grant
    lease_ms: int = 0          # connect + queue + grant
    enter_ms: int = 0          # entering the working directory (the HTTP agent: two lines)
    release_ms: int = 0
    outcome: str = "?"
    restores: int = 0
    lines: int = 0             # the test's own lines (not enter()'s)
    line_ms: int = 0


TransportFactory = Callable[[dict[str, str]], Transport]


@dataclass
class Guest:
    """A leased guest. lease() first; release() on every path (a context
    manager does both). @transport_factory picks the channel from the lease's
    environment (transport_for); a test never names one."""

    sock: Path
    tree: Path
    class_name: str
    arch: str
    holder: str = ""
    transport_factory: TransportFactory = transport_for
    timing: LeaseTiming = field(default_factory=LeaseTiming)
    # (sha256, working-directory path) of every file stage() was asked for on
    # this lease -- sent, or skipped as already there: what a test that ends
    # on the lease is credited with (the observed images, plugin.py RECORDS).
    staged: set[tuple[str, str]] = field(default_factory=lambda: cast("set[tuple[str, str]]", set()))
    # The code identity the service that granted the lease runs (its hello's
    # `code`; "" when it reports none): what the plugin holds each lease to
    # (docs/AXL-Test-Phase2-Design.md §4.4).
    code: str = ""
    # The agent's sha256 for this arch, as the service's hello names it ("":
    # unsaid) -- the guest-side half of the channel, in the skip cache's key.
    agent: str = ""
    # The class key of the guest the lease gave (AXL_POOL_CLASS_KEY; "":
    # unsaid): the plugin refuses to commit a node whose lease was another
    # machine than the run decided under.
    class_key: str = ""
    # What the skip cache keys (axltest.cache): ("staged", <source path>,
    # <sha256>) for each stage() and ("put", <dest>, <sha256>) for each put().
    inputs: set[tuple[str, str, str]] = field(
        default_factory=lambda: cast("set[tuple[str, str, str]]", set()))
    _pc: PoolClient | None = None
    _lease: dict[str, Any] | None = None
    _transport: Transport | None = None
    _mark_dir: tempfile.TemporaryDirectory[str] | None = None
    _mark: Path | None = None
    # Per working-directory name: the (size, mtime) last sent, and its sha256.
    _sent: dict[str, tuple[tuple[int, int], str]] = field(
        default_factory=lambda: cast("dict[str, tuple[tuple[int, int], str]]", {}))
    _entered: bool = False
    _class_env: dict[str, str] = field(default_factory=lambda: cast("dict[str, str]", {}))

    def __enter__(self) -> Guest:
        self.lease()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()

    # -- the lease ---------------------------------------------------------

    def lease(self) -> None:
        """Lease a guest. PoolMiss when the pool has none to give. The working
        directory is entered at the first run() (so a lease nothing ran on
        stays unmarked)."""
        t0 = time.monotonic()
        try:
            self._pc = PoolClient(self.sock)
        except (OSError, PoolError, ValueError) as e:
            raise PoolMiss(f"no pool service answers on {self.sock}: {e}", no_service=True) from None
        try:
            lease = self._pc.lease(self.tree, self.class_name, self.arch,
                                   timeout=LEASE_TIMEOUT_S, agent=LEASE_AGENT, holder=self.holder)
        except (OSError, PoolError, ValueError) as e:
            self._pc.close()
            self._pc = None
            raise PoolMiss(f"the pool on {self.sock} gave no {self.class_name}/{self.arch} "
                           f"guest: {e}") from None
        self.code = self._pc.code
        self.agent = str(self._pc.agents.get(self.arch, {}).get("sha256", ""))
        self.class_key = str(cast("dict[str, str]", lease.get("env", {})).get("AXL_POOL_CLASS_KEY", ""))
        tm = self.timing
        tm.lease_ms = int((time.monotonic() - t0) * 1000)
        tm.guest = str(lease.get("guest", "?"))
        tm.start = str(lease.get("start", "?"))
        tm.pool_start_ms = str(lease.get("start_ms", "?"))
        self._lease = lease
        # Writes into the share are stage()'s and put()'s; any other is not
        # keyed (the skip cache's audit hook makes the test uncacheable).
        cache.watch_share(str(cast("dict[str, str]", lease.get("env", {})).get("AXL_POOL_HOST_DIR", "")))
        try:
            self._make_mark()
            self.attach(self.transport_factory(cast("dict[str, str]", lease["env"])))
        except BaseException:
            self.release()
            raise

    def attach(self, transport: Transport) -> None:
        """Use @transport for this guest from now on (lease() attaches the
        lease's own; a test of the framework attaches a stand-in)."""
        if self._transport is not None:
            self._transport.close()
        self._transport = transport
        self._entered = False

    def release(self) -> None:
        """Hand the guest back. Safe to call twice, and after a failed lease."""
        if self._transport is not None:
            self._transport.close()
            self._transport = None
        if self._pc is not None and self._lease is not None:
            t0 = time.monotonic()
            try:
                res = self._pc.release(self._lease)
                self.timing.outcome = str(res.get("outcome", "?"))
            except (OSError, PoolError, ValueError) as e:
                self.timing.outcome = f"failed ({e})"
            self.timing.release_ms = int((time.monotonic() - t0) * 1000)
        if self._pc is not None:
            self._pc.close()
        self._pc = None
        self._lease = None
        if self._mark_dir is not None:
            self._mark_dir.cleanup()
            self._mark_dir = None
            self._mark = None

    @property
    def leased(self) -> bool:
        return self._lease is not None

    @property
    def used(self) -> bool:
        """Whether a line may have changed the guest since it was clean: its
        mark is set (or the lease names none, which every reader takes as used)."""
        return self._mark is None or self._mark.exists()

    @property
    def env(self) -> dict[str, str]:
        """What `axlvmpool lease` gives the command it runs (client.py
        _run_leased): the lease's environment (pool.py Lease.env),
        AXL_POOL_LEASE_MS, AXL_POOL_SOCKET, the class's run-qemu.sh options
        and agent latency (client.py class_env_for), and the guest-used mark --
        so a subprocess run on this lease (run-qemu.sh, `axlpool exec`) sees
        the lease as it would under `axlvmpool lease`."""
        env = dict(cast("dict[str, str]", self._held()["env"]))
        env["AXL_POOL_LEASE_MS"] = str(self.timing.lease_ms)
        env["AXL_POOL_SOCKET"] = str(self.sock)
        env.update(self._class_env)
        if self._mark is not None:
            env[USED_MARK_ENV] = str(self._mark)
        if self._mark_dir is not None:
            # What a subprocess stages on this lease (run-qemu.sh's
            # axl_observe_staged) is observed too (observed()).
            env[OBSERVE_ENV] = str(self._observe_file())
        return env

    @property
    def class_text(self) -> str:
        """The class this lease is, as the skip cache keys it: its name, then
        the class environment the lease gave (sorted VAR=value lines)."""
        return "\n".join([self.class_name, *sorted(f"{k}={v}" for k, v in self._class_env.items())])

    def subprocess_staged(self) -> set[tuple[str, str]]:
        """What a subprocess staged on this lease (observed() beyond `staged`):
        known by sha256 and destination only, so not re-hashable by the cache."""
        return self.observed() - self.staged

    def _observe_file(self) -> Path:
        assert self._mark_dir is not None
        return Path(self._mark_dir.name) / "staged.observe"

    def observed(self) -> set[tuple[str, str]]:
        """Everything staged on this lease so far: `staged`, plus what a
        subprocess given `env` recorded (`<sha256>  <path>`, or
        (UNOBSERVABLE, <path>) for one it could not see whole)."""
        out = set(self.staged)
        if self._mark_dir is None:
            return out
        try:
            text = self._observe_file().read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            return out
        for ln in text.splitlines():
            if ln.startswith(UNOBSERVABLE):
                out.add((UNOBSERVABLE.rstrip(), ln[len(UNOBSERVABLE):]))
            elif "  " in ln:
                sha, path = ln.split("  ", 1)
                out.add((sha, path))
        return out

    def _held(self) -> dict[str, Any]:
        if self._lease is None:
            raise GuestError("no lease held")
        return self._lease

    def _channel(self) -> Transport:
        if self._transport is None:
            raise GuestError("no channel to the guest (not leased)")
        return self._transport

    def _make_mark(self) -> None:
        # The class's fields from the lease reply when the service sends them,
        # else classes.toml (class_env_for). Neither said, reset is None: the
        # mark starts set (a stale mark costs a restore; a missing one would
        # run a test on a used guest). A field of the wrong type is no guest.
        try:
            self._class_env, reset, _why = class_env_for(self._held(), self.tree, self.class_name,
                                                         self.arch)
        except PoolError as e:
            raise PoolMiss(f"the pool on {self.sock} sent a malformed lease: {e}") from None
        self._mark_dir = tempfile.TemporaryDirectory(prefix="axltest-mark.")
        lease_id = str(self._held()["env"]["AXL_POOL_LEASE"])
        self._mark = lease_mark_file(Path(self._mark_dir.name), lease_id, reset)

    def _mark_used(self) -> None:
        # Set BEFORE the guest changes. A mark that cannot be written must stop
        # the line: a later restore decision would read the guest as clean.
        if self._mark is not None:
            self._mark.touch()

    # -- files -------------------------------------------------------------

    def stage(self, src: Path, dest: str | None = None) -> None:
        """Copy @src into the working directory as @dest (default: its name;
        `/` makes directories). An unchanged file already staged is not copied
        again; the lease's `staged` set has it from when it was."""
        name = dest if dest is not None else src.name
        st = src.stat()
        sig = (st.st_size, st.st_mtime_ns)
        sent = self._sent.get(name)
        if sent is not None and sent[0] == sig:
            return                    # in `staged` since it was sent
        with cache.quiet():
            data = src.read_bytes()
            self._channel().put(name, data)
        sha = hashlib.sha256(data).hexdigest()
        self._sent[name] = (sig, sha)
        self.staged.add((sha, name))
        self.inputs.add(("staged", str(src.resolve()), sha))

    def put(self, dest: str, text: str) -> None:
        """Write @text (UTF-8, exactly as given) into the working directory as
        @dest."""
        data = text.encode()
        with cache.quiet():
            self._channel().put(dest, data)
        self._sent.pop(dest, None)
        self.inputs.add(("put", dest, hashlib.sha256(data).hexdigest()))

    # -- lines -------------------------------------------------------------

    def run(self, line: str) -> Run:
        """Run one Shell line in the working directory. GuestError when the
        guest gives no answer, or cannot enter the working directory."""
        ch = self._channel()
        if not self._entered:
            # Changing the Shell's volume and directory changes the guest:
            # marked first, as every other line.
            self._mark_used()
            t0 = time.monotonic()
            ch.enter()
            self._entered = True
            self.timing.enter_ms += int((time.monotonic() - t0) * 1000)
        self._mark_used()
        r = ch.run(line)
        self.timing.lines += 1
        self.timing.line_ms += r.ms
        return r

    def restore(self) -> None:
        """The guest back to its clean state mid-lease (the pool's restore).
        The mark is taken aside first and dropped only when the restore
        succeeded (client.py take_mark/put_mark); the next run() enters the
        working directory again."""
        held = self._held()
        if self._pc is None:
            raise GuestError("no pool connection")
        aside = take_mark(self._mark) if self._mark is not None else None
        ok = False
        try:
            self._pc.restore(str(held["id"]), str(held["env"]["AXL_POOL_RESTORE_TOKEN"]))
            ok = True
        except (OSError, PoolError, ValueError) as e:
            raise PoolMiss(f"the pool could not restore {self.timing.guest}: {e}") from None
        finally:
            put_mark(aside, ok)
        self.timing.restores += 1
        self._channel().reset()
        self._entered = False
