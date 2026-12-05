/** @file axl-test-mem.c
    Unit tests for AxlMem — allocation wrappers and debug features.
**/

#include "axl-test.h"
#include <axl/axl-log.h>
#include <axl/axl-mem.h>
#include <axl/axl-runtime.h>   /* axl_tpl_raise: the refusal tests */
#include <axl/axl-str.h>       /* axl_snprintf, axl_strcmp */
#include <uefi/axl-uefi.h>     /* a TPL_NOTIFY event to preempt with */

#include "src/mem/axl-mem-internal.h"   /* preemption seam + audit */

static inline int
test_memcmp(const void *a, const void *b, size_t n)
{
    const uint8_t *pa = (const uint8_t *)a;
    const uint8_t *pb = (const uint8_t *)b;
    for (size_t i = 0; i < n; i++) {
        if (pa[i] != pb[i]) {
            return (int)pa[i] - (int)pb[i];
        }
    }
    return 0;
}

// ---------------------------------------------------------------------------
// POSIX API tests
// ---------------------------------------------------------------------------

static void
test_malloc(void)
{
    void *p;
    uint8_t *b;
    size_t i;

    // Basic allocation
    p = axl_malloc(64);
    test_check(p != NULL, "malloc: returns non-NULL");

    // Write and read back
    b = (uint8_t *)p;
    for (i = 0; i < 64; i++) {
        b[i] = (uint8_t)(i & 0xFF);
    }
    test_check(b[0] == 0 && b[63] == 63, "malloc: write/read back");

    axl_free(p);

    // NULL free is safe
    axl_free(NULL);
    test_survived("free(NULL): no crash");
}

static void
test_calloc(void)
{
    uint8_t *p;
    size_t i;
    bool all_zero;

    p = (uint8_t *)axl_calloc(16, 8);
    test_check(p != NULL, "calloc: returns non-NULL");

    all_zero = true;
    for (i = 0; i < 128; i++) {
        if (p[i] != 0) {
            all_zero = false;
            break;
        }
    }
    test_check(all_zero, "calloc: zeroed memory");

    axl_free(p);
}

static void
test_realloc(void)
{
    uint8_t *p;
    void *p2;

    // Grow and preserve data
    p = (uint8_t *)axl_malloc(32);
    axl_memset(p, 0xAB, 32);
    p = (uint8_t *)axl_realloc(p, 128);
    test_check(p != NULL, "realloc: grows non-NULL");
    test_check(p[0] == 0xAB && p[31] == 0xAB, "realloc: preserves data");
    axl_free(p);

    // realloc(NULL, n) acts as malloc
    p2 = axl_realloc(NULL, 64);
    test_check(p2 != NULL, "realloc(NULL, n): acts as malloc");
    axl_free(p2);

    // realloc(ptr, 0) acts as free
    p2 = axl_malloc(64);
    p2 = axl_realloc(p2, 0);
    test_check(p2 == NULL, "realloc(ptr, 0): returns NULL");
}

static void
test_strdup(void)
{
    char *s;

    s = axl_strdup("hello");
    test_check(s != NULL, "strdup: non-NULL");
    test_check(axl_strcmp(s, "hello") == 0, "strdup: copies string");
    axl_free(s);

    s = axl_strdup(NULL);
    test_check(s == NULL, "strdup(NULL): returns NULL");
}

static void
test_memdup(void)
{
    uint8_t src[8] = { 1, 2, 3, 4, 5, 6, 7, 8 };
    uint8_t *dst;

    dst = (uint8_t *)axl_memdup(src, sizeof(src));
    test_check(dst != NULL, "memdup: non-NULL");
    test_check(test_memcmp(dst, src, sizeof(src)) == 0, "memdup: copies bytes");
    axl_free(dst);

    dst = (uint8_t *)axl_memdup(NULL, 16);
    test_check(dst == NULL, "memdup(NULL): returns NULL");
}

// ---------------------------------------------------------------------------
// axl_new / axl_new_array macro tests
// ---------------------------------------------------------------------------

/* The first ERROR the "mem" domain emits, verbatim (the dispatcher forbids
   allocating here, so a static buffer). */
static char g_huge_msg[192];
static bool g_huge_seen;

static void
huge_msg_handler(
    int                level,
    const char        *domain,
    const char        *message,
    const AxlRealtime *stamp,
    void              *data
    )
{
    (void)level; (void)domain; (void)stamp; (void)data;
    if (g_huge_seen || message == NULL) {
        return;
    }
    g_huge_seen = true;
    axl_strlcpy(g_huge_msg, message, sizeof(g_huge_msg));
}

/* A request over PTRDIFF_MAX is refused (NULL), never rounded into a small
   block. Before 2026-11-16 the size_t alignment and the header added to the
   request wrapped, so axl_malloc(SIZE_MAX) returned a HEADER-sized block and
   reported success -- a short buffer for any caller sizing an allocation
   from untrusted input -- and a size just short of that wrap hung the
   firmware's own pool allocator. Each size below fails a different way
   without the bound. */
static void
test_huge_sizes(void)
{
    static const struct {
        size_t      size;
        const char *what;
    } huge[] = {
        { SIZE_MAX,       "SIZE_MAX (the alignment wraps)" },
        { SIZE_MAX - 7,   "SIZE_MAX-7 (aligns to 0)" },
        { SIZE_MAX - 8,   "SIZE_MAX-8 (aligned; the header wraps)" },
        { SIZE_MAX - 64,  "SIZE_MAX-64 (the header and fence wrap)" },
        { SIZE_MAX - 256, "SIZE_MAX-256 (the FIRMWARE's pool wrapped)" },
        { (size_t)PTRDIFF_MAX + 1, "PTRDIFF_MAX+1 (the bound, glibc's)" },
    };
    char label[96];
    for (size_t i = 0; i < sizeof(huge) / sizeof(huge[0]); i++) {
        void *p = axl_malloc(huge[i].size);
        axl_snprintf(label, sizeof(label), "malloc(%s): NULL", huge[i].what);
        test_check(p == NULL, label);
        axl_free(p);   /* the old wrap's small block, so a RED run leaks nothing */
    }

    void *c = axl_calloc(1, SIZE_MAX);
    test_check(c == NULL, "calloc(1, SIZE_MAX): NULL");
    axl_free(c);

    /* The bound itself, by what it SAYS: a loosened bound would send
       PTRDIFF_MAX+1 to the firmware, which also returns NULL (an ordinary
       out-of-memory) -- only the refusal line tells the two apart. */
    g_huge_msg[0] = '\0';
    g_huge_seen = false;
    test_check(axl_log_add_domain_handler("mem", AXL_LOG_ERROR, huge_msg_handler, NULL) == AXL_OK,
               "huge: capture handler installed");
    size_t refuse_line = __LINE__ + 1;
    void *b = axl_malloc((size_t)PTRDIFF_MAX + 1);
    axl_log_remove_handler(huge_msg_handler);
    axl_free(b);
    char want[160];
    axl_snprintf(want, sizeof(want),
                 "axl_malloc(%zu) refused at %s:%zu: larger than any block",
                 (size_t)PTRDIFF_MAX + 1, __FILE__, refuse_line);
    test_check(b == NULL && axl_strcmp(g_huge_msg, want) == 0,
               "malloc(PTRDIFF_MAX+1): refused, said exactly");

    /* The largest size the bound lets through still returns -- NULL, from
       the firmware, never a hang (the header added to it is over the
       bound, which axl_backend_alloc enforces for every pool request). */
    void *edge = axl_malloc((size_t)PTRDIFF_MAX);
    test_check(edge == NULL, "malloc(PTRDIFF_MAX): NULL, and returned");
    axl_free(edge);

    /* A refused request is not a call that could have run: the injected
       failure belongs to the next real one. */
    axl_mem_fail_next_alloc(1);
    void *r1 = axl_malloc(SIZE_MAX);
    void *r2 = axl_malloc(16);
    test_check(r1 == NULL && r2 == NULL,
               "huge: a refused request leaves the fault-injection countdown for the next call");
    axl_free(r1);
    axl_free(r2);
    axl_mem_fail_next_alloc(0);

    /* No page-count case here: EDK2's AllocatePages already refuses a count
       past its address space, so a test of axl_alloc_pages' own bound would
       pass with or without it (see the bound's comment in axl-mem.c). */

    uint8_t *keep = axl_malloc(16);
    test_check(keep != NULL, "realloc huge: a block to grow");
    if (keep != NULL) {
        keep[0] = 0x5A;
        keep[15] = 0xA5;
        void *r = axl_realloc(keep, SIZE_MAX);
        test_check(r == NULL, "realloc(p, SIZE_MAX): NULL");
        if (r == NULL) {
            test_check(keep[0] == 0x5A && keep[15] == 0xA5,
                       "realloc(p, SIZE_MAX): p kept intact");
            axl_free(keep);
        } else {
            axl_free(r);
        }
    }
}

static void
test_new_macros(void)
{
    typedef struct { uint32_t a; uint32_t b; } TestStruct;
    TestStruct *s;
    TestStruct *a;

    s = axl_new(TestStruct);
    test_check(s != NULL, "axl_new: non-NULL");
    test_check(s->a == 0 && s->b == 0, "axl_new: zeroed");
    axl_free(s);

    a = axl_new_array(TestStruct, 4);
    test_check(a != NULL, "axl_new_array: non-NULL");
    test_check(a[3].a == 0 && a[3].b == 0, "axl_new_array: zeroed");
    axl_free(a);
}

// ---------------------------------------------------------------------------
// Debug feature tests
// ---------------------------------------------------------------------------

static void
test_debug_features(void)
{
#ifdef AXL_MEM_DEBUG
    uint8_t *p;
    bool all_da;
    size_t i;

    // Alloc fill: fresh malloc'd memory should be 0xDA. Failure
    // here is almost always a stale RELEASE-mode axl-mem.o being
    // reused in a DEBUG build (the .o cache key doesn't include
    // BUILD mode); see scripts/install.sh's BUILD-segregated
    // prefix for the install-side guard.
    p = (uint8_t *)axl_malloc(32);
    all_da = true;
    size_t bad_index = 0;
    uint8_t bad_value = 0;
    for (i = 0; i < 32; i++) {
        if (p[i] != 0xDA) {
            all_da = false;
            bad_index = i;
            bad_value = p[i];
            break;
        }
    }
    if (!all_da) {
        axl_printf("    (debug-fill failure: byte[%zu]=0x%02x; "
                   "likely stale RELEASE-mode .o in libaxl.a -- "
                   "delete the build tree and rebuild)\n",
                   bad_index, bad_value);
    }
    test_check(all_da, "debug: alloc fill 0xDA");
    axl_free(p);

    // Fence check on valid pointer
    p = (uint8_t *)axl_malloc(64);
    test_check(axl_mem_check(p), "debug: fence check valid");
    axl_free(p);

#else
    /* RELEASE: axl_mem_check always returns true, so only one of the DEBUG
       branch's two assertions has an analogue here. The second is DECLARED
       skipped rather than padded with an invented pass, which keeps the
       cross-build-mode count stable the same way without claiming a result. */
    test_check(axl_mem_check(NULL), "release: axl_mem_check returns true");
    test_skip_n(1, "mem release: leak accounting (AXL_MEM_DEBUG not set)");
#endif
}

static void
test_stats(void)
{
    AxlMemStats before;
    AxlMemStats after;
    AxlMemStats final;
    void *p;

    axl_mem_get_stats(&before);

    p = axl_malloc(100);
    axl_mem_get_stats(&after);
    test_check(after.count == before.count + 1, "stats: count increments on alloc");
    test_check(after.bytes == before.bytes + 100, "stats: bytes increments on alloc");

    axl_free(p);
    axl_mem_get_stats(&final);
    test_check(final.count == before.count, "stats: count decrements on free");
    test_check(final.bytes == before.bytes, "stats: bytes decrements on free");
}

/* First WARNING the "mem" domain emits, captured verbatim. The handler
 * runs inside the log dispatcher, which is not re-entrant and forbids
 * allocating — axl_strlcpy into a static buffer is all it does. */
static char g_leak_hdr[192];
static bool g_leak_hdr_seen;

static void
leak_hdr_handler(
    int                level,
    const char        *domain,
    const char        *message,
    const AxlRealtime *stamp,
    void              *data
    )
{
    (void)level; (void)domain; (void)stamp; (void)data;
    if (g_leak_hdr_seen || message == NULL) {
        return;
    }
    g_leak_hdr_seen = true;
    axl_strlcpy(g_leak_hdr, message, sizeof(g_leak_hdr));
}

static void
test_leak_dump(void)
{
    /* Pin the header axl_mem_dump_leaks() prints, EXACTLY.
     *
     * The blocks it lists here are the AXL runtime's own bookkeeping
     * (argv, registry slot array, atexit slot array) — alive, not
     * leaked, released at teardown. That is precisely why this report
     * must stay distinguishable from the teardown one: the QEMU harness
     * (test_check_leaks in test/integration/common-test.sh) fails a run
     * on "=== AxlMem leak report:" and MUST NOT fail on this line. The
     * "(live allocations)" infix is what keeps the two apart, so it is
     * asserted here rather than left to a comment. */
    AxlMemStats  live;
    char         expect[192];

    g_leak_hdr[0]   = '\0';
    g_leak_hdr_seen = false;
    test_check(axl_log_add_domain_handler("mem", AXL_LOG_WARNING,
                                          leak_hdr_handler, NULL) == AXL_OK,
               "leak dump: capture handler installed");

    axl_mem_get_stats(&live);
    axl_mem_dump_leaks();
    axl_log_remove_handler(leak_hdr_handler);

#ifdef AXL_MEM_DEBUG
    axl_snprintf(expect, sizeof(expect),
                 "=== AxlMem leak report (live allocations): "
                 "%zu allocations, %zu bytes ===",
                 live.count, live.bytes);
    test_check(live.count > 0,
               "leak dump: the runtime's own state is alive at the call site");
    test_check(axl_strcmp(g_leak_hdr, expect) == 0,
               "leak dump: header carries the (live allocations) infix");
#else
    /* RELEASE: the whole report compiles out, so nothing reaches the
       handler. Two assertions to balance the DEBUG branch's two (per
       feedback_balancer_count) — and both are real, not padding. */
    (void)expect;
    test_check(!g_leak_hdr_seen,
               "release: dump_leaks emits no report");
    test_check(g_leak_hdr[0] == '\0',
               "release: dump_leaks leaves the capture buffer untouched");
#endif
}

#ifdef AXL_MEM_DEBUG
/* Every line of a live report, for the multi-chunk test. Stores only. */
#define LEAK_LINES_MAX  256
static char   g_leak_lines[LEAK_LINES_MAX][128];
static size_t g_leak_nlines;

static void
leak_lines_handler(
    int                level,
    const char        *domain,
    const char        *message,
    const AxlRealtime *stamp,
    void              *data
    )
{
    (void)level; (void)domain; (void)stamp; (void)data;
    if (message != NULL && g_leak_nlines < LEAK_LINES_MAX) {
        axl_strlcpy(g_leak_lines[g_leak_nlines], message,
                    sizeof(g_leak_lines[0]));
    }
    g_leak_nlines++;
}
#endif // AXL_MEM_DEBUG

/* The report is copied out of the list a chunk at a time (it may not log
   while holding it), so a report longer than one chunk must still list
   every block once, in order, with its index running on across chunks. */
static void
test_leak_dump_chunks(void)
{
#ifdef AXL_MEM_DEBUG
    enum { N = 40 };              /* two and a half chunks of 16 */
    void   *blk[N];
    int     line[N];
    char    want[128];
    size_t  i;
    size_t  exact = 0;
    bool    ended = false;

    for (i = 0; i < N; i++) {
        blk[i]  = axl_malloc(1000 + i);
        line[i] = __LINE__ - 1;
    }

    g_leak_nlines = 0;
    test_check(axl_log_add_domain_handler("mem", AXL_LOG_WARNING,
                                          leak_lines_handler, NULL) == AXL_OK,
               "leak chunks: capture handler installed");
    axl_mem_dump_leaks();
    axl_log_remove_handler(leak_lines_handler);

    /* Newest first: the last block allocated is entry [0]. Lines are
       header, entries, end -- so entry k is line k + 1. */
    for (i = 0; i < N; i++) {
        size_t k = N - 1 - i;
        axl_snprintf(want, sizeof(want), "  [%zu] %zu bytes at %p - %s:%d",
                     k, (size_t)(1000 + i), blk[i], __FILE__, line[i]);
        if (k + 1 < g_leak_nlines && k + 1 < LEAK_LINES_MAX
            && axl_strcmp(g_leak_lines[k + 1], want) == 0) {
            exact++;
        } else if (exact == i) {
            axl_printf("      first mismatch: want \"%s\"\n", want);
        }
    }
    if (g_leak_nlines >= 1 && g_leak_nlines <= LEAK_LINES_MAX) {
        ended = axl_strcmp(g_leak_lines[g_leak_nlines - 1],
                           "=== end leak report ===") == 0;
    }
    test_check(exact == N,
               "leak chunks: all 40 blocks listed, in order, across chunks");
    test_check(ended, "leak chunks: report ends with its end line");

    for (i = 0; i < N; i++) {
        axl_free(blk[i]);
    }
#else
    test_skip_n(3, "mem release: leak report (AXL_MEM_DEBUG not set)");
#endif
}

// ---------------------------------------------------------------------------
// OOM fault injection — exercise error paths without a real OOM
// ---------------------------------------------------------------------------

static void
test_oom_allocator_primitives(void)
{
    void *p;
    char *s;

    // axl_malloc: first call after fail_next_alloc(1) returns NULL.
    axl_mem_fail_next_alloc(1);
    p = axl_malloc(16);
    test_check(p == NULL, "oom: axl_malloc returns NULL on injected failure");

    // After failure fires, counter is back to 0 — next alloc succeeds.
    p = axl_malloc(16);
    test_check(p != NULL, "oom: allocation succeeds after injected failure clears");
    axl_free(p);

    // fail_next_alloc(3) lets the first two through, fails the third.
    axl_mem_fail_next_alloc(3);
    void *a = axl_malloc(16);
    void *b = axl_malloc(16);
    void *c = axl_malloc(16);
    test_check(a != NULL && b != NULL, "oom: first 2 of 3 succeed");
    test_check(c == NULL, "oom: 3rd alloc fails as requested");
    axl_free(a);
    axl_free(b);

    // fail_next_alloc(0) is a no-op — allocations still succeed.
    axl_mem_fail_next_alloc(0);
    p = axl_malloc(16);
    test_check(p != NULL, "oom: fail_next_alloc(0) is a no-op");
    axl_free(p);

    // axl_calloc routes through axl_malloc_impl — also affected.
    axl_mem_fail_next_alloc(1);
    p = axl_calloc(4, 8);
    test_check(p == NULL, "oom: axl_calloc returns NULL on injected failure");

    // axl_realloc(NULL, size) is equivalent to malloc — also affected.
    axl_mem_fail_next_alloc(1);
    p = axl_realloc(NULL, 32);
    test_check(p == NULL, "oom: axl_realloc(NULL, n) returns NULL on injected failure");

    // axl_realloc of an existing block: the NEW alloc fails, the
    // ORIGINAL block must be preserved (POSIX-style realloc contract).
    void *orig = axl_malloc(16);
    test_check(orig != NULL, "oom: realloc preserves original — setup");
    axl_mem_fail_next_alloc(1);
    p = axl_realloc(orig, 1024);
    test_check(p == NULL, "oom: axl_realloc returns NULL on injected failure");
    // orig is still valid — write into it without tripping fences.
    ((char *)orig)[0] = 'x';
    test_check(axl_mem_check(orig), "oom: realloc failure leaves original intact");
    axl_free(orig);

    // axl_strdup routes through axl_malloc_impl — also affected.
    axl_mem_fail_next_alloc(1);
    s = axl_strdup("hello");
    test_check(s == NULL, "oom: axl_strdup returns NULL on injected failure");

    // axl_memdup routes through axl_malloc_impl — also affected.
    axl_mem_fail_next_alloc(1);
    p = axl_memdup("ABCD", 4);
    test_check(p == NULL, "oom: axl_memdup returns NULL on injected failure");

    // Confirm counter is cleared — no lingering injection.
    p = axl_malloc(16);
    test_check(p != NULL, "oom: state fully cleared at end");
    axl_free(p);
}

// ---------------------------------------------------------------------------
// Container macros
// ---------------------------------------------------------------------------

typedef struct {
    uint32_t  signature;
    int       value;
    char      name[16];
} TestContainer;

typedef struct {
    int  header;
    int  middle;
    int  trailer;
} TestOffsets;

static void
test_container_macros(void)
{
    /* AXL_SIGNATURE_32 */
    uint32_t sig = AXL_SIGNATURE_32('T', 'E', 'S', 'T');
    test_check(sig == (uint32_t)('T' | ('E' << 8) | ('S' << 16) | ('T' << 24)),
               "sig32: TEST encodes correctly");

    uint32_t sig2 = AXL_SIGNATURE_32('W', 'D', 'F', 'S');
    test_check((sig2 & 0xFF) == 'W', "sig32: first byte is 'W'");
    test_check(((sig2 >> 24) & 0xFF) == 'S', "sig32: last byte is 'S'");

    /* AXL_CONTAINER_OF — member at offset 0 */
    TestContainer tc;
    tc.signature = sig;
    tc.value = 42;
    TestContainer *recovered = AXL_CONTAINER_OF(&tc.signature, TestContainer, signature);
    test_check(recovered == &tc, "container_of: offset-0 member");
    test_check(recovered->value == 42, "container_of: access via recovered ptr");

    /* AXL_CONTAINER_OF — member at non-zero offset */
    TestContainer *from_name = AXL_CONTAINER_OF(&tc.name, TestContainer, name);
    test_check(from_name == &tc, "container_of: non-zero offset member");

    /* AXL_CONTAINER_OF — middle member */
    TestOffsets to;
    to.header = 1;
    to.middle = 2;
    to.trailer = 3;
    TestOffsets *from_mid = AXL_CONTAINER_OF(&to.middle, TestOffsets, middle);
    test_check(from_mid == &to, "container_of: middle member");
    test_check(from_mid->trailer == 3, "container_of: access trailer via middle");
}

// ---------------------------------------------------------------------------
// Free quarantine — catching the defect the leak report cannot see
// ---------------------------------------------------------------------------

static void
test_quarantine(void)
{
#ifdef AXL_MEM_DEBUG
    size_t   before;
    size_t   after;
    uint8_t *p;
    uint8_t *held;
    int      i;

    /* A clean alloc/free cycle through the quarantine must report
       nothing. Without this the "detected a corruption" assertions
       below would pass for a quarantine that flags everything. */
    axl_mem_set_quarantine(8);
    before = axl_mem_corruption_count();
    for (i = 0; i < 24; i++) {
        p = (uint8_t *)axl_malloc(16);
        axl_free(p);
    }
    axl_mem_set_quarantine(0);
    test_check(axl_mem_corruption_count() == before,
               "quarantine: clean alloc/free churn reports no corruption");

    /* Use-after-free WRITE, caught when the block is evicted. The
       block must still be held at the moment of the write, so the
       ring is drained only afterwards. */
    axl_mem_set_quarantine(8);
    before = axl_mem_corruption_count();
    held = (uint8_t *)axl_malloc(32);
    axl_free(held);
    held[7] = 0x5A;                       /* deliberate use-after-free */
    axl_mem_set_quarantine(0);            /* drain -> eviction checks the fill */
    after = axl_mem_corruption_count();
    test_check(after == before + 1,
               "quarantine: use-after-free write detected on eviction");

    /* Double free: the block is still quarantined, so the second free
       is refused rather than releasing the pool twice. */
    axl_mem_set_quarantine(8);
    before = axl_mem_corruption_count();
    p = (uint8_t *)axl_malloc(24);
    axl_free(p);
    axl_free(p);                          /* deliberate double free */
    after = axl_mem_corruption_count();
    test_check(after == before + 1,
               "quarantine: double free refused and counted");
    axl_mem_set_quarantine(0);

    /* Quarantined blocks are NOT leaks: they have left the live list,
       so holding them must not move the allocation count. A quarantine
       that inflated the leak report would fail every run. */
    {
        AxlMemStats qbefore;
        AxlMemStats qafter;
        axl_mem_set_quarantine(8);
        axl_mem_get_stats(&qbefore);
        p = (uint8_t *)axl_malloc(48);
        axl_free(p);
        axl_mem_get_stats(&qafter);
        test_check(qafter.count == qbefore.count,
                   "quarantine: held block does not count as live");
        axl_mem_set_quarantine(0);
    }

    /* No "disabled" sub-test. The only discriminating probe would be
       that a double free goes UNCAUGHT with the quarantine off — which
       means performing a real double free, corrupting the pool to prove
       a negative. The weaker probes that remain (re-reading an unchanged
       counter, or re-checking that the live count balances) pass just as
       well for an implementation that ignores set_quarantine(0)
       entirely, so they are absent rather than present-and-hollow.
       set_quarantine(0)'s drain IS covered — every assertion above
       depends on it to force eviction. */

    /* Restore the build default so anything appended after this test —
       and every later test binary sharing the image — runs with the
       quarantine the library actually ships with. */
    axl_mem_set_quarantine(16);
#else
    /* RELEASE has no fences, no fill and no quarantine, so three of the
       four DEBUG assertions have no analogue. Declared skipped rather
       than padded with invented passes. */
    axl_mem_set_quarantine(8);
    test_check(axl_mem_corruption_count() == 0,
               "release: corruption count is always zero");
    test_skip_n(3, "mem release: quarantine (AXL_MEM_DEBUG not set)");
#endif
}

// ---------------------------------------------------------------------------
// Preemption at raised TPL
//
// Library code allocates from event notifies at TPL_CALLBACK and
// TPL_NOTIFY (AxlLoop callbacks, the console input registry), and such a
// notify can land in the middle of a foreground allocation. A timer
// interrupt lands there only by chance, so the test makes it certain: the
// seam's hook SIGNALS a TPL_NOTIFY event from the middle of a list update.
// Unguarded, the firmware dispatches that notify before SignalEvent
// returns -- inside the update, exactly as an interrupt would. Guarded, the
// notify waits for AxlMem to restore the TPL.
// ---------------------------------------------------------------------------

#ifdef AXL_MEM_DEBUG

typedef struct {
    EFI_EVENT           event;
    AxlMemPreemptPoint  point;    ///< which half-update to fire in
    bool                fired;    ///< the hook signalled
    bool                audit_mid; ///< _axl_mem_audit() from inside the update
    void               *got;      ///< what the notify allocated
} PreemptCtx;

static PreemptCtx preempt_ctx;

/* The notify: a TPL_NOTIFY context allocating, as a loop callback does. */
static
void
EFIAPI
preempt_notify(
    EFI_EVENT  event,
    void      *context
    )
{
    PreemptCtx *ctx = (PreemptCtx *)context;
    void       *scratch;

    (void)event;
    /* A free at TPL_NOTIFY too -- into the quarantine, evicting -- as the
       console key-notify registry does from its own notify. */
    scratch  = axl_malloc(16);
    axl_free(scratch);
    ctx->got = axl_malloc(40);
}

/* One-shot: disarms before signalling, so the notify's own allocation
   does not fire it again. Runs inside AxlMem's critical section, so it
   only signals (legal at TPL_HIGH_LEVEL) and stores. */
static
void
preempt_hook(
    AxlMemPreemptPoint  point
    )
{
    if (point != preempt_ctx.point) {
        return;
    }
    _axl_mem_set_preempt_hook(NULL);
    preempt_ctx.fired     = true;
    preempt_ctx.audit_mid = _axl_mem_audit();
    gBS->SignalEvent(preempt_ctx.event);
}

/* Arm the hook for @a point and create the notify event. */
static
bool
preempt_arm(
    AxlMemPreemptPoint  point
    )
{
    preempt_ctx.point = point;
    preempt_ctx.fired     = false;
    preempt_ctx.audit_mid = true;
    preempt_ctx.got       = NULL;
    if (EFI_ERROR(gBS->CreateEvent(EVT_NOTIFY_SIGNAL, TPL_NOTIFY,
                                   preempt_notify, &preempt_ctx,
                                   &preempt_ctx.event))) {
        return false;
    }
    _axl_mem_set_preempt_hook(preempt_hook);
    return true;
}

static
void
preempt_disarm(
    void
    )
{
    _axl_mem_set_preempt_hook(NULL);
    gBS->CloseEvent(preempt_ctx.event);
}

#endif // AXL_MEM_DEBUG

static void
test_preempt(void)
{
#ifdef AXL_MEM_DEBUG
    AxlMemStats  before;
    AxlMemStats  after;
    void        *a;

    /* The audit is the detector every assertion below relies on, so it
       is proved both ways: it passes on an idle allocator, and (below)
       it FAILS when called from inside a half-done insert, where the list
       is torn by construction. */
    test_check(_axl_mem_audit(), "preempt: audit passes on an idle allocator");

    /* A notify allocating while the foreground is half-way through linking
       a new block. Unguarded, the notify's block is linked under the old
       head and then orphaned when the foreground moves the head: a live
       allocation the leak report can never list. */
    axl_mem_get_stats(&before);
    if (!preempt_arm(AXL_MEM_PREEMPT_LIST_INSERT)) {
        test_skip_n(8, "preempt: CreateEvent failed");
        return;
    }
    a = axl_malloc(24);
    preempt_disarm();
    test_check(preempt_ctx.fired && preempt_ctx.got != NULL,
               "preempt insert: notify fired mid-update and allocated");
    test_check(!preempt_ctx.audit_mid,
               "preempt insert: control -- the audit sees the half-done insert");
    test_check(_axl_mem_audit(),
               "preempt insert: list and counters consistent after a notify "
               "allocated mid-insert");
    /* Freed notify-block first: on a torn list this order leaves the list
       whole again rather than dangling, so a RED run reports instead of
       wedging the rest of the binary. */
    axl_free(preempt_ctx.got);
    axl_free(a);
    axl_mem_get_stats(&after);
    test_check(after.count == before.count && after.bytes == before.bytes,
               "preempt insert: counters return to baseline");

    /* A notify allocating while the foreground is half-way through
       unlinking the head. Unguarded, the foreground then writes NULL over
       the back-link the notify just set. */
    a = axl_malloc(24);           /* the head, which is what we free */
    if (!preempt_arm(AXL_MEM_PREEMPT_LIST_REMOVE)) {
        axl_free(a);
        test_skip_n(4, "preempt: CreateEvent failed");
        return;
    }
    axl_free(a);
    preempt_disarm();
    test_check(preempt_ctx.fired && preempt_ctx.got != NULL,
               "preempt remove: notify fired mid-update and allocated");
    test_check(!preempt_ctx.audit_mid,
               "preempt remove: control -- the audit sees the half-done remove");
    test_check(_axl_mem_audit(),
               "preempt remove: list and counters consistent after a notify "
               "allocated mid-remove");
    axl_free(preempt_ctx.got);
    axl_mem_get_stats(&after);
    test_check(after.count == before.count && after.bytes == before.bytes,
               "preempt remove: counters return to baseline");
#else
    test_skip_n(9, "mem release: preemption seam (AXL_MEM_DEBUG not set)");
#endif
}

/* Above TPL_NOTIFY the firmware pool may not be called at all (UEFI 2.11
   Table 7.3; EDK2 takes its pool lock at TPL_NOTIFY and ASSERTs on a raise
   from above it). AxlMem refuses rather than hand the firmware a call that
   hangs, and reports the refusal on the next call made where logging is
   legal -- logging at TPL_HIGH_LEVEL hangs too. */
static void
test_tpl_refusal(void)
{
    AxlMemStats  before;
    AxlMemStats  mid;
    AxlMemStats  after;
    unsigned     prev;
    void        *keep;
    void        *refused;
    void        *legal;
    int          line;
    size_t       hits_while_raised;
    size_t       hits_at_notify;
    void        *at_notify;
    size_t       hits_after_first;
    size_t       hits_after_second;
    char         got[sizeof(test_log_quiet_first_msg)];
    char         want[512];

    keep = axl_malloc(16);
    axl_mem_get_stats(&before);

    test_log_quiet_begin("mem");

    prev = axl_tpl_raise(AXL_TPL_HIGH_LEVEL);
    refused = axl_malloc(16);
    line    = __LINE__ - 1;
    axl_free(keep);                       /* refused too: still live */
    axl_tpl_restore(prev);
    axl_mem_get_stats(&mid);

    /* No line yet: the refusal was made where nothing may log. */
    hits_while_raised = test_log_quiet_hits;

    /* Allocation is legal at TPL_NOTIFY, AxlMem's logging is not (a record
       reaches every sink, and a file sink may not run above TPL_CALLBACK).
       So a call at TPL_NOTIFY succeeds and the report waits. */
    prev = axl_tpl_raise(AXL_TPL_NOTIFY);
    at_notify = axl_malloc(8);
    axl_free(at_notify);
    axl_tpl_restore(prev);
    hits_at_notify = test_log_quiet_hits;

    legal = axl_malloc(8);                /* the first legal call reports */
    axl_free(legal);
    hits_after_first = test_log_quiet_hits;
    axl_strlcpy(got, test_log_quiet_first_msg, sizeof(got));

    legal = axl_malloc(8);                /* ...and only the first */
    axl_free(legal);
    hits_after_second = test_log_quiet_hits;

    test_log_quiet_abort();

    test_check(refused == NULL, "tpl: axl_malloc above TPL_NOTIFY returns NULL");
    if (refused != NULL) {
        axl_free(refused);
    }
    test_check(mid.count == before.count && mid.bytes == before.bytes,
               "tpl: refused free leaves the block live and counted");
    test_check(hits_while_raised == 0, "tpl: nothing logged while raised");
    test_check(at_notify != NULL, "tpl: axl_malloc at TPL_NOTIFY is allowed");
    test_check(hits_at_notify == 0,
               "tpl: the report waits out a call at TPL_NOTIFY");
    axl_snprintf(want, sizeof(want),
                 "refused 2 call(s) above TPL_NOTIFY; first: axl_malloc at %s:%d",
                 __FILE__, line);
    if (axl_strcmp(got, want) != 0) {
        axl_printf("      got:  %s\n      want: %s\n", got, want);
    }
    test_check(hits_after_first == 1 && axl_strcmp(got, want) == 0,
               "tpl: first legal call reports the refusals, exactly");
    test_check(hits_after_second == 1, "tpl: the report is not repeated");

    axl_free(keep);                       /* now legal */
    axl_mem_get_stats(&after);
    test_check(after.count == before.count - 1,
               "tpl: the refused block frees normally once the TPL drops");
}


/* A refusal still pending when the program dumps its leaks, or ends, must
   not be lost: axl_mem_dump_leaks() prints it first. And a refused FREE
   names where the block was allocated as exactly that -- the free's own
   location is not known. */
static void
test_tpl_refusal_dump(void)
{
    unsigned  prev;
    void     *blk;
    int       line;
    size_t    hits;
    char      got[sizeof(test_log_quiet_first_msg)];
    char      want[512];

    blk  = axl_malloc(24);
    line = __LINE__ - 1;

    test_log_quiet_begin("mem");
    prev = axl_tpl_raise(AXL_TPL_HIGH_LEVEL);
    axl_free(blk);                        /* refused: the block stays live */
    axl_tpl_restore(prev);
    axl_mem_dump_leaks();                 /* the only call that can log */
    hits = test_log_quiet_hits;
    axl_strlcpy(got, test_log_quiet_first_msg, sizeof(got));
    test_log_quiet_abort();

#ifdef AXL_MEM_DEBUG
    axl_snprintf(want, sizeof(want),
                 "refused 1 call(s) above TPL_NOTIFY; first: axl_free of a "
                 "block allocated at %s:%d", __FILE__, line);
#else
    (void)line;
    axl_snprintf(want, sizeof(want),
                 "refused 1 call(s) above TPL_NOTIFY; first: axl_free");
#endif
    if (axl_strcmp(got, want) != 0) {
        axl_printf("      got:  %s\n      want: %s\n", got, want);
    }
    test_check(hits >= 1 && axl_strcmp(got, want) == 0,
               "tpl: dump_leaks prints a pending refusal first, exactly");

    axl_free(blk);                        /* legal now */
}

/* The page allocator calls the firmware too, and is refused the same way:
   AllocatePages / FreePages are no more legal above TPL_NOTIFY than the
   pool is. Unrefused, the old code hung here. */
static void
test_tpl_refusal_pages(void)
{
    unsigned  prev;
    uint64_t  page = 0;
    uint64_t  got_addr = 0;
    int       rc_alloc;
    int       rc_at;
    int       rc_ok;
    size_t    hits;
    char      got[sizeof(test_log_quiet_first_msg)];

    rc_ok = axl_alloc_pages(1, &page);    /* a real page, to free at HIGH */

    test_log_quiet_begin("mem");
    prev     = axl_tpl_raise(AXL_TPL_HIGH_LEVEL);
    rc_alloc = axl_alloc_pages(1, &got_addr);
    rc_at    = axl_alloc_pages_at(page, 1);
    axl_free_pages(page, 1);              /* refused: the page stays ours */
    axl_tpl_restore(prev);
    axl_mem_dump_leaks();
    hits = test_log_quiet_hits;
    axl_strlcpy(got, test_log_quiet_first_msg, sizeof(got));
    test_log_quiet_abort();

    test_check(rc_ok == AXL_OK, "tpl pages: a page allocates normally");
    test_check(rc_alloc == AXL_ERR && got_addr == 0,
               "tpl pages: axl_alloc_pages above TPL_NOTIFY is refused");
    test_check(rc_at == AXL_ERR,
               "tpl pages: axl_alloc_pages_at above TPL_NOTIFY is refused");
    if (axl_strcmp(got, "refused 3 call(s) above TPL_NOTIFY; first: "
                        "axl_alloc_pages") != 0) {
        axl_printf("      got:  %s\n", got);
    }
    test_check(hits >= 1
               && axl_strcmp(got, "refused 3 call(s) above TPL_NOTIFY; "
                                  "first: axl_alloc_pages") == 0,
               "tpl pages: all three refusals reported, exactly");

    /* The refused free left the page allocated; a legal free must succeed,
       which it could not if the firmware had already released it. */
    if (rc_ok == AXL_OK) {
        test_check(axl_alloc_pages_at(page, 1) == AXL_ERR,
                   "tpl pages: the refused free left the page allocated");
        axl_free_pages(page, 1);
        test_check(axl_alloc_pages_at(page, 1) == AXL_OK,
                   "tpl pages: a legal free then releases it");
        axl_free_pages(page, 1);
    } else {
        test_skip_n(2, "tpl pages: no page to free");
    }
}

// ---------------------------------------------------------------------------
// Firmware-pool memory: axl_free_pool, axl_ucs2_pool_to_utf8
// ---------------------------------------------------------------------------

/* A firmware-pool buffer this large is served straight from pages (EDK2's
   CoreAllocatePoolI: over the largest pool bucket) and its pages go straight
   back on FreePool, so whether it was freed is observable: its first page
   can be claimed with axl_alloc_pages_at only once it has been. */
#define FW_POOL_BYTES  (64u * 1024u)

/* Allocate @a n bytes from the firmware pool, as a vendor protocol would
   for a buffer it hands to its caller. */
static
void *
fw_pool_alloc(
    size_t  n
    )
{
    void *p = NULL;

    if (EFI_ERROR(gBS->AllocatePool(EfiBootServicesData, n, &p))) {
        return NULL;
    }
    return p;
}

/* The page a page-served pool buffer starts in. */
static
uint64_t
fw_pool_page(
    const void  *p
    )
{
    return (uint64_t)(uintptr_t)p & ~(uint64_t)0xFFFu;
}

/* Whether the firmware still owns the page at @a page: if it does not, the
   page is claimed and released again. */
static
bool
fw_page_in_use(
    uint64_t  page
    )
{
    if (axl_alloc_pages_at(page, 1) == AXL_OK) {
        axl_free_pages(page, 1);
        return false;
    }
    return true;
}

static void
test_free_pool(void)
{
    AxlMemStats  before;
    AxlMemStats  after;
    void        *p;
    uint64_t     page;

    /* NULL returns before anything else: even above TPL_NOTIFY it is not
       a refused call, so the next legal call has no refusal to report. */
    {
        unsigned  prev;
        void     *legal;
        size_t    hits;

        test_log_quiet_begin("mem");
        prev = axl_tpl_raise(AXL_TPL_HIGH_LEVEL);
        axl_free_pool(NULL);
        axl_tpl_restore(prev);
        legal = axl_malloc(8);            /* would report a pending refusal */
        axl_free(legal);
        hits = test_log_quiet_hits;
        test_log_quiet_abort();
        test_check(hits == 0, "free_pool(NULL): a no-op, even above TPL_NOTIFY");
    }

    p = fw_pool_alloc(FW_POOL_BYTES);
    test_check(p != NULL, "free_pool: the firmware allocates a pool buffer");
    if (p == NULL) {
        test_skip_n(3, "free_pool: no firmware buffer");
        return;
    }
    page = fw_pool_page(p);
    test_check(fw_page_in_use(page),
               "free_pool: the pool buffer holds its page before the free");

    axl_mem_get_stats(&before);
    axl_free_pool(p);
    axl_mem_get_stats(&after);
    test_check(!fw_page_in_use(page),
               "free_pool: the free returns the buffer to the firmware");
    test_check(after.count == before.count && after.bytes == before.bytes
               && after.total_count == before.total_count,
               "free_pool: the buffer is never counted by AxlMem");
}

/* Above TPL_NOTIFY the firmware pool may not be called: the free is
   refused, the buffer stays allocated, and the refusal is reported like
   axl_free's. */
static void
test_free_pool_tpl_refusal(void)
{
    void      *p;
    uint64_t   page;
    unsigned   prev;
    size_t     hits;
    bool       held;
    char       got[sizeof(test_log_quiet_first_msg)];

    p = fw_pool_alloc(FW_POOL_BYTES);
    if (p == NULL) {
        test_skip_n(3, "free_pool tpl: no firmware buffer");
        return;
    }
    page = fw_pool_page(p);

    test_log_quiet_begin("mem");
    prev = axl_tpl_raise(AXL_TPL_HIGH_LEVEL);
    axl_free_pool(p);                     /* refused: the buffer stays */
    axl_tpl_restore(prev);
    held = fw_page_in_use(page);
    axl_mem_dump_leaks();                 /* reports the pending refusal */
    hits = test_log_quiet_hits;
    axl_strlcpy(got, test_log_quiet_first_msg, sizeof(got));
    test_log_quiet_abort();

    test_check(held, "free_pool tpl: a refused free leaves the buffer allocated");
    if (axl_strcmp(got, "refused 1 call(s) above TPL_NOTIFY; first: "
                        "axl_free_pool") != 0) {
        axl_printf("      got:  %s\n", got);
    }
    test_check(hits >= 1
               && axl_strcmp(got, "refused 1 call(s) above TPL_NOTIFY; "
                                  "first: axl_free_pool") == 0,
               "free_pool tpl: the refusal is reported, exactly");

    axl_free_pool(p);
    test_check(!fw_page_in_use(page),
               "free_pool tpl: a legal free then releases it");
}

/* An AxlMem block handed to axl_free_pool would give the firmware an
   address it never allocated. DEBUG builds recognise a live block and
   refuse it, so it can still be freed the right way. */
static void
test_free_pool_rejects_axl_block(void)
{
#ifdef AXL_MEM_DEBUG
    AxlMemStats  before;
    AxlMemStats  after;
    char        *q;
    int          line;
    size_t       hits;
    char         got[sizeof(test_log_quiet_first_msg)];
    char         want[sizeof(test_log_quiet_first_msg)];

    q = axl_malloc(32);
    line = __LINE__ - 1;
    if (q == NULL) {
        test_skip_n(3, "free_pool misuse: no block");
        return;
    }
    axl_strlcpy(q, "still mine", 32);
    axl_mem_get_stats(&before);

    test_log_quiet_begin("mem");
    axl_free_pool(q);
    hits = test_log_quiet_hits;
    axl_strlcpy(got, test_log_quiet_first_msg, sizeof(got));
    test_log_quiet_abort();
    axl_mem_get_stats(&after);

    axl_snprintf(want, sizeof(want),
                 "axl_free_pool: %p is an AxlMem block from %s:%d; "
                 "free it with axl_free", (void *)q, __FILE__, line);
    if (axl_strcmp(got, want) != 0) {
        axl_printf("      got:  %s\n      want: %s\n", got, want);
    }
    test_check(hits == 1 && axl_strcmp(got, want) == 0,
               "free_pool misuse: an AxlMem block is refused and named, exactly");
    test_check(after.count == before.count
               && axl_strcmp(q, "still mine") == 0,
               "free_pool misuse: the block stays live and intact");
    axl_free(q);
    axl_mem_get_stats(&after);
    test_check(after.count == before.count - 1,
               "free_pool misuse: the block then frees with axl_free");
#else
    test_skip_n(3, "free_pool misuse: DEBUG-only detection");
#endif
}

static void
test_ucs2_pool_to_utf8(void)
{
    /* "h<e-acute>llo <euro>": one, two and three UTF-8 bytes per char. */
    static const unsigned short src[] = {
        'h', 0x00E9, 'l', 'l', 'o', ' ', 0x20AC, 0
    };
    unsigned short *s;
    uint64_t        page;
    char           *out;

    test_check(axl_ucs2_pool_to_utf8(NULL) == NULL,
               "ucs2_pool_to_utf8(NULL): NULL");

    s = (unsigned short *)fw_pool_alloc(FW_POOL_BYTES);
    if (s == NULL) {
        test_skip_n(4, "ucs2_pool_to_utf8: no firmware buffer");
        return;
    }
    for (size_t i = 0; i < sizeof(src) / sizeof(src[0]); i++) {
        s[i] = src[i];
    }
    page = fw_pool_page(s);
    out = axl_ucs2_pool_to_utf8(s);
    test_check(out != NULL
               && axl_strcmp(out, "h\xc3\xa9llo \xe2\x82\xac") == 0,
               "ucs2_pool_to_utf8: converts to UTF-8, exactly");
    test_check(!fw_page_in_use(page),
               "ucs2_pool_to_utf8: the firmware's string is freed");
    axl_free(out);

    /* The input is consumed even when the conversion cannot allocate. */
    s = (unsigned short *)fw_pool_alloc(FW_POOL_BYTES);
    if (s == NULL) {
        test_skip_n(2, "ucs2_pool_to_utf8 OOM: no firmware buffer");
        return;
    }
    s[0] = 'x';
    s[1] = 0;
    page = fw_pool_page(s);
    axl_mem_fail_next_alloc(1);
    out = axl_ucs2_pool_to_utf8(s);
    axl_mem_fail_next_alloc(0);
    test_check(out == NULL, "ucs2_pool_to_utf8 OOM: returns NULL");
    test_check(!fw_page_in_use(page),
               "ucs2_pool_to_utf8 OOM: the firmware's string is still freed");
    axl_free(out);
}

// ---------------------------------------------------------------------------
// Entry point
// ---------------------------------------------------------------------------

int
test_mem_main(int argc, char **argv)
{
    (void)argc; (void)argv;
    test_print_header("AxlMem");

    test_malloc();
    test_calloc();
    test_realloc();
    test_strdup();
    test_memdup();
    test_huge_sizes();
    test_new_macros();
    test_container_macros();
    test_debug_features();
    test_stats();
    test_leak_dump();
    test_leak_dump_chunks();
    test_oom_allocator_primitives();
    test_quarantine();
    test_preempt();
    test_tpl_refusal();
    test_tpl_refusal_dump();
    test_tpl_refusal_pages();
    test_free_pool();
    test_free_pool_tpl_refusal();
    test_free_pool_rejects_axl_block();
    test_ucs2_pool_to_utf8();

    return test_print_results();
}

AXL_APP(test_mem_main)
