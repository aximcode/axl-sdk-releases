/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/**
 * @file sshd-bind.c
 * @brief The pure half of the `sshd` tool's console binding; see sshd-bind.h.
 */

#include "sshd-bind.h"

#include <axl.h>

static size_t put_all(char *buf, size_t cap, int n);

SshdRelease
sshd_bind_release_of(int uninstall_rc)
{
    switch (uninstall_rc) {
    case AXL_BUSY:
        return SSHD_REL_RETRY;
    case AXL_OK:
        return SSHD_REL_RELEASED;
    default:
        return SSHD_REL_STUCK;
    }
}

SshdSetupFail
sshd_bind_setup_failed(SshdRelease r)
{
    return r == SSHD_REL_RELEASED ? SSHD_SETUP_FAIL : SSHD_SETUP_STAY;
}

const char *
sshd_bind_goodbye(SshdRelease r)
{
    switch (r) {
    case SSHD_REL_RELEASED:
        return "[sshd] the UEFI Shell exited; console released";
    case SSHD_REL_STUCK:
        return "[sshd] the UEFI Shell exited; the console could not be released";
    case SSHD_REL_RETRY:
    default:
        return NULL;
    }
}

const char *
sshd_bind_status(bool loaded, bool taken, bool stuck)
{
    if (!loaded) {
        return "stopped";
    }
    if (stuck) {
        return "stuck - " SSHD_STUCK_REASON;
    }
    return taken ? "running" : "stopped (the Shell it served exited)";
}

/* snprintf into buf, all or nothing: 0 (and buf untouched past [0]) when it
   does not fit. */
static size_t
put_all(char *buf, size_t cap, int n)
{
    if (n < 0 || (size_t)n >= cap) {
        if (cap > 0) {
            buf[0] = '\0';
        }
        return 0;
    }
    return (size_t)n;
}

size_t
sshd_banner_compose(char *out, size_t cap, const char *user, size_t user_len,
                    uint32_t cols, uint32_t rows)
{
    if (out == NULL || cap == 0) {
        return 0;
    }
    if (user == NULL) {
        user_len = 0;
    }
    bool   nl = user_len == 0 || user[user_len - 1] == '\n';
    size_t at = user_len + (nl ? 0u : 1u);

    if (at >= cap) {
        out[0] = '\0';
        return 0;
    }
    size_t n = put_all(out + at, cap - at, axl_snprintf(out + at, cap - at,
        "sshd: the console is %ux%u; a smaller terminal waits until it is enlarged\n",
        (unsigned)cols, (unsigned)rows));
    if (n == 0) {
        out[0] = '\0';
        return 0;
    }
    axl_memcpy(out, user, user_len);
    if (!nl) {
        out[user_len] = '\n';
    }
    return at + n;
}

bool
sshd_bind_can_log_in(bool pubkey, bool have_keys, bool pwauth, bool have_password)
{
    return (pubkey && have_keys) || (pwauth && have_password);
}


void
sshd_bind_addr_list(char *out, size_t cap, const char *const *ips, size_t n)
{
    size_t len  = 0;
    size_t more = 0;

    out[0] = '\0';
    for (size_t i = 0; i < n; i++) {
        char   tail[32];
        size_t sep     = len > 0 ? 2u : 0u;
        size_t need    = len + sep + axl_strlen(ips[i]);
        size_t reserve = 0;
        if (i + 1 < n) {
            reserve = (size_t)axl_snprintf(tail, sizeof(tail), ", +%zu more", n - i - 1);
        }
        if (need + reserve >= cap) {
            more = n - i;
            break;
        }
        if (sep > 0) {
            axl_strlcat(out, ", ", cap);
        }
        axl_strlcat(out, ips[i], cap);
        len = need;
    }
    if (more > 0) {
        char tail[32];
        axl_snprintf(tail, sizeof(tail), "%s+%zu more", len > 0 ? ", " : "", more);
        axl_strlcat(out, tail, cap);
    } else if (len == 0) {
        axl_strlcpy(out, "0.0.0.0", cap);
    }
}

int
sshd_bind_log_level(uint32_t level)
{
    static const int8_t axl[] = {
        [SSHD_LOG_QUIET]   = AXL_LOG_ERROR,
        [SSHD_LOG_FATAL]   = AXL_LOG_ERROR,
        [SSHD_LOG_ERROR]   = AXL_LOG_ERROR,
        [SSHD_LOG_INFO]    = AXL_LOG_INFO,
        [SSHD_LOG_VERBOSE] = AXL_LOG_DEBUG,
        [SSHD_LOG_DEBUG1]  = AXL_LOG_DEBUG,
        [SSHD_LOG_DEBUG2]  = AXL_LOG_TRACE,
        [SSHD_LOG_DEBUG3]  = AXL_LOG_TRACE,
    };

    if (level == SSHD_LOG_UNSET || level >= AXL_ARRAY_SIZE(axl)) {
        return -1;
    }
    return axl[level];
}

bool
sshd_bind_log_console(bool serving, bool moved, bool have_serial, bool before, bool now)
{
    if (!serving && !moved) {
        return now;
    }
    return before && (!serving || have_serial);
}

SshdBannerRead
sshd_bind_banner_text(const void *raw, size_t len, size_t max, char **out, size_t *out_len)
{
    char  *text = NULL;
    size_t n    = 0;
    int    rc   = axl_text_to_utf8(raw, len, &text, &n, NULL);

    *out = NULL;
    if (rc == AXL_NO_RESOURCES) {
        return SSHD_BANNER_NO_MEMORY;
    }
    if (rc != AXL_OK || !axl_utf8_validate(text, n, NULL)) {
        axl_free(text);
        return SSHD_BANNER_NOT_TEXT;
    }
    if (n > max) {
        axl_free(text);
        return SSHD_BANNER_TOO_LARGE;
    }
    *out     = text;
    *out_len = n;
    return SSHD_BANNER_OK;
}

// ---------------------------------------------------------------------------
// AxlLogPort
// ---------------------------------------------------------------------------

SshdLogPick
sshd_bind_log_port_pick(uint64_t want, const SshdPortUse *use, size_t n, size_t *index)
{
    if (want == SSHD_LOG_PORT_NONE) {
        return SSHD_LOG_OFF_NONE;
    }
    if (want == SSHD_LOG_PORT_CONSOLE) {
        for (size_t i = 0; i < n; i++) {
            if (use[i] == SSHD_PORT_CONSOLE) {
                *index = i;
                return SSHD_LOG_TO_PORT;
            }
        }
        return SSHD_LOG_NO_CONSOLE_PORT;
    }
    if (want != SSHD_LOG_PORT_AUTO) {
        if (want >= n) {
            return SSHD_LOG_NO_SUCH_PORT;
        }
        if (use[want] == SSHD_PORT_HELD) {
            return SSHD_LOG_HELD_PORT;
        }
        *index = (size_t)want;
        return SSHD_LOG_TO_PORT;
    }
    bool held = false;
    for (size_t i = 0; i < n; i++) {
        if (use[i] == SSHD_PORT_FREE) {
            *index = i;
            return SSHD_LOG_TO_PORT;
        }
        held = held || use[i] == SSHD_PORT_HELD;
    }
    return held ? SSHD_LOG_OFF_HELD : SSHD_LOG_OFF_CONSOLE;
}

bool
sshd_bind_newest_error(const char *text, size_t len, size_t newest, const char **line,
                       size_t *line_len)
{
    size_t end = len;

    /* Walk the lines newest first: [start, end) without its '\n'. */
    while (end > 0 && newest > 0) {
        size_t stop = end;
        if (text[stop - 1] == '\n') {
            stop--;
        }
        size_t start = stop;
        while (start > 0 && text[start - 1] != '\n') {
            start--;
        }
        /* The tag at the line's start, or after a leading time field. */
        size_t tag = start;
        if (tag < stop && text[tag] != '[') {
            while (tag < stop && text[tag] != ' ') {
                tag++;
            }
            tag++;
        }
        if (tag < stop && stop - tag >= 8 && axl_memcmp(text + tag, "[ERROR] ", 8) == 0) {
            *line     = text + tag;
            *line_len = stop - tag;
            return true;
        }
        end = start;
        newest--;
    }
    return false;
}

bool
sshd_bind_hostkey_next(const char **cursor, char *out, size_t cap)
{
    const char *p = *cursor;

    if (p == NULL || *p == '\0' || cap == 0) {
        return false;
    }
    size_t n = 0;
    while (p[n] != '\0' && p[n] != SSHD_HOSTKEY_SEP) {
        n++;
    }
    size_t keep = n < cap - 1 ? n : cap - 1;
    axl_memcpy(out, p, keep);
    out[keep] = '\0';
    *cursor = p[n] == SSHD_HOSTKEY_SEP ? p + n + 1 : p + n;
    return true;
}
