/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-xml-reformat.c
    axl_xml_reformat — re-emit an XML document through the reader and
    writer: a reader that drops layout whitespace and reports markup feeds
    a writer that lays the document out again, and the writer's string is
    drained to the caller's stream every few KiB.

    The reader's flags follow the caller's: SKIP_BLANKS unless
    AXL_XML_REFORMAT_KEEP_BLANKS, REPORT_MARKUP unless
    AXL_XML_REFORMAT_DROP_MARKUP, and AXL_XML_UTF8_STRICT passed through.

    Byte-exactness comes from the RAW slices, not from re-escaping decoded
    values: text, attribute values and markup are copied as authored
    (expat's default-handler idea), so an entity, a numeric reference or a
    CRLF inside text survives untouched and nothing is escaped twice.
**/

#include <axl/axl-xml.h>
#include <axl/axl-stream.h>
#include <axl/axl-str.h>
#include <axl/axl-string.h>

#include "axl-xml-internal.h"

/// Drain the writer's string to the stream once it holds this much.
#define REFORMAT_CHUNK 4096
/// Bytes of output write_latin1 collects before one write.
#define REFORMAT_LATIN1_BUF 512

/* Write the bytes collected so far and empty the buffer. */
static bool
flush_buf(const char *buf, size_t *used, AxlStream *out)
{
    if (*used > 0 && axl_fwrite(buf, 1, *used, out) != *used) {
        return false;
    }
    *used = 0;
    return true;
}

/* Add @p n bytes to the buffer, writing it first if they do not fit; a
   piece as big as the buffer goes out directly, after what is collected. */
static bool
buf_put(char *buf, size_t *used, const char *p, size_t n, AxlStream *out)
{
    if (*used + n > REFORMAT_LATIN1_BUF && !flush_buf(buf, used, out)) {
        return false;
    }
    if (n >= REFORMAT_LATIN1_BUF) {
        return axl_fwrite(p, 1, n, out) == n;
    }
    axl_memcpy(buf + *used, p, n);
    *used += n;
    return true;
}

/* Write @p n bytes for AXL_XML_REFORMAT_LATIN1_OUT: runs of well-formed
   UTF-8 as they are, and each byte at which none starts as the UTF-8 of
   the Latin-1 character with that value (U+0080-U+00FF) -- or, for a NUL,
   of U+2400, since a NUL would end a console string there.

   The output is judged as ONE stream, wherever the drains fall. Two text
   tokens can be adjacent (AXL_XML_REFORMAT_DROP_MARKUP drops the comment
   between them), so a drain can end inside a sequence the next one
   completes. With @p held non-NULL (not the last drain), a valid prefix
   the bytes cut short is NOT written: *@p held receives its length and the
   caller keeps those bytes for the next drain. With @p held NULL it is
   judged as it stands, ill-formed.

   Both kinds of bytes collect in one buffer, so text dense in stray bytes
   is a write per buffer, not one per byte. */
static bool
write_latin1(const char *p, size_t n, AxlStream *out, size_t *held)
{
    char   buf[REFORMAT_LATIN1_BUF];
    size_t used = 0;

    if (held != NULL) {
        *held = 0;
    }
    while (n > 0) {
        /* The run of well-formed sequences (no NUL) from here, judged by
           the same classifier as AXL_XML_UTF8_STRICT. */
        size_t      ok   = 0;
        size_t      step = 0;
        bool        open = false;
        const char *why  = NULL;
        while (ok < n && p[ok] != '\0' &&
               (step = axl_xml_utf8_check(p + ok, n - ok, &open, &why)) > 0)
        {
            ok += step;
        }
        if (ok > 0 && !buf_put(buf, &used, p, ok, out)) {
            return false;
        }
        p += ok;
        n -= ok;
        if (n == 0) {
            break;
        }
        if (held != NULL && open) {
            *held = n;
            break;
        }
        /* The run stops below 0x80 only at a NUL. */
        unsigned char b = (unsigned char)*p;
        char          enc[3];
        size_t        w = 2;
        if (b == 0) {
            enc[0] = (char)0xE2;
            enc[1] = (char)0x90;
            enc[2] = (char)0x80;
            w      = 3;
        } else {
            enc[0] = (char)(0xC0 | (b >> 6));
            enc[1] = (char)(0x80 | (b & 0x3F));
        }
        if (!buf_put(buf, &used, enc, w, out)) {
            return false;
        }
        p++;
        n--;
    }
    return flush_buf(buf, &used, out);
}

/* Write everything the writer has produced so far, then empty its string
   (safe between writer calls: the writer never reads the string back) --
   all but a cut UTF-8 prefix the Latin-1 view holds back unless @p last. */
static bool
drain(AxlString *pending, AxlStream *out, bool latin1, bool last)
{
    size_t n = axl_string_len(pending);
    if (n == 0) {
        return true;
    }
    size_t held = 0;
    if (latin1) {
        if (!write_latin1(axl_string_str(pending), n, out,
                          last ? NULL : &held)) {
            return false;
        }
    } else if (axl_fwrite(axl_string_str(pending), 1, n, out) != n) {
        return false;
    }
    /* Erasing the front only moves bytes: it never allocates. */
    axl_string_erase(pending, 0, n - held);
    return true;
}

/* Under AXL_XML_REFORMAT_DROP_MARKUP two text tokens can be adjacent, and
   joined they could spell "]]>", which character data may not hold (XML
   1.0 section 2.4): `]<!--c-->]>`. @p tail is the last two bytes of the
   text written since the last non-text token. Write @p raw, escaping the
   '>' that would complete one at the join. */
static void
write_text(AxlXmlWriter *w, const char *raw, size_t len, char tail[2],
           size_t *tail_len)
{
    size_t gt = len;   /* index of a '>' that completes "]]>", or len */
    if (*tail_len == 2 && tail[0] == ']' && tail[1] == ']' &&
        len >= 1 && raw[0] == '>')
    {
        gt = 0;
    } else if (*tail_len >= 1 && tail[1] == ']' &&
               len >= 2 && raw[0] == ']' && raw[1] == '>')
    {
        gt = 1;
    }
    if (gt < len) {
        axl_xml_writer_text_raw(w, raw, gt);
        axl_xml_writer_text_raw(w, "&gt;", 4);
        axl_xml_writer_text_raw(w, raw + gt + 1, len - gt - 1);
    } else {
        axl_xml_writer_text_raw(w, raw, len);
    }
    /* Keep the last two bytes of the joined run. */
    if (len >= 2) {
        tail[0] = raw[len - 2];
        tail[1] = raw[len - 1];
        *tail_len = 2;
    } else if (len == 1) {
        tail[0] = tail[1];
        tail[1] = raw[0];
        *tail_len = *tail_len >= 1 ? 2 : 1;
    }
}

/* Copy one START_ELEMENT and its attributes, in source order, raw. With
   @p keep_blanks every element is inline: the source's own whitespace is
   its layout. */
static void
copy_start(AxlXmlReader *r, const AxlXmlToken *t, AxlXmlWriter *w,
           bool keep_blanks)
{
    axl_xml_writer_start_elementn(w, t->name, t->name_len);
    size_t n = axl_xml_reader_attr_count(r);
    for (size_t i = 0; i < n; i++) {
        AxlXmlAttr a;
        if (axl_xml_reader_attr_at(r, i, &a)) {
            axl_xml_writer_attribute_raw(w, a.name, a.name_len,
                                         a.raw, a.raw_len);
        }
    }
    /* Layout belongs only in element-only content. Anywhere else (mixed
       content, or a comment or PI beside text with no child element) a
       line break would become part of a text value. Only pretty output adds
       layout at all, so compact output skips the lookahead. */
    if ((w->flags & AXL_XML_HAS_INDENT) != 0 &&
        (keep_blanks || !axl_xml_reader_element_only(r)))
    {
        axl_xml_writer_set_inline(w);
    }
}

/* Map a reader's sticky error to a status, filling the error outs for a
   parse error. */
static AxlStatus
reader_status(const AxlXmlReader *r, uint32_t *err_line, uint32_t *err_col,
              const char **err_msg)
{
    uint32_t    line = 0;
    uint32_t    col  = 0;
    const char *msg  = NULL;

    if (!axl_xml_reader_error(r, &line, &col, &msg)) {
        return AXL_OK;
    }
    if (axl_xml_reader_error_is_oom(r)) {
        return AXL_NO_RESOURCES;
    }
    if (err_line != NULL) *err_line = line;
    if (err_col  != NULL) *err_col  = col;
    if (err_msg  != NULL) *err_msg  = msg;
    return AXL_INVALID;
}

/* Parse the whole document once, producing nothing. The flags match the
   emitting pass so both see exactly the same constructs. */
static AxlStatus
validate(const char *in, size_t len, AxlXmlFlags rflags, uint32_t *err_line,
         uint32_t *err_col, const char **err_msg)
{
    AxlXmlReader *r = axl_xml_reader_new_full(in, len, rflags);
    if (r == NULL) {
        return AXL_NO_RESOURCES;
    }
    AxlXmlToken t;
    while (axl_xml_reader_next(r, &t)) {
        /* every token is checked by the reader; nothing to do with it */
    }
    AxlStatus rc = reader_status(r, err_line, err_col, err_msg);
    axl_xml_reader_free(r);
    return rc;
}

AxlStatus
axl_xml_reformat(const char *in, size_t len, AxlXmlFlags flags,
                 AxlStream *out, uint32_t *err_line, uint32_t *err_col,
                 const char **err_msg)
{
    if (err_line != NULL) *err_line = 0;
    if (err_col  != NULL) *err_col  = 0;
    if (err_msg  != NULL) *err_msg  = NULL;

    if (out == NULL || (in == NULL && len > 0) ||
        (flags & ~(AxlXmlFlags)AXL_XML_REFORMAT_KNOWN_MASK) != 0)
    {
        return AXL_INVALID;
    }
    /* These bits are this function's (and the reader's); the writer would
       refuse them. */
    bool latin1      = (flags & AXL_XML_REFORMAT_LATIN1_OUT) != 0;
    bool keep_blanks = (flags & AXL_XML_REFORMAT_KEEP_BLANKS) != 0;
    AxlXmlFlags rflags =
        (keep_blanks ? 0 : AXL_XML_SKIP_BLANKS) |
        ((flags & AXL_XML_REFORMAT_DROP_MARKUP) != 0
             ? 0 : AXL_XML_REPORT_MARKUP) |
        (flags & AXL_XML_UTF8_STRICT);
    flags &= AXL_XML_KNOWN_MASK;
    /* A buffer dumped from memory is often NUL-terminated or padded. */
    while (len > 0 && in[len - 1] == '\0') {
        len--;
    }

    /* Pass 1: validate. A malformed document writes NOTHING, so a caller
       can fall back to another printer without the output doubling up. The
       pass costs a parse and no output; it is the price of that guarantee
       while still streaming. */
    AxlStatus rc = validate(in, len, rflags, err_line, err_col, err_msg);
    if (rc != AXL_OK) {
        return rc;
    }

    /* Pass 2: re-emit. */
    /* validate() proved the encoding; no second strict scan. */
    AxlXmlReader *r = axl_xml_reader_new_full(
        in, len, rflags & ~(AxlXmlFlags)AXL_XML_UTF8_STRICT);
    AxlString    *pending = axl_string_new(NULL);
    if (r == NULL || pending == NULL) {
        axl_xml_reader_free(r);
        axl_string_free(pending);
        return AXL_NO_RESOURCES;
    }

    /* The reader skips a UTF-8 byte order mark; keep it in the output. */
    if (len >= 3 && (unsigned char)in[0] == 0xEF &&
        (unsigned char)in[1] == 0xBB && (unsigned char)in[2] == 0xBF &&
        axl_string_append_len(pending, in, 3) != AXL_OK)
    {
        axl_xml_reader_free(r);
        axl_string_free(pending);
        return AXL_NO_RESOURCES;
    }

    AxlXmlWriter w;
    axl_xml_writer_init(&w, pending, flags);

    AxlXmlToken t;
    bool        done     = false;
    char        tail[2]  = { 0, 0 };
    size_t      tail_len = 0;
    while (!done && axl_xml_reader_next(r, &t)) {
        if (t.type != AXL_XML_TOKEN_TEXT) {
            tail_len = 0;
        }
        switch (t.type) {
        case AXL_XML_TOKEN_START_ELEMENT:
            copy_start(r, &t, &w, keep_blanks);
            break;
        case AXL_XML_TOKEN_END_ELEMENT:
            axl_xml_writer_end_element(&w);
            break;
        case AXL_XML_TOKEN_TEXT:
            write_text(&w, t.raw, t.raw_len, tail, &tail_len);
            break;
        case AXL_XML_TOKEN_DECLARATION:
        case AXL_XML_TOKEN_PI:
        case AXL_XML_TOKEN_COMMENT:
        case AXL_XML_TOKEN_DOCTYPE:
            axl_xml_writer_markup_raw(&w, t.raw, t.raw_len);
            break;
        case AXL_XML_TOKEN_END_DOCUMENT:
            done = true;
            break;
        }
        if (axl_xml_writer_error(&w)) {
            break;
        }
        if (axl_string_len(pending) >= REFORMAT_CHUNK &&
            !drain(pending, out, latin1, false)) {
            rc = AXL_IO_ERROR;
            break;
        }
    }

    if (rc == AXL_OK) {
        rc = reader_status(r, err_line, err_col, err_msg);
    }
    /* Every document the reader accepts is one the writer can write (same
       depth cap, raw values that always fit a quote, one declaration first,
       at most one DOCTYPE before the root), so a writer error with a clean
       reader is its string failing to grow. */
    if (rc == AXL_OK && axl_xml_writer_error(&w)) {
        rc = AXL_NO_RESOURCES;
    }
    axl_xml_writer_finish(&w);
    /* Flush whatever was produced. A failure in this pass is out of memory
       (the input already validated), and leaves the output truncated. */
    if (rc != AXL_IO_ERROR && !drain(pending, out, latin1, true)) {
        rc = AXL_IO_ERROR;
    }
    /* On a buffered stream a refused write surfaces only at the flush; the
       return must cover it. */
    if (rc != AXL_IO_ERROR && axl_fflush(out) != AXL_OK) {
        rc = AXL_IO_ERROR;
    }
    axl_xml_reader_free(r);
    axl_string_free(pending);
    return rc;
}
