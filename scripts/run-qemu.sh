#!/bin/bash
# axl-desc: boot a .efi under QEMU + OVMF (-i, --mount, --gdb, --net)
# Run a .efi binary in QEMU and show its output.
#
# Uses the project's QEMU/firmware discovery infrastructure from
# axl-common.sh. Serial output is captured, ANSI codes stripped,
# and the application's stdout/stderr displayed cleanly.
#
# Usage: ./scripts/run-qemu.sh [OPTIONS] <file.efi> [args...]
#
# Options:
#   --arch X64|AARCH64    Architecture (default: X64)
#   --timeout SECS        Bound on the guest's startup script (default: 15;
#                         +10 on AARCH64). In the foreground it counts from
#                         the sentinel the staged startup.nsh echoes first,
#                         NOT from QEMU's start: the firmware boot before it
#                         has its own bound, --boot-timeout, so a boot slowed
#                         by host load cannot eat the script's time. A run
#                         with no sentinel staged (--boot-target) has nothing
#                         to split on: --timeout bounds its whole run. In
#                         --background mode it is the guest's whole lifetime,
#                         boot included (the launcher wraps QEMU with
#                         `timeout` so an abandoned process can't camp on
#                         hostfwd ports forever). Pooled: the lease's exec,
#                         which boots nothing. On expiry the guest is killed
#                         and the run reports what it printed (exit 0).
#   --boot-timeout SECS   Bound on the firmware boot, QEMU's start to the
#                         sentinel (default: 60; 120 on AARCH64, which is
#                         TCG on an x86 host). A guest that never reaches it
#                         is killed and the run FAILS (exit 1), saying so --
#                         unless the Shell launcher started and the Shell
#                         banner never followed: that is retried without the
#                         launcher as soon as the banner is overdue (a
#                         quarter of this bound). Foreground only (see
#                         --timeout). A foreground run ended by a signal (a
#                         caller's own `timeout`) says which phase it was in,
#                         for how long, and how the console ended.
#   --raw                 Show full serial log (including firmware boot)
#   --screenshot FILE     Capture framebuffer screenshot (PNG/PPM)
#   --gpu                 Wire a virtual GPU device into the machine
#                         so the guest firmware exposes a GOP for any
#                         axl_gfx_*-using app. Required on AARCH64
#                         (`virt` machine has no default display);
#                         harmless on X64. --screenshot implies this.
#   --no-gpu / --headless Give the guest NO graphics adapter, so OVMF
#                         exposes no GOP and axl_gfx_available() is false.
#                         For logic/compute-only test runs: skips the
#                         render pipeline (faster) and side-steps a false
#                         CPU-spike from incidental full-screen rendering.
#                         Mutually exclusive with --gpu/--screenshot/
#                         --display/--gui (they need a framebuffer).
#   --gui / --display gtk Open a GTK window for the guest's GOP framebuffer
#                         (implies --gpu; serial stays on this terminal).
#                         Rides X11 forwarding (ssh -Y + XQuartz). NOTE:
#                         GTK over remote X11 (e.g. XQuartz) often fails to
#                         repaint the framebuffer — prefer --vnc-reverse.
#   --vnc [N]             Serve VNC on display :N (default :1, TCP 5901);
#                         connect a viewer in (tunnel the port if remote).
#   --vnc-reverse HOST:PORT
#                         Connect OUT to a VNC viewer running in listen
#                         mode at HOST:PORT — the window auto-appears on
#                         the client with no per-run reconnect. Best path
#                         for live GOP viewing over SSH/Tailscale. All
#                         three imply --gpu and have no timeout.
#   --net                 Enable user-mode networking (virtio-net)
#   --hostfwd H:G         Forward host port H to guest port G (repeatable).
#                         H may be `auto` to have a verified-free host port
#                         claimed for you and reported as HOSTFWD_<G>=<port>.
#                         Pooled: added to the leased guest on 127.0.0.1
#                         (see "Pooled mode").
#   --extra FILE          Stage additional .efi file on disk (repeatable)
#   --setvar NAME=VALUE    `set` a shell variable before the app (repeatable)
#   --sendkey "K K ..."   With --screenshot: inject QEMU monitor key tokens
#                         (e.g. "h i spc t h e r e", "ctrl-s", "ret") once
#                         the app is up, then capture — for "screenshot the
#                         app after input X". Repeatable; auto-adds a USB
#                         keyboard on aarch64.
#   --holdkey "QCODE:MS"  With --screenshot: hold a USB key down for MS ms via
#                         QMP (reproduces UsbKbDxe typematic "bounce"). Auto-adds
#                         a USB keyboard. Pair with --serial-log. Repeatable.
#   --reboot              A guest-initiated reset re-POSTs the same VM
#                         (disk image + OVMF vars pflash persist) instead
#                         of exiting QEMU. Off by default. Bound a reset
#                         loop with --timeout.
#   --nsh FILE            Use custom startup.nsh instead of auto-generated
#   --name NAME           The guest's process name: argv[0] qemu-x64/NAME
#                         (qemu-aa64/ on AARCH64), for ps and top -c.
#                         Default: AXL_QEMU_NAME, else AXL_TEST_PROFILE_NAME,
#                         else the app's basename, else `shell`
#   --no-name             Keep the QEMU binary's path as argv[0]
#   --background          Launch QEMU in background, print PID. The caller
#                         owns the guest from the QEMU_PID= line; if this
#                         script dies before printing it, the guest goes too
#   --serial-log FILE     Save serial output to FILE
#   --monitor-socket PATH With --background: HMP monitor on a UNIX socket for
#                         the guest's life (MONITOR_SOCKET=PATH is printed)
#   --qmp-socket PATH     With --background: the same for QMP (QMP_SOCKET=)
#   --gdb [PORT]          Expose QEMU GDB stub on tcp::PORT (default 1234).
#                         Boot runs free; attach with
#                         `gdb -ex 'target remote :PORT'` and `interrupt`
#                         when ready. Implies a long timeout under
#                         --background. Add --gdb-halt to start with -S
#                         (guest halted before instruction 0).
#   --gdb-halt            With --gdb, also start with -S (guest halted).
#                         Useful for breaking inside SecMain or PEI.
#   --debugcon FILE       Capture the firmware's DEBUG output. X64: OVMF's
#                         port 0x402 -- required for gdb-syms.py to recover
#                         module load addresses. AARCH64: the guest's debug
#                         UART, which every AARCH64 guest has (the bundled
#                         firmware sends DEBUG there, so the console carries
#                         no DEBUG output); without --debugcon its log is
#                         beside --serial-log as <name>-firmware-debug.log, in
#                         --state-dir, else in the run's temp dir. A
#                         foreground or pooled run that hit a firmware ASSERT
#                         or exception (whose header alone is the console's;
#                         its registers are DEBUG) prints the log after the
#                         app's output as "[firmware-debug] ..." lines, and
#                         --raw no longer shows the firmware's DEBUG on
#                         AARCH64. --background prints FIRMWARE_DEBUG_LOG=;
#                         with no --serial-log that file is in the run's temp
#                         dir, gone with the guest, as its serial log is.
#                         X64 with --state-dir (a pooled guest's launch)
#                         always has the 0x402 port, its log in the state dir
#                         (or at --debugcon FILE); a booted X64 run has it
#                         only with --debugcon, and prints none of it. A
#                         pooled X64 run's ASSERT is printed as AARCH64's.
#   -i, --interactive     Hand the host TTY to QEMU so keystrokes reach the
#                         guest. Use for "press a key to exit" stubs and
#                         other apps that need real user input. Disables
#                         the timeout, the CPU-spike sampler, and the
#                         ANSI-stripping post-filter. Mutually exclusive
#                         with --background and --screenshot. Ctrl-A C
#                         drops into the QEMU monitor; Ctrl-A X quits.
#                         The guest console is fitted to the terminal:
#                         the largest of the firmware's text modes it
#                         holds (_rq_console_fit); with --nsh, the
#                         host's scroll region follows the firmware's own.
#   --mount DIR[:TAG]     Expose host directory DIR to the guest as a
#                         virtiofs volume (UEFI fsN: after `map -r`).
#                         Requires virtiofsd, /dev/shm, and an OVMF
#                         build that includes VirtioFsDxe (or a
#                         standalone VirtioFsDxe.efi alongside the
#                         firmware build). Default volume tag: hostfs.
#   --workload SHAPE      'idle' (default) keeps the CPU-spike check; 'compute'
#                         swaps it for a --max-duration budget
#   --max-duration SECS   Fail (exit 9) if the run exceeds SECS
#   --no-cpu-warn         Disable the CPU-spike check (on by default in the
#                         default + --screenshot modes; samples QEMU's host
#                         CPU after the firmware-boot warm-up and, on a
#                         sustained spin, prints a WARN line AND fails the run
#                         with exit 8 — guest failure/timeout take precedence).
#   --cpu-threshold N     Spike threshold in cores (default 1.5).
#   --cpu-sustain SECS    Sustain duration in seconds (default 2).
#
# Pooled mode (docs/AXL-Test-Guest-Pool-Design.md §6.9). Inside a lease --
# AXL_POOL_AGENT set: the test declared guest=<class> and the runner leased
# it under `axlvmpool lease` -- a run whose machine IS the lease's class does not
# boot. It gives each call a fresh machine, as a boot does: the guest as the
# pool granted it, or -- once anything has used it (the guest-used mark,
# axl-common.sh axl_pool_guest_used) -- restored to its clean snapshot
# (`axlvmpool restore`). It stages the app, the --extra
# files and pci-ids.json5 into a directory of its own in the lease's share,
# and runs the script a boot's startup.nsh would (@echo -off, the --setvar
# lines, the sentinel, the app or the --nsh script) through the agent, its
# output on the guest's console (`axlvmpool exec --console`).
#   Same output: the console from the sentinel, ANSI-stripped and filtered as
#   a boot's serial log is. --raw and --serial-log: the console from the
#   run's start (there is no firmware boot to show).
#   Same exit codes: 0, 1, 2, 8 (the CPU-spike check samples the leased
#   guest's QEMU, AXL_POOL_QEMU_PID, with no boot warm-up), 9.
#   The machine must be the lease's class's, fact for fact: `axlvmpool lease`
#   exports the class's run-qemu.sh options (test/pool/classes.toml, its args
#   then its arch's) as AXL_POOL_CLASS_ARGS, one per line; they are parsed,
#   after the `--net` every pooled guest has, by this script's own option
#   loop, and compared with the run's: --bridges, the NIC (model, --nic-no-rom,
#   --mac), --gpu (or --screenshot/--display, which imply it), --no-gpu,
#   --cpu, --mem, each --guestfwd and each --qemu-arg in order. A run with no
#   NIC option and no --bridges is the bare machine and compares as `--net`
#   (every class has the agent's NIC). So plain is a bare run or `--net`;
#   standard is `--bridges --net` with its NIC (X64: --nic-model e1000); a
#   one-off class (`extends`, its own args) is the run naming exactly those.
#   The first fact that differs is said, and the run boots. So does a lease
#   with no AXL_POOL_CLASS_ARGS.
#   --background runs on the lease too (2026-11-14): the console is handed to
#   a Shell (`axlvmpool console`), the share found in THAT Shell's mapping table
#   by the device path the agent's `map -sfo` gives it, the run's script
#   typed there by full path (`axlvmpool type`), and its sentinel waited for
#   within --boot-timeout -- a booted --background guest runs its startup
#   script on the console's Shell and leaves its prompt, and so does this.
#   It prints QEMU_PID= (the run's stand-in, `axlvmpool console --watch`: it
#   ends when the hand-over does -- a typed `exit`, a reset, QEMU gone -- or
#   at --timeout, and killing it ends the run; the guest is restored by the
#   next run or the release), GUEST_QEMU_PID= (the leased guest's QEMU, to
#   sample; booted, the QEMU process under QEMU_PID='s `timeout`),
#   SERIAL_LOG=, SERIAL_SOCKET=, FIRMWARE_DEBUG_LOG= (AARCH64, as booted) and
#   TMPDIR=; no QEMU_BIN=.
#   SERIAL_LOG is the console from the hand-over on, raw, written as it
#   comes -- and EMPTY with --serial-socket, as a booted run's is (its serial
#   goes to the socket). --timeout is the run's lifetime, as booted, but
#   counted from the sentinel: a lease has no boot to spend it on.
#   --serial-socket is a UNIX socket (socat) that behaves as QEMU's server
#   socket: one listener for the run's life, one client at a time (a connect
#   meanwhile waits in the backlog, as QEMU queues it); the first client
#   reads the console from the hand-over (a booted guest waits for it,
#   wait=on), a later one from its accept; a client's EOF, a half-close too,
#   ends its connection (QEMU disconnects on one). A stale file at the path
#   is removed first. What clients write is typed into the guest by ONE loop
#   for the run, in order, one `axlvmpool type` call a read (~0.2 s apiece),
#   only while the run is live; a refused one ends the run.
#   A failure after the console was handed over (no sentinel, the app not
#   found, the console log gone) restores the guest before the run boots, so
#   the app is not left running on it as well.
#   The run takes the lease's live-run marker (.rq-bg-live in the share,
#   axl-common.sh's AXL_POOL_BG_MARKER) BEFORE its restore, under a lock on
#   the share directory, and its owner holds it until nothing of the run is
#   left: meanwhile any other pooled run-qemu.sh call in the lease boots,
#   saying so, and common-test.sh's pooled test_run_* FAILS (a restore would
#   end the run) -- each after waiting up to 5 s for it to clear, since a run
#   its caller has just killed holds it while its owner stops (the wait
#   comes after every other decision: a run that boots anyway does not pay
#   it). The marker holds "<pid> <starttime>"; a hand-over to the owner that
#   fails ends the attempt (the run boots, said). A marker whose pid is no longer a run-qemu.sh --background
#   is stale and ignored. A --background --nsh ending in `reset -s` boots
#   (its reset is the run's end, which a lease cannot give).
#   --mount DIR pools on a mount class's lease (2026-11-29; axlvmpool item
#   51): AXL_POOL_MOUNT_HOST_DIR, the guest's fs1: as a boot's --mount is
#   (AXL_POOL_MOUNT_VOLUME; another volume, a lease with none, or DIR:TAG
#   boots). After the restore the run fills it from DIR. A foreground run
#   then makes the guest's changes in DIR -- added, changed, removed since
#   the fill, nothing else, so the host's own writes to DIR meanwhile stay --
#   and FAILS (exit 1) when it cannot; a pool failure copies nothing back.
#   (Kind, size, mtime, ctime and mode decide "changed"; where both wrote a
#   path the guest wins; a directory comes back as one, not its mode or
#   times. A DIR that is, or is inside, the lease's mount boots.)
#   A --background run's caller reads the mount live: it prints MOUNT_DIR=
#   (booted, DIR itself) and copies nothing back; the console Shell must map
#   the mount fs1: too.
#   --tpm (and --tpm-state DIR) pools on a lease whose QEMU reports a
#   tpm-tis (query-tpm over the lease's QMP: a TPM class's, axlvmpool item
#   53), else boots, said. The lease's TPM is its snapshot's: every run meets
#   the same seeds (the same EK), nothing a run writes reaches the next, and
#   DIR is not used.
#   What is not the machine but the way a run is driven boots exactly as
#   before: --screenshot and the input options, --display/--vnc, -i,
#   --gdb,
#   --monitor-socket/--qmp-socket, --reboot, --boot-target, --shell,
#   --qcow2/--state-dir/--hostfwd-bind, --tap; and no app; an
#   --arch other than the lease's; QEMU_DRYRUN; AXL_RUN_QEMU_POOL=0; the
#   test's own pooled background run live (AXL_POOL_BG_LIVE, common-test.sh:
#   the restore would end its server); a lease with no AXL_POOL_QMP, or a
#   --hostfwd that is not HOST:GUEST port numbers, for a run that forwards.
#   --hostfwd pools (2026-11-16): with --net, as booted, each forward is added
#   to the leased guest after the restore (which drops every earlier run's)
#   and before anything of the run starts -- HMP `hostfwd_add net0
#   tcp:127.0.0.1:H-:G` through `axlvmpool qmp`, common-test.sh's shape. `auto`
#   claims its port as booted and says it the same way: `[run-qemu]
#   HOSTFWD_<G>=<port>` on stderr once every forward is in, and under
#   --background `HOSTFWD_<G>=<port>` on stdout after SERIAL_LOG=. QEMU
#   refusing one (a host port another process holds) fails the run as a
#   booted refusal does: exit 1, the same `ERROR: run-qemu.sh[ --background]
#   — QEMU refused its network device: ...` report, a TIMING line mode=pooled
#   rc=1 -- never a boot, which would hide it. No answer (or another one) is a
#   pool failure: the run boots. The forward stays on the guest until the next
#   run's restore or the release (a foreground run's host port is held until
#   then; booted, QEMU's exit frees it). A pool failure after a forward went
#   in restores the guest again, and the boot forwards the SAME port, said
#   once.
#   A --nsh script pools only when its first non-blank line is `@echo -off`
#   (a boot echoes every command before it; a comment first also boots). That line, a following `fs0:` and `cd \`, and a
#   last `reset -s` are the boot's boilerplate, dropped. It boots when what
#   remains has a `reset` or `exit` line, names fs0: (not the run's disk on a
#   leased guest), or changes to a volume's root (`cd \...`).
#   As on a boot disk: the run's directory is the Shell's `path` (a boot's is
#   its disk's root), each staged .efi is also there as .EFI (the Shell looks
#   a bare `tool` up as tool.EFI; the share is case-sensitive, FAT is not),
#   and only a run whose script had `fs0:` -- or an app run -- enters its
#   directory (a boot's script has no current directory before `fs0:`).
#   What still differs, so a test that depends on it stays booted: the
#   machine has the agent's NIC (its network stack started) and the share;
#   `ls` of the run's directory lists the .EFI copies; an app that resets the
#   machine reboots the leased guest rather than ending a QEMU of its own.
#   A pool failure -- the restore refused or failed (a service older than the
#   op answers unknown-op), the agent could not run the script, no sentinel
#   on the console -- boots the run instead: never its verdict.
#   Said, never to the caller (46 tests parse stdout+stderr): the TIMING line
#   says mode=pooled, and a run booted inside a lease says why, as
#   `run-qemu: booted inside a <class> lease: <reason>`, both to
#   $AXL_TEST_TIMING_LOG (else a terminal).
#
# Examples:
#   ./scripts/run-qemu.sh hello.efi
#   ./scripts/run-qemu.sh hello.efi world
#   ./scripts/run-qemu.sh --arch AARCH64 hello.efi
#   ./scripts/run-qemu.sh --raw hello.efi
#   ./scripts/run-qemu.sh driver.efi          # auto-detects driver, uses "load"
#   ./scripts/run-qemu.sh --net --hostfwd 18080:8080 axl-webfs.efi serve -p 8080
#   ./scripts/run-qemu.sh --net --hostfwd 18080:8080 --background axl-webfs.efi serve

set -euo pipefail

source "$(dirname "$0")/axl-common.sh"

# Answered before anything else parses argv, so `--version` never has to
# survive a positional-hungry option loop. See axl-common.sh.
axl_handle_version "run-qemu" "$@" && exit 0

ARCH="X64"
TIMEOUT=15
BOOT_TIMEOUT=""   # --boot-timeout; default by arch, set once ARCH is final
RAW=false
# Sentinel echoed at the top of the staged startup.nsh so the non-raw output
# filter knows where the app's output begins. It used to anchor on the Shell's
# "...to continue." startup-countdown prompt, but the AXL shell launcher skips
# that countdown (-delay 0), so this explicit marker replaces it (the countdown
# prompt is kept as a fallback anchor for a launcher-less direct-Shell boot).
APP_OUTPUT_SENTINEL="$AXL_APP_OUTPUT_SENTINEL"
SCREENSHOT=""
# --gpu wires a virtual GPU device into the QEMU machine so the guest
# firmware (OVMF) initializes a GOP for axl_gfx_*.  Needed for any
# AARCH64 visual demo — the `virt` machine has no default display
# device.  Harmless on X64 (q35 already provides GOP); the extra
# device is a no-op there.  --screenshot implies --gpu automatically.
ENABLE_GPU=false
# --no-gpu / --headless gives the guest NO graphics adapter, so OVMF exposes no
# GOP and axl_gfx_available() is false — for logic/compute-only test runs that
# skip the render pipeline (faster, and side-steps an incidental full-screen
# render tripping the CPU-spike gate). Opt-in; mutually exclusive with the
# framebuffer modes below.
NO_GPU=false
NET=false
NIC_MODEL=""        # default chosen later (virtio-net-pci); --nic-model overrides
MAC_ADDR=""         # --mac XX:XX:XX:XX:XX:XX (HF4: replay a captured NIC MAC)
CPU_SPEC=""         # --cpu SPEC (HF4: replay a captured CPU model, e.g. qemu64,family=6)
NO_PS2=false        # --no-ps2: no i8042 PS/2 controller (X64; virt has none)
USB_KEYBOARD=false  # --usb-keyboard: a USB keyboard on its own xHCI (implied by --holdkey, and by --sendkey on AARCH64)
FIRMWARE_KIND=""    # --firmware default|debug (debug: find_debug_ovmf's DEBUG OVMF, X64)
HOSTFWDS=()
GUESTFWDS=()        # --guestfwd SPEC, each appended to the slirp netdev
HOSTFWD_CHOSEN=()   # HOSTFWD_<guest>=<host> for each --hostfwd auto:<guest>
EXTRA_FILES=()
# Shell variables to `set` before the app runs, as NAME=VALUE. Exists so a test
# can opt INTO verbosity instead of the library shouting by default: AXL reads
# AXL_LOG_LEVEL through the Shell protocol, so `--setvar AXL_LOG_LEVEL=debug`
# makes debug-level lines observable in the serial log for the one run that
# needs them. Repeatable.
SETVARS=()
# --qemu-arg STRING: one literal QEMU command-line token, appended
# verbatim (NOT word-split). Repeatable — pass one --qemu-arg per token,
# e.g. `--qemu-arg -device --qemu-arg virtio-foo,bar=1`. Appending
# verbatim (no word-split) is what lets a token contain spaces — e.g. a
# device spec whose path has a space (`...,mem-path=/my dir/x.bin`) — so
# programmatic callers like axl-emulate can inject HF device args safely.
EXTRA_QEMU_ARGS=()
# --reboot: let a guest-initiated reset re-POST the same VM (same disk
# image, same OVMF vars pflash) instead of ending the run. OFF by
# default — every mode except --screenshot passes -no-reboot, and
# callers rely on "QEMU exited" as the observable signal that the guest
# reset itself.
REBOOT=false

CUSTOM_NSH=""
QEMU_NAME=""          # --name: the guest's process name (see _RQ_NAMED)
QEMU_NAME_OFF=false   # --no-name: keep the binary's path as argv[0]
BACKGROUND=false
SERIAL_LOG=""
SERIAL_LOG_RAW=""
SERIAL_SOCKET=""
# --monitor-socket / --qmp-socket (--background only): a caller-owned HMP /
# QMP socket for a guest the caller drives for its whole life (screendump on
# demand, sendkey, input-send-event), reported back as MONITOR_SOCKET= /
# QMP_SOCKET= next to QEMU_PID=.
MONITOR_SOCKET=""
QMP_SOCKET=""
GDB_PORT=""
GDB_HALT=false
DEBUGCON_LOG=""
EFI_FILE=""
BOOT_TARGET=false   # --boot-target: stage the app AS \EFI\BOOT\BOOTx64.EFI (the
                    # default boot loader) instead of launching it from a shell's
                    # startup.nsh — so there is NO parent shell above it. Matches
                    # how a console-hosting app (axterm, SoftBMC) really ships.
EFI_ARGS=()
SENDKEY_SEQ=""   # space-separated QEMU monitor key tokens to inject (--screenshot)
SENDKEY_AFTER="" # ERE the guest must print on serial before --sendkey types
SENDKEY_SETTLE_MS=""  # trailing settle after the last key (default 1500)
SCREENSHOT_AFTER=""   # ERE the guest must print (post-injection) before capture
SCREENSHOT_AFTER_COUNT="" # wait for the Nth match, not the first (default 1)
SENDMOUSE_SEQ="" # space-separated "fx,fy[,click]" absolute-pointer moves (--screenshot, QMP)
HOLDKEY_SEQ=""   # space-separated "qcode:ms" held keypresses (--screenshot, QMP)
# CPU-spike detection knobs come from axl-common.sh; the KVM/TCG-aware threshold,
# warm-up and warn carve-out are applied by cpu_policy_init "$ARCH" below (after
# --arch is known). --cpu-threshold / --no-cpu-warn / --cpu-report still override,
# because cpu_policy_init only fills a value a flag has not already set.
# WORKLOAD picks WHICH gate applies to this run (see the case below): `idle`
# keeps the CPU-sustain check, `compute` swaps it for a --max-duration budget.
WORKLOAD="${WORKLOAD:-idle}"
INTERACTIVE=false
# --display BACKEND (or --gui = gtk): open a real graphical window for the
# guest's GOP framebuffer instead of running headless. Over SSH this rides
# X11 forwarding (ssh -Y + an X server like XQuartz on the client), so the
# window pops up on the client's screen. Implies --gpu. gtk is the only
# backend the bundled QEMU builds with today.
DISPLAY_BACKEND=""
MOUNT_DIR=""
MOUNT_TAG_DEFAULT="hostfs"   # a lease's mount has the pool's tag: only this pools
MOUNT_TAG="$MOUNT_TAG_DEFAULT"
# --tpm / --tpm-state DIR: a TPM 2.0 (tpm-tis; tpm-tis-device on AARCH64) over
# a swtpm the run starts, its state in DIR (kept across runs) or the run's
# temp dir. SWTPM_BIN is the swtpm found for it.
TPM_ENABLED=false
TPM_STATE=""
SWTPM_BIN=""
# --qcow2: the vars pflash and the boot disk on qcow2, so a snapshot captures
# the UEFI variables and the disk (the guest pool restores both per lease).
QCOW2=false
# --hostfwd-bind ADDR: the address every forwarded host port listens on
# (default: every interface, QEMU's own default).
HOSTFWD_BIND=""
# --state-dir DIR: with --qcow2, the qcow2 vars and disk live in DIR and
# outlive the run, so a new QEMU can restore from them (the pool's cold start).
STATE_DIR=""
MEM="512M"            # guest RAM (also used for memory-backend-file size)
BRIDGES=false         # --bridges boots the standard guest (the integration tests')
TAP_IFACE=""          # --tap <ifname>: bridge the NIC to a host tap (real net)
                      # instead of SLIRP user-mode (real DHCP/ICMP; needs the
                      # tap pre-created + owned by the qemu user)

# Hardware-fixture platform-identity injection (SMBIOS / ACPI / SPD /
# TPM / IPMI) is NOT handled here — it lives in scripts/axl-emulate,
# which builds the QEMU device args from a fixture and passes them via
# --qemu-arg. run-qemu.sh is a generic launcher. See the HF design doc's
# 2026-06-08 architecture decision.

# The parse loop below shifts every argument away, so keep a verbatim copy for
# the shell-launcher fallback retry near the end of this script. Set by
# stage_boot_shell; initialized here because --boot-target never calls it.
ORIG_ARGV=("$@")
SHELL_LAUNCHER_STAGED=false
SHELL_LAUNCHER_PATH=""

# _rq_machine_sig: the machine the parsed options ask for, one fact per line
# in a fixed order -- what pooled mode compares with the lease's class (its
# options parsed by this same loop: _rq_class_sig). The way a run is DRIVEN
# (screenshots, sockets, --background...) is not here; pooled mode refuses
# those separately.
_rq_machine_sig() {
    local a nic=none gpu=false
    [[ "$NET" == true ]] && nic="${NIC_MODEL:-virtio-net-pci}"
    [[ "$ENABLE_GPU" == true || -n "$SCREENSHOT" || -n "$DISPLAY_BACKEND" ]] && gpu=true
    printf '%s\n' "bridges=$BRIDGES" "nic=$nic" "nic-no-rom=${NIC_NO_ROM:-false}" \
        "mac=$MAC_ADDR" "gpu=$gpu" "no-gpu=$NO_GPU" "cpu=$CPU_SPEC" "mem=$MEM" \
        "firmware=$(_rq_firmware_kind)" "usb-keyboard=$(_rq_usb_keyboard)" \
        "tablet=$(_rq_tablet)" "rel-mouse=$(_rq_rel_mouse)" "ps2=$(_rq_ps2)"
    for a in ${GUESTFWDS[@]+"${GUESTFWDS[@]}"}; do printf 'guestfwd=%s\n' "$a"; done
    for a in ${EXTRA_QEMU_ARGS[@]+"${EXTRA_QEMU_ARGS[@]}"}; do printf 'qemu-arg=%s\n' "$a"; done
}

# _rq_firmware_kind: the firmware a run boots, as a machine fact -- debug for
# --firmware debug, or for an OVMF_CODE naming the very build find_debug_ovmf
# finds (how a test asked for it before the option); custom:<path> for any
# other OVMF_CODE (which no class names, so such a run boots); else default.
_rq_firmware_kind() {
    if [[ "$FIRMWARE_KIND" == debug ]]; then
        echo debug
    elif [[ -n "${OVMF_CODE:-}${OVMF_VARS:-}" ]]; then
        # Both files are the firmware: a VARS of the caller's own beside the
        # default CODE is another machine too (its variables boot differently).
        if find_debug_ovmf 2>/dev/null && [[ "${OVMF_CODE:-}" == "$DEBUG_OVMF_CODE" \
                && ( -z "${OVMF_VARS:-}" || "$OVMF_VARS" == "$DEBUG_OVMF_VARS" ) ]]; then
            echo debug
        else
            echo "custom:${OVMF_CODE:-default}:${OVMF_VARS:-default}"
        fi
    else
        echo default
    fi
}

# _rq_usb_keyboard: whether the machine has the USB keyboard -- asked for, or
# added because the run holds a key (UsbKbDxe's typematic repeat; the PS/2
# path has none) or types on AARCH64 (virt has no PS/2 controller).
_rq_usb_keyboard() {
    if [[ "$USB_KEYBOARD" == true || -n "$HOLDKEY_SEQ" \
          || ( -n "$SENDKEY_SEQ" && "$ARCH" == AARCH64 ) ]]; then
        echo true
    else
        echo false
    fi
}

# _rq_ps2: the PS/2 controller as a machine fact -- off (--no-ps2, X64), needed
# (keys typed on X64 with no USB keyboard: they go to PS/2), else any. Not an
# equality fact: a run that does not type takes a class with or without one
# (_rq_machine_diff). AARCH64's virt has none either way: any.
_rq_ps2() {
    if [[ "$ARCH" == AARCH64 ]]; then
        echo any
    elif [[ "$NO_PS2" == true ]]; then
        echo off
    elif [[ -n "$SENDKEY_SEQ" && "$(_rq_usb_keyboard)" == false ]]; then
        echo needed
    else
        echo any
    fi
}

# _rq_tablet: whether the machine has the absolute virtio tablet run-qemu.sh
# adds for a headless --sendmouse's absolute steps (their abs events reach
# nothing without it).
_rq_tablet() {
    if [[ -z "$DISPLAY_BACKEND" && "$(_rq_mouse_has abs)" == true ]]; then echo true; else echo false; fi
}
# _rq_rel_mouse: whether the machine has the relative virtio mouse run-qemu.sh
# adds for a headless --sendmouse's rel:/wheel: steps. (A live display adds
# its own usb-mouse, but takes no --screenshot, so no step is injected there.)
_rq_rel_mouse() {
    if [[ -z "$DISPLAY_BACKEND" && "$(_rq_mouse_has rel)" == true ]]; then echo true; else echo false; fi
}
# _rq_mouse_has abs|rel: whether --sendmouse has an absolute step (fx,fy) or
# a relative one (rel:DX,DY or wheel:N).
_rq_mouse_has() {
    local m
    for m in $SENDMOUSE_SEQ; do
        case "$m" in
            rel:*|wheel:*) [[ "$1" == rel ]] && { echo true; return; } ;;
            *)             [[ "$1" == abs ]] && { echo true; return; } ;;
        esac
    done
    echo false
}
# _rq_mouse_bind: the relative virtio mouse's binding to the display (the
# GPU run-qemu.sh adds for --gpu/--screenshot, id axl_display), when there is
# one: a display= option, else nothing.
_rq_mouse_bind=""
# _rq_mouse_inject DELAY: --sendmouse's steps, in command-line order, through
# _rq_ise (the caller's: one QMP input-send-event per argument, its
# arguments object) -- an absolute move (and its click) to the tablet, a
# relative move and each wheel notch to the relative mouse, DELAY seconds
# after each step, then the settle before the capture. A relative step's
# events name the display the mouse is bound to (the device block's note:
# `device` names a console, and its bound handler takes the event first), so
# a wheel's btn events, which the tablet takes too, reach the mouse; an
# absolute step names nothing, as it always did, and only the unbound
# tablet takes it. A notch is a press and a release of wheel-down (N > 0) or
# wheel-up, a beat apart, so the firmware reports each as a frame of its own
# (QEMU's virtio-mouse sends REL_WHEEL -1 / +1 on the press).
_rq_mouse_inject() {
    local delay="$1" m fx fy click vx vy dx dy n k btn dev_rel=""
    [[ -n "$_rq_mouse_bind" ]] && dev_rel=',"device":"axl_display"'
    for m in $SENDMOUSE_SEQ; do
        case "$m" in
            rel:*)
                IFS=',' read -r dx dy <<< "${m#rel:}"
                _rq_ise "{\"events\":[{\"type\":\"rel\",\"data\":{\"axis\":\"x\",\"value\":$dx}},{\"type\":\"rel\",\"data\":{\"axis\":\"y\",\"value\":$dy}}]$dev_rel}"
                ;;
            wheel:*)
                n="${m#wheel:}" btn=wheel-down
                if (( n < 0 )); then btn=wheel-up n=$(( -n )); fi
                for (( k = 0; k < n; k++ )); do
                    _rq_ise "{\"events\":[{\"type\":\"btn\",\"data\":{\"button\":\"$btn\",\"down\":true}}]$dev_rel}"
                    sleep 0.15
                    _rq_ise "{\"events\":[{\"type\":\"btn\",\"data\":{\"button\":\"$btn\",\"down\":false}}]$dev_rel}"
                    sleep 0.15
                done
                ;;
            *)
                IFS=',' read -r fx fy click <<< "$m"
                vx=$(awk "BEGIN{printf \"%d\", $fx*32767}")
                vy=$(awk "BEGIN{printf \"%d\", $fy*32767}")
                if [[ "$click" == click ]]; then
                    _rq_ise "{\"events\":[{\"type\":\"abs\",\"data\":{\"axis\":\"x\",\"value\":$vx}},{\"type\":\"abs\",\"data\":{\"axis\":\"y\",\"value\":$vy}}]}" \
                        "{\"events\":[{\"type\":\"btn\",\"data\":{\"button\":\"left\",\"down\":true}}]}" \
                        "{\"events\":[{\"type\":\"btn\",\"data\":{\"button\":\"left\",\"down\":false}}]}"
                else
                    _rq_ise "{\"events\":[{\"type\":\"abs\",\"data\":{\"axis\":\"x\",\"value\":$vx}},{\"type\":\"abs\",\"data\":{\"axis\":\"y\",\"value\":$vy}}]}"
                fi
                ;;
        esac
        sleep "$delay"
    done
    sleep 1.5   # let the app process the motion + repaint before capture
}


# _rq_class_sig: _rq_machine_sig of the lease's class -- its options
# (AXL_POOL_CLASS_ARGS, one per line) after the `--net` its agent is reached
# by, parsed by this script's own loop in a run of its own -- with nothing
# of this run's environment that shapes a machine (NIC_NO_ROM, an env knob
# too), and its complaints kept out of the caller's output (a failure is the
# reason the run then boots with). A lease whose agent is on a SOCKET
# (AXL_POOL_AGENT_SOCKET, no AXL_POOL_AGENT: a class reached on the serial
# channel alone) has no NIC of the pool's: its NICs, if any, are the class's
# own set (axlvmpool.toml `nics`), which no option names -- so no `--net`.
_rq_class_sig() {
    local -a cargs=() net=(--net)
    [[ -n "$AXL_POOL_CLASS_ARGS" ]] && mapfile -t cargs <<< "$AXL_POOL_CLASS_ARGS"
    axl_agent_on_socket && net=()
    env -u NIC_NO_ROM -u OVMF_CODE -u OVMF_VARS _AXL_RQ_MACHINE_SIG=1 \
        bash "${BASH_SOURCE[0]}" --arch "$ARCH" ${net[@]+"${net[@]}"} ${cargs[@]+"${cargs[@]}"} 2> /dev/null
}

# _rq_machine_diff: the first fact in which the parsed run's machine differs
# from the lease's class's, as "the run has X, the class Y" ("nothing" past
# the end of either); nothing printed when they are the same. A run with no
# NIC option and no --bridges is the bare machine, which every class whose
# agent is on TCP has the agent's NIC beside, so it compares as `--net` (a
# socket agent's class has none: _rq_class_sig). Returns 2 when there is no
# class to compare with (AXL_POOL_CLASS_ARGS unset) or its options cannot be
# read. common-test.sh asks the same question of a pooled test's own QEMU
# arguments (_AXL_RQ_MACHINE_SIG=compare).
_rq_machine_diff() {
    local csig i
    local -a mine=() theirs=()
    [[ -n "${AXL_POOL_CLASS_ARGS+set}" ]] || return 2
    if ! csig=$(_rq_class_sig) || [[ -z "$csig" ]]; then return 2; fi
    mapfile -t theirs <<< "$csig"
    mapfile -t mine < <(
        # The bare machine is the class's with the agent's NIC -- when the
        # agent HAS one (not a socket agent: _rq_class_sig).
        [[ "$NET" != true && "$BRIDGES" != true ]] \
            && ! axl_agent_on_socket && NET=true
        _rq_machine_sig
    )
    for (( i = 0; i < ${#mine[@]} || i < ${#theirs[@]}; i++ )); do
        # ps2: a run that asks for none takes only a class with none; one
        # that types on it refuses a class with none; anything else fits.
        if [[ "${mine[i]:-}" == ps2=* && "${theirs[i]:-}" == ps2=* ]]; then
            case "${mine[i]#ps2=}/${theirs[i]#ps2=}" in
                off/off | any/* | needed/any) continue ;;
            esac
        fi
        if [[ "${mine[i]:-}" != "${theirs[i]:-}" ]]; then
            printf 'the run has %s, the class %s\n' "${mine[i]:-nothing}" "${theirs[i]:-nothing}"
            return 0
        fi
    done
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --arch)       ARCH="$2"; shift 2 ;;
        --timeout)    TIMEOUT="$2"; shift 2 ;;
        --boot-timeout) BOOT_TIMEOUT="$2"; shift 2 ;;
        --raw)        RAW=true; shift ;;
        --screenshot) SCREENSHOT="$2"; shift 2 ;;
        --gpu)        ENABLE_GPU=true; shift ;;
        --no-gpu|--headless) NO_GPU=true; shift ;;
        --display)    DISPLAY_BACKEND="$2"; shift 2 ;;
        --gui)        DISPLAY_BACKEND="gtk"; shift ;;
        --vnc)
            # Optional display number (default :1 → TCP 5901). QEMU serves
            # VNC; a viewer connects in (tunnel the port for a remote host).
            if [[ $# -ge 2 && "$2" =~ ^[0-9]+$ ]]; then
                DISPLAY_BACKEND="vnc=:$2"; shift 2
            else
                DISPLAY_BACKEND="vnc=:1"; shift
            fi ;;
        --vnc-reverse)
            # HOST:PORT of a VNC viewer running in listen mode; QEMU
            # connects OUT to it (auto-appears, no per-run reconnect).
            DISPLAY_BACKEND="vnc=$2,reverse=on"; shift 2 ;;
        --net)        NET=true; shift ;;
        --tap)        TAP_IFACE="$2"; NET=true; shift 2 ;;
        --bridges)    BRIDGES=true; shift ;;
        --nic-model)  NIC_MODEL="$2"; NET=true; shift 2 ;;
        --mac)        MAC_ADDR="$2"; NET=true; shift 2 ;;
        --cpu)        CPU_SPEC="$2"; shift 2 ;;
        --firmware)   FIRMWARE_KIND="$2"; shift 2 ;;
        --usb-keyboard) USB_KEYBOARD=true; shift ;;
        --no-ps2)     NO_PS2=true; shift ;;
        --nic-no-rom) NIC_NO_ROM=true; NET=true; shift ;;
        --hostfwd)    HOSTFWDS+=("$2"); shift 2 ;;
        --guestfwd)   GUESTFWDS+=("$2"); NET=true; shift 2 ;;
        --mem)        MEM="$2"; shift 2 ;;
        --hostfwd-bind) HOSTFWD_BIND="$2"; shift 2 ;;
        --extra)      EXTRA_FILES+=("$2"); shift 2 ;;
        --setvar)
            # NAME=VALUE, checked here rather than silently emitting `set FOO
            # FOO` for a bare `--setvar FOO`.
            [[ "$2" == *=* ]] || { echo "ERROR: --setvar wants NAME=VALUE, got '$2'" >&2; exit 1; }
            SETVARS+=("$2"); shift 2 ;;
        --sendkey)    SENDKEY_SEQ+=" $2"; shift 2 ;;
        --sendkey-after) SENDKEY_AFTER="$2"; shift 2 ;;
        --sendkey-settle) SENDKEY_SETTLE_MS="$2"; shift 2 ;;
        --screenshot-after) SCREENSHOT_AFTER="$2"; shift 2 ;;
        --screenshot-after-count) SCREENSHOT_AFTER_COUNT="$2"; shift 2 ;;
        --sendmouse)
            # rel:DX,DY and wheel:N are checked here: they reach QMP as JSON
            # numbers, which QEMU's lexer refuses with a leading zero (the
            # step then does nothing, silently), and N notches take 0.3 s
            # each -- so plain integers, |DX|,|DY| <= 99999, 1 <= |N| <= 999.
            # An absolute step as it always was.
            case "$2" in
                rel:*|wheel:*)
                    if ! [[ "$2" =~ ^rel:-?(0|[1-9][0-9]{0,4}),-?(0|[1-9][0-9]{0,4})$ \
                            || "$2" =~ ^wheel:-?[1-9][0-9]{0,2}$ ]]; then
                        echo "ERROR: --sendmouse '$2': want FX,FY[,click], rel:DX,DY or wheel:N (DX, DY integers, |DX|,|DY| <= 99999; N an integer, 1 <= |N| <= 999)" >&2
                        exit 1
                    fi ;;
            esac
            SENDMOUSE_SEQ+=" $2"; shift 2 ;;
        --holdkey)    HOLDKEY_SEQ+=" $2"; shift 2 ;;
        --qemu-arg)   EXTRA_QEMU_ARGS+=("$2"); shift 2 ;;
        --reboot)     REBOOT=true; shift ;;
        --nsh)        CUSTOM_NSH="$2"; shift 2 ;;
        --name)       QEMU_NAME="$2"; shift 2 ;;
        --no-name)    QEMU_NAME_OFF=true; shift ;;
        --boot-target) BOOT_TARGET=true; shift ;;
        --shell)      SHELL_OVERRIDE="$2"; shift 2 ;;
        --background) BACKGROUND=true; shift ;;
        --serial-log) SERIAL_LOG="$2"; shift 2 ;;
        --serial-log-raw) SERIAL_LOG_RAW="$2"; shift 2 ;;
        --serial-socket) SERIAL_SOCKET="$2"; shift 2 ;;
        --monitor-socket) MONITOR_SOCKET="$2"; shift 2 ;;
        --qmp-socket) QMP_SOCKET="$2"; shift 2 ;;
        --gdb)
            # Optional numeric port arg; default 1234.
            if [[ $# -ge 2 && "$2" =~ ^[0-9]+$ ]]; then
                GDB_PORT="$2"; shift 2
            else
                GDB_PORT="1234"; shift
            fi
            ;;
        --gdb-halt)   GDB_HALT=true; shift ;;
        --debugcon)   DEBUGCON_LOG="$2"; shift 2 ;;
        --workload) WORKLOAD="${2:-}"; shift 2 ;;
        --max-duration) MAX_DURATION="${2:-}"; shift 2 ;;
        --no-cpu-warn) CPU_WARN=false; shift ;;
        --cpu-report) CPU_REPORT=true; shift ;;
        --cpu-threshold) CPU_THRESHOLD="$2"; shift 2 ;;
        --cpu-sustain) CPU_SUSTAIN="$2"; shift 2 ;;
        -i|--interactive) INTERACTIVE=true; shift ;;
        --qcow2) QCOW2=true; shift ;;
        --state-dir) STATE_DIR="$2"; shift 2 ;;
        --tpm) TPM_ENABLED=true; shift ;;
        --tpm-state) TPM_ENABLED=true; TPM_STATE="$2"; shift 2 ;;
        --mount)
            # Accept "DIR" or "DIR:tag" — tag is the UEFI volume label
            # virtiofs advertises (defaults to "hostfs"); rarely needed.
            if [[ "$2" == *:* ]]; then
                MOUNT_DIR="${2%:*}"
                MOUNT_TAG="${2##*:}"
            else
                MOUNT_DIR="$2"
            fi
            shift 2 ;;
        -h|--help)
            cat <<'HELP'
Usage: run-qemu.sh [OPTIONS] <file.efi> [args...]

Options:
  --arch X64|AARCH64       Architecture (default: X64)
  --timeout SECS           Bound on the guest's startup script, counted from
                           the sentinel the staged startup.nsh echoes first
                           -- not from QEMU's start (default: 15; +10 on
                           AARCH64). The boot before it has --boot-timeout.
                           With no sentinel staged (--boot-target) it bounds
                           the whole run. --background: the guest's whole
                           lifetime, boot included (QEMU wrapped in
                           timeout(1) so an abandoned guest cannot hold its
                           hostfwd ports). Pooled: the lease's exec (no
                           boot). On expiry the guest is killed and the run
                           prints what it got and exits 0.
  --boot-timeout SECS      Bound on the firmware boot (default: 60; 120 on AARCH64):
                           QEMU's start to the startup script's sentinel.
                           Generous on purpose: a loaded host or aarch64
                           under TCG boots slowly, and the script's time is
                           not spent on it. A guest that never reaches the
                           sentinel is killed and the run FAILS (exit 1),
                           naming this bound -- unless the Shell launcher
                           started and the Shell never did, which is retried
                           without it once the banner is a quarter of this
                           bound overdue. Foreground only. A run ended by a
                           signal (a caller's timeout) prints its phase, its
                           elapsed time and its console's tail.
  --raw                    Show full serial log (including firmware boot)
  --screenshot FILE        Capture framebuffer screenshot (PNG/PPM)
                           Implies --gpu.
  --gpu                    Wire a virtual GPU device into the machine
                           so the firmware initializes a GOP for any
                           axl_gfx_*-using app. Required for AARCH64
                           visual demos (the `virt` machine has no
                           default display device). Harmless on X64
                           (q35 already provides GOP).
  --no-gpu / --headless    Give the guest NO graphics adapter: OVMF
                           exposes no GOP and axl_gfx_available() is
                           false. For logic/compute-only test runs —
                           skips the render pipeline (faster) and
                           side-steps a false CPU-spike from incidental
                           full-screen rendering. Mutually exclusive
                           with --gpu/--screenshot/--display/--gui.
  --gui / --display gtk    Open a GTK window for the guest's GOP
                           framebuffer. Implies --gpu; guest serial
                           stays on this terminal. Rides X11 forwarding
                           (ssh -Y + an X server such as XQuartz). NOTE:
                           QEMU's GTK over remote X11 frequently fails to
                           repaint the framebuffer (the window opens but
                           graphics don't update) — for SSH use prefer
                           --vnc-reverse below.
  --vnc [N]                Serve VNC on display :N (default :1, TCP
                           5901). A viewer connects in; tunnel the port
                           for a remote host
                           (ssh -L 5901:localhost:5901 <host>).
  --vnc-reverse HOST:PORT  Connect OUT to a VNC viewer running in listen
                           mode at HOST:PORT (e.g. TigerVNC
                           `vncviewer -listen PORT`, started with
                           `-SecurityTypes None`). The window auto-
                           appears on the client with no per-run
                           reconnect — the best path for live GOP
                           viewing over SSH / Tailscale.
                           All display modes imply --gpu, have no
                           timeout, and are mutually exclusive with
                           --background / --screenshot / --interactive.
  --net                    Enable user-mode (SLIRP) networking (virtio-net)
  --tap IFACE              Real L2 networking over a pre-created host tap
                           (implies --net) instead of SLIRP — gives the
                           guest a real DHCP lease + working ICMP. The tap
                           must already exist and be owned by the qemu user;
                           scripts/netcfg-testnet.sh (in agt) sets up the
                           tap + a dnsmasq DHCP server + NAT.
  --bridges                Add the integration tests' standard devices: a
                           PCIe root port (00:02.0) with a virtio-rng
                           behind it, and qemu-xhci (00:03.0) with
                           usb-mouse + usb-hub + usb-tablet. So interactive
                           smoke-tests of lspci -t and lsusb -t see real
                           bridges and real hub-port chains. (The NIC stays
                           this script's: none unless --net.)
  --nic-model MODEL        QEMU NIC model (implies --net). Examples:
                           virtio-net-pci (default), e1000, e1000e,
                           rtl8139, pcnet, ne2k_pci. Use to test
                           driver-bundle coverage on NICs OVMF lacks.
  --mac XX:XX:XX:XX:XX:XX  Set the NIC's hardware address (implies
                           --net). HF4: replay a captured NIC MAC so the
                           guest sees the fixtured machine's address.
  --usb-keyboard           A USB keyboard on an xHCI of its own -- what --holdkey
                           (UsbKbDxe's typematic repeat) and AARCH64's --sendkey
                           (virt has no PS/2) add anyway. A machine fact.
  --no-ps2                 No PS/2 controller (X64: -machine i8042=off). An idle
                           OVMF guest's PS/2 keyboard driver reads its status
                           port 250 times a second, each an exit to QEMU: off,
                           an idle guest used 0.9% of a core, not 1.6-2.9%.
                           Keys then need --usb-keyboard (--sendkey is refused
                           without; -i, --gui and --vnc would give a person
                           no keyboard).
                           A no-op on AARCH64 (virt has no PS/2). A machine fact.
  --firmware KIND          default, or debug: the DEBUG OVMF build find_debug_ovmf
                           finds (AXL_OVMF_DEBUG_DIR, else the EDK2 tree), X64
                           only. A machine fact: OVMF_CODE naming that same
                           build counts as debug too, any other as custom.
  --cpu SPEC               Override the guest CPU model (QEMU -cpu).
                           HF4: replay a captured CPU identity, e.g.
                           "qemu64,vendor=GenuineIntel,family=6,model=42"
                           (x86) or "max,midr=0x410fd0b0" (aarch64).
                           KVM stays on; CPUID/MIDR follow the spec.
  --nic-no-rom             Suppress QEMU's bundled iPXE option ROM
                           (passes romfile= to the -device line). Use
                           to force the "firmware lacks NIC driver"
                           scenario when validating staged-driver
                           fallback. Implies --net.
  --hostfwd HOST:GUEST     Forward host port to guest (repeatable).
                           HOST may be the literal `auto`, in which case a
                           host port that is free RIGHT NOW is claimed for
                           the life of this process and reported back as
                           `HOSTFWD_<GUEST>=<port>` — on stdout alongside
                           QEMU_PID= under --background, on stderr
                           otherwise. Prefer this to hard-coding a port:
                           QEMU refuses the ENTIRE -netdev if any single
                           hostfwd cannot bind, so a port clash presents as
                           "the guest has no network" rather than as a
                           bind error. On a lease (pooled) the forward is
                           added to the leased guest on 127.0.0.1, and a
                           taken host port fails the run the same way.
  --mem SIZE               Guest RAM as <N>M or <N>G (default 512M); the
                           virtio-fs memory backend follows it. For a pool
                           class whose tests need more (the unit class: its
                           FAT RAM disk comes out of guest RAM).
  --guestfwd SPEC          Forward a guest-initiated TCP connection (slirp
                           guestfwd; repeatable; implies --net), e.g.
                           `tcp:10.0.2.100:9999-cmd:cat` -- with `cmd:` a
                           program spawned per connection on its stdio, so
                           no host port or server is needed. No commas.
  --extra FILE             Stage additional .efi on disk (repeatable)
  --monitor-socket PATH    With --background: serve the QEMU HMP monitor on
                           the UNIX socket PATH for the guest's whole life
                           (e.g. `screendump` on demand) and report it as
                           MONITOR_SOCKET=PATH next to QEMU_PID=. The
                           caller owns PATH; a stale socket there is removed.
  --qmp-socket PATH        With --background: the same for QMP
                           (QMP_SOCKET=PATH), e.g. input-send-event.
  --setvar NAME=VALUE      `set` a shell variable before the app (repeatable).
                           e.g. --setvar AXL_LOG_LEVEL=debug to see debug lines
  --sendkey "K K ..."      With --screenshot: inject QEMU monitor key
                           tokens (space-separated; e.g.
                           "h i spc t h e r e", "ctrl-s", "ret") after the
                           app is up, then capture. Repeatable; auto-adds
                           a USB keyboard on aarch64.
  --sendkey-after ERE      With --sendkey: wait until the guest prints a line
                           matching ERE on serial BEFORE typing, instead of
                           typing at SHOT_WAIT. Use it whenever the host may
                           be loaded: SHOT_WAIT is a wall clock and does not
                           move when the guest boots slower, so the leading
                           keystrokes land before the app binds ConIn and the
                           app sees a truncated sequence. Have the app print a
                           marker once it is ready and gate on that. Bounded
                           by --timeout; on expiry it types anyway and warns.
  --sendkey-settle MS      With --sendkey: how long to wait after the LAST key
                           before capturing, for the app to process and
                           repaint. Default 1500. This is a wall clock and does
                           not move when the host slows down -- prefer
                           --screenshot-after, and reach for this only when the
                           guest cannot print a marker.
  --screenshot-after ERE   With --screenshot: wait until the guest prints a
                           line matching ERE AFTER the keys are injected, then
                           capture. The trailing-edge counterpart to
                           --sendkey-after: gates the capture on the guest
                           having stopped writing the framebuffer rather than
                           on a timer. Without it, `screendump` can read a
                           frame mid-write and produce a TORN capture whose
                           widgets disagree with each other.
                           THE MARKER MUST IDENTIFY THE FINAL PAINT. An app
                           that repaints after every key emits its marker at
                           key 1; that match lands past the offset and
                           satisfies this gate immediately, capturing the torn
                           frame it was meant to prevent. Either make the
                           marker self-identifying (e.g. "PAINT n=3" and match
                           that exact line) or use --screenshot-after-count.
                           Only matches output produced after injection began,
                           so a stale earlier marker cannot satisfy it.
                           Bounded by --timeout; on expiry it captures anyway
                           and warns.
  --screenshot-after-count N
                           With --screenshot-after: wait for the Nth match past
                           the injection point instead of the first, so an app
                           whose marker is dumb ("painted") still gets a correct
                           gate. Default 1. If the pattern ends up matching MORE
                           than N times the run warns, because that means the
                           capture was gated on an earlier paint.
                           PREFER A SELF-IDENTIFYING MARKER. This ordinal counts
                           PAINTS, host-side, so it needs you to know how many
                           paints an interaction causes -- and paints are
                           routinely NOT 1:1 with keys: fades, repaints issued
                           part-way through a handler, and a deliberate
                           opacity-0 frame all break it, each of which a
                           consumer hit in practice. A marker naming the INPUT
                           ("PAINT n=20") splits the problem the right way: the
                           host says which KEY to wait for, the guest decides
                           when that key has settled, and neither side has to
                           model the other's frame cadence. Use this flag when
                           you cannot change the guest.
  --sendmouse "fx,fy[,click]"
                           With --screenshot: move the absolute pointer to
                           screen-fraction (fx,fy) in [0,1] via QMP (a
                           virtio-tablet-pci is auto-added), optionally pressing+
                           releasing the left button (",click"). Injected
                           after --sendkey, before capture. Repeatable.
  --sendmouse "rel:DX,DY"  ...or a relative move of DX,DY device counts, and
  --sendmouse "wheel:N"    N wheel notches (N > 0 down, N < 0 up), on a
                           virtio-mouse-pci auto-added for them (EFI simple
                           pointer; the wheel is its RelativeMovementZ). Steps
                           of all three forms run in command-line order, each
                           sent to its own device.
  --holdkey "QCODE:MS"     With --screenshot: hold a USB key (QEMU qcode, e.g.
                           "a") DOWN for MS milliseconds via QMP, then release.
                           A held key past the firmware typematic delay makes
                           UsbKbDxe synthesise auto-repeats — reproducing the
                           KVM key "bounce". Auto-adds a USB keyboard (all
                           arches). Pair with --serial-log to read the result.
                           Repeatable.
  --qemu-arg STRING        Append STRING to the qemu command line as ONE
                           literal token (no word-splitting). Repeatable;
                           pass one --qemu-arg per token, e.g.
                           `--qemu-arg -device --qemu-arg virtio-foo`. A
                           token MAY contain spaces (e.g. a device spec
                           with a space in a file path) — it is preserved
                           verbatim. Useful for device emulation or debug
                           knobs
                           not natively exposed.
                           (Hardware-fixture platform injection —
                           SMBIOS / ACPI / SPD / TPM / IPMI — is not a
                           run-qemu.sh concern; use scripts/axl-emulate,
                           which builds those device args from a fixture
                           and passes them via --qemu-arg.)
                           Caller tokens are appended LAST, so an
                           explicit token overrides run-qemu's own
                           default for any option QEMU resolves
                           last-wins (-display, -action, ...).
  --reboot                 Let a guest-initiated reset re-POST the same
                           VM instead of exiting QEMU. The disk image
                           and the OVMF vars pflash persist across the
                           reset, so firmware-persistent state (NVRAM)
                           carries over exactly as on real hardware.
                           OFF by default: without it a guest reset ends
                           the run, which callers use as the signal that
                           a reset happened. A guest that resets in a
                           loop is bounded by --timeout, not by QEMU.
  --nsh FILE               Use custom startup.nsh file
  --name NAME              Name the guest's QEMU process qemu-x64/NAME
                           (qemu-aa64/NAME on AARCH64): its argv[0], as ps,
                           top -c and htop show it. Default: AXL_QEMU_NAME,
                           else AXL_TEST_PROFILE_NAME, else the app's
                           basename, else `shell` (a bare -i Shell); a
                           trailing .sh is dropped, and the app's .efi. The
                           comm stays the binary's (qemu-system-*), so
                           pgrep, pidof and killall by that name still find
                           it; pgrep -f / pkill -f on "qemu-system" no
                           longer do -- use --no-name, or match the comm.
                           On a pooled lease, no effect (the guest is the
                           pool's: qemu-x64/pool/<class>).
  --no-name                Keep the QEMU binary's path as argv[0]
  --boot-target            Stage the app AS \EFI\BOOT\BOOTx64.EFI so BdsDxe
                           launches it directly — no parent shell, no
                           startup.nsh. For a console-hosting app (axterm,
                           SoftBMC); its child Shell is staged at \Shell.efi.
  --background             Launch QEMU in background, print PID. You own
                           the guest from the QEMU_PID= line on; if this
                           script is killed before printing it, the guest
                           is taken down with it. GUEST_QEMU_PID= is the
                           QEMU process itself (QEMU_PID= is its wrapper).
                           Inside a lease it runs on the leased guest
                           (QEMU_PID= the run's stand-in): the header's
                           "Pooled mode".
  --serial-log FILE        Save serial output to file (foreground:
                           ANSI-stripped clean transcript; background:
                           live raw log, written there directly -- empty
                           with --serial-socket, booted or pooled).
  --serial-log-raw FILE    (foreground only) Save unprocessed serial
                           with ANSI/cursor codes. Useful for
                           firmware-level debugging.
  --serial-socket PATH     (background mode) expose serial as a UNIX
                           socket so host scripts can inject input
                           (e.g. Ctrl-C via `printf '\x03' | socat ...`)
  --workload SHAPE         Declare what shape this run is, which picks the
                           gate that applies. 'idle' (default) keeps the
                           CPU-spike check below -- right for an app that
                           should be sitting at a prompt. 'compute' turns it
                           off and REQUIRES --max-duration instead: a
                           compute-bound guest pegs its vCPU from boot to exit,
                           so the sampler is really measuring run length while
                           reporting a spike.
  --max-duration SECS      Fail (exit 9) if the run takes longer than SECS.
                           A duration signal, reported as such -- it is what
                           catches an accidental O(n^2) showing up as "the
                           suite got slower".
  --no-cpu-warn            Disable the CPU-spike check. By default a sampler
                           watches QEMU's host CPU and, if it sustains ≥1.5
                           cores for ≥2 s after the firmware-boot warm-up
                           window (10 s X64 / 15 s AARCH64), prints a WARN line
                           AND fails the run with exit code 8 (distinct from a
                           guest failure/timeout, which take precedence). The
                           check runs in the default and --screenshot modes
                           (not --interactive/--display/--background). This flag
                           disables BOTH the warning and the fail-exit.
  --cpu-threshold CORES    Override spike threshold (default 1.5 cores).
  --cpu-sustain SECS       Override sustain duration (default 2 s).
  --cpu-report             Always print a `CPU-REPORT:` line with the mean
                           and peak host-CPU usage the sampler measured
                           (in cores; 1.0 = one core), after the warm-up
                           window. Useful for steady-state CPU regression
                           tests (e.g. an idle server should stay well
                           under one core).
  -i, --interactive        Attach the host TTY to QEMU's serial so the
                           user can type into the guest. Disables the
                           timeout, the CPU-spike sampler, and the
                           ANSI-stripping post-filter. Mutually
                           exclusive with --background and --screenshot.
                           Ctrl-A C → QEMU monitor; Ctrl-A X → quit.
                           The guest console is set to the largest of
                           the firmware's text modes the terminal holds
                           (its release's measured list; else 100x31,
                           or 80x25 under 31 rows). A custom --nsh
                           keeps the mode the firmware starts in.
  --qcow2                  Put the OVMF vars pflash and the boot disk on
                           qcow2 instead of raw, so a QEMU snapshot
                           (savevm / snapshot-save) captures the UEFI
                           variables and the disk, a restore reverts both,
                           and a new QEMU process can restore it (QEMU
                           refuses while any writable disk cannot hold a
                           snapshot) -- what a pooled guest needs.
  --state-dir DIR          With --qcow2: create the qcow2 vars and disk in
                           DIR (made if missing) instead of the run's temp
                           directory, and LEAVE them there when the run
                           ends -- a later QEMU restores a snapshot from
                           them (the guest pool's cold start).
  --hostfwd-bind ADDR      The IPv4 address every --hostfwd host port
                           listens on (default: every interface). The guest
                           pool binds its agents to 127.0.0.1: an agent runs
                           whatever command it is sent.
  --mount DIR[:TAG]        Expose host directory DIR to the guest as
                           a virtiofs volume. Mount with `map -r` from
                           the UEFI shell; appears as fsN:. Requires
                           virtiofsd, /dev/shm, and an OVMF build
                           that includes (or ships) VirtioFsDxe. On a
                           mount class's lease (pooled) the guest's fs1:
                           is the lease's own directory, filled from DIR;
                           the guest's changes come back to DIR after a
                           foreground run, and --background prints
                           MOUNT_DIR= (booted, DIR) for the caller to read.
  --tpm                    A TPM 2.0 (tpm-tis; tpm-tis-device on AARCH64) over
                           a swtpm the run starts (SWTPM, else swtpm on PATH,
                           else /usr/bin/swtpm), its state in the run's temp
                           dir -- never under /dev/shm, where AppArmor's swtpm
                           profile (Ubuntu) denies it: a /dev/shm base gives
                           way to TMPDIR's. On a lease (pooled) the lease's
                           TPM, when its QEMU reports one (a TPM class's).
  --tpm-state DIR          --tpm with its state in DIR, kept across runs (the
                           same seeds, so the same EK). On a lease the TPM is
                           the snapshot's: every run meets the same seeds, but
                           nothing a run writes reaches the next, and DIR is
                           not used.
  -h, --help               Show this help

Examples:
  run-qemu.sh hello.efi
  run-qemu.sh --net --hostfwd 18080:8080 axl-webfs.efi serve -p 8080
  run-qemu.sh --net --extra axl-webfs-dxe.efi --nsh test.nsh axl-webfs.efi
  run-qemu.sh --interactive noGPT.efi          # press-a-key stubs
  run-qemu.sh -i --mount ~/efi-apps             # host fs at fsN:, shell prompt
  run-qemu.sh --mount ~/efi-apps myapp.efi      # run myapp + host fs alongside

Environment:
  AXL_SHELL_LAUNCHER       Boot the Shell through the AXL launcher, which
                           chains it with "-delay 0" and skips its 5 s
                           startup countdown (~4.6 s per boot).
                             unset  auto (default): use it, but if the Shell
                                    is never reached, record that against
                                    this firmware and retry without it. The
                                    verdict is cached, so the retry is paid
                                    once, not every run.
                             0      never use it (bisect a launcher fault)
                             1      always use it, ignoring the cache, with
                                    NO fallback -- a failure stays loud
  AXL_SHELL_LAUNCHER_BIN   Stage this binary as the launcher instead of
                           building one. Must be a PE image.
  AXL_QEMU_TMPDIR          Base directory for per-run scratch (default
                           /dev/shm when usable; a --tpm run never takes a
                           base under /dev/shm). --screenshot and --mount
                           put UNIX sockets under it, and UNIX socket paths
                           are capped at 107 bytes (sun_path is 108 with the
                           NUL): keep this base to 75 bytes or less. A longer
                           one is refused before QEMU starts. The
                           --monitor-socket, --qmp-socket and --serial-socket
                           paths have the same 107-byte cap.

  Cached launcher verdicts live in
  ${XDG_CACHE_HOME:-~/.cache}/axl-sdk/shell-launcher-blocklist/ -- delete
  a file there to give that firmware another try.
HELP
            exit 0 ;;
        *)
            if [[ -z "$EFI_FILE" ]]; then
                EFI_FILE="$1"
            else
                EFI_ARGS+=("$1")
            fi
            shift ;;
    esac
done

if [[ "$NO_PS2" == true && "$ARCH" != AARCH64 && -n "$SENDKEY_SEQ" \
      && "$(_rq_usb_keyboard)" == false ]]; then
    echo "ERROR: --sendkey with --no-ps2 types on no keyboard: add --usb-keyboard" >&2
    exit 1
fi

# The machine questions, asked of the parsed options and nothing else done:
# =1 prints the machine (_rq_class_sig); =compare prints how it differs from
# the lease's class and exits 0 (the same), 3 (differs) or 2 (no class to
# compare with) -- common-test.sh's check of a pooled test's own arguments.
# (Not 1: this script's own refusals exit 1.)
case "${_AXL_RQ_MACHINE_SIG:-}" in
    1) _rq_machine_sig; exit 0 ;;
    compare)
        _rq_diff=$(_rq_machine_diff) || exit 2
        [[ -z "$_rq_diff" ]] && exit 0
        printf '%s\n' "$_rq_diff"
        exit 3 ;;
esac

if [[ -z "$EFI_FILE" ]]; then
    if [[ "$INTERACTIVE" == "true" ]]; then
        # Bare-shell mode: no app to run, just boot OVMF + Shell.efi
        # interactively so the user can poke around or `load` things
        # off a --mount volume. Skipping EFI_FILE turns off the
        # is-driver detection and any app-staging logic below.
        :
    else
        echo "Usage: $0 [OPTIONS] <file.efi> [args...]  (try --help)" >&2
        echo "  (or: $0 --interactive [--mount DIR] for a UEFI shell)" >&2
        exit 1
    fi
fi

if [[ -n "$EFI_FILE" && ! -f "$EFI_FILE" ]]; then
    echo "ERROR: file not found: $EFI_FILE" >&2
    exit 1
fi

# --monitor-socket / --qmp-socket: only --background hands the guest's life
# to the caller; every other mode owns (or has no) monitor of its own.
if [[ -n "$MONITOR_SOCKET$QMP_SOCKET" && "$BACKGROUND" != "true" ]]; then
    echo "ERROR: --monitor-socket/--qmp-socket need --background" >&2
    exit 1
fi

# The caller's own sockets, named by the option that set them. See
# axl_sock_path_check: over the limit QEMU refuses the socket, and the trace
# is one line in a log nobody is reading.
[[ -z "$MONITOR_SOCKET" ]] || axl_sock_path_check --monitor-socket "$MONITOR_SOCKET" || exit 1
[[ -z "$QMP_SOCKET" ]]     || axl_sock_path_check --qmp-socket "$QMP_SOCKET"         || exit 1
[[ -z "$SERIAL_SOCKET" ]]  || axl_sock_path_check --serial-socket "$SERIAL_SOCKET"   || exit 1

if [[ -n "$HOSTFWD_BIND" && ! "$HOSTFWD_BIND" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]; then
    echo "ERROR: --hostfwd-bind needs an IPv4 address, got '$HOSTFWD_BIND'" >&2
    exit 1
fi
if [[ -n "$STATE_DIR" && "$QCOW2" != true ]]; then
    echo "ERROR: --state-dir needs --qcow2: the state it keeps is the qcow2 vars and disk a snapshot lives in" >&2
    exit 1
fi

# Interactive mode is incompatible with anything that captures or
# multiplexes the serial console under another consumer. --gdb is
# fine because the GDB stub lives on its own TCP port.
if [[ "$INTERACTIVE" == "true" ]]; then
    if [[ "$BACKGROUND" == "true" ]]; then
        echo "ERROR: --interactive cannot be combined with --background" >&2
        exit 1
    fi
    if [[ -n "$SCREENSHOT" ]]; then
        echo "ERROR: --interactive cannot be combined with --screenshot" >&2
        exit 1
    fi
    # The CPU-spike WARN line would interleave with whatever the user
    # is reading. Disable the sampler unconditionally in interactive.
    CPU_WARN=false
fi

# --no-gpu: a GOP-less guest cannot also drive a framebuffer. Reject the
# adapter-requiring modes, mirroring the --interactive/--display guards.
# Checked on the RAW flags (before the --display block below, so its own
# X11/$DISPLAY validation can't preempt this with a less-relevant error):
# --gpu / --display / --gui need a framebuffer; --screenshot has none to read.
if [[ "$NO_GPU" == "true" ]]; then
    if [[ "$ENABLE_GPU" == "true" || -n "$DISPLAY_BACKEND" ]]; then
        echo "ERROR: --no-gpu cannot be combined with --gpu/--display/--gui (they need a framebuffer)" >&2
        exit 1
    fi
    if [[ -n "$SCREENSHOT" ]]; then
        echo "ERROR: --no-gpu cannot be combined with --screenshot (nothing to capture without a GOP)" >&2
        exit 1
    fi
fi

# --display / --gui: open a graphical window for the guest's GOP
# framebuffer. Validate the backend, imply --gpu (the window needs a
# display device — essential on the aa64 `virt` machine, harmless on
# x64), and reject the headless/capture modes it conflicts with.
if [[ -n "$DISPLAY_BACKEND" ]]; then
    case "$DISPLAY_BACKEND" in
        gtk) ;;
        vnc=*) ;;   # vnc=:N (serve) or vnc=HOST:PORT,reverse (connect to a listening viewer)
        *)
            echo "ERROR: --display: unsupported backend '$DISPLAY_BACKEND' (supported: gtk, vnc=...)" >&2
            exit 1 ;;
    esac
    if [[ "$BACKGROUND" == "true" ]]; then
        echo "ERROR: --display cannot be combined with --background" >&2
        exit 1
    fi
    if [[ "$INTERACTIVE" == "true" ]]; then
        echo "ERROR: --display cannot be combined with --interactive" >&2
        exit 1
    fi
    if [[ -n "$SCREENSHOT" ]]; then
        echo "ERROR: --display cannot be combined with --screenshot" >&2
        exit 1
    fi
    ENABLE_GPU=true
    CPU_WARN=false   # the window is the output; spike WARN would just be noise
    # The GTK window is an X11 client; over SSH it needs a forwarded
    # display. Fail early with actionable guidance rather than QEMU's
    # terse "Could not initialize GTK" / "cannot open display".
    if [[ "$DISPLAY_BACKEND" == gtk && -z "${DISPLAY:-}" ]]; then
        cat >&2 <<'EOF'
ERROR: --display gtk needs an X11 display, but $DISPLAY is unset.
  Over SSH: reconnect with X11 forwarding and an X server running on
  your client, e.g. from a Mac with XQuartz open:
      ssh -Y <thishost>
  then re-run. (Verify with: echo $DISPLAY — should be set, e.g.
  localhost:10.0.)
EOF
        exit 1
    fi
fi

# --tpm: its swtpm, found before anything starts. An explicit SWTPM is the
# only place looked (never a quiet fall-back to another swtpm).
if [[ "$TPM_ENABLED" == true ]]; then
    if [[ -n "$TPM_STATE" ]]; then
        if [[ ! -d "$TPM_STATE" ]]; then
            echo "ERROR: --tpm-state: '$TPM_STATE' is not a directory" >&2
            exit 1
        fi
        # swtpm starts on a directory it cannot write (the TPM fails only as
        # QEMU starts it), and one it cannot search ended this script, under
        # set -e, with no word; a comma would split swtpm's option value,
        # which has no escape.
        if [[ ! -w "$TPM_STATE" || ! -x "$TPM_STATE" ]]; then
            echo "ERROR: --tpm-state: '$TPM_STATE' is not a directory this account can write and search" >&2
            exit 1
        fi
        TPM_STATE="$(cd "$TPM_STATE" && pwd -P)"
        if [[ "$TPM_STATE" == *,* ]]; then
            echo "ERROR: --tpm-state: '$TPM_STATE' has a comma (swtpm's option values have no escape)" >&2
            exit 1
        fi
    fi
    if [[ -n "${SWTPM:-}" ]]; then
        if [[ ! -f "$SWTPM" || ! -x "$SWTPM" ]]; then
            echo "ERROR: --tpm: SWTPM=$SWTPM is not an executable file" >&2
            exit 1
        fi
        SWTPM_BIN="$SWTPM"
    else
        SWTPM_BIN="$(command -v swtpm 2>/dev/null || true)"
        [[ -n "$SWTPM_BIN" || ! -x /usr/bin/swtpm ]] || SWTPM_BIN=/usr/bin/swtpm
        if [[ -z "$SWTPM_BIN" ]]; then
            echo "ERROR: --tpm needs swtpm: not on PATH or at /usr/bin/swtpm (install swtpm, or set SWTPM)" >&2
            exit 1
        fi
    fi
fi

# --mount: validate host-side dependencies up-front so we fail loudly
# with actionable guidance instead of producing a guest with no fsN:
# volume. The OVMF-driver check happens after find_firmware below.
VIRTIOFSD_BIN=""
if [[ -n "$MOUNT_DIR" ]]; then
    if [[ ! -d "$MOUNT_DIR" ]]; then
        echo "ERROR: --mount: '$MOUNT_DIR' is not a directory" >&2
        exit 1
    fi
    # Resolve to an absolute path — virtiofsd needs one and the trap
    # cleanup below uses it for diagnostic logging.
    MOUNT_DIR="$(cd "$MOUNT_DIR" && pwd -P)"

    # Locate virtiofsd. Distros disagree about where it lives.
    for cand in \
        "${VIRTIOFSD:-}" \
        "$(command -v virtiofsd 2>/dev/null)" \
        /usr/libexec/virtiofsd \
        /usr/lib/qemu/virtiofsd \
        /usr/lib/kvm/virtiofsd
    do
        if [[ -n "$cand" && -x "$cand" ]]; then
            VIRTIOFSD_BIN="$cand"
            break
        fi
    done
    if [[ -z "$VIRTIOFSD_BIN" ]]; then
        cat <<'EOF' >&2
ERROR: --mount requires virtiofsd, but it was not found.

  Install:
    Fedora/RHEL/Alma:  sudo dnf install virtiofsd
    Debian/Ubuntu:     sudo apt install virtiofsd
    Arch:              sudo pacman -S virtiofsd

  Or set VIRTIOFSD=/path/to/virtiofsd before running this script.
EOF
        exit 1
    fi

    # virtiofs uses a memory-backend-file with share=on. /dev/shm is the
    # standard backing — fast (tmpfs), and KVM is happy mapping it.
    if [[ ! -d /dev/shm || ! -w /dev/shm ]]; then
        echo "ERROR: --mount needs a writable /dev/shm tmpfs (memory-backend-file)" >&2
        exit 1
    fi
fi

EFI_NAME=""
[[ -n "$EFI_FILE" ]] && EFI_NAME="$(basename "$EFI_FILE")"
[[ "$ARCH" == "AARCH64" ]] && TIMEOUT=$((TIMEOUT + 10))
# The boot bound (see _rq_phase_watch). Validated: 0 would be timeout(1)'s
# "no limit" in the hard cap, and a non-number an arithmetic abort mid-run.
if [[ -n "$BOOT_TIMEOUT" ]] && ! [[ "$BOOT_TIMEOUT" =~ ^[1-9][0-9]*$ ]]; then
    echo "ERROR: --boot-timeout: '$BOOT_TIMEOUT' is not a positive whole number of seconds" >&2
    exit 1
fi
if [[ -z "$BOOT_TIMEOUT" ]]; then
    BOOT_TIMEOUT=$(axl_boot_timeout_default "$ARCH")   # its measurements: there
fi

# Detect PE subsystem: 10=app, 11=boot driver, 12=runtime driver
IS_DRIVER=false
if [[ -n "$EFI_FILE" ]] && command -v python3 &>/dev/null; then
    SUBSYSTEM=$(python3 -c "
import struct, sys
with open(sys.argv[1], 'rb') as f:
    mz = f.read(2)
    if mz != b'MZ': sys.exit(1)
    f.seek(0x3C)
    pe_off = struct.unpack('<I', f.read(4))[0]
    f.seek(pe_off + 0x5C)
    print(struct.unpack('<H', f.read(2))[0])
" "$EFI_FILE" 2>/dev/null || echo "10")
    [[ "$SUBSYSTEM" == "11" || "$SUBSYSTEM" == "12" ]] && IS_DRIVER=true
fi

# CPU-spike sampler + monitor lifecycle live in scripts/axl-common.sh so
# common-test.sh (a sibling that builds its own QEMU command and never calls this
# script) gets the same check. cpu_policy_init picks the KVM/TCG-aware threshold +
# warm-up + warn carve-out (one source of truth, shared with common-test.sh);
# --cpu-threshold / --no-cpu-warn parsed above still override it.
# --workload declares the SHAPE of this run, which decides WHICH gate applies.
# `compute` must never mean "no gate": the duration signal is the only thing
# the sampler could legitimately see for a compute-bound guest, and it is what
# catches an accidental O(n^2) surfacing as "the suite got slower". So it
# requires an explicit budget rather than defaulting to one that would be wrong
# for every caller.
case "$WORKLOAD" in
    idle) ;;
    compute)
        if [[ -z "$MAX_DURATION" ]]; then
            echo "ERROR: --workload compute requires --max-duration SECS" >&2
            echo "       (it turns the CPU-sustain check off, so the budget is" >&2
            echo "        what keeps the run gated at all)" >&2
            exit 2
        fi
        CPU_WARN=false   # measuring duration instead -- see duration_summary
        ;;
    *)
        echo "ERROR: --workload must be 'idle' or 'compute' (got '$WORKLOAD')" >&2
        exit 2
        ;;
esac

cpu_policy_init "$ARCH"

# While a guest runs, a kill of this script must take the guest with it:
# prepend a `kill` of its PID to the EXIT trap, and drop it again once the PID
# is reaped -- a reaped PID can be recycled to an unrelated process.
#
# The guard goes up AROUND the launch, not after it:
#
#   _rq_guard_begin
#   ( timeout ... ) &          # the guest
#   WRAPPER_PID=$!
#   _rq_tm_watch "$WRAPPER_PID" "$LOG"   # inside, so its pid is recorded
#   _rq_guard_guest "$WRAPPER_PID"
#
# A bash trap runs between any two commands, so a guard armed after the `&`
# left an instant -- the `$!` assignment, the timing watcher's start, the
# guard's own capture of the EXIT trap -- where a signal to this script ran
# the cleanup WITHOUT the kill. A booted guest's `timeout` keeps it in a
# process group of its own, so nothing else reached it and it ran on to
# --timeout; a --screenshot guest shares this script's group, so only a
# signal to the script alone missed it -- and it has no watchdog, so it ran
# for ever. _rq_guard_begin captures the EXIT trap while no guest exists yet,
# then has INT and TERM only RECORDED until _rq_guard_guest has the kill in
# place; that re-arms this script's handlers (axl_trap_cleanup's, INT and
# TERM) and acts on a recorded signal at once. Inside the bracket nothing
# runs that a signal could cut short (the watcher's fork is a background one;
# losing it loses a timing reading, not the guard), and the watcher's pid is
# known before any cleanup can need it -- lib/fwd-signal.sh's
# record-then-check, for the launch here.
_rq_exit_prev=""
_rq_guard_sig=""
_rq_guard_begin() {
    _rq_exit_prev=$(axl_exit_trap_cmd)
    _rq_guard_sig=""
    trap '_rq_guard_sig=${_rq_guard_sig:-INT}' INT
    trap '_rq_guard_sig=${_rq_guard_sig:-TERM}' TERM
}
_rq_guard_guest() {
    # shellcheck disable=SC2064  # the PID is meant to expand NOW
    axl_trap_exit "_rq_rc=\$?; kill -TERM $1 2>/dev/null; _rq_phase_unwatch; (_rq_signal_diag \$_rq_rc) || true; _rq_tm_end unfinished; $_rq_exit_prev"
    axl_exit_on_signal INT TERM
    [[ -z "$_rq_guard_sig" ]] || axl_die_by_signal "$_rq_guard_sig"
}
_rq_unguard_guest() {
    if [[ -n "$_rq_exit_prev" ]]; then trap "$_rq_exit_prev" EXIT; else trap - EXIT; fi
}

# One `TIMING: run-qemu` line per guest, always (the format is defined in the
# "Wall-time accounting" block of axl-common.sh). It goes to
# $AXL_TEST_TIMING_LOG -- the test's own log under the runner -- or to a
# terminal, NEVER to a stderr that is not one: 46 tests capture this script's
# stdout+stderr in a variable and parse it. _rq_tm_begin MODE stamps the
# launch; _rq_tm_watch PID LOG starts the boot reading on LOG (the serial
# file); _rq_tm_end RC prints the line, once (a killed run prints
# rc=unfinished from the guard trap above).

# A --background run's detached owner (booted and pooled) watches THIS script
# -- the launcher -- until the handover: gone before it, and the guest goes
# too. _rq_launcher_mark records which process that is, before the owner
# forks: the pid AND its start time (/proc/<pid>/stat field 22), the scheme
# the lease's .rq-bg-live marker uses. A pid alone is not one process: reused
# by a stranger once this script has exited, it read as a live launcher, and
# the owner kept a guest nobody could end (before the handover) or held its
# dir (after a guest that died at start) until the stranger exited.
# _rq_launcher_gone forks nothing (the booted owner's first child must be its
# guest's watchdog, for a QEMU_PID that falls back to the owner): gone, a
# zombie, or a different process at that pid.
_rq_launcher=""
_rq_launcher_start=""
_rq_launcher_mark() {
    _rq_launcher=$$
    if ! _axl_pid_starttime_v "$$" || [[ -z "$_AXL_PID_START" ]]; then
        echo "run-qemu.sh: cannot read this script's own start time (/proc/$$/stat field 22) -- the --background owner could not tell it from a reused pid" >&2
        return 1
    fi
    _rq_launcher_start=$_AXL_PID_START
}
_rq_launcher_gone() {
    axl_pid_gone "$_rq_launcher" && return 0
    _axl_pid_starttime_v "$_rq_launcher" || return 0
    [[ "$_AXL_PID_START" != "$_rq_launcher_start" ]]
}

_rq_tm_start=""
_rq_tm_mode=""
_rq_tm_wpid=""
_rq_tm_wdone=""
_rq_tm_begin() {
    _rq_tm_mode="$1"
    axl_timing_now _rq_tm_start
}
_rq_tm_watch() {
    # noend: this script reads only the boot stamp, so the watcher writes
    # nothing after the guest is gone. Its pid is left in TMPDIR as well, for
    # the --background watchdog subshell, which forked before it existed.
    axl_timing_watch "$1" "$2" "$TMPDIR/.timing" noend
    _rq_tm_wpid="$AXL_TIMING_WATCH_PID"
    printf '%s\n' "$_rq_tm_wpid" > "$TMPDIR/.timing.wpid" 2>/dev/null || true
}
# _rq_tm_unwatch -- stop the boot watcher: this script's own, else the one
# recorded in .timing.wpid (the --background owner forked before it existed),
# and never the same pid twice. The file still names a watcher already
# stopped, and a second TERM there could reach a stranger that reused its pid.
_rq_tm_unwatch() {
    [[ -n "$_rq_tm_wpid" ]] || axl_timing_read _rq_tm_wpid "$TMPDIR/.timing.wpid"
    [[ "$_rq_tm_wpid" == "$_rq_tm_wdone" ]] || axl_timing_unwatch "$_rq_tm_wpid"
    [[ -z "$_rq_tm_wpid" ]] || _rq_tm_wdone="$_rq_tm_wpid"
    _rq_tm_wpid=""
}
_rq_tm_end() {
    [[ -n "$_rq_tm_start" ]] || return 0
    local now b="" g bs="-"
    axl_timing_now now
    # The watcher stopped and gone before its stamp is read, and before the
    # caller's cleanup removes TMPDIR, which it writes into.
    # (Not a pooled run: it boots nothing, starts no watcher, owns no TMPDIR.)
    if [[ "$_rq_tm_mode" != pooled ]]; then
        _rq_tm_unwatch
        axl_timing_read b "$TMPDIR/.timing.boot"
    fi
    axl_timing_secs g $(( now - _rq_tm_start ))
    if [[ -n "$b" ]]; then
        (( b > now )) && b=$now
        axl_timing_secs bs $(( b - _rq_tm_start ))
    fi
    axl_timing_emit "TIMING: run-qemu mode=$_rq_tm_mode guest=$g boot=$bs${_rq_tm_extra:+ $_rq_tm_extra} rc=$1"
    _rq_tm_start=""
}
_rq_tm_extra=""   # pooled: `restore=<s>`, between boot= and rc=

# THE BOOT BOUND AND THE SCRIPT BOUND (a foreground booted run): --timeout is
# the startup script's time, from its sentinel; --boot-timeout bounds the boot
# before it. The mechanism is shared with common-test.sh's booted launches --
# see "THE BOOT BOUND AND THE SCRIPT BOUND" in axl-common.sh (axl_phase_watch).
#
#   ( timeout CAP qemu ) &       # CAP = --boot-timeout + --timeout + 5: the
#                                # backstop should the watcher die
#   _rq_phase_watch "$WRAPPER_PID" "$LOG"
#
# Here the launcher deadline is armed only while a launcher fault can heal
# (_rq_launcher_heals), at a quarter of --boot-timeout; the foreground branch
# then retries without the launcher. The verdict is read from the console
# (axl_console_reached), not from which deadline fired.
#
# Only with SENTINEL_STAGED: with no sentinel (--boot-target) there is nothing
# to split on, and the launch keeps a fixed `timeout --timeout` for the whole
# run. Not --background (its --timeout is a lifetime, not a script's bound:
# the caller owns the guest, its serial may be a socket this script cannot
# read, and a guest resumed from a snapshot never prints a sentinel), not
# --screenshot (its own capture clock), not pooled (a lease boots nothing).
_RQ_LAUNCH_MARK="$AXL_LAUNCH_MARK"
_rq_phase_wpid=""
_rq_launch_us=""
# _rq_phase_cap: the `timeout` the foreground launch wraps QEMU in.
_rq_phase_cap() {
    if [[ "$SENTINEL_STAGED" == true ]]; then
        echo $(( BOOT_TIMEOUT + TIMEOUT + 5 ))
    else
        echo "$TIMEOUT"
    fi
}
# _rq_launcher_heals: a launcher fault would be retried without it -- a
# launcher staged, not forced on (AXL_SHELL_LAUNCHER=1 keeps a failure loud),
# not already the retry, and no --shell: a caller's own Shell is no evidence
# about this firmware and launcher, and a memo would make every later auto
# run of the firmware pay the Shell's countdown.
_rq_launcher_heals() {
    [[ -z "${SHELL_OVERRIDE:-}" &&
       "$SHELL_LAUNCHER_STAGED" == true &&
       "${AXL_SHELL_LAUNCHER:-auto}" != "1" &&
       "${AXL_SHELL_LAUNCHER_RETRIED:-0}" != "1" ]]
}
# _rq_phase_watch TPID LOG: the shared watcher on this run's bounds.
_rq_phase_watch() {
    local chain=0
    _rq_phase_wpid=""
    [[ "$SENTINEL_STAGED" == true ]] || return 0
    if _rq_launcher_heals; then
        chain=$(( BOOT_TIMEOUT / 4 ))
        (( chain >= 1 )) || chain=1
    fi
    axl_phase_watch "$1" "$2" "$TMPDIR" "$_rq_launch_us" "$BOOT_TIMEOUT" "$TIMEOUT" "$chain"
    _rq_phase_wpid=$AXL_PHASE_WATCH_PID
}
_rq_phase_unwatch() {
    axl_phase_unwatch "$_rq_phase_wpid"
    _rq_phase_wpid=""
}
# _rq_signal_diag RC: the guard trap's diagnosis -- a booted foreground run
# only (_rq_launch_us set; the pooled and --screenshot launches share the
# guard but have no such guest). The trap runs it in a subshell, so nothing
# in it can cut the cleanup after it short.
_rq_signal_diag() {
    [[ -n "$_rq_launch_us" ]] || return 0
    axl_guest_signal_diag run-qemu "$1" "${LOG:-}" "${TMPDIR:-}" "$_rq_launch_us" \
        "$BOOT_TIMEOUT" --boot-timeout "$TIMEOUT" --timeout
}

# _rq_staged_inputs -- the tree files _rq_stage_files and --nsh hand the guest
# on EITHER path, one per line: the skip cache's inputs both launches record
# (with their own image, firmware or agent). One copy, because two hand-kept
# lists drifted: the booted one lacked --extra and --nsh.
_rq_staged_inputs() {
    local pci; pci="$(dirname "$0")/../share/pci-ids.json5"
    [[ -f "$pci" ]] && printf '%s\n' "$pci"
    local extra
    for extra in ${EXTRA_FILES[@]+"${EXTRA_FILES[@]}"}; do printf '%s\n' "${extra%%:*}"; done
    [[ -n "$CUSTOM_NSH" ]] && printf '%s\n' "$CUSTOM_NSH"
    return 0
}

# _rq_stage_files DIR: what every run stages beside its app -- the PCI
# vendor/device name sidecar, so axl_pci_ids_load finds it via the standard
# companion-path resolver (tiny, ~3 KB, and non-PCI tools ignore it; staged
# unconditionally to avoid the "lspci shows no names because I forgot
# --bridges" footgun), and the --extra files. Each --extra is "PATH" (lands
# at DIR's root) or "PATH:DEST", DEST a relative target path (intermediate
# dirs created) -- e.g. `drivers/x64/<name>.efi` for axl_driver_locate. A
# booted run stages into its disk image, a pooled one into its directory in
# the lease's share.
_rq_stage_files() {
    local dir="$1" pci extra extra_src extra_dst
    pci="$(dirname "$0")/../share/pci-ids.json5"
    if [[ -f "$pci" ]]; then
        cp "$pci" "$dir/pci-ids.json5"
    fi
    for extra in ${EXTRA_FILES[@]+"${EXTRA_FILES[@]}"}; do
        # Split src:dest. Reject any DEST that escapes via ".." to keep
        # the staging dir self-contained.
        if [[ "$extra" == *:* ]]; then
            extra_src="${extra%%:*}"
            extra_dst="${extra#*:}"
            if [[ "$extra_dst" == *..* || "$extra_dst" = /* ]]; then
                echo "ERROR: --extra dest must be a relative path without '..': $extra_dst" >&2
                exit 1
            fi
        else
            extra_src="$extra"
            extra_dst="$(basename "$extra")"
        fi
        if [[ ! -f "$extra_src" ]]; then
            echo "ERROR: extra file not found: $extra_src" >&2
            exit 1
        fi
        mkdir -p "$dir/$(dirname "$extra_dst")"
        cp "$extra_src" "$dir/$extra_dst"
    done
}

# _rq_print_output CLEAN: what a foreground run prints of its ANSI-stripped
# console log -- all of it with --raw, else the app's output: from the start
# sentinel (or, if the launcher fell back to booting the Shell directly, the
# "...to continue." countdown prompt) down to the "Reset with" trailer, the
# anchor lines themselves stripped. One copy: a pooled run's output is a
# booted run's, byte for byte.
_rq_print_output() {
    if [[ "$RAW" == "true" ]]; then
        cat "$1"
    else
        # One sed, not a grep chain: under pipefail a `grep -v` that selects
        # no line exits 1, which failed every run whose app printed nothing.
        sed -n "/$APP_OUTPUT_SENTINEL\|to continue\./,/^Reset with/{
            /to continue\./d
            /^Reset with/d
            p
        }" "$1" | axl_drop_sentinel
    fi
}

# _rq_console_fit -- (an interactive run) the text mode the guest's console
# shows: RQ_FIT_COLS and RQ_FIT_ROWS, read once and used twice -- startup.nsh's
# `mode` line and the host's scroll region (DECSTBM), which must agree: when
# output scrolls, TerminalDxe saturates its cursor at MaxRow-1 and a later
# absolute move lands on the host's row MaxRow, so a host region of any other
# height puts it in stale output. The mode is the largest of the firmware's
# for this run's display that the user's terminal holds (by area; else the
# smallest), from its release's measured list (axl-firmware-select.py
# --text-modes ... --fit). A custom --nsh sets no mode, so the console stays
# in the one the firmware starts in (--current). A firmware with no such
# list, or a terminal whose size cannot be read, keeps the earlier rule:
# 100x31, or 80x25 on a terminal under 31 rows (the two modes every OVMF
# exposes). A selector that could not answer (it failed, a manifest it could
# not read, no python3) is WARNED, never read as "no list".
_rq_console_fit() {
    local size rows=0 cols=0 display out rc sel
    local -a ask=()
    if command -v stty >/dev/null 2>&1; then
        size=$(stty size 2>/dev/null) && [[ -n "$size" ]] && rows=${size% *} cols=${size#* }
    fi
    # The run's display, as the release measured it: x64's built-in std VGA
    # (also --gpu's), none with --no-gpu; AARCH64 has none unless --gpu adds
    # virtio-gpu. (-i refuses --display and --screenshot, the other two ways
    # to a virtio-gpu.)
    case "$ARCH" in
        X64)
            if [[ "$NO_GPU" == "true" ]]; then display=serial; else display=std-vga; fi ;;
        *)
            if [[ "$ENABLE_GPU" == "true" ]]; then display=virtio-gpu; else display=serial; fi ;;
    esac
    if [[ -n "$CUSTOM_NSH" ]]; then
        ask=(--current)
    elif [[ "$rows" =~ ^[1-9][0-9]*$ && "$cols" =~ ^[1-9][0-9]*$ ]]; then
        ask=(--fit "${cols}x${rows}")
    fi
    sel="$(dirname "${BASH_SOURCE[0]}")/axl-firmware-select.py"
    if (( ${#ask[@]} )) && ! command -v python3 >/dev/null 2>&1; then
        log_warning "run-qemu: console fit: no python3 to read the firmware's text modes -- the earlier rule decides"
    elif (( ${#ask[@]} )); then
        rc=0
        out=$(python3 -I "$sel" --text-modes "$FW_CODE" --display "$display" "${ask[@]}" 2>&1) || rc=$?
        if (( rc == 0 )) && [[ "$out" =~ ^([0-9]+)\ ([0-9]+)$ ]]; then
            RQ_FIT_COLS=${BASH_REMATCH[1]} RQ_FIT_ROWS=${BASH_REMATCH[2]}
            return 0
        fi
        case "$rc:$out" in
            "3:no release manifest above "*|"3:no text modes for display "*|"3:no current text mode for display "*)
                ;;  # no measured list: the earlier rule
            *)
                log_warning "run-qemu: console fit: axl-firmware-select.py exited $rc: ${out:-saying nothing} -- the earlier rule decides" ;;
        esac
    fi
    if [[ "$rows" =~ ^[1-9][0-9]*$ && "$rows" -lt 31 ]]; then
        RQ_FIT_COLS=80 RQ_FIT_ROWS=25
    else
        RQ_FIT_COLS=100 RQ_FIT_ROWS=31
    fi
}

# _rq_fw_debug_path DIR: where a run keeps the firmware's DEBUG output (an
# AARCH64 guest's debug UART, a kept X64 guest's debugcon -- FW_DEBUG_LOG, and
# qemu_fw_debug_uart in axl-common.sh), and where a pooled run copies its part
# of the leased guest's (beside --serial-log: pooled mode boots for
# --debugcon instead, since gdb-syms.py needs the boot's load lines a lease's part lacks): the
# --debugcon file when one is named (X64's option, the same capture); a guest kept in
# --state-dir DIR keeps it there (a pooled guest's, which a lease reads beside
# its console); beside --serial-log as <name>-firmware-debug.log; else in DIR,
# the run's temp dir.
_rq_fw_debug_path() {
    if [[ -n "$DEBUGCON_LOG" ]]; then
        echo "$DEBUGCON_LOG"
    elif [[ -z "$STATE_DIR" && -n "$SERIAL_LOG" ]]; then
        echo "${SERIAL_LOG%.log}-firmware-debug.log"
    else
        echo "$1/firmware-debug.log"
    fi
}

# _rq_print_fw_debug FILE CLEAN: after a run's output, what the
# firmware's DEBUG channel (FILE, this run's part) said, each line as
# "[firmware-debug] <line>" -- when it matters: it holds an ASSERT, or the
# console (CLEAN) shows a firmware exception, whose header alone is the
# console's (the AArch64 handler prints its registers and backtrace as DEBUG).
# Before AARCH64 had a debug UART all of it was the console's, and so part of
# what this script printed; a caller reading that for an ASSERT or a dump
# still finds one. A clean run prints nothing of it.
_rq_print_fw_debug() {
    local slice
    [[ -s "$1" ]] || return 0
    slice=$(tr -d '\r' < "$1")
    if grep -aq 'ASSERT' <<< "$slice" || grep -aqE "$AXL_FW_EXCEPTION_RE" "$2" 2>/dev/null; then
        sed 's/^/[firmware-debug] /' <<< "$slice"
    fi
}

# Emit the caller's `--setvar NAME=VALUE` pairs as shell `set` commands. One
# definition used by every startup script (booted app, booted --nsh, pooled),
# so a --setvar cannot work in one and silently do nothing in another.
emit_setvars() {
    local sv
    for sv in ${SETVARS[@]+"${SETVARS[@]}"}; do
        echo "set ${sv%%=*} ${sv#*=}"
    done
}

# ---------------------------------------------------------------------------
# Pooled mode -- the header's "Pooled mode" is the contract (design §6.9).
# Decided before anything boot-specific runs (QEMU, firmware, the Shell's
# extraction): a pooled run needs none of it.
# ---------------------------------------------------------------------------
_rq_pool_why=""     # why a run inside a lease boots ("" = it pools)
_rq_pool_fail=""    # a pooled attempt's failure, which then boots
_rq_nsh_kept=()     # the --nsh lines a pooled run executes (boilerplate dropped)
_RQ_NO_APP="AXL-POOL-NO-APP"   # the pooled script's probe: the app was not delivered
# The lease's live-run marker (AXL_POOL_BG_MARKER, axl-common.sh: who holds
# it, who reads it). Every change to it is made under an exclusive flock on
# the share directory itself -- no lock file a guest's `ls` would show -- so
# a check and the write after it are one step: two callers finding the same
# stale marker cannot both take it, and a drop cannot remove a marker another
# run has just taken. Written to a file of its own and renamed into place, so
# a reader without the lock never sees it half written.
# The marker names one process for good: "<pid> <starttime>" (axl-common.sh).
# _rq_bg_live_locked CMD...: CMD under the lock (2 when it cannot be had; a
# share that cannot be opened says nothing on stderr -- the caller says why).
_rq_bg_live_locked() {
    local lk rc=0
    { exec {lk}< "$AXL_POOL_HOST_DIR"; } 2>/dev/null || return 2
    if ! flock -w 10 "$lk"; then exec {lk}<&-; return 2; fi
    "$@" || rc=$?
    exec {lk}<&-
    return "$rc"
}
# _rq_bg_live_names PID: the marker names PID -- the very process (its
# start time too), not a pid since reused.
_rq_bg_live_names() {
    local pid="" start=""
    { read -r pid start < "$AXL_POOL_HOST_DIR/$AXL_POOL_BG_MARKER"; } 2>/dev/null || return 1
    [[ "$pid" == "$1" && -n "$start" && "$start" == "$(axl_pid_starttime "$1")" ]]
}
# _rq_bg_live_write PID: the marker names PID (under the lock).
_rq_bg_live_write() {
    local m="$AXL_POOL_HOST_DIR/$AXL_POOL_BG_MARKER" start
    start=$(axl_pid_starttime "$1") || return 2
    [[ -n "$start" ]] || return 2
    { echo "$1 $start" > "$m.$1" && mv -f "$m.$1" "$m"; } 2>/dev/null || { rm -f "$m.$1"; return 2; }
}
# _rq_bg_live_take_locked / _rq_bg_live_take: take the marker for this
# script, replacing a stale one -- 0 taken, 1 a live run holds it, 2 it
# could not be written (the share, the lock). Taken BEFORE the restore.
_rq_bg_live_take_locked() {
    axl_pool_bg_live_pid > /dev/null && return 1
    _rq_bg_live_write "$$"
}
_rq_bg_live_take() { _rq_bg_live_locked _rq_bg_live_take_locked; }
# _rq_bg_live_pass FROM TO: the marker moved from pid FROM to pid TO, if FROM
# still holds it (the launcher handing it to the run's owner).
_rq_bg_live_pass_locked() {
    _rq_bg_live_names "$1" || return 1
    _rq_bg_live_write "$2"
}
_rq_bg_live_pass() { _rq_bg_live_locked _rq_bg_live_pass_locked "$@"; }
# _rq_bg_live_drop PID: the marker removed, if it still names PID.
_rq_bg_live_drop_locked() {
    _rq_bg_live_names "$1" && rm -f "$AXL_POOL_HOST_DIR/$AXL_POOL_BG_MARKER"
    return 0
}
_rq_bg_live_drop() { _rq_bg_live_locked _rq_bg_live_drop_locked "$1" || true; }
_rq_nsh_enters=1    # the run enters its directory (a --nsh without `fs0:` does not)

# _rq_nsh_word LINE: LINE trimmed and lowercased, as a Shell command compares.
_rq_nsh_word() {
    local w="${1#"${1%%[![:space:]]*}"}"
    w="${w%"${w##*[![:space:]]}"}"
    printf '%s' "${w,,}"
}

# _rq_nsh_check FILE: sets _rq_pool_why when FILE cannot run pooled, else
# _rq_nsh_kept. Line numbers in a reason are FILE's own (1-based).
_rq_nsh_check() {
    local -a lines
    local -A drop=()
    local i n first=-1 last=-1 w nxt
    mapfile -t lines < "$1"
    lines=("${lines[@]%$'\r'}")
    n=${#lines[@]}
    for (( i = 0; i < n; i++ )); do
        [[ -n "$(_rq_nsh_word "${lines[i]}")" ]] || continue
        (( first < 0 )) && first=$i
        last=$i
    done
    if (( first < 0 )) || [[ "$(_rq_nsh_word "${lines[first]}")" != "@echo -off" ]]; then
        _rq_pool_why="its --nsh does not start with @echo -off (a boot echoes each command)"
        return
    fi
    drop[$first]=1
    # The boilerplate after it: `fs0:`, then `cd \` -- each on the next
    # non-blank line, in that order. `fs0:` is what gives a boot's script a
    # current directory on its disk; without it a relative name finds
    # nothing, so a pooled run then does not enter its directory either.
    _rq_nsh_enters=0
    nxt=$first
    for w in "fs0:" "cd \\"; do
        for (( i = nxt + 1; i < n; i++ )); do
            [[ -n "$(_rq_nsh_word "${lines[i]}")" ]] && break
        done
        if (( i >= n )) || [[ "$(_rq_nsh_word "${lines[i]}")" != "$w" ]]; then
            break
        fi
        [[ "$w" == "fs0:" ]] && _rq_nsh_enters=1
        drop[$i]=1
        nxt=$i
    done
    # Not a --background run's: there the reset ENDS the run (its caller waits
    # for the guest to go), which nothing on a lease does -- it boots.
    if [[ "$BACKGROUND" != true ]] && (( last > first )) \
            && [[ -z "${drop[$last]:-}" && "$(_rq_nsh_word "${lines[last]}")" == "reset -s" ]]; then
        drop[$last]=1
    fi
    _rq_nsh_kept=()
    for (( i = 0; i < n; i++ )); do
        [[ -n "${drop[$i]:-}" ]] && continue
        _rq_nsh_kept+=("${lines[i]}")
        w=$(_rq_nsh_word "${lines[i]}")
        [[ "$w" == "#"* ]] && continue
        if [[ "$w" =~ ^(reset|exit)([[:space:]]|$) ]]; then
            _rq_pool_why="its --nsh runs ${BASH_REMATCH[1]} (line $(( i + 1 )))"
            return
        fi
        if [[ "$w" == *fs0:* ]]; then
            _rq_pool_why="its --nsh names fs0: (line $(( i + 1 )))"
            return
        fi
        if [[ "$w" =~ ^cd[[:space:]]+\\ ]]; then
            _rq_pool_why="its --nsh changes to a volume's root (line $(( i + 1 )))"
            return
        fi
    done
}

# _rq_pool_decide: _rq_pool_why = why this run, inside a lease, boots; empty
# when its machine is the lease's class and nothing else stands in the way.
_rq_pool_decide() {
    local opt="" diff
    _rq_pool_why=""
    if [[ "${AXL_RUN_QEMU_POOL:-}" == 0 ]]; then _rq_pool_why="AXL_RUN_QEMU_POOL=0"; return; fi
    if [[ "${QEMU_DRYRUN:-0}" == 1 ]]; then _rq_pool_why="QEMU_DRYRUN (it launches nothing)"; return; fi
    if [[ -z "$EFI_FILE" ]]; then _rq_pool_why="no app to run"; return; fi
    if [[ "${AXL_POOL_BG_LIVE:-}" == 1 ]]; then
        # common-test.sh's pooled background run: its server lives on the
        # leased guest, and a restore would end it.
        _rq_pool_why="the test's own background run holds the leased guest"; return
    fi
    if [[ "$ARCH" != "${AXL_POOL_ARCH:-}" ]]; then
        _rq_pool_why="--arch $ARCH; the lease is ${AXL_POOL_ARCH:-of no arch}"
        return
    fi
    # The way of running a pooled guest cannot give. First wins. A screenshot
    # and its input are done over the lease's QMP (_rq_pool_shot); input
    # without a screenshot is a booted mode of its own. Keys typed on a USB
    # keyboard are lost at the agent's 1 ms tick, so they need a class whose
    # agent leaves the firmware's tick alone (agent_latency = "firmware").
    if [[ -z "$SCREENSHOT" && -n "$SENDKEY_SEQ$SENDMOUSE_SEQ$HOLDKEY_SEQ" ]]; then
        opt="--sendkey/--sendmouse/--holdkey without --screenshot"
    elif [[ -n "$SENDKEY_SEQ$HOLDKEY_SEQ" && "${AXL_POOL_AGENT_LATENCY:-}" != firmware ]]; then
        opt="--sendkey/--holdkey on a class whose agent_latency is ${AXL_POOL_AGENT_LATENCY:-unknown}, not firmware"
    elif [[ -n "$DISPLAY_BACKEND" ]];   then opt="--display/--gui/--vnc"
    elif [[ "$INTERACTIVE" == true ]];  then opt=--interactive
    elif [[ -n "$GDB_PORT" ]];          then opt=--gdb
    elif [[ -n "$SERIAL_SOCKET" ]] && ! command -v socat > /dev/null 2>&1; then
        # The socket's bridge to the lease's serial input is socat's.
        opt="--serial-socket without socat"
    elif [[ -n "$MONITOR_SOCKET$QMP_SOCKET" ]]; then opt="--monitor-socket/--qmp-socket"
    elif [[ "$REBOOT" == true ]];       then opt=--reboot
    elif [[ "$BOOT_TARGET" == true ]];  then opt=--boot-target
    elif [[ -n "${SHELL_OVERRIDE:-}" ]]; then opt=--shell
    elif [[ "$QCOW2" == true || -n "$STATE_DIR" ]]; then opt="--qcow2/--state-dir"
    elif [[ -n "$HOSTFWD_BIND" ]];      then opt=--hostfwd-bind
    elif [[ -n "$TAP_IFACE" ]];         then opt=--tap
    fi
    if [[ -n "$opt" ]]; then _rq_pool_why="$opt: not done on a pooled guest"; return; fi
    # --mount: a mount class's lease has a volume of its own, the guest's fs1:
    # as a boot's --mount is, over a directory this run fills from DIR
    # (_rq_pool_begin). A test's script names it FS1:, so a lease whose
    # mount is another volume boots; so does a DIR that IS that directory or
    # lies inside it (a --background run's MOUNT_DIR= passed back in): the
    # run's restore empties it before the fill could read it.
    if [[ -n "$MOUNT_DIR" ]]; then
        if [[ -z "${AXL_POOL_MOUNT_HOST_DIR:-}" ]]; then
            _rq_pool_why="--mount: the lease's class has no mount (no AXL_POOL_MOUNT_HOST_DIR)"; return
        fi
        local mreal
        mreal=$(cd "$AXL_POOL_MOUNT_HOST_DIR" 2> /dev/null && pwd -P) || mreal="$AXL_POOL_MOUNT_HOST_DIR"
        if [[ "$MOUNT_DIR" == "$mreal" || "$MOUNT_DIR" == "$mreal"/* ]]; then
            _rq_pool_why="--mount $MOUNT_DIR: inside the lease's own mount, which the run's restore empties"; return
        fi
        # (The other way round, the fill would copy DIR into a part of itself.)
        if [[ "$mreal" == "$MOUNT_DIR"/* ]]; then
            _rq_pool_why="--mount $MOUNT_DIR: it holds the lease's own mount"; return
        fi
        if [[ "${AXL_POOL_MOUNT_VOLUME:-}" != [fF][sS]1: ]]; then
            _rq_pool_why="--mount: the lease's mount is ${AXL_POOL_MOUNT_VOLUME:-unnamed}, a boot's is fs1:"; return
        fi
        if [[ "$MOUNT_TAG" != "$MOUNT_TAG_DEFAULT" ]]; then
            _rq_pool_why="--mount DIR:$MOUNT_TAG: the lease's mount has the pool's tag, not $MOUNT_TAG"; return
        fi
    fi
    # --hostfwd: added to the leased guest at run time, over its QMP socket
    # (_rq_pool_fwd), as port numbers. (Without --net it forwards nothing,
    # booted or pooled: it is part of the user network --net makes.)
    local f
    if [[ "$NET" == true ]] && (( ${#HOSTFWDS[@]} > 0 )); then
        if [[ -z "${AXL_POOL_QMP:-}" ]]; then
            _rq_pool_why="--hostfwd: the lease names no QMP socket (AXL_POOL_QMP)"; return
        fi
        for f in "${HOSTFWDS[@]}"; do
            if ! [[ "$f" =~ ^(auto|[1-9][0-9]{0,4}):([1-9][0-9]{0,4})$ ]] \
               || (( BASH_REMATCH[2] > 65535 )) \
               || { [[ "${BASH_REMATCH[1]}" != auto ]] && (( BASH_REMATCH[1] > 65535 )); }; then
                _rq_pool_why="--hostfwd $f: not HOST:GUEST port numbers (HOST may be auto)"; return
            fi
        done
    fi
    # --tpm: the lease's own TPM -- a TPM class's (axlvmpool DESIGN item 53),
    # which the lease exports nothing about -- read from its QEMU: the
    # tpm-tis a booted --tpm run adds (AARCH64's tpm-tis-device reports as
    # tpm-tis too). Its state is the snapshot's: every run of the lease meets
    # the same seeds; a --tpm-state DIR is not used.
    if [[ "$TPM_ENABLED" == true ]]; then
        local tout trc=0 tmodel
        if [[ -z "${AXL_POOL_QMP:-}" ]]; then
            _rq_pool_why="--tpm: the lease names no QMP socket (AXL_POOL_QMP)"; return
        fi
        tout=$(_rq_axlpool qmp "$AXL_POOL_QMP" query-tpm 2> /dev/null) || trc=$?
        if (( trc != 0 )); then
            _rq_pool_why="--tpm: the lease's QEMU did not answer query-tpm (exit $trc)"; return
        fi
        tmodel=""
        if [[ "$tout" =~ \"model\":\ *\"([^\"]*)\" ]]; then tmodel="${BASH_REMATCH[1]}"; fi
        if [[ -z "$tmodel" ]]; then
            _rq_pool_why="--tpm: the lease's machine has no TPM (query-tpm: ${tout//$'\n'/ })"; return
        fi
        if [[ "$tmodel" != tpm-tis ]]; then
            _rq_pool_why="--tpm: the lease's TPM is $tmodel, not the tpm-tis a boot adds"; return
        fi
    fi
    # The machine: the lease's class's, fact for fact (_rq_machine_diff).
    if [[ -z "${AXL_POOL_CLASS_ARGS+set}" ]]; then
        _rq_pool_why="the lease names no machine (no AXL_POOL_CLASS_ARGS)"; return
    fi
    if ! diff=$(_rq_machine_diff); then
        _rq_pool_why="run-qemu.sh could not read the ${AXL_POOL_CLASS:-?} class's options"; return
    fi
    if [[ -n "$diff" ]]; then
        _rq_pool_why="the machine is not the ${AXL_POOL_CLASS:-?} class's: $diff"; return
    fi
    # Interpolated into Shell lines: only what a lease directory can be.
    if ! [[ "${AXL_POOL_GUEST_DIR:-}" =~ ^[A-Za-z0-9]+:\\[A-Za-z0-9._-]+$ ]]; then
        _rq_pool_why="an unexpected AXL_POOL_GUEST_DIR [${AXL_POOL_GUEST_DIR:-}]"; return
    fi
    if [[ -n "$CUSTOM_NSH" ]]; then
        if [[ ! -f "$CUSTOM_NSH" ]]; then _rq_pool_why="its --nsh is not a file"; return; fi
        _rq_nsh_check "$CUSTOM_NSH"
        [[ -z "$_rq_pool_why" ]] || return 0
    fi
    # Last -- a run that boots anyway does not wait for it: an earlier pooled
    # --background run of this script still live (the lease's marker); the
    # restore would end it. A run just ended is let finish (up to 5 s).
    local live=""
    if live=$(axl_pool_bg_live_wait 5); then
        _rq_pool_why="an earlier --background run holds the leased guest (pid $live)"; return
    fi
}

# The pool's command line, run to completion (axl-common.sh axl_pool_cli:
# AXL_POOL_CLI replaces it, a test's stub).
_rq_axlpool() {
    axl_pool_cli "$@"
}

# _rq_record_inputs FILE...: the skip cache's inputs for this test (the
# booted path records its own; lib/test-cache.sh). Through test-cache.sh's own
# cache_record_input, never a hand-built file name: this once wrote
# "<test>.inputs" itself, which missed the pooled "@pool" file and then the
# per-arch "@<arch>" one -- recording into a file nothing reads, so the test
# could never be skipped.
_rq_record_inputs() {
    local lib f
    lib="$(dirname "${BASH_SOURCE[0]}")/../test/integration/lib/test-cache.sh"
    [[ -n "${AXL_TEST_CACHE:-}" && -d "${AXL_TEST_CACHE:-/nonexistent}" \
       && -n "${AXL_TEST_PROFILE_NAME:-}" && -f "$lib" ]] || return 0
    # shellcheck source=../test/integration/lib/test-cache.sh
    source "$lib"
    for f in "$@"; do
        [[ -n "$f" && -f "$f" ]] || continue
        cache_record_input "$AXL_TEST_PROFILE_NAME" "$f"
    done
}

# _rq_clean_log RAW CLEAN: a serial log with ANSI/DEC escape sequences and
# carriage returns stripped. The param byte class is the full CSI parameter
# range (ECMA-48 0x30-0x3F) so DEC private modes like ESC[=3h and ESC[?25l
# strip cleanly, not just numeric/semicolon CSI like ESC[2J; standalone ESC(
# / ESC) charset designators, which UEFI consoles emit on init, go too.
_rq_clean_log() {
    axl_strip_escapes "$1" | tr -d '\r' > "$2"
}

# Both gates sample at 0.25 s, so they report exact quarter-seconds plus the
# raw tick count: with --sendkey-settle 0 a gate's wait is the only readout of
# the guest's post-key repaint latency, and its margin is invisible at 1 s.
# ${1:-0}: an unset argument would hand awk a bare `/4`, a parse error on
# stderr in place of a number.
_ticks_secs() { awk "BEGIN{printf \"%.2f\", ${1:-0}/4}"; }

# _rq_seen LOG OFF ERE: how many lines of LOG past byte OFF match ERE.
_rq_seen() {
    tail -c "+$(( $2 + 1 ))" "$1" 2>/dev/null | /usr/bin/grep -acE "$3" || true
}

# _rq_gate_sendkey_after LOG OFF: --sendkey-after -- wait until the guest
# prints SENDKEY_AFTER (in LOG past byte OFF) before any key is typed, instead
# of a wall clock that does not move when the host slows down (keys typed
# before the app bound ConIn read as an app bug). Bounded: on expiry it types
# anyway and says why. Booted and pooled runs share it, messages included.
_rq_gate_sendkey_after() {
    local log="$1" off="$2" cap ticks=0
    cap=$(( TIMEOUT - 5 )); (( cap < 5 )) && cap=5
    while (( $(_rq_seen "$log" "$off" "$SENDKEY_AFTER") == 0 )); do
        if (( ticks >= cap * 4 )); then
            echo "[run-qemu] WARNING: --sendkey-after '$SENDKEY_AFTER' not seen" \
                 "in ${cap}s; typing anyway (keys may be lost)" >&2
            break
        fi
        sleep 0.25
        ticks=$(( ticks + 1 ))
    done
    echo "[run-qemu] --sendkey-after: guest ready after $(_ticks_secs $ticks)s" "($ticks ticks)" >&2
    sleep 0.5   # let the app finish the paint that followed its marker
}

# _rq_gate_screenshot_after LOG OFF: --screenshot-after ERE
# [--screenshot-after-count N] -- wait for the guest to say it finished
# painting (counted past OFF, the log's size before the first key, so a
# marker printed earlier cannot satisfy it). COUNT, because an app that
# repaints per key emits the marker at key 1; a first-match gate would capture
# the torn frame it exists to prevent. A marker seen MORE often than waited
# for is said: the gate stopped at an earlier paint. Booted and pooled runs
# share it.
_rq_gate_screenshot_after() {
    local log="$1" off="$2" want cap ticks=0 seen=0
    want="${SCREENSHOT_AFTER_COUNT:-1}"
    if [[ ! "$want" =~ ^[0-9]+$ ]] || (( want < 1 )); then
        echo "[run-qemu] --screenshot-after-count: '$want' is not a positive" \
             "integer; using 1" >&2
        want=1
    fi
    cap=$(( TIMEOUT - 3 )); (( cap < 3 )) && cap=3
    while :; do
        seen=$(_rq_seen "$log" "$off" "$SCREENSHOT_AFTER")
        (( seen >= want )) && break
        if (( ticks >= cap * 4 )); then
            echo "[run-qemu] WARNING: --screenshot-after '$SCREENSHOT_AFTER' seen" \
                 "$seen time(s), wanted $want, in ${cap}s;" \
                 "capturing anyway (frame may be mid-repaint)" >&2
            break
        fi
        sleep 0.25
        ticks=$(( ticks + 1 ))
    done
    echo "[run-qemu] --screenshot-after: $seen/$want match(es)" \
         "after $(_ticks_secs $ticks)s ($ticks ticks)" >&2
    if (( seen > want )); then
        echo "[run-qemu] WARNING: '$SCREENSHOT_AFTER' matched $seen times but the" \
             "gate waited for $want. If your app emits this marker per REPAINT," \
             "pass --screenshot-after-count $seen or make the marker" \
             "self-identifying (e.g. 'PAINT n=3'); otherwise the capture was gated" \
             "on an EARLIER paint." >&2
    fi
}

# _rq_shot_save PPM DEST: QEMU's `screendump` writes PPM; DEST's extension
# says what to write -- a .ppm is copied, anything else converted with
# ImageMagick, else Pillow. With neither, it refuses to name a PPM a PNG: it
# keeps the PPM beside DEST, says so, and returns 1.
_rq_shot_save() {
    local src="$1" dest="$2" ext
    ext="${dest##*.}"
    ext="${ext,,}"
    if [[ "$ext" == "ppm" ]]; then
        cp "$src" "$dest"
    elif command -v convert &>/dev/null; then
        convert "$src" "$dest"
    elif python3 -c 'import PIL' 2>/dev/null; then
        python3 -c '
import sys
from PIL import Image
Image.open(sys.argv[1]).save(sys.argv[2])
' "$src" "$dest"
    else
        echo "ERROR: --screenshot $dest requires ImageMagick (convert) or Python Pillow for .${ext} output" >&2
        echo "       install one of:  dnf install ImageMagick   |   pip install pillow" >&2
        echo "       or use a .ppm destination to skip conversion" >&2
        cp "$src" "${dest%.*}.ppm"
        echo "Raw PPM saved instead: ${dest%.*}.ppm" >&2
        return 1
    fi
    echo "Screenshot saved: $dest"
}

# _rq_pool_shot OFF PTMP: a --screenshot run on the leased guest, while the
# agent runs its script: the booted mode's gates, its input, and its capture,
# over the lease's QMP (send-key, input-send-event, screendump -- named
# commands, no human monitor) with the guest's console read past OFF. The
# capture is written to PTMP/screenshot.ppm. The timings are the booted
# mode's: SHOT_WAIT (or --timeout - 3) when nothing gates the input.
_rq_pool_shot() {
    local off="$1" ptmp="$2" log="$AXL_POOL_SERIAL" ticks key part keys hk hk_code hk_ms
    local m fx fy click vx vy key_delay=0.4 wait
    local -a _rq_parts=()
    [[ "$ARCH" == AARCH64 ]] && key_delay=1.0
    _rq_pq() { _rq_axlpool qmp "$AXL_POOL_QMP" "$@" > /dev/null 2>&1; }
    if [[ -n "$SENDKEY_AFTER" ]]; then
        _rq_gate_sendkey_after "$log" "$off"
    else
        wait="${SHOT_WAIT:-$((TIMEOUT - 3))}"; (( wait < 3 )) && wait=3
        sleep "$wait"
    fi
    local sa_off
    sa_off=$(stat -c %s "$log" 2>/dev/null || echo 0)
    if [[ -n "$SENDKEY_SEQ" ]]; then
        for key in $SENDKEY_SEQ; do
            # An HMP sendkey token ("ctrl-alt-delete", "0x1c") as QMP send-key:
            # its parts are qcodes, or a raw keycode in hex.
            keys=""
            IFS='-' read -ra _rq_parts <<< "$key"
            for part in "${_rq_parts[@]}"; do
                [[ -n "$keys" ]] && keys+=","
                if [[ "$part" =~ ^0x[0-9a-fA-F]+$ ]]; then
                    keys+="{\"type\":\"number\",\"data\":$(( part ))}"
                else
                    keys+="{\"type\":\"qcode\",\"data\":\"$part\"}"
                fi
            done
            _rq_pq send-key "{\"keys\":[$keys]}" \
                || echo "[run-qemu] QMP send-key FAILED: $key" >&2
            sleep "$key_delay"
        done
        sleep "$(awk "BEGIN{printf \"%.3f\", ${SENDKEY_SETTLE_MS:-1500}/1000}")"
    fi
    if [[ -n "$HOLDKEY_SEQ" ]]; then
        for hk in $HOLDKEY_SEQ; do
            IFS=':' read -r hk_code hk_ms <<< "$hk"
            [[ -z "$hk_ms" ]] && hk_ms=500
            if [[ -z "$hk_code" || ! "$hk_ms" =~ ^[0-9]+$ ]]; then
                echo "[run-qemu] --holdkey: bad spec '$hk' (want QCODE:MS); skipping" >&2
                continue
            fi
            # One named command: QEMU presses the key and releases it after
            # hold-time ms on its own timer -- exact, whatever a process start
            # costs (a 60 ms tap must not cross UsbKbDxe's ~500 ms repeat
            # delay on a loaded host). Then wait the hold out, as a booted run.
            _rq_pq send-key "{\"keys\":[{\"type\":\"qcode\",\"data\":\"$hk_code\"}],\"hold-time\":$hk_ms}" \
                || echo "[run-qemu] QMP --holdkey FAILED: $hk" >&2
            sleep "$(awk "BEGIN{printf \"%.3f\", $hk_ms/1000}")"
        done
        sleep 1.5
    fi
    if [[ -n "$SENDMOUSE_SEQ" ]]; then
        # One call per event, as the lease's QMP proxy takes them.
        _rq_ise() { local a; for a in "$@"; do _rq_pq input-send-event "$a" || true; done; }
        _rq_mouse_inject "$key_delay"
    fi
    if [[ -n "$SCREENSHOT_AFTER" ]]; then
        _rq_gate_screenshot_after "$log" "$sa_off"
    fi
    for ticks in 1 2 3; do
        _rq_pq screendump "{\"filename\":\"$ptmp/screenshot.ppm\"}" && break
        sleep 1
    done
    for ticks in $(seq 1 20); do [[ -s "$ptmp/screenshot.ppm" ]] && break; sleep 0.1; done
}

# _rq_run_pooled: the run on the leased guest. On success it prints what a
# booted run prints and EXITS; on a pool failure it returns 0 with the reason
# in _rq_pool_fail, having printed nothing. (Never a non-zero return: it is
# called as a plain command so that `set -e` holds inside it, as it does for
# the booted path -- `f || ...` would turn errexit off for its whole body.)
_rq_sentinel=""
# _rq_pool_stage: the run's own directory in the lease's share -- the next
# number, the earlier runs' removed -- with the app and the staged files.
# Sets _rq_call (its host path) and _rq_gcall (its path on the share's
# volume, `\lease-1\rq-3`); on a failure, _rq_pool_fail.
_rq_call="" _rq_gcall=""
_rq_pool_stage() {
    local dir host d k n=0
    dir="${AXL_POOL_GUEST_DIR#*:}"
    host="$AXL_POOL_HOST_DIR"
    for d in "$host"/rq-*; do
        k="${d##*/rq-}"
        [[ -d "$d" && "$k" =~ ^[0-9]+$ ]] && (( k > n )) && n=$k
        rm -rf "$d"
    done
    n=$(( n + 1 ))
    _rq_call="$host/rq-$n"
    _rq_gcall="$dir\\rq-$n"
    mkdir -p "$_rq_call" || { _rq_pool_fail="cannot make $_rq_call"; return 0; }
    cp "$EFI_FILE" "$_rq_call/$EFI_NAME"
    _rq_stage_files "$_rq_call"
    # The Shell looks a bare `tool` up as tool.EFI -- the extension upper
    # case. FAT matches it; the share (virtio-fs over a Linux directory) is
    # case-sensitive and does not. So each staged .efi is reachable by that
    # name too, as on a boot disk: a COPY -- a hard link (one inode, two
    # names) makes the guest's VirtioFsDxe fail to run either name
    # (measured: the agent answers not-run for `tool.efi` too).
    while IFS= read -r -d '' d; do
        cp -f "$d" "${d%.efi}.EFI"
    done < <(find "$_rq_call" -type f -name '*.efi' -print0)
    axl_observe_staged "$_rq_call"
}
# _rq_pool_script VOL: the run's script, run-qemu.nsh in its directory, with
# VOL (`fs1:`) the volume the Shell running it calls the share.
_rq_pool_script() {
    local vol="$1" gcall="$_rq_gcall"
    {
        echo "@echo -off"
        if [[ "$_rq_nsh_enters" == 1 ]]; then
            echo "$vol"
            echo "cd $gcall"
        fi
        # A boot's Shell searches its disk's root (FS0:\efi\tools\;
        # FS0:\efi\boot\;FS0:\), so a bare `tool` finds tool.efi there; the
        # leased Shell's path names its own volumes. This run's directory
        # stands in for that root.
        echo "set -v path $vol$gcall\\efi\\tools\\;$vol$gcall\\efi\\boot\\;$vol$gcall\\"
        emit_setvars
        # The `@cd .` below hides the status a share that did not deliver the
        # app would leave (0xE, which the agent reported as not-run and this
        # mode then booted), so a run that names an app -- a --nsh run too --
        # probes for it and says so: its marker is a pool failure. By full
        # path (a --nsh run need not enter its directory), and before the
        # sentinel, so the caller's output never holds it.
        if [[ -n "$EFI_NAME" ]]; then
            echo "if not exist $vol$gcall\\$EFI_NAME then"
            echo "  echo $_RQ_NO_APP"
            echo "endif"
        fi
        echo "echo $APP_OUTPUT_SENTINEL"
        if [[ -n "$CUSTOM_NSH" ]]; then
            printf '%s\n' ${_rq_nsh_kept[@]+"${_rq_nsh_kept[@]}"}
        elif [[ "$IS_DRIVER" == true ]]; then
            echo "load $EFI_NAME"
        elif [[ ${#EFI_ARGS[@]} -gt 0 ]]; then
            echo "$EFI_NAME ${EFI_ARGS[*]}"
        else
            echo "$EFI_NAME"
        fi
        # Last, `@cd .` -- the one silent command that sets %lasterror% to 0.
        # The agent reads a script whose last status is 0xE as "not run" (it
        # cannot tell that from a script never found: axl-shell.h, the 0xE
        # row), so a run whose last command was a missing-file `type`, or an
        # app returning 14, booted instead. A boot discards the status too.
        # The `@`: a kept `echo -on` line must not make the Shell echo it.
        echo "@cd ."
    } > "$_rq_call/run-qemu.nsh"
}
# _rq_pool_begin: what every pooled run does first -- its temp dir
# (_rq_ptmp), the run's directory staged, the guest restored to a fresh
# machine when something has used it, marked used, and the firmware DEBUG log
# found. Sets _rq_restore_s, _rq_fwlog and
# _rq_fwoff; on a pool failure, _rq_pool_fail (the temp dir already gone).
_rq_restore_s="" _rq_fwlog="" _rq_fwoff=0
_rq_pool_begin() {
    local rc=0 out t0 t1
    # Global: the EXIT trap reads it after this function has returned.
    _rq_ptmp=$(mktemp -d -t axl-rqpool.XXXXXXXX)
    # The sentinel goes with the temp dir on ANY exit: a signal mid-run would
    # otherwise leave it, and the sampler polling a guest that lives on.
    axl_trap_cleanup '[[ -n "$_rq_sentinel" ]] && kill "$_rq_sentinel" 2>/dev/null; rm -rf "$_rq_ptmp"'
    _rq_pool_stage
    if [[ -n "$_rq_pool_fail" ]]; then _rq_pool_end; return 0; fi

    # A fresh machine, as a boot gives (the restore drops what an earlier
    # run, or the test itself, left in the guest) -- unless nothing has used
    # the guest since the pool granted it clean (the guest-used mark,
    # axl-common.sh axl_pool_guest_used): a lease's first run then skips a
    # restore that would change nothing (restore=- on its TIMING line).
    _rq_tm_begin pooled
    if axl_pool_guest_used; then
        axl_timing_now t0
        out=$(_rq_axlpool restore 2>&1) || rc=$?
        if (( rc != 0 )); then
            _rq_pool_fail="the pool could not restore the guest (exit $rc: ${out%%$'\n'*})"
            _rq_tm_start=""
            _rq_pool_end
            return 0
        fi
        axl_timing_now t1
        axl_timing_secs _rq_restore_s $(( t1 - t0 ))
    else
        _rq_restore_s="-"
    fi
    # Marked BEFORE anything below touches the guest (forwards, the run):
    # whatever runs on it next must restore it. Unmarked, it would not.
    if ! axl_pool_mark_used; then
        _rq_pool_fail="could not mark the leased guest used ($AXL_POOL_USED_MARK_FILE)"
        _rq_tm_start=""
        _rq_pool_end
        return 0
    fi

    # The guest's firmware DEBUG output (an AARCH64 guest's debug UART, an
    # X64 guest's debugcon): its log, beside the console's in the guest's
    # state dir, from here on.
    _rq_fwlog="$(dirname "$AXL_POOL_SERIAL")/firmware-debug.log"
    if [[ ! -f "$_rq_fwlog" ]]; then
        # Nothing to read an ASSERT from: a boot, not a blind run.
        _rq_pool_fail="the leased $ARCH guest has no firmware debug log ($_rq_fwlog)"
        _rq_tm_start=""
        _rq_pool_end
        return 0
    fi
    _rq_fwoff=$(stat -c %s "$_rq_fwlog" 2>/dev/null || echo 0)

    # The lease's mount, filled from --mount's DIR: after the restore (the
    # pool empties the mount there, and at the grant), before anything of the
    # run starts. A boot after a failure here mounts DIR itself.
    # (The fill's state is a foreground run's alone: a --background run
    # copies nothing back.)
    if [[ -n "$MOUNT_DIR" ]] && ! { _rq_dir_mirror "$MOUNT_DIR" "$AXL_POOL_MOUNT_HOST_DIR" \
            && { [[ "$BACKGROUND" == true ]] \
                 || _rq_tree_state "$AXL_POOL_MOUNT_HOST_DIR" "$_rq_ptmp/mount.filled"; }; }; then
        _rq_pool_fail="could not fill the lease's mount ($AXL_POOL_MOUNT_HOST_DIR) from $MOUNT_DIR"
        _rq_tm_start=""
        _rq_pool_end
        return 0
    fi

    # The run's forwards: after the restore (which dropped every earlier
    # run's), before anything of the run starts.
    _rq_pool_fwd
    if [[ -n "$_rq_pool_fail" ]]; then
        _rq_pool_undo_fwds
        _rq_tm_start=""
        _rq_pool_end
        return 0
    fi
}
# _rq_dir_mirror SRC DST: DST's contents made SRC's -- everything in DST
# removed, then SRC's entries (dotfiles too) copied in with their modes and
# times. DST itself stays, its own mode too: a lease's mount is served by its
# inode, and `cp -a SRC/. DST` would give DST SRC's mode (a read-only DIR, a
# mount the guest cannot write). Non-zero when either step failed; its
# messages are the caller's to say.
_rq_dir_mirror() {
    find "$2" -mindepth 1 -maxdepth 1 -exec rm -rf {} + 2> /dev/null \
        && find "$1" -mindepth 1 -maxdepth 1 -exec cp -a -t "$2" {} + 2> /dev/null
}
# _rq_tree_state DIR OUT: DIR's entries as OUT.lines (kind, size, mtime,
# ctime, mode and path of each, NUL-ended) and OUT.paths (the paths alone),
# each sorted -- the state _rq_mount_back compares the guest's leavings
# against. The ctime is what no guest can set: a same-size rewrite whose
# mtime was put back (tar -x, a preserving cp, an sftp setstat) still moves
# it, and reading moves nothing. An entry that goes while the walk runs (a
# guest --timeout left running) is not an error.
_rq_tree_state() {
    find "$1" -ignore_readdir_race -mindepth 1 -printf '%y %s %T@ %C@ %m\t%P\0' 2> /dev/null \
            | LC_ALL=C sort -z > "$2.lines" \
        && find "$1" -ignore_readdir_race -mindepth 1 -printf '%P\0' 2> /dev/null \
            | LC_ALL=C sort -z > "$2.paths"
}
# _rq_mount_back MOUNT DIR STATE: the guest's changes to MOUNT since STATE
# (_rq_tree_state at the fill) made in DIR -- what it removed removed, what it
# added or changed (its kind, size, mtime, ctime or mode) copied -- and
# nothing else: what the host wrote into DIR meanwhile stays, as a booted
# run's virtiofs serves both writers. Where both wrote one path the guest's
# change wins (its removal too). A directory comes back as a directory, not
# its mode or times. Non-zero when a step failed.
_rq_mount_back() {
    local m="$1" d="$2" st="$3" now="$3.now" l p
    _rq_tree_state "$m" "$now" || return 1
    LC_ALL=C comm -z -23 "$st.paths" "$now.paths" > "$now.gone" || return 1
    # In PATH order (a parent before its children), not the lines' own order
    # -- kind, then size as text: a child directory would be made before its
    # parent, through whatever DIR still has at the parent's path (a symlink
    # out of DIR, a file).
    LC_ALL=C comm -z -13 "$st.lines" "$now.lines" | LC_ALL=C sort -z -t $'\t' -k2 > "$now.new" \
        || return 1
    # Removed: a path at the fill that is gone now (a parent before its
    # children, in sorted order: a child's rm then finds nothing, harmlessly).
    while IFS= read -r -d '' p; do
        rm -rf "${d:?}/$p" || return 1
    done < "$now.gone"
    # Added or changed: an entry now that is not, as it is, at the fill. A
    # directory is made (its contents are entries of their own); anything
    # else replaces what DIR has at the path, a directory there too.
    while IFS= read -r -d '' l; do
        p="${l#*$'\t'}"
        if [[ -d "$m/$p" && ! -L "$m/$p" ]]; then
            { [[ -d "$d/$p" && ! -L "$d/$p" ]] || { rm -rf "${d:?}/$p" && mkdir -p "$d/$p" 2> /dev/null; }; } \
                || return 1
        else
            { [[ ! -d "$d/$p" || -L "$d/$p" ]] || rm -rf "${d:?}/$p"; } || return 1
            # -T: a symlink at the path (to a directory, maybe outside DIR) is
            # replaced, never copied into.
            cp -a -T --remove-destination "$m/$p" "$d/$p" 2> /dev/null || return 1
        fi
    done < "$now.new"
}
# _rq_pool_fwd: the run's --hostfwd forwards (with --net, as booted) added to
# the leased guest's user network as HMP hostfwd_add on 127.0.0.1, through
# `axlvmpool qmp` -- common-test.sh's shape, the one the pool's QMP proxy
# carries. An `auto` host port is claimed as booted (axl_alloc_host_port: the
# claim is this script's, and a --background run's owner inherits it) and
# written back into HOSTFWDS, so a boot after a pool failure forwards the SAME
# port; once every forward is in, the ports are said on stderr as booted
# (_rq_hf_said: a boot after that does not say them again). QEMU refusing a
# forward -- a host port another process holds -- is the run's failure, as
# booted: reported, exit 1 (_rq_pool_fwd_fail). No answer, or any other, is a
# pool failure (_rq_pool_fail): the run boots. A forward is counted as ON the
# guest from the moment it is asked for (_rq_pool_fwds) and only a confirmed
# refusal takes it off: a call that failed after sending (`axlvmpool qmp`'s "no
# answer"), or an answer that is not exactly `""`, may have added it, and a
# boot on the same port beside it would read as "port in use".
_rq_pool_fwds=""   # forwards this run (may have) added to the leased guest
_rq_pool_auto=()   # HOSTFWDS indexes that were `auto` (_rq_pool_undo_fwds)
_rq_hf_said=""
_rq_pool_fwd() {
    local i fwd host guest rule out rc why _hf
    [[ "$NET" == true ]] || return 0
    for i in "${!HOSTFWDS[@]}"; do
        fwd="${HOSTFWDS[i]}"
        host="${fwd%%:*}" guest="${fwd##*:}"
        if [[ "$host" == auto ]]; then
            axl_alloc_host_port host || _rq_pool_fwd_fail
            HOSTFWD_CHOSEN+=("HOSTFWD_${guest}=${host}")
            HOSTFWDS[i]="$host:$guest"
            _rq_pool_auto+=("$i")
        fi
        rule="tcp:127.0.0.1:${host}-:${guest}"
        _rq_pool_fwds+=" $rule"
        rc=0
        out=$(_rq_axlpool qmp "$AXL_POOL_QMP" human-monitor-command \
                  "{\"command-line\": \"hostfwd_add net0 $rule\"}" 2>&1) || rc=$?
        if (( rc == 0 )) && [[ "$out" == '""' ]]; then
            continue
        fi
        # QEMU's answer is a JSON string: its quotes and the \r\n it ends
        # with dropped, it is the line a booted QEMU's refusal holds.
        why="${out#\"}" why="${why%\"}" why="${why//\\r/}" why="${why//\\n/}"
        if (( rc == 0 )) && [[ "$why" == "Could not set up host forwarding rule"* ]]; then
            _rq_pool_fwds="${_rq_pool_fwds% "$rule"}"   # refused: not on the guest
            printf '%s\n' "$why" > "$_rq_ptmp/hostfwd.log"
            if [[ "$BACKGROUND" == true ]]; then
                axl_report_hostfwd_failure "$_rq_ptmp/hostfwd.log" "run-qemu.sh --background" || true
            else
                axl_report_hostfwd_failure "$_rq_ptmp/hostfwd.log" "run-qemu.sh" || true
            fi
            _rq_pool_fwd_fail
        fi
        _rq_pool_fail="the pool could not add the forward $rule (exit $rc: ${out%%$'\n'*})"
        return 0
    done
    for _hf in ${HOSTFWD_CHOSEN[@]+"${HOSTFWD_CHOSEN[@]}"}; do
        echo "[run-qemu] $_hf" >&2
    done
    _rq_hf_said=1
}
# _rq_pool_undo_fwds: this run's forwards gone from the leased guest -- by a
# restore (the pool's drops every forward but the agent's), the only removal
# its QMP proxy carries -- so a host port it holds is free for a boot or the
# next run. When that restore fails the guest may keep them, so the boot
# cannot have the same host ports. Once the ports were said (_rq_hf_said) a
# boot on others would say a second, different HOSTFWD_ line: the run fails
# instead, saying why. Before that, an `auto` one is claimed afresh by the
# boot; a fixed one is the boot's to report as taken.
_rq_pool_undo_fwds() {
    local out i
    [[ -n "$_rq_pool_fwds" ]] || return 0
    _rq_pool_fwds=""
    out=$(_rq_axlpool restore 2>&1) && return 0
    if [[ -n "$_rq_hf_said" ]]; then
        # Its pooled attempt was a pool failure (no TIMING line of its own)
        # and no boot follows: the timing log says why it ended, in place of
        # one.
        echo "ERROR: run-qemu.sh: a pool failure after this run's forwards went in, and the leased guest's restore failed (${out%%$'\n'*}): it may still hold the host ports said above, so the run cannot boot on them" >&2
        axl_timing_emit "run-qemu: ended inside a ${AXL_POOL_CLASS:-?} lease, rc=1: the restore that drops this run's forwards failed after a pool failure (${out%%$'\n'*})"
        _rq_bg_live_drop "$$"
        exit 1
    fi
    axl_timing_emit "run-qemu: the leased guest's restore failed (${out%%$'\n'*}); it may keep this run's forwards: any auto port is claimed afresh"
    for i in ${_rq_pool_auto[@]+"${_rq_pool_auto[@]}"}; do
        HOSTFWDS[i]="auto:${HOSTFWDS[i]##*:}"
    done
    _rq_pool_auto=()
    HOSTFWD_CHOSEN=()
    _rq_hf_said=""
}
# _rq_pool_fwd_fail: a forward the run cannot have (said already): the
# forwards it added undone, its TIMING line (rc 1, as a booted run's), its
# temp dir and the lease's live-run marker gone; exit 1.
_rq_pool_fwd_fail() {
    _rq_pool_undo_fwds
    _rq_tm_extra="restore=$_rq_restore_s"
    _rq_tm_end 1
    _rq_pool_end
    _rq_bg_live_drop "$$"
    exit 1
}
_rq_run_pooled() {
    local vol rc=0 out off size prev stable epid fwlog fwoff k
    local restore_s warmup="$CPU_WARMUP" ptmp
    vol="${AXL_POOL_GUEST_DIR%%:*}:"
    _rq_pool_begin
    [[ -z "$_rq_pool_fail" ]] || return 0
    ptmp="$_rq_ptmp" restore_s="$_rq_restore_s" fwlog="$_rq_fwlog" fwoff="$_rq_fwoff"
    _rq_pool_script "$vol"
    off=$(stat -c %s "$AXL_POOL_SERIAL" 2>/dev/null || echo 0)
    # The CPU check samples the leased guest's QEMU, for this run only (the
    # guest outlives it: the sentinel ends the sampling). No boot to skip.
    sleep 3600 &
    _rq_sentinel=$!
    # No boot to skip -- for this run only: a pool failure below boots, and
    # that boot's warm-up must be the real one.
    CPU_WARMUP=0
    if [[ "${AXL_POOL_QEMU_PID:-}" =~ ^[1-9][0-9]*$ ]]; then
        cpu_monitor_start "$AXL_POOL_QEMU_PID" "$ptmp" "$_rq_sentinel"
    fi
    CPU_WARMUP="$warmup"
    RUN_START_MS=$(now_ms)
    # Started as the client process itself (axl_pool_cli_exec, backgrounded,
    # execs it) -- not through _rq_axlpool, whose subshell would be a shell
    # between $! and the client, so the guard's TERM would leave the client
    # running.
    local -a ex=(exec --timeout "$TIMEOUT" --console -- "$vol$_rq_gcall\\run-qemu.nsh")
    _rq_guard_begin
    axl_pool_cli_exec "${ex[@]}" > "$ptmp/exec.out" 2>&1 &
    epid=$!
    _rq_guard_guest "$epid"
    rc=0
    if [[ -n "$SCREENSHOT" ]]; then
        # The capture ends the run, as a booted --screenshot's kills QEMU: the
        # agent's line is cut off here, and the next run (or the release)
        # restores the guest.
        _rq_pool_shot "$off" "$ptmp"
        kill "$epid" 2>/dev/null || true
        wait "$epid" 2>/dev/null || true
        rc=124
    else
        wait "$epid" || rc=$?
    fi
    _rq_unguard_guest
    kill "$_rq_sentinel" 2>/dev/null || true
    wait "$_rq_sentinel" 2>/dev/null || true
    _rq_sentinel=""
    # The console's last bytes reach the file: until it stops growing.
    prev=-1 stable=0
    for (( k = 0; k < 40 && stable < 2; k++ )); do
        size=$(stat -c %s "$AXL_POOL_SERIAL" 2>/dev/null || echo 0)
        if (( size == prev )); then stable=$(( stable + 1 )); else stable=0; fi
        prev=$size
        sleep 0.05
    done
    tail -c "+$(( off + 1 ))" "$AXL_POOL_SERIAL" > "$ptmp/serial.log" 2>/dev/null || true
    _rq_clean_log "$ptmp/serial.log" "$ptmp/clean.log"
    tail -c "+$(( fwoff + 1 ))" "$fwlog" > "$ptmp/firmware-debug.log" 2>/dev/null || true

    case "$rc" in
        0|1|124) ;;   # it ran (its status is not this script's), or --timeout cut it off
        *)
            out=$(head -1 "$ptmp/exec.out")
            _rq_pool_fail="the agent could not run the script (exit $rc: ${out:-no message})"
            ;;
    esac
    # The escape-stripped log, up to the sentinel: a terminal escape before
    # the line cannot hide it, and the app printing the same words after the
    # sentinel is the app's output, not the probe's.
    if [[ -z "$_rq_pool_fail" ]] \
            && sed "/$APP_OUTPUT_SENTINEL/q" "$ptmp/clean.log" | grep -cxF "$_RQ_NO_APP" > /dev/null; then
        _rq_pool_fail="the guest did not find $EFI_NAME in its run directory"
    fi
    if [[ -z "$_rq_pool_fail" ]] && ! grep -qF "$APP_OUTPUT_SENTINEL" "$ptmp/clean.log"; then
        _rq_pool_fail="no sentinel on the guest's console"
    fi
    if [[ -n "$_rq_pool_fail" ]]; then
        cpu_monitor_finish > /dev/null 2>&1 || true
        _rq_tm_start=""
        _rq_pool_end
        return 0
    fi
    _rq_tm_extra="restore=$restore_s"
    # --mount: the guest's changes to the lease's mount made in DIR, as a
    # booted run's virtiofs over DIR leaves them -- written, changed and
    # removed -- beside what the host wrote there meanwhile (_rq_mount_back).
    # Not done, the run FAILS: a boot would run it again, and the lease's
    # release empties the mount.
    if [[ -n "$MOUNT_DIR" ]] && ! _rq_mount_back "$AXL_POOL_MOUNT_HOST_DIR" "$MOUNT_DIR" "$ptmp/mount.filled"; then
        echo "ERROR: run-qemu.sh: could not copy the lease's mount ($AXL_POOL_MOUNT_HOST_DIR) back into $MOUNT_DIR" >&2
        _rq_tm_end 1
        cpu_monitor_finish > /dev/null 2>&1 || true
        _rq_pool_end
        exit 1
    fi
    _rq_tm_end "$rc"
    # What ran is this test's input, as a booted run's is -- plus what ran it,
    # the agent image. The pool's code is in every key already, as harness
    # (test/integration/lib/test-cache.sh).
    local -a _rq_staged; mapfile -t _rq_staged < <(_rq_staged_inputs)
    _rq_record_inputs "$EFI_FILE" ${_rq_staged[@]+"${_rq_staged[@]}"} "${AXL_POOL_AGENT_IMAGE:-}"

    # A booted --screenshot run writes the console raw (-serial file:); so
    # does this one, for a caller that greps it the same way.
    if [[ -n "$SERIAL_LOG" && -n "$SCREENSHOT" ]]; then
        cp "$ptmp/serial.log" "$SERIAL_LOG"
    elif [[ -n "$SERIAL_LOG" ]]; then
        cp "$ptmp/clean.log" "$SERIAL_LOG"
    fi
    if [[ -n "$SERIAL_LOG_RAW" ]]; then cp "$ptmp/serial.log" "$SERIAL_LOG_RAW"; fi
    # This run's part of the firmware's DEBUG output, where a booted run
    # keeps it (beside --serial-log).
    # Best effort, as the booted path's fallback: beside a --serial-log with
    # nowhere writable next to it (/dev/null) there is no place to keep it.
    # --debugcon FILE: this run's part of the leased guest's DEBUG output (the
    # boot's load lines are not in it -- --gdb, which wants them, boots).
    if [[ -n "$SERIAL_LOG" || -n "$DEBUGCON_LOG" ]]; then
        cp "$ptmp/firmware-debug.log" "$(_rq_fw_debug_path "$ptmp")" 2>/dev/null || true
    fi
    if [[ -n "$SCREENSHOT" ]]; then
        # A booted --screenshot run prints the capture's outcome, not the
        # console.
        if [[ -s "$ptmp/screenshot.ppm" ]]; then
            if ! _rq_shot_save "$ptmp/screenshot.ppm" "$SCREENSHOT"; then
                cpu_monitor_finish > /dev/null 2>&1 || true
                _rq_pool_end
                exit 1
            fi
        else
            echo "WARNING: screenshot capture failed" >&2
        fi
    else
        _rq_print_output "$ptmp/clean.log"
        _rq_print_fw_debug "$ptmp/firmware-debug.log" "$ptmp/clean.log"
    fi

    local cpu_spike_rc=0
    CPU_WARMUP=0          # what this run's sampler used (the report says it)
    cpu_monitor_finish || cpu_spike_rc=$?
    if [[ "$cpu_spike_rc" == "0" ]]; then
        duration_summary $(( $(now_ms) - RUN_START_MS )) || cpu_spike_rc=$?
    fi
    _rq_pool_end
    exit "$cpu_spike_rc"
}
# The pooled attempt's temp dir gone, its cleanup trap with it (a booted run
# after a pool failure sets its own).
_rq_pool_end() {
    rm -rf "$_rq_ptmp"
    trap - EXIT
}
# _rq_pool_bg_fail REASON: a pooled --background attempt failed before its
# hand-off -- the run boots instead, and prints no TIMING line of its own.
_rq_pool_handed=""   # the console was handed over: the run's script may be running
_rq_pool_bg_fail() {
    _rq_pool_fail="$1"
    _rq_tm_start=""
    _rq_pool_end
    # Once the console was handed over the run's script may be running on
    # the guest (a sentinel that came late, an app found after all): the
    # guest is restored, so the app is not running there AS WELL as in the
    # boot that follows. Its result is not this run's: the boot is. The same
    # restore drops the run's forwards (_rq_pool_undo_fwds), whose host ports
    # the boot forwards in their place.
    if [[ -n "$_rq_pool_handed" ]]; then
        _rq_pool_handed=""
        # (Failed, the forwards stay counted: the undo below tries again.)
        _rq_axlpool restore > /dev/null 2>&1 && _rq_pool_fwds=""
    fi
    _rq_pool_undo_fwds
    _rq_bg_live_drop "$$"
}
# _rq_sock_listening PATH: a socket bound at PATH is LISTENING -- read from
# the kernel's table (/proc/net/unix: Flags 00010000 is __SO_ACCEPTCON), not
# from the file: a socket file stays behind its listener (a killed run's),
# and `[[ -S ]]` on it says "ready" before anything listens. (Connecting to
# check would spend the listener's one client.)
#
# _rq_sock_listeners PATH: how many listening sockets the table lists at
# PATH -- the path being the whole rest of the line after the seven fixed
# fields (a path may hold spaces). Counted, not just found: an orphaned
# listener of an earlier, killed run keeps its path in the table even once
# its file is removed, so "one is listed" can be someone else's. Readiness
# is "one MORE than before this run's socat started" (the count taken just
# before it). Residual: an orphan that DIES in that window, as ours binds,
# would cancel out and make us wait to the socket's bound -- a boot, said,
# never a hand-over of a dead socket.
_rq_sock_listeners() {
    awk -v p="$1" '{ rest = $0; sub(/^ *([^ ]+ +){7}/, "", rest) }
                   $4 == "00010000" && rest == p { n++ }
                   END { print n + 0 }' /proc/net/unix 2>/dev/null || echo 0
}
# _rq_sock_listening PATH BEFORE: more listeners at PATH than BEFORE.
_rq_sock_listening() {
    (( $(_rq_sock_listeners "$1") > ${2:-0} ))
}
# _rq_bg_abandon REASON: a pooled --background attempt given up after its
# owner started (_rq_run_pooled_bg's locals: ptmp, owner): the owner ends
# what it started, removes the temp dir and the marker, and prints no TIMING
# line -- and is WAITED for, so nothing of it writes beside the boot that
# follows (a --serial-log they share). An owner still alive after 10 s is a
# failure of its own, said, and signalled (its trap ends the stand-in).
_rq_bg_abandon() {
    local why="$1" k
    # Non-fatal: never a silent end of this script on a failed write (the
    # owner leaves the dir alone until these are written, or this is gone).
    { : > "$ptmp/.abandon"; } 2>/dev/null || true
    { : > "$ptmp/.handover"; } 2>/dev/null || true
    for (( k = 0; k < 100; k++ )); do
        axl_pid_gone "$owner" && break
        sleep 0.1
    done
    if ! axl_pid_gone "$owner"; then
        kill -TERM "$owner" 2>/dev/null || true
        why+="; its owner did not end within 10 s (signalled)"
    fi
    _rq_ptmp=""
    _rq_pool_bg_fail "$why"
    _rq_tm_extra=""
}

# _rq_type_loop CHUNK STANDIN: the socket client's bytes (stdin) typed into
# the leased guest's serial input (`axlvmpool type`), one read at a time, in
# order -- each call answered before the next is sent. Only while the run is
# live: a read that lands after the stand-in has ended is dropped, never
# typed into whatever the guest runs next. A refused type (the lease taken
# back, the guest gone) is the run's end: said, and the stand-in ended, as a
# booted guest's QEMU going ends its socket.
_rq_type_loop() {
    local chunk="$1" standin="$2" out rc tp
    while :; do
        dd bs=65536 count=1 status=none > "$chunk" 2>/dev/null || break
        [[ -s "$chunk" ]] || break
        axl_pid_gone "$standin" && break
        # The call runs as the client process itself (axl_pool_cli_exec, not
        # _rq_axlpool's subshell) and is ended when the stand-in is: a hung service would
        # otherwise hold it to its own --timeout (30 s), and the owner -- and
        # the lease's marker -- with it.
        axl_pool_cli_exec type --file "$chunk" > "$chunk.out" 2>&1 < /dev/null &
        tp=$!
        while ! axl_pid_gone "$tp"; do
            if axl_pid_gone "$standin"; then kill "$tp" 2>/dev/null; break; fi
            sleep 0.05
        done
        rc=0
        wait "$tp" 2>/dev/null || rc=$?
        axl_pid_gone "$standin" && break     # the run is over: nothing to say
        out=$(cat "$chunk.out" 2>/dev/null) || true
        if (( rc != 0 )); then
            axl_timing_emit "run-qemu: pooled --background run: could not type into the guest (exit $rc: ${out%%$'\n'*}); the run is over"
            kill "$standin" 2>/dev/null || true
            break
        fi
    done
}

# _rq_bg_bridge SOCK OFF STANDIN DIR: a pooled --background run's
# --serial-socket, as QEMU's server socket is (server=on):
#   - ONE listener for the run's life (socat fork,max-children=1): one client
#     at a time, a connect while one is served waits in the backlog -- QEMU
#     queues it too -- and none is ever refused between two clients;
#   - per accepted connection a tail of the console from THAT moment
#     (br-conn.sh takes the log's size at accept): the first connection's
#     from OFF, the hand-over (a booted guest waits for its first client,
#     wait=on), each later one's from its accept -- QEMU drops what no
#     client reads, so nothing from before a connect reaches it;
#   - a client's EOF, a half-close too, ends its connection (socat -t 0.1),
#     as QEMU disconnects on one (measured, QEMU 10.0: a half-closed client
#     is closed at once and the next one served);
#   - what clients write goes, through a FIFO this function holds open
#     read-write (no EOF between clients), to ONE typing loop for the run
#     (_rq_type_loop): typed in order, and never in a re-listen's way.
# It ends when the stand-in does, after a short drain so the console's last
# bytes reach the client. The listener runs in a session of its own and is
# ended as a group (its forked connections and their tails with it); it dies
# with this function (setpriv) and, on a host with no setpriv, at --timeout.
# DIR holds the FIFO and the per-connection program.
_rq_bg_bridge() {
    local sock="$1" off="$2" standin="$3" dir="$4" lp sp hold
    local -a pd=(${AXL_PDEATH[@]+"${AXL_PDEATH[@]}"})
    mkfifo "$dir/br.in" || return 0
    exec {hold}<> "$dir/br.in"
    _rq_type_loop "$dir/chunk" "$standin" < "$dir/br.in" {hold}<&- &   # not holding its own FIFO open: it reads EOF when the bridge lets go
    lp=$!
    # The program socat runs for each accepted connection: a file, since
    # socat EXECs a program (paths: mktemp's, no space or comma).
    cat > "$dir/br-conn.sh" <<'EOF'
#!/bin/bash
# One accepted connection of a pooled run-qemu.sh --background socket: the
# console from now on (the first connection: from the hand-over) to the
# client, and the client's bytes to the run's typing FIFO. socat ends both
# when the connection ends.
if mkdir "$AXL_RQ_BR_DIR/first" 2>/dev/null; then
    pos=$AXL_RQ_BR_OFF
else
    pos=$(stat -c %s "$AXL_RQ_BR_SERIAL" 2>/dev/null || echo 0)
fi
# (Its stdin named: a background command's is /dev/null otherwise.)
cat >> "$AXL_RQ_BR_DIR/br.in" <&0 &
exec timeout "$AXL_RQ_BR_T" tail -s 0.1 -c "+$(( pos + 1 ))" -F "$AXL_RQ_BR_SERIAL" 2>/dev/null
EOF
    chmod +x "$dir/br-conn.sh"
    AXL_RQ_BR_DIR="$dir" AXL_RQ_BR_OFF="$off" AXL_RQ_BR_SERIAL="$AXL_POOL_SERIAL" AXL_RQ_BR_T="$TIMEOUT" \
        "${pd[@]}" setsid timeout "$TIMEOUT" "${pd[@]}" socat -t 0.1 -b 65536 \
        "UNIX-LISTEN:$sock,unlink-early,fork,max-children=1" "EXEC:$dir/br-conn.sh" 2>/dev/null {hold}<&- &
    sp=$!
    while ! axl_pid_gone "$sp" && ! axl_pid_gone "$standin"; do sleep 0.1; done
    sleep 0.2                       # the console's last bytes reach the client
    kill -TERM -- "-$sp" 2>/dev/null || kill -TERM "$sp" 2>/dev/null
    wait "$sp" 2>/dev/null
    exec {hold}<&-                  # the typing loop reads EOF (the run is over: nothing more is typed)
    wait "$lp" 2>/dev/null
    rm -f "$sock"
}

# _rq_test_handover_hold DIR: a test's hook (AXL_RQ_TEST_HANDOVER_DELAY
# seconds) -- hold the run just before its handover, the window in which a
# signal (to this script, or to the run's owner) must end the run. A read
# that times out on a FIFO nobody writes, not `sleep`: no child of this
# script to outlive it.
_rq_test_handover_hold() {
    local k
    [[ -n "${AXL_RQ_TEST_HANDOVER_DELAY:-}" ]] || return 0
    mkfifo "$1/.hook"
    exec {k}<> "$1/.hook"
    read -r -t "$AXL_RQ_TEST_HANDOVER_DELAY" -u "$k" _ || true
    exec {k}>&-
}

# _rq_run_pooled_bg: a --background run on the leased guest (the header's
# "Pooled mode"). A booted --background guest runs its startup script on the
# console's Shell and leaves that Shell's prompt, its serial on a file or a
# socket the caller reads and types into; so here the console is handed to a
# Shell (`axlvmpool console`), the share found in that Shell's own mapping
# table, the run's script typed there by full path, and its sentinel waited
# for (within --boot-timeout: a boot's bound to the same point). Then a
# detached owner holds the run: its stand-in -- `axlvmpool console --watch`,
# printed as QEMU_PID= -- ends when the hand-over does (a typed `exit`, a
# reset, QEMU gone) or at --timeout, and killing it ends the run, as killing
# a booted guest's QEMU does; the console goes to SERIAL_LOG as it comes, or
# to the --serial-socket (_rq_bg_bridge). The lease's live-run marker is
# taken first and held for the run's life (_rq_bg_live_take).
# On success it prints the booted lines and EXITS; on a pool failure it
# returns 0 with the reason in _rq_pool_fail, having printed nothing.
_rq_run_pooled_bg() {
    local vol rc=0 out off share fs k sdest fwdest standin="" owner m
    vol="${AXL_POOL_GUEST_DIR%%:*}:"
    # The caller's --serial-log, written by the owner: refused before the
    # run, as a booted --background run refuses it.
    sdest="${SERIAL_LOG:-}"
    if [[ -n "$sdest" ]] && ! { : > "$sdest"; } 2>/dev/null; then
        echo "ERROR: cannot write --serial-log '$sdest' (missing dir?)" >&2
        exit 1
    fi
    rc=0
    _rq_bg_live_take || rc=$?
    if (( rc == 1 )); then
        _rq_pool_fail="an earlier --background run holds the leased guest (pid $(axl_pool_bg_live_pid || echo 'gone since'))"
        return 0
    elif (( rc != 0 )); then
        _rq_pool_fail="could not take the lease's live-run marker ($AXL_POOL_HOST_DIR/$AXL_POOL_BG_MARKER: the share not writable, or its lock not had in 10 s)"
        return 0
    fi
    _rq_pool_begin
    if [[ -n "$_rq_pool_fail" ]]; then _rq_bg_live_drop "$$"; return 0; fi
    local ptmp="$_rq_ptmp"
    sdest="${sdest:-$ptmp/serial.log}"
    : > "$sdest"
    # The share's device path, from the agent's table: the console's Shell
    # numbers the volumes afresh (axl_pool_share_devpath).
    out=$(_rq_axlpool exec --timeout 30 -- map -sfo 2>&1) || rc=$?
    if (( rc != 0 )); then
        _rq_pool_bg_fail "the agent could not list its volumes (map -sfo, exit $rc)"; return 0
    fi
    share=$(printf '%s\n' "$out" | axl_pool_share_devpath "$vol")
    if [[ -z "$share" ]]; then
        _rq_pool_bg_fail "the agent's map -sfo names no $vol"; return 0
    fi
    # --mount: the lease's mount, by its device path in the same table -- the
    # console's Shell must map it fs1:, where the caller's script names it.
    local mdp="" mfs=""
    if [[ -n "$MOUNT_DIR" ]]; then
        mdp=$(printf '%s\n' "$out" | axl_pool_share_devpath "$AXL_POOL_MOUNT_VOLUME")
        if [[ -z "$mdp" ]]; then
            _rq_pool_bg_fail "the agent's map -sfo names no $AXL_POOL_MOUNT_VOLUME (the lease's mount)"; return 0
        fi
    fi
    # Everything from here on is the run's console: the hand-over, the
    # Shell's start, the typed script.
    off=$(stat -c %s "$AXL_POOL_SERIAL" 2>/dev/null || echo 0)
    out=$(_rq_axlpool console --timeout 60 2>&1) || rc=$?
    if (( rc != 0 )); then
        _rq_pool_bg_fail "the pool could not hand the console to a Shell (exit $rc: ${out%%$'\n'*})"; return 0
    fi
    _rq_pool_handed=1
    tail -c "+$(( off + 1 ))" "$AXL_POOL_SERIAL" > "$ptmp/console-start.log" 2>/dev/null || true
    fs=$(axl_strip_escapes "$ptmp/console-start.log" | tr -d '\r' | axl_pool_console_volume "$share") || true
    if [[ -z "$fs" ]]; then
        _rq_pool_bg_fail "the console's Shell mapped no volume at the share's device path ($share)"; return 0
    fi
    if [[ -n "$mdp" ]]; then
        mfs=$(axl_strip_escapes "$ptmp/console-start.log" | tr -d '\r' | axl_pool_console_volume "$mdp") || true
        if [[ "$mfs" != [fF][sS]1: ]]; then
            _rq_pool_bg_fail "the console's Shell maps the lease's mount ($mdp) as ${mfs:-no volume}, a boot's is fs1:"; return 0
        fi
    fi
    _rq_pool_script "$fs"
    printf '%s\r' "$fs$_rq_gcall\\run-qemu.nsh" > "$ptmp/typed"
    out=$(_rq_axlpool type --file "$ptmp/typed" 2>&1) || rc=$?
    if (( rc != 0 )); then
        _rq_pool_bg_fail "could not type the run's script at the console's Shell (exit $rc: ${out%%$'\n'*})"; return 0
    fi
    for (( k = 0; k < BOOT_TIMEOUT * 10; k++ )); do
        # Its own failure, said -- never a pipeline that fails under set -e
        # and ends this script without a word.
        if [[ ! -f "$AXL_POOL_SERIAL" ]]; then
            _rq_pool_bg_fail "the leased guest's console log is gone ($AXL_POOL_SERIAL)"; return 0
        fi
        { tail -c "+$(( off + 1 ))" "$AXL_POOL_SERIAL" 2>/dev/null | axl_strip_escapes /dev/stdin \
              | tr -d '\r' > "$ptmp/start.log"; } || true
        grep -qF "$APP_OUTPUT_SENTINEL" "$ptmp/start.log" && break
        sleep 0.1
    done
    # The probe's line counts only BEFORE the sentinel (after it, it is the
    # app's own output). Not `sed | grep -q`: under pipefail a match that
    # ends grep early fails the pipeline (sed's SIGPIPE).
    if grep -qxF "$_RQ_NO_APP" < <(sed "/$APP_OUTPUT_SENTINEL/q" "$ptmp/start.log"); then
        _rq_pool_bg_fail "the guest did not find $EFI_NAME in its run directory"; return 0
    fi
    if ! grep -qF "$APP_OUTPUT_SENTINEL" "$ptmp/start.log"; then
        _rq_pool_bg_fail "no sentinel on the console within $BOOT_TIMEOUT s of typing the run's script"; return 0
    fi

    # The owner, detached: it outlives this script, as a booted guest's
    # watchdog does, and what it starts dies with it (the stand-in's own
    # PR_SET_PDEATHSIG; setpriv for socat and the tails, each also under
    # `timeout --timeout` for a host with no setpriv). Until THE HANDOVER (the
    # .handover file) it ends the run if this script is gone -- a caller that
    # never read QEMU_PID= cannot end it -- and an attempt abandoned before it
    # (.abandon: the run boots instead) is ended at once. It removes the
    # live-run marker LAST, once nothing of the run is left.
    fwdest=$(_rq_fw_debug_path "$ptmp")
    axl_pdeath_init
    _rq_tm_extra="restore=$_rq_restore_s"   # the owner's TIMING line
    # A socket file left by an earlier run (a killed one; or any file at the
    # path) would read as this run's listener at once, before socat binds,
    # and its client be refused: gone first, as the booted path removes it.
    # (A removal that fails -- a read-only directory -- is not fatal here: the
    # listener check below is what decides.)
    [[ -z "$SERIAL_SOCKET" ]] || rm -f "$SERIAL_SOCKET" 2>/dev/null || true
    local listen0=0
    [[ -z "$SERIAL_SOCKET" ]] || listen0=$(_rq_sock_listeners "$SERIAL_SOCKET")
    local -a watch=(console --watch --since "$off" --timeout "$TIMEOUT")
    if ! _rq_launcher_mark; then
        _rq_pool_bg_fail "could not record this script's start time for the run's owner"; return 0
    fi
    (
        set +e
        _rq_w="" _rq_io="" _rq_fwt=""
        _rq_pd=(${AXL_PDEATH[@]+"${AXL_PDEATH[@]}"})
        trap '[[ -n "$_rq_w" ]] && kill "$_rq_w" 2>/dev/null' INT TERM HUP
        axl_pool_cli_exec "${watch[@]}" > /dev/null 2>&1 &
        _rq_w=$!
        "${_rq_pd[@]}" timeout "$TIMEOUT" "${_rq_pd[@]}" tail -s 0.1 -c "+$(( _rq_fwoff + 1 ))" -F "$_rq_fwlog" \
            > "$fwdest" 2>/dev/null &
        _rq_fwt=$!
        if [[ -n "$SERIAL_SOCKET" ]]; then
            _rq_bg_bridge "$SERIAL_SOCKET" "$off" "$_rq_w" "$ptmp" &
        else
            "${_rq_pd[@]}" timeout "$TIMEOUT" "${_rq_pd[@]}" tail -s 0.1 -c "+$(( off + 1 ))" -F "$AXL_POOL_SERIAL" \
                > "$sdest" 2>/dev/null &
        fi
        _rq_io=$!
        echo "$_rq_w" > "$ptmp/.standin"
        until [[ -e "$ptmp/.handover" ]] || axl_pid_gone "$_rq_w"; do
            # Re-checked after the launcher is seen gone: it writes the
            # marker before it can exit.
            if _rq_launcher_gone && [[ ! -e "$ptmp/.handover" ]]; then
                kill "$_rq_w" 2>/dev/null
            fi
            sleep 0.1
        done
        # Out of the loop with no handover yet: the stand-in died first. The
        # launcher still decides -- it writes .handover at the handover or in
        # its abandon, both INTO this temp dir -- so wait for that (or for the
        # launcher to be gone) before choosing the TIMING line and removing
        # the dir: removed earlier, the launcher's write failed and ended it
        # with rc 1 and no word.
        until [[ -e "$ptmp/.handover" ]] || _rq_launcher_gone; do sleep 0.1; done
        # An abandoned attempt's stand-in: TERMed until it is gone, not
        # once -- under load one TERM was seen not to end it (2 runs in ~100
        # at load ~24; why is not pinned down: a TERM in the child's
        # fork-to-exec span, which still carries this subshell's trap, is the
        # suspect, but isolated reproductions of that never lost one), and
        # the wait below then held this owner to the launcher's 10 s bound,
        # whose signal the run's reason then reported. KILL after 5 s.
        if [[ -e "$ptmp/.abandon" ]]; then
            for (( _rq_k = 0; _rq_k < 50; _rq_k++ )); do
                kill "$_rq_w" 2>/dev/null || break
                axl_pid_gone "$_rq_w" && break
                sleep 0.1
            done
            axl_pid_gone "$_rq_w" || kill -KILL "$_rq_w" 2>/dev/null
        fi
        _rq_rc=0
        wait "$_rq_w" 2>/dev/null || _rq_rc=$?
        # A trapped signal returns the wait early: the stand-in's own end.
        while kill -0 "$_rq_w" 2>/dev/null; do wait "$_rq_w" 2>/dev/null || _rq_rc=$?; done
        # The TIMING line first: a caller that kills the stand-in and exits
        # at once is followed by its runner collecting the log (a line
        # written after the 0.2 s below was lost that way).
        [[ -e "$ptmp/.abandon" ]] || _rq_tm_end "$_rq_rc"
        sleep 0.2                    # the console's last bytes reach their reader
        [[ -n "$SERIAL_SOCKET" ]] || kill "$_rq_io" 2>/dev/null   # the bridge ends by itself
        kill "$_rq_fwt" 2>/dev/null
        wait "$_rq_io" "$_rq_fwt" 2>/dev/null
        rm -rf "$ptmp"
        # LAST: the lease is free for another pooled run only once nothing of
        # this one is left. (That a `type` already in flight cannot land after
        # the next run's restore is the SERVICE's guarantee -- pool.type_input
        # under the guest's input lock, and the restore's drain of the FIFO --
        # not this ordering's.)
        _rq_bg_live_drop "$BASHPID"
    ) > /dev/null 2>&1 &
    owner=$!
    # The marker names the owner from here: it outlives every process of
    # the run, the typing included.
    # A pass that fails would leave it naming this script, stale once it
    # exits -- and the next pooled call would restore under the live run.
    if ! _rq_bg_live_pass "$$" "$owner"; then
        _rq_bg_abandon "could not hand the lease's live-run marker to the run's owner"; return 0
    fi
    for (( k = 0; k < 100; k++ )); do
        standin=$(cat "$ptmp/.standin" 2>/dev/null) || true
        [[ -n "$standin" ]] && break
        sleep 0.05
    done
    if [[ -n "$SERIAL_SOCKET" ]]; then
        for (( k = 0; k < 100; k++ )); do
            _rq_sock_listening "$SERIAL_SOCKET" "$listen0" && break
            sleep 0.05
        done
    fi
    if [[ -z "$standin" ]]; then
        _rq_bg_abandon "the run's stand-in never appeared"; return 0
    fi
    if [[ -n "$SERIAL_SOCKET" ]] && ! _rq_sock_listening "$SERIAL_SOCKET" "$listen0"; then
        _rq_bg_abandon "the run's serial socket never appeared"; return 0
    fi
    # What ran is this test's input, as a booted run's is (the foreground's
    # list).
    local -a _rq_staged; mapfile -t _rq_staged < <(_rq_staged_inputs)
    _rq_record_inputs "$EFI_FILE" ${_rq_staged[@]+"${_rq_staged[@]}"} "${AXL_POOL_AGENT_IMAGE:-}"
    _rq_test_handover_hold "$ptmp"
    # A stand-in that already ended (it died starting, the console's Shell
    # already gone) is no run to hand over: its QEMU_PID= would read "the
    # guest exited" before anything happened.
    if axl_pid_gone "$standin"; then
        _rq_bg_abandon "the run's stand-in ended before its handover"; return 0
    fi
    # THE HANDOVER: the run is the caller's, and its temp dir the owner's.
    { : > "$ptmp/.handover"; } 2>/dev/null || true
    _rq_tm_start=""
    trap - EXIT
    echo "QEMU_PID=$standin"
    [[ "${AXL_POOL_QEMU_PID:-}" =~ ^[1-9][0-9]*$ ]] && echo "GUEST_QEMU_PID=$AXL_POOL_QEMU_PID"
    echo "SERIAL_LOG=$sdest"
    for m in ${HOSTFWD_CHOSEN[@]+"${HOSTFWD_CHOSEN[@]}"}; do
        echo "$m"
    done
    [[ -n "$SERIAL_SOCKET" ]] && echo "SERIAL_SOCKET=$SERIAL_SOCKET"
    # The directory the guest's fs1: is: the lease's mount, filled from DIR
    # and never copied back (the caller reads it live).
    [[ -n "$MOUNT_DIR" ]] && echo "MOUNT_DIR=$AXL_POOL_MOUNT_HOST_DIR"
    [[ "$ARCH" == AARCH64 ]] && echo "FIRMWARE_DEBUG_LOG=$fwdest"
    echo "TMPDIR=$ptmp"
    exit 0
}

if axl_in_lease && [[ "${AXL_SHELL_LAUNCHER_RETRIED:-0}" != 1 ]]; then
    _rq_pool_decide
    if [[ -z "$_rq_pool_why" ]]; then
        # Each exits when it ran; back here on a pool failure.
        if [[ "$BACKGROUND" == true ]]; then
            _rq_run_pooled_bg
        else
            _rq_run_pooled
        fi
        _rq_pool_why="$_rq_pool_fail"
        # The forwards a failed foreground attempt added hold their host
        # ports: gone before the boot forwards the same ones.
        _rq_pool_undo_fwds
    fi
    axl_timing_emit "run-qemu: booted inside a ${AXL_POOL_CLASS:-?} lease: $_rq_pool_why"
fi

# Resolve QEMU and firmware. find_qemu's `export QEMU_DIR` happens
# in the $() subshell, so it doesn't reach our parent shell — re-derive
# it here so find_firmware below can locate QEMU-bundled firmware
# ($QEMU_DIR/../share/qemu/edk2-*-code.fd) when applicable. This
# matters on hosts with both a system QEMU/OVMF (no VirtioFsDxe) and
# a custom QEMU build that bundles richer firmware: without the
# export propagating, find_firmware silently falls through to the
# system OVMF and `--mount` (and similar features) breaks.
QEMU_BIN=$(find_qemu "$ARCH") || { echo "QEMU not found for $ARCH" >&2; exit 1; }
QEMU_DIR="$(dirname "$QEMU_BIN")"
export QEMU_DIR
case "$FIRMWARE_KIND" in
    ""|default) ;;
    debug)
        if [[ "$ARCH" != X64 ]]; then
            echo "ERROR: --firmware debug is X64's (find_debug_ovmf's OvmfX64 build)" >&2; exit 1
        fi
        if ! find_debug_ovmf; then
            echo "ERROR: --firmware debug: no DEBUG OVMF (searched: $DEBUG_OVMF_SEARCHED)" >&2; exit 1
        fi
        export OVMF_CODE="$DEBUG_OVMF_CODE" OVMF_VARS="$DEBUG_OVMF_VARS"
        ;;
    *) echo "ERROR: --firmware '$FIRMWARE_KIND': default or debug" >&2; exit 1 ;;
esac
find_firmware "$ARCH" || { echo "Firmware not found for $ARCH" >&2; exit 1; }
RQ_FIT_COLS="" RQ_FIT_ROWS=""
[[ "$INTERACTIVE" == "true" ]] && _rq_console_fit
SHELL_EFI=$(find_shell_efi "$ARCH") || true
BOOT_NAME=$(boot_efi_name "$ARCH")

# --shell FILE: boot a specific UEFI shell binary instead of the auto-found
# EDK2 one (e.g. the old EFI 1.x "newshell" Shell106.efi, which has no
# EDK2 EFI_SHELL_PROTOCOL). Tools are staged on the boot FAT via --extra and
# run from the custom nsh, so this reproduces the old-shell environment.
if [[ -n "${SHELL_OVERRIDE:-}" ]]; then
    [[ -f "$SHELL_OVERRIDE" ]] || { echo "ERROR: --shell file not found: $SHELL_OVERRIDE" >&2; exit 1; }
    SHELL_EFI="$SHELL_OVERRIDE"
    echo "[run-qemu] using shell override: $SHELL_EFI" >&2
fi

# --mount: VirtioFsDxe needs to be in the guest. Modern OVMF/AAVMF
# builds include it (the QEMU-bundled edk2-*-code.fd, recent EDK2
# builds); RHEL-family OVMF/AAVMF do not. axl_firmware_lacks reads the
# image's own firmware volumes (scripts/axl-firmware-select.py, LZMA
# included), so a firmware that carries it is known to and gets nothing
# more.
#
# Otherwise -- it lacks the driver, or its volumes could not be read --
# stage a standalone VirtioFsDxe.efi if one is found beside the build, and
# emit `load VirtioFsDxe.efi` in startup.nsh when we did. If neither path
# produces a driver, the only symptom is fsN: not appearing in `map -r`
# from the shell -- print a hint at startup so the user knows to check.
VFS_DRIVER_STAGE=""
# A firmware KNOWN to carry VirtioFsDxe itself (find_firmware's driver check
# read it from the image) needs no standalone one, and no hint. Known only
# when the check answered a driver list without it, or NONE -- a CANNOT
# answer (part of the image not read) says nothing about the driver.
_vfs_lacks=""
if [[ -n "$MOUNT_DIR" ]] && _vfs_lacks=$(axl_firmware_lacks "$FW_CODE") \
        && [[ "$_vfs_lacks" != CANNOT* && ",$_vfs_lacks," != *,VirtioFsDxe,* ]]; then
    :
elif [[ -n "$MOUNT_DIR" ]]; then
    fw_dir="$(dirname "$FW_CODE")"
    case "$ARCH" in
        X64)     vfs_arch="X64" ;;
        AARCH64) vfs_arch="AARCH64" ;;
    esac
    for cand in \
        "$fw_dir/../$vfs_arch/VirtioFsDxe.efi" \
        "$fw_dir/$vfs_arch/VirtioFsDxe.efi" \
        "$fw_dir/VirtioFsDxe.efi"
    do
        if [[ -f "$cand" ]]; then
            VFS_DRIVER_STAGE="$cand"
            break
        fi
    done
    if [[ -z "$VFS_DRIVER_STAGE" ]]; then
        cat >&2 <<EOF
[run-qemu] --mount: no standalone VirtioFsDxe.efi found alongside
[run-qemu]   $FW_CODE
[run-qemu]   Trusting the firmware to provide it. If 'map -r' from
[run-qemu]   the UEFI shell shows no extra fsN: volume, your OVMF
[run-qemu]   lacks VirtioFsDxe — rebuild it (OvmfPkg/VirtioFsDxe)
[run-qemu]   or pass --extra path/to/VirtioFsDxe.efi explicitly.
EOF
    fi
fi

# Set up temp directory. Prefer a tmpfs (/dev/shm) so the per-run ~40 MB disk
# image + pflash vars are built in RAM rather than on the root filesystem —
# under a parallel integration pool, concurrent root-fs image builds were an
# I/O bottleneck that starved booting guests (empty serial output -> spurious
# test failures). Override the base with AXL_QEMU_TMPDIR; otherwise fall back
# to the default temp location when /dev/shm is missing/unwritable.
_axl_tmp_base="${AXL_QEMU_TMPDIR:-}"
if [[ -z "$_axl_tmp_base" && -d /dev/shm && -w /dev/shm ]]; then
    _axl_tmp_base=/dev/shm
fi
# --tpm: never a base under /dev/shm. swtpm makes its socket (and, without
# --tpm-state, its state) in the run's temp dir, and Ubuntu's AppArmor profile
# for /usr/bin/swtpm lets it create files under /tmp, /var/tmp and $HOME only:
# on /dev/shm it dies "Could not open UnixIO socket: Permission denied". Such a
# run takes the plain `mktemp -d` below (TMPDIR's); any other base is kept.
if [[ "$TPM_ENABLED" == true && -n "$_axl_tmp_base" ]]; then
    case "$(realpath -m -- "$_axl_tmp_base")/" in
        "$(realpath -m -- /dev/shm)"/*) _axl_tmp_base="" ;;
    esac
fi

# The per-run sockets this run will actually make, checked BEFORE mktemp so a
# refusal leaves nothing behind. The dir name is a fixed-length template and
# mktemp drops a trailing slash from the base, so the length is known now.
# With no usable base, mktemp -d uses $TMPDIR (still the caller's here), so
# that is the knob to name.
_rq_socks=()
if [[ -n "$SCREENSHOT" ]]; then
    _rq_socks+=(monitor.sock)
    if [[ -n "$SENDMOUSE_SEQ$HOLDKEY_SEQ" ]]; then _rq_socks+=(qmp.sock); fi
fi
if [[ -n "$MOUNT_DIR" ]]; then _rq_socks+=(virtiofs.sock); fi
if [[ "$TPM_ENABLED" == true ]]; then _rq_socks+=(swtpm.sock); fi
if [[ ${#_rq_socks[@]} -gt 0 ]]; then
    if [[ -n "$_axl_tmp_base" ]]; then
        _rq_knob=AXL_QEMU_TMPDIR
        _rq_dir=$(axl_mktemp_dir_template "$_axl_tmp_base" axl-qemu.XXXXXXXX)
    else
        _rq_knob=TMPDIR
        _rq_dir=$(axl_mktemp_dir_template "${TMPDIR:-/tmp}" tmp.XXXXXXXXXX)
    fi
    _rq_longest=""
    for _rq_s in "${_rq_socks[@]}"; do
        if [[ ${#_rq_s} -gt ${#_rq_longest} ]]; then _rq_longest="$_rq_s"; fi
    done
    axl_sock_path_check "$_rq_knob" "$_rq_dir/$_rq_longest" || exit 1
fi
if [[ -n "$_axl_tmp_base" ]]; then
    # Defense-in-depth sweep: remove obviously-dead axl-qemu.* state dirs from
    # prior runs (hard-killed, where the self-clean subshell never ran, or
    # pre-fix background leaks) before creating a new one. A dir is swept only if
    # it is BOTH older than 10 minutes AND has no live process referencing its
    # path (a running guest or virtiofsd carries it in argv). The age guard is
    # what makes this safe under the parallel integration pool: a dir in its
    # brief create-then-stage window is seconds old, so it can never be mistaken
    # for a leak and rm'd out from under a concurrent run.
    #
    # Depth 2, not 1. During a parallel run this makes no difference: the
    # runner exports its axl-itest.* base AS $AXL_QEMU_TMPDIR, so the per-guest
    # dirs sit at depth 1 from here. The blind spot is AFTERWARDS -- once that
    # run is gone, a later standalone invocation searches /dev/shm, where the
    # same dirs are at depth 2 under a leftover axl-itest.*/. At depth 1 a leak
    # from a hard-killed parallel run could never be swept, which is exactly
    # how five orphans sat for three days.
    #
    # BOTH prefixes, and the second one is why a base could never empty. This
    # matched only `axl-qemu.*`, but an `axl-itest.*` base left by a C-test run
    # also holds `axl-ctest.*` children -- nothing swept those, so the `rmdir`
    # below could never succeed on such a base. Reported by a consumer whose
    # every run-qemu.sh invocation exited 1 instantly against a five-hour-old
    # /dev/shm/axl-itest.*/ holding six axl-ctest.* dirs.
    while IFS= read -r local_d; do
        [[ -n "$local_d" ]] || continue
        pgrep -af -- "$local_d" >/dev/null 2>&1 || rm -rf "$local_d"
    done < <(find "$_axl_tmp_base" -maxdepth 2 -type d \
                  \( -name 'axl-qemu.*' -o -name 'axl-ctest.*' \) \
                  -mmin +10 2>/dev/null)
    # Then the parent bases the loop above may have just emptied. `rmdir`, not
    # `rm -rf`: it removes a base only if nothing is left in it, so a base
    # still holding a live guest's dir is left alone even if the age and pgrep
    # guards were somehow both wrong.
    #
    # Emptying a base refreshes its mtime, so it fails the -mmin +10 guard on
    # THIS pass and is collected by a later one. That two-pass behaviour is
    # deliberate, not an oversight: dropping the age guard here would let a
    # standalone run rmdir another run's freshly-created base during the window
    # between its mktemp and its first worker populating it. An empty directory
    # costs an inode; the race costs a whole run.
    #
    # Note the pgrep guard is conservative by construction: it matches any
    # process whose command line merely CONTAINS the path, so an unrelated
    # shell that echoes or greps the path defers the sweep. That errs toward
    # keeping a dead dir rather than removing a live one, which is the right
    # direction for a defence-in-depth sweep.
    #
    # `|| true` IS LOAD-BEARING, and its absence was a silent total failure.
    # `rmdir` returns 1 on a NON-EMPTY directory; `2>/dev/null` hides the
    # message but not the status, and the command after the final `||` is NOT
    # exempt from `set -e` -- so one un-emptied base made this script exit 1
    # with NO output at all, no error line and empty .log files, on every
    # invocation until someone cleared /dev/shm by hand. A consumer lost a day
    # to it and read it as a rendering regression.
    #
    # Best-effort cleanup must never be able to fail the run it is cleaning up
    # for. The sweep above now empties both child prefixes so this can usually
    # succeed; `|| true` is what guarantees that when it cannot, nothing breaks.
    while IFS= read -r local_b; do
        [[ -n "$local_b" ]] || continue
        pgrep -af -- "$local_b" >/dev/null 2>&1 || rmdir "$local_b" 2>/dev/null || true
    done < <(find "$_axl_tmp_base" -maxdepth 1 -type d -name 'axl-itest.*' -mmin +10 2>/dev/null)
    TMPDIR=$(mktemp -d -p "$_axl_tmp_base" axl-qemu.XXXXXXXX)
else
    TMPDIR=$(mktemp -d)
fi
# INT/TERM as well as EXIT: when a caller wraps this script in `timeout`, the
# temp dir must still go (8.6 GB of such leaks were once found from
# timeout-killed integration runs). And a signal must END the script: this was
# `trap ... EXIT INT TERM`, whose handler removed the dir and then RESUMED --
# into `sed` over the serial log it had just deleted. See axl_trap_cleanup in
# axl-common.sh; test-signal-cleanup-selftest.sh pins it. The handlers read the
# EXIT trap when a signal arrives, so the replacements below need only set EXIT.
#
# --background too, until the fork hands the dir to the detached owner (which
# drops this trap). It was armed for the foreground only, so every exit between
# here and that fork leaked the dir: the QEMU_DRYRUN exit -- the guest pool
# dry-runs every boot and class key with --background, seven dirs in one suite
# run -- and every validation failure below. test-run-qemu-flags.sh pins it.
axl_trap_cleanup 'rm -rf "$TMPDIR"'

STAGING="$TMPDIR/staging"
LOG="$TMPDIR/serial.log"

mkdir -p "$STAGING/EFI/BOOT"
if [[ "$BOOT_TARGET" == "true" && -n "$EFI_FILE" ]]; then
    # The app IS the boot loader: BdsDxe launches \EFI\BOOT\BOOTx64.EFI directly,
    # so there is no parent shell and no startup.nsh runs. A console-hosting app
    # that StartImages its own child Shell finds it via axl_shell_locate, so stage
    # the shell at the volume root (\Shell.efi, search candidate 3.5) instead of
    # the boot slot. (No staged file → the app falls back to the firmware FV shell.)
    cp "$EFI_FILE" "$STAGING/EFI/BOOT/$BOOT_NAME"
    if [[ -n "$SHELL_EFI" && -f "$SHELL_EFI" ]]; then
        cp "$SHELL_EFI" "$STAGING/Shell.efi"
    fi
else
    # Boot the Shell via the AXL launcher ("-delay 0", skips the 5 s startup
    # countdown); see stage_boot_shell in axl-common.sh. Falls back to booting
    # the Shell directly if the launcher can't be built. stage_boot_shell sets
    # SHELL_LAUNCHER_STAGED/_PATH (initialized with ORIG_ARGV above, since
    # --boot-target skips this branch entirely).
    # No Shell, no boot: the staged startup.nsh needs a Shell on THIS volume.
    # Firmware once supplied one (BdsDxe fell through to Boot0002 "EFI
    # Internal Shell" with no bootable disk); edk2-stable202602 waits at "No
    # bootable option or device was found" instead, so a missing Shell would
    # read as a boot that hung until the timeout.
    if [[ -z "$SHELL_EFI" || ! -f "$SHELL_EFI" ]]; then
        echo "ERROR: no UEFI Shell found for $ARCH and firmware $FW_CODE" \
             "(find_shell_efi above says where it looked); pass --shell FILE" >&2
        exit 1
    fi
    # "auto": this script owns the serial log, so it can tell whether the
    # boot reached the Shell and undo the launcher if it did not.
    stage_boot_shell "$STAGING" "$ARCH" "$BOOT_NAME" "$SHELL_EFI" auto || exit 1
    if [[ -n "$EFI_FILE" ]]; then
        cp "$EFI_FILE" "$STAGING/$EFI_NAME"
    fi
fi

_rq_stage_files "$STAGING"
# Stage VirtioFsDxe.efi if the active OVMF doesn't ship it integrated.
if [[ -n "$VFS_DRIVER_STAGE" ]]; then
    cp "$VFS_DRIVER_STAGE" "$STAGING/VirtioFsDxe.efi"
fi

# There is no startup script to carry them in these modes, so a --setvar would
# be silently ignored -- say so instead.
if [[ ${#SETVARS[@]} -gt 0 ]]; then
    if [[ "$BOOT_TARGET" == "true" ]]; then
        echo "ERROR: --setvar needs the shell, but --boot-target bypasses it" >&2
        exit 1
    fi
    if [[ -z "$EFI_FILE" ]]; then
        echo "ERROR: --setvar needs an application to run before" >&2
        exit 1
    fi
fi

# Startup script
if [[ -n "$CUSTOM_NSH" ]]; then
    if [[ ! -f "$CUSTOM_NSH" ]]; then
        echo "ERROR: nsh file not found: $CUSTOM_NSH" >&2
        exit 1
    fi
    # Prepend the app-output sentinel so the non-raw filter can find where the
    # script's output begins (the launcher removes the old countdown anchor).
    # The `set`s go BEFORE the sentinel so their echo stays out of the region
    # the filter treats as application output.
    { emit_setvars; echo "echo $APP_OUTPUT_SENTINEL"; cat "$CUSTOM_NSH"; } > "$STAGING/startup.nsh"
    # Power off when a non-interactive custom nsh finishes, so the run doesn't
    # idle at the shell prompt until --timeout (the auto-generated app launch
    # gets a `reset -s` for the same reason). Skipped for background /
    # interactive / screenshot / display modes (those want QEMU to stay up), and
    # skipped when the script already issues a reset (respect its own placement).
    # Harmless for a script that hangs: the appended reset is never reached, so
    # hang-to-timeout behavior is preserved.
    if [[ -z "$SCREENSHOT" && "$BACKGROUND" != "true" \
          && "$INTERACTIVE" != "true" && -z "$DISPLAY_BACKEND" ]] \
       && ! grep -qiE '^[[:space:]]*reset([[:space:]]|$)' "$STAGING/startup.nsh"; then
        printf '\nreset -s\n' >> "$STAGING/startup.nsh"
    fi
else
    {
        echo "@echo -off"
        # In interactive mode, the console's text mode fits the user's
        # terminal (_rq_console_fit, which says why its rows must match the
        # host's scroll region). No `> NUL`: a mode the firmware refuses is
        # said on the console, not lost.
        if [[ "$INTERACTIVE" == "true" ]]; then
            echo "mode $RQ_FIT_COLS $RQ_FIT_ROWS"
        fi
        echo "fs0:"
        echo "cd \\"
        # If we staged a standalone VirtioFsDxe.efi (firmware lacks it),
        # load it before anything else so fsN: appears for the app and
        # for any post-app shell prompt the user lands at. `connect -r`
        # rebinds drivers to handles; `map -r` refreshes the volume
        # table so the new fsN: shows up.
        if [[ -n "$VFS_DRIVER_STAGE" ]]; then
            echo "load VirtioFsDxe.efi"
            echo "connect -r"
            echo "map -r"
        elif [[ -n "$MOUNT_DIR" ]]; then
            # Driver is in firmware — still rescan so fsN: appears.
            echo "map -r"
        fi
        if [[ -z "$EFI_FILE" || "$BOOT_TARGET" == "true" ]]; then
            : # bare-shell mode, or --boot-target (BdsDxe launches the app as
              # \EFI\BOOT\BOOTx64.EFI directly; this startup.nsh is never run).
        else
            # Shell variables the caller asked for, before the app so it can
            # read them on its first log emission (AXL_LOG_LEVEL is applied
            # lazily, on the first line emitted).
            emit_setvars
            # Marker delimiting where the app's output begins, so the non-raw
            # filter can strip the shell banner + mapping table above it (the
            # launcher removes the old "...to continue." countdown anchor).
            echo "echo $APP_OUTPUT_SENTINEL"
            if [[ "$IS_DRIVER" == "true" ]]; then
                echo "load $EFI_NAME"
            elif [[ ${#EFI_ARGS[@]} -gt 0 ]]; then
                echo "$EFI_NAME ${EFI_ARGS[*]}"
            else
                echo "$EFI_NAME"
            fi
        fi
        if [[ -n "$EFI_FILE" && -z "$SCREENSHOT" \
              && "$BACKGROUND" != "true" \
              && "$INTERACTIVE" != "true" \
              && -z "$DISPLAY_BACKEND" ]]; then
            echo "reset -s"
        fi
    } > "$STAGING/startup.nsh"
fi
# Does the guest's console mark the start of its script? Only then can a
# foreground run split its clock into the boot bound and the script's
# --timeout (_rq_phase_watch). --boot-target never runs startup.nsh at all.
SENTINEL_STAGED=false
if [[ "$BOOT_TARGET" != "true" ]] && grep -qF "echo $APP_OUTPUT_SENTINEL" "$STAGING/startup.nsh"; then
    SENTINEL_STAGED=true
fi

# Build disk image (shared with the integration harness — see
# qemu_stage_disk in axl-common.sh: mkimage when MKIMAGE_DIR is set, else mtools).
# Observed for test selection -- unless this is a DRY run, which boots no
# guest and so stages nothing (and a --mount of /tmp cost each one ~2 s).
if [[ "${QEMU_DRYRUN:-0}" != 1 ]]; then   # dry is exactly 1, as everywhere below
    axl_observe_staged "$STAGING"
    [[ -n "$MOUNT_DIR" ]] && axl_observe_mount "$MOUNT_DIR"
fi
qemu_stage_disk "$STAGING" "$TMPDIR/disk.img" RUN || exit 1
DISK_FILE="$TMPDIR/disk.img"
DISK_FMT=raw

# Prepare NVRAM
VARS_FILE="$TMPDIR/vars.fd"
if [[ "$QCOW2" == true ]]; then
    _qdir="$TMPDIR"
    if [[ -n "$STATE_DIR" ]]; then
        mkdir -p "$STATE_DIR" || { log_error "--state-dir: cannot create $STATE_DIR"; exit 1; }
        _qdir="$(cd "$STATE_DIR" && pwd)"
    fi
    VARS_FILE="$_qdir/vars.qcow2"
    _qemu_img="$(dirname "$QEMU_BIN")/qemu-img"
    [[ -x "$_qemu_img" ]] || _qemu_img=qemu-img
    if ! "$_qemu_img" convert -q -f raw -O qcow2 "$FW_VARS" "$VARS_FILE" \
       || ! "$_qemu_img" convert -q -f raw -O qcow2 "$DISK_FILE" "$_qdir/disk.qcow2"; then
        log_error "--qcow2: '$_qemu_img convert' could not make qcow2 copies of $FW_VARS and the boot disk"
        exit 1
    fi
    rm -f "$DISK_FILE"
    DISK_FILE="$_qdir/disk.qcow2"
    DISK_FMT=qcow2
else
    cp "$FW_VARS" "$VARS_FILE"
fi

# The firmware's DEBUG output on a channel of its own (finalize_qemu_cmd adds
# it; qemu_fw_debug_uart in axl-common.sh says why), in FW_DEBUG_LOG: every
# AARCH64 guest's debug UART, and a kept X64 guest's debugcon (--state-dir: a
# pooled guest, which a lease reads from). A booted X64 run keeps its default
# -- no debugcon, its cost a VM exit per byte -- and --debugcon FILE alone
# stays the plain -debugcon below. It holds THIS launch's output: truncated
# here, as the console's log is.
FW_DEBUG_LOG=""
if [[ "$ARCH" == AARCH64 || ( "$ARCH" == X64 && -n "$STATE_DIR" ) ]]; then
    FW_DEBUG_LOG=$(_rq_fw_debug_path "${_qdir:-$TMPDIR}")
    if [[ "${QEMU_DRYRUN:-0}" != 1 ]] && ! { : > "$FW_DEBUG_LOG"; } 2>/dev/null; then
        # Beside a --serial-log that is no regular file in a writable dir (say
        # /dev/null), the log goes to the run's own dir: a by-product must not
        # fail a run that used to work. A --debugcon FILE was asked for.
        if [[ -n "$DEBUGCON_LOG" ]]; then
            echo "ERROR: cannot write --debugcon '$FW_DEBUG_LOG' (missing dir?)" >&2
            exit 1
        fi
        FW_DEBUG_LOG="${_qdir:-$TMPDIR}/firmware-debug.log"
        : > "$FW_DEBUG_LOG"
    fi
fi

# Build QEMU command
_devices=""
[[ "$BRIDGES" == "true" ]] && _devices=standard
# --mem: QEMU's own size syntax, restricted to what both -m and the
# memory-backend-file size= accept alike.
if [[ ! "$MEM" =~ ^[1-9][0-9]*[MG]$ ]]; then
    echo "ERROR: --mem '$MEM' is not <N>M or <N>G" >&2
    exit 1
fi
mapfile -d '' -t CMD < <(build_qemu_base_cmd "$ARCH" "$QEMU_BIN" "$MEM" "$VARS_FILE" "$CPU_SPEC" "$_devices")
# --no-ps2: merged into the machine's own options (QEMU merges -machine).
if [[ "$NO_PS2" == true && "$ARCH" != AARCH64 ]]; then
    CMD+=(-machine i8042=off)
fi
# What the guest's QEMU shows as its name (ps, top -c): qemu-<arch>/NAME,
# NAME being --name; else AXL_QEMU_NAME (common-test.sh exports the test's,
# the pool sets pool/<class>); else the runner's AXL_TEST_PROFILE_NAME; else
# the app's basename (a bare interactive Shell: `shell`). Its comm stays the
# binary's, qemu-system-*, which is what the harness and the pool match.
# --no-name keeps the binary's path as argv[0], for a script that finds QEMU
# by its command line. Put in front of CMD where QEMU is launched only -- not
# in CMD, whose dry run is the pool's class key.
_RQ_NAMED=()
if [[ "$QEMU_NAME_OFF" != true ]]; then
    _rq_name="${QEMU_NAME:-${AXL_QEMU_NAME:-${AXL_TEST_PROFILE_NAME:-}}}"
    _rq_name="${_rq_name%.sh}"
    if [[ -z "$_rq_name" ]]; then
        _rq_name="${EFI_FILE##*/}"
        _rq_name="${_rq_name%.[eE][fF][iI]}"
    fi
    mapfile -d '' -t _RQ_NAMED < <(axl_qemu_named "$ARCH" "${_rq_name:-shell}")
fi
# The boot disk at QEMU's default slot: FS0: only while no other volume's
# device-path text sorts ahead of it (the Shell orders volumes by it). On
# AARCH64 that slot is Pci(0x4,0x0), so a --qemu-arg usb-storage stick WITH a
# filesystem (xHCI Pci(0x3,0x0)/USB(..)) would become FS0:. No caller does
# that today (test-lsusb-qemu.sh's stick is blank); one that does pins this
# disk at addr=0x1f as common-test.sh does for TEST_DISK2.
# qemu_boot_disk_args: on AARCH64 the disk is created before any
# --qemu-arg NIC, so the firmware reaches it before trying PXE on one.
mapfile -t _rq_disk < <(qemu_boot_disk_args "$ARCH" "$DISK_FILE" "$DISK_FMT")
CMD+=("${_rq_disk[@]}")

# No Boot Manager countdown (qemu_boot_wait_args, axl-common.sh).
mapfile -d '' -t _boot < <(qemu_boot_wait_args)
CMD+=("${_boot[@]}")

# --gpu / --screenshot: wire a virtual GPU device.  AARCH64's `virt`
# machine has no default display device, so axl_gfx_* + any other
# GOP-using app reports "no display" until one is added.  X64's q35
# already provides a display via OVMF; the extra device is a no-op
# there but keeps screenshots / framebuffer-capture consistent across
# arches.  --screenshot triggers this implicitly because the
# `screendump` monitor command needs a framebuffer to read.
if [[ "$ENABLE_GPU" == "true" || -n "$SCREENSHOT" ]]; then
    case "$ARCH" in
        X64)
            if [[ -n "$DISPLAY_BACKEND" ]]; then
                # Live graphical window (--display/--gui): std VGA does NOT
                # reliably mark direct linear-framebuffer writes dirty, so the
                # GTK window shows stale pixels even though the GOP app drew
                # correctly (a screendump still captures them — it reads the
                # whole FB on demand). virtio-gpu's explicit RESOURCE_FLUSH /
                # Blt model updates the live display properly. We keep std VGA
                # for the headless --gpu / --screenshot paths (and the gfx
                # present tests, which assert the x64 direct-FB GOP path).
                CMD+=(-vga none -device virtio-gpu-pci,id=axl_display)
            else
                CMD+=(-device VGA,id=axl_display)
            fi
            ;;
        AARCH64) CMD+=(-device virtio-gpu-pci,id=axl_display) ;;
    esac
fi
if [[ ( "$ENABLE_GPU" == "true" || -n "$SCREENSHOT" ) && -z "$DISPLAY_BACKEND" ]]; then
    _rq_mouse_bind=",display=axl_display"
fi
# --sendmouse rel:/wheel: the relative virtio mouse, BOUND to the display
# (display=, so after it: a device binds as it is realized). QMP
# input-send-event's `device` names a display's console, never an input
# device; an event naming one goes to a handler bound to it first, and one
# naming none only to an unbound handler. So _rq_mouse_inject names
# axl_display for its relative steps -- the mouse takes them, and a wheel's
# btn events cannot land on the tablet (which takes btn too, and has no
# wheel) -- and names nothing for its absolute steps, which only the unbound
# tablet takes. (Naming the input device instead aborted QEMU 10.0 outright
# -- "Unexpected error in object_property_find_err()": its console lookup
# reads each console's device link with &error_abort.)
if [[ "$(_rq_rel_mouse)" == true ]]; then
    CMD+=(-device "virtio-mouse-pci,id=axl_mouse${_rq_mouse_bind}")
fi

# --no-gpu: give the guest NO graphics adapter so OVMF exposes no GOP
# (axl_gfx_available() == false). x64's q35 provides a built-in std-VGA by
# default — that is why a plain run has a GOP — so it must be explicitly
# disabled with `-vga none`. AARCH64's `virt` has no default display device, so
# there is nothing to disable (a plain run is already GOP-less). Note this is
# NOT what -nographic does: -nographic only detaches the HOST display; the guest
# adapter/GOP stays. Mutually exclusive with --gpu/--screenshot/--display above,
# so this never collides with the block that adds a device.
if [[ "$NO_GPU" == "true" && "$ARCH" == "X64" ]]; then
    CMD+=(-vga none)
fi

# --sendkey needs a keyboard.  X64's q35 has a PS/2 controller already;
# the AARCH64 `virt` machine ships none, so add a USB keyboard so monitor
# `sendkey` events reach the guest.  --holdkey needs a USB keyboard on EVERY
# arch: the whole point is UsbKbDxe's typematic auto-repeat (a held key past the
# repeat delay), which the PS/2 path does not model the same way.
if [[ "$(_rq_usb_keyboard)" == true ]]; then
    CMD+=(-device "qemu-xhci,id=axl_kbd_xhci" -device "usb-kbd,bus=axl_kbd_xhci.0")
fi

# Live display (--display/--gui/--vnc...): add a RELATIVE usb-mouse so a pointer
# actually works over the graphical session. Stock OVMF only binds a relative
# boot mouse (UsbMouseDxe -> EFI_SIMPLE_POINTER); a usb-tablet's
# EFI_ABSOLUTE_POINTER is never fed by OVMF (no backing) AND forces QEMU into
# absolute VNC mode, which mis-routes the relative mouse — i.e. the tablet
# yields NO usable pointer in pre-boot OVMF. Gated on a live display so plain
# headless --screenshot baselines (which expect NO pointer) stay byte-stable.
if [[ -n "$DISPLAY_BACKEND" ]]; then
    CMD+=(-device "qemu-xhci,id=axl_mouse_xhci" -device "usb-mouse,bus=axl_mouse_xhci.0,id=axl_mouse")
elif [[ -n "$SENDMOUSE_SEQ" ]]; then
    # Headless QMP --sendmouse: for its absolute steps an absolute virtio
    # tablet, which the firmware's VirtioInput driver publishes as
    # EFI_ABSOLUTE_POINTER (on ConIn's aggregator, where an application reads
    # it) -- a usb-tablet bound nothing: its injected moves reached no
    # application (test-sendmouse-qemu.sh); for its rel:/wheel: steps a
    # relative virtio mouse, EFI_SIMPLE_POINTER with the wheel as
    # RelativeMovementZ (not PS/2: it has no wheel, and AARCH64 none at all),
    # added after the display below.
    # (The mouse goes in after the display it is bound to: below.)
    [[ "$(_rq_tablet)" == true ]] && CMD+=(-device "virtio-tablet-pci,id=axl_tablet")
fi

# GDB stub: -gdb tcp::PORT exposes the GDB protocol; -S starts the
# guest CPU halted so the debugger can attach before the firmware
# runs a single instruction. KVM is incompatible with single-stepping
# many of the early boot instructions — drop -enable-kvm/-cpu host
# from the base cmd and fall back to TCG when --gdb is requested.
if [[ -n "$GDB_PORT" ]]; then
    qemu_strip_kvm CMD          # TCG fallback — KVM can't single-step early boot
    CMD+=(-gdb "tcp::$GDB_PORT")
    if [[ "$GDB_HALT" == "true" ]]; then
        CMD+=(-S)
    fi
    # Bump the watchdog so a debugging session doesn't get terminated.
    # Apply in both foreground and background — the background guard
    # was a no-op when --background ignored TIMEOUT entirely; with
    # the timeout now wired into background mode (so abandoned QEMUs
    # can't camp on hostfwd ports), --background --gdb would be
    # killed at the default 15 s without this bump. The boot bound too: a
    # --gdb-halt guest sits before the firmware's first instruction until a
    # debugger attaches, and single-stepping the boot is the point.
    TIMEOUT=3600
    BOOT_TIMEOUT=3600
fi

# OVMF DEBUG-build firmware emits "Loading driver at 0x... NAME.efi"
# load lines via the QEMU isa-debugcon device on I/O port 0x402, NOT
# via the regular serial console. Capture them when --debugcon FILE
# is given (the symbol-loader needs these to relocate ELF debug info
# at runtime addresses). X64 only: `virt` has no ISA bus, and an AARCH64
# guest's --debugcon FILE is its debug UART's log (_rq_fw_debug_path); so is
# a kept X64 guest's (FW_DEBUG_LOG, one debugcon, not two).
if [[ -n "$DEBUGCON_LOG" && "$ARCH" == X64 && -z "$FW_DEBUG_LOG" ]]; then
    CMD+=(-debugcon "file:$DEBUGCON_LOG"
          -global "isa-debugcon.iobase=0x402")
fi

# --mount: spawn virtiofsd and wire the vhost-user-fs PCI device into
# QEMU. The shared-memory backend (memory-backend-file with share=on
# over /dev/shm) is mandatory — vhost-user requires the guest RAM be
# accessible from the daemon process, which only works through a
# named/file-backed shared mapping. -numa node,memdev=mem binds the
# entire guest RAM to that backend.
#
# Sandbox=none avoids the user-namespace dance (--sandbox=chroot in
# rust virtiofsd uses unshare(), which fails without privileged
# capabilities on locked-down hosts). For the dev-loop use case
# we own the directory and don't need the extra isolation.
VIRTIOFSD_PID=""
if [[ -n "$MOUNT_DIR" ]]; then
    VFS_SOCK="$TMPDIR/virtiofs.sock"
    VFS_LOG="$TMPDIR/virtiofsd.log"
fi
# A dry run starts no process: it shows the device and the socket path only.
if [[ -n "$MOUNT_DIR" && "${QEMU_DRYRUN:-0}" != "1" ]]; then
    "$VIRTIOFSD_BIN" \
        --socket-path="$VFS_SOCK" \
        --shared-dir="$MOUNT_DIR" \
        --sandbox=none \
        --cache=auto \
        > "$VFS_LOG" 2>&1 &
    VIRTIOFSD_PID=$!

    # Wait for the daemon to create its socket. virtiofsd is fast
    # (~50 ms typical) but be lenient on slow hosts.
    for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
        [[ -S "$VFS_SOCK" ]] && break
        sleep 0.1
    done
    if [[ ! -S "$VFS_SOCK" ]]; then
        echo "ERROR: virtiofsd failed to start (no socket at $VFS_SOCK)" >&2
        echo "--- virtiofsd output ---" >&2
        cat "$VFS_LOG" >&2 || true
        kill "$VIRTIOFSD_PID" 2>/dev/null || true
        exit 1
    fi
fi
if [[ -n "$MOUNT_DIR" ]]; then
    CMD+=(
        -chardev "socket,id=axlvfs,path=$VFS_SOCK"
        -device "vhost-user-fs-pci,queue-size=1024,chardev=axlvfs,tag=$MOUNT_TAG"
        -object "memory-backend-file,id=axlmem,size=$MEM,mem-path=/dev/shm,share=on"
        -numa "node,memdev=axlmem"
    )
fi

# --tpm: the run's swtpm on DIR (--tpm-state) or a directory of the run's own,
# its socket in the run's temp dir, and the TPM device QEMU's tpm-emulator
# backs with it -- what the pool's TPM class gives a guest. `terminate`: it
# ends when QEMU closes its control channel (without it swtpm 0.9.0 outlives
# its QEMU, and a --background run's, handed over, leaked); a QEMU that never
# connects leaves it to the kill below. A dry run starts none.
SWTPM_PID=""
if [[ "$TPM_ENABLED" == true ]]; then
    TPM_SOCK="$TMPDIR/swtpm.sock"
    tpm_dir="${TPM_STATE:-$TMPDIR/tpm}"
    mkdir -p "$tpm_dir"
    if [[ "${QEMU_DRYRUN:-0}" != "1" ]]; then
        # (No --log: swtpm 0.9.0 exits 1, silently, given --log fd=2; with no
        # --log it says its errors on stderr.)
        "$SWTPM_BIN" socket --tpm2 --tpmstate "dir=$tpm_dir" \
            --ctrl "type=unixio,path=$TPM_SOCK,terminate" --flags startup-clear \
            > "$TMPDIR/swtpm.log" 2>&1 &
        SWTPM_PID=$!
        # Reaped from here on -- a signal during the wait below too -- with the
        # virtiofsd started before it (the helpers' trap, below, re-arms it).
        axl_trap_exit "kill $SWTPM_PID ${VIRTIOFSD_PID} 2>/dev/null; wait $SWTPM_PID ${VIRTIOFSD_PID} 2>/dev/null || true; rm -rf \"$TMPDIR\""
        for _ in $(seq 1 30); do
            [[ -S "$TPM_SOCK" ]] && break
            kill -0 "$SWTPM_PID" 2> /dev/null || break
            sleep 0.1
        done
        if [[ ! -S "$TPM_SOCK" ]]; then
            echo "ERROR: --tpm: swtpm did not create its socket ($TPM_SOCK)" >&2
            echo "--- swtpm output ---" >&2
            cat "$TMPDIR/swtpm.log" >&2 || true
            exit 1   # (the trap above ends swtpm and the virtiofsd)
        fi
    fi
    tpm_device=tpm-tis
    [[ "$ARCH" == AARCH64 ]] && tpm_device=tpm-tis-device
    CMD+=(
        -chardev "socket,id=axl_tpmsock,path=$TPM_SOCK"
        -tpmdev "emulator,id=axl_tpm,chardev=axl_tpmsock"
        -device "$tpm_device,tpmdev=axl_tpm"
    )
fi

# If --mount spawned a helper daemon (virtiofsd), extend the cleanup trap so it
# doesn't leak: in the foreground, after QEMU exits; with --background, only
# until the QEMU_PID= line hands it to the caller (with VIRTIOFSD_PID=), since
# a refusal between here and the launch -- a bad --mac, say -- otherwise left
# it running with its socket in the deleted dir.
kill_args=""
helper_pids=()
[[ -n "$VIRTIOFSD_PID" ]] && helper_pids+=("$VIRTIOFSD_PID")
[[ -n "$SWTPM_PID" ]] && helper_pids+=("$SWTPM_PID")
if [[ ${#helper_pids[@]} -gt 0 ]]; then
    # Pre-format the kill argument list with a literal space so
    # the trap doesn't depend on $IFS at trap-fire time. Using
    # ${helper_pids[*]} would pick up the first byte of $IFS;
    # safer to spell the join here.
    for pid in "${helper_pids[@]}"; do
        kill_args+="${kill_args:+ }$pid"
    done
    axl_trap_exit 'kill '"$kill_args"' 2>/dev/null; wait '"$kill_args"' 2>/dev/null || true; rm -rf "'"$TMPDIR"'"'
fi

# Networking
if [[ "$NET" == "true" ]]; then
    # Validate --mac up-front — QEMU's own error for a bad mac= is opaque.
    if [[ -n "$MAC_ADDR" \
          && ! "$MAC_ADDR" =~ ^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$ ]]; then
        echo "ERROR: --mac: '$MAC_ADDR' is not a valid MAC address" \
             "(expect XX:XX:XX:XX:XX:XX)" >&2
        exit 1
    fi
    if [[ -n "$TAP_IFACE" ]]; then
        # Real L2 networking over a pre-created host tap (script=no: run-qemu
        # does NOT create/destroy it — see scripts/netcfg-testnet.sh, which
        # owns the tap + a dnsmasq DHCP server + NAT). Gives the guest a real
        # DHCP lease and working ICMP, unlike SLIRP. hostfwd is SLIRP-only and
        # ignored here (use the tap subnet directly).
        # A usage conflict first: it is wrong whatever taps the host has.
        if (( ${#GUESTFWDS[@]} )); then
            echo "ERROR: --guestfwd needs slirp; it cannot be combined with --tap" >&2
            exit 1
        fi
        if ! ip link show "$TAP_IFACE" >/dev/null 2>&1; then
            echo "ERROR: --tap '$TAP_IFACE' does not exist (create it first," \
                 "e.g. scripts/netcfg-testnet.sh up)" >&2
            exit 1
        fi
        NETDEV="tap,id=net0,ifname=${TAP_IFACE},script=no,downscript=no"
    else
        NETDEV="user,id=net0"
        for fwd in "${HOSTFWDS[@]}"; do
            HOST_PORT="${fwd%%:*}"
            GUEST_PORT="${fwd##*:}"
            # `auto` asks the harness for a host port that is verified free
            # right now and claimed for this process's lifetime, instead of
            # the caller hard-coding one and hoping. The chosen port is
            # reported back as HOSTFWD_<guest>=<host>.
            if [[ "$HOST_PORT" == "auto" ]]; then
                axl_alloc_host_port HOST_PORT || exit 1
                HOSTFWD_CHOSEN+=("HOSTFWD_${GUEST_PORT}=${HOST_PORT}")
            fi
            NETDEV="$NETDEV,hostfwd=tcp:${HOSTFWD_BIND}:${HOST_PORT}-:${GUEST_PORT}"
        done
        # --guestfwd: a guest connection to an address on slirp's network,
        # forwarded (`cmd:` spawns a program per connection on its stdio).
        # A comma would end the option and start another netdev option.
        for gfwd in "${GUESTFWDS[@]}"; do
            if [[ "$gfwd" == *,* ]]; then
                echo "ERROR: --guestfwd '$gfwd' contains a comma, which would end the" \
                     "guestfwd option inside -netdev" >&2
                exit 1
            fi
            NETDEV="$NETDEV,guestfwd=$gfwd"
        done
        # Non-machine-readable modes get it on stderr; --background repeats
        # it on stdout next to QEMU_PID= where scripts already parse. (Not
        # again after a pooled attempt that said it: _rq_pool_fwd.)
        if [[ -z "$_rq_hf_said" ]]; then
            for _hf in "${HOSTFWD_CHOSEN[@]}"; do
                echo "[run-qemu] $_hf" >&2
            done
        fi
    fi
    # Default NIC model is virtio-net-pci because OVMF has VirtioNetDxe
    # built in. --nic-model lets tests force other PCI NICs (e1000,
    # e1000e, rtl8139, pcnet, vmxnet3, ne2k_pci) to validate iPXE-driver
    # bundle coverage on hardware OVMF lacks a driver for.
    #
    # NIC_NO_ROM=true suppresses the QEMU-bundled iPXE option ROM.
    # Without this, QEMU loads an iPXE PXE ROM that exposes UNDI, and
    # OVMF wraps UNDI→SNP — giving the appearance that "the firmware
    # has a driver" for any common NIC. For tests that need a true
    # "firmware lacks driver" scenario (so we can prove the staged
    # iPXE driver bundle is loaded from disk), set NIC_NO_ROM=true.
    NIC_MODEL_ACTUAL="${NIC_MODEL:-virtio-net-pci}"
    NIC_DEV="${NIC_MODEL_ACTUAL},netdev=net0"
    if [[ -n "$MAC_ADDR" ]]; then
        NIC_DEV="${NIC_DEV},mac=${MAC_ADDR}"
    fi
    if [[ "${NIC_NO_ROM:-false}" == "true" ]]; then
        NIC_DEV="${NIC_DEV},romfile="
    fi
    CMD+=(-device "$NIC_DEV" -netdev "$NETDEV")
else
    CMD+=(-net none)
fi

# Final append, called by every launch path immediately before QEMU
# starts (and by the QEMU_DRYRUN dump below).
#
# --qemu-arg passthrough: each accumulated value is one literal QEMU
# token, appended verbatim (no word-splitting), so a token may contain
# spaces — see the --qemu-arg contract in --help.
#
# These land LAST, after the per-mode defaults each branch below adds
# (-serial / -display / -monitor / -qmp / -nographic / -no-reboot), so
# a caller's explicit token beats run-qemu's default for every option
# QEMU resolves last-wins. Without that, `--qemu-arg -action
# --qemu-arg reboot=reset` could never undo -no-reboot and no consumer
# could test what its firmware does on the NEXT boot. Options QEMU
# treats as additive (-device, -drive, -netdev, -chardev, -smbios,
# and the monitor family) are unaffected by the position.
# The tokens every launch mode appends LAST, into the array named $1. One list,
# read by both finalize_qemu_cmd and the census record below, so the record
# cannot describe a different guest from the one launched.
qemu_cmd_tail() {
    local -n _tail="$1"
    _tail=()
    # --reboot: let a guest-initiated reset re-POST the same VM instead
    # of ending the run. -no-reboot is shorthand for `-action
    # reboot=shutdown`; `-action reboot=reset` is its explicit inverse,
    # and the later token wins. Placed before the caller's own tokens
    # so an explicit --qemu-arg still overrides it.
    if [[ "$REBOOT" == "true" ]]; then
        _tail+=(-action reboot=reset)
    fi
    if [[ ${#EXTRA_QEMU_ARGS[@]} -gt 0 ]]; then
        # Append each token verbatim — no word-splitting, so a token may
        # contain spaces (e.g. a device spec with a space in a file path).
        _tail+=( "${EXTRA_QEMU_ARGS[@]}" )
    fi
}

finalize_qemu_cmd() {
    local tail
    qemu_cmd_tail tail
    CMD+=( ${tail[@]+"${tail[@]}"} )
    # Last: the AARCH64 debug UART goes after every launch mode's console
    # (a kept X64 guest's debugcon has no order to keep).
    # The dry run comes before a mode adds its console, so its argv lists the
    # debug UART alone -- which is what a pooled class's key needs to see.
    [[ -n "$FW_DEBUG_LOG" ]] && qemu_fw_debug_uart CMD "$ARCH" "$FW_DEBUG_LOG"
    return 0
}

# --monitor-socket / --qmp-socket (validated above to be --background only).
# Added before the QEMU_DRYRUN dump so the argument shape is testable.
if [[ -n "$MONITOR_SOCKET" ]]; then
    CMD+=(-monitor "unix:$MONITOR_SOCKET,server,nowait")
fi
if [[ -n "$QMP_SOCKET" ]]; then
    CMD+=(-qmp "unix:$QMP_SOCKET,server,nowait")
fi

# The skip cache's inputs for a booted run: everything it hands the guest from
# the tree. One list, recorded after the launch point below and printed by the
# dry run (AXL_RQ_CACHE_INPUT, outside the AXL_DRYRUN_ facts the pool's class
# key reads) so test-run-qemu-flags.sh can see it. It once held the image and
# firmware only, while the pooled path recorded --extra and --nsh too: a
# booted test's ids file or script could change and the test read FRESH.
mapfile -t _RQ_CACHE_INPUTS < <(printf '%s\n' "${EFI_FILE:-}" "${FW_CODE:-}" \
    "${FW_VARS:-}" "${SHELL_EFI:-}"; _rq_staged_inputs)

# QEMU_DRYRUN=1 prints the constructed CMD and exits without launching
# qemu. Useful for argument-shape regression tests and for "what
# would run-qemu.sh do?" debugging. Each CMD token is printed on its
# own line prefixed with "QEMU_DRYRUN: " — no shell-quoting noise so
# tests can grep for token literals (commas in -device strings, etc.)
# without escaping.
# Three facts beyond the argv, for a caller that keys on the machine (the
# guest pool's class key): the run's temp dir (to normalise its paths
# away), the vars template it copied, and a digest of every staged file's
# name and bytes -- the launcher, Shell, options, scripts and images the
# boot disk holds, none of which the argv names.
if [[ "${QEMU_DRYRUN:-0}" == "1" ]]; then
    finalize_qemu_cmd
    for tok in "${CMD[@]}"; do
        printf 'QEMU_DRYRUN: %s\n' "$tok"
    done
    echo "AXL_DRYRUN_TMPDIR=$TMPDIR"
    echo "AXL_DRYRUN_INPUT=$FW_VARS"
    [[ -n "$RQ_FIT_ROWS" ]] && echo "AXL_DRYRUN_CONSOLE=$RQ_FIT_COLS $RQ_FIT_ROWS"
    for f in "${_RQ_CACHE_INPUTS[@]}"; do
        [[ -n "$f" ]] && echo "AXL_RQ_CACHE_INPUT=$f"
    done
    if [[ -d "${STAGING:-}" ]]; then
        echo "AXL_DRYRUN_STAGED=$(cd "$STAGING" && find . -type f -print0 | LC_ALL=C sort -z \
            | xargs -0 -r sha256sum | sha256sum | cut -c1-64)"
    fi
    exit 0
fi

# Profiling: ONE record per guest LAUNCH, when AXL_TEST_PROFILE is set.
#
# AFTER the dry-run exit, and that placement is the whole correctness of the
# count. It sat above, at command assembly -- the single point every launch
# passes through -- which is true and was not enough: QEMU_DRYRUN=1 ASSEMBLES
# the command and exits without a guest, and so do the late validation
# failures. test-run-qemu-flags.sh is host-only argument parsing and was
# credited with SEVEN boots in ONE second, which is what exposed it. Every
# real launch is below this line; nothing that exits above it boots anything.
#
# A COUNT and not a duration: run-qemu.sh installs and REPLACES an EXIT trap in
# several places, so another for the stop stamp would clobber a cleanup that
# removes the guest's TMPDIR. Seconds-per-boot is derived from the runner's own
# per-test time instead, which needs no exit hook.
#
# 71 of the integration tests reach QEMU this way and are invisible to the
# hooks in common-test.sh, which instruments the OTHER, disjoint path
# (common-test.sh launches QEMU itself -- see its note at test_build_qemu_cmd).
# Instrumenting only that path measured 41 tests and 15% of the suite's work
# while looking like a complete report.
if [[ -n "${AXL_TEST_PROFILE:-}" ]]; then
    printf 'qemu|%s\n' "${AXL_TEST_PROFILE_NAME:-run-qemu}" >> "$AXL_TEST_PROFILE"
    # ...and the launch with its command line, for the guest-pool census
    # (test/integration/lib/profile.sh, _prof_launch, has the record's shape).
    # CMD here is the guest plus the tail every mode appends (qemu_cmd_tail:
    # --reboot and every --qemu-arg, which is where TPMs, extra NICs and
    # replayed fixtures come in). What each mode adds beyond that is harness
    # plumbing -- serial, display, sockets -- and is recorded as the via.
    _launch_via="run-qemu:bg=$BACKGROUND,reboot=${REBOOT:-false},shot=${SCREENSHOT:+1}"
    _launch_via+=",serial=${SERIAL_SOCKET:+1},qmp=${QMP_SOCKET:+1},mon=${MONITOR_SOCKET:+1}"
    _launch_via+=",i=$INTERACTIVE"
    qemu_cmd_tail _launch_tail
    printf 'launch|%s|%s|%s|%s\n' "${AXL_TEST_PROFILE_NAME:-run-qemu}" "$_launch_via" \
        "${FW_VARS:-}" "$(axl_census_argv "${CMD[@]}" ${_launch_tail[@]+"${_launch_tail[@]}"})" \
        >> "$AXL_TEST_PROFILE"
    # ...and WHAT this launch put in the guest. test_add_efi records the same
    # thing for the common-test.sh path, and misses every test that reaches a
    # guest through here -- 87 of 169 tests staged no recordable artifact until
    # this line existed, which made an artifact-keyed cache unable to prove
    # anything about half the suite (AXL-CI-Release-Speed-Design.md §12.15).
    if [[ -n "${EFI_FILE:-}" && -f "${EFI_FILE:-}" ]]; then
        printf 'efi|%s|%s|%s\n' "${AXL_TEST_PROFILE_NAME:-run-qemu}" \
            "$(basename "$EFI_FILE")" \
            "$(sha256sum "$EFI_FILE" 2>/dev/null | cut -d' ' -f1)" \
            >> "$AXL_TEST_PROFILE"
    fi
fi

# Skip-cache inputs, for the tests that reach a guest through here rather than
# through common-test.sh's launcher. Separate from the profile above because the
# cache is on in ordinary runs while the profile is a measurement tool. See
# test/integration/lib/test-cache.sh.
_rq_record_inputs "${_RQ_CACHE_INPUTS[@]}"

# Interactive mode — hand the host TTY to QEMU. No pipeline, no
# timeout, no ANSI strip, no CPU sampler. Ctrl-A C drops to the QEMU
# monitor; Ctrl-A X quits. mux=on,signal=off lets QEMU handle Ctrl-C
# as guest input rather than tearing itself down. logfile= preserves
# the --serial-log transcript inline (raw bytes — interactive apps
# may legitimately emit cursor moves and colors).
if [[ "$INTERACTIVE" == "true" ]]; then
    CHARDEV="stdio,id=axlcon0,mux=on,signal=off"
    if [[ -n "$SERIAL_LOG" ]]; then
        CHARDEV="$CHARDEV,logfile=$SERIAL_LOG"
    fi
    if [[ -n "$SERIAL_LOG_RAW" ]]; then
        # Same backend, same content — keep both flags wired so users
        # who already script around --serial-log-raw don't have to
        # special-case interactive.
        CHARDEV="$CHARDEV,logfile=$SERIAL_LOG_RAW"
    fi
    CMD+=(-chardev "$CHARDEV"
          -serial chardev:axlcon0
          -mon chardev=axlcon0
          -display none
          -no-reboot)

    cat >&2 <<'HINT'
[run-qemu] Interactive console — keystrokes go to the guest.
[run-qemu]   Ctrl-A C  → QEMU monitor    Ctrl-A X  → quit
[run-qemu]   Ctrl-A H  → monitor help    Ctrl-A ?  → key list
HINT

    # Set up the host terminal for the QEMU session:
    #   1. Disable terminal-to-app reports that would otherwise
    #      flow into the guest as fake keystrokes:
    #        ?1004 — focus in/out reports (\e[I, \e[O — sent
    #                when you click/switch to the terminal window)
    #        ?2004 — bracketed paste markers (\e[200~ / \e[201~)
    #        ?1000/1002/1003/1006 — mouse reporting modes
    #      Modern shells (zsh, bash with bracketed-paste) enable
    #      some of these by default; we inherit them as our
    #      child process. Without disabling, the bytes show up
    #      at the UEFI shell prompt as garbled input — most
    #      visibly as "FS1:\> [I" on screen.
    #   2. Switch to the alternate screen buffer (?1049) so
    #      UEFI's absolute-cursor positioning paints on a fresh
    #      canvas instead of clobbering scrollback. Same trick
    #      vim/less/htop use. Original screen + scrollback come
    #      back on exit.
    #   3. Set DECSTBM scroll margins (\e[1;<N>r) to confine
    #      vertical scroll to the same row count UEFI thinks
    #      the screen has. UEFI's TerminalDxe saturates CursorRow
    #      at MaxRow-1 during scroll; without DECSTBM, the host
    #      keeps scrolling to row 50, but UEFI's later absolute
    #      \e[<MaxRow>;<col>H jumps backward into stale output.
    #      With DECSTBM, scroll stops at row N, host cursor
    #      stays at row N, and UEFI's absolute moves to row N
    #      land exactly where the host cursor is. Pick N to
    #      match the UEFI mode we set in startup.nsh.
    # Skipped when stderr isn't a TTY so log files don't get
    # escape-sequence pollution.
    altscreen_used=false
    if [[ -t 2 ]]; then
        # The rows the console shows: startup.nsh's `mode`, or under a
        # custom --nsh the mode the firmware starts in (_rq_console_fit).
        stbm_r=${RQ_FIT_ROWS:-31}
        printf '\e[?1004l\e[?2004l\e[?1000l\e[?1002l\e[?1003l\e[?1006l\e[?1049h\e[H\e[2J\e[1;%dr\e[H' "$stbm_r" >&2
        altscreen_used=true
    fi

    # QEMU puts the terminal into raw mode. If it dies abnormally
    # (segfault, OOM, killed by the user) the parent shell is left
    # without echo or line discipline. Restore on any exit path.
    # Also kill virtiofsd if --mount spawned it
    # (otherwise they'll outlive the QEMU process and hold sockets
    # open).
    cleanup_cmd='rm -rf "'"$TMPDIR"'"; stty sane 2>/dev/null || true'
    [[ -n "$VIRTIOFSD_PID" ]] && \
        cleanup_cmd="kill $VIRTIOFSD_PID 2>/dev/null; $cleanup_cmd"
    [[ -n "$SWTPM_PID" ]] && \
        cleanup_cmd="kill $SWTPM_PID 2>/dev/null; $cleanup_cmd"
    # On exit: reset DECSTBM scroll margins (\e[r), leave
    # alt-screen, then re-enable focus and bracketed-paste
    # reporting (most modern shells expect these on; we
    # re-enable rather than try to detect what was on before,
    # since terminals don't expose a query for "is mode X
    # enabled"). Mouse modes stay off — almost no interactive
    # shell uses them.
    [[ "$altscreen_used" == "true" ]] && \
        cleanup_cmd="$cleanup_cmd; printf '\\e[r\\e[?1049l\\e[?1004h\\e[?2004h' >&2"
    axl_trap_exit "$cleanup_cmd"

    finalize_qemu_cmd
    _rq_tm_begin interactive
    _rq_rc=0
    "${_RQ_NAMED[@]}" "${CMD[@]}" || _rq_rc=$?
    _rq_tm_end "$_rq_rc"
    exit "$_rq_rc"
fi

# Windowed mode — open a real graphical window for the guest's GOP
# framebuffer (--display gtk / --gui). Over SSH the GTK window is an X11
# client that rides the forwarded display, so it pops up on the client
# (e.g. a Mac running XQuartz). The guest serial console still goes to
# this terminal, so app text + the UEFI shell are readable here while the
# graphics render in the window. Like interactive: no timeout, no ANSI
# strip, no CPU sampler — the window stays up until the app resets or you
# close it. gl=off keeps GTK on software surfaces (this QEMU is built
# --disable-opengl, and GL over forwarded X11 is the thing that breaks).
if [[ -n "$DISPLAY_BACKEND" ]]; then
    if [[ "$DISPLAY_BACKEND" == gtk ]]; then
        # gl=off keeps GTK on software surfaces (GL over forwarded X11 breaks).
        CMD+=(-display "$DISPLAY_BACKEND,gl=off")
        cat >&2 <<HINT
[run-qemu] Windowed mode (gtk) — a QEMU window should open on your X server
[run-qemu]   (DISPLAY=${DISPLAY:-}). Guest serial is on this terminal; graphics
[run-qemu]   render in the window. Close the window (or Ctrl-C here) to quit.
HINT
    else
        # VNC backend. Two shapes:
        #   vnc=:N                     — serve VNC on TCP 5900+N (viewer connects in)
        #   vnc=HOST:PORT,reverse      — connect out to a listening viewer at HOST:PORT
        CMD+=(-display "$DISPLAY_BACKEND")
        spec="${DISPLAY_BACKEND#vnc=}"
        if [[ "$spec" == *,reverse* ]]; then
            target="${spec%,reverse*}"
            cat >&2 <<HINT
[run-qemu] VNC reverse mode — connecting out to a listening viewer at $target.
[run-qemu]   Start your viewer in listen mode first (e.g. TigerVNC
[run-qemu]   'vncviewer -listen <port>'). Guest serial is on this terminal;
[run-qemu]   graphics appear in the viewer. Ctrl-C here to quit.
HINT
        elif [[ "$spec" =~ ^:([0-9]+)$ ]]; then
            n="${BASH_REMATCH[1]}"
            cat >&2 <<HINT
[run-qemu] VNC mode — QEMU serves VNC on display :$n (TCP $((5900 + n))).
[run-qemu]   Connect a viewer; for a remote host, tunnel first, e.g.:
[run-qemu]     ssh -L $((5900 + n)):localhost:$((5900 + n)) <thishost>
[run-qemu]   then point your viewer at localhost:$n. Guest serial is on this
[run-qemu]   terminal. Ctrl-C here to quit.
HINT
        else
            echo "[run-qemu] VNC mode ($DISPLAY_BACKEND). Guest serial on this terminal; Ctrl-C to quit." >&2
        fi
    fi
    CMD+=(-serial stdio
          -no-reboot)

    # QEMU may put this terminal into raw mode for the serial console;
    # restore line discipline on any exit path, and reap helper daemons.
    cleanup_cmd='rm -rf "'"$TMPDIR"'"; stty sane 2>/dev/null || true'
    [[ -n "$VIRTIOFSD_PID" ]] && \
        cleanup_cmd="kill $VIRTIOFSD_PID 2>/dev/null; $cleanup_cmd"
    [[ -n "$SWTPM_PID" ]] && \
        cleanup_cmd="kill $SWTPM_PID 2>/dev/null; $cleanup_cmd"
    axl_trap_exit "$cleanup_cmd"

    finalize_qemu_cmd
    _rq_tm_begin window
    _rq_rc=0
    "${_RQ_NAMED[@]}" "${CMD[@]}" || _rq_rc=$?
    _rq_tm_end "$_rq_rc"
    exit "$_rq_rc"
fi

# Screenshot mode
if [[ -n "$SCREENSHOT" ]]; then
    MONSOCK="$TMPDIR/monitor.sock"
    # GPU device already wired above (--screenshot implies --gpu). Serial goes to
    # the internal log unless the caller asked for a persistent --serial-log (a
    # serial-driven scenario like the kbtune bounce A/B reads it back).
    CMD+=(-serial "file:${SERIAL_LOG:-$LOG}" -display none)
    CMD+=(-monitor "unix:$MONSOCK,server,nowait")
    # HMP `sendkey` covers key taps, but HMP has no absolute-pointer move and no
    # key-hold; the QMP `input-send-event` does both. Add a QMP socket when
    # injecting a mouse move or holding a key.
    QMPSOCK="$TMPDIR/qmp.sock"
    if [[ -n "$SENDMOUSE_SEQ" || -n "$HOLDKEY_SEQ" ]]; then
        CMD+=(-qmp "unix:$QMPSOCK,server,nowait")
    fi

    set +e
    finalize_qemu_cmd
    _rq_tm_begin shot
    _rq_guard_begin
    "${_RQ_NAMED[@]}" "${CMD[@]}" &
    QEMU_PID=$!
    _rq_tm_watch "$QEMU_PID" "${SERIAL_LOG:-$LOG}"
    _rq_guard_guest "$QEMU_PID"
    # Sample host CPU for the life of this QEMU (same monitor the default branch
    # runs). A short SHOT_WAIT may kill QEMU before the warm-up clears -> no
    # post-warm-up data, so no detection (fail-safe): give the guest enough
    # SHOT_WAIT past the 10-15s warm-up to measure a spike.
    RUN_START_MS=$(now_ms)   # --max-duration budget clock
    cpu_monitor_start "$QEMU_PID"

    # Send one HMP monitor command, and CHECK that it went.
    #
    # socat's exit status used to be discarded here (`>/dev/null 2>&1`, no
    # test), so a send that never reached QEMU was indistinguishable from a
    # delivered keystroke. That is the failure mode that makes a harness bug
    # present as an application bug: input silently missing, with nothing in
    # any log to say so. Retry briefly, then say so loudly.
    mon_cmd() {
        local cmd="$1" tries=0
        while (( tries < 3 )); do
            if printf '%s\n' "$cmd" \
                 | socat -t 2 - "UNIX-CONNECT:$MONSOCK" >/dev/null 2>&1; then
                return 0
            fi
            tries=$(( tries + 1 ))
            sleep 0.2
        done
        echo "[run-qemu] monitor send FAILED after 3 tries: $cmd" >&2
        return 1
    }

    # Same, for QMP. Each socat connection is a fresh session, so capabilities
    # are re-negotiated per call; payload lines are passed as arguments.
    qmp_cmd() {
        local tries=0
        while (( tries < 3 )); do
            if { printf '%s\n' '{"execute":"qmp_capabilities"}'
                 printf '%s\n' "$@"; } \
                 | socat -t 2 - "UNIX-CONNECT:$QMPSOCK" >/dev/null 2>&1; then
                return 0
            fi
            tries=$(( tries + 1 ))
            sleep 0.2
        done
        echo "[run-qemu] QMP send FAILED after 3 tries" >&2
        return 1
    }


    # Pre-screenshot settle.  Decoupled from TIMEOUT so a caller can keep a
    # safe kill-timeout but capture sooner: set SHOT_WAIT to the seconds the
    # guest needs to boot + render (the visual suite tunes this).  Default =
    # the old TIMEOUT-3 behaviour.
    WAIT="${SHOT_WAIT:-$((TIMEOUT - 3))}"
    [[ $WAIT -lt 3 ]] && WAIT=3
    if [[ $WAIT -ge $TIMEOUT ]]; then
        # These two are separate knobs that share one budget, and raising the
        # wait to give a loaded guest more time silently eats the kill margin
        # -- the run dies mid-capture and reports as a timeout, not as a wait
        # that was set too long. Say which knob is wrong instead.
        echo "[run-qemu] WARNING: SHOT_WAIT ($WAIT s) >= --timeout ($TIMEOUT s):" \
             "QEMU will be killed at or before the capture. Raise --timeout." >&2
    fi

    # --sendkey-after REGEX: wait for the GUEST to say it is ready, instead of
    # guessing with a wall clock.
    #
    # This is the fix for keystrokes going missing under host load. Injection
    # used to start at SHOT_WAIT, a fixed timer that does not move when the
    # host slows down -- so a loaded guest that booted slower had its FIRST
    # keys typed at the Shell prompt before the app bound ConIn, and the app
    # saw a truncated sequence. Measured: at SHOT_WAIT=8 under 8 busy loops the
    # app received 9 of 10 keys ('a' lost); at 40, 10 of 10. Same load, same
    # binaries. The keys were never dropped in transit -- they were typed too
    # early, which reads as an application bug and is not one.
    #
    # Gating on a marker the guest prints makes delivery independent of how
    # busy the host is, which is the property worth having. Bounded so a guest
    # that never prints it cannot hang the run; on expiry it types anyway and
    # says why, leaving the old behaviour as the degraded case rather than a
    # silent one.
    if [[ -n "$SENDKEY_AFTER" ]]; then
        _rq_gate_sendkey_after "${SERIAL_LOG:-$LOG}" 0
    else
        sleep "$WAIT"
    fi

    # --sendkey: inject key tokens via the monitor once the app is up, then
    # let it settle/repaint before the dump.  Generous per-key delay (TCG is
    # slow on aarch64) so no keystroke is dropped.
    # Byte offset into the serial log BEFORE any key is typed. --screenshot-after
    # matches only beyond this, so a marker the app printed earlier (a readiness
    # line, a previous interaction) cannot satisfy the gate and let the capture
    # race ahead exactly as it does today.
    _sa_log="${SERIAL_LOG:-$LOG}"
    _sa_offset=$(stat -c %s "$_sa_log" 2>/dev/null || echo 0)

    if [[ -n "$SENDKEY_SEQ" ]]; then
        key_delay=0.4
        [[ "$ARCH" == "AARCH64" ]] && key_delay=1.0
        for key in $SENDKEY_SEQ; do
            mon_cmd "sendkey $key" || true
            sleep "$key_delay"
        done

        # Trailing settle: let the app PROCESS and REPAINT before the dump.
        #
        # This is a wall clock with the same weakness --sendkey-after removed
        # from the front of this block: it does not move when the host slows
        # down. Measured here, the guest finishes RECEIVING the last key ~1.2s
        # before the dump under both spinner and 6-VM load, so delivery is not
        # the exposure -- REPAINT is, and a consumer whose repaint is heavy
        # (a syntax scanner over a style buffer, say) can still be mid-frame.
        #
        # --screenshot-after below is the real answer: gate on the guest.
        # This knob stays for consumers that cannot emit a marker, and the
        # default preserves the historical 1.5s exactly.
        sleep "$(awk "BEGIN{printf \"%.3f\", ${SENDKEY_SETTLE_MS:-1500}/1000}")"
    fi

    # --holdkey "qcode:ms": press a key DOWN, hold it for ms, then release — via
    # QMP input-send-event (HMP `sendkey` can only tap). Holding a key past the
    # firmware's typematic delay makes UsbKbDxe synthesise auto-repeats, which is
    # exactly how a KVM's delayed key-up surfaces as a "bounce" at the shell — so
    # this reproduces that bounce in QEMU. Each socat connection is a fresh QMP
    # session, so capabilities must be re-negotiated on every call.
    if [[ -n "$HOLDKEY_SEQ" ]]; then
        for hk in $HOLDKEY_SEQ; do
            IFS=':' read -r hk_code hk_ms <<<"$hk"
            [[ -z "$hk_ms" ]] && hk_ms=500
            # Validate before use: hk_ms is interpolated into awk, and a bad value
            # would otherwise silently hold for 0 ms (a no-op tap).
            if [[ -z "$hk_code" || ! "$hk_ms" =~ ^[0-9]+$ ]]; then
                echo "[run-qemu] --holdkey: bad spec '$hk' (want QCODE:MS); skipping" >&2
                continue
            fi
            qmp_cmd "{\"execute\":\"input-send-event\",\"arguments\":{\"events\":[{\"type\":\"key\",\"data\":{\"down\":true,\"key\":{\"type\":\"qcode\",\"data\":\"$hk_code\"}}}]}}" || true
            sleep "$(awk "BEGIN{printf \"%.3f\", $hk_ms/1000}")"
            qmp_cmd "{\"execute\":\"input-send-event\",\"arguments\":{\"events\":[{\"type\":\"key\",\"data\":{\"down\":false,\"key\":{\"type\":\"qcode\",\"data\":\"$hk_code\"}}}]}}" || true
        done
        sleep 1.5   # let the reader drain the synthesised repeats before capture
    fi

    # --sendmouse: inject absolute-pointer moves via QMP after any keys.
    # fx,fy are screen fractions in [0,1] → QEMU's abs axis range 0..32767
    # (INPUT_EVENT_ABS_MAX), so the caller needn't know the guest resolution.
    # A trailing ",click" presses+releases the left button at that point.
    if [[ -n "$SENDMOUSE_SEQ" ]]; then
        move_delay=0.4
        [[ "$ARCH" == "AARCH64" ]] && move_delay=1.0
        # A step's events in one QMP session, as each step always went.
        _rq_ise() {
            local a l=()
            for a in "$@"; do l+=("{\"execute\":\"input-send-event\",\"arguments\":$a}"); done
            qmp_cmd "${l[@]}" || true
        }
        _rq_mouse_inject "$move_delay"
    fi

    # --screenshot-after ERE [--screenshot-after-count N]: wait for the guest to
    # say it has finished painting, instead of trusting the trailing settle.
    #
    # Symmetric with --sendkey-after. The failure it prevents is not "the last
    # keystroke was lost" -- no keystroke is lost. It is that `screendump` reads
    # the framebuffer with no synchronisation while the guest is still writing
    # it, so a single capture can be TORN: a consumer measured one frame whose
    # hex pane reflected 2 of 3 keys while its status bar and inspector
    # reflected 0 of 3, disagreeing with each other. No settle VALUE expresses
    # "has stopped writing"; only the guest knows.
    #
    # COUNT exists because paints are CONTINUOUS during typing. An app that
    # repaints after every key emits a "painted" marker at key 1, which lands
    # past _sa_offset and satisfies a first-match gate the instant it is
    # reached -- capturing the very torn frame the gate exists to prevent, and
    # being green by construction. Waiting for the Nth match fixes that without
    # asking the guest to say WHICH paint it just finished.
    #
    # Moving _sa_offset cannot substitute: after the last key races the guest
    # painting inside the trailing key_delay (a paint that already happened is
    # never seen -> timeout + spurious warning every run), and before the last
    # key just matches key N-1. Every positional variant races; an ordinal does
    # not.
    #
    # Counting is done past _sa_offset so this composes with the stale-marker
    # guard rather than replacing it.
    if [[ -n "$SCREENSHOT_AFTER" ]]; then
        _rq_gate_screenshot_after "$_sa_log" "$_sa_offset"
    fi

    for try in 1 2 3; do
        echo "screendump $TMPDIR/screenshot.ppm" | \
            socat -t 2 - "UNIX-CONNECT:$MONSOCK" >/dev/null 2>&1 && break
        sleep 1
    done
    sleep 1
    kill "$QEMU_PID" >/dev/null 2>&1
    wait "$QEMU_PID" >/dev/null 2>&1
    _rq_shot_rc=$?
    _rq_unguard_guest
    _rq_tm_end "$_rq_shot_rc"
    set -e

    # Summarize host CPU (WARN + optional CPU-REPORT). A sustained post-warm-up
    # spike returns CPU_SPIKE_EXIT, surfaced as the run's exit below -- AFTER the
    # PNG is written, and only when a capture/convert error (which outranks it)
    # did not already fail the run.
    cpu_spike_rc=0
    cpu_monitor_finish || cpu_spike_rc=$?
    # The duration budget is the compute-shaped run's gate (see --workload).
    # A spike verdict outranks it only because it is the more specific
    # diagnosis; either way the run fails with its own distinct code.
    if [[ "$cpu_spike_rc" == "0" ]]; then
        duration_summary $(( $(now_ms) - RUN_START_MS )) || cpu_spike_rc=$?
    fi

    if [[ -f "$TMPDIR/screenshot.ppm" ]]; then
        # A capture/convert error outranks a CPU spike.
        _rq_shot_save "$TMPDIR/screenshot.ppm" "$SCREENSHOT" || exit 1
        # The PNG was written; now let a CPU spike fail the run (PNG kept).
        exit "$cpu_spike_rc"
    else
        # Capture failed: keep the historical soft exit (0). Nothing to mask -- the
        # spike is not surfaced when there is no screenshot to accompany it.
        echo "WARNING: screenshot capture failed" >&2
        exit 0
    fi

# Background mode
elif [[ "$BACKGROUND" == "true" ]]; then
    # Wrap with `timeout` so a forgotten/orphaned background QEMU can't
    # camp on hostfwd ports forever. Caller's --timeout governs the
    # upper bound; default falls back to TIMEOUT (15 s base, +10 s
    # AARCH64 — see ARCH adjust above). Without this guard, scripts
    # whose driver dies mid-run (SIGPIPE from a tail filter, manual
    # abort, …) leak QEMU and the next run's hostfwd binding fails
    # silently with "server did not start".
    #
    # What `QEMU_PID=` below actually reports is the `timeout` pid, NOT
    # QEMU's: GNU timeout fork+execs the command, so the guest is a
    # GRANDCHILD of the wrapper subshell, whose own child -- what it
    # records as QEMU_PID -- is `timeout`. The name is historical and callers
    # parse it, so it stays — and it stays a usable handle, because
    # `timeout` forwards signals to its child, so kill/kill -0 on it
    # behave as callers expect. Anything that needs the REAL qemu pid
    # (for /proc sampling, say) must walk one more level down with
    # `pgrep -P "$QEMU_PID"`.
    if [[ -n "$SERIAL_SOCKET" ]]; then
        # Serial as a UNIX socket the host can open to read output AND
        # write input. Drop -nographic (it implies serial=stdio) in
        # favour of an explicit chardev binding.
        #
        # No -no-shutdown here (an earlier version of this comment
        # claimed one, and never passed it): the caller reads the
        # socket LIVE while the guest runs, so there is no post-mortem
        # log to drain and nothing to keep QEMU alive for. Keeping the
        # guest's own Exit fatal is what lets callers use "QEMU is
        # gone" as the end-of-run signal.
        rm -f "$SERIAL_SOCKET"
        # wait=on: block the guest until the caller connects its serial reader,
        # so no early output is lost. Callers launch QEMU here, then connect a
        # socat reader a beat later; with wait=off the guest boots immediately
        # and a fast app can print its ready-marker before the reader attaches
        # (the marker is then dropped and the caller waits forever). The old
        # 5 s Shell startup countdown used to cover that gap by accident; the
        # -delay 0 launcher removed it, exposing the latent race. QEMU is still
        # bounded by the `timeout` wrapper below, so a caller that never connects
        # can't hang past --timeout.
        CMD+=(
            -no-reboot
            -chardev "socket,id=serial0,path=$SERIAL_SOCKET,server=on,wait=on"
            -serial chardev:serial0
            -display none
        )
    else
        CMD+=(-nographic -no-reboot)
    fi
    # A stale socket from an earlier guest would make QEMU's bind fail.
    [[ -n "$MONITOR_SOCKET" ]] && rm -f "$MONITOR_SOCKET"
    [[ -n "$QMP_SOCKET" ]] && rm -f "$QMP_SOCKET"
    finalize_qemu_cmd
    # Serial destination. When the caller asked for --serial-log, write serial
    # DIRECTLY to their path (which they own and which lives OUTSIDE our $TMPDIR)
    # rather than to $LOG-in-$TMPDIR plus a symlink. The self-clean below rm's
    # $TMPDIR the instant the guest exits, so a serial log kept inside it would
    # vanish out from under a caller that reads the transcript AFTER the guest
    # is gone (the common "guest resets/exits on its own, then grep the log"
    # pattern). A caller-owned path survives the cleanup untouched. With no
    # --serial-log the internal $LOG is fine — that caller opted out of a
    # persistent transcript, so losing it on cleanup is expected.
    BG_SERIAL_DEST="${SERIAL_LOG:-$LOG}"
    # Pre-create the destination so we fail LOUD, before launch, if the caller's
    # --serial-log path isn't writable (e.g. a missing parent dir). Otherwise the
    # subshell's `> "$BG_SERIAL_DEST"` open would fail, `|| :` would swallow it,
    # qemu would never start, and we'd report a dead subshell PID as if it were a
    # live guest. ($LOG lives in $TMPDIR, which always exists, so the no-serial-log
    # case can't trip this.)
    if ! { : > "$BG_SERIAL_DEST"; } 2>/dev/null; then   # grouped: a failing > is reported before a trailing 2> applies
        echo "ERROR: cannot write --serial-log '$BG_SERIAL_DEST' (missing dir?)" >&2
        exit 1
    fi
    # Self-clean the state dir when the guest exits (stop, crash, or the timeout
    # wrapper firing). --background returns immediately so it can't use an EXIT
    # trap (the disk/serial must outlive THIS script), but the detached subshell
    # can rm $TMPDIR once qemu is gone — tying cleanup to the guest's real
    # lifetime. Without this, every --background run orphaned its ~40 MB
    # /dev/shm/axl-qemu.* dir forever.
    #
    # The `rm` belongs to a TRAP, not to a trailing command. As a trailing
    # command it was the last statement of a killable subshell: signal the
    # subshell (the exact case a `timeout`-wrapped caller produces on expiry)
    # and the guest was still reaped correctly by the watchdog below — orphans
    # do not die with their parent — but the `rm` never ran, leaking ~42 MB
    # with nothing left holding it. The trap covers the signalled paths as well
    # as the normal one, mirroring the foreground branch's own trap above.
    # Cleanup is NOT pulled earlier by this: bash defers a trap until the
    # running foreground command returns, so the `rm` still happens after
    # `timeout` (and therefore the guest) is done, never under a live guest.
    # `|| :` so timeout's non-zero exit (124 on expiry, or the guest's own exit
    # code) doesn't abort the subshell under `set -e` before the trap runs.
    # The `>/dev/null 2>&1` on the SUBSHELL (not just the inner qemu) is
    # load-bearing: the inner `> "$BG_SERIAL_DEST"` only redirects the
    # timeout+qemu command, so without this the detached subshell would inherit
    # run-qemu's own stdout and stderr and hold them open for the whole guest
    # lifetime. A caller that captures our output via command substitution
    # (out=$(run-qemu … --background …)) then blocks forever — the $() never
    # sees EOF until the guest dies. The QEMU_PID=/SERIAL_LOG=/TMPDIR= lines
    # below are echoed after this on run-qemu's real stdout, so they still reach
    # the caller.
    # Tie the guest's life to its watchdog with PR_SET_PDEATHSIG. Killing the
    # cleanup-owner subshell leaves an orphaned `timeout` that still fires, so
    # the guest is bounded — but SIGKILL the watchdog too and nothing bounds it
    # at all: it survives at ppid 1 forever, and because it carries its state
    # dir in argv, the stale-dir sweeper above (which skips any dir a live
    # process references) can never collect that dir either. The leak protects
    # itself. PR_SET_PDEATHSIG survives the execve into QEMU, so however
    # `timeout` dies the kernel takes the guest with it, and the sweeper gets
    # its shot. This does NOT shorten a normal --background guest: the death
    # signal is tied to `timeout`, which lives the guest's whole lifetime, not
    # to run-qemu.sh (which exits immediately by design).
    #
    # axl_pdeath_init (axl-common.sh) probes setpriv. No setpriv, or no
    # --pdeathsig support: the plain invocation, which is still bounded by
    # `timeout` in every case except a SIGKILLed watchdog.
    axl_pdeath_init
    # Its TIMING line is this subshell's too: it alone sees the guest end. A
    # signal to it prints rc=unfinished from the trap (once: _rq_tm_end clears
    # its stamp). The boot watcher is started BELOW, by this script, and never
    # from in here: QEMU_PID was once found as this subshell's child (`pgrep
    # -P | head -1`), and a watcher forked first was found instead -- callers
    # then killed the watcher and left the guest running. (The subshell now
    # records its `timeout` itself, in .watchdog-pid.)
    # THE OWNER GUARDS THE GUEST UNTIL THE HANDOVER. Until the caller has the
    # QEMU_PID= line it cannot know the guest exists, so if this script is gone
    # before printing it -- killed by a signal, by SIGKILL, or mid-way through
    # its own EXIT trap, which a group TERM was measured to do (3 runs in 10 at
    # one timing, cause never pinned down) -- the guest must go with it. A guard
    # in THIS script's traps cannot promise that; the owner subshell outlives
    # the script by design, so it is the one that watches: until
    # $TMPDIR/.handover exists it polls this script's pid and TERMs the guest's
    # `timeout` when the script is gone, and a signal to the owner itself ends
    # the guest. After the handover the caller owns the guest, and a signal to
    # the owner only marks the cleanup for when the guest ends (it must not
    # pull the disk from under a live guest -- bg-leak shape A).
    #
    # The 100 ms tick is `read -t` on a FIFO made here, BEFORE the fork: the
    # owner forks nothing but `timeout`, so a QEMU_PID that falls back to the
    # owner (no record, below) still leads qemu_real_pid to the watchdog -- a
    # `sleep` found instead once made callers kill the wrong process. Every
    # command that can fail is guarded:
    # this subshell inherits set -e, and a read that times out "fails".
    _rq_launcher_mark || exit 1
    mkfifo "$TMPDIR/.owner-tick"
    ( _rq_t=""; _rq_sig=""; _rq_doom=""; _rq_doom_n=0
      _rq_handed() { [[ -e "$TMPDIR/.handover" ]]; }
      # A signal before the handover dooms the guest: TERMed now, and again
      # each tick until it is gone (the loop below), whatever happens to the
      # handover meanwhile -- one TERM can be lost (the fork's pre-exec span
      # runs this trap in the child, see axl_trap_exit below).
      _rq_owner_signal() {
          _rq_sig="$1"
          _rq_handed || _rq_doom=1
          if [[ -n "$_rq_t" && -n "$_rq_doom" ]]; then kill -TERM "$_rq_t" 2>/dev/null || true; fi
      }
      trap '_rq_owner_signal INT' INT
      trap '_rq_owner_signal TERM' TERM
      trap '_rq_owner_signal HUP' HUP
      # Its own guard (axl_trap_exit): the `timeout` it forks below holds
      # this trap until it execs, and a TERM in that window ran it there.
      axl_trap_exit '_rq_tm_end unfinished; rm -rf "$TMPDIR"'
      exec {_rq_tick}<> "$TMPDIR/.owner-tick"
      _rq_tm_begin bg
      # A test's hook: the guest's fork held back, as a loaded host holds it.
      # A read that times out on the tick, not `sleep`: no fork before it.
      if [[ -n "${AXL_RQ_TEST_GUEST_FORK_DELAY:-}" ]]; then
          read -r -t "$AXL_RQ_TEST_GUEST_FORK_DELAY" -u "$_rq_tick" _ 2>/dev/null || true
      fi
      # {_rq_tick}<&-: the tick's fd is the owner's alone -- bash does not
      # close it on exec, and QEMU would hold the FIFO for its whole life.
      timeout "$TIMEOUT" ${AXL_PDEATH[@]+"${AXL_PDEATH[@]}"} "${_RQ_NAMED[@]}" "${CMD[@]}" > "$BG_SERIAL_DEST" 2>&1 < /dev/null {_rq_tick}<&- &
      _rq_t=$!
      # The launcher's QEMU_PID=, recorded as it is forked: a guest that
      # dies at its start is reaped here at once, and a `pgrep -P` of this
      # subshell polled at 0.2 s missed one that lived between two looks --
      # QEMU_PID= then named this subshell, alive until the handover.
      { printf '%s\n' "$_rq_t" > "$TMPDIR/.watchdog-pid"; } 2>/dev/null || true
      # A signal that landed before $_rq_t was known.
      if [[ -n "$_rq_doom" ]]; then kill -TERM "$_rq_t" 2>/dev/null || true; fi
      while kill -0 "$_rq_t" 2>/dev/null; do
          if [[ -n "$_rq_doom" ]]; then
              # TERM again each tick; after 5 s, KILL its process group
              # (`timeout` leads one, QEMU in it: a KILL of `timeout` alone
              # would orphan QEMU).
              _rq_doom_n=$(( _rq_doom_n + 1 ))
              if (( _rq_doom_n > 50 )); then
                  kill -KILL -- "-$_rq_t" 2>/dev/null || kill -KILL "$_rq_t" 2>/dev/null || true
              else
                  kill -TERM "$_rq_t" 2>/dev/null || true
              fi
              read -r -t 0.1 -u "$_rq_tick" _ 2>/dev/null || true
          elif _rq_handed; then
              wait "$_rq_t" 2>/dev/null || true    # a trapped signal returns it early
          else
              # The marker is RE-CHECKED after the launcher is seen gone: it
              # is written before the launcher can exit, so a launcher that
              # handed over and exited between the two tests is not mistaken
              # for one that died before handing over.
              # Gone, it dooms the guest as a signal does (the branch above,
              # from the next tick: TERMs, then a KILL).
              if _rq_launcher_gone && ! _rq_handed; then
                  _rq_doom=1
                  kill -TERM "$_rq_t" 2>/dev/null || true
              fi
              read -r -t 0.1 -u "$_rq_tick" _ 2>/dev/null || true
          fi
      done
      _rq_bg_rc=0
      wait "$_rq_t" 2>/dev/null || _rq_bg_rc=$?
      # The TIMING line now, BEFORE the wait below: the run ended when its
      # guest did. A guest that died before the handover has a launcher
      # about to exit, and its caller then collects AXL_TEST_TIMING_LOG.
      # Writing the line here NARROWS that race, it does not close it: the
      # launcher can still exit between the guest's death and this line.
      # _rq_tm_end stops the boot watcher only if the launcher has recorded
      # one in .timing.wpid, which it does after it has read .watchdog-pid --
      # so a fork here (the stop's sleep) cannot be taken for QEMU by a
      # fallback look for this subshell's child. A watcher recorded after
      # this line is stopped after the wait below. A signalled owner keeps
      # rc=unfinished, from its trap.
      [[ -n "$_rq_sig" ]] || _rq_tm_end "$_rq_bg_rc"
      # The dir is the launcher's until the handover: a guest that ends
      # before it (a refused hostfwd, a crash at start) must not have the
      # dir removed under a launcher still reading its serial log and
      # writing the marker. Bounded by the launcher: it hands over or exits.
      until _rq_handed || _rq_launcher_gone; do
          read -r -t 0.1 -u "$_rq_tick" _ 2>/dev/null || true
      done
      # A boot watcher the launcher started after the line above (it writes
      # into this dir): stopped before the dir goes -- not the one the line
      # above already stopped, whose pid .timing.wpid still names.
      _rq_tm_unwatch
      if [[ -n "$_rq_sig" ]]; then exit $(( 128 + $(kill -l "$_rq_sig") )); fi
      exit 0 ) >/dev/null 2>&1 &
    WRAPPER_PID=$!
    # The dir is the owner's to remove now, and only the owner's: this script
    # must not remove it under the guest, and the owner removes it only once
    # the guest is gone AND this script has handed over or exited (it still
    # reads the serial log and writes the marker until then). Its virtiofsd
    # stays this script's to end until the QEMU_PID= line.
    if [[ -n "$kill_args" ]]; then
        axl_trap_exit 'kill '"$kill_args"' 2>/dev/null'
    else
        trap - EXIT
    fi
    # The guest's `timeout`, as the owner records it (above) -- waited for
    # while the owner lives, bounded by 10 s: a loaded host can hold the
    # owner's fork past any fixed look for it.
    QEMU_PID=""
    for (( _rq_k = 0; _rq_k < 200; _rq_k++ )); do
        { read -r QEMU_PID < "$TMPDIR/.watchdog-pid"; } 2>/dev/null || true
        [[ "$QEMU_PID" =~ ^[1-9][0-9]*$ ]] && break
        QEMU_PID=""
        # Gone, it wrote all it ever will: one more read decides.
        if axl_pid_gone "$WRAPPER_PID"; then
            { read -r QEMU_PID < "$TMPDIR/.watchdog-pid"; } 2>/dev/null || true
            [[ "$QEMU_PID" =~ ^[1-9][0-9]*$ ]] || QEMU_PID=""
            break
        fi
        sleep 0.05
    done
    # The boot reading, for the subshell's line (it reads $TMPDIR/.timing.boot).
    # Disowned, output to /dev/null, ends with the watchdog: it outlives this
    # script without holding a caller's $(...) open. No file on a serial
    # SOCKET, so no reading there.
    [[ -n "$SERIAL_SOCKET" ]] || _rq_tm_watch "$WRAPPER_PID" "$BG_SERIAL_DEST"
    if [[ -z "$QEMU_PID" ]]; then
        # Fall back to the wrapper PID. `kill $WRAPPER_PID` won't
        # propagate to a still-execing `timeout`+QEMU pair (they'd
        # be reparented to init and run until the timeout fires),
        # so this is a best-effort handle for the caller — the
        # `timeout SECS` watchdog above is the actual guarantee
        # that QEMU goes away. Reached only when the owner died before
        # its record, or wrote none within the 10 s.
        QEMU_PID=$WRAPPER_PID
    fi
    # No CPU monitor here: --background returns with QEMU still running (the caller
    # owns its lifecycle), so there is no synchronous point to wait the sampler,
    # summarize, or fail the run on a spike. A caller that wants CPU data in
    # background mode should sample the emitted QEMU_PID itself.

    # No symlink needed: with --serial-log, qemu already writes serial straight
    # to the caller's path (BG_SERIAL_DEST above); without it there is nothing to
    # link. The old `ln -sf "$LOG" "$SERIAL_LOG"` pointed the caller's path into
    # $TMPDIR, which the self-clean then deleted the moment the guest exited.

    # A refused -netdev is fatal to QEMU and lands in the serial log within
    # milliseconds. Catch it here rather than returning a QEMU_PID for a
    # process that is already dead and letting the caller time out waiting
    # for a guest that never had a network. Not waited for at all when the
    # guest forwards nothing (--hostfwd, or a --qemu-arg naming one).
    axl_hostfwd_wait "$QEMU_PID" "$BG_SERIAL_DEST" "${CMD[@]}"
    axl_report_hostfwd_failure "$BG_SERIAL_DEST" "run-qemu.sh --background" || exit 1

    # THE HANDOVER: from here the caller owns the guest. Marked before the first
    # line, so a caller that has read QEMU_PID= never sees the owner kill it.
    # A guest that already exited during startup left $TMPDIR in place for
    # this: its owner waits for the marker (or this script's end) before it
    # removes the dir, and the lines below still report the run as they
    # always did. (Guarded all the same: a write must never end the run.)
    _rq_test_handover_hold "$TMPDIR"
    { : > "$TMPDIR/.handover"; } 2>/dev/null || true
    trap - EXIT        # virtiofsd, too, is the caller's from here
    echo "QEMU_PID=$QEMU_PID"
    # The QEMU process itself, for a caller that samples its CPU: QEMU_PID is
    # its `timeout` wrapper (above). A pooled run prints the leased guest's.
    _rq_gpid=$(qemu_real_pid "$QEMU_PID" 2>/dev/null) || true
    [[ -n "$_rq_gpid" ]] && echo "GUEST_QEMU_PID=$_rq_gpid"
    echo "SERIAL_LOG=$BG_SERIAL_DEST"
    for _hf in "${HOSTFWD_CHOSEN[@]}"; do
        echo "$_hf"
    done
    [[ -n "$SERIAL_SOCKET" ]] && echo "SERIAL_SOCKET=$SERIAL_SOCKET"
    [[ -n "$MONITOR_SOCKET" ]] && echo "MONITOR_SOCKET=$MONITOR_SOCKET"
    [[ -n "$QMP_SOCKET" ]] && echo "QMP_SOCKET=$QMP_SOCKET"
    [[ -n "$VIRTIOFSD_PID" ]] && echo "VIRTIOFSD_PID=$VIRTIOFSD_PID"
    [[ -n "$SWTPM_PID" ]] && echo "SWTPM_PID=$SWTPM_PID"
    # The directory the guest's fs1: is (a pooled run's is the lease's mount).
    [[ -n "$MOUNT_DIR" ]] && echo "MOUNT_DIR=$MOUNT_DIR"
    [[ -n "$FW_DEBUG_LOG" ]] && echo "FIRMWARE_DEBUG_LOG=$FW_DEBUG_LOG"
    echo "TMPDIR=$TMPDIR"
    # The binary as found -- not /proc/<pid>/exe, which resolves a symlink (a
    # qemu-system-* linked to qemu-kvm): the pool cold-starts the recorded
    # argv with this, whose argv[0] is the guest's name, not a path.
    echo "QEMU_BIN=$QEMU_BIN"
    # TMPDIR is self-cleaned by the detached subshell above when the guest exits
    # (see the launch site), so the caller only needs to kill QEMU (and
    # virtiofsd, when --mount was used). TMPDIR is still reported for callers
    # that read it while the guest runs.

# Normal foreground mode
else
    CMD+=(-nographic -no-reboot)
    # </dev/null detaches the caller's TTY from QEMU's stdio. With
    # -nographic QEMU multiplexes serial+monitor over stdio; if a real
    # TTY is on stdin (typical interactive ssh), QEMU picks up phantom
    # input and exits before producing a single byte of serial output.
    # The empty-log diagnostic below catches future surprises.
    #
    # Run QEMU under a wrapper subshell so we can grab its PID for the
    # CPU sampler. `timeout` reparents the command, but the QEMU
    # process is still a child of the subshell. After a brief settle
    # delay (QEMU is up within ~100 ms typical, give it 1 s with
    # backoff for slow hosts), pgrep -P finds it.
    finalize_qemu_cmd
    _rq_tm_begin fg
    # `timeout` runs QEMU in a process group of its own, so neither a caller's
    # group signal nor a kill of this script reaches it: without the guard a
    # killed run-qemu.sh left its guest running to --timeout, on a deleted
    # disk. WRAPPER_PID is the `timeout` itself (the subshell execs it), and
    # it forwards the TERM to QEMU.
    # The `timeout` is the backstop; with a sentinel staged the limits that
    # normally act are _rq_phase_watch's (see its block): --boot-timeout to
    # the sentinel, then --timeout from it.
    _rq_guard_begin
    axl_timing_now _rq_launch_us   # the watcher's clock and _rq_signal_diag's
    ( timeout "$(_rq_phase_cap)" "${_RQ_NAMED[@]}" "${CMD[@]}" > "$LOG" 2>&1 < /dev/null ) &
    WRAPPER_PID=$!
    _rq_tm_watch "$WRAPPER_PID" "$LOG"
    _rq_phase_watch "$WRAPPER_PID" "$LOG"
    _rq_guard_guest "$WRAPPER_PID"
    QPID=""
    if [[ "$CPU_WARN" == "true" || "$CPU_REPORT" == "true" ]]; then
        QPID=$(qemu_child_pid "$WRAPPER_PID")
    fi
    RUN_START_MS=$(now_ms)   # --max-duration budget clock
    cpu_monitor_start "$QPID"
    _rq_fg_rc=0
    wait "$WRAPPER_PID" 2>/dev/null || _rq_fg_rc=$?
    _rq_unguard_guest
    _rq_phase_unwatch
    _rq_tm_end "$_rq_fg_rc"
    _rq_expired=$(cat "$TMPDIR/.phase-expired" 2>/dev/null) || _rq_expired=""

    CLEAN="$TMPDIR/clean.log"
    _rq_clean_log "$LOG" "$CLEAN"

    # --serial-log saves the cleaned transcript by default (matches
    # what the user sees on stdout). --serial-log-raw is the explicit
    # escape hatch for firmware-level debugging.
    if [[ -n "$SERIAL_LOG" ]]; then
        cp "$CLEAN" "$SERIAL_LOG"
    fi
    if [[ -n "$SERIAL_LOG_RAW" ]]; then
        cp "$LOG" "$SERIAL_LOG_RAW"
    fi

    # A hostfwd that could not bind makes QEMU refuse the whole -netdev and
    # exit. The log is NOT empty in that case (it holds QEMU's error), so the
    # guard below does not fire; and the non-raw output filter below slices
    # only the region between "to continue." and "Reset with", which drops a
    # startup error entirely — the run then exited 0 with no output at all.
    # Diagnose it before either of those get a chance to hide it.
    axl_report_hostfwd_failure "$LOG" "run-qemu.sh" || exit 1

    # If QEMU produced absolutely nothing, surface the failure
    # explicitly. Most common cause: stdin is a TTY and QEMU's
    # -nographic stdio multiplexer ate the boot — but we already
    # </dev/null above, so this catches new failure modes (KVM
    # access denied, missing firmware, vars-file collision, etc.).
    if [[ ! -s "$LOG" ]]; then
        [[ "$_rq_expired" != boot ]] ||
            echo "[run-qemu] ERROR: killed at --boot-timeout ${BOOT_TIMEOUT}s with nothing on its console" >&2
        cat <<EOF >&2
ERROR: QEMU produced no serial output (0 bytes).

  Disk image:    $DISK_FILE ($(stat -c%s "$DISK_FILE" 2>/dev/null || echo "?") bytes)
  QEMU binary:   $QEMU_BIN
  Architecture:  $ARCH

Likely causes:
  - /dev/kvm not accessible (try: ls -l /dev/kvm; id)
  - Firmware vars file in use by another QEMU process (try: pgrep -fa qemu)
  - Disk image build failed silently (rerun with bash -x)
  - QEMU build broken (try: $QEMU_BIN --version)
EOF
        if [[ -s "$FW_DEBUG_LOG" ]]; then
            echo "The firmware's debug log ($FW_DEBUG_LOG) ends:" >&2
            tail -n 20 "$FW_DEBUG_LOG" | tr -d '\r' | sed 's/^/  /' >&2
        fi
        exit 1
    fi

    # How far the console got decides what a missing sentinel means. The
    # staged startup.nsh echoes the sentinel BEFORE the app line, so it can
    # only be missing when the Shell never ran startup.nsh at all -- never for
    # an app-level failure. Read from the console itself, not from which bound
    # fired: a sentinel the watcher had not read yet is still a sentinel.
    _rq_reached=""
    [[ "$SENTINEL_STAGED" != true ]] ||
        _rq_reached=$(axl_console_reached "$CLEAN" "$APP_OUTPUT_SENTINEL" "$AXL_TIMING_BOOT_MARK" "$AXL_SHELL_BANNER_OLD" "$_RQ_LAUNCH_MARK")

    # Shell-launcher self-healing: the boot loader STARTED (BdsDxe said so)
    # and the Shell banner never followed -- the reported launcher fault (the
    # guest loads BOOTX64.EFI and never chains to the Shell; the watcher ends
    # it once the banner is overdue). Record it against this firmware and redo
    # the whole run without the launcher. A boot that never reached the loader
    # (a slow or hung firmware) is NOT the launcher's fault, and writes no memo
    # -- a slow but healthy boot must never mark a good launcher bad.
    #
    # Deliberately AFTER the two guards above: a hostfwd bind failure or a
    # zero-byte log is a broken environment, and must report its own error
    # instead of being retried into a second identical failure.
    #
    # Re-running the whole script rather than retrying in place: staging happens
    # ~1250 lines above, so this is both the smaller change and the more
    # faithful one — the second attempt is a genuine launcher-less run, not a
    # partially rewound one. AXL_SHELL_LAUNCHER=1 opts out: forced-on means a
    # launcher failure must stay loud. The guard var caps this at a single retry.
    #
    # CALL + exit, deliberately NOT exec: exec replaces this process, so neither
    # the EXIT trap nor the INT/TERM traps ever fire — leaking $TMPDIR (disk
    # image + logs) and, under --mount, ORPHANING virtiofsd, which keeps holding
    # the shared directory with an unlinked socket. Keeping this process alive
    # as the parent keeps that cleanup exactly where it already works, instead
    # of duplicating the trap's knowledge of what needs killing.
    #
    # The memo is written BEFORE the retry on purpose: a caller who wrapped this
    # script in a `timeout` sized for a single boot will see the retry killed,
    # but the verdict survives, so their next run takes the direct path and
    # succeeds. Recording after the retry would lose that.
    if [[ "$_rq_reached" == "$_RQ_LAUNCH_MARK" ]] && _rq_launcher_heals; then
        shell_launcher_memo_record "$ARCH" "$SHELL_LAUNCHER_PATH"
        echo "[run-qemu] shell launcher did not reach the Shell on this firmware;" >&2
        echo "[run-qemu] retrying with a direct Shell boot (recorded, so later runs skip it)." >&2
        export AXL_SHELL_LAUNCHER=0
        export AXL_SHELL_LAUNCHER_RETRIED=1
        # A bare $0 (invoked as `bash run-qemu.sh` from its own directory) would
        # PATH-search as a command and die 127. `source $(dirname $0)/...` above
        # resolves relative to the cwd, so match that.
        _self="$0"
        [[ "$_self" == */* ]] || _self="./$_self"
        # This run's swtpm goes first: the retry starts its own, and on a
        # --tpm-state DIR a second swtpm cannot take the lock this one holds.
        if [[ -n "$SWTPM_PID" ]]; then
            kill "$SWTPM_PID" 2> /dev/null || true
            wait "$SWTPM_PID" 2> /dev/null || true
        fi
        "$_self" "${ORIG_ARGV[@]}"
        exit $?
    fi

    # A guest that never ran its startup script is a failed run (exit 1, the
    # guest-failure code), never the empty-output exit 0 of a script cut off
    # by --timeout: nothing of the caller's ran. Said only here, AFTER the
    # retry above -- a healed run carries no ERROR line. The console's tail
    # says how far the boot got.
    if [[ "$SENTINEL_STAGED" == true && "$_rq_reached" != "$APP_OUTPUT_SENTINEL" ]]; then
        axl_guest_boot_failure run-qemu "$CLEAN" "$_rq_expired" "$BOOT_TIMEOUT" --boot-timeout
        _rq_print_fw_debug "$FW_DEBUG_LOG" "$CLEAN"
        exit 1
    fi

    _rq_print_output "$CLEAN"
    _rq_print_fw_debug "$FW_DEBUG_LOG" "$CLEAN"

    # CPU-spike summary + optional CPU-REPORT. Runs after the serial output so a
    # WARN is the last thing the user sees. A sustained post-warm-up spike exits
    # CPU_SPIKE_EXIT -- but only here, AFTER the empty-log guest-failure check above
    # (exit 1) has taken precedence.
    cpu_spike_rc=0
    cpu_monitor_finish || cpu_spike_rc=$?
    # The duration budget is the compute-shaped run's gate (see --workload).
    # A spike verdict outranks it only because it is the more specific
    # diagnosis; either way the run fails with its own distinct code.
    if [[ "$cpu_spike_rc" == "0" ]]; then
        duration_summary $(( $(now_ms) - RUN_START_MS )) || cpu_spike_rc=$?
    fi
    exit "$cpu_spike_rc"
fi
