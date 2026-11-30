/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/**
 * serial-held-probe.c -- what AxlSerial says about each serial port: held,
 * console, and whether an open (exclusive, then shared) is granted.
 *
 * Run before and after serial-hold-driver.efi takes a port, it shows the
 * held port turn from free to held and refused, and every other port stay as
 * it was. Each open that is granted is closed again at once: the probe holds
 * nothing when it exits.
 *
 * Output contract (exact lines test-sshd-console-held-qemu.sh compares), one
 * per port in axl_serial_next order, then a count:
 *   SERIALHELD: <path> held=<0|1> console=<0|1> open=<OK|BUSY|ERR> shared=<OK|BUSY|ERR>
 *   SERIALHELD: ports=<n>
 */

#include <axl.h>
#include <axl/axl-serial.h>
#include <axl/axl-sys.h>

static const char *
open_word(
    int rc
    )
{
    return rc == AXL_OK ? "OK" : rc == AXL_BUSY ? "BUSY" : "ERR";
}

/* Open @h exclusively (or shared), close it again, and name the result. */
static const char *
try_open(
    AxlHandle h,
    bool      shared
    )
{
    AxlSerial *s  = NULL;
    int        rc = shared ? axl_serial_open_shared(h, &s) : axl_serial_open(h, &s);
    if (s != NULL) {
        axl_serial_close(s);
    }
    return open_word(rc);
}

int
main(
    int    argc,
    char **argv
    )
{
    (void)argc;
    (void)argv;
    size_t n = 0;
    for (AxlHandle h = axl_serial_next(NULL); h != NULL; h = axl_serial_next(h)) {
        void *dp   = NULL;
        char *text = NULL;
        if (axl_handle_get_protocol(h, "device-path", &dp) == AXL_OK) {
            text = axl_device_path_to_text(dp);
        }
        axl_printf("SERIALHELD: %s held=%d console=%d open=%s shared=%s\n",
                   text != NULL ? text : "?", axl_serial_is_held(h) ? 1 : 0,
                   axl_serial_is_console(h) ? 1 : 0, try_open(h, false), try_open(h, true));
        axl_free(text);
        n++;
    }
    axl_printf("SERIALHELD: ports=%zu\n", n);
    return 0;
}
