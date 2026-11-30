/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-signal.c
    POSIX-flavored interrupt handler API. See docs/AXL-Lifecycle.md §2.2.

    Detection is piggybacked on the existing loop-level break
    checking: axl_loop_next_event and axl_yield both observe the
    shell break flag / event, and on the first such observation call
    _axl_signal_on_break, which sets g_axl_interrupted and invokes
    the installed handler (if any). The handler returns normally;
    axl_yield then checks the "no handler installed" case and invokes
    axl_exit, which takes the one blessed cleanup-then-gBS->Exit path.
**/

#include <stdbool.h>
#include <stddef.h>

#include "../backend/axl-backend.h"
#include "axl-atexit-internal.h"
#include "axl-runtime-internal.h"
#include "axl-signal-internal.h"
#include <axl/axl-signal.h>
#include <axl/axl-log.h>

/* _axl_cleanup lives in axl-runtime.c; expose the prototype here so
 * axl_exit can call it without a public header pulling in the whole
 * CRT0 surface. */
void _axl_cleanup(void);

AXL_LOG_DOMAIN("signal");

// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------

volatile bool           g_axl_interrupted;
static AxlSignalHandler g_handler;
static bool             g_reraise;   /* axl_signal_reraise(): hand the break back */

// ---------------------------------------------------------------------------
// Public API
// ---------------------------------------------------------------------------

void
axl_signal_install(AxlSignalHandler on_interrupt)
{
    g_handler = on_interrupt;
}

void
axl_signal_default(void)
{
    g_handler = NULL;
}

bool
axl_interrupted(void)
{
    return g_axl_interrupted;
}

void
axl_signal_reraise(void)
{
    g_reraise = true;
}

AXL_NORETURN void
axl_exit(int rc)
{
    /* A child image this one started is running and this is one of its
       callbacks: gBS->Exit would fail. Unwind the callback and exit when the
       child returns (axl_backend_exit_defer). Does not return when it
       defers. */
    if (axl_backend_exit_defer(rc, axl_exit)) {
        __builtin_unreachable();
    }
    _axl_cleanup_note_exit(rc);
    _axl_cleanup();
    _axl_cleanup_finish_exit();
    _axl_signal_return_break();
    axl_backend_boot_exit(rc);
}

void
axl_set_exit_status(AxlEfiStatus status)
{
    axl_backend_set_exit_status((uint64_t)status);
}

AXL_NORETURN void
axl_exit_status(AxlEfiStatus status)
{
    axl_set_exit_status(status);
    /* rc is ignored once a status is armed — boot_exit resolves to the
     * verbatim status. */
    axl_exit(0);
}

// ---------------------------------------------------------------------------
// Internal hooks called by axl-loop.c / axl-runtime.c
// ---------------------------------------------------------------------------

void
_axl_signal_on_break(void)
{
    /* Idempotent. First caller wins; subsequent Ctrl-C observations
     * don't re-invoke the handler until axl_signal_install resets
     * state explicitly (not offered today — matches POSIX one-shot
     * pattern). */
    if (g_axl_interrupted) {
        return;
    }
    g_axl_interrupted = true;
    if (g_handler != NULL) {
        g_handler();
    }
}

bool
_axl_signal_has_handler(void)
{
    return g_handler != NULL;
}

void
_axl_signal_return_break(void)
{
    /* Observing a Ctrl-C read the Shell's ExecutionBreak event, and reading
     * consumes it -- so the script runner, which checks that event after
     * each line, would never see the break, and a script running this
     * program (a loop of AXL tools, say) would go on as if no Ctrl-C had
     * come. Signal it again so the script stops, as for any Shell command;
     * the interactive Shell clears it before each command it reads.
     *
     * Which programs hand it back is bash's rule (its "wait and cooperative
     * exit"): an interrupted one with no handler always does -- the break is
     * what ended it; one with a handler only when it said the interrupt ended
     * it (axl_signal_reraise, the analogue of re-raising SIGINT on itself),
     * whatever its exit code. A handler that dealt with the interrupt -- a
     * tool whose exit 1 means "cancelled", a script branching on it -- lets
     * the script go on.
     *
     * Not from a driver image: resident code does not own the Shell's break.
     * A program that uses Ctrl+C for something else (its loop does not
     * intercept the break) is not marked interrupted by the loop. */
    if (_axl_atexit_is_driver_image()) {
        return;
    }
    if (g_reraise || (g_axl_interrupted && g_handler == NULL)) {
        axl_backend_shell_break_raise();
    }
}
