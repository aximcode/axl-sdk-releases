# AxlMem — Memory Allocation

Memory allocation with dmalloc-inspired debug features. Size-tracking headers
enable `axl_realloc` without passing the old size. Debug builds add
fence-post guards, alloc/free fill patterns, file/line tracking, and leak
reporting.

Header: `<axl/axl-mem.h>`

## `axl_malloc` vs `malloc`

Both work. They are **separate allocators**, deliberately
(`docs/AXL-Libc-Substrate-Design.md` §2-DECISION): `axl_malloc` is a thin
wrapper over the firmware's `AllocatePool`, while `malloc` is newlib's
dlmalloc running on a region AXL hands it through `sbrk`. Their pointers
are not interchangeable — never `free()` an `axl_malloc` block or
`axl_free()` a `malloc` one.

Measured on `sdk/examples/hello.c`, x64 `--release`: switching one
allocation from `axl_malloc` to `malloc` takes the image from 47,247 to
60,760 bytes, **+13,513** — of which only ~7 KB is content. The rest is
relocations: dlmalloc's bin array is 128 pointer pairs, and a `-fpic`
UEFI image needs a `.rela` entry per pointer, so `.rela` grows +6,240
against `.text`'s +3,952. `axl_malloc` adds ~0, because `AllocatePool`
and the backend are already linked into every image.

`axl_malloc` is also the only one AXL can instrument: fences, fill
patterns, the leak report and the free quarantine are AXL's, and newlib's
allocator has no debugging of any kind compiled in. See
`src/format/README.md` for the same comparison across `printf` and the
string functions.


## Overview

AXL provides its own allocator on top of UEFI's pool memory. All allocated
memory is tracked with a small header that stores the block size, enabling
`axl_realloc` and debug features without requiring the caller to pass the
old size.

**Do not mix** `axl_malloc`/`axl_free` with UEFI's
`AllocatePool`/`FreePool` — they use different headers.

### Firmware-pool buffers

Some UEFI services and third-party protocols hand back a buffer they
allocated from the firmware pool, with the contract "the caller frees it
with FreePool" — a vendor protocol's CHAR16 text, for example. Release
those with `axl_free_pool()`, which keeps Boot Services calls out of your
code; for a CHAR16 string, `axl_ucs2_pool_to_utf8()` (`axl-str.h`) converts
it to an `axl_malloc`'d UTF-8 copy and frees the firmware's string in one
call.

The two allocators never cross, in either direction:

| Memory from | Free with | Never with |
|---|---|---|
| `axl_malloc`, `axl_calloc`, `axl_realloc`, `axl_strdup`, `axl_memdup`, `axl_new*` | `axl_free` | `axl_free_pool` (the firmware would get an address it never gave out) |
| the firmware's pool (a protocol's output buffer) | `axl_free_pool` | `axl_free` (it reads a header the buffer does not have) |

A DEBUG build catches the first mistake: `axl_free_pool` on a live
`axl_malloc` block refuses it, leaves it allocated, and logs
`axl_free_pool: 0x... is an AxlMem block from file.c:123; free it with
axl_free`. The second is not detectable. A firmware buffer is never
AxlMem's, so it appears in no statistics or leak report, and like
`axl_free` the call is refused above `TPL_NOTIFY` (below).

### Debug vs. Release

In debug builds (`-DAXL_MEM_DEBUG`, the default `BUILD=DEBUG`):

- **Fill patterns**: newly allocated memory is filled with `0xDA`;
  freed memory is filled with `0xDF`. Use-after-free often manifests
  as reads of `0xDF`.
- **Fence-post guards**: three `size_t` sentinels bracket the user
  region — `0xC0C0AB1B` at the head and again just before the body,
  `0xFACADE69` after it. `axl_mem_check(ptr)` verifies all three; a
  tail mismatch specifically means an overflow.
- **File/line tracking**: each allocation records `__FILE__` and
  `__LINE__` for leak reports.
- **Leak reporting**: `axl_mem_dump_leaks()` prints all outstanding
  allocations with their sizes and source locations, under the header
  `=== AxlMem leak report (live allocations): ... ===`. AXL prints the
  same list from its own teardown path (`_axl_cleanup`, or the minimal
  CRT0), and there the header drops the infix — by then atexit
  callbacks and the tier-1 sweep have run, so what is still live IS
  leaked. That one token is the difference between a diagnostic and a
  verdict, and the QEMU harness fails a test run on the verdict form
  (`test_check_leaks` in `test/integration/common-test.sh`). Call
  `axl_mem_dump_leaks()` freely; it will not fail anybody's build.
- **A quiet clean verdict**: a teardown with nothing leaked prints
  `mem: no leaks detected`. A program incidental to a script -- a wait
  such as the `sleep` tool between a test's steps -- calls
  `axl_mem_set_verdict_quiet(true)` so its clean verdict cannot be read
  as the program under test's, nor change a count of verdicts. A leak
  report is printed regardless: quiet never hides a leak.
- **OOM fault injection**: `axl_mem_fail_next_alloc(N)` arms the Nth
  subsequent allocation to return NULL without touching the backend.
  Used by unit tests to exercise caller-side error paths (rollback,
  cleanup, error logging) that would otherwise be unreachable.
- **Free quarantine**: `axl_free` holds the block briefly instead of
  returning it to the firmware immediately, then re-checks it on the
  way out. On by default in debug (16 blocks, capped at 64 KiB total
  and at one block per 64 KiB so a large allocation cannot pin the
  heap); `axl_mem_set_quarantine(n)` resizes it, and `0` disables it
  *and drains what is held* — which is how a test forces the pending
  checks to run now. `axl_mem_corruption_count()` returns the running
  total for tests to assert on; the log is what a human reads.

  This exists because the leak report answers only one of the two
  questions. It sees memory that was never freed, and is blind **by
  construction** to memory freed too early — a block released while
  still referenced produces no leak at all. The quarantine makes that
  half observable:

  - **use-after-free write** — the `0xDF` fill no longer reads back
    when the block is evicted, reported with the original allocation
    site.
  - **double free** — the block is still held, so the second free is
    refused rather than releasing the firmware pool twice. Only a block
    still held can be recognised: once it has gone back to the firmware,
    a second free reads a header that is no longer AXL's, and nothing
    can be said about it. (The second free also refills the held block,
    so a use-after-free write into that same block is reported as the
    double free rather than as both.)

  A quarantined block has already left the live list, so holding it
  never inflates the leak report, and the teardown path drains the
  ring before printing its verdict.

In release builds (`scripts/axl-build.sh BUILD=RELEASE`), these features are
disabled and the allocator has minimal overhead.

### Event notifies and TPL

`axl_malloc` and `axl_free` may be called from event notify functions —
AxlLoop callbacks, timer notifies, protocol-notify registries — at
`TPL_CALLBACK` or `TPL_NOTIFY`, and such a notify can interrupt a
foreground allocation half-way through. Every update to the allocator's
shared bookkeeping (the live list behind the leak report, the counters,
the quarantine, the fault-injection countdown) is made inside a raise to
`TPL_HIGH_LEVEL` a few instructions long; the firmware pool call, the
fill patterns and all logging stay outside it. EDK2 uses the same shape
for its event queue lock. Its pool lock sits at `TPL_NOTIFY` instead,
because its critical section is the whole pool walk.

| Called at | `axl_malloc` | `axl_free` | Logs |
|---|---|---|---|
| `TPL_APPLICATION`, `TPL_CALLBACK` | allocates | frees | yes |
| `TPL_NOTIFY` | allocates | frees | **no** |
| above `TPL_NOTIFY` | **returns NULL** | **refuses: the block stays live** | **no** |

`axl_alloc_pages`, `axl_alloc_pages_at`, `axl_free_pages` and
`axl_free_pool` follow the same rows: above `TPL_NOTIFY` the first two
return `AXL_ERR` and the frees leave the pages or the firmware buffer
allocated.

- **Above `TPL_NOTIFY` the firmware pool may not be called at all**
  (UEFI 2.11 Table 7.3); the aarch64 firmware ASSERTs in `CoreRaiseTpl`
  and stops, and x64 OVMF hangs (both measured). `axl_malloc` refuses instead,
  without touching the fault-injection countdown, and `axl_free` leaves
  the block live — a DEBUG leak report then names it. The refusals are
  reported in one line by the next call that can log, or first thing in
  `axl_mem_dump_leaks()` and the teardown report:
  `refused N call(s) above TPL_NOTIFY; first: axl_malloc at file.c:123`.
  For a refused free the site is where the block was allocated, and says
  so (`first: axl_free of a block allocated at file.c:123`; a RELEASE
  build, which records no site, prints `first: axl_free`); the page
  functions and `axl_free_pool` print their bare name.
- **Nothing is logged above `TPL_CALLBACK`.** A log record reaches
  every installed sink and handler, and a file sink (`EFI_FILE_PROTOCOL`,
  callable only up to `TPL_CALLBACK`) or a consumer's handler may not
  run above it. A corruption the allocator detects at `TPL_NOTIFY` is
  still counted by `axl_mem_corruption_count()`, but not described.
- **APs**: no TPL protects against another CPU, and none needs to —
  an AP may not call Boot Services, so it may not call `axl_malloc`.
  AP tasks allocate from an `AxlArena` (lock-free).

A live `axl_mem_dump_leaks()` copies the list out a chunk at a time and
logs between chunks, since it may not log while holding the list; a
notify allocating mid-report can shift an entry across a chunk boundary.
The teardown report is exact unless a consumer log handler keeps an
allocation across its lines. In DEBUG a refused `axl_free` has already
filled the block with `0xDF`: the caller gave it up, and must not read it
back.

### OOM Fault Injection

AXL's error-handling paths — allocator OOM, hash-table insert
rollback, radix-tree split fallbacks, HTTP cache eviction, etc. —
are only ever taken under memory pressure, which is hard to trigger
naturally in tests. `axl_mem_fail_next_alloc` lets a test
deterministically force a specific allocation to fail:

```c
// Exercise the OOM path of a constructor
axl_mem_fail_next_alloc(1);
AxlHashTable *h = axl_hash_table_new_str();
assert(h == NULL);

// Let the first N-1 allocations through, fail the Nth
axl_mem_fail_next_alloc(3);
void *a = axl_malloc(16);  // succeeds
void *b = axl_malloc(16);  // succeeds
void *c = axl_malloc(16);  // returns NULL

// Passing 0 disables injection (the default state)
axl_mem_fail_next_alloc(0);
```

After the failure fires, the counter clears itself and subsequent
allocations succeed normally. Because every allocation path
(`axl_calloc`, `axl_realloc`, `axl_strdup`, `axl_memdup`) routes
through the same `axl_malloc_impl`, one hook point catches them all.
The injection logs at `axl_debug` level so it doesn't pollute the
real-OOM error signal in test output.

The hook is active in both DEBUG and RELEASE — the counter check
is one well-predicted branch on the malloc path, cheap enough that
production builds keep the contract too. The fence/leak-tracking
machinery (alloc-fill, fences, alloc-list) stays DEBUG-only; only
the fail-next-alloc counter is universal.

### RAII Auto-Cleanup

AXL provides GLib-style auto-cleanup macros using
`__attribute__((cleanup))`:

```c
// Automatically freed when 's' goes out of scope
AXL_AUTO_FREE char *s = axl_strdup("hello");

// Automatically freed when 'h' goes out of scope
AXL_AUTOPTR(AxlHashTable) h = axl_hash_table_new_str();

if (error_condition) {
    return -1;  // both 's' and 'h' are freed automatically
}
```

**Important**: Always initialize at declaration. Never use with `goto`
that jumps over the declaration.

### Quick Reference

```c
#include <axl.h>

// Basic allocation
char *buf = axl_malloc(256);
void *copy = axl_memdup(original, size);
char *str = axl_strdup("hello");

// Typed allocation (zero-initialized)
MyStruct *s = axl_new(MyStruct);
int *arr = axl_new_array(int, 100);

// Free (NULL-safe)
axl_free(buf);

// Debug: check for leaks before exit
axl_mem_dump_leaks();
```

See also: **AxlString** for auto-growing string builders,
**AxlStream** / **AxlFs** for I/O.
