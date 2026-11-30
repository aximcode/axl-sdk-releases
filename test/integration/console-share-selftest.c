/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/*
 * console-share-selftest.c -- AxlConsoleShare against a real console take-over,
 * with in-process fake transports as its sessions.
 *
 * Runs as an app: the share's device co-paints (passthrough_local), so the
 * firmware console stays in the fan-out and the app's own output reaches both
 * the serial log and the share. Everything the sessions receive is recorded;
 * the verdicts are printed only after the share has given the console back,
 * so no verdict line is itself part of a session's stream.
 *
 * Scenarios (each prints one "CSF: sN ..." line; test-console-share-qemu.sh
 * pins every one exactly):
 *   s1  back-pressure: a session whose transport refuses (AXL_BUSY) is skipped
 *       -- no further write is even attempted -- and once writable is
 *       repainted, the repaint starting with a clear
 *   s2  a repaint cut into small pieces: every piece is whole UTF-8 and ends
 *       outside an escape sequence (a WebSocket TEXT frame each)
 *   s3  a flush longer than a session's write_max is not written; the
 *       session is repainted in pieces instead
 *   s4  a 4 KB paste fed through a session reaches ConIn whole and in order,
 *       although the key ring holds 63 keys
 *   s5  a view-only session that is too small gets the notice without the
 *       typing line, and its input is ignored
 *   s6  a console reshape repaints every session and reports the new size
 *       once (SKIP when the firmware enumerates one text mode)
 *   s7  a close hook that closes its session at once (synchronously, from
 *       inside the share's write path) is safe
 *   s8  a farewell is exactly the framed line, once; nothing follows it
 *   s9  a muted share refuses new sessions; release gives the console back
 *       and leaves the sessions for their farewell; free succeeds
 *
 * Emits "CSF: <N> passed, <M> failed" as the final line.
 */

#include <axl.h>

#include "../../src/util/axl-console-share-internal.h"   /* the oracle for s5 and s8 */

#define CSF_PREFIX       "\x1b[2J\x1b[m"   /* a repaint of the main screen starts so */
#define CSF_PASTE_BYTES  4096u
#define CSF_REPORT_MAX   8192u

typedef enum {
    SINK_OK,
    SINK_BUSY,
    SINK_FAIL
} SinkMode;

typedef struct {
    AxlConsoleShareSession *sess;
    SinkMode                mode;
    bool                    close_now;  ///< the close hook closes the session at once
    AxlString              *got;        ///< every accepted byte
    uint32_t                attempts;   ///< write calls
    uint32_t                accepted;   ///< write calls answered AXL_OK
    uint32_t                repaints;   ///< accepted writes that start a repaint
    uint32_t                closes;     ///< close hook calls
    size_t                  max_write;  ///< the longest accepted write
    uint32_t                utf8_bad;   ///< accepted writes that were not whole UTF-8
    uint32_t                seq_cut;    ///< accepted writes that ended inside an escape
    size_t                  last_at;    ///< where the last accepted write starts in got
} Sink;

static AxlConsoleShare *g_sh;
static uint32_t         g_resizes;
static uint32_t         g_resize_cols;
static uint32_t         g_resize_rows;
static char             g_report[CSF_REPORT_MAX];
static size_t           g_report_len;
static int              g_pass;
static int              g_fail;

/* ---- the report, printed after the console is given back ----------------- */

static void
report(const char *fmt, ...) __attribute__((format(printf, 1, 2)));

static void
report(const char *fmt, ...)
{
    va_list ap;

    va_start(ap, fmt);
    int n = axl_vsnprintf(g_report + g_report_len, sizeof(g_report) - g_report_len, fmt, ap);
    va_end(ap);
    if (n > 0 && g_report_len + (size_t)n < sizeof(g_report)) {
        g_report_len += (size_t)n;
    }
}

static void
check(bool cond, const char *label)
{
    if (cond) {
        g_pass++;
    } else {
        g_fail++;
        report("CSF: FAIL %s\n", label);
    }
}

/* ---- the oracles ---------------------------------------------------------- */

/* Is the whole of @p b well-formed UTF-8, ending on a character boundary? */
static bool
utf8_whole(const uint8_t *b, size_t len)
{
    size_t i = 0;

    while (i < len) {
        uint8_t c = b[i];
        size_t  n = c < 0x80 ? 1 : (c & 0xe0) == 0xc0 ? 2 : (c & 0xf0) == 0xe0 ? 3
                  : (c & 0xf8) == 0xf0 ? 4 : 0;
        if (n == 0 || i + n > len) {
            return false;
        }
        for (size_t k = 1; k < n; k++) {
            if ((b[i + k] & 0xc0) != 0x80) {
                return false;
            }
        }
        i += n;
    }
    return true;
}

/* Does @p b end outside an escape sequence? An independent reading of the
   rules (CSI to its final byte, strings to BEL or ST, nF, two-byte ESC). */
static bool
ends_in_ground(const uint8_t *b, size_t len)
{
    size_t i = 0;

    while (i < len) {
        if (b[i] != 0x1b) {
            i++;
            continue;
        }
        if (i + 1 >= len) {
            return false;
        }
        uint8_t t = b[i + 1];
        size_t  j = i + 2;
        if (t == '[') {
            while (j < len && (b[j] < 0x40 || b[j] > 0x7e)) {
                j++;
            }
            if (j >= len) {
                return false;
            }
            i = j + 1;
        } else if (t == ']' || t == 'P' || t == '_' || t == '^' || t == 'X') {
            bool done = false;
            while (j < len && !done) {
                if (b[j] == 0x07) {
                    done = true;
                    j++;
                } else if (b[j] == 0x1b && j + 1 < len && b[j + 1] == '\\') {
                    done = true;
                    j += 2;
                } else {
                    j++;
                }
            }
            if (!done) {
                return false;
            }
            i = j;
        } else if (t >= 0x20 && t <= 0x2f) {
            while (j < len && b[j] >= 0x20 && b[j] <= 0x2f) {
                j++;
            }
            if (j >= len) {
                return false;
            }
            i = j + 1;
        } else {
            i += 2;
        }
    }
    return true;
}

/* ---- the fake transport --------------------------------------------------- */

static int
sink_write(void *ctx, const char *bytes, size_t len)
{
    Sink *s = (Sink *)ctx;

    s->attempts++;
    if (s->mode == SINK_BUSY) {
        return AXL_BUSY;
    }
    if (s->mode == SINK_FAIL) {
        return AXL_ERR;
    }
    s->accepted++;
    s->last_at = axl_string_len(s->got);
    axl_string_append_len(s->got, bytes, len);
    if (len > s->max_write) {
        s->max_write = len;
    }
    if (!utf8_whole((const uint8_t *)bytes, len)) {
        s->utf8_bad++;
    }
    if (!ends_in_ground((const uint8_t *)bytes, len)) {
        s->seq_cut++;
    }
    if (len >= sizeof(CSF_PREFIX) - 1 && axl_memcmp(bytes, CSF_PREFIX, sizeof(CSF_PREFIX) - 1) == 0) {
        s->repaints++;
    }
    return AXL_OK;
}

static void
sink_close(void *ctx)
{
    Sink *s = (Sink *)ctx;

    s->closes++;
    if (s->close_now) {
        axl_console_share_session_close(s->sess);
        s->sess = NULL;
    }
}

static bool
sink_open(Sink *s, size_t write_max, size_t piece_max, uint32_t cols, uint32_t rows,
          bool view_only)
{
    s->got = axl_string_new(NULL);
    if (s->got == NULL) {
        return false;
    }
    AxlConsoleShareSessionConfig cfg = {
        .write     = sink_write,
        .close     = sink_close,
        .ctx       = s,
        .write_max = write_max,
        .piece_max = piece_max,
        .cols      = cols,
        .rows      = rows,
        .view_only = view_only,
    };
    return axl_console_share_session_open(g_sh, &cfg, &s->sess) == AXL_OK;
}

static bool
got_has(const Sink *s, const char *needle)
{
    return axl_strstr(axl_string_str(s->got), needle) != NULL;
}

static void
ticks(int n)
{
    for (int i = 0; i < n; i++) {
        axl_console_share_tick(g_sh);
    }
}

static void
on_resize(void *ctx, uint32_t cols, uint32_t rows)
{
    (void)ctx;
    g_resizes++;
    g_resize_cols = cols;
    g_resize_rows = rows;
}

/* ---- the scenarios -------------------------------------------------------- */

static Sink g_a, g_b, g_c, g_h, g_p, g_v, g_e, g_f;

static void
s1_back_pressure(void)
{
    bool opened = sink_open(&g_a, 0, 0, 0, 0, false) && sink_open(&g_b, 0, 0, 0, 0, false);
    check(opened, "s1: two sessions open");
    ticks(2);
    uint32_t a0 = g_a.repaints;
    uint32_t b0 = g_b.repaints;

    g_b.mode = SINK_BUSY;
    axl_printf("csf-line-1\n");
    ticks(1);
    uint32_t refused = g_b.attempts - g_b.accepted;
    uint32_t before  = g_b.attempts;
    axl_printf("csf-line-2\n");
    ticks(3);
    uint32_t blocked = g_b.attempts - before;
    size_t   resume  = axl_string_len(g_b.got);

    g_b.mode = SINK_OK;
    axl_console_share_session_writable(g_b.sess);
    ticks(3);
    const char *rest      = axl_string_str(g_b.got) + resume;
    bool        prefixed  = axl_strncmp(rest, CSF_PREFIX, sizeof(CSF_PREFIX) - 1) == 0;
    bool        has_line2 = axl_strstr(rest, "csf-line-2") != NULL;
    bool        a_live    = got_has(&g_a, "csf-line-1") && got_has(&g_a, "csf-line-2")
                            && g_a.repaints == a0;

    report("CSF: s1 first-repaints=%u/%u refused=%u blocked-attempts=%u "
           "recovered-by-repaint=%d has-line-2=%d a-live-no-repaint=%d\n",
           a0, b0, refused, blocked, prefixed ? 1 : 0, has_line2 ? 1 : 0, a_live ? 1 : 0);
    check(a0 == 1 && b0 == 1, "s1: each session's first output is one repaint");
    check(refused == 1 && blocked == 0, "s1: one refusal, then no attempt while blocked");
    check(prefixed && has_line2, "s1: recovered by a repaint carrying what it missed");
    check(a_live, "s1: the live session got both lines and no repaint");
}

static void
s2_utf8_pieces(void)
{
    /* 20 lines of 2- and 3-byte characters: well over a kilobyte on the
       screen, so 64-byte pieces fall mid-character unless they are cut
       with care. */
    for (int i = 0; i < 20; i++) {
        axl_printf("csf-utf8 %02d", i);
        for (int k = 0; k < 10; k++) {
            axl_printf(" \xc3\xa9\xe2\x82\xac\xd0\xb6");
        }
        axl_printf("\n");
    }
    check(sink_open(&g_c, 0, 64, 0, 0, false), "s2: session opens");
    ticks(4);
    size_t total = axl_string_len(g_c.got);
    report("CSF: s2 big=%d max-write-ok=%d utf8-bad=%u seq-cut=%u text=%d\n",
           total > 1024 ? 1 : 0, g_c.max_write <= 64 ? 1 : 0, g_c.utf8_bad, g_c.seq_cut,
           got_has(&g_c, "\xc3\xa9\xe2\x82\xac\xd0\xb6") ? 1 : 0);
    check(total > 1024, "s2: CONTROL: the repaint is over a kilobyte, cut many times");
    check(g_c.max_write <= 64, "s2: no piece over 64");
    check(g_c.utf8_bad == 0 && g_c.seq_cut == 0, "s2: every piece whole");
}

static void
s3_too_big(void)
{
    char line[601];

    check(sink_open(&g_h, 256, 64, 0, 0, false), "s3: session opens");
    ticks(4);
    uint32_t r0 = g_h.repaints;
    axl_memset(line, 'w', sizeof(line) - 1);
    line[sizeof(line) - 1] = '\0';
    axl_printf("%s\n", line);
    ticks(4);
    report("CSF: s3 repainted=%d max-write-ok=%d refused=%u\n",
           g_h.repaints == r0 + 1 ? 1 : 0, g_h.max_write <= 256 ? 1 : 0,
           g_h.attempts - g_h.accepted);
    check(g_h.repaints == r0 + 1 && g_h.max_write <= 256,
          "s3: a burst over write_max is repainted, never written");
}

static void
s4_paste(void)
{
    static char paste[CSF_PASTE_BYTES];
    static char back[CSF_PASTE_BYTES];
    size_t      n = 0;
    const char *alpha = "abcdefghijklmnopqrstuvwxyz0123456789";

    for (size_t i = 0; i < sizeof(paste); i++) {
        paste[i] = alpha[i % 36];
    }
    check(sink_open(&g_p, 0, 0, 0, 0, false), "s4: session opens");
    axl_console_flush_input();
    for (size_t off = 0; off < sizeof(paste); off += 256) {
        axl_console_share_session_input(g_p.sess, paste + off, 256);
    }
    uint64_t until = axl_time_get_ms() + 20000;
    while (n < sizeof(back) && axl_time_get_ms() < until) {
        AxlKey k;
        axl_console_share_tick(g_sh);
        while (n < sizeof(back) && axl_console_read_key(0, &k) == AXL_OK) {
            back[n++] = (char)k.unicode_char;
        }
    }
    bool same = n == sizeof(paste) && axl_memcmp(back, paste, n) == 0;
    report("CSF: s4 paste=%zu/%u in-order=%d\n", n, CSF_PASTE_BYTES, same ? 1 : 0);
    check(same, "s4: the whole paste, in order");
}

static void
s5_view_only(void)
{
    char     want[512];
    uint32_t cols = 0;
    uint32_t rows = 0;
    AxlKey   k;

    axl_console_share_get_size(g_sh, &cols, &rows);
    check(sink_open(&g_v, 0, 0, 20, 5, true), "s5: session opens");
    ticks(2);
    size_t n = axl_console_share_held_notice(want, sizeof(want), "csf", true, cols, rows,
                                              20, 5);
    bool exact = n > 0 && axl_strcmp(axl_string_str(g_v.got), want) == 0;
    axl_console_flush_input();
    axl_console_share_session_input(g_v.sess, "zz", 2);
    ticks(2);
    bool ignored = axl_console_read_key(200, &k) != AXL_OK;
    report("CSF: s5 notice-exact=%d writes=%u input-ignored=%d\n", exact ? 1 : 0,
           g_v.accepted, ignored ? 1 : 0);
    check(exact && g_v.accepted == 1, "s5: one write, the view-only notice exactly");
    check(ignored, "s5: a view-only session's input does not reach the console");
}

static void
s6_reshape(void)
{
    uint32_t cur   = 0;
    uint32_t count = axl_console_text_mode_count();
    uint32_t other = UINT32_MAX;
    AxlConsoleTextMode m = {0};

    if (axl_console_text_current_mode(&cur) != AXL_OK) {
        report("CSF: s6 SKIP no current text mode\n");
        return;
    }
    for (uint32_t i = 0; i < count && other == UINT32_MAX; i++) {
        if (i != cur && axl_console_text_query_mode(i, &m) == AXL_OK) {
            other = i;
        }
    }
    if (other == UINT32_MAX) {
        report("CSF: s6 SKIP one text mode\n");
        return;
    }
    uint32_t ra = g_a.repaints;
    uint32_t rb = g_b.repaints;
    uint32_t rp = g_p.repaints;
    g_resizes   = 0;
    bool set    = axl_console_text_set_mode(other) == AXL_OK;
    ticks(4);
    bool all    = g_a.repaints == ra + 1 && g_b.repaints == rb + 1 && g_p.repaints == rp + 1;
    report("CSF: s6 set=%d resize-calls=%u size-ok=%d sessions-repainted=%d\n", set ? 1 : 0,
           g_resizes, g_resize_cols == m.columns && g_resize_rows == m.rows ? 1 : 0,
           all ? 1 : 0);
    check(set && g_resizes == 1, "s6: one resize callback");
    check(g_resize_cols == m.columns && g_resize_rows == m.rows, "s6: the new size reported");
    check(all, "s6: every session repainted");
    if (axl_console_text_set_mode(cur) != AXL_OK) {
        report("CSF: s6 could not restore mode %u\n", cur);
    }
    ticks(4);
}

static void
s7_close_now(void)
{
    g_e.close_now = true;
    g_e.mode      = SINK_FAIL;
    check(sink_open(&g_e, 0, 0, 0, 0, false), "s7: session opens");
    ticks(3);
    report("CSF: s7 closes=%u closed=%d\n", g_e.closes, g_e.sess == NULL ? 1 : 0);
    check(g_e.closes == 1 && g_e.sess == NULL, "s7: refused for good, closed at once, once");
}

static void
s8_farewell(void)
{
    char want[256];

    char long_line[300];

    check(sink_open(&g_f, 0, 0, 400, 200, false), "s8: session opens");
    ticks(3);
    /* A line too long to frame is refused and leaves the session usable. */
    axl_memset(long_line, 'L', sizeof(long_line) - 1);
    long_line[sizeof(long_line) - 1] = '\0';
    int    rc0  = axl_console_share_session_farewell(g_f.sess, long_line);
    int    rc   = axl_console_share_session_farewell(g_f.sess, "csf bye");
    size_t n    = axl_console_share_farewell_text(want, sizeof(want), true, "csf bye");
    bool   last = n > 0 && axl_strcmp(axl_string_str(g_f.got) + g_f.last_at, want) == 0;
    int    rc2  = axl_console_share_session_farewell(g_f.sess, "again");
    uint32_t before = g_f.attempts;
    axl_printf("csf-after-farewell\n");
    ticks(3);
    report("CSF: s8 too-long=%d rc=%d exact=%d again=%d silent-after=%d\n", rc0, rc,
           last ? 1 : 0, rc2, g_f.attempts == before ? 1 : 0);
    check(rc0 == AXL_INVALID, "s8: a line too long to frame is refused");
    check(rc == AXL_OK && last, "s8: the farewell is the framed line (region reset)");
    check(rc2 == AXL_NOT_FOUND && g_f.attempts == before, "s8: nothing after the farewell");
}

static void
s9_lifecycle(void)
{
    Sink late = {0};

    axl_console_share_mute(g_sh);
    bool refused = !sink_open(&late, 0, 0, 0, 0, false);

    /* A reshape after the mute is not the sessions' any more: no callback. */
    uint32_t cur     = 0;
    uint32_t resized = g_resizes;
    int      muted_reshape = -1;
    if (axl_console_text_current_mode(&cur) == AXL_OK) {
        for (uint32_t i = 0; i < axl_console_text_mode_count() && muted_reshape < 0; i++) {
            AxlConsoleTextMode m;
            if (i != cur && axl_console_text_query_mode(i, &m) == AXL_OK
                && axl_console_text_set_mode(i) == AXL_OK) {
                ticks(4);
                muted_reshape = (int)(g_resizes - resized);
                if (axl_console_text_set_mode(cur) != AXL_OK) {
                    report("CSF: s9 could not restore mode %u\n", cur);
                }
                ticks(4);
            }
        }
    }
    int  rel     = axl_console_share_release(g_sh);
    bool gone    = axl_console_share_device(g_sh) == NULL;
    int  bye     = axl_console_share_session_farewell(g_a.sess, "csf released");
    report("CSF: s9 open-after-mute-refused=%d resize-after-mute=%d release=%d "
           "device-gone=%d farewell-after=%d\n",
           refused ? 1 : 0, muted_reshape, rel, gone ? 1 : 0, bye);
    check(muted_reshape == 0, "s9: no resize callback once muted");
    check(refused, "s9: a muted share takes no new session");
    check(rel == AXL_OK && gone, "s9: release gives the console back");
    check(bye == AXL_OK, "s9: a session can say goodbye after the release");
    axl_string_free(late.got);
}

int
main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    AxlConsoleShareConfig cfg = {
        .device = {
            .passthrough_local = true,
            .take_input        = true,
            .read_physical     = false,
        },
        .name      = "csf",
        .on_resize = on_resize,
    };

    /* Freed blocks are held and checked: a write to one (the session a
       close hook freed, s7) is reported when the quarantine drains. */
    axl_mem_set_quarantine(64);
    if (axl_console_share_new(axl_loop_default(), &cfg, &g_sh) != AXL_OK) {
        axl_printf("CSF: setup failed\nCSF: 0 passed, 1 failed\n");
        return 1;
    }
    check(axl_console_share_device(g_sh) != NULL, "setup: the device is reachable");

    s1_back_pressure();
    s2_utf8_pieces();
    s3_too_big();
    s4_paste();
    s5_view_only();
    s6_reshape();
    s7_close_now();
    s8_farewell();
    s9_lifecycle();

    int freed = axl_console_share_free(g_sh);
    Sink *all[] = { &g_a, &g_b, &g_c, &g_h, &g_p, &g_v, &g_e, &g_f };
    for (size_t i = 0; i < sizeof(all) / sizeof(all[0]); i++) {
        axl_string_free(all[i]->got);
    }
    check(freed == AXL_OK, "teardown: free");

    axl_printf("%s", g_report);
    axl_printf("CSF: free=%d\n", freed);
    axl_mem_set_quarantine(0);
    axl_printf("CSF: MEM-CORRUPTION %zu\n", axl_mem_corruption_count());
    axl_printf("CSF: %d passed, %d failed\n", g_pass, g_fail);
    return g_fail == 0 ? 0 : 1;
}
