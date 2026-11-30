/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-log-line.h
    Internal: the one formatted-log-line builder, shared by every sink that
    writes a transcript (file, serial). Not a public header.

    It exists so the sinks cannot drift: a consumer reading a box's log file
    and its UART should see the same line twice, not two dialects of it.
**/

#ifndef AXL_LOG_LINE_H
#define AXL_LOG_LINE_H

#include <stdbool.h>
#include <stddef.h>
#include <axl/axl-time.h>   /* AxlRealtime */

/* Build one log line into @buf:

       2026-03-27T14:05:32.123456 [INFO ] domain: message<eol>

   The level tag is omitted for an out-of-range @level, and the "domain: "
   field for a NULL @domain or when it would not leave room for at least one
   byte of message. The message is then TRUNCATED to fit rather than dropped,
   and @eol is emitted, so a record can never run into the next one.

   Degenerate capacities are the exception and are signalled by a 0 return:
   a NULL @buf, a zero @cap, or a @cap too small to hold @eol writes nothing
   (beyond a NUL where there is room for one) and formats no record.

   Runs from the log dispatcher, which is not re-entrant and may be at raised
   TPL: no allocation, no logging, no waiting.

   @return characters written, excluding the NUL. */
size_t
axl_log_format_line(
    char        *buf,      ///< destination
    size_t       cap,      ///< capacity of @buf, including the NUL
    int          level,    ///< AXL_LOG_ERROR..AXL_LOG_TRACE
    const char  *domain,   ///< domain tag, or NULL to omit
    const char  *message,  ///< message text, or NULL to omit
    const AxlRealtime *stamp,  ///< record's instant (NULL = clock unavailable)
    const char  *eol       ///< line ending, e.g. "\n" or "\r\n"
    );

/* The console redirect behind axl_log_set_console_serial (axl-log-serial.c):
   while a sink is set, the engine (axl-log.c) hands it each finished console
   line -- CRLF-ended, @len bytes, NUL after -- instead of writing standard
   error. An indirection so that the engine, linked into every image that
   logs, references no serial code: only an image that redirects pulls it.
   NULL restores standard error. Runs from the dispatcher (not re-entrant,
   may be at raised TPL): no allocation, no logging, no waiting. */
typedef void (*AxlLogConsoleSink)(const char *line, size_t len);

void
_axl_log_set_console_sink(
    AxlLogConsoleSink sink   ///< the sink, or NULL for standard error
    );

/* Whether a console redirect is set: this image's console lines go to a
   serial port, not the screen. AxlService reads it so quieting a running
   service's console never silences an operator's log port. */
bool
_axl_log_console_redirected(void);

/* While on, this image's console lines logged ABOVE TPL_APPLICATION are not
   written -- a timer or event notify can interrupt a foreground program's
   console write part-way, and its line would land in the middle -- while a
   line logged at TPL_APPLICATION (a foreground command calling into the
   image: the Shell's `ls` into a filesystem driver) is that command's own
   output and still is -- unless it was logged inside one of this image's
   console wrappers (_axl_log_console_call_enter), which interrupts a write
   the same way. Handlers receive every record either way. AxlService
   turns it on for a running service; one RaiseTPL/RestoreTPL per record
   while on. */
void
_axl_log_set_console_quiet_raised(
    bool on   ///< true: keep raised-TPL lines off the console
    );

/* Bracket every published method of a console wrapper (axl-console-tap,
   axl-console-device) that this image installed. A console line logged
   inside one -- an op the Shell's OutputString drove into a share or
   renderer that logs -- would otherwise go back through the same wrapper in
   the middle of the write it serves: between the encoder's chunks, ahead of
   the cursor tracking that write still owes, and without bound when the op
   logs on every write. Inside a call such a line is treated as a raised-TPL
   line under _axl_log_set_console_quiet_raised (kept off the console), and
   otherwise held for _axl_log_console_flush_held. Lines logged while held
   lines are being written wait for the next flush. A line held while the
   console was loud is written even if quiet came on before the flush: it was
   judged when it was logged. */
void
_axl_log_console_call_enter(void);

/* @p flush: write the held lines once no call is live -- true only for a
   wrapper whose return is outside every other console code. The tap is
   (it IS gST's console). The device is not: ConSplitter calls it from
   inside its own loop over the console devices, mid-SetMode as well as
   mid-OutputString, so a line written from there reaches the devices after
   it before the Shell's string, or is cleared by the mode change. */
void
_axl_log_console_call_leave(
    bool flush   ///< true: flush held lines when the last call returns
    );

/* Write the held lines, oldest first, unless a console call is live. Run
   before every console line written outside a call, and by the tap's and
   the device's uninstall, so lines a device call held come out at the next
   such point rather than never. */
void
_axl_log_console_flush_held(void);

#endif /* AXL_LOG_LINE_H */
