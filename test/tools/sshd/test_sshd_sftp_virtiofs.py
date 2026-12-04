"""SFTP rename on a VIRTIOFS volume.

test_sshd_sftp renames only on the working FAT volume and a RAM disk. A
rename on a volume served by OVMF's VirtioFsDxe failed with AXL_ERR until the
backend sized the rename's EFI_FILE_INFO exactly: VirtioFsDxe
(SimpleFsSetInfo.c, ValidateInfoStructure) requires the LAST CHAR16 of the
buffer to be the name's NUL, and sizeof(EFI_FILE_INFO) left 8 bytes past it.
FAT does not check, which is why nothing caught it.

The lease is the `mount` class: a virtio-fs volume of the pool's own
(AXL_POOL_MOUNT_HOST_DIR on the host, AXL_POOL_MOUNT_VOLUME in the guest).
sshd serves from the working directory (an agent line: SFTP is a subsystem,
no Shell is typed at), and the host's sftp(1), in batch mode:
  put    a line to <vol>/sftpv/up.txt;
  rename it to <vol>/sftpv/renamed.txt (sftp(1) sends posix-rename);
  rename it onto an EXISTING <vol>/sftpv/old.txt (a replace);
  get    it back, and ls the directory.
Asserted: sftp(1) exits 0 with its exact transcript; the host directory
holds exactly old.txt with the uploaded bytes; the bytes come back.

Ported from test-sshd-sftp-virtiofs-qemu.sh (x64 only, as it was).
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from axltest import Guest
from axltest.plugin import TREE
from axltest.ssh import ssh_keypair
from sshdlib import SERVING, Checks, Net, out

pytestmark = [pytest.mark.arch("x64"), pytest.mark.builds("sshd", "sftp-server", "tools")]

UPLOADED = b"uploaded over sftp to virtiofs\n"


@pytest.mark.guest("mount")
@pytest.mark.est(20)
def test_sftp_renames_on_a_virtiofs_volume(sshd_net: Net, guest: Guest, axl_build: Path,
                                           tmp_path: Path) -> None:
    missing = [t for t in ("ssh-keygen", "sftp") if shutil.which(t) is None]
    if missing:
        pytest.fail(f"needs {', '.join(missing)} on the host", pytrace=False)
    check = Checks()
    key = ssh_keypair(tmp_path / "ssh")
    guest.stage(axl_build / "tools" / "SftpServer.efi")
    guest.put("authorized_keys", f"{key.pub}\n")
    # The shipped sshd.conf: it lists `Subsystem sftp SftpServer.efi`.
    g = sshd_net(conf=(TREE / "tools" / "sshd.conf").read_text())
    mount = Path(g.env["AXL_POOL_MOUNT_HOST_DIR"])
    vol = g.env["AXL_POOL_MOUNT_VOLUME"].rstrip(":").lower()
    (mount / "sftpv").mkdir()
    (mount / "sftpv" / "old.txt").write_bytes(b"old\n")
    dl = tmp_path / "dl"
    dl.mkdir()
    (dl / "up.txt").write_bytes(UPLOADED)

    r = check.ran("sshd", g.run("sshd.efi --log-port 0"))
    check("sshd serves", any(ln.startswith(SERVING) for ln in r.stdout.split("\n")),
          r.describe())
    port = g.forward(22)
    d = f"/{vol}/sftpv"
    batch = tmp_path / "b.batch"
    batch.write_text(f"put up.txt {d}/up.txt\nrename {d}/up.txt {d}/renamed.txt\n"
                     f"rename {d}/renamed.txt {d}/old.txt\nget {d}/old.txt back.txt\n"
                     f"ls -1 {d}\n")
    p = subprocess.run(["sftp", "-b", str(batch), "-P", str(port), "-o", "StrictHostKeyChecking=no",
                        "-o", "UserKnownHostsFile=/dev/null", "-o", "BatchMode=yes",
                        "-o", "ConnectTimeout=20", "-o", "IdentitiesOnly=yes",
                        "-o", "IdentityAgent=none", "-o", "LogLevel=ERROR", "-i", str(key.path),
                        "anyone@127.0.0.1"], cwd=dl, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, timeout=120, check=False)
    want = (f"sftp> put up.txt {d}/up.txt\nsftp> rename {d}/up.txt {d}/renamed.txt\n"
            f"sftp> rename {d}/renamed.txt {d}/old.txt\nsftp> get {d}/old.txt back.txt\n"
            f"sftp> ls -1 {d}\n{d}/old.txt")
    got = p.stdout.replace("\r", "").rstrip("\n")
    check("sftp(1) puts, renames twice (once onto an existing file) on virtiofs: exact "
          "transcript, exit 0", p.returncode == 0 and got == want,
          f"exit {p.returncode}\n--- out:\n{got}\n--- err:\n{p.stderr}")
    files = sorted(x.relative_to(mount / "sftpv").as_posix() for x in (mount / "sftpv").rglob("*"))
    held = (mount / "sftpv" / "old.txt").read_bytes() if (mount / "sftpv" / "old.txt").is_file() \
        else None
    check("the host directory holds exactly old.txt, with the uploaded bytes",
          files == ["old.txt"] and held == UPLOADED, f"{files} {held!r}")
    back = dl / "back.txt"
    check("the renamed file comes back byte for byte",
          back.is_file() and back.read_bytes() == UPLOADED)
    r = check.ran("sshd stop", g.run("sshd.efi stop"), teardowns=2)
    check("sshd stops", out(r, "sshd: stopped") == 1)
    check.done()
