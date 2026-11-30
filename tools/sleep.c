/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file sleep.c
    Pause for a time, the CPU idle -- the UEFI Shell's `stall` without the
    spin.

    Build with axl-cc:
      axl-cc sleep.c -o sleep.efi

    Usage:
      sleep 3              # three seconds
      sleep 250ms          # a quarter of a second
      sleep 1m 30s         # operands add up: ninety seconds
      sleep 0.5            # a decimal: half a second

    The Shell's `stall N` is gBS->Stall, which busy-waits: the CPU runs flat
    out for the whole wait (a virtual machine's vCPU too). This waits on a
    timer event (axl_wait_ms), so the CPU halts until it fires.

    Operands are GNU sleep(1)'s NUMBER[SUFFIX]: NUMBER a decimal, SUFFIX s
    (the default), m, h or d -- and ms. Several operands sleep for their
    sum. GNU's exponent, hex and `inf` forms are not accepted. A fraction is
    read to 9 digits (to ~4 us for h); the total is rounded up to the
    millisecond, and one past what 64 bits of microseconds hold is refused as
    an invalid interval.

    A debug build's clean teardown memory verdict is left out (a leak report
    is not): a wait between a script's steps must not vouch for the program
    under test. --verdict prints it.

    Exit status: 0 when the time has passed; 1 for a missing or malformed
    operand (with GNU's words); 130 when a Ctrl-C (the Shell's break) ended
    the wait early, as coreutils' sleep exits on SIGINT.
**/

#include <axl.h>

#define SLEEP_EXIT_USAGE      1
#define SLEEP_EXIT_INTERRUPT  130   /* 128 + SIGINT, as coreutils' sleep */

static const AxlArgDesc flags[] = {
    { .name = "verdict", .type = AXL_ARG_BOOL,
      .help = "print the clean teardown memory verdict (debug builds; off by default)" },
    {0}
};

static const AxlArgDesc operands[] = {
    { .name = "duration", .type = AXL_ARG_MULTI,
      .help = "NUMBER[SUFFIX]: s (default), ms, m, h, d; a decimal is allowed; operands add up" },
    {0}
};

/* Microseconds per unit of a suffix, or 0 for an unknown one. */
static uint64_t
unit_us(
    const char *suffix)
{
    if (*suffix == '\0' || axl_streql(suffix, "s")) {
        return 1000000u;
    }
    if (axl_streql(suffix, "ms")) {
        return 1000u;
    }
    if (axl_streql(suffix, "m")) {
        return 60u * 1000000u;
    }
    if (axl_streql(suffix, "h")) {
        return 3600ull * 1000000u;
    }
    if (axl_streql(suffix, "d")) {
        return 86400ull * 1000000u;
    }
    return 0;
}

/* Parse one operand into microseconds: its fraction read to 9 digits. false
   for anything that is not NUMBER[SUFFIX], or a value past what 64 bits of
   microseconds hold. */
static bool
parse_us(
    const char *s,
    uint64_t   *out)
{
    uint64_t whole = 0;
    uint64_t frac = 0;          /* the fraction, in units of 10^-frac_digits */
    uint64_t frac_scale = 1;
    bool     digits = false;
    uint64_t unit;

    for (; *s >= '0' && *s <= '9'; s++) {
        if (whole > (UINT64_MAX - 9u) / 10u) {
            return false;
        }
        whole = whole * 10u + (uint64_t)(*s - '0');
        digits = true;
    }
    if (*s == '.') {
        for (s++; *s >= '0' && *s <= '9'; s++) {
            if (frac_scale < 1000000000u) {   /* 9 digits */
                frac = frac * 10u + (uint64_t)(*s - '0');
                frac_scale *= 10u;
            }
            digits = true;
        }
    }
    unit = unit_us(s);
    if (!digits || unit == 0) {
        return false;
    }
    /* < unit, since frac < frac_scale; 128-bit, because 9 digits of a day
       (999999999 x 8.64e10 us) overflow 64. */
    uint64_t part = (uint64_t)((unsigned __int128)frac * unit / frac_scale);
    if (whole > (UINT64_MAX - part) / unit) {
        return false;
    }
    *out = whole * unit + part;
    return true;
}

static int
usage_error(void)
{
    axl_printerr("Try 'sleep --help' for more information.\n");
    return SLEEP_EXIT_USAGE;
}

static int
run_sleep(
    AxlArgs *a)
{
    int      n = axl_args_get_pos_count(a);
    uint64_t total_us = 0;

    /* A wait between a script's steps: its own clean teardown verdict would be
       read as the program under test's (a leak report still prints).
       --verdict asks for it: a test whose SUBJECT is sleep. */
    if (!axl_args_get_bool(a, "verdict")) {
        axl_mem_set_verdict_quiet(true);
    }

    if (n == 0) {
        axl_printerr("sleep: missing operand\n");
        return usage_error();
    }
    for (int i = 0; i < n; i++) {
        const char *op = axl_args_get_pos(a, i);
        uint64_t    us = 0;

        if (op == NULL || !parse_us(op, &us) || total_us > UINT64_MAX - us) {
            axl_printerr("sleep: invalid time interval '%s'\n", op != NULL ? op : "");
            return usage_error();
        }
        total_us += us;
    }
    /* Rounded up to the millisecond, without the +999 wrapping. */
    if (axl_wait_ms(NULL, total_us / 1000u + (total_us % 1000u != 0)) == AXL_CANCELLED) {
        return SLEEP_EXIT_INTERRUPT;
    }
    return 0;
}

AXL_TOOL_MAIN(sleep)
{
    return axl_args_run(argc, argv, &(AxlArgsNode){
        .name        = "sleep",
        .help        = "Pause for DURATION (the CPU idle, unlike the Shell's stall)",
        .flags       = flags,
        .positionals = operands,
        .handler     = run_sleep,
    });
}
