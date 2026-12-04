"""sshd whose console take-over cannot be undone: what `sshd stop`, `sshd
status` and `sshd` say, and that a later stop finishes the job.

sshd-t.efi is a TEST build of sshd (goal `sshd-faults`): the driver also
links test/integration/sshd-test-hook.c, whose strong test points are armed
by files in the Shell's current directory -- the lease's working directory,
where put() writes them. No shipped sshd links it.

  teardown  sshd serves; with the console device's disconnect refused,
            `sshd stop` fails (exit 1) and the service is STOPPING: `sshd
            status` prints the stuck line and exits 5. Disarmed, the next
            `sshd stop` finishes the teardown, and status says stopped.
  setup     with the disconnect refused AND setup failing right after the
            take-over, `sshd` cannot give the console back: setup returns
            AXL_SERVICE_SETUP_HELD, the start prints the stuck line and exits
            1, and status exits 5. Disarmed, `sshd stop` finishes it.

Not tested: the third stuck path, a release refused after the Shell exits
while sshd stays up (DEGRADED). It needs the Shell to exit under a running
sshd with the fault armed, then a new Shell to ask -- what
test-sshd-remote-exit-qemu.sh does through the boot manager -- and it is left
documented as untested.

AXL_ERR from the disconnect needs firmware that refuses it, which OVMF never
does: that is what the hook supplies. Everything after the refusal is real.

Each step is ONE agent line, judged on its own output and its own exit
status (%lasterror%). Ported from test-sshd-stuck-qemu.sh, which ran the
steps as one generated script and sliced the console between markers.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import pytest

from axltest import Guest
from sshdlib import Checks, err, err_re, out

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.builds("sshd-faults")]

PW = "stuck-pw"
STUCK = "sshd: stuck - the console take-over could not be undone; 'sshd stop' tries again"
DISCONNECT = "sshd-fault-disconnect"
SETUP = "sshd-fault-setup"


@dataclass(frozen=True)
class Step:
    """One agent line: the fault files it arms or disarms first, what it must
    print and where, its exit status and its memory verdicts."""

    label: str
    line: str
    want: str                    # a line of the step's output, exactly
    stream: Literal["out", "err"]  # the launcher's lines, or a refusal
    status: int                  # its %lasterror%
    teardowns: int = 1           # its clean memory verdicts (a stop that unloads: 2)
    arm: tuple[str, ...] = ()    # fault files written first
    disarm: tuple[str, ...] = ()  # fault files deleted first


STEPS = (
    Step("START", f"sshd-t.efi -P {PW}", "sshd: serving the UEFI Shell on 10.0.2.15 port 22",
         "out", 0),
    Step("STOP-1", "sshd-t.efi stop", "sshd: could not stop the server", "err", 1,
         arm=(DISCONNECT,)),
    Step("STATUS-1", "sshd-t.efi status", STUCK, "out", 5),
    Step("STOP-2", "sshd-t.efi stop", "sshd: stopped", "out", 0, teardowns=2,
         disarm=(DISCONNECT,)),
    Step("STATUS-2", "sshd-t.efi status", "sshd: stopped", "out", 0),
    Step("HELD", f"sshd-t.efi -P {PW}", STUCK, "err", 1, arm=(DISCONNECT, SETUP)),
    Step("STATUS-3", "sshd-t.efi status", STUCK, "out", 5),
    Step("STOP-3", "sshd-t.efi stop", "sshd: stopped", "out", 0, teardowns=2,
         disarm=(DISCONNECT, SETUP)),
    Step("STATUS-4", "sshd-t.efi status", "sshd: stopped", "out", 0),
)
# The driver's own account of each refusal, on the step it refused in, an
# ERROR line on stderr, each in the one shape it reaches the line by: a
# failed stop's is the launcher's reprint of the service's newest error
# (sshd_bind_newest_error: no timestamp); a failed start's is the driver's
# own log line, bridged (its timestamp first).
DRIVER_SAYS = {
    "STOP-1": r"\[ERROR\] sshd: unload refused: the console take-over is still in place \(-1\)",
    "HELD": r"[0-9:.]+ \[ERROR\] sshd: setup failed and the console take-over could not be "
            r"undone \(-1\); staying resident - 'sshd stop' tries again",
}


@pytest.mark.guest("standard")
@pytest.mark.est(5)
def test_a_take_over_that_cannot_be_undone(guest: Guest, axl_build: Path) -> None:
    """The steps in order, each judged on its own line."""
    check = Checks()
    guest.stage(axl_build / "sshd-t.efi")
    for st in STEPS:
        for f in st.arm:
            guest.put(f, "x\n")
        for f in st.disarm:
            check.tool(f"{st.label}: disarm {f}", guest.run(f"del {f}"))
        r = check.ran(st.label, guest.run(st.line), teardowns=st.teardowns, ok=st.status == 0)
        said = out(r, st.want) if st.stream == "out" else err(r, st.want)
        check(f"{st.label}: '{st.line}' -> '{st.want}' on std{st.stream}, once", said == 1,
              r.describe())
        check(f"{st.label}: exits {st.status}", r.status == st.status, f"exit {r.status}")
        says = DRIVER_SAYS.get(st.label)
        if says is not None:
            check(f"{st.label}: the driver's refusal, once: /{says}/",
                  err_re(r, rf"^{says}$") == 1, r.describe())
    check.done()
