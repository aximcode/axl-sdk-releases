/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file svc-logring.c
    A service that logs from its loop, for test-service-log-qemu.sh: a
    running service's lines stay off the console and in a log of its own,
    which `status` shows.

    One AXL_SERVICE launcher with its driver embedded. --mode picks what the
    driver does:
      tick      setup logs "setup ok"; ticks 1..20 each log "tick N", then
                "ticks done", and the loop stays quiet
      held      setup logs "setup holding" and returns AXL_SERVICE_SETUP_HELD
      tdfail    tick, and the first teardown fails ("teardown failing"). Setup
                also attaches a loop of its OWN in driver mode -- a firmware
                timer the framework does not know of, as an armed completion
                notify would be -- which, once a teardown has failed, logs
                "late notify 1".."late notify 5": a half-stopped service's
                callbacks must not reach the console either
      ownring   tick, and setup attaches a ring of its OWN beside the
                framework's; teardown frees it
      handtags  tick, and setup also publishes three `<name>/log` tags by
                hand, as images from other SDK versions could:
                  svc-logring-small  a size smaller than any real layout
                  svc-logring-null   the right size, a NULL gen pointer
                  svc-logring-big    a 12800-byte log (cap 12800, more than
                                     a reader keeps): 100 lines of exactly
                                     128 bytes, "big NNN ...", so a reader's
                                     newest 8192 bytes start exactly on line
                                     36 -- a whole line it must keep
                  svc-logring-v2     the same log in the version 2 layout,
                                     quiet at line 90 (epoch 1); the call
                                     protocol's bump() makes it a "reload":
                                     epoch 2, quiet at line 95
                  svc-logring-v1     the same log in the version 1 layout
                                     (no quiet mark, no epoch)
      call      tick, and setup also publishes a small protocol whose say()
                logs "foreground call": `svc_logring.efi call` calls it from
                the launcher, at TPL_APPLICATION, as the Shell calls into a
                filesystem driver -- a foreground command's own output, which
                must still print
      flood     the first tick logs "flood 1".."flood 300", each padded to
                about 150 bytes: far more than the log keeps, so the oldest
                must be dropped, whole lines at a time

    Built twice: SVC_LOGRING_CONSOLE makes "svc-logring-console", whose
    descriptor sets log_to_console (the behaviour before the field existed).

    Launcher-only verbs:
      `svc_logring.efi wait` waits (10 s at most) until the running service's
          log holds "ticks done", so `status` reads a finished run however
          slowly the guest ticked: `svc-logring: ticks done` or
          `svc-logring: ticks NOT done`.
      `svc_logring.efi supervise MODE` starts the service in MODE and runs
          axl_service_supervise() in the foreground -- which follows the
          service's log onto the console -- until the log holds "ticks
          done", then quits the loop: `svc-logring: supervise rc=N`.
      `svc_logring.efi follow-hand` runs the foreground follower over the
          v2 tag (then bump()s it and follows again) and the v1 tag, between
          the markers `follow: v2`, `follow: bumped`, `follow: v1`,
          `follow: end`.
      `svc_logring.efi hand` reads the three hand-built tags:
          `svc-logring: small lines=N`, `svc-logring: null lines=N` and
          `svc-logring: big lines=N first=F last=L` (line numbers).
**/

#include <axl.h>
#include <axl/axl-config.h>
#include <axl/axl-embed.h>
#include <axl/axl-log.h>
#include <axl/axl-loop.h>
#include <axl/axl-mem.h>
#include <axl/axl-service.h>
#include <axl/axl-str.h>
#include <axl/axl-wait.h>

#include "../../src/service/axl-service-internal.h"   /* the tag; the follower */

#include <stddef.h>

#ifdef SVC_LOGRING_CONSOLE
#define LOGRING_NAME  "svc-logring-console"
#define LOGRING_SVC   svc_logring_console
#else
#define LOGRING_NAME  "svc-logring"
#define LOGRING_SVC   svc_logring
#endif

#define LOGRING_TICKS     20
#define LOGRING_FLOOD     300
#define LOGRING_BIG_LINES 100
#define LOGRING_BIG_WIDTH 128   /* bytes per line, its newline included */

AXL_LOG_DOMAIN(LOGRING_NAME);

typedef struct {
    const char *mode;   ///< see the file header
} LogringOpts;

static LogringOpts g_opts;

static const AxlConfigDesc logring_descs[] = {
    { "mode", AXL_CFG_STRING, "tick", "tick|held|tdfail|ownring|handtags|call|flood",
      offsetof(LogringOpts, mode), sizeof(const char *) },
    { 0 }
};

/* `call` mode's protocol: the launcher calls into the running driver. */
typedef struct {
    void (*say)(void);    ///< `call` mode: log "foreground call"
    void (*bump)(void);   ///< `handtags` mode: "reload" svc-logring-v2
} LogringCallIface;

static const AxlGuid LOGRING_CALL_GUID =
    AXL_GUID(0x5e1a10c8, 0x3c2d, 0x4b7e, 0x9a, 0x51, 0x6d, 0x0f, 0x2c, 0x8e, 0x41, 0x77);

/* The services the hand-built tags are published for. Only names matter. */
static const AxlService svc_logring_small = { .name = "svc-logring-small" };
static const AxlService svc_logring_null  = { .name = "svc-logring-null" };
static const AxlService svc_logring_big   = { .name = "svc-logring-big" };
static const AxlService svc_logring_v2    = { .name = "svc-logring-v2" };
static const AxlService svc_logring_v1    = { .name = "svc-logring-v1" };

#ifdef AXL_SERVICE_BUILD_DRIVER

static uint32_t    g_ticks;
static bool        g_failed_once;
static AxlLoop    *g_late_loop;    /* tdfail: the loop the framework does not own */
static uint32_t    g_late;
static uint32_t    g_since_fail;   /* its ticks since the teardown failed */
static AxlLogRing *g_own_ring;

/* Hand-built log tags. */
typedef struct {
    const AxlService *svc;
    void             *iface;
    AxlGuid           guid;
    AxlHandle         handle;
} HandTag;

static struct {
    uint32_t size;          /* smaller than any real layout */
} g_small_tag;
static AxlServiceLogTag g_null_tag;
static AxlServiceLogTag g_big_tag;
static char             g_big_text[LOGRING_BIG_LINES * LOGRING_BIG_WIDTH];
static size_t           g_big_len;
static uint64_t         g_big_gen;
static AxlServiceLogTag g_v2_tag;
static uint64_t         g_v2_qgen;
static AxlServiceLogTag g_v1_tag;
static HandTag          g_hand[5];
static AxlHandle        g_call_handle;

static void
call_say(void)
{
    axl_info("foreground call");
}

/* A "reload" of svc-logring-v2: another load, quiet at line 95. */
static void
call_bump(void)
{
    g_v2_tag.epoch = 2;
    g_v2_qgen      = 95;
}

static LogringCallIface g_call_iface = { .say = call_say, .bump = call_bump };

static bool
mode_is(const char *m)
{
    return g_opts.mode != NULL && axl_strcmp(g_opts.mode, m) == 0;
}

static bool
logring_tick(void *data)
{
    (void)data;
    if (mode_is("flood")) {
        if (g_ticks++ == 0) {
            for (unsigned i = 1; i <= LOGRING_FLOOD; i++) {
                axl_info("flood %u %s", i,
                         "........................................................................"
                         "........................................................................");
            }
            axl_info("ticks done");
        }
        return AXL_SOURCE_CONTINUE;
    }
    if (g_ticks < LOGRING_TICKS) {
        g_ticks++;
        axl_info("tick %u", (unsigned)g_ticks);
        if (g_ticks == LOGRING_TICKS) {
            axl_info("ticks done");
        }
    }
    return AXL_SOURCE_CONTINUE;
}

/* tdfail's own loop: after the failed teardown, five late lines. */
static bool
late_tick(void *data)
{
    (void)data;
    /* Not at once: the failed stop prints its report with the console on,
       and a line landing in it is the window the framework leaves by design
       (teardown is foreground). 200 ms later the stop is long over, and the
       half-stopped service must be quiet. */
    if (g_failed_once && ++g_since_fail > 10 && g_late < 5) {
        g_late++;
        axl_info("late notify %u", (unsigned)g_late);
    }
    return AXL_SOURCE_CONTINUE;
}

/* The big log: 100 lines of exactly LOGRING_BIG_WIDTH bytes. */
static void
big_text_fill(void)
{
    for (size_t i = 0; i < LOGRING_BIG_LINES; i++) {
        char  *line = g_big_text + i * LOGRING_BIG_WIDTH;
        size_t n    = (size_t)axl_snprintf(line, LOGRING_BIG_WIDTH, "big %03u ", (unsigned)i);
        axl_memset(line + n, '.', LOGRING_BIG_WIDTH - 1 - n);
        line[LOGRING_BIG_WIDTH - 1] = '\n';
    }
    g_big_len = sizeof(g_big_text);
    g_big_gen = LOGRING_BIG_LINES;
}

static int
hand_tags_publish(void)
{
    big_text_fill();
    g_small_tag.size = 2;
    g_null_tag = (AxlServiceLogTag){ .size = (uint32_t)sizeof(g_null_tag),
                                     .cap = (uint32_t)sizeof(g_big_text),
                                     .text = g_big_text, .len = &g_big_len,
                                     .gen = NULL };
    g_big_tag  = (AxlServiceLogTag){ .size = (uint32_t)sizeof(g_big_tag),
                                     .cap = (uint32_t)sizeof(g_big_text),
                                     .text = g_big_text, .len = &g_big_len,
                                     .gen = &g_big_gen };
    g_v2_qgen = 90;
    g_v2_tag  = g_big_tag;
    g_v2_tag.quiet_gen = &g_v2_qgen;
    g_v2_tag.epoch     = 1;
    g_v1_tag  = g_big_tag;
    g_v1_tag.size      = (uint32_t)offsetof(AxlServiceLogTag, quiet_gen);
    g_hand[0] = (HandTag){ .svc = &svc_logring_small, .iface = &g_small_tag };
    g_hand[1] = (HandTag){ .svc = &svc_logring_null,  .iface = &g_null_tag };
    g_hand[2] = (HandTag){ .svc = &svc_logring_big,   .iface = &g_big_tag };
    g_hand[3] = (HandTag){ .svc = &svc_logring_v2,    .iface = &g_v2_tag };
    g_hand[4] = (HandTag){ .svc = &svc_logring_v1,    .iface = &g_v1_tag };
    for (size_t i = 0; i < AXL_ARRAY_SIZE(g_hand); i++) {
        AxlHandle h  = NULL;
        int       rc = _axl_service_tag_guid(g_hand[i].svc, AXL_SERVICE_TAG_LOG,
                                             &g_hand[i].guid);
        if (rc == AXL_OK) {
            rc = axl_protocol_install(&g_hand[i].guid, g_hand[i].iface, &h);
        }
        if (rc != AXL_OK) {
            axl_info("hand tag %s rc=%d", g_hand[i].svc->name, rc);
            return AXL_ERR;
        }
        g_hand[i].handle = h;
    }
    return AXL_OK;
}

static void
hand_tags_withdraw(void)
{
    for (size_t i = 0; i < AXL_ARRAY_SIZE(g_hand); i++) {
        if (g_hand[i].handle != NULL) {
            axl_protocol_uninstall(g_hand[i].handle, &g_hand[i].guid, g_hand[i].iface);
            g_hand[i].handle = NULL;
        }
    }
}

static int
logring_setup(AxlLoop *loop, void *user)
{
    (void)user;
    if (axl_loop_add_timer(loop, 20, logring_tick, NULL) == 0) {
        return AXL_ERR;
    }
    if (mode_is("ownring")) {
        g_own_ring = axl_log_ring_new(8, 64);
        if (g_own_ring == NULL || axl_log_ring_attach(g_own_ring) != AXL_OK) {
            axl_log_ring_free(g_own_ring);
            g_own_ring = NULL;
            return AXL_ERR;
        }
    }
    if (mode_is("tdfail")) {
        g_late_loop = axl_loop_new();
        if (g_late_loop == NULL
            || axl_loop_add_timer(g_late_loop, 20, late_tick, NULL) == 0
            || axl_loop_attach_driver(g_late_loop, 20) != AXL_OK) {
            axl_loop_free(g_late_loop);
            g_late_loop = NULL;
            return AXL_ERR;
        }
    }
    if (mode_is("call") || mode_is("handtags")) {
        AxlHandle h = NULL;
        if (axl_protocol_install(&LOGRING_CALL_GUID, &g_call_iface, &h) != AXL_OK) {
            return AXL_ERR;
        }
        g_call_handle = h;
    }
    if (mode_is("handtags") && hand_tags_publish() != AXL_OK) {
        hand_tags_withdraw();
        return AXL_ERR;
    }
    if (mode_is("held")) {
        axl_info("setup holding");
        return AXL_SERVICE_SETUP_HELD;
    }
    axl_info("setup ok");
    return AXL_OK;
}

static int
logring_teardown(void *user)
{
    (void)user;
    if (mode_is("tdfail") && !g_failed_once) {
        g_failed_once = true;
        axl_info("teardown failing");
        return AXL_ERR;
    }
    hand_tags_withdraw();
    if (g_call_handle != NULL) {
        axl_protocol_uninstall(g_call_handle, &LOGRING_CALL_GUID, &g_call_iface);
        g_call_handle = NULL;
    }
    if (g_own_ring != NULL) {
        /* It kept receiving beside the framework's log: its own count. */
        axl_info("own ring kept %u", (unsigned)axl_log_ring_count(g_own_ring));
    }
    axl_log_ring_free(g_own_ring);
    g_own_ring = NULL;
    if (g_late_loop != NULL) {
        if (axl_loop_detach_driver(g_late_loop) != AXL_OK) {
            return AXL_ERR;
        }
        axl_loop_free(g_late_loop);
        g_late_loop = NULL;
    }
    axl_info("teardown ok");
    return AXL_OK;
}

#endif /* AXL_SERVICE_BUILD_DRIVER */

static const AxlService LOGRING_SVC = {
    .name           = LOGRING_NAME,
#ifdef AXL_SERVICE_BUILD_DRIVER
    .setup          = logring_setup,
    .teardown       = logring_teardown,
#endif
    .opts_descs     = logring_descs,
    .user           = &g_opts,
    .driver_tick_ms = 20,
#ifdef SVC_LOGRING_CONSOLE
    .log_to_console = true,
#endif
};

#ifdef AXL_SERVICE_BUILD_DRIVER

AXL_SERVICE_DRIVER(LOGRING_SVC);

#else

/* AXL_EMBED_DATA pastes its argument, so each variant names its blob. */
#ifdef SVC_LOGRING_CONSOLE
AXL_EMBED_DECLARE(svc_logring_console);
#define LOGRING_BLOB_DATA  AXL_EMBED_DATA(svc_logring_console)
#define LOGRING_BLOB_SIZE  AXL_EMBED_SIZE(svc_logring_console)
#define LOGRING_DXE        "svc_logring_console-dxe.efi"
#else
AXL_EMBED_DECLARE(svc_logring);
#define LOGRING_BLOB_DATA  AXL_EMBED_DATA(svc_logring)
#define LOGRING_BLOB_SIZE  AXL_EMBED_SIZE(svc_logring)
#define LOGRING_DXE        "svc_logring-dxe.efi"
#endif

/* Lines in a log text, and the numbers of its first and last "big NNN". */
static size_t
big_lines(const char *text, size_t len, int *first, int *last)
{
    size_t lines = 0;
    *first = -1;
    *last  = -1;
    for (size_t i = 0; i < len; ) {
        int         n   = -1;
        uint32_t    v   = 0;
        const char *end = NULL;
        if (len - i > 4 && axl_strncmp(text + i, "big ", 4) == 0
            && axl_str_to_u32(text + i + 4, 10, &v, &end) == AXL_OK) {
            n = (int)v;
        }
        if (lines == 0) {
            *first = n;
        }
        *last = n;
        lines++;
        while (i < len && text[i] != '\n') {
            i++;
        }
        i++;
    }
    return lines;
}

/* The hand-built tags, as a launcher of this SDK reads them. */
static int
read_hand_tags(void)
{
    size_t len = 0;
    char  *t   = axl_service_log_text(&svc_logring_small, &len, NULL);
    axl_printf("svc-logring: small lines=%u\n", t != NULL ? 1u : 0u);
    axl_free(t);
    t = axl_service_log_text(&svc_logring_null, &len, NULL);
    axl_printf("svc-logring: null lines=%u\n", t != NULL ? 1u : 0u);
    axl_free(t);
    t = axl_service_log_text(&svc_logring_big, &len, NULL);
    int    first = -1;
    int    last  = -1;
    size_t n     = t != NULL ? big_lines(t, len, &first, &last) : 0;
    axl_printf("svc-logring: big lines=%u first=%d last=%d\n", (unsigned)n, first, last);
    axl_free(t);
    return 0;
}

/* The foreground follower over the hand-built v2 and v1 tags. */
static int
follow_hand(void)
{
    AxlServiceFollow  f;
    LogringCallIface *ci = NULL;

    axl_printf("svc-logring: follow: v2\n");
    _axl_service_log_follow_begin(&f, &svc_logring_v2);
    _axl_service_log_follow(&f);          /* from its quiet mark: 90..99 */
    if (axl_protocol_find_guid(&LOGRING_CALL_GUID, (void **)&ci) != AXL_OK || ci == NULL) {
        axl_printf("svc-logring: follow: no call protocol\n");
        return 1;
    }
    ci->bump();
    axl_printf("svc-logring: follow: bumped\n");
    _axl_service_log_follow(&f);          /* another load: from 95 */
    axl_printf("svc-logring: follow: v1\n");
    _axl_service_log_follow_begin(&f, &svc_logring_v1);
    _axl_service_log_follow(&f);          /* no mark: from now, nothing */
    axl_printf("svc-logring: follow: end\n");
    return 0;
}

/* Wait until the running service has logged "ticks done". */
static int
wait_ticks_done(void)
{
    for (int i = 0; i < 200; i++) {
        size_t len  = 0;
        char  *text = axl_service_log_text(&LOGRING_SVC, &len, NULL);
        bool   done = text != NULL && axl_strstr(text, ": ticks done\n") != NULL;
        axl_free(text);
        if (done) {
            axl_printf("svc-logring: ticks done\n");
            return 0;
        }
        if (axl_wait_ms(NULL, 50) != AXL_OK) {
            break;   /* Ctrl-C */
        }
    }
    axl_printf("svc-logring: ticks NOT done\n");
    return 1;
}

/* supervise's quit: 300 ms after the service logged "ticks done" -- three
   follow periods, so a LIVE follow has printed it by then -- say so, and
   quit. A follow that only flushed at the end would print the lines after
   "quitting"; the test reads the order. */
static bool
quit_when_done(void *data)
{
    static int after;
    (void)data;
    size_t len  = 0;
    char  *text = axl_service_log_text(&LOGRING_SVC, &len, NULL);
    bool   done = text != NULL && axl_strstr(text, ": ticks done\n") != NULL;
    axl_free(text);
    if (done && ++after > 6) {
        axl_printf("svc-logring: quitting\n");
        axl_loop_quit(axl_loop_default());
        return AXL_SOURCE_REMOVE;
    }
    return AXL_SOURCE_CONTINUE;
}

static int
supervise_mode(const char *mode, const AxlServiceDeploy *deploy)
{
    g_opts.mode = mode;
    if (axl_service_start_embedded(deploy) != AXL_OK) {
        axl_printf("svc-logring: supervise start failed\n");
        return 1;
    }
    /* A launcher's own work between the start and the supervise (9p serve
       prints its banner there): the service is already running and
       logging. Its lines from here must still be followed. */
    if (axl_wait_ms(NULL, 200) != AXL_OK) {
        return 1;
    }
    if (axl_loop_add_timer(axl_loop_default(), 50, quit_when_done, NULL) == 0) {
        axl_printf("svc-logring: supervise timer failed\n");
        return 1;
    }
    int rc = axl_service_supervise(deploy);
    axl_printf("svc-logring: supervise rc=%d\n", rc);
    return rc;
}

int
main(int argc, char **argv)
{
    if (argc == 2 && axl_strcmp(argv[1], "hand") == 0) {
        return read_hand_tags();
    }
    if (argc == 2 && axl_strcmp(argv[1], "follow-hand") == 0) {
        return follow_hand();
    }
    if (argc == 2 && axl_strcmp(argv[1], "wait") == 0) {
        return wait_ticks_done();
    }
    if (argc == 2 && axl_strcmp(argv[1], "call") == 0) {
        LogringCallIface *ci = NULL;
        if (axl_protocol_find_guid(&LOGRING_CALL_GUID, (void **)&ci) != AXL_OK || ci == NULL) {
            axl_printf("svc-logring: call: not running\n");
            return 1;
        }
        ci->say();
        return 0;
    }
    AxlServiceDeploy deploy = {
        .service         = &LOGRING_SVC,
        .driver_blob     = LOGRING_BLOB_DATA,
        .driver_blob_len = LOGRING_BLOB_SIZE,
        .driver_name     = LOGRING_DXE,
    };
    if (argc == 3 && axl_strcmp(argv[1], "supervise") == 0) {
        return supervise_mode(argv[2], &deploy);
    }
    return axl_service_main(&deploy, argc, argv);
}

#endif
