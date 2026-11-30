# shellcheck shell=bash
# axl-log-lines.sh -- read a serial log in which AxlLog lines landed INSIDE
# other output. Never run on its own; test-log-unsplice.sh tests it.
#
# A resident service's loop tick runs at TPL_CALLBACK. When it logs, its line
# can interrupt whatever the foreground is writing -- the Shell's `echo`, or a
# launcher's own log line -- part-way through one ConOut write, so the whole
# line, CR LF and all, lands in the middle of another:
#
#     T11:25:10.268952 [INFO]  svc-tdfail: clear from a tick rc=0
#     DFAIL-RC=0x0
#
# was the Shell's `echo TDFAIL-RC=0x0`. That is the console working as built
# (whether a service's log should wait for the foreground is a library design
# question); these helpers only change how a suite READS it.
#
# A log line is recognised by its prefix, exactly as format_console_line()
# in src/log/axl-log.c writes it: "HH:MM:SS" (".uuuuuu" only when the
# microseconds are not 0), one space, then the level tag padded to 8 --
# "[ERROR] ", "[WARN]  ", "[INFO]  ", "[DEBUG] ", "[TRACE] ". The clock is
# required: a console with timestamps off writes a bare "[INFO]  ", which is
# too weak a signature to look for in the middle of someone else's text, and
# the suites that use this run with them on.
#
# The ERE is written for both grep -E and `awk -v`: intervals spelled out
# ([0-9][0-9] -- an older mawk has no {n}) and no backslashes (awk -v
# processes escapes, so "\[" would reach the regex as a bare "["); a literal
# ".", "[" or "]" is a bracket expression instead.

AXL_LOG_PREFIX_ERE='[0-9][0-9]:[0-9][0-9]:[0-9][0-9]([.][0-9][0-9][0-9][0-9][0-9][0-9])? ([[](ERROR|DEBUG|TRACE)[]] |[[](WARN|INFO)[]]  )'

# axl_log_unsplice IN OUT -- IN (a clean log: CRs gone) with every AxlLog
# line that began mid-line lifted onto its own line, and the text it
# interrupted joined back together:
#
#     T<log line>          <log line>
#     DFAIL-RC=0x0    ->   TDFAIL-RC=0x0
#
# Every newline ends exactly one line: the innermost one still open, which is
# the LAST log prefix on the physical line. What came before it is unfinished
# and continues on the next physical line, so it is carried there. That
# handles a log line inside a log line (a launcher's verdict split by a
# tick's line) and two interruptions of one Shell line alike. The lifted line
# goes BEFORE the line it interrupted: it was written while that line was in
# progress, so a split step marker keeps its log line in the step that
# marker ends.
#
# Idempotent: in a repaired log a log prefix only ever starts a line. A line
# still unfinished at the end of IN is written as it is.
axl_log_unsplice() {
    awk -v re="$AXL_LOG_PREFIX_ERE" '
        # 1-based start of the LAST log prefix in s, 0 for none.
        function last_prefix(s,    off, r, p) {
            off = 0; p = 0
            while ((r = match(substr(s, off + 1), re)) > 0) {
                p = off + r
                off = p
            }
            return p
        }
        {
            sub(/\r$/, "")
            line = carry $0
            carry = ""
            p = last_prefix(line)
            if (p > 1) {
                print substr(line, p)
                carry = substr(line, 1, p - 1)
            } else {
                print line
            }
        }
        END { if (carry != "") print carry }
    ' "$1" > "$2"
}

# axl_log_count FILE MESSAGE_ERE -- how many AxlLog lines in FILE carry a
# message (from the domain on) matching MESSAGE_ERE, anchored at both ends.
# The lines are lifted out first, so one that landed mid-line, or was split
# by another, counts like any other; FILE may be raw or already repaired.
axl_log_count() {
    local tmp
    tmp=$(mktemp) || return 1
    axl_log_unsplice "$1" "$tmp"
    grep -acE -- "^${AXL_LOG_PREFIX_ERE}(${2})\$" "$tmp" || true
    rm -f "$tmp"
}
