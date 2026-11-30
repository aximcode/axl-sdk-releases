/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/*
 * axl-console-share.c -- one console shared live with remote sessions.
 *
 * The driver half of the binding (the pure half -- reassembly, the session
 * table, the repaint and fan-out rules, the pending-input queue, the fit --
 * is axl-console-share-bind.c, unit-tested exactly). This file owns the
 * take-over: the console device, the VT encoder behind it, the counted ops
 * between them, and the tick that moves output to sessions and input to the
 * console. It began as sshd's binding (tools/sshd-svc.c) and is still what
 * sshd runs; see include/axl/axl-console-share.h for the contract.
 *
 * THE BINDING. A transport knows nothing of consoles and the console stack
 * nothing of transports; this file is where they meet.
 *
 *   output  console ops -> one coalescing AxlConsoleVtEnc -> flushed from
 *           the tick -> written to every LIVE session, each flush in ONE
 *           all-or-nothing write. A write the transport refuses (AXL_BUSY)
 *           queued nothing and marks that session BEHIND: it is skipped by
 *           the fan-out until it has been repainted from the encoder's
 *           screen model, so a stalled client never holds up the console or
 *           another session. A flush larger than a session's write_max is
 *           sent to it not at all, and it is repainted instead. So a
 *           session's stream is whole flushes, then a repaint that starts
 *           with a clear: a gap, never a sequence cut in two. A repaint
 *           itself goes out in pieces, but a BEHIND session gets nothing
 *           else until it is all out, so the pieces join up.
 *   join    a new session starts BEHIND, so a late join and a recovery are
 *           the same path: flush what is buffered to everyone else, then
 *           snapshot the screen to the joiner.
 *   input   per-session reassembly into whole keys, injected through the
 *           device; control letters become Ctrl chords, which is what the
 *           Shell's Ctrl-C (break) and Ctrl-S notifies match. The console's
 *           key ring holds 63 keys and drains only as the Shell reads, so
 *           what does not fit (a paste) waits in a 64 KB per-session queue,
 *           whole runs in order, and is offered again every tick. A
 *           transport may be unable to push back on a client's input (SSH's
 *           window is an accounting number, not a buffer), so input past
 *           that bound is dropped, counted and logged at DEBUG. Control keys
 *           wait in that queue in order, as a pty keeps them -- the UEFI
 *           editor reads ^S ^Q ^K as commands -- except Ctrl-C, which goes
 *           in at once: its break notify fires even on a full ring, so it
 *           breaks a script behind a paste the script never reads.
 *   size    the console is never reshaped for a session (other sessions and
 *           the local screen show it too). A session's terminal size is the
 *           caller's to state (an SSH pty-req and every window-change), and
 *           0 x 0 is the console's. A terminal LARGER than the console is
 *           repainted inside a scroll region of the console's rows, so the
 *           console's scrolling stays in those rows and the rest stays
 *           blank; one SMALLER is shown a notice instead of the console and
 *           gets no output until it is large enough, when it is repainted.
 *
 * WHY THE OPS ARE WRAPPED. The encoder appends an op's bytes to its buffer
 * and then feeds them to its screen model, and nothing guards the pair: the
 * console ops run at the Shell's TPL_APPLICATION while the tick runs at
 * TPL_CALLBACK, so a tick can land between the two. The wrapper counts ops
 * in flight, and the tick neither flushes nor snapshots while one is.
 *
 * Every session write is made from the tick (or a call the caller makes).
 * The console ops never touch a session: the only way their bytes leave is
 * the tick's flush. The one exception is the encoder flushing on its own
 * when its buffer overflows; that lands inside an op, so the sink drops the
 * bytes and the tick repaints every session instead.
 */

#include <axl/axl-console-share.h>
#include <axl/axl-console-vt-enc.h>
#include <axl/axl-log.h>
#include <axl/axl-mem.h>
#include <axl/axl-str.h>
#include <axl/axl-string.h>
#include <axl/axl-time.h>

#include "axl-console-share-internal.h"

// ---------------------------------------------------------------------------
// Macros
// ---------------------------------------------------------------------------

/** Defaults for a session's write_max and piece_max. A flush longer than
    write_max is cheaper to repaint than to queue (about two screens); a
    repaint piece smaller than it makes partial progress into a transport
    that is part full. */
#define SHARE_WRITE_MAX_DEFAULT  (16u * 1024u)
#define SHARE_PIECE_MAX_DEFAULT  (4u * 1024u)

/** The least piece_max: room for any escape sequence the encoder writes, so
    a piece is cut between sequences rather than sent as one oversized one. */
#define SHARE_PIECE_MIN          64u

/** At most one of each repeating DEBUG line (a session fell behind; a
    release waits for a call in flight; a Ctrl-C met a full ring) per this
    many ms. */
#define SHARE_LOG_PERIOD_MS      1000u

/** The Shell's break and HaltOutput notifies match left Ctrl exactly; the
    toggle state is AXL_CONSOLE_TOGGLE_KEYBOARD, as for every decoded key. */
#define SHARE_CTRL_SHIFT         (AXL_CONSOLE_SHIFT_STATE_VALID \
                                  | AXL_CONSOLE_LEFT_CONTROL_PRESSED)

/** The share's own log lines carry its name as their domain, so a
    consumer's AXL_LOG_LEVEL setting for its domain covers them. */
#define SHARE_DEBUG(sh, ...)  axl_log_full(AXL_LOG_DEBUG, (sh)->cfg.name, __func__, \
                                           __LINE__, __VA_ARGS__)
#define SHARE_ERROR(sh, ...)  axl_log_full(AXL_LOG_ERROR, (sh)->cfg.name, __func__, \
                                           __LINE__, __VA_ARGS__)

/** Bracket every console op: the generation a repaint is judged against, and
    the in-flight count the tick waits on. */
#define OP_ENTER(sh)  ((sh)->op_gen++, (sh)->in_op++)
#define OP_LEAVE(sh)  ((sh)->in_op--)

/** Room for a framed farewell line (axl_console_share_farewell_text()). */
#define SHARE_FAREWELL_MAX       160u

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

struct AxlConsoleShareSession {
    AxlConsoleShare              *sh;
    AxlConsoleShareSessionConfig  cfg;       ///< write/close/ctx and limits
    AxlConsoleShareSlot          *slot;      ///< its row in the table
    char                         *rp;        ///< the snapshot a repaint is writing, or NULL
    AxlConsoleShareRepaint        rps;       ///< how far that repaint has got
    AxlConsoleShareWr             last_wr;   ///< the repaint's last write, for a failure's cause
    bool                          blocked;   ///< refused with AXL_BUSY; waiting for writable
    bool                          dead;      ///< refused for good (closing); never written again
    AxlConsoleSharePend           pend;      ///< input the console's key ring could not take yet
    uint32_t                      term_cols; ///< the terminal's size; 0 = the console's
    uint32_t                      term_rows; ///< (rows)
    AxlConsoleShareFit            fit;       ///< how that size fits the console
    bool                          region;    ///< a scroll region is set on the terminal
    bool                          notice;    ///< held (SMALLER) and the notice is still to be written
    bool                          retake;    ///< refitted during a repaint: take a fresh one after it
};

struct AxlConsoleShare {
    AxlConsoleShareConfig    cfg;
    AxlLoop                 *loop;
    AxlSourceId              tick;        ///< the library's own timer, or 0
    AxlConsoleDevice        *dev;
    AxlConsoleShareCon       con;         ///< what is held of the take-over
    AxlConsoleVtEnc         *enc;
    const AxlConsoleOps     *inner;       ///< the encoder's ops
    void                    *inner_user;
    AxlConsoleOps            wrap;        ///< the counted ops the device calls
    AxlConsoleShareTable     table;
    bool                     muted;       ///< no more output out, no more input in
    uint32_t                 fit_cols;    ///< the console size sessions were last fitted to
    uint32_t                 fit_rows;
    AxlConsoleShareRateLimit behind_rl;
    AxlConsoleShareRateLimit inflight_rl;
    AxlConsoleShareRateLimit ctrl_rl;
    /** Console ops in flight. Written at the Shell's TPL, read by the tick. */
    volatile unsigned        in_op;
    /** The encoder flushed from inside an op; those bytes reached nobody. */
    volatile bool            overflow;
    /** Bumped by every console op: what a repaint's snapshot is judged against. */
    volatile uint64_t        op_gen;
};

/** One flush's bytes, handed to every live session. */
typedef struct {
    const char *bytes;
    size_t      len;
} ShareFanOut;

/** A snapshot being taken: its bytes, and whether any could not be kept. */
typedef struct {
    AxlString *str;
    bool       failed;
} ShareSnap;

/** A foreach in progress: the caller's function and data. */
typedef struct {
    AxlConsoleShareSessionFn fn;
    void                    *ud;
} ShareEach;

// ---------------------------------------------------------------------------
// Static prototypes
// ---------------------------------------------------------------------------

static void share_wrap_ops(AxlConsoleShare *sh);
static void share_enc_sink(const char *bytes, size_t len, void *user);
static void share_refit(AxlConsoleShareSession *c);
static void share_write_notice(AxlConsoleShareSession *c);
static bool share_on_timer(void *data);

// ---------------------------------------------------------------------------
// Counted console ops: each forwards to the encoder's op of the same name
// ---------------------------------------------------------------------------

static void
w_set_cell_rule(void *u, AxlConsoleCellRule rule)
{
    AxlConsoleShare *sh = (AxlConsoleShare *)u;

    OP_ENTER(sh);
    sh->inner->set_cell_rule(sh->inner_user, rule);
    OP_LEAVE(sh);
}

static void
w_clear_screen(void *u)
{
    AxlConsoleShare *sh = (AxlConsoleShare *)u;

    OP_ENTER(sh);
    sh->inner->clear_screen(sh->inner_user);
    OP_LEAVE(sh);
}

static void
w_set_cursor(void *u, int32_t row, int32_t col)
{
    AxlConsoleShare *sh = (AxlConsoleShare *)u;

    OP_ENTER(sh);
    sh->inner->set_cursor(sh->inner_user, row, col);
    OP_LEAVE(sh);
}

static void
w_output_text(void *u, const char *utf8, size_t len)
{
    AxlConsoleShare *sh = (AxlConsoleShare *)u;

    OP_ENTER(sh);
    sh->inner->output_text(sh->inner_user, utf8, len);
    OP_LEAVE(sh);
}

static void
w_set_pen(void *u, const AxlConsolePen *pen)
{
    AxlConsoleShare *sh = (AxlConsoleShare *)u;

    OP_ENTER(sh);
    sh->inner->set_pen(sh->inner_user, pen);
    OP_LEAVE(sh);
}

static void
w_set_mode(void *u, uint32_t mode)
{
    AxlConsoleShare *sh = (AxlConsoleShare *)u;

    OP_ENTER(sh);
    sh->inner->set_mode(sh->inner_user, mode);
    OP_LEAVE(sh);
}

/* The op hook runs after the encoder has the new size and outside the
   counted span, as sshd's geometry report always did. */
static void
w_resize(void *u, uint32_t cols, uint32_t rows)
{
    AxlConsoleShare *sh = (AxlConsoleShare *)u;

    OP_ENTER(sh);
    sh->inner->resize(sh->inner_user, cols, rows);
    OP_LEAVE(sh);
    if (sh->cfg.on_op_resize != NULL) {
        sh->cfg.on_op_resize(sh->cfg.ctx, cols, rows);
    }
}

static void
w_erase(void *u, AxlConsoleRect rect, bool selective)
{
    AxlConsoleShare *sh = (AxlConsoleShare *)u;

    OP_ENTER(sh);
    sh->inner->erase(sh->inner_user, rect, selective);
    OP_LEAVE(sh);
}

static void
w_moverect(void *u, AxlConsoleRect dest, AxlConsoleRect src)
{
    AxlConsoleShare *sh = (AxlConsoleShare *)u;

    OP_ENTER(sh);
    sh->inner->moverect(sh->inner_user, dest, src);
    OP_LEAVE(sh);
}

static void
w_bell(void *u)
{
    AxlConsoleShare *sh = (AxlConsoleShare *)u;

    OP_ENTER(sh);
    sh->inner->bell(sh->inner_user);
    OP_LEAVE(sh);
}

static int
w_scrollrect(void *u, AxlConsoleRect rect, int32_t downward, int32_t rightward)
{
    AxlConsoleShare *sh = (AxlConsoleShare *)u;

    OP_ENTER(sh);
    int r = sh->inner->scrollrect(sh->inner_user, rect, downward, rightward);
    OP_LEAVE(sh);
    return r;
}

static int
w_set_term_prop(void *u, AxlConsoleProp prop, const AxlConsoleValue *val)
{
    AxlConsoleShare *sh = (AxlConsoleShare *)u;

    OP_ENTER(sh);
    int r = sh->inner->set_term_prop(sh->inner_user, prop, val);
    OP_LEAVE(sh);
    return r;
}

static void
w_clear_scrollback(void *u)
{
    AxlConsoleShare *sh = (AxlConsoleShare *)u;

    OP_ENTER(sh);
    sh->inner->clear_scrollback(sh->inner_user);
    OP_LEAVE(sh);
}

/* The wrapper offers exactly the ops the encoder implements: a NULL op means
   something to a producer (scrollrect NULL = always decline), so a wrapper
   that turned NULL into a forwarding stub would change the encoder's
   behaviour. */
static void
share_wrap_ops(AxlConsoleShare *sh)
{
    const AxlConsoleOps *in = sh->inner;

    sh->wrap = (AxlConsoleOps){
        .set_cell_rule    = in->set_cell_rule    ? w_set_cell_rule    : NULL,
        .clear_screen     = in->clear_screen     ? w_clear_screen     : NULL,
        .set_cursor       = in->set_cursor       ? w_set_cursor       : NULL,
        .output_text      = in->output_text      ? w_output_text      : NULL,
        .set_pen          = in->set_pen          ? w_set_pen          : NULL,
        .set_mode         = in->set_mode         ? w_set_mode         : NULL,
        .resize           = in->resize           ? w_resize           : NULL,
        .erase            = in->erase            ? w_erase            : NULL,
        .moverect         = in->moverect         ? w_moverect         : NULL,
        .bell             = in->bell             ? w_bell             : NULL,
        .scrollrect       = in->scrollrect       ? w_scrollrect       : NULL,
        .set_term_prop    = in->set_term_prop    ? w_set_term_prop    : NULL,
        .clear_scrollback = in->clear_scrollback ? w_clear_scrollback : NULL,
    };
}

// ---------------------------------------------------------------------------
// Output: the encoder's sink, the fan-out and the repaint
// ---------------------------------------------------------------------------

/* A session write status, in the binding's words. */
static AxlConsoleShareWr
share_wr_result(int rc)
{
    switch (rc) {
    case AXL_OK:
        return AXL_CONSOLE_SHARE_WR_OK;
    case AXL_BUSY:
        return AXL_CONSOLE_SHARE_WR_BUSY;
    case AXL_NOT_FOUND:
        return AXL_CONSOLE_SHARE_WR_GONE;
    default:
        return AXL_CONSOLE_SHARE_WR_FAILED;
    }
}

static AxlConsoleShareWr
share_write(const char *bytes, size_t len, void *ud)
{
    AxlConsoleShareSession *c = (AxlConsoleShareSession *)ud;

    return share_wr_result(c->cfg.write(c->cfg.ctx, bytes, len));
}

/* The session misses live output from here until a repaint catches it up.
   One DEBUG line a second at most, carrying how many it stood for: a client
   that stops reading would otherwise log one per flush. */
static void
share_go_behind(AxlConsoleShareSession *c, const char *why)
{
    AxlConsoleShare *sh   = c->sh;
    uint32_t         more = 0;

    if (axl_console_share_table_mark_behind(&sh->table, c)
        && axl_console_share_ratelimit(&sh->behind_rl, axl_time_get_ms(),
                                       SHARE_LOG_PERIOD_MS, &more)) {
        SHARE_DEBUG(sh, "a session fell behind (%s); it will be repainted (%u more since the "
                  "last report)", why, (unsigned)more);
    }
}

/* A write refused for any reason but BUSY. The session is never written to
   again; a transport still open is closed by the caller's hook, or its
   client would sit connected to a session nothing reaches. The hook may
   close the session at once, so every caller makes this its last use of
   @p c. */
static void
share_refused_for_good(AxlConsoleShareSession *c, AxlConsoleShareWr r)
{
    c->dead = true;
    if (axl_console_share_close_on(r) && c->cfg.close != NULL) {
        c->cfg.close(c->cfg.ctx);
    }
}

static void
share_fan_one(AxlConsoleShareSlot *s, void *ud)
{
    const ShareFanOut      *f = (const ShareFanOut *)ud;
    AxlConsoleShareSession *c = (AxlConsoleShareSession *)s->chan;

    if (c->dead) {
        return;   /* refused for good, or said its farewell: never written again */
    }
    switch (axl_console_share_fan_write(f->bytes, f->len, c->cfg.write_max, share_write, c)) {
    case AXL_CONSOLE_SHARE_FAN_SENT:
        return;
    case AXL_CONSOLE_SHARE_FAN_BEHIND:
        c->blocked = true;
        share_go_behind(c, "its client is not reading");
        return;
    case AXL_CONSOLE_SHARE_FAN_TOO_BIG:
        share_go_behind(c, "a burst larger than its transport holds");
        return;
    case AXL_CONSOLE_SHARE_FAN_FAILED:
        share_go_behind(c, "a write failed");
        share_refused_for_good(c, AXL_CONSOLE_SHARE_WR_FAILED);
        return;
    case AXL_CONSOLE_SHARE_FAN_GONE:
        share_go_behind(c, "its transport closed");
        c->dead = true;   /* the caller's close is coming */
        return;
    }
}

/* The live stream. Reached from the tick's flush -- or, when the encoder's
   buffer overflows, from inside a console op, where no session may be
   touched: then the bytes are dropped and every session is repainted. */
static void
share_enc_sink(const char *bytes, size_t len, void *user)
{
    AxlConsoleShare *sh = (AxlConsoleShare *)user;

    if (sh->muted) {
        return;   /* the console's output is no longer the sessions' */
    }
    if (sh->in_op != 0) {
        sh->overflow = true;
        return;
    }
    ShareFanOut f = { bytes, len };
    axl_console_share_table_each(&sh->table, AXL_CONSOLE_SHARE_SEL_LIVE, share_fan_one, &f);
}

/* A snapshot that ran out of memory part-way would tear the repaint it
   paints: the failure is kept, and the snapshot dropped. */
static void
share_snap_sink(const char *bytes, size_t len, void *user)
{
    ShareSnap *s = (ShareSnap *)user;

    if (!s->failed && axl_string_append_len(s->str, bytes, len) != AXL_OK) {
        s->failed = true;
    }
}

static void
share_mark_live_behind(AxlConsoleShareSlot *s, void *ud)
{
    (void)ud;
    share_go_behind((AxlConsoleShareSession *)s->chan, "console output overflowed the encoder");
}

/* axl_console_share_repaint_drain()'s writer: one piece onto this session. */
static AxlConsoleShareWr
share_rp_write(const char *bytes, size_t len, void *ud)
{
    AxlConsoleShareSession *c = (AxlConsoleShareSession *)ud;

    /* A piece is longer than piece_max only when one escape sequence is
       (the encoder writes none past 64 bytes, piece_max's floor). One past
       write_max could never be written, and retrying it on every writable
       would hold the session BEHIND for ever: refuse it for good instead. */
    if (len > c->cfg.write_max) {
        c->last_wr = AXL_CONSOLE_SHARE_WR_FAILED;
        return c->last_wr;
    }
    c->last_wr = share_write(bytes, len, c);
    return c->last_wr;
}

/* A BEHIND session's repaint: the screen model as one self-contained burst.
   Taken only between ops (the caller checks), and only right after the
   tick's flush, so nothing buffered is in the model but not yet on the wire
   to the live sessions -- the joiner sees each op exactly once.

   A repaint the transport refuses part-way is RESUMED on the next writable
   rather than started over (one larger than the transport's queue could
   otherwise never finish), and judged once it is out: if any console op ran
   since its snapshot, the screen it paints is gone and the next tick takes a
   fresh one. axl_console_share_repaint_drain() is that rule, unit-tested. */
static void
share_repaint_one(AxlConsoleShareSlot *s, void *ud)
{
    (void)ud;
    AxlConsoleShareSession *c  = (AxlConsoleShareSession *)s->chan;
    AxlConsoleShare        *sh = c->sh;

    if (c->blocked || c->dead) {
        return;
    }
    if (c->rp == NULL && c->fit == AXL_CONSOLE_SHARE_FIT_SMALLER) {
        share_write_notice(c);   /* held: no console output until it grows */
        return;
    }
    if (c->rp == NULL) {
        AxlString *snap = axl_string_new(NULL);
        if (snap == NULL) {
            return;
        }
        ShareSnap sn = { snap, false };
        char      pre[16];
        size_t    pn = axl_console_share_fit_prefix(pre, sizeof(pre), c->fit, sh->fit_rows,
                                                    c->region);
        if (axl_string_append_len(snap, pre, pn) != AXL_OK
            || axl_console_vt_enc_snapshot(sh->enc, share_snap_sink, &sn) != AXL_OK
            || sn.failed) {
            axl_string_free(snap);
            return;   /* tried again next tick */
        }
        size_t len = axl_string_len(snap);
        c->rp = axl_string_steal(snap);
        axl_string_free(snap);
        if (c->rp == NULL) {
            return;
        }
        axl_console_share_repaint_begin(&c->rps, len, sh->op_gen);
        c->region = c->fit == AXL_CONSOLE_SHARE_FIT_LARGER;
        c->retake = false;   /* this one is at the current fit */
    }
    AxlConsoleShareRpResult rr = axl_console_share_repaint_drain(&c->rps, c->rp, sh->op_gen,
                                                                 c->cfg.piece_max,
                                                                 share_rp_write, c);
    if (rr == AXL_CONSOLE_SHARE_RP_BLOCKED) {
        c->blocked = true;   /* kept, and resumed on writable */
        return;
    }
    axl_free(c->rp);
    c->rp = NULL;
    switch (rr) {
    case AXL_CONSOLE_SHARE_RP_REJOIN:
        if (c->retake) {
            c->retake = false;   /* sized for a terminal that has changed since */
            break;
        }
        axl_console_share_table_clear_behind(&sh->table, c);
        break;
    case AXL_CONSOLE_SHARE_RP_FAILED:
        /* LAST: the caller's close hook may close the session at once. */
        share_refused_for_good(c, c->last_wr);
        break;
    case AXL_CONSOLE_SHARE_RP_RETAKE:
    case AXL_CONSOLE_SHARE_RP_BLOCKED:
        break;
    }
}

// ---------------------------------------------------------------------------
// Input
// ---------------------------------------------------------------------------

/* One Ctrl chord; whether the ring took it. A full ring refuses the key but
   has still fired its notifies (the press is what the Shell's break listens
   for). */
static bool
share_inject_ctrl(AxlConsoleShare *sh, char letter)
{
    uint32_t more = 0;

    if (axl_console_device_inject_key_ex(sh->dev, 0, (uint16_t)(uint8_t)letter,
                                         SHARE_CTRL_SHIFT, AXL_CONSOLE_TOGGLE_KEYBOARD)
        != AXL_BUSY) {
        return true;
    }
    if (axl_console_share_ctrl_bypasses(letter)
        && axl_console_share_ratelimit(&sh->ctrl_rl, axl_time_get_ms(), SHARE_LOG_PERIOD_MS,
                                       &more)) {
        SHARE_DEBUG(sh, "Ctrl-%c met a full key ring: its notify fired, the key itself is "
                  "dropped (%u more since the last report)", letter, (unsigned)more);
    }
    return false;
}

/* Give the console the front of one run; how many bytes it took. Text goes in
   whole characters and sequences while the key ring has room. A control key
   is all or nothing: a refused one waits for room like text
   (axl_console_share_input_route never queues a Ctrl-C, so only ordered keys
   are offered again), and an ordered one also waits until the guest has read
   every key ahead of it, so its notify acts after them
   (axl_console_share_ctrl_may_enter: the Shell's Ctrl-S). Each offer fires
   the key's notifies, so a refused ordered key's fire again on the retry;
   the only other chord the Shell registers, Ctrl-S, sets a flag, so a repeat
   changes nothing. A refusal that waiting cannot fix (the device has gone)
   takes everything, so a dead queue cannot wedge the ones behind it. */
static size_t
share_input_take(AxlConsoleShareInKind kind, const char *bytes, size_t len, void *ud)
{
    AxlConsoleShare *sh = (AxlConsoleShare *)ud;

    if (sh->dev == NULL) {
        return len;
    }
    if (kind == AXL_CONSOLE_SHARE_IN_CTRL) {
        /* The ring is shared: another session's continuous paste keeps it
           non-empty and holds this session's ^S until that paste ends
           (bounded by the paste). */
        if (!axl_console_share_ctrl_may_enter(bytes[0], axl_console_device_queued_keys(sh->dev))) {
            return 0;   /* waits for the guest to read what is ahead of it */
        }
        return share_inject_ctrl(sh, bytes[0]) ? len : 0;
    }
    size_t used = 0;
    if (axl_console_device_inject_text_partial(sh->dev, bytes, len, &used) == AXL_ERR) {
        return len;
    }
    return used;
}

/* One reassembled run from a session (axl_console_share_input_route): input
   goes straight to the console unless that session already has input
   waiting, which it must not overtake; what the console cannot take yet
   waits in the session's queue -- control keys included, as a pty keeps them
   in line.

   Ctrl-C alone never waits: it goes in now, ahead of any pending text, as a
   pty's interrupt character acts at once. Its job is the Shell's break
   notify, which fires on the press even when the key ring is full and the
   key itself is dropped -- as a keyboard does. So Ctrl-C breaks a script
   behind a long paste the script never reads, and a refused one is not
   retried (that would fire its notify twice). */
static void
share_on_input(AxlConsoleShareInKind kind, const char *bytes, size_t len, void *ud)
{
    AxlConsoleShareSession *c  = (AxlConsoleShareSession *)ud;
    AxlConsoleShare        *sh = c->sh;

    /* Once muted, keys would reach whatever reads the console next (the
       boot manager), which is not the session's to drive. */
    if (sh->dev == NULL || sh->muted) {
        return;
    }
    if (!axl_console_share_input_route(&c->pend, kind, bytes, len, share_input_take, sh)) {
        SHARE_DEBUG(sh, "input dropped (%zu bytes): the session's pending input is full "
                  "(%llu bytes dropped in all)", len, (unsigned long long)c->pend.dropped);
    }
}

/* Per session, each tick: what waited for room first, then whatever the
   reassembler resolves on its timeout (which queues behind it). */
static void
share_tick_input(AxlConsoleShareSlot *s, void *ud)
{
    AxlConsoleShareSession *c = (AxlConsoleShareSession *)s->chan;

    if (c->sh->dev != NULL) {
        axl_console_share_pend_drain(&c->pend, share_input_take, c->sh);
    }
    axl_console_share_input_tick(&s->in, *(const uint64_t *)ud, share_on_input, c);
}

// ---------------------------------------------------------------------------
// Fit
// ---------------------------------------------------------------------------

/* Fit this session's terminal to the console as it is now. Owed a repaint (or
   the notice) either way: the region, or the whole screen, has to change. A
   repaint already part-way out finishes first -- cutting it would cut an
   escape sequence -- and is then taken again at the new fit. */
static void
share_refit(AxlConsoleShareSession *c)
{
    AxlConsoleShare   *sh  = c->sh;
    AxlConsoleShareFit was = c->fit;

    c->fit    = axl_console_share_fit(sh->fit_cols, sh->fit_rows, c->term_cols, c->term_rows);
    c->notice = c->fit == AXL_CONSOLE_SHARE_FIT_SMALLER;
    if (c->rp != NULL) {
        c->retake = true;
    }
    if (axl_console_share_table_mark_behind(&sh->table, c) || was != c->fit) {
        SHARE_DEBUG(sh, "a %ux%u terminal %s the %ux%u console",
                  (unsigned)c->term_cols, (unsigned)c->term_rows,
                  c->fit == AXL_CONSOLE_SHARE_FIT_SMALLER   ? "is held: smaller than"
                  : c->fit == AXL_CONSOLE_SHARE_FIT_LARGER ? "is confined to"
                                                           : "matches",
                  (unsigned)sh->fit_cols, (unsigned)sh->fit_rows);
    }
}

static void
share_refit_one(AxlConsoleShareSlot *s, void *ud)
{
    (void)ud;
    share_refit((AxlConsoleShareSession *)s->chan);
}

/* The console changed size (a `mode` in the Shell): every session's fit may
   have changed with it. Returns whether it did. */
static bool
share_fit_sync(AxlConsoleShare *sh)
{
    uint32_t cols = 0;
    uint32_t rows = 0;

    axl_console_device_get_size(sh->dev, &cols, &rows);
    if (cols == sh->fit_cols && rows == sh->fit_rows) {
        return false;
    }
    sh->fit_cols = cols;
    sh->fit_rows = rows;
    axl_console_share_table_each(&sh->table, AXL_CONSOLE_SHARE_SEL_ANY, share_refit_one, NULL);
    return true;
}

/* A held session's screen: the notice, once per refit. One write; a session
   that cannot take it now gets it once it is writable. */
static void
share_write_notice(AxlConsoleShareSession *c)
{
    AxlConsoleShare *sh = c->sh;
    /* The longest notice -- a 32-byte name, every size 10 digits -- is
       about 315 bytes. */
    char             text[384];

    if (!c->notice) {
        return;
    }
    size_t n = axl_console_share_held_notice(text, sizeof(text), sh->cfg.name,
                                             c->cfg.view_only, sh->fit_cols, sh->fit_rows,
                                             c->term_cols, c->term_rows);
    if (n == 0) {
        c->notice = false;   /* cannot happen (see above); a write is never 0 bytes */
        return;
    }
    AxlConsoleShareWr r = share_write(text, n, c);
    if (r == AXL_CONSOLE_SHARE_WR_OK) {
        c->notice = false;
        c->region = false;   /* the notice resets it */
    } else if (r == AXL_CONSOLE_SHARE_WR_BUSY) {
        c->blocked = true;
    } else {
        share_refused_for_good(c, r);
    }
}

// ---------------------------------------------------------------------------
// The share
// ---------------------------------------------------------------------------

int
axl_console_share_new(AxlLoop *loop, const AxlConsoleShareConfig *cfg, AxlConsoleShare **out)
{
    if (loop == NULL || cfg == NULL || out == NULL) {
        return AXL_INVALID;
    }
    *out = NULL;

    AxlConsoleShare *sh = axl_calloc(1, sizeof(*sh));
    if (sh == NULL) {
        return AXL_NO_RESOURCES;
    }
    sh->cfg  = *cfg;
    sh->loop = loop;
    if (sh->cfg.name == NULL) {
        sh->cfg.name = "console";
    }

    AxlConsoleVtEncConfig ecfg = {
        .sink     = share_enc_sink,
        .user     = sh,
        .coalesce = true,
    };
    sh->enc = axl_console_vt_enc_new(&ecfg);
    if (sh->enc == NULL) {
        axl_free(sh);
        return AXL_NO_RESOURCES;
    }
    sh->inner = axl_console_vt_enc_ops(sh->enc, &sh->inner_user);
    share_wrap_ops(sh);
    int rc = axl_console_device_install(&sh->wrap, sh, &sh->cfg.device, &sh->dev);
    if (rc != AXL_OK) {
        axl_console_vt_enc_free(sh->enc);
        axl_free(sh);
        return rc;
    }
    sh->con = AXL_CONSOLE_SHARE_CON_TAKEN;
    /* Passthrough takes the physical console's size, which is whatever the
       firmware chose; the screen model must repaint at exactly that. */
    uint32_t cols = 0;
    uint32_t rows = 0;
    axl_console_device_get_size(sh->dev, &cols, &rows);
    axl_console_vt_enc_set_size(sh->enc, cols, rows);
    share_fit_sync(sh);

    if (sh->cfg.tick_ms != 0) {
        sh->tick = axl_loop_add_timer(loop, sh->cfg.tick_ms, share_on_timer, sh);
        if (sh->tick == 0) {
            /* Nothing has called into the device yet but its install: give
               it straight back. A device that will not go keeps the share,
               which the caller cannot reach -- the same stuck state a later
               free reports, and as rare. */
            if (axl_console_share_free(sh) != AXL_OK) {
                SHARE_ERROR(sh, "a console share whose timer failed could not give the "
                          "console back");
            }
            return AXL_NO_RESOURCES;
        }
    }
    *out = sh;
    return AXL_OK;
}

/* A release that must wait for a console call in flight: one DEBUG line a
   second at most. */
static void
share_release_waits(AxlConsoleShare *sh)
{
    uint32_t more = 0;

    if (axl_console_share_ratelimit(&sh->inflight_rl, axl_time_get_ms(), SHARE_LOG_PERIOD_MS,
                                    &more)) {
        SHARE_DEBUG(sh, "a console call is in flight; releasing on a later tick (%u more since "
                  "the last report)", (unsigned)more);
    }
}

int
axl_console_share_release(AxlConsoleShare *sh)
{
    if (sh == NULL) {
        return AXL_INVALID;
    }
    sh->muted = true;
    if (sh->con == AXL_CONSOLE_SHARE_CON_NONE) {
        return AXL_OK;
    }
    /* Not while one of our ops is part-way: the encoder it is running in is
       freed by the release. */
    if (!axl_console_share_snapshot_allowed(sh->in_op)) {
        share_release_waits(sh);
        return AXL_BUSY;
    }
    /* Device first: it reports ops into the encoder until it is gone. AXL_BUSY
       (a call into the device is in flight -- the tick preempted the console)
       changes nothing, and the caller retries. A device the firmware would not
       let go of still calls into the encoder and into this image, so both the
       handle and the encoder are KEPT: the next attempt resumes on the same
       handle, and until one succeeds the image must not unload. */
    int                    rc = axl_console_device_uninstall(sh->dev);
    AxlConsoleShareRelease r  = axl_console_share_con_drop(&sh->con, rc);

    if (r == AXL_CONSOLE_SHARE_REL_RETRY) {
        share_release_waits(sh);
        return rc;
    }
    if (r == AXL_CONSOLE_SHARE_REL_STUCK) {
        SHARE_ERROR(sh, "the console take-over could not be undone (%d); it stays in "
                  "place until a later release succeeds", rc);
        return rc;
    }
    sh->dev = NULL;
    axl_console_vt_enc_free(sh->enc);
    sh->enc = NULL;
    return AXL_OK;
}

static void
share_close_slot(AxlConsoleShareSlot *s, void *ud)
{
    (void)ud;
    axl_console_share_session_close((AxlConsoleShareSession *)s->chan);
}

int
axl_console_share_free(AxlConsoleShare *sh)
{
    if (sh == NULL) {
        return AXL_OK;
    }
    if (sh->tick != 0) {
        axl_loop_remove_source(sh->loop, sh->tick);
        sh->tick = 0;
    }
    int rc = axl_console_share_release(sh);
    if (rc != AXL_OK) {
        return rc;
    }
    axl_console_share_table_each(&sh->table, AXL_CONSOLE_SHARE_SEL_ANY, share_close_slot, NULL);
    axl_free(sh);
    return AXL_OK;
}

AxlConsoleDevice *
axl_console_share_device(AxlConsoleShare *sh)
{
    return sh != NULL ? sh->dev : NULL;
}

void
axl_console_share_get_size(const AxlConsoleShare *sh, uint32_t *cols, uint32_t *rows)
{
    if (cols != NULL) {
        *cols = sh != NULL ? sh->fit_cols : 0;
    }
    if (rows != NULL) {
        *rows = sh != NULL ? sh->fit_rows : 0;
    }
}

void
axl_console_share_mute(AxlConsoleShare *sh)
{
    if (sh != NULL) {
        sh->muted = true;
    }
}

bool
axl_console_share_muted(const AxlConsoleShare *sh)
{
    return sh != NULL && sh->muted;
}

void
axl_console_share_tick(AxlConsoleShare *sh)
{
    if (sh == NULL || sh->dev == NULL) {
        return;
    }
    uint64_t now = axl_time_get_ms();

    /* Bytes the encoder flushed inside an op reached no one: everybody is
       owed a repaint, and what is buffered now continues a stream nobody
       has. */
    if (sh->overflow) {
        sh->overflow = false;
        axl_console_share_table_each(&sh->table, AXL_CONSOLE_SHARE_SEL_LIVE,
                                     share_mark_live_behind, NULL);
    }
    /* Once muted, the console's size is not the sessions' business: the
       firmware's next owner may reshape it while goodbyes leave. */
    if (share_fit_sync(sh) && !sh->muted && sh->cfg.on_resize != NULL) {
        sh->cfg.on_resize(sh->cfg.ctx, sh->fit_cols, sh->fit_rows);
    }
    bool between_ops = axl_console_share_snapshot_allowed(sh->in_op);
    if (between_ops && !sh->muted) {
        axl_console_vt_enc_flush(sh->enc);
    }
    /* Muted, a session's keys are dropped (share_on_input), queued ones
       included. */
    if (!sh->muted) {
        axl_console_share_table_each(&sh->table, AXL_CONSOLE_SHARE_SEL_ANY, share_tick_input,
                                     &now);
    }
    if (between_ops && !sh->muted) {
        axl_console_share_table_each(&sh->table, AXL_CONSOLE_SHARE_SEL_BEHIND,
                                     share_repaint_one, NULL);
    }
}

static bool
share_on_timer(void *data)
{
    axl_console_share_tick((AxlConsoleShare *)data);
    return AXL_SOURCE_CONTINUE;
}

size_t
axl_console_share_session_count(const AxlConsoleShare *sh)
{
    return sh != NULL ? axl_console_share_table_count(&sh->table) : 0;
}

static void
share_each_one(AxlConsoleShareSlot *s, void *ud)
{
    const ShareEach        *e = (const ShareEach *)ud;
    AxlConsoleShareSession *c = (AxlConsoleShareSession *)s->chan;

    e->fn(c, c->cfg.ctx, e->ud);
}

void
axl_console_share_foreach(AxlConsoleShare *sh, AxlConsoleShareSessionFn fn, void *ud)
{
    if (sh == NULL || fn == NULL) {
        return;
    }
    ShareEach e = { fn, ud };
    axl_console_share_table_each(&sh->table, AXL_CONSOLE_SHARE_SEL_ANY, share_each_one, &e);
}

// ---------------------------------------------------------------------------
// Sessions
// ---------------------------------------------------------------------------

int
axl_console_share_session_open(AxlConsoleShare *sh, const AxlConsoleShareSessionConfig *cfg,
                               AxlConsoleShareSession **out)
{
    if (sh == NULL || cfg == NULL || cfg->write == NULL || out == NULL) {
        return AXL_INVALID;
    }
    *out = NULL;
    if (sh->muted) {
        return AXL_DENIED;   /* nothing would ever paint it */
    }

    AxlConsoleShareSession *c = axl_calloc(1, sizeof(*c));
    if (c == NULL) {
        return AXL_NO_RESOURCES;
    }
    c->sh  = sh;
    c->cfg = *cfg;
    if (c->cfg.write_max == 0) {
        c->cfg.write_max = SHARE_WRITE_MAX_DEFAULT;
    }
    if (c->cfg.piece_max == 0) {
        c->cfg.piece_max = SHARE_PIECE_MAX_DEFAULT;
    }
    if (c->cfg.write_max < SHARE_PIECE_MIN) {
        c->cfg.write_max = SHARE_PIECE_MIN;
    }
    if (c->cfg.piece_max < SHARE_PIECE_MIN) {
        c->cfg.piece_max = SHARE_PIECE_MIN;
    }
    if (c->cfg.piece_max > c->cfg.write_max) {
        c->cfg.piece_max = c->cfg.write_max;
    }
    c->term_cols = cfg->cols;
    c->term_rows = cfg->rows;
    c->slot      = axl_console_share_table_add(&sh->table, c);
    if (c->slot == NULL) {
        axl_free(c);
        return AXL_NO_RESOURCES;
    }
    /* BEHIND from birth: the tick repaints it as its first output (or, for a
       terminal smaller than the console, writes the notice). */
    share_refit(c);
    *out = c;
    return AXL_OK;
}

void
axl_console_share_session_close(AxlConsoleShareSession *s)
{
    if (s == NULL) {
        return;
    }
    axl_console_share_table_remove(&s->sh->table, s);
    axl_console_share_pend_free(&s->pend);
    axl_free(s->rp);
    axl_free(s);
}

/* The repaint itself waits for the tick, which knows whether an op is in
   flight. */
void
axl_console_share_session_writable(AxlConsoleShareSession *s)
{
    if (s != NULL) {
        s->blocked = false;
    }
}

void
axl_console_share_session_set_size(AxlConsoleShareSession *s, uint32_t cols, uint32_t rows)
{
    if (s == NULL) {
        return;
    }
    s->term_cols = cols;
    s->term_rows = rows;
    share_refit(s);
}

void
axl_console_share_session_input(AxlConsoleShareSession *s, const void *bytes, size_t len)
{
    if (s == NULL || s->cfg.view_only || s->sh->dev == NULL || s->sh->muted) {
        return;
    }
    axl_console_share_input_feed(&s->slot->in, (const uint8_t *)bytes, len, axl_time_get_ms(),
                                 share_on_input, s);
}

int
axl_console_share_session_farewell(AxlConsoleShareSession *s, const char *text)
{
    char text_buf[SHARE_FAREWELL_MAX];

    if (s == NULL || text == NULL) {
        return AXL_INVALID;
    }
    if (s->dead) {
        return AXL_NOT_FOUND;
    }
    size_t n = axl_console_share_farewell_text(text_buf, sizeof(text_buf), s->region, text);
    if (n == 0) {
        return AXL_INVALID;   /* nothing written: a shorter line may follow */
    }
    /* Nothing more from the library: the last word is this one. */
    s->dead = true;
    return s->cfg.write(s->cfg.ctx, text_buf, n);
}
