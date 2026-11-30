/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-mem-internal.h
    AxlMem internals shared with the runtime and the CRT0 stubs.
**/

#ifndef AXL_MEM_INTERNAL_H
#define AXL_MEM_INTERNAL_H

#include <stdbool.h>

/**
 * Print the process-teardown leak report (debug builds).
 *
 * Same report as axl_mem_dump_leaks(), minus the "(live allocations)"
 * infix — see dump_leaks() in src/mem/axl-mem.c for why the two
 * spellings differ and what depends on it. Call ONLY from a teardown
 * path that runs after atexit callbacks and the tier-1 registry sweep:
 * anything printed here is a real leak, and the QEMU test harness
 * fails the run on it.
 */
void _axl_mem_dump_leaks_at_exit(void);

/**
 * Print a refusal report still pending at teardown (calls refused above
 * TPL_NOTIFY that no later call printed), in every build. A DEBUG
 * teardown's _axl_mem_dump_leaks_at_exit() prints it too, first; calling
 * both prints it once. Prints nothing when nothing is pending, so a
 * RELEASE image's output is unchanged unless it made such a call.
 */
void _axl_mem_report_refusals_at_exit(void);

/**
 * Hand a live block over to someone AxlMem cannot see -- the firmware -- for
 * good: it leaves the live-allocation list and the counters, so it is never
 * reported as this image's leak, and its memory stays exactly where it is.
 * Never free it afterwards.
 *
 * For the one case where freeing is unsafe and keeping it is pointless: the
 * firmware may still write to the block (a completion token it never
 * signalled) and nothing of ours will ever read it again. The caller LOGS the
 * abandonment; that line, not the teardown leak report, is how it is seen.
 * NULL is a no-op.
 */
void _axl_mem_abandon(void *ptr);

#ifdef AXL_MEM_DEBUG
/**
 * Release every block the free quarantine holds, running its
 * use-after-free checks on each (debug builds only).
 *
 * For a teardown that prints no leak report: a plain driver's unload
 * (axl_driver_cleanup). The ring pins up to 64 KiB of freed pool, which
 * otherwise outlives the image -- ~2.9 pages per load/unload cycle of a
 * C++ driver, measured. The two dump functions drain it themselves.
 */
void _axl_mem_quarantine_drain(void);

/** Where a test preemption hook fires: the middle of an update to the
 *  live-allocation list, between its two halves. */
typedef enum {
    AXL_MEM_PREEMPT_LIST_INSERT,   ///< new head linked, list head not yet moved
    AXL_MEM_PREEMPT_LIST_REMOVE    ///< predecessor relinked, successor not yet
} AxlMemPreemptPoint;

/** Test-only preemption hook: called at an @ref AxlMemPreemptPoint. */
typedef void (*AxlMemPreemptHook)(AxlMemPreemptPoint point);

/**
 * Install (or clear, with NULL) the test preemption hook (debug builds
 * only).
 *
 * The seam test/unit/axl-test-mem.c uses to land an event notify in the
 * exact middle of a list update -- the spot a timer interrupt can land on
 * real hardware, but only by chance. The hook runs inside AxlMem's
 * critical section, so it may only do what is legal at TPL_HIGH_LEVEL
 * (signal an event, store to memory) and must not allocate.
 */
void _axl_mem_set_preempt_hook(AxlMemPreemptHook hook);

/**
 * Check the allocator's bookkeeping for self-consistency (debug builds
 * only): every list link agrees with its neighbour, the list holds exactly
 * the live count and byte total the counters report, and the free
 * quarantine's entries are present and add up to its byte total.
 *
 * Logs nothing (it runs with interrupts masked); the caller reports.
 *
 * @return true if consistent.
 */
bool _axl_mem_audit(void);
#endif

#endif /* AXL_MEM_INTERNAL_H */
