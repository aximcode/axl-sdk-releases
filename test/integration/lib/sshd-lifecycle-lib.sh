# shellcheck shell=bash
# sshd-lifecycle-lib.sh -- the setup and helpers of the `sshd` lifecycle
# suites: the tool's life around its sessions.
#
# TWO TESTS. This was test-sshd-lifecycle-qemu.sh, one boot; split
# (2026-11-14) so most of it runs on a leased pool guest while the part whose
# subject is the boot manager keeps a boot of its own:
#
#   test-sshd-lifecycle-qemu.sh    refusals, explicit-k, already-running,
#                                  exempt-second, readonly, stalled-client,
#                                  stop-sessions, conflict, nested-shell
#                                  (guest=standard)
#   test-sshd-remote-exit-qemu.sh  remote-exit: a typed `exit` ends the Shell
#                                  sshd serves, and the boot manager's
#                                  Continue boots the next one (guest=none)
#
# Every check is in exactly one part; each part ends with lifecycle_finish
# and its own expected count.
#
# The host types into the Shell over the serial console (test_enable_stdin).
# The run's authorized_keys is keys\ak, in a subdirectory beside sshd.efi and
# not beside it, so a start without -k or -P has no way to log in. Paths a check
# expects are the directory the Shell runs in (TEST_GUEST_CWD: `FS0:\` on a
# boot, the lease's share directory pooled), and a typed path names it from
# the volume's root (`\keys\ak` booted), as an operator would.

export TEST_SKIP_RATCHET=1

source "$(dirname "$0")/common-test.sh"
source "$(dirname "$0")/lib/sshd-lib.sh"
source "$(dirname "$0")/lib/sshd-tmux-lib.sh"

# The sessions are real ones; the larger terminals are tmux's.
sshd_require_tools ssh ssh-keygen tmux
if ! tmux_probe; then
    missing_tool "tmux at $(command -v tmux) cannot start a server and capture its pane"
fi

test_parse_args "$@"
test_setup

PW=p4f-demo-pw
# A documentation range (RFC 5737) first: the host is in the SECOND range.
EXEMPT="-x 192.0.2.0/24 -x $HOST_AS_SEEN"
GOODBYE="[sshd] the UEFI Shell exited; console released"

sshd_build
mkdir -p "$TEST_STAGING/keys"
cp "$TEST_TMPDIR/key.pub" "$TEST_STAGING/keys/ak"

# lifecycle_paths -- after sshd_boot: GDIR, the Shell's directory without its
# volume and escaped for send's printf %b (`\\` on a boot), and KEYOPT, the
# -k option naming keys\ak from the volume's root (`-k \keys\ak` booted).
lifecycle_paths() {
    GDIR=${TEST_GUEST_CWD#*:}
    GDIR=${GDIR//\\/\\\\}
    KEYOPT="-k ${GDIR}keys\\\\ak"
}

# lifecycle_finish PART WANT -- end the run (power off, or end the lease's),
# judge the whole run's heap and leak verdicts, print the summary line, and
# exit: every check passed and exactly WANT ran.
lifecycle_finish() {
    sshd_poweroff
    n=$(heap_corruptions)
    check "no heap corruption reported in the run ($n)" test "$n" = 0
    test_clean_log
    if test_check_leaks; then
        pass "leak gate: every verdict in the run is clean"
    else
        fail "leak gate: a leak or a missing verdict"
    fi
    echo ""
    printf "%s: %d passed, %d failed (%s)\n" "$1" "$PASS" "$FAIL" "$TEST_ARCH"
    if [[ $FAIL -gt 0 ]]; then
        echo "--- Serial log ---"; tail -60 "$TEST_CLEAN_LOG"
    fi
    [[ $FAIL -eq 0 && $PASS -eq $2 ]] && exit 0 || exit 1
}
