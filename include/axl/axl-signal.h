/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-signal.h
 *
 * POSIX-flavored interrupt handler API. The axl_signal_* namespace
 * was freed up pre-1.0 (see the axl_pubsub_* rename) specifically
 * to host this surface.
 *
 * At runtime:
 *   - CRT0 (via _axl_init) installs a notify path on the shell
 *     ExecutionBreak event. When the user presses Ctrl-C, the
 *     runtime sets a global "interrupted" flag and, if the app
 *     has installed a handler via axl_signal_install, invokes it.
 *   - The handler runs in a limited context (raised TPL). It is
 *     expected to set an app flag, log, and return — not to
 *     allocate, block, or call Boot Services that mutate state.
 *     Cleanup happens at the next yield point or inside the app's
 *     own axl_atexit callback chain.
 *   - If no handler is installed, the default behavior is to
 *     terminate the app cleanly at the next axl_yield observation
 *     (runs _axl_cleanup, then gBS->Exit via axl_backend_boot_exit).
 *     _axl_cleanup prints a one-line "Interrupted (Ctrl-C)" notice to
 *     stderr on this default path (suppressed when a handler is
 *     installed — that app owns its own interrupt messaging).
 *   - An interrupted application hands the Ctrl-C back to the Shell
 *     as it ends: it signals the Shell's ExecutionBreak again, after
 *     the teardown, on both exit paths (main's return, axl_exit).
 *     Observing the break consumed it, and the Shell's script runner
 *     checks that event after each line, so without this a script
 *     running the program would go on as if no Ctrl-C had come. With
 *     it, the script stops, as for any Shell command; the interactive
 *     Shell clears the event before each command it reads. Which
 *     programs hand it back is bash's rule ("wait and cooperative
 *     exit"): with no handler, always -- the break is what ended it;
 *     with a handler, only when it calls axl_signal_reraise(), whatever
 *     its exit code -- a program that handled the interrupt is taken to
 *     have dealt with it. A driver image never does. Not covered: a
 *     --minimal-runtime image, and a Ctrl-C that only axl_readline saw
 *     (it ends the read without marking the program interrupted). A
 *     program that runs Shell lines (axl_shell_execute_status) takes a
 *     line's Ctrl-C for the line, as POSIX system(3), and goes on.
 *
 * @code
 * static volatile bool g_should_quit;
 *
 * static void on_interrupt(void) {
 *     g_should_quit = true;
 * }
 *
 * int main(int argc, char **argv) {
 *     axl_signal_install(on_interrupt);
 *     while (!g_should_quit && more_work()) {
 *         do_work();
 *         axl_yield();
 *     }
 *     return g_should_quit ? 1 : 0;
 * }
 * @endcode
 *
 * See docs/AXL-Lifecycle.md §2.2 and §4.4 for the design.
 */

#ifndef AXL_SIGNAL_H
#define AXL_SIGNAL_H

#include <stdbool.h>

#include <axl/axl-macros.h>
#include <axl/axl-efi-status.h>

#ifdef __cplusplus
extern "C" {
#endif

/**
 * AxlSignalHandler:
 *
 * Interrupt-time callback. Runs at raised TPL when the shell
 * ExecutionBreak event fires. Do not allocate, do not block, do not
 * call Boot Services that mutate state. Set a flag, log, return.
 */
typedef void (*AxlSignalHandler)(void) AXL_CB_NOEXCEPT;

/**
 * @brief Install a handler fired on Ctrl-C. Overrides the default
 *     exit-on-interrupt behavior.
 *
 * Passing NULL is equivalent to axl_signal_default(): no user handler,
 * the runtime will exit cleanly at the next yield point.
 */
void
axl_signal_install(
    AxlSignalHandler on_interrupt
);

/**
 * @brief Restore the default handler (auto-exit on next yield).
 *
 * Equivalent to axl_signal_install(NULL) — named for readability.
 */
void
axl_signal_default(void);

/**
 * @brief Poll the interrupted flag.
 *
 * True between the break event firing and _axl_cleanup clearing it
 * (which only happens as part of axl_exit). App code reads this to
 * decide whether to keep working or unwind.
 */
AXL_WARN_UNUSED bool
axl_interrupted(void);

/**
 * @brief End as a program the Ctrl-C ended: stop the script that ran it.
 *
 * The analogue of a POSIX handler re-raising SIGINT on itself
 * (`kill(getpid(), SIGINT)`) so the shell knows the interrupt ended it.
 * A program with a handler that cleans up and then ends because of the
 * Ctrl-C calls this before it exits; as it ends, the runtime signals the
 * Shell's break again, and the script that ran the program stops there,
 * as for any Shell command. Without this call a program with a handler
 * lets the script go on, whatever its exit code -- bash's rule: a child
 * that handled the interrupt and exited is taken to have dealt with it.
 * A program with no handler needs no call (the Ctrl-C is what ends it).
 *
 * It takes effect when the program ends, not at the call, and cannot be
 * undone. It applies whether or not the runtime observed a Ctrl-C -- so a
 * program that saw one only through axl_readline (which does not mark it
 * interrupted) can still hand it on. No effect in a driver image, or in a
 * --minimal-runtime image (which has no runtime teardown).
 */
void
axl_signal_reraise(void);

/**
 * @brief Terminate the app with guaranteed cleanup. Does not return.
 *
 * Runs atexit callbacks (LIFO), sweeps the tier-1 resource registry,
 * then calls gBS->Exit via the backend. This is the ONE blessed exit
 * path — returning from main takes the same route via CRT0. App
 * code that calls gBS->Exit directly, or aborts through some other
 * path, bypasses cleanup and leaks firmware resources; don't.
 *
 * Convention: rc == 0 -> EFI_SUCCESS, any other value -> EFI_ABORTED.
 * To exit with a different, exact status, see axl_set_exit_status /
 * axl_exit_status below.
 *
 * **From a callback while a child image runs** (an AxlLoop or event
 * callback that fires during axl_image_run, axl_driver_start, a Shell
 * command or a driver connect this image started), the exit is
 * DEFERRED: the firmware will not let this image exit while the child is
 * its current image. The callback does not return to its caller -- that
 * one dispatch is abandoned, and nothing of its own work after the
 * axl_exit runs -- but the loop's OTHER sources keep dispatching on later
 * ticks until the child returns, and a second request is unwound the same
 * way without changing the first: the FIRST request's rc and status are
 * the ones the exit uses. The exit happens when the call that started the
 * child returns, after that call's own cleanup, from its caller's context.
 * A child that never returns (a sub-Shell) postpones it indefinitely. Only
 * a callback that began after the child started, at the TPL it was called
 * at, can be unwound. A callback already running when the child started --
 * one that connected a controller whose binding Start then calls axl_exit
 * -- is not unwound, because that would abandon the firmware's frames for
 * the connect: the exit proceeds from inside it, which succeeds when this
 * image is the firmware's current one (an application, or a driver still in
 * its entry).
 *
 * **Not covered: children and events AXL cannot see.** Under
 * AXL_ALLOW_UEFI, a child started with gBS->StartImage directly, and a
 * callback of an event created directly through the firmware, are invisible
 * to this. An axl_exit from a callback while such a child runs -- or from
 * such a callback while any child runs -- tears this image down, finds that
 * gBS->Exit fails (the child is the firmware's current image), and spins at
 * the callback's TPL: the child is starved and the machine hangs. AXL has
 * no way to tell beforehand (the firmware offers no "is this image current"
 * query short of Exit itself). Start images with axl_image_run /
 * axl_image_start / axl_driver_start and create events through AXL
 * (AxlLoop, axl-event.h), or do not call axl_exit from such a callback.
 */
AXL_NORETURN void
axl_exit(int rc);

/**
 * @brief Set the EXACT status this image exits with, overriding the
 *     `rc == 0 -> EFI_SUCCESS / nonzero -> EFI_ABORTED` convention.
 *
 * Once set, @p status is passed VERBATIM to the firmware (`gBS->Exit`) by
 * BOTH of this image's exit paths — a normal `return` from `main` (via CRT0)
 * and `axl_exit()` — including non-error-class codes (top bit clear, e.g.
 * `0x34`). Cleanup is unaffected: atexit + the tier-1 resource sweep still
 * run. The last call wins; pass `AXL_EFI_SUCCESS` to force a success exit even
 * after a nonzero `main` return. Build error-class values with the
 * `<axl/axl-efi-status.h>` helpers (`AXL_EFI_ENC_(n)`, `AXL_EFI_ABORTED`, …).
 *
 * @note Sets a process-global in the CALLING image's libaxl instance, honored
 *     only by THAT image's exit. Under a thin-launcher + resident-driver split
 *     (each image links its own libaxl), call this in the image whose
 *     `main`/CRT0 returns to the firmware — the launcher — or plumb the value
 *     back across your protocol and set it there. A call from the resident
 *     driver sets the DRIVER's status, which the launcher's CRT0 never reads.
 */
void
axl_set_exit_status(
    AxlEfiStatus status   ///< exact EFI_STATUS to exit with (verbatim)
);

/**
 * @brief Exit this image NOW with @p status verbatim, running cleanup.
 *
 * Equivalent to axl_set_exit_status(@p status) immediately followed by the
 * blessed exit path (atexit LIFO + tier-1 sweep, then `gBS->Exit`). Does not
 * return. The same split-image note as axl_set_exit_status applies.
 */
AXL_NORETURN void
axl_exit_status(
    AxlEfiStatus status   ///< exact EFI_STATUS to exit with (verbatim)
);

#ifdef __cplusplus
}
#endif

#endif /* AXL_SIGNAL_H */
