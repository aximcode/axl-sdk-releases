/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-stream-raw.c
    The raw console streams, axl_stdout_raw and axl_stderr_raw: bytes to the
    Shell's StdOut / StdErr handle as they are, or -- when that handle is the
    console -- decoded and shown as text.

    Its own object so that only an image that NAMES one of the two links
    them, and with them the console decoder (axl-stream-console.h says why);
    axl_stream_init resets and publishes them through _axl_stream_raw_init.
**/

#include <stddef.h>
#include <stdint.h>
#include "../backend/axl-backend.h"
#include <axl/axl-mem.h>
#include <axl/axl-stream.h>
#include "axl-console-decode.h"   /* raw bytes bound for the console */
#include "axl-stream-internal.h"
#include "axl-stream-console.h"

/* Raw bytes straight to Shell handle @p h, as they are. -1 when there is
   no handle -- there's no sensible fallback for binary bytes. */
static axl_ssize_t
console_write_raw_to(
    AxlFileHandle  h,
    const void    *data,
    size_t         count
    )
{
    if (data == NULL || count == 0) {
        return 0;
    }
    if (h == NULL) {
        return -1;
    }
    size_t n = count;
    if (axl_backend_file_write(h, &n, data) != AXL_OK) {
        return -1;
    }
    return (axl_ssize_t)n;
}

/* One raw sink's console decoder, and whose stream it decodes: the handle
   and the launcher dispatch lending it (0 for this image's own). Either
   changing starts a fresh decoder -- a resident driver's launchers all hand
   it the same Shell console file, so the handle alone would let one
   launcher's mode and held bytes reach the next. */
typedef struct {
    AxlFileHandle        h;
    uint64_t             owner;
    AxlConsoleDecoder    d;
    AxlConsoleTextState  text;   ///< the decoded text's own carry
} RawConsoleSink;

static RawConsoleSink mRawOutConsole;
static RawConsoleSink mRawErrConsole;

/* Raw bytes whose Shell handle IS the console file: shown as text. That
   file prints its buffer as a NUL-terminated UCS-2 string whatever size it
   is given (FileInterfaceStdOutWrite / FileInterfaceStdErrWrite), so handed
   the bytes it reads on past their end. The writer may hand them over in
   any pieces, so the sink's decoder carries the encoding (from the first
   bytes: UTF-16LE with its mark, as the Shell's pipes and files are, else
   UTF-8) and any partial character from one write to the next
   (axl-console-decode.h); the text goes through the text path, which ends
   it with a NUL. */
static axl_ssize_t
console_write_raw_as_text(
    RawConsoleSink  *sink,
    AxlFileHandle    h,
    uint64_t         owner,
    const void      *data,
    size_t           count,
    void           (*emit)(const unsigned short *)
    )
{
    char   stack_text[256];
    char  *text = stack_text;
    if (data == NULL || count == 0) {
        return 0;
    }
    if (sink->h != h || sink->owner != owner) {
        sink->h     = h;
        sink->owner = owner;
        axl_console_decoder_reset(&sink->d);
        sink->text = (AxlConsoleTextState){ 0 };
    }
    if (count > SIZE_MAX / 3u - 3u) {
        return -1;
    }
    size_t cap = AXL_CONSOLE_DECODE_BOUND(count);
    if (cap > sizeof(stack_text)) {
        text = axl_malloc(cap);
        if (text == NULL) {
            return -1;
        }
    }
    size_t      len = axl_console_decode(&sink->d, data, count, text);
    axl_ssize_t n   = (len == 0) ? 0
                                 : _axl_console_write_via(&sink->text, false,
                                                          text, len, emit);
    if (text != stack_text) {
        axl_free(text);
    }
    return (n < 0) ? -1 : (axl_ssize_t)count;
}

/**
 * Raw-bytes write to the shell's StdOut handle, bypassing the
 * UTF-8→UCS-2 console_write conversion. For binary output (a tool
 * dumping a RAM-disk image, captured SPD blob, etc.) where the
 * caller wants bytes to traverse a pipe intact. The handle is fetched
 * ONCE per write: it decides the route and is the one written to.
 *
 * Returns -1 if the shell-params protocol isn't published — there's
 * no sensible fallback for binary bytes (the firmware console
 * would mangle them via CHAR16 conversion, which is exactly what
 * this path exists to avoid).
 */
static axl_ssize_t
console_write_raw(void *ctx, const void *data, size_t count)
{
    (void)ctx;
    uint64_t      owner;
    AxlFileHandle h = axl_backend_shell_stdout_owned(&owner);
    if (axl_backend_shell_handle_is_console(h, false)) {
        return console_write_raw_as_text(&mRawOutConsole, h, owner, data, count,
                                         axl_backend_console_write);
    }
    return console_write_raw_to(h, data, count);
}

static AxlStream mStdoutRaw = {
    .ctx    = NULL,
    .read   = NULL,
    .write  = console_write_raw,
    .pread  = NULL,
    .pwrite = NULL,
    .close  = NULL,
    .name   = "stdout-raw",
};

/* stderr binary sink — identical to console_write_raw but over the shell
   StdErr handle so `2>` captures the raw bytes (see axl_backend_shell_stderr,
   which gains a driver-bridge fallback so this also works out of a resident
   driver, not just a launched app). */
static axl_ssize_t
console_write_err_raw(void *ctx, const void *data, size_t count)
{
    (void)ctx;
    /* As console_write_raw: to the console, the stderr text path (the
       console splitter, as axl_stderr writes). */
    uint64_t      owner;
    AxlFileHandle h = axl_backend_shell_stderr_owned(&owner);
    if (axl_backend_shell_handle_is_console(h, true)) {
        return console_write_raw_as_text(&mRawErrConsole, h, owner, data, count,
                                         axl_backend_console_write_err);
    }
    return console_write_raw_to(h, data, count);
}

static AxlStream mStderrRaw = {
    .ctx    = NULL,
    .read   = NULL,
    .write  = console_write_err_raw,
    .pread  = NULL,
    .pwrite = NULL,
    .close  = NULL,
    .name   = "stderr-raw",
};

AxlStream *axl_stdout_raw = NULL;
AxlStream *axl_stderr_raw = NULL;

void
_axl_stream_raw_init(
    void
    )
{
    /* As axl_stream_init does for the other three: back to the ground state
       (draining, not dropping, anything pending), then published. */
    _axl_stream_reset_to_ground(&mStdoutRaw);
    _axl_stream_reset_to_ground(&mStderrRaw);
    axl_stdout_raw = &mStdoutRaw;
    axl_stderr_raw = &mStderrRaw;
}
