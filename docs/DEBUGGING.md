# Debugging AXL Apps Under QEMU + GDB

How to attach GDB to a running QEMU+OVMF guest, load matching debug
symbols for both EDK2 firmware modules and the AXL EFI under test,
and step through code at source level.

Last updated: April 2026

---

## When to use this

Reach for GDB-into-QEMU when:

- Heavy `axl_info` / printf instrumentation perturbs timing enough to
  hide the bug (Heisenbugs in event-loop / TCP timing).
- The bug is firmware-side (DxeCore, MnpDxe, Tcp4Dxe) — `axl_info`
  doesn't reach there.
- You need the call stack at a specific moment (e.g. who closed
  this event handle, what TPL is gBS->SignalEvent running at).

For ordinary bring-up bugs in AXL code, `axl_info` and the unit
tests are still the faster path. GDB has setup overhead.

---

## One-time setup

### 1. DEBUG-build OVMF with debug symbols

You need an OVMF firmware built with `-DDEBUG_LEVEL=...` such that
`Loading driver at 0x... NAME.efi` lines reach the debug console,
plus the matching `*.debug` ELF files.

A known-good build lays them out like this, under its EDK2 workspace
(`<uefi-ws>` below and in the examples):

```
firmware:  <uefi-ws>/build/firmware/OVMF_{CODE,VARS}.fd
symbols:   <uefi-ws>/Build/OvmfX64/DEBUG_GCC5/X64/*.debug
```

The system `edk2-ovmf` package is built without those symbols and
also triggers a separate firmware-version `#GP` regression in
test-http; do not use it.

### 2. EDK2 source on disk

GDB resolves source paths from DWARF (`<uefi-ws>/edk2/...`, as built).
Point it at a checkout of the matching EDK2 tree (`<edk2-src>`):

```
(gdb) directory <edk2-src>
```

Or set in `~/.gdbinit`. The TCP path AXL exercises is in
`NetworkPkg/TcpDxe/`, the event/TPL machinery is in
`MdeModulePkg/Core/Dxe/Event/`, and the loader is in
`MdeModulePkg/Core/Dxe/Image/`.

### 3. QEMU build

The `--gdb` integration assumes a QEMU that supports the standard
`-gdb tcp::PORT` and `-debugcon`. A QEMU 10.0.0 built from source
(`<qemu-src>/build/qemu-system-x86_64`) is known-good.

#### Locally carried QEMU patches

The maintainers' QEMU 10.0.0 build carries four small patches that are not
upstream, and replaces two of its bundled option ROMs (the last row of the
table below). The patches are kept in
[`scripts/qemu-patches/`](../scripts/qemu-patches/).
The SPD tests (`local-only=1`) need the first one. The three network patches
are optional: their tests run, or skip loudly, on stock QEMU. Each is
applied with `patch -p1` from the QEMU source root, then `ninja` in its
build directory. Install only what the patch changed (the `qemu-system-*`
binaries, plus `share/qemu/trace-events-all` when it adds trace events):
stage with
`DESTDIR=<dir on the same filesystem> ninja install`, then `mv -f` each file
over the install tree. meson's own install removes the old file and copies the
new one in place, so a QEMU launched during the copy could exec a
half-written binary. A rename is atomic, and running guests keep the old
inode. Expect `ninja` to rebuild the whole tree, not one file: it regenerates
meson's files, and every tool then relinks with whatever compiler is current.

| Patch | What it changes | Without it |
|-------|-----------------|------------|
| `0001-smbus-eeprom-add-memdev-link.patch` | adds a `memdev=` link to `smbus-eeprom`, so an SPD blob can be loaded from the command line | `test-spd-qemu.sh` and the SPD fixture-replay tests cannot run, which is why they are `local-only=1` (`docs/AXL-Hardware-Fixture-Design.md`) |
| `0002-virtio-net-add-x-link-down-property.patch` | adds an `x-link-down` virtio-net property that realizes the NIC with its link down | the link-down tests in `test-netload-qemu.sh` and friends use QMP `set_link off` instead (`lib/linkdown-lib.sh`), or skip when neither is available |
| `0003-e1000-keep-frame-queued-on-full-rx-ring.patch` | e1000 keeps a frame queued, as e1000e does, when the guest's rx ring has no free descriptor, rather than dropping it | `test-e1000-upload-stall-qemu.sh` skips |
| `0004-virtio-net-bound-the-rx-hold.patch` | virtio-net's hold for a full rx ring is bounded at 64 frames per queue pair, dropping the oldest, instead of the net layer's 10000 | `test-virtio-net-rx-hold-qemu.sh` skips; a guest flooded while its ring is full can be deaf for minutes |
| `share/qemu/efi-e1000.rom`, `efi-e1000e.rom` (a ROM, not a patch) | replaces QEMU's bundled iPXE option ROMs for e1000 and e1000e with the distribution's packaged ones (`scripts/qemu-patches/install-ipxe-roms.sh`) | x64 guests can wedge their NIC under load (below); `test-qemu-ipxe-rom.sh` fails |

**Why the e1000 one.** Stock 10.0.0's `e1000_receive_iov` returns -1 when
the ring is full, and the net layer reads -1 as *consumed*: the frame is
lost. An x64 test guest's NIC is e1000 driven by iPXE's option ROM, booted
or pooled (the pool's X64 `standard` class uses `--nic-model e1000` to match
booted tests). That driver posts only 8 rx descriptors, while slirp delivers a
host->guest burst of
13-23 TCP segments. The excess is dropped, and slirp's TCP (no SACK)
recovers each extra loss by a retransmit timeout: a paced 1 MiB ssh upload
showed 14-15 retransmits and a ~1.5 s stall every time. That was a QEMU
artefact, not an AxlSsh or AxlTcp defect. Patched (the frame waits for
`set_rdt()`'s flush), the upload has no gap above ~60 ms. A frame that could
never fit the ring is still dropped, or the queue would wait on it forever.
AARCH64 guests, and pool classes that ask for virtio-net, never had the
problem. The patch adds the trace event `e1000_receiver_no_buffers_queued`, so
`qemu-system-x86_64 -trace help` shows whether a binary carries it. The test
asks that of the binary the guest's QEMU process is actually running
(`/proc/<pid>/exe`). After an install, a pool guest started earlier keeps the
old binary until the pool restarts it. The test also checks that the guest's
NIC really is that e1000, and skips when the guest's QEMU lacks the patch.

**The hold is bounded, at 64 frames, and drops the OLDEST at the
bound** (`E1000_RX_HOLD_MAX`, through a `qemu_net_queue_set_max_len()` the
patch adds to the net layer). The first version held up to the net layer's
own cap of 10000 frames, and a held frame is a delayed one. An idle OVMF
guest takes ONE frame per 10 ms MNP poll, so a peer that sends faster built
a standing queue up to ~100 s deep. The pool hit it as
`reset failed | restore: the agent did not answer within 30 s` after
`test-http-rebind-storm-qemu.sh`: slirp keeps a storm's half-open
connections across `hostfwd_remove` and the snapshot-load (slirp is not in
the snapshot) and retransmits their SYNs into the restored guest, and the
agent's /ping SYN waited behind them. The second version bounded the hold
at 32 but dropped the NEW frame at the bound: a fresh frame arriving just
after a burst was the one lost (a SYN then waits out slirp's retransmits,
~6 s), and 32 was too small for a 64 KiB upload burst (4-5 frames dropped,
a 1-1.5 s stall). No drop policy helps a flood that never stops and
outruns the guest's drain: each delivers the same fraction of frames. A
drop at the bound is invisible to the guest and on a `filter-dump`
capture: the e1000's QOM property `x-rx-hold-drops` (read with QMP
`qom-get`) counts them, and the trace event `qemu_net_queue_cap_drop`
names each. `test-e1000-upload-stall-qemu.sh` fails an upload that made
the bound drop anything, and a connection opened right after a burst that
waited too long for the guest (the second version's failure); it fails
outright on a binary without the counter. (`test-pool-storm-qemu.sh`,
which failed on the first version, went with the Python pool service in
P7.)

**Why the virtio-net one** (`0004`, applied after `0003`, whose
`qemu_net_queue_set_max_len()` it uses). virtio-net never DROPPED a frame
its ring had no buffer for -- `virtio_net_receive` returns 0 and the net
layer holds it -- but the hold was the net layer's cap of 10000 frames,
the e1000's first version again. The pool (axlvmpool) hit it on a
restored AARCH64 guest after `test-http-rebind-storm-qemu.sh`: slirp
retransmitted the storm's half-open SYNs into the guest, the queue grew
to ~100 s deep at the guest's 100 frames/s drain, and the agent's `/info`
went unanswered for 232 s with the vCPU at 2-5%. `0004` bounds each queue
pair at `VIRTIO_NET_RX_HOLD_MAX` (64) and drops the OLDEST at the bound,
counted in `x-rx-hold-drops` on the `virtio-net-device` (under
`virtio-net-pci`, its `virtio-backend` child). AAVMF's VirtioNetDxe keeps
64 rx buffers posted, so a running guest's ring takes slirp's bursts
before anything is held; 64, not 32, for a driver that posts fewer (the
patch's comment has the measurements). `test-virtio-net-rx-hold-qemu.sh`
(AARCH64; the e1000 test's body, `lib/nic-rx-hold-lib.sh`) checks it: a
SYN behind a 2000-frame burst reached a paused-then-resumed guest in
~640 ms, against no answer within 10 s unbounded; it skips on a binary
without the trace event `virtio_net_rx_no_buffers_queued`.

**Why the iPXE ROM.** QEMU 10.0.0's `pc-bios/efi-e1000.rom` and
`efi-e1000e.rom` are built from an iPXE older than upstream commit
e10a40d41f ("[efi] Avoid dropping below TPL as at entry to iPXE"). Its
`efi_currticks()` (`roms/ipxe/src/interface/efi/efi_timer.c`) calls
`RestoreTPL(TPL_APPLICATION)` then `RaiseTPL(TPL_CALLBACK)` on every timer
read, so pending `TPL_CALLBACK` events run INSIDE SNP calls. MnpDxe's
`MnpSystemPoll` then re-enters `MnpReceivePacket` nested and corrupts its
buffer lists. Under load, typically after a pool guest's snapshot restore, a
DEBUG OVMF ASSERTs. A release OVMF spins a vCPU at 100% with a dead NIC, and
the pool agent stops answering. The x64 guests' NIC is e1000 (above), and
iPXE's ROM is the driver OVMF binds to it, so every x64 guest is exposed;
virtio-net guests load no iPXE. The fix is a ROM built from iPXE v1.21.1 or
later, which restores the TPL it was entered at. Both distribution families
this tree is developed on package one:

| Family | Package | ROMs | iPXE they carry |
|--------|---------|------|-----------------|
| Fedora / RHEL / AlmaLinux | `ipxe-roms-qemu` | `/usr/share/ipxe/qemu/efi-e1000.rom`, `efi-e1000e.rom` (symlinks into `/usr/share/ipxe.efi/`) | `1.0.0+ (de8a0821)` on AlmaLinux 10: a tarball build, which iPXE versions 1.0.0, naming its commit |
| Debian / Ubuntu | `ipxe-qemu` | `/usr/share/qemu/efi-e1000.rom`, `efi-e1000e.rom` | `1.21.1+git-20250829.969ce2c55+dfsg-3ubuntu2` on Ubuntu 26.04 |

With them, the same load shows no nesting, no ASSERT, and a vCPU near 9%.
The newer iPXE still posts 8 rx descriptors on a 16-entry ring
(`INTEL_RX_FILL`), so the e1000 patch above is still needed: its ring fills
just as often (measured with its trace event during
`test-e1000-upload-stall-qemu.sh`).

`ninja install` in the QEMU build, or any rebuild that installs
`share/qemu`, puts the stock ROMs back. Install the distribution's over them
(again after every such rebuild):

```bash
scripts/qemu-patches/install-ipxe-roms.sh <qemu-install>
```

It judges each candidate before copying it, and copies the first judged
fixed over `<qemu-install>/share/qemu/efi-<nic>.rom` atomically (a copy and
a rename; copied rather than linked, because a package update can move the
file). With neither package installed it refuses, names them, and changes
nothing. `--from DIR` looks somewhere else.

**How a ROM is judged.** The iPXE version is in the ROM's EFI driver, which
is UEFI-compressed (the EFI image header's compression type 1), so nothing in
the ROM file itself says it. `test/integration/lib/efi-rom-image.py` cuts the
x64 driver out, expands it with its own port of EDK2's
`BaseUefiDecompressLib` (no `TianoCompress`: Ubuntu packages none), and reads
the version string iPXE keeps after its short name. A version from v1.21.1 on
(the first release holding e10a40d41f) is fixed and an older one stale --
QEMU 10.0.0's are `1.20.1+ (g4bd0)`. A tarball build reports `1.0.0` whatever
it is (iPXE's `src/Makefile` versions only a git checkout), so its version
cannot tell; it is judged by the commit it names, against a short list of
commits checked to descend from e10a40d41f (`FIXED_COMMITS` in that script:
`de8a0821` for now), and an unlisted one is unknown. A version, not a list of
sha256s, so a distribution's rebuild of a fixed iPXE passes without the tree
learning its bytes; the list exists only for the one case a version cannot
answer.

A QEMU reads the ROM when it starts, so a running guest keeps the old one,
and so does a pool guest restored from a snapshot taken before the swap (the
ROM's code is in the snapshot's RAM): discard those snapshots.
`test-qemu-ipxe-rom.sh` fails when the QEMU `find_qemu` resolves would load
a stale ROM or one it cannot judge (it asks the binary for its data
directories with `-L help`), passes on a fixed one, and skips on an
unversioned build of a commit it does not know.
`test/harness/test_efi_rom_image.py` holds the decompressor to EDK2's output
on vectors and on each of these ROMs a host has:

| ROM | sha256 | iPXE |
|-----|--------|------|
| stock `efi-e1000.rom` (QEMU 10.0.0) | `f37222fcdf0481bfbaf7a16d9aaf740aeb41d3d24c187801eb6e9a628cec0fc8` | `1.20.1+ (g4bd0)`, stale |
| stock `efi-e1000e.rom` (QEMU 10.0.0) | `102c20348be2d0ebe45a77b076b31848182c2f7b4364775b6bc2ece6e97b4024` | `1.20.1+ (g4bd0)`, stale |
| AlmaLinux 10 `8086100e.rom` (`efi-e1000.rom`) | `6a96abd6265172b16e5963bea3f96a8cb89876d8f01a4ac0a6f731d123e99158` | `1.0.0+ (de8a0821)`, fixed |
| AlmaLinux 10 `808610d3.rom` (`efi-e1000e.rom`) | `30beb76dfd5496a3bd4c864952d7eccfe9a05df349c844ddebb9abbf3690a0ac` | `1.0.0+ (de8a0821)`, fixed |
| Ubuntu 26.04 `efi-e1000.rom` | `73e68ac2bde85830847d087724f848f286d3691ae2440100a5a13e7337100c40` | `1.21.1+git-20250829.969ce2c55+dfsg-3ubuntu2`, fixed |
| Ubuntu 26.04 `efi-e1000e.rom` | `906f3dda016547c44608cd1ed7c8192d7dc15e536571324ceab1367ac86abe3a` | `1.21.1+git-20250829.969ce2c55+dfsg-3ubuntu2`, fixed |

---

## Standalone EFI debugging

Use this when you can boot the EFI directly without DHCP / network
setup (most unit-test EFIs, pure-CPU tests, mem/data tests).

```bash
QEMU_BIN=<qemu-src>/build/qemu-system-x86_64 \
OVMF_CODE=<uefi-ws>/build/firmware/OVMF_CODE.fd \
OVMF_VARS=<uefi-ws>/build/firmware/OVMF_VARS.fd \
./scripts/run-qemu.sh --gdb --background \
    --serial-log /tmp/srv.log --debugcon /tmp/dc.log \
    build/x64-debug/AxlTestCpuIdle.efi
```

Flags:

| Flag | Effect |
|------|--------|
| `--gdb [PORT]` | Expose QEMU GDB stub on `tcp::PORT` (default 1234), free-running boot |
| `--gdb-halt` | With `--gdb`, also pass `-S` (halt before instruction 0) — for SecMain/PEI debugging |
| `--debugcon FILE` | Capture the firmware's DEBUG output: X64, OVMF's port 0x402 (required for `gdb-syms.py` to recover module load addresses); AARCH64, the guest's debug UART, which every AARCH64 guest has (without the flag its log is `<serial-log>-firmware-debug.log` beside `--serial-log`, or `firmware-debug.log` in the run's temp or `--state-dir` directory) |

Notes:

- `--gdb` drops `-enable-kvm` / `-cpu host` from the QEMU command —
  KVM is incompatible with single-stepping early boot instructions.
  TCG is slower but needed for breakpoint reliability.
- The `Loading driver at 0x... NAME.efi` lines do NOT appear on the
  regular serial console for this OVMF build — they only land on
  port 0x402, which `--debugcon` captures. A booted X64 run has no such
  port unless asked (each byte written to it is a VM exit); every POOLED X64
  guest has it (`qemu_fw_debug_uart`, `--state-dir`), its log the guest's
  `firmware-debug.log`, and a pooled run reads and surfaces its own part of
  it exactly as an AARCH64 run reads its debug UART (below).
- AARCH64 guests get a SECOND serial port for the firmware's DEBUG output
  (`qemu_fw_debug_uart` in `scripts/axl-common.sh`), booted and pooled
  alike: the bundled ArmVirtQemu firmware sends DEBUG, ASSERTs included, to
  it, so the console carries no DEBUG output. It logs at ERROR level -- no
  `Loading driver` lines. A CPU exception is split: the `<type> Exception
  at ...` header (Synchronous, SError, IRQ, FIQ) stays on the console, the
  registers, backtrace and stack dump go to the debug UART. When a run hit
  an ASSERT or an exception, run-qemu.sh prints the debug UART's log after
  the app's output as `[firmware-debug] ...` lines, and common-test.sh
  appends it to a foreground run's `TEST_LOG` under `--- firmware debug
  UART ---` (a background run's log is live: read `TEST_FW_DEBUG_LOG`) --
  so `rsod-decode` input is still where you look for it.

---

## Tests that need a DEBUG OVMF

(How the ordinary firmware and the UEFI Shell are chosen is
[AXL-Firmware.md](AXL-Firmware.md).)

A few integration tests boot a DEBUG build of OVMF on purpose: its pool is
cleared when freed and its ASSERTs are compiled in, so a use-after-free
faults instead of landing quietly (`test-stderr-stale-qemu.sh`, the
`test-console-device-*-qemu.sh` group). They all find it through ONE
function, `find_debug_ovmf` in `scripts/axl-common.sh`:

| Setting | Where it looks |
|---------|----------------|
| `AXL_OVMF_DEBUG_DIR=DIR` | `DIR/OVMF_CODE.fd` + `DIR/OVMF_VARS.fd`, and nowhere else |
| unset, `EDK2_DIR` set | `$EDK2_DIR/Build/OvmfX64/DEBUG_GCC5/FV`, then the next rows |
| unset | the axl-firmware releases installed in `$XDG_DATA_HOME/axl-firmware/` (an absolute `XDG_DATA_HOME`, else `$HOME/.local/share`), newest first by version: the first whose `manifest.json` records a DEBUG X64 image with ASSERTs compiled in and freed memory cleared (the CODE and VARS its manifest names); then the next row |
| unset | `$HOME/uefi/Build/OvmfX64/DEBUG_GCC5/FV` -- neither `$HOME` default is searched when `HOME` is unset |

**`OVMF_CODE`/`OVMF_VARS` are REMOVED as overrides for these tests.** They
used to pick the DEBUG firmware for the console-device group; they no longer
do, and there is no alias -- one knob is the design. Use
`AXL_OVMF_DEBUG_DIR`. (`OVMF_CODE`/`OVMF_VARS` still choose the ordinary
firmware for `run-qemu.sh` and every other test, as above.)

When it finds none, the message names every place it looked and why each
had none -- `missing`, `unreadable` (this account cannot read it, which is
not the same as absent), `no CODE file` or `no VARS file`; for a release,
why its manifest does not qualify (`its x64 image is RELEASE, not DEBUG`,
`no manifest.json`, `manifest.json is unreadable (...)`, ...), or `not read`
when the selector itself could not run (no `python3`, or it failed).

Without one such a test SKIPs (exit 77). `scripts/release-suite.sh` sets
`AXL_REQUIRE_DEBUG_OVMF=1`, which makes it FAIL instead, so a release is
never certified by a run that skipped it -- set `AXL_OVMF_DEBUG_DIR` on any
machine (or runner account) that certifies one.
`test-debug-ovmf-discovery.sh` pins all of this.

---

## Live integration-test debugging

Use this when the bug only reproduces under the actual harness (DHCP
running, MNP/Ip4/TcpDxe bound, host-side curl traffic).

```bash
QEMU_BIN=... OVMF_CODE=... OVMF_VARS=... \
TEST_QEMU_GDB=1234 TEST_QEMU_DEBUGCON=/tmp/dc.log \
    ./test/integration/test-http.sh
```

The two `TEST_QEMU_*` env vars are read by `common-test.sh` and
add `-gdb` / the firmware's debug port (X64: `-chardev
file,...,append=on -device isa-debugcon,iobase=0x402,...`, added at
launch) to the harness's QEMU command without changing any other test
behaviour. `TEST_QEMU_DEBUGCON` also names the
log the harness's ASSERT checks read (`TEST_FW_DEBUG_LOG`): on AARCH64 the
debug UART's, on X64 the debugcon's. Without it the log is
`$TEST_TMPDIR/firmware-debug.log` on AARCH64 and on a pooled X64 guest
(which always has the port, and serves `TEST_QEMU_DEBUGCON` too); a booted
X64 guest then has none. The test still runs to
completion (or timeout); attach GDB during the test phase.

---

## Symbol loading: `scripts/gdb-syms.py`

GDB needs to know the runtime image base of every module it has
symbols for. The debugcon log tells us those bases. The script:

```bash
./scripts/gdb-syms.py /tmp/dc.log \
    --build-dir <uefi-ws>/Build/OvmfX64/DEBUG_GCC5/X64 \
    --axl-build-dir build/x64-debug \
    > /tmp/syms.gdb
```

reads the debugcon log, finds the matching `<NAME>.debug` for every
loaded driver/PEIM, computes the runtime `.text` VMA, and prints
`add-symbol-file` lines to stdout. Pass `--axl-build-dir` to also
load AXL test EFIs (which use a different `.text` offset than EDK2
modules — the script reads it from the sibling `.so`).

Then attach GDB:

```bash
gdb -nx \
  -ex 'set pagination off' \
  -ex 'target remote :1234' \
  -ex 'source /tmp/syms.gdb'
```

`source /tmp/syms.gdb` only does the symbol loading. It does not set
breakpoints or continue. You drive the rest interactively.

---

## Profiling: `scripts/profile-qemu.sh`

When QEMU is pegged at 100% and you want to know **where** the app is spinning
— without adding any instrumentation — sample it. `profile-qemu.sh` boots the
app under the `--gdb` stub, periodically interrupts the guest, records the call
stack, symbolizes it against the app's DWARF (via `gdb-syms.py`), and reports
where the CPU actually was. It is the "perf record/report" for a UEFI app.

```bash
./scripts/profile-qemu.sh [options] <app.efi> [app args...]
```

| Option | Default | Effect |
|--------|---------|--------|
| `--arch X64\|AARCH64` | `X64` | target arch (selects `build/<arch>-debug`) |
| `--samples N` | 200 | number of stack samples |
| `--port N` | 1234 | GDB stub TCP port |
| `--build-dir DIR` | `build/<arch>-debug` | axl build dir holding the app's `.so` |
| `--interval S` | 0.05 | seconds between samples |
| `--out STEM` | `/tmp/axl-profile` | report path stem |
| `--ovmf-build-dir DIR` | (none) | also symbolize firmware frames |
| `--warmup S` | 90 | max wait for the app image to load (TCG boot is slow) |

Two reports land at `<STEM>`:
- `<STEM>.txt` — a flat profile (printed on completion): the hottest **leaf**
  frames (where the CPU was executing) and the hottest **stacks** (including
  callees).
- `<STEM>.folded` — collapsed stacks for FlameGraph:
  `flamegraph.pl < <STEM>.folded > profile.svg`.

**Up-front verdict.** Before sampling, it measures QEMU's host CPU over a 2 s window and prints it in cores — a spinning TCG vCPU pegs ~1.0 core, an idle/HLT-bound guest sits near 0. So a run leads with e.g. `QEMU host CPU: 0.02 cores (idle / HLT-bound — not spinning)`, telling you whether there is even a spin to find before you read the stacks.

**Reading the result.** A real spin shows a hot **app** leaf with a file:line:

```
Hot leaves (self — where the CPU was executing):
  self%   count  function
 100.0%      40  spin_compute        <- the busy loop, at cpu-spin-fixture.c:73
```

An **idle** app (correctly HLT-bound on a firmware wait) shows a hot
*unsymbolized* leaf and a note:

```
NOTE: the hottest frame is an unsymbolized address (firmware, not app code) —
the guest is most likely idle / HLT-bound...
```

so a raw-address leaf is itself the "not spinning in your code" signal. Pass
`--ovmf-build-dir <OvmfX64/DEBUG_GCC5/X64>` to name the firmware frames (e.g.
`CoreWaitForEvent`) when you want to see exactly which firmware wait it parks in.

**Notes.**
- The guest runs under **TCG** (the `--gdb` stub disables KVM), so it is
  slower than a normal run — pick an app duration that covers the sampling
  window. Sampling is statistical: more samples sharpen the picture.
- Reuses the same machinery as the rest of this doc (`run-qemu.sh --gdb
  --background`, `--debugcon`, `gdb-syms.py`); the sampler itself is
  `scripts/gdb-sample.py`, run under `gdb -batch`.
- Firmware stacks unwind unreliably (no frame pointers in firmware); trust the
  **leaf** line there, not the deep stack.


## Common breakpoints

### AXL code

| Function | File | Notes |
|----------|------|-------|
| `axl_tcp_close` | src/net/axl-tcp-sync.c | Sync close path |
| `axl_loop_dispatch_event` | src/loop/axl-loop.c | Per-event dispatch |
| `axl_backend_event_create` | src/backend/native/axl-backend-native-event.c | Wraps gBS->CreateEvent |
| `axl_backend_event_close_dbg` | src/backend/native/axl-backend-native-event.c | Wraps gBS->CloseEvent + records double-close ring |

### EDK2 firmware

| Function | File | Purpose |
|----------|------|---------|
| `CoreSignalEvent` | MdeModulePkg/Core/Dxe/Event/Event.c:526 | Implementation behind gBS->SignalEvent |
| `CoreCloseEvent`  | MdeModulePkg/Core/Dxe/Event/Event.c | Implementation behind gBS->CloseEvent |
| `CoreWaitForEvent`| MdeModulePkg/Core/Dxe/Event/Event.c | gBS->WaitForEvent — useful for HLT-vs-spin debugging |
| `Tcp4Close`       | NetworkPkg/TcpDxe/TcpMain.c:467 | EFI_TCP4_PROTOCOL.Close entry |
| `SockClose`       | NetworkPkg/TcpDxe/SockInterface.c:866 | Parks token in `Sock->CloseToken` |
| `TcpSetState`     | NetworkPkg/TcpDxe/TcpMisc.c:798 | Logs every state transition with `-DDEBUG_NET` |
| `SockConnClosed`  | NetworkPkg/TcpDxe/SockImpl.c:1011 | Calls `SIGNAL_TOKEN(CloseToken, EFI_SUCCESS)` |
| `SIGNAL_TOKEN`    | NetworkPkg/TcpDxe/SockImpl.h:23 | Macro: `Token->Status=...; gBS->SignalEvent(Token->Event)` |

---

## Worked example: tracing a TCP close

Set breakpoints to trace the entire close path with one curl
request. Each breakpoint prints state and continues, so the test
still runs at near-normal speed:

```
b axl_tcp_close
  commands
    silent
    printf "axl_tcp_close sock=%p tcp4=%p\n", sock, sock->tcp4
    cont
  end

b TcpSetState
  commands
    silent
    printf "TcpSetState Tcb=%p  state %d -> %d  CloseToken=%p\n", \
           Tcb, Tcb->State, State, Tcb->Sk->CloseToken
    cont
  end

b SockConnClosed
  commands
    silent
    printf "SockConnClosed Sk=%p CloseToken=%p Event=%p\n", \
           Sock, Sock->CloseToken, \
           Sock->CloseToken \
             ? ((SOCK_COMPLETION_TOKEN *)Sock->CloseToken)->Event : 0
    cont
  end

c
```

Then trigger one curl from the host. The output bisects the four
likely TCP-close failure modes:

- `axl_tcp_close` fires but no `TcpSetState` follows: driver isn't
  receiving the FIN-ACK (MNP/Ip4 not pumping).
- `TcpSetState` runs but never reaches `TCP_CLOSED` (state 7 in
  `mTcpStateName`): peer didn't reply, or our FIN was queued
  unflushed.
- `TCP_CLOSED` reached AND `SockConnClosed` fires but our wait
  still times out: `Sock->CloseToken` cleared via a race, or the
  Event handle differs from the one we passed in.
- `SockConnClosed` fires with the right Event but our wait still
  times out: someone closed the event between our `gBS->CreateEvent`
  and `Tcp4Close`. Add `b CoreSignalEvent if UserEvent ==
  <our_handle>` to confirm.

---

## Limitations and gotchas

- **No KVM under `--gdb`.** TCG is ~5-10x slower; budget extra time
  for boot. Tests that pass under KVM may time out under TCG.
- **Watchpoints are slow.** Hardware watchpoints work but each
  memory access traps. Use sparingly; prefer source breakpoints.
- **Symbol load is one-shot.** If new modules load AFTER you
  `source /tmp/syms.gdb`, regenerate the script and `source` it
  again. The dispatcher loads most DXE modules in one batch
  pre-shell, so this rarely bites.
- **AXL EFI symbols depend on the matching build.** `gdb-syms.py`
  reads the `.so` next to the `.efi` for the `.text` offset; if
  you rebuild (`scripts/axl-build.sh tests`) between attaching and
  re-attaching, regenerate.
- **Stripped EDK2 modules.** A handful of modules (notably
  `CpuDxe_<GUID>.debug`) ship with a GUID-suffixed filename. The
  script handles this with a `<NAME>_*.debug` glob fallback;
  watch for any "missing .debug for: ..." comments at the end of
  the generated script.

---

## See also

- `BISECT-PLAN.md` (root, working file) — current open
  investigation: TCP close-event hangs in test-http.sh.
- [src/event/README.md](../src/event/README.md) — AxlCancellable /
  AxlWait / AxlEvent design.
- [docs/AXL-Concurrency.md](AXL-Concurrency.md) — TPL contracts and
  the loop's idle path.
