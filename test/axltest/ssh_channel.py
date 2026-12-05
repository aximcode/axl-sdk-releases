"""ssh_channel.py -- the transcript side of lib/ssh-channel-lib.sh (gone
with its last bash user), the one copy: the lines a scripted ssh-peer.py
login prints for the fixture shell's channels (ssh-server-selftest.c,
`channels=1`), and the helpers the channel suites grade them with. The
message BODIES are axltest.ssh_selftest's (chan_open, chan_req, exec_req,
chan_data, chan_adjust, u32, sstr).

A scripted login's transcript is compared WHOLE, after its
`peer: authenticated`, with its exit (channel_transcript). The server's
channel number is never written into a script: an `@` body takes the one the
peer last saw confirmed."""
from __future__ import annotations

import re
from collections.abc import Sequence

from axltest.ssh_selftest import nsum, transcript_is

__all__ = ["AUTH", "EXIT0", "GOT91", "KEEP", "OPENED", "RCPT", "channel_transcript",
           "disc_count", "got91", "rep", "sink_len", "sink_line"]

AUTH = "peer: authenticated"
# A recipient-only body (EOF, CLOSE) for the confirmed channel.
RCPT = "@00000000"
OPENED = "peer: sent 90 seq=2"
EXIT0 = "peer: got 98 name=exit-status want=0 rest=00000000"
KEEP = "global:keepalive@openssh.com:1,expect:82"
# The confirmation's sender is the server's number for the channel: pinned
# to its shape, the window (0 until the session starts) and maximum packet
# exactly.
GOT91 = r"peer: got 91 sender=[0-9]+ window=0 maxpkt=32768"
_GOT91_RE = re.compile(GOT91)
# The server's DEBUG disconnect line: the console's timestamp and level come
# first, so it is anchored at the `ssh:func:line:` tag and at its END.
_DISC = r"ssh:[a-z_]+:[0-9]+: disconnect: "


def got91(text: str, n: int = 1) -> str:
    """The @n-th (1-based) whole confirmation line in @text, "" when none."""
    found = [ln for ln in text.split("\n") if _GOT91_RE.fullmatch(ln)]
    return found[n - 1] if len(found) >= n else ""


def sink_line(n: int) -> str:
    """The peer's escaped line for the fixture's `sink` report of @n x's."""
    return f'peer: data out "\\nsink {n} {nsum("x", n)}\\n"'


def sink_len(n: int) -> int:
    """That report's length on the wire."""
    return len(f"\nsink {n} {nsum('x', n)}\n")


def rep(n: int, action: str) -> str:
    """@n copies of a script @action, comma-joined."""
    return ",".join([action] * n)


def disc_count(lines: Sequence[str], reason: str) -> int:
    """The server's disconnect lines in @lines whose reason the regex
    @reason matches to the line's end."""
    rx = re.compile(_DISC + reason + "$")
    return sum(1 for ln in lines if rx.search(ln))


def channel_transcript(rc: int, want: int, text: str, lines: Sequence[str]) -> bool:
    """A scripted login exited @want and printed `peer: authenticated`, then
    exactly @lines."""
    return transcript_is(rc, want, text, [AUTH, *lines])
