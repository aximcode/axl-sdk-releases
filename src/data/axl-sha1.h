/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-sha1.h
    Library-internal: AXL's SHA-1 (axl-digest-sha1.c) on its own, for the
    library code that needs SHA-1 and nothing else.

    WHY NOT AxlChecksum. axl_checksum_new() takes its algorithm at run time,
    so its dispatcher (axl-digest.c) references all four, and calling it links
    MD5, SHA-256 and mbedTLS's SHA-512 into an image that hashes with SHA-1
    only -- about 8 KB of a minimal-runtime launcher, through
    axl_shared_driver_guid() -> axl_guid_v5(). The state and functions here are
    the ones the dispatcher itself runs for AXL_CHECKSUM_SHA1, so a caller of
    this header gets the same digest, not a second implementation.

    Kept out of axl-digest-internal.h, which includes this one, because that
    header pulls in mbedTLS for the SHA-512 context.

    Internal header -- not installed, not part of the public API.
**/

#ifndef AXL_SHA1_H
#define AXL_SHA1_H

#include <stddef.h>
#include <stdint.h>

typedef struct {
    uint32_t state[5];
    uint64_t count;
    uint8_t  buffer[64];
} Sha1State;

/**
 * @brief Start a SHA-1 computation.
 */
void
sha1_init(
    Sha1State  *s  ///< state to initialise
    );

/**
 * @brief Hash @p len more bytes.
 */
void
sha1_update(
    Sha1State      *s,     ///< state from sha1_init
    const uint8_t  *data,  ///< bytes to hash
    size_t          len    ///< number of bytes
    );

/**
 * @brief Finish: write the 20-byte digest to @p out.
 */
void
sha1_final(
    Sha1State  *s,        ///< state from sha1_init
    uint8_t     out[20]   ///< receives the digest
    );

#endif /* AXL_SHA1_H */
