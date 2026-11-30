"""transport.py -- the channel a Guest runs Shell lines and moves files over.

A Guest (axltest.guest) owns the lease, the guest-used mark, staging
bookkeeping and timing; everything that talks to the guest itself goes
through ONE Transport object chosen when the lease is granted. Tests and the
Case API see only Guest and Run, so a new channel is a new class here and a
line in transport_for(), nothing else.

THE CONTRACT
  enter()      make the guest's working directory current. Called once per
               clean guest, before the first run() (and again after a
               restore). The working directory holds what put() wrote.
  run(line)    one Shell line in that directory: a Run (axltest.run.make_run
               builds it, so the leak verdict and line ends are read the same
               way on every channel). GuestError when the guest gives no
               answer; a line that ran and failed is a Run, not an error.
  put(dest, data)  a file, exactly these bytes, at @dest (`/` separated,
               directories made) under the working directory.
  reset()      the guest was restored: drop connections and per-guest state;
               the next call starts with enter().
  close()      end of the lease.

HttpAgent -- today's channel: tools/agent.c's HTTP protocol over the pool's
port forward (AXL_POOL_AGENT), the working directory being the lease's
virtio-fs share (AXL_POOL_GUEST_DIR), so put() is a write on the host side of
the share (AXL_POOL_HOST_DIR). The console is the serial log's growth while
the line ran (AXL_POOL_SERIAL).

QemuGa -- the planned channel (not built: nothing serves it yet). axlvmpool
will give UEFI guests a qemu-ga-protocol channel over virtio-serial (its
DESIGN items 92/93), reached through QEMU's chardev or a pool-proxied socket
named AXL_POOL_QGA_SOCKET. No guest network, no virtio-fs. Its mapping:
  connect      guest-sync-delimited with a random id, reading to the 0xFF
               delimiter, so a half-read reply from a dead client is skipped
  enter()      the agent-side directory is a per-lease path the transport
               chooses (e.g. `fs0:\\axltest\\<lease>`), made with guest-exec of
               the Shell's `mkdir`; every later guest-exec runs with it as the
               current directory
  run(line)    guest-exec {path: the Shell, arg: [line], capture-output:
               true} -> pid; poll guest-exec-status {pid} until `exited`:
               exitcode -> Run.status, out-data / err-data (base64) ->
               stdout / stderr, out-truncated / err-truncated -> the stream
               state "truncated"; the console is still the serial log's
               growth, which the lease names either way
  put()        guest-file-open (mode "wb") + guest-file-write (base64, in
               chunks under the protocol's message limit) + guest-file-close;
               a file larger than a few MiB is a reason to keep virtio-fs
  reset()      drop the socket; the next call syncs again
transport_for() picks it when the lease's env names AXL_POOL_QGA_SOCKET and
the agent's HTTP port is absent -- the pool's choice, not the test's.
"""
from __future__ import annotations

import http.client
import time
from pathlib import Path
from typing import Protocol

from axl_agent import AgentClient, ExecResult

from axltest.run import GuestError, Run, make_run

LINE_TIMEOUT_S = 60.0         # one Shell line's answer


class Transport(Protocol):
    """The channel (the module docstring is the contract)."""

    name: str

    def enter(self) -> None: ...

    def run(self, line: str) -> Run: ...

    def put(self, dest: str, data: bytes) -> None: ...

    def reset(self) -> None: ...

    def close(self) -> None: ...


def parse_exec(line: str, r: ExecResult, console: bytes, ms: int) -> Run:
    """@r (one POST /exec answer for @line) and the @console bytes the serial
    log grew by meanwhile, as a Run. GuestError when the agent refused the
    line (nothing ran)."""
    if r.http_status != 200:
        raise GuestError(f"the agent refused {line!r}: HTTP {r.http_status} {r.error.strip()}")
    return make_run(line, outcome=r.outcome, status=int(r.status, 16), stdout=r.stdout,
                    stderr=r.stderr, console=console, ms=ms, stdout_state=r.stdout_state,
                    stderr_state=r.stderr_state)


class SerialTail:
    """What the guest's serial log gained between mark() and read()."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._off = -1

    def mark(self) -> None:
        try:
            self._off = self.path.stat().st_size
        except OSError:
            self._off = -1

    def read(self) -> bytes:
        if self._off < 0:
            return b""
        try:
            with self.path.open("rb") as f:
                f.seek(self._off)
                return f.read()
        except OSError:
            return b""


class HttpAgent:
    """tools/agent.c over HTTP, the share as the working directory."""

    name = "http-agent"

    def __init__(self, env: dict[str, str]) -> None:
        addr, _, port = env["AXL_POOL_AGENT"].rpartition(":")
        self._addr, self._port = addr, int(port)
        self._vol, _, self._dir = env["AXL_POOL_GUEST_DIR"].partition(":")
        self._host = Path(env["AXL_POOL_HOST_DIR"])
        self._serial = SerialTail(Path(env["AXL_POOL_SERIAL"]))
        self._agent: AgentClient | None = None

    def _client(self) -> AgentClient:
        if self._agent is None:
            self._agent = AgentClient(self._addr, self._port, timeout=LINE_TIMEOUT_S)
        return self._agent

    def enter(self) -> None:
        # The Shell keeps its volume and directory between lines: one each.
        for ln in (f"{self._vol}:", f"cd {self._dir}"):
            r = self.run(ln)
            if r.outcome != "ran" or r.status != 0:
                raise GuestError(f"the guest's Shell could not enter its share: {r.describe()}")

    def run(self, line: str) -> Run:
        self._serial.mark()
        t0 = time.monotonic()
        try:
            r = self._client().exec(line)
        except (OSError, ValueError, http.client.HTTPException) as e:
            raise GuestError(f"no answer from the guest's agent to {line!r}: "
                             f"{type(e).__name__}: {e}") from None
        return parse_exec(line, r, self._serial.read(), int((time.monotonic() - t0) * 1000))

    def put(self, dest: str, data: bytes) -> None:
        target = self._host / dest
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def reset(self) -> None:
        self.close()                # the keep-alive connection died with the old state

    def close(self) -> None:
        if self._agent is not None:
            self._agent.close()
            self._agent = None


def transport_for(env: dict[str, str]) -> Transport:
    """The channel a lease's environment offers. GuestError for none."""
    if env.get("AXL_POOL_AGENT"):
        return HttpAgent(env)
    if env.get("AXL_POOL_QGA_SOCKET"):
        raise GuestError("the lease offers only a qemu-ga channel (AXL_POOL_QGA_SOCKET), and "
                         "axltest's QemuGa transport is not built yet (axltest/transport.py)")
    raise GuestError("the lease names no channel to its guest (no AXL_POOL_AGENT)")
