#!/usr/bin/env python3
"""agent-cases.py -- tools/agent.c's protocol, case by case, against a live guest.

Usage: agent-cases.py HOST PORT ARCH nonest|nested SERIAL_LOG CONSOLE_INPUT

SERIAL_LOG is the guest's console as it comes; CONSOLE_INPUT a FIFO whose
bytes are typed on that console (the nonest cases drive a /console
hand-over through it).

Prints `  PASS: <case>` / `  FAIL: <case> ...` per case and a final
`agent-cases: <p> passed, <f> failed`; exit status 1 on any failure. Every
assertion is exact: a field compared whole, never a substring.
"""
from __future__ import annotations

import dataclasses
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from axl_agent import AgentClient, ExecResult  # noqa: E402
from checks import Cases  # noqa: E402


# A DEBUG AXL app ends with its leak verdict on stderr, timestamped; the
# harness's leak gate depends on it, so it stays, and is removed here as one
# exact whole line before the rest of stderr is compared.
VERDICT = re.compile(r"\d\d:\d\d:\d\d\.\d{6} \[INFO\]  mem: no leaks detected\r\n")


def app_err(r: ExecResult) -> ExecResult:
    """r with an AXL app's leak verdict line removed from its stderr."""
    if r.stderr is None:
        return r
    return dataclasses.replace(r, stderr=VERDICT.sub("", r.stderr, count=1))


CAP = "captured"

# big.txt, staged by test-agent-qemu.sh: UCS-2 with a BOM, an `x` then
# 524,300 U+00E9 -- 1,048,601 UTF-8 bytes, just over the cap, so the 1 MiB
# cut falls INSIDE a two-byte character and must step back to the one
# before it. Kept that small: `type` writing it through the Shell to the
# capture file is the slowest line in the suite under TCG.
BIG_E_COUNT = 524300
BIG = "x" + "\u00e9" * BIG_E_COUNT
STREAM_MAX = 1024 * 1024


def truncated_big() -> str:
    """The longest prefix of BIG whose UTF-8 fits in 1 MiB."""
    n = 0
    for i, ch in enumerate(BIG):
        n += len(ch.encode())
        if n > STREAM_MAX:
            return BIG[:i]
    return BIG
RED = "redirected"


def fields(r: ExecResult) -> tuple[object, ...]:
    return (r.http_status, r.outcome, r.status, r.stdout, r.stdout_state, r.stderr,
            r.stderr_state)


def ran(stdout: str | None, stderr: str | None = "", status: str = "0x0",
        out_state: str = CAP, err_state: str = CAP) -> tuple[object, ...]:
    return (200, "ran", status, stdout, out_state, stderr, err_state)


def nonest_cases(c: Cases, a: AgentClient, arch: str, serial: str, typed: str) -> None:
    info = a.info()
    c.check("/info: protocol, arch, -nonest, 1 ms tick, port, not parked",
            (info.get("agent"), info.get("arch"), info.get("nonest"), info.get("tick_us"),
             info.get("port"), info.get("was_parked")),
            (4, arch, True, 1000, 8080, False))
    c.check("/park under --latency always: the agent drops to the firmware tick, so the relax applies",
            a.park(), "parked tick_us=50000\n")
    info = a.info()
    c.check("... the next request ends the park and restores the 1 ms always-tick",
            (info.get("was_parked"), info.get("tick_us")), (True, 1000))

    # ?output=console: no capture -- the line's output goes to the console
    # (the serial log), as it happens, so a line that crashes or hangs
    # still leaves everything it printed.
    r = a.exec("echo CONSOLE-MARK-7", console=True)
    c.check("exec ?output=console: ran, 0, both streams `console` (null)", fields(r),
            ran(None, None, out_state="console", err_state="console"))
    seen = False
    for _ in range(50):
        if b"CONSOLE-MARK-7" in Path(serial).read_bytes().replace(b"\x00", b""):
            seen = True
            break
        time.sleep(0.1)
    c.check("exec ?output=console: the output is on the serial log", seen, True)
    # POST /console (protocol 4) hands the console to a Shell; what it does
    # there is the pool's to drive (axlvmpool's `console` and `type`, and
    # common-test.sh's typed-script runs). Its refusals, here.
    c.check("/console with a query: 400, nothing handed over",
            a.raw("POST", "/console?x=1", b""), (400, b"agent: /console takes no query\n"))
    status, body = a.raw("POST", "/exec?output=bogus", b"echo x")
    c.check("exec with an unknown query: 400, nothing ran",
            (status, body), (400, b"agent: unknown query `output=bogus` (only output=console)\n"))

    r = a.exec("echo hi")
    c.check("echo: ran, 0, its stdout, empty stderr", fields(r), ran("hi\r\n"))
    c.check("echo: the status reset worked, a wall time is reported, the canary is ok",
            (r.reset_ok, r.execute, 0 <= r.ms < 10000, r.canary, r.shell_exiting),
            (True, "0x0", True, "ok", False))
    # A Ctrl-C landing in the line's program (the fixture signals the Shell's
    # break, then waits): the program hands the break back to the Shell as it
    # exits, and the agent -- as POSIX system(3) -- takes it for the line, not
    # for itself. It must not end the agent, which serves every later line.
    rc_line = a.exec(r"fs0:\shell-status-selftest.efi ctrlc 130")
    c.check("a line a Ctrl-C ended: ran, 0x82, and the agent still serves",
            (rc_line.http_status, rc_line.outcome, rc_line.status, a.ping()),
            (200, "ran", "0x82", "pong\n"))
    r = a.exec(r"fs0:\sexitb.nsh")
    c.check("a script's exit /b 3 ends only the script: ran 0x3, the Shell is not exiting",
            (r.http_status, r.outcome, r.status, r.shell_exiting), (200, "ran", "0x3", False))
    c.check("UTF-8 survives the UCS-2 capture", fields(a.exec("echo café")), ran("café\r\n"))
    c.check("start-up: a value-taking option given none",
            fields(app_err(a.exec(r"fs0:\agent.efi --port"))),
            ran("", "agent: --port needs a value\r\n", status="0x2"))
    c.check("start-up: a port with trailing junk",
            fields(app_err(a.exec(r"fs0:\agent.efi --port 8080x"))),
            ran("", "agent: bad port 8080x (1..65535)\r\n", status="0x2"))
    c.check("start-up: a capture directory that cannot be written (the probe)",
            fields(app_err(a.exec(r"fs0:\agent.efi --out fs0:\no-such-dir"))),
            ran("", "agent: the capture directory fs0:\\no-such-dir is not writable\r\n",
                status="0x2"))
    c.check("start-up: a rooted --out resolves on the current volume, then the probe",
            fields(app_err(a.exec(r"fs0:\agent.efi --out \no-such-dir"))),
            ran("", "agent: the capture directory \\no-such-dir is not writable\r\n",
                status="0x2"))
    c.check("start-up: a relative --out resolves against the current directory",
            fields(app_err(a.exec(r"fs0:\agent.efi --out no-such-dir"))),
            ran("", "agent: the capture directory no-such-dir is not writable\r\n",
                status="0x2"))
    # (`type` would print them as `.`: the line carries them to echo.)
    c.check("control characters are relayed, escaped in the JSON (ESC, U+0001)",
            fields(a.exec("echo a\x1b[0mb\x01c")), ran("a\x1b[0mb\x01c\r\n"))
    c.check("an app's status",
            fields(app_err(a.exec(r"fs0:\exit-status-selftest.efi 3"))),
            ran("exit-status-selftest: arming 0x3, returning rc=1\r\n", status="0x3"))
    c.check("an unknown command did not run",
            fields(a.exec("no-such-command")), (200, "not-run", "0xE", "", CAP, "", CAP))
    c.check("stderr is captured on its own",
            fields(app_err(a.exec(r"fs0:\agent.efi --bogus"))),
            ran("", "agent: unknown option --bogus\r\n", status="0x2"))

    a.exec("echo noisy")
    c.check("a silent line after a noisy one returns nothing, never the earlier output",
            fields(a.exec("cd .")), ran(""))
    c.check("a line redirecting stdout itself: stdout redirected",
            fields(a.exec(r"echo mine > fs0:\mine.txt")), ran(None, out_state=RED))
    c.check("... and its redirect was honoured (type adds a line end)",
            fields(a.exec(r"type fs0:\mine.txt")), ran("mine\r\n\r\n"))
    c.check("an appended-redirect spelling (>>a) is seen too",
            fields(a.exec(r"echo more >>a fs0:\asc.txt")), ran(None, out_state=RED))
    c.check("1> is a stdout redirect",
            fields(a.exec(r"echo a 1> fs0:\r1.txt")), ran(None, out_state=RED))
    c.check(">v (to a variable) is a stdout redirect",
            fields(a.exec("echo a >v AXLAGENTV")), ran(None, out_state=RED))
    c.check("2>> is a stderr redirect",
            fields(app_err(a.exec(r"fs0:\agent.efi --bogus 2>> fs0:\r2.txt"))),
            ran("", None, status="0x2", err_state=RED))
    c.check('a quoted ">" is not an operator',
            fields(a.exec('echo ">"')), ran(">\r\n"))
    c.check("an escaped ^> is not an operator",
            fields(a.exec("echo a ^> b")), ran("a > b\r\n"))
    c.check("a comment-only line: ran, nothing captured or placed",
            fields(a.exec("# only a comment")), ran(""))
    # The client owns the timeout (contract): this line is slow on AARCH64.
    slow = AgentClient(a.host, a.port, timeout=300.0)
    big = slow.exec(r"type fs0:\big.txt")
    slow.close()
    c.check("over 1 MiB: truncated, cut at a character boundary",
            (big.http_status, big.outcome, big.stdout_state, big.stdout == truncated_big()),
            (200, "ran", "truncated", True))
    c.check("a line redirecting stderr itself: stderr redirected, stdout captured",
            fields(app_err(a.exec(r"fs0:\agent.efi --bogus 2> fs0:\e.txt"))),
            ran("", None, status="0x2", err_state=RED))
    c.check("a comment does not swallow the capture",
            fields(a.exec("echo hi # a comment")), ran("hi\r\n"))
    c.check("an escaped # is not a comment",
            fields(a.exec("echo a^#b")), ran("a#b\r\n"))
    c.check("a pipe: the last segment's stdout is captured",
            fields(app_err(a.exec(r"echo hello | fs0:\exit-status-selftest.efi 5"))),
            ran("exit-status-selftest: arming 0x5, returning rc=1\r\n", status="0x5"))
    c.check("a stderr redirect in an EARLIER pipe segment leaves the last one captured",
            fields(app_err(a.exec(r"fs0:\agent.efi --bogus 2> fs0:\e2.txt | echo after"))),
            # 0x2 is the Shell's own report (measured): the builtin echo ending
            # the pipe leaves the first segment's %lasterror% in place.
            ran("after\r\n", status="0x2"))

    c.check("exit is refused, nothing run",
            (a.exec("exit").http_status, a.ping()), (403, "pong\n"))
    c.check("exit's refusal text, any spelling",
            a.exec('e"xit" 3').error,
            "agent: refused: exit would end the Shell the agent runs in\n")
    for name, body, reason in (
            ("empty line", b"", "an empty line"),
            ("blank line", b"  \t ", "a blank line"),
            ("a newline in the line", b"echo a\necho b", "a CR, LF or NUL in the line"),
            ("a CR in the line", b"echo a\r", "a CR, LF or NUL in the line"),
            ("a NUL in the line", b"echo a\x00b", "a CR, LF or NUL in the line"),
            ("invalid UTF-8", b"echo \xff\xfe", "invalid UTF-8"),
            ("4001 bytes", b"echo " + b"x" * 3996, "a line over 4000 bytes"),
            ("an unclosed quote", b'echo "abc', "an unclosed quote"),
            ("a quoted # is still a comment: unclosed as the Shell sees it",
             b'echo "a#b"', "an unclosed quote"),
            ("a final ^", b"echo a^", "a final ^ escapes nothing")):
        st, txt = a.raw("POST", "/exec", body)
        c.check(f"400: {name}", (st, txt.decode(errors="replace")), (400, f"agent: {reason}\n"))
    c.check("4000 bytes runs", fields(a.exec("echo " + "x" * 3995)), ran("x" * 3995 + "\r\n"))
    c.check("unknown path: 404", a.raw("GET", "/nope")[0], 404)
    c.check("still serving after all of it", a.ping(), "pong\n")

    # The capture directory's volume renamed under the agent (as removing a
    # hot-plugged USB stick renumbers volumes): it finds its directory again
    # by a marker file, rather than failing every later line.
    a.exec("map fs9 fs0:")
    a.exec("map -d fs0:")
    r = a.exec("echo moved")
    c.check("the capture volume renamed (fs0: unmapped, fs9: left): the agent follows it",
            (r.http_status, r.stdout, r.stdout_state), (200, "moved\r\n", CAP))
    a.exec("map fs0 fs9:")
    a.exec("map -d fs9:")
    r = a.exec("echo back")
    c.check("... and back again", (r.http_status, r.stdout), (200, "back\r\n"))

    # The canary must never mistake user state for a poisoned Shell: each of
    # these once read as one and refused every later line forever.
    a.exec("alias cd echo")
    r = a.exec("echo x")
    # echo writes its own status, so it reads RAN though the reset was skipped.
    c.check("an alias named cd (status reset skipped): canary ok, not exiting",
            (r.outcome, r.reset_ok, r.canary, r.shell_exiting), ("ran", False, "ok", False))
    a.exec("alias -d cd")
    r = a.exec(r"rm -q fs0:\*.canary.nsh")
    c.check("the canary script deleted by a line: rewritten, ok, not exiting",
            (r.canary, r.shell_exiting), ("ok", False))
    a.exec("alias set echo")
    r = a.exec("echo y")
    # Measured: an alias does not reach the canary script's built-in `set`.
    c.check("an alias named set does not reach the canary's built-in: ok, not exiting",
            (r.stdout, r.canary, r.shell_exiting), ("y\r\n", "ok", False))
    a.exec("alias -d set")

    console_cases(c, a, serial, typed)

    # LAST: an `exit` inside a script poisons the Shell (measured: later
    # scripts are cut short reporting RAN 0, and the Shell exits when the
    # agent returns). The agent's canary sees it; nothing after it may
    # report a result.
    # The poisoning script turns nonesting off first: the canary must still
    # be run in the agent's own Shell, or the exit would go unseen.
    r = a.exec(r"fs0:\snest.nsh")
    c.check("an exit inside a script, after `set nonesting False`: this answer says the Shell is exiting",
            (r.http_status, r.outcome, r.canary, r.shell_exiting), (200, "ran", "poisoned", True))
    st, txt = a.raw("POST", "/exec", b"echo after")
    c.check("... and every later line is refused, nothing run",
            (st, txt.decode()),
            (409, "agent: the Shell is exiting (an exit ran): restore or reset the machine\n"))
    c.check("... /info says so", a.info().get("shell_exiting"), True)
    c.check("... and /console is refused the same way",
            a.raw("POST", "/console", b""),
            (409, b"agent: the Shell is exiting (an exit ran): restore or reset the machine\n"))
    c.check("/quit answers before the agent stops", a.quit(), "bye\n")


# The console hand-over's two lines, as `axlvmpool console` parses them
# (axlvmpool cli/console.rs CONSOLE_MARKER / CONSOLE_END): the agent's
# contract with the pool, CRLF included.
CONSOLE_MARKER = b"AXL-AGENT-CONSOLE"
CONSOLE_END = b"AXL-AGENT-CONSOLE-END"
# A terminal escape sequence, and a Shell prompt at a line's start (`Shell> `
# or `FS0:\> `), as `axlvmpool console` reads them.
ANSI = re.compile(rb"\x1b(?:\[[0-9;?]*[ -/]*[@-~]|[@-Z\\-_])")
PROMPT = re.compile(rb"\n(?:Shell|[A-Za-z][A-Za-z0-9]*:[^\r\n]*)> ")


def console_since(serial: str, start: int) -> bytes:
    """The serial log from byte @start on, NULs and escape sequences dropped."""
    return ANSI.sub(b"", Path(serial).read_bytes()[start:].replace(b"\x00", b""))


def wait_console(serial: str, start: int, done: re.Pattern[bytes], within_s: float) -> bytes:
    """The console since @start once @done matches it, or as it stands at the bound."""
    end = time.monotonic() + within_s
    while True:
        text = console_since(serial, start)
        if done.search(text) or time.monotonic() > end:
            return text
        time.sleep(0.1)


def console_cases(c: Cases, a: AgentClient, serial: str, typed: str) -> None:
    """POST /console: the marker line, a Shell on the console that a typed
    `exit` ends, the end line, and the agent serving again. @typed is the
    console's input (a FIFO the test's serial bridge reads)."""
    start = len(Path(serial).read_bytes())
    c.check("/console: 200, the console handed over", a.raw("POST", "/console", b""),
            (200, b"console\n"))
    marker = re.escape(CONSOLE_MARKER) + rb"\r\n"
    text = wait_console(serial, start, re.compile(marker + rb"(?:.|\n)*" + PROMPT.pattern), 60.0)
    lines = text.split(b"\n")
    at = text.find(CONSOLE_MARKER + b"\r\n")
    c.check("/console: `AXL-AGENT-CONSOLE` CRLF, a whole line, once -- then the Shell's prompt",
            (lines.count(CONSOLE_MARKER + b"\r"), at >= 0 and bool(PROMPT.search(text, at))),
            (1, True))
    with open(typed, "wb") as f:
        f.write(b"exit\r")
    end = re.escape(CONSOLE_END) + rb"\r\n"
    text = wait_console(serial, start, re.compile(end), 60.0)
    lines = text.split(b"\n")
    at = {k: lines.index(k + b"\r") if k + b"\r" in lines else -1 for k in (CONSOLE_MARKER, CONSOLE_END)}
    c.check("a typed exit ends it: `AXL-AGENT-CONSOLE-END` CRLF, a whole line, once, after the marker",
            (lines.count(CONSOLE_END + b"\r"), 0 <= at[CONSOLE_MARKER] < at[CONSOLE_END]), (1, True))
    info = a.info()
    c.check("... and the agent serves again, its Shell still -nonest",
            (info.get("nonest"), info.get("shell_exiting")), (True, False))
    r = a.exec("echo after-console")
    c.check("... a line after the console runs as before", fields(r), ran("after-console\r\n"))


def nested_cases(c: Cases, a: AgentClient, arch: str) -> None:
    info = a.info()
    c.check("/info under a nesting Shell: nonest false",
            (info.get("agent"), info.get("arch"), info.get("nonest")), (4, arch, False))
    r = a.exec("echo hi")
    c.check("a nesting Shell cannot say whether a line ran: unknown, output still captured",
            (r.http_status, r.outcome, r.stdout, r.stdout_state, r.canary),
            (200, "unknown", "hi\r\n", CAP, "skipped"))
    r = a.exec("no-such-command")
    c.check("nested: a line the Shell never ran left no capture file: lost, not empty",
            (r.http_status, r.outcome, r.stdout, r.stdout_state, r.stderr, r.stderr_state),
            (200, "unknown", None, "lost", None, "lost"))
    r = app_err(a.exec(r"fs0:\agent.efi --bogus"))
    c.check("nested: an app's status and stderr are still reported, outcome unknown",
            (r.http_status, r.outcome, r.status, r.stdout, r.stderr),
            (200, "unknown", "0x2", "", "agent: unknown option --bogus\r\n"))
    park_cases(c, a)
    c.check("nested: /quit answers", a.quit(), "bye\n")


def park_cases(c: Cases, a: AgentClient) -> None:
    """POST /park. This guest's agent runs --latency firmware: no request of
    its own holds a finer tick, so the relax is in force the moment /park
    answers, and the found tick is the firmware's 10 ms."""
    c.check("/park: the default relaxes the tick to 50 ms", a.park(), "parked tick_us=50000\n")
    info = a.info()
    c.check("... the next request found it parked, and ended the park before it ran",
            (info.get("was_parked"), info.get("tick_us")), (True, 10000))
    info = a.info()
    c.check("... and the one after that found it unparked",
            (info.get("was_parked"), info.get("tick_us")), (False, 10000))
    c.check("/park?tick_ms=20", a.park(20), "parked tick_us=20000\n")
    c.check("a second /park replaces the first", a.park(80), "parked tick_us=80000\n")
    c.check("/ping while parked", a.ping(), "pong\n")
    info = a.info()
    c.check("... /ping ended the park", (info.get("was_parked"), info.get("tick_us")),
            (False, 10000))
    a.park()
    r = a.exec("echo parked-line")
    c.check("/exec while parked runs the line", (r.http_status, r.stdout), (200, "parked-line\r\n"))
    c.check("... and the park was over after it", a.info().get("was_parked"), False)
    a.park()
    st, txt = a.raw("GET", "/no-such-path")
    c.check("an unknown path while parked: 404", st, 404)
    c.check("... and it ended the park too", a.info().get("was_parked"), False)
    a.park()
    st, txt = a.raw("POST", "/park?tick_ms=0", b"")
    c.check("a refused /park while parked: 400, and the earlier park is over too",
            (st, txt.decode(), a.info().get("was_parked")),
            (400, "agent: tick_ms must be 1..100\n", False))
    c.check("/park?tick_ms=30&tick_ms=40: the last applies", a.park_raw("tick_ms=30&tick_ms=40"),
            (200, "parked tick_us=40000\n"))
    c.check("/park?&tick_ms=60&: empty pairs are nothing", a.park_raw("&tick_ms=60&"),
            (200, "parked tick_us=60000\n"))
    for q, why in (("tick_ms=0", "tick_ms must be 1..100"), ("tick_ms=101", "tick_ms must be 1..100"),
                   ("tick_ms=", "tick_ms must be 1..100"), ("tick_ms=5x", "tick_ms must be 1..100"),
                   ("bogus=1", "unknown parameter bogus"), ("tick_ms=5&x=1", "unknown parameter x"),
                   ("tick_ms=5&&x", "unknown parameter x")):
        st, txt = a.raw("POST", f"/park?{q}", b"")
        c.check(f"/park?{q}: 400, nothing parked", (st, txt.decode(), a.info().get("was_parked")),
                (400, f"agent: {why}\n", False))


def main() -> int:
    host, port, arch, mode = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
    serial, typed = sys.argv[5], sys.argv[6]
    c = Cases()
    a = AgentClient(host, port)
    try:
        a.wait_ready(120.0)
        if mode == "nonest":
            nonest_cases(c, a, arch, serial, typed)
        else:
            nested_cases(c, a, arch)
    except Exception as e:  # a dead agent is a failure, reported, never a crash
        print(f"  FAIL: agent ({mode}) stopped answering: {type(e).__name__}: {e}")
        c.failed += 1
    finally:
        a.close()
    print(f"agent-cases: {c.passed} passed, {c.failed} failed")
    return 0 if c.failed == 0 and c.passed > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
