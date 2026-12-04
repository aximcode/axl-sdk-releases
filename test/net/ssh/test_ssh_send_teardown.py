"""A connection torn down while a FINISHED send's callback is still owed.

axl_tcp_close delivers every send callback it still holds before it returns:
the ones on the wire or queued with AXL_CANCELLED, and one that had already
FINISHED -- retired, its callback scheduled for the next loop iteration but
not yet run -- with the status it finished with. The server's on_sent once
treated only AXL_CANCELLED as "this connection is being torn down", so a
finished send delivered from inside conn_drop's close flushed the
connection's pending packets, found the socket closed, and dropped the
connection AGAIN from inside its own drop: penalty accrued twice and
conn_free ran twice on one connection.

THE WINDOW IS ONE LOOP ITERATION WIDE, so it is held open with a seam rather
than hunted by timing: holdsend=1 (axl_tcp_fail_next_send_schedule) makes the
boot's first finished send take the path AxlTcp takes when the defer queue
AND source table are both full -- its callback then runs only at close.

held-send-drop: that first send is the new connection's identification line
and KEXINIT. The peer (ssh-peer.py kexwait --stage ecdh) receives both,
answers with KEXINIT and KEX_ECDH_INIT, and reads nothing more; the server's
KEX_ECDH_REPLY and NEWKEYS WAIT behind the held send (one in flight per
connection). The peer closes, and on_recv's conn_drop runs with exactly that
state. On the defective code the guest logs the re-entry (finish() fails on
it) and, without the guard, the double free crashed the guest. The
PRECONDITIONS pin that the state really arose: the peer saw nothing after
KEXINIT, the seam fired once and was no real both-pools-full hold, and
conn_drop saw the two frames queued.

Ported from test-ssh-send-teardown-qemu.sh.
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path

import pytest

from axltest import Guest
from axltest.ssh_selftest import SelftestServer, transcript_is

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.builds("ssh-server-selftest", "tools")]

# The seam's own line (tcp, DEBUG -- holdsend=N raises that domain) and the
# REAL both-pools-full error, which an injected hold must never print.
HELD_INJECTED = "async send: completion held (injected by axl_tcp_fail_next_send_schedule)"
HELD_REAL = "async send: cannot schedule the completion callback"
# conn_drop's DEBUG line for exactly the state under test.
DROP_QUEUED = "drop: 2 frame(s) queued behind a send in flight"


@pytest.mark.guest("standard")
@pytest.mark.est(40)
def test_a_held_send_is_owed_when_its_connection_drops(guest: Guest, axl_build: Path,
                                                         tmp_path: Path) -> None:
    missing = [t for t in ("ssh", "ssh-keygen") if shutil.which(t) is None]
    if missing:
        pytest.fail(f"needs {', '.join(missing)} on the host", pytrace=False)
    # The peer's key exchange and 2 s hold, then the liveness login.
    with SelftestServer(guest, axl_build, tmp_path, budgets={"held-send-drop": 8}, grace=60,
                        extra_args="sshloglevel=debug holdsend=1") as srv:
        srv.boot()
        check, log = srv.check, srv.guest_log()
        rc, out = srv.peer("kexwait", "--stage", "ecdh", "--hold", "2", name="held-send-drop")
        # The peer's close reaches the guest as an EOF on_recv acts on; give
        # the drop a moment to be logged before the log is read.
        time.sleep(1)
        injected, real = log.count(HELD_INJECTED), log.count(HELD_REAL)
        queued = log.count(DROP_QUEUED)
        # rx=0 says the held send was THIS connection's first: had the seam
        # held any other, the identification+KEXINIT callback would have run,
        # the reply would have left, and the peer would count its bytes.
        check("held-send-drop PRECONDITION: the peer got the identification line and KEXINIT, "
              "sent KEX_ECDH_INIT, and then received 0 bytes",
              transcript_is(rc, 0, out, ["peer: ecdh init sent", "peer: held rx=0"]),
              f"exit {rc}: {out!r}")
        check("held-send-drop PRECONDITION: the seam held exactly one completion", injected == 1,
              f"{injected}")
        check("held-send-drop CONTROL: no REAL both-pools-full hold happened", real == 0, f"{real}")
        check("held-send-drop PRECONDITION: the drop found 2 frames queued behind a send in "
              "flight (exactly once)", queued == 1, f"{queued}")
        check("held-send-drop: the server still answers a login afterwards",
              srv.good_login("held-send-drop"))
        srv.finish()
        # Over the whole boot, not only before the liveness login.
        real = log.count(HELD_REAL)
        if real:
            pytest.fail(f"held-send-drop CONTROL: a REAL both-pools-full hold happened ({real})",
                        pytrace=False)
