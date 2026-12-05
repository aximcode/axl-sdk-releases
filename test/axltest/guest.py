"""guest.py -- one leased pool guest, driven from Python.

A Guest is a lease (poolclient's PoolClient) plus ONE Transport to the guest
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
subprocess a test starts on this lease (run-qemu.sh, `axlvmpool exec`) reads
and keeps the same mark.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from poolclient.client import (USED_MARK_ENV, PoolClient, PoolError, class_env_for,
                               lease_mark_file, put_mark, take_mark)

from axltest import cache
from axltest.run import GuestError, Run
from axltest.transport import LINE_TIMEOUT_S, Transport, transport_for

OBSERVE_ENV = "AXL_STAGE_OBSERVE"   # scripts/axl-common.sh axl_observe_staged appends here
UNOBSERVABLE = "UNOBSERVABLE "      # its line for what it could not hash (observed-images.py)
LEASE_TIMEOUT_S = 120.0       # the pool's wait for a guest (client.py DEFAULT_LEASE_TIMEOUT_S)
# Whose agent build a lease runs (`lease --agent`): the service's. The skip
# cache asks `class-keys` with the same one (plugin.py _pool_context), so its
# key names the machine the leases are.
LEASE_AGENT = "service"
# A stand-in for the `axlvmpool` command (scripts/axl-common.sh axl_pool_cli_cmd).
POOL_CLI_ENV = "AXL_POOL_CLI"
KEYS_PER_CALL = 16          # the most combinations one `axlvmpool keys` takes
KEY_HOLD_MS = 30            # each combination's hold (QEMU's own is 100)
STICK_MIN_KB = 40960            # mkfs.vfat -F 32's smallest comfortable volume
KEY_EVENT_MS = 10           # QEMU's gap before each press and each release

__all__ = ["Guest", "GuestError", "LeaseTiming", "PoolMiss", "Run", "TransportFactory"]


def _pool_cli(op: str) -> str:
    """`axlvmpool` as every op here runs it: AXL_POOL_CLI, else PATH's."""
    cli = os.environ.get(POOL_CLI_ENV) or shutil.which("axlvmpool")
    if not cli:
        raise PoolMiss(f"no axlvmpool on PATH (nor {POOL_CLI_ENV}) for `{op}`")
    return cli


def shipped_shell(arch: str) -> Path:
    """The UEFI Shell a boot of the pool's DEFAULT firmware pick stages --
    the one shipped beside it (`axlvmpool firmware --arch @arch --shell`, the
    pool's own discovery, from this process's environment; no lease needed).
    Never a Shell extracted from the image: what the pool's [boot] stages is
    the shipped one. A class booting other firmware (`--firmware debug`)
    stages that firmware's own. GuestError, in the pool's words, when none
    is shipped there."""
    try:
        r = subprocess.run([_pool_cli("firmware"), "firmware", "--arch", arch, "--shell"],
                           capture_output=True, text=True, timeout=60, check=False)
    except subprocess.TimeoutExpired:
        raise GuestError("axlvmpool firmware --shell gave no answer within 60 s") from None
    if r.returncode != 0 or not r.stdout.strip():
        raise GuestError(f"axlvmpool firmware --shell exited {r.returncode}: {r.stderr.strip()}")
    return Path(r.stdout.strip())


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
    # Where usb_stick() keeps its images (the pool reads them until release),
    # and how many it made.
    _stick_dir: tempfile.TemporaryDirectory[str] | None = None
    _sticks: int = 0
    # A device a line added to the machine (usb_stick), which only a
    # restore or the release removes: the next test on a shared lease must
    # not meet it (plugin.py's guest fixture restores first).
    _devices_added: bool = False
    # forward()'s ports on this guest state (guest port -> host port): the
    # pool adds a rule each call, and a restore drops them all.
    _forwards: dict[int, int] = field(default_factory=lambda: cast("dict[int, int]", {}))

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
        if self._stick_dir is not None:
            self._stick_dir.cleanup()
            self._stick_dir = None
        # What this lease's guest carried goes with the lease.
        self._forwards.clear()
        self._devices_added = False

    @property
    def devices_added(self) -> bool:
        """Whether this guest carries a device added since it was clean (a
        USB stick): the pool removes it only at a restore or the release."""
        return self._devices_added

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
        so a subprocess run on this lease (run-qemu.sh, `axlvmpool exec`) sees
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

    def usb_stick(self, files: Mapping[str, Path], label: str = "STICK") -> Path:
        """A FAT disk holding @files (path on the stick, `/` making
        directories -> the host file), attached to the guest as a USB stick by
        the pool (`axlvmpool disk`), then `map -u` -- which maps the new
        volume and keeps every existing one (`map -r` renumbers, and would
        move the working directory's volume). The guest finds the stick's
        volume itself: its number is not the boot's. The pool removes the
        stick at release and at every restore, so nothing here undoes it;
        the image stays until release(). Each call adds another stick, and
        marks the guest (devices_added) so that a shared lease is restored
        before its next test.
        GuestError when the image cannot be made, the pool refuses it, or
        `map -u` fails. Its files are keyed and credited as stage()'s are."""
        if self._stick_dir is None:
            self._stick_dir = tempfile.TemporaryDirectory(prefix="axltest-stick.")
        self._sticks += 1
        image = Path(self._stick_dir.name) / f"stick{self._sticks}.img"
        self._fat_image(files, image, label)
        self._mark_used()
        self._devices_added = True
        self._cli("disk", str(image))
        r = self.run("map -u")
        if r.outcome != "ran" or r.status != 0:
            raise GuestError(f"`map -u` after attaching the USB stick: {r.describe()}")
        return image

    def _fat_image(self, files: Mapping[str, Path], image: Path, label: str) -> None:
        # mkfs.vfat + mtools, as scripts/axl-common.sh qemu_stage_disk builds one.
        for tool in ("mkfs.vfat", "mmd", "mcopy"):
            if shutil.which(tool) is None:
                raise GuestError(f"a USB stick image needs {tool} (dosfstools, mtools)")

        def step(*argv: str) -> None:
            r = subprocess.run(argv, capture_output=True, text=True, check=False,
                               stdin=subprocess.DEVNULL)
            if r.returncode != 0:
                raise GuestError(f"the USB stick image: {' '.join(argv)} exited {r.returncode}: "
                                 f"{(r.stderr or r.stdout).strip()}")

        try:
            total = sum(p.stat().st_size for p in files.values())
        except OSError as e:
            raise GuestError(f"the USB stick image: mcopy cannot read {e.filename}: {e.strerror}") from None
        size_kb = max(STICK_MIN_KB, (total // 1024 + 4096) // 1024 * 1024)
        with image.open("wb") as f:
            f.truncate(size_kb * 1024)
        step("mkfs.vfat", "-F", "32", "-n", label, str(image))
        made: set[str] = set()
        for dest, src in sorted(files.items()):
            parts = dest.split("/")
            for i in range(1, len(parts)):
                d = "/".join(parts[:i])
                if d not in made:
                    step("mmd", "-i", str(image), f"::/{d}")
                    made.add(d)
            step("mcopy", "-i", str(image), str(src), f"::/{dest}")
            sha = hashlib.sha256(src.read_bytes()).hexdigest()
            self.staged.add((sha, f"usb/{dest}"))
            self.inputs.add(("staged", str(src.resolve()), sha))

    def forward(self, guest_port: int) -> int:
        """The host port (on 127.0.0.1) that reaches @guest_port on the
        guest's user network: the pool's (`axlvmpool forward`, a port under
        its port locks, retried when QEMU refuses one; dropped at release and
        restore). Asked once per guest state -- the pool adds a rule each
        call, so the answer is kept until a restore. GuestError naming the
        pool's reason when it refuses."""
        if guest_port in self._forwards:
            return self._forwards[guest_port]
        self._mark_used()
        out = self._cli("forward", str(guest_port)).strip()
        if not re.fullmatch(r"[0-9]+", out):
            raise GuestError(f"axlvmpool forward {guest_port} answered no port: {out!r}")
        self._forwards[guest_port] = int(out)
        return self._forwards[guest_port]

    # -- lines -------------------------------------------------------------

    def run(self, line: str, console: bool = False, timeout: float = LINE_TIMEOUT_S) -> Run:
        """Run one Shell line in the working directory; with @console, its
        output goes to the guest's console instead of being captured (a line
        the Shell will not run under a redirect: `connect -r`). @timeout is
        how long its answer may take (a server that runs to its own deadline
        outlives the default). GuestError when the guest gives no answer in
        time, or cannot enter the working directory."""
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
        r = ch.run(line, console, timeout)
        self.timing.lines += 1
        self.timing.line_ms += r.ms
        return r

    # -- the console, the keyboard, the machine ---------------------------

    @property
    def serial_log(self) -> Path:
        """The guest's serial console log, as the pool writes it (the whole
        guest's life: read a window of it with transport.SerialTail)."""
        return Path(self._held()["env"]["AXL_POOL_SERIAL"])

    @property
    def firmware_log(self) -> Path:
        """The firmware's DEBUG log beside it (X64: OVMF's port 0x402, which
        every pooled X64 guest has; AARCH64: its debug UART)."""
        return self.serial_log.parent / "firmware-debug.log"

    @property
    def host_dir(self) -> Path:
        """The working directory on the host (read it; write through stage()
        and put(), which the skip cache keys)."""
        return Path(self._held()["env"]["AXL_POOL_HOST_DIR"])

    @property
    def guest_dir(self) -> str:
        """The working directory as the guest's Shell names it (`fs1:\\lease-...`)."""
        return str(self._held()["env"]["AXL_POOL_GUEST_DIR"])

    def _cli(self, *args: str, data: bytes | None = None, timeout: float = 90.0) -> str:
        # `axlvmpool <op>` inside this lease, as `axlvmpool lease` runs a
        # command: the lease's environment names the guest. AXL_POOL_CLI
        # replaces the command (scripts/axl-common.sh axl_pool_cli_cmd).
        r = subprocess.run([_pool_cli(args[0]), *args], input=data, capture_output=True, timeout=timeout,
                           env={**os.environ, **self.env}, check=False)
        err = r.stderr.decode(errors="replace").strip()
        if r.returncode == 77:
            raise PoolMiss(f"axlvmpool {args[0]}: {err}")
        if r.returncode != 0:
            raise GuestError(f"axlvmpool {args[0]} exited {r.returncode}: {err}")
        return r.stdout.decode(errors="replace")

    def console(self, timeout: float = 60.0) -> None:
        """Hand the guest's console to an interactive Shell and wait for its
        prompt (`axlvmpool console`): what a person at the keyboard meets, for
        a test whose subject needs a prompt reading the keyboard after a
        program returns -- an agent-run line has none. Until restore(), the
        agent serves nothing, so run() gets no answer."""
        self._mark_used()
        self._cli("console", "--timeout", str(int(timeout)), timeout=timeout + 30)
        self._entered = False

    def type(self, text: str) -> None:
        """@text typed into the guest's serial input as it is (`\\r` ends a
        line at a Shell prompt)."""
        self._mark_used()
        self._cli("type", "--file", "-", data=text.encode())

    def keys(self, *combos: str) -> None:
        """Press each combination on the guest's keyboard, in order, as QEMU's
        sendkey names them (`v`, `ret`, `ctrl-backslash`), and return once they
        have been played: QEMU only QUEUES them, and a restore or a release
        with more than 10 s still queued is refused, the lease lost
        (axlvmpool's key_drain, whose arithmetic this is)."""
        self._mark_used()
        for i in range(0, len(combos), KEYS_PER_CALL):
            chunk = combos[i:i + KEYS_PER_CALL]
            self._cli("keys", "--hold-ms", str(KEY_HOLD_MS), *chunk)
            time.sleep(sum(KEY_HOLD_MS + 2 * KEY_EVENT_MS * len(c.split("-")) for c in chunk) / 1000)

    def qmp(self, command: str, args: dict[str, object] | None = None) -> str:
        """One QMP command to the guest's QEMU: its return, as JSON text."""
        return self._cli("qmp", str(self._held()["env"]["AXL_POOL_QMP"]), command,
                         *([json.dumps(args)] if args is not None else []))

    @contextlib.contextmanager
    def net_dump(self, dest: Path) -> Iterator[Path]:
        """Capture the guest NIC's traffic (net0) to the pcap @dest while the
        block runs: a QEMU filter-dump added over QMP, removed on the way out
        (the pool drops any QOM object a killed test leaves at its release;
        one left inside this lease is removed first)."""
        drop: dict[str, object] = {"id": "axl_dump0"}
        with contextlib.suppress(GuestError):
            self.qmp("object-del", drop)
        self.qmp("object-add", {"qom-type": "filter-dump", "id": "axl_dump0",
                                "netdev": "net0", "file": str(dest)})
        try:
            yield dest
        finally:
            # Best effort: the pool drops it at release anyway, and a failure
            # here must not replace the block's own outcome.
            try:
                self.qmp("object-del", drop)
            except (GuestError, PoolMiss, subprocess.TimeoutExpired) as e:
                print(f"axltest: could not remove the packet capture from the leased guest: "
                      f"{e}", file=sys.stderr)

    @property
    def qemu_pid(self) -> int | None:
        """The guest's QEMU process (the lease's AXL_POOL_QEMU_PID), for the
        load witness; None unless it names a running qemu-system-* -- a window
        read from anything else would measure the wrong process."""
        pid = str(self._held()["env"].get("AXL_POOL_QEMU_PID", ""))
        if not pid.isdigit():
            return None
        try:
            comm = Path(f"/proc/{pid}/comm").read_text().strip()
        except OSError:
            return None
        return int(pid) if comm.startswith("qemu-system") else None

    def screendump(self, dest: Path) -> Path:
        """The guest's frame now, as a PPM at @dest."""
        self.qmp("screendump", {"filename": str(dest)})
        if not dest.is_file():
            raise GuestError(f"screendump wrote no {dest}")
        return dest

    def restore(self) -> None:
        """The guest back to its clean state mid-lease (the pool's restore).
        The mark is taken aside first and dropped only when the restore
        succeeded (client.py take_mark/put_mark); the next run() enters the
        working directory again."""
        held = self._held()
        if self._pc is None:
            raise GuestError("no pool connection")
        self._forwards.clear()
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
        self._devices_added = False
        self._channel().reset()
        self._entered = False
