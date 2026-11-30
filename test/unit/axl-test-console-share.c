/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

#include <axl.h>
#include "axl-test.h"
#include <axl/axl-str.h>
#include "../../src/util/axl-console-share-internal.h"

/* ---- recorder ------------------------------------------------------------
   Every emitted run is appended as `T"..."` or `C<letter>`, joined by a
   space.  Text is escaped so the expected strings are exact and readable:
   printable ASCII as itself, every other byte as \xNN.                     */

typedef struct {
    char   buf[256];
    size_t n;
} Rec;

static void
rec_put(Rec *r, const char *s)
{
    size_t l = axl_strlen(s);
    if (r->n + l + 1 < sizeof(r->buf)) {
        axl_memcpy(r->buf + r->n, s, l);
        r->n += l;
        r->buf[r->n] = '\0';
    }
}

static void
rec_emit(AxlConsoleShareInKind kind, const char *bytes, size_t len, void *ud)
{
    Rec *r = ud;
    if (r->n > 0) {
        rec_put(r, " ");
    }
    if (kind == AXL_CONSOLE_SHARE_IN_CTRL) {
        char c[3] = { 'C', len == 1 ? bytes[0] : '?', '\0' };
        rec_put(r, c);
        return;
    }
    rec_put(r, "T\"");
    for (size_t i = 0; i < len; i++) {
        unsigned char b = (unsigned char)bytes[i];
        char t[8];
        if (b >= 0x20 && b < 0x7f && b != '"' && b != '\\') {
            t[0] = (char)b;
            t[1] = '\0';
        } else {
            axl_snprintf(t, sizeof(t), "\\x%02x", b);
        }
        rec_put(r, t);
    }
    rec_put(r, "\"");
}

static void
rec_reset(Rec *r)
{
    r->n = 0;
    r->buf[0] = '\0';
}

static void
feed(AxlConsoleShareInput *in, Rec *r, uint64_t now, const char *bytes, size_t len)
{
    axl_console_share_input_feed(in, (const uint8_t *)bytes, len, now, rec_emit, r);
}

#define FEED(in, r, now, lit) feed((in), (r), (now), (lit), sizeof(lit) - 1)

static void
expect(const Rec *r, const char *want, const char *name)
{
    if (axl_strcmp(r->buf, want) == 0) {
        test_pass(name);
    } else {
        axl_printf("  got:  %s\n  want: %s\n", r->buf, want);
        test_fail(name);
    }
}

/* ---- input ---------------------------------------------------------------- */

static void
test_plain_text(void)
{
    AxlConsoleShareInput in = {0};
    Rec r = {0};
    FEED(&in, &r, 0, "ls -l");
    expect(&r, "T\"ls -l\"", "console-share input: plain text is one run");
    rec_reset(&r);
    feed(&in, &r, 0, "", 0);
    expect(&r, "", "console-share input: an empty packet emits nothing");
}

static void
test_escape_sequences(void)
{
    AxlConsoleShareInput in = {0};
    Rec r = {0};

    FEED(&in, &r, 0, "\x1b[");
    expect(&r, "", "console-share esc: ESC [ alone is held");
    FEED(&in, &r, 10, "A");
    expect(&r, "T\"\\x1b[A\"", "console-share esc: ESC [ / A across packets is one run");

    rec_reset(&r);
    FEED(&in, &r, 20, "\x1b");
    FEED(&in, &r, 21, "[1;5");
    FEED(&in, &r, 22, "C");
    expect(&r, "T\"\\x1b[1;5C\"", "console-share esc: a modified key split three ways is one run");

    rec_reset(&r);
    FEED(&in, &r, 30, "ab\x1bOP" "cd");
    expect(&r, "T\"ab\\x1bOPcd\"", "console-share esc: SS3 inside a run stays in the run");

    rec_reset(&r);
    FEED(&in, &r, 40, "\x1b" "x");
    expect(&r, "T\"\\x1bx\"", "console-share esc: ESC then a non-introducer is one run (an Alt chord)");

    rec_reset(&r);
    FEED(&in, &r, 50, "\x1b\x1b[B");
    expect(&r, "T\"\\x1b\\x1b[B\"", "console-share esc: ESC ESC [ B is Esc then Down");

    rec_reset(&r);
    FEED(&in, &r, 60, "\x1b[1;2;3;4;5;6;7;8~");
    expect(&r, "", "console-share esc: an overlong (17-byte) sequence is dropped");
    FEED(&in, &r, 61, "q");
    expect(&r, "T\"q\"", "console-share esc: input after an overlong sequence is intact");

    rec_reset(&r);
    FEED(&in, &r, 70, "\x1b[\x03");
    expect(&r, "T\"\\x1b[\" Cc", "console-share esc: a control byte breaks a half sequence off as its keys, then is delivered");

    rec_reset(&r);
    FEED(&in, &r, 80, "\x1b[\xc3\xa9");
    expect(&r, "T\"\\x1b[\" T\"\\xc3\\xa9\"", "console-share esc: a non-ASCII byte breaks a half sequence off in its own run");

    rec_reset(&r);
    FEED(&in, &r, 90, "\x1bO\x03");
    expect(&r, "T\"\\x1bO\" Cc", "console-share esc: a control byte breaks a half SS3 off as its keys");

    rec_reset(&r);
    FEED(&in, &r, 100, "\x1b[x");
    expect(&r, "T\"\\x1b[x\"", "console-share esc: ESC [ x is a complete sequence, not two runs");

    /* The longest forms a terminal sends for a modified key: modifyOtherKeys
       (10 bytes) and CSI-u. Each is one run, whole or split. */
    rec_reset(&r);
    FEED(&in, &r, 110, "\x1b[27;5;9~");
    expect(&r, "T\"\\x1b[27;5;9~\"", "console-share esc: modifyOtherKeys ESC[27;5;9~ is one run");

    rec_reset(&r);
    FEED(&in, &r, 120, "\x1b[2");
    FEED(&in, &r, 121, "7;5;");
    FEED(&in, &r, 122, "9~");
    expect(&r, "T\"\\x1b[27;5;9~\"", "console-share esc: ESC[27;5;9~ split 3+4+3 is one run");

    rec_reset(&r);
    FEED(&in, &r, 130, "\x1b[127;5u");
    expect(&r, "T\"\\x1b[127;5u\"", "console-share esc: CSI-u ESC[127;5u is one run");

    rec_reset(&r);
    FEED(&in, &r, 140, "\x1b[1");
    FEED(&in, &r, 141, "27;5");
    FEED(&in, &r, 142, "u");
    expect(&r, "T\"\\x1b[127;5u\"", "console-share esc: ESC[127;5u split 3+4+1 is one run");
}

static void
test_hold_is_observable(void)
{
    /* Hold versus bare-Esc cannot be seen in one packet (the text coalesces
       either way), so these split the sequence and look at WHEN a run appears. */
    AxlConsoleShareInput in = {0};
    Rec r = {0};

    FEED(&in, &r, 0, "\x1b");
    FEED(&in, &r, 1, "O");
    expect(&r, "", "console-share hold: ESC then O in the next packet is held");
    FEED(&in, &r, 2, "P");
    expect(&r, "T\"\\x1bOP\"", "console-share hold: ESC / O / P across three packets is one run");

    rec_reset(&r);
    FEED(&in, &r, 10, "\x1b");
    FEED(&in, &r, 11, "[");
    expect(&r, "", "console-share hold: ESC then [ in the next packet is held");

    rec_reset(&r);
    FEED(&in, &r, 20, "x");
    expect(&r, "T\"\\x1b[x\"", "console-share hold: ESC / [ / x across packets is one run");

    rec_reset(&r);
    FEED(&in, &r, 30, "\x1b");
    FEED(&in, &r, 31, "x");
    expect(&r, "T\"\\x1b\" T\"x\"", "console-share hold: ESC then x in the next packet is a bare Esc, then x");

    rec_reset(&r);
    FEED(&in, &r, 35, "\x1b");
    FEED(&in, &r, 36, "\r");
    expect(&r, "T\"\\x1b\" T\"\\x0d\"", "console-share hold: ESC then CR in the next packet is a bare Esc, then Enter");

    rec_reset(&r);
    FEED(&in, &r, 40, "\x1b");
    FEED(&in, &r, 41, "\x1b");
    expect(&r, "T\"\\x1b\"", "console-share hold: ESC ESC releases the first as a bare Esc and holds the second");
    FEED(&in, &r, 42, "[A");
    expect(&r, "T\"\\x1b\" T\"\\x1b[A\"", "console-share hold: and the second then completes a sequence");
}

static void
test_discard(void)
{
    AxlConsoleShareInput in = {0};
    Rec r = {0};
    /* Sixteen bytes fill the reassembler; the seventeenth starts the skip. */
#define OVERLONG "\x1b[1;2;3;4;5;6;7;8"

    FEED(&in, &r, 0, OVERLONG);
    FEED(&in, &r, 1, "5 6");
    FEED(&in, &r, 2, "7;8");
    expect(&r, "", "console-share discard: digits, space and ; are swallowed across packets");
    FEED(&in, &r, 3, "~z");
    expect(&r, "T\"z\"", "console-share discard: the final byte ends the skip and is swallowed");

    rec_reset(&r);
    FEED(&in, &r, 10, OVERLONG "\x03q");
    expect(&r, "Cc T\"q\"", "console-share discard: a control byte ends the skip and is delivered");

    rec_reset(&r);
    FEED(&in, &r, 20, OVERLONG "\xc3\xa9");
    expect(&r, "T\"\\xc3\\xa9\"", "console-share discard: a non-ASCII byte ends the skip and starts a character");

    rec_reset(&r);
    FEED(&in, &r, 30, OVERLONG "\x7f" "q");
    expect(&r, "T\"\\x7fq\"", "console-share discard: DEL ends the skip");

    rec_reset(&r);
    FEED(&in, &r, 40, OVERLONG);
    axl_console_share_input_tick(&in, 40 + AXL_CONSOLE_SHARE_ESC_TIMEOUT_MS, rec_emit, &r);
    FEED(&in, &r, 40 + AXL_CONSOLE_SHARE_ESC_TIMEOUT_MS + 1, "q");
    expect(&r, "T\"q\"", "console-share discard: silence for the timeout ends the skip (tick)");

    rec_reset(&r);
    FEED(&in, &r, 400, OVERLONG);
    FEED(&in, &r, 400 + AXL_CONSOLE_SHARE_ESC_TIMEOUT_MS, "q");
    expect(&r, "T\"q\"", "console-share discard: silence for the timeout ends the skip (next packet)");

    rec_reset(&r);
    FEED(&in, &r, 800, OVERLONG);
    FEED(&in, &r, 860, "1");
    FEED(&in, &r, 920, "2");
    FEED(&in, &r, 980, "~");
    FEED(&in, &r, 981, "z");
    expect(&r, "T\"z\"", "console-share discard: each swallowed byte restarts the clock");

    rec_reset(&r);
    char many[80];
    for (size_t i = 0; i < sizeof(many); i++) {
        many[i] = '1';
    }
    FEED(&in, &r, 2000, OVERLONG);
    feed(&in, &r, 2001, many, 70);
    expect(&r, "T\"1111111\"", "console-share discard: the skip is bounded at AXL_CONSOLE_SHARE_DISCARD_MAX bytes");
#undef OVERLONG
}

static void
test_utf8_validity(void)
{
    AxlConsoleShareInput in = {0};
    Rec r = {0};

    FEED(&in, &r, 0, "\xe0\x80\x80");
    expect(&r, "", "console-share utf8: an overlong E0 80 80 is dropped");
    FEED(&in, &r, 1, "\xc0\x80\xc1\xbf");
    expect(&r, "", "console-share utf8: overlong C0 80 and C1 BF are dropped");
    FEED(&in, &r, 2, "\xed\xa0\x80");
    expect(&r, "", "console-share utf8: a surrogate ED A0 80 is dropped");
    FEED(&in, &r, 3, "\xf4\x90\x80\x80");
    expect(&r, "", "console-share utf8: a value past U+10FFFF is dropped");
    FEED(&in, &r, 4, "\xf0\x80\x80\x80");
    expect(&r, "", "console-share utf8: an overlong F0 80 80 80 is dropped");
    FEED(&in, &r, 5, "\xf5\x80\x80\x80");
    expect(&r, "", "console-share utf8: a lead above F4 is dropped");

    /* Each form's lowest and highest value, and both sides of the
       surrogate gap: U+0080, U+07FF, U+0800, U+D7FF, U+E000, U+FFFF,
       U+10000, U+10FFFF. */
    FEED(&in, &r, 6, "\xc2\x80\xdf\xbf\xe0\xa0\x80\xed\x9f\xbf\xee\x80\x80\xef\xbf\xbf"
                     "\xf0\x90\x80\x80\xf4\x8f\xbf\xbf");
    expect(&r, "T\"\\xc2\\x80\\xdf\\xbf\\xe0\\xa0\\x80\\xed\\x9f\\xbf\\xee\\x80\\x80"
               "\\xef\\xbf\\xbf\\xf0\\x90\\x80\\x80\\xf4\\x8f\\xbf\\xbf\"",
           "console-share utf8: the boundary values that ARE valid pass");
}

static void
test_esc_timeout(void)
{
    AxlConsoleShareInput in = {0};
    Rec r = {0};

    FEED(&in, &r, 1000, "\x1b");
    axl_console_share_input_tick(&in, 1000 + AXL_CONSOLE_SHARE_ESC_TIMEOUT_MS - 1, rec_emit, &r);
    expect(&r, "", "console-share timeout: a lone ESC is held just inside the window");
    axl_console_share_input_tick(&in, 1000 + AXL_CONSOLE_SHARE_ESC_TIMEOUT_MS, rec_emit, &r);
    expect(&r, "T\"\\x1b\"", "console-share timeout: a lone ESC is released at the window");
    rec_reset(&r);
    axl_console_share_input_tick(&in, 5000, rec_emit, &r);
    expect(&r, "", "console-share timeout: a released ESC is not released twice");

    FEED(&in, &r, 6000, "\x1b");
    FEED(&in, &r, 6000 + AXL_CONSOLE_SHARE_ESC_TIMEOUT_MS - 1, "[");
    expect(&r, "", "console-share timeout: ESC then [ inside the window waits for the final");
    FEED(&in, &r, 6150, "A");
    expect(&r, "T\"\\x1b[A\"", "console-share timeout: the sequence completes");

    rec_reset(&r);
    FEED(&in, &r, 7000, "\x1b[");
    axl_console_share_input_tick(&in, 7000 + AXL_CONSOLE_SHARE_ESC_TIMEOUT_MS, rec_emit, &r);
    expect(&r, "T\"\\x1b[\"", "console-share timeout: a stale ESC [ is released as its keys");

    rec_reset(&r);
    FEED(&in, &r, 8000, "\x1b");
    FEED(&in, &r, 8000 + AXL_CONSOLE_SHARE_ESC_TIMEOUT_MS, "A");
    expect(&r, "T\"\\x1b\" T\"A\"", "console-share timeout: a stale ESC is resolved before the next packet joins it");

    rec_reset(&r);
    FEED(&in, &r, 8500, "\x1b");
    FEED(&in, &r, 8500 + AXL_CONSOLE_SHARE_ESC_TIMEOUT_MS, "[A");
    expect(&r, "T\"\\x1b\" T\"[A\"", "console-share timeout: a stale ESC is not glued to a later [ into a sequence");

    rec_reset(&r);
    FEED(&in, &r, 9000, "\x1b");
    axl_console_share_input_tick(&in, 100, rec_emit, &r);
    expect(&r, "T\"\\x1b\"", "console-share timeout: a clock gone backwards releases");

    rec_reset(&r);
    FEED(&in, &r, 10000, "\xe2\x82");
    axl_console_share_input_tick(&in, 10000 + AXL_CONSOLE_SHARE_ESC_TIMEOUT_MS, rec_emit, &r);
    expect(&r, "", "console-share timeout: a stale partial UTF-8 character is dropped");
    FEED(&in, &r, 10200, "x");
    expect(&r, "T\"x\"", "console-share timeout: input after a dropped partial is intact");
}

static void
test_utf8(void)
{
    AxlConsoleShareInput in = {0};
    Rec r = {0};

    FEED(&in, &r, 0, "\xe2");
    expect(&r, "", "console-share utf8: a lead byte alone is held");
    FEED(&in, &r, 1, "\x82\xac");
    expect(&r, "T\"\\xe2\\x82\\xac\"", "console-share utf8: euro split 1+2 is one run");

    rec_reset(&r);
    FEED(&in, &r, 2, "a\xe2\x82");
    expect(&r, "T\"a\"", "console-share utf8: text before a partial character is emitted at once");
    FEED(&in, &r, 3, "\xac" "b");
    expect(&r, "T\"a\" T\"\\xe2\\x82\\xacb\"", "console-share utf8: the completed character joins the next run");

    rec_reset(&r);
    FEED(&in, &r, 4, "\xc3");
    FEED(&in, &r, 5, "\xa9");
    expect(&r, "T\"\\xc3\\xa9\"", "console-share utf8: a 2-byte character split 1+1");

    rec_reset(&r);
    FEED(&in, &r, 6, "\xe2" "a");
    expect(&r, "T\"a\"", "console-share utf8: a bad continuation drops the lead and keeps the byte");

    rec_reset(&r);
    FEED(&in, &r, 7, "\x80\xff" "z");
    expect(&r, "T\"z\"", "console-share utf8: a stray continuation and an invalid byte are dropped");

    rec_reset(&r);
    FEED(&in, &r, 8, "\xf0\x9f");
    FEED(&in, &r, 9, "\x98\x80");
    expect(&r, "T\"\\xf0\\x9f\\x98\\x80\"", "console-share utf8: a 4-byte character split 2+2 is one run");
}

static void
test_enter(void)
{
    AxlConsoleShareInput in = {0};
    Rec r = {0};

    FEED(&in, &r, 0, "a\nb");
    expect(&r, "T\"a\\x0db\"", "console-share enter: LF becomes CR");

    rec_reset(&r);
    FEED(&in, &r, 1, "a\r\nb");
    expect(&r, "T\"a\\x0db\"", "console-share enter: CRLF is one CR");

    rec_reset(&r);
    FEED(&in, &r, 2, "x\r");
    FEED(&in, &r, 3, "\ny");
    expect(&r, "T\"x\\x0d\" T\"y\"", "console-share enter: CR then LF in the next packet is one CR");

    rec_reset(&r);
    FEED(&in, &r, 4, "\n\n");
    expect(&r, "T\"\\x0d\\x0d\"", "console-share enter: two LFs are two CRs");

    rec_reset(&r);
    FEED(&in, &r, 5, "\r\r\n");
    expect(&r, "T\"\\x0d\\x0d\"", "console-share enter: CR CRLF is two CRs");

    rec_reset(&r);
    FEED(&in, &r, 6, "\r");
    FEED(&in, &r, 7, "a");
    FEED(&in, &r, 8, "\n");
    expect(&r, "T\"\\x0d\" T\"a\" T\"\\x0d\"", "console-share enter: a byte between CR and LF makes the LF an Enter");

    rec_reset(&r);
    FEED(&in, &r, 9, "\r");
    axl_console_share_input_tick(&in, 9 + AXL_CONSOLE_SHARE_ESC_TIMEOUT_MS, rec_emit, &r);
    FEED(&in, &r, 9 + AXL_CONSOLE_SHARE_ESC_TIMEOUT_MS + 1, "\n");
    expect(&r, "T\"\\x0d\" T\"\\x0d\"", "console-share enter: an LF long after a CR is a fresh Enter");
}

static void
test_control_keys(void)
{
    AxlConsoleShareInput in = {0};
    Rec r = {0};

    FEED(&in, &r, 0, "ab\x03" "cd");
    expect(&r, "T\"ab\" Cc T\"cd\"", "console-share ctrl: 0x03 mid-text is TEXT, CTRL c, TEXT in order");

    rec_reset(&r);
    FEED(&in, &r, 1, "\x13");
    expect(&r, "Cs", "console-share ctrl: 0x13 is CTRL s");

    rec_reset(&r);
    FEED(&in, &r, 2, "\x01\x1a");
    expect(&r, "Ca Cz", "console-share ctrl: the ends of the range are a and z");

    rec_reset(&r);
    FEED(&in, &r, 3, "\x08\x09");
    expect(&r, "T\"\\x08\\x09\"", "console-share ctrl: BS and TAB stay text");

    rec_reset(&r);
    FEED(&in, &r, 4, "\x1c\x1f\x7f");
    expect(&r, "T\"\\x1c\\x1f\\x7f\"", "console-share ctrl: 0x1c-0x1f and DEL stay text");

    rec_reset(&r);
    FEED(&in, &r, 5, "\x00");
    expect(&r, "T\"\\x00\"", "console-share ctrl: NUL (Ctrl-Space) is one TEXT run");

    rec_reset(&r);
    FEED(&in, &r, 6, "\x1b\x18");
    expect(&r, "T\"\\x1b\\x18\"", "console-share ctrl: ESC 0x18 (Ctrl-Alt-X) is one TEXT run, not Esc + CTRL x");

    rec_reset(&r);
    FEED(&in, &r, 7, "\x1b\x03");
    expect(&r, "T\"\\x1b\\x03\"", "console-share ctrl: ESC 0x03 in one packet is one TEXT run (Ctrl-Alt-C, no break)");

    rec_reset(&r);
    FEED(&in, &r, 7, "\x1b");
    FEED(&in, &r, 8, "\x03");
    expect(&r, "T\"\\x1b\" Cc", "console-share ctrl: ESC / 0x03 across packets is Esc, then the CTRL c break");

    rec_reset(&r);
    FEED(&in, &r, 8, "\x1b\x1b");
    expect(&r, "T\"\\x1b\\x1b\"", "console-share ctrl: ESC ESC in one packet is one TEXT run (Alt+Esc)");

    rec_reset(&r);
    FEED(&in, &r, 8, "\x1b");
    FEED(&in, &r, 9, "\x1b");
    axl_console_share_input_tick(&in, 9 + AXL_CONSOLE_SHARE_ESC_TIMEOUT_MS, rec_emit, &r);
    expect(&r, "T\"\\x1b\" T\"\\x1b\"", "console-share ctrl: ESC / ESC across packets is Esc, then Esc");

    rec_reset(&r);
    FEED(&in, &r, 9, "\x1b\r\n" "a");
    expect(&r, "T\"\\x1b\\x0da\"", "console-share ctrl: ESC CR is one unit, and its LF is the CRLF tail");

    rec_reset(&r);
    FEED(&in, &r, 10, "\x1b\n");
    expect(&r, "T\"\\x1b\\x0d\"", "console-share ctrl: ESC LF is ESC CR (Alt-Enter)");

    rec_reset(&r);
    FEED(&in, &r, 11, "\x03");
    expect(&r, "Cc", "console-share ctrl: 0x03 is still a CTRL run c");
}

static void
test_paste_lf_is_enter(void)
{
    AxlConsoleShareInput in = {0};
    Rec r = {0};

    /* No 0x0a reaches the decoder, which would read it as Ctrl+J. */
    FEED(&in, &r, 0, "echo a\necho b\n");
    expect(&r, "T\"echo a\\x0decho b\\x0d\"", "console-share paste: LF line endings arrive as CR, no 0x0a");
}

static void
test_esc_alone_then_letter(void)
{
    AxlConsoleShareInput in = {0};
    Rec r = {0};

    /* Esc, then a letter typed after the escape timeout: two keys, never the
       Alt chord ESC x. */
    FEED(&in, &r, 0, "\x1b");
    axl_console_share_input_tick(&in, 150, rec_emit, &r);
    FEED(&in, &r, 150, "x");
    expect(&r, "T\"\\x1b\" T\"x\"", "console-share esc: ESC, a timeout, then x are separate runs");
}

static void
test_input_isolation(void)
{
    AxlConsoleShareInput a = {0};
    AxlConsoleShareInput b = {0};
    Rec ra = {0};
    Rec rb = {0};

    FEED(&a, &ra, 0, "\x1b[");
    FEED(&b, &rb, 0, "x");
    FEED(&a, &ra, 1, "A");
    expect(&ra, "T\"\\x1b[A\"", "console-share input: two sessions reassemble independently (a)");
    expect(&rb, "T\"x\"", "console-share input: two sessions reassemble independently (b)");
}

/* ---- sessions ------------------------------------------------------------- */

typedef struct {
    char   buf[64];
    size_t n;
    AxlConsoleShareTable *t;
    void *remove_chan;      /* removed when `trigger` is visited */
    void *trigger;
    void *add_chan;         /* added when `trigger` is visited */
} Walk;

static void
walk_visit(AxlConsoleShareSlot *s, void *ud)
{
    Walk *w = ud;
    w->buf[w->n++] = *(char *)s->chan;
    w->buf[w->n] = '\0';
    if (s->chan == w->trigger) {
        if (w->remove_chan != NULL) {
            axl_console_share_table_remove(w->t, w->remove_chan);
        }
        if (w->add_chan != NULL) {
            axl_console_share_table_add(w->t, w->add_chan);
        }
    }
}

static void
walk(AxlConsoleShareTable *t, AxlConsoleShareSel sel, Walk *w)
{
    w->n = 0;
    w->buf[0] = '\0';
    w->t = t;
    axl_console_share_table_each(t, sel, walk_visit, w);
}

static void
test_sessions(void)
{
    static char ca = 'a', cb = 'b', cc = 'c', cd = 'd';
    AxlConsoleShareTable t = {0};
    Walk w = {0};

    test_check(axl_console_share_table_add(&t, NULL) == NULL, "console-share sessions: a NULL channel is refused");
    AxlConsoleShareSlot *sa = axl_console_share_table_add(&t, &ca);
    test_check(sa != NULL && sa->behind && sa->chan == &ca,
               "console-share sessions: a new session is admitted BEHIND");
    test_check(axl_console_share_table_add(&t, &ca) == NULL, "console-share sessions: a duplicate is refused");
    axl_console_share_table_add(&t, &cb);
    axl_console_share_table_add(&t, &cc);
    test_check(axl_console_share_table_count(&t) == 3, "console-share sessions: three admitted");

    walk(&t, AXL_CONSOLE_SHARE_SEL_LIVE, &w);
    test_check(axl_strcmp(w.buf, "") == 0, "console-share sessions: nothing is live until cleared");

    test_check(axl_console_share_table_clear_behind(&t, &ca) && axl_console_share_table_clear_behind(&t, &cb)
               && axl_console_share_table_clear_behind(&t, &cc),
               "console-share sessions: clear-behind finds each");
    walk(&t, AXL_CONSOLE_SHARE_SEL_LIVE, &w);
    test_check(axl_strcmp(w.buf, "abc") == 0, "console-share sessions: live walk is admission order");

    test_check(axl_console_share_table_mark_behind(&t, &cb), "console-share sessions: mark-behind finds b");
    walk(&t, AXL_CONSOLE_SHARE_SEL_LIVE, &w);
    test_check(axl_strcmp(w.buf, "ac") == 0, "console-share sessions: a BEHIND session is skipped");
    walk(&t, AXL_CONSOLE_SHARE_SEL_BEHIND, &w);
    test_check(axl_strcmp(w.buf, "b") == 0, "console-share sessions: the behind walk finds only it");
    walk(&t, AXL_CONSOLE_SHARE_SEL_ANY, &w);
    test_check(axl_strcmp(w.buf, "abc") == 0, "console-share sessions: the any walk finds all");

    axl_console_share_table_clear_behind(&t, &cb);
    walk(&t, AXL_CONSOLE_SHARE_SEL_LIVE, &w);
    test_check(axl_strcmp(w.buf, "abc") == 0, "console-share sessions: clearing re-includes");

    test_check(!axl_console_share_table_mark_behind(&t, &cd) && !axl_console_share_table_clear_behind(&t, &cd)
               && !axl_console_share_table_remove(&t, &cd) && axl_console_share_table_find(&t, &cd) == NULL,
               "console-share sessions: an unknown channel is reported absent");

    /* A session removes itself mid-walk. */
    w.trigger = &cb; w.remove_chan = &cb; w.add_chan = NULL;
    walk(&t, AXL_CONSOLE_SHARE_SEL_LIVE, &w);
    test_check(axl_strcmp(w.buf, "abc") == 0 && axl_console_share_table_count(&t) == 2
               && axl_console_share_table_find(&t, &cb) == NULL,
               "console-share sessions: removing the visited session mid-walk is safe");

    /* A session removes a LATER one: it is not visited. */
    axl_console_share_table_add(&t, &cb);
    axl_console_share_table_clear_behind(&t, &cb);       /* order is now a c b */
    w.trigger = &ca; w.remove_chan = &cc; w.add_chan = NULL;
    walk(&t, AXL_CONSOLE_SHARE_SEL_LIVE, &w);
    test_check(axl_strcmp(w.buf, "ab") == 0,
               "console-share sessions: a session removed before its turn is not visited");

    /* An add during the walk is not visited, even in a freed earlier slot. */
    w.trigger = &cb; w.remove_chan = NULL; w.add_chan = &cd;
    axl_console_share_table_clear_behind(&t, &ca);
    walk(&t, AXL_CONSOLE_SHARE_SEL_ANY, &w);
    test_check(axl_strcmp(w.buf, "ab") == 0 && axl_console_share_table_find(&t, &cd) != NULL,
               "console-share sessions: a session added mid-walk is not visited by it");

    /* The table is bounded, and a freed slot is reusable. */
    AxlConsoleShareTable full = {0};
    static char cs[AXL_CONSOLE_SHARE_SLOTS_MAX + 1];
    bool all_ok = true;
    for (unsigned i = 0; i < AXL_CONSOLE_SHARE_SLOTS_MAX; i++) {
        all_ok = all_ok && axl_console_share_table_add(&full, &cs[i]) != NULL;
    }
    test_check(all_ok && axl_console_share_table_add(&full, &cs[AXL_CONSOLE_SHARE_SLOTS_MAX]) == NULL,
               "console-share sessions: the table holds exactly AXL_CONSOLE_SHARE_SLOTS_MAX");
    axl_console_share_table_remove(&full, &cs[3]);
    test_check(axl_console_share_table_add(&full, &cs[AXL_CONSOLE_SHARE_SLOTS_MAX]) != NULL,
               "console-share sessions: a removed slot is reused");
}

static void
test_session_input_state(void)
{
    static char ca = 'a';
    AxlConsoleShareTable t = {0};
    Rec r = {0};
    AxlConsoleShareSlot *s = axl_console_share_table_add(&t, &ca);
    if (s == NULL) {
        test_fail("console-share sessions: admit for the input-state check");
        return;
    }
    FEED(&s->in, &r, 0, "\x1b");
    axl_console_share_table_remove(&t, &ca);
    s = axl_console_share_table_add(&t, &ca);
    if (s == NULL) {
        test_fail("console-share sessions: re-admit for the input-state check");
        return;
    }
    FEED(&s->in, &r, 1, "[");
    expect(&r, "T\"[\"", "console-share sessions: a re-admitted session starts with clean input state");
}

/* A fake channel: accepts whole pieces while they fit its budget, then
   refuses (BUSY), or refuses everything for good once failed. */
typedef struct {
    char   got[128];
    size_t n;
    size_t budget;
    bool   failed;
    int    calls;
} FakeChan;

static AxlConsoleShareWr
fake_write(const char *bytes, size_t len, void *ud)
{
    FakeChan *f = (FakeChan *)ud;

    f->calls++;
    if (f->failed) {
        return AXL_CONSOLE_SHARE_WR_FAILED;
    }
    if (len > f->budget || f->n + len >= sizeof(f->got)) {
        return AXL_CONSOLE_SHARE_WR_BUSY;
    }
    axl_memcpy(f->got + f->n, bytes, len);
    f->n += len;
    f->got[f->n] = '\0';
    f->budget -= len;
    return AXL_CONSOLE_SHARE_WR_OK;
}

static void
test_repaint(void)
{
    AxlConsoleShareRepaint r  = {0};
    FakeChan    f  = { .budget = 100 };
    const char *s1 = "SCREEN-ONE";   /* 10 bytes */

    /* Written whole in pieces of 4, nothing changed: rejoin. */
    axl_console_share_repaint_begin(&r, 10, 7);
    test_check(r.active && r.len == 10 && r.off == 0 && r.gen == 7,
               "console-share repaint: begin records length and generation");
    test_check(axl_console_share_repaint_drain(&r, s1, 7, 4, fake_write, &f) == AXL_CONSOLE_SHARE_RP_REJOIN,
               "console-share repaint: all out and unchanged rejoins");
    test_check(axl_strcmp(f.got, "SCREEN-ONE") == 0 && f.calls == 3 && !r.active,
               "console-share repaint: written in pieces of at most 4, then inactive");

    /* Refused part-way: blocked, and the offset is kept. */
    f = (FakeChan){ .budget = 4 };
    axl_console_share_repaint_begin(&r, 10, 7);
    test_check(axl_console_share_repaint_drain(&r, s1, 7, 4, fake_write, &f) == AXL_CONSOLE_SHARE_RP_BLOCKED,
               "console-share repaint: a refusal part-way blocks");
    test_check(axl_strcmp(f.got, "SCRE") == 0 && r.off == 4 && r.active,
               "console-share repaint: the accepted piece counts and the repaint stays active");

    /* Resumed with the console unchanged: the REST, not a restart, and it
       rejoins. */
    f.budget = 100;
    test_check(axl_console_share_repaint_drain(&r, s1, 7, 4, fake_write, &f) == AXL_CONSOLE_SHARE_RP_REJOIN,
               "console-share repaint: resumed and unchanged rejoins");
    test_check(axl_strcmp(f.got, "SCREEN-ONE") == 0,
               "console-share repaint: a resume continues from the offset, nothing resent");

    /* THE STALENESS CHECK. Output kept changing while the session was
       stalled part-way through its repaint: once the old repaint is out it
       describes a screen that no longer exists, so the session must take a
       fresh one -- and that one, finished with nothing changed, rejoins. */
    f = (FakeChan){ .budget = 4 };
    axl_console_share_repaint_begin(&r, 10, 7);
    test_check(axl_console_share_repaint_drain(&r, s1, 7, 4, fake_write, &f) == AXL_CONSOLE_SHARE_RP_BLOCKED,
               "console-share repaint stale: blocked part-way at generation 7");
    f.budget = 100;
    test_check(axl_console_share_repaint_drain(&r, s1, 9, 4, fake_write, &f) == AXL_CONSOLE_SHARE_RP_RETAKE,
               "console-share repaint stale: the console moved on (7 -> 9), so it is retaken");
    test_check(!r.active && axl_strcmp(f.got, "SCREEN-ONE") == 0,
               "console-share repaint stale: the old one finished, and is no longer active");
    axl_console_share_repaint_begin(&r, 10, 9);
    test_check(axl_console_share_repaint_drain(&r, "SCREEN-TWO", 9, 4, fake_write, &f) == AXL_CONSOLE_SHARE_RP_REJOIN
               && axl_strcmp(f.got, "SCREEN-ONESCREEN-TWO") == 0,
               "console-share repaint stale: the fresh repaint is the CURRENT screen, and rejoins");

    /* A change while the whole repaint was written in ONE call is stale too
       (the generation is only compared, never assumed). */
    f = (FakeChan){ .budget = 100 };
    axl_console_share_repaint_begin(&r, 10, 3);
    test_check(axl_console_share_repaint_drain(&r, s1, 4, 4, fake_write, &f) == AXL_CONSOLE_SHARE_RP_RETAKE,
               "console-share repaint: any generation change is stale, even within one call");

    /* Refused for good. */
    f = (FakeChan){ .budget = 100, .failed = true };
    axl_console_share_repaint_begin(&r, 10, 1);
    test_check(axl_console_share_repaint_drain(&r, s1, 1, 4, fake_write, &f) == AXL_CONSOLE_SHARE_RP_FAILED && !r.active,
               "console-share repaint: a refusal for good fails and deactivates");
    test_check(axl_console_share_repaint_drain(&r, s1, 1, 4, fake_write, &f) == AXL_CONSOLE_SHARE_RP_FAILED,
               "console-share repaint: draining an inactive repaint fails");
}

/* Where a repaint piece may end. A repaint is cut into pieces for the
   transport; a transport that needs each message whole (WebSocket TEXT must
   be valid UTF-8 per message) needs every cut between whole UTF-8
   characters, and a cut between whole escape sequences keeps each piece
   self-describing. */
static void
test_piece_end(void)
{
    struct {
        const char *bytes;
        size_t      max;
        size_t      want;
        const char *what;
    } c[] = {
        { "abc",                      2, 2,  "plain text cuts at the limit" },
        { "abc",                      9, 3,  "what fits is taken whole" },
        { "a\xc3\xa9z",               2, 1,  "never inside a 2-byte UTF-8 character" },
        { "a\xc3\xa9z",               3, 3,  "right after a whole character" },
        { "\xe2\x82\xac\xe2\x82\xac", 5, 3,  "never inside a 3-byte character" },
        { "\xf0\x9f\x98\x80z",        3, 4,  "a 4-byte character longer than the limit goes whole" },
        { "ab\x1b[31mX",              4, 2,  "never inside a CSI sequence" },
        { "ab\x1b[31mX",              7, 7,  "right after a CSI's final byte" },
        { "\x1b[31mX",                3, 5,  "a CSI longer than the limit goes whole" },
        { "\x1b[?1049hX",             7, 8,  "a private CSI ends at its final byte" },
        { "\x1b]0;title\x07Z",        6, 10, "an OSC runs to its BEL" },
        { "\x1b]2;x\x1b\\a",          7, 7,  "an OSC runs to its ST (ESC backslash)" },
        { "\x1b_axl\x1b\\a",          5, 7,  "an APC string runs to its ST" },
        { "\x1bP1$r\x1b\\a",          7, 7,  "a DCS string runs to its ST" },
        { "\x1b(BZ",                  2, 3,  "a charset designation is three bytes" },
        { "\x1b(BZ",                  3, 3,  "...and may end a piece" },
        { "\x1b" "7Z",                1, 2,  "a two-byte escape goes whole" },
        { "Z\x1b" "7",                2, 1,  "a two-byte escape is not split from its ESC" },
        { "\x1b[",                    9, 2,  "the snapshot's end is always a boundary" },
        { "ab\x1b",                   2, 2,  "an ESC that ends the bytes is not cut from what follows" },
        { "a\x80\x80" "b",             2, 2,  "a stray continuation byte is a unit of its own" },
        { "a\xc3z",                   2, 2,  "a lead byte whose run is cut short is one byte" },
        { "ab\x1b]0;t",               3, 2,  "an unterminated OSC is not cut into" },
        { "\x1b]0;t",                 2, 5,  "an unterminated OSC runs to the end" },
        { "ab\x1b(",                  3, 2,  "an nF escape with no final is not cut into" },
        { "\x1b(",                    1, 2,  "an nF escape with no final runs to the end" },
        { "ab\x1b[12",                3, 2,  "an unterminated CSI is not cut into" },
        { "\x1b[12",                  2, 4,  "an unterminated CSI runs to the end" },
    };

    for (size_t i = 0; i < sizeof(c) / sizeof(c[0]); i++) {
        char   name[160];
        size_t got = axl_console_share_piece_end(c[i].bytes, axl_strlen(c[i].bytes), c[i].max);

        axl_snprintf(name, sizeof(name), "console-share piece_end: %s (%zu bytes, max %zu: "
                     "want %zu, got %zu)", c[i].what, axl_strlen(c[i].bytes), c[i].max,
                     c[i].want, got);
        test_check(got == c[i].want, name);
    }
}

/* A writer that records each piece, separated by '|'. */
typedef struct {
    char   got[128];
    size_t n;
} PieceLog;

static AxlConsoleShareWr
piece_write(const char *bytes, size_t len, void *ud)
{
    PieceLog *l = (PieceLog *)ud;

    if (l->n + len + 2 >= sizeof(l->got)) {
        return AXL_CONSOLE_SHARE_WR_FAILED;
    }
    axl_memcpy(l->got + l->n, bytes, len);
    l->n += len;
    l->got[l->n++] = '|';
    l->got[l->n]   = '\0';
    return AXL_CONSOLE_SHARE_WR_OK;
}

static void
test_repaint_boundaries(void)
{
    AxlConsoleShareRepaint r   = {0};
    PieceLog               log = {0};
    const char            *s   = "a\xc3\xa9\x1b[1mbc";   /* a, e-acute, CSI, b, c: 9 bytes */

    axl_console_share_repaint_begin(&r, 9, 1);
    test_check(axl_console_share_repaint_drain(&r, s, 1, 4, piece_write, &log)
                   == AXL_CONSOLE_SHARE_RP_REJOIN
               && axl_strcmp(log.got, "a\xc3\xa9|\x1b[1m|bc|") == 0,
               "console-share repaint: pieces of 4 end only between whole characters and sequences");
}

static void
test_deferral(void)
{
    test_check(axl_console_share_snapshot_allowed(0), "console-share defer: a snapshot is allowed with no op in flight");
    test_check(!axl_console_share_snapshot_allowed(1), "console-share defer: refused with one op in flight");
    test_check(!axl_console_share_snapshot_allowed(3), "console-share defer: refused with nested ops in flight");
}

/* ---- fan-out ------------------------------------------------------------- */

/* A channel as AxlSsh queues it: each write is all or nothing against a
   queue limit, and the client reads (drains) the queue at its own pace. What
   the client has received, in order, is the stream it renders. */
typedef struct {
    char          got[256];   ///< every byte ever accepted, in order
    size_t        n;
    size_t        queued;     ///< accepted but not yet read by the client
    size_t        cap;        ///< the channel's queue limit
    int           calls;
    AxlConsoleShareWr  force;      ///< answer every write with this, unless OK
} FanChan;

static AxlConsoleShareWr
fan_chan_write(const char *bytes, size_t len, void *ud)
{
    FanChan *c = (FanChan *)ud;

    c->calls++;
    if (c->force != AXL_CONSOLE_SHARE_WR_OK) {
        return c->force;
    }
    if (c->queued + len > c->cap || c->n + len >= sizeof(c->got)) {
        return AXL_CONSOLE_SHARE_WR_BUSY;
    }
    axl_memcpy(c->got + c->n, bytes, len);
    c->n += len;
    c->got[c->n] = '\0';
    c->queued += len;
    return AXL_CONSOLE_SHARE_WR_OK;
}

/* The goodbye's bytes: a scroll region set for a larger terminal is reset
   with the cursor saved and restored around it (DECSTBM homes the cursor, so
   the line would land on row 2 over the console's text), and the line
   erases to its end so no old text trails it. */
static void
test_goodbye_text(void)
{
    /* The two lines sshd frames: SSHD_STOPPED_TEXT and
       sshd_bind_goodbye(SSHD_REL_RELEASED) (tools/sshd-bind.h). */
    static const char stopped[]  = "[sshd] stopped";
    static const char released[] = "[sshd] the UEFI Shell exited; console released";
    char   buf[160];
    size_t n;

    n = axl_console_share_farewell_text(buf, sizeof(buf), true, stopped);
    test_check(axl_strcmp(buf, "\x1b" "7" "\x1b[r" "\x1b" "8"
                               "\r\n[sshd] stopped\x1b[K\r\n") == 0
                   && n == axl_strlen(buf),
               "console-share goodbye: a region is reset with the cursor kept, then the line");
    n = axl_console_share_farewell_text(buf, sizeof(buf), false, stopped);
    test_check(axl_strcmp(buf, "\r\n[sshd] stopped\x1b[K\r\n") == 0 && n == 21,
               "console-share goodbye: no region, the line alone, erased to its end");
    n = axl_console_share_farewell_text(buf, sizeof(buf), true, released);
    test_check(axl_strcmp(buf, "\x1b" "7" "\x1b[r" "\x1b" "8"
                               "\r\n[sshd] the UEFI Shell exited; console released"
                               "\x1b[K\r\n") == 0,
               "console-share goodbye: the Shell-exit line, region reset");
    /* "\r\n[sshd] stopped\x1b[K\r\n" is 21 bytes: 22 fits it with its NUL. */
    n = axl_console_share_farewell_text(buf, 22, false, stopped);
    test_check(n == 21 && axl_strcmp(buf, "\r\n[sshd] stopped\x1b[K\r\n") == 0,
               "console-share goodbye: an exact fit is written");
    n = axl_console_share_farewell_text(buf, 21, false, stopped);
    test_check(n == 0 && buf[0] == '\0',
               "console-share goodbye: one byte short writes nothing, never a cut sequence");
}

static void
test_fan_write(void)
{
    /* Three flushes, each a run of whole escape sequences and characters. */
    static const char f1[] = "\x1b[1;31mAB\x1b[0m";          /* 15 bytes */
    static const char f2[] = "\x1b[2;5HCD\x1b[7mEF\x1b[0m";  /* 20 bytes */
    static const char f3[] = "\x1b[3;1HGH";                  /* 9 bytes  */
    FanChan c = { .cap = 24 };

    test_check(axl_console_share_fan_write(f1, sizeof(f1) - 1, 24, fan_chan_write, &c) == AXL_CONSOLE_SHARE_FAN_SENT
               && c.calls == 1,
               "console-share fan: a flush that fits is sent in ONE write");
    /* The client has read nothing: 15 queued, the next flush needs 20 of 24. */
    test_check(axl_console_share_fan_write(f2, sizeof(f2) - 1, 24, fan_chan_write, &c) == AXL_CONSOLE_SHARE_FAN_BEHIND,
               "console-share fan: a flush the queue cannot take is BEHIND");
    test_check(axl_strcmp(c.got, f1) == 0,
               "console-share fan: the refused flush queued no part of itself");
    c.queued = 0;   /* the client catches up */
    test_check(axl_console_share_fan_write(f3, sizeof(f3) - 1, 24, fan_chan_write, &c) == AXL_CONSOLE_SHARE_FAN_SENT,
               "console-share fan: after the client drains, the next flush is sent");
    {
        char want[64];
        axl_snprintf(want, sizeof(want), "%s%s", f1, f3);
        test_check(axl_strcmp(c.got, want) == 0,
                   "console-share fan: the stream holds only whole flushes (no torn sequence)");
    }

    /* Longer than the limit: never attempted. */
    c = (FanChan){ .cap = 24 };
    test_check(axl_console_share_fan_write(f2, sizeof(f2) - 1, 16, fan_chan_write, &c) == AXL_CONSOLE_SHARE_FAN_TOO_BIG
               && c.calls == 0 && c.n == 0,
               "console-share fan: a flush over the limit is TOO_BIG and writes nothing");
    test_check(axl_console_share_fan_write(f1, sizeof(f1) - 1, sizeof(f1) - 1, fan_chan_write, &c)
               == AXL_CONSOLE_SHARE_FAN_SENT,
               "console-share fan: a flush exactly at the limit is sent");
    c = (FanChan){ .cap = 24 };
    test_check(axl_console_share_fan_write(NULL, 0, 24, fan_chan_write, &c) == AXL_CONSOLE_SHARE_FAN_SENT
               && c.calls == 0,
               "console-share fan: an empty flush writes nothing");

    c = (FanChan){ .cap = 24, .force = AXL_CONSOLE_SHARE_WR_FAILED };
    test_check(axl_console_share_fan_write(f1, sizeof(f1) - 1, 24, fan_chan_write, &c) == AXL_CONSOLE_SHARE_FAN_FAILED,
               "console-share fan: a refusal for good is FAILED");
    c = (FanChan){ .cap = 24, .force = AXL_CONSOLE_SHARE_WR_GONE };
    test_check(axl_console_share_fan_write(f1, sizeof(f1) - 1, 24, fan_chan_write, &c) == AXL_CONSOLE_SHARE_FAN_GONE,
               "console-share fan: an already-closed channel is GONE");

    test_check(axl_console_share_close_on(AXL_CONSOLE_SHARE_WR_FAILED),
               "console-share close-on: a refusal for good closes the channel");
    test_check(!axl_console_share_close_on(AXL_CONSOLE_SHARE_WR_BUSY) && !axl_console_share_close_on(AXL_CONSOLE_SHARE_WR_GONE)
               && !axl_console_share_close_on(AXL_CONSOLE_SHARE_WR_OK),
               "console-share close-on: BUSY, GONE and OK do not");
}

/* ---- pending input --------------------------------------------------------- */

/* A taker that takes at most `budget` bytes in all, recording what it took. */
typedef struct {
    Rec    rec;
    size_t budget;
    bool   ctrl_refuse;
} Taker;

static size_t
taker_take(AxlConsoleShareInKind kind, const char *bytes, size_t len, void *ud)
{
    Taker *t = (Taker *)ud;

    if (kind == AXL_CONSOLE_SHARE_IN_CTRL && t->ctrl_refuse) {
        return 0;
    }
    size_t n = len < t->budget ? len : t->budget;
    if (n > 0) {
        rec_emit(kind, bytes, n, &t->rec);
    }
    t->budget -= n;
    return n;
}

static void
test_pend(void)
{
    static char big[40000];
    Taker    t    = { .budget = 1000 };
    AxlConsoleSharePend pend = {0};

    /* A session that never pastes costs a few words, not the queue: the
       buffer arrives with the first run that has to wait. */
    test_check(sizeof(AxlConsoleSharePend) <= 64,
               "console-share pend: an unused queue is small (the buffer is not embedded)");
    test_check(axl_console_share_pend_empty(&pend), "console-share pend: starts empty");
    test_check(axl_console_share_pend_drain(&pend, taker_take, &t) && pend.buf == NULL,
               "console-share pend: draining an empty queue allocates nothing");
    axl_mem_fail_next_alloc(1);
    test_check(!axl_console_share_pend_push(&pend, AXL_CONSOLE_SHARE_IN_TEXT, "abc", 3) && pend.dropped == 3
                   && axl_console_share_pend_empty(&pend),
               "console-share pend: a push that cannot allocate the queue is refused and "
               "counted");
    pend.dropped = 0;
    test_check(axl_console_share_pend_push(&pend, AXL_CONSOLE_SHARE_IN_TEXT, "abc", 3)
               && axl_console_share_pend_push(&pend, AXL_CONSOLE_SHARE_IN_CTRL, "c", 1)
               && axl_console_share_pend_push(&pend, AXL_CONSOLE_SHARE_IN_TEXT, "\x1b[", 2)
               && axl_console_share_pend_push(&pend, AXL_CONSOLE_SHARE_IN_TEXT, "A", 1),
               "console-share pend: runs queue");
    test_check(!axl_console_share_pend_empty(&pend), "console-share pend: not empty once queued");
    test_check(axl_console_share_pend_drain(&pend, taker_take, &t) && axl_console_share_pend_empty(&pend),
               "console-share pend: a drain with room empties it");
    expect(&t.rec, "T\"abc\" Cc T\"\\x1b[\" T\"A\"",
           "console-share pend: runs come back in order, each on its own -- a timed-out "
           "prefix is never glued to the next run");

    /* Taken part-way: the rest stays, and comes back next time. */
    t = (Taker){ .budget = 2 };
    axl_console_share_pend_push(&pend, AXL_CONSOLE_SHARE_IN_TEXT, "abcd", 4);
    axl_console_share_pend_push(&pend, AXL_CONSOLE_SHARE_IN_TEXT, "ef", 2);
    test_check(!axl_console_share_pend_drain(&pend, taker_take, &t),
               "console-share pend: a drain the taker stops is not empty");
    t.budget = 1000;
    test_check(axl_console_share_pend_drain(&pend, taker_take, &t),
               "console-share pend: the next drain finishes it");
    expect(&t.rec, "T\"ab\" T\"cd\" T\"ef\"",
           "console-share pend: a run taken part-way resumes where it stopped");

    /* A CTRL key is all or nothing, and order holds behind it. */
    t = (Taker){ .budget = 1000, .ctrl_refuse = true };
    axl_console_share_pend_push(&pend, AXL_CONSOLE_SHARE_IN_CTRL, "c", 1);
    axl_console_share_pend_push(&pend, AXL_CONSOLE_SHARE_IN_TEXT, "x", 1);
    test_check(!axl_console_share_pend_drain(&pend, taker_take, &t) && t.rec.n == 0,
               "console-share pend: a refused CTRL key holds everything behind it");
    t.ctrl_refuse = false;
    test_check(axl_console_share_pend_drain(&pend, taker_take, &t), "console-share pend: then it goes");
    expect(&t.rec, "Cc T\"x\"", "console-share pend: the CTRL key, then the text");

    /* Bounded, all or nothing per run. */
    axl_memset(big, 'p', sizeof(big));
    test_check(axl_console_share_pend_push(&pend, AXL_CONSOLE_SHARE_IN_TEXT, big, sizeof(big)),
               "console-share pend: a 40000-byte paste is held");
    test_check(!axl_console_share_pend_push(&pend, AXL_CONSOLE_SHARE_IN_TEXT, big, 30000)
               && pend.dropped == 30000,
               "console-share pend: a run that does not fit whole is refused and counted");
    test_check(!axl_console_share_pend_push(&pend, AXL_CONSOLE_SHARE_IN_TEXT, big, 0)
               && !axl_console_share_pend_push(&pend, AXL_CONSOLE_SHARE_IN_TEXT, big, 65536),
               "console-share pend: an empty run or one over 65535 bytes is refused");
    /* 30000 taken from the front: 10000 left, so 30000 more now fits only if
       the freed front is reused. */
    t = (Taker){ .budget = 30000 };
    axl_console_share_pend_drain(&pend, taker_take, &t);
    test_check(axl_console_share_pend_push(&pend, AXL_CONSOLE_SHARE_IN_TEXT, "TAIL", 4)
               && axl_console_share_pend_push(&pend, AXL_CONSOLE_SHARE_IN_TEXT, big, 30000)
               && axl_console_share_pend_push(&pend, AXL_CONSOLE_SHARE_IN_TEXT, big, 25000),
               "console-share pend: space freed at the front is reused");
    t = (Taker){ .budget = 100000 };
    test_check(axl_console_share_pend_drain(&pend, taker_take, &t) && t.budget == 100000 - 65004,
               "console-share pend: every queued byte comes back exactly once");

    test_check(pend.buf != NULL, "console-share pend: the buffer was allocated by a push");
    axl_console_share_pend_free(&pend);
    test_check(pend.buf == NULL && axl_console_share_pend_empty(&pend),
               "console-share pend: free releases it and leaves an empty queue");
    axl_console_share_pend_free(&pend);   /* twice is harmless; the leak gate sees the rest */
}

/* A console ring the guest reads by hand: text adds unread keys, an ordered
   control key goes in only once the guest has read them (axl_console_share_ctrl_may_enter). */
typedef struct {
    Rec    rec;
    size_t unread;
} Ring;

static size_t
ring_take(AxlConsoleShareInKind kind, const char *bytes, size_t len, void *ud)
{
    Ring *r = (Ring *)ud;

    if (kind == AXL_CONSOLE_SHARE_IN_CTRL && !axl_console_share_ctrl_may_enter(bytes[0], r->unread)) {
        return 0;
    }
    rec_emit(kind, bytes, len, &r->rec);
    r->unread += kind == AXL_CONSOLE_SHARE_IN_CTRL ? 1 : len;
    return len;
}

/* 'echo abcdef' + ^S in one write: the ^S waits for the guest to read the
   text, so its notify (the Shell's halt) acts after it, not inside it. */
static void
test_ctrl_waits_for_reads(void)
{
    Ring     ring = {0};
    AxlConsoleSharePend pend = {0};

    for (int l = 'a'; l <= 'z'; l++) {
        bool ok = axl_console_share_ctrl_may_enter((char)l, 0)
                  && axl_console_share_ctrl_may_enter((char)l, 5) == (l == 'c');
        if (!ok) {
            axl_printf("  Ctrl-%c\n", l);
            test_fail("console-share ctrl: every key may enter an empty ring; with unread "
                      "keys, only Ctrl-C");
            break;
        }
        if (l == 'z') {
            test_pass("console-share ctrl: every key may enter an empty ring; with unread "
                      "keys, only Ctrl-C");
        }
    }
    test_check(axl_console_share_input_route(&pend, AXL_CONSOLE_SHARE_IN_TEXT, "echo abcdef", 11, ring_take, &ring)
                   && axl_console_share_input_route(&pend, AXL_CONSOLE_SHARE_IN_CTRL, "s", 1, ring_take, &ring),
               "console-share ctrl: text then ^S route without a drop");
    expect(&ring.rec, "T\"echo abcdef\"",
           "console-share ctrl: the ^S is held while the text is unread");
    test_check(!axl_console_share_pend_empty(&pend), "console-share ctrl: it waits in the queue");
    ring.unread = 3;   /* the guest has read some, not all */
    axl_console_share_pend_drain(&pend, ring_take, &ring);
    expect(&ring.rec, "T\"echo abcdef\"",
           "console-share ctrl: still held while any key is unread");
    test_check(axl_console_share_input_route(&pend, AXL_CONSOLE_SHARE_IN_TEXT, "x", 1, ring_take, &ring),
               "console-share ctrl: text typed after the ^S queues behind it");
    test_check(axl_console_share_input_route(&pend, AXL_CONSOLE_SHARE_IN_CTRL, "c", 1, ring_take, &ring),
               "console-share ctrl: a Ctrl-C goes ahead");
    expect(&ring.rec, "T\"echo abcdef\" Cc",
           "console-share ctrl: Ctrl-C overtakes the held ^S at once");
    ring.unread = 0;   /* the guest has read everything */
    axl_console_share_pend_drain(&pend, ring_take, &ring);
    expect(&ring.rec, "T\"echo abcdef\" Cc Cs T\"x\"",
           "console-share ctrl: then the ^S goes in, and the text typed after it");
    test_check(axl_console_share_pend_empty(&pend), "console-share ctrl: nothing is left waiting");
    axl_console_share_pend_free(&pend);
}

/* Only Ctrl-C overtakes: a paste into a reader followed by ^Q stays in
   order, so an editor's ^Q acts after the text, not part-way through it. */
static void
test_route(void)
{
    Taker    t    = { .budget = 5 };
    AxlConsoleSharePend pend = {0};

    for (int l = 'a'; l <= 'z'; l++) {
        if (axl_console_share_ctrl_bypasses((char)l) != (l == 'c')) {
            axl_printf("  Ctrl-%c\n", l);
            test_fail("console-share route: only Ctrl-C bypasses the queue");
            break;
        }
        if (l == 'z') {
            test_pass("console-share route: only Ctrl-C bypasses the queue");
        }
    }

    /* The ring takes five keys; the rest of the paste waits. */
    test_check(axl_console_share_input_route(&pend, AXL_CONSOLE_SHARE_IN_TEXT, "abcdefgh", 8, taker_take, &t)
                   && !axl_console_share_pend_empty(&pend),
               "console-share route: a paste the console cannot take whole waits");
    t.budget = 100;
    test_check(axl_console_share_input_route(&pend, AXL_CONSOLE_SHARE_IN_CTRL, "q", 1, taker_take, &t),
               "console-share route: a ^Q behind it is queued");
    expect(&t.rec, "T\"abcde\"",
           "console-share route: a ^Q is not offered while a paste waits, room or not");
    t.ctrl_refuse = true;
    test_check(axl_console_share_input_route(&pend, AXL_CONSOLE_SHARE_IN_CTRL, "c", 1, taker_take, &t),
               "console-share route: a refused Ctrl-C is not an error");
    t.ctrl_refuse = false;
    test_check(axl_console_share_input_route(&pend, AXL_CONSOLE_SHARE_IN_CTRL, "c", 1, taker_take, &t),
               "console-share route: a Ctrl-C is routed");
    expect(&t.rec, "T\"abcde\" Cc",
           "console-share route: Ctrl-C goes at once, ahead of the paste, and a refused one "
           "is never queued to be offered again");
    test_check(axl_console_share_pend_drain(&pend, taker_take, &t),
               "console-share route: the queue drains");
    expect(&t.rec, "T\"abcde\" Cc T\"fgh\" Cq",
           "console-share route: the paste's rest, then the ^Q -- in the order typed");

    /* With nothing pending an ordered control key goes at once; refused, it
       waits and keeps the text behind it waiting. */
    t = (Taker){ .budget = 100, .ctrl_refuse = true };
    test_check(axl_console_share_input_route(&pend, AXL_CONSOLE_SHARE_IN_CTRL, "s", 1, taker_take, &t)
                   && axl_console_share_input_route(&pend, AXL_CONSOLE_SHARE_IN_TEXT, "x", 1, taker_take, &t)
                   && t.rec.n == 0 && !axl_console_share_pend_empty(&pend),
               "console-share route: a refused ^S waits, and the text typed after it too");
    t.ctrl_refuse = false;
    test_check(axl_console_share_pend_drain(&pend, taker_take, &t), "console-share route: then both go");
    expect(&t.rec, "Cs T\"x\"", "console-share route: the ^S, then the text");
    axl_console_share_pend_free(&pend);
}


/* The take-over's release, across a stuck uninstall: the handle is kept, and
   a later attempt can still succeed. */
static void
test_con_drop(void)
{
    AxlConsoleShareCon c = AXL_CONSOLE_SHARE_CON_TAKEN;

    test_check(axl_console_share_con_drop(&c, AXL_BUSY) == AXL_CONSOLE_SHARE_REL_RETRY && c == AXL_CONSOLE_SHARE_CON_TAKEN,
               "console-share con: a busy device changes nothing");
    test_check(axl_console_share_con_drop(&c, AXL_ERR) == AXL_CONSOLE_SHARE_REL_STUCK && c == AXL_CONSOLE_SHARE_CON_STUCK,
               "console-share con: a failed uninstall is stuck and keeps the handle");
    /* `sshd stop`: the next attempt runs on the kept handle, and fails. */
    test_check(axl_console_share_con_drop(&c, AXL_ERR) == AXL_CONSOLE_SHARE_REL_STUCK && c == AXL_CONSOLE_SHARE_CON_STUCK,
               "console-share con: a stop whose uninstall fails again is refused, still stuck");
    test_check(axl_console_share_con_drop(&c, AXL_BUSY) == AXL_CONSOLE_SHARE_REL_RETRY && c == AXL_CONSOLE_SHARE_CON_STUCK,
               "console-share con: a busy retry leaves it stuck (not taken)");
    test_check(axl_console_share_con_drop(&c, AXL_OK) == AXL_CONSOLE_SHARE_REL_RELEASED && c == AXL_CONSOLE_SHARE_CON_NONE,
               "console-share con: a retry that succeeds gives the console back");
}

static void
test_ratelimit(void)
{
    AxlConsoleShareRateLimit r = {0};
    uint32_t      n = 99;

    test_check(axl_console_share_ratelimit(&r, 5000, 1000, &n) && n == 0,
               "console-share ratelimit: the first event logs");
    test_check(!axl_console_share_ratelimit(&r, 5100, 1000, &n) && !axl_console_share_ratelimit(&r, 5999, 1000, &n),
               "console-share ratelimit: events within the period are held back");
    test_check(axl_console_share_ratelimit(&r, 6000, 1000, &n) && n == 2,
               "console-share ratelimit: the next line carries the count held back");
    test_check(!axl_console_share_ratelimit(&r, 6001, 1000, NULL),
               "console-share ratelimit: and the period restarts from it");
    test_check(axl_console_share_ratelimit(&r, 7001, 1000, &n) && n == 1,
               "console-share ratelimit: a NULL count still counts");
}

/* A terminal of another size than the console. The console is never
   reshaped (other sessions and the local screen share it): a larger terminal
   is confined to the console's rows by a scroll region, a smaller one is held
   behind a notice until it grows. No pty, or a pty that gives no size (ssh -tt
   with a pipe for stdin sends 0x0), is taken as the console's size. */
static void
test_fit(void)
{
    test_check(axl_console_share_fit(100, 31, 0, 0) == AXL_CONSOLE_SHARE_FIT_EXACT, "console-share fit: no size -> exact");
    test_check(axl_console_share_fit(100, 31, 100, 31) == AXL_CONSOLE_SHARE_FIT_EXACT, "console-share fit: same size");
    test_check(axl_console_share_fit(100, 31, 120, 40) == AXL_CONSOLE_SHARE_FIT_LARGER, "console-share fit: larger");
    test_check(axl_console_share_fit(100, 31, 100, 40) == AXL_CONSOLE_SHARE_FIT_LARGER, "console-share fit: taller only");
    test_check(axl_console_share_fit(100, 31, 120, 31) == AXL_CONSOLE_SHARE_FIT_LARGER, "console-share fit: wider only");
    test_check(axl_console_share_fit(100, 31, 80, 24) == AXL_CONSOLE_SHARE_FIT_SMALLER, "console-share fit: smaller");
    test_check(axl_console_share_fit(100, 31, 120, 24) == AXL_CONSOLE_SHARE_FIT_SMALLER,
               "console-share fit: wider but shorter is smaller");
    test_check(axl_console_share_fit(100, 31, 99, 40) == AXL_CONSOLE_SHARE_FIT_SMALLER,
               "console-share fit: one column short is smaller");

    char   buf[256];
    size_t n = axl_console_share_fit_prefix(buf, sizeof(buf), AXL_CONSOLE_SHARE_FIT_LARGER, 31, false);
    test_check(n == 7 && axl_strcmp(buf, "\x1b[1;31r") == 0,
               "console-share fit: a larger terminal scrolls in the console's rows");
    n = axl_console_share_fit_prefix(buf, sizeof(buf), AXL_CONSOLE_SHARE_FIT_EXACT, 31, true);
    test_check(n == 3 && axl_strcmp(buf, "\x1b[r") == 0,
               "console-share fit: back to the console's size resets the region");
    n = axl_console_share_fit_prefix(buf, sizeof(buf), AXL_CONSOLE_SHARE_FIT_EXACT, 31, false);
    test_check(n == 0 && buf[0] == '\0', "console-share fit: same size, no region: nothing");
    n = axl_console_share_fit_prefix(buf, 4, AXL_CONSOLE_SHARE_FIT_LARGER, 31, false);
    test_check(n == 0, "console-share fit: a buffer too small writes nothing");

    n = axl_console_share_held_notice(buf, sizeof(buf), "sshd", false, 100, 31, 80, 24);
    test_check(n > 0 && axl_strcmp(buf,
                   "\x1b[r\x1b[m\x1b[2J\x1b[H"
                   "[sshd] this terminal is 80x24; the console is 100x31.\r\n"
                   "[sshd] enlarge it to at least 100x31 to see the console.\r\n"
                   "[sshd] what you type still reaches the console.\r\n") == 0,
               "console-share fit: the held notice, exactly");
    test_check(n == axl_strlen(buf), "console-share fit: the notice's length");
    test_check(axl_console_share_held_notice(buf, 40, "sshd", false, 100, 31, 80, 24) == 0,
               "console-share fit: a notice that does not fit is not written");

    /* A view-only session is not told its typing reaches the console. */
    n = axl_console_share_held_notice(buf, sizeof(buf), "web", true, 100, 31, 80, 24);
    test_check(n > 0 && axl_strcmp(buf,
                   "\x1b[r\x1b[m\x1b[2J\x1b[H"
                   "[web] this terminal is 80x24; the console is 100x31.\r\n"
                   "[web] enlarge it to at least 100x31 to see the console.\r\n") == 0,
               "console-share fit: a view-only session's notice has no typing line");

    /* The name is cut at 32 bytes, so no name can make the notice too long
       for the share's buffer. */
    n = axl_console_share_held_notice(buf, sizeof(buf),
                                      "0123456789012345678901234567890123456789", true,
                                      100, 31, 80, 24);
    test_check(n > 0 && axl_strcmp(buf,
                   "\x1b[r\x1b[m\x1b[2J\x1b[H"
                   "[01234567890123456789012345678901] this terminal is 80x24; the console is 100x31.\r\n"
                   "[01234567890123456789012345678901] enlarge it to at least 100x31 to see the console.\r\n") == 0,
               "console-share fit: a name longer than 32 bytes is cut to 32");

    /* ...and never inside a UTF-8 character: the notice is one write, which
       a WebSocket TEXT transport sends as one message. "a" and 20 e-acute
       is 41 bytes; 32 would end inside the 16th e-acute, so 31 are kept. */
    n = axl_console_share_held_notice(buf, sizeof(buf),
                                      "a\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9"
                                      "\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9"
                                      "\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9"
                                      "\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9", true,
                                      100, 31, 80, 24);
    test_check(n > 0 && axl_strcmp(buf,
                   "\x1b[r\x1b[m\x1b[2J\x1b[H"
                   "[a\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9"
                   "\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9] this terminal is "
                   "80x24; the console is 100x31.\r\n"
                   "[a\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9"
                   "\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9] enlarge it to at "
                   "least 100x31 to see the console.\r\n") == 0,
               "console-share fit: a non-ASCII name is cut between whole characters");
}

static int
test_console_share_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;

    test_print_header("ConsoleShare");

    test_plain_text();
    test_escape_sequences();
    test_hold_is_observable();
    test_discard();
    test_utf8_validity();
    test_esc_timeout();
    test_utf8();
    test_enter();
    test_control_keys();
    test_paste_lf_is_enter();
    test_esc_alone_then_letter();
    test_input_isolation();
    test_sessions();
    test_session_input_state();
    test_repaint();
    test_piece_end();
    test_repaint_boundaries();
    test_deferral();
    test_fan_write();
    test_goodbye_text();
    test_pend();
    test_route();
    test_ctrl_waits_for_reads();
    test_con_drop();
    test_ratelimit();
    test_fit();

    return test_print_results();
}

AXL_APP(test_console_share_main)
