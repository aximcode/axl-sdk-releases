/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/**
 * @file axl-console-share.h
 * @brief One console, shared live with any number of remote viewers.
 *
 * AxlConsoleShare takes over the console (an AxlConsoleDevice feeding a VT
 * encoder) and serves it to SESSIONS: anything that can carry a VT byte
 * stream out and keystrokes in -- an SSH shell channel, a WebSocket, a
 * serial line. The transport is the caller's; the library sees each session
 * only as a write function, all or nothing per call, that may refuse
 * (AXL_BUSY) when the transport is full.
 *
 * What it does for every session, so no consumer has to:
 *
 *  - **Back-pressure without tearing.** Console output is flushed to every
 *    session whole, one write per flush. A session whose write is refused
 *    is marked BEHIND and skipped -- a stalled client never holds up the
 *    console or another viewer -- and once its transport has room again it
 *    is REPAINTED from the encoder's screen model, starting with a clear.
 *    So a slow client sees a jump, never a torn escape sequence. A new
 *    session starts BEHIND: joining and recovering are one path.
 *  - **Repaint pieces that are always well-formed.** A repaint goes out in
 *    pieces of at most the session's `piece_max` bytes, each ending between
 *    whole escape sequences AND whole UTF-8 characters, so a transport that
 *    requires valid UTF-8 per message (WebSocket TEXT) can send each piece
 *    as one message.
 *  - **Input reassembly.** Bytes the caller feeds for a session are
 *    reassembled into whole keystrokes (an escape sequence or UTF-8
 *    character split across packets is held until complete; CRLF is one
 *    Enter), and what the console's key ring cannot take yet waits in a
 *    per-session queue, in order. Ctrl-C jumps the queue, as a pty's
 *    interrupt does.
 *  - **Per-session size.** A session follows the console's size, or states
 *    its own terminal size: a larger terminal gets a scroll region of the
 *    console's rows, a smaller one a notice until it is enlarged.
 *  - **Console reshape.** When the console's text mode changes (a `mode`
 *    command, or the caller's own axl_console_text_set_mode), every session
 *    is refitted and repainted and the caller's resize callback is told the
 *    new size once.
 *  - **The op/tick race.** Console operations run at the Shell's TPL while
 *    the tick that flushes and snapshots runs at TPL_CALLBACK; the library
 *    counts operations in flight and never snapshots or flushes inside one.
 *
 * What stays the caller's: authentication, who may type (feed a session's
 * input or do not -- the library has no notion of roles), the transport and
 * its lifecycle, and when to stop.
 *
 * Everything runs on the caller's AxlLoop and nothing blocks. Not
 * thread-safe; one AxlConsoleShare per console (the device is a singleton).
 *
 * **Callbacks.** The write, close and resize callbacks run from inside the
 * share's tick (or a call the caller made). They must not free or release
 * the share; a close hook MAY close its own session at once
 * (axl_console_share_session_close()), which the share expects.
 *
 * **Logging.** The share logs a few DEBUG lines from inside its tick, under
 * the domain AxlConsoleShareConfig.name (a session falling behind, a release
 * waiting). A log line that reaches the console would re-enter the share in
 * the middle of a flush, so a consumer that enables DEBUG for that domain
 * must send its log somewhere other than ConOut (sshd sends it to a serial
 * port).
 */

#ifndef AXL_CONSOLE_SHARE_H
#define AXL_CONSOLE_SHARE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include <axl/axl-macros.h>
#include <axl/axl-console-device.h>
#include <axl/axl-loop.h>

#ifdef __cplusplus
extern "C" {
#endif

/** Most sessions one share holds at once. */
#define AXL_CONSOLE_SHARE_SESSIONS_MAX  16u

/** The shared console. Opaque. */
typedef struct AxlConsoleShare AxlConsoleShare;

/** One viewer of it. Opaque; owned by the AxlConsoleShare. */
typedef struct AxlConsoleShareSession AxlConsoleShareSession;

/**
 * @brief Write bytes to a session's transport, all or nothing.
 *
 * Called from the library's tick (or a call the caller makes), never from
 * inside a console operation. Must not block, and must not call back into
 * the library for the same session.
 *
 * @return AXL_OK: every byte is queued. AXL_BUSY: none is; the library
 *     waits for axl_console_share_session_writable() and then repaints.
 *     AXL_NOT_FOUND: the transport is already closed (the caller will close
 *     the session). Anything else: refused for good -- the library never
 *     writes to the session again and calls its `close` hook.
 */
typedef int (*AxlConsoleShareWriteFn)(
    void       *ctx,    ///< the session's `ctx`
    const char *bytes,  ///< the bytes; valid only during the call
    size_t      len     ///< their length, >= 1
) AXL_CB_NOEXCEPT;

/**
 * @brief The library is done with a session's transport.
 *
 * Called once, when a write was refused for good: close the transport. The
 * session stays until the caller calls axl_console_share_session_close() --
 * from the transport's own close notification later, or right here.
 */
typedef void (*AxlConsoleShareCloseFn)(
    void *ctx           ///< the session's `ctx`
) AXL_CB_NOEXCEPT;

/**
 * @brief The console's text size changed.
 *
 * Called from the tick once per change, after every session has been
 * refitted (and so marked for repaint). A consumer whose viewers size
 * themselves to the console (a browser terminal) tells them here.
 */
typedef void (*AxlConsoleShareResizeFn)(
    void     *ctx,      ///< AxlConsoleShareConfig.ctx
    uint32_t  cols,     ///< the console's new width
    uint32_t  rows      ///< the console's new height
) AXL_CB_NOEXCEPT;

/** How the shared console is set up. Zero-initialise, then fill. */
typedef struct {
    /// The take-over. Passed to axl_console_device_install() as is; the
    /// library adds nothing to it. (A co-painting share, as sshd's, uses
    /// passthrough_local, take_input, read_physical and auto_alt_screen.)
    AxlConsoleDeviceConfig  device;
    /// Period of the library's own tick on @p loop, in ms; 0 = no timer:
    /// the caller calls axl_console_share_tick() from a tick of its own.
    uint32_t                tick_ms;
    /// What the share calls itself: the prefix of the notice a too-small
    /// terminal is shown ("[name] ...") and the log domain of the share's
    /// own lines (a session falling behind, a release waiting), so they
    /// follow the consumer's AXL_LOG_LEVEL setting. Up to 32 bytes; NULL
    /// means "console". Not copied: must outlive the share.
    const char             *name;
    /// Told the console's new size after a reshape; may be NULL.
    AxlConsoleShareResizeFn on_resize;
    /// Called INSIDE the console's resize operation, right after the
    /// encoder took the new size -- at the console's TPL, before the clear
    /// the Shell follows a mode change with. For a side channel that must
    /// report the reshape at that point in the console's own output stream
    /// (sshd's --report-geometry). Must not block, allocate, or call into
    /// the library. May be NULL.
    AxlConsoleShareResizeFn on_op_resize;
    void                   *ctx;      ///< passed to on_resize and on_op_resize
} AxlConsoleShareConfig;

/** How a session is opened. Zero-initialise, then fill. */
typedef struct {
    AxlConsoleShareWriteFn write;      ///< required
    AxlConsoleShareCloseFn close;      ///< may be NULL
    void                  *ctx;        ///< passed to write and close
    /// Most bytes one write may carry, at least 64. A flush longer than
    /// this is not written at all (the session is repainted instead).
    /// 0 = 16 KB.
    size_t                 write_max;
    /// Most bytes one repaint piece carries; capped at write_max, at least
    /// 64. 0 = 4 KB. A piece ends only between whole UTF-8 characters and
    /// whole escape sequences, so it may be shorter; a single sequence
    /// longer than piece_max (a long OSC) goes out whole in one piece.
    size_t                 piece_max;
    /// The terminal's size. 0 x 0 = the console's, always (it follows a
    /// reshape). Change it with axl_console_share_session_set_size().
    uint32_t               cols;
    uint32_t               rows;      ///< (rows)
    /// A viewer that may not type: the library ignores its input (the
    /// caller should not feed it anyway) and its too-small notice does not
    /// say that typing reaches the console.
    bool                   view_only;
} AxlConsoleShareSessionConfig;

/**
 * @brief Take over the console and start sharing it.
 *
 * Installs the console device and its VT encoder. No session exists yet;
 * console output before the first session is in the screen model a
 * session's first repaint paints.
 *
 * @return AXL_OK with @p *out set; AXL_INVALID for a NULL argument;
 *     AXL_NO_RESOURCES; or the error axl_console_device_install() returned.
 *     With a tick_ms whose timer cannot be added, the console is given
 *     straight back and AXL_NO_RESOURCES returned -- unless the firmware
 *     will not let it go, in which case the share is left installed and
 *     unreachable, as stuck as a failed free (logged; never seen in OVMF).
 */
int
axl_console_share_new(
    AxlLoop                     *loop,   ///< the caller's loop
    const AxlConsoleShareConfig *cfg,    ///< copied
    AxlConsoleShare            **out     ///< [out] the share
);

/**
 * @brief Give the console back, keeping the sessions. RETRYABLE.
 *
 * Mutes the share (axl_console_share_mute()) and uninstalls the console
 * device. The sessions stay open, so the caller can still say goodbye
 * (axl_console_share_session_farewell()) before it closes them. Releasing
 * a released share is AXL_OK.
 *
 * @return AXL_OK: the firmware has its console back. AXL_BUSY: a console
 *     call is in flight (the share's own, or one into the device); nothing
 *     changed but the mute -- call again from a later tick. Anything else:
 *     the firmware
 *     would not let the console go. The take-over is still in place and
 *     still calls into this image, so the device is KEPT and a later call
 *     resumes on it; never let the image unload while this is not AXL_OK.
 */
int
axl_console_share_release(
    AxlConsoleShare *sh     ///< the share
);

/**
 * @brief Release the console (if not yet) and free the share. RETRYABLE.
 *
 * Releases as axl_console_share_release() does; only when that is AXL_OK
 * are the sessions still open closed (no hook is called: the caller is
 * tearing down) and the share freed. After AXL_OK every session handle is
 * gone with it: close your transports first, or forget their handles, and
 * never call axl_console_share_session_close() for them afterwards.
 * Otherwise nothing is freed and the same call, later, resumes -- but the
 * share's own timer (tick_ms) is already stopped, so retry on the caller's
 * schedule. Not from inside the share's own callbacks.
 *
 * @return as axl_console_share_release(); NULL is AXL_OK.
 */
int
axl_console_share_free(
    AxlConsoleShare *sh     ///< the share, or NULL
);

/**
 * @brief The console device, for callers that also inject keys (a KVM).
 *
 * Keys injected through it go straight into the console's key ring, ahead
 * of input a session still has waiting in the share's queue (a paste).
 *
 * @return the device; NULL once axl_console_share_release() has returned
 *     AXL_OK. Do not keep the pointer across a release.
 */
AxlConsoleDevice *
axl_console_share_device(
    AxlConsoleShare *sh     ///< the share
);

/**
 * @brief The console's text size, as the sessions were last fitted to it.
 */
void
axl_console_share_get_size(
    const AxlConsoleShare *sh,    ///< the share
    uint32_t              *cols,  ///< [out] width; may be NULL
    uint32_t              *rows   ///< [out] height; may be NULL
);

/**
 * @brief One step of the share's work.
 *
 * Notices a reshape, flushes console output to the live sessions, feeds
 * waiting input to the console, and repaints sessions that are behind and
 * writable. Call it periodically (10 ms is what sshd uses) when tick_ms is
 * 0; with a tick_ms the library calls it itself. Safe to call more often.
 */
void
axl_console_share_tick(
    AxlConsoleShare *sh     ///< the share
);

/**
 * @brief Stop serving the console's output and input, for good.
 *
 * For a consumer whose console has stopped being the sessions' to see --
 * sshd once the Shell it was loaded into has exited, when what the console
 * shows is the firmware's next boot option. No flush, repaint or input
 * reaches the console or a session afterwards; sessions stay open so the
 * caller can say goodbye (axl_console_share_session_farewell()).
 */
void
axl_console_share_mute(
    AxlConsoleShare *sh     ///< the share
);

/**
 * @brief Has the share been muted (axl_console_share_mute() or a
 *     release)?
 */
bool
axl_console_share_muted(
    const AxlConsoleShare *sh    ///< the share
);

/**
 * @brief How many sessions are open.
 */
size_t
axl_console_share_session_count(
    const AxlConsoleShare *sh    ///< the share
);

/**
 * @brief Per-session callback for axl_console_share_foreach().
 *
 * May close the session it is handed (axl_console_share_session_close())
 * and must not use it afterwards.
 */
typedef void (*AxlConsoleShareSessionFn)(
    AxlConsoleShareSession *s,   ///< the session
    void                   *ctx, ///< its AxlConsoleShareSessionConfig.ctx
    void                   *ud   ///< passed to axl_console_share_foreach()
) AXL_CB_NOEXCEPT;

/**
 * @brief Visit every open session, oldest first.
 *
 * A session opened during the walk is not visited by it.
 */
void
axl_console_share_foreach(
    AxlConsoleShare          *sh,  ///< the share
    AxlConsoleShareSessionFn  fn,  ///< called once per session
    void                     *ud   ///< passed to fn
);

/**
 * @brief Open a session. It starts BEHIND: its first output is a repaint.
 *
 * @return AXL_OK with @p *out set; AXL_INVALID for a NULL argument or no
 *     write function; AXL_DENIED once the share is muted (nothing would
 *     paint it); AXL_NO_RESOURCES when AXL_CONSOLE_SHARE_SESSIONS_MAX
 *     sessions are open already (or on allocation failure).
 */
int
axl_console_share_session_open(
    AxlConsoleShare                    *sh,    ///< the share
    const AxlConsoleShareSessionConfig *cfg,   ///< copied
    AxlConsoleShareSession            **out    ///< [out] the session
);

/**
 * @brief Close a session and free it. No hook is called. NULL-safe.
 */
void
axl_console_share_session_close(
    AxlConsoleShareSession *s     ///< the session, or NULL
);

/**
 * @brief The session's transport has room again (after an AXL_BUSY).
 *
 * The repaint it is owed goes out on the next tick.
 */
void
axl_console_share_session_writable(
    AxlConsoleShareSession *s     ///< the session
);

/**
 * @brief The session's terminal was resized. 0 x 0 = follow the console.
 *
 * The session is refitted and repainted (or shown the notice, if it is now
 * smaller than the console).
 */
void
axl_console_share_session_set_size(
    AxlConsoleShareSession *s,    ///< the session
    uint32_t                cols, ///< terminal width
    uint32_t                rows  ///< terminal height
);

/**
 * @brief Bytes the session's user typed, as the transport delivered them.
 *
 * Reassembled and handed to the console in order (see the file comment).
 * Whether a session may type is the caller's decision: do not call this
 * for a read-only viewer. Ignored once the share is muted.
 */
void
axl_console_share_session_input(
    AxlConsoleShareSession *s,    ///< the session
    const void             *bytes,///< as received; may be NULL when len is 0
    size_t                  len   ///< their length
);

/**
 * @brief The last line a session is sent, framed so the terminal is left
 *     clean.
 *
 * Writes @p text on a line of its own, erasing to its end, and first resets
 * a scroll region the library set for a larger terminal, so the user's own
 * shell gets the whole terminal back. One write, all or nothing; once it has
 * been attempted, nothing more is written to the session by the library,
 * whatever the write returned.
 *
 * @return the write function's result; AXL_NOT_FOUND, without a write, for
 *     a session that has had its farewell or was refused for good;
 *     AXL_INVALID, without a write and leaving the session as it was, for a
 *     NULL argument or a @p text too long to frame (the framed line holds
 *     159 bytes).
 */
int
axl_console_share_session_farewell(
    AxlConsoleShareSession *s,    ///< the session
    const char             *text  ///< the line, unframed, NUL-terminated
);

#ifdef __cplusplus
}
#endif

#endif /* AXL_CONSOLE_SHARE_H */
