/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/*
 * verdict-quiet.c -- fixture for axl_mem_set_verdict_quiet
 * (test-mem-verdict-quiet-qemu.sh).
 *
 *   verdict-quiet.efi        quiet, nothing leaked: no verdict at all
 *   verdict-quiet.efi leak   quiet, 16 bytes leaked: the leak report anyway
 *   verdict-quiet.efi loud   not quiet, nothing leaked: the clean verdict
 */

#include <axl.h>

int
main(
    int    argc,
    char **argv)
{
    bool loud = argc > 1 && axl_streql(argv[1], "loud");
    bool leak = argc > 1 && axl_streql(argv[1], "leak");

    if (!loud) {
        axl_mem_set_verdict_quiet(true);
    }
    if (leak) {
        /* Deliberately never freed: the teardown report must still show it. */
        void *block = axl_malloc(16);

        if (block == NULL) {
            return 1;
        }
    }
    return 0;
}
