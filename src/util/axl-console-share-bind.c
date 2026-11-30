/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/**
 * @file axl-console-share-bind.c
 * @brief The pure half of AxlConsoleShare; see axl-console-share-internal.h.
 */

#include "axl-console-share-internal.h"

#include <axl.h>

#define ESC_BYTE    0x1b
#define OUT_CAP     128

/** A pending-input record's header: kind (1 byte), length (2, little-endian). */
#define PEND_HDR       3u
/** The longest run one record can hold. */
#define PEND_RUN_MAX   0xFFFFu

/* Where the reassembler collects the text run it is building.  Flushed when
   full, but only ever BETWEEN units (a whole sequence or character), so no
   emitted run splits one. */
typedef struct {
    char                   buf[OUT_CAP];
    size_t                 n;
    AxlConsoleShareInEmit  emit;
    void                  *ud;
    bool                   esc_carried;   /* the held ESC came in an earlier packet */
    bool                   esc_esc;       /* an ESC was just released by a second ESC in this packet */
} Out;

static void out_flush(Out *o);
static void out_text(Out *o, const uint8_t *bytes, size_t len);
static void out_ctrl(Out *o, char letter);
static bool is_ctrl_key(uint8_t b);
static bool held_expired(const AxlConsoleShareInput *in, uint64_t now_ms);
static void resolve_expired(AxlConsoleShareInput *in, uint64_t now_ms, Out *o);
static void step(AxlConsoleShareInput *in, uint8_t b, uint64_t now_ms, Out *o);
static void begin_unit(AxlConsoleShareInput *in, uint8_t b, uint64_t now_ms, Out *o);
static bool continue_held(AxlConsoleShareInput *in, uint8_t b, uint64_t now_ms, Out *o);
static void hold(AxlConsoleShareInput *in, uint8_t b, uint64_t now_ms);
static size_t utf8_len(uint8_t lead);
static bool utf8_cont_ok(uint8_t lead, size_t have, uint8_t b);
static AxlConsoleShareSlot *slot_for(AxlConsoleShareTable *t, void *chan);
static size_t put_all(char *buf, size_t cap, int n);
static size_t unit_end(const uint8_t *b, size_t len, size_t i);
static size_t pend_rec_len(const AxlConsoleSharePend *p, size_t at);
static void pend_put_hdr(AxlConsoleSharePend *p, size_t at, uint8_t kind, size_t len);
static size_t label_cut(const char *s, size_t max);

/* ---- output ---------------------------------------------------------------- */

static void
out_flush(Out *o)
{
    if (o->n > 0) {
        o->emit(AXL_CONSOLE_SHARE_IN_TEXT, o->buf, o->n, o->ud);
        o->n = 0;
    }
}

static void
out_text(Out *o, const uint8_t *bytes, size_t len)
{
    if (o->n + len > OUT_CAP) {
        out_flush(o);
    }
    axl_memcpy(o->buf + o->n, bytes, len);
    o->n += len;
}

static void
out_ctrl(Out *o, char letter)
{
    out_flush(o);
    o->emit(AXL_CONSOLE_SHARE_IN_CTRL, &letter, 1, o->ud);
}

/* ---- input ----------------------------------------------------------------- */

/* A byte that is a control key of its own (AXL_CONSOLE_SHARE_IN_CTRL): 0x01..0x1a other
   than BS, TAB, LF and CR, which are keys the Shell reads as text. */
static bool
is_ctrl_key(uint8_t b)
{
    return b >= 0x01 && b <= 0x1a && b != 0x08 && b != 0x09 && b != '\n' && b != '\r';
}

static bool
held_expired(const AxlConsoleShareInput *in, uint64_t now_ms)
{
    return now_ms < in->pend_since_ms
        || now_ms - in->pend_since_ms >= AXL_CONSOLE_SHARE_ESC_TIMEOUT_MS;
}

/* Give up on whatever has waited too long.  The released bytes are a run of
   their own: a stale ESC glued to a later '[' would be read back as a
   sequence. */
static void
resolve_expired(AxlConsoleShareInput *in, uint64_t now_ms, Out *o)
{
    if ((in->npend == 0 && !in->discarding && !in->last_cr)
        || !held_expired(in, now_ms)) {
        return;
    }
    if (in->npend > 0 && in->pend[0] == ESC_BYTE) {
        out_text(o, in->pend, in->npend);
        out_flush(o);
    }
    in->npend      = 0;
    in->discarding = false;
    in->last_cr    = false;
}

static void
hold(AxlConsoleShareInput *in, uint8_t b, uint64_t now_ms)
{
    in->pend[in->npend++] = b;
    in->pend_since_ms     = now_ms;
}

static size_t
utf8_len(uint8_t lead)
{
    if (lead >= 0xf0) {
        return 4;
    }
    return lead >= 0xe0 ? 3 : 2;
}

static bool
utf8_cont_ok(uint8_t lead, size_t have, uint8_t b)
{
    uint8_t lo = 0x80;
    uint8_t hi = 0xbf;

    if (have == 1) {
        if (lead == 0xe0) {
            lo = 0xa0;
        } else if (lead == 0xed) {
            hi = 0x9f;
        } else if (lead == 0xf0) {
            lo = 0x90;
        } else if (lead == 0xf4) {
            hi = 0x8f;
        }
    }
    return b >= lo && b <= hi;
}

/* Feed b to the unit being held.  Returns true if b was consumed; false if
   the held bytes were abandoned and b must be processed afresh. */
static bool
continue_held(AxlConsoleShareInput *in, uint8_t b, uint64_t now_ms, Out *o)
{
    if (in->pend[0] != ESC_BYTE) {
        /* A UTF-8 character: only a continuation byte extends it, and the
           second byte is narrowed after E0, ED, F0 and F4 so that overlong
           forms, surrogates and values past U+10FFFF never get through. */
        if (!utf8_cont_ok(in->pend[0], in->npend, b)) {
            in->npend = 0;
            return false;
        }
        hold(in, b, now_ms);
        if (in->npend == utf8_len(in->pend[0])) {
            out_text(o, in->pend, in->npend);
            in->npend = 0;
        }
        return true;
    }

    if (in->npend == 1) {
        /* An Alt chord is ESC and its key in ONE write, as a terminal sends
           it; an ESC from an earlier packet is a bare Esc and its own run,
           whatever follows it (so a Ctrl-C typed after Esc is still the
           break, and Esc then x is two keys, as at a USB keyboard).  Only a
           sequence ('[' or 'O') may span packets. */
        if (o->esc_carried && b != '[' && b != 'O') {
            out_text(o, in->pend, 1);
            out_flush(o);
            in->npend = 0;
            return false;
        }
        if (is_ctrl_key(b)) {
            /* ESC and a control key: one Alt chord (Ctrl-Alt-X), never Esc
               and then a control key of its own. */
            uint8_t chord[2] = { ESC_BYTE, b };
            out_text(o, chord, 2);
            in->npend = 0;
            return true;
        }
        if (b == ESC_BYTE) {
            /* ESC ESC: Alt+Esc if the packet ends here (axl_console_share_input_feed
               releases the second ESC with it); otherwise the second ESC may
               start a sequence of its own (Esc, then an arrow). */
            o->esc_esc = true;
        }
        if (b != '[' && b != 'O') {
            /* ESC and any other byte coalesce in this run, where the decoder
               reads them as one Alt chord (Alt-x, Alt-Enter); b starts over. */
            out_text(o, in->pend, 1);
            in->npend = 0;
            return false;
        }
        hold(in, b, now_ms);
        return true;
    }

    if (in->pend[1] == 'O') {
        /* ESC O final */
        if (b < 0x20 || b > 0x7e) {
            out_text(o, in->pend, in->npend);
            out_flush(o);
            in->npend = 0;
            return false;
        }
        hold(in, b, now_ms);
        out_text(o, in->pend, in->npend);
        in->npend = 0;
        return true;
    }

    /* ESC [ params final: parameter and intermediate bytes are 0x20-0x3f,
       the final byte 0x40-0x7e. */
    if (b >= 0x20 && b <= 0x3f) {
        if (in->npend == AXL_CONSOLE_SHARE_INPUT_PEND_MAX) {
            in->npend         = 0;
            in->discarding    = true;
            in->ndiscard      = 1;
            in->pend_since_ms = now_ms;
        } else {
            hold(in, b, now_ms);
        }
        return true;
    }
    if (b >= 0x40 && b <= 0x7e) {
        hold(in, b, now_ms);
        out_text(o, in->pend, in->npend);
        in->npend = 0;
        return true;
    }
    out_text(o, in->pend, in->npend);
    out_flush(o);
    in->npend = 0;
    return false;
}

/* b is the first byte of a unit: nothing is held. */
static void
begin_unit(AxlConsoleShareInput *in, uint8_t b, uint64_t now_ms, Out *o)
{
    if (b == ESC_BYTE || (b >= 0xc2 && b <= 0xf4)) {
        hold(in, b, now_ms);
    } else if (b == '\r') {
        out_text(o, &b, 1);
        in->last_cr       = true;
        in->pend_since_ms = now_ms;
    } else if (b == '\n') {
        static const uint8_t cr = '\r';
        out_text(o, &cr, 1);
    } else if (b == 0x00 || b == 0x08 || b == 0x09 || b >= 0x1c) {
        if (b < 0x80) {
            out_text(o, &b, 1);
        }
        /* else a stray continuation or an invalid lead: dropped */
    } else {
        out_ctrl(o, (char)('a' + (b - 1)));   /* every byte left is_ctrl_key() */
    }
}

static void
step(AxlConsoleShareInput *in, uint8_t b, uint64_t now_ms, Out *o)
{
    bool was_cr = in->last_cr;
    in->last_cr = false;
    o->esc_esc  = false;

    if (in->discarding) {
        if (b >= 0x20 && b <= 0x3f) {
            /* The clock restarts per byte, as for a held sequence: it is the
               gap between bytes that says the sender has stopped.  The count
               bounds a sender that never does. */
            in->pend_since_ms = now_ms;
            if (++in->ndiscard >= AXL_CONSOLE_SHARE_DISCARD_MAX) {
                in->discarding = false;
            }
            return;
        }
        in->discarding = false;
        if (b >= 0x40 && b <= 0x7e) {
            return;
        }
    } else if (in->npend > 0 && continue_held(in, b, now_ms, o)) {
        return;
    }

    if (b == '\n' && was_cr) {
        return;
    }
    begin_unit(in, b, now_ms, o);
}

void
axl_console_share_input_feed(
    AxlConsoleShareInput  *in,
    const uint8_t         *buf,
    size_t                 len,
    uint64_t               now_ms,
    AxlConsoleShareInEmit  emit,
    void                  *ud)
{
    Out o = { .n = 0, .emit = emit, .ud = ud };

    resolve_expired(in, now_ms, &o);
    o.esc_carried = in->npend == 1 && in->pend[0] == ESC_BYTE;
    for (size_t i = 0; i < len; i++) {
        step(in, buf[i], now_ms, &o);
        o.esc_carried = false;
    }
    if (o.esc_esc && in->npend == 1 && in->pend[0] == ESC_BYTE) {
        out_text(&o, in->pend, 1);   /* ESC ESC ending the packet: Alt+Esc */
        in->npend = 0;
    }
    out_flush(&o);
}

void
axl_console_share_input_tick(
    AxlConsoleShareInput  *in,
    uint64_t               now_ms,
    AxlConsoleShareInEmit  emit,
    void                  *ud)
{
    Out o = { .n = 0, .emit = emit, .ud = ud };

    resolve_expired(in, now_ms, &o);
}

/* ---- sessions -------------------------------------------------------------- */

static AxlConsoleShareSlot *
slot_for(AxlConsoleShareTable *t, void *chan)
{
    for (size_t i = 0; i < AXL_CONSOLE_SHARE_SLOTS_MAX; i++) {
        if (t->slots[i].used && t->slots[i].chan == chan) {
            return &t->slots[i];
        }
    }
    return NULL;
}

AxlConsoleShareSlot *
axl_console_share_table_add(AxlConsoleShareTable *t, void *chan)
{
    if (chan == NULL || slot_for(t, chan) != NULL) {
        return NULL;
    }
    for (size_t i = 0; i < AXL_CONSOLE_SHARE_SLOTS_MAX; i++) {
        AxlConsoleShareSlot *s = &t->slots[i];
        if (!s->used) {
            axl_memset(s, 0, sizeof(*s));
            s->chan   = chan;
            s->behind = true;
            s->used   = true;
            s->seq    = t->next_seq++;
            return s;
        }
    }
    return NULL;
}

bool
axl_console_share_table_remove(AxlConsoleShareTable *t, void *chan)
{
    AxlConsoleShareSlot *s = slot_for(t, chan);
    if (s == NULL) {
        return false;
    }
    axl_memset(s, 0, sizeof(*s));
    return true;
}

AxlConsoleShareSlot *
axl_console_share_table_find(AxlConsoleShareTable *t, void *chan)
{
    return chan == NULL ? NULL : slot_for(t, chan);
}

bool
axl_console_share_table_mark_behind(AxlConsoleShareTable *t, void *chan)
{
    AxlConsoleShareSlot *s = axl_console_share_table_find(t, chan);
    if (s == NULL) {
        return false;
    }
    s->behind = true;
    return true;
}

bool
axl_console_share_table_clear_behind(AxlConsoleShareTable *t, void *chan)
{
    AxlConsoleShareSlot *s = axl_console_share_table_find(t, chan);
    if (s == NULL) {
        return false;
    }
    s->behind = false;
    return true;
}

void
axl_console_share_table_each(
    AxlConsoleShareTable  *t,
    AxlConsoleShareSel     sel,
    AxlConsoleShareSlotFn  fn,
    void                  *ud)
{
    /* Slots are reused, so array order is not admission order: walk by
       ascending seq.  `limit` fences out sessions added during the walk. */
    uint32_t limit = t->next_seq;
    uint32_t seq   = 0;
    bool     first = true;

    for (;;) {
        AxlConsoleShareSlot *next = NULL;
        for (size_t i = 0; i < AXL_CONSOLE_SHARE_SLOTS_MAX; i++) {
            AxlConsoleShareSlot *s = &t->slots[i];
            if (!s->used || s->seq >= limit || (!first && s->seq <= seq)) {
                continue;
            }
            if (next == NULL || s->seq < next->seq) {
                next = s;
            }
        }
        if (next == NULL) {
            return;
        }
        first = false;
        seq   = next->seq;
        if (sel == AXL_CONSOLE_SHARE_SEL_ANY
            || (sel == AXL_CONSOLE_SHARE_SEL_BEHIND) == next->behind) {
            fn(next, ud);
        }
    }
}

size_t
axl_console_share_table_count(const AxlConsoleShareTable *t)
{
    size_t n = 0;
    for (size_t i = 0; i < AXL_CONSOLE_SHARE_SLOTS_MAX; i++) {
        if (t->slots[i].used) {
            n++;
        }
    }
    return n;
}

bool
axl_console_share_snapshot_allowed(unsigned in_op)
{
    return in_op == 0;
}

void
axl_console_share_repaint_begin(AxlConsoleShareRepaint *r, size_t len, uint64_t gen)
{
    r->len    = len;
    r->off    = 0;
    r->gen    = gen;
    r->active = true;
}

/* Where one unit -- a UTF-8 character or an escape sequence -- that starts
   at b[i] ends: the offset just past it, at most len. */
static size_t
unit_end(const uint8_t *b, size_t len, size_t i)
{
    uint8_t c = b[i];

    if (c != 0x1b) {
        /* UTF-8: a lead byte says how many continuation bytes follow. A
           stray continuation byte, or a lead whose run is cut short, is one
           byte: a cut after it splits nothing whole. */
        size_t n = c >= 0xf0 ? 4 : c >= 0xe0 ? 3 : c >= 0xc0 ? 2 : 1;
        size_t k = 1;
        while (k < n && i + k < len && (b[i + k] & 0xc0) == 0x80) {
            k++;
        }
        return i + k;
    }
    if (i + 1 >= len) {
        return len;
    }
    uint8_t t = b[i + 1];
    size_t  j = i + 2;
    if (t == '[') {
        /* CSI: parameters and intermediates, then one final byte. */
        while (j < len && !(b[j] >= 0x40 && b[j] <= 0x7e)) {
            j++;
        }
        return j < len ? j + 1 : len;
    }
    if (t == ']' || t == 'P' || t == '_' || t == '^' || t == 'X') {
        /* A string: to BEL, or to ST (ESC backslash). */
        while (j < len) {
            if (b[j] == 0x07) {
                return j + 1;
            }
            if (b[j] == 0x1b && j + 1 < len && b[j + 1] == '\\') {
                return j + 2;
            }
            j++;
        }
        return len;
    }
    if (t >= 0x20 && t <= 0x2f) {
        /* nF: intermediates, then one final byte (ESC ( B). */
        while (j < len && b[j] >= 0x20 && b[j] <= 0x2f) {
            j++;
        }
        return j < len ? j + 1 : len;
    }
    return i + 2;   /* a two-byte escape (ESC 7, ESC =) */
}

size_t
axl_console_share_piece_end(const char *bytes, size_t len, size_t max)
{
    const uint8_t *b   = (const uint8_t *)bytes;
    size_t         cut = 0;

    if (len <= max) {
        return len;
    }
    while (cut < len) {
        size_t next = unit_end(b, len, cut);
        if (next > max) {
            /* The first unit alone is longer than max: it goes whole, so a
               piece always makes progress. */
            return cut == 0 ? next : cut;
        }
        cut = next;
    }
    return cut;
}

AxlConsoleShareRpResult
axl_console_share_repaint_drain(
    AxlConsoleShareRepaint *r,
    const char             *bytes,
    uint64_t                now_gen,
    size_t                  piece,
    AxlConsoleSharePieceFn  write,
    void                   *ud)
{
    if (!r->active) {
        return AXL_CONSOLE_SHARE_RP_FAILED;
    }
    while (r->off < r->len) {
        size_t            n  = axl_console_share_piece_end(bytes + r->off, r->len - r->off,
                                                           piece);
        AxlConsoleShareWr rc = write(bytes + r->off, n, ud);
        if (rc == AXL_CONSOLE_SHARE_WR_BUSY) {
            return AXL_CONSOLE_SHARE_RP_BLOCKED;
        }
        if (rc != AXL_CONSOLE_SHARE_WR_OK) {
            r->active = false;
            return AXL_CONSOLE_SHARE_RP_FAILED;
        }
        r->off += n;
    }
    r->active = false;
    return r->gen == now_gen ? AXL_CONSOLE_SHARE_RP_REJOIN : AXL_CONSOLE_SHARE_RP_RETAKE;
}

bool
axl_console_share_close_on(AxlConsoleShareWr r)
{
    return r == AXL_CONSOLE_SHARE_WR_FAILED;
}

AxlConsoleShareRelease
axl_console_share_release_of(int rc)
{
    switch (rc) {
    case AXL_BUSY:
        return AXL_CONSOLE_SHARE_REL_RETRY;
    case AXL_OK:
        return AXL_CONSOLE_SHARE_REL_RELEASED;
    default:
        return AXL_CONSOLE_SHARE_REL_STUCK;
    }
}

size_t
axl_console_share_farewell_text(char *buf, size_t cap, bool region, const char *text)
{
    /* DECSC, reset the region (which homes the cursor), DECRC. */
    static const char reset[] = "\x1b" "7" "\x1b[r" "\x1b" "8";
    static const char open[]  = "\r\n";
    static const char close[] = "\x1b[K\r\n";
    const char *parts[4] = { region ? reset : "", open, text, close };
    size_t      n        = 0;

    for (size_t i = 0; i < 4; i++) {
        n += axl_strlen(parts[i]);
    }
    if (n + 1 > cap) {
        if (cap > 0) {
            buf[0] = '\0';
        }
        return 0;
    }
    n = 0;
    for (size_t i = 0; i < 4; i++) {
        size_t len = axl_strlen(parts[i]);
        axl_memcpy(buf + n, parts[i], len);
        n += len;
    }
    buf[n] = '\0';
    return n;
}

AxlConsoleShareRelease
axl_console_share_con_drop(AxlConsoleShareCon *c, int rc)
{
    AxlConsoleShareRelease r = axl_console_share_release_of(rc);

    if (r == AXL_CONSOLE_SHARE_REL_RELEASED) {
        *c = AXL_CONSOLE_SHARE_CON_NONE;
    } else if (r == AXL_CONSOLE_SHARE_REL_STUCK) {
        *c = AXL_CONSOLE_SHARE_CON_STUCK;
    }
    return r;
}

AxlConsoleShareFan
axl_console_share_fan_write(
    const char             *bytes,
    size_t                  len,
    size_t                  limit,
    AxlConsoleSharePieceFn  write,
    void                   *ud)
{
    if (len == 0) {
        return AXL_CONSOLE_SHARE_FAN_SENT;
    }
    if (len > limit) {
        return AXL_CONSOLE_SHARE_FAN_TOO_BIG;
    }
    /* ONE write: a flush split into pieces could be accepted part-way and
       then refused, leaving the session's stream inside an escape sequence. */
    switch (write(bytes, len, ud)) {
    case AXL_CONSOLE_SHARE_WR_OK:
        return AXL_CONSOLE_SHARE_FAN_SENT;
    case AXL_CONSOLE_SHARE_WR_BUSY:
        return AXL_CONSOLE_SHARE_FAN_BEHIND;
    case AXL_CONSOLE_SHARE_WR_GONE:
        return AXL_CONSOLE_SHARE_FAN_GONE;
    case AXL_CONSOLE_SHARE_WR_FAILED:
    default:
        return AXL_CONSOLE_SHARE_FAN_FAILED;
    }
}

/* ---- pending input ----------------------------------------------------------
   Records are laid end to end from head: kind (1 byte), length (2 bytes,
   little-endian), then the bytes.  Taking part of the front record moves its
   header forward over the bytes just taken, so the rest is again one whole
   record at the (new) head. */

static size_t
pend_rec_len(const AxlConsoleSharePend *p, size_t at)
{
    return (size_t)p->buf[at + 1] | ((size_t)p->buf[at + 2] << 8);
}

static void
pend_put_hdr(AxlConsoleSharePend *p, size_t at, uint8_t kind, size_t len)
{
    p->buf[at]     = kind;
    p->buf[at + 1] = (uint8_t)(len & 0xFFu);
    p->buf[at + 2] = (uint8_t)(len >> 8);
}

bool
axl_console_share_pend_push(
    AxlConsoleSharePend   *p,
    AxlConsoleShareInKind  kind,
    const char            *bytes,
    size_t                 len)
{
    size_t need = PEND_HDR + len;

    if (len == 0 || len > PEND_RUN_MAX || bytes == NULL
        || need > AXL_CONSOLE_SHARE_PEND_BYTES - p->used) {
        p->dropped += len;
        return false;
    }
    if (p->buf == NULL) {
        p->buf = axl_malloc(AXL_CONSOLE_SHARE_PEND_BYTES);
        if (p->buf == NULL) {
            p->dropped += len;
            return false;
        }
    }
    if (p->head + p->used + need > AXL_CONSOLE_SHARE_PEND_BYTES) {
        /* Room exists, but behind the head: slide what is pending to the front. */
        for (size_t i = 0; i < p->used; i++) {
            p->buf[i] = p->buf[p->head + i];
        }
        p->head = 0;
    }
    size_t at = p->head + p->used;
    pend_put_hdr(p, at, (uint8_t)kind, len);
    for (size_t i = 0; i < len; i++) {
        p->buf[at + PEND_HDR + i] = (uint8_t)bytes[i];
    }
    p->used += need;
    return true;
}

bool
axl_console_share_pend_empty(const AxlConsoleSharePend *p)
{
    return p->used == 0;
}

bool
axl_console_share_pend_drain(
    AxlConsoleSharePend     *p,
    AxlConsoleSharePendTake  take,
    void                    *ud)
{
    while (p->used > 0) {
        AxlConsoleShareInKind kind = (AxlConsoleShareInKind)p->buf[p->head];
        size_t                len  = pend_rec_len(p, p->head);
        size_t                got  = take(kind, (const char *)p->buf + p->head + PEND_HDR,
                                          len, ud);

        if (got >= len) {
            p->head += PEND_HDR + len;
            p->used -= PEND_HDR + len;
            continue;
        }
        if (got > 0) {
            p->head += got;
            p->used -= got;
            pend_put_hdr(p, p->head, (uint8_t)kind, len - got);
        }
        return false;
    }
    p->head = 0;
    return true;
}

bool
axl_console_share_ctrl_bypasses(char letter)
{
    return letter == 'c';
}

bool
axl_console_share_ctrl_may_enter(char letter, size_t unread_keys)
{
    return axl_console_share_ctrl_bypasses(letter) || unread_keys == 0;
}

bool
axl_console_share_input_route(
    AxlConsoleSharePend     *p,
    AxlConsoleShareInKind    kind,
    const char              *bytes,
    size_t                   len,
    AxlConsoleSharePendTake  take,
    void                    *ud)
{
    if (kind == AXL_CONSOLE_SHARE_IN_CTRL && axl_console_share_ctrl_bypasses(bytes[0])) {
        take(kind, bytes, len, ud);
        return true;
    }
    if (axl_console_share_pend_empty(p)) {
        size_t used = take(kind, bytes, len, ud);
        if (used >= len) {
            return true;
        }
        bytes += used;
        len   -= used;
    }
    return axl_console_share_pend_push(p, kind, bytes, len);
}

void
axl_console_share_pend_free(AxlConsoleSharePend *p)
{
    if (p != NULL) {
        axl_free(p->buf);
        p->buf  = NULL;
        p->head = 0;
        p->used = 0;
    }
}

bool
axl_console_share_ratelimit(
    AxlConsoleShareRateLimit *r,
    uint64_t                  now_ms,
    uint64_t                  period_ms,
    uint32_t                 *suppressed)
{
    if (r->ever && now_ms - r->last_ms < period_ms && now_ms >= r->last_ms) {
        r->suppressed++;
        return false;
    }
    if (suppressed != NULL) {
        *suppressed = r->suppressed;
    }
    r->suppressed = 0;
    r->last_ms    = now_ms;
    r->ever       = true;
    return true;
}

AxlConsoleShareFit
axl_console_share_fit(
    uint32_t con_cols,
    uint32_t con_rows,
    uint32_t term_cols,
    uint32_t term_rows)
{
    if (term_cols == 0 || term_rows == 0) {
        return AXL_CONSOLE_SHARE_FIT_EXACT;   /* no size given: taken as the console's */
    }
    if (term_cols < con_cols || term_rows < con_rows) {
        return AXL_CONSOLE_SHARE_FIT_SMALLER;
    }
    if (term_cols == con_cols && term_rows == con_rows) {
        return AXL_CONSOLE_SHARE_FIT_EXACT;
    }
    return AXL_CONSOLE_SHARE_FIT_LARGER;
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
axl_console_share_fit_prefix(
    char               *buf,
    size_t              cap,
    AxlConsoleShareFit  fit,
    uint32_t            con_rows,
    bool                region_set)
{
    if (buf == NULL || cap == 0) {
        return 0;
    }
    if (fit == AXL_CONSOLE_SHARE_FIT_LARGER) {
        return put_all(buf, cap, axl_snprintf(buf, cap, "\x1b[1;%ur", (unsigned)con_rows));
    }
    if (fit == AXL_CONSOLE_SHARE_FIT_EXACT && region_set) {
        return put_all(buf, cap, axl_snprintf(buf, cap, "\x1b[r"));
    }
    buf[0] = '\0';
    return 0;
}

/* How many bytes of @p s to keep, at most @p max, ending between whole
   UTF-8 characters: a cut that would land on a continuation byte backs off
   to the character's start. */
static size_t
label_cut(const char *s, size_t max)
{
    size_t n = axl_strlen(s);

    if (n <= max) {
        return n;
    }
    n = max;
    while (n > 0 && ((uint8_t)s[n] & 0xc0) == 0x80) {
        n--;
    }
    return n;
}

size_t
axl_console_share_held_notice(
    char       *buf,
    size_t      cap,
    const char *label,
    bool        view_only,
    uint32_t    con_cols,
    uint32_t    con_rows,
    uint32_t    term_cols,
    uint32_t    term_rows)
{
    if (buf == NULL || cap == 0) {
        return 0;
    }
    /* The label is cut at 32 bytes, so no name makes the notice outgrow the
       share's buffer -- and between whole UTF-8 characters, since the notice
       is one write a WebSocket TEXT transport sends as one message. */
    int ln = (int)label_cut(label, 32);
    return put_all(buf, cap, axl_snprintf(buf, cap,
        "\x1b[r\x1b[m\x1b[2J\x1b[H"
        "[%.*s] this terminal is %ux%u; the console is %ux%u.\r\n"
        "[%.*s] enlarge it to at least %ux%u to see the console.\r\n"
        "%s%.*s%s",
        ln, label, (unsigned)term_cols, (unsigned)term_rows, (unsigned)con_cols,
        (unsigned)con_rows, ln, label, (unsigned)con_cols, (unsigned)con_rows,
        view_only ? "" : "[", view_only ? 0 : ln, label,
        view_only ? "" : "] what you type still reaches the console.\r\n"));
}
