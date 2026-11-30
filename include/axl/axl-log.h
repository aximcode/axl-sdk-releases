/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-log.h
 *
 * Domain-based logging with level filtering, custom handlers,
 * ring buffer storage, and file output.
 *
 * GLib-style API: axl_log_set_level, axl_log_add_handler, etc.
 * Convenience macros (axl_error, axl_info, ...) inject __func__/__LINE__.
 */

#ifndef AXL_LOG_H
#define AXL_LOG_H

#include <stddef.h>
#include <stdbool.h>
#include <stdint.h>
#include <axl/axl-macros.h>
#include <axl/axl-time.h>   /* AxlRealtime for AxlLogHandler */

#ifdef __cplusplus
extern "C" {
#endif

// ---------------------------------------------------------------------------
// Log levels
// ---------------------------------------------------------------------------

#define AXL_LOG_ERROR    0
#define AXL_LOG_WARNING  1
#define AXL_LOG_INFO     2
#define AXL_LOG_DEBUG    3
#define AXL_LOG_TRACE    4

// ---------------------------------------------------------------------------
// Domain declaration + convenience macros
// ---------------------------------------------------------------------------

/**
 * AXL_LOG_DOMAIN:
 *
 * Declare the log domain for the current source file.
 * Place at the top of each .c file.
 */
#define AXL_LOG_DOMAIN(d)  static const char *_AxlLogDomain __attribute__((unused)) = (d)

/**
 * Convenience macros — inject __func__ and __LINE__.
 * Stay uppercase because they are macros, not functions.
 */
#define axl_error(...)   axl_log_full(AXL_LOG_ERROR,   _AxlLogDomain, \
                                     __func__, __LINE__, __VA_ARGS__)
#define axl_warning(...) axl_log_full(AXL_LOG_WARNING,  _AxlLogDomain, \
                                     __func__, __LINE__, __VA_ARGS__)
#define axl_info(...)    axl_log_full(AXL_LOG_INFO,     _AxlLogDomain, \
                                     __func__, __LINE__, __VA_ARGS__)
#define axl_debug(...)   axl_log_full(AXL_LOG_DEBUG,    _AxlLogDomain, \
                                     __func__, __LINE__, __VA_ARGS__)
#define axl_trace(...)   axl_log_full(AXL_LOG_TRACE,    _AxlLogDomain, \
                                     __func__, __LINE__, __VA_ARGS__)

// ---------------------------------------------------------------------------
// Core API
// ---------------------------------------------------------------------------

/**
 * @brief Log a message with full source location.
 *
 * Prefer the convenience macros (axl_error, axl_info, etc.) which
 * fill in func/line.
 *
 * @note **The log engine is opt-in at link time.** This function is a
 *     trampoline over a weak internal symbol, so an image whose link did
 *     not ask for the engine discards every record here — it is not
 *     even formatted. Every build shape asks by default; the sole
 *     exception is `axl-cc --minimal-runtime`, which is documented to
 *     link nothing it was not asked for. Opt back in with
 *     `--minimal-runtime=log` (and see `--minimal-runtime=nolog` to
 *     confirm you want the silence — an app whose own objects call a
 *     log macro must say which it meant, so the choice can never be
 *     made for you by accident). Costs ~6 KB on x64.
 */
void
axl_log_full(
    int         level,   ///< log level (AXL_LOG_ERROR..AXL_LOG_TRACE)
    const char *domain,  ///< module name, or NULL
    const char *func,    ///< __func__ (or NULL)
    int         line,    ///< __LINE__ (or 0)
    const char *fmt,     ///< standard C printf format string
    ...
) __attribute__((format(printf, 5, 6)));

/**
 * @brief Log a message without source location.
 *
 * @note Opt-in at link time exactly as #axl_log_full is.
 */
void
axl_log(
    int         level,   ///< log level
    const char *domain,  ///< module name, or NULL
    const char *fmt,     ///< standard C printf format string
    ...
) __attribute__((format(printf, 3, 4)));

/**
 * @brief Set the global log level.
 *
 * Messages above this level are suppressed. Default: AXL_LOG_INFO.
 */
void
axl_log_set_level(
    int level  ///< new global level
);

/**
 * @brief Set the log level for a specific domain.
 */
void
axl_log_set_domain_level(
    const char *domain,  ///< domain name
    int         level    ///< level for this domain, or -1 to clear the override
);

/**
 * @brief Apply log-level configuration from the @c AXL_LOG_LEVEL
 *     environment variable.
 *
 * Format (@c value of the env var):
 *
 *     AXL_LOG_LEVEL=debug                     # all domains, debug
 *     AXL_LOG_LEVEL=smbus:debug               # smbus only
 *     AXL_LOG_LEVEL=smbus:debug,net:info      # multi-domain
 *     AXL_LOG_LEVEL=*:warn,smbus:debug        # explicit default
 *     AXL_LOG_LEVEL=all                       # alias for *:debug
 *     AXL_LOG_LEVEL=off                       # alias for *:none
 *
 * Each entry is `<domain>:<level>` separated by commas. Level
 * keywords (case-insensitive): @c off / @c none, @c error,
 * @c warning / @c warn, @c info, @c debug, @c trace. Domain
 * @c * sets the global default. Bare `<level>` (no colon) is a
 * shorthand for `*:<level>`.
 *
 * The function is idempotent and safe to call multiple times.
 * It is invoked automatically:
 *   - on first log emission (`axl_log` / `axl_log_full`)
 *   - on first call to `axl_log_set_level` /
 *     `axl_log_set_domain_level`
 * — so setting @c AXL_LOG_LEVEL in the shell before invoking a
 * tool takes effect with no further configuration.
 *
 * **Precedence**: the env var is the **baseline**; programmatic
 * @c axl_log_set_level / @c axl_log_set_domain_level calls
 * **always win** because the lazy init runs first inside those
 * setters before they apply the explicit level. This matches
 * @c RUST_LOG semantics — env defines the floor, code overrides.
 *
 * Level keywords are case-insensitive (`debug`, `Debug`,
 * `DEBUG` all parse the same). Unrecognized levels and malformed
 * entries are silently ignored — no log churn during init.
 *
 * A value longer than 255 bytes (UTF-8) is ignored **whole**, not
 * applied up to the cut: a truncated list would silently drop its
 * tail entry, and that is indistinguishable from a list that was
 * applied in full. The parser can act on at most 8 domains of 15
 * characters, so the cap is well past anything usable.
 *
 * Per-domain configuration is the larger value-add over a CLI
 * flag — keeps `-d` / `-v` / `--debug` namespace free for
 * tool-specific use. Mirrors the @c RUST_LOG / @c GST_DEBUG /
 * @c G_MESSAGES_DEBUG conventions.
 */
void
axl_log_init_from_env(void);

// ---------------------------------------------------------------------------
// Handler management
// ---------------------------------------------------------------------------

/**
 * @brief Custom log handler callback.
 *
 * @a stamp is the instant the DISPATCHER recorded for this record, read
 * once and handed to every sink. Two sinks therefore always agree about
 * when a record happened — which they did not when each read the clock
 * itself, since two reads can straddle a second boundary and silently
 * misalign a serial transcript against a file log.
 *
 * It is NULL only when the clock could not be read at all; format it with
 * axl_time_format_at(), or use the fields directly for a machine-readable
 * form. Do not call axl_time_realtime() here to get "the" time: that is a
 * second reading of a different instant, and on a handler reached from a
 * notify function it is the re-entrancy the dispatcher already resolved.
 */
typedef void (*AxlLogHandler)(
    int                level,    ///< log level
    const char        *domain,   ///< module name (may be NULL)
    const char        *message,  ///< formatted message (no prefix, no newline)
    const AxlRealtime *stamp,    ///< when the record was made (NULL if no clock)
    void              *data      ///< opaque callback data
) AXL_CB_NOEXCEPT;

/**
 * @brief Add a global handler.
 *
 * Receives all messages that pass level filtering. The handler table
 * is bounded; once full, additional registrations are rejected.
 *
 * **Re-entrancy.** Handlers must not allocate, send HTTP responses,
 * or do anything that can itself emit a log line — the dispatcher is
 * not re-entrant. A handler that triggers another `axl_warning` will
 * recurse and corrupt the in-flight message.
 *
 * @return AXL_OK on success, AXL_ERR if @p handler is NULL or the table is full.
 */
int
axl_log_add_handler(
    AxlLogHandler handler,  ///< callback
    void         *data      ///< opaque data passed to handler
);

/**
 * @brief Add a handler that only fires for a specific domain and level range.
 *
 * @return AXL_OK on success, AXL_ERR if @p handler is NULL or the table is full.
 */
int
axl_log_add_domain_handler(
    const char   *domain,     ///< domain to filter (NULL matches all)
    int           max_level,  ///< maximum level to deliver
    AxlLogHandler handler,    ///< callback
    void         *data        ///< opaque data
);

/**
 * @brief Remove a previously added handler.
 *
 * Matches the function alone and removes the FIRST entry registered with
 * it. A function registered more than once with different data is one
 * this cannot target; an AxlLogRing is removed by axl_log_ring_free(),
 * which removes that ring's own entry.
 */
void
axl_log_remove_handler(
    AxlLogHandler handler  ///< handler to remove
);

/**
 * @brief Turn default console output on or off (on by default).
 *
 * Handlers added with @ref axl_log_add_handler are unaffected either
 * way — this controls only AXL's own write to the firmware console.
 *
 * Turning it back on matters more than it looks: the console is where
 * AXL prints its teardown memory-leak verdict, so an image that
 * silences the console and never restores it also silences the one
 * line saying whether it leaked. Prefer bracketing a quiet section
 * with `false` / `true` over silencing for the whole run.
 */
void
axl_log_set_console_enabled(
    bool enable  ///< true to write log records to the console
);

/**
 * @brief Whether default console output is on.
 *
 * What axl_log_set_console_enabled() (or axl_log_suppress_console()) last
 * set; true if neither has been called. For code that turns the console off
 * for a while and must then put back what it found, rather than assume it
 * was on -- turning on a console the image's own owner had silenced is as
 * wrong as leaving it off.
 *
 * @return true when log records are written to the console (or to the
 *     serial port axl_log_set_console_serial() named).
 */
bool
axl_log_get_console_enabled(void);

/**
 * @brief Suppress default console output.
 *
 * Call after adding custom handlers. Equivalent to
 * `axl_log_set_console_enabled(false)`, which is also how you undo it.
 */
void
axl_log_suppress_console(void);

/**
 * @brief Enable or disable console timestamps (on by default).
 */
void
axl_log_set_console_timestamp(
    bool enable  ///< true to show `HH:MM:SS[.uuuuuu]` timestamps (the
                 ///< fractional field is omitted on platforms whose
                 ///< firmware doesn't populate `EFI_TIME.Nanosecond`)
);

/**
 * @brief Enable or disable console color output (on by default).
 *
 * When disabled, log output is plain ASCII with no EFI console
 * attribute changes. Useful for serial consoles and log capture.
 */
void
axl_log_set_console_color(
    bool enable  ///< true for color, false for plain ASCII
);

// ---------------------------------------------------------------------------
// Fatal level
// ---------------------------------------------------------------------------

/**
 * @brief Set the fatal level.
 *
 * Messages at or below this level cause exit. Pass -1 to disable.
 */
void
axl_log_set_fatal_level(
    int level  ///< level at or below which messages cause exit
);

/**
 * @brief Set the image handle needed for fatal exit via gBS->Exit.
 */
void
axl_log_set_fatal_image_handle(
    void *image_handle  ///< application image handle (void* to avoid EFI_HANDLE leak)
);

// ---------------------------------------------------------------------------
// Ring buffer handler
// ---------------------------------------------------------------------------

typedef struct AxlLogRing AxlLogRing;

typedef struct {
    const char  *message;
    int          level;
    const char  *domain;
    /* Microseconds since axl init — strictly monotonic across the
       lifetime of the running app. Use for ordering / time-deltas
       between entries. To recover wallclock, capture
       (mono_us, AxlTime) once at app start and add the offset. */
    uint64_t     timestamp;
    /* The record's real time, as the log dispatcher stamped it (the value
       every sink formats). Valid only when has_realtime is true: false when
       the clock could not be read for that record. For a transcript line,
       pass &realtime (or NULL) to axl_time_format_at(). */
    AxlRealtime  realtime;
    bool         has_realtime;   ///< realtime holds the record's time
} AxlLogEntry;

/**
 * @brief Create a new log ring buffer.
 *
 * @return new ring, or NULL on failure.
 */
AxlLogRing *
axl_log_ring_new(
    size_t max_entries,  ///< ring capacity
    size_t entry_size    ///< max message length per entry (bytes)
);

/**
 * @brief Free a log ring buffer. NULL-safe.
 *
 * Detaches the ring first when it is attached, removing its own handler
 * entry only: other rings attached in the same image keep receiving
 * records.
 */
void
axl_log_ring_free(
    AxlLogRing *ring  ///< ring to free
);

#ifdef AXL_HAVE_AUTOPTR
AXL_DEFINE_AUTOPTR_CLEANUP(AxlLogRing, axl_log_ring_free)
#endif

/**
 * @brief Attach a ring as a log handler.
 *
 * The handler table is shared by every handler in the image and holds 8,
 * so attaching can fail; a caller that relies on the ring catching records
 * (because it turned the console off, say) must check.
 *
 * @return AXL_OK when attached; AXL_ERR for a NULL ring or a full handler
 *     table, in which case the ring receives nothing.
 */
int
axl_log_ring_attach(
    AxlLogRing *ring  ///< ring to attach
);

/**
 * @brief Get the number of entries stored in a ring.
 *
 * @return number of entries stored.
 */
size_t
axl_log_ring_count(
    AxlLogRing *ring  ///< ring to query
);

/**
 * @brief Retrieve an entry from a ring by index.
 *
 * The filled `entry->message` / `entry->domain` point into the ring's
 * single shared scratch buffer and are valid only until the NEXT call to
 * `axl_log_ring_get` on the same ring — and the ring's write handler
 * stages new messages into that same buffer. So when iterating a ring to
 * serialize it, consume each entry (copy the strings out) before calling
 * `get` again, and do NOT emit a log line mid-iteration (a stray
 * `axl_debug()` inside the loop would overwrite the borrowed strings).
 *
 * @return true if entry returned, false if index out of range.
 */
bool
axl_log_ring_get(
    AxlLogRing  *ring,   ///< ring to query
    size_t       index,  ///< entry index (0 = newest)
    AxlLogEntry *entry   ///< filled with entry data (strings borrowed; see above)
);

/**
 * @brief Drop all stored entries from a ring, leaving it attached.
 *
 * Empties the ring in place — it stays attached as a log handler and is
 * immediately ready to receive new messages. Lets a consumer implement a
 * "clear logs" action without the detach / free / recreate churn (and
 * without re-attaching). NULL-safe.
 */
void
axl_log_ring_clear(
    AxlLogRing *ring  ///< ring to empty
);

/* Forward-declared rather than including <axl/axl-serial.h>: the serial sink
   is one function, and a log consumer should not pull in the whole serial
   API to declare it. Matches axl-serial.h's own typedef exactly. */
typedef struct AxlSerial AxlSerial;

// ---------------------------------------------------------------------------
// Serial handler
// ---------------------------------------------------------------------------

/**
 * @brief Register a log handler that writes formatted lines to an open
 *     serial port.
 *
 * The UART is the channel that survives a headless box, a wedged HTTP
 * server, or a console the firmware has redirected elsewhere. Lines are
 * formatted identically to axl_log_file_attach's apart from CRLF endings
 * (serial terminals; the longer terminator also leaves one byte less for a
 * maximal message) -- both build them with the same internal formatter, so a
 * transcript read off a terminal lines up with one read out of a log file.
 *
 * The port is CALLER-owned: this neither opens nor closes it, and it must
 * outlive the attachment. That keeps port selection, line settings and
 * lifetime with the consumer, and lets a consumer that already has the port
 * open share it deliberately.
 *
 * @p max_level is not a nicety. Writes are synchronous and 115200 baud is
 * about 11 KB/s, so an uncapped trace stream throttles the caller's event
 * loop behind the UART.
 *
 * The handler runs from the log dispatcher, which is not re-entrant and may
 * be at raised TPL: it allocates nothing, logs nothing, and performs a
 * single write per line, dropping the remainder of a short write rather than
 * retrying -- a log line must never stall the caller.
 *
 * @note Records carry a timestamp, but this sink no longer reads the clock
 *     to get one -- the dispatcher stamps each record once and hands the
 *     value to every sink. That read goes through the backend's RTC
 *     re-entrancy guard, so logging from a notify function that preempted
 *     the caller's own clock read, or from one above `TPL_CALLBACK` (where
 *     GetTime may not be called at all), is safe: it is served from the
 *     last completed reading advanced by the monotonic time since, rather
 *     than reaching GetTime(). See axl_time_realtime().
 *
 * @warning Not retrying removes the spin, but not the BLOCK. The underlying
 *     write is synchronous against the port's own timeout, and firmware
 *     frequently leaves that field 0 -- which several implementations read as
 *     "wait indefinitely". A port that never drains (hardware flow control
 *     with nothing asserting CTS is the realistic case on an opt-in
 *     diagnostic port) then stalls the caller's loop on every line. The
 *     port's write timeout bounds how long one line can block the caller:
 *     set it with axl_serial_set_mode BEFORE attaching if the port may not
 *     drain. As a scale, a full 640-byte line takes ~55 ms at 115200 8N1.
 *
 * Single-sink-at-a-time, mirroring the file sink: attaching while a port is
 * already attached transparently replaces it.
 *
 * @return AXL_OK on success; AXL_ERR on a NULL port or if the handler table
 *     is full.
 */
int
axl_log_serial_attach(
    AxlSerial  *port,      ///< open port from axl_serial_open (caller-owned)
    int         max_level  ///< cap for the wire (AXL_LOG_ERROR..AXL_LOG_TRACE)
);

/**
 * @brief Detach the handler installed by axl_log_serial_attach.
 *
 * Does NOT close the port -- it is caller-owned. Symmetric with
 * axl_log_file_detach; idempotent, safe when nothing is attached.
 */
void
axl_log_serial_detach(void);

/**
 * @brief Send this image's default console output to a serial port instead
 *     of standard error.
 *
 * For an image whose standard error reaches someone it should not: a
 * resident driver serving a remote console joins the firmware's standard
 * error fan-out, so its own log lines would be drawn in every session it
 * serves. OpenSSH's sshd logs to syslog and never to the user's terminal;
 * this is that split.
 *
 * Unlike axl_log_serial_attach(), which adds a handler with the file
 * sink's line format, this moves the console output ITSELF: the same
 * level filter, and the same text -- time of day, `[INFO]  ` tag, domain,
 * location for DEBUG and TRACE -- as the console would show, so a serial
 * transcript reads the same before and after. Each line is written whole,
 * once, with CRLF and no colour; a short write drops the rest of the line
 * rather than retrying (see axl_log_serial_attach() for why, and for the
 * port's write timeout). Standard error is not written while a port is set.
 *
 * axl_log_set_console_enabled(false) silences it as it silences the
 * console. Handlers are unaffected. Per image, like every AxlLog setting:
 * another image's console output, and this image's own axl_printerr(),
 * still go to standard error.
 *
 * The port is CALLER-owned and must outlive the redirect: pass NULL to
 * send console output back to standard error before closing it -- and
 * before the image unloads, since its teardown leak verdict is console
 * output too.
 */
void
axl_log_set_console_serial(
    AxlSerial *port  ///< open port from axl_serial_open (caller-owned), or NULL
);

// ---------------------------------------------------------------------------
// File handler
// ---------------------------------------------------------------------------

/**
 * @brief Open a log file and register a handler that buffers output.
 *
 * Calling this with a file already attached transparently detaches
 * the previous one (flush + remove handler + close) before opening
 * the new path — no separate detach call needed for the
 * single-file-at-a-time pattern. Pair with axl_log_file_detach
 * for the explicit-teardown pattern (typical of AxlService driver
 * teardown that runs before image unload).
 *
 * @return AXL_OK on success, AXL_ERR on failure.
 */
int
axl_log_file_attach(
    const char *path  ///< UTF-8 file path (e.g. "fs0:/app.log")
);

/**
 * @brief Detach the file handler installed by axl_log_file_attach.
 *
 * Flushes any buffered output, removes the internal handler from the
 * dispatcher, and closes the file. NULL-safe when no file is attached
 * — calling this against a never-attached or already-detached state
 * is a no-op (the underlying flush / remove_handler / file_close
 * primitives all tolerate cleared state).
 *
 * Symmetric with axl_log_file_attach for consumers — typically
 * AxlService driver teardown — that need explicit cleanup before
 * image unload. Without an explicit detach, firmware UnloadImage
 * eventually tears down the per-image static state, but that's a
 * resource-leak-by-design that doesn't match the rest of AxlService's
 * setup/teardown ergonomics.
 */
void
axl_log_file_detach(void);

/**
 * @brief Push the file handler's buffered records through to the volume.
 *
 * Drains the in-memory buffer into the log file AND flushes the firmware's
 * own buffers, so the records are on the media when this returns. Ordinary
 * logging only does the first half — a synchronous media write every few
 * kilobytes would make logging cost what the log is recording — so this is
 * the call to make before anything that might not come back (a reset, a
 * handoff, a risky operation whose log is the only evidence).
 *
 * Best-effort and therefore void: a failure here has no actor, since
 * reporting a log failure through the log is a loop. No-op when no file
 * handler is attached.
 */
void
axl_log_flush(void);

#ifdef __cplusplus
}
#endif

#endif /* AXL_LOG_H */
