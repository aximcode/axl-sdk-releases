/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-str.h
 *
 * String utilities. All char * functions operate on UTF-8 strings
 * (which are a superset of ASCII). Case-insensitive operations
 * (axl_strcasecmp, axl_strcasestr) fold ASCII letters only — they
 * do not handle full Unicode case mapping.
 *
 * UCS-2 (unsigned short *) functions are in the _w section at the
 * bottom of this file — these are for UEFI internal use. Consumer
 * code should use UTF-8 throughout.
 *
 * All allocated results are freed with axl_free().
 */

#ifndef AXL_STR_H
#define AXL_STR_H

#include <stddef.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <axl/axl-macros.h>

#ifdef __cplusplus
extern "C" {
#endif

// ---------------------------------------------------------------------------
// UTF-8 string/memory operations (freestanding — no <string.h> needed)
// ---------------------------------------------------------------------------

/**
 * @brief Get string length. NULL returns 0.
 */
size_t
axl_strlen(
    const char *s  ///< NUL-terminated string, or NULL
);

/**
 * @brief Compare two strings.
 *
 * @return <0, 0, or >0.
 */
int
axl_strcmp(
    const char *a,  ///< first string
    const char *b   ///< second string
);

/**
 * @brief Test if two strings are equal. NULL-safe.
 *
 * Shorthand for `axl_strcmp(a, b) == 0`.
 *
 * @return true if equal.
 */
static inline bool
axl_streql(
    const char *a,
    const char *b
    )
{
    if (a == b) { return true; }
    if (a == NULL || b == NULL) { return false; }
    return axl_strcmp(a, b) == 0;
}

/**
 * @brief Compare at most @n bytes of two strings.
 *
 * @return <0, 0, or >0.
 */
int
axl_strncmp(
    const char *a,  ///< first string
    const char *b,  ///< second string
    size_t      n   ///< max bytes to compare
);

/**
 * @brief Case-insensitive string comparison (ASCII case folding only).
 *
 * @return <0, 0, or >0.
 */
int
axl_strcasecmp(
    const char *a,  ///< first string
    const char *b   ///< second string
);

/**
 * @brief Bounded string length. Like POSIX strnlen().
 *
 * Returns the number of bytes in @a s before the first NUL, capped
 * at @a maxlen. NULL-safe (returns 0). Useful for length-bounded
 * scans of fixed-width buffers where running off the end would be a
 * read past the buffer.
 */
size_t
axl_strnlen(
    const char *s,        ///< NUL-terminated string, or NULL
    size_t      maxlen    ///< maximum bytes to scan
);

// ---------------------------------------------------------------------------
// ASCII character classification (locale-free, inline)
//
// These mirror the C `<ctype.h>` predicates but apply only to
// 7-bit ASCII — UTF-8 high bytes always test false, never undefined
// behavior. Suitable for tokenizers, hex/JSON parsers, header-name
// case-folding, etc. Take `int` to match the libc shape (so EOF /
// negative values pass safely).
// ---------------------------------------------------------------------------

/** True for ASCII '0'..'9'. */
static inline bool
axl_isdigit(int c)
{
    return (unsigned)c - '0' < 10u;
}

/** True for ASCII '0'..'9', 'a'..'f', 'A'..'F'. */
static inline bool
axl_isxdigit(int c)
{
    return ((unsigned)c - '0' < 10u)
        || ((unsigned)(c | 0x20) - 'a' < 6u);
}

/** True for ASCII 'a'..'z' or 'A'..'Z'. */
static inline bool
axl_isalpha(int c)
{
    return (unsigned)(c | 0x20) - 'a' < 26u;
}

/** True for ASCII alphanumeric. */
static inline bool
axl_isalnum(int c)
{
    return axl_isalpha(c) || axl_isdigit(c);
}

/** True for ASCII whitespace: space, tab, LF, CR, VT, FF. */
static inline bool
axl_isspace(int c)
{
    return c == ' ' || c == '\t' || c == '\n' || c == '\r'
        || c == '\v' || c == '\f';
}

/** Lowercase one ASCII char; non-letters returned unchanged. */
static inline int
axl_tolower(int c)
{
    return ((unsigned)c - 'A' < 26u) ? c + ('a' - 'A') : c;
}

/** Uppercase one ASCII char; non-letters returned unchanged. */
static inline int
axl_toupper(int c)
{
    return ((unsigned)c - 'a' < 26u) ? c - ('a' - 'A') : c;
}

/**
 * @brief Decode one ASCII hex digit to its integer value.
 *
 * Accepts '0'..'9', 'a'..'f', 'A'..'F'. Returns -1 for any other
 * input — callers can use the return type as both a value and a
 * validity check.
 */
static inline int
axl_hex_nibble(int c)
{
    if ((unsigned)c - '0' < 10u) return c - '0';
    unsigned lo = (unsigned)(c | 0x20) - 'a';
    if (lo < 6u) return (int)lo + 10;
    return -1;
}

/**
 * @brief Parse a run of ASCII hex digits as an unsigned 64-bit integer.
 *
 * Reads up to @p max_chars hex digits from @p s into @p out, stopping
 * at the first non-hex byte. The buffer need not be NUL-terminated as
 * long as it has at least @p max_chars bytes available; this lets the
 * function operate on arbitrary-length slices of larger buffers.
 *
 * @p max_chars is treated as a strict upper bound. Pass 0 only if you
 * want an immediate failure (returns -1 — useful when callers pass a
 * runtime length that may legitimately be empty).
 *
 * Useful for parsing hex fields embedded in larger strings — chunk
 * sizes in HTTP `Transfer-Encoding: chunked`, the leading hex fields
 * of a PCI BDF address, JSON `\uXXXX` escapes, etc.
 *
 * @param s          Input buffer; reading starts at @p s[0].
 * @param max_chars  Strict upper bound on digits to consume.
 * @param out        Receives the parsed value on success.
 * @return Number of digits actually consumed (>= 1) on success, or -1
 *         if no hex digit was found at the start, or if the value
 *         would overflow a uint64_t.
 */
int
axl_hex_parse_u64(
    const char *s,
    size_t      max_chars,
    uint64_t   *out);

/**
 * @brief Copy @a n bytes from @a src to @a dst.
 *
 * Overlapping regions are copied correctly, in either direction -- the same
 * guarantee as axl_memmove(), which this shares an implementation with, so
 * code that shifts a buffer's tail with it stays correct. NULL-safe: returns
 * @a dst if either is NULL.
 *
 * @return @a dst.
 */
void *
axl_memcpy(
    void       *dst,  ///< destination
    const void *src,  ///< source
    size_t      n     ///< byte count
);

/**
 * @brief Fill @a n bytes of @a dst with byte @a c.
 *
 * @return @a dst.
 */
void *
axl_memset(
    void  *dst,  ///< destination
    int    c,    ///< fill byte
    size_t n     ///< byte count
);

/**
 * @brief Copy @a n bytes, handling overlapping regions. Like memmove().
 *
 * @return @a dst.
 */
void *
axl_memmove(
    void       *dst,  ///< destination
    const void *src,  ///< source
    size_t      n     ///< byte count
);

/**
 * @brief Compare @a n bytes of memory. Like memcmp().
 *
 * @return <0, 0, or >0.
 */
int
axl_memcmp(
    const void *a,  ///< first buffer
    const void *b,  ///< second buffer
    size_t      n   ///< byte count
);

/**
 * @brief Find the first byte equal to @a c in the first @a n bytes. Like memchr().
 *
 * @return pointer to the matching byte, or NULL if @a c is not present
 *     in @a s[0..n).
 */
void *
axl_memchr(
    const void *s,  ///< buffer to search
    int         c,  ///< byte value to find (taken as unsigned char)
    size_t      n   ///< byte count
);

/**
 * @brief Find the first occurrence of @p needle in @p haystack.
 *
 * Like the GNU `memmem` extension. Linear byte-by-byte scan;
 * fine for the sizes we typically search (firmware tables,
 * rom images, signature blocks) but not designed for
 * megabyte-scale inputs.
 *
 * @return pointer to the first match inside @p haystack, or NULL
 *     if @p needle is not present, any input is NULL, or
 *     @p needle_len is 0 / larger than @p haystack_len.
 */
void *
axl_memmem(
    const void *haystack,        ///< buffer to search
    size_t      haystack_len,    ///< buffer length in bytes
    const void *needle,          ///< pattern to find
    size_t      needle_len       ///< pattern length in bytes
);

/**
 * @brief Format into a fixed buffer. Like snprintf().
 *
 * Uses AXL's own printf engine (standard C format specifiers).
 * Always NUL-terminates if size > 0.
 *
 * `%f`/`%F` are no-libm fixed-point: round-half-up (not glibc's
 * half-to-even), accurate to ~15 significant digits, precision capped
 * at 18 fractional digits; NaN prints "nan", overflow "inf", and
 * `-0.0` prints without a sign. Fine for UI / diagnostics, not for
 * bit-exact round-trip serialization of doubles.
 *
 * @return number of bytes that would have been written (excluding NUL),
 *     regardless of buffer size (allows truncation detection).
 */
int
axl_snprintf(
    char       *buf,   ///< output buffer
    size_t      size,  ///< buffer size
    const char *fmt,   ///< printf-style format string
    ...
) __attribute__((format(printf, 3, 4)));

/**
 * @brief Format into a fixed buffer from a `va_list`. Like vsnprintf().
 *
 * The `va_list` sibling of @ref axl_snprintf, which is implemented on top
 * of it. Same engine, same format specifiers, same `%f` caveats. Use this
 * to build a printf-style wrapper of your own, or to satisfy a third-party
 * library that expects a `vsnprintf`.
 *
 * @a args is consumed: as with vsnprintf(), the caller must `va_end` it and
 * must not reuse it afterwards without `va_copy`.
 *
 * Writes nothing and returns 0 if @a buf is NULL or @a size is 0. Otherwise
 * always NUL-terminates.
 *
 * @return number of bytes that would have been written (excluding NUL),
 *     regardless of buffer size (allows truncation detection).
 */
int
axl_vsnprintf(
    char       *buf,   ///< output buffer
    size_t      size,  ///< buffer size
    const char *fmt,   ///< printf-style format string
    va_list     args   ///< argument list; consumed
) __attribute__((format(printf, 3, 0)));

/**
 * @brief Format a byte count into a human-readable string.
 *
 * Picks the largest IEC binary unit (KiB / MiB / GiB / TiB) that
 * yields a non-fractional integer (12884901888 → "12 GiB"). For
 * sizes that don't divide evenly, falls back to the largest unit
 * whose floor is non-zero and appends the raw byte count in
 * parentheses (e.g. 1500 → "1 KiB (1500 B)"). Sub-KiB values are
 * always rendered in bytes (512 → "512 B").
 *
 * Standard snprintf-style return semantics: the value returned is
 * the length the formatted string would have if @p buf_size were
 * unlimited. If that value is >= @p buf_size, the output was
 * truncated and the buffer holds a NUL-terminated prefix.
 *
 * @param value     byte count to format.
 * @param buf       output buffer; NUL-terminated on return when
 *                  @p buf_size > 0.
 * @param buf_size  buffer capacity in bytes.
 *
 * @return length the formatted string would occupy excluding NUL
 *     (== or < @p buf_size on success, > @p buf_size on truncation),
 *     or -1 if @p buf is NULL or @p buf_size is 0.
 */
int
axl_format_bytes(
    uint64_t  value,
    char     *buf,
    size_t    buf_size
);

// ---------------------------------------------------------------------------
// Safe string copy/concat (like strlcpy/strlcat)
// ---------------------------------------------------------------------------

/**
 * @brief Copy @a src into @a dst, guaranteeing NUL-termination.
 *
 * At most dst_size-1 characters are copied. Like BSD strlcpy / g_strlcpy.
 *
 * @return length of @a src (allows truncation detection:
 *     if return >= dst_size, output was truncated).
 */
size_t
axl_strlcpy(
    char       *dst,       ///< destination buffer
    const char *src,       ///< source string
    size_t      dst_size   ///< total size of @a dst (including NUL)
);

/**
 * @brief Append @a src to @a dst, guaranteeing NUL-termination.
 *
 * Like BSD strlcat / g_strlcat.
 *
 * @return attempted total length (dst_len + src_len).
 *     If return >= dst_size, output was truncated.
 */
size_t
axl_strlcat(
    char       *dst,       ///< destination buffer (must be NUL-terminated)
    const char *src,       ///< string to append
    size_t      dst_size   ///< total size of @a dst (including NUL)
);

// ---------------------------------------------------------------------------
// String duplication
// ---------------------------------------------------------------------------

/**
 * @brief Duplicate at most @a n bytes of @a s into a new NUL-terminated string.
 *
 * Caller frees with axl_free(). NULL-safe: returns NULL if @a s is NULL.
 *
 * @return new string, or NULL on failure.
 */
char *
axl_strndup(
    const char *s,  ///< source string
    size_t      n   ///< maximum bytes to copy
);

// ---------------------------------------------------------------------------
// String splitting, joining, trimming
// ---------------------------------------------------------------------------

/**
 * @brief Split a string by a delimiter character.
 *
 * Returns a NULL-terminated array of newly allocated strings.
 * Free the result with axl_strfreev().
 *
 * @return array of strings, or NULL on failure.
 */
char **
axl_strsplit(
    const char *str,        ///< string to split
    char        delimiter   ///< delimiter character
);

/**
 * @brief Free a NULL-terminated string array from axl_strsplit.
 */
void
axl_strfreev(
    char **arr  ///< array to free (NULL-safe)
);

/**
 * @brief Join a NULL-terminated string array with a separator.
 *
 * Caller frees the result with axl_free().
 *
 * @return new string, or NULL on failure.
 */
char *
axl_strjoin(
    const char  *separator, ///< separator between elements
    const char **arr        ///< NULL-terminated array of strings
);

/**
 * @brief Join a counted string array with a separator (argv shape).
 *
 * Variant of axl_strjoin for callers that already have a
 * count + argv pair (typically `argc, argv` from a UEFI shell entry
 * point). Avoids the small reshape allocation needed to build a
 * NULL-terminated copy. All @c count elements of @a argv must be
 * non-NULL; passing @c NULL elements is undefined.
 *
 * @c count == 0 returns an empty allocated string (a 1-byte buffer
 * holding a single NUL). @a argv may be NULL only when @c count is 0.
 *
 * Caller frees the result with axl_free().
 *
 * @return new string, or NULL on failure.
 */
char *
axl_strjoinv(
    const char        *separator, ///< separator between elements
    size_t             count,     ///< number of elements in @a argv
    const char *const  argv[]     ///< element pointers; non-NULL when count>0
);

/**
 * @brief Trim leading and trailing ASCII whitespace in place.
 *
 * Modifies the string by shifting content and NUL-terminating.
 * Returns the input pointer for convenience.
 *
 * @return @a str (same pointer).
 */
char *
axl_strstrip(
    char *str  ///< string to trim (modified in place)
);

/**
 * @brief Find first occurrence of character @a c in @a s.
 *
 * Like strchr(). Returns pointer to matching character, or NULL.
 *
 * @return pointer to first @a c in @a s, or NULL if not found.
 */
char *
axl_strchr(
    const char *s,  ///< string to search
    int         c   ///< character to find
);

/**
 * @brief Find first occurrence of @a needle in @a haystack.
 *
 * Like strstr(). Searches the entire NUL-terminated string.
 *
 * @return pointer to match, or NULL if not found.
 */
char *
axl_strstr(
    const char *haystack,  ///< string to search
    const char *needle     ///< substring to find
);

/**
 * @brief Copy @a src to @a dst, NUL-padding to @a n bytes.
 *
 * Like strncpy(). If @a src is shorter than @a n, the remainder
 * is filled with NUL bytes. Does NOT guarantee NUL-termination
 * if @a src is longer than @a n. Prefer axl_strlcpy() for safe
 * copying with guaranteed NUL-termination.
 *
 * @return @a dst.
 */
char *
axl_strncpy(
    char       *dst,  ///< destination buffer
    const char *src,  ///< source string
    size_t      n     ///< max bytes to write
);

// ---------------------------------------------------------------------------
// String searching (bounded)
// ---------------------------------------------------------------------------

/**
 * @brief Find first occurrence of @a needle in @a haystack.
 *
 * Searches at most @a haystack_len bytes. Pass -1 to search the
 * entire NUL-terminated string.
 *
 * @return pointer to match, or NULL if not found.
 */
char *
axl_strstr_len(
    const char *haystack,      ///< string to search
    long long   haystack_len,  ///< max bytes to search (-1 for all)
    const char *needle         ///< substring to find
);

/**
 * @brief Find last occurrence of @a needle in @a haystack.
 *
 * @return pointer to match, or NULL if not found.
 */
char *
axl_strrstr(
    const char *haystack,  ///< string to search
    const char *needle     ///< substring to find
);

/**
 * @brief Find last occurrence of @a needle in first @a haystack_len bytes.
 *
 * @return pointer to match, or NULL if not found.
 */
char *
axl_strrstr_len(
    const char *haystack,      ///< string to search
    long long   haystack_len,  ///< max bytes to search (-1 for all)
    const char *needle         ///< substring to find
);

/**
 * @brief Case-insensitive substring search (ASCII case folding only).
 *
 * Finds the first occurrence of @a needle in @a haystack, ignoring
 * ASCII letter case. NULL-safe: returns NULL if either argument is NULL.
 *
 * @return pointer to match, or NULL if not found.
 */
char *
axl_strcasestr(
    const char *haystack,  ///< string to search
    const char *needle     ///< substring to find (case-insensitive)
);

/**
 * @brief Length-bounded case-insensitive substring search.
 *
 * Like axl_strcasestr but treats @a haystack as a byte slice
 * of @a haystack_len bytes — the haystack does NOT need to be
 * NUL-terminated. Pass `-1` for @a haystack_len to default to
 * NUL-terminated semantics (mirror of axl_strstr_len).
 *
 * Useful for searching slices into a larger buffer (e.g. lines
 * delivered by `AxlLineReader` that point into a working buffer
 * without their own NUL terminator).
 *
 * @return pointer to match, or NULL if not found.
 */
char *
axl_strcasestr_len(
    const char *haystack,
    long long   haystack_len,
    const char *needle
);

/**
 * @brief Case-insensitive last-occurrence substring search.
 *
 * The reverse counterpart of axl_strcasestr: finds the LAST occurrence of
 * @a needle in @a haystack ignoring ASCII letter case. NULL-safe.
 *
 * @return pointer to the highest-offset match, or NULL if not found.
 */
char *
axl_strrcasestr(
    const char *haystack,  ///< string to search
    const char *needle     ///< substring to find (case-insensitive)
);

/**
 * @brief Length-bounded case-insensitive last-occurrence search.
 *
 * Like axl_strrcasestr but treats @a haystack as a byte slice of
 * @a haystack_len bytes (no NUL terminator required); pass `-1` for
 * NUL-terminated semantics. The case-insensitive, reverse analogue of
 * axl_strstr_len — completes the {forward,reverse}×{sensitive,insensitive}
 * search family (e.g. for a backward case-insensitive editor find).
 *
 * @return pointer to the highest-offset match, or NULL if not found.
 */
char *
axl_strrcasestr_len(
    const char *haystack,      ///< string to search
    long long   haystack_len,  ///< max bytes to search (-1 for all)
    const char *needle         ///< substring to find (case-insensitive)
);

// ---------------------------------------------------------------------------
// String testing
// ---------------------------------------------------------------------------

/**
 * @brief Glob-style pattern matching.
 *
 * Matches @a string against @a pattern using shell glob rules:
 * `*` matches zero or more characters, `?` matches exactly one,
 * `[abc]` matches a character class, `[a-z]` matches a range.
 * Matching is case-sensitive. NULL-safe: returns false if either
 * argument is NULL.
 *
 * @return true if @a string matches @a pattern.
 */
bool
axl_fnmatch(
    const char *pattern,  ///< glob pattern
    const char *string    ///< string to match against
);

/**
 * @brief Test if @a str starts with @a prefix.
 *
 * @return true if @a str begins with @a prefix.
 */
bool
axl_str_has_prefix(
    const char *str,     ///< string to test
    const char *prefix   ///< prefix to check for
);

/**
 * @brief Test if @a str ends with @a suffix.
 *
 * @return true if @a str ends with @a suffix.
 */
bool
axl_str_has_suffix(
    const char *str,     ///< string to test
    const char *suffix   ///< suffix to check for
);

/**
 * @brief Test if string is pure ASCII (all bytes 0x00-0x7F).
 *
 * @return true if all bytes are ASCII.
 */
bool
axl_str_is_ascii(
    const char *str  ///< string to test
);

/**
 * @brief NULL-safe string comparison.
 *
 * Two NULLs are equal. NULL sorts before non-NULL.
 *
 * @return negative, zero, or positive (like strcmp).
 */
int
axl_strcmp0(
    const char *str1,  ///< first string (may be NULL)
    const char *str2   ///< second string (may be NULL)
);

/**
 * @brief Byte-by-byte string equality test. (GLib: g_str_equal)
 *
 * Parameters are void* so this can be used directly as a hash table
 * equality function. Both strings must be non-NULL.
 *
 * @return true if strings are equal.
 */
bool
axl_str_equal(
    const void *v1,  ///< first string (cast to const char *)
    const void *v2   ///< second string (cast to const char *)
);

/**
 * @brief FNV-1a hash of a NUL-terminated string. (GLib: g_str_hash)
 *
 * Void-pointer signature matches AxlHashFunc so it can be handed
 * directly to axl_hash_table_new.
 *
 * @return hash value.
 */
size_t
axl_str_hash(
    const void *key  ///< NUL-terminated string (cast to const char *)
);

/**
 * @brief Case-insensitive comparison, length-bounded (ASCII only).
 *
 * Compares at most @a n bytes. ASCII letters only (A-Z, a-z).
 *
 * @return negative, zero, or positive (like strncmp).
 */
int
axl_strncasecmp(
    const char *s1, ///< first string
    const char *s2, ///< second string
    size_t      n   ///< max bytes to compare
);

/**
 * @brief Check if a NULL-terminated string array contains @a str.
 *
 * @return true if @a str is found in @a strv.
 */
bool
axl_strv_contains(
    const char *const *strv,  ///< NULL-terminated string array
    const char        *str    ///< string to search for
);

/**
 * @brief Check if two NULL-terminated string arrays are identical.
 *
 * Both arrays must be non-NULL. Compares element-by-element.
 *
 * @return true if arrays have the same elements in the same order.
 */
bool
axl_strv_equal(
    const char *const *strv1,  ///< first array
    const char *const *strv2   ///< second array
);

// ---------------------------------------------------------------------------
// UTF-8 codepoint decode / encode
// ---------------------------------------------------------------------------

/**
 * @brief Decode one UTF-8 codepoint from a string.
 *
 * Reads up to 4 bytes from @a s, decodes the leading codepoint into
 * @a *out_codepoint, and returns the number of bytes consumed.
 *
 * Behavior:
 *   - End of string (s == NULL or *s == '\0'): returns 0; leaves
 *     *out_codepoint untouched.  Use this as the iteration sentinel.
 *   - Well-formed 1/2/3/4-byte sequence: returns 1/2/3/4 with the
 *     codepoint in the appropriate range (U+0000..U+10FFFF).
 *   - Invalid lead byte, truncated continuation, or out-of-range
 *     codepoint: returns 1 and sets *out_codepoint = 0xFFFD
 *     (REPLACEMENT CHARACTER).  Caller advances by 1 to resynchronize.
 *
 * Iteration pattern:
 *
 *     const char *p = text;
 *     uint32_t    cp;
 *     size_t      n;
 *     while ((n = axl_utf8_decode(p, &cp)) > 0) {
 *         use(cp);
 *         p += n;
 *     }
 *
 * @return number of bytes consumed (1-4), or 0 at end of string /
 *         on NULL inputs.
 */
size_t
axl_utf8_decode(
    const char  *s,              ///< UTF-8 source (NUL-terminated)
    uint32_t    *out_codepoint   ///< [out] decoded codepoint, or 0xFFFD on invalid
);

/**
 * @brief Check that @a len bytes at @a s are well-formed UTF-8.
 *
 * Well-formed as RFC 3629 defines it: every sequence is the shortest form of
 * its codepoint (no overlong forms such as C0 80), no codepoint is a UTF-16
 * surrogate (U+D800-U+DFFF) or above U+10FFFF, no continuation byte stands
 * alone, and no sequence is cut short by the end of the range. The bytes
 * C0, C1 and F5-FF can therefore never appear.
 *
 * **A NUL byte inside the range is refused,** although RFC 3629 allows
 * U+0000 and axl_utf8_encode(0, ...) writes exactly that byte: text that
 * carries one is almost always truncated or binary, and every C consumer
 * downstream would silently stop at it. GLib's `g_utf8_validate_len` makes
 * the same choice. An empty range (@a len 0) is valid, and @a s may then be
 * NULL.
 *
 * The same well-formedness rules axl_utf8_decode applies; where decode
 * substitutes U+FFFD for an ill-formed sequence and carries on, this refuses
 * -- decode to display, validate to accept. Unlike decode it is bounded by
 * @a len rather than by a terminator, and a NUL inside that length is
 * refused rather than read as the end.
 *
 * @return true if all @a len bytes are well-formed; false otherwise,
 *     including for @a s NULL with @a len above 0. When @a endptr is
 *     non-NULL it receives the address of the first byte of the first
 *     ill-formed sequence (a NUL included), or `s + len` when the range is
 *     valid -- so a caller can report where input went wrong; with @a s
 *     NULL it receives NULL.
 */
bool
axl_utf8_validate(
    const char  *s,       ///< bytes to check; need not be NUL-terminated
    size_t       len,     ///< how many bytes of @a s to check
    const char **endptr   ///< [out, optional] first invalid byte, or s + len
);

/** Longest UTF-8 sequence axl_utf8_encode can produce, in bytes. A
    destination of this size can never be too small for one codepoint. */
#define AXL_UTF8_MAX_LEN 4

/**
 * @brief Encode one Unicode codepoint as UTF-8.
 *
 * The reverse of axl_utf8_decode. Writes the 1-4 byte sequence for
 * @a codepoint into @a dst and returns the number of bytes written. No
 * NUL terminator is written and none is reserved: like axl_utf8_decode,
 * this operates on one codepoint inside a larger buffer, so @a dst_size
 * is the room available for BYTES and terminating is the caller's job.
 * (Contrast axl_ucs2_to_utf8_buf, whose @a dst_size includes the NUL it
 * always writes.) @a dst may point into a buffer being consumed ahead of
 * it — nothing is read back from @a dst, so in-place shrinking rewrites
 * such as unescaping are safe.
 *
 * Behavior:
 *   - Well-formed scalar (U+0000..U+D7FF or U+E000..U+10FFFF): writes
 *     1/2/3/4 bytes and returns that count. U+0000 encodes as a single
 *     0x00 byte, NOT as the overlong 0xC0 0x80 "Modified UTF-8" form
 *     that axl_utf8_decode rejects.
 *   - Sizing pass (@a dst is NULL): writes nothing, ignores @a dst_size,
 *     and returns the byte count the sequence WOULD need (1-4). This is
 *     also the validity query — see the 0 return below.
 *   - Unencodable codepoint: a UTF-16 surrogate (U+D800..U+DFFF) or
 *     anything above U+10FFFF writes nothing and returns 0, in the
 *     sizing pass too. Surrogates are not Unicode scalar values;
 *     encoding them anyway produces the CESU-8 / WTF-8 that
 *     axl_utf8_decode — and any conforming decoder — refuses. A caller
 *     that wants lenient behavior substitutes U+FFFD itself and encodes
 *     that.
 *   - Sequence does not fit (@a dst is non-NULL and @a dst_size is below
 *     the required count, including @a dst_size 0): writes NOTHING and
 *     returns 0. Never a partial sequence, which would leave ill-formed
 *     UTF-8 in the caller's buffer — the same discipline axl_utf16_to_utf8
 *     applies at its truncation boundary.
 *
 * U+0000 is a successful 1-byte encode, so a caller assembling a
 * NUL-terminated C string must reject or substitute it *before* calling:
 * an interior NUL truncates the value for every axl_strcmp reader, and
 * this function cannot signal the difference.
 *
 * A 0 return therefore always means "nothing was written". To tell an
 * unencodable codepoint from a full buffer, measure first — and note the
 * substituted codepoint has to be re-measured, since @a avail may not fit
 * it either:
 *
 *     size_t need = axl_utf8_encode(cp, NULL, 0);
 *     if (need == 0) {                        // unencodable — substitute
 *         cp   = 0xFFFD;
 *         need = axl_utf8_encode(cp, NULL, 0);
 *     }
 *     if (need > avail) {
 *         break;                              // buffer full — stop cleanly
 *     }
 *     p     += axl_utf8_encode(cp, p, avail);
 *     avail -= need;
 *
 * @return bytes written (1-4); bytes required when @a dst is NULL; or 0
 *     if @a codepoint is unencodable or the sequence does not fit.
 */
size_t
axl_utf8_encode(
    uint32_t   codepoint,  ///< Unicode codepoint to encode
    char      *dst,        ///< destination, or NULL to measure
    size_t     dst_size    ///< bytes available at @a dst (no NUL reserved)
);

// ---------------------------------------------------------------------------
// UTF-8 <-> UCS-2 conversion
// ---------------------------------------------------------------------------

/**
 * @brief Convert a UTF-8 string to UCS-2.
 *
 * Handles BMP characters (U+0000..U+FFFF). Caller frees with axl_free().
 * The returned type (unsigned short *) matches UEFI's CHAR16.
 *
 * @return newly allocated UCS-2 string, or NULL if @a s is NULL
 *     or allocation fails.
 */
unsigned short *
axl_utf8_to_ucs2(
    const char *s  ///< UTF-8 string, or NULL
);

/**
 * @brief Widen an ASCII/UTF-8 string to UCS-2 in a caller-provided buffer.
 *
 * No allocation. Copies each byte as a 16-bit character. Suitable for
 * stack buffers in performance-sensitive code (logging, console output).
 *
 * @return number of characters written (excluding NUL terminator).
 */
size_t
axl_utf8_to_ucs2_buf(
    const char     *src,       ///< UTF-8 source string
    unsigned short *dst,       ///< destination UCS-2 buffer
    size_t          dst_count  ///< capacity of @a dst in characters (including NUL)
);

/**
 * @brief Convert a UCS-2 string to UTF-8.
 *
 * Caller frees with axl_free().
 *
 * @return newly allocated UTF-8 string, or NULL if @a s is NULL
 *     or allocation fails.
 */
char *
axl_ucs2_to_utf8(
    const unsigned short *s  ///< UCS-2 (unsigned short *) string, or NULL
);

/**
 * @brief Convert a firmware-pool UCS-2 string to UTF-8, consuming it.
 *
 * For the CHAR16 string a UEFI service or a third-party protocol returns
 * with the contract "the caller frees it with FreePool" (for example a
 * device-location protocol's text converter): one call yields the UTF-8
 * the public API speaks and releases the firmware's copy.
 *
 * Takes ownership of @a s: it is freed with axl_free_pool() before this
 * returns -- also when the conversion's own allocation fails -- so the
 * caller never frees it. The one exception is a call above `TPL_NOTIFY`,
 * where both the conversion and the free are refused (see axl-mem.h): it
 * returns NULL and the string stays allocated. Converts as
 * axl_ucs2_to_utf8() does. Not for a string from axl_utf8_to_ucs2() or any
 * other axl_malloc'd UCS-2: that one is converted with axl_ucs2_to_utf8()
 * and freed with axl_free().
 *
 * @return newly allocated UTF-8 string (free with axl_free()), or NULL if
 *     @a s is NULL, if allocation fails (@a s freed all the same), or if
 *     called above `TPL_NOTIFY` (@a s NOT freed: still the caller's).
 */
char *
axl_ucs2_pool_to_utf8(
    unsigned short *s  ///< firmware-pool UCS-2 string, or NULL; consumed
);

/**
 * @brief Narrow a UCS-2 string to UTF-8 in a caller-provided buffer.
 *
 * No allocation. Encodes BMP characters with full UTF-8 multi-byte
 * sequences. Truncates cleanly at @a dst_size with a NUL terminator
 * (never writes a partial multi-byte sequence). Suitable for
 * stack buffers in performance-sensitive code (variable names,
 * console paths) — companion to axl_utf8_to_ucs2_buf.
 *
 * @return number of bytes written to @a dst (excluding NUL).
 */
size_t
axl_ucs2_to_utf8_buf(
    const unsigned short *src,       ///< UCS-2 source string
    char                 *dst,       ///< destination UTF-8 buffer
    size_t                dst_size   ///< capacity of @a dst in bytes (including NUL)
);

// ---------------------------------------------------------------------------
// UTF-16 <-> UTF-8 conversion (surrogate-aware, length-counted)
// ---------------------------------------------------------------------------

/**
 * @brief Convert length-counted UTF-16 to UTF-8.
 *
 * Unlike the UCS-2 helpers (BMP only), this decodes surrogate pairs
 * (U+10000..U+10FFFF). Lone/invalid surrogates become U+FFFD. Operates
 * on @p count host-endian 16-bit units (NUL is not a terminator — text
 * may contain none); no terminator is written. If @p dst is NULL, no
 * bytes are written and the required byte count is returned (sizing
 * pass). Otherwise output is truncated cleanly at @p dst_size on a
 * codepoint boundary (never a partial sequence).
 *
 * @return bytes written (or, when @p dst is NULL, bytes required).
 */
size_t
axl_utf16_to_utf8(
    const uint16_t *src,       ///< UTF-16 units (host endianness)
    size_t          count,     ///< number of 16-bit units
    char           *dst,       ///< destination, or NULL to measure
    size_t          dst_size   ///< capacity of @p dst in bytes
);

/**
 * @brief Convert length-counted UTF-8 to UTF-16 (surrogate-aware).
 *
 * Codepoints above the BMP are emitted as surrogate pairs. Invalid
 * UTF-8 bytes become U+FFFD. If @p dst is NULL, returns the required
 * unit count (sizing pass); otherwise truncates cleanly at @p dst_count
 * on a codepoint boundary.
 *
 * @return units written (or, when @p dst is NULL, units required).
 */
size_t
axl_utf8_to_utf16(
    const char *src,        ///< UTF-8 bytes
    size_t      len,        ///< number of bytes
    uint16_t   *dst,        ///< destination, or NULL to measure
    size_t      dst_count   ///< capacity of @p dst in 16-bit units
);

/**
 * @brief Read a text file's bytes as UTF-8, whichever way it was written.
 *
 * The UEFI Shell writes text as UTF-16LE with a byte-order mark -- both
 * `echo ... > file` and `edit` do -- where a host editor writes UTF-8, so a
 * file a user may have made either way is read through this:
 *  - bytes starting FF FE are UTF-16LE: converted to UTF-8 (a surrogate pair
 *    to one 4-byte sequence), the mark dropped;
 *  - bytes starting EF BB BF are UTF-8, the mark dropped;
 *  - anything else is taken as UTF-8 as it stands. UTF-16BE and UTF-16
 *    without a mark are not recognised.
 *
 * This is the ENCODING layer only. UTF-8 input is copied, not validated --
 * a caller that needs valid UTF-8 checks the result with
 * axl_utf8_validate(), which also refuses a NUL -- and an encoded U+0000 in
 * UTF-16 becomes a NUL byte, as the same check sees.
 *
 * UTF-16 that does not convert -- an unpaired surrogate, or an odd byte
 * left at the end -- is #AXL_INVALID. The text is still produced, each bad
 * unit as U+FFFD (an odd trailing byte as nothing), and @a bad_at says
 * where the first one landed, so a caller can name the line it is on and
 * use what came before it.
 *
 * UTF-16 is decoded straight from @a data, which need not be 2-byte
 * aligned; the text is the one allocation.
 *
 * @a out_len and @a bad_at, when not NULL, are set on EVERY return: on a
 * failure that produces no text they are 0.
 *
 * @return #AXL_OK; #AXL_INVALID for UTF-16 that does not convert (@a out is
 *     set, see above) or for a NULL @a out, or @a data NULL with @a len
 *     above 0 (@a out is then NULL, the lengths 0); #AXL_NO_RESOURCES when
 *     the text cannot be allocated (@a out NULL, the lengths 0). The caller
 *     frees @a *out with axl_free() whatever the result -- it is NULL when
 *     nothing was produced.
 */
AXL_WARN_UNUSED int
axl_text_to_utf8(
    const void *data,     ///< the file's bytes; may be NULL when @a len is 0
    size_t      len,      ///< their count
    char      **out,      ///< receives the text, NUL-terminated (axl_free() it)
    size_t     *out_len,  ///< receives its length in bytes (0 when no text
                          ///< was produced), or NULL
    size_t     *bad_at    ///< on UTF-16 that does not convert, receives the
                          ///< byte offset in @a *out where the first bad unit
                          ///< landed (the text's length for an odd trailing
                          ///< byte); otherwise the text's length (0 when no
                          ///< text was produced). May be NULL
);

// ---------------------------------------------------------------------------
// Base64 (RFC 4648)
// ---------------------------------------------------------------------------

/**
 * @brief Base64-encode binary data.
 *
 * Caller frees with axl_free().
 *
 * @return NUL-terminated base64 string, or NULL on failure.
 */
char *
axl_base64_encode(
    const void *data,  ///< input bytes
    size_t      len    ///< input length
);

/**
 * @brief Decode a base64 string.
 *
 * @return AXL_OK on success, AXL_ERR on invalid input.
 */
int
axl_base64_decode(
    const char *b64,      ///< base64 string
    void      **out,      ///< (out): pointer to decoded data (caller frees with axl_free)
    size_t     *out_len   ///< (out): decoded data length
);

/**
 * @brief Base64url-encode binary data (RFC 4648 §5, unpadded).
 *
 * The URL- and filename-safe alphabet (`-` and `_` instead of `+` and
 * `/`) with no `=` padding — the encoding JWS/JWT/JWK and many web tokens
 * use. Caller frees with axl_free().
 *
 * @return NUL-terminated base64url string, or NULL on failure.
 */
char *
axl_base64url_encode(
    const void *data,  ///< input bytes
    size_t      len    ///< input length
);

/**
 * @brief Decode a base64url string (RFC 4648 §5).
 *
 * Accepts the `-`/`_` alphabet and tolerates missing padding (the input
 * length need not be a multiple of 4). Rejects standard-base64 `+`/`/`
 * and any `=` padding, so a standard-base64 string will not silently
 * decode. @p len is the input length (the string need not be
 * NUL-terminated).
 *
 * @return AXL_OK on success, AXL_ERR on invalid input.
 */
int
axl_base64url_decode(
    const char *s,        ///< base64url input
    size_t      len,      ///< input length in bytes
    void      **out,      ///< (out): decoded data (caller frees with axl_free)
    size_t     *out_len   ///< (out): decoded data length
);

// ---------------------------------------------------------------------------
// Number parsing
// ---------------------------------------------------------------------------

/**
 * @brief Parse an unsigned 64-bit integer with overflow detection.
 *
 * Skips leading whitespace, then accepts an optional "0x"/"0X" hex
 * prefix. The @p base parameter selects the radix (2-36, or 0 to
 * auto-detect: "0x"/"0X" prefix → base 16, otherwise base 10 — this
 * does NOT decode leading "0" as octal, unlike C strtol). A leading
 * '+' is accepted; a leading '-' is rejected for unsigned variants.
 *
 * Returns -1 on syntax error (no digits, invalid digit for base, sign
 * for unsigned), or out-of-range for the target type. On success,
 * @p out receives the value and @p endptr (if non-NULL) receives a
 * pointer just past the last consumed character. On error, @p out
 * is unchanged and *@p endptr (if non-NULL) is set to @p nptr.
 *
 * @return AXL_OK on success, AXL_ERR on error.
 */
int
axl_str_to_u64(
    const char  *nptr,    ///< number string
    int          base,    ///< 0 (auto), or 2-36
    uint64_t    *out,     ///< [out] parsed value
    const char **endptr   ///< [out, optional] past last consumed char
);

/// Like axl_str_to_u64 but the value must fit in uint32_t.
int
axl_str_to_u32(
    const char  *nptr,
    int          base,
    uint32_t    *out,
    const char **endptr
);

/// Like axl_str_to_u64 but the value must fit in uint16_t.
int
axl_str_to_u16(
    const char  *nptr,
    int          base,
    uint16_t    *out,
    const char **endptr
);

/// Like axl_str_to_u64 but the value must fit in uint8_t.
int
axl_str_to_u8(
    const char  *nptr,
    int          base,
    uint8_t     *out,
    const char **endptr
);

/**
 * @brief Parse a signed 64-bit integer with overflow detection.
 *
 * Same shape and rules as axl_str_to_u64, plus an optional leading
 * '-' for negatives. Returns -1 on syntax error or out-of-range.
 */
int
axl_str_to_s64(
    const char  *nptr,
    int          base,
    int64_t     *out,
    const char **endptr
);

/// Like axl_str_to_s64 but the value must fit in int32_t.
int
axl_str_to_s32(
    const char  *nptr,
    int          base,
    int32_t     *out,
    const char **endptr
);

/// Like axl_str_to_s64 but the value must fit in int16_t.
int
axl_str_to_s16(
    const char  *nptr,
    int          base,
    int16_t     *out,
    const char **endptr
);

/// Like axl_str_to_s64 but the value must fit in int8_t.
int
axl_str_to_s8(
    const char  *nptr,
    int          base,
    int8_t      *out,
    const char **endptr
);

/**
 * @brief Parse an unsigned 64-bit integer (legacy, lossy).
 *
 * @deprecated Prefer axl_str_to_u64. This wrapper preserves the
 *     previous "best effort, return 0 on any failure" semantics for
 *     existing callers — overflow wraps silently, "abc" returns 0
 *     indistinguishable from "0", and partial parses ("123abc"
 *     returns 123) are accepted.
 *
 * Handles "0x" prefix for hex. Returns 0 on NULL or invalid input.
 */
uint64_t
axl_strtou64(
    const char *s  ///< number string (decimal or "0x" hex)
);

/**
 * @brief Parse a hex/decimal value with an optional `+offset` suffix.
 *
 * Common pattern in low-level CLI tools that read or write hardware
 * registers and want to express a target as `base+offset` in a
 * single argv token. Accepts:
 *
 *   - "0x100"           → base = 0x100, offset = 0
 *   - "256"             → base = 256, offset = 0
 *   - "0x100+0x10"      → base = 0x100, offset = 0x10
 *   - "256+16"          → base = 256, offset = 16
 *   - "0x1000+0xFF"     → 0x1000 + 0xFF = 0x10FF
 *
 * Strict: any unconsumed characters after the optional offset cause
 * a parse error. Overflow on either component or on the sum returns
 * -1. Leading whitespace is allowed (matches `axl_str_to_u64`) but
 * not whitespace around the `+`. NULL input returns -1.
 *
 * @return AXL_OK on success (with @a out populated), AXL_ERR on parse error.
 */
int
axl_strtou64_with_offset(
    const char *s,    ///< number string with optional "+offset" suffix
    uint64_t   *out   ///< [out] parsed value (base + offset)
);

/**
 * Buffer size that always holds axl_u64_to_str's output.
 *
 * Worst case is base 2: 64 binary digits plus the NUL.
 */
#define AXL_U64_STR_MAX  65

/**
 * Buffer size that always holds axl_s64_to_str's output.
 *
 * One byte MORE than AXL_U64_STR_MAX, because INT64_MIN in base 2 is a
 * '-' followed by 64 binary digits. The two sizes differ; do not reuse
 * the unsigned one for the signed call.
 */
#define AXL_S64_STR_MAX  66

/**
 * @brief Render an unsigned 64-bit integer in @p base.
 *
 * The reverse of axl_str_to_u64(), sharing its @p base parameter
 * (2..36, digits '0'..'9' then lowercase 'a'..'z'), so the two
 * round-trip at any radix. No "0x" prefix is emitted -- add one
 * yourself if you want axl_str_to_u64's base-0 auto-detection to see
 * it on the way back. Base 0 itself is REJECTED here: it selects
 * auto-detection when PARSING and has no meaning when RENDERING.
 *
 * Truncation follows the convention axl_snprintf(), axl_strlcpy() and
 * axl_format_bytes() already use: as much as fits is written, @p buf is
 * always NUL-terminated, and the return is the length the WHOLE
 * rendering would have had. So `ret >= bufsz` means the text was cut
 * short and `ret < bufsz` means it is complete -- the test matters
 * here, because a truncated integer is a different, entirely plausible
 * integer that the buffer alone cannot be told apart from a correct
 * one. (The UTF conversions in this header do NOT follow it: they
 * return bytes WRITTEN, so the same test is unreliable there -- it
 * can fire on a complete conversion and stay silent on a truncated
 * one.) Pass a buffer of AXL_U64_STR_MAX (65 bytes: 64 binary
 * digits plus the NUL) and truncation is impossible.
 *
 * Whenever @p buf is non-NULL and @p bufsz is at least 1, @p buf is
 * NUL-terminated on return -- on the rejected-base path too -- so a
 * caller that ignores the return value still reads a valid string.
 *
 * @return length of the full rendering excluding the NUL, whatever
 *     @p bufsz is; 0 if @p buf is NULL, @p bufsz is 0, or @p base is
 *     out of range. No successful rendering is empty, so 0 stays an
 *     unambiguous "nothing could be rendered".
 */
size_t
axl_u64_to_str(
    uint64_t  value,  ///< value to render
    int       base,   ///< radix, 2..36
    char     *buf,    ///< [out] destination
    size_t    bufsz   ///< capacity including the NUL
);

/**
 * @brief Render a signed 64-bit integer in @p base.
 *
 * Like axl_u64_to_str with a leading '-' for negative values. The
 * magnitude is taken in unsigned arithmetic so INT64_MIN renders
 * correctly rather than overflowing on negation.
 *
 * Same base range, same axl_snprintf()-style truncation convention
 * (`ret >= bufsz` means truncated) and same guarantee that @p buf is
 * NUL-terminated whenever it has room for one byte. The buffer size
 * that always fits is AXL_S64_STR_MAX, one byte more than the unsigned
 * form needs because of the sign.
 *
 * @return length of the full rendering excluding the NUL, whatever
 *     @p bufsz is; 0 if @p buf is NULL, @p bufsz is 0, or @p base is
 *     out of range.
 */
size_t
axl_s64_to_str(
    int64_t   value,  ///< value to render
    int       base,   ///< radix, 2..36
    char     *buf,    ///< [out] destination
    size_t    bufsz   ///< capacity including the NUL
);

/**
 * @brief Parse a decimal floating-point number, correctly rounded.
 *
 * Skips leading whitespace, then accepts an optional sign, decimal
 * digits with an optional '.', and an optional 'e'/'E' exponent with
 * its own optional sign. Also accepts "nan", "inf" and "infinity",
 * case-insensitively, matching POSIX strtod and g_ascii_strtod. Hex
 * float literals (0x1.8p3) are NOT accepted.
 *
 * A sign on "inf" IS applied -- "-inf" gives negative infinity. A sign
 * on "nan" is CONSUMED but NOT applied: "-nan" gives a POSITIVE NaN
 * where glibc gives a negative one. Nothing in AXL contradicts that,
 * because AXL has no signed-NaN surface at all -- axl_double_to_str(),
 * axl_float_to_str() and %f each render every NaN as "nan" with no
 * sign, so this parser never has to read back text it did not write.
 *
 * With NO @p endptr the parse is STRICT: the whole string must be
 * consumed or it is an error, exactly the rule axl_str_to_u64() and
 * the rest of the integer family enforce. "36.6C" and "3.5.7" fail
 * here and leave @p out untouched, which is the syntax-error rule.
 * Leading whitespace is still skipped, but TRAILING whitespace is
 * trailing content and fails -- " 5 " is an error, matching
 * axl_str_to_u64("123 ", 10, &v, NULL). Pass @p endptr to opt into
 * partial parsing, which is what a tokenizer wants.
 *
 * The result is CORRECTLY ROUNDED: it is the double nearest the exact
 * decimal value, ties to even. That makes it the exact inverse of
 * axl_double_to_str() — parse(print(x)) reproduces x bit-for-bit for
 * every finite double.
 *
 * There is no locale to worry about: the freestanding build has none,
 * so the decimal separator is always '.'. Do not add a locale hook.
 *
 * RANGE ERRORS STILL WRITE @p out, unlike the integer members of this
 * family. Overflow yields +/-infinity and underflow yields +/-0.0 —
 * the correct IEEE results — together with AXL_ERR, because with no
 * errno that is the only way to give the caller both the value and the
 * fact that it saturated. A SYNTAX error leaves @p out untouched.
 * Strict mode outranks the range-error rule: "1e400xyz" writes nothing
 * at all, where "1e400" on its own writes +infinity.
 *
 * A range error leaves @p endptr PAST the digits, because the number
 * WAS fully consumed -- it is only unrepresentable. That is what C99
 * strtod does on ERANGE. THE INTEGER FAMILY DIFFERS: axl_str_to_u64()
 * and friends REWIND @p endptr to @p nptr on overflow, so a tokenizer
 * driven off @p endptr must know which of the two it is holding.
 * Neither behaviour is changing; both are released.
 *
 * "nan" and "inf" in the INPUT are values, not errors: AXL_OK.
 *
 * @return AXL_OK on success, AXL_ERR on syntax error or range error.
 */
int
axl_str_to_double(
    const char  *nptr,    ///< number string
    double      *out,     ///< [out] parsed value
    const char **endptr   ///< [out, optional] past last consumed char
);

/**
 * @brief Parse a decimal floating-point number into a float.
 *
 * Same grammar, same whitespace rule, same @p endptr contract and same
 * range-error convention as axl_str_to_double() — parse as a double,
 * then narrow. The STRICT rule carries over unchanged too: with no
 * @p endptr the whole string must be consumed, so "2.5xyz" and "1.5 "
 * are errors that leave @p out untouched, and that outranks the
 * range-error write ("1e39zz" writes nothing, "1e39" writes +inf).
 * Narrowing rounds a second time, so the result is the
 * float nearest the decimal value in all but the vanishingly rare
 * double-rounding cases; axl_float_to_str() sidesteps this on the way
 * out by verifying each candidate through a path that is
 * value-identical to this one (axl_str_to_double() then a `(float)`
 * cast). In those same rare cases the RANGE FLAG can misfire too: an
 * input that the first rounding lands exactly on the float overflow or
 * subnormal tie point saturates on the second, so an in-range value
 * comes back as AXL_ERR -- "3.4028235677973366e38" yields +infinity
 * and AXL_ERR where FLT_MAX and AXL_OK are correct. Hitting either tie
 * point takes 17 or more significant digits, so axl_float_to_str()'s
 * output, 9 digits at most, provably cannot reach one.
 *
 * A value too large for float yields +/-infinity and AXL_ERR, and one
 * too small yields +/-0.0 and AXL_ERR, matching axl_str_to_double()'s
 * rule that a range error still WRITES @p out. A double-range input
 * that merely exceeds float range is a range error here even though it
 * parsed cleanly as a double.
 *
 * @return AXL_OK on success, AXL_ERR on syntax error or range error.
 */
int
axl_str_to_float(
    const char  *nptr,    ///< number string
    float       *out,     ///< [out] parsed value
    const char **endptr   ///< [out, optional] past last consumed char
);

/**
 * Buffer size that always holds axl_double_to_str's output.
 *
 * Worst case is 25 bytes: sign, leading digit, '.', 16 more digits,
 * 'e', exponent sign, 3 exponent digits, NUL. 32 leaves margin.
 */
#define AXL_DOUBLE_STR_MAX  32

/**
 * @brief Render a double as short round-trippable decimal text.
 *
 * The exact inverse of axl_str_to_double(): the text this writes parses
 * back to bit-identical @p value for every finite double. THE
 * ROUND TRIP IS ALWAYS EXACT; the LENGTH is very nearly always minimal
 * but is not guaranteed to be. The digits come from axl_dtoa (Grisu2),
 * which returns the shortest string IT can find, and for a fraction of
 * a percent of doubles a shorter one exists -- 1e23 renders
 * "9.999999999999999e+22" where "1e+23" would have round-tripped.
 * (Grisu3 or Ryu would close that gap at the cost of a bignum
 * fallback; nothing in AXL needs the last digit.) Trailing zeros are
 * never emitted either way -- 100.0 renders "100", not "100.000".
 *
 * axl_float_to_str() has no such gap: it searches upward from one
 * significant digit and stops at the first length that round-trips, so
 * its answer is minimal by construction -- a ~1e6-value float sweep
 * found no case where a shorter rendering existed.
 *
 * Chooses exponential notation when the decimal exponent is < -4 or
 * >= 17, fixed notation otherwise -- the same rule as printf's %g, and
 * what a human reading a config file expects. Round-trip holds either
 * way; this only affects readability.
 *
 * NaN renders "nan", infinities "inf" / "-inf", matching what
 * axl_str_to_double() accepts, so those round-trip as text too.
 *
 * Truncation follows the convention axl_snprintf(), axl_strlcpy() and
 * axl_format_bytes() already use, and that axl_u64_to_str() documents
 * in full: as much as fits is written, @p buf is always
 * NUL-terminated, and the return is the length the WHOLE text would
 * have had, so `ret >= bufsz` means it was cut short. Test it --
 * truncated numeric text reparses cleanly into a plausible wrong value
 * far more often than it fails, as "1e-300" cut to "1e-3" reading back
 * as 0.001 shows. Pass a buffer of AXL_DOUBLE_STR_MAX and truncation is
 * impossible.
 *
 * @return length of the full text excluding the NUL, whatever @p bufsz
 *     is; 0 if @p buf is NULL or @p bufsz is 0. Every double renders at
 *     least one character, so 0 never collides with a real length.
 */
size_t
axl_double_to_str(
    double  value,  ///< value to render
    char   *buf,    ///< [out] destination buffer
    size_t  bufsz   ///< capacity of @p buf including the NUL
);

/**
 * @brief Render a float as the shortest decimal text that round-trips
 *     through the SAME FLOAT -- shorter than what axl_double_to_str
 *     would need for the promoted value.
 *
 * The way to read the result back is axl_str_to_float(), and that is
 * exactly the round-trip this function guarantees:
 * `(float)parsed == value`. Reading it with axl_str_to_double() plus a
 * `(float)` cast lands on the same value but not the same error
 * signal -- text outside float range still parses cleanly AS A DOUBLE,
 * so only the float form reports the range error.
 * Deliberately NOT "promote to double, call axl_double_to_str": most
 * floats are ugly numbers once widened (0.1f as a double needs 17
 * digits to round-trip AS A DOUBLE), even though "0.1" alone already
 * round-trips as a float. This searches increasing significant-digit
 * counts (1..9 -- 9 is the count that always suffices for IEEE-754
 * binary32) and keeps the shortest, correctly rounded at each length,
 * that survives the round-trip above. Searching upward is why
 * "shortest" is literal here where axl_double_to_str() has to hedge:
 * the first length that round-trips is by definition the smallest one,
 * so there is no Grisu2-style near-miss to fall into.
 *
 * Same notation rule as axl_double_to_str (exponential when the
 * decimal exponent is < -4 or >= 17), and the same nan / inf / -inf
 * spellings.
 *
 * Same axl_snprintf()-style truncation convention as
 * axl_double_to_str(): as much as fits is written, @p buf is always
 * NUL-terminated, and `ret >= bufsz` means the text was cut short.
 * Pass a buffer of AXL_DOUBLE_STR_MAX and truncation is impossible
 * (the float form is never longer than the double worst case).
 *
 * @return length of the full text excluding the NUL, whatever @p bufsz
 *     is; 0 if @p buf is NULL or @p bufsz is 0.
 */
size_t
axl_float_to_str(
    float   value,  ///< value to render
    char   *buf,    ///< [out] destination buffer
    size_t  bufsz   ///< capacity of @p buf including the NUL
);

// ---------------------------------------------------------------------------
// AxlStrReader — cursor-based string parser
//
// Symmetric counterpart to AxlString (the builder). A reader BORROWS a
// `const char *` (no allocation, no ownership) and tracks a cursor with
// a sticky-error flag. Operations short-circuit when `ok` is false, so
// chains compose naturally without per-call error checking:
//
//     AxlStrReader r;
//     uint64_t v;
//     axl_str_reader_init(&r, "N[03A8]");
//     axl_str_reader_consume_char(&r, 'N');
//     axl_str_reader_consume_char(&r, '[');
//     axl_str_reader_take_u64(&r, 16, &v);
//     axl_str_reader_consume_char(&r, ']');
//     if (!r.ok || !axl_str_reader_eof(&r)) { ...parse failed... }
//
// For one-shot fixed-pattern parses, axl_sscanf below is a convenience
// wrapper built on top of this same primitive.
// ---------------------------------------------------------------------------

/// Cursor parser state. Initialize via axl_str_reader_init / _init_n.
/// Fields are exposed for convenience inspection (`r.ok`, `r.p`); don't
/// mutate them directly outside the helpers.
typedef struct {
    const char  *p;     ///< Current position (may equal end at EOF)
    const char  *end;   ///< One-past-last byte (sentinel)
    bool         ok;    ///< Sticky-error: false ⇒ a prior op failed,
                        ///< all subsequent ops short-circuit no-op
} AxlStrReader;

/**
 * @brief Initialize a reader from a NUL-terminated string.
 *
 * NULL @a s yields a reader at EOF with @a ok = true (consumers see
 * "nothing to parse, no error" — typically distinguished by checking
 * eof() AND remaining() before relying on a successful parse).
 */
void
axl_str_reader_init(
    AxlStrReader  *r,
    const char    *s
);

/**
 * @brief Initialize a reader from a length-bounded buffer.
 *
 * Use when the input is not NUL-terminated (slice into a larger buffer,
 * embedded NULs allowed). NULL @a s with @a n > 0 is a programming error
 * and yields an at-EOF reader with @a ok = false.
 */
void
axl_str_reader_init_n(
    AxlStrReader  *r,
    const char    *s,
    size_t         n
);

/// True iff the cursor is at end-of-input. NULL @a r returns true.
bool
axl_str_reader_eof(
    const AxlStrReader *r
);

/// Bytes between the cursor and end. 0 at EOF or NULL @a r.
size_t
axl_str_reader_remaining(
    const AxlStrReader *r
);

/// Peek the next byte without advancing. Returns 0 at EOF or when the
/// reader is in error state — distinguish via eof() if a 0 byte is
/// legitimate input.
char
axl_str_reader_peek(
    const AxlStrReader *r
);

/**
 * @brief Skip whitespace (` `, `\t`, `\r`, `\n`, `\f`, `\v`).
 *
 * Always succeeds (skipping zero bytes is fine). Doesn't touch ok.
 * Use this between fields where the input grammar allows whitespace.
 */
bool
axl_str_reader_skip_ws(
    AxlStrReader *r
);

/**
 * @brief Consume a literal character.
 *
 * On match, advances past it and returns true. On mismatch (or EOF, or
 * prior error), sets @a ok = false and returns false; the cursor is not
 * advanced. Idempotent in the sense that ok-false reader stays ok-false.
 */
bool
axl_str_reader_consume_char(
    AxlStrReader  *r,
    char           c
);

/**
 * @brief Consume an exact literal string.
 *
 * Sets @a ok = false on mismatch (no partial consume). NULL or empty
 * @a literal is a no-op that returns true.
 */
bool
axl_str_reader_consume_str(
    AxlStrReader  *r,
    const char    *literal
);

/**
 * @brief Take bytes up to (but not including) @a delim, then consume @a delim.
 *
 * On success, @a *out points into the input (no allocation; valid for
 * the lifetime of the source string) and @a *out_len is the slice
 * length, which may be 0 (e.g. the input begins with @a delim).
 * If @a delim is not found before EOF, sets ok = false.
 */
bool
axl_str_reader_take_until(
    AxlStrReader   *r,        ///< reader
    char            delim,    ///< byte to stop at (consumed, but excluded
                              ///< from the returned slice)
    const char    **out,      ///< [out, optional] start of the slice
    size_t         *out_len   ///< [out, optional] slice length
);

/**
 * @brief Take bytes while @a pred returns true.
 *
 * Always succeeds; a zero-length take is not an error (returns true with
 * @a *out_len = 0). Use the result to distinguish "matched nothing" from
 * "matched something" if your grammar requires at least one char.
 */
bool
axl_str_reader_take_while(
    AxlStrReader   *r,        ///< reader
    bool          (*pred)(char),  ///< takes bytes while this returns true
    const char    **out,      ///< [out, optional] start of the slice
    size_t         *out_len   ///< [out, optional] slice length
);

/**
 * @brief Parse a u64 literal at the cursor.
 *
 * Behavior matches `axl_str_to_u64`:
 *   - @a base = 0: auto-detect "0x"/"0X" hex prefix, else decimal.
 *   - @a base = 16: accepts an optional "0x"/"0X" prefix and otherwise
 *     reads hex digits.
 *   - @a base in [2..36] (other than 16): reads digits only, no prefix
 *     handling.
 *
 * Stops at the first non-digit and advances the cursor past the
 * consumed digits (and prefix, if any). Sets @a ok = false and leaves
 * the cursor unchanged if no digits are present or the value
 * overflows u64.
 */
bool
axl_str_reader_take_u64(
    AxlStrReader  *r,       ///< reader
    int            base,    ///< 0 (auto-detect), 16 (with optional 0x), or 2..36
    uint64_t      *out      ///< [out] parsed value
);

/**
 * @brief Take a C identifier: `[A-Za-z_][A-Za-z0-9_]*`.
 *
 * @a *out points into the input; @a *out_len is the identifier length.
 * Sets ok = false when the leading char isn't a valid identifier start
 * (a digit, punctuation, EOF).
 */
bool
axl_str_reader_take_ident(
    AxlStrReader   *r,       ///< reader
    const char    **out,     ///< [out, optional]
    size_t         *out_len  ///< [out, optional]
);

// ---------------------------------------------------------------------------
// axl_sscanf — printf's symmetric partner, built on AxlStrReader.
//
// Subset of the C99 sscanf format-string grammar with the conversions
// AXL consumers actually use. Returns the number of successful
// conversions assigned (may be 0), or -1 on a malformed format string.
//
// Whitespace in the format matches any run of input whitespace
// (including none). A literal char in the format must match the input
// exactly; mismatch terminates the scan and returns the count so far.
//
// Conversion specifiers:
//
//   %%          literal '%'
//   %c          one char (no width modifier; %Nc takes the next N chars)
//   %d, %i      signed decimal / "auto" (with 0x detection for %i)
//   %u          unsigned decimal
//   %o, %x, %X  unsigned octal / hex (case-insensitive on the hex)
//   %s          run of non-whitespace; REQUIRES a width specifier (%Ns)
//               so the destination buffer can be bounded — the SDK does
//               not allow unbounded %s.
//   %[set]      run of chars matching the set (^set negates)
//   %f, %e, %g  decimal floating point; %E and %G are the same
//   %E, %G      conversions. See the pointer-type note below.
//   %n          assigns the number of bytes consumed so far (no input read)
//
// Length modifiers: hh, h, l, ll, z (for size_t), j (for intmax_t).
// For unsigned types, the same modifiers apply.
//
// FLOAT POINTER TYPES, which are the part callers get wrong: C99 has
// plain %f/%e/%g/%E/%G taking a `float *` and the 'l' modifier
// (%lf/%le/%lg/%lE/%lG) taking a `double *`. That is the REVERSE of
// printf, where %f takes a double by default argument promotion. Both
// ways of getting it wrong are silent, and they fail differently:
// passing a `float *` to %lf writes 8 bytes into a 4-byte object and
// clobbers whatever sits next to it, while passing a `double *` to a
// plain %f writes only 4 of the 8 bytes and leaves the other half of
// the double uninitialized - a wrong value rather than a wrong write.
// No other length modifier is accepted: %hf, %llf and friends
// are not C99 and return -1 rather than being silently taken as one of
// the two. %Lf (long double) returns -1 as well, deliberately - AXL has
// no long double type.
//
// Float parsing is axl_str_to_double / axl_str_to_float, so it is
// CORRECTLY ROUNDED and accepts the same grammar: an optional sign,
// digits with an optional '.', an optional e/E exponent, and the words
// "nan", "inf" and "infinity" case-insensitively. Hex float literals
// (0x1p3) are not accepted, matching those functions.
//
// An OUT-OF-RANGE value such as "1e400" is a SUCCESSFUL conversion: it
// stores the saturated IEEE result (+/-infinity on overflow, +/-0.0 on
// underflow) and counts, which is what C99 does when it stores
// +/-HUGE_VAL and sets ERANGE. AXL has no errno, so the saturation flag
// is not reported here - call axl_str_to_double directly if you need to
// tell "1e400" from a real infinity. Only a SYNTAX error, which
// consumes nothing, ends the scan.
//
// An explicit field width caps the field at N bytes, the same way %Nc
// and %Ns bound theirs: %3lf on "3.14159" reads 3.1 and leaves "4159"
// for the next conversion. Leading whitespace is skipped BEFORE the
// width applies, so it never counts against N, and the cursor advances
// by the bytes actually consumed rather than by N. A width above 256
// returns -1 - bounding the field means staging that many bytes, and an
// absurd N is a property of the FORMAT STRING, so it is checked up
// front and rejected loudly instead of being clamped. Without a width
// nothing is staged at all and a mantissa of any length parses in full.
//
// A field width is capped at SIZE_MAX on every conversion that takes
// one, not just the float ones: a width whose digits exceed SIZE_MAX
// cannot describe any buffer a caller could have passed, so it is
// -1 rather than a width silently reduced by the wrap.
//
// Suppressing assignment with '*' (e.g. %*d) is supported and the
// conversion is performed but not stored.
//
// Returns count of successfully completed *and assigned* conversions,
// or -1 on a malformed format (e.g. %s without width, a field width
// above SIZE_MAX, a float width above 256, unrecognized conversion).
// NULL @a str returns -1. A malformed format is -1 for the WHOLE call
// even when earlier conversions in the same format already stored
// their values -- the count is not partially reported.
// ---------------------------------------------------------------------------

/**
 * @brief Scan @a str against @a fmt and assign to the listed pointers.
 *
 * @return number of conversions stored, or -1 on malformed format.
 */
int
axl_sscanf(
    const char  *str,
    const char  *fmt,
    ...
) __attribute__((format(scanf, 2, 3)));

/// va_list variant of axl_sscanf.
int
axl_vsscanf(
    const char  *str,
    const char  *fmt,
    va_list      ap
);

// ---------------------------------------------------------------------------
// Wide-string (UCS-2) utilities — UEFI internal use.
// Consumer code should use UTF-8. Convert with axl_ucs2_to_utf8().
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// UCS-2 primitive operations
// ---------------------------------------------------------------------------

/**
 * @brief Get UCS-2 string length. NULL returns 0.
 *
 * @return number of characters (not including NUL).
 */
size_t
axl_wcslen(
    const unsigned short *s  ///< UCS-2 string, or NULL
);

/**
 * @brief Compare two UCS-2 strings.
 *
 * NULL-safe: NULL sorts before non-NULL. Two NULLs are equal.
 *
 * @return <0, 0, or >0.
 */
int
axl_wcscmp(
    const unsigned short *a,  ///< first string
    const unsigned short *b   ///< second string
);

/**
 * @brief Test if two UCS-2 strings are equal. NULL-safe.
 *
 * Shorthand for `axl_wcscmp(a, b) == 0`.
 *
 * @return true if equal.
 */
static inline bool
axl_wcseql(
    const unsigned short *a,
    const unsigned short *b
    )
{
    if (a == b) { return true; }
    if (a == NULL || b == NULL) { return false; }
    return axl_wcscmp(a, b) == 0;
}

/**
 * @brief Copy UCS-2 string with size limit. Guarantees NUL-termination.
 */
void
axl_wcscpy(
    unsigned short       *dst,        ///< destination buffer
    const unsigned short *src,        ///< source string
    size_t                dst_count   ///< destination buffer size in characters
);

#ifdef __cplusplus
}
#endif

#endif /* AXL_STR_H */
