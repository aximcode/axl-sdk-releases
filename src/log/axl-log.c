/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-log.c
    AxlLog core — level filtering, domain overrides, console output
    with optional timestamps and func/line, and handler dispatch.

    Migrated from AxlLog.c(EDK2-style) to GLib-style API.
**/

#include <stddef.h>
#include <stdarg.h>
#include <stdbool.h>
#include "../backend/axl-backend.h"
#include <axl/axl-log.h>
#include "axl-log-dispatch.h"
#include "axl-log-line.h"
#include "axl-log-handler.h"
#include <axl/axl-str.h>
#include <axl/axl-format.h>

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

#define MAX_DOMAINS   8
#define MAX_HANDLERS  8
#define DOMAIN_LEN    16
#define MSG_BUF_SIZE  512
/* A console line: time (24), tag, domain, an 80-byte function and its line
   number, the whole message, CRLF and NUL. */
#define CONSOLE_LINE_SIZE  (MSG_BUF_SIZE + 192)

/* Sentinel return values for parse_level_keyword. Both are negative
 * integers far below AXL_LOG_ERROR (=0) so the filter check
 * `level > effective_level` always evaluates to "filtered" if either
 * is stored as a domain/global level — but they MUST be distinct
 * from each other so apply_one_entry can tell them apart. */
#define LEVEL_PARSE_UNKNOWN  (-100)   /* "garbage" → ignore */
#define LEVEL_OFF            (-10)    /* "off" / "none" / "silent" */

// ---------------------------------------------------------------------------
// buf_write adapter for axl_vformat
// ---------------------------------------------------------------------------

typedef struct {
    char   *buf;
    size_t  pos;
    size_t  size;
} BufCtx;

static void
buf_write(const char *data, size_t len, void *ctx)
{
    BufCtx *bc = (BufCtx *)ctx;
    size_t avail = bc->size - bc->pos - 1;
    if (len > avail) {
        len = avail;
    }
    axl_memcpy(bc->buf + bc->pos, data, len);
    bc->pos += len;
    bc->buf[bc->pos] = '\0';
}

// ---------------------------------------------------------------------------
// Global State
// ---------------------------------------------------------------------------

static int            mGlobalLevel      = AXL_LOG_INFO;
static bool           mConsoleEnabled   = true;
static bool           mConsoleTimestamp  = true;
static bool           mConsoleColor     = true;

static char           mDomains[MAX_DOMAINS][DOMAIN_LEN];
static int            mDomainLevels[MAX_DOMAINS];
static size_t         mDomainCount      = 0;

static AxlLogHandler  mHandlers[MAX_HANDLERS];
static void          *mHandlerData[MAX_HANDLERS];
static const char    *mHandlerDomains[MAX_HANDLERS];
static int            mHandlerMaxLevel[MAX_HANDLERS];
static bool           mHandlerFiltered[MAX_HANDLERS];
static size_t         mHandlerCount     = 0;

static int            mFatalLevel       = -1;   // disabled

/* Lazy-init guard: ensure_env_init_once() reads AXL_LOG_LEVEL on the
   first log emission and applies the global/per-domain levels it
   parsed. The flag prevents re-parsing on every subsequent call. */
static bool           mEnvInitDone      = false;
static bool           mFatalTriggered   = false;
static EFI_HANDLE     mFatalImageHandle = NULL;

/* The console redirect (axl_log_set_console_serial): while set, each
   finished console line goes here instead of to standard error. */
static AxlLogConsoleSink mConsoleSink   = NULL;

/* _axl_log_set_console_quiet_raised: console lines logged above
   TPL_APPLICATION are not written (a running service's loop and callbacks);
   lines at TPL_APPLICATION -- a foreground command calling into the image --
   still are. Handlers see every record either way. */
static bool           mConsoleQuietRaised = false;

/* Calls into this image's console wrappers (axl-console-tap, -device) that
   have not returned: _axl_log_console_call_enter/_leave. A console line
   logged while one is live is HELD -- writing it would re-enter the wrapper
   in the middle of the write it is serving -- and written at the next point
   outside every console call (_axl_log_console_flush_held). Volatile, not
   atomic: a call that preempts another balances its own enter and leave
   before the one it interrupted resumes. */
static volatile uint32_t mConsoleCallDepth = 0;
static bool              mConsoleFlushing  = false;

/* The held lines: records of [level][length, 2 bytes LE][the line's bytes],
   appended at TPL_NOTIFY (a tick can log while a foreground write holds
   lines). A line that does not fit is counted, and the flush says how many. */
#define CONSOLE_HOLD_SIZE  (2 * CONSOLE_LINE_SIZE)
static uint8_t        mHeld[CONSOLE_HOLD_SIZE];
static size_t         mHeldLen     = 0;
static uint32_t       mHeldDropped = 0;
static uint8_t        mFlushBuf[CONSOLE_HOLD_SIZE];   ///< the flush's snapshot

// ---------------------------------------------------------------------------
// Level Prefixes
// ---------------------------------------------------------------------------

static const char *mLevelPrefix[] = {
    "[ERROR] ",
    "[WARN]  ",
    "[INFO]  ",
    "[DEBUG] ",
    "[TRACE] "
};

static size_t mLevelColor[] = {
    EFI_TEXT_ATTR(EFI_LIGHTRED,  EFI_BLACK),   // ERROR
    EFI_TEXT_ATTR(EFI_YELLOW,    EFI_BLACK),   // WARNING
    EFI_TEXT_ATTR(EFI_LIGHTGRAY, EFI_BLACK),   // INFO
    EFI_TEXT_ATTR(EFI_DARKGRAY,  EFI_BLACK),   // DEBUG
    EFI_TEXT_ATTR(EFI_DARKGRAY,  EFI_BLACK)    // TRACE
};

// ---------------------------------------------------------------------------
// Internal Helpers
// ---------------------------------------------------------------------------

static int
get_effective_level(const char *domain)
{
    if (domain != NULL) {
        for (size_t i = 0; i < mDomainCount; i++) {
            if (axl_strcmp(domain, mDomains[i]) == 0) {
                return mDomainLevels[i];
            }
        }
    }
    return mGlobalLevel;
}

/* "HH:MM:SS[.uuuuuu] " into @a buf (24 bytes); its length, 0 with no stamp. */
static size_t
format_console_timestamp(const AxlRealtime *stamp, char *buf)
{
    if (stamp == NULL) {
        return 0;
    }
    const AxlRealtime time = *stamp;

    size_t pos = 0;
    buf[pos++] = '0' + (time.hour / 10);
    buf[pos++] = '0' + (time.hour % 10);
    buf[pos++] = ':';
    buf[pos++] = '0' + (time.minute / 10);
    buf[pos++] = '0' + (time.minute % 10);
    buf[pos++] = ':';
    buf[pos++] = '0' + (time.second / 10);
    buf[pos++] = '0' + (time.second % 10);
    /* Sub-second precision. EFI_TIME.Nanosecond is allowed by spec but
       most firmware (OVMF, vendor BMC firmware) leaves it 0. Prefer the
       backend's monotonic counter for a real microsecond-resolution
       fractional field. Falls back to Nanosecond if monotonic isn't
       available, then to no-fraction at all.

       Caveat: the wallclock seconds (HH:MM:SS) are RTC-derived and
       tick at integer-second boundaries; the fractional comes from
       a separate counter with an unrelated epoch. Within a single
       wallclock second the fractional can appear to go backwards
       — e.g. `12:34:05.998500` followed by `12:34:05.012300` is
       possible if the RTC tick to second 06 hasn't fired yet but
       the monotonic-us counter has wrapped past 1_000_000. Acceptable
       for human-eyeball debugging (you see *some* fractional change
       between adjacent lines, which is what was missing before).
       For machine ordering use AxlLogEntry.timestamp from the ring
       handler, which uses raw monotonic-us and is strictly
       monotonic. */
    /* Already normalized by the dispatcher (see log_dispatch) -- render it.
       Taking our own monotonic reading here is what made the console and the
       file sink print different fractions for one record. */
    unsigned usec = time.nanosecond / 1000;
    if (usec > 0) {
        buf[pos++] = '.';
        buf[pos++] = '0' + ((usec / 100000) % 10);
        buf[pos++] = '0' + ((usec / 10000) % 10);
        buf[pos++] = '0' + ((usec / 1000) % 10);
        buf[pos++] = '0' + ((usec / 100) % 10);
        buf[pos++] = '0' + ((usec / 10) % 10);
        buf[pos++] = '0' + (usec % 10);
    }
    buf[pos++] = ' ';
    return pos;
}

// ---------------------------------------------------------------------------
// Core Log Dispatch
// ---------------------------------------------------------------------------

/* Append @a len bytes of @a src to the console line, as far as they fit
   (the CRLF and NUL are reserved by the caller's limit). */
static void
cline_put(char *buf, size_t *pos, size_t limit, const char *src, size_t len)
{
    if (*pos + len > limit) {
        len = limit - *pos;
    }
    axl_memcpy(buf + *pos, src, len);
    *pos += len;
}

/* The console's line for one record, NUL-terminated, CRLF-ended:

       HH:MM:SS.uuuuuu [INFO]  domain:func:line: message

   the time when @a stamp is given, the location only for DEBUG and TRACE.
   The domain is cut to DOMAIN_LEN - 1 bytes and the function name to 80;
   the message is cut, never dropped, so the line always ends. Returns its
   length, excluding the NUL. */
static size_t
format_console_line(char *buf, int level, const char *domain, const char *func,
                    int line, const char *msg, const AxlRealtime *stamp)
{
    const size_t limit = CONSOLE_LINE_SIZE - 3;   /* room for CRLF + NUL */
    size_t       pos   = format_console_timestamp(stamp, buf);

    if (level >= 0 && level <= AXL_LOG_TRACE) {
        cline_put(buf, &pos, limit, mLevelPrefix[level], axl_strlen(mLevelPrefix[level]));
    }
    bool located = func != NULL && line > 0 && level >= AXL_LOG_DEBUG;
    if (domain != NULL) {
        size_t dlen = axl_strlen(domain);
        cline_put(buf, &pos, limit, domain, dlen < DOMAIN_LEN ? dlen : DOMAIN_LEN - 1);
        if (located) {
            cline_put(buf, &pos, limit, ":", 1);
        }
    }
    if (located) {
        char   num[12];
        size_t flen = axl_strlen(func);
        cline_put(buf, &pos, limit, func, flen > 80 ? 80 : flen);
        cline_put(buf, &pos, limit, ":", 1);
        cline_put(buf, &pos, limit, num, (size_t)axl_snprintf(num, sizeof num, "%d", line));
    }
    if (domain != NULL || located) {
        cline_put(buf, &pos, limit, ": ", 2);
    }
    cline_put(buf, &pos, limit, msg, axl_strlen(msg));
    buf[pos++] = '\r';
    buf[pos++] = '\n';
    buf[pos]   = '\0';
    return pos;
}

void
_axl_log_set_console_sink(AxlLogConsoleSink sink)
{
    mConsoleSink = sink;
}

bool
_axl_log_console_redirected(void)
{
    return mConsoleSink != NULL;
}

void
_axl_log_set_console_quiet_raised(bool on)
{
    mConsoleQuietRaised = on;
}

/* Write one finished console line to standard error, in its level's colour. */
static void
console_write_line(int level, const char *cline)
{
    unsigned short wide[CONSOLE_LINE_SIZE];
    axl_utf8_to_ucs2_buf(cline, wide, CONSOLE_LINE_SIZE);
    if (mConsoleColor && level >= 0 && level <= AXL_LOG_TRACE) {
        axl_backend_console_write_err_attr(wide, mLevelColor[level]);
    } else {
        axl_backend_console_write_err(wide);
    }
}

/* Keep a console line for the end of the console call in progress. */
static void
console_hold_line(int level, const char *cline, size_t clen)
{
    uintptr_t tok = axl_backend_enter_critical();
    if (mHeldLen + 3 + clen <= sizeof(mHeld)) {
        mHeld[mHeldLen++] = (uint8_t)level;
        mHeld[mHeldLen++] = (uint8_t)(clen & 0xFF);
        mHeld[mHeldLen++] = (uint8_t)(clen >> 8);
        axl_memcpy(&mHeld[mHeldLen], cline, clen);
        mHeldLen += clen;
    } else {
        mHeldDropped++;
    }
    axl_backend_leave_critical(tok);
}

/* Write the lines held so far. Lines logged while these are written (an op
   that logs on every write) are held again for the next flush, so one flush
   is bounded by what it found. */
static void
console_flush_held(void)
{
    uintptr_t tok     = axl_backend_enter_critical();
    size_t    n       = mHeldLen;
    uint32_t  dropped = mHeldDropped;
    axl_memcpy(mFlushBuf, mHeld, n);
    mHeldLen     = 0;
    mHeldDropped = 0;
    axl_backend_leave_critical(tok);

    char line[CONSOLE_LINE_SIZE];
    for (size_t pos = 0; pos + 3 <= n; ) {
        int    level = (int)mFlushBuf[pos];
        size_t len   = (size_t)mFlushBuf[pos + 1] | ((size_t)mFlushBuf[pos + 2] << 8);
        pos += 3;
        axl_memcpy(line, &mFlushBuf[pos], len);
        line[len] = '\0';
        pos += len;
        console_write_line(level, line);
    }
    if (dropped > 0) {
        char msg[96];
        axl_snprintf(msg, sizeof(msg),
                     "%u console line(s) logged during a console write were not shown",
                     (unsigned)dropped);
        format_console_line(line, AXL_LOG_WARNING, NULL, NULL, 0, msg, NULL);
        console_write_line(AXL_LOG_WARNING, line);
    }
}

void
_axl_log_console_call_enter(void)
{
    mConsoleCallDepth++;
}

void
_axl_log_console_flush_held(void)
{
    if (mConsoleCallDepth == 0 && !mConsoleFlushing
        && (mHeldLen > 0 || mHeldDropped > 0)) {
        mConsoleFlushing = true;
        console_flush_held();
        mConsoleFlushing = false;
    }
}

void
_axl_log_console_call_leave(bool flush)
{
    if (mConsoleCallDepth > 0) {
        mConsoleCallDepth--;
    }
    if (flush) {
        _axl_log_console_flush_held();
    }
}

static void
log_dispatch(int level, const char *domain, const char *func,
             int line, const char *msg_buf)
{
    /* Stamp the record ONCE, here, and hand the same value to the console and
     * to every sink. Each sink used to read the clock itself, which cost N
     * firmware GetTime calls per record for N sinks and -- worse -- let two
     * sinks land on opposite sides of a second boundary, so a serial
     * transcript and a file log disagreed about when one record happened.
     *
     * Only read it if something will render it: a service that suppresses the
     * console and attaches only the ring sink used to make ZERO firmware
     * GetTime calls per record, and an RTC read is CMOS I/O plus a UIP wait on
     * EDK2's PcRtc -- not free, and this runs on every record that clears the
     * level filter. */
    AxlRealtime        stamp;
    const AxlRealtime *stampp = NULL;
    if ((mConsoleEnabled && mConsoleTimestamp) || mHandlerCount > 0) {
        if (axl_time_realtime(&stamp) == AXL_OK) {
            /* Substitute the sub-second fraction HERE, once, rather than in
             * each renderer. Firmware leaves Nanosecond at 0 on every platform
             * we test on, so each sink's own fallback fired per record and
             * took its OWN monotonic reading -- three different fractions for
             * one record. Agreeing on the second while disagreeing on the
             * microseconds is the same corruption one digit further down.
             *
             * Trigger on the firmware reporting NOTHING, not on the value
             * rounding to zero: a genuine 0 < nanosecond < 1000 is a real
             * reading and beats an unrelated epoch's fraction. As ever, the
             * fraction is sub-second PRECISION, not an ordering key. */
            if (stamp.nanosecond == 0) {
                uint64_t mono = axl_backend_get_monotonic_us();
                if (mono > 0) {
                    stamp.nanosecond = (uint32_t)((mono % 1000000u) * 1000u);
                }
            }
            stampp = &stamp;
        }
    }

    // Console output: one line, built once, written once -- to standard
    // error, or to the redirect's port. A line logged inside a console call
    // interrupts a write in progress exactly as a raised-TPL one does: quiet
    // keeps both off the console, and otherwise it waits for the next flush
    // point (_axl_log_console_flush_held).
    bool in_call = mConsoleCallDepth > 0;
    if (mConsoleEnabled
        && !(mConsoleQuietRaised && (in_call || axl_backend_at_raised_tpl()))
        && (mConsoleSink != NULL
            || (axl_st() != NULL
                && (axl_st()->StdErr != NULL || axl_st()->ConOut != NULL)))) {
        char   cline[CONSOLE_LINE_SIZE];
        size_t clen = format_console_line(cline, level, domain, func, line,
                                          msg_buf, mConsoleTimestamp ? stampp : NULL);
        if (mConsoleSink != NULL) {
            mConsoleSink(cline, clen);    /* a serial port: no wrapper to re-enter */
        } else if (in_call) {
            console_hold_line(level, cline, clen);
        } else {
            _axl_log_console_flush_held();   /* older held lines go first */
            console_write_line(level, cline);
        }
    }

    // Dispatch to registered handlers
    for (size_t i = 0; i < mHandlerCount; i++) {
        if (mHandlers[i] == NULL) {
            continue;
        }
        if (mHandlerFiltered[i]) {
            if (level > mHandlerMaxLevel[i]) {
                continue;
            }
            if (mHandlerDomains[i] != NULL && domain != NULL &&
                axl_strcmp(domain, mHandlerDomains[i]) != 0) {
                continue;
            }
            if (mHandlerDomains[i] != NULL && domain == NULL) {
                continue;
            }
        }
        mHandlers[i](level, domain, msg_buf, stampp, mHandlerData[i]);
    }

    // Fatal level check
    if (mFatalLevel != -1 && level <= mFatalLevel) {
        mFatalTriggered = true;
        if (mFatalImageHandle != NULL && axl_bs() != NULL) {
            axl_bs()->Exit(mFatalImageHandle, EFI_ABORTED, 0, NULL);
        }
    }
}

// Forward decl — implementation is below the public-API section.
static void ensure_env_init_once(void);

// ---------------------------------------------------------------------------
// Public API
// ---------------------------------------------------------------------------

/* The engine behind axl_log_full / axl_log, which live in axl-log-emit.c and
 * reach this function through a WEAK reference. Defining it here is what makes
 * this whole object — and the printf engine, the console renderer and the
 * handler table with it — opt-in at link time. See axl-log-dispatch.h.
 *
 * The va_list arrives already started; the emitter owns va_start/va_end. That
 * also disposes of the clang-tidy valist false positive the old
 * shape had to be written around: there is no declared-but-unstarted va_list
 * here for the analyzer to trace get_effective_level's axl_strcmp call from. */
void
_axl_log_vdispatch(int level, const char *domain, const char *func,
                   int line, const char *fmt, va_list args)
{
    /* Apply AXL_LOG_LEVEL on first emission (idempotent). */
    ensure_env_init_once();

    /* Level filter before the buffer: a suppressed record costs a compare. */
    if (level > get_effective_level(domain)) {
        return;
    }

    char   msg_buf[MSG_BUF_SIZE];
    BufCtx bc = { msg_buf, 0, sizeof (msg_buf) };

    axl_vformat(buf_write, &bc, fmt, args);

    log_dispatch(level, domain, func, line, msg_buf);
}

void
axl_log_set_level(int level)
{
    /* Apply env-baseline first so programmatic calls take precedence
     * over AXL_LOG_LEVEL — RUST_LOG semantics (env is baseline,
     * code wins). Idempotent / no-op if env is unset. */
    ensure_env_init_once();
    mGlobalLevel = level;
}

void
axl_log_set_domain_level(const char *domain, int level)
{
    ensure_env_init_once();
    if (domain == NULL) {
        return;
    }

    // Check if domain already has an override
    for (size_t i = 0; i < mDomainCount; i++) {
        if (axl_strcmp(domain, mDomains[i]) == 0) {
            if (level == -1) {
                // Clear: shift remaining entries down
                if (i < mDomainCount - 1) {
                    axl_memmove(&mDomains[i], &mDomains[i + 1],
                             (mDomainCount - i - 1) * DOMAIN_LEN);
                    axl_memmove(&mDomainLevels[i], &mDomainLevels[i + 1],
                             (mDomainCount - i - 1) * sizeof (int));
                }
                mDomainCount--;
            } else {
                mDomainLevels[i] = level;
            }
            return;
        }
    }

    // New domain override
    if (level == -1 || mDomainCount >= MAX_DOMAINS) {
        return;
    }

    axl_strlcpy(mDomains[mDomainCount], domain, DOMAIN_LEN);
    mDomainLevels[mDomainCount] = level;
    mDomainCount++;
}

// ---------------------------------------------------------------------------
// AXL_LOG_LEVEL — env-var-driven configuration
// ---------------------------------------------------------------------------

/* Case-insensitive keyword equality on a length-bounded slice
 * against a NUL-terminated reference. Avoids a heap copy. */
static bool
ci_equal(const char *s, size_t len, const char *kw)
{
    if (axl_strlen(kw) != len) {
        return false;
    }
    for (size_t i = 0; i < len; i++) {
        char a = s[i];
        char b = kw[i];
        if (a >= 'A' && a <= 'Z') a = (char)(a + ('a' - 'A'));
        if (b >= 'A' && b <= 'Z') b = (char)(b + ('a' - 'A'));
        if (a != b) {
            return false;
        }
    }
    return true;
}

static int
parse_level_keyword(const char *s, size_t len)
{
    /* Case-insensitive — `DEBUG`, `Debug`, and `debug` all parse the
     * same. Matches RUST_LOG / G_MESSAGES_DEBUG ergonomics. */
    struct { const char *kw; int level; } map[] = {
        { "off",     LEVEL_OFF       },
        { "none",    LEVEL_OFF       },
        { "silent",  LEVEL_OFF       },
        { "error",   AXL_LOG_ERROR   },
        { "err",     AXL_LOG_ERROR   },
        { "warning", AXL_LOG_WARNING },
        { "warn",    AXL_LOG_WARNING },
        { "info",    AXL_LOG_INFO    },
        { "debug",   AXL_LOG_DEBUG   },
        { "trace",   AXL_LOG_TRACE   },
        { NULL, 0 }
    };
    for (size_t i = 0; map[i].kw != NULL; i++) {
        if (ci_equal(s, len, map[i].kw)) {
            return map[i].level;
        }
    }
    return LEVEL_PARSE_UNKNOWN;
}

/**
 * Parse one "domain:level" entry; @a end is past-the-end of the
 * entry (just before a comma, or the trailing NUL). Bare "level"
 * (no colon) sets the global default.
 */
static void
apply_one_entry(const char *p, const char *end)
{
    /* Skip leading whitespace */
    while (p < end && (*p == ' ' || *p == '\t')) {
        p++;
    }
    /* Trim trailing whitespace */
    while (end > p && (end[-1] == ' ' || end[-1] == '\t')) {
        end--;
    }
    if (p == end) {
        return;
    }

    /* Aliases: bare "all" / "off" / "none" / "silent" set the global
     * default before any colon-parsing. */
    size_t total_len = (size_t)(end - p);
    if (total_len == 3 && axl_strncmp(p, "all", 3) == 0) {
        axl_log_set_level(AXL_LOG_DEBUG);
        return;
    }

    /* Look for ':' separator */
    const char *colon = NULL;
    for (const char *q = p; q < end; q++) {
        if (*q == ':') { colon = q; break; }
    }

    const char *level_str;
    size_t      level_len;
    const char *domain_str = NULL;
    size_t      domain_len = 0;

    if (colon == NULL) {
        /* Bare level → global default */
        level_str = p;
        level_len = total_len;
    } else {
        domain_str = p;
        domain_len = (size_t)(colon - p);
        level_str  = colon + 1;
        level_len  = (size_t)(end - level_str);
        /* Trim spaces around the level part */
        while (level_len > 0 && (*level_str == ' ' || *level_str == '\t')) {
            level_str++; level_len--;
        }
        while (level_len > 0 &&
               (level_str[level_len - 1] == ' ' ||
                level_str[level_len - 1] == '\t'))
        {
            level_len--;
        }
    }

    int level = parse_level_keyword(level_str, level_len);
    if (level == LEVEL_PARSE_UNKNOWN) {
        return;     /* Unknown — silently ignore (no log churn at init). */
    }
    /* `level` is now either a valid AXL_LOG_* level (0..4) or
     * LEVEL_OFF (-10). Both are safe to pass to axl_log_set_level
     * (anything < AXL_LOG_ERROR filters even axl_error since the
     * filter check is `msg_level > stored_level`). */

    if (domain_str == NULL) {
        /* Global default. */
        axl_log_set_level(level);
        return;
    }

    if (domain_len == 1 && *domain_str == '*') {
        /* Wildcard: same as bare level. */
        axl_log_set_level(level);
        return;
    }

    /* Per-domain. axl_log_set_domain_level needs a NUL-terminated
     * string; copy onto a stack buffer bounded by DOMAIN_LEN. */
    char domain_buf[DOMAIN_LEN];
    if (domain_len >= DOMAIN_LEN) {
        domain_len = DOMAIN_LEN - 1;
    }
    for (size_t i = 0; i < domain_len; i++) {
        domain_buf[i] = domain_str[i];
    }
    domain_buf[domain_len] = '\0';
    axl_log_set_domain_level(domain_buf, level);
}

void
axl_log_init_from_env(void)
{
    /* Read the raw shell value rather than axl_getenv, which returns an
     * OWNED heap copy this module has no way to release: AxlLog must not
     * call axl_free (axl-mem.c logs through us, and closing that loop is
     * the circular dependency the whole module layout exists to avoid).
     * Not freeing it is not an option either — it leaked once per image
     * for as long as AXL_LOG_LEVEL was set, which the teardown leak
     * report duly showed. The backend hands back a BORROWED pointer into
     * the shell's own storage, and axl_ucs2_to_utf8_buf decodes it into
     * this frame, so the whole path allocates nothing. */
    char buf[256];
    const unsigned short *wide =
        axl_backend_shell_getenv((const unsigned short *)L"AXL_LOG_LEVEL");
    if (wide == NULL) {
        return;
    }

    /* Refuse a value too long for the frame instead of taking the prefix.
     * axl_ucs2_to_utf8_buf truncates at a CODEPOINT boundary, which for a
     * comma-separated list lands mid-ENTRY: "...,mem:off" clipped to
     * "...,mem:of" parses as an unknown keyword, which this function
     * deliberately ignores in silence — so a half-applied configuration
     * would look exactly like a fully-applied one. Ignoring the whole
     * value is at least ONE coherent behavior, and it is documented.
     * 255 bytes is far past what the parser can act on anyway: the table
     * holds 8 domains of at most 15 characters. */
    size_t need = 1;
    for (const unsigned short *p = wide; *p != 0; p++) {
        need += (*p < 0x80) ? 1 : (*p < 0x800) ? 2 : 3;
    }
    if (need > sizeof(buf)) {
        return;
    }

    axl_ucs2_to_utf8_buf(wide, buf, sizeof(buf));
    const char *v = buf;
    if (*v == '\0') {
        return;
    }
    /* Walk comma-separated entries. */
    const char *p = v;
    while (*p != '\0') {
        const char *q = p;
        while (*q != '\0' && *q != ',') {
            q++;
        }
        apply_one_entry(p, q);
        p = (*q == ',') ? q + 1 : q;
    }
}

/* One-shot guard used by the dispatcher to apply env-var config on
 * first log emission. Init order is irrelevant — any caller paying
 * attention to log levels passes through axl_log_full / axl_log,
 * which both call get_effective_level which sees the configured
 * state on second-and-later calls. (mEnvInitDone is declared with
 * the rest of the file-scope state near the top.) */
static void
ensure_env_init_once(void)
{
    if (mEnvInitDone) {
        return;
    }
    mEnvInitDone = true;
    axl_log_init_from_env();
}

int
axl_log_add_handler(AxlLogHandler handler, void *data)
{
    if (handler == NULL || mHandlerCount >= MAX_HANDLERS) {
        return AXL_ERR;
    }

    mHandlers[mHandlerCount]      = handler;
    mHandlerData[mHandlerCount]   = data;
    mHandlerDomains[mHandlerCount] = NULL;
    mHandlerMaxLevel[mHandlerCount] = AXL_LOG_TRACE;
    mHandlerFiltered[mHandlerCount] = false;
    mHandlerCount++;
    return AXL_OK;
}

int
axl_log_add_domain_handler(const char *domain, int max_level,
                           AxlLogHandler handler, void *data)
{
    if (handler == NULL || mHandlerCount >= MAX_HANDLERS) {
        return AXL_ERR;
    }

    mHandlers[mHandlerCount]      = handler;
    mHandlerData[mHandlerCount]   = data;
    mHandlerDomains[mHandlerCount] = domain;
    mHandlerMaxLevel[mHandlerCount] = max_level;
    mHandlerFiltered[mHandlerCount] = true;
    mHandlerCount++;
    return AXL_OK;
}

/* Remove the first entry whose function is @handler and, when @match_data,
   whose data is @data. */
static void
handler_remove(AxlLogHandler handler, bool match_data, void *data)
{
    for (size_t i = 0; i < mHandlerCount; i++) {
        if (mHandlers[i] != handler || (match_data && mHandlerData[i] != data)) {
            continue;
        }
        if (i < mHandlerCount - 1) {
            size_t remaining = mHandlerCount - i - 1;
            axl_memmove(&mHandlers[i], &mHandlers[i + 1],
                     remaining * sizeof (AxlLogHandler));
            axl_memmove(&mHandlerData[i], &mHandlerData[i + 1],
                     remaining * sizeof (void *));
            axl_memmove(&mHandlerDomains[i], &mHandlerDomains[i + 1],
                     remaining * sizeof (const char *));
            axl_memmove(&mHandlerMaxLevel[i], &mHandlerMaxLevel[i + 1],
                     remaining * sizeof (int));
            axl_memmove(&mHandlerFiltered[i], &mHandlerFiltered[i + 1],
                     remaining * sizeof (bool));
        }
        mHandlerCount--;
        return;
    }
}

void
axl_log_remove_handler(AxlLogHandler handler)
{
    handler_remove(handler, false, NULL);
}

void
_axl_log_remove_handler_data(AxlLogHandler handler, void *data)
{
    handler_remove(handler, true, data);
}

void
axl_log_set_console_enabled(bool enable)
{
    mConsoleEnabled = enable;
}

bool
axl_log_get_console_enabled(void)
{
    return mConsoleEnabled;
}

void
axl_log_suppress_console(void)
{
    axl_log_set_console_enabled(false);
}

void
axl_log_set_console_timestamp(bool enable)
{
    mConsoleTimestamp = enable;
}

void
axl_log_set_console_color(bool enable)
{
    mConsoleColor = enable;
}

void
axl_log_set_fatal_level(int level)
{
    mFatalLevel = level;
}

void
axl_log_set_fatal_image_handle(void *image_handle)
{
    mFatalImageHandle = (EFI_HANDLE)image_handle;
}
