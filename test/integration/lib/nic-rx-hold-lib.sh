# shellcheck shell=bash
# nic-rx-hold-lib.sh -- the body of the NIC receive-hold tests, one per
# locally carried QEMU patch that bounds what the net layer holds for a guest
# whose rx ring is full (docs/DEBUGGING.md, "Locally carried QEMU patches"):
#   test-e1000-upload-stall-qemu.sh   X64, e1000 + iPXE ROM, patch 0003
#   test-virtio-net-rx-hold-qemu.sh   AARCH64, virtio-net-pci, patch 0004
# What it checks, and why each bound is what it is, is the e1000 test's
# header (the first of them); a wrapper says what differs for its NIC.
# Sourced by a wrapper after its HOSTILE_* settings; never run on its own.
#
# The wrapper sets:
#   NIC_ARCH         the one arch it runs on (X64 / AARCH64); others SKIP
#   NIC_DEVICE       the -device a booted run pins (TEST_NIC_MODEL)
#   NIC_QOM_TYPE     the device's QOM type on the guest (e1000, virtio-net-pci)
#   NIC_COUNTER_QOM  "" when x-rx-hold-drops sits on that device, else the
#                    child path holding it (virtio-net-pci: /virtio-backend)
#   NIC_PATCH        the patch file under scripts/qemu-patches/
#   NIC_PATCH_EVENT  the trace event only a patched QEMU lists
#   NIC_STOCK_EVENT  one stock QEMU lists for that device (the list's control)
#   NIC_FORCE_VAR    the env var that runs it on an unpatched QEMU (RED)
#   NIC_WANT         what nic_guest_ok accepts, for its FAIL message
#   nic_guest_ok NIC -- true when NIC (the guest's net0 -device value) is the
#                    device the patch bounds, as the test needs it
# Its bounds are fixed here, never read from the environment: an exported
# value would loosen a verdict the skip cache then keeps.

if ! command -v ssh >/dev/null 2>&1; then
    echo "SKIP: no ssh(1) on the host -- the upload is a real session"
    exit 77
fi

# Pinned for a booted run, whatever the harness's default becomes (a leased
# guest's NIC is its class's; checked after boot).
export TEST_NIC_MODEL="$NIC_DEVICE"

source "$(dirname "$0")/lib/ssh-hostile-lib.sh"
# Misses that load could explain: counted in the lib's UNJUDGED, reported by
# hostile_finish (which exits 77 for them), never passes.
HOSTILE_UNJUDGED_WHY="missing a timing bound (an upload gap, a banner after a burst) or a burst's own control while one QEMU thread waited for a CPU enough to explain it -- load, not a verdict"

if [[ "$TEST_ARCH" != "$NIC_ARCH" ]]; then
    echo "SKIP: the $NIC_QOM_TYPE rx hold is ${NIC_ARCH}-only (the pool's $TEST_ARCH guests use another NIC)"
    exit 77
fi

# --- does this QEMU carry the patch? ---------------------------------------
NIC_FORCED=no
[[ "${!NIC_FORCE_VAR:-}" == 1 ]] && NIC_FORCED=yes
# require_patched BIN WHAT -- return when BIN (WHAT, for the messages) lists
# the patch's trace event; exit 77 (SKIP) when its readable list lacks it,
# unless $NIC_FORCE_VAR=1; exit 1 when the list cannot be read.
require_patched() {
    local bin="$1" what="$2" events
    if ! events=$("$bin" -trace help 2>&1); then
        echo "FAIL: $what ('$bin -trace help') could not run -- cannot tell whether it carries $NIC_PATCH"
        head -5 <<< "$events" | sed 's/^/      /'
        exit 1
    fi
    if ! grep -qx "$NIC_STOCK_EVENT" <<< "$events"; then
        echo "FAIL: $what ('$bin -trace help') does not list $NIC_STOCK_EVENT -- its event list cannot be read, so the patch's absence would prove nothing"
        exit 1
    fi
    if grep -qx "$NIC_PATCH_EVENT" <<< "$events"; then
        echo "  $what carries the $NIC_QOM_TYPE rx-hold patch ($NIC_PATCH_EVENT)"
        return 0
    fi
    if [[ "$NIC_FORCED" == yes ]]; then
        echo "  $NIC_FORCE_VAR=1: $what lacks the patch -- expect FAIL"
        return 0
    fi
    echo "SKIP: $what lacks the $NIC_QOM_TYPE rx-hold patch (no $NIC_PATCH_EVENT trace event; scripts/qemu-patches/$NIC_PATCH)"
    echo "SKIP: see docs/DEBUGGING.md, \"Locally carried QEMU patches\""
    exit 77
}
# A booted run's QEMU, before booting it. Not pooled: TEST_QEMU_BIN is then
# only this host's QEMU, not the guest's -- the guest's own binary, asked
# below, is the authority.
if ! _test_pooled; then
    require_patched "$TEST_QEMU_BIN" "this run's QEMU ($TEST_QEMU_BIN)"
fi

GRACE_SEC=60
HOSTILE_EXTRA_ARGS="channels=1"
HOSTILE_NET_DUMP="$TEST_TMPDIR/upload.pcap"
HOSTILE_QMP=1          # the hold's drop counter (x-rx-hold-drops)

UPLOAD_BYTES=1048576
# One chunk size per upload, each written every PACE_S: a chunk is one burst.
CHUNKS=(32768 32768 65536 65536)
UPLOADS=${#CHUNKS[@]}
PACE_S=0.05
# The counter's control: datagrams sent at once through a UDP forward to a
# guest port nothing reads -- far past the ring plus the hold's bound.
CONTROL_DATAGRAMS=2000
# A FRESH frame right after a burst: each of FRESH_TRIES rounds writes the
# control's CONTROL_DATAGRAMS datagrams, then at once opens a connection and
# times the guest's SSH banner. The connection's SYN reaches a hold the
# burst has just filled. Dropping the OLDEST at the bound, the SYN is kept
# and waits at most the bound's drain; dropping the NEW frame, the SYN is
# the one lost, and the banner waits out slirp's 1 s SYN retransmit.
# (A flood that does NOT stop is no test of either: past the guest's drain
# rate each policy delivers the same fraction of frames, so a fresh one
# fares alike -- measured 2026-11-15, both stalled for seconds.)
FRESH_TRIES=3
FRESH_MAX_MS=2000       # a lost SYN's retransmit lands at ~3 s: keep this under it
SETTLE_MAX_S=5          # udp_settled's bound on slirp reading a burst
SYN_WAIT_S=3           # syn_queued's bound on slirp making the SYN
GAP_MAX_MS=300

# starvation_explains GAP_MS WAIT_MS -- true when a gap of GAP_MS (a miss of
# GAP_MAX_MS) could be QEMU's CPU wait alone: WAIT_MS, measured (an integer),
# is at least the gap's excess over the bound. Unmeasured explains nothing.
# (run_delay_explains_miss in scripts/axl-common.sh; test-sleep-qemu.sh
# judges by the same rule.)
starvation_explains() {
    run_delay_explains_miss "$1" "$GAP_MAX_MS" "$2"
}
# The rule, against fixed figures relative to the bound, before booting: a
# rule that excused everything (or nothing) would only show under load. The
# last case is the witness itself: four threads +300 ms each (readings as
# thread_run_delays prints them) read 300 ms -- which must not excuse the
# stall -- where their SUM, 1200 ms, would have.
_rto=$((GAP_MAX_MS + 1200))
_b4=$'11 1000000000\n12 1000000000\n13 1000000000\n14 1000000000'
_a4=$'11 1300000000\n12 1300000000\n13 1300000000\n14 1300000000'
_w4=$(run_delay_window_max_ms "$_b4" "$_a4") || _w4=""
if starvation_explains "$_rto.5" 200 || ! starvation_explains "$_rto" 1200 \
   || starvation_explains "$_rto" 1199 || starvation_explains "$_rto" "" \
   || starvation_explains "$_rto" "$_w4" \
   || ! starvation_explains "$_rto" "$(run_delay_window_ms "$_b4" "$_a4")"; then
    echo "FAIL: the starvation rule misjudges its fixed cases (gap $_rto ms: 200, 1199, unmeasured and"
    echo "      4 threads x 300 ms (read as ${_w4:-nothing}) must not excuse it; 1200, and that window's sum, must)"
    exit 1
fi

hostile_boot "$NIC_QOM_TYPE paced upload"

# hold_drops -- the guest NIC's x-rx-hold-drops (frames its bounded hold
# dropped), or a non-zero return with why on stderr when it cannot be read.
NIC_QOM=""
hold_drops() {
    local c name out
    if [[ -z "$NIC_QOM" ]]; then
        for c in /machine/peripheral-anon /machine/peripheral; do
            if ! out=$(test_qmp qom-list "{\"path\": \"$c\"}" 2>&1); then
                echo "QMP qom-list $c failed: $out" >&2
                return 1
            fi
            # jq's own status, not just its output: a jq that cannot run
            # prints nothing, which would read as "no NIC" and then as a
            # QEMU without the counter.
            if ! name=$(jq -r --arg t "child<$NIC_QOM_TYPE>" '[.[] | select(.type == $t) | .name][0] // empty' \
                            <<< "$out" 2>&1); then
                echo "jq could not read the QOM listing (${name:-no output}) -- is jq installed?" >&2
                return 1
            fi
            [[ -n "$name" ]] && { NIC_QOM="$c/$name$NIC_COUNTER_QOM"; break; }
        done
        [[ -n "$NIC_QOM" ]] || { echo "no $NIC_QOM_TYPE in the guest's QOM tree" >&2; return 1; }
    fi
    if ! out=$(test_qmp qom-get "{\"path\": \"$NIC_QOM\", \"property\": \"x-rx-hold-drops\"}" 2>&1); then
        echo "qom-get $NIC_QOM x-rx-hold-drops failed: $out" >&2
        return 1
    fi
    [[ "$out" =~ ^[0-9]+$ ]] || { echo "x-rx-hold-drops read '$out'" >&2; return 1; }
    echo "$out"
}

SSH_PK=(-p "$HOST_PORT" -o StrictHostKeyChecking=no
        -o UserKnownHostsFile=/dev/null -o BatchMode=yes
        -o ConnectTimeout=20 -o IdentitiesOnly=yes -o IdentityAgent=none
        -o PreferredAuthentications=publickey -i "$TEST_TMPDIR/good")

# The qemu process, for the CPU-wait witness. test_run_background's pid is
# the setpriv/env prefix that EXECS into qemu, so it is normally qemu itself
# (qemu_real_pid, which descends from a run-qemu.sh wrapper, finds no child
# there); confirmed by comm, never assumed.
RPID=""
if QPID=$(test_guest_qemu_pid); then
    if [[ "$(cat "/proc/$QPID/comm" 2>/dev/null)" == qemu-system* ]]; then
        RPID=$QPID
    else
        RPID=$(qemu_real_pid "$QPID") || RPID=""
    fi
fi

# --- THE GUEST'S QEMU: the binary it runs, and its NIC ------------------------
if [[ -z "$RPID" ]]; then
    echo "FAIL: the guest's QEMU process was not found (pid ${QPID:-none}) -- cannot tell what it runs"
    exit 1
fi
GUEST_EXE=$(readlink "/proc/$RPID/exe" 2>/dev/null || echo "?")
require_patched "/proc/$RPID/exe" "the guest's QEMU (pid $RPID, $GUEST_EXE)"
# Its NIC on net0 -- the value of the -device whose options name netdev=net0,
# wherever it sits in the argv: the device the patch bounds (nic_guest_ok).
mapfile -d '' -t GUEST_ARGV < "/proc/$RPID/cmdline"
GUEST_NIC=""
for ((i = 0; i + 1 < ${#GUEST_ARGV[@]}; i++)); do
    if [[ "${GUEST_ARGV[i]}" == -device && ",${GUEST_ARGV[i + 1]}," == *,netdev=net0,* ]]; then
        GUEST_NIC="${GUEST_ARGV[i + 1]}"
        break
    fi
done
echo "  guest NIC: ${GUEST_NIC:-none found}"
if ! nic_guest_ok "$GUEST_NIC"; then
    echo "FAIL: the guest's NIC on net0 is not $NIC_WANT ('${GUEST_NIC:-none}') -- the bound would pass whatever QEMU does"
    exit 1
fi

declare -a WAITS WALLS
declare -a DROPS
if ! hold_drops > /dev/null 2> "$TEST_TMPDIR/drops.err"; then
    if [[ "$NIC_FORCED" != yes ]]; then
        echo "FAIL: cannot read the guest $NIC_QOM_TYPE's hold-drop counter: $(cat "$TEST_TMPDIR/drops.err")"
        echo "      (a QEMU whose patch predates the counter answers that x-rx-hold-drops is not found: rebuild it from scripts/qemu-patches/$NIC_PATCH)"
        exit 1
    fi
    # Forced onto an unpatched QEMU: every drop check reads "unread" and
    # fails, and the timing checks still run -- they are the RED that counts.
    echo "  $NIC_FORCE_VAR=1: no hold-drop counter ($(cat "$TEST_TMPDIR/drops.err")) -- every drop check will FAIL as unread"
fi
if wants paced-upload; then
    for ((u = 1; u <= UPLOADS; u++)); do
        CHUNK=${CHUNKS[u - 1]}
        d0=$(hold_drops) || d0=""
        head -c "$UPLOAD_BYTES" /dev/urandom > "$TEST_TMPDIR/in-$u.bin"
        want=$(sha256sum < "$TEST_TMPDIR/in-$u.bin" | cut -d' ' -f1)
        w0="" w1="" WAIT="" rc=0
        [[ -n "$RPID" ]] && { w0=$(thread_run_delays "$RPID") || w0=""; }
        t0=$(date +%s.%N)
        # A chunk every 50 ms: the ring drains between bursts, which is what
        # lets one burst overflow it.
        { for ((o = 0; o < UPLOAD_BYTES; o += CHUNK)); do
              dd if="$TEST_TMPDIR/in-$u.bin" bs="$CHUNK" skip=$((o / CHUNK)) count=1 status=none
              sleep "$PACE_S"
          done; } \
            | timeout 90 ssh -v -E "$TEST_TMPDIR/ssh-upload-$u.log" "${SSH_PK[@]}" \
                  root@127.0.0.1 sink > "$TEST_TMPDIR/upload-$u.out" 2> "$TEST_TMPDIR/upload-$u.err" \
            || rc=$?
        t1=$(date +%s.%N)
        if [[ -n "$w0" ]] && w1=$(thread_run_delays "$RPID"); then
            WAIT=$(run_delay_window_max_ms "$w0" "$w1") || WAIT=""
        fi
        DUMP_LOGS+=("$TEST_TMPDIR/ssh-upload-$u.log")
        WAITS[u]="$WAIT"
        WALLS[u]=$(awk -v a="$t0" -v b="$t1" 'BEGIN { printf "%.3f", b - a }')
        # A witness that cannot read turns every load miss into a FAIL and
        # hides that it went blind: its own check.
        check "upload $u: QEMU's CPU wait was measured (${WAIT:-unmeasured})" \
            test -n "$WAIT"
        check "upload $u: ssh exited 0 (rc=$rc)" test "$rc" = 0
        check "upload $u: the guest's sink got all $UPLOAD_BYTES bytes, hash intact" \
            test "$(tr -d '\r\n' < "$TEST_TMPDIR/upload-$u.out")" = "sink $UPLOAD_BYTES $want"
        d1=$(hold_drops) || d1=""
        DROPS[u]=""
        [[ -n "$d0" && -n "$d1" ]] && DROPS[u]=$((d1 - d0))
        check "upload $u ($((CHUNK / 1024)) KiB bursts): the $NIC_QOM_TYPE hold dropped no frame at its bound (${DROPS[u]:-unread})" \
            test "${DROPS[u]:-unread}" = 0
    done
fi

# _udp_rxq_set PORT -- UDP_RXQ: bytes queued, unread, on the host UDP socket
# bound to 127.0.0.1:PORT (slirp's end of the forward), from /proc/net/udp,
# read in this shell (no fork: ~1 ms). Non-zero return when no such socket
# is there.
_udp_rxq_set() {           # the reading, into UDP_RXQ, in this shell
    local want sl local rem st q rest
    printf -v want '0100007F:%04X' "$1"
    while read -r sl local rem st q rest; do
        if [[ "$local" == "$want" ]]; then
            UDP_RXQ=$((16#${q#*:}))
            return 0
        fi
    done < /proc/net/udp
    return 1
}

# udp_settled PORT -- (in this shell: it sets SETTLE) make sure slirp has
# read every datagram of the burst before the connection's SYN is made:
# otherwise slirp feeds the rest in AFTER the SYN, and a bound that drops
# the oldest evicts it (measured: 85-213 KB queued there with QEMU on a
# contended CPU, empty within ~10 ms). Polls until two readings in a row are
# empty, SETTLE_MAX_S at most; SETTLE says rxq=<first bytes>[ settled after
# <n> polls]. Non-zero when it never drained or the socket was not there.
udp_settled() {
    local port="$1" q first n=0 zeros=0 end
    UDP_RXQ=""
    _udp_rxq_set "$port" || { SETTLE="no UDP socket on 127.0.0.1:$port"; return 1; }
    first=$UDP_RXQ
    end=$(( $(now_ms) + SETTLE_MAX_S * 1000 ))
    while (( $(now_ms) < end )); do
        read -r -t 0.005 -u "$nap_fd" _ || true
        n=$((n + 1))
        _udp_rxq_set "$port" || { SETTLE="rxq=$first, then the socket was gone"; return 1; }
        q=$UDP_RXQ
        if ((q == 0)); then
            zeros=$((zeros + 1))
            ((zeros >= 2)) && { SETTLE="rxq=$first settled after $n polls"; return 0; }
        else
            zeros=0
        fi
    done
    SETTLE="rxq=$first never drained in ${SETTLE_MAX_S} s"
    return 1
}

# judge NAME OK MISS_EXPLAINED -- PASS when OK is yes; otherwise
# UNJUDGED-CHECK when MISS_EXPLAINED is yes (the guest's QEMU waited for a
# CPU enough to account for the miss: hostile_finish then exits 77), else
# FAIL.
judge() {
    if [[ "$2" == yes ]]; then
        echo "PASS: $1"
        pass=$((pass + 1))
    elif [[ "$3" == yes ]]; then
        echo "UNJUDGED-CHECK: $1 -- the guest's QEMU waited for a CPU enough to explain it: load, not a verdict"
        UNJUDGED=$((UNJUDGED + 1))
    else
        echo "FAIL: $1"
        fail=$((fail + 1))
    fi
}

# now_ms -- the wall clock in ms, from $EPOCHREALTIME: no fork.
now_ms() {
    local t=${EPOCHREALTIME/[.,]/}
    echo $((t / 1000))
}

# banner_open / banner_read -- a new connection to the guest's SSH port
# (fd 8), then BANNER_MS: the ms from BANNER_T0 (banner_open sets it; the
# round resets it when the guest resumes) to the banner line, or empty when
# none came within 10 s. Through slirp the connect completes at once (slirp
# accepts for the guest); the banner needs the guest to have received the
# connection's SYN. In this shell, never in $(...): they set globals.
banner_open() {
    BANNER_MS="" BANNER_T0=${EPOCHREALTIME/[.,]/}
    { exec 8<> "/dev/tcp/127.0.0.1/$HOST_PORT"; } 2>/dev/null
}

# syn_queued -- wait (SYN_WAIT_S at most) until slirp holds the connection
# banner_open made in SYN_SENT toward the guest's SSH port (`info usernet`):
# its SYN has been handed to the NIC, behind the whole burst.
syn_queued() {
    local out end usernet
    end=$(( $(now_ms) + SYN_WAIT_S * 1000 ))
    while (( $(now_ms) < end )); do
        out=$(test_qmp human-monitor-command '{"command-line": "info usernet"}' 2>/dev/null) || out=""
        if usernet=$(jq -r . <<< "$out" 2>/dev/null) \
                && grep -Eq "^ *TCP\[SYN_SENT\] .* 10\.0\.2\.15 +$GUEST_PORT " <<< "$usernet"; then
            return 0
        fi
        read -r -t 0.05 -u "$nap_fd" _ || true
    done
    return 1
}
banner_read() {
    local line="" t1
    IFS= read -r -t 10 line <&8 || line=""
    t1=${EPOCHREALTIME/[.,]/}
    exec 8<&- 8>&-
    [[ "$line" == SSH-* ]] && BANNER_MS=$(((t1 - BANNER_T0) / 1000))
    return 0
}

# The counter's control: a burst it must see. A UDP forward to a guest port
# nothing reads (the datagrams still cross the NIC), CONTROL_DATAGRAMS
# written at once from the host through one socket (bash's /dev/udp).
if wants paced-upload; then
    # Its own host port, claimed for UDP (the hostile library's slots are
    # TCP and all spoken for).
    axl_alloc_host_port cport 1 udp || exit 1
    said=$(test_qmp human-monitor-command \
               "{\"command-line\": \"hostfwd_add net0 udp:127.0.0.1:${cport}-:9\"}") || said="(QMP failed)"
    if [[ "$said" != '""' ]]; then
        check "control: the UDP forward for the counter's burst was added (hostfwd_add said $said)" false
    else
        c0=$(hold_drops) || c0=""
        exec 7> "/dev/udp/127.0.0.1/$cport"
        for ((k = 0; k < CONTROL_DATAGRAMS; k++)); do
            printf 'axl-hold-drop-control' >&7
        done
        exec 7>&-
        sleep 2                          # the guest drains what was held
        c1=$(hold_drops) || c1=""
        ctl_delta=""; [[ -n "$c0" && -n "$c1" ]] && ctl_delta=$((c1 - c0))
        check "control: a $CONTROL_DATAGRAMS-datagram burst raised the hold-drop counter (by ${ctl_delta:-unread}) -- it can see a drop" \
            test "${ctl_delta:-0}" -gt 0

        # A FIFO opened read-write that nobody writes: `read -t` on it is a
        # sleep below a millisecond without forking sleep(1).
        mkfifo "$TEST_TMPDIR/nap.fifo"
        exec {nap_fd}<> "$TEST_TMPDIR/nap.fifo"
        # A fresh frame right after a burst, FRESH_TRIES rounds, each judged
        # with the CPU wait of the guest's QEMU over that round (the
        # upload gaps' rule: a miss that wait accounts for is UNJUDGED).
        for ((k = 1; k <= FRESH_TRIES; k++)); do
            f0=$(hold_drops) || f0=""
            r0=$(thread_run_delays "$RPID") || r0=""
            # The guest is PAUSED from before the burst until its SYN is
            # queued behind it: no frame drains meanwhile, so the SYN meets
            # a full hold every time, and nothing reaches the NIC after it.
            # Running, the guest frees a slot every ~11 ms, and a bound
            # dropping the NEW frame takes the SYN into whichever slot is
            # free -- measured without the pause: that luck let the SYN
            # through in 3 to 7 rounds of 9, depending on how long the path
            # from the burst to the connection was.
            ms="" settled=no queued=no
            if test_qmp stop > /dev/null 2>&1; then
                exec 7> "/dev/udp/127.0.0.1/$cport"
                for ((j = 0; j < CONTROL_DATAGRAMS; j++)); do
                    printf 'axl-hold-drop-fresh' >&7
                done
                exec 7>&-
                udp_settled "$cport" && settled=yes
                if [[ "$settled" == yes ]] && banner_open && syn_queued; then
                    queued=yes
                fi
                if ! test_qmp cont > /dev/null 2>&1; then
                    echo "FAIL: fresh round $k: the guest could not be resumed (QMP cont)"
                    exit 1
                fi
                if [[ "$queued" == yes ]]; then
                    BANNER_T0=${EPOCHREALTIME/[.,]/}     # the guest runs again from here
                    banner_read
                    ms=$BANNER_MS
                else
                    exec 8<&- 8>&- 2>/dev/null || true
                fi
                settle="$SETTLE; SYN queued: $queued"
            else
                settle="the guest could not be paused (QMP stop)"
            fi
            f1=$(hold_drops) || f1=""
            rw=""
            if [[ -n "$r0" ]] && r1=$(thread_run_delays "$RPID"); then
                rw=$(run_delay_window_max_ms "$r0" "$r1") || rw=""
            fi
            fd=unread; [[ -n "$f0" && -n "$f1" ]] && fd=$((f1 - f0))
            loaded=no; [[ "$rw" =~ ^[0-9]+$ ]] && ((rw >= AXL_STARVE_MAX_MS)) && loaded=yes
            echo "  fresh round $k: settle $settle; banner_ms=${ms:-none} hold_drops=$fd cpu_wait_max_thread_ms=${rw:-unmeasured}"
            # The round's own control: slirp read the whole burst, then
            # queued the SYN, and the burst overflowed the bound -- so the
            # SYN met a full hold, with nothing behind it.
            ok=no; [[ "$queued" == yes && "$fd" =~ ^[0-9]+$ ]] && ((fd > 0)) && ok=yes
            judge "fresh round $k: slirp read the whole burst, then queued the connection's SYN, and the burst overflowed the hold's bound (dropped $fd; $settle)" \
                "$ok" "$loaded"
            if [[ "$queued" == yes ]]; then
                ok=no; [[ -n "$ms" ]] && ((ms <= FRESH_MAX_MS)) && ok=yes
                # No banner in banner_ms's 10 s reads as 10 s for the rule.
                explained=no; run_delay_explains_miss "${ms:-10000}" "$FRESH_MAX_MS" "$rw" && explained=yes
                judge "fresh round $k: a connection whose SYN met the burst's full hold got the guest's banner within $FRESH_MAX_MS ms of the guest resuming (${ms:-none} ms)" \
                    "$ok" "$explained"
            fi
            sleep 1                      # the hold drains before the next round
        done
        test_qmp human-monitor-command \
            "{\"command-line\": \"hostfwd_remove net0 udp:127.0.0.1:${cport}\"}" > /dev/null || true
    fi
fi

# The capture is written frame by frame (filter-dump), so it is complete
# once the uploads have returned.
if wants paced-upload; then
    if ! GAPS=$(python3 "$(dirname "$0")/lib/upload-gaps.py" "$HOSTILE_NET_DUMP" "$GUEST_PORT" \
                    "$UPLOAD_BYTES"); then
        check "the capture holds the uploads ($GAPS)" false
    fi
    nlines=$(grep -c '^UPLOAD-GAPS ' <<< "$GAPS" || true)
    check "the capture holds exactly $UPLOADS uploads (${nlines:-0})" test "${nlines:-0}" = "$UPLOADS"
    u=0
    while read -r line; do
        u=$((u + 1))
        # (|| gap="": a line without the figure must reach the FAIL below,
        # not end the script under set -e with no verdict line.)
        gap=$(grep -oP 'max_gap_ms=\K[0-9.]+' <<< "$line") || gap=""
        w="${WAITS[u]:-}"
        wfig="cpu_wait_max_thread_ms=$w"; [[ -n "$w" ]] || wfig="cpu_wait=unmeasured"
        pacer=$(awk -v n=$((UPLOAD_BYTES / CHUNKS[u - 1])) -v p="$PACE_S" 'BEGIN { printf "%.2f", n * p }')
        echo "  upload $u: chunk_kib=$((CHUNKS[u - 1] / 1024)) ${line#UPLOAD-GAPS } wall_s=${WALLS[u]:-?} pacer_s=$pacer hold_drops=${DROPS[u]:-unread} $wfig"
        name="upload $u: no send gap of $GAP_MAX_MS ms or more in the bulk phase (longest ${gap:-?} ms) -- $wfig"
        # A gap that is not a number was not measured, and passes nothing:
        # awk would read an empty one as 0 ms.
        if [[ ! "$gap" =~ ^[0-9]+(\.[0-9]+)?$ ]]; then
            echo "FAIL: $name -- the capture gave no readable gap (max_gap_ms='$gap')"
            fail=$((fail+1))
        elif awk -v g="$gap" -v m="$GAP_MAX_MS" 'BEGIN { exit !(g + 0 < m) }'; then
            echo "PASS: $name"
            pass=$((pass+1))
        elif starvation_explains "$gap" "$w"; then
            echo "UNJUDGED-CHECK: $name -- one QEMU thread waited ${w} ms for a CPU, at least the gap's ${gap} - $GAP_MAX_MS ms excess: load could explain it"
            UNJUDGED=$((UNJUDGED + 1))
        else
            echo "FAIL: $name"
            fail=$((fail+1))
        fi
    done < <(grep '^UPLOAD-GAPS ' <<< "$GAPS")
fi

# Any failure, functional or a miss load cannot explain, is the verdict.
# Otherwise a miss load could explain is not one, either way: hostile_finish
# returns 77 with an UNJUDGED: line, and this, the last command, exits with it.
hostile_finish
