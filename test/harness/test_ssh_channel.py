"""axltest.ssh_channel and the message-body builders in axltest.ssh_selftest:
the one copy of the (deleted) lib/ssh-channel-lib.sh's transcript lines and
helpers, which every channel suite's exact transcripts are built from -- a
wrong one makes every expectation built on it wrong in the same way."""
from __future__ import annotations

import pytest

from axltest.ssh_channel import (AUTH, GOT91, channel_transcript, disc_count, got91, rep,
                                 sink_len, sink_line)
from axltest.ssh_selftest import chan_adjust, chan_req, exec_req, nsum, sstr, u32


def test_u32_is_eight_hex_digits_big_endian() -> None:
    assert (u32(0), u32(80), u32(0x01020304)) == ("00000000", "00000050", "01020304")


def test_an_ssh_string_is_its_byte_length_then_its_bytes() -> None:
    assert sstr("xterm") == "00000005" + "787465726d"
    assert sstr("") == "00000000"
    # Length in BYTES, as the wire counts it: U+00E9 is two.
    assert sstr("é") == "00000002c3a9"


def test_exec_is_a_channel_request_carrying_its_command_string() -> None:
    assert exec_req("echo hi") == chan_req("exec", 1, sstr("echo hi"))


def test_a_channel_request_is_recipient_name_reply_flag_then_its_fields() -> None:
    # RFC 4254 5.4: the confirmed channel's placeholder, the request name as
    # an SSH string, want_reply as one byte, then the type's own fields.
    assert chan_req("shell", 1) == "@00000000" + "00000005" + "7368656c6c" + "01"
    assert chan_req("env", 0, "0011") == "@00000000" + "00000003" + "656e76" + "00" + "0011"


def test_an_adjust_is_the_recipient_then_the_bytes_added() -> None:
    assert chan_adjust(4096) == "@00000000" + "00001000"


def test_got91_is_the_nth_whole_confirmation_line() -> None:
    a = "peer: got 91 sender=3 window=0 maxpkt=32768"
    b = "peer: got 91 sender=4 window=0 maxpkt=32768"
    text = f"peer: authenticated\n{a}\nx {b}\n{b}\n"
    assert (got91(text), got91(text, 2), got91(text, 3)) == (a, b, "")
    # A window that is not 0, or a packet that is not 32768, is not one.
    assert got91("peer: got 91 sender=3 window=1 maxpkt=32768") == ""
    assert GOT91 == r"peer: got 91 sender=[0-9]+ window=0 maxpkt=32768"


def test_the_sink_report_is_its_count_and_sha256_framed_by_newlines() -> None:
    assert sink_line(3) == f'peer: data out "\\nsink 3 {nsum("x", 3)}\\n"'
    # "\nsink 3 " (8) + a SHA-256 in hex (64) + "\n" (1).
    assert sink_len(3) == 73


def test_rep_joins_n_copies_of_an_action() -> None:
    assert (rep(3, "expect:93"), rep(1, "a"), rep(0, "a")) == (
        "expect:93,expect:93,expect:93", "a", "")


def test_a_disconnect_is_counted_by_its_tag_and_reason_at_the_line_end() -> None:
    lines = ["12:00:00.1 [DEBUG] ssh:conn_fail:12: disconnect: protocol error",
             "12:00:00.2 [DEBUG] ssh:conn_fail:12: disconnect: protocol error, twice",
             "disconnect: protocol error",
             "12:00:00.3 [DEBUG] ssh:chan_on_data:9: disconnect: channel: nonexistent channel"]
    assert disc_count(lines, "protocol error") == 1
    assert disc_count(lines, "channel: nonexistent channel") == 1
    assert disc_count(lines, ".*") == 3


@pytest.mark.parametrize(("rc", "text", "ok"), [
    (0, f"{AUTH}\npeer: sent 90 seq=2\n", True),
    (4, f"{AUTH}\npeer: sent 90 seq=2\n", False),            # the right lines, wrong exit
    (0, "peer: sent 90 seq=2\n", False),                      # never authenticated
    (0, f"{AUTH}\npeer: sent 90 seq=2\npeer: closed\n", False),  # one line more
])
def test_a_channel_transcript_is_authenticated_then_exactly_its_lines(rc: int, text: str,
                                                                      ok: bool) -> None:
    assert channel_transcript(rc, 0, text, ["peer: sent 90 seq=2"]) is ok
