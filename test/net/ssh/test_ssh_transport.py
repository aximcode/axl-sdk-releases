"""AxlSsh P1 transport, graded by a real ssh(1).

WHY ssh(1) AND NOT A CLIENT OF OUR OWN: most AXL protocols never get a second
implementation to test against, so a codec bug that is self-consistent passes
both ends of our own tests. SSH has OpenSSH. An exchange hash computed
wrongly, a KDF letter swapped, or the two ChaCha20 keys in the wrong order
all round-trip perfectly against ourselves and fail HERE.

P1 ENDS AT THE AUTH BOUNDARY: the fixture runs bare (an authorized key no
client holds, no credentials), completes key exchange, switches on the
cipher, accepts the service request, and refuses every authentication. So
ssh(1) is EXPECTED to end refused; the PASS condition is "got far enough to
be refused", not "logged in".

The PROTOCOL assertions read ssh's own -vvv transcript, never the guest's
log: a guest that graded its own wire protocol would prove nothing about
what reaches a peer. The teardown is now graded too (SelftestServer.finish:
the loop quits on its finish timer, no re-entry, heap and leak verdicts),
where the bash test stopped at the last handshake.

Ported from test-ssh-transport-qemu.sh.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from axltest import Guest
from axltest.ssh_selftest import SelftestServer

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.builds("ssh-server-selftest", "tools")]

# (what ssh(1) shows, a fixed string or an ERE) -- each its own check.
CHECKS: tuple[tuple[str, str, bool], ...] = (
    ("version exchange: ssh(1) read our identification line",
     "remote software version AxlSsh_1.0", False),
    ("KEXINIT: curve25519-sha256 negotiated", "kex: algorithm: curve25519-sha256", False),
    ("KEXINIT: ssh-ed25519 host key negotiated", "kex: host key algorithm: ssh-ed25519", False),
    ("strict KEX: ssh(1) enabled it against our KEXINIT",
     "kex_choose_conf: will use strict KEX ordering", False),
    ("KEXINIT: chacha20-poly1305@openssh.com negotiated",
     r"kex: (server->client|client->server) cipher: chacha20-poly1305@openssh\.com", True),
    ("host key offered: ssh(1) parsed our ssh-ed25519 K_S", "Server host key: ssh-ed25519", False),
    ("key exchange completed: NEWKEYS sent", "SSH2_MSG_NEWKEYS sent", False),
    ("exchange hash verified: ssh(1) checked our signature over H, then NEWKEYS",
     "SSH2_MSG_NEWKEYS received", False),
    ("encrypted transport works: SERVICE_ACCEPT received", "SSH2_MSG_SERVICE_ACCEPT received",
     False),
    ("reached the userauth boundary and was refused cleanly",
     r"Authentications that can continue|Permission denied", True),
)


@pytest.mark.guest("standard")
@pytest.mark.est(25)
def test_openssh_negotiates_our_transport_to_the_auth_boundary(guest: Guest, axl_build: Path,
                                                               tmp_path: Path) -> None:
    missing = [t for t in ("ssh", "ssh-keygen") if shutil.which(t) is None]
    if missing:
        pytest.fail(f"needs {', '.join(missing)} on the host (OpenSSH is the oracle)",
                    pytrace=False)
    # The bash fixture's fixed 60 s deadline: BASE_SEC 30 + 30.
    with SelftestServer(guest, axl_build, tmp_path, budgets={"handshake": 30}, grace=0,
                        bare=True) as srv:
        srv.boot()
        log = tmp_path / "ssh-transport.log"
        srv.bounded("ssh(1)", 60, [
            "ssh", "-vvv", "-p", str(srv.port), "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20",
            "-o", "PreferredAuthentications=publickey", "root@127.0.0.1", "true"], stdout=log)
        text = log.read_text(errors="replace")
        for label, want, regex in CHECKS:
            srv.check(label, re.search(want, text) is not None if regex else want in text)
        srv.finish()
