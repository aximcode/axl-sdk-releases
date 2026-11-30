/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/*
 * svc-reset-rebind.c -- a resident service frees its HTTP server with
 * AXL_TEARDOWN_RESET while its own loop runs and live keep-alive connections
 * are open, then rebinds the port in the same callback
 * (test-service-reset-rebind-qemu.sh).
 *
 * This is the guarantee an abortive connection close owes its callers: the
 * close finalizes before it returns. AxlHttpServer frees its LISTENER first
 * and its connections second; a connection close that deferred onto the
 * loop -- which stays running in driver mode -- would leave the connection's
 * EFI_TCP4 child holding the listen port after the listener's sweep had
 * already run, and the rebind would fail. 6c2f5995 did exactly that and was
 * reverted (38585974); this fixture is the gate that catches it.
 *
 * GET /arm asks for the free + rebind, which runs RRB_ARM_TICKS heartbeat
 * ticks later (a loop callback, at TPL_CALLBACK in driver mode) -- late
 * enough that /arm's own reply has reached the host before the free resets
 * what is left of that connection. A REPEATING 100 ms
 * heartbeat records the largest gap between its ticks for the whole life of
 * the service; teardown prints it. The gap is kept in memory rather than
 * printed per tick: a resident service's line written while the Shell is
 * printing can land in the middle of the Shell's own.
 *
 * Compiled twice, like every AXL_SERVICE: the driver image and its launcher
 * (`svc_reset_rebind.efi start --detach` / `stop`).
 */

#include <axl.h>

#define RRB_PORT     8080
#define RRB_TICK_MS    100u
#define RRB_ARM_TICKS  5u

static AxlLoop       *g_loop;
static AxlHttpServer *g_server;
static AxlSourceId    g_beat;
static unsigned       g_arm_in;    ///< ticks until the free; 0 = not armed
static uint64_t       g_last_ms;
static uint64_t       g_max_gap_ms;
static unsigned       g_ticks;

static int
rrb_on_plain(AxlHttpRequest *req, AxlHttpResponse *resp, void *data)
{
    (void)req;
    (void)data;
    axl_http_response_set_text(resp, "plain");
    return 0;
}

static int
rrb_on_arm(AxlHttpRequest *req, AxlHttpResponse *resp, void *data)
{
    (void)req;
    (void)data;
    g_arm_in = RRB_ARM_TICKS;
    axl_http_response_set_text(resp, "armed");
    return 0;
}

/* A server on RRB_PORT, started on @p loop; NULL (said) if it cannot be. */
static AxlHttpServer *
rrb_server_start(AxlLoop *loop)
{
    AxlHttpServer *s = axl_http_server_new(RRB_PORT);
    if (s == NULL) {
        return NULL;
    }
    axl_http_server_add_route(s, "GET", "/plain", rrb_on_plain, NULL);
    axl_http_server_add_route(s, "GET", "/arm", rrb_on_arm, NULL);
    if (axl_http_server_start(s, loop) != 0) {
        axl_http_server_free(s, AXL_TEARDOWN_RESET);
        return NULL;
    }
    return s;
}

static bool
rrb_on_beat(void *data)
{
    (void)data;
    uint64_t now = axl_time_get_ms();
    if (g_ticks > 0 && now - g_last_ms > g_max_gap_ms) {
        g_max_gap_ms = now - g_last_ms;
    }
    g_last_ms = now;
    g_ticks++;

    if (g_arm_in == 0) {
        return AXL_SOURCE_CONTINUE;
    }
    g_arm_in--;
    if (g_arm_in == 0) {
        /* The loop is running: we are inside its dispatch. The connections
           still open are the host's keep-alive clients. */
        axl_http_server_free(g_server, AXL_TEARDOWN_RESET);
        g_server = rrb_server_start(g_loop);
        uint64_t took = axl_time_get_ms() - now;
        axl_printf("RRB: rebind rc=%d in %llu ms\n", g_server != NULL ? 0 : -1,
                   (unsigned long long)took);
    }
    return AXL_SOURCE_CONTINUE;
}

static int
rrb_setup(AxlLoop *loop, void *user)
{
    (void)user;
    if (axl_net_auto_init(SIZE_MAX, 10) != AXL_OK) {
        axl_printf("RRB: net FAIL\n");
        return AXL_ERR;
    }
    g_loop   = loop;
    g_server = rrb_server_start(loop);
    if (g_server == NULL) {
        axl_printf("RRB: start FAIL\n");
        return AXL_ERR;
    }
    g_beat = axl_loop_add_timer(loop, RRB_TICK_MS, rrb_on_beat, NULL);
    if (g_beat == 0) {
        axl_http_server_free(g_server, AXL_TEARDOWN_RESET);
        g_server = NULL;
        return AXL_ERR;
    }
    axl_printf("RRB: SETUP on :%d\n", RRB_PORT);
    return AXL_OK;
}

static int
rrb_teardown(void *user)
{
    (void)user;
    if (g_beat != 0) {
        axl_loop_remove_source(g_loop, g_beat);
        g_beat = 0;
    }
    if (g_server != NULL) {
        axl_http_server_free(g_server, AXL_TEARDOWN_RESET);
        g_server = NULL;
    }
    axl_printf("RRB: max tick gap %llu ms over %u ticks\n",
               (unsigned long long)g_max_gap_ms, g_ticks);
    axl_printf("RRB: TEARDOWN\n");
    return AXL_OK;
}

static const AxlService svc_reset_rebind = {
    .name           = "svc-reset-rebind",
    .setup          = rrb_setup,
    .teardown       = rrb_teardown,
    .driver_tick_ms = 10,
};

AXL_SERVICE(svc_reset_rebind);
