/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-async.c
    AP-offloaded async work queue — bridges AxlTask with AxlLoop.

    Thin wrapper around axl_task_pool_submit.  An idle source polls
    for AP completion and fires done callbacks on the BSP.  Single-core
    fallback runs work synchronously (same API).
**/

#include "../backend/axl-backend.h"
#include "axl-task-internal.h"
#include <axl/axl-async.h>
#include <axl/axl-loop.h>
#include <axl/axl-mem.h>
#include <axl/axl-log.h>

AXL_LOG_DOMAIN("async");

// ---------------------------------------------------------------------------
// Internal types
// ---------------------------------------------------------------------------

typedef struct {
    AxlAsync        *async;      /* back-pointer for completion wrapper */
    AxlAsyncHandle   handle;
    AxlTaskId        task_id;
    AxlTaskProc      work_fn;
    AxlTaskComplete  done_cb;
    void            *data;
    bool             active;
    bool             cancelled;
} AsyncSlot;

// ---------------------------------------------------------------------------
// Async struct
// ---------------------------------------------------------------------------

struct AxlAsync {
    AxlTaskPool   *pool;
    AxlLoop       *loop;
    AsyncSlot     *slots;
    size_t         max_slots;
    size_t         pending_count;
    uint32_t       next_handle;
    AxlSourceId    idle_source_id;
    /* Reentrancy (axl_async_free from a done_cb). A done_cb runs inside a
       dispatch that still holds the queue -- the task pool's poll (idle
       source, drain) or its single-core submit -- so freeing it there would
       pull the queue and the pool out from under that dispatch. */
    uint32_t       cb_depth;        /* done_cbs running now (nested: >1) */
    bool           free_requested;  /* axl_async_free was called: from a
                                       done_cb (finished when the outermost
                                       dispatch returns) or draining now. Either
                                       way the queue takes no more work. */
};

// ---------------------------------------------------------------------------
// Internal: work + completion wrappers
// ---------------------------------------------------------------------------

static void
async_work_wrapper(
    AxlArena *arena,
    void     *arg
    )
{
    AsyncSlot *slot = (AsyncSlot *)arg;

    slot->work_fn(arena, slot->data);
}

static void
async_complete_wrapper(
    AxlArena *arena,
    void     *arg
    )
{
    AsyncSlot *slot = (AsyncSlot *)arg;
    AxlAsync  *async = slot->async;

    if (!slot->cancelled && slot->done_cb != NULL) {
        async->cb_depth++;
        slot->done_cb(arena, slot->data);
        async->cb_depth--;
    }

    slot->active = false;
    if (async->pending_count > 0) {
        async->pending_count--;
    } else {
        axl_warning("async complete with pending_count already 0");
    }
}

// ---------------------------------------------------------------------------
// Internal: teardown
// ---------------------------------------------------------------------------

/* When the drain warns (axl_async_set_drain_warn_us: a test lowers it). */
static uint64_t mDrainWarnUs = AXL_AP_ANSWER_TIMEOUT_US;

uint64_t
axl_async_set_drain_warn_us(
    uint64_t us
    )
{
    uint64_t prev = mDrainWarnUs;

    mDrainWarnUs = us;
    return prev;
}

/* Drain and free @async. The drain waits for every submitted work item to
   finish and runs its done_cb here, on the BSP: one poll reaps only what has
   ALREADY finished, and work still running on an AP would otherwise lose its
   done_cb -- and, not yet started, read its AsyncSlot after the free. The
   wait is unbounded (a done_cb is never dropped), but one that outlasts
   mDrainWarnUs (AXL_AP_ANSWER_TIMEOUT_US) says so, once. Once the pool's
   before-ExitBootServices hook has run (a failed ExitBootServices being
   retried, say) the pool is single-core and its poll returns 0, so the wait
   ends there too, abandoning any DONE slot it had not reaped.

   The queue is marked dying FIRST: a done_cb the drain runs may submit (a
   chain's next item), and an accepted submit would re-arm the idle source
   with this queue as its data after the removal below -- run on freed
   memory at the loop's next dispatch. Refused instead; and any source still
   registered after the drain is removed again before the free. */
static void
async_destroy(
    AxlAsync *async
    )
{
    uint64_t  start;
    uint64_t  now;
    bool      warned = false;

    async->free_requested = true;
    if (async->idle_source_id != 0) {
        axl_loop_remove_source(async->loop, async->idle_source_id);
        async->idle_source_id = 0;
    }

    start = axl_backend_get_monotonic_us();
    while (async->pending_count > 0
           && !axl_task_pool_is_single_core(async->pool)) {
        if (axl_task_pool_poll(async->pool) != 0) {
            continue;
        }
        /* 0: the clock is unusable -- never asked again (on x64 an unusable
           counter re-runs its calibration on every read). A later read
           below start (a 0 from a clock that failed since) is no time
           passed, not an underflow to ~2^64. */
        now = (!warned && start != 0) ? axl_backend_get_monotonic_us() : 0;
        if (now > start && now - start >= mDrainWarnUs) {
            axl_warning("axl_async_free: %zu work item(s) still running on an AP"
                        " after %llu ms; waiting for them (a done callback is"
                        " never dropped)", async->pending_count,
                        (unsigned long long)(mDrainWarnUs / 1000u));
            warned = true;
        }
        axl_backend_cpu_pause();
    }

    if (async->idle_source_id != 0) {
        axl_loop_remove_source(async->loop, async->idle_source_id);
        async->idle_source_id = 0;
    }
    axl_free(async->slots);
    axl_task_pool_free(async->pool);
    axl_free(async);
}

/* After a dispatch that may have run done_cbs: is a free one of them asked
   for due -- no done_cb still on the stack? The dispatch then destroys. */
static bool
async_free_due(
    const AxlAsync *async
    )
{
    return async->free_requested && async->cb_depth == 0;
}

// ---------------------------------------------------------------------------
// Internal: idle source for polling AP completion
// ---------------------------------------------------------------------------

static bool
async_idle_poll(void *data)
{
    AxlAsync *async = (AxlAsync *)data;

    axl_task_pool_poll(async->pool);

    if (async_free_due(async)) {
        /* A done_cb freed the queue: this source goes with it, by its own
           return rather than a removal from inside its callback. */
        async->idle_source_id = 0;
        async_destroy(async);
        return AXL_SOURCE_REMOVE;
    }

    if (async->pending_count == 0) {
        async->idle_source_id = 0;
        return AXL_SOURCE_REMOVE;
    }
    return AXL_SOURCE_CONTINUE;
}

static void
ensure_idle_source(AxlAsync *async)
{
    if (async->idle_source_id != 0) {
        return;
    }
    async->idle_source_id = axl_loop_add_idle(async->loop,
                                              async_idle_poll, async);
}

// ---------------------------------------------------------------------------
// Public API
// ---------------------------------------------------------------------------

AxlAsync *
axl_async_new(
    AxlLoop *loop,
    size_t   max_pending
    )
{
    AxlAsync *async;

    if (loop == NULL) {
        return NULL;
    }

    if (max_pending == 0) {
        max_pending = 4;
    }

    async = axl_calloc(1, sizeof(AxlAsync));
    if (async == NULL) {
        return NULL;
    }

    async->slots = axl_calloc(max_pending, sizeof(AsyncSlot));
    if (async->slots == NULL) {
        axl_free(async);
        return NULL;
    }

    async->max_slots = max_pending;
    async->next_handle = 1;
    async->loop = loop;

    async->pool = axl_task_pool_new();
    if (async->pool == NULL) {
        axl_free(async->slots);
        axl_free(async);
        return NULL;
    }

    return async;
}

void
axl_async_free(
    AxlAsync *async
    )
{
    if (async == NULL) {
        return;
    }
    if (async->cb_depth > 0) {
        /* From a done_cb: its dispatch -- the idle poll, a single-core
           submit, or this queue's own drain -- still holds the queue, and
           finishes the free when it returns (the drain: it is freeing). */
        async->free_requested = true;
        return;
    }
    async_destroy(async);
}

AxlAsyncHandle
axl_async_submit(
    AxlAsync        *async,
    AxlTaskProc      work_fn,
    void            *data,
    AxlArena        *arena,
    AxlTaskComplete  done_cb
    )
{
    AsyncSlot *slot;
    AxlTaskId  tid;
    size_t     i;

    if (async == NULL || work_fn == NULL || async->free_requested) {
        return AXL_ASYNC_INVALID;   /* a queue being freed takes no more work */
    }

    /* Find free slot */
    slot = NULL;
    for (i = 0; i < async->max_slots; i++) {
        if (!async->slots[i].active) {
            slot = &async->slots[i];
            break;
        }
    }

    if (slot == NULL) {
        axl_debug("async queue full (%zu pending)", async->pending_count);
        return AXL_ASYNC_INVALID;
    }

    /* Fill slot */
    slot->async     = async;
    slot->handle    = async->next_handle++;
    if (slot->handle == AXL_ASYNC_INVALID) {
        slot->handle = async->next_handle++;
    }
    slot->work_fn   = work_fn;
    slot->done_cb   = done_cb;
    slot->data      = data;
    slot->active    = true;
    slot->cancelled = false;

    /* Increment before submit — single-core path runs complete_wrapper
       synchronously during submit, which decrements pending_count */
    async->pending_count++;

    tid = axl_task_pool_submit(async->pool, async_work_wrapper, slot, arena,
                               async_complete_wrapper);

    if (tid == AXL_TASK_ID_INVALID) {
        /* All AP workers busy (multi-core only — single-core always succeeds) */
        slot->active = false;
        async->pending_count--;
        return AXL_ASYNC_INVALID;
    }

    /* Single-core: the done_cb ran inside the submit, and may have freed the
       queue. */
    if (async->free_requested) {
        AxlAsyncHandle handle = slot->handle;
        if (async_free_due(async)) {
            async_destroy(async);   /* the queue is gone: see the header */
        }
        return handle;
    }

    slot->task_id = tid;

    /* Install idle source to poll for completion (no-op if single-core
       already completed synchronously — pending_count is back to 0) */
    if (async->pending_count > 0) {
        ensure_idle_source(async);
    }

    return slot->handle;
}

bool
axl_async_cancel(
    AxlAsync       *async,
    AxlAsyncHandle  handle
    )
{
    size_t i;

    if (async == NULL || handle == AXL_ASYNC_INVALID) {
        return false;
    }

    for (i = 0; i < async->max_slots; i++) {
        if (async->slots[i].active && async->slots[i].handle == handle) {
            async->slots[i].cancelled = true;
            return true;
        }
    }

    return false;
}

size_t
axl_async_pending(
    AxlAsync *async
    )
{
    if (async == NULL) {
        return 0;
    }
    return async->pending_count;
}
