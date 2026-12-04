"""axltest.runner's signal paths that the characterisation cannot time
(host-only; P4 reviews): a signal while ctest is being started, the
interrupted line written to a tty that hung up, and signals tripped together.
Each runs in a process of its own (fixtures/runner_signal_sim.py). Signals a
second apart during the take-down are test-run-integration-characterise-
selftest.sh's (multisig), pinned against the bash body.
"""
from __future__ import annotations

import signal
import subprocess
import sys
from pathlib import Path

import pytest


SIM = Path(__file__).resolve().parent / "fixtures" / "runner_signal_sim.py"
CODE = {"HUP": 129, "INT": 130, "TERM": 143}


def sim(mode: str, d: Path, *more: str) -> tuple[int, str, str]:
    r = subprocess.run([sys.executable, str(SIM), mode, str(d), *more], capture_output=True,
                       text=True, timeout=60, check=False)
    return r.returncode, r.stdout, r.stderr


def test_a_signal_while_ctest_starts_leaves_the_run_held(tmp_path: Path) -> None:
    # Blocked around the Popen and its registration: the signal lands after
    # the run is held, so the take-down finds (and kills) it.
    assert sim("start-race", tmp_path) == (0, "held\n", "")


def test_two_signals_while_ctest_starts(tmp_path: Path) -> None:
    # Both held back until the run is registered, then delivered together:
    # one take-down, the higher-numbered last, as bash's pending traps.
    assert sim("start-two", tmp_path) == (
        0, "ctest: sleep 30\n143\n", f"axltest test: interrupted (SIGTERM) -- logs: {tmp_path}\n")


def test_a_hung_up_tty_does_not_turn_sighup_into_a_traceback(tmp_path: Path) -> None:
    # bash's echo to a dead tty fails and the trap goes on to `exit 129`.
    assert sim("eio", tmp_path) == (0, "ctest: sleep 30\n129\n", "")


@pytest.mark.parametrize(("sigs", "last"), [(("TERM", "INT"), "TERM"), (("INT", "TERM"), "TERM"),
                                            (("HUP", "INT", "TERM"), "TERM")])
def test_signals_back_to_back_take_the_run_down_once(tmp_path: Path, sigs: tuple[str, ...],
                                                     last: str) -> None:
    # Tripped together, the handlers run in signal-number order; the first
    # raises, the rest are recorded -- never a second raise inside the
    # take-down -- and the last is the one said.
    assert sim("back-to-back", tmp_path, *sigs) == (
        0, f"ctest: sleep 30\n{CODE[last]} base gone owner gone\n",
        f"axltest test: interrupted (SIG{last}) -- logs: {tmp_path}\n")


def test_a_handler_run_inside_another_still_leaves_one_raise(tmp_path: Path) -> None:
    # CPython can run INT's handler at the check right after TERM's appended
    # its record: decided BEFORE the append, the outer one still raises and
    # the inner only records -- never neither (the run would go on).
    assert sim("nested", tmp_path) == (0, "interrupted TERM ['TERM', 'INT']\n", "")


@pytest.mark.parametrize("where", ["install", "cleanup"])
def test_a_signal_outside_the_wait_is_an_exit_code_not_a_traceback(tmp_path: Path,
                                                                   where: str) -> None:
    # Installing the traps, or the final kill_all, is still the run: bash's
    # trap would exit 130 there too.
    rc, stdout, stderr = sim("outside", tmp_path, where)
    assert (rc, stdout.splitlines()[-1], stderr) == (
        0, "130", f"axltest test: interrupted (SIGINT) -- logs: {tmp_path}\n")


def test_a_signal_while_the_traps_go_in_waits_until_all_are_in(tmp_path: Path) -> None:
    # Delivered after only the first handler is in, the take-down would run
    # with the others at their defaults: a second TERM then kills the runner
    # with its temp base and owner record left. Held until all are in.
    rc, stdout, _stderr = sim("partial", tmp_path)
    assert (rc, stdout.splitlines()[-1].split(" ", 1)[1]) == (0, "['all']")


def test_a_signal_after_the_run_is_an_exit_code_not_a_traceback(tmp_path: Path) -> None:
    # The handlers outlive run_ctest: a first signal between its return and
    # the exit reaches module main, which bash's trap would answer with 143.
    assert sim("after", tmp_path) == (
        0, "143\n", f"axltest test: interrupted (SIGTERM) -- logs: {tmp_path}\n")


def test_entry_keeps_a_real_time_signal_its_parent_blocked(tmp_path: Path) -> None:
    # pthread_sigmask reports a signal with no signal.Signals member (a
    # real-time one) as a plain int: entry() must keep it, not raise on it.
    rt = signal.SIGRTMIN + 6

    def block() -> None:
        signal.pthread_sigmask(signal.SIG_BLOCK, {rt})

    r = subprocess.run([sys.executable, str(SIM), "entry-mask", str(tmp_path)],
                       capture_output=True, text=True, timeout=60, check=False,
                       preexec_fn=block)
    assert (r.returncode, r.stdout.split(), r.stderr) == (0, [str(int(rt))], "")


def test_a_signal_after_the_traps_are_released_ends_the_process_by_it(tmp_path: Path) -> None:
    # A front end releases its traps as its last step: a signal between
    # main's return and the interpreter's exit then ends the process by the
    # signal (128+N to the shell), as the shell's would -- not a traceback.
    rc, stdout, stderr = sim("released", tmp_path)
    assert (rc, stdout, stderr) == (-signal.SIGTERM, "", "")
