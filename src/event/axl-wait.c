/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-wait.c
    Interruptible wait helpers + shared internal primitive that all
    wait-style AXL APIs build on (AxlEvent, axl_wait_*, Tier 4
    per-protocol helpers). Every path ultimately delegates to
    AxlLoop — there is no event multiplexing or Ctrl-C handling
    implemented here.
**/

#include "axl-wait-internal.h"
#include "axl-cancellable-internal.h"
#include "../backend/axl-backend.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include <axl/axl-log.h>
#include <axl/axl-loop.h>
#include <axl/axl-wait.h>

AXL_LOG_DOMAIN("wait");

/* Defined in src/loop/axl-loop.c. Forward-declared here because axl-loop's
   internal header is src/loop-only; this is the re-entrancy query the guard
   below uses. See docs/AXL-Loop-Reentrancy-Plan.md Item 1. */
bool _axl_loop_in_callback(void);

// ---------------------------------------------------------------------------
// Macros
// ---------------------------------------------------------------------------

/* GCC's warn_unused_result isn't silenced by a plain (void) cast; use
   an assign-then-ignore pattern. The sleep family genuinely doesn't
   care about AXL_CANCELLED — Ctrl-C returns early anyway, and void
   return matches POSIX ergonomics. */
#define AXL_IGNORE_RC(expr) do { int _rc = (expr); (void)_rc; } while (0)

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

typedef struct {
    AxlLoop   *loop;
    AxlCondFn  cond_fn;
    void      *cond_ctx;
    AxlTickFn  tick_fn;
    void      *tick_ctx;
    bool       condition_met;
    bool       timed_out;
    bool       cancelled;
    AxlCancellable *cancel;   ///< for on_wait_break
    uint64_t   timeout_left_ms;   ///< timeout still to arm after the current timer
    AxlSourceId timeout_source;   ///< the timer armed now (re-armed per chunk)
} WaitCtx;

typedef struct {
    volatile const uint64_t *word;
    uint64_t                 not_ready_value;
} WordCondCtx;

/* Default tick cadence when caller needs periodic condition checks
   but has not supplied a specific period. 1 ms matches the granularity
   of the old `axl_backend_stall(1000)` idiom this API replaces. */
#define AXL_WAIT_DEFAULT_TICK_US  1000ULL

// ---------------------------------------------------------------------------
// Static prototypes
// ---------------------------------------------------------------------------

static bool on_wait_timeout(void *data);

// ---------------------------------------------------------------------------
// Loop callbacks
// ---------------------------------------------------------------------------

static bool
on_wait_event(void *data)
{
    WaitCtx *w = (WaitCtx *)data;

    w->condition_met = true;
    axl_loop_quit(w->loop);
    return AXL_SOURCE_REMOVE;
}

/* Arm the next timer of a wait's timeout: at most UINT32_MAX ms (what
   axl_loop_add_timeout counts), the rest left for on_wait_timeout. */
static AxlSourceId
wait_arm_timeout(
    WaitCtx *w)
{
    uint64_t chunk = w->timeout_left_ms > UINT32_MAX ? UINT32_MAX : w->timeout_left_ms;

    w->timeout_left_ms -= chunk;
    return axl_loop_add_timeout(w->loop, (uint32_t)chunk, on_wait_timeout, w);
}

static bool
on_wait_timeout(void *data)
{
    WaitCtx *w = (WaitCtx *)data;

    /* A timeout past what one timer counts (2^32 ms) is armed in chunks;
       this one is done, the next goes on. */
    if (w->timeout_left_ms > 0) {
        w->timeout_source = wait_arm_timeout(w);
        if (w->timeout_source != 0) {
            return AXL_SOURCE_REMOVE;
        }
        /* No source for the next chunk (the table full): the wait ends
           early, so say so rather than time out in silence. */
        axl_error("wait: cannot re-arm a long timeout (%llu ms left); ending the wait",
                  (unsigned long long)w->timeout_left_ms);
    }
    w->timed_out = true;
    axl_loop_quit(w->loop);
    return AXL_SOURCE_REMOVE;
}

static bool
on_wait_cancel(void *data)
{
    WaitCtx *w = (WaitCtx *)data;

    w->cancelled = true;
    axl_loop_quit(w->loop);
    return AXL_SOURCE_REMOVE;
}

/* The Shell's break, for a cancellable that claims it: cancel the token (so
   the waits after this one end at once) and end this one as cancelled. */
static bool
on_wait_break(void *data)
{
    WaitCtx *w = (WaitCtx *)data;

    axl_cancellable_cancel(w->cancel);
    return on_wait_cancel(data);
}

static bool
on_wait_tick(void *data)
{
    WaitCtx *w = (WaitCtx *)data;

    if (w->tick_fn != NULL) {
        w->tick_fn(w->tick_ctx);
    }
    if (w->cond_fn != NULL && w->cond_fn(w->cond_ctx)) {
        w->condition_met = true;
        axl_loop_quit(w->loop);
        return AXL_SOURCE_REMOVE;
    }
    return AXL_SOURCE_CONTINUE;
}

// ---------------------------------------------------------------------------
// Internal primitive (shared by AxlEvent / axl_wait_* / Tier 4)
// ---------------------------------------------------------------------------

AxlStatus
_axl_event_wait_timeout_with_tick(
    AxlEventHandle  event,
    AxlCondFn       cond_fn,
    void           *cond_ctx,
    AxlTickFn       tick_fn,
    void           *tick_ctx,
    uint64_t        tick_us,
    AxlCancellable *cancel,
    uint64_t        timeout_us
    )
{
    WaitCtx        w;
    AxlLoop       *loop;
    AxlEventHandle cancel_event;
    AxlSourceId    event_source;
    AxlSourceId    tick_source;
    AxlSourceId    cancel_source;
    AxlSourceId    break_source;
    AxlEventHandle break_event;
    uint64_t       tick_ms;
    uint64_t       timeout_ms;
    bool           need_tick;
    int            rc;

    /* Fast path: already cancelled. Report immediately without loop. */
    if (axl_cancellable_is_cancelled(cancel)) {
        return AXL_CANCELLED;
    }

    /* Fast path: condition already holds. No loop, no allocation. */
    if (cond_fn != NULL && cond_fn(cond_ctx)) {
        return AXL_OK;
    }

    /* Re-entrancy guard (warn-first; docs/AXL-Loop-Reentrancy-Plan.md Item 1).
       A blocking wait reached from inside a loop callback (an HTTP/WS handler,
       a timer/source callback, a driver-pump tick) nests a NEW loop
       re-entrantly — the bug class behind the SoftBMC wedges. The right answer
       is the async API; this surfaces the call site loudly. It still PROCEEDS
       (the raised-TPL fallback keeps it from hard-wedging) — a later phase
       flips this to a hard AXL_BUSY once consumers are converted. */
    if (_axl_loop_in_callback()) {
        axl_warning("synchronous wait invoked from inside a loop callback: this "
                    "nests an event loop re-entrantly. Use the async API "
                    "(axl_*_async) instead. Proceeding for now; a future release "
                    "will reject this with AXL_BUSY.");
    }

    loop = axl_loop_new();
    if (loop == NULL) {
        axl_error("failed to create wait loop");
        return AXL_ERR;
    }

    w.loop = loop;
    w.cond_fn = cond_fn;
    w.cond_ctx = cond_ctx;
    w.tick_fn = tick_fn;
    w.tick_ctx = tick_ctx;
    w.condition_met = false;
    w.timed_out = false;
    w.cancelled = false;
    w.cancel = cancel;
    break_source = 0;
    event_source = 0;
    tick_source = 0;
    cancel_source = 0;

    if (event != NULL) {
        event_source = axl_loop_add_event(loop, event, on_wait_event, &w);
    }

    w.timeout_left_ms = 0;
    w.timeout_source = 0;
    if (timeout_us > 0) {
        timeout_ms = timeout_us / 1000;
        if (timeout_ms == 0) {
            timeout_ms = 1;  /* round sub-ms timeouts up */
        }
        /* Not a 32-bit cast: 2^32 + 50 ms once became a 50 ms wait, and an
           exact multiple of 2^32 a 0 ms one that never fires. */
        w.timeout_left_ms = timeout_ms;
        w.timeout_source = wait_arm_timeout(&w);
    }

    cancel_event = _axl_cancellable_event(cancel);
    if (cancel_event != NULL) {
        cancel_source = axl_loop_add_event(loop, cancel_event,
                                           on_wait_cancel, &w);
    }

    /* A cancellable that claims the Shell's break: in resident code the
       loop itself never reads it (see axl_loop_set_intercept_break). */
    break_event = _axl_cancellable_on_break(cancel) ? axl_backend_shell_break_event() : NULL;
    if (break_event != NULL) {
        break_source = axl_loop_add_event(loop, break_event, on_wait_break, &w);
    }

    /* Install a tick if the caller asked for one, or if we have a
       condition to poll but nothing else that would wake the loop. */
    need_tick = (tick_us > 0) ||
                (cond_fn != NULL && tick_fn == NULL && event == NULL);
    if (need_tick) {
        tick_ms = tick_us / 1000;
        if (tick_ms == 0) {
            tick_ms = AXL_WAIT_DEFAULT_TICK_US / 1000;
        }
        tick_source = axl_loop_add_timer(loop, (uint32_t)tick_ms,
                                         on_wait_tick, &w);
    }

    rc = axl_loop_run(loop);

    /* Explicitly deregister each source before freeing the loop. The
       loop would free cleanly either way, but an active caller-owned
       event source at loop_free triggers the lifetime-ordering
       warning added to protect consumers from UAF — our ephemeral
       loop isn't a UAF risk (nobody else holds the source id) but we
       should model the expected pattern anyway. */
    if (event_source != 0) {
        axl_loop_remove_source(loop, event_source);
    }
    if (w.timeout_source != 0) {
        axl_loop_remove_source(loop, w.timeout_source);
    }
    if (tick_source != 0) {
        axl_loop_remove_source(loop, tick_source);
    }
    if (cancel_source != 0) {
        axl_loop_remove_source(loop, cancel_source);
    }
    if (break_source != 0) {
        axl_loop_remove_source(loop, break_source);
    }
    axl_loop_free(loop);

    if (w.condition_met) {
        return AXL_OK;
    }
    if (w.cancelled) {
        return AXL_CANCELLED;
    }
    if (rc == -1 && !w.timed_out) {
        return AXL_CANCELLED;  /* Ctrl-C / shell break */
    }
    return AXL_TIMEOUT;
}

// ---------------------------------------------------------------------------
// Tier 1 — sleep (void return, no cancel, ergonomic)
// ---------------------------------------------------------------------------

void
axl_sleep(uint64_t seconds)
{
    AXL_IGNORE_RC(axl_wait_ms(NULL, seconds * 1000));
}

void
axl_msleep(uint64_t milliseconds)
{
    AXL_IGNORE_RC(axl_wait_ms(NULL, milliseconds));
}

void
axl_usleep(uint64_t microseconds)
{
    /* Round sub-ms durations up to 1ms — the underlying wait
       primitive uses millisecond-granularity timers. Callers who
       need sub-millisecond precision should use the backend's
       Stall primitive directly (internal, not exposed). */
    AXL_IGNORE_RC(axl_wait_ms(NULL, (microseconds + 999) / 1000));
}

// ---------------------------------------------------------------------------
// Tier 2 — zero-callback convenience
// ---------------------------------------------------------------------------

static bool
flag_cond(void *ctx)
{
    volatile const bool *flag = (volatile const bool *)ctx;
    return *flag;
}

AxlStatus
axl_wait_for_flag(
    volatile const bool *flag,
    AxlCancellable      *cancel,
    uint64_t             timeout_us
    )
{
    if (flag == NULL) {
        return AXL_ERR;
    }
    return _axl_event_wait_timeout_with_tick(NULL, flag_cond, (void *)flag,
                                             NULL, NULL, 0,
                                             cancel, timeout_us);
}

static bool
word_cond(void *ctx)
{
    WordCondCtx *c = (WordCondCtx *)ctx;
    return *c->word != c->not_ready_value;
}

AxlStatus
axl_wait_for_word(
    volatile const uint64_t *word,
    uint64_t                 not_ready_value,
    AxlCancellable          *cancel,
    uint64_t                 timeout_us
    )
{
    WordCondCtx ctx;

    if (word == NULL) {
        return AXL_ERR;
    }

    ctx.word = word;
    ctx.not_ready_value = not_ready_value;
    return _axl_event_wait_timeout_with_tick(NULL, word_cond, &ctx,
                                             NULL, NULL, 0,
                                             cancel, timeout_us);
}

AxlStatus
axl_wait_ms(
    AxlCancellable *cancel,
    uint64_t        ms
    )
{
    AxlStatus rc;

    if (ms == 0) {
        return AXL_OK;
    }

    /* In microseconds below: past UINT64_MAX / 1000 ms (5.8e11 years) the
       product would overflow, so the longest wait there is stands in. */
    rc = _axl_event_wait_timeout_with_tick(NULL, NULL, NULL,
                                           NULL, NULL, 0,
                                           cancel,
                                           ms > UINT64_MAX / 1000 ? UINT64_MAX : ms * 1000);
    /* Pure sleep has no condition or event, so the timeout firing IS
       the success case. The primitive can't tell sleep apart from a
       failed-to-satisfy wait, so map AXL_TIMEOUT → AXL_OK here.
       AXL_CANCELLED propagates through unchanged. */
    return (rc == AXL_TIMEOUT) ? AXL_OK : rc;
}

// ---------------------------------------------------------------------------
// Tier 3 — callback form
// ---------------------------------------------------------------------------

AxlStatus
axl_wait_for(
    AxlCondFn       cond_fn,
    void           *cond_ctx,
    AxlCancellable *cancel,
    uint64_t        timeout_us
    )
{
    if (cond_fn == NULL) {
        return AXL_ERR;
    }
    return _axl_event_wait_timeout_with_tick(NULL, cond_fn, cond_ctx,
                                             NULL, NULL, 0,
                                             cancel, timeout_us);
}

AxlStatus
axl_wait_for_with_tick(
    AxlCondFn       cond_fn,
    void           *cond_ctx,
    AxlTickFn       tick_fn,
    void           *tick_ctx,
    uint64_t        tick_us,
    AxlCancellable *cancel,
    uint64_t        timeout_us
    )
{
    if (cond_fn == NULL) {
        return AXL_ERR;
    }
    return _axl_event_wait_timeout_with_tick(NULL, cond_fn, cond_ctx,
                                             tick_fn, tick_ctx, tick_us,
                                             cancel, timeout_us);
}
