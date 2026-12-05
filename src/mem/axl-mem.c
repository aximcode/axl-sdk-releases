/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file AxlMem.c
    Memory allocation wrappers with debug features(dmalloc-inspired).

    POSIX-style API: size-tracking header enables realloc without old_size.
    DEBUG builds add fence-post guards, alloc/free fill patterns,
    file/line tracking, and leak reporting.

    TPL SAFETY. Library code allocates from event notifies at TPL_CALLBACK
    and TPL_NOTIFY, and such a notify can preempt a foreground allocation
    mid-update. Every update to the shared bookkeeping (the live list, the
    counters, the free quarantine, the fault-injection countdown) therefore
    runs inside a raise to TPL_HIGH_LEVEL -- the pattern of EDK2's
    gEventQueueLock, not of its pool lock. The pool lock
    (MdeModulePkg/Core/Dxe/Mem/Pool.c, mPoolMemoryLock) sits at TPL_NOTIFY
    because the pool walk under it is long and must stay callable from
    TPL_NOTIFY; AxlMem's sections are a few stores, with the firmware call
    (AllocatePool / FreePool), the fill patterns and every log line kept
    OUTSIDE them. That makes the cheapest guard the right one: a raise to
    the ceiling is legal from any level, needs no clamp, and its return
    value is the caller's TPL for free.

    That TPL is what refuses work above TPL_NOTIFY. The firmware pool may
    not be called there (UEFI Table 7.3; EDK2 ASSERTs in CoreRaiseTpl when
    its pool lock raises from above), so a refused call returns NULL, or
    leaves the block live, and touches nothing else.

    AXLMEM LOGS ONLY UP TO TPL_CALLBACK, lower than allocation: a log
    record goes to every installed sink and handler, and a file sink
    (EFI_FILE_PROTOCOL, callable only up to TPL_CALLBACK) or a consumer's
    handler may not run above it. (The record's timestamp no longer limits
    this: above TPL_CALLBACK it is served without GetTime.) So a refusal is
    reported by the next call made at TPL_CALLBACK or below, and a
    corruption found above it is still counted (axl_mem_corruption_count)
    but not described.

    APs: no TPL raise protects against another CPU, and none is needed --
    an AP may not call Boot Services, so it may not reach AllocatePool and
    so may not call axl_malloc at all. AP code allocates from an AxlArena
    (lock-free CAS), which AxlMem does not touch.
**/

#include <stddef.h>
#include <stdbool.h>
#include <stdint.h>
#include "../backend/axl-backend.h"
#include <axl/axl-log.h>
#include <axl/axl-mem.h>
#include "axl-mem-internal.h"

AXL_LOG_DOMAIN("mem");

// ---------------------------------------------------------------------------
// Local helpers (can't use axl-str.c — circular dependency with AxlDataLib)
// ---------------------------------------------------------------------------

static size_t
mem_strlen(const char *s)
{
    size_t n = 0;
    if (s == NULL) {
        return 0;
    }
    while (s[n]) {
        n++;
    }
    return n;
}

static void *
mem_cpy(void *dst, const void *src, size_t n)
{
    unsigned char *d = dst;
    const unsigned char *s2 = src;
    for (size_t i = 0; i < n; i++) {
        d[i] = s2[i];
    }
    return dst;
}

static void *
mem_set(void *dst, int c, size_t n)
{
    unsigned char *d = dst;
    unsigned char val = (unsigned char)c;
    for (size_t i = 0; i < n; i++) {
        d[i] = val;
    }
    return dst;
}

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

#define AXL_FENCE_HEAD  ((size_t)0xC0C0AB1B)
#define AXL_FENCE_TAIL  ((size_t)0xFACADE69)
#define AXL_ALLOC_FILL  0xDA
#define AXL_FREE_FILL   0xDF

/* UEFI's page, the same 4 KiB on every architecture (the spec's EFI_PAGE_SIZE,
   which the generated headers do not carry). */
#define AXL_MEM_PAGE_SIZE  ((size_t)4096)

// ---------------------------------------------------------------------------
// Internal header — prepended to every POSIX-API allocation
// ---------------------------------------------------------------------------

#ifdef AXL_MEM_DEBUG

typedef struct AXL_MEM_HEADER_ {
    struct AXL_MEM_HEADER_  *next;
    struct AXL_MEM_HEADER_  *prev;
    size_t                   fence_head;
    size_t                   size;
    const char              *file;
    size_t                   line;
    size_t                   fence_mid;
} AXL_MEM_HEADER;

#else

typedef struct {
    size_t  size;
} AXL_MEM_HEADER;

#endif

// ---------------------------------------------------------------------------
// Global stats
// ---------------------------------------------------------------------------

static size_t  mAllocCount;
static size_t  mAllocBytes;
static size_t  mTotalCount;
static size_t  mTotalBytes;

#ifdef AXL_MEM_DEBUG
static AXL_MEM_HEADER  *mAllocList;

/* Test seam: _axl_mem_set_preempt_hook. NULL outside the one test. */
static AxlMemPreemptHook  mPreemptHook;
#endif

/* Calls refused above TPL_NOTIFY since the last report, and the first of
   them. Reported by the next call made at a level where logging is legal
   (see tpl_report_take / tpl_report_emit). */
static size_t       mTplRefused;
static const char  *mTplFirstOp;
static const char  *mTplFirstFile;
static size_t       mTplFirstLine;

/* Heap corruptions detected: fence violations, use-after-free writes
   caught on quarantine eviction, and refused double frees. Monotonic.
   Always present (not gated) so axl_mem_corruption_count() is one
   definition in both build modes — it simply never increments in
   RELEASE, where there are no fences to check. */
static size_t  mCorruptionCount;

/* Fault-injection counter for OOM testing. 0 = disabled; N > 0
   causes the Nth subsequent allocation through axl_malloc_impl to
   return NULL without touching the backend. Set via
   axl_mem_fail_next_alloc(). Always present (not gated by
   AXL_MEM_DEBUG) so consumers can exercise their real error-
   handling paths in either build mode — the cost is one
   well-predicted branch per allocation. */
static size_t  mFailNextAlloc;

#ifdef AXL_MEM_DEBUG
/* axl_mem_set_verdict_quiet: leave out a CLEAN teardown verdict (a leak
   report is printed regardless). Debug only, as the verdict is. */
static bool    mVerdictQuiet;
#endif

// ---------------------------------------------------------------------------
// Internal helpers
// ---------------------------------------------------------------------------

/** Round up to size_t alignment. */
static
size_t
align_up(
    size_t  value
    )
{
    return (value + sizeof (size_t) - 1) & ~(sizeof (size_t) - 1);
}

/** Total bytes to allocate for a user request of @size bytes. */
static
size_t
total_size(
    size_t  size
    )
{
    size_t  aligned = align_up(size);

#ifdef AXL_MEM_DEBUG
    return sizeof (AXL_MEM_HEADER) + aligned + sizeof (size_t);
#else
    return sizeof (AXL_MEM_HEADER) + aligned;
#endif
}

/** Get user pointer from header. */
static
void *
user_ptr(
    AXL_MEM_HEADER  *hdr
    )
{
    return (uint8_t *)hdr + sizeof (AXL_MEM_HEADER);
}

/** Get header from user pointer. */
static
AXL_MEM_HEADER *
get_header(
    const void  *ptr
    )
{
    return (AXL_MEM_HEADER *)((uint8_t *)ptr - sizeof (AXL_MEM_HEADER));
}

// ---------------------------------------------------------------------------
// The TPL guard (see the file header)
// ---------------------------------------------------------------------------

/** Enter a critical section. @return the caller's TPL, for mem_unlock. */
static
uintptr_t
mem_lock(
    void
    )
{
    return axl_backend_tpl_raise_high();
}

/** Leave the critical section entered by mem_lock. */
static
void
mem_unlock(
    uintptr_t  prev
    )
{
    axl_backend_tpl_restore(prev);
}

/** Whether code at @a tpl may log (see "LOGGING" in the file header). */
static
bool
tpl_may_log(
    uintptr_t  tpl
    )
{
    return tpl <= TPL_CALLBACK;
}

/** A refusal report taken under the lock, emitted after it. */
typedef struct {
    size_t       count;
    const char  *op;
    const char  *file;
    size_t       line;
} TplReport;

/** Under the lock: refuse the call if the caller is above TPL_NOTIFY.
 *  @return true if refused (the caller must unlock and back out). */
static
bool
tpl_refuse_locked(
    uintptr_t    prev,
    const char  *op,
    const char  *file,
    size_t       line
    )
{
    if (prev <= TPL_NOTIFY) {
        return false;
    }
    if (mTplRefused == 0) {
        mTplFirstOp   = op;
        mTplFirstFile = file;
        mTplFirstLine = line;
    }
    mTplRefused++;
    return true;
}

/** Under the lock: take any pending refusal report, if code at @a prev
 *  may log it; otherwise it waits for a call that can. */
static
void
tpl_report_take_locked(
    uintptr_t   prev,
    TplReport  *report
    )
{
    report->count = tpl_may_log(prev) ? mTplRefused : 0;
    if (report->count != 0) {
        report->op   = mTplFirstOp;
        report->file = mTplFirstFile;
        report->line = mTplFirstLine;
        mTplRefused  = 0;
    }
}

/** After the lock: log a report taken by tpl_report_take_locked. */
static
void
tpl_report_emit(
    const TplReport  *report
    )
{
    if (report->count == 0) {
        return;
    }
    /* `op` carries its own preposition ("axl_malloc at", "axl_free of a
       block allocated at"), so a site is never presented as something it
       is not; a call with no site (the page functions, a RELEASE free)
       prints the bare name. */
    if (report->file != NULL) {
        axl_error("refused %llu call(s) above TPL_NOTIFY; first: %s %s:%llu",
                  (unsigned long long)report->count, report->op,
                  report->file, (unsigned long long)report->line);
    } else {
        axl_error("refused %llu call(s) above TPL_NOTIFY; first: %s",
                  (unsigned long long)report->count, report->op);
    }
}

/** For a call with no critical section of its own: refuse it above
 *  TPL_NOTIFY (counted, as malloc/free are), and otherwise print any
 *  pending refusal report the caller's level allows.
 *  @return true if the call may go ahead. */
static
bool
tpl_gate(
    const char  *op
    )
{
    TplReport  report;
    uintptr_t  prev = mem_lock();

    if (tpl_refuse_locked(prev, op, NULL, 0)) {
        mem_unlock(prev);
        return false;
    }
    tpl_report_take_locked(prev, &report);
    mem_unlock(prev);
    tpl_report_emit(&report);
    return true;
}

/** Print any pending refusal report, refusing nothing.
 *  @return false above TPL_CALLBACK, where nothing may be printed. */
static
bool
tpl_gate_report_only(
    void
    )
{
    TplReport  report;
    uintptr_t  prev = mem_lock();

    tpl_report_take_locked(prev, &report);
    mem_unlock(prev);
    tpl_report_emit(&report);
    return tpl_may_log(prev);
}

/** Whether a rare error path may log, when it does not already know its
 *  TPL. Costs a raise/restore, so error paths only. */
static
bool
mem_may_log(
    void
    )
{
    return tpl_may_log(axl_backend_tpl_current());
}

#ifdef AXL_MEM_DEBUG

/** Get pointer to tail fence value. */
static
size_t *
tail_fence(
    AXL_MEM_HEADER  *hdr
    )
{
    return (size_t *)((uint8_t *)user_ptr(hdr) + align_up(hdr->size));
}

/** Run the test preemption hook, if one is installed. */
static
void
preempt_point(
    AxlMemPreemptPoint  point
    )
{
    if (mPreemptHook != NULL) {
        mPreemptHook(point);
    }
}

/** Link header into the allocation list. */
static
void
list_insert(
    AXL_MEM_HEADER  *hdr
    )
{
    hdr->prev = NULL;
    hdr->next = mAllocList;
    if (mAllocList != NULL) {
        mAllocList->prev = hdr;
    }
    preempt_point(AXL_MEM_PREEMPT_LIST_INSERT);
    mAllocList = hdr;
}

/** Unlink header from the allocation list. */
static
void
list_remove(
    AXL_MEM_HEADER  *hdr
    )
{
    if (hdr->prev != NULL) {
        hdr->prev->next = hdr->next;
    } else {
        mAllocList = hdr->next;
    }
    preempt_point(AXL_MEM_PREEMPT_LIST_REMOVE);
    if (hdr->next != NULL) {
        hdr->next->prev = hdr->prev;
    }
}

#define AXL_MEM_FENCE_HEAD_BAD  0x1u
#define AXL_MEM_FENCE_MID_BAD   0x2u
#define AXL_MEM_FENCE_TAIL_BAD  0x4u

/** What a block's header says about it, copied while it is still ours.
 *  axl_free reports AFTER its critical section, by which time a notify
 *  may already have evicted and released the block. */
typedef struct {
    void        *ptr;
    const char  *file;
    size_t       line;
    size_t       size;
    unsigned     faults;   ///< AXL_MEM_FENCE_*_BAD bits
} FenceSnapshot;

/** Check the fence-posts without logging (legal at any TPL).
 *
 *  Deliberately does NOT touch mCorruptionCount: a quarantined block
 *  is checked twice (once at free, once at eviction), so counting
 *  here would score one overflow as two depending on how full the
 *  ring happened to be. Callers count, once per block. */
static
FenceSnapshot
fence_check(
    AXL_MEM_HEADER  *hdr
    )
{
    FenceSnapshot  snap;

    snap.ptr    = user_ptr(hdr);
    snap.file   = hdr->file;
    snap.line   = hdr->line;
    snap.size   = hdr->size;
    snap.faults = 0;
    if (hdr->fence_head != AXL_FENCE_HEAD) {
        snap.faults |= AXL_MEM_FENCE_HEAD_BAD;
    }
    if (hdr->fence_mid != AXL_FENCE_HEAD) {
        snap.faults |= AXL_MEM_FENCE_MID_BAD;
    }
    if (*tail_fence(hdr) != AXL_FENCE_TAIL) {
        snap.faults |= AXL_MEM_FENCE_TAIL_BAD;
    }
    return snap;
}

/** Log each fault a fence_check found. */
static
void
fence_report(
    const FenceSnapshot  *snap,
    const char           *caller
    )
{
    if (snap->faults & AXL_MEM_FENCE_HEAD_BAD) {
        axl_error(
            "%s: head fence corrupt at %p(alloc %s:%llu, %llu bytes)",
            caller, snap->ptr, snap->file, (unsigned long long)snap->line, (unsigned long long)snap->size
            );
    }
    if (snap->faults & AXL_MEM_FENCE_MID_BAD) {
        axl_error(
            "%s: mid fence corrupt at %p(alloc %s:%llu, %llu bytes)",
            caller, snap->ptr, snap->file, (unsigned long long)snap->line, (unsigned long long)snap->size
            );
    }
    if (snap->faults & AXL_MEM_FENCE_TAIL_BAD) {
        axl_error(
            "%s: tail fence corrupt at %p(alloc %s:%llu, %llu bytes) - overflow",
            caller, snap->ptr, snap->file, (unsigned long long)snap->line, (unsigned long long)snap->size
            );
    }
}

// ---------------------------------------------------------------------------
// Free quarantine
//
// The leak report can only see memory that was never freed; it is blind
// by construction to memory freed too EARLY, which is the more dangerous
// defect. Holding freed blocks for a while makes both halves of that
// defect observable: the 0xDF fill is re-checked on eviction (catching a
// use-after-free WRITE), and a block still held is refused a second free
// (catching a double free) instead of releasing the pool twice.
// ---------------------------------------------------------------------------

/** Ring capacity. Blocks held beyond this evict the oldest. */
#define AXL_MEM_QUARANTINE_MAX    32u

/** Total bytes the ring may pin. One big block must not starve the heap. */
#define AXL_MEM_QUARANTINE_BYTES  (64u * 1024u)

static AXL_MEM_HEADER  *mQuarantine[AXL_MEM_QUARANTINE_MAX];
static size_t           mQuarantineCount;
static size_t           mQuarantineHead;
static size_t           mQuarantineBytes;
static size_t           mQuarantineLimit = 16;

/* No re-entrancy flag. The ring used to carry one because an eviction
   logs, a consumer AxlLogHandler may allocate and free, and that free
   could renumber the ring under a push that had already chosen its slot.
   Every ring update now completes inside one critical section, and the
   blocks it evicts are checked, logged and released only AFTER it -- so a
   re-entrant free (or a preempting one) always finds the ring whole. */

/** Whether a free of @hdr will land in the ring rather than go straight
 *  back to the backend. Decides which side owns the corruption count:
 *  a held block is re-validated on eviction, so counting at free time
 *  too would score one defect twice. Under the lock. */
static
bool
quarantine_will_hold(
    const AXL_MEM_HEADER  *hdr
    )
{
    return mQuarantineLimit > 0
        && hdr->size <= AXL_MEM_QUARANTINE_BYTES;
}

/** True if @hdr is currently held — i.e. this free is a double free. */
static
bool
quarantine_contains(
    const AXL_MEM_HEADER  *hdr
    )
{
    size_t  i;

    for (i = 0; i < mQuarantineCount; i++) {
        size_t idx = (mQuarantineHead + i) % AXL_MEM_QUARANTINE_MAX;
        if (mQuarantine[idx] == hdr) {
            return true;
        }
    }
    return false;
}

/** Re-check a block we actually HELD, then hand it back for real.
 *
 * Only for blocks that spent time in the ring: a block released without
 * being held was filled microseconds ago and never handed out, so
 * scanning it cannot fire and would double the cost of every free — for
 * a multi-MiB block, expensively. Those go straight to
 * @ref axl_backend_free. */
static
void
quarantine_release(
    AXL_MEM_HEADER  *hdr,
    bool             may_log
    )
{
    uint8_t        *body = (uint8_t *)user_ptr(hdr);
    size_t          n    = align_up(hdr->size);
    FenceSnapshot   snap = fence_check(hdr);
    bool            bad  = (snap.faults != 0);
    size_t          i;

    /* A write past the end of a freed block lands on the tail fence
       rather than in the body, so both checks are needed — but they
       describe ONE corrupt block and are counted once. */
    if (bad && may_log) {
        fence_report(&snap, "axl_free (quarantined)");
    }

    for (i = 0; i < n; i++) {
        if (body[i] != AXL_FREE_FILL) {
            if (may_log) {
                axl_error(
                    "use-after-free write at %p+%llu (alloc %s:%llu, %llu bytes): "
                    "0x%02x, expected 0x%02x",
                    user_ptr(hdr), (unsigned long long)i, hdr->file,
                    (unsigned long long)hdr->line, (unsigned long long)hdr->size,
                    body[i], AXL_FREE_FILL
                    );
            }
            bad = true;
            break;      /* one report per block, not one per byte */
        }
    }

    if (bad) {
        uintptr_t prev = mem_lock();
        mCorruptionCount++;
        mem_unlock(prev);
    }

    axl_backend_free(hdr);
}

/** Under the lock: take the oldest held block out of the ring. The
 *  caller releases it with quarantine_release after unlocking. */
static
AXL_MEM_HEADER *
quarantine_pop_locked(
    void
    )
{
    AXL_MEM_HEADER  *hdr = mQuarantine[mQuarantineHead];

    mQuarantineHead   = (mQuarantineHead + 1) % AXL_MEM_QUARANTINE_MAX;
    mQuarantineCount -= 1;
    mQuarantineBytes -= hdr->size;
    return hdr;
}

/** Under the lock: hold @a hdr (quarantine_will_hold said so), moving the
 *  blocks it displaces into @a evicted for the caller to release after
 *  unlocking. @return how many were displaced (at most the ring size). */
static
size_t
quarantine_push_locked(
    AXL_MEM_HEADER  *hdr,
    AXL_MEM_HEADER  *evicted[AXL_MEM_QUARANTINE_MAX]
    )
{
    size_t  cap = mQuarantineLimit;
    size_t  n   = 0;
    size_t  idx;

    if (cap > AXL_MEM_QUARANTINE_MAX) {
        cap = AXL_MEM_QUARANTINE_MAX;
    }

    while (mQuarantineCount > 0
           && (mQuarantineCount >= cap
               || mQuarantineBytes + hdr->size > AXL_MEM_QUARANTINE_BYTES)) {
        evicted[n++] = quarantine_pop_locked();
    }

    idx = (mQuarantineHead + mQuarantineCount) % AXL_MEM_QUARANTINE_MAX;
    mQuarantine[idx]  = hdr;
    mQuarantineCount += 1;
    mQuarantineBytes += hdr->size;
    return n;
}

/** Release held blocks, oldest first, until at most @a keep remain --
 *  one critical section per block, the check and FreePool outside it.
 *  Stops above TPL_NOTIFY, where FreePool may not be called. */
static
void
quarantine_trim(
    size_t  keep
    )
{
    for (;;) {
        AXL_MEM_HEADER  *hdr;
        uintptr_t        prev = mem_lock();

        if (prev > TPL_NOTIFY || mQuarantineCount <= keep) {
            mem_unlock(prev);
            return;
        }
        hdr = quarantine_pop_locked();
        mem_unlock(prev);
        quarantine_release(hdr, tpl_may_log(prev));
    }
}

void
_axl_mem_quarantine_drain(
    void
    )
{
    quarantine_trim(0);
}

void
_axl_mem_set_preempt_hook(
    AxlMemPreemptHook  hook
    )
{
    mPreemptHook = hook;
}

bool
_axl_mem_audit(
    void
    )
{
    const AXL_MEM_HEADER  *cur;
    const AXL_MEM_HEADER  *prev  = NULL;
    size_t                 nodes = 0;
    size_t                 bytes = 0;
    size_t                 qbytes = 0;
    size_t                 i;
    bool                   ok = true;
    uintptr_t              lock = mem_lock();

    /* Bounded by the counter: a list that lost its tail to a torn update
       can also have grown a cycle, and an unbounded walk would hang the
       very test that is asking. One past the count is enough to see it. */
    for (cur = mAllocList; cur != NULL && nodes <= mAllocCount; cur = cur->next) {
        if (cur->prev != prev) {
            ok = false;
        }
        bytes += cur->size;
        nodes++;
        prev = cur;
    }
    if (cur != NULL || nodes != mAllocCount || bytes != mAllocBytes) {
        ok = false;
    }

    if (mQuarantineCount > AXL_MEM_QUARANTINE_MAX) {
        mem_unlock(lock);
        return false;
    }
    for (i = 0; i < mQuarantineCount; i++) {
        const AXL_MEM_HEADER *held =
            mQuarantine[(mQuarantineHead + i) % AXL_MEM_QUARANTINE_MAX];
        if (held == NULL) {
            ok = false;
            break;
        }
        qbytes += held->size;
    }
    if (ok && qbytes != mQuarantineBytes) {
        ok = false;
    }
    mem_unlock(lock);
    return ok;
}

#endif // AXL_MEM_DEBUG

// ---------------------------------------------------------------------------
// POSIX-style API — implementation
// ---------------------------------------------------------------------------

void *
axl_malloc_impl(
    size_t      size,
    const char  *file,
    size_t      line
    )
{
    AXL_MEM_HEADER  *hdr;
    size_t           total;
    uintptr_t        prev;
    bool             inject = false;
    TplReport        report;

    if (size == 0) {
        size = 1;
    }

    /* A request over PTRDIFF_MAX is refused, as glibc's malloc refuses it.
       Near SIZE_MAX, total_size() -- the header, the size_t rounding, the
       tail fence -- wraps to a small block and reports success with it: a
       short buffer for any caller that sizes an allocation from untrusted
       input. And a size just short of that wrap is no safer: the FIRMWARE's
       pool allocator adds its own overhead and rounding, and a request of
       SIZE_MAX - 256 never returned on either arch (2026-11-16). No object
       can be larger than half the address space and still be subtracted
       from, so the bound costs no real allocation. Refused before the lock,
       like a call at a refused TPL: it is not a call that could have run,
       so it leaves the fault-injection countdown to the next one. */
    if (size > (size_t)PTRDIFF_MAX) {
        if (mem_may_log()) {
            axl_error(
                "axl_malloc(%zu) refused at %s:%llu: larger than any block",
                size, file ? file : "?", (unsigned long long)line
                );
        }
        return NULL;
    }

    /* Two short critical sections around an unguarded AllocatePool: this
       one decides whether to call it at all, the second links the block
       in. A refused call touches nothing -- not even the fault-injection
       countdown, which belongs to the next call that could have run. */
    prev = mem_lock();
    if (tpl_refuse_locked(prev, "axl_malloc at", file, line)) {
        mem_unlock(prev);
        return NULL;
    }

    /* Fault injection for OOM path testing. Fires without touching
       the backend so callers exercise their real error-handling
       path, and logs at debug level so the real-OOM error signal
       stays clean. See axl_mem_fail_next_alloc in axl-mem.h.
       Always-on (not gated by AXL_MEM_DEBUG) so the documented
       public-API contract holds in both DEBUG and RELEASE. */
    if (mFailNextAlloc > 0) {
        mFailNextAlloc--;
        inject = (mFailNextAlloc == 0);
    }
    tpl_report_take_locked(prev, &report);
    mem_unlock(prev);

    tpl_report_emit(&report);
    if (inject) {
        if (tpl_may_log(prev)) {
            axl_debug(
                "axl_malloc(%zu) injected OOM at %s:%llu",
                size, file ? file : "?", (unsigned long long)line
                );
        }
        return NULL;
    }

    total = total_size(size);
    hdr = (AXL_MEM_HEADER *)axl_backend_alloc(total);
    if (hdr == NULL) {
        if (tpl_may_log(prev)) {
            axl_error(
                "axl_malloc(%zu) failed at %s:%llu",
                size, file ? file : "?", (unsigned long long)line
                );
        }
        return NULL;
    }

    hdr->size = size;

#ifdef AXL_MEM_DEBUG
    hdr->fence_head = AXL_FENCE_HEAD;
    hdr->file       = file;
    hdr->line       = line;
    hdr->fence_mid  = AXL_FENCE_HEAD;
    mem_set(user_ptr(hdr), AXL_ALLOC_FILL, align_up(size));
    *tail_fence(hdr) = AXL_FENCE_TAIL;
#endif

    prev = mem_lock();
#ifdef AXL_MEM_DEBUG
    list_insert(hdr);
#endif
    mAllocCount++;
    mAllocBytes += size;
    mTotalCount++;
    mTotalBytes += size;
    mem_unlock(prev);

    return user_ptr(hdr);
}

void *
axl_calloc_impl(
    size_t      count,
    size_t      size,
    const char  *file,
    size_t      line
    )
{
    size_t  total;
    void   *ptr;

    if (count != 0 && size > SIZE_MAX / count) {
        if (mem_may_log()) {
            axl_error(
                "axl_calloc(%zu, %zu) overflow at %s:%llu",
                count, size, file ? file : "?", (unsigned long long)line
                );
        }
        return NULL;
    }
    total = count * size;

    ptr = axl_malloc_impl(total, file, line);
    if (ptr != NULL) {
        mem_set(ptr, 0, total);
    }
    return ptr;
}

void *
axl_realloc_impl(
    void        *ptr,
    size_t      size,
    const char  *file,
    size_t      line
    )
{
    AXL_MEM_HEADER  *old_hdr;
    size_t           old_size;
    void            *new_ptr;
    size_t           copy_size;

    if (ptr == NULL) {
        return axl_malloc_impl(size, file, line);
    }
    if (size == 0) {
        axl_free_impl(ptr);
        return NULL;
    }

    old_hdr  = get_header(ptr);
    old_size = old_hdr->size;

    new_ptr = axl_malloc_impl(size, file, line);
    if (new_ptr == NULL) {
        /* NULL is also how a call above TPL_NOTIFY is refused, and a log
           line there hangs. A real OOM was logged by axl_malloc already. */
        if (mem_may_log()) {
            axl_error(
                "axl_realloc(%p, %zu) failed at %s:%llu",
                ptr, size, file ? file : "?", (unsigned long long)line
                );
        }
        return NULL;
    }

#ifdef AXL_MEM_DEBUG
    {
        FenceSnapshot snap = fence_check(old_hdr);
        if (snap.faults != 0 && mem_may_log()) {
            fence_report(&snap, "axl_realloc");
        }
    }
#endif

    copy_size = (old_size < size) ? old_size : size;
    mem_cpy(new_ptr, ptr, copy_size);
    axl_free_impl(ptr);

    return new_ptr;
}

void
axl_free_impl(
    void  *ptr
    )
{
    AXL_MEM_HEADER  *hdr;
    uintptr_t        prev;
    bool             refused;
    TplReport        report;
#ifdef AXL_MEM_DEBUG
    AXL_MEM_HEADER  *evicted[AXL_MEM_QUARANTINE_MAX];
    size_t           nevicted = 0;
    size_t           i;
    FenceSnapshot    snap;
    bool             double_free = false;
    bool             held        = false;
#endif

    if (ptr == NULL) {
        return;
    }

    hdr = get_header(ptr);

#ifdef AXL_MEM_DEBUG
    /* Everything that reads or writes the block itself happens BEFORE the
       critical section: the moment it ends, a notify's free may evict
       this block from the ring and release it. The fill must precede the
       push for the same reason -- an eviction checks it. Two
       consequences, all accepted: a free refused above TPL_NOTIFY has
       already filled a block the caller abandoned (DEBUG only); a double
       free of a held block refills it, so a use-after-free write into THAT
       block is reported as the double free rather than as both; and if a
       notify evicts that held block in the instant between this fill and
       the lock, the refill lands in released pool. The last two need a
       caller's double free to begin with -- the quarantine is a
       best-effort detector of exactly that bug, not a guarantee. */
    snap = fence_check(hdr);
    mem_set(user_ptr(hdr), AXL_FREE_FILL, align_up(hdr->size));
#endif

    prev = mem_lock();
#ifdef AXL_MEM_DEBUG
    refused = tpl_refuse_locked(prev, "axl_free of a block allocated at",
                                snap.file, snap.line);
#else
    refused = tpl_refuse_locked(prev, "axl_free", NULL, 0);
#endif
    if (refused) {
        mem_unlock(prev);
        return;
    }

#ifdef AXL_MEM_DEBUG
    /* Refuse a second free of a block we are still holding. Without the
       quarantine this is undetectable: the header has already gone back
       to the firmware, and the double release corrupts the pool
       allocator rather than reporting anything. */
    if (quarantine_contains(hdr)) {
        mCorruptionCount++;
        double_free = true;
    } else {
        held = quarantine_will_hold(hdr);

        /* Counted here ONLY when the block will not be quarantined. A
           held block is validated again on eviction, and counting in both
           places scores one overflow as two — with the delta depending on
           whether the ring happened to be enabled, which makes the counter
           useless to assert on. quarantine_release owns the count for
           held blocks. */
        if (snap.faults != 0 && !held) {
            mCorruptionCount++;
        }
        list_remove(hdr);
        mAllocCount--;
        mAllocBytes -= hdr->size;

        /* The block leaves the live list above, so holding it never shows
           up as a leak — it is released later, after the use-after-free
           check. */
        if (held) {
            nevicted = quarantine_push_locked(hdr, evicted);
        }
    }
#else
    mAllocCount--;
    mAllocBytes -= hdr->size;
#endif
    tpl_report_take_locked(prev, &report);
    mem_unlock(prev);

    tpl_report_emit(&report);
#ifdef AXL_MEM_DEBUG
    if (double_free) {
        if (tpl_may_log(prev)) {
            axl_error(
                "axl_free: double free of %p (alloc %s:%llu, %llu bytes) - refused",
                ptr, snap.file, (unsigned long long)snap.line,
                (unsigned long long)snap.size
                );
        }
        return;
    }
    if (tpl_may_log(prev)) {
        fence_report(&snap, "axl_free");
    }
    for (i = 0; i < nevicted; i++) {
        quarantine_release(evicted[i], tpl_may_log(prev));
    }
    if (held) {
        return;
    }
#endif
    axl_backend_free(hdr);
}

char *
axl_strdup_impl(
    const char  *str,
    const char  *file,
    size_t      line
    )
{
    size_t  len;
    char    *dup;

    if (str == NULL) {
        return NULL;
    }

    len = mem_strlen(str);
    dup = (char *)axl_malloc_impl(len + 1, file, line);
    if (dup != NULL) {
        mem_cpy(dup, str, len + 1);
    }
    return dup;
}

void *
axl_memdup_impl(
    const void  *src,
    size_t      size,
    const char  *file,
    size_t      line
    )
{
    void  *dup;

    if (src == NULL) {
        return NULL;
    }

    dup = axl_malloc_impl(size, file, line);
    if (dup != NULL) {
        mem_cpy(dup, src, size);
    }
    return dup;
}

// ---------------------------------------------------------------------------
// Statistics and debug
// ---------------------------------------------------------------------------

void
axl_mem_get_stats(
    AxlMemStats  *stats
    )
{
    uintptr_t  prev;

    if (stats == NULL) {
        return;
    }
    /* One snapshot: four separate reads could straddle a notify's update
       and report a count from before it beside bytes from after. */
    prev = mem_lock();
    stats->count       = (size_t)mAllocCount;
    stats->bytes       = (size_t)mAllocBytes;
    stats->total_count = (size_t)mTotalCount;
    stats->total_bytes = (size_t)mTotalBytes;
    mem_unlock(prev);
}

#ifdef AXL_MEM_DEBUG

/** Entries copied out of the live list per critical section. */
#define AXL_MEM_LEAK_CHUNK  16u

/** One live block, as the leak report prints it. */
typedef struct {
    void        *ptr;
    size_t       size;
    const char  *file;
    size_t       line;
} LeakEntry;

/** Under the lock: copy up to AXL_MEM_LEAK_CHUNK live blocks, starting
 *  @a skip blocks from the head. @return how many; @a more says whether
 *  any remain past them. */
static
size_t
leak_snapshot_locked(
    size_t      skip,
    LeakEntry  *out,
    bool       *more
    )
{
    AXL_MEM_HEADER  *cur = mAllocList;
    size_t           n   = 0;

    while (cur != NULL && skip > 0) {
        cur = cur->next;
        skip--;
    }
    while (cur != NULL && n < AXL_MEM_LEAK_CHUNK) {
        out[n].ptr  = user_ptr(cur);
        out[n].size = cur->size;
        out[n].file = cur->file;
        out[n].line = cur->line;
        cur = cur->next;
        n++;
    }
    *more = (cur != NULL);
    return n;
}

#endif // AXL_MEM_DEBUG

/* Shared body of the two leak reports.
 *
 * @a at_exit selects the ONE token that separates a verdict from a
 * diagnostic, and the QEMU harness gates on that distinction:
 *
 *   at_exit  -> "=== AxlMem leak report: ..."
 *               Printed from _axl_cleanup / the minimal CRT0, after
 *               atexit + the tier-1 sweep have run. Nothing further
 *               will free anything, so every block listed IS leaked.
 *               test_check_leaks (test/integration/common-test.sh)
 *               greps for exactly this and fails the run.
 *
 *   !at_exit -> "=== AxlMem leak report (live allocations): ..."
 *               axl_mem_dump_leaks() called by a running program. The
 *               listed blocks are merely alive at the call site and
 *               may well be freed later, so this must NOT fail a test
 *               run — hence the infix, which keeps the harness's
 *               "leak report:" anchor from matching.
 *
 * One format string, one infix: the two spellings cannot drift apart.
 * test_leak_dump (test/mem/axl-test-mem.c) pins the live-allocations
 * spelling exactly, so collapsing the split back into one report is a
 * unit-test failure rather than a gate that silently stops firing.
 */
static void
dump_leaks(
    bool  at_exit
    )
{
#ifdef AXL_MEM_DEBUG
    LeakEntry  chunk[AXL_MEM_LEAK_CHUNK];
    size_t     count;
    size_t     bytes;
    size_t     n;
    size_t     idx;
    size_t     i;
    bool       more;
    uintptr_t  prev;

    /* Every line of the report is a log record, and nothing may be logged
       above TPL_CALLBACK (see the file header) -- so nothing is. */
    if (!mem_may_log()) {
        return;
    }

    /* The walk cannot log while it holds the list -- that is interrupts
       masked -- and cannot hold a lower TPL either: TPL_NOTIFY would keep
       every notify out, but logging is illegal there. So the list is
       copied out a chunk per critical section and printed between them,
       each chunk re-walking from the head (a leak report is short, and
       quadratic in a short list is nothing). At teardown nothing else
       runs and the report is exact -- unless a consumer AxlLogHandler
       itself keeps an allocation across the report's lines (AXL's own log
       path allocates nothing); the verdict and totals stay right either
       way. A live (mid-run) report is a
       diagnostic: a notify allocating between two chunks can shift an
       entry across the boundary, so one may be listed twice or not at
       all, and the header's totals are those of the first chunk's moment. */
    prev  = mem_lock();
    count = mAllocCount;
    bytes = mAllocBytes;
    n     = leak_snapshot_locked(0, chunk, &more);
    mem_unlock(prev);

    if (n == 0) {
        /* Left out when the program asked for quiet (axl_mem_set_verdict_quiet):
           one incidental to a script, whose clean verdict a harness would
           read as the program under test's. Never a leak report. */
        if (!(at_exit && mVerdictQuiet)) {
            /* log-level: this function returns void and its whole PURPOSE is
               to report -- the line IS the return value, not commentary on an
               operation that already returned a status. A caller has no other
               way to learn the verdict, and the QEMU harness's leak gate greps
               for this exact string to prove a binary reported at all, so
               demoting it would not quieten the tree, it would blind the gate. */
            axl_info("no leaks detected");
        }
        return;
    }

    axl_warning("=== AxlMem leak report%s: %llu allocations, %llu bytes ===",
               at_exit ? "" : " (live allocations)",
               (unsigned long long)count, (unsigned long long)bytes);

    idx = 0;
    for (;;) {
        for (i = 0; i < n; i++) {
            axl_warning("  [%llu] %llu bytes at %p - %s:%llu",
                       (unsigned long long)(idx + i), (unsigned long long)chunk[i].size,
                       chunk[i].ptr, chunk[i].file, (unsigned long long)chunk[i].line);
        }
        idx += n;
        if (!more) {
            break;
        }
        prev = mem_lock();
        n    = leak_snapshot_locked(idx, chunk, &more);
        mem_unlock(prev);
        if (n == 0) {
            break;
        }
    }

    axl_warning("=== end leak report ===");
#else
    (void)at_exit;
#endif
}

void
axl_mem_set_verdict_quiet(
    bool quiet
    )
{
#ifdef AXL_MEM_DEBUG
    mVerdictQuiet = quiet;
#else
    (void)quiet;
#endif
}

void
axl_mem_dump_leaks(
    void
    )
{
    /* A refusal still waiting for a call that can log would otherwise be
       lost if this is the last thing the program says, so it goes first.
       Above TPL_CALLBACK nothing can be printed, report or list. */
    if (!tpl_gate_report_only()) {
        return;
    }
#ifdef AXL_MEM_DEBUG
    /* Drain first. A resident driver has no _axl_cleanup (see
       axl-driver.h), so this diagnostic form is the ONLY report it ever
       gets — and a driver that never drains would pin the ring's worth
       of freed pool for its whole residency. Draining here also means
       the use-after-free checks actually run for driver code. */
    quarantine_trim(0);
#endif
    dump_leaks(false);
}

void
_axl_mem_report_refusals_at_exit(
    void
    )
{
    tpl_gate_report_only();
}

void
_axl_mem_dump_leaks_at_exit(
    void
    )
{
    if (!tpl_gate_report_only()) {
        return;
    }
#ifdef AXL_MEM_DEBUG
    /* Drain BEFORE the verdict: a held block is not a leak, but the
       use-after-free check that runs on its way out may still have
       something to say, and it should be said before the report a
       reader treats as the summary. */
    quarantine_trim(0);
#endif
    dump_leaks(true);
}

void
_axl_mem_abandon(
    void  *ptr
    )
{
    AXL_MEM_HEADER  *hdr;
    uintptr_t        prev;

    if (ptr == NULL) {
        return;
    }
    hdr  = get_header(ptr);
    prev = mem_lock();
#ifdef AXL_MEM_DEBUG
    list_remove(hdr);
#endif
    mAllocCount--;
    mAllocBytes -= hdr->size;
    mem_unlock(prev);
}

bool
axl_mem_check(
    const void  *ptr
    )
{
#ifdef AXL_MEM_DEBUG
    AXL_MEM_HEADER  *hdr;
    FenceSnapshot    snap;

    if (ptr == NULL) {
        return false;
    }

    hdr  = get_header(ptr);
    snap = fence_check(hdr);
    if (snap.faults != 0 && mem_may_log()) {
        fence_report(&snap, "axl_mem_check");
    }
    return snap.faults == 0;
#else
    return true;
#endif
}

void
axl_mem_fail_next_alloc(
    size_t  n
    )
{
    mFailNextAlloc = n;
}

void
axl_mem_set_quarantine(
    size_t  blocks
    )
{
#ifdef AXL_MEM_DEBUG
    mQuarantineLimit = (blocks > AXL_MEM_QUARANTINE_MAX)
                     ? AXL_MEM_QUARANTINE_MAX
                     : blocks;

    /* Shrinking releases the excess now, so 0 is also the "run the
       pending checks immediately" control a test needs. */
    quarantine_trim(mQuarantineLimit);
#else
    (void)blocks;
#endif
}

size_t
axl_mem_corruption_count(
    void
    )
{
    return mCorruptionCount;
}

// ---------------------------------------------------------------------------
// Page-aligned allocation
// ---------------------------------------------------------------------------

int
axl_alloc_pages(
    size_t    count,
    uint64_t *phys_addr
    )
{
    EFI_STATUS          status;
    EFI_PHYSICAL_ADDRESS addr = 0;

    /* A count whose byte size is past PTRDIFF_MAX is refused, as
       axl_backend_alloc refuses such a pool request. Defence in depth, and
       untested by design: EDK2's AllocatePages already answers
       OUT_OF_RESOURCES for a count past its address space, so no test can
       tell this bound from the firmware's. */
    if (count == 0 || phys_addr == NULL || count > (size_t)PTRDIFF_MAX / AXL_MEM_PAGE_SIZE) {
        return AXL_ERR;
    }
    if (!tpl_gate("axl_alloc_pages")) {
        return AXL_ERR;
    }

    status = axl_bs()->AllocatePages(
        AllocateAnyPages,
        EfiBootServicesData,
        (size_t)count,
        &addr);

    if (EFI_ERROR(status)) {
        return AXL_ERR;
    }

    *phys_addr = (uint64_t)addr;
    return AXL_OK;
}

int
axl_alloc_pages_at(
    uint64_t  phys_addr,
    size_t    count
    )
{
    EFI_STATUS           status;
    EFI_PHYSICAL_ADDRESS addr;

    /* Rejected, not rounded. Rounding would hand back a region that does not
       start where the caller asked, and the whole point of this entry point
       is that the caller needs THAT address -- a sbrk-style break silently
       moved by 4 KiB is worse than a clean failure. */
    if (count == 0 || phys_addr == 0 || (phys_addr & 0xFFFu) != 0
        || count > (size_t)PTRDIFF_MAX / AXL_MEM_PAGE_SIZE) {
        return AXL_ERR;
    }

    /* AllocateAddress uses the parameter as an IN value; the firmware
       succeeds only if it can give out that exact range. A copy is passed
       because the call also writes to it. */
    addr = (EFI_PHYSICAL_ADDRESS)phys_addr;
    if (!tpl_gate("axl_alloc_pages_at")) {
        return AXL_ERR;
    }

    status = axl_bs()->AllocatePages(
        AllocateAddress,
        EfiBootServicesData,
        (size_t)count,
        &addr);

    if (EFI_ERROR(status)) {
        return AXL_ERR;
    }

    return AXL_OK;
}

void
axl_free_pages(
    uint64_t  phys_addr,
    size_t    count
    )
{
    if (count == 0) {
        return;
    }
    /* Refused, the pages stay allocated: a leak, which is recoverable,
       where FreePages above TPL_NOTIFY is not. */
    if (!tpl_gate("axl_free_pages")) {
        return;
    }

    axl_bs()->FreePages((EFI_PHYSICAL_ADDRESS)phys_addr, (size_t)count);
}

#ifdef AXL_MEM_DEBUG
/** Whether @a ptr is the user pointer of a live AxlMem block; if so, where
 *  it was allocated. Compares addresses only -- @a ptr is never read, since
 *  it is normally a firmware buffer with no header in front of it. */
static
bool
live_block_at(
    const void   *ptr,
    const char  **file,
    size_t       *line
    )
{
    const AXL_MEM_HEADER  *cur;
    size_t                 nodes = 0;
    bool                   found = false;
    uintptr_t              lock  = mem_lock();

    /* Bounded by the counter, as _axl_mem_audit's walk is. */
    for (cur = mAllocList; cur != NULL && nodes <= mAllocCount; cur = cur->next) {
        if (user_ptr((AXL_MEM_HEADER *)cur) == ptr) {
            *file = cur->file;
            *line = cur->line;
            found = true;
            break;
        }
        nodes++;
    }
    mem_unlock(lock);
    return found;
}
#endif

void
axl_free_pool(
    void  *ptr
    )
{
    if (ptr == NULL) {
        return;
    }
    /* Refused, the buffer stays allocated: a leak, which is recoverable,
       where FreePool above TPL_NOTIFY is not. */
    if (!tpl_gate("axl_free_pool")) {
        return;
    }
#ifdef AXL_MEM_DEBUG
    {
        const char  *file = NULL;
        size_t       line = 0;

        /* An AxlMem block would hand the firmware an address it never gave
           out -- a corrupted pool, not an error. Refuse it, and keep the
           block for the axl_free it needs. */
        if (live_block_at(ptr, &file, &line)) {
            if (mem_may_log()) {
                axl_error("axl_free_pool: %p is an AxlMem block from %s:%llu; "
                          "free it with axl_free",
                          ptr, file != NULL ? file : "?",
                          (unsigned long long)line);
            }
            return;
        }
    }
#endif
    axl_backend_free(ptr);
}
