/** @file axl-test-task.c
    Test application for AxlTask — arena, task pool, buffer pool, async.

    Runs twice: on the one-vCPU `unit` guest, where the task pool has no
    workers and runs everything synchronously, and on the four-vCPU
    `unit_smp4` guest (the unit-mp pass, --cpus=4), where the work runs on
    real APs. Every pool and async assertion runs on both and states the
    answer for each against the HARNESS's vCPU count (test_expected_cpus), so
    the assertion count is the same on both guests and a pass that landed on
    one vCPU fails instead of passing on the fallback.
**/

#include "axl-test.h"
#include <axl/axl-log.h>
#include <axl/axl-task.h>
#include <axl/axl-buf-pool.h>
#include <axl/axl-async.h>
#include <axl/axl-loop.h>
#include <axl/axl-time.h>
#include "../../src/task/axl-task-internal.h"   /* the drain-warning seam */

/* The guest's vCPUs, as the harness gave them (main sets it). */
static unsigned int g_expected_cpus = 1;

/* How long the BSP waits for AP work that should take microseconds. A miss
   is a FAIL that names the wait, never a hang. */
#define TASK_WAIT_US  5000000u

/* How long a gated task spins for its gate, in iterations. On APs the test
   opens the gate itself, so the bound is only a backstop against a gate
   never opened (~5-15 s at KVM speed) -- far longer than any BSP vCPU
   preemption, which a ~1 s bound did not reliably outlast. On one vCPU the
   task runs INSIDE the submit, before the gate can open, so it spins the
   whole bound: kept tiny there. */
#define GATE_SPINS_MP   (1ull << 34)
#define GATE_SPINS_UNI  (1ull << 10)

static volatile uint32_t gate_open;

/* A task that waits for the BSP to open the gate, and records whether it
   saw it open: it can only if it ran BESIDE its submitter. */
static void
gated_proc(AxlArena *arena, void *arg)
{
    volatile uint32_t *seen = (volatile uint32_t *)arg;
    uint64_t spins = g_expected_cpus > 1 ? GATE_SPINS_MP : GATE_SPINS_UNI;

    (void)arena;
    while (gate_open == 0 && spins-- > 0) {
        __asm__ volatile("" ::: "memory");
    }
    *seen = gate_open;
}

// ---------------------------------------------------------------------------
// Arena tests
// ---------------------------------------------------------------------------

static void
test_arena_basic(void)
{
    AxlArena *a;
    void *p1;
    void *p2;
    size_t rem;

    a = axl_arena_new(1024);
    test_check(a != NULL, "arena: create");
    if (a == NULL) {
        return;
    }

    test_check(axl_arena_capacity(a) == 1024, "arena: capacity is 1024");
    test_check(axl_arena_remaining(a) == 1024, "arena: remaining is 1024");

    p1 = axl_arena_alloc(a, 100);
    test_check(p1 != NULL, "arena: alloc 100");
    test_check(((uintptr_t)p1 & 7) == 0, "arena: alloc aligned");

    if (p1 != NULL) {
        axl_memset(p1, 0xAB, 100);
        test_check(*((uint8_t *)p1) == 0xAB, "arena: write/read");
    }

    rem = axl_arena_remaining(a);
    test_check(rem < 1024, "arena: remaining decreased");

    p2 = axl_arena_alloc(a, 200);
    test_check(p2 != NULL, "arena: alloc 200");
    test_check(p2 != p1, "arena: different pointers");

    /* A size whose sum with the offset wraps is refused, and leaves the
       arena as it was. The old check added the two and wrapped: it passed,
       returned a pointer, and moved the offset BACKWARDS, so the next
       allocation overlapped p1 and p2. */
    rem = axl_arena_remaining(a);
    test_check(axl_arena_alloc(a, SIZE_MAX) == NULL, "arena: alloc(SIZE_MAX) is NULL");
    test_check(axl_arena_alloc(a, SIZE_MAX - 4) == NULL, "arena: alloc(SIZE_MAX-4) is NULL");
    test_check(axl_arena_remaining(a) == rem, "arena: a refused huge alloc leaves remaining as it was");
    void *p3 = axl_arena_alloc(a, 8);
    test_check(p3 != NULL && (uint8_t *)p3 >= (uint8_t *)p2 + 200,
               "arena: the next alloc follows p2, not over it");

    /* A capacity that is not a multiple of the alignment: the next aligned
       offset lies PAST the end, and must not be subtracted from it. */
    AxlArena *odd = axl_arena_new(12);
    test_check(odd != NULL && axl_arena_alloc(odd, 12) != NULL, "arena(12): alloc 12 fits");
    test_check(odd != NULL && axl_arena_alloc(odd, 1) == NULL,
               "arena(12): a 1-byte alloc whose aligned offset is past the end is NULL");
    test_check(odd != NULL && axl_arena_remaining(odd) == 0, "arena(12): remaining stays 0");
    axl_arena_free(odd);

    axl_arena_free(a);
}

static void
test_arena_reset(void)
{
    AxlArena *a;

    a = axl_arena_new(512);
    if (a == NULL) {
        return;
    }

    axl_arena_alloc(a, 256);
    test_check(axl_arena_remaining(a) < 512, "arena: used after alloc");

    axl_arena_reset(a);
    test_check(axl_arena_remaining(a) == 512, "arena: reset restores capacity");

    axl_arena_free(a);
}

static void
test_arena_exhaustion(void)
{
    AxlArena *a;
    void *p;

    a = axl_arena_new(64);
    if (a == NULL) {
        return;
    }

    p = axl_arena_alloc(a, 48);
    test_check(p != NULL, "arena: alloc 48 fits");

    p = axl_arena_alloc(a, 48);
    test_check(p == NULL, "arena: exhaustion returns NULL");

    axl_arena_free(a);
}

// ---------------------------------------------------------------------------
// Task pool tests
// ---------------------------------------------------------------------------

static volatile bool     task_ran;
static volatile bool     complete_fired;
static volatile uint32_t completions;

static void
task_test_proc(AxlArena *arena, void *arg)
{
    size_t *result;

    (void)arg;
    task_ran = true;

    if (arena != NULL) {
        result = axl_arena_alloc(arena, sizeof(size_t));
        if (result != NULL) {
            *result = 42;
        }
    }
}

static void
task_test_complete(AxlArena *arena, void *arg)
{
    (void)arena;
    (void)arg;
    complete_fired = true;
    completions++;
}

/* Poll @pool until @want completions have been reaped, or TASK_WAIT_US. On
   one vCPU they were reaped inside the submits already. */
static bool
task_wait_completions(AxlTaskPool *pool, uint32_t want)
{
    uint64_t start = axl_time_get_us();

    while (completions < want) {
        axl_task_pool_poll(pool);
        if (axl_time_get_us() - start > TASK_WAIT_US) {
            return false;
        }
    }
    return true;
}

static void
test_task_pool_workers(void)
{
    AxlTaskPool *pool;
    AxlTaskId id;
    AxlArena *arena;
    const unsigned int cpus = g_expected_cpus;

    pool = axl_task_pool_new();
    test_check(pool != NULL, "task: pool created");
    if (pool == NULL) {
        test_skip_n(9, "task: no pool");
        return;
    }

    test_check(axl_task_pool_is_single_core(pool) == (cpus == 1),
               "task: single-core exactly when the guest has one vCPU");
    test_check(axl_task_pool_worker_count(pool) == cpus - 1,
               "task: one worker per AP (none on one vCPU)");

    task_ran = false;
    complete_fired = false;
    completions = 0;

    arena = axl_arena_new(256);
    test_check(arena != NULL, "task: arena for submit");

    id = axl_task_pool_submit(pool, task_test_proc, NULL, arena,
                              task_test_complete);
    test_check(id != AXL_TASK_ID_INVALID, "task: submit returns valid ID");
    test_check(task_wait_completions(pool, 1),
               "task: on_complete fired (in submit on one vCPU, from poll on APs)");
    test_check(task_ran, "task: proc ran");
    test_check(axl_task_pool_done(pool, id), "task: done returns true");
    test_check(axl_arena_remaining(arena) < 256, "task: proc allocated from its arena");
    test_check(axl_task_pool_available(pool) == cpus - 1,
               "task: every worker free again once reaped (none on one vCPU)");

    axl_arena_free(arena);
    axl_task_pool_free(pool);
}

/* The control that the MP pass SEES its APs: a task that can only see its
   gate open if it runs beside the submitter. On one vCPU it runs inside the
   submit, before the gate opens. */
static void
test_task_pool_concurrent(void)
{
    AxlTaskPool *pool;
    uint32_t seen = 0;
    const unsigned int cpus = g_expected_cpus;

    pool = axl_task_pool_new();
    test_check(pool != NULL, "task concurrent: pool created");
    if (pool == NULL) {
        test_skip_n(3, "task concurrent: no pool");
        return;
    }

    gate_open = 0;
    completions = 0;
    AxlTaskId id = axl_task_pool_submit(pool, gated_proc, &seen, NULL,
                                        task_test_complete);
    gate_open = 1;
    test_check(id != AXL_TASK_ID_INVALID, "task concurrent: submit accepted");
    test_check(task_wait_completions(pool, 1), "task concurrent: the task completed");
    test_check(seen == (cpus > 1 ? 1u : 0u),
               "task concurrent: a task runs beside its submitter exactly when"
               " the guest has APs");

    axl_task_pool_free(pool);
}

/* Every worker busy: a submit is refused (AXL_TASK_ID_INVALID) rather than
   queued or run on the BSP. On one vCPU nothing is ever busy: it runs at
   once. */
static void
test_task_pool_all_busy(void)
{
    AxlTaskPool *pool;
    uint32_t seen[8] = {0};
    const unsigned int cpus = g_expected_cpus;
    uint32_t accepted = 0;

    pool = axl_task_pool_new();
    test_check(pool != NULL, "task busy: pool created");
    if (pool == NULL) {
        test_skip_n(4, "task busy: no pool");
        return;
    }

    gate_open = 0;
    completions = 0;
    /* One gated task per worker: each holds its AP until the gate opens. */
    uint32_t workers = (uint32_t)axl_task_pool_worker_count(pool);
    for (uint32_t i = 0; i < workers && i < 8; i++) {
        if (axl_task_pool_submit(pool, gated_proc, &seen[i], NULL,
                                 task_test_complete) != AXL_TASK_ID_INVALID) {
            accepted++;
        }
    }
    test_check(accepted == cpus - 1, "task busy: every worker took a task");
    test_check(axl_task_pool_available(pool) == 0, "task busy: no worker available");

    AxlTaskId extra = axl_task_pool_submit(pool, task_test_proc, NULL, NULL,
                                           task_test_complete);
    if (extra != AXL_TASK_ID_INVALID) {
        accepted++;
    }
    test_check((extra == AXL_TASK_ID_INVALID) == (cpus > 1),
               "task busy: a submit with every worker busy is refused"
               " (one vCPU: it runs at once)");

    gate_open = 1;
    test_check(task_wait_completions(pool, accepted),
               "task busy: every accepted task completes once the gate opens");

    axl_task_pool_free(pool);
}

/* A nested wait from on_complete: the callback polls its own pool again (as
   a nested loop's idle source would). The slot it was called for must not
   be reaped a second time. On one vCPU on_complete runs inside submit and a
   poll reaps nothing, so it is once by construction there; on APs the slot
   is still being reaped when the nested poll looks at it. */
typedef struct {
    AxlTaskPool *pool;
    uint32_t     runs;
} PollReentry;

static void
poll_reentry_complete(AxlArena *arena, void *arg)
{
    PollReentry *r = (PollReentry *)arg;

    (void)arena;
    if (++r->runs == 1) {
        axl_task_pool_poll(r->pool);   /* the nested wait's poll */
    }
    completions++;
}

static void
poll_reentry_proc(AxlArena *arena, void *arg)
{
    (void)arena;
    (void)arg;
}

static void
test_task_pool_poll_reentrant(void)
{
    PollReentry r = {axl_task_pool_new(), 0};

    test_check(r.pool != NULL, "task poll reentrant: pool created");
    if (r.pool == NULL) {
        test_skip_n(2, "task poll reentrant: no pool");
        return;
    }
    completions = 0;
    test_check(axl_task_pool_submit(r.pool, poll_reentry_proc, &r, NULL,
                                    poll_reentry_complete) != AXL_TASK_ID_INVALID,
               "task poll reentrant: submit accepted");
    task_wait_completions(r.pool, 1);
    /* Settle: anything a second reap would do, it has done by now. */
    axl_task_pool_poll(r.pool);
    test_check(r.runs == 1,
               "task poll reentrant: a poll from inside on_complete does not"
               " run it again");
    axl_task_pool_free(r.pool);
}

// ---------------------------------------------------------------------------
// Buffer pool tests
// ---------------------------------------------------------------------------

static void
test_buf_pool_basic(void)
{
    AxlBufPool *pool;
    void *buf;

    pool = axl_buf_pool_new(4, 64);
    test_check(pool != NULL, "bufpool: new 4x64");
    if (pool == NULL) {
        return;
    }

    test_check(axl_buf_pool_available(pool) == 4, "bufpool: available is 4");
    test_check(axl_buf_pool_buf_size(pool) == 64, "bufpool: buf_size is 64");

    buf = axl_buf_pool_get(pool);
    test_check(buf != NULL, "bufpool: get returns non-NULL");
    test_check(axl_buf_pool_available(pool) == 3, "bufpool: available is 3");

    axl_buf_pool_put(pool, buf);
    test_check(axl_buf_pool_available(pool) == 4, "bufpool: put restores count");

    axl_buf_pool_free(pool);
}

static void
test_buf_pool_exhaustion(void)
{
    AxlBufPool *pool;
    void *a;
    void *b;
    void *c;

    pool = axl_buf_pool_new(2, 32);
    if (pool == NULL) {
        return;
    }

    a = axl_buf_pool_get(pool);
    b = axl_buf_pool_get(pool);
    test_check(a != NULL, "bufpool: get 1 of 2");
    test_check(b != NULL, "bufpool: get 2 of 2");

    c = axl_buf_pool_get(pool);
    test_check(c == NULL, "bufpool: exhaustion returns NULL");
    test_check(axl_buf_pool_available(pool) == 0, "bufpool: available is 0");

    axl_buf_pool_put(pool, a);
    test_check(axl_buf_pool_available(pool) == 1, "bufpool: put restores 1");

    c = axl_buf_pool_get(pool);
    test_check(c != NULL, "bufpool: get after put succeeds");

    axl_buf_pool_free(pool);
}

static void
test_buf_pool_distinct(void)
{
    AxlBufPool *pool;
    void *a;
    void *b;
    void *c;

    pool = axl_buf_pool_new(3, 128);
    if (pool == NULL) {
        return;
    }

    a = axl_buf_pool_get(pool);
    b = axl_buf_pool_get(pool);
    c = axl_buf_pool_get(pool);

    test_check(a != b && b != c && a != c, "bufpool: 3 buffers are distinct");

    axl_buf_pool_free(pool);
}

static void
test_buf_pool_lifo(void)
{
    AxlBufPool *pool;
    void *a;
    void *b;
    void *c;

    pool = axl_buf_pool_new(2, 64);
    if (pool == NULL) {
        return;
    }

    a = axl_buf_pool_get(pool);
    b = axl_buf_pool_get(pool);
    (void)b;  /* drain pool; only 'a' matters for the LIFO check */

    axl_buf_pool_put(pool, a);
    c = axl_buf_pool_get(pool);
    test_check(c == a, "bufpool: LIFO order (put A, get returns A)");

    axl_buf_pool_free(pool);
}

static void
test_buf_pool_null_safety(void)
{
    test_check(axl_buf_pool_get(NULL) == NULL,
               "bufpool: get(NULL) returns NULL");
    test_check(axl_buf_pool_available(NULL) == 0,
               "bufpool: available(NULL) returns 0");
    test_check(axl_buf_pool_buf_size(NULL) == 0,
               "bufpool: buf_size(NULL) returns 0");

    /* These should not crash */
    axl_buf_pool_put(NULL, NULL);
    axl_buf_pool_free(NULL);
    test_pass("bufpool: NULL-safe put/free");
}

// ---------------------------------------------------------------------------
// Async tests
// ---------------------------------------------------------------------------

static volatile bool async_work_ran;
static volatile bool async_done_fired;

static void
async_test_work(AxlArena *arena, void *data)
{
    (void)arena;
    async_work_ran = true;
    if (data != NULL) {
        *(int *)data = 99;
    }
}

static void
async_test_done(AxlArena *arena, void *data)
{
    (void)arena;
    (void)data;
    async_done_fired = true;
}

static void
test_async_init_shutdown(void)
{
    AxlLoop *loop;
    AxlAsync *async;

    loop = axl_loop_new();
    if (loop == NULL) {
        return;
    }

    async = axl_async_new(loop, 4);
    test_check(async != NULL, "async: new returns non-NULL");

    axl_async_free(async);
    test_pass("async: free");

    axl_loop_free(loop);
}

/* Repeating: quits the loop once the done callback has fired, or after
   TASK_WAIT_US worth of ticks. */
#define ASYNC_TICK_MS  5u
static uint32_t async_ticks;

static bool
on_async_until_done(void *data)
{
    if (async_done_fired || ++async_ticks * ASYNC_TICK_MS * 1000u > TASK_WAIT_US) {
        axl_loop_quit((AxlLoop *)data);
        return AXL_SOURCE_REMOVE;
    }
    return AXL_SOURCE_CONTINUE;
}

/* Run @loop until the done callback fires (its idle source reaps the AP's
   completion), or TASK_WAIT_US. */
static void
async_run_until_done(AxlLoop *loop)
{
    if (async_done_fired) {
        return;
    }
    async_ticks = 0;
    if (axl_loop_add_timer(loop, ASYNC_TICK_MS, on_async_until_done, loop) != 0) {
        axl_loop_run(loop);
    }
}

static void
test_async_submit(void)
{
    AxlLoop *loop;
    AxlAsync *async;
    AxlAsyncHandle h;
    int result = 0;
    const unsigned int cpus = g_expected_cpus;

    loop = axl_loop_new();
    if (loop == NULL) {
        return;
    }

    async = axl_async_new(loop, 4);
    if (async == NULL) {
        axl_loop_free(loop);
        return;
    }

    async_work_ran = false;
    async_done_fired = false;

    h = axl_async_submit(async, async_test_work, &result, NULL, async_test_done);
    test_check(h != AXL_ASYNC_INVALID, "async: submit returns valid handle");
    /* One vCPU: work + done ran during submit. APs: done_cb runs on the
       BSP, from the loop -- never inside submit. */
    test_check(async_done_fired == (cpus == 1),
               "async: done_cb ran inside submit exactly when there are no APs");

    async_run_until_done(loop);
    test_check(async_work_ran, "async: work ran");
    test_check(async_done_fired, "async: done_cb fired");
    test_check(result == 99, "async: work modified data");
    test_check(axl_async_pending(async) == 0, "async: nothing pending once done");

    axl_async_free(async);
    axl_loop_free(loop);
}

static void
test_async_submit_with_loop(void)
{
    AxlLoop *loop;
    AxlAsync *async;

    loop = axl_loop_new();
    if (loop == NULL) {
        return;
    }

    async = axl_async_new(loop, 4);
    if (async == NULL) {
        axl_loop_free(loop);
        return;
    }

    async_work_ran = false;
    async_done_fired = false;

    axl_async_submit(async, async_test_work, NULL, NULL, async_test_done);

    /* Run the loop until the done callback fires (at once on one vCPU):
       on APs its idle source reaps the completion. */
    async_run_until_done(loop);

    test_check(async_work_ran, "async: work ran via loop");
    test_check(async_done_fired, "async: done_cb fired via loop");

    axl_async_free(async);
    axl_loop_free(loop);
}

static void
test_async_cancel(void)
{
    AxlLoop *loop;
    AxlAsync *async;

    loop = axl_loop_new();
    if (loop == NULL) {
        return;
    }

    async = axl_async_new(loop, 4);
    if (async == NULL) {
        axl_loop_free(loop);
        return;
    }

    /* Handles no submit returned: refused on any machine. */
    test_check(!axl_async_cancel(async, AXL_ASYNC_INVALID),
               "async: cancel invalid returns false");
    test_check(!axl_async_cancel(async, 999),
               "async: cancel unknown returns false");

    axl_async_free(async);
    axl_loop_free(loop);
}

static void
test_async_pending(void)
{
    AxlLoop *loop;
    AxlAsync *async;

    loop = axl_loop_new();
    if (loop == NULL) {
        return;
    }

    async = axl_async_new(loop, 4);
    if (async == NULL) {
        axl_loop_free(loop);
        return;
    }

    /* One vCPU: 0 after submit (it completed synchronously). APs: the work
       stays pending until the loop's idle source reaps it -- the loop has
       not run. */
    axl_async_submit(async, async_test_work, NULL, NULL, NULL);
    test_check(axl_async_pending(async) == (g_expected_cpus == 1 ? 0u : 1u),
               "async: pending counts unreaped work (none on one vCPU)");

    axl_async_free(async);
    axl_loop_free(loop);
}

/* A busy loop of @n iterations: the AP-side delay (an AP may not read the
   clock). */
static void
spin_iters(uint64_t n)
{
    volatile uint64_t spins = n;

    while (spins > 0) {
        spins--;
    }
}

/* How long async_slow_work spins: long enough to still be running when its
   submitter frees the queue. */
static uint64_t g_slow_spins = 1ull << 22;

static void
async_slow_work(AxlArena *arena, void *data)
{
    (void)arena;
    spin_iters(g_slow_spins);
    async_work_ran = true;
    *(volatile int *)data = 99;
}

/* axl_async_free "drains pending work": work still running on an AP when the
   queue is freed must finish, and its done_cb must run (on the BSP, inside
   free) -- the header's promise, which axl_ssh_auth_complete's teardown
   order relies on. On one vCPU it all ran inside submit. */
static void
test_async_free_drains(void)
{
    AxlLoop *loop;
    AxlAsync *async;
    int result = 0;

    loop = axl_loop_new();
    if (loop == NULL) {
        return;
    }
    async = axl_async_new(loop, 4);
    if (async == NULL) {
        axl_loop_free(loop);
        return;
    }

    async_work_ran = false;
    async_done_fired = false;
    test_check(axl_async_submit(async, async_slow_work, &result, NULL,
                                async_test_done) != AXL_ASYNC_INVALID,
               "async drain: submit accepted");
    axl_async_free(async);
    test_check(async_work_ran && result == 99,
               "async drain: free let the in-flight work finish");
    test_check(async_done_fired, "async drain: free ran the work's done_cb");

    axl_loop_free(loop);
}

/* The drain's case with the narrowest window: work submitted and freed at
   once, so the free begins while the AP may not yet have picked the item up
   (a worker takes a submitted slot within microseconds; there is no way to
   hold it off, so the window is hit by repetition). Every item must still
   run, and every done_cb with it. */
#define DRAIN_UNSTARTED_ROUNDS  32u

static void
test_async_free_drains_unstarted(void)
{
    AxlLoop *loop = axl_loop_new();
    uint32_t done = 0;
    uint32_t ran = 0;

    if (loop == NULL) {
        test_skip_n(1, "async drain unstarted: no loop");
        return;
    }
    for (uint32_t i = 0; i < DRAIN_UNSTARTED_ROUNDS; i++) {
        AxlAsync *async = axl_async_new(loop, 4);
        int result = 0;

        if (async == NULL) {
            break;
        }
        async_work_ran = false;
        async_done_fired = false;
        if (axl_async_submit(async, async_test_work, &result, NULL,
                             async_test_done) == AXL_ASYNC_INVALID) {
            axl_async_free(async);
            break;
        }
        axl_async_free(async);
        ran += (async_work_ran && result == 99) ? 1u : 0u;
        done += async_done_fired ? 1u : 0u;
    }
    test_check(ran == DRAIN_UNSTARTED_ROUNDS && done == DRAIN_UNSTARTED_ROUNDS,
               "async drain unstarted: every item freed at once still ran,"
               " its done_cb with it");
    axl_loop_free(loop);
}

/* Cancelled while the drain waits for it: the work still finishes (an AP
   cannot be stopped) and the free still waits for it, but its done_cb is
   suppressed, as cancel promises. On one vCPU it completed inside submit,
   so there is nothing left to cancel. */
static void
test_async_free_drains_cancelled(void)
{
    AxlLoop *loop = axl_loop_new();
    AxlAsync *async;
    AxlAsyncHandle h;
    int result = 0;
    const unsigned int cpus = g_expected_cpus;

    if (loop == NULL) {
        test_skip_n(3, "async drain cancelled: no loop");
        return;
    }
    async = axl_async_new(loop, 4);
    if (async == NULL) {
        test_skip_n(3, "async drain cancelled: no queue");
        axl_loop_free(loop);
        return;
    }
    async_work_ran = false;
    async_done_fired = false;
    h = axl_async_submit(async, async_slow_work, &result, NULL, async_test_done);
    test_check(axl_async_cancel(async, h) == (cpus > 1),
               "async drain cancelled: cancel takes the in-flight work"
               " (one vCPU: already complete)");
    axl_async_free(async);
    test_check(async_work_ran && result == 99,
               "async drain cancelled: free still waited for the work");
    test_check(async_done_fired == (cpus == 1),
               "async drain cancelled: its done_cb was suppressed"
               " (one vCPU: it ran before the cancel)");
    axl_loop_free(loop);
}

/* A drain that waits long says so, ONCE: work an AP is still running past
   the drain's threshold gets one warning naming how many items are pending
   -- and the wait goes on, so the done_cb still runs. The threshold is
   lowered to 500 ms through the task module's test seam (production: 10 s),
   and the work is RELEASED by the warning itself: the test's log handler
   opens the gate the work spins on. No calibration, ~0.5 s; without a
   warning the work runs out its backstop (5-15 s) and the check fails. */
static char         drain_warn_msg[200];
static unsigned int drain_warn_lines;

static void
drain_warn_handler(
    int                level,
    const char        *domain,
    const char        *message,
    const AxlRealtime *stamp,
    void              *data
    ) AXL_CB_NOEXCEPT
{
    (void)stamp; (void)data;
    if (level != AXL_LOG_WARNING || axl_strcmp(domain, "async") != 0) {
        return;
    }
    if (drain_warn_lines++ == 0) {
        test_log_quiet_copy(drain_warn_msg, sizeof(drain_warn_msg), message);
    }
    gate_open = 1;   /* release the work */
}

static void
drain_warn_work(AxlArena *arena, void *data)
{
    uint32_t seen = 0;

    gated_proc(arena, &seen);   /* released by the warning */
    async_work_ran = true;
    *(volatile int *)data = 99;
}

static void
test_async_free_warns_once(void)
{
    AxlLoop *loop;
    AxlAsync *async;
    int result = 0;

    if (g_expected_cpus == 1) {
        test_skip_n(3, "async drain warning: no AP, so free never waits");
        return;
    }
    loop = axl_loop_new();
    async = (loop != NULL) ? axl_async_new(loop, 4) : NULL;
    if (async == NULL) {
        test_skip_n(3, "async drain warning: no queue");
        axl_loop_free(loop);
        return;
    }

    gate_open = 0;
    drain_warn_lines = 0;
    drain_warn_msg[0] = '\0';
    async_work_ran = false;
    async_done_fired = false;
    uint64_t prev = axl_async_set_drain_warn_us(500000u);
    test_check(prev == 10000000u
               && axl_async_submit(async, drain_warn_work, &result, NULL,
                                   async_test_done) != AXL_ASYNC_INVALID,
               "async drain warning: submit accepted (production threshold 10 s)");
    int added = axl_log_add_domain_handler(NULL, AXL_LOG_WARNING,
                                           drain_warn_handler, NULL);
    axl_async_free(async);
    if (added == AXL_OK) {
        axl_log_remove_handler(drain_warn_handler);
    }
    axl_async_set_drain_warn_us(prev);
    gate_open = 0;
    if (drain_warn_lines != 1) {
        axl_printf("      %u warning(s); first: %s\n", drain_warn_lines, drain_warn_msg);
    }
    test_check(added == AXL_OK && drain_warn_lines == 1
               && axl_strcmp(drain_warn_msg,
                             "axl_async_free: 1 work item(s) still running on"
                             " an AP after 500 ms; waiting for them (a done"
                             " callback is never dropped)") == 0,
               "async drain warning: ONE warning, naming what is pending");
    test_check(async_work_ran && result == 99 && async_done_fired,
               "async drain warning: the wait went on; the done_cb ran");
    axl_loop_free(loop);
}

/* axl_async_free called from one of the queue's OWN done callbacks. The
   callback runs inside a dispatch that still holds the queue -- submit's (on
   one vCPU it runs the work and its done_cb inline), the loop's idle poll
   (on APs), or the free's own drain -- so the free is deferred to the end of
   that dispatch: the done_cb runs ONCE and nothing touches the queue after
   it is gone. AxlMem's quarantine sees a write to the freed queue (its 0xDF
   fill is re-checked on eviction) -- a clean failure where the old code
   double-ran the done_cb on APs and then faulted in the task pool's poll. */
typedef struct {
    AxlAsync *async;
    uint32_t  runs;
    bool      free_on_first;   /* free the queue from the first run */
} ReentrantFree;

static void
reentrant_free_done(AxlArena *arena, void *data)
{
    ReentrantFree *r = (ReentrantFree *)data;

    (void)arena;
    async_done_fired = true;
    if (++r->runs == 1 && r->free_on_first) {
        axl_async_free(r->async);
    }
}

static void
reentrant_free_work(AxlArena *arena, void *data)
{
    (void)arena;
    (void)data;
    spin_iters(g_slow_spins);
    async_work_ran = true;
}

/* A nested wait from a done_cb: it dispatches its loop again, so the
   queue's idle source polls the pool from inside the done_cb. The done_cb
   must not run twice, nor the pending count be taken down twice. */
typedef struct {
    AxlLoop  *loop;
    AxlAsync *async;
    uint32_t  runs;
} NestedLoopDone;

static void
nested_loop_done(AxlArena *arena, void *data)
{
    NestedLoopDone *n = (NestedLoopDone *)data;

    (void)arena;
    async_done_fired = true;
    if (++n->runs == 1) {
        for (int i = 0; i < 4; i++) {
            axl_loop_dispatch(n->loop, false);   /* idle sources run here */
        }
    }
}

static void
test_async_done_cb_nested_loop(void)
{
    NestedLoopDone n = {axl_loop_new(), NULL, 0};

    if (n.loop == NULL) {
        test_skip_n(3, "async nested loop: no loop");
        return;
    }
    n.async = axl_async_new(n.loop, 4);
    if (n.async == NULL) {
        test_skip_n(3, "async nested loop: no queue");
        axl_loop_free(n.loop);
        return;
    }
    async_work_ran = false;
    async_done_fired = false;
    test_check(axl_async_submit(n.async, reentrant_free_work, &n, NULL,
                                nested_loop_done) != AXL_ASYNC_INVALID,
               "async nested loop: submit accepted");
    async_run_until_done(n.loop);
    for (int i = 0; i < 4; i++) {
        axl_loop_dispatch(n.loop, false);   /* settle */
    }
    test_check(n.runs == 1 && async_work_ran,
               "async nested loop: a loop dispatched from the done_cb does not"
               " run it again");
    test_check(axl_async_pending(n.async) == 0,
               "async nested loop: nothing pending, the count taken down once");
    axl_async_free(n.async);
    axl_loop_free(n.loop);
}

/* A done_cb that chains the next item -- resubmits -- while an EXTERNAL
   axl_async_free drains the queue (APs only: on one vCPU the done_cb ran
   inside submit, before the free). The resubmit must be refused: accepted,
   it re-armed the queue's idle source with the queue as its data, the free
   never removed it, and the next dispatch of the loop ran it on the freed
   queue. The loop is dispatched only once the refusal is seen -- an accepted
   resubmit would make that dispatch fault the guest instead of failing. */
typedef struct {
    AxlAsync       *async;
    bool            resubmit;   /* the next run resubmits */
    bool            attempted;
    AxlAsyncHandle  again;
    uint32_t        runs;
} ChainDone;

static void
chain_done(AxlArena *arena, void *data)
{
    ChainDone *c = (ChainDone *)data;

    (void)arena;
    c->runs++;
    if (c->resubmit) {
        c->resubmit = false;
        c->attempted = true;
        c->again = axl_async_submit(c->async, async_test_work, NULL, NULL, NULL);
    }
}

static void
test_async_resubmit_during_free(void)
{
    AxlLoop *loop = axl_loop_new();
    ChainDone c = {NULL, false, false, AXL_ASYNC_INVALID, 0};
    const unsigned int cpus = g_expected_cpus;

    if (loop == NULL) {
        test_skip_n(3, "async resubmit in free: no loop");
        return;
    }
    c.async = axl_async_new(loop, 4);
    if (c.async == NULL) {
        test_skip_n(3, "async resubmit in free: no queue");
        axl_loop_free(loop);
        return;
    }
    axl_mem_set_quarantine(16);
    size_t before = axl_mem_corruption_count();
    test_check(axl_async_submit(c.async, reentrant_free_work, &c, NULL,
                                chain_done) != AXL_ASYNC_INVALID,
               "async resubmit in free: submit accepted");
    c.resubmit = true;            /* from here the done_cb chains */
    axl_async_free(c.async);      /* external: nothing on the stack */
    bool refused = c.attempted && c.again == AXL_ASYNC_INVALID;
    test_check(cpus == 1 ? (!c.attempted && c.runs == 1) : (refused && c.runs == 1),
               "async resubmit in free: a done_cb's submit during the free is"
               " refused (one vCPU: it ran before the free)");
    if (cpus == 1 || refused) {
        for (int i = 0; i < 4; i++) {
            axl_loop_dispatch(loop, false);   /* any source left behind runs */
        }
    }
    axl_mem_set_quarantine(0);
    test_check(axl_mem_corruption_count() == before,
               "async resubmit in free: nothing touched the queue after the free");
    axl_loop_free(loop);
}

/* Free, then submit, from one done_cb: the free is deferred, and a submit on
   a queue being freed is refused -- on one vCPU (inside submit) and on APs
   (inside the idle poll) alike. */
typedef struct {
    AxlAsync       *async;
    AxlAsyncHandle  after;
    uint32_t        runs;
} FreeThenSubmit;

static void
free_then_submit_done(AxlArena *arena, void *data)
{
    FreeThenSubmit *f = (FreeThenSubmit *)data;

    (void)arena;
    async_done_fired = true;
    if (++f->runs == 1) {
        axl_async_free(f->async);
        f->after = axl_async_submit(f->async, async_test_work, NULL, NULL, NULL);
    }
}

static void
test_async_submit_after_deferred_free(void)
{
    AxlLoop *loop = axl_loop_new();
    FreeThenSubmit f = {NULL, 1u, 0};

    if (loop == NULL) {
        test_skip_n(2, "async submit after deferred free: no loop");
        return;
    }
    f.async = axl_async_new(loop, 4);
    if (f.async == NULL) {
        test_skip_n(2, "async submit after deferred free: no queue");
        axl_loop_free(loop);
        return;
    }
    axl_mem_set_quarantine(16);
    size_t before = axl_mem_corruption_count();
    async_done_fired = false;
    test_check(axl_async_submit(f.async, reentrant_free_work, &f, NULL,
                                free_then_submit_done) != AXL_ASYNC_INVALID,
               "async submit after deferred free: submit accepted");
    /* No use of f.async from here: the done_cb freed it. */
    async_run_until_done(loop);
    axl_mem_set_quarantine(0);
    test_check(f.runs == 1 && f.after == AXL_ASYNC_INVALID
               && axl_mem_corruption_count() == before,
               "async submit after deferred free: refused, and the queue freed"
               " cleanly once the done_cb returned");
    axl_loop_free(loop);
}

/* The done_cb frees the queue: from submit (one vCPU) or the idle poll. */
static void
test_async_free_from_done_cb(void)
{
    AxlLoop *loop = axl_loop_new();
    ReentrantFree r = {NULL, 0, true};

    if (loop == NULL) {
        test_skip_n(3, "async reentrant free: no loop");
        return;
    }
    r.async = axl_async_new(loop, 4);
    if (r.async == NULL) {
        test_skip_n(3, "async reentrant free: no queue");
        axl_loop_free(loop);
        return;
    }
    axl_mem_set_quarantine(16);
    size_t before = axl_mem_corruption_count();
    async_work_ran = false;
    async_done_fired = false;
    test_check(axl_async_submit(r.async, reentrant_free_work, &r, NULL,
                                reentrant_free_done) != AXL_ASYNC_INVALID,
               "async reentrant free: submit accepted");
    /* No free after this: the done_cb owns it. */
    async_run_until_done(loop);
    axl_mem_set_quarantine(0);   /* drain: eviction checks every freed block */
    test_check(r.runs == 1 && async_work_ran,
               "async reentrant free: the work ran and its done_cb ran ONCE");
    test_check(axl_mem_corruption_count() == before,
               "async reentrant free: nothing wrote to the queue after the free");
    axl_loop_free(loop);
}

/* The done_cb frees the queue again while the queue's own free is draining
   it (APs only: on one vCPU the done_cb ran inside submit, before the free,
   and does not free). The nested call is a no-op; the outer free finishes. */
static void
test_async_free_from_done_cb_in_drain(void)
{
    AxlLoop *loop = axl_loop_new();
    ReentrantFree r = {NULL, 0, false};

    if (loop == NULL) {
        test_skip_n(3, "async free in drain: no loop");
        return;
    }
    r.async = axl_async_new(loop, 4);
    if (r.async == NULL) {
        test_skip_n(3, "async free in drain: no queue");
        axl_loop_free(loop);
        return;
    }
    axl_mem_set_quarantine(16);
    size_t before = axl_mem_corruption_count();
    async_work_ran = false;
    test_check(axl_async_submit(r.async, reentrant_free_work, &r, NULL,
                                reentrant_free_done) != AXL_ASYNC_INVALID,
               "async free in drain: submit accepted");
    r.free_on_first = true;   /* from here, the done_cb frees too */
    axl_async_free(r.async);
    axl_mem_set_quarantine(0);
    test_check(r.runs == 1 && async_work_ran,
               "async free in drain: the work ran and its done_cb ran ONCE");
    test_check(axl_mem_corruption_count() == before,
               "async free in drain: nothing wrote to the queue after the free");
    axl_loop_free(loop);
}

static void
test_async_null_safety(void)
{
    AxlLoop *loop;
    AxlAsync *async;

    loop = axl_loop_new();
    if (loop == NULL) {
        return;
    }

    async = axl_async_new(loop, 4);
    if (async == NULL) {
        axl_loop_free(loop);
        return;
    }

    test_check(axl_async_submit(NULL, async_test_work, NULL, NULL, NULL)
               == AXL_ASYNC_INVALID,
               "async: submit NULL async returns invalid");
    test_check(axl_async_submit(async, NULL, NULL, NULL, NULL)
               == AXL_ASYNC_INVALID,
               "async: submit NULL work_fn returns invalid");

    axl_async_free(async);
    axl_loop_free(loop);
}

// ---------------------------------------------------------------------------
// Entry point
// ---------------------------------------------------------------------------

int
test_task_main(
    int    argc,
    char **argv
    )
{
    g_expected_cpus = test_expected_cpus(argc, argv);
    test_print_header("AxlTask");

    test_arena_basic();
    test_arena_reset();
    test_arena_exhaustion();
    test_task_pool_workers();
    test_task_pool_concurrent();
    test_task_pool_all_busy();
    test_task_pool_poll_reentrant();
    test_buf_pool_basic();
    test_buf_pool_exhaustion();
    test_buf_pool_distinct();
    test_buf_pool_lifo();
    test_buf_pool_null_safety();
    test_async_init_shutdown();
    test_async_submit();
    test_async_submit_with_loop();
    test_async_cancel();
    test_async_pending();
    test_async_free_drains();
    test_async_free_drains_unstarted();
    test_async_free_drains_cancelled();
    test_async_done_cb_nested_loop();
    test_async_free_warns_once();
    test_async_free_from_done_cb();
    test_async_free_from_done_cb_in_drain();
    test_async_submit_after_deferred_free();
    test_async_resubmit_during_free();
    test_async_null_safety();

    return test_print_results();
}

AXL_APP(test_task_main)
