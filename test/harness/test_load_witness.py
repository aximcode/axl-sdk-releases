"""axltest.load_witness: the guest QEMU's run delay, read per thread, and the
starvation clause live-flood excuses a lost login by -- scripts/axl-common.sh's
thread_run_delays / run_delay_window_max_ms and the bash test's own
lf_span_wait / lf_starved, against the fixed cases its lf_selfcheck ran."""
from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

from axltest.load_witness import (HostLoadSampler, Readings, contention_factor, cpu_mcores,
                                  procs_running, span_wait, starved, thread_run_delays,
                                  window_max_ms)

T0 = 1794000000000


def r(**threads: int) -> dict[int, int]:
    return {int(k[1:]): v for k, v in threads.items()}


def test_the_window_is_the_largest_single_threads_growth() -> None:
    # Never the sum: three threads waiting 300 ms each excuse 300 ms, not 900.
    a, b = r(t1=0, t2=0, t3=0), r(t1=300_000_000, t2=300_000_000, t3=300_000_000)
    assert window_max_ms(a, b) == 300


def test_a_thread_born_or_reused_counts_from_zero_and_an_exited_one_adds_nothing() -> None:
    assert window_max_ms(r(t1=5_000_000), r(t1=6_000_000, t2=40_000_000)) == 40
    assert window_max_ms(r(t1=900_000_000), r(t1=7_000_000)) == 7
    assert window_max_ms(r(t1=1, t9=0), r(t1=2_000_001)) == 2


def test_readings_that_share_no_thread_or_are_empty_are_unmeasured() -> None:
    assert window_max_ms(r(t1=0), r(t2=5)) is None
    assert window_max_ms({}, r(t1=5)) is None
    assert window_max_ms(None, r(t1=5)) is None


def test_this_process_has_a_readable_run_delay() -> None:
    got = thread_run_delays(os.getpid())
    assert got is not None and os.getpid() in got
    assert thread_run_delays(2**22 + 12345) is None


def fixed() -> Readings:
    """Three threads, readings at 0, 1000, 2000, 4000 and 5000 ms; thread 13
    alone waits 800 ms by 2000 and 1600 by 4000, the others 900 each."""
    ms = 1_000_000
    v = [r(t11=0, t12=0, t13=0), r(t11=0, t12=0, t13=0),
         r(t11=400 * ms, t12=400 * ms, t13=800 * ms),
         r(t11=900 * ms, t12=900 * ms, t13=1600 * ms),
         r(t11=900 * ms, t12=900 * ms, t13=1600 * ms)]
    rd = Readings()
    for t, x in zip((0, 1000, 2000, 4000, 5000), v):
        rd.add(T0 + t, x)
    return rd


def test_a_span_inside_the_readings_is_its_bracket() -> None:
    assert span_wait(fixed(), T0 + 1000, T0 + 4000) == (1600, 3000)


def test_a_first_syn_before_the_readings_is_judged_against_the_true_span() -> None:
    # What a real lost login read (2026-11-14: its first SYN 23-57 ms before
    # the readings began).
    assert span_wait(fixed(), T0 - 23, T0 + 4000) == (1600, 4023)


def test_a_retransmit_after_the_readings_is_judged_against_the_true_span() -> None:
    assert span_wait(fixed(), T0 + 1000, T0 + 5800) == (1600, 4800)


def test_less_wait_is_read_as_less() -> None:
    rd = fixed()
    rd.values[3] = r(t11=900_000_000, t12=900_000_000, t13=1_499_000_000)
    assert span_wait(rd, T0 + 1000, T0 + 4000) == (1499, 3000)


def test_an_unreadable_or_short_bracket_is_unmeasured() -> None:
    rd = fixed()
    rd.values[0] = None
    assert span_wait(rd, T0 - 23, T0 + 4000) is None
    short = Readings()
    short.add(T0 + 1000, r(t11=0))
    short.add(T0 + 1500, r(t11=400_000_000))
    assert span_wait(short, T0 + 1000, T0 + 1500) is None
    assert span_wait(Readings(), T0, T0 + 4000) is None


def test_starved_is_at_least_half_the_span() -> None:
    assert starved((1600, 3000))
    assert not starved((1499, 3000))
    assert not starved((1600, 4023))
    assert not starved((1600, 4800))
    assert not starved(None)


def test_cpu_mcores_sees_a_spinning_process_busy_and_a_sleeping_one_idle() -> None:
    # THE CONTROL that moves it: the zero-window idle bound (500) rests on
    # this reader, so it must read a spinning thread busy. One thread reads
    # at most a core (1000, plus sampling jitter); a slip of field or unit
    # is off by orders of magnitude. The floor allows a host shared ~5 ways.
    spin = subprocess.Popen([sys.executable, "-c", "while True: pass"])
    nap = subprocess.Popen(["sleep", "30"])
    try:
        busy, idle = cpu_mcores(spin.pid, 1), cpu_mcores(nap.pid, 1)
    finally:
        for c in (spin, nap):
            c.kill()
            c.wait()
    assert busy is not None and 200 <= busy[0] <= 1100 and busy[1] >= busy[0] // 2, busy
    assert idle is not None and idle[0] < 50, idle


def test_cpu_mcores_with_no_process_to_read_is_no_sample_never_idle() -> None:
    gone = subprocess.Popen(["true"])
    gone.wait()
    assert cpu_mcores(gone.pid, 1) is None
    assert cpu_mcores(None, 1) is None


def test_cpu_mcores_refuses_a_window_under_a_second() -> None:
    with pytest.raises(ValueError, match="at least 1 s"):
        cpu_mcores(os.getpid(), 0)


# --- the host's contention (scripts/axl-common.sh host_load_sampler /
# host_contention_factor) -------------------------------------------------------

def test_contention_is_mean_runnable_per_cpu_floored_at_one_and_capped() -> None:
    assert contention_factor(30, 10, 2) == 1.5
    assert contention_factor(10, 10, 12) == 1.0          # an idle box reads 1.00
    assert contention_factor(1000, 10, 4) == 3.0         # the cap, 3x by default
    assert contention_factor(1000, 10, 4, cap=5) == 5.0
    assert contention_factor(25, 3, 4) == 2.08           # two decimals, as the bash printed


def test_contention_without_samples_is_unmeasured_never_one() -> None:
    assert contention_factor(0, 0, 4) is None


def test_procs_running_reads_the_hosts_runnable_count() -> None:
    n = procs_running()
    assert n is not None and n >= 1                      # this test is running


def test_the_sampler_samples_until_it_is_stopped() -> None:
    with HostLoadSampler(interval=0.05) as s:
        time.sleep(0.4)
    n = s.samples
    assert n >= 3 and s.total >= n
    time.sleep(0.2)
    assert s.samples == n                                # stopped on leaving
    assert s.factor() == contention_factor(s.total, s.samples, os.sysconf("SC_NPROCESSORS_ONLN"))
