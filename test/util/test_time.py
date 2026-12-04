"""Time across images. RTC SetTime round-trips (time-settime-selftest), and
axl_timer_resolution_* holds, restores and relaxes the firmware tick across
images (timer-res-selftest; the counting and the tick's effect are the unit
tests'): one ordered sequence, each step's state the next one's input, so it
is one row running one script. Ported from test-time-qemu.sh and
test-timer-resolution-qemu.sh. The bash test also checked the image's PE
machine type; here the arch's own build tree is what is staged, and an image
for another arch could not load, so the row would fail anyway.

The timer sequence, by step: the firmware boots at 10 ms; an image that exits
holding a request leaves 10 ms behind it; a child's request ends with the
child while the parent's survives, and the parent's end restores 10 ms; an
image that leaves through gBS->Exit (a crashed image) leaves its request held
until the next begin prunes it; a tick changed behind AXL's back is left alone
by the last end; a relax an image exits holding ends with it; a child's begin
overrides the parent's relax while it holds it, the relax applies again when
the child ends, and the parent's end restores 10 ms.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from axltest import Case, Guest, case_params, run_tool_case
from axltest.cases import image_case
from axltest.run import LEAK_MARKER

pytestmark = [pytest.mark.arch("x64", "aa64"),
              pytest.mark.builds("time-settime-selftest", "timer-res-selftest")]

T = "timer-res-selftest.efi"
TIMER_STEPS = ["period", "hold 1000", "period", f"child 5000 {T}", "raw-exit 1000", "period",
               "prune 5000", "foreign 5000", "period", "relax-hold 50000", "period",
               f"relax-child 50000 {T}", "period"]
TIMER_NSH = "@echo -off\n" + "".join(f"{T} {s}\n" for s in TIMER_STEPS)

SETTIME = [image_case("rtc_settime", "time-settime-selftest.efi", stderr="", absent=("FAIL:",),
                      lines=("RT: 2021-06-15 12:30:45 tz=0", "UX: 2023-11-14 22:13:20 tz=0",
                             "TIME-SETTIME-SELFTEST: 21 passed, 0 failed"))]
TIMER_SEEN = ["PERIOD=10000", "GRANTED=1000", "PERIOD=10000", "GRANTED=5000", "GRANTED=1000",
              "CHILD-DONE PERIOD=5000", "END rc=0 PERIOD=10000", "GRANTED=1000", "PERIOD=1000",
              "GRANTED=5000", "END rc=0 PERIOD=10000", "GRANTED=5000", "END rc=0 PERIOD=2000",
              "PERIOD=10000", "GRANTED=50000", "PERIOD=10000", "GRANTED=50000", "GRANTED=1000",
              "CHILD-DONE PERIOD=50000", "END rc=0 PERIOD=10000", "PERIOD=10000"]
# One line runs thirteen images, each with its own teardown verdict: no leak
# report anywhere stands in for the one-line verdict.
TIMER = [image_case("timer_resolution", "timer.nsh", image="timer-res-selftest", stderr="",
                    stdout="".join(f"{ln}\n" for ln in TIMER_SEEN), verdict=None,
                    absent=(LEAK_MARKER,))]


@pytest.mark.guest("plain")
@case_params(SETTIME)
def test_rtc_settime(guest: Guest, axl_build: Path, case: Case) -> None:
    run_tool_case(guest, axl_build, case, SETTIME)


# The class's agent leaves the firmware's tick alone (agent_latency =
# "firmware"): the 10 ms every PERIOD= line starts from.
@pytest.mark.guest("plain_firmware")
@case_params(TIMER)
def test_timer_resolution(guest: Guest, axl_build: Path, case: Case) -> None:
    run_tool_case(guest, axl_build, case, TIMER, {"timer.nsh": TIMER_NSH})
