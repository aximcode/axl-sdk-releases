/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-driver-packed.c
    axl_driver_support_packed: the opt-in that links packed-image unpacking
    into AXL's loaders.

    A TU of its own on purpose: it is the only reference from the loaders to
    axl_pack_unpack, so --gc-sections keeps the LZMA decoder (about 11 KB) out
    of every image that never calls axl_driver_support_packed. The loaders
    (axl-driver.c) hold only a function pointer, which this installs; they
    always DETECT a packed image (axl_pack_find_payload, a few hundred bytes)
    and refuse it while the pointer is unset. gate.check-pack-optin holds
    both halves of that.
**/

#include "axl-driver-internal.h"  /* _axl_driver_set_unpack, AxlDriverUnpackFn */
#include "../pack/axl-pack-format.h"
#include <axl/axl-driver.h>
#include <axl/axl-macros.h>       /* AXL_OK */
#include <axl/axl-mem.h>

static void *
packed_alloc(
    void   *ctx,
    size_t  n
    );
static void
packed_free(
    void *ctx,
    void *p
    );
static AxlPackStatus
packed_unpack(
    const void  *payload,
    size_t       payload_len,
    void       **out_raw,
    size_t      *out_raw_len
    );

static void *
packed_alloc(
    void   *ctx,
    size_t  n
    )
{
    (void)ctx;
    return axl_malloc(n);
}

static void
packed_free(
    void *ctx,
    void *p
    )
{
    (void)ctx;
    axl_free(p);
}

/* The output is axl_malloc'd (packed_alloc), so the loader frees it with
   axl_free once LoadImage has copied it. */
static AxlPackStatus
packed_unpack(
    const void  *payload,
    size_t       payload_len,
    void       **out_raw,
    size_t      *out_raw_len
    )
{
    AxlPackAlloc a = { packed_alloc, packed_free, NULL };
    return axl_pack_unpack(payload, payload_len, AXL_PACK_MACHINE_NATIVE, &a,
                           out_raw, out_raw_len);
}

int
axl_driver_support_packed(void)
{
    _axl_driver_set_unpack(packed_unpack);
    return AXL_OK;
}
