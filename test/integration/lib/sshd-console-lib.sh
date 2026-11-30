# shellcheck shell=bash
# sshd-console-lib.sh -- the setup and helpers of the sshd serial-console
# suites: while `sshd` serves, the machine's serial console behaves exactly as
# it did before -- sshd writes nothing to a serial port the console draws on.
#
# Why it matters: the serial terminal driver draws by absolute cursor
# position from a cursor model of its own. A line it did not write -- sshd's
# log, and with -v one per packet -- scrolls the operator's terminal under
# it, and from then on the Shell's typed line and its output are painted on
# the wrong rows, over the log lines, and scroll away. On a server watched
# over serial-over-LAN that read as "the Shell's output stopped".
#
# TWO TESTS, TWO BOOTS. This was test-sshd-console-qemu.sh, both boots in one
# test; split (2026-11-14) so the first runs on a leased pool guest while the
# second keeps a machine of its own:
#
#   test-sshd-console-qemu.sh       one  (guest=standard): one serial port,
#                                        the console's
#   test-sshd-console-com2-qemu.sh  two  (x64, guest=none): a second serial
#                                        port that is not a console
#
# Every check is in exactly one part; each part ends with
# sshd_console_finish and its own expected count. Before sourcing, a part may
# set SSHD_CONSOLE_TOOLS (more host tools it needs) and SSHD_CONSOLE_ARCH /
# SSHD_CONSOLE_ARCH_WHY (the one arch it runs on, and why: on any other it
# SKIPs, saying so, before anything is built).

export TEST_SKIP_RATCHET=1

source "$(dirname "$0")/common-test.sh"
source "$(dirname "$0")/lib/sshd-lib.sh"

sshd_require_tools ssh ssh-keygen ${SSHD_CONSOLE_TOOLS:-}
test_parse_args "$@"
test_setup
if [[ -n "${SSHD_CONSOLE_ARCH:-}" && "$TEST_ARCH" != "$SSHD_CONSOLE_ARCH" ]]; then
    echo "SKIP: $(basename "$0") is $SSHD_CONSOLE_ARCH only (${SSHD_CONSOLE_ARCH_WHY:-})"
    test_cleanup
    exit 77
fi

PW=con-pw
NOLOG='the log is not written while serving: every serial port carries the console'
NOLOG_NONE='the log is not written while serving: AxlLogPort none'
NOSTART='sshd: could not start the server'
# A DEBUG line's message, after its "[DEBUG] sshd:func:line: ".
DBG_MSG_RE='\[DEBUG\] sshd:[a-z_0-9]+:[0-9]+: '
# Any log line, whatever its level and domain.
ANY_LOG_RE='\[(DEBUG|INFO|WARNING|ERROR)\] '
ACCEPTED_RE="${LOG_PFX}ssh: Accepted publickey for anyone from 10\\.0\\.2\\.2 port [0-9]+\$"

sshd_build
cp "$TEST_TMPDIR/key.pub" "$TEST_STAGING/authorized_keys"
# For "none": a settings file that turns the log off, beside sshd.efi.
printf 'AxlLogPort none\r\n' > "$TEST_STAGING/none.conf"

# How many lines of FILE match the extended regex.
count_re() {
    local n
    n=$(grep -acE -- "$2" "$1" || true)
    echo "${n:-0}"
}

# wait_re_file FILE ERE N SECONDS -- wait for N lines of a raw serial capture
# (escapes and CRs removed) to match ERE.
wait_re_file() {
    local i n
    for ((i = 0; i < $4 * 5; i++)); do
        n=$(sed -E 's/\x1b\[[0-9;?=]*[a-zA-Z]//g' "$1" 2>/dev/null | tr -d '\r' \
            | grep -acE -- "$2" || true)
        (( ${n:-0} >= $3 )) && return 0
        sleep 0.2
    done
    return 1
}

# The console's size from the take-over's DEBUG line (written before the
# log moves, so it is on the console whatever the log port): COLS and ROWS.
console_size() {
    local line
    test_clean_log
    line=$(grep -aoE 'console device installed \([0-9]+x[0-9]+,' "$TEST_CLEAN_LOG" \
           | tail -1 || true)
    [[ -n "$line" ]] || return 1
    COLS=$(sed -E 's/.*\(([0-9]+)x([0-9]+),/\1/' <<< "$line")
    ROWS=$(sed -E 's/.*\(([0-9]+)x([0-9]+),/\2/' <<< "$line")
}

# render_until FIXED -- the operator's screen when FIXED was printed: the raw
# serial stream up to the end of FIXED's first occurrence, drawn by tmux at
# COLSxROWS, one row per line. Empty when FIXED is not in the stream. A
# background run's log is the console's bytes, pooled or booted.
render_until() {
    local off sock="$TEST_TMPDIR/tmux-render.sock" conf="$TEST_TMPDIR/tmux-render.conf"
    local raw="$TEST_TMPDIR/render.raw" i screen prev=""
    off=$(grep -abo -- "$1" "$TEST_LOG" | head -1 | cut -d: -f1 || true)
    [[ -n "$off" ]] || return 0
    head -c "$((off + ${#1}))" "$TEST_LOG" > "$raw"
    printf 'set -g status off\n' > "$conf"
    timeout 10 env -u TMUX tmux -S "$sock" -f "$conf" new-session -d \
        -x "$COLS" -y "$ROWS" "cat ${raw@Q}; sleep 60" || return 0
    # Settled when two captures 0.2 s apart agree and FIXED is drawn.
    for ((i = 0; i < 50; i++)); do
        screen=$(timeout 5 env -u TMUX tmux -S "$sock" capture-pane -p 2>/dev/null || true)
        if [[ "$screen" == "$prev" ]] && grep -qF -- "$1" <<< "$screen"; then
            break
        fi
        prev=$screen
        sleep 0.2
    done
    timeout 5 env -u TMUX tmux -S "$sock" kill-server 2>/dev/null || true
    rm -f "$sock"
    printf '%s\n' "$screen" | sed -E 's/[[:space:]]+$//'
}

# The sshd-domain DEBUG messages of the serial log, without their prefix.
sshd_debug_msgs() {
    test_clean_log
    { grep -aoE -- "${DBG_MSG_RE}.*\$" "$TEST_CLEAN_LOG" || true; } \
        | sed -E "s/^${DBG_MSG_RE}//"
}

# End a boot: power off, judge its leak verdicts, keep its log.
end_boot() {
    sshd_poweroff
    test_clean_log
    if test_check_leaks; then
        pass "$1: every leak verdict in the boot is clean"
    else
        fail "$1: a leak or a missing verdict"
        tail -40 "$TEST_CLEAN_LOG"
    fi
    n=$(heap_corruptions)
    check "$1: no heap corruption reported ($n)" test "$n" = 0
    cp -f "$TEST_LOG" "$TEST_TMPDIR/boot-$1.log"
}

# sshd_console_finish PART WANT -- the summary line and the exit status: every
# check passed and exactly WANT ran.
sshd_console_finish() {
    echo ""
    printf "%s: %d passed, %d failed (%s)\n" "$1" "$PASS" "$FAIL" "$TEST_ARCH"
    [[ $FAIL -eq 0 && $PASS -eq $2 ]] && exit 0 || exit 1
}
