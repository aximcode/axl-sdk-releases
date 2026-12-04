/** @file axl-test-xml.c
    Test application for AxlXml — writer (X1) and reader (X2).
**/

#include "axl-test.h"

#include <axl/axl-xml.h>
#include <axl/axl-json.h>   /* the alignment is asserted against it */
#include <axl/axl-mem.h>
#include <axl/axl-stream.h>

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/* Compare AxlString contents to a NUL-terminated expected literal.
   Returns true on byte-exact match. */
static bool
str_equals(const AxlString *s, const char *expected)
{
    const char *got = axl_string_str(s);
    if (got == NULL || expected == NULL) {
        return false;
    }
    return axl_strcmp(got, expected) == 0;
}

// ---------------------------------------------------------------------------
// Writer Tests
// ---------------------------------------------------------------------------

static void
test_writer_empty(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w), "empty: no error");
    test_check(axl_string_len(s) == 0, "empty: zero output");
    axl_string_free(s);
}

static void
test_writer_self_closing(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_start_element(&w, "foo");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w), "self-closing: no error");
    test_check(str_equals(s, "<foo/>"), "self-closing: <foo/>");
    axl_string_free(s);
}

static void
test_writer_text(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_start_element(&w, "foo");
    axl_xml_writer_text(&w, "hello");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w), "text: no error");
    test_check(str_equals(s, "<foo>hello</foo>"), "text: <foo>hello</foo>");
    axl_string_free(s);
}

static void
test_writer_attribute(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_start_element(&w, "foo");
    axl_xml_writer_attribute(&w, "bar", "baz");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w), "attr: no error");
    test_check(str_equals(s, "<foo bar=\"baz\"/>"), "attr: <foo bar=\"baz\"/>");
    axl_string_free(s);
}

static void
test_writer_multi_attributes(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_start_element(&w, "foo");
    axl_xml_writer_attribute(&w, "a", "1");
    axl_xml_writer_attribute(&w, "b", "2");
    axl_xml_writer_attribute(&w, "c", "3");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w), "multi-attr: no error");
    test_check(str_equals(s, "<foo a=\"1\" b=\"2\" c=\"3\"/>"),
               "multi-attr: order preserved");
    axl_string_free(s);
}

static void
test_writer_nested(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_start_element(&w, "a");
    axl_xml_writer_start_element(&w, "b");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w), "nested: no error");
    test_check(str_equals(s, "<a><b/></a>"), "nested: <a><b/></a>");
    axl_string_free(s);
}

static void
test_writer_pretty(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_INDENT(2));
    axl_xml_writer_start_element(&w, "a");
    axl_xml_writer_start_element(&w, "b");
    axl_xml_writer_text(&w, "x");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    /* Pretty: top-level <a> on its own line, <b> indented 2 sp;
       <b>x</b> kept on one line because text is leaf content. */
    test_check(!axl_xml_writer_error(&w), "pretty: no error");
    test_check(str_equals(s, "<a>\n  <b>x</b>\n</a>\n"),
               "pretty: indented + newlines");
    axl_string_free(s);
}

static void
test_writer_text_escape(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_start_element(&w, "x");
    axl_xml_writer_text(&w, "a<b>c&d");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w), "text-escape: no error");
    test_check(str_equals(s, "<x>a&lt;b&gt;c&amp;d</x>"),
               "text-escape: <>& escaped");
    axl_string_free(s);
}

static void
test_writer_text_quotes_pass_through(void)
{
    /* XML spec only mandates escaping `<` and `&` in body text;
       `>` is conventional, but `"` and `'` are body-legal and we
       intentionally pass them through. Lock that in — used by
       WebDAV PROPFIND's displayname emit on filenames containing
       quotes. */
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_start_element(&w, "x");
    axl_xml_writer_text(&w, "a\"b'c");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w), "text-quotes: no error");
    test_check(str_equals(s, "<x>a\"b'c</x>"),
               "text-quotes: \" and ' pass through unescaped");
    axl_string_free(s);
}

static void
test_writer_attr_escape(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_start_element(&w, "x");
    axl_xml_writer_attribute(&w, "k", "a&b<c\"d");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w), "attr-escape: no error");
    test_check(str_equals(s, "<x k=\"a&amp;b&lt;c&quot;d\"/>"),
               "attr-escape: &<\" escaped");
    axl_string_free(s);
}

static void
test_writer_prologue(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_prologue(&w);
    axl_xml_writer_start_element(&w, "root");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w), "prologue: no error");
    test_check(str_equals(s,
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?><root/>"),
        "prologue: declaration emitted");
    axl_string_free(s);
}

static void
test_writer_doctype(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_doctype(&w, "DellDiag", "DellDiag.dtd");
    axl_xml_writer_start_element(&w, "DellDiag");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w), "doctype: no error");
    test_check(str_equals(s,
        "<!DOCTYPE DellDiag SYSTEM \"DellDiag.dtd\"><DellDiag/>"),
        "doctype: with DTD URI");
    axl_string_free(s);
}

static void
test_writer_doctype_bare(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_doctype(&w, "root", NULL);
    axl_xml_writer_start_element(&w, "root");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w), "doctype-bare: no error");
    test_check(str_equals(s, "<!DOCTYPE root><root/>"),
               "doctype-bare: no DTD URI");
    axl_string_free(s);
}

static void
test_writer_textn(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_start_element(&w, "x");
    /* Pass a bigger buffer; only the first 5 chars matter. */
    axl_xml_writer_textn(&w, "abcdefghij", 5);
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w), "textn: no error");
    test_check(str_equals(s, "<x>abcde</x>"),
               "textn: honors explicit length");
    axl_string_free(s);
}

static void
test_writer_mixed_content(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_start_element(&w, "p");
    axl_xml_writer_text(&w, "hello ");
    axl_xml_writer_start_element(&w, "b");
    axl_xml_writer_text(&w, "world");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_text(&w, "!");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w), "mixed: no error");
    test_check(str_equals(s, "<p>hello <b>world</b>!</p>"),
               "mixed: text + child + text");
    axl_string_free(s);
}

static void
test_writer_close_without_start(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(axl_xml_writer_error(&w),
               "close-without-start: sets sticky error");
    axl_string_free(s);
}

static void
test_writer_attribute_outside_start_tag(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_start_element(&w, "a");
    axl_xml_writer_text(&w, "x");          /* closes start tag */
    axl_xml_writer_attribute(&w, "k", "v"); /* INVALID — too late */
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(axl_xml_writer_error(&w),
               "attr-after-content: sets sticky error");
    axl_string_free(s);
}

static void
test_writer_prologue_late(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_start_element(&w, "a");
    axl_xml_writer_prologue(&w);  /* INVALID — must precede elements */
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(axl_xml_writer_error(&w),
               "prologue-after-element: sets sticky error");
    axl_string_free(s);
}

static void
test_writer_doctype_late(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_start_element(&w, "a");
    axl_xml_writer_doctype(&w, "x", NULL);  /* INVALID — must precede elements */
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(axl_xml_writer_error(&w),
               "doctype-after-element: sets sticky error");
    axl_string_free(s);
}

static void
test_writer_unclosed_at_finish(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_start_element(&w, "a");
    axl_xml_writer_finish(&w);  /* never closed <a> */
    test_check(axl_xml_writer_error(&w),
               "unclosed-at-finish: sets sticky error");
    axl_string_free(s);
}

static void
test_writer_pretty_deep(void)
{
    /* 3-level pretty nesting locks the indent escalation. */
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_INDENT(2));
    axl_xml_writer_start_element(&w, "a");
    axl_xml_writer_start_element(&w, "b");
    axl_xml_writer_start_element(&w, "c");
    axl_xml_writer_text(&w, "x");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_end_element(&w);
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w), "pretty-deep: no error");
    test_check(str_equals(s,
        "<a>\n  <b>\n    <c>x</c>\n  </b>\n</a>\n"),
        "pretty-deep: 3 levels, 2-space step");
    axl_string_free(s);
}

static void
test_writer_text_empty(void)
{
    /* text("") is a documented no-op; element still self-closes. */
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_start_element(&w, "x");
    axl_xml_writer_text(&w, "");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w), "text-empty: no error");
    test_check(str_equals(s, "<x/>"), "text-empty: still self-closes");
    axl_string_free(s);
}

static void
test_writer_attr_empty_name(void)
{
    /* Empty attribute name is rejected with sticky error. */
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_start_element(&w, "x");
    axl_xml_writer_attribute(&w, "", "value");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(axl_xml_writer_error(&w),
               "attr-empty-name: sets sticky error");
    axl_string_free(s);
}

static void
test_writer_prologue_plus_doctype(void)
{
    /* Prologue then doctype, in either order before any element. */
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_prologue(&w);
    axl_xml_writer_doctype(&w, "root", "root.dtd");
    axl_xml_writer_start_element(&w, "root");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w), "prologue+doctype: no error");
    test_check(str_equals(s,
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>"
        "<!DOCTYPE root SYSTEM \"root.dtd\"><root/>"),
        "prologue+doctype: both emitted in order");
    axl_string_free(s);
}

static void
test_writer_max_depth(void)
{
    /* Push exactly AXL_XML_WRITER_MAX_DEPTH elements (allowed), then
       one more (must fail). Then close one — the failed extra push
       should leave us at the cap and the sticky error set. */
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    for (int i = 0; i < AXL_XML_WRITER_MAX_DEPTH; i++) {
        axl_xml_writer_start_element(&w, "d");
    }
    test_check(!axl_xml_writer_error(&w),
               "max-depth: at-cap OK");
    axl_xml_writer_start_element(&w, "overflow");
    test_check(axl_xml_writer_error(&w),
               "max-depth: over-cap sets sticky error");
    /* axl_xml_writer_finish is the ONLY thing that releases the strdup'd
       element-name stack, error path included — walking away from a writer
       with 64 names on it leaked all 64 (caught by the teardown leak gate,
       test/integration/common-test.sh). Nothing about the sticky error
       excuses skipping it. */
    axl_xml_writer_finish(&w);
    axl_string_free(s);
}

static void
test_writer_propfind_shape(void)
{
    /* Round-trips the exact WebDAV PROPFIND envelope we hand-roll
       today, demonstrating the writer would be a drop-in for
       emit_entry. */
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_start_element(&w, "D:multistatus");
    axl_xml_writer_attribute(&w, "xmlns:D", "DAV:");
    axl_xml_writer_start_element(&w, "D:response");
    axl_xml_writer_start_element(&w, "D:href");
    axl_xml_writer_text(&w, "/dav/foo");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_end_element(&w);
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w), "propfind: no error");
    test_check(str_equals(s,
        "<D:multistatus xmlns:D=\"DAV:\">"
        "<D:response><D:href>/dav/foo</D:href></D:response>"
        "</D:multistatus>"),
        "propfind: WebDAV envelope round-trips");
    axl_string_free(s);
}

// ---------------------------------------------------------------------------
// Reader Tests
// ---------------------------------------------------------------------------

/* Convenience: open reader on a NUL-terminated literal. */
static AxlXmlReader *
reader_from(const char *xml)
{
    size_t n = 0;
    while (xml[n] != '\0') {
        n++;
    }
    return axl_xml_reader_new(xml, n);
}

/* token_eq: returns true if the token's name slice equals the
   NUL-terminated literal. */
static bool
name_eq(const AxlXmlToken *tok, const char *expected)
{
    if (tok->name == NULL || expected == NULL) {
        return false;
    }
    size_t i;
    for (i = 0; i < tok->name_len; i++) {
        if (expected[i] == '\0' || tok->name[i] != expected[i]) {
            return false;
        }
    }
    return expected[i] == '\0';
}

/* text_eq: returns true if the token's text slice equals the
   NUL-terminated literal. */
static bool
text_eq(const AxlXmlToken *tok, const char *expected)
{
    if (tok->text == NULL || expected == NULL) {
        return false;
    }
    size_t i;
    for (i = 0; i < tok->text_len; i++) {
        if (expected[i] == '\0' || tok->text[i] != expected[i]) {
            return false;
        }
    }
    return expected[i] == '\0';
}

static void
test_reader_self_closing(void)
{
    AxlXmlReader *r = reader_from("<foo/>");
    AxlXmlToken   t;
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_START_ELEMENT &&
               name_eq(&t, "foo"),
               "reader-self: START foo");
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_END_ELEMENT &&
               name_eq(&t, "foo"),
               "reader-self: END foo");
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_END_DOCUMENT,
               "reader-self: END_DOCUMENT");
    test_check(!axl_xml_reader_next(r, &t),
               "reader-self: post-EOF false");
    test_check(!axl_xml_reader_error(r, NULL, NULL, NULL),
               "reader-self: clean EOF no error");
    axl_xml_reader_free(r);
}

static void
test_reader_open_close(void)
{
    AxlXmlReader *r = reader_from("<foo></foo>");
    AxlXmlToken   t;
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_START_ELEMENT &&
               name_eq(&t, "foo"),
               "reader-open-close: START foo");
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_END_ELEMENT &&
               name_eq(&t, "foo"),
               "reader-open-close: END foo");
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_END_DOCUMENT,
               "reader-open-close: END_DOCUMENT");
    axl_xml_reader_free(r);
}

static void
test_reader_text(void)
{
    AxlXmlReader *r = reader_from("<foo>hello</foo>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);  /* START */
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_TEXT &&
               text_eq(&t, "hello") && !t.is_cdata,
               "reader-text: TEXT hello");
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_END_ELEMENT,
               "reader-text: END");
    axl_xml_reader_free(r);
}

static void
test_reader_attribute(void)
{
    AxlXmlReader *r = reader_from("<foo k=\"v\"/>");
    AxlXmlToken   t;
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_START_ELEMENT,
               "reader-attr: START");
    const char *v = axl_xml_reader_attr(r, "k");
    test_check(v != NULL && axl_strcmp(v, "v") == 0,
               "reader-attr: k=v");
    test_check(axl_xml_reader_attr(r, "missing") == NULL,
               "reader-attr: missing returns NULL");
    axl_xml_reader_free(r);
}

static void
test_reader_multi_attributes(void)
{
    AxlXmlReader *r = reader_from("<foo a=\"1\" b=\"2\" c=\"3\"/>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);
    const char *a = axl_xml_reader_attr(r, "a");
    const char *b = axl_xml_reader_attr(r, "b");
    const char *c = axl_xml_reader_attr(r, "c");
    test_check(a != NULL && axl_strcmp(a, "1") == 0,
               "reader-multi-attr: a");
    test_check(b != NULL && axl_strcmp(b, "2") == 0,
               "reader-multi-attr: b");
    test_check(c != NULL && axl_strcmp(c, "3") == 0,
               "reader-multi-attr: c");
    axl_xml_reader_free(r);
}

static void
test_reader_nested(void)
{
    AxlXmlReader *r = reader_from("<a><b/></a>");
    AxlXmlToken   t;
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_START_ELEMENT &&
               name_eq(&t, "a"), "reader-nested: START a");
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_START_ELEMENT &&
               name_eq(&t, "b"), "reader-nested: START b");
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_END_ELEMENT &&
               name_eq(&t, "b"), "reader-nested: END b");
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_END_ELEMENT &&
               name_eq(&t, "a"), "reader-nested: END a");
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_END_DOCUMENT,
               "reader-nested: END_DOCUMENT");
    axl_xml_reader_free(r);
}

static void
test_reader_mixed_content(void)
{
    /* Pattern: text, child element, text. */
    AxlXmlReader *r = reader_from("<p>x<b>y</b>z</p>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);  /* START p */
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_TEXT && text_eq(&t, "x"),
               "reader-mixed: TEXT x");
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_START_ELEMENT &&
               name_eq(&t, "b"), "reader-mixed: START b");
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_TEXT && text_eq(&t, "y"),
               "reader-mixed: TEXT y");
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_END_ELEMENT &&
               name_eq(&t, "b"), "reader-mixed: END b");
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_TEXT && text_eq(&t, "z"),
               "reader-mixed: TEXT z");
    axl_xml_reader_free(r);
}

static void
test_reader_named_entities(void)
{
    AxlXmlReader *r = reader_from("<x>a&amp;b&lt;c&gt;d&quot;e&apos;f</x>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);  /* START */
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_TEXT &&
               text_eq(&t, "a&b<c>d\"e'f"),
               "reader-entities: 5 named decoded");
    axl_xml_reader_free(r);
}

static void
test_reader_numeric_entities(void)
{
    AxlXmlReader *r = reader_from("<x>&#65;&#x42;</x>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);  /* START */
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_TEXT &&
               text_eq(&t, "AB"),
               "reader-numeric-entities: &#65;&#x42; → AB");
    axl_xml_reader_free(r);
}

/* The 2-, 3- and 4-byte arms of the character-reference encoder. Only the
   1-byte arm (&#65;) had coverage, so a botched encode above U+007F would have
   gone unnoticed by the whole binary. Written as byte arrays rather than
   escaped literals so the assertion pins the exact wire bytes. */
static void
test_reader_multibyte_entities(void)
{
    static const char expect[] = {
        (char)0xC3, (char)0xA9,                                     /* U+00E9  */
        (char)0xE2, (char)0x82, (char)0xAC,                         /* U+20AC  */
        (char)0xF0, (char)0x9F, (char)0x98, (char)0x80,             /* U+1F600 */
        '\0'
    };
    AxlXmlReader *r = reader_from("<x>&#xE9;&#x20AC;&#x1F600;</x>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);  /* START */
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_TEXT &&
               t.text_len == sizeof(expect) - 1 &&
               text_eq(&t, expect),
               "reader-multibyte-entities: 2/3/4-byte references encode exactly");
    axl_xml_reader_free(r);
}

static void
test_reader_attr_entity(void)
{
    AxlXmlReader *r = reader_from("<x k=\"a&amp;b&lt;c\"/>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);
    const char *v = axl_xml_reader_attr(r, "k");
    test_check(v != NULL && axl_strcmp(v, "a&b<c") == 0,
               "reader-attr-entity: decoded");
    axl_xml_reader_free(r);
}

static void
test_reader_comment_skip(void)
{
    AxlXmlReader *r = reader_from("<!-- ignore me --><x/>");
    AxlXmlToken   t;
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_START_ELEMENT &&
               name_eq(&t, "x"),
               "reader-comment: skipped, START x");
    axl_xml_reader_free(r);
}

static void
test_reader_pi_skip(void)
{
    AxlXmlReader *r = reader_from(
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?><x/>");
    AxlXmlToken   t;
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_START_ELEMENT &&
               name_eq(&t, "x"),
               "reader-pi: XML decl skipped");
    axl_xml_reader_free(r);
}

static void
test_reader_doctype_skip(void)
{
    AxlXmlReader *r = reader_from(
        "<!DOCTYPE foo SYSTEM \"foo.dtd\"><x/>");
    AxlXmlToken   t;
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_START_ELEMENT &&
               name_eq(&t, "x"),
               "reader-doctype: skipped");
    axl_xml_reader_free(r);
}

static void
test_reader_cdata(void)
{
    AxlXmlReader *r = reader_from("<x><![CDATA[a<b&c]]></x>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);  /* START */
    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_TEXT &&
               text_eq(&t, "a<b&c") && t.is_cdata,
               "reader-cdata: passthrough with is_cdata");
    axl_xml_reader_free(r);
}

static void
test_reader_tag_mismatch(void)
{
    AxlXmlReader *r = reader_from("<a></b>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);  /* START a */
    test_check(!axl_xml_reader_next(r, &t),
               "reader-mismatch: next returns false");
    test_check(axl_xml_reader_error(r, NULL, NULL, NULL),
               "reader-mismatch: error flagged");
    axl_xml_reader_free(r);
}

static void
test_reader_unclosed(void)
{
    AxlXmlReader *r = reader_from("<a>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);  /* START a */
    test_check(!axl_xml_reader_next(r, &t),
               "reader-unclosed: next returns false at EOF");
    test_check(axl_xml_reader_error(r, NULL, NULL, NULL),
               "reader-unclosed: error flagged");
    axl_xml_reader_free(r);
}

static void
test_reader_unknown_entity(void)
{
    AxlXmlReader *r = reader_from("<x>&bogus;</x>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);  /* START */
    test_check(!axl_xml_reader_next(r, &t),
               "reader-unknown-entity: TEXT fails");
    test_check(axl_xml_reader_error(r, NULL, NULL, NULL),
               "reader-unknown-entity: error flagged");
    axl_xml_reader_free(r);
}

static void
test_reader_multiple_roots(void)
{
    AxlXmlReader *r = reader_from("<a/><b/>");
    AxlXmlToken   t;
    /* First root <a/> emits cleanly. */
    axl_xml_reader_next(r, &t);  /* START a */
    axl_xml_reader_next(r, &t);  /* END a */
    /* Second root must be rejected. */
    test_check(!axl_xml_reader_next(r, &t),
               "reader-multi-root: refused");
    test_check(axl_xml_reader_error(r, NULL, NULL, NULL),
               "reader-multi-root: error flagged");
    axl_xml_reader_free(r);
}

static void
test_reader_error_position(void)
{
    AxlXmlReader *r = reader_from("<a>\n<b></c>");
    AxlXmlToken   t;
    while (axl_xml_reader_next(r, &t)) {
        /* drain until error */
    }
    uint32_t    line = 0, col = 0;
    const char *msg  = NULL;
    test_check(axl_xml_reader_error(r, &line, &col, &msg),
               "reader-pos: error flagged");
    test_check(line == 2,
               "reader-pos: line 2 (1-based)");
    test_check(msg != NULL && msg[0] != '\0',
               "reader-pos: message non-empty");
    axl_xml_reader_free(r);
}

static void
test_reader_forbidden_nul(void)
{
    /* &#0; must be rejected (XML 1.0 §4.1; would corrupt C-string
       views of the decoded text). */
    AxlXmlReader *r = reader_from("<x>&#0;</x>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);  /* START */
    test_check(!axl_xml_reader_next(r, &t),
               "reader-nul-entity: next fails");
    test_check(axl_xml_reader_error(r, NULL, NULL, NULL),
               "reader-nul-entity: error flagged");
    axl_xml_reader_free(r);
}

static void
test_reader_forbidden_surrogate(void)
{
    /* &#xD800; must be rejected (UTF-16 surrogate; would produce
       invalid UTF-8 in the scratch buffer). */
    AxlXmlReader *r = reader_from("<x>&#xD800;</x>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);  /* START */
    test_check(!axl_xml_reader_next(r, &t),
               "reader-surrogate-entity: next fails");
    test_check(axl_xml_reader_error(r, NULL, NULL, NULL),
               "reader-surrogate-entity: error flagged");
    axl_xml_reader_free(r);
}

static void
test_reader_empty_buffer(void)
{
    /* Empty buffer → "no root element" error on first next(). */
    AxlXmlReader *r = axl_xml_reader_new("", 0);
    AxlXmlToken   t;
    test_check(!axl_xml_reader_next(r, &t),
               "reader-empty: next fails");
    test_check(axl_xml_reader_error(r, NULL, NULL, NULL),
               "reader-empty: error flagged");
    axl_xml_reader_free(r);
}

static void
test_reader_local_name_unprefixed(void)
{
    AxlXmlReader *r = reader_from("<foo/>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);  /* START foo */
    size_t llen = 0;
    const char *loc = axl_xml_token_local_name(&t, &llen);
    test_check(llen == 3 && loc != NULL && loc[0] == 'f' && loc[1] == 'o' && loc[2] == 'o',
               "local_name: unprefixed returns full name");
    test_check(axl_xml_token_local_name_eq(&t, "foo"),
               "local_name_eq: unprefixed match");
    test_check(!axl_xml_token_local_name_eq(&t, "bar"),
               "local_name_eq: unprefixed mismatch");
    axl_xml_reader_free(r);
}

static void
test_reader_local_name_prefixed(void)
{
    AxlXmlReader *r = reader_from("<D:response/>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);  /* START D:response */
    size_t llen = 0;
    const char *loc = axl_xml_token_local_name(&t, &llen);
    test_check(llen == 8,
               "local_name: prefixed length is post-colon (response = 8)");
    test_check(loc != NULL && loc[0] == 'r' && axl_strncmp(loc, "response", 8) == 0,
               "local_name: prefixed pointer skips past colon");
    test_check(axl_xml_token_local_name_eq(&t, "response"),
               "local_name_eq: prefixed match");
    test_check(!axl_xml_token_local_name_eq(&t, "D:response"),
               "local_name_eq: full qname not matched");
    axl_xml_reader_free(r);
}

static void
test_reader_local_name_end_tag(void)
{
    /* Local-name helpers must work on END_ELEMENT tokens too —
       the WebDAV client matches both opens and closes. */
    AxlXmlReader *r = reader_from("<D:href>x</D:href>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);  /* START D:href */
    axl_xml_reader_next(r, &t);  /* TEXT x */
    axl_xml_reader_next(r, &t);  /* END D:href */
    test_check(t.type == AXL_XML_TOKEN_END_ELEMENT,
               "local_name: END token ready");
    test_check(axl_xml_token_local_name_eq(&t, "href"),
               "local_name_eq: END token matches local part");
    axl_xml_reader_free(r);
}

static void
test_reader_local_name_text_token(void)
{
    /* TEXT / END_DOCUMENT have no name — _eq must return false. */
    AxlXmlReader *r = reader_from("<x>hello</x>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);  /* START */
    axl_xml_reader_next(r, &t);  /* TEXT */
    test_check(t.type == AXL_XML_TOKEN_TEXT,
               "local_name: TEXT token ready");
    test_check(!axl_xml_token_local_name_eq(&t, "anything"),
               "local_name_eq: TEXT never matches");
    axl_xml_reader_free(r);
}

/* ns_uri match: token's ns_uri slice equals NUL-terminated literal. */
static bool
ns_eq(const AxlXmlToken *tok, const char *want)
{
    if (tok->ns_uri == NULL || want == NULL) {
        return false;
    }
    size_t i;
    for (i = 0; i < tok->ns_uri_len; i++) {
        if (want[i] == '\0' || tok->ns_uri[i] != want[i]) {
            return false;
        }
    }
    return want[i] == '\0';
}

static void
test_reader_ns_prefix_binding(void)
{
    AxlXmlReader *r = reader_from("<x:foo xmlns:x=\"http://example.com/\"/>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);
    test_check(t.type == AXL_XML_TOKEN_START_ELEMENT &&
               ns_eq(&t, "http://example.com/"),
               "ns: prefix-bound element resolves to declared URI");
    axl_xml_reader_free(r);
}

static void
test_reader_ns_default_binding(void)
{
    AxlXmlReader *r = reader_from("<foo xmlns=\"DAV:\"/>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);
    test_check(t.type == AXL_XML_TOKEN_START_ELEMENT &&
               ns_eq(&t, "DAV:"),
               "ns: default-binding element resolves to declared URI");
    axl_xml_reader_free(r);
}

static void
test_reader_ns_inheritance(void)
{
    /* Child inherits parent's default ns binding. */
    AxlXmlReader *r = reader_from("<a xmlns=\"A:\"><b/></a>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);  /* START a */
    test_check(ns_eq(&t, "A:"), "ns: parent has its declared ns");
    axl_xml_reader_next(r, &t);  /* START b */
    test_check(t.type == AXL_XML_TOKEN_START_ELEMENT &&
               ns_eq(&t, "A:"),
               "ns: child inherits parent's default ns");
    axl_xml_reader_free(r);
}

static void
test_reader_ns_shadowing(void)
{
    /* Inner element re-declares default ns → shadows parent. */
    AxlXmlReader *r = reader_from(
        "<a xmlns=\"A:\"><b xmlns=\"B:\"/></a>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);  /* START a */
    test_check(ns_eq(&t, "A:"), "ns: outer is A:");
    axl_xml_reader_next(r, &t);  /* START b */
    test_check(ns_eq(&t, "B:"), "ns: inner shadows with B:");
    axl_xml_reader_free(r);
}

static void
test_reader_ns_pop_on_close(void)
{
    /* After the inner element closes, a sibling sees the outer's ns
       again — bindings declared by the inner are popped. */
    AxlXmlReader *r = reader_from(
        "<a xmlns=\"A:\"><b xmlns=\"B:\"/><c/></a>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);  /* START a */
    axl_xml_reader_next(r, &t);  /* START b */
    axl_xml_reader_next(r, &t);  /* END b */
    axl_xml_reader_next(r, &t);  /* START c */
    test_check(t.type == AXL_XML_TOKEN_START_ELEMENT &&
               name_eq(&t, "c") && ns_eq(&t, "A:"),
               "ns: sibling re-resolves to outer's ns after inner closes");
    axl_xml_reader_free(r);
}

static void
test_reader_ns_unbound(void)
{
    /* No xmlns in scope → ns_uri is NULL. */
    AxlXmlReader *r = reader_from("<foo/>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);
    test_check(t.type == AXL_XML_TOKEN_START_ELEMENT &&
               t.ns_uri == NULL && t.ns_uri_len == 0,
               "ns: unbound element has NULL ns_uri");
    axl_xml_reader_free(r);
}

static void
test_reader_ns_end_token(void)
{
    /* END token gets the same resolved ns as its START. */
    AxlXmlReader *r = reader_from(
        "<D:href xmlns:D=\"DAV:\">x</D:href>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);  /* START */
    axl_xml_reader_next(r, &t);  /* TEXT */
    axl_xml_reader_next(r, &t);  /* END */
    test_check(t.type == AXL_XML_TOKEN_END_ELEMENT && ns_eq(&t, "DAV:"),
               "ns: END token carries the same resolved URI");
    axl_xml_reader_free(r);
}

static void
test_reader_ns_undeclare_default(void)
{
    /* Namespaces 1.0 errata: `xmlns=""` undeclares the default ns.
       The inner element must resolve to NULL ns_uri, NOT to an
       empty-string URI (which would mislead consumers into thinking
       there's a "real" namespace with no URI). */
    AxlXmlReader *r = reader_from(
        "<a xmlns=\"A:\"><b xmlns=\"\"/></a>");
    AxlXmlToken   t;
    axl_xml_reader_next(r, &t);  /* START a */
    test_check(ns_eq(&t, "A:"), "ns-undeclare: outer is A:");
    axl_xml_reader_next(r, &t);  /* START b */
    test_check(t.type == AXL_XML_TOKEN_START_ELEMENT &&
               t.ns_uri == NULL && t.ns_uri_len == 0,
               "ns-undeclare: inner with xmlns=\"\" is NULL");
    axl_xml_reader_free(r);
}

static void
test_reader_ns_propfind_envelope(void)
{
    /* Full WebDAV PROPFIND envelope: D: prefix bound at the root,
       every nested element resolves to "DAV:" — locks down the
       motivating use case. */
    const char *xml =
        "<D:multistatus xmlns:D=\"DAV:\">"
        "<D:response><D:href>/x</D:href></D:response>"
        "</D:multistatus>";
    AxlXmlReader *r = reader_from(xml);
    AxlXmlToken   t;
    while (axl_xml_reader_next(r, &t)) {
        if (t.type == AXL_XML_TOKEN_START_ELEMENT ||
            t.type == AXL_XML_TOKEN_END_ELEMENT)
        {
            test_check(ns_eq(&t, "DAV:"),
                       "ns: propfind envelope element in DAV: ns");
        }
    }
    axl_xml_reader_free(r);
}

static void
test_reader_propfind_roundtrip(void)
{
    /* Round-trip the WebDAV PROPFIND envelope we tested in the
       writer suite. Demonstrates the reader handles the full
       D:multistatus / D:response / D:href shape and qname
       namespace prefixes. */
    const char *xml =
        "<D:multistatus xmlns:D=\"DAV:\">"
        "<D:response><D:href>/dav/foo</D:href></D:response>"
        "</D:multistatus>";
    AxlXmlReader *r = reader_from(xml);
    AxlXmlToken   t;

    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_START_ELEMENT &&
               name_eq(&t, "D:multistatus"),
               "propfind-rt: START D:multistatus");
    test_check(axl_strcmp(axl_xml_reader_attr(r, "xmlns:D"), "DAV:") == 0,
               "propfind-rt: xmlns:D=DAV:");

    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_START_ELEMENT &&
               name_eq(&t, "D:response"),
               "propfind-rt: START D:response");

    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_START_ELEMENT &&
               name_eq(&t, "D:href"),
               "propfind-rt: START D:href");

    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_TEXT &&
               text_eq(&t, "/dav/foo"),
               "propfind-rt: href text");

    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_END_ELEMENT &&
               name_eq(&t, "D:href"),
               "propfind-rt: END D:href");

    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_END_ELEMENT &&
               name_eq(&t, "D:response"),
               "propfind-rt: END D:response");

    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_END_ELEMENT &&
               name_eq(&t, "D:multistatus"),
               "propfind-rt: END D:multistatus");

    test_check(axl_xml_reader_next(r, &t) &&
               t.type == AXL_XML_TOKEN_END_DOCUMENT,
               "propfind-rt: END_DOCUMENT");

    axl_xml_reader_free(r);
}

/* --- AxlXmlFlags: the alignment contract ------------------------------- */

/* The indent WIDTH is a parameter now; it was hardcoded at 2. Asserted as
   whole documents, not substrings: the newlines and leading spaces ARE the
   thing under test, and a substring match steps over exactly them. */
static void
test_writer_indent_width(void)
{
    struct { uint32_t n; const char *want; } row[] = {
        { 0, "<a>\n<b>x</b>\n</a>\n"     },
        { 1, "<a>\n <b>x</b>\n</a>\n"    },
        { 2, "<a>\n  <b>x</b>\n</a>\n"   },
        { 4, "<a>\n    <b>x</b>\n</a>\n" },
    };
    for (size_t i = 0; i < sizeof(row) / sizeof(row[0]); i++) {
        AxlString    *s = axl_string_new(NULL);
        AxlXmlWriter  w;
        axl_xml_writer_init(&w, s, axl_xml_indent(row[i].n));
        axl_xml_writer_start_element(&w, "a");
        axl_xml_writer_start_element(&w, "b");
        axl_xml_writer_text(&w, "x");
        axl_xml_writer_end_element(&w);
        axl_xml_writer_end_element(&w);
        axl_xml_writer_finish(&w);
        test_check(!axl_xml_writer_error(&w) && str_equals(s, row[i].want),
                   "xmlflags: the indent WIDTH is honoured, not hardcoded at 2");
        axl_string_free(s);
    }
}

/* AXL_XML_DEFAULT (zero) is compact, and INDENT(0) is NOT the same thing.
   That difference is the whole reason HAS_INDENT is a separate bit. */
static void
test_writer_default_is_compact(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_start_element(&w, "a");
    axl_xml_writer_start_element(&w, "b");
    axl_xml_writer_text(&w, "x");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w) && str_equals(s, "<a><b>x</b></a>"),
               "xmlflags: AXL_XML_DEFAULT is compact - no newline, no indent");
    axl_string_free(s);

    s = axl_string_new(NULL);
    axl_xml_writer_init(&w, s, AXL_XML_INDENT(0));
    axl_xml_writer_start_element(&w, "a");
    axl_xml_writer_start_element(&w, "b");
    axl_xml_writer_text(&w, "x");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w)
               && str_equals(s, "<a>\n<b>x</b>\n</a>\n"),
               "xmlflags: INDENT(0) means newlines with ZERO indent, which is "
               "why HAS_INDENT is a separate bit");
    axl_string_free(s);
}

/* The point of the realignment: the bit that used to mean "XML pretty" is
   JSON's ALLOW_COMMENTS, and XML must now REFUSE it rather than pretty-print. */
static void
test_writer_refuses_foreign_flags(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;

    axl_xml_writer_init(&w, s, (AxlXmlFlags)1 << 0);  /* AXL_JSON_ALLOW_COMMENTS */
    test_check(axl_xml_writer_error(&w),
               "xmlflags: a bit XML does not define is REFUSED, not ignored - "
               "bit 0 is JSON's ALLOW_COMMENTS and used to mean XML pretty");
    axl_string_free(s);

    s = axl_string_new(NULL);
    axl_xml_writer_init(&w, s, AXL_XML_INDENT(2) | ((AxlXmlFlags)1 << 12));
    test_check(axl_xml_writer_error(&w),
               "xmlflags: a foreign bit ALONGSIDE a valid one is refused too, "
               "so a partial request cannot half-apply");
    axl_string_free(s);
}

/* The alignment asserted as an identity rather than described in a comment:
   if these drift, handing one writer the other's indent stops being correct
   and becomes a silent trap again. */
static void
test_flags_agree_with_json(void)
{
    test_check(AXL_XML_INDENT(2) == AXL_JSON_INDENT(2)
               && AXL_XML_INDENT(7) == AXL_JSON_INDENT(7),
               "xmlflags: AXL_XML_INDENT is bit-for-bit AXL_JSON_INDENT, which "
               "is what makes cross-use correct instead of silent");
    test_check(AXL_XML_HAS_INDENT == AXL_JSON_HAS_INDENT
               && AXL_XML_INDENT_MASK == AXL_JSON_INDENT_MASK
               && AXL_XML_INDENT_MAX == AXL_JSON_INDENT_MAX,
               "xmlflags: and so are the presence bit, the width mask and the "
               "maximum");
    test_check((AXL_XML_KNOWN_MASK & 0x3FFu) == 0,
               "xmlflags: XML defines no bit in JSON's dialect range, so a "
               "dialect flag can never mean something here");
    test_check(AXL_XML_INDENT_OF(AXL_XML_INDENT(64)) == AXL_XML_INDENT_MAX
               && AXL_XML_INDENT_OF(axl_xml_indent(1000)) == AXL_XML_INDENT_MAX,
               "xmlflags: an over-large width CLAMPS; masking would wrap it to "
               "a SMALLER indent");
    uint32_t    side = 3;
    AxlXmlFlags once = axl_xml_indent(side++);
    test_check(side == 4 && once == AXL_XML_INDENT(3),
               "xmlflags: axl_xml_indent evaluates n exactly once");
}

// ---------------------------------------------------------------------------
// Round-trip support: attribute enumeration, raw slices, blank skipping,
// markup tokens, raw writer calls, streaming, axl_xml_reformat
// ---------------------------------------------------------------------------

/* Render every token a reader yields as one line of text, so a whole
   token sequence is pinned by ONE exact-string comparison:
     S:name[a=v,b=w]   start (DECODED attribute values, source order)
     E:name            end
     T:"text"          text (decoded); CDATA is T!"text"
     X:"body"          declaration      P:target:"data"   PI
     C:"body"          comment          Y:"body"          DOCTYPE
     D                 end of document
   followed by `!ERR l:c msg` if the reader stopped on an error. */
static void
dump_tokens(const char *xml, size_t len, AxlXmlFlags flags, AxlString *out)
{
    AxlXmlReader *r = axl_xml_reader_new_full(xml, len, flags);
    AxlXmlToken   t;

    axl_string_clear(out);
    while (r != NULL && axl_xml_reader_next(r, &t)) {
        if (axl_string_len(out) > 0) {
            axl_string_append_c(out, '|');
        }
        switch (t.type) {
        case AXL_XML_TOKEN_START_ELEMENT: {
            axl_string_append(out, "S:");
            axl_string_append_len(out, t.name, t.name_len);
            size_t n = axl_xml_reader_attr_count(r);
            if (n > 0) {
                axl_string_append_c(out, '[');
                for (size_t i = 0; i < n; i++) {
                    AxlXmlAttr a;
                    if (!axl_xml_reader_attr_at(r, i, &a)) {
                        axl_string_append(out, "?");
                        continue;
                    }
                    if (i > 0) {
                        axl_string_append_c(out, ',');
                    }
                    axl_string_append_len(out, a.name, a.name_len);
                    axl_string_append_c(out, '=');
                    axl_string_append_len(out, a.value, a.value_len);
                }
                axl_string_append_c(out, ']');
            }
            break;
        }
        case AXL_XML_TOKEN_END_ELEMENT:
            axl_string_append(out, "E:");
            axl_string_append_len(out, t.name, t.name_len);
            break;
        case AXL_XML_TOKEN_TEXT:
            axl_string_append(out, t.is_cdata ? "T!\"" : "T:\"");
            axl_string_append_len(out, t.text, t.text_len);
            axl_string_append_c(out, '"');
            break;
        case AXL_XML_TOKEN_DECLARATION:
        case AXL_XML_TOKEN_COMMENT:
        case AXL_XML_TOKEN_DOCTYPE:
            axl_string_append(out,
                t.type == AXL_XML_TOKEN_DECLARATION ? "X:\"" :
                t.type == AXL_XML_TOKEN_COMMENT     ? "C:\"" : "Y:\"");
            axl_string_append_len(out, t.text, t.text_len);
            axl_string_append_c(out, '"');
            break;
        case AXL_XML_TOKEN_PI:
            axl_string_append(out, "P:");
            axl_string_append_len(out, t.name, t.name_len);
            axl_string_append(out, ":\"");
            axl_string_append_len(out, t.text, t.text_len);
            axl_string_append_c(out, '"');
            break;
        case AXL_XML_TOKEN_END_DOCUMENT:
            axl_string_append(out, "D");
            break;
        }
    }
    uint32_t    line = 0;
    uint32_t    col  = 0;
    const char *msg  = NULL;
    if (r == NULL) {
        axl_string_append(out, "!NULL");
    } else if (axl_xml_reader_error(r, &line, &col, &msg)) {
        char tail[160];
        axl_snprintf(tail, sizeof(tail), "!ERR %u:%u %s",
                     (unsigned)line, (unsigned)col, msg);
        axl_string_append(out, tail);
    }
    axl_xml_reader_free(r);
}

static bool
slice_eq(const char *p, size_t n, const char *want)
{
    if (p == NULL || want == NULL) {
        return false;
    }
    return n == axl_strlen(want) && axl_strncmp(p, want, n) == 0;
}

static void
test_reader_attr_enumeration(void)
{
    const char   *xml = "<a z=\"1\" b='2' m=\"x&amp;&#65;\"/>";
    AxlXmlReader *r   = axl_xml_reader_new(xml, axl_strlen(xml));
    AxlXmlToken   t;
    AxlXmlAttr    a;

    test_check(axl_xml_reader_next(r, &t), "attr-enum: start");
    test_check(axl_xml_reader_attr_count(r) == 3, "attr-enum: count 3");
    test_check(axl_xml_reader_attr_at(r, 0, &a)
               && slice_eq(a.name, a.name_len, "z")
               && axl_strcmp(a.value, "1") == 0 && a.value_len == 1
               && slice_eq(a.raw, a.raw_len, "1"),
               "attr-enum: index 0 is the FIRST attribute in the source");
    test_check(axl_xml_reader_attr_at(r, 1, &a)
               && slice_eq(a.name, a.name_len, "b")
               && axl_strcmp(a.value, "2") == 0
               && slice_eq(a.raw, a.raw_len, "2"),
               "attr-enum: index 1, single-quoted, source order kept");
    test_check(axl_xml_reader_attr_at(r, 2, &a)
               && slice_eq(a.name, a.name_len, "m")
               && axl_strcmp(a.value, "x&A") == 0 && a.value_len == 3
               && slice_eq(a.raw, a.raw_len, "x&amp;&#65;"),
               "attr-enum: value DECODED, raw exactly as authored");
    a.name = "junk";
    test_check(!axl_xml_reader_attr_at(r, 3, &a) && a.name == NULL
               && a.raw == NULL && a.value == NULL,
               "attr-enum: out of range -> false and out zeroed");
    test_check(axl_xml_reader_next(r, &t) && t.type == AXL_XML_TOKEN_END_ELEMENT,
               "attr-enum: synthetic end");
    test_check(axl_xml_reader_attr_count(r) == 0
               && !axl_xml_reader_attr_at(r, 0, &a),
               "attr-enum: no attributes off a START_ELEMENT");
    test_check(axl_xml_reader_attr_count(NULL) == 0
               && !axl_xml_reader_attr_at(NULL, 0, &a),
               "attr-enum: NULL reader");
    axl_xml_reader_free(r);
}

static void
test_reader_raw_slices(void)
{
    const char   *xml = "<r k=\"v\"><a>x &amp; y\r\n  z</a><b/>"
                        "<c><![CDATA[<i>]]></c></r>";
    AxlXmlReader *r   = axl_xml_reader_new(xml, axl_strlen(xml));
    AxlXmlToken   t;
    const char   *start_raw = NULL;
    size_t        start_len = 0;

    test_check(axl_xml_reader_next(r, &t)
               && slice_eq(t.raw, t.raw_len, "<r k=\"v\">"),
               "raw: start tag, < through >");
    start_raw = t.raw;
    start_len = t.raw_len;
    test_check(axl_xml_reader_next(r, &t)
               && slice_eq(t.raw, t.raw_len, "<a>"), "raw: child start");
    test_check(axl_xml_reader_next(r, &t) && t.type == AXL_XML_TOKEN_TEXT
               && slice_eq(t.raw, t.raw_len, "x &amp; y\r\n  z")
               && axl_strcmp(t.text, "x & y\r\n  z") == 0,
               "raw: text keeps entity and CRLF as authored; text decoded");
    test_check(slice_eq(start_raw, start_len, "<r k=\"v\">"),
               "raw: a slice from an EARLIER token is still valid (input buffer)");
    test_check(axl_xml_reader_next(r, &t)
               && slice_eq(t.raw, t.raw_len, "</a>"), "raw: end tag");
    test_check(axl_xml_reader_next(r, &t)
               && slice_eq(t.raw, t.raw_len, "<b/>"),
               "raw: self-closing START holds the whole tag");
    test_check(axl_xml_reader_next(r, &t)
               && t.type == AXL_XML_TOKEN_END_ELEMENT
               && t.raw == NULL && t.raw_len == 0,
               "raw: synthetic END has none");
    test_check(axl_xml_reader_next(r, &t), "raw: <c>");
    test_check(axl_xml_reader_next(r, &t) && t.is_cdata
               && slice_eq(t.raw, t.raw_len, "<![CDATA[<i>]]>")
               && axl_strcmp(t.text, "<i>") == 0,
               "raw: CDATA raw is the whole section");
    axl_xml_reader_free(r);
}

static void
test_reader_skip_blanks(void)
{
    const char *xml =
        "<r>\n  <a> </a>\n  <b>x<!--c--> </b>\n"
        "  <c> <![CDATA[y]]></c>\n  <d><!--c--> <!--c--></d>\n"
        "  <e>\n    <!--c-->\n    <f/>\n  </e>\n</r>\n";
    AxlString *s = axl_string_new(NULL);

    dump_tokens(xml, axl_strlen(xml), AXL_XML_SKIP_BLANKS, s);
    test_check(axl_strcmp(axl_string_str(s),
        "S:r|S:a|T:\" \"|E:a|S:b|T:\"x\"|T:\" \"|E:b|"
        "S:c|T:\" \"|T!\"y\"|E:c|S:d|T:\" \"|E:d|"
        "S:e|S:f|E:f|E:e|E:r|D") == 0,
        "skip-blanks: layout dropped; a blank in an element with no child "
        "element is its value and kept");

    const char *mixed = "<r><b>x<i/> </b><c><i/> <![CDATA[y]]></c>"
                        "<g>&#32;<i/></g><h> <i/> </h></r>";
    dump_tokens(mixed, axl_strlen(mixed), AXL_XML_SKIP_BLANKS, s);
    test_check(axl_strcmp(axl_string_str(s),
        "S:r|S:b|T:\"x\"|S:i|E:i|T:\" \"|E:b|"
        "S:c|S:i|E:i|T:\" \"|T!\"y\"|E:c|"
        "S:g|T:\" \"|S:i|E:i|E:g|S:h|S:i|E:i|E:h|E:r|D") == 0,
        "skip-blanks: blanks in MIXED content (text or CDATA beside a "
        "child) kept; a referenced space is data; element-only dropped");

    const char *small = "<r>\n  <a>x</a>\n</r>";
    dump_tokens(small, axl_strlen(small), 0, s);
    test_check(axl_strcmp(axl_string_str(s),
        "S:r|T:\"\n  \"|S:a|T:\"x\"|E:a|T:\"\n\"|E:r|D") == 0,
        "skip-blanks: default reader still delivers the layout runs");
    axl_string_free(s);
}

static void
test_reader_report_markup(void)
{
    const char *xml =
        "<?xml version=\"1.0\"?>\n"
        "<!DOCTYPE r [<!ENTITY q \"]>\"> <!-- ] > -->]>\n"
        "<!--top--><r><?pi some data?><!-- in --></r>\n<!--tail-->";
    AxlString *s = axl_string_new(NULL);

    dump_tokens(xml, axl_strlen(xml),
                AXL_XML_REPORT_MARKUP | AXL_XML_SKIP_BLANKS, s);
    test_check(axl_strcmp(axl_string_str(s),
        "X:\"version=\"1.0\"\"|"
        "Y:\" r [<!ENTITY q \"]>\"> <!-- ] > -->]\"|"
        "C:\"top\"|S:r|P:pi:\"some data\"|C:\" in \"|E:r|C:\"tail\"|D") == 0,
        "markup: declaration, DOCTYPE (quoted > and ] skipped), PI and "
        "comments delivered with their bodies");

    dump_tokens(xml, axl_strlen(xml), 0, s);
    test_check(axl_strcmp(axl_string_str(s), "S:r|E:r|D") == 0,
        "markup: default reader still skips them all");

    AxlXmlReader *r = axl_xml_reader_new_full(xml, axl_strlen(xml),
                                              AXL_XML_REPORT_MARKUP);
    AxlXmlToken   t;
    test_check(axl_xml_reader_next(r, &t)
               && slice_eq(t.raw, t.raw_len, "<?xml version=\"1.0\"?>"),
               "markup: declaration raw is the whole construct");
    test_check(axl_xml_reader_next(r, &t) && t.type == AXL_XML_TOKEN_DOCTYPE
               && slice_eq(t.raw, t.raw_len,
                           "<!DOCTYPE r [<!ENTITY q \"]>\"> <!-- ] > -->]>"),
               "markup: DOCTYPE raw is the whole construct");
    axl_xml_reader_free(r);

    const char *sheet = "<?xml-stylesheet href=\"a\"?><r/>";
    dump_tokens(sheet, axl_strlen(sheet), AXL_XML_REPORT_MARKUP, s);
    test_check(axl_strcmp(axl_string_str(s),
        "P:xml-stylesheet:\"href=\"a\"\"|S:r|E:r|D") == 0,
        "markup: a target that only STARTS with xml is an ordinary PI");
    axl_string_free(s);
}

static void
test_reader_misplaced_declaration(void)
{
    AxlString  *s   = axl_string_new(NULL);
    const char *bad = "<!--c--><?xml version=\"1.0\"?><r/>";

    dump_tokens(bad, axl_strlen(bad), 0, s);
    test_check(axl_strcmp(axl_string_str(s),
        "!ERR 1:9 XML declaration not at the start of the document") == 0,
        "decl: after a comment is an error, located at its <");

    const char *late = "<r/>\n<?xml version=\"1.0\"?>";
    dump_tokens(late, axl_strlen(late), AXL_XML_REPORT_MARKUP, s);
    test_check(axl_strcmp(axl_string_str(s),
        "S:r|E:r!ERR 2:1 XML declaration not at the start of the document") == 0,
        "decl: after the root is an error");

    const char *ws = "\r\n <?xml version=\"1.0\"?><r/>";
    dump_tokens(ws, axl_strlen(ws), AXL_XML_REPORT_MARKUP, s);
    test_check(axl_strcmp(axl_string_str(s),
        "X:\"version=\"1.0\"\"|S:r|E:r|D") == 0,
        "decl: leading whitespace is tolerated (memory dumps)");
    axl_string_free(s);
}

static void
test_reader_bom_and_utf16(void)
{
    AxlString  *s   = axl_string_new(NULL);
    const char  bom[] = "\xEF\xBB\xBF<r>\xC3\xA9\x80</r>";
    dump_tokens(bom, sizeof(bom) - 1, 0, s);
    test_check(axl_strcmp(axl_string_str(s),
        "S:r|T:\"\xC3\xA9\x80\"|E:r|D") == 0,
        "bom: a UTF-8 BOM is skipped; high bytes (even invalid UTF-8) pass "
        "through byte-transparent");

    const char u16[] = "\xFF\xFE<\0r\0/\0>\0";
    dump_tokens(u16, sizeof(u16) - 1, 0, s);
    test_check(axl_strcmp(axl_string_str(s),
        "!ERR 1:1 UTF-16 input is not supported") == 0,
        "bom: UTF-16 is refused at 1:1");
    axl_string_free(s);
}

static void
test_reader_refuses_foreign_flags(void)
{
    AxlString *s = axl_string_new(NULL);
    dump_tokens("<r/>", 4, AXL_XML_INDENT(2), s);
    test_check(axl_strcmp(axl_string_str(s),
        "!ERR 1:1 unknown reader flag") == 0,
        "reader-flags: a writer indent handed to the reader is refused");
    test_check((AXL_XML_READER_KNOWN_MASK & AXL_XML_KNOWN_MASK) == 0,
        "reader-flags: the reader and writer vocabularies are disjoint");
    axl_string_free(s);
}

/* The reader flags sit at bits JSON reserves for them. If a JSON flag ever
   lands there, an XML reader flag reaching the JSON writer stops being a
   harmless no-op. */
static void
test_reader_flags_clear_of_json(void)
{
    const AxlJsonFlags json_all =
        AXL_JSON_ALLOW_COMMENTS | AXL_JSON_ALLOW_TRAILING_COMMA |
        AXL_JSON_ALLOW_UNQUOTED_KEYS | AXL_JSON_ALLOW_SINGLE_QUOTES |
        AXL_JSON_ALLOW_HEX | AXL_JSON_ALLOW_EXTRA_ESCAPES |
        AXL_JSON_ALLOW_PLUS_SIGN | AXL_JSON_ALLOW_LEADING_POINT |
        AXL_JSON_ALLOW_NAN_INF | AXL_JSON_ALLOW_EXTRA_WHITESPACE |
        AXL_JSON_UTF8_MASK | AXL_JSON_COMPACT | AXL_JSON_ENSURE_ASCII |
        AXL_JSON_ESCAPE_SLASH | AXL_JSON_EMBED | AXL_JSON_SORT_KEYS |
        AXL_JSON_HAS_INDENT | AXL_JSON_REJECT_DUPLICATES |
        AXL_JSON_EXTENDED | AXL_JSON_INDENT_MASK;
    /* AXL_XML_UTF8_STRICT is the one shared pattern, by design: it IS
       AXL_JSON_UTF8_STRICT (test_xml_utf8_strict_flag_shape). */
    test_check((AXL_XML_READER_KNOWN_MASK & ~AXL_XML_UTF8_STRICT & json_all)
               == 0,
        "reader-flags: no JSON flag overlaps the XML reader's own bits");
    const AxlXmlFlags reformat_only =
        AXL_XML_REFORMAT_LATIN1_OUT | AXL_XML_REFORMAT_KEEP_BLANKS |
        AXL_XML_REFORMAT_DROP_MARKUP;
    test_check((reformat_only & json_all) == 0 &&
               (reformat_only & AXL_XML_READER_KNOWN_MASK) == 0 &&
               (reformat_only & AXL_XML_KNOWN_MASK) == 0,
        "reformat-flags: the reformat-only bits overlap no JSON, reader or "
        "writer bit");
    test_check(AXL_XML_REFORMAT_KNOWN_MASK ==
               (AXL_XML_KNOWN_MASK | reformat_only | AXL_XML_UTF8_STRICT),
        "reformat-flags: reformat accepts the writer's bits, its own, and "
        "UTF8_STRICT");
}

static void
test_writer_raw_calls(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;

    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_start_elementn(&w, "abcXX", 3);
    axl_xml_writer_attribute_raw(&w, "keyXX", 3, "a &amp; \"q\"", 11);
    axl_xml_writer_attribute_raw(&w, "k2", 2, "x&lt;y", 6);
    axl_xml_writer_text_raw(&w, "x &amp; y\r\n  z<![CDATA[<i>]]>", 29);
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w), "raw-writer: no error");
    test_check(str_equals(s,
        "<abc key='a &amp; \"q\"' k2=\"x&lt;y\">"
        "x &amp; y\r\n  z<![CDATA[<i>]]></abc>"),
        "raw-writer: bytes verbatim, never re-escaped; quote chosen to fit");
    axl_string_free(s);

    s = axl_string_new(NULL);
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_start_element(&w, "a");
    axl_xml_writer_attribute_raw(&w, "k", 1, "both \" and '", 12);
    test_check(axl_xml_writer_error(&w),
        "raw-writer: a value holding BOTH quotes cannot be quoted -> error");
    axl_xml_writer_finish(&w);
    axl_string_free(s);

    s = axl_string_new(NULL);
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_text_raw(&w, "x", 1);
    test_check(axl_xml_writer_error(&w),
        "raw-writer: text outside any element -> error");
    axl_xml_writer_finish(&w);
    axl_string_free(s);
}

static void
test_writer_markup_raw(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;
    const char   *decl = "<?xml version=\"1.0\"?>";

    axl_xml_writer_init(&w, s, AXL_XML_INDENT(2));
    axl_xml_writer_markup_raw(&w, decl, axl_strlen(decl));
    axl_xml_writer_markup_raw(&w, "<!--c-->", 8);
    axl_xml_writer_start_element(&w, "r");
    axl_xml_writer_markup_raw(&w, "<?pi d?>", 8);
    axl_xml_writer_start_element(&w, "a");
    axl_xml_writer_text(&w, "x");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_end_element(&w);
    axl_xml_writer_markup_raw(&w, "<!--t-->", 8);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w), "markup-raw: no error");
    test_check(str_equals(s,
        "<?xml version=\"1.0\"?>\n<!--c-->\n<r>\n  <?pi d?>\n  <a>x</a>\n"
        "</r>\n<!--t-->\n"),
        "markup-raw: top-level constructs on their own lines, inner ones "
        "indented like children");
    axl_string_free(s);

    s = axl_string_new(NULL);
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_markup_raw(&w, decl, axl_strlen(decl));
    axl_xml_writer_prologue(&w);
    test_check(axl_xml_writer_error(&w),
        "markup-raw: a raw declaration counts as THE prologue");
    axl_xml_writer_finish(&w);
    axl_string_free(s);

    s = axl_string_new(NULL);
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_markup_raw(&w, "<!--c-->", 8);
    axl_xml_writer_markup_raw(&w, decl, axl_strlen(decl));
    test_check(axl_xml_writer_error(&w),
        "markup-raw: a declaration after other output is refused");
    axl_xml_writer_finish(&w);
    axl_string_free(s);

    s = axl_string_new(NULL);
    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_start_element(&w, "r");
    axl_xml_writer_markup_raw(&w, "<!DOCTYPE r>", 12);
    test_check(axl_xml_writer_error(&w),
        "markup-raw: a DOCTYPE inside the root is refused");
    axl_xml_writer_finish(&w);
    axl_string_free(s);
}

static void
test_writer_pretty_prologue_line(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;

    axl_xml_writer_init(&w, s, AXL_XML_INDENT(2));
    axl_xml_writer_prologue(&w);
    axl_xml_writer_doctype(&w, "r", NULL);
    axl_xml_writer_start_element(&w, "r");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(str_equals(s,
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<!DOCTYPE r>\n<r/>\n"),
        "pretty-prologue: declaration and DOCTYPE end their own lines");
    axl_string_free(s);
}

static void
test_writer_pretty_mixed_content(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;

    axl_xml_writer_init(&w, s, AXL_XML_INDENT(2));
    axl_xml_writer_start_element(&w, "p");
    axl_xml_writer_text(&w, "hi ");
    axl_xml_writer_start_element(&w, "b");
    axl_xml_writer_start_element(&w, "i");
    axl_xml_writer_text(&w, "x");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_end_element(&w);
    axl_xml_writer_text(&w, "!");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(str_equals(s, "<p>hi <b><i>x</i></b>!</p>\n"),
        "pretty-mixed: no layout once an element (or ancestor) has text");
    axl_string_free(s);

    s = axl_string_new(NULL);
    axl_xml_writer_init(&w, s, AXL_XML_INDENT(2));
    axl_xml_writer_start_element(&w, "r");
    axl_xml_writer_start_element(&w, "p");
    axl_xml_writer_set_inline(&w);
    axl_xml_writer_start_element(&w, "b");
    axl_xml_writer_text(&w, "x");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_text(&w, "tail");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_start_element(&w, "q");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(!axl_xml_writer_error(&w), "pretty-inline: no error");
    test_check(str_equals(s, "<r>\n  <p><b>x</b>tail</p>\n  <q/>\n</r>\n"),
        "pretty-inline: an inline element gets no layout inside; its "
        "siblings still do");
    axl_string_free(s);

    s = axl_string_new(NULL);
    axl_xml_writer_init(&w, s, AXL_XML_INDENT(2));
    axl_xml_writer_start_element(&w, "r");
    axl_xml_writer_text(&w, "x");
    axl_xml_writer_set_inline(&w);
    test_check(axl_xml_writer_error(&w),
        "pretty-inline: set_inline outside the start-tag window -> error");
    axl_xml_writer_finish(&w);
    axl_string_free(s);
}

static void
test_writer_escapes_whitespace_refs(void)
{
    AxlString    *s = axl_string_new(NULL);
    AxlXmlWriter  w;

    axl_xml_writer_init(&w, s, AXL_XML_DEFAULT);
    axl_xml_writer_start_element(&w, "e");
    axl_xml_writer_attribute(&w, "k", "a\tb\nc\rd");
    axl_xml_writer_text(&w, "x\r\ny");
    axl_xml_writer_end_element(&w);
    axl_xml_writer_finish(&w);
    test_check(str_equals(s,
        "<e k=\"a&#x9;b&#xA;c&#xD;d\">x&#xD;\ny</e>"),
        "escape: TAB/LF/CR in attributes and CR in text survive a "
        "conforming parser's normalization");
    axl_string_free(s);
}

/* Drain the writer's string after EVERY call, including inside the
   start-tag window, and the concatenation must be the undrained document. */
static void
test_writer_drain_between_calls(void)
{
    AxlString    *whole   = axl_string_new(NULL);
    AxlString    *chunk   = axl_string_new(NULL);
    AxlString    *joined  = axl_string_new(NULL);
    AxlXmlWriter  a;
    AxlXmlWriter  b;

#define BOTH(call_a, call_b)                                              \
    do {                                                                  \
        call_a;                                                           \
        call_b;                                                           \
        axl_string_append_len(joined, axl_string_str(chunk),              \
                              axl_string_len(chunk));                     \
        axl_string_clear(chunk);                                          \
    } while (0)

    axl_xml_writer_init(&a, whole, AXL_XML_INDENT(2));
    axl_xml_writer_init(&b, chunk, AXL_XML_INDENT(2));
    BOTH(axl_xml_writer_prologue(&a), axl_xml_writer_prologue(&b));
    BOTH(axl_xml_writer_start_element(&a, "r"),
         axl_xml_writer_start_element(&b, "r"));
    BOTH(axl_xml_writer_attribute(&a, "k", "v"),
         axl_xml_writer_attribute(&b, "k", "v"));
    BOTH(axl_xml_writer_start_element(&a, "e"),
         axl_xml_writer_start_element(&b, "e"));
    BOTH(axl_xml_writer_end_element(&a), axl_xml_writer_end_element(&b));
    BOTH(axl_xml_writer_start_element(&a, "t"),
         axl_xml_writer_start_element(&b, "t"));
    BOTH(axl_xml_writer_text(&a, "x<y"), axl_xml_writer_text(&b, "x<y"));
    BOTH(axl_xml_writer_end_element(&a), axl_xml_writer_end_element(&b));
    BOTH(axl_xml_writer_end_element(&a), axl_xml_writer_end_element(&b));
#undef BOTH
    axl_xml_writer_finish(&a);
    axl_xml_writer_finish(&b);
    test_check(!axl_xml_writer_error(&b), "drain: no error");
    test_check(str_equals(joined,
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<r k=\"v\">\n  <e/>\n"
        "  <t>x&lt;y</t>\n</r>\n"),
        "drain: the drained pieces join to the exact document");
    test_check(str_equals(whole, axl_string_str(joined)),
        "drain: identical to the writer that was never drained");
    axl_string_free(whole);
    axl_string_free(chunk);
    axl_string_free(joined);
}

/* A custom stream that records every write: what the reformatter streamed,
   in how many pieces, and the largest piece. */
typedef struct {
    AxlString *got;
    size_t     writes;
    size_t     largest;
    bool       fail;
    size_t     fail_at;   ///< refuse write number fail_at (1-based); 0: never
    bool       refused;   ///< fail_at was reached and refused
} XmlSink;

static axl_ssize_t
xml_sink_write(void *ctx, const void *buf, size_t count)
{
    XmlSink *k = (XmlSink *)ctx;

    if (k->fail_at != 0 && k->writes + 1 == k->fail_at) {
        k->refused = true;
        return -1;
    }
    if (k->fail) {
        return -1;
    }
    k->writes++;
    if (count > k->largest) {
        k->largest = count;
    }
    axl_string_append_len(k->got, (const char *)buf, count);
    return (axl_ssize_t)count;
}

static AxlStream *
xml_sink_open(XmlSink *k)
{
    AxlStreamOps ops = AXL_STREAM_OPS_INIT;

    k->got     = axl_string_new(NULL);
    k->writes  = 0;
    k->largest = 0;
    k->fail    = false;
    k->fail_at = 0;
    k->refused = false;
    ops.write  = xml_sink_write;
    return axl_stream_open_custom(k, &ops, "xml-test-sink");
}

/* Reformat @p in into @p out (cleared first). Returns the status. */
static AxlStatus
reformat_to(const char *in, size_t len, AxlXmlFlags flags, AxlString *out,
            uint32_t *line, uint32_t *col, const char **msg)
{
    XmlSink    k = { 0 };
    AxlStream *st = xml_sink_open(&k);
    AxlStatus  rc = axl_xml_reformat(in, len, flags, st, line, col, msg);

    axl_fclose(st);
    axl_string_clear(out);
    axl_string_append_len(out, axl_string_str(k.got), axl_string_len(k.got));
    axl_string_free(k.got);
    return rc;
}

static const char REFORMAT_IN[] =
    "<?xml version=\"1.0\"?><ConfigData Version=\"2.0.0\" "
    "xmlns:xsi=\"http://x\"   xsi:loc='a.xsd'><Item Type=\"E\">"
    "<Name>A &amp; B</Name>"
    "<Help Lang=\"en\">one.\r\n   two &lt;3&gt;</Help>"
    "<Value></Value><Empty/></Item></ConfigData>\r\n\0\0";

static const char REFORMAT_OUT[] =
    "<?xml version=\"1.0\"?>\n"
    "<ConfigData Version=\"2.0.0\" xmlns:xsi=\"http://x\" xsi:loc=\"a.xsd\">\n"
    "  <Item Type=\"E\">\n"
    "    <Name>A &amp; B</Name>\n"
    "    <Help Lang=\"en\">one.\r\n   two &lt;3&gt;</Help>\n"
    "    <Value/>\n"
    "    <Empty/>\n"
    "  </Item>\n"
    "</ConfigData>\n";

static void
test_reformat_exact(void)
{
    AxlString  *s    = axl_string_new(NULL);
    uint32_t    line = 99;
    uint32_t    col  = 99;
    const char *msg  = "x";

    /* sizeof - 1: the trailing NUL padding is part of the input. */
    AxlStatus rc = reformat_to(REFORMAT_IN, sizeof(REFORMAT_IN) - 1,
                               AXL_XML_INDENT(2), s, &line, &col, &msg);
    test_check(rc == AXL_OK && line == 0 && col == 0 && msg == NULL,
               "reformat: AXL_OK, error outs cleared");
    test_check(str_equals(s, REFORMAT_OUT),
               "reformat: one element per line, 2-space indent, <Value/>, "
               "attributes in source order, text byte-exact (CRLF, entities)");

    rc = reformat_to(REFORMAT_OUT, sizeof(REFORMAT_OUT) - 1,
                     AXL_XML_INDENT(2), s, NULL, NULL, NULL);
    test_check(rc == AXL_OK && str_equals(s, REFORMAT_OUT),
               "reformat: idempotent - pretty input is not indented twice");

    rc = reformat_to(REFORMAT_OUT, sizeof(REFORMAT_OUT) - 1,
                     AXL_XML_DEFAULT, s, NULL, NULL, NULL);
    test_check(rc == AXL_OK && str_equals(s,
        "<?xml version=\"1.0\"?><ConfigData Version=\"2.0.0\" "
        "xmlns:xsi=\"http://x\" xsi:loc=\"a.xsd\"><Item Type=\"E\">"
        "<Name>A &amp; B</Name>"
        "<Help Lang=\"en\">one.\r\n   two &lt;3&gt;</Help>"
        "<Value/><Empty/></Item></ConfigData>"),
        "reformat: AXL_XML_DEFAULT strips the layout");
    axl_string_free(s);
}

static void
test_reformat_markup_and_mixed(void)
{
    AxlString  *s  = axl_string_new(NULL);
    const char  in[] =
        "\xEF\xBB\xBF<!DOCTYPE r><!--a--><r><?p d?><p>hi <b>x</b> <i/>!</p>"
        "<q><b>x</b>tail</q><w> </w></r><!--z-->";
    AxlStatus rc = reformat_to(in, sizeof(in) - 1, AXL_XML_INDENT(2), s,
                               NULL, NULL, NULL);
    test_check(rc == AXL_OK && str_equals(s,
        "\xEF\xBB\xBF<!DOCTYPE r>\n<!--a-->\n<r>\n  <?p d?>\n"
        "  <p>hi <b>x</b> <i/>!</p>\n  <q><b>x</b>tail</q>\n  <w> </w>\n"
        "</r>\n<!--z-->\n"),
        "reformat: BOM, DOCTYPE, comments, PI kept; mixed content written "
        "inline; a whole-content blank kept");
    axl_string_free(s);
}

static void
test_reformat_malformed(void)
{
    AxlString  *s    = axl_string_new(NULL);
    const char *in   = "<r>\r\n  <a>v</a>\r\n  <M></M\r\n  odifier>\r\n</r>";
    uint32_t    line = 0;
    uint32_t    col  = 0;
    const char *msg  = NULL;

    AxlStatus rc = reformat_to(in, axl_strlen(in), AXL_XML_INDENT(2), s,
                               &line, &col, &msg);
    test_check(rc == AXL_INVALID && line == 4 && col == 3
               && msg != NULL
               && axl_strcmp(msg, "expected '>' to close end tag") == 0,
               "reformat-bad: AXL_INVALID at the 1-based line/col of the "
               "split end tag (the legacy </M CRLF odifier> break)");
    test_check(axl_string_len(s) == 0,
               "reformat-bad: malformed input writes NOTHING (validated first)");

    rc = axl_xml_reformat("<r/>", 4, AXL_XML_INDENT(2), NULL,
                          &line, &col, &msg);
    test_check(rc == AXL_INVALID && msg == NULL && line == 0,
               "reformat-bad: NULL stream is AXL_INVALID with no message");
    rc = reformat_to("<r/>", 4, AXL_XML_SKIP_BLANKS, s, &line, &col, &msg);
    test_check(rc == AXL_INVALID && msg == NULL && axl_string_len(s) == 0,
               "reformat-bad: a reader flag is not a writer flag");
    axl_string_free(s);
}

static void
test_reformat_io_and_oom(void)
{
    XmlSink    k  = { 0 };
    AxlStream *st = xml_sink_open(&k);
    k.fail = true;
    AxlStatus rc = axl_xml_reformat("<r/>", 4, AXL_XML_INDENT(2), st,
                                    NULL, NULL, NULL);
    test_check(rc == AXL_IO_ERROR, "reformat-io: a refusing stream");
    axl_fclose(st);
    axl_string_free(k.got);

    /* Fail each allocation reformat makes in turn -- validation reader,
       emitting reader, scratch, attribute table, writer string, tag names --
       until a run makes none fail. Every run must end in exactly AXL_OK or
       AXL_NO_RESOURCES with no message (never a parse error), and the leak
       gate checks each one let go of everything. The sink is opened BEFORE
       arming, so the failure lands inside reformat. */
    size_t oom_runs  = 0;
    bool   oom_clean = true;
    for (size_t nth = 1; nth < 500; nth++) {
        st = xml_sink_open(&k);
        /* Pre-size the sink, so its own growth cannot take the failure. */
        if (axl_string_reserve(k.got, 4096) != AXL_OK) {
            oom_clean = false;
        }
        const char *msg = "x";
        axl_mem_fail_next_alloc(nth);
        rc = axl_xml_reformat(REFORMAT_IN, sizeof(REFORMAT_IN) - 1,
                              AXL_XML_INDENT(2), st, NULL, NULL, &msg);
        axl_mem_fail_next_alloc(0);
        axl_fclose(st);
        bool ok_run = rc == AXL_OK && str_equals(k.got, REFORMAT_OUT);
        axl_string_free(k.got);
        if (ok_run) {
            break;
        }
        oom_runs++;
        if (rc != AXL_NO_RESOURCES || msg != NULL) {
            oom_clean = false;
        }
    }
    test_check(oom_runs >= 6 && oom_clean,
               "reformat-oom: every injected allocation failure, in either "
               "pass, is AXL_NO_RESOURCES with no message");
}

/* ------------------------------------------------------------------------
   The synthetic fixture: the RCI-shaped features of a real BIOS dump (the
   real captures carry a system UUID and a NIC MAC, so they stay out of the
   tree): an XML declaration, namespaced attributes in a fixed order, deep
   nesting, entities, empty elements both ways, long text, and text with
   embedded CRLF + indent. Built in two shapes: COMPACT (one line, how the
   blob sits in memory) and PRETTY (CRLF-indented, how legacy printed it). */

static void
fixture_build(AxlString *x, bool pretty, size_t items)
{
    const char *nl = pretty ? "\r\n" : "";

    axl_string_clear(x);
    axl_string_append(x, "<?xml version=\"1.0\"?>");
    axl_string_append(x, nl);
    axl_string_append(x, "<ConfigData Version=\"2.0.0\" "
        "xmlns:xsi=\"http://www.w3.org/2001/XMLSchema-instance\" "
        "xsi:noNamespaceSchemaLocation=\"HiiConfigurationDataSchema.xsd\">");
    for (size_t i = 0; i < items; i++) {
        char line[512];
        axl_snprintf(line, sizeof(line),
            "%s  <ConfigItem Type=\"Enumeration\" Idx=\"%u\" Z=\"z&amp;%u\">"
            "%s    <Name>Item%u</Name>"
            "%s    <Help Lang=\"en-US\">Select &lt;%u&gt; to configure. %s"
            "           Then press &amp; hold.</Help>"
            "%s    <Modifier Name=\"RegEx\">^[\\x20-~]{0,63}$</Modifier>"
            "%s    <ValueStruct><Value>%s</Value><Empty/>"
            "<D1><D2><D3><D4><D5><D6>%u</D6></D5></D4></D3></D2></D1>"
            "</ValueStruct>"
            "%s  </ConfigItem>",
            nl, (unsigned)i, (unsigned)i, nl, (unsigned)i,
            nl, (unsigned)i, "\r\n",
            nl, nl, (i % 3 == 0) ? "" : "v", (unsigned)i, nl);
        axl_string_append(x, line);
    }
    axl_string_append(x, nl);
    axl_string_append(x, "</ConfigData>\r\n");
}

/* parse(a) == parse(b): the token sequences of two documents, read with
   blank-skipping and markup reporting, must match exactly. */
static bool
same_events(const char *a, size_t alen, const char *b, size_t blen)
{
    AxlString *da = axl_string_new(NULL);
    AxlString *db = axl_string_new(NULL);
    AxlXmlFlags f = AXL_XML_SKIP_BLANKS | AXL_XML_REPORT_MARKUP;

    dump_tokens(a, alen, f, da);
    dump_tokens(b, blen, f, db);
    /* A clean dump ends in END_DOCUMENT; an error appends "!ERR ...". */
    size_t      n    = axl_string_len(da);
    const char *tail = axl_string_str(da) + (n >= 2 ? n - 2 : 0);
    bool same = axl_strcmp(axl_string_str(da), axl_string_str(db)) == 0
                && axl_strcmp(tail, "|D") == 0;
    axl_string_free(da);
    axl_string_free(db);
    return same;
}

static void
test_reformat_fixture_roundtrip(void)
{
    AxlString *in  = axl_string_new(NULL);
    AxlString *out = axl_string_new(NULL);
    AxlString *again = axl_string_new(NULL);

    fixture_build(in, false, 300);
    AxlStatus rc = reformat_to(axl_string_str(in), axl_string_len(in),
                               AXL_XML_INDENT(2), out, NULL, NULL, NULL);
    test_check(rc == AXL_OK, "fixture: compact input reformats");
    test_check(same_events(axl_string_str(in), axl_string_len(in),
                           axl_string_str(out), axl_string_len(out)),
               "fixture: parse(compact) == parse(reformat(compact))");

    /* Excerpt pinned exactly: the head of the reformatted fixture. */
    const char *head =
        "<?xml version=\"1.0\"?>\n"
        "<ConfigData Version=\"2.0.0\" "
        "xmlns:xsi=\"http://www.w3.org/2001/XMLSchema-instance\" "
        "xsi:noNamespaceSchemaLocation=\"HiiConfigurationDataSchema.xsd\">\n"
        "  <ConfigItem Type=\"Enumeration\" Idx=\"0\" Z=\"z&amp;0\">\n"
        "    <Name>Item0</Name>\n"
        "    <Help Lang=\"en-US\">Select &lt;0&gt; to configure. \r\n"
        "           Then press &amp; hold.</Help>\n"
        "    <Modifier Name=\"RegEx\">^[\\x20-~]{0,63}$</Modifier>\n"
        "    <ValueStruct>\n"
        "      <Value/>\n"
        "      <Empty/>\n"
        "      <D1>\n"
        "        <D2>\n"
        "          <D3>\n"
        "            <D4>\n"
        "              <D5>\n"
        "                <D6>0</D6>\n"
        "              </D5>\n"
        "            </D4>\n"
        "          </D3>\n"
        "        </D2>\n"
        "      </D1>\n"
        "    </ValueStruct>\n"
        "  </ConfigItem>\n"
        "  <ConfigItem Type=\"Enumeration\" Idx=\"1\" Z=\"z&amp;1\">\n";
    size_t hl = axl_strlen(head);
    test_check(axl_string_len(out) > hl
               && axl_strncmp(axl_string_str(out), head, hl) == 0,
               "fixture: the excerpt is exactly one element per line");

    fixture_build(again, true, 300);
    test_check(same_events(axl_string_str(in), axl_string_len(in),
                           axl_string_str(again), axl_string_len(again)),
               "fixture: the pretty and compact shapes are the same document");
    rc = reformat_to(axl_string_str(again), axl_string_len(again),
                     AXL_XML_INDENT(2), again, NULL, NULL, NULL);
    test_check(rc == AXL_OK && str_equals(again, axl_string_str(out)),
               "fixture: pretty (CRLF-indented) input reformats to the SAME "
               "bytes - layout replaced, in-text CRLF kept");
    axl_string_free(in);
    axl_string_free(out);
    axl_string_free(again);
}

static void
test_reformat_no_layout_in_text(void)
{
    AxlString  *s  = axl_string_new(NULL);
    const char  in[] = "<r><a><!--c-->v</a><b><!--c--></b><c><?p d?><i/></c></r>";
    AxlStatus   rc = reformat_to(in, sizeof(in) - 1, AXL_XML_INDENT(2), s,
                                 NULL, NULL, NULL);
    test_check(rc == AXL_OK && str_equals(s,
        "<r>\n  <a><!--c-->v</a>\n  <b><!--c--></b>\n"
        "  <c>\n    <?p d?>\n    <i/>\n  </c>\n</r>\n"),
        "reformat: a comment beside text, or alone, gets no layout (it would "
        "become text); beside a child element it does");
    test_check(same_events(in, sizeof(in) - 1,
                           axl_string_str(s), axl_string_len(s)),
        "reformat: and the result parses to the same events");

    const char two[] = "<!DOCTYPE a><!DOCTYPE a><a/>";
    uint32_t    line = 0;
    uint32_t    col  = 0;
    const char *msg  = NULL;
    rc = reformat_to(two, sizeof(two) - 1, AXL_XML_INDENT(2), s,
                     &line, &col, &msg);
    test_check(rc == AXL_INVALID && line == 1 && col == 13 && msg != NULL
               && axl_strcmp(msg, "second DOCTYPE declaration") == 0
               && axl_string_len(s) == 0,
               "reformat: a second DOCTYPE is malformed, located at its <, "
               "and writes nothing");
    axl_string_free(s);
}

/* Lone 0x80 and 0xFF in text and in an attribute, beside a well-formed
   e-acute (C3 A9). The other ill-formed shapes the flag must map byte by
   byte: a truncated lead (C3 then '<'), an overlong pair (C0 AF), and
   well-formed sequences it must leave alone: U+FFFD itself (EF BF BD) and a
   4-byte one (F0 9F 98 80). */
static const char LATIN1_IN[] =
    "<r a=\"\x80x\xC3\xA9\xFF\"><t>\x80 \xC3\xA9 \xFF</t>"
    "<u>\xC3</u><v>\xC0\xAF</v><w>\xEF\xBF\xBD\xF0\x9F\x98\x80</w></r>";

static void
test_reformat_latin1_out(void)
{
    AxlString *s = axl_string_new(NULL);
    AxlStatus  rc;

    rc = reformat_to(LATIN1_IN, sizeof(LATIN1_IN) - 1,
                     AXL_XML_INDENT(2) | AXL_XML_REFORMAT_LATIN1_OUT, s,
                     NULL, NULL, NULL);
    test_check(rc == AXL_OK && str_equals(s,
        "<r a=\"\xC2\x80x\xC3\xA9\xC3\xBF\">\n"
        "  <t>\xC2\x80 \xC3\xA9 \xC3\xBF</t>\n"
        "  <u>\xC3\x83</u>\n"
        "  <v>\xC3\x80\xC2\xAF</v>\n"
        "  <w>\xEF\xBF\xBD\xF0\x9F\x98\x80</w>\n"
        "</r>\n"),
        "latin1: a lone 80/FF in text and attribute becomes U+0080/U+00FF; "
        "e-acute, U+FFFD and a 4-byte sequence untouched; a truncated or "
        "overlong sequence is mapped byte by byte");
    test_check(rc == AXL_OK && axl_string_len(s) > 0 &&
               axl_utf8_validate(axl_string_str(s), axl_string_len(s), NULL),
        "latin1: the output is well-formed UTF-8");

    rc = reformat_to(LATIN1_IN, sizeof(LATIN1_IN) - 1, AXL_XML_INDENT(2), s,
                     NULL, NULL, NULL);
    test_check(rc == AXL_OK && str_equals(s,
        "<r a=\"\x80x\xC3\xA9\xFF\">\n"
        "  <t>\x80 \xC3\xA9 \xFF</t>\n"
        "  <u>\xC3</u>\n"
        "  <v>\xC0\xAF</v>\n"
        "  <w>\xEF\xBF\xBD\xF0\x9F\x98\x80</w>\n"
        "</r>\n"),
        "latin1: without the flag every byte is written as it came");

    /* Many chunks: every mapped byte lands, whichever drain carries it. */
    AxlString *in   = axl_string_new("<r>");
    AxlString *want = axl_string_new("<r>");
    for (int i = 0; i < 2000; i++) {
        axl_string_append(in,   "<i a=\"\xFF\">\x80\xC3\xA9</i>");
        axl_string_append(want, "<i a=\"\xC3\xBF\">\xC2\x80\xC3\xA9</i>");
    }
    axl_string_append(in, "</r>");
    axl_string_append(want, "</r>");
    rc = reformat_to(axl_string_str(in), axl_string_len(in),
                     AXL_XML_DEFAULT | AXL_XML_REFORMAT_LATIN1_OUT, s,
                     NULL, NULL, NULL);
    test_check(rc == AXL_OK && axl_string_len(s) > 3 * 4096 &&
               str_equals(s, axl_string_str(want)),
        "latin1: mapped the same across a multi-chunk output");
    axl_string_free(in);
    axl_string_free(want);

    /* A well-formed run longer than the mapping's buffer, then a long run
       of stray bytes: both more than one buffer, kept in order. */
    in   = axl_string_new("<r>");
    want = axl_string_new("<r>");
    for (int i = 0; i < 600; i++) {
        axl_string_append(in, i % 2 ? "x" : "\xC3\xA9");
        axl_string_append(want, i % 2 ? "x" : "\xC3\xA9");
    }
    for (int i = 0; i < 300; i++) {
        axl_string_append(in, "\xFF");
        axl_string_append(want, "\xC3\xBF");
    }
    axl_string_append(in, "</r>");
    axl_string_append(want, "</r>");
    rc = reformat_to(axl_string_str(in), axl_string_len(in),
                     AXL_XML_DEFAULT | AXL_XML_REFORMAT_LATIN1_OUT, s,
                     NULL, NULL, NULL);
    test_check(rc == AXL_OK && str_equals(s, axl_string_str(want)),
        "latin1: 900 well-formed bytes, then 300 stray bytes in a row, "
        "all written in order");
    axl_string_free(in);
    axl_string_free(want);

    static const char compact_in[] = "<r a=\"\xFF\">\x80</r>";
    rc = reformat_to(compact_in, sizeof(compact_in) - 1,
                     AXL_XML_DEFAULT | AXL_XML_REFORMAT_LATIN1_OUT, s,
                     NULL, NULL, NULL);
    test_check(rc == AXL_OK &&
               str_equals(s, "<r a=\"\xC3\xBF\">\xC2\x80</r>"),
        "latin1: mapped in compact (AXL_XML_DEFAULT) output too");

    /* reformat-only: the writer and the reader refuse the bit. */
    AxlXmlWriter w;
    AxlString   *ws = axl_string_new(NULL);
    axl_xml_writer_init(&w, ws, AXL_XML_REFORMAT_LATIN1_OUT);
    test_check(axl_xml_writer_error(&w),
        "latin1: the writer refuses AXL_XML_REFORMAT_LATIN1_OUT");
    axl_xml_writer_finish(&w);
    axl_string_free(ws);
    dump_tokens("<r/>", 4, AXL_XML_REFORMAT_LATIN1_OUT, s);
    test_check(axl_strcmp(axl_string_str(s),
        "!ERR 1:1 unknown reader flag") == 0,
        "latin1: the reader refuses AXL_XML_REFORMAT_LATIN1_OUT");
    axl_string_free(s);
}

/* A NUL inside the document: the reader accepts it in text and in an
   attribute value, and written raw it would end a console string there.
   The flag writes it as U+2400 (SYMBOL FOR NULL), so the output stays
   well-formed UTF-8 and the rest of the line is still shown. */
static void
test_reformat_latin1_nul(void)
{
    AxlString *s = axl_string_new(NULL);
    const char in[] = "<r a=\"x\0y\">a\0" "b</r>";
    AxlStatus  rc = reformat_to(in, sizeof(in) - 1,
                                AXL_XML_INDENT(2) | AXL_XML_REFORMAT_LATIN1_OUT,
                                s, NULL, NULL, NULL);

    static const char want[] =
        "<r a=\"x\xE2\x90\x80y\">a\xE2\x90\x80" "b</r>\n";

    test_check(rc == AXL_OK && axl_string_len(s) == sizeof(want) - 1 &&
               str_equals(s, want),
        "latin1-nul: a NUL in text and in an attribute becomes U+2400");
    test_check(rc == AXL_OK && axl_string_len(s) > 0 &&
               axl_utf8_validate(axl_string_str(s), axl_string_len(s), NULL),
        "latin1-nul: the output is well-formed UTF-8");
    axl_string_free(s);
}

/* Comments, PIs and CDATA carry their stray bytes through the same
   mapping as text and attribute values. (A name cannot carry one: the
   reader refuses a stray byte in an element or attribute name.) */
static void
test_reformat_latin1_markup(void)
{
    AxlString *s = axl_string_new(NULL);
    const char in[] =
        "<!--\x80--><r a=\"v\"><?p d\xFF?>"
        "<c><![CDATA[\x80]]></c><!--\xFF--></r>";
    AxlStatus  rc = reformat_to(in, sizeof(in) - 1,
                                AXL_XML_INDENT(2) | AXL_XML_REFORMAT_LATIN1_OUT,
                                s, NULL, NULL, NULL);

    test_check(rc == AXL_OK && str_equals(s,
        "<!--\xC2\x80-->\n<r a=\"v\">\n"
        "  <?p d\xC3\xBF?>\n  <c><![CDATA[\xC2\x80]]></c>\n"
        "  <!--\xC3\xBF-->\n</r>\n"),
        "latin1-markup: comments, a PI and CDATA are mapped too");
    axl_string_free(s);
}

/* A stream that refuses each write in turn, over a document of several
   4 KiB drains (so each drain's last write -- the flush of what the
   mapping collected -- is among them): whichever write fails, the result
   is AXL_IO_ERROR, never AXL_OK over a short document. A run that refuses
   nothing is the control. */
static void
test_reformat_latin1_io(void)
{
    AxlString *in = axl_string_new("<r>");
    for (int i = 0; i < 1000; i++) {
        axl_string_append(in, "<i a=\"\xFF\">x\x80y\xC3\xA9</i>");
    }
    axl_string_append(in, "</r>");

    size_t failed  = 0;
    bool   clean   = true;
    bool   control = false;
    for (size_t nth = 1; nth < 200; nth++) {
        XmlSink    k  = { 0 };
        AxlStream *st = xml_sink_open(&k);
        k.fail_at = nth;
        AxlStatus rc = axl_xml_reformat(axl_string_str(in), axl_string_len(in),
                                        AXL_XML_INDENT(2) |
                                        AXL_XML_REFORMAT_LATIN1_OUT,
                                        st, NULL, NULL, NULL);
        bool refused = k.refused;
        axl_fclose(st);
        axl_string_free(k.got);
        if (!refused) {
            control = (rc == AXL_OK);
            break;
        }
        failed++;
        if (rc != AXL_IO_ERROR) {
            clean = false;
        }
    }
    axl_string_free(in);
    test_check(failed >= 20 && clean && control,
        "latin1-io: a refused write anywhere in the mapped output, across "
        "several drains, is AXL_IO_ERROR; refusing none is AXL_OK");
}

static void
test_reformat_streams_in_chunks(void)
{
    AxlString *in = axl_string_new(NULL);
    XmlSink    k  = { 0 };

    fixture_build(in, false, 300);
    AxlStream *st = xml_sink_open(&k);
    AxlStatus  rc = axl_xml_reformat(axl_string_str(in), axl_string_len(in),
                                     AXL_XML_INDENT(2), st, NULL, NULL, NULL);
    axl_fclose(st);
    test_check(rc == AXL_OK && axl_string_len(k.got) > 100000,
               "stream: a >100 KB document");
    test_check(k.writes > 20 && k.largest <= 4096 + 1024,
               "stream: written in ~4 KiB pieces as produced, never held whole");
    axl_string_free(k.got);
    axl_string_free(in);
}

/* "]]>" may not stand in character data outside a CDATA section (XML 1.0
   section 2.4); the reader once accepted it. Located at the ']' that
   begins it.
   Neighbours that are NOT it pass: "]]", "]>", a space between, the
   entity form, a CDATA section's own end, an attribute value. */
static void
test_reader_cdata_end_in_text(void)
{
    AxlString *s = axl_string_new(NULL);

    dump_tokens("<a>x]]>y</a>", 12, AXL_XML_DEFAULT, s);
    bool bad = axl_strcmp(axl_string_str(s),
                          "S:a!ERR 1:5 ']]>' not allowed in text") == 0;
    dump_tokens("<a>\n]]]></a>", 12, AXL_XML_DEFAULT, s);
    bad = bad && axl_strcmp(axl_string_str(s),
                            "S:a!ERR 2:2 ']]>' not allowed in text") == 0;
    test_check(bad, "cdata-end: ]]> in text is an error at the ] that "
               "begins it");

    static const char near[] = "<a>]] ]>]]&gt;]&#93;><![CDATA[]]]]></a>";
    dump_tokens(near, sizeof(near) - 1, AXL_XML_DEFAULT, s);
    test_check(axl_strcmp(axl_string_str(s),
        "S:a|T:\"]] ]>]]>]]>\"|T!\"]]\"|E:a|D") == 0,
        "cdata-end: ]], ]>, ]]&gt;, ]&#93;> and a CDATA end are not it");
    dump_tokens("<a b=\"]]>\"/>", 12, AXL_XML_DEFAULT, s);
    test_check(axl_strcmp(axl_string_str(s), "S:a[b=]]>]|E:a|D") == 0,
        "cdata-end: an attribute value may hold ]]>");

    uint32_t    line = 0;
    uint32_t    col  = 0;
    const char *msg  = NULL;
    AxlStatus   rc   = reformat_to("<r><a>]]></a></r>", 17, AXL_XML_INDENT(2),
                                   s, &line, &col, &msg);
    test_check(rc == AXL_INVALID && line == 1 && col == 7 && msg != NULL
               && axl_strcmp(msg, "']]>' not allowed in text") == 0
               && axl_string_len(s) == 0,
        "cdata-end: reformat refuses it and writes nothing");
    axl_string_free(s);
}

// ---------------------------------------------------------------------------
// AXL_XML_UTF8_STRICT, AXL_XML_REFORMAT_KEEP_BLANKS, _DROP_MARKUP
// ---------------------------------------------------------------------------

/* Two dumps are byte-identical (a dump may hold a NUL, so not strcmp). */
static bool
dumps_equal(const AxlString *a, const AxlString *b)
{
    return axl_string_len(a) == axl_string_len(b)
           && axl_memcmp(axl_string_str(a), axl_string_str(b),
                         axl_string_len(a)) == 0;
}

typedef struct {
    const char *in;
    const char *want;   ///< dump_tokens() under AXL_XML_UTF8_STRICT
} Utf8Case;

/* Every ill-formed class of Unicode Table 3-7, each at its first byte. The
   second byte decides for E0, ED, F0 and F4: a continuation outside the
   lead's range names the range, anything else is a truncated sequence. */
static const Utf8Case UTF8_BAD[] = {
    { "<r>\x80</r>",             "!ERR 1:4 ill-formed UTF-8: lone continuation byte" },
    { "<r>\xBF</r>",             "!ERR 1:4 ill-formed UTF-8: lone continuation byte" },
    { "<r>\xC3\xA9\xA9</r>",     "!ERR 1:6 ill-formed UTF-8: lone continuation byte" },
    { "<r>\xC3</r>",             "!ERR 1:4 ill-formed UTF-8: truncated sequence" },
    { "<r>\xE2\x82</r>",         "!ERR 1:4 ill-formed UTF-8: truncated sequence" },
    { "<r>\xC3\xC3\xA9</r>",     "!ERR 1:4 ill-formed UTF-8: truncated sequence" },
    { "<r>\xE0<</r>",            "!ERR 1:4 ill-formed UTF-8: truncated sequence" },
    { "<r>\xED" "x</r>",         "!ERR 1:4 ill-formed UTF-8: truncated sequence" },
    { "<r>\xF0\x90\x80</r>",     "!ERR 1:4 ill-formed UTF-8: truncated sequence" },
    { "<r/>\xF4",                "!ERR 1:5 ill-formed UTF-8: truncated sequence" },
    { "<r/>\xF0\x9F\x98",        "!ERR 1:5 ill-formed UTF-8: truncated sequence" },
    { "<r>\xC0\xAF</r>",         "!ERR 1:4 ill-formed UTF-8: overlong sequence" },
    { "<r>\xC1\xBF</r>",         "!ERR 1:4 ill-formed UTF-8: overlong sequence" },
    { "<r>\xC0</r>",             "!ERR 1:4 ill-formed UTF-8: overlong sequence" },
    { "<r>\xE0\x80\xAF</r>",     "!ERR 1:4 ill-formed UTF-8: overlong sequence" },
    { "<r>\xE0\x9F\xBF</r>",     "!ERR 1:4 ill-formed UTF-8: overlong sequence" },
    { "<r>\xF0\x8F\xBF\xBF</r>", "!ERR 1:4 ill-formed UTF-8: overlong sequence" },
    { "<r>\xED\xA0\x80</r>",     "!ERR 1:4 ill-formed UTF-8: surrogate" },
    { "<r>\xED\xBF\xBF</r>",     "!ERR 1:4 ill-formed UTF-8: surrogate" },
    { "<r>\xF4\x90\x80\x80</r>", "!ERR 1:4 ill-formed UTF-8: above U+10FFFF" },
    { "<r>\xF4\xBF\xBF\xBF</r>", "!ERR 1:4 ill-formed UTF-8: above U+10FFFF" },
    { "<r>\xF5\x80\x80\x80</r>", "!ERR 1:4 ill-formed UTF-8: above U+10FFFF" },
    { "<r>\xF7</r>",             "!ERR 1:4 ill-formed UTF-8: above U+10FFFF" },
    { "<r>\xF8</r>",             "!ERR 1:4 ill-formed UTF-8: invalid byte" },
    { "<r>\xFF\x80</r>",         "!ERR 1:4 ill-formed UTF-8: invalid byte" },
    /* In an attribute value, a name, a comment: the scan is of the bytes,
       not of tokens. */
    { "<r a=\"\x80\"/>",         "!ERR 1:7 ill-formed UTF-8: lone continuation byte" },
    { "<r\xC0/>",                "!ERR 1:3 ill-formed UTF-8: overlong sequence" },
    { "<r><!--\xFF--></r>",      "!ERR 1:8 ill-formed UTF-8: invalid byte" },
    /* Line and byte column: CRLF counts one line, a well-formed character
       before the bad byte counts its bytes, and a BOM is not counted. */
    { "<r>\r\n  <a>x\xC3\xA9\x80</a></r>",
                                 "!ERR 2:9 ill-formed UTF-8: lone continuation byte" },
    { "\xEF\xBB\xBF<r>\x80</r>", "!ERR 1:4 ill-formed UTF-8: lone continuation byte" },
    /* Classified at the first byte that decides it: a lead that can never
       start a sequence is judged alone, even at the end of the input. */
    { "<r/>\xC0",                "!ERR 1:5 ill-formed UTF-8: overlong sequence" },
    { "<r/>\xE0\x80",            "!ERR 1:5 ill-formed UTF-8: overlong sequence" },
    /* The scan runs first: it wins over an EARLIER syntax error. */
    { "<a></b>\x80",             "!ERR 1:8 ill-formed UTF-8: lone continuation byte" },
};

static void
test_reader_utf8_strict_errors(void)
{
    AxlString *s = axl_string_new(NULL);
    size_t     bad = 0;

    for (size_t i = 0; i < sizeof(UTF8_BAD) / sizeof(UTF8_BAD[0]); i++) {
        dump_tokens(UTF8_BAD[i].in, axl_strlen(UTF8_BAD[i].in),
                    AXL_XML_UTF8_STRICT, s);
        if (axl_strcmp(axl_string_str(s), UTF8_BAD[i].want) != 0) {
            axl_printf("  utf8-strict case %u: got \"%s\" want \"%s\"\n",
                       (unsigned)i, axl_string_str(s), UTF8_BAD[i].want);
            bad++;
        }
    }
    test_check(bad == 0,
        "utf8-strict: every ill-formed class is refused before any token, "
        "at its first byte, with its message");
    axl_string_free(s);
}

static void
test_reader_utf8_strict_wellformed(void)
{
    AxlString *strict = axl_string_new(NULL);
    AxlString *plain  = axl_string_new(NULL);

    /* The edges of every row of Table 3-7: U+0080, U+07FF, U+0800, U+D7FF,
       U+E000, U+FFFF, U+10000, U+10FFFF, in text and in a value. */
    static const char ok[] =
        "<r a=\"\xC2\x80\xDF\xBF\">\xE0\xA0\x80\xED\x9F\xBF\xEE\x80\x80"
        "\xEF\xBF\xBF\xF0\x90\x80\x80\xF4\x8F\xBF\xBF</r>";
    dump_tokens(ok, sizeof(ok) - 1, AXL_XML_UTF8_STRICT, strict);
    test_check(axl_strcmp(axl_string_str(strict),
        "S:r[a=\xC2\x80\xDF\xBF]|T:\"\xE0\xA0\x80\xED\x9F\xBF\xEE\x80\x80"
        "\xEF\xBF\xBF\xF0\x90\x80\x80\xF4\x8F\xBF\xBF\"|E:r|D") == 0,
        "utf8-strict: the first and last code point of every row passes");

    /* A NUL is U+0000, well-formed: the flag does not touch it. */
    static const char nul[] = "<r a=\"x\0y\">a\0" "b</r>";
    dump_tokens(nul, sizeof(nul) - 1, AXL_XML_UTF8_STRICT, strict);
    dump_tokens(nul, sizeof(nul) - 1, AXL_XML_DEFAULT, plain);
    test_check(dumps_equal(strict, plain) && axl_string_len(plain) > 4,
        "utf8-strict: a NUL is not the flag's concern");

    /* Without the flag the reader stays byte-transparent. */
    dump_tokens("<r>\x80\xFF</r>", 9, AXL_XML_DEFAULT, plain);
    test_check(axl_strcmp(axl_string_str(plain),
        "S:r|T:\"\x80\xFF\"|E:r|D") == 0,
        "utf8-strict: off, a stray byte reaches the token as it came");

    /* A UTF-16 byte order mark is refused as UTF-16, not as FF / FE. */
    dump_tokens("\xFF\xFE<\0r\0/\0>\0", 10, AXL_XML_UTF8_STRICT, strict);
    test_check(axl_strcmp(axl_string_str(strict),
        "!ERR 1:1 UTF-16 input is not supported") == 0,
        "utf8-strict: the UTF-16 refusal wins over the scan");

    /* It composes with the other reader flags. */
    static const char mix[] = "<r> <a>\xC3\xA9</a> <!--\xC3\xA9--> </r>";
    dump_tokens(mix, sizeof(mix) - 1,
                AXL_XML_UTF8_STRICT | AXL_XML_SKIP_BLANKS |
                AXL_XML_REPORT_MARKUP, strict);
    test_check(axl_strcmp(axl_string_str(strict),
        "S:r|S:a|T:\"\xC3\xA9\"|E:a|C:\"\xC3\xA9\"|E:r|D") == 0,
        "utf8-strict: with SKIP_BLANKS | REPORT_MARKUP");
    axl_string_free(strict);
    axl_string_free(plain);
}

static void
test_xml_utf8_strict_flag_shape(void)
{
    AxlString *s = axl_string_new(NULL);

    test_check(AXL_XML_UTF8_STRICT == (AxlXmlFlags)AXL_JSON_UTF8_STRICT,
        "utf8-flag: AXL_XML_UTF8_STRICT is AXL_JSON_UTF8_STRICT's value");
    dump_tokens("<r/>", 4, (AxlXmlFlags)1 << 10, s);
    test_check(axl_strcmp(axl_string_str(s),
        "!ERR 1:1 unknown reader flag") == 0,
        "utf8-flag: the reader refuses 1 << 10 (AXL_JSON_UTF8_RAW)");
    dump_tokens("<r/>", 4, (AxlXmlFlags)3 << 10, s);
    test_check(axl_strcmp(axl_string_str(s),
        "!ERR 1:1 unknown reader flag") == 0,
        "utf8-flag: the reader refuses 3 << 10");

    AxlXmlWriter w;
    AxlString   *ws = axl_string_new(NULL);
    axl_xml_writer_init(&w, ws, AXL_XML_UTF8_STRICT);
    test_check(axl_xml_writer_error(&w),
        "utf8-flag: the writer refuses AXL_XML_UTF8_STRICT");
    axl_xml_writer_finish(&w);
    axl_string_free(ws);

    const char *msg = "x";
    AxlStatus   rc  = reformat_to("<r/>", 4, (AxlXmlFlags)1 << 10, s,
                                  NULL, NULL, &msg);
    test_check(rc == AXL_INVALID && msg == NULL && axl_string_len(s) == 0,
        "utf8-flag: reformat refuses 1 << 10, as a bad argument");
    axl_string_free(s);
}

static void
test_reformat_utf8_strict(void)
{
    AxlString  *s    = axl_string_new(NULL);
    uint32_t    line = 0;
    uint32_t    col  = 0;
    const char *msg  = NULL;

    static const char bad[] = "<r>\r\n<a>\xE0\x80\x80</a></r>";
    AxlStatus rc = reformat_to(bad, sizeof(bad) - 1,
                               AXL_XML_INDENT(2) | AXL_XML_UTF8_STRICT, s,
                               &line, &col, &msg);
    test_check(rc == AXL_INVALID && line == 2 && col == 4 && msg != NULL
               && axl_strcmp(msg, "ill-formed UTF-8: overlong sequence") == 0
               && axl_string_len(s) == 0,
        "reformat-strict: ill-formed input is AXL_INVALID at its first byte, "
        "and writes nothing");

    rc = reformat_to(LATIN1_IN, sizeof(LATIN1_IN) - 1,
                     AXL_XML_INDENT(2) | AXL_XML_UTF8_STRICT, s,
                     &line, &col, &msg);
    test_check(rc == AXL_INVALID && line == 1 && col == 7 && msg != NULL
               && axl_strcmp(msg, "ill-formed UTF-8: lone continuation byte") == 0
               && axl_string_len(s) == 0,
        "reformat-strict: the Latin-1 fixture's first stray byte is the error");

    static const char ok[] = "<r><a>\xC3\xA9</a><b>\xF0\x9F\x98\x80</b></r>";
    rc = reformat_to(ok, sizeof(ok) - 1,
                     AXL_XML_INDENT(2) | AXL_XML_UTF8_STRICT, s,
                     &line, &col, &msg);
    test_check(rc == AXL_OK && msg == NULL && str_equals(s,
        "<r>\n  <a>\xC3\xA9</a>\n  <b>\xF0\x9F\x98\x80</b>\n</r>\n"),
        "reformat-strict: well-formed input reformats as without the flag");

    /* With LATIN1_OUT: accepted, and only a NUL is left for it to map. */
    static const char nul[] = "<r>a\0" "b\xC3\xA9</r>";
    rc = reformat_to(nul, sizeof(nul) - 1,
                     AXL_XML_INDENT(2) | AXL_XML_UTF8_STRICT |
                     AXL_XML_REFORMAT_LATIN1_OUT, s, NULL, NULL, NULL);
    test_check(rc == AXL_OK
               && str_equals(s, "<r>a\xE2\x90\x80" "b\xC3\xA9</r>\n"),
        "reformat-strict: with LATIN1_OUT a NUL is still U+2400");
    axl_string_free(s);
}

/* An already laid-out document keeps its own layout: whitespace between
   children is kept as text, which makes the content mixed, so it is
   written inline exactly as authored. */
static void
test_reformat_keep_blanks(void)
{
    AxlString  *s  = axl_string_new(NULL);
    AxlString  *da = axl_string_new(NULL);
    AxlString  *db = axl_string_new(NULL);
    static const char in[] =
        "<?xml version=\"1.0\"?>\r\n<r>\r\n\t<a>v</a> <b/>\r\n"
        "  <c> <d/> </c>\r\n</r>\r\n";

    AxlStatus rc = reformat_to(in, sizeof(in) - 1,
                               AXL_XML_INDENT(2) | AXL_XML_REFORMAT_KEEP_BLANKS,
                               s, NULL, NULL, NULL);
    test_check(rc == AXL_OK && str_equals(s,
        "<?xml version=\"1.0\"?>\n<r>\r\n\t<a>v</a> <b/>\r\n"
        "  <c> <d/> </c>\r\n</r>\n"),
        "keep-blanks: indent mode keeps the authored layout inside the root");

    dump_tokens(in, sizeof(in) - 1, AXL_XML_REPORT_MARKUP, da);
    dump_tokens(axl_string_str(s), axl_string_len(s),
                AXL_XML_REPORT_MARKUP, db);
    test_check(dumps_equal(da, db),
        "keep-blanks: parse(in) == parse(out) with nothing dropped");

    rc = reformat_to(in, sizeof(in) - 1,
                     AXL_XML_DEFAULT | AXL_XML_REFORMAT_KEEP_BLANKS,
                     s, NULL, NULL, NULL);
    test_check(rc == AXL_OK && str_equals(s,
        "<?xml version=\"1.0\"?><r>\r\n\t<a>v</a> <b/>\r\n"
        "  <c> <d/> </c>\r\n</r>"),
        "keep-blanks: compact output keeps the blanks inside the root too");

    rc = reformat_to(in, sizeof(in) - 1, AXL_XML_INDENT(2), s,
                     NULL, NULL, NULL);
    test_check(rc == AXL_OK && str_equals(s,
        "<?xml version=\"1.0\"?>\n<r>\n  <a>v</a>\n  <b/>\n"
        "  <c>\n    <d/>\n  </c>\n</r>\n"),
        "keep-blanks: control -- without the flag the layout is the writer's");

    /* No whitespace at all: nothing is added inside the root either, or
       the indent would be new text tokens. */
    static const char tight[] = "<!--a--><r><a><b/><!--c--><c/></a></r>";
    rc = reformat_to(tight, sizeof(tight) - 1,
                     AXL_XML_INDENT(2) | AXL_XML_REFORMAT_KEEP_BLANKS,
                     s, NULL, NULL, NULL);
    test_check(rc == AXL_OK && str_equals(s,
        "<!--a-->\n<r><a><b/><!--c--><c/></a></r>\n"),
        "keep-blanks: an element-only document without blanks gets no "
        "layout inside the root");

    AxlXmlWriter w;
    AxlString   *ws = axl_string_new(NULL);
    axl_xml_writer_init(&w, ws, AXL_XML_REFORMAT_KEEP_BLANKS);
    test_check(axl_xml_writer_error(&w),
        "keep-blanks: the writer refuses the bit");
    axl_xml_writer_finish(&w);
    axl_string_free(ws);
    dump_tokens("<r/>", 4, AXL_XML_REFORMAT_KEEP_BLANKS, s);
    test_check(axl_strcmp(axl_string_str(s),
        "!ERR 1:1 unknown reader flag") == 0,
        "keep-blanks: the reader refuses the bit");
    axl_string_free(s);
    axl_string_free(da);
    axl_string_free(db);
}

static void
test_reformat_drop_markup(void)
{
    AxlString  *s    = axl_string_new(NULL);
    uint32_t    line = 0;
    uint32_t    col  = 0;
    const char *msg  = NULL;
    static const char in[] =
        "\xEF\xBB\xBF<?xml version=\"1.0\"?><!DOCTYPE r><!--a--><r><?p d?>"
        "<a>x<!--c-->y</a><b><!--only--></b><c><![CDATA[<x>]]></c></r>"
        "<!--z--><?q?>";

    AxlStatus rc = reformat_to(in, sizeof(in) - 1,
                               AXL_XML_INDENT(2) | AXL_XML_REFORMAT_DROP_MARKUP,
                               s, NULL, NULL, NULL);
    test_check(rc == AXL_OK && str_equals(s,
        "\xEF\xBB\xBF<r>\n  <a>xy</a>\n  <b/>\n"
        "  <c><![CDATA[<x>]]></c>\n</r>\n"),
        "drop-markup: declaration, DOCTYPE, comments and PIs left out; BOM "
        "and CDATA kept; text either side of a comment joins");

    rc = reformat_to(in, sizeof(in) - 1,
                     AXL_XML_DEFAULT | AXL_XML_REFORMAT_DROP_MARKUP,
                     s, NULL, NULL, NULL);
    test_check(rc == AXL_OK && str_equals(s,
        "\xEF\xBB\xBF<r><a>xy</a><b/><c><![CDATA[<x>]]></c></r>"),
        "drop-markup: compact");

    static const char two[] = "<!DOCTYPE a><!DOCTYPE a><a/>";
    rc = reformat_to(two, sizeof(two) - 1,
                     AXL_XML_INDENT(2) | AXL_XML_REFORMAT_DROP_MARKUP, s,
                     &line, &col, &msg);
    test_check(rc == AXL_INVALID && line == 1 && col == 13 && msg != NULL
               && axl_strcmp(msg, "second DOCTYPE declaration") == 0
               && axl_string_len(s) == 0,
        "drop-markup: a DOCTYPE is still parsed (a second one is malformed)");

    /* Text joined across a dropped comment may not spell "]]>" (XML 1.0
       2.4): the '>' that would complete it is escaped, however the
       brackets are spread over the pieces. */
    static const char cdend1[] = "<a>]<!--c-->]></a>";
    static const char cdend2[] = "<a>x]]<!--c-->>y</a>";
    static const char cdend3[] = "<a>]<!---->]<!---->></a>";
    static const char cdend4[] = "<a>]]<!--c-->x></a>";
    rc = reformat_to(cdend1, sizeof(cdend1) - 1,
                     AXL_XML_DEFAULT | AXL_XML_REFORMAT_DROP_MARKUP,
                     s, NULL, NULL, NULL);
    bool cd_ok = rc == AXL_OK && str_equals(s, "<a>]]&gt;</a>");
    rc = reformat_to(cdend2, sizeof(cdend2) - 1,
                     AXL_XML_DEFAULT | AXL_XML_REFORMAT_DROP_MARKUP,
                     s, NULL, NULL, NULL);
    cd_ok = cd_ok && rc == AXL_OK && str_equals(s, "<a>x]]&gt;y</a>");
    rc = reformat_to(cdend3, sizeof(cdend3) - 1,
                     AXL_XML_DEFAULT | AXL_XML_REFORMAT_DROP_MARKUP,
                     s, NULL, NULL, NULL);
    cd_ok = cd_ok && rc == AXL_OK && str_equals(s, "<a>]]&gt;</a>");
    test_check(cd_ok,
        "drop-markup: a join that would spell ]]> has its > escaped");
    /* Control: a join that spells none is untouched. */
    rc = reformat_to(cdend4, sizeof(cdend4) - 1,
                     AXL_XML_DEFAULT | AXL_XML_REFORMAT_DROP_MARKUP,
                     s, NULL, NULL, NULL);
    test_check(rc == AXL_OK && str_equals(s, "<a>]]x></a>"),
        "drop-markup: only a join that spells ]]> is escaped");

    /* Both opt-outs at once: the document's own bytes, markup removed. */
    static const char both[] = "<r>\r\n <!--c--><a/>\r\n</r>";
    rc = reformat_to(both, sizeof(both) - 1,
                     AXL_XML_INDENT(2) | AXL_XML_REFORMAT_DROP_MARKUP |
                     AXL_XML_REFORMAT_KEEP_BLANKS, s, NULL, NULL, NULL);
    test_check(rc == AXL_OK && str_equals(s, "<r>\r\n <a/>\r\n</r>\n"),
        "drop-markup: with KEEP_BLANKS");

    /* With both, the runs either side of dropped markup read back as ONE
       run, their concatenation -- the documented exception to KEEP_BLANKS'
       token round trip. */
    static const char join[] = "<a> x<!--c-->y<?p?> </a>";
    rc = reformat_to(join, sizeof(join) - 1,
                     AXL_XML_INDENT(2) | AXL_XML_REFORMAT_DROP_MARKUP |
                     AXL_XML_REFORMAT_KEEP_BLANKS, s, NULL, NULL, NULL);
    AxlString *dj = axl_string_new(NULL);
    dump_tokens(axl_string_str(s), axl_string_len(s), AXL_XML_DEFAULT, dj);
    test_check(rc == AXL_OK && str_equals(s, "<a> xy </a>\n") &&
               axl_strcmp(axl_string_str(dj), "S:a|T:\" xy \"|E:a|D") == 0,
        "drop-markup: with KEEP_BLANKS the joined runs read back as one");
    axl_string_free(dj);

    AxlXmlWriter w;
    AxlString   *ws = axl_string_new(NULL);
    axl_xml_writer_init(&w, ws, AXL_XML_REFORMAT_DROP_MARKUP);
    test_check(axl_xml_writer_error(&w),
        "drop-markup: the writer refuses the bit");
    axl_xml_writer_finish(&w);
    axl_string_free(ws);
    dump_tokens("<r/>", 4, AXL_XML_REFORMAT_DROP_MARKUP, s);
    test_check(axl_strcmp(axl_string_str(s),
        "!ERR 1:1 unknown reader flag") == 0,
        "drop-markup: the reader refuses the bit");
    axl_string_free(s);
}

/* Under DROP_MARKUP two text tokens meet, so with LATIN1_OUT a drain can
   end between the two bytes of one character. The view is judged as ONE
   stream: C3 | A9 across the drain is still an e-acute. The filler puts
   the drain (after a token, at REFORMAT_CHUNK = 4096 bytes) exactly
   between them. */
static void
test_reformat_latin1_across_drain(void)
{
    AxlString *in   = axl_string_new("<r>");
    AxlString *want = axl_string_new("<r>");
    AxlString *s    = axl_string_new(NULL);

    for (size_t i = 0; i < 4092; i++) {
        axl_string_append_c(in, 'x');
        axl_string_append_c(want, 'x');
    }
    axl_string_append(in, "\xC3<!--c-->\xA9 \xC3<!--c-->!</r>");
    /* The second C3 is followed by '!': ill-formed, mapped at the end. */
    axl_string_append(want, "\xC3\xA9 \xC3\x83!</r>");
    AxlStatus rc = reformat_to(axl_string_str(in), axl_string_len(in),
                               AXL_XML_DEFAULT | AXL_XML_REFORMAT_DROP_MARKUP |
                               AXL_XML_REFORMAT_LATIN1_OUT,
                               s, NULL, NULL, NULL);
    test_check(rc == AXL_OK && dumps_equal(s, want),
        "latin1-drain: a character cut by a drain is judged whole");

    /* A prefix held back at a drain and never completed is mapped by the
       final drain: C3 and then the end of the text. */
    axl_string_clear(in);
    axl_string_clear(want);
    axl_string_append(in, "<r>");
    axl_string_append(want, "<r>");
    for (size_t i = 0; i < 4092; i++) {
        axl_string_append_c(in, 'x');
        axl_string_append_c(want, 'x');
    }
    axl_string_append(in, "\xC3<!--c--></r>");
    axl_string_append(want, "\xC3\x83</r>");
    rc = reformat_to(axl_string_str(in), axl_string_len(in),
                     AXL_XML_DEFAULT | AXL_XML_REFORMAT_DROP_MARKUP |
                     AXL_XML_REFORMAT_LATIN1_OUT, s, NULL, NULL, NULL);
    test_check(rc == AXL_OK && dumps_equal(s, want),
        "latin1-drain: a held prefix that never completes is still mapped");
    axl_string_free(in);
    axl_string_free(want);
    axl_string_free(s);
}

// ---------------------------------------------------------------------------
// Entry point
// ---------------------------------------------------------------------------

static int
test_xml_main(int argc, char **argv)
{
    (void)argc; (void)argv;
    test_print_header("AxlXml");

    /* --- Writer --- */
    test_writer_empty();
    test_writer_self_closing();
    test_writer_text();
    test_writer_attribute();
    test_writer_multi_attributes();
    test_writer_nested();
    test_writer_pretty();
    test_writer_indent_width();
    test_writer_default_is_compact();
    test_writer_refuses_foreign_flags();
    test_flags_agree_with_json();
    test_writer_text_escape();
    test_writer_text_quotes_pass_through();
    test_writer_attr_escape();
    test_writer_prologue();
    test_writer_doctype();
    test_writer_doctype_bare();
    test_writer_textn();
    test_writer_mixed_content();
    test_writer_close_without_start();
    test_writer_attribute_outside_start_tag();
    test_writer_prologue_late();
    test_writer_doctype_late();
    test_writer_unclosed_at_finish();
    test_writer_pretty_deep();
    test_writer_text_empty();
    test_writer_attr_empty_name();
    test_writer_prologue_plus_doctype();
    test_writer_max_depth();
    test_writer_propfind_shape();

    /* --- Reader --- */
    test_reader_self_closing();
    test_reader_open_close();
    test_reader_text();
    test_reader_attribute();
    test_reader_multi_attributes();
    test_reader_nested();
    test_reader_mixed_content();
    test_reader_named_entities();
    test_reader_numeric_entities();
    test_reader_multibyte_entities();
    test_reader_attr_entity();
    test_reader_comment_skip();
    test_reader_pi_skip();
    test_reader_doctype_skip();
    test_reader_cdata();
    test_reader_tag_mismatch();
    test_reader_cdata_end_in_text();
    test_reader_unclosed();
    test_reader_unknown_entity();
    test_reader_multiple_roots();
    test_reader_error_position();
    test_reader_forbidden_nul();
    test_reader_forbidden_surrogate();
    test_reader_empty_buffer();
    test_reader_local_name_unprefixed();
    test_reader_local_name_prefixed();
    test_reader_local_name_end_tag();
    test_reader_local_name_text_token();
    test_reader_ns_prefix_binding();
    test_reader_ns_default_binding();
    test_reader_ns_inheritance();
    test_reader_ns_shadowing();
    test_reader_ns_pop_on_close();
    test_reader_ns_unbound();
    test_reader_ns_end_token();
    test_reader_ns_undeclare_default();
    test_reader_ns_propfind_envelope();
    test_reader_propfind_roundtrip();

    /* --- Round trip: enumeration, raw slices, markup, reformat --- */
    test_reader_attr_enumeration();
    test_reader_raw_slices();
    test_reader_skip_blanks();
    test_reader_report_markup();
    test_reader_misplaced_declaration();
    test_reader_bom_and_utf16();
    test_reader_refuses_foreign_flags();
    test_reader_flags_clear_of_json();
    test_writer_raw_calls();
    test_writer_markup_raw();
    test_writer_pretty_prologue_line();
    test_writer_pretty_mixed_content();
    test_writer_escapes_whitespace_refs();
    test_writer_drain_between_calls();
    test_reformat_exact();
    test_reformat_markup_and_mixed();
    test_reformat_no_layout_in_text();
    test_reformat_malformed();
    test_reformat_io_and_oom();
    test_reformat_fixture_roundtrip();
    test_reformat_streams_in_chunks();
    test_reformat_latin1_out();
    test_reformat_latin1_nul();
    test_reformat_latin1_markup();
    test_reformat_latin1_io();
    test_reader_utf8_strict_errors();
    test_reader_utf8_strict_wellformed();
    test_xml_utf8_strict_flag_shape();
    test_reformat_utf8_strict();
    test_reformat_keep_blanks();
    test_reformat_drop_markup();
    test_reformat_latin1_across_drain();

    return test_print_results();
}

AXL_APP(test_xml_main)
