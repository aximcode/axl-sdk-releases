/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-console-input.h
    Internal shared INPUT engine for the console producers. The output side has
    axl-console-emit (SIMPLE_TEXT_OUTPUT -> AxlConsoleOps); this is its input twin:
    the injected-key ring, the EFI_SIMPLE_TEXT_INPUT_EX key-notify registry, the
    Ctrl+letter fold for the Simple read path, and the xterm/VT inject_text decoder
    -- the queue-owner semantics BOTH producers share.

    A producer embeds one AxlConsoleInput, points its ConInEx `ReadKeyStroke(Ex)` /
    `Reset` / `Register`/`UnregisterKeyNotify` at the helpers here, and creates the
    two WaitForKey events itself (handing them to the engine so ring pushes signal
    them). The swap-form tap layers passthrough to the real firmware console on top
    when it is NOT the sole owner (input_capture off); the take-over device is always
    the sole owner and uses the engine directly. NOT a public header.
**/

#ifndef AXL_CONSOLE_INPUT_H
#define AXL_CONSOLE_INPUT_H

#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>
#include <uefi/axl-uefi.h>

#define AXL_CONSOLE_KEY_RING_SIZE   64
#define AXL_CONSOLE_ESC_BUF_SIZE    16   /* longest escape body inject_text decodes */

/* One registered EFI_SIMPLE_TEXT_INPUT_EX key notify. Each is its own allocation
   and its address is the opaque NotifyHandle handed back, so a handle stays valid
   however the registry grows. There is no fixed capacity: every UEFI Shell
   registers 8 notifies through ConSplitter, so a nested Shell alone needs 16+, and
   a refused registration leaves ConSplitter holding our ConIn for good (its
   ConInEx add fails, so its ConIn binding can never be stopped).

   An INTRUSIVE list, not an AxlArray or AxlList: both allocate on insert (a
   grown buffer, a list node). The registry keeps allocation and free out of its
   raised (TPL_NOTIFY) sections and out of the firing walk, so it never depends
   on the allocator being safe to call at TPL_NOTIFY or from inside a dispatch,
   and never holds the raise across allocator work. The record is allocated
   before the raise and only linked in under it. */
typedef struct AxlConsoleKeyNotify {
    struct AxlConsoleKeyNotify *next;   /* registry order, or the reap list */
    EFI_KEY_DATA                key;    /* the registration pattern */
    EFI_KEY_NOTIFY_FUNCTION     fn;
    bool                        live;   /* false once unregistered */
} AxlConsoleKeyNotify;

typedef struct {
    /* Key injection ring. Carries the full EFI_KEY_DATA, not just EFI_INPUT_KEY:
       ReadKeyStrokeEx must report KeyState, and the notify match rule keys off it
       (a Ctrl-qualified registration never matches a key with no modifiers).
       ReadKeyStroke, which has no KeyState, reads the .Key half through the fold. */
    EFI_KEY_DATA  ring[AXL_CONSOLE_KEY_RING_SIZE];
    UINTN         head;
    UINTN         tail;

    /* WaitForKey / WaitForKeyEx events the PRODUCER created and owns; ring pushes
       signal them so a blocked reader wakes. NULL until set. */
    EFI_EVENT     wait_key;
    EFI_EVENT     wait_key_ex;

    /* Key notifies WE own (populated when the producer is the queue owner), in
       registration order. Linked and unlinked only at TPL_NOTIFY, the TPL the
       firing pass holds, and never allocated or freed there. A notify
       unregistered while a pass walks (from inside a callback) is only marked
       dead; the outermost pass unlinks dead records onto `notify_reap` when it
       ends. Reaped records are freed later, outside the raise and outside any
       dispatch (only by a call made at TPL_CALLBACK or below, which a notify
       callback never is): the next register or unregister call, or
       axl_console_input_fini(). */
    AxlConsoleKeyNotify *notify_head;
    AxlConsoleKeyNotify *notify_tail;
    AxlConsoleKeyNotify *notify_reap;     /* unlinked, awaiting the free */
    uint32_t             notify_firing;   /* nesting depth of firing passes */
    uint32_t             notify_gen;      /* bumped by every unregister */
    bool                 notify_dead;     /* a dead entry awaits the sweep */

} AxlConsoleInput;

/** @brief Zero the ring / notify registry / escape state. A zero-filled
 *     AxlConsoleInput (axl_calloc) is already in this state. */
void
axl_console_input_init(AxlConsoleInput *e);

/** @brief Free every key-notify registration still recorded, and the registry.
 *     The producer calls this before it frees the instance that embeds @p e:
 *     a registrant is not obliged to unregister first (ConSplitter, disconnected
 *     from the device, does not). Leaves @p e as axl_console_input_init() does
 *     for the registry; NULL-safe. Must not run inside a firing pass. */
void
axl_console_input_fini(AxlConsoleInput *e);

/** @brief Hand the engine the producer-owned WaitForKey / WaitForKeyEx events so
 *     ring pushes signal them. Either may be NULL. */
void
axl_console_input_set_wait_events(AxlConsoleInput *e, EFI_EVENT wait_key,
                                  EFI_EVENT wait_key_ex);

/* --- Ring (TPL-safe against injection-vs-read preemption) --------------------- */

/** @brief Push a raw key and fire matching notifies (the injection path). The
 *     notifies fire even when the ring is full and the key is dropped (false),
 *     as a keyboard driver fires them on the press. */
bool
axl_console_input_push_notify(AxlConsoleInput *e, EFI_KEY_DATA key);

/** @brief Fire the notifies matching a key read from an evicted physical
 *     keyboard, WITHOUT queuing it: the producer calls this when the key
 *     ARRIVES (as the keyboard's driver fires them on insert) and queues the
 *     key separately with axl_console_input_push() once the ring has room.
 *     Matched as that keyboard's own driver would have: a key with no
 *     EFI_SHIFT_STATE_VALID comes from a source that reports no modifiers (a
 *     serial terminal), whose driver (EDK2 TerminalDxe) matches a registration
 *     by ScanCode + UnicodeChar alone -- which is how a serial 0x03 reaches the
 *     Shell's Ctrl-C notify, registered with a Ctrl state. A key that carries
 *     a shift state keeps the exact rule. */
void
axl_console_input_notify_physical(AxlConsoleInput *e, const EFI_KEY_DATA *key);

/** @brief Push a raw key WITHOUT firing notifies (the producer's physical-poll
 *     path, which fired them when the key arrived). false = ring full. */
bool
axl_console_input_push(AxlConsoleInput *e, EFI_KEY_DATA key);

/** @brief Pop the oldest key; re-signals the wait events if more remain. */
bool
axl_console_input_pop(AxlConsoleInput *e, EFI_KEY_DATA *out);

/** @brief Discard every queued key. */
void
axl_console_input_drain(AxlConsoleInput *e);

/** @brief Whether any key is queued (for a WaitForKey poll's early-return). */
bool
axl_console_input_pending(const AxlConsoleInput *e);

/** @brief How many keys are queued and unread (0..AXL_CONSOLE_KEY_RING_SIZE - 1);
 *     head and tail read as one pair at TPL_HIGH_LEVEL. */
size_t
axl_console_input_queued(const AxlConsoleInput *e);

/** @brief How many more keys the ring takes now (AXL_CONSOLE_KEY_RING_SIZE - 1
 *     minus axl_console_input_queued()). */
size_t
axl_console_input_room(const AxlConsoleInput *e);

/* --- ConInEx read helpers ----------------------------------------------------- */

/** @brief Simple-protocol read: pop + Ctrl+letter fold. false = ring empty. */
bool
axl_console_input_read_key(AxlConsoleInput *e, EFI_INPUT_KEY *out);

/** @brief Ex-protocol read: pop the full EFI_KEY_DATA (KeyState included). */
bool
axl_console_input_read_key_ex(AxlConsoleInput *e, EFI_KEY_DATA *out);

/* --- Notify registry (queue-owner semantics) ---------------------------------- */

/** @brief Record a key-notify registration; *handle = its record's address.
 *  @return EFI_SUCCESS; EFI_INVALID_PARAMETER on a NULL argument;
 *     EFI_OUT_OF_RESOURCES only when allocation fails (no fixed capacity). The
 *     same (key pattern, function) pair registered again returns the EXISTING
 *     handle and adds nothing, as EDK2's input drivers do. A registration made
 *     from inside a notify callback first fires on the NEXT key, not the one
 *     being dispatched. The record is allocated at the CALLER's TPL, before the
 *     registry's raise, and a duplicate's unused record is freed after it, at
 *     the caller's TPL too -- so a caller at TPL_NOTIFY (a notify callback)
 *     allocates, and may free, there, as EDK2's drivers do in RegisterKeyNotify.
 *     The raise only links the record in.
 *
 *     A deduplicated pair shares ONE handle with no reference count: the first
 *     UnregisterKeyNotify of it removes the registration for every registrant
 *     that received it (EDK2's drivers behave the same). */
EFI_STATUS
axl_console_input_register_notify(AxlConsoleInput *e, EFI_KEY_DATA *kd,
                                  EFI_KEY_NOTIFY_FUNCTION fn, void **handle);

/** @brief Release a registration previously handed back by register_notify.
 *     Safe from inside a notify callback, for any registration (itself
 *     included): one released during a firing pass does not fire later in it.
 *     Frees nothing under the registry's raise: the record is freed after it,
 *     and only when the caller is at TPL_CALLBACK or below (else later -- the
 *     next such call, or axl_console_input_fini()).
 *  @return EFI_SUCCESS; EFI_INVALID_PARAMETER for a handle that is not a live
 *     registration of @p e (never dereferenced: it is matched by address). A
 *     stale handle whose memory a later registration reused matches that new
 *     record and unregisters it -- the same contract EDK2's drivers have for a
 *     handle used after its own unregister. */
EFI_STATUS
axl_console_input_unregister_notify(AxlConsoleInput *e, void *handle);

/** @brief Copy out the @p i th LIVE registration (0-based, registration order):
 *     its key pattern and function. Copies rather than a pointer, read under
 *     the registry's TPL, so a caller that calls out between entries never holds
 *     a record that a preempting unregister could free.
 *  @return true and both outputs set; false when there is no @p i th live
 *     registration (or an output pointer is NULL). */
bool
axl_console_input_notify_copy(AxlConsoleInput *e, size_t i, EFI_KEY_DATA *key,
                              EFI_KEY_NOTIFY_FUNCTION *fn);

/** @brief A counter every successful unregister advances. An index-based reader
 *     (notify_copy in a loop) that sees it change has had an index shift under
 *     it -- it may have skipped an entry -- and starts over. */
uint32_t
axl_console_input_notify_gen(const AxlConsoleInput *e);

/** @brief Whether a key-notify dispatch is running on @p e (the caller is inside
 *     a notify callback, or preempted one). A producer must not free the
 *     instance embedding @p e then: the dispatch is still walking it. */
bool
axl_console_input_dispatching(const AxlConsoleInput *e);

/* --- Injection ---------------------------------------------------------------- */

/** @brief Inject one keystroke with modifier / toggle state.
 *  @return AXL_OK; AXL_BUSY when the ring is full (the key is dropped, but its
 *     notifies have fired); AXL_ERR on a NULL @p e. */
int
axl_console_input_inject_key_ex(AxlConsoleInput *e, uint16_t scan, uint16_t unicode,
                                uint32_t shift_state, uint8_t toggle_state);

/** @brief Inject a run of terminal input bytes (xterm/VT), decoding CSI/SS3 to
 *     UEFI scan codes and each key to the KeyState a USB keyboard reports
 *     (axl_console_tap_inject_text() documents the shape), in whole units
 *     while the ring has room for all of a
 *     unit's keys; *consumed is the offset reached (a unit boundary). Each call
 *     is self-contained: a sequence open at the end is a bare Esc + literals.
 *     The contract is axl_console_device_inject_text_partial()'s.
 *  @return AXL_OK (all consumed); AXL_BUSY (ring filled first); AXL_ERR on NULL
 *     arguments (*consumed 0 when @p consumed is not NULL). */
int
axl_console_input_inject_text_partial(AxlConsoleInput *e, const char *bytes, size_t len,
                                      size_t *consumed);

/** @brief inject_text_partial() without the count: stops at the first unit that
 *     does not fit. @return AXL_OK; AXL_BUSY; AXL_ERR on NULL arguments. */
int
axl_console_input_inject_text(AxlConsoleInput *e, const char *bytes, size_t len);

/* --- Conditioning (exposed for tests + the tap's Simple-read seam) ------------ */

/** @brief The Simple-protocol Ctrl+<letter> -> C0 fold (Ctrl+A=1 .. Ctrl+Z=26),
 *     gated on EFI_SHIFT_STATE_VALID. A physical key already folded by the
 *     firmware's ConSplitter is unaffected (its UnicodeChar is already the C0). */
EFI_INPUT_KEY
axl_console_input_fold_ctrl_letter(EFI_KEY_DATA kd);

#endif /* AXL_CONSOLE_INPUT_H */
