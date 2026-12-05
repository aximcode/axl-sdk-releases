/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-xml-internal.h
    Reader facts axl_xml_reformat needs that the public API does not
    expose: whether a reader error is an allocation failure (so it maps to
    AXL_NO_RESOURCES, not AXL_INVALID), and whether the element just opened
    holds element-only content (anywhere else the writer is told to add no
    layout, because layout would become part of a text value) -- and the
    one UTF-8 well-formedness classifier both the reader's
    AXL_XML_UTF8_STRICT scan and reformat's Latin-1 view judge bytes by --
    and the writer's pretty line break, which reformat's recovered layout
    pass writes too.
    Kept internal until a consumer outside the module asks for them.
**/

#ifndef AXL_XML_INTERNAL_H
#define AXL_XML_INTERNAL_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <axl/axl-string.h>
#include <axl/axl-xml.h>

/**
 * @brief True when the reader's sticky error is an allocation failure.
 *
 * @return false when there is no error or it is a parse error.
 */
bool
axl_xml_reader_error_is_oom(
    const AxlXmlReader *r  ///< reader
);

/**
 * @brief True when the element whose START_ELEMENT was just returned
 *     has ELEMENT-ONLY content: at least one child element, and no
 *     non-whitespace text or CDATA directly inside it.
 *
 * Looks ahead over the element's content (a byte scan, cached per open
 * element). False for a self-closing element, off a START_ELEMENT, or for
 * NULL.
 *
 * @return true for element-only content.
 */
bool
axl_xml_reader_element_only(
    AxlXmlReader *r  ///< reader, positioned at a START_ELEMENT
);

/**
 * @brief Judge the UTF-8 sequence starting at @p s by Unicode Table 3-7.
 *
 * Classified at the first byte that decides it: the lead (80-BF lone,
 * C0/C1 overlong, F5-F7 above U+10FFFF, F8-FF invalid), then the second
 * byte of E0/ED/F0/F4 (outside A0-BF / 80-9F / 90-BF / 80-8F: overlong,
 * surrogate, overlong, above U+10FFFF), then a missing continuation
 * (truncated). A byte below 0x80, NUL included, is a 1-byte sequence.
 *
 * @return the sequence's length (1-4) when well-formed; 0 when not, with
 *     @p *why set to the `ill-formed UTF-8: ...` message, and @p *open
 *     true when the bytes are a valid prefix that @p n cut short (more
 *     input could still complete them).
 */
size_t
axl_xml_utf8_check(
    const char   *s,     ///< at least one byte
    size_t        n,     ///< bytes available at @p s, >= 1
    bool         *open,  ///< [out] a valid prefix ran out of input
    const char  **why    ///< [out] the message, when 0 is returned
);

/** True when @p in starts with a UTF-8 byte order mark. */
static inline bool
axl_xml_utf8_bom(
    const char  *in,   ///< input
    size_t       len   ///< bytes at @p in
)
{
    return len >= 3 && (unsigned char)in[0] == 0xEF &&
           (unsigned char)in[1] == 0xBB && (unsigned char)in[2] == 0xBF;
}

/** True when @p in starts with a UTF-16 byte order mark, either order:
 *  input the reader refuses by name. */
static inline bool
axl_xml_utf16_bom(
    const char  *in,   ///< input
    size_t       len   ///< bytes at @p in
)
{
    const unsigned char *u = (const unsigned char *)in;
    return len >= 2 && ((u[0] == 0xFF && u[1] == 0xFE) ||
                        (u[0] == 0xFE && u[1] == 0xFF));
}

/**
 * @brief Append a line break and @p levels x @p width spaces: the
 *     writer's pretty layout, shared with reformat's recovered pass.
 *
 * @return false on allocation failure (what was appended stays).
 */
bool
axl_xml_append_break(
    AxlString  *out,     ///< destination
    size_t      levels,  ///< indent levels
    uint32_t    width    ///< spaces per level
);

#endif /* AXL_XML_INTERNAL_H */
