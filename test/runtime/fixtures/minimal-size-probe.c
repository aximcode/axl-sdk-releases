/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file minimal-size-probe.c
    gate.check-minimal-size's probe: a thin launcher, linked as
    `axl-cc --minimal-runtime=args,log` links one -- argv, the log engine,
    printf, and the shared-driver locate / load / dispatch path. Built, never
    booted: the gate (scripts/check-minimal-size.py) reads its size and
    symbols to catch library code a minimal image links without calling it.

    With MINIMAL_SIZE_PROBE_CONTROL it also names what the gate says the
    probe must NOT carry -- the raw console streams, the AxlChecksum
    dispatcher, the AxlString builder, rename()'s axl_file_replace -- which
    is how the gate shows it can see them.
**/

#include <axl.h>
#include <axl/axl-driver.h>
#include <axl/axl-shared-driver.h>
#include <axl/axl-str.h>
#ifdef MINIMAL_SIZE_PROBE_CONTROL
#include <axl/axl-digest.h>
#include <axl/axl-string.h>
#include <stdio.h>   /* rename(): axl-cxxrt-stubs.o's, over axl_file_replace */
#endif

AXL_LOG_DOMAIN("probe");

#define PROBE_NAME    "minimal-size-probe"
#define PROBE_DRIVER  "minimalSizeProbeDxe.efi"

int
main(
    int     argc,
    char  **argv
    )
{
    if (argc < 2) {
        axl_printerr("usage: %s <command> [args...]\n", (argc > 0) ? argv[0] : "probe");
        return 2;
    }
    axl_log_set_level(AXL_LOG_WARNING);

    if (axl_strcmp(argv[1], "--reload") == 0) {
        AxlDriverHandle h = NULL;
        if (axl_driver_load(PROBE_DRIVER, &h) != AXL_OK || axl_driver_start(h) != AXL_OK) {
            axl_error("cannot reload %s", PROBE_DRIVER);
            axl_driver_unload(h);
            return 1;
        }
        return 0;
    }

    AxlGuid guid;
    if (axl_shared_driver_guid(PROBE_NAME, &guid) != AXL_OK) {
        return 1;
    }

#ifdef MINIMAL_SIZE_PROBE_CONTROL
    AxlChecksum *cs = axl_checksum_new(AXL_CHECKSUM_MD5);
    axl_checksum_update(cs, &guid, sizeof(guid));
    axl_printf("%s\n", axl_checksum_get_string(cs));
    axl_checksum_free(cs);
    char *s = axl_asprintf("%s", argv[1]);
    axl_write(axl_stdout_raw, s, axl_strlen(s));
    axl_free(s);
    if (argc > 3 && rename(argv[2], argv[3]) != 0) {
        return 1;
    }
#endif

    void *iface = NULL;
    if (axl_shared_driver_locate_sibling(PROBE_NAME, PROBE_DRIVER, &iface) != AXL_OK) {
        axl_printerr("%s: %s not found beside this image\n", argv[0], PROBE_DRIVER);
        return 1;
    }
    int rc = axl_shared_driver_dispatch((const AxlSharedDriverVtable *)iface, argc - 1, argv + 1);
    axl_printf("%s: %d\n", argv[1], rc);
    return rc;
}
