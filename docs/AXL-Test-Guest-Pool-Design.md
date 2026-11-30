# AXL-Test-Guest-Pool-Design — resident UEFI guests instead of a boot per test

**Status: the pool is axlvmpool since the P7 cutover, 2026-11-27** ("The
cutover", the last section). The Python service this document designed and
built (`test/pool/axlpool`, SHIPPED 2026-11-09, proposed 2026-11-03) is
deleted; its successor, **axlvmpool** -- a Rust rebuild in the sibling repo
`qemu-pool` (`docs/DESIGN.md` there) -- serves the same wire, the same
classes file and the same agent, and passed the P6 parity sign-off. Operate
it with its own CLI (`axlvmpool status | ps | top | settle | stop | kill`,
`systemctl --user ... axlvmpool.socket`; `axlvmpool setup` prepares a host
and `axlvmpool units` writes the systemd user units). The
integration suite, the pytest tests and verify's unit selection lease from
it, and a test that declares no `guest=` class, or whose machine no class
gives, still boots. The sections below record the design in the order it was
measured and built: where they name `axlpool`, its modules or its CLI, they
describe the retired service; the mechanisms carried over to axlvmpool as
its own design records. Goal stated by Mike
2026-11-03: cut the integration suite's **wall-clock time**; the number of QEMU
instances spun up per run is the pain. Sequenced with the CTest port
(`AXL-Build-System-Design.md` slice 5a), which is the layer that hands a test
its guest.

## 1. Where the time goes today

Two profiled, UNCACHED runs on 2026-11-03 (`AXL_TEST_PROFILE`,
`lib/profile-report.py`), 10 workers, the box otherwise idle:

| | X64 | AARCH64 |
|---|--:|--:|
| wall clock | **1,009 s** | **754 s** |
| test work (sum of test durations) | 9,262 s | 6,740 s |
| packing | 9x | 9x |
| guest boots recorded | 304 | 138 |
| tests recording no boot | 82 | (see below) |

Packing is 9x on 10 workers, so **wall clock is total work / workers** -- a
saving has to come out of the work. The boot count is a FLOOR: 82 X64 tests
record no boot, and while many are host-only, the `sshd` suites boot by a path
the instrumentation does not see (§12.11.1 of `AXL-CI-Release-Speed-Design.md`
has the same gap).

## 2. What a resident guest measures (spike, 2026-11-03)

`run-qemu.sh --background` with serial and QMP on UNIX sockets and a host
directory over virtio-fs, driven by `qemu.qmp` (QEMU's own Python QMP library)
and `pexpect`. Three runs per arch on a quiet box; the runs agree to a few
milliseconds. QEMU 10.0.0, virtiofsd 1.13.3.

| | X64 (KVM) | AARCH64 (TCG) |
|---|--:|--:|
| fresh launch to Shell prompt (`run-qemu.sh` included) | **4.5 s** | **8.9 s** |
| of which `run-qemu.sh` before QEMU starts (bash) | 1.1 s | ~1.1 s |
| QMP `system_reset` to prompt | 0.80 s | 5.6 s |
| QMP `snapshot-save` at the prompt | 0.20 s | 0.21 s |
| **QMP `snapshot-load`** | **0.065 s** | **0.089 s** |
| idle guest at the prompt, host CPU | 0.01 cores | 0.007 cores |
| typed command over serial (`echo hi` + status echo) | 336 ms | 336 ms |
| each further typed character | ~10 ms | ~10 ms |
| typed command over the guest's `sshd` | 604 ms | -- |
| **mailbox command over virtio-fs** (stand-in agent) | **23 ms** | **19 ms** |
| `ssh` connect / reconnect after `snapshot-load` | 0.20 / 0.18 s | -- |
| SFTP put, 5 images, 392 KB | 0.45 s | -- |

Facts the design rests on, each observed, not inferred:

- **`snapshot-load` reverts guest state** (a Shell variable set after the save
  is gone after the load) and the guest answers 20-35 ms later.
- **virtio-fs survives it**, and sees host changes made after the load. QEMU
  refuses internal snapshots with a raw writable disk, so the VM state goes to
  a dedicated qcow2 node (`-blockdev ...,node-name=vmstate`) and
  `snapshot-save`/`snapshot-load` name only that node; the raw FAT disk and the
  vars pflash are left out, which is safe because nothing writes them after
  the save.
- **virtio-fs is live**: a file changed on the host is read changed by the
  running guest, and a newly copied `.efi` runs, with no remount.
- **Typing is the slow channel, on both transports.** The cost is per
  character and identical on both arches -- the firmware's console input
  path, not the CPU. `sshd` is slower still: its input lands in the same
  console the Shell polls, plus a mirror repaint.
- **Idle guests are free.** A pool of parked guests does not hold cores.

### 2.1 Whole commands over TCP: a REST agent (spike, 2026-11-03)

A Shell application (`AxlHttpServer`, run in the foreground) taking `POST
/exec` with a whole command line, running it through
`EFI_SHELL_PROTOCOL.Execute`, and answering with the command's status and its
output (captured through an ASCII redirect). The guest has a virtio-net NIC
with a slirp hostfwd; one line is typed to start the agent and nothing after.
Two runs per arch, agreeing:

| | X64 | AARCH64 |
|---|--:|--:|
| prompt to agent serving (network bring-up) | 4.2 s, once per snapshot | 4.2 s |
| `GET /ping`, keep-alive / new connection | 10 / 30 ms | 0.3 / 1.0 ms |
| `echo hi`, output captured | 40 ms | 60 ms |
| the same with 60 more characters | 40 ms | 61 ms |
| an app run off the virtio-fs share | 47-54 ms | 99 ms |
| first command after `snapshot-load` | 73-79 ms, state reverted | 100-121 ms |

- **Exit status is real**: `ls fs99:` answers `0x800000000000000E`
  (EFI_NOT_FOUND), the next command `0x0`.
- **`Execute()` does not set `%lasterror%`** -- measured: a following command
  reads `0x0` after a failure. Typed at the prompt it is set (`0xE`). So the
  status has to come from `Execute`'s own `StatusCode` out-parameter, which
  **`axl_shell_execute()` passes as NULL**: the public API cannot report a
  command's status today. The spike called `Execute` directly
  (`--allow-uefi`); the real agent needs that gap closed in AXL, test-first.
- **X64's network path is quantized at 10 ms** (every ping is 0.2, 10 or
  20 ms); aa64 answers in 0.3 ms. Something on the KVM path waits for a
  10 ms tick -- worth finding on its own, since every AXL server on x64 pays
  it.

### 2.2 Where the REST agent's time went, and what removes it

**The 10 ms quantum is the guest's, and it is a pair of timers.** A capture
at the guest NIC (QEMU `filter-dump`) shows each request reach the guest and
the guest's ACK leave WITH the reply ~9.7-10 ms (sometimes 19.6 ms) later:
the packet sits unprocessed. UEFI has no NIC interrupts, so a halted CPU runs
nothing until the firmware's timer tick (10 ms by default), and MNP collects
received packets on its own 10 ms timer unless something calls `Poll()`.
e1000 behaves the same as virtio-net, so it is not the NIC driver.

Each lever alone does nothing visible; both together do (X64):

| agent setting | ping keep-alive / new conn. | idle CPU |
|---|--:|--:|
| default | 10 / 30 ms | 0.013 cores |
| `tcp4->Poll()` every 1 ms (a loop timer) | 10 / 10 ms | 0.015 |
| **+ firmware tick 1 ms** (`EFI_TIMER_ARCH_PROTOCOL.SetTimerPeriod`) | **1.0 / 1.1 ms** | 0.11 |

aa64 with both: 0.9 ms, 0.075 cores. **The fast tick costs ~0.1 core per
guest even idle**, so the shape is ADAPTIVE -- raise the tick and poll for a
short window after network activity, drop back to 10 ms when idle -- which is
Windows' `timeBeginPeriod`/`timeEndPeriod` pattern (raise the system timer
resolution only while someone needs it) applied per request, and Linux's
`busy_poll` for the polling half. The tick is firmware-global, so whoever
raises it must restore it on every exit path. Every AXL network server on x64
(sshd, webfs, SoftBMC) pays the 10 ms per round trip today, so this is an
AxlLoop/AxlNet feature, not a harness one.

**The rest of an exec is `EFI_SHELL_PROTOCOL.Execute()` itself**, timed in
the guest:

| per call, in the guest | X64 | AARCH64 |
|---|--:|--:|
| `Execute("echo b")` | 25 ms | 61 ms |
| `Execute("<app> -h")` | 57 ms | 102 ms |
| **`axl_image_run(<app>, "-h")`** | **4.0 ms** | **18 ms** |

`Execute` costs ~25 ms before the command does anything -- consistent with
EDK2 starting a new Shell instance per call. Loading the image directly skips
it. The nesting itself turned out to be optional, and the agent's answer is
a Shell started `-nonest` (§2.3), where `Execute` costs 0.14 ms (X64) before
the command runs.

**With both fixes the REST agent is as fast as the mailbox or faster** --
~5 ms per app on X64 (1 ms network + 4 ms image), ~19 ms on aa64 -- and it is
the one transport that also reaches **real hardware**: a lab machine with a
NIC and no virtio-fs runs the same agent and is driven the same way. It is
the pool's transport (§3); the mailbox stays as a fallback for a guest with
no NIC.

### 2.3 One verb: what the Shell does to a line, measured (2026-11-03)

The agent takes ONE command line and loads the image directly only when that
cannot change the result. What "cannot change" means was measured, not read:
`argv-dump.efi` records the argv it receives, and the same line ran through
`Execute()` and as `axl_image_run(path, <whole line>)`. **X64 and AARCH64
gave identical results.**

`LoadOptions` must be the WHOLE line, image path first: AXL's argv parser
(`_tokenize_load_options`, `src/posix/axl-app.c`) takes argv[0] from it, as
the Shell's own `LoadOptions` copy does. Given only the arguments, the app
lost its first one to argv[0].

| line (after the image path) | Shell argv | direct-load argv |
|---|---|---|
| `a b c`, `a   b`, `-f=x "y z"`, `"a b" c`, `café` | same | same |
| `FS1:\*.txt` | literal (EDK2 does not expand for apps) | literal |
| `%path%` | expanded | literal `%path%` |
| `a # comment` | `[a]` | `[a] [#] [comment]` |
| `a^ b` | `[a b]` | `[a^] [b]` |
| `^^x ^#y` | `[^x]` | `[^^x] [^#y]` |
| `a^"b "c^"d"` | `[ab cd]` (the spec says `a"b c"d`) | `[a^b c^d]` |
| `"" x` | **not run**, `EFI_OUT_OF_RESOURCES` (the spec says valid) | `[] [x]` |
| `dump.efi a` (no volume) | found on `%path%` | not found |

Through `Execute()` all of these worked: `>a`, `2>a`, `>v VAR`, `> NUL`,
`<a`, and pipes with both `|` and `|a`. Exit status is the app's return value
as an EFI_STATUS (`0x4` for a return of 4).

**`Execute()`'s status 0 does not mean the command ran.** It returned
`0x0`, and nothing ran, for: an unknown command, a missing `.efi`, a path
with the extension omitted, two stdout redirects, two stderr redirects. A
real failure inside a command that did run (`ls fs99:`) reports correctly.
And the agent's own capture -- appending `>a <file>` -- on a line that
already redirects stdout returned the PREVIOUS command's output: a stale
file read back as this command's result.

**Why, from the source: an EDK2 bug, and the way around it.** The spec says
Execute places "the status code returned by the specified command" in
`StatusCode`. In EDK2's default NESTED mode, `EfiShellExecute` runs
`Shell.efi -exit <cmd>` (`ShellProtocol.c`) and `StatusCode` is that Shell's
exit code: `DoStartupScript` starts `CalleeStatus = EFI_SUCCESS`, and every
cannot-run path in `RunShellCommand`/`RunCommandOrFile` calls
`SetLastError(SHELL_NOT_FOUND)` without writing the command status
(`Shell.c`). Present in EDK2 master (2025-11) and in the copy QEMU 10.0
bundles. The `nonesting` variable selects `InternalShellExecute` instead --
the command runs in the CURRENT Shell and the status pointer is written only
when it ran -- but `nonesting` can be changed only in a Shell started with
`-nonest`; elsewhere it is read-only `False`.

The same cases in a Shell started `-delay 0 -nonest` (a spike launcher via
`AXL_SHELL_LAUNCHER_BIN`), with `StatusCode` pre-set to a sentinel; X64 and
AARCH64 agree:

| | nested (default) | **`-nonest`** |
|---|---|---|
| unknown command, missing `.efi`, extension omitted | `0x0`, did not run | **sentinel untouched** |
| two stdout redirects | `0x0`, did not run | **Execute returns `EFI_NOT_FOUND`** |
| `"" x` | not run, `EFI_OUT_OF_RESOURCES` | **runs**, argv correct |
| an app returning 3 | `0x3` | `0x3` |
| redirection; `set` then `%var%` | works | works |
| a pipe | `0x0` | output correct, **sentinel untouched** |
| `Execute("echo b")`, X64 / aa64 | 29 / 41 ms | **0.14 / 0.36 ms** |
| `Execute("<app> -h")`, X64 / aa64 | 55 / 100 ms | **21 / 40 ms** |
| `axl_image_run`, X64 / aa64 | 4.4 / 18 ms | 4.4 / 18 ms |

**The rule, revised: no direct-load path.** In a `-nonest` Shell, Execute
reports a command that never ran (sentinel untouched, or an error return),
and costs ~15-22 ms more than a direct load per app -- noise against tests
that run for seconds. So the agent's one verb ALWAYS goes through the Shell:
exact Shell semantics, nothing imitated, no tokenizer to keep in step. Direct
loading comes back only if a measurement asks for it. What remains:

- **Pool guests boot their Shell `-delay 0 -nonest`** (the launcher's
  `LoadOptions`).
- **A pipe** leaves the status unwritten though it ran: the agent sees the
  `|` and reports status UNKNOWN, not not-run.
- **A nested Shell** (an `sshd` user's machine, not started `-nonest`) still
  has the bug: there the agent resolves the first word before running
  (alias, builtin, or a file on cwd/`%path%` -- `axl_path_search()`), and
  answers `not-found` itself.
- **`exit` and `reset`** run in the agent's own Shell under `-nonest`
  (untested): the agent refuses them; the pool resets over QMP.
  *Revised in §5.1: only `exit` is refused (it reports 0 while ending the
  Shell); `reset` drops the connection, a failure the client sees, and on a
  lab machine it is a command worth having.*
- **Capture** never appends a second redirect, and the capture file is
  deleted before each command so a stale one cannot be returned.

**What AXL needs, test-first:** a Shell execute that returns the command's
status, with the sentinel built in (`axl_shell_execute()` passes NULL
today); and, for nested Shells only, a first-word query -- alias
(`GetAlias`) and builtin (`GetHelpText`) are in `EFI_SHELL_PROTOCOL` but AXL
leaves both `void *`. The exported LoadOptions tokenizer is no longer needed
for the agent (its comment's promise of backslash-escaped quotes, which the
code lacks, is still worth fixing on its own).

### 2.4 The sentinel is not enough -- `%lasterror%` is (measured 2026-11-03)

**Correction to §2.3.** A contract-first review read EDK2's Shell against the
sentinel rule above and found it wrong in the unsafe direction, and a probe
(every case below, X64 and AARCH64, identical) confirmed it: in a `-nonest`
Shell a `.nsh` script, a drive change, an empty or comment line and a pipe ALL
leave `StatusCode` unwritten exactly as an unknown command does; and a
wrong-architecture `.efi` WRITES a status (its load error, `0x3`) while never
running. What does separate them is the Shell's own `%lasterror%`, readable
after the line because under `-nonest` the line ran in this Shell:

| line (`-nonest`; `%lasterror%` reset to 0 first) | Execute | StatusCode | `%lasterror%` | verdict |
|---|---|---|---|---|
| `echo`, an app returning 3 / -1 | 0 | 0 / 0x3 / 0xFF | same | ran |
| unknown command, missing `.efi`, a directory | 0 | unwritten | 0xE | not run |
| wrong-architecture `.efi` | 0x8000..03 | 0x3 | 0x3 | not run (load error, no error bit) |
| `goto` outside a script, `ls` on a missing path | 0x8000..15 / 0 | 0x8000..0E | 0xE | ran (error bit) |
| script `exit /b 3`; script ending in `echo` | 0 | unwritten | 0x3 / 0x0 | ran |
| script whose last command is not found | 0 | unwritten | 0xE | reads not run (safe direction) |
| pipe ending in an app returning 5 | 0 | unwritten | 0x5 | ran |
| drive change, empty line, `# x` | 0 | unwritten | 0x0 | ran |
| double redirect, unmapped drive | 0x8000..0E | unwritten | unchanged | not run |

- `%lasterror%` cannot be written (`SetEnv` refuses it); **only `cd .`** resets
  it to 0 -- `set -v` and `echo` leave it alone. So the reset is a quiet
  `cd .`, skipped when there is no current directory or `cd` is aliased.
- **Nested mode reports nothing usable**: 0 for everything that did not run,
  and 0x3 for the wrong-arch image (an app returning 3 looks the same). Every
  nested result is UNKNOWN. And an **empty line** in nested mode starts a
  whole interactive Shell, which ran `startup.nsh` again -- the probe recursed.
- `exit N` reports 0 and ends the hosting Shell (the review, from source), so
  the library refuses it. A Ctrl-C'd script reports the last completed status
  -- and the Shell consumes the break before `Execute` returns, so the call
  cannot see it (measured with a scripted break: the script stopped, the line
  read RAN 0). The contract states it rather than pretend to detect it.
- An application's status reaches the caller truncated to 32 bits
  (`Shell.c:2651` casts it to `SHELL_STATUS`): `EFI_ABORTED` from an app
  reads 0x15, without the error bit.

The contract this produced is `axl_shell_execute_status()` (phase 1). The
"pipe: agent reports UNKNOWN" and "nested: resolve the first word" bullets in
§2.3 are superseded: pipes are answered by `%lasterror%`, and a nested Shell
is answered UNKNOWN rather than guessed at.

Two harness rules the spike found the hard way:

1. **Drain the serial socket continuously.** A guest whose console output
   nobody reads blocks on its next write once the socket buffer fills; the
   aa64 mailbox agent froze exactly that way.
2. **Never reuse a request name.** The first mailbox protocol deleted the
   request after running it; the host had already queued the next one under
   the same name, and the agent deleted it unrun.

### 2.5 Fast round trips, opt-in -- and the USB keyboard hazard (2026-11-03)

`axl_net_set_latency` (WINDOW / ALWAYS, over `axl_timer_resolution_*`)
takes an event-loop server's p90 round trip from ~10-20 ms to ~1 ms on both
arches (test-net-latency-qemu.sh). It shipped **off by default** (Mike,
2026-11-03): a 1 ms firmware tick made OVMF's USB keyboard path drop
keystrokes under QEMU -- ten key presses 0.5 s apart: 10/10 at 10 ms and
5 ms, 8/10 at 2 ms, 1/10 at 1 ms, hub or root port alike. The test agent
opts in: pool guests are driven over HTTP, and nobody types on them. It
opted in with ALWAYS (1 ms for good) until 2026-11-11, when an idle guest's
QEMU was measured at 30% of a core (WINDOW 1%, the firmware's tick 2%; X64,
10 s): a pool's idle guests spent ~2 cores ticking for nothing. The pool's
default is now WINDOW -- 1 ms for 250 ms after the agent's last network
activity, so a lease's round trips stay fast -- and idle pool guests use
1-2% each. sshd opts in only once measured with a USB keyboard.

### 2.6 An IDLE guest is parked: the tick slowed to 50 ms (2026-11-12)

An idle x64 pool guest still made ~1,770 VM exits a second, and KVM's
tracepoints (`perf record -e kvm:kvm_exit,kvm:kvm_mmio,kvm:kvm_pio`, by exit
reason and guest RIP, on a leased idle `standard` guest) put nearly all of
them on the firmware's 10 ms tick:

| exits/s | share | source |
|---|---|---|
| 582 CPUID + 194 RDMSR 0x1B | 44% | OVMF's LocalApicTimerDxe acknowledges every tick with `SendApicEoi()`, whose `WriteLocalApicReg` asks `GetApicMode()` and `GetLocalApicBaseAddress()` afresh: each a CPUID family check plus `TdIsEnabled()` (two more CPUIDs) before its RDMSR -- 6 CPUID + 2 RDMSR per tick, edk2 master included. CPUID always exits under VT-x |
| ~500 MMIO | 28% | XhciDxe's async monitor (a 1 ms timer, so every tick): USBSTS, ERDP, PORTSC |
| 145 PIO | 8% | the serial terminal's 20 ms input poll, three 16550 registers |
| ~100 MMIO | 6% | MNP's 10 ms poll: the e1000's interrupt-cause register |
| 97 HLT + 97 DR7 reads | 11% | the tick itself: wake, save the context, halt |

Every UEFI timer event fires only on the tick, so all of it scales with the
tick rate -- and nested under a hypervisor (this host is a VM on a hybrid
CPU) each exit costs ~8 us quiet and ~40 us with the host busy, which put
an idle guest at 7% of a core under load. So the pool PARKS a guest on its
way to IDLE: the agent's `POST /park` drops its own latency policy and
holds `axl_timer_resolution_relax(50 ms)`, and ANY other request ends it
before it is handled. The park is sent before the status changes (a lease's
health `/ping`, which unparks, can only come after it), never by a
mid-lease restore, and the snapshot is taken unparked. Measured (% of a host
core, 15-20 s, all twelve host CPUs busy for "loaded"):

| idle guest | quiet | loaded |
|---|---|---|
| X64 unparked / parked | 1.67 / 0.53 | 7.00 / 1.00 |
| AARCH64 (TCG) unparked / parked | 1.40 / 0.47 | 2.55 / 0.40 |

X64 exits: 1,777 unparked, 498 parked. The cost is one tick (up to 50 ms)
on a lease's first request. The xHCI controller is left in `standard`:
parking divides its polls by five too, and removing it would change the
machine of every test leasing `standard`.

Parked, an idle guest stays far below the anomaly watch's 5% line (§6.11
`idle-busy`) on a loaded host too, so that rule is CPU alone again; the
learned exit baseline it briefly needed is gone.

**An IDLE guest is parked AGAIN every 30 s (`REPARK_S`, 2026-11-14).** ANY
request ends a park, and one can reach an idle guest long after it: a client
that gave up on the agent leaves its bytes with slirp -- the TCP peer the
guest sees -- which retransmits them, and the agent serves them. The reset's
own 2 s `/ping` probe is such a client when a restored guest is slow to
answer on a loaded host: all four idle-busy episodes after a park (of ~3,900
parks over two days) followed a release-to-`parked` gap of 2.4-3.8 s, one
probe timeout plus its 0.2 s retry, against a 0.28 s median -- and
g08e0665c then idled ten minutes at the unparked ~1,800 exits/s, which
nothing undid. Reproduced: a request lost on the wire and abandoned by its
client still unparked a parked guest when slirp resent it.

The reaper (it ticks every min(5 s, `REPARK_S`/4, ...)) re-sends `/park` to
every IDLE guest whose LAST PARK WAS ASKED -- the park on its way to IDLE,
or a re-park, answered or not -- `REPARK_S` or more ago. So a stray request
leaves a guest unparked for up to `REPARK_S` plus one reaper tick, ~35 s.
The slot is marked parking under the lock first, and a lease passes it by
-- waiting for it as for a guest mid-reset (`RESET_GRACE_S`), rather than
booting a free slot -- until the park is answered, so no `/park` can land
after a lease's health `/ping`. A re-park that takes is not logged (one per
idle guest every 30 s would bury the journal), and the watch keeps reading
the guest parked while one is in flight.

**A park that FAILS stops the guest, state kept.** A `/park` that timed out
or lost its connection -- on the way to IDLE or a re-park -- leaves the
guest's park unknown, and its bytes may still be with slirp, to land after
the next lease's `/ping` and hand that test a guest on the 50 ms tick. So
the guest goes to STOPPED (QEMU and slirp end with it, so nothing late can
land), logged once as `park failed` (detail: the error, `; stopping it
(state kept)`) and then `stopped` (`park failed`); the next lease
cold-starts it (~0.4 s). One whose key went stale meanwhile (revalidate()
marked it to retire) is retired instead, logged `park failed` with `;
retiring it (its key went stale)`. The `park failed` line is written once
the outcome is decided and BEFORE the stop or retire runs, so one that
raises has still said what it was doing -- and the stop or retire runs
even if that line cannot be written (a log sink that raises), the stop
as a pool task close() waits for; once the pool is closing, a failed
park is left to close()'s graceful stop; and a re-park clears `parking`
first, in the same lock hold that marks the guest STOPPING (a lease never
sees it IDLE and unmarked). A guest ended under its park by someone else (an
idle stop, an eviction, an operator, close()) is theirs to finish: no
`park failed`, no second stop. An agent without `/park` (404, a tree's
older one) is not a failure: said once, `park unsupported`, and the guest
serves unparked.

An edk2 change that reads the APIC base MSR once per register access (3 CPUID + 1 RDMSR a tick, not
6 + 2; `TdIsEnabled()` stays, as TDX routes that MSR through a TdCall) is
drafted, not sent.

**Open, a separate investigation:** why a fast tick loses USB keys -- OVMF's
UsbKbDxe / XhciDxe async-interrupt polling, QEMU's usb-kbd or qemu-xhci, or
both -- and whether real hardware is affected. A fixable firmware or QEMU
defect would be worth reporting upstream; until then the hazard is stated
in axl-time.h and axl-net.h.

**Narrowed (axlvmpool, 2026-11-11): the tick alone does not lose keys.** A
plain UEFI app setting the Timer Arch period to 1 ms and echoing ConIn got
10/10 keys, 0.5 s apart, on QEMU 10.0.0 -- polling ReadKeyStroke every 1 ms
or waiting on the key event; typed by VNC or QMP send-key; X64 with usb-kbd
the ONLY keyboard (`i8042=off`) and AARCH64. So the 1/10 above needs another
condition: what read the keys then (the AXL runtime's event loop, its
latency policy's poll timer at TPL_CALLBACK) or what else ran. Note too: an
idle x64 guest's 1.6-2.9% (not 1%) was OVMF's PS/2 driver polling i8042 --
`--no-ps2` (§6.11) brings it to 0.9%.

## 3. Control channels

| channel | role | why |
|---|---|---|
| **QMP socket** | lifecycle: snapshot save/load, `system_reset`, `quit`, hot-plug | Out of band -- works on a hung guest. "Reset" and "exit" belong here; a Shell `reset` over serial is the fallback, never the mechanism |
| **HTTP to a resident agent** | commands, in QEMU and on real hardware | ~5 ms (X64) / ~19 ms (aa64) per app with the adaptive tick and direct image runs (§2.2); real exit status; nothing typed |
| **mailbox on virtio-fs, same agent** | commands, for a guest with no NIC | 19-23 ms per command |
| **serial socket** | boot, the agent's launch, and the console transcript tests assert on | Up from firmware start and depends on none of our code |
| **guest `sshd`** | not the harness transport; the agent gives it `exec` (§5) | It is the code under test, it needs the network, and typing over it is the slowest channel measured |

## 4. Prior art

| implementation | what it offers | verdict | the detail taken |
|---|---|---|---|
| labgrid (Pengutronix, pytest) | a booted target kept across tests; strategies move it between states | right shape | the strategy idea: a test declares the state it needs, and only a different state costs a transition |
| QEMU snapshots, as kAFL/Nyx use them for UEFI fuzzing | per-case restore in milliseconds | adopted | snapshot at the prompt, restore per test |
| Avocado-VT (libvirt/QEMU test framework) | VM reuse unless a test sets `kill_vm`/`restart_vm` | assumes libvirt and a Linux guest; not used | the per-test declaration of how fresh a guest must be |
| syzkaller VM pool | many programs per VM | -- | reuse until damaged; a crashed or hung guest is killed and replaced, never restored |
| CTest resource groups | a spec file of N slots per class; CTest assigns a slot through the environment | adopted as-is | it is the pool's allocator |
| `qemu.qmp` | QEMU's own QMP client | adopted (spike; the harness may use socat) | -- |

## 5. The agent

A small application, `AxlAgent.efi`, staged beside `sshd.efi` as
`SftpServer.efi` is. It runs as a Shell command and stays in the foreground on
its own loop, at TPL_APPLICATION.

**Why it is an application and not a helper `sshd` calls.** `SftpServer.efi`
is passive: `sshd` loads it at start and calls into it from event callbacks.
Running a command means `LoadImage`/`StartImage`, which UEFI 2.11 Table 7.3
forbids at TPL_CALLBACK, and `EFI_SHELL_PROTOCOL.Execute()` expects the
Shell's foreground (the hazard is written up in `tools/sshd-sftp-relay.c`).
So the agent owns the TPL_APPLICATION context, and others queue work to it.

**Prerequisite in AXL:** a way to run a Shell command and get ITS status
(§2.1) -- `axl_shell_execute()` cannot, and `%lasterror%` is not set by
`Execute()`.

One core -- ONE verb, `exec`: a command line, always run by a `-nonest`
Shell (§2.3) --
behind three transports:

- **HTTP** (the pool, and real hardware): `POST /exec`,
  with the adaptive latency mode of §2.2.
- **Mailbox** (a guest with no NIC): requests are uniquely named files in a
  directory on the virtio-fs share; the agent writes the status and output
  back beside each, and deletes nothing it did not create.
- **`sshd` exec** (users): the agent publishes a protocol interface (the mirror
  image of `SftpIface`); `sshd`'s `chan_on_exec`, refused today, queues the
  request from its callback; output streams to the channel through
  `AxlConsoleTap`; the status goes back as `exit-status`, which
  `axl-ssh-chan-codec.c` already builds. With no agent running, `exec` is
  refused as now, with a message saying why.

The pool runs a PINNED agent build, so a regression in the agent under test
fails the agent's own tests instead of blinding the suite.

### 5.1 What shipped: `tools/agent.c` (phase 1b, 2026-11-03)

The agent is a shipped tool, `agent.efi` (`TOOL_EXTRA_APPS`, not in the
busybox: it carries an HTTP server). Its protocol is its header comment, and
`test/integration/lib/axl_agent.py` is the client the pool reuses. Three
routes: `GET /ping`, `GET /info` (protocol version, arch, `nonest` and the
firmware tick, read when asked), `POST /park` (slow the firmware tick while
the guest is idle, §2.6), `POST /console` (protocol 4: hand the console to
a Shell until a typed `exit`, §6.12), `POST /quit` (answer, then return to the
Shell -- which is also how the test sees the agent's OWN leak verdict) and
`POST /exec`, which answers JSON -- `outcome`, `status`, `execute`,
`reset_ok`, `ms`, and stdout and stderr SEPARATELY, each with a state
(`captured`, `truncated` at 1 MiB on a character boundary, `redirected` by
the line itself, `unreadable`, or `lost`: the line ran but the Shell never
created the capture file, so it never saw the redirect).

**Capture is by redirect, placed where the Shell will honour it.** An
independent contract review found the naive "append ` > file`" swallowed by
three spellings, and they were measured: EDK2 strips a `#` comment EVEN
INSIDE QUOTES (only `^#` is literal), so the captures go before the first
unescaped `#`; an unclosed quote or a final `^` would swallow them, so those
lines are refused (400); and in a pipe they bind to the LAST segment, so the
redirect scan covers only that segment (an earlier segment's stderr reaches
the console -- stated). The review's alternative, tapping ConOut, would merge
stdout and stderr and lose the line's own redirects' semantics; not taken.
Capture files are named per agent start (a random tag) and per line, so pool
guests sharing one virtio-fs directory can never read each other's.

Measured on the way (both arches identical):

- With no current directory -- an agent started as `fs0:\agent.efi` from a
  script -- the library's `%lasterror%` reset is skipped and every outcome
  is `unknown`. The agent changes to its capture directory at start when
  there is none. The capture directory is made ABSOLUTE at start (lines may
  `cd` anywhere) and proved writable with a probe file; it refuses to start
  otherwise.
- `>>a` onto a UCS-2 file is refused by the Shell (`not-run`); `type` ends
  with an extra line end; after `app | echo x` the status is the app's
  (`echo` leaves `%lasterror%` alone).
- A DEBUG AXL app's leak verdict is on stderr; the cases remove it as one
  exact whole line.

`axl_shell_execute_status` now refuses `exit` with `AXL_DENIED` instead of
`AXL_ERR`, so the agent answers 403 for a refused line and 500 only when
the Shell could not be asked.

**`exit` poisons the agent's Shell -- measured, then detected.** The
library refuses `exit` as a line's first word; the review's reason (it ends
the hosting Shell while reporting 0) came from EDK2's source, so it was run
(both arches identical; `exit` placed past the refusal):

| `exit` placed | that line | a later script | after the agent returns |
|---|---|---|---|
| none (control) | -- | runs whole, `exit /b 3` reads 0x3 | the Shell continues its script |
| inside a script the line runs | RAN 0 | stops after its first line, RAN 0 | the Shell exits to the setup menu |
| a later pipe segment (`echo x \| exit`) | RAN 0 | the same | the same |
| the first word via `%var%` | RAN 0 | the same | the same |

The agent keeps answering, so the harm is silent: every later script reports
a success it never finished. Nothing undoes the Shell's exit flag, so the
agent DETECTS it: after each line in a `-nonest` Shell it runs a canary
script that sets a variable to 1, then 2, read back through the
environment API -- 1 means only the first line ran, which sets
`shell_exiting` on that answer and makes every later `/exec` a 409 until a
restore or reset. The first canary read the canary's own `%lasterror%`, and
review found it would POISON a healthy agent forever whenever the status
reset could not run (an alias named `cd`, no current directory) or a line
deleted the canary script; the variable cannot be faked that way, a
deleted script is rewritten and retried, and an answer the canary cannot
give is `inconclusive` -- reported, never sticky (all measured; an alias
named `set` does not reach the canary's built-in). A line that turns
`nonesting` off is put back to `-nonest` for the canary, which must run
in the agent's own Shell.
`exit /b` ends only its script and poisons nothing. Also measured:
`reset` drops the connection (and under `run-qemu.sh --background`, which
passes `-no-reboot`, ends QEMU); the client used to RETRY the POST then --
`/exec` is never retried now, and a connection idle past the server's
keep-alive is reopened before a request instead. And a `%var%` holding `#`
is not a comment (comments are stripped before expansion), so the one
measured source of `lost` is a nesting Shell refusing a line.

Stated, not solved, in the contract: Shell state persists between lines
(`set nonesting False` makes later outcomes `unknown`); an `exit` past the
refusal still poisons the agent's Shell -- detected above, not prevented; a
line that waits for a key
hangs it -- the client owns the timeout and replaces the guest; POST is not
idempotent. Script-body delivery (§6, delivery 2) and a request-id cache are
v2.

## 6. The pool

- **Classes** keyed by the QEMU command line a test needs (arch, NIC model,
  extra devices, debug OVMF). Each class has a snapshot taken at the agent's
  ready line.
- **Per-test reset level**, declared in `test-meta`: `reuse` (nothing left
  behind), `snapshot` (the default), `reset` (`system_reset`), `fresh`
  (today's behaviour: firmware lifecycle, crash handling, `reset`/`exit`
  tests, debug-OVMF assertions). A guest that crashed, hung or missed its
  status deadline is replaced, never restored.
- **Allocation** is CTest's: a resource spec lists the slots per class, a test
  asks for one slot of its class, and CTest's environment names the slot.
  Tests that declare nothing keep booting as they do now.
- **Files** come over virtio-fs: the build tree is mounted, so a rebuilt image
  is visible on the next command with no staging.
- **One `<TestName>.nsh` per test, and NO per-test disk image** (decided with
  Mike, 2026-11-03). Today every test builds its own FAT image and writes a
  `startup.nsh` into it; a pooled test instead keeps a checked-in
  `<TestName>.nsh` beside its `.sh`, and runs it with ONE `exec`
  (`fs0:\tests\test-foo.nsh 8123 ...`). The values tests bake into their
  `startup.nsh` at run time today -- host ports, file names -- become the
  Shell's positional script arguments (`%1`..`%9`), so the script is a fixed
  file. Delivery, in order:
  1. the virtio-fs share every pool guest mounts (scripts and images both;
     measured live while running and across a snapshot restore);
  2. the script in the `exec` request body, which the agent writes into the
     guest and runs -- the real-hardware path, where nothing is mounted;
  3. one disk image holding every script, only if virtio-fs proves unusable
     somewhere: a FAT image cannot be changed under a guest that mounts it, so
     it must be rebuilt before each run and is stale at the first rebuild.

### 6.1 What keeps a test off a pooled guest -- and pool size (2026-11-03)

**State never does.** A snapshot restore reverts RAM and device state, so
whatever a test loaded or left resident is gone; teardown need not even be
perfect. What a pooled guest cannot change is its MACHINE: QEMU's command
line is fixed at launch, and the firmware enumerates PCI, builds its SMBIOS
and ACPI tables and binds drivers once, at boot -- OVMF does not see a
device hot-added afterwards, so hotplug is no way round it. A test that
needs different hardware needs a guest booted with it, which is a CLASS,
not a fresh launch.

The census tail (116 X64 launches outside the standard shape) by reason:

| reason | launches | pooled? |
|---|--:|---|
| QEMU's default NIC (now the standard NIC, phase 0b) | 14 | yes, now |
| debug OVMF + screenshots (another firmware image) | 16 | its own class |
| VGA / VGA + USB keyboard | 13 | its own class |
| virtio-fs share | 4 | every pool guest has it |
| virtio-net instead of e1000 | ~11 | a class, or one guest with both |
| network topologies (2-3 NICs, link-down, hubs, MACs, no ROM) | ~25 | largely: one multi-NIC class, links switched per test (`set_link` works live); tests reworked |
| boot-time fixtures (SMBIOS, ACPI tables, SPD EEPROM, TPM, NVMe) | ~10 | a class per fixture digest |
| CPU model / count / accelerator (Nehalem, Haswell, 4 cores, TCG crash guests) | ~13 | a class each |
| the test's subject IS the boot (launcher, boot path, reset) | a handful | never |

**Classes outlive runs.** A class used once per run saves nothing if the
pool dies with the run -- it still boots once. A pool that stays resident
across runs (a small pool manager; the inner loop of development is the
whole suite run again and again) boots each class once per session, and
every later run only restores. Then even a one-test class pays from its
second run, and only the boot-subject tests launch fresh. That needs:
classes created lazily on first use and evicted least-recently-used under
memory pressure; each snapshot keyed by everything that defines the machine
(firmware image, QEMU binary, full argv, fixture digests, the agent build),
so a firmware rebuild re-boots the class instead of testing a stale one; the
UEFI variable store (pflash vars on qcow2) and swtpm state inside the
snapshot, or variables a test wrote leak into the next; and a per-test
directory on the share, which a snapshot does not revert. A crash test fits
too: restoring the pre-crash snapshot is exactly the reset it needs.

**Pool size is bounded by memory, not cores.** An idle guest costs ~0.01
core; CPU is spent only while a test runs in it, and THAT concurrency stays
bounded by cores (CTest's `-j` and resource groups). Measured idle at the
prompt: 106 MB RSS (X64), 268 MB (AARCH64) of their 512 MB; nine idle
standard guests, 1,378 MB, of which KSM merged ~388 MB (28%) within 150 s and
still climbing (KSM enabled on the dev host 2026-11-03). A guest that has
run tests grows toward 512 MB. On a host with ~21 GB free, 30-40 resident
guests is comfortable.

### 6.2 Target shape: a resident pool service (proposed 2026-11-03)

Mike's direction: the pool may become a project of its own, run as a
systemd service that spawns guests per configuration on demand and shuts a
guest down after a configurable idle time. The shape agreed so far:

- **A systemd USER service, socket-activated.** It starts on the first
  lease request, runs guests as the user (KVM through the `kvm` group,
  sockets under `$XDG_RUNTIME_DIR`), and with lingering keeps running
  without a login. Nothing is resident until a test asks.
- **Idle shutdown is cheap because restarts load the snapshot.** Each
  class's snapshot lives on disk (qcow2 internal snapshots), so a class
  shut down for idleness comes back with `-loadvm` -- a restore, not a
  firmware boot. The idle timeout can then be aggressive (start at ~10
  min). The `-loadvm` start time is the first thing to measure.
- **Three ways a guest goes:** idle timeout per class, LRU eviction under
  memory pressure, and a global cap. Snapshots are keyed as in §6.1, so a
  rebuilt firmware invalidates its class rather than serving it stale.
- **A small lease API** on a Unix socket: lease a guest of a class (get
  the agent's address, the QMP socket and a per-test share directory),
  release it (the snapshot is restored). CTest's resource groups bound the
  tests in flight; the service bounds the guests that exist. CI runs on the
  same host, so it would lease warm guests too.
- **Generic service, AXL specifics in axl-sdk.** The service knows QEMU,
  snapshots, leases and lifetimes; a class is a QEMU argv, a readiness
  probe and an optional agent. The in-guest agent, the test conversion and
  `axl_shell_execute_status` stay here -- which also makes it useful to
  softbmc or anything else that boots UEFI guests.
- **Built in-tree first** (e.g. `test/pool/`, Python asyncio over the
  installed `qemu.qmp`, Pylance-strict), extracted once the lease API
  stops moving.

Prior art to read first: syzkaller's VM pool (`vm/qemu`: a manager keeping
a pool of QEMU VMs, replacing dead ones, with a snapshot mode that resets a
VM between programs -- the closest match); libvirt's snapshot handling (too
heavy to adopt for throwaway guests); Firecracker/Lambda warm pools
(restore-not-boot validated, but microVMs have no UEFI).

Decided (Mike, 2026-11-03):

- **Language:** Python in axl-sdk; ported to Rust when it becomes a
  standalone service other projects test with (SoftBMC, axl-webfs, AGT).
- **Idle timeout:** 10 minutes by default, tuned from measurement.
- **CI shares the service** with local runs -- one developer, one host, one
  CI job at a time, so a second service would only hold a second copy of
  every warm guest. Isolation does not depend on separation: snapshots are
  keyed by firmware, QEMU, argv, fixtures and agent build, so a CI run of
  another commit gets its own classes, and every lease is restored and has
  its own share directory. CTest bounds tests in flight per run; the
  service's cap and LRU bound memory; first come, first served.
  **Except release certification** (`release-suite.sh`, `--ci-gate`): it
  asks for FRESH classes -- booted and snapshotted anew, warm snapshots
  ignored -- so a release is proven against real boots of exactly what
  ships, as the suite already certifies uncached. And CI must still run
  without the service (the hosted-runner fallback has none): the harness
  keeps a direct-launch path for when no service answers, which the
  boot-subject tests always take.

### 6.3 Phase 2 plan (2026-11-03)

In-tree, `test/pool/` (a Python package, Pylance-strict, asyncio over
`qemu.qmp`), built in this order, each step test-first with its own gate:

1. **Spike the two unmeasured mechanics** (§6.2 said to measure first):
   - **Variables inside the snapshot.** The spike's guests kept the OVMF
     vars and the FAT disk RAW, so `snapshot-save` captured neither; a test
     that writes a UEFI variable would leak it into the next lease. Put the
     vars pflash on qcow2 (`run-qemu.sh` grows an option) and prove a
     `SetVariable` is reverted by a restore.
   - **`-loadvm` into a NEW QEMU process** -- what an idle-stopped class
     comes back with. The in-process restore is measured (65-121 ms); a
     cold one is not, and the guest's virtio-fs session belongs to the old
     virtiofsd. Measure the start time and whether the share, the agent's
     listening socket and the NIC survive. If virtio-fs does not, the
     snapshot is taken with the share unmapped and the lease maps it.
   **Measured 2026-11-03 (`run-qemu.sh --qcow2`, both arches agree):**

   | | X64 | AARCH64 |
   |---|--:|--:|
   | boot to the agent answering (the class's one cold boot) | 10.4 s | 22.1 s |
   | first `exec` after an in-process `snapshot-load` | 109-119 ms | 157 ms |
   | **a NEW QEMU process to the agent answering** | **0.30 s** | **0.41 s** |
   | a UEFI variable set after the snapshot, after either restore | gone | gone |
   | the share through a NEW virtiofsd, after a cold restore | reads, and sees a host-side change | same |

   `--qcow2` puts the vars pflash AND the boot disk on qcow2: `-loadvm` (and
   `snapshot-load` in a new process) refuses while any writable disk cannot
   hold a snapshot ("Device 'ide0-hd0' is writable but does not support
   snapshots"), and a file a test writes on the boot disk is then reverted
   too. Three things the pool must do, each learned by failing:
   - **Not `-loadvm`.** It takes the VM state from the first
     snapshot-capable disk, not the vmstate image ("This is a disk-only
     snapshot"). The new process starts PAUSED (`-S`), restores with QMP
     `snapshot-load` naming `vmstate` and the devices (node names are
     regenerated per process: find them by file), then `cont`.
   - **A new virtiofsd per new process**, started before QEMU, at the same
     socket path. The guest's virtio-fs session survives it.
   - **Never assume `fs0:`.** On AARCH64 the virtio-fs share enumerates
     before the boot disk (FS0 is the share), so the agent is started from
     whichever volume holds it (`if exist fsN:\agent.efi`).
   An aside: "Image type X64 can't be loaded on AARCH64" on an AARCH64 boot
   with a NIC is the NIC option ROM's X64-only driver -- harmless and
   pre-existing.
2. **Guest + class** (`guest.py`, `klass.py`): launch through
   `run-qemu.sh --background` (one launcher, phase 0b), the standard
   devices, `-nonest`, the agent on a forwarded port, QMP and serial
   sockets with the serial DRAINED continuously (§2.4 rule 1); ready at
   `AXL-AGENT-READY`; snapshot `clean`; a class key = hash of firmware,
   QEMU binary, full argv, fixture digests and agent build.
   **Step 2 DONE 2026-11-03** (`test/pool/axlpool/klass.py`, `guest.py`;
   `test-pool-guest-qemu.sh`, both arches): boot 10.9 / 22.2 s, restore
   ~190 / ~230 ms (20 cycles, the share read each time), cold start
   0.31 / 0.44 s. The class key is a dry run of the EXACT launch a boot
   uses (`launch_args`, shared), plus what `run-qemu.sh` now reports beyond
   the argv (`AXL_DRYRUN_TMPDIR`, `AXL_DRYRUN_STAGED` -- a digest of every
   file staged on the boot disk, so a rebuilt launcher or Shell is a new
   class -- and `AXL_DRYRUN_INPUT`, the vars template), firmware bytes and
   the QEMU binary. A dry run no longer starts virtiofsd (it did, once per
   key). Agents bind 127.0.0.1 (`--hostfwd-bind`): an agent runs whatever
   it is sent. A failed or hung boot leaves nothing running, checked by a
   process census by PATH -- the first version's pid-based check could not
   see a leaked guest, and one leaked under a concurrent run.
   **Owed to steps 3-4, the service, by design:** process OWNERSHIP --
   `PR_SET_PDEATHSIG` is per THREAD, so the service spawns guests from one
   long-lived thread; a booted guest lives under `run-qemu.sh`'s `timeout`
   (24 h) and a crashed service leaves its guests, so the service sweeps
   orphans by state directory when it starts -- and cold-start ports through
   the same flock scheme `run-qemu.sh`'s allocator uses (done 2026-11-17,
   `guest.py` `claim_port`: the shared lock directory and 18000-19999 range,
   the lock passed to the QEMU that binds the port. The unlocked free-port
   probe it replaced drew from the ephemeral range, where a lost race --
   to another pool's probe or an outbound connection's source port --
   failed the cold start at once: `Could not set up host forwarding rule`).
   **The classes file (decided with Mike, 2026-11-03).** Machines are
   NAMED classes in one file, `test/pool/classes.toml` (TOML: Python reads
   it with the standard library's `tomllib`, and the Rust service -- meant
   for other UEFI/QEMU projects' pools too -- with the `toml` crate); a test
   names its class in its `test-meta` header (`guest=<class>`). Prior art:
   labgrid's named targets (one definition, tests name one), Avocado-VT's
   inheritance (`extends`), CTest's slot counts (`slots`). Every machine is
   a named class, never options written into a test, so all machines stay
   visible and countable in one place; `axlpool/classes.py` refuses a typo
   (unknown key, parent, arch, value; a cycle) with an exact message rather
   than letting it become a new machine. **One-off machines** -- the census
   tail: a CPU model, a fixture digest, a NIC topology -- are two-line
   classes (`extends = "standard"` plus their args) with `keep = "lease"`:
   booted when leased, stopped when the last lease ends, their snapshot
   left on disk so the next run cold-starts in ~0.4 s instead of booting --
   resident memory only while in use. Tests whose SUBJECT is the boot say
   `guest=none` and keep launching QEMU themselves. If one-offs pile up,
   the file shows it, and that is the moment to merge some into a shared
   class (a multi-NIC class with links switched per test, §6.1).
3. **Pool + lease** (`pool.py`): lease returns the agent address, the QMP
   socket and a fresh per-lease share directory; release restores `clean`
   (65-121 ms); a guest that crashed, hung or missed a deadline is
   replaced, never restored; idle timeout (10 min) and LRU under a memory
   cap.
   **Step 3, phase A DONE 2026-11-03** (`test/pool/axlpool/pool.py`;
   `test-pool-lease-qemu.sh`, 31 cases on X64 with the class settings, 27
   on AARCH64). The lease contract is pool.py's docstring, reviewed before
   it was built (twelve findings: the serial transcript, pool-caused
   losses read as MISS, release causes, a plain-data lease with a token,
   `booted_after` once per run, background reset, one deadline, FIFO,
   a cached boot failure, the orphan sweep in the contract) and again at
   the first green (fourteen: waiters behind the head never woken -- boots
   ran one at a time; slot leaks on unexpected exceptions; a timed-out
   cold start orphaning a QEMU; close() racing in-flight boots; QMP with
   no deadline -- a stuck QEMU hung the pool, now a session over
   qemu.qmp's async client with a deadline on connect and every command;
   revalidate() bringing retired guests back; concurrent releases acting
   twice). Measured on the way: a dead cold-started QEMU is a ZOMBIE until
   reaped, so liveness reads /proc/<pid>/stat; virtiofsd exits BECAUSE its
   QEMU did, so only a dead virtiofsd under a live QEMU is a pool-side
   loss; and `run-qemu.sh --background` passes -no-reboot, so a reset
   ended QEMU -- pool guests launch with `-action reboot=reset`.
   Its tests: `test-pool-lease-qemu.sh` (the contract, both arches),
   `test-pool-classes-qemu.sh` (revalidate and a stuck device, X64:
   arch-independent, and kept apart so neither nears CI's limit) and
   `test-pool-classes-reset-qemu.sh` (the class settings a release acts on,
   split off on 2026-11-23); the boot-failed cache (§6.14) has four more,
   `test-pool-boot-timeouts-qemu.sh`, `test-pool-boot-entries-qemu.sh`,
   `test-pool-boot-revalidate-qemu.sh` and `test-pool-boot-keys-qemu.sh`.
   Parking (an IDLE guest parked
   and re-parked, a lease waiting for a re-park, eviction passing one, a
   failed park) is `test-pool-park-qemu.sh` (`pool-cases.py --park`, both
   arches, as the cases ran in the lease test; only the parked-guest KVM
   exit rates are X64's, and those checks gate themselves), split from the
   lease test on 2026-11-15, when the park cases' real boots (~110 s) had
   taken that test to ~210 s against CI's 240 s limit.
   **Phase B DONE 2026-11-04** (`test-pool-lifetimes-qemu.sh`,
   `test-pool-lifetimes-mem-qemu.sh` and, split from the first on
   2026-11-23, `test-pool-lifetimes-hostmem-qemu.sh` and
   `test-pool-operator-qemu.sh`, X64): a
   reaper thread stops guests idle past idle_timeout_s (STOPPING, then
   STOPPED with their state; the next lease cold-starts) and takes back
   leases held past max_hold_s (the guest killed -- the holder may be
   mid-command -- and the release says REPLACED, expired-hold); under
   mem_cap_mb every guest counts at least its CLASS's guest RAM (the last
   `--mem` in its args, else run-qemu.sh's 512M; a class whose `--mem`
   run-qemu.sh would refuse does not load -- before 2026-11-07 every guest
   counted a flat 512, so a 768M `unit` guest was undercounted) and the
   least-recently-used IDLE guests are stopped first (leased ones never);
   a Pool() ends any QEMU or virtiofsd naming its root (a crashed pool's
   guests) and reloads the guests an earlier pool left (`slot.json` beside
   each state), so a later pool cold-starts them instead of booting.
4. **The service** (`service.py`): the lease API on a Unix socket under
   `$XDG_RUNTIME_DIR`, JSON lines; a systemd user unit, socket-activated,
   shipped beside it; a direct-launch fallback when nothing answers. The
   socket every client defaults to is defined ONCE, in
   `test/pool/axlpool/defaults.py` (stdlib only; `python3 -P defaults.py
   socket` prints it, and an absolute `AXL_POOL_DEFAULT_SOCK` overrides it):
   the CTest registration, run-integration.sh, axltest and the CLI all ask
   it, so moving the tree to another service is one line there
   (`docs/AXL-Test-Phase2-Design.md` §4.5.1). `axlpool serve` alone binds
   its own socket (`SERVICE_SOCKET_REL`) by default, so it does not follow
   such a switch. The command line likewise has
   one spelling, `axl_pool_cli` in `scripts/axl-common.sh` (§4.5.2): every
   harness call of it -- the lease (`lib/pool-or-boot.sh`), the status
   check, exec, qmp, type, console, restore, qloop's settle and
   run-qemu.sh's pooled mode -- goes through it, so `AXL_POOL_CLI=PATH`
   puts another client behind all of them, and a pooled skip-cache key
   names that client and its bytes (`lib/test-cache.sh`).
5. **First conversions**: the plain single-boot X64 tests become
   `<TestName>.nsh` run with one `exec` through a lease; wall clock
   measured against §1.
6. **CTest resource groups**, folded into CMake slice 5a (CTest replaces
   the runners).

The lease API is the contract the Rust service will keep, so it gets a
contract-first review before step 4 is built on it.

### 6.3.1 Hotplug, superset classes, and typing on a pooled guest (measured 2026-11-04)

Mike asked whether QEMU hotplug, or one "least common multiple" machine,
could keep more tests on fewer classes. Hotplug, measured on both arches
(two runs each, agreeing; a `--bridges` guest with spare root ports):

| hot-added after boot (QMP device_add) | X64 | AARCH64 |
|---|---|---|
| USB keyboard (on xHCI) | bound at once (ConIn splitter gains it) | the same |
| USB stick (usb-storage) | bound; a new fsN after `map -r`; read/write | the same |
| NIC in a spare PCIe root port | `pci` lists it, NO handle; usable only after `system_reset` (7 s) | not even listed; usable after a reset (19 s); `device_del` never completes |

`connect -r` changes none of it: OVMF enumerates PCI once, at boot; its USB
bus driver watches hub ports at runtime. So **USB devices are per-lease** --
a test that needs a keyboard or a stick gets it hot-plugged for its lease --
and **PCI devices are machine classes**: a NIC, NVMe or VGA must be present
at boot. That is where Mike's superset idea fits: a FEW superset classes,
each booted once with everything its tests need -- `standard`; `standard` +
every NIC model, links switched per test with QMP `set_link` (absorbs most
of the ~25 network-topology launches, §6.1); `standard` + VGA -- with
firmware, CPU model and boot fixtures as one-off classes (they cannot be
merged: one machine has one of each). The tests a superset touches are the
ones that enumerate exactly (lspci/lsusb output, BDFs, NIC counts, and
AXL_NET_NIC_AUTO's first NIC), so the grouping is chosen from the per-test
device census when tests convert (step 5), not guessed.

**A restore does not remove a hot-added device (found 2026-11-12).** A lease
that hot-added a stick over its QMP socket (`blockdev-add` + `device_add
usb-storage`) and did not remove it handed it to the NEXT lease:
snapshot-load restores guest state, not QEMU's device configuration, and the
blockdev kept the host image open. The rule: the boot records the guest's
device baseline in `devices.json` beside `launch.json` -- every child of
`/machine/peripheral` and `/machine/peripheral-anon` by QOM path (classes
add devices without an id, so no naming convention will do), every block
node with a name of its own, every named BlockBackend (`query-block`) with
the medium it holds (driver, read-only or not, file -- not the inserted
node's name, a `#` one), and the COUNT of nodes with only an automatic
`#blockNNN` name. Those names differ per process, but the count does not (7
on both arches, the same after every cold start, measured). Without the
backends and the count, an HMP `drive_add` left behind -- a backend with no
device and no named node -- held its image open into the next lease and the
sweep saw nothing; and a disc swapped into a drive that had one at boot
keeps every name and the count, so only the media see it. Media are the same
at boot and after every cold start on both arches (within one guest: the
vars and disk paths are its own). Before every reset, and before a held
lease's `restore()`, `Guest.drop_devices` removes what is beyond the
baseline, logged `devices dropped`: `device_del` each extra device and wait
for it to leave `qom-list`, HMP `drive_del` each extra backend, put the
boot's medium back into each removable baseline drive whose medium changed
(a forced `eject`, as a guest may lock the tray, then
`blockdev-change-medium`; or `eject` and shut the tray when it had none --
the standard CD on X64 and floppy on AARCH64 are empty), `blockdev-del` each
extra node -- the whole sweep within ONE 5 s bound, backends and nodes
retried within it. A usb-storage leaves `qom-list` ~1-2 ms after
`device_del`, but its node stays "in use" ~50 ms more (measured, both
arches). Anything that will not go -- a PCI device whose guest ignores the
unplug, a backend a block job holds, a `#` node left over, a fixed disk's
medium changed under a job or filter -- fails the reset and retires the
guest: never a dirty machine for the next lease. A keep = "lease" class
skips the device sweep: its stop discards the devices with the process. A
cold start checks its fresh QEMU against the record and refuses a mismatch;
a state with no record, or one of an older form, gets it at its next cold
start, which is the point a guest is known clean (a QEMU just started from
the recorded argv is the class's machine; nothing hot-added outlives a
process, and the pool adopts no running guest -- a service restart
cold-starts them).

What the census cannot see, accepted because no test does it and a lease
that does must undo it before release: `block_set_io_throttle` or a write
threshold set on a baseline backend (a property of the backend, not a name
or a medium); a QOM property changed with `qom-set` (the census lists
devices, not their properties); and a NIC link switched off with `set_link`
(a QEMU setting outside the snapshot -- the next lease's health check
`/ping` at least fails on it, as the guest's network is gone). A drive
whose medium is a file of its QEMU process -- under run-qemu.sh's TMPDIR,
which a cold start rewrites, or `snapshot=on`'s temporary overlay -- is
refused when the boot records the baseline, naming the drive: no cold start
could match it, so it would otherwise fail every hand-over and boot every
lease.

Found on the way and fixed: removing a hot-plugged stick renumbers fsN on
AARCH64, and the agent's capture paths held a volume NAME -- every later
`/exec` failed while `/ping` answered. The agent now finds its directory
again by a marker file (and restores a current directory) before each line
(commit 789cfcc9).

**Typing needs the firmware tick.** Ten `sendkey a` into a USB keyboard,
read by a program the agent ran: 0 of 10 arrived with the agent at its
default `always` latency (1 ms tick), 10 of 10 at `--latency firmware`
(twice each) -- the OVMF keyboard hazard of §2.5, not hotplug. A class whose
tests type says `agent_latency = "firmware"` (classes.toml); it is part of
the class key (the start script is staged on the boot disk).

*Not reproduced, 2026-11-12.* The same ten keys, typed into `kbprobe.efi`
run by the agent's `/exec` (X64 under KVM, `--no-ps2`), arrived 10 of 10 in
all 12 runs. The matrix covered the agent built at the commit that recorded
the loss (e78e45e5), the agent before caf31530 (which stopped AXL reading
keys under the Shell), and the current agent. Each ran at `always` and at
`firmware`, with the keyboard present at boot and hot-added over QMP
`device_add`. The control never lost a key, so this does not show that any
change cured the loss: the 11-03 condition is unknown, and its reader
program was never committed. axlvmpool's bare 1 ms tick lost none either.
The `firmware` rule for classes that type stays as a precaution. Nothing
measured now requires it.

### 6.4 Test standards -- for the Rust service, and what the minimal version takes (2026-11-03)

Mike's direction: the Rust service, meant for other UEFI/QEMU projects'
pools too, adheres to -- or improves on -- the standards for test results
and logging rather than inventing its own. Compared (sources checked
2026-11-03):

| standard | what it offers | verdict for the Rust service | the detail taken |
|---|---|---|---|
| JUnit XML | the de-facto results file every CI renders; no formal schema; CTest writes it (`--output-junit`, CMake 3.21+), so does cargo-nextest | EMIT it -- the lingua franca, too thin to be the internal model | `<failure>` (the test said no) vs `<error>` (it could not run) |
| TAP 14 / KTAP | a line protocol (`ok 1 - name`), indented subtests, YAML diagnostics; TAP 14 is a stalled draft, KTAP the kernel's stable dialect | ACCEPT it as the in-guest stream from a test binary to the runner | subtests, and a structured got/want block on failure |
| KCIDB (KernelCI) | a JSON schema: build, test and environment as separate objects; status `MISS` = the harness failed, nothing is known about the code; schema-validated submissions | MODEL the result store and status vocabulary on it | `MISS` vs `FAIL` -- what a pool needs most |
| LAVA (Linaro) | pools of real boards: per-device dictionaries extending device-type templates; scheduled health checks that take a failing device out of service | COPY the health-check idea -- the closest prior art for real hardware | a class's golden health probe, and quarantining a guest or board that fails it |
| cargo-nextest | a Rust runner: test groups with mutual exclusion, setup scripts that export env to tests, leaky-test detection, retries, JUnit | MATCH its runner behaviour | setup scripts ~ a lease handing the test its agent; leak detection ~ the census by path (§6.3 step 2) |
| OpenTelemetry logs and traces | a stable, vendor-neutral data model; Rust's `tracing` exports to it | USE its field names and its trace model | one trace per lease: the guest's serial log, agent calls and QMP operations under one id |
| systemd journal | where a user service's stdout already goes, with severity and structured fields | LOG there (the service is a user unit) | severity prefixes, one JSON object per line |

**Taken now, in the minimal (Python) version:**

1. **A harness-failure status, `MISS`, apart from `FAIL`.** A pool adds
   failure modes the per-test boot never had -- a guest that dies, a lease
   that times out, a restore that fails -- and they must never read as a
   test failure, or the pool makes the suite look flaky. CTest knows only
   pass / fail / not-run, so the lease API reports it as a distinct
   outcome, the runner turns it into a reserved exit code, and the log
   names the cause. Part of the lease API's contract (step 3).
2. **Structured logs from the pool service** (step 4): one JSON object per
   line on stdout, into the journal, with OpenTelemetry field names --
   `timestamp`, `severity_text`, `body`, and attributes such as
   `axl.class`, `axl.lease`, `axl.guest`, `duration_ms` -- so the Rust port
   emits the same records through `tracing` with nothing renamed. Every
   per-lease record also names the lease's holder, `axl.holder` (§6.16).

**Left for the Rust service:** TAP output from the test scripts (no
consumer today; converting the bash suite's `PASS:`/`FAIL:` lines is churn
without a reader); JUnit (CTest provides it once CMake slice 5a lands); a
result database, LAVA-style quarantine, and real OTLP export.

### 6.5 What was built (2026-11-04)

Steps 3-5 of §6.3, as committed. The contracts are the module docstrings
in `test/pool/axlpool/`; this is the map.

- **The service** (`service.py`, `python3 -m axlpool serve`): JSON lines
  over a Unix socket, protocol 2 (`hello` reports the pinned agent of each
  arch). One service per socket and one pool per state directory (flocks); a
  refused start exits 3; under systemd socket activation a refused start
  first answers every queued client `unavailable`. Stop is ordered and
  bounded: connections end (pending leases answered `shutting-down`, held
  ones taken back), then `close()` (one deadline for boots in flight, guests
  stopped and stragglers killed in parallel).
- **The agent is pinned per arch**: the service's tree's build of each
  (`tree_agent`, through that tree's `build-prefix.sh`), or `--agent
  [ARCH=]PATH`; a lease for an arch with none misses `no-agent`.
  `"agent": "tree"` leases the asking tree's own build.
- **Every guest is the pool's child.** A boot through run-qemu.sh ends by
  handing its guest over to a cold start (~0.4 s), so it dies with the pool;
  only one caught mid-boot can outlive a crash, and the next pool's orphan
  sweep ends it. A failed hand-over keeps the slot STOPPED (its snapshot is
  good) and the retry cold-starts it.
- **The client** (`client.py`) and **`axlpool lease --class C --arch A
  test.sh`**: one connection per test; the test gets `Lease.env()` (never
  the token); exit = the test's, 77 for any pool failure (marked
  `AXLPOOL-MISS:` on stderr), 127 when the test cannot start, 128+N for a
  signal while waiting. Signals go to the test's process group. The
  options end at the first word that is not one (`--` still ends them, for
  a command starting with `-`), so an option is never abbreviated (`--cl`
  for `--class` is refused: the split needs its exact name to know whether
  a value follows). Named `axlpool run` until 2026-11-16; the
  rename freed `run` for the one-step command below. The command line is
  a contract shared with the Rust pool (axlvmpool), which builds the same.
- **`axlpool run [options] FILE [ARG ...]`** (2026-11-16): lease a guest
  (`--class`, default `plain`; `--arch`, default the `.efi`'s own from its
  PE header -- COFF Machine 0x8664 X64, 0xAA64 AARCH64 -- or X64 for a
  `.nsh`, known by its name), copy FILE and each `--extra SRC[:DEST]` (DEST
  relative to the share's root, never absolute, with `..` or `:`, never
  FILE's or another's; a copy, never a link) to the root of the lease's
  share, run FILE there through the agent (captured `/exec`, the Shell first
  moved to the share's volume and directory), print its stdout and stderr,
  release. No restore: a lease's guest is clean already (§6.2: every lease
  is restored). Everything after FILE is FILE's, quoted for the Shell; an
  argument holding `"` or `^` is refused (measured: the Shell drops every
  `"` from an application's arguments, and keeps a `^` or not depending on
  what follows it). Anything that is not a `.efi` or `.nsh` -- an old
  `axlpool run -- cmd` call -- is refused, naming `axlpool lease`; so are
  `lease`'s own `--expect-code` and `--keep-files-on-fail`. Exit, as
  Docker's: FILE's status when 0..255; 1 for an EFI error (the high bit,
  named: `hello.efi returned EFI_NOT_FOUND (0x800000000000000E)`) or a
  status over 255; 124 past `--timeout` (default 30 s); 126 when the guest
  could not start FILE (the agent's `not-run`, its load error named); 125
  when `run` itself failed (a usage error, staging, the agent) or the pool
  had no guest (`--miss-exit N` makes that N, e.g. 77 for CTest, and a 77 is
  also marked `AXLPOOL-MISS:`). One line on stderr says each. A `.nsh` whose
  last command was not found reads `not-run` 0xE from the agent
  (axl-shell.h); the script is then looked for in the guest, and found, its
  status 14 stands. SIGINT/SIGTERM/SIGHUP: the guest released, 128+N.
- **`axlpool exec`** (one Shell line through the agent; `--console` for
  uncaptured output), **`axlpool status`**, **`axlpool qmp`** (§6.6),
  **`axlpool units`** (systemd user units: `KillMode=mixed`,
  `TimeoutStopSec` derived from the stop bound, `RestartPreventExitStatus=2
  3`; INSTALLED 2026-11-06 against the port branch's worktree, RE-PINNED to
  the main checkout 2026-11-09 when the pool merged, §6.7 -- generated by
  `python3 -m axlpool units --tree ~/projects/aximcode/axl-sdk --out DIR`.
  The service finds each arch's agent in its tree's `build/<arch>-debug`,
  so after `main` moves the main checkout needs `scripts/axl-build.sh
  ARCH=<x64|aa64> agent` (and `install.sh --arch all --cpp` for the staged
  SDK the suite checks) before its runs are current) and
  **`axlpool resource-spec`** (a
  CTest resource spec, `guest_<class>_<arch>`, CTest-verified). With
  `--socket S` it asks the service first (`{"op": "resource-spec", "tree":
  T}`, the spec checked for CTest's version-1 shape), and computes it from
  classes.toml, saying so on stderr, only when no service answers or the
  service predates the op (`unknown-op`); any other refusal, or a malformed
  spec, is exit 1; so, with `--asked`, is a service that accepts and does not
  answer within 15 s (2 s, and the fallback, without it). The CTest registration passes the socket its run's tests
  lease from -- `AXL_IT_POOL`'s, else the default one, and `--asked` when the
  pool was asked for -- so a service's own classes bound the guests; a run
  with the pool off asks nothing (phase-2 design §4.5.4).
- **Pooled tests** (step 5): a test declaring `guest=<class>` keeps its
  Shell commands in a checked-in `<TestName>.nsh` (`test_use_nsh`); the same
  test runs booted (a generated startup.nsh) or, under
  `run-integration.sh --pool`, on a leased guest: files staged into the
  lease's share, the script run through the agent with its output on the
  console, and TEST_LOG the guest's serial log from the lease's offset,
  streamed as a booted log is (complete up to a crash): through `ts` for a
  foreground run, raw for a background one.
  What a pooled guest cannot give (its own QEMU arguments, a read-only or
  second disk, typed input, other networks) is refused by name. A pool miss
  reruns the test booted (`<name>.pool-miss.log` kept); pooled and booted
  runs are cached apart. `check-test-meta` holds `guest=` to a class, a
  `.nsh` and a `test_use_nsh` call. Eight tests converted; each app that
  hard-coded `fs0:\` now names its files from the Shell's current directory.
- **Measured.** A warm pooled test: 3 s against 6 s (X64) / 10-11 s
  (AARCH64) booted; lease + release overhead 0.12 s. Seven converted tests:
  test work -40% (X64), -60% (AARCH64). The remaining wall-clock limit is
  slots (4 per class for those seven tests).
- **Built once.** The runner records what it pre-built
  (`AXL_PREBUILT_MANIFEST`) and `scripts/axl-build.sh` skips a test's
  identical build: same arch, command-line variables and targets, and the
  same fingerprint (the environment variables the Makefile and cmake/ read,
  derived not listed; MAKEFLAGS; the backend; the tree; the call's own
  prefix's build state). Goals that leave no artifact (`NON_ARTIFACT_GOALS`:
  reports and lint gates; `print-*`) never count. Uncached full suite, no
  pool: wall 1101 -> 978 s, test work 10111 -> 9096 s.

### 6.6 QMP: control and events (2026-11-04)

Every guest is driven over **QMP on Unix sockets** -- filesystem permissions
instead of ports, nothing on the network; the 107-byte socket path limit is
checked at cold start and by run-qemu.sh for its own `--qmp-socket` -- through `qemu.qmp`, QEMU's own client, with a deadline on every
connect and command (`guest.Qmp`).

- **Two monitors per guest.** QMP serves one client per monitor, so
  `qmp.sock` is the one a test (or a person) may use, and `events.sock` is
  the pool's, held open by a listener thread per guest (`_EventLog`).
- **Events.** The guest's own RESET, SHUTDOWN, POWERDOWN and
  GUEST_PANICKED are recorded since its clean state (the record restarts on
  every restore and on the pool's own `system_reset`; the STOP/RESUME of
  the pool's snapshot loads are not the guest's). The health check reads
  them first: a guest that reset itself under a lease (or that a test reset
  over QMP, which the lease contract forbids) is released as REPLACED with
  cause `guest-reset` -- exact, and without waiting out an agent probe --
  and an idle guest that did is never handed out. Not recorded: a reset in
  the moments of a cold start before the listener connects (the probes
  cover it). A listener that cannot connect is logged ("QMP events
  unavailable") and the health check falls back to probes alone. Owed: a
  `guest-panicked` cause (GUEST_PANICKED is recorded; QEMU's default
  panic action exits, so it reads as qemu-exited today).
- **`axlpool qmp [--timeout S] SOCK COMMAND [ARGS-JSON]`** (exit 0 / 1 QEMU
  refused it / 3 no QEMU / 77 inside a lease whose guest-used mark could not
  be set) is the shell's QMP, via `lib/qmp-lib.sh`'s
  `axl_qmp`. The hand-rolled `{ qmp_capabilities; ...; } | socat` pipelines
  are gone from the link-down injector (netload, sshd-start, sshd-sweep --
  verified working alone, with QEMU's x-link-down patch forced off),
  net-gate (which no longer needs socat) and input-modifiers. The three
  tests still on HMP move to QMP as they are next touched.

### 6.7 The pool by default, and the rest of the way (2026-11-06)

**Decided by Mike:** all QEMU verify and test work uses the pool -- reuse an
idle instance, boot only for a machine no class provides. That is what the
pool was built for, and until now it was opt-in (`--pool`), reached eight
converted tests, and no unit run: every `verify.sh` still booted three
guests (x64 units, aa64 units, qloop) and the suite booted for almost
everything. The service is now installed and socket-activated, so it is
always reachable on the development host.

**Step 1 -- the pool is the default (built).**
- `AXL_IT_POOL=auto`: pooled only when the user service ANSWERS
  (`axlpool status`) and serves the arch -- the runner's decision and the
  registration's are the same check, `lib/pool-check.sh ... auto`. A socket
  that merely accepts is not enough: the installed unit is socket-activated,
  so systemd keeps it listening while the service itself has failed. No
  socket: nothing pooled, nothing said. A socket but no service, no agent
  for the arch, or no resource spec: everything boots, and a check that every
  `guest=` test requires SAYS why. Pooled, the pool check stays in AUTO mode,
  so a service that dies mid-run lets the tests miss and boot instead of
  failing them all as an explicit `AXL_IT_POOL=1` / `--pool` rightly does.
- The DEFAULT is a second variable, `AXL_IT_POOL_DEFAULT=auto`, in the
  `base` test preset (inherited by the plain and suite presets): a preset's
  `environment` overrides the caller's, so putting `auto` in `AXL_IT_POOL`
  itself silently turned a caller's explicit `AXL_IT_POOL=1` or private
  socket into auto. The registration reads `AXL_IT_POOL` when it is set,
  else the default. `x64-ci` and `x64-integration` blanked both at first, so
  that CI and a release certification never depended on a developer's pool;
  **reversed by Mike 2026-11-07**: the self-hosted runners on this host use
  the pool like every other run (their own checkout's classes, run-qemu.sh
  and AGENT build -- `AXL_IT_POOL_AGENT=tree`, `axlpool lease --agent tree` --
  so a CI run exercises the commit's agent, not the service checkout's), a
  miss still boots, and a runner with no service -- a hosted one -- boots and
  says so (a passing `integration.pool` check, when `CI` is set). To opt out
  under a preset -- whose default a caller cannot unset -- set
  `AXL_IT_POOL=0` (or `off`): booted, said by a passing check. The runner's
  opt-out is `--no-pool`.
- `run-integration.sh` with no flag is auto, decided AFTER every refusal (a
  refusal comes out alone) and handed to ctest as `AXL_IT_POOL=auto`;
  `--print-ctest` asks no service. `--pool` asks (refuses without it);
  `--no-pool` boots; `--ci` pools as any run does (it was booted and refused
  `--pool` until 2026-11-07). Every real run says which, and why.

**Steps 2-3 -- the unit suite on a pooled guest (built 2026-11-06).** The
whole unit suite runs on a leased guest of the `unit` class with the booted
run's exact assertion count (14909) and no failure: X64 81 s against
101-107 s booted, AARCH64 75 s against ~120 s. What it took:
- **The class** (`classes.toml`): the standard guest plus the TCP peers
  AxlTestNet connects to, as slirp `guestfwd ... cmd:` forwards (`cat` for
  the echo ports, `sh -c 'cat > /dev/null'` for the sink) -- fixed
  arguments, a program spawned per connection, no host port and no server
  for the pool to manage (`run-qemu.sh --guestfwd`); the firmware's 10 ms
  tick (`agent_latency = "firmware"`), which AxlTestNet's latency and
  AxlTestUtil's timer cases assert; and 768M of RAM (`run-qemu.sh --mem`).
- **A FAT volume at fs0, as booted.** The share is virtio-fs, and four
  binaries need FAT with them at its root: AxlTestIO and AxlTestSshdSftp the
  read-only attribute (a delete refused), AxlTestUtil its volume's root,
  AxlTestDriver FAT's names (8.3 aliases). So the generated script makes a
  FAT RAM disk in the guest (`mkrd`, the firmware's own FAT driver),
  copies the staged files onto it, sets the attribute (`attrib +r`, where
  the image build used `mattrib`), and renames the map so the disk is the
  guest's only fs0 (the pool's own disk keeps FS21; `map -d` wants the name
  WITH its colon). The disk is guest RAM -- the snapshot restore after the
  lease discards it -- which is why the class has 768M: at 512M AxlTestFw's
  LZMA compress failed on AARCH64 once a RAM disk existed, and the disk
  cannot shrink below 64 MB (AxlTestSshdSftp's grow cases need the room).
- **Each binary re-enters fs0:\ first**: AxlTestUtil leaves the Shell
  elsewhere, and the next binary's name would not resolve (the agent reads
  that as a script it could not run).
- **One test made topology-independent** (AxlTestUtil): "the first volume
  enumerated is fs0" asserted the firmware's handle order, which is no part
  of the contract -- now "one volume is fs0, and every volume the Shell
  maps is named by its alias"; and its driver_locate cases build their
  expectations from the image's own volume (`axl_app_boot_path`), compared
  exactly -- `axl_driver_locate` now names the volume by the Shell's alias
  verbatim, as the other path functions do, instead of the enumerator's
  lowercase `.name`.
- **The pool re-reads a tree's classes.toml when the file changes** (its
  signature, as for an agent image) -- adding the class needed a restart.

**Steps 3b-4 -- the units pooled per binary, and verify on them (built
2026-11-07).** `verify.sh --only=x64,aa64` with the units pooled: 71-92 s,
both arches green at 14909, no unit boot (against 168-194 s for the one-boot
run beside the gates).
- **One wrapper, two callers** (`lib/pool-or-boot.sh`): a run on a leased
  guest that, on a POOL miss -- the wrapper's, or one the command's own
  harness met, both marked `AXLPOOL-MISS:` -- says so, keeps the miss's log,
  and runs the command booted. The runner's integration tests and the pooled
  `unit.<App>` registration both use it; a command's own 77 stays its SKIP.
- **`unit.<App>` registered pooled** when the tree's pool decision pools:
  each binary under `pool-or-boot.sh --class unit`, one slot of
  `guest_unit_<arch>`, spread over idle guests by ctest.
- **The budget over pooled runs.** Each binary's count file carries its own
  run time (header to footer, `lib/unit-times.awk` -- not the lease, whose
  RAM disk and copy the one boot pays once), how it ran, and the host
  contention its run measured (the booted run's sampler, run off the
  pooled run's sentinel -- the first version never started it, so every
  pooled count said the idle 1.00). The ratchet judges the sum against the
  POOLED budget, 150 s (`test-axl.sh --pooled-budget`; the one boot keeps
  110 s), in whole seconds, each binary scaled by max(its
  contention, `AXL_UNIT_BUDGET_SCALE`), and folds the verdict into its exit
  after the baseline write -- a slow run is not a short one. NOT judged, and
  said (verify's table carries the line, and its verdict names an x64
  budget left unjudged; a failed ratchet's row quotes its FAIL line): a run
  no front end declared a
  scale for -- verify always declares one, while a bare `ctest --preset
  x64-suite` runs the units beside dozens of integration guests, a load a
  run-queue factor does not see all of; a booted binary (its time includes
  a boot); an unmeasured one (no timestamps -- never a 0 s pass); one whose
  contention was not sampled ("-" -- never the idle 1.00); and the aa64
  tree, whose one-boot run skips the budget too.
- **verify takes the registration's verdict.** It hands each full arch run
  `AXL_IT_POOL` (`AXL_VERIFY_POOL`, default auto; 0 opts out) and reads the
  listing back: units with a guest slot are pooled; otherwise it prints the
  registration's own `integration.pool` reason. Its first version decided
  from the socket's existence and would have said "pooled" while every binary
  booted behind a socket-activated unit whose service had failed. The RUN is
  then handed the socket the listing resolved, not `auto` again: ctest
  evaluates the registration afresh, and a service that failed in between
  would otherwise unpool the units silently; given the socket, the run's
  pool check fails instead.
- **A load-dependent bound fixed** (AxlTestLoop): "a defer queued from a
  defer runs on the next iteration" asserted >= 100 links in 50 ms of wall
  time, and failed on x64 once a pooled guest ran beside the gates -- a
  starved vCPU fits fewer links into the window. It now counts the poll ticks
  the window held and asserts >= 20 links per tick (measured ~1,400-1,700
  idle; a loop that waits for the tick manages ~1; sabotage-verified).

**Step 5 -- the quiet slot on a leased guest (built 2026-11-07).**
`scripts/qloop-verdict.sh` (verify's qloop job and CTest's `gate.qloop`, one
copy) runs AxlTestLoop on one leased `unit` guest when the pool serves, so a
full verify boots no guest at all. What qloop is and how it judges:
docs/AXL-Build-System-Design.md §10.14.
- **Registered as the units are:** pooled, `gate.qloop` takes one slot of
  `guest_unit_x64`, is told the socket and requires `integration.pool`;
  verify hands its qloop run the socket its x64 listing resolved (or its own
  `AXL_VERIFY_POOL` mode). A miss runs it booted, through the same
  `lib/pool-or-boot.sh` -- which grew `--timeout N`, bounding the pooled
  attempt (the lease wrapper with it) and the booted run alike, since the
  slot keeps its 300 s hang limit.
- **Settle first** (`axlpool settle`): a released guest's reset runs in the
  background, and the trees' last releases are still restoring when the
  slot starts -- exactly the load it exists to avoid. It waits until no
  guest of the pool, of any tree, is booting or resetting, bounded at 60 s;
  a pool still busy after that is NAMED in the verdict, not waited on
  forever.
- **The witness keeps working:** the lease names its guest's QEMU
  (`AXL_POOL_QEMU_PID`, in `Lease.env()`), and a pooled run samples that
  process's vCPU run delay exactly as a booted run samples its own --
  stopped explicitly, since the guest outlives the run. Read per thread,
  reading to reading: a long-lived QEMU retires idle I/O workers mid-run,
  and a summed reading lost their whole history (it read -59 ms). A run that asked
  for the witness and could not start it says "not measured", never 0 ms.
- **The verdict says where it ran**: "on a leased guest", "booted (no
  pool)", "booted after a pool miss (<reason>)", or "on a leased guest, the
  pool not settled (<what was busy>)".

**The unit-mp pass -- the MP-sensitive binaries on four vCPUs (built
2026-11-14, Mike's approval).** `unit` and `standard` stay one vCPU (their
timing bounds were tuned there), so on them AxlTaskPool, AxlAsync over it and
`axl_cpu_topology` only ever took their no-AP fallback. The second pass:
- **The class** `unit_smp4` (`classes.toml`): `unit` plus `-smp 4`, X64 only
  -- the AARCH64 firmware publishes no `EFI_MP_SERVICES_PROTOCOL`, so its APs
  are invisible to UEFI code (measured: `task-pool-mp-selftest` under
  `-smp 4` reports single-core) and the pass would rerun the fallback.
  `keep = "lease"`, two slots: two short binaries per verify.
- **The binaries** (`test-axl.sh` `TEST_APPS_MP`, published by
  `--list-apps-mp`): AxlTestTask and AxlTestPlatform -- those whose
  assertions DIFFER on four vCPUs. Each is `unit-mp.<App>` (label
  `unit-mp`): `test-axl.sh` with `TEST_SMP=4`, through
  `pool-or-boot.sh --class unit_smp4`, booted `-smp 4` without the pool.
- **The control that the pass SEES the APs.** `TEST_SMP=N` passes
  `--cpus=N` to every binary (`test_expected_cpus`, `test/unit/axl-test.h`),
  and the count-dependent assertions compare against the HARNESS's number,
  never the library's: a task that only completes if it ran beside its
  submitter, one worker per AP, a full pool refusing, the topology's
  totals. Sabotage-verified: the pass booted without `-smp` (so on one vCPU)
  fails 14 assertions across both binaries. `_test_pool_machine_check` holds
  the lease too: the `unit` classes pass with nothing added only when the
  class's `-smp` (`AXL_POOL_CLASS_ARGS`) is `TEST_SMP`.
- **One count, two guests.** Every count-dependent assertion states both
  answers in one `test_check`, so a binary counts the same on each.
  `unit-mp.balance` (`lib/unit-mp-balance.sh`, the `unit-mp.counts`
  cleanup) compares each `unit-mp.<App>`'s count with its `unit.<App>`
  count from the same run, and fails a difference -- the SKIP-balance drift
  the one-vCPU ratchet cannot see, because it never runs the other branch.
  It requires `unit.counts` and depends on those `unit.<App>` tests, so
  `unit.ratchet` consumes their counts after it; beside a one-boot run there
  is nothing to compare with, and it says so (77). Outside the ratchet: the
  baseline stays the one-vCPU count. It runs AFTER every budgeted unit run
  (DEPENDS on each `unit.<App>` and `unit.one-boot`, ordering only): run
  beside them, its four busy vCPUs pushed the pooled budget to 111-113 s
  against 110 s in verify, a cost of ~10 s of x64 wall time.
- **What it found at once:** `axl_async_free` polled ONCE and freed its
  slots, so work still running on an AP lost its done_cb -- the "drains
  pending work" the header promises and `axl_ssh_auth_complete`'s teardown
  order relies on -- and work not yet started would read its freed slot. It
  now waits for every submitted item (`test_async_free_drains`; red on four
  vCPUs before the fix, sabotage-verified after), unbounded but with one
  warning past `AXL_AP_ANSWER_TIMEOUT_US`. The review of that fix found a
  second, older defect: `axl_async_free` from one of the queue's own done
  callbacks ran it twice and faulted in the pool's poll (APs), or wrote to
  the freed queue (one vCPU). The free is now deferred to the end of the
  dispatch that ran the callback (`test_async_free_from_done_cb*`, red on one
  vCPU through AxlMem's quarantine -- the four-vCPU form of the old bug
  faults the guest, so it was not run red). A third: `axl_task_pool_poll`
  kept a slot DONE while its `on_complete` ran, so a nested wait in the
  callback reaped it again -- now claimed (`SLOT_REAPING`) before the call
  (`test_task_pool_poll_reentrant`, `test_async_done_cb_nested_loop`; red
  on four vCPUs, which is the only place it can be -- one vCPU completes
  inside submit). The drain-warning test lowers the threshold to 500 ms
  through `src/task/axl-task-internal.h` (the internal-header seam the 9p,
  fs and console-share tests already use) and the warning itself releases
  the work, so it costs ~0.5 s, not 10. A later library review found the
  drain's own use-after-free: a done_cb it ran that resubmitted (a chain)
  re-armed the idle source on the queue being freed. The queue is now marked
  dying first, so such a submit is refused (`test_async_resubmit_during_free`,
  red on four vCPUs as a clean "not refused" -- the test dispatches the loop
  only once the refusal is seen, since the old code's dangling source would
  fault the guest).

**Step 7 -- background runs and host forwards (built 2026-11-07).** The
largest group the census could not pool -- 49 tests, ~2,500 s of work -- boot
a guest in the BACKGROUND, forward a host port to a server the guest runs,
and drive it from the host. They now pool too (`test-http.sh` first: 224 =
224 assertions, 99 s pooled against 138 s booted).
- **`test_add_port_forward` records, `test_run_background` adds**: on a
  pooled guest each pair becomes a QMP `hostfwd_add net0` on 127.0.0.1 (no
  test connects through another host address), the test's `.nsh` runs through
  the agent in the background (`axlpool exec --console`), and its serial log
  streams into TEST_LOG as a booted guest's does. A forward QEMU refuses -- a
  held host port -- answers a reason instead of `""`, and is the test's FAIL.
- **The agent moved to guest port 4747**: 22 tests serve on 8080 (and 8443,
  2222, 7000, 5640...), which the agent used to hold.
- **Forwards live OUTSIDE the snapshot** (measured: one survived a
  snapshot-load), so the pool removes every forward but the agent's before
  any reset (`Guest.drop_forwards`, checking QEMU's answer), or a lease's host
  port would stay bound into the next.
- **A snapshot class's release does not ask the agent**: a background test
  leaves its server running and the agent inside it, so its /ping timed out --
  the guest was killed, and the wait cost ~10 s of every such test's own time
  (measured: 16 ms idle, 10,023 ms busy). QEMU, a guest reset and the vCPUs
  are still asked over QMP; a snapshot restore replaces all guest state, the
  agent with it, and restore() waiting for the agent to answer is the real
  health check. A restore that fails retires the guest (the pool log says so).
- **A pooled test runs on the machine its booted twin gets.** Two gaps
  found by converting timing tests, both closed: (1) the agent's 1 ms tick
  (agent_latency "always") stayed in force while the test's program ran --
  ~0.15 cores idle against 0.02 booted, and back-off timing changed; the
  agent now drops to the firmware's tick while it runs a line and restores
  its own between lines (probe: timer-res-selftest's PERIOD reads 10000 in a
  line, the agent's /ping stays under 5 ms between). (2) run-qemu.sh's default
  NIC is virtio-net, a booted X64 test's an e1000 with QEMU's iPXE ROM: the
  `standard` class (and `unit`, inheriting) now takes `--nic-model e1000` on
  X64, so the e1000/iPXE paths stay tested wherever the pool serves.
- **No QEMU is the test's to kill**: TEST_QEMU_PID is EMPTY on a pooled
  background run -- `kill 0` would signal the test's own process group, and
  `kill -0 0` always succeeds. `test_guest_stop` ends a run either way;
  a test that polls the guest's liveness, types input, or starts a second
  background run stays booted (the second is refused by name).
- **An exec that ended is decided at once**: the wait loop sees the
  background exec gone, drains the stream, and turns a 77 into a pool miss
  (the test reruns booted) instead of "the server did not start" after the
  whole wait.

**Step 8 -- every boot onto the pool: the backlog (Mike, 2026-11-07: "make
sure we don't lose the work tasks necessary to migrate all of the QEMU boots
to the guest pool").** Measured by the TIMING lines (§6.8) over one full
uncached X64 suite: **425 booted guest runs against 54 pooled**; booted guest
time is 72.6% of the suite's 7,264 s of test work, pooled runs 10.1%, the
pool's lease + release ~0. Biggest first; tick each off here:
1. ~~**~70 tests call scripts/run-qemu.sh directly**~~ -- **mechanism DONE
   2026-11-08 (§6.9)**: run-qemu.sh's pooled mode, a mid-lease restore, the
   `plain` class. First batch, 16 tests converted by `guest=plain` alone,
   every pass count equal booted and pooled on each declared arch:
   cxx-hosted, exit-status, libc-stdio, cxx-exceptions, libc-alloc, netdiag,
   pk-verify, cut-tr, stack-guard, bss-probe, time, tool-help, cxx-iostreams,
   jose-cc, host-toolchain, lsproto (runner wall over the 16 on X64: 149 s
   booted -> 90 s pooled, two of them waiting for a fresh plain guest's
   boot; AARCH64, the 11 that run there: 232 s -> 75 s). test-time is
   declared arch=both but runs X64 only, so on AARCH64 it boots inside its
   lease.
   Stay booted, each for its reason: shell-status, ~~timer-resolution~~
   (pooled 2026-11-08 on `plain_firmware`, the plain machine with the
   firmware's own tick: its script names the tool relatively, `@echo -off`
   first), flushfail-tools, ramdisk-map (their --nsh lacks `@echo -off` or
   names fs0:); tool-redirect-pipe and jose (slower pooled: their file I/O on the
   virtio-fs share outweighs the boot); cpu-idle (measures the host CPU of
   run-qemu.sh's own QEMU); workload-gate (its 1 s budget assumes a boot);
   net-config (reconfigures the NIC the agent talks through); lsacpi,
   task-pool-mp, cpu-replay, mac-replay, no-gpu (machine options).
   Second batch (2026-11-08), `guest=plain` alone, pass counts equal booted
   and pooled: tool-version (5, both arches), kbtune-driver (14, both),
   nic (X64; three calls, each on a restored guest -- item 8's multi-boot
   for free). Every other unconverted caller boots by an option §6.9 does
   not pool, so it is in an item below or stays booted: `--gpu`
   (console-text-mode, console-reshape, gfx-mode, gfx-present, compositor,
   cursor, mkfixture-post -- item 10), `--mount` (volume-map, tar-fat,
   shell-launcher-fallback; json-corpus and tar POOL since 2026-11-29 on the
   mount class, §6.12), `--background` /
   `--serial-socket` (console-readline, tar-ctrlc, input-*, axbench-ctrlc,
   yield-ctrlc, old-shell -- both POOL since 2026-11-14, §6.12: axbench-ctrlc
   and yield-ctrlc converted; tar-ctrlc on the mount class since
   2026-11-29), `--qemu-arg` (item 9's machines), a screenshot
   or held key (kbtune-bounce, sendkey-*); ~~**tools** names `fs0:\` in its
   case commands~~ -- **tools and flushfail-tools DONE 2026-11-09**
   (`guest=plain`): the cases name their files relatively, and the flushfail
   driver seeds its source in the Shell's current directory; tools' legacy-
   shell half (`--shell`) boots, as designed. ramdisk-map stays booted: the
   boot volume's map is its subject.
2. ~~**12 background tests whose startup ends in `reset -s`**~~ -- **9 DONE
   2026-11-07**: http-free-in-handler, http-rebind{,-storm,-churn,-load,
   -multi}, socket-rebind-load, ws-held-101, service-reload. The trailing
   reset only powered the booted guest off (test_use_nsh appends it); the
   `stall` before it stays, so the binary's last serial bytes (its leak
   verdict) drain into the log before the pooled exec ends and the stream
   stops. rebind-multi's own `-netdev` was exactly
   test_add_port_forward's two pairs; service-reload's launcher named its
   replacement at `fs0:\` and now names it beside itself
   (`axl_app_image_dir_path`). Left booted: **http-teardown-hooks** boots
   four times, a fresh guest per scenario (item 8); **tcp-close-pending**
   captures the wire with a `filter-dump` on net0, and **tcp-close-armed**
   that plus the X64 debugcon -- a machine the standard class does not give
   (a `filter-dump` could be added over QMP `object-add`; the debugcon
   cannot be added after boot). **tcp-close-pending DONE 2026-11-09**:
   `test_add_net_dump FILE` is the filter-dump on net0 -- booted a `-object`,
   pooled a QMP object-add before the run and object-del at the stop and in
   test_cleanup (a filter lives outside the snapshot; one a SIGKILLed test
   left behind is deleted before the next add, but keeps writing until then
   -- the pool's release should drop `axl_dump*` objects as it drops
   forwards: a service change, not made). tcp-send-cancel, booted for its
   X64 debugcon (item 5's decision), pools since every pooled X64 guest has
   one (see "A debugcon on every pooled X64 guest").
3. ~~**driver-http**: needs "keep the guest up after the script returns" on a
   pooled run (a harness gap).~~ **DONE 2026-11-09**: the gap was on the
   BOOTED side -- test_use_nsh always appended `reset -s`. `test_use_nsh
   --keep-up` ends a booted startup at the Shell prompt; a pooled guest stays
   up after the agent's run anyway. driver-http reads its bring-up lines from
   the clean log (a pooled background stream stamps each line, a booted
   background log does not).
4. ~~**9p-server**: its selftest writes `fs0:\9pexport`, not writable on a
   pooled AARCH64 guest -- make the export root configurable.~~ **Stays
   booted (2026-11-09, measured)**: with the export moved into the run's
   directory, its seed failed on both arches -- the long-name case's
   240 x U+20AC name is 720 bytes of UTF-8, past Linux's 255-byte NAME_MAX on
   the virtio-fs share (FAT takes it). The change was not kept.
5. ~~**test-sum**: on a pooled AARCH64 guest the firmware's VirtioFs lookup
   debug lines land unterminated in the serial log for its 8,158-character
   name.~~ **DONE 2026-11-09** (`guest=standard`): every AARCH64 guest has a
   debug UART now -- see "A debug UART on every AARCH64 guest" below.
6. **webdav-fs, webdav-inplace**: read and set the FAT image with mtools on
   `$TEST_DISK` -- need a share-based equivalent. (webdav-fs is the longest
   test in the suite, 165 s.)
7. ~~**net-latency**: boots through run-qemu.sh per measurement.~~ **DONE
   2026-11-16** (`guest=plain_firmware`, the class that keeps the firmware's
   10 ms tick its FIRMWARE control and ready/done periods measure): each
   measurement is a pooled `run-qemu.sh --background --hostfwd auto:7777`
   (§6.9, "`--hostfwd` pools"), its CPU-wait witness read from
   `GUEST_QEMU_PID=`.
8. **Harness DONE 2026-11-09**: a common-test.sh test that runs more than
   once in one lease gets a fresh machine and disk per run, as each boot is
   -- every run after the first restores the guest first (`axlpool restore`;
   a rebuilt image's test_build_image restores, then replaces the share's
   files), streams the console from there, and re-adds its host forwards
   (the restore drops them). A background run may follow a stopped one
   (test_guest_stop); one while another is live is refused. http-teardown-
   hooks (four background boots) converted this way. sd-sibling and
   service-teardown-fail stay booted (a volume-root `\drivers\` search, a
   reset), netload too (item 9).
   **~20 multi-boot tests** (netload, cxx-hosted, exit-status,
   console-device-errout, service-teardown-fail, cpu-idle, shell-status,
   sd-sibling, cxx-exceptions, ~~nic~~ (item 1), tools, workload-gate,
   libc-stdio, ramdisk-map, net-config, cpu-replay, mac-replay, libc-alloc,
   lsacpi): often one machine booted N times -- one .nsh, or one lease per
   phase.
9. **~21 custom machines** (lsusb, cpu-topology, cpu-simd, gfx-simd,
   nic-driver-name, shell-buffer-growth, ~~stderr-stale~~ (item 13),
   task-pool-mp, tpm*,
   mkfixture*, ata, nvme, scsi, smart, spd, i2c, ipmi*): one-off classes
   (`extends = "standard"`, their own args, `keep = "lease"`), per §6.2.
   **Mechanism DONE 2026-11-08** (§6.9, "The machine is compared"): a
   run-qemu.sh call or a common-test.sh test pools on a class whose machine
   is exactly its own. Converted, pass counts equal booted and pooled, no
   miss: task-pool-mp (`smp4`, both arches), ata and scsi (`ata`, `scsi`:
   their scratch disk images became QEMU `null-co` drives -- zeros of a fixed
   size, no file -- so the machine is the same every run), mac-replay
   (`mac_replay`; axl-emulate's run and the direct one each on a restored
   guest), ipmi and ipmi-ssif (`ipmi_kcs`, `ipmi_ssif`: the standard guest
   plus the BMC simulator; their inline startups moved to `.nsh`). Stay
   booted, each for a measured reason written beside it: **nvme, smart**
   (QEMU's nvme device is not migratable -- the class's snapshot-save
   refused it); **cpu-replay** (on its replayed qemu64 model the agent's
   network bring-up fails, so the class never came up); **tpm, tpm-seal**
   (a swtpm per run, whose state a snapshot does not hold); **cpu-topology,
   cpu-simd, gfx-simd, lsacpi, netload** (several machines in one test --
   a lease is one class; splitting them, or leasing several classes per
   test, is an owner decision); **nic-driver-name** (asserts the whole NIC
   set, which the agent's NIC would join). Left: **i2c, spd, mkfixture-spd**
   -- their SMBus EEPROM is `mem-path=$PROJECT_DIR/test/data/...`, an
   absolute path; classes.toml has no tree-relative form, and the class key
   does not cover a `mem-path` file (klass.py `_loaded_files`) -- both a
   change to the service's code.
10. **~23 GPU / screenshot / typed-input tests** (console-device-*, kbtune*,
    stderr-row, sendkey*, yield-ctrlc, input-*, gfx-*, compositor, cursor):
    a GPU class, and input over the lease's QMP socket. **The GPU half DONE
    2026-11-08**: the `gpu` class (`--gpu`) runs console-text-mode,
    console-reshape, gfx-mode, gfx-present, compositor and cursor on both
    arches, and `fixture_net` (`--bridges --gpu`, run-qemu.sh's own NIC)
    mkfixture-post -- pass counts equal booted and pooled. Left: the
    screenshot and typed-input ones (`--screenshot`/`--sendkey`/`--holdkey`
    still boot: run-qemu.sh's pooled mode drives neither over the lease's
    QMP yet).
11. ~~**~30 sshd/ssh background tests**~~ -- **the 20 behind `hostile_boot`
    DONE 2026-11-08**: lib/ssh-hostile-lib.sh generates its startup with
    `test_use_nsh_text` (staged files named relatively) and every test that
    reaches it declares `guest=standard`; pass counts equal booted and pooled
    on both arches. Two harness pieces came with it: `test_guest_running` and
    `test_guest_qemu_pid` (common-test.sh), because a pooled run's
    `TEST_QEMU_PID` is empty -- `kill -0 ""` read the guest as gone and the
    zero-window CPU sample read no process; and check-test-meta accepts a
    generated script when the test CALLS the lib function that generates it
    (sourcing the lib alone does not count). Left: the sshd-* tests (their own
    startups; the link-down and multi-NIC ones stay fresh or get classes).
    **The sshd suites' pass of 2026-11-14** (§6.12, "The sshd suites on a
    lease"): sshd-edit and sshd-sftp converted (sftp's tree on a TEST_DISK2
    stick); sshd-console and sshd-lifecycle split, the
    pooled part leasing and the part that needs its own machine booted
    beside it; the rest keep a booted guest, each with the pool feature or
    the test-side change it waits for written in its header.
12. **~16 tests whose subject IS the boot** (service-stage-*, old-shell,
    crashhandler, shell-launcher*, boot-path, volume-map, tar-fat,
    net-no-ipxe-autoload, run-qemu-reboot): stay booted by design --
    `guest=none`, each with its reason written beside it.
13. ~~**common-test.sh tests with an inline startup**~~ (`test_set_startup`,
    no machine of their own) -- **17 DONE 2026-11-08**: the startup moved to
    a checked-in `<test>.nsh` run by `test_use_nsh` (arguments as `%1`..`%4`,
    files named relatively), `guest=standard`; a hand-written
    `-device e1000 -netdev user` pair became `test_add_network` (the same
    pair booted on X64, the class's NIC pooled). Pass counts equal booted
    and pooled, no miss -- both arches: 9p 30, cxx-driver-ctors 17,
    hello-minimal 5, minimal-log 6, service-reload-fail 6,
    service-reload-stuck 4; X64 only: console-mirror 17, driver-leak 9,
    echo-client 3, tcp-multi-transmit 3, sntp 2, udp 4, tcp-connect-rtpl 3,
    net-tools 18, https-client 3, http-async 11, redfish 13 (redfish's
    startup had no `reset -s`, so its booted guest idled to the 60 s limit;
    test_use_nsh's reset ends it). driver-leak-test loaded
    `fs0:\driver.efi` (3 of 4 phases failed pooled) and now names it beside
    itself (`axl_app_image_dir_path`), as reload-svc does. Boot removed, as
    the booted runs measured it: 74.6 s on X64, 62.6 s on AARCH64.
    Left booted, each for its reason: **i2c, spd, mkfixture-spd, ipmi,
    ipmi-ssif** add a device (an SMBus EEPROM, the BMC simulator -- item 9);
    ~~**stderr-stale** the debugcon~~; **tcp-send-cancel** a `filter-dump` on
    net0 (as tcp-close-pending); **9p-tool-serve** types into the guest
    (`test_send_stdin`, item 10); ~~**sshd-stuck** drives sshd's fault
    hooks, which read fixed `fs0:\sshd-fault-*` files~~; ~~**vmedia-reads**
    -- its driver publishes `AXLVM:` as a copy of `fs0:\vm\`~~; **efi-pack,
    efi-pack-drivers, image-path, service-pin-path** assert or pass paths
    rooted at the volume (`ARGV[0]=fs0:\sub\...`, `<vol>:\app\...`,
    `driver_path` pins at `fs0:\`) -- the paths are their subject;
    ~~**console-mirror-edit** has the child Shell's `edit` write
    `fs0:\mtxt.txt`, which on a leased guest is the pool's own disk~~.
    **The four struck through DONE 2026-11-16**, each now naming its files
    in the run's own directory (`fs0:\` booted, the lease's directory
    pooled), and each with its old fixed path turned into a test failure
    (a sabotage putting it back fails the pooled run): **sshd-stuck**
    (`standard`, both arches) -- its script names the trigger files
    relatively, and the test-only `sshd-test-hook.c` (linked into sshd-t.efi
    alone; shipped sshd's test points stay the weak stubs) looks them up in
    the directory that was the Shell's current one when the image first
    reached a test point, kept for later points: the driver is loaded from
    a buffer embedded in the launcher, so it has no load directory of its
    own. A point reached from a TPL_CALLBACK tick would read the share on a
    lease -- VirtioFsDxe takes no TPL lock (§6.12) -- and sshd-stuck reaches
    none (recv-stats needs a connection that received; the console
    device's release needs the Shell to exit); sshd-linger, which does, stays
    booted. **vmedia-reads** (`standard`, both arches) -- its driver copies
    the `vm\` directory beside its own image (`axl_app_image_dir_path`), and
    the script `load`s it relatively. **console-mirror-edit** (`standard`,
    X64) -- AxlTestNet names `mtxt.txt` beside itself, by its full path for
    the child Shell, whose current directory is its own; and a new host-side
    check reads the saved file back from the run's directory, exactly
    (UCS-2LE with a BOM, no line end): the guest's own read-back passed
    pooled with the OLD fixed path, writing the pool's disk. **stderr-stale**
    (`debug_ovmf`, a new X64 class: the standard machine on run-qemu.sh's
    `--firmware debug`, find_debug_ovmf's build, 2 slots; on a host without
    one the test SKIPs before it leases, as before) -- its control is
    now DxeCore's line for the RUN's own load of `stderr_tick-dxe.efi`, which
    a lease's part of the debugcon log holds and a boot-time line would not
    prove. Its library sabotage (the cached Shell StdErr kept after the
    Shell freed it) fails it pooled.

**Backlog pass of 2026-11-09 (items 1-3, 8-10), and what is left.** 26
backlog tests converted or given a measured permanent reason (above, per
item); 17 still say `not converted yet`: the screenshot/typed-input ones
(console-device-fbcon, -fbcon-life, -input, -takeover; kbtune, kbtune-bounce;
sendkey-load, sendkey-render -- run-qemu.sh's pooled mode does not drive
--screenshot/--sendkey/--holdkey over the lease's QMP yet), the four webdav
tests (item 6), net-latency (item 7), i2c/spd/mkfixture-spd (an absolute
mem-path) and test-sum (item 5). Full uncached suites at the end, pooled:
X64 325 passed, 5 failed, 1 skipped (json-corpus); AARCH64 148 passed, 4
failed, 1 skipped -- at a host load of 30-37 on 12 cores (other agents' runs
alongside). Two failures were this pass's own and are fixed
(test-timing-lines' fake lease ran twice without a restore stub;
test-pool-resource-spec pinned the old class list and hyphenated names); the
other seven (X64 net-latency, console-device-fbcon-life, http-throughput,
timing-lines' boot-time bound; AARCH64 ssh-admission, sshd-keys, ssh-rekey)
are timing/count bounds under that load and passed rerun alone, pooled.

**Every guest accounted for: `guest=none` and the lint (2026-11-08).** A
test that launches a guest now declares either the class it runs on or
`guest=none`, with a `# guest=none: <why>` header comment; `make
check-test-meta` (lib/discover.sh `--lint`) fails a test that launches a
guest with neither, a `guest=none` with no reason, and a `guest=none` on a
test that launches nothing (stale). "Launches" means a guest launcher, real,
stubbed or dry-run (so the harness tests that drive run-qemu.sh against stubs
carry `guest=none` too, saying so): `test_run_foreground` /
`test_run_background` / `test_timing_begin`, a `"$DIR/scripts/<name>"` word
for run-qemu.sh or a shipped script wrapping it (ssh-demo.sh, axl-emulate,
profile-qemu.sh, show-it.sh, console-visual.py) or a `RUN_QEMU` variable,
`qemu-system-*`, `"$TEST_QEMU_BIN"` / `"$QEMU_BIN"` or the test's QEMU
command array, and the pool's own `test/pool/*-cases.py` -- in the test or
any `lib/*.sh` it sources (through `$(dirname "$0")`, `$SCRIPT_DIR` or
`$TESTS_DIR`); a launcher in a comment, run-qemu.sh's path written, hashed or
listed, or lib/discover.sh's own pattern, is not one (each pinned, with
controls, in test-discover-selftest.sh). It is a superset of what
lib/timing-report.py sorts a log by. Every consumer that leases, labels or
registers by class asks `test_meta_pool_class`, for which `none` is no
class. 141 tests were tagged when the lint landed; a reason beginning "not
converted yet (... item N)" is a backlog entry above, the rest are the
decisions. `grep -l 'guest=none: not converted' test/integration/test-*.sh` is the
remaining backlog.

**A script whose last status is 0xE booted quietly -- fixed (2026-11-08).**
The agent reads a script whose last status-setting command returned 0xE (a
`type` of a missing file followed by an `echo`, which sets no status; an app
returning 14) as `not-run` -- the 0xE row of include/axl/axl-shell.h, the
safe direction for the API's own callers. For the harness it was the unsafe
one: `axlpool exec` exited 77, and both common-test.sh's pooled runs and
run-qemu.sh's pooled mode took that for a pool failure and reran the test
booted, so any converted test with such a script silently stopped pooling
(test-9p-tool, whose last failing command is a `type` after `umount`, was
found this way: pool miss on both arches). Now common-test.sh gives the agent
a wrapper, `axl-pool-run.nsh` (`if not exist <script>` -> a marker, the
test's line, `@cd .`), and run-qemu.sh ends its generated script with `@cd .`
-- the one silent command that sets `%lasterror%` to 0, as a boot's
startup.nsh discards the status. What the wrapper would hide, the test's own
script missing on the guest, it reports itself (`AXL-POOL-NO-SCRIPT`), and
common-test.sh turns that back into the pool miss it is. Pinned by
test-pool-script-status-qemu.sh (real lease), a `notfound` case in
test-run-qemu-pooled-qemu.sh, and the wrapper's bytes and the marker's miss
in test-run-qemu-pooled.sh; each confirmed failing before the fix and caught
by sabotage after.

Third batch (2026-11-08), pass counts equal booted and pooled, no miss, both
arches: 9p-tool 15 (its files named relatively, `9p: wrote 18 bytes to
got.txt`), heap-release 47, console-device-hold 12. Two of heap-release's
children ran their own child at `fs0:\` and now name it relative to the
Shell's directory, as the observer names them (axl_app_image_dir_path does
not resolve in an image the observer launched -- measured); childrun's entry
fails by design, so its heap check alone passed with a child that never ran
-- it now says so and the test counts 11 child runs (sabotaged: caught).
console-device-hold's driver reads `busy.nsh` beside its image. **test-sum
stays booted** (item 5): converted to a generated script, it passes pooled on
X64, but on a pooled AARCH64 guest the firmware's VirtioFsDxe prints a DEBUG
error for its 8,158-character name (ENAMETOOLONG from the host) on the
console UART, truncated at 256 bytes with no newline, and the tool's next
line lands after it. Measured cause: AARCH64 firmware DEBUG output shares the
console UART; with a SECOND `-serial` the bundled edk2-stable202408 firmware
sends DEBUG to it and the console stays clean (X64 already sends DEBUG to the
0x402 debugcon). The fix is a debug UART on pooled AARCH64 guests, with the
pooled ASSERT checks reading it -- **done 2026-11-09, and for booted runs
too** (next paragraph).

**A debug UART on every AARCH64 guest (2026-11-09).** Booted and pooled
alike, every AARCH64 guest gets a second serial port for the firmware's DEBUG
output -- `qemu_fw_debug_uart` in axl-common.sh, the one place both
run-qemu.sh (`finalize_qemu_cmd`, every launch mode) and common-test.sh
(`_test_fw_debug_uart`, every launch of TEST_QEMU_CMD) take it from -- so the
console UART carries no DEBUG output. X64 is unchanged: OVMF sends DEBUG
to the 0x402 debugcon, and no X64 class key moved. The order is the contract:
on `virt` the UARTs follow `-serial` order, so the debug one comes after the
console's, and a `-nographic` launch spells its console out first
(`mon:stdio`, or `stdio` when -monitor/-mon/-qmp took the monitor -- QEMU's
own rule, system/vl.c), since any explicit `-serial` drops the one -nographic
would add. Where it is written: a pooled guest's `$STATE_DIR/firmware-debug.log`
(run-qemu.sh `--state-dir`), beside its console; a booted run's
`<serial-log>-firmware-debug.log`, `--debugcon FILE` (which on AARCH64 had
made QEMU fail -- `virt` has no ISA bus), else the run's temp dir;
common-test.sh's `TEST_FW_DEBUG_LOG`, `$TEST_TMPDIR/firmware-debug.log` or
TEST_QEMU_DEBUGCON. The chardev appends (`append=on`): a pooled guest's cold
start relaunches the recorded argv and must not truncate what a lease reads
from an offset (measured: the boot's lines survive the hand-over), while each
booted launch truncates its own. No service change: guest.py records the
real argv. A pooled test streams the guest's log from the offset at its run's
start into TEST_FW_DEBUG_LOG; a lease whose guest has no such log is a pool
miss, never a blind pass -- in common-test.sh and in run-qemu.sh's pooled
mode alike (there the run boots, saying why). A pooled guest's log only
grows, across leases and cold starts; at ERROR level it is a few KB a boot.

The readers moved with it, each proven to SEE an assert: common-test.sh's
DXE-core guard reads TEST_LOG and TEST_FW_DEBUG_LOG (a debug log asked for
and not written fails); `test_check_firmware_asserts` checks the debug UART
on AARCH64 -- its CONTROL is that the boot wrote there (pooled: the guest's
whole log), because the bundled AARCH64 firmware logs at ERROR level and
prints no load lines (so it depends on the firmware logging something at
boot; test-fw-debug-uart-qemu.sh pins the routing on a line the test itself
causes); when a run hit an ASSERT or a CPU exception, run-qemu.sh prints the
debug UART's log after its output as `[firmware-debug] ...`, booted and
pooled, so a caller grepping its output (task-pool-mp) still sees one, and
common-test.sh appends it to TEST_LOG on an exception. That last one was the
review's catch: an AArch64 exception's header is the console's
(SerialPortWrite) but its registers, backtrace and stack dump are DEBUG, so
they had left every log a test reads; test-harness-exception-qemu.sh now
pins the `ELR` line in the log on AARCH64, booted and pooled. Real-firmware controls: re-adding the
TCP Cancel on an armed Transmit gave tcp-send-cancel on AARCH64 `PASS: no
firmware ASSERT on the serial log` and `FAIL: no firmware ASSERT on the debug
UART` (`ASSERT [TcpDxe] ...LinkedList.c(594)`) -- the console check alone
would have been blind; re-adding the driver start-failure double free gave
service-startfail on AARCH64 the DXE-core guard's `*** FAIL` on an `ASSERT
[DxeCore] ...Pool.c(721)` that only the debug UART carried; test-fw-debug-uart-qemu.sh pins the routing on a real
guest through both harness paths, booted and pooled; test-fw-debug-uart.sh
pins every launch mode's `-serial` order against a stub QEMU. efi-pack and
stderr-row dropped their filters for DxeCore's "Error: Image at ... start
failed" line, which no longer reaches the console. test-sum pools
(`guest=standard`). **tcp-send-cancel stayed booted**: its X64 half needed
a debugcon, which a pooled X64 guest did not have (it cannot be added after
boot), and `guest=` names one class for both arches -- until the next
paragraph gave every pooled X64 guest one.

**A pool's class keys are cached per tree until `revalidate`** (pool.py
KEYS): a run-qemu.sh change that alters a guest's argv is not seen by a
running service until the tree is revalidated (or the service restarts) --
measured here, the first pooled AARCH64 lease after the change was a guest
booted before it, which the harness turned into a pool miss. `axlpool`
has no CLI verb for it; `PoolClient().revalidate(tree)` retired exactly the
five AARCH64 classes and no X64 one.

Full uncached X64 suite after these two commits: 330 passed, 0 failed, 1
skipped (json-corpus: no corpora), no pool miss; and no test without a
`guest=` recorded a booted run -- the lint's claim, checked against what the
run did. One pooled attempt of console-device-hold timed out at its 40 s
limit (41.3 s, its HOLD-RELEASED never seen) under the suite's 12x packing
and passed on the retry in 7.9 s; six isolated runs, pooled and booted on
both arches, never did. Explained 2026-11-09 (next paragraph): the test is
booted again.

**A debugcon on every pooled X64 guest (2026-11-09).** OVMF sends DEBUG
(ASSERTs included) to the isa-debugcon at I/O port 0x402, and probes the
port first: with no such device it writes nothing, so a pooled X64 guest's
firmware ASSERT showed only as a hang and a timeout, and a test that asked
for the capture (TEST_QEMU_DEBUGCON) could not pool. Every pooled X64 guest
now has it: `qemu_fw_debug_uart` -- the AARCH64 helper, now both arches --
gives X64 `-chardev file,id=axl_fwdebug,path=<file>,append=on -device
isa-debugcon,iobase=0x402,chardev=axl_fwdebug` (`-debugcon file:` cannot
append, and a cold start replays the recorded argv). run-qemu.sh adds it to
an X64 launch with `--state-dir` -- the pool's launch, so the log is the
guest's `$STATE_DIR/firmware-debug.log`, where the AARCH64 one is -- and the
dry run lists it, so every X64 class key moved. Everything downstream is
the AARCH64 path with the arch gate removed: a lease with no such log is a
pool miss in common-test.sh and a boot (saying why) in run-qemu.sh's pooled
mode; the run's part is streamed or sliced from the offset at its start
into TEST_FW_DEBUG_LOG and `<serial-log>-firmware-debug.log`; the DXE-core
guard reads it; `test_check_firmware_asserts`' pooled X64 CONTROLs are its
MARKER (`TcpDxe`) in the guest's whole log, whose boot loaded it, and a
`Loading driver at` line in the run's own part (DxeCore logs every image
load, the run's app included) -- so a stream gone blind fails rather than
passing the ASSERT check over nothing, which AARCH64's ERROR-level firmware
cannot offer; run-qemu.sh
prints a pooled run's part as `[firmware-debug] ...` when it holds an ASSERT.
TEST_QEMU_DEBUGCON is no longer refused on a lease. A booted X64 guest keeps
its default (no port); one that asks (TEST_QEMU_DEBUGCON) gets the same
helper, so its debugcon is read by the same guard. run-qemu.sh's booted
`--debugcon FILE` is unchanged (plain `-debugcon`, nothing printed), and its
pooled mode still boots for `--debugcon`: what that option is for,
gdb-syms.py, needs every module's load line, which are the guest's boot's,
not a lease's.

Proven on real guests: test-fw-debug-uart-qemu.sh on X64 pooled finds
DxeCore's "Error: Image at ... start failed: Compromised Data" once in the
common-test.sh log and once beside run-qemu.sh's --serial-log, and booted,
once in a `--debugcon` file; dropping the `-device` from the pool's argv
(revalidated) failed both pooled checks, and so did blinding either reader's
X64 path. Re-adding the TCP Cancel on an armed Transmit gave
tcp-send-cancel, pooled on X64, `PASS: no firmware ASSERT on the serial log`
and `FAIL: no firmware ASSERT on the debugcon` (`ASSERT ...LinkedList.c(594):
!IsListEmpty (Entry)`). **tcp-send-cancel pools** (`guest=standard`, both
arches; its commands moved to test-tcp-send-cancel-qemu.nsh, its filter-dump
to `test_add_net_dump`). stderr-stale and tcp-close-armed were booted for
the same debugcon and could now be tried pooled -- not done here.
(stderr-stale pools since 2026-11-16, on the `debug_ovmf` class: §6.7 item
13.)

Class keys: `PoolClient().revalidate(tree)` on a service holding a booted
X64 and AARCH64 standard guest retired exactly `standard/X64` -- each time
the X64 argv changed -- and no AARCH64 class.

THE COST, measured (owner's decision whether a booted X64 run gets it by
default): a booted X64 run to app exit (run-qemu.sh, the standard machine,
exit-status-selftest), 10 boots each way interleaved, host load 2.6-3.2 on
12 CPUs: **2.08 s without the port, 3.66 s with it** (boot=, means; wall
2.23 / 3.83 s) -- +1.58 s, +76 %, for 148-150 KB of DEBUG output: ~10.5 us a
byte (a VM exit and a one-byte file write each). A pooled guest pays that
once at its boot; a lease pays only for what the firmware prints during its
run. Measured over the full pooled X64 suite (below):
147 X64 leases and 23 X64 guest boots wrote ~6.0 MB to the guests' logs, of
which ~3.5 MB is boots (~150 KB each); the rest, ~2.5 MB, is ~17 KB a lease
(a few hundred KB for the heaviest guests) -- ~0.18 s a lease and ~26 s of
the suite's 7,663 s of test work at 10.5 us a byte (an estimate from bytes
and the booted per-byte cost, not an A/B of the suite), plus ~1.6 s on each
pool boot, which a lease waiting for a fresh guest pays.

Full X64 suite on a private pool from this tree (cache ON, -j 16): 341
passed, 0 failed, 1 skipped (json-corpus: no corpora), no pool miss;
yield-ctrlc (guest=none, booted, no debugcon in its argv) passed on its
retry. AARCH64 (same pool): 152 passed, 1 failed, 1 skipped
-- the failure net-latency (guest=none, booted, an AARCH64 guest this change
does not alter) on a timing bound (first exchange 21 ms against 15) under
13x packing; alone it passed 26/26.

**The share cannot take a read from a timer callback (2026-11-09).**
console-device-hold failed pooled in CI (run 42578726165) the same way, and
locally 12 of 78 pooled X64 runs under load (16 busy loops beside 6
concurrent runs), 0 of 12 without the busy loops (host load ~25 from other
work). Each hang: the Shell, three
scripts deep in busy.nsh, inside `ShellFileExists(cwd)` -- the check
RunShellCommand makes after EVERY command, on the lease directory, so on the
share -- and from there in VirtioFsDxe's VirtioFlush, polling the used index
in 1 ms Stalls forever (QMP register samples: RIP in the AcpiTimerLib delay,
the frame chain through VirtioFsDxe into the Shell). VirtioFsDxe raises no
TPL around a request (FAT takes a TPL_CALLBACK lock; edk2-stable202505 is
the same as 202408), and VirtioFlush waits for the used index to EQUAL the one it
published. The driver's 10 ms tick, at TPL_CALLBACK, reads busy.nsh through
the Shell protocol; when it preempts one of the Shell's requests its own
eleven requests carry the ring past the Shell's index, which then never
matches: in three captured hangs the ring stood exactly 11 past the index
the Shell waited for. With the tick's read moved to the FAT boot disk and
nothing else changed, 0 of 30 under the same load; booted, 0 of 30 (15 X64,
15 AARCH64) under the same load. The hangs were captured on X64; AARCH64's
firmware runs the same VirtioFsDxe code. A preemption that lands before the
Shell publishes its chain does worse than hang: VirtioPrepare starts every
chain at descriptor 0, so the tick overwrites the Shell's descriptors. The read is legal UEFI
(EFI_FILE_PROTOCOL is callable at TPL_CALLBACK) and ordinary for a resident
driver, so the test went back to `guest=none` and refuses a lease
(`_test_unpooled`). Keeping it pooled would mean staging the file the
tick reads on a FAT volume of the leased guest, which the test cannot name
portably; fixing VirtioFsDxe (a TPL_CALLBACK raise around each request, as
FAT does) is an upstream edk2 change -- axl-firmware edk2-stable202611-r3
carries it (patch 0011: VirtioFsDxe serialised with FAT's EFI_LOCK model, so
a file call above TPL_CALLBACK now ASSERTs on a DEBUG image, as on FAT). The
test stays booted all the same: a pool on any other firmware would hang it.
**Before converting a test,
ask whether anything in it does file I/O from an event callback or a
driver's loop tick: on a leased guest that I/O is on virtio-fs and can
wedge the Shell or corrupt its request.** The two pooled tests whose driver fixtures do file I/O
(driver-identity, flushfail-tools) do it in the image's entry or unload,
in the Shell's foreground, which is serialized with the Shell's own.

**Re-measured 2026-11-08, and what the rest is worth.** One full uncached
X64 suite after item 11: **373 booted guest runs against 124 pooled**; boot
13.4% of 7,775 s of split test work, booted run 39.5%, pooled run 22.6%. Its
wall did not move -- 571 s against 572 s that morning -- because the suite is
CPU-bound (7,860 s of work at 14x packing on 12 cores), so wall tracks total
CPU work, and a pooled run saves only its boot (~7 s on X64; the run itself
costs the same). The boots left are ~1,040 s, of which ~250 s belong to tests
that must boot (the pool's own tests, service-stage-*, machine options):
converting every other one is worth at most ~50-60 s of wall (~9%) locally.
The remaining items are therefore taken in order of BOOT SECONDS removed, not
of tests converted. What pooling a long test can cost: a pooled test waits
for a class slot before it starts, so with 4 standard slots the 20 ssh tests
alone took 220 s against 100 s booted; the standard class has 8 since (127 s;
AARCH64 151 s), and the service's memory cap -- `axlpool serve --mem-cap-mb`,
default half of MemTotal, stated in its `started` record -- bounds the
resident guests the raise allows (it had been in `Pool` but never set by
`serve`). A cap below the service's own tree's largest class refuses the
start; a class from another tree that cannot fit misses at once as
`over-cap`, naming both sizes, instead of waiting out the lease deadline to a
reasonless `no-slot`.

### 6.8 Where a test's wall time went: the TIMING lines (2026-11-07)

§1 measured the suite with the opt-in profile (`AXL_TEST_PROFILE`), which saw
booted guests only and needed a special run. The question the pool keeps
raising -- *of this test's wall time, how much was guest boot, guest run,
pool lease/release, and the host?* -- is now answered by every run's logs,
CI included, with no flag:

| line | written by | when |
|---|---|---|
| `TIMING: guest kind= via= guest= boot= rc=` | `common-test.sh` | each guest run ends (booted fg/bg, pooled fg/bg, `test_timing_begin` direct launches) |
| `TIMING: test=<name> total= setup= guest= boot= between= post= booted= pooled= start= lease=` | `common-test.sh` | once, as `test_cleanup` begins |
| `TIMING: run-qemu mode= guest= boot= rc=` | `scripts/run-qemu.sh` | its guest ends (`--background`: from the watchdog subshell) |
| `TIMING: runner test= attempt= via= wall= cpu= rc=` | `lib/run-one.sh` | after each run (a `run-qemu.sh --background` guest outliving its test may add its line after it) |
| `axlpool lease: leased <guest> <class>/<arch> (<start>, pool start <ms> ms) in <ms> ms` / `released <guest> (<outcome>) in <ms> ms` | `axlpool lease` | lease granted / guest handed back |

The fields are defined once, in the "Wall-time accounting" block of
`scripts/axl-common.sh`. `boot` is launch to the Shell banner on the serial
console (`UEFI Interactive Shell`): from the `ts` stamp on a booted foreground
run, from a watcher on a background run and on `run-qemu.sh`'s log; `-` on a
pooled run, whose start kind and cost are the lease's (`AXL_POOL_START`,
`AXL_POOL_START_MS` from `Lease.env()`, and `AXL_POOL_LEASE_MS`, the wait as
the wrapper measured it).

**Decisions, and why.**

- **Into the test's own log, by path.** `run-one.sh` exports
  `AXL_TEST_TIMING_LOG=<logdir>/<test>.log` and opens that log O_APPEND (and
  `pool-or-boot.sh` the pooled attempt's), so a line appended by path lands
  between the test's output instead of under its file offset. Writing to
  stderr instead would have lost `run-qemu.sh`'s line in 46 tests, which
  capture its stdout+stderr in a variable and parse it -- and could have broken
  their exact matches. Unset (a test run by hand), every producer writes only
  to a terminal, never into a stderr that is not one -- a self-test capturing
  a harness snippet's `2>&1` read the summary as its last line when
  `common-test.sh` wrote to stderr; a test started from a terminal points the
  variable at it, so its children's lines show there too.
- **Cheap.** Clock reads are `$EPOCHREALTIME` (no fork); a foreground boot
  reading is one grep of the stamped log after the run; a background guest
  gets one disowned watcher subshell (two `tail --pid`s), which ends with the
  guest. A `grep -m1 -q` reading the banner was measured holding its match
  until its input ended (0.5 s reported as 1.5 s), so the watcher reads lines
  in bash.
- **Kill-safe.** The summary is taken as `test_cleanup` begins, before its
  teardown, so a hanging teardown cannot lose it; a run still open then is
  closed as `rc=unfinished` (foreground) or `-` (a background guest the
  cleanup ends). A SIGKILLed test prints nothing of its own, but its finished
  runs' lines are already written and the runner's line still follows.
  `run-qemu.sh` prints `rc=unfinished` from its guard trap.
- **A run belongs to the shell that started it**, and only the main shell
  prints the summary: a `( test_setup ... )` helper cannot double-count, and
  a test calling `test_cleanup` before its trap gets one summary.
- **Release is the wrapper's line, not the test's**: it happens after the
  test has exited.
- **The opt-in profile stays** (`lib/profile.sh`): it carries the launch
  census (argv, staged-file digests), which an always-on path should not pay
  for.

`lib/timing-report.py <logdir>` tabulates a run: per test TOTAL, SETUP, BOOT,
GUEST-B (booted), GUEST-P (pooled), POOL (lease + release), POST, HOST (the
rest), sorted by total, a SUM row and the shares of boot / booted run / pooled
run / pool overhead / host. It is a census: a test with no guest timing is
sorted by what its script (or a `lib/*.sh` it sources, comments ignored) can
launch -- QEMU directly: UNMEASURED; only an instrumented launcher (which
reports every guest it starts): STARTED NO GUEST (a dry run, a stub);
neither: HOST-ONLY. Retries and pool misses are counted below the table.

First full run (X64, uncached, 316 tests, 2026-11-07): 7,264 s of split
test work over 314 tests -- boot 12.2%, booted run 60.4%, pooled run 10.1%,
pool lease+release 0.0% (a lease of an idle guest is ~5 ms: the reset runs in
the background after the release), host 17.3%. That run predates the boot
readings for lib/stage-lib.sh and the crash guests, so its BOOT is a floor
(105 booted runs without a reading, 77 of them since closed). Unmeasured: 2, neither a guest
(test-run-background-pdeathsig.sh's `-M none` child, test-timing-lines.sh's
stub). Boot readings are a floor where a guest prints no `UEFI Interactive
Shell` banner (the EFI 1.x shell, a `--serial-socket` guest, stubs). Pinned by `test-timing-lines.sh` (the producers) and
`test-timing-report.sh` (the report, exact output over fixture logs).

### 6.9 `run-qemu.sh` on a leased guest (2026-11-08)

§6.7 step 8 item 1: ~70 tests launch guests with `scripts/run-qemu.sh`
directly (142 call lines), so common-test.sh's pooled path never sees them.
Porting each to common-test.sh means rewriting how 46 of them read their
output; instead **run-qemu.sh itself runs on the lease** when one is held and
the machine asked for is the lease's class. A test opts in exactly as any
other does -- `guest=<class>` in its test-meta, nothing else changes.

**The contract** (scripts/run-qemu.sh's header is the authority):

- **When.** `AXL_POOL_AGENT` is set (the runner leased the test's class and
  runs it under `axlpool lease`), the run has an app, its `--arch` is the
  lease's, and its machine IS the lease's class's (below): `plain` is a bare
  run or `--net` alone (a booted run's `-net none` or virtio-net -- the class
  adds the agent's virtio-net NIC and the virtio-fs share); `standard` is
  `--bridges --net` with the class's NIC (`--nic-model e1000` on X64); a
  one-off class is the run naming exactly its options.

  What is not the machine but the way a run is driven boots exactly as
  before: input without `--screenshot`, `--display`/`--vnc`, `-i`,
  `--gdb`, `--monitor-socket`/`--qmp-socket`,
  `--reboot`, `--boot-target`, `--shell`, `--qcow2`/`--state-dir`/
  `--hostfwd-bind`, `--tap`; no app, `QEMU_DRYRUN`,
  `AXL_RUN_QEMU_POOL=0`. (`--background` and its `--serial-socket` pool
  since 2026-11-14: §6.12, "run-qemu.sh --background on a lease"; `--mount`
  on a mount class's lease since 2026-11-29: §6.12, "The --mount group".)
- **`--hostfwd` pools (2026-11-16).** With `--net`, as booted, each forward
  is added to the leased guest's user network after the run's restore (which
  dropped every earlier run's) and before anything of the run starts: HMP
  `hostfwd_add net0 tcp:127.0.0.1:H-:G` through `axlpool qmp`, common-test.sh's
  shape and the one the Rust pool's QMP proxy carries -- no new QMP. `auto`
  claims its host port as a booted run does (`axl_alloc_host_port`, the claim
  held by the run and a `--background` run's owner) and the port is said the
  same way: `[run-qemu] HOSTFWD_<G>=<port>` on stderr, and `HOSTFWD_<G>=` on
  `--background`'s stdout after `SERIAL_LOG=`. QEMU's refusal (`Could not set
  up host forwarding rule ...`, a host port another process holds) FAILS the
  run as a booted one's does -- exit 1, the same ERROR line from
  `axl_report_hostfwd_failure`, the holder named -- never a boot that would
  hide it; no answer, or another one, is a pool failure and boots. The
  forward lives on the guest until the next run's restore or the release:
  after a foreground run its host port stays held until then (booted, it is
  freed as QEMU exits). A pool failure after a forward went in restores the
  guest again (the only removal the proxy carries) and the boot forwards the
  SAME port, said once. Bound to 127.0.0.1, where a booted forward binds every
  address (`--hostfwd-bind` sets that, and boots). Pinned host-only by
  test-run-qemu-pooled.sh and -bg.sh, on a real lease by
  test-run-qemu-pooled-qemu.sh (round trips through the port, foreground and
  background, and the first run's port forwarded by no QEMU once the second
  has restored).
- **The machine is compared, fact for fact, with the class's (2026-11-08,
  items 9-10).** `axlpool lease` exports the class's run-qemu.sh options --
  classes.toml's args then its arch's, `ClassSet.machine_args`, the list the
  pool boots it with -- as `AXL_POOL_CLASS_ARGS`, one per line (a class arg
  may not contain a newline; classes.py refuses one). When the lease reply
  itself carries `class_args` (a list of strings), `agent_latency` or `reset`
  -- a service whose classes this tree's classes.toml does not hold -- the
  reply's value is used, and only the absent ones are read from classes.toml;
  a field of the wrong type is a pool failure (`bad-reply`), never a
  fallback (`client.py class_env_for`, both lease clients; phase-2 design
  §4.5.3). run-qemu.sh parses them,
  after the `--net` every pooled guest has, with its OWN option loop (a run
  of itself under `_AXL_RQ_MACHINE_SIG=1` that prints the parsed machine and
  exits), and compares that with the run's: `--bridges`, the NIC (model,
  `--nic-no-rom`, `--mac`), `--gpu` (or what implies it), `--no-gpu`, `--cpu`,
  `--mem`, each `--guestfwd` and each `--qemu-arg` in order -- and, since
  2026-11-11, the firmware (`--firmware debug`, or an `OVMF_CODE`/`OVMF_VARS`
  naming find_debug_ovmf's build; any other is `custom:` and boots) and the
  USB keyboard and the virtio absolute tablet run-qemu.sh adds on its own
  (`--holdkey`, AARCH64's `--sendkey`, a headless `--sendmouse` -- the
  `tablet=` fact, a virtio-tablet-pci since 2026-11-26: the usb-tablet it
  was before bound no firmware driver, so its moves reached nothing). The
  keyboard was a hole: a held key
  pooled onto a class without it reached X64's PS/2 keyboard, which has no
  typematic repeat, and on AARCH64 no keyboard at all. The first fact
  that differs is said (`the machine is not the gpu class's: the run has
  gpu=false, the class gpu=true`) and the run boots; a lease with no
  `AXL_POOL_CLASS_ARGS` boots too. One parser for both sides means an option
  spelled two ways (`--nic-model e1000` with or without `--net`) is one
  machine; and a new option cannot pool by accident -- test-run-qemu-pooled.sh
  reads the option loop's case labels and fails unless each is in exactly
  one list: a machine fact, a way of running that boots, a way of running a
  lease does (below), or neither. The plain/standard rules of the
  first cut fall out of it unchanged (every earlier pooled test still pools).
  **common-test.sh asks the same question** of a pooled test's own QEMU
  arguments (what it appends to `TEST_QEMU_CMD`, or a device adder's --
  `test_add_ipmi_bmc_sim_kcs` and the rest now append on a lease too):
  `_test_pool_machine_check` hands run-qemu.sh the standard guest plus those
  arguments under `_AXL_RQ_MACHINE_SIG=compare` (no standard NIC when they
  bring their own, as `_test_default_nic` boots it). The same machine runs
  pooled; any other is the test's misdeclared `guest=` and fails loudly.
  Class names are now `[a-z][a-z0-9_]*`: the CMake registration names a
  CTest resource type `guest_<class>_<arch>` verbatim, and a hyphen in one
  (`plain-firmware`, the first spelling) broke the whole pooled registration
  (`set_tests_properties unknown error`).
- **Screenshots, keys and the DEBUG log on the lease (2026-11-11).**
  `--screenshot` runs on the lease: the agent runs the script while
  run-qemu.sh applies the booted mode's gates (`--sendkey-after`,
  `--screenshot-after`; one shared helper each, messages included) to the
  console past the run's start, types and captures over the lease's QMP with
  NAMED commands only -- `send-key` (an HMP sendkey token's parts as qcodes,
  a hex part as a number), `send-key` with `hold-time` for `--holdkey`,
  `input-send-event` for `--sendmouse`, `screendump` -- and ends the run at
  the capture (the next call or the release restores the guest). Keys are
  typed only on a class whose agent leaves the firmware's 10 ms tick alone
  (`agent_latency = "firmware"`; at the 1 ms tick 0 of 10 keys arrived), which
  `axlpool lease` exports as `AXL_POOL_AGENT_LATENCY`; anywhere else the run
  boots and says why. `--debugcon FILE` gets this run's part of the guest's
  DEBUG output (`--gdb`, which wants the boot's load lines, still boots).
  SHOT_WAIT counts from the app's start here and from QEMU's start booted --
  a test gates on its app's own marker instead (kbtune-bounce: four arms in
  21 s pooled). What a lease cannot give is a Shell PROMPT: a test that
  types commands at it after its script (console-device's run_scenario)
  stays booted, for the Rust pool's interactive serial Shell (§11 item 13 of
  axlvmpool's DESIGN).
- **A fresh machine per call.** Before each pooled run the lease's guest is
  restored to its clean snapshot (`axlpool restore`, below) once anything has
  used it, so a run never sees what an earlier run -- or the test's own pooled
  use of the lease -- left in guest RAM, NVRAM, the Shell's variables or a
  loaded driver. A lease's first run skips that restore: the pool grants a
  snapshot class's guest clean, and the guest-used mark says nothing has
  touched it since (a host-only file `axlpool lease` names in
  AXL_POOL_USED_MARK_FILE, set before exec, console, type, qmp and every
  pooled run, dropped by a restore: test/pool/axlpool/client.py, "THE
  GUEST-USED MARK"; ~0.26 s per pooled test, measured 2026-11-23 in
  docs/AXL-Test-Case-Design.md §7.1). Its TIMING line then says `restore=-`.
  And its
  files go to a directory of their own (`rq-<n>`) in the lease's share, so it
  never sees an earlier run's.
- **The same script.** The run executes, through the agent with its output on
  the guest's console (`axlpool exec --console`), the script a boot's
  startup.nsh would: `@echo -off`, the volume and directory, the `--setvar`
  lines, the sentinel echo, then the app (`load` for a driver) or the `--nsh`
  script's lines. A `--nsh` script pools only when it starts with `@echo -off`
  (a boot echoes every command before it); that line, a following `fs0:` and
  `cd \`, and a last `reset -s` are the boot's boilerplate and are dropped.
  What remains boots, said, when it has a `reset` or `exit` line (nothing
  would end the agent's line the way a boot's QEMU exit does), names `fs0:`
  (on a leased guest that is not the run's disk), or changes to a volume's
  root (`cd \...`).
- **The boot disk's Shell, imitated where it shows** (each found by a real
  run failing, then pinned): the run's directory is the Shell's `path` (a
  boot's is `FS0:\efi\tools\;FS0:\efi\boot\;FS0:\`, the leased Shell's names
  its own volumes, so a bare `tool` was "not recognized"); every staged
  `.efi` is also there as `.EFI` -- the Shell looks a bare name up with the
  extension UPPER case, which FAT matches and the share (virtio-fs over a
  case-sensitive Linux directory) does not; a copy, since a hard link made
  VirtioFsDxe fail to run either name; and only a run whose script had
  `fs0:`, or an app run, enters its directory -- a boot's startup.nsh has no
  current directory before `fs0:`, so a relative name finds nothing there.
- **The same output.** The console from the sentinel on, ANSI-stripped and
  filtered exactly as a boot's serial log is (`--raw`: from the run's start --
  there is no firmware boot to show; `--serial-log` the same slice). The 46
  tests that parse run-qemu.sh's output read the same bytes.
- **The same exit codes**: 0 (the app's own status is not run-qemu.sh's, as
  booted -- including a run cut off at `--timeout`), 1 (setup refused), 2
  (`--workload`), 8 (a CPU spike, sampled on the leased guest's QEMU,
  `AXL_POOL_QEMU_PID`, with no boot warm-up), 9 (`--max-duration`).
- **The same `--timeout`**: the script's bound, which here is the exec's
  (`exec --timeout`). A booted foreground run's `--timeout` has counted from
  the sentinel too since 2026-11-13, not from QEMU's start, with the firmware
  boot under its own `--boot-timeout` (default 60 s, 120 on AARCH64) -- so
  the two paths give a script the same time, and a lease, which boots
  nothing, ignores `--boot-timeout`. common-test.sh's booted runs split the
  same way (the harness stages the sentinel at the top of the test's
  startup.nsh; `test_run_foreground`'s limit and `test_wait_boot`'s wait count
  from it; the boot has `TEST_BOOT_TIMEOUT`, same defaults), through the one
  mechanism in axl-common.sh (`axl_phase_watch`); its pooled runs are
  unchanged. `TEST_TIMEOUT_SCALE` multiplies the boot bound as well as the
  run limit. The backstop `timeout` around a booted run is boot bound + run
  limit + 5, so the worst case is long on AARCH64: 120 + S (which already
  holds aarch64's +60) + 5 -- 365 s for a test asking 180 s. Local only:
  `x64-ci` runs no aa64 test, and the bounds that normally act end a stuck
  boot at 120 s and a stuck script at S from its start.
- **A pool failure is never the run's verdict**: a refused or failed restore
  (a service older than the op answers `unknown-op`), the agent unable to run
  the script (exec's 77), or no sentinel on the console -- the run boots
  instead, as before.
- **Said, but not to the caller.** `TIMING: run-qemu mode=pooled ...`, and a
  booted run inside a lease says why in one line, `run-qemu: booted inside a
  <class> lease: <reason>` -- both to the TIMING channel
  (`$AXL_TEST_TIMING_LOG`, else a terminal), never into the stdout/stderr
  callers capture.

- **Beside common-test.sh's pooled runs in one test.** A pooled run-qemu.sh
  call boots instead while the test's own pooled background run is live
  (`AXL_POOL_BG_LIVE`, exported by common-test.sh: a restore would end that
  run's server). And common-test.sh's next pooled run, finding a run-qemu.sh
  directory in the share, restores the guest first and streams the console
  from then -- the earlier run's state and output are not its own.
- **Fixed in review** (independent pass before commit): the pooled run is
  called as a plain command, so `set -e` holds inside it as in the booted
  path (`f || ...` had turned it off: a failed copy went unseen, and an app
  printing nothing exited 0 where a boot exits 1); the exec client is started
  as the process itself, so a signal's guard reaches it; the sampler's
  sentinel is in the EXIT trap; the pooled run's zero warm-up does not leak
  into the boot after a pool failure; the run records its skip-cache inputs;
  a failed restore marks its lease taken back before a waiting release can
  claim it.

**`axlpool restore`: a mid-lease restore (service op `restore`).** The
release already restores a snapshot class's guest (~0.4 s, in the
background); the new op does the same for a HELD lease, which stays held.
It takes the lease's restore token -- a capability the lease's environment
carries (`AXL_POOL_RESTORE_TOKEN`), separate from the release token the
wrapper alone holds: a test can give itself a fresh machine, never end the
lease its wrapper owns. A failed restore takes the lease back (its release
says replaced, `restore-failed`).

*Restore, not a lease per call -- measured* (X64, inside one plain lease,
idle host): `axlpool restore` costs 191-204 ms wall (110-116 ms of it the
snapshot load, the rest the CLI's start). A nested lease per call costs
129-133 ms wall once a SECOND guest is idle -- each waits ~40 ms for the
previous call's background reset -- but the first one booted that second
guest (7.8 s), and it holds a slot CTest's resource accounting never granted
the test: with every slot held by tests each waiting for a nested lease, they
all wait out the lease timeout. And the test's own leased guest sits idle
throughout. The restore reuses the slot the test holds, deterministically,
for ~70 ms more per call. A pooled call measures 0.5-0.6 s (restore
included) against 1.2-1.7 s booted on X64, and 1.0-1.2 s against 6.4-6.9 s
on AARCH64 (TCG).

**The `plain` class -- the evidence.** The standard class is `--bridges` plus
a NIC; a booted plain run-qemu.sh guest has neither (`-net none`). lsproto's
present view, booted plain against pooled: `EFI_PCI_IO_PROTOCOL` on 5 handles
booted, 7 on a plain guest (the agent's NIC, the share), 10 on a standard one
(the root port, the xHCI) -- which alone adds `EFI_USB2_HC_PROTOCOL` and three
`EFI_USB_IO_PROTOCOL` handles a plain run never has. `plain` is the bare
machine plus exactly what the agent needs. It cannot be identical: the agent
talks TCP, so the network stack is up (ARP, DHCP, IP4/6, TCP, UDP... -- 68
of 124 lsproto lines differ, plain booted against plain pooled). A test that
enumerates the machine in full stays booted; one that asserts what it
needs (lsproto's own test) is unaffected.

**The lint** (`gate.check-test-meta`, lib/discover.sh): a `guest=` test runs
on the lease through `test_use_nsh` with its `.nsh` beside it, OR through
`scripts/run-qemu.sh` calls -- one of the two, or the lint names it.

**A test that leases for itself** (2026-11-21). A `guest=none` test that
holds leases of its own (`test-observed-images.sh`: a nested run-one of a
`guest=standard` test, then `axlpool lease --class plain`) declares them,
`leases=standard,plain`. It leases from the run's pool, `AXL_IT_POOL_SOCK`,
which every integration test is given (empty when the run is not pooled;
unset only when the script runs directly, which then tries the user
service's socket). In a pooled run it takes a slot of each class in one
ctest resource group, requires `integration.pool`, and is keyed `@pool` with
the service's code (§6.10). A run the registration says is not pooled has it
require `integration.pool` too: there that is the check that prints why. The
lint holds `leases=` to `guest=none` and to existing classes, each named once.

### 6.10 The code the service runs is in a pooled test's cache key (2026-11-09)

**The gap.** The skip cache (`test/integration/lib/test-cache.sh`) gives a
pooled run its own key (`AXL_TEST_CACHE_MODE=pool`), and every key hashes the
tree's `test/pool/` as harness. But the guests come from the long-lived user
service, which runs the code it was STARTED with -- an older commit, or the
main checkout's copy while the key hashes a worktree's. Edit `pool.py` in a
worktree and its pooled keys miss although the service never ran the edit;
restart the service on new code and they hit although every guest now comes
from code no green run saw.

**The identity.** The service reports a CODE IDENTITY in `hello`: `code`, a
sha256 over each pool-code file's path and digest (`code_identity` over
`service_code_files` in `service.py`) -- every module the process loaded from
its own tree (the `axlpool` package, the agent client
`test/integration/lib/axl_agent.py`) plus every file of the package, which a
later import would load. Taken ONCE, in `Service.__init__`, after the imports:
what the process loaded, which an edit to the checkout afterwards does not
change. It is also in the `started` log record (`axl.code`).

**No protocol bump.** The field is added inside version 2: the contract says
unknown fields are ignored, so an old client keeps working, and a new client
meeting an old service sees no `code` and treats it as UNIDENTIFIED. A bump
would have made every new client refuse the running service until it
restarted -- every pooled test a miss, booted. Unidentified is safe without
it: no pooled key, and a miss under `--expect-code`.

**Asked once per run.** `axlpool code --socket S` prints the identity alone
(exit 0; 1 no service; 3 a service that reports none). The CTest registration
(`cmake/AxlIntegrationTests.cmake.in`, read once per `ctest`) asks it when it
pools and puts `AXL_POOL_CODE_ID=<id>` -- or `AXL_POOL_CODE_ID=` when there is
no answer, set so a stray value in the caller's environment cannot stand in
-- in every pooled guest= test's environment. The key reads it: in pool mode
an empty identity is no key (the test runs); otherwise `pool_code=<id>` is in
the key. `cache_is_fresh` before the run and `cache_commit` after it read the
same variable, so they agree.

**A restart mid-run.** `lib/pool-or-boot.sh` passes `--expect-code
$AXL_POOL_CODE_ID` to `axlpool lease`, which compares it with the `hello` on the
very connection it then leases on (one connection is one service process)
and, on a mismatch, misses before leasing -- `AXLPOOL-MISS: the pool service
runs code (<new>) other than this run's (<old>): it restarted, or is older`.
The runner then boots the test (§6.7) and commits a BOOTED key. So a pooled
key naming identity X is only ever committed by a test that ran on X. What it
does not do: re-ask before each SKIP -- a test skipped after the restart was
decided by the identity the run started with, a claim about that code; the
next run asks again and misses. The cost of the mid-run case is boots, not a
wrong answer.

**For the successor (axlvmpool).** REQUIRED: report a code identity in
`hello` that changes whenever the code serving leases changes (a binary's
digest, or a build id), and honour a client's expectation of it before
leasing -- or the axl-sdk cache has no pooled keys at all. The cases are
`test/pool/service-cases.py` (`hello` carries it; `code_identity` changes on
an edit, rename or added file and on nothing else) and
`test/pool/client-cases.py` (`axlpool code`; `--expect-code` against a
matching, a differing and an unidentified service).

### 6.11 Watching the guests: names, anomalies and `axlpool top` (2026-11-11)

Mike watched `top` in a spare terminal for CPU anomalies. Two things made that
weak: every guest was an identical `qemu-system-x86_64 ...` line, and `top`
cannot tell a boot at a full core (normal) from an idle guest at 30% (a
defect). Neither can a `/proc`-only rule (PCP's `pmie`, which this host
runs); only the pool knows whether a guest SHOULD be busy. Prior art weighed:
`htop` (a filter and a tree, still eyeballing), `atop` (per-process history
-- kept, for looking back), PCP `pmie` (rules held for N seconds -- the
model taken here), `virt-top` (libvirt domains; these are raw QEMU).

**Names.** Every QEMU `run-qemu.sh` starts shows argv[0] `qemu-x64/<name>`
(`qemu-aa64/`): `--name`, else `AXL_QEMU_NAME` (a test's own; the pool's
`pool/<class>`), else the runner's test name, else the app. The comm stays
the binary's, and EVERY matcher reads the comm (or a pid), never argv[0]: the
pool finds a booted guest by comm (`/proc/<pid>/exe` would resolve a
`qemu-kvm` symlink), and a cold start runs `launch.json`'s `qemu_exe` with
argv[0] the guest's name -- a record from before the name included, or a
restarted service resumes its stopped slots unnamed. A name is fixed for the
process's life: a lease does not rename a guest (only QEMU could rewrite its
own argv, and it has no such call), so who holds it is the pool's to say.

**The watch** (`test/pool/axlpool/watch.py`), a 1 s tick in the pool, with
the thresholds Mike set:

| rule | an anomaly when |
|---|---|
| `idle-busy` | an IDLE guest at >= 5% of a core over 10 s, ALL of them idle and past the 30 s it settles in after going idle (a restore, the agent's window: 5-6% for 10-25 s after every suite). It clears below 3% -- hysteresis: a guest idling AT the line flapped open/cleared four times in three minutes, the first night. CPU alone decides, because the pool PARKS an idle guest (§2.6): parked, it reads 0.4-1.0% of a core even with every host CPU busy. A guest left UNPARKED (an older tree's agent answers `/park` 404; a park that fails stops its guest instead, §2.6) is judged on the same line, its detail ending `; unparked)` -- on a loaded host it idles near 7.5%, and the word says why. **History (2026-11-12):** unparked, an idle `--no-ps2` guest read 1.5-2% quiet and up to 7.5% loaded -- the same idle work on slower cores (this box is a VM on a hybrid P/E-core host) -- and a CPU-only 5% opened 26 episodes in one suite run. The line went to 8%, then to a learned rule (>= 5% AND >= 110% of the class's idle KVM exit rate, a median kept in `watch-exits.json`), because the QEMU's CPU wait could not tell load from a spin and KVM gives a guest on a hybrid host no PMU. Parking removed the load multiplier at its source, so the learned rule went (a stale `watch-exits.json` in a pool root is ignored). Kept as EVIDENCE: KVM's exit rate, read with `query-stats` on the events monitor the pool holds (so `qmp.sock` stays the test's), only for idle and leased guests, each sample stamped after its own read. `guests` carries it, `axlpool top` shows it (EXITS/s), and an idle-busy detail quotes it when the guest has an exit window of its own -- not one reaching back into the grace, and not one whose newest read is over 2.5 s older than the tick's reads began (a QEMU too busy to answer `query-stats` in 0.5 s adds no sample, and its last good window is no figure for now; `top` drops it too): exits up is a timer storm or a polling driver, exits flat a spin. A tick judges only guests still in the state they were sampled in (the exit reads can take a while) |
| `boot-slow` | a boot or cold start is still going after 60 s |
| `hold-long` | a lease is held past 2x its holder's declared `est=` |
| `untracked` | a QEMU names a guest directory no running slot owns, two ticks running |

CPU is the cumulative utime+stime in `/proc/<pid>/stat`, so a 10 s figure
sampled at 1 Hz loses no burst. An `untracked` QEMU is judged by the guest
DIRECTORY its command line names, not its pid: mid-boot, the QEMU
`run-qemu.sh` started has no slot pid yet, and a pid rule flagged every boot.
Each episode is logged once when it starts (WARN `anomaly`) and once when it
ends (INFO `anomaly cleared`, repeating what was reported), with `axl.rule`
and `axl.detail` -- `journalctl --user -u axlpool -f` replaces watching.

A lease names its `holder` and `est` (optional fields; `axlpool lease` takes
the runner's `AXL_TEST_PROFILE_NAME`, else the script it runs, and that
script's `test-meta` `est=`). The `guests` reply carries each guest's `pid`,
`since_s`, `holder`, `est`, `cpu` and `flags`, and `anomalies`, the last ten
transitions.

A pool-named QEMU the service does not list by pid is `booting` only when
one of its arguments names a path under THIS service's root (hello's
`root`: one of its own boots, with no slot pid yet); any other is `other
pool` -- another checkout's service, axlvmpool's, or a test's or case
script's private pool, `held by` the nearest `test-*.sh` or `*-cases.py` up
its parent chain (2026-11-13: an age rule called every young private pool's
guest `starting`).

**`axlpool top`** (and `ps`, one snapshot) lists the pool's own guests and,
with `--all` (the default until 2026-11-13, §6.13), EVERY QEMU on the box --
the pool's, a test's (by its name), and anything else as `foreign: <parent>`
(axlvmpool's own test guests, say) -- with its state, who holds it, for how
long, its CPU, a pool guest's KVM exits a second (`EXITS/s`: the service's
10 s figure over the guest's CURRENT state, `-` for its first 10 s in it and
under TCG -- until 2026-11-14 the window ran back across a release, and a
guest parked seconds before read its lease's ~2,000) and its flags,
busiest first, the recent anomalies under it.

The Rust pool matched all of it (axlvmpool §11 item 14: the rules, the
detail sentences, the `guests` fields and the table, pinned by
`test/pool/watch-cases.py`) until the exit-rate rule, the `exits` field
and the `EXITS/s` column (2026-11-12), which it has been told of and
has not yet adopted. The cases: `test/pool/watch-cases.py` (every
rule at its boundary, the table's exact layout, `holder_and_est`) and
`pool-cases.py` `watch_live` (a live pool: a lease's holder in `guests()`;
a KVM guest's exit rate there, and none from a TCG one; a stand-in untracked QEMU logged and cleared; a real boot never flagged).

### 6.12 Serial input and the console hand-over (2026-11-13)

About 25 tests type into the guest's interactive serial Shell or send a real
serial Ctrl-C (`test_send_stdin`), and were `guest=none` for it. Mike
approved converting them to this pool ahead of the Rust one; the contract
was agreed with axlvmpool, which builds the same. Phase A is the
infrastructure and one pilot, `test-sleep-break-qemu.sh` (now
`guest=standard`, 6 of 6 checks pooled and booted, both arches).

**The input path.** A booted test's guest reads its console from QEMU's
stdin (`-nographic`: serial and the HMP monitor multiplexed on stdio), and
the harness writes to a FIFO it holds read-write. A pool guest reads its
console from stdin too: every guest that serves a lease is a cold start
(`Guest.cold_start`), whose QEMU now gets as stdin `<state>/serial.in`, a
FIFO opened `O_RDWR` for it (so a writer leaving is never EOF). The boot
through `run-qemu.sh` keeps `</dev/null`: it only takes the snapshot, and the
stdin backend is not guest state. A pipe's bytes go with its last open
descriptor, so a cold start -- after a service restart too -- opens it
empty; nothing has to drain it there.

**The pool op** (service.py PROTOCOL; `Pool.type_input`):

```
{"op":"type","id":"9","lease":"<lease id>","token":"<restore token>","bytes":"<base64>"}
  -> {"ok":true,"id":"9","written":<n>}
```

The bytes go to the guest's console unchanged and in order (0x03, escapes,
Ctrl-A), answered once all are in the FIFO; one call's bytes are never
interleaved with another's (a per-guest lock), so a client that waits for
each answer gets its calls in order. `token` is the lease's RESTORE token --
the capability a test holds (`AXL_POOL_RESTORE_TOKEN`); the release token
never leaves the wrapper -- and the op is accepted from any connection of
the user, as `restore` is. The field is `token` (as agreed with axlvmpool),
while `restore` names the same capability `restore_token`: the same value,
two field names. At most 65536 decoded bytes a call, so the line
limit went from 64 KiB to 128 KiB (`MAX_LINE_BYTES`; base64 of 64 KiB is
~87 KiB). Refusals have the service's one error shape:

| case | error | detail |
|---|---|---|
| wrong token, or a lease not held (released, expired -- taken back -- or being released or restored while the call waited) | `permission` | `no held lease <id> with that restore token` |
| over the limit | `bad-request` | ``` `bytes` decodes to <n> bytes; a type call carries at most 65536 ``` |
| not strict base64 | `bad-request` | ``` `bytes` is not base64 ``` |
| no `bytes` string | `bad-request` | ``` `bytes` must be a base64 string ``` |
| another instance's or no lease | `unknown-lease` | `no lease <id> in this service instance` |
| QEMU not reading (gone), or the FIFO full for 10 s | `internal` | why |

The CLI, inside `axlpool lease`: `python3 -m axlpool type [--file F] [TEXT]`
-- TEXT through bash's `printf '%b'` expansion (`client.printf_b`, pinned
byte for byte against bash), `--file` (`-` for stdin) sent as it is; the
lease from `AXL_POOL_LEASE`, `AXL_POOL_RESTORE_TOKEN` and `AXL_POOL_SOCKET`,
as `axlpool restore` finds it. Exit 0 typed, 1 refused, 3 no service, 2
usage, 77 when the guest-used mark could not be set (nothing typed).

**Ordering against a drain.** A `type` checks the lease, then waits for
the guest's input lock -- which a drain holds -- and checks again once it
has it: a release or restore that began in between drained first, so the
call is refused (`permission`, nothing written) rather than writing bytes
the drain can no longer catch (the case forces that interleaving).

**The FIFO's size is set, not assumed:** each cold start sets it to 64 KiB
(`F_SETPIPE_SZ`) and fails if the kernel gives less -- a user over
`pipe-user-pages-soft` gets one-page pipes, where a 65536-byte call would
stay full until its 10 s bound.

**Drain.** Before every reset mode and before a mid-lease `restore()`
(`Pool._drop_leftovers`, beside the forwards and devices), what the guest
has not read is read out of the FIFO and logged `input drained` (`<n>
byte(s) the guest had not read`). What QEMU already took is guest state
(the UART, OVMF's terminal FIFOs) and the snapshot rolls it back. Measured
(X64): 3000 bytes typed at a guest nobody read -- 2472 drained; without the
drain the next lease's Shell received ~2500 `Z`s. With it, a probe that
sees any waiting key (`pause` in a script through the agent; its control,
one key typed first, returns at once) finds none after a release or a
restore.

**Ctrl-A is the guest's on a lease** -- one difference from a booted guest,
found by measuring: a pool guest's QEMU has `-qmp` sockets, which turn
QEMU's default monitor off, and `-nographic` then puts the serial on plain
`stdio` instead of muxing it with an HMP monitor (`mon:stdio`). So Ctrl-A
is no escape there: `Ctrl-A x`, which ends a booted guest's QEMU, reaches
the guest's Shell as a byte (pinned). No test types Ctrl-A (grepped), and
with no mux there is no console state in the QEMU process outside the
snapshot -- no mux buffer to leak into the next lease, no focus left on a
monitor. Muxing it to match would buy back exactly those hazards; not done.

**The agent, protocol 4: `POST /console`.** Under a Shell the AXL loop does
not read keys (axl-loop.c), so typed input reaches only a Shell reading its
console. `POST /console` answers 200 `text/plain` `console\n`, then ~50 ms
later prints `AXL-AGENT-CONSOLE` on its own line and runs a fresh Shell --
`--shell PATH`, else `\EFI\BOOT\Shell.efi` on the agent's boot volume (where
the launcher stages it), else what `axl_driver_locate("Shell.efi")` finds --
started `-nostartup`, on the firmware's tick (as `/exec` lines run).
A typed `exit` ends it; the agent prints `AXL-AGENT-CONSOLE-END` and serves
again. A `/park` sent in the ~50 ms before the hand-over is ended first, so
it neither slows the Shell nor latches past it. Measured and handled:

- **No request is served while that Shell runs**: a `/exec` sent then gets
  no answer until `exit`, and then runs (its connection was accepted by the
  firmware's TCP meanwhile). A client that cannot wait owns its timeout.
- **The Shells share their environment**, and a Shell sets `nonesting` as it
  starts: the console's (no `-nonest`) left the agent's own Shell nesting --
  every later `/exec` printed a Shell banner and read `unknown`. The agent
  puts `nonesting` back as it was.
- **A Ctrl-C typed in that Shell** signals the agent's Shell's break too,
  which the agent's foreground loop would read as "quit" on its first
  iteration back. The agent stops intercepting the break for the hand-over,
  drains it on that iteration, and intercepts again from the next.
- **A typed `reset`** resets the machine; the class's `-action
  reboot=reset` reboots it, the QMP `RESET` event marks it, and the release
  reports `replaced`, cause `guest-reset`, without asking the agent; the
  next lease cold-starts.

Refusals: 400 `agent: /console takes no query\n`; 409 as `/exec`'s after
`shell_exiting`, or `agent: the console is already being handed over\n` for
a second `/console` in the ~50 ms before the first starts (without it the
second Shell nests inside the first, measured); 500 `agent: no Shell to hand the console to\n` or `agent:
cannot schedule the console\n` -- nothing handed over. The body is ignored.

**The harness.** `test_enable_stdin` on a lease only records it.
`test_run_background` then, after its usual entry, hands the console over
(`axlpool console --run LINE`: `POST /console`, the Shell's prompt found in
the lease's serial log after the agent's `AXL-AGENT-CONSOLE` line, escapes
stripped -- `client.console_prompt_seen` -- then LINE and a carriage return
typed) with LINE the absolute path of the run's wrapper. Phase A relied on
the console's Shell starting in the agent Shell's current directory; phase B
found that it need not (below), and the harness now enters the lease's
directory itself, as a booted `startup.nsh` enters `fs0:\` -- so the test's
typed lines name files relatively (the pilot types `ok.nsh`, not
`fs0:\ok.nsh`). `test_send_stdin` is `axlpool type -- "$1"`. A pooled
background run with typed input has no exec client to wait on; its stand-in
(what `test_guest_running` and `test_guest_stop` see) is `axlpool console
--watch --since <offset> --until AXL-POOL-NO-SCRIPT`, which ends when the
hand-over does (`AXL-AGENT-CONSOLE-END`; an agent starting again, which is a
reboot; QEMU gone) or when the run's wrapper says the test's script is
missing, so a background run's end is seen as it is (a missing script is a
77 at once, not a full wait and a FAIL), and it dies with the test's shell
(`PR_SET_PDEATHSIG`). `axlpool console` misses at once when
`AXL-AGENT-CONSOLE-END` follows the hand-over before any prompt (the Shell
did not run). A failed hand-over or type is a pool miss (77, the test
reruns booted); the CLI refusing its arguments (exit 2) is the test's FAIL.
A pooled FOREGROUND run with typed input is refused (`_test_unpooled`):
its line holds the agent, and nothing could hand the console over.
Booted behaviour is unchanged byte for byte; the pilot moved its loop into `test-sleep-break-qemu.nsh` with
`test_use_nsh --keep-up` (the prompt stays).

**Phase B: what the console's Shell is not (2026-11-13).** Converting the
tests that type found four ways the handed-over Shell differs from a booted
one, all handled in `_test_run_pooled_console` (common-test.sh):

- **Its own mapping table.** The console's Shell maps the volumes afresh as
  it starts. With TEST_DISK2's stick hot-plugged, the agent's `map -u` kept
  the share at `fs1:` while the new Shell numbered the stick `FS1:` and the
  share `FS2:` (measured), and the current directory named by the agent's
  `fs1:` was lost (a `Shell>` prompt). So the share is found BY DEVICE PATH:
  the agent's `map -sfo` row for its volume gives the share's device path,
  and the new Shell's printed mapping table (a `FS2: Alias(s):F2:` line, its
  path on the next) names the volume that has it. Neither found is a pool
  miss.
- **Typed `cd`, checked.** The harness types `FSn:` and `cd <lease dir>`,
  then waits (20 s, scaled) for the `<FSn:\lease-...\>` prompt AFTER the
  echoed `cd` line (the console's Shell may already show that prompt before
  it), and only then types the wrapper; no such prompt is a pool miss, not
  a test that fails on its own markers. Typing the volume resets the
  Shell's directory on it to the root, so a failed `cd` leaves `FSn:\>`.
  `AXL_POOL_GUEST_DIR` is checked first against
  `^[A-Za-z0-9]+:(\\[A-Za-z0-9_-]+)+$`: it is typed into a Shell.
- **A case-sensitive share.** The Shell resolves a bare command by appending
  `.NSH` or `.EFI` -- upper case, fixed (Shell.c `mExecutableExtensions`) --
  which FAT matches in any case and the share (a Linux directory) does not:
  a typed `sshd` ran `fs0:\sshd.efi` booted and was "not recognized" on a
  lease, even by its full path without the extension (measured: `sleepa.EFI`
  ran bare, `sleepb.efi` did not). And the booted `%path%` holds `FS0:\`,
  and no entry names the share's directory. So the wrapper first sets `alias -v NAME
  <FSn:\lease-...>\NAME.efi` for each staged top-level program: a bare name
  then runs that file from any directory, as booted. Not for a name the
  Shell already has, asked of it once per run (`help`'s internal commands,
  `alias`'s aliases): none could take effect -- EDK2 converts an alias only
  for a name that is not an internal command (Shell.c,
  `ShellCommandIsCommandOnList`), and refuses to replace an existing alias
  (`alias -v cat ls`: "alias: Access denied.") -- but that refusal would be
  an error line in the test's console log; the skip is logged (`pool:
  cat.efi is not aliased: ...`) and fails nothing.
- **`TEST_GUEST_CWD`.** Expected outputs that hold a prompt or a path beside
  the staged files (`FS0:\>`, `sshd: settings from FS0:\sshd.conf`) read
  this instead: `FS0:\` on a boot, `<FSn:>\lease-...\` on a lease, set by
  the hand-over. test-sshd-conf and test-sshd-stderr-row substitute it for
  the boot's `FS0:\`, which is the identity booted.

`test_use_nsh_text --keep-up` gives a GENERATED script the prompt after it,
as `test_use_nsh --keep-up` does (lib/sshd-lib.sh's `sshd_boot` writes
`<TestName>.nsh` that way). A resident driver that reads files from its
TPL_CALLBACK tick (9p serve, SFTP) must not read them from the share --
VirtioFsDxe takes no TPL around a request -- so test-9p-tool-serve's export
is on a TEST_DISK2 FAT stick, found by a marker file.

The phase also found a library defect: the take-over console device held 16
key notifies, and two Shells register 8 each through ConSplitter, so on a
lease its ConInEx add failed and no uninstall could ever succeed (`sshd
stop` "unload refused", a Ctrl-C over ssh breaking nothing). Fixed in
472540c8 (no cap).

Tests: `test-pool-serial-qemu.sh` (`pool-cases.py --serial`, both arches:
the op's refusals, the hand-over and its prompt, order, `/exec` held until
`exit`, `nonesting` kept, Ctrl-C stopping a script and not the agent, the
drain at release and restore with the probe and its control, Ctrl-A, a typed
`reset`, a cold start and a new pool on the same root),
`test-pool-client-qemu.sh` (the wire refusals, the 65536-byte edge, the
CLIs, `printf_b` against bash) and `test-agent-qemu.sh` (protocol 4, the
`/console` refusals).

**run-qemu.sh `--background` on a lease (2026-11-14).** The tests that
send a real serial Ctrl-C through `scripts/run-qemu.sh --background
--serial-socket` (yield-ctrlc, axbench-ctrlc, tar-ctrlc; input-keys,
input-modifiers and console-readline type the same way) never reach
common-test.sh, so the hand-over is built into run-qemu.sh's pooled mode
(§6.9), transparent to its callers -- they keep their socat bridge and
their `QEMU_PID=` handling:

- A pooled `--background` run restores the guest and stages its directory
  as a foreground one does, asks the agent for the share's device path
  (`map -sfo`), hands the console over (`axlpool console`), finds the share
  in that Shell's printed table (`axl_pool_share_devpath` /
  `axl_pool_console_volume` in axl-common.sh -- one copy, which
  common-test.sh's hand-over now calls too), writes the run's script with
  THAT volume and types its full path (`axlpool type`), and waits for the
  sentinel within `--boot-timeout`. Any of those failing -- or the probe
  saying the app was not delivered -- boots the run, said, as in the
  foreground.
- A detached owner then holds the run, as a booted guest's watchdog does:
  `QEMU_PID=` is its stand-in, `axlpool console --watch --since <offset>
  --timeout <--timeout>`, which ends with the hand-over (a typed `exit`, a
  reset, QEMU gone) or at `--timeout`; killing it ends the run (the owner
  stops the rest, prints the `TIMING: run-qemu mode=pooled ... rc=` line and
  removes the temp dir). Until the caller has the line, the owner ends the
  run if run-qemu.sh is gone. The guest itself stays as the run left it
  until the next run's restore or the release.
- The console from the hand-over on goes to `SERIAL_LOG` as it comes (raw,
  as a booted guest's serial file; EMPTY with `--serial-socket`, as booted),
  or to the socket. `--timeout` is the run's lifetime as booted, counted
  from the sentinel (a lease has no boot to spend it on). `GUEST_QEMU_PID=`
  is new on both paths -- the QEMU process to sample (booted, `QEMU_PID=` is
  its `timeout` wrapper), printed after `QEMU_PID=`.
- **The socket behaves as QEMU's server socket** (`_rq_bg_bridge`): ONE
  listener for the run's life (`socat UNIX-LISTEN:...,fork,max-children=1`),
  one client at a time, a connect meanwhile waiting in the backlog as QEMU
  queues it -- never refused between two clients. Per accepted connection a
  small program (`br-conn.sh`, written into the run's temp dir: socat EXECs a
  program) takes the console log's size AT ACCEPT and tails from there -- the
  first connection from the hand-over (a booted guest waits for its first
  client, `wait=on`), each later one from its own accept, so nothing from
  before a connect reaches it (QEMU drops what no client reads). A client's
  EOF -- a half-close too -- ends its connection (`socat -t 0.1`). That is
  QEMU's own behaviour, measured on QEMU 10.0 with a monitor socket: a client
  that half-closed while keeping its read side open for 4 s was closed by
  QEMU at once, and a second client served inside that window -- so
  `shut-none`/`ignoreeof`, which keep a half-closed connection, would differ.
  (`socat -u`, input-modifiers' reader, does not half-close: checked.)
  **Ready means LISTENING, in the kernel's table** (`/proc/net/unix`, flag
  `__SO_ACCEPTCON`), never the file: a killed run's socket file read as
  "ready" at once (`[[ -S ]]`), the hand-over came before socat bound, and
  its client was refused -- so a stale file is removed first, and a stale
  file the run cannot replace (a read-only directory) is no listener: the
  run boots, said. (A failed removal there had also ended run-qemu.sh
  silently under `set -e`; found by that test.) The path is the whole rest
  of the table's line (a path may hold spaces), and listeners are COUNTED:
  ready is one more at the path than just before socat started, since an
  orphaned listener of a killed earlier run keeps its path in the table
  after its file is gone. Residual: such an orphan dying in that very window
  would make the run wait to the socket's bound and boot -- never hand over a
  dead socket.
- **ONE typing loop for the run**, fed through a FIFO the bridge holds open
  read-write (no EOF between clients): reads typed in order, one `axlpool
  type` call each (stdin `/dev/null`, ~0.2 s a call: the CLI's start) -- and
  never in a re-listen's way (the first cut waited for the old client's loop
  before listening again: refused connects for ~0.2 s a queued read, which
  an instant stub `type` hid; the stub now takes 0.2 s). Only while the
  stand-in lives: a read after the run ended is dropped, never typed into
  the next run; a refused type ends the run, said on the TIMING channel.
  A call in flight is ended with the stand-in (it runs as the client
  process itself): a service hung in `type` would otherwise hold the owner,
  and the lease's marker, to the CLI's 30 s bound.
- **Ended cleanly.** The listener runs in a session of its own (`setsid`) and
  is ended as a group, its connections and their tails with it, after a
  0.2 s drain (tails poll at 0.1 s) so the console's last bytes reach the
  client. On this host GNU tail follows by inotify and delivers at once, so
  the drain is the guarantee only where tail must poll (no inotify); its
  test -- bytes written the instant a run is killed, five runs -- passes
  with or without it here, and says so. socat and the tails run as `setpriv --pdeathsig KILL timeout
  <--timeout> setpriv --pdeathsig KILL ...`, bounded at `--timeout` on a host
  with no setpriv.
- **The live-run marker** (`.rq-bg-live`, axl-common.sh's
  `AXL_POOL_BG_MARKER` and `axl_pool_bg_live_pid`) is changed only under an
  exclusive flock on the share directory itself (no lock file a guest's
  `ls` would show), and written by rename: taken BEFORE the restore (two
  callers over one stale marker: exactly one wins), passed from the
  launcher to the run's OWNER, which outlives every process of the run -- a
  `type` call in flight included -- and drops it LAST; a hand-over to the
  owner that fails ends the attempt (it would leave the marker naming the
  launcher, stale once it exits). It holds `<pid> <starttime>` (`/proc` stat
  field 22) and is valid only while that very process -- a live
  `run-qemu.sh --background`, the launcher or the owner -- is alive: a
  reused pid, even another such run-qemu.sh, is stale. The files sit in the
  share's root, where the guest sees them while a run is live. Meanwhile any
  other pooled run-qemu.sh call in the
  lease boots, saying so, and **common-test.sh's pooled test_run_* FAILS**
  (`_test_pool_bg_live_check`, in `_test_pool_enter` and `_test_pool_restore`),
  never restoring under it -- each after waiting up to 5 s for it to clear
  (`axl_pool_bg_live_wait`): a run its caller has just killed holds it while
  its owner stops, and yield-ctrlc's second and third runs, started at once,
  booted for that until they waited. The wait comes after every other
  decision, so a run that boots anyway (`--boot-target`, `--gdb`...) does
  not pay it; common-test.sh's FAIL names the owner's pid and what is
  running under it. A share where it cannot be written boots, said
  as that, not as "held". A `--background --nsh` ending in `reset -s` boots:
  that reset is the run's end, and on a lease a typed reset is a replaced
  release.
- **Failures after the hand-over restore the guest** (no sentinel, the app
  not found, the console log gone): the run's script may be running there,
  and the boot that follows must not run the app beside it.
- **An attempt abandoned after its owner started** (the stand-in or the
  socket never appeared, or the stand-in already dead at the handover): the
  owner ends its stand-in at once, prints no TIMING line, and is waited for
  before the run boots -- an owner still alive after 10 s is said, and
  signalled. An owner whose stand-in dies BEFORE the handover waits for the
  launcher's decision (`.handover`, written at the handover or in the
  abandon) or for the launcher to be gone before it picks a TIMING line or
  removes the temp dir: it once removed the dir under the launcher, whose
  write there ended run-qemu.sh with rc 1 and no word, after a stray
  `mode=pooled` line. Those writes are non-fatal now too. A missing console log during the start is a pool failure,
  said -- not a pipeline failing under `set -e`. The share and mapping-table
  readers (axl-common.sh) read all of their input: an `awk ... exit` on the
  first match SIGPIPEd the writer (rc 141) once the table passed a pipe
  buffer, ending run-qemu.sh -- and common-test.sh's hand-over -- without a
  word.
- Pinned host-only in test-run-qemu-pooled-bg.sh (the stub CLI gains `map
  -sfo`, `console`, `type`, and a `console --watch` honouring `--since` and
  `--timeout`, ended and reset): the calls in order, the typed bytes and
  script exactly, a socket client's reads and writes byte for byte, the
  stand-in's end (hand-over over, reset, `--timeout` rc 124), `kill -9`
  leaving nothing -- with a client connected too, nothing typed after it --
  run-qemu.sh killed (TERM, KILL) before the handover ending the run, a
  half-closed client then a reconnecting one, a refused type, each pool
  failure booting, a 200 KB mapping table, an abandoned attempt, a stale
  marker, two concurrent calls (one pools; and over a stale marker), a
  vanished console log, a stale socket file, a Ctrl-C client then an
  immediate reader (served, sees nothing from before it), the last bytes
  reaching the client, the marker naming the owner, a stand-in dead at the
  start, an unwritable marker, common-test.sh refusing to run under a live
  run, a restore after each post-hand-over failure, and
  booted `GUEST_QEMU_PID=`. `AXL_RQ_TEST_HANDOVER_DELAY` (a test hook)
  holds a run -- pooled, or the booted run it falls back to -- before its
  handover. A booted run's owner signalled before the handover ends the
  guest however many TERMs that takes (one landing in the `timeout`'s
  pre-exec span is lost), KILLing its process group after 5 s; the same once
  the launcher is gone before the handover.

Converted with it: test-yield-ctrlc (`guest=plain`; its `defer-chain-boot`
leg boots inside the lease, said -- `--boot-target`, no Shell at all, is its
subject) and test-axbench-ctrlc (`guest=smp4`). yield-ctrlc's idle check
was a coin flip on a lease -- 0.4 s windows, so one jiffy read 2.5% and
"<5%" allowed one, inside the leased guest's idle floor -- and is now a 2 s
sample (1% resolution) of the app's idle loop held to the same guest's
idle floor at its Shell prompt after the app exits, plus 5 points (5x the
measured spread, and low enough to catch a partial regression such as a
1 ms timer poll), with a floor over 25% a FAIL ("too high to judge"), never
a pass; the defer-chain runs' >= 50% is the control that the sampler sees
load.
Measured (8 runs, both arches, booted and leased, host load 9-15 on 12
CPUs): app 2-4%, prompt 1-4%, never more than 1 point apart; a spin reads
79-109%. It also
ignored `--arch`, so its AARCH64 pass had been X64; it now runs the arch it
is given. (Superseded 2026-11-29 -- the `--mount` group pools on the mount
class; see the paragraph after this one. Kept as the history of the
decision.) test-tar-ctrlc stayed booted
for its `--mount` volume: the guest names it `FS1:` and the host reads tar's
results from the mounted directory afterwards. **The `--mount` group stays
booted, decided 2026-11-16** (json-corpus, tar, tar-fat, tar-ctrlc,
sshd-sftp-virtiofs): a lease's `FS1:` is already its share, and a lease
cannot gain a volume of its own. Measured: a `vhost-user-fs-pci` hot-plugged
on an empty `pcie-root-port` is accepted by QEMU, but OVMF enumerates PCI
only at boot -- `map -u`, `connect -r` and `map -r` show no new volume --
and rescanning from the root bridge would disconnect the agent's NIC and the
share the lease runs through (USB, which the firmware does see hot-plugged,
has no virtio-fs). The one working shape, a class that boots with a second
virtio-fs device and a copy in and out of a per-guest directory, is not a
live mount, moves the share off `FS1:`, and would save one ~7 s boot on
each of four tests. **Wanted, but in the Rust pool (Mike, 2026-11-16):**
axlvmpool DESIGN §11 item 51, a "second share" class, after its cutover --
a second vhost-user-fs at boot, a per-guest `virtiofsd` and host directory
emptied at release and restore, exported as `AXL_POOL_MOUNT_HOST_DIR`. The
pool's contract ends at that exported path: it knows nothing of `run-qemu.sh`
or of any test. Filling the directory and reading it back is the CALLER's --
a test, or `run-qemu.sh`'s pooled `--mount DIR` as one such caller, which
uses the path exactly as it uses `AXL_POOL_HOST_DIR` today. Owed before it is
built: which volume (`FS1:` or `FS2:`) the second share becomes, since these
tests write `FS1:\` paths. tar-fat stays booted regardless: it also writes
`fs0:\`, the boot disk. The "not a live mount" objection above is weaker
than it reads: the directory is live on the host; only a copy back to the
test's own directory is needed.

**The `--mount` group pools, 2026-11-29** (axlvmpool item 51 installed;
Mike: adopt it, the hybrid shape). `test/pool/classes.toml`'s `mount` class
(`extends = "plain"`, `mount = true`, `keep = "lease"`) boots with the
pool's second virtio-fs volume, the guest's `fs1:` -- the share moves to
`fs2:`, which `run-qemu.sh` already reads from `AXL_POOL_GUEST_DIR` --
measured on both arches in the agent's table and the console Shell's alike,
so the tests' `FS1:\` paths hold. `run-qemu.sh --mount DIR` pools on a lease
that exports `AXL_POOL_MOUNT_HOST_DIR` with `AXL_POOL_MOUNT_VOLUME` `fs1:`
(else it boots, said; so does a `DIR:tag`): after the restore it fills the
lease's mount from DIR (the mount's own mode kept: `cp -a DIR/.` would give
it DIR's, a read-only DIR a read-only mount) and records its state. A
FOREGROUND run then makes the guest's changes in DIR -- what it added,
changed (kind, size, mtime, mode) or removed since the fill, and nothing
else, so what the host wrote into DIR meanwhile stays (test-tar's own guest
log sits in its mounted `$WORK`), as virtiofs over DIR serves both writers;
a copy back that fails FAILS the run (exit 1), and a pool failure copies
nothing (the boot mounts DIR as it was). A `--background` run's caller reads
the mount while the guest is live, which no copy at the end serves: it
prints `MOUNT_DIR=` (the lease's mount; booted, DIR itself) and copies
nothing back, and the console Shell must map the mount `fs1:` too (else it
boots). json-corpus and tar need nothing else; tar-ctrlc and
sshd-sftp-virtiofs read `MOUNT_DIR=`, end their run by killing it (a typed
`reset -s` would power the leased guest off), and start `@echo -off`;
sshd-sftp-virtiofs copies sshd's files beside sshd.efi by relative name.
tar-ctrlc gained "at least one member extracted": with `MOUNT_DIR=` naming
the untouched seed, every other check held. The comparison is kind, size,
mtime, ctime and mode (ctime: a same-size rewrite whose mtime the guest put
back still differs); a symlink in DIR is replaced, never written through;
where host and guest both wrote a path the guest wins; a directory comes
back as a directory, not its mode or times; a DIR that is, or lies inside,
the lease's own mount boots (the restore would empty it first). tar-fat
stays booted (it writes
`fs0:\`).

**The sshd suites on a lease (2026-11-14).** Of the twelve `sshd` tests
whose header said they waited for "the Rust pool"'s serial input -- which
the Python pool has served since phase B -- four lease now and eight keep a
booted guest, each for a reason written beside its `guest=none`. No
assertion is dropped or weakened, three are added (remote-exit's
console-size check, a control in edit's root listing, a control in sftp's
volume list); what changed is what names a file or a prompt:

| test | decision | why |
|---|---|---|
| sshd-edit | CONVERT, `standard` | The host's oracle read the disk image with mtools; it reads the guest's disk through `test_guest_fetch` (the image booted, the share pooled), and "rt.txt is gone" is now a root listing with rt2.txt in it as its control. The session waits for `$TEST_GUEST_CWD>` |
| sshd-console | SPLIT | The one-port boot leases (`standard`); the second-port boot is test-sshd-console-com2-qemu.sh (x64, `guest=none`: a second ISA serial port is a machine no class is, and not hot-pluggable). lib/sshd-console-lib.sh holds the setup |
| sshd-lifecycle | SPLIT | Everything but remote-exit leases (`standard`). remote-exit is test-sshd-remote-exit-qemu.sh (`guest=none`): after the served Shell exits, the boot manager's Continue boots the next Shell -- on a lease the console's Shell exits to the agent. lib/sshd-lifecycle-lib.sh holds the setup |
| sshd-keys, sshd-keys-ext | KEEP BOOTED | A USB keyboard on the standard machine (x64 i8042 off, as the class's `--no-ps2` already is), pressed over the monitor and unplugged for the only-usb control: no class has it (gpu_kbd is X64 and the GPU machine) |
| sshd-start, -start-nolease, -start-nonet, sshd-sweep, sshd-rtk | POOLED on axlvmpool (2026-11-27) | Their subject is a guest whose NICs are unconfigured, unanswered, link-down or absent, and a lease's agent NIC is up and addressed: they needed an agent channel off the guest's network, and classes with those NIC sets -- axlvmpool's resident classes, one per boot ("Classes only axlvmpool serves"); axlpool boots them, said |
| sshd-linger | KEEP BOOTED | x64 virtio-net on the standard machine: no class (standard's X64 NIC is the e1000). Then the test's recv-stats hook, whose `sshd-tcp-stats` lookup in the script's directory runs in sshd's tick (on a lease, the virtio-fs share), and its idle sample's `TEST_QEMU_PID` |
| sshd-sftp | CONVERT, `standard` | SftpServer's file I/O runs in sshd's TPL_CALLBACK tick, which must not touch the virtio-fs share (above), so the tree is on a TEST_DISK2 stick (hot-plugged on a lease), found by a marker as 9p-tool-serve's export is; every exact `/fs0/...` path and `FS0:` form is that volume's. `ls -1 /` is compared exactly with the FSn rows of the guest's own `map -sfo`, read after mkrd made the RAM disk (whose fsN is read from `mkrd -l`), with the stick and the RAM disk in that list as its control. The helper's paths in sshd's messages are the Shell's directory, TEST_GUEST_CWD. (Booted AARCH64 once mapped the stick FS0: and the boot disk FS1:, and this test found the boot disk by a marker of its own; since 2026-11-14 the harness pins the boot disk where it sorts first, test-boot-volume-qemu.sh) |

What a lease changes, met converting them:

- **Paths name the Shell's directory.** An expected `FS0:\...` reads
  `$TEST_GUEST_CWD...` (`sshd: no FS0:\sshd.conf`, the refusals' `put one at
  FS0:\authorized_keys` and `cannot read FS0:\nokeys`). A typed path that
  names the volume's root (`-k \keys\ak`) is built from it too --
  `\` + the directory -- so the root-relative form stays the one tested.
  The nested Shell in nested-shell is moved to the same directory (`FSn:`,
  `cd`) on a lease, where a boot types `fs0:` as before; the outer Shell's volatile aliases reach
  it (the bare `sshd` there resolved, both arches).
- **A background log is raw, pooled or booted (2026-11-15).** A booted
  `test_run_background` writes QEMU's bytes alone, and
  `_test_pool_stream_start bg` now streams the console the same way. It
  used to go through `ts -s`, which holds a line until its newline -- so a
  pooled background test never saw a prompt that has none while the run
  was live (test-run-qemu-pooled.sh pins it), and sshd-console had to take
  the `[<seconds>] ` stamps out before drawing the stream in a terminal. A
  foreground log, read after the run, stays stamped in both modes.

Measured on a shared host (load 1-9 on 12 CPUs; an unrelated build ran
beside some runs), wall seconds per run:

| test | booted before (one test) | booted after | pooled x3 |
|---|--:|--:|--:|
| sshd-edit X64 / AARCH64 | 20 / 25 | 18 / 23 | 16-25 / 16-29 |
| sshd-console X64 / AARCH64 | 26 / 21 (both boots) | 14 / 20 + com2 13 (X64) | 11 / 12-13 |
| sshd-lifecycle X64 / AARCH64 | 70 / 78 | 59 / 69 + remote-exit 22 / 28 | 42-62 / 50-68 |
| sshd-sftp X64 / AARCH64 | 71 / 111 (aa64 with its first build; CI's cost store: 47-49) | 46-63 / 60 | 46-52 / 50-65 |

(A first pooled run includes the pool's start of a stopped guest, 10-13 s.)
Pass counts equal booted and pooled: edit 44, console 16 (+ com2 8),
lifecycle 43 (+ remote-exit 15), sftp 116 (115 before, + the volume-list
control). sftp's runs were at load 12-37 on 12 CPUs; its time is the
sessions, not the boot, so the lease saves little of it.

Open: the conversions phase B left booted, each with its blocker in its
header (a second serial port, a USB keyboard class, DEBUG OVMF, a NIC of
its own, the boot manager; `--mount` pools on the mount class since
2026-11-29); whether `/exec` during a
hand-over should answer at once (a 409) rather than wait -- that needs the
server pumped while the Shell runs (driver mode, TPL_CALLBACK handlers);
and whether the Rust pool's `type` keeps the restore token as its
authority.

### 6.13 An operator's hand: `stop` and `kill`, and `top`'s host line (2026-11-13)

Two operator commands for a guest that has gone wrong under a test, agreed
with axlvmpool for parity (the contract is pool.py's OPERATOR and
service.py's `stop`/`kill`; this is the summary).

**`axlpool stop TARGET [--reason R]`** ends one guest's QEMU and KEEPS its
clean state: the guest is `stopped`, and the next lease of its class
cold-starts it (~0.3 s). **`axlpool kill TARGET [--reason R]`** also
DISCARDS the state (the guest retires): the next lease of the class BOOTS,
unless another stopped guest of it exists. TARGET is a guest id (what `top`
shows) or the id of the lease holding it. Both are authorised as `guests`
is -- any connection on the user's socket, no lease token. Exit 0 done
(one line: `axlpool stop: took lease <id> back from <holder>; guest <id>
stopped (state kept)`), 1 refused, 3 no service, 2 usage.

A HELD lease is taken back as an expiry is (new `Cause.OPERATOR`, logged
`lease taken back` with the reason) and released by the service at once:
its QEMU is KILLED, never reset and handed on -- the holder may still hold
its own QMP or agent connections or host forwards to that process, which the
pool cannot end. The holder's release answers `replaced`, `operator`,
`taken back by the operator[: <reason>]`; its `restore` and `type` answer
`permission`, `lease <id> was taken back by the operator[: <reason>]`. Its
connection gets one unasked line, `{"id":null,"ok":true,"event":"taken-back",
"lease":..,"op":"stop"|"kill","cause":"operator","reason":..}` -- only if its
hello asked, `"events":["taken-back"]`: an older client peeks one byte to see
EOF, and an unread line would blind it to the service leaving. `axlpool lease`
asks; on the event it ends its test's whole process TREE (its group, and
every process under the wrapper, which adopts the test's orphans as a child
subreaper, so a grandchild that `setsid`s is found: TERM, KILL after the
grace) and exits 77. The subreaper, and the reaping of the orphans it adopts
-- continuously while the test runs, by pid, so an exited daemon a test waits
on with `kill -0` is not a zombie forever -- are the CLI's alone (`lease(...,
supervise=True)`): a program calling `lease()` in-process keeps its own
children, saying `lease <id> was taken back by the operator
(stop: <reason>); ending the test`. A test that USES its guest sees it die
first and exits on its own: the release then answers cause `operator`, and
`lease` exits 77 with the same line, never the test's status. The service
signals no process itself.

| the guest was (`was`) | `stop` | `kill` |
|---|---|---|
| `booting` | the boot is abandoned: QEMU killed, retired (no clean state yet: stop is kill; a cold start's stop keeps its state, stopped) -- the lease waiting on it retries | the same, retired |
| `idle` | QEMU stopped as the idle timeout stops it -> stopped | retired |
| `leased` | lease taken back, QEMU killed -> stopped | lease taken back, QEMU killed -> retired |
| `resetting` | QEMU killed, the reset abandoned (logged `reset abandoned`, not `reset failed`) -> stopped | the same -> retired |
| `stopping` | nothing more (it is being stopped) | retired |
| `stopped` | nothing | retired (state discarded) |
| `retired` | nothing | nothing |
| being handed to a lease (reserved, its health check running) | refused `busy` | refused `busy` |

An idle, resetting or stopping guest is `stopping` until its QEMU is dead:
a lease must not cold-start the state the old process still holds open
(`qmp.sock`, the qcow2 lock -- it did, booting a whole new guest instead),
and no QEMU is waited for under the pool's lock. An abandoned boot is logged
`boot abandoned` and never cached as the class failing.

Refusals: `unknown-lease` "no held lease <id> in this pool" (a released
lease's id too: its guest is no longer its), `unknown-guest` "no guest <id>
in this pool", `bad-request` for a missing target or a non-string reason, and
`pool-closed` "the pool is closed" (`POOL_CLOSED_DETAIL`: the code and text of a
lease ASKED FOR once `close()` has begun; a lease `close()` interrupts says "the
pool closed", or "the pool closed while the guest started", as the Rust peer's
do) -- for ANY target, guest id or lease id, whatever its guest's status, once
`close()` has begun: the pool is giving up its state root (it unlocks it as it
ends), so a kill's retire could otherwise reach state another pool on that
root then holds. `close()` sets its closed flag first, under the pool's lock,
before it waits for any start or stops any guest. A stop or kill that was
waiting when it came is checked again after the wait, in the SAME hold of the
lock as any state change it would make (a first fix checked in its own hold,
and a `close()` between that and the state change still retired the guest --
review caught it; a test now lands `close()` in exactly that window): one
parked on a release or restore in flight is refused having done nothing; one
whose kill was under way is refused after it -- its guest's QEMU may already
be gone, its slot is left as `close()` leaves it, never retired -- and a held
lease stays taken back: its holder's restore and type are refused as the
operator's, its release answers lost, closed (the op's own `release()` reads
the flag under the lock as it begins, so it either runs whole or touches
nothing). `axlpool stop|kill` exits 1 on it like any refusal
(`axlpool stop: pool-closed: the pool is closed`). Found by the Rust peer
(axlvmpool), which refused it first; the two agree on code, text and timing.

Nothing under the root is written or deleted once its pool has let it go
(found with the above, from the Rust peer's review of the same hazard). The
real deletion was the reaper's: it collected retired guests' directories
outside the lock, `close()` never joined it, and an `rmtree` could run after
the root was unlocked. Every write or deletion under the root now runs inside
`_root_op`, which counts it in flight under the lock; `close()` waits, with
no time bound, for the count to reach 0 before it unlocks the root, and none
begins after. A file operation is not bounded in general (a share wipe on a
huge or hung filesystem), so neither is `close()`: an in-process caller's
`close()` can block on one. A service's stop is backstopped by its unit's
`TimeoutStopSec` and SIGKILL, which drops the root lock with the process;
`CLOSE_BOUND_S` / `STOP_BOUND_S` are close()'s and a stop's OWN waits, which
`TimeoutStopSec` must exceed, not a hard bound. A deletion -- the reaper's
collect, re-checked under the lock before each directory -- does not begin
once `close()` has begun at all: what it would have removed is left for the
next pool's load, as the Rust peer does. The pool's own records and share
(`slot.json` for a boot that finishes while `close()` waits for it, a
release's share wipe and kept files) are still written until the root is
unlocked. A counted wait rather than a join of the reaper, which can be
inside a guest's stop (seconds).

The spawners too: a boot or cold start that outlived `close()`'s boot wait
(`BOOT_WAIT_ON_CLOSE_S`) used to be left running -- "an orphan the next pool
sweeps" -- while `close()` unlocked the root, and its spawner kept writing
under it (run-qemu.sh's `start.nsh` and agent copy, `launch.json`,
`devices.json` and `qmp.sock` unlinks and writes, a cold start's `rmtree` of
its run directory, the serial and virtiofsd logs): a second pool on the root,
in the same process, would have had a slot rewritten or deleted under it.
Past the boot wait `close()` now SIGKILLs every QEMU and virtiofsd naming the
root, as each appears, so the start fails fast, and waits, unbounded, until
no spawner job is left (`_futures`: `_submit` is the only way in and refuses
once closed, so the set is complete) and no such process remains -- only then
does it unlock the root. It cannot deadlock: a spawner job takes the pool's
lock only briefly, and `close()` holds no lock while it waits. The Rust
peer's alternative -- settle every slot by taking each guest directory's own
lock, which its boot, its QEMU and a kill's reap each hold -- needs such a
lock, which these guests do not have: run-qemu.sh, QEMU and virtiofsd would
each have to hold an inherited per-directory flock, a change across the
launcher. Here every writer is one of three things `close()` can already
wait for: a spawner future, a process naming the root, or a counted
`_root_op`; a lease thread after its start writes only through `_root_op`
(`_forget` empties `_futures` before a late start's `_late` callback runs,
and what `_late` may write, `slot.json`, goes through `_write_meta`, a
`_root_op`).

What the drain kills is exact. A process counts only if it is a live QEMU or
virtiofsd by comm AND exe, never a zombie -- `watch.is_qemu` /
`is_virtiofsd`, one rule with `top` and the anomaly watch -- and names a path
under the directory at an argument's start or right after `=`, `,` or `:`, as
whole path components (`watch.path_under`, shared with `untracked_qemus`):
`/a/pool` never matches `/b/a/pool/...` or `/a/poolx`. Each signal is pinned
to the process found (`start_ticks` + `signal_if_same`, as an abandoned
start's killer and the orphan sweep now do too), so a reused pid is never
signalled. A process the pool cannot signal (another user's: EPERM) is not
given up on: `close()` keeps waiting with the root locked -- unlocking would
hand the root to a next pool while that process can still write under it --
and logs `process not ended` once with its pid and comm; a service's
`TimeoutStopSec` and SIGKILL end that wait. It waits at a steady pace: one
/proc scan and re-kill per `CLOSE_DRAIN_TICK_S` (0.2 s), never a busy loop
once nothing is pending (review caught a `wait_for` that returned at once,
~85 passes a second; a test now counts the passes). After `settle_warn_s` (10 s) on
one guest's processes it logs WARN `guest not settled` (the guest, detail
`its processes are not reaped yet: close waits`) once, as the Rust peer does,
so an operator can see why a stop timed out. A release's reset that `close()`
interrupts -- its guest taken from the slot past the boot wait -- is `reset
abandoned`, never `reset failed`, the same rule as an operator's take: the
Rust peer's. A boot or cold start that finishes after
`close()` began retires its slot in memory only (`_retire` touches no file;
Rust's deleted `slot.json` there): its state is the next pool's.

A pending lease request has no id outside its connection, so it is no target.
`top` has no row selection or key input, so it gained no `s`/`k` keys: its
header names the two commands instead.

**No guest is killed under the lock, and a guest being killed is counted
(2026-11-15).** `_retire` runs with the pool's lock held (~25 callers), and
used to call `Guest.kill()` there. `Guest.kill()` SIGKILLs, then waits for
each owned process and polls until its pids are gone: milliseconds as a rule,
~20 s at worst (a large QEMU freeing its memory). For that long every lease,
release, `guests()` (`axlpool ps`) and the reaper waited on the lock. Now no
path kills a guest it has taken from its slot while holding the lock, and every
such path goes through one mechanism. In the same hold as the detach, the
guest is registered in `_dying` as an `_Ending`. The entry carries the RAM the
guest holds, `max(RSS, class RAM)`, read before the detach, as a RUNNING slot
counts. The entry is dropped only once the kill has returned (`_finish_kill`).
- **`_retire`** marks the slot RETIRED and hands its guest to
  `_end_off_lock`, which kills it on a thread of its own. The thread is
  started BEFORE the entry is added: it needs the lock to remove the entry,
  so it cannot remove it first. A thread that cannot start therefore leaves
  no entry behind. A leftover entry would make `close()` wait forever and
  lend a lease phantom RAM. The guest is then killed under the lock as a last
  resort, logged WARN `kill thread not started`.
- **The callers that kill after the lock themselves** register the same way
  (`_take_guest`) and kill through the same `_finish_kill`. These are the
  reaper's tree pass, an operator's kill of an IDLE or RESETTING guest, and
  the three STOPPING paths below.
- **A kill that raises** is logged WARN `kill failed` (the guest and the
  exception) and its entry is still dropped. A log sink that raises on that
  record is reported on stderr instead (`_log_safely`), and a stderr that
  raises too loses only the report, so `_finish_kill` never raises. The reaper's pass reaches every gone guest after one whose
  kill and log both failed, and `close()` is not left waiting on an entry
  nobody will drop.

What the entry buys:
- **mem_cap_mb counts a guest until it is dead.** `_evict_for` adds every
  entry's RAM, and does not count the entry's slot again by its status (a
  STOPPING slot). A lease that retires a stale IDLE guest and boots another
  (`_reserve`) therefore never runs both past the cap. That guarantee held
  before only because the kill was synchronous. The reaper's tree pass and the
  STOPPED-making paths below never had it. `_evict_for` decides the victims
  twice, without and with the dying RAM, from ONE reading of each guest's
  cost (an RSS that moved between two readings would read as the dying RAM's
  doing). When the dying RAM changes the answer
  (one more victim, or no room at all), the lease waits rather than stop an
  IDLE guest for room that frees itself within a kill. Each kill's end
  notifies, which wakes it. With nothing dying, the decision is the one it
  always was. The victims are drawn only from the slots just costed, so a
  slot whose guest is dying is never one (stopping it frees nothing) and
  never lacks a cost, by construction.
- **`close()` waits for it.** The drain (`_drain_starts`) loops until no
  spawner job AND no dying guest is left, as well as no process naming the
  root. A `close()` therefore never returns over a kill still running, the
  reaper's own included.
- **Nothing else needed the death to be synchronous.** A RETIRED slot is
  never leased or cold-started again (a new boot gets a fresh `g<hex>`
  directory), so `cold_start`'s live-QMP refusal cannot meet a dying guest.
  `_collect` skips a directory that a live QEMU or virtiofsd still names
  (`_procs_naming`), so a dying guest's state is deleted on a later reaper
  tick, not under it. Reset and park threads compare `slot.guest` against
  their own guest, and the detach is still made under the lock, as before.
A held lease's guest killed in place (the reaper's max_hold_s take-back, an
operator's take of a LEASED guest, a failed restore) stays in its LEASED slot,
which counts its RAM by status until the release replaces it.

**A slot is STOPPED only once its QEMU is dead (2026-11-15).** Three paths
end a guest but keep its clean state: a release that replaces the guest,
`_abandon`, and an IDLE guest unhealthy at lease. Each used to mark the slot
STOPPED under the lock and kill the QEMU after it. A STOPPED slot is a lease's
to cold-start, and `cold_start` refuses while the old QEMU still serves
`qmp.sock`. A lease that picked the slot in that window got a failed start,
which retires the slot and loses its clean state. Now all three call
`_begin_stop`, which takes the guest (`_take_guest`) and holds the slot
STOPPING, as an operator's kill does. They then call `_end_stop`, which kills
it after the lock. STOPPED is set in the same hold that drops the guest from
`_dying` (`_forget_ending`), and an operator's kill sets its final status the
same way. No lease therefore sees the slot counted at its class RAM by a
STOPPING status after its guest is already dead and uncounted, which would
have it evict an IDLE guest for nothing. `_end_stop` leaves the status alone
if it changed meanwhile: `close()` set it STOPPED, or an operator's kill
retired it. A slot with no guest to take (`_abandon` of a start that
raised before its slot had one) has no QEMU to wait for: `_begin_stop` makes
it STOPPED in its own hold and `_end_stop` does nothing for it, so it is never
STOPPING across a release of the lock with nothing in `_dying` -- and an
`_end_stop` with no guest of its own cannot turn ANOTHER stop's STOPPING into
STOPPED while that stop's QEMU lives. An operator's kill drops its entry and
sets the final status in a `finally`, as `_end_stop` does: an exception
after the QEMU's kill (its bookkeeping, the log) used to leave the slot
STOPPING and its RAM counted forever, and `close()`'s drain waiting on the
entry unbounded. A lease whose usable guest is STOPPING waits for it within the
same short grace as for one mid-reset or mid-re-park (`RESET_GRACE_S`, 2 s),
and the stop's status change wakes it to cold-start that slot. It does not
boot a twin (10-22 s, an extra stopped slot left behind), and it does not
retire a stale IDLE guest to make room for a boot. A stop that outlasts the
grace (a QMP quit, up to 15 s) is not waited out: the lease boots as before.
When a usable STOPPED slot can already be cold-started (the class has room
to start one) the STOPPING one is not waited for at all: the wait would buy
the same cold start, later.

Found building it: a release's background reset read the slot's guest only
when its thread started, so a stop landing first left the reset with no guest
to compare and it retired the slot -- the reset is now handed its guest.
`Guest.kill()` signals a pid only while it is still the process recorded for
it (its start time, taken where the pid is learnt, at spawn; checked through
a pidfd, or -- a kernel without `pidfd_open` -- just before a plain kill): a
second kill after the first's reap could otherwise SIGKILL whatever reused
the number. An abandoned boot's killer pins each pid it finds the same way
and re-checks, under the pool's lock right before signalling, that the
abandon still stands for that start (a per-slot start generation): the lease
that waited may cold-start the SAME directory the moment the start is given
up, and that QEMU is not the abandoned one. The service drops a lease's
take-back notifier once its release is answered, unless a stop is in flight.

**`axlpool top`'s rows and host line.** A QEMU is a process whose EXE is
`qemu-system*` and that is not a zombie -- not one whose comm merely says so:
axlvmpool's unit tests run `/bin/sh` through a link of that name, and their
zombies showed as blank foreign rows. An exe the kernel will not show for
permission (another user's QEMU: libvirt, root) falls back to the comm;
one that is not there (a gone process, a kernel thread) is no QEMU. By default the rows are THIS pool's
guests only (listed by pid, plus its boots under its root); `--all` lists
every QEMU. The second header line is the host over the refresh interval, in
whole-host percentages: busy from `/proc/stat` jiffies (idle and iowait
excluded), pool guests' and every other QEMU's utime+stime over the same
jiffies, and the rest what is left -- the three rounded by largest
remainder so they sum to busy, an overshoot (the samples are not atomic:
process ticks can exceed busy) taken back from the largest part -- then the
top three other commands:

    host: load 18.5/30.0/21.6 on 12 CPUs; 74% busy -- pool guests 3%, other QEMU 41% (6 booted tests, 1 other pool), rest 30%: cargo 18%, rustc 9%, ninja 3%

Cost: one /proc pass a refresh (`top` keeps the last pass as the next
interval's start; `ps` takes two, a second apart): `/proc/stat`, loadavg,
uptime, and each pid's `stat`; the exe readlink, cmdline and parent's
cmdline only for a `qemu-system` comm. A process is identified across passes
by its start time, not its comm (a kworker renames itself by its work item).

Tests: `pool-cases.py --operator` (`test-pool-operator-qemu.sh`, split from
`--lifetimes` on 2026-11-23; every row of the table, the refusals' texts, the holder's refusals and release, a cold start
after stop and a boot after kill, and pool-closed: after `close()` by either
id, for calls parked behind a gated restore when it comes, and for an idle
guest's and a held lease's kill held between the QEMU's kill and the state
change, and a reset `close()` interrupts is `reset abandoned`),
`pool-cases.py --state` and `--state-reuse` (the reaper held just before an `rmtree` when
`close()` comes deletes nothing; one held inside it keeps the root locked and
`closed` unsaid until it ends, and a pass stopped that way forgets the
directories it did delete; a boot held past a shortened boot wait keeps the
root locked and `closed` unsaid until its spawner ends; a release judged
healthy, then held until `close()` has ended, leaves the guest stopped; a cold
start held until `close()` began keeps its `slot.json` -- a guard that passes
at HEAD, against a Rust-style unlink in `_retire`; a stand-in QEMU (a copy of
bash named `qemu-system-x86_64`) held by a boot past the boot wait is killed
and named exactly, a decoy whose path only ends in the root's is not; one the
pool may not signal keeps `close()` waiting with both warnings exactly),
`watch-cases.py`'s `path_under` cases, `client-cases.py` (the
wire's refusals,
the CLIs' exact lines and exit codes, the `taken-back` event, `axlpool lease`
exiting 77 with its grandchild ended), `watch-cases.py` (exe and zombie
rules over real stand-ins; both header lines exactly from made-up /proc
samples, owned rows, `--all`, the split's rounding).

### 6.14 A boot that only timed out is not a broken class (2026-11-14)

A failed boot is cached against its class key until `revalidate()`
(`boot failed`, ERROR), so N waiters do not each pay for a class that will
not boot. Under host load a boot can also fail only by running out of time,
on a machine that is slow but not broken, and caching that would hold off
every lease of the key until someone revalidates. Agreed with the Rust pool
(item 28) and decided by Mike; both pools build it the same way.

**What counts as a timeout.** Four waits, each raising its own
`BootTimeout` subclass where it waits (`guest.py`). The pool tells them
apart by type, never by message text:

| wait | raises |
|---|---|
| a QMP command's deadline (`Qmp.cmd`) | `QmpCommandTimeout` |
| the snapshot job's completion (`Guest._job`) | `SnapshotJobTimeout` |
| the boot's ready wait, the agent's `/ping` (`Guest._wait_agent`) | `AgentReadyTimeout` |
| the share-volume search (`Guest._find_share`: an agent request of it unanswered) | `ShareWaitTimeout` |

Everything else is cached at once, as before. That includes a QMP connect
that timed out (a plain `TimeoutError`), QEMU or virtiofsd not starting,
QEMU exiting before ready, a refused argv, a QMP error reply, and a share
no volume shows. Cold starts are not boots and are never cached. A failed
hand-over and "unhealthy at lease" are not boot failures.

Two waits in the Rust pool have no counterpart here. Our share search
polls nothing, so only an unanswered agent request inside it counts; a
share that no volume shows is a definite failure. Our snapshot job is
polled with `query-jobs` rather than waited on by its completion event.

**The rule, per class key** (amended twice on 2026-11-14 after review; both pools).
- **The stamp.** A start is stamped when its lease RESERVES it, in the
  locked step that picks the key, with `(gen, seq, probe)`. `gen` is the
  pool's revalidate generation. `seq` is the key's timeout sequence: how
  many of its timed-out boots have been COUNTED. `probe` marks a probe
  (below). A boot's machine (its GuestSpec) is fixed in that same step,
  from the classes `gen` names; `_start` never re-reads the classes. So
  the key, the spec and the stamp always belong to one generation, and
  the stamp always matches what booted.
- **`revalidate()` changes all of it in one step.** It runs its dry runs
  FIRST, against the new classes, with nothing changed; they can be
  builds, up to about a minute per key. Then one locked step stores the
  classes and the fresh keys, clears the cache, the counts and the
  sequences, and bumps the generation.
  - During the dry runs the tree is marked mid-revalidate. A lease may
    still take an IDLE guest of the current key. A lease that would
    START something (a boot or a cold start) waits for that final step,
    and then starts under the new key and spec. An idle guest taken in
    the window gets `retire_on_release` if its key changed, so it retires
    at its release.
  - The mark is cleared even if a dry run raises something unforeseen; that
    revalidate then changes nothing.
  - Before this, the bump came first and the keys last, so a lease in
    between could pair the old key with the new spec and stamp (review
    finding 3).
  - A start stamped before the bump touches nothing when it ends, but still
    serves its lease (or joins IDLE).
- **A dry run that fails is the class failing.** A dry run run-qemu.sh
  refuses raises `ClassError` with its error, and the lease misses
  `unknown-class`. A first lease of the class does this, and so does a
  `revalidate()` whose dry run fails for a class that still exists: it
  drops that key. A lease already waiting on that key never goes on
  under the key from before. It prepares the key again, keeping its queue
  place, and misses `unknown-class` with the dry run's error, as a first
  lease would (decided by Mike for both pools). Before this, a failing dry
  run aborted the whole `revalidate()` and leases went on under the stale
  key.
- **Consecutive.** A timed-out boot COUNTS only if its `seq` still equals
  the key's sequence when it ends, i.e. no other timeout of the key was
  counted after it started. Counting adds one to both the sequence and the
  consecutive count. So boots launched together in one spike (the 4-8 of
  one key at suite start) count once. The first counted timeout is not
  cached: the slot is retired and the lease boots again at once. The
  second caches the key with detail
  `<the boot's error> (2 consecutive boot timeouts)`, marked
  `from_timeouts`, and records when it was set.
- **What an entry refuses.** A HARD entry refuses every lease of the key.
  A `from_timeouts` entry refuses only a BOOT: idle and stopped guests
  are proven healthy, so they still serve, and a lease whose own queue has
  an IDLE or STOPPED guest never misses (it takes it, or cold-starts it).
  Under such an entry the class is capped at the guests it has, so the
  outcome does not depend on `slots` (review finding 1). The scope is the
  KEY, not the class: classes of one machine share a key. The definition,
  agreed with the Rust pool:
  - **IN FLIGHT for key K:** any START of a slot whose key is K, in ANY
    class/tree/arch queue that maps to K: a boot (BOOTING) or a cold start
    in progress. This holds for EVERY lease, booted_after included. A cold
    start cannot serve a booted_after lease directly (it restores an old
    snapshot), but one that comes up clears K's from_timeouts entry, and
    the lease can then boot its own guest.
  - **BUSY for a waiting lease:** its OWN queue's guests (same tree,
    class, arch, agent) that are LEASED, RESETTING, BOOTING, or STOPPING
    (cold-startable afterwards), plus any in-flight start of K. Another
    class's idle or leased guests of the same key do NOT count, only their
    starts.
  - **A probe is allowed for K** iff the cool-down has passed AND nothing
    is in flight for K. A lease misses boot-failed at once iff its own
    queue has no guest, nothing is in flight for K, and no probe is
    allowed; otherwise it waits (to its deadline, then no-slot).
- **The half-open probe.** Once `PROBE_COOLDOWN_S` (60 s; a class
  attribute that tests shorten) has passed since a `from_timeouts` entry
  was set or last re-armed, and no start of the key is in flight, ONE
  lease may boot as a probe. Its BOOTING slot is the in-flight marker,
  created under the lock, so concurrent leases wait rather than all
  probe. It logs `boot probe` (INFO), with detail
  `cached <age> s ago: <the entry's detail>`. The outcome:
  - comes up: the entry and the count are cleared, as for any success;
  - a `BootTimeout`: the entry is re-armed (its cool-down restarts from
    now; its detail is unchanged);
  - a hard failure: the entry is replaced by a hard one, as usual;
  - a stale generation: nothing changes, and its slot leaving BOOTING
    frees the way.
  Without the probe, a key whose only remedy was a boot could never
  produce the success that drops its entry (review finding: (B) could
  stick).
- **Successful starts.** Any successful start of the key resets the count
  and drops a `from_timeouts` entry, never a hard one. That means a boot
  that comes up (including one whose hand-over failed, a late one that
  joins IDLE, and one an operator abandoned after it came up), or a COLD
  START that comes up. Counting the cold start is deliberate (review
  finding 4): it proves the class's machine runs here, so the timeouts
  were the host's. A lease served by an idle guest starts nothing and
  does not count.
- **Never downgraded.** A timeout arriving while any entry exists leaves
  it unchanged (a probe's timeout only re-arms it). Otherwise a later
  success would wipe a real failure.
- **`booted_after` leases** (release certification) need a guest booted
  after a given time, so older idle and stopped guests do not serve them.
  Under an entry from timeouts the agreed definition above applies to them
  unchanged. They wait while their own queue has a busy guest (leased,
  resetting, booting, stopping), whatever its snapshot's age, or while any
  start of the key is in flight. A cold start that comes up clears the
  entry, and the lease can then boot its own guest. With neither, and no
  probe allowed, it misses boot-failed at once, unservable until the probe
  or `axlpool revalidate` (review finding 5).
- **Waiting to the deadline.** A lease waiting under an entry from
  timeouts that reaches its deadline misses `no-slot`, `no <class>/<arch>
  guest within the deadline`: the same as for any capped class. A
  STOPPING guest counts as a guest, since it becomes cold-startable.
- **The lease whose own boot caches the entry is judged the same way.** A
  boot that caches or re-arms an entry from timeouts sends its own lease
  back to `_reserve`, which waits while the queue has a busy guest or a
  start of the key is in flight, and misses with the remedy otherwise. It
  used to miss boot-failed at once, even with a sibling guest about to come
  back (found by the Rust pool matching b58ac2b6). A hard entry still
  misses at once.
- **No start after the deadline.** No start is begun once its lease's
  deadline has passed, including the retry after a failed boot.
- **The remedy is named.** A boot-failed miss appends it to the cached
  detail: `; next probe in N s, or `axlpool revalidate`` for an entry from
  timeouts, `; cached until `axlpool revalidate`` for a hard one.
  `guests` (the service's reply, field `boot_failures`) and `axlpool
  top`/`ps` (a "Cached boot failures" section) list every entry: key,
  class, arch, detail, kind, age, and the time to its next probe.
  `axlpool revalidate [--tree T]` clears them POOL-WIDE (`revalidate()`
  clears every key's entry, not just that tree's). It waits 60 s for
  each class-and-arch of the tree, because a dry run can be a build. It
  exits 0 when done, 1 when refused, 3 with no service, and 4 when there
  was no answer in time (the revalidate may still complete). The `guests`
  reply carries one `boot_failures` entry per (key, tree), naming that
  tree's classes of the key, plus `probe_in_flight`. A tree-filtered view
  so sees every failure blocking that tree, and only its classes.
- **A key outlives no generation.** `_key()` stores a dry run's key only
  if no `revalidate()` began or ended while it ran (same generation, the
  tree not mid-revalidate). `revalidate()`'s final step also drops EVERY
  key of the tree it did not compute itself. Together these stop a key
  computed from the old classes inside the window from surviving it,
  where a waiting lease would boot the new spec under the old key. When
  `_key()` replaces a key (an agent rebuilt) that no queue still maps to,
  its cached failure and counts go with it. A dry run that fails with an
  `OSError` or `ValueError` (a missing file, one racing a rebuild) is the
  class failing too: `unknown-class`, never a crash.

**The log.** The record stays `boot failed` (ERROR), with `axl.detail` the
error text and `axl.cached` `"true"` or `"false"`. A later lease's miss
carries the cached detail:

```
{"severity_text": "ERROR", "body": "boot failed", ..., "axl.detail": "SnapshotJobTimeout: snapshot-save did not conclude in 120.0 s", "axl.cached": "false"}
{"severity_text": "ERROR", "body": "boot failed", ..., "axl.detail": "QmpCommandTimeout: QMP query-jobs: no reply within 10 s", "axl.cached": "true"}
lease miss: boot-failed: QmpCommandTimeout: QMP query-jobs: no reply within 10 s (2 consecutive boot timeouts); next probe in 60 s, or `axlpool revalidate`
{"severity_text": "INFO", "body": "boot probe", ..., "axl.detail": "cached 61 s ago: QmpCommandTimeout: QMP query-jobs: no reply within 10 s (2 consecutive boot timeouts)"}
{"severity_text": "ERROR", "body": "boot failed", ..., "axl.detail": "RuntimeError: run-qemu.sh did not start the guest", "axl.cached": "true"}
```

Tests: `pool-cases.py --boot-timeouts` (the count and the cache, the stamps
and the late paths; `test-pool-boot-timeouts-qemu.sh`), `--boot-entries`
(what an entry serves and refuses, the probe and the waits;
`test-pool-boot-entries-qemu.sh`, split from the first on 2026-11-24),
`--boot-revalidate` (the
cache across `revalidate()`'s window and per key;
`test-pool-boot-revalidate-qemu.sh`) and `--boot-keys` (keys that must not
outlive a `revalidate()`, and `_note_boot`'s accounting;
`test-pool-boot-keys-qemu.sh`, split from the second on 2026-11-23), all X64.
Every timeout is scripted, but they boot real guests (~11-15 s each):
112-145 s for the first half, 107-136 s for the second (measured 2026-11-14),
so they were two tests: in one, with the class settings, it took 370-470 s,
over CI's 240 s per-test limit. On 2026-11-23 the second (113 s alone, over
240 s in CI's dispatched suite beside the other pool tests) became two of
60 s and 53 s alone, as the lifetimes (180 s), state (149 s) and class
settings (129-150 s) tests were split into parts of 36-84 s: every part at
most ~90 s alone, so CI's load (1.3x and more) leaves it well under the limit.
The first (113 s alone) was not split then, and on 2026-11-24 CI's dispatched
suite (load ~30 on 12 CPUs) killed it at 240 s; under a 30% CPU quota it
stopped at the same case. Its parts take 67 s and 50 s alone, 114 s and
135 s under that quota.

The same work found a defect in the lease's wait. `concurrent.futures`'
`TimeoutError` is the builtin one (Python 3.11+). So `_await_start` took a
boot's OWN `TimeoutError` for the lease's deadline, and re-raised it until
that deadline, its traceback growing on every raise: 5.4 million frames in
5 s, and 30 GB in about 3 minutes, which OOM-killed the host's service.
Fixed in fd450f70 (`_StartDeadline`); `start_own_timeout` in
`pool-cases.py` is its regression test.

### 6.15 Guests of a tree that is gone, and timeouts that say what they waited for (2026-11-14)

**The leak.** A stopped guest keeps its state on disk for a cold start. When
its tree went away (a removed agent worktree), nothing reclaimed it while the
service ran: 49 of 112 slots on this host, about 3.4 GB under
`~/.local/state/axlpool`, belonged to deleted `.claude/worktrees/agent-*`
trees. A restart dropped them, silently, because the state load's
`Path.is_dir()` read the tree as absent. That load was also wrong in the other
direction. Python 3.12's `is_dir()` re-raises `PermissionError`, so a tree the
service could not stat stopped `Pool()` from starting at all. It swallows
`ELOOP`, so a symlink loop deleted the state. (From 3.14, `is_dir()`
swallows every error, and a transient EACCES or EIO would delete state.)

**The rule** (agreed with the Rust pool, which built it first; `pool.py`
TREES GONE). The state load and every reaper pass retire each STOPPED or IDLE
guest, not one mid re-park, whose tree is GONE, and delete its state. GONE
means `os.stat()` raised `FileNotFoundError` or `NotADirectoryError`, or
succeeded on something that is not a directory. Any other error keeps the
guests: the tree is UNREADABLE, and is checked again next pass. LEASED,
BOOTING, RESETTING and STOPPING guests are never touched.
- Each stat runs on a daemon thread of its own, joined within 2 s. A stat
  with no answer counts as UNREADABLE. While its thread is still out, no
  other stat of that tree starts, so there is at most one stuck thread per
  tree. Neither `close()` nor the load waits on such a thread past its join.
- INFO `tree gone`: `axl.tree`, `axl.slots` (an integer, retired this pass
  for that tree), `axl.detail` "retired <N> slot(s): its tree directory no
  longer exists". One per tree per pass.
- WARN `tree unreadable`: `axl.tree`, `axl.detail` (the error, or "no answer
  to a stat within 2 s"). Once per episode. An episode runs from the first
  failed stat until a stat succeeds or finds the tree gone. A pass that
  looked at none of the tree's guests (all busy or re-parking) leaves it open
  while the tree has a guest that is not retired. Episodes live in memory
  only.
- A retired IDLE guest's QEMU is killed after the pool's lock is released,
  never under it.
- Once `close()` has begun, a pass retires, logs and deletes nothing. That
  holds both for a stat that answers after `close()` began and for a
  `close()` between a pass's retire and its log (14b9003e).
- A pass that raises (a stat thread that would not start, a log sink that
  raises) is logged WARN `tree check failed`, at most once a minute, and the
  reaper goes on.

**Timeouts name their wait.** A plain `TimeoutError` from asyncio, or a socket
timeout, carries an empty or bare "timed out" text. Records read `boot failed`
"TimeoutError: ", `park failed` "TimeoutError: timed out", and `unhealthy at
lease` "/ping: TimeoutError". Each is now wrapped where it is raised or
caught, and keeps its exception type: a QMP connect stays a plain
`TimeoutError`, which the boot-timeout rule (§6.14) depends on.

| wait | text |
|---|---|
| a QMP connect (`Qmp`) | `QMP connect to <sock>: no answer within <t> s` |
| `/park` (`Guest.park`) | `/park not answered within 5 s` |
| the health check's `/ping` | `agent /ping not answered within 5 s per step` (each socket wait is bounded, not the total) |
| the health check's QMP status | the QMP timeout's own text, else `QMP: <type>` |
| a cold start's QMP wait | `the cold-started QEMU never served QMP within <t> s:` (an exited QEMU: `...exited before serving QMP:`) |
| a cold start's virtiofsd socket | `virtiofsd did not start within 10 s:` (exited: `virtiofsd exited before making its socket:`) |

`tree_gone` and `timeout_texts` in `pool-cases.py` (`--state`) are the tests.

### 6.16 A guest restored paused, and the holder on every per-lease record (2026-11-15)

**A restore leaves the guest RUNNING.** QEMU's `snapshot-load` keeps the
VM's run state: its load job stops the VM, loads, and restarts it only if
it was running. A guest its holder PAUSED over the lease's QMP socket
(`stop`, as `test-e1000-upload-stall-qemu.sh` does around its stall) and
never continued -- the test killed mid-pause -- is still `paused` after the
load (measured: `paused` before and after, not `restore-vm`), its agent
unable to answer. The pool then waited out the restore's 30 s agent wait
and logged `reset failed | restore: the agent did not answer within 30 s`
(one such failure, 2026-11-15 13:22Z, guest `gcc31c86b`, holder unknown --
which is the second half of this section). And a guest found paused by the
release's own health check was counted `guest-hung` and REPLACED (stopped,
the next lease cold-starting it): measured RED for this section, so the
13:22Z `reset failed` was a pause that landed after that check.

**The RELEASE run-state map** -- by the guest's QMP status (`query-status`
RunState) at release, for a class that resets by snapshot. The peer Rust
pool (axlvmpool) implements this same table:

| QMP status at release | action |
|---|---|
| `running` | the normal path: restore `clean`; the agent must answer within the restore's wait, else `reset failed` and the guest replaced |
| `paused`, `debug`, `suspended` | RESTORE: resume, restore `clean`, and log WARN `restored a paused guest` with the prior status. `paused` and `debug` get `cont` FIRST -- before the sweep of the lease's forwards and hot-added devices, since a paused guest never acknowledges a device_del and sweeping first would burn the whole removal wait and retire the guest -- and `cont` again if the load left the VM stopped. If the agent then does not answer within the restore's wait: `reset failed`, replaced, as for `running` |
| `shutdown`, `internal-error`, `io-error`, `guest-panicked`, `watchdog`, `prelaunch`, `inmigrate`, `postmigrate`, `finish-migrate`, `save-vm`, `restore-vm`, `colo`, and ANY status not named here | REPLACE: the release answers `replaced`, cause `guest-hung`, detail `QMP status <status>` |

Why `shutdown` is REPLACE: QEMU refuses `cont` there until a reset
(`runstate_needs_reset`), and `stop` does not change it; our guests run
without `-no-shutdown`, so only a test that set QEMU's shutdown action to
`pause` reaches it. (A `system_reset` before the load, then `cont`, does
bring such a guest back -- measured with a real guest -- but the map keeps
it REPLACE, agreed with the peer.)

Why `suspended` is RESTORE with no `system_wakeup`: in QEMU 10.0 `cont` on
a suspended VM is a silent no-op (`qmp_cont` returns at once), and the
snapshot-load resumes it by itself -- the load's system reset and the clean
snapshot (saved running) clear QEMU's was-suspended flag, so the load job's
resume (`snapshot_load_job_bh` -> `vm_resume` -> `vm_prepare_start`) starts
the vCPUs `running`. A `system_wakeup` instead would run the x86 machine's
wakeup, a reset into the firmware's S3 resume path: wrong for an image just
restored running. So a suspended guest is left suspended through the sweep
(its device_del sent all the same, below) and is resumed
by the load; a QEMU that left it suspended after the load
would fail the restore's `must run` check -- `reset failed`, replaced,
never a guest handed out stopped. Not exercised with a real guest (an OVMF
guest has no S3 trigger from the Shell): the stand-in models QEMU 10.0's
source.

**A suspended guest holding a hot-added device: the device_del is sent
anyway.** `cont` is a no-op on a SUSPENDED guest, so the sweep cannot run
it first -- but whether a device_del completes on stopped vCPUs depends
on the device, so the sweep does not guess. MEASURED (2026-11-15, QEMU
10.0, a pool guest of class `standard`): a usb-storage stick hot-added on
the xHCI (`axl_usb0`), the guest stopped with QMP `stop` (`paused`, vCPUs
not running), device_del'd -- gone from qom-list in 0.6-0.9 ms, as fast as
on the running guest (5.7 ms); a USB unplug is the device model's own, no
guest acknowledgement involved. A PCI unplug, by contrast, waits on the
guest. So the suspended guest's device_del is sent: a usb-storage stick
leaves, and the load resumes the guest (WARN `restored a paused guest`,
`suspended`); a removal that never completes is caught at the deadline's
re-read -- `NotRestorable`, `QMP status suspended`, REPLACED (stopped,
its clean state kept: the cold start's new QEMU has none of the lease's
devices), not retired. Our UEFI guests never enter ACPI S3, so the
suspended state itself is exercised by the stand-in, which models the
measured usb behaviour (`usb*` unplugs whatever the run state, `pci*` only
while running).

**No early `cont` for a keep = "lease" class:** its release sweeps no
devices (the stop discards them) and then STOPS the guest, so running it
first would only let its in-flight writes reach the host. Its restore
before the stop still resumes it, and the WARN is logged the same. The
early `cont` is in BOTH the release's reset and a lease's RESTORE (§6.9);
a RESTORE keeps the lease running, so it has it for every class.

Where the Python pool differs from that table's words: a REPLACED guest is
STOPPED with its clean snapshot kept, and the next lease COLD-STARTS it
(~0.4 s) -- it is not retired and booted anew -- as for every replaced
guest here (pool.py RELEASE); a new QEMU, so anything the test changed in
QEMU itself (a shutdown action) is gone too. A restore (the release's, or a
holder's RESTORE, §6.9) that meets a REPLACE state anyway -- the state
changed after the check, a holder's `reset -s` landing late -- refuses
before loading anything (`restore: QMP status <s>: not restorable, the
guest is replaced`; `Guest.resume()` refuses the same way before its
`cont`, and so does the sweep of a hot-added device, below). The
release's reset then takes the release-time REPLACE outcome, as if the
check had seen that state: the guest STOPPED, its clean state kept,
logged WARN `replaced at reset` with `axl.cause` = `guest-hung` and
`axl.detail` = `QMP status <s>` (the release itself has already answered
`returned`); a guest whose key went stale meanwhile is retired instead,
logged the same, and one an operator ended under the reset is `reset
abandoned`. Any other failure is `reset failed`, the guest retired: the
agent silent after a good restore, a sweep that cannot remove what the
lease added -- and a state that turns in the instant between one of
those reads and the act it guards (a device_del's removal wait, the
load), which no read can close. A RESTORE that meets a REPLACE state
fails and takes the lease back.

**The sweep reads the run state before any device_del.** When
`Guest.sweep_devices()` finds devices the lease hot-added, it reads the
run state first, in its own session -- a device_del sent to stopped vCPUs
is never acknowledged (a PCI unplug waits on the guest) and would wait
out `DEVICE_GONE_TIMEOUT_S`, then `reset failed`. `running` goes on. For
a snapshot class (the release's reset, and a holder's RESTORE), whose
restore takes the guest back to clean next, `paused` or `debug` is
continued (`cont`) and returned, for the WARN `restored a paused guest`,
and `suspended` goes on as it is (above). Every other state is refused
(`NotRestorable`, the outcome above): a REPLACE state, and, for a `reuse`
or `reset` class, `paused`, `debug` and `suspended` too -- with no clean
state to go back to, the map makes any status but `running` guest-hung,
and continuing it would park a guest IDLE mid-state. That refusal needs
devices to sweep: a reuse or reset guest paused with NOTHING the lease
added is not read by the sweep at all, and it is not parked IDLE
mid-state either -- its agent cannot answer, so the park (reuse) or the
reset's agent wait (reset) fails loudly, `park failed` (stopped) or
`reset failed`. A removal still not done at the deadline re-reads the
run state in the same session: any state but `running` is refused the
same way -- one turned meanwhile, a stopped guest whose unplug cannot
complete, and a snapshot-class guest found PAUSED there too: the bound
is spent, so it is replaced (stopped, state kept), not continued and
swept again, and replacing beats the retire a `reset failed` would be.
Only a running guest whose device will not leave is `reset failed`. The state the sweep continued is RETURNED
(`Pool._drop_leftovers`), never kept on the guest: a keep = "lease"
release sweeps no devices, and a field left from the lease's RESTORE
would log its WARN a second time. A sweep with nothing to remove reads
nothing: it sends nothing a stopped guest must answer.

**The release's check hands its run state to the reset.** The status
`Pool._health` read at release goes to `Guest.resume(status)`: for
`running` -- nearly every release -- resume opens no QMP session at all
(nothing to continue), and the restore's own `query-status`, in the
load's session and before anything is loaded, is the re-check that
catches a state turned REPLACE meanwhile (with the sweep's own read,
above, when there are devices to remove). So a running guest's release
opens one QMP session fewer: the check's, the sweep's two (forwards,
devices) and the load's -- four, where it was five. Any other status is
read again in a session of its own, and continued there when it is a
state `cont` resumes (`paused`, `debug`; `suspended` is re-read but left
for the load): a `cont` sent on a state turned REPLACE would meet QEMU's
own refusal instead of the map's. A holder's RESTORE has no earlier read
to pass on, so it still reads in resume() as well. A class that does not reset by snapshot (`reuse`,
`reset`) has no clean state to go back to: there, as at every LEASE's
health check, any status but `running` is `guest-hung`. Where it lives:
`RESTORE_STATES` and `CONT_RESUMES` in guest.py, read by `Guest.resume()`
(before the sweep), `Guest.restore()` and the release's
`Pool._healthy(restoring=True)`.

| record | attributes |
|---|---|
| `restored a paused guest` (WARN) | `axl.guest`, `axl.lease`, `axl.holder`, `axl.prior_status` = the prior status, seen before the early `cont` (`paused`, `debug`, `suspended`), `axl.detail` = `QMP status <status> before the restore` |
| `replaced at reset` (WARN) | `axl.guest`, `axl.lease`, `axl.holder`, `axl.cause` = `guest-hung`, `axl.detail` = `QMP status <status>` -- a REPLACE state the reset met after the release's check; the guest is stopped, its state kept |

Both ways back to clean resume: the release's reset and the holder's own
RESTORE (§6.9). stop/cont are therefore no longer on the lease contract's
forbidden QMP list (pool.py): a test may pair them.

**Every per-lease record names its holder**, `axl.holder`: the lease
request's `holder` (a test's or client's name -- `axlpool lease` sends the
test script's, `holder_and_est`; the name `axlpool top` shows as HELD BY).
The records: `leased`, `released`, `restored`, `restore failed`, `lease
held too long`, `lease taken back`, `operator stop` / `operator kill` (and
`operator <op> refused`) of a held lease, and the release's reset path --
`input drained`, `forwards dropped`, `devices dropped`, `restored a paused
guest`, `reset failed`, `reset abandoned`, `replaced at reset` -- which
now carry `axl.lease` too, so a failed reset names the lease and the test it followed. Absent:
on a record of no lease (`unhealthy at lease`, an IDLE guest's `operator
<op>`, the guest-level `parked` / `park failed` / `park unsupported`,
boots and cold starts), and on any record of a lease that named no holder
(a direct `Pool.lease()`, or a wire lease without the field) -- OMITTED,
never "". The name is fixed: the Rust pool emits the same attribute. This
pool has no `files not kept` or `lease not renewed` record.

Tests: `test-pool-paused-qemu.sh` (`pool-cases.py --paused`, X64, ~35 s):
the map table-driven over every RunState and an unknown one, against a
run-state stand-in modelling QEMU 10.0 (`StatusQmp`: the release's health
check, `Guest.resume()` and `Guest.restore()` -- which commands each sends,
and the refusals); with real guests a lease paused and released comes back
IDLE, resumed before its sweep (`SweepStatePool` records the run state as
the sweep begins: `running`), and serves the next lease RESTORED; the
holder's RESTORE of a paused guest likewise; a keep = "lease" guest paused
at release is NOT resumed before its sweep (`paused` there) and is
stopped; one WARN each, no reset failure. A guest shut down under shutdown action `pause` is REPLACED
(`guest-hung`, `QMP status shutdown`) and the next lease cold-starts it.
RED before the fix: REPLACED `guest-hung`, a RESTORE failed after 30 s.
Not with a real guest: `internal-error` and the other REPLACE states but
`shutdown` (no reliable way to put an OVMF guest there), `debug` and
`suspended`; nor a PCI device_del against a paused guest (OVMF does not
complete a PCI unplug even running, so it cannot tell the order apart --
the sweep's run state does). The holder's attribute: `service-cases.py` (a
wire lease's `leased` / `released`, and its absence on an unnamed lease)
and `stuck_devices` (`--settings`: the `reset failed` record's lease and
holder).

## 7. What it buys -- the census (2026-11-03)

`lib/pool-census.py` over one profiled, uncached run per arch (every launch
recorded with its command line: `launch|` records, `lib/profile.sh`), the
classes keyed on what a pooled guest could not change after boot:

| | X64 | AARCH64 |
|---|--:|--:|
| guest launches | 341 | 173 |
| tests that boot | 221 | 122 |
| distinct guest shapes | 68 | 36 |
| top four shapes | **223 launches (65%)** | **123 launches (71%)** |
| their single-shape tests' work | ~5,520 s of 8,144 s | ~4,390 s of 5,620 s |
| tests booting more than one shape | 17 (1,042 s) | 7 |

**The top four shapes are one machine built four ways.** `run-qemu.sh`'s
plain guest (no devices, `-net none`) and `common-test.sh`'s (xHCI + USB
mouse/tablet/hub + RNG) with an e1000, with `-net none`, or with QEMU's
DEFAULT NIC because no `-net` was given. A pool serves them with ONE
standard guest per arch -- the superset (xHCI, USB, RNG, e1000 or virtio-net
on user networking) -- to the extent the tests tolerate the extra devices;
a test that enumerates PCI or USB is the kind that will not. Unifying the two
launchers on that machine is worth doing on its own. (`common-test.sh`'s
AARCH64 guest also carries `virtio-rng-pci` TWICE -- an accidental
duplicate.)

The tail is real variety, not noise: debug OVMF with screenshots (16 X64
launches), virtio-net guests, VGA/GOP guests, TCG crash guests, and the
network-topology tests (the three `test-sshd-start*-qemu.sh` boot six distinct
shapes: two NICs, a link-down NIC, hub-joined NICs, no option ROM). Those
stay `fresh`. *(2026-11-14: they still do -- a lease's agent NIC is up and
addressed, which is exactly what their guests must not have; §6.12, "The
sshd suites on a lease", lists them with the other `sshd` tests left
booted and what each waits for.)*

**The saving.** A restore instead of a boot saves ~4.4 s (X64) / ~8.8 s
(aa64) per launch on a quiet box; under the suite's own load boots are
slower, so read these as floors:

| | pooled launches | saved work | wall clock |
|---|--:|--:|--:|
| X64 | 223 | >= ~980 s | **>= ~100 s of 980 (10%), up to ~20% under load** |
| AARCH64 | 123 | >= ~1,080 s | **>= ~110 s of 711 (15%), up to ~30% under load** |

**The cost is per-test conversion, not the pool.** Each of the ~160 tests in
those shapes builds its own disk, writes a `startup.nsh` and reads the serial
log; a pooled test instead stages through the share and runs commands
through the agent. The conversion is mechanical but touches every one of
them, and is where most of the work sits.

Not counted: typing that tests do today over serial at ~10 ms a character,
and QEMU process churn falling from hundreds of launches per run to the pool
size. **The pool is not a 2x.** The rest of the work is test bodies -- fixed
stalls, network waits, timeouts; the profile's top entries
(`test-cpu-spike-qemu.sh` 180 s, the console-device suites, the `sshd` suites
at ~130 s) are that kind, and a pass on them is the other half of a
wall-clock cut.

## 8. Phases

0. **Census -- DONE 2026-11-03** (§7): every launch recorded, the `sshd`
   gap closed, 65% / 71% of launches in one standard guest per arch.
   Reset levels are assigned per test as tests convert.
0b. **One standard guest from both launchers -- DONE 2026-11-03.**
   `common-test.sh` and `run-qemu.sh --bridges` both ask
   `build_qemu_base_cmd ... standard` for `qemu_standard_devices` (root port
   at 00:02.0 with the ONE virtio-rng behind it, xHCI at 00:03.0 with mouse,
   hub and tablet) and take the boot-menu wait from `qemu_boot_wait_args`; a
   test that chose no network LAUNCHES the standard NIC, stated (all three
   launch paths, `stage-lib.sh` included). `test-standard-guest.sh` pins it
   with the census classifier itself and a stub QEMU that records what the
   launchers really start. Two things stayed as they were, deliberately:
   - **A plain `run-qemu.sh` guest is still the bare machine.** softbmc
     launches through it and its PCI goldens pin that layout (the first cut
     put the root port in every guest and would have shifted softbmc's
     devices a slot); uefi-devkit calls `build_qemu_base_cmd` directly.
   - **USB is opt-in there for cost too**: each USB device is ~0.2 s of boot
     (X64 2.25 s plain against 2.78 s with the set; AARCH64 6.7 s against
     7.3 s), and its headless screenshot baselines expect no pointer. The pool
     makes the cost moot for pooled launches, so it is revisited there.
   **Slots are pinned** because removing AARCH64's duplicate RNG moved its
   xHCI from 00:03.0 to 00:02.0 and failed an exact-string `lspci` check;
   pinned, both arches number the standard guest identically.
1. **AXL prerequisites, test-first**: a Shell execute that reports the
   command's status (§2.1), and a first-word resolution query for nested
   Shells (§2.3), and the adaptive network latency mode in
   AxlLoop/AxlNet (§2.2).
1b. **Agent, HTTP transport -- DONE 2026-11-03** (§5.1; one `exec` verb,
   test-first, both arches). The mailbox transport (no-NIC fallback) is
   DEFERRED, not dropped (Mike, 2026-11-03): no pool class here lacks a
   NIC. It is owed -- built in this project when a no-NIC class appears,
   and otherwise a feature of the standalone Rust pool service (§6.2), whose
   other consumers (SoftBMC, axl-webfs, AGT) may boot guests without one.
2. **Pool manager + CTest resource groups -- DONE 2026-11-09**, with the X64
   plain class; move the single-boot plain tests over and measure the wall
   clock against §1. (The service, merged with the CMake port; every CTest
   preset leases by default, §6.7.)
3. **Remaining classes, AARCH64, and `verify.sh`'s unit runs -- DONE**
   (`test/pool/classes.toml`'s classes on both arches; `verify.sh` runs
   every unit binary on a leased `unit` guest, the unit-mp pass on
   `unit_smp4`).
4. **`sshd` exec** over the agent (an AxlSsh feature: OpenSSH parity).

## 9. Decisions open

Saved for the Rust service's design (Mike, 2026-11-03; §6.4):

- **An all-Rust project, including the launcher** (Mike, 2026-11-04):
  `run-qemu.sh` stays, and stays valuable, in axl-sdk, but the Rust
  project builds its OWN QEMU launcher in Rust rather than calling it --
  the script has grown unwieldy for bash. The behaviour to carry over is
  what the pool depends on: the standard devices (`--bridges`), `--qcow2`
  and `--state-dir`, `--hostfwd-bind`, the dry run with its
  `AXL_DRYRUN_TMPDIR` / `_STAGED` / `_INPUT` facts (the class key), the
  `QEMU_PID`/`VIRTIOFSD_PID`/`HOSTFWD_*` report, virtio-fs, the -nonest
  launcher and the locked host-port allocator.

- **QMP in the Rust project** (Mike, 2026-11-04): QMP over Unix sockets
  is the only control channel, through
  [qapi-rs](https://github.com/flatkvm/qapi-rs) (types generated from
  QEMU's own QAPI schema; tokio) behind a thin trait of our own, since its
  release cadence is modest. The guest monitor is event-driven (§6.6), on a
  persistent connection per guest. Tests do NOT get the guest's QMP socket:
  the service holds the only connection and offers a narrow proxied subset
  (key and pointer input, `set_link`, screenshots) through its API, so a
  test cannot `quit` or reconfigure its guest, and nothing contends with the
  event connection. (axl-sdk's Python pool still hands `AXL_POOL_QMP` to a
  trusted in-repo suite.)

- **Result storage:** JUnit files per run (recommended first), or a
  KCIDB-like store across runs -- history and flaky-test detection are
  what would justify the store.
- **Telemetry export:** JSON lines only (recommended until a collector is
  worth running), or OTLP export to an OpenTelemetry collector as well.

Earlier:

- ~~Where the pinned agent comes from~~ -- decided: each arch's build in
  the service's own tree (§6.5).
- Whether `sshd`'s launcher starts the agent itself, so `ssh host cmd` works
  after one `sshd` command.


### The host-wide memory bound (2026-11-17)

Each pool's `mem_cap_mb` is its OWN (half of MemTotal by default). Several
pools at once -- the shared service, the private pools the `test-pool-*`
cases start, axlvmpool's test pools -- plus the booted tests' QEMUs and the
builds beside them could promise the host several times over, and did:
swap filled from 3.8 GB free to 0 in three minutes at 17:53 with 9-16 GB of
RAM free (~27 aa64 guests, ~10 GB, at once). So `Pool` admission is also
bounded by the HOST, on by default:

- a start may use only `MemAvailable` less a reserve (`host_reserve_mb`,
  default max(2 GiB, 10% of MemTotal); `None` turns it off) less what the
  pool's running guests have yet to make resident (class RAM minus RSS: a
  booting guest is not out of MemAvailable yet, or concurrent starts all
  pass) -- as a cap on the pool's `used`, so the existing LRU-idle
  eviction and wait-for-room apply unchanged;
- a lease waiting on host memory re-polls every `HOST_REPOLL_S` (1 s):
  memory freed outside the pool notifies nobody; at its deadline it misses
  `host-memory` with the figures (kept from the LATEST room decision across
  passes -- the pass that reaches the deadline need not retry a start);
- a class over MemTotal less the reserve is refused at once (`over-cap`);
- a host-bound eviction is logged `evicted under the host memory bound
  (<figures>)`; dying guests' RAM is not counted again when the host bound
  binds (MemAvailable already lacks it).

The service unit sets `MemorySwapMax=0` (`units.py`): its guests never swap
(a swapped guest is slow and fails timing bounds). axlpool 71930af6;
axlvmpool matches it. Builds are the other source and are capped in their
own scopes (axlvmpool b8e7018: MemoryHigh 6G, MemoryMax 8G,
MemorySwapMax 0, CARGO_BUILD_JOBS 4).

### The files QEMU loads by name are in the class key (2026-11-25)

A class key (`klass.py class_key`) covered the files a class's argv names
-- its firmware, a `romfile=` -- but QEMU also loads files it finds itself:
each NIC's default option ROM, q35's VGA BIOS and `kvmvapic.bin`, an
`-option-rom`. Once loaded they are guest memory, so a snapshot carries
them, and one replaced in QEMU's installation in place left every snapshot
silently stale. `datafiles.py` finds each where QEMU would (its data
directories, the installation's included) and the key covers their bytes,
mirroring axlvmpool's `data_files`/`find_data_file` (its DESIGN item 98)
file for file, so both pools invalidate a class on the same edits. The
tables are QEMU 10.0's; a class adding a device whose ROM they do not list
grows them in both pools, and an option whose files they do not model is
refused (`DataFileError`) rather than keyed without them.
`test/pool/datafiles-cases.py` and `klass-cases.py` pin it
(axl-sdk f383ffd1).

### The /dev/shm bound (2026-11-25)

Guest RAM is a file in `/dev/shm` (`memory-backend-file,id=axlmem,
mem-path=/dev/shm,share=on`, for virtio-fs), and that tmpfs has its own
size beside the host's memory (half of RAM by default). A snapshot READS
every page of the guest's RAM, and a read fault on a never-written page of a
shared tmpfs mapping allocates it, so every `savevm` (and every cold
restore's `loadvm`) makes the guest's WHOLE RAM resident there: measured,
a 512 MiB guest holds 512 MiB of `/dev/shm` once booted. Several pools each
inside their memory bound -- swap keeps MemAvailable up -- filled it on
2026-11-25: 31 guests died of SIGBUS mid-`savevm` (the kernel turns ENOSPC
on a tmpfs fault into SIGBUS), shmem at 16.5-18.4 GB of 20 GB. So `Pool`
admission is also bounded by `/dev/shm`, on by default -- axlvmpool's rule,
the same figures (its DESIGN item 104):

- `free`/`size` are `statvfs` of the RAM's directory (`f_bavail`,
  `f_blocks`); no answer, or size 0, is no bound. The reserve is
  `shm_reserve_mb`, default 10% of size; `None` turns the bound off;
- what a guest HOLDS is its RAM file's allocated blocks (the fd whose link
  starts `/dev/shm/qemu_back_mem.axlmem.`, `st_blocks*512`: exactly what the
  tmpfs charges); `pending` is what the running guests can still allocate,
  class RAM less held -- a boot's guest read from its snapshot gate on, a
  cold start (whose QEMU is not known yet) at its full RAM, a guest being
  stopped not at all;
- a start fits when its RAM fits `free - reserve - pending` plus what the
  LRU idle guests it would stop give back (`max(RAM, held)` each) -- the
  same eviction and wait-for-room as the memory bounds; at its deadline the
  lease misses `host-memory` with the figures; a class over size less the
  reserve is refused at once (`over-cap`);
- a boot's snapshot waits at a gate (`Guest.boot`'s `snapshot_gate`) until
  RAM less what the guest already holds fits, stopping LRU idle guests for
  it one thread each and reading statvfs again, waiting for any stop or
  kill in flight first, guests at their own gate left out of each other's
  pending. At the boot's deadline it misses `host-memory`: a host
  condition, never cached as the class failing to boot -- nor when the
  boot outlives its lease (`_late`). A lease that times out while its boot
  waits there misses `host-memory` with the gate's figures. The gate gives
  up at once when the pool closes or the slot is killed or retired, so
  `close()` never waits out a boot's timeout there; its stops are counted
  as starts, which `close()` waits for;
- evictions are logged `evicted under the /dev/shm bound (<figures>)`, and
  `... for a snapshot (<figures>)` from the gate.

`test-pool-lifetimes-shm-qemu.sh` (the start) and
`test-pool-lifetimes-shm-gate-qemu.sh` (the snapshot) pin it against real
guests, with a stand-in statvfs that the pool's own QEMUs fill as the tmpfs
would.

### Classes only axlvmpool serves: the off-network sshd boots (2026-11-27)

P6 slice 5 (axlvmpool DESIGN §11 items 96 and 99) moves the five
off-network sshd tests onto classes that only `axlvmpool.toml` defines, one
per boot (`sshd_<test>_<boot>`): its NIC set the boot's own (`nics`, which
REPLACES the pool's NIC), every NIC ROM-less, the agent axlvmpool's resident
ROM reached on the serial channel alone, `agent_runner = true` (the pooled
prologue runs `exec`), and `args = ["--bridges"]` on `plain` -- the standard
guest without its NIC option, so sshd draws on the same virtio-rng as the
booted runs. The owner decided (2026-11-27) that a test booting several
such machines is SPLIT into one test per boot, and that the class is trusted
for its NIC set, with a parity test holding the two equal. What it took on
this side:

- **A lease whose agent is on a socket is a lease.** Such a lease has
  `AXL_POOL_AGENT_SOCKET` and no `AXL_POOL_AGENT`; `axl_in_lease`
  (`scripts/axl-common.sh`) is the one test, for `common-test.sh`'s
  `_test_pooled` and `run-qemu.sh`. Before it, the test booted its own QEMU
  beside the lease it held, and passed.
- **The machine check has no NIC dimension for such a class.** Its class
  signature carries no `--net` (the agent has no NIC of the pool's,
  `axl_agent_on_socket`), a bare run compares the same way -- so
  `run-qemu.sh` trusts such a class for its NICs -- and a test whose NICs
  are the class's own says `TEST_POOL_OWN_NICS=1` (`sshd_boot`, for a boot
  naming its class), since its own NIC arguments would otherwise go
  uncompared.
- **Held at lease time, before anything runs** (`sshd_boot`): the lease is
  the boot's class; `SSHD_NET` is exactly the set `sshd_boot_nics` gave,
  nothing added; and that set as THIS run would boot it -- the host's
  e1000 driver or none, its link-down NICs down -- is the class's on this
  arch (the parity checker, run live). Any other is a loud refusal.
- **One copy of each boot's NIC set:** `test/integration/lib/sshd-pool-nics.sh`
  (`sshd_boot_nics CLASS`: the booted QEMU arguments, and the class to
  lease); `test-sshd-pool-nics.sh` holds every class's `nics`, per arch, to
  it (model, MAC, link, netdev, forward, ROM: none, default or a path), and
  the two lists of boots to each other. The checker refuses what the class
  could not be: a device property the class lacks, a `-netdev` no device
  uses or two devices share, two hubports on one hub.
- **A class the run's pool does not serve boots, said.** On axlpool these
  classes are in no resource spec, so ctest left the test "Not Run"; the
  registration now registers it booted and `integration.pool-unserved`
  names each such test and its class in the run's report. Only for a spec
  the pool GAVE: no spec at all stays the pool check's loud failure, and
  every guest= test still requires that check. A class in neither classes
  file still fails the lint (`check-test-meta`).
- **Five tests became ten, one boot each** (the boots and their checks moved
  word for word; each part's expected count is its boot's):

  | was | boots | now (`guest=`) |
  |---|---|---|
  | `test-sshd-start-qemu.sh` | two, race | `test-sshd-start-two-qemu.sh` (`sshd_start_two`), `test-sshd-start-race-qemu.sh` (`sshd_start_race`) |
  | `test-sshd-start-nolease-qemu.sh` | nolease | the same (`sshd_nolease`) |
  | `test-sshd-start-nonet-qemu.sh` | linkdown, alldown, nonic | `test-sshd-start-{linkdown,alldown,nonic}-qemu.sh` (`sshd_nonet_*`) |
  | `test-sshd-sweep-qemu.sh` | A, B, C | `test-sshd-sweep-{linkdown,nolease,race}-qemu.sh` (`sshd_sweep_*`) |
  | `test-sshd-rtk-qemu.sh` | one, nodir | the same (`sshd_rtk`: both boots are one machine, so one lease serves both) |

  A link-down boot adds nothing on a lease (the class downs the link) and
  so never SKIPs there; booted it keeps its QMP injector and its balanced
  SKIPs (`sshd_linkdown_net`, `lib/sshd-lib.sh`).
- **The one difference a HOST makes is a pool miss.** An x64 host without
  the e1000 driver (`lib/e1000-lib.sh`) boots these tests with no e1000,
  and the class has one: `sshd_class_nics_verdict` (`same` / `host` /
  `differs`, pinned by `test-sshd-pool-nics.sh`) routes that case to a pool
  miss, so the test boots as before, saying why. Any other difference is
  the test's or the class's and is refused.
- **The agent's channel is not a serial port.** Since axlvmpool's item 93
  the resident agent drives the pool's virtio-serial device itself
  (VIRTIO_DEVICE_PROTOCOL, BY_DRIVER|EXCLUSIVE; port 1 a virtserialport),
  so VirtioSerialDxe never binds it and no SerialIo handle exists for it: a
  lease's serial ports are a booted guest's. Before it, the agent's
  virtconsole port WAS a second SerialIo handle, held BY_DRIVER|EXCLUSIVE
  and enumerated before COM1 on q35 -- port 0 -- and sshd's "not written
  while serving" line named it as held (`SSHD_NOLOG`'s "or is held by
  another driver"). The harness still names the console's port by what it
  is, `sshd --log-port console` (`SSHD_LOG_HERE`), not by a number: the
  firmware's handle order is not the class's to fix, and real machines
  differ too.
- **The test's files are in the lease's share.** sshd names its drivers
  directory beside the image -- `FS1:\lease-...\drivers\x64` on a lease,
  `FS0:\drivers\x64` booted: `SSHD_GUEST_DIR`, which `sshd_boot` takes from
  `TEST_GUEST_CWD` (the volume the Shell mapped the share at). A file SFTP
  serves is NOT put there: the helper's file I/O runs in sshd's
  TPL_CALLBACK tick, which must never reach the virtio-fs share
  (VirtioFsDxe is not reentrant), so rtk's `full.txt` is on a TEST_DISK2
  stick its startup script finds by a marker, as sshd-sftp's tree is.

### The cutover: axlvmpool is the pool (P7, 2026-11-27)

After the P6 sign-off (the full suite on both pools, both arches: the same
pass counts, pooled counts equal but for named causes, the pool self-tests
green; axlvmpool `docs/DESIGN.md` item 96), the owner's go, in three axl-sdk
commits:

- **The defaults** (`a87bfc83`). The clients' default socket -- its one
  definition, `test/pool/poolclient/defaults.py` -- is axlvmpool's, and every
  harness call of the pool's command line (`scripts/axl-common.sh`
  `axl_pool_cli`) runs `axlvmpool` unless `AXL_POOL_CLI` names another.
  With neither on the host, that one helper gives a command that reports a
  pool MISS (`AXLPOOL-MISS: no pool service: axlvmpool is not installed ...`,
  exit 77): the pool check says so and a lease misses, so the tests boot,
  said -- a host with no pool reads as one whose pool does not answer
  (`test-pool-cli-knob.sh`). The skip cache keys the default client's bytes,
  as it keys a knob's. The rollback was exercised once before the deletion
  (the old socket and the Python client by settings alone, a scoped run
  green).
- **The deletion** (`fa0512f8`). `test/pool/axlpool/` and the tests that
  drove it are gone; after it, the only rollback is reverting the commit (the
  owner's call). What axl-sdk still runs itself is the client library
  `test/pool/poolclient/`, speaking the wire: axltest's lease client
  (`PoolClient`, the guest-used mark, `class_env`), the classes file's loader
  (`classes.py`), and the CTest registration's two queries -- `python3 -m
  poolclient code` and `resource-spec`, run in `test/pool` (the service's
  spec, else the tree's classes) -- which need no binary, so a host without
  the pool still registers. `test-poolclient.sh` keeps the loader's and the mark's cases.
- **The docs**, this note among them, and the Python `qemu.qmp` requirement:
  nothing imports it any more (the pool CLI's `qmp` is native), so CI's
  self-hosted check and `test/integration/py/requirements.txt` drop it
  (`test-ci-plan.sh` pins its absence, with a control), and the two booted
  tests that drive their own QEMU's QMP declare `needs=axlvmpool`.

The words of axlvmpool's CLI that axl-sdk's harness reads -- the `axlvmpool
<verb>: ` prefix, its no-service and no-answer lines, `AXLPOOL-MISS:` and
77, the class-key lines -- are recorded as contract in axlvmpool's
`docs/DESIGN.md` §4 ("The CLI's words axl-sdk now reads"): a change to them
comes to axl-sdk first.
