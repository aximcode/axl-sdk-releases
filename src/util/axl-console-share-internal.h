/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/**
 * @file axl-console-share-internal.h
 * @brief Internal: the pure half of AxlConsoleShare, the binding that shares
 *        one console among several remote sessions.
 *
 * Everything here is arithmetic on bytes and a small table: no UEFI, no
 * I/O, no allocation beyond the pending-input buffer, no clock of its own
 * (every entry point is handed "now" in milliseconds).  That is what lets it
 * be unit-tested exactly.  Not a public header.
 *
 * The pieces:
 *
 *  - an input reassembler (AxlConsoleShareInput), which turns the arbitrary
 *    packet boundaries of a session's byte stream into whole keystrokes for
 *    axl_console_input_inject_text(), which treats every call as
 *    self-contained and so mis-reads an escape sequence or a UTF-8
 *    character cut in two;
 *  - the slot table (AxlConsoleShareTable), the set of sessions that are
 *    watching the console, each either live or BEHIND;
 *  - the rule for when a late joiner or a recovered session may be handed
 *    a repaint (axl_console_share_snapshot_allowed()), the repaint's own
 *    progress, and how one flush of console output reaches one session
 *    (axl_console_share_fan_write());
 *  - a per-session pending-input queue (AxlConsoleSharePend) that holds what
 *    the console's 63-key ring cannot take yet, in order and in whole runs;
 *  - the take-over's release bookkeeping, a log rate limiter, and the fit of
 *    a session's terminal to the console it shows.
 */

#ifndef AXL_CONSOLE_SHARE_INTERNAL_H
#define AXL_CONSOLE_SHARE_INTERNAL_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include <axl/axl-console-share.h>   /* AXL_CONSOLE_SHARE_SESSIONS_MAX */

/** How long an incomplete trailing escape sequence or UTF-8 character is
 *  held waiting for its remainder before it is given up on.
 *
 *  The cost is paid by exactly one key: a bare Esc, which cannot be told
 *  from the start of a sequence and so reaches the Shell this much late.
 *  The benefit is a sequence split across two packets (an MTU boundary, a
 *  coalescing middlebox) being read as the arrow key it is, not as Esc,
 *  '[' and 'A'.
 *
 *  100 ms, from how other software that faces the same ambiguity is tuned:
 *  readline waits 500 ms (keyseq-timeout), tmux defaults to 500 ms
 *  (escape-time) and is routinely cut to 10-50 ms, vim's defaults.vim uses
 *  100 ms (ttimeoutlen), neovim 50 ms, fish 30 ms, zsh 400 ms (KEYTIMEOUT).
 *  Those are tuned for serial lines and slow links, where the bytes of one
 *  sequence really can be far apart.  Here a remote client writes a whole
 *  sequence in one packet (an SSH client, in one channel-data packet), so a
 *  split is the rare case and the gap inside it is network jitter, not a
 *  typing delay; 100 ms covers a slow WAN's jitter while a bare Esc stays
 *  under the roughly 100 ms a person perceives as instant. */
#define AXL_CONSOLE_SHARE_ESC_TIMEOUT_MS    100

/** Longest escape sequence the reassembler will hold: room for the longest
 *  key a terminal sends, modifyOtherKeys' ESC [ 27 ; 5 ; 9 ~ (10 bytes) and
 *  CSI-u's ESC [ 127 ; 5 u, with some to spare.  A longer one is malformed
 *  and is dropped. */
#define AXL_CONSOLE_SHARE_INPUT_PEND_MAX    16

/** Most bytes of an overlong escape sequence that are swallowed before the
 *  reassembler gives up skipping and treats what follows as ordinary input,
 *  so a stream of parameter bytes cannot silence a session indefinitely. */
#define AXL_CONSOLE_SHARE_DISCARD_MAX       64

/** Most sessions the slot table holds at once. */
#define AXL_CONSOLE_SHARE_SLOTS_MAX         AXL_CONSOLE_SHARE_SESSIONS_MAX

/**
 * Per-session input reassembly state.  Zero-initialise before first use
 * (`AxlConsoleShareInput in = {0};`); there is no init function and nothing
 * to free.
 */
typedef struct {
    uint8_t  pend[AXL_CONSOLE_SHARE_INPUT_PEND_MAX]; ///< held bytes: an unfinished escape or UTF-8 sequence
    size_t   npend;                     ///< bytes in pend[]
    uint64_t pend_since_ms;             ///< when the last byte joined pend[] / was skipped, or the last CR was seen
    bool     last_cr;                   ///< the previous byte was CR, so an LF now is its CRLF tail
    bool     discarding;                ///< an overlong sequence is being skipped up to its final byte
    uint8_t  ndiscard;                  ///< bytes skipped so far in this overlong sequence
} AxlConsoleShareInput;

/** What an emitted run is. */
typedef enum {
    AXL_CONSOLE_SHARE_IN_TEXT,   ///< bytes for axl_console_input_inject_text(): whole sequences only
    AXL_CONSOLE_SHARE_IN_CTRL    ///< one control key; bytes[0] is the lower-case letter 'a'..'z'
} AxlConsoleShareInKind;

/**
 * Receives each run of reassembled input, in input order.
 *
 * @param kind   ///< AXL_CONSOLE_SHARE_IN_TEXT or AXL_CONSOLE_SHARE_IN_CTRL
 * @param bytes  ///< the run; NOT NUL-terminated, valid only during the call
 * @param len    ///< its length: >= 1; exactly 1 for AXL_CONSOLE_SHARE_IN_CTRL
 * @param ud     ///< the pointer given to axl_console_share_input_feed() /
 *               ///< axl_console_share_input_tick()
 *
 * A TEXT run is never split inside an escape sequence, an Alt chord or a
 * UTF-8 character, so each may be handed to inject_text() independently.
 * A CTRL run is meant for axl_console_input_inject_key_ex(0, letter, ...)
 * with the left-Control shift state (plus VALID) and the toggle state 0xC0
 * (AXL_CONSOLE_TOGGLE_KEYBOARD) -- the key inject_text() itself would make
 * of the control byte, as a USB keyboard reports it; it is a run of its own
 * only so the caller can order it (Ctrl-S) or let it jump the queue
 * (Ctrl-C).
 */
typedef void (*AxlConsoleShareInEmit)(AxlConsoleShareInKind kind, const char *bytes,
                                      size_t len, void *ud);

/**
 * @brief Feed one packet of session input through the reassembler.
 *
 * Applies, in order of precedence per byte:
 *  - CR becomes CR; LF becomes CR; an LF directly after a CR (even in an
 *    earlier packet) is swallowed, so CRLF is one Enter (the Shell takes
 *    only CR as Enter).  A CRLF whose halves arrive more than
 *    AXL_CONSOLE_SHARE_ESC_TIMEOUT_MS apart is two Enters;
 *  - 0x01..0x1A other than BS (0x08), TAB (0x09), LF and CR are control
 *    keys, emitted as AXL_CONSOLE_SHARE_IN_CTRL with the letter 'a'..'z'
 *    (0x03 gives 'c', 0x13 gives 's'); BS and TAB stay text, being keys the
 *    Shell already understands, and so do NUL (Ctrl-Space) and 0x1C..0x1F,
 *    which the decoder turns into their Ctrl chords;
 *  - ESC starts a sequence: ESC [ params final, or ESC O final, is held
 *    until complete and emitted whole.  One that outgrows
 *    AXL_CONSOLE_SHARE_INPUT_PEND_MAX is dropped through its final byte, the
 *    skip ending early at a control byte, a byte >= 0x7f,
 *    AXL_CONSOLE_SHARE_ESC_TIMEOUT_MS of silence or
 *    AXL_CONSOLE_SHARE_DISCARD_MAX bytes.  A sequence broken off by a control
 *    or non-ASCII byte is emitted as the keys it was (the same as when it
 *    times out), and the byte is then processed afresh.  Its bytes end the
 *    run they join -- text earlier in the same packet coalesces with them
 *    -- so nothing typed after the break is glued onto the sequence.
 *    An Alt chord is ESC and its key IN THE SAME PACKET, as a terminal
 *    sends it: ESC and a control key (one of the bytes above that become
 *    AXL_CONSOLE_SHARE_IN_CTRL) is one Alt chord, emitted whole as text; ESC
 *    ESC ending a packet is one run (Alt+Esc); ESC and any other byte ends
 *    the hold, and that byte is processed afresh in the same run (an LF
 *    still becoming CR), where the decoder reads ESC and that key as one Alt
 *    chord.  An ESC held from an earlier packet is a bare Esc, a run of its
 *    own, whatever the next packet starts with -- Esc then Ctrl-C is still
 *    the break, Esc then x is two keys -- except '[' or 'O', which continue
 *    a sequence split across packets;
 *  - a UTF-8 lead byte is held until its continuation bytes arrive.
 *    Only well-formed UTF-8 is passed on: overlong forms, surrogates and
 *    code points above U+10FFFF are dropped here, because the console
 *    input decoder does not validate and would turn them into bogus keys.
 *    A stray continuation byte is dropped too;
 *  - everything else is text.
 *
 * Adjacent text is coalesced into one run.  Anything held for
 * AXL_CONSOLE_SHARE_ESC_TIMEOUT_MS or more is resolved first, exactly as
 * axl_console_share_input_tick() would have, and as a run of its own: a
 * stale ESC must not be glued to a following '[' and read back as a
 * sequence.
 *
 * @param in      ///< session state; must not be NULL
 * @param buf     ///< the packet bytes; may be NULL only when len is 0
 * @param len     ///< packet length
 * @param now_ms  ///< a monotonic millisecond clock
 * @param emit    ///< run sink; must not be NULL
 * @param ud      ///< passed through to emit
 */
void axl_console_share_input_feed(
    AxlConsoleShareInput  *in,
    const uint8_t         *buf,
    size_t                 len,
    uint64_t               now_ms,
    AxlConsoleShareInEmit  emit,
    void                  *ud);

/**
 * @brief Resolve held input that has waited long enough.
 *
 * Call from a periodic tick.  When something has been held for
 * AXL_CONSOLE_SHARE_ESC_TIMEOUT_MS or more, a held escape prefix (a lone
 * ESC, or ESC with its introducer and no final byte) is emitted as text, as
 * the keys it would have been without reassembly; a held partial UTF-8
 * character is dropped.  The "previous byte was CR" memory expires on the
 * same timeout, so an LF typed seconds after an Enter is a second Enter.  A
 * clock that has gone backwards counts as expired.
 *
 * @param in      ///< session state; must not be NULL
 * @param now_ms  ///< a monotonic millisecond clock
 * @param emit    ///< run sink; must not be NULL
 * @param ud      ///< passed through to emit
 */
void axl_console_share_input_tick(
    AxlConsoleShareInput  *in,
    uint64_t               now_ms,
    AxlConsoleShareInEmit  emit,
    void                  *ud);

/** One session watching the console. */
typedef struct {
    void                 *chan;    ///< the caller's session handle; the lookup key, never dereferenced
    AxlConsoleShareInput  in;      ///< this session's input reassembly state
    bool                  behind;  ///< fell behind on output: skipped by the fan-out until repainted
    bool                  used;    ///< slot is occupied (table internals)
    uint32_t              seq;     ///< admission order (table internals)
} AxlConsoleShareSlot;

/**
 * The slot table.  Zero-initialise before first use
 * (`AxlConsoleShareTable t = {0};`); there is nothing to free.  A removal
 * leaves the slot reusable and never moves another session, so a pointer to
 * a live session stays valid until that session is removed.
 */
typedef struct {
    AxlConsoleShareSlot slots[AXL_CONSOLE_SHARE_SLOTS_MAX];  ///< storage
    uint32_t            next_seq;                            ///< admission counter (table internals)
} AxlConsoleShareTable;

/** Which sessions axl_console_share_table_each() visits. */
typedef enum {
    AXL_CONSOLE_SHARE_SEL_LIVE,     ///< not BEHIND: the ones a fan-out writes to
    AXL_CONSOLE_SHARE_SEL_BEHIND,   ///< BEHIND: the ones owed a repaint
    AXL_CONSOLE_SHARE_SEL_ANY       ///< all of them
} AxlConsoleShareSel;

/** Per-session callback for axl_console_share_table_each().
 *  May call axl_console_share_table_remove() on any session, including the
 *  one it was handed.  Must not use that pointer after removing it. */
typedef void (*AxlConsoleShareSlotFn)(AxlConsoleShareSlot *s, void *ud);

/**
 * @brief Admit a session.
 *
 * The new session starts BEHIND: it owes a snapshot before it may
 * receive live output, which is how a late join and a recovery are the
 * same path.  Its input state starts zeroed.
 *
 * @param t     ///< the table
 * @param chan  ///< the caller's session handle; must not be NULL
 * @return the session, or NULL when chan is NULL, already present, or
 *         the table is full (AXL_CONSOLE_SHARE_SLOTS_MAX)
 */
AxlConsoleShareSlot *axl_console_share_table_add(AxlConsoleShareTable *t, void *chan);

/**
 * @brief Remove a session.
 *
 * Safe from inside an axl_console_share_table_each() callback; the session
 * is not visited afterwards if it had not been yet.
 *
 * @param t     ///< the table
 * @param chan  ///< the handle given to axl_console_share_table_add()
 * @return true if a session was removed, false if chan is not present
 */
bool axl_console_share_table_remove(AxlConsoleShareTable *t, void *chan);

/**
 * @brief Look a session up by its handle.
 *
 * @param t     ///< the table
 * @param chan  ///< the handle given to axl_console_share_table_add()
 * @return the session, or NULL
 */
AxlConsoleShareSlot *axl_console_share_table_find(AxlConsoleShareTable *t, void *chan);

/**
 * @brief Mark a session BEHIND: skipped by AXL_CONSOLE_SHARE_SEL_LIVE until
 *        cleared.
 *
 * @param t     ///< the table
 * @param chan  ///< the handle given to axl_console_share_table_add()
 * @return true if the session exists
 */
bool axl_console_share_table_mark_behind(AxlConsoleShareTable *t, void *chan);

/**
 * @brief Clear BEHIND: the session is live again.
 *
 * @param t     ///< the table
 * @param chan  ///< the handle given to axl_console_share_table_add()
 * @return true if the session exists
 */
bool axl_console_share_table_clear_behind(AxlConsoleShareTable *t, void *chan);

/**
 * @brief Visit the selected sessions in admission order.
 *
 * Removal during the walk is safe.  A session added during the walk is
 * not visited by it.  A session that changes state during the walk is
 * judged by its state when its turn comes.
 *
 * @param t    ///< the table
 * @param sel  ///< which sessions
 * @param fn   ///< called once per visited session
 * @param ud   ///< passed through to fn
 */
void axl_console_share_table_each(
    AxlConsoleShareTable  *t,
    AxlConsoleShareSel     sel,
    AxlConsoleShareSlotFn  fn,
    void                  *ud);

/**
 * @brief How many sessions the table holds.
 *
 * @param t  ///< the table
 * @return the count, BEHIND ones included
 */
size_t axl_console_share_table_count(const AxlConsoleShareTable *t);

/**
 * @brief May a join or repaint snapshot be taken now?
 *
 * Snapshotting the screen model while a console operation is part-way
 * through changing it would capture a torn screen, so the caller counts
 * operations in flight and defers the snapshot to its next tick while any
 * are.
 *
 * @param in_op  ///< operations currently in flight on the console binding
 * @return true when in_op is 0
 */
bool axl_console_share_snapshot_allowed(unsigned in_op);

/**
 * A session's repaint in progress: the bookkeeping only.  The bytes are the
 * caller's (a snapshot of the screen model), handed back in on every
 * axl_console_share_repaint_drain() call.  Zero-initialise; nothing to free.
 */
typedef struct {
    size_t   len;     ///< repaint length
    size_t   off;     ///< bytes already accepted by the sink
    uint64_t gen;     ///< the console's op generation when it was taken
    bool     active;  ///< a repaint is being written
} AxlConsoleShareRepaint;

/** What a drain step decided. */
typedef enum {
    AXL_CONSOLE_SHARE_RP_REJOIN,    ///< all written, and nothing changed since the snapshot:
                                    ///< the session may rejoin the live stream
    AXL_CONSOLE_SHARE_RP_RETAKE,    ///< all written, but the console changed meanwhile: the
                                    ///< repaint is stale, so take a fresh one
    AXL_CONSOLE_SHARE_RP_BLOCKED,   ///< the sink refused part-way; resume on writable
    AXL_CONSOLE_SHARE_RP_FAILED     ///< the sink refused for good, or is already closed
} AxlConsoleShareRpResult;

/** What one sink write did: all of it queued, none (try again after the
    sink's writable), none because the sink is already closed, or none
    ever for any other reason (the sink must be closed). */
typedef enum {
    AXL_CONSOLE_SHARE_WR_OK,
    AXL_CONSOLE_SHARE_WR_BUSY,
    AXL_CONSOLE_SHARE_WR_FAILED,
    AXL_CONSOLE_SHARE_WR_GONE
} AxlConsoleShareWr;

/**
 * @brief Must a sink whose write was refused be closed by the caller?
 * Only a refusal for good that left the sink open: a BUSY sink owes
 * a writable and recovers, a GONE one is already closed (its close hook is
 * coming), and leaving a FAILED one open would leave the session skipped
 * for ever with its client still connected.
 * @param r  ///< the refused write's result
 * @return true for AXL_CONSOLE_SHARE_WR_FAILED only
 */
bool axl_console_share_close_on(AxlConsoleShareWr r);

/** What giving the console back came to. */
typedef enum {
    AXL_CONSOLE_SHARE_REL_RETRY,     ///< a call into the console is in flight: nothing changed, try next tick
    AXL_CONSOLE_SHARE_REL_RELEASED,  ///< the firmware has its console back
    AXL_CONSOLE_SHARE_REL_STUCK      ///< the firmware would not let go: the console is still taken
} AxlConsoleShareRelease;

/**
 * @brief Read the console device's uninstall status as a release outcome.
 * @param rc  ///< what axl_console_device_uninstall() returned
 * @return AXL_CONSOLE_SHARE_REL_RETRY for AXL_BUSY,
 *         AXL_CONSOLE_SHARE_REL_RELEASED for AXL_OK, and
 *         AXL_CONSOLE_SHARE_REL_STUCK for anything else -- never "released"
 *         when it was not
 */
AxlConsoleShareRelease axl_console_share_release_of(int rc);

/**
 * @brief Assemble the last bytes a session is sent: a farewell line.
 *
 * The line goes on a line of its own (CRLF before and after) and erases to
 * its end (ESC [ K), so no text the console left on that row trails it. A
 * session whose larger terminal is confined to a scroll region first has the
 * region reset (ESC [ r) so its user's own shell gets the whole terminal
 * back -- between DECSC and DECRC (ESC 7, ESC 8), because DECSTBM homes the
 * cursor and the line would otherwise land on row 2 over the console's
 * image instead of below it.
 *
 * @param buf     ///< receives the bytes, NUL-terminated
 * @param cap     ///< size of buf, in bytes
 * @param region  ///< the session's terminal is confined to a scroll region
 * @param text    ///< the line, unframed
 * @return the length written (without the NUL); 0, with buf set to "", if
 *         it does not fit -- never a sequence cut short
 */
size_t axl_console_share_farewell_text(char *buf, size_t cap, bool region, const char *text);

/** What the binding holds of the console take-over. */
typedef enum {
    AXL_CONSOLE_SHARE_CON_NONE,    ///< nothing: never taken, or given back
    AXL_CONSOLE_SHARE_CON_TAKEN,   ///< taken, serving
    AXL_CONSOLE_SHARE_CON_STUCK    ///< an uninstall failed for good: the device is still
                                   ///< live, calling into this image and its encoder
} AxlConsoleShareCon;

/**
 * @brief Apply one uninstall attempt to the take-over's state.
 *
 * A busy device changes nothing.  AXL_OK gives the console back: the state
 * becomes AXL_CONSOLE_SHARE_CON_NONE, and only then may the caller drop the
 * device handle and free the encoder.  Anything else is
 * AXL_CONSOLE_SHARE_CON_STUCK, and the handle and the encoder must both be
 * KEPT: the device still calls into them, and a later attempt on the same
 * handle resumes where this one stopped.  Dropping the handle on a failure
 * would make that later attempt an uninstall of NULL -- which reports AXL_OK
 * -- and the image would then be unloaded under a live take-over.  Call only
 * while the state is not AXL_CONSOLE_SHARE_CON_NONE: there is nothing to
 * uninstall then.
 *
 * @param c   ///< [in,out] the state
 * @param rc  ///< what axl_console_device_uninstall() returned
 * @return the attempt's outcome, as axl_console_share_release_of() reads @a rc
 */
AxlConsoleShareRelease axl_console_share_con_drop(AxlConsoleShareCon *c, int rc);

/**
 * Write one piece, all or nothing.
 *
 * @param bytes  ///< the piece; valid only during the call
 * @param len    ///< its length, >= 1
 * @param ud     ///< passed through from axl_console_share_repaint_drain()
 *               ///< or axl_console_share_fan_write()
 */
typedef AxlConsoleShareWr (*AxlConsoleSharePieceFn)(const char *bytes, size_t len, void *ud);

/**
 * @brief Where a piece of a repaint may end.
 *
 * @a bytes starts between whole units (a repaint's start, or a previous
 * piece's end). Returns the largest n <= @a max such that the first n
 * bytes end between whole units -- never inside a UTF-8 character, and
 * never inside an escape sequence: CSI (ESC [ ... final 0x40-0x7E), a
 * string (OSC ESC ], DCS ESC P, APC ESC _, PM ESC ^, SOS ESC X: to BEL or
 * ST, ESC backslash), an nF escape (ESC, intermediates 0x20-0x2F, final),
 * or a two-byte escape. When the first unit alone is longer than @a max it
 * is returned whole (n > @a max), so a piece always makes progress. @a len
 * <= @a max returns @a len: the end of a snapshot is a boundary.
 *
 * The rules read WELL-FORMED output, which is what the encoder writes (its
 * text has no control bytes, and it writes no strings): a sequence aborted
 * by CAN/SUB/ESC, or a string never terminated, is not recognised as such,
 * and an unterminated one runs to the end of @a bytes.
 *
 * @param bytes  ///< the rest of the repaint
 * @param len    ///< its length
 * @param max    ///< the most one piece should carry, >= 1
 * @return the piece's length, 1..len (0 only for @a len 0)
 */
size_t axl_console_share_piece_end(const char *bytes, size_t len, size_t max);

/**
 * @brief Start a repaint of @a len bytes taken at op generation @a gen.
 *
 * @param r    ///< the session's repaint state
 * @param len  ///< length of the snapshot the caller now holds
 * @param gen  ///< the console's op generation at the snapshot
 */
void axl_console_share_repaint_begin(AxlConsoleShareRepaint *r, size_t len, uint64_t gen);

/**
 * @brief Write what is left of a repaint, and judge it once it is all out.
 *
 * Writes @a bytes from where the last call stopped, in pieces of at most
 * @a piece bytes, until all of it is accepted or a write is refused.  A
 * repaint refused part-way is RESUMED by the next call rather than started
 * over: one longer than the sink's queue could otherwise never finish.
 *
 * Resuming has a cost the verdict pays: the console kept changing while the
 * session was stalled, and the bytes being finished describe the screen as
 * it WAS.  So a repaint that is all out is judged against @a now_gen: equal
 * to its snapshot's generation, the session's screen is current
 * (AXL_CONSOLE_SHARE_RP_REJOIN); different, it is stale and the caller must
 * take a fresh snapshot and begin again (AXL_CONSOLE_SHARE_RP_RETAKE).
 * Either way the repaint is no longer active.  So is it after
 * AXL_CONSOLE_SHARE_RP_FAILED.
 *
 * @param r        ///< state from axl_console_share_repaint_begin(); must be active
 * @param bytes    ///< the snapshot, @a r->len bytes, the same every call
 * @param now_gen  ///< the console's op generation now
 * @param piece    ///< largest single write, >= 1
 * @param write    ///< the sink writer
 * @param ud       ///< passed through to write
 * @return the verdict; AXL_CONSOLE_SHARE_RP_FAILED also for an inactive @a r
 */
AxlConsoleShareRpResult axl_console_share_repaint_drain(
    AxlConsoleShareRepaint *r,
    const char             *bytes,
    uint64_t                now_gen,
    size_t                  piece,
    AxlConsoleSharePieceFn  write,
    void                   *ud);

/** What one flush did on one session. */
typedef enum {
    AXL_CONSOLE_SHARE_FAN_SENT,      ///< queued whole, in one write
    AXL_CONSOLE_SHARE_FAN_BEHIND,    ///< refused BUSY, nothing queued: the session is BEHIND
                                     ///< and waits for its writable
    AXL_CONSOLE_SHARE_FAN_TOO_BIG,   ///< longer than the sink limit, nothing written: no
                                     ///< session can take it, so every one is repainted
    AXL_CONSOLE_SHARE_FAN_FAILED,    ///< refused for good, nothing queued (close it)
    AXL_CONSOLE_SHARE_FAN_GONE       ///< the sink is already closed
} AxlConsoleShareFan;

/**
 * @brief Hand one flush of console output to one session, whole or not at
 *     all.
 * A flush ends between console operations, so it is a sequence of whole
 * escape sequences and characters; the session's stream stays well-formed
 * only if each flush reaches it entirely or not at all.  So this makes ONE
 * write of all @a len bytes, or none: a flush longer than @a limit (the
 * sink's queue limit, which a single write may never exceed) is not
 * attempted, and a refused write queued nothing.  A session that misses a
 * flush is BEHIND and is repainted from the screen model, which starts with
 * a clear, so what it missed never shows as a torn sequence.
 * @param bytes  ///< the flush; may be NULL only when len is 0
 * @param len    ///< its length; 0 writes nothing and is AXL_CONSOLE_SHARE_FAN_SENT
 * @param limit  ///< the most one write may carry
 * @param write  ///< the sink writer, all-or-nothing per call
 * @param ud     ///< passed through to write
 * @return the outcome
 */
AxlConsoleShareFan axl_console_share_fan_write(
    const char             *bytes,
    size_t                  len,
    size_t                  limit,
    AxlConsoleSharePieceFn  write,
    void                   *ud);

/** Bytes of pending input one session may hold: a long paste that the
 *  console's key ring cannot take at once waits here.  Generous on purpose
 *  -- an operator's paste of a script must not drop -- and per session, so
 *  one client cannot spend another's. */
#define AXL_CONSOLE_SHARE_PEND_BYTES    (64u * 1024u)

/**
 * A session's pending input: runs from the reassembler, kept whole and in
 * order, CTRL keys included, until the console takes them.  The record
 * framing keeps each run's boundary, because the console decoder treats
 * each call as self-contained: two runs glued into one call could read a
 * timed-out escape prefix and the next run's first byte as one sequence.
 * Zero-initialise.  The AXL_CONSOLE_SHARE_PEND_BYTES buffer is allocated by
 * the first push, so a session that never has to wait costs only this
 * header; free it with axl_console_share_pend_free().
 */
typedef struct {
    uint8_t *buf;                  ///< records: kind (1), length (2, LE), bytes;
                                   ///< NULL until the first push
    size_t   head;                 ///< offset of the oldest record
    size_t   used;                 ///< bytes of records from head
    uint64_t dropped;              ///< input bytes refused because they did not fit
} AxlConsoleSharePend;

/**
 * Takes the front of one pending run.
 * @param kind   ///< AXL_CONSOLE_SHARE_IN_TEXT or AXL_CONSOLE_SHARE_IN_CTRL
 *               ///< (len 1, the letter)
 * @param bytes  ///< what is left of the run; valid only during the call
 * @param len    ///< its length, >= 1
 * @param ud     ///< passed through from axl_console_share_pend_drain()
 * @return how many bytes it took, 0..len.  Less than len stops the drain
 *         and keeps the rest, which is offered again by the next drain --
 *         so a TEXT taker must stop only between whole characters and
 *         sequences, and a CTRL taker takes all or nothing.
 */
typedef size_t (*AxlConsoleSharePendTake)(AxlConsoleShareInKind kind, const char *bytes,
                                          size_t len, void *ud);

/**
 * @brief Queue a run behind whatever is pending.
 * All or nothing: a run that does not fit whole is refused, counted in
 * @a p->dropped, and none of it is queued -- a run cut short could end
 * inside an escape sequence.  The first push allocates the buffer; when
 * that fails the run is refused and counted the same way.
 * @param p     ///< the queue
 * @param kind  ///< the run's kind
 * @param bytes ///< the run; copied
 * @param len   ///< its length, 1..65535
 * @return true when queued
 */
bool axl_console_share_pend_push(AxlConsoleSharePend *p, AxlConsoleShareInKind kind,
                                 const char *bytes, size_t len);

/**
 * @brief Is nothing pending?  New input must queue behind pending input,
 *     never overtake it.
 * @param p  ///< the queue
 * @return true when empty
 */
bool axl_console_share_pend_empty(const AxlConsoleSharePend *p);

/**
 * @brief Offer the pending runs, oldest first, until one is not taken whole.
 * @param p     ///< the queue
 * @param take  ///< the taker
 * @param ud    ///< passed through to take
 * @return true when the queue is now empty
 */
bool axl_console_share_pend_drain(AxlConsoleSharePend *p, AxlConsoleSharePendTake take,
                                  void *ud);

/**
 * @brief Does this control key act at once, ahead of input still waiting?
 *
 * Only Ctrl-C ('c'): the chord the Shell registers its break notify for,
 * acted on at the press as a pty's ISIG characters are.  Every other
 * control key is input like any other and keeps its place, as in a pty:
 * the UEFI editor reads ^S ^Q ^K ^U ^F as commands, and one that overtook a
 * paste would act part-way through it -- a ^Q could quit the editor and
 * type the rest of the paste at the prompt.
 *
 * @param letter  ///< the CTRL run's letter, 'a'..'z'
 * @return true for 'c' only
 */
bool axl_console_share_ctrl_bypasses(char letter);

/**
 * @brief May this control key go into the console's key ring now?
 *
 * A key's notifies fire when it is PUSHED, not when the guest reads it, so
 * a chord pushed behind keys the guest has not read yet acts before them.
 * The Shell's Ctrl-S is the case that bites: its notify halts output, and
 * the next key READ resumes it and is consumed -- one of the keys typed
 * before the Ctrl-S ('echo abcdef' + ^S in one write read as 'eho abcdef').
 * So an ordered control key waits until the guest has read everything
 * ahead of it (@a unread_keys 0), as at a keyboard typed at human speed.
 * A key with no notify loses nothing by waiting: it was going to be read
 * after those keys anyway.  A bypassing key
 * (axl_console_share_ctrl_bypasses()) never waits: Ctrl-C's break must
 * reach a command that is not reading.
 *
 * @param letter       ///< the CTRL run's letter, 'a'..'z'
 * @param unread_keys  ///< keys in the console's ring the guest has not read
 * @return true when the key may be injected now
 */
bool axl_console_share_ctrl_may_enter(char letter, size_t unread_keys);

/**
 * @brief Hand one reassembled run towards the console, in order.
 *
 * A bypassing control key (axl_console_share_ctrl_bypasses()) is offered to
 * @a take at once and never queued, whatever @a take answers: its notify
 * fires on the press even when the key itself is refused, and a second
 * offer would fire it twice.  Anything else -- text, or any other control
 * key -- is offered now only when nothing is pending, and what @a take
 * leaves is queued behind; with input already pending it is queued without
 * an offer, so it never overtakes what waits.
 *
 * @param p     ///< the session's pending input
 * @param kind  ///< the run's kind
 * @param bytes ///< the run
 * @param len   ///< its length, >= 1 (1 for AXL_CONSOLE_SHARE_IN_CTRL)
 * @param take  ///< the taker, as for axl_console_share_pend_drain()
 * @param ud    ///< passed through to take
 * @return false when what had to be queued did not fit and was dropped
 *         (counted in @a p->dropped)
 */
bool axl_console_share_input_route(AxlConsoleSharePend *p, AxlConsoleShareInKind kind,
                                   const char *bytes, size_t len,
                                   AxlConsoleSharePendTake take, void *ud);

/**
 * @brief Release the queue's buffer, dropping anything still pending.
 * The queue is then empty and may be used again.  NULL-safe, idempotent.
 * @param p  ///< the queue, or NULL
 */
void axl_console_share_pend_free(AxlConsoleSharePend *p);

/** A one-line-per-period log limiter.  Zero-initialise. */
typedef struct {
    uint64_t last_ms;     ///< when the last line was let through
    uint32_t suppressed;  ///< events held back since then
    bool     ever;        ///< a line has been let through
} AxlConsoleShareRateLimit;

/**
 * @brief Should this event get a log line?
 * The first event always does; after it, at most one per @a period_ms.
 * Events held back are counted, and the count is handed to the next line
 * let through (then reset), so a burst is reported as a number rather than
 * lost.
 * @param r           ///< the limiter
 * @param now_ms      ///< a monotonic millisecond clock
 * @param period_ms   ///< the least time between lines
 * @param suppressed  ///< [out] events held back since the last line, when
 *                    ///< this returns true; may be NULL
 * @return true when the caller should log
 */
bool axl_console_share_ratelimit(AxlConsoleShareRateLimit *r, uint64_t now_ms,
                                 uint64_t period_ms, uint32_t *suppressed);

/** How a session's terminal fits the console it shows. */
typedef enum {
    AXL_CONSOLE_SHARE_FIT_EXACT,    ///< the console's size, or no size given (taken as the console's)
    AXL_CONSOLE_SHARE_FIT_LARGER,   ///< at least as large both ways and larger one way: confined
    AXL_CONSOLE_SHARE_FIT_SMALLER   ///< smaller either way: held behind a notice until it grows
} AxlConsoleShareFit;

/**
 * @brief How a terminal of @a term_cols x @a term_rows fits a console of
 * @a con_cols x @a con_rows.
 *
 * The console is never reshaped for a session: other sessions and the local
 * screen show it too. A terminal that gives no size (0 either way: no pty,
 * or `ssh -tt` reading a pipe) is taken to be the console's size.
 *
 * @param con_cols   ///< the console's width
 * @param con_rows   ///< the console's height
 * @param term_cols  ///< the terminal's width, as the session reports it
 * @param term_rows  ///< the terminal's height
 * @return the fit
 */
AxlConsoleShareFit axl_console_share_fit(uint32_t con_cols, uint32_t con_rows,
                                         uint32_t term_cols, uint32_t term_rows);

/**
 * @brief What a repaint must start with for a terminal of this fit.
 *
 * A LARGER terminal gets a scroll region of the console's rows (DECSTBM
 * `ESC[1;<rows>r`), so a line feed on the console's last row scrolls those
 * rows and not the whole terminal; the rows below stay blank (the repaint
 * clears them, and nothing is written there). A terminal back at the
 * console's size gets the region reset (`ESC[r`) when one was set. Wider
 * terminals need nothing more: the encoder wraps at the console's width.
 *
 * @param buf         ///< receives the bytes, NUL-terminated
 * @param cap         ///< its size
 * @param fit         ///< the session's fit
 * @param con_rows    ///< the console's height
 * @param region_set  ///< a region was set on this terminal earlier
 * @return the length written; 0 when there is nothing to write or @a cap is
 *         too small for it (then nothing is written)
 */
size_t axl_console_share_fit_prefix(char *buf, size_t cap, AxlConsoleShareFit fit,
                                    uint32_t con_rows, bool region_set);

/**
 * @brief The screen a SMALLER terminal is shown instead of the console.
 *
 * Clears the terminal (resetting any scroll region) and says both sizes,
 * what to do, and -- unless the session is view-only -- that input still
 * reaches the console, each line headed `[<label>]`, the label cut at 32
 * bytes. The session gets no console output until it reports a size large
 * enough; then it is repainted.
 *
 * @param buf        ///< receives the bytes, NUL-terminated
 * @param cap        ///< its size
 * @param label      ///< the name each line is headed with, e.g. "sshd"; not NULL
 * @param view_only  ///< the session's input is not fed: no "what you type" line
 * @param con_cols   ///< the console's width
 * @param con_rows   ///< the console's height
 * @param term_cols  ///< the terminal's width
 * @param term_rows  ///< the terminal's height
 * @return the length written; 0 when @a cap is too small (nothing written)
 */
size_t axl_console_share_held_notice(char *buf, size_t cap, const char *label,
                                     bool view_only, uint32_t con_cols, uint32_t con_rows,
                                     uint32_t term_cols, uint32_t term_rows);

#endif /* AXL_CONSOLE_SHARE_INTERNAL_H */
