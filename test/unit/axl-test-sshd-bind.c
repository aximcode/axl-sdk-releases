/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

#include <axl.h>
#include "axl-test.h"
#include <axl/axl-str.h>
#include "../../tools/sshd-bind.h"
/* phase 1: removed when sshd moves onto axl-console-share.h */
#include "../../src/util/axl-console-share-internal.h"

/* The Shell has exited and the console is being given back: a busy device is
   retried, and only a device that really went is reported as released. */
static void
test_release(void)
{
    test_check(sshd_bind_release_of(AXL_BUSY) == SSHD_REL_RETRY,
               "sshd-bind release: a call in flight is retried");
    test_check(sshd_bind_release_of(AXL_OK) == SSHD_REL_RELEASED,
               "sshd-bind release: AXL_OK is released");
    test_check(sshd_bind_release_of(AXL_ERR) == SSHD_REL_STUCK
                   && sshd_bind_release_of(AXL_INVALID) == SSHD_REL_STUCK,
               "sshd-bind release: a refusal for good is stuck, never released");
    const char *g = sshd_bind_goodbye(SSHD_REL_RELEASED);
    test_check(g != NULL
                   && axl_strcmp(g, "[sshd] the UEFI Shell exited; console released") == 0,
               "sshd-bind release: the released goodbye");
    g = sshd_bind_goodbye(SSHD_REL_STUCK);
    test_check(g != NULL
                   && axl_strcmp(g, "[sshd] the UEFI Shell exited; the console could "
                                    "not be released") == 0,
               "sshd-bind release: the stuck goodbye says the console is still taken");
    test_check(sshd_bind_goodbye(SSHD_REL_RETRY) == NULL,
               "sshd-bind release: nothing is said while a release is retried");
    test_check(axl_strcmp(SSHD_STOPPED_TEXT, "[sshd] stopped") == 0,
               "sshd-bind release: the stop goodbye");
}

/* A setup that fails after the take-over was installed: the image may be
   unloaded (setup returns an error) only when the console is given back. A
   busy or stuck device still calls into this image, so it must stay resident
   with `sshd stop` able to retry -- the same hold the Shell-exit path keeps. */
static void
test_setup_failed(void)
{
    static const int rcs[] = { AXL_OK, AXL_BUSY, AXL_ERR, -3, -99 };

    test_check(sshd_bind_setup_failed(SSHD_REL_RELEASED) == SSHD_SETUP_FAIL,
               "sshd-bind setup-fail: a released console lets setup fail and the image unload");
    test_check(sshd_bind_setup_failed(SSHD_REL_STUCK) == SSHD_SETUP_STAY,
               "sshd-bind setup-fail: a stuck take-over keeps the image resident");
    test_check(sshd_bind_setup_failed(SSHD_REL_RETRY) == SSHD_SETUP_STAY,
               "sshd-bind setup-fail: a busy device keeps the image resident too");

    /* The invariant, over every way an uninstall can answer: the image is
       allowed to unload only when the take-over state is NONE. The state is
       the library's; the verdict reads the same uninstall status through
       sshd's own release_of, as setup_failed() in sshd-svc.c does. */
    for (size_t i = 0; i < sizeof(rcs) / sizeof(rcs[0]); i++) {
        AxlConsoleShareCon c = AXL_CONSOLE_SHARE_CON_TAKEN;

        axl_console_share_con_drop(&c, rcs[i]);
        SshdRelease r = sshd_bind_release_of(rcs[i]);

        test_check((sshd_bind_setup_failed(r) == SSHD_SETUP_FAIL)
                       == (c == AXL_CONSOLE_SHARE_CON_NONE),
                   "sshd-bind setup-fail: the image unloads exactly when the console is back");
    }
}

/* What `sshd status` says, a stuck release included. */
static void
test_status(void)
{
    test_check(axl_strcmp(sshd_bind_status(true, true, true),
                          "stuck - the console take-over could not be undone; "
                          "'sshd stop' tries again") == 0,
               "sshd-bind con: status reports a stuck release, not \"running\"");
    test_check(axl_strcmp(sshd_bind_status(false, false, false), "stopped") == 0
                   && axl_strcmp(sshd_bind_status(true, true, false), "running") == 0
                   && axl_strcmp(sshd_bind_status(true, false, false),
                                 "stopped (the Shell it served exited)") == 0,
               "sshd-bind con: status for stopped, running and an exited Shell");
    test_check(axl_strcmp(sshd_bind_status(true, false, true),
                          sshd_bind_status(true, true, true)) == 0,
               "sshd-bind con: stuck wins over every other reading");
}

/* The no-way-to-log-in rule, over all sixteen inputs: open exactly when
   (pubkey && keys) || (pwauth && password). */
static void
test_can_log_in(void)
{
    int wrong = 0;
    int open  = 0;

    for (unsigned m = 0; m < 16; m++) {
        bool pk = (m & 1u) != 0, keys = (m & 2u) != 0;
        bool pa = (m & 4u) != 0, pw = (m & 8u) != 0;
        bool want = (pk && keys) || (pa && pw);
        bool got  = sshd_bind_can_log_in(pk, keys, pa, pw);
        wrong += got != want ? 1 : 0;
        open  += got ? 1 : 0;
    }
    test_check(wrong == 0, "sshd-bind login: the rule holds for all 16 inputs");
    test_check(open == 7, "sshd-bind login: exactly 7 of 16 are open");
    test_check(!sshd_bind_can_log_in(false, true, false, true),
               "sshd-bind login: keys and a password, both methods off: closed");
    test_check(!sshd_bind_can_log_in(true, false, true, false),
               "sshd-bind login: both methods on, nothing set: closed");
    test_check(sshd_bind_can_log_in(false, false, true, true),
               "sshd-bind login: a password alone: open");
}

/* The refused stop's reason: the newest [ERROR] among the lines written
   after the stop began. Exact lines. */
static void
test_newest_error(void)
{
    static const char some[] = "[INFO] ssh: a\n[ERROR] sshd: one\n[DEBUG] x: y\n"
                               "[ERROR] sshd: two\n[INFO] ssh: b\n";
    static const char open[] = "[ERROR] sshd: one\n[ERROR] sshd: last";
    const char *l = NULL;
    size_t      ll = 99;

    test_check(!sshd_bind_newest_error("", 0, 10, &l, &ll),
               "newest error: empty text has none");
    test_check(!sshd_bind_newest_error("[INFO] a: b\n[DEBUG] c: d\n", 25, 10, &l, &ll),
               "newest error: no ERROR line, none");
    test_check(sshd_bind_newest_error("[INFO] a: b\n[ERROR] sshd: bad\n", 30, 10, &l, &ll)
                   && ll == 17 && axl_strncmp(l, "[ERROR] sshd: bad", 17) == 0,
               "newest error: the one ERROR line, without its newline");
    test_check(sshd_bind_newest_error(some, sizeof(some) - 1, 99, &l, &ll)
                   && ll == 17 && axl_strncmp(l, "[ERROR] sshd: two", 17) == 0,
               "newest error: of several, the newest");
    test_check(sshd_bind_newest_error(open, sizeof(open) - 1, 99, &l, &ll)
                   && ll == 18 && axl_strncmp(l, "[ERROR] sshd: last", 18) == 0,
               "newest error: a last line with no newline");
    test_check(!sshd_bind_newest_error(some, sizeof(some) - 1, 1, &l, &ll),
               "newest error: an ERROR older than the last N lines is not chosen");
    test_check(sshd_bind_newest_error(some, sizeof(some) - 1, 2, &l, &ll)
                   && ll == 17 && axl_strncmp(l, "[ERROR] sshd: two", 17) == 0,
               "newest error: one inside the last N lines is");
    test_check(!sshd_bind_newest_error(some, sizeof(some) - 1, 0, &l, &ll),
               "newest error: no line written since, none");

    /* The service log's transcript lines (axl_service_log_text) lead with
       the record's time: the reason is still the line from its tag on. */
    static const char stamped[] =
        "2026-11-18T16:20:01.123456 [INFO ] sshd: a\n"
        "2026-11-18T16:20:02.000001 [ERROR] sshd: bad\n"
        "2026-11-18T16:20:03.500000 [INFO ] sshd: b\n";
    static const char inside[] =
        "2026-11-18T16:20:01.123456 [INFO ] sshd: saw [ERROR] in a message\n";
    test_check(sshd_bind_newest_error(stamped, sizeof(stamped) - 1, 99, &l, &ll)
                   && ll == 17 && axl_strncmp(l, "[ERROR] sshd: bad", 17) == 0,
               "newest error: a transcript line's time is skipped");
    test_check(!sshd_bind_newest_error(stamped, sizeof(stamped) - 1, 1, &l, &ll),
               "newest error: stamped, older than the last N lines, not chosen");
    test_check(!sshd_bind_newest_error(inside, sizeof(inside) - 1, 99, &l, &ll),
               "newest error: [ERROR] inside a message is not an error line");
}

/* AxlLogPort: auto takes the first FREE port -- the console not on it, no
   other agent holding it -- and none such means no log, saying whether a
   held port was among the reasons; a number is honoured as asked, console
   or not, refused when the machine lacks it, and refused on a held port. */
static void
test_log_port(void)
{
    size_t at = 99;

    enum { F = SSHD_PORT_FREE, C = SSHD_PORT_CONSOLE, H = SSHD_PORT_HELD };
    static const SshdPortUse all_console[2] = { C, C };
    static const SshdPortUse second_free[3] = { C, F, F };
    static const SshdPortUse first_free[2]  = { F, C };
    static const SshdPortUse held_first[3]  = { H, C, F };
    static const SshdPortUse held_rest[2]   = { H, C };

    test_check(sshd_bind_log_port_pick(SSHD_LOG_PORT_AUTO, second_free, 3, &at)
                   == SSHD_LOG_TO_PORT && at == 1,
               "log port pick: auto takes the FIRST port the console is not on");
    at = 99;
    test_check(sshd_bind_log_port_pick(SSHD_LOG_PORT_AUTO, first_free, 2, &at)
                   == SSHD_LOG_TO_PORT && at == 0,
               "log port pick: auto takes port 0 when the console is not on it");
    at = 99;
    test_check(sshd_bind_log_port_pick(SSHD_LOG_PORT_AUTO, all_console, 2, &at)
                   == SSHD_LOG_OFF_CONSOLE && at == 99,
               "log port pick: auto with the console on every port writes nothing");
    test_check(sshd_bind_log_port_pick(SSHD_LOG_PORT_AUTO, NULL, 0, &at)
                   == SSHD_LOG_OFF_CONSOLE && at == 99,
               "log port pick: auto with no port writes nothing");
    test_check(sshd_bind_log_port_pick(SSHD_LOG_PORT_NONE, first_free, 2, &at)
                   == SSHD_LOG_OFF_NONE && at == 99,
               "log port pick: none writes nothing, even with a free port");
    test_check(sshd_bind_log_port_pick(0, all_console, 2, &at)
                   == SSHD_LOG_TO_PORT && at == 0,
               "log port pick: a number is honoured on the console's own port");
    at = 99;
    test_check(sshd_bind_log_port_pick(2, all_console, 2, &at)
                   == SSHD_LOG_NO_SUCH_PORT && at == 99,
               "log port pick: a number past the last port is refused");
    test_check(sshd_bind_log_port_pick(SSHD_LOG_PORT_AUTO, held_first, 3, &at)
                   == SSHD_LOG_TO_PORT && at == 2,
               "log port pick: auto passes a held port by, as it does the console's");
    at = 99;
    test_check(sshd_bind_log_port_pick(SSHD_LOG_PORT_AUTO, held_rest, 2, &at)
                   == SSHD_LOG_OFF_HELD && at == 99,
               "log port pick: auto with only the console's and a held port writes nothing, held");
    test_check(sshd_bind_log_port_pick(0, held_first, 3, &at)
                   == SSHD_LOG_HELD_PORT && at == 99,
               "log port pick: a number naming a held port is refused");
    at = 99;
    /* A held entry PAST n: the bounds check must come first, or this reads
       it and answers HELD_PORT. */
    static const SshdPortUse held_past[4] = { H, C, F, H };
    test_check(sshd_bind_log_port_pick(3, held_past, 3, &at)
                   == SSHD_LOG_NO_SUCH_PORT && at == 99,
               "log port pick: a number past the last port is refused before held is asked");

    /* console: the first port the console draws on, wherever the firmware
       put it -- a held port before it (a pool's agent, a SOL redirector)
       moves its number, not this choice. */
    at = 99;
    test_check(sshd_bind_log_port_pick(SSHD_LOG_PORT_CONSOLE, held_first, 3, &at)
                   == SSHD_LOG_TO_PORT && at == 1,
               "log port pick: console takes the console's port past a held one");
    at = 99;
    test_check(sshd_bind_log_port_pick(SSHD_LOG_PORT_CONSOLE, all_console, 2, &at)
                   == SSHD_LOG_TO_PORT && at == 0,
               "log port pick: console takes the FIRST port the console is on");
    at = 99;
    test_check(sshd_bind_log_port_pick(SSHD_LOG_PORT_CONSOLE, first_free, 2, &at)
                   == SSHD_LOG_TO_PORT && at == 1,
               "log port pick: console passes a free port by");
    at = 99;
    static const SshdPortUse no_console[2] = { F, H };
    test_check(sshd_bind_log_port_pick(SSHD_LOG_PORT_CONSOLE, no_console, 2, &at)
                   == SSHD_LOG_NO_CONSOLE_PORT && at == 99,
               "log port pick: console with no port the console is on is refused");
    test_check(sshd_bind_log_port_pick(SSHD_LOG_PORT_CONSOLE, NULL, 0, &at)
                   == SSHD_LOG_NO_CONSOLE_PORT && at == 99,
               "log port pick: console with no port at all is refused");
}

/* sshd's own log while it serves: the serial port if there is one, else
   nowhere -- and afterwards whatever it was before, not always on. A stop
   that never moved the log (setup failed before it did, the image stayed
   resident, `sshd stop` later) leaves it as it is now. */
static void
test_log_console(void)
{
    test_check(sshd_bind_log_console(true, false, true, true, true),
               "sshd-bind log: serving with a serial port: written (to the port)");
    test_check(!sshd_bind_log_console(true, false, false, true, true),
               "sshd-bind log: serving with no serial port: not written");
    test_check(!sshd_bind_log_console(true, false, true, false, false),
               "sshd-bind log: serving, but it was off before: stays off");
    test_check(sshd_bind_log_console(false, true, true, true, false)
                   && sshd_bind_log_console(false, true, false, true, false),
               "sshd-bind log: stopped, it was on: back on");
    test_check(!sshd_bind_log_console(false, true, true, false, true)
                   && !sshd_bind_log_console(false, true, false, false, true),
               "sshd-bind log: stopped, it was off: stays off");
    test_check(sshd_bind_log_console(false, false, true, false, true)
                   && sshd_bind_log_console(false, false, false, false, true),
               "sshd-bind log: false without a prior true, it is on: stays on");
    test_check(!sshd_bind_log_console(false, false, true, true, false)
                   && !sshd_bind_log_console(false, false, false, true, false),
               "sshd-bind log: false without a prior true, it is off: stays off");
}

/* A Banner file is read as sshd.conf is: UTF-8 with or without a BOM, or
   UTF-16LE + BOM as the Shell writes it; the text must be UTF-8 without a
   NUL, and the limit is on the text. */
static void
test_banner_text(void)
{
    char  *t = NULL;
    size_t n = 0;

    test_check(sshd_bind_banner_text("Hi\r\n", 4, 100, &t, &n) == SSHD_BANNER_OK
                   && t != NULL && axl_strcmp(t, "Hi\r\n") == 0 && n == 4,
               "sshd-bind banner text: UTF-8");
    axl_free(t);
    test_check(sshd_bind_banner_text("\xEF\xBB\xBFHi\r\n", 7, 100, &t, &n) == SSHD_BANNER_OK
                   && t != NULL && axl_strcmp(t, "Hi\r\n") == 0 && n == 4,
               "sshd-bind banner text: UTF-8 with a BOM, the BOM dropped");
    axl_free(t);
    static const unsigned char u16[] = { 0xFF, 0xFE, 'H', 0, 'i', 0, 0xE9, 0, '\r', 0, '\n', 0 };
    test_check(sshd_bind_banner_text(u16, sizeof(u16), 100, &t, &n) == SSHD_BANNER_OK
                   && t != NULL && axl_strcmp(t, "Hi\xC3\xA9\r\n") == 0 && n == 6,
               "sshd-bind banner text: UTF-16LE + BOM, as the Shell writes it");
    axl_free(t);

    static const unsigned char lone[] = { 0xFF, 0xFE, 'H', 0, 0x00, 0xD8, '\n', 0 };
    test_check(sshd_bind_banner_text(lone, sizeof(lone), 100, &t, &n) == SSHD_BANNER_NOT_TEXT
                   && t == NULL,
               "sshd-bind banner text: an unpaired surrogate is not text");
    static const unsigned char nul16[] = { 0xFF, 0xFE, 'H', 0, 0, 0, 'i', 0 };
    test_check(sshd_bind_banner_text(nul16, sizeof(nul16), 100, &t, &n) == SSHD_BANNER_NOT_TEXT
                   && t == NULL,
               "sshd-bind banner text: an encoded NUL is not text");
    test_check(sshd_bind_banner_text("caf\xe9\r\n", 6, 100, &t, &n) == SSHD_BANNER_NOT_TEXT
                   && t == NULL,
               "sshd-bind banner text: Latin-1 is not text");
    test_check(sshd_bind_banner_text("a\0b", 3, 100, &t, &n) == SSHD_BANNER_NOT_TEXT
                   && t == NULL,
               "sshd-bind banner text: a NUL byte is not text");

    test_check(sshd_bind_banner_text("abcd", 4, 4, &t, &n) == SSHD_BANNER_OK && n == 4,
               "sshd-bind banner text: exactly the limit is sent");
    axl_free(t);
    test_check(sshd_bind_banner_text("abcde", 5, 4, &t, &n) == SSHD_BANNER_TOO_LARGE
                   && t == NULL,
               "sshd-bind banner text: one byte over the limit is too large");
    /* Ten bytes of UTF-16 file, four of text: the limit is on the text. */
    static const unsigned char u16_4[] = { 0xFF, 0xFE, 'a', 0, 'b', 0, 'c', 0, 'd', 0 };
    test_check(sshd_bind_banner_text(u16_4, sizeof(u16_4), 4, &t, &n) == SSHD_BANNER_OK
                   && n == 4,
               "sshd-bind banner text: the limit is on the text, not the UTF-16 file");
    axl_free(t);
}

/* The Banner file's text, then the console-size line sshd always sends. */
static void
test_banner_compose(void)
{
    static const char geom[] =
        "sshd: the console is 80x25; a smaller terminal waits until it is enlarged\n";
    char   buf[256];
    size_t n;

    n = sshd_banner_compose(buf, sizeof(buf), "Authorized use only.\n", 21, 80, 25);
    test_check(axl_strcmp(buf, "Authorized use only.\n"
                               "sshd: the console is 80x25; a smaller terminal waits "
                               "until it is enlarged\n") == 0
               && n == axl_strlen(buf),
               "sshd-bind banner: the file's text, then the size line");
    n = sshd_banner_compose(buf, sizeof(buf), "No newline", 10, 80, 25);
    test_check(axl_strcmp(buf, "No newline\n"
                               "sshd: the console is 80x25; a smaller terminal waits "
                               "until it is enlarged\n") == 0
               && n == axl_strlen(buf),
               "sshd-bind banner: a newline is added when the text has none");
    n = sshd_banner_compose(buf, sizeof(buf), "", 0, 80, 25);
    test_check(axl_strcmp(buf, geom) == 0 && n == sizeof(geom) - 1,
               "sshd-bind banner: no Banner is the size line alone");
    n = sshd_banner_compose(buf, sizeof(buf), NULL, 0, 80, 25);
    test_check(axl_strcmp(buf, geom) == 0 && n == sizeof(geom) - 1,
               "sshd-bind banner: a NULL Banner is the size line alone");
    n = sshd_banner_compose(buf, sizeof(buf), "Only the first five", 5, 80, 25);
    test_check(axl_strcmp(buf, "Only \n"
                               "sshd: the console is 80x25; a smaller terminal waits "
                               "until it is enlarged\n") == 0,
               "sshd-bind banner: exactly user_len bytes of the text");
    /* Exactly fits (with its NUL), then one byte short. */
    n = sshd_banner_compose(buf, sizeof(geom), "", 0, 80, 25);
    test_check(n == sizeof(geom) - 1 && axl_strcmp(buf, geom) == 0,
               "sshd-bind banner: a buffer of exactly the size fits");
    buf[0] = 'x';
    n = sshd_banner_compose(buf, sizeof(geom) - 1, "", 0, 80, 25);
    test_check(n == 0 && buf[0] == '\0', "sshd-bind banner: one byte short writes nothing");
    buf[0] = 'x';
    n = sshd_banner_compose(buf, 30, "Authorized use only.\n", 21, 80, 25);
    test_check(n == 0 && buf[0] == '\0',
               "sshd-bind banner: a text that does not fit writes nothing");
}

/* OpenSSH's LogLevel onto AxlLog's five levels. Not given: nothing is set,
   so AXL_LOG_LEVEL in the Shell still decides. QUIET and FATAL still log
   errors (a setup failure must explain itself); VERBOSE is DEBUG (as INFO
   it would change nothing); DEBUG2/DEBUG3 are TRACE. */
static void
test_log_level(void)
{
    static const struct { uint32_t in; int want; const char *name; } map[] = {
        { SSHD_LOG_UNSET,   -1,              "not given: leave AxlLog alone" },
        { SSHD_LOG_QUIET,   AXL_LOG_ERROR,   "QUIET is ERROR" },
        { SSHD_LOG_FATAL,   AXL_LOG_ERROR,   "FATAL is ERROR" },
        { SSHD_LOG_ERROR,   AXL_LOG_ERROR,   "ERROR is ERROR" },
        { SSHD_LOG_INFO,    AXL_LOG_INFO,    "INFO is INFO" },
        { SSHD_LOG_VERBOSE, AXL_LOG_DEBUG,   "VERBOSE is DEBUG" },
        { SSHD_LOG_DEBUG1,  AXL_LOG_DEBUG,   "DEBUG1 is DEBUG" },
        { SSHD_LOG_DEBUG2,  AXL_LOG_TRACE,   "DEBUG2 is TRACE" },
        { SSHD_LOG_DEBUG3,  AXL_LOG_TRACE,   "DEBUG3 is TRACE" },
        { 99,               -1,              "out of range: leave AxlLog alone" },
    };
    for (size_t i = 0; i < AXL_ARRAY_SIZE(map); i++) {
        char name[96];
        axl_snprintf(name, sizeof(name), "sshd-bind loglevel: %s", map[i].name);
        test_check(sshd_bind_log_level(map[i].in) == map[i].want, name);
    }
}

/* Where sshd says it serves: whole addresses, ", "-joined; "0.0.0.0" for
   none; past the buffer, "+N more" rather than a cut address. */
static void
test_addr_list(void)
{
    static const char *const two[]  = { "10.0.2.15", "10.0.3.15" };
    static const char *const five[] = { "10.0.2.15", "10.0.3.15", "192.168.100.200",
                                        "10.0.4.15", "10.0.5.15" };
    char out[SSHD_ADDRS_MAX];
    char small[32];

    sshd_bind_addr_list(out, sizeof(out), NULL, 0);
    test_check(axl_strcmp(out, "0.0.0.0") == 0, "sshd-bind addrs: none is 0.0.0.0");
    sshd_bind_addr_list(out, sizeof(out), two, 1);
    test_check(axl_strcmp(out, "10.0.2.15") == 0, "sshd-bind addrs: one");
    sshd_bind_addr_list(out, sizeof(out), two, 2);
    test_check(axl_strcmp(out, "10.0.2.15, 10.0.3.15") == 0, "sshd-bind addrs: two, comma-joined");
    /* 32 bytes: two whole addresses (20) leave too little for a third and
       its " +N more"; the third onward are counted, never cut. */
    sshd_bind_addr_list(small, sizeof(small), five, 5);
    test_check(axl_strcmp(small, "10.0.2.15, 10.0.3.15, +3 more") == 0,
               "sshd-bind addrs: past the buffer, +N more");
    sshd_bind_addr_list(out, sizeof(out), five, 5);
    test_check(axl_strcmp(out, "10.0.2.15, 10.0.3.15, 192.168.100.200, 10.0.4.15, 10.0.5.15") == 0,
               "sshd-bind addrs: five fit SSHD_ADDRS_MAX");
}

/* The HostKey list the launcher hands the driver: SSHD_HOSTKEY_SEP-joined,
   walked in order, an empty list holding nothing. */
static void
test_hostkey_list(void)
{
    const char *cur = "fs0:\\a|none|fs0:\\b";
    char        p[16];
    bool        ok = sshd_bind_hostkey_next(&cur, p, sizeof p)
                     && axl_strcmp(p, "fs0:\\a") == 0;
    ok = ok && sshd_bind_hostkey_next(&cur, p, sizeof p) && axl_strcmp(p, "none") == 0;
    ok = ok && sshd_bind_hostkey_next(&cur, p, sizeof p) && axl_strcmp(p, "fs0:\\b") == 0;
    ok = ok && !sshd_bind_hostkey_next(&cur, p, sizeof p);
    test_check(ok, "hostkey list: three entries in order, then the end");

    cur = "";
    test_check(!sshd_bind_hostkey_next(&cur, p, sizeof p),
               "hostkey list: an empty list (the stored key) has no entry");

    cur = "fs0:\\a-very-long-name|x";
    test_check(sshd_bind_hostkey_next(&cur, p, 8) && axl_strcmp(p, "fs0:\\a-") == 0
               && sshd_bind_hostkey_next(&cur, p, sizeof p) && axl_strcmp(p, "x") == 0,
               "hostkey list: a long entry is cut and still consumed whole");
}

static int
test_sshd_bind_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;

    test_print_header("SshdBind");

    test_release();
    test_banner_text();
    test_status();
    test_setup_failed();
    test_banner_compose();
    test_can_log_in();
    test_log_console();
    test_log_port();
    test_newest_error();
    test_log_level();
    test_addr_list();
    test_hostkey_list();

    return test_print_results();
}

AXL_APP(test_sshd_bind_main)
