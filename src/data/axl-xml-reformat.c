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

    The two output views judge bytes with one classifier
    (axl_xml_utf8_check, via next_unit) but at different points.
    AXL_XML_REFORMAT_LATIN1_OUT maps the drained output stream as a whole:
    its mapping is the same wherever a byte sits. AXL_XML_REFORMAT_ASCII_OUT
    rewrites each token before the writer sees it, because its spelling
    depends on where a byte sits (a reference in text and values, a closed
    and reopened section in CDATA, a refusal in markup), which only the
    token knows; its drains are then plain ASCII.

    AXL_XML_REFORMAT_RECOVER adds a third pass for input the validating
    pass refuses: a LAYOUT pass over the raw bytes (recover_layout) that
    splits them into constructs and text runs by their delimiters alone and
    writes each on its own line, with no reader and no writer -- neither
    would accept the input. There ASCII_OUT maps the drained stream, as
    LATIN1_OUT does, because the layout pass copies bytes rather than
    rewriting tokens; only a CDATA section's content is escaped where it is
    laid out, since only there does a byte's place change its spelling.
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
/// Longest valid UTF-8 prefix one piece can end on: a 4-byte lead and two
/// continuation bytes.
#define REFORMAT_HELD_MAX 3

/* One unit of a byte stream, as axl_xml_utf8_check judges it. */
typedef enum {
    UNIT_CHAR,    ///< a well-formed sequence (an ASCII byte, NUL included)
    UNIT_STRAY,   ///< one byte at which no well-formed sequence starts
    UNIT_CUT      ///< a valid prefix the bytes ran out on
} UnitKind;

/* How the drained output is mapped. */
typedef enum {
    MAP_NONE,     ///< written as it is
    MAP_LATIN1,   ///< AXL_XML_REFORMAT_LATIN1_OUT
    MAP_ASCII     ///< AXL_XML_REFORMAT_ASCII_OUT, in the layout pass
} OutMap;

/* What one piece of the layout pass is. */
typedef enum {
    ITEM_TEXT,
    ITEM_START,
    ITEM_EMPTY,
    ITEM_END,
    ITEM_CDATA,
    ITEM_MARKUP   ///< a PI or XML declaration, comment, DOCTYPE, other <!
} ItemKind;

/* One construct or text run of the layout pass: a slice of the input. */
typedef struct {
    ItemKind    kind;
    const char *p;
    size_t      n;
    bool        open;   ///< ran to the end of the input unterminated
} Item;

/* Where a tag stands as it is read: a quote opens a value only as the
   first non-whitespace byte after '='. */
typedef struct {
    char quote;      ///< the open value's quote, or 0
    bool after_eq;   ///< the last non-whitespace byte was '='
} TagQuote;

/* The text written since the last token that was not text: its last
   bytes, so a join of two text tokens cannot spell "]]>" (write_text). */
typedef struct {
    char   tail[2];
    size_t len;      ///< bytes of tail that are real, 0-2
} TextJoin;

/* AXL_XML_REFORMAT_ASCII_OUT's working state across tokens. */
typedef struct {
    AxlString *buf;                       ///< one token's ASCII spelling
    AxlString *join;                      ///< held bytes + the next text
    char       held[REFORMAT_HELD_MAX];   ///< cut prefix ending the last text
    size_t     held_len;
} AsciiOut;

/* The layout pass's state. */
typedef struct {
    const char *in;
    size_t      len;
    AxlString  *out;           ///< pending output, drained every chunk
    AxlStream  *stream;        ///< where the drains go
    AsciiOut   *ascii_out;     ///< what MAP_ASCII drains through
    OutMap      map;
    AxlStatus   status;        ///< why a lay_* call returned false
    uint32_t    width;         ///< spaces per level
    size_t      depth;         ///< unbounded; the indent is capped
    bool        pretty;        ///< AXL_XML_HAS_INDENT: lines at all
    bool        keep_blanks;
    bool        drop_markup;
    bool        ascii;
    bool        leaf;          ///< between a leaf's start and end tag
    bool        in_text;       ///< the last item laid out was text
    bool        line_open;     ///< a line has been started
} Layout;

/* The unit starting at @p p (@p n >= 1 bytes); *@p len is its length, 1
   for a stray byte or a cut prefix (whose remaining bytes are each judged
   on their own if it is not completed). */
static UnitKind
next_unit(const char *p, size_t n, size_t *len)
{
    bool        open = false;
    const char *why  = NULL;
    size_t      step = axl_xml_utf8_check(p, n, &open, &why);

    if (step > 0) {
        *len = step;
        return UNIT_CHAR;
    }
    *len = 1;
    return open ? UNIT_CUT : UNIT_STRAY;
}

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
        /* The run of well-formed sequences (no NUL) from here. */
        size_t   ok   = 0;
        size_t   step = 0;
        UnitKind kind = UNIT_CHAR;
        while (ok < n && p[ok] != '\0' &&
               (kind = next_unit(p + ok, n - ok, &step)) == UNIT_CHAR)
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
        if (held != NULL && kind == UNIT_CUT) {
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

/* A control character XML 1.0 has no Char for: 0x00-0x1F but TAB, LF, CR. */
static bool
is_c0(unsigned char b)
{
    return b < 0x20 && b != '\t' && b != '\n' && b != '\r';
}

/* The length of the prefix of @p p[0..n) written as it is under
   AXL_XML_REFORMAT_ASCII_OUT: ASCII, and no control but TAB, LF, CR. */
static size_t
ascii_span(const char *p, size_t n)
{
    size_t i = 0;
    while (i < n && (unsigned char)p[i] < 0x80 && !is_c0((unsigned char)p[i])) {
        i++;
    }
    return i;
}

/* True when every byte of @p p[0..n) is written as it is. */
static bool
ascii_clean(const char *p, size_t n)
{
    return ascii_span(p, n) == n;
}

/* The code point the reference for the unit at @p p spells, or 0 when the
   byte is written as it is: a non-ASCII character its own; a stray byte
   (or a cut prefix judged without more input) its Latin-1 character; a C0
   control its Control Picture, U+2400 + its value. */
static uint32_t
ascii_ref(const char *p, UnitKind kind, size_t len)
{
    unsigned char b = (unsigned char)*p;

    if (kind != UNIT_CHAR) {
        return b;
    }
    if (len > 1) {
        /* Well-formed, so it holds no NUL and decodes in place. */
        uint32_t cp = 0;
        axl_utf8_decode(p, &cp);
        return cp;
    }
    return is_c0(b) ? 0x2400u + b : 0;
}

/* Append `&#xH;`: uppercase hex, no padding. */
static bool
append_ref(AxlString *dst, uint32_t cp)
{
    static const char hex[] = "0123456789ABCDEF";
    char              buf[16];
    size_t            i = sizeof(buf);

    buf[--i] = ';';
    do {
        buf[--i] = hex[cp & 0xFu];
        cp >>= 4;
    } while (cp != 0);
    buf[--i] = 'x';
    buf[--i] = '#';
    buf[--i] = '&';
    return axl_string_append_len(dst, buf + i, sizeof(buf) - i) == AXL_OK;
}

/* Append the ASCII spelling of @p p[0..n) to @p dst: each byte written as
   it is, or a reference (ascii_ref). With @p cdata the bytes are a CDATA
   section's content, so each run of bytes written as they are is wrapped
   in its own section and the references sit between sections: no section
   is empty. With @p a non-NULL, a cut prefix at the end is not written but
   kept in @p a->held for the text that follows. */
static bool
ascii_encode(AxlString *dst, const char *p, size_t n, bool cdata,
             AsciiOut *a)
{
    while (n > 0) {
        /* The run written as it is. */
        size_t   run  = 0;
        size_t   len  = 0;
        UnitKind kind = UNIT_CHAR;
        uint32_t cp   = 0;
        while (run < n) {
            kind = next_unit(p + run, n - run, &len);
            cp   = ascii_ref(p + run, kind, len);
            if (cp != 0) {
                break;
            }
            run += len;
        }
        if (run > 0) {
            if (cdata && axl_string_append(dst, "<![CDATA[") != AXL_OK) {
                return false;
            }
            if (axl_string_append_len(dst, p, run) != AXL_OK ||
                (cdata && axl_string_append(dst, "]]>") != AXL_OK))
            {
                return false;
            }
            p += run;
            n -= run;
        }
        if (n == 0) {
            break;
        }
        if (a != NULL && kind == UNIT_CUT) {
            /* A cut prefix is shorter than its sequence (at most 4), so
               n <= REFORMAT_HELD_MAX. */
            axl_memcpy(a->held, p, n);
            a->held_len = n;
            break;
        }
        if (!append_ref(dst, cp)) {
            return false;
        }
        p += len;
        n -= len;
    }
    return true;
}

/* Write everything produced so far to @p out, mapped by @p map, then empty
   @p pending (safe between writer calls: the writer never reads the string
   back) -- all but a cut UTF-8 prefix a mapping holds back for the next
   drain unless @p last. MAP_ASCII spells the bytes in @p a->buf. */
static AxlStatus
drain(AxlString *pending, AxlStream *out, OutMap map, AsciiOut *a, bool last)
{
    size_t n = axl_string_len(pending);
    if (n == 0) {
        return AXL_OK;
    }
    const char *p    = axl_string_str(pending);
    size_t      held = 0;
    switch (map) {
    case MAP_LATIN1:
        if (!write_latin1(p, n, out, last ? NULL : &held)) {
            return AXL_IO_ERROR;
        }
        break;
    case MAP_ASCII: {
        axl_string_clear(a->buf);
        if (!ascii_encode(a->buf, p, n, false, last ? NULL : a)) {
            return AXL_NO_RESOURCES;
        }
        /* The held prefix stays in pending, where the next bytes join it. */
        held        = a->held_len;
        a->held_len = 0;
        size_t w    = axl_string_len(a->buf);
        if (axl_fwrite(axl_string_str(a->buf), 1, w, out) != w) {
            return AXL_IO_ERROR;
        }
        break;
    }
    case MAP_NONE:
        if (axl_fwrite(p, 1, n, out) != n) {
            return AXL_IO_ERROR;
        }
        break;
    }
    /* Erasing the front only moves bytes: it never allocates. */
    axl_string_erase(pending, 0, n - held);
    return AXL_OK;
}

/* End a pass that stopped with @p rc: flush whatever was produced (a
   failure before this is out of memory, and leaves the output truncated)
   unless the stream already failed, then the stream itself -- on a
   buffered stream a refused write surfaces only at the flush. */
static AxlStatus
finish_output(AxlString *pending, AxlStream *out, OutMap map, AsciiOut *a,
              AxlStatus rc)
{
    if (rc == AXL_IO_ERROR) {
        return rc;
    }
    AxlStatus d = drain(pending, out, map, a, true);
    if (d != AXL_OK) {
        return d;
    }
    return axl_fflush(out) != AXL_OK ? AXL_IO_ERROR : rc;
}

/* Under AXL_XML_REFORMAT_DROP_MARKUP two text tokens can be adjacent, and
   joined they could spell "]]>", which character data may not hold (XML
   1.0 section 2.4): `]<!--c-->]>`. Write @p raw, escaping the '>' that
   would complete one at the join with what @p j holds, and update @p j. */
static void
write_text(AxlXmlWriter *w, TextJoin *j, const char *raw, size_t len)
{
    char   *tail     = j->tail;
    size_t *tail_len = &j->len;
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

/* Write the cut prefix the last text ended on, now that nothing will
   complete it: each byte a stray, as a reference. */
static bool
ascii_flush_held(AsciiOut *a, AxlXmlWriter *w, TextJoin *j)
{
    if (a->held_len == 0) {
        return true;
    }
    axl_string_clear(a->buf);
    bool ok = ascii_encode(a->buf, a->held, a->held_len, false, NULL);
    a->held_len = 0;
    if (ok) {
        write_text(w, j, axl_string_str(a->buf), axl_string_len(a->buf));
    }
    return ok;
}

/* Write one TEXT token under AXL_XML_REFORMAT_ASCII_OUT. Plain text is
   judged together with the prefix the previous text was cut on, and may
   itself end on one; a CDATA section's content is judged alone (its
   delimiters separate it from any neighbour). */
static bool
ascii_text(AsciiOut *a, AxlXmlWriter *w, TextJoin *j, const AxlXmlToken *t)
{
    const char *p = t->raw;
    size_t      n = t->raw_len;
    bool        ok;

    axl_string_clear(a->buf);
    if (t->is_cdata) {
        /* raw is `<![CDATA[` content `]]>`. */
        const char *body     = p + 9;
        size_t      body_len = n - 12;
        if (ascii_clean(body, body_len)) {
            write_text(w, j, p, n);
            return true;
        }
        ok = ascii_encode(a->buf, body, body_len, true, NULL);
    } else {
        if (a->held_len == 0 && ascii_clean(p, n)) {
            write_text(w, j, p, n);
            return true;
        }
        if (a->held_len > 0) {
            axl_string_clear(a->join);
            if (axl_string_append_len(a->join, a->held,
                                      a->held_len) != AXL_OK ||
                axl_string_append_len(a->join, p, n) != AXL_OK)
            {
                return false;
            }
            p = axl_string_str(a->join);
            n = axl_string_len(a->join);
            a->held_len = 0;
        }
        ok = ascii_encode(a->buf, p, n, false, a);
    }
    if (ok) {
        write_text(w, j, axl_string_str(a->buf), axl_string_len(a->buf));
    }
    return ok;
}

/* Copy one START_ELEMENT and its attributes, in source order, raw (under
   AXL_XML_REFORMAT_ASCII_OUT, @p a non-NULL, in their ASCII spelling).
   With @p keep_blanks every element is inline: the source's own whitespace
   is its layout. False on allocation failure. */
static bool
copy_start(AxlXmlReader *r, const AxlXmlToken *t, AxlXmlWriter *w,
           bool keep_blanks, AsciiOut *a)
{
    axl_xml_writer_start_elementn(w, t->name, t->name_len);
    size_t n = axl_xml_reader_attr_count(r);
    for (size_t i = 0; i < n; i++) {
        AxlXmlAttr at;
        if (!axl_xml_reader_attr_at(r, i, &at)) {
            continue;
        }
        const char *raw     = at.raw;
        size_t      raw_len = at.raw_len;
        if (a != NULL && !ascii_clean(raw, raw_len)) {
            axl_string_clear(a->buf);
            if (!ascii_encode(a->buf, raw, raw_len, false, NULL)) {
                return false;
            }
            raw     = axl_string_str(a->buf);
            raw_len = axl_string_len(a->buf);
        }
        axl_xml_writer_attribute_raw(w, at.name, at.name_len, raw, raw_len);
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
    return true;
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

/* What ascii_markup_refusal names, by construct and by kind of byte. */
#define ASCII_REFUSAL(what)                                               \
    { "non-ASCII in " what " with AXL_XML_REFORMAT_ASCII_OUT",            \
      "control character in " what " with AXL_XML_REFORMAT_ASCII_OUT" }

static const char *const ascii_refusals[][2] = {
    ASCII_REFUSAL("the XML declaration"),
    ASCII_REFUSAL("a processing instruction target"),
    ASCII_REFUSAL("a processing instruction"),
    ASCII_REFUSAL("a comment"),
    ASCII_REFUSAL("a DOCTYPE"),
};

/* Under AXL_XML_REFORMAT_ASCII_OUT: the message refusing markup token
   @p t, which would be written, with *@p at its first byte that has no
   ASCII spelling there; NULL when it has none, or @p t is not markup. */
static const char *
ascii_markup_refusal(const AxlXmlToken *t, const char **at)
{
    size_t which;
    switch (t->type) {
    case AXL_XML_TOKEN_DECLARATION: which = 0; break;
    case AXL_XML_TOKEN_PI:          which = 2; break;
    case AXL_XML_TOKEN_COMMENT:     which = 3; break;
    case AXL_XML_TOKEN_DOCTYPE:     which = 4; break;
    default:                        return NULL;
    }
    size_t i = ascii_span(t->raw, t->raw_len);
    if (i == t->raw_len) {
        return NULL;
    }
    *at = t->raw + i;
    if (which == 2 && *at >= t->name && *at < t->name + t->name_len) {
        which = 1;
    }
    return ascii_refusals[which][(unsigned char)t->raw[i] < 0x80];
}

/* The reader's 1-based line and byte column of @p at in @p in, a leading
   byte order mark not counted. */
static void
position_of(const char *in, size_t len, const char *at, uint32_t *line,
            uint32_t *col)
{
    size_t i = axl_xml_utf8_bom(in, len) ? 3 : 0;
    *line = 1;
    *col  = 1;
    for (; in + i < at; i++) {
        if (in[i] == '\n') {
            (*line)++;
            *col = 1;
        } else {
            (*col)++;
        }
    }
}

/* Parse the whole document once, producing nothing. The flags match the
   emitting pass so both see exactly the same constructs. With @p ascii,
   markup the emitting pass would write is also refused where it has no
   ASCII spelling. */
static AxlStatus
validate(const char *in, size_t len, AxlXmlFlags rflags, bool ascii,
         uint32_t *err_line, uint32_t *err_col, const char **err_msg)
{
    AxlXmlReader *r = axl_xml_reader_new_full(in, len, rflags);
    if (r == NULL) {
        return AXL_NO_RESOURCES;
    }
    AxlXmlToken t;
    const char *refusal = NULL;
    const char *at      = NULL;
    while (refusal == NULL && axl_xml_reader_next(r, &t)) {
        if (ascii) {
            refusal = ascii_markup_refusal(&t, &at);
        }
    }
    AxlStatus rc = AXL_INVALID;
    if (refusal != NULL) {
        uint32_t line = 0;
        uint32_t col  = 0;
        position_of(in, len, at, &line, &col);
        if (err_line != NULL) *err_line = line;
        if (err_col  != NULL) *err_col  = col;
        if (err_msg  != NULL) *err_msg  = refusal;
    } else {
        rc = reader_status(r, err_line, err_col, err_msg);
    }
    axl_xml_reader_free(r);
    return rc;
}

/* ------------------------------------------------------------------------
   The layout pass (AXL_XML_REFORMAT_RECOVER). */

/* XML's whitespace: space, TAB, CR, LF. */
static bool
is_blank(char c)
{
    return c == ' ' || c == '\t' || c == '\r' || c == '\n';
}

/* True when @p p[0..n) begins with @p lit. */
static bool
starts_with(const char *p, size_t n, const char *lit)
{
    size_t m = axl_strlen(lit);
    return n >= m && axl_memcmp(p, lit, m) == 0;
}

/* True when the '<' at @p p starts a construct: the next byte starts a
   name (ASCII letter, '_', ':', or 0x80-0xFF) or is '/', '!' or '?'. */
static bool
starts_construct(const char *p, size_t n)
{
    if (n < 2) {
        return false;
    }
    unsigned char c = (unsigned char)p[1];
    return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || c == '_' ||
           c == ':' || c >= 0x80 || c == '/' || c == '!' || c == '?';
}

/* The length of @p p[0..n) through the first @p lit at or after @p from;
   0 when there is none. */
static size_t
end_after(const char *p, size_t n, size_t from, const char *lit)
{
    size_t m = axl_strlen(lit);
    for (size_t i = from; i + m <= n; i++) {
        if (p[i] == lit[0] && axl_memcmp(p + i, lit, m) == 0) {
            return i + m;
        }
    }
    return 0;
}

/* Step @p q over byte @p c of a tag. True when @p c belongs to a quoted
   value: its quotes, or a byte between them. */
static bool
tag_step(TagQuote *q, char c)
{
    if (q->quote != 0) {
        if (c == q->quote) {
            q->quote = 0;
        }
        return true;
    }
    if ((c == '"' || c == '\'') && q->after_eq) {
        q->quote    = c;
        q->after_eq = false;
        return true;
    }
    if (c == '=') {
        q->after_eq = true;
    } else if (!is_blank(c)) {
        q->after_eq = false;
    }
    return false;
}

/* A tag's length through its first '>' outside a quoted value; 0 when it
   has none. */
static size_t
tag_end(const char *p, size_t n)
{
    TagQuote q = { 0, false };
    for (size_t i = 1; i < n; i++) {
        if (!tag_step(&q, p[i]) && p[i] == '>') {
            return i + 1;
        }
    }
    return 0;
}

/* A DOCTYPE's or another <! declaration's length through its first '>'
   outside a quoted literal and -- a DOCTYPE's (@p subset) -- outside a
   [...] internal subset, stepping over the comments and PIs inside the
   subset whole; 0 when it has none. */
static size_t
decl_end(const char *p, size_t n, bool subset)
{
    char   quote   = 0;
    size_t bracket = 0;
    for (size_t i = 2; i < n; i++) {
        char c = p[i];
        if (quote != 0) {
            if (c == quote) {
                quote = 0;
            }
        } else if (bracket > 0 &&
                   (starts_with(p + i, n - i, "<!--") ||
                    starts_with(p + i, n - i, "<?")))
        {
            bool   comment = p[i + 1] == '!';
            size_t e       = end_after(p + i, n - i, comment ? 4 : 2,
                                       comment ? "-->" : "?>");
            if (e == 0) {
                return 0;
            }
            i += e - 1;
        } else if (c == '"' || c == '\'') {
            quote = c;
        } else if (c == '[' && subset) {
            bracket++;
        } else if (c == ']' && bracket > 0) {
            bracket--;
        } else if (c == '>' && bracket == 0) {
            return i + 1;
        }
    }
    return 0;
}

/* The item starting at @p pos, before @p len. */
static void
scan_item(const char *in, size_t len, size_t pos, Item *it)
{
    const char *p   = in + pos;
    size_t      n   = len - pos;
    size_t      end = 0;

    it->p = p;
    if (p[0] != '<' || !starts_construct(p, n)) {
        size_t i = 1;
        while (i < n && !(p[i] == '<' && starts_construct(p + i, n - i))) {
            i++;
        }
        it->kind = ITEM_TEXT;
        it->n    = i;
        it->open = false;
        return;
    }
    if (starts_with(p, n, "<!--")) {
        it->kind = ITEM_MARKUP;
        end      = end_after(p, n, 4, "-->");
    } else if (starts_with(p, n, "<![CDATA[")) {
        it->kind = ITEM_CDATA;
        end      = end_after(p, n, 9, "]]>");
    } else if (p[1] == '!') {
        it->kind = ITEM_MARKUP;
        end      = decl_end(p, n, starts_with(p, n, "<!DOCTYPE"));
    } else if (p[1] == '?') {
        it->kind = ITEM_MARKUP;
        end      = end_after(p, n, 2, "?>");
    } else {
        end      = tag_end(p, n);
        it->kind = p[1] == '/'                    ? ITEM_END
                   : (end >= 2 && p[end - 2] == '/') ? ITEM_EMPTY
                                                     : ITEM_START;
    }
    it->open = end == 0;
    it->n    = it->open ? n : end;
}

/* The next item from *@p pos that is written -- terminated markup is left
   out under DROP_MARKUP -- advancing *@p pos past it; false at the end. */
static bool
next_kept(const Layout *lay, size_t *pos, Item *it)
{
    while (*pos < lay->len) {
        scan_item(lay->in, lay->len, *pos, it);
        *pos += it->n;
        if (!lay->drop_markup || it->kind != ITEM_MARKUP || it->open) {
            return true;
        }
    }
    return false;
}

/* True when the start tag that ended at @p pos begins a leaf: text runs and
   terminated CDATA sections only, then a terminated end tag. A byte scan;
   nothing is copied. */
static bool
leaf_follows(const Layout *lay, size_t pos)
{
    Item it;
    while (next_kept(lay, &pos, &it)) {
        if (it.open) {
            return false;
        }
        if (it.kind == ITEM_END) {
            return true;
        }
        if (it.kind != ITEM_TEXT && it.kind != ITEM_CDATA) {
            return false;
        }
    }
    return false;
}

/* Drain the pending output once it holds a chunk, so a long item (an
   unterminated construct can be the rest of the input) streams too. */
static bool
lay_drain(Layout *lay)
{
    if (axl_string_len(lay->out) < REFORMAT_CHUNK) {
        return true;
    }
    lay->status = drain(lay->out, lay->stream, lay->map,
                        lay->ascii_out, false);
    return lay->status == AXL_OK;
}

/* Append @p n bytes as they are, a chunk at a time. */
static bool
lay_raw(Layout *lay, const char *p, size_t n)
{
    while (n > 0) {
        size_t piece = n < REFORMAT_CHUNK ? n : REFORMAT_CHUNK;
        if (axl_string_append_len(lay->out, p, piece) != AXL_OK) {
            lay->status = AXL_NO_RESOURCES;
            return false;
        }
        p += piece;
        n -= piece;
        if (!lay_drain(lay)) {
            return false;
        }
    }
    return true;
}

/* Start a line at the current depth: nothing before the first one, and
   no line at all in compact output. */
static bool
lay_line(Layout *lay)
{
    if (!lay->pretty) {
        return true;
    }
    if (!lay->line_open) {
        lay->line_open = true;
        return true;
    }
    size_t levels = lay->depth < AXL_XML_WRITER_MAX_DEPTH
                        ? lay->depth : AXL_XML_WRITER_MAX_DEPTH;
    if (!axl_xml_append_break(lay->out, levels, lay->width)) {
        lay->status = AXL_NO_RESOURCES;
        return false;
    }
    return true;
}

/* Append a terminated tag on one line: outside a quoted value each
   whitespace run as one space, inside one each CRLF, CR or LF as a space
   (what attribute-value normalization reads anyway). An unterminated tag
   is copied as it stands. */
static bool
lay_tag(Layout *lay, const Item *it)
{
    const char *p = it->p;
    size_t      n = it->n;
    if (it->open) {
        return lay_raw(lay, p, n);
    }
    TagQuote q   = { 0, false };
    size_t   run = 0;   /* the first byte not yet written */
    for (size_t i = 0; i < n; i++) {
        char c     = p[i];
        bool value = tag_step(&q, c);
        if (value ? (c != '\r' && c != '\n') : !is_blank(c)) {
            continue;
        }
        if (!lay_raw(lay, p + run, i - run)) {
            return false;
        }
        /* The bytes skipped change no quote state: blanks outside a value
           never do, and an LF inside one is not its quote. */
        if (!value) {
            while (i + 1 < n && is_blank(p[i + 1])) {
                i++;
            }
        } else if (c == '\r' && i + 1 < n && p[i + 1] == '\n') {
            i++;
        }
        if (!lay_raw(lay, " ", 1)) {
            return false;
        }
        run = i + 1;
    }
    return lay_raw(lay, p + run, n - run);
}

/* Append a CDATA section. Under ASCII_OUT a terminated one is closed and
   reopened around its escaped runs here, the one place a byte's position
   changes its spelling; the drain maps everything else (an unterminated
   section's content included) as one stream. A long content is escaped a
   chunk at a time, each cut moved back off continuation bytes (at most 3)
   so no well-formed sequence spans it: a run that crosses a cut is then
   written as two adjacent sections -- the same character data. */
static bool
lay_cdata(Layout *lay, const Item *it)
{
    const char *body = it->p + 9;
    size_t      n    = it->n - 12;
    if (!lay->ascii || it->open || ascii_clean(body, n)) {
        return lay_raw(lay, it->p, it->n);
    }
    while (n > 0) {
        size_t k = n;
        if (k > REFORMAT_CHUNK) {
            k = REFORMAT_CHUNK;
            for (int i = 0; i < 3 && ((unsigned char)body[k] & 0xC0) == 0x80;
                 i++)
            {
                k--;
            }
        }
        if (!ascii_encode(lay->out, body, k, true, NULL)) {
            lay->status = AXL_NO_RESOURCES;
            return false;
        }
        body += k;
        n    -= k;
        if (!lay_drain(lay)) {
            return false;
        }
    }
    return true;
}

/* True when @p p[0..n) is whitespace only. */
static bool
all_blank(const char *p, size_t n)
{
    for (size_t i = 0; i < n; i++) {
        if (!is_blank(p[i])) {
            return false;
        }
    }
    return true;
}

/* Lay out one item; @p next is the position after it. False on
   allocation failure. */
static bool
lay_item(Layout *lay, const Item *it, size_t next)
{
    if (lay->keep_blanks) {
        return it->kind == ITEM_CDATA ? lay_cdata(lay, it)
                                      : lay_raw(lay, it->p, it->n);
    }
    /* Two text items meet only where DROP_MARKUP left markup out between
       them; the second continues the first's line, blank or not. */
    bool joined  = lay->in_text;
    lay->in_text = false;
    switch (it->kind) {
    case ITEM_TEXT:
        if (lay->leaf) {
            return lay_raw(lay, it->p, it->n);
        }
        if (!joined && all_blank(it->p, it->n)) {
            return true;
        }
        lay->in_text = true;
        return (joined || lay_line(lay)) && lay_raw(lay, it->p, it->n);
    case ITEM_CDATA:
        return (lay->leaf || lay_line(lay)) && lay_cdata(lay, it);
    case ITEM_START:
        if (!lay_line(lay) || !lay_tag(lay, it)) {
            return false;
        }
        if (leaf_follows(lay, next)) {
            lay->leaf = true;
        } else {
            lay->depth++;
        }
        return true;
    case ITEM_EMPTY:
        return lay_line(lay) && lay_tag(lay, it);
    case ITEM_END:
        if (lay->leaf) {
            lay->leaf = false;
            return lay_tag(lay, it);
        }
        if (lay->depth > 0) {
            lay->depth--;
        }
        return lay_line(lay) && lay_tag(lay, it);
    case ITEM_MARKUP:
        return lay_line(lay) && lay_raw(lay, it->p, it->n);
    }
    return true;
}

/* AXL_XML_REFORMAT_RECOVER's pass over input the validating pass refused:
   each construct and text run of @p in on its own line, by its delimiters
   alone (see the flag's contract), streamed to @p out like the normal
   pass. */
static AxlStatus
recover_layout(const char *in, size_t len, AxlXmlFlags flags,
               AxlStream *out, OutMap map)
{
    Layout   lay = { 0 };
    AsciiOut a   = { 0 };

    lay.stream      = out;
    lay.map         = map;
    lay.ascii_out   = &a;
    lay.status      = AXL_OK;
    lay.in          = in;
    lay.len         = len;
    lay.width       = AXL_XML_INDENT_OF(flags);
    lay.pretty      = (flags & AXL_XML_HAS_INDENT) != 0;
    lay.keep_blanks = (flags & AXL_XML_REFORMAT_KEEP_BLANKS) != 0;
    lay.drop_markup = (flags & AXL_XML_REFORMAT_DROP_MARKUP) != 0;
    lay.ascii       = map == MAP_ASCII;
    lay.out         = axl_string_new(NULL);
    if (lay.ascii) {
        a.buf = axl_string_new(NULL);
    }
    AxlStatus rc  = AXL_OK;
    size_t    pos = 0;
    if (lay.out == NULL || (lay.ascii && a.buf == NULL)) {
        rc = AXL_NO_RESOURCES;
    } else if (axl_xml_utf8_bom(in, len)) {
        /* Kept as the normal pass keeps it; an ASCII file has no use for
           one. */
        pos = 3;
        if (!lay.ascii && !lay_raw(&lay, in, 3)) {
            rc = AXL_NO_RESOURCES;
        }
    }
    Item it;
    while (rc == AXL_OK && next_kept(&lay, &pos, &it)) {
        if (!lay_item(&lay, &it, pos)) {
            rc = lay.status;
        }
    }
    if (rc == AXL_OK && lay.line_open && !lay_raw(&lay, "\n", 1)) {
        rc = AXL_NO_RESOURCES;
    }
    if (lay.out != NULL) {
        rc = finish_output(lay.out, out, map, &a, rc);
    }
    axl_string_free(lay.out);
    axl_string_free(a.buf);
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
       refuse them. ASCII_OUT governs LATIN1_OUT: its output holds no byte
       the Latin-1 view maps (no NUL, nothing above 0x7F), so that pass is
       skipped rather than run for nothing. */
    bool ascii       = (flags & AXL_XML_REFORMAT_ASCII_OUT) != 0;
    bool latin1      = (flags & AXL_XML_REFORMAT_LATIN1_OUT) != 0 && !ascii;
    bool keep_blanks = (flags & AXL_XML_REFORMAT_KEEP_BLANKS) != 0;
    bool recover     = (flags & AXL_XML_REFORMAT_RECOVER) != 0;
    AxlXmlFlags rflags =
        (keep_blanks ? 0 : AXL_XML_SKIP_BLANKS) |
        ((flags & AXL_XML_REFORMAT_DROP_MARKUP) != 0
             ? 0 : AXL_XML_REPORT_MARKUP) |
        (flags & AXL_XML_UTF8_STRICT);
    /* A buffer dumped from memory is often NUL-terminated or padded. */
    while (len > 0 && in[len - 1] == '\0') {
        len--;
    }

    /* Pass 1: validate. A malformed document writes NOTHING, so a caller
       can fall back to another printer without the output doubling up. The
       pass costs a parse and no output; it is the price of that guarantee
       while still streaming. */
    AxlStatus rc = validate(in, len, rflags, ascii, err_line, err_col,
                            err_msg);
    /* Every AXL_INVALID validate() returns is an error in the document (the
       arguments were checked above), so RECOVER lays it out instead -- all
       but UTF-16, which a byte-wise layout would garble. The error outs
       keep what validate() set. */
    if (rc == AXL_INVALID && recover && !axl_xml_utf16_bom(in, len)) {
        return recover_layout(in, len, flags, out,
                              ascii ? MAP_ASCII
                                    : latin1 ? MAP_LATIN1 : MAP_NONE);
    }
    if (rc != AXL_OK) {
        return rc;
    }
    flags &= AXL_XML_KNOWN_MASK;

    /* Pass 2: re-emit. */
    /* validate() proved the encoding; no second strict scan. */
    AxlXmlReader *r = axl_xml_reader_new_full(
        in, len, rflags & ~(AxlXmlFlags)AXL_XML_UTF8_STRICT);
    AxlString    *pending = axl_string_new(NULL);
    AsciiOut      asc     = { 0 };
    if (ascii) {
        asc.buf  = axl_string_new(NULL);
        asc.join = axl_string_new(NULL);
    }
    bool ready = r != NULL && pending != NULL &&
                 (!ascii || (asc.buf != NULL && asc.join != NULL));

    /* The reader skips a UTF-8 byte order mark; keep it in the output
       (an ASCII file has no use for one). */
    if (ready && !ascii && axl_xml_utf8_bom(in, len) &&
        axl_string_append_len(pending, in, 3) != AXL_OK)
    {
        ready = false;
    }
    if (!ready) {
        axl_xml_reader_free(r);
        axl_string_free(pending);
        axl_string_free(asc.buf);
        axl_string_free(asc.join);
        return AXL_NO_RESOURCES;
    }

    AxlXmlWriter w;
    axl_xml_writer_init(&w, pending, flags);

    AsciiOut   *a        = ascii ? &asc : NULL;
    OutMap      map      = latin1 ? MAP_LATIN1 : MAP_NONE;
    AxlXmlToken t;
    bool        done     = false;
    bool        oom      = false;
    TextJoin    join     = { { 0, 0 }, 0 };
    while (!done && axl_xml_reader_next(r, &t)) {
        bool plain_text = t.type == AXL_XML_TOKEN_TEXT && !t.is_cdata;
        /* Nothing but plain text can complete a held prefix. */
        if (a != NULL && !plain_text &&
            !ascii_flush_held(a, &w, &join))
        {
            oom = true;
            break;
        }
        if (t.type != AXL_XML_TOKEN_TEXT) {
            join.len = 0;
        }
        switch (t.type) {
        case AXL_XML_TOKEN_START_ELEMENT:
            oom = !copy_start(r, &t, &w, keep_blanks, a);
            break;
        case AXL_XML_TOKEN_END_ELEMENT:
            axl_xml_writer_end_element(&w);
            break;
        case AXL_XML_TOKEN_TEXT:
            if (a != NULL) {
                oom = !ascii_text(a, &w, &join, &t);
            } else {
                write_text(&w, &join, t.raw, t.raw_len);
            }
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
        if (oom || axl_xml_writer_error(&w)) {
            break;
        }
        if (axl_string_len(pending) >= REFORMAT_CHUNK) {
            rc = drain(pending, out, map, NULL, false);
            if (rc != AXL_OK) {
                break;
            }
        }
    }

    if (rc == AXL_OK) {
        rc = reader_status(r, err_line, err_col, err_msg);
    }
    /* Every document the reader accepts is one the writer can write (same
       depth cap, raw values that always fit a quote, one declaration first,
       at most one DOCTYPE before the root), so a writer error with a clean
       reader is its string failing to grow. */
    if (rc == AXL_OK && (oom || axl_xml_writer_error(&w))) {
        rc = AXL_NO_RESOURCES;
    }
    axl_xml_writer_finish(&w);
    rc = finish_output(pending, out, map, NULL, rc);
    axl_xml_reader_free(r);
    axl_string_free(pending);
    axl_string_free(asc.buf);
    axl_string_free(asc.join);
    return rc;
}
