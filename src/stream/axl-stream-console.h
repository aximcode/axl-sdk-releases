/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-stream-console.h
    The seam between the console streams every image uses (axl_stdout,
    axl_stderr, axl_stdin: axl-stream.c) and the two raw ones
    (axl_stdout_raw, axl_stderr_raw: axl-stream-raw.c).

    WHY THE RAW PAIR IS ITS OWN OBJECT. axl_stream_init used to reset and
    publish all five statics, so every image that printed anything linked the
    raw pair's write path -- and through it the console decoder
    (axl-console-decode.c) its console route runs -- about 2 KB of a
    minimal-runtime launcher that never writes a raw byte. Now
    axl-stream-raw.c defines the two globals, so naming either one is what
    links the object, and axl_stream_init reaches its half of the job through
    _axl_stream_raw_init, referenced WEAKLY.

    THE WEAKNESS IS PER-TRANSLATION-UNIT, as in src/log/axl-log-dispatch.h:
    axl-stream.c defines AXL_STREAM_RAW_INIT_WEAK before including this header,
    and axl-stream-raw.c, which defines the function, does not -- a weak
    attribute on a declaration the defining unit sees would make the
    DEFINITION weak.

    Internal header -- not installed, not part of the public API.
**/

#ifndef AXL_STREAM_CONSOLE_H
#define AXL_STREAM_CONSOLE_H

#include <stdbool.h>
#include <stddef.h>
#include <axl/axl-stream.h>
#include "axl-console-transcode.h"

/**
 * @brief Return @p s to its ground state: drain its pending output, then drop
 *        its buffer, tee, encoding, pending bytes, interactive mark and sticky
 *        flags. The one definition axl_stream_init and axl_fclose share.
 */
void
_axl_stream_reset_to_ground(
    AxlStream  *s  ///< stream to reset
    );

/**
 * @brief Transcode UTF-8 @p data for the console, carrying @p state across
 *        writes, and hand the NUL-terminated UCS-2 result to @p emit.
 *
 * @return @p count, or -1 when the heap buffer an oversized write needs
 *         could not be allocated.
 */
axl_ssize_t
_axl_console_write_via(
    AxlConsoleTextState  *state,    ///< the sink's carry between writes
    bool                  keep_cr,  ///< true into a file: keep a pending '\r'
    const void           *data,     ///< UTF-8 bytes
    size_t                count,    ///< number of bytes
    void                (*emit)(const unsigned short *)  ///< backend writer
    );

/**
 * @brief axl-stream-raw.c's part of axl_stream_init: reset the two raw
 *        statics and publish axl_stdout_raw / axl_stderr_raw.
 *
 * Referenced weakly from axl_stream_init, so it runs exactly when the image
 * links the raw pair -- which is exactly when something names them.
 */
#ifdef AXL_STREAM_RAW_INIT_WEAK
__attribute__((weak))
#endif
void
_axl_stream_raw_init(
    void
    );

#endif /* AXL_STREAM_CONSOLE_H */
