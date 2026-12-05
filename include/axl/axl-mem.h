/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-mem.h
 *
 * Memory allocation with dmalloc-inspired debug features.
 *
 * Size-tracking header enables realloc without old_size.
 * DEBUG builds add fence-post guards, alloc/free fill patterns,
 * file/line tracking, and leak reporting.
 *
 * Two allocators, never crossed: axl_malloc'd memory carries a header, so
 * it goes back through axl_free() and never through the firmware's FreePool
 * (axl_free_pool()); a buffer the FIRMWARE allocated and handed over goes
 * back through axl_free_pool() and never through axl_free().
 *
 * **Event notifies.** axl_malloc() and axl_free() are safe to call from
 * an event notify at `TPL_CALLBACK` or `TPL_NOTIFY`, including one that
 * interrupts a foreground allocation: the allocator's bookkeeping is
 * updated with interrupts masked. Above `TPL_NOTIFY`, where the firmware
 * pool may not be called, axl_malloc() returns NULL and axl_free() leaves
 * the block allocated -- and the page functions likewise fail or leave the
 * pages allocated; the refusals are logged by the next call made at
 * `TPL_CALLBACK` or below, or by axl_mem_dump_leaks() and the teardown
 * report if nothing else logs first. The allocator logs nothing above
 * `TPL_CALLBACK`, because a log record reaches every sink and handler,
 * and a file sink or a consumer's handler may not run there. Not for AP
 * code: an AP may not call Boot Services, so AP tasks
 * allocate from an AxlArena instead.
 */

#ifndef AXL_MEM_H
#define AXL_MEM_H

#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>
#include <axl/axl-macros.h>
#include <axl/axl-mem-impl.h>   /* declares the _impl functions
                                    that the axl_malloc / axl_free
                                    macros below expand to */

#ifdef __cplusplus
extern "C" {
#endif

// ---------------------------------------------------------------------------
// Allocation (macros hide the _impl functions — see axl-mem-impl.h)
// ---------------------------------------------------------------------------

/**
 * @brief Allocate @a size bytes of uninitialized memory.
 * @param size number of bytes to allocate
 * @return pointer to allocated memory, or NULL on failure -- including
 *     a call made above `TPL_NOTIFY`, which is refused (see the file
 *     description), and a @a size over `PTRDIFF_MAX`, which is refused
 *     (as glibc refuses it) rather than wrapped into a small block. Free
 *     with axl_free().
 */
#define axl_malloc(size)        axl_malloc_impl((size), __FILE__, __LINE__)

/**
 * @brief Allocate zero-initialized memory for @a count elements
 *     of @a size bytes each.
 * @param count number of elements
 * @param size  size of each element in bytes
 * @return pointer to allocated memory, or NULL on failure.
 *     Free with axl_free().
 */
#define axl_calloc(count, size) axl_calloc_impl((count), (size), __FILE__, __LINE__)

/**
 * @brief Resize a previously allocated block to @a size bytes.
 *
 * Contents are preserved up to the smaller of old and new sizes.
 * If @a ptr is NULL, behaves like axl_malloc().
 *
 * @param ptr  pointer from axl_malloc/axl_calloc/axl_realloc, or NULL
 * @param size new size in bytes
 * @return pointer to reallocated memory, or NULL on failure
 *     (original block is unchanged).
 */
#define axl_realloc(ptr, size)  axl_realloc_impl((ptr), (size), __FILE__, __LINE__)

/**
 * @brief Free memory allocated by axl_malloc, axl_calloc, axl_realloc,
 *     axl_strdup, or axl_memdup. NULL-safe.
 *
 * Called above `TPL_NOTIFY`, the free is refused and the block stays
 * allocated (see the file description); in DEBUG builds its contents
 * have already been overwritten, so do not read it back.
 *
 * @param ptr pointer to free, or NULL
 */
#define axl_free(ptr)           axl_free_impl(ptr)

/**
 * @brief Duplicate a NUL-terminated string.
 * @param s string to duplicate, or NULL
 * @return newly allocated copy, or NULL on failure.
 *     Free with axl_free().
 */
#define axl_strdup(s)           axl_strdup_impl((s), __FILE__, __LINE__)

/**
 * @brief Duplicate @a size bytes of memory from @a src.
 * @param src  source buffer
 * @param size number of bytes to copy
 * @return newly allocated copy, or NULL on failure.
 *     Free with axl_free().
 */
#define axl_memdup(src, size)   axl_memdup_impl((src), (size), __FILE__, __LINE__)

/**
 * @brief Allocate and zero-initialize a single instance of a type.
 *
 * Usage: <tt>MyStruct *p = axl_new(MyStruct);</tt>
 *
 * @param Type the type to allocate (passed as a type name)
 * @return typed pointer, or NULL on failure. Free with axl_free().
 */
#define axl_new(Type)              ((Type *)axl_calloc(1, sizeof (Type)))

/**
 * @brief Allocate and zero-initialize an array of elements.
 *
 * Usage: <tt>int *arr = axl_new_array(int, 100);</tt>
 *
 * @param Type  the type to allocate (passed as a type name)
 * @param Count number of elements
 * @return typed pointer, or NULL on failure. Free with axl_free().
 */
#define axl_new_array(Type, Count) ((Type *)axl_calloc((Count), sizeof (Type)))

// ---------------------------------------------------------------------------
// Container macros
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// Auto-cleanup (RAII) — __attribute__((cleanup))
// ---------------------------------------------------------------------------

/**
 * @brief Auto-free a heap pointer when it goes out of scope.
 *
 * Works with axl_malloc, axl_strdup, axl_memdup, and any pointer
 * freed by axl_free().
 *
 * @code
 * AXL_AUTO_FREE char *s = axl_strdup("hello");
 * if (error) return -1;  // s is freed automatically
 * @endcode
 *
 * IMPORTANT: Always initialize at declaration. Never use with goto
 * that jumps over the declaration. Cleanup runs at scope exit
 * regardless of whether the variable was assigned.
 */
void axl_free_impl(void *ptr);  /* forward decl for cleanup */
static inline void
_axl_auto_free_func(void *p)
{
    axl_free_impl(*(void **)p);
}
#define AXL_AUTO_FREE  __attribute__((cleanup(_axl_auto_free_func)))

// ---------------------------------------------------------------------------
// Utility macros
// ---------------------------------------------------------------------------

/**
 * @brief Get the number of elements in a static array.
 *
 * Only works on actual arrays, not pointers. Produces a compile-time
 * constant suitable for use in static initializers.
 */
#define AXL_ARRAY_SIZE(a)  (sizeof(a) / sizeof((a)[0]))

/**
 * @brief Construct a 32-bit signature from four ASCII characters.
 *
 * Encodes characters in little-endian order. Commonly used for
 * structure validation signatures in UEFI drivers.
 */
#define AXL_SIGNATURE_32(a, b, c, d)  \
    ((uint32_t)(a) | ((uint32_t)(b) << 8) | ((uint32_t)(c) << 16) | ((uint32_t)(d) << 24))

/**
 * @brief Derive a pointer to the enclosing structure from a member pointer.
 *
 * Given a pointer to a struct member, returns a pointer to the
 * containing structure. Equivalent to Linux kernel's container_of
 * and EDK2's CR/BASE_CR macros.
 *
 * @param ptr    pointer to the member
 * @param type   type of the containing structure
 * @param member name of the member within the structure
 */
#define AXL_CONTAINER_OF(ptr, type, member)  \
    ((type *)((char *)(ptr) - __builtin_offsetof(type, member)))

// ---------------------------------------------------------------------------
// Page-aligned allocation (contiguous physical memory)
// ---------------------------------------------------------------------------

/**
 * @brief Allocate contiguous page-aligned memory.
 *
 * Allocates @a count pages (each 4096 bytes) of contiguous physical
 * memory. Suitable for DMA buffers, RAM disks, and other uses
 * requiring physical address alignment.
 *
 * Refused above `TPL_NOTIFY` like axl_malloc() (see the file description).
 *
 * @return AXL_OK on success, AXL_ERR on error or when refused.
 */
int
axl_alloc_pages(
    size_t    count,     ///< number of 4KB pages to allocate
    uint64_t *phys_addr  ///< [out] receives physical address
);

/**
 * @brief Allocate pages at an EXACT physical address.
 *
 * Like #axl_alloc_pages, but the caller names the address instead of
 * receiving one. Allocates @a count pages starting at @a phys_addr, and
 * fails if any page in that range is already owned by someone else.
 *
 * @par What this is for
 * Growing a region IN PLACE. #axl_alloc_pages takes whatever the firmware
 * offers, and UEFI satisfies it DOWNWARD from high memory — so a second
 * call typically lands *below* the first, and two regions obtained that way
 * cannot be treated as one. Anything that must present a single ascending
 * address range (a `sbrk`-style break is the motivating case, since a break
 * that moves backwards is not a break) asks for the pages immediately after
 * the ones it already owns, and gets a contiguous extension or a clean
 * failure.
 *
 * The address must be page-aligned; an unaligned one is rejected rather than
 * rounded, because rounding would hand back a region that does not start
 * where the caller asked.
 *
 * @return AXL_OK on success, AXL_ERR if @a count is 0, @a phys_addr is 0 or
 *     unaligned, the firmware could not give out that exact range, or the
 *     call was made above `TPL_NOTIFY` and refused.
 *     **A failure is ordinary**, not exceptional: the pages after yours may
 *     simply belong to something else, and a caller that can fall back
 *     should.
 *
 * Freed with #axl_free_pages, like any other page allocation.
 */
int
axl_alloc_pages_at(
    uint64_t  phys_addr,  ///< exact page-aligned physical address to allocate at
    size_t    count       ///< number of 4KB pages to allocate
);

/**
 * @brief Free page-aligned memory allocated by axl_alloc_pages.
 *
 * Called above `TPL_NOTIFY`, the free is refused and the pages stay
 * allocated (see the file description).
 */
void
axl_free_pages(
    uint64_t  phys_addr,  ///< physical address from axl_alloc_pages
    size_t    count        ///< number of pages (must match alloc)
);

// ---------------------------------------------------------------------------
// Firmware-pool memory
// ---------------------------------------------------------------------------

/**
 * @brief Free a buffer the FIRMWARE allocated from its pool and handed to
 *     the caller to release. NULL-safe.
 *
 * For memory whose contract is "the caller frees it with FreePool": a
 * third-party protocol's output buffer -- for example the CHAR16 string a
 * device-location protocol's text converter returns. Releasing it here,
 * rather than through `gBS->FreePool` directly, keeps the caller's code
 * free of Boot Services calls. There is intentionally no matching pool
 * allocator: AXL's own memory comes from axl_malloc().
 *
 * The two allocators are NOT interchangeable, in either direction:
 *   - Do not pass memory from axl_malloc(), axl_calloc(), axl_realloc(),
 *     axl_strdup(), axl_memdup() or the `axl_new*` macros here. That block
 *     starts with AxlMem's header, so the firmware would be handed an
 *     address it never gave out. Free it with axl_free(). DEBUG builds
 *     catch this one: a pointer that is a live AxlMem block is refused,
 *     left allocated and logged as an error.
 *   - Do not pass firmware-pool memory to axl_free(). axl_free() reads the
 *     header it expects in front of the pointer, and a firmware buffer has
 *     none.
 *
 * The buffer is not AxlMem's: it never appears in axl_mem_get_stats() or a
 * leak report, before or after this call.
 *
 * Called above `TPL_NOTIFY`, where the firmware pool may not be called, the
 * free is refused and the buffer stays allocated -- a leak, which is
 * recoverable -- and the refusal is reported like axl_free()'s (see the
 * file description).
 */
void
axl_free_pool(
    void  *ptr  ///< buffer the firmware allocated from its pool, or NULL
);

// ---------------------------------------------------------------------------
// Statistics and debugging
// ---------------------------------------------------------------------------

typedef struct {
    size_t  count;
    size_t  bytes;
    size_t  total_count;
    size_t  total_bytes;
} AxlMemStats;

/**
 * @brief Get current allocation statistics.
 */
void axl_mem_get_stats(
    AxlMemStats *stats  ///< [out] receives statistics
);

/**
 * @brief Print all outstanding allocations to the log (debug builds).
 *
 * Each block is reported with its size, file, and line number. No-op in
 * release builds.
 *
 * The blocks listed are the ones ALIVE at the call site, which for a
 * running program is not the same thing as leaked — so the report is
 * headed `=== AxlMem leak report (live allocations): ... ===` to keep it
 * apart from the verdict AXL prints during process teardown, and AXL's
 * own QEMU test harness fails a run only on the latter. Call this freely
 * for diagnostics.
 */
void axl_mem_dump_leaks(void);

/**
 * @brief Leave out the teardown memory verdict when it is clean (debug builds).
 *
 * At teardown a DEBUG image reports its heap: `mem: no leaks detected`, or
 * a `=== AxlMem leak report: N allocations, M bytes ===` block listing
 * every allocation still live. A program incidental to a script -- a wait
 * such as the `sleep` tool between a test's steps -- would put its own
 * clean verdict into a log that a harness reads as the PROGRAM UNDER
 * TEST's, and so vouch for a program that printed none (or push a count
 * of verdicts past what a test expects).
 *
 * With @a quiet true, a clean verdict is not printed. A leak report always
 * is: quiet never hides a leak. Call it early in `main`; the last call
 * before teardown wins, so a path that ends before the call (an argument
 * parse error, `--help`) still prints its verdict. A release build prints
 * no verdict either way, and ignores this; so does a resident driver,
 * which has no teardown verdict to leave out (@ref axl_mem_dump_leaks).
 */
void axl_mem_set_verdict_quiet(
    bool quiet  ///< true: print nothing when nothing leaked
);

/**
 * @brief Validate a heap pointer's fence-post guards (debug builds).
 * @return true if valid, false if corrupted or not an axl_malloc'd pointer.
 *     Always returns true in release builds.
 */
bool axl_mem_check(
    const void *ptr  ///< pointer to validate
);

/**
 * @brief Inject an out-of-memory failure for testing error paths.
 *
 * After calling `axl_mem_fail_next_alloc(N)` with N > 0, the Nth
 * subsequent allocation through the AXL allocator
 * (`axl_malloc`/`axl_calloc`/`axl_realloc`/`axl_strdup`/`axl_memdup`)
 * returns NULL without touching the backend. Allocations before the
 * Nth succeed normally. After the failure fires, the counter resets
 * to 0 (disabled) so subsequent allocations also succeed.
 *
 * @code
 * // Exercise the OOM path of some constructor.
 * axl_mem_fail_next_alloc(1);
 * MyThing *t = my_thing_new();
 * assert(t == NULL);
 * @endcode
 *
 * Pass 0 to disable injection. Available in both DEBUG and
 * RELEASE builds — the cost on the malloc path is one
 * well-predicted branch. The fence/leak-tracking machinery
 * stays DEBUG-only; only the fail-counter is universal.
 */
void axl_mem_fail_next_alloc(
    size_t n  ///< fail the Nth next alloc (1 = next, 0 = disabled)
);

/**
 * @brief Delay the release of freed blocks so a premature free is caught.
 *
 * The leak report can only see memory that was never freed. It is blind
 * by construction to the opposite defect — memory freed too early — and
 * that one is the more dangerous: a block freed while still referenced
 * produces no leak, corrupts quietly, and surfaces somewhere unrelated.
 *
 * With a quarantine of @a blocks, `axl_free` fills the block with
 * `0xDF`, holds it, and hands it back to the firmware only once it is
 * evicted — at which point the fill is re-checked. Two defects become
 * detectable:
 *
 *   - **use-after-free write** — the `0xDF` fill no longer reads back,
 *     reported with the block's original allocation site.
 *   - **double free** — the block is still in the quarantine, so the
 *     second free is refused instead of releasing the pool twice.
 *
 * Both are **windowed, not absolute**: they hold only while the block is
 * still in the ring. Once it has been evicted — by @a blocks later
 * frees, by the byte cap, or by a drain — a second free of that pointer
 * is once again undetectable and corrupts, exactly as it did before this
 * existed. Detecting every double free would need a permanent record of
 * every block ever freed, which is a different and far heavier feature.
 * A bigger ring widens the window; it does not close it.
 *
 * DEBUG builds only, and on by default there with a 16-block ring; a
 * release build ignores this and reports zero. Requests are CLAMPED to
 * 32 blocks and to 64 KiB in total, and a single block larger than the
 * whole byte budget is never held at all — one allocation must not be
 * able to pin the heap. Passing 0 disables quarantining AND drains what
 * is held, which is also how a test forces the pending checks to run
 * now.
 *
 * @ref axl_mem_dump_leaks drains first, so a resident driver — which has
 * no `_axl_cleanup` and never prints the teardown verdict — still gets
 * its use-after-free checks run and its held pool released.
 *
 * @code
 * axl_mem_set_quarantine(16);
 * char *p = axl_malloc(32);
 * axl_free(p);
 * p[0] = 'X';                      // use-after-free
 * axl_mem_set_quarantine(0);       // drain -> the write is reported
 * @endcode
 */
void axl_mem_set_quarantine(
    size_t blocks  ///< blocks to hold; 0 disables and drains
);

/**
 * @brief Number of heap corruptions detected so far (debug builds).
 *
 * Counts fence-post violations, use-after-free writes caught on
 * quarantine eviction, and refused double frees. Monotonic for the life
 * of the program. Always 0 in release builds.
 *
 * Each corruption is also logged with the offending block's original
 * file and line, so this counter is for tests to assert on — the log is
 * what a human reads.
 */
size_t axl_mem_corruption_count(void);

#ifdef __cplusplus
}
#endif

#endif /* AXL_MEM_H */
