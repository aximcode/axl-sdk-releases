/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-mem-region-internal.h
    The region map's merge core, separated from the firmware queries so it
    can be driven with synthetic maps. The x64 BIOS-window rule is real-
    hardware behaviour: OVMF describes the window, so only a synthetic map
    can show the rule doing anything.
**/

#ifndef AXL_MEM_REGION_INTERNAL_H
#define AXL_MEM_REGION_INTERNAL_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include <axl/axl-mem-region.h>

/// Start of the x86 legacy BIOS window (the ACPI RSDP search range's base).
#define AXL_MEM_BIOS_WINDOW_LO  0xE0000ULL
/// End (exclusive) of the x86 legacy BIOS window.
#define AXL_MEM_BIOS_WINDOW_HI  0x100000ULL

/// One firmware-map interval, already classified.
typedef struct {
    uint64_t         lo;    ///< inclusive start
    uint64_t         hi;    ///< exclusive end
    AxlMemRegionType type;  ///< classification
    uint64_t         attr;  ///< firmware EFI_MEMORY_* bits (informational)
} AxlMemRegionIv;

/**
 * @brief Overlay the EFI map on the GCD map into a sorted, coalesced region
 *        array.
 *
 * Every elementary interval takes the EFI type where an EFI interval covers
 * it, else the GCD type, else UNMAPPED. With @p bios_window, the span
 * [AXL_MEM_BIOS_WINDOW_LO, AXL_MEM_BIOS_WINDOW_HI) is RESERVED wherever that
 * gives UNMAPPED (absent from both maps, or GCD NonExistent), and nowhere
 * else -- its edges are always boundaries.
 *
 * @return AXL_OK with *@p out (axl_free it) and *@p out_n set; AXL_ERR on
 *     allocation failure or a NULL @p out / @p out_n.
 */
int
_axl_mem_region_merge(
    const AxlMemRegionIv  *efi,          ///< EFI intervals (may be NULL if @p ne is 0)
    size_t                 ne,           ///< count of @p efi
    const AxlMemRegionIv  *gcd,          ///< GCD intervals (may be NULL if @p ng is 0)
    size_t                 ng,           ///< count of @p gcd
    bool                   bios_window,  ///< apply the x86 BIOS-window rule
    AxlMemRegion         **out,          ///< [out] the region array
    size_t                *out_n         ///< [out] its length
);

#endif /* AXL_MEM_REGION_INTERNAL_H */
