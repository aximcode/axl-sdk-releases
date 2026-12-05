/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-pci-cap.c
    PCI capability walking — legacy capability-list at offset 0x34
    and the PCIe extended capability list at offset 0x100 — plus the
    capability-ID name lookup tables and the VPD reader (which walks
    the legacy cap list to find the VPD capability and then reads
    via its address/data window).

    Split out of axl-pci.c per docs/Style-Cleanup-Plan.md Pass C.
    Self-contained: owns the pci_cap_table / pci_ext_cap_table name
    tables and the VPD-protocol macros. Consumes axl_pci_read* /
    write* via the public <axl/axl-pci.h>.
**/

#include "../backend/axl-backend.h"
#include "axl-pci-internal.h"
#include <axl/axl-log.h>
#include <axl/axl-mem.h>
#include <axl/axl-str.h>

AXL_LOG_DOMAIN("pci");

// ---------------------------------------------------------------------------
// Capability ID -> name (legacy + PCIe extended)
// Tables sourced from the PCI Local Bus Spec and PCIe Base Spec
// capability-ID assignments. Linear search — tables are small and
// the lookup is human-facing print only.
// ---------------------------------------------------------------------------

typedef struct {
    uint8_t      id;
    const char  *name;
} PciCapEntry;

typedef struct {
    uint16_t     id;
    const char  *name;
} PciExtCapEntry;

static const PciCapEntry pci_cap_table[] = {
    { 0x01, "Power Management" },
    { 0x02, "AGP" },
    { 0x03, "Vital Product Data" },
    { 0x04, "Slot Identification" },
    { 0x05, "MSI" },
    { 0x06, "CompactPCI Hot Swap" },
    { 0x07, "PCI-X" },
    { 0x08, "HyperTransport" },
    { 0x09, "Vendor-Specific" },
    { 0x0A, "Debug Port" },
    { 0x0B, "CompactPCI Central Resource Control" },
    { 0x0C, "PCI Hot-Plug" },
    { 0x0D, "PCI Bridge Subsystem Vendor ID" },
    { 0x0E, "AGP 8x" },
    { 0x0F, "Secure Device" },
    { 0x10, "PCI Express" },
    { 0x11, "MSI-X" },
    { 0x12, "SATA Data/Index Configuration" },
    { 0x13, "Advanced Features" },
    { 0x14, "Enhanced Allocation" },
    { 0x15, "Flattening Portal Bridge" },
};

static const PciExtCapEntry pci_ext_cap_table[] = {
    { 0x0001, "Advanced Error Reporting" },
    { 0x0002, "Virtual Channel" },
    { 0x0003, "Device Serial Number" },
    { 0x0004, "Power Budgeting" },
    { 0x0005, "Root Complex Link Declaration" },
    { 0x0006, "Root Complex Internal Link Control" },
    { 0x0007, "Root Complex Event Collector Endpoint Association" },
    { 0x0008, "Multi-Function Virtual Channel" },
    { 0x0009, "Virtual Channel (MFVC)" },
    { 0x000A, "Root Complex Register Block" },
    { 0x000B, "Vendor-Specific Extended" },
    { 0x000C, "Configuration Access Correlation" },
    { 0x000D, "Access Control Services" },
    { 0x000E, "Alternative Routing-ID Interpretation" },
    { 0x000F, "Address Translation Services" },
    { 0x0010, "Single Root I/O Virtualization" },
    { 0x0011, "Multi Root I/O Virtualization" },
    { 0x0012, "Multicast" },
    { 0x0013, "Page Request Interface" },
    { 0x0014, "Reserved for AMD" },
    { 0x0015, "Resizable BAR" },
    { 0x0016, "Dynamic Power Allocation" },
    { 0x0017, "TPH Requester" },
    { 0x0018, "Latency Tolerance Reporting" },
    { 0x0019, "Secondary PCI Express" },
    { 0x001A, "Protocol Multiplexing" },
    { 0x001B, "Process Address Space ID" },
    { 0x001C, "LN Requester" },
    { 0x001D, "Downstream Port Containment" },
    { 0x001E, "L1 PM Substates" },
    { 0x001F, "Precision Time Measurement" },
    { 0x0020, "PCI Express over M-PHY" },
    { 0x0021, "FRS Queueing" },
    { 0x0022, "Readiness Time Reporting" },
    { 0x0023, "Designated Vendor-Specific" },
    { 0x0024, "VF Resizable BAR" },
    { 0x0025, "Data Link Feature" },
    { 0x0026, "Physical Layer 16.0 GT/s" },
    { 0x0027, "Lane Margining at the Receiver" },
    { 0x0028, "Hierarchy ID" },
    { 0x0029, "Native PCIe Enclosure Management" },
    { 0x002A, "Physical Layer 32.0 GT/s" },
    { 0x002B, "Alternate Protocol" },
    { 0x002C, "System Firmware Intermediary" },
    { 0x002D, "Shadow Functions" },
    { 0x002E, "Data Object Exchange" },
    { 0x002F, "Device 3" },
    { 0x0030, "Integrity and Data Encryption" },
};

const char *
axl_pci_cap_id_str(uint8_t cap_id)
{
    for (size_t i = 0; i < sizeof(pci_cap_table) / sizeof(pci_cap_table[0]); i++) {
        if (pci_cap_table[i].id == cap_id) {
            return pci_cap_table[i].name;
        }
    }
    return "<unknown>";
}

const char *
axl_pci_ext_cap_id_str(uint16_t cap_id)
{
    for (size_t i = 0; i < sizeof(pci_ext_cap_table) / sizeof(pci_ext_cap_table[0]); i++) {
        if (pci_ext_cap_table[i].id == cap_id) {
            return pci_ext_cap_table[i].name;
        }
    }
    return "<unknown>";
}

// ---------------------------------------------------------------------------
// Capability walk (legacy)
// ---------------------------------------------------------------------------

/* One step of the legacy capability walk. AXL_OK with the next
   capability; AXL_NOT_FOUND at the end of the chain (or no chain, or an
   absent function); AXL_IO_ERROR when a config read fails -- the
   distinction axl_pci_cap_next folds away and the VPD lookup needs. */
static int
cap_step(
    AxlPciAddr  addr,
    uint16_t    prev_off,
    uint16_t   *out_off,
    uint16_t   *out_id
    )
{
    uint16_t next;
    if (prev_off == 0) {
        /* Absent-function check at walk entry. ECAM reads to a
           nonexistent BDF return all-1s; without this guard the
           status register reads as 0xFFFF (cap-list bit set), the
           cap pointer reads as 0xFC, and the cap header at 0xFC
           reads as 0xFFFF whose `next` byte is 0xFF — the iter
           then re-reads the same offset forever. Surfaced on aa64
           QEMU virt where 0:1f.0 doesn't exist. */
        uint16_t vid;
        if (axl_pci_read_config_16(addr, PCI_VENDOR_ID_OFFSET, &vid) != 0) {
            return AXL_IO_ERROR;
        }
        if (vid == 0xFFFF) {
            return AXL_NOT_FOUND;
        }
        uint16_t status;
        if (axl_pci_read_config_16(addr, PCI_STATUS_OFFSET, &status) != 0) {
            return AXL_IO_ERROR;
        }
        if ((status & PCI_STATUS_CAP_LIST) == 0) {
            return AXL_NOT_FOUND;
        }
        uint8_t cap_ptr;
        if (axl_pci_read_config_8(addr, PCI_CAP_PTR_OFFSET, &cap_ptr) != AXL_OK) {
            return AXL_IO_ERROR;
        }
        next = (uint16_t)(cap_ptr & 0xFC);
    } else {
        uint8_t np;
        if (axl_pci_read_config_8(addr, (uint16_t)(prev_off + 1), &np) != AXL_OK) {
            return AXL_IO_ERROR;
        }
        next = (uint16_t)(np & 0xFC);
    }

    /* End of chain on 0; per PCI spec valid cap pointers live in
       0x40..0xFC, so anything outside that range terminates the
       walk too — guards against malformed chains that would
       otherwise loop (e.g. a cap whose `next` points back into the
       header). */
    if (next < 0x40 || next > 0xFC) {
        return AXL_NOT_FOUND;
    }
    /* Self-loop guard ONLY — NOT a monotonic guard. PCI/PCIe cap lists are
       not required to ascend, and real hardware routinely chains DOWNWARD
       (e.g. a QEMU pcie-root-port: 0x54 PCI-Express -> 0x48 subsystem-IDs;
       a virtio endpoint: 0xDC MSI-X -> ... -> 0x40 PCI-Express). So allow
       next < prev_off. Reject only next == prev_off: a pointer to the
       current offset is the all-1s self-loop an absent device returns
       (next == prev_off == 0xFC) and the one shape that would spin the
       iter. Multi-hop cycles are the caller's iteration-bound concern —
       this step is stateless. */
    if (next == prev_off) {
        return AXL_NOT_FOUND;
    }
    uint8_t cap_id;
    if (axl_pci_read_config_8(addr, next, &cap_id) != AXL_OK) {
        return AXL_IO_ERROR;
    }
    *out_off = next;
    *out_id  = cap_id;
    return AXL_OK;
}

int
axl_pci_cap_next(
    AxlPciAddr  addr,
    uint16_t    prev_off,
    uint16_t   *out_off,
    uint16_t   *out_id
    )
{
    if (out_off == NULL || out_id == NULL || axl_pci_config_ready() != 0) {
        return AXL_ERR;
    }
    return cap_step(addr, prev_off, out_off, out_id) == AXL_OK ? AXL_OK : AXL_ERR;
}

// ---------------------------------------------------------------------------
// Extended capability walk (PCIe)
// ---------------------------------------------------------------------------

int
axl_pci_ext_cap_next(
    AxlPciAddr  addr,
    uint16_t    prev_off,
    uint16_t   *out_off,
    uint16_t   *out_id
    )
{
    if (out_off == NULL || out_id == NULL || axl_pci_config_ready() != 0) {
        return AXL_ERR;
    }

    uint16_t off = (prev_off == 0) ? PCIE_FIRST_EXT_CAP : 0;

    if (prev_off != 0) {
        uint32_t hdr;
        if (axl_pci_read_config_32(addr, prev_off, &hdr) != 0) {
            return AXL_ERR;
        }
        off = (uint16_t)((hdr >> 20) & 0xFFFu);
    }
    if (off == 0) {
        return AXL_ERR;
    }
    /* Like the legacy-cap walk, ext-cap lists may chain DOWNWARD, so do
       NOT require monotonic offsets. Two terminations only:
         - out of range: valid ext-cap offsets live in 0x100..0xFFC, so
           anything outside ends the walk (covers the absent-device all-1s
           next = 0xFFF; cap_id == PCIE_EXT_CAP_END below is a backstop);
         - self-loop: next == current offset would spin the iter.
       Multi-hop cycles remain the caller's iteration-bound concern. */
    if (off < PCIE_FIRST_EXT_CAP || off > 0xFFCu) {
        return AXL_ERR;
    }
    if (off == prev_off) {
        return AXL_ERR;
    }

    uint32_t hdr;
    if (axl_pci_read_config_32(addr, off, &hdr) != 0) {
        return AXL_ERR;
    }
    uint16_t cap_id = (uint16_t)(hdr & 0xFFFFu);
    if (cap_id == PCIE_EXT_CAP_END || cap_id == 0) {
        return AXL_ERR;
    }
    *out_off = off;
    *out_id  = cap_id;
    return AXL_OK;
}

// ---------------------------------------------------------------------------
// VPD reader
// ---------------------------------------------------------------------------

#define PCI_CAP_ID_VPD     0x03
#define VPD_ADDR_OFFSET    0x02   /* relative to cap base */
#define VPD_DATA_OFFSET    0x04
#define VPD_F_BIT          0x8000u
#define VPD_ADDR_MASK      0x7FFCu  /* dword address bits of the address register */

#define VPD_TAG_ID_STRING  0x82
#define VPD_TAG_RO         0x90
#define VPD_TAG_RW         0x91
#define VPD_TAG_END        0x78

/* A legacy capability list holds at most 48 capabilities (0x40..0xFC in
   4-byte steps); a longer walk is a cycle. */
#define PCI_CAP_MAX_HOPS   48

/* Locate the VPD capability. AXL_OK, AXL_UNSUPPORTED (absent function,
   no list, no 0x03 in it) or AXL_IO_ERROR (a config read failed). */
static int
vpd_find_cap(
    AxlPciAddr  addr,
    uint16_t   *out_cap_off
    )
{
    uint16_t off = 0;
    uint16_t id;
    for (int hop = 0; hop < PCI_CAP_MAX_HOPS; hop++) {
        int rc = cap_step(addr, off, &off, &id);
        if (rc == AXL_IO_ERROR) {
            return AXL_IO_ERROR;
        }
        if (rc != AXL_OK) {
            return AXL_UNSUPPORTED;
        }
        if (id == PCI_CAP_ID_VPD) {
            *out_cap_off = off;
            return AXL_OK;
        }
    }
    return AXL_UNSUPPORTED;
}

/* Read the VPD dword at @vpd_addr (dword-aligned): write the address
   with F clear, read the flag at once and then up to
   AXL_PCI_VPD_POLL_COUNT more times AXL_PCI_VPD_POLL_INTERVAL_US apart,
   then read the data register. AXL_OK, AXL_TIMEOUT or AXL_IO_ERROR. */
static int
vpd_read_dword(
    AxlPciAddr  addr,
    uint16_t    cap_off,
    uint16_t    vpd_addr,
    uint32_t   *out
    )
{
    uint16_t addr_reg = (uint16_t)(cap_off + VPD_ADDR_OFFSET);
    uint16_t data_reg = (uint16_t)(cap_off + VPD_DATA_OFFSET);

    if (axl_pci_write_config_16(addr, addr_reg, (uint16_t)(vpd_addr & VPD_ADDR_MASK)) != 0) {
        return AXL_IO_ERROR;
    }
    for (uint32_t poll = 0; ; poll++) {
        uint16_t status;
        if (axl_pci_read_config_16(addr, addr_reg, &status) != 0) {
            return AXL_IO_ERROR;
        }
        if (status & VPD_F_BIT) {
            break;
        }
        if (poll == AXL_PCI_VPD_POLL_COUNT) {
            return AXL_TIMEOUT;
        }
        /* A busy wait: axl_usleep rounds up to a whole timer tick
           (1-10 ms), which would turn the 310 ms budget into seconds. */
        axl_backend_stall(AXL_PCI_VPD_POLL_INTERVAL_US);
    }
    return axl_pci_read_config_32(addr, data_reg, out) == 0 ? AXL_OK : AXL_IO_ERROR;
}

/* Copy VPD bytes [start, start + len) into @buf through the covering
   dwords. The caller has checked the range lies inside the VPD space.
   *got counts the bytes copied, which are only ever those of dwords
   that completed. Byte n of a dword is bits 8n+7:8n of the data
   register, whatever the host's byte order. */
static int
vpd_read_span(
    AxlPciAddr  addr,
    uint16_t    cap_off,
    size_t      start,
    uint8_t    *buf,
    size_t      len,
    size_t     *got
    )
{
    *got = 0;
    while (*got < len) {
        size_t   a = start + *got;
        uint32_t word;
        int rc = vpd_read_dword(addr, cap_off, (uint16_t)(a & ~(size_t)3), &word);
        if (rc != AXL_OK) {
            return rc;
        }
        for (size_t b = a & 3; b < 4 && *got < len; b++) {
            buf[(*got)++] = (uint8_t)(word >> (8 * b));
        }
    }
    return AXL_OK;
}

/* vpd_read_span for the tag walkers: 0, or -1 on any failure or on a
   range that leaves the VPD space (malformed VPD). */
static int
vpd_read_bytes(
    AxlPciAddr  addr,
    uint16_t    cap_off,
    size_t      start,
    uint8_t    *buf,
    size_t      len
    )
{
    size_t got;
    if (start > AXL_PCI_VPD_SIZE || len > AXL_PCI_VPD_SIZE - start) {
        return -1;
    }
    return vpd_read_span(addr, cap_off, start, buf, len, &got) == AXL_OK ? 0 : -1;
}

/* A function address the config accessors can take: dev 0..31, func 0..7. */
static bool
vpd_addr_valid(
    AxlPciAddr  addr
    )
{
    return addr.dev <= 31 && addr.func <= 7;
}

int
axl_pci_vpd_read_raw(
    AxlPciAddr   addr,
    size_t       offset,
    void        *buf,
    size_t       len,
    size_t      *out_got
    )
{
    if (out_got == NULL) {
        return AXL_INVALID;
    }
    *out_got = 0;
    if ((buf == NULL && len > 0) || !vpd_addr_valid(addr)
        || offset > AXL_PCI_VPD_SIZE || len > AXL_PCI_VPD_SIZE - offset)
    {
        return AXL_INVALID;
    }
    uint16_t cap_off;
    int rc = vpd_find_cap(addr, &cap_off);
    if (rc != AXL_OK) {
        return rc;
    }
    return vpd_read_span(addr, cap_off, offset, (uint8_t *)buf, len, out_got);
}

int
axl_pci_vpd_ident(
    AxlPciAddr   addr,
    char        *buf,
    size_t       buflen,
    size_t      *out_len
    )
{
    if (out_len != NULL) {
        *out_len = 0;
    }
    if (buf != NULL && buflen > 0) {
        buf[0] = '\0';
    }
    if (out_len == NULL || (buf == NULL && buflen > 0) || !vpd_addr_valid(addr)) {
        return AXL_INVALID;
    }
    uint16_t cap_off;
    int rc = vpd_find_cap(addr, &cap_off);
    if (rc != AXL_OK) {
        return rc;
    }

    /* Each step reads a large-resource header (tag + 16-bit length) and
       moves past the resource, so the walk ends within the 32 KiB
       space. Only VPD-R and VPD-W are stepped over; anything else --
       End, a small tag, blank 0x00/0xFF -- ends it. */
    size_t off = 0;
    while (off + 3 <= AXL_PCI_VPD_SIZE) {
        uint8_t hdr[3];
        size_t  got;
        rc = vpd_read_span(addr, cap_off, off, hdr, sizeof(hdr), &got);
        if (rc != AXL_OK) {
            return rc;
        }
        uint8_t tag = hdr[0];
        if (tag != VPD_TAG_ID_STRING && tag != VPD_TAG_RO && tag != VPD_TAG_RW) {
            return AXL_NOT_FOUND;
        }
        size_t data = off + 3;
        size_t len  = (size_t)hdr[1] | ((size_t)hdr[2] << 8);
        if (len > AXL_PCI_VPD_SIZE - data) {
            return AXL_NOT_FOUND;
        }
        if (tag == VPD_TAG_ID_STRING) {
            size_t n = (buflen > 0) ? (len < buflen - 1 ? len : buflen - 1) : 0;
            rc = vpd_read_span(addr, cap_off, data, (uint8_t *)buf, n, &got);
            if (rc != AXL_OK) {
                if (buflen > 0) {
                    buf[0] = '\0';
                }
                return rc;
            }
            if (buflen > 0) {
                buf[n] = '\0';
            }
            *out_len = len;
            return AXL_OK;
        }
        off = data + len;
    }
    return AXL_NOT_FOUND;
}

/* Inner VPD walker — produces every keyword and dispatches to a
   callback. Used by both axl_pci_vpd_iter (the public iter) and
   axl_pci_vpd_read (which uses a "stop on match" callback).

   Returns 0 if the walk completed without the callback stopping it,
   the callback's first non-zero return if it stopped early, or
   -1 on bus error / malformed VPD. */
typedef int (*VpdWalkCb)(const char keyword[2],
                         const uint8_t *data, size_t len, void *ctx);

static int
vpd_walk(AxlPciAddr addr, VpdWalkCb cb, void *ctx)
{
    if (cb == NULL) {
        return -1;
    }

    uint16_t cap_off;
    if (vpd_find_cap(addr, &cap_off) != AXL_OK) {
        return -1;
    }

    /* Walk VPD resource tags starting at offset 0. Every read is
       bounds-checked against the 32 KiB VPD space, so malformed VPD
       that never emits the End tag ends the walk there. */
    size_t off = 0;

    while (off < AXL_PCI_VPD_SIZE) {
        uint8_t tag;
        if (vpd_read_bytes(addr, cap_off, off, &tag, 1) != 0) {
            return -1;
        }
        off++;

        if (tag == VPD_TAG_END) {
            return 0;
        }

        /* Large resource tags (high bit set) carry a 16-bit length
           in the next two bytes; small tags carry their length in
           the bottom 3 bits and a 4-bit name in bits 6:3. The
           comparison below uses large-tag constants
           (VPD_TAG_RO=0x90, VPD_TAG_RW=0x91), so small-tag entries
           are correctly ignored — RO/RW are large-tag-only. */
        size_t len;
        if (tag & 0x80) {
            uint8_t lenbuf[2];
            if (vpd_read_bytes(addr, cap_off, off, lenbuf, 2) != 0) {
                return -1;
            }
            off += 2;
            len = (size_t)lenbuf[0] | ((size_t)lenbuf[1] << 8);
        } else {
            len = (size_t)(tag & 0x07);
            tag &= 0xF8;
        }

        if (tag != VPD_TAG_RO && tag != VPD_TAG_RW) {
            /* Skip the Identifier String (axl_pci_vpd_ident reads it)
               and any unknown tags. */
            off += len;
            continue;
        }

        /* RO/RW resource: walk keyword entries within. */
        size_t inner_end = off + len;
        if (inner_end > AXL_PCI_VPD_SIZE) {
            return -1;
        }
        while (off < inner_end) {
            uint8_t ent[3];
            if (vpd_read_bytes(addr, cap_off, off, ent, 3) != 0) {
                return -1;
            }
            size_t  kdata = off + 3;
            uint8_t klen  = ent[2];
            size_t  next  = kdata + klen;

            /* A malformed entry whose length spills past the
               resource's end is treated as fatal — there's no
               clean re-sync to the next tag. */
            if (next > inner_end) {
                return -1;
            }

            /* VPD keyword data length is 1 byte, so klen <= 255 —
               this stack buffer is always sufficient. */
            uint8_t kbuf[256];
            if (klen > 0 &&
                vpd_read_bytes(addr, cap_off, kdata, kbuf, klen) != 0)
            {
                return -1;
            }
            int rc = cb((const char *)ent, kbuf, klen, ctx);
            if (rc != 0) {
                return rc;
            }
            off = next;
        }
    }
    /* Ran off the VPD space without seeing END — treat as malformed. */
    return -1;
}

/* Context + callback for axl_pci_vpd_read's "find one keyword" mode. */
typedef struct {
    const char *want;       /* 2-char keyword the caller asked for */
    uint8_t    *buf;        /* destination */
    size_t      buflen;     /* destination capacity */
    size_t     *out_len;    /* receives actual on-device length */
    bool        found;
} VpdFindOneCtx;

static int
vpd_find_one_cb(const char keyword[2],
                const uint8_t *data, size_t len, void *vctx)
{
    VpdFindOneCtx *c = (VpdFindOneCtx *)vctx;
    if (axl_memcmp(keyword, c->want, 2) != 0) {
        return 0;
    }
    *c->out_len = len;
    size_t to_copy = (len < c->buflen) ? len : c->buflen;
    if (to_copy > 0) {
        axl_memcpy(c->buf, data, to_copy);
    }
    c->found = true;
    return 1;  /* stop walk */
}

int
axl_pci_vpd_read(
    AxlPciAddr   addr,
    const char   keyword[2],
    uint8_t     *buf,
    size_t       buflen,
    size_t      *out_len
    )
{
    if (keyword == NULL || out_len == NULL) {
        return AXL_ERR;
    }
    *out_len = 0;

    VpdFindOneCtx ctx = {
        .want    = keyword,
        .buf     = buf,
        .buflen  = buflen,
        .out_len = out_len,
        .found   = false,
    };
    int rc = vpd_walk(addr, vpd_find_one_cb, &ctx);
    if (rc < 0) {
        /* bus error or malformed VPD */
        return AXL_ERR;
    }
    return ctx.found ? AXL_OK : AXL_ERR;
}

int
axl_pci_vpd_iter(
    AxlPciAddr   addr,
    int        (*cb)(const char keyword[2],
                     const uint8_t *data, size_t len, void *ctx),
    void        *ctx
    )
{
    if (cb == NULL) {
        return AXL_ERR;
    }
    return vpd_walk(addr, cb, ctx);
}
