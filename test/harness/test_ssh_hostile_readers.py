"""axltest.ssh_hostile: the hostile suites' readers, pinned on literal lines."""
from __future__ import annotations

import socket

import pytest

from axltest.ssh_hostile import (est_to_port, knock_fields, penalty_guest_times, proc_state,
                                 hold_closed_ms)

HOST = "10.0.2.2"
ACT = "10:00:00.100000 [INFO]  ssh: activating penalty of 24 seconds for 10.0.2.2: failed authentication"
DROP = ("10:00:{s:02d}.5 [DEBUG] ssh:on_accept:812: drop connection from 10.0.2.2:4{s:04d} "
        "penalty: failed authentication")
ACCEPT = "10:00:{s:02d}.9 [INFO]  ssh: Accepted password for pwuser from 10.0.2.2 port 5{s:04d}"


def test_the_penalty_times_are_relative_to_the_first_activation() -> None:
    lines = ["noise", ACT, DROP.format(s=5), DROP.format(s=20), ACCEPT.format(s=23),
             DROP.format(s=40), ACCEPT.format(s=50)]
    assert penalty_guest_times(lines, HOST) == (24, 20, 23, 2)


def test_no_admission_after_the_activation_reads_minus_one() -> None:
    assert penalty_guest_times([ACT, DROP.format(s=3)], HOST) == (24, 3, -1, 1)


def test_no_refusal_reads_minus_one_and_none_counted() -> None:
    assert penalty_guest_times([ACT, ACCEPT.format(s=30)], HOST) == (24, -1, 30, 0)


def test_no_activation_is_none() -> None:
    assert penalty_guest_times([DROP.format(s=5), ACCEPT.format(s=6)], HOST) is None


def test_lines_before_the_activation_are_not_counted() -> None:
    assert penalty_guest_times([DROP.format(s=0), ACCEPT.format(s=0), ACT, ACCEPT.format(s=9)],
                               HOST) == (24, -1, 9, 0)


@pytest.mark.parametrize("line", [
    ACT.replace("failed authentication", "grace exceeded"),           # another cause
    ACT.replace("10.0.2.2:", "10.0.2.3:"),                            # another source
    ACT.replace("[INFO] ", "[DEBUG]"),                                # another level
    ACT.replace("10:00:00.100000", "1000"),                           # no clock
])
def test_a_reshaped_activation_reads_as_missing(line: str) -> None:
    assert penalty_guest_times([line, ACCEPT.format(s=9)], HOST) is None


@pytest.mark.parametrize("line", [
    DROP.format(s=5).replace("failed authentication", "grace exceeded"),        # another cause
    DROP.format(s=5).replace("from 10.0.2.2:", "from 10.0.2.3:"),               # another source
    DROP.format(s=5).replace("[DEBUG]", "[INFO] "),                             # another level
    DROP.format(s=5).replace("ssh:on_accept:812:", "ssh:"),                     # no func:line
    DROP.format(s=5) + " extra",                                                # a longer line
])
def test_a_reshaped_refusal_is_not_counted(line: str) -> None:
    assert penalty_guest_times([ACT, line, ACCEPT.format(s=9)], HOST) == (24, -1, 9, 0)


@pytest.mark.parametrize("line", [
    ACCEPT.format(s=9).replace("for pwuser", "for root"),         # another user
    ACCEPT.format(s=9).replace("from 10.0.2.2", "from 10.0.2.3"), # another source
    ACCEPT.format(s=9).replace("[INFO] ", "[DEBUG]"),             # another level
    ACCEPT.format(s=9).replace(" port ", " on "),                 # no port word
    ACCEPT.format(s=9).replace("password", "publickey"),          # another method
])
def test_a_reshaped_admission_is_not_the_login(line: str) -> None:
    assert penalty_guest_times([ACT, DROP.format(s=3), line], HOST) == (24, 3, -1, 1)


def test_a_later_activation_does_not_move_the_origin() -> None:
    later = ACT.replace("10:00:00.100000", "10:00:30.0").replace(" 24 ", " 48 ")
    assert penalty_guest_times([ACT, DROP.format(s=5), later, ACCEPT.format(s=40)],
                               HOST) == (24, 5, 40, 1)


def test_a_non_ascii_digit_in_the_seconds_reads_as_missing() -> None:
    assert penalty_guest_times([ACT.replace(" 24 ", " 2\u00b2 "), ACCEPT.format(s=9)],
                               HOST) is None


def test_a_stamp_below_the_activation_crossed_midnight() -> None:
    act = ACT.replace("10:00:00.100000", "23:59:50.0")
    assert penalty_guest_times([act, "00:00:15.0 [INFO]  ssh: Accepted password for pwuser "
                                     "from 10.0.2.2 port 5"], HOST) == (24, -1, 25, 0)


def test_the_knock_line_reads_its_three_fields() -> None:
    assert knock_fields("knock: count=40 closed=31 ident=0 med_ms=19 max_ms=88") == (40, 31, 0)


@pytest.mark.parametrize("text", ["", "knock: count=40 closed=31", "hold: closed after_ms=3"])
def test_a_knock_line_missing_a_field_is_none(text: str) -> None:
    assert knock_fields(text) is None


def test_the_hold_line_reads_its_ms_and_nothing_else_does() -> None:
    assert hold_closed_ms("hold: closed after_ms=3120\n") == 3120
    assert hold_closed_ms("hold: timeout after_ms=20000\n") is None
    assert hold_closed_ms("hold: no identification line (refused)\n") is None


def test_an_established_connection_to_a_port_is_counted_and_a_closed_one_is_not() -> None:
    with socket.socket() as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        assert est_to_port(port) == 0           # the listener alone is not counted
        with socket.create_connection(("127.0.0.1", port)) as c:
            peer, _ = srv.accept()
            with peer:
                assert est_to_port(port) == 1   # the CLIENT side only, not the accepted one
        del c
        assert est_to_port(port) == 0


def test_a_process_state_is_read_past_its_name_and_a_gone_one_is_none() -> None:
    import os
    assert proc_state(os.getpid()) in {"R", "S"}
    assert proc_state(2 ** 22 + 12345) is None
