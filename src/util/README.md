System operations, environment variables, time, NVRAM storage,
boot-option management, x86 I/O port access, driver lifecycle, hex
dump, configuration framework (including command-line parsing), and
path manipulation.

Headers:

- `<axl/axl-sys.h>` — System operations (reset, GUID, device map refresh)
- `<axl/axl-env.h>` — Environment variables and working directory
- `<axl/axl-time.h>` — Wall-clock time (read + set the RTC), the RTC wake alarm, and monotonic timestamps
- `<axl/axl-nvstore.h>` — Portable NVRAM key-value storage
- `<axl/axl-var.h>` — Unscoped UEFI variable inspection (read-only, every vendor GUID)
- `<axl/axl-boot.h>` — Boot-option management (Boot####/BootOrder/BootNext/BootCurrent)
- `<axl/axl-io-port.h>` — x86 I/O port access (`in`/`out`)
- `<axl/axl-driver.h>` — Driver binding and lifecycle
- `<axl/axl-driver-deps.h>` — Transitive driver-dependency resolution over a JSON5 sidecar
- `<axl/axl-image.h>` — Executable-image lifecycle (load/start/unload)
- `<axl/axl-mem-phys.h>` — Physical-memory map/unmap + one-shot read/write
- `<axl/axl-watchdog.h>` — Boot-services watchdog control
- `<axl/axl-rng.h>` — Cryptographic random bytes
- `<axl/axl-diag.h>` — Tool diagnostic helpers (`-v` output)
- `<axl/axl-hexdump.h>` — Hex/ASCII dump formatting
- `<axl/axl-config.h>` — Unified configuration + command-line parsing
- `<axl/axl-path.h>` — Path manipulation
- `<axl/axl-shell.h>` — Launch the UEFI Shell, run lines through it, and ask what it runs for a name

The event/cancellable/wait primitives previously listed here now
live in [`src/event/`](https://github.com/aximcode/axl-sdk-releases/blob/main/src/event) — see
[`src/event/README.md`](https://github.com/aximcode/axl-sdk-releases/blob/main/src/event/README.md).

## System Utilities

### GUIDs

UEFI identifies protocols, variables, and services by 128-bit GUIDs.
AXL provides `AxlGuid` (standard C types, no UEFI headers needed)
and the `AXL_GUID` macro for initialization:

```c
AxlGuid my_guid = AXL_GUID(0x12345678, 0xabcd, 0xef01,
    0x23, 0x45, 0x67, 0x89, 0xab, 0xcd, 0xef, 0x01);

if (axl_guid_equal(&a, &b)) {
    // GUIDs are equal
}
```

`axl_guid_equal(&a, &b)` is the readable equality test; `axl_guid_cmp(&a,
&b)` is its strcmp-style counterpart (0 if equal, negative/positive for a
stable byte-lexicographic ordering) for keying sorted containers.

### Firmware timer resolution

UEFI fires every timer event, and wakes a halted CPU, only on the
firmware's periodic tick -- 10 ms on EDK2. A 1 ms loop timer therefore
fires every 10 ms, and a network poll answers no sooner. To react faster,
raise the tick for as long as you need it, the way Windows'
`timeBeginPeriod` raises the system timer resolution:

```c
AxlTimerResolutionId id;
uint32_t granted;
if (axl_timer_resolution_begin(1000, &id, &granted) == AXL_OK) {
    /* ... latency-sensitive work: the firmware ticks every `granted` us ... */
    axl_timer_resolution_end(id);
}
```

The tick is firmware-global, so the requests are shared by every AXL image
on the machine: it runs at the finest active request and goes back to the
period found once the last ends. Requests are released when their image
exits or unloads, and those of an image that died without releasing them
are dropped at the next begin or end. A faster tick costs CPU everywhere
(~0.1 core at 1 ms on an idle QEMU guest, against ~0.013 at 10 ms), so
hold it only while something needs it. `axl_timer_period_us()` reports the
tick in force.

The other direction is for a machine you know is idle:
`axl_timer_resolution_relax(50000, &id, &granted)` lets the tick SLOW to
50 ms while no image holds a begin, and gives way to any begin the moment
one is made. Every tick costs CPU whether anything needs it or not -- on an
idle QEMU guest OVMF's timer interrupt, its USB, network and serial polls
all run once per tick -- so a relaxed tick cuts an idle machine's cost in
proportion (an idle x64 test-pool guest: 1,777 to 498 VM exits a second,
1.7% to 0.5% of a host core). Everything that waits slows with it, so end
the relax before work that needs timer resolution, not after.

### Firmware Globals

After `AXL_APP` or `axl_driver_init`, these globals are available
(typed when `<uefi/axl-uefi.h>` is included):

- `gST` — System Table (`EFI_SYSTEM_TABLE *`)
- `gBS` — Boot Services (`EFI_BOOT_SERVICES *`)
- `gRT` — Runtime Services (`EFI_RUNTIME_SERVICES *`)
- `gImageHandle` — handle of the running application or driver

### NVRAM Variables

Portable key-value storage backed by firmware variables, organized
by namespace. Built-in namespaces are `"global"` (spec UEFI Global
Variable GUID, e.g. SecureBoot, BootOrder, Boot####) and `"app"`
(per-app GUID for application settings).

```c
// Read
uint8_t secure_boot;
size_t sz = sizeof(secure_boot);
if (axl_nvstore_get("global", "SecureBoot", &secure_boot, &sz) == 0) {
    axl_printf("SecureBoot: %s\n", secure_boot ? "on" : "off");
}

// Write
axl_nvstore_set("app", "last-run", timestamp, timestamp_len,
                AXL_NV_PERSISTENT | AXL_NV_BOOT);
```

For variable-length values (NV strings, OEM blobs of unknown size),
`axl_nvstore_get_alloc` does the probe-allocate-read dance for you
and hands back a heap buffer the caller frees with `axl_free`. The
buffer is allocated `needed + 1` bytes with the trailing byte zeroed,
so a string-shaped variable can be dereferenced as NUL-terminated
even if the wire payload omitted the NUL:

```c
void   *buf;
size_t  sz;
if (axl_nvstore_get_alloc("global", "PlatformLang", &buf, &sz) == 0) {
    axl_printf("PlatformLang = '%s' (%zu bytes)\n", (char *)buf, sz);
    axl_free(buf);
}
```

`get_alloc` returns -1 for missing variables (and for backends that
allow 0-byte values, succeeds with `sz == 0` and a 1-byte NUL
allocation; UEFI's `SetVariable(size=0)` means "delete" so the
empty path doesn't surface there).

### AxlNvStore vs AxlVar — which one you want

These look adjacent and are not interchangeable. The difference is
which direction the vendor GUID flows:

| | `axl_nvstore_iter()` | `axl_var_enumerate()` |
|---|---|---|
| scope | ONE namespace | every variable on the box |
| vendor GUID | an **input** — must be registered first | an **output**, discovered by the walk |
| writes | yes (`axl_nvstore_set`) | none, by design |

Reach for `<axl/axl-nvstore.h>` to read or write settings you already
know the name and namespace of. Reach for `<axl/axl-var.h>` to
inventory what a machine actually carries — boot order, Secure Boot
state, OEM configuration — without knowing the GUIDs in advance:

```c
AxlVarInfo *vars;
size_t count;
if (axl_var_enumerate(&vars, &count) == AXL_OK) {
    for (size_t i = 0; i < count; i++) {
        axl_printf("%s (%zu bytes)\n", vars[i].name, vars[i].size);
    }
    axl_free(vars);          // one free — names live in the same block
}
```

Enumeration never reads payloads; it reports each variable's size so a
caller can decide what to fetch, then `axl_var_read()` fetches the one
it wants. That is a contract rather than an optimization — a machine
can carry megabytes of variable data, and an inventory listing must not
pull it into memory. Both surfaces run the same underlying walk, so
they cannot drift in what they report.

#### Vendor Namespaces

Vendor variables (Dell/HPE/Lenovo OEM keys) plug in via namespace
registration so consumer call sites stay UEFI-free — they reference
namespaces by name only. The backend token is opaque (a `const
AxlGuid *` on UEFI; on a future Linux backend it could be a path
prefix):

```c
extern const AxlGuid AXL_OEM_VENDOR_GUID;  // declared per-vendor
if (axl_nvstore_register_namespace("oem", &AXL_OEM_VENDOR_GUID) != AXL_OK) {
    return AXL_ERR;   // must-check: an unregistered namespace fails every access
}
axl_nvstore_get("oem", "AssetTag", buf, &sz);
```

Registration is keyed by name and matched on the **GUID bytes**, not
the token address, so two translation units that each keep their own
`static const AxlGuid` for one shared namespace both register
successfully and address the same storage — a rejected second
registration used to leave that TU's reads and writes pointing at an
unregistered namespace with only a log line to say so. Only a genuine
collision (same name, different GUID) is refused. The *first*
registration's pointer is the one the table keeps, and it must outlive
the program: the table stores the pointer, not a copy.

`axl_nvstore_register_namespace` is the one must-check
(`AXL_WARN_UNUSED`) call in this module — the `get`/`set` family is
deliberately not, because `get`'s size-query idiom returns an error by
design and write sites are commonly best-effort.

Other operations: `axl_nvstore_delete`, `axl_nvstore_iter` (walk
all keys in a namespace), `axl_nvstore_get_attrs` (read AXL_NV_*
flags without reading the value). All of them fail with `AXL_ERR` and
a warning on an unregistered namespace — none of them silently
succeeds.

### Boot Options

Typed wrappers over the `Boot####`/`BootOrder`/`BootNext`/`BootCurrent`
firmware-variable family. The `EFI_LOAD_OPTION` wire codec stays
internal to AxlBoot — consumers operate on `AxlBootOption` structs:

```c
AxlBootOption opt;
if (axl_boot_option_get(0x0001, &opt) == 0) {
    axl_printf("Boot0001: %s\n  path: %s\n",
               opt.description, opt.device_path ?: "(unknown)");
    axl_boot_option_free(&opt);
}

uint16_t *order;
size_t    n;
if (axl_boot_order_get(&order, &n) == 0) {
    for (size_t i = 0; i < n; i++) {
        axl_printf("  %zu: Boot%04X\n", i, order[i]);
    }
    axl_free(order);
}
```

Set/delete options (`_option_set`, `_option_delete`), reorder boot
sequence (`_order_set`), or arm a one-shot (`_next_set` / `_next_clear`).
Encoding device paths to/from text uses the firmware's
`EFI_DEVICE_PATH_TO_TEXT_PROTOCOL` / `_FROM_TEXT_PROTOCOL` —
`_set` returns -1 if the from-text protocol isn't published.

### x86 I/O Ports

Public wrappers around `in`/`out` for legacy hardware that hasn't
moved to MMIO (CMOS, SuperIO, IPMI KCS, port-based ACPI PM blocks):

```c
#if defined(__x86_64__) || defined(__i386__)
uint8_t v = axl_io_port_read8(0x70);
axl_io_port_write8(0x71, v | 0x80);
#endif
```

Build-gated to x86 — calls compile out on AArch64, so wrong-arch
usage surfaces as a link error rather than a silent runtime no-op.
8/16/32-bit variants for read and write.

### Physical-Memory Access

For tools that scan ROM regions, peek at MMIO control registers,
or search firmware tables. The `_map`/`_unmap` pair is the held
abstraction; one-shot `_read{8,16,32,64}` / `_write{8,16,32,64}`
helpers cover the typical "I just want one byte" case without
boilerplate. UEFI is identity-mapped so map is effectively a
no-op; the abstraction exists for portability — a future Linux
backend would `mmap("/dev/mem")` on the way in.

```c
// Held mapping over multiple accesses.
void *va;
if (axl_mem_phys_map(0xFEE00000, 4096, &va) == 0) {
    uint32_t apic_id = *(volatile uint32_t *)((uint8_t *)va + 0x20);
    axl_mem_phys_unmap(va, 4096);
}

// One-shot read.
uint32_t signature;
axl_mem_phys_read32(0xE0000, &signature);
```

`axl_mem_phys_search` does a byte-by-byte scan for a needle
within a mapped region — useful for finding signatures inside
firmware blobs.

#### Two views of the memory map — pick by what you are asking

`<axl/axl-mem-region.h>` exposes the firmware map twice, and they
are not interchangeable:

| | `axl_mem_phys_region_*` (`AxlMemRegion`) | `axl_memmap_snapshot` (`AxlMemMapEntry`) |
|---|---|---|
| question | "may I touch this address?" | "what is on this machine?" |
| type | 5 buckets (RAM/RESERVED/ACPI/MMIO/UNMAPPED) | raw EFI type number |
| adjacent regions | coalesced | left alone |
| length | bytes | 4 KiB pages |
| attributes | informational | raw `EFI_MEMORY_*` bitmask |

The classification is deliberately lossy: `EfiConventionalMemory`,
`EfiLoaderData` and `EfiBootServicesData` all become
`AXL_MEM_REGION_RAM`, which is exactly right for an access-policy
decision and makes a per-type roll-up **unrecoverable**. Inventory —
anything that renders a memory-map table or compares against a
firmware oracle — wants the raw view, and `axl_memmap_type_name()`
so every consumer spells `"ConventionalMemory"` the same way.

```c
AxlMemMapEntry *e;
size_t n;
if (axl_memmap_snapshot(&e, &n) == AXL_OK) {
    for (size_t i = 0; i < n; i++) {
        axl_printf("%-24s %016llx  %llu pages\n",
                   axl_memmap_type_name(e[i].type),
                   (unsigned long long)e[i].physical_start,
                   (unsigned long long)e[i].number_of_pages);
    }
    axl_free(e);          // one free covers the whole snapshot
}
```

The region view adds one rule the firmware maps do not state: on x64, the
legacy BIOS window `[0xE0000, 0x100000)` is not left UNMAPPED just because
the maps omit it. Wherever the maps would make it UNMAPPED -- absent from
both, or GCD NonExistent -- it is RESERVED, so it is readable (and, under the default policy,
writable) like any other RESERVED span. Firmware may leave it out (a
PowerEdge R6725 does), but the chipset always decodes it, and signature
searches for `$RCI`, the SMBIOS 2.x anchor or the RSDP read it; without
the rule a gated search skipped it and reported a present signature as
missing. The rule applies only when every 4 KiB page of the window is
present in the page tables, as `EFI_MEMORY_ATTRIBUTE_PROTOCOL` reports
them: a page that reads not-present (`EFI_MEMORY_RP`, or a failed probe
such as `EFI_UNSUPPORTED` for a page with no page-table entry) means a
read would fault, so the maps alone classify the window there, and a
debug-level log line names the page and status. Without the protocol the
rule applies, as before. The raw `axl_memmap_snapshot`
view is unchanged.

### RTC Wake Alarm

`axl_time_get_wakeup()` / `axl_time_set_wakeup()` read and program the
alarm that powers a machine on at a set time. Three outcomes stay
distinguishable on purpose — `AXL_OK`, `AXL_UNSUPPORTED` (no wake
timer on this platform) and `AXL_ERR` (there is one and it failed) —
because "cannot" and "broken" are different answers for anything
surfacing this out-of-band. QEMU and real hardware differ here.

```c
bool enabled, pending;
AxlRealtime when;
switch (axl_time_get_wakeup(&enabled, &pending, &when)) {
case AXL_OK:          /* armed? pending? when? */ break;
case AXL_UNSUPPORTED: /* platform has no wake timer */ break;
default:              /* it has one and the read failed */ break;
}

axl_time_set_wakeup(NULL);     // disarm
```

All four calls join the RTC mutual-exclusion group (UEFI 2.11
Table 8.1) that `axl_time_realtime()` documents: GetTime, SetTime,
GetWakeupTime and SetWakeupTime cannot overlap, so a call nested
inside another RTC operation fails rather than reaching firmware. So
does a call above `TPL_CALLBACK`, the highest level the RTC services
allow (UEFI 2.11 Table 7.1) -- except a clock read, which, nested or
raised, is served from the last completed reading, so a log line from
a `TPL_NOTIFY` notify still carries a timestamp.

### Watchdog

UEFI starts every loaded image with a 5-minute boot-services
watchdog (UEFI 2.11 §7.5). Long-running diagnostics get killed
without warning unless they take action:

```c
// Disable entirely (typical for diagnostics that exceed 5 min).
axl_watchdog_disarm();

// Or extend without disabling protection.
axl_watchdog_set(900);  // 15 minutes
// ... long-running work ...
axl_watchdog_pet();     // re-arm to the same window
```

### Random Bytes

Thin wrapper over `EFI_RNG_PROTOCOL` (UEFI 2.11 §37.5). The
protocol is published by most modern firmware on platforms with
an entropy source (RDRAND on x86, an SBSA TRNG on aa64). Returns
-1 if the protocol isn't installed — consumers that need a
deterministic fallback layer their own.

```c
uint8_t nonce[16];
if (axl_rng_bytes(nonce, sizeof(nonce)) != 0) {
    // RNG not available — bail or fall back
}
```

### Driver Lifecycle

Build DXE drivers with `axl-cc --type driver`. The driver entry point
is `DriverEntry` (not `main`). Call `axl_driver_init` to set up
the AXL runtime:

```c
EFI_STATUS EFIAPI DriverEntry(EFI_HANDLE ImageHandle,
                               EFI_SYSTEM_TABLE *SystemTable) {
    axl_driver_init(ImageHandle, SystemTable);
    axl_printf("Driver loaded\n");
    // ...
}
```

`axl_driver_init` also runs the image's C++ global constructors, and
`axl_driver_cleanup` runs the matching destructors. The macros
(`AXL_DRIVER`, `AXL_SHARED_DRIVER`, `AXL_SERVICE_DRIVER`) call the
second for you from the unload stub, after your unload function and
only if it succeeded. **A hand-written `DriverEntry` like the one
above must call `axl_driver_cleanup()` itself on the unload path**, or
the image's destructors never run. See `<axl/axl-driver.h>` for the
full ordering contract, including why `.fini_array` is not walked.

See `sdk/examples/driver.c` for a complete example.

### Packed (Compressed) Images

Every AXL loader -- `axl_driver_load`, `axl_driver_load_sibling`,
`axl_driver_load_dir`, `axl_driver_load_buffer*`, and everything built on
them (`axl_image_load`/`axl_image_run`, the shared-driver and service
ensure paths, AxlNet's NIC-driver loads) -- RECOGNISES an image packed by
`axl-efi-pack`. The decision is made from the CONTENT: a packed `.efi` is
the self-extracting stub with the compressed original in a PE section named
`.axlpack` ([src/pack/README.md](../pack/README.md)), so the loader reads
the file and looks at its PE section table. A raw file is loaded as it is.

A packed file loads only in an image that called
`axl_driver_support_packed()` -- modelled on libarchive's
`archive_read_support_filter_xz()`. Unpacking needs the LZMA decoder (about
11 KB; x64 DEBUG, a probe calling `axl_driver_load` alone is 95,232 B
without it and 106,496 B with it), and that call, in its own TU
(`axl-driver-packed.c`), is the only thing that links it into a loader: the
loaders hold just a function pointer it installs. With it, a file whose
table names `.axlpack` is unpacked in-process and the ORIGINAL image is
loaded. Without it a file whose payload header is a valid pack is refused
(one whose `.axlpack` section is not a pack reads as raw, and a damaged
header is refused with its status, both as with the call) -- `AXL_ERR` and
one warning,

```
cannot load <file>: packed image, and packed-image support is not enabled -- call axl_driver_support_packed() first
```

-- and neither it nor its stub is loaded. Raw or unpacked, `LoadImage`
gets the bytes AND the file's own device path, so the image's `FilePath` and
`DeviceHandle` are the file's. `gate.check-pack-optin` holds the split, on
both architectures: probes calling only `axl_driver_load`, only
`axl_image_load`, and every public loader link the detection
(`axl_pack_find_payload`) and no `Lzma*` or `axl_pack_unpack`; the controls
that also call `axl_driver_support_packed()` link both.

The call is per IMAGE: a launcher's opt-in does nothing for the resident
driver it starts, which is a separate image with its own copy of libaxl.
AxlService staging (`axl_service_start_staged`) makes the call itself, since
it reads packed candidates anyway. Among the SDK's own tools, `netload`,
`kbtune`, `mkrd`, `agent`, the network tools (`fetch`, `netinfo`,
`rfbrowse`, `mkfixture`, `rndisfix`, `9p`'s client verbs), and the server
drivers of `sshd` and `9p serve`/`9p mount` opt in -- each loads drivers
from disk, or a companion the release wraps, and the network bring-up
sweeps NIC drivers from disk. `fbcon` and the `sshd` launcher, which load
only raw images embedded at build time, do not, and carry no decoder.

### Reading the File: 64 KB Reads, Never the Firmware's One Large Read

A loader that names a file -- `axl_driver_load`, `axl_driver_load_sibling`,
`axl_driver_load_dir`, and through them `netload`'s and `sshd`'s driver
sweeps -- reads the whole file ITSELF, in `Read` calls of at most 64 KB
(`AXL_FS_READ_CHUNK`, `src/fs/axl-fs-read-chunk.h`), and calls
`LoadImage(FALSE, parent, file_dp, buf, len)`. It no longer hands the
firmware the path alone (`LoadImage(file_dp, NULL, 0)`), because that makes
the firmware read the whole file in ONE call, and on BMC virtual media large
single reads come back intermittently corrupt while 64 KB reads do not
(measured on real hardware: a packed tool loaded that way failed its CRC 7
times in 10; `sha256sum` of the same file, in 64 KB reads, was right 5 times
in 5). A raw image has no CRC, so that fault would run the bad bytes.

Passing the device path WITH the buffer keeps everything the path gave: the
image's `LoadedImage->FilePath` and `DeviceHandle` are the file's (iPXE-style
drivers locate their install directory from them), and Secure Boot verifies
the buffer the same way it verifies a file the firmware read. The file's
size comes from `GetInfo` (`EFI_FILE_INFO`), which every file system
implements. A volume named by any shell mapping works, not only an `fsN:`
alias -- a name set with `axl_volume_set_map` or `map` resolves to the
volume it was set for.

The firmware reads the file itself only when AXL cannot open it or learn
its size (`GetInfo` fails; logged at debug). Once AXL has the size, every
failure is final and logged as a warning, `cannot load <file>: <why>`: a
read that fails part-way (`the file could not be read whole`), an empty
file, a file over 64 MB (`AXL_PACK_MAX_RAW`, checked before anything is
allocated), and `LoadImage` rejecting the bytes. The loader never retries
through the firmware's own large read: an error in AXL's own read is the
strongest sign the media is bad, and a raw image read that way runs
whatever bytes come back.

Every other file read in AXL -- `axl_file_get_contents`, `AxlStream` file
reads, directory reads -- goes through the backend's
`axl_backend_file_read`, which asks for at most 64 KB per call the same way
(`src/fs/README.md`).

So the handle a loader returns is always the original image's: its
`LoadedImage->FilePath` is the file's, a protocol it installs sits on that
handle (unload-by-protocol-GUID keeps working), and no `axl-pack-stub` image
is left resident. Only the Shell's own `load`, and the firmware, run the stub.
A packed image that fails to unpack (corrupt, another architecture, out of
range) is a load ERROR, logged as `cannot load <file>: <pack status>` -- it is
never loaded as its stub, and neither is one refused for want of
`axl_driver_support_packed()`.

### Surviving a Driver That Hangs the Box (AxlAttempt)

Loading an arbitrary `.efi` is the riskiest thing a tool does. A bad
driver does not politely return an error — it hangs or resets the
machine. Nothing is written down, and the next boot walks the same
directory in the same order and dies in the same place. That is an
unbreakable boot loop with no record of what caused it.

`<axl/axl-attempt.h>` breaks the loop with a durable breadcrumb: the
name of the thing about to be tried is written to NVRAM *before* trying
it. A breadcrumb that outlives its attempt is the culprit — the box
never got back to erase it — so the next boot quarantines that name and
skips it from then on.

```c
static const AxlGuid MY_GUID = AXL_GUID(0x11223344, ...);
AxlAttempt at;
axl_attempt_init(&at, "myloader", &MY_GUID);

char culprit[64];
if (axl_attempt_recover(&at, culprit, sizeof culprit) == 1) {
    axl_printf("last boot died on %s -- quarantined\n", culprit);
}
axl_attempt_begin(&at, "Nic.efi");     // breadcrumb BEFORE the hazard
int rc = axl_driver_load("fs0:\\drivers\\Nic.efi", &drv);
axl_attempt_end(&at);                  // survived
axl_attempt_log(&at, rc == 0 ? "OK Nic.efi" : "LOADFAIL Nic.efi");
```

The engine is storage-shaped, not policy-shaped: the caller supplies the
namespace, the vendor GUID, the key names and the size bounds, so two
consumers on one box cannot collide, and a consumer with state already
on disk names it exactly and keeps it. Log lines are opaque — the
outcome vocabulary and its rendering belong to the caller.

Whole-directory sweeps get this without wiring it up by hand:
`axl_driver_load_dir_guarded(dir, pattern, &at, &n)` is
`axl_driver_load_dir` plus the guard — it recovers a prior crash up
front, skips anything already quarantined, and breadcrumbs each driver
by filename around its load. Passing `NULL` for the guard is exactly the
unprotected `axl_driver_load_dir`.

This is complementary to `<axl/axl-crashrecord.h>`, not an alternative.
A crash handler dumps registers and a stack trace when an *exception*
fires, which is far richer than a name — but a hang raises no exception
and a reset runs no handler, so it captures nothing. The breadcrumb
covers exactly the case the crash handler cannot see.

For long-running services (cross-binary marshalling, structured
setup/teardown, foreground or driver-tick deployment), see
[AxlService](../service/README.md) — the lifecycle wrapper over
AxlLoop that composes axl-driver + axl-config + axl-loop.

### Loading Drivers in the Right Order (AxlDriverDeps)

Some drivers only produce a usable device once another driver is already
resident — a USB-NIC whose personality driver (RNDIS/CDC) must load
first, an option-ROM that needs a bus shim. A staging tool loading
`.efi` files one at a time cannot know that ordering from the binaries
alone. `<axl/axl-driver-deps.h>` reads it from a small JSON5 *sidecar*
that ships next to the drivers:

```js
{ schema: 1, drivers: [
    { name: 'Nic.efi',  requires: [ 'Comp.efi' ] },
    { name: 'Comp.efi', requires: [ 'SubComp.efi' ] }
] }
```

`axl_driver_deps_load(dir, filename, schema_tag, &deps)` parses it (the
filename and schema tag are parameters, so the on-disk format is
caller-defined and no tool's file name is baked into the library), and
`axl_driver_deps_walk(&deps, "Nic.efi", &visitor)` traverses the
target's dependency subtree in dependencies-first (post-order) order,
with its own cycle protection. The library owns *only* the parse and the
traversal; what "bring a dependency resident" means — load, breadcrumb,
quarantine-check, log — stays with the caller, supplied as an
`AxlDriverDepVisitor`:

```c
static bool dep_enter(const char *dep, const char *parent, void *ctx) {
    if (already_resident(dep)) return false;   // skip dep AND its subtree
    return true;                               // descend + load
}
static void dep_load(const char *dep, const char *parent, void *ctx) {
    axl_attempt_begin(&at, dep);               // breadcrumb THIS dep
    load_driver_from((const char *)ctx, dep);  // ctx = directory
    axl_attempt_end(&at);
}

AxlDriverDeps deps;
if (axl_driver_deps_load(dir, "my-drivers.json5", "mytool",
                         &deps) == AXL_SIDECAR_OK) {
    AxlDriverDepVisitor v = { dep_enter, dep_load, (void *)dir };
    axl_driver_deps_walk(&deps, "Nic.efi", &v);   // loads Comp's chain, each breadcrumbed
}
```

Because `load` fires per dependency (not once for the whole subtree), a
consumer can wrap each dependency in its own `AxlAttempt` breadcrumb, so
a hang inside a co-loaded driver still pins exactly which one.
`axl_driver_deps_is_required(&deps, name)` answers "is this a dependency
driver (auto-loaded on demand) rather than a top-level pick?" for
menu/candidate filtering.

### Driver Discovery

Where `axl-driver.h` *authors* and drives the driver lifecycle,
`<axl/axl-driver-info.h>` is the read-only **discovery** side — the
UEFI Shell `drivers` / "is this controller bound?" views as an API.
The recurring real-world question is "the network driver is on the
box, but it's not bound and I can't find it":

```c
AxlDriverInfo drivers[128];
size_t n = 0;
axl_driver_list_loaded(drivers, 128, &n);   // every DriverBinding driver
for (size_t i = 0; i < n; i++) {
    axl_printf("%-40s v%u  %u dev%s%s\n",
               drivers[i].name, drivers[i].version, drivers[i].num_devices,
               drivers[i].num_devices == 1 ? "" : "s",
               drivers[i].is_network ? "  [network]" : "");
}

// Is a specific PCI function bound, and by which driver?
AxlPciAddr nic = { .seg = 0, .bus = 2, .dev = 0, .func = 0 };
bool bound = false;
char drv[64];
axl_pci_driver_bound(nic, &bound, drv, sizeof drv);

// Bind a specific driver to a specific unbound controller.
AxlHandle controller = NULL;
axl_pci_to_handle(nic, &controller);
axl_driver_bind(controller, drivers[i].handle);   // NULL driver = any
```

`axl_driver_list_loaded` reads each driver's ComponentName2 name,
version, and managed-device count; `is_network` is true when the
driver manages a network controller, its name looks network-ish, or
(when idle) it claims an unbound network-class NIC. `axl_handle_name`
names any handle (ComponentName2, else device-path text).
`axl_pci_to_handle` maps a `AxlPciAddr` to its controller handle via
`EFI_PCI_IO_PROTOCOL.GetLocation`. The bare `connect` / `disconnect`
verbs already live in `axl-driver.h`
(`axl_driver_connect_handle` / `_disconnect_handle`).

For the **Devices tab** and the per-NIC **protocol-stack view** ("the
drivers are present and the NIC is bound, but there's still no network
— where is the stack broken?") the header adds four generic
enumeration primitives, all sharing the fixed-buffer truncation
contract of `axl_driver_list_loaded` (pass `out == NULL` to count,
`*count` is the full total even when it exceeds `cap`):

```c
// Every handle (the shell `dh` list), or only those exposing a protocol.
axl_handle_list(NULL, handles, cap, &n);          // all handles
axl_handle_list(&snp_guid, handles, cap, &n);     // by-GUID subset

// The reverse of axl_protocol_enumerate: the GUIDs a handle exposes.
axl_handle_protocols(nic, guids, cap, &n);
for (size_t i = 0; i < n && i < cap; i++) {
    char name[24];
    if (axl_net_protocol_name(&guids[i], name, sizeof name) == AXL_OK)
        axl_printf("  %s\n", name);               // "Ip4Config2", ...
}

// Who manages this controller (BY_DRIVER); count 0 == unmanaged.
axl_handle_drivers(controller, drivers, cap, &n);

// The child controllers it produced (BY_CHILD_CONTROLLER) — for the
// instance-level stack and the `devtree` descent.
axl_handle_children(controller, kids, cap, &n);

// devtree also walks upward — the parent(s) that produced a controller.
axl_handle_parents(controller, parents, cap, &n);   // count 0 == a root
```

`axl_net_protocol_name` names just the networking stack in short labels
(`"Tcp4"`, and rejects non-net GUIDs, so a caller can decide "is this a
net protocol?"). `axl_protocol_guid_name` is the broad namer, and it
returns the **canonical spec identifier** — the exact name the UEFI/PI
headers use (`"EFI_RAM_DISK_PROTOCOL"`, `"EFI_SIMPLE_FILE_SYSTEM_PROTOCOL"`)
— from a table generated with AXL's UEFI headers (~320 GUIDs, in
`include/uefi/generated/guid-names.h`). A protocol GUID resolves to its
type name (macro minus `_GUID`); a non-protocol GUID keeps its full
`_GUID` name; an unknown GUID is AXL_ERR so the caller formats the raw
value. `axl_protocol_name_count` + `axl_protocol_name_at` enumerate the
whole table (the `lsproto -a` dictionary; a name → GUID reverse lookup).
The `tools/lsproto` protocol lister is the thin renderer over this: it
walks the live handle database and names each GUID this way — the spec
spelling `dh decode`'s short curated labels don't give.

Where the stack lands is platform-dependent: on the QEMU/OVMF test
platform the per-controller config protocols (`Ip4Config2`) sit on the
**NIC/SNP controller handle itself**, while `ManagedNetwork` and the
upper service-binding *instances* live on its **child** handles — so a
complete stack view lists the controller's protocols *and* walks
`axl_handle_children`.

### Image Lifecycle

For loading and running arbitrary EFI images (not DXE drivers),
use `axl_image_*`:

```c
AxlImage *img;
if (axl_image_load("fs0:\\boot\\hello.efi", &img) == 0) {
    int exit_code = 0;
    axl_image_start(img, &exit_code);
    axl_image_unload(img);
}
```

The handle is opaque — `EFI_HANDLE` and `EFI_LOADED_IMAGE_PROTOCOL`
never cross the public API. `axl_image_*` is a thin wrapper over
`axl_driver_*` (which already handles path-to-device-path
construction, the device-path / buffer load fallback and packed
images); the only
distinct piece is `axl_image_start`, which captures the image's
exit status (`axl_driver_start` discards it because drivers aren't
expected to exit cleanly). Forward slashes in the path are
normalized to backslashes.

For the common "launch a blocking foreground app and get its exit
code" case, `axl_image_run` does load + (optional) args + start +
unload in one call:

```c
int exit_code = 0;
axl_image_run("fs0:\\tools\\diag.efi", "-v --quick", &exit_code);
// blocks until diag.efi returns; `args` is encoded to UCS-2 LoadOptions
```

`StartImage` blocks — the launched app owns the foreground until it
returns. This works for *any* blocking UEFI app (a diagnostic tool, a
vendor setup app, a recovery menu). To host a real **UEFI Shell**
specifically, `axl_shell_launch` (`<axl/axl-shell.h>`) is the thin
Shell wrapper: it locates `Shell.efi` and runs it with `-nostartup`
(so a child Shell launched from `startup.nsh` doesn't recurse).

When nothing is staged, `axl_shell_launch_fv` runs the
firmware-embedded Shell straight out of a Firmware Volume — no
`Shell.efi` file needed — and `axl_shell_locate` reports where a Shell
is available (`AXL_SHELL_FILE` / `AXL_SHELL_FIRMWARE` / `AXL_SHELL_NONE`)
without launching one. `axl_shell_locate` is file-first: a locatable
`Shell.efi` reports `AXL_SHELL_FILE` and *masks* the firmware FV Shell.
A consumer with an **FV-first** policy (prefer the firmware Shell, fall
back to a file only where the firmware carries none) calls
`axl_shell_sources(&out)` instead — it fills `AxlShellSources` with each
source independently (`file` + `file_path`, `fv` + `fv_count`), so the FV
stays visible even when a foreign `Shell.efi` also exists. Where those
ask "can a Shell be *launched*",
`axl_shell_kind()` asks "which Shell is *hosting* us right now" —
returning `AXL_SHELL_KIND_UEFI` for the modern EDK2 Shell
(`EFI_SHELL_PROTOCOL`), `AXL_SHELL_KIND_EFI_1X` for the old EFI 1.x shell
(the EFI Toolkit "newshell", which publishes `SHELL_ENVIRONMENT` /
`SHELL_INTERFACE` instead), or `AXL_SHELL_KIND_NONE` under BDS / a driver
/ minimal firmware. It is the single branch point for behavior that
differs between the two shells (e.g. whether a programmatic map injection
is honored). Where the launchers run a Shell as a *child image*,
`axl_shell_execute("drivers")` runs one command line through the Shell
that is already hosting you and waits for it to finish — the way to
reach a shell built-in (`drivers`, `dh`, `map`) that has no protocol
equivalent. It takes UTF-8, converts internally, and works on both shell
generations: `EFI_SHELL_PROTOCOL.Execute` on the modern EDK2 Shell, with
a fallback to the EFI 1.x `SHELL_ENVIRONMENT.Execute`. It returns
`AXL_ERR` when no shell is hosting the image at all (BDS, a driver),
which is the case to handle — the command simply cannot run there.

`axl_shell_execute` does not report the command's status, and the Shell
cannot always say whether a command ran at all.
`axl_shell_execute_status(cmd, &result)` runs the same line and fills an
`AxlShellResult`: `RAN` with the command's status, `NOT_RUN` (no such
command or file, an image that would not load, a malformed redirection),
or `UNKNOWN`. Only a Shell started with `-nonest` can answer — there the
line runs in the hosting Shell, and its `%lasterror%`, reset to 0 by a
quiet `cd .` first, separates a script or pipe that ran from a command
that never did. EDK2's default nested Shell reports 0 for a command that
never ran, so every result there is `UNKNOWN`. `exit` is refused with
`AXL_DENIED` (in a `-nonest` Shell it would end the Shell hosting you while
reporting 0), and so, with `AXL_ERR`, is an empty line (a nested Shell handed one starts a new session). Two
limits are stated in the header: a script or pipe whose last status was
not-found reads `NOT_RUN`, and a script the Ctrl-C stopped between two of
its lines reads as if it finished.

A Ctrl-C that ends the line is the line's, as POSIX `system(3)`: an AXL
program a Ctrl-C ended hands the Shell's break back as it exits (so a
script running it stops), and both calls take it here rather than leave it
to end the caller -- `result.interrupted` says it happened. A break that
was already pending for the caller is set aside while the line runs and is
pending again afterwards. The measurements behind it are in
`docs/AXL-Test-Guest-Pool-Design.md` §2.4.

### What the Shell runs for a name (`axl_shell_which`)

`axl_shell_which(name, flags, &matches, &count)` answers "what runs when
I type `x`?" -- the question behind the `which` tool -- by replaying the
EDK2 Shell's own lookup rather than guessing. Each `AxlShellMatch` has a
`kind` and, for an alias or a file, a `value`; the first match is what the
Shell runs, and `AXL_SHELL_WHICH_ALL` adds every later one it shadows. The
order is the Shell's:

1. a built-in -- `AXL_SHELL_CMD_INTERNAL`, or `AXL_SHELL_CMD_DYNAMIC` for a
   command a driver added -- which an alias of the same name cannot
   override;
2. an alias (`AXL_SHELL_CMD_ALIAS`, its value; the Shell's stock `dir` ->
   `ls` is one);
3. `NAME:`, a drive change (`AXL_SHELL_CMD_DRIVE`) when that mapping
   exists;
4. a file -- `AXL_SHELL_CMD_SCRIPT` for `.nsh`, else
   `AXL_SHELL_CMD_APPLICATION` -- by the Shell's search: `NAME`, then
   `NAME.NSH`, then `NAME.EFI`, each looked for in the current directory
   and along `path` before the next extension is tried. So `x.nsh` anywhere
   on the path beats `x.efi` in the current directory, which is the
   surprise the tool exists to explain.

```c
AxlShellMatch *m = NULL;
size_t         n = 0;
if (axl_shell_which("x", AXL_SHELL_WHICH_ALL, &m, &n) == AXL_OK) {
    for (size_t i = 0; i < n; i++) {
        axl_printf("%d %s\n", (int)m[i].kind, m[i].value ? m[i].value : "");
    }
}
axl_free(m);   // one allocation: the array and its strings
```

Names compare as the filesystem compares them: a FAT volume ignores case,
a virtio-fs share of a Linux directory does not -- and the Shell appends
`.NSH`/`.EFI` in upper case, so on such a share a lower-case `x.efi` is
not run as `x`, and `axl_shell_which` says so too. A built-in is told
apart from an application that ships a manual page by asking the Shell's
`GetHelpText` twice (for `NAME` and for `.\NAME`); that can load (never
start) a `NAME.efi` to read its HII help, as the Shell's own `help` does.
The header lists what the probe can still get wrong.

The answer is the HOSTING shell's, and two other shells look up
differently:

- **Dell's custom UEFI Shell** (`DellShel.efi`) follows the order above,
  but with its `ExecuteAnyFile` option off -- the default -- does not run a
  file found as typed unless the name ends in `.efi` or `.nsh`: `x` never
  runs a file named `x`, and `x.txt` runs `x.txt.nsh`. An application
  cannot see the option turned on for a session (each `Execute` gets a
  nested Shell with the defaults), so the default is assumed.
- **The EFI 1.x shell** (the EDK Shell, `AXL_SHELL_KIND_EFI_1X`) expands an
  alias first, then a `NAME:` drive change, then its built-ins (told by
  running its own `help NAME`, output discarded), then files with the
  DIRECTORY loop outermost: `NAME.efi`, then `NAME.nsh`, in the current
  directory, then in each `path` entry. So there `x.nsh` in the current
  directory beats `x.efi` on the path, `x.efi` beats `x.nsh` side by side,
  a name not ending in `.efi`/`.nsh` is never run as typed, and an `.efi`
  without a PE header is passed over for the `.nsh`.

The reusable primitive underneath the FV launchers is
`axl_image_run_fv_file(name_guid, args, &exit)`, which loads + runs any
`EFI_FV_FILETYPE_APPLICATION` by its FFS file GUID. Pair any of these
with `AxlConsoleMirror` (`<axl/axl-console-mirror.h>`) to mirror the
launched app's console to a remote terminal.

### Watching for image loads

`axl_image_enumerate` gives you the images loaded *right now*. Anything
that keeps a snapshot needs to know when that answer changes:

```c
static void on_load(void *ctx) { rebuild_my_table(); }

AxlImageWatch *w = axl_image_watch_loads(on_load, NULL);
/* ... */
axl_image_unwatch_loads(w);
```

`axl_loop_add_protocol_notify` already covers a program that runs an
`AxlLoop`. This one exists for the case that has none — a resident DXE
driver returns from its entry point and iterates nothing, so an event it
must poll is an event it never notices. Here the firmware invokes the
callback directly, at `TPL_CALLBACK`.

The callback may allocate (pool allocation is legal at that TPL) and may
call `axl_image_enumerate`, but it must be short and must not block. It
receives no image identity: UEFI coalesces the underlying protocol-install
signals, so "one call per image" is not a promise. Treat it as *something
changed* and re-read.

The motivating case is a crash handler, which must have its loaded-image
table built *before* a fault arrives, because rebuilding it in exception
context would allocate. Snapshotting once at init is the trap — the image
that eventually faults is normally loaded after the watcher is.

### Image Signature Inspection

For "is this PE file signed and does its signature validate?"
checks without committing to launching the image, use
`<axl/axl-image-verify.h>`:

```c
AxlImageSignatureInfo info = {0};
if (axl_image_verify_signature("fs0:\\boot.efi",
                               /* consult_db = */ true,
                               &info) == 0) {
    if (!info.has_signature) {
        axl_print("UNSIGNED\n");
    } else if (info.consulted_db && !info.signature_valid) {
        axl_print("SIGNATURE INVALID against current Secure Boot db\n");
    } else {
        axl_print("SIGNED%s by '%s' (issued by '%s')\n",
                  info.consulted_db ? " (db-validated)" : " (presence only)",
                  info.subject_cn != NULL ? info.subject_cn : "(unknown)",
                  info.issuer_cn  != NULL ? info.issuer_cn  : "(unknown)");
    }
    axl_image_signature_info_free(&info);
}
```

The presence axis (`has_signature`) is a pure file-bytes parse of
the PE Certificate Table — no firmware dependencies. The validity
axis (`signature_valid` + `consulted_db`) opts into a firmware
dry-run via `LoadImage(SourceBuffer)` + immediate `UnloadImage`,
which fires `EFI_SECURITY2_ARCH_PROTOCOL` callbacks (audit logs,
PCR measurement, `dbx` notifications) as a side effect — pass
`consult_db = false` when those side effects matter. The
`subject_cn` / `issuer_cn` fields populate from the first
certificate in the PKCS#7 SignedData bundle via an in-tree
DER walker; they're best-effort diagnostic strings (the formal
way to identify the Authenticode signer is via SignerInfo's
IssuerAndSerial — out of scope for diagnostic CN output).

### Protocol Registry

#### What UEFI Means by "Protocol"

A UEFI **protocol** is *not* a wire protocol or a network spec — it's
the closest thing UEFI has to an object or a vtable. Concretely, a
protocol is:

- a **C struct of function pointers** (and sometimes inline state),
- identified by a **128-bit GUID**,
- **installed on a handle** (a firmware-allocated opaque token that
  represents some logical entity — a disk, a network port, a driver
  image, a service endpoint, etc.).

Consumers find a protocol by GUID via the `LocateProtocol` or
`LocateHandleBuffer` Boot Services calls; the firmware returns the
struct pointer; the consumer calls the function pointers it carries.

Mental-model translation if you come from elsewhere:

- **Java / C# / Swift**: a UEFI protocol is roughly an *interface*
  bound to a specific instance — except identity is a GUID instead
  of a class type, and instances are handles instead of objects.
- **COM**: very similar to a COM interface — IID-keyed vtable on a
  handle. UEFI's design lineage is COM-via-IntelBIOS.
- **POSIX**: there's no clean parallel. The closest analog is "a
  device-driver `struct file_operations` registered in a kobject
  hierarchy keyed by a UUID instead of a path."

The naming is awkward and we're stuck with it because that's what
the UEFI spec writes everywhere. AXL's protocol registry is a
name-keyed wrapper over this UEFI-native concept: instead of
shipping a GUID literal at every call site, consumers pass a string
name and the registry resolves it. Internally it still calls
`InstallProtocolInterface` / `LocateProtocol` — there is no extra
runtime cost, just less boilerplate and fewer GUIDs to copy-paste.

#### Using the Registry

Built-in well-known names cover the spec-defined protocols a
portable consumer typically reaches for: `"smbios"`, `"shell"`,
`"simple-network"`, `"simple-fs"`, `"device-path"`, `"loaded-image"`,
`"ram-disk"`, the IPv4 networking family (`"tcp4"`, `"tcp4-sb"`,
`"ip4"`, `"ip4-config2"`, `"dhcp4"`, `"dhcp4-sb"`, `"dns4"`,
`"dns4-sb"`), and `"tcg2"`.

```c
// Find a protocol (consumer side)
EFI_SMBIOS_PROTOCOL *smbios;
if (axl_protocol_find("smbios", (void **)&smbios) == AXL_OK) {
    // ...
}

// Enumerate all handles publishing a protocol
void   **handles;
size_t   count;
if (axl_protocol_enumerate("simple-fs", &handles, &count) == AXL_OK) {
    for (size_t i = 0; i < count; i++) { /* ... */ }
    axl_free(handles);
}
```

#### Custom Protocol Names

Drivers can publish their own protocols under a project-defined name.
By default `axl_protocol_register("my-protocol", &iface, &handle)`
synthesizes a deterministic GUID from the name string (FNV-1a).
That works for single-image use, but the GUID is unstable across
typos and not directly usable for cross-image discovery via raw
`LocateProtocol`. Pin a published vendor GUID once at startup:

```c
static const AxlGuid kMySvcGuid =
    AXL_GUID(0xdead0001, 0xbeef, 0xcafe,
             0x12, 0x34, 0x56, 0x78, 0x9a, 0xbc, 0xde, 0xf0);

// In DriverEntry
axl_protocol_register_name("my-protocol", &kMySvcGuid);
axl_protocol_register("my-protocol", &mInterface, &mHandle);
```

External consumers can either use `axl_protocol_find("my-protocol",
…)` (after a matching `register_name` of their own — names are
per-image) or `LocateProtocol(&kMySvcGuid, …)` directly against the
published GUID. `register_name` is idempotent for the same
`(name, guid)` pair, refuses to shadow built-in well-known names,
and returns `AXL_ERR` if the name is already pinned to a different
GUID.

#### Driver-Image Lifecycle

Registered protocols are NOT auto-released when a driver image is
unloaded — the AXL protocol registry never owned the install. Walk
your protocols in `axl_driver_set_unload`'s callback:

```c
static EFI_STATUS EFIAPI MyUnload(EFI_HANDLE image) {
    if (mHandle != NULL) {
        axl_protocol_unregister(mHandle, "my-protocol", &mInterface);
    }
    return EFI_SUCCESS;
}
```

`sdk/examples/driver.c` is the canonical reference. Forgetting to
unregister leaves dangling handle entries pointing at freed driver
memory; subsequent `LocateProtocol` calls hand consumers a stale
vtable and the next dispatch faults.

#### TPL Contract

All entry points (`_register`, `_register_name`, `_register_multiple`,
`_find`, `_enumerate`, `_unregister`) bottom out in UEFI Boot
Services calls (`InstallProtocolInterface`, `LocateProtocol`,
`LocateHandleBuffer`, `UninstallProtocolInterface`) plus
`axl_malloc`, all of which require TPL ≤ `TPL_NOTIFY` per UEFI 2.11
§7.3. Callers running from a timer handler at `TPL_NOTIFY` are
fine; callers at `TPL_HIGH_LEVEL` must lower first. Callbacks
dispatched through `AxlLoop` (defer-drain, pubsub delivery, source
handlers) all run at `TPL_APPLICATION` — the loop calls
`WaitForEvent`, which mandates that level — so consumers writing
protocol-event-driven code don't need to worry about TPL inside
handlers.

#### Protocol-Event Subscriptions

For protocols that need to publish events ("client connected",
"upload complete"), reuse `axl_pubsub_*` from `<axl/axl-pubsub.h>`
rather than rolling a protocol-internal callback list. Topics are
string-keyed; multiple consumers can subscribe; delivery is
deferred via the loop's defer queue, so handlers always fire at
`TPL_APPLICATION`. Pubsub is `AxlLoop`-scoped: subscribers must run
on the same loop instance as the publisher to receive events.

### Auto-Loading Driver Dependencies

Tools that need a protocol provided by a DXE driver (e.g. a RAM-disk
manager that needs `EFI_RAM_DISK_PROTOCOL` from `RamDiskDxe.efi`)
can call `axl_driver_ensure` to short-circuit when the protocol is
already registered, or to find and load the driver themselves
otherwise:

```c
if (axl_driver_ensure(&EfiRamDiskProtocolGuid,
                      "RamDiskDxe.efi") != 0) {
    axl_printf("RamDiskDxe.efi not available\n");
    return 1;
}
/* Protocol is now usable. */
```

The search walks the running image's own directory first (a
co-located driver is the most specific intent), then
`drivers/<arch>/<name>` on the image's own volume, then the volume
root, and finally every other mounted FAT volume. The first match is
loaded and started; if it doesn't end up registering the requested
protocol, the image is unloaded and the search continues. This
lets tools work whether they're invoked from a bare UEFI shell, a
boot menu, or a `startup.nsh` that has already eager-loaded the
driver.

When the caller already knows exactly which file it wants, the search
is not a convenience but a hazard: two copies of the same driver
filename on one box means the search order, not the caller, picks the
winner. Note the order above — a launcher sitting at the volume root
has no usable image directory, so its own root-level sibling is only
candidate #4 while a stale `drivers/<arch>/<name>` is candidate #2 and
wins. `axl_driver_ensure_from_path` takes the search out of the
picture: it short-circuits on an already-registered protocol exactly
like `axl_driver_ensure`, then loads, starts, and verifies **that one
path** — no search, no embedded fallback. (`override_name` does not
cover this: it substitutes a *name* into the same search, so it cannot
separate two files that share a name.) `AxlServiceDeploy.driver_path`
is the AxlService-level form of the same thing.

`axl_driver_ensure_embedded_only` closes the same hazard from the other
side: it loads the caller's **embedded blob directly**, with no disk
search at all (short-circuiting on an already-registered protocol first,
like the others). Reach for it in the "ship as one binary, never touch
disk" model — the default search looks at `<image_dir>/<name>` first, so
a stale loose driver an older install left beside the launcher would
otherwise run in place of the newer image baked into the binary.
`AxlServiceDeploy.embedded_only` is its AxlService-level form; it is
mutually exclusive with `driver_path` (one skips disk for the blob, the
other pins an exact disk file).

For a launcher that must pair with an exact, version-pinned driver
staged beside it (no fallback to `drivers/`, no cross-volume search),
use `axl_shared_driver_locate_sibling` instead — see
`docs/AXL-Shared-Driver-Recipe.md`. The sibling is located from the
launcher's own `LoadedImage` device path (its directory + volume), so it
resolves with no `EFI_SHELL_PROTOCOL` — working under the modern EDK2
shell, the old EFI 1.x shell, and BDS alike. A shell `path` search is only
consulted as a fallback for a path-searched launch whose firmware left the
launcher's `FilePath` a bare command name.

### Tool Diagnostics

When investigating "why doesn't my tool work on this firmware?", call
`axl_diag_startup(argc, argv)` from your `-v` / `--verbose` handler.
It prints six labelled sections in one block:

```
POSIX argc = 3
POSIX argv[0] = "mkrd.efi"
POSIX argv[1] = "-v"
POSIX argv[2] = "testrd"
LOADOPT: size = 38 bytes
LOADOPT: utf8 = "mkrd.efi -v testrd"
SHELL: protocol OK, Argc = 3
SHELL: Argv[0] = "FS0:\mkrd.efi"
...
IMG: path = \mkrd.efi
VOLUMES: 1 mounted
  fs0
```

POSIX argv shows what reached `main` after `axl-app.c` parsed
`EFI_LOADED_IMAGE_PROTOCOL.LoadOptions`. LOADOPT shows the raw
UCS-2 buffer the firmware passed in. SHELL is the optional
`EFI_SHELL_PARAMETERS_PROTOCOL` probe — some OEM firmware sometimes
doesn't publish it for cross-volume invocations, which was the
original "argc=1" bug. IMG and VOLUMES are the search anchors
`axl_driver_ensure` / `axl_driver_locate` use.

For protocol-registration questions specifically, pair it with
`axl_diag_probe_protocol`:

```c
if (verbose) {
    axl_diag_startup(argc, argv);
    axl_diag_probe_protocol(
        (const AxlGuid *)&EFI_RAM_DISK_PROTOCOL_GUID,
        "EFI_RAM_DISK_PROTOCOL");
}
/* ... call axl_driver_ensure ... */
if (verbose) {
    axl_diag_probe_protocol(
        (const AxlGuid *)&EFI_RAM_DISK_PROTOCOL_GUID,
        "EFI_RAM_DISK_PROTOCOL (post-ensure)");
}
```

The two probes around `axl_driver_ensure` show whether the firmware
already had the driver baked in (both `ALREADY REGISTERED`) or
whether ensure had to load it from disk (`NOT registered` → `REGISTERED`).

## Configuration (and Command-Line Parsing)

Unified configuration framework. One descriptor table drives defaults,
typed getters, auto-apply to caller structs via `offsetof`, callbacks
for custom logic, parent inheritance for cascading defaults, and
command-line argument parsing (short flags, long flags, repeatable
multi-values, positional args, and `--`).

**AxlConfig** replaces ad-hoc key-value parsing with a declarative
system. You define a table of option descriptors (name, type, default
value, optional short flag, help text), then populate from any source:
defaults, programmatic `set`, command-line `argv`, or a parent config.
Type validation happens automatically.

### Defining Options

```c
#include <axl.h>

typedef struct {
    size_t  port;
    bool    verbose;
    size_t  max_connections;
} ServerConfig;

static const AxlConfigDesc opts[] = {
    { "port",     AXL_CFG_UINT, "8080", 0, "Listen port",
      offsetof(ServerConfig, port), sizeof(size_t) },
    { "verbose",  AXL_CFG_BOOL, "false", 0, "Verbose output",
      offsetof(ServerConfig, verbose), sizeof(bool) },
    { "max.conn", AXL_CFG_UINT, "16", 0, "Max connections",
      offsetof(ServerConfig, max_connections), sizeof(size_t) },
    { 0 }
};
```

### Creating and Querying

```c
ServerConfig sc;
AXL_AUTOPTR(AxlConfig) cfg = axl_config_new(opts);

// Set the auto-apply target -- values are written directly
// into the struct fields via offsetof
axl_config_set_target(cfg, &sc);

// Set values (type-validated)
axl_config_set(cfg, "port", "9090");       // sc.port = 9090
axl_config_set(cfg, "verbose", "true");    // sc.verbose = true

// Query values
size_t port = axl_config_get_uint(cfg, "port");
const char *port_str = axl_config_get(cfg, "port");  // "9090"
```

### Command-Line Parsing

CLI parsing moved to **AxlArgs** (`<axl/axl-args.h>`) — see the
*Command-Line Parsing (AxlArgs)* section below. AxlConfig stays
focused on the live property-bag use case (HTTP client/server
settings, future modules with tunable runtime properties).

### Multi-Value Options

For options that can be specified multiple times (e.g., `-H "Name: Value"`):

```c
size_t count = axl_config_get_multi_count(cfg, "headers");
for (size_t i = 0; i < count; i++) {
    const char *hdr = axl_config_get_multi(cfg, "headers", i);
    axl_printf("  header: %s\n", hdr);
}
```

### Standard option groups (group injection)

Networked tools repeat the same NIC / local-IP / port
descriptors over and over. `axl_config_descs_net` emits the
canonical entries into a consumer-owned accumulator, with
descriptor offsets shifted by the consumer's embedded
`AxlNetOpts` sub-struct offset:

```c
typedef struct {
    AxlNetOpts net;       // the standard sub-struct
    const char *url;
    bool        read_only;
} MountOpts;

static const AxlConfigDesc mount_consumer_descs[] = {
    { "url",       AXL_CFG_STRING, "",      "Server URL",
      offsetof(MountOpts, url),       sizeof(((MountOpts*)0)->url) },
    { "read-only", AXL_CFG_BOOL,   "false", "Mount read-only",
      offsetof(MountOpts, read_only), sizeof(bool), 'r' },
    { 0 }
};

static AxlConfigDesc mount_descs[16];
void mount_descs_init(void) {
    size_t n = axl_config_descs_net(mount_descs, ARRAY_SIZE(mount_descs),
                                    AXL_NET_OPT_SERVER,
                                    offsetof(MountOpts, net));
    n += axl_config_descs_append(mount_descs + n,
                                 ARRAY_SIZE(mount_descs) - n - 1,
                                 mount_consumer_descs);
    mount_descs[n] = (AxlConfigDesc){ 0 };
}
```

`AXL_NET_OPT_CLIENT` / `_SERVER` presets cover the common cases;
finer-grained bitmasks (`AXL_NET_OPT_NIC | AXL_NET_OPT_PORT`)
also work. `AXL_NET_OPT_SOURCE_IP` and `AXL_NET_OPT_LISTEN_IP`
both target the same `local_ip` field (same `bind(2)` syscall);
they differ only in CLI vocabulary — pick whichever matches your
tool's role. The emitted descriptors preserve `short_name` /
`choices` and route through AxlConfig's auto-apply machinery
exactly like the consumer's own table. See `<axl/axl-net-opts.h>`
for the option-bag types and the matching `axl_net_init_from_opts`
bring-up helper.

The companion `axl_config_descs_append` copies a consumer-owned
descriptor fragment (terminated by `{0}`) onto the accumulator;
the caller writes the final `{0}` terminator once, after all
fragments have been appended.

### Parent Inheritance

Create a child config that inherits defaults from a parent:

```c
AxlConfig *defaults = axl_config_new(opts);
axl_config_set(defaults, "port", "8080");

AxlConfig *override = axl_config_new_with_parent(opts, defaults);
// override inherits "port"="8080" until explicitly set
```

### Free-form config files (AxlConfigFile)

`AxlConfig` is descriptor-bound — it validates each key against a fixed
table and *rejects* unknown keys. For the opposite case — a free-form
`key=value` file whose keys aren't known at compile time (a module
config where features invent their own `prefix.key` names) —
`<axl/axl-config-file.h>` `AxlConfigFile` parses the file into a flat
string map with typed getters that fall back to a caller default:

```c
AXL_AUTOPTR(AxlConfigFile) cf = axl_config_file_load("FS0:\\softbmc.cfg");
uint64_t timeout = axl_config_file_get_uint(cf, "session_timeout", 900);
const char *mode = axl_config_file_get(cf, "mode", "handoff");
bool        dbg  = axl_config_file_get_bool(cf, "log.debug", false);
axl_config_file_set(cf, "session_timeout", "1800");
axl_config_file_save(cf, "FS0:\\softbmc.cfg");
```

A missing file yields an empty map (not an error), so every lookup
returns its default. The format is ASCII `key=value`, one per line, with
`#` comments, blank lines ignored, and values trimmed of surrounding
whitespace. The `prefix.key` dot is just a naming convention — the map is
flat; the caller joins the prefix.

The file is not the only place a `key=value` map can live.
`axl_config_file_parse_string(cf, text)` parses text already in memory,
and `axl_config_file_to_string(cf, buf, cap)` serializes the map back
out to a caller buffer — the same grammar, no filesystem involved. That
is what a config kept in an NVRAM variable (or received over the wire,
or embedded in an image) needs: read the blob, parse it, edit the map
with the same typed getters and setters, serialize it, write the blob
back. `axl_config_file_load` / `_save` are these two plus file I/O.

#### OpenSSH syntax

A map created with `axl_config_file_new_syntax(AXL_CONFIG_FILE_OPENSSH)`
parses OpenSSH `sshd_config(5)` lines instead -- `Keyword args` or
`Keyword=args`, quotes, `#` comments -- which is what lets `sshd` read an
`sshd.conf` an administrator wrote for OpenSSH:

```
# sshd.conf
Port 2222
PasswordAuthentication no
Banner "fs0:\banner.txt"
RekeyLimit 1G 1h
```

Keywords compare case-insensitively and the map keeps OpenSSH's
first-wins value, so `axl_config_file_get(cf, "port", NULL)` is `"2222"`.
The map also records every directive in file order, repeats included,
with its line number -- the input a caller needs to validate each
occurrence and refuse one by `file:line`:

```c
AXL_AUTOPTR(AxlConfigFile) cf = axl_config_file_new_syntax(AXL_CONFIG_FILE_OPENSSH);
AxlConfigFileError err;
AxlStatus rc = axl_config_file_read(cf, "fs0:\\sshd.conf", &err);
if (rc == AXL_INVALID && err.line != 0) {
    axl_printf("sshd.conf:%zu: %s\n", err.line, err.reason);
} else if (rc == AXL_OK) {
    for (size_t i = 0; i < axl_config_file_entry_count(cf); i++) {
        const AxlConfigFileEntry *e = axl_config_file_entry_at(cf, i);
        /* e->keyword, e->argc, e->argv[], e->line */
    }
}
```

`axl_config_file_read()` is the reporting counterpart of `_load`:
`AXL_NOT_FOUND` only when the volume resolved and the file is absent,
`AXL_IO_ERROR` for anything else that stops the read (an unmapped volume,
a directory, a failed read) -- so "missing means defaults" cannot swallow
an unreadable file. A parse is all or nothing: a syntax error ("unterminated
quoted string", "line too long", "missing keyword", "invalid UTF-16",
"NUL byte") changes neither the entries nor the values.
`axl_config_file_parse_bytes()` is the same from memory, and also accepts
UTF-16LE with a `FF FE` BOM (what Windows Notepad writes); UTF-8 may carry
a BOM. None of this reaches a key=value map, which behaves exactly as
above; an OpenSSH map cannot be serialized (`_save` / `_to_string` return
`AXL_ERR`).

## Command-Line Parsing (AxlArgs)

Declarative CLI parser — the tool declares a static `AxlArgsNode`
tree, calls `axl_args_run` from `main`, and the framework parses
argv, validates types and bounds, generates `--help`, and dispatches
to the matching leaf handler.

Header: `<axl/axl-args.h>`.

### One node type, three shapes

A single recursive node type (`AxlArgsNode`) describes the program
root, every inner branch ("category"), and every leaf verb. A node is
exactly one of:

- **Leaf** — `handler` set, `verbs` NULL. Optionally has
  `positionals`. Handler runs once parsing completes at this level.
- **Branch** — `verbs` set (NULL-terminated array of child nodes),
  `handler` NULL. Positionals MUST be NULL (the first non-flag
  argument is the verb name).
- **Single-handler app** — root happens to be a leaf (no verbs).
  The whole tool is one shape.

A node with both, or neither, is a configuration error and the
parser exits non-zero before invoking anything.

### Single-handler tool

```c
static int do_run(AxlArgs *a) {
    const char *path = axl_args_get_string(a, "path");
    return process(path);
}

int main(int argc, char **argv) {
    return axl_args_run(argc, argv, &(AxlArgsNode){
        .name = "mytool", .help = "Process a file",
        .positionals = (AxlArgDesc[]){
            { .name = "path", .type = AXL_ARG_STRING, .required = true,
              .help = "Input file" },
            {0}
        },
        .handler = do_run,
    });
}
```

### Multi-verb tool

```c
static const AxlArgsNode verbs[] = {
    { .name = "show", .handler = do_show, .positionals = slot_pos,
      .help = "Decoded fields for one slot" },
    { .name = "list", .handler = do_list,
      .help = "List populated slots" },
    {0}
};

int main(int argc, char **argv) {
    return axl_args_run(argc, argv, &(AxlArgsNode){
        .name = "memspd", .help = "Read JEDEC SPD content",
        .flags = flags, .verbs = verbs,
    });
}
```

### Argument types

`AxlArgDesc.type` selects the parser. Numeric types
(`AXL_ARG_U8`..`AXL_ARG_S64`) accept optional `min` / `max` bounds
and a `base` (0 = auto-detect, 10, or 16). String types get one
more knob:

- `AXL_ARG_BOOL` — presence flag, no value
- `AXL_ARG_STRING` — unconstrained string
- `AXL_ARG_MULTI` — repeatable string (variadic positional, or
  repeatable flag); accumulates into `axl_args_get_multi`
- `AXL_ARG_U8` / `AXL_ARG_U16` / `AXL_ARG_U32` / `AXL_ARG_U64` /
  `AXL_ARG_S64` — typed integers with bounds
- `AXL_ARG_CHOICE` — string restricted to a caller-supplied set:

```c
static const char *const fields[] = {
    "noHdds", "riserCfg", "delRiser", NULL
};
static const AxlArgDesc field_pos[] = {
    { .name = "field", .type = AXL_ARG_CHOICE, .required = false,
      .choices = fields,
      .default_value = "noHdds",
      .help = "field selector" },
    {0}
};
```

The framework rejects values not in `choices` with a
breadcrumb-prefixed error matching the out-of-range numeric format,
and lists the accepted values as `<noHdds|riserCfg|delRiser>` in
`--help` output. Comparison is case-sensitive by default. Setting
`choices` to NULL or an empty array degrades to `AXL_ARG_STRING`
(unconstrained); useful when the caller wants `<a|b|c>` help text
but custom validation in the handler.

For case-insensitive match — useful when migrating CLIs that
already accept mixed-case variants — set `.choices_case_insensitive
= true`:

```c
{ .name = "field", .type = AXL_ARG_CHOICE,
  .choices = fields,
  .choices_case_insensitive = true,
  .help = "field selector" }
```

`--help` then renders `<noHdds|riserCfg|delRiser> (case-insensitive)`
so users know `dd_cfg` and `DD_CFG` both work. The value the
handler sees retains the user's original casing — only validation
folds case. ASCII-only fold (per `axl_strcasecmp`); non-ASCII bytes
compare byte-equal.

### Nested verbs (`<top> <category> <verb>`)

```c
static const AxlArgsNode bios_verbs[] = {
    { .name = "test", .handler = bios_test, .help = "Run BIOS self-test" },
    { .name = "pci",  .handler = bios_pci,  .help = "List BIOS-PCI map" },
    {0}
};

static const AxlArgsNode top_verbs[] = {
    { .name = "bios", .verbs = bios_verbs,
      .help = "BIOS / SMBIOS subcommands" },
    { .name = "load", .handler = do_load, .positionals = load_args,
      .help = "Load and run a UEFI image" },
    {0}
};

int main(int argc, char **argv) {
    return axl_args_run(argc, argv, &(AxlArgsNode){
        .name = "mytool", .help = "Hardware diagnostic CLI",
        .flags = root_flags,
        .verbs = top_verbs,
    });
}
```

`mytool bios test` invokes the leaf with the breadcrumb in scope; if
the user types `mytool bios flarble`, the error reads
`mytool bios: unknown verb 'flarble'`. `mytool bios --help` recurses into
the bios subtree's auto-generated help.

### Branch with a default handler

A node can set BOTH `verbs` and `handler` — the handler runs only
when no sub-verb is supplied. Useful for the `mytool bios` → "print
summary" pattern where a category has subverbs but also wants a
default action:

```c
static const AxlArgsNode bios_verbs[] = {
    { .name = "info", .handler = bios_info, .help = "Type 0 summary" },
    { .name = "test", .handler = bios_test, .help = "Walk every record" },
    {0}
};

static const AxlArgsNode bios_node = {
    .name    = "bios",
    .help    = "BIOS / SMBIOS subcommands",
    .verbs   = bios_verbs,
    .handler = bios_info,    // fires on 'mytool bios' with no sub-verb
};
```

Dispatch is unambiguous: a verb argument that matches a child
recurses into it; a verb argument that matches none errors as
`mytool bios: unknown verb 'flarble'` (the handler is **not** a
catch-all); no verb argument at all invokes the handler with the
branch's parsed flags. Branch+handler nodes still cannot have
positionals — the first non-flag is structurally the verb name.

In `mytool bios --help` output, the verb whose handler matches the
default is annotated `(default)` so users see which sub-verb the
no-arg form is equivalent to.

### Parent-flag visibility

Flags declared on a parent node are visible to descendant handlers
via the same accessors. A `--verbose` declared on the root is
readable from a leaf two levels deep:

```c
static int bios_test(AxlArgs *a) {
    bool verbose = axl_args_get_bool(a, "verbose");   // root flag
    uint8_t slot = (uint8_t)axl_args_get_uint(a, "slot");  // leaf positional
    /* ... */
}
```

Same for `axl_args_user_data` — descendants inherit the nearest
non-NULL value walking up the chain.

### Was a flag given?

`axl_args_is_set(a, "port")` says whether a flag or positional was given
on the command line, as opposed to absent or only at its `default_value`.
It is how a tool layers its own configuration file between a flag's
default and the command line: read the file, then apply each flag only
where `axl_args_is_set` is true. Any value counts as given -- one equal to
the default, an explicit `--flag=false`, a repeated flag (the getters read
its last value). It reads the same slot the getters read, so a child
node's flag of the same name shadows the parent's.

### Error attribution

Errors are prefixed with the full breadcrumb path so users know
exactly which level rejected their input:

```
mytool bios test: 'foo' for --slot is not a valid integer
mytool pci: unknown verb 'flarble'
mytool: unknown flag --verbosee
```

### Error codes

The messages are for people and may be reworded. A program that must
know WHICH error a command line produced -- a test, or a caller printing
its own wording -- reads the stable `AxlArgsStatus` instead:
`axl_args_run_status()` is `axl_args_run()` with an out-parameter for it,
and `axl_args_last_status()` reads it after a plain `axl_args_run()` (the
most recent run to return). Each failure kind has one code
(`AXL_ARGS_UNKNOWN_FLAG`, `AXL_ARGS_BELOW_MIN`, `AXL_ARGS_UNKNOWN_VERB`,
...; the header lists every one with its message), `AXL_ARGS_OK` means the
line parsed (a handler's own non-zero return is not a refusal), and
`axl_args_status_name()` spells a code for a log (`"unknown-flag"`).
Values are fixed; a new kind only extends the negative range.

```c
AxlArgsStatus st;
int rc = axl_args_run_status(argc, argv, &root, &st);
if (st == AXL_ARGS_UNKNOWN_VERB) { /* ... */ }
```

### Lifetime

`AxlArgs` and accessor return values live until the leaf handler
returns. String values point into argv (program-lifetime); copy
numeric values, copy variadic-positional pointers if you need them
past handler return. Never call `axl_args_get_*` from a loop
callback that fires after the handler returns — extract everything
into local state inside the handler first.

### Hidden flags

Set `.hidden = true` on a flag or positional to omit it from `--help`
entirely — it is still parsed and accepted normally, and it does not affect
the help column width. This is for internal test/diagnostic knobs that would
clutter a user-facing usage block (e.g. a tool's headless-test seams):

```c
{ .name = "_hmap", .type = AXL_ARG_BOOL, .hidden = true,
  .help = "dump SNP vs IP4Config2 handle order (test seam)" },  // dev-facing only
```

### Non-framework tools: the shared `--help` / `--version` hooks

A few tools do not use `axl_args_run` — POSIX bundled-option parsers
(`sed`), resident-driver launchers (`fbcon`), custom sub-command
dispatchers (`fwtool`). They still answer `-h`/`--help` and
`--version`/`-V` uniformly via two shared hooks in `<axl/axl-version.h>`:

- `axl_version_handle(prog, argc, argv)` — invoked automatically by the
  `AXL_TOOL_MAIN` macro, so *every* tool answers `--version`/`-V` with
  `"<tool> <version>"` whether or not it uses the framework.
- `axl_help_handle(prog, tagline, usage, argc, argv)` — the help partner,
  called explicitly at the top of a non-framework tool's `main`. It prints
  the SAME identity header the framework's `-h` renders
  (`"<tool> <version> - <tagline>"`) followed by a `Usage:` synopsis, so
  `<tool> -h` looks identical no matter which mechanism a tool uses. (It is
  deliberately NOT in `AXL_TOOL_MAIN`: framework tools must keep their own
  richer per-flag `-h`.)

```c
int
main(int argc, char **argv)
{
    if (axl_help_handle("sed", "Stream editor (POSIX + GNU extensions)",
                        "sed [-n] [-E] [-e script]... [file...]", argc, argv)) {
        return 0;
    }
    /* ... tool's own option parsing ... */
}
```

Both hooks share one source of truth for the header line, so the framework
and hook renderings can never drift.

## Path Manipulation

Path manipulation: basename, dirname, extension, join, resolve. Handles
both `/` (Unix) and `\` (UEFI) path separators. All allocated results
are freed with `axl_free()`.

UEFI uses backslash (`\`) as the path separator, while most developers
are familiar with forward slash (`/`). AXL accepts both and normalizes
internally. Paths typically start with a volume name: `fs0:/path/to/file`.

```c
AXL_AUTO_FREE char *base = axl_path_get_basename("fs0:/logs/app.log");
// base = "app.log"

AXL_AUTO_FREE char *dir = axl_path_get_dirname("fs0:/logs/app.log");
// dir = "fs0:/logs"

AXL_AUTO_FREE char *root = axl_path_get_dirname("fs0:/app.log");
// root = "fs0:/" -- a volume root keeps its separator, like "/"

AXL_AUTO_FREE char *ext = axl_path_get_extension("app.log");
// ext = "log"

AXL_AUTO_FREE char *full = axl_path_join("fs0:/data", "output.json");
// full = "fs0:/data/output.json"

// Resolve relative paths
char resolved[256];
axl_path_resolve("fs0:/app", "../config/app.cfg",
                 resolved, sizeof(resolved));
// resolved = "fs0:/config/app.cfg"
```

## Shared memory (AxlShm)

`<axl/axl-shm.h>` is the UEFI analog of POSIX `shm_open` + `mmap` (or
System V `shmget`/`shmat`): a **named, fixed-size memory region that
outlives the app that created it** and is reachable by any later app in
the same boot. UEFI is one flat, identity-mapped address space, so there
is no per-process mapping — `axl_shm_open` returns a pointer that *is* the
region (map/attach collapse to nothing). The region lives in boot-services
RAM, so it is volatile (gone at reboot / `ExitBootServices`) — not NVRAM,
no flash wear, and its capacity is system RAM rather than the tiny
firmware variable store.

```c
size_t sz;
// First app: create + write.
uint8_t *r = axl_shm_open("myapp/scratch", 4096, AXL_SHM_CREATE, &sz);
r[0] = 0x42;

// A later app in the same boot: open + read the same region.
uint8_t *r2 = axl_shm_open("myapp/scratch", 0, 0, &sz);   // r2[0] == 0x42

axl_shm_unlink("myapp/scratch");        // destroy when done
```

The name is hashed to a GUID (`axl_guid_v5`) and the region published as a
UEFI protocol, so it resolves across images with no shared handle. The
trick that makes it survive an image unload: the region is a *data-only*
pool allocation (it never holds function pointers, which would dangle once
the creating image is gone) from `EfiBootServicesData`, which the firmware
does not reclaim on unload. Names are one global namespace (like POSIX
`/name`) — prefix yours. Single-threaded: no locking; in the shell apps
run one at a time.

## Clipboard

UEFI has no system clipboard, so an editor that wants copy/paste needs
one. `AxlClipboard` is an owned byte buffer with an optional MIME type:
`axl_clipboard_set` copies bytes in (replacing the previous contents),
`axl_clipboard_get` borrows a pointer to them (valid until the next
set/clear), and `axl_clipboard_clear` empties it. Byte-oriented and
content-agnostic — store UTF-8 text, a UTF-16 region, a serialized
selection, or an image, and tag it with a MIME type the paste side can
check.

```c
axl_clipboard_set("hello", 5, "text/plain;charset=utf-8");

size_t len;
const char *mime;
const void *data = axl_clipboard_get(&len, &mime);   // borrowed, len bytes
// ... paste data[0..len) ...

axl_clipboard_clear();
```

Header: `<axl/axl-clipboard.h>`

The clipboard is backed by an [AxlShm](#shared-memory-axlshm) segment
(`"axl/clipboard"`), so it is **cross-app within a boot**: copy in one app
and paste in another, no driver. The `clip` and `paste` tools are the
command-line front end (`some-tool | clip`, `paste > file`) — pbcopy /
pbpaste for UEFI.

## Synchronization primitives

AxlCompletion / AxlCancellable / axl_wait_* and the foundational
`AxlEvent` moved out of AxlUtil into the dedicated
[`src/event/`](https://github.com/aximcode/axl-sdk-releases/blob/main/src/event) module. See
[src/event/README.md](https://github.com/aximcode/axl-sdk-releases/blob/main/src/event/README.md) for the current documentation.
