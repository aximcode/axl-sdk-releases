"""THE LOAD WITNESS: how long the guest's most-delayed QEMU thread waited for a
CPU over a window -- scripts/axl-common.sh's thread_run_delays and
run_delay_window_max_ms, for a pytest test whose miss can be the host's doing.

The LARGEST single thread's growth, never the sum across threads: a window is
one wall-clock interval, and several threads each moderately delayed would sum
to an excuse no one of them earned. A reading that cannot be taken is None,
and a window from it is "not measured" -- never 0."""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

__all__ = ["STARVE_MAX_MS", "HostLoadSampler", "Readings", "contention_factor", "cpu_mcores",
           "procs_running", "span_wait", "starved", "thread_run_delays", "window_max_ms"]

# The starvation clause, as a divisor: a lost login is excused only when one
# guest QEMU thread was kept off a CPU for at least 1/STARVE_DIV of the time its
# SYNs went unanswered (the firmware drains its accept backlog only while the
# guest runs, so a guest denied the CPU for more than half that time lost the
# larger share of its chances to make room).
STARVE_DIV = 2
# AXL_STARVE_MAX_MS (scripts/axl-common.sh): the one limit the timing
# witnesses judge against.
STARVE_MAX_MS = 50
# A bracket shorter than this is too short to judge.
MIN_BRACKET_MS = 1000


def thread_run_delays(pid: int) -> dict[int, int] | None:
    """Each thread of @pid's run delay so far (schedstat's second field, ns),
    by tid; None when none could be read."""
    got: dict[int, int] = {}
    try:
        tasks = list(Path(f"/proc/{pid}/task").iterdir())
    except OSError:
        return None
    for t in tasks:
        try:
            fields = (t / "schedstat").read_text().split()
        except OSError:
            continue        # the thread exited between the listing and the read
        if len(fields) >= 2 and fields[1].isdigit() and t.name.isdigit():
            got[int(t.name)] = int(fields[1])
    return got or None


def window_max_ms(before: dict[int, int] | None, after: dict[int, int] | None) -> int | None:
    """The largest single thread's run-delay growth from @before to @after, in
    whole ms. A thread only in @after was born inside the window and counts
    from 0, and so does one whose counter went down (its tid reused); one only
    in @before exited and adds nothing. None when the two share no thread."""
    if not before or not after or not before.keys() & after.keys():
        return None
    most = 0
    for tid, ns in after.items():
        b = before.get(tid)
        most = max(most, ns - b if b is not None and ns >= b else ns)
    return most // 1_000_000


@dataclass
class Readings:
    """Run-delay readings taken through a stretch, each with its time (ms
    since the epoch, the host's clock); a value None was unreadable."""
    times: list[int] = field(default_factory=lambda: [])
    values: list[dict[int, int] | None] = field(default_factory=lambda: [])

    def add(self, at_ms: int, value: dict[int, int] | None) -> None:
        self.times.append(at_ms)
        self.values.append(value)


def span_wait(rd: Readings, first_ms: int, last_ms: int) -> tuple[int, int] | None:
    """Over @first_ms..@last_ms, bracketed by @rd (the last reading at or
    before @first_ms, the first at or after @last_ms; the readings' own ends
    where the span reaches past them): (W, SPAN), W the most one thread waited
    in the bracket and SPAN the larger of the bracket and the TRUE span -- a
    span reaching past the readings is judged against all of it, never the
    part that happened to be measured (W is then a lower bound). None when the
    bracket is under MIN_BRACKET_MS or a reading in it cannot be compared."""
    n = len(rd.times)
    if n == 0:
        return None
    a = max((i for i, t in enumerate(rd.times) if t <= first_ms), default=0)
    b = next((i for i, t in enumerate(rd.times) if t >= last_ms), n - 1)
    covered = rd.times[b] - rd.times[a]
    if b <= a or covered < MIN_BRACKET_MS:
        return None
    w = window_max_ms(rd.values[a], rd.values[b])
    if w is None:
        return None
    return w, max(last_ms - first_ms, covered)


def starved(measured: tuple[int, int] | None) -> bool:
    """The clause: one thread waited at least 1/STARVE_DIV of the span. An
    unmeasured span excuses nothing."""
    return measured is not None and measured[0] * STARVE_DIV >= measured[1]


def cpu_mcores(pid: int | None, secs: int) -> tuple[int, int] | None:
    """@pid's CPU over @secs seconds in milli-cores, from /proc/<pid>/stat
    utime+stime sampled at 10 Hz -- a since-start average (ps %cpu) would
    hide the window: (the average, the busiest 100 ms). None when there is
    no process to read, or a read fails -- a FAILED sample, never an idle
    one. A guest spinning on one vCPU reads ~1000."""
    if secs < 1:
        raise ValueError(f"cpu_mcores samples for at least 1 s, not {secs}")
    if pid is None:
        return None
    tck = os.sysconf("SC_CLK_TCK")
    stat = Path(f"/proc/{pid}/stat")

    def jiffies() -> int:
        # Fields after the ")" that ends comm: utime and stime are 14 and 15
        # of the whole line, 11 and 12 here.
        f = stat.read_text().rsplit(")", 1)[1].split()
        return int(f[11]) + int(f[12])
    try:
        t0, j0 = time.monotonic(), jiffies()
        tp, jp, peak = t0, j0, 0
        t, j = t0, j0
        for _ in range(secs * 10):
            time.sleep(0.1)
            t, j = time.monotonic(), jiffies()
            peak = max(peak, int((j - jp) * 1000 / (tck * (t - tp))))
            tp, jp = t, j
    except (OSError, IndexError, ValueError):
        return None
    return int((j - j0) * 1000 / (tck * (t - t0))), peak


def procs_running() -> int | None:
    """How many tasks the HOST has runnable now (/proc/stat's procs_running),
    or None when it cannot be read."""
    try:
        for ln in Path("/proc/stat").read_text().split("\n"):
            f = ln.split()
            if len(f) == 2 and f[0] == "procs_running" and f[1].isdigit():
                return int(f[1])
    except OSError:
        pass
    return None


def contention_factor(total: int, samples: int, cpus: int, cap: float = 3) -> float | None:
    """scripts/axl-common.sh's host_contention_factor: min(@cap, max(1, mean
    runnable / @cpus)) to two decimals -- how oversubscribed the box was
    while a run shared it; 1.0 means it was not. None without samples: the
    caller decides what unmeasured means, and it must not be 1 silently.
    That function's header says why the raw ratio, and why @cpus is the
    host's online count (procs_running counts the whole host), not nproc."""
    if samples <= 0 or cpus <= 0:
        return None
    return round(min(cap, max(1.0, total / samples / cpus)), 2)


class HostLoadSampler:
    """scripts/axl-common.sh's host_load_sampler, on a thread: while the
    block runs, sample procs_running every @interval seconds, keeping the
    sum (@total) and how many were read (@samples). Leaving the block stops
    it; factor() is contention_factor over what it read."""

    def __init__(self, interval: float = 0.5) -> None:
        self._interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.total = 0
        self.samples = 0

    def _run(self) -> None:
        while not self._stop.is_set():
            r = procs_running()
            if r is not None:
                self.total += r
                self.samples += 1
            self._stop.wait(self._interval)

    def __enter__(self) -> HostLoadSampler:
        self._thread = threading.Thread(target=self._run, name="host-load", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()

    def factor(self, cap: float = 3) -> float | None:
        """The contention over the samples taken (None: none were)."""
        return contention_factor(self.total, self.samples, os.sysconf("SC_NPROCESSORS_ONLN"), cap)
