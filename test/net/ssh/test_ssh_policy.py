"""AxlSsh's two LIVE policy setters, graded by a real ssh(1): the
password-failure cap (D4, sshd's `MaxAuthTries`) and the pre-authentication
banner (D9, sshd's `Banner`).

WHY A FILE OF ITS OWN rather than more scenarios in the auth suite: that one
sits exactly on the shipped penalty threshold, and every scenario here
either fails authentication repeatedly (the cap) or opens a connection per
measurement cell (the banner). This boot exempts the one address every
forwarded connection arrives from, so penalties never enter into it, which
is also why it can afford nineteen connections.

WHAT ONLY A REAL PEER CAN SHOW, and therefore what is here rather than in
AxlTestSsh:
  cap-fixed   a connection is held to the cap it was ACCEPTED with. The hook
              raises the cap from inside itself on the FIRST wrong password,
              so the connection that triggered the change still gets exactly
              the old cap's prompts.
  cap-live    ...and the NEXT connection gets the new cap.
  banner-once one banner per connection, before the first prompt, whatever
              user name or method is used.
  banner-oom  a set_banner that fails to allocate leaves the PREVIOUS banner
              in force -- checked as the exact bytes a client receives.
  banner-live a set_banner from inside a password hook does not give the
              current connection a second banner, and does reach the next.
  render      how ssh(1) renders the bytes we send: LF, CRLF, a lone CR, TAB,
              ESC, 2- and 3-byte UTF-8 and no final newline, under two
              locales and four log levels. Captured to a FILE and compared
              as bytes, never read off a terminal. The two sentences in
              axl_ssh_server_set_banner()'s docstring about rendering and
              suppression are written from this table, so it is a
              measurement re-run on every pass rather than a claim made once.

THE ONE BOOT THAT ENDS ON THE FIXTURE'S OWN DEADLINE (SelftestServer
ending="deadline"): every other AxlSsh boot ends on the finish timer the host
arms, so this is the one whose run proves, on every pass, that the deadline
-- the ceiling those runs fall back to -- still quits the loop on its own. A
fixed 60 s, most of it spent on the scenarios. No principal census: the
render cells must run at ssh(1)'s default level, where it does not print
`Authenticated to`, so the host cannot count those logins.

NO KEY MATERIAL OR PASSWORD IS COMMITTED: both are generated per run, and
only the public half of the key reaches the guest.

Ported from test-ssh-policy-qemu.sh.
"""
from __future__ import annotations

import os
import re
import secrets
import shutil
import subprocess
from pathlib import Path

import pytest

from axltest import Guest
from axltest.ssh_selftest import CAP_LINE, SelftestServer

pytestmark = [pytest.mark.arch("x64", "aa64"), pytest.mark.builds("ssh-server-selftest", "tools")]

# Nineteen connections at roughly a second each is the work, and the guest
# idles out the tail of this deadline: 62 s end to end on each arch on a pool
# lease (2026-12-03).
DEADLINE_MS = 60000
GRACE_SEC = 40
# The cap the server starts with, and the one a "setcap" hook installs from
# inside itself. BOTH are strictly below PROMPTS, so the SERVER is what stops
# the client: a client limit equal to the server's cannot be falsified (with
# 3 against a cap of 3, a server with NO cap still shows exactly 3 prompts).
CAP_FIRST = 2
CAP_SECOND = 5
PROMPTS = 7

# THE MEASUREMENT BANNER. One banner carries every case:
#   LF; CRLF (the break RFC 4252 section 5.4 names); a lone CR; TAB and ESC
#   (an indented notice, a pasted colour code); 2-byte (U+00E9) and 3-byte
#   (U+20AC) UTF-8, where a C-locale client differs; no final newline.
BANNER = ("AXL1-LF\nAXL2-CRLF\r\nAXL3-CR\rAFTER\nAXL4-TAB\there\nAXL5-ESC\x1b[31mRED\x1b[0m\n"
          "AXL6-U2é-U3€\nAXL7-noeol")
# The banner a "banner" hook installs from inside itself: compared for
# PRESENCE and ABSENCE across connections.
BANNER2 = "AXLNEW-live banner\n"
# THE TWO RENDERINGS ARE THE MEASUREMENT, written down. OpenSSH 9.9p1 passes
# TAB, LF and CR through and renders every OTHER control byte as a
# four-character octal escape; non-ASCII passes only under a UTF-8 locale and
# is escaped the same way under LC_ALL=C. So the same banner has two correct
# renderings and neither equals the bytes the server sent.
_HEAD = b"AXL1-LF\nAXL2-CRLF\r\nAXL3-CR\rAFTER\nAXL4-TAB\there\nAXL5-ESC\\033[31mRED\\033[0m\n"
EXPECT_UTF8 = _HEAD + b"AXL6-U2\xc3\xa9-U3\xe2\x82\xac\nAXL7-noeol"
EXPECT_C = _HEAD + b"AXL6-U2\\303\\251-U3\\342\\202\\254\nAXL7-noeol"
EXPECT_NEW = BANNER2.encode()
MARK = b"AXL1-LF"
# WHAT A DEFAULT-LEVEL ssh(1) PRINTS AHEAD OF THE BANNER, by client version.
# OpenSSH 10.1 added WarnWeakCrypto (default yes): a connection whose kex is
# not post-quantum gets these three lines, at INFO -- so -q and
# LogLevel=ERROR drop them with the banner -- as soon as kex completes, which
# is before the banner arrives. This server offers curve25519-sha256 alone, so
# every 10.1+ connection is warned (10.2p1 transcript, 2026-12-04). The banner
# bytes after it are unchanged from 9.9p1.
PQ_WARNING = (b"** WARNING: connection is not using a post-quantum key exchange algorithm.\r\n"
              b"** This session may be vulnerable to \"store now, decrypt later\" attacks.\r\n"
              b"** The server may need to be upgraded. See https://openssh.com/pq.html\r\n")
PQ_WARNING_SINCE = (10, 1)
# ssh(1)'s debug1 success line for a password login (the auth suite's
# SUCCESS_PW_RE, pinned from a real 9.9p1 transcript).
SUCCESS_PW = re.compile(rb'Authenticated to .* using "password"')


def lines_with(data: bytes, needle: bytes) -> int:
    """grep -acF: the lines of @data containing @needle."""
    return sum(1 for ln in data.split(b"\n") if needle in ln)


def client_preamble() -> bytes:
    """What the host's ssh(1) prints before a banner at its default level,
    keyed by its `ssh -V`. A version it cannot read fails: guessing would pin
    one client's bytes against another's."""
    r = subprocess.run(["ssh", "-V"], stdin=subprocess.DEVNULL, capture_output=True,
                       timeout=20, check=False)
    m = re.match(rb"OpenSSH_(\d+)\.(\d+)", r.stderr + r.stdout)
    if r.returncode != 0 or m is None:
        pytest.fail(f"cannot read the client version from `ssh -V` (exit {r.returncode}): "
                    f"{(r.stderr + r.stdout)!r}", pytrace=False)
    return PQ_WARNING if (int(m[1]), int(m[2])) >= PQ_WARNING_SINCE else b""


@pytest.mark.guest("standard")
@pytest.mark.est(95)
def test_live_policy_setters_against_a_real_client(guest: Guest, axl_build: Path,
                                                    tmp_path: Path) -> None:
    missing = [t for t in ("ssh", "ssh-keygen") if shutil.which(t) is None]
    if missing:
        pytest.fail(f"needs {', '.join(missing)} on the host -- OpenSSH is this test's oracle",
                    pytrace=False)
    # With USERS' twelve rows these four fill the fixture's CREDS_MAX (16)
    # exactly: one more row fails the boot, loudly (SERVER: FAIL creds-overflow).
    pw = {u: secrets.token_hex(8) for u in ("capuser", "banneruser", "oomuser", "badbanuser")}
    creds = [f"capuser:{pw['capuser']}:setcap", f"banneruser:{pw['banneruser']}:banner",
             f"oomuser:{pw['oomuser']}:oom", f"badbanuser:{pw['badbanuser']}:badban"]
    guest.put("banner.txt", BANNER)
    guest.put("banner2.txt", BANNER2)
    with SelftestServer(guest, axl_build, tmp_path, budgets={}, deadline=DEADLINE_MS,
                        grace=GRACE_SEC, pen_spec="-", extra_creds=creds, ending="deadline",
                        census=False,
                        extra_args=(f"maxpwfail={CAP_FIRST} capafter={CAP_SECOND} "
                                    f"banner=banner.txt bannerafter=banner2.txt")) as srv:
        srv.boot()
        check, log = srv.check, srv.guest_log()
        known = tmp_path / "known_hosts"
        known.write_text("")

        def run(what: str, argv: list[str], env: dict[str, str], out: Path) -> None:
            """@argv with stdout dropped and stderr to @out (a miss past 60 s)."""
            srv.dump(out)
            with out.open("wb") as e:
                try:
                    subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=e, env=env, timeout=60, check=False)
                except subprocess.TimeoutExpired:
                    check(f"{what}: ssh(1) ended within 60 s", False)

        def pubkey() -> list[str]:
            return ["ssh", "-p", str(srv.port), "-o", "StrictHostKeyChecking=no",
                    "-o", f"UserKnownHostsFile={known}", "-o", "BatchMode=yes",
                    "-o", "ConnectTimeout=20", "-o", "IdentitiesOnly=yes",
                    "-o", "PreferredAuthentications=publickey", "-i", str(srv.key)]

        def render_cell(name: str, locale: str, *opts: str, user: str = "root") -> bytes:
            """A publickey login under LC_ALL=@locale; its stderr, kept as
            render-@name.log."""
            out = tmp_path / f"render-{name}.log"
            run(f"render {name}", [*pubkey(), *opts, f"{user}@127.0.0.1", "true"],
                {**os.environ, "LC_ALL": locale}, out)
            return out.read_bytes()

        def run_pw(name: str, user: str, *opts: str) -> tuple[bytes, int]:
            """A password login: NOT BatchMode (that disables prompting), and
            NumberOfPasswordPrompts above every cap, so the server always ends
            it. Its output and how many times it was prompted."""
            out, count = tmp_path / f"{name}.log", tmp_path / f"{name}.count"
            count.write_text("")
            srv.dump(out)
            with out.open("wb") as o:
                try:
                    subprocess.run(["ssh", "-p", str(srv.port), "-o", "StrictHostKeyChecking=no",
                                    "-o", "UserKnownHostsFile=/dev/null",
                                    "-o", "ConnectTimeout=20", "-o", "PubkeyAuthentication=no",
                                    "-o", "KbdInteractiveAuthentication=no",
                                    "-o", "PreferredAuthentications=password",
                                    "-o", f"NumberOfPasswordPrompts={PROMPTS}", *opts,
                                    f"{user}@127.0.0.1", "true"],
                                   stdin=subprocess.DEVNULL, stdout=o, stderr=subprocess.STDOUT,
                                   env=srv.askpass_env(pw[user], count), timeout=60, check=False)
                except subprocess.TimeoutExpired:
                    check(f"{name}: ssh(1) ended within 60 s", False)
            return out.read_bytes(), len(count.read_text().splitlines())

        preamble = client_preamble()

        def prefix_is(name: str, got: bytes, banner: bytes) -> None:
            """The client's @preamble and the banner are the WHOLE of what a
            default-level run prints first, so their length is where the
            comparison stops; a truncated banner is shorter and cannot pass."""
            expect = preamble + banner
            check(name, got[:len(expect)] == expect,
                  f"expected {expect!r}, got (first {len(expect)} bytes) {got[:len(expect)]!r}")

        def empty(cell: str) -> bool:
            """ssh(1) ran and wrote nothing: an absent file is never "empty"."""
            f = tmp_path / f"render-{cell}.log"
            return f.is_file() and f.stat().st_size == 0

        def server_ended(text: bytes) -> bool:
            return any(re.fullmatch(CAP_LINE, ln) for ln in
                       text.decode(errors="replace").split("\n"))

        # --- render: how ssh(1) renders the bytes we send ---
        # THE KNOWN-HOSTS FILE IS WARMED BY THE FIRST CELL, and that is not
        # housekeeping: with it empty, ssh(1) prints `Warning: Permanently
        # added '[127.0.0.1]:P'` first, P moving every run. Warm, the banner
        # is the first thing on stderr after the client's fixed preamble
        # (PQ_WARNING on 10.1+), and a prefix is an exact comparison.
        warm = render_cell("warm", "C.UTF-8")
        check("banner: a publickey login, which sends no password, is sent it", MARK in warm)
        cells: dict[str, bytes] = {}
        for loc in ("C.UTF-8", "C"):
            cells[f"default-{loc}"] = render_cell(f"default-{loc}", loc)
            cells[f"quiet-{loc}"] = render_cell(f"quiet-{loc}", loc, "-q")
            cells[f"error-{loc}"] = render_cell(f"error-{loc}", loc, "-o", "LogLevel=ERROR")
            cells[f"verbose-{loc}"] = render_cell(f"verbose-{loc}", loc, "-v")
        prefix_is("render: LC_ALL=C.UTF-8, default level -- exact bytes (TAB/LF/CR kept, ESC "
                  "octal-escaped, UTF-8 raw)", cells["default-C.UTF-8"], EXPECT_UTF8)
        prefix_is("render: LC_ALL=C, default level -- exact bytes (the same, with UTF-8 "
                  "octal-escaped too)", cells["default-C"], EXPECT_C)
        # A NEGATIVE an absent banner also satisfies: what anchors these four
        # is that the two exact-byte checks above ran against the SAME server
        # in the SAME boot, so "nothing on stderr" can only be ssh(1)
        # suppressing a banner this run proved is sent. Sabotaging the send
        # site fails those two and leaves these passing.
        for loc in ("C.UTF-8", "C"):
            check(f"render: -q suppresses the banner entirely (LC_ALL={loc})",
                  empty(f"quiet-{loc}"))
            check(f"render: LogLevel=ERROR suppresses the banner entirely (LC_ALL={loc})",
                  empty(f"error-{loc}"))
        for loc in ("C.UTF-8", "C"):
            n = lines_with(cells[f"verbose-{loc}"], MARK)
            check(f"render: -v prints the banner exactly once, not twice (LC_ALL={loc})", n == 1,
                  f"{n}")

        # WHICH LOG LEVELS SUPPRESS IT, asked with a login that HAS something
        # to print. The cells above SUCCEED, so at -q and LogLevel=ERROR
        # "nothing" cannot tell "withheld the banner" from "nothing to say".
        # `nokey` is the one user the fixture's publickey hook DENIES, so
        # these fail and ssh(1) has an ERROR-level line of its own; the
        # default-level cell is the control that a failing login is sent it.
        deffail = render_cell("deffail", "C.UTF-8", user="nokey")
        errfail = render_cell("errfail", "C.UTF-8", "-o", "LogLevel=ERROR", user="nokey")
        render_cell("quietfail", "C.UTF-8", "-q", user="nokey")
        check("loglevel CONTROL: a FAILING login at the default level is sent the banner",
              MARK in deffail)
        check("loglevel: -o LogLevel=ERROR still prints ssh's own error output", len(errfail) > 0)
        check("loglevel: ...and withholds ONLY the banner, which is the weaker claim",
              MARK not in errfail)
        check("loglevel: -q on a FAILING login prints nothing at all", empty("quietfail"))

        # --- D4: the cap a connection is held to is the one it was ACCEPTED with ---
        # capuser's password is CORRECT and its hook refuses it anyway, which
        # lets one connection spend a whole cap. The hook also raises the cap
        # to CAP_SECOND, once, on the first request it ever sees.
        cap_a, n_a = run_pw("cap-a", "capuser")
        cap_b, n_b = run_pw("cap-b", "capuser")
        check(f"cap-fixed: the connection that RAISED the cap still stops at the old one "
              f"({CAP_FIRST} prompts)", n_a == CAP_FIRST, f"{n_a}")
        check(f"cap-live: the next connection gets the new cap ({CAP_SECOND} prompts)",
              n_b == CAP_SECOND, f"{n_b}")
        # ...and both were ended by the SERVER, not by the client running out
        # of prompts: a client that gave up early would look like a cap.
        check(f"cap-fixed: the client saw the SERVER end it, with {PROMPTS} prompts still allowed",
              server_ended(cap_a))
        check("cap-live: the client saw the SERVER end it", server_ended(cap_b))
        n = lines_with(cap_a, MARK)
        check(f"banner-once: one banner across a connection's {CAP_FIRST} password requests",
              n == 1, f"{n}")
        n = log.count(f"SERVER: CAP-SET 0 {CAP_SECOND}")
        check(f"cap-live: the guest set the new cap from inside a hook, once (SERVER: CAP-SET 0 "
              f"{CAP_SECOND})", n == 1, f"{n}")

        # --- D9: a failed set leaves the previous banner; a live set reaches the NEXT ---
        # oomuser's hook rigs the next allocation to fail and calls
        # set_banner with the replacement. -8 is AXL_NO_RESOURCES: the number,
        # because a substring would accept any failure.
        run_pw("oom", "oomuser")
        n = log.count("SERVER: BANNER-OOM -8")
        check("banner-oom: the guest reported AXL_NO_RESOURCES (-8) from set_banner, once",
              n == 1, f"{n}")
        prefix_is("banner-oom: the NEXT connection still gets the PREVIOUS banner, byte for byte",
                  render_cell("survivor", "C.UTF-8"), EXPECT_UTF8)
        # The live set, from inside a password hook: this connection's banner
        # was decided before its hook ran, so it sees the OLD text only.
        live, _ = run_pw("live", "banneruser")
        n = log.count("SERVER: BANNER-SET 0")
        check("banner-live: the guest set a new banner from inside a hook, once (SERVER: "
              "BANNER-SET 0)", n == 1, f"{n}")
        check("banner-live: the connection that set it saw the OLD banner", MARK in live)
        check("banner-live: ...and was NOT sent a second one", b"AXLNEW" not in live)
        after = render_cell("after", "C.UTF-8")
        prefix_is("banner-live: the next connection gets the new banner, byte for byte", after,
                  EXPECT_NEW)
        check("banner-live: ...and not the old one as well", MARK not in after)

        # --- axl_ssh_auth_complete: a banner it refuses leaves the request PENDING ---
        # The user name a hook is handed is the peer's bytes, never checked
        # for UTF-8, so a banner built from it can be refused for a name the
        # peer chose; the contract owes a second chance at the SAME request.
        # The hook completes once with an overlong sequence and once with no
        # banner; the login succeeding is the evidence. -v only here: ssh(1)
        # prints its success line at debug1. -4 AXL_INVALID, 0 AXL_OK.
        badban, _ = run_pw("badban", "badbanuser", "-v")
        n = log.count("SERVER: BAD-BANNER -4 0")
        check("auth_complete: an invalid-UTF-8 banner is refused, then the SAME request completes "
              "(SERVER: BAD-BANNER -4 0)", n == 1, f"{n}")
        check("auth_complete: ...and the login really succeeded, so the request was still pending",
              SUCCESS_PW.search(badban) is not None)

        # The banner is the first thing in this server that OWNS heap across
        # a replacement (set_banner frees the old copy, axl_ssh_server_free
        # the last): finish()'s leak verdict is the only thing that sees it.
        srv.finish()
