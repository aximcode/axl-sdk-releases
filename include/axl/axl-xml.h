/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-xml.h
 *
 * Streaming XML writer + pull-token reader. Caller-managed
 * namespaces: the writer treats qnames like `D:multistatus` as
 * opaque strings; namespace declarations are normal attributes.
 * The reader returns one token at a time — START_ELEMENT,
 * END_ELEMENT, TEXT, END_DOCUMENT, plus the markup tokens when
 * #AXL_XML_REPORT_MARKUP asks for them — and attributes are
 * looked up by name (axl_xml_reader_attr) or enumerated in source
 * order (axl_xml_reader_attr_at) while positioned at a
 * START_ELEMENT.
 *
 * Out of scope (intentional): DTD validation, schema validation
 * (XSD / RelaxNG), XPath, XSLT, XML signatures.
 *
 * @par Encoding
 * The reader is BYTE-TRANSPARENT: it does not validate UTF-8, so a
 * stray 0x80-0xFF byte in text or an attribute value passes through
 * unchanged rather than failing the parse. Names are restricted to
 * ASCII. The only bytes the reader itself produces are the UTF-8
 * encodings of numeric character references. A leading UTF-8 byte
 * order mark (EF BB BF) is skipped; UTF-16 input is refused at line 1,
 * column 1. Neither line ends nor attribute values are normalized:
 * what was authored is what is delivered, apart from entity decoding.
 *
 * @par Limits
 * Element nesting is capped at 64 in both the reader and the writer
 * (#AXL_XML_WRITER_MAX_DEPTH). There is
 * NO limit on the length of a text run, an attribute value, or the
 * document: the reader's scratch buffer grows to the largest single
 * token, and a document is bounded only by the caller's buffer.
 *
 * Three APIs:
 *   - AxlXmlWriter — build XML into an AxlString
 *   - AxlXmlReader — pull tokens from an XML buffer
 *   - axl_xml_reformat — re-emit a document, indented or compact,
 *     streaming to an AxlStream (a reader feeding a writer)
 */

#ifndef AXL_XML_H
#define AXL_XML_H

#include <stddef.h>
#include <stdbool.h>
#include <stdint.h>

#include <axl/axl-macros.h>
#include <axl/axl-string.h>
#include <axl/axl-stream.h>

#ifdef __cplusplus
extern "C" {
#endif

// ---------------------------------------------------------------------------
// AxlXmlWriter
// ---------------------------------------------------------------------------

/**
 * AxlXmlFlags:
 *
 * One 64-bit flag word for the XML writer and reader, laid out to AGREE WITH
 * #AxlJsonFlags wherever the two express the same idea.
 *
 * @par Why the layout is shared
 *
 * It was `AxlXmlWriterFlags`, a 2-value enum whose `AXL_XML_WRITER_PRETTY`
 * was `1 << 0` — the same bit as `AXL_JSON_ALLOW_COMMENTS`. Both are plain
 * integers in C, so `axl_json_writer_init(&w, out, AXL_XML_WRITER_PRETTY)`
 * COMPILED and silently asked for JSON comments; gcc even suggested the XML
 * name when a removed JSON one was used.
 *
 * A separate typedef does NOT fix that. `typedef uint64_t AxlXmlFlags` and
 * `typedef uint64_t AxlJsonFlags` are the SAME TYPE to a C compiler, so the
 * mistake still compiles. What fixes it is that **the same bit now means the
 * same thing**: #AXL_XML_INDENT and `AXL_JSON_INDENT` are bit-for-bit
 * identical, so handing one writer the other's indent request is not a trap,
 * it is simply correct. Cross-use is either right or diagnosable — never
 * silently a different feature.
 *
 * The other half is that XML defines nothing in JSON's dialect range (bits
 * 0-9), and axl_xml_writer_init() REFUSES any bit it does not define. So a
 * stray `AXL_JSON_ALLOW_COMMENTS` reaching the XML writer sets the sticky
 * error rather than doing something arbitrary.
 *
 * The READER's flags (#AXL_XML_SKIP_BLANKS, #AXL_XML_REPORT_MARKUP) and
 * axl_xml_reformat()'s own bits live in the same word, at bits JSON does
 * not define; #AXL_XML_UTF8_STRICT is the one shared bit pattern, with
 * #AXL_JSON_UTF8_STRICT's value and meaning. Each side refuses the
 * other's bits: the writer accepts only #AXL_XML_KNOWN_MASK and the reader
 * only #AXL_XML_READER_KNOWN_MASK, so a reader flag handed to the writer (or
 * an indent handed to the reader) is an error, not a silent no-op.
 *
 * @note The reverse direction is weaker, and honestly so: `axl_json_writer_init`
 *     validates only the UTF-8 field's reserved value, not unknown bits
 *     generally, so an XML-only flag reaching it would be ignored rather than
 *     refused. `axl-json.h` reserves the XML-only bits' positions (bits
 *     24-30) and the unit test asserts no JSON flag lands there, so the
 *     worst that path can do is nothing. #AXL_XML_UTF8_STRICT is the
 *     exception by design: it IS #AXL_JSON_UTF8_STRICT, so reaching the
 *     JSON writer it makes that writer refuse ill-formed UTF-8 -- the same
 *     request, honored.
 * @{
 */
typedef uint64_t AxlXmlFlags;

/// Compact output: no indent, no newlines between elements.
#define AXL_XML_DEFAULT      ((AxlXmlFlags)0)

/** Set by #AXL_XML_INDENT; distinguishes "no indent requested" (compact) from
 *  `AXL_XML_INDENT(0)` (newlines, zero indent). Bit 17, matching
 *  `AXL_JSON_HAS_INDENT`. */
#define AXL_XML_HAS_INDENT   ((AxlXmlFlags)1 << 17)

/// Widest indent the packed field can hold. Matches `AXL_JSON_INDENT_MAX`.
#define AXL_XML_INDENT_MAX   63u

/** Pretty-print with @a n spaces per level, and newlines between elements.
 *
 * `AXL_XML_INDENT(2)` is what `AXL_XML_WRITER_PRETTY` used to mean, byte for
 * byte — the width was hardcoded at 2, and making it a parameter is what the
 * shared layout buys for free.
 *
 * CLAMPS to #AXL_XML_INDENT_MAX rather than masking, for the reason
 * `AXL_JSON_INDENT` does: masking wraps an over-large width to a SMALLER one
 * (64 would become 0, i.e. no indent at all), which is a silent wrong answer
 * for a caller that computed the width at runtime. Clamping is wrong in a way
 * you can see.
 *
 * A MACRO, so it stays a constant expression usable in a file-scope
 * initializer and a C++ `constexpr`. That costs evaluating @a n twice — use
 * axl_xml_indent() for a side-effecting or runtime width. */
#define AXL_XML_INDENT(n)                                                   \
    (AXL_XML_HAS_INDENT |                                                   \
     ((AxlXmlFlags)((uint32_t)(n) > AXL_XML_INDENT_MAX                      \
                    ? AXL_XML_INDENT_MAX : (uint32_t)(n)) << 32))

/// The indent WIDTH field as a mask over the flags word (bits 32-37).
#define AXL_XML_INDENT_MASK  ((AxlXmlFlags)0x3F << 32)

/// Extract the indent width (0 when #AXL_XML_HAS_INDENT is clear).
#define AXL_XML_INDENT_OF(f) \
    ((uint32_t)((((AxlXmlFlags)(f)) & AXL_XML_INDENT_MASK) >> 32))

/** Every bit the XML writer defines. Anything outside this is refused by
 *  axl_xml_writer_init() — which is what stops a JSON dialect bit from
 *  arriving here and meaning nothing in particular. */
#define AXL_XML_KNOWN_MASK   (AXL_XML_HAS_INDENT | AXL_XML_INDENT_MASK)

/** READER: skip whitespace-only text that is LAYOUT.
 *
 * Indentation in already-pretty input arrives as TEXT tokens made of
 * spaces, tabs, CRs and LFs. With this flag the reader drops such a run
 * when its element has ELEMENT-ONLY content: at least one child element
 * and no other character data directly inside it (comments and PIs do
 * not count). Everywhere else the run is data and is kept:
 *
 * - an element with no child elements keeps it (`<a> </a>` yields one
 *   space: there the whitespace is the value);
 * - a MIXED element — one holding non-whitespace text or a CDATA section
 *   directly — keeps every run (`<p>hi <b>x</b> <i/>!</p>` keeps the
 *   space between its children).
 *
 * A whitespace run spelled with character references (`&#32;`) is not
 * layout and is never skipped, nor is CDATA. The test is over the
 * element's whole content, so the reader looks ahead the first time an
 * element needs it (a byte scan, at most once per element: O(size x
 * depth) over a document in the worst case). This is
 * libxml2's blank-node rule (`xmllint --noblanks`, `areBlanks`) made
 * exact by lookahead, and a superset of pugixml's
 * `parse_ws_pcdata_single`. Bit 24, which JSON does not define. */
#define AXL_XML_SKIP_BLANKS    ((AxlXmlFlags)1 << 24)

/** READER: deliver the XML declaration, processing instructions,
 *  comments and the DOCTYPE as tokens instead of skipping them.
 *
 * Without it (the default) they are skipped silently. With it they
 * arrive as #AXL_XML_TOKEN_DECLARATION, #AXL_XML_TOKEN_PI,
 * #AXL_XML_TOKEN_COMMENT and #AXL_XML_TOKEN_DOCTYPE, each carrying its
 * exact source bytes in `raw` for axl_xml_writer_markup_raw(). The
 * DOCTYPE is still never INTERPRETED — its internal subset is passed
 * through as bytes, and no entity it declares is ever expanded. Bit 25,
 * which JSON does not define. */
#define AXL_XML_REPORT_MARKUP  ((AxlXmlFlags)1 << 25)

/** READER: an ill-formed UTF-8 sequence is a parse error.
 *
 * The reader is otherwise byte-transparent: it does not check the input's
 * encoding, and a stray byte reaches a token's bytes as it came. With this
 * flag axl_xml_reader_new_full() checks the whole input against the
 * Unicode definition of well-formed UTF-8 (Unicode 3.9, Table 3-7) -- one
 * extra pass over the bytes -- BEFORE the first token, so a document
 * holding one ill-formed sequence yields no token at all (and
 * axl_xml_reformat() writes nothing, unless #AXL_XML_REFORMAT_RECOVER lays
 * the document out instead), wherever in it the sequence sits.
 * As with a refused flag, the reader is still returned; the error is
 * sticky, and the first axl_xml_reader_next() returns false. A UTF-16
 * byte order mark is refused as UTF-16 first.
 *
 * The error is reported at the sequence's FIRST byte, with the reader's
 * usual 1-based line and byte column (a leading byte order mark is not
 * counted). A sequence is classified at the first byte that decides it --
 * the lead, then the second byte after E0, ED, F0 or F4, then a missing
 * continuation -- so E0 80 is overlong even at the end of the input, and
 * E0 followed by `<` is truncated. The messages:
 *
 * - `ill-formed UTF-8: lone continuation byte` (80-BF where no sequence
 *   is open);
 * - `ill-formed UTF-8: truncated sequence` (a lead whose continuation
 *   bytes stop short: the input ends, or another byte comes first);
 * - `ill-formed UTF-8: overlong sequence` (C0, C1, E0 80-9F, F0 80-8F);
 * - `ill-formed UTF-8: surrogate` (ED A0-BF: U+D800-U+DFFF);
 * - `ill-formed UTF-8: above U+10FFFF` (F4 90-BF, F5-F7);
 * - `ill-formed UTF-8: invalid byte` (F8-FF, which begin nothing).
 *
 * Because the check runs first, an ill-formed byte is reported even when
 * a syntax error comes earlier in the document (JSON's check runs after
 * its parse, so there a syntax error wins). It checks the ENCODING only:
 * XML 1.0's `Char` production is not enforced, so a NUL (U+0000, which the
 * reader accepts in text and attribute values), another C0 control or
 * U+FFFE passes.
 *
 * The value is #AXL_JSON_UTF8_STRICT's, with the same meaning on the read
 * side ("ill-formed => error at parse time"): the two modules share one
 * flag layout, so a flag that reaches the other module is either correct
 * or refused. The other values of that two-bit field (1 << 10, 3 << 10)
 * mean nothing to XML and are refused. Accepted by
 * axl_xml_reader_new_full() and axl_xml_reformat(); the writer refuses
 * it. */
#define AXL_XML_UTF8_STRICT  ((AxlXmlFlags)2 << 10)

/** Every bit the XML READER defines; axl_xml_reader_new_full() refuses
 *  anything else. Disjoint from #AXL_XML_KNOWN_MASK. */
#define AXL_XML_READER_KNOWN_MASK \
    (AXL_XML_SKIP_BLANKS | AXL_XML_REPORT_MARKUP | AXL_XML_UTF8_STRICT)

/** REFORMAT: write a byte that is not part of well-formed UTF-8 as the
 *  Latin-1 character of the same value -- for DISPLAY.
 *
 * The reader is byte-transparent, so a stray 0x80-0xFF byte (a BIOS string
 * in a single-byte code page, say) reaches the output unchanged, and a
 * UTF-8 console then skips or misdecodes it (axl_stdout skips a lone
 * continuation, a byte F8-FF and a lead the next byte does not continue,
 * and decodes an overlong form or a surrogate as if it were valid). With
 * this flag axl_xml_reformat() writes each byte at which well-formed UTF-8
 * does not start (by axl_utf8_validate()'s rules: a lone continuation, a
 * truncated or overlong sequence, a surrogate, or one of the bytes C0, C1
 * and F5-FF) as the two-byte UTF-8 of U+0080-U+00FF, the code point with
 * that byte's value, and carries on from the next byte. A NUL inside the
 * document (the reader accepts one in text and values) is written as
 * U+2400, SYMBOL FOR NULL, since a console string would end at it.
 * Well-formed UTF-8 and every other ASCII byte pass through untouched, so
 * the output is always well-formed UTF-8, and a stray byte reaches the
 * console as the CHAR16 a byte-per-CHAR16 printer would write (0x80-0x9F
 * are C1 controls, which a console may show as nothing).
 *
 * The bytes are judged as ONE stream, however the output is cut into
 * writes: a sequence two text pieces form once markup between them is left
 * out (#AXL_XML_REFORMAT_DROP_MARKUP) is judged whole. With
 * #AXL_XML_UTF8_STRICT too, every byte this flag would map is already a
 * parse error except a NUL inside the document, which is still written as
 * U+2400; the combination is accepted.
 *
 * The output is then a view, not the document: every mapped byte differs
 * from the source, and an encoding declaration is copied unchanged, so a
 * consumer that trusts it misreads the result. Leave the flag off to
 * write a file another parser will read.
 *
 * axl_xml_reformat() only: the writer and the reader refuse it. Bit 26,
 * which JSON does not define. */
#define AXL_XML_REFORMAT_LATIN1_OUT  ((AxlXmlFlags)1 << 26)

/** REFORMAT: keep whitespace-only text.
 *
 * axl_xml_reformat() reads with #AXL_XML_SKIP_BLANKS by default, dropping
 * layout whitespace so it can lay the document out afresh. With this flag
 * it does not: every whitespace-only run inside the root is kept as text,
 * and EVERY element is written inline, so the source's own whitespace is
 * the only layout inside the root -- a document that was already laid out
 * keeps it, and one with no whitespace gets none. An indent then lays out
 * only what is outside the root (a line after the declaration, the
 * DOCTYPE, each comment or PI, and the root); compact output adds nothing
 * anywhere. In exchange, parse(in) and parse(output) yield the same token
 * sequence, read without #AXL_XML_SKIP_BLANKS and with
 * #AXL_XML_REPORT_MARKUP. (With #AXL_XML_REFORMAT_DROP_MARKUP too, the
 * text runs either side of a dropped comment or PI come back as ONE run,
 * their concatenation. With #AXL_XML_REFORMAT_ASCII_OUT, the escaped
 * characters of a CDATA section come back as plain text, which joins any
 * text run beside it -- the character data is the same, its runs are not --
 * and a control character comes back as its Control Picture.)
 * axl_xml_reformat() only: the writer and the reader refuse it. Bit 27,
 * which JSON does not define. */
#define AXL_XML_REFORMAT_KEEP_BLANKS  ((AxlXmlFlags)1 << 27)

/** REFORMAT: leave out the XML declaration, comments, processing
 *  instructions and the DOCTYPE.
 *
 * axl_xml_reformat() reads with #AXL_XML_REPORT_MARKUP by default and
 * copies each of them. With this flag it reads without it, so none is
 * written: only elements, attributes, text and CDATA remain. Text on
 * either side of a dropped comment or PI is written adjacent, so it reads
 * back as ONE text run (`<a>x<!--c-->y</a>` becomes
 * `<a>xy</a>`). Where the join would spell `]]>`, which character data may
 * not hold (the reader refuses one in the source), its `>` is written
 * `&gt;`. A leading byte order mark is still written (it is the
 * encoding's mark, not markup), except under #AXL_XML_REFORMAT_ASCII_OUT,
 * which never writes one. A DOCTYPE is still parsed: a second one is
 * still an error, and so is a reference to an entity it declares.
 * axl_xml_reformat() only: the writer and the reader refuse it. Bit 28,
 * which JSON does not define. */
#define AXL_XML_REFORMAT_DROP_MARKUP  ((AxlXmlFlags)1 << 28)

/** REFORMAT: write pure ASCII -- every byte of the output is below 0x80 --
 *  and lose nothing a reference can carry.
 *
 * For output that passes through a byte-narrowing channel: the UEFI Shell's
 * `>a` redirect writes each UCS-2 unit as one byte, so a non-ASCII
 * character would land as a raw byte a parser rejects as invalid UTF-8.
 * With this flag nothing non-ASCII reaches the output:
 *
 * - **Text and attribute values.** A well-formed non-ASCII UTF-8 sequence
 *   is written as a hexadecimal character reference to its code point:
 *   uppercase, minimal digits, no padding (U+00E9 is `&#xE9;`, U+20AC
 *   `&#x20AC;`, U+1F600 `&#x1F600;`). A byte at which well-formed UTF-8
 *   does not start (by the same rules as #AXL_XML_REFORMAT_LATIN1_OUT) is
 *   written as a reference to the Latin-1 character of its value (a lone
 *   0x80 is `&#x80;`, 0xFF `&#xFF;`; U+0080-U+009F are XML 1.0 `Char`s).
 *   ASCII is written as it came, and so are the references and entities
 *   already in the source, which are ASCII.
 * - **Control characters.** A raw byte 0x00-0x1F other than TAB, LF and
 *   CR, in text, an attribute value or CDATA (the reader accepts one), is
 *   no XML 1.0 `Char`, even as a reference; it is written as the Control
 *   Pictures character U+2400 + its value (a NUL is `&#x2400;`, 0x01
 *   `&#x2401;`, ESC `&#x241B;`). That is visible but lossy: a real U+2401
 *   in the source reads back the same. TAB, LF and CR are written as they
 *   came.
 * - **CDATA.** A reference means nothing inside a CDATA section, so the
 *   section is closed before each run of escaped characters (non-ASCII or
 *   a control character) and reopened after it: a section holding `a`,
 *   U+00E9 and `b` is written `<![CDATA[a]]>&#xE9;<![CDATA[b]]>`, and one
 *   holding `a` and the byte 0x01 is written `<![CDATA[a]]>&#x2401;`. No
 *   empty section is written for a run at either end; a section with
 *   nothing to escape is copied as it came, an empty one included.
 * - **Markup that would be written** -- the XML declaration, a PI's target
 *   and body, a comment, the DOCTYPE (name, literals and internal subset)
 *   -- has no ASCII spelling for a non-ASCII byte or a control character
 *   (other than TAB, LF and CR): no reference is recognized there. One
 *   there makes axl_xml_reformat() return #AXL_INVALID from its validating
 *   pass, writing NOTHING, at its first such byte (the reader's 1-based
 *   line and byte column, a leading byte order mark not counted), with the
 *   message `non-ASCII in X with AXL_XML_REFORMAT_ASCII_OUT` or
 *   `control character in X with AXL_XML_REFORMAT_ASCII_OUT`, where X is
 *   `the XML declaration`, `a processing instruction target`, `a
 *   processing instruction` (the body), `a comment` or `a DOCTYPE`.
 *   #AXL_XML_REFORMAT_DROP_MARKUP is the way out: markup that is left out
 *   is not written, so its bytes are not judged. (Element and attribute
 *   names need nothing: the reader already refuses a non-ASCII byte in
 *   one, with or without this flag.) The reader's own error is reported
 *   instead when it stops the parse first: a syntax error earlier in the
 *   document or inside the same construct (an unterminated comment), or,
 *   with #AXL_XML_UTF8_STRICT, an ill-formed sequence anywhere.
 * - **Byte order mark.** A leading UTF-8 byte order mark is not written:
 *   it is non-ASCII, and marks nothing in an ASCII file. (U+FEFF anywhere
 *   else is a character like any other: `&#xFEFF;`.)
 *
 * The bytes are judged as ONE stream, as #AXL_XML_REFORMAT_LATIN1_OUT
 * judges them: a character split between two text pieces that
 * #AXL_XML_REFORMAT_DROP_MARKUP joins is written as one reference, wherever
 * the output's ~4 KiB drains fall.
 *
 * An encoding declaration is copied unchanged. The output is valid under
 * any ASCII-compatible encoding it names, because it is ASCII and a
 * reference denotes a Unicode code point whatever the encoding (one naming
 * UTF-16 is as wrong for the output as it was for the input). The INPUT is
 * still read as UTF-8, as without the flag: a Latin-1 document whose bytes
 * happen to form a UTF-8 sequence (C3 A9) is written as that character
 * (`&#xE9;`). So for well-formed UTF-8 input with no control character,
 * parse(in) and parse(output) yield the same elements, attributes and
 * character data as without the flag -- except that the escaped
 * characters of a CDATA section read back as plain text, which joins any
 * text run beside it: the character data is the same, its division into
 * runs is not. U+FFFE and U+FFFF, which
 * are well-formed UTF-8 but no XML 1.0 `Char`, are written `&#xFFFE;` and
 * `&#xFFFF;`, which a strict parser refuses as it refuses the raw input.
 *
 * With #AXL_XML_REFORMAT_LATIN1_OUT: accepted, and this flag governs every
 * byte -- the NUL LATIN1_OUT writes as U+2400 included -- so the output is
 * the same as with this flag alone. With #AXL_XML_UTF8_STRICT: accepted;
 * an ill-formed sequence is then that flag's parse error, reported first
 * (with its own message, even inside markup), so no byte reaches the
 * stray-byte rule; every other rule here still applies. With
 * #AXL_XML_REFORMAT_KEEP_BLANKS: accepted, and its token round trip holds
 * modulo the CDATA splits and control characters above.
 *
 * axl_xml_reformat() only: the writer and the reader refuse it. Bit 29,
 * which JSON does not define. */
#define AXL_XML_REFORMAT_ASCII_OUT  ((AxlXmlFlags)1 << 29)

/** REFORMAT: lay out a malformed document instead of refusing it.
 *
 * For a caller that prints whatever it is given -- a capture cut short, or
 * one an older printer broke inside its tags -- and would otherwise keep a
 * fallback printer of its own for #AXL_INVALID. Pass @p err_msg with this
 * flag: it is the only way to learn that the output was recovered.
 *
 * **Input the call accepts without this flag:** no change. The output is
 * byte-identical to the output without it, and @p err_msg is NULL.
 *
 * **Input the call refuses without this flag** -- #AXL_INVALID with
 * @p err_msg set: a parse error, or an #AXL_XML_REFORMAT_ASCII_OUT
 * refusal -- is instead written through a LAYOUT pass, and the call
 * returns #AXL_OK with @p err_line, @p err_col and @p err_msg set to the
 * values the call without this flag reports (the reader's first error, or
 * with #AXL_XML_UTF8_STRICT the ill-formed sequence, which that check finds
 * before any syntax error). So #AXL_OK with @p err_msg non-NULL means
 * "recovered". The one exception is UTF-16 input (an FF FE or FE FF byte
 * order mark): a byte-wise layout of it would be nonsense, so it stays
 * #AXL_INVALID with nothing written. (UTF-16 without a mark is not
 * detected, and is laid out byte by byte.)
 *
 * The layout pass neither validates nor repairs: it lays out what is
 * there, construct by construct, with no notion of names, nesting or a
 * root. Nothing is added to close anything, `<a></a>` is never rewritten
 * `<a/>`, and attribute quotes are left as they came.
 *
 * - **Constructs.** A `<` starts one only when the next byte is an ASCII
 *   letter, `_`, `:`, a byte 0x80-0xFF, `/`, `!` or `?`; any other `<`
 *   (`a < b`, `<3`, a `<` that is the last byte) is text. (0x80-0xFF starts
 *   one on purpose: a capture may hold Latin-1 names the reader refuses.)
 *   The opener classifies it, case-sensitively: `<!--` a comment, `<![CDATA[`
 *   a CDATA section, `<!DOCTYPE` a DOCTYPE, any other `<!` a declaration,
 *   `<?` a PI (the XML declaration included), `</` an end tag, anything
 *   else a start tag -- an empty-element tag when the byte right before its
 *   closing `>` in the source is `/` (`<a/>`, `<a b="1"/>`; not `<a / >`).
 * - **Where a construct ends.** The search starts after the opener. A
 *   comment ends at the first `-->`, a CDATA section at the first `]]>`, a
 *   PI at the first `?>`. A tag ends at its first `>` outside a quoted
 *   attribute value; a quote opens a value only as the first
 *   non-whitespace byte after a `=` (so the apostrophe in `<a b=don't>`
 *   opens nothing), and the same quote closes it. A declaration ends at its
 *   first `>` outside a quoted literal (a double or a single quote opens one); a
 *   DOCTYPE likewise, and also outside its `[...]` internal subset,
 *   stepping over the comments and PIs inside the subset whole. So `<!-->`
 *   and `<?>` do not end where they start, `<![CDA>` is a declaration, and
 *   `<!-` cut off by the end of the input an unterminated one.
 * - **Unterminated.** A construct that does not end -- an unclosed quote, a
 *   `<` with no `>`, a comment with no `-->` -- runs to the end of the input
 *   and is written raw, as it stands, on its own line. It counts by its
 *   opener for depth (an unterminated `</a` dedents before it is written)
 *   but never forms a leaf.
 * - **Lines.** With #AXL_XML_INDENT(n) each construct starts a new line,
 *   indented n spaces per level of depth; nothing is written before the
 *   first one (a byte order mark sits at the start of the first line), and
 *   the output ends with one line break when anything was written. The pass
 *   ADDS no line break inside a construct, and writes a terminated tag so
 *   it stays on one line: outside a quoted value each run of whitespace
 *   (space, TAB, CR, LF) becomes one space, wherever it sits (`<a >` and `<a />` stay
 *   that way; `</M` CRLF `odifier>` is written `</M odifier>` -- laid out,
 *   not repaired); inside a quoted value each CRLF, CR or LF becomes one
 *   space and a TAB is kept, which is the value attribute-value
 *   normalization reads anyway. A comment, PI, CDATA section, DOCTYPE or
 *   declaration is copied as authored, its own line breaks included.
 *   Without an indent (compact) the pass adds no line break or indentation
 *   at all; tags are still written as above.
 * - **Depth.** It goes up by one after a start tag and down by one before
 *   an end tag, clamped at 0, whatever the names: `<a><b></a></b>` is laid
 *   out as if it nested. Every other construct leaves it unchanged. The
 *   count is unbounded; the indentation stops growing at
 *   #AXL_XML_WRITER_MAX_DEPTH levels, the deepest the well-formed path
 *   writes, so a run of unclosed tags cannot make the output quadratic.
 * - **Text.** A text run is the bytes between two constructs. A
 *   whitespace-only run (space, TAB, CR, LF) is dropped, except in a leaf.
 *   Any other run is copied raw -- CRLFs, references and leading or
 *   trailing whitespace included -- on its own line at the current depth.
 * - **Leaves.** A start tag, then text runs and CDATA sections only, then a
 *   terminated end tag (any end tag: names are not compared) is written on
 *   one line, `<a>text</a>`, as without this flag; so is a start tag
 *   directly followed by an end tag, `<a></a>`. The leaf keeps all of its
 *   text, whitespace-only included (`<a> </a>`: there it is the value).
 *   A comment or PI between them makes it no leaf, unless
 *   #AXL_XML_REFORMAT_DROP_MARKUP leaves it out.
 * - **Byte order mark, NULs.** A leading UTF-8 byte order mark is written
 *   as without this flag (not under #AXL_XML_REFORMAT_ASCII_OUT). A run of
 *   NULs at the end of the input is ignored, as without this flag; one
 *   inside it is a text byte.
 * - **Streaming.** The pass streams to @p out in the same ~4 KiB pieces,
 *   a long construct included (an unterminated one can be the rest of the
 *   input). Deciding a leaf is a byte scan ahead, not a copy.
 * - **Failures.** An invalid argument is still #AXL_INVALID with
 *   @p err_msg NULL, and an allocation failure in the validating pass
 *   #AXL_NO_RESOURCES with nothing written and @p err_msg NULL. A failure
 *   DURING the layout pass is #AXL_NO_RESOURCES or #AXL_IO_ERROR, output
 *   truncated as during the normal pass -- with the error out-params still
 *   naming the document's error. Read the status first.
 *
 * With the other reformat flags:
 *
 * - #AXL_XML_REFORMAT_ASCII_OUT: the recovered output is still pure ASCII.
 *   Every non-ASCII byte and every control character other than TAB, LF
 *   and CR is escaped everywhere -- element and attribute names, attribute
 *   values, text, comments, PIs, the XML declaration, the DOCTYPE --
 *   with the references this flag writes in text (`&#xHHHH;` for a
 *   character, the Latin-1 reference for a stray byte, a Control Picture
 *   for a C0 control). Most of those places carry no reference in XML, but
 *   the output is already not well-formed, so ASCII and losing nothing
 *   matter more; this flag's markup refusals do not apply in the layout
 *   pass. A terminated CDATA section is closed and reopened around escaped
 *   runs, as this flag does (content longer than ~4 KiB is escaped a piece
 *   at a time, so a run crossing a piece boundary is written as two
 *   adjacent sections: the same character data); in an unterminated one
 *   the bytes after `<![CDATA[` are escaped as in text. The bytes are judged as ONE output
 *   stream, as #AXL_XML_REFORMAT_LATIN1_OUT judges them: a character that
 *   two adjacent text runs split (#AXL_XML_REFORMAT_DROP_MARKUP) is one
 *   reference. On input the call accepts without #AXL_XML_REFORMAT_RECOVER,
 *   this flag behaves as without it, refusals included -- and a refusal is
 *   an error, so a document it refuses is laid out by the layout pass,
 *   returning #AXL_OK with the refusal in @p err_msg.
 * - #AXL_XML_UTF8_STRICT: an ill-formed sequence is an error like any
 *   other, so it triggers the layout pass, which copies the byte as it came
 *   -- or, with #AXL_XML_REFORMAT_ASCII_OUT, as its Latin-1 reference.
 * - #AXL_XML_REFORMAT_LATIN1_OUT: maps the recovered output stream as it
 *   maps the normal one (#AXL_XML_REFORMAT_ASCII_OUT governs it, as there).
 * - #AXL_XML_REFORMAT_DROP_MARKUP: the layout pass leaves out every
 *   TERMINATED comment, PI (the XML declaration included), DOCTYPE and
 *   declaration. An unterminated one is written: leaving it out would drop
 *   the rest of the document. CDATA and the byte order mark stay. Two text
 *   runs it brings together are written adjacent and never escaped at the
 *   join, even where they spell `]]>`.
 * - #AXL_XML_REFORMAT_KEEP_BLANKS: the source's whitespace is the only
 *   layout. The layout pass adds no line break or indentation, even
 *   outside what would be the root (unlike the normal path), keeps
 *   whitespace-only text and copies every construct as authored, tags
 *   included -- so the recovered output is the input itself, less the
 *   trailing NULs and what #AXL_XML_REFORMAT_DROP_MARKUP,
 *   #AXL_XML_REFORMAT_ASCII_OUT or #AXL_XML_REFORMAT_LATIN1_OUT change.
 *
 * Empty, all-NUL or whitespace-only input is malformed (`no root element`)
 * and recovers to empty output (whitespace-only input to itself under
 * #AXL_XML_REFORMAT_KEEP_BLANKS).
 *
 * axl_xml_reformat() only: the writer and the reader refuse it. Bit 30,
 * which JSON does not define. */
#define AXL_XML_REFORMAT_RECOVER  ((AxlXmlFlags)1 << 30)

/** Every bit axl_xml_reformat() accepts: the writer's, the reformat-only
 *  bits, and #AXL_XML_UTF8_STRICT. */
#define AXL_XML_REFORMAT_KNOWN_MASK                                  \
    (AXL_XML_KNOWN_MASK | AXL_XML_REFORMAT_LATIN1_OUT |              \
     AXL_XML_REFORMAT_KEEP_BLANKS | AXL_XML_REFORMAT_DROP_MARKUP |   \
     AXL_XML_REFORMAT_ASCII_OUT | AXL_XML_REFORMAT_RECOVER |         \
     AXL_XML_UTF8_STRICT)

/**
 * @brief Single-evaluation form of #AXL_XML_INDENT, for a runtime width.
 *
 * Same clamping, but evaluates @a n once. Not a constant expression; prefer
 * the macro when you need one. Mirrors axl_json_indent().
 *
 * @return the flags word for an @a n-space indent.
 */
static inline AxlXmlFlags
axl_xml_indent(
    uint32_t  n    ///< spaces per level; clamped to #AXL_XML_INDENT_MAX
)
{
    if (n > AXL_XML_INDENT_MAX) {
        n = AXL_XML_INDENT_MAX;
    }
    return AXL_XML_HAS_INDENT | ((AxlXmlFlags)n << 32);
}
/** @} */

/// Maximum open-tag nesting the writer's balance stack tracks.
/// Exceeding this sets the sticky error flag.
#define AXL_XML_WRITER_MAX_DEPTH 64

/**
 * AxlXmlWriter:
 *
 * Streaming XML writer that builds into a caller-owned AxlString.
 * Element start / attribute / text / end are independent calls;
 * the state machine tracks open-tag depth so closes can't outrun
 * starts. Auto-escapes `&` `<` `>` and CR in text, and `&` `<` `"`,
 * TAB, LF and CR in attribute values. Fields are private — use accessors.
 *
 * Errors are sticky: once any call detects a structural misuse
 * (close-without-start, stack overflow, attribute-after-content,
 * prologue / doctype after first element) or the backing
 * AxlString fails to grow, every subsequent call is a no-op.
 * Check via axl_xml_writer_error at finish.
 *
 * @par Streaming
 * The writer only ever APPENDS to its AxlString; it never reads the
 * string's contents back, and it keeps every piece of state it needs
 * (open-tag names, depth, the pending start tag) in this struct. So the
 * caller may hand the string's bytes on and axl_string_clear() it
 * between ANY two writer calls — even with a start tag still open — and
 * the concatenation of what it drained is exactly the document an
 * undrained writer would have built. That is how to stream a large
 * document without holding it: axl_xml_reformat() drains every few KiB.
 */
typedef struct {
    AxlString  *out;                                 ///< backing store (caller-owned)
    AxlXmlFlags flags;                               ///< AxlXmlFlags in effect
    uint32_t    depth;                               ///< current open-tag depth (0..MAX)
    bool        in_start_tag;                        ///< inside `<foo`, attrs/text/close pending
    bool        prologue_emitted;                    ///< prologue may only be emitted once
    bool        doctype_emitted;                     ///< doctype may only be emitted once
    bool        any_element_emitted;                 ///< root element has been started
    bool        any_markup_emitted;                  ///< axl_xml_writer_markup_raw has written something
    bool        error;                               ///< sticky error flag
    bool        after_text;                          ///< the last thing emitted was body text
    uint64_t    had_text_bits;                       ///< bit i: depth-i element has body text
    uint64_t    had_child_bits;                      ///< bit i: depth-i element has a child element
    uint64_t    inline_bits;                         ///< bit i: depth-i element is inline (no layout inside)
    /// Tag-name stack: stack[i] is the qname of the element opened
    /// at depth i. strdup'd at start, freed at end. Used in pretty
    /// mode (where we need the name on the closing tag emit path)
    /// and the close-without-start guard.
    char       *stack[AXL_XML_WRITER_MAX_DEPTH];
} AxlXmlWriter;

/**
 * @brief Initialize a writer.
 *
 * The writer appends to @p out — it does not clear it. To reuse a
 * string between writes, the caller calls axl_string_clear
 * before init. The caller may also drain and clear @p out between
 * any two writer calls (see the Streaming note on #AxlXmlWriter).
 *
 * @p flags outside #AXL_XML_KNOWN_MASK set the sticky error immediately, so a
 * flag from another module's vocabulary is refused rather than ignored. See
 * #AxlXmlFlags for why that matters and what it does not cover.
 */
void
axl_xml_writer_init(
    AxlXmlWriter *w,      ///< writer to initialize
    AxlString    *out,    ///< destination string (caller-owned)
    AxlXmlFlags   flags   ///< #AXL_XML_DEFAULT or #AXL_XML_INDENT(n)
);

/**
 * @brief Finalize the writer.
 *
 * Validates that all opened elements were closed; sets the sticky
 * error flag if not. Frees any heap state the writer still owns
 * (tag stack entries). NULL-safe.
 *
 * @return the length of @p out after this writer's calls. (Equal
 *     to the bytes written iff the AxlString was empty at
 *     axl_xml_writer_init and never drained; otherwise it includes
 *     any pre-existing content, or counts only what was appended
 *     since the last drain.)
 */
size_t
axl_xml_writer_finish(
    AxlXmlWriter *w  ///< writer (NULL-safe)
);

/**
 * @brief Query the sticky error flag.
 *
 * Set on AxlString OOM, structural misuse (close-without-start,
 * close-of-wrong-tag, stack overflow), or write-after-finish.
 * Once set, all subsequent writer calls become no-ops.
 *
 * @return true if any error occurred since init.
 */
bool
axl_xml_writer_error(
    const AxlXmlWriter *w  ///< writer
);

/**
 * @brief Emit the XML prologue: `<?xml version="1.0" encoding="UTF-8"?>`.
 *
 * Must be the first emit call after init (writer is otherwise
 * unconstrained — prologue is optional). Calling it after any
 * element-emitting call sets the sticky error flag. In indent mode it
 * ends its own line.
 */
void
axl_xml_writer_prologue(
    AxlXmlWriter *w  ///< writer
);

/**
 * @brief Emit a DOCTYPE declaration: `<!DOCTYPE root SYSTEM "dtd_uri">`.
 *
 * @p dtd_uri may be NULL to emit a bare `<!DOCTYPE root>`. Must
 * appear before the first element start; later calls set the
 * sticky error flag. Neither @p root nor @p dtd_uri is escaped —
 * caller is responsible for providing values legal in those
 * positions (no `<` `>` `"` `&`). In indent mode it ends its own line.
 */
void
axl_xml_writer_doctype(
    AxlXmlWriter *w,           ///< writer
    const char   *root,        ///< root element name
    const char   *dtd_uri      ///< DTD system URI (NULL → bare DOCTYPE)
);

/**
 * @brief Open an element: `<qname`.
 *
 * The element stays "open" — `axl_xml_writer_attribute` calls add
 * attributes, then the start tag is auto-closed (`<qname ...>`)
 * on the first child / text / end. Nesting limit:
 * @c AXL_XML_WRITER_MAX_DEPTH.
 *
 * @p qname is treated as opaque (writer does not split namespace
 * prefix from local name) and is NOT escaped — caller is
 * responsible for the name being legal in tag position. Caller
 * also manages namespace declarations via
 * axl_xml_writer_attribute (e.g. attr `xmlns:D` = `"DAV:"`).
 */
void
axl_xml_writer_start_element(
    AxlXmlWriter *w,     ///< writer
    const char   *qname  ///< element qname (NUL-terminated)
);

/**
 * @brief Length-counted variant of axl_xml_writer_start_element.
 *
 * @p qname need not be NUL-terminated, so the `name` slice of a reader
 * token can be passed as it is. Same rules otherwise; a zero @p n sets
 * the sticky error.
 */
void
axl_xml_writer_start_elementn(
    AxlXmlWriter *w,      ///< writer
    const char   *qname,  ///< element qname bytes
    size_t        n       ///< byte count of @p qname
);

/**
 * @brief Mark the element just opened as INLINE: no layout inside it.
 *
 * Call after axl_xml_writer_start_element (in the start-tag window).
 * In indent mode the writer then inserts no line break or indent
 * anywhere inside this element or its descendants, so its text value
 * is exactly the text the caller writes. Use it for MIXED content — an
 * element whose text and child elements interleave (`<p>hi <b>x</b></p>`),
 * where a break before a child would become part of the text. A no-op in
 * compact mode. Outside the start-tag window it sets the sticky error.
 */
void
axl_xml_writer_set_inline(
    AxlXmlWriter *w  ///< writer
);

/**
 * @brief Add an attribute to the currently-open start tag.
 *
 * Only valid between axl_xml_writer_start_element and the
 * next text/child/end call. Calling outside that window — or with
 * an empty @p name — sets the sticky error flag. @p value is
 * auto-escaped for `&` `<` `"`, and TAB, LF and CR are written as
 * `&#x9;` `&#xA;` `&#xD;` so a conforming parser's attribute-value
 * normalization cannot turn them into spaces. @p name is NOT escaped; caller
 * provides a legal attribute name.
 */
void
axl_xml_writer_attribute(
    AxlXmlWriter *w,      ///< writer
    const char   *name,   ///< attribute name
    const char   *value   ///< attribute value (escaped)
);

/**
 * @brief Emit body text content for the current element.
 *
 * Auto-escapes `&` `<` `>`, and writes CR as `&#xD;` so a conforming
 * parser's line-end normalization cannot drop it. Multiple text calls between a start
 * and end concatenate. NUL-terminated input variant. An empty
 * @p text is a silent no-op (the element may still self-close as
 * `<foo/>` at axl_xml_writer_end_element); to force
 * `<foo></foo>`, omit the empty text call entirely — the
 * difference is purely stylistic since `<foo/>` and `<foo></foo>`
 * are XML-equivalent.
 */
void
axl_xml_writer_text(
    AxlXmlWriter *w,     ///< writer
    const char   *text   ///< NUL-terminated text
);

/// Length-counted variant of axl_xml_writer_text. Allows
/// emitting non-NUL-terminated slices of a larger buffer.
void
axl_xml_writer_textn(
    AxlXmlWriter *w,     ///< writer
    const char   *text,  ///< text bytes
    size_t        n      ///< byte count
);

/**
 * @brief Emit body text that is ALREADY escaped, verbatim.
 *
 * The byte-exact counterpart of axl_xml_writer_textn(): @p raw is
 * appended unchanged, so an authored `&amp;`, a numeric reference such
 * as `&#xD;`, an embedded CRLF or a whole CDATA section
 * survives exactly as it was written, and nothing is escaped twice.
 * Pass the `raw` slice of a reader TEXT token. Positioned like
 * axl_xml_writer_textn(): it commits an open start tag, counts as the
 * element's text content (so the element does not self-close), and
 * sets the sticky error outside any element. A zero @p n is a no-op.
 *
 * The writer does NOT check @p raw: the caller guarantees it is legal
 * character data (no bare `<` or `&` outside a CDATA section). Handing
 * it unescaped user data produces malformed XML — use
 * axl_xml_writer_textn() for that.
 */
void
axl_xml_writer_text_raw(
    AxlXmlWriter *w,     ///< writer
    const char   *raw,   ///< escaped text bytes
    size_t        n      ///< byte count
);

/**
 * @brief Add an attribute whose value is ALREADY escaped, verbatim.
 *
 * Same window as axl_xml_writer_attribute(), but both @p name and
 * @p raw are length-counted slices (NUL not required) and @p raw is
 * appended without escaping — pass an #AxlXmlAttr's `name` and `raw`
 * as they are to copy an attribute byte-exact, entities and all.
 *
 * The writer chooses the quote character: a double quote, unless
 * @p raw contains one; then a single quote. A raw value read from
 * source can never contain both (one of them delimited it), so a
 * reader's slice always fits; a value that does contain both, or an
 * empty @p name, sets the sticky error rather than emitting a broken
 * attribute. Beyond that the caller guarantees @p raw is legal (no
 * bare less-than or ampersand).
 */
void
axl_xml_writer_attribute_raw(
    AxlXmlWriter *w,         ///< writer
    const char   *name,      ///< attribute name bytes (not escaped)
    size_t        name_len,  ///< byte count of @p name
    const char   *raw,       ///< escaped value bytes, without quotes
    size_t        raw_len    ///< byte count of @p raw
);

/**
 * @brief Emit a complete markup construct verbatim: an XML
 *     declaration, processing instruction, comment or DOCTYPE.
 *
 * Pass the `raw` slice of a #AXL_XML_TOKEN_DECLARATION, #AXL_XML_TOKEN_PI,
 * #AXL_XML_TOKEN_COMMENT or #AXL_XML_TOKEN_DOCTYPE token. Inside an
 * element it is placed like a child element: it commits an open start
 * tag and, in indent mode, goes on its own line at the child's indent
 * (moving the parent's close tag to its own line) — unless the last
 * thing written was text, or an open element has text or is inline,
 * where a break would change the text. An element with no child
 * ELEMENTS has no layout to add: a caller laying out a document marks
 * it inline first (axl_xml_reformat does), so `<a><!--c-->v</a>` stays
 * one line. Outside the root, in indent mode, it ends its own
 * line, so a declaration sits on the first line and the root starts at
 * column 0 on the next (axl_xml_writer_prologue and
 * axl_xml_writer_doctype do the same).
 *
 * A declaration (`<?xml` then whitespace or `?>`) and a DOCTYPE get the
 * same checks as axl_xml_writer_prologue and axl_xml_writer_doctype: a
 * declaration only as the very first output, a DOCTYPE only once and
 * before the root, otherwise the sticky error. A zero @p n is a no-op.
 * Not checked beyond that: the caller guarantees @p raw is one whole,
 * well-formed construct.
 */
void
axl_xml_writer_markup_raw(
    AxlXmlWriter *w,     ///< writer
    const char   *raw,   ///< construct bytes, `<` through `>`
    size_t        n      ///< byte count
);

/**
 * @brief Close the most recently opened element.
 *
 * Emits `</qname>` (or `/>` if the element has no body content).
 * Order is enforced: closing an element when the stack top doesn't
 * match implies a caller-side balance bug — the writer can't
 * detect "wrong tag" because the closer doesn't name it, but
 * close-without-start does set the sticky error flag.
 *
 * In indent mode the close tag goes on its own line iff the element
 * nested a child, and no break is ever written once text has been
 * written in the element or any open ancestor, nor inside an inline one
 * (axl_xml_writer_set_inline). Whitespace inserted next to text would
 * become part of that text, so after the first text a mixed-content
 * element is written exactly as given (`<p>hi <b><i>x</i></b>!</p>`
 * stays one line). A break the writer emitted BEFORE the first text
 * cannot be taken back: a caller that knows an element is mixed marks it
 * inline up front, which is what axl_xml_reformat does.
 */
void
axl_xml_writer_end_element(
    AxlXmlWriter *w  ///< writer
);

// ---------------------------------------------------------------------------
// AxlXmlReader
// ---------------------------------------------------------------------------

/// Forward decl — opaque type.
typedef struct AxlXmlReader AxlXmlReader;

/**
 * AxlXmlTokenType:
 *
 * Discriminator for AxlXmlToken. END_DOCUMENT is delivered
 * once after the last element closes; subsequent
 * axl_xml_reader_next calls return false. The four markup types
 * are delivered only by a reader created with
 * #AXL_XML_REPORT_MARKUP; a default reader never returns them.
 */
typedef enum {
    AXL_XML_TOKEN_START_ELEMENT,   ///< `<qname ...>` (or self-closing `<qname/>`)
    AXL_XML_TOKEN_END_ELEMENT,     ///< `</qname>` (or self-closing pair)
    AXL_XML_TOKEN_TEXT,            ///< body text or CDATA section content
    AXL_XML_TOKEN_END_DOCUMENT,    ///< no more tokens
    AXL_XML_TOKEN_DECLARATION,     ///< `<?xml ...?>`; `text` = what follows `xml`
    AXL_XML_TOKEN_PI,              ///< `<?target data?>`; `name` = target, `text` = data
    AXL_XML_TOKEN_COMMENT,         ///< `<!--text-->`
    AXL_XML_TOKEN_DOCTYPE,         ///< `<!DOCTYPE text>` (never interpreted)
} AxlXmlTokenType;

/**
 * AxlXmlToken:
 *
 * One pulled token. Two lifetimes, by field:
 *
 * - READER storage, valid only until the next axl_xml_reader_next:
 *   a TEXT token's decoded @c text, and @c ns_uri. Copy out anything
 *   you need to keep.
 * - The caller's INPUT BUFFER, valid as long as that buffer is: @c name
 *   (element qname, PI target), @c raw, and a markup token's @c text.
 *
 * For a markup token (#AXL_XML_REPORT_MARKUP), @c text is the
 * construct's body: the comment's content; for a PI or the declaration,
 * the data after the target (`xml` for the declaration) and its
 * whitespace, up to the closing question mark; or everything between
 * `<!DOCTYPE` and the final `>`. Only a PI sets @c name (its target).
 */
typedef struct {
    AxlXmlTokenType  type;
    const char      *name;       ///< element qname (START / END), PI target (PI); NULL otherwise. Never NUL-terminated
    size_t           name_len;
    /// Resolved namespace URI for this element (START / END only).
    /// NULL when no xmlns binding is in scope. The reader maintains
    /// an internal xmlns binding stack: a prefixed qname (e.g.
    /// `D:foo`) resolves against the nearest enclosing `xmlns:D=`
    /// declaration; an unprefixed name resolves against the nearest
    /// enclosing `xmlns=` (default-namespace) declaration. Use
    /// axl_xml_token_local_name to extract the post-colon part.
    ///
    /// Known limitations (lenient v1; tighten when a consumer asks):
    ///   - The reserved `xml:` prefix is NOT implicitly bound to
    ///     `http://www.w3.org/XML/1998/namespace`. Elements like
    ///     `<xml:lang>` without an explicit `xmlns:xml=` declaration
    ///     resolve to NULL ns_uri.
    ///   - `xmlns=""` (the empty-string undeclare-default-ns form
    ///     per Namespaces 1.0 errata) is honored: subsequent
    ///     unprefixed children resolve to NULL ns_uri, not "".
    const char      *ns_uri;
    size_t           ns_uri_len;
    /// TEXT: the DECODED text, NUL-terminated, in reader storage
    /// (valid until the next axl_xml_reader_next). Markup tokens: the
    /// construct's body, UNDECODED, as a slice of the input buffer (not
    /// NUL-terminated; valid as long as the buffer). NULL otherwise.
    const char      *text;
    size_t           text_len;
    bool             is_cdata;   ///< TEXT only: true iff token came from `<![CDATA[ ... ]]>`
    /// The token's exact SOURCE bytes, undecoded: a start tag from
    /// `<` to `>` (the whole `<a/>` for a self-closing one), an end tag,
    /// a text run with its entities and line ends as authored (a CDATA
    /// token: the whole `<![CDATA[...]]>`), or a whole markup construct.
    /// Points into the input buffer, NOT reader storage, so it stays
    /// valid as long as the buffer does. NULL with @c raw_len 0 for
    /// END_DOCUMENT and for the END_ELEMENT synthesized after a
    /// self-closing tag (that tag's bytes are all in its START).
    const char      *raw;
    size_t           raw_len;
} AxlXmlToken;

/**
 * AxlXmlAttr:
 *
 * One attribute of the current START_ELEMENT, filled by
 * axl_xml_reader_attr_at. Lifetimes differ by field, and that is
 * the point of reading them: @c name and @c raw point into the
 * caller's input buffer (valid as long as it is); @c value points
 * into reader storage and is valid only until the next
 * axl_xml_reader_next.
 */
typedef struct {
    const char *name;       ///< attribute qname (NOT NUL-terminated)
    size_t      name_len;
    const char *value;      ///< DECODED value (entities resolved), NUL-terminated
    size_t      value_len;  ///< bytes before the terminator
    const char *raw;        ///< UNDECODED source bytes between the quotes (NOT NUL-terminated)
    size_t      raw_len;
} AxlXmlAttr;

/**
 * @brief Create a reader over @p buf.
 *
 * The reader references @p buf — caller must keep the buffer alive
 * until axl_xml_reader_free. NUL terminator not required.
 * Returns NULL on OOM.
 */
AxlXmlReader *
axl_xml_reader_new(
    const char *buf,   ///< XML bytes
    size_t      len    ///< byte count
);

/**
 * @brief Create a reader over @p buf with reader flags.
 *
 * axl_xml_reader_new() is this with flags 0. @p flags is any OR of
 * #AXL_XML_SKIP_BLANKS and #AXL_XML_REPORT_MARKUP. A bit outside
 * #AXL_XML_READER_KNOWN_MASK — a writer indent, a JSON flag — is
 * REFUSED: the reader is still returned, but in the error state, so the
 * first axl_xml_reader_next returns false and axl_xml_reader_error
 * reports `unknown reader flag` at line 1, column 1. Returning NULL
 * instead would make a bad flag indistinguishable from out of memory.
 *
 * @return the reader, or NULL on OOM or a NULL @p buf with nonzero
 *     @p len.
 */
AxlXmlReader *
axl_xml_reader_new_full(
    const char  *buf,    ///< XML bytes (kept by reference)
    size_t       len,    ///< byte count
    AxlXmlFlags  flags   ///< reader flags
);

/**
 * @brief Pull the next token.
 *
 * On success, fills @p out with the next token's data and returns
 * true. On parse error or after END_DOCUMENT was delivered,
 * returns false; call axl_xml_reader_error to distinguish.
 *
 * The reader yields START_ELEMENT, END_ELEMENT, TEXT, and a single
 * END_DOCUMENT after the last close. XML declaration (`<?xml ?>`),
 * processing instructions, comments, and DOCTYPE declarations are
 * skipped silently unless the reader was created with
 * #AXL_XML_REPORT_MARKUP. CDATA section content arrives as a TEXT
 * token with `is_cdata` set.
 *
 * Text is delivered as authored apart from entity decoding: line ends
 * are NOT normalized (a CRLF arrives as CR LF), and whitespace-only runs
 * between elements arrive as TEXT tokens unless #AXL_XML_SKIP_BLANKS is
 * set. One run of character data is one token, however long. `]]>` in
 * character data outside a CDATA section is a parse error (`']]>' not
 * allowed in text`, XML 1.0 section 2.4), located at the `]` that begins
 * it; an attribute value may hold it.
 *
 * An XML declaration anywhere but the start of the document (after an
 * optional byte order mark and whitespace) is a parse error, in every
 * mode; a PI whose target merely begins with `xml` (`xml-stylesheet`)
 * is an ordinary PI.
 */
bool
axl_xml_reader_next(
    AxlXmlReader *r,    ///< reader
    AxlXmlToken  *out   ///< [out] filled on success
);

/**
 * @brief Look up an attribute on the current START_ELEMENT.
 *
 * Valid between a successful axl_xml_reader_next that
 * returned a START_ELEMENT and the next
 * axl_xml_reader_next call. Returns NULL if the attribute
 * isn't present, the reader is not positioned at a START_ELEMENT,
 * or @p name is NULL. The returned pointer references reader-owned
 * storage and is valid until the next axl_xml_reader_next.
 */
const char *
axl_xml_reader_attr(
    AxlXmlReader *r,     ///< reader
    const char   *name   ///< attribute name (NUL-terminated)
);

/**
 * @brief Number of attributes on the current START_ELEMENT.
 *
 * Valid in the same window as axl_xml_reader_attr. Namespace
 * declarations (`xmlns`, `xmlns:p`) are ordinary attributes here and
 * are counted.
 *
 * @return the attribute count, or 0 when the reader is not positioned
 *     at a START_ELEMENT (or @p r is NULL).
 */
size_t
axl_xml_reader_attr_count(
    const AxlXmlReader *r  ///< reader
);

/**
 * @brief Fetch one attribute of the current START_ELEMENT, by its
 *     position in SOURCE order.
 *
 * Index 0 is the first attribute written in the start tag. Valid in
 * the same window as axl_xml_reader_attr; see #AxlXmlAttr for how long
 * each returned slice lives. To re-emit an attribute byte-exact, pass
 * @c name and @c raw to axl_xml_writer_attribute_raw(); to re-emit its
 * meaning, pass @c value to axl_xml_writer_attribute(), which re-escapes
 * it.
 *
 * @return true and fills @p out; false (with @p out zeroed, when
 *     non-NULL) if @p index is out of range, the reader is not at a
 *     START_ELEMENT, or @p r is NULL.
 */
bool
axl_xml_reader_attr_at(
    const AxlXmlReader *r,      ///< reader
    size_t              index,  ///< 0 .. axl_xml_reader_attr_count() - 1
    AxlXmlAttr         *out     ///< [out] the attribute
);

/**
 * @brief Retrieve error details after a false return from
 *     axl_xml_reader_next.
 *
 * Each out-param is optional (NULL skips). After clean EOF
 * (@c AXL_XML_TOKEN_END_DOCUMENT was the last delivered token),
 * returns false with no error message. After a parse error,
 * returns true and fills line / column / message.
 *
 * @return true iff a parse error has occurred.
 */
bool
axl_xml_reader_error(
    const AxlXmlReader *r,       ///< reader
    uint32_t           *line,    ///< [out, optional] 1-based line of the error
    uint32_t           *col,     ///< [out, optional] 1-based column of the error
    const char        **msg      ///< [out, optional] static error message
);

/**
 * @brief Free the reader (NULL-safe).
 *
 * Releases heap state. Does NOT free the input buffer.
 */
void
axl_xml_reader_free(
    AxlXmlReader *r  ///< reader (NULL-safe)
);

// ---------------------------------------------------------------------------
// Token helpers
// ---------------------------------------------------------------------------

/**
 * @brief Return the local name (post-colon) of @p tok's qname.
 *
 * For a prefixed name like `D:response`, returns a pointer to
 * `response` and writes 8 into @p out_len. For an unprefixed name
 * like `response`, returns the full name. The returned pointer
 * aliases into @p tok's @c name slice and is valid for the same
 * lifetime (a slice of the input buffer).
 *
 * Defined only for START_ELEMENT and END_ELEMENT tokens. On any other
 * token (or NULL inputs) returns NULL with @c *out_len = 0.
 */
const char *
axl_xml_token_local_name(
    const AxlXmlToken *tok,      ///< token
    size_t            *out_len   ///< [out] local-name byte length (NULL OK)
);

/**
 * @brief Compare @p tok's local name to a NUL-terminated literal.
 *
 * Convenience predicate folding the local-name extract + memcmp.
 * Returns false for any token but START / END, NULL inputs, or
 * length / byte mismatches.
 */
bool
axl_xml_token_local_name_eq(
    const AxlXmlToken *tok,
    const char        *want
);

// ---------------------------------------------------------------------------
// Reformat
// ---------------------------------------------------------------------------

/**
 * @brief Re-emit an XML document, indented or compact, streaming to
 *     @p out.
 *
 * Parses @p in with an #AXL_XML_SKIP_BLANKS | #AXL_XML_REPORT_MARKUP
 * reader and writes every token back through an AxlXmlWriter with
 * @p flags — `AXL_XML_INDENT(2)` for one element per line at a two-space
 * step, #AXL_XML_DEFAULT to strip the layout entirely. What changes and
 * what does not (by default; #AXL_XML_REFORMAT_KEEP_BLANKS,
 * #AXL_XML_REFORMAT_DROP_MARKUP and #AXL_XML_UTF8_STRICT each change the
 * bullet they name):
 *
 * - Whitespace-only text in element-only content is DROPPED; the
 *   writer's indentation replaces it (#AXL_XML_REFORMAT_KEEP_BLANKS
 *   keeps it, and every element is then written inline as authored).
 *   Whitespace that is data — an element's whole content, or a run
 *   inside mixed content — is kept (see #AXL_XML_SKIP_BLANKS).
 * - Every other text run is copied BYTE-EXACT from the source: entities
 *   as authored, CRLFs and the spaces after them, CDATA sections. A
 *   text-only element stays on one line: `<Name>value</Name>`.
 * - An element with no content is written `<Value/>`, whether the source
 *   said `<Value/>` or `<Value></Value>`.
 * - Attributes keep their SOURCE ORDER and their raw values (quotes are
 *   normalized to double quotes where the value allows; see
 *   axl_xml_writer_attribute_raw()). Whitespace inside tags is
 *   normalized to one space before each attribute.
 * - Layout is added only inside ELEMENT-ONLY content (child elements and
 *   nothing else but whitespace, comments and PIs). Any other element —
 *   mixed content, or text, comments or PIs with no child element — is
 *   written inline, so its text is unchanged too. Deciding that takes a
 *   lookahead over each element's content (a byte scan, cached per
 *   element): O(size x depth) over the document, linear in practice.
 * - The XML declaration, PIs, comments and the DOCTYPE are kept, each on
 *   its own line in indent mode; so is a leading byte order mark
 *   (#AXL_XML_REFORMAT_DROP_MARKUP leaves out all but the mark;
 *   #AXL_XML_REFORMAT_ASCII_OUT leaves out the mark).
 * - A run of NUL bytes at the END of @p in is ignored: a buffer dumped
 *   from memory is often NUL-terminated or padded.
 * - The bytes are not checked as UTF-8 (the reader is byte-transparent), so
 *   a stray 0x80-0xFF byte is written as it came -- which a UTF-8 console
 *   such as axl_stdout then skips or misdecodes. #AXL_XML_UTF8_STRICT
 *   makes an ill-formed sequence #AXL_INVALID instead, with nothing
 *   written.
 *   #AXL_XML_REFORMAT_LATIN1_OUT writes such a byte as its Latin-1
 *   character instead, for display; #AXL_XML_REFORMAT_ASCII_OUT writes it,
 *   and every other non-ASCII character, as a character reference, for a
 *   file that must be pure ASCII.
 *
 * So (without #AXL_XML_REFORMAT_LATIN1_OUT) parse(in) and parse(output)
 * yield the same element, attribute and text sequence, modulo the dropped
 * whitespace-only runs (and, with #AXL_XML_REFORMAT_ASCII_OUT, the CDATA
 * sections it splits and the control characters it maps). An entity a
 * DOCTYPE declares (`&foo;`) is a parse error, as it is for the reader:
 * the DOCTYPE is passed through, never interpreted.
 *
 * STREAMING: output goes to @p out in chunks of about 4 KiB as it is
 * produced, so the output side never holds more than a chunk plus one
 * token; the reader's scratch grows to the largest single token. The
 * stream's buffering mode is left as the caller set it.
 *
 * MALFORMED INPUT WRITES NOTHING: the document is parsed once to validate
 * it before any output, so a caller can fall back to another printer on
 * #AXL_INVALID without the two outputs mixing. That costs one extra parse
 * (no output, no layout) and keeps the streaming. With
 * #AXL_XML_REFORMAT_RECOVER a malformed document is laid out tag by tag
 * instead, and the call returns #AXL_OK with the first error in the error
 * out-params (see that flag). A failure DURING output
 * is different: after #AXL_IO_ERROR how much reached @p out is unknown,
 * and after #AXL_NO_RESOURCES the output is truncated. A caller that needs
 * all-or-nothing for those too writes to a buffer stream (axl_bufopen())
 * and copies on success.
 *
 * Each error out-param is optional, and all are set on every return:
 * @p err_msg is non-NULL EXACTLY when the validating pass found an error in
 * the document (a parse error, or an #AXL_XML_REFORMAT_ASCII_OUT refusal),
 * which is how to tell that #AXL_INVALID from a bad argument -- and, under
 * #AXL_XML_REFORMAT_RECOVER, a recovered #AXL_OK from a plain one. It is
 * NULL for a bad argument and for an allocation failure in the validating
 * pass. Without #AXL_XML_REFORMAT_RECOVER, #AXL_OK, #AXL_NO_RESOURCES and
 * #AXL_IO_ERROR always leave it NULL; with it, a failure during the layout
 * pass keeps the document's error, so read the status first.
 *
 * @return #AXL_OK (under #AXL_XML_REFORMAT_RECOVER also for a malformed
 *     or refused document, laid out, with its error in @p err_line,
 *     @p err_col and @p err_msg); #AXL_INVALID if @p in is malformed (with
 *     the 1-based @p err_line / @p err_col of the first error and its
 *     @p err_msg, as axl_xml_reader_error reports them; a second DOCTYPE
 *     is malformed too; under #AXL_XML_REFORMAT_RECOVER only UTF-16 input
 *     is) or if an argument is invalid
 *     (NULL @p out, NULL @p in with nonzero @p len, or a bit in @p flags
 *     outside #AXL_XML_REFORMAT_KNOWN_MASK; @p err_msg NULL);
 *     #AXL_NO_RESOURCES on allocation failure; #AXL_IO_ERROR if @p out
 *     refused bytes, including at the final axl_fflush() this call
 *     makes (it flushes; it does not change the buffering mode).
 */
AXL_WARN_UNUSED AxlStatus
axl_xml_reformat(
    const char   *in,        ///< XML bytes (NUL not required)
    size_t        len,       ///< byte count
    AxlXmlFlags   flags,     ///< #AXL_XML_DEFAULT or #AXL_XML_INDENT(n), | any bit of #AXL_XML_REFORMAT_KNOWN_MASK
    AxlStream    *out,       ///< destination stream
    uint32_t     *err_line,  ///< [out, optional] 1-based line of a parse error
    uint32_t     *err_col,   ///< [out, optional] 1-based byte column of a parse error (a leading BOM is not counted)
    const char  **err_msg    ///< [out, optional] static error message
);

#ifdef __cplusplus
}
#endif

#endif /* AXL_XML_H */
