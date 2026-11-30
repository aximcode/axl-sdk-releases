/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-service-log.c
    A running service's own log -- see axl_service_log_text() in
    <axl/axl-service.h>.

    The driver keeps whole transcript lines in a static text buffer and
    publishes it as DATA on its `<name>/log` state tag; a reader in any image
    copies one snapshot at TPL_NOTIFY. Lifted from sshd's kept log (its
    kept_handler + sshd_bind_log_append + SshdLogIface), which this replaces.
    A text buffer rather than an AxlLogRing: a reader copies one block, never
    walks entries through code in another image, so nothing is called across
    images and nothing shifts between two reads.
**/

#include "../backend/axl-backend.h"
#include "../log/axl-log-line.h"        /* axl_log_format_line, _axl_log_console_redirected */
#include "axl-service-internal.h"
#include <axl/axl-log.h>
#include <axl/axl-mem.h>
#include <axl/axl-runtime.h>
#include <axl/axl-service.h>
#include <axl/axl-str.h>
#include <axl/axl-stream.h>   /* axl_printf */
#include <axl/axl-driver.h>   /* axl_protocol_install */

#include <stddef.h>

AXL_LOG_DOMAIN("service");

// ---------------------------------------------------------------------------
// The driver's side
// ---------------------------------------------------------------------------

static char             m_text[AXL_SERVICE_LOG_KEEP_BYTES];
static size_t           m_len;
static uint64_t         m_gen;
static AxlServiceLogTag m_tag;
static AxlGuid          m_tag_guid;
static AxlHandle        m_tag_handle;   /* the handle the tag is on, or NULL */
static bool             m_handler_on;
static bool             m_quiet;        /* _axl_service_log_quiet made the console quiet */
static uint64_t         m_quiet_gen = AXL_SERVICE_LOG_LOUD;  /* m_gen when it first did */

size_t
_axl_service_log_append(char *buf, size_t cap, size_t len, const char *line, size_t n)
{
    if (n > cap) {
        return len;
    }
    if (len > cap) {
        len = cap;   /* defence: never trust a length past the buffer */
    }
    if (len + n > cap) {
        /* Drop up to the first line start at or past both the half and
           what the new line needs; none such drops everything. */
        size_t need = len + n - cap;
        size_t from = need > cap / 2 ? need : cap / 2;
        size_t cut  = len;
        for (size_t i = from; i < len; i++) {
            if (buf[i - 1] == '\n') {
                cut = i;
                break;
            }
        }
        axl_memmove(buf, buf + cut, len - cut);
        len -= cut;
    }
    axl_memcpy(buf + len, line, n);
    /* One append is one line (the caller counts appends): a message's own
       line breaks become spaces, so they cannot split it in the text. */
    for (size_t i = len; i + 1 < len + n; i++) {
        if (buf[i] == '\n' || buf[i] == '\r') {
            buf[i] = ' ';
        }
    }
    return len + n;
}

/* The log handler: format the record as a transcript line and keep it.
   Records come from any TPL up to TPL_NOTIFY (the Shell's, the loop's, a
   notify function's), so the append is made at TPL_NOTIFY -- or higher, if
   the record was: axl_tpl_raise never lowers. Allocates nothing. */
static void
service_log_handler(int level, const char *domain, const char *message,
                    const AxlRealtime *stamp, void *data)
{
    char   line[AXL_SERVICE_LOG_LINE_SIZE];
    size_t n = axl_log_format_line(line, sizeof(line), level, domain, message,
                                   stamp, "\n");

    (void)data;
    if (n == 0) {
        return;
    }
    unsigned tpl = axl_tpl_raise(AXL_TPL_NOTIFY);
    m_len = _axl_service_log_append(m_text, sizeof(m_text), m_len, line, n);
    if (n <= sizeof(m_text)) {
        m_gen++;   /* kept: a line longer than the buffer is not, nor counted */
    }
    axl_tpl_restore(tpl);
}

bool
_axl_service_log_start(const AxlService *svc, AxlHandle handle)
{
    if (svc == NULL || svc->log_to_console || m_handler_on) {
        return false;
    }
    if (axl_log_add_handler(service_log_handler, NULL) != AXL_OK) {
        /* log-level: the service starts as before, its console on; this is
           the one report that its log could not be kept. */
        axl_warning("service '%s': its log could not be started (the log "
                    "handler table is full); it logs to the console",
                    svc->name);
        return false;
    }
    m_handler_on = true;
    m_tag.size   = (uint32_t)sizeof(m_tag);
    m_tag.cap    = (uint32_t)sizeof(m_text);
    m_tag.text   = m_text;
    m_tag.len    = &m_len;
    m_tag.gen       = &m_gen;
    m_tag.quiet_gen = &m_quiet_gen;
    m_tag.epoch     = axl_backend_get_monotonic_us();
    AxlHandle h = handle;
    if (_axl_service_tag_guid(svc, AXL_SERVICE_TAG_LOG, &m_tag_guid) != AXL_OK
        || axl_protocol_install(&m_tag_guid, &m_tag, &h) != AXL_OK) {
        /* A log nothing can read must not take the console's lines: undo,
           and the service logs to the console as before. */
        axl_log_remove_handler(service_log_handler);
        m_handler_on = false;
        /* log-level: the driver entry carries on either way, so this is the
           one report of why `status` shows no log */
        axl_warning("service '%s': could not publish its log; it logs to "
                    "the console", svc->name);
        return false;
    }
    m_tag_handle = h;
    return true;
}

void
_axl_service_log_quiet(void)
{
    if (!m_handler_on || m_quiet) {
        return;
    }
    /* A console redirected to a serial port is not the screen: the
       operator's log port keeps receiving. Off already: nothing to do. */
    if (_axl_log_console_redirected() || !axl_log_get_console_enabled()) {
        return;
    }
    /* The mark and the switch in one raise, the mark first: a raised-TPL
       record cannot land between them, kept off the console yet counted
       before the mark a follower starts from. */
    unsigned tpl = axl_tpl_raise(AXL_TPL_NOTIFY);   /* m_gen's writer's TPL */
    if (m_quiet_gen == AXL_SERVICE_LOG_LOUD) {
        m_quiet_gen = m_gen;
    }
    _axl_log_set_console_quiet_raised(true);
    axl_tpl_restore(tpl);
    m_quiet = true;
}

void
_axl_service_log_loud(void)
{
    if (m_quiet) {
        _axl_log_set_console_quiet_raised(false);
        m_quiet = false;
    }
}

void
_axl_service_log_stop(void)
{
    _axl_service_log_loud();
    if (m_tag_handle != NULL) {
        axl_protocol_uninstall(m_tag_handle, &m_tag_guid, &m_tag);
        m_tag_handle = NULL;
    }
    if (m_handler_on) {
        axl_log_remove_handler(service_log_handler);
        m_handler_on = false;
    }
}

// ---------------------------------------------------------------------------
// The reader's side
// ---------------------------------------------------------------------------

char *
axl_service_log_text(const AxlService *svc, size_t *len, uint64_t *gen)
{
    return _axl_service_log_snapshot(svc, len, gen, NULL, NULL);
}

char *
_axl_service_log_snapshot(const AxlService *svc, size_t *len, uint64_t *gen,
                          uint64_t *quiet_gen, uint64_t *epoch)
{
    if (len != NULL) {
        *len = 0;
    }
    if (gen != NULL) {
        *gen = 0;
    }
    if (quiet_gen != NULL) {
        *quiet_gen = AXL_SERVICE_LOG_LOUD;
    }
    if (epoch != NULL) {
        *epoch = 0;
    }
    AxlGuid g;
    if (svc == NULL || svc->name == NULL
        || _axl_service_tag_guid(svc, AXL_SERVICE_TAG_LOG, &g) != AXL_OK) {
        return NULL;
    }
    /* Our own room, allocated before the raise: the driver's cap is its
       build's, which may differ. */
    char *buf = axl_malloc(AXL_SERVICE_LOG_KEEP_BYTES + 1);
    if (buf == NULL) {
        return NULL;
    }
    size_t   n       = 0;
    size_t   cut     = 0;
    bool     on_line = true;   /* the copy starts on a whole line */
    uint64_t lines   = 0;
    uint64_t qgen    = AXL_SERVICE_LOG_LOUD;
    uint64_t load    = 0;
    bool     found   = false;
    /* Locate under the raise, so the image cannot unload between finding
       the tag and reading it. */
    unsigned tpl = axl_tpl_raise(AXL_TPL_NOTIFY);
    void    *iface = NULL;
    if (axl_protocol_find_guid(&g, &iface) == AXL_OK && iface != NULL) {
        const AxlServiceLogTag *tag = (const AxlServiceLogTag *)iface;
        /* The frozen layout's size rule: version 1 ends at `gen`. A larger
           size is a later layout, read as far as this reader knows it. */
        if (tag->size >= offsetof(AxlServiceLogTag, gen) + sizeof(tag->gen)
            && tag->text != NULL && tag->len != NULL
            && tag->gen != NULL && tag->cap != 0) {
            size_t have = *tag->len;
            if (have > tag->cap) {
                have = tag->cap;
            }
            n = have;
            if (n > AXL_SERVICE_LOG_KEEP_BYTES) {
                n = AXL_SERVICE_LOG_KEEP_BYTES;   /* the newest that fit */
            }
            cut = have - n;
            /* Cut from the front: the copy starts on a whole line only
               when the byte before it ends one. */
            on_line = cut == 0 || tag->text[cut - 1] == '\n';
            axl_memcpy(buf, tag->text + cut, n);
            lines = *tag->gen;
            /* Version 2's quiet_gen; a version 1 tag has none: follow from
               now, as it did. */
            if (tag->size >= offsetof(AxlServiceLogTag, epoch) + sizeof(tag->epoch)
                && tag->quiet_gen != NULL) {
                qgen = *tag->quiet_gen;
                load = tag->epoch;
            } else {
                qgen = lines;
                load = (uint64_t)(uintptr_t)tag;
            }
            found = true;
        }
    }
    axl_tpl_restore(tpl);
    if (!found) {
        axl_free(buf);
        return NULL;
    }
    /* Cut mid-line: drop the partial line, so the text starts on a whole
       one. */
    size_t start = 0;
    if (!on_line) {
        while (start < n && buf[start] != '\n') {
            start++;
        }
        start = start < n ? start + 1 : n;
        axl_memmove(buf, buf + start, n - start);
        n -= start;
    }
    buf[n] = '\0';
    if (len != NULL) {
        *len = n;
    }
    if (gen != NULL) {
        *gen = lines;
    }
    if (quiet_gen != NULL) {
        *quiet_gen = qgen;
    }
    if (epoch != NULL) {
        *epoch = load;
    }
    return buf;
}

/* Point @p f at the log the snapshot came from: follow from where that
   driver went quiet, or show nothing when it never did. */
static void
follow_adopt(AxlServiceFollow *f, uint64_t epoch, uint64_t quiet_gen)
{
    f->epoch = epoch;
    f->show = quiet_gen != AXL_SERVICE_LOG_LOUD;
    f->mark = f->show ? quiet_gen : 0;
}

void
_axl_service_log_follow_begin(AxlServiceFollow *f, const AxlService *svc)
{
    uint64_t load = 0;
    uint64_t qgen = AXL_SERVICE_LOG_LOUD;

    f->svc   = svc;
    f->epoch = 0;
    f->show  = false;
    f->mark  = 0;
    char *text = _axl_service_log_snapshot(svc, NULL, NULL, &qgen, &load);
    if (text != NULL) {
        follow_adopt(f, load, qgen);
    }
    axl_free(text);
}

void
_axl_service_log_follow(AxlServiceFollow *f)
{
    size_t      len  = 0;
    uint64_t    gen  = 0;
    uint64_t    qgen = AXL_SERVICE_LOG_LOUD;
    uint64_t    load = 0;
    char       *text = _axl_service_log_snapshot(f->svc, &len, &gen, &qgen, &load);

    if (text == NULL) {
        return;
    }
    if (load != f->epoch) {
        follow_adopt(f, load, qgen);   /* another load: a reload */
    }
    if (!f->show) {
        axl_free(text);   /* its lines reached the console already */
        return;
    }
    size_t lines = 0;
    for (size_t i = 0; i < len; i++) {
        lines += text[i] == '\n';
    }
    uint64_t fresh = gen >= f->mark ? gen - f->mark : (uint64_t)lines;
    f->mark = gen;
    /* Standard error, where a service's console lines always went. */
    if (fresh > lines) {
        axl_printerr("%s: %llu lines were dropped before they could be shown\n",
                     f->svc->name, (unsigned long long)(fresh - lines));
        fresh = lines;
    }
    /* The newest `fresh` lines start after the (lines - fresh)th newline. */
    size_t skip = lines - (size_t)fresh;
    size_t from = 0;
    while (skip > 0 && from < len) {
        if (text[from++] == '\n') {
            skip--;
        }
    }
    if (from < len) {
        axl_printerr("%.*s", (int)(len - from), text + from);
    }
    axl_free(text);
}

size_t
axl_service_log_print(const AxlService *svc, size_t lines)
{
    size_t len  = 0;
    char  *text = lines > 0 ? axl_service_log_text(svc, &len, NULL) : NULL;

    if (text == NULL) {
        return 0;
    }
    /* Walk back from the end to the start of the newest `lines` lines. */
    size_t from = len;
    size_t seen = 0;
    while (from > 0 && seen < lines) {
        size_t i = from - 1;           /* the newline ending this line */
        while (i > 0 && text[i - 1] != '\n') {
            i--;
        }
        from = i;
        seen++;
    }
    size_t printed = 0;
    for (size_t i = from; i < len; ) {
        size_t e = i;
        while (e < len && text[e] != '\n') {
            e++;
        }
        axl_printf("  %.*s\n", (int)(e - i), text + i);
        printed++;
        i = e + 1;
    }
    axl_free(text);
    return printed;
}
