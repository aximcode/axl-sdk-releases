/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */
/* abs-pointer-probe.c -- for test-sendmouse-qemu.sh: does a pointer event
 * that run-qemu.sh's --sendmouse injects (QMP input-send-event) reach a UEFI
 * application? It attaches the absolute pointer the way an application does
 * (axl_input_attach_touch: the ConsoleInHandle aggregator) and says so with
 * `ABS-ATTACHED` (or `ABS-NONE` when the machine has none), then the
 * relative pointers (axl_input_attach_mouse) with `REL-ATTACHED` (or
 * `REL-NONE`), then `PTR-READY` -- run-qemu.sh's --sendkey-after gate, so
 * the events are sent only once it listens. It prints every absolute move as
 * `ABS-MOVE <x> <y>` in thousandths of the pointer's range, every relative
 * move as `REL-MOVE <x> <y>` (the position axl_input accumulates from 0 at
 * the attach, in device counts), and every wheel event as `WHEEL <dy>` (its
 * RelativeMovementZ), and exits 0 once PTR_SETTLE_MS pass with no event
 * (counted from the LAST: a sequence may run longer than the settle). No
 * pointer at all is `PTR-NONE`, exit 1; no event within PTR_WAIT_MS is
 * `PTR-TIMEOUT`, exit 1. Under the test the settle and the exit code do not
 * matter: run-qemu.sh ends the guest once its screenshot is taken (~2.5 s
 * after the last event), so every event must print by then; they matter in a
 * hand run. */
#include <axl.h>

#define PTR_WAIT_MS    30000
#define PTR_SETTLE_MS  3000
#define PTR_CHECK_MS   100

typedef struct {
    AxlLoop   *loop;
    bool       seen;
    uint64_t   last_ms;     ///< when the latest event arrived
} Probe;

static bool
quit_settled(
    void  *data
    )
{
    Probe *p = (Probe *)data;
    if (axl_time_get_ms() - p->last_ms < PTR_SETTLE_MS) {
        return AXL_SOURCE_CONTINUE;
    }
    axl_loop_quit(p->loop);
    return AXL_SOURCE_REMOVE;
}

static bool
quit_timeout(
    void  *data
    )
{
    Probe *p = (Probe *)data;
    if (!p->seen) {
        axl_printf("PTR-TIMEOUT\n");
        axl_loop_quit(p->loop);
    }
    return AXL_SOURCE_REMOVE;
}

static void
seen(
    Probe  *p
    )
{
    p->last_ms = axl_time_get_ms();
    if (!p->seen) {
        p->seen = true;
        axl_loop_add_timer(p->loop, PTR_CHECK_MS, quit_settled, p);
    }
}

static bool
on_touch(
    const AxlInputEvent  *ev,
    void                 *data
    )
{
    Probe *p = (Probe *)data;
    if (ev->type != AXL_INPUT_TOUCH_MOVE && ev->type != AXL_INPUT_TOUCH_DOWN) {
        return AXL_SOURCE_CONTINUE;
    }
    axl_printf("ABS-MOVE %u %u\n",
               (unsigned)((uint64_t)(uint32_t)ev->x * 1000u / AXL_INPUT_ABS_RANGE),
               (unsigned)((uint64_t)(uint32_t)ev->y * 1000u / AXL_INPUT_ABS_RANGE));
    seen(p);
    return AXL_SOURCE_CONTINUE;
}

static bool
on_mouse(
    const AxlInputEvent  *ev,
    void                 *data
    )
{
    Probe *p = (Probe *)data;
    if (ev->type == AXL_INPUT_MOUSE_MOVE) {
        axl_printf("REL-MOVE %d %d\n", (int)ev->x, (int)ev->y);
    } else if (ev->type == AXL_INPUT_MOUSE_WHEEL) {
        axl_printf("WHEEL %d\n", (int)ev->wheel_dy);
    } else {
        return AXL_SOURCE_CONTINUE;
    }
    seen(p);
    return AXL_SOURCE_CONTINUE;
}

int
main(
    int    argc,
    char  *argv[]
    )
{
    (void)argc;
    (void)argv;
    Probe p = { axl_loop_new(), false, 0 };
    if (p.loop == NULL) {
        axl_printf("PTR-NONE (no loop)\n");
        return 1;
    }
    bool touch = axl_input_attach_touch(p.loop, on_touch, &p) != 0;
    axl_printf(touch ? "ABS-ATTACHED\n" : "ABS-NONE\n");
    bool mouse = axl_input_attach_mouse(p.loop, on_mouse, &p) != 0;
    axl_printf(mouse ? "REL-ATTACHED\n" : "REL-NONE\n");
    if (!touch && !mouse) {
        axl_printf("PTR-NONE\n");
        axl_loop_free(p.loop);
        return 1;
    }
    axl_printf("PTR-READY\n");
    axl_loop_add_timeout(p.loop, PTR_WAIT_MS, quit_timeout, &p);
    axl_loop_run(p.loop);
    if (touch) {
        axl_input_detach_touch(p.loop);
    }
    if (mouse) {
        axl_input_detach_mouse(p.loop);
    }
    axl_loop_free(p.loop);
    return p.seen ? 0 : 1;
}
