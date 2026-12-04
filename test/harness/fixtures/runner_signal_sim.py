#!/usr/bin/env python3
"""Drive axltest.runner's signal paths in a process of their own
(harness/test_runner_signals.py): installing handlers and signalling itself is
not something to do inside pytest's process.

    runner_signal_sim.py start-race DIR   a signal lands while ctest is being
                                          started (sent by its own preexec, so
                                          it arrives inside Popen): is the run
                                          held, or orphaned?
    runner_signal_sim.py start-two DIR    TERM and INT both sent while ctest is
                                          being started (delivered together when
                                          the start unblocks them): the exit
    runner_signal_sim.py eio DIR          SIGHUP during the run, and the
                                          interrupted line cannot be written
                                          (a hung-up tty: EIO): the exit?
    runner_signal_sim.py nested DIR       a second handler runs INSIDE the first,
                                          right after the first is recorded (the
                                          interpreter's check after a call): does
                                          exactly one of them raise?
    runner_signal_sim.py outside DIR WHERE
                                          the signal lands in the trap install
                                          (WHERE=install) or the final cleanup
                                          (WHERE=cleanup), outside the wait: an
                                          exit code, or a traceback?
    runner_signal_sim.py partial DIR      a signal lands just after the FIRST
                                          handler goes in: are all of them in
                                          when the take-down runs?
    runner_signal_sim.py after DIR        a signal after the run returned, before
                                          the process exits: an exit code, or a
                                          traceback?
    runner_signal_sim.py entry-mask DIR   entry() in a process whose parent
                                          blocked a real-time signal: the mask
                                          it keeps, or a traceback?
    runner_signal_sim.py released DIR     traps installed, then released as a
                                          front end does before it exits, then
                                          TERM: death by the signal, or a
                                          traceback?
    runner_signal_sim.py back-to-back DIR SIG...
                                          those signals sent with no gap during
                                          the run (the run owning its temp base
                                          and owner record): the exit, and
                                          whether the base and record went

Prints its answer and exits 0; a traceback is the failure.
"""
from __future__ import annotations

import errno
import os
import signal
import sys
import threading
import time
from pathlib import Path

if __name__ == "__main__":
    sys.path[0] = str(Path(__file__).resolve().parents[2])

from axltest.runner import run as session  # noqa: E402
from axltest.runner import test as runner  # noqa: E402


class Boom(Exception):
    """The signal, raised as the runner's handler raises it."""


def _runner(d: Path) -> runner._Runner:   # pyright: ignore[reportPrivateUsage]
    r = runner._Runner("axltest", str(d))   # pyright: ignore[reportPrivateUsage]
    r.o.logdir = str(d)
    r.qowner = str(d / "owner")
    return r


def _signal_parent_from_preexec(*sigs: signal.Signals) -> None:
    """Make ctest's preexec (in the child, before exec) signal this process."""
    real = getattr(session, "_as_background_job")

    def preexec(*args: object) -> None:
        real(*args)
        for s in sigs:
            os.kill(os.getppid(), s)

    setattr(session, "_as_background_job", preexec)


def start_race(d: Path) -> None:
    def boom(_signum: int, _frame: object) -> None:
        raise Boom

    signal.signal(signal.SIGTERM, boom)
    _signal_parent_from_preexec(signal.SIGTERM)
    s = session.Sessions()
    try:
        s.start("run", d / "out.txt", os.environ, ["sleep", "30"])
    except Boom:
        pass
    held = s.pid("run") is not None
    s.kill_all()
    print("held" if held else "orphaned")


def start_two(d: Path) -> None:
    r = _runner(d)
    _signal_parent_from_preexec(signal.SIGTERM, signal.SIGINT)
    print(r.run_ctest([], ["sleep", "30"], "", "1"))


def eio(d: Path) -> None:
    r = _runner(d)

    def dead_tty(*_lines: str) -> None:
        raise OSError(errno.EIO, os.strerror(errno.EIO))

    setattr(runner, "err", dead_tty)
    def hangup() -> None:
        signal.pthread_sigmask(signal.SIG_BLOCK, session.TRAPPED)
        os.kill(os.getpid(), signal.SIGHUP)

    threading.Timer(0.5, hangup).start()
    print(r.run_ctest([], ["sleep", "30"], "", "1"))


def back_to_back(d: Path, sigs: list[str]) -> None:
    r = _runner(d)
    base = d / "base"
    base.mkdir()
    real = r.sessions.start
    nums = [signal.Signals[f"SIG{x}"] for x in sigs]

    def burst() -> None:
        # The sender takes none itself: they are the main thread's.
        signal.pthread_sigmask(signal.SIG_BLOCK, session.TRAPPED)
        for n in nums:
            os.kill(os.getpid(), n)

    def start(name: str, out: Path, env: object, argv: list[str],
              cwd: Path | None = None) -> int:
        # The setup fixture's work: the owner record names this run's ctest.
        pid = real(name, out, os.environ, argv, cwd)
        Path(r.qowner).write_text(f"{pid}\n")
        threading.Timer(0.5, burst).start()
        return pid

    setattr(r.sessions, "start", start)
    rc = r.run_ctest([], ["sleep", "30"], str(base), "0")
    print(rc, "base", "left" if base.exists() else "gone", "owner",
          "left" if Path(r.qowner).exists() else "gone")


def nested(d: Path) -> None:
    r = _runner(d)
    r._install_traps()   # pyright: ignore[reportPrivateUsage]
    handler = signal.getsignal(signal.SIGTERM)
    assert callable(handler)

    class Record(list[str]):
        once = True

        def append(self, item: str) -> None:
            super().append(item)
            if self.once:   # INT's handler, run at the check after the append
                self.once = False
                handler(signal.SIGINT, None)

    r.signals = Record()
    try:
        handler(signal.SIGTERM, None)
        print("not interrupted", list(r.signals))
    except runner._Interrupted as e:   # pyright: ignore[reportPrivateUsage]
        print("interrupted", e.args[0], list(r.signals))


def outside(d: Path, where: str) -> None:
    r = _runner(d)
    fired: list[str] = []

    def boom(*_args: object) -> None:
        if not fired:   # once: the take-down's own cleanup must still work
            fired.append(where)
            r.signals.append("INT")   # as the handler records it, then raises
            raise runner._Interrupted("INT")   # pyright: ignore[reportPrivateUsage]

    def no_report(_ct_rc: int, _t0: int) -> int:
        return 0

    setattr(r, "report", no_report)
    if where == "install":
        setattr(r, "_install_traps", boom)
    else:
        setattr(r.sessions, "kill_all", boom)
    print(r.run_ctest([], ["true"], "", "1"))


def partial(d: Path) -> None:
    r = _runner(d)
    real_signal = signal.signal
    sent: list[int] = []

    def install(sig: int, handler: object) -> object:
        old = real_signal(sig, handler)   # type: ignore[arg-type]
        if not sent:   # the first handler is in: its signal arrives now
            sent.append(sig)
            os.kill(os.getpid(), sig)
        return old

    setattr(signal, "signal", install)
    real_take_down = r.sessions.take_down
    seen: list[str] = []

    def take_down() -> None:
        handlers = {signal.getsignal(s) for s in session.TRAPPED
                    if s not in runner.IGNORED_AT_ENTRY}
        seen.append("all" if len(handlers) == 1 and callable(next(iter(handlers)))
                    else "partial")
        real_take_down()

    setattr(r.sessions, "take_down", take_down)
    rc = r.run_ctest([], ["sleep", "30"], "", "1")
    print(rc, seen)


def after(d: Path) -> None:
    def run_then_signal(self: runner._Runner, _argv: object) -> int:   # pyright: ignore[reportPrivateUsage]
        self.o.logdir = str(d)
        self._install_traps()   # pyright: ignore[reportPrivateUsage]
        os.kill(os.getpid(), signal.SIGTERM)   # after the run, before exit
        time.sleep(5)
        return 0

    setattr(runner._Runner, "main", run_then_signal)   # pyright: ignore[reportPrivateUsage]
    print(runner.main([]))


def entry_mask(_d: Path) -> None:
    runner.entry()
    print(" ".join(str(int(s)) for s in sorted(runner.ENTRY_MASK, key=int)))


def released(d: Path) -> None:
    r = _runner(d)
    runner.entry()
    r._install_traps()   # pyright: ignore[reportPrivateUsage]
    runner.release_traps()
    os.kill(os.getpid(), signal.SIGTERM)
    time.sleep(5)
    print("still alive")


if __name__ == "__main__":
    mode, where = sys.argv[1], Path(sys.argv[2])
    if mode == "back-to-back":
        back_to_back(where, sys.argv[3:])
    elif mode == "released":
        released(where)
    elif mode == "entry-mask":
        entry_mask(where)
    elif mode == "partial":
        partial(where)
    elif mode == "after":
        after(where)
    elif mode == "outside":
        outside(where, sys.argv[3])
    elif mode == "nested":
        nested(where)
    else:
        {"start-race": start_race, "start-two": start_two, "eio": eio}[mode](where)
