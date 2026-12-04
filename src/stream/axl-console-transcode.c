/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-console-transcode.c
    UTF-8 to UCS-2 transcode for the console text sinks (see
    axl-console-transcode.h). */

#include "axl-console-transcode.h"

#define IS_CONT(b) (((b) & 0xC0) == 0x80)

/* Byte @p k of the held bytes followed by @p src. */
static uint8_t
byte_at(
    const AxlConsoleTextState *st,
    const uint8_t             *src,
    size_t                     k
    )
{
    return (k < st->held_len) ? st->held[k] : src[k - st->held_len];
}

/* Continuation bytes a lead byte announces; SIZE_MAX for a byte no
   sequence starts with (a continuation, F8-FF). The 2- and 3-byte forms
   are taken leniently, as the console path always has. */
static size_t
cont_count(
    uint8_t b
    )
{
    if ((b & 0x80) == 0) {
        return 0;
    }
    if ((b & 0xE0) == 0xC0) {
        return 1;
    }
    if ((b & 0xF0) == 0xE0) {
        return 2;
    }
    if ((b & 0xF8) == 0xF0) {
        return 3;
    }
    return SIZE_MAX;
}

size_t
axl_console_transcode(
    const AxlConsoleTextState *in_state,
    AxlConsoleTextState       *out_state,
    const uint8_t             *src,
    size_t                     count,
    unsigned short            *dst,
    size_t                     dst_cap,
    bool                      *overflowed
    )
{
    *out_state  = *in_state;
    *overflowed = false;
    if (dst_cap == 0) {
        return 0;
    }
    if (count > SIZE_MAX - sizeof(in_state->held)) {
        *overflowed = true;   /* the held bytes cannot be counted in */
        dst[0]      = 0;
        return 0;
    }
    const size_t out_cap = dst_cap - 1;  /* reserve the NUL slot */
    const size_t total   = in_state->held_len + count;
    size_t       i       = 0;
    size_t       j       = 0;
    bool         last_cr = in_state->last_cr;

    out_state->held_len = 0;
    while (i < total) {
        uint8_t b    = byte_at(in_state, src, i);
        size_t  need = cont_count(b);
        if (need == SIZE_MAX) {
            i++;
            continue;
        }
        size_t have = total - i - 1;
        size_t k    = 0;
        while (k < need && k < have && IS_CONT(byte_at(in_state, src, i + 1 + k))) {
            k++;
        }
        if (k < need) {
            if (k == have) {
                /* A valid prefix the end of the bytes cut short: hold it
                   for the next write (at most 3 bytes, since need <= 3). */
                for (size_t h = 0; h <= k; h++) {
                    out_state->held[h] = byte_at(in_state, src, i + h);
                }
                out_state->held_len = (uint8_t)(k + 1);
                break;
            }
            i++;   /* cannot complete: skip the lead, rescan the rest */
            continue;
        }

        uint32_t cp = (need == 0) ? b : (uint32_t)(b & (0x3F >> need));
        for (size_t c = 1; c <= need; c++) {
            cp = (cp << 6) | (uint32_t)(byte_at(in_state, src, i + c) & 0x3F);
        }
        i += need + 1;
        if (need == 3) {
            continue;   /* above the BMP: UCS-2 cannot carry it */
        }

        if (cp == '\n' && !last_cr) {
            if (j >= out_cap) {
                *overflowed = true;
                break;
            }
            dst[j++] = '\r';
        }
        if (j >= out_cap) {
            *overflowed = true;
            break;
        }
        dst[j++] = (unsigned short)cp;
        last_cr  = (cp == '\r');
    }

    out_state->last_cr = last_cr;
    dst[j] = 0;
    return j;
}
