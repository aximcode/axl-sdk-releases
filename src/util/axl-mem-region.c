/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-mem-region.c
    Physical-memory region map + fault-safe range access.

    The region map is built by overlaying two firmware sources:

      - the UEFI memory map (gBS->GetMemoryMap) — fine-grained types
        (RAM vs ACPI vs reserved), but it omits most MMIO;
      - the PI GCD memory-space map (gDS->GetMemorySpaceMap) — complete
        coverage of the physical address space including MMIO (PCI BARs)
        and non-existent ranges, but only coarse types.

    Both are decomposed into elementary intervals on a sorted set of
    boundaries; each interval takes the EFI type where an EFI descriptor
    covers it, else the GCD type, else UNMAPPED. Adjacent same-type
    intervals are coalesced. The result is cached; refresh rebuilds it.

    If the DXE Services table is unreachable, the EFI map is used alone
    (MMIO classification is then limited to what the EFI map reports, and
    gaps between EFI descriptors classify as UNMAPPED).
**/

#include "../backend/axl-backend.h"
#include <uefi/axl-uefi.h>

#include <axl/axl-mem-region.h>
#include <axl/axl-mem-phys.h>
#include <axl/axl-io-port.h>      /* axl_io_port_read/write (x86) */
#include <axl/axl-mem.h>
#include <axl/axl-str.h>
#include <axl/axl-sort.h>
#include <axl/axl-atexit.h>
#include <axl/axl-log.h>
#include <axl/axl-sys.h>       /* axl_protocol_find_guid */

#include "axl-mem-region-internal.h"

AXL_LOG_DOMAIN("mem-region");

/* The page size the BIOS-window probe asks about (EFI_PAGE_SIZE). */
#define MEM_REGION_PAGE  0x1000ULL

/* The x86 legacy BIOS window [0xE0000, 0x100000) is always decoded by the
   chipset (shadow ROM), and $RCI, $SCB, the SMBIOS 2.x anchor and the ACPI
   RSDP live there (the specs that fix the range are cited at
   AXL_MEM_BIOS_WINDOW_LO) -- but firmware need not say so: a PowerEdge R6725's maps
   leave it UNMAPPED (absent, or GCD NonExistent), which made every gated
   read skip a $RCI that was present. On x64 the merge reports it RESERVED
   wherever it would otherwise be UNMAPPED. No such window exists on AArch64. */
#if defined(__x86_64__)
#define MEM_REGION_BIOS_WINDOW_RULE  true
#else
#define MEM_REGION_BIOS_WINDOW_RULE  false
#endif

// ---------------------------------------------------------------------------
// Internal interval type
// ---------------------------------------------------------------------------

typedef AxlMemRegionIv MemIv;

// ---------------------------------------------------------------------------
// State (UEFI is single-threaded / BSP — plain process-global)
// ---------------------------------------------------------------------------

static AxlMemRegion      *g_regions;
static size_t             g_region_count;
static bool               g_built;
static bool               g_cleanup_armed;
static AxlMemAccessPolicy g_policy = {
    AXL_MEM_ACCESS_ALL_MAPPED, AXL_MEM_ACCESS_ALL_MAPPED
};

// ---------------------------------------------------------------------------
// Classification
// ---------------------------------------------------------------------------

static AxlMemRegionType
classify_efi(uint32_t type)
{
    switch (type) {
    case EfiLoaderCode:
    case EfiLoaderData:
    case EfiBootServicesCode:
    case EfiBootServicesData:
    case EfiConventionalMemory:
        return AXL_MEM_REGION_RAM;
    case EfiACPIReclaimMemory:
    case EfiACPIMemoryNVS:
        return AXL_MEM_REGION_ACPI;
    case EfiMemoryMappedIO:
    case EfiMemoryMappedIOPortSpace:
        return AXL_MEM_REGION_MMIO;
    default:
        /* Reserved, Runtime*, Unusable, PalCode, Persistent, … — mapped
           but not general-purpose RAM. */
        return AXL_MEM_REGION_RESERVED;
    }
}

static AxlMemRegionType
classify_gcd(EFI_GCD_MEMORY_TYPE type)
{
    switch (type) {
    case EfiGcdMemoryTypeSystemMemory:
    case EfiGcdMemoryTypeMoreReliable:
        return AXL_MEM_REGION_RAM;
    case EfiGcdMemoryTypeMemoryMappedIo:
        return AXL_MEM_REGION_MMIO;
    case EfiGcdMemoryTypeNonExistent:
        return AXL_MEM_REGION_UNMAPPED;
    default:
        /* Reserved, Persistent, Unaccepted, … */
        return AXL_MEM_REGION_RESERVED;
    }
}

// ---------------------------------------------------------------------------
// Firmware-map collection
// ---------------------------------------------------------------------------

// Allocate + fill an interval array from the EFI memory map. Returns the
// interval count via *out_n (0 on failure); caller frees *out_iv.
/* The two-call GetMemoryMap dance, in ONE place.
 *
 * Both consumers of the firmware map need it -- the classified region view
 * below and the raw snapshot at the end of this file -- and each of the two
 * calls is a raw firmware touchpoint the dogfood gate enumerates. A second
 * copy would double that count for no reason and give the two views separate
 * chances to drift on the slack, the stride or the error handling.
 *
 * On success returns the descriptor buffer (caller axl_free()s it) and sets
 * *out_size / *out_desc; returns NULL on any failure.
 */
static uint8_t *
fetch_efi_memory_map(
    size_t *out_size,
    size_t *out_desc
    )
{
    *out_size = 0;
    *out_desc = 0;

    size_t map_size = 0, map_key = 0, desc_size = 0;
    UINT32 desc_ver = 0;
    EFI_STATUS s = axl_bs()->GetMemoryMap(&map_size, NULL, &map_key,
                                          &desc_size, &desc_ver);
    if (s != EFI_BUFFER_TOO_SMALL || desc_size == 0) {
        return NULL;
    }
    /* Slack: allocating below perturbs the very map just measured, so the
       second call can legitimately need more room than the first reported. */
    map_size += desc_size * 8;
    uint8_t *map = axl_malloc(map_size);
    if (map == NULL) {
        return NULL;
    }
    s = axl_bs()->GetMemoryMap(&map_size, (EFI_MEMORY_DESCRIPTOR *)map,
                               &map_key, &desc_size, &desc_ver);
    if (EFI_ERROR(s)) {
        axl_free(map);
        return NULL;
    }
    *out_size = map_size;
    *out_desc = desc_size;
    return map;
}

/* The largest run of EfiConventionalMemory -- what is FREE, not what is RAM.
 *
 * Reuses fetch_efi_memory_map above rather than walking the firmware again:
 * the dogfood gate counts raw firmware touchpoints, and a second copy would
 * give the two walks separate chances to drift on slack or stride.
 *
 * NOT built on the classified region view next door, and that is the whole
 * reason this function exists. That view coalesces EfiLoaderData,
 * EfiBootServicesData and EfiConventionalMemory into AXL_MEM_REGION_RAM,
 * which is right for "may I touch this span" and useless for "is this span
 * free". Only the raw descriptor type distinguishes them.
 *
 * Descriptors are NOT coalesced here either. Two adjacent conventional runs
 * would be a single usable region, but the firmware map already merges what
 * it considers merge-able, and stitching neighbours would mean trusting our
 * arithmetic over its bookkeeping for a caller that must re-check the
 * allocation anyway.
 */
int
axl_mem_largest_free_run(
    uint64_t *base,
    size_t   *pages
    )
{
    size_t   map_size = 0;
    size_t   desc_size = 0;
    uint8_t *map;
    uint64_t best_base = 0;
    uint64_t best_pages = 0;

    if (base == NULL || pages == NULL) {
        return AXL_ERR;
    }

    map = fetch_efi_memory_map(&map_size, &desc_size);
    if (map == NULL) {
        return AXL_ERR;
    }

    for (size_t off = 0; off + desc_size <= map_size; off += desc_size) {
        const EFI_MEMORY_DESCRIPTOR *d =
            (const EFI_MEMORY_DESCRIPTOR *)(map + off);

        if (d->Type != EfiConventionalMemory) {
            continue;
        }
        if (d->NumberOfPages > best_pages) {
            best_pages = d->NumberOfPages;
            best_base  = d->PhysicalStart;
        }
    }

    axl_free(map);

    /* A machine with no free memory at all is a failure, not a zero-length
       success: every caller of this is about to allocate. */
    if (best_pages == 0) {
        return AXL_ERR;
    }

    *base  = best_base;
    *pages = (size_t)best_pages;
    return AXL_OK;
}

static MemIv *
collect_efi(size_t *out_n)
{
    *out_n = 0;
    size_t map_size = 0, desc_size = 0;
    uint8_t *map = fetch_efi_memory_map(&map_size, &desc_size);
    if (map == NULL) {
        return NULL;
    }
    size_t n = map_size / desc_size;
    MemIv *iv = axl_calloc(n ? n : 1, sizeof(*iv));
    if (iv == NULL) {
        axl_free(map);
        return NULL;
    }
    size_t k = 0;
    for (size_t off = 0; off + desc_size <= map_size; off += desc_size) {
        EFI_MEMORY_DESCRIPTOR *d = (EFI_MEMORY_DESCRIPTOR *)(map + off);
        if (d->NumberOfPages == 0) {
            continue;
        }
        iv[k].lo   = d->PhysicalStart;
        iv[k].hi   = d->PhysicalStart + d->NumberOfPages * 4096ULL;
        iv[k].type = classify_efi(d->Type);
        iv[k].attr = d->Attribute;
        k++;
    }
    axl_free(map);
    *out_n = k;
    return iv;
}

// Locate the DXE Services table (gDS) via the EFI configuration table, or NULL.
static DXE_SERVICES *
locate_dxe_services(void)
{
    for (size_t i = 0; i < axl_st()->NumberOfTableEntries; i++) {
        if (axl_efi_guid_equal(&axl_st()->ConfigurationTable[i].VendorGuid,
                           &gEfiDxeServicesTableGuid)) {
            return axl_st()->ConfigurationTable[i].VendorTable;
        }
    }
    return NULL;
}

// Allocate + fill an interval array from the GCD memory-space map. Returns
// NULL (and *out_n = 0) when the DXE Services table is unreachable.
static MemIv *
collect_gcd(size_t *out_n)
{
    *out_n = 0;
    DXE_SERVICES *ds = locate_dxe_services();
    if (ds == NULL || ds->GetMemorySpaceMap == NULL) {
        return NULL;
    }
    UINTN gn = 0;
    EFI_GCD_MEMORY_SPACE_DESCRIPTOR *gmap = NULL;
    if (EFI_ERROR(ds->GetMemorySpaceMap(&gn, &gmap)) || gmap == NULL) {
        return NULL;
    }
    MemIv *iv = axl_calloc(gn ? gn : 1, sizeof(*iv));
    if (iv == NULL) {
        axl_bs()->FreePool(gmap);  /* axl-pool-direct: GetMemorySpaceMap result */
        return NULL;
    }
    size_t k = 0;
    for (UINTN i = 0; i < gn; i++) {
        if (gmap[i].Length == 0) {
            continue;
        }
        iv[k].lo   = gmap[i].BaseAddress;
        iv[k].hi   = gmap[i].BaseAddress + gmap[i].Length;
        iv[k].type = classify_gcd(gmap[i].GcdMemoryType);
        iv[k].attr = gmap[i].Attributes;
        k++;
    }
    axl_bs()->FreePool(gmap);   /* firmware-allocated */  /* axl-pool-direct: GetMemorySpaceMap result */
    *out_n = k;
    return iv;
}

// ---------------------------------------------------------------------------
// Build
// ---------------------------------------------------------------------------

static int
cmp_u64(const void *a, const void *b)
{
    uint64_t x = *(const uint64_t *)a, y = *(const uint64_t *)b;
    return (x > y) - (x < y);
}

// Look up the type/attr covering address @p at: EFI takes precedence over GCD,
// else UNMAPPED.
static void
classify_at(uint64_t at, const MemIv *efi, size_t ne, const MemIv *gcd,
            size_t ng, AxlMemRegionType *type, uint64_t *attr)
{
    for (size_t i = 0; i < ne; i++) {
        if (at >= efi[i].lo && at < efi[i].hi) {
            *type = efi[i].type;
            *attr = efi[i].attr;
            return;
        }
    }
    for (size_t i = 0; i < ng; i++) {
        if (at >= gcd[i].lo && at < gcd[i].hi) {
            *type = gcd[i].type;
            *attr = gcd[i].attr;
            return;
        }
    }
    *type = AXL_MEM_REGION_UNMAPPED;
    *attr = 0;
}

// classify_at, plus the BIOS-window rule (see _axl_mem_region_merge).
static void
classify_interval(uint64_t at, const MemIv *efi, size_t ne, const MemIv *gcd,
                  size_t ng, bool bios_window, AxlMemRegionType *type,
                  uint64_t *attr)
{
    classify_at(at, efi, ne, gcd, ng, type, attr);
    if (bios_window && *type == AXL_MEM_REGION_UNMAPPED
        && at >= AXL_MEM_BIOS_WINDOW_LO && at < AXL_MEM_BIOS_WINDOW_HI) {
        *type = AXL_MEM_REGION_RESERVED;
    }
}

static void
region_cleanup(void *unused)
{
    (void)unused;
    axl_free(g_regions);
    g_regions = NULL;
    g_region_count = 0;
    g_built = false;
}

int
_axl_mem_region_merge(
    const MemIv    *efi,
    size_t          ne,
    const MemIv    *gcd,
    size_t          ng,
    bool            bios_window,
    AxlMemRegion  **out,
    size_t         *out_n)
{
    if (out == NULL || out_n == NULL) {
        return AXL_ERR;
    }
    /* Sorted boundary set from both maps, plus the BIOS window's edges when
       its rule applies, so the rule covers exactly that span. */
    size_t cap = (ne + ng) * 2 + 2;
    uint64_t *bnd = axl_malloc(cap * sizeof(*bnd));
    AxlMemRegion *reg = axl_calloc(cap, sizeof(*reg));
    if (bnd == NULL || reg == NULL) {
        axl_free(bnd);
        axl_free(reg);
        return AXL_ERR;
    }
    size_t nb = 0;
    for (size_t i = 0; i < ne; i++) { bnd[nb++] = efi[i].lo; bnd[nb++] = efi[i].hi; }
    for (size_t i = 0; i < ng; i++) { bnd[nb++] = gcd[i].lo; bnd[nb++] = gcd[i].hi; }
    if (bios_window) {
        bnd[nb++] = AXL_MEM_BIOS_WINDOW_LO;
        bnd[nb++] = AXL_MEM_BIOS_WINDOW_HI;
    }
    axl_qsort(bnd, nb, sizeof(*bnd), cmp_u64);

    /* Each elementary interval [bnd[k], bnd[k+1]) gets one classification;
       coalesce adjacent same-type runs. */
    size_t tn = 0;
    for (size_t k = 0; k + 1 < nb; k++) {
        uint64_t lo = bnd[k], hi = bnd[k + 1];
        if (hi <= lo) {
            continue;            /* duplicate boundary */
        }
        AxlMemRegionType type;
        uint64_t attr;
        classify_interval(lo, efi, ne, gcd, ng, bios_window, &type, &attr);
        if (tn > 0 && reg[tn - 1].type == type
            && (uint64_t)reg[tn - 1].base + reg[tn - 1].len == lo) {
            reg[tn - 1].len += (hi - lo);
        } else {
            reg[tn].base = (uintptr_t)lo;
            reg[tn].len  = hi - lo;
            reg[tn].type = type;
            reg[tn].attr = attr;
            tn++;
        }
    }
    axl_free(bnd);
    *out   = reg;
    *out_n = tn;
    return AXL_OK;
}

bool
_axl_mem_bios_window_usable(
    AxlMemPagePresentFn  present,
    void                *ctx)
{
    if (present == NULL) {
        return true;   /* no page-table view: nothing says it would fault */
    }
    for (uint64_t page = AXL_MEM_BIOS_WINDOW_LO; page < AXL_MEM_BIOS_WINDOW_HI;
         page += MEM_REGION_PAGE) {
        if (!present(page, ctx)) {
            return false;
        }
    }
    return true;
}

// EDK2's x86 CpuDxe answers a not-present page with EFI_MEMORY_RP and a page
// with no page-table entry with EFI_UNSUPPORTED; asked one page at a time, the
// mixed-attribute EFI_NO_MAPPING cannot arise.
bool
_axl_mem_page_present_by_attributes(
    uint64_t  page,
    void     *ma)
{
    EFI_MEMORY_ATTRIBUTE_PROTOCOL *p = ma;
    UINT64 attr = 0;
    EFI_STATUS st = axl_efi_call(p->GetMemoryAttributes, 4, p,
                                 (EFI_PHYSICAL_ADDRESS)page,
                                 (UINT64)MEM_REGION_PAGE, &attr);
    if (st == EFI_SUCCESS && (attr & EFI_MEMORY_RP) == 0) {
        return true;
    }
    /* log-level: which page and why is said only here */
    axl_debug("memory attributes: page 0x%llx not present (status 0x%llx, "
              "attributes 0x%llx)", (unsigned long long)page,
              (unsigned long long)st, (unsigned long long)attr);
    return false;
}

void *
_axl_mem_attribute_protocol(void)
{
    void *ma = NULL;
    if (axl_protocol_find_guid((const AxlGuid *)&EFI_MEMORY_ATTRIBUTE_PROTOCOL_GUID, &ma)
        != AXL_OK) {
        return NULL;
    }
    return ma;
}

bool
_axl_mem_bios_window_usable_here(void)
{
    void *ma = _axl_mem_attribute_protocol();
    if (ma == NULL) {
        return _axl_mem_bios_window_usable(NULL, NULL);
    }
    if (_axl_mem_bios_window_usable(_axl_mem_page_present_by_attributes, ma)) {
        return true;
    }
    /* log-level: the region map's only sign that the rule is off is a
       classification; the page and status are on the line before */
    axl_debug("bios window: a page is not present, so the rule is off and the "
              "firmware maps alone classify [0xE0000, 0x100000)");
    return false;
}

static int
build_regions(void)
{
    size_t ne = 0, ng = 0;
    MemIv *efi = collect_efi(&ne);
    if (efi == NULL) {
        return AXL_ERR;            /* the EFI map is the minimum we need */
    }
    MemIv *gcd = collect_gcd(&ng); /* may be NULL (EFI-map-only mode) */

    AxlMemRegion *out = NULL;
    size_t        tn  = 0;
    /* The rule only where the page tables let a read through (see
       _axl_mem_bios_window_usable): RESERVED over a not-present window would
       turn a refused read into a #PF. */
    bool bios_window = MEM_REGION_BIOS_WINDOW_RULE && _axl_mem_bios_window_usable_here();
    int rc = _axl_mem_region_merge(efi, ne, gcd, ng, bios_window, &out, &tn);
    axl_free(efi);
    axl_free(gcd);
    if (rc != AXL_OK) {
        return AXL_ERR;
    }

    axl_free(g_regions);
    g_regions = out;
    g_region_count = tn;
    g_built = true;
    if (!g_cleanup_armed) {
        axl_atexit(region_cleanup, NULL);
        g_cleanup_armed = true;
    }
    return AXL_OK;
}

// Ensure the cached map exists. Returns AXL_OK if usable.
static int
ensure_built(void)
{
    if (g_built) {
        return AXL_OK;
    }
    return build_regions();
}

// Index of the region containing phys, or -1.
static long
region_index_of(uint64_t phys)
{
    for (size_t i = 0; i < g_region_count; i++) {
        if (phys >= (uint64_t)g_regions[i].base
            && phys < (uint64_t)g_regions[i].base + g_regions[i].len) {
            return (long)i;
        }
    }
    return -1;
}

// ---------------------------------------------------------------------------
// Public: enumeration / classification
// ---------------------------------------------------------------------------

int
axl_mem_phys_region_count(size_t *out_count)
{
    if (out_count == NULL || ensure_built() != AXL_OK) {
        return AXL_ERR;
    }
    *out_count = g_region_count;
    return AXL_OK;
}

int
axl_mem_phys_region_get(size_t index, AxlMemRegion *out)
{
    if (out == NULL || ensure_built() != AXL_OK || index >= g_region_count) {
        return AXL_ERR;
    }
    *out = g_regions[index];
    return AXL_OK;
}

int
axl_mem_phys_region_at(uintptr_t phys, AxlMemRegion *out)
{
    if (out == NULL || ensure_built() != AXL_OK) {
        return AXL_ERR;
    }
    long i = region_index_of(phys);
    if (i >= 0) {
        *out = g_regions[(size_t)i];
        return AXL_OK;
    }
    /* Outside every described region — synthesize an UNMAPPED region with
       best-effort bounds (below the first region, or above the last). */
    out->type = AXL_MEM_REGION_UNMAPPED;
    out->attr = 0;
    if (g_region_count == 0 || phys < (uint64_t)g_regions[0].base) {
        out->base = 0;
        out->len  = (g_region_count == 0) ? UINT64_MAX : (uint64_t)g_regions[0].base;
    } else {
        uint64_t top = (uint64_t)g_regions[g_region_count - 1].base
                     + g_regions[g_region_count - 1].len;
        out->base = (uintptr_t)top;
        out->len  = UINT64_MAX - top;
    }
    return AXL_OK;
}

int
axl_mem_phys_region_refresh(void)
{
    g_built = false;   /* force rebuild; build_regions frees the old map */
    return build_regions();
}

// ---------------------------------------------------------------------------
// Public: policy
// ---------------------------------------------------------------------------

int
axl_mem_phys_get_policy(AxlMemAccessPolicy *out)
{
    if (out == NULL) {
        return AXL_ERR;
    }
    *out = g_policy;
    return AXL_OK;
}

int
axl_mem_phys_set_policy(const AxlMemAccessPolicy *policy)
{
    if (policy == NULL) {
        g_policy.readable_types = AXL_MEM_ACCESS_ALL_MAPPED;
        g_policy.writable_types = AXL_MEM_ACCESS_ALL_MAPPED;
    } else {
        g_policy = *policy;
    }
    return AXL_OK;
}

// ---------------------------------------------------------------------------
// Public: accessibility gate
// ---------------------------------------------------------------------------

bool
axl_mem_phys_is_accessible(uintptr_t phys, size_t len, bool want_write)
{
    if (len == 0 || ensure_built() != AXL_OK) {
        return false;
    }
    uint64_t end = (uint64_t)phys + len;
    if (end < (uint64_t)phys) {
        return false;            /* address-space overflow */
    }
    uint32_t mask = want_write ? g_policy.writable_types
                               : g_policy.readable_types;
    uint64_t cur = phys;
    while (cur < end) {
        long i = region_index_of(cur);
        if (i < 0) {
            return false;        /* a gap above the described space */
        }
        AxlMemRegion *r = &g_regions[(size_t)i];
        if (r->type == AXL_MEM_REGION_UNMAPPED) {
            return false;        /* never accessible — would fault */
        }
        if ((mask & (1u << r->type)) == 0) {
            return false;        /* denied by the current policy */
        }
        cur = (uint64_t)r->base + r->len;
    }
    return true;
}

// ---------------------------------------------------------------------------
// Public: bulk width-aware range read / write
// ---------------------------------------------------------------------------

static bool
range_args_ok(uintptr_t phys, size_t len, const void *buf, uint32_t w)
{
    if (buf == NULL || len == 0) {
        return false;
    }
    if (w != 1 && w != 2 && w != 4 && w != 8) {
        return false;
    }
    if ((phys % w) != 0 || (len % w) != 0) {
        return false;
    }
    return true;
}

int
axl_mem_phys_read_range(uintptr_t phys, size_t len, uint32_t access_width,
                        void *buf)
{
    if (!range_args_ok(phys, len, buf, access_width)
        || !axl_mem_phys_is_accessible(phys, len, false)) {
        return AXL_ERR;
    }
    uint8_t *p = buf;
    for (size_t off = 0; off < len; off += access_width) {
        union { uint8_t b[8]; uint16_t u16; uint32_t u32; uint64_t u64; } t;
        int rc;
        switch (access_width) {
        case 1:  rc = axl_mem_phys_read8 (phys + off, &t.b[0]); break;
        case 2:  rc = axl_mem_phys_read16(phys + off, &t.u16);  break;
        case 4:  rc = axl_mem_phys_read32(phys + off, &t.u32);  break;
        default: rc = axl_mem_phys_read64(phys + off, &t.u64);  break;
        }
        if (rc != AXL_OK) {
            return AXL_ERR;
        }
        axl_memcpy(p + off, t.b, access_width);
    }
    return AXL_OK;
}

int
axl_mem_phys_write_range(uintptr_t phys, size_t len, const void *buf,
                         uint32_t access_width)
{
    if (!range_args_ok(phys, len, buf, access_width)
        || !axl_mem_phys_is_accessible(phys, len, true)) {
        return AXL_ERR;
    }
    const uint8_t *p = buf;
    for (size_t off = 0; off < len; off += access_width) {
        union { uint8_t b[8]; uint16_t u16; uint32_t u32; uint64_t u64; } t;
        axl_memcpy(t.b, p + off, access_width);
        int rc;
        switch (access_width) {
        case 1:  rc = axl_mem_phys_write8 (phys + off, t.b[0]); break;
        case 2:  rc = axl_mem_phys_write16(phys + off, t.u16);  break;
        case 4:  rc = axl_mem_phys_write32(phys + off, t.u32);  break;
        default: rc = axl_mem_phys_write64(phys + off, t.u64);  break;
        }
        if (rc != AXL_OK) {
            return AXL_ERR;
        }
    }
    return AXL_OK;
}

// ===========================================================================
// I/O port space — region map + access (GCD I/O-space map; x86 access)
// ===========================================================================

static AxlIoRegion *g_io_regions;
static size_t       g_io_count;
static bool         g_io_built;
static bool         g_io_cleanup_armed;

typedef struct {
    uint64_t        lo;
    uint64_t        hi;
    AxlIoRegionType type;
} IoIv;

static AxlIoRegionType
classify_gcd_io(EFI_GCD_IO_TYPE type)
{
    switch (type) {
    case EfiGcdIoTypeIo:          return AXL_IO_REGION_IO;
    case EfiGcdIoTypeNonExistent: return AXL_IO_REGION_UNMAPPED;
    default:                      return AXL_IO_REGION_RESERVED;  /* Reserved */
    }
}

static int
cmp_ioiv(const void *a, const void *b)
{
    uint64_t x = ((const IoIv *)a)->lo, y = ((const IoIv *)b)->lo;
    return (x > y) - (x < y);
}

static void
io_region_cleanup(void *unused)
{
    (void)unused;
    axl_free(g_io_regions);
    g_io_regions = NULL;
    g_io_count = 0;
    g_io_built = false;
}

static int
build_io_regions(void)
{
    DXE_SERVICES *ds = locate_dxe_services();
    if (ds == NULL || ds->GetIoSpaceMap == NULL) {
        /* No GCD I/O map (e.g. AArch64): an empty map — every port reads back
           as UNMAPPED via region_at synthesis. */
        axl_free(g_io_regions);
        g_io_regions = NULL;
        g_io_count = 0;
        g_io_built = true;
        if (!g_io_cleanup_armed) {
            axl_atexit(io_region_cleanup, NULL);
            g_io_cleanup_armed = true;
        }
        return AXL_OK;
    }

    UINTN gn = 0;
    EFI_GCD_IO_SPACE_DESCRIPTOR *gmap = NULL;
    if (EFI_ERROR(ds->GetIoSpaceMap(&gn, &gmap))) {
        return AXL_ERR;
    }
    if (gmap == NULL) {
        gn = 0;   /* success with no descriptors: a legitimately empty space */
    }
    IoIv        *iv  = axl_calloc(gn ? gn : 1, sizeof(*iv));
    AxlIoRegion *out = axl_calloc(gn ? gn : 1, sizeof(*out));
    if (iv == NULL || out == NULL) {
        axl_free(iv);
        axl_free(out);
        if (gmap != NULL) {
            axl_bs()->FreePool(gmap);  /* axl-pool-direct: GetIoSpaceMap result */
        }
        return AXL_ERR;
    }
    size_t k = 0;
    for (UINTN i = 0; i < gn; i++) {
        if (gmap[i].Length == 0) {
            continue;
        }
        iv[k].lo   = gmap[i].BaseAddress;
        iv[k].hi   = gmap[i].BaseAddress + gmap[i].Length;
        iv[k].type = classify_gcd_io(gmap[i].GcdIoType);
        k++;
    }
    if (gmap != NULL) {
        axl_bs()->FreePool(gmap);  /* axl-pool-direct: GetIoSpaceMap result */
    }
    axl_qsort(iv, k, sizeof(*iv), cmp_ioiv);

    size_t tn = 0;
    for (size_t i = 0; i < k; i++) {
        if (tn > 0 && out[tn - 1].type == iv[i].type
            && (uint64_t)out[tn - 1].base + out[tn - 1].len == iv[i].lo) {
            out[tn - 1].len += (iv[i].hi - iv[i].lo);
        } else {
            out[tn].base = (uintptr_t)iv[i].lo;
            out[tn].len  = iv[i].hi - iv[i].lo;
            out[tn].type = iv[i].type;
            tn++;
        }
    }
    axl_free(iv);

    axl_free(g_io_regions);
    g_io_regions = out;
    g_io_count = tn;
    g_io_built = true;
    if (!g_io_cleanup_armed) {
        axl_atexit(io_region_cleanup, NULL);
        g_io_cleanup_armed = true;
    }
    return AXL_OK;
}

static int
ensure_io_built(void)
{
    return g_io_built ? AXL_OK : build_io_regions();
}

static long
io_region_index_of(uint64_t port)
{
    for (size_t i = 0; i < g_io_count; i++) {
        if (port >= (uint64_t)g_io_regions[i].base
            && port < (uint64_t)g_io_regions[i].base + g_io_regions[i].len) {
            return (long)i;
        }
    }
    return -1;
}

int
axl_io_region_count(size_t *out_count)
{
    if (out_count == NULL || ensure_io_built() != AXL_OK) {
        return AXL_ERR;
    }
    *out_count = g_io_count;
    return AXL_OK;
}

int
axl_io_region_get(size_t index, AxlIoRegion *out)
{
    if (out == NULL || ensure_io_built() != AXL_OK || index >= g_io_count) {
        return AXL_ERR;
    }
    *out = g_io_regions[index];
    return AXL_OK;
}

int
axl_io_region_at(uintptr_t port, AxlIoRegion *out)
{
    if (out == NULL || ensure_io_built() != AXL_OK) {
        return AXL_ERR;
    }
    long i = io_region_index_of(port);
    if (i >= 0) {
        *out = g_io_regions[(size_t)i];
        return AXL_OK;
    }
    out->type = AXL_IO_REGION_UNMAPPED;
    if (g_io_count == 0 || port < (uint64_t)g_io_regions[0].base) {
        out->base = 0;
        out->len  = (g_io_count == 0) ? UINT64_MAX : (uint64_t)g_io_regions[0].base;
    } else {
        uint64_t top = (uint64_t)g_io_regions[g_io_count - 1].base
                     + g_io_regions[g_io_count - 1].len;
        out->base = (uintptr_t)top;
        out->len  = UINT64_MAX - top;
    }
    return AXL_OK;
}

int
axl_io_region_refresh(void)
{
    g_io_built = false;
    return build_io_regions();
}

bool
axl_io_is_accessible(uintptr_t port, size_t len, bool want_write)
{
    (void)want_write;   /* same policy for read and write */
    if (len == 0 || ensure_io_built() != AXL_OK) {
        return false;
    }
    uint64_t end = (uint64_t)port + len;
    if (end < (uint64_t)port) {
        return false;
    }
    uint64_t cur = port;
    while (cur < end) {
        long i = io_region_index_of(cur);
        if (i < 0 || g_io_regions[(size_t)i].type != AXL_IO_REGION_IO) {
            return false;
        }
        cur = (uint64_t)g_io_regions[(size_t)i].base + g_io_regions[(size_t)i].len;
    }
    return true;
}

#if defined(__x86_64__) || defined(__i386__)

// x86 port-space ceiling: 0x0000–0xFFFF (16-bit ports).
#define IO_PORT_SPACE_TOP  0x10000ULL

static bool
io_range_args_ok(size_t len, const void *buf, uint32_t w)
{
    if (buf == NULL || len == 0) {
        return false;
    }
    if (w != 1 && w != 2 && w != 4) {   /* no 64-bit port I/O */
        return false;
    }
    return (len % w) == 0;
}

#endif /* x86 */

int
axl_io_read_range(uintptr_t port, size_t len, uint32_t access_width, void *buf)
{
#if defined(__x86_64__) || defined(__i386__)
    if (!io_range_args_ok(len, buf, access_width)
        || (uint64_t)port + len > IO_PORT_SPACE_TOP
        || !axl_io_is_accessible(port, len, false)) {
        return AXL_ERR;
    }
    uint8_t *p = buf;
    for (size_t off = 0; off < len; off += access_width) {
        uint16_t pt = (uint16_t)(port + off);
        union { uint8_t b[4]; uint16_t u16; uint32_t u32; } t;
        switch (access_width) {
        case 1:  t.b[0] = axl_io_port_read8(pt);  break;
        case 2:  t.u16  = axl_io_port_read16(pt); break;
        default: t.u32  = axl_io_port_read32(pt); break;
        }
        axl_memcpy(p + off, t.b, access_width);
    }
    return AXL_OK;
#else
    (void)port; (void)len; (void)buf; (void)access_width;
    return AXL_ERR;   /* port I/O is x86-only */
#endif
}

int
axl_io_write_range(uintptr_t port, size_t len, const void *buf,
                   uint32_t access_width)
{
#if defined(__x86_64__) || defined(__i386__)
    if (!io_range_args_ok(len, buf, access_width)
        || (uint64_t)port + len > IO_PORT_SPACE_TOP
        || !axl_io_is_accessible(port, len, true)) {
        return AXL_ERR;
    }
    const uint8_t *p = buf;
    for (size_t off = 0; off < len; off += access_width) {
        uint16_t pt = (uint16_t)(port + off);
        union { uint8_t b[4]; uint16_t u16; uint32_t u32; } t;
        axl_memcpy(t.b, p + off, access_width);
        switch (access_width) {
        case 1:  axl_io_port_write8(pt, t.b[0]);  break;
        case 2:  axl_io_port_write16(pt, t.u16);  break;
        default: axl_io_port_write32(pt, t.u32);  break;
        }
    }
    return AXL_OK;
#else
    (void)port; (void)len; (void)buf; (void)access_width;
    return AXL_ERR;
#endif
}

// ---------------------------------------------------------------------------
// Raw firmware memory map (uncoalesced, unclassified)
// ---------------------------------------------------------------------------

/* Spec order, indexed by EFI_MEMORY_TYPE. The strings are the UEFI
   enumerator minus its "Efi" prefix -- that spelling is what an EDK2
   oracle emits, and a consumer doing byte-parity against one has no
   latitude here. */
static const char * const g_efi_mem_type_names[] = {
    "ReservedMemoryType",       /*  0 */
    "LoaderCode",               /*  1 */
    "LoaderData",               /*  2 */
    "BootServicesCode",         /*  3 */
    "BootServicesData",         /*  4 */
    "RuntimeServicesCode",      /*  5 */
    "RuntimeServicesData",      /*  6 */
    "ConventionalMemory",       /*  7 */
    "UnusableMemory",           /*  8 */
    "ACPIReclaimMemory",        /*  9 */
    "ACPIMemoryNVS",            /* 10 */
    "MemoryMappedIO",           /* 11 */
    "MemoryMappedIOPortSpace",  /* 12 */
    "PalCode",                  /* 13 */
    "PersistentMemory",         /* 14 */
    "UnacceptedMemoryType",     /* 15 */
};

const char *
axl_memmap_type_name(
    uint32_t type
    )
{
    if (type < (sizeof(g_efi_mem_type_names) / sizeof(g_efi_mem_type_names[0]))) {
        return g_efi_mem_type_names[type];
    }
    /* Firmware may define OEM types from 0x70000000 and OS types from
       0x80000000. Naming them is not this function's business, but
       indexing the table with one would be a read off the end. */
    return "Unknown";
}

int
axl_memmap_snapshot(
    AxlMemMapEntry **entries,
    size_t          *count
    )
{
    if (entries != NULL) {
        *entries = NULL;
    }
    if (count != NULL) {
        *count = 0;
    }
    if (entries == NULL || count == NULL) {
        return AXL_INVALID;
    }

    size_t map_size = 0, desc_size = 0;
    uint8_t *map = fetch_efi_memory_map(&map_size, &desc_size);
    if (map == NULL) {
        return AXL_ERR;
    }

    size_t n = map_size / desc_size;
    if (n == 0) {
        axl_free(map);
        return AXL_ERR;          /* a machine with no memory map is a failure */
    }

    AxlMemMapEntry *out = axl_calloc(n, sizeof(*out));
    if (out == NULL) {
        axl_free(map);
        return AXL_NO_RESOURCES;
    }

    /* Stride by desc_size, never sizeof(EFI_MEMORY_DESCRIPTOR): the
       firmware is free to report a LARGER descriptor than this build's
       struct, and indexing as an array would then walk misaligned.
       Zero-page descriptors are kept -- this is the raw map, and
       dropping entries would change the count a consumer compares
       against an oracle. */
    for (size_t i = 0; i < n; i++) {
        EFI_MEMORY_DESCRIPTOR *d =
            (EFI_MEMORY_DESCRIPTOR *)(map + i * desc_size);
        out[i].type            = (uint32_t)d->Type;
        out[i].physical_start  = d->PhysicalStart;
        out[i].number_of_pages = d->NumberOfPages;
        out[i].attribute       = d->Attribute;
    }

    axl_free(map);
    *entries = out;
    *count   = n;
    return AXL_OK;
}
