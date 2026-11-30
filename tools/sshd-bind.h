/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/**
 * @file sshd-bind.h
 * @brief The pure, sshd-only half of the `sshd` tool's console binding.
 *
 * Everything here is arithmetic on bytes and small tables: no UEFI, no
 * I/O, no clock of its own.  That is what lets it be unit-tested exactly.
 *
 * The transport-independent pieces -- the input reassembler, the session
 * table, the repaint and fan-out rules, the pending-input queue, the
 * take-over state, the rate limiter and the terminal fit -- are
 * AxlConsoleShare's (src/util/axl-console-share-internal.h).  What stays
 * here is sshd's own policy: what the release of the console means for
 * sshd's status, setup and goodbye lines; its log, banner, address list
 * and host-key list.
 */

#ifndef AXL_TOOLS_SSHD_BIND_H
#define AXL_TOOLS_SSHD_BIND_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/** What giving the console back came to, once the Shell has exited. */
typedef enum {
    SSHD_REL_RETRY,     ///< a call into the console is in flight: nothing changed, try next tick
    SSHD_REL_RELEASED,  ///< the firmware has its console back
    SSHD_REL_STUCK      ///< the firmware would not let go: the console is still taken
} SshdRelease;

/**
 * @brief Read the console device's uninstall status as a release outcome.
 * @param uninstall_rc  ///< what axl_console_device_uninstall() returned
 * @return SSHD_REL_RETRY for AXL_BUSY, SSHD_REL_RELEASED for AXL_OK, and
 *         SSHD_REL_STUCK for anything else -- never "released" when it was not
 */
SshdRelease sshd_bind_release_of(int uninstall_rc);

/**
 * @brief The line every session is sent when the Shell has exited, saying
 *        what became of the console.
 * @param r  ///< SSHD_REL_RELEASED or SSHD_REL_STUCK
 * @return a static line, unframed (axl_console_share_farewell_text() frames
 *         it); NULL for SSHD_REL_RETRY (nothing to say yet)
 */
const char *sshd_bind_goodbye(SshdRelease r);

/** The line every session is sent by `sshd stop` (or an unload). */
#define SSHD_STOPPED_TEXT "[sshd] stopped"

/** What a setup that failed after taking the console must do. */
typedef enum {
    SSHD_SETUP_FAIL,   ///< the console is back: setup may return an error and the image unload
    SSHD_SETUP_STAY    ///< the take-over is still in place: the image must stay resident
} SshdSetupFail;

/**
 * @brief May a setup that failed, having taken the console, let its image go?
 *
 * Returning an error from setup unloads the image, and a take-over the
 * firmware would not release (or could not release yet, the device being
 * mid-call) still calls into it.  So only a released console lets setup
 * fail.  Otherwise the image stays resident, publishes that it is stuck, and
 * `sshd stop` retries the release, as it does after the Shell has exited.
 *
 * @param r  ///< what releasing the console came to (sshd_bind_release_of())
 * @return SSHD_SETUP_FAIL for SSHD_REL_RELEASED only
 */
SshdSetupFail sshd_bind_setup_failed(SshdRelease r);

/// Why a driver whose console take-over could not be undone is not serving:
/// the reason it gives axl_service_set_degraded, and the tail of the line
/// `sshd status` prints for it, stopping or degraded alike.
#define SSHD_STUCK_REASON \
    "the console take-over could not be undone; 'sshd stop' tries again"

/**
 * @brief What `sshd status` reports, after "sshd: ".
 * @param loaded  ///< the driver image is resident
 * @param taken   ///< a console take-over device is present
 * @param stuck   ///< the driver has published that its release is stuck
 * @return a static string: "stopped", "running", the exited-Shell line, or
 *         -- whenever @a stuck, whatever else holds -- the stuck line, which
 *         is never a plain "running"
 */
const char *sshd_bind_status(bool loaded, bool taken, bool stuck);

/**
 * @brief Whether anyone could log in: a key with PubkeyAuthentication on,
 *     or a password with PasswordAuthentication on. The one rule the
 *     launcher refuses to start by and the driver checks again.
 *
 * @param pubkey        ///< PubkeyAuthentication
 * @param have_keys     ///< an authorized_keys file is set
 * @param pwauth        ///< PasswordAuthentication
 * @param have_password ///< a password is set
 * @return true when at least one way in is open
 */
bool sshd_bind_can_log_in(bool pubkey, bool have_keys, bool pwauth, bool have_password);

/**
 * @brief Whether the driver's own log is written while it serves, and after.
 *
 * While it serves, sshd's log goes to its serial port (AxlLogPort), never
 * into the sessions; with no port it is not written at all. When it stops, the
 * log goes back to standard error in the state sshd FOUND it in -- off stays
 * off, rather than every stop turning the console back on. A stop that never
 * moved the log (setup failed before it did, the image stayed resident and a
 * later `sshd stop` released it) leaves the log as it is now: @a before was
 * never recorded.
 *
 * @param serving      ///< the console take-over is (being) installed
 * @param moved        ///< the log is currently moved to the operator
 * @param have_serial  ///< the log's serial port is open
 * @param before       ///< console logging as it was before sshd served
 * @param now          ///< console logging as it is at this call
 * @return the value for axl_log_set_console_enabled()
 */
bool sshd_bind_log_console(bool serving, bool moved, bool have_serial, bool before, bool now);

/** OpenSSH's LogLevel values, in OpenSSH's order (SshdOpts::loglevel). */
typedef enum {
    SSHD_LOG_UNSET = 0,  ///< not given: AxlLog's own level (AXL_LOG_LEVEL) stands
    SSHD_LOG_QUIET,
    SSHD_LOG_FATAL,
    SSHD_LOG_ERROR,
    SSHD_LOG_INFO,
    SSHD_LOG_VERBOSE,
    SSHD_LOG_DEBUG1,     ///< also `DEBUG`, and what -v / -d set
    SSHD_LOG_DEBUG2,
    SSHD_LOG_DEBUG3,
} SshdLogLevel;

/**
 * @brief The AxlLog level an OpenSSH LogLevel sets, in either image.
 *
 * | LogLevel                | AxlLog          |
 * |-------------------------|-----------------|
 * | QUIET, FATAL, ERROR     | AXL_LOG_ERROR   |
 * | INFO                    | AXL_LOG_INFO    |
 * | VERBOSE, DEBUG, DEBUG1  | AXL_LOG_DEBUG   |
 * | DEBUG2, DEBUG3          | AXL_LOG_TRACE   |
 *
 * QUIET still logs errors, so a setup failure explains itself where
 * OpenSSH's QUIET would say nothing. VERBOSE is DEBUG, not INFO: AxlLog has
 * nothing between the two, and as INFO it would change nothing at all --
 * as DEBUG it shows the start's phase lines, the extra detail VERBOSE asks
 * for.
 *
 * @param level  ///< an SshdLogLevel
 * @return the level for axl_log_set_level(), or -1 for SSHD_LOG_UNSET (or
 *     an unknown value): set nothing, so AXL_LOG_LEVEL still decides
 */
int sshd_bind_log_level(uint32_t level);

/** Room for sshd's address list: four addresses and their separators. */
#define SSHD_ADDRS_MAX  72

/**
 * @brief Where sshd says it serves: @a ips ", "-joined into @a out.
 *
 * Only whole addresses: past the buffer the rest are counted instead, as
 * ", +N more". No address at all is "0.0.0.0", where the server listens.
 *
 * @param out  ///< [out] the list, always NUL-terminated
 * @param cap  ///< sizeof @a out (at least 16)
 * @param ips  ///< dotted-quad strings, or NULL when @a n is 0
 * @param n    ///< how many
 */
void sshd_bind_addr_list(char *out, size_t cap, const char *const *ips, size_t n);

/**
 * @brief The pre-authentication banner: the operator's `Banner` text, then
 *     the line stating the console's size.
 *
 * @a user is copied as it is (it may be empty), with a `\n` added when it
 * does not already end in one, so the size line always starts a line of its
 * own. An empty @a user gives the size line alone.
 *
 * @param out       ///< receives the banner, NUL-terminated
 * @param cap       ///< its size
 * @param user      ///< the Banner file's bytes; NULL is taken as empty
 * @param user_len  ///< how many bytes of @a user
 * @param cols      ///< the console's width
 * @param rows      ///< the console's height
 * @return the length written; 0 when it does not fit in @a cap (then
 *         nothing is written past out[0])
 */
size_t sshd_banner_compose(char *out, size_t cap, const char *user, size_t user_len,
                           uint32_t cols, uint32_t rows);

/** What a Banner file's bytes came to. */
typedef enum {
    SSHD_BANNER_OK,         ///< text to send
    SSHD_BANNER_NOT_TEXT,   ///< not UTF-8 text (bad UTF-8 or UTF-16, or a NUL)
    SSHD_BANNER_TOO_LARGE,  ///< more than the limit, as UTF-8
    SSHD_BANNER_NO_MEMORY   ///< the text could not be allocated
} SshdBannerRead;

/**
 * @brief Read a Banner file's bytes as the text sshd sends.
 *
 * The file is UTF-8 (a BOM dropped) or UTF-16LE with a BOM -- what the
 * Shell's `echo ... > file` and `edit` write -- read by axl_text_to_utf8(),
 * as sshd.conf is. The SSH banner field is UTF-8, so the text must be valid
 * UTF-8 with no NUL; and the limit is on that text, not on the file (a
 * UTF-16 file is near twice its text's size).
 *
 * @param raw      ///< the file's bytes; NULL only when @a len is 0
 * @param len      ///< their count
 * @param max      ///< the most bytes of text allowed
 * @param out      ///< receives the text, NUL-terminated, on SSHD_BANNER_OK
 *                 ///< (axl_free() it); NULL otherwise
 * @param out_len  ///< receives its length on SSHD_BANNER_OK
 * @return the outcome
 */
SshdBannerRead sshd_bind_banner_text(const void *raw, size_t len, size_t max, char **out,
                                     size_t *out_len);

/** AxlLogPort auto: the first serial port neither the console nor a holder uses. */
#define SSHD_LOG_PORT_AUTO      ((uint64_t)-1)
/** AxlLogPort auto, as AxlConfig parses it. */
#define SSHD_LOG_PORT_AUTO_STR  "18446744073709551615"
/** AxlLogPort none: no serial log while serving. */
#define SSHD_LOG_PORT_NONE      ((uint64_t)-2)
/** AxlLogPort console: the first serial port the console draws on. */
#define SSHD_LOG_PORT_CONSOLE   ((uint64_t)-3)

/** How a serial port may be used, as log_port_pick finds it. */
typedef enum {
    SSHD_PORT_FREE,          ///< nothing draws on it and nobody holds it
    SSHD_PORT_CONSOLE,       ///< the console draws on it (axl_serial_is_console)
    SSHD_PORT_HELD           ///< another agent holds it exclusively (axl_serial_is_held)
} SshdPortUse;

/** Where sshd's log goes while it serves. */
typedef enum {
    SSHD_LOG_TO_PORT,        ///< to the port the pick names
    SSHD_LOG_OFF_NONE,       ///< nowhere: AxlLogPort none
    SSHD_LOG_OFF_CONSOLE,    ///< nowhere: auto, and the console draws on every port
    SSHD_LOG_OFF_HELD,       ///< nowhere: auto, every port the console or a holder's, one or more held
    SSHD_LOG_NO_SUCH_PORT,   ///< refused: the number names a port the machine lacks
    SSHD_LOG_HELD_PORT,      ///< refused: the number names a port another agent holds
    SSHD_LOG_NO_CONSOLE_PORT ///< refused: console, and the console draws on no port
} SshdLogPick;

/**
 * @brief Pick the serial port sshd's log goes to while it serves.
 *
 * The console is never disturbed unasked: `auto` takes the first FREE port
 * -- one no console output device draws on and no other agent holds -- and
 * with none such the log is not written. A serial terminal draws by absolute
 * cursor position, so a line it did not write puts everything it draws
 * after it on the wrong row. A number is the operator's explicit choice and
 * is honoured even when the console draws on that port -- but never on a
 * held port: a holder's stream is not the operator's to write into.
 * `console` takes the first port the console draws on, by what the port IS
 * rather than where the firmware numbered it: a held port enumerated before
 * it (a pool's guest agent, a Serial-Over-LAN redirector) moves its number,
 * not this choice. With none such it is refused.
 *
 * @param want     ///< AxlLogPort: SSHD_LOG_PORT_AUTO, SSHD_LOG_PORT_NONE,
 *                 ///< SSHD_LOG_PORT_CONSOLE or a number
 * @param use      ///< for each serial port, in firmware order: how it may be used
 * @param n        ///< how many serial ports there are
 * @param index    ///< receives the port's ordinal on SSHD_LOG_TO_PORT
 * @return where the log goes
 */
SshdLogPick sshd_bind_log_port_pick(uint64_t want, const SshdPortUse *use, size_t n,
                                    size_t *index);

/**
 * @brief Find the newest `[ERROR]` line among the last @a newest lines of
 *     the service's log (axl_service_log_text).
 *
 * A line is an error line when its level tag is `[ERROR] `, either at the
 * line's start or right after a leading time field (the transcript format:
 * `2026-11-18T16:20:02.000001 [ERROR] sshd: ...`); the tag inside a message
 * does not count. @a line is set to the tag, so the reason printed is the
 * line from the tag on. Bounded by @a len; the last line need not end in
 * '\\n'. Lines older than the last @a newest are not considered: they were
 * written before the moment the caller asks about.
 *
 * @param text      ///< the log's lines (need not be NUL-terminated)
 * @param len       ///< their length
 * @param newest    ///< how many lines at the end may be chosen
 * @param line      ///< receives the line's start
 * @param line_len  ///< receives its length, without the '\\n'
 * @return true if one was found
 */
bool sshd_bind_newest_error(const char *text, size_t len, size_t newest, const char **line,
                            size_t *line_len);

// ---------------------------------------------------------------------------
// The host key (AxlSsh P5)
// ---------------------------------------------------------------------------

/** Most HostKey lines (and --host-key flags) sshd takes. OpenSSH has no
    limit; ours travel in one fixed LoadOptions string. */
#define SSHD_HOSTKEY_MAX  8u

/** What separates the HostKey paths in SshdOpts::host_keys. FAT forbids it
    in a name, so no real path carries one; a HostKey that does is refused. */
#define SSHD_HOSTKEY_SEP  '|'

/** A HostKey entry that loads nothing (OpenSSH's `HostKey none`). */
#define SSHD_HOSTKEY_NONE  "none"

/** Why sshd is DEGRADED when its host key could not be stored: the reason it
    gives axl_service_set_degraded, and what `sshd status` prints. */
#define SSHD_HOSTKEY_DEGRADED_REASON \
    "host key not saved; it changes at every start"

/** What `sshd -T` prints as its `hostkey` when no HostKey names a file: the
    stored key, by the variable that holds it. */
#define SSHD_HOSTKEY_STORED_NAME  "uefi-variable:AxlSshHostKeyEd25519"

/**
 * @brief The next path of an SSHD_HOSTKEY_SEP-joined list.
 *
 * @a *cursor starts at the list and is advanced past what is returned; an
 * empty list has no entries. A path longer than @a cap - 1 is still
 * consumed and returned cut, which a caller sees as a file that is not
 * there.
 *
 * @return true with @a out filled, or false at the end of the list.
 */
bool sshd_bind_hostkey_next(const char **cursor, char *out, size_t cap);

#endif /* AXL_TOOLS_SSHD_BIND_H */
