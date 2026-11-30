#!/bin/bash
# test-meta: arch=none needs= est=1 local-only=0
# test-log-unsplice.sh -- lib/axl-log-lines.sh repairs a serial log in which
# a resident service's AxlLog line landed in the MIDDLE of foreground output.
#
# A service's loop tick runs at TPL_CALLBACK and can interrupt the Shell (or a
# launcher's own log line) part-way through one ConOut write, so its whole
# line -- "HH:MM:SS.uuuuuu [INFO]  domain: message" CR LF -- lands inside
# another. Captured from test-service-teardown-fail-qemu.sh under load:
#
#     T11:25:10.268952 [INFO]  svc-tdfail: clear from a tick rc=0
#     DFAIL-RC=0x0
#
# which was the Shell's `echo TDFAIL-RC=0x0`. A suite reading step markers
# then finds neither half, and an anchored verdict count misses a verdict a
# tick split or was spliced into. The fixture below is that capture plus the
# other shapes the same mechanism makes; each is asserted exactly: the
# repaired view, byte for byte, and the verdict counts.
#
# Host-only: no QEMU, no build.
#
# Usage: ./test/integration/test-log-unsplice.sh

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit; defines functions only

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/axl-log-lines.sh
source "$SCRIPT_DIR/lib/axl-log-lines.sh"

WORK="$(mktemp -d -t axl-unsplice.XXXXXXXX)"; axl_trap_exit 'rm -rf "$WORK"'

PASS=0; FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL + 1)); }

# The interleaved serial log, as test_clean_log leaves it (CRs dropped).
# Line by line:
#   1-5   a step whose launcher verdict and markers are whole (the control);
#   6-7   THE CAPTURE: the Shell's TDFAIL-RC=0x0 split after "T";
#   8-9   a step MARKER split by a log line with no fractional second (the
#         console omits ".uuuuuu" when the microseconds read 0);
#   10-11 a launcher's VERDICT split by a tick's log line -- a log line
#         inside a log line;
#   12-13 the same, captured under load (this suite, 2026-11-15): split
#         INSIDE the level tag's padding, "[INFO]" | "  mem: ...", so the
#         outer line's clock and tag are not a prefix the parser looks for;
#   14-15 a log line that landed after the Shell's text, before its newline;
#   16-19 two log lines inside one Shell line, an untouched log line between
#         the halves, and a split right after a digit ("0x1" + "11:25:..."
#         -- the clock's colon fixes where the log line starts);
#   20-21 a leak report spliced into the Shell's echo;
#   22    a line that is neither, kept as it is.
cat > "$WORK/in.log" <<'EOF'
TDFAIL-START-C
11:25:10.201104 [INFO]  svc-tdfail: setup fails=0 attach-fail=0
11:25:10.201220 [INFO]  svc-tdfail: degrade from setup rc=0
11:25:10.203001 [INFO]  mem: no leaks detected
TDFAIL-RC=0x0
T11:25:10.268952 [INFO]  svc-tdfail: clear from a tick rc=0
DFAIL-RC=0x0
TDFAIL-STA11:25:11 [WARN]  svc-tdfail: no fraction
TUS-C
11:25:12.000001 [INFO]  mem: no le11:25:12.000002 [INFO]  svc-tdfail: degrade from a tick rc=0
aks detected
16:57:06.701336 [INFO]16:57:06.712949 [INFO]  svc-tdfail: degrade from a tick rc=0
  mem: no leaks detected
svc-tdfail: running11:25:12.500000 [DEBUG] svc-tdfail:tdfail_tick:165: debug located

TDFAIL-11:25:13.000001 [ERROR] svc-tdfail: first
11:25:13.000002 [INFO]  svc-tdfail: whole, between the halves
RC=0x111:25:13.000003 [INFO]  svc-tdfail: second

TDFAIL-R11:25:14.000001 [WARN]  mem: === AxlMem leak report: 1 allocations, 64 bytes ===
C=0x1
[TRACE] not a log line: no clock
EOF

# What the Shell printed, each log line on its own line before the line it
# interrupted (it was written while that line was in progress, so it belongs
# to the step that line ends -- a split marker keeps its log line in the
# step BEFORE the marker).
cat > "$WORK/want.log" <<'EOF'
TDFAIL-START-C
11:25:10.201104 [INFO]  svc-tdfail: setup fails=0 attach-fail=0
11:25:10.201220 [INFO]  svc-tdfail: degrade from setup rc=0
11:25:10.203001 [INFO]  mem: no leaks detected
TDFAIL-RC=0x0
11:25:10.268952 [INFO]  svc-tdfail: clear from a tick rc=0
TDFAIL-RC=0x0
11:25:11 [WARN]  svc-tdfail: no fraction
TDFAIL-STATUS-C
11:25:12.000002 [INFO]  svc-tdfail: degrade from a tick rc=0
11:25:12.000001 [INFO]  mem: no leaks detected
16:57:06.712949 [INFO]  svc-tdfail: degrade from a tick rc=0
16:57:06.701336 [INFO]  mem: no leaks detected
11:25:12.500000 [DEBUG] svc-tdfail:tdfail_tick:165: debug located
svc-tdfail: running
11:25:13.000001 [ERROR] svc-tdfail: first
11:25:13.000002 [INFO]  svc-tdfail: whole, between the halves
11:25:13.000003 [INFO]  svc-tdfail: second
TDFAIL-RC=0x1
11:25:14.000001 [WARN]  mem: === AxlMem leak report: 1 allocations, 64 bytes ===
TDFAIL-RC=0x1
[TRACE] not a log line: no clock
EOF

axl_log_unsplice "$WORK/in.log" "$WORK/got.log"
if cmp -s "$WORK/want.log" "$WORK/got.log"; then
    pass "unsplice: every log line lifted out, the Shell's text joined exactly"
else
    fail "unsplice: every log line lifted out, the Shell's text joined exactly"
    diff -u "$WORK/want.log" "$WORK/got.log" | sed 's/^/    /'
fi

# Idempotent: the suites count over the repaired view too.
axl_log_unsplice "$WORK/got.log" "$WORK/again.log"
if cmp -s "$WORK/got.log" "$WORK/again.log"; then
    pass "unsplice: a repaired log is its own repair"
else
    fail "unsplice: a repaired log is its own repair"
    diff -u "$WORK/got.log" "$WORK/again.log" | sed 's/^/    /'
fi

# The captured step reads as the Shell printed it.
n=$(grep -acxF 'TDFAIL-RC=0x0' "$WORK/got.log")
if [[ "$n" == 2 ]]; then
    pass "the captured split marker reads TDFAIL-RC=0x0 (2 in all)"
else
    fail "the captured split marker reads TDFAIL-RC=0x0 (2 in all; saw $n)"
fi

# Verdicts are counted from the log lines themselves, wherever they landed:
# the whole one and the two a tick split. The suite's old count,
# `grep -c 'mem: no leaks detected$'`, sees two of the three in the raw log.
n=$(axl_log_count "$WORK/in.log" 'mem: no leaks detected')
if [[ "$n" == 3 ]]; then
    pass "verdicts: 3 clean, the two split ones included"
else
    fail "verdicts: 3 clean, the two split ones included (saw $n)"
fi
n=$(axl_log_count "$WORK/in.log" 'mem: === AxlMem leak report: .*')
if [[ "$n" == 1 ]]; then
    pass "verdicts: the spliced leak report is counted (1)"
else
    fail "verdicts: the spliced leak report is counted (saw $n)"
fi
# Exact, not a substring: a message that merely STARTS with the verdict is
# not one.
printf '%s\n' '11:25:15.000001 [INFO]  mem: no leaks detected (not)' > "$WORK/near.log"
n=$(axl_log_count "$WORK/near.log" 'mem: no leaks detected')
if [[ "$n" == 0 ]]; then
    pass "verdicts: a longer message is not a verdict"
else
    fail "verdicts: a longer message is not a verdict (saw $n)"
fi

echo ""
echo "log unsplice: $PASS passed, $FAIL failed"
[[ $FAIL -eq 0 ]]
