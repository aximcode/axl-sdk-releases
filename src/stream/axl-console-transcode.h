/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-console-transcode.h
    Internal: the UTF-8 to UCS-2 transcode behind the console text sinks.

    axl_stdout and axl_stderr (and the raw sinks' console path, after
    axl-console-decode.h) hand the console UTF-8 in whatever pieces their
    writer chose: a buffered stream's flush, axl_xml_reformat()'s 4 KiB
    drains, a printf's stack buffer. Two things must therefore carry from
    one write to the next, or the output depends on where a piece ended:

      - whether the last unit written was '\r', so a '\n' that starts the
        next write is not given a second '\r' (CR CR LF reads as two line
        breaks to a parser reading a `>` redirect);
      - the first bytes of a UTF-8 sequence the end of a write cut short,
        so the character is written whole once the rest arrives instead of
        being dropped as invalid.

    Pure: no allocation, no firmware call, so AxlTestIo drives it with exact
    bytes. NOT a public API. */

#ifndef AXL_CONSOLE_TRANSCODE_H
#define AXL_CONSOLE_TRANSCODE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/** What one console sink carries between writes; all zero is a fresh one. */
typedef struct {
    uint8_t  held[3];    ///< a UTF-8 sequence's leading bytes, cut by a write's end
    uint8_t  held_len;   ///< bytes in @c held, 0..3
    bool     last_cr;    ///< the last unit written was '\r'
} AxlConsoleTextState;

/** UCS-2 units (with the NUL) that always hold axl_console_transcode() of
    @p count bytes: each input byte and each held one can become "\r\n". */
#define AXL_CONSOLE_TRANSCODE_BOUND(count)  (2u * ((count) + 3u) + 1u)

/**
 * @brief Transcode the next @p count bytes of a console stream to UCS-2,
 *        expanding a bare '\n' to "\r\n".
 *
 * Reads the bytes @p in_state holds first, then @p src. Writes at most
 * @p dst_cap - 1 units and a NUL. A '\n' gains a '\r' unless the unit
 * before it -- in this call, or the last one of the previous call
 * (@c last_cr) -- was '\r'. A UTF-8 sequence that is still a valid prefix
 * when the bytes run out is held in @p out_state, not written; one that
 * cannot complete (an invalid lead, a lone continuation, a lead followed
 * by a non-continuation) is skipped a byte at a time, and a well-formed
 * 4-byte sequence (outside UCS-2) is skipped whole. A 2- or 3-byte form
 * is decoded leniently, as the console path always has (an overlong form
 * decodes to its value).
 *
 * @p in_state is only read, so a caller whose buffer proved too small
 * (@p *overflowed) can run the same bytes again into a larger one; it
 * commits @p out_state only once a run did not overflow.
 *
 * @return the units written, excluding the NUL; *@p overflowed is true if
 *         they reached @p dst_cap - 1 before the input ran out (a buffer of
 *         AXL_CONSOLE_TRANSCODE_BOUND(@p count) units never does).
 */
size_t
axl_console_transcode(
    const AxlConsoleTextState *in_state,   ///< state after the previous write
    AxlConsoleTextState       *out_state,  ///< receives the state after this one
    const uint8_t             *src,        ///< the next bytes; may be NULL when @p count is 0
    size_t                     count,      ///< their count
    unsigned short            *dst,        ///< receives UCS-2 units and a NUL
    size_t                     dst_cap,    ///< capacity of @p dst in units
    bool                      *overflowed  ///< [out] @p dst was too small
    );

#endif /* AXL_CONSOLE_TRANSCODE_H */
