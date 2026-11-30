/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-async.h
 *
 * AP-offloaded async work queue with main-loop integration.
 *
 * Bridges AxlTask (AP core dispatch) with AxlLoop (main loop events).
 * Submit CPU-heavy work to an Application Processor while the BSP
 * continues servicing network, timers, and UI.  The done callback
 * fires on the BSP during an idle poll in the event loop.
 *
 * On single-core systems, work runs synchronously on the BSP (same
 * API, just blocking).
 *
 * @code
 * AxlAsync *async = axl_async_new(loop, 4);
 * AxlAsyncHandle h = axl_async_submit(async, verify_crc,
 *                                      chunk, arena, on_done);
 * // BSP continues — on_done fires when AP finishes
 * axl_async_free(async);
 * @endcode
 *
 * AP constraints: work functions cannot call Boot Services, protocol
 * calls, logging, or axl_malloc.  Use the arena for AP-side allocation.
 */

#ifndef AXL_ASYNC_H
#define AXL_ASYNC_H

#include <stdbool.h>
#include <stddef.h>
#include <axl/axl-task.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct AxlLoop AxlLoop;
typedef struct AxlAsync AxlAsync;
typedef uint32_t AxlAsyncHandle;
#define AXL_ASYNC_INVALID  0

// ---------------------------------------------------------------------------
// Lifecycle
// ---------------------------------------------------------------------------

/**
 * @brief Create a new async work queue.
 *
 * Creates an internal task pool and slot array.
 *
 * @return async handle, or NULL on failure.
 */
AxlAsync *
axl_async_new(
    AxlLoop *loop,         ///< event loop (idle source installed here)
    size_t   max_pending   ///< maximum concurrent async jobs
);

/**
 * @brief Free the async work queue. Drains pending work.
 *
 * Work still running on an AP is waited for, and each item's done_cb runs
 * here, on the calling processor, before the queue is freed (a cancelled
 * item's is suppressed, as always). So freeing the queue never drops a
 * completion, and no AP is left using its memory. The wait is as long as
 * the slowest work function, with no bound -- a work function that never
 * returns blocks this call -- but a wait that passes 10 seconds logs ONE
 * warning naming how many items are still pending (on a firmware with no
 * usable monotonic counter the wait is silent).
 *
 * **Once the pool's before-ExitBootServices hook has run** (an
 * ExitBootServices that failed and is being retried, say) its workers have
 * been told to stop and it runs as single-core, so its poll reaps nothing
 * more: this
 * no longer waits, and completions not yet reaped by then are abandoned,
 * their done_cbs never run.
 *
 * **From a done_cb of this same queue** the free is deferred, not refused:
 * the done_cb returns into the dispatch that called it (the loop's idle
 * poll, axl_async_submit() on a single-core machine, or a free already
 * draining), and that dispatch finishes the free -- draining as above --
 * once no done_cb of the queue is still running. Either way the caller must
 * not use @a async after the call.
 *
 * **No new work once a free has begun.** A submit on a queue being freed --
 * from a done_cb after it freed the queue, or from a done_cb this free's
 * drain is running (a chain's next item) -- is refused
 * (`AXL_ASYNC_INVALID`).
 */
void
axl_async_free(
    AxlAsync *async  ///< async handle (NULL-safe)
);

#ifdef AXL_HAVE_AUTOPTR
AXL_DEFINE_AUTOPTR_CLEANUP(AxlAsync, axl_async_free)
#endif

// ---------------------------------------------------------------------------
// Submit / cancel
// ---------------------------------------------------------------------------

/**
 * @brief Submit work to an AP core.
 *
 * On multi-core, dispatches @a work_fn to an AP and returns
 * immediately.  On single-core, runs @a work_fn and @a done_cb
 * synchronously before returning.
 *
 * **If @a done_cb may free its queue, do not use @a async after this
 * returns.** On single-core the done_cb runs inside this call, and a free
 * it asks for is completed before this returns -- the handle returned is
 * still that of work that ran, but the queue is gone. On multi-core the
 * queue goes when the loop dispatch that runs the done_cb returns. Either
 * way the submitter's last use of @a async is this call.
 *
 * @return handle for axl_async_cancel, or AXL_ASYNC_INVALID on failure.
 */
AxlAsyncHandle
axl_async_submit(
    AxlAsync        *async,   ///< async handle
    AxlTaskProc      work_fn, ///< AP work function (same as AxlTaskProc)
    void            *data,    ///< argument passed to work_fn and done_cb
    AxlArena        *arena,   ///< arena for AP allocations (NULL OK)
    AxlTaskComplete  done_cb  ///< BSP callback when done (NULL = fire-and-forget)
);

/**
 * @brief Cancel pending async work (best-effort).
 *
 * AP work continues to completion, but done_cb is suppressed.
 *
 * @return true if cancelled, false if handle invalid or already completed.
 */
bool
axl_async_cancel(
    AxlAsync       *async,   ///< async handle
    AxlAsyncHandle  handle   ///< handle from axl_async_submit
);

// ---------------------------------------------------------------------------
// Query
// ---------------------------------------------------------------------------

/**
 * @brief Get the number of pending (in-flight) async jobs.
 *
 * @return number of jobs submitted but not yet completed.
 */
size_t
axl_async_pending(
    AxlAsync *async  ///< async handle
);

#ifdef __cplusplus
}
#endif

#endif /* AXL_ASYNC_H */
