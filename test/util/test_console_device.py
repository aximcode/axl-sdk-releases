"""The console device (axl-console-device) taking over and giving back a
firmware console, on DEBUG OVMF with a GPU: each row loads a driver at a
Shell prompt, types at it, and judges the frame (analyze-console-device-shot.py)
and the console, with no firmware fatal in the DEBUG log (Release OVMF
compiles the ASSERTs out, so it could not gate that half).

Ported from test-console-device-{takeover,fbcon,input,fbcon-life}-qemu.sh,
which booted DEBUG OVMF once per scenario (16 boots, ~460 s over four tests).
Here one lease runs every pooled row (screen.capture: a console hand-over
and a restore per row, no boot), and the waits are gates on the console
where the driver prints one, not fixed sleeps from QEMU's start.

The take-over rows: the device evicts GraphicsConsole, so a line wider than
its grid wraps there and nothing reaches x >= 660 (a GraphicsConsole still
painting would put it there -- wide_echo); restore self-uninstalls
and the restored ConOut paints again (a broken restore wedges on the first
OutputString, the use-after-free this first caught); passthrough skips the
eviction so the firmware console co-paints; the 142x44 grid survives a Shell
scroll (PRECACHE_SMALL makes ConsoleLogger cache 80x25 first, so the stale
RowsPerScreen ASSERT is deterministic). The input rows: take_input relays
keys once (ver runs), and three uninstall shapes restore cleanly, cycle three
times in one boot. fbcon: renders full screen, keys reach `edit`, a guest
Ctrl+C does not stop its render loop; Ctrl+\\ restores the firmware console,
even behind 70 unread keys while the Shell is stalled (the device filters
keys as they ARRIVE); a re-run reaps the lingering instance; -d/-g reach the
device's input gate through the launcher.

The bash tests SKIPPED without a DEBUG OVMF or Pillow (the analyzer's); both
are a FAIL here, as no pool is.

fbcon's auto-restore when its hosted Shell EXITS stays booted
(test_fbcon_exit): on a lease the Shell is a nested one the agent started,
and its exit leaves the agent's Shell protocol installed -- not the "back to
the boot manager" the restore exists for.
"""
from __future__ import annotations

import contextlib
import os
import re
import subprocess
from pathlib import Path

import pytest

from axltest import Guest
from axltest.screen import FIRMWARE_FATAL_RE, SNAP, ShotCase, run_shot_case

pytestmark = [pytest.mark.arch("x64"), pytest.mark.local_only,
              pytest.mark.builds("console-device-smoke", "console-device-restore-smoke",
                                 "console-device-wide-smoke", "console-device-passthrough-smoke",
                                 "console-device-input-smoke", "console-device-input-restore-smoke",
                                 "console-device-wide-restore-smoke", "console-device-cycle-smoke",
                                 "fbcon")]

TREE = Path(__file__).resolve().parents[2]
ANALYZER = TREE / "test" / "integration" / "analyze-console-device-shot.py"
RESTORED = "firmware console RESTORED after uninstall"   # 24 lines once restored
INSTALLED = "console device installed"                   # axl_debug: AXL_LOG_LEVEL=debug
UNINSTALLED = "console device uninstalled"
# fbcon's last line as it leaves, drawn by the RESTORED console (a stale fan-out
# entry faults on it): later than UNINSTALLED.
LEFT = r"\[fbcon\] firmware console restored -- run"
VER = ("v", "e", "r", "ret")
DEBUG = "set AXL_LOG_LEVEL debug"
FBCON = "tools/fbcon.efi"


def drv(name: str) -> str:
    return f"drivers/{name}.efi"


def load(name: str) -> tuple[str, ...]:
    return (f"load {name}.efi",)


def keys(text: str) -> tuple[str, ...]:
    return tuple(text.split())


def wide_echo(n: int) -> tuple[str, ...]:
    """`echo` of @n x's: a line wider than the grid, which the grid wraps --
    so ink past the grid's right edge can only be a firmware console still
    painting (eviction failed). `ver`'s lines are all shorter than 80
    columns, so they could not tell (the bash test leaned on them and passed
    with the eviction removed)."""
    return (*keys("e c h o spc"), *("x",) * n, "ret")


CASES = [
    # -- take-over ----------------------------------------------------------
    ShotCase("take_over", drv("console-device-smoke"), load("console-device-smoke"), settle=2,
             keys=wide_echo(100), prove_typed=True, key_settle=1),
    ShotCase("restore", drv("console-device-restore-smoke"), load("console-device-restore-smoke"),
             ready=RESTORED, ready_count=24, settle=1, analyze=("--restored",)),
    ShotCase("passthrough", drv("console-device-passthrough-smoke"),
             load("console-device-passthrough-smoke"), ready="PASSTHROUGH co-paint probe",
             settle=1, analyze=("--passthrough",)),
    ShotCase("wide_geometry", drv("console-device-wide-smoke"), load("console-device-wide-smoke"),
             settle=2, keys=keys("d h ret " * 5), prove_typed=True, key_settle=1, analyze=("--wide",)),
    # -- input --------------------------------------------------------------
    ShotCase("input_relay", drv("console-device-input-smoke"), load("console-device-input-smoke"),
             settle=2, keys=VER, prove_typed=True, key_settle=1, analyze=("--input",)),
    ShotCase("input_restore", drv("console-device-input-restore-smoke"),
             load("console-device-input-restore-smoke"), ready=RESTORED, ready_count=24, settle=1,
             analyze=("--restored",)),
    ShotCase("wide_restore", drv("console-device-wide-restore-smoke"),
             load("console-device-wide-restore-smoke"), ready=RESTORED, ready_count=24, settle=1,
             analyze=("--restored",)),
    ShotCase("cycle", drv("console-device-cycle-smoke"), load("console-device-cycle-smoke"),
             ready=RESTORED, ready_count=24, settle=1, analyze=("--restored",),
             console=(("cycle restore OK", 2),)),
    # -- fbcon --------------------------------------------------------------
    ShotCase("fbcon", FBCON, (DEBUG, "fbcon.efi"), ready=INSTALLED, settle=1, keys=VER,
             prove_typed=True, key_settle=1, analyze=("--fbcon",)),
    ShotCase("fbcon_edit_type", FBCON, (DEBUG, "fbcon.efi"), ready=INSTALLED, settle=1,
             keys=(*keys("e d i t ret"), 2.0, SNAP, *keys("a b c d e f g h")), key_settle=2,
             changed=(16, 32, 40), analyze=("--fbcon-edit",)),
    ShotCase("fbcon_ctrlc", FBCON, (DEBUG, "fbcon.efi"), ready=INSTALLED, settle=1,
             keys=(*keys("e c h o spc 1 ret ctrl-c"), 2.0, SNAP,
                   *keys("e c h o spc 2 ret e c h o spc 3 ret e c h o spc 4 ret")), key_settle=2,
             changed=(80, 800, 200), analyze=("--fbcon-ctrlc",)),
    # -- fbcon's lifecycle: judged on the console (fbcon paints a full frame
    #    either way, so the frame cannot tell a torn-down fbcon from a live one)
    ShotCase("fbcon_leave", FBCON, (DEBUG, "fbcon.efi"), ready=INSTALLED, settle=1,
             keys=("ctrl-backslash", re.compile(LEFT), 0.5), prove_typed=True, analyze=None,
             console=(("fbcon: Ctrl.*restoring the firmware console", 1), (UNINSTALLED, 1))),
    # The Shell stalled for 90 s, 70 keys typed ahead (more than the device's
    # 63-key ring), then Ctrl+\: it arrives behind them and still restores.
    ShotCase("fbcon_leave_busy", FBCON, (DEBUG, "fbcon.efi"), ready=INSTALLED, settle=1,
             keys=(*keys("s t a l l spc 9 0 0 0 0 0 0 0 ret"), *("y",) * 70, "ctrl-backslash"),
             done=LEFT, key_settle=2, analyze=None,
             console=(("fbcon: Ctrl.*restoring the firmware console", 1), (UNINSTALLED, 1))),
    # Ctrl+\ leaves the driver resident; a second fbcon.efi must reap it and
    # take over afresh.
    ShotCase("fbcon_reload", FBCON, (DEBUG, "fbcon.efi"), ready=INSTALLED, settle=1,
             keys=("ctrl-backslash", re.compile(LEFT), 0.5, *keys("f b c o n dot e f i ret")),
             done=INSTALLED, done_count=2, key_settle=2, analyze=None,
             console=(("reaped [1-9][0-9]* prior fbcon", 1),)),
    ShotCase("fbcon_gate_opts", FBCON, (DEBUG, "fbcon.efi -d 55 -g 12"), ready=INSTALLED, settle=2,
             analyze=None, console=((r"input gate: debounce=55 ms, min_gap=12 ms", 1),)),
]


@pytest.mark.est(6)
@pytest.mark.guest("gpu_input_debug")
@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_console_device(guest: Guest, axl_build: Path, tmp_path: Path, case: ShotCase) -> None:
    run_shot_case(guest, axl_build, tmp_path, case, ANALYZER)


# Boots its own QEMU. The lease beside it is for the skip cache and the
# selector: a host test's key has no firmware in it, and the class's names the
# DEBUG OVMF, Shell and QEMU this boot finds too (the overrides of where are
# dropped; PATH and XDG_DATA_HOME are the service's as much as ours), and the
# image it runs is staged there, so its observed record names it.
@pytest.mark.est(27)
@pytest.mark.guest("gpu_input_debug")
def test_fbcon_exit(guest: Guest, axl_build: Path, tmp_path: Path) -> None:
    """Typing `exit` in the Shell fbcon took over removes that Shell's
    protocol; fbcon's render timer sees it and restores the firmware console,
    so the boot manager (a re-launched EFI Internal Shell) gets a working one."""
    guest.stage(axl_build / FBCON)
    ser, dbg = tmp_path / "serial.log", tmp_path / "debug.log"
    env = {k: v for k, v in os.environ.items() if k not in ("AXL_OVMF_DEBUG_DIR", "EDK2_DIR", "QEMU_DIR")}
    p = subprocess.Popen(
        ["timeout", "160", str(TREE / "scripts" / "run-qemu.sh"), "--arch", "X64", "--firmware",
         "debug", "--screenshot", str(tmp_path / "shot.png"), "--debugcon", str(dbg),
         "--serial-log", str(ser), "--setvar", "AXL_LOG_LEVEL=debug", "--sendkey", "e x i t ret",
         str(axl_build / FBCON)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env={**env, "SHOT_WAIT": "22"})
    try:
        out, _ = p.communicate()
    except BaseException:
        p.terminate()          # TERM, never KILL: run-qemu.sh's trap ends its QEMU
        with contextlib.suppress(subprocess.TimeoutExpired):
            p.communicate(timeout=30)
        raise
    console = ser.read_text(errors="replace") if ser.is_file() else ""
    firmware = dbg.read_text(errors="replace") if dbg.is_file() else ""
    assert "EntryPoint=" in firmware and "fbcon.efi" in firmware, \
        f"the DEBUG log shows no load of fbcon.efi: the fatal check could not see\n{out}"
    fatals = [ln for ln in firmware.splitlines() if FIRMWARE_FATAL_RE.search(ln)]
    assert not fatals, f"firmware fatal: {fatals}"
    assert "fbcon: hosted shell exited -- restoring the firmware console" in console, \
        f"run-qemu.sh exit {p.returncode}\n{out}\n{console[-3000:]}"
    assert UNINSTALLED in console, console[-3000:]
