#!/bin/bash
# test-meta: arch=both needs= est=20 local-only=0 guest=standard
# test-meta: builds=svc-logring
# test-service-log-qemu.sh -- a running service's log lines stay off the
# console and in a log of its own, which `status` shows.
#
# svc_logring.efi is an AXL_SERVICE launcher with its driver embedded
# (test/integration/svc-logring.c); its loop logs "tick N" for N = 1..20.
# The script echoes 40 markers while the ticks run, then reads `status`.
#
#   TICK      no tick line on the console; every marker whole; setup's line
#             still printed during `start`
#   STATUS    after `wait` saw "ticks done": the state line, then exactly
#             the newest 10 lines (ticks 12..20, "ticks done"), in order, in
#             the transcript format
#   STATUS0   `status -n 0`: the state line alone
#   STATUS100 `status -n 100`: everything the log holds, oldest first
#   STOP      teardown's line prints (teardown runs with the console on)
#   HELD      setup returns HELD: status shows setup's line and the
#             framework's warning
#   TDFAIL    a failed teardown: status shows its line, and the callbacks it
#             left armed (the fixture's own loop) log off the console
#   CONSOLE   log_to_console: tick lines on the console, status has no log
#   OWNRING   the service attaches a ring of its own: the framework's log and
#             that ring both keep receiving, and the stop is clean
#   HAND      tags published by hand, as other SDK versions could: one
#             smaller than any real layout and one with a NULL pointer read
#             as no log; one bigger than a reader keeps gives its newest
#             8192 bytes, which start exactly on a line -- all 64 kept
#   CALL      the launcher calls into the running driver at TPL_APPLICATION
#             (as the Shell calls a filesystem driver): that line is the
#             foreground command's own output and prints -- and is kept
#   SUPERVISE `start` without --detach (axl_service_supervise) follows the
#             log onto the console: ticks 1..20 and "ticks done", each once,
#             whole, in order, in the transcript format
#   SUPFLOOD  the same with 300 lines at once, more than the log holds: what
#             it kept is shown, and a line says how many were dropped
#   FLOOD     300 long lines: the log keeps the newest, whole and in order,
#             within its 8192 bytes, and setup's line has been dropped
#
# Ratchet-exempt (end-to-end scenario, not a unit binary's assertion count).
#
# Usage: ./test/integration/test-service-log-qemu.sh [--arch X64|AARCH64]

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export TEST_SKIP_RATCHET=1
# shellcheck source=common-test.sh
source "$SCRIPT_DIR/common-test.sh"
test_parse_args "$@"
test_setup

declare -A _MK=([X64]=x64 [AARCH64]=aa64)
"$PROJECT_DIR/scripts/axl-build.sh" ARCH="${_MK[$TEST_ARCH]}" svc-logring 2>&1 | tail -2

PREFIX_DIR="$(test_build_dir)"
test_add_efi "$PREFIX_DIR/svc_logring.efi"
test_add_efi "$PREFIX_DIR/svc_logring_console.efi"

# The step markers, in order: each step's output is the slice up to the next.
LABELS=(TICK STATUS STATUS0 STATUS100 STOP HELD HELD-STOP TDFAIL TDFAIL-STATUS
        TDFAIL-STOP CONSOLE CONSOLE-STATUS CONSOLE-STOP OWNRING OWNRING-STOP
        HAND HAND-STOP CALL CALL-STATUS CALL-STOP SUPERVISE SUPFLOOD FLOOD FLOOD-STOP DONE)

logring_nsh() {
    echo "echo LR-TICK"
    echo "svc_logring.efi start --detach"
    echo "for %a run (1 40)"
    echo "  echo LOGRING-MARK-%a"
    echo "endfor"
    echo "svc_logring.efi wait"
    echo "echo LR-STATUS"
    echo "svc_logring.efi status"
    echo "echo LR-STATUS0"
    echo "svc_logring.efi status -n 0"
    echo "echo LR-STATUS100"
    echo "svc_logring.efi status -n 100"
    echo "echo LR-STOP"
    echo "svc_logring.efi stop"
    echo "echo LR-HELD"
    echo "svc_logring.efi start --detach --mode held"
    echo "svc_logring.efi status -n 100"
    echo "echo LR-HELD-STOP"
    echo "svc_logring.efi stop"
    echo "echo LR-TDFAIL"
    echo "svc_logring.efi start --detach --mode tdfail"
    echo "sleep.efi 1"
    echo "svc_logring.efi stop"
    echo "sleep.efi 1"
    echo "echo LR-TDFAIL-STATUS"
    echo "svc_logring.efi status -n 100"
    echo "echo LR-TDFAIL-STOP"
    echo "svc_logring.efi stop"
    echo "echo LR-CONSOLE"
    echo "svc_logring_console.efi start --detach"
    echo "sleep.efi 1"
    echo "echo LR-CONSOLE-STATUS"
    echo "svc_logring_console.efi status"
    echo "echo LR-CONSOLE-STOP"
    echo "svc_logring_console.efi stop"
    echo "echo LR-OWNRING"
    echo "svc_logring.efi start --detach --mode ownring"
    echo "svc_logring.efi wait"
    echo "svc_logring.efi status -n 1"
    echo "echo LR-OWNRING-STOP"
    echo "svc_logring.efi stop"
    echo "echo LR-HAND"
    echo "svc_logring.efi start --detach --mode handtags"
    echo "svc_logring.efi hand"
    echo "svc_logring.efi follow-hand"
    echo "echo LR-HAND-STOP"
    echo "svc_logring.efi stop"
    echo "echo LR-CALL"
    echo "svc_logring.efi start --detach --mode call"
    echo "svc_logring.efi call"
    echo "echo LR-CALL-STATUS"
    echo "svc_logring.efi status -n 100"
    echo "echo LR-CALL-STOP"
    echo "svc_logring.efi stop"
    echo "echo LR-SUPERVISE"
    echo "svc_logring.efi supervise tick"
    echo "echo LR-SUPFLOOD"
    echo "svc_logring.efi supervise flood"
    echo "echo LR-FLOOD"
    echo "svc_logring.efi start --detach --mode flood"
    echo "svc_logring.efi wait"
    echo "svc_logring.efi status -n 1000"
    echo "echo LR-FLOOD-STOP"
    echo "svc_logring.efi stop"
    echo "echo LR-DONE"
}
test_use_nsh_text test-service-log-qemu < <(logring_nsh)

test_build_image

echo "=== service log off the console ($TEST_ARCH) ==="

test_build_qemu_cmd
test_add_no_network
test_run_foreground 60
test_clean_log

# The output of step $1: the lines between its marker and the next one.
step_out() {
    local i out="$TEST_TMPDIR/step-$1.log"
    for i in "${!LABELS[@]}"; do
        if [[ "${LABELS[$i]}" == "$1" ]]; then
            test_slice_log "LR-$1" "LR-${LABELS[$((i + 1))]}" "$out"
            cat "$out"
            return
        fi
    done
}

# check NAME COMMAND...: pass when the command succeeds.
check() {
    local name="$1"
    shift
    if "$@"; then test_host_pass "$name"; else test_host_fail "$name"; fi
}

# One status log line in the transcript format, as an ERE: two-space indent,
# date and time, level tag $2 ("INFO ", "WARN "), then message $1 (an ERE).
TS='[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}'
status_re() {
    printf '  %s \\[%s\\] %s' "$TS" "$2" "$1"
}

# has_line TEXT ERE: some whole line of TEXT matches ERE.
has_line() { grep -aqxE "$2" <<< "$1"; }
# ends_with TEXT ERE: some line of TEXT ends with ERE (a console log line
# carries its time and tag in front).
ends_with() { grep -aqE "$2\$" <<< "$1"; }
# nonblank TEXT: TEXT's non-blank lines, less the console's leak-verdict
# lines (the launcher prints its own after every verb).
nonblank() {
    grep -avE '^[[:space:]]*$' <<< "$1" | grep -avE '\[INFO\]  mem: ' || true
}

# The state line, then exactly the newest ten: ticks 12..20, "ticks done".
status_is_last_ten() {
    local -a lines
    local n
    mapfile -t lines < <(nonblank "$1")
    (( ${#lines[@]} == 11 )) || return 1
    [[ "${lines[0]}" == "svc-logring: running" ]] || return 1
    for n in $(seq 12 20); do
        grep -aqxE "$(status_re "svc-logring: tick $n" 'INFO ')" <<< "${lines[$((n - 11))]}" \
            || return 1
    done
    grep -aqxE "$(status_re 'svc-logring: ticks done' 'INFO ')" <<< "${lines[10]}"
}

# Every tick 1..20 in the log, oldest first, and nothing else numbered.
status_has_all_ticks() {
    local got
    got=$(grep -aoE 'svc-logring: tick [0-9]+$' <<< "$1" | sed 's/.* //' | paste -sd, -)
    [[ "$got" == "$(seq -s, 1 20)" ]]
}

marker_count_is() {
    [[ "$(grep -acxE 'LOGRING-MARK-[0-9]+' <<< "$1")" -eq "$2" ]]
}

no_console_tick() {
    ! grep -aqE '\[INFO\]  svc-logring: tick [0-9]+' "$TEST_CLEAN_LOG"
}

only_line_is() {
    [[ "$(nonblank "$1")" == "$2" ]]
}

check "the script ran to the end" grep -aqxF LR-DONE "$TEST_CLEAN_LOG"

tick=$(step_out TICK)
check "TICK: setup's line printed during start" ends_with "$tick" 'svc-logring: setup ok'
check "TICK: all 40 markers whole on the console" marker_count_is "$tick" 40
check "no svc-logring tick line reached the console in the whole run" no_console_tick

check "STATUS: the state line, then exactly ticks 12..20 and 'ticks done'" \
    status_is_last_ten "$(step_out STATUS)"
check "STATUS0: -n 0 prints the state line alone" \
    only_line_is "$(step_out STATUS0)" 'svc-logring: running'

st100=$(step_out STATUS100)
check "STATUS100: setup's line is in the log" \
    has_line "$st100" "$(status_re 'svc-logring: setup ok' 'INFO ')"
check "STATUS100: ticks 1..20 are in the log, oldest first" status_has_all_ticks "$st100"

stop=$(step_out STOP)
check "STOP: teardown's line printed" ends_with "$stop" 'svc-logring: teardown ok'
check "STOP: stopped" has_line "$stop" 'svc-logring: stopped'

held=$(step_out HELD)
check "HELD: status shows setup's held line" \
    has_line "$held" "$(status_re 'svc-logring: setup holding' 'INFO ')"
check "HELD: status shows the framework's not-attaching warning" \
    has_line "$held" "$(status_re '.*setup returned [0-9]+ - not attaching' 'WARN ')"

tds=$(step_out TDFAIL-STATUS)
check "TDFAIL: status shows the failed teardown's line" \
    has_line "$tds" "$(status_re 'svc-logring: teardown failing' 'INFO ')"
check "TDFAIL: the half-stopped service's late callbacks went to its log" \
    has_line "$tds" "$(status_re 'svc-logring: late notify 5' 'INFO ')"
no_console_late() {
    ! grep -aqE '\[INFO\]  svc-logring: late notify' "$TEST_CLEAN_LOG"
}
check "TDFAIL: ... and not to the console" no_console_late

# The console cuts a domain to 15 characters: svc-logring-con.
check "CONSOLE: log_to_console keeps tick lines on the console" \
    ends_with "$(step_out CONSOLE)" '\[INFO\]  svc-logring-con: tick [0-9]+'
cons=$(nonblank "$(step_out CONSOLE-STATUS)")
cons=$(grep -avE 'svc-logring-con: tick [0-9]+$' <<< "$cons" || true)
check "CONSOLE: status has no log lines" only_line_is "$cons" 'svc-logring-console: running'

# Both handlers lived side by side: the framework's log has the newest line,
# and the service's own ring (8 entries) was full when teardown counted it.
check "OWNRING: the framework's log ran beside the service's ring" \
    has_line "$(step_out OWNRING)" "$(status_re 'svc-logring: ticks done' 'INFO ')"
own=$(step_out OWNRING-STOP)
check "OWNRING: the service's ring kept receiving beside the framework's log" \
    ends_with "$own" 'svc-logring: own ring kept 8'
check "OWNRING: teardown ran, and the service stopped" \
    has_line "$own" 'svc-logring: stopped'

hand=$(step_out HAND)
check "HAND: a too-small tag reads as no log" has_line "$hand" 'svc-logring: small lines=0'
check "HAND: a tag with a NULL pointer reads as no log" has_line "$hand" 'svc-logring: null lines=0'
# The follower, over the hand-built tags: a v2 tag from its quiet mark (line
# 90), the same tag "reloaded" (new epoch, mark 95) from the new mark, and a
# v1 tag (no mark) from now -- nothing.
big_nums_between() {   # big_nums_between TEXT FROM TO -> the "big NNN" numbers between two markers
    sed -n "/^svc-logring: follow: $2\$/,/^svc-logring: follow: $3\$/p" <<< "$1" \
        | grep -aoE '^big [0-9]{3} ' | awk '{print $2+0}' | paste -sd, -
}
follow_v2_from_mark() { [[ "$(big_nums_between "$hand" v2 bumped)" == "$(seq -s, 90 99)" ]]; }
follow_reload_adopts() { [[ "$(big_nums_between "$hand" bumped v1)" == "$(seq -s, 95 99)" ]]; }
follow_v1_from_now() { [[ -z "$(big_nums_between "$hand" v1 end)" ]] && grep -aqx 'svc-logring: follow: end' <<< "$hand"; }
check "HAND: the follower starts at a v2 tag's quiet mark (lines 90..99)" follow_v2_from_mark
check "HAND: a new epoch is a reload: the follower adopts its mark (95..99)" follow_reload_adopts
check "HAND: a v1 tag has no mark: the follower starts from now (nothing)" follow_v1_from_now
check "HAND: a bigger log gives its newest 8192 bytes, starting on a whole line" \
    has_line "$hand" 'svc-logring: big lines=64 first=36 last=99'

no_line_twice() {
    [[ -z "$(grep -aE "^$TS \[INFO \] svc-logring: " <<< "$1" | sort | uniq -d)" ]]
}

check "CALL: a line logged in a foreground call into the driver prints" \
    ends_with "$(step_out CALL)" '\[INFO\]  svc-logring: foreground call'
check "CALL: ...and is kept in the service's log" \
    has_line "$(step_out CALL-STATUS)" "$(status_re 'svc-logring: foreground call' 'INFO ')"

# Followed lines arrive as whole lines at the start of a console line, and
# LIVE: before the launcher's "quitting" (300 ms after "ticks done"), not in
# a flush at the end.
followed_ticks_in_order() {
    local got before
    before=$(sed '/^svc-logring: quitting$/q' <<< "$1")
    grep -aqx 'svc-logring: quitting' <<< "$1" || { echo "    supervise: no 'quitting'" >&2; return 1; }
    got=$(grep -aoE "^$TS \[INFO \] svc-logring: (tick [0-9]+|ticks done)\$" <<< "$before" \
          | sed -E 's/.*svc-logring: //' | paste -sd, -)
    [[ "$got" == "$(seq -f 'tick %g' -s, 1 20),ticks done" ]] || {
        echo "    supervise: followed '$got'" >&2
        return 1
    }
}
sup=$(step_out SUPERVISE)
check "SUPERVISE: the foreground supervise follows the log live: ticks 1..20 and 'ticks done', once each, whole, in order, before the quit" \
    followed_ticks_in_order "$sup"
check "SUPERVISE: setup's line printed during start" ends_with "$sup" 'svc-logring: setup ok'
check "SUPERVISE: the stop's teardown printed" ends_with "$sup" 'svc-logring: teardown ok'
check "SUPERVISE: supervise returned 0" has_line "$sup" 'svc-logring: supervise rc=0'
supf=$(step_out SUPFLOOD)
# 301 lines were logged after setup (flood 1..300, "ticks done"): the
# dropped count plus the lines followed is exactly that, the followed flood
# lines are consecutive up to 300, and the count comes before them. This
# assumes nothing else is kept after the quiet mark at the default level (a
# DEBUG run, or a new INFO line in the attach path, fails it -- falsely).
sup_flood_accounts() {
    local text="$1" dropped nums first count dline fline
    dropped=$(grep -aoxE 'svc-logring: [0-9]+ lines were dropped before they could be shown' <<< "$text" \
              | awk '{print $2}')
    nums=$(grep -aoE "^$TS \[INFO \] svc-logring: flood [0-9]+ " <<< "$text" | awk '{print $6}')
    first=$(head -1 <<< "$nums")
    count=$(grep -c . <<< "$nums")
    dline=$(grep -m1 -anE 'lines were dropped before they could be shown$' <<< "$text" | cut -d: -f1)
    fline=$(grep -m1 -anE "^$TS \[INFO \] svc-logring: flood [0-9]+ " <<< "$text" | cut -d: -f1)
    if [[ -z "$dropped" || -z "$first" ]] \
       || [[ "$(paste -sd, - <<< "$nums")" != "$(seq -s, "$first" 300)" ]] \
       || (( dropped + count + 1 != 301 )) || (( dline >= fline )); then
        echo "    supflood: dropped=$dropped first=$first count=$count (dropped line $dline, first flood line $fline)" >&2
        return 1
    fi
}
check "SUPFLOOD: dropped + followed = the 301 lines logged, the followed ones consecutive to 300, the count first" \
    sup_flood_accounts "$supf"
check "SUPFLOOD: no followed line printed twice" no_line_twice "$supf"
check "SUPFLOOD: ...and 'ticks done' after it" \
    has_line "$supf" "$TS \[INFO \] svc-logring: ticks done"
check "SUPERVISE: no followed line printed twice (the end flush adds only what is new)" \
    no_line_twice "$sup"

# The newest flood lines, consecutive and ending at 300; the oldest dropped
# (first kept > 1); setup's line gone from the log (start printed it on the
# console, in the same slice); no more than the log's 8192 bytes.
flood_kept_newest() {
    local text="$1" nums first last count bytes
    nums=$(grep -aoE 'svc-logring: flood [0-9]+ ' <<< "$text" | awk '{print $3}')
    first=$(head -1 <<< "$nums")
    last=$(tail -1 <<< "$nums")
    count=$(grep -c . <<< "$nums")
    if ! [[ -n "$first" && "$last" == 300 && "$first" -gt 1 ]] \
       || [[ "$(seq -s, "$first" 300)" != "$(paste -sd, - <<< "$nums")" ]] \
       || grep -aqE "^  $TS .*svc-logring: setup ok\$" <<< "$text"; then
        echo "    flood: first=$first last=$last lines=$count (not consecutive to 300, or setup's line kept)" >&2
        return 1
    fi
    # Each kept line, without its two-space indent, plus its newline.
    bytes=$(grep -aE '^  [0-9]{4}-' <<< "$text" | sed 's/^  //' | wc -c)
    # The drop removes at least half the buffer at a time, so a full log of
    # ~210-byte lines holds between ~19 and ~39 of them.
    if ! (( count >= 15 && bytes <= 8192 )); then
        echo "    flood: first=$first last=$last lines=$count bytes=$bytes" >&2
        return 1
    fi
}
check "FLOOD: the newest lines kept, whole and in order, within 8192 bytes" \
    flood_kept_newest "$(step_out FLOOD)"

# On any failure, show what each step printed: the slices say why.
if (( TEST_HOST_FAIL > 0 )); then
    for label in "${LABELS[@]}"; do
        [[ "$label" == DONE ]] && continue
        echo "--- LR-$label ---"
        step_out "$label" | tail -15 | sed 's/^/    /' || true
    done
fi

if ! test_check_leaks; then
    TEST_HOST_FAIL=$((TEST_HOST_FAIL + 1))
fi
test_host_summary "service log ($TEST_ARCH)"
