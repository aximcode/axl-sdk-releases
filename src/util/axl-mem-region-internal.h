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

/// Start of the x86 legacy BIOS window. Fixed by the specs, not reported by
/// firmware: ACPI 6.5 §5.2.5.1 ("Finding the RSDP on IA-PC Systems") has OSPM
/// search "the BIOS read-only memory space between 0E0000h and 0FFFFFh", and
/// SMBIOS (DMTF DSP0134 3.x §5.2.1, the 2.1 32-bit entry point) has software
/// search 000F0000h-000FFFFFh for the `_SM_` anchor on non-UEFI systems. The
/// window is the union of the two.
#define AXL_MEM_BIOS_WINDOW_LO  0xE0000ULL
/// End (exclusive) of the x86 legacy BIOS window: 0FFFFFh inclusive, above.
#define AXL_MEM_BIOS_WINDOW_HI  0x100000ULL

/// One firmware-map interval, already classified.
typedef struct {
    uint64_t         lo;    ///< inclusive start
    uint64_t         hi;    ///< exclusive end
    AxlMemRegionType type;  ///< classification
    uint64_t         attr;  ///< firmware EFI_MEMORY_* bits (informational)
} AxlMemRegionIv;

/// Whether the 4 KiB page at @p page is present in the page tables.
typedef bool (*AxlMemPagePresentFn)(uint64_t page, void *ctx);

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

/**
 * @brief Whether the x64 BIOS-window rule may apply: every 4 KiB page of
 *        [AXL_MEM_BIOS_WINDOW_LO, AXL_MEM_BIOS_WINDOW_HI) is present.
 *
 * The rule reports an undescribed window RESERVED, so gated reads touch it;
 * on firmware whose page tables mark it not-present (EFI_MEMORY_RP) that
 * read is a #PF. Each page is asked once, in ascending order; one that is
 * not present makes the whole window unusable, and the firmware maps alone
 * classify it.
 *
 * @return true when @p present is NULL (no page-table view: the rule stays
 *     on, as without this check) or every page is present; false otherwise.
 */
bool
_axl_mem_bios_window_usable(
    AxlMemPagePresentFn  present,  ///< the per-page probe, or NULL for none
    void                *ctx       ///< passed to @p present
);

/**
 * @brief _axl_mem_bios_window_usable over this firmware's
 *        EFI_MEMORY_ATTRIBUTE_PROTOCOL (UEFI 2.11 37.7.1).
 *
 * With no protocol there is no page-table view (the rule stays on).
 *
 * @return as _axl_mem_bios_window_usable.
 */
bool
_axl_mem_bios_window_usable_here(void);

/**
 * @brief This firmware's EFI_MEMORY_ATTRIBUTE_PROTOCOL, or NULL if none.
 *
 * @return the interface (an EFI_MEMORY_ATTRIBUTE_PROTOCOL *), or NULL.
 */
void *
_axl_mem_attribute_protocol(void);

/**
 * @brief The per-page probe over EFI_MEMORY_ATTRIBUTE_PROTOCOL: an
 *        AxlMemPagePresentFn.
 *
 * Present when GetMemoryAttributes on the one 4 KiB page returns EFI_SUCCESS
 * without EFI_MEMORY_RP. Any other status -- EFI_UNSUPPORTED is EDK2's
 * answer for a page with no page-table entry -- reads as not present, and is
 * logged at debug level with the page, status and attributes.
 *
 * @return true if the page is present.
 */
bool
_axl_mem_page_present_by_attributes(
    uint64_t  page,  ///< the 4 KiB-aligned physical page
    void     *ma     ///< an EFI_MEMORY_ATTRIBUTE_PROTOCOL *
);

#endif /* AXL_MEM_REGION_INTERNAL_H */
