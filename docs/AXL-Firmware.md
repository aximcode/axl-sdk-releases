# The firmware a QEMU guest boots

How `run-qemu.sh` (and so `axl run-qemu`, the integration tests and the
Python pool's guests) chooses the UEFI firmware and the UEFI Shell, and what
changed when the firmware moved from distribution OVMF/AAVMF to the
`aximcode/axl-firmware` releases (edk2-stable202611-r3 as of 2026-11-26).
The code is `find_firmware`, `find_debug_ovmf` and `find_shell_efi` in
`scripts/axl-common.sh`, with `scripts/axl-firmware-select.py`; the rule is
shared with axlvmpool, whose pool boots the same image.

## Which firmware: `find_firmware`

In order, the first that answers:

1. **`OVMF_CODE`/`OVMF_VARS`** (X64) or **`AAVMF_CODE`/`AAVMF_VARS`**
   (AARCH64): an explicit choice, used as given.
2. **`axlvmpool firmware --arch ARCH`**, when axlvmpool is on `PATH`: its
   own discovery (the same descriptors, plus its catalog of known-bad
   builds), so a booted guest and a pooled one boot the same image. Its
   answer is exactly one line `code<TAB>vars<TAB>how`; exit 2 (no such verb)
   or 4 (none found) means our own rule decides; exit 5 (its config file,
   `~/.config/axlvmpool/config.toml`, does not load) is an ERROR naming its
   line -- that file may pin the firmware, so none is chosen around it;
   anything else is warned and our own rule decides. Bounded at 30 s.
3. **QEMU's firmware descriptors** (`docs/interop/firmware.json`, as libvirt
   reads them), judged by FEATURE, not by filename alone. Directories, most
   specific first; a descriptor's basename in an earlier one hides the same
   name in every later one:
   - `$XDG_DATA_HOME/axl-firmware/descriptors` -- where an axl-firmware
     release installs (an absolute `XDG_DATA_HOME`, else
     `$HOME/.local/share`);
   - `$XDG_DATA_HOME/axlvmpool/firmware/descriptors` -- axlvmpool's former
     own build (edk2-stable202602), kept so an existing install still works;
   - `$XDG_CONFIG_HOME/qemu/firmware`, `/etc/qemu/firmware`, the in-use
     QEMU's `share/qemu/firmware`, `/usr/share/qemu/firmware`;
   - then, as candidates of the same rule, the images no descriptor names:
     a distribution's fixed paths, then QEMU's bundled `edk2-*-code.fd`.

   The rule keeps a `uefi` descriptor for the arch and machine
   (`pc-q35-*`, `virt-*`, matched literally), flash, split, raw, whose files
   exist; it drops secure-boot, enrolled-keys, requires-smm, intel-tdx,
   amd-sev-snp and host-uefi-vars images; on AARCH64 a `verbose-static`
   image comes first; then the lowest filename. The image must also carry
   **VirtioFsDxe** (a lease's share, `--mount`) and **VirtioGpuDxe** (the
   display), read from its own firmware volumes. RHEL-family OVMF/AAVMF
   lack VirtioFsDxe; a booted run then takes the best image anyway and
   WARNS naming what it lacks (`--fallback`); the pool stays strict.
4. **The fixed paths**, first present -- only when the rule could not
   answer at all: nothing to read, no `python3`, or the selector failed
   (said). When the rule answered "none qualified", that is the answer: an
   error naming each candidate's reason, never a fixed image the rule just
   rejected.

**`AXL_FIRMWARE_SEARCH=DIR[:DIR...]`** pins the search to those descriptor
directories alone, for a reproducible run or a test: no axlvmpool, no fixed
path, no QEMU-bundled Shell, no packaged Shell. Every way of not answering is
a refusal.

### Reading an image's drivers

`axl-firmware-select.py` walks the image (scripts/extract-fv-shell.py's
walker, the one Python firmware-volume walker; the C twin is `src/fw/`) and
judges it by the rule axlvmpool's golden fixtures pin
(`test/integration/fixtures/firmware-volumes/expected-drivers.txt`,
vendored from axlvmpool -- that repository is canonical):

- no FFS2/FFS3 firmware volume anywhere: `cannot parse: no firmware volume`;
- every required driver found: it qualifies, whatever else was not read;
- a driver not found and some part not read -- a Tiano-compressed section, a
  GUID-defined section of an unknown codec that needs processing, an LZMA
  section that does not decode or decodes past the budget (64 MiB a
  section, 128 MiB an image), a malformed structure: `cannot parse <image>:
  <the first such part>`, never "lacks";
- otherwise: `lacks <drivers>`.

Erased free space (an all-0xFF file header) ends a volume's files: its
attribute byte, 0xFF, has the LARGE_FILE bit set, and reading it as a large
file once made real AAVMF look malformed. What each image holds is cached
in `~/.cache/axl/firmware-drivers`, keyed by path, size, mtime and the
walker's own digest.

## The DEBUG OVMF: `find_debug_ovmf`

The tests that need freed pool cleared and ASSERTs compiled in find it in
one place: `AXL_OVMF_DEBUG_DIR`, else `$EDK2_DIR`'s build tree, else an
installed axl-firmware release whose `manifest.json` records a DEBUG X64
image with `asserts_compiled` and `clear_memory` (newest release first by
version), else `$HOME/uefi`'s build tree. See docs/DEBUGGING.md, "Tests
that need a DEBUG OVMF".

## Which Shell: `find_shell_efi`

A Shell from one firmware booted on another can hang before its banner, so
a Shell is only ever its own firmware's:

1. `$EDK2_DIR`'s Shell build, when set;
2. the Shell the firmware's axl-firmware release SHIPS -- only when the
   release's `manifest.json` names that code image and lists the Shell with
   a sha256 the file matches (never a bare `Shell_<ARCH>.efi` beside the
   firmware: the old extraction wrote that name, and it would outlive every
   rebuild);
3. one extracted from THIS firmware before, cached under its key (path,
   size, mtime): beside it when that directory is writable, else in
   `~/.cache/axl/`;
4. extracted now from the firmware's own volumes (the native fwtool, else
   the Python walker, else `uefiextract`); only when it holds none
   readable, QEMU's bundled firmware's Shell (cached under that image's
   key) -- not under `AXL_FIRMWARE_SEARCH`;
5. a distribution-packaged Shell -- last, and not under the pin.

No Shell is a named error from `run-qemu.sh`, not a boot that waits: the
202602+ firmware has no built-in "EFI Internal Shell" boot option, so the
staged `startup.nsh` needs one on the boot disk.

## Installing an axl-firmware release

Releases are public: `https://github.com/aximcode/axl-firmware/releases/
download/<tag>/<asset>`, each with a `SHA256SUMS`. Today a release is
installed with axl-firmware's own `build.sh install --from <tag|tarball>
[--sha256 HEX] [--prefix DIR]`, into `$XDG_DATA_HOME/axl-firmware/<tag>/`
with its descriptors in `$XDG_DATA_HOME/axl-firmware/descriptors/`
(installing one release removes the others' descriptors, not their files).
An `axl firmware install` on the SDK's toolchain installer (a pinned
sha256, the same neutral path) is planned, not yet built.

## What changed with edk2-stable202602 and later

- **Larger console modes.** TerminalDxe offers 80x25, 80x50, 100x31,
  128x40, 160x42 and 240x56 and starts in the largest: serial 240x56, x64
  with a display 160x42 (the intersection with the graphics console). A
  test must READ the size (or set it) rather than assume 80x25 or 100x31.
  A console device joining ConOut picks the largest mode again, so a
  `mode C R` must come AFTER every device has joined (for sshd: after its
  session attaches).
  An interactive `run-qemu.sh -i` fits the console to the user's terminal:
  the largest of the firmware's modes for the run's display that the
  terminal holds (by area: a 130x50 terminal gets 128x40, not 80x50), from
  the release manifest's measured list
  (`images.<dir>.measured.text_modes.<display>`), with the host's scroll
  region set to the same rows. A custom `--nsh` sets no mode, so the scroll
  region follows the mode the firmware starts in (the list's `current`). A
  firmware with no measured list keeps the earlier rule: 100x31, or 80x25 on
  a terminal under 31 rows; a manifest that cannot be read, or a selector
  that fails, is warned and then takes the same rule.
- **The front page after Shell `exit`**: `PcdBootManagerMenuFile` is UiApp.
- **AARCH64's boot disk is an explicit `virtio-blk-pci`, created before any
  NIC** (`qemu_boot_disk_args`). A legacy `-drive` is realised after every
  `-device`, so test NICs took the lower PCI slots and the firmware tried
  PXE on them first. There is no `bootindex`: with a QEMU boot order,
  edk2's ConnectDevicesFromQemu connects ONLY the listed devices, and its
  BootOrderComplete drops the rest. X64 keeps the legacy `-drive` (AHCI at
  0x1f, which keeps the default CD-ROM the pool's disc feature needs). On
  an axlvmpool-pooled AARCH64 guest the share is then `FS1:`, not `FS0:`.
- **Serial Ctrl-C needs 202611-r2.** Upstream 184fb6b1 (first in
  edk2-stable202608) made TerminalDxe match a key notify's shift state
  exactly; the Shell registers its Ctrl-C break with CONTROL held, and a
  serial line carries no shift state, so a serial Ctrl-C never broke a
  running command (it was seen only when something read the key, tens of
  seconds later). axl-firmware's patch 0004 matches a shift-less control
  character 0x01-0x1A -- except BS, TAB, LF and CR -- to a Ctrl-only
  registration. A serial Ctrl-S pauses output from 202611-r3: on r2 a serial
  0x13 reached the Shell's Ctrl-S notify (it registers 0x13 with CONTROL
  too), but the notify paused output only for 's' with CONTROL, which a
  serial line cannot send; r3 maps a serial 0x13 to that case too. The
  notify only sets the Shell's halt flag: the Shell's NEXT output -- at a
  prompt, the echo of the next key typed, which still reaches the command
  line -- waits for one more key, which resumes it and is consumed.
- **A freed key notify is not the firmware's to prevent.** A keyboard the
  console-device take-over evicted keeps the notifies an exited Shell
  registered; the take-over removes them (`forget_split_notifies`,
  src/util/axl-console-device.c). That removal is REQUIRED: with it
  removed, typing still faults on 202611-r2 and r3, so patch 0004's
  narrower matching is no protection (test-sshd-remote-exit-qemu.sh).
- **AARCH64's serial terminal is VT-UTF8 from 202611-r3**, as X64's is
  (ArmVirtQemu defaults to VT100). DEL is Backspace there now, and a
  non-ASCII character goes out as UTF-8 rather than as its low byte or `?`
  (docs/ROADMAP.md, "Upstream EDK2 defect", for the VT100 behaviour).
- **VirtioFsDxe serialises its requests from 202611-r3** (patch 0011,
  FAT's EFI_LOCK model): a file read from a TPL_CALLBACK timer no longer
  corrupts or wedges a Shell request on a virtio-fs volume, and a file call
  above TPL_CALLBACK ASSERTs on a DEBUG image, as on FAT.
  docs/AXL-Test-Guest-Pool-Design.md, "The share cannot take a read from a
  timer callback", has the defect.
- **`reconnect -r` with an accepted TCP connection open returns from
  202611-r3** (patch 0013: TcpDxe's accepted socket now holds its IP child
  as the DXE core expects). Upstream TcpDxe still hangs: src/net/README.md,
  "Known firmware limit".
- **AARCH64 under `-cpu max` needs 202611.** edk2's LPA2 support
  (90771630, edk2-stable202511) hangs under `max`; b8df7d9c fixes it, in
  edk2-stable202605 and later.
- **X64 is built for baseline x86-64 from r2.** r1's X64 images were built
  with `-march=x86-64-v3` (the build host's gcc default) and used
  BMI1/BMI2/MOVBE/LZCNT, which fault on pre-Haswell CPUs and under TCG with
  an older `-cpu` -- `axl-emulate --cpu-from-fixture` builds a
  `qemu64`-based one. r2 pins `-march=x86-64`, and every release is scanned
  for v2+ instructions.

## QEMU 10.2.1 and io_uring

QEMU 10.2.1 with io_uring can lose a main-loop wakeup during synchronous
virtio-gpu requests, and the guest stalls until some other fd event
(fixed in QEMU 10.2.2: 961fcc0f22 and 2ae361ef1d). RHEL 10 sets
`kernel.io_uring_disabled=2`, so QEMU uses epoll there, as on our
self-hosted CI runner. On an Ubuntu host (or a GitHub-hosted runner) with
QEMU 10.2.1 and `--gpu`, set `sysctl kernel.io_uring_disabled=2`.

## Guest RAM and /dev/shm

A guest's RAM is a file in `/dev/shm` (virtio-fs needs shared memory), and a
snapshot reads every page of it -- which, on a shared tmpfs mapping,
allocates even a page never written -- so every pool guest holds its whole
RAM there once booted. `/dev/shm` has its own size (half of RAM by
default): when it is full, a fault on it is SIGBUS, not an OOM kill, and on
2026-11-25 31 pool guests died that way mid-`savevm`.
