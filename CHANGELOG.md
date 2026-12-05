# Changelog

All notable changes to the AXL SDK are documented here. This project
follows [Semantic Versioning](https://semver.org/).

## 5.2.1 — 2026-12-04

### Added

- **`AXL_XML_REFORMAT_ASCII_OUT`: `axl_xml_reformat()` output that is pure
  ASCII.** For a file written through a channel that narrows each character
  to one byte (the UEFI Shell's `>a` redirect), where a non-ASCII character
  would land as a byte a parser rejects. Every byte written is below 0x80. In
  text and attribute values a non-ASCII character becomes a character
  reference, uppercase hex with no padding (`&#xE9;`, `&#x20AC;`,
  `&#x1F600;`), and a byte that is not well-formed UTF-8 a reference to its
  Latin-1 character (`&#xFF;`); a control character XML 1.0 cannot carry
  (0x00-0x1F but TAB, LF, CR) becomes its Control Picture (`&#x2400;` for a
  NUL). A CDATA section is closed and reopened around each run of escaped
  characters, never leaving an empty section; a leading BOM is not written.
  A character two text pieces split under `AXL_XML_REFORMAT_DROP_MARKUP` is
  judged whole, wherever the ~4 KiB drains fall. A declaration, PI, comment
  or DOCTYPE that would be written and holds a non-ASCII byte or such a
  control character has no ASCII spelling: the call returns `AXL_INVALID`
  with nothing written, the byte's line and column, and a message naming the
  construct (`non-ASCII in a comment with AXL_XML_REFORMAT_ASCII_OUT`);
  `DROP_MARKUP` leaves such markup out instead. Bit 29, reserved in
  `axl-json.h`; accepted with `LATIN1_OUT` (whose output it then governs),
  `UTF8_STRICT` and `KEEP_BLANKS`; the reader and writer refuse it.
- **`axl_free_pool()`: free a buffer the firmware allocated.** For the
  output of a UEFI service or third-party protocol whose contract is "the
  caller frees it with FreePool" (a vendor protocol's CHAR16 text, say), so
  a consumer's code needs no Boot Services call to release it. NULL is a
  no-op; refused above `TPL_NOTIFY` like `axl_free`; in DEBUG builds a live
  `axl_malloc` block passed by mistake is refused and named instead of
  corrupting the firmware pool. `axl_ucs2_pool_to_utf8()` converts such a
  CHAR16 string to an `axl_malloc`'d UTF-8 copy and frees the firmware's
  string in the same call. The library's own firmware-buffer frees, which
  were raw `FreePool` calls in fourteen files, now go through the backend
  (`axl_backend_free`); only the standalone pack stub and legacy
  IP4Config driver keep their own.
- **`AxlArgsStatus`: a stable code for every axl-args refusal.** A test or
  caller can now match WHICH error a command line produced instead of its
  English message: `axl_args_run_status(argc, argv, root, &status)` is
  `axl_args_run()` with an out-parameter, `axl_args_last_status()` reads the
  most recent run's after a plain `axl_args_run()`, and
  `axl_args_status_name()` spells a code (`"unknown-flag"`). Fourteen kinds,
  each documented with the message it accompanies; the messages are
  unchanged byte for byte. The `axl_args_run()` documentation now says
  where they go: stdout (it said stderr), then a blank line and the help.
- **`AXL_XML_REFORMAT_RECOVER`: `axl_xml_reformat()` lays out a malformed
  document instead of refusing it.** For a caller that prints whatever it is
  given (a truncated capture, tags an older printer split across lines) and
  kept its own fallback printer for `AXL_INVALID`. Input the call accepts
  without the flag is written byte-identically. Input it refuses -- a parse
  error, or an `ASCII_OUT` refusal -- goes through a tag-level layout pass
  that neither validates nor repairs: each construct on its own line, never
  split (a tag's whitespace becomes one space, so `</M` CRLF `odifier>`
  prints `</M odifier>`), depth +1 after a start tag and -1 before an end
  tag clamped at 0 whatever the names, `<a>text</a>` leaves on one line,
  whitespace-only text dropped and other text raw; an unclosed quote or a
  `<` with no `>` runs to the end as it stands; a `<` before anything but a
  name start, `/`, `!` or `?` is text. The call then returns `AXL_OK` with
  `err_line`, `err_col` and `err_msg` set to the error the call without the
  flag reports -- before, `err_msg` was always NULL on `AXL_OK`, so a caller
  that does not set the flag sees no change. Under `ASCII_OUT` the recovered
  output is still pure ASCII, escaped everywhere (names and comments
  included); `DROP_MARKUP` drops terminated markup, `KEEP_BLANKS` adds no
  layout (the output is the input), `LATIN1_OUT` maps as usual, and under
  `UTF8_STRICT` an ill-formed byte is one more error that triggers the pass.
  UTF-16 input is still refused. Bit 30, reserved in `axl-json.h`; the
  reader and writer refuse it.
- **PCI VPD: raw reads and the Identifier String.**
  `axl_pci_vpd_read_raw(addr, offset, buf, len, &got)` reads the VPD
  address space uninterpreted: any alignment (only the covering dwords are
  read), the range bounded by `AXL_PCI_VPD_SIZE` (32 KiB) and refused past
  it (`AXL_INVALID`, as is a dev above 31 or func above 7),
  `AXL_UNSUPPORTED` with no VPD capability,
  `AXL_TIMEOUT` when a dword's F flag never sets, `AXL_IO_ERROR` on a
  failed config access, and `got` counting the valid leading bytes on any
  failure. `axl_pci_vpd_ident(addr, buf, buflen, &len)` returns the
  Identifier String (large resource 0x82), which the keyword readers skip;
  `axl_pci_vpd_iter` is unchanged, so its callers see no new entry.
- **`axl_pci_set_config_access()`** routes every config-space read and
  write through caller callbacks instead of ECAM (NULL restores it; the
  replaced routing is returned), so a register-protocol device can be
  driven against a model. The unit tests use it for the whole VPD
  handshake.

### Changed

- **A minimal-runtime image no longer links library code it never calls.**
  A consumer's thin launcher (`axl-cc --release --minimal-runtime=args,log`)
  grew from 66,048 B under 4.7.5 to 92,160 B under 5.2.0; it is 81,408 B now,
  with no behaviour change. Three pieces were reached by an edge, not a call:
  `axl_guid_v5()` (under `axl_shared_driver_guid()`) hashed through the
  run-time `AxlChecksum` dispatcher, which links MD5, SHA-256 and mbedTLS's
  SHA-512 beside the SHA-1 it uses, and now calls AXL's SHA-1 directly
  (~8 KB); `axl_stdout_raw` / `axl_stderr_raw` moved to their own object,
  which `axl_stream_init()` resets and publishes through a weak hook, so only
  an image that names them links them and their console decoder (~2 KB); and
  argv's volume prefix is joined with `axl_strjoinv()` rather than formatted
  with `axl_asprintf()`, which linked the `AxlString` builder (~1.7 KB). The
  rest of the growth since 4.7.5 is real behaviour of the calls such a
  launcher makes (the driver loader's own file read, self-load refusal and
  packed-image detection, console line handling, stderr identity, the log's
  timestamps and `AXL_LOG` environment) and stays. That includes the two
  ~1.4 KB members a link map attributes to an edge: `axl-fs-replace`, which
  the map credits to the C runtime's `rename()` stub, keeps only
  `axl_fs_path_canonical()` for the loader's self-load refusal (`rename()`
  and `axl_file_replace()` are collected), and `axl-pack-format` keeps only
  the packed-image detection and the status strings of its warning.
  `gate.check-minimal-size` holds the line on both arches: a launcher-shaped
  probe (`test/runtime/fixtures/minimal-size-probe.c`) must carry none of the
  three, nor `axl_file_replace()`, and stay under a recorded ceiling, and a
  control that names them all (and calls `rename()`) must carry all of them.
- **The VPD completion poll is now time-bounded: 310 ms a dword.** The flag
  is read at once and then up to `AXL_PCI_VPD_POLL_COUNT` (3100) more times
  `AXL_PCI_VPD_POLL_INTERVAL_US` (100 us) apart, the budget of the legacy
  31 x 10 ms reader. It was 10000 back-to-back reads with no delay, which a
  fast host could exhaust before a slow device answered. It applies to
  `axl_pci_vpd_read` and `axl_pci_vpd_iter` too, which now also bound
  their capability walk (48 hops) and keep every read inside the 32 KiB VPD
  space.
- **sshd logs how long an input pause lasted.** Beside the existing
  `tx: resuming input, peak N bytes queued` line, a debug line
  `tx: input was paused for N ms`, on the monotonic clock.

### Fixed

- **The host tools on Ubuntu 26.04 / Debian and Python 3.14.**
  - `axl rsod-decode` finds a versioned `llvm-addr2line-N` (Debian and
    Ubuntu install no bare name without the llvm metapackage); it reported
    "not on PATH" with the tool installed.
  - `axl rsod-decode` looks for binutils that exist, the SDK's own first:
    `AXL_<ARCH>_BINUTILS_PREFIX`, then `axl-toolchains.conf`, then PATH
    (`aarch64-none-elf-` before `aarch64-linux-gnu-`, which Ubuntu does not
    package).
  - `run-qemu.sh --tpm` no longer puts swtpm's socket under `/dev/shm`,
    where Ubuntu's AppArmor profile for swtpm refuses it ("swtpm did not
    create its socket").
  - `axl-firmware-select.py` reports a firmware directory it may not search
    as unreadable, not as holding no code file, under Python 3.14.

## 5.2.0 — 2026-12-04

### Added

- **XML round trip: `axl_xml_reformat()` and the primitives under it.**
  `axl_xml_reformat(in, len, flags, stream, &line, &col, &msg)` re-emits a
  document one element per line (`AXL_XML_INDENT(n)`) or compact
  (`AXL_XML_DEFAULT`), streaming to an `AxlStream` in ~4 KiB pieces: empty
  elements as `<Value/>`, attributes in source order, text, attribute values
  and markup copied from the raw source bytes (entities, CRLFs inside text and
  CDATA survive exactly; nothing is escaped twice), the declaration, comments,
  PIs, DOCTYPE and a BOM kept, mixed content written inline, trailing NUL
  padding ignored. Malformed input writes nothing and returns `AXL_INVALID`
  with the 1-based line and column. `AXL_XML_REFORMAT_LATIN1_OUT` writes a
  byte that is not well-formed UTF-8 (the reader passes such bytes through)
  as its Latin-1 character (and a NUL inside the document as U+2400), so a
  UTF-8 console shows it rather than skipping or misdecoding it; well-formed
  UTF-8 is untouched. It is for display: the output no longer matches the
  source byte for byte. `AXL_XML_REFORMAT_KEEP_BLANKS` keeps the source's
  whitespace (every element inline; the token sequence round-trips with
  nothing dropped, unless markup is dropped too) and `AXL_XML_REFORMAT_DROP_MARKUP` leaves out the
  declaration, comments, PIs and DOCTYPE. `AXL_XML_UTF8_STRICT` (the value
  of `AXL_JSON_UTF8_STRICT`; reader and reformat) refuses ill-formed UTF-8
  before the first token, at the first byte of the bad sequence, with its
  kind in the message. The pieces are public: `raw` on every
  `AxlXmlToken`; `axl_xml_reader_attr_count()` / `axl_xml_reader_attr_at()`
  (attributes by source position, decoded and raw); `axl_xml_reader_new_full()`
  with `AXL_XML_SKIP_BLANKS` (drop layout whitespace, keep whitespace that is
  data) and `AXL_XML_REPORT_MARKUP` (declaration, PI, comment and DOCTYPE
  tokens); `axl_xml_writer_start_elementn()`, `axl_xml_writer_attribute_raw()`,
  `axl_xml_writer_text_raw()`, `axl_xml_writer_markup_raw()` and
  `axl_xml_writer_set_inline()`. The header now documents that the writer's
  string may be drained between any two calls, that the reader is
  byte-transparent (no UTF-8 validation), and that only nesting is limited
  (64), not text or document size. `AxlXmlWriter` and `AxlXmlToken` gained
  fields and `AxlXmlTokenType` four values (delivered only on request), so
  code built against them must be recompiled; a `switch` over the token type
  with no `default` now draws `-Wswitch`.

- **`axl_shell_which()` and the `which` tool: what the UEFI Shell runs for a
  name.** Matches come back in the Shell's own lookup order -- built-in
  (internal or dynamic), alias, `NAME:` drive change, then `NAME`,
  `NAME.NSH`, `NAME.EFI` across the current directory and `path`, the
  extension loop outermost -- first only, or all with
  `AXL_SHELL_WHICH_ALL` (`which -a`). A built-in is told from an
  application shipping a manual page by asking `GetHelpText` for both
  `NAME` and `.\NAME`; see the header for what that probe can and cannot
  see, and for its side effect (it may load `NAME.efi` to read its help).
  It answers for the shell actually hosting the caller: on the EFI 1.x shell
  (the EDK Shell) the order is alias, drive change, built-in (told by the
  shell's own `help NAME`), then `NAME.efi` (with a PE header) and
  `NAME.nsh` in the current directory and each `path` entry, the directory
  loop outermost and a name not ending in `.efi`/`.nsh` never tried as typed;
  on Dell's custom UEFI Shell a name not ending in `.efi`/`.nsh` is not run
  as typed.

### Changed

- **XML: the indenting writer no longer puts layout where it would change
  text.** Once an open element (or an ancestor) has text, or is marked inline,
  `AXL_XML_INDENT(n)` writes no line break inside it: `<p>hi <b>x</b>!</p>`
  stays one line instead of gaining a newline and indent inside `<p>`. In
  indent mode `axl_xml_writer_prologue()` and `axl_xml_writer_doctype()` now
  end their own line. Compact output is unchanged.

- **XML: the writer escapes TAB, LF and CR in attribute values and CR in text
  as character references** (`&#x9;` `&#xA;` `&#xD;`), the only form a
  conforming parser does not normalize away. `axl_xml_writer_prologue()` is
  now refused after a DOCTYPE, as it already was after an element.

- **XML: the reader refuses an XML declaration that is not first** (`XML
  declaration not at the start of the document`), skips a UTF-8 byte order
  mark, and refuses UTF-16 input at 1:1. Leading whitespace before the
  declaration is still accepted.

- **`axl_file_info()` returns `AXL_NO_RESOURCES` when memory runs out**, not
  `AXL_ERR`, so a caller can tell "no such file" from "could not ask".

- **The release tarballs and the `.deb` are compressed with `gzip -6`, not
  `-9`.** On a staged SDK a tarball packs about ten times faster and is 1.3%
  larger, and a `.deb` about three times faster and 1.8% larger. The contents
  are unchanged.

### Fixed

- **The XML reader refuses `]]>` in text.** XML 1.0 (section 2.4) forbids
  the sequence in character data outside a CDATA section; the reader
  accepted it, so `axl_xml_reformat()` could copy it into output another
  parser rejects. It is now a parse error, `']]>' not allowed in text`, at
  the `]` that begins it. An attribute value may still hold it, and
  `]]&gt;` is fine. A consumer reading XML from a non-conforming peer (a
  WebDAV PROPFIND response with a raw `]]>` in a name) now gets a parse
  error for that document instead of its contents.

- **`axl_stdout` / `axl_stderr` text into a file or pipe no longer depends
  on where a write ended.** A `\r` ending one write and a `\n` starting the
  next were each expanded on their own, so a CRLF cut between two writes (a
  buffered flush, `axl_xml_reformat()`'s ~4 KiB drains) reached a `>` or
  `2>` file or a pipe as CR CR LF -- two line breaks to a parser reading it
  back -- and a UTF-8 character cut the same way was dropped as invalid.
  Each text sink now carries up to three bytes of a cut character to its
  next write (the raw sinks' console path too), and into a file or pipe the
  pending `\r` as well. On the screen the `\r` is not carried: other
  writers move the cursor in between, and a doubled `\r` there shows
  nothing. A tool that writes a data `\r` and then the line's `\n` now
  puts one CRLF in a `>` file where it used to put CR CR LF. The state
  starts afresh for a new handle or a resident driver's next launcher.

- **XML: a DOCTYPE with a `>` or `]` inside a quoted literal or a comment**
  (`<!DOCTYPE r SYSTEM "a>b">`, an entity value holding `]>`) no longer ends
  early and turns the rest of the declaration into a parse error.

- **`axl_shell_execute_status()` refuses an alias for `exit` on the EFI 1.x
  shell too**, as its contract always said: the alias check now reads that
  shell's aliases (its UEFI variables), where before it found none and ran
  the line.

- **The x64 BIOS-window rule no longer risks a fault on firmware that
  unmaps the window.** 5.1.0 reports an undescribed `[0xE0000, 0x100000)`
  as RESERVED so gated reads find `$RCI` and friends there. On firmware
  whose page tables mark that window not-present, the read would have been
  a page fault. The region map now asks `EFI_MEMORY_ATTRIBUTE_PROTOCOL`
  about each of the window's 32 pages and applies the rule only when all
  are present; a page that reads `EFI_MEMORY_RP`, or whose probe fails,
  leaves the firmware maps alone to classify the window, with a debug log
  line naming the page and status. Without the protocol the rule applies
  as in 5.1.0.
- **The UEFI header generator no longer drops GUIDs the spec prints flat**
  (all eleven parts in one pair of braces, or closed with `)`, or with a
  line continuation before the last brace), and refuses a part wider than
  its field. 111 GUIDs were missing from
  `include/uefi/generated/guids.h` -- among them the TLS, Hash2, MTFTP6,
  Bluetooth and `EFI_MEMORY_ATTRIBUTE_PROTOCOL` GUIDs -- so
  `axl_protocol_guid_name()` and `lsproto` could not name them. Four
  hand-written copies in `axl-uefi-extra.h` (CPU and timer architectural
  protocols, SMBus host controller, the DXE Services table) and one in
  `src/fv/axl-fv.c` (Firmware Volume 2) are now the generated ones.

## 5.1.0 — 2026-11-30

### Breaking

- **A packed driver no longer loads without `axl_driver_support_packed()`.**
  Every AXL loader -- the `axl_driver_load*` family, `axl_driver_ensure*`,
  `axl_shared_driver_locate*`, `axl_image_load`/`axl_image_run`,
  `axl_service_start_embedded`/`axl_service_reload`, AxlNet's NIC-driver
  loads -- still recognises an image packed by `axl-efi-pack` (`axl-cc
  --compress`, CMake `COMPRESS`, the SDK's release tools), but now unpacks
  it only in an image that called `axl_driver_support_packed()`. Elsewhere a
  packed image is refused (`AXL_ERR`) with one warning, `cannot load <name>:
  packed image, and packed-image support is not enabled -- call
  axl_driver_support_packed() first`, and neither it nor its stub is loaded.
  The unpacker used to be on the common load path, so every image that
  loaded any driver or application linked the LZMA decoder (about 11 KB):
  an image that loads only raw drivers is now that much smaller (x64 DEBUG,
  a probe calling `axl_driver_load` alone: 106,496 -> 95,232 B). A launcher
  that loads packed drivers or applications adds one call at start-up:
  `axl_driver_support_packed();`. Staged service upgrades
  (`axl_service_start_staged`) enable it themselves.

- **A running service's loop lines no longer reach the console.** While an
  `AXL_SERVICE_DRIVER` image runs -- from the end of setup to the start of
  teardown, and again after a teardown that failed -- a line it logs above
  `TPL_APPLICATION` (its loop, a timer, an event notify) goes only to a log
  of its own (the newest 8 KB of whole lines, each with its date and time),
  which `status` shows: such a line could land in the middle of whatever the
  Shell was printing. Lines it logs at `TPL_APPLICATION` -- a foreground
  command calling into it, as the Shell's `ls` calls a filesystem driver --
  still print, and are kept too -- except one logged inside a call into its
  own console tap or device (a console share or renderer behind it, serving
  the Shell's own write), which is only kept. setup's and teardown's lines,
  the failure report and the leak verdict still print. A consumer whose
  launcher does not use `axl_service_main` and wants its running lines
  visible either shows them with `axl_service_log_print()` (its own `status`)
  or sets the descriptor's new `log_to_console = true` for the old
  behaviour -- a resident web server that logs each request, for one. A
  console already redirected to a serial port (`axl_log_set_console_serial()`)
  is left as it is.

- **`axl_log_ring_attach()` returns `int` (was `void`).** `AXL_OK`, or
  `AXL_ERR` for a NULL ring or a full log-handler table -- which used to
  attach nothing, silently. A caller that ignores the result builds
  unchanged; one that stores it in a `void (*)(AxlLogRing *)` pointer must
  change the pointer's type.

- **`axl_console_tap_uninstall()` and `axl_console_mirror_uninstall()`
  return `int` (were `void`).** `AXL_OK` when the tap or mirror is gone, and
  for NULL as before; `AXL_BUSY` from inside a key-notify callback, with
  nothing changed (call again once the callback returns); `AXL_INVALID` for
  a handle that is not the installed one. A caller that ignores the result
  builds unchanged; one that stores either function in a
  `void (*)(AxlConsoleTap *)` / `void (*)(AxlConsoleMirror *)` pointer must
  change the pointer's type. `axl_console_device_uninstall()` refuses the
  same in-callback case with `AXL_BUSY`.

### Added

- **`axl_driver_support_packed()`** (`<axl/axl-driver.h>`): the opt-in
  that links packed-image unpacking into AXL's loaders, modelled on
  libarchive's `archive_read_support_filter_xz()`. Idempotent, returns
  `AXL_OK`. `gate.check-pack-optin` holds the split: an image calling only
  `axl_driver_load` (or only `axl_image_load`, or every public loader) links
  no `Lzma*` and no `axl_pack_unpack`, and one that also calls this links
  both.

- **`run-qemu.sh --tpm` and `--tpm-state DIR`: a TPM 2.0 for the guest.** A
  swtpm the run starts (`SWTPM`, else `swtpm` on `PATH`, else
  `/usr/bin/swtpm`; an explicit `SWTPM` is the only place looked), its state
  in the run's temp dir or in DIR, kept across runs (the same seeds, so the
  same EK), wired as `tpm-tis` (`tpm-tis-device` on AARCH64). On a test
  pool's lease it uses the lease's own TPM when the lease's QEMU reports one
  (`test/pool/classes.toml`'s `tpm` class), whose state is the snapshot's.
  `test-tpm` and `test-tpm-seal` use it, and lease that class.

- **`run-qemu.sh --sendmouse "rel:DX,DY"` and `--sendmouse "wheel:N"`.**
  Relative moves (device counts) and wheel notches (N > 0 down, N < 0 up),
  in command-line order with the absolute `fx,fy[,click]` steps, on a
  `virtio-mouse-pci` added for them and bound to the display, so a wheel
  event cannot land on the absolute tablet. Every `--gpu`/`--screenshot`
  display device now carries `id=axl_display`.

- **`run-qemu.sh --mount` runs on a test pool's lease, and `--background`
  prints `MOUNT_DIR=`.** Inside a lease of a class with a mount of its own
  (axlvmpool's `mount = true`; `test/pool/classes.toml`'s `mount`), the
  guest's `fs1:` is the lease's own directory, filled from DIR when the run
  starts; a foreground run then copies back what the guest added, changed or
  removed -- only that, so what the host wrote into DIR meanwhile stays. A
  `--background` run, booted or leased, prints `MOUNT_DIR=` (the directory
  the guest's `fs1:` is: DIR when booted, the lease's when leased) beside
  `SERIAL_LOG=`, for a caller that reads the volume while the guest runs.
  `test-json-corpus`, `test-tar`, `test-tar-ctrlc` and
  `test-sshd-sftp-virtiofs` lease it instead of booting.

- **`sshd --log-port console` (`AxlLogPort console`)**: the log goes to
  the first serial port the console draws on, chosen by what the port is
  rather than its number. A port another driver holds can be enumerated
  before the console's -- a test pool's guest agent on a virtio-serial port
  is port 0 on q35, ahead of COM1 -- and then `--log-port 0` names the held
  port and the start is refused. With no port the console draws on,
  `console` stops the start, saying so.

- **`axl_serial_is_held()`.** True when another agent -- a debug agent, a
  Serial-Over-LAN redirector, a test pool's guest agent on a virtio-serial
  port -- holds a serial port EXCLUSIVE, by the firmware's open records. A
  console port is never held. `axl_serial_next()` still lists a held port.

- **The `.rpm` is signed.** rpm 6 (Fedora 45, and the RHEL after it)
  refuses an unsigned package, so `dnf install ./axl-sdk-*.rpm` failed there
  with "does not verify: no signature". The release now signs it
  (`scripts/sign-rpm.sh`) with an RSA-4096 key whose public half is
  published beside it as `RPM-GPG-KEY-axl-sdk` (fingerprint
  `E131E7489C913F66E734C20BC0A80A50C8E0B09E`). Import it once
  (`sudo rpm --import RPM-GPG-KEY-axl-sdk`, README). The `.deb` is unchanged.

- **A running service's own log, and `status` shows it.**
  `axl_service_log_text()` returns a snapshot of it (with a count of lines
  kept, for "what was logged since"), `axl_service_log_print()` prints its
  newest lines, and `axl_service_main`'s `status` -- and `sshd status`,
  `9p status` -- print the newest 10 under the state line (`-n N`, `-n 0`
  for none), as `systemctl status` shows a unit's journal. The log stays
  readable while the service is stopping. A launcher supervising in the
  foreground (`start` without `--detach`, `9p serve`; `axl_service_supervise()`)
  follows the log onto the screen, as `journalctl -f` does, so its running
  lines still appear -- whole and timestamped. `AxlService.log_to_console`
  keeps the old behaviour. sshd's own in-memory log is now this one:
  `sshd log` prints it, with each line's date and time.

- **`axl_service_status_print()`: `status` for a launcher with its own
  verbs.** One state line -- running, `degraded (why)`, `stopping (...)` or
  stopped -- under the label given, then the service's newest log lines,
  returning `status`'s exit code. `axl_service_main`'s `status` and
  `9p status` print through it.

- **`AxlLogEntry.realtime`: a ring entry keeps the record's time of day**
  beside its monotonic timestamp (`has_realtime` is false when the clock
  could not be read).

- **`AXL_STRINGIFY()`: a macro's value as a string literal**, for an args
  `default_value` taken from a number.

- **`axl_signal_reraise()`: a program that handles Ctrl-C can still stop the
  script that ran it.** The analogue of a POSIX handler re-raising SIGINT on
  itself: call it when the interrupt is what ends the program, and the
  runtime hands the Ctrl-C back to the Shell as it exits. Without it, a
  program with a handler lets its calling script go on (bash's rule).

- **`AxlShellResult.interrupted`: whether a Ctrl-C ended the line.**
  `axl_shell_execute_status` takes the line's Ctrl-C for the line rather
  than leaving it to end the caller, and says so here.

- **`axl_timer_resolution_relax()`: let the firmware tick slow while the
  machine is idle.** The other direction of `axl_timer_resolution_begin()`:
  the tick slows to the period asked for while no image holds a begin, and
  gives way to any begin at once. An idle OVMF guest's cost is almost all
  per tick -- its timer interrupt alone makes 8 VM exits a tick -- so an idle
  x64 QEMU guest went from 1,777 to 498 exits a second (1.7% to 0.5% of a
  host core; 7% to 1% with the host busy). The agent's new `POST /park` holds
  one until its next request (protocol 3, `/info` reports `was_parked`), and
  the test pool parks every guest on its way to IDLE.

- **`run-qemu.sh --no-ps2`: an idle x64 guest at a third to a half of the CPU.** An
  idle OVMF guest's PS/2 keyboard driver reads the i8042 status port 250
  times a second, and each read is an exit to QEMU: 1.6-2.9% of a host core
  for a guest doing nothing. `--no-ps2` (`-machine i8042=off`) takes the
  controller away -- 0.9% -- for guests nobody types on. Keys then need
  `--usb-keyboard`, and `--sendkey` without one is refused rather than lost.
  A no-op on AARCH64, whose `virt` machine has no PS/2. The test pool's
  resident classes use it.

- **`netinfo wait`: go on once the network is up, not after a guess.** A
  script that kicks DHCP (`ifconfig -s eth0 dhcp`) used to follow it with a
  fixed `stall` -- three seconds of busy-wait whether the lease took 200 ms or
  never came. `netinfo wait [-t SECONDS] [--nic N]` returns as soon as the NIC
  has its address (printing it), idle while it waits, and says so with status 1
  when none arrived in time.

- **`sleep`: a pause that leaves the CPU idle.** The UEFI Shell's `stall N`
  is `gBS->Stall`, a busy-wait -- the CPU (a virtual machine's vCPU too) runs
  flat out for the whole wait. `sleep` waits on a timer event
  (`axl_wait_ms`): measured on QEMU, `sleep 3` held the guest at 1-3% of a
  core where `stall 3000000` held it at 99%. GNU `sleep(1)`'s operands --
  `3`, `0.5`, `250ms`, `1m 30s` (summed); suffixes s, ms, m, h, d; no
  exponent or `inf` forms -- and its error messages; exit 130 when a Ctrl-C
  ends the wait early. As a wait it prints no clean teardown memory verdict
  in a debug build (`--verdict` does); a leak report it always prints.

- **`axl_mem_set_verdict_quiet`: a program incidental to a script stays out
  of its verdicts.** A debug build's teardown prints `mem: no leaks detected`;
  a wait between a test's steps would put that line into a log a harness
  reads as the program under test's -- vouching for one that printed none, or
  pushing an exact count of verdicts past what the test expects. Quiet leaves
  out the clean verdict only: a leak report is printed regardless. `sleep`
  and `netinfo wait` use it.

- **`axl_ws_try_send` and `AXL_WS_WRITABLE`: a WebSocket send that refuses
  instead of shedding.** `axl_ws_send` and the broadcast drop the oldest
  unsent frames when a client falls behind, which silently corrupts a
  stream a gap breaks (a VT terminal). `axl_ws_try_send` queues a frame only
  if it fits the connection's 512 KB budget now and otherwise returns
  `AXL_BUSY` with nothing queued and nothing dropped; frames it queued are
  never shed by the lossy senders. A refused connection gets one
  `AXL_WS_WRITABLE` event (per-connection handlers) once its queue drains to
  half the budget. `AXL_WS_WRITABLE` is a new `AxlWsEvent` value, delivered
  only to a connection that called `axl_ws_try_send`.

- **The CMake package builds static libraries: `axl_add_library`, and
  `LIBRARIES` on `axl_add_app` / `axl_add_driver`.** A project with one
  library linked by many images had no way to say so: every image had to
  list and recompile the library's sources, and an archive could not even
  be passed through `OPTIONS` (it reaches the compile too, and `axl-cc -c`
  refuses an archive). `axl_add_library(name srcs... INCLUDES dirs)`
  compiles each source once, with header tracking, and archives them; an
  image that names it in `LIBRARIES` links the archive after its own
  objects -- pulling only the members it uses -- and compiles with the
  library's `INCLUDES`, wherever in the project the library is declared.
  New one-step flag channels: `COMPILE_OPTIONS` and `INCLUDES` reach only
  the compile, `LINK_OPTIONS` only the link (`OPTIONS` still reaches both).
  A `LIBRARIES` entry that is not an `axl_add_library()` target is refused
  at configure, by name. One side effect for existing projects: the compile
  and link commands now expand CMake lists, so an `OPTIONS` entry holding an
  escaped `\;` is passed as two arguments.

- **`axl-cc --archive -o libfoo.a a.o b.o`**: a static library with the
  toolchain's own `ar`, recreated rather than updated, so an object dropped
  from the list leaves no stale member (`ar rcs` keeps one).

- **`AxlConsoleShare` (`axl/axl-console-share.h`): one console, shared live
  with any number of remote sessions.** The console binding `sshd` was built
  on, lifted out of `tools/` and made transport-agnostic: a session is any
  all-or-nothing write function that may refuse (`AXL_BUSY`) -- an SSH
  channel, a WebSocket via `axl_ws_try_send`. The share takes the console
  over, flushes its output to every session whole, skips a session whose
  transport is full and later repaints it from the screen model (never a
  torn sequence), reassembles input split across packets and queues a paste
  the 63-key ring cannot take (Ctrl-C jumps it), fits each session's
  terminal size (a larger one gets a scroll region, a smaller one a notice;
  0 x 0 follows the console), repaints every session and reports the size
  when the console is reshaped, cuts repaints only between whole UTF-8
  characters and whole escape sequences (each piece can be a WebSocket TEXT
  message), and counts console operations in flight so it never snapshots
  one halfway. Release and free are retryable. `sshd` now runs on it.

- **`axl_http_request_auth`: a handler reads the identity the route's auth
  callback resolved.** Only a WebSocket handler could (`axl_ws_conn_auth`),
  so an HTTP handler that needed the caller's name or role authenticated a
  second time -- for HTTP Basic, a second password-hash derivation per
  request. The server now keeps the callback's `AxlAuthInfo` with the
  request (an upload's handler finds it on every call); the accessor
  returns it, or `AXL_NOT_FOUND` on an open route and in middleware.
  `AxlHttpRequest` gains two fields for it (`auth`, `auth_set`), so its size
  changed: rebuild against the new header. Code that builds an
  `AxlHttpRequest` itself must zero it, as the server does.

- **The WebSocket outbound budget is public: `AXL_WS_OUT_MAX_BYTES`,
  `AXL_WS_OUT_MAX_FRAMES`, `AXL_WS_FRAME_HEADER_MAX` and
  `AXL_WS_WRITABLE_ROOM`.** The budget lived only in the server's source, so
  a consumer sizing its writes to what `AXL_WS_WRITABLE` promises had to copy
  the numbers -- and a copy that drifted could leave a writer refused after
  every WRITABLE. `AXL_WS_WRITABLE_ROOM` is the largest payload a try_send
  from the WRITABLE handler is guaranteed to fit (half the byte budget, less
  the largest server frame header); the server's own limits are defined from
  these constants.

- **`scripts/qemu-patches/0003-e1000-keep-frame-queued-on-full-rx-ring.patch`:
  QEMU's e1000 no longer drops a frame when the guest's rx ring is full.**
  Stock QEMU 10.0.0 loses it, and with iPXE's 8 rx descriptors a host->guest
  TCP burst lost its tail every time: a paced 1 MiB ssh upload stalled ~1.5 s
  in retransmit timeouts. The patch holds such frames until the guest frees a
  descriptor, at most 64, dropping the OLDEST at the bound so a connection
  storm cannot build a standing queue; the e1000's QOM property
  `x-rx-hold-drops` counts what the bound dropped. Optional:
  `test-e1000-upload-stall-qemu.sh` skips on a QEMU without it
  (`docs/DEBUGGING.md`, *Locally carried QEMU patches*).

- **`scripts/qemu-patches/0004-virtio-net-bound-the-rx-hold.patch`:
  QEMU's virtio-net holds at most 64 frames per queue for a full rx ring.**
  It never dropped one, but held up to the net layer's 10000: an AARCH64
  guest flooded while its ring was full (slirp retransmitting a storm's
  half-open SYNs after a pool restore) built a queue ~100 s deep and its
  agent went unanswered for 232 s. Now the OLDEST held frame is dropped at
  the bound, as 0003's e1000 hold, counted in `x-rx-hold-drops`; a SYN
  behind a 2000-frame burst reaches the guest in ~640 ms. Applied after
  0003. Optional: `test-virtio-net-rx-hold-qemu.sh` (AARCH64; it shares
  `test-e1000-upload-stall-qemu.sh`'s body, `lib/nic-rx-hold-lib.sh`)
  skips on a QEMU without it.

### Fixed

- **The x64 legacy BIOS window is no longer UNMAPPED in the region map.**
  Firmware may leave `[0xE0000, 0x100000)` out of both the UEFI memory map
  and the GCD map (or mark it GCD NonExistent) -- a PowerEdge R6725 does --
  although the chipset always decodes it. The region map called it
  UNMAPPED, so `axl_mem_phys_is_accessible` refused it, and a consumer's
  gated `$RCI` search skipped the window and reported a signature that was
  present at `0xF0050` as missing. On x64 the window is now RESERVED
  wherever it would otherwise be UNMAPPED; a type the firmware does give it
  is kept. Like any RESERVED span it is readable and, under the default
  policy, writable.

- **AxlSerial and sshd no longer write into a port another driver holds.**
  A held port is not a console (its holder disconnected the terminal), so
  `axl_serial_open()` -- whose claim covers only this image -- granted it,
  and sshd's `AxlLogPort auto` took it as the first free port and wrote its
  log into the holder's stream; `--report-geometry` wrote its size record to
  the first port, held or not. `axl_serial_open()` and
  `axl_serial_open_shared()` now return `AXL_BUSY` for a held port; sshd's
  `auto` passes one by (`sshd -v`: "every serial port carries the console or
  is held by another driver"), `--log-port N` naming one stops the start
  ("serial port N is held by another driver"), and `--report-geometry` uses
  the first port no other driver holds.

- **axl-cc no longer leaves a directory in /tmp when it is interrupted.** It
  made `/tmp/axl-cc-<pid>` and removed it by hand on each exit path, so a
  compile killed part-way (a build's timeout, a Ctrl-C) left it behind: 120
  had collected on one machine. Its scratch directory is now made with
  `mktemp` in `$TMPDIR` (default `/tmp`) and removed on every exit. A
  `TMPDIR` naming a directory that does not exist (or cannot be written) is
  now an error that says so, where axl-cc used `/tmp` regardless.

- **A line logged inside a console tap or device call no longer lands inside
  the write.** An image that installs `axl_console_tap` or
  `axl_console_device` -- sshd's console share, fbcon -- serves the Shell's
  every console write through its own ops, and a line one of them logged (a
  share's session falling behind, a renderer's warning) went straight back
  through the same wrapper while the Shell's string was still being emitted:
  it landed between the encoder's 256-byte chunks, the cursor the console
  reports was left counting the line before the string, and an op that logs
  on every write recursed without bound. Such a line is now held and written
  whole, after the string: as the tap's call returns, and for the device
  (which ConSplitter calls from inside its own loop over the consoles) before
  the image's next console line or at its uninstall. A running service keeps
  it off the console, like its loop's lines. The hold keeps about 1.4 KB of
  lines between writes; past that, one line says how many were not shown.

- **Freeing one of two attached log rings no longer breaks the other.**
  `axl_log_ring_free()` removed the first handler registered for any ring,
  not its own: with two rings attached, freeing the second unhooked the
  first and left the second's entry pointing at freed memory, which the next
  log record wrote through.

- **An abortive close (`AXL_TEARDOWN_RESET`) no longer waits.** It used to
  poll for the close token for up to a second per socket before releasing
  it; it now releases the socket at once, as lwIP's `tcp_abort` and a Linux
  close with `SO_LINGER{0}` do. On EDK2 the wait already ended after one
  poll (the firmware completes an abortive Close() inside the call), so
  nothing changes there; on a firmware that did not, a server resetting N
  connections from its own callbacks stalled its loop for N seconds. A
  firmware that has still not completed the token once the socket is
  released now costs an abandoned close context, logged at ERROR in the
  `tcp` domain, instead of a possible use-after-free -- the old guard caught
  that only when the release itself failed.

- **A full `AxlHttpServer` or `Axl9pServer` no longer stalls its own loop
  turning clients away.** Each client refused from the accept callback (no
  free slot, a failed TLS setup or buffer allocation, the server being freed)
  was closed GRACEFULLY, and a just-accepted socket has no loop to defer its
  close to, so the close waited inline for the FIN exchange: 500 ms per peer
  that connects and holds its end open, up to 3 s for one that never ACKs,
  with nothing else on the loop dispatched. Twenty such peers against a full
  server measured a 0.58 s gap in a 100 ms heartbeat per arrival on both
  arches; it is now one tick. **Behaviour change:** a client refused on
  arrival now gets a TCP RST instead of a FIN. Nothing was ever sent on that
  socket, so the RST discards nothing (lwIP's `tcp_abort` and Linux's
  `SO_LINGER{0}` make the same choice). No 503 is sent.

- **`AxlHttpServer` and `Axl9pServer` no longer stall their loop closing an
  arrival whose first receive could not be armed.** The same stall by
  another road: when `axl_tcp_recv_async` failed for a just-accepted
  connection (a loop out of sources, an event that could not be created),
  the server closed it GRACEFULLY, on a socket with no loop to defer the
  close to, and waited inline for the FIN exchange. Both servers now apply
  one rule in their connection teardown: a connection that has never armed
  a receive is reset, whatever close was asked for (nothing was read or
  sent on it, so the RST loses nothing). That covers the HTTP server's TLS
  setup failures too, which now take the same teardown. A connection that
  did receive closes as before -- a keep-alive or `Connection: close`
  response still ends with a FIN. Twenty such arrivals stalled a 100 ms
  heartbeat by up to 0.58-0.64 s (HTTP and 9P, both arches); the largest
  gap is now one tick (100-103 ms).

- **`axl_malloc` refuses a size over `PTRDIFF_MAX` instead of wrapping it
  (security).** The header, the `size_t` rounding and the tail fence added to
  a request near `SIZE_MAX` wrapped, so `axl_malloc(SIZE_MAX)` returned a
  header-sized block and reported success: a short buffer for any caller that
  sizes an allocation from untrusted input. A size just short of that wrap
  hung the firmware's own pool allocator instead. Every request over
  `PTRDIFF_MAX` now returns NULL, as glibc's `malloc` does; `axl_calloc`,
  `axl_realloc`, `axl_strdup` and `axl_memdup` all allocate through it.
  `axl_arena_alloc` had the same wrap (`offset + size`): it returned a pointer
  and moved the arena's offset backwards over live allocations; it now
  returns NULL and leaves the arena as it was. The same bound now guards
  every firmware pool request (`axl_backend_alloc`), so `axl_shm_open` with a
  size near `SIZE_MAX` -- which passed its own check and then hung the
  firmware -- returns NULL too, and `axl_alloc_pages`/`_at` refuse a page
  count past it. `axl_string`'s reserve and growth asked for a block that
  wrapped the same way; it now gets NULL instead of a short buffer.

- **`sh install.sh --help` no longer runs commands.** Its help text was an
  unquoted heredoc, so the backticked `axl use` / `axl uninstall` in it were
  command substitutions: asking for help ran whatever `axl` and `uninstall`
  were on PATH. The text it prints is unchanged.

- **`install.sh --version X --toolchain ARCH` installs the toolchain when X is
  already installed.** It used to say "already at X -- nothing to do" and skip
  the toolchain step. It now asks the SDK's installer whether the requested
  toolchain is in place (the new `axl-install-toolchain --check ARCH`, which
  prints and writes nothing) and runs the step when it is not; "nothing to do"
  is printed only when that is true, so a repeat `axl update` still does
  nothing. `--use VERSION --toolchain ARCH` now takes the step too (it never
  did, on either path), and `--host-tools --toolchain` is refused up front.
  An SDK installed before `--check` existed cannot answer, so the step runs on
  every update that carries an arch, and asks for `sudo` each time to re-mark
  the receipt under `/opt`, until that SDK is updated. A toolchain tree with
  `gcc` but no `g++` counts as not in place, so updates keep repairing it, and
  exit 1 while the repair fails.

- **`EFI_TCP4_CONFIG_DATA.ControlOption` is a pointer in the shipped UEFI
  headers.** The UEFI 2.11 spec HTML the headers are generated from drops
  its `*` (its own prose says "If set to NULL", and the TCP6 struct and
  EDK2's `Tcp4.h` declare a pointer), so the struct was 72 bytes with an
  `EFI_TCP4_OPTION` embedded by value instead of EDK2's 32 with a pointer at
  offset 24. Zeroed, as AXL uses it, the firmware read the first eight bytes
  as a NULL pointer and nothing went wrong; anyone setting TCP options
  through `<uefi/axl-uefi.h>` (Nagle, buffer sizes, keep-alive) handed
  TcpDxe their option values as an address. The manifest's new
  `pointer_members` fixup restores the `*` at generation time and the
  generator fails if the spec ever gains it (the fixup is then stale); a
  compile-time check pins the type, offset and size.

- **`axl_async_free` drains work still running on an AP.** It polled once
  and freed its queue, so on a multi-core machine work still in flight lost
  its done callback -- the drain the header promises, and the teardown
  order `axl_ssh_auth_complete` documents -- and work an AP had not yet
  started read the freed queue. It now waits for every submitted item and
  runs each done callback before returning. Single-core machines (and the
  one-vCPU unit tests, which is why nothing caught it) ran everything inside
  submit and were never affected. A drain still waiting after 10 s logs one
  warning naming how many items are pending. A queue being freed takes no
  new work: a done callback the drain runs that submits the next item (a
  chain) gets `AXL_ASYNC_INVALID`, as does a submit after a free from a
  done callback.

- **`axl_async_free` from one of the queue's own done callbacks no longer
  corrupts the heap.** The callback runs inside a dispatch that still holds
  the queue -- the loop's idle poll, or `axl_async_submit` on a single-core
  machine -- so freeing there ran that done callback a second time on a
  multi-core machine and then faulted in the task pool's poll, and on a
  single-core one wrote to the freed queue. The free is now deferred until
  that dispatch returns, which completes it.

- **A nested wait inside a task's completion no longer completes it twice.**
  `axl_task_pool_poll` left a slot marked done while its `on_complete` ran,
  so a wait nested in the callback -- a loop dispatched from an AxlAsync
  done callback, whose idle source polls the pool, or a direct poll -- ran
  the same completion again (for AxlAsync: the done callback twice, and its
  pending count taken down twice). The slot is now claimed before the
  callback runs and released after it, as the library promises nested
  waits are safe. Multi-core machines only: single-core runs completions
  inside submit.

- **A log line from a TPL_NOTIFY notify no longer hangs the machine.** Every
  log record stamps itself with the firmware clock, and `GetTime` is callable
  only up to TPL_CALLBACK (UEFI 2.11 Table 7.1); EDK2's RTC driver takes its
  lock at TPL_CALLBACK, so a read from TPL_NOTIFY wedged x64 OVMF. A clock
  read above TPL_CALLBACK (`axl_time_realtime`, and the log's stamp) is now
  served from the last completed reading advanced by the monotonic time
  since -- as a read nested inside an interrupted one now is too, where it
  used to be served frozen -- and the runtime takes one reading as the image
  starts, so there is one to serve. Setting the clock and the wake-alarm
  calls above TPL_CALLBACK return `AXL_ERR` without reaching firmware.

- **The console take-over device and tap no longer cap key-notify
  registrations at 16.** Each UEFI Shell registers 8, so under a nested Shell
  (a Shell run from a Shell, or the test pool's console hand-over) one more
  registration was refused; ConSplitter's binding then could never be
  released, `sshd stop` refused to unload ("the console take-over is still in
  place"), and a Ctrl-C typed over ssh broke no script. Registrations are now
  an unbounded list, an identical (key, function) pair returns the existing
  handle (as EDK2's keyboard drivers do), and the registry allocates and
  frees only outside its raised sections. sshd.efi +512 bytes packed.

- **`axl_malloc`/`axl_free` are safe from an event notify that interrupts
  another allocation.** The allocator's bookkeeping -- the live list behind
  the leak report, the counters, the free quarantine -- had no guard, and
  library code allocates from `TPL_CALLBACK` and `TPL_NOTIFY` notifies: one
  landing mid-update orphaned a live block from the leak report or left a
  dangling back-link (both reproduced deterministically, x64 and aarch64).
  Each update now runs in a raise to `TPL_HIGH_LEVEL` a few instructions
  long, with the pool call and all logging outside it. A call above
  `TPL_NOTIFY`, where the firmware pool may not be called and which used to
  hang the machine, is refused instead (`axl_malloc` returns NULL,
  `axl_free` leaves the block live, and `axl_alloc_pages`,
  `axl_alloc_pages_at` and `axl_free_pages` likewise) and reported by the
  next call that can log, by the leak report, or at exit; and the allocator
  no longer logs above `TPL_CALLBACK`, where a file sink or a consumer's log
  handler may not run. Cost: about 50 ns per alloc/free pair on x64 under
  KVM.

- **A Ctrl-C now stops the Shell script that ran an AXL program.** The
  Shell's script runner checks its break event after each line, and an AXL
  program that observed a Ctrl-C had consumed it -- so a script went on as if
  nothing had happened, and a loop of AXL tools (`sleep.efi`, `tar`, a
  foreground `9p serve`) could not be stopped from the keyboard. An
  interrupted application now signals the break again as it ends, by bash's
  rule ("wait and cooperative exit"): always without a handler; with an
  `axl_signal_install` handler only when it calls the new
  `axl_signal_reraise()`, whatever its exit code (`tar` and `axbench` do). The
  interactive Shell clears the event before each command it reads, so the
  prompt is unaffected; driver images are untouched. A program that runs
  Shell lines takes a line's Ctrl-C for that line, as POSIX `system(3)` (the
  test pool's agent would otherwise have quit), and a break pending for the
  caller before the call is still pending after it. **Behaviour change for
  scripts:** a script that ran a no-handler AXL tool past a Ctrl-C now stops
  there. `test-sleep-break-qemu.sh` and `test-shell-status-qemu.sh` pin it.

- **An AXL program no longer eats what is typed ahead while it runs under the
  Shell.** Its event loop read every console key to catch a serial Ctrl-C,
  and threw the rest away -- so a command typed for the prompt during a
  `sleep.efi`, or a paste, was lost. It now reads the console for that only
  without a Shell (a boot target); a Shell turns the byte into its break,
  which the loop already waits on.

- **A wait of 2^32 ms or more no longer wraps.** `axl_wait_ms` -- and every
  wait helper with a timeout -- armed a 32-bit timer: 2^32 + 50 ms became a
  50 ms wait, and an exact multiple of 2^32 ms a 0 ms one that never fired.
  Long timeouts are now armed in chunks; `sleep 1194h` sleeps 1194 hours.

- **x64: the monotonic clock uses the TSC frequency the platform states,
  not only one measured at boot.** The frequency was measured once per boot
  against `gBS->Stall` and published for every later process. A measurement
  made while the CPU was contended overstates it -- the clock then runs
  slow (a pooled test guest booted under load ran its timing tests 2.2x
  long, every restore) -- and the error stayed for the whole boot; in a
  restored VM snapshot, for every restore. AXL now reads it where the
  platform states it: a hypervisor's TSC leaf (CPUID 0x40000010, as
  FreeBSD reads it), KVM's paravirtual clock (as a Linux KVM guest does;
  its time page is registered for the one read, and the MSR then put back),
  then, on bare-metal Intel, CPUID 0x15 when it gives the crystal (Linux's
  known-frequency case). A stated frequency wins over a published one.
  Measuring remains the fallback -- AMD bare metal, a 0x15 without its
  crystal; confidential (TDX/SEV) guests skip the paravirtual clock. The
  frequency's upper bound is now 18 GHz (was 100 GHz), the most the clock's
  nanosecond conversion holds in 64 bits.

- **Closing a TCP socket from inside its own receive callback, while that
  callback waits in a nested loop, no longer wedges the loop.** The receive
  callback takes its loop sources off the socket while it runs, so a close
  made then -- an HTTP handler that runs `axl_loop_iterate_until` while a
  timer closes its connection -- missed them and closed their event under
  the loop. Every `WaitForEvent` after that failed, and the loop spun at
  100% CPU with no source, timers included, ever firing again. The close now
  removes the running receive's sources too.

- **A WebSocket handler that outlives its connection no longer parses into
  the next one.** A handler running a nested loop can see its connection
  reset and its slot handed to a newcomer; when it returned, the server
  checked only that the slot was in use, and went on parsing the closed
  connection's frames out of the slot's buffer -- now holding the
  newcomer's bytes -- delivering the newcomer a frame no client sent, then
  re-arming its receive. The server now tells the slot's connections apart.
  Over TLS the same handler's return went on to re-arm the newcomer's
  receive, which discarded a record the newcomer had sent meanwhile and broke
  its TLS stream; that is fixed the same way.

- **A loop whose wait set holds an event closed while still registered
  recovers instead of spinning.** `gBS->WaitForEvent` refuses the whole set
  then, and the loop took every refusal for "nothing fired" and waited
  again -- 100% CPU, no source ever dispatched (how the TCP close above
  showed). The loop now finds the bad event, logs the source by id
  (`loop: source N's event is not valid (closed while registered?) --
  removing the source`), removes it, and carries on; a signal its search
  consumes is not lost. The console key event and the Shell break event the
  loop waits on are not its own -- a console tap or device closes its key
  event when removed -- so a stale one is reported once and no longer waited
  on.

- **Cancelling a TCP receive while its own callback runs ends it.** A
  cancellable that fired during the callback (in a nested loop it ran)
  delivered `AXL_CANCELLED`, and then the callback's `return true` re-armed
  the receive anyway, so data arrived after the receive was reported over.
  The callback's return no longer re-arms a receive cancelled under it. And a
  receive the callback armed itself is no longer cancelled by the old
  receive's cancellable, whose source stayed registered until the callback
  returned.

- **A WebSocket send from the connection's own `AXL_WS_DISCONNECT` handler
  is refused.** `axl_ws_send` and `axl_ws_try_send` returned `AXL_OK` and
  queued the frame onto a transport closed (and, over TLS, a context freed)
  right after the handler returned; they now return `AXL_ERR`, and a
  broadcast from that handler skips the closing connection.

- **A WebSocket send whose transport fails no longer fires DISCONNECT inside
  its caller, and no longer reports success.** `axl_ws_try_send`,
  `axl_ws_send` and the broadcast tore the connection down synchronously --
  DISCONNECT included -- when the transport refused the frame, then returned
  `AXL_OK`. A caller whose DISCONNECT handler frees its per-connection state
  (an `AxlConsoleShare` session, a terminal's client) then used that state
  after the send returned: a use-after-free. The send now returns `AXL_ERR`
  and the teardown follows from the loop, as a close asked for inside
  CONNECT already did.

- **`run-qemu.sh` no longer deletes its own run directory from a forked
  child.** A child bash forks keeps its parent's traps until it resets them,
  and a signal in that window ran the parent's EXIT trap in the child: under
  load, `run-qemu.sh` went on in a removed temp directory
  (`clean.log: No such file`). EXIT traps now act only in the process that
  set them (`axl_trap_exit`, in the new `scripts/axl-trap.sh`, which ships
  beside `axl-common.sh` in the host tools). And a `--background` launch
  whose guest died early could print `QEMU_PID=` for a dead guest and exit 0:
  the background owner removed the directory while the launcher still read
  the serial log in it; it now waits for the hand-over to be final.

### Changed

- **Lint moves to LLVM 22 (`clang-tidy-22`), in CI and locally.**
  `AXL_CLANG_TIDY_VERSION` is 22 and CI's lint job installs
  `clang-tidy-22` and `clang-22` (as its `clang`). Three things LLVM 22
  reports are dealt with: the `{ 0 }` terminator of an `AxlConfigDesc`
  table now names a real enumerator, **`AXL_CFG_NONE`** (0, added to
  `AxlConfigType`; additive -- nothing reads a terminator's type);
  `clang-analyzer-security.VAList` is disabled in `.clang-tidy`, because
  LLVM 22 does not recognise C23's `va_start` and flags every correct
  variadic function (LLVM PR #192024, fixed after 22.x); and
  `read_body_to_close` states the bound on its initial bytes that the
  analyzer needs to see the buffer is always allocated before use.

- **`run-qemu.sh` names its guests: `qemu-x64/<name>` in `ps` and `top -c`.**
  A box running a dozen guests showed a dozen identical
  `qemu-system-x86_64 ...` lines. Each QEMU's argv[0] is now
  `qemu-x64/NAME` (`qemu-aa64/` on AARCH64): `--name NAME`, else
  `AXL_QEMU_NAME` (the integration tests export their own names; pool guests
  show `pool/<class>`), else the app's basename. The comm stays the
  binary's, so `pgrep qemu-system`, `pidof` and `killall` still find it.
  **A script that finds QEMU with `pgrep -f` / `pkill -f` on `qemu-system`
  no longer does:** match the comm instead, or pass `--no-name` to keep the
  binary's path. A booted `--background` run also reports the binary it ran
  as `QEMU_BIN=`.

- **The console VT encoder sends an SGR only when the pen changes.** The
  UEFI Shell sets the attribute around every character it prints, and the
  encoder sent an SGR for each call: `type` of a 972 KB file reached a remote
  terminal as 20.4 MB, about 21 bytes on the wire per byte of text, and a
  session fell behind (and was repainted) about 20 times sooner than its
  text alone would cause. Every remote console -- sshd, `AxlConsoleShare`,
  `AxlConsoleMirror` -- gets it; repaints already rebuild the pen, so a
  joining or recovering session is unaffected. A consumer whose sink can
  DROP bytes must now call `axl_console_vt_enc_reset` after a gap: a dropped
  pen change is no longer repaired by the next character's SGR.

- **`sshd --read-only`: a terminal smaller than the console is no longer
  told that what it types reaches the console.** Its notice now ends after
  the line asking for a larger terminal; a read-only server never fed its
  sessions' input.

- **`run-qemu.sh --background` hands over a guest that forwards no port in
  ~0.2 s, not a flat 2 s.** It polled for QEMU refusing a host forward after
  every launch; with no `hostfwd=` on the command line no refusal is
  possible, so it no longer waits. A guest that forwards a port keeps the
  bounded wait, and one that died at its start is no longer waited for.

## 5.0.0 — 2026-11-10

### Breaking

- **The CMake package and `sdk/examples` need CMake 3.20 or newer (was
  3.16).** On an older CMake, `find_package(axl REQUIRED)` stops at
  configure with the reason `axl: the AXL SDK's CMake package requires
  CMake 3.20 or newer (this is CMake X.Y.Z).` (an optional
  `find_package(axl)` reports not found), and `sdk/examples` declares
  `cmake_minimum_required(VERSION 3.20)`. Why: `add_custom_command(DEPFILE)`,
  which carries the header dependencies of every `axl_add_app` and
  `axl_add_driver` object, reaches the Makefile generators only in 3.20, so
  on 3.16-3.19 a Makefile build rebuilt nothing when a header changed. The
  package is tested under 3.20.6 and the pinned 4.3.6, and its refusal
  under 3.16.9. **What to do:** configure with CMake 3.20 or newer. Ubuntu
  20.04's packaged cmake (3.16) and Debian 11's (3.18) are older; Kitware's
  release tarball or `pip install cmake` replaces them without root. A
  project of your own may keep a lower `cmake_minimum_required`; only the
  CMake that runs it must be 3.20+.

- **A service teardown that returns non-OK is called AGAIN, so it must
  resume.** `AxlServiceTeardown`'s return used to be "logged but doesn't
  affect the framework's teardown sequence". Now a non-OK return keeps the
  image resident, and every later unload (`stop`, the Shell's `unload`,
  `axl_service_reload`) runs the teardown again until it returns `AXL_OK`
  (see "A service whose teardown fails stays whole" under Fixed). A
  teardown that frees everything and then returns non-OK to report a soft
  error will double-free on the next stop; one that always returns non-OK
  makes its image impossible to unload. **What to do:** return non-OK only
  while something you must release is still held; clear each pointer as
  you free it, and make every release safe to repeat on a cleared pointer.
  Return codes and output that change with it:
  - `axl_service_reload` over a service whose teardown fails returns
    `AXL_DENIED` (still published, nothing started), not `AXL_ERR`; check
    `axl_service_state` to tell that from a serving service.
  - `axl_service_start_embedded` and `axl_service_start_staged` return
    `AXL_BUSY` for a service that is STOPPING (half-stopped), where they
    returned `AXL_OK` because its GUID is published. That includes an image
    the call just started whose setup returned the new
    `AXL_SERVICE_SETUP_HELD`, or whose rollback teardown failed.
  - The `status` verb of `axl_service_main` prints `<name>: stopping
    (teardown failed; 'stop' retries; a reset clears it)` and exits 5
    (`AXL_SERVICE_EXIT_STOPPING`) for such a service, and `<name>: degraded
    (<reason>)` with exit 0 for a degraded one, where both printed
    `running`. `start` refuses a stopping service with the same line.
  - `axl_service_attach_driver` returns `AXL_ERR` for EVERY setup failure;
    it used to pass setup's own code through. A failure that leaves setup's
    resources held is also `AXL_ERR`, so a hand-rolled caller cannot tell it
    from one that released everything: use `AXL_SERVICE_DRIVER`, which can.
  - `sshd status` exits 5 while the driver is stopping, and
    `SSHD_STUCK_GUID` is gone: the stuck state is now the service state.
  - **One positive setup return now has a meaning.** A setup returning
    `AXL_SERVICE_SETUP_HELD` (`0x48454C44`, 'HELD') keeps its image
    resident instead of unloading it, and its teardown runs at the next
    stop. Every other positive return -- a stray `return true;` included --
    is still an ordinary failure, and HELD from a service with no teardown
    is refused with a warning and treated as one.

- **`axl_path_get_dirname` keeps the separator of a volume root.** The
  directory of `fs0:\x.efi` is now `fs0:\` (as the directory of `/x` has
  always been `/`), not the bare `fs0:`, which names a volume but no
  directory UEFI can open. `axl_path_companion` and `axl_path_join` give the
  same results as before, since a join re-inserted the separator; a caller
  that compared or concatenated the old result sees the change. The 9P
  server relied on it: a whole-volume export root is now stored as `fs0:\`
  (a bare `fs0:` gains the separator), so the `..` guard still matches.

- **Loading or starting an image at `TPL_CALLBACK` or above is refused.**
  UEFI 2.11 Table 7.3 allows `LoadImage()` and `StartImage()` only below
  `TPL_CALLBACK`. Every public call that reaches either now returns
  `AXL_UNSUPPORTED` there, before touching the firmware, and logs one error
  line naming the call and the rule:
  - `axl_driver_load`, `_load_sibling`, `_load_buffer`,
    `_load_buffer_with_image_info`, `axl_driver_start` and
    `axl_driver_load_dir` / `_load_dir_guarded`;
  - `axl_image_load`, `_start`, `_run` and `_run_fv_file`;
  - the `axl_driver_ensure*` family, `axl_shared_driver_locate*` and
    `axl_service_start_embedded`, when the protocol is not yet published.
    An already-published one is still `AXL_OK` at any TPL.

  `axl_image_verify_signature` with `consult_db` (a `LoadImage` dry run) is
  refused there too -- it fails closed rather than answering presence-only,
  which would report a present but invalid signature as valid; without
  `consult_db` it loads nothing and is not refused. It was not only the
  letter of the spec: EDK2 applies the NX policy to freed pages after
  releasing its memory lock, so an image loaded in a callback could land in
  an exiting application's pages and be made execute-never under it -- an
  instruction abort at its first call, on any firmware with NX on free
  memory. **Who is affected:** code that loads or starts an image from an
  AxlLoop callback (a timer, I/O or idle callback, or any event notify).
  Load from an application -- a Shell command or a launcher -- or from a
  driver's entry point, which runs at `TPL_APPLICATION`.

- **`axl_service_reload` and `axl_service_reload_buffer` are called by an
  application, not by the service.** They used to be called from inside the
  running service (typically from a timer or a request handler on its loop),
  where both the load and the start broke the TPL rule above. Now an
  application -- a Shell command or the service's launcher -- calls them
  with the service's descriptor. They load the replacement, stop the running
  service (as `axl_service_stop` does: detach, teardown, unload) and start
  the replacement.
  - From a callback they return `AXL_UNSUPPORTED`. So does a call from
    inside the service's own image at `TPL_APPLICATION` (an application
    calling into it), because an image cannot unload itself with that call
    on its stack.
  - The replacement starts with the options the caller's descriptor holds,
    as `axl_service_start_embedded` starts a service; it no longer inherits
    the running service's current ones.
  - `AXL_INVALID` now also means "no image publishes this service".
  - The `AXLSVR1` LoadOptions handoff and the replacement's reclaim of the
    old image are gone: the old image is unloaded before the replacement
    starts.
  - **After `AXL_ERR` nothing is resident.** It still means, and only
    means, "down", but the state it leaves changed: before, a replacement
    that failed to start left the old image resident and publishing
    (`axl_service_is_running` true); now the old image has already been
    unloaded, so nothing serves and this call cannot bring it back.
    Recovery is the caller's: keep the old image (its path or bytes) until
    the call returns, and on `AXL_ERR` start it again with
    `axl_service_start_embedded`, or reset.
  - **A stop that leaves the service published is `AXL_DENIED`, not
    `AXL_ERR`.** An image with no Unload handler (firmware-shipped,
    foreign), or one whose unload refused before tearing down, is still
    serving after the stop fails. The replacement is then unloaded and not
    started, and the code is non-fatal ("untouched, serving"), so the
    caller is not told to reset a healthy box.

  **Who is affected:** a resident service that upgrades itself -- from an
  `/upgrade` request or a downloaded image -- now gets `AXL_UNSUPPORTED`.
  That code is non-fatal: the service is untouched and still serving. A
  handler that treats only `AXL_ERR` as fatal stays safe; one that rolls
  back and resets on any non-OK value will now reset on the self-reload's
  `AXL_UNSUPPORTED` -- check for `AXL_ERR` alone. Have an application
  perform the reload;
  `sdk/examples/reload-svc-dxe.c` (the service) and the new
  `sdk/examples/reload-svc.c` (the Shell command) are the pattern. A
  headless service with no application to ask uses the new staged upgrade
  instead (see Added): it stages the image from its own callback, resets,
  and its launcher applies it at the next boot, with rollback.

- **`axl_http_parse_request_line` refuses a request line that is not
  exactly `method SP request-target SP HTTP/DIGIT.DIGIT`.** It accepted a
  fourth part (`GET / HTTP/1.1 junk`), a missing version (`GET /`), a
  version in any spelling (`http/1.1`, `HTTP/1.10`) and an empty target,
  returning the method and path; each is now `AXL_ERR` with every output
  NULL. Any major version still parses. A failed allocation is now
  `AXL_NO_RESOURCES`, no longer `AXL_ERR`. **Who is affected:** callers
  that parse lines other tools wrote loosely, or that compare `== AXL_ERR`.
  The one in-tree caller, the axl-kernel experiment
  (`experiments/axl-kernel/src/kernel.c`), checks `!= AXL_OK` and parses
  real request lines, so it is unaffected.

- **`axl_http_parse_status_line` refuses a status line holding a control
  character** other than HTAB (a bare CR, NUL, another control, or DEL),
  which it used to pass over, checking only the code's digits; such a line
  is now `AXL_ERR`, and the SDK client fails the response. **Who is
  affected:** callers parsing status lines from servers that put stray
  control bytes in the reason phrase. In-tree, its one caller is the SDK
  clients' response-head parser. See Fixed for the change itself.

- **`AxlWebDavOps.write_open` is told the PUT body's length, and declares
  whether it writes in place.** Its signature gains `uint64_t length` and,
  after `out_ctx`, `bool *in_place`:
  `write_open(user, path, length, out_ctx, in_place)`. `length` is the
  request's `Content-Length` (0 for no body), or `AXL_WEBDAV_LENGTH_UNKNOWN`
  for a chunked body; a backend needs it to decide how to write (serve-fs
  answers 507 up front and chooses between atomic and in-place PUT by it).
  `*in_place` (false on entry) is set by a backend that writes into the
  target itself. For such a write only, the discard's return now means
  something -- non-OK says the resource could not be restored -- and a
  failed commit answers 500 "partially written"; for every other write
  the discard's return is ignored, exactly as before. Affected: every
  backend registered with `axl_http_server_add_webdav` /
  `_add_webdav_auth` that implements `write_open` -- `axl-webfs`'s
  `webfs-dav.c` among them; `axl_http_server_serve_fs` users are not. Each
  must take both parameters (an atomic backend ignores them): a compile
  error, not a silent change. A separate optional `write_open_sized` was
  weighed and refused -- a copy of `axl_fs_webdav_ops()` overriding
  `write_open` would be silently bypassed by the inherited sized one.

- **`AxlFsEntry.name` holds 765 bytes (`AXL_FS_NAME_MAX`, 766 with the
  NUL); the struct is 808 bytes, was 296.** Every name FAT creates -- 255
  UTF-16 units, up to 765 bytes of UTF-8 -- now fits, so `axl_dir_read`
  returns names of 256 to 765 bytes it used to skip, and `axl_fstat` names
  such a file whole (a name longer still is left EMPTY, never cut).
  `AXL_FS_ENTRY_VERSION` is 2. The fields after `name` moved: this is an ABI
  break -- rebuild everything against one SDK. Sources break only if they
  hard-code 255 or 256 for the name, or keep entries in stack arrays or one
  per level of a recursion: at 808 bytes an array of 256 is 202 KB, more
  than the 128 KiB of stack UEFI promises -- put them on the heap.
- **`AXL_FS_PROVIDER_VERSION` is 2.** A provider gains an optional
  `rename(file, new_path)` callback after `backend_ctx`; with it, EVERY name
  change a SetInfo asks for -- in the directory or to another -- arrives
  there as an absolute provider path, and `set_info` never sees a name
  change. `set_info` may now be handed a real `mtime_unix` (0 = leave it),
  is called only when something differs from `get_info`, and `get_info`'s
  time reaches EFI callers as `ModificationTime`. A provider must SKIP,
  never cut, a listed name too long for `AxlFsEntry.name`. A vtable built
  against version 1 still publishes (only `struct_size` bytes are read);
  rebuild to use the new member. The thunk now refuses, before calling the
  provider, what FAT refuses: a directory moved into itself or with a
  handle open below it, a DIRECTORY-bit change, and anything but an
  attribute change through a read-only handle.
- **`Axl9pServer`'s `Trename` replaces and moves across directories; its
  `Tsetattr` sets the time.** `Trename` was same-directory only (`EXDEV`
  otherwise) and refused an existing destination (`EEXIST`); it is now
  rename(2), by `axl_file_replace`, with rename(2)'s errnos. `ATTR_MTIME`
  was accepted and ignored; it now sets the time, clamped to
  `AXL_FS_MTIME_KEPT_MIN`..`AXL_FS_MTIME_MAX`. `AXL_9P_MIN_MSIZE` rises from
  512 to 1024, for both sides: the server refuses a smaller `Tversion`, and
  `axl_9p_connect` refuses a server that negotiates less. Consequently
  `axl_9p_rename` against `Axl9pServer` REPLACES an existing destination
  where it returned `AXL_ERR`.
- **`Axl9pServer`'s qid.path is hashed over the STORED spelling of a
  path.** On a case-insensitive export (FAT), walking `a.txt` and `A.txt`
  answered two different qid.paths for one file; both now answer the qid
  of the name as stored, so a case-only rename keeps the qid. A client
  that walked an alias or another case spelling sees a different qid.path
  than before for the same file -- a v9fs or other qid-keyed cache treats
  it as a new inode once, across a server upgrade.
- **`tar -c` stores relative '/' member names, as GNU tar and bsdtar do.**
  It stored the raw UEFI path -- `tar -c a.tar FS1:\src` wrote
  `FS1:\src\probe.txt`, which host tar extracts as ONE file of that name in
  the current directory; it now writes `src/probe.txt` (volume prefix and
  leading separators dropped, '\' mapped to '/'). `tar -t` listings change
  to match. Because AxlTar splits a long name at '/', a member path over
  100 bytes now archives through the ustar prefix where it was refused; a
  path no split can hold (a component over 100 bytes, or over 255 in all)
  is still reported and skipped, never cut. Archives written in the old
  spelling still extract.
- **`AxlTarEntry` gains `name_refused`** (ABI: rebuild anything that
  declares one). `axl_tar_reader_next` sets it, with an empty `name`, for
  a member whose name it will not report whole -- a GNU/pax long name over
  `AXL_TAR_NAME_MAX - 1` bytes, or a header name field with bytes after
  its NUL -- where it used to cut the name. GNU-format headers no longer
  have offset 345 read as a ustar prefix (GNU keeps atime/ctime there).
- **The AxlTar reader tells a truncated archive from a whole one.**
  `axl_tar_reader_read` returns -1, not 0, when the stream ends with entry
  bytes still owed. `axl_tar_reader_next` returns `AXL_ERR` only for a
  real end -- a zero block, or the stream ending exactly at a header
  boundary, as GNU tar reads them -- and now `AXL_INCOMPLETE` for a stream
  ending inside a header, data, padding or an `L`/`x` record (all
  `AXL_ERR` before), `AXL_INVALID` for a header failing its checksum, and
  `AXL_IO_ERROR` for a stream error; a stopped reader stays stopped on the
  same status. A caller that looped `while (next == AXL_OK)` still stops
  in the same place, but should now check the final status: anything but
  `AXL_ERR` means the archive did not end cleanly. `tar -t` and `tar -x`
  report "unexpected end of archive" and exit 1 where they exited 0.
  Unlike GNU tar, a stream ending part-way into a header is a truncation,
  not an end (GNU tar silently loses that member; libarchive reports it).
- **A 9P directory listing is capped by memory, not entry count.** The
  mount and `axl_9p_list` held at most 1,048,576 entries
  (`AXL_9P_MAX_DIR_ENTRIES`); they now hold at most 64 MiB of `AxlFsEntry`
  (`AXL_9P_MAX_DIR_BYTES`) -- about 226,000 entries, about 83,000 once an
  entry is 808 bytes. A larger directory fails to list rather than listing
  part of itself.
- **`axl_file_move` and `axl_file_write_atomic` return specific codes;
  `axl_file_rename` answers `AXL_EXISTS` for a taken name.** Both now run
  on `axl_file_replace` and return its codes where they returned
  `AXL_ERR`: `AXL_NOT_FOUND` (missing source or destination directory),
  `AXL_NOT_DIR`, `AXL_IS_DIR`, `AXL_NOT_EMPTY` (rename(2)'s kind and
  emptiness refusals), `AXL_INVALID` (a directory into itself),
  `AXL_UNSUPPORTED` (`axl_file_write_atomic` on a filesystem that cannot
  rename into place), `AXL_DENIED` (read-only entry or write-protected
  volume), `AXL_NO_RESOURCES` (a volume short of the space the sequence
  needs) and `AXL_CANCELLED` (Ctrl-C, undone). `axl_file_rename` onto an
  existing name is `AXL_EXISTS` (was `AXL_ERR`). `axl_file_move` onto a
  name differing from the source's only in letter case renames it to that
  spelling, and onto another spelling of the source itself (an 8.3 alias,
  through a directory alias too) changes nothing. Four status codes are
  new: `AXL_IS_DIR` (-12), `AXL_NOT_DIR` (-13), `AXL_NOT_EMPTY` (-14),
  `AXL_EXISTS` (-15). **Who is affected:** callers that compare these
  functions' results `== AXL_ERR` rather than `!= AXL_OK` -- in this tree
  none did; the WebDAV server maps `axl_file_move`'s `AXL_DENIED` to 403
  where it answered 409. Consumers outside the tree that switch on
  `AXL_ERR` from these three calls must handle the new codes.

- **The C library's `rename()` no longer copies across volumes: it fails
  with `errno = EXDEV`, as POSIX has it**, and sets `errno` on every
  failure (`ENOENT`, `ENOTDIR`, `EISDIR`, `ENOTEMPTY`, `EINVAL`, `EACCES`,
  `ENOSPC`, `EINTR`, `EEXIST`, `EIO`); it used to return -1 with `errno`
  untouched; a write-protected volume is `EROFS` and an empty path
  `ENOENT`. It is `axl_file_replace(old, new, 0)`. **Who is affected:**
  newlib-based C/C++ programs that relied on `rename()` moving a file to
  another volume; they must copy on `EXDEV`, as `mv` does.

- **WebDAV PUT: new statuses, the SDK checks `Content-Digest`, and
  `write_close(true)` means discard.** For every `AxlWebDavOps` backend:
  - A `write_open` returning `AXL_DENIED` is 403 and any other failure
    409. A PUT with a body answered 500 for both; the empty-body PUT
    already answered 409, and now answers 403 for `AXL_DENIED`.
  - The commit (`write_close(ctx, false)`) may return `AXL_IS_DIR` or
    `AXL_EXISTS` (409: the target changed while the body streamed -- a
    collection appeared there, or a file on a no-overwrite mount),
    `AXL_DENIED` (403) or `AXL_NO_RESOURCES` (507); any other failure
    stays 500. A commit that fails must leave the resource as it was.
    `write_open` may return the same codes, with the same statuses.
  - A PUT while another PUT to the same mount is in flight is 503 with
    `Retry-After: 1` (was 500), and an empty-body PUT obeys that too (it
    went ahead); so does a `write_open` returning `AXL_BUSY`.
  - `Content-Digest` is checked by the SDK over the body as it streams,
    BEFORE the write is committed: RFC 9530's `sha-256=:<base64>:` form
    as well as bare hex, every entry of the header read and the strongest
    algorithm the SDK hashes checked (sha-512, else sha-256); a header
    naming only other algorithms checks nothing. A mismatch discards the
    write (`write_close(ctx, true)`) and is 400. Before, only bare hex was
    read, only the header's FIRST entry, and the SDK stored the body,
    asked the backend's `digest` callback for the stored file's digest,
    and on a mismatch REMOVED the file -- after it had already replaced
    the old one. `digest` now serves Want-Digest (the response side)
    only.
  - `write_close(ctx, true)` is now called for every way a PUT can fail
    after `write_open` -- a hang-up, a `write_chunk` failure, a digest
    mismatch -- and means DISCARD. After either `write_close` call the
    ctx is dead; a commit is never followed by a discard.
  - `AxlHttpRequest` gains `request_id`, which grows the struct: nonzero,
    one sequence for the whole process, unrelated to any `X-Request-ID`
    header.

  **Who is affected:** a backend without a `digest` callback now answers
  400 to a PUT whose `Content-Digest` is wrong (it answered 201 and kept
  the body). A backend of your own whose write ops write IN PLACE -- one
  whose `write_open` truncates the target -- must delete what it wrote on
  `write_close(ctx, true)`, or a PUT the SDK discards (a digest mismatch,
  which the SDK used to remove for it) leaves its body standing as the
  resource; better, write to a temp sibling and replace the target on
  `write_close(ctx, false)`, as `axl_fs_webdav_ops()` now does. And a
  client or test matching the old 500s.

- **`AxlWebDavOps` gains `caps`, and `AXL_WEBDAV_CAP_IDENTITY`.** A backend
  that decides itself whether two paths name ONE entry -- by what its
  filesystem stores, not by spelling -- sets this cap to receive a MOVE or
  COPY with `Overwrite: F` whose destination differs from the source in
  letter case only (a trailing '/' aside), forwarded with `overwrite`
  false instead of refused 412; it must then refuse a destination that
  exists and is a different entry with `AXL_EXISTS`. Without the cap such
  a transfer is 412, as before. The case-variant test folds ASCII letters
  only: a non-ASCII case-only rename with `Overwrite: F` is still 412.
  `axl_fs_webdav_ops()` sets the cap; a copy of that table that overrides
  `move` or `copy` must meet the obligation or clear `caps`. **Who is
  affected:** source that fills an `AxlWebDavOps` -- with designated or
  positional initializers -- compiles unchanged, with `caps` 0 (no cap);
  the struct grows, so a prebuilt object that fills or passes one must be
  rebuilt (ABI).

- **WebDAV MOVE and COPY answer by the backend's status code.** A `move`
  or `copy` op failure was 409 (403 for `AXL_DENIED`) whatever it was; it
  now maps by code: 403 for `AXL_DENIED` and `AXL_INVALID`, 412 for
  `AXL_EXISTS`, 409 for `AXL_NOT_FOUND`, `AXL_NOT_DIR`, `AXL_IS_DIR` and
  `AXL_NOT_EMPTY`, 502 for `AXL_UNSUPPORTED`, 507 for `AXL_NO_RESOURCES`,
  and 500 for `AXL_ERR` and anything else. `axl_http_server_serve_fs`
  now moves through `axl_file_replace` and copies through its
  transaction, so: a MOVE onto a collection holding the source, a MOVE
  or COPY of a collection into its own subtree, and a MOVE or COPY onto
  the source itself under its 8.3 alias are 403 (they were 409; the
  alias COPY used to empty the source); a MOVE changing only the name's
  letter case renames it on a case-insensitive volume, 204, with either
  Overwrite value (it was 409 with `Overwrite: T` and 412 with
  `Overwrite: F`), while on a case-sensitive volume the two names are two
  entries and the transfer is refused or allowed like any overwrite --
  every one of these decided by identity, not by spelling (see the
  `AXL_WEBDAV_CAP_IDENTITY` entry); a COPY a.txt -> A.TXT with
  `Overwrite: F` on FAT is 403 (one resource), not 412;
  a COPY into its own subtree is refused before copying anything (it
  copied the collection into itself until the depth limit); a volume
  without the room is 507 -- the room counted for what will be copied, so
  a `Depth: 0` COPY counts the collection alone; a MOVE or COPY onto an existing destination
  on an `AXL_SERVE_FS_NO_OVERWRITE` mount is 412 (it was 409); and a
  replaced destination is set aside as `~AXLhhhh.TMP` (it was
  `~axlmvN.tmp`), the name a leftover keeps when it cannot be removed
  whole. **Who is affected:** an `axl_http_server_add_webdav` backend
  whose `move` or `copy` returns `AXL_ERR` for an ordinary refusal -- it
  now answers 500, not 409, until it returns the specific code -- and a
  client or test matching the old 409s.

- **`axl_file_rename` moves within a volume, never replaces, and says
  why it failed.** A `new_path` in another directory of the same volume
  used to be refused with `AXL_ERR`; it now MOVES the entry (file or
  directory) in one `SetInfo`, keeping its times and attributes. The
  result is verified by re-reading the name through the same handle. New
  return codes: `AXL_NOT_FOUND` for a missing source (was `AXL_ERR`) and
  `AXL_UNSUPPORTED` for another volume, or a filesystem that cannot move
  between directories (an `AxlFsProvider` volume) -- nothing changed in
  either case. An existing `new_path` is refused on every filesystem, not
  only FAT. A FAT rename that changes only letter case is now `AXL_ERR`
  (the driver ignores it; it used to report success). A new name FAT
  stores rewritten -- trailing dots and spaces dropped -- verifies as the
  rewritten form, and a long name of up to 255 characters verifies whole. It is now
  `AXL_WARN_UNUSED`. **Who is affected:** code that relied on a
  cross-directory rename failing, tested `== AXL_ERR` for a missing
  source, or ignores the result under `-Werror`. `axl_file_move` now
  copies only when the rename is `AXL_UNSUPPORTED`; any other rename
  failure is returned without a copy.

- **`axl_shared_driver_install_stdio_bridge(const void *iface)` takes the
  interface the launcher dispatches through** (was `(void)`). A launcher's
  stdio bridge is now aimed at that one published interface, and only the
  image that published it reads the launcher's handles: before, every
  resident image without Shell parameters of its own -- a detached service
  writing on its own clock, a second shared driver -- read the newest live
  bridge, so while any launcher ran `x 2> f` their standard error landed in
  `f`. A self-locating launcher passes the vtable it found
  (`axl_shared_driver_install_stdio_bridge(vt)`); `axl_shared_driver_locate*`
  and `axl_shared_driver_dispatch` aim it themselves. The aimed bridge is
  a new internal protocol (`AxlStdioBridge2`, its own GUID, starting with
  its size); a launcher installs it AND the original layout, so a driver
  built before this change reads the bridge as it did. A driver built with
  this change reads only the new one: a launcher built before it lends it
  nothing (stdin reads end-of-file) -- rebuild the launcher. Reading the
  new `target` from an old launcher's bridge would have read past the end
  of a static in the launcher's image. A 9th interface one image publishes
  still publishes, but launchers' stdio does not reach it, and
  `axl_shared_driver_publish` now logs a warning saying so.

- **`AxlNetDriverInfo.driver` grew from 64 to 256 bytes
  (`AXL_NET_DRIVER_NAME_MAX`, new in `<axl/axl-net.h>`).** A disk-loaded
  driver's name is the file path its loaded image records, and from a
  release's versioned directory on a stick
  (`\axl-sdk-uefi-tools-<ver>-<arch>\drivers\<arch>\ipxe-all.efidrv`) that
  path passed 63 bytes: `netload` and `netinfo` printed it cut off mid-name.
  The field's documentation said "the `.efi` filename"; it now says what it
  holds, the file path. **Who is affected:** code that sizes a copy of the
  field by the old 64, or that relied on `sizeof(AxlNetDriverInfo)`;
  rebuild against the new header.
- **Keys from `inject_text` now carry what a USB keyboard reports.**
  `axl_console_tap_inject_text()`, `axl_console_mirror_inject_text()`,
  `axl_console_device_inject_text()` and `_partial()` used to give every
  decoded key `KeyShiftState` 0 and `KeyToggleState` 0 and to discard the
  xterm modifier parameter. Each key now has the shape an OVMF USB
  keyboard delivers for the same key: `KeyShiftState` VALID plus its
  modifiers, `KeyToggleState` `0xC0` (`AXL_CONSOLE_TOGGLE_KEYBOARD`, new in
  `<axl/axl-console-ops.h>` with `AXL_CONSOLE_LEFT_LOGO_PRESSED`,
  `AXL_CONSOLE_TOGGLE_STATE_VALID` and `AXL_CONSOLE_KEY_STATE_EXPOSED`).
  - **C0 bytes become Ctrl chords:** `0x01`-`0x1a` (other than `0x08`,
    `0x09`, `0x0d`) are the letter plus left Ctrl, `0x00` Ctrl+Space,
    `0x1c`-`0x1f` Ctrl+`\ ] ^ _`. A byte-stream console therefore fires the
    guest's Ctrl-qualified key notifies -- the Shell's Ctrl-C breaks and
    Ctrl-S pauses output -- where it fired none before. The Simple
    `ReadKeyStroke` still returns the C0 code for a Ctrl letter; Ctrl+Space
    and Ctrl+`\ ] ^ _` read there as the plain character, because its fold
    covers letters only.
  - **Modified keys keep their modifiers:** `ESC[1;5F` is End + Ctrl, not
    End; `ESC[1;2P` (Shift-F1) and `ESC[Z` (Shift-Tab), dropped before,
    now decode; ESC + a key is that key + Alt (it was Esc, then the key);
    SS3 cursor keys, CSI-u and modifyOtherKeys decode. A sequence with an
    out-of-range modifier or parameter produces no key.
  - **Who is affected:** any consumer of these functions. Plain text,
    Enter, Tab, Backspace, Esc and unmodified cursor/function keys read the
    same through `ReadKeyStroke`; through `ReadKeyStrokeEx` they now carry
    VALID and `0xC0`. A guest that ignores modified keys sees them as a
    real keyboard would make it: the Shell's `edit` answers Ctrl-End or
    Shift-Up with "Unknown Command", exactly as on a USB keyboard.
- **`axl_tcp_send()` and `axl_socket_send()` return `AXL_TIMEOUT` when the
  timeout expires** (they returned `AXL_ERR`). A timeout is now a partial
  send at a piece boundary on a connection that stays usable, and
  `axl_tcp_send_get_sent()` says how far it got; `AXL_ERR` is left for a
  refusal, a transport failure or an interrupted call. Code that tests
  `!= AXL_OK` is unaffected; code that tests `== AXL_ERR` to detect a
  timeout must also accept `AXL_TIMEOUT`.

- **Every AxlPk key-handle algorithm is opt-in, in code:** call
  `axl_pk_enable_mbedtls()` for ECDSA P-256/P-384 and RSA, and
  `axl_pk_enable_ed25519()` for Ed25519 -- calling the function is what
  links the provider, the way calling `axl_tls_init()` links TLS. Both are
  new in `<axl/axl-crypto.h>`, idempotent, and callable at any point.
  - **Who must call them:** an image that reaches an algorithm ONLY through
    the generic `axl_pk_key_new()`, `axl_pk_key_load_private()`,
    `axl_pk_key_load_public()` or `axl_pk_key_from_raw_public()`. Without
    the call those return NULL and log one line --
    `ECDSA/RSA unavailable: call axl_pk_enable_mbedtls() before using ECDSA/RSA keys`
    or
    `Ed25519 unavailable: call axl_pk_enable_ed25519() before using Ed25519 keys`
    -- and `axl_pk_alg_available()` answers false. For ECDSA/RSA that is
    new: until now they were always linked.
  - **Who need not:** AxlJose users (it enables mbedTLS itself), AxlSsh
    users (`axl_ssh_server_new()` enables Ed25519 itself), TLS users, and
    callers of `axl_pk_verify()`, `axl_pk_key_from_ec_xy()`,
    `axl_pk_key_get_ec_xy()`, `axl_pk_key_from_rsa_ne()` or
    `axl_pk_key_get_rsa_ne()`, which live in the provider's own object.
  - **The `-u _axl_pk_provider_ed25519` link flag is retired** (it still
    links, but nothing documents or needs it), and the Makefile's
    `ED25519_PULL` is gone. A build that passed it should call
    `axl_pk_enable_ed25519()` instead.
  - **Why:** the ECDSA/RSA provider carries mbedTLS's whole PK layer, which
    reaches RSA by itself, and every image that touched any AxlPk algorithm
    paid for it. The Ed25519-only `sshd` tool shrinks from 220,160 to
    201,728 bytes shipped (x64 release) by not carrying it.
  - `axl_pk_verify()` moved from `axl-pk-verify.c` to `axl-pk-mbedtls.c`;
    its behaviour is unchanged.

- **`AxlNetAutoOpts` companion drivers and reachability checks are opt-in in
  code.** `load_deps` is replaced by `deps` (install
  `axl_net_sweep_deps_sidecar()`), and `verify` with the `AxlNetVerify` enum
  by `verifier` (install `axl_net_verify_reachable`, which reads the same
  `ping_ipv4` / `ping_gateway` / `resolve_host`). Naming the function is what
  links its code, so an image that installs neither no longer carries the
  JSON5 sidecar reader or ping and DNS -- about 18 KB of `.text` that `sshd`
  would otherwise have paid for a reachability check it never asks.
  **The fields were replaced in place**, which breaks the struct's old
  promise to be APPEND-ONLY: `deps` sits where `load_deps` was and
  `verifier` where `verify` was, so source that names either old field no
  longer compiles, and a binary built against the old header must be
  rebuilt. Kept in place rather than appended because a bool beside a hook
  that alone links the code would be two switches for one choice, one of
  which does nothing -- the header now promises only that NEW fields are
  added at the end. **Who is affected:** a caller that set `load_deps` or
  `verify`; set `.deps = axl_net_sweep_deps_sidecar()` or
  `.verifier = axl_net_verify_reachable` instead. A zero-initializing
  caller is unaffected at the source level, but see `axl_net_driver_dir()`
  for what a NULL `sweep_dir` now sweeps.
- **`axl_net_ensure_drivers()` no longer falls back to iPXE.** When its
  driver list (NetworkCommon, the USB-network drivers, Realtek/ASIX UNDI)
  brought up no SNP, it loaded `ipxe-all.efidrv`, `ipxe-intel.efi` and
  `ipxe-broadcom.efi` from any mounted volume. iPXE takes the USB host
  controller, so on a BMC console the virtual keyboard and the virtual-media
  stick (both USB) vanished under a tool that only wanted a NIC -- `netinfo`,
  `fetch`, `sshd` and every `axl_net_auto_init` caller. It now loads only
  the list; an iPXE driver loads only when named (`netload -p`,
  `axl_net_try_driver()`). A NIC that only iPXE drives now gets
  `AXL_NET_DRIVERS_NOT_FOUND` (or `_NO_LINK` if a listed driver loaded).
  **Who is affected:** a caller that relied on the fallback to bring up a
  NIC only iPXE drives; load the iPXE driver by name instead.
  `test-net-no-ipxe-autoload-qemu.sh` stages iPXE-named images and asserts
  none is started.

### Breaking (packaging)

- **The Makefile is gone: the SDK builds with CMake + Ninja only.** The
  root `Makefile` (and with it every `make` goal, `make check-*` gate and
  `make` variable) is deleted; the tree is a CMake project with presets.
  **What to do:**
  - Build from a checkout with `cmake --preset x64-debug && cmake --build
    --preset x64-debug` (also `aa64-debug`, `x64-release`, `aa64-release`),
    or with the same goal names the Makefile had through
    `scripts/axl-build.sh ARCH=x64|aa64 [BUILD=RELEASE] <goal>...`
    (`tools`, `tests`, `sshd`, `all`, ...). Ninja is required. The scripts
    (`axl-build.sh`, `install.sh`, `verify.sh`, `run-integration.sh`,
    `lint.sh`, `release-suite.sh`, the tests) run the CMake CI and the
    release use, 4.3.6 (`scripts/ci-cmake.sh`), installing it on first use
    into `~/.cache/axl-sdk/cmake/` (~50 MB, checksum-verified; a failed
    download is an error, never a fall-back to the system cmake), and
    reconfigure `--fresh` a tree another cmake configured. A `cmake` typed
    by hand needs 3.29 or later.
  - Images and objects are under `build/<arch>-debug|release/` (they were
    under `out/native-<arch>[-release]/`); `scripts/axl-build.sh
    --print-prefix ARCH=.. BUILD=..` names the tree. `make clean` is
    removing that directory.
  - `scripts/axl-build.sh` refuses any variable it does not know (`PREFIX=`,
    `AXL_TLS=`, `CFLAGS_EXTRA=`, ...) rather than ignoring it, and
    `AXL_BUILD_BACKEND=make` is refused by name.
  - A gate is a CTest test: `ctest --test-dir build/x64-debug -R
    '^gate.check-<name>$'` (`-N -V` prints the command it runs).
    `verify.sh`'s `make` and `makeimg` jobs are `gates` and `imggates`;
    the old names are refused with the new one.
  - `AXL_TOOLCHAIN` (`axl`, `auto`, `cross`) works as it did, now read by
    the CMake toolchain file, and a build tree keeps the toolchain its
    first configure chose: switch with `cmake --fresh --preset <p>`.
  - Consumers that drive this tree's build (`make -C <axl-sdk> tools`) must
    call `scripts/axl-build.sh` instead. `devkit.conf`'s artifact paths are
    the CMake trees (`build/<arch>-debug/tools/...`; sshd-rtk's are in the
    `-rtk` tree). The installed SDK (`axl-cc`, `axl-c++`, the CMake package)
    is unchanged.
- **`libaxl.a`'s members are named `*.c.obj`** (CMake's naming), where the
  Makefile's were `*.o`. Nothing that links against it changes, but a
  link map or `ar t libaxl.a` shows the new names -- a script that greps
  one for `libaxl.a(axl-log.o)` must accept `axl-log.c.obj` too.
- **A `.efi`'s section names are at most eight bytes** (see Fixed: the
  COFF string table): an AArch64 image's relocation section is `.rela.dy`,
  and a C++ image's unwind tables, on both arches, are `.eh_fram` and
  `.gcc_exc`. A tool that looked a PE section up by its long ELF name
  (`objdump -h` resolved it through the string table) must use the first
  eight bytes, as the PE spec says an image's section names are.

- **The UEFI-tools tarball no longer ships the iPXE driver.**
  `drivers/<arch>/ipxe-all.efidrv`, `third_party/ipxe/` and the README's
  iPXE licence notice and GPL-2.0 section 3(b) offer are gone; the
  `drivers/<arch>/` set is the five EDK2 drivers. In practice the bundle
  never brought a NIC up where the USB-network drivers did, and loading it
  took the USB host controller from the firmware, so a USB stick -- BMC
  virtual media included -- left the map. `scripts/build-ipxe.sh`, the
  Makefile's `ipxe` goal and `make-uefi-tools-tarball.sh --ipxe-optional`
  are removed with it. An iPXE someone else supplies still loads when named:
  netload and `axl_net_try_driver()` try it last and disarm its watchdog;
  `axl_net_ensure_drivers` never loads one (see Breaking). `docs/ROADMAP.md`
  names the last commit that had it and how to restore it.

- **`sshd.efi` and `SftpServer.efi` must come from the same build.** The
  SFTP helper's interface is version 2: its sessions report each request
  as they dispatch it (a `consumed` callback), which is what paces a
  client's input. An sshd refuses a helper of the other version, and a
  client then sees `sshd: subsystem sftp: <path> is not an SFTP helper for
  this sshd` and the channel exits 126. **Who is affected:** anyone who
  copies a new `sshd.efi` beside an old `SftpServer.efi`, or the reverse;
  every package ships the two together, and `sshd-full.efi` embeds its
  own.

### Added

- **The `.deb` and `.rpm` are back, beside install.sh.** Each release
  publishes `axl-sdk-<v>_<v>-1_amd64.deb` and `axl-sdk-<v>-<v>-1.x86_64.rpm`
  (both in `SHA256SUMS`): the package `axl-sdk-<v>`, installing the same SDK
  tree as the tarball in `/opt/axl-sdk-<v>`. Versions install side by side;
  the newest is current (`/opt/axl-sdk-package`, an alternatives link;
  `update-alternatives --config axl-sdk-package` picks another), and
  `/etc/profile.d/axl-sdk.sh` puts it on every user's `PATH` -- APPENDED, and
  nothing in `/usr/bin`, so a user's own install.sh copy in `~/.local/bin`
  still wins. They recommend (do not require) the QEMU stack, require only
  `curl`, `xz` and `tar`, and do not include the cross toolchain
  (`axl-install-toolchain`). Installing one removes the old `axl-sdk`
  package of 4.4.0 and earlier, whose `/usr/bin/axl` shadowed install.sh's.
  README's "Which install should I use?" compares the two.

- **Install receipts for SDK versions.** install.sh now writes
  `share/axl/.axl-receipt` into every SDK version it installs (who installed
  it, the SHA-256 it was verified against, whether TLS was skipped, when);
  each package carries one naming `deb` or `rpm`.

- **`axl list` shows every installed version with its owner** --
  `install.sh`, `deb`, `rpm`, or `(no receipt)` for versions installed
  before receipts -- including the packages' versions under `/opt`, `*`
  marking install.sh's current and `+` the packages'. `axl version` names a
  package's owner.

- **`axl use` with no version names your project's pin.** If a
  `.axl-sdk-version` file in the current directory or a parent holds a
  version, it prints `axl: this project pins 4.7.5 (/path/.axl-sdk-version)
  -- to switch to it: axl use 4.7.5` (it does not switch, and still exits 2).
  `axl update` prints the same pin when the newest release it moves to is
  not it.

- **`agent`: run Shell command lines over HTTP.** `agent.efi` listens
  (default port 8080) and runs each `POST /exec` body -- one Shell command
  line -- answering JSON: whether it ran (definite in a Shell started
  `-nonest`), its status, and its stdout and stderr captured separately,
  each with a state (`captured`, `truncated` at 1 MiB, `redirected` by the
  line itself, `unreadable`, `lost`). `POST /exec?output=console` runs the
  line uncaptured instead, its output on the console (the serial log) as it
  happens -- kept even when the line crashes or hangs, which a capture read
  after the line ends would lose. `GET /ping`, `GET /info` (protocol 2),
  `POST /quit`. `curl -d 'ls fs0:' host:8080/exec` drives a UEFI machine with
  nothing typed; it is the test-guest pool's transport. The protocol is
  `tools/agent.c`'s header comment. Defaults to `axl_net_set_latency`
  ALWAYS; pass `--latency firmware` on a machine someone types on. An
  `exit` that slips past the refusal -- in a script, a pipe, a `%var%` --
  poisons the Shell (later scripts stop early reporting success, and the
  Shell exits when the agent returns); a canary after each line detects it,
  the answer carries `shell_exiting`, and later lines get 409.
- **`axl_shell_execute_status()` (`<axl/axl-shell.h>`): whether a line ran,
  and its status.** `axl_shell_execute` cannot say either: EDK2's default
  nested Shell reports 0 for a command that never ran. In a Shell started
  `-nonest` the new call reads `%lasterror%` (reset first with a quiet
  `cd .`) and answers `RAN` / `NOT_RUN` with the status; under a nesting
  Shell every answer is `UNKNOWN`, stated rather than guessed. `exit` as
  the first word, in any spelling the Shell accepts, is refused with
  `AXL_DENIED`: in a `-nonest` Shell it would end the caller's Shell while
  reporting 0.
- **`axl_timer_resolution_begin` / `_end` and `axl_timer_period_us`
  (`<axl/axl-time.h>`): ask for a faster firmware tick, and give it back.**
  The tick is firmware-global, so requests from every image are tracked in
  one registry (a UEFI configuration table) and the fastest live one wins;
  the period is restored when the last ends, at exit included. 1 to 100 ms.
  **A 1 ms tick makes OVMF's USB keyboard drop keys under QEMU** (1 of 10
  presses delivered; 10 of 10 at 5 ms) -- stated in the header.
- **`axl_net_set_latency` (`<axl/axl-net.h>`): fast AxlTcp round trips,
  opt-in.** EDK2's network stack has no receive interrupt, so a frame waits
  for the 10 ms firmware tick and the stack's own 10 ms receive timer: an
  event-loop server measured a 10-20 ms p90 round trip. `WINDOW` (fast for
  250 ms after any AxlTcp activity) and `ALWAYS` (while any socket lives)
  hold a 1 ms tick, poll every live socket and shorten every
  driver-attached loop's tick: p90 0.4-1.1 ms on X64 and AARCH64. Off by
  default (`FIRMWARE`) because of the USB keyboard hazard above.
- **`AXL_SHELL_OPTIONS`: the test launcher passes Shell options.**
  `run-qemu.sh` and the integration harness boot the Shell through the
  launcher with these options appended (`-nonest` for the status call
  above); setting it forces the launcher, and a launcher that is turned
  off is an error rather than a silent drop.

- **`axl_service_upgrade_in_flight()`**: whether the launcher is trialling or
  promoting a candidate of this service right now, in this boot (a volatile
  marker the launcher sets around the trial and promotion -- not the NV
  record, which outlives a boot that died). A service reports "upgrade in
  progress" from it without trying a stage.

- **A persistent SSH host key: `<axl/axl-ssh-host-key.h>` and
  `axl_ssh_server_set_host_key()` (AxlSsh P5).** The default store is the
  UEFI variable `AxlSshHostKeyEd25519` (its own vendor GUID, non-volatile and
  boot-services only); `axl_ssh_host_key_nv_load_or_create()` loads it or, on
  a first start, makes and stores one. A stored key that is present but
  unusable, unreadable, or carries any attribute but NV+BS (runtime access,
  an authenticated bit) is refused by name and never silently regenerated;
  a key made from weak entropy, or one whose write fails or does not read
  back, serves as `AXL_SSH_HOST_KEY_EPHEMERAL` and is not stored. The
  provider-free half -- OpenSSH's `SHA256:` fingerprint, the public line,
  an openssh-key-v1 parser (`ssh-keygen -t ed25519 -N ''` files; encrypted,
  PKCS#8 and other key types refused by name) and read/write/delete of the
  variable -- links without the Ed25519 provider.
  `axl_ssh_host_key_load()` checks the seed derives the stored public key;
  `axl_ssh_host_key_record_from_key()` serves an application with a
  configuration store of its own. `axl_ssh_server_host_key_fingerprint()`
  and `axl_ssh_server_host_key_public_line()` report a server's key.

- **sshd keeps its host key: `HostKey` / `--host-key`, `sshd hostkey`, and
  the fingerprint at start and in `status`.** With no `HostKey`, sshd keeps
  its key in the UEFI variable `AxlSshHostKeyEd25519` (NV+BS) and makes it at
  the first start, which prints `sshd: generated a new host key`; every start
  and `sshd status` print `sshd: host key ED25519 key fingerprint is
  SHA256:...`. `HostKey` (repeatable, up to 8) and `--host-key` (which
  replaces the file's lines) name an unencrypted `ssh-ed25519` key file, with
  sshd's skip-and-report posture and its `no hostkeys available -- exiting.`;
  `sshd -T` prints `hostkey` lines. `sshd hostkey` prints the key and its
  `known_hosts` line; `--regenerate` deletes the stored key, naming the old
  fingerprint; `--import FILE [--force]` stores a key file in the variable
  (`--force` puts the replaced key back if the write fails) and asks for the
  fingerprint to be confirmed at a start before the file is removed.
  A stored key that is unusable or unreadable stops the start with the fix
  named; one that cannot be stored serves anyway and `status` reports
  `degraded: host key not saved; it changes at every start`.

- **`AXL_SSH_DISCONNECT_LINGER_MS`: a DISCONNECT is delivered.** A
  connection AxlSsh ends with SSH_MSG_DISCONNECT on a healthy stream now
  sends nothing after it, releases its channels and principal at once, keeps
  flushing, and waits up to 1 s for the peer to hang up before resetting it,
  so ssh(1) prints the reason (`Received disconnect from ...:14: Too many
  authentication failures`) instead of racing a reset. One server-wide timer
  bounds every linger; a lingering connection is the first eviction
  candidate, and its penalty accrues when the DISCONNECT is sent.

- **`AxlTcpPacing.linger_us` (`<axl/axl-tcp.h>`), and sshd's `AxlTcpLinger` /
  `--tcp-linger`.** After a socket's last send retires with a receive armed
  on the same loop, AxlTcp keeps polling it this many microseconds (0-20000),
  so a request/response peer's next request is answered at once instead of
  at the firmware's next 10 ms timer and the next driver tick. Off by default
  (0), and 0 is also implied by `idle_backoff_ms` 0: it is a per-platform
  knob. Measured on QEMU at 9000 us, a 16 MiB `sftp -R 1` download: 1.5 to
  16.3 MB/s on virtio-net, 3.0 to 13.3 on e1000, 3.2 to 4.1 on aarch64; but
  on QEMU's e1000 uploads got slower, 5.5 to 0.9 MB/s (the e1000 discards
  frames when its receive ring is full, as the real controller does, and
  iPXE's driver posts only 8 buffers). An idle connection stops polling within the linger, and a linger
  lasts only while its receive does: the receive completing or being
  cancelled, the close, or the pacer's back-off ends it.

- **A service state: `axl_service_state`, `axl_service_state_reason` and
  `axl_service_set_degraded`.** A half-stopped service (a teardown failed,
  or setup returned `AXL_SERVICE_SETUP_HELD`) looked exactly like a serving
  one: published, so `status` said running and `start` said already
  running and skipped a staged upgrade. The driver now tags its image
  handle with name-derived `<name>/stopping` and `<name>/degraded` GUIDs,
  and any image reads the state (STOPPED, RUNNING, DEGRADED, STOPPING; the
  worst wins) from the handle database. STOPPING is the framework's: set at
  both half-stopped sites, cleared when the image unloads. DEGRADED is the
  service's own: `axl_service_set_degraded(true, why)` from setup or from
  the loop at `TPL_CALLBACK`, with the reason (80 bytes, copied) readable
  from any image, cleared by the service or when the image unloads, so a
  reload's replacement starts healthy. `status` treats degraded as up (exit
  0, with the reason), as systemd counts it active.
- **`AXL_SERVICE_SETUP_HELD`: a setup that failed but cannot unwind.** A
  setup that took something calling into its image and cannot give it back
  returns it (`0x48454C44`, a value nothing returns by accident): the driver
  stays resident in STOPPING and the next stop's teardown finishes the
  unwinding, instead of the entry failing and the firmware freeing the image
  under it (or setup returning `AXL_OK` with nothing serving, which sshd
  did). It needs a teardown; from a service with none it is refused.
- **`stop --reset`.** The `stop` verb's last resort for a teardown that
  keeps failing: it stops as `stop` does, which retries the teardown, and
  ONLY if the service is then STOPPING it flushes the log, warns and resets
  the machine. A stop that fails for another reason -- a foreign image with
  no Unload handler publishing the name, a protocol another agent holds, an
  allocation failure -- is reported, with a line saying the reset does not
  apply. There is no forced unload; freeing an image something still calls
  into is a use-after-free.
- The state tags are derived in a namespace of their own, so a service
  named `x/stopping` cannot read as service `x`'s stopping tag, and the
  degraded reason's struct is a frozen `{ uint32_t size; char why[]; }`
  read by the UEFI size rule, so a launcher and a driver from different SDK
  versions still read each other's reason.

- **A driver-mode loop uses most of its tick when the foreground is waiting
  (`<axl/axl-loop.h>`).** A tick extended by a busy idle source -- AxlTcp's
  transmit pacer, during a send -- used to stop at half its period, so that a
  busy foreground keeps the other half. That half went unused when the
  foreground was only waiting, which held a resident service to half the CPU.
  Example: sshd at the Shell prompt served an SFTP download at about 50% vCPU,
  with the rest idle.
  - A tick that finds the foreground halted in `gBS->WaitForEvent` now
    extends to the new **idle budget**, `axl_loop_set_driver_idle_budget_ms()`.
    Its default is min(interval x 9/10, `AXL_LOOP_DRIVER_BUDGET_MAX_MS`):
    9 ms of a 10 ms tick, 25 ms of a 50 ms one.
  - The loop learns this from EDK2's idle-loop event group. Its two
    members note each idle pass and the end of each halt. A tick counts
    as idle only when the foreground never ran in either of the two
    periods before it, and its last halt ended in the interrupt that
    queued this tick. A renderer whose wakes land on driver ticks (EDK2
    fires every timer on its 10 ms system tick) keeps its full frame rate.
  - `axl_loop_set_driver_budget_ms()` keeps its meaning as the
    busy-foreground bound. Its 0 still turns off all extension. The idle
    budget's 0 turns off only the idle extension.
  - Firmware that does not signal the group behaves as before.
  - Measured: a 16 MiB sftp get from sshd on QEMU x64 (RELEASE) went from
    7.7 to 11.5 MB/s on e1000, and from 9.2 to 13.5 MB/s on virtio-net.
  - An extended tick stops starting passes in time for the next tick, and a
    tick queued behind the loop's own previous one (which ran into its
    interrupt) neither extends nor counts against the foreground. Before
    this, every overrun cost the extension three ticks: on aarch64 TCG, where
    passes are slow, the same download ran at 3.7 MB/s; now 4.1 MB/s.
  - Each attached loop now takes three slots of the backend's 64-entry
    notify table instead of one.

- **Staged upgrade for a resident service (`<axl/axl-service.h>`): stage
  now, apply at the next start, roll back if it fails.** The unattended
  path for a service with no application to perform a reload.
  - `axl_service_stage(deploy, opts, image, len)`, called by the service
    from its own callback, validates the image and writes it beside the
    pinned `driver_path` as `P.new`. It refuses a non-driver or foreign
    image, a quarantined one, or one the optional `verify` hook refuses.
  - The service then resets. At the next boot the launcher's `start` (or
    `axl_service_start_staged`) trial-runs the candidate under the UEFI
    watchdog and a grace period, then promotes it (`P.bak` keeps the
    previous image).
  - A candidate that fails -- or hangs `tries` boots running -- is
    quarantined, kept as `P.failed`, and `P`, never touched, runs.
  - An NV breadcrumb records every phase before its change, so a power
    loss at any point is resolved at the next start.
  - New: `axl_service_unstage`, `axl_service_is_staged`,
    `axl_service_last_upgrade` (the outcome, for the service to report) and
    `axl_service_clear_quarantine`. `AxlServiceDeploy` gains `staged_opts`
    (`tries`, `watchdog_sec`, `commit_grace_sec`), and the `start` verb
    gains `--no-staged`.
  - Not covered: a CPU exception in the candidate, which needs a hardware
    or BMC watchdog, and anti-rollback.
  - Example: `sdk/examples/upgrade-svc.c`. Tests:
    `test-service-stage-qemu.sh` (end to end, with resets),
    `-resume-` and `-trial-` (the resume table, a power loss cut at each
    phase), and `-watchdog-` (a candidate that hangs).

- **AxlSsh: a channel's inbound window can follow the application
  (`<axl/axl-ssh-channel.h>`).** `axl_ssh_channel_set_window_mode()` with
  `AXL_SSH_CHANNEL_WINDOW_ON_CONSUME` credits a delivered byte back to the
  peer only when `axl_ssh_channel_consumed()` reports it, so a reader that
  falls behind stops its peer after one window -- sshd's backpressure;
  `axl_ssh_channel_unconsumed()` reads what is held, and
  `AXL_SSH_CHANNEL_WINDOW_SIZE` / `AXL_SSH_CHANNEL_UNCONSUMED_MAX` size the
  application's buffer. Reports only count; the `WINDOW_ADJUST` leaves from
  the loop, one for any number of reports between two iterations. Every
  channel starts in `AXL_SSH_CHANNEL_WINDOW_ON_ARRIVAL`, today's behaviour:
  code that calls none of these is unaffected. Deliberate deviation from
  sshd, ON_CONSUME channels only: a peer that would take the bytes held
  past `AXL_SSH_CHANNEL_UNCONSUMED_MAX` is disconnected even when it
  interleaves empty data packets, which reset sshd's 10% grace.

- **`tls.close_notify` client option (`<axl/axl-http-client.h>`).** A TLS
  body framed by the close ends in order only at the server's
  close_notify; otherwise the request fails `AXL_INCOMPLETE`, and the
  error now says "TLS ended without close_notify after N bytes", not just
  that the body was cut. `"required"` is the default. `"lenient"` accepts
  a TCP FIN without close_notify as the end of such a body, logging a
  WARNING that names the server -- for a known embedded server that skips
  it; a reset is still `AXL_INCOMPLETE`, and Content-Length and chunked
  bodies are unaffected. Any other value is refused by
  `axl_http_client_set`.

- **`axl_http_parse_response_headers` and
  `axl_http_find_response_header_end` (`<axl/axl-http-core.h>`) -- a
  response read as a user agent reads one (RFC 9112).** The same tokenizer
  as `axl_http_parse_headers`, with a user agent's rules: an obs-fold is
  unfolded to one SP (5.2), Content-Length lines and `5, 5` lists merge
  when identical and fail when they differ (6.3), whitespace before a
  colon is trimmed and any name is kept (5.1), control characters other
  than CR, LF and NUL are kept, a second Host is not checked, and a bare
  LF ends a line (2.2) -- in the head's end too. A bare CR or NUL, a line
  with no colon, a second Transfer-Encoding and a cut block still fail.
  Both SDK clients use them.

- **`axl_http_parse_content_length` (`<axl/axl-http-core.h>`) -- the
  strict Content-Length reader.** `AXL_OK` with the length (0 when the
  header is absent), or `AXL_INVALID` for an empty value, a non-digit, or
  a number not below SIZE_MAX -- never a prefix, never wrapped. The server
  answers such a request 400 with it; `axl_http_get_content_length` wraps
  it.

- **`AXL_WEBDAV_LENGTH_UNKNOWN` (`<axl/axl-http-server.h>`)** -- the
  length `AxlWebDavOps.write_open` is told for a chunked PUT, whose
  length nothing states up front.

- **serve-fs PUT in place, opt-in, for files too large to replace
  atomically.** `AXL_SERVE_FS_PUT_IN_PLACE_IF_SHORT` writes an existing
  file in place only when the volume cannot hold a second copy of the
  body (its `Content-Length` plus the directory room the temp and the
  commit's replace take, counted as `axl_file_replace`'s own pre-flight
  counts it, against the free space); `AXL_SERVE_FS_PUT_IN_PLACE` always
  does. The default is
  unchanged: atomic, through a temp. A new file always goes through the
  temp. The refusals still come first (read-only 403, collection 409,
  no-overwrite 409, live temp 403, too big even in place 507). While it
  runs the file is busy for every mount in the process, known by the
  names the filesystem stores (an 8.3 alias or another letter case of it
  or of a directory on the way is the same file): another PUT to it is
  503, a DELETE, MOVE or COPY that would replace or remove it is 423
  Locked (a reason phrase the server now has). A PUT in
  place that does not complete leaves the file PARTIALLY written, and says
  so: an error naming the file and the bytes stored, 500 with `PUT failed
  part-way: the resource is partially written`, or for a `Content-Digest`
  mismatch 400 with `Content-Digest mismatch: the resource now holds the
  body that did not match`.

- **`axl_file_replace` (`<axl/axl-fs.h>`) -- `rename(2)` on FAT, which
  cannot rename onto an existing name.** Moves a file or directory onto a
  path, REPLACING what is there, as a sequence that puts both entries back
  on any failure it can observe: every refusal decided first, the
  destination renamed aside to `~AXLhhhh.TMP` in its own directory, a
  check that the two were not one entry under two spellings, the source
  renamed (or copied) into place, and only then the aside removed. Identity
  is decided by the names the filesystem stores, read through a handle on
  every component -- an 8.3 alias, `.\`, either separator and trailing
  dots are the same entry -- and a letter-case-only change is performed.
  Flags: `AXL_FILE_REPLACE_COPY` copies a file when no rename can move it
  (another volume, or a provider), carrying its modification time;
  `AXL_FILE_REPLACE_TREE` replaces a whole directory tree (WebDAV MOVE with
  `Overwrite: T`) and, with `COPY`, moves a directory tree across volumes.
  `AxlFileReplaceResult` says what happened: `CREATED`, `REPLACED`, `SAME`
  or `RECASED`. Without `COPY`, a move across volumes is `AXL_UNSUPPORTED`
  before any kind rule, as rename(2)'s `EXDEV` comes first. Refuses with
  nothing changed: a read-only entry or
  write-protected volume (`AXL_DENIED`), and a volume reporting less free
  space than the directory entries the sequence appends and the copy need
  (`AXL_NO_RESOURCES`). A Ctrl-C mid-sequence is undone (or, past the
  point of no return, finished), answered `AXL_CANCELLED`, and left pending
  for the caller's next yield. A directory copy whose names collide on the
  destination (letter case, or trailing dots FAT drops: `D` and `d`, `foo.`
  and `foo`) fails and removes what it created, rather than letting one
  name overwrite the other.

- **`axl_file_set_mtime`, and handle forms `axl_fstat`, `axl_ftruncate`,
  `axl_fset_mtime` (`<axl/axl-fs.h>`).** `axl_file_set_mtime` is
  `utimensat(2)` without the access time: Unix seconds, UTC, in FAT's range
  (1980-01-01 to 2107-12-31, two-second steps; outside it `AXL_INVALID`
  before any I/O), verified by re-reading and flushed, with the previous
  time written back when the filesystem keeps another; a read-only file is
  `AXL_DENIED`. The handle forms act on the file an `axl_fopen` stream was
  opened on wherever it now is -- a rename or a new file at the old path
  does not redirect them -- and `axl_fstat` reports the file's current
  name. `axl_ftruncate` and `axl_fset_mtime` write the stream's buffered
  bytes out first, so write, `axl_fset_mtime`, `axl_fclose` keeps the
  time. Other streams are `AXL_UNSUPPORTED`; a stream opened `"r"` is
  `AXL_DENIED` for the two that write.

- **The EFI 1.x shell's `ifconfig` shows the address AXL brought up.** That
  shell's `ifconfig` reads `EFI_IP4_CONFIG_PROTOCOL` (UEFI 2.0-2.3.1) and the
  NIC configuration protocol the pre-2.4 network stack installed beside it;
  current firmware produces neither, so it printed `Not configured.` for a
  NIC `netload` or `sshd` had just leased. Every AXL bring-up that leaves a
  NIC configured (`axl_net_auto_init`, `axl_net_auto_init_opts`,
  `axl_net_bring_up`, `axl_net_set_static_ip*`) now loads, once per boot, a
  small resident driver that publishes both on every NIC with
  `EFI_IP4_CONFIG2_PROTOCOL` -- never over a real one -- answering from
  IP4Config2 on every call, so the old `ifconfig -l` prints the address,
  mask, gateway and routes. Read-only: the old `ifconfig -s`/`-c` get
  `EFI_UNSUPPORTED`. The driver is its own image (embedded in libaxl.a,
  about 10 KB), so the protocols outlive `netload`; it follows NICs that
  appear and go away. New `axl_net_legacy_ip4cfg_install()` /
  `axl_net_legacy_ip4cfg_uninstall()` (`<axl/axl-net.h>`) for a NIC
  something else configured. One copy per boot, the newest: the driver
  marks its image with `AXL_NET_LEGACY_IP4CFG_MARKER_GUID` and its
  `AXL_NET_LEGACY_IP4CFG_REVISION` (`AxlNetLegacyIp4CfgMarker`), and an
  older resident copy is replaced. The modern Shell's `ifconfig` is unchanged.
  Cost: x64 RELEASE `sshd.efi` 246,784 -> 250,368 B (the release test's
  limit moves with it).
- **sshd serves SFTP**: `sftp` and `scp` (OpenSSH 9.0 and later) copy files
  to and from the machine's volumes -- `get`, `put`, `rename` (between
  directories too), `mkdir`, `rmdir`, `rm`, and a size or modification
  time set with SETSTAT, so `put -p` and `scp -p` keep a file's time
  (to FAT's two seconds; a time before 1981 is stored as 1981-01-01) --
  answering with OpenSSH sftp-server's status for the same condition (the
  sshd guide lists where it differs). `/` lists the mapped volumes,
  and `/fs0/dir/file` and the Shell's `FS0:/dir/file` both name a file. The
  server is a separate image, `SftpServer.efi`, which sshd loads from beside
  `sshd.efi` as it starts and unloads as it stops -- OpenSSH's
  sshd/sftp-server split. (Not per session: a session runs in an event
  callback, at TPL_CALLBACK, where UEFI forbids `LoadImage` and
  `StartImage`; on aarch64 such a load could be handed pages the firmware,
  still unloading an exited command, then marked execute-never -- an
  instruction abort at the first request.) A new `SftpServer.efi` takes
  effect at the next sshd start, and a missing one is logged at start
  (`sftp: SFTP helper FS0:\SftpServer.efi not found; sftp sessions are
  refused`). sshd itself grew
  only the subsystem hook and a relay. `sshd-full.efi` embeds the helper (one
  file, no helper beside it), and `sshd-full-rtk.efi` embeds it alongside
  sshd-rtk's NIC driver (built only with `RTK_USB_UNDI`, shipped only with
  `--with-rtk`). The shipped `sshd.conf` turns it on with `Subsystem sftp
  SftpServer.efi`; a file without the line serves no SFTP, as in OpenSSH, and
  with no file it is on. **An sshd.conf written before this release has no
  such line, so SFTP stays off with it: add `Subsystem sftp SftpServer.efi`
  to it.** sshd says so when it starts, in its log: `sftp: off (sshd.conf
  has no Subsystem line)`. A missing helper is reported to the client on
  stderr (`sshd: subsystem sftp: FS0:\SftpServer.efi not found`) and the
  channel exits 127. `AxlSftpReadOnly yes` in sshd.conf (or
  `--sftp-read-only`) refuses every write with Permission denied while
  reads still work, and `AxlReadOnly yes` (`-R`) implies it: a session that
  cannot type cannot change files either; when that alone is why, sshd logs
  `sftp: read-only (AxlReadOnly)` once as it starts. The server advertises
  OpenSSH's `posix-rename@openssh.com` and `limits@openssh.com`: sftp(1)'s
  `rename` then replaces an existing file as rename(2) does, through
  `axl_file_replace` -- the old file is renamed aside until the new one is
  in place, and a failure AXL sees puts both back, though it is not atomic
  (the UEFI FAT driver's own rename can lose an entry on a full volume, and
  a power loss leaves the old one at its `~AXLhhhh.TMP` name). A name onto
  its own 8.3 alias succeeds and changes nothing; a case-only rename takes
  the new spelling. `rename -l` never replaces, and no rename crosses
  volumes (Failure); `limits` reports 256 KB packets, 32 KB reads, 255 KB writes
  and 16 open handles. Read-only mode leaves `posix-rename` out of the
  advertisement, as `sftp-server -R` does. One request may grow a file by at
  most 16 MiB past its end (a size, or a write's gap; Failure beyond):
  the UEFI FAT driver zero-fills a growth inside one call while every
  session waits, so after one growth a session also yields the loop
  before its next buffered request. The sshd guide's "Copying files" section covers paths,
  scp's `glob(3)` caveat, limits, measured speed and the differences from
  OpenSSH. The SFTP v3 codec, path normaliser and session handler are unit
  tested (AxlTestSshdSftp).
- **AxlSsh `subsystem` channel hook** (`AxlSshChannelOps.subsystem`,
  `<axl/axl-ssh-channel.h>`): a peer's `subsystem` request (RFC 4254
  section 6.5) -- `sftp`, which scp(1) also uses since OpenSSH 9.0 -- reaches
  the application with the name it asked for, and the hook accepts or
  refuses it as the `exec` hook answers a command. An accepted channel
  starts and carries the subsystem's byte stream through the ordinary
  `data`/`eof`/`writable`/`close` hooks. The same rules as `shell`/`exec`
  apply: one per channel, refused unparsed after the start or once an exit
  is pending, and before the start a name with a NUL inside it or bytes
  after it ends the connection, as in sshd. An application that installs no
  subsystem hook sees no change: the request is refused unparsed, as
  before.
- **`axl_serial_is_console()`** (`<axl/axl-serial.h>`): whether a console
  output or standard-error device -- a ConOut or StdErr member -- is bound
  on a serial port, i.e. whether writing raw bytes to it would disturb the
  console. Decided by binding, so a line-setting change on the port does
  not change the answer. Ask it before logging to a port.
- **`sshd --log-port` / `AxlLogPort`**: the serial port sshd's log goes to
  while it serves -- `auto` (default), `none`, or a port number.
- **`sshd log`**: the server keeps the last 8 KB of its log in memory while
  it serves, and `sshd log` prints it -- the one place the log goes on a
  machine whose only serial port is the console's. A failed `sshd stop`
  prints the server's newest error line from it.
- **`md5sum` and `sha256sum`**, GNU coreutils' `md5sum(1)` /
  `sha256sum(1)` for the UEFI Shell, in the tools tarball and the devkit
  image. `<hex>  <name>` per file (`-` or none: stdin), streamed in 64 KB
  reads so an image of any size costs one buffer, with GNU's `-b`, `-t`,
  `--tag` (BSD lines) and `-z` (NUL-ended, written raw). `-c LIST` checks
  a list -- `<name>: OK`, `FAILED` or `FAILED open or read`, then GNU's
  `WARNING:` lines -- reading untagged lines (with the `*` binary marker),
  `--tag` lines for the tool's own algorithm, GNU-escaped names (`\\`,
  `\n`, `\r`), skipping `#` comments and empty lines and dropping one CR
  before the line end as GNU does, so a list written through a Shell `>`
  checks as written; with `--quiet`, `--status`, `-w` (last one wins),
  `--strict` and `--ignore-missing`, and GNU's refusals of conflicting
  options; exit 0 or 1. Output matches the host tools byte for byte
  (`test-sum-qemu.sh` compares every case against them, both
  architectures). The differences, each forced by UEFI: a name is escaped
  on output only when it holds a line break (GNU also escapes `\`, which
  every UEFI path holds); error lines print a name as given, without GNU's
  shell quoting; a list line over 8 KiB is improperly formatted; and
  standard input that is the console is refused, because the console has
  no end of file. One implementation (`tools/sum.c`) behind two entry
  points.

- **The UEFI-tools tarball ships `sshd.conf` beside `sshd.efi`**, in
  OpenSSH `sshd_config` style: every keyword `sshd` supports, commented out
  at its default with a line on what it does (`AxlPassword` as a
  placeholder, which `sshd` refuses at its line -- `AxlPassword: replace the
  placeholder with a password` -- so uncommenting it unchanged leaves no
  known password; `PasswordAuthentication` with a hint that password logins
  need one). As shipped it changes nothing. The source is `tools/sshd.conf`;
  `test-sshd-conf-qemu.sh` pins it to `sshd -T` -- every keyword `-T` prints
  is documented once, and the file read as shipped, and with every keyword
  uncommented, gives exactly the defaults -- and the release-image test
  boots `sshd` reading the shipped file.
- **`sshd` alone gets a box online, as `netload -a` would.** Every lab
  system's cabled NIC is a USB dongle whose driver the firmware lacks, while
  the firmware's own NICs are link-down: `sshd` used to load a curated driver
  list only when NO NIC existed, so it never tried the dongle's driver and
  said "no NIC has a link" -- `netload` had to run first. It now brings the
  network up with `netload -a`'s engine (`axl_net_auto_init_opts`): the
  firmware's NICs first, then a crash-safe sweep of the drivers in
  `drivers\<arch>` BESIDE `sshd.efi` (the release tree's layout), with
  `netload-drivers.json5` companions (NetworkCommon for USB CDC/RNDIS) and
  `netload`'s quarantine shared. Each DHCP gets `netload`'s 15 s
  (`AXL_NET_DHCP_ATTEMPT_SEC`) and the bring-up moves on, so a firmware NIC
  no DHCP server answers (an onboard port on a VLAN without one) does not
  keep the sweep from the dongle's driver. When `sshd.efi` has no drivers
  directory, every volume's `\drivers\<arch>` is swept.
  `test-sshd-sweep-qemu.sh` boots both shapes -- a link-down firmware NIC,
  and a link-up one with no DHCP server, each with an e1000 whose driver is
  only on the stick (or only on a second disk) -- and `sshd -P x` serves on
  the swept NIC's address.
- **`sshd` says what it is doing while it starts, and its network bring-up
  is bounded.** It prints `sshd: starting -- bringing up the network (up to
  60 s)` before anything else. A NIC that already has an address is used as
  it is. Otherwise the firmware's NICs, the sweep, every link wait and every
  DHCP share ONE 60 s deadline -- room for the firmware pass's link wait and
  DHCP (5 + 15 s), the winning driver's (5 + 15 s) and 20 s of driver loads
  -- and stop on Ctrl-C (the sweep before its next driver); link-down NICs
  are skipped (read as `netload` reads them), and a DHCP `sshd` started and
  gave up on is stopped (the policy is put back). It fails after the 5 s
  link wait (a NIC may appear during it) with `sshd: no network: no NIC
  driver produced an interface (searched the firmware and <dir>)` when no
  NIC exists, naming the drivers directory it searched; after the same wait
  with `sshd: no network: no NIC has a
  link (N link down)` when every NIC is link-down; and with `sshd: no
  network: no DHCP lease on any NIC with a link (N tried)` when no NIC
  leased. A failed start installs nothing: a driver the sweep loaded that
  brought no NIC up is unloaded, and so are the companions it loaded.
  A server whose NICs were all link-down printed nothing for more than ten
  minutes and ignored Ctrl-C. **That hang's root cause is not reproduced**
  -- no test guest hangs -- so this is a diagnosis aid as much as a fix:
  with `-v` the last line printed names the step that stalled -- the
  firmware pass, each driver before its load, each NIC with its link state,
  and each NIC before its DHCP.
- **The link gate runs DHCP on every link-up NIC of a pass at once; the
  first lease wins.** As Linux's in-kernel `ip=dhcp`, systemd-networkd and
  dhcpcd do: `axl_net_auto_init_opts()` with `link_wait_sec` sets the DHCP
  policy on all of a pass's link-up NICs (a `CONFIGURING` event each), waits
  ONE `dhcp_timeout_sec` for them together, takes the first with an address
  (in ordinal order when several have one; the verifier, when installed,
  must accept it -- a NIC it rejects leaves the race, which goes on waiting
  for the others in the same budget), and puts every other NIC back as it
  was: its IP4Config2 policy, and for a NIC that was static its manual
  address, gateway and DNS servers, which the firmware discards when the
  policy changes (`test-net-gate-qemu.sh`: a static NIC loses the race and
  comes back with all three). A pass costs the link wait plus one DHCP budget however many ports
  are cabled: three firmware NICs on a network with no DHCP server used to
  hold `sshd`'s sweep back 45 s (the USB NIC's lease came at ~50 s); it now
  reaches the sweep after 15 (`test-sshd-sweep-qemu.sh`, boot C, serves in
  19 s). Static addresses, and DHCP on firmware without IP4Config2, are
  still tried one NIC at a time. `netload` does not use the gate and is
  unchanged.
- **`sshd-rtk.efi`: `sshd` with a NIC driver inside it.**
  `scripts/axl-build.sh sshd-rtk
  RTK_USB_UNDI=/path/<arch>/RtkUsbUndiDxe.efi` packs the given driver with
  `axl-efi-pack` and embeds it in a second build of sshd's resident driver,
  which offers it to the bring-up as the first candidate after the
  firmware's NICs, before `drivers\<arch>`, loaded from memory under the same
  quarantine, deadline and Ctrl-C (`-v`: `trying embedded driver
  RtkUsbUndiDxe.efi`). For a box whose cabled NIC is a Realtek USB dongle:
  one file, no drivers directory. It is sshd in every other way, and ONE
  service with it (`sshd status`/`stop` reach a server `sshd-rtk` started,
  and the reverse). Built only when given the driver, which never enters the
  tree; `make-uefi-tools-tarball.sh` / `make-test-release.sh --with-rtk DIR`
  ship it, saying in the README and notes that it embeds Realtek's driver.
  `test-sshd-rtk-qemu.sh` embeds QEMU's e1000 driver through the same hook
  (x64: it wins and serves; aarch64: an embedded UsbCdcNcm is tried first and
  unloaded).
- **`AxlNetAutoOpts.embedded` / `embedded_count` and
  `AxlNetDriverEvent.is_embedded`** (`<axl/axl-net.h>`, appended; zero is
  none): NIC drivers held in memory (`AxlNetEmbeddedDriver`), swept FIRST,
  before the sweep directory's (iPXE-named ones after every other
  candidate), as candidates in every other respect -- a sidecar naming one
  as a companion does not hide it -- given the directory's volume as their
  DeviceHandle, else the new `AxlNetAutoOpts.device_handle` (iPXE reads it
  at entry and will not start without one). `sshd` passes the volume it was
  run from, so `sshd-rtk.efi` works as one file with no drivers directory.
- **`axl_driver_unload()` releases a buffer-loaded image's synthesized
  identity only AFTER `UnloadImage` succeeds.** It used to tear down the
  LoadedImageDevicePath and free `LoadedImage->FilePath` first, so a driver
  whose Unload refused stayed resident with a NULL FilePath and no device
  path -- a state the aarch64 Shell's `dh -v` is known to fault on. A refused
  unload now leaves both intact (`test-net-gate-qemu.sh` checks the bytes).
- **`AxlNetworkTimeout` in `sshd.conf`, and `sshd --net-timeout N`:** the
  network bring-up's one deadline, in seconds (or OpenSSH's `1h30m` form),
  1 s to one day (`AXL_NET_AUTO_TIMEOUT_MAX_SEC`), default 60. The flag
  wins over the file; a value out of range is refused at its line
  (`sshd.conf:3: AxlNetworkTimeout: 0 is out of range (1-86400)`); `sshd
  -T` prints `axlnetworktimeout`; the starting line and the timeout message
  name it. For a box whose USB NIC is slow to come up, or whose cabled
  ports outnumber what 60 s allows. The shipped `sshd.conf` documents it
  (`#AxlNetworkTimeout 60`).
- **`sshd -v` / `-d` and `LogLevel`.** `-v` (`--verbose`), or `-d`
  (OpenSSH sshd's), sets DEBUG in the launcher AND the resident driver, which
  then names each step of the start before it runs -- every NIC with its
  link state before its DHCP. `sshd.conf` takes OpenSSH's `LogLevel`
  (`QUIET`/`FATAL`/`ERROR` -> errors, `INFO`, `VERBOSE`/`DEBUG`/`DEBUG1` ->
  debug, `DEBUG2`/`DEBUG3` -> trace); `sshd -T` prints `loglevel` in
  OpenSSH's place and spelling; the flags win over the file. With neither,
  sshd sets no level, so `AXL_LOG_LEVEL` still applies. The shipped
  `sshd.conf` documents it (`#LogLevel INFO`).
- **`axl_net_auto_init_opts()` takes a deadline, a cancellable and a link
  gate** -- three fields appended to `AxlNetAutoOpts`, all off when zero:
  `timeout_sec` is ONE deadline (at most `AXL_NET_AUTO_TIMEOUT_MAX_SEC`, one
  day) every wait in the bring-up is cut to and past which no driver is
  swept (`AXL_TIMEOUT`); `cancel` ends a wait or the sweep before its next
  driver (`AXL_CANCELLED`), Ctrl-C too when it claims the break; and
  `link_wait_sec` waits for a link in each pass, gives a link-down NIC no
  DHCP, and reports each NIC with the new `AXL_NET_DRV_EV_LINK_DOWN` /
  `AXL_NET_DRV_EV_CONFIGURING` events. The NICs are listed afresh
  throughout the link wait, so one whose interface appears during it (a USB
  NIC still enumerating, or the ordinal asked for) is found; a pass that
  ends its wait with no NIC it may use reports nothing
  (`test-net-gate-qemu.sh` hot-plugs a USB NIC into the wait).
  `AXL_NET_DRV_EV_TRYING` now also fires, as
  `"firmware"`, before the firmware-first pass. A DHCP the bounded bring-up
  gave up on has its IP4Config2 policy put back. When the sweep ends, the
  companions it co-loaded are unloaded unless the winning driver DECLARES
  them (its sidecar `requires`, transitively) -- one it relies on without
  declaring is unloaded too. A candidate whose own Unload refuses stays
  resident, its companions unloaded all the same, and the box stays sound
  (`test-net-gate-qemu.sh` sweeps one and walks it with `dh -v`).
  `AXL_NET_DHCP_ATTEMPT_SEC` (15 s) is the per-NIC DHCP wait `netload` and
  `sshd` give a sweep; `netload -a`'s sweep used the engine's 10 s default
  when `--dhcp-timeout` was not given, and now uses the 15 s its help
  always stated. This replaces
  `axl_net_init_bounded()` and `AXL_NET_BOUNDED_*`, added earlier in this
  cycle and never released: its one caller, `sshd`, now rides the engine.
- **`axl_net_driver_dir()` in `<axl/axl-net.h>`:** the NIC-driver directory
  for a tool run from a stick -- `drivers\<arch>` beside the image, then
  `drivers`, then `\drivers\<arch>` at its volume's root -- `netload`'s
  rule, now the library's. `netload` and `sshd` both use it, and
  `axl_net_auto_init_opts()` sweeps it when `sweep_dir` is NULL (before,
  NULL swept every volume's `\drivers\<arch>`; that is now the fallback
  when none of the three exists).
- **`axl_net_sweep_deps_sidecar()` and `axl_net_verify_reachable()`:** the
  engine's companion-driver co-loader and reachability check, installed by
  code (see Breaking).
- **`axl_cancellable_set_cancel_on_break()` in `<axl/axl-cancellable.h>`:**
  resident code acting for a foreground command that waits on it (a driver's
  setup) can have the Shell's Ctrl-C end its blocking waits, which a driver
  image otherwise never reads.
- **`sshd` reads `sshd.conf`** beside `sshd.efi` (or `-f PATH`) in OpenSSH
  `sshd_config(5)` syntax and keywords: `Port`, `LoginGraceTime`,
  `MaxAuthTries`, `MaxSessions`, `MaxStartups`, `ClientAliveInterval`,
  `ClientAliveCountMax`, `UnusedConnectionTimeout`, `RekeyLimit`,
  `PubkeyAuthentication`, `PasswordAuthentication`, `AuthorizedKeysFile`,
  `Banner`, `PerSourcePenalties`, `PerSourcePenaltyExemptList`, and sshd's own
  `AxlNic`, `AxlPassword`, `AxlReadOnly`, `AxlReportGeometry`. Command-line
  flags win over the file; `-k ""` and `-P ""` mean none, clearing the file's
  `AuthorizedKeysFile` or `AxlPassword` without turning that method on. An
  unknown keyword, an invalid value or an
  unsupported OpenSSH keyword stops `sshd` with `sshd.conf:<line>: <reason>`;
  a missing `sshd.conf` runs on the defaults, an unreadable one refuses.
  `sshd -T` prints the effective settings in OpenSSH's `sshd -T` format. The
  `Banner` file's text is sent ahead of the console-size line. `sshd.conf`,
  the `Banner` file and the `authorized_keys` file are each UTF-8 (a BOM
  allowed) or UTF-16LE with a BOM, so a file made in the Shell with `echo
  ... > file` or `edit` works. "Beside" is the directory `sshd.efi` is in,
  wherever that is on its volume (a release unpacked onto a stick keeps its
  versioned directory): the default `sshd.conf` and `authorized_keys` are
  looked for there, and a relative path given to `-f`, `-k`, `Banner` or
  `AuthorizedKeysFile` is resolved there (one starting with `\` is from the
  volume's root). A start says which file it read --
  `sshd: settings from FS0:\tools\sshd.conf` -- or which it looked for --
  `sshd: no FS0:\tools\sshd.conf; using defaults`. See the sshd guide.
- **`axl_log_set_console_serial()` in `<axl/axl-log.h>`** moves an image's
  console log output from standard error to a serial port: the console's own
  lines (time, `[INFO]  ` tag, domain), CRLF-ended, no colour, one write per
  line. For an image whose standard error reaches someone it should not --
  `sshd` uses it while it serves (see Fixed). NULL restores standard error.
- **`axl_log_get_console_enabled()` in `<axl/axl-log.h>`** reads what
  `axl_log_set_console_enabled()` last set (true by default), so code that
  turns console logging off for a while can put back what it found. `sshd`
  uses it: stopping the server restores the console log to the state it
  found it in, where it used to turn it on unconditionally.
- **`axl_app_image_dir_path()` in `<axl/axl-app.h>`** builds a path beside the
  running image: a relative name is joined onto the directory the `.efi` was
  loaded from (`app.conf` -> `FS0:\tools\app.conf` for
  `FS0:\tools\app.efi`), `""` is that directory, a leading `\` is the
  volume's root (as `axl_app_boot_path()`), and a path naming a volume is
  copied as it is; an image launched by a bare name (a Shell `path` search)
  has no known directory, so that anchors at the volume root. A tool reading
  a file it ships with keeps working wherever its tree was copied -- a
  release's versioned directory on a stick. `sshd` (`sshd.conf`, `-k`,
  `Banner`) and `netload` (its default driver directory) now use it in
  place of their own copies of that logic.
- **`axl_text_to_utf8()` in `<axl/axl-str.h>`** reads a text file's bytes
  as UTF-8 whichever way it was written: UTF-16LE with a BOM -- what the
  UEFI Shell's `echo ... > file` and `edit` write -- is converted, a UTF-8
  BOM is dropped, anything else is copied. UTF-16 that does not convert (an
  unpaired surrogate, an odd trailing byte) is `AXL_INVALID`, with the text
  still produced and the offset of the first bad unit, so a caller can name
  the line. UTF-16 is decoded straight from the bytes (the text is the one
  allocation), and the length and offset outputs are set on every return,
  0 when no text was produced. `AxlConfigFile` now reads its files through
  it (unchanged behaviour).
- **`axl_args_is_set()`** says whether a flag or positional was given on the
  command line rather than absent or defaulted -- what a tool needs to layer a
  configuration file between a flag's default and the command line.
- **`axl_ssh_penalty_range_check()`** judges one penalty-exempt range
  (`A.B.C.D` or `A.B.C.D/N`) by exactly the rule
  `axl_ssh_server_set_penalty_exempt()` applies, without a server, so a
  configuration loader can refuse a bad range at its line.
  `AXL_SSH_PENALTY_EXEMPT_MAX` (8), the list bound, is now public.
- **`AxlConfigFile` reads OpenSSH `sshd_config(5)` syntax**, opt-in per map:
  `axl_config_file_new_syntax(AXL_CONFIG_FILE_OPENSSH)` parses `Keyword args`
  / `Keyword=args` with OpenSSH's quoting and comments, compares keywords
  case-insensitively with first-wins values, and records every directive in
  order with its line number (`axl_config_file_entry_count()` /
  `axl_config_file_entry_at()`). `axl_config_file_read()` and
  `axl_config_file_parse_bytes()` report a missing file (`AXL_NOT_FOUND`), an
  unreadable one (`AXL_IO_ERROR`) and a syntax error (`AXL_INVALID` with the
  line and reason) apart, parse all or nothing, and accept UTF-8 with or
  without a BOM and UTF-16LE. `AXL_CONFIG_FILE_LINE_MAX` names the line cap
  both grammars share. Existing key=value maps are unchanged.

- **Test releases, built and gated locally: `scripts/make-test-release.sh`.**
  It builds both arches, gates each on the release-image test booting a stick
  extracted from the very tarball it publishes, and publishes the two
  UEFI-tools tarballs plus `SHA256SUMS` as a Pre-release on
  `aximcode/axl-sdk-releases`, tagged `test-<YYYYMMDD>-<8-hex sha>` and never
  "Latest". It never pushes or tags axl-sdk, so no workflow runs; it keeps
  the 3 newest test pre-releases (`--keep N`) and `--dry-run` prints the
  `gh` commands instead of running them. See `docs/RELEASING.md`, "Test
  releases".

- **`scripts/make-uefi-tools-tarball.sh`**: the UEFI-tools tarball staging,
  moved out of `release.yml` unchanged (the archive it writes has the same
  files, bytes and listing; only timestamps differ). The release workflow, the release-image test and
  `make-test-release.sh` all run it, so the stick that test boots is the
  published layout -- README, licences and all -- rather than a restatement
  of it.

- **The release tools ship compressed.** Every shipped tool and driver that
  LZMA shrinks by at least 16 KB and 20% ships as a small stub carrying the
  original in an `.axlpack` section, under its original name. Run, the stub
  unpacks it in memory and has the firmware load the original with the file's
  own device path, handing over the command line, the Shell's redirection
  (pipes and `>`), the exit status and ExitData -- the tool cannot tell. The
  stub is 16,896 bytes (x64 release) and 16,910 (aa64). Release sizes, all
  39 tools, before -> now: x64 4,466,688 -> 2,866,688 (23 wrap), aa64
  4,642,850 -> 2,615,842 (30 wrap); `sshd.efi` x64 534,528 -> 201,728, aa64
  555,022 -> 184,334; the iPXE driver 1,149,440 -> 474,624 (x64) and
  1,150,464 -> 417,806 (aa64). The EDK2 network and RAM-disk drivers save
  less than the stub costs and ship as before. In a build tree the raw image
  is `tools/raw/<n>.efi`, `tools/<n>.so` holds its symbols (what
  `rsod-decode.py --syms` wants), and a tree configured with
  `-DAXL_PACK=OFF` builds every tool raw. Proved by booting the release
  images from a read-only USB stick on both architectures
  (`test-efi-pack-release-qemu.sh`).

- **AXL's driver loaders take a compressed or a raw image alike, by content.**
  `axl_driver_load()`, `axl_driver_load_dir()`, `axl_driver_load_buffer()`,
  the sibling and shared-driver loads, and through them `netload` and `axl_net_ensure_drivers()`, unpack a
  compressed driver in memory and load the original with the file's device
  path, so no stub is left resident and the handle is the original's. A
  damaged one is refused with one log line, `cannot load <path>: packed image
  is corrupt`, never loaded as the stub. The decoder costs an image that links
  the loaders about 12 KB (x64); it carries only its own architecture's
  branch converter.

- **`axl-cc --compress`, and `COMPRESS` on CMake's `axl_add_app()` /
  `axl_add_driver()`.** A downstream image opts into the same wrap, under the
  same rule (it stays raw when the saving is too small); with `--service`
  only the launcher is packed. The SDK ships the packer as `bin/axl-efi-pack`
  and the stub objects in `lib/axl/<arch>/pack/`. Under Secure Boot the
  firmware authenticates the unpacked image on its own, so a packed image
  runs only if it was signed before packing; nothing here signs.

- **`axl_console_device_queued_keys()` in `<axl/axl-console-device.h>`.**
  How many keys in the device's ring the guest has not read yet (0 for a
  NULL or output-only device). A key's notifies fire when it is pushed, not
  when it is read, so a caller that must have a notify chord act after the
  keys typed ahead of it holds the chord until this is 0.

- **`axl_console_device_inject_text_partial()` in
  `<axl/axl-console-device.h>`.** Injects as much of a run of terminal input
  as the 63-key ring has room for and reports how many bytes that was. Bytes
  go in whole units -- a character, a complete escape sequence, a bare Esc --
  and a unit goes in only if all of its keys fit, so the count is always a
  unit boundary and the rest can be offered again later as a call of its own.
  A caller holding a paste longer than the ring feeds it this way as the
  guest reads.

- **`sshd`: the live UEFI Shell over SSH.** A new tool in the 9p shape: the
  `sshd.efi` launcher deploys an embedded resident driver that takes over the
  running Shell's console in passthrough (the local console keeps painting)
  and serves it to SSH shell sessions. Every session sees and types into the
  one console; the login banner states the console's size, and a session
  joining late is repainted with the current screen; a session that stops
  reading is skipped and repainted once it drains, so it never holds up the
  console or another session. Control keys arrive as Ctrl chords, in the
  order they were typed, as a pty keeps them (the UEFI editor reads ^S ^Q ^K
  as commands, so one must not act part-way through a paste); Ctrl-C alone
  goes ahead of any input still waiting, so it breaks a running script --
  even behind a paste the script never reads. Every other control key also
  waits until the Shell has read the keys typed before it, because its
  notify fires as it goes in: a Ctrl-S at the end of a burst
  (`echo abcdef` + ^S in one write) halted output there and the key that
  resumed it was one of the unread ones (`eho abcdef`); it now halts the next
  output, and the key that resumes it is consumed, as at the local keyboard.
  The cost: a Ctrl-S typed behind keys that a running command is not reading
  waits until they are read. Nothing is lost by the wait -- at a local
  keyboard one of those unread keys would resume the halt at once -- and
  Ctrl-C is unchanged. Esc and a key are Alt+key only when they arrive in
  the same packet, as a terminal sends Alt+key; an Esc whose next key comes
  in a later packet stays a bare Esc, then that key, as at a USB keyboard --
  unless that key is `[` or `O`, the start of a CSI/SS3 key sequence split
  across packets, which is still decoded as the one key it encodes.
  Logins by `authorized_keys` (`-k`; by default
  `authorized_keys` beside `sshd.efi`) or a demo password (`-P`);
  `-R` read-only, `-x CIDR` exempts a range from login penalties, `-p`/`-n`
  as for `9p serve`. `exec` is refused: there is no private shell to run a command in.
  A paste longer than the console's 63-key ring waits in a 64 KB
  per-session queue and is typed in as the Shell reads; past that, input is
  dropped and logged at DEBUG, because AxlSsh cannot hold back a client's
  input. A session's output is whole flushes or a repaint, never a sequence
  cut in two. A session's EOF does not end it: it keeps watching until its
  channel closes, as a pty does. `exit` ends the Shell for everyone, as at
  the local console, and sessions are told so on a line of its own below
  the console's last line (a terminal larger than the console has its
  scroll region reset with the cursor kept where the console left it); in
  the next Shell,
  `sshd status` reports `sshd: stopped (the Shell it served exited)` and
  `sshd` replaces the server left behind. If the firmware will not let the
  console go, the driver keeps its take-over in place and refuses to
  unload rather than leave the console calling a freed image: `sshd status`
  then reports `sshd: stuck - the console take-over could not be undone;
  'sshd stop' tries again`, and `sshd` refuses to start. `sshd stop`,
  `sshd status`. The host key is generated at each start. `--report-geometry`
  writes each reshape of the console by a `mode` to the first serial port,
  outside the console -- nothing appears on the GOP, on the serial terminal
  or in a session -- as an APC string a VT terminal discards
  (`ESC _ axl-console-size=80x25 ST`), at the point of the serial stream
  where the new size begins: a serial terminal is never told the console's
  size, and a test harness reading that stream needs it.
  `scripts/ssh-demo.sh` boots QEMU with `sshd` running and prints the `ssh`
  line that reaches it (`--port`, `--key`, `--password`, `--arch`; `--check`
  makes one round trip and exits; `--dry-run` prints the lines and the
  guest's startup script and boots nothing). The printed lines never write
  `~/.ssh/known_hosts` (the guest's host key is new at every boot) and pass
  `IdentitiesOnly=yes`.

- **`axl_ssh_server_set_rekey_limit()`, `AXL_SSH_REKEY_LIMIT_DEFAULT` and
  `AXL_SSH_REKEY_LIMIT_MIN` in `<axl/axl-ssh-server.h>`.** An authenticated
  SSH connection now rekeys, started by either side. The server starts one
  when either direction has carried more than the limit under its current
  key (default 1 GiB, as OpenSSH's chacha20-poly1305 rekeys; 0 = never by
  bytes; 1 to 15 refused with `AXL_INVALID`, sshd's own floor) and, whatever
  the limit, after 2^31 packets. There is no time limit, as in sshd. The
  setter reaches connections accepted afterwards. An application sees a
  rekey, at most, as a short `AXL_BUSY` from `axl_ssh_channel_write()`.

- **Idle handling for AxlSsh: `axl_ssh_server_set_unused_timeout()` and
  `axl_ssh_server_set_client_alive()` in `<axl/axl-ssh-server.h>`, with
  `AXL_SSH_UNUSED_TIMEOUT_DEFAULT_SEC` (300), `AXL_SSH_CLIENT_ALIVE_DEFAULT_SEC`
  (60), `AXL_SSH_CLIENT_ALIVE_DEFAULT_MAX` (3) and `AXL_SSH_IDLE_MAX_SEC`
  (30 days).** sshd's `UnusedConnectionTimeout` and `ClientAliveInterval` /
  `ClientAliveCountMax`, rule for rule: an authenticated connection with no
  channel in use is ended after the unused timeout, and a silent peer is
  probed with `keepalive@openssh.com` and ended once `count_max` probes go
  unanswered. Both end silently and abortively, as sshd's do, each with one
  INFO audit line in sshd's words, rate-limited like the other audit lines:
  `terminating inactive connection from user U A.B.C.D port N` and
  `Timeout, client not responding from user U A.B.C.D port N`. Call both
  before `axl_ssh_server_listen()`; a period of 0 turns that rule off.

- **`axl_tcp_send_get_sent()` and `axl_tcp_send_queued_bytes()` in
  `<axl/axl-tcp.h>`.** `get_sent` is the send counterpart of
  `axl_tcp_recv_get_size()` with BSD `send()`'s partial-count meaning: read
  inside a send callback (or after `axl_tcp_send()` returns) it reports how
  many bytes of that send were handed to the firmware, whole pieces only --
  0 for a send cancelled while queued, the committed pieces for one
  cancelled, timed out or failed mid-stream. `queued_bytes` counts the
  bytes of accepted sends not yet handed to the firmware (queued sends in
  full plus the active send's unarmed remainder): the hook for a caller's
  own backpressure, since the send queue stays unbounded.

- **Transmit pacing settings in `<axl/axl-tcp.h>`: `axl_tcp_set_pacing()`,
  `axl_tcp_get_pacing()`, `axl_tcp_pacing_defaults()`, the `AxlTcpPacing`
  struct and its `AXL_TCP_PACING_*` limits.** Process-wide: `chunk_bytes`
  is the largest piece of a send handed to the firmware per Transmit (8 KiB
  by default, 1-32 KiB), and `idle_backoff_ms` how long a loop keeps polling
  the firmware after a send last made progress (500 ms by default; 0 turns
  the loop-driven polling off). The header records what was measured for
  each choice, including that one 8 KiB piece per round trip caps a single
  send near 80 KB/s at 100 ms of RTT, where 16 KiB is better for one distant
  client and stalled several on iPXE.

- **`axl_loop_add_idle_busy()` and `axl_loop_set_driver_budget_ms()` in
  `<axl/axl-loop.h>`, with `AXL_LOOP_DRIVER_BUDGET_DEFAULT_MS` (5) and
  `AXL_LOOP_DRIVER_BUDGET_MAX_MS` (25).** A BUSY idle source is one whose
  work progresses only while it is called; while one exists the loop does
  not block, and a driver-mode tick keeps making passes for up to its
  budget (at most half the attached interval) instead of returning after
  one. Plain idle sources are unchanged. AxlTcp's pacing is the first user.

- **`axl_tcp_fail_next_send_schedule()` in `<axl/axl-tcp.h>`**, a test seam:
  the Nth following send RETIREMENT -- finished, cancelled or failed to
  arm, counted across all sockets -- finds nowhere to schedule its
  callback, which is then delivered only when the socket is closed: the
  path a send takes when the loop's defer queue and source table are both
  full, held open on demand instead of hunted by timing. A synchronous
  `axl_tcp_send()` whose retirement is the held one HANGS -- its timeout
  does not rescue it -- so arm it only where every send in the window is
  asynchronous.

- **`axl_utf8_validate()` in `<axl/axl-str.h>`.** A bounded, refusing UTF-8
  validator in GLib's `g_utf8_validate_len` shape: a length rather than a
  terminator, an optional `endptr` receiving the first byte of the first
  ill-formed sequence (or `s + len` when the range is valid), and **an
  embedded NUL refused**, which RFC 3629 allows and `axl_utf8_encode(0, ...)`
  writes. It applies the same well-formedness rules as `axl_utf8_decode()`
  and differs in what it DOES with an ill-formed sequence -- decode to
  display, validate to accept. It also makes `<axl/axl-stream.h>`'s
  long-standing reference to `axl_utf8_validate` resolve; that function had
  never existed.

- **`axl_ssh_server_set_max_password_failures()` in
  `<axl/axl-ssh-server.h>`, with `AXL_SSH_PASSWORD_FAILURES_DEFAULT` (3) and
  `AXL_SSH_PASSWORD_FAILURES_MAX` (10).** AxlSsh's counterpart of sshd's
  `MaxAuthTries`, counting only passwords the application's hook judged and
  refused. **Settable while the server is listening**, and from an
  authentication hook: the cap is copied into each connection at accept, so
  a change applies to connections accepted afterwards and a connection
  already open keeps the cap it arrived under -- which is what sshd's
  fork-per-connection gives on a reload. Zero is refused; offering no
  password authentication means installing no password hook.

- **`axl_ssh_server_set_banner()` and `AXL_SSH_BANNER_MAX` (4096) in
  `<axl/axl-ssh-server.h>`.** sshd's `Banner`: text sent as
  `SSH_MSG_USERAUTH_BANNER` (RFC 4252 §5.4) ahead of the reply to a
  connection's first authentication request, once per connection, whatever
  user name or method it asks with. 4096 because the DoD Notice and Consent
  Banner is about 1.3 KB and `AXL_SSH_AUTH_BANNER_MAX`'s 1024 would refuse
  it; an over-long banner is refused rather than truncated. Settable at any
  time from the server's loop, as sshd rereads its `Banner` file per
  connection. It must be valid UTF-8, the encoding §5.4 specifies. If the
  banner cannot be sent the connection is dropped rather than authenticated
  without it.

- **`axl_ssh_server_set_auth_hook_budget_ms()` in
  `<axl/axl-ssh-server.h>`, with `AXL_SSH_AUTH_HOOK_BUDGET_DEFAULT_MS`
  (1000) and `AXL_SSH_AUTH_HOOK_BUDGET_MAX_MS` (3600000).** How long an
  authentication hook may hold the server before it is REPORTED.
  **Reporting only** -- nothing is refused, delayed or cancelled at the
  budget, because a knob that changed enforcement would invite an operator
  to set it and believe they were protected when the library cannot take a
  hook off the stack. Hooks run one at a time server-wide, so a hook that
  blocks for W milliseconds delays every other login behind it; the default
  of one second comes from that arithmetic (at the 16-connection cap and
  the 60 s login grace, legitimate logins start being reaped near
  W = 3.7 s), not from being a round number. Two lines, and they are not
  the same event: one when a hook RETURNS over budget, naming the method,
  the user, the source, the hold and how many connections were queued
  behind it, and one BEST-EFFORT line while a hook is still running, at
  most one per hook call -- it rides the login-grace sweep, so a hook that
  returns within one sweep of passing the budget may produce none. **A hook
  that blocks WITHOUT dispatching the loop produces no mid-hook line at
  all**, since the sweep that would write it runs on the stack that hook is
  holding; that case needs a watchdog outside the loop
  (`axl_watchdog_set()`). Settable at any time from the server's loop,
  including from inside a hook, and LATCHED at hook entry, so a change
  reaches the next hook rather than the one it would describe. **`0` is
  valid** and turns both reports off -- the deliberate divergence from
  `axl_ssh_server_set_login_grace()` and
  `axl_ssh_server_set_max_password_failures()`, which refuse it, because a
  disabled grace and a cap of nothing are exploitable and this knob
  enforces nothing.

- **`AXL_PK_ED25519` keys, in an image that links the provider.** Build with
  `-u _axl_pk_provider_ed25519` (it costs ~120 KB, so it is opt-in) and
  `axl_pk_key_new()`, `axl_pk_key_sign()`, `axl_pk_key_verify()`, the raw and
  RFC 8410 DER import/export functions all accept Ed25519; without it every
  one of them still fails closed, as in 4.7.3. **`axl_pk_key_verify()` has a
  second refusal for Ed25519: `AXL_NO_RESOURCES`** when the check could not be
  made because memory ran out, before the signature was examined -- a fact
  about the verifier, not the signer, so a server that punishes forgeries can
  tell the two apart. Every other failure is still `AXL_ERR`, and ECDSA and RSA
  never return it (the header says why: mbedTLS reports a signer's oversize
  integer with the same allocation code). A caller written `if (rc == AXL_ERR)`
  would read the new code as success; test `!= AXL_OK`. This is not a change
  to released behaviour: no release has carried a working Ed25519 verify.

- **Session channels: `<axl/axl-ssh-channel.h>`** (included by `<axl.h>`).
  `ssh host`, `ssh -tt host`, `ssh host cmd` and every session multiplexed
  through `ssh -o ControlMaster` now reach the application through hooks.
  - `axl_ssh_server_set_channel_ops()` with `AxlSshChannelOps` (hooks
    `open`, `pty`, `shell`, `exec`, `resize`, `data`, `eof`, `writable`,
    `close`; all optional) is the opt-in, before listening. The `close` hook
    receives the channel's `chan_data`, since the handle is already retired.
  - `AxlSshChannel`, an integer handle: a call on one that is 0, never
    issued or closed returns `AXL_NOT_FOUND` rather than touching freed
    memory. `AxlSshPty` carries the terminal type and size for `pty` and
    `resize`.
  - `axl_ssh_channel_write()` and `axl_ssh_channel_write_stderr()`:
    all-or-nothing and bounded -- the whole buffer is queued or the call
    returns `AXL_BUSY` and queues nothing, and the `writable` hook fires once
    per refusal when a retry would fit. A write longer than the per-channel
    limit is `AXL_ERR`.
  - `axl_ssh_channel_exit()` (drain, then `exit-status`, EOF, CLOSE) and
    `axl_ssh_channel_close()` (CLOSE now, queue discarded).
  - `axl_ssh_channel_set_user_data()`, `axl_ssh_channel_user_data()`,
    `axl_ssh_channel_user()`, `axl_ssh_channel_principal()` and
    `axl_ssh_channel_peer()`.
  - `axl_ssh_server_set_max_sessions()` (sshd's `MaxSessions`) with
    `AXL_SSH_MAX_SESSIONS_DEFAULT` and `AXL_SSH_MAX_SESSIONS_MAX` (both 10;
    the setter can only lower the cap), and
    `axl_ssh_server_set_channel_write_limit()` with
    `AXL_SSH_CHANNEL_WRITE_LIMIT_DEFAULT` (256 KB),
    `AXL_SSH_CHANNEL_WRITE_TOTAL_DEFAULT` (4 MB) and
    `AXL_SSH_CHANNEL_WRITE_TOTAL_MAX` (64 MB). A fair-share floor keeps
    channels whose peers stopped reading from starving the rest of the
    server-wide total.
  - The inbound rules are sshd's: a channel is confirmed with window 0 and
    granted 2 MB when the shell or exec starts, up to 10% window overrun is
    accepted, a packet over 32 KB is dropped, and a channel the server closed
    keeps its wire slot until the peer's CLOSE, so messages that cross it are
    ignored rather than fatal. The two open-failure reasons differ from
    sshd's on purpose: `RESOURCE_SHORTAGE` past the session cap and
    `ADMINISTRATIVELY_PROHIBITED` when the `open` hook refuses, where sshd
    sends `CONNECT_FAILED` for both.

- **`axl_console_device_present()` in `<axl/axl-console-device.h>`.** Whether
  a take-over console device is installed anywhere on the system, by this
  image or another. The singleton check in `axl_console_device_install()`
  sees only the calling image's own instance, since every image links its own
  copy of the library, so a second resident driver had no way to tell that
  `fbcon` (say) already holds the console. The probe asks the firmware for the
  device's handle by its exact device path, so a driver can refuse with its
  own message before anything with side effects. Covered by
  `test-console-device-hold-qemu.sh` on both arches, including a decoy
  SimpleTextOut handle with an empty device path that a prefix match would
  mistake for a take-over.

- **`axl_usb_host_controller_count()` in `<axl/axl-usb.h>`.** The number of
  `EFI_USB2_HC_PROTOCOL` handles, so a caller can tell "no USB host
  controller" from "a controller with nothing attached" -- `axl_usb_next()`
  returns NULL for both.

- **`lsusb` says why its listing is empty** instead of printing nothing:
  `lsusb: no USB host controller found` or `lsusb: no USB devices found`
  (exit 0, in list and `-t` mode alike), and `lsusb: cannot enumerate USB
  host controllers` or `lsusb: cannot enumerate USB devices` (exit 1) when
  the controller count or the device enumeration fails. The
  `usb-ids.json5` sidecar names QEMU's storage (`46f4:0001`, `QEMU USB
  HARDDRIVE`) and hub (`0409:55aa`, `NEC Corp. Hub`). Covered by
  `test-lsusb-qemu.sh` on both arches: no controller, a bare xHCI, and a
  keyboard, mouse, hub-with-tablet and storage topology with exact output.

### Changed

- **`axl prune` removes an SDK version only if install.sh installed it.** A
  version with an install.sh receipt is pruned as before; one a `.deb`/`.rpm`
  installed is skipped and named with `sudo apt remove axl-sdk-<v>` /
  `sudo dnf remove axl-sdk-<v>`. **Versions installed before receipts
  (every one so far) keep the old rule** -- pruned by their name -- so
  existing machines prune exactly as they did. `axl update`, `axl use` and
  `axl uninstall`, run from a package's copy of `axl`, refuse and print the
  package manager's command; install.sh will not extract over, select or
  remove a package's version.

- **The release archives are built by CPack, and every entry is now owned by
  `0/0` with no owner names.** The SDK, UEFI-tools and host-tools tarballs keep their names,
  their versioned top-level directory and their contents (compared file for
  file, bytes and modes, before the switch). What changes for whoever extracts
  them: every published `axl-sdk-uefi-tools-*` tarball so far recorded its
  files as owned by `runner/runner` (the CI user) and its top-level directory
  as `drwx------`, so extracting one as root on a machine with a `runner`
  user gave that user the files, and other users could not read the
  directory at all. Now every entry in every archive is `0/0` with no owner
  names, sorted by name, with the commit's timestamp, and the top-level
  directory is `drwxr-xr-x`. Two builds of one commit, by different users on
  different machines, produce byte-identical archives.
  `scripts/make-sdk-tarball.sh`, `make-uefi-tools-tarball.sh` and
  `make-host-tools-tarball.sh` are replaced by
  `scripts/make-release-assets.sh sdk|uefi-tools|host-tools` (same options),
  and `SHA256SUMS` by
  `scripts/release-sums.sh DIR`.

- **`scripts/install.sh` stages the SDK from CMake `install()` rules.** The
  prefix it produces is unchanged (compared file for file), and so is its
  command line; a reinstall still leaves unchanged files' timestamps alone.
  Two fixes came with it: an `AXL_<ARCH>_GCC`/`_GXX`/`_BINUTILS_PREFIX`
  override for the arch NOT being built now reaches the installed
  `axl-config.cmake` on every install, and a `DESTDIR` in the environment no
  longer makes the install go elsewhere (it is ignored: `--prefix` is the
  destination).

- **The pinned CMake is 4.3.6 (was 4.2.8).** Every build and test script,
  CI and the release use it (`scripts/ci-cmake.sh`); the first build after
  updating downloads it once into `~/.cache/axl-sdk/cmake/4.3.6/` and
  reconfigures each existing tree `--fresh`, saying so in one line. 4.3 is
  the first CMake whose CPack can write archives owned by 0/0 (CMP0206).
  Consumers are unaffected: the SDK's CMake package still needs only 3.20.

- **`test-net-latency-qemu.sh` no longer reads host load as a timing FAIL.**
  Its round-trip bounds (p90 under 5 ms, first exchange under 15) missed on a
  busy box with nothing wrong. It now carries qloop's witness -- how long the
  guest's QEMU waited for a CPU, read over each round-trip window
  (`cpu_wait_ms=` on every measurement line) against the same 50 ms limit,
  now `AXL_STARVE_MAX_MS` in `scripts/axl-common.sh` -- and a run whose
  failures are all timing misses in starved windows prints `UNJUDGED:` and
  exits 77. A functional failure, or a miss in a window that did not wait,
  stays FAIL. New: a `firmware/*` measurement that produced no round-trip
  figures is a FAIL (it used to pass silently), and the `NETLAT_TEST_*`
  knobs the new `test-net-latency-starved-qemu.sh` drives it with are refused
  outside a restricted run. The suite carries the new verdict: `run-one.sh` retries an
  UNJUDGED test and reads UNJUDGED only when no attempt judged;
  `run-integration.sh` names and counts it apart and exits 3;
  `release-suite.sh` re-runs it alone and certifies only a judged PASS (still
  UNJUDGED alone: exit 3, no stamp, in `--ci` too).

- **`verify.sh`'s quiet slot (`qloop`) no longer reads host load as a timing
  FAIL.** AxlTestLoop's driver idle-budget group fails a bound only if every
  judged attempt missed it, with at least two judged; a miss in the only
  judged attempt reads UNJUDGED and the row names the bound. And the harness
  now measures how long the guest's QEMU waited for a CPU (schedstat run
  delay, `TEST_VCPU_STARVE_FILE`): a FAIL made only of named timing misses
  while that exceeded 50 ms reads UNJUDGED with the figure; a leak, a stall
  or any other failure stays FAIL. The figure is on every qloop row.

- **AxlSsh's two authentication caps send sshd's text: "Too many
  authentication failures"** (OpenSSH auth.c:343), for the password cap and
  the 20-request cap alike, where they sent "too many authentication
  failures" and "too many authentication requests". The reason code stays
  RFC 4253's 14 (NO_MORE_AUTH_METHODS); sshd sends 2 for everything. Since
  the DISCONNECT is now delivered, this is what ssh(1) prints.

- **In driver mode, `axl_defer` no longer yields to the firmware between
  hops (`<axl/axl-defer.h>`, `<axl/axl-loop.h>`).** Deferred work keeps a
  driver tick going as a busy idle source does: work a deferred callback
  defers runs on the tick's next pass, at `TPL_CALLBACK`, for up to the
  tick's budget (5 ms of a busy foreground's tick by default, up to nine
  tenths of the period while it waits), instead of a whole period later.
  - Who notices: a driver that split slow work into deferred pieces so that
    co-located `TPL_CALLBACK` drivers (MNP, TCP4) run between them. Those
    pieces now run back to back within the budget. A one-shot timer
    (`axl_loop_add_timeout`) between pieces yields in most ticks, but not in
    one idle-extended past the firmware's timer interrupt; a driver budget of
    0 is the strict yield, and keeps the old behaviour.
  - Why: sshd's channel flush defers its transport flush, so every SFTP
    reply waited a tick. A one-request-at-a-time download (`sftp -R 1`) went
    from 1.8 to 3.2 MB/s on aarch64 QEMU and from 1.5 to 3.2 MB/s on x64
    e1000; bulk transfers are unchanged.

- **AxlSsh sends `WINDOW_ADJUST` on OpenSSH's rule**: once the inbound
  window is more than three maximum packets (96 KB) below its 2 MB size,
  where it waited for more than half to be used. A peer streaming data now
  sees 128 KB every fourth 32 KB packet instead of ~1 MB every 33; nothing
  else changes on the wire. Measured: no throughput difference under QEMU
  user-net, which caps a connection near 35 KB in flight -- the benefit at
  a high bandwidth-delay product is OpenSSH parity, not measured here.
- **sshd's `sftp` input is paced by the session.** The SFTP channel runs in
  `AXL_SSH_CHANNEL_WINDOW_ON_CONSUME` and the session reports each request
  as it dispatches it, so a session that is yielded or behind on its
  replies stops its client after one window instead of buffering what the
  client sends. `SftpServer.efi`'s interface is now version 2 (see
  Breaking (packaging)).

- **Queued deferred work no longer waits for the 10 ms poll tick.**
  `axl_defer()` promised the next loop tick, but the queue was drained only
  at the start of an iteration, so work a deferred callback queued sat in
  the ring while the loop blocked until the poll timer or an unrelated
  event (a loop with an idle source never blocked, so work queued there
  did not wait). The loop now blocks
  only while the queue is empty, and runs such work on the very next
  iteration. **A deferred callback that re-queues itself forever now keeps
  a core busy** (it used to run once per 10 ms tick): use a timer for
  periodic work. Loops attached with `axl_loop_attach_driver()` are
  unchanged: they never block, and run such work on their next driver
  tick.
- **`sshd` names the address it serves on.** The launcher's line is now
  `sshd: serving the UEFI Shell on 10.0.2.15 port 22` (was `... on port
  22`), the driver's log line `serving the UEFI Shell on 10.0.2.15 port 22
  (console 80x25)`, and `sshd status` says `sshd: running on 10.0.2.15`
  (was `sshd: running`); with several NICs addressed, each address,
  comma-separated. A script matching the old lines must change.
- **The `sshd.efi` x64 RELEASE size limit is 237,568 B (232 KiB)**: the
  engine's DHCP race and embedded-driver candidates bring x64 RELEASE to
  235,008 B (aa64 214,030 B), and the limit is that rounded up to the next
  2,048 B plus 2,048 B. Before them it was 235,520 B (230 KiB), up from
  215,040 B: first to 219,136 B for the start-up diagnostics above (217,088
  B), then, by owner decision 2026-10-21 ("don't worry about the size limit
  for now"), for `sshd`'s own driver sweep -- netload's engine with its
  companion-driver loader, which brings in the JSON5 sidecar reader. x64
  RELEASE measures 232,960 B with it (aa64 211,982 B); the limit is that
  rounded up to the next 2,048 B step plus 2,048 B of headroom
  (`test-efi-pack-release-qemu.sh`).
- **CI runs the QEMU integration suite on dispatch only; a push runs the
  cheap jobs.** A push to `main` now runs `plan`, `gcc x64`, `gcc aa64` and
  `clang-tidy`; `QEMU integration (full suite)` runs on `workflow_dispatch`
  (`gh workflow run ci.yml --ref main`, or `cut-release.sh --ci-gate`). A
  release is certified by a dispatched run whose suite job went green on the
  release commit or its release-only parent, or by a complete local run of
  the new `scripts/release-suite.sh` -- the same steps as CI's integration
  job, and the only writer of the release stamp; `run-integration.sh` no
  longer writes it -- together with a green push run of the three cheap jobs
  on that commit. `cut-release.sh` now REFUSES when nothing certifies the
  commit (normal flow and `--resume`), deciding before the version bump;
  `--ci-gate` dispatches and waits, and the new `--tag-untested` overrides
  loudly and is recorded in the release notes. It also waits for the
  released commit's push run to finish first. The gate names its jobs,
  examines every green run at a commit, reports "could not check" (exit 2)
  and "still running" (exit 3) distinctly, and names a cancelled run. A push
  no longer cancels a running dispatch, and a `[release-cut]` push cancels
  nothing. `scripts/check-main-ci.sh` reports a push green on the cheap
  jobs, walking back from a docs-only or release tip. Design:
  `docs/AXL-CI-Release-Speed-Design.md` §14.

- **`netload`'s default driver directory is beside `netload.efi`.** It is
  `<dir of netload.efi>\drivers\<arch>`, then `...\drivers`; only when
  neither exists does it fall back to the volume root's `\drivers\<arch>`
  and `\drivers` (a flat stick, where the paths coincide). A release
  tarball's versioned directory copied to a stick therefore works without
  `--dir`, which still overrides.

- **The console take-over (`axl_console_device_install()`) receives standard
  error too.** Its handle now carries `gEfiStandardErrorDeviceGuid` beside
  `gEfiConsoleOutDeviceGuid`, so ConSplitter fans `gST->StdErr` -- every
  `axl_printerr()` -- to it as it does to a screen in `ErrOut`, and uninstall
  removes the tag with the rest. A take-over (not `passthrough_local`) moves
  the screen off StdErr with ConOut: on firmware whose `ErrOut` lists the
  display, each screen console it evicts (one carrying a GOP or UGA) loses its
  StdErr tag too, and gets it back on uninstall, so an error line is drawn
  once, not a second time over the take-over's picture. Uninstall puts each
  screen's ConOut tag back first, in its own call, so a StdErr tag that came
  back meanwhile (a reconnect) cannot keep the screen out of ConOut. Every
  other StdErr device (the serial terminal) keeps its tag. A tool's error line
  (`sshd -T -x bogus`) used to reach the serial port and not an `sshd`
  session; it now reaches both, once each.
- **`axl_ssh_server_load_authorized_keys()` reads UTF-16LE files.** A
  file starting with the UTF-16LE byte-order mark -- what the UEFI Shell's
  `echo ... > file` and `edit` write -- is converted to UTF-8 before its
  lines are read, and a UTF-8 BOM is dropped; such a file was refused as
  malformed before. UTF-16 that does not convert is `AXL_INVALID`, the whole
  file refused as for any malformed line. Running out of memory while
  reading or decoding the file is `AXL_ERR`; `AXL_NO_RESOURCES` still means
  only "more than 16 keys".
- **`lsusb` exits 1 when a `-d`/`-s` filter matches no device** (it exited
  0), printing nothing -- usbutils' behaviour.

- **`usb-ids.json5` names `0627:0001` `QEMU Tablet`** (was `QEMU USB Mouse`),
  the usb.ids name Linux lsusb prints. QEMU gives its keyboard, mouse and
  tablet that one ID, so no name fits all three.

- **The console VT encoder sends `?` for a codepoint a terminal would not
  draw in exactly one cell, on a one-cell-per-codepoint console** -- a wide
  (CJK) glyph, a combining mark, a C1 control. This reaches every consumer of
  `AxlConsoleVtEnc` and of `axl-console-mirror` whose producer is the console
  device or the tap (both report `AXL_CONSOLE_CELLS_ONE_PER_CODEPOINT`):
  `sshd` sessions and browser terminals alike now show `?` where they showed
  the glyph. The console's grid cannot hold such a codepoint -- a UEFI
  console counts every codepoint as one cell (GraphicsConsole widens a
  character only after a `WIDE_CHAR`, which the Shell never sends), and the
  local GOP shows nothing for them either (its font has no CJK) -- so the raw
  glyph slid the terminal's grid off the console's: after the Shell redrew a
  line holding one (its scrollback), an `sshd` session gained blank rows and
  everything below moved. EDK2's TerminalDxe sends its non-UTF-8 terminals
  `?` for a character they cannot show; this is the same rule. Under
  `AXL_CONSOLE_CELLS_WIDTH_RESOLVED` (`axl_vterm_new`, re-encoded) the glyph
  goes out as it is and the encoder follows its width; a C1 control is `?`
  under either rule. A sequence that is not well-formed UTF-8 (an overlong
  form, an encoded surrogate, a value past U+10FFFF, one cut short) is one
  `?` too, where it went out raw and a terminal drew one to four
  replacement characters for it.

- **`axl_console_screen_snapshot()` writes colours 0-15 in their 16-colour
  form** (30-37/90-97, 40-47/100-107) rather than as 38;5;N / 48;5;N;
  16-255 keep the 256-colour form. Any terminal renders the two the same,
  so a repaint looks as before, but the bytes differ: a consumer that
  compares snapshot output byte for byte (a golden) sees the change. No API
  or ABI change.

- **`axl_console_device_uninstall()` returns `int` and never frees the
  device under a call in flight** (it returned `void`). The device counts
  the firmware's calls into its SimpleTextOut, SimpleTextIn/InEx and pointer
  proxy; while one has not returned -- a `TPL_CALLBACK` tick that preempted
  the Shell part-way through its output, or an uninstall from inside an op
  callback -- uninstall changes nothing and returns `AXL_BUSY`, to be called
  again later. `AXL_OK` when the device is gone (and for NULL),
  `AXL_INVALID` for a handle that is not the installed device, `AXL_ERR`
  when the firmware would not let go (the instance is leaked, as before,
  and the console stays taken; it says so in a warning). The result is
  `AXL_WARN_UNUSED`, so a call that ignores it now draws
  `-Wunused-result`: anything but `AXL_OK` means the device is still
  installed and still calls into the ops' target, which must stay alive --
  and the image holding it loaded -- until a later call returns `AXL_OK`.
  A caller that can run from a timer or loop callback retries on
  `AXL_BUSY`. fbcon does, and on `AXL_ERR` it keeps its terminal, logs an
  error and refuses to unload.

- **The console device's input calls report a full key ring.**
  `axl_console_device_inject_key()` and `_ex()` return `AXL_BUSY` where they
  returned `AXL_ERR`, so "try again" is told apart from "this device takes no
  input". `axl_console_device_inject_text()` returns `AXL_BUSY` where it
  returned `AXL_OK` while silently dropping every key past the 63rd, and now
  stops at a whole character or sequence rather than mid-way.
  `axl_console_tap_inject_text()` shares the decoder: it stops the same way
  and returns `AXL_ERR` (its documented full-ring code) where it returned
  `AXL_OK`.

- **A key the full ring refuses still fires the guest's key notifies.** An
  injected key -- `axl_console_device_inject_key()`/`_ex()`, the tap's
  `inject_key()`/`_ex()` under `input_capture`, and a physical key the
  device's read loop forwards -- runs every notify registered for it even
  when the 63-key ring is full and the key itself is dropped, as a keyboard
  driver runs them on the key press before it looks for room (EDK2
  TerminalDxe's `EfiKeyFiFoInsertOneKey`). A Ctrl-C behind type-ahead into a
  command that never reads the console -- a running script -- now breaks it;
  before, its notify never fired. The return codes are unchanged
  (`AXL_BUSY`; the tap's `AXL_ERR`), but offering a refused key again now
  fires its notifies again, so do not retry a notify chord. A text unit the
  ring cannot take is still not pressed at all, and fires nothing.

- **A call that reaches the console device after its uninstall reports the
  device gone.** Such a call -- one the firmware had already dispatched to a
  method when the uninstall freed the instance -- touched nothing before and
  still does, but it returned `EFI_SUCCESS` (or `EFI_NOT_READY` for a key
  read) as if it had worked. Every method of the device's SimpleTextOut,
  SimpleTextIn/InEx and pointer proxy now fails with a status its spec
  defines: `EFI_DEVICE_ERROR`, except TestString (`EFI_UNSUPPORTED`) and
  RegisterKeyNotify/UnregisterKeyNotify (`EFI_INVALID_PARAMETER`).

- **Resident code no longer intercepts Ctrl-C by default.** With no
  `axl_loop_set_intercept_break()` call, a loop intercepts only in the
  foreground: an application image's loop that `axl_loop_attach_driver()`
  does not drive (unchanged). A driver-attached loop does not, and neither
  does any loop a DRIVER image creates, attached or not -- including the
  short-lived loop of `axl_wait_ms()` and the other sync waits and sync
  TCP/UDP/DNS wrappers. `axl_loop_intercept_break()` reports that effective
  value, and detaching an app's loop restores the foreground default. An
  explicit call still wins everywhere. The library's internal break poll
  under long operations is skipped in a driver image too. The trade-off: a
  driver whose entry point blocks in a sync wait can no longer be aborted
  with Ctrl-C; bound it with a timeout or an `AxlCancellable`. No in-tree
  driver relied on a Ctrl-C quitting its loop: fbcon already opted out, and
  for every other resident loop the quit was the bug above.

- **Load options set through `axl_driver_set_load_options()` (and the
  `axl_driver_ensure*` `load_options` argument) live only for the image's
  entry point.** Once `StartImage` returns, the loader clears the image's
  `LoadOptions` and frees its copy, so a driver reads its options in
  `DriverEntry` and copies what it needs later; every in-tree reader already
  did. They used to stay until `axl_driver_unload()`.

- **A KEXINIT in an authenticated SSH session now rekeys instead of ending
  the connection.** Before authentication it still ends it. The rules follow
  OpenSSH 9.9p1: connection-layer messages keep being processed during an
  exchange, and an out-of-place transport message draws UNIMPLEMENTED rather
  than a disconnect.

- **An idle AxlSsh connection is now ended by default.** Without a call to
  either setter above, an authenticated connection with no channel in use
  is closed after 300 s, and a peer that stops answering is closed about
  four minutes after it was last heard (probes every 60 s, three
  unanswered). sshd's defaults are both off; these are on so that an
  embedded server does not hold its few slots for dead peers. A stock
  `ssh`, `ssh -tt` or `ssh host cmd` user sees no difference: ssh(1)
  answers every probe and an open session is in use. Call
  `axl_ssh_server_set_unused_timeout(s, 0)` and
  `axl_ssh_server_set_client_alive(s, 0, 0)` for sshd's behaviour. **This
  is not a change to released behaviour**: the AxlSsh server is on `main`
  and in no release (4.7.3 predates `<axl/axl-ssh-server.h>`), which is
  why it is here and not under a breaking heading.

- **Large TCP sends are paced and polled, and on a LAN are ~100x faster.** A send is
  handed to the firmware in pieces (`AxlTcpPacing.chunk_bytes`) with a poll
  before each Transmit, and a loop with a send pending polls the firmware
  on every pass through a busy idle source. Before, handing EDK2's TCP a
  large buffer made it burst segments the firmware TX path dropped (iPXE's
  SNP loses a Transmit between polls; MnpDxe drains one frame per 10 ms),
  and a 1 MiB HTTP GET took 7-10 s on QEMU's sub-millisecond link; it now
  takes about 0.06 s. A single send now moves at most about `chunk_bytes`
  per round trip, so a distant peer is no faster -- about the same at
  100 ms of RTT -- and beyond roughly 120 ms the default is SLOWER than
  before (raise `chunk_bytes` for such a peer). The costs: **while a send is
  pending the loop does not block**, until the send retires or has made no
  progress for `idle_backoff_ms` -- one core stays busy for as long as a
  slow reader keeps a send moving, and a serial Ctrl-C (a 0x03 keystroke)
  is read only once that polling stops: delayed, not lost, while the
  Shell's break flag is still checked every pass. Each sending loop takes
  one source-table slot, and a driver-mode tick runs up to its driver
  budget (5 ms by default) longer for the same span.

- **AxlSsh coalesces its sends and pauses a peer that stops reading.** A
  connection keeps at most one TCP send in flight and every packet sealed
  meanwhile leaves in the next one (RELEASE: x64 61.4 -> 7.8 us per
  pipelined round trip, aa64 277 -> 53.5), and the padding RNG is pooled,
  one firmware call per 256 bytes. Past 128 KiB queued to send the server
  stops parsing and reading that connection -- the peer's TCP window
  closes, nothing is dropped -- and reads again once the queue is under
  64 KiB. A paused peer that half-closes is not noticed until it reads
  again.

- **The firmware never holds a caller's send buffer.** AxlTcp copies each
  piece of an `axl_tcp_send_async()` into a per-socket buffer (one piece,
  8 KiB by default) before handing it to the firmware, so a buffer is the
  caller's again the moment its callback runs, whatever the status.
- **Cancelling a send stops it at a piece boundary.** A send still queued is
  dropped whole (`AXL_CANCELLED`, 0 bytes). The ACTIVE send stops arming
  pieces and reports `AXL_CANCELLED` at once, while the piece the firmware
  already holds goes out on its own and holds back the next send until it
  completes; a send whose last piece is already armed reports `AXL_OK`. The
  connection stays usable either way.
- **`axl_tcp_close()` is abortive exactly when it would drop accepted
  bytes**: a queued send, a partly-armed active send, or a stream some
  earlier send already cut short. A close whose only outstanding send is
  fully armed now stays graceful (FIN) and retires that send `AXL_OK`; in an
  abortive close it is retired `AXL_CANCELLED` with its whole size counted.
- **`axl_memcpy()` and `axl_memmove()` are the toolchain's `memmove`, not
  byte loops** -- ~12x faster on x64 and ~20x on aa64 for 8 KiB copies as
  measured (x64 ~4.2 -> ~49 GB/s, aa64 ~0.48 -> ~9.5 GB/s; `memmove` measured
  no slower than `memcpy`). `axl_memcpy` now copies overlapping regions
  correctly in BOTH directions: the byte loop happened to handle `dst < src`,
  and AxlArray's remove paths and AxlLog's table removals (now `axl_memmove`)
  relied on it, as consumer code may.
- **Integration runs fail on an unexpected `AXL_DEBUG_ASSERT`.** The asserts
  log and continue, so a broken invariant never failed a test by itself;
  `test_count_results` now fails the run on any marker a suite did not
  declare in `TEST_EXPECTED_ASSERTS` (exact counts, which double as the
  gate's control).

- **The login-grace audit line now carries a REASON when the connection was
  still waiting its turn.** `Timeout before authentication for connection
  from A port P` is unchanged for a peer that simply sent nothing -- to the
  byte -- but a connection the reaper takes while it is still QUEUED now
  ends `... after waiting N ms behind another connection's authentication
  hook`, or `... after waiting N ms in the authentication queue` when no
  hook was on the stack and it was merely behind someone who had waited
  longer. That is the one state where the reap is the server's doing rather
  than the peer's, and the line said nothing about it. **This is observable
  output**, so a script matching the old line with a trailing anchor needs
  the new suffix; one matching a prefix does not. Queued timeouts are also
  a separate kind for the audit log's rate limiter (five kinds to eight,
  with the hook watchdog's two), so an ordinary timeout can no longer take
  the window that would have carried the first queued one.

- **`scripts/lint.sh` now lints `test/integration/*.c`.** The 60 guest
  fixtures were the last C in the repo no clang-tidy pass could see -- 59 of
  them were not in the compile database at all, because nothing the lint
  build ran compiled them, and a file the database does not carry is
  analysed under a sibling's interpolated compile command -- measured, not
  the clean skip first claimed here. They join the
  existing `bugprone-*` pass beside `test/unit/` and `tools/`, fixed the way
  `tools/axl.c` was: with a build target (`integration-fixtures`,
  objects only, no links) rather than an exclusion. The full config over
  them is 10 findings, all analyzer noise of the kind already waived for
  `tools/` -- `AXL_EMBED_SIZE`'s linker-symbol subtraction, and the libc
  fixtures' deliberate `open(NULL, O_RDONLY)`. Side effect worth knowing:
  those TUs also joined the `clang -Wall -Wextra` pass, which selects from
  the database (366 -> 426 TUs, zero findings). Cold, the added cost is
  inside the run-to-run variance of a lint run; warm it is +1.0 s on 10.6 s.
  Five real findings came out of it, all
  `bugprone-assignment-in-if-condition` in `ssh-server-selftest.c`, all
  fixed rather than waived -- no other C in the tree carries that idiom.

- **`axl_ssh_auth_complete()` refuses a `banner` that is not valid UTF-8,
  and treats `""` as no banner** rather than sending an empty
  `USERAUTH_BANNER`. Same RFC 4252 §5.4 field as
  `axl_ssh_server_set_banner()`, so the same two rules on both paths. Note
  that a PEER can trigger the new refusal: the `user` a hook receives is the
  peer's bytes and is not checked for UTF-8, so an application that builds a
  banner from it can get `AXL_INVALID` for a name the peer chose. The
  request is still pending in that case -- complete it again without the
  banner. **This is not a change to released behaviour**: `axl_ssh_auth_complete()`
  is on `main` and in no release (4.7.3 predates it), which is why it is
  here and not under a breaking heading.

- **AxlSsh opens `session` channels when channel hooks are installed.**
  Until `axl_ssh_server_set_channel_ops()` is called nothing changes: every
  `CHANNEL_OPEN` is still refused with `UNKNOWN_CHANNEL_TYPE`. With hooks
  installed, a channel open of any other type (`direct-tcpip`, `x11`,
  `forwarded-tcpip`) is refused the same way and **the connection stays up**,
  so `ssh -L`, `-W` and `-J` fail on that forward instead of ending the
  session. The open-failure message now has an empty description, so
  ssh(1) prints `open failed: unknown channel type: ` (the 44-byte reply
  frame replaces a 60-byte one).

### Fixed

- **The CMake package's header tracking works on CMake 3.20.x.** It passed
  gcc `-MP`, whose phony header targets CMake 3.20 rewrites as
  `header.h::`, so the first rebuild after editing any header failed --
  Ninja with "depfile mentions ... as an output", make with "has both : and
  :: entries". The package no longer passes `-MP` (neither generator needs
  it: CMake writes its own phony entries, and Ninja ignores a depfile input
  that has gone; a deleted header is tested under both). Found by running
  the package's own test under CMake 3.20.6, which it now does on every run
  alongside the pinned CMake, together with `sdk/examples`.

- **A `.efi` no longer carries a COFF string table.** objcopy's
  ELF-to-PE step stored a section name over eight bytes (aa64's 9-byte
  `.rela.dyn`; a C++ image's `.eh_frame` and `.gcc_except_table`) in a
  string table after the last section and pointed the COFF header's
  `PointerToSymbolTable` at it, with zero symbols. The PE/COFF spec says an
  executable image has no string table and truncates a long section name to
  eight bytes; `pe-set-debug`, which every image goes through (the SDK
  build, `axl-cc`, the pack wrap), now does exactly that. An aa64 C image is
  14 bytes smaller (a C++ image on either arch loses its table too) and its
  relocation section is named `.rela.dy`; nothing loads a section by name
  (the C++ unwinder finds its table by the `__eh_frame_start` symbol).
  `check-reloc-coverage`, which looked the relocation section up by its ELF
  name to choose its diagnosis, matches the eight-byte name. Every
  section's bytes are unchanged except the build id in `.dbgdir`, which
  covers the shorter file.
  `check-pe-stripped` now gates aa64 images as well as x64 ones.

- **The JSON writer and `axl_json_escape_string` escape control characters
  instead of dropping them.** Every byte below 0x20 except `\t`, `\n` and
  `\r` was silently left out of a string -- an ESC, a U+0000, a form feed
  -- though `axl_json_escape_string`'s own docstring said it escaped them,
  and a test pinned the drop. They are `\u00XX` now (RFC 8259 §7), keys and
  values alike, counted and NUL-terminated. Output that held such a byte
  changes; `axl_json_escape_string` needs up to six bytes for each.
- **A connection-per-request client could exhaust a loop's event sources.**
  AxlTcp held one loop source per deferred graceful close until the
  firmware completed it (past TIME_WAIT), so a client opening a connection
  per request at ~1 ms a round trip ran into `AXL_MAX_SOURCES`. One sweeper
  timer per loop now finalizes completed closes; `axl_loop_free` still
  reports closes pending on a freed loop.

- **Security: the HTTP response cache served auth-required routes to anyone,
  and every refused request leaked the middleware's response state.** Both
  in `dispatch_request`, both reachable remotely without credentials:
  - With `axl_http_server_use_cache`, the cache was consulted BEFORE
    authentication. Once an authorised request had filled it, an
    auth-required route's body went to every caller, 200. Authentication
    now runs first, and only GET responses of open routes are cached: an
    authenticated route never is (the key holds no identity), and neither
    is any other method (the key holds no body, so a repeated POST got the
    first one's answer without its handler running).
  - The 404, 401/403 and cache-hit paths returned without freeing what the
    middleware had set on the response -- a header table per refused
    request, 14 allocations (920 B) with a four-header security middleware.
    Anyone who can reach the port could exhaust the heap. Streaming-upload
    routes, which run the middleware on their own, leaked it the same way
    on every exit, the refused (401) upload included. Every exit past the
    middleware now frees it, and the 404/401/403 -- and a completed upload's
    response -- carry the middleware's headers (security headers belong on
    errors too), minus any Connection / Content-Length / Transfer-Encoding
    it set, which would contradict the response's own framing.
  - An upload handler that answered with `axl_http_response_set_static`
    had that static body `axl_free`d once the response was sent (or the
    connection reset).
  - A response whose headers did not fit the 2 KB header block ran past the
    stack buffer (the length arithmetic took snprintf's would-be length);
    with middleware headers on unauthenticated errors that was reachable
    too. Such a response is now a 500 with no body.
    `test-http-error-leak-qemu.sh`, both arches.

- **`axl_tls_server_set_cert` leaked a node per HTTPS server after the
  first.** It re-attached the certificate with `mbedtls_ssl_conf_own_cert`,
  which appends to the global TLS config's key/cert list and frees nothing:
  every `axl_http_server_use_tls` after the first grew it by one node (24 B)
  that was never released, and every handshake walked the list. A consumer
  that rebuilds its HTTPS server (a configuration re-apply) leaked one per
  rebuild. The certificate is now attached once: every node pointed at the
  same certificate and key, which are re-parsed in place, so later calls
  need no node at all. (Freeing the list instead would pull a node out from
  under a handshake in flight, which holds a pointer to it.)

- **Replacing the HTTPS certificate on a live server was unsafe.**
  `axl_tls_server_set_cert` freed the one global certificate and key and
  re-parsed them in place: a certificate or key that did not parse left the
  server with neither -- every later handshake failed until a good one was
  set -- and anything still using the old pair read freed memory. A valid
  certificate with another certificate's valid key was accepted, with the
  same result. Each call now builds a complete credential (config,
  certificate, key, checked to be a pair) and swaps it in only on success; every connection holds a reference to the credential
  it was accepted under until it is freed. `axl_tls_accept` without a
  certificate now returns NULL instead of a context whose handshake fails.
  `test-tls-rekey-qemu.sh`, both arches.

- **`axl_http_server_set_route_ttl(s, path, 0)` was ignored.** The TTL is
  stored as the hash value itself, so 0 read back as "no override" and the
  route was cached for the server default. A TTL of 0 now means the route
  is never cached. `test-http.sh`.

- **A restage or unstage during a staged upgrade's commit grace defeated
  the trial.** `axl_service_start_staged` waits the grace period with the
  candidate already serving, and its handlers -- an `/upgrade` endpoint --
  could stage or unstage meanwhile. The promotion then acted on whatever
  `P.new` held: a restage made an UNTRIALLED image P (the trialled one
  lost), and an unstage left `promote:swap` recorded, so the next start
  reported the good candidate ROLLED_BACK. `axl_service_stage` and
  `axl_service_unstage` now answer `AXL_BUSY` while an upgrade is in flight,
  and the promotion re-keys `P.new` before the copy and before the swap: a
  `P.new` changed past the API is not promoted, and the next start trials
  it. `axl_service_last_upgrade` answers `AXL_BUSY` in flight (it held the
  previous attempt's verdict), and the outcome is recorded before the record
  is cleared, so a reader never sees the stale verdict afterwards.
  `test-service-stage-grace-qemu.sh`, both arches.

- **File and path operations no longer pile up memory in the UEFI Shell.**
  Under the modern Shell every AXL open, stat, delete, mkdir, directory
  listing, `axl_fs_path_canonical`, `axl_volume_enumerate` and
  `axl_get_current_dir` went through `EFI_SHELL_PROTOCOL` calls whose
  results the Shell parks on a list it frees only when the CURRENT SHELL
  COMMAND ends. A short command got it back; an app looping for hours, or a
  resident driver (an SFTP server, a service) whose calls park onto
  whatever command is current while the Shell sits at its prompt, grew
  without bound -- 25 pages per 400 absolute reads, 50 per 400 relative
  ones, 175 per 400 relative mkdir+rmdir, measured on both arches. AXL now
  resolves paths itself through the Shell's map (`GetDevicePathFromMap`,
  which parks nothing), reproducing `OpenFileByName`'s resolution string for
  string; keeps the current directory in a cache that re-checks itself
  against the Shell's `cwd` variable on every use; and finds a volume's
  `fs<n>` name by probing `FS0:`..`FS63:` through the map: 0 pages per 400
  of every operation. Every answer pinned is unchanged --
  map names in any case and alias, relative paths, `..`, 8.3 names, missing
  file vs missing volume error codes, the Shell's own quirks (`fs0:a` names
  the root) -- and is pinned against what the Shell itself answered by
  `test-shell-buffer-growth-qemu.sh`. The EFI 1.x shell and no-shell paths
  are untouched. A few rare cases still ask the Shell (and park), and three
  narrower ones the checks cannot see are listed in "Under the modern
  Shell, a path operation costs the Shell nothing" in `src/fs/README.md`.
- **An image gives the C library's heap back when it exits.** Since 4.2.0
  newlib's `malloc` (and so `operator new`) has grown into a page region AXL
  takes from the firmware, and nothing returned it. UEFI does not reclaim
  an image's page allocations when it unloads, so every launch of an image
  that had called `malloc` left 1 MiB (256 pages) of boot-services memory
  behind until the next reset. That was every C++ image, not only ones that
  allocate -- libsupc++'s emergency-pool constructor mallocs before `main`,
  and on a `--no-eh-frame` image it is the only thing that does -- plus any
  C program using `malloc`, `strdup` or stdio, and every load/unload cycle
  of such a driver. The region is now freed as the very last step of
  teardown: application exit, `--minimal-runtime` exit,
  `axl_driver_cleanup` and a service driver's unload, piece by piece as it
  was allocated. Cost, measured on both arches: 48-64 bytes of `.text` in an
  image that never mallocs; 288-384 bytes of `.text` and ~550 of `.bss` (no
  file bytes) in one that does; the file grows by 0 or one 512-byte block.
  That includes a driver whose entry exits with an EFI error through
  `axl_exit_status` (EDK2 unloads it without calling its unload), whose
  destructors now run too -- unless a child image it started is still
  running, where that exit cannot unload it. **What to know:** `axl_driver_cleanup` must now be the last
  thing a hand-written driver entry or unload does -- nothing after it may
  call `malloc`, `free` or `new`, including the destructor of a C++ local
  still in scope -- and an `AXL_SERVICE_DRIVER` teardown must not call it.

- **`axl_exit` from a callback while a child image runs no longer
  deadlocks.** While an image this one started (`axl_image_run`,
  `axl_driver_start`, a Shell command, a driver connect) is running, the
  firmware refuses `gBS->Exit` for this image, and `axl_exit` -- which must
  not return -- spun at callback TPL, starving the child: the machine hung.
  The exit is now deferred: the calling callback is abandoned (its dispatch
  returns to the firmware), the child runs to completion, and the exit
  happens when the call that started the child returns, from that caller's
  context. Applies to apps and drivers alike. A callback of an event made
  directly through the firmware (`AXL_ALLOW_UEFI`) is not covered.

- **A service whose setup exits with an EFI error no longer leaves its
  protocol behind.** `AXL_SERVICE_DRIVER` publishes the service GUID before
  setup runs; an `axl_exit_status` with an error from setup had EDK2 unload
  the image without removing it, leaving an interface pointer into freed
  memory for the next lookup. The entry now undoes the publication (and
  frees the loop and config) on that exit.

- **`install.sh` stages under its build lock, and atomically.** It released
  the build-tree lock before copying out of that tree, so a concurrent run
  could stage a half-written archive; and it copied in place, so a test
  linking from the stage while another run refreshed it could read a
  partial file. The copies now happen under the lock, and every changed file
  lands by rename. Unchanged files keep their mtime, as before.

- **A `--no-eh-frame` image no longer carries libsupc++'s emergency
  exception pool.** It could never be used there (a throw halts), yet its
  constructor malloc'd before `main` in every C++ image -- in one that
  otherwise never allocates, that alone committed the C heap and linked
  newlib's allocator. A minimal `--no-eh-frame` image is ~15 KB smaller
  (x64 63,488 -> 48,128 bytes; aa64 66,062 -> 51,726) and takes no C heap.

- **A DEBUG (`AXL_MEM_DEBUG`) driver's unload releases AxlMem's free
  quarantine.** Only the leak report drained it, and a plain driver's
  unload prints none, so up to 64 KiB of freed pool outlived every unload.

- **`run-integration.sh` restages the SDK before running a test that reads
  it**, so a `src/`-only edit is measured rather than the previous staged
  build (its stage check compares only public headers). It runs
  `install.sh --arch all --cpp` (~14 s when nothing changed) only when a
  selected test uses `test_sdk_dir`, and never under `--no-build`.

- **`check-libc-overlap` can no longer fail unsatisfiably on a staged
  archive.** It judged a staged `libaxl.a` against every file under `src/`,
  so editing `src/cxxrt/` or a README after staging failed it for good. It
  now uses what builds the archive (`--print-staged-inputs` lists it).

- **`run-qemu.sh` refuses a UNIX socket path it cannot bind, naming the
  setting to change.** A socket path is capped at 107 bytes (`sun_path` is
  108 with the NUL). A long `AXL_QEMU_TMPDIR` made QEMU refuse
  `monitor.sock` with one line in its own log, so `--screenshot` runs
  produced no PNG and a screenshot suite read as a render regression. The
  per-run sockets a run will use (`--screenshot`, `--mount`) and the
  caller's `--monitor-socket`, `--qmp-socket` and `--serial-socket` are now
  checked before anything is created, and an over-long one exits 1 with
  the knob, the length and the limit. `--help` gives the bound (an
  `AXL_QEMU_TMPDIR` of at most 75 bytes). The integration runner checks a
  caller's `AXL_QEMU_TMPDIR` once, before building, against the deeper
  per-test path (at most 55 bytes), and `test_setup` checks the same for a
  single test.

- **An interrupted `axl_tcp_recv` no longer leaves its Receive armed in the
  firmware.** When the call's own loop returned before the receive finished
  -- a Ctrl-C, which that loop intercepts, or anything else that quit it --
  `axl_tcp_recv` returned `AXL_ERR` but left the firmware's Receive token
  queued, pointing into the caller's buffer (often a stack frame about to
  be reused): the next segment to arrive was written into it, and the
  socket's next receive could not get it. The receive is now taken down
  before the call returns -- its loop sources removed and the token
  cancelled -- so nothing is written after the call, and a segment that
  arrives later goes to the socket's next receive. If the receive completed
  in the instant before the cancel, the call returns `AXL_OK` with those
  bytes rather than dropping them.

- **An async receive's loop sources are removed from the loop that holds
  them.** `axl_tcp_close` and a re-arm removed a receive's sources from the
  socket's single "async loop", which every operation overwrote, and source
  ids are unique across loops, so removal from any other loop silently did
  nothing and the source stayed registered (and could fire) after close.
  Three ways in: a send on another loop than the receive's; a receive
  callback whose `axl_tcp_recv_async` onto another loop failed (a full
  source table) and which then returned `true`; and a re-arm without a
  cancellable, which left the previous receive's cancel source registered
  (it could cancel the NEW receive). The receive now records its own loop,
  a failed `axl_tcp_recv_async` leaves the receive's callback, buffer and
  loop untouched (so a callback returning `true` after one keeps its
  receive), and a re-arm removes the old cancel source. The transmit
  linger likewise begins only for a receive on the send's loop, as
  documented; a receive on another loop used to start one.

- **A service whose teardown fails stays whole, and the next stop retries
  it.** When an `AXL_SERVICE_DRIVER` teardown returned non-OK, the unload
  stub refused the unload (`EFI_ABORTED`, so the image stayed resident) but
  still freed the loop, uninstalled the service protocol and forgot the
  service. Status then read "stopped" for a resident image, and a second
  unload found no service, skipped teardown and returned `EFI_SUCCESS`, so
  the firmware freed the image under whatever the teardown had failed to
  release -- a console device still installed, for one: a use-after-free.
  A failed teardown now changes nothing but the loop's tick: the service
  stays published (status reports it stopping; `axl_service_stop`, the
  Shell's `unload` and `axl_service_reload` find it), and each later unload
  runs teardown again until it succeeds. The loop is NOT ticked again in
  between, because a failed teardown may already have freed what its
  sources point at. A teardown that can fail must therefore resume rather
  than repeat (see `AxlServiceTeardown`). `axl_service_reload` over such a
  service returns `AXL_DENIED` (still published, nothing started) where it
  returned `AXL_ERR` ("down") for an image that was in fact still resident.
  The driver's entry path had the same hole: when setup succeeded but the
  tick could not be attached and the rollback teardown failed, DriverEntry
  returned an error, and the firmware freed the image without calling its
  Unload. It now comes up in the same half-stopped state and returns
  success, and the launcher's `start` now reports it as stopping rather
  than as a successful start. A failed teardown now logs one warning in the
  driver image,
  which says what it leaves behind, beside the launcher's one raw
  `UnloadImage` status line; it used to log four. Covered by
  `test-service-teardown-fail-qemu.sh`, which reaches the attach failure
  through a weak library test point (`_axl_service_test_point`, never true
  in production).

- **`axl_service_attach_driver` no longer passes setup's return code
  through.** A setup returning `AXL_BUSY` (say, from `axl_serial_open`) was
  read by the driver's entry as "the rollback teardown failed": the service
  came up half-stopped, and the next stop ran a teardown for a setup that
  never succeeded. Every setup failure is now `AXL_ERR`; the framework
  learns of held resources through its own channel.

- **sshd's stuck console is the service state.** A take-over the firmware
  would not give back was published as sshd's own `SSHD_STUCK_GUID`, and a
  setup that failed that way returned `AXL_OK` with nothing serving. Now a
  failed stop, or a setup that returns `AXL_SERVICE_SETUP_HELD`, leaves
  sshd STOPPING (`sshd status` exits 5, and `sshd` refuses to start over
  it); a Shell that exits while the console cannot be released leaves it
  DEGRADED. `sshd status` prints the same stuck line for both (and only
  for sshd's own degraded reason). `test-sshd-stuck-qemu.sh` covers the
  stopping paths through a test build, `sshd-t.efi`, whose driver links
  strong test points; the shipped sshd links none. The degraded path,
  which needs the Shell to exit under a running sshd, is untested.

- **A refused `axl_console_device_uninstall` no longer takes the keyboard
  with it.** Uninstall stopped the `read_physical` loop first, and when the
  disconnect of its handle was then refused (`AXL_ERR`) it returned with the
  loop still stopped and the firmware keyboards still evicted: no key reached
  the guest, so an operator of a `take_input` + `read_physical` consumer
  (sshd's console, a remote-console take-over) could not even type the
  `unload` that retries it. The loop now runs again on that failure. The
  later failure point, the protocol uninstall, already leaves input working:
  by then the firmware keyboards are re-admitted. OVMF never refuses the
  disconnect, so `test-console-device-release-fail-qemu.sh` reaches it
  through a weak library test point (`_axl_console_device_test_point`, never
  true in production) and then types at the Shell over serial.

- **A refused uninstall of the console device's ConIn protocols no longer
  frees the instance under them.** `axl_console_device_uninstall` ignored
  the status of uninstalling its ConIn protocols, cleared its record of them
  and closed their WaitForKey events. If the ConOut uninstall then
  succeeded, it freed the instance while the ConIn protocols, and any ConIn
  binding still holding them, pointed into it. A refusal now returns
  `AXL_ERR` with the instance kept and nothing changed, and a later call
  resumes. The same holds for the install path's rollback, which also
  still tries to uninstall the ConOut protocols when the ConIn ones are
  refused (so no later connect binds ConSplitter to the leaked instance),
  and says so at warning level. The `AXL_ERR`
  documentation now says what each refusal leaves: after a refused
  disconnect the console stays taken, but after a refused protocol uninstall
  the firmware consoles are back and only the instance is kept. Covered by
  the second scenario of `test-console-device-release-fail-qemu.sh`.

- **`axl_tls_generate_self_signed` always encodes a valid serial number.**
  The random 8-byte serial had only its top bit cleared, so one certificate
  in 256 began `00 xx` with `xx` below `0x80` -- a non-minimal DER INTEGER.
  OpenSSL 3 rejects such a certificate ("BAD INTEGER"), and curl answers the
  handshake with a `bad_certificate` alert even under `--insecure`, so every
  HTTPS request to that server failed for as long as it ran. (mbedTLS adds a
  0x00 before a serial whose top bit is set, but never strips one it is
  given.) The first byte is now redrawn until it is non-zero. This was the
  sporadic `test-server-cpu-qemu.sh` "served only 0/20 HTTPS requests"
  failure; it dates from the generator's first version, and the load on the
  box at the time was a coincidence.

- **A driver load never loads the calling image.** A driver whose file
  name equals the running image's made the driver search find the image
  itself (candidate 1, its own directory), and `axl_driver_ensure` loaded
  and started it -- the image running again inside itself, about thirty
  levels deep in a measured case. The search now skips the image's own file
  (a debug line) and goes on to the real driver, and the driver loaders --
  `axl_driver_load`, `axl_driver_load_sibling`, `axl_driver_ensure*` and the
  `axl_shared_driver_locate*` family -- refuse it with an error line. An
  explicit `axl_driver_load` of the running image's own file now returns
  AXL_ERR. Identity is the file as the filesystem stores it, read through
  opened handles as `axl_file_replace` decides it, so another case, an 8.3
  alias, `.`/`..` segments and a trailing dot are all the same file, and a
  copy elsewhere -- even under the same name -- is not. `axl_image_load` and
  `axl_image_run` of one's own path are unaffected.

- **The driver search finds a sibling of an image at a volume root first.**
  Its first candidate, the running image's own directory, was built by
  concatenating `<dir>/<name>`; for an image at `fs0:\` that gave
  `fs0:\\name`, which missed, so a `drivers\<arch>\` copy won over the
  driver beside the image. It is now joined (`axl_path_companion`). The
  `axl_driver_get_image_path` documentation also said it returns
  `fs0:\...`; it returns the path within the volume (`\...`), and now says
  so.

- **The HTTP client's `Host` names the port when it is not the scheme's
  default (RFC 9110 7.2).** Both clients sent the bare host, so a request
  to `http://server:8080/` said `Host: server`; a WebDAV server comparing a
  MOVE or COPY `Destination` (`http://server:8080/...`) against it took
  the destination for another host and answered 502 (seen against
  wsgidav from axl-webfs). `Host` is now `host:port` exactly when the port
  differs from 80 for http or 443 for https, unchanged otherwise, and it
  follows the target of each redirect. `axl_url_parse` accepts an IPv6
  literal in brackets (`http://[::1]:8080/`; `host` is the address
  without them), and `axl_url_build` and `Host` put the brackets back. A
  bracketed host must hold a `:` (`[abc]` and `[1.2.3.4]` are refused),
  and zone IDs are not supported.

- **`axl_url_parse` lowercases the scheme (RFC 3986 3.1).** `HTTPS://`
  and `Http://` were stored as written, so they got no default port and
  matched no `"https"`/`"http"` comparison -- an `HTTPS://` URL was not
  connected over TLS. The scheme is now stored lowercased.

- **`axl_http_parse_status_line` refuses a control character in the
  line**, HTAB aside, as the request-line parser does: a bare CR inside a
  status line was passed over (only the code's digits were checked), and
  the client now fails such a response.

- **The client reads past interim 1xx responses to the final one (RFC
  9110 15.2).** A `100 Continue` or `103 Early Hints` was returned as the
  response, with no body, and the real response was left on the
  keep-alive connection -- where the NEXT request read it, putting every
  later response on that connection one behind. Both clients now skip
  interim heads (up to 16, `HTTP_CLIENT_INTERIM_MAX`; one more fails the
  request) and return the final response. A `101 Switching Protocols`
  fails the request: the client asks for no upgrade. After any failed
  `axl_http_request_streaming` the connection is closed rather than
  reused, as the async client already did.

- **A response with neither Content-Length nor Transfer-Encoding has a
  body that runs to the close (RFC 9112 6.3 rule 8).** Both clients read
  it as having no body -- the common `Connection: close` reply of embedded
  servers and BMCs came back empty. It is now read to the close (cut by a
  reset, `AXL_INCOMPLETE`), and the connection is not reused after it. A
  response to HEAD, a 1xx, 204 or 304, and a 2xx to CONNECT have no body
  whatever their fields say (rule 1): a HEAD answered with a
  Content-Length no longer waits for that many bytes.

- **`axl_http_request_streaming` reports its idle deadline as
  `AXL_TIMEOUT`.** When `timeout.ms` passed with nothing received -- while
  awaiting the response or mid-body -- it returned `AXL_ERR`, or, for a
  body framed by the close, `AXL_INCOMPLETE` ("cut"), when the server had
  simply sent no length and not closed. It now returns `AXL_TIMEOUT`, as
  the async client always did.

- **A response body framed by the close is never returned cut.** Both
  clients took ANY end of the connection -- a reset, a receive timeout, a
  TLS stream ended without close_notify -- as the end of such a body, and
  returned what had arrived as the whole of it. Only an orderly close (the
  peer's FIN; over TLS, its close_notify) ends it now; anything else fails
  the request with `AXL_INCOMPLETE`, from `axl_http_request_streaming`
  too. Internally, a TCP recv records how it ended, so a FIN is told from a
  reset (`EFI_CONNECTION_FIN` and its siblings are now in the generated
  UEFI headers).

- **The SDK client reads a response as a user agent (RFC 9112), not as a
  server reads a request.** Both clients -- the async core behind
  `axl_http_get` and friends, and `axl_http_request_streaming` -- refused
  a folded header, a repeated identical Content-Length and bare-LF line
  ends, which RFC 9112 has a user agent accept; they now read them (see
  `axl_http_parse_response_headers`). Differing Content-Lengths still fail
  the response and close the connection. A response with Content-Length
  and Transfer-Encoding is framed by chunked and its connection is no
  longer reused (6.3). A response whose Transfer-Encoding does not end in
  chunked was framed by its Content-Length, or read as having no body; its
  body now runs until the connection closes (6.3), bounded like a chunked
  one.

- **The chunked-body decoder can fail, and a failure is 400.** A
  chunk-size line with no hex digits, more digits than 64 bits hold, a
  byte other than hex, whitespace or ';' before its CRLF, or more than
  1 KiB (`HTTP_CHUNK_LINE_MAX`) used to read as the terminating chunk: the
  body's prefix was committed, 201 -- over a PUT in place, a truncated file
  reported stored. Now it is 400; an upload is aborted first, so its write
  is discarded (a PUT in place reports the file partially written). A size
  line with extensions cut by a segment boundary is reassembled (the old
  16-byte holding buffer dropped it). Trailers and the final CRLF are
  read, so the next request on a keep-alive connection starts clean. A
  chunked whole body past the server's body limit is 413, not dispatched
  cut at the limit.

- **`axl_http_parse_headers` parses the whole header block or fails.**
  It stopped silently at a bare CR, so `X: a\rContent-Length: 5` left the
  Content-Length unread and the body was taken for the next request (a
  duplicate Content-Length or a Transfer-Encoding hid the same way). Lines
  now end at CRLF only, and a bare CR or LF, a control character in a
  value, a non-token name, a line with no colon (obs-fold included), a
  second Content-Length or Transfer-Encoding line, or a block cut before
  its empty line fails it -- the server answers 400. A control character
  in the request line is 400 too. (The client reads a response by a user
  agent's rules instead: see `axl_http_parse_response_headers`.)

- **The server reads the request line's version instead of guessing it.**
  It took the line's last 8 bytes for the version, so `GET / HTTP/1.1 junk`
  and `GET /a b c d` were served, `GET /HTTP/1.0` was read as HTTP/1.0 (no
  Host needed), and `HTTP/2.0`, lowercase `http/1.1` and a line with no
  version at all were served as HTTP/1.1. A request line must now be
  exactly `method SP request-target SP HTTP/DIGIT.DIGIT` (RFC 9112 3), or
  it is 400; a major version other than 1 is 505 HTTP Version Not
  Supported (RFC 9110 15.6.6). `axl_http_parse_request_line` refuses the
  malformed shapes too.

- **Running out of memory while parsing a request head is 500, not 400.**
  The server answered it as a malformed request. `axl_http_parse_headers`,
  `axl_http_parse_response_headers` and `axl_http_parse_request_line` now
  return `AXL_NO_RESOURCES` for a failed allocation (they returned
  `AXL_ERR`, which now means only "malformed"); a caller that compares
  `== AXL_ERR` rather than `!= AXL_OK` must handle it -- none in this tree
  did.

- **The server refuses framing it cannot be sure of (RFC 9112).** A
  `Transfer-Encoding` other than exactly `chunked` was framed by
  Content-Length (usually 0), so its body was read as the next request: a
  final coding other than chunked, chunked twice or an empty value is now
  400, an unimplemented coding before a final chunked 501. Whitespace
  between a field name and its colon, an obs-fold line, a line with no
  colon and a second Content-Length or Transfer-Encoding line are 400.
  Content-Length together with chunked: chunked frames the body and the
  connection closes after the response. HTTP/1.0 with Transfer-Encoding
  is read as chunked and closed after the response too (RFC 9112 6.1). An
  HTTP/1.1 request without a Host, or any request with two, is 400
  (3.2); HTTP/1.0 without one is answered.

- **Requests pipelined into one segment are all answered, in order.**
  Bytes that arrived after a finished request in the same segment were
  dropped -- the client hung until its timeout -- and after a
  Content-Length streaming upload they were WRITTEN INTO THE FILE (a PUT
  followed by a GET stored "pipedGET /..."). They are now carried on the
  connection and parsed as the next request: after a request with no
  body, after a Content-Length body (in the header buffer or a later
  segment), after a chunked body's terminator, and over TLS, where the
  plaintext past what a phase could take was dropped and a request that
  was already whole with more data buffered reset the connection. Bytes
  that cannot be kept (no memory) close the connection after the
  response, never silently.

- **`axl_http_get_content_length` no longer wraps or reads a prefix.** A
  value that is not all digits, or does not fit below SIZE_MAX, is now
  SIZE_MAX ("not a usable length"): 2^64+1 used to read as 1 and "42abc"
  as 42 -- a client sized a response body by the wrapped figure. The
  strict reader behind it is public, `axl_http_parse_content_length`
  (AXL_OK with the length, or AXL_INVALID), and is the one the server's
  400 uses.

- **Header field values are read without their optional whitespace.**
  `axl_http_parse_headers` trimmed only leading spaces: a trailing space
  or a tab stayed in the value, so `Transfer-Encoding: chunked ` did not
  read as chunked (the framing reached the file), and `Content-Length: 5 `
  became a 400 once Content-Length was parsed strictly. Leading and
  trailing spaces and tabs (RFC 9110 §5.5 OWS) are now trimmed.

- **A malformed or overflowing `Content-Length` is 400** before any
  handler runs. It was read leniently: `abc` as 0 (an empty PUT committed
  over the file), 2^64+1 as 1, 2^64-1 as the framing's "no body" mark.

- **A chunked upload is decoded however its bytes arrive.** On a
  streaming upload route (a WebDAV PUT) the body bytes that arrived with
  the headers were handed to the handler RAW when the body was chunked:
  the chunk framing reached the file, and a terminator in that first
  segment was never seen, so a small chunked PUT hung until the client
  gave up. And the upload path never put back the half of a chunk
  size-line a segment boundary had cut, so the rest of it was read as the
  terminating chunk and an empty file was stored, 201. Both go through
  the one decoder now.

- **The HTTP client sends a long request target whole.** The path and
  query were joined in a 512-byte buffer and silently CUT, so a request
  for a 512-byte path asked for its 511-byte prefix -- another resource
  (a 511-byte path read its 505-byte sibling's content). The request
  header block is now built in one buffer sized to fit it exactly, by one
  builder the async core and the streaming path share: no part of a
  request is ever cut, and the old 2048-byte header cap is gone with it.
  A block that cannot be allocated fails with `AXL_NO_RESOURCES`.

- **serve-fs COPY runs on the library's tree copy.** Its own copy was
  recursive (about 88 KB of stack at its depth bound of 64, reachable by
  any client that can MKCOL), never looked at Ctrl-C, and duplicated the
  handle-tracked copy `axl_file_replace` already had. COPY now uses that
  copy: no depth bound, a stack that does not grow with the tree, Ctrl-C
  checked per entry and per chunk (the COPY ends 500 with nothing of it
  left), and a copy that fails part-way removes exactly what it created
  -- an overwritten collection is put back. A live PUT's temp is still
  never copied.

- **A WebDAV path component starting with a blank, or ending with a
  blank or a period, is 400.** EDK2 FAT trims those before it looks a name
  up, so `/dav/~AP1A2B3.TMP.`, `~AP1A2B3.TMP%20` and `%20~AP1A2B3.TMP`
  reached a live PUT's temp past its exact-name check: a GET served the
  half-written body, a PUT or MOVE replaced it, a DELETE removed it. FAT
  cannot store such a name, so every method and `Destination` refuse it.

- **WebDAV percent-decodes the request path and `Destination`, and
  percent-encodes PROPFIND hrefs.** A client asking for `with%20space.txt`
  reached a file named `with%20space.txt`; now it reaches `with space.txt`,
  and the listing names it `/dav/with%20space.txt`. `%2F`, `%5C`, `%00`, a
  malformed escape and a raw `\` are 400 -- a raw backslash used to reach
  the filesystem as a separator inside one URL segment. `%2e%2e` is `..`,
  contained in the mount like any other.

- **A WebDAV PROPFIND no longer puts its listing on the stack, and lists
  more than 256 children.** `AxlFsEntry kids[256]` was 75 KB of the
  128 KiB UEFI stack (and would be past it once `AxlFsEntry.name` widens);
  the listing is on the heap, re-asked with twice the room while it fills
  the array, with no cap, so a directory is listed whole instead of cut at
  256. A listing that cannot be held in memory is 507 and one whose
  `list_dir` fails is 500 -- never a partial 207, which a sync client takes
  for the whole directory. A child whose path is longer than 512 bytes is
  listed (it was skipped), and its href is never cut.

- **`axl_http_server_serve_fs(s, prefix, "FS0:", ...)` serves the volume
  root.** A root given as a bare volume (`FS0:` -- the form the docs show)
  mapped the mount root to `FS0:`, which opens nothing on FAT, so PROPFIND
  of the mount listed nothing; `FS0:\` and `FS0:/` already worked.

- **A serve-fs PUT too big for the volume is 507 before a byte is
  written** when its `Content-Length` says so, instead of filling the
  volume and answering 500.

- **Responses with status 207, 412, 414, 415, 416, 502 and 507 carry
  their reason phrases** instead of `Unknown`.

- **A file time a firmware reports with a time zone is no longer off by
  twice the offset.** UEFI 2.11 section 8.3 defines Localtime = UTC -
  TimeZone; AXL subtracted the zone where it must add it, in file times
  and `AXL_CLOCK_REALTIME` alike. Times with the zone unspecified -- every
  FAT time -- were and are read as UTC.
- **Paths take '/' under every shell.** The modern shell's
  `OpenFileByName` failed `fs0:/x` and the EFI 1.x shell's map lookup split
  on '\' only; the backend now converts at its path entry points, so
  `axl_file_info("FS0:/x")`, `axl_fopen`, `axl_dir_open`, `axl_dir_mkdir`,
  `axl_chdir` and the rest work with either separator.
- **Nothing cuts a name or a path any more.** `axl_path_resolve` cut its
  input at 512 bytes; `axl_dir_walk` cut every path at 512 and walked the
  cut one (and is now iterative, its state on the heap -- the recursion
  cost ~1.4 KB of stack a level); `axl_dir_read` ENDED a listing at an
  entry larger than its buffer instead of skipping it; `axl_fstat` cut a
  long name (it now leaves it empty); the provider thunk cut paths at 512
  bytes; the 9P client cut a Twalk component at 255 bytes and a listed
  name to fit, and skips a listed name with an embedded NUL rather than
  ending it there; `axl_net_list_available_drivers` cut a driver name or path to fit
  its fixed fields and now skips that driver with a warning. A callback's
  -1 from below the first level of `axl_dir_walk` is now returned, as
  documented.
- **A provider volume lists only names FAT could hold, and a too-small
  `ReadDir` keeps its entry.** A provider entry name over 255 UTF-16
  units is skipped with a warning (once per directory; the rest at debug),
  and a path component over 255 units is refused by `Open`; EDK2's FAT
  driver holds the same limit, so a Shell tool never sees a name it could
  not open. A `ReadDir` answered `EFI_BUFFER_TOO_SMALL` returned the NEXT
  entry on the retry -- the first was lost; the entry is now kept until a
  buffer large enough reads it, or `SetPosition` rewinds.
- **`tar -x` and `tar -t` read GNU and pax long names, and no longer write
  links as empty files.** A host archive with a path over 100 bytes (GNU
  tar's default format carries it in an `L` record, pax in an `x` record)
  was extracted under the 100-byte CUT name -- overwriting a sibling of
  that name -- beside a stray `@LongLink` or `PaxHeaders` file, with exit
  0. AxlTar now applies the record, so the member lands under its full
  name; a pax `size` is honoured. Symlinks and hardlinks were written as
  empty regular files: they are now reported "not extracted (link)",
  other member types "unsupported member type", a pax global header is
  noted once, and any skipped member makes the exit non-zero. `tar -x`
  also refuses a member whose name still holds a ':' after the volume is
  stripped. A malformed pax record set, or a pax `size` over 2^63 - 1,
  refuses the member and its data is stepped over by the header's size:
  a size near 2^64 had wrapped size + padding to 0 and made the reader
  parse the member's DATA as further headers -- members GNU tar never
  shows.
- **`tar -x` writes each file safely: a failed member never destroys
  what was there.** It opened the member's own name for writing first, so
  an archive that ended inside a member's data left the bytes it had
  under that name -- replacing any existing file with a short one -- and
  exited 0; a failed write or flush did the same damage. Each regular
  file now goes to a temporary `~TARhhhhhhhh.TMP` beside it (a name
  nothing holds yet), is flushed, and is put in place by
  `axl_file_replace` -- one rename, after libarchive's
  `ARCHIVE_EXTRACT_SAFE_WRITES`. A truncated, unreadable, unwritable or
  unflushable member removes its temporary, leaves any existing file
  byte for byte, is reported (`tar: <file>: not extracted (member data
  incomplete or unreadable); any existing file is unchanged`, or the
  write / flush / put-in-place failure) and makes the exit 1. The
  temporary is removed on every exit AXL runs its cleanup for -- each
  failure, the normal end, `axl_exit`, and a Ctrl-C (an `axl_atexit`
  hook); a temporary that cannot be removed is named. A Ctrl-C stops
  `tar -x` between members or part-way through one (it is polled per
  chunk), discards the member in progress, prints `tar: interrupted` and
  exits 1. A reset, power
  loss or crash runs no cleanup and can still leave a `~TAR*.TMP` beside
  the target, which then holds part or all of the member; the target
  itself is never the one left short. A member that cannot be put in
  place is reported with the reason in words ("a directory is in the
  way", "the existing file or the volume is read-only", ...). A member
  whose name is the FAT 8.3 alias of the temporary just made for it (so
  that its path would reach the temporary itself) is noticed by asking
  the volume, and extracted through another temporary; no name is
  refused for merely looking like tar's own.
- **Renaming works on virtiofs volumes.** `axl_file_rename`,
  `axl_file_replace`, `axl_file_move` -- and so SFTP rename and safe
  `tar -x` -- failed with `AXL_ERR` on a volume served by OVMF's
  VirtioFsDxe (QEMU `-device vhost-user-fs`). The rename's
  `EFI_FILE_INFO` was sized `sizeof(EFI_FILE_INFO)` plus the name, 8
  bytes past the name's NUL (`FileName[1]` and the struct's padding),
  and VirtioFsDxe requires the last CHAR16 of the buffer to be NUL; FAT
  does not check, which hid it. The buffer is now sized exactly.
- **`tar -c` archives past a member it cannot archive, at any depth.** It
  reports the member, archives the rest and exits non-zero, as GNU tar
  does. It used to stop the directory holding the member (and the whole
  walk for a member directly under a named directory).
- **A provider volume moves an entry between directories in one step, and
  keeps a time.** With a version-2 provider (the 9P mount is one),
  `axl_file_rename`, `axl_file_replace` and `axl_file_move` no longer copy
  to move between directories, and `axl_file_set_mtime` /
  `axl_file_truncate` work through a 9P mount (`Tsetattr`).
- **A directory listing no longer hands up names that leave the
  directory.** Every listing was passed up as the driver gave it, and a 9P
  mount passes Linux names through as they are -- a directory named
  `..\..`, `a/b`, an empty name. Joined onto a path such a name is several
  components, so a walker (a recursive delete or copy, `find`, WebDAV's
  tree copy) could act outside the directory it walked; on a 9P mount a
  replace with `AXL_FILE_REPLACE_TREE` could have removed the mount's root.
  `axl_dir_read` now skips, for every driver, a name that cannot be one
  path component: empty, or holding `\` or `/`. The provider seam drops
  the same names (and "." / "..", so provider listings no longer include
  those), warning once per directory with the provider and the escaped
  name and logging the rest at debug; AXL's own tree walkers refuse them
  too. A `:` is kept: inside a joined path it is only a character (a path's
  FIRST colon names its volume), and it is ordinary in Linux names.
  `axl_dir_read` also skips a name over 255 bytes of UTF-8, which it used
  to cut short -- and a cut name can be a sibling's -- and no longer
  returns an empty name when the AXL heap is exhausted.
  **Who is affected:** anything walking a directory through
  `axl_dir_read`, on any driver, and most of all a 9P mount or another
  provider volume. Such entries -- systemd unit names with `\x2d` escapes
  are the common case -- are now missing from listings and skipped by tree
  copies, and a tree moved across volumes with `AXL_FILE_REPLACE_COPY |
  AXL_FILE_REPLACE_TREE` leaves them, and the directories holding them, in
  the source, with a warning that the source could not be removed in full.
  On a driver other than a provider, which hands such a name up as it is,
  a tree copy or move meeting one fails whole (`AXL_ERR`) instead of
  skipping it. A tree moved from a 9P mount to FAT whose names hold `:`
  (legal on Linux, not on FAT) fails whole too, and so does a WebDAV MOVE
  of it (409 today; 500 once serve-fs moves onto `axl_file_replace`).

- **`axl_file_move` and `axl_file_write_atomic` no longer lose the
  target.** `axl_file_move` DELETED the destination before its final
  rename or copy, so a copy whose flush failed, a source that could not be
  deleted after the copy, or a rename the filesystem refused cost the file
  that was there; and onto the 8.3 alias of the source itself (also
  through a directory's alias) it renamed the source to the literal alias.
  `axl_file_write_atomic` and `axl_piece_tree_save` deleted the target and
  then renamed the temp over it, ignoring the delete's result, so a rename
  that then failed lost the target. All three now replace through
  `axl_file_replace`, which removes the old entry only after the new one is
  in place. **Who is affected:** anyone who moved or atomically wrote onto
  an existing file; nothing to change.

- **`axl_rand_new_seeded`, `axl_rand_new` and `axl_rand_copy` return NULL
  when their allocation fails.** `axl_rand_new_seeded` seeded the state it
  had not got, writing 32 bytes through a NULL pointer -- silently, on
  firmware that maps page 0. `axl_rand_new`'s documentation promised it
  never returns NULL; it can, and now says so. **Who is affected:** a
  caller of any of the three under memory pressure.

- **A WebDAV PUT over an existing file no longer destroys it when the PUT
  fails, and one failed PUT no longer wedges the mount.**
  `axl_http_server_serve_fs` truncated the target at the first chunk, so
  a PUT that did not complete -- the client hung up, a write failed, the
  volume filled -- left whatever part of the new body had arrived where
  the old file was. Its PUT is now atomic: the body goes to a temp
  sibling (`~APxxxxx.TMP`, an 8.3 name) that replaces the target only once
  it is complete and flushed, by setting the old file aside first and
  deleting it last, so the old file is never gone before the new one is
  whole. Replacing a file needs room for both for a moment. A PUT
  replaces a FILE only: a collection that appears at the target while the
  body streams is 409 at the commit and is never removed. While a PUT is
  in flight its temp is recognised by its name, through any spelling of
  its directory, and is hidden, not copied and refused -- a PUT to it, or
  one whose target turns out to be it, is 403 -- and a discarded temp is
  removed through the PUT's own handle, never by path; a temp-named file
  no PUT owns (a power loss's leftover) is an ordinary file. A commit
  that reports failure after its rename happened keeps the body -- it is
  the resource now -- and logs an error naming it, instead of discarding
  it. A PUT addressed through an existing file's 8.3 alias replaces the
  file under its stored long name.
  Separately, on every WebDAV mount, a PUT whose target could not be
  opened (a missing parent collection) left the mount's PUT state marked
  failed, and nothing cleared it: the next PUT opened its target --
  emptying an existing file -- and was answered 500, and every PUT after
  it was refused until restart. Each failing call now ends its own PUT.
  An empty-body PUT no longer bypasses a PUT in flight on another
  connection (it truncated the very file that one was writing).
  **Who is affected:** every `axl_http_server_serve_fs` mount that took a
  PUT over an existing file -- a hung-up or failed one destroyed the
  file -- and every `axl_http_server_serve_fs` or
  `axl_http_server_add_webdav` mount that ever answered a PUT with an
  error. A backend of your own given to `axl_http_server_add_webdav` gets
  the wedge fix, but its PUT is atomic only if it writes atomically (see
  Breaking).

- **`axl_file_delete` reads the firmware's "closed but not deleted" warning
  as a failure on every backend.** With no shell at all it read
  `EFI_WARN_DELETE_FAILURE` as success; all backends now open the file
  and delete through one handle routine that does not. A path that
  cannot be opened for writing (a read-only file), or whose volume does
  not resolve (an unmapped `fs9:`), is now `AXL_ERR` rather than
  `AXL_NOT_FOUND`, which stays the answer for a file that is not there.
  **Who is affected:** a caller that maps `AXL_NOT_FOUND` to HTTP 404 and
  anything else to 500 now answers 500 for an unmapped volume (it was
  404), and for a read-only file.

- **C `remove()` and `unlink()` return 0 on success and -1 on failure.**
  The status was inverted: every successful remove returned -1 and every
  failed one 0, so a caller checking it saw the opposite of what happened.

- **WebDAV MOVE and COPY with `Overwrite: T` replace any existing
  destination without risking it, and answer RFC 4918's status codes.**
  The fs-backed server (`axl_http_server_serve_fs`) now renames an
  existing destination ASIDE within its own directory, moves or copies,
  and only then removes the aside (RFC 4918 §9.9.3, §9.8.4); a move or
  copy that fails puts the destination back. Before, MOVE onto a
  collection answered 409 (once `axl_file_move` stopped replacing a
  directory with a file), a collection onto a file and COPY onto a
  collection failed, and deleting the destination first lost it when the
  move then could not happen: a MOVE of a missing source deleted the
  destination tree, and a destination naming the source's own parent
  through its 8.3 alias (`/dav/LONGDI~1`) deleted the source with it --
  that is now refused (409) with everything intact. An aside that cannot
  be removed in full is left and logged as a warning naming it; the
  request still succeeds. With `AXL_SERVE_FS_NO_DELETE` an overwrite that
  would remove a collection is refused (403); replacing a file is still
  allowed. MOVE and COPY now answer, before the op runs: 502 for a
  `Destination` on another server (its authority is not the request's
  `Host`), 403 for a destination that is the source itself or the mount
  root (COPY onto itself truncated the file), and, when the ops provide
  `stat`, 404 for a missing source (MOVE answered 409), 412 for
  `Overwrite: F` onto an existing destination (it was 409), and 204 for a
  success that replaced something (it was 201). An op that returns
  `AXL_DENIED` is answered 403. **Who is affected:** every
  `axl_http_server_add_webdav` consumer, including ones with their own
  ops, sees the new status codes (412, 403, 404, 204 and 502 come from the
  handler, before the op runs). A deployment behind a proxy that rewrites
  `Host` now gets 502 for every MOVE or COPY whose `Destination` is an
  absolute URL naming the original host; a relative `Destination`, or a
  request with no `Host` header, is unaffected. A client that renames a
  file by changing only its letter case no longer loses it (before,
  `Overwrite: T` deleted it); it is renamed, 204, with either Overwrite
  value (see the MOVE and COPY entry above).

- **`axl_file_move` refuses what POSIX `rename` refuses.** It removed the
  destination first whatever it was, so moving a directory onto an
  existing file deleted the file. A directory onto a file (`ENOTDIR`), a
  file onto any directory (`EISDIR`) and a directory onto a non-empty
  directory (`ENOTEMPTY`) are now `AXL_ERR` with nothing changed; a
  directory onto an empty directory still replaces it. **Who is
  affected:** a caller that moved a file onto an empty directory to
  replace it now gets `AXL_ERR`.

- **`axl_fseek` writes out a stream's buffered bytes before it moves.**
  With buffering on, bytes still in the stream's buffer were written at
  the position the seek moved to, not where they were written: FULL
  buffering, write `AB`, seek to 10, write `Z` stored ten zeros then
  `ABZ`. They are now written out first, as stdio's `fseek` does, and
  `axl_ftell` counts them, so a position saved with `axl_ftell` and
  restored with `axl_fseek` lands after them. On a transcoding stream
  (`axl_stream_set_encoding` other than UTF-8) `axl_ftell` counts that
  pending text in the file's own units (one byte per character for ASCII,
  two for UCS-2) rather than the UTF-8 bytes the caller wrote, and on the
  read side reports the start of a character only partly delivered: it
  added caller bytes to a file position, so a save/restore over buffered
  UCS-2 text overwrote it.

- **A provably invalid UTF-8 tail no longer swallows the text after it.**
  Writing to a transcoding stream, a sequence such as `E2 41` at the end of
  a write was held back as "incomplete" although `41` already proves it
  invalid; an `axl_fseek` or `axl_stream_set_encoding` then discarded the
  held bytes, losing the valid `A`. The lead byte is now decided at once
  (the Latin-1 fallback) and `A` written.

- **A file stream keeps its handle where the stream says it is.** After a
  failed write, a failed seek or a pread/pwrite whose restore failed, the
  next read or write went to wherever the firmware had left the handle;
  it now re-seeks to the stream's position first. **`axl_fopen` with "a"
  now fails** when the file's length cannot be read, instead of opening
  with a position that does not match the handle's.

- **`axl_file_move` (and C `rename()`) no longer destroy a file moved onto
  itself.** It deleted `new_path` before renaming, so a `new_path` naming
  the source itself -- the same path (`rename(x, x)`), a case-only change,
  `.\x`, the other separator, an 8.3 alias -- deleted the source; and a
  missing source cost the destination. The source is now renamed aside
  under a fresh name first, so it survives the delete, and a missing
  source fails before anything is removed. On a later failure the source
  is renamed back.

- **A write past the end of a file no longer exposes deleted data.** A
  write that started beyond the end -- `axl_pwrite` at a larger offset,
  `axl_fseek` past the end then `axl_write`, or an `axl_write` after the
  file was shrunk below the stream's position -- left the gap holding
  whatever the newly allocated clusters held before: the EDK2-derived FAT
  driver extends a file on write (`FatGrowEof`) without writing the gap,
  so a previously deleted file's bytes read back from it. A file stream
  now writes zeros from the old end to the write position first, as POSIX
  reads a hole. It sees a shrink made by this stream, by another stream
  or by `axl_file_truncate` in the same image; a shrink made outside AXL
  in this image, or by another image, is not visible to it (UEFI has no
  change notification) until the stream seeks. Measured on OVMF: 16384
  bytes of a deleted file's `0xA5` came back through a one-byte write at
  offset 16384, and 8192 stale bytes after a truncate by path.

- **`axl_net_get_driver_info` names a USB NIC's own driver, not the USB
  host controller's.** It looked for the PCI bus controller on the NIC's
  device path before the USB one, and a USB NIC's path
  (`PciRoot/Pci(..)/USB(..)/MAC(..)`) has a PCI node too -- the host
  controller's -- so `netinfo -v list` and every other caller reported a USB
  NIC as `driver=Usb Xhci Driver`. It now takes the deepest bus controller
  on the path (USB, then PCI); a PCI NIC is named as before.
  `test-nic-driver-name-qemu.sh` pins both.

- **`rsod-decode.py` reads a real vendor x64 crash screen correctly.** On a
  captured screen it printed the last-branch source as `??? [0xd]` (the
  `LBRfr0 Dump:` heading that follows the records was read as address 0xd),
  dropped R10-R15 (printed there as a bare `10=` .. `15=`), reported a
  register named `nic` (the stack dump's ASCII gutter), gave no Cause for
  `Page fault (14)` (a decimal vector), skipped module-list rows named
  `Unknown(xxxxx) <description>`, and showed the `-->RIP` module annotation
  as the fault description under `--detail`. With no `--syms` it now places
  each branch end and frame through the dump's own module list, or on the
  stack as `<stack SP+0x28>`; it states when the firmware's own `name
  +offset` attribution falls past the end of that image (it named the image
  with the nearest lower base for a PC that was on the stack); and the Cause
  line says when RIP is on the stack. `--markdown` with no `--syms` no
  longer dies with an IndexError. The JSON branch records gain
  `from_location`/`to_location`/`from_note`/`to_note`, and stack frames
  `stack_offset`.

- **A line exactly the console's width no longer leaves an empty row after
  it.** A UEFI text console wraps the moment a character lands in its last
  column (GraphicsConsole writes CR LF right there; TerminalDxe's and
  ConSplitter's cursor records move to the next row), so a line's own CR LF
  after that made a second, empty row: on an 80-column console the pack
  stub's `axl-pack: ... re-reading from the volume (attempt 1 of 2)` lines,
  and any tool, log or standard-error line exactly as wide, were each
  followed by a blank row on the display and in an ssh session, and the
  serial terminal -- whose real cursor had not wrapped -- drifted a row from
  TerminalDxe's record until the next prompt. AXL's console writes (stdout,
  standard error, the AxlLog console sink) and the pack stub now go through
  one function that watches for that wrap -- the line's last character
  moved the cursor from a column past 0 to column 0 -- and writes the break
  after it per device, judging the wrap on each device's own cursor (a
  narrower one wraps a line a wider one does not): CR LF and an absolute
  cursor move to an EDK2 TerminalDxe terminal of any type but TtyTerm (its
  real cursor is still in a pending wrap, so the serial wire keeps its
  newline and TerminalDxe's record is put back in step), a space and a
  backspace to everything else (no motion where the wrap has happened, and
  out of a pending wrap where it has not), the break as written to a device
  the line did not wrap. It fans out to the console's devices only when the
  output verifiably IS the console's splitter (or the Shell's logger over
  it): under AXL's console tap, or any other wrapper, the wrapper alone
  gets the break. Standard error under `2>`, `2> NUL` and `2>v` reaches the
  writer through the Shell's wrapper, whose cursor is frozen and never
  shows a wrap, so files, `NUL` and variables get exactly the bytes they
  did; standard output under `>` and `|` does not reach it at all.
  **Raw serial logs:** after a line exactly the console's width, a
  TerminalDxe terminal's wire now carries `\r\n` followed by TerminalDxe's
  own cursor move, `ESC [ rrr ; 001 H` (three-digit row and column) --
  `\r\n\x1b[012;001H` for row 12 -- where it used to carry `\r\n` alone.
  A tool parsing raw serial captures should strip CSI sequences (as
  `test_clean_log` does) rather than expect the next line right after the
  newline. The pack stub links the same object: RELEASE stub
  18,944 -> 22,016 B (x64) and 18,446 -> 21,518 B (aa64); x64 RELEASE
  `sshd.efi` 241,664 -> 246,784 B (aa64 224,270 B).

- **`AXL_EMBED_SIZE` no longer subtracts two unrelated pointers.** The blob
  and its end symbol are separate objects to the compiler, so the pointer
  difference was undefined behaviour (clang's analyzer flags it); it is now
  computed on their addresses. Same value, same `size_t` result.
- **Standard error shares the console's cursor with standard output.** A
  line AXL wrote to standard error -- a tool's `axl_printerr`, the AxlLog
  console sink (`[DEBUG]` lines, the teardown's `mem: no leaks detected`),
  the pack stub's `axl-pack: ...` -- was drawn over by the Shell's next
  prompt, on the display, the serial terminal and in an ssh session. UEFI's
  `gST->StdErr` and `gST->ConOut` are two console splitters, each with its
  own cursor record, and the Shell places its prompt from ConOut's; a StdErr
  line never moved that record (and where ConOut's first device is not a
  StdErr device, as OVMF's display is not, never moved that device's cursor
  either), so the prompt landed on the first error line. When standard error
  is the console it is now written through the console's ConOut splitter,
  as on a Unix terminal -- beneath the Shell's console logger, so page break
  never stops it -- and directly to every StdErr device that is not a ConOut
  device; with stdout redirected (`> f`, `|`) too. "The console" is decided
  by identity -- the handle IS the Shell's own console file (or, in a
  nested Shell, the outer Shell's) -- so `2> NUL` and `2>v name` still take
  the lines, `2>` captures them and `>` never does. A resident shared
  driver's standard error is the current launcher's, judged per launcher
  and lent only to the driver that launcher dispatches into; a service
  writing on its own clock keeps the verdict it started with (its
  launcher's), so no other command's `>` or `2>` -- a shared-driver
  launcher's included -- captures its lines.
  The old `gST->StdErr` path stays where there is nothing to compare: no
  Shell parameters on the image or its parent (the EFI 1.x shell, a boot
  manager launch), no Shell protocol, no console splitter -- and under
  `2>`. A display that is a ConOut device but not in `ErrOut` (OVMF's) now
  shows error lines too. A coloured log line puts each output's own
  attribute back rather than a fixed light-grey. `axl_stdout_raw` and
  `axl_stderr_raw` no longer hand raw bytes to the Shell's console file,
  which prints its buffer as a NUL-terminated UCS-2 string and read past
  them: to the console they take the text path, decoded across writes
  (UTF-16LE from its mark, also when a later write starts with it, else
  UTF-8; ill-formed UTF-8 such as `C0 80` is U+FFFD, never a NUL), with a
  resident driver's decoder starting fresh for each launcher; and the
  image's Shell handles are read live, so a resident image never writes to
  a handle the Shell closed (`test-stderr-stale-qemu.sh`). `test-stderr-row-qemu.sh` (the serial stream through a real
  terminal and, on x64, the display's text grid from a screendump; `>`,
  `|`, page break, a resident service, a shared driver per launcher, a
  nested Shell), `test-sshd-stderr-row-qemu.sh` (the ssh session's screen)
  and `test-io-redirect-qemu.sh` (`>` and `2>` alone, `NUL`, `>v`, raw
  bytes on the console) match exactly; `test-efi-pack-qemu.sh` and
  `test-old-shell-qemu.sh` cover the stub under `NUL` and the EFI 1.x
  shell. Cost: the pack stub +1,024 B on x64 (RELEASE 17,920 -> 18,944) and
  +512 B on aa64 (17,934 -> 18,446); x64 RELEASE `sshd.efi` 238,080 ->
  241,664 B.

- **While `sshd` serves, the serial console is the Shell's again.** On a
  server whose console is redirected to a serial port (watched over a BMC's
  serial-over-LAN), the Shell's output stopped appearing there once `sshd`
  started: only sshd's own log lines did, and with `-v` a line per packet.
  sshd wrote its log raw to the first serial port -- the console's own
  UART. The firmware's serial terminal draws by absolute cursor position
  from a cursor model of its own, so each foreign line scrolled the
  operator's screen under it, and the Shell's typed line and output were
  painted from then on onto the wrong rows, over the log lines, which
  scrolled them away. sshd now never writes, unasked, to a port the console
  draws on (`axl_serial_is_console()`): its log goes to the first port that
  is not the console's, and with none -- one UART -- it is not written while
  serving. `sshd -v` says which. `--log-port N` / `AxlLogPort N` still puts
  it on any port, the console's included, when asked.
  `test-sshd-console-qemu.sh` feeds the serial stream to a real terminal and
  matches the operator's rows exactly.

- **A compressed tool re-reads itself, in 64 KB reads, before calling its
  payload corrupt.** On a server booted through BMC virtual media, large
  single reads come back intermittently corrupt while 64 KB reads do not:
  packed `sshd.efi --version`, loaded by the firmware's one large read,
  failed 7 times in 10 with `axl-pack: packed image is corrupt`, while
  `sha256sum` of the same file (64 KB reads) was right 5 times in 5. When
  the payload it was loaded with fails its checks (corrupt, or an invalid
  header), the stub now reads its own file from the volume it came from, in
  reads of at most 64 KB, finds the payload by the PE section table, and
  decodes that -- up to twice, printing `axl-pack: packed image is corrupt
  -- re-reading from the volume (attempt N of 2)` before each. A file that is
  corrupt on disk still fails, with the same final line; an image started
  from a memory buffer has no file to re-read and fails at once. The stub
  grew by 1,024 bytes (x64 release 16,896 -> 17,920, aa64 16,910 -> 17,934),
  which every wrapped image pays; `axbench` and `sed` (x64) and `hexdump`
  (aa64) now ship raw, and x64 RELEASE `sshd.efi` is 236,544 B (with the
  driver-read changes below; limit 237,568 B).
- **AXL reads files 64 KB at a time, and loads drivers from its own read.**
  On a server booted through BMC virtual media, large single reads come
  back intermittently corrupt while 64 KB reads do not (a packed tool
  loaded by the firmware's one large read failed its CRC 7 times in 10;
  `sha256sum`'s 64 KB reads of the same file were right 5 of 5). An
  unpacked image has no CRC, so the same fault runs the bad bytes -- the
  likely cause of a page-fault RSOD seen from a tool on the same media.
  Every AXL file read (`axl_file_get_contents`, `AxlStream` file reads,
  directory reads) now asks the firmware for at most 64 KB per call and
  loops. A read that fails part-way keeps what it read: the backend returns
  those bytes, and the next call retries and reports the error if the fault
  recurs, so an `AxlStream`
  read delivers them and sets `axl_ferror()`, and `axl_file_get_contents()`
  returns `AXL_IO_ERROR` for a file it could not read whole instead of the
  bytes before the error. `axl_driver_load()`,
  `axl_driver_load_sibling()`, `axl_driver_load_dir()`, and through them
  `netload`'s and `sshd`'s driver sweeps, now read a RAW driver themselves
  the same way and call `LoadImage` with the bytes AND the file's device
  path, so the image's `FilePath` and `DeviceHandle` are still the file's;
  the firmware reads the file itself only when AXL cannot open it or learn
  its size. A driver AXL can size but not read whole, an empty one, or one
  over 64 MB is refused with a warning (`cannot load <file>: <why>`), and
  once AXL has read the bytes `LoadImage`'s verdict is final -- there is no
  retry through the firmware's large read. The file's size comes from
  `EFI_FILE_INFO` rather than `GetPosition`, which AXL's own `AxlFsProvider`
  volumes do not implement.
  Tested by `test-vmedia-reads-qemu.sh`, both arches: a fixture volume that
  flips a byte in any single read over 64 KB, read through
  `axl_file_get_contents` (exact sha256), a 318 KB raw driver loaded from
  it (its pad table intact, its own file path reported), and packed
  `sshd.efi` launched from it by the Shell (the firmware's read corrupted,
  one stub re-read line, `sshd <version>` printed).
- **`axl_driver_load()` keeps a driver's file path on a volume named by a
  custom shell mapping.** A path such as `MYVOL:\x.efi` -- a name set with
  `axl_volume_set_map()` or `map`, not an `fsN:` alias -- found no volume,
  so the driver fell to a buffer load and its `LoadedImage->FilePath` became
  the synthesized `MemoryMapped` identity (`axl_app_image_path()` returned
  NULL, and an iPXE-style driver could not find its directory). Any name
  the shell maps now resolves to the volume it was set for.
- **A resident service whose options do not fit its LoadOptions says so.**
  `axl_service_start_embedded()` failed with only a DEBUG line when the
  URL-encoded options passed 4,096 bytes (a long path, or a long `sshd -P`
  password), so `sshd` said just "could not start the server". It now logs
  `service '<name>': its options (URL-encoded) do not fit the 4096-byte
  LoadOptions -- shorten a long path or string option` at ERROR.
- **A Ctrl-C during the network bring-up's link wait now ends the bring-up.**
  `axl_net_auto_init`, `axl_net_init` and `axl_net_bring_up` went on to the
  full DHCP wait after a cancelled link wait, so an application's Ctrl-C took
  effect up to 10 s late; they now return `AXL_ERR` at once.
- **`sshd`'s own log no longer appears in every session and on the
  screen.** Once the console device joined the StdErr fan-out, the driver's
  log lines (`ssh: Accepted password for ...`) were drawn at the user's
  prompt. While it serves, `sshd` now logs to the first serial port in the
  console's format (the serial transcript is unchanged), and not at all
  without one; other programs' error lines still reach the sessions.
- **An `axl-cc --embed` (or `--service`) link no longer warns
  `missing .note.GNU-stack section implies executable stack`.** The embedded
  blob carries a `.note.GNU-stack`, the bare-metal toolchain's objects and
  newlib's assembly `memset` carry none, and ld warned about the mix. Every
  image link now passes `-z noexecstack`, in `axl-cc` and in the in-tree
  build; a PE image has no stack-exec flag, so the `.efi` differs only in
  its per-link build id. The in-tree build also links with
  `--fatal-warnings`, so a linker warning fails it.
- **A DHCP bring-up now waits for the NIC it configured.**
  `axl_net_bring_up()`, `axl_net_auto_init()` and `axl_net_auto_init_opts()`
  ended their DHCP wait on one NIC as soon as ANY NIC had an address. With
  a second NIC already up the wait returned at once, the NIC being
  configured had no lease yet, and the call failed -- `netload` printed
  "no DHCP lease in 15s" after about no time at all. It passed only when
  the lease landed within the few milliseconds before the read-back, so a
  slow guest (an iPXE NIC under host load) failed it;
  `test-efi-pack-release-qemu.sh` did on aarch64. The wait now watches the
  configured NIC's own address.
  - **What you will notice:** a NIC with no DHCP server now costs its full
    DHCP timeout on every try, as the timeout always claimed, where a
    second NIC's lease used to cut it to nothing. `netload --retries N`
    now really costs N x the timeout, and `netload -p` (or `--connect`)
    over several link-up NICs with no server behind them is slower by a
    timeout per NIC.
- **The console device no longer drops local type-ahead.** With
  `read_physical` set, the device moved every key an evicted firmware
  keyboard had queued into its 63-key ring, losing the rest of a longer
  paste. Arrival and delivery are now split: a key ARRIVES when the read
  timer reads it -- the `key_filter` sees it and the guest's key notifies
  fire then, also while the guest is not reading -- and waits in a
  256-key holding queue until the ring has room. Only when that is full
  does the device stop reading, leaving the rest in the firmware's own
  queue. So a paste typed at the local console while `sshd` runs arrives
  whole, a local Ctrl-C behind typed-ahead keys breaks a running script at
  least as far back as on a plain Shell, and a consumer's escape hotkey (fbcon's Ctrl+backslash) works
  while the guest is busy. `axl_console_device_queued_keys()` counts the
  held keys too.
- **`inject_text` no longer loses the byte that breaks off an escape
  sequence.** A CSI interrupted by a byte that cannot continue it (a
  control byte, DEL, a non-ASCII byte) was consumed along with that byte;
  the sequence is now its literal keys (Esc, `[`, ...) and the byte is
  decoded as the next key.
- **`run-qemu.sh` (and every QEMU test) staged a file whose name has a space
  in it as two missing files.** The disk staging split `find`'s output on
  whitespace; it now reads the names NUL-separated, so `my banner.txt`
  reaches the guest's volume. A `dd` or `mkfs.vfat` that fails while it
  builds the disk now fails the run too (an empty staging directory booted
  an unformatted disk).
- **`sshd` sessions saw the boot manager's output after `exit`.** The
  driver noticed the Shell had gone only after that tick's flush, so the
  firmware's next lines (`BdsDxe: loading Boot0000 ...`) reached every
  session before the goodbye. The Shell is now looked for first, and once
  it has gone no more console output goes out (including what the
  encoder still holds when it is freed): the goodbye is the last thing a
  session is sent.

- **`sshd` was unusable from a terminal of another size than the console.**
  A taller terminal scrolled on past the console's last row, so every row
  after was offset and the prompt was drawn over old output; a smaller one
  wrapped and scrolled the view out of step, and `edit` lost its title and
  status bars. The console is still never reshaped (other sessions and the
  local screen show it), but each session's size is now taken from its
  `pty-req` and every `window-change`: a larger terminal is repainted
  inside a scroll region of the console's rows, so the rest stays blank;
  a smaller one is shown a notice with both sizes instead of the console
  and gets no output until it is enlarged, then is repainted. Its input
  still reaches the console. The login banner now reads `sshd: the console
  is CxR; a smaller terminal waits until it is enlarged`.

- **`sshd stop` left a larger terminal confined to the console's rows.**
  The scroll region sshd sets for a terminal larger than the console was
  reset only in the Shell-exit goodbye; `sshd stop` (and an unload) freed
  the server under its sessions. Every session now gets `[sshd] stopped`,
  after the region reset where one is set, and the server is freed once
  they have left or after a second. Once the Shell has gone, a session's
  keys are dropped rather than reaching the boot manager.

- **A remote console sent a TAB raw.** A UEFI console draws a TAB as one
  cell, but a terminal moves to its next tab stop. The encoder now sends
  it as one space, so the terminal and the console stay in step.

- **A remote console drew EFI_YELLOW as brown, so every Shell prompt over
  `sshd` was the wrong colour.** EFI_YELLOW is EFI_BROWN | EFI_BRIGHT, but
  the live stream wrote it as SGR 33 (dark yellow) and a repaint as
  38;5;3. The live stream and the repaint now go through one pen encoder:
  UEFI colours are mapped to ANSI indices once, and the 16 ANSI colours go
  out in their 16-colour form (30-37/90-97, 40-47/100-107), so EFI_YELLOW
  is 93 on both paths. EDK2 TerminalDxe writes bright colours as `1;3x`,
  which is bright only on a terminal that draws bold as bright (not VTE's
  default); 90-97 is bright everywhere. The snapshot's own bytes changed
  with it; see Changed.

- **A remote console lost a full-screen app's first paint, and showed a
  stale screen after the app.** The alternate screen (DECSET 1049) only
  keeps a full-screen app out of the terminal's scrollback, but a bare
  switch also changes what the terminal shows: entering showed a blank
  screen, and since a SIMPLE_TEXT_OUTPUT producer recognises the app only
  after its first paint, that paint was lost (the Shell editor's title bar
  over `sshd`); leaving brought back the screen from before the app, with
  the cursor saved there. `AxlConsoleVtEnc` now carries the screen on show
  across both switches, as a UEFI console has one screen. A repaint (late
  join included) also ends on the pen the console is writing with; it
  used to end on the default pen until the next SetAttribute.

- **A remote console (`AxlConsoleVtEnc`: the console mirror, `sshd`)
  dropped cursor moves, so full-screen and line-edited output landed in
  the wrong cells.** The encoder suppresses a move to where the cursor
  already is, but did not follow the cursor through text: "move to r;c,
  print, move to r;c" lost the second move. The Shell's editor painted
  its status line one row down and scrolled the screen; the line editor's
  Escape, history and Tab left the cursor at the end of the erased text,
  and a session joining afterwards was repainted with that cursor. The
  encoder now tracks the terminal's cursor through text, CR, LF and BS
  (a TAB makes it unknown), and at the right margin writes CR LF as a
  UEFI console does (EDK2 GraphicsConsole and TerminalDxe both wrap at
  once) instead of leaving the terminal in its deferred wrap -- which is
  also what makes a terminal wider than the console wrap at the console's
  edge.

- **Ctrl-C typed on the local serial console did not break a running
  script under a console take-over with input.** The device's read loop
  re-injects an evicted keyboard's keys and fires the guest's key notifies
  with the exact UEFI match, under which a registration's Ctrl state must
  equal the key's. A serial terminal reports no shift state at all, and its
  own driver (EDK2 TerminalDxe) matches on the key alone -- which is how
  its 0x03 reached the Shell's Ctrl-C notify before the take-over. A
  physical key without `EFI_SHIFT_STATE_VALID` is now matched that way; a
  keyboard that reports a shift state keeps the exact rule.

- **The firmware faulted after the Shell exited under a console take-over
  with input.** EDK2's ConSplitter unregisters no key notify from a
  console-in device it drops, so a keyboard the console device evicted
  (`take_input`) kept the Shell's Ctrl-C/Ctrl-S notifies; the Shell's exit
  removed them only from the device. In the next Shell, the keyboard's first
  `c` or `s` called the freed Shell's code -- a page fault, measured with
  `sshd` (`exit`, Continue from the boot manager, type). Evicting a
  keyboard now removes from it the notifies ConSplitter had registered on it
  (they keep firing through the device's own copies while it is evicted, and
  ConSplitter re-registers its current list on restore), relying on EDK2's
  input drivers handing back the existing handle for an identical
  registration (`TerminalConInRegisterKeyNotify`, the PS/2 and USB
  keyboards' equivalents).

- **A resident driver's AxlLoop swallowed the Shell's Ctrl-C, and the
  first one stopped the loop for good.** Each driver-mode tick read the
  Shell's `ExecutionBreak` event before deciding whether it intercepted
  Ctrl-C, and reading consumes it. So with fbcon, a 9p server or any
  `AXL_SERVICE_DRIVER` resident, Ctrl-C never broke a running script, even
  with `axl_loop_set_intercept_break(loop, false)`. A driver loop left at the
  default also quit on it, and since the tick never clears a quit request,
  the service stopped dispatching for the rest of its residency. A
  driver-attached loop that does not intercept now never reads the event.
  Covered by `test-console-device-hold-qemu.sh` on both arches: a Ctrl-C
  injected through the take-over device stops a looping script under a
  resident service loop, which keeps dispatching afterwards.

- **Library work in a driver image took the Shell's Ctrl-C, and could wedge
  the machine.** The break poll under file reads, writes, copies and
  truncates, sorts, digests, the sync HTTP client and IPMI KCS polling read
  the Shell's break in a driver image too, consuming it, and then called
  `axl_exit(1)`, which cannot exit an image that is not the current one and
  spins at whatever priority level the driver was running. A sync wait or
  sync network call made by a driver (its loop is never driver-attached)
  also intercepted by default: it took the break from the Shell and returned
  `AXL_CANCELLED`. In a driver image the poll now does nothing and such
  loops leave the break alone. Covered by `test-console-device-hold-qemu.sh`:
  a resident service runs a 300 ms `axl_wait_ms()` and a file read under an
  injected Ctrl-C; both complete with no interrupt latched, the Shell still
  breaks its looping script, and the service still answers.

- **A service driver that called `axl_loop_default()` reported the default
  loop as a leak when stopped.** `axl_driver_cleanup()` now frees the
  image's default loop after the atexit drain, as an application's exit
  does, so the unload verdict of an `AXL_SERVICE_DRIVER` (and the memory of
  any unloaded `AXL_DRIVER`) no longer carries it. Covered by
  `test-service-leak-verdict-qemu.sh`, whose services now use the default
  loop in setup.

- **A stopped service driver never reported its own leaks.** An
  `AXL_SERVICE_DRIVER` image has no `_axl_cleanup`, so its unload ran
  teardown, destructors and atexit, but printed no memory verdict, and the
  harness's leak gate accepted the launcher's clean exit in its place. A
  successful unload now sweeps the registry and prints the same teardown
  verdict an application does, so a block `setup` allocates and `teardown`
  forgets fails the gate, named by `file:line`. Every suite that stops a
  service sees one more verdict line. Covered by
  `test-service-leak-verdict-qemu.sh`.

- **Every detached service start leaked its launcher's copy of the driver's
  LoadOptions.** `axl_driver_ensure*` and `axl_driver_start()` hand a driver
  its options through a copy that was freed only by `axl_driver_unload()` in
  the same image. A launcher exits with the driver still resident, and `stop`
  unloads it from another image, so each `start` printed a leak report from
  `axl-driver.c` at the launcher's exit. The copy is now taken back as soon as
  the entry point returns, with the image's `LoadOptions` cleared first so
  nothing is left pointing at it. Covered by
  `test-service-leak-verdict-qemu.sh`, which also checks that the options
  were present during the driver's setup and are gone after it.

- **An AxlSsh session could hang for good after a resume.** `resume()`
  re-armed the receive and then pumped; a hook that pump ran could dispatch
  the loop, the re-armed receive completed inside it and was parked, and
  the outer pump consumed the hook's turn, so nothing re-armed it. It now
  re-arms again after its pump.

- **The x86 monotonic clock could run slow for the whole boot.** The TSC
  was calibrated from one 10 ms `gBS->Stall`, which overshoots under host
  contention; every later process adopts the published frequency, so the
  login grace, the penalties and every hook budget stretched by the same
  factor (measured 0.77-0.94x, once 0.13x, on a loaded virtualised host).
  It is now calibrated on pairs of a short and a long Stall, the least of
  each kept and DIFFERENCED: the least sample discards an overshoot, and
  the difference cancels what every Stall costs whatever its length --
  which alone had left the clock 0.6 % slow on an idle virtualised host,
  enough that a timer firing at a period's end read the clock just short
  of it and AxlSsh's keepalive lost a whole reaper tick per probe. The
  difference is then kept between what the long Stall alone gives, which can
  only overstate the frequency, and 2 % under it: a short Stall disturbed in
  every pair would otherwise make the clock run fast without bound, and
  could even yield no frequency at all. Measured on QEMU/KVM, clock time per
  real time: 0.993-0.995 idle before, 0.999-1.002 after; under 12 burners
  0.22-0.995 before, 0.989-1.000 after. The calibration still costs 10 ms at
  the first clock read of a boot.

- **Cancelling a send the firmware was transmitting corrupted TcpDxe.**
  `EFI_TCP4.Cancel` on a Transmit TcpDxe is still processing frees its token
  but leaves its data queued; the next segmentation then ASSERTed on a DEBUG
  firmware and signalled freed memory on a RELEASE one, while the
  connection went on sending the owner's buffer. Reached from a cancellable
  on `axl_tcp_send_async()` (the async HTTP client's cancel), a synchronous
  `axl_tcp_send()` timeout (TLS, the HTTP and 9P clients, `AxlSocket`) or an
  interrupted one. AxlTcp no longer cancels a Transmit at all.
- **`axl_http_server_free()` called from inside one of the server's own
  handlers freed memory its caller still used.** A route, upload or
  WebSocket handler -- or a DISCONNECT fired by `axl_ws_conn_close`,
  `axl_ws_send` or the broadcast -- runs beneath server code that keeps
  using the connection and the server after it returns; the free released
  both underneath it (a general-protection fault on freed memory). The free
  is now recorded and completed once that code has returned, and under
  `axl_http_server_run` it also ends run's private loop. A second call while
  a free is pending or running (a DISCONNECT hook the teardown fires) does
  nothing instead of freeing twice.
- **A WebSocket CONNECT handler that closed its own connection never got
  DISCONNECT.** Closing from inside CONNECT (`axl_ws_conn_close`) and
  returning `AXL_OK` accepts the connection, so whatever the handler
  registered was never torn down. Every CONNECT that is not rejected now
  gets exactly one DISCONNECT, delivered after CONNECT returns -- a
  teardown asked for during CONNECT is deferred until then, never nested
  inside it. `axl_ws_conn_close()`'s documentation no longer promises a
  close frame it does not send.
- **An upload handler could be called twice.** A teardown between an
  upload's clean-EOF call and its response's completion (a server freed
  just after a 2xx) called the handler again with `aborted = true`, against
  `AxlUploadHandler`'s promise that the two calls are mutually exclusive --
  a handler whose abort path deletes a partial file deleted the finished
  one.
- **A failed allocation while answering a WebSocket upgrade** could insert
  a NULL header name and leak the header strings; the upgrade now fails
  cleanly with 500.
- **A synchronous TLS handshake ignored a failed flush of its buffered
  output.** `axl_tls_handshake()` now returns `AXL_TLS_ERR` when sending the
  handshake records fails or times out: a partial flush leaves the peer
  holding part of a record, and nothing sent after it can make sense of the
  stream.
- **A failed firmware release could still hand TcpDxe freed memory.** When
  `Configure(NULL)`/`DestroyChild` fail with a Transmit in flight, the
  socket -- whose embedded transmit token and fragment table the firmware
  may still use -- and its transmit buffer are now leaked whole, with an
  error logged, instead of freed.
- **AxlHttpServer freed a response buffer before the close that retired the
  send borrowing it**, with the application's DISCONNECT and upload-abort
  handlers running in between; it now frees both after `axl_tcp_close()`.

- **The pre-push integration gate could skip tests a library change
  affected.** `run-integration.sh` pre-built `all tests tools axl-busybox`
  and nothing else, but 81 fixture targets across 79 tests are built by the tests
  themselves, inside their own run -- after the runner has already decided
  the cache. The skip cache keys on the digests of the artifacts a test
  STAGED (`lib/test-cache.sh`), so a fixture that had not been rebuilt
  hashed as its previous self and the test reported CACHED; `libaxl.a` is in
  no key at all. It did not self-heal, because a test that is skipped never
  rebuilds the artifact that would miss the key next time. Each test now
  declares its targets in a `builds=` field of the `# test-meta:` header it
  already carries, and the runner builds the union of the selected tests'
  targets BEFORE the cache decision; `check-test-meta` fails if a
  declaration and the script's own build line disagree, in either
  direction. That gate had to be built twice: its first parser matched only
  `make -C "$PROJECT_DIR"`, so it reported clean over the six scripts that
  `cd "$PROJECT_DIR"` and call plain `make` -- two of which built fixtures
  nothing declared. It now reads a bare `make` at a command position
  (including behind a prefix such as `flock` or `timeout 300`), strips
  comments first because `make` in prose is not a build, and skips a `-n`
  dry run, a `print-<var>` query and a `PREFIX=`/`BUILD=RELEASE` build of
  another output tree -- each with its own test and a control. Demonstrated: a sabotage of `src/net/axl-ssh-server.c` ran
  green through `--only=test-ssh-auth-qemu.sh` with the cache on, and now
  fails it by name. CI was never exposed (`--ci` runs uncached).

- **Concurrent makes in one tree could WIPE it mid-build.** The build-state
  signature was written to `$(BUILDDIR)/.axl-flags` with `$(file >…)` and
  hashed with `sha256sum` on the next line, both at parse time of every
  make. Two makes in one tree -- which the integration pool runs constantly
  -- and one truncates the file while the other reads it: the reader gets
  `e3b0c44298fc`, the SHA-256 of the empty string, the signature mismatches,
  and the Makefile deletes every `.o`, both archives and every `.efi`/`.so`
  under `$(PREFIX)` while the other workers are linking. It surfaced as four
  of five AArch64 ssh tests failing their first attempt with
  `ssh-server-selftest.so is empty`, `undefined reference to main` or
  `libaxl-cxxrt.a: No such file`, and the runner's retry hid it. Eight
  simultaneous NO-OP makes reproduce it. The flags are now written to a
  per-invocation temp file, hashed there and `mv`d into place, and the state
  file is written the same way; after the fix, 160 concurrent makes give 0
  wipes and 0 failures. `test/integration/test-build-state-race.sh` holds
  it deterministically -- reproducing by concurrency took six rounds, and a
  gate that fires one time in six is worse than none.

  **This corrects a diagnosis shipped in the entry above.** The race was
  first read as five workers colliding on one `ld -o`, and the fixture
  pre-build was described as closing it. The pre-build narrows it (five
  workers no longer rebuild the library and the fixture at once), which is
  why the symptom became hard to reproduce, but a make *parse* alone is
  enough to wipe and every test parses several. `lib/console-device-lib.sh`'s
  `flock` is a local mitigation of this same Makefile bug.

- **The unit harness accused a healthy binary of hanging when its own
  timeout fired.** `test_count_results` decided "stalled" from log shape
  alone -- a `=== X Tests ===` header with no `=== Results:` footer -- while
  `test_run_foreground` discarded the one fact that settles it, `timeout`'s
  exit status. All of `test-axl.sh` runs in one
  QEMU under one limit, so a truncated log always names whichever binary was
  in flight, and it said "it hung or faulted (likely an infinite loop or a
  firmware call that wedged)". It named `AxlTestSsh` four times under box
  load, against a binary that runs in ~1 s of a 120 s limit. The status is
  captured now and the message branches three ways: the harness's own limit
  (124) reports the limit and says the named binary did not necessarily
  hang; a kill from outside (128+N -- the OOM killer, on the box this is
  about) says so and states that the limit was NOT reached; a run that
  ended on its own says it faulted or reset, which is the only thing left
  once a hang is excluded -- that branch used to blame "an infinite loop",
  which is exactly what cannot end a guest early. The harness passes no
  `timeout -k`, so its own kill is always 124; `-k` yields 137 only against
  a child that ignores SIGTERM, which is neither of the two over-general
  readings this went through on the way here.

- **A breached wall-clock budget no longer swallows the pass-count ratchet.**
  The `TEST_MAX_DURATION` check `return`ed before the ratchet block, so a
  slow run neither checked its count nor recorded it -- which is why four
  load-failed `verify.sh` runs left the committed baseline four assertions
  short, and why a genuine count regression on a loaded box would have been
  reported only as "took too long". It folds into the final exit now, the
  way the leak verdict beside it already did. The baseline write is not
  gated on it: unlike a leak, a slow box cannot inflate a pass count.

## 4.7.5 — 2026-11-09

### Fixed

- **`axl_unsetenv` of a variable that is not set printed "set: NAME not
  found" on the EFI 1.x shell, and failed on the UEFI shell.** The old shell
  has no programmatic SetEnv, so AXL deletes through the shell's own
  `set -d NAME`, which complains about a missing name into the caller's
  output. A script clearing a variable that may be unset (`do lookfor=` in a
  Dell `fd.nsh`) showed the message on every run. On the UEFI shell, EDK2's
  `SetEnv(name, "")` returns `EFI_NOT_FOUND` for a missing name, so
  `axl_unsetenv` returned `AXL_ERR`.
  - Deleting a variable that is not set now returns `AXL_OK` and prints
    nothing, on both shells, as POSIX `unsetenv` does.
  - An empty name is `AXL_ERR` on both.

## 4.7.4 — 2026-11-07

### Fixed

- **`axl-install-toolchain aa64` failed behind a proxy that refuses
  developer.arm.com.** In October 2026 `www.arm.com` moved to a certificate
  from the new "GlobalSign GCC E46 OV TLS CA 2025" intermediate. Dell's
  intercepting proxy did not trust it and returned its own "Certificate
  Error" page in place of the tarball. Over HTTP/2 that broke curl
  (`(56) Remote peer returned unexpected data while we expected SETTINGS
  frame`); over HTTP/1.1 it failed the SHA256 check. `developer.arm.com`
  only 302-redirects to ARM's blob store, which the proxy still allowed.
  - The tarball is now fetched from `armkeil.blob.core.windows.net` first,
    with `developer.arm.com` as the fallback. Whichever answers must match
    the pinned SHA256, and the receipt records the URL that delivered.
  - A web page that arrives in place of the tarball is reported as one,
    with its title, rather than as a bare checksum mismatch.
  - With `AXL_INSECURE_FETCH=1` already set, the failure hint no longer
    offers that flag again.
  - `install.sh` and `axl-install-toolchain` send every download as
    `--http1.1` when the host's curl accepts that option (7.33+), so a
    proxy's page arrives as content the installer can name rather than as
    broken h2 framing. An older curl, such as EL7's 7.29, downloads as
    before.
- **`axl-install-toolchain` left every downloaded tarball in `/tmp`.**
  `new_tmpdir_dl` returned its directory through `$(...)`, a subshell, so the
  cleanup list never saw it and the EXIT trap removed nothing: about 96 MB
  per aa64 install, and 55 MB per x64 install. The directory now comes back
  in a variable, and the trap removes it.
- **`install.sh`'s remedy for a failed toolchain step named an `axl` that
  might not run.** It printed `axl toolchain install <arch>` even when its
  own bin dir was off `PATH` or sat behind an older `axl`, such as the
  `/usr/bin/axl` a `.deb` install leaves. Running the hint then gave
  `axl: unknown command 'toolchain'`. The `Finish it with:` and `Skip it next
  time with:` lines now print the full path to this install's `axl` unless
  the bare name already resolves to it.

## 4.7.3 — 2026-09-17

### Added

- **`axl_volume_pick_free_fsn()`, `axl_volume_map_is()` and
  `axl_volume_unmap_device()` in `<axl/axl-fs.h>`, for programs that name
  volumes themselves.** `pick_free_fsn` returns the lowest free `FS<n>` from
  `AXL_VOLUME_FSN_FLOOR` (20) up, keeping no state between calls. `map_is`
  says whether a name belongs to a given device, not just whether it is in
  use. `unmap_device` removes every name that maps to a device, for a volume
  that is going away, and leaves alone a name that has moved to another
  volume. The `axl_volume_set_map()` docs now say that setting a taken name
  takes it from its holder.

### Changed

- **`mkrd`, and volumes published with `axl_fs_provider_publish()` (9p
  mounts), are named `FS20` or above, out of the range the shell's `map -u`
  normally hands out.** Both used to take the lowest free `FS<n>` — `FS1` on a
  system with one boot volume. `map -u` names each volume that has no name
  from a counter of its own (`FS<mFsMaxCount++>`), which starts at the number
  of volumes named at boot and never checks the map, and `SetMap` removes
  whatever held the name first. The lowest free number is exactly that
  counter's next value, so the next volume `map -u` named (a USB stick, or a
  disk whose driver was just loaded) silently took over the RAM disk's or the
  mount's `FS<n>`, and a script writing to it wrote to that volume instead.
  The counter reaches `FS20` only after `map -u` has named enough new volumes,
  or at once on a system that boots with twenty or more; a RAM disk's label
  stays the stable name to script against. A freed number is reused.
  `9p mount` now reports `fs20:` where it reported `fs1:`.

### Fixed

- **`axl_fs_provider_unpublish()` removes the volume's shell names by device
  path, not by the name publish assigned.** Once that name had moved to
  another volume (a user's `map`, or `map -u`), unpublishing took it from that
  volume; and names added since (a user's alias, or the ones a `map -r`
  generates) were left pointing at a volume that no longer exists. `mkrd -d`
  uses the same helper.
- **`axl_volume_map_name()` no longer returns a shortened name.** Given a
  buffer too small for the name, it returned the name cut short (`fs2` for
  `fs20`), which names a different volume. It now fails, and it and
  `axl_volume_map_alias()` leave the buffer untouched on failure, as
  documented.
- **`mkrd` gives the right advice when it is re-run, and on the old EFI 1.x
  shell.** A re-run of an existing disk says "reused"; it said "created" when
  the disk had no shell name. It reports the disk's real size, and that an
  explicit `-s` was ignored; it printed the size asked for. On the old shell,
  a re-run once `map -r` has mounted the disk reports the `fsN` it got and
  asks for nothing; it asked for another `map -r`, which re-probes every block
  device. On the modern shell, a re-run gives back a name it finds missing: an
  `FS<n>` when only the label is left (it printed
  `mapping : AAA: (alias AAA:)` and left the disk out of a bare `map`), and
  the label alias after a `map -r` dropped it. The `FS<n>` stays the primary
  name, and the note about `map -r` appears only when `mkrd` set a name in
  that run. With no free name from `FS20` to `FS255`, `mkrd` exits 0 and
  points at `map -u`, or, for a disk that still has a name, at that name and
  `map -r`, since `map -u` skips a disk that has one; it exited 1 with no
  advice although the disk had been created. `mkrd -d` on the old shell no
  longer mentions `map -u`, which that shell does not have, and `mkrd -l`
  shows the label as an alias only when it maps to that disk.
- **`axl_volume_map_name()` takes only `fs` and digits for a volume's `fsN`.**
  A custom name that merely started that way (a label `fs1a`) was returned as
  the volume's `fsN`, so `mkrd` took a disk with only that label for one that
  had its `FS<n>`.

## 4.7.2 — 2026-09-17

### Fixed

- **Creating or destroying a RAM disk no longer runs the shell's `map -r`.**
  `axl_ramdisk_create`, `axl_ramdisk_destroy` and `axl_ramdisk_register_image`
  all called `axl_map_refresh()`, which runs that command — the one `mkrd`'s
  own help says you will not need. It is not a local operation. Before it
  rebuilds the shell's map list (dropping every user-made name, each mapping's
  remembered current directory, and `%path%`), it calls
  `ProbeForMediaChange()`: a dummy `ReadBlocks` against every physical block
  device, which lets each one *report* a media change. A device that does has
  its BlockIo re-installed, tearing down the partition and filesystem stack
  above it — underneath handles that a running `startup.nsh`, or an open
  editor, still holds.

  That is the mechanism matching a field report of `edit` failing with "Read
  File Failed", small files coming back truncated, and a user's map name
  needing an unmap and remap after a `startup.nsh` created a RAM disk. The
  causation was never isolated on that hardware — the hazard is removed
  regardless, and it bought nothing on a modern shell: EDK2's RamDiskDxe
  already connects the new handle inside `Register`, and `mkrd` names the disk
  with `EFI_SHELL_PROTOCOL.SetMap`, which has no global side effects. Verified
  in QEMU: a create still shows as `FS<n>: Alias(s):<LABEL>:` and is usable
  with no `map -r`.

  **On a shell with no programmatic `SetMap` (the old EFI 1.x shell), `mkrd`
  now prints `Run 'map -r' to mount the disk` instead of running it for you.**
  The disk is created and connected either way; the script decides when the
  shell's map is rebuilt. `mkrd -d` likewise names the command when a mapping
  outlived the device, rather than refreshing on your behalf.

  `scripts/check-no-inner-map-refresh.py` keeps it that way: a behavioural test
  cannot catch a reintroduction on a nesting shell, because
  `EFI_SHELL_PROTOCOL.Execute` runs the refresh in a nested shell image whose
  map rebuild is invisible from outside.

- **`axl_ramdisk_register_image` connects the new device's handle, not every
  handle in the system.** It used the equivalent of the shell's `connect -r`,
  which re-binds drivers under unrelated controllers. It now resolves the
  handle by BlockIo, then by DevicePath, and connects that one recursively —
  falling back to the system-wide form only when neither resolves, where it is
  the difference between binding a block driver and binding nothing.

## 4.7.1 — 2026-09-05

### Added

- **`axl toolchain list --porcelain` — the machine form, so the human one could
  finally be laid out for a human.** One tab-separated row per arch and nothing
  else: no banner above it, no `install with:` advice below. Seven fields, and
  the position is the label — `arch`, `version`, `root`, `gcc`, `g++`, `builds`,
  `reason`.

  There was no machine form before, so everything that needed a value parsed
  the human listing by column index. The cost was never the parsing; it was
  that the rendering could not move, and had not: the second compiler state
  could only be *appended*, which left the path sandwiched between the two
  states in the line a human reads. Tab-separated rather than JSON because
  every consumer is a shell script and `jq` is not among the tools `install.sh`
  requires. See `AXL-Distribution-Design.md` §21c.

### Changed

- **`axl toolchain list` reads like a report.** One fact per line in the order
  you ask for them — whether it is there, where it lives and how much disk that
  is, exactly which compiler it is, and what will actually build. The path gets
  its own line. The state is spelled as what you *have* (`gcc + g++`,
  `gcc only, no C++`, `not installed`) instead of a status token, and each
  installed root now reports its **size on disk** — the number that decides
  whether `axl toolchain uninstall` is worth running.

- **`axl list` shows the size of each SDK root**, for the same reason: the line
  directly under it advises `axl prune`.

### Breaking (packaging)

- **A bare `axl` exits 2 rather than 0.** The command list still prints on
  stdout — putting it one keystroke away is the point of the dispatcher — but
  supplying no command is the same mistake `axl use` with no version and
  `axl <unknown>` already exit 2 for, and `axl "$cmd"` with an empty `$cmd`
  reported success for doing nothing.

  Filed here rather than under Changed because an exit status is an interface:
  no code stops compiling, but `axl && …` in a script now takes the other
  branch. Nothing in this tree, and nothing in any consumer checked here,
  depends on it.

### Fixed

- **`axl --help` offered two commands that could not run.** `axl gdb-sample`
  died with a bash syntax error (it is a gdb `-x` script, loaded inside gdb,
  with no shebang) and `axl common` was a silent no-op (`axl-common.sh` is
  *sourced* by `run-qemu.sh`). Both shipped mode 0755 in the v4.7.0 host-tools
  tarball, and `axl` offers exactly the executables in `libexec/axl`.

  `scripts/install.sh` had the right rule for the same file list all along — a
  shebang is what decides, so a file that cannot be run is staged 0644 — while
  `make-host-tools-tarball.sh` staged everything 0755 with one hand-written
  exception. Both already read the file list from the Makefile so *it* could not
  drift; the mode rule was the copy that did. It now lives in one place both
  staging paths source.

- **`axl-install-toolchain` failed when run through its own symlink** — which is
  how it is normally run, since `install.sh` links every `bin/` tool into
  `--bin-dir`. It resolved its prefix from an unresolved `$0`, so it looked for
  its siblings in `~/.local` and reported `axl_handle_version: command not
  found` followed by `axl-toolchains.conf not found`. It was the only tool in
  `bin/` not resolving `$0`; `axl`, `axl-cc` and `axl-c++` all did. A missing
  `axl-common.sh` is now a named, fatal error instead of a silent fall-through.

- **`axl --help` said `axl-cc` never uses the host's gcc**, which 4.7.0 made
  false in the release that shipped it: `AXL_TOOLCHAIN=auto` is the x64 default,
  so a C build with no bare-metal toolchain uses the host's own gcc. The reader
  most likely to hit that line is the C-only x64 consumer the feature exists
  for. It now states the fallback, says C++ still needs the cross toolchain, and
  points at `axl toolchain list` / `axl toolchain install` rather than the
  lower-level installer.

- **`axl prune` asserted that skipped roots were not ours, then asked whether
  they were.** One message stating a fact and retracting it three lines later —
  and on a long-lived machine the retraction was the true half. Its remedy could
  not work either: it said to re-run the installer to re-mark the root, but the
  installer only ever marks the root the *manifest* names, never the superseded
  ones the message is printed about.

- **`axl toolchain uninstall --dry-run` refused instead of previewing.** The
  parent-writability check ran before the report, so on the ordinary
  configuration — `/opt` root-owned — a dry run exited 1 with "cannot remove"
  and answered none of what was asked, at the moment the answer is worth most.
  It now previews and reports that the real run needs root. `axl prune
  --dry-run` on the same machine already previewed and exited 0; two dry runs
  with opposite contracts is a coin flip for the reader.

- **`axl version` gave a manager that is *older* than the SDK the one piece of
  advice that cannot help it.** Both directions printed "`axl update` moves
  both" — true after `axl use <older>`, and exactly wrong for a manager from
  4.6.0 or earlier, which predates the code that moves the manager and so
  cannot carry itself. That case now gets the one-time bootstrap, and the
  release notes no longer ask you to compare two numbers by eye against a web
  page to find out which case you are in.

- **`axl toolchain list` could name a directory that is not a toolchain root,
  and measure it.** A root is derived from its locator as
  `dirname(dirname(...))`, so `AXL_X64_GXX=/usr/bin/g++` — an ordinary distro
  cross-gcc — yields `/usr`, and a locator one component short yields `/`. Both
  were printed as the toolchain's location, and with sizes added both were
  measured: `du -sh /usr` reported 11G as the size of a toolchain, and `du -sh
  /` walked the whole filesystem for 389G. A bare name on `PATH` yielded `.`,
  which reached `--porcelain` as a relative path where the contract promises
  absolute. `axl update` already declined all three, by a condition written
  inline; that condition is now one predicate both callers share.

## 4.7.0 — 2026-09-05

### Upgrading — one-off steps for an existing install

Nothing here degrades gracefully on purpose: the compatibility shims were left
out deliberately, so an existing install needs these once.

**Which of these apply to you** — three commands, before you change anything:

```sh
axl version                                   # manager version: < this release?
axl prune --dry-run                           # exactly what would be removed
ls -d /opt/*toolchain* /opt/x86_64-elf-gcc-*  # any toolchains we did not install?
```

1. **One manual step to get a self-updating `axl`.** `axl update` now updates
   the manager too — but the `axl` performing *this* upgrade is the old one,
   which does not know how yet, so it cannot bootstrap itself. Once per
   machine:

   ```sh
   curl -fsSLO https://github.com/aximcode/axl-sdk-releases/releases/latest/download/install.sh
   sh install.sh --host-tools                  # once; then never again
   axl update                                  # moves both from here on
   ```

   **You need this if `axl version` reports a manager older than this
   release** — which is every install made at v4.6.0 or earlier, because
   `install.sh` only ever created a manager when there was none. Verify
   afterwards with `axl version`: the manager row should have moved.

2. **`axl prune` has been a no-op since v4.6.0 — dry-run it before trusting
   it.** It removed *nothing* on any install from v4.6.0 onward and still
   exited 0, so nothing has been cleaned up since then and whatever
   accumulated is still on disk. It now also prunes superseded **manager**
   roots, which never had a bound at all.

   How much that actually removes depends on your history: a machine that has
   only ever held one SDK version and one toolchain generation has nothing to
   collect and will report exactly that. A machine that has been through
   several upgrades may drop several roots at once, including toolchains at
   ~235 MB installed each.

   ```sh
   axl prune --dry-run     # read this before the real run
   axl prune
   ```

3. **If you keep your own toolchains beside ours, read that dry-run
   carefully.** `axl prune` matches toolchain families by a name pattern
   derived from the manifest, **not** by whether we installed them. A
   hand-placed `/opt/arm-gnu-toolchain-13.2.rel1-x86_64-arm-none-eabi` — a
   *different* target triple, nothing to do with this SDK — matches
   `^arm-gnu-toolchain-[0-9]` and is a deletion candidate. Verified, not
   theoretical.

   **Where the line falls, measured:** prune protects the one the manifest
   names and then keeps the newest of whatever is left, so *one* foreign
   toolchain beside ours is kept and reports `nothing to remove`. Exposure
   starts at **two** foreign members of the same family — the oldest becomes a
   candidate. Until pruning is ownership-based, keep private toolchains
   outside the directory the manifest points into, or always dry-run first.

4. **Re-run the installer if you use a custom `--bin-dir`.** The directory the
   command links live in is now recorded in the prefix
   (`share/axl/bin-dir`); installs made before this release have no such file,
   so `axl use` / `axl uninstall` keep guessing it from the environment. One
   `install.sh` run writes it. No action needed if you never passed
   `--bin-dir`, since the guess was already correct.

5. **`AXL_BIN_DIR` now affects `install.sh` too**, not just `axl`. Previously
   the dispatcher honoured it and the installer ignored it, which is how the
   two came to disagree. If you set it, both now use it.

6. **If a CI image or machine-level policy relies on the build failing loudly
   when the x64 bare-metal toolchain is absent, set `AXL_TOOLCHAIN=axl`.** The
   x64 default is now `auto`, which falls back to the host's own `gcc` instead
   of failing when the toolchain isn't found — a relocated toolchain launched
   without `AXL_X64_GCC` exported, or a CI image whose `/opt` was wiped, used
   to fail with `x64 C compiler not found at /opt/...` and now builds quietly
   with a different compiler instead. No working build breaks; a policy that
   depended on the *failure itself* as a guarantee does. `AXL_TOOLCHAIN=axl`
   restores the old hard-fail-if-missing behavior.

### Added

- **`axl update` now updates the cross toolchain too — but only for arches you
  already have.** The SDK *pins* the toolchain: `axl-toolchains.conf` ships
  inside the SDK, so a release that pins a newer gcc used to move the SDK and
  leave the compiler behind. Since x64 defaults to `AXL_TOOLCHAIN=auto` that
  failure is **silent** — `axl-cc` simply falls back to the host gcc for C
  instead of saying anything — so `axl update` was quietly leaving the install
  in a state its owner could not see.

  `axl update` now asks, *before* it touches the SDK, which arches actually
  have a toolchain, and passes the answer to the installer's existing
  `--toolchain x64|aa64|all`. The order is the whole trick: asked afterwards,
  the manifest names the version you are *about* to get, so "is it installed?"
  would answer about the wrong thing and fetch nothing on precisely the upgrade
  that needed it.

  **An arch you do not have is never downloaded.** A C-only consumer with no
  bare-metal toolchain is exactly who `auto` exists for, and a routine update
  must not post them ~55–96 MB; likewise an x64-only machine never receives
  aa64. Presence is decided by *asking the compiler* — either locator, `gcc` or
  `g++`, with `AXL_<ARCH>_GCC` / `AXL_<ARCH>_GXX` overrides honoured — because a
  partial extract leaves the directory there and nothing in it.

  **`AXL_TOOLCHAIN=host` (or `cross`) declines, and says so.** If you have told
  AXL you build with another compiler, a leftover bare-metal root under `/opt`
  is not a request to refresh it. `auto`, `axl` and unset keep the new
  behaviour, and a value that is none of the four is now an error rather than a
  silent fall-through -- `axl-cc` refuses the same four names (it exits 1; this
  exits 2, matching `axl`'s own other argument refusals).

  **A toolchain located by `AXL_<ARCH>_GCC` / `_GXX` is declined too, per
  arch** — with the command that actually moves it. `axl-install-toolchain`
  reads no override and always writes `<prefix>/<pinned-name>` under `/opt`, so
  carrying such an arch would `sudo`-install a *second* toolchain beside yours
  rather than updating it. You get the reason, the path it found, and
  `axl toolchain install <arch> --prefix <parent>` — plus a note that this
  writes a new root and leaves your variable pointing at the old one until you
  re-export. When the locator is a bare name on `PATH`, or somewhere like
  `/usr/bin`, no prefix can be derived and none is invented: you get
  `--prefix <dir>` to fill in rather than `--prefix .` or `--prefix /`.

  **`axl toolchain list` gained a fifth field**, `gcc:installed` /
  `gcc:MISSING`, so it no longer reports `g++:MISSING` about a tree `axl update`
  is about to refresh. Appended, so field 3 and the field-4 root path keep their
  positions; an empty `AXL_<ARCH>_TOOLCHAIN_DIR` now prints `(unset)` there
  rather than collapsing and shifting every later column.

  With it, **`list`'s presence test widened**: it was `-x <locator>` and is now
  the same probe `axl update` uses, so a locator holding a bare name resolved on
  `PATH` counts as installed here too. `list` was answering a narrower question
  than the command that acts on it.

  In short: an explicit flag wins, then an explicit `AXL_TOOLCHAIN`, then what
  is on disk — and a malformed flag or variant is refused **before** the manager
  self-update, so a bad argument never costs a re-exec first. (The full
  precedence table is in `docs/AXL-Distribution-Design.md` §21a.4a; it is not
  restated here, because a second copy of an ordering is the thing that keeps
  drifting from it.)

  **New: `axl update --no-toolchain`**, because carrying the toolchain wants the
  network and (for `/opt`) `sudo`, and making that the default created a path
  that can fail where it used to succeed. It updates the SDK and the manager
  only. Passing it together with `--toolchain` is refused, before the manager
  phase runs; `--no-toolchain=VALUE` is refused by name.

  > It is a **hard error against a manager older than this release** — the old
  > `axl` forwards the flag and `install.sh` dies on it. No shim: every consumer
  > gets a new manager at its next `axl update`.

  **A failed toolchain step no longer looks like a failed install.** It used to
  run under `ensure`, whose `die` fired *after* the SDK was already linked and
  skipped `axl prune`, the PATH advice and the closing banner — so a network
  hiccup left you with a toolchain error and no confirmation. The step is now
  non-fatal: the banner reports the SDK version that did install **plus** a
  marked line saying the cross toolchain did not, with `axl toolchain install
  <arch>` as the remedy — and the installer still exits non-zero.

  `axl use <version>` deliberately does **not** carry the toolchain: a rollback
  should not move the compiler underneath you. All of the above is pinned by
  `test-install-lifecycle.sh` steps 8h, 8i, 8ib, 8ic, 8id, 8j, 8k and 8L, against
  a fixture where each SDK version pins a different toolchain root.

- **`axl update` now updates `axl` itself.** The manager root carries the
  dispatcher *and* the `install.sh` every verb execs, and `install.sh` used to
  install a manager only when there was none — so it froze at whatever version
  first created it and no fix to either ever reached an existing machine.
  Measured by the lifecycle test: two SDK upgrades left `axl --version`
  reporting the version from the first install.

  `install.sh` now keeps the manager tracking the version being installed
  (`already_installed` still short-circuits, so a current manager costs one
  small request), and `axl update` updates the manager **first**, then re-execs
  the new `axl` to do the SDK — so a fix to `install.sh` applies on *this*
  update rather than the next one. `AXL_SELF_UPDATED` guards the re-exec
  against a loop, the re-exec happens only when the manager actually moved, and
  a manager that cannot be fetched warns and falls through rather than blocking
  the SDK update.

  **The manager only ever moves FORWARD.** `axl use <older>` returns before the
  manager logic, so that path was always safe — but `install.sh --version
  <older>`, the command the notes above teach and the one a consumer pins in
  CI, runs the full install path and *did* roll the manager back, stranding
  the user on an installer too old to fix itself. The comparison is now a
  `sort -V`, not a `!=`.

  **`axl update` no longer forwards arbitrary arguments into the manager
  step.** `--use`/`--uninstall`/`--host-tools` are refused by name the way
  `--version` already was — `axl update --uninstall` deleted the manager root
  and then exec'd a path inside it — and `--toolchain`/`--prune` are dropped
  from the manager phase, where they `die` *after* the manager has already
  moved, producing a false "could not update" and skipping the re-exec. The
  re-exec decision reads the manager's version file rather than the
  installer's exit status, since that status also covers five advisory steps
  that can fail on a manager that updated fine.

- **`axl version` — the manager and the SDK, which are not the same number.**
  `axl --version` is the *program* version, and since §20 M2 the program lives
  in the manager root, so on a real install it answers a different question
  than "which SDK am I using" — and the two legitimately diverge the moment you
  `axl use <older>`. The SDK version was previously reachable only as a *path*,
  via `--print-prefix`. `axl version` prints both with their prefixes, and says
  why they differ when they do. `--version` keeps its conventional meaning.

- **A consumer install is now proven to compile C++, not just C.**
  `test-consumer-install.sh` compiled `hello.c` and nothing else;
  `test-sdk-tarball.sh` asserted `bin/axl-c++`, `hello.cpp` and
  `containers.cpp` were present *by name* and never ran the C++ driver. Every
  real C++ test in the suite builds in-tree — the one caller whose success
  proves least about an install. So the C++ half of the SDK reached users on a
  file listing.

  It now compiles `hello.cpp`, and links `cxx-errors.cpp` with `-fexceptions`,
  against the installed tree on both `debian(dash)` and `fedora(bash)`. That
  is a strictly larger ask than C: it needs the toolchain's
  `libstdc++`/`libsupc++`, the four `axl-cxxrt-*.o` glue objects and the
  exceptions linker script. Verified by removing `elf_x86_64_efi_eh.lds` from
  staging — both new assertions fail on both distros while the C one stays
  green.

- **`test/integration/test-install-lifecycle.sh` — the install lifecycle, in a
  container.** Every other installer test checks one operation in isolation:
  asset resolution, idempotency, concurrency, a fresh machine. Nothing
  exercised the *sequence*, which is where versioned roots, a per-component
  `current` marker, a manager that must outlive what it manages, and a prune
  policy that deletes things actually interact.

  It installs three fabricated releases from a `file://` mirror and walks
  install → upgrade → upgrade → `axl list` → **downgrade** → `axl prune` →
  recover a pruned version → uninstall, re-checking after every transition
  that `axl` itself still runs. Podman; the releases are local `file://`
  mirrors so no release is fetched over the network, though the run does pull
  its image and `apt-get install curl`. SKIPs cleanly without podman. Fixture
  builders moved to `release-fixture.sh`, shared with
  `test-installer-assets.sh` rather than copied, and its libexec staging is
  read back from `make print-HOST_TOOL_FILES` rather than hand-listed.

  It found the `--bin-dir` bug on its first green run, and it is the
  test that would have caught `axl prune` silently doing nothing from v4.6.0
  onward.

- **`axl toolchain list` and `axl toolchain install`.** The dispatcher managed
  SDK versions and toolchain versions in two unrelated vocabularies: `axl list`
  / `axl use` for one, and a separate program name you had to already know for
  the other. There was no way to ask the question every consumer has — *do I
  have the compiler this SDK pins?* — without reading `axl-toolchains.conf` and
  stat-ing a path out of it by hand.

  `list` reports both arches with their pinned version, the resolved directory,
  and `installed` / `MISSING` — **asking the compiler**, not stat-ing the
  directory, because a partial extract leaves the directory there and nothing
  in it. `install` delegates to the SDK's `axl-install-toolchain`.

  **There is deliberately no `toolchain update`.** The toolchain is not
  user-versioned: the SDK prefix pins it, so moving between toolchains *is*
  `axl use <version>`. The verb exists only to say so and point there.

  Both resolve the **current SDK**, not the prefix `axl` runs from — since §20
  M2 those differ, and the manifest and installer are SDK content. Both
  manifest layouts are tried (`share/axl/` when installed, `scripts/` in a
  checkout), matching what `install-toolchain.sh` has always done.

- **`axl-cc --print-toolchain` — ask which compiler will actually build.**
  Resolves for `--arch` and prints the bare variant word (`axl`, `host` or
  `cross`), then exits, before any compilation work — so it answers on a stage
  that cannot build, and needs no sources. It exists so there is ONE owner of
  that resolution: `axl toolchain list` calls it rather than re-probing the
  locators itself, which is the drift `make check-flag-parity` exists to catch
  one layer down.

- **`AXL_TOOLCHAIN=auto` — x64 no longer needs the bare-metal toolchain for a
  C-only build.** Three of AXL's four measured consumers are C-only, and
  until now the only thing the 239 MB `x86_64-elf` cross bought any of them
  was C++, which they don't use. `axl-cc`'s x64 default is now `auto`: it
  builds with the bare-metal cross when `axl-install-toolchain x64` has put
  one under `/opt`, and falls back to the *host's own* `gcc`/`binutils` — no
  `/opt` download at all — when it hasn't. `axl toolchain list` and `axl-cc
  --verbose` both say which one a build resolved to and why.

  The fall-back is strictly *freestanding*: `-nostdinc` against the host
  compiler's own header set (`stddef.h`, `stdint.h`, `stdbool.h`, … — not
  `limits.h`, despite the C standard calling it freestanding too), and no C
  library on the link at all. `<string.h>` / `<stdio.h>` / `<stdlib.h>` are
  not available; a compile that reaches for one now gets an appended note
  naming the mode and both ways out (AXL's own API, or install the bare-metal
  toolchain). `libaxl.a`'s own vendored code (libvterm, lzma, mbedTLS) still
  calls the plain C names, so a new archive, `lib/axl/<arch>/libaxl-standin.a`
  — the eleven weak leaf functions this SDK carried before P3 handed that job
  to newlib, rebuilt for the case newlib is absent instead of present —
  completes those links. It is invisible to a normal build: it exists only
  under `host`, inside the same `--start-group` as everything else, and
  `check-libc-overlap` now asserts every symbol in it stays weak.

  `AXL_TOOLCHAIN=host` is also available explicitly (x64 only — aa64 has no
  host binutils that emits `pei-aarch64-little`, so it's refused by name), and
  `AXL_TOOLCHAIN=axl` keeps today's behavior verbatim: unlike `auto`, it still
  hard-fails rather than falling back when the toolchain it names is missing —
  the reproducibility pin CI, or a machine-level "always bare-metal" policy,
  wants. **Nobody's working build changes**: a machine with the toolchain
  installed resolves to exactly the same compiler it always did; only a
  machine with *no* toolchain gains a working C build instead of a hard
  error — see the Upgrading note above if you relied on that hard error as a
  guarantee. C++ without a toolchain still fails, now naming the remedy
  instead of a bare "compiler not found". See
  [`AXL-Host-Toolchain-Design.md`](docs/AXL-Host-Toolchain-Design.md).

- **`axl toolchain uninstall <arch>`.** `auto` makes a toolchain's presence
  load-bearing to which compiler a build actually uses, so there needed to be
  a way back other than `rm -rf /opt/...` by hand. It removes the root
  `axl-toolchains.conf` names for `<arch>`, refusing one that has no
  `.axl-receipt` recording that this manager installed it — the same
  ownership guard `axl prune` applies, with the same remedy
  (`axl-install-toolchain <arch>` re-marks a root that predates receipts).

### Fixed

- **`axl prune` could delete a toolchain you installed yourself (§21).** It
  matched toolchain families by a name pattern derived from the manifest, not
  by whether we put them there — and ARM publishes its toolchains as
  `arm-gnu-toolchain-<ver>-…`, so a hand-unpacked tree for a *different target
  triple* matched. `AXL-Distribution-Design.md` §12.5 required "only roots
  recorded in a manifest we wrote" from the first draft; the code never did.

  `install-toolchain.sh` now writes a `.axl-receipt` into every root it
  installs, and `axl prune` deletes a toolchain root only if it carries one.
  It fails safe — no receipt means not ours — and `--dry-run` says what it
  skipped. The receipt is written *last*, after the tree is known good, so a
  failed install is never marked as ours.

  **Two foreign toolchains are needed to see it**, which is why it survived:
  with one, keep-newest hides it. Beyond the deletion, they also crowded out
  the generation of *ours* that keep-one-previous exists to retain.

  SDK and manager roots are unchanged and still prune by pattern —
  `axl-sdk-<semver>` is our namespace and nothing else creates that name.

  **Existing toolchains carry no receipt, so `axl prune` will not remove
  them** — and an unmarked root is not merely spared, it does not count
  toward `--keep` either, so it sits *outside* the policy rather than being
  deferred by it. On a machine with several superseded generations that is
  real disk (~235 MB each for x86_64-elf) staying put.

  ```sh
  axl-install-toolchain x64     # re-marks an already-installed root
  axl-install-toolchain aa64
  axl prune --dry-run           # now lists them as candidates
  ```

  The already-installed path writes a receipt for exactly this reason, so
  re-running the command is cheap and does not re-download — and it **warns**
  if it cannot write one (a read-only or managed `/opt`), because a remedy
  that silently does nothing is the bug it exists to fix. `axl prune` names
  what it skipped and why, in both dry and real runs, so a `/opt` that has
  quietly stopped being bounded is visible rather than silent.

- **`axl use`, `axl update` and `axl uninstall` ignored the `--bin-dir` the
  install was created with.** They recomputed it from
  `AXL_BIN_DIR`/`XDG_BIN_HOME`/`$HOME/.local/bin`, so on any install placed
  with an explicit `--bin-dir` — what a packager or a consumer's install script
  does — the links were written to a *different* directory than the ones on
  `PATH`. The rollback path therefore did not roll back: `axl use <older>`
  moved the marker and `axl --print-prefix` followed it, while the stale
  `axl-cc` on `PATH` kept compiling with the version you had just left. Same
  cause left `axl uninstall` removing one directory's links and leaving the
  other's behind.

  `axl` now takes the bin directory from its own invocation path when that is
  a symlink — `install.sh` links `<bin-dir>/axl -> <prefix>/bin/axl`, and the
  copy inside the prefix is a regular file, so a symlinked `$0` means we were
  reached through the `PATH` link and its directory is the answer.
  `AXL_BIN_DIR` still wins.

  Found by the new lifecycle test below, on its first run.

- **`axl prune` pruned nothing at all on a stock 4.6.0 install.** §20 M2 links
  `axl` out of the manager root, so prune runs with `PREFIX` =
  `axl-sdk-host-tools-<ver>` — which does not match `^axl-sdk-[0-9]`, because
  the character after the dash is `h`. The versioned-root guard therefore
  rejected its own manager, printed the "not a versioned root" message meant
  for a package install, and skipped every SDK root. The toolchain half failed
  for a second reason: it read the manifest from `$PREFIX/share/axl/`, and
  `make-host-tools-tarball.sh` writes only `share/axl/version`. So the command
  exited 0 having removed nothing, on every install since 4.6.0.

  The guard now accepts a versioned manager root, and the manifest falls back
  to the current SDK's copy — the toolchain families are a property of the SDK
  in use, not of the manager.

- **Superseded manager roots accumulated without bound.** §20 keeps the manager
  outside `^axl-sdk-[0-9]` so `axl use`/`axl prune` can never move or remove
  the thing that manages versions — but that invariant is about the *current*
  manager, not every generation of one. `axl prune` now walks
  `^axl-sdk-host-tools-[0-9]` too, protecting the current manager **and the
  prefix it is running from**: prune executes out of that tree's `libexec`, so
  pruning it would delete the running script and the `axl` on `PATH` together.

- **A manifest that disagreed with itself started a 40-minute compile.**
  `axl-toolchains.conf` names the x64 toolchain three times — a VERSION, a DIR
  that must contain it, and a literal URL — and `check-toolchain-conf` compared
  only the first two. With a bump that missed the URL, the download succeeds,
  the sha of the *old* tarball matches, it extracts cleanly, and `$gxx` (built
  from DIR) is still absent — at which point the installer printed one WARNING
  and fell through to a source build of GCC that ends in a working toolchain,
  hiding the inconsistency until the next bump.

  The gate now compares the URL's release tag *and* tarball name against the
  declared version (a plain substring test is not enough — the version appears
  twice, so changing one still matched). The installer treats a post-extract
  mismatch the way it already treats a checksum mismatch: manifest and artifact
  disagree, so it reports both halves and refuses. aa64 was never exposed —
  its URL is built from its VERSION.

- **The UEFI-tools tarball shipped `lsusb.efi` and `memspd.efi` without their
  name databases.** `share/` holds three curated JSON5 sidecars that the tools
  auto-discover beside their own `.efi` — `pci-ids.json5` (lspci),
  `usb-ids.json5` (lsusb), `jedec.json5` (memspd) — and the release workflow
  staged the first one only. The loop was written as
  `pci-ids.json5 pci-class.json5` when PCI was the only tool with a database
  and was never revisited when the other two grew theirs, so **every published
  `axl-sdk-uefi-tools-*` asset up to and including v4.6.0 is missing two
  files.** Verified against published bytes, not the workflow source. The
  installed SDK was never affected — `scripts/install.sh` staged all three;
  the two paths had drifted and nothing compared them.

  Both staging paths now read `share/` by **glob** — `scripts/install.sh`
  carried the same hand-maintained list and was one edit from the same bug.
  `make check-tools-sidecars` (new gate) rejects a revert to a list in either
  file, and also fails on a sidecar with no description, so that lands as a
  local gate failure rather than a dead tag build. Its own first version
  **could not fail** — it matched the glob as a substring of the whole step,
  and the comment explaining why a glob is used contains that literal string,
  so a staging line reverted to one file still read as clean.
  `test/integration/test-tools-sidecars-gate.sh` pins that exact scenario
  along with five other ways the gate could go blind. The workflow refuses to
  publish if the glob yields fewer than three. The tarball's `README.txt`
  derives its sidecar section from `share/` too.

  **This reaches users at the next tag**; the v4.6.0 asset stays incomplete.

- **`README.txt` in the UEFI-tools tarball is now pure ASCII.** Its
  `ASCII_FOLD` was applied to the generated tool list only, so the
  hand-written tail shipped em-dashes and a `§` into a file read with `cat`
  at the UEFI Shell, which draws a block per non-ASCII byte. The section sign
  folds to the spelled-out word, keeping iPXE's GPL-2.0 section 3(b) written
  offer legible rather than merely present.

### Removed

- **`scripts/build-packages.sh` and `packaging/postinst.sh` (D7).** The
  `.deb`/`.rpm` retired with D2 and stopped being published then; the flagship
  consumer has now moved to `install.sh`, so the local package build has no
  remaining user. There is no `fpm`/`rpmbuild` path in the tree. A consumer
  whose policy mandates a signed package (`AXL-Distribution-Design.md` §17.4)
  gets one rebuilt from git history — the script pinned no state. This
  completes the §14–§19 distribution series.


## 4.6.0 — 2026-09-02

### Added

- **`AXL_INSECURE_FETCH=1` — skip TLS verification on the SDK's own downloads.**
  Opt-in, default off. For a host behind a corporate MITM proxy whose CA is not
  installed: a coworker on a fresh WSL image could install the SDK and then had
  `axl-install-toolchain` die at `curl: (60) SSL certificate problem`.
  Interception is org-wide, so it reaches every consumer behind the proxy.

  **The two sites it affects are not equally safe, and the docs say which is
  which.** `install-toolchain.sh` verifies against a SHA256 that *ships in the
  SDK* (`axl-toolchains.conf`) — pre-shared and out-of-band, so no interceptor
  can forge a tarball matching it, and `-k` there costs nothing.
  `packaging/install.sh` verifies against a `SHA256SUMS` it fetches from the
  *same base URL* as the assets, so whoever can substitute one can substitute
  the other: its guarantee drops from **authenticated** to
  **corruption-resistant**. That is still useful, and genuinely sound for a
  caller that pinned hashes out of band — which the flagship consumer does —
  but it is not "the hash is the trust anchor", and `install.sh` prints exactly
  that whenever the flag is on.

  A failed toolchain fetch now names both ways out — install the CA, or set the
  flag — *before* the x64 path falls back to a ~30-minute source build.

### Changed

- **The manager is now its own component (§20 M2).** `install.sh` installs the
  host-tools component alongside the SDK and links `axl` from *it*, so the
  thing that manages versions is no longer one of the versioned things.
  `axl use` and `axl prune` cannot move or remove it: `prune` walks
  `^axl-sdk-[0-9]` and the manager is `axl-sdk-host-tools-<ver>`, so it needed
  no new root. `axl-cc`, `axl-c++` and `axl-install-toolchain` still come from
  the SDK prefix — following the active version is the point of switching it.
  The host-tools tarball now carries the installer (mode 0644) so the manager
  can self-update.

### Fixed

- **`axl --print-prefix` named the wrong tree after `axl use`.** It printed the
  prefix `axl` itself lives in, which was right only while `axl` was always
  inside the active SDK. It now resolves the `current` SDK marker and follows
  `axl use`, falling back to its own prefix for a source-tree stage or a
  host-tools-only install. Every path a consumer wants from it — headers,
  libs, `share/axl/pci-ids.json5` — is SDK content.

## 4.5.0 — 2026-09-02

### Breaking (packaging)

> Your **code** is unaffected — `axl.h` and the ABI are unchanged, and anything
> that compiled and linked against 4.4.0 still does. What breaks is anything
> that **fetches or installs** the SDK: asset names, and the packages. See
> `docs/RELEASING.md` §"Two kinds of breaking change".


- **The `.deb` and `.rpm` are no longer published.** `install.sh` replaces
  them; see the install section of `README.md`. A consumer that runs
  `apt install ./axl-sdk.deb` or `dnf install ./axl-sdk.rpm` must move to it.
  The one capability genuinely lost is a weak dependency on the QEMU stack,
  which the installer replaces by probing and printing the distro command.
  If a policy requires a signed package, ask — `scripts/build-packages.sh`
  still builds one.

- **Every release asset is renamed and versioned.** One format string now
  names all of them, `axl-sdk-<component>-<ver>[-<arch>].tar.gz`:

  | was | is |
  |---|---|
  | `axl-sdk-<ver>-linux-x86_64.tar.gz` | `axl-sdk-linux-<ver>-x86_64.tar.gz` |
  | `axl-sdk-host-tools.tar.gz` | `axl-sdk-host-tools-<ver>.tar.gz` |
  | `axl-sdk-tools-<arch>.tar.gz` | `axl-sdk-uefi-tools-<ver>-<arch>.tar.gz` |

  **Anything pinning a filename, or fetching through
  `releases/latest/download/<asset>`, breaks.** Only `install.sh`, `VERSION`
  and `SHA256SUMS` keep stable names — they are the only ones fetched by a
  reader who does not yet know the version, and `install.sh` resolves the rest.
  `axl-sdk-tools` → `axl-sdk-uefi-tools` is the load-bearing rename: it is the
  one asset whose contents run on the machine *under test*, not the one that
  downloaded them.

- **`axl-sdk-host-tools` and `axl-sdk-uefi-tools` are no longer tarbombs.**
  They unpacked 6 and 43 entries respectively into the caller's working
  directory; each now extracts to a single versioned root matching its own
  name. **A script that extracted them with `tar xf … -C <dir>` finds its
  files one directory deeper.** `install.sh` handles both shapes, including on
  releases published before this one.

### Added

- **`lsacpi` now shows who GENERATED each table, and `-v` gives the
  dmesg-equivalent row.** Asked why a 2-socket Grace server publishes 19
  SSDTs, the inventory could not answer: signature, length, revision and OEM
  strings leave 19 near-identical rows. The **creator ID** splits them
  instantly — six carry `INTL` (hand-written ASL through Intel's iASL) and
  thirteen carry `ARMH` (generated by firmware at boot, which is why they
  arrive in repeated sizes). That column is now in the **default** row,
  because it is the field people actually arrive needing.

  `-v` adds the physical **address**, OEM revision and creator revision —
  matching what Linux prints at boot. The address is what proves N tables
  sharing a length are N *distinct* tables rather than one counted N times.
  It sits behind `-v` purely on width: the default row is 50 columns and
  fits any console, while the full row passes 80 and a UEFI console wraps.

  `--json` carries all of them plus the address unconditionally — no column
  budget there, and a consumer diffing two machines wants every header field.
  Every field was already parsed into `AxlAcpiHeader`; only the printing was
  missing. A table whose creator field is zeroed (QEMU's BGRT) renders `-`
  rather than a blank column, the same way the FACS row reports its absent
  fields.

- **`--json` now works in every `lsacpi` render mode.** It was honoured by
  the table inventory alone; `lsacpi MCFG --json`, `lsacpi -n --json` and
  `lsacpi -s --json` parsed the flag, dropped it, printed text and exited 0.
  A single table now emits the same header schema the inventory row does,
  plus its typed decode (`mcfg.windows`) or, where there is no typed reader,
  its `bytes` as hex — the JSON counterpart of the automatic hexdump. The
  namespace walk emits `devices[]`, each `_ADR`/`_SUN`/`_UID`/`_SEG`/`_BBN`/
  `_PLD` as `{kind, value}`, because "declared as a Method and unreadable
  without executing AML" is not the same fact as "not declared at all" and a
  bare number would conflate them. The slot correlation emits `slots[]` with
  its disagreements as machine-readable **codes** rather than bracketed
  English a script would have to grep; text and JSON now read one shared
  `slot_disagreements()`, so the summary count and the per-row list cannot
  drift apart.

- **Every AXL command answers `--version` now, in one shape.** All 37 target
  tools already did, through `AXL_TOOL_MAIN` -> `axl_version_handle()`. The
  host side was 3 of 11: `axl-cc` and `axl-c++` answered, `axl` answered with
  a bare unnamed version string, and the other eight — `run-qemu`,
  `profile-qemu`, `prune`, `emulate`, `rsod-decode`, `gdb-syms`,
  `extract-fv-shell`, `axl-install-toolchain` — exited 1 or 2 with "unknown
  argument". They all print `<prog> <version>` now, matching the target tools,
  via `axl_handle_version()` in `axl-common.sh` and `axl_version.py` for the
  argparse ones.

  A checkout answers from its own `VERSION`; a staged prefix from
  `share/axl/version` beside it — never the reverse, which is the wrong answer
  `axl-cc` was fixed for and still refuses outright. `axl --print-version`
  stays a bare value: it is a machine interface like `--print-prefix`, and
  only `--version` gained the program name.

  `make check-tool-version` guards it, and RUNS each command rather than
  grepping for the flag: a grep over these scripts returns three false
  positives (a comment, a line of prose, a suggestion inside an error
  message), and it reported two scripts as supporting a flag neither had. It
  checks the staged layout too, which caught a real break the source-only half
  could not see — `install-toolchain.sh` stages to `bin/` rather than
  `libexec/axl/`, so its `axl-common.sh` neighbour is one directory over.

- **`lsacpi <SIG>` decodes EVERY table with that signature, and `--at` names
  one by address.** It decoded the first match and said nothing about the rest.
  That is a silent wrong answer on the machine the view exists for: a 2-socket
  Grace server publishes 19 SSDTs, and checking its own `dmesg` inventory,
  **ten of them fall into groups identical on every ACPI header field** — one
  4-way tie and three 2-way ties across length, revision, OEM ID, OEM table ID,
  OEM revision, creator ID and creator revision. No header field can name the
  one you meant; only the physical address can, which is what `--at` takes.
  `--json` now emits the inventory's envelope from every view — `{"tables":
  [...], "count": N}` — so one signature matching nineteen tables is not a
  different schema from one matching one.

- **The default `lsacpi` row carries every header field.** Address, length,
  revision, OEM ID, OEM table ID, OEM revision, creator, creator revision and
  checksum — the set Linux prints at boot, readable straight against `dmesg`,
  with no flag. The fields were split across a default row and a `-v` row until
  the split stopped paying: the two that answer real questions on real firmware
  (CREATOR, and ADDRESS) were both behind the flag. 75 columns of data under a
  76-column header, so it still fits an 80-column console. `-v` now means one
  thing — *also* dump the raw bytes for a table that already decoded — and is
  refused on the inventory rather than silently ignored.

- **`axl update`, `use`, `list`, `uninstall`** — the install maintains itself.
  `install.sh` now ships *inside* the prefix (`libexec/axl/`), so removing or
  updating an SDK no longer requires re-fetching the script that placed it:
  the install knows its own version, prefix and links, and a script on a web
  server knows none of them. Borrowed from Qt Installer Framework's
  MaintenanceTool, which installs its updater alongside the product. It stages
  at mode 0644 deliberately — `axl` lists the *executables* in `libexec/axl/`
  as commands, so the mode bit is what keeps it from also appearing as a
  third spelling, `axl install`. A prefix that was not placed by `install.sh`
  (a distro package, or a source-tree stage) says so and points at the right
  tool instead. `axl update` upgrades in place — a new versioned root beside
  the old one, the `current` symlink moved, the previous version kept for
  rollback and bounded by `axl prune`. Running it when already current costs
  one small request and changes nothing rather than re-extracting the same
  tree. `axl use <version>` makes another version current — instant and
  offline when it is already on disk, downloading only when it is not — and
  `axl list` shows what is installed with `*` on the current one. `update`
  deliberately refuses `--version`: moving backwards is `use`, not update.
  A selection verb was overdue rather than new scope: `axl prune` already
  keeps current + one previous so a rollback target exists, and nothing could
  activate it.

- **The host-tools tarball ships `bin/axl` and uses the SDK's layout.** It was
  a flat `scripts/` directory with no dispatcher, which made it the one channel
  whose users could not run `axl <cmd>` and were therefore forced to hardcode
  `<root>/scripts/...` — the exact thing the dispatcher exists to stop. It is
  now `bin/axl` + `libexec/axl/` + `share/axl/version`, the same shape the SDK
  tarball and the package use, so `axl` resolves its own prefix wherever the
  archive is extracted. Four files that no host tool references are gone with
  it: `pe-set-debug.c`, two `.lds` linker scripts and `uefi-manifest.json5` —
  build inputs in a bundle that carries no compiler.

- **`install.sh` creates the `current` symlink `axl prune` has always
  protected.** `<root>/axl-sdk -> axl-sdk-<version>` was documented in
  `AXL-Distribution-Design.md` §12.2 and honoured by `axl-prune.sh`, but
  nothing ever created it — so that protection was unreachable unless a user
  made the link by hand, and consumers had no stable path to pin. Guarded to a
  versioned root: a checkout's default `./stage` prefix must not start dropping
  symlinks into the parent of the source tree, so only a prefix that is itself
  `axl-sdk-<version>` gets one. The target is relative, so the root stays
  relocatable.

- **The public source snapshot stops publishing internal working notes, and
  gets a gate (§15).** Every release pushes a squashed source snapshot to the
  public `aximcode/axl-sdk-releases`. The selection rule was "everything
  tracked, minus `.github/`" — one exclusion, for a mechanical reason rather
  than an editorial one — so 16 session handoffs, 37 plans and specs under
  `docs/superpowers/`, and an infra runbook that diagrams a reverse-tunnel
  topology were all public. Nobody decided that; they were public because the
  rule had no opinion. Now excluded **by class**, so a new file joins the right
  side by where it is put.

  `scripts/make-source-snapshot.sh` assembles and prunes;
  `scripts/check-snapshot-clean.py` gates the **assembled** tree rather than
  the repo, so an exclusion that silently stops working still fails.

  **It found a leak the design doc's own inventory had missed.** That inventory
  named two files; a third, `docs/ROADMAP-Archive.md`, carried two real lab
  IPs, a service tag and an iDRAC credential line — and no exclusion class
  covered it, so excluding working notes would not have helped. Redacted at
  source.

  Two things about its shape are deliberate. **The committed rules name
  nothing**: a tracked file listing the hostnames it forbids would publish them
  on the next snapshot, so the committed patterns are structural (private and
  CGNAT ranges, ssh tunnel directives) and the specific strings arrive as a CI
  secret — which the test asserts is never echoed into the output, because a
  public build log would publish it just as well. And **prose is scanned
  strictly while fixtures and vendored code are not**: a private address in
  mbedTLS's x509 test data or in `axl_ipv4_parse_cidr()`'s docstring is an
  input or an example, and the first draft flagged 64 of those; a private
  address in prose is where a real machine gets written down.

  `test-source-snapshot.sh` plants each forbidden class and requires the gate
  to fire, requires a missing or near-empty snapshot to be **refused** rather
  than reported clean, and requires the same address in a test fixture *not* to
  fire — a gate that cries wolf over test data gets switched off.

- **Consumer-side verification — the first checks that look at what a consumer
  actually receives (§16).** Everything else in the tree runs *before*
  publication, on locally built files, on a builder that already has the cross
  toolchain and the mbedTLS submodule.

  `test/integration/test-consumer-install.sh` is the gate: on clean
  `debian:stable-slim` and `fedora:latest` with no compiler, linker or
  archiver, it `curl`s `install.sh` out of a release directory and runs it,
  then compiles a real PE32+ `.efi`, runs every dispatcher command, and
  exercises `axl list` / `axl uninstall` / `--host-tools`. §16 asked for those
  two distributions because one takes `.deb` and the other `.rpm`; with the
  packages gone the pair is kept for a better reason — **Debian's `/bin/sh` is
  dash and Fedora's is bash**, and `install.sh` is `#!/bin/sh`, so a bashism is
  invisible on one and fatal on the other.

  `scripts/check-published-release.sh` is the post-publish half, run from
  `release.yml` after the release is out. It carries **no list of expected
  asset names** — that would be a fifth copy of the one format string — and
  instead cross-checks the release against itself: everything `SHA256SUMS`
  lists is attached, everything attached is checksummed, every asset downloads
  and matches, `VERSION` agrees with the tag, and the two stable
  `latest/download/` URLs resolve. A rename that missed one place is a set
  difference in whichever direction it went. Being version-agnostic it works on
  older releases too — verified live against v4.4.0. Its own test injects each
  failure it exists for and requires it to be named.

- **`make check-asset-names`** — the release asset names, held equal across the
  places that spell them and cannot share code. `packaging/install.sh` is why
  they cannot: it runs on a machine with nothing of ours installed, so it
  constructs the names itself, and a rename on either side is invisible until a
  user's `axl update` cannot find its download. The gate compares **computed**
  names, not spellings — it asks the two producer scripts (`--print-name`) and
  runs `install.sh`'s own `asset_candidates()` — so a renamed variable or an
  added indirection cannot fool it. It also requires each component to keep a
  legacy fallback.

### Fixed

- **Rolling back an SDK version stranded the installation.** `install.sh`
  symlinks every executable in `<prefix>/bin` into your bin directory — and
  `axl` is one of them, so switching versions switched the **manager** too.
  Roll back to a release predating the staged installer and both `axl update`
  and `axl use` died with *"no installer at …"*; the only escape was
  re-fetching `install.sh` from a web page, which is precisely the dependency
  the staged copy exists to remove. `axl prune` deliberately keeps a previous
  version so that rollback is possible, so the retention policy shipped
  together with the trap it walked into.

  `axl` is now pinned to the newest installed prefix carrying a staged
  installer, whichever version is current — re-resolved on every install
  rather than "never downgrade", which would dangle the moment that newer
  prefix was uninstalled. Only `axl` is treated this way: `axl-cc`, `axl-c++`
  and `axl-install-toolchain` are per-version tools and must follow the active
  SDK, which is the point of switching.

  And because anyone stranded *before* this fix cannot run `install.sh` to get
  it — fetching it is the thing they lost — `axl` also looks sideways itself,
  taking the newest sibling prefix's installer. `AXL-Distribution-Design.md`
  §20.

- **`axl prune` told a non-versioned prefix to "upgrade with apt/dnf".** That
  advice has been wrong since the packages retired, and it was the message a
  user got whenever something other than `install.sh` had placed the tree. It
  now says what is actually true: something else owns this install, so pruning
  beside it could delete files this script does not own. Found while checking
  whether an externally-managed layout is safe for our own verbs — see the
  asdf/mise note in `AXL-Distribution-Design.md` §18.3.

- **`install.sh` never mentioned `python3`, and four shipped commands need
  it.** `axl rsod-decode`, `axl gdb-syms`, `axl extract-fv-shell` and
  `axl emulate` are Python; neither `debian:stable-slim` nor `fedora:latest`
  ships an interpreter. A user following `axl-cc`'s own crash diagnostics to
  `rsod-decode` got `python3: command not found` with nothing pointing at the
  cause. It now **advises and does not refuse** — the same shape as the QEMU
  probe — because `axl-cc` and `axl-c++` need no interpreter and a user who
  only wants to build a `.efi` must not be blocked. Found by the new
  containerized consumer gate on its first run, which is the class of defect
  §16.1 predicted: "nothing starts from a clean machine."

- **`install.sh` refused a mirror's regenerated `SHA256SUMS`.** `find . -exec
  sha256sum {} +` and `sha256sum ./*.tar.gz` both write `./name` entries, which
  `sha256sum -c` accepts. The asset lookup did not, so a `--base-url` mirror
  got "release X publishes none of: …" about a directory that plainly held the
  asset. The prefix is now stripped before comparing.

- **CI had been red for at least three commits on a test that passes locally.**
  `test-release-watch-scope.sh` drove `watch-release-runs.sh` with the tag
  `v4.3.1` and resolved it in the *ambient* repo. `actions/checkout` is shallow
  and fetches **no tags**, so `git rev-parse v4.3.1^{commit}` failed, the
  watcher exited 2 before polling anything, and six of eight assertions failed
  — on every push, indistinguishable from a genuine break.

  The two that still "passed" are the more interesting half: both assert
  `rc != 0`, which a script that dies on startup satisfies perfectly. A control
  a crash can satisfy is not a control. The test now runs the watcher inside a
  throwaway git repo carrying its own **annotated** `v4.3.1` (annotated
  deliberately — `git rev-parse` on one yields the *tag object's* sha, so it
  exercises the `^{commit}` peel that the watcher's own comment records as a
  real bug), and every negative assertion additionally requires the watcher to
  have reached its `Watching …` line. Sabotaging the fixture tag now scores
  **0 passed, 12 failed** where it used to score 2 passed, 6 failed.

  Verified both ways: 8/8 in a normal clone, and 8/8 in a `--no-tags --depth 1`
  clone, which is exactly the shape CI checks out.

- **17 shipped tools were missing from `README.md`'s tool table**, `lsacpi`
  among them — absent since it shipped in 4.3.3. That table is the public
  front page: `aximcode/axl-sdk-releases` serves a byte-identical README, so
  the omission was visible in both places. Fourteen rows added (`ata`,
  `axbench`, `fwtool`, `i2c`, `kbtune`, `lsacpi`, `mkfixture`, `netload`,
  `nvme`, `rndisfix`, `scsi`, `smart`, `tar`, `timetest`); `crashtest`,
  `fbcon` and `kbtune-drv` stay out as a fault fixture, a console app and a
  driver. `make check-tool-docs` now fails on a shipped tool with no row, a
  row for a tool that no longer ships, or two rows for one tool — it does NOT
  generate the table, because the rows are hand-written prose up to ~320
  characters and the only machine-readable descriptions available are
  ~40-character console labels. Completeness is what is checkable; content is
  not.
- **The host-tools tarball shipped four Python tools that could not start.**
  Adding `axl_version.py` for `--version` put it in `install.sh`'s staging list
  and not in `release.yml`'s, so `rsod-decode`, `gdb-syms`, `extract-fv-shell`
  and `axl-emulate` would all have died with `ModuleNotFoundError` in the next
  release. The tarball's smoke test could not see it: it asserted
  `test -x rsod-decode.py`, which stays true of a script that dies on import.
  The set now has ONE owner — `HOST_TOOL_FILES` in the Makefile — which both
  `install.sh` and `release.yml` read, and `make check-tool-version` fails if
  either grows its own copy again. The smoke test now RUNS every command in the
  extracted tarball and checks it reports the release version.
- **`axl prune` pruned SDK roots it had no business scanning.** On a package
  install the prefix is `/usr`, so the root resolved to `/` — and any
  `axl-sdk-<version>` directory sitting there was a candidate. It now runs the
  SDK half only when the running prefix is itself a versioned root, and says
  "not applicable" otherwise instead of printing `root: /` and leaving the user
  to reason about whether an anchored pattern makes that safe. Toolchain
  pruning is unchanged and still runs in both layouts.
- **`lsacpi -v`'s column headings sat one place right of their own data.**
  One extra space in the header literal shifted `OEM REV`, `CREATOR`,
  `CREATOR-RV` and `CHECKSUM` off their columns. The default row was always
  correct; `-v` had no test, which is how it shipped.
- **The FACS row was missing `address` in `--json`**, alone among the tables,
  even though the text `-v` row printed one for it. Unlike revision and the
  OEM strings — genuinely absent from FACS, whose offsets hold other data —
  the address is the pointer the tool already holds.
- **A zeroed creator ID read two ways in one JSON document**: `null` for
  FACS's absent fields but `""` for QEMU's BGRT. It is `null` in both now.
- **`lsacpi <SIG> -v` reported less than the inventory did** — no address, no
  OEM table ID, no OEM revision and, despite being the field the `CREATOR`
  column was added for, no creator.

### Changed

- **The installer no longer suggests a target architecture.** `--toolchain`
  selects the **firmware you are building for**, which the host cannot infer,
  and a wrong guess is a 239 MB (x64) or 500 MB (aa64) download. It has always
  defaulted to installing none; what changed is the documentation, which
  presented `--toolchain x64` as though it were the norm — an x86-64-centric
  example that would have had to be unpicked for a non-x86-64 host later.
  `axl-install-toolchain x64|aa64|all` is now shown as the deliberate second
  step, with the one-command form as the shortcut it is.

- **The UEFI-tools tarball's own README listed 13 of 38 tools; it is now
  derived.** `scripts/make-uefi-tools-readme.py` builds the list from
  `TOOL_NAMES` plus `devkit.conf`'s `desc:` lines — which `check-devkit-conf`
  already requires one of per tool, so the text has an owner with a gate on
  it. §14.3 asked for both prose tool lists to be derived; they went opposite
  ways on purpose. `README.md`'s rows are hand-written prose up to ~320
  characters about real flags, against `devkit.conf`'s ~40-character console
  labels, so deriving it would swap documentation for labels — completeness is
  what is checkable there, and `make check-tool-docs` checks it. The tarball's
  entries *are* labels, so that one derives.

  It was also an inline heredoc in `release.yml`, so nothing could look at it
  without cutting a release. Moving it out mattered for a second reason: those
  92 lines carry mbedTLS's Apache-2.0 election, EDK2's BSD-2-Clause-Patent
  notice, iPXE's GPL-2.0-or-later notice and a **GPL-2.0 §3(b) written
  offer** — obligations, not prose — so
  `test/integration/test-uefi-tools-readme.sh` asserts each survives
  regeneration, and `check-tool-docs` asserts the workflow still delegates to
  the generator so the heredoc cannot grow back.

  Descriptions are wrapped to 78 columns with a hanging indent and folded to
  ASCII: the file ships on a FAT stick beside the `.efi` tools and is read
  with `cat README.txt` in the UEFI Shell, which is 80 columns and draws a
  block for the em dashes `devkit.conf` contains.

- **The install documentation is one `curl`, and the C++ section is no longer
  wrong.** README's install prose is 185 lines against 243, with a single
  `curl` on the install path against eight; `getting-started.rst` stops
  mirroring it and links to README for pinning, mirrors and the
  host-tools-only install. `### Pinning, mirrors and air-gapped installs` and
  `### Building axl-sdk from source` became their own sections — both had been
  sitting *inside* `### Using your own toolchain`, where nobody would look for
  them.

  Length was the smaller half. `getting-started.rst` opened by telling readers
  to `apt install gcc binutils gcc-aarch64-linux-gnu` — the exact advice
  README's own Requirements section says is obsolete — and its C++ section
  listed exceptions, RTTI, `<string>`, `<vector>`, `<unordered_map>`,
  `<stdexcept>`, `thread_local` and `<format>` as **forbidden**, "require
  libsupc++/libstdc++ symbols we don't have". None of that has been true since
  P4 gave every C++ link the toolchain's own libstdc++. Each was compiled and
  linked to check: containers on both arches with no flag, `throw`/`catch`
  under `-fexceptions`, `typeid`/`dynamic_cast` under `-frtti`. What survives
  is the *cost* — exceptions measured +28-36% of `.efi` on four real x64 tools
  — which is why the defaults did not move with the capability.

  `AXLMM-Design.md` repeats the same list and is published on the docs site,
  so it gained correction banners at the two claims a reader would act on,
  following the convention it already used for `libaxl-cxx.a`. `--hosted` was
  described in three places as a "warned no-op"; it is an error (exit 1),
  because the thing it switched off no longer exists.

- **The release publishes `install.sh` and `VERSION`, every asset carries its
  version, and the `.deb`/`.rpm` are retired.** One format string now names
  everything — `axl-sdk-<component>-<ver>[-<arch>].tar.gz` — so the assets are
  `axl-sdk-linux-<ver>-x86_64.tar.gz`, `axl-sdk-host-tools-<ver>.tar.gz` and
  `axl-sdk-uefi-tools-<ver>-<arch>.tar.gz`, beside the three stable-named
  `install.sh`, `VERSION` and `SHA256SUMS`.

  Only two names needed to stay stable, and that is what freed the rest:
  `install.sh` is the front door and `VERSION` is what it resolves `latest`
  against. Everything else is fetched by a script that already knows the
  version and uses the versioned tag URL. Six of seven peer projects that ship
  packages from GitHub releases version their filenames; the reason we could
  not was nine hand-typed `latest/download` commands, which the installer
  replaces.

  `axl-sdk-tools-<arch>` → `axl-sdk-uefi-tools-<ver>-<arch>` is the
  load-bearing rename: it is the one asset whose contents do **not** run on the
  machine that downloaded them, and the old name said the opposite. `<arch>`
  now means the host on the SDK tarball and the target firmware on the
  uefi-tools ones; host-tools carries none, because its payload is shell and
  Python.

- **`install.sh` picks the asset out of `SHA256SUMS` instead of guessing, and
  still installs releases published before the rename.** It downloads
  `SHA256SUMS` first — stable-named across every release ever cut, and the
  authoritative list of what that release contains — then takes the first name
  it recognises. So `axl use 4.4.0` still works: the fallbacks are
  `axl-sdk-<ver>-linux-x86_64.tar.gz` and the unversioned
  `axl-sdk-host-tools.tar.gz`. Without them the rename would have broken
  rollback for every existing release on the day it shipped — and rollback is
  the entire reason `axl prune` retains current-plus-one.

  Reading the sums first also means a 13 MB download is no longer spent before
  learning there is nothing to verify it against, and that a missing asset is
  distinguishable from an unreachable mirror: both are the same failed `curl`,
  but only one appears in a `SHA256SUMS` we successfully fetched.

- **Both remaining tarbombs are fixed, and `install.sh` is safe against the
  ones already published.** `axl-sdk-host-tools` unpacked six entries into the
  caller's working directory and `axl-sdk-tools-<arch>` unpacked forty-three;
  each now extracts to a single versioned root matching its own name. The
  installer extracts into a staging directory *inside* the prefix root and
  renames it into place, so a legacy tarbomb gets the root it should have had
  instead of scattering beside the versioned trees `axl prune` walks — and the
  final move is a same-filesystem rename, so an install is there or it is not,
  never half-extracted.

- **The SDK tarball carries the licence payload the packages used to.** The
  `.deb`/`.rpm` staged 75 doc files and the tarball staged none, which was
  survivable only while the packages existed. It now ships `LICENSE`, `NOTICE`,
  `THIRD_PARTY.md`, `CHANGELOG.md`, `README.md`, the examples as source, and
  the mbedTLS / DejaVu / libvterm / FreeType / edk2 licence texts. Four of
  those five are obligations that attach to redistributing `libaxl.a` rather
  than documentation, so losing them with the packages would not have been a
  cosmetic regression.

- **The host-tools tarball has a local reproduction.**
  `scripts/make-host-tools-tarball.sh` replaces ~90 lines assembled inline in
  `release.yml` — the defect `make-sdk-tarball.sh`'s own header had named — so
  the release and `test/integration/test-host-tools-tarball.sh` run the same
  code, and its name, layout and every command it ships are now checkable on a
  laptop instead of only by cutting a tag.

- **`test-pkg-deps-minimal.sh` → `test-host-deps-minimal.sh`, sourced from
  `install.sh`.** It read the required host commands out of the `.deb`'s
  `--depends` metadata; with the packages gone the declaration moved to
  `packaging/install.sh`'s own `need_cmd` calls, which is a better owner
  because the installer *enforces* it at run time rather than asserting it at
  build time. A `need_cmd` with no Debian package mapping is now a hard
  failure, so adding one forces a decision about how a minimal image gets it.

- **`axl_tls_available()`, `axl_jose_available()` and `axl_pk_available()`
  are documented as guaranteed trues.** mbedTLS has been an unconditional
  dependency since the `AXL_TLS` toggle was removed, and no `#ifdef
  AXL_HAVE_TLS` remains in the tree, so these cannot answer no. The dead
  guards written against them are gone, and the docs no longer suggest
  writing one: a fail-closed branch on a predicate that cannot fail is
  decoration, not a security property. They remain exported so existing
  consumer source keeps compiling. The predicate that *can* still answer no
  is `axl_pk_alg_available()`, which reports whether this image linked a
  given algorithm — `crypto.rst` and two `axl-crypto.h` docstrings had been
  pointing at `axl_pk_available()` for that, which it never did.

## 4.4.0 — 2026-08-30

### Added

- **The host-side tools now ship inside `axl-sdk`; the standalone
  `axl-sdk-host-tools.deb` / `.rpm` are retired.** They are at `libexec/axl/`
  behind the `axl` dispatcher, so `axl run-qemu` and `axl rsod-decode` work
  from a package install with nothing extra to fetch. `axl-sdk` declares
  `Replaces`/`Conflicts` (deb) and `Obsoletes` (rpm) for the old package, so
  **installing `axl-sdk` removes it** rather than leaving two copies of every
  script — the package manager does that, never us deleting files it owns.

  **Nothing is taken away from anyone who does not ask for it.** We publish no
  apt/dnf repository; every install is `apt install ./axl-sdk.deb` by explicit
  path, so no `apt upgrade` sees these packages and an existing
  `axl-sdk-host-tools` install keeps working untouched. What changes is that no
  *new* host-tools packages are published: migrate to the tarball, or to
  `axl-sdk`, which now carries the same scripts.

  **QEMU, OVMF, virtiofsd, mtools and dosfstools are `Recommends`, not
  `Depends`.** They are needed to *run* a `.efi`, not to build one, and making
  every `axl-cc` user pull a QEMU stack was the reason these were a separate
  package. `apt` and `dnf` install recommends by default and both allow
  declining them.

  **The host-tools tarball is kept.** `README.md` names a real audience for it
  — consumers who want `run-qemu.sh` and friends without the build-side SDK —
  and a tarball serves them with no package metadata, no dependency graph and
  no root. Retiring the packages removed a duplicate install path; it was not a
  reason to strand that audience. Its release smoke test moved from installing
  the `.deb` to extracting the tarball, which needs no `sudo` and tests the
  artifact that still ships.

- **`axl prune` — bound what accumulates, on both axes.** Policy: **current +
  one previous**, `--keep N` to change it, `--dry-run` to see first.

  The numbers that set it: **7.1 GB across eight pinned SDK versions** in one
  `$HOME`, every one a source checkout whose `out/` is ~85% of it. The new
  tarball drops a pinned version to **42 MB extracted / 7.2 MB downloaded** —
  a 35× cut — so SDK roots are cheap now. **The toolchains are not**: 500 MB
  for ARM's and 239 MB for ours, **739 MB per generation**, and `--prefix`
  just made them installable in more places. At 12 tags in 17 days, "it will
  not add up" is not an argument.

  One previous *toolchain* generation is kept too, deliberately: an SDK root
  kept for rollback was built against the toolchain of its day, so discarding
  that toolchain would break the rollback the policy exists for.

  Three things are never removed — the running prefix (the one removal that
  cannot be undone by re-downloading, since it takes the tool that would do
  it), whatever `current` resolves to, and anything not identifiably ours. The
  last needs a version after the name (`^axl-sdk-[0-9]`): `^axl-sdk-` alone
  would match a consumer's `axl-sdk-workspace`, and `/opt` is shared with
  everything else on the machine. Toolchain families are read from the staged
  manifest, so a relocated toolchain is pruned and an unrelated directory is
  not.

- **An SDK prefix is now a stated contract: it writes nothing outside itself,
  so `rm -rf <prefix>` is a complete uninstall.** The single exception is the
  bare-metal cross toolchains, which live outside on purpose — 739 MB shared
  across every SDK version and installed separately.

  This underpins every pruning policy: a versioned install root you cannot
  safely delete is worse than no versioning. It was believed true and asserted
  **nowhere**, which is how it would have stopped being true — one
  `install … "$HOME/.config/…"` in `install.sh` and the guarantee is gone with
  every other test still green. `test-sdk-selfcontained.sh` installs with a
  HOME of its own and checks it stays empty, and checks the generated
  path-encoding files name nothing absolute beyond the prefix, the manifest's
  toolchain roots and ordinary system directories. Both halves
  sabotage-verified.

- **The SDK now ships as a relocatable tarball:
  `axl-sdk-<version>-linux-x86_64.tar.gz`.** `AXL-SDK-Design.md` documented
  this workflow in the present tense for years and **nothing ever built it** —
  the release published `axl-sdk-tools-<arch>.tar.gz` (target `.efi`
  utilities) and `axl-sdk-host-tools.tar.gz` (helper scripts), but nothing
  containing the SDK prefix itself. Arch, Alpine, NixOS, SUSE, CI containers
  and locked-down corporate hosts had **no supported install path**, and a
  version could only be pinned by keeping a whole source checkout.

  ```
  tar xf axl-sdk-<ver>-linux-x86_64.tar.gz -C /opt
  /opt/axl-sdk-<ver>/bin/axl-cc hello.c        # -> hello.efi, no root
  ```

  One archive carries **both target arches** and is named for the *host*,
  since the bundled crosses are x86_64-hosted. Its single top-level directory
  is `axl-sdk-<version>/`, which is also the versioned root of
  `AXL-Distribution-Design.md` §12.2 — extracting into `/opt` needs no rename
  step. The archive is built with a fixed owner and mtime and a sorted member
  order, so two builds of the same tree are byte-identical and a consumer
  pinning by SHA256 can distinguish "the SDK changed" from "the tarball was
  rebuilt".

  Built by `scripts/make-sdk-tarball.sh` rather than assembled inline in the
  workflow, so the release and `test-sdk-tarball.sh` run the same code — the
  host-tools tarball *is* assembled inline and is exactly the kind of thing
  that then has no local reproduction. The test proves the archive the only
  way that means anything: it extracts it somewhere it has never been and
  **compiles a real PE32+ EFI application with the `axl-cc` inside it**.

- **`install-toolchain.sh --prefix DIR`, and privilege only where it is
  needed.** The installer hard-failed with *"extracting to /opt needs root, and
  this is not root and has no sudo"*, so a user without `sudo` could not
  install a cross toolchain at all — and without one `axl-cc` cannot compile
  anything, which made a root-free SDK install a compiler driver with no
  compiler. `/opt` was written into the extract, the usage banner and the
  refusal.

  A prefix the user owns now needs **no `sudo` at all**: privilege is requested
  against the destination rather than against `/opt`, and the refusal names the
  directory that could not be written instead of a path the reader never chose.
  The run also prints the `AXL_<ARCH>_TOOLCHAIN_DIR` / `_GCC` / `_GXX` /
  `_BINUTILS_PREFIX` exports for a non-default prefix, because the manifest's
  defaults still name `/opt` and the installer is the only party that knows
  which prefix was picked — succeeding silently would leave ~96 MB on disk and
  a build that still cannot find a compiler.

  **Nothing else needed to change.** *Using* a relocated toolchain already
  worked: `axl-cc`, the `Makefile` and `install.sh` all resolve
  `AXL_<ARCH>_GCC` / `_GXX` / `_BINUTILS_PREFIX` through the `_DEFAULT`
  convention, and `axl-toolchains.conf`'s header already named this case. The
  per-arch directory keeps its manifest name under the chosen root and each
  tool path is the manifest's own with that prefix rewritten, so the
  "directory prefixes the compiler" invariant `check-toolchain-conf` asserts
  stays true of what is installed.

- **`axl` — one command on `PATH` for every host-side SDK tool.** Twelve host
  scripts ship with the SDK and **ten reached a user at a full path and on no
  `PATH` at all**: packaging gave `/usr/bin` wrappers to `run-qemu` and
  `axl-emulate` only. That is why a crash report printed
  `rsod-decode.py --syms …` as the command to run, which for anyone who
  installed a package is `command not found` — and why consumers reach for
  `~/axl-sdk-host-tools/scripts/…`, a path `README.md` prescribes because no
  better one was offered.

  `axl run-qemu`, `axl rsod-decode`, `axl emulate`, `axl profile-qemu`,
  `axl gdb-syms`, `axl extract-fv-shell`, and `axl --help` as the discovery
  surface. Also `axl --print-prefix` and `axl --print-version`, which
  `AXL-Distribution-Design.md` §6 lists as missing and names the cost of:
  "why axl-utils hardcodes `/usr/include/axl-sdk`".

  **Files keep their real names in `libexec/axl/`; only the command drops the
  extension.** These scripts locate each other by filename from their own
  directory — `run-qemu.sh` sources `axl-common.sh`, `profile-qemu.sh` runs
  `$SCRIPT_DIR/gdb-syms.py`, `axl-emulate` execs from
  `Path(__file__).resolve().parent` — so staging them renamed would leave
  every one correct and unable to find the others.

  **A shebang decides what is a command.** `axl` offers exactly the executable
  files, so staging keys on whether a file can be run at all. That hides both
  non-commands from the file itself: `axl-common.sh` is sourced, and
  `gdb-sample.py` is loaded *inside* gdb — it opens with a docstring and is
  755 in the tree, so a rule keyed on the mode bit would have offered a
  command that cannot run.

  **`axl-cc`, `axl-c++` and `axl-install-toolchain` are deliberately NOT
  subcommands.** "Tool" is overloaded four ways here — these host commands,
  the host's own gcc (which AXL does not use for target code), AXL's
  bare-metal cross toolchain under `/opt`, and the target `.efi` utilities.
  Listing the compiler drivers beside `run-qemu` would imply the dispatcher
  fronts the compiler too, so `axl --help` states the distinction in three
  lines instead. See `AXL-Distribution-Design.md` §13.1.

### Changed

- **`rsod-decode.py`: `--image` is now `--syms`, and `--image` / `--debug` /
  `--map` are removed.** No alias is kept, deliberately. The flag accepted six
  file types — `.efi`, `.dll`, `.debug`, `.so`, `.map`, `.pdb` — and **only one
  of them is an image**; what it has always named is the *symbol source* for
  one module. `--map` and `--debug` were never modes, only two more spellings
  appending to the same list: `--image app.map` and `--map app.map` were
  byte-identical runs.

  That misnaming distorted a real bug report. The 4.3.4 defect was described
  by everyone, this project included, as *"the gate is skipped in `--map`
  mode"*. **There was no map mode.** The condition was "no PE header
  available", reachable through either flag — and a spelling kept alive as a
  silent alias keeps that reading alive with it. `--syms` under-describes
  exactly one case (a *stripped* `.efi` supplies no symbols, only disassembly
  and image bounds); `--image` mis-described five.

  `--syms` is repeatable, once per module, and still takes an optional
  `:BASE`. **Two `--syms` for the same module do not combine** — each
  registers a separate image; the way to get a PE and its map on one image is
  to pass the PE and let the `.map` beside it be discovered. The help now says
  so, and leads with the two cases that actually turn up: an x64 linker map
  and an AArch64 unstripped ELF, each against a raw PuTTY capture.

  The crash handler's own printed hint (`drivers/crashhandler/report.c`) moves
  with it, so the command a crash report tells you to run still runs.

- **`lsacpi` was missing from the devkit image, and the release's tool-set
  guard was blind to seven tools.** `lsacpi` shipped into `TOOL_NAMES` on
  2026-08-28 and reached the tools tarball and the `axl` busybox automatically
  — both **derive** from that variable (`cp tools/*.efi`, and `BUSYBOX_OBJS`
  is a patsubst over it). It never reached uefi-devkit's bootable image,
  because `devkit.conf` is a hand-written list and nothing read it.

  A census of `TOOL_NAMES` against every delivery channel found the same drift
  in `release.yml`'s tarball sanity list, which covered **27 of 34** tools —
  `axbench`, `cut`, `kbtune`, `lsacpi`, `lsproto`, `netload` and `tr` were all
  absent, while its own comment said "keep this list in sync with TOOL_NAMES".
  It could not have noticed any of the seven vanishing.

  That list is now **derived** — `make -s print-TOOL_NAMES`, with a refusal on
  a suspiciously short answer, the same shape `verify.sh` already uses for
  `print-lint-gates`. `devkit.conf` cannot be derived (it carries per-tool
  display names and descriptions only a human can write), so it gets
  **`make check-devkit-conf`** instead: every `TOOL_NAMES` entry must have a
  `binary` line *and* a `desc:` line, the second because a tool staged without
  one lands on the image with no `startup.nsh` listing or alias — delivered
  and invisible. Entries with no `TOOL_NAMES` counterpart are allowed: the
  image also stages drivers and apps that are deliberately not busybox verbs.

- **Every `.efi` this SDK produces now carries a build identity.** Surveyed
  2026-08-28, ours had none of any kind: `TimeDateStamp` is 0 on every image,
  and `src/crt0/axl-debug-info.S` emitted the CodeView RSDS record with sixteen
  literal zero bytes. Two builds of the same tool were indistinguishable, so an
  image of ours landing in RSOD triage could not be matched to the build it
  came from — the exact failure the 4.3.4 wrong-artifact gate catches in the
  MSVC corpus and could not catch in ours.

  `pe-set-debug` now fills that GUID with a deterministic 128-bit FNV-1a over
  the whole image, hashed **with the GUID field itself zeroed** — the id is
  written *into* the image, so hashing it as-is would hash a file containing
  its own hash and never reach a fixed point. Verified deterministic across a
  real relink, and it changes when one byte does. It is an identity, not a
  signature: it distinguishes builds, it does not authenticate them.

  No new section, no new flag and no new format — the field was already there,
  already carried through `objcopy` in `.dbgdir`, and `rsod-decode.py` already
  read it. `pe-set-debug --print-build-id <file.efi>` reports it without
  modifying anything, and `rsod-decode --detail` shows `id=…` on the image
  line and in `--json`.

  **It is reported, never required.** Images from other toolchains carry no
  CodeView record at all — the real MSVC corpus PE has none — so a tool that
  demanded one would refuse exactly the artifacts it exists to decode. A new
  `--no-codeview` fixture pins that: such an image still decodes, exit 0, with
  no `id=` invented for it.

### Fixed

- **`rsod-decode.py` said nothing about an AArch64 exception when the firmware
  printed `ESR` but not its own decode of it.** Two parsers reach the AArch64
  diagnosis. The Dell/vendor one derived `EC`/`IL`/`ISS` from the raw `ESR`
  register; the EDK2 one only ever read a pre-decoded
  `ESR : EC 0x.. IL .. ISS ..` line, so a dump carrying the register and not
  that line produced **no `Cause:` line at all** — which reads as "there was
  nothing to say about this exception", not "this reader never looked at the
  register it had already parsed into its own dict".

  The derivation now lives in one place that both parsers call, and it
  **outranks** a pre-decoded line where both are present: the register is the
  raw fact and that line is a rendering of it.

- **An AArch64 exception class with no table entry was swallowed instead of
  reported.** A missing `EC` appended nothing, so the decode dropped the one
  line that names what went wrong and read as "nothing to say about this
  exception". It now renders `Unrecognised exception class (EC 0xNN)` — which
  is what makes an honestly incomplete table safe, rather than a reason to
  guess at rows. It **adds to** the firmware's own description rather than
  replacing it: the placeholder is worth strictly less than a dump that says
  what actually happened, and outside `--detail` that text appears nowhere
  else.

  Two entries were genuinely missing and are added. `EC 0x2F` (SError) most
  deserves naming: it is **asynchronous**, so the reported PC is not the
  faulting instruction, and a reader who takes it at face value looks in the
  wrong function. `EC 0x07` (SVE/Advanced SIMD/FP access trap) in firmware is
  nearly always FP/SIMD reached before `CPACR_EL1`/`CPTR_EL2` enabled it,
  which makes the name the fix.

  Checked against QEMU 10.0.0 `target/arm/syndrome.h`. The rest of the table
  was already correct, and rows whose firmware relevance could not be
  justified were deliberately left out rather than guessed at — the
  unrecognised-EC line covers them.

- **`rsod-decode.py` treated an all-zero CodeView GUID as an identity.** A PE
  that records no build identity formats as `{00000000-...-000000000000}`,
  which is a non-empty string and therefore truthy — so "this image records
  nothing" was carried around as though it were something, and then *compared*.
  Both directions were wrong: a real PDB sitting beside such an image was
  accused of belonging to a different build and dropped, and two artifacts that
  both recorded nothing "matched by GUID", asserting a pairing from the absence
  of evidence on both sides.

  Same class as the wrong-artifact gate fixed in 4.3.4 — a comparison that
  cannot discriminate is worse than none, because it still prints a verdict.
  An all-zero GUID recorded by the **image** now reads as *absent*, so the
  tool falls back to name discovery instead of accusing or claiming a match.

  **The two sides are deliberately not treated alike.** When the image names a
  GUID, that GUID came from the PDB its toolchain generated, so the PDB it was
  built against records the same one and a PDB recording all zeros is a
  *different artifact* — an inference, not an absence of evidence. That
  refusal is kept. Nulling the identity in the shared GUID formatter would
  collapse both directions and silently accept such a PDB, handing the reader
  line numbers from the wrong build; the guard therefore sits where the
  image's identity is decided, not in the formatter both readers share.

  This was latent rather than live: AXL produces no `.pdb` files, and MSVC
  images carry real GUIDs. It is exactly the shape our own images have,
  though — **every `.efi` this SDK produces records an all-zero GUID with age
  1** — so anything that ever pairs one with a PDB would have met it.

## 4.3.4 — 2026-08-28
### Fixed

- **`rsod-decode.py`'s wrong-artifact gate was dead in `--map` mode.** The
  check that refuses an image not matching the dump was conditioned on
  `SizeOfImage`, which a linker map does not have — so `--map wrong.map`
  produced a full, confident decode with plausible names and a plausible call
  chain and **no warning of any kind**, while `--image` refused the same build.
  This cost a real ePSA RSOD investigation a day, twice, sending it into a
  module whose bug did not exist.

  Map-only mode now checks a bound that needs no new parsing: a symbol cannot
  live beyond the end of its own image, so a highest symbol offset at or past
  the size the dump records is a proven contradiction. **It is one-directional
  and the tool says so** — it catches a map too *big* for the dump and cannot
  catch one too small. Map-only is now checked; it is not the equal of
  `--image`, which compares an exact size in both directions.

  Supplying a map *and* an image applies the same bound against the image's
  **own** `SizeOfImage`. That catches a case no previous gate could see — **a
  stale `.map` beside a correct `.efi`**, where the image passes its own size
  check, the dump-side bound does not run because a PE supplied the size, and
  the map still wins symbol resolution. Every signal said the artifacts were
  healthy while the decode was fiction.

  A map and an image also each carry a link stamp, and a difference between
  them is now **reported as a note, not as a mismatch** — deliberately. The
  two are written from the same value by the linker, but the PE's copy does
  not survive every build flow: every `.efi` this SDK produces carries
  `TimeDateStamp` 0, written by the ELF-to-PE conversion. A flow that rewrote
  it to some other value would make an inequality accuse a correct pair, so
  the stamp informs and the size bound decides.

  A map's link stamp is now printed under `Symbol sources:`, because the
  machine provably cannot close the remaining gap and a map-only user has no
  other build fingerprint to check by hand.

## 4.3.3 — 2026-08-28
### Changed

- **The `AXL_TLS` build flag is gone — mbedTLS is always compiled in.** The flag
  existed to spare consumers the size of TLS they do not use, and it never did
  that: `--gc-sections` plus the `axl_tls_init()` ops indirection already
  deliver it. Measured from three clean builds, `hello.efi` is **byte-identical
  by sha256** across the old non-TLS build, the old `AXL_TLS=1` build, and the
  new unconditional one.

  What the flag *did* cost is on the record: `PREFIX` grew a third input (and
  when the `-tls` suffix first appeared, 98 hand-composed paths across 66
  scripts silently pointed at a tree nothing had built); toggling **wiped every
  object**, which is why the suite forced one value and CI carried "ORDER
  MATTERS" comments to dodge it; two ratchet baselines drifted (the TLS one was
  found 104 assertions stale); and four integration tests existed wholly or
  partly to rebuild binaries the default suite could not exercise.

  **161 more unit assertions now run by default** (10,591 -> 10,752, both
  arches) — the crypto and JOSE outcomes that used to be skipped unless someone
  remembered the flag.

  Costs, stated: a clean build goes 2.7 s -> 3.7 s, and `libaxl.a` 17.11 MB ->
  20.35 MB, for anyone who was previously building without TLS. The archive is
  unstripped; produced images are unchanged. **mbedTLS is now a required
  submodule**, and the build says so in one line naming
  `git submodule update --init --recursive`.

  `AXL_HAVE_TLS` is still defined, and now always is: it reaches public headers,
  so undefining it would silently disable a consumer's own TLS branch.

### Fixed

- **Attribution: the packages shipped statically-linked third-party code
  without its licences, and `NOTICE` not at all.** An audit of what
  `libaxl.a` actually links against what the packages carry found five gaps,
  four of them obligations rather than bookkeeping:

  - **`NOTICE` was never in the SDK package.** Apache-2.0 §4(d) requires a
    distribution that includes a NOTICE file to carry its attribution notices
    into derivative works. The host-tools tarball shipped it; the `.deb`/`.rpm`
    did not — so the file stating the other obligations was the one missing.
  - **libvterm** (MIT, statically linked as AxlVterm) had **no THIRD_PARTY.md
    entry and no licence in the packages**. MIT requires its notice accompany
    all copies; unlike stb/sdefl/LZMA it offers no public-domain election, so
    this was a real obligation, not documentation. It also carries **eight
    local AXL patches** — none of them disclosed.
  - **FreeType**: THIRD_PARTY.md claimed "No source modifications were made to
    the vendored files". That was **false** — `ftgrays.c` carries an AXL fix
    for an upstream typo (`max_ex - min_ey` for `max_ex - min_ex`) that
    corrupts memory when rasterizing rotated text. Its licence was also absent
    from the packages despite the FTL's credit clause and ftgrays being
    compiled into every `libaxl.a`.
  - **LZMA SDK** had no THIRD_PARTY.md entry (public domain, so documentary
    only), and its AXL-authored `errno.h` shim was undisclosed.
  - **The two package paths had drifted**: `release.yml` staged DejaVu's
    licence and `build-packages.sh` did not.

  All five are fixed and verified by building the package and inspecting it —
  `NOTICE` plus mbedtls, DejaVu, FreeType, libvterm and EDK2 licences are now
  present in the `.deb`.

### Added

- **`lsacpi` — an ACPI table browser that also finds where firmware's slot
  descriptions disagree.** Four sources claim to describe the same physical
  slots — SMBIOS Type 9, SMBIOS Type 41, the ACPI namespace
  (`_SUN`/`_UID`/`_PLD` bound by `_ADR`) and the PCIe Slot Capabilities block —
  and on real hardware they contradict each other. No existing tool sees more
  than one at a time.

  Default view is the table inventory: signature, length, revision, OEM
  strings and a checksum verdict per table, with typed decode where a reader
  exists and an automatic hexdump where none does. `-n` lists namespace
  devices, `-j` emits JSON, `-s` runs the correlation and marks each
  disagreement without adjudicating it — which source is right is a
  per-platform question the operator answers.

  Measured on a Dell PowerEdge XE7745 and an Intel Meteor Lake-H mini-PC:
  SMBIOS naming a bus address with no device behind it, a Type 9 slot ID
  disagreeing with the silicon's Physical Slot Number, and a slot SMBIOS calls
  "In Use" whose Presence Detect reads empty.

- **`axl_pci_read_slot_caps()` — PCIe Slot Capabilities and Slot Status.**
  Physical Slot Number, hot-plug capability, power limit, and — from Slot
  Status — **Presence Detect, the only field in the block that is not a
  build-time assertion**. Returns `AXL_ERR` and leaves `out` untouched for
  anything that is not a Root Port or Switch Downstream Port with Slot
  Implemented set, so "this function has no slot" stays distinguishable from
  "this slot reads zero".

- **A non-evaluating AML namespace walker: `axl_aml_walk_begin/next/truncated`.**
  Finds `Device` declarations in a DSDT or SSDT and reports the integer objects
  each carries. **It never executes AML** — a `Method` body is skipped by its
  length and never entered, and there is no `OperationRegion` access. That
  boundary is the module's scope statement, revised from "AML interpretation is
  out of scope" to "no AML **execution**", because parsing static declarations
  out of a byte stream involves no evaluation, no side effects and no hardware
  access.

  Every object reports as one of four states — `STATIC`, `METHOD` (present but
  computed at runtime), `NON_INTEGER` (a string or buffer, read fine but not a
  number) or `ABSENT`. Collapsing `METHOD` into `ABSENT` would claim the
  firmware published nothing where one measured server has *every* `_SEG` and
  `_BBN` behind a Method, one of which resolves to a field inside an
  `OperationRegion` — a bus number that cannot be had without an interpreter,
  which is why the correlation takes bus numbers from PCI config space instead.

  Graded against two real firmware images (446 KB and 2.1 MB DSDTs, 396 and
  1404 devices) with counts matching an independent `iasl`-derived oracle
  exactly and nothing skipped. Devices declared inside an `If` are reported
  with a `conditional` flag rather than dropped or asserted, since ~23% of one
  machine's devices are declared that way.

- **`AXL_INCOMPLETE` (-11) joins `AxlStatus`.** "The input ended mid-item:
  well-formed so far, but more bytes are needed to decide" — the third outcome
  every incremental parser over a byte stream needs, and one that neither
  `AXL_OK` nor `AXL_ERR` can carry. Added for the AxlSsh version-exchange
  parser, where conflating "not yet" with "malformed" costs either
  interoperability or a hang. Purely additive: nothing switches exhaustively
  over `AxlStatus`, so no existing caller changes behaviour.

### Changed

- **The integration suite skips the UEFI Shell's `startup.nsh` countdown —
  31.4% off the local gate.** Every guest boot was paying the Shell's
  `Press ESC in 5…1 seconds` prompt: five `gBS->Stall(1s)` busy-waits, ~4.6 s
  per boot on both arches. `run-integration.sh` now sets
  `AXL_SHELL_LAUNCHER=1`, which stages a chainloader that starts the Shell with
  `-delay 0`. Measured back-to-back, uncached, one machine, every run green:

  | arch | OFF | ON | saving |
  |---|---|---|---|
  | X64 (172 tests) | 489 s | 368 s | 121 s = 24.7% |
  | AARCH64 (73 tests) | 322 s | 188 s | 134 s = 41.6% |

  The ROADMAP had parked this work as "not worth it — `run-qemu.sh` already
  skips the Boot Manager countdown and ~7 s is close to what an OVMF boot
  costs", asking that it not be re-proposed "without a measurement". The
  measurement was never taken, and the premise conflated the **Boot Manager**
  countdown (skipped) with the **Shell's `startup.nsh`** prompt (not skipped).
  The real floor is 1.6 s on X64, not 7 s.

  The launcher was made opt-in because it "hangs some firmware", and that is
  *not fixed* — investigated 2026-08-21, and the code was never the variable:
  the launcher works at the very commit that disabled it (that tree built in a
  worktree, its own test passes), across three OVMF builds, both arches, and a
  full uncached suite. What changed is this machine's firmware; the custom OVMF
  of that era is gone and the trigger went with it. A standalone `run-qemu.sh`
  therefore kept the conservative default until it could be made safe without a
  reproducer — see the next entry, which is that.

- **`run-qemu.sh` now uses the shell launcher by default, and heals itself if
  the firmware cannot take it.** Making the default safe did not require the
  firmware that hung: it required the default to check its own work. The staged
  `startup.nsh` echoes `___AXL_APP_OUTPUT_BEGIN___` *before* the app line, so
  the sentinel can only be missing when the Shell never ran `startup.nsh` at
  all — never for an app-level failure. On that signal `run-qemu.sh` records a
  negative verdict against this (arch, firmware, launcher) and re-runs itself
  without the launcher, so the run still succeeds. Later runs read the verdict
  and skip straight to the direct boot; the retry is paid once, not every run.

  **Only failures are cached**, which is what makes it safe to trust: working
  firmware needs no entry and pays nothing, and a stale, unwritable or corrupt
  verdict can only cost the ~4.6 s/boot saving, never correctness. Verdicts
  live in `${XDG_CACHE_HOME:-~/.cache}/axl-sdk/shell-launcher-blocklist/`;
  delete one to give that firmware another try.

  `AXL_SHELL_LAUNCHER=1` still means "always, ignore the cache, no fallback" so
  a launcher regression stays loud, and `=0` still bisects. New
  `AXL_SHELL_LAUNCHER_BIN` stages a given PE as the launcher — which is how the
  fault is now reproducible without the firmware, and so how it is tested.

  Two things this corrected. The consumer risk was overstated: host-tools ships
  scripts only — no launcher binary, no Makefile, no `libaxl.a` — so packaged
  consumers never had the launcher and still do not; the affected population is
  source-tree users. And the failure space has two shapes, only one of which
  needed anything: a launcher that *returns* is already self-healed by firmware
  (BdsDxe falls through to `Boot0002 "EFI Internal Shell"`, which runs
  `startup.nsh` anyway); a launcher that *hangs* never gives control back, and
  that is the reported shape.

### Fixed

- **The release watcher blocked on a workflow the tag never started, costing
  69% of a cut.** Measured on v4.3.1: `Release` finished at 4m02s and `Docs` at
  5m02s — everything the tag produces was done at five minutes — and the script
  did not return for another **11m05s** of a **16m07s** run, sitting on `CI`.

  `CI` is not triggered by the tag. It is triggered by the `git push origin
  main` that `cut-release.sh` performs two steps earlier, and its integration
  job re-runs the same suite the LOCAL uncached gate already certified on that
  exact commit — which `RELEASING.md` names as the authoritative pre-release
  gate. It also finishes long after the tag is pushed and the release is
  published, so blocking on it cannot prevent anything.

  Both the terminal condition and the final verdict scanned **every** workflow
  on the SHA rather than the expected set. That second half is how v4.3.0
  reported `RELEASE_VERDICT: FAIL` after successfully publishing all 8 assets:
  the failure was a CI container defect, on a run the tag did not start. Now
  only the expected workflows gate; the rest are reported under a heading that
  says they do not gate, because a red CI is still worth reading — it just
  cannot un-publish a release that is already out.

  Also corrects, in `watch-release-runs.sh`, the same stale claim already fixed
  in `cut-release.sh`: "a MAJOR tag triggers Release + Docs, a minor/patch only
  Release". `docs.yml` fires on every `v*` tag, so a minor release was never
  waiting for Docs at all.

  **Measured, not estimated, and NOT bought by dropping coverage:** the local
  uncached gate on both arches is unchanged and still runs before every cut.
  What was removed is a wait, not a check.

### Changed

- **`AXL_CHECKSUM_SHA512` joins `AxlChecksumType`, and `AxlHmac` gained
  SHA-512 support with it.** MD5, SHA-1 and SHA-256 stay AXL's own
  implementations; SHA-512 forwards to `mbedtls_sha512_*` — a hand-written
  fourth compressor would cost the same bytes while adding cryptographic
  code nobody needs to audit. `axl-digest.c`'s dispatcher references every
  algorithm strongly, so the choice is not gated by which algorithm a
  caller actually uses: **any image touching any checksum — even MD5
  alone — now links 2,301 B of mbedTLS** (x64 release: the 61 B adapter in
  `axl-digest-sha512.c`, mbedTLS's `sha512.o` at 2,208 B, and
  `platform_util.o` at 32 B). `AxlHmac` now handles the 128-byte SHA-512
  block (the other three use 64), so `hmac-sha2-512` is available end to
  end.

  **A behaviour change a caller can be surprised by:** `axl_checksum_get_digest()`
  and `axl_hmac_get_digest()` now set `*len` to the number of bytes
  *written*, not the algorithm's full digest length. A caller that passed
  a short buffer and read `*len` back afterward to learn how much space it
  needed now gets its own buffer size back, which makes an exact fit
  indistinguishable from a silent truncation. Size buffers with
  `axl_checksum_type_get_length()` instead. This is a latent-defect fix,
  not new behaviour invented for its own sake: with only 32-byte digests
  in the enum the old contract stayed harmless, but a 64-byte digest
  exposed it directly — had `AxlHmac`'s own fixed-size buffers not been
  widened in the same phase, the old contract would have handed back a
  reported length of 64 for a MAC computed into a `char[65]` hex buffer
  sized for the previous maximum, overflowing it. Both fixes landed before
  the enum value did, so no shipped commit ever carried the live bug.

### Added

- **Raw public key import and export, and per-algorithm availability.**
  `axl_pk_key_from_raw_public()` / `axl_pk_key_get_raw_public()` take the
  encoding an algorithm's own ecosystem uses on the wire rather than a DER
  container -- uncompressed SEC1 (`0x04 || X || Y`, 65 bytes for P-256, 97 for
  P-384) for ECDSA, with RSA rejected because it has no meaningful raw form.
  This is what SSH and COSE consume. `axl_pk_alg_available()` answers a
  question `axl_pk_available()` cannot: whether *this image* linked a
  particular algorithm, which distinguishes "not linked" from "the operation
  failed" -- both of which otherwise surface as a NULL handle.

### Changed

- **`AxlPkKey` is a tagged union behind a per-algorithm provider vtable.** It
  used to *be* an `mbedtls_pk_context`; Ed25519 cannot be one, because mbedTLS
  3.6.3 has no twisted-Edwards curve at all. No behaviour changed for ECDSA or
  RSA -- the same mbedTLS calls run in the same order on the same data, and
  every existing vector passes unchanged, which is the claim the restructure
  rests on. The cost is measured, not estimated: an image that verifies and
  signs but never generates a key grows **+8,976 B `.text`**, because the
  provider object holds strong references to all eleven operations and
  `--gc-sections` can no longer separate keygen and the DER writers from what
  a consumer actually calls. `AXL_PK_ED25519` remains reserved and fails
  closed at every entry point.

## 4.3.2 — 2026-08-27
### Fixed

- **`rsod-decode.py` could not do the MSVC PE + `.map` workflow, and said
  nothing about it.** A consumer decoding a real crash — a UEFI application
  built with MSVC, shipped as a PE with a linker map beside it, no ELF, no
  `.debug`, no PDB, arriving as a whole PuTTY capture — hit eight separate gaps
  in one afternoon. Symbol resolution was never the problem: given the right
  image the tool resolved the faulting function from the map alone and
  annotated the argument registers to the exact globals. Everything below is
  the tool getting to that answer on its own.

  - **`--detail` printed no disassembly at all, with no warning.** It drove
    `nm`/`objdump` against `Image.elf`, which is `""` for a PE with no sibling
    `.debug`, so both ran on an empty path and the function printed nothing.
    The faulting instruction *was* the answer — `mov %gs:0x58,%rax` — and
    `objdump` reads the PE perfectly well. It now falls back to the PE, takes
    the function start from the map, cuts the listing on an instruction
    boundary instead of a byte count, and when it genuinely cannot decode
    anything it says why. `--dump` had the same empty-path defect and now
    lists map symbols; `--markdown` had it too.

  - **Nothing checked that the image belonged to the dump.** Handed a
    *different build of the same source*, the tool emitted specific,
    confident, entirely fictional symbols with no signal anywhere in the
    output. Two gates now run before any symbol is printed, and a failure is a
    banner above the report (`image_warnings` in `--json`, a blockquote in
    `--markdown`): `SizeOfImage` against the size the dump's own loaded-image
    list records at that base, and whether the faulting PC and each branch
    record decode to an instruction boundary. On the reported capture all four
    fire.

  - **`SizeOfImage` was never read from the PE.** The size was hard-coded to
    `0x20000`, so on a 2 MB image every address past 128 KB was reported as
    "outside all known images".

  - **Each artifact now stands alone.** A `.map` is accepted as a symbol
    source (`--map`, or `--image`) — it holds every symbol *and* the preferred
    load address — and an image alone still disassembles. The load base no
    longer has to be given: it is inferred from the dump's loaded-image list,
    the map's `Preferred load address` and the PE `ImageBase`, in that order,
    so a relocated image resolves against where the firmware actually put it.

  - **The offset printed was the RVA repeated.** Frames, branch records,
    register annotations and the stack scan now read `Func + 0xA` — how far
    into the function the fault landed, which is what makes it findable.

  - **The frame-pointer walk guarded only `fp == 0`.** The reported capture's
    `BP` was *odd*; the walk followed it anyway and printed a fabricated frame
    under the heading "Stack trace", above the stack scan that had the correct
    and complete chain. The pointer is now rejected as unusable, and the scan
    is no longer hidden behind `--detail` when the firmware printed no frame
    list.

  - **Branch records were parsed and never resolved** — used only to detect
    the dump format and to OCR-correct their own digits. They are exact and
    free: on the reported crash the target *was* the faulting function's
    entry, proving the fault happened on its first call, in the prologue, and
    the source named the caller with no stack walking at all. Both ends are now
    resolved and printed.

  Found along the way and fixed: an ELF with a sibling `.map` — what an EDK2
  build leaves behind — had the map's `Preferred load address` added to an
  already-absolute ELF address, so the binutils fallback decoded empty space
  (`gdb` handles that case itself, which is what hid it); an extensionless
  image registered itself as its own `.map`; absolute map symbols (`__AbsoluteZero` at address 0) sorted
  ahead of every real symbol and printed as negative RVAs; a map file was
  re-read and re-parsed once per address (~30 times for one dump); and
  `--dump` blocked forever reading stdin from any script, since stdin is not a
  tty there.

- **`rsod-decode.py` read AXL's own crash reports worst of all.**
  `drivers/crashhandler/report.c` writes a report whose last line tells the
  reader to run this script — and the script took only the registers and the
  faulting PC from it (they look like the Dell `REG=VALUE` shape). It ignored
  the `Image:` line stating the load base, the whole `Loaded Images:` table,
  and every frame of the `Stack Trace:` section, so the advice printed at the
  bottom of every crash report was for a decoder that had to be told the base
  by hand and then answered with a single frame. All three are parsed now: on
  a real captured crash the same report decodes to a 17-frame backtrace with
  source lines, base inferred, no `:BASE` given.

  The report's own advice was wrong in two more ways, neither of which anything
  checked: it named `--file` (renamed below) and it pointed at `<build>/<name>`
  — the stripped `.efi`, not the `.so` that carries the DWARF. It now prints
  the `.so`, drops the `:BASE` it no longer needs, and `test-crashhandler.sh`
  **runs the command the report prints** rather than a command that happens to
  work. (Appending `.so` to a name that already ends in `.efi` produced
  `CrashTest.efi.so`, a path that exists nowhere — caught by running it.)

- **A PDB could only be discovered, never named — and the failure was
  silent.** On MSVC the PDB is the *only* route to source lines
  (`/MAPINFO:LINES` is `LNK1117: syntax error` on 14.36, so a map cannot carry
  them). 4.3.2 resolved PDB lines already, but only where `llvm-addr2line`
  found the file itself, under the absolute build-host path the PE records —
  in practice its basename, beside the image. Archived release artifacts are
  renamed per version, so the PDB routinely sat right there, matched and
  unused, and the report showed `fn + 0x1a` with no line and no reason.

  - **`--pdb FILE`** names one outright, and a `.pdb` is accepted wherever a
    symbol source is (`--image`, and alone). It overrides discovery.
  - **A renamed PDB is now found unaided**, by matching the CodeView GUID/age
    from the PE's debug directory against the PDB's own info stream — an
    identity that survives renaming, where the filename does not. Both are
    read directly, so this needs no `llvm-pdbutil`.
  - **A PDB from a different build is refused and reported**, not trusted. It
    is the same class of gate as 4.3.2's image/dump validation, and a worse
    failure to leave open: a mismatched PDB produces specific *source lines*,
    which are believed precisely because they are specific.
  - **The report names the symbol sources it used**, and says why line numbers
    are missing when they are. The three cases — no PDB, PDB present but
    unmatched, PDB used — were previously distinguishable only by noticing
    that no line number had appeared.

- **Review pass before the cut, 15 findings, all fixed.** The ones that
  changed behaviour: a duplicated loaded-image list (a reboot loop writes one
  per boot) made base inference reject its own answer; a map with no
  `Preferred load address` sized the image at 5 GB, so `SP` and the flags
  register were annotated as code; the instruction-boundary gate decoded the
  PE while computing addresses in ELF space, so it could never fire for an
  image having both; the tightened map-entry regex dropped every entry
  carrying MSVC's `i` (import) flag, attributing addresses inside them to the
  preceding function; AXL's own crash reports produced no exception type and
  no cause, because the diagnosis engine only speaks EDK2's `0e(#PF)`
  spelling; and `report.c` padded short register names (`R8 =`, and `X0 =`…
  `X9 =`, `FP =` on aa64) while every consumer scans for `NAME=VALUE`, so ten
  aa64 registers were silently dropped from every decode. A `.pdb` given
  without its image is now refused with a reason rather than accepted and
  producing an empty report — LLVM cannot symbolize a PDB alone.

### Changed

- **`--file` is now spelled `--rsod`.** `--file` still works everywhere, so
  existing scripts and muscle memory are unaffected. The help text also states
  what was never obvious: the argument may be a whole console capture with the
  dump buried in it, not a pre-trimmed dump.

### Added

- **`test-crashhandler.sh` now decodes the report it produces.** The crash
  handler and the decoder are a pair — the report ends by naming the decoder —
  and nothing had ever run the two together. It is also the only place in the
  tree where the decoder meets a *real* crash: real registers from a real
  exception, real frames, and a `.so` with real DWARF.

  **Its aa64 leg is now actually scheduled.** The `# test-meta:` header said
  `arch=x64` from the day it was added — set by the bulk commit that
  introduced the parallel runner and never revisited — while the file's own
  comment said "x64 AND aa64" and its per-arch branches only make sense if the
  aa64 leg runs. It is `arch=both` now, with `est=` corrected from 40 to the
  measured 110 (x64 41s, aa64 108s and 109s, 23 passed every time). No CI
  cost: `ci.yml` runs the integration suite `--arch X64` only.

- **`test/integration/test-rsod-decode-pe-map.sh` — 94 host-only checks over a
  script that had none.** The captured data that exposed all of the above is
  vendor firmware and cannot live in this repo, so `lib/make-rsod-fixture.py`
  synthesizes an equivalent: a real PE32+ `objdump` can disassemble, an
  MSVC-shaped map, and a whole PuTTY capture. Its geometry is chosen to
  discriminate — the faulting function sits past the old 128 KB guess, the
  fault lands at entry + 0xA behind a real prologue, `BP` is odd, and the
  `wrong-build` variant is a genuine near-miss with a different `SizeOfImage`
  and one byte shifted into the prologue. Every new detector is
  sabotage-verified. A real MSVC PE+PDB pair cannot be built in this tree, so
  the synthetic `.pdb` is a valid MSF carrying a CodeView identity and *no line
  table at all* — enough to exercise every decision about which PDB to use, and
  deliberately not enough to appear to resolve a line. Line resolution is
  covered by an opt-in check (`RSOD_PDB_FIXTURE` / `RSOD_PDB_EXPECT`) against a
  real MSVC corpus, which skips silently when unset rather than baking in a
  path that exists on one machine only. Every detector is
  sabotage-verified — including each of the three places a crash report states
  its load base, where isolating one source needs a fixture with the other two
  absent, and until that existed two of them passed with the parser
  deliberately broken. The ELF/DWARF path — which this change did not target and
  which also had no test — is guarded too, on **both** architectures: an
  AArch64 `.so` built with the cross gcc, resolved and disassembled through
  `aarch64-linux-gnu-nm` / `-objdump`, since the decoder names those by prefix
  and an x64-only suite proves nothing about whether it names them correctly.
  Those runs hide `gdb` behind a failing shim, which is load-bearing twice
  over: gdb masks the ELF-plus-`.map` defect entirely, and a gdb that answers
  nothing is what proves the objdump fallback is reached at all — which a bare
  `return` used to prevent.

## 4.3.1 — 2026-08-20
### Fixed

- **A consumer build reached into the host toolchain in exactly one place.**
  `axl-cc` shells out to `nm` three times; two named `${CROSS}nm`, and the
  `--minimal-runtime` log-emitter check named `${NM_BIN:-nm}` — the host's.
  `NM_BIN` is never assigned, so that default is what always ran. Both cross
  toolchains ship an `nm` and `$CROSS` was already resolved, so it now defaults
  to `${NM_BIN:-${CROSS}nm}`; the override stays.

  No behavioural difference on an ordinary machine — a host binutils `nm` reads
  both ELF targets fine — which is precisely why it survived. The value is the
  claim it protects: 4.0.0's *"the SDK now takes no compiler, assembler or
  linker from the distro on either arch"*. `nm` is binutils, and this was the
  one place that sentence was not literally true.

  **Broader than first reported.** The finding came from a consumer poisoning
  every host toolchain binary on `PATH`, where the visible symptom was a hard
  refusal (*"cannot tell whether this app logs"*) on the one app that left the
  log question open. But the same `nm` pass runs on **every** link, feeding the
  C++-link detection as well — so an ordinary full-runtime build was invoking
  host `nm` too. It merely tolerated the failure silently, which for a C++ link
  would have mis-detected the link shape rather than degraded politely.

  The diagnostic now names the binary actually tried, which is a cross-prefixed
  one.

- **Nothing enforced the hermeticity claim, so a one-line gap outlived it.** The
  4.0.0 statement rested on a one-time inventory; it took a consumer's
  experiment to find the exception. `test-hermetic-toolchain.sh` makes that
  experiment permanent: it replaces every host toolchain name on `PATH` with a
  shim that records itself and exits 111, builds through `axl-cc`, and asserts
  both that the build succeeds and that **zero** shims were invoked. Recording
  matters more than the exit code — a build that succeeds having called one of
  them is still not hermetic.

  It fixes the fixture on the shape that needs inspection (`--minimal-runtime`
  with the log question deliberately left open); declaring `log` or `nolog`
  skips the check entirely, so a fixture that declared one would have reported
  green forever. A grep for unprefixed tool names was considered and rejected:
  it approximates the property and drifts, where poisoning `PATH` is the
  property itself.

- **CI could not run the cross `objdump`, and the gate blamed codegen.** The
  `clang-tidy` job installs host `binutils`, but `check-cxx-entry` reads the
  compiled object with the *cross* `objdump` from `/opt` — a prebuilt binary
  linking `libdebuginfod.so.1`, which `ubuntu:26.04` does not ship. It could not
  load, so the gate counted zero `.init_array` entries and reported *"registered
  NO .init_array entry"*. That failed the v4.3.0 tag run against code that is
  clean locally. Adds `libdebuginfod1t64` (the 64-bit `time_t` rename; plain
  `libdebuginfod1` does not exist on 26.04). The dependency arrived with a
  deliberate improvement — `check-cxx-entry` moved to the cross tools so
  `ARCH=aa64` would be reliable rather than accidentally-working — and the apt
  list was not moved with it.

- **`check-cxx-entry` reported "cannot run" as "found nothing".** Both of its
  readers were affected, not just the one that failed: a `nm` that cannot start
  makes `grep` match nothing, which it printed as *"missing or name-mangled in
  C++"*; an `objdump` that cannot start yields an empty section list, which it
  printed as *"registered NO .init_array entry"*. An unrunnable toolchain
  produced **three** wrong diagnoses per variant, each sending the reader after
  a defect that does not exist. It now probes both tools before trusting either,
  and checks their exit status at the point of use, so a tool that cannot run
  says so and names itself. This is the third recorded instance of the shape —
  `check-awk-portability.py`'s own docstring cites the `strtonum` version.

- **The release watcher never waited for Docs on a non-major tag.** It expected
  `Docs` only for `vX.0.0`, but `docs.yml`'s trigger is `push: tags: ['v*']`
  with no version filter, exactly as `RELEASING.md` states. On a minor or patch
  release, if Docs was still queued when Release finished, the cut reported
  success having never looked at it — and a tag cannot be re-cut, so that is a
  broken docs site behind a green release. v4.3.0 was only checked because an
  unrelated CI run kept the poll loop alive.

- **`run-integration.sh` printed a spurious "No such file or directory"** on
  every uncached run. The `2>/dev/null` sits on `wc`, but the `<` redirect is
  performed by the *shell*, so nothing at the call site could suppress it. Both
  tally files are now created empty up front — there were **two** readers with
  the identical defect and only one had been reported, so removing the
  precondition beats defending it twice. Counts were always correct; this was
  noise, of the kind that trains a reader to skim a release run's stderr.

### Changed

- **`cut-release.sh` now runs the docs gate before it pushes anything.**
  `scripts/build-docs.sh --ci-doxygen` was documented in `RELEASING.md` as "the
  one gate worth running that the normal `verify.sh` cannot substitute for" —
  a dev box's doxygen is newer than CI's and accepts markup the older one
  rejects, a skew that shipped broken docs at v3.2.0 and v4.2.0. Being
  documented did not make it happen: it was missed again cutting v4.3.0, which
  was clean only by luck. Now enforced as a precondition, before the first push,
  so a failure costs nothing. Escapable by name with `--no-docs-check`, which
  says out loud what was skipped, because a check with no way past it gets
  commented out the first time it is inconvenient.

## 4.3.0 — 2026-08-19
### Breaking

- **`--minimal-runtime` means minimal: it no longer implies `stdio` and
  `args`.** The flag used to link the stream layer and argv handling
  unconditionally; it now links `axl-crt0-minimal.o` — firmware globals,
  `main`, exit status — and nothing else. `--minimal-runtime=stdio,args` is
  the old behaviour spelled out.

  **This silently changes the meaning of a flag consumers already pass**,
  which is why it is filed here rather than under *Changed*. Each of the three
  pieces is handled, by a different mechanism:

  - `stdio` **self-corrects**: referencing `axl_printf` and friends pulls the
    stream layer, and it self-initialises. Nothing to declare.
  - `log` **is refused**. An app whose own objects reference an emitter and
    that named neither `log` nor `nolog` is refused at link with both spellings
    named. Silence is a fine answer; it is not one the driver assumes for you.
  - `args` **is now refused too** — new in this release, and the reason this
    entry is worth reading twice. A `--minimal-runtime` link whose `main` is
    declared with parameters is refused unless the caller names `args` or
    `noargs` (a new keyword, the counterpart to `nolog`). `main(void)` is
    unaffected and has nothing to declare.

  Logging is visible to `nm` — `axl_error` leaves an undefined `axl_log_full`
  in the caller's object. **Reading `argv` emits no symbol at all**: it arrives
  in registers, and `main(void)` and `main(int, char **)` are one name with one
  linkage. So `main`'s arity is read from DWARF, which is available because
  `-g -gdwarf` is on in `DEBUG` *and* `RELEASE`. When it cannot be read — a
  prebuilt object compiled without debug info — that is its own refusal, since
  "could not look" and "takes no arguments" are the same empty answer.

  **Why guard something that does not currently fail.** Measured on this tip, a
  bare `--minimal-runtime` app *does* receive argc/argv — an app returning
  `argc` as its exit status answers `0x3` for two arguments and `0x1` for none.
  It gets them by accident: `axl-cxxrt-stubs.o` is on every link (the porting
  layer travels with the C library) and strongly references `axl_file_info`,
  which drags `axl-fs.o` -> `axl-driver.o` -> `axl-app.o`, and `axl-app.o` is
  what defines `_axl_args_init`. The CRT0's weak reference binds through an edge
  that has nothing to do with argv. That is a coincidence to be spent, not a
  contract: the day it moves, every bare `--minimal-runtime` image starts seeing
  an empty argv with no build error and no diagnostic. Asking now turns the
  accident into a declaration.

- **`axl_pci_get_class_code` now returns `AXL_ERR` for an absent function**,
  matching `axl_pci_get_vid_did` and `axl_pci_get_header_type`. It was the one
  standard-header accessor with no presence precheck: an absent function's
  config space reads all-ones, so it returned **`AXL_OK` with `0xFFFFFF`** — a
  plausible-looking 24-bit value a caller could only recognise by knowing the
  fold width, which is exactly the disambiguation the sibling accessors exist
  to spare it. 4.0.0 documented the asymmetry; this removes it. `class_code` is
  left untouched on the error return.

  **Who this affects:** code that reads a non-`AXL_OK` return as a *bus error*
  worth reporting now sees absent functions as well. Callers that gate on
  `axl_pci_get_vid_did` first — which already folds absent into `AXL_ERR` — are
  unaffected, because an absent function never reaches the call. No in-tree
  caller changes behaviour: `axl_pci_next` skips absent slots by default, and
  the one path that can yield them (`axl_pci_find_by_class(0xFFFFFF, …)`)
  filtered them by class anyway.

  Costs one redundant 16-bit config read per call, since every known caller
  reads VID/DID immediately before. That is the cheaper of the two errors.

  **It is not a fix for firmware that answers absent functions with something
  other than `0xFFFF`.** Presence is decided by the bus-level sentinel; a
  platform returning a different constant defeats this precheck exactly as it
  defeats the two sibling accessors, and a consumer facing one still needs its
  own filter.

### Added

- **`hello-minimal` is a supported example**, promoted from a spike. Examples
  ship in the `.deb`/`.rpm` packages and are gated by `make check-examples`,
  so this is consumer-visible surface rather than a test fixture.

### Changed

- **Every produced `.efi` is stripped of its COFF symbol table (~20%).**
  `objcopy`'s ELF -> PE conversion wrote a COFF symbol and string table after
  the last section that the firmware never reads — the PE loader uses the
  section table, the relocation directory and the entry point. It was simply
  never removed.

  | image | before | after | |
  |---|---|---|---|
  | do-nothing AXL app | 47,365 | 37,376 | −21.1% |
  | `hello.efi` | 59,914 | 47,616 | −20.5% |
  | `hello.efi` (aa64) | 69,203 | 50,190 | −27.5% |
  | a shipped 552 KB tool | 552,346 | 435,200 | −21.2% |
  | a shipped 2.9 MB tool | 2,971,435 | 2,952,192 | −0.6% |

  The last row is the useful counter-case: the win is largest where images are
  small and floor-dominated, near zero where the image is real code. **Do not
  quote ~20% as a fleet number** — a consumer measured 15–36% across four real
  x64 tools, which is the honest range.

- **The log engine is opt-in at link time**, so `--minimal-runtime` can
  actually drop it: 36,864 -> 30,720. `axl_log_full` / `axl_log` became
  trampolines in `axl-log-emit.o` forwarding to a weak `_axl_log_vdispatch`,
  and a link that wants logging asks with `-u _axl_log_vdispatch`. Every build
  shape except `--minimal-runtime` asks by default, so ordinary images are
  unchanged. **Zero call sites changed** — the seam deliberately went where the
  callers are not, because a `--cref` map named only the *first* puller in link
  order while `nm` found 27 archive members carrying a strong `U axl_log_full`
  (682 call sites in 140 files library-wide).

- **`axl-cc` names the unset locator instead of the missing lib dir.** With
  `AXL_TOOLCHAIN=cross` and a forgotten locator it reported `no SDK libraries
  for arch 'x64' …` rather than naming `AXL_X64_GCC`: the `LIB_DIR` check ran
  ~300 lines before the toolchain refusal and won the race for the mistake most
  likely to produce it. A missing locator is a configuration error the caller
  can act on; the other is reported second.

- **The event close ring is smaller (−4 KB `.bss` per loaded image), and it
  stays in RELEASE.** It reads as a diagnostic and is not: it *returns*,
  skipping a second `gBS->CloseEvent`, to avoid a DxeCore `CoreCloseEvent`
  `#GP`. Compiling it out would have traded RAM for a firmware crash on shipped
  images. It costs **zero file bytes** either way — `.bss` has
  `PointerToRawData = 0`, so halving the record left the `.efi` byte-identical
  at 47,365.

### Fixed

- **A driver image registered C++ constructors and ran none of them.** An app
  image initialised the C++ runtime (`AXL_APP` -> `_axl_init` ->
  `_axl_cxxabi_run_init_array`); a driver image never reached it, so a driver
  linked `__init_array_start`/`__init_array_end` bracketing real constructors
  and nothing that walked them. Measured before the fix: 2 constructors
  registered, 0 walkers, in all three images. No link error, no warning — and
  because crt0 zeroes `.bss`, every unconstructed global read as a plausible 0
  rather than faulting, putting the symptom nowhere near the cause.
  `axl_driver_init` now walks `.init_array` for all three DriverEntry-emitting
  macros.

- **A clean checkout could not link.** P4 put `$(PORTING_OBJS)` on every link
  inside `LINK_LIBS`'s `--start-group`, but no link target listed them as
  prerequisites, so `make` never built them first and a cold tree failed with
  `cannot find …/axl-cxxrt-alloc.o`. Invisible on any warm tree, which is why
  it survived ~40 commits and reached CI. The two roles of `LINK_CRT0`
  (prerequisite list for 77 targets, and recipe text in five places) are now
  split, so the objects land on the `ld` line exactly once.

- **`run-qemu.sh` exited 1 with no output at all** when a stale scratch
  directory was left in `/dev/shm`. `rmdir` returns 1 on a non-empty directory;
  `2>/dev/null` hid the message but not the status, and the command after the
  final `||` is not exempt from `set -e`. The depth-2 sweep matched only
  `axl-qemu.*`, so an `axl-itest.*` base holding `axl-ctest.*` children could
  never empty. Both halves fixed. Ships to consumers via host-tools.

- **`check-awk-portability` could not see `axl-cc`, the script it most needed
  to.** It found files by glob, and `scripts/*.sh` matches neither
  `scripts/axl-cc` nor its `axl-c++` alias — the two scripts that ship to
  consumers carry no extension. The driver holds the largest awk program in the
  tree and the gate read none of it: a `strtonum` planted there was reported as
  *"clean — 203 build files, no gawk-only functions"*, which reads exactly like
  coverage. Discovery now also picks up tracked, extensionless files with a
  shell shebang, which covers the next such script on the day it is written. A
  new `--list` mode makes what the gate scans assertable, and
  `test-awk-portability-gate.sh` asserts it — a scanner's silence means nothing
  until you can show it was looking.

- **`verify.sh` ran two artifact-building gates concurrently with the builds
  they share a prefix with.** `check-pe-stripped` and `check-log-linkage` sit in
  `LINT_GATES`, whose contract is "reports clean and builds no `libaxl.a`" —
  but both take `$(PREFIX)/*.efi` prerequisites, so each runs the `libaxl.a`
  recipe (first act: `rm -f $@`) underneath an x64 job building into that same
  default prefix. Two separate `make` processes, nothing locking. Deriving
  `LINT_GATES` from the Makefile stopped the two *lists* drifting, which is not
  the same property as every member being safe beside a build. They move to
  `LINT_GATES_ARTIFACT` and run serially after the parallel jobs — also the
  cheapest place for them, since the x64 job has just built every image they
  read.

- **`check-release-semver.sh` named only the FIRST breaking entry.** The
  refusal listed entries with `grep -A3`, a fixed three-line window after the
  heading — enough for the one-line bullets in its own fixtures, wrong for real
  entries, which run to several paragraphs each. So it printed one bullet and
  silently dropped the rest, and the person deciding whether to pass
  `--allow-breaking` read a short list as a complete one. That is the incident
  this guard exists to prevent, one layer in: the information sits in the file
  and never reaches the reader. It now spans the whole section, stopping at the
  next `###` heading so it cannot spill into *Fixed* either.

- **A staged SDK left inside the source tree can no longer serve itself as the
  SDK.** `scripts/axl-cc` resolves its SDK root to the repo top, which is
  meaningless for a checkout — until the checkout happens to *look* like a
  prefix, which is what an old `install.sh --prefix .` leaves behind. Those
  four paths (`bin/ lib/ include/axl-sdk/ share/axl/`) are gitignored by name,
  so `git status` reads clean throughout. Reported from a consumer build
  against the dev tip, where `scripts/axl-cc --version` answered **2.8.7 (built
  2026-07-08)** inside a checkout that had just staged 4.2.0 — six weeks and
  two major versions behind itself. Nothing fails: it compiles, links, boots
  and passes, against the wrong library. The failure corrupts a *measurement*,
  not a build.

  Two independent guards, because the first only helps people who run
  `install.sh`:

  - **`install.sh` warns** about a staged SDK at either historical prefix. It
    already did this for the pre-O1 `./out` default; the source root is the
    other one and was uncovered, so a run that staged 4.2.0 into `stage/` said
    nothing about the 2.8.7 one level up. Both candidates and their removal
    advice now come from one helper (`axl_warn_stale_sdk_prefix`) rather than
    two hand-maintained spellings — the drift that left this gap. Still
    **warned, not deleted**: neither directory is the prefix that run owns.

  - **`scripts/axl-cc` refuses by name** rather than resolving against whatever
    is lying around, from `--version` as well as from a compile. `--version`
    was the call that lied, and it exited 0 either way — with a stale version
    on a dirty tree, with `unknown` on a clean one.

  The removal advice differs per candidate and that is load-bearing: at the
  source root `share/` and `include/` hold tracked sources, so the `./out`
  message's `{bin,lib,include,share}` brace expansion would delete the tree it
  is trying to protect. A checkout is told `git clean -Xdf --` those four
  gitignored paths; an unpacked source tarball, which has no `.git`, is given
  the paths explicitly.

  `README.md` promised a raw checkout "fails with `no SDK libraries`". That was
  true only for a *clean* checkout, and only incidentally; it is now a refusal
  that names the cause.

  **The same leftovers had already cost a second, unrelated debugging session.**
  `test-toolchain-variant.sh` was green locally and red in CI, because an
  untracked `<repo>/lib/axl/x64` from an old in-tree install made an early
  existence check succeed on one box and not the other. That was diagnosed and
  worked around as a test-ordering problem; it was this. A stale prefix does not
  announce itself as a stale prefix — it shows up as two machines disagreeing.

## 4.2.0 — 2026-08-18
### Added

- **`axl-c++ --no-eh-frame`** — drop the unwind tables from a C++ link that
  will never catch. Since P4 every C++ link takes the exceptions linker
  script, so a program containing no `try`/`catch`/`throw` still carried the
  frame tables and the throw path. This flag selects the plain script AND
  swaps `axl-cxxrt-eh.o` for `axl-cxxrt-nothrow.o`, whose `__cxa_throw`
  intercepts *before* the unwinder is entered: an unhandled `vector::at()`
  range error still halts and still prints its type and `what()`. Simply
  selecting the plain script does neither — it fails to link
  (`__eh_frame_start` is undefined under `--no-undefined`) and, once forced,
  **wedges the machine**: unwinding a frame with no FDE takes an unhandled
  CPU fault. **Refused with `-fexceptions`**, and refused when an input object
  references `__gxx_personality_v0`, because that combination would silently
  kill every catch block.

  Worth **−12.5% to −13.9% per binary on x64** and **−3.1% to −4.4% on aa64**
  across a consumer fleet of 34 real tools (16.40 MB → 14.12 MB in total).
  **Do not quote one percentage for both arches**: on x64 `.eh_frame` scales
  with the program and dominates the saving; on aa64 it is roughly constant,
  so most of the (smaller) saving there is the garbage-collected throw path.

- **`axl::preorder_pruned(root, descend)`** — a pre-order walk whose predicate
  governs the DESCENT, not the output. The rejected node is still visited and
  only its subtree is skipped, which is what a collapsed tree view needs.
  `preorder(n) | std::views::filter(pred)` cannot express it: `filter` drops a
  node after the walk has already descended into it, so the hidden subtree is
  still traversed. Allocation- and stack-free like the other ranges; yields an
  `input_range`, since the predicate lives in the iterator and a capturing
  lambda is not default-constructible.

- **Six C++ seam headers over the C API**, completing the C++ layer (C0-C7).
  `axl-cstr.hpp` (`axl::view` / `axl::adopt`), `axl-array.hpp` (`array_span`),
  `axl-ntree.hpp` (four lazy, allocation-free ranges), `axl-radix-tree.hpp`,
  `axl-gfx-surface.hpp` (`gfx_target_scope`) and `axl-json.hpp`
  (`json_document` / `json_value` / `json_writer` / `json_scanner`, with a
  chaining `operator[]`). All header-only; the layer compiles no `.cpp` beyond
  the runtime glue, and every one is usable under both `-fno-exceptions` and
  `-fexceptions`.

- **`axl_array_data()` and `axl_array_element_size()`** — hand out the backing
  buffer so a reader stops paying a call per element. This is what
  `axl::array_span` is built on.

- **JSON: three decoded-length queries and `axl_json_double`.** A caller can
  now size a decoded string before allocating for it, and the writer can emit
  a `double`.

- **`axl_image_watch_loads`** — call a callback whenever an image is loaded,
  with no event loop. `axl_loop_add_protocol_notify` already covered a program
  that runs an `AxlLoop`; this is for the case that has none, where a resident
  DXE driver returns from its entry point and iterates nothing, so the
  firmware must do the calling. It exists because anything holding a snapshot
  of the loaded-image set needs to know when that set changes — see the
  CrashHandler fix below.

- **`printf("%zu", …)` works on x64.** It previously emitted the literal text
  `zu` — likewise `%zd`, `%ju` and `%td` — while working correctly on aa64.
  `%zu` on a `size_t` is the most common conversion in C and it failed
  *silently*, which made it a portability trap rather than a missing feature.
  The x64 toolchain is rebuilt as **`14.3.0-axl3`** with
  `--enable-newlib-io-c99-formats` and the rest of ARM's newlib flag set, taken
  verbatim from the manifest ARM ships inside its own toolchain. Consumers pick
  this up by re-running `axl-install-toolchain x64`; the pinned URL and sha256
  in `scripts/axl-toolchains.conf` move with it.

- **newlib 4.4.0 → 4.5.0 on x64**, matching ARM's version. This fixes newlib's
  own `struct mallinfo`, which in 4.4.0 filled ten `int` fields into a struct
  its `<malloc.h>` declares as ten `size_t` — callers read pairs of 32-bit
  fields as single 64-bit ones followed by uninitialised stack.

- **`<iostream>`, `<sstream>` and `<fstream>` work.** `std::cout` reaches the
  UEFI console, `std::ofstream` writes to the ESP, and `std::ostringstream`
  round-trips including `double` — booted on both arches. Before this a
  default C++ link carried no libstdc++ at all, so every stream symbol was an
  undefined reference; the compile always succeeded and the failure was at
  LINK, which is why it read as "not supported" rather than "not linked".

### Changed

- **`libaxl.a` no longer carries ASYNCHRONOUS unwind tables on x64.** This is
  a LIBRARY build flag and deliberately not a consumer one: `axl-cc` and the
  generated CMake package are unchanged, so your own objects still compile
  with whatever your gcc defaults to. What shrinks is the AXL code linked
  into your image. `-fno-asynchronous-unwind-tables` joins x64's
  `CFLAGS_BASE`, taking
  `libaxl.a` from 158,976 bytes of `.eh_frame` to **0**, and a default-`_eh`
  C++ consumer image from 207,509 to 195,733 bytes (**-5.7%**). Only the
  asynchronous form goes — it serves debuggers and profilers by being valid at
  every instruction, while exceptions consume the SYNCHRONOUS tables
  `-fexceptions` implies, which are exact at call sites. All 7 cases of
  `cxx-exceptions-selftest` still pass on both arches, including throw-and-
  catch from a global constructor before `main`. C-only images and
  `--no-eh-frame` images are byte-unaffected: `--gc-sections` had already
  collected `.eh_frame` there. aa64 is untouched because `aarch64-none-elf`
  already defaults the flag off — a per-TARGET default, not an architecture
  property, since `aarch64-linux-gnu` defaults it on.

- **There is ONE C++ link shape now, and it carries libstdc++.** `axl-cc` used
  to pick between two: a default link with AXL's `libaxl-cxx.a` substituting
  for libstdc++, and an `-fexceptions` link with the real thing. They could
  never coexist — 53 of the archive's 56 symbols collided — so passing the
  wrong flag failed at runtime on the first throw rather than at link. Every
  C++ link now takes the toolchain's `libstdc++`/`libsupc++`, the four
  `axl-cxxrt-*.o` glue objects and the exceptions linker script; `-fexceptions`
  is a compile-side flag only.

  **Cost, measured on `sdk/examples/containers.cpp`, x64 `--release`:**
  `.text` 33,984 → 80,912 (+46,928, +138%); `.efi` 58,758 → 159,097. An image
  that actually uses the streams is far larger — 734,512 bytes of `.text` on
  x64, 702,576 on aa64 — which is why `axl::cout` (roughly 700 bytes over an
  equivalent `axl_printf` program) remains the right default for a serial
  console. `test-cxx-iostreams-qemu.sh` pins both the behaviour and a per-arch
  size ceiling.

  **A C image is untouched.** No libstdc++, no exceptions linker script, no
  change in bytes.

- **Diagnostics for an uncaught container failure got better.** `vector::at()`
  out of range used to print `axl-cxxabi: __throw_out_of_range_fmt` from AXL's
  stub. It now reaches libstdc++'s real `__throw_out_of_range_fmt`, unwinds to
  AXL's terminate handler, and prints the exception type and `what()`:
  `terminate: uncaught exception of type St12out_of_range` /
  `what(): vector::_M_range_check: __n (which is 99) >= this->size() (which is 3)`.
  This is why every C++ link takes the exceptions linker script: without a
  registered frame table the throw arrives via `_URC_FATAL_PHASE1_ERROR` and
  prints neither.

- **`make check-no-avx` scans the toolchain's `libstdc++.a` and `libsupc++.a`.**
  Its previous subject was `libaxl-cxx.a`, whose `axl-cxx-rehash.o` /
  `axl-cxx-libm.o` existed precisely because a DISTRO libstdc++ carries AVX in
  the container path — `#UD` under UEFI, which boots `CR4.OSXSAVE` clear. With
  those deleted the exposure moved to the archive the SDK consumes, so that is
  what the gate reads. Also closes a pre-existing gap: the `-fexceptions` path
  has linked libstdc++ since long before this change and was never covered.

- **An `-fexceptions` image is ~43-46% smaller, and an uncaught throw finally
  says something.** libstdc++'s `__gnu_cxx::__verbose_terminate_handler` is the
  default terminate handler, so every exceptions image linked it — and behind
  it `__cxa_demangle` and newlib's `stdio`. Under UEFI it printed **nothing**:
  its output goes to a newlib `stderr` no UEFI image wires up. So the cost
  bought negative value.

  AXL now preempts it with one object on the `-fexceptions` link path
  (`src/cxxrt/axl-cxxrt-terminate.cpp`). Measured on
  `cxx-exceptions-selftest.cpp`, `--release -fexceptions`:

  | arch | before | after | delta |
  |---|---|---|---|
  | x64 | 264,185 | 150,920 | −113,265 (−42.9%) |
  | aa64 | 259,933 | 139,651 | −120,282 (−46.3%) |

  The replacement names the exception rather than printing a fixed string,
  which costs +89 B on x64 / +655 B on aa64 — `__cxa_current_exception_type()`
  gives the mangled name for free and a rethrow recovers `what()`:

  ```
  terminate: uncaught exception of type St13runtime_error
    what(): a deliberate uncaught error
  ```

  The type name is **mangled** by design: demangling it is the whole 112 KB.
  Nothing to do to get this — it applies to any `axl-c++ -fexceptions` build
  through `axl-cc`, the Makefile, or the CMake package. **Restage first**
  (`scripts/install.sh --arch all --cpp`): an existing staged SDK lacks the new
  object, and `axl-cc` refuses the link by name rather than silently linking
  the old handler.

### Removed

- **`libaxl-cxx.a` and its seven sources (1,696 lines).** `operator new` /
  `delete` in every form, the five `std::__throw_*` halts, `std::terminate`,
  `abort`, `ceil`, `_Prime_rehash_policy`, `std::_Rb_tree`, `_Hash_bytes`,
  `_List_node_base` and the `basic_string` out-of-line members are all
  libstdc++'s now.

  The five that were not about iostreams were kept for two reasons that no
  longer hold. **Size:** keeping them saves ~3 KB of `.text` against a
  +47 KB budget. **AVX:** they were written against a distro libstdc++;
  `scripts/check-no-avx.py` finds the hermetic toolchain's `libstdc++.a` and
  `libsupc++.a` clean across all 189 members.

  The SDK still conveys **no** libstdc++ — `axl-cc` resolves the consumer's
  own installed copy via `-print-file-name`, so the GCC Runtime Library
  Exception's one restriction stays out of scope. That toolchain has been a
  hard prerequisite for every link since `libc.a`/`libm.a`/`libgcc.a` joined
  them, so this adds no install step.

### Fixed

- **A NULL value in a radix tree was not counted as a value.** `axl_radix_tree`
  treated a stored `NULL` as absence, so inserting one did not raise the count
  and lookups reported a miss for a key that was genuinely present. A NULL
  value is a value.

- **x64 CPU exception handlers received garbage.** `EFI_SYSTEM_CONTEXT_X64` is
  generated from the spec HTML, and the generator substitutes `void *` for any
  member type not named in `scripts/uefi-manifest.json5`. That is harmless for
  a member the spec declares as a pointer and fatal for one it declares BY
  VALUE: `EFI_FX_SAVE_STATE_X64` is an inline 512-byte FXSAVE area, so the
  `void *` stand-in put `Rip`, `Rsp`, `Rbp` and every GPR **504 bytes** earlier
  than the firmware writes them. Nothing failed to compile and nothing failed
  to link — `axl_cpu_register_exception` simply reported
  `RIP=0x4F307F9B6302D008` with every register zero, and a zero frame pointer
  yielded no backtrace at all. The type is in the manifest now, and
  `src/util/axl-cpu.c` carries `_Static_assert`s on `sizeof` and
  `offsetof(…, Rip)` so the same silent shift fails at COMPILE time.

- **Every captured exception was reported under the wrong name.** CrashHandler
  stored an `AxlCpuExceptionKind` in the crash record and decoded it as an x86
  vector number — two numberings that agree nowhere, so a `#UD` came back from
  NVRAM as `#BR (Bound Range)`, and on aa64 both kinds decoded to `Unknown`.
  There is one decoder now, used by both the live print and the persisted
  report, and `exception_type` is documented in `<axl/axl-crashrecord.h>`:
  going undocumented is how the two sides drifted apart.

- **Crash reports could not name the faulting image.** CrashHandler snapshotted
  the loaded-image table once during driver init — before the application that
  goes on to fault is loaded — so the report listed 32 firmware images, omitted
  the one that crashed, printed no `Image:` line, and left `rsod-decode.py`
  with no base to rebase against. The table is refreshed on every image load
  now (via `axl_image_watch_loads`), and when it overflows it drops the OLDEST
  entry instead of stopping: the application is enumerated after the
  firmware's own images, so the entries worth keeping are the last ones.

- **A NULL image path rendered as a blank Name column** rather than `Unknown`,
  which is most images at DXE time.

- **The crash report's own decode instruction named flags that do not exist.**
  It printed `rsod-decode.py --from-dump crash-report.txt --symbols <dir>`;
  the tool has neither option, so the one instruction the report gives a
  reader failed outright. It now prints the invocation that works, filled in
  with the faulting image and its base.

- **`libaxl.a` no longer fights newlib over `memcpy`/`strlen`/…** Both archives
  define eleven libc names, and `axl-cc` links both inside one
  `--start-group`, so which one won was decided by whichever reference happened
  to be outstanding when each archive was scanned. That is not a property
  anyone controls, and it broke: `axl-c++ -fexceptions` on a program throwing a
  non-`std::exception` failed with five `multiple definition` errors.

  AXL's are now **weak** — a fallback for links that carry no libc (a C-only
  link is `libaxl.a` and nothing else). Note this buys *coexistence, not
  precedence*: an archive member is still extracted for a weak definition and
  `libaxl.a` is still scanned first, so which copy an image ships still depends
  on what drags each member in. Measured — an image throwing
  `std::runtime_error` takes newlib's `memcpy`/`strlen`, one throwing a bare
  `int` takes AXL's. What changes is that the second is a working link instead
  of five errors.

  Three symbols deliberately stay strong, because newlib's are structurally
  inert under UEFI: `__cxa_atexit` (newlib registers into a table drained by
  `exit()`, which nothing calls here — C++ static destructors would never run),
  `__stack_chk_fail` (writes through `write()`, an AXL stub returning −1, so the
  image would halt naming nothing) and `__stack_chk_guard` (BSS filled in by
  `__stack_chk_init`, which nothing calls — the canary would stay 0).
  `make check-libc-overlap` enforces both directions.

  Verified behaviour-neutral: a C image and an already-working exceptions image
  come out with byte-identical `.text`/`.rodata`/`.data`.

- **`make BUILD=release` (lowercase) silently built DEBUG.** `CFLAGS_BUILD`
  compares against `RELEASE` while `PREFIX` lowercases whatever it is given, so
  debug objects landed in the directory named `release` — aliasing the real
  release tree and wiping it on the next correct build. `BUILD` is now
  case-normalised and any unrecognised value is refused by name, matching the
  guard `ARCH` already had. Gated by `make check-build-mode`.

## 4.1.0 — 2026-08-16
### Added

- **`axl::unique_handle<T>` — unique ownership of an AXL C handle, for C++.**
  `AXL_AUTOPTR` stays exactly as it is for C; what it cannot be is a class
  member, moved, or returned from a factory, so the long-lived cases fell back
  to a raw pointer and a hand-written destructor. This is the same ownership
  idea where the language can express all three.

  ```cpp
  #include <axl/axl-handle.hpp>
  #include <axl/axl-loop.h>          // AND the header declaring your type

  axl::unique_handle<AxlLoop> loop{axl_loop_new()};
  axl_loop_run(loop.get());          // the C API, unchanged
  ```

  **Include both headers.** `axl-handle.hpp` pulls in `<memory>` and
  `<axl/axl-macros.h>` and nothing else; the trait for a type is emitted where
  that *type* is declared. Making `unique_handle<T>` always resolve would mean
  dragging every subsystem header in, and a consumer who tried that shape
  measured its public-header include weight growing ~13x. Missing it is a
  compile error (`'AxlVterm' was not declared in this scope`), not a silent
  failure.

  **Opt-in per type, because owning some of them is a bug.** The deleter
  resolves through `axl::handle_traits<T>`, emitted by the existing
  `AXL_DEFINE_AUTOPTR_CLEANUP` — so ~61 types get a handle in the same line
  that gives C its cleanup attribute, and it cannot drift from the destroy
  function it names. Two types state their reason via `AXL_DEFINE_NO_HANDLE`
  instead of leaving a bare `incomplete type`: `AxlSurface` (a borrowed node in
  a tree `axl_compositor_free` destroys whole) and `AxlJsonReader` (a
  caller-owned value struct). Gated by `make check-handle-exclusions`.

  `sizeof(axl::unique_handle<T>) == sizeof(T *)`, the deleter is stateless, and
  the destroy call inlines to what a hand-written destructor would emit. A
  consumer migrating every `AXL_AUTOPTR` in its tree measured +628 B (+0.10%)
  on its largest image.

- **`AXL_TOOLCHAIN` selects which toolchain supplies the compiler and
  binutils.** `axl` (default, what `axl-install-toolchain` installs) or `cross`
  (one you supply, named by `AXL_<ARCH>_GCC` / `_GXX` / `_BINUTILS_PREFIX`).
  Under `cross` the defaults are not consulted, so a locator left unset is
  refused **by name** rather than silently falling back. Honoured by the
  Makefile, `axl-cc` and `install.sh` alike.

  A variant beside the locators is the convention everywhere this is solved —
  Zephyr's `ZEPHYR_TOOLCHAIN_VARIANT`, EDK2's `TOOL_CHAIN_TAG`, the kernel's
  `LLVM=1` — and AXL had only the locators. See **Removed** below for what
  that cost.

- **`scripts/sdk-prefix.sh` + `AXL_SDK_PREFIX`** answer "where is the staged
  SDK", as `scripts/build-prefix.sh` already answers "where is the build
  directory". Two things lived under `out/` and both were called "the prefix";
  they are now separately addressable. The default is unchanged (`out`), so
  nothing moves unless asked.

### Removed

- **The README's macOS / native-Windows build instructions.** They told you to
  install a Homebrew `x86_64-unknown-linux-gnu` cross and run
  `make CROSS=<prefix>-`. That could not work, for two independent reasons,
  both measured: `CROSS=` has selected **binutils only** since C moved to the
  bare-metal cross (the compiler comes from `AXL_<ARCH>_GCC`), and a
  glibc-targeted cross cannot build the tree at all now that `include/compat/`
  is gone — `deps/` needs genuine newlib headers and dies on the first
  `<stdlib.h>`.

  Building AXL needs a **bare-metal** cross (`x86_64-elf` /
  `aarch64-none-elf`), and those are published for Linux x86-64 hosts only.
  Use WSL on Windows; on macOS, a container or VM. If you have a bare-metal
  cross for your host, point `AXL_TOOLCHAIN=cross` at it.

### Fixed

- **`test-jose-cc-qemu.sh` could report a library defect when staging had
  failed.** It ran `install.sh … | tail -1`, and a pipeline's exit status is
  the last command's — so a failed install reported success, the test carried
  on against a stale staged prefix, and died ten lines later on an undefined
  reference. It now checks the status and says which of the two happened.

## 4.0.0 — 2026-08-15
### Breaking

- **`axl-c++ --hosted` and the CMake `HOSTED` keyword are removed.** Both now
  fail with a message naming the removal. C++ is compiled hosted
  unconditionally, so `std::vector`, `std::string`, `std::map` and
  `std::unordered_map` work with no flag at all — the flag only ever switched
  off a freestanding C++ mode that no longer exists, and removing it from a
  build produces byte-identical output.

  ```console
  # before
  $ axl-c++ --hosted containers.cpp -o app.efi
  # after
  $ axl-c++ containers.cpp -o app.efi
  ```

  ```cmake
  # before
  axl_add_app(myapp myapp.cpp HOSTED)
  # after
  axl_add_app(myapp myapp.cpp)
  ```

  C sources are unaffected and still compile `-ffreestanding`; a mixed C/C++
  image links exactly as before.

  **What the containers cost, measured** (`-Os`, both arches, every image
  booted rather than merely linked). A C++ image that uses no container is the
  same size as the C one to the byte, so the cost below is the containers and
  nothing else:

  | added to a hello image | x64 | aa64 |
  |---|---|---|
  | `<vector>` + `<algorithm>` | +1,782 | +1,962 |
  | `<string>`, real use (`+=` / `append` / `insert`) | +1,863 | +2,115 |
  | `<map>` keyed by `std::string` | +5,415 | +6,395 |
  | `<unordered_map>` | +5,871 | +5,261 |
  | **all four in one image** | **+14,245** | **+14,597** |

  The four together cost less than the sum because they share the string
  machinery. Reach for them.

- **`axl-cc` rejects host headers and host libraries.** A UEFI image cannot
  use them — they describe another libc, another ABI, and an OS that will not
  be there — and the failure mode is a struct that disagrees at runtime rather
  than a link error that names the cause.

  Two checks, because neither covers the other. The **flags** are inspected
  before anything compiles, which is the only point that can see
  `-Wl,-L/usr/lib` or a host `.a` handed in positionally. A separate **`-M`
  pass** after each compile reads the compiler's own record of every file it
  opened, which catches an absolute `#include "/usr/..."` naming no flag at
  all. `-M` and not `-MM`: `-MM` omits system headers by definition, so a leak
  through `-isystem /usr/include` is invisible to it — measured on one
  translation unit at 0 hits against 19. The pass is isolated rather than
  bolted onto the real compile, so it cannot perturb a consumer's own
  dependency flags; it costs ~14 ms against a ~27 ms compile.

  ```sh
  axl-cc --allow-host-paths myapp.c -o myapp.efi
  ```

  `--allow-host-paths` is the opt-out, off by default, for the same reason
  `--allow-uefi` is: when a consumer genuinely needs it, that intent belongs on
  the build line where a reviewer sees it. The SDK's own headers and the
  toolchain's are never affected, wherever they are installed.

- **`include/compat/` is gone, and C compiles with the bare-metal cross on both
  arches.** The seven hand-written libc shims existed only because x64
  compiled with the host's gcc and aa64 with a glibc-targeted Linux cross.
  Both arches now use a bare-metal cross whose newlib supplies the genuine
  headers, so the shims stand in front of nothing.

  AXL's own code never used them — across `src/` and `include/` it includes
  only `stddef`, `stdint`, `stdbool` and `stdarg` — so `compat/` was always
  there for third-party sources, and `deps/` gets the real headers now.
  Consumers who let `axl-cc` or the CMake package own the include path need no
  change, and `install.sh` deletes a `compat/` left behind by an older install
  into the same prefix. A build that named `<sdk>/include/compat` itself must
  drop it.

  There is **no host fallback anywhere**: a missing cross is an error naming
  the installer, in the Makefile and in `axl-cc` alike. Falling back would
  defeat the point and re-create the bug the build-state signature exists to
  catch, where a suite run silently measured the host toolchain.

- **`axl-cc --depfile` is removed.** Pass gcc's own `-MD -MP -MF <path>`
  instead; `axl-cc` forwards them like any other compile flag.

  It existed to post-process the dependency file so every path was absolute,
  because a *relative* source makes gcc emit compile-cwd-relative
  prerequisites that CMake's `DEPFILE` resolved against the wrong directory.
  Pass an absolute source — which the generated CMake package now does — and
  gcc's output is already absolute.

  **This also fixes a staleness bug.** `--depfile` used `-MMD` internally,
  which omits `-isystem` headers by definition; the SDK arrives that way, so
  it tracked no SDK header at all and editing one did not rebuild a
  consumer's object. `-MD` lists them.

### Added

- **Real `try` / `catch` under UEFI, on both arches.** `axl-c++ -fexceptions`
  now produces a working exceptions image: throw, catch by type, nested throw,
  rethrow preserving the exception object, and a global constructor that throws
  and catches **before `main`**.

  ```console
  $ axl-c++ -fexceptions app.cpp -o app.efi
  ```

  **There is no `--exceptions` flag, deliberately.** `-fexceptions` is a real
  gcc flag the caller already has to pass for landing pads to be emitted, so
  `axl-cc` detects that — on the command line, or via an input object
  referencing `__gxx_personality_v0`, so the staged `-c`-then-link flow works
  too. A second AXL-specific spelling would only be a way for the two to get
  out of step. Same shape as the existing `-frtti` detection, sharing its
  single `nm -u` pass.

  The flag selects a linker script that `KEEP`s `.eh_frame` and links the
  toolchain's `libstdc++` / `libsupc++` / `libc` / `libm` / `libgcc` in place
  of `libaxl-cxx.a` — that archive exists to supply what a firmware image
  otherwise lacks, and libstdc++ defines all of it properly, with real throws
  instead of halts. **A C image pays nothing**: the `KEEP` is what would cost
  it +16.8% for tables it can never use, so it lives in a separate script, and
  frame registration hangs off a weak reference that a pure-C link never
  resolves.

  Exceptions are **off by default and cost real bytes when on** — an image
  using all four containers goes 61 KB to 279 KB on x64 (69 KB to 274 KB on
  aa64). Roughly half of that is libstdc++'s verbose terminate handler
  dragging in the C++ demangler and newlib's `stdio`, not the unwinder, which
  is ~22 KB. Budget for it before switching a whole codebase over.

  Callbacks that AXL invokes from its own C frames must still not throw, and
  `AXL_CB_NOEXCEPT` (3.2.0) makes that a compile error rather than a
  convention — AXL's C frames carry no landing pads, so an exception unwinding
  through one runs no cleanup at all.

- **The x86_64-elf toolchain is a published release artifact.** A bare-metal
  x64 cross is now mandatory and no upstream ships one, which left every
  machine facing a ~40-minute source build. `axl-install-toolchain x64` is a
  55 MB download-and-verify, with the source build as fallback — the shape
  aa64 has always had. A checksum mismatch is fatal rather than a silent
  fallback to building, because it means the manifest and the published
  artifact disagree.

- **`axl-cc` refuses an image whose global constructors would never run.**
  AXL walks `.init_array` only, and GCC's `x86_64-*-elf` target defaults to
  emitting constructors into the legacy `.ctors` — so a toolchain built
  without `--enable-initfini-array` produces an image that links clean while
  every global constructor, including the 26 objects' worth inside libstdc++,
  silently does not run. One `nm` over the `.so` already produced, 6 ms per
  link; `make check-ctors` covers what the Makefile builds. Both fail closed,
  and the diagnostic names the toolchain rather than guessing at a cause.

### Changed

- **x64 C++ compiles with AXL's own `x86_64-elf-g++`**, not the host's. The
  SDK now takes no compiler, assembler or linker from the distro on either
  arch, and the `.deb`/`.rpm` depend only on `curl` and `xz-utils` (to fetch
  the toolchains). Install with `axl-install-toolchain all`.
- **A staged C++ build no longer needs a flag to link.** `axl-c++ -c a.cpp`
  followed by `axl-c++ a.o -o app.efi` previously failed on an undefined
  `operator delete`; the C++ runtime archive is now selected from the objects.
- **The generated CMake package calls `axl-cc` instead of reimplementing it.**
  `axl-config.cmake` carried its own compile line, `ld`, `objcopy` and
  `pe-set-debug` — about 200 lines mirroring the script, now 110 that delegate.
  Three build paths become two.

  This fixes two consumer-visible defects. `axl_add_app` produces a custom
  target, so `target_compile_options()` errored with "non-compilable target
  type" — the package had **no way to pass a compile flag at all**, which made
  `-fexceptions` not merely unwired but unreachable. And the previous
  implementation tracked no header dependencies (its `DEPENDS` named only the
  source), so editing an SDK or project header rebuilt nothing.

  ```cmake
  axl_add_app(myapp myapp.cpp OPTIONS -fexceptions -O2)
  ```

### Fixed

- **A packaged install could not compile the example its own post-install
  message recommends.** `axl-cc`'s host-path check grepped the `-M` output for
  `^/usr/` without excluding the translation unit itself, and
  `build-packages.sh` stages the examples to `/usr/share/doc/axl-sdk/examples/`
  — so a source that merely *lived* under `/usr` was reported as the host
  header it had supposedly opened, naming itself in the error. Every packaged
  install failed on the first command the package tells the user to run.
- **`time()` was declared in a shape no genuine `<time.h>` accepts.** It was
  defined as `time(long long *)`, matching only the retired `compat` shim;
  newlib declares `time_t time(time_t *)` with `time_t` as `long`, so any real
  header rejected it outright. The widths already agreed — only the spelling
  was wrong.
- **`sdefl` / `sinfl` referenced an `assert()` nothing resolves.** The 15
  assertions had been dead for the file's whole life because `compat`'s
  `assert.h` defined `assert` as `((void)0)`; against a real `<assert.h>` they
  become `__assert_func` references. `NDEBUG` keeps them dead, preserving
  today's behaviour exactly — switching assertions *on* in a shipped
  compression path is a separate decision, since a firing assert in firmware is
  a panic rather than a message.
- **Three Doxygen errors that failed the v3.2.0 Docs run.**

### Build

Contributor-facing; none of this changes a consumer's build.

- **An `AXL_TLS=1` build gets its own output tree** (`out/native-<arch>-tls`).
  `AXL_TLS` is in the build-state signature, so toggling it wipes the objects,
  both archives and every `.efi` under the prefix — and the toggle is constant
  in practice, since `test-axl.sh` builds TLS-off while `run-integration.sh`
  exports `AXL_TLS=1`. Sharing one prefix rebuilt ~300 objects on every
  alternation and made running the two concurrently corrupt both.

  **Ask `scripts/build-prefix.sh` for the path rather than composing it.** A
  hand-written `out/native-$arch` is the rule frozen at one input, and PREFIX
  is now a function of three. `common-test.sh` offers memoized
  `test_build_prefix` / `test_build_dir` wrappers; the script exists as a
  script because 51 of the callers source nothing at all.
- **`clang-tidy` skips translation units that cannot have changed**, keyed on
  the TU and every header in its `.d` list by content, plus a salt covering
  the tidy version, `.clang-tidy`, the check set and the whole compile
  database. `scripts/lint.sh` 71s to 32s warm. `LINT_NO_CACHE=1` forces a full
  run, and a TU with no dependency record is always linted — unknown means
  unsafe. Nothing is recorded unless the batch passed.
- **`scripts/build-docs.sh` builds HTML and man concurrently** and gives Sphinx
  the cores: 115s to 39s cold, 8s warm. `-W` still fails the build under `-j`,
  which was verified rather than assumed.
- **`cut-release.sh` refuses to date a `### Breaking` section into a non-major
  bump** (`scripts/check-release-semver.sh`, `--allow-breaking` to override).
  It reads only the section being dated, so it does not fire on every past
  release. This is the check that made the present release a major.

### Documentation

- **`axl_pci_get_class_code` does not precheck function presence — the header
  now says so.** It is the only one of the three standard-header accessors
  without that precheck: an absent function's config space reads all-ones, so
  it returns `AXL_OK` with `0xFFFFFF`, which looks like an answer. The
  sentinel is 24 bits and **not** `0xFFFFFFFF`, and `0xFFFFFF` is also a
  legitimate reading for a present but class-less function — so it means "no
  usable class", not "nothing there". Behaviour is unchanged and the asymmetry
  is pinned by test; making it consistent is an API change that wants
  coordinating with a consumer bump.

### Legal

- **The SDK now distributes GPL binaries**, so the corresponding source for
  all three toolchain components is attached to the same release, per GPLv3
  6(d). The recipe is in git, builds unmodified upstream sources with no
  patches, and the release notes carry a three-year written offer. **A
  consumer's own compiled output is unaffected** — that is the GCC Runtime
  Library Exception.

## 3.2.3 — 2026-08-14

### Changed

- **The library stops warning about what it already returns.** 213 of 358
  `axl_warning` calls under `src/` sat immediately before a `return AXL_ERR`
  / `NULL` / `-1` / `false` / `AXL_NOT_FOUND`, telling the caller a second
  time something the status already said — and asserting a severity only the
  caller has the context to judge. They are now `axl_debug`, still visible
  under `-v`. The census moves from 138/358/1/169 (error/warning/info/debug)
  to 138/145/1/382: warnings are now rare enough to mean something.

  Nothing was swept blind. A warning stays when the caller **cannot** see the
  event in the return value, and those were left alone: 53 in `void` helpers,
  ~67 where the block carries on so the eventual return does not describe the
  warned event (a skipped config field, a clamped worker count, a torn-down
  connection on a socket that keeps accepting), and the rest judged by hand.

  **Fifteen were restored on review**, in three groups.

  *The caller never finds out.* "The block returns a failure" is not the same
  as "someone learns of it": a status can be checked one frame up and
  discarded the frame above that. `axl_attempt_begin()`'s callers all drop its
  `bool` — including the idiom its own header documents — so a breadcrumb that
  failed to persist takes next-boot driver quarantine with it, silently.
  `webdav`'s `ensure_headers()` is checked by an `insert_header()` returning
  `void`, so a response ships successfully minus `DAV` / `Allow` /
  `Content-Range`. Same shape in `axl-console-device.c` (a refused pointer
  eviction) and `axl-9p-server.c` (a server bug that reaps a live connection
  while the listener keeps accepting).

  *The status is not merely unheard but wrong.* A 9P cross-directory rename
  that copied and then failed to unlink returns `AXL_ERR` — "the rename
  failed" — when the file now exists at **both** paths. And the descriptor
  builders in `axl-net-opts.c` / `axl-config.c` return a `size_t` count where
  `0` is equally the legitimate "nothing requested", so an under-sized array
  is indistinguishable from an empty one and a tool silently ships with no
  `--nic` / `--port` options.

  *The level was a documented promise.* `axl-cpu.h` and
  `axl-console-device.h` state in prose that these paths warn — the first so a
  consumer reads it as "monitoring unavailable on this firmware" rather than
  going silently un-monitored. A documented level is part of the public
  contract, so a checkable return does not make it a duplicate.

- **`make check-log-levels` now gates warnings too.** It flags an
  `axl_warning` whose block then returns a failure, and takes the existing
  `/* log-level: */` marker as the opt-out. Requiring a marker on every
  legitimate warning would have meant ~129 of them and taught authors to
  paste one unread; gating the provable duplicate does not.

  Seventeen calls carry the marker: the fifteen restored above, plus
  `axl-service.c` reporting a service that declined to start — the framework
  carries on, so the run continues with it simply absent and nothing returns
  "one was supposed to be here" — and `axl-http-ws.c` reporting an oversized
  frame **dropped** on a connection that stays up, which is silent data loss
  the peer cannot see. Tests assert some of these, but that follows from them
  mattering and is not the reason for the level.

  **The gate's own failure-sentinel list was wrong** and is fixed here: it
  counted a bare `return 0` and every `EFI_*` including `EFI_SUCCESS` as an
  error return, so it flagged warnings on **success** paths — the inverse of
  the rule, and the reason several of the restorations above had been demoted
  in the first place. `AXL_OK` is `0`, so a bare `0` is usually success and is
  no longer treated as a sentinel at all. The gate now errs toward missing a
  duplicate rather than toward flagging a success path: an unflagged duplicate
  is noise, a wrongly-flagged success path is lost signal.

## 3.2.2 — 2026-08-14

### Fixed

- **`axl_info` no longer announces success.** 3.2.1 demoted the eight sites a
  consumer had *observed*. It adopted that release, deleted its domain-pinning
  workaround, re-measured a healthy run at `AXL_LOG_INFO` — and still saw six
  lines:

  ```
  6x  [INFO]  ipmi: SMBIOS Type 38: KCS @ 0xca2/0xca3 (modifier=0x01)
  ```

  That is a *discovery success*. The list had been assembled from output rather
  than from a census, so it could only ever contain what someone had already
  watched scroll past. `src/ipmi/axl-ipmi.c` even contradicted itself inside one
  function, exactly as the backends had: `:331` was already `axl_debug` for the
  equivalent step ("Type 38 absent; trying default KCS") while `:244`, `:257`
  and `:275` were `axl_info`.

  This release censuses instead. All 42 `axl_info` calls under `src/` were
  classified; **41 are now `axl_debug`** — every "transport ready",
  "installed", "listening", "network ready", "loaded", "AP workers running",
  "no IP4Config2", "certificate loaded". A caller learns each of those from a
  non-NULL handle or an `AXL_OK`.

  **This matters more on real hardware than in emulation.** The consumer's QEMU
  gates only reach the KCS path; on a PowerEdge it is `ipmi-dell.c` or
  `ipmi-edkii.c` that fires, and on ARM64 Grace it is `ipmi-ssif.c` — the
  shipped SSIF path. None of those are reachable by any downstream test, so
  they are fixed here despite nobody having reported them.

- **One `axl_info` survives, deliberately.** `axl_mem_dump_leaks()` returns
  `void` and exists *to* report: the line is its return value, not commentary
  on an operation that already returned a status. The QEMU harness's leak gate
  greps for that exact string to prove a binary reported at all, so demoting it
  would not have quietened the tree — it would have blinded the gate. Verified
  by sabotage: demoting it fails the whole run.

### Added

- **`make check-log-levels`** — every `axl_info` under `src/` must carry a
  `/* log-level: <why> */` marker. The rule had been written down twice and
  broken twice; a keyword scan for `ready|installed|listening` would pass the
  next phrasing nobody thought of, so INFO is now a level you opt into and
  defend. Wired into `LINT_GATES`, so `verify.sh` runs it.

- **The rule itself, in `docs/AXL-Coding-Style.md`** ("Log Levels in Library
  Code"). The style guide said where to put `AXL_LOG_DOMAIN` and never said
  when to use which level, which is how one event acquired two verdicts. It
  records the discriminator — *can the caller observe this any other way?* —
  the `void`-helper exception that keeps four `axl-driver.c` warnings, and the
  distinction between reporting and announcing.

- **`run-qemu.sh --setvar NAME=VALUE`** — `set`s a shell variable before the
  app runs. Two integration suites asserted on library INFO lines as a proxy
  for "the operation happened" (`console device installed/uninstalled`,
  `reload reclaimed old image`), so quietening the library broke them. They now
  pass `--setvar AXL_LOG_LEVEL=debug` (or `set` it in their own startup script)
  and assert on the same lines at debug — the library is quiet by default and
  the run that wants detail asks for it, which is the right way round. No
  assertion was weakened to accommodate the change.

## 3.2.1 — 2026-08-14

### Fixed

- **The library announced at `warning`/`info` what it had already reported to
  its caller through the return value.** A consumer that moved its default
  level to `AXL_LOG_INFO` — under the ordinary rule that a real failure should
  be visible without `-v`, and nothing should be logged on the green path —
  saw nine AXL lines on a fully passing 209-assertion run. Its only recourse
  was to pin AXL's domains to `ERROR` from the outside, which a consumer
  should never have to do.

  Eight sites drop to `debug`. Only the caller knows whether a missing file is
  a fault or an expected probe, and the status it is already checking says the
  same thing the log line did:

  | Site | Was |
  |---|---|
  | `axl_file_get_contents` open failure (`src/fs/axl-fs.c`) | `warning` |
  | `axl_file_set_contents` open failure (`src/fs/axl-fs.c`) | `warning` |
  | `axl_fopen` open failure (`src/stream/axl-stream-file.c`) | `warning` |
  | `axl_driver_load` read failure (`src/util/axl-driver.c`) | `warning` |
  | "No IPMI transport available" (`src/ipmi/axl-ipmi.c`) | `warning` |
  | "IPMI KCS transport ready" (`src/ipmi/axl-ipmi-kcs.c`) | `info` |
  | "driver ensure: loaded …" (`src/util/axl-driver.c`) | `info` |
  | "loaded driver: …" (`src/util/axl-driver.c`) | `info` |

  The last three are success lines: a machine with no BMC is a configuration,
  not a fault, and a driver that loaded is the outcome the caller asked for.
  The two `driver` ones cost a line per driver on a healthy boot for any
  consumer at INFO that loads through those paths.

  The split verdict was already visible inside the library: `"open failed"`
  was `debug` in all three backends and `warning` in the two wrappers one
  layer above them, and `axl-driver.c` contradicted itself inside a single
  function — a `LoadImage` failure at `debug`, the read failure ten lines
  later at `warning`.

  **No API or ABI change**, and nothing is lost: every demoted line is still
  there at `-v`. Warnings that are a `void`-returning helper's *only* channel
  are deliberately untouched — four in `axl-driver.c`'s image-identity path
  stay at `warning`, because the caller has no return value to inspect.

## 3.2.0 — 2026-08-12

### Breaking

- **Every public callback typedef is now `noexcept` in C++.** 171 of them
  across the public headers carry `AXL_CB_NOEXCEPT`, which expands to
  `noexcept` in C++ and to nothing in C. **C consumers are unaffected.** A C++
  consumer passing a callback must add `noexcept` to its definition:

  ```cpp
  // before
  static void on_frame(void *user, uint64_t ms) { ... }
  // after
  static void on_frame(void *user, uint64_t ms) noexcept { ... }
  ```

  Inline lambdas need it too, and in practice that is the commoner idiom:

  ```cpp
  auto exit_cb = [](void *data) noexcept -> bool { ... };
  ```

  Since C++17 `noexcept` is part of a function's type, so a throwing callback
  no longer converts and the compiler reports it at the call site.

  **Scale, from migrating a real consumer:** the AGT toolkit (206 C++ files)
  needed `noexcept` on 45 files -- free functions, static member trampolines,
  two `AxlConsoleOps`/`AxlArgsNode` tables, and 18 inline lambdas. Mechanical,
  but not one-line: build with `make -k` to collect every site at once rather
  than one compile at a time.

  **Why:** AXL invokes consumer callbacks from its own C frames, and those
  frames carry no landing pads, so an exception unwinding through them runs
  **no cleanup at all** — measured, a leaked `RaiseTPL` climbed 0 -> 16, and
  returning to the shell above `TPL_APPLICATION` wedges the machine at every
  raised level, silently on x64. That is a hung box rather than a bad exit
  code, which is why this is a compile error instead of a convention.

  **If you want to throw**, catch at your own boundary and return a status —
  measured clean (TPL restored, error propagated, nothing unwound through a
  libaxl frame). This is the same trampoline pattern glibmm uses for GTK
  signal handlers, and for the same reason: GLib is likewise built without
  `-fexceptions` (verified: `libglib-2.0` has `.eh_frame` but no
  `.gcc_except_table`), so its `g_autoptr` cleanups would not run either.
  glibmm hides the trampoline in generated code; AXL has no generated wrapper
  layer, so the boundary is enforced by the type system instead.

  See `docs/AXL-Cxx-Design.md` §6b.

- **Applications can no longer include `<uefi/...>`.** The generated UEFI
  headers now refuse to compile unless `AXL_ALLOW_UEFI` is defined, which
  makes "the public API is EFI-free" a property of the build rather than of
  discipline. Previously `uefi/` shipped inside the SDK include directory and
  `axl-cc` put that on `-isystem`, so any application could reach the whole
  EDK2 surface by typing an `#include`.

  Nothing changes for drivers: `axl-cc --type driver` and `--type runtime`
  (CMake `axl_add_driver`) grant it automatically, because producing or
  interposing on a protocol means implementing that protocol's own types.

  An application that genuinely needs raw firmware access opts in explicitly:

  ```sh
  axl-cc --allow-uefi myapp.c -o myapp.efi
  ```
  ```cmake
  axl_add_app(myapp myapp.c ALLOW_UEFI)
  ```

  The intent is that the opt-in is visible on the build line instead of buried
  in a source file. Prefer an `axl_*` API; a gap worth an escape hatch is worth
  reporting.

- **`axl_json_parse` and `axl_json_load_file` take the dialect as a
  parameter**, and the `_flags` twins beside them are gone:

  ```c
  bool axl_json_parse(const char *json, size_t len,
                      AxlJsonFlags flags, AxlJsonReader *r);
  bool axl_json_load_file(const char *path, AxlJsonFlags flags,
                          AxlJsonReader *r, void **out_buf, size_t *out_len);
  ```

  The flags word sits before the out-param, matching
  `axl_json_parse_source()` and `axl_json_scanner_init()`.

  **Migrating is not "add a `0`".** `AXL_JSON_STRICT` *is* `0`, but the old
  no-flags entry points deliberately defaulted to **`AXL_JSON_RELAXED`** —
  so inserting a zero compiles clean and silently switches the call from
  the JSON5 superset to RFC 8259, changing which documents parse *and*
  which ill-formed bytes are repaired (RELAXED names `AXL_JSON_UTF8_RAW`;
  STRICT does not). Existing `axl_json_parse(doc, len, &r)` becomes
  `axl_json_parse(doc, len, AXL_JSON_RELAXED, &r)` to preserve behaviour
  exactly. An existing `axl_json_parse_flags(doc, len, f, &r)` is a pure
  rename.

  The arity change is the migration mechanism: every call site is a compile
  error until it states the dialect it had been getting.

- **Renamed**, with no behavioural change:
  `axl_json_indent_flags` → **`axl_json_indent`**,
  `axl_json_depth_flags` → **`axl_json_depth`**,
  `axl_json_type_of` → **`axl_json_get_type`**.

- **Removed `axl_json_root_array_begin`** — use
  `axl_json_value_array_begin(r, iter)`, which is the same call under a name
  that does not lie. Both read the reader's own value, and a sub-reader
  handed back by `axl_json_array_next()` has no "root", which is exactly
  where the old name got used.

- **Removed `axl_json_extract_string`** — use `axl_json_parse` +
  `axl_json_get_string`, which is what it did.

- **Removed the container-scoped writer overrides**
  `axl_json_obj_begin_flags` / `axl_json_arr_begin_flags`, and the
  `AXL_JSON_SCOPED_MASK` that described what they accepted.
  `axl_json_obj_begin(w)` / `axl_json_arr_begin(w)` are unchanged and still
  take one argument. There is no replacement and none is planned; see
  `docs/AXL-JSON-Design.md` decision 41 for why a merged
  `axl_json_obj_begin(w, flags)` cannot work (the override *replaced*
  per-value formatting, so `0` was a meaningful value and cannot also mean
  "no override").

- **`AxlJsonWriter` shrinks by ~2 KB** and its layout changes. The
  `saved_flags[AXL_JSON_WRITER_MAX_DEPTH]` array existed only to restore a
  scoped override, so it went with the feature. The struct is caller-placed,
  usually on the stack, and this is a firmware SDK — recompile consumers.

### Added

**C++ is a first-class surface, and the SDK links no `libstdc++.a`.**

- `axl::cout` / `axl::cin` / `axl::cerr`, and `axl::string` — standalone with
  SSO, not a skin over another string.
- **The standard containers run under UEFI.** `axl-c++ --hosted` makes
  `std::vector` / `string` / `map` / `unordered_map`, `std::list` and
  `std::shared_ptr` work on both arches. The advice that came out of measuring
  it: do not write containers, use these.
- `libaxl-cxx.a` supplies what the toolchain's libstdc++ needs from us —
  every `operator new` / `delete` form (nothrow and aligned included), the five
  `std::__throw_*`, `ceil`, and AXL's own `_Prime_rehash_policy`. Eleven
  functions were the whole gap.
- **Exceptions work on both arches**, with LLVM libunwind vendored and built
  AVX-free, and RTTI enabled. The answer turned out to be the toolchain:
  `scripts/install-toolchain` builds an `x86_64-elf` bare-metal compiler so x64
  matches aa64.
- `axl-c++` ships in the packages unconditionally — it is a dependency-free
  `exec axl-cc -x c++` wrapper, and without `libaxl-cxx.a` it names the install
  step that is missing rather than failing obscurely.

**JSON: one engine, four faces** (the redesign, P1–P15 — see
`docs/AXL-JSON-Design.md`).

- **One 64-bit `AxlJsonFlags` space** shared by reader and writer, with each
  JSON5 sub-flag honoured individually rather than as a bundle.
- **One parser for every dialect** — jsmn is gone, and a conformance gate keeps
  the single engine honest.
- **A pull scanner** (`axl_json_scanner_*`) over the same grammar, scanning
  from a source through a refill window, so a document larger than memory is a
  loop rather than a special case.
- **Source and sink**: eight I/O entry points built from two vtables.
- **Structured parse errors** — code and position, plus
  `axl_json_error_format()` to render them.
- Reader: `REJECT_DUPLICATES`; `UTF8_STRICT` / `UTF8_REPAIR` / `UTF8_RAW`;
  NaN/Infinity; a lossless way to read any number; `axl_json_get_double`;
  object iteration that makes a discovered key usable; the string decoder is
  public.
- Writer: `COMPACT`, `ESCAPE_SLASH`, `EMBED`, `SORT_KEYS` (ordered by the
  DECODED key), `ENSURE_ASCII` with surrogate pairs; the depth cap moves 32 →
  256; every writer path guarantees well-formed UTF-8 out.
- `axl_http_response_get_json()` — the strict-by-default response parse
  (network JSON is strict in both directions; decision 40).

**Streams take consumer-supplied backends.** `axl_stream_open_custom()` plus
the `axl_stream_ctx()` accessor complete the contract, and the built-in
backends are built through the same public constructor rather than beside it.

**Numbers and strings, correctly rounded.** `axl_str_to_double` /
`axl_str_to_float` (Clinger fast path with an exact decimal fallback),
`axl_double_to_str`, `axl_u64_to_str` / `axl_s64_to_str`, `%f` / `%e` / `%g` in
`axl_sscanf`, `axl_utf8_encode` to complete the codepoint pair, and the IEEE
nan/inf predicate surface in AxlMath.

**Elsewhere**

- AxlArray moves closer to GArray: `sized_new`, `steal`, element destructors.
- RTC wake alarm, and the raw firmware memory map.
- Unscoped UEFI variable inspection, and nvstore gets its walk back.
- A serial log sink, on one shared line builder; serial `open` is now
  EXCLUSIVE and a port answers for its own handle.
- Opacity inherits down the surface tree (gfx E11).

### Changed

- **AxlTcp queues outbound sends, and never refuses one for capacity.**
  `axl_tcp_send_async` used to reject a second send while one was in flight, so
  every caller had to invent its own serialisation — three did, and the four
  submit sites that instead read the refusal as fatal reset healthy connections
  under load. It now accepts the send and transmits it when its turn comes,
  FIFO. `AXL_BUSY` is gone from its return set: `AXL_OK` means accepted
  (submitted or queued, and its callback will fire exactly once), `AXL_ERR`
  means rejected outright (closed socket, bad argument, allocation failure) and
  no callback follows. A transport that refuses the bytes now reports that the
  same way a transport that drops them does — through the callback. Ported from
  EDK2's socket layer; see `docs/AXL-Tcp-Queue-Design.md`.

- **A send callback is deferred to the event loop, never called inline.** It
  does not run inside `axl_tcp_send_async`, nor inside another send's
  completion — it is queued for the loop's next iteration, which is how EDK2
  signals its own tokens (`gBS->SignalEvent`). So a callback may do whatever it
  likes to the socket, `axl_tcp_close` included, without tripping over a
  transport operation still in progress underneath it. Transmission is not
  delayed: the next queued send goes to the firmware immediately, and only the
  notification waits for the tick.

- **`axl_tcp_close` retires every pending send** — the one on the wire and
  every one queued behind it — firing each callback with `AXL_CANCELLED` before
  it returns, so an accepted send always gets exactly one callback and a
  borrowed buffer is always released. Closing an already-closed socket is a
  no-op, and sends or receives started on a closed socket are refused rather
  than armed against firmware state that is already released.

- **`axl_tcp_send` (the synchronous wrapper) declines to queue.** Behind
  another caller's send it returns `AXL_ERR` immediately instead of waiting its
  turn: a sync call's contract is "finished when I return", and it cannot
  honour that behind a send whose progress a different loop drives. Use
  `axl_tcp_send_async` when a socket has more than one writer.

- The blend path resolves its SIMD tier once per blend rather than once per
  scanline, and the SIMD dispatch check is memoised while the BSP is provably
  alone.

- `AxlHashTable` indexes by mask instead of a runtime modulo.

- The tree builds as `-std=gnu2x` / C++23 — the newest standards the cross
  compiler accepts (`gnu23` is the same language mode under a spelling gcc 13
  rejects).

- `axl_json_reader_error()`, `axl_json_source_init_mem()` and
  `axl_json_parse_source()` docstrings now reference `axl_json_parse()`
  where they referenced the removed twin. No behaviour change.

### Fixed

- **~1 request in 3 was dropped under concurrent TLS handshakes.** A server
  that had its own handshake flight still in flight refused the response send,
  and four submit sites in `axl-http-response.c` read that retryable status as
  fatal and reset a healthy connection. The client saw `curl` error 56.
  Measured at ~50% failure of a 24-connection gate; 0 of 6 runs after the fix.
- **A WebSocket frame's TLS ciphertext leaked on every teardown-mid-send.**
  `axl_tcp_close` cancelled the transport token without firing the callback
  that frees the encrypted copy, and this layer keeps exactly one frame in
  flight, so a TLS frame at teardown was always the one that leaked.
- `axl_file_delete()` CREATED the path it was asked to remove, when that path
  did not exist.
- **No C++ global constructor had ever run.** Nothing references an
  `.init_array` entry, so `--gc-sections` collected the section — silently, for
  as long as the C++ layer existed. The linker scripts `KEEP()` it now, and a
  ctor fixture in the suite fails if that regresses.
- A latent AArch64 relocation-table split (`DT_RELA` across two sections, which
  the crt0 walked past the end of); `-frtti` was the first workload to trigger
  it. Gated by `make check-reloc-coverage`.
- JSON string accessors did not decode `\uXXXX` — shipped corruption. Also
  fixed: JSON5 `\0` / `\x00` smuggling an interior NUL, `\xNN` treated as a raw
  byte rather than ES5's code unit, a `\<CR><LF>` line continuation counted as
  two terminators, truncation leaving half a UTF-8 sequence, and every
  non-ASCII byte dropped on platforms where `char` is signed.
- `axl_dtoa` read past `kPow10`; `axl_sscanf`'s field-width accumulator could
  overflow.
- Leaks: `axl_getenv` treated an owned string as borrowed, `AXL_LOG_LEVEL` was
  never freed, `axl_stream_init` published statics it did not reset, two
  wrapper sources were left open, and a JOSE test discarded an owned key.
- The RTC was re-entered from a notify function; an ordinary serial
  double-close is harmless now.
- Four AP worker-pool defects, against real MP Services semantics rather than
  assumed ones.
- `axl_tls` collapsed a retryable send refusal into a fatal handshake error.

- **`sdk/examples/memfs.c` did not compile.** It still named
  `AxlFsProviderInfo`, a type renamed to `AxlFsEntry` some time ago; the
  example was reachable by no build rule and no test, so nothing noticed.
  It also left `AxlFsEntry.alloc_size` uninitialised, which the fix closes
  by zeroing the whole versioned struct the way the in-tree providers do.
- **`make check-tautology` wiped the build tree.** It was missing from the
  Makefile's `NONCLEAN_GOALS`, so running it after an `AXL_TLS=1` build read
  `TLS_STATE=off`, saw a toggle, and deleted `$(BUILDDIR)/*.o` plus
  `libaxl.a`. In `verify.sh` that make job runs *concurrently* with both
  arch builds, so it deleted objects out from under them mid-build.

### Build

- **A teardown memory leak now fails the QEMU run.** `test_check_leaks` greps
  every test binary's serial log for the leak report and requires each binary
  to print a verdict at all — a gate that cannot see is worse than none. It
  found three library leaks on the day it landed.
- **`scripts/sabotage.sh`** — snapshot, apply, run, restore, and verify the
  file is byte-identical again. Restoring by hand had produced two wrong
  answers in this tree: a `sed -i.bak` restore gives the source the backup's
  older mtime so `make` skips the rebuild, and a sed that matches nothing
  leaves the suite green in a way that reads as "no test covers this".
- **New gates**, each catching something that had already happened:
  `check-dep-tracking` (`CXXFLAGS` lacked `-MD -MP` for the whole life of the
  C++ layer, so a header edit rebuilt nothing), `check-no-avx`,
  `check-flag-parity`, `check-reloc-coverage`, `check-bss-clear`,
  `check-cxx-entry`, `check-json-dialect`, `check-uefi-scope`, `check-nul`,
  `check-test-registered`.
- **The rebuild signature covers flags AND the compiler**, not just the
  `AXL_TLS` toggle. Editing `CFLAGS_BASE` used to rebuild nothing, which
  produced four wrong readings while the stack protector was added; naming a
  different `CXX` used to reuse host-g++ objects, so a suite run "with the
  bare-metal toolchain" silently measured the host one.
- The stack protector is ON (`-fstack-protector-strong
  -mstack-protector-guard=global`, the second half load-bearing on x64), with
  `test-stack-guard-qemu.sh` failing if it silently stops applying.
- `scripts/lint.sh` runs clang `-Wall -Wextra` over every TU (12 warnings gcc
  never emitted, one of them a real `-Wformat` defect), clang-tidy over `src/`,
  and `bugprone-*` over `test/unit/` and `tools/`.
- `scripts/verify.sh` runs the whole gate set concurrently and prints one
  table; the lint-gate list has one definition (`LINT_GATES`) instead of two
  that drifted.
- `run-qemu.sh` types when the GUEST is ready rather than when a wall clock
  says so, gates capture on the guest too, and no longer leaks its state dir or
  its guest on `--background`.
- CI repairs: `-std=gnu2x` (gcc 13 rejects `gnu23`), `safe.directory` for the
  container lint job over a uid-1001 checkout, a wall-clock budget of the
  runner's own, and `install.sh --cpp` requiring a toolchain only for the arch
  being built — the integration job had never passed that step.

- **New gate `make check-examples`** — compiles every `sdk/examples/*.c`
  and `*.cpp` against the current public headers. 20 of the 51 examples were
  reachable by no build rule and no test, yet
  `scripts/build-packages.sh` copies them verbatim into the `.deb` and
  `.rpm`, so the first person to compile one was a consumer. Compile-only
  (~2.5 s); the link and runtime stay covered by the Makefile rules and
  `test/integration/test-axl-cc-*.sh`. Fails if it finds fewer than 20
  sources, so a broken glob cannot report clean forever.
- **The lint-gate list has one definition.** `LINT_GATES` in the Makefile is
  the source of truth; `verify.sh` reads it back via
  `make -s print-lint-gates` instead of keeping a second copy. The two had
  drifted, which is how `check-tautology` came to be a build-wiping gate,
  and `check-cxx-entry` came to be a gate `verify.sh` never ran. Both are
  fixed by construction, and `verify.sh` now refuses to run if the list
  comes back near-empty.

## 3.1.0 — 2026-07-27

### Added

- **`axl_gfx_buffer_fill_rect`** (`<axl/axl-gfx-surface.h>`) — a raw,
  non-compositing rect fill on an off-screen buffer. Every *drawing*
  primitive composites source-over onto a destination treated as opaque,
  forcing the result's alpha to `0xFF`, so `axl_gfx_fill_rect` cannot lay
  down a **translucent** value — a see-through veil written through it stops
  being see-through. The only raw writer, `axl_gfx_buffer_clear`, is
  whole-buffer. Consumers were hand-rolling a row loop over
  `axl_gfx_buffer_pixels`. Like the rest of the `axl_gfx_buffer_*` family it
  honors **no ambient graphics state** (not the clip stack, not the blend
  mode, not the gamma flag) and behaves the same whether or not the buffer is
  the current draw target; intersect with `axl_gfx_get_clip` yourself if you
  want clipping. `axl_gfx_buffer_clear` is now its full-extent case.
- **`AxlServiceDeploy.embedded_only`** + **`axl_driver_ensure_embedded_only`**
  — load the embedded driver blob directly, skipping the disk search. The
  embedded-side mirror of `axl_driver_ensure_from_path`, for a service that
  ships its driver in-image and must not bind a stale copy found on disk.
- **`run-qemu.sh --no-gpu`** (alias `--headless`) — start the guest with no
  graphics adapter, so the firmware exposes no GOP and `axl_gfx_available()`
  is false. A logic-only test then renders nothing at all, which is the fix
  for a compute-bound test binary tripping the CPU gate by way of an
  incidental full-screen render.
- **`run-qemu.sh --workload idle|compute` + `--max-duration SECS`** — declare
  the SHAPE of a run so the right gate applies. On a 1-vCPU KVM guest topping
  out ~1.05 cores, a compute-bound binary holds the CPU threshold from boot to
  exit, so the spike sampler is really measuring run *length* while reporting
  a spike. `compute` turns the sustain check off and **requires** a wall-clock
  budget instead — it can never mean "no gate" — failing with its own exit
  code (9) and a message that says duration.

### Changed

- **A full-screen backdrop blur is ~3.7x faster** (1280x800, radius 12:
  20.9 ms -> 5.6 ms, x64 under KVM). Three bit-exact changes, all validated
  against the independent tent oracle in `gfx-simd-selftest.c`: the per-pixel
  round-and-divide was **four int64 divisions per output pixel** — `div =
  (radius+1)²` is a runtime value the compiler cannot strength-reduce, and it
  was ~60% of the blur — now an exact Granlund-Montgomery multiply-shift
  reciprocal; the second axis pass no longer strides down columns (one useful
  pixel per cache line) but runs as a tiled transpose plus another unit-stride
  row pass; and the row pass is SIMD-dispatched (SSE4.1 / NEON) over the four
  BGRA channels. Note for anyone extending it: a running sum is *serial* along
  the pass axis, so neighbouring pixels cannot be vectorised and AVX2 buys
  nothing without restructuring to run several rows in lockstep.
- **`axl_gfx_buffer_blur` is radius-independent** — O(w*h) per pass instead of
  O(w*h*r), by factoring the tent kernel into two running-sum box passes. The
  intermediate is carried at full precision, so the output is byte-identical
  to the previous kernel. A large-radius veil now costs the same per pixel as
  a small one.
- **A change under a backdrop-blur veil re-blurs only its blur halo, not the
  whole veil** (compositor E10). A blur is a bounded neighbourhood read: a
  backdrop change moves the frost only within `radius`, and computing that
  exactly needs raw backdrop only within `2*radius`. The present recomposites
  that halo, writes back only the part the blur got exact, and restores the
  collateral it painted over but did not change — so the frame is
  byte-identical to a full re-blur. Measured: a 12x18 caret under a
  full-screen 1280x800 veil went from **31.6 ms to 0.07 ms per present**. The
  plan is declined, falling back to the whole-veil repaint, wherever it cannot
  be proven equivalent: veils overlapping each other, a veil whose blit is
  split by an opaque surface in front of it, more than 8 veils, an
  OOM-degraded region, or any allocation failure.

  > **Consumer note:** an opaque surface stacked in front of a veil (a modal
  > dialog's card) splits the veil's blit and declines the fast path. Leaving
  > that card non-opaque is measured at 116 µs/present versus 15614 µs with
  > `axl_surface_set_opaque(true)`. The cost of doing so is one extra clipped
  > blit of an already-composited surface.

### Fixed

- **A driver whose `DriverEntry` returned an error corrupted the DXE pool and
  hung the machine** — a silent 100%-CPU spin on RELEASE, an `ASSERT
  [DxeCore] Pool.c` on DEBUG. For a buffer-loaded image AXL synthesizes a
  device path and tracks it in a private per-handle record; EDK2's
  `CoreStartImage` auto-unloads an image whose entry point failed, freeing
  `Image->Info.FilePath` — the same block — so cleanup freed it a second time.
  Cleanup is now liveness-aware: it probes `EFI_LOADED_IMAGE_PROTOCOL`, which
  the firmware's auto-unload reliably uninstalls, and skips only the block the
  firmware already freed (it does **not** free the synthesized device path,
  which the firmware leaves alone — skipping that would leak it and orphan the
  handle on every failed start).
- **`axl_driver_unload` no longer reports success for a handle that is not an
  image.** "No `LOADED_IMAGE` on this handle" is ambiguous — it means both
  "the firmware already auto-unloaded it" and "this was never an image" — and
  returning `AXL_OK` for the second claims an unload that never happened. The
  two are now distinguished by status: a destroyed handle answers
  `EFI_INVALID_PARAMETER` (nothing to do), a live non-image handle answers
  `EFI_UNSUPPORTED` (let `UnloadImage` run and surface the real failure).

### Build

- **Each `BUILD` gets its own output tree.** Objects are flag-dependent and
  make cannot tell that a `.o` was compiled with different `CFLAGS` — the
  cache key is the `.c` timestamp alone — so a `BUILD=RELEASE` compile left
  objects newer than their sources and the next default `make` reused them
  with the wrong flags. The symptom was a *phantom* test failure (`debug:
  alloc fill 0xDA`, a DEBUG-only poison test running against a RELEASE
  library) that `make tests` could not clear; only `make clean` did. `DEBUG`
  keeps the historical `out/native-<arch>`, so nothing that names it changes;
  anything else gets `out/native-<arch>-<build>` and the two coexist. New:
  `make print-prefix` reports a configuration's directory (so callers stop
  hardcoding it) and `make clean-all` wipes every tree.
- **CI no longer re-runs on a release tag** — it was validated on `main`
  before the cut, so the tag re-ran an identical ~38-minute matrix for an
  identical result. Release tags run the publish workflow (and Docs on a
  major); dispatch CI by hand on `main` before tagging.
- Internal dogfooding gate: `axl_malloc` is the default allocator throughout
  the library, and the remaining raw firmware-pool calls carry an explicit
  `axl-pool-direct` marker so new ones cannot slip in unnoticed.

## 3.0.0 — 2026-07-25

> **Consumers must fully REBUILD against this release, not relink.** Two of
> the changes below are invisible to the linker. A translation unit still
> compiled against the old `int _axl_service_driver_init(...)` prototype
> keeps truncating the firmware status with no diagnostic — the symbol name
> is unchanged, so the link succeeds and the S0 bug survives in that object
> file. Likewise, a TU compiled against the old `AxlServiceDeploy` allocates
> a struct one pointer short, so the new library reads `driver_path` past
> its end. Delete stale objects (and any staged copy of the SDK headers)
> before rebuilding.

### Added

- **`AxlConsoleVtEnc`** (`<axl/axl-console-vt-enc.h>`) — the ops→VT
  encoder, lifted out of `axl-console-mirror` and made public. It is the
  **remote** counterpart to `axl_console_term_ops` (the local, cell-grid
  consumer): bind it to any producer and get the UTF-8 + ANSI/VT byte
  stream an xterm-class terminal wants, plus
  `axl_console_vt_enc_snapshot` for late-join repaint. Previously this
  code was private to the mirror, which hard-wires it to the **tap**
  producer — so a take-over console (`axl_console_device_install`) had
  no supported path to a remote terminal at all, the only public
  `AxlConsoleOps` consumer being `axl-console-term`, which rasterizes
  rather than serializes. `AxlConsoleMirror` is now literally tap +
  encoder; its emitted bytes are unchanged (the op bodies were moved
  verbatim and the existing mirror tests are the byte-identity net).
- **`axl_console_device_get_size`** — read the device's resolved geometry,
  mirroring `axl_console_tap_get_size`. Needed by a `passthrough_local`
  consumer in particular: passthrough forces geometry to physical, so the
  resolved size is not something the caller passed in, and a consumer
  that assumed 80x25 would size its screen model wrong.
- **`AxlConsoleTee`** (`<axl/axl-console-tee.h>`) — fan one producer's
  `AxlConsoleOps` out to several consumers, so "render locally **and**
  mirror remotely" becomes expressible (a producer binds exactly one
  vtable). It is substrate rather than three lines in each consumer
  because `scrollrect` and `set_term_prop` return **negotiation**, not
  status: split across consumers the answers can disagree, and the naive
  forwarder corrupts a grid silently. The tee answers accepted only when
  every consumer accepted, and asks all of them (no short-circuit, so the
  result cannot depend on add order). Declining is the safe direction
  because it is recoverable — the producer redraws the rect as ordinary
  damage, repairing consumers that scrolled and those that did not —
  whereas a false "accepted" emits no damage and leaves the declining
  consumer permanently wrong.
- **`AxlConsoleDeviceConfig.passthrough_local`** — keep the firmware
  consoles in the ConSplitter fan-out instead of evicting them, so
  GraphicsConsole carries on painting the local display while the
  consumer still receives every op. The default (evict) is right when the
  consumer OWNS the framebuffer — it renders the grid itself, and a
  co-painting GraphicsConsole would fight it — and wrong when the
  consumer only OBSERVES, e.g. mirroring the console to a remote viewer,
  where evicting blanks the local monitor and freezes anything sampling
  the GOP. Requires physical geometry (`cols`/`rows` must both be 0):
  two consoles painting one screen must agree on the grid, and an
  explicit size is refused rather than half-honoured. Consequence:
  geometry is pinned, so `axl_console_device_set_size` cannot honour a
  far-end resize. Verified in DEBUG OVMF by a new `passthrough` scenario
  in `test-console-device-qemu.sh`, the exact inverse of the take-over
  scenario's clean-region check.
- **`axl_driver_ensure_from_path`** (`<axl/axl-driver.h>`) — the pinned
  sibling of `axl_driver_ensure_with_embedded`: short-circuit on an
  already-registered protocol, otherwise load, start and verify
  **exactly one named file**. No four-path search, no embedded
  fallback. `override_name` did not cover this — it substitutes a
  *name* into the same search, so it cannot separate two files that
  share a name.
- **`AxlServiceDeploy.driver_path`** — the AxlService-level form of the
  same thing. With it set, `axl_service_start_embedded` loads exactly
  that file, so a stale `drivers/<arch>/<driver_name>` from an older
  install cannot shadow the image the launcher just staged. (It really
  can: a launcher at the volume root has no usable image directory, so
  its own sibling is only search candidate #4 while `drivers/<arch>/`
  is #2 — reproduced under OVMF/X64 by
  `test/integration/test-service-pin-path-qemu.sh`.) `driver_name`,
  `driver_blob` and `driver_blob_len` all feed the default resolution
  only, so none is read — or required — when a path is pinned.

- **`AxlFileView`'s consistency model is now documented as close-to-open**
  — the same guarantee NFS gives by default. A freshly opened view sees
  the file's current contents, unconditionally and against any writer;
  re-opening is how a caller gets fresh data. Whether a view that is
  ALREADY OPEN notices a write is explicitly **best effort**, and callers
  must not build on it. This is a documentation change: it names a model
  the type always had, in place of the per-read coherence the header
  previously implied.
- **Best-effort coherence for an already-open view.** Every AXL write path
  now records that it touched a file, and a view compares one integer per
  access — re-stat'ing and dropping its cached pages only when the file it
  reads actually moved. A read that follows no write costs a load and a
  compare, not a firmware round trip. Covers `axl_file_set_contents`,
  `axl_file_write_atomic`, `axl_file_truncate`, `axl_file_delete`,
  `axl_file_rename`, `axl_file_move`, `axl_dir_mkdir`/`_rmdir`,
  `AxlFileWriter`, every `axl_fwrite`/`axl_pwrite` on a file stream, and
  the file log handler, for every `AxlFileView` consumer rather than just
  the 9P server. Previously such a view reported the old length over the
  old bytes indefinitely, with no error and nothing to check. It does NOT
  fire for a writer in another PE image, a non-AXL writer, or the Shell —
  hence best effort, and hence close-to-open as the guarantee.
- `axl_file_view_refresh()` — run that best-effort check on demand. It
  does not reveal a write the view could not otherwise see; its value is
  the return, `AXL_ERR` if the file was deleted or renamed away, which is
  the only way to tell that apart from an ordinary empty read (a vanished
  file reports size 0).
- `axl_file_view_set_pinned()` — turn the best-effort half off for one
  view, for a consumer that has already committed to a length or to byte
  offsets. Freezes the length the view **reports**; it is not a snapshot
  of the bytes, and the header is explicit about why (`AxlPageCache` may
  evict a resident page at any time, and UEFI has no file-snapshot
  primitive).

- **`cut` and `tr` tools** — POSIX `cut(1)` / `tr(1)` ports. The UEFI
  Shell ships neither (nor `grep`/`sed`/`cat`), so a pipeline like
  `tool | cut -f2 | tr a-z A-Z` had no building blocks. Both read stdin as
  UCS-2 (`axl_stdin_text`), so they compose with the Shell's `|` pipes;
  GNU-parity tested against the host tools.
- **`lsproto` tool** — list the live UEFI protocols on a handle by their
  canonical spec name (`EFI_RAM_DISK_PROTOCOL`, not the Shell's short
  `RamDisk`), via a generated GUID→name table and an upgraded
  `axl_protocol_guid_name`.
- **`profile-qemu.sh` + `gdb-sample.py`** — a sampling profiler for AXL
  apps under QEMU (via the `--gdb` stub): answers "QEMU is pegged at
  100% — WHERE?" with `file:line`, and reports a host-CPU spin/idle
  verdict. Shipped in the host-tools package.
- **Shell-free file access for BDS boot-option apps** — the path resolver
  and `axl_driver_load_sibling` now work with no `EFI_SHELL_PROTOCOL` at
  all (device path built from the running image's own
  `LoadedImage->DeviceHandle`), so an app launched directly as a boot
  option — not from a shell — can still find files beside it.
- **Co-painting console reshape** — a `passthrough_local` consumer can now
  reshape through the physical text-mode list (`AxlConsoleOps::resize`),
  so a co-painting consumer and GraphicsConsole stay in sync on geometry
  rather than desyncing on a half-switched mode.
- **Console output coalescing** — an `AxlConsoleVtBuf` buffering VT sink
  plus `axl_console_vt_enc_flush()` and a `coalesce` flag, with snapshot
  REP/ECH run-merging. A full-screen repaint that previously emitted a
  per-cell flood of WebSocket frames now coalesces to a handful; a
  consumer sets `coalesce=true` and flushes once per loop tick.
- **`axl-shell-launcher`** (test harness, **opt-in**) — a tiny chainloader
  that starts the EDK2 Shell with LoadOptions `-delay 0`, skipping its
  5-second startup countdown (~5 s of `gBS->Stall` busy-wait per guest boot
  across the QEMU suite). Enabled by `AXL_SHELL_LAUNCHER=1`; the default
  boots the Shell directly (robust everywhere — the launcher chainloads
  whatever Shell is staged, and a Shell that mismatches the firmware hangs
  when started, so it is gated until validated for a given environment).

### Breaking

This release lands a public-API consistency audit (145 headers) that
normalizes naming, return types, and parameter order across the surface.
Most changes are source-compatible for callers that test `== AXL_OK`, but
several require edits on rebuild — the highest-risk being the parameter-order
changes, which can compile silently. See `docs/AXL-API-Consistency-Audit.md`.

- **Header rename: `<axl/axl-port.h>` → `<axl/axl-io-port.h>`.** Update the
  include; the old path is gone.
- **Parameter-order normalization — some reorders compile silently.**
  Out-params moved last; the reader/fill/task callback argument order was
  canonicalized; and `axl_shared_driver_unpublish` now mirrors
  `axl_shared_driver_publish`. Where the reordered arguments share a type
  the compiler will NOT flag a stale call site — audit calls to these by
  hand.
- **`int` → `AxlStatus` return types on multi-outcome functions** — the
  HTTP server/client, ramdisk, SPD, `axl_net_ensure_drivers`, and the TLS
  path now return a typed `AxlStatus`. Tests against `AXL_OK` are
  unchanged; code that stored the result in an `int` or compared it to a
  literal `0`/`1` should move to the enum.
- **`AxlFsStatus` renumbered to the negative-value convention** — compare
  against the named constants, not the old numeric values.
- **Constructors return the object, not `int` + out-param.** `axl_vterm_new`
  and `axl_console_screen_new` now return `T*` (NULL on failure); the
  `_new`/`_free` constructor/destructor naming is applied consistently.
- **`axl_queue_deinit` split into `axl_queue_deinit` / `_deinit_full`** to
  fix a stack-queue teardown footgun — pick the variant matching how the
  queue was allocated.
- **`AXL_WARN_UNUSED` added to security / must-check functions** — a
  discarded return now warns, and a `-Werror` consumer build fails until
  the result is checked.
- **Enum-flag and const/type hygiene** — several flag params are now typed
  enums and several pointer params gained `const`; a mismatched caller gets
  a compile error.

- **`axl_file_view_size` lost its `const`** — it is now
  `size_t axl_file_view_size(AxlFileView *v)`. A caller holding a
  `const AxlFileView *` gets a hard compile error, C++ consumers included.
  The length is a property of the file, not of the view, and the call may
  now perform a firmware stat plus a stream close/reopen when the file has
  been written — so it can no longer be `const` and is no longer a
  struct-field read. Note `axl_file_view_stats` deliberately keeps its
  `const`: it reads counters and does not sync.
- **`axl_file_view_page`'s borrowed pointer has a shorter life.** It was
  documented as valid until the next call "that may evict (any read/page
  call)"; `axl_file_view_size` and `axl_file_view_refresh` now run the
  coherence check too, and that drops every frame the view holds. So
  `p = axl_file_view_page(v, …); sz = axl_file_view_size(v); use(p);` was
  legal before this release and is a use-after-invalidate now. The pointer
  is valid only until the next call on the view, whichever it is.
- **9P `Tfsync` on a bound-but-never-opened fid now answers
  `Rlerror(EBADF)`** (was `Rfsync`). `fsync(2)` has no meaning without an
  open file description, and `Tread`, `Treaddir` and `Twrite` already
  refused the same fid. Wire-visible to a client that fsyncs a fid it
  walked to but never opened.

- **`AxlWebDavOps.write_close` is now `int (*)(void *ctx, bool aborted)`**
  (was `void`). The final flush is where a streaming PUT becomes durable
  and nothing earlier can report it, so the slot has to return a status:
  `AXL_ERR` on the clean-EOF call makes PUT answer **500** instead of 201.
  Implementors of the vtable must update their signature — a hand-written
  backend outside this repo is the case that breaks, and one already did.
  The return is ignored on the abort call. `write_open` and `write_close`
  must be wired as a pair; a NULL close with a non-NULL open reports 201
  for every upload that carried a body.

### Changed

- **`axl_service_reload` / `axl_service_reload_buffer` distinguish a
  load failure from a start failure** and return `AxlStatus` instead of
  `int`. Per the reload contract a load failure tears nothing down (the
  service is still serving) while a start failure leaves the service
  down — but both used to report `AXL_ERR`, so a caller had to
  conservatively roll back and cold-reset even when the box was
  healthy. `AXL_ERR` now means, and only means, "this service is DOWN":
  `AXL_INVALID` (caller misuse), `AXL_NOT_FOUND` (replacement could not
  be loaded) and `AXL_NO_RESOURCES` (serialize / handoff-event /
  LoadOptions failure) all mean the service is untouched and still
  serving. Source-compatible for any caller that tests `!= AXL_OK`; the
  only observable change is which negative value those pre-teardown
  failures report.

- **QEMU harness de-duplicated** — `run-qemu.sh` and the integration
  harness (`common-test.sh`) now share `qemu_strip_kvm`,
  `qemu_stage_disk`, `cpu_policy_init`, and the Shell-staging helper from
  `scripts/axl-common.sh`, so the two can no longer drift. `run-qemu.sh`'s
  long-dead 1.5-core CPU-spike check is replaced by a working
  0.5-core + warm-up + TCG-carve-out policy (opt out with `--no-cpu-warn`).

### Fixed

- **Tool text output now pipes.** `axl_stdout` (and `axl_print` /
  `axl_printf` / `axl_write(axl_stdout, …)`) wrote only `gST->ConOut`,
  which the UEFI shell swaps for a `>` / `>a` redirect but NOT for a `|`
  pipe — so `tool | other` printed the producer's output to the SCREEN
  and the downstream stage received nothing. `axl_stdout` now detects a
  non-interactive stdout (the same `GetFileSize` probe `axl_stdin`
  already uses) and writes its transcoded UCS-2 to the
  `EFI_SHELL_PARAMETERS_PROTOCOL.StdOut` handle, so `tool | other`,
  `tool | other | third`, and the ASCII operators `>a` / `|a` all carry a
  tool's text output. The interactive console keeps the ConOut path so
  the console subsystem (tap / mirror / device) still observes output.
  `axl_stdout_raw` is now only for BINARY payloads, not for piping text.
  Covered by the new `test-tool-redirect-pipe-qemu.sh` (all tools ×
  `>` / `>a` / `|` / `|a`, plus the stdin-consumer filters).

- **`_axl_service_driver_init` no longer truncates the firmware status.**
  It was declared `int` while returning `EFI_INVALID_PARAMETER` /
  `EFI_OUT_OF_RESOURCES` / `EFI_ABORTED`, so the 64-bit status lost
  `EFI_ERROR_BIT` on the way out: `EFI_ABORTED` (`0x8000000000000015`)
  reached `AXL_SERVICE_DRIVER`'s `DriverEntry` as `0x15`, which
  `EFI_ERROR()` reads as **success**. A service whose `setup` returned
  `AXL_ERR` was therefore reported to the firmware as started —
  `StartImage` succeeded, `axl_driver_start` returned `AXL_OK`, and
  `axl_service_reload` declared a healthy hot-swap for a service that
  never attached (the old image had already released its ports). The
  declaration and definition now carry `AxlEfiStatus`, and
  `AXL_SERVICE_DRIVER`'s widening cast is gone. Source-compatible for
  consumers — the macro is used exactly as before.
- **`axl_app_image_path()` honours its documented NULL for synthetic load
  contexts.** `<axl/axl-app.h>` has always promised NULL for "synthetic
  load contexts that bypass the usual file-load path", but a
  buffer-loaded driver got a decode of the `MemoryMapped(...)/FilePath`
  device path AXL synthesizes after such a load (so the aarch64 shell can
  render the handle) — a volume-less `"\<name>"` naming a file the image
  was never loaded from, and, when the loader supplied no name, naming
  the *launcher* instead. Anything writing to or loading from `<self>`
  acted on the wrong path. The accessor now returns a path only when the
  image really came from a file (a FilePath the firmware can resolve
  against a source volume).
- **`axl_driver_get_image_path()` gets the same treatment**, for the same
  condition and the same reason: it read `LoadedImage->FilePath` directly
  and decoded the synthesized node too. This cannot move the driver search
  order — `driver_build_candidates` only calls it inside a branch that has
  already matched `DeviceHandle` against an enumerated volume, which
  implies the gate the fix adds.
- **Sidecar discovery for buffer-loaded drivers works again.** The
  ParentHandle fallback `<axl/axl-app.h>`'s internals documented had been
  dead since AXL started synthesizing a device path for buffer loads: the
  synthetic FilePath ended the walk before it reached the launcher, so
  `axl_resolve_data_file` from inside an embedded driver found nothing.
  The anchor is now derived separately from the image's own path and
  walks past images with no file of their own.
- **`axl_service_reload` verifies the replacement actually attached.**
  `StartImage` succeeding is not proof; and the plain `LocateProtocol`
  re-check `axl_driver_ensure_with_embedded` uses cannot work here
  because the *old* image still publishes the service GUID. The reload
  now counts the handles publishing that GUID before and after the
  start and treats "no increase" as a start failure (unloading the
  replacement). A failed enumeration disarms the check rather than
  failing a reload that actually succeeded.

- **Write paths reported success for bytes that never reached the volume.**
  Closing a file cannot report a failure (`EFI_FILE_PROTOCOL.Close` is
  specified to return only `EFI_SUCCESS`), so every path that relied on
  close to flush was silently lossy on a full volume, write-protected
  media or a device error. `axl_fflush` on a file stream was itself a
  no-op that always failed. Fixed across `axl_fflush`,
  `axl_file_set_contents`, `axl_file_write_atomic` (which was promoting a
  temp over a good file on that false success), `axl_file_move` (which
  deleted the source), `axl_file_truncate`, `axl_file_writer_close`,
  `axl_piece_tree_save`, `axl_log_flush`, the 9P server's fid teardown
  (`Tclunk` now answers `Rlerror(EIO)`), the WebDAV PUT handler, and the
  `tar` / `sed` / `netload` / `fetch` tools.
- `axl_file_write_atomic` deleted its temp file when the promote failed,
  even when its own delete-then-rename fallback had already removed the
  target — losing the data from both places. The temp is now kept
  whenever the target did not survive.
- **A graceful `EFI_TCP4.Close()` could wedge the driver loop.** At raised
  TPL, with un-flushed TX, the firmware's graceful close spins forever
  inside the driver pump. The close is now promoted to an abortive RST at
  raised TPL, so a console reshape / teardown no longer hangs the server
  (root-caused by reproducing it live plus a QEMU-monitor stack walk).
- **`rsod-decode.py` reconstructs a backtrace when the firmware printed no
  frames** — it walks the frame-pointer chain (`--fp-unwind` forces it),
  cross-validated byte-identical against a real Dell AArch64 trace.
- **`run-qemu.sh --serial-socket` no longer drops early output.** The
  chardev now uses `wait=on`, so the guest blocks until the caller's
  serial reader attaches; previously a fast app could print its
  ready-marker before the reader connected and the caller would wait
  forever (a latent race the removed Shell countdown had been masking).
- **The pure-lint gates no longer trip the `AXL_TLS` state-change wipe.** A
  bare `make check-ascii` (etc.) after an `AXL_TLS=1` build used to read
  `TLS_STATE=off` and wipe the TLS tree, forcing a full rebuild; the
  lint-only gates are now excluded from the wipe like `clean`/`help`.
- **`find_shell_efi` stages a Shell that matches the firmware in use.** Since
  v2.9.0 (`ab2b9762`) it preferred a distro/system-package `Shell.efi` over
  extracting one from the active firmware. A packaged Shell that doesn't match
  the firmware (e.g. EL10's `/usr/share/edk2/ovmf/Shell.efi` against the
  qemu-10.0.0 OVMF) starts but **hangs before its banner**, so every
  ambient-Shell QEMU boot hung (directly, or via the opt-in launcher; only
  `--boot-target`, which uses the firmware's own internal Shell, was spared).
  It now prefers extracting the firmware's own Shell (native fwtool → python →
  uefiextract) and falls back to the distro package only when extraction is
  impossible.

## 2.9.0 — 2026-07-14

A large release centered on a new **console subsystem**: a producer-agnostic
console contract with three producers (firmware-tap, take-over device, VT-stream
parser) and two consumers (a remote VT encoder and a local on-screen terminal),
plus a server-side screen model for late-join repaint. Adds the `fbcon` graphical
terminal and `kbtune` keyboard tuner, an input debounce/spacing layer, and a
dogfooding lint gate. No breaking API changes.

### Added

- **`AxlConsoleOps` — a producer-agnostic console contract** (`<axl/axl-console-ops.h>`).
  A structured op vtable (`clear_screen`, `set_cursor`, `output_text`, `set_pen`,
  `erase`, `moverect`, `scrollrect`, `set_term_prop`, …) that any console
  *producer* reports and any *consumer* renders — so one consumer binds three
  different producers unchanged. Coordinates are 0-based, rects half-open; a
  whole-pen snapshot (`set_pen`) and one extensible `set_term_prop` channel carry
  rendition, cursor, alt-screen, and reverse-video state.
- **`AxlVterm` — a VT/xterm byte-stream parser** (`<axl/axl-vterm.h>`), the second
  producer, over a **vendored libvterm** (MIT, Layer 2 only; `screen.c` vendored
  but never compiled). Coalesces libvterm's positioned glyphs into cursor-relative
  runs and accumulates its incremental pen into a snapshot; restores SCOSC/SCORC
  (`CSI s`/`CSI u`), adds `clear_scrollback` (`CSI 3J`), and bounds CSI arg count
  (untrusted-input hardening). `axl_vterm_char_width` is the single wcwidth
  authority shared by producer and consumer.
- **`AxlConsoleTap` — the firmware-console producer** (`<axl/axl-console-tap.h>`),
  the swap-strategy surgery split out of the mirror: wraps
  `EFI_SIMPLE_TEXT_OUTPUT`, owns the `SIMPLE_TEXT_OUTPUT_MODE` the guest reads back
  when `passthrough_local` is off, tracks the alternate screen (explicit or an
  `auto_alt_screen` heuristic), and runs a key-injection ring. New
  `axl_console_tap_get_size` reports the resolved (configured-or-physical)
  geometry. Sanitizes control chars in `output_text` (escape-injection fix) and
  folds `Ctrl+letter` on the Simple read like EDK2's ConSplitter.
- **`AxlConsoleDevice` — the take-over producer** (`<axl/axl-console-device.h>`):
  installs itself as the console (output-only), takes over the pointer so guest
  apps run mouse-free, and relays remote input into the firmware key path with a
  `key_filter` peek hook.
- **`AxlConsoleTerm` — a local on-screen terminal** (`<axl/axl-console-term.h>`):
  binds `AxlConsoleOps` straight into a cell grid drawn on the GOP (or an
  offscreen `AxlGfxBuffer`), with a scrollback ring, mouse selection + clipboard
  copy, reflow (`set_font`/`resize`/`set_bounds`/`set_palette`), per-cell damage
  rendering, and an optional software mouse-cursor overlay.
- **`AxlConsoleScreen` — a server-side screen model + snapshot serializer**
  (`<axl/axl-console-screen.h>`): fed a VT stream, it maintains primary + alternate
  cell grids and serializes the current screen as one self-contained, coalesced VT
  repaint (`axl_console_screen_snapshot`) so a mid-session client repaints instead
  of replaying a raw byte tail. **`axl_console_mirror_snapshot`** exposes the same
  late-join repaint on the mirror, which composes an internal screen fed from its
  own emitted stream.
- **`AxlConsoleMirror` enhancements**: alt-screen control (explicit + auto) and
  `input_capture`; owns `SIMPLE_TEXT_OUTPUT_MODE` when `passthrough_local` is off;
  a golden-output test pins the emitted VT stream.
- **`fbcon`** — a graphical terminal that takes over the UEFI shell on the GOP
  (embeds the take-over driver as a runnable launcher; `Ctrl+\` restart, mouse
  cursor sprite, `-d`/`-g` input-gate knobs).
- **`kbtune`** — a keyboard-bounce tuner (GOP UI), plus an **input debounce +
  min-gap delivery gate** in `<axl/axl-input.h>` (`axl_input_set_key_debounce`,
  `AxlKeyGate` / `axl_input_key_gate_ready_at` / `_mark`) and
  `axl_input_attach_mouse_ifaces`.
- **`check-dogfood`** (`make check-dogfood`, in CI) — a per-file ratchet that keeps
  library UEFI protocol / boot-service calls routed through the backend +
  `axl_efi_call` seam, failing only on a new raw `proto->Method()` call.
- **`axl_vsnprintf`** (`<axl/axl-str.h>`) — the `va_list` sibling of `axl_snprintf`.
- **Console read-key unification**: `axl_console_read_key` runs on the Ex read path
  and reports `AxlKey.modifiers`; `run-qemu.sh --boot-target` stages an app as
  `\EFI\BOOT\BOOTx64.EFI`, and its CPU monitor now runs under `--screenshot` and
  fails the run on a CPU spike.

### Fixed

- **auto_alt_screen** latched the alternate screen at boot and never left it; it
  now enters on a backward cursor jump after a clear and leaves on a newline.
- **console-device / fbcon**: guest `Ctrl+C` froze the display + mouse (render
  loop quit); the read loop faulted (`#GP`) on real hardware after a keyboard
  interface was evicted (now re-resolved each pass); a use-after-free on uninstall;
  a ConSplitter mode assert and a ConsoleLogger dead-loop on a non-80x25 take-over.
- **backend**: re-locate `EFI_SHELL_PROTOCOL` on each call to fix an
  exit-under-resident-loop use-after-free.
- **console**: a zero-length selection (a click with no drag) now selects nothing
  instead of leaving a cell inverted; non-blocking `axl_console_read_key` reads
  directly instead of via `CheckEvent`; the loop drains keypress sources in the
  non-blocking dispatch path.
- **docs**: fixed a Sphinx/Breathe build crash (a `###` heading in a doc comment)
  that would have failed the Pages deploy, plus several broken `@ref` targets.

### Changed

- C++ `AXL_APP` / `AXL_DRIVER` now emit **unmangled** firmware entry points
  (`_AxlEntry` / `DriverEntry`), guarded by a `check-cxx-entry` gate.
- `axl_map_refresh` no longer echoes the `map -r` listing on either shell.

### Dependencies

- Vendored **libvterm** (MIT, neovim fork), Layer 2 only.

## 2.8.8 — 2026-07-08

### Added

- **Universal `-b` / `--page` page-break, delegated to the shell.** Every tool
  built on `axl_args_run` now accepts the UEFI shell's page-break convention
  (and a `--page` alias) — it is never an "unknown flag." Paging is a shell
  service, not an SDK-side pager: AXL tools write to the console (`gST->ConOut`)
  which the shell wraps, so the new `axl_console_set_page_break()`
  (`<axl/axl-console.h>`) simply flips `EFI_SHELL_PROTOCOL.EnablePageBreak`. It
  is suppressed inside a script (gated on `BatchIsActive`) so a `startup.nsh`
  never hangs on a keystroke, and cleared on every tool-exit path so paging
  can't leak into the next command. A tool that declares its own `-b` (or a
  `page` flag) keeps it — each spelling defers independently.
- **`axl_argv_drop()`** (`<axl/axl-args.h>`) — remove an element from `argv`
  in place (shift down, NUL-terminate, decrement `argc`); NULL- and
  bounds-safe. The argv-surgery primitive for a tool that pre-strips its own
  flags before `axl_args_run`.

### Fixed

- **Consumers can `#include` the standard C headers (`<string.h>`, `<stdlib.h>`,
  …) on every arch.** The SDK's `compat/` freestanding shims — the same ones the
  library builds against — are now staged under `include/axl-sdk/compat/` and
  put on the include search path for every consumer entry point (`axl-cc` C and
  C++, the CMake package, and the pkg-config `Cflags`). Previously a consumer
  that included a hosted-libc header failed to build for AArch64 (the cross-gcc
  ships only freestanding headers) and on x86-64 only "worked" by silently
  borrowing host glibc from `/usr/include` — which a freestanding UEFI SDK must
  never do. Consumers using only `<axl.h>` / `<axl/*.h>` were unaffected.
- **CLI tools report POSIX exit codes instead of "Aborted."** An unarmed
  non-zero `main()` return now maps to a small code `1..255` (readable as
  `%lasterror%`), no longer collapsing every failure to `EFI_ABORTED` (0x15).
  Convention: `0` success, `1` negative result (no match / usage error), `2`
  trouble (couldn't open a file).
- **CLI tools explain *why* they failed.** `grep` / `cat` / `hexdump` / `sed` /
  `find` now print `tool: cannot open 'path'` to stderr and exit 2 on a file
  they can't open (previously: `grep` silently returned 0, `cat` a stray code,
  `hexdump` wrote to stdout). `find <missing>` errors with a message instead of
  echoing the bogus name.
- **`mkrd` no longer clobbers `%path%`** — the map refresh snapshots and restores
  it around the shell's `map -r`.
- **`dmidecode`** groups records by ascending SMBIOS type (stable).

### Changed

- **`tar` accepts `-f`** (GNU/BSD style), and `axl_args` now supports getopt
  short-flag bundling in default mode (`-cf a.tar`, `grep -ic pat f`).

## 2.8.7 — 2026-07-08

### Added

- **File layer resolves `fsN:` and cwd-relative paths on the old EFI 1.x
  shell.** That shell publishes no `EFI_SHELL_PROTOCOL`, so the whole
  path-based file/directory API (`axl_fopen`, `axl_file_info`,
  `axl_file_get_contents` / `axl_file_set_contents`, `axl_file_delete` /
  `axl_file_rename`, `axl_dir_mkdir` / `axl_dir_rmdir` / `axl_dir_open`, and
  `axl_get_current_dir` / `axl_getenv`) previously failed there — it could not
  open any `fsN:`-qualified or relative path. The backend now resolves paths
  itself through `SHELL_ENVIRONMENT` (`GetMap` + `CurDir`) and
  `EFI_FILE_PROTOCOL`, reaching exact behavioral parity with the modern shell.
  No API change; consumers that already worked on the modern shell now work on
  the old one unchanged.
- **`axl_setenv` / `axl_unsetenv` work on the old EFI 1.x shell.** That shell's
  `SHELL_ENVIRONMENT` has no programmatic `SetEnv`, so both previously failed
  there (even from a plain shell app). They now drive the shell's own `set`
  command through the Execute service — the mechanism `mkrd` already uses for
  `map -r` — so a consumer that reads a value into a shell variable (e.g. a
  `-f<file> var` idiom) works on the old shell as it does on the modern one,
  including from a resident driver. Old-shell-only limits (the `set` command
  line can't carry them unmangled): the value cannot contain `"`, `^`, `%`, or a
  newline, and the name must be a bare identifier (`[A-Za-z0-9_]`); such a call
  returns `AXL_ERR` rather than setting a corrupted value. Values with spaces
  are fine.

### Changed

- **`axl_dir_mkdir` is now idempotent for an existing directory.** It succeeds
  when the path already exists *as a directory* (so `mkdir -p` and
  copy-into-existing flows need no pre-check) and fails only when a
  *non-directory* already occupies the path. Previously the UEFI FAT
  create-directory primitive reported success in both cases — including the
  silent-conflict case where a file was in the way. The docstring's old
  "AXL_ERR if it already exists" wording is corrected to describe the
  idempotent contract.

### Fixed

- **`axl_file_set_contents` truncates the target.** It documents "creates or
  overwrites", but it opened the file with `CREATE` and wrote from offset 0
  without shrinking, so rewriting an existing file with a *shorter* buffer left
  the previous tail behind (`"hi"` over `"LONG-DATA"` produced `"hiNG-DATA"`).
  It now truncates to exactly the written length. Shell-independent — the bug
  was equally present on the modern shell.
- **`cut-release.sh --dry-run` no longer strands its version bump.** The
  version/CHANGELOG bump is now reverted on ANY early exit (via a trap), not
  only the happy path, so a `--dry-run` piped into `head` (SIGPIPE) or any other
  interruption can't leave the working tree bumped.

## 2.8.6 — 2026-07-07

### Added

- **`axl_shell_kind()`** (`<axl/axl-shell.h>`) — reports which command shell is
  hosting the running image: `AXL_SHELL_KIND_UEFI` (the modern EDK2
  `EFI_SHELL_PROTOCOL`), `AXL_SHELL_KIND_EFI_1X` (the older EFI 1.x shell, which
  publishes `SHELL_ENVIRONMENT` / `SHELL_INTERFACE` instead), or
  `AXL_SHELL_KIND_NONE`. It is the single branch point for behavior that differs
  between the two shells.
- **`axl_volume_alias_to_fsn()`** (`<axl/axl-fs.h>`) — add a named alias for an
  already-mapped volume by driving the shell's own `map <alias> <fsN>:` command.
  This is the map path for shells with no programmatic `SetMap` (the old EFI 1.x
  shell); because it aliases an existing `fsN` it inherits a resolvable device
  path where `SetMap`-by-device-path can't.

### Fixed

- **`mkrd -d` refreshes the shell map on the old shell.** Destroying a RAM disk
  now drives `map -r` (via the shell's Execute service) after unregistering the
  device, so the removed disk's `fsN` no longer lingers as a dangling entry
  ("Invalid file system mapping on fsN"). Symmetric with create's map refresh.

- **Shared-driver sibling-locate works with no `EFI_SHELL_PROTOCOL`.**
  `axl_driver_load_sibling()` (and `axl_shared_driver_locate_sibling()`) now
  resolve the version-pinned sibling driver from the launcher's own
  `LoadedImage` device path — its directory and volume — instead of the shell's
  device-path-to-map lookup. This makes the "thin launcher + resident driver"
  pattern work on the older EFI 1.x shell and under BDS, where the shell map is
  unavailable, in addition to the modern shell. The sibling-only / version-pinning
  contract is unchanged (the driver must still be staged beside the launcher);
  the shell `path` search is retained as a fallback for a path-searched launch
  whose firmware left the launcher a bare command name.

### Changed

- **`mkrd` maps the RAM disk on the old shell with no manual `map -r`.** On the
  older EFI 1.x shell there is no programmatic `SetMap`, but the shell exposes an
  Execute service — so `mkrd <label>` now drives the shell's own `map -r` (the
  way the legacy `mkramdisk` did) during create, leaving the disk immediately
  usable as an `fsN` with no manual step, and **exits 0**. It previously returned
  a non-zero status that surfaced as `EFI_ABORTED` (aborting a `mkrd X; …; X:`
  script) and required the user to run `map -r` by hand. When run at the
  interactive prompt it also aliases the label (`map <label> <fsN>:`), so both
  `fsN:` and `<label>:` work; under a `startup.nsh` (the shell's
  backward-compatible mode, where the device-path aliases the alias needs aren't
  generated) it cleanly maps `fsN:` only. The modern-shell behavior (`SetMap` of
  an `FS<n>` primary + label alias) is unchanged.
- **`mkrd -l` resolves the mapping on the old shell too.** Its MAPPING column
  shows the disk's `fsN` — reverse-looked-up through the EFI 1.x
  `SHELL_ENVIRONMENT.GetMap` — instead of `(unmapped)`, and the LABEL/ALIAS
  column shows the label with its colon (`FOOBAR:`) once the alias is set. It
  renders in the old shell's own lowercase (`fs1:`) while the modern shell keeps
  its uppercase `FS1:`, so the listing stays consistent with whichever shell is
  in use.

## 2.8.5 — 2026-07-07

### Added

- **Every tool reports the SDK release version.** `<tool> --version` (and
  `-V`) prints `<tool> <version>` and exits; the version is also shown in
  `<tool> -h` help and stamped into the `AXL_DIAG` diagnostic dump. The stamp
  is applied once at the `AXL_TOOL_MAIN` layer from the single-source
  `AXL_VERSION_STRING`, so it covers every tool uniformly — those using the
  `axl_args_run` parser and the custom-parser ones (storage tools, `sed`, the
  `axl` busybox multiplexer) alike — and always matches the release version.
- **`axl_version()`** (`<axl/axl-version.h>`) — runtime accessor returning the
  linked library's SDK version string, so consumer apps and tools can report
  the exact SDK build they link against.

### Changed

- **`dmidecode`: `-V`/`--version` now report the tool version** (matching every
  other tool and the real `dmidecode`). The previous `-V` behavior — printing
  the SMBIOS specification version — moved to `--smbios-version`.

## 2.8.4 — 2026-07-07

### Fixed

- **SSIF IPMI reaches the BMC on multi-bus ARM64 servers (Nvidia Grace).** The
  SSIF opener bound the first I2C master and a single fixed slave address
  (`raw >> 1`), so on servers that publish several I2C masters — the BMC on only
  one — every BMC write NAKed ("SSIF write failed after 5 retries"). It now
  probes every SMBus/I2C controller, tries each SMBIOS slave-address
  interpretation (`as-is` / `>>1` / `<<1`), and claims the (controller, address)
  pair that answers IPMI Get Device ID (a write ACK alone isn't enough — a full
  write+read is required). The probe write fails fast; the read stays patient
  (~3.8 s) for a slow BMC.

### Changed

- **SSIF multi-part writes are disabled on `EFI_I2C_MASTER_PROTOCOL`
  transports.** The Nvidia Grace UEFI I2C driver hangs on multi-part SSIF
  writes; a request larger than 32 B over an I2C master is now refused with a
  clear error rather than wedging the bus. IPMI requests are almost always a few
  bytes, so this is safe for the common path; multi-part reads (FRU/SDR) are
  unaffected, and HC transports keep multi-part writes.

## 2.8.3 — 2026-07-07

### Changed

- **`mkrd <label>` now maps a RAM disk so a bare `map` lists it immediately as a
  native volume** — `FS<n>: Alias(s):<LABEL>:` — with no `map -r` (behavior
  change). It makes two `SetMap` calls on the disk: the next-free `FS<n>` first
  (the primary name `map` displays, since the shell shows the first-inserted name
  as primary), then the volume `<LABEL>` (the `Alias(s):` column). Both `FS<n>:`
  and `<LABEL>:` are usable paths. A plain `SetMap` of just the label (the prior
  behavior) was *hidden* from `map` — a bare label matches none of the shell's
  `FS#`/`BLK#`/`HD*`/`CD*`/`F*` display patterns.
- **`mkrd` drops the `-a`/`--alias` option and the `%<label>%` env var**
  (behavior change) — the label *is* the alias now, so neither is needed. The
  label is set as the alias only when it is a clean map token; a reserved
  `fs<digits>` label, an over-long one, one with characters outside
  `[A-Za-z0-9_-]`, or one already mapped to another volume (which is never
  clobbered) is skipped, and the disk is reachable as `FS<n>:` only, with a note.
- **`mkrd -l` columns are now `MAPPING` / `LABEL/ALIAS` / `SIZE` / `FSTYPE`** —
  `MAPPING` is the disk's `fsN` handle (or `(unmapped)`); `LABEL/ALIAS` is the
  volume label, shown with a trailing `:` only when it is currently a live shell
  alias (a `map -r` that dropped it shows the label plain); `SIZE` is `<n>MB`;
  `FSTYPE` is `FAT16` / `FAT32`.
- **`mkrd -d <label>` unmaps every shell name pointing at the destroyed disk**
  (the `fsN` primary and the label alias), by re-reading the device's own map
  name — so it removes only names that belong to that device, never another
  volume's same-spelled entry.

## 2.8.2 — 2026-07-07

### Fixed

- **`mkrd <label>` re-run is idempotent.** A same-session re-run reused the RAM
  disk but assigned it a NEW mapping (its own prior alias read as "taken"),
  drifting `%<label>%` and leaving a duplicate alias. It now reuses the disk's
  existing mapping — reported as "reused" — so a `startup.nsh` can re-run it
  each boot.
- **`mkrd` is quiet by default.** Library `INFO`/`DEBUG` chatter (e.g. the
  driver-ensure "loaded '<embedded>'" line) is suppressed unless `-v` is given.
- **`mkrd` reports why auto-mapping failed** — it distinguishes "no
  `EFI_SHELL_PROTOCOL` on this firmware" from "the shell rejected SetMap", and
  notes the disk still exists (mount via `map -r`).
- **`mkrd -d <label>` now removes the destroyed disk's shell map alias.**
  Destroy freed the RAM disk's device path but left its `<alias>:` (or `fsN`)
  in the shell's global map, dangling at freed memory — a later bare
  `<alias>:` would dereference it. Destroy now captures the alias, unregisters
  the disk, then unmaps the alias.

### Changed

- **`mkrd` maps a RAM disk under its LABEL by default** (behavior change).
  `mkrd RD` now gives you `RD:` with no flag — the positional arg is the FAT
  label, `%<label>%`, AND the default map alias. The default is guarded: the
  label falls back to a free `fsN` (with a note) when it matches the reserved
  `fs<digits>` namespace (so `mkrd fs0` never clobbers the boot volume; case-
  and `:`-insensitive), is already in use by another volume, or is too long /
  has characters outside `[A-Za-z0-9_-]`. Re-runs stay idempotent by reusing
  the disk's current alias in any form (label / `fsN` / custom).
- **`mkrd`: renamed `-m`/`--map` to `-a`/`--alias`** (the value is an alias
  override, not a "map"). `-m` is removed. An explicit `-a fsN` (a reserved
  name) is now a hard error rather than claiming a shell slot.
- **`mkrd` with no arguments prints help** (previously a one-line error), and
  no longer loads the RAM disk driver just to report a usage error.

### Added

- **`axl_volume_map_alias()`** (`<axl/axl-fs.h>`): resolve a device path's
  current shell alias in ANY form (an `fsN` or a custom SetMap name), unlike
  `axl_volume_map_name()` which returns only `fsN`. Returns `AXL_ERR` on an
  over-long alias rather than a truncated one.
- **`axl_volume_unmap()`** (`<axl/axl-fs.h>`): remove a shell map name (SetMap
  with a NULL device path).
- **`axl_ramdisk_find()`** (`<axl/axl-ramdisk.h>`): return a registered RAM
  disk's device path by FAT label (the lookup `create`/`destroy` already did
  internally, now exposed).

## 2.8.1 — 2026-07-06

### Fixed

- **`axl_text_stream_wrap` / `axl_stdin_text()` hung on interactive stdin.**
  The wrapper's construction-time encoding sniff looped `src->read` to fill a
  64-byte probe (or reach EOF); the v2.8.0 interactive `axl_stdin` line-cooks
  and never returns EOF at a console, so the sniff swallowed line after line
  and never returned for a short typed answer (an interactive `do -f` read hung
  after the first Enter). The wrapper now skips the sniff for an interactive
  source and returns a UTF-8 passthrough; redirected / piped stdin still
  classifies BOM / UCS-2 as before. Regression-tested end-to-end over a serial
  console (feeds one short line, asserts it returns on a single Enter).

### Added

- **Output buffering (stdio `setvbuf` family).** `axl_stream_set_buffering()`
  with `AxlStreamBuffering { NONE, LINE, FULL }`, plus C-compatible shims
  `axl_setvbuf()` / `axl_setlinebuf()` / `axl_setbuf()` and
  `axl_stream_get_buffering()`. Coalesces writes in `axl_write` (which the
  `axl_print*` / `axl_fwrite` family all funnel through), ahead of any
  UTF-8 → UCS-2 transcode and tee. Default stays `NONE` (unbuffered, unchanged
  behavior): unlike C stdio, AXL does not auto-select buffering from tty-ness,
  because a UEFI crt0 exit path may run no atexit hook — buffering is opt-in and
  the caller owns the final `axl_fflush` (`axl_fclose` flushes then frees). See
  `docs/AXL-Stream-Buffering-Design.md`.
- **Interactive / no-EOF source marking.** `axl_stream_set_interactive()` /
  `axl_stream_get_interactive()` — the line-discipline axis, orthogonal to
  buffering. Marks a stream as line-cooked and never-EOF so
  `axl_text_stream_wrap` skips its classify read-ahead for it (generalizing the
  interactive-stdin fix above to any caller-owned no-EOF stream); the returned
  text wrapper inherits the mark.

## 2.8.0 — 2026-07-06

### Fixed

- **`axl_shared_driver_locate_sibling` / `axl_driver_load_sibling` on a
  path-searched launch.** When a launcher is found via the shell `path` (e.g.
  bare `do sysid` from a different CWD), some firmware sets
  `LoadedImage->FilePath` to just the matched command name, so
  `axl_app_image_path()` loses the launcher's directory and the sibling lookup
  collapsed to the volume root → `AXL_NOT_FOUND` (consumer symptom:
  "doDriver.efi not found in this directory" though both are staged together).
  The sibling resolver now falls back to re-running the shell's own `path`
  search for `argv0` and loads the driver from **that** directory — strictly
  beside the launcher the shell actually ran, preserving the sibling-only /
  version-pinning contract (never a copy from an unrelated directory).
  Real-hardware-only path (OVMF's shell doesn't path-search `.efi`); the
  decomposable search logic is unit-tested, the end-to-end path-launch is
  verified on target hardware.

### Added

- **`axl_path_search(search_list, name, out_path)`** (`<axl/axl-path.h>`) —
  searches a `;`-separated PATH-style directory list for a file, returning the
  first match (mirrors the UEFI Shell's `path` resolution). Backs the sibling
  path-launch fallback above.
- **`mkrd <label>` maps the RAM disk into the shell in ONE call — no `map -r`.**
  A non-interactive `startup.nsh` on read-only boot media (the ePSA `last.nsh`
  workflow) needs a writable volume it can select deterministically. `mkrd` now
  assigns the disk a shell map name via `EFI_SHELL_PROTOCOL.SetMap` (which
  targets the shell's *global* map, unlike a nested `Execute("map -r")`), so the
  name is usable by the launching script immediately:
  `mkrd RAMDISK` → `%RAMDISK%:` → write. By default it picks the lowest free
  `fsN`; `-m <name>` pins a chosen name and **fails if that name is already in
  use** (never clobbers). Either way it also sets shell var `%<label>%` to the
  chosen name and prints a summary (label, size, mapping, backing device path).
  Idempotent on the label. This mirrors the old EFI Toolkit `MKRAMDISK`, which
  likewise took the map name as an argument. Switch with the bare `<name>:` /
  `%<label>%:`, not `cd`.
- **`axl_volume_set_map(device_path, name)` / `axl_volume_map_taken(name)`**
  (`<axl/axl-fs.h>`) — assign a UEFI Shell map name to a device path (SetMap;
  usable without `map -r`, even from a child image), and test whether a map name
  is in use. Back the `mkrd` mapping above.
- **`axl_volume_map_name(device_path, out, out_size)`** (`<axl/axl-fs.h>`) —
  resolves the UEFI Shell's *actual* `fsN` alias for a device path via
  `GetMapFromDevicePath` (never the synthesized LocateHandle index that
  `axl_volume_enumerate`'s `.name` falls back to). For code that must read back
  a caller-usable `fsN`.

- **Interactive console line reader — `axl_console_readline` /
  `axl_console_readline_ex`** (`<axl/axl-console.h>`). The line-level peer of
  `axl_console_read_key`: reads keystrokes from the console, echoes printable
  characters, erases on Backspace, and returns the accumulated UTF-8 text
  (minus the CR/LF) on Enter. This is what a tool prompting a human needs
  (`do -f`, a REPL, a `name? ` prompt) — `axl_stdin` / `axl_readline` are
  shell-pipe/redirect readers and cannot line-edit the console. The `_ex` form
  adds a character cap (`max_len`) and echo suppression (`echo = false`) for
  password-style entry; the terminating newline is still echoed. The `timeout`
  is a whole-line deadline (Ctrl-C aborts); a raised-TPL block-forever read is
  discouraged for the same reason as `axl_console_read_key`.
- **`axl_stdin_is_interactive()`** (`<axl/axl-stream.h>`) — true when the
  shell's StdIn is an interactive console rather than a redirected file/pipe.
  Detected via `EFI_SHELL_PROTOCOL.GetFileSize` (a file/pipe reports a size; the
  console pseudo-file rejects the query). Works from a resident shared-driver
  too (the stdio bridge carries the launcher's real StdIn handle).

### Changed

- **`axl_stdin` now routes prompt-vs-pipe automatically (POSIX tty semantics).**
  When StdIn is redirected (`cmd | tool`, `tool < file`) `axl_stdin` /
  `axl_readline` / `axl_stdin_text` read the captured bytes byte-for-byte, as
  before. When StdIn is the **interactive console** they transparently fall back
  to the new console line editor, so an interactive prompt "just works" with no
  consumer change. **Behavior change:** a read of `axl_stdin` at an interactive
  console now **blocks until Enter** (canonical, echoed, line-buffered) instead
  of returning EOF immediately. Redirected and no-shell-params (BDS) contexts
  are unchanged — the latter still returns EOF and never blocks on a keyboard.
  This also applies to stdin-reading tools (`grep`, `cat`, `sed`, `hexdump`,
  `clip`) invoked with no redirection: they now wait for a typed line at an
  interactive console instead of seeing immediate EOF (matching POSIX
  tty-vs-pipe semantics). Use `axl_console_read_key` for raw keystrokes with no
  line assembly.

  **Unattended scripts:** "interactive console" is not "a human is present." An
  automated `startup.nsh` at boot has StdIn = the console but nobody typing, so a
  bare stdin read (`do -f`, `grep`, …) blocks until the boot timeout rather than
  returning EOF. In a script, redirect the input (`tool < in`) or gate the read
  on `axl_stdin_is_interactive()` and skip it (read-if-piped-else-EOF).

## 2.7.1 — 2026-07-04

### Added

- **Sibling-only shared-driver locate — version-pinned resolution.**
  `axl_shared_driver_locate_sibling(name, driver_filename, out_iface)` (and its
  turnkey wrappers `axl_shared_driver_run_sibling` + the
  `AXL_SHARED_DRIVER_LAUNCHER_SIBLING(name, file)` macro) resolve a resident
  driver, else cold-load the driver from the **launcher's own directory only**
  and **hard-fail** (`AXL_NOT_FOUND`) if it isn't staged beside the launcher —
  no `/drivers`, no volume-root, no cross-volume search. For thin launchers that
  must pair with the exact driver co-staged with them (the two halves share a
  cross-image vtable ABI, so a wrong-version driver is a silent-corruption
  hazard). Pinning governs the cold path only: once a driver of that identity is
  resident, the warm short-circuit returns it.

### Added

- **`axl-cc -c --depfile <dest>`** — writes Make dependency file(s) with
  **absolute** dependency paths while compiling the *bare* source(s) unchanged
  (objects stay bit-identical to a no-depfile compile). Neither forwarded gcc
  flag gives that: `-MMD` skips system headers, so it omits the SDK's entirely
  (they arrive via `-isystem`), and `-MD` lists them but records each path as
  gcc *resolved* it — relative for a relative `-I`, absolute for `-isystem` and
  toolchain headers — i.e. a MIXED file, which CMake's
  `add_custom_command(DEPFILE …)` (CMP0116) resolves against the *binary* dir
  and so misses — `--depfile` makes per-object header tracking work under CMake
  without perturbing the Makefile↔CMake bit-parity that bare-source compilation
  provides. One source → `<dest>` is the `.d` path; multiple sources →
  `<dest>` is a directory and each object gets `<base>.d` inside it (one `.d`
  per object, like gcc's bare `-MMD`; a single `-MF` file can't hold N).
  Requires `-c`.

### Changed

- **`axl-cc` / `axl-c++` now forward compiler and linker flags they don't
  consume, instead of mistaking them for source files.** Any single-dash flag
  the driver doesn't recognize is passed to the compiler (both C and C++) —
  e.g. `-O2`, `-g3`, `-pedantic`, and gcc dependency-generation flags
  (`-MMD -MP -MF <f> -MT <t>` …), so per-object incremental builds can emit
  `.d` files. Linker options pass through via `-Wl,<opt>[,<opt>…]` and
  `-Xlinker <opt>`. An unrecognized `--long` option is now a clear
  `unknown option` error rather than a "source file not found". (Previously
  only `-I/-D/-W*/-f*/-std=*` reached the compiler and nothing reached the
  linker.)
- **Default shared-driver search now prefers the co-located sibling.**
  `axl_shared_driver_locate` (and `axl_driver_ensure_with_embedded`) previously
  tried `/drivers/<arch>/<name>` on the image's volume *before* the driver
  staged beside the launcher, so a stale system-location copy could win. The
  sibling (`<image_dir>/<name>`) is now the first candidate; `/drivers/<arch>/`,
  volume-root, and other-volume locations follow as fallbacks.
- **`axl_shared_driver_locate*` return `AXL_NOT_FOUND` (not `AXL_ERR`) whenever a
  usable driver vtable can't be obtained** — not resolvable from any candidate
  path or the embedded blob, or a driver that loads but doesn't start / publish
  the expected protocol. `AXL_ERR` is now reserved for invalid arguments
  (`axl_shared_driver_locate_sibling` also returns `AXL_INVALID` for a non-bare
  filename). The `_sibling` and multi-path variants report the same code for the
  same condition. Callers testing `!= AXL_OK` are unaffected.

### Fixed

- **Shared-driver stdio bridge: closed the handle-reuse false-alive in the
  liveness gate.** The 2.7.0 gate compared a recorded
  `EFI_LOADED_IMAGE_PROTOCOL*` stored in the bridge's own (freed, recyclable)
  memory, so a relaunched thin launcher that exited via `gBS->Exit()` could
  have its handle *and* that recorded pointer recycled together — spuriously
  matching, letting a resident driver read a prior launcher's
  stdin/stderr/exit-status (wrong *data*, never a crash — the 2.6.1
  use-after-free was already fixed). The gate is now an active per-dispatch
  monotonic token held in driver-resident memory: the driver installs a small
  dispatch-token cell at publish, and each dispatch the launcher stamps a fresh
  `GetNextMonotonicCount()` into both its bridge and that cell — a bridge is
  live only when its token equals the cell's current value. Because the
  reference lives outside the recyclable bridge, correlated pool recycling can
  no longer forge a match. Internal only — no API change, and the
  `AxlStdioBridge` layout is unchanged (the token reuses the former
  recorded-pointer slot). A version-skewed shared-driver pair degrades to EOF
  (no bridging), never wrong data; build both halves against the same SDK, as
  before.

## 2.7.0 — 2026-07-04

### Changed

- **`axl_stderr` now writes the error console (`gST->StdErr`), not stdout.**
  `2>` redirection captures stderr and a plain `>` no longer does — matching
  POSIX. Diagnostic logging (`axl_log` / `axl_warning`) moved to stderr for
  the same reason, so `tool > out.txt` keeps `out.txt` free of AXL log lines.
  Scripts that scraped logs from a `>`-redirected file must use `2>`.

### Added

- **`axl_stderr_raw`** — binary stderr over the shell StdErr handle (sibling
  of `axl_stdout_raw`); works in a resident shared-driver via the stdio bridge.
- **`axl_shared_driver_apply_exit_status()` in `<axl/axl-shared-driver.h>`** — a
  resident driver verb's `axl_set_exit_status(N)` is reflected across the stdio
  bridge; the launcher calls this after dispatch to exit with `N` verbatim
  (`%lasterror%`). Also: raw stdout now works in a resident driver via the
  stdio bridge (sibling of the raw-stderr fallback).
- **Turnkey shared-driver ergonomics** — `AxlSharedDriverVtable` (standard
  `int run(int,char**)` entry, receiving the launcher's argv verbatim like
  `int main`), the `AXL_SHARED_DRIVER(name,init,run,unload)` driver macro, the
  `AXL_SHARED_DRIVER_LAUNCHER(name,file,embed)` and
  `AXL_SHARED_DRIVER_LAUNCHER_THIN(name,file)` (no-embed, disk-only) launcher
  macros, and `axl_shared_driver_dispatch` / `axl_shared_driver_run`. A
  shared-driver launcher collapses to one macro and the driver to three
  functions; the SDK owns resolve + stdio bridge + exit-status. Note: the UEFI
  Shell truncates an error-class (`ENCODE_ERROR`) exit status to its low bits in
  `%lasterror%` (small-int / success-class statuses survive intact). See
  `docs/AXL-Shared-Driver-Recipe.md`.

## 2.6.4 — 2026-07-03

### Fixed

- **`axl_input_attach_mouse` dropped the scroll wheel on firmware that routes
  the pointer through ConsoleInHandle.** `attach_mouse` binds every
  `EFI_SIMPLE_POINTER` handle ConsoleInHandle-first (so a virtual / BMC
  remote-console pointer is seen). But when the physical pointer is aggregated
  onto ConsoleInHandle by the ConSplitter, reading that aggregator's
  `GetState` first consumes the physical child's queued state while dropping
  `RelativeMovementZ` — so buttons and motion arrived but every scroll notch
  was silently eaten. The mouse now reads physical pointer handles before the
  ConsoleInHandle aggregator (which carries the wheel), so `MOUSE_WHEEL`
  events are delivered again; a virtual pointer published directly on
  ConsoleInHandle is still read (it comes last, and the physical handles are
  idle when only the virtual pointer moved). `attach_touch` is unchanged — the
  AbsolutePointer aggregator has no equivalent wheel-dropping behavior.

## 2.6.3 — 2026-07-03

### Fixed

- **`axl_volume_enumerate` reported the wrong `fsN` mapping.** It named each
  volume `fs<i>` from its position in `LocateHandle(SimpleFileSystem)` order,
  which need not match the UEFI Shell's own `fsN` numbering. The two agreed
  only by luck; any remap — a `mkrd` ramdisk, a USB hot-plug, or simply a
  second mounted filesystem — desynced them, so the SDK bound the wrong
  handle/device-path to a name and downstream tools printed the wrong type and
  volume label for a filesystem (e.g. `fs3`/`fs4` swapped after `mkrd`).
  `AxlVolume.name` now comes from the shell's device-path→map lookup
  (lowercased `fsN`), so name, handle, and device path all refer to the same
  volume the user and `map` / `vol fsN:` see; it falls back to the positional
  name only for a volume the shell has not mapped yet. Volume-name matching in
  the driver loader (`axl_driver_load_sibling` and friends) is now
  case-insensitive to stay robust against the shell reporting `FSn:` while a
  caller path uses `fsn:`.

## 2.6.2 — 2026-07-01

### Fixed

- **Shared-driver unload: cross-image synthesized-device-path leak.** A
  shared-driver launcher (a transient `do.efi` that loads a resident
  `doDriver.efi`) leaked a UEFI handle in `dh` on every unload/reload cycle.
  A buffer/embedded `LoadImage` has no firmware device path, so AXL
  synthesizes a `LoadedImageDevicePath` and must uninstall it before
  `gBS->UnloadImage`. That cleanup used a process-local table populated by
  the *loading* image, but in the launcher pattern a *different* image
  unloads the driver — so the synthesized device path was never removed and
  its now-image-less handle accumulated (`gBS->UnloadImage` still returned
  `EFI_SUCCESS` and reclaimed the image itself, so it looked benign). The
  cleanup record now lives on the driver's image handle as a private
  protocol, so whichever image unloads the driver can find and release it.
- **Shared-driver stdio bridge: dead instances no longer accumulate.** A
  launcher that skips its CRT0 atexit uninstall — an `axl-cc
  --minimal-runtime` image, or one that calls `gBS->Exit()` — left its stdio
  bridge protocol installed, and each fresh launcher image couldn't see prior
  images' handles, so the leaked bridges piled up in `dh` one per invocation.
  Dead-launcher bridge instances are now reaped (via the `launcher_image`
  liveness gate) at the start of every bridge install and in
  `axl_shared_driver_unload`, so they can't accumulate regardless of how a
  launcher terminates. (The `ea3b67d2` fix already made a stale bridge *safe*
  to consult; this stops the handles themselves from leaking.)

## 2.6.1 — 2026-06-23

### Fixed

- **Shared-driver stdio bridge: use-after-free on a stale bridge.** A
  resident driver's stdin consult dereferenced whatever bridge instance
  `LocateProtocol` returned first. If a launcher exited without uninstalling
  its bridge (any exit path that skips the CRT0 atexit uninstall), that stale
  instance — older, so returned first — carried a dangling pipe
  `SHELL_FILE_HANDLE`, and a subsequent warm pipe read `#GP`'d in the shell.
  The driver-side lookup now enumerates every bridge instance, skips (and
  uninstalls) any whose launcher image has exited via the `launcher_image`
  liveness gate, and reads the newest live one — so a leaked bridge can no
  longer crash a warm read.

## 2.6.0 — 2026-06-23

### Added

- **Shared-driver stdio bridge.** `axl_shared_driver_locate` now
  transparently bridges the launcher's StdIn into the resident driver, so a
  driver verb's `axl_readline(axl_stdin)` reads the launcher's piped (`|a`)
  / `<`-redirected / interactive input — no per-tool code required (an
  internal stdio-bridge protocol is installed by `axl_shared_driver_locate`
  and uninstalled on launcher exit via `axl_atexit`; the driver-side backend
  getter consults it when the driver image has no shell parameters of its
  own). Output redirection (`>`) already worked via the shell's ConOut
  handoff; this release adds StdIn bridging and documents the full
  transparent-stdio guarantee.
- **`axl_shared_driver_install_stdio_bridge()` in `<axl/axl-shared-driver.h>`**
  — public escape hatch that installs the same stdio bridge for launchers
  that resolve the resident driver themselves (warm-path
  `axl_protocol_find_guid`, `axl_driver_load_sibling`, an embedded-blob
  fallback, a custom `--reload` chain) instead of through
  `axl_shared_driver_locate*` (which still installs it automatically). Call
  it once from the launcher before dispatch; returns `AXL_OK` on install or
  when there are no shell handles to bridge, `AXL_ERR` only on install
  failure. See `docs/AXL-Shared-Driver-Recipe.md`.

## 2.5.0 — 2026-06-23

### Added

- **`<axl/axl-fw.h>` — AxlFw raw firmware-image parser.** Parses a raw `.fd`
  / SPI-flash image into an owned FV → FFS → section tree (`axl_fw_open` /
  `axl_fw_close`, cursor walk `axl_fw_root` / `axl_fw_node_first_child` /
  `axl_fw_node_next_sibling`, accessors `axl_fw_node_kind` / `_type` / `_guid`
  / `_data` / `_offset`, and `axl_fw_find`). Decodes GUIDED-LZMA and
  uncompressed COMPRESSION sections and nested firmware volumes. The offline,
  raw-bytes sibling of the runtime `<axl/axl-fv.h>`; backend-free, so the same
  source builds for UEFI and the host.
- **`fwtool` — firmware-image inspection CLI** (`list` / `extract` / `find`),
  built both as a UEFI app and as a host binary. The host build extracts the
  UEFI Shell from an OVMF/AAVMF image byte-identically to the Python
  `extract-fv-shell.py`, and is now the preferred Shell-extraction tier in the
  run-qemu harness (shedding the python3 dependency where a C toolchain is
  present; Python and `uefiextract` remain as fallbacks).
- **`AXL_COMPRESS_LZMA` in `<axl/axl-compress.h>`** — LZMA "alone" (`.lzma` /
  EDK2 GUIDED-LZMA) encode + decode, backed by the vendored public-domain
  7-Zip LZMA SDK (`deps/lzma/`).
- **`axl_guid_equal(a, b)` in `<axl/axl-sys.h>`** — readable GUID equality test
  (the 2-arg wrapper over `axl_guid_cmp`). Plus EFI_GUID-typed
  `axl_efi_guid_cmp` / `axl_efi_guid_equal` for pure-UEFI code (generated UEFI
  header).
- **`AXL_REGEX_BRE` in `<axl/axl-regex.h>`** — POSIX Basic-RE syntax (the
  grouping / interval / alternation / `+` / `?` metacharacters in their
  backslashed forms; bare forms literal), with the common GNU-BRE extensions.
  Default stays ERE.
- **`axl_memchr()` in `<axl/axl-str.h>`** — `memchr` semantics (first byte
  equal to `c` in the first `n` bytes, or NULL).
- **`sed` — stream-editor tool** (POSIX + common GNU): `s///` with flags and
  alternate delimiters, line / `$` / `/re/` addresses and ranges with `!`,
  hold space, `N` / `n` / `d` / `p` / `a` / `r` / `y`, and the `-n` / `-e` /
  `-f` / `-s` / `-z` / `-E` options. Input reads are bounded (64 MiB/record)
  for untrusted input; `-z` reads NUL-delimited records.

### Changed

- **BREAKING: `axl_guid_cmp` now returns `int`, strcmp-style** (0 if equal, a
  negative/positive value for a stable byte-lexicographic ordering) instead of
  `bool` (true on equal). The old boolean form silently inverted the reading of
  every call site (`if (axl_guid_cmp(a, b))` meant "if equal"). Replace such
  uses with the new `axl_guid_equal(a, b)`, or compare `== 0`. All in-tree
  consumers were updated.

## 2.4.0 — 2026-06-22

### Added

- **`AxlEmbeddedImageInfo` + `axl_driver_load_buffer_with_image_info` /
  `axl_shared_driver_locate_with_image_info`.** Let a caller give a
  buffer/embedded driver load a real loaded-image identity (file name,
  optional `DeviceHandle`, optional Vendor() GUID prefix). `<axl/axl-driver.h>`,
  `<axl/axl-shared-driver.h>`.
- **`axl_driver_load_sibling(file_name, &handle)`.** Loads a driver
  restricted to the running app's own directory (resolved from
  `axl_app_image_path()`); rejects any `file_name` containing `/`, `\\`,
  or `:` (`AXL_INVALID`) so it cannot escape the app directory, and
  returns `AXL_NOT_FOUND` if no such file is staged beside the app. The
  on-disk load gives it a real `MEDIA_FILEPATH` device path. `<axl/axl-driver.h>`.

### Fixed

- **Buffer/embedded driver loads no longer leave a NULL device path, so
  the aarch64 shell's `dh -p` / `dh -v` don't fault on them.**
  `axl_driver_load_buffer` calls `gBS->LoadImage` with `DevicePath=NULL`,
  which left `LoadedImage->FilePath` and the handle's
  `gEfiLoadedImageDevicePathProtocol` interface NULL. The aarch64 shell
  dereferences the device-path pointer while rendering the handle and
  raised a `Synchronous Exception` (x64's DEBUG shell hit an assert
  too). AXL now reads the image's `ImageBase`/`ImageSize` back from
  `EFI_LOADED_IMAGE_PROTOCOL` and synthesizes a
  `MemoryMapped(...)/FilePath("\\<name>")` device path, installing it as
  the loaded-image device path and pointing `FilePath` at the file node.
  The plain `axl_driver_load_buffer` and `axl_shared_driver_locate` get
  this automatically (the leaf name defaults to the driver/app name), so
  existing consumers are fixed with no source change. `axl_driver_load_buffer`
  now also clears `*out_handle` to NULL on argument-validation failure,
  matching its documented contract and the new `_with_image_info`/sibling
  entry points.

### Changed

- **UEFI images are now ~⅔ smaller** — a trivial app dropped from ~91 KB to
  ~30 KB. Two compounding causes are fixed: (1) `axl-cc` did not pass
  `--gc-sections` at link, so consumer builds did no dead-code elimination at
  all; and (2) every `.efi` links `ld -shared`, which exported every `axl_*`
  symbol into the dynamic symbol table and made it a `--gc-sections` root, so
  even where gc ran it could drop nothing. A UEFI image needs no exported
  symbols (the firmware enters via the PE header), so a linker version script
  (`scripts/efi-localize.ver`) now localizes everything but the entry point,
  and `axl-cc` passes `--gc-sections`. Together they let dead code finally be
  collected: `.text` ~50 KB → ~17 KB, `.dynsym` ~9.3 KB → 48 B. Applies to
  every image type (app, driver, `--minimal-runtime`), both arches; validated
  across the full unit suite, drivers, C++, and async/TLS network tools.
- **The tier-1 resource registry stores a per-entry destructor** instead of
  switching on resource kind, and the runtime calls the default event loop
  through function pointers armed on first use. This removes the always-linked
  registry/cleanup's static references to `axl_loop_free` / `axl_event_free` /
  etc., so `--gc-sections` can now drop the entire event-loop subsystem
  (~8 KB `.text` + 6 KB `.bss`) from an app that never creates a loop. Internal
  refactor; no API or behavior change.

## 2.3.1 — 2026-06-22

### Fixed

- **`run-qemu.sh` now stages a UEFI Shell with zero external
  dependencies, so `startup.nsh` runs on a stock box even with a guest
  NIC.** Previously, on a host with no EDK2 build, no distro Shell
  package, and no `uefiextract` (e.g. a stock Ubuntu / WSL / CI box --
  Ubuntu's `ovmf` ships no standalone Shell and `uefiextract` is not an
  apt package), `find_shell_efi` found nothing, so no
  `EFI/BOOT/BOOTX64.EFI` was staged, the disk boot failed, and a guest
  NIC attached via `--qemu-arg` sent OVMF to PXE, whose IPv4/IPv6
  timeouts consumed the whole `--timeout` budget before any shell ran.
  The 2.3.0 distro-Shell tier did not help where no such package exists
  (Ubuntu). Added a dependency-free extractor (`scripts/extract-fv-shell.py`,
  Python stdlib only) that pulls the Shell PE32 out of the OVMF/AAVMF
  firmware volume itself -- decompressing the LZMA-wrapped DXE volume and
  walking the FV/FFS/section tree -- producing byte-identical output to
  `uefiextract` with nothing to install. `find_shell_efi` now uses it
  before falling back to `uefiextract`. The staged shell makes the ESP
  disk boot (which OVMF orders before PXE) succeed, so `startup.nsh` runs
  regardless of NIC/PXE. Verified with the consumer's exact smoke test
  (virtio-net NIC via `--qemu-arg` + custom `--nsh`) on a host with the
  distro Shell and `uefiextract` both removed.

## 2.3.0 — 2026-06-22

### Added

- **`<axl/axl-tpm.h>` — PCR-bound TPM2 seal/unseal.** `axl_tpm_seal` /
  `axl_tpm_unseal` seal a small secret (e.g. a TLS private key) to the
  chosen SHA-256 PCRs and recover it only under the same measured-boot
  state, over `EFI_TCG2_PROTOCOL.SubmitCommand`: `CreatePrimary`
  (deterministic ECC SRK) -> `PCR_Read` (PolicyPCR digest computed in
  software) -> `Create` (keyedhash sealed object) for seal; `Load` ->
  `StartAuthSession` -> `PolicyPCR` -> `Unseal` for unseal, returning
  `AXL_DENIED` when the measured state changed. The blob is opaque
  ciphertext the caller persists. Validated against swtpm
  (`test-tpm-seal-qemu.sh`); the shared TPM2 marshaling moved to an
  internal header (`src/tpm/axl-tpm-internal.h`). Gates SoftBMC's
  TLS-key-at-rest.

- **Auth-hardening primitives: PBKDF2, constant-time compare, SCRAM-SHA-256.**
  Three standalone (no-`AXL_TLS`) additions for password auth:
  `axl_pbkdf2_hmac_sha256` (RFC 8018, in `<axl/axl-digest.h>`, layered on
  `axl_hmac`); `axl_consttime_equal` (`<axl/axl-crypto.h>`) — OR-accumulate,
  no early exit, for every secret/MAC/token compare; and a new
  `<axl/axl-scram.h>` server-side **SCRAM-SHA-256** engine (RFC 5802 / 7677,
  plain `n,,`, no channel binding): `axl_scram_sha256_derive` (enrollment →
  `{salt, iterations, StoredKey, ServerKey}`, never the password) plus a
  two-step `axl_scram_server_first` / `axl_scram_server_final` whose
  serializable `AxlScramState` parks across the two HTTP requests of a login.
  The proof is verified in constant time; a wrong proof or nonce returns
  `AXL_DENIED` with no oracle. A matching client engine
  (`axl_scram_client_first` / `_final` / `_verify`, with `AxlScramClientState`)
  authenticates to a SCRAM server and verifies the server signature
  (mutual auth) — for a client tool / agt / tests. Both sides are pinned to
  the RFC 7677 `user`/`pencil` vector (byte-exact client-first, server-first,
  client-final incl. proof, and server-final) and RFC 7914 PBKDF2 vectors,
  plus a full client<->server round-trip; 25 unit assertions on both arches.
  Unblocks SoftBMC's SCRAM browser login.

- **`<axl/axl-hii.h>` — UEFI HII setup-form reader.** Enumerate the
  platform's BIOS-Setup form sets and get/read/write their questions
  without touching the raw HII protocols or decoding IFR. The module
  locates the HII database/string/config-routing protocols, exports every
  form package once, walks the IFR opcode stream into a cached typed model,
  and projects each setting as an `AxlHiiQuestion` (ONE_OF, CHECKBOX,
  NUMERIC, STRING — with per-type options / min-max-step / size). API:
  `axl_hii_available`, `axl_hii_formset_count`, `axl_hii_formset_get`
  (title, help, form-set GUID as an `AxlGuid`, and question count),
  `axl_hii_question_get`, `axl_hii_question_read`, `axl_hii_question_write`,
  `axl_hii_question_read_string`, `axl_hii_question_write_string`.
  Integer values read/write via `GetVariable`/`SetVariable` for EFI-backed
  stores, falling back to the config-routing/config-access path
  (`ExtractConfig`→`ConfigToBlock` / `BlockToConfig`→`RouteConfig`) for
  driver-private block stores; STRING questions use the `_string` pair,
  which converts the `CHAR16` field at the question's offset to/from UTF-8.
  The IFR struct
  layouts are byte-packed hand-written types in `axl-uefi-extra.h` (cast
  directly onto the raw firmware byte stream). Tested against live OVMF /
  AAVMF HII in QEMU (enumeration, a known form set's ONE_OF + NUMERIC
  projection, and a benign read→write→restore round-trip of the platform
  resolution setting). Unblocks SoftBMC's remote BIOS-Setup tab.

### Fixed

- **`run-qemu.sh` boots the UEFI Shell again on hosts without
  `uefiextract`.** A discovery rewrite (`ddcc63b6`) had reduced
  `find_shell_efi` to a `uefiextract`-only chain, so a host that lacks
  `uefiextract` staged no `EFI/BOOT/BOOTX64.EFI`; the disk boot option
  then failed and — when a NIC was attached via `--qemu-arg` — OVMF's
  IPv4/IPv6 PXE attempts timed out and starved the shell before
  `startup.nsh` ran, so the run hung until `--timeout`. Restored the
  system-package tier: `find_shell_efi` now searches the distro Shell
  paths (`/usr/share/edk2/ovmf/Shell.efi`,
  `/usr/share/edk2-shell/<arch>/Shell.efi`,
  `/usr/share/qemu/edk2-*-shell.efi`, …) before the `uefiextract` tier,
  so no external tool is needed where a distro ships a Shell. Fixes the
  QEMU smoke test for consumers (e.g. axl-utils) that pass a virtio-net
  NIC and a custom `--nsh`.

## 2.2.1 — 2026-06-21

### Fixed

- **`axl_console_mirror_inject_text` now maps the terminal Backspace byte
  (0x7f DEL) to UEFI backspace (0x08)**, so Backspace works in a browser-driven
  UEFI shell. xterm.js (and most terminals) send 0x7f for the Backspace key,
  but the decoder injected it as `UnicodeChar=0x7f`, which the shell ignores —
  backspace did nothing. It now remaps 0x7f→0x08 in the ASCII path, exactly as
  UEFI `TerminalDxe` does (the Delete *key* still arrives as the CSI `3~`
  escape and decodes to `SCAN_DELETE`, unaffected). Regression test:
  `inject_text: 0x7f (terminal Backspace) -> UEFI backspace 0x08` (a new test
  seam drives the real decoder without installing the mirror). SoftBMC
  RemoteShell needs no change.

- **crt0 now zeroes `.bss` itself — fixes garbage zero-init globals on firmware
  that doesn't zero NOBITS pages** (a regression from the `.bss`-as-NOBITS
  change). That change relied on the UEFI loader to zero-fill the new
  uninitialized `.bss` section, but the GCC crt0 never cleared it, so on
  firmware that hands back dirty `AllocatePages` memory every zero-initialized
  static booted with garbage — e.g. axl-input's `static MouseSource` →
  pointer/scroll stuck (the keyboard path, with different state, survived). The
  crt0 `_start` (the PE entry for every image — apps and drivers) now zeroes
  `[_bss, _bss_end)` before relocation and any C code; the loader's zero-fill is
  no longer relied upon. New firmware-independent guard `make check-bss-clear`
  (disassembles `_start`, asserts it clears both bounds) wired into CI — it
  fails deterministically if the clear is ever removed, unlike the boot probe
  which only reflects one firmware's behavior. This also closes the real-HW
  caveat noted on the original `.bss` change: correctness no longer depends on
  loader zero-fill.

- **`axl_input_attach_mouse` now delivers a virtual / BMC remote-console
  pointer's motion and scroll wheel.** It bound a single `EFI_SIMPLE_POINTER`
  via `axl_input_locate_physical_pointer`, which deliberately *skips*
  `gST->ConsoleInHandle` — but that is exactly where a virtual pointer
  (`axl_virtual_pointer_*`, `also_simple`) and a BMC remote-console mouse
  publish, so `axl_virtual_pointer_scroll()` and relative motion never reached
  an `attach_mouse` consumer (zero `AXL_INPUT_MOUSE_WHEEL` / `MOUSE_MOVE`
  events), even though the AbsolutePointer/`attach_touch` twin worked.
  `attach_mouse` now binds **every** SimplePointer handle **ConsoleInHandle
  first** (`collect_pointers`, the same model `attach_touch` already used),
  registers a `WaitForInput` source per handle, and re-resolves each handle's
  interface per dispatch; `detach_mouse` removes them all. Unblocks SoftBMC
  RemoteKvm mouse-wheel and AGT app wheel support. Regression:
  `test_virtual_pointer_e2e_mouse_wheel`.

### Changed

- **Produced `.efi` images now carry `.bss` as a real uninitialized PE
  section** instead of folding it into `.data`. The linker scripts
  historically merged `.bss`/`COMMON` into the file-backed `.data` output
  section (a stale "the EFI loader doesn't like a .bss section" workaround),
  so every zero-initialized global was materialized as literal zero bytes in
  the image — an N-byte static array added N bytes to the `.efi`. `.bss` is
  now its own NOBITS output section emitted (via `objcopy -j .bss`) as an
  `IMAGE_SCN_CNT_UNINITIALIZED_DATA` section with `SizeOfRawData == 0`; the
  UEFI loader allocates and zero-fills it at load. Bss-heavy binaries shrink
  for free (an 8 MiB-static-array probe: 8.5 MB → ~110 KB; `AxlTestNet`
  −317 KB), with no change to typical small-bss binaries and no per-tool
  discipline needed. Validated on OVMF + AAVMF (both arches): a probe asserts
  the section is zero-initialized and writable at runtime, and the full unit
  suite passes (6964/6964) since every binary uses the new layout.
  Regression: `test-bss-probe-qemu.sh` (size ceiling + boot).

## 2.2.0 — 2026-06-18

### Added

- **Text-console mode enumeration + selection** (`<axl/axl-console.h>`) — the
  surface the UEFI Shell's `mode` command exposes, and the graphics-free peer
  of the AxlGfx display-mode API. `axl_console_text_mode_count`,
  `axl_console_text_query_mode`, `axl_console_text_current_mode`,
  `axl_console_text_find_mode`, `axl_console_text_max_mode`, and
  `axl_console_text_set_mode` enumerate the active console's character-cell
  geometries (80x25, 100x31, ...) and switch between them, returning geometry
  as `AxlConsoleTextMode {index, columns, rows}`. Robustness matches and
  exceeds the GOP mode API: the signed `MaxMode`/`Mode` fields are guarded (a
  non-positive count clamps to 0; an unset current mode `-1` or an
  out-of-range current mode is surfaced as `AXL_ERR`, never a bogus index),
  and the inventory-walking `find`/`max` helpers skip modes whose `QueryMode`
  legally fails — which real OVMF/AAVMF exercise (their graphics console
  reports an in-range text mode the firmware doesn't support). Verified by a
  live enumerate + switch + restore round-trip under a virtual GPU
  (`test-console-text-mode-qemu.sh`) on both arches; the `-nographic` unit
  suite locks the enumerate + NULL-arg + bounds contract.
- **`axbench` — AP-pool benchmark tool** (`tools/axbench.c`). Measures
  `AxlTaskPool` (Application-Processor offload) vs the BSP across 8 scenarios
  — topology, pool spin-up, dispatch latency, a compute-bound break-even
  sweep, a granularity sweep, a bandwidth-bound (box-blur) sweep,
  BSP-participates, and a summary verdict — adapting to the worker count and
  writing the report to stdout or a file. Ctrl-C aborts cleanly (the
  orchestration loops poll the shell break and tear down the AP workers + bench
  buffers via an `axl_atexit` hook; `test-axbench-ctrlc-qemu.sh`). Real-HW
  validated on a dual-socket 96-core box (W=95): 192 ns dispatch, compute-bound
  ~95x at 99% of the worker ceiling, bandwidth-bound NUMA-capped at ~9x. The
  decision it informed lives in `docs/AXL-Concurrency.md` ("AP offload").

### Fixed

- **`AxlTaskPool` torn-read race** in `axl_task_pool_available()` /
  `axl_task_pool_submit()`. The slot's `task`/`done`/`running` flags were read
  as three separate volatile loads, so a worker completing concurrently
  (`done` 0→1 then `running` 1→0) between the `done` and `running` reads made a
  just-completed slot read as idle — `available()` over-reported and `submit()`
  could clobber an unreaped completion, dropping a task and hanging the caller's
  wave (observed on a 95-AP machine). The three flags are now one atomic `state`
  word (FREE/SUBMITTED/DONE), so the read is never torn: `available()` is exact
  and `submit()` cannot clobber. Regression: `test-task-pool-mp-qemu.sh`
  (QEMU `-smp 4`, 4000 waves).
- **`AxlTaskPool` completion-store ordering race + `axl_task_pool_done()`
  predicate** — a worker's result store could become visible after its
  done-flag, and `done()` could report a mid-execution slot as finished; both
  are now fenced/ordered correctly.

## 2.1.0 — 2026-06-18

### Added

- **Launch the firmware-embedded UEFI Shell from a Firmware Volume** — present
  a real UEFI Shell with no `Shell.efi` staged on any filesystem.
  **`axl_shell_launch_fv(load_options, &exit)`** (`<axl/axl-shell.h>`) locates
  the platform's built-in ShellPkg Shell in a readable FV and runs it in the
  foreground (same blocking contract as `axl_shell_launch`).
  **`axl_shell_locate()`** reports where a Shell is available —
  `AXL_SHELL_FILE` (a staged `Shell.efi`), `AXL_SHELL_FIRMWARE` (FV-embedded),
  or `AXL_SHELL_NONE` — without launching, for a consumer's availability flag.
  The reusable primitive underneath, **`axl_image_run_fv_file(name_guid, args,
  &exit)`** (`<axl/axl-image.h>`), loads + runs any
  `EFI_FV_FILETYPE_APPLICATION` from a Firmware Volume by its FFS file name
  GUID. The Shell search matches both `gUefiShellFileGuid`
  (`7C04A583-…`, how OVMF/AAVMF and most platform FDFs name the embedded Shell)
  and the ShellPkg `Shell.inf` FILE_GUID (`EA4BB293-…`). Verified under
  OVMF/AAVMF (both embed the Shell as an FV application): the FV Shell launches
  and holds the foreground while a background HTTP server keeps serving off the
  driver tick. **Note:** the FV file name GUID is `gUefiShellFileGuid`, *not*
  the `Shell.inf` module GUID a standalone `Shell.efi` binary carries — the
  launcher matches both so it works regardless of how the firmware embeds it.
- **IP4Config2-free network bring-up** — `axl_net_init` / `axl_net_auto_init`
  now transparently fall back when the firmware lacks
  `EFI_IP4_CONFIG2_PROTOCOL` (some OEM laptops, e.g. HP, ship a full
  SNP/MNP/IP4/TCP4 + `Dhcp4ServiceBinding` stack but not the IP4Config2 policy
  layer). The ladder: IP4Config2 → `EFI_DHCP4_SERVICE_BINDING`
  (CreateChild→Configure→Start, child kept alive to hold the lease) →
  `EFI_PXE_BASE_CODE_PROTOCOL.Dhcp` (last resort). The leased address is cached
  so `axl_net_get_ip_address` / `axl_net_get_dhcp_lease` report it without
  IP4Config2. **`axl_net_last_config_method()`** (new) returns which rung
  succeeded (`AxlNetConfigMethod`: IP4CONFIG2 / DHCP4_SB / PXE_BC / NONE).
  One-shot, in-process scope (matches SoftBmcDiag, the tool this lets netcfg
  replace); durable cross-process config without IP4Config2 would need a
  resident driver. The Dhcp4-SB/PXE paths are real-hardware-only — OVMF always
  provides IP4Config2, so QEMU/CI can't trigger them.
- **`axl_net_takeover_if_no_snp()`** (`<axl/axl-net.h>`) — orchestrated NIC
  takeover, gated on zero SimpleNetwork handles: a no-op (returns AXL_OK) when
  the firmware already exposes SNP, so it can't destroy a working stack; only
  when SNP is absent does it load staged drivers and, if still absent,
  disconnect the firmware drivers from network-class PCI controllers and
  rebind. Added `EFI_PXE_BASE_CODE_PROTOCOL` to the generated UEFI headers.

### Changed

- **Produced `.efi` images now advertise NX-compatibility** (the `NX_COMPAT`
  bit in the PE `DllCharacteristics`). The images were already linked W^X-clean
  (R-X `.text`, RW non-executable `.data`); `pe-set-debug` now sets the bit so
  firmware that enforces memory protection — the norm under Secure Boot —
  applies it instead of warning on or rejecting the image. No source or
  linker-script change; signing remains a downstream step. New `make
  check-nx-compat` gate (`scripts/check-pe-nx.py`, wired into CI) asserts the
  bit on a representative app + driver; `libaxl.a` now depends on the PE
  post-processor so a `pe-set-debug` change relinks every dependent `.efi`.

### Added

- **RTC-write API: `axl_time_set_realtime()` and `axl_time_set_unix()`**
  (`<axl/axl-time.h>`) — the write counterpart to `axl_time_realtime()`, over
  `EFI_RUNTIME_SERVICES.SetTime`. `axl_time_set_realtime` programs an
  `AxlRealtime` (fields interpreted identically to the read path, including the
  `AXL_TIME_TZ_UNSPECIFIED` sentinel and the daylight flag);
  `axl_time_set_unix` is the ergonomic NTP path — it splits Unix seconds (UTC)
  to a calendar date and writes the RTC as UTC, rejecting pre-epoch and
  beyond-year-9999 input up front. Backend-neutral via a new
  `axl_backend_set_time`. Round-trip QEMU test: `test-time-qemu.sh` (sets a
  known calendar time and a known Unix instant, reads each back via
  `axl_time_realtime`, and restores the clock). Unblocks SoftBMC's Time/NTP
  clock-set routes.

- **MAC-keyed DHCP-lease accessor: `axl_net_get_dhcp_lease_by_mac()`**
  (`<axl/axl-net.h>`) — the robust multi-NIC counterpart to
  `axl_net_get_dhcp_lease(nic_index)`. The index form resolves the NIC via the
  IP4Config2 handle buffer (a different index space than
  `axl_net_list_interfaces` / `axl_net_get_link_stats`, which index
  SimpleNetwork) and clamps an out-of-range index to handle 0, so a list-index
  lookup can return the wrong NIC's lease on multi-NIC hosts. The by-MAC form
  correlates IP4Config2 to the NIC by its SimpleNetwork MAC — the same way
  `axl_net_list_interfaces` already resolves IPv4 — and returns AXL_ERR (no
  clamp) for an unknown MAC. The `nic_index` form's doc now carries an explicit
  index-space warning. Round-trip coverage in `test-netdiag-qemu.sh` (by-MAC
  lease equals the index-0 lease byte-for-byte; unknown MAC -> AXL_ERR).

## 2.0.1 — 2026-06-17

### Fixed

- **A large single HTTP GET (a whole multi-MB body in one `axl_http_get`) no
  longer fails/wedges** (regression in v2.0.0). When the sync client started
  wrapping the async core, the async receive path capped a Content-Length
  response **body** at 1 MiB, so a ~1 MB single GET — e.g. `gBS->LoadImage`
  reading a whole `.efi` over an AxlFsProvider-over-HTTP mount — returned
  `AXL_ERR` mid-body, wedging the caller's read loop. The async core now
  pre-reserves the response buffer to exactly the declared Content-Length in one
  allocation (mirroring the pre-v2.0.0 path) and lets the body grow to its full
  size, bounded only by a generous 256 MiB OOM-by-declaration ceiling; the old
  1 MiB constant now correctly guards only header accumulation. Also hardened the
  TLS receive path to complete a body even when the server coalesces the final
  TLS record and the close-notify alert into one TCP segment. Regression test:
  `test-http-async-qemu.sh` now GETs a 1.5 MiB body in one call (http + https)
  and verifies it byte-for-byte. Reported by the axl-webfs mount driver.

- **A raised-TPL sync HTTP GET with a `Connection: close` response no longer
  leaks the socket** (pre-existing since v2.0.0). When the sync client wraps the
  async core, the per-request connection drop ran `axl_tcp_close` from inside the
  ephemeral loop's own dispatch; the async close registered a completion event on
  that loop, which is freed the moment the request returns — so at a raised TPL
  (the `gBS->LoadImage`-over-HTTP context, where the firmware notify is starved)
  the close never finalized, orphaning a loop source and leaking the socket +
  close context. `axl_tcp_close`'s synchronous fallback now completes the close
  **loop-free** (drives `tcp4->Poll()` + polls the close event directly) whenever
  it is reached from inside a loop callback, instead of spinning up a nested
  `axl_loop_new()` — which both leaked the source and would re-introduce the
  nested-loop re-entrancy warning the async model removed. The genuine async
  close path (a persistent service loop) is unchanged; it drains between pump
  ticks. Regression test: `test-http-async-qemu.sh` asserts a raised-TPL sync GET
  leaves no orphaned loop source and no `AxlMem` leak.

- **ATA/SATA SMART + IDENTIFY no longer fail intermittently from a deep call
  stack** (`<axl/axl-ata.h>`, new in 2.0.0). `ata_exec()` aligned the data
  buffer to the controller's `Mode->IoAlign` but passed the command (`Acb`) and
  status (`Asb`) blocks as raw stack pointers. EDK2's
  `EFI_ATA_PASS_THRU_PROTOCOL.PassThru` (AtaAtapiPassThru) requires **all three**
  buffers to satisfy `IoAlign` and rejects an unaligned one with
  `EFI_INVALID_PARAMETER` before the device is reached — so whether
  `axl_ata_identify` / `axl_ata_smart` / `axl_ata_self_test_start` worked
  depended on the caller's stack depth: a shallow caller (`smart` CLI) was
  aligned by luck, a deep one (an HTTP request handler several frames down)
  failed. The command/status/data buffers are now all bounced through
  `IoAlign`-satisfying allocations. No API change. Regression test:
  `axl-test-ata.c` drives `_axl_ata_exec` against a fake pass-thru with a
  deliberately misaligned caller `Acb`/`Asb` and asserts the issued packet's
  three buffers are all `% IoAlign == 0`. Reported by the SoftBMC storage module.

## 2.0.0 — 2026-06-16

### Added

- **Storage health — AxlAta, AxlScsi, and the AxlSmart rollup**
  (`<axl/axl-ata.h>`, `<axl/axl-scsi.h>`, `<axl/axl-smart.h>`): Phases 2-4 of
  the storage-access family AxlNvme opened (`docs/AXL-Storage-Design.md`),
  completing `smartctl`-for-UEFI across every transport. **AxlAta** reads
  ATA/SATA identity + health over `EFI_ATA_PASS_THRU_PROTOCOL`: enumerate
  devices (`axl_ata_next`), `axl_ata_identify`, `axl_ata_smart` (the pass/fail
  verdict, temperature, power-on hours, reallocated sectors), the off-line
  `axl_ata_self_test_start` / `_result`, and a raw `axl_ata_passthru`.
  **AxlScsi** does the same over `EFI_EXT_SCSI_PASS_THRU_PROTOCOL`
  (`axl_scsi_inquiry`, `axl_scsi_read_capacity`, `axl_scsi_health`, raw
  `axl_scsi_passthru`). **AxlSmart** is the synthesis: `axl_storage_next` walks
  NVMe controllers, then ATA/SATA, then SCSI back-to-back, and `axl_smart_health`
  reports each as one normalized `AxlSmartHealth` (`axl_storage_get_location`
  gives a stable per-transport key). Each typed reader delegates to pure
  decoders (`axl_ata_decode_*` / `axl_scsi_decode_*` / `axl_smart_from_*`),
  unit-tested against spec-faithful buffers with no device; absent fields carry
  documented sentinels, never guesses. Read-and-health only. The `smart` tool is
  a thin renderer over it.

- **Driver / device / protocol discovery** (`<axl/axl-driver-info.h>`) — the
  UEFI Shell `drivers` / `devices` / `dh` / `devtree` views as a read-only API,
  the companion to lifecycle-authoring `<axl/axl-driver.h>`. Answers the
  recurring "the NIC driver is on the box but unbound and I can't find it"
  question. `axl_driver_list_loaded` enumerates loaded DriverBinding drivers;
  `axl_handle_name` / `axl_protocol_guid_name` / `axl_net_protocol_name` name
  handles + protocol GUIDs; `axl_pci_to_handle` + `axl_pci_driver_bound` map a
  PCI function to its controller and report what manages it; `axl_driver_bind`
  does a targeted ConnectController; and `axl_handle_list` / `_protocols` /
  `_drivers` / `_children` / `_parents` are the handle/protocol enumeration
  behind a Devices tab + parent/child devtree walk. One fixed-buffer truncation
  contract (NULL to count; `count > cap` signals truncation). No EDK2 types in
  the API.

- **AxlConsoleMirror — real-Shell remote console** (`<axl/axl-console-mirror.h>`)
  — wrap the firmware console (`gST->ConIn`/`ConOut`/`StdErr`) so a loop-owning
  app can host the real UEFI Shell (or any console app) mirrored to + driven
  from a remote terminal, including full-screen apps like `edit`.
  `axl_console_mirror_install` swaps in wrappers that emit console output as a
  terminal byte stream (UTF-8 + ANSI/VT) to a caller sink and push injected
  input into the key queue; `axl_console_mirror_inject_key` / `_inject_text`
  (the latter decodes xterm/VT escapes into UEFI keys), `_set_size`, `_reset`.
  The physical console keeps working in parallel; the mirror creates no pump
  (drive the loop in the background while the foreground app blocks). The
  reusable firmware surgery — the sink-to-WebSocket bridge + RBAC are the
  consumer's.

- **AxlShell + generic foreground launch** (`<axl/axl-shell.h>`,
  `<axl/axl-image.h>`) — `axl_image_run(path, args, &exit_code)` runs any
  blocking UEFI app in the foreground and returns its exit code;
  `axl_shell_launch(&exit_code)` is the Shell-specific policy over it (locate
  `Shell.efi` across the conventional paths, run with `-nostartup` so a child
  Shell from `startup.nsh` doesn't recurse). Pairs with AxlConsoleMirror to put
  the real Shell behind a remote terminal.

- **`axl_net_ping_ex` — TTL / Don't-Fragment ICMP probes** (`<axl/axl-net.h>`) —
  one ICMP echo with explicit `ttl`, `dont_fragment`, and `payload_len`,
  returning an `AxlPingResult` that classifies the reply (echo-reply /
  time-exceeded / unreachable / frag-needed / no-reply), the responding hop, the
  RTT, and a next-hop MTU. The building block for traceroute (increment TTL) and
  path-MTU discovery (DF + large payload). The multi-hop / MTU reply types need
  a real router, so they appear only on hardware.

- **Network diagnostics — SNTP, ARP cache, link stats** (`<axl/axl-net.h>`) —
  `axl_sntp_query` gets the time from an SNTP/NTP server over UDP (RFC 4330,
  Unix seconds + local-RTC offset); `axl_net_arp_list` reads the firmware IPv4
  neighbor cache (`arp -a`); `axl_net_get_link_stats` reports a NIC's media/link
  state from SimpleNetwork (`link_up` authoritative; speed/duplex best-effort).

- **`axl_net_resolve_ptr` — reverse DNS** (`<axl/axl-net.h>`) — the reverse of
  `axl_net_resolve`: the `in-addr.arpa` PTR lookup for an IPv4 over DNS4. "No
  PTR record" is a normal negative (`AXL_ERR`), matching the forward direction.

- **`axl_net_get_dhcp_lease` — the active DHCP lease view** (`<axl/axl-net.h>`)
  — read a NIC's live IP4Config2 config (address, mask, gateway, resolvers) into
  an `AxlDhcpLease`. A purely local synchronous read with no round-trip, and it
  persists across app exits (IP4Config2 is a resident DXE driver). A static-policy
  or unleased NIC returns `AXL_ERR`. Lease lifetimes / granting server / domain
  option are out of scope (IP4Config2 discards them on apply).

- **Static-IP / DNS / hostname config layer** (`<axl/axl-net.h>`) — the ifconfig
  policy group for an on-box network UI: `axl_net_set_dns` programs the
  IP4Config2 resolver list (works on static + DHCP NICs); `axl_net_set_hostname`
  / `axl_net_get_hostname` persist a hostname to an AXL non-volatile variable
  (UEFI has no firmware hostname — this is the single source of truth an on-box
  UI shares); and `axl_net_wait_ip_settled` polls IP4Config2 until an address
  change actually takes (the diagnostic-correct replacement for a blind sleep,
  with a strong "equals these octets" check that closes the read-back-old-IP
  race).

- **NIC driver-selection substrate** (`<axl/axl-net.h>`) — the "my NIC needs a
  different driver" toolkit. `axl_net_get_driver_info` resolves, by MAC, which
  driver image is bound to a NIC, at which layer (NII3.1 / NII / SNP), and the
  NIC's stable PCI/USB location. `axl_net_list_available_drivers` enumerates the
  NIC drivers staged under `drivers/<arch>/` on every mounted volume.
  `axl_net_try_driver` loads + starts one driver, connects the stack, and
  reports the MACs that newly came up — rolling the image back out on failure so
  the next candidate starts clean (try iPXE last). `axl_net_connect_stack`
  exposes the global ConnectController + per-SNP reconnect (for ARM64 firmware
  that doesn't auto-connect).

- **WebSocket per-connection API** (`<axl/axl-http-server.h>`) —
  `axl_http_server_add_websocket_ex` registers an endpoint with the richer
  `AxlWsConnHandler`, which receives the `AxlWsConn` each event is for: per-client
  reply (`axl_ws_send`), identity captured at upgrade (`axl_ws_conn_auth`), peer
  address (`axl_ws_conn_peer`), per-connection state (`axl_ws_conn_set_user_data`
  / `_user_data`), explicit `axl_ws_conn_close`. `AXL_WS_CONNECT` fires after the
  101 (a greeting is valid) and may reject the upgrade (return `AXL_ERR`); the
  upgrade is gated by the route's auth flags. Replaces the broadcast-only
  `AxlWsHandler` when a consumer must address individual clients.

- **Serial byte I/O** (`<axl/axl-serial.h>`) — the read/write peer of the serial
  *enumeration*: `axl_serial_open`, `axl_serial_set_mode` (baud / framing /
  timeout), `axl_serial_write` / `axl_serial_read` (read is non-blocking; "no
  bytes" is not an error), `axl_serial_read_async` (a loop-integrated polling
  receive delivering bytes to a callback), `axl_serial_close`. The first time
  AXL moves bytes over a serial port (the enumeration readers stay
  descriptor-only).

- **`AxlStatus` gains richer, mappable failure codes + EFI translators**
  (`<axl/axl-macros.h>`, `<axl/axl-efi-status.h>`) — `AXL_INVALID`,
  `AXL_NOT_FOUND`, `AXL_DENIED`, `AXL_UNSUPPORTED`, `AXL_NO_RESOURCES`,
  `AXL_IO_ERROR` (−4..−9) give a blessed vocabulary for consumers that need to
  distinguish or translate outcomes (e.g. a status→HTTP map) without coupling to
  `EFI_*`. Additive: `AXL_ERR` remains the generic catch-all and any negative is
  still failure. Two `static inline` translators ship alongside —
  `axl_status_to_efi` / `axl_status_from_efi` — for a driver/protocol boundary
  returning or consuming an `EFI_STATUS`; both are lossy by design (the enums are
  deliberately not numerically aligned, so the generic bucket doesn't
  round-trip).

- **SMBIOS Type 17 exposes form factor, widths, and rank**
  (`<axl/axl-smbios.h>`) — the memory-device record gains `form_factor` (e.g.
  9 = DIMM, 0x0D = SODIMM), `total_width` (data + ECC bits), `data_width` (data
  bits), and `rank`. The 0xFFFF "unknown" width is normalized to 0. Additive —
  existing fields unchanged.

- **Virtual pointer + scroll-wheel injection** (`<axl/axl-input.h>`) —
  `axl_virtual_pointer_install(&vp, cfg)` publishes a synthetic
  `EFI_ABSOLUTE_POINTER_PROTOCOL` (and, with `cfg.also_simple`, a relative
  `EFI_SIMPLE_POINTER_PROTOCOL`) the caller drives:
  `axl_virtual_pointer_inject(vp, x, y, buttons)` reports absolute motion +
  buttons (clamped to the configured range, default = the active GOP resolution
  so an RFB/VNC client maps 1:1), `axl_virtual_pointer_scroll(vp, dy)` injects
  vertical wheel notches (needs `also_simple`), `axl_virtual_pointer_uninstall`
  restores the console. Singleton. Lets a headless remote-KVM consumer drive the
  firmware Setup browser with a mouse.

- **`axl_tcp_connect_timeout` — bounded connect-phase wait** (`<axl/axl-tcp.h>`)
  — the timeout-aware form of `axl_tcp_connect_via`: bound the SYN/handshake with
  an explicit `connect_timeout_ms` instead of the fixed ~10 s, so an unreachable
  host doesn't stall the loop for ten seconds. The timeout is an AXL-side
  deadline that fires on the loop and cancels the connect; `axl_tcp_connect` /
  `_via` are this call with `connect_timeout_ms == 0` (the 10 s default). The
  HTTP client's connect phase uses it too.

### Changed

- **`<axl.h>` is now uefi-free — `AXL_APP` / `AXL_DRIVER` / `AXL_SERVICE_DRIVER`
  emit AXL-native entry points.** The umbrella previously pulled
  `<uefi/axl-uefi.h>`, leaking `EFI_STATUS` / `EFI_*` into every consumer — only
  because the entry-point macros expanded to EFI types. They are rewritten in
  AXL-native types (`AxlEfiStatus`, `AxlHandle`, `AxlSystemTable *`, `AXLAPI`),
  all binary/ABI-compatible with their EFI peers, so the emitted firmware entry
  symbols are byte-for-byte identical and nothing about loading or booting
  changes. **Consumer note:** an app `main` body that referenced the EFI types
  the umbrella used to leak must now include `<uefi/axl-uefi.h>` itself — the
  public API never exposed them; the incidental leak just let some code compile
  without the include.

### Fixed

- **A WebSocket broadcast burst over TLS no longer desyncs the stream.**
  `axl_tls_write_async` ran `mbedtls_ssl_write` (which advances the TLS sequence
  number) before the one-send-in-flight `axl_tcp_send_async`, so a second
  back-to-back broadcast was encrypted then dropped — leaving the TLS state ahead
  of the bytes on the wire and wedging the connection (deterministic on a single
  console keystroke fanning out to ≥3 broadcasts). `axl_tls_write_async` now
  returns `AXL_BUSY` before encrypting if a send is in flight, and a
  per-connection outbound FIFO serializes all outbound WS frames (broadcast /
  `ws_send` / PONG), enqueuing pre-encryption so a drop-on-overflow can't desync.

- **A WebSocket teardown no longer wedges a driver-tick loop.** The WS frame
  handlers did *synchronous* sends (the `WS_OP_CLOSE` echo, a PONG, an
  `axl_ws_conn_close`), each spinning a nested ephemeral `AxlLoop` that can't
  progress at the raised TPL of an `axl_loop_attach_driver` tick — an infinite
  spin. PONGs now send asynchronously and the redundant CLOSE echo is dropped
  (the TCP FIN conveys the close).

- **Inbound WebSocket frames are no longer dropped over TLS, and `AXL_WS_CONNECT`
  fires after the 101.** A WS upgrade over HTTPS could swallow the client's
  frames, and the connect event fired before the 101 was sent (so a greeting
  from it was lost). The TLS path now delivers inbound frames and defers CONNECT
  until the 101 is on the wire (with CONNECT/DISCONNECT correctly paired on the
  deferred-connect / failed-101 paths).

- **The WebSocket 101 handshake now sends `Connection: Upgrade`** (RFC 6455).
  The upgrade response omitted the header, which strict clients and proxies
  require to complete the switch.

- **AxlAta no longer drops every directly-attached SATA device.** The ATA
  enumeration skipped devices on a controller port directly (the common
  non-port-multiplier case), so `axl_ata_next` returned nothing on ordinary SATA
  disks.

### Changed

- **The sync UDP API (`axl_udp_send`, `axl_udp_sendrecv`) now wraps the async
  cores** (`axl_udp_send_async` / `axl_udp_recv_async`) on a private event loop,
  for the same one-I/O-implementation consistency as the HTTP/TCP sync paths —
  removing the duplicate transmit-token building and fragment-gathering. A
  raised-TPL Poll tick drives the socket while the loop blocks (the standalone
  `_axl_udp_wait` helper this replaced is deleted). Behavior is preserved
  (datagram truncation to the caller's buffer, timeouts); one refinement: a sync
  send now respects the socket's one-send-in-flight state.

- **The sync HTTP client (`axl_http_get/post/put/delete/request`) now wraps the
  async core** (one HTTP I/O implementation): each spins a private event loop,
  runs `axl_http_*_async`, and harvests the response, instead of the old
  standalone blocking `do_request`. Behavior is preserved (redirects, chunked
  vs Content-Length, keep-alive, stale-connection retry, source.ip pinning) and
  the sync calls still progress at a raised TPL (a Poll tick drives the client's
  socket while the ephemeral loop blocks). The streaming variant
  (`axl_http_request_streaming` / `_stream_file`) keeps its own I/O — there is
  no async streaming peer. One **behavior refinement**: `timeout.ms` is now an
  **idle/per-phase** bound (re-armed on progress: connect, handshake, send, each
  recv) rather than a whole-operation ceiling — this preserves the old per-op
  semantics so a slow-but-steadily-progressing large transfer no longer trips a
  fixed deadline. Both the sync streaming path and the async core now share one
  overflow-safe request-header builder, which also **retired a latent
  stack-overflow** in the old `do_request` builder (the unsafe `len +=
  axl_snprintf(buf + len, cap - len, ...)` idiom on a 2 KB stack buffer; same
  class as the heap overflow the async builder fixed). No public API change.

### Fixed

- **HTTPS now works when the server is driven by a resident event loop**
  (an AxlService / DXE driver-tick loop via `axl_loop_attach_driver`),
  not only a top-level `axl_loop_run`. The TLS server handshake was
  synchronous — it read with `axl_tcp_recv` and sent the close_notify
  (`axl_tls_free`) with `axl_tcp_send`, each of which spins a nested
  ephemeral `AxlLoop`. A nested loop cannot make progress at the raised
  TPL of a driver-tick dispatch, so the handshake never produced a
  ServerHello (curl hung, exit 28); and the ephemeral loop's source ids
  collided with the outer loop's, silently killing the listener's accept
  source after the first connection (the `adbf5461` hazard, re-exposed at
  close). The accept callback now drives the handshake asynchronously on
  the server's own loop via the new `axl_tls_handshake_async` (recv staged
  + handshake output sent async), and `axl_tls_free` no longer performs a
  blocking close_notify send (the advisory shutdown alert is generated but
  not transmitted — HTTP framing plus the TCP FIN convey the close). Plain
  HTTP was unaffected. Regression: `test-https-driver-qemu.sh` (AxlTestNet
  `serve-tls-driver` — HTTPS under `axl_loop_attach_driver`); the
  `axl_loop_run` path (`test-https.sh`) and the shared-loop multi-server
  case (`test-http-multi-qemu.sh`) still pass. Reported by the axl-webfs
  `serve --tls` resident driver.

- **HTTP bodies larger than one TLS record (16 KiB) now transfer over
  HTTPS instead of dropping the connection.** Three distinct bugs each
  truncated or dropped any body that spanned more than one TLS record
  (curl `rc=52`), in both directions and both transfer encodings:
  (1) **request read** — TLS ciphertext was decrypted in place in the
  same buffer that held the plaintext, so when one TCP read carried the
  tail of one record plus the start of the next, decrypting the first
  record's plaintext clobbered the next record's not-yet-consumed
  ciphertext; reads now stage ciphertext in a dedicated buffer kept
  separate from every plaintext buffer. (2) **response write** —
  `axl_tls_write` / `axl_tls_write_async` issued a single
  `mbedtls_ssl_write`, which emits at most one record, so a response
  body over 16 KiB failed; the write now loops over records (the async
  path accumulates them into one send). (3) **chunked decoding** — a
  chunk whose data exceeded one receive buffer had its continuation
  misparsed as a new chunk size-line; the decoder now carries the
  in-progress chunk's remaining data length and trailing-CRLF state
  across receives. Reported by the SoftBMC port (VirtualMedia image
  uploads over HTTPS). Extends the single-segment fix in the previous
  release.

- **TLS upload no longer deadlocks when a TCP segment carries multiple
  records.** A streaming-upload `PUT` over HTTPS with both
  `Transfer-Encoding: chunked` and `Expect: 100-continue` (what `curl -T -`
  sends by default) hung the client (curl rc=28). `on_conn_data` decrypted
  exactly one TLS record per TCP read, then re-armed a transport recv — but
  a single segment can carry several records (a chunked body's data chunk +
  its `0\r\n\r\n` terminator), so the buffered terminator was never drained
  and the server waited forever on bytes that had already arrived.
  `axl_tls_read`-based reads now drain every buffered record (new
  `axl_tls_pending`) before idling on the transport: the connection
  receive loop iterates over all records a segment yields and owns a single
  re-arm once the TLS buffer empties. As a side effect a TLS record split
  across TCP reads is now reassembled rather than dropping the connection.
  Plain HTTP was unaffected (one read = one segment) and is unchanged.
  Reported by the SoftBMC port (`/dav` over HTTPS).

- **Empty-body responses now carry `Content-Length: 0` on keep-alive
  connections.** A response with no body but a body-permitting status —
  notably `201 Created` from WebDAV `PUT`/`MKCOL`/`MOVE`/`COPY`, and an
  empty `200` from `OPTIONS` — was sent with neither `Content-Length`
  nor `Transfer-Encoding`, so a keep-alive client (davfs2, Finder,
  Explorer, rclone) blocked waiting for a body that never arrived. It
  only worked under `Connection: close` (EOF-delimited). `send_response`
  now emits `Content-Length: 0` for any body-less, non-streaming
  response whose status permits a body (everything except 1xx / 204 /
  304), skipping it when the handler already set its own `Content-Length`
  (a HEAD reports the entity length with an empty body — the two must
  not collide). Reported by the SoftBMC port (`/dav` over keep-alive
  HTTPS).

- **A WebDAV PUT to a read-only mount now returns 405, not 500.** The
  upload framework forced 500 on any chunk-handler abort, ignoring a
  status the handler had set — so a PUT *with a body* to a mount whose
  `write_open` is NULL got 500 while an empty-body PUT correctly got
  405. The chunk-abort path now preserves a handler-set status (default
  500 only if untouched), matching the clean-EOF path, and the WebDAV
  PUT handler sets 405 for a NULL `write_open`.

- **Multiple `axl_http_server` instances on one `AxlLoop` now each
  dispatch.** A second server on a shared loop (e.g. a plain HTTP:80
  redirect alongside a TLS HTTPS:443 server) would bind and accept TCP
  but never produce a response once the first (TLS) server had handled a
  connection. Root cause: the synchronous `axl_tcp_recv` used by the TLS
  handshake registers its cancel source on an ephemeral loop; on the
  completion path the sock kept that stale source id after the ephemeral
  loop was freed, and a later `axl_tcp_close` removed the id from the
  sock's (now restored to the shared) loop — deleting whatever source
  shared that id, which was the second server's accept source. The sync
  `axl_tcp_recv` / `axl_tcp_send` wrappers now clear the per-op source
  ids after the ephemeral loop is freed (mirroring the accept/connect
  wrappers). Reported by the SoftBMC port (HTTPS + HTTP-redirect).

### Added

- **Async HTTP client — `axl_http_get_async` / `axl_http_post_async`**
  (`<axl/axl-http-client.h>`): the loop-integrated peers of the sync
  `axl_http_get` / `axl_http_post`. The whole request (DNS resolve, TCP
  connect, TLS handshake, send, receive, redirects) runs as events on a
  caller-supplied `AxlLoop` with **no nested ephemeral loop**, so it is safe
  to issue from inside a loop callback or a resident driver-pump tick at
  raised TPL (`axl_loop_attach_driver`) — where the sync calls nest a loop
  and trip the synchronous-wait re-entrancy warning. Contract: returns
  `AXL_OK` ⇒ the callback fires later (never re-entrantly); `AXL_BUSY` if a
  request is already in flight on the client (one in flight per client —
  separate clients for concurrency); any other error ⇒ the callback does not
  fire. The callback owns the response (non-2xx is success with a response);
  `cb == NULL` is fire-and-forget. The body is borrowed until the callback
  fires. https requires `axl_tls_init()`. Internally this is now the single
  HTTP I/O implementation that the sync API will wrap (Option A) in a
  follow-up. TLS is reached only through the strippable ops vtable, so a
  plain-HTTP consumer still strips mbedTLS. Peer of the new
  `axl_net_resolve_async` (the sync `axl_net_resolve` already wraps it).
  Driven by `test-http-async-qemu.sh` (GET + POST, http + https, issued from
  a raised-TPL driver tick, asserting zero re-entrancy warnings). Implements
  Items 2–3 of `docs/AXL-Loop-Reentrancy-Plan.md`; tracker in
  `docs/AXL-Async-HTTP-Plan.md`.

- **`AXL_DEBUG_ASSERT` — debug-build invariant guards** (`<axl/axl-debug.h>`).
  `AXL_DEBUG_ASSERT(expr)` / `AXL_DEBUG_ASSERT_MSG(expr, msg)` enforce an
  internal invariant: loud, grep-able log (`AXL_DEBUG_ASSERT FAILED: …`)
  plus a `_axl_debug_assert_count()` test hook on violation, compiled out
  to `((void)0)` under `NDEBUG` (release). Catches a concurrency/lifecycle
  fault at its cause in a debug or test build instead of as a downstream
  symptom. Used internally to guard the TLS write-ordering invariant
  (no seqno advance while a TCP send is in flight). See
  `docs/AXL-Concurrency.md` § "Testing the model".

- **AxlNvme — NVMe identity + SMART/health** (`<axl/axl-nvme.h>`): a
  Platform Access module over `EFI_NVM_EXPRESS_PASS_THRU_PROTOCOL` (the
  `smartctl`-for-NVMe the SDK lacked). Enumerate controllers
  (`axl_nvme_next`) and namespaces, Identify Controller/Namespace, the
  decoded SMART/Health log (`axl_nvme_smart` — healthy, temperature,
  endurance used, power-on hours, data units, media errors), Device
  Self-test (start + poll), and a raw admin pass-thru escape hatch that
  exposes the NVMe Status Field. Read-and-health only: no destructive
  typed command (Format/Sanitize/firmware-download stay raw-only). The
  typed readers delegate to pure public decoders (`axl_nvme_decode_*`),
  unit-tested against spec-faithful buffers with no device; the device
  path is covered by `test-nvme-qemu.sh` (`-device nvme`). `tools/nvme`
  is the dogfood renderer; `tools/mkfixture` now captures NVMe Identify
  through this module. First of the storage-access family
  (NVMe/ATA/SCSI + a normalized health rollup) in
  `docs/AXL-Storage-Design.md`.

- **JOSE — JWS / JWT / JWK** (`<axl/axl-jose.h>`, requires `AXL_TLS=1`):
  signed-token verification and signing for API-token auth, OIDC/identity,
  and signed configuration, built on AxlCrypto. JWS Compact sign + verify
  (`axl_jws_sign` / `axl_jws_verify`), JWT registered-claim validation with
  a caller-supplied clock (`axl_jwt_verify` — `exp`/`nbf` with leeway,
  `iss`, `aud` string-or-array), and JWK / JWK-Set parse, `kid` lookup, and
  public export (`axl_jwk_parse` / `axl_jwks_parse` / `axl_jwks_find` /
  `axl_jwk_export_public`). Algorithms: ES256, ES384, RS256, PS256, HS256
  (JWE is reserved for a later pull). Security model is allow-list-driven,
  never header-`alg`-driven: verification takes a mandatory allow-list,
  `none` is unrepresentable, the HMAC secret and public key are separate
  key fields, and a symmetric+asymmetric allow-list is rejected — so the
  RS256↔HS256 confusion is structurally impossible. The padding scheme is
  bound to the allow-listed `alg`, so a PS256 (RSA-PSS) token never verifies
  under RS256 (PKCS#1 v1.5) and vice versa. JWK import pins the EC curve
  (P-256 / P-384, rejecting off-curve points) and a 2048-bit RSA floor.
  Verified against the RFC 7515 A.1 (HS256) and A.3 (ES256) known-answer
  vectors plus independently cross-checked ES384/PS256 vectors,
  sign/verify round-trips, a rejection matrix, and JWK round-trips
  (`test-jose-qemu.sh`, AXL_TLS=1; the unit suite covers the fail-closed
  branch on both arches). `sdk/examples/jose-demo.c` dogfoods the full
  lifecycle through the SDK consumer path (`test-jose-cc-qemu.sh`). Without
  `AXL_TLS=1`, `axl_jose_available()` returns false and every call fails
  closed.

- **`axl_pk_keygen` / `axl_pk_key_sign` / `axl_pk_key_verify` gain
  ECDSA P-384** (`<axl/axl-crypto.h>`, `AXL_PK_ECDSA_P384`, `AXL_TLS=1`):
  the ECDSA hash follows the curve (P-256 → SHA-256, P-384 → SHA-384) and
  the `AXL_PK_SIG_RAW` signature is r‖s = 96 bytes for P-384. Underpins
  JOSE ES384.

- **`axl_json_value_string`** (`<axl/axl-json.h>`) — read a JSON reader's
  own value as a string (no key lookup), for a sub-reader returned by
  `axl_json_array_next`. The only way to read a bare-string array element,
  such as a member of a JWT `aud` array.

- **`AxlConfigDesc` gains `.min` / `.max` numeric range metadata**
  (`<axl/axl-config.h>`) — trailing `int64_t` bounds (0 = none, like
  `AxlArgDesc`) that `axl_service_main` propagates into the CLI it
  synthesizes from the descriptor table, so the flag validates its range
  (and a settings-UI builder can size a spinner). Synthesis-only, like
  `.short_name` / `.choices`: `AxlConfig` parsing ignores them (no
  clamping on set). Additive — existing descriptor tables are
  unaffected. `sdk/examples/service-demo.c` now declares a `[1,65535]`
  port range, and `test-axl-cc-service.sh` asserts the synthesized CLI
  rejects an out-of-range `--port` at parse time.

- **HTTP `WWW-Authenticate` challenge on 401** (`<axl/axl-http-server.h>`)
  — `axl_http_server_set_auth_challenge(s, scheme, realm)` makes a gated
  route's 401 carry `WWW-Authenticate: <scheme> realm="<realm>"`, so
  interactive clients (browsers, macOS Finder, Windows Explorer) prompt
  for credentials instead of showing a bare 401. Previously the auth gate
  only worked with clients that send credentials preemptively (`curl -u`,
  davfs2 secrets). NULL scheme clears the challenge (the default,
  preemptive-only behavior — backward compatible); scheme/realm are
  rejected if they contain a quote or CR/LF (header-injection guard).
  Requested by the axl-webfs port (`--auth` browser flow).

- **base64url encode/decode** (`<axl/axl-str.h>`) —
  `axl_base64url_encode` (RFC 4648 §5 URL-safe alphabet, unpadded) and
  `axl_base64url_decode` (accepts `-`/`_`, tolerates missing padding,
  rejects standard-base64 `+`/`/` and `=` so a standard-base64 string
  won't silently decode; takes an explicit length, not NUL-terminated).
  The encoding JWS/JWT/JWK and web tokens use; the groundwork for the
  forthcoming `axl-jose` module.

- **TPM 2.0 Endorsement Key public read** (`<axl/axl-tpm.h>`) —
  `axl_tpm_read_ek_pub(buf, buf_size, out_len, out_alg)` plus
  `axl_tpm_ek_available()`. Returns the EK public key's canonical bytes
  (ECC P-256 point X||Y, or RSA-2048 modulus, big-endian) — a per-device,
  hardware-rooted identity stable across reboots and `TPM2_Clear`, for
  attestation / device enrollment / platform binding. The bytes are
  returned raw (no baked-in hashing or policy) so the consumer can hash
  them into its own domain-separated machine id. Derived with
  `TPM2_CreatePrimary` in the endorsement hierarchy using the standard
  TCG EK template (ECC P-256 first, RSA-2048 fallback), marshalled over
  `EFI_TCG2_PROTOCOL.SubmitCommand` (the same protocol the capability
  query uses) — deterministic, works on fTPMs with no EK certificate,
  and persists nothing (the transient primary is flushed). The
  `out`-buffer follows the size-query protocol (NULL `buf` queries the
  size; too-small returns `AXL_ERR` with the required size).
  `axl_tpm_ek_available()` is false when no TPM is present, so a consumer
  can fall back (e.g. to the SMBIOS UUID). Requested by the SoftBMC port
  (hardware-rooted machine identity; licensing policy stays in SoftBMC).

- **Public-key signature verification** (`<axl/axl-crypto.h>`) —
  `axl_pk_verify(alg, pubkey, pubkey_len, msg, msg_len, sig, sig_len)`
  verifies a detached signature over a message against a public key the
  consumer ships. A generic crypto primitive for signed firmware
  updates, signed config blobs, or Secure-Boot-style image checks —
  pure verification, with no signing side (the private key never ships).
  `AXL_PK_ECDSA_P256` (ECDSA over NIST P-256 with SHA-256) is supported:
  `pubkey` is a DER SubjectPublicKeyInfo, `sig` is a DER ECDSA
  signature, and `msg` is hashed with SHA-256 internally. `AXL_PK_ED25519`
  is reserved but unsupported by the current mbedTLS build (it needs PSA
  crypto, which AXL does not enable) and returns `AXL_ERR`. Like
  `<axl/axl-tls.h>`, the real implementation requires an `AXL_TLS=1`
  build; without it verification fails closed and `axl_pk_available()`
  returns false (use it to distinguish "not compiled in" from
  "invalid"). Any non-`AXL_OK` result means "not verified, untrusted".
  Requested by the SoftBMC port (signed-blob verification building
  block; license policy stays entirely in SoftBMC).

- **Public-key key handles: generation, signing, serialization**
  (`<axl/axl-crypto.h>`) — the signing-side peer of `axl_pk_verify`. An
  opaque `AxlPkKey` (private or public) created by `axl_pk_keygen`
  (ECDSA P-256 or RSA-3072), `axl_pk_key_load_private` (PKCS#8 DER), or
  `axl_pk_key_load_public` (SubjectPublicKeyInfo DER); serialized with
  `axl_pk_key_get_private_der` / `_get_public_der`; used by
  `axl_pk_key_sign` / `axl_pk_key_verify` (SHA-256 prehash) with
  `axl_pk_key_alg` and `axl_pk_key_free` (zeroizes, `AXL_AUTOPTR`-able).
  `AxlPkSigFormat` selects the ECDSA signature layout — `AXL_PK_SIG_RAW`
  (fixed-width r||s, what SSH/JWS/COSE use) or `AXL_PK_SIG_DER` (the
  X.509 form the raw-bytes `axl_pk_verify` consumes); ignored for RSA.
  Lets a consumer make and persist a host/identity key, sign, and verify
  peer signatures over AXL's API. Requires `AXL_TLS=1` (mbedTLS; RSA
  keygen pulled in `MBEDTLS_GENPRIME`); without it all calls fail closed.
  Requested by the SoftBMC port (SSH host key + user-auth signatures).

- **Authenticated encryption (AEAD)** (`<axl/axl-crypto.h>`) —
  `axl_aead_seal` / `axl_aead_open`, one-shot AEAD over `AxlAeadAlg`
  (`AXL_AEAD_AES_128_GCM`, `AXL_AEAD_AES_256_GCM`,
  `AXL_AEAD_CHACHA20_POLY1305`) with a 12-byte nonce and 16-byte tag
  (`AXL_AEAD_NONCE_LEN` / `AXL_AEAD_TAG_LEN`). `seal` encrypts and tags
  (ciphertext same length as plaintext, tag returned separately,
  in-place aliasing allowed); `open` verifies before decrypting and
  writes no plaintext on a bad tag (fail closed). The caller supplies a
  fresh nonce per message — the API does not generate nonces. Requires
  `AXL_TLS=1` (mbedTLS; ChaCha20-Poly1305 pulled in `MBEDTLS_CHACHA20_C`
  / `_POLY1305_C` / `_CHACHAPOLY_C`); without it the calls fail closed.
  Requested by the SoftBMC port (SSH transport cipher).

- **AES-CTR stream cipher** (`<axl/axl-crypto.h>`) — a stateful
  `AxlCipher`: `axl_cipher_ctr_new(alg, key, key_len, iv)` (AES-128/256,
  16-byte initial counter), `axl_cipher_ctr_xcrypt` (encrypt or decrypt —
  CTR is symmetric; in-place allowed; the keystream carries across calls
  so a stream can be processed in arbitrary chunks), and
  `axl_cipher_free` (`AXL_AUTOPTR`-able). For an SSH `aes*-ctr` transport
  or any continuous keystream. Requires `AXL_TLS=1` (mbedTLS;
  `MBEDTLS_CIPHER_MODE_CTR`); without it the constructor returns NULL and
  xcrypt fails closed. Requested by the SoftBMC port.

- **ECDH key agreement** (`<axl/axl-crypto.h>`) — ephemeral
  Diffie-Hellman over `AxlEcdh`: `axl_ecdh_new(alg)` (NIST P-256 or
  X25519), `axl_ecdh_get_public` (P-256 SEC1 point `0x04||X||Y`, or
  X25519 32-byte u-coordinate), `axl_ecdh_compute` (32-byte shared
  secret — P-256 X coordinate big-endian, X25519 little-endian per
  RFC 7748), and `axl_ecdh_free` (zeroizes; `AXL_AUTOPTR`-able). For an
  SSH key exchange (`ecdh-sha2-nistp256`, `curve25519-sha256`) or any
  ephemeral-DH handshake; the raw secret must be run through a KDF before
  use. Requires `AXL_TLS=1` (mbedTLS;
  `MBEDTLS_ECP_DP_CURVE25519_ENABLED`); without it the constructor
  returns NULL. Requested by the SoftBMC port.

- **Free-form `key=value` config-file map** (`<axl/axl-config-file.h>`)
  — `AxlConfigFile`: parse a `key=value` text file (`#` comments, blank
  lines, values trimmed) into a flat string map with typed getters
  (`axl_config_file_get` / `_get_uint` / `_get_int` / `_get_bool`) that
  fall back to a caller default for any missing or unparseable key, plus
  `_set` and `_save`. A missing file yields an empty map (not an error),
  so every lookup returns its default. This is the open-vocabulary
  counterpart to descriptor-bound `AxlConfig`, which validates keys
  against a fixed table and rejects unknown ones — use `AxlConfigFile`
  when keys aren't known at compile time (a module config where features
  invent their own `prefix.key` names). Requested by the SoftBMC port
  (its `Core/Config` module + `session_timeout`).

- **`axl_log_ring_clear`** (`<axl/axl-log.h>`) — empty an attached log
  ring in place, leaving it attached and ready to receive new messages
  (no detach / free / recreate churn). NULL-safe. Requested by the
  SoftBMC port (a dashboard "clear logs" / `DELETE /api/logs` action).
  The `axl_log_ring_get` doc now also spells out that the returned
  `message`/`domain` borrow the ring's single shared scratch buffer
  (valid only until the next `get`), so a serializing loop must copy
  each entry out and not log mid-iteration.

- **Register a pre-populated image buffer as a typed RAM disk**
  (`<axl/axl-ramdisk.h>`) — `axl_ramdisk_register_image(image, size,
  AXL_RAMDISK_DISK | AXL_RAMDISK_CDROM, &dev_path)` registers a
  page-aligned, caller-owned buffer via EFI_RAM_DISK_PROTOCOL **without
  formatting** (the image carries its own filesystem) as either a raw
  `gEfiVirtualDiskGuid` disk or an El Torito `gEfiVirtualCdGuid` CD-ROM,
  then connects controllers so the firmware binds it and the device
  becomes bootable. `axl_ramdisk_unregister(dev_path)` detaches it. The
  backing memory is caller-owned: not copied, must outlive the
  registration, and the caller frees its `axl_alloc_pages` buffer after
  unregistering (contrast `axl_ramdisk_create` / `axl_ramdisk_destroy`,
  which own and free the FAT disk they allocate). Requested by the
  SoftBMC port (the VirtualMedia / "mount an uploaded ISO" feature).

- **Filesystem-backed WebDAV file server** (`<axl/axl-http-server.h>`)
  — `axl_http_server_serve_fs(s, prefix, fs_root, flags, auth_flags)`
  mounts a mounted volume (or a subtree) as a read/write WebDAV server
  in one call, plus `axl_fs_webdav_ops()` / `axl_fs_root_new` for
  consumers that want to wrap or extend it. The generic `AxlWebDavOps`
  glue maps every callback to an `<axl/axl-fs.h>` primitive (list →
  `axl_dir_*`, stat → `axl_file_info`, GET → `AxlFileView`, PUT →
  `AxlFileWriter`, MKCOL → `axl_dir_mkdir`, DELETE →
  `axl_file_delete`/`rmdir`, MOVE → `axl_file_move`, COPY → streamed
  read+write, recursive for deep collections), so a consumer no longer
  hand-writes the ~13 callbacks. Traversal-contained: a `..` escaping
  `fs_root` is rejected (404). Flags `AXL_SERVE_FS_READONLY` /
  `NO_DELETE` / `NO_OVERWRITE` gate mutations (forbidden verbs answer
  405; a refused overwrite is 409). The `auth_flags` argument
  (`AXL_ROUTE_*`) gates the whole mount — including the streaming PUT —
  via the server's auth callback. Requested by the SoftBMC port
  (replaces ~474 lines of hand-rolled WebDAV).

- **Auth-gated WebDAV and upload routes** (`<axl/axl-http-server.h>`)
  — `axl_http_server_add_webdav_auth` and
  `axl_http_server_add_upload_route_auth`, the `_auth` siblings of
  `add_webdav` / `add_upload_route`. Streaming uploads bypass the
  normal dispatch path, so their `auth_flags` were previously
  unenforceable; the auth callback now runs before the first body byte
  (a failed check is 401, an admin route presented a lesser role is
  403). A WebDAV mount's PUT rides that same upload path, so the whole
  mount is now gateable. Requested by the SoftBMC port (it can require
  login/admin on `/dav` and on streaming-upload endpoints).

- **GOP-inventory accessors** (`<axl/axl-gfx-surface.h>`,
  `<axl/axl-gfx-types.h>`) — `AxlGfxOutput` gains `framebuffer_size`
  (GOP `Mode->FrameBufferSize`, distinct from the base address);
  `axl_gfx_output_query_mode(output_index, mode_index, AxlGfxOutputMode*)`
  enumerates a *specific* output's modes (the existing
  `axl_gfx_query_mode` reads only the active GOP, so a multi-monitor
  consumer couldn't list a non-active output's modes), each mode
  carrying its own `pixel_format`; and
  `axl_gfx_output_get_pixel_bitmask(output_index, AxlGfxPixelBitmask*)`
  reads a non-active output's channel masks (the per-output peer of
  `axl_gfx_get_pixel_bitmask`). For faithful `/api/hwinfo/display`
  reporting on real heterogeneous-GOP hardware. Requested by the
  SoftBMC port.

- **Streaming file writer** (`<axl/axl-fs.h>`) — `AxlFileWriter` /
  `axl_file_writer_open` / `_write` / `_tell` / `_close`, the
  out-of-core write peer of `AxlFileView`. Writes a file incrementally
  without buffering the whole payload in RAM (a WebDAV PUT or a multi-GB
  upload), unlike the whole-buffer `axl_file_set_contents`.
  Replace/truncate-in-place by default; `AXL_FILE_WRITER_APPEND` and
  `AXL_FILE_WRITER_EXCL` (create-only, for PUT `If-None-Match`) flags.
  `_close` returns the final flush status (a failed flush must surface
  as 5xx, not 201) and there is deliberately no AXL_AUTOPTR binding so
  that status can't be silently dropped. Backed by a new
  `axl_backend_file_set_size` (SetFileInfo truncate).

- **FAT RAM disk library** (`<axl/axl-ramdisk.h>`) — the
  create/list/destroy orchestration from the `mkrd` tool, promoted to a
  reusable module so consumers don't copy it. `axl_ramdisk_create()`
  allocates, FAT16/FAT32-formats, and registers a RAM disk via
  `EFI_RAM_DISK_PROTOCOL` (idempotent on the label, returns the device
  path); `axl_ramdisk_destroy()` unregisters and frees by label;
  `axl_ramdisk_list()` enumerates registered RAM disks into
  `AxlRamDisk[]`. `axl_ramdisk_ensure_driver()` wraps the
  firmware→disk→embedded-RamDiskDxe fallback (the embedded blob is a
  caller-supplied parameter, so `libaxl.a` carries no driver bytes).
  `mkrd` is now a thin CLI over the module. Requested by the SoftBMC
  port, whose VirtualMedia feature creates a RAM disk at startup. (The
  registered device path embeds the backing physical address, which
  varies run to run — an inherent limit, not something the API fixes.)

### Changed

- **BREAKING: loop source ids are now a 64-bit `AxlSourceId`, not
  `uint32_t`.** The `axl_loop_add_*` / `axl_loop_remove_source` API, and
  the source-id-returning wrappers (`axl_input_attach_{mouse,key,touch}`,
  `axl_cursor_attach[_ex]`,
  `axl_compositor_attach_{pointer,touch,keyboard,frame_clock}`), now use
  `AxlSourceId` (a `uint64_t` typedef in `<axl/axl-loop.h>`; 0 still means
  "no source"). Ids are also now drawn from a single **process-global**
  monotonic counter rather than a per-loop one, so a stale id can never
  collide with a source on another loop — closing the class of bug where
  a sync wrapper's ephemeral-loop source id was later removed from a
  different loop and silently deleted an unrelated source (the `adbf5461`
  second-server-on-a-shared-loop dead-accept). 64-bit means the counter
  never wraps in any realistic lifetime. **Consumer action:** store
  returned source ids in `AxlSourceId` (or `uint64_t`), not `uint32_t` —
  a `uint32_t` holder silently truncates once ids exceed 2^32 and then
  fails to remove the source. Passing an id *into* `axl_loop_remove_source`
  is unaffected. `axl_defer` / `axl_pubsub` handles are unchanged
  (`uint32_t`, loop-local).

- **`https` HTTP *client* consumers must now call `axl_tls_init()` once at
  startup** before issuing `https://` requests. mbedTLS is now strippable
  from plain-HTTP clients: the always-linked HTTP client no longer
  statically references `axl_tls_*` (it routes through an ops vtable that
  `axl_tls_init()` registers), so a consumer that only speaks `http://`
  and never references TLS lets `ld --gc-sections` drop all of mbedTLS
  (~280 KB) — a plain client drops from ~562 KB to ~228 KB. https clients
  error clearly if `axl_tls_init()` wasn't called. `axl_http_server_use_tls`
  already calls it, so servers are unaffected; the `fetch`/`rfbrowse`/
  `mkfixture` tools call it automatically (and follow an `http`→`https`
  redirect by initializing TLS unconditionally, fatal only when the URL
  itself is https).

- **`axl_acpi_next` / `axl_acpi_find` now surface the FADT's DSDT and
  FACS** (`<axl/axl-acpi.h>`) — these hang off the FADT
  (`FirmwareCtrl`/`Dsdt`), not the RSDT/XSDT, so the previous walk
  omitted them. The catalog now folds them in (preferring the 64-bit
  extended pointers) and yields them **first** — FACS then DSDT, ahead
  of the RSDT/XSDT tables — matching the order
  `EFI_ACPI_SDT_PROTOCOL.GetAcpiTable` / `acpidump` /
  `/sys/firmware/acpi/tables` use, so a consumer diffing against that
  oracle needs no reordering. The iteration is the complete table set.
  The DSDT is a
  normal SDT; the FACS is surfaced with only its `signature`/`length`
  valid (it is not a standard SDT — `axl_acpi_checksum_ok` does not
  apply). Lets the SoftBMC `/api/hwinfo/acpi` route drop its
  FADT-pointer prologue. (`MAX_ACPI_TABLES` raised 64→128 with an
  overflow warning so the late-appended children can't be silently
  dropped on table-heavy servers.)

### Added

- **TPM 2.0 presence and capability** (`<axl/axl-tpm.h>`) —
  `axl_tpm_present()` reports whether the firmware publishes the TCG2
  protocol; `axl_tpm_get_capability()` calls `GetCapability` and
  projects `EFI_TCG2_BOOT_SERVICE_CAPABILITY` into a typed
  `AxlTpmCapability` (TPMPresentFlag, structure/protocol versions,
  manufacturer ID, max command/response sizes, PCR-bank count, and the
  supported + active hash-algorithm bitmasks). A singleton reader (no cursor):
  the protocol is located once and cached. When the protocol is absent
  it returns `AXL_ERR` and the consumer reports the TPM as not present
  (the QEMU-default `{"present":false}` golden). The TCG2 protocol +
  capability struct are hand-written in `axl-uefi-extra.h` (TCG-spec
  types, not UEFI/PI); the GUID is pinned in `axl-tpm.c`. Requested by
  the SoftBMC port for its `/api/hwinfo/tpm` route. The populated path
  is validated by a new swtpm-backed integration test
  (`test/integration/test-tpm-qemu.sh`).
- **Firmware-volume enumeration** (`<axl/axl-fv.h>`) —
  `axl_fv_next()` is a cursor over the firmware's
  `EFI_FIRMWARE_VOLUME2_PROTOCOL` handles returning an `AxlHandle`;
  `axl_fv_get_attributes()` decodes the volume's current read/write/lock
  status into a typed `AxlFvAttributes`, and `axl_fv_count_files()`
  reports the file count from a `GetNextFile` walk (clean end is
  success; a hard read error part-way returns `AXL_ERR` rather than a
  truncated count; an empty volume is `AXL_OK` with `0`). Same
  image-lifetime handle cache and position-from-handle cursor as
  AxlBlock / AxlSerial; device-path text reuses the existing
  `axl_handle_get_protocol(h, "device-path", ...)`. Read-only inventory
  probe — no file contents or sections are read. The FV2 protocol is
  hand-written in `axl-uefi-extra.h` (the spec HTML's typedef is
  mangled) and its GUID is pinned in `axl-fv.c`. Requested by the
  SoftBMC port for its `/api/hwinfo/fv` route.
- **Serial-port enumeration** (`<axl/axl-serial.h>`) —
  `axl_serial_next()` is a cursor over the firmware's
  `EFI_SERIAL_IO_PROTOCOL` handles returning an `AxlHandle`;
  `axl_serial_get_mode()` reads the port's current line settings into a
  typed `AxlSerialMode` (`baud_rate`, `data_bits`, `parity`,
  `stop_bits`, `timeout`, `receive_fifo_depth` — `parity`/`stop_bits`
  are raw enum codes the consumer names), and
  `axl_serial_get_control()` decodes the modem control/status lines
  (`cts`, `dsr`, `ri`, `dcd`, `hw_flow_control`) via the protocol's
  GetControl. Same image-lifetime handle cache and position-from-handle
  cursor as AxlBlock; device-path text reuses the existing
  `axl_handle_get_protocol(h, "device-path", ...)`. Read-only
  descriptor probe — no port is opened and no byte I/O is performed.
  `SERIAL_IO_MODE` + `EFI_SERIAL_IO_PROTOCOL` are now generated from the
  UEFI spec. Requested by the SoftBMC port for its `/api/hwinfo/serial`
  route.
- **Block-device enumeration** (`<axl/axl-block.h>`) —
  `axl_block_next()` is a cursor over the firmware's
  `EFI_BLOCK_IO_PROTOCOL` handles (disks, partitions, CD-ROMs, RAM
  disks) returning an `AxlHandle`; `axl_block_get_media()` reads that
  device's `EFI_BLOCK_IO_MEDIA` into a typed `AxlBlockMedia`
  (`media_id`, `removable_media`, `media_present`, `logical_partition`,
  `read_only`, `write_caching`, `block_size`, `last_block`). The handle
  set is located once and cached for the image lifetime; position is
  recovered from the handle the caller passes back, so independent
  walks do not interfere. Device-path text reuses the existing
  `axl_handle_get_protocol(h, "device-path", ...)` +
  `axl_device_path_to_text()` — no new API. Fields are raw readouts
  (geometry valid only when `media_present`); the consumer derives
  capacity and device type. Requested by the SoftBMC port for its
  `/api/hwinfo/storage` route. (`EFI_BLOCK_IO_MEDIA` is now generated
  from the UEFI spec; the thin `EFI_BLOCK_IO_PROTOCOL` wrapper is
  hand-written in `axl-uefi-extra.h` because the spec HTML's struct
  closer carries a stray-space typo the generator can't match.)

## 1.8.0 — 2026-06-11

### Added

- **USB device-info, endpoint-count, and port-topology accessors**
  (`<axl/axl-usb.h>`) — `axl_usb_get_device_info()` returns a curated
  `AxlUsbDeviceInfo` (bcdUSB, device class/subclass/protocol,
  bNumConfigurations); `axl_usb_get_num_endpoints()` returns an
  interface's bNumEndpoints; `axl_usb_get_port_info()` surfaces the
  hub-port chain AxlUsb already parses — the immediate parent-port plus
  a `'.'`-joined root-first port path (e.g. `"4.1"`, `lsusb -t` shape).
  Device-level fields are raw (a composite device's `device_class` is 0;
  fall back to `axl_usb_get_class`), keeping policy in the consumer.
  Requested by the SoftBMC port for its `/api/hwinfo/usb` route.
- **Processor topology reader** (`<axl/axl-cpu.h>`) — `axl_cpu_topology()`
  enumerates the machine's logical processors over
  `EFI_MP_SERVICES_PROTOCOL`, filling a caller-sized, index-keyed
  `AxlCpuProcessor` array with each processor's physical location
  (package / core / thread) and status flags (bootstrap, enabled,
  self-test healthy), plus decoupled total / enabled counts. Single
  query-then-fill idiom (`out == NULL` reports counts only). On
  single-processor firmware that does not publish MP services it reports
  the uniprocessor floor (`total == enabled == 1`, no per-CPU entry)
  rather than failing or fabricating status. Headless mechanism: a
  consumer "CPU inventory" view formats the array itself, with no EFI
  types in app code. Requested by the SoftBMC port (its `/api/hwinfo/cpu`
  route, replacing a direct `EFI_MP_SERVICES_PROTOCOL` reach).

### Fixed

- **Absolute-pointer drain coalescing no longer drops clicks**
  (`axl_input_set_touch_drain`) — the v1.7.1 drain kept only the *last* of the
  states it read, so a full press+release (or a press buried behind a motion
  backlog) that landed within one drained batch was coalesced away and the
  click was lost. The drain now collapses only pure-motion runs and **stops at
  any contact transition**, processing the press/release before continuing.
  Motion compresses (killing the iDRAC/BMC "lags seconds behind" backlog),
  button edges never do — so a consumer can raise the drain even where clicks
  matter. The coalescing policy is now a unit-tested pure helper
  (`axl_input_touch_coalesce`) driven by a scripted state sequence.
- **`axl-cc --help` / `-h` printed `ar`'s usage instead of its own** — the
  help text used an unquoted heredoc (`<<HELP`), so the backticked
  `` `ar rcs` `` in the staged-build example ran as a command substitution
  and `ar` printed its usage. The delimiter is now quoted (`<<'HELP'`).
- **`EFI_PROCESSOR_INFORMATION` was undersized by its `ExtendedInformation`
  tail** — the generated UEFI header modeled the member as `void *`
  (8 bytes) instead of the spec's embedded `EXTENDED_PROCESSOR_INFORMATION`
  union (24 bytes, wrapping `EFI_CPU_PHYSICAL_LOCATION2`), so the struct was 16 bytes
  short of what EDK2-derived firmware writes through `GetProcessorInfo` — a
  latent stack-buffer overflow for any caller passing the struct by value
  (including the MP-services task-pool enumerator). The manifest now declares
  the union so the struct carries its full firmware footprint.

## 1.7.1 — 2026-06-10

### Fixed

- **`axl_set_exit_status` now works under `--minimal-runtime`** — the v1.7.0
  exit-status feature patched only the standard CRT0
  (`axl-crt0-native.c`); the minimal entry point (`axl-crt0-minimal.c`,
  linked by `axl-cc --minimal-runtime`) still collapsed `main`'s return to
  `EFI_SUCCESS` / `EFI_ABORTED`, so a minimal-runtime tool that armed a status
  and returned from `main` got `0x15` instead of the armed value. This is
  exactly the thin-launcher case the feature's split-image note describes.
  The minimal CRT0's return path now resolves through the same
  `axl_backend_resolve_exit_status`, symmetric to the native one (it does NOT
  route through `axl_exit`, which is unsound under the minimal runtime — no
  `_axl_init`, so the cleanup registries are absent). `test-exit-status-qemu.sh`
  now builds and asserts a `--minimal-runtime` selftest alongside the
  full-runtime one (the gap that let this regress).

## 1.7.0 — 2026-06-10

### Added

- **Exit with an arbitrary `EFI_STATUS`** (`<axl/axl-signal.h>`) —
  `axl_set_exit_status(AxlEfiStatus)` and `AXL_NORETURN
  axl_exit_status(AxlEfiStatus)`. The runtime otherwise collapses every
  nonzero `main` return / `axl_exit(int)` to `EFI_ABORTED` (0x15); these let
  a tool exit with a caller-chosen, **verbatim** status — including
  non-error-class codes (top bit clear, e.g. `0x34`) — so the UEFI shell's
  `%lasterror%` reflects the exact value (the `do err <N>` parity case). Both
  exit paths honor it (a normal `return` from `main` via CRT0, and
  `axl_exit`), and **cleanup is preserved** (atexit LIFO + tier-1 resource
  sweep still run). The pending status is per-image (set in the calling
  image's libaxl instance) — under a thin-launcher + resident-driver split,
  call it in the image whose `main`/CRT0 returns to the firmware, or plumb
  the value back; the docstring spells this out.
- **Opt-in compact flag syntax** (`<axl/axl-args.h>`) — a new
  `bool compact_flags` field on `AxlArgsNode`. Set on the root, the flag
  tokenizer additionally accepts a DOS / legacy-CLI option style tree-wide:
  a colon value separator (`--name:value`, `-x:value`), an attached short
  value (`-xvalue`, `/xvalue`), and a `/` short-flag prefix (`/x`, `/x:value`,
  `/sVarName`) — so a tool porting a legacy CLI can drop its hand-rolled
  pre-stripper. Opt-in; default false = strict GNU-style parsing (unchanged).
  `/` introduces a single-char short flag only (no long `/name`); flag values
  keep their case. Only the root node's flag is consulted (like
  `case_insensitive`).

## 1.6.0 — 2026-06-10

### Added

- **Opt-in case-insensitive verb matching** (`<axl/axl-args.h>`) — a new
  `bool case_insensitive` field on `AxlArgsNode`. When set **on the root
  node**, verb / sub-verb name matching is case-folded throughout the whole
  command tree (`do CDUMP` == `do Cdump` == `do cdump`; `do bios MAP` ==
  `do BIOS map`), matching a legacy CLI that is wholly case-insensitive (the
  Dell `do` tool). Default false = exact-case matching (unchanged), so
  existing tools are unaffected. **Only verb names are relaxed** — positional
  values, flag values, and flag names keep their original case (`sysid D`,
  `-o:File.txt`); an `AXL_ARG_CHOICE` positional still honors its own
  `choices_case_insensitive`. Node names display in their declared case in
  `--help`; only the match is folded.

## 1.5.1 — 2026-06-10

### Fixed

- **Console / log output is now pure ASCII** — Unicode punctuation in
  emittable string literals (chiefly the em-dash `U+2014`, plus a few
  arrows `U+2192`) drew as a white block on a UEFI text console. The
  driver-locate debug line (`driver_try_candidates`: `hit: <path> —
  attempting`) was the reported case; an audit found ~88 more across the
  library, tools, and examples (log messages, `axl_printf` output, AxlArgs
  `.help` strings). All replaced with ASCII (`-`, `->`). Comments are
  untouched (never reach the console). Added `scripts/check-output-ascii.py`
  — a C tokenizer that flags non-ASCII inside string/char literals (ignoring
  comments; deliberate UTF-8 fixtures opt out with an inline `ascii-allow`
  marker) — wired into CI's lint job and `make check-ascii`, with a `--fix`
  mode, so this can't regress.

## 1.5.0 — 2026-06-10

### Fixed

- **`AxlArgs` help is now pure ASCII** (`<axl/axl-args.h>`) — the
  auto-generated tree-help header separated a node's name from its
  description with a Unicode em-dash (`U+2014`), which renders as a white
  block on a UEFI text console (no UTF-8). The separator is now an ASCII
  `-` (e.g. `do - Dell hardware-diagnostic CLI`). The one renderer
  (`print_help_for`) serves both the root header and every per-node /
  sub-verb header, so all generated help is clean. A renderer test asserts
  no non-ASCII byte appears in generated help (root + sub-verb).

### Added

- **`AxlCursor` tracks the absolute pointer too** (`<axl/axl-cursor.h>`)
  — `axl_cursor_attach` now binds the absolute pointer
  (`EFI_ABSOLUTE_POINTER` — a touchscreen / digitizer / BMC remote-console
  virtual mouse, and QEMU's `usb-tablet` over VNC) in addition to the
  relative mouse, so the convenience cursor path tracks a remote-console /
  VNC pointer correctly instead of mis-tracking or lagging. Once any
  absolute event is seen it is **authoritative** for cursor position (its
  coordinate is mapped onto the scene); the relative mouse drives position
  until then and afterward only contributes button / wheel events.
  - New `axl_cursor_attach_ex(c, loop, cb, data, cfg)` + `AxlCursorConfig`
    to choose which source(s) to bind (`skip_mouse` / `skip_touch`) and
    configure the absolute read path (method / **ConsoleIn-only** / poll
    interval / drain) in one call — a zero-initialized config binds both
    with library defaults. `axl_cursor_detach` tears down whichever sources
    were bound. **Behavior change:** existing callers gain the absolute
    binding and claim the single process-wide absolute-pointer slot — a
    saved source ID no longer fully tears the cursor down (use
    `axl_cursor_detach`), and a consumer that separately binds the absolute
    pointer (`axl_compositor_attach_touch` / `axl_input_attach_touch`)
    should pass `cfg.skip_touch = true`.
- **`pointer-tune-demo`** (`sdk/examples/pointer-tune-demo.c`) — a live
  bench for the remote-console absolute-pointer "catch-up lag": drag a
  pointer and retune every absolute-read lever at runtime with a keypress
  — drain `N` (1/2/4/8/16), read method (EVENT_AND_POLL / EVENT_ONLY /
  POLL_ONLY), poll interval (10/20/30/50 ms), and **ConsoleIn-only** — with
  a HUD (live config, cursor position, abs/rel counts, events/sec) and a
  fading trail that makes the lag appear under a single-read drain and
  vanish once it coalesces. `make pointer-tune-demo`.

### Changed

- **Absolute-pointer capture now defaults to ConsoleIn-only**
  (`<axl/axl-input.h>`) — `axl_input_set_touch_config`'s `console_only`
  default flips from `false` (bind every `EFI_ABSOLUTE_POINTER` handle) to
  `true` (bind only `gST->ConsoleInHandle`). On the firmware this matters
  for — UEFI ≥ 2.30 that multiplexes pointers, including a BMC remote-console
  virtual mouse, through ConIn — that one handle carries the live events, and
  binding only it avoids double events from a separate physical handle that
  mirrors the same device. So `axl_input_attach_touch`, the `AxlCursor`
  attach path, and the compositor seat all default to ConsoleIn-only now.
  A platform whose absolute pointer is published ONLY on a separate physical
  handle must opt back in with `axl_input_set_touch_config(.., console_only =
  false, ..)`, or, via `AxlCursorConfig`, `cfg.touch_all_handles = true`
  (the cursor config field is the opt-OUT, so a zeroed config still gets the
  new ConsoleIn-only default). Validated as the right path for the BMC
  remote-console target; QEMU/OVMF can't distinguish the two (its only
  absolute handle is the ConIn aggregator), so this is a real-hardware call.
- **Backdrop-blur is cached** (compositor, the dialog veil) — a
  full-screen backdrop-blur surface re-ran a whole-rect blur on every
  present (any damage intersects it), pegging the CPU when content
  animates behind a static veil. The blur is now cached per surface and
  reused while the composited backdrop is byte-identical to the cached
  pre-blur snapshot; a changed backdrop or radius recomputes. Internal
  optimization — `axl_surface_set_backdrop_blur` is unchanged.

## 1.4.0 — 2026-06-09

### Added

- **Regex `NOTBOL` / `NOTEOL` match flags** (`<axl/axl-regex.h>`) —
  `AXL_REGEX_MATCH_NOTBOL` and `AXL_REGEX_MATCH_NOTEOL`, the POSIX
  `REG_NOTBOL` / `REG_NOTEOL` semantics: treat `from_offset` / the end of
  the buffer as **mid-stream** so `^` / `$` (and the start/end anchors) do
  not match there, while a multiline `^` / `$` at an embedded `\n` still
  does. This lets a consumer scan a larger source in **overlapping
  windows** without `^` / `$` falsely binding at every window boundary —
  e.g. an out-of-core hex/binary regex find. With neither flag set the
  matcher behaves exactly as before. (Engine: the `I_BOL` / `I_EOL`
  threads keep their original short-circuit, with `sp > 0` / `sp < len`
  guards so a suppressed boundary anchor never reaches `in[sp-1]` /
  `in[sp]`.)

## 1.3.1 — 2026-06-09

### Fixed

- **`AxlPci` capability walk skipped descending chains** (`<axl/axl-pci.h>`)
  — `axl_pci_cap_next` rejected any `next` pointer `<=` the current offset
  on the false premise that cap lists ascend. Real hardware routinely
  chains **downward** (a QEMU pcie-root-port: `0x54` PCI-Express → `0x48`
  subsystem-IDs; a virtio endpoint: `0xDC` MSI-X → … → `0x40` PCI-Express),
  so the iterator returned only the chain *head* and every deeper cap was
  invisible — silently breaking any consumer that looks up a specific cap
  (PCI-Express, bridge subsystem-IDs, MSI/MSI-X when not first). The guard
  now rejects only a self-loop (`next == prev_off`, the all-1s case an
  absent device returns) while allowing `next < prev_off`; out-of-range
  (`< 0x40 || > 0xFC`) still terminates. `axl_pci_ext_cap_next` got the
  same fix plus an explicit `0x100..0xFFC` range check. (Multi-hop cycles
  remain the caller's iteration-bound concern — the step is stateless.)

### Added

- **Absolute-pointer / touch seat** (`<axl/axl-input.h>`,
  `<axl/axl-compositor.h>`) — a pre-boot app reached over a BMC remote
  console (or fed by a touchscreen / digitizer) gets its pointer as
  `EFI_ABSOLUTE_POINTER_PROTOCOL`, which modern firmware multiplexes
  through `gST->ConsoleInHandle`. `axl_input_attach_touch` now binds every
  absolute-pointer handle (ConsoleInHandle first) with a `WaitForInput`
  event source per handle plus a poll fallback, and
  `axl_compositor_attach_touch` / `axl_compositor_detach_touch` drive the
  seat (cursor + hit-testing + double-click/drag) from it. New
  `axl_input_detach_touch`, `axl_input_set_touch_config`
  (`AxlInputTouchMethod`: event / poll / both, poll interval,
  ConsoleInHandle-only), and an `axl_input_probe_pointers` diagnostic that
  reports which pointer protocols a platform actually exposes.

- **`AxlArgs` `?` help alias** (`<axl/axl-args.h>`) — a lone `?` at any
  node that accepts a flag now prints that node's help, like `-h` /
  `--help` (`tool ?`, `tool verb ?`), matching legacy CLIs. Previously `?`
  was consumed as a positional value. After `--` it remains an ordinary
  positional.

- **`axl_input_set_touch_drain`** (`<axl/axl-input.h>`) — coalesce a
  backlog of queued absolute-pointer states: one dispatch consumes up to N
  states and reports only the latest position, so a slow protocol-safe
  poll still catches up to a fast move on firmware (e.g. a BMC virtual
  mouse) that queues states FIFO. Default 1 (legacy single-read).

### Changed

- **`AxlArgs` help is terser** (`<axl/axl-args.h>`) — the generated
  `--help` / usage now renders as a `Usage:` line plus a single aligned
  list of positionals, flags, and one `-h, --help` row, with the left
  column auto-sized to the longest entry. Dropped the `Arguments:` and
  `Flags:` section headers and the ` (optional)` suffix on optional
  positionals (the `[<name>]` brackets in the Usage line already convey
  it), so the output reads like a hand-written legacy usage block. Also
  fixed the `-x,  --name` double space after the short flag. Affects every
  axl-args consumer's help text; no API or parsing change.

### Fixed

- **`AxlCursor`** scene-bound present is now atomic: the sprite is
  composited *into* the bound scene as its top layer and the `old∪new`
  region is presented in a single GOP operation (then unfolded to keep the
  scene byte-clean), instead of a separate erase-then-draw. This removes a
  cursor-less intermediate frame that flickered at low present rates (e.g.
  a throttled ~10 Hz BMC remote-console pointer).

- **`AxlInput` use-after-free (#GP) on absolute-pointer re-enumeration** —
  the touch path cached raw `EFI_ABSOLUTE_POINTER_PROTOCOL` interface
  pointers; when the providing driver is `Stop()`'d (USB re-enum / console
  reconnect over a BMC remote console) it `FreePool()`s its interface, so
  the next `GetState()` called through freed memory. The seat now binds by
  **handle**, re-resolves the interface via `HandleProtocol` each dispatch
  (fails safely if the protocol is gone), and rebinds on re-install via a
  protocol-notify source, so the cursor survives re-enumeration.

## 1.2.0 — 2026-06-08

### Added

- **`AxlCompress`** (`<axl/axl-compress.h>`) — DEFLATE/gzip/zlib codec
  (`axl_compress`/`axl_decompress` + `axl_compress_writer`/`_reader` +
  `axl_gzip_*` stream filters over `AxlStream`) backed by a vendored
  `sdefl`/`sinfl`, with CRC-32/Adler-32 (`axl_crc32`/`axl_adler32`) in
  AxlDigest. `tar -z` + transparent gzip auto-detect; the HF2.4 fixture
  POST is gzipped.
- **Hardware-fixture device replay** in `axl-emulate`: `--mac` (replay a
  captured NIC MAC from `net.json`) and `--cpu-from-fixture` (replay CPU
  identity from `cpu.json`: x86 vendor/family/model, aarch64 MIDR). New
  generic `run-qemu.sh` primitives `--mac` / `--cpu` back them.
- **HF4 SPD capture** — `mkfixture --spd` dumps SMBus DIMM SPD EEPROMs
  to `spd/0xNN.bin` + decoded `spd.json`.
- **`AxlTar`** (`<axl/axl-tar.h>`) — a POSIX **ustar** reader/writer
  (create / list / extract over `AxlStream`), plus a new `tar` tool
  (`tar c` / `t` / `x`, with `-z` gzip via AxlCompress). Archives are
  padded to GNU tar's 10240-byte record boundary for compatibility.
- **`AxlEdid`** (`<axl/axl-edid.h>`) — a pure VESA E-EDID base-block
  parser (`axl_edid_parse` → vendor/product, preferred timing /
  native mode, physical size) with no dependency on a live display.
- **AxlGfx display / EDID accessors** (`<axl/axl-gfx.h>`) —
  `axl_gfx_get_pixel_format` and raw-EDID `axl_gfx_get_edid`;
  multi-output enumeration `axl_gfx_output_count` / `axl_gfx_output_get`;
  and EDID-driven helpers `axl_gfx_set_native_mode`, `axl_gfx_get_dpi`,
  `axl_gfx_scale_for_dpi`, and `axl_gfx_recommended_scale`. (EDID-present
  paths are real-hardware-only; QEMU publishes no EDID.)
- **HF2.3 device-manifest capture** in `mkfixture` — PCI (`pci.json`),
  USB (`usb.json` + descriptors), network (`net.json`), video
  (`video.json` + `edid/*.bin`), and NVMe (`nvme/<n>.json`) manifests,
  plus an **HTTP write target** (`mkfixture` can POST the fixture as a
  tarball to an `http(s)://` destination for disk-less capture).

### Changed

- **`run-qemu.sh` is now a generic, HF-agnostic launcher.** All
  hardware-fixture *platform-identity injection* moved into `axl-emulate`
  (the fixture layer), which builds the SMBIOS/ACPI/SPD/TPM QEMU device
  args itself — and supervises `swtpm` — passing them through
  `run-qemu.sh`'s `--qemu-arg`. This keeps the released, multi-project
  run-qemu.sh CLI small and confines fixture knowledge to its one
  consumer. See `docs/AXL-Hardware-Fixture-Design.md`.
- `run-qemu.sh --qemu-arg` now appends each value as **one literal token
  (no word-splitting)**, so a token may contain spaces (e.g. a device
  spec with a space in a file path). Pass one `--qemu-arg` per token.

### Removed

- **`run-qemu.sh` hardware-fixture flags** `--smbios-file`,
  `--acpi-table`, `--spd`, `--tpm`/`--tpm-state`/`--tpm-model`, and
  `--ipmi`/`--ipmi-extern`/`--ipmi-prop`. These were only ever consumed
  by `axl-emulate` and axl-sdk's own tests (no external project used
  them); their behavior now lives in `axl-emulate`. Use
  `axl-emulate <fixture>` for fixture replay.

### Fixed

- **`axl_dir_walk`** used a hardcoded `/` path separator, which broke
  recursion on strict UEFI volumes (the `tar` tool surfaced it). It now
  uses the volume's separator.

## 1.1.0 — 2026-06-07

### Added

- **`AxlMemRegion`** (`<axl/axl-mem-region.h>`) — a physical-memory region
  map + fault-safe range access, layered on the raw `<axl/axl-mem-phys.h>`
  primitives so a tool (e.g. a hex / live-memory editor) can let a user type
  an **arbitrary** physical address without faulting the image. Classifies
  the physical address space into typed regions (`AxlMemRegion` /
  `AxlMemRegionType`: RAM / RESERVED / ACPI / MMIO / UNMAPPED) sourced from
  the UEFI memory map overlaid with the PI **GCD** memory-space map (so MMIO
  the EFI map omits — PCI BARs — is classified). `axl_mem_phys_region_at` /
  `_region_count` / `_region_get` / `_region_refresh` enumerate it;
  `axl_mem_phys_is_accessible` gates access (best-effort, no pre-boot fault
  handler); an `AxlMemAccessPolicy` (`axl_mem_phys_get_policy` /
  `_set_policy`) permits every mapped type by default and can be tightened
  (RAM-only, read-only); and `axl_mem_phys_read_range` / `_write_range` do
  bulk width- and alignment-aware access (1/2/4/8), refusing a misaligned or
  inaccessible span with `AXL_ERR` instead of faulting.

- **`AxlIoRegion`** (`<axl/axl-mem-region.h>`) — the I/O-port-space sibling of
  `AxlMemRegion`. Classifies the x86 I/O port address space (`AxlIoRegion` /
  `AxlIoRegionType`: IO / RESERVED / UNMAPPED) from the PI GCD I/O-space map
  via `axl_io_region_at` / `_count` / `_get` / `_refresh`, with
  `axl_io_is_accessible` and width-aware `axl_io_read_range` / `_write_range`
  (1/2/4) over the existing `axl_io_port_*`. Classification works on any arch
  (empty on AArch64); port access is x86-only (`AXL_ERR` elsewhere), and an
  I/O read may have device side effects.

- **`axl_loop_set_intercept_break`** / **`axl_loop_get_intercept_break`**
  (`<axl/axl-loop.h>`) — control whether a bare Ctrl-C quits the loop, so a
  GUI app can own the keystroke instead of the runtime exiting.

- **`axl_piece_tree_load_encoded_cached`** (`<axl/axl-piece-tree.h>`) — load
  a text file with encoding detection while sharing a page cache across
  documents (the buffer-source path for an editor that opens many files).

- **`AxlRegex` bounded repetition** (`<axl/axl-regex.h>`) — the matcher now
  supports `{n}` / `{n,}` / `{n,m}` / `{,m}` interval quantifiers (desugared
  to the base quantifiers; a repeated capture group resolves to its last
  match, POSIX-style).

### Changed

- **`axl_sys_get_memory_size`** now sums the `AXL_MEM_REGION_RAM` regions of
  the shared region map (one memory-map walk instead of its own). The total
  is GCD-aware, so on firmware where the GCD reports usable system memory the
  EFI map omits it is counted too — normally identical to the previous value
  (pinned by a test on the reference platform).

- **`run-qemu.sh`** gained `SHOT_WAIT` to decouple the pre-screenshot settle
  delay from `--timeout` (steadier screenshot/GUI captures in tests).

## 1.0.1 — 2026-06-05

Build/CI hygiene only — no API or behavior change from 1.0.0 (the 1.0.0
artifacts are functionally identical). Fixes two CI-only failures that
surfaced on the 1.0.0 tag:

### Fixed

- Compositor: spell a correct array-of-pointers allocation as
  `sizeof(AxlGfxRegion *)` so CI's older clang-tidy stops raising a
  `bugprone-sizeof-expression` false positive (the allocation size was
  already correct).
- CI: `test-input-modifiers-qemu.sh` no longer runs in CI — its QMP pointer
  injection does not deliver on headless GitHub runners. It remains a local
  pre-release check. `docs/RELEASING.md` gained a "watch CI green on `main`
  before tagging" gate to catch this class of failure before a tag.

## 1.0.0 — 2026-06-05

First stable release. Since 0.24.0: a deferred surface compositor with a
cursor and exact region algebra, a linear-time regular-expression engine,
a first-class UEFI driver-authoring surface (Type-A protocol publishers and
Type-B Driver Model bindings), `AxlBytes` / `AxlHmac` / `AxlRand`, GOP
display-mode control, and a built-in monospace font — plus the one breaking
cleanup below.

### Added

- **UEFI driver-authoring surface** (`<axl/axl-driver.h>`) — author UEFI
  drivers in plain AXL C, with no EDK2 source tree and no raw EFI types in
  the common path. `axl_protocol_install` / `axl_protocol_uninstall`
  publish a protocol interface — the Type-A resident-service /
  protocol-publisher driver. For full UEFI **Driver Model** (Type-B)
  drivers, `AxlDriverBinding` + `axl_driver_binding_install` /
  `axl_driver_binding_uninstall` manage the `EFI_DRIVER_BINDING_PROTOCOL`
  mechanics for you — the EFIAPI `Supported`/`Start`/`Stop` thunks and the
  `OpenProtocol(BY_DRIVER)` ownership bookkeeping — so you write three
  callbacks against `AxlHandle`, no EFI types. `axl_driver_connect_handle`
  / `axl_driver_disconnect_handle` drive a controller's bind / unbind.
  Worked examples in `sdk/examples/{smbus-hc-shim,binding-driver}.c` and a
  guide in `docs/AXL-Driver-Authoring-Guide.md`.

- **GOP display-mode control** (`<axl/axl-gfx.h>`) — query and switch the
  firmware's graphics output modes: `axl_gfx_mode_count`,
  `axl_gfx_query_mode` (an `AxlGfxMode`'s index + dimensions),
  `axl_gfx_current_mode`, `axl_gfx_find_mode` (by width × height),
  `axl_gfx_set_mode` (switch), and `axl_gfx_max_mode` (pick the
  largest-area mode — the usual "use the biggest display" call).

- **`axl_ttf_mono_default`** (`<axl/axl-truetype.h>`) — a built-in
  monospace font, the fixed-width companion to the bundled default
  proportional face (no external font file required).

- **`AxlCompositor`** (`<axl/axl-compositor.h>`) — a deferred,
  retained-mode surface compositor (a wlroots-`wl_scene`-style scene
  graph for UEFI GOP). Surfaces are nodes in a tree (`axl_surface_create`
  / `_destroy`, `_move` / `_resize` / `_raise` / `_lower` /
  `_set_parent`); each carries an off-screen buffer (`axl_surface_buffer`)
  you draw into, and the compositor composites the tree to its output and
  presents it (`axl_compositor_composite` / `_present`). Composition is
  damage-driven and occlusion-aware: per-surface `axl_surface_damage`
  accumulates an exact region, `axl_compositor_get_damage_region` reports
  it, opaque surfaces (`axl_surface_set_opaque`) cull what is hidden
  behind them, and only the damaged region is recomposited. Surfaces
  support per-surface `axl_surface_set_opacity` (gamma-correct),
  `axl_surface_set_per_pixel_alpha`, `axl_surface_set_backdrop_blur` (the
  dialog veil), visibility, and absolute/output coordinate mapping
  (`axl_surface_get_absolute` / `_to_output` / `_from_output`). A **seat**
  routes input: `axl_compositor_pointer_event` hit-tests and dispatches to
  the surface under the pointer (with an optional `axl_surface_set_input_region`),
  `axl_compositor_pointer_grab` / `_pointer_grab_chain` / `_pointer_ungrab`
  implement modal and popup-chain grabs, and
  `axl_compositor_set_keyboard_focus` / `_key_event` route keys —
  delivered to an `AxlSurfaceListener` (`axl_surface_set_listener`) whose
  pointer callbacks carry the live keyboard modifiers and a click count.
  **Frame callbacks** (`axl_surface_request_frame` + an attached frame
  clock) throttle redraw to present.

- **`AxlCursor`** (`<axl/axl-cursor.h>`) — a software mouse-cursor
  compositor (the "never writes the scene" overlay): `axl_cursor_new` /
  `_free`, a built-in arrow or a custom `axl_cursor_set_image`,
  `_show` / `_hide`, and motion by absolute position (`axl_cursor_move`)
  or relative delta (`axl_cursor_move_rel`). It composites the cursor as
  the topmost overlay above any scene (the compositor wires it in
  automatically) and offers a standalone save-under mode
  (`axl_cursor_lift` / `_drop`) for direct-to-screen consumers that have
  no compositor.

- **`AxlGfxRegion`** (`<axl/axl-gfx-region.h>`) — exact banded
  rectangle-set algebra (a pixman/X11-`miregion`-style region), the
  substrate under the compositor's damage and occlusion tracking. A
  region is a canonical, y-x-banded set of rectangles supporting
  `axl_gfx_region_union` / `_subtract` / `_intersect` (and `_rect`
  variants), `_translate`, `_bounds`, `_contains_point` /
  `_intersects_rect`, `_equal`, and rectangle iteration
  (`_num_rects` / `_get_rect`). Exact by construction, with an
  `axl_gfx_region_is_lossy` flag for the bounded-storage fallback.

- **Animated-image decode** — `axl_pixmap_decode_anim`
  (`<axl/axl-pixmap.h>`) decodes a multi-frame GIF into an `AxlPixmapAnim`
  (per-frame pixmaps + delays), freed with `axl_pixmap_anim_free`. Feeds
  an animated-image widget driven by the compositor frame clock.

- **`AxlNTree` move + reverse iteration** (`<axl/axl-ntree.h>`) —
  `axl_ntree_move_after` / `_move_before` re-order a node among its
  siblings without detaching and re-inserting, and
  `axl_ntree_iter_init_reverse` walks children last-to-first (the order
  the compositor needs for top-down hit-testing).

- **Input: `axl_input_detach_key`** (`<axl/axl-input.h>`) — releases a
  keyboard slot taken by a compositor key attach (the counterpart to the
  attach), and pointer events now carry the live keyboard modifier state
  so consumers can implement Shift+wheel / Ctrl+click.

- **`AxlRegex`** (`<axl/axl-regex.h>`) — a regular-expression matcher
  over the `axl-find.h` byte-source seam. A *compiled* pattern
  (`axl_regex_new` → search many times) driven by a Thompson NFA / Pike
  VM, so match time is linear (O(pattern × input)) for every pattern —
  no catastrophic backtracking / "ReDoS". Supports literals, `.`, greedy
  and lazy quantifiers, `^ $`, `|`, capture groups `( )`, classes
  `[...]`/`[^...]`, and `\d \w \s` (+ negations); `axl_regex_search` /
  `_search_buf` / `_search_captures`, `axl_regex_capture_count`, compile
  flags `CASELESS`/`MULTILINE`/`DOTALL`, and an `ANCHORED` match flag.
  `axl_text_buffer_find_regex` / `axl_piece_tree_find_regex` run a
  compiled regex over those sources. Leftmost (Perl/`grep -P`) semantics;
  backreferences are intentionally unsupported (they would force
  backtracking). Verified on both arches incl. capture, anchored, flags,
  compile-error, find-all, ReDoS, and OOM-injection paths.

- **`grep -E`** — the `grep` tool gains `-E` / `--extended-regexp` to
  match an AxlRegex pattern (the first consumer of the new engine);
  without `-E` it keeps the literal Boyer-Moore-Horspool fast path. `-i`
  composes (case-insensitive regex), and a malformed pattern reports its
  offset and exits 2.

- **AxlBytes adoption** — consumers of the new buffer type, all
  additive (existing APIs unchanged):
  - `axl_file_get_bytes` (`<axl/axl-fs.h>`) reads a whole file into an
    `AxlBytes`, wrapping the read buffer with no extra copy.
  - `axl_clipboard_get_bytes` (`<axl/axl-clipboard.h>`) returns a stable
    snapshot of the clipboard that survives later `axl_clipboard_set` /
    `_clear` — unlike the borrowed pointer from `axl_clipboard_get`,
    which the next clipboard operation invalidates. (The shm-backed,
    boot-persistent clipboard storage is unchanged.)
  - `axl_http_response_set_bytes` (`<axl/axl-http-server.h>`) serves an
    `AxlBytes` as the response body (copies into the owned body — the
    contiguous send copies into the transmit buffer regardless, so use
    `set_file` / `set_streamer` for large payloads), and
    `axl_http_client_response_get_bytes` (`<axl/axl-http-client.h>`)
    snapshots a response body into an `AxlBytes` that outlives the
    response.

- **`AxlBytes`** (`<axl/axl-bytes.h>`) — an immutable, reference-counted
  byte buffer mirroring GLib's `GBytes`. A read-only `(data, size)` blob
  shared across owners without copying: `axl_bytes_new` (copy) /
  `_new_take` (own a heap block) / `_new_static` (borrow static data),
  `_ref` / `_unref` (+ AUTOPTR), `_get_data` / `_get_size`, and
  `_new_from_bytes` for a zero-copy sub-range that keeps its parent
  alive. Content `axl_bytes_hash` / `_equal` / `_compare` (usable as
  AxlHashTable key callbacks). The shared currency for data flowing
  between subsystems — HTTP bodies, file contents, shared-memory
  segments. Single-threaded refcount (UEFI BSP).

- **`AxlHmac`** (`<axl/axl-hmac.h>`) — keyed-hash message
  authentication (HMAC, RFC 2104) over the existing AxlChecksum digest
  engine (MD5 / SHA-1 / SHA-256), mirroring GLib's `GHmac`. No
  `AXL_TLS=1` / mbedTLS dependency. `axl_hmac_new` / `_update` /
  `_get_string` / `_get_digest` / `_free` (+ AUTOPTR) and a one-shot
  `axl_compute_hmac`. Keys longer than the 64-byte block are hashed
  down per the RFC; empty keys are valid. For API tokens, signed
  cookies, webhook signatures — prefer HMAC-SHA256 for new designs.
  Verified against the RFC 2202 / 4231 test vectors.

- **`AxlHashTable` / `AxlArray` GLib-parity functions.** Hash table:
  `axl_hash_table_get_keys` / `_get_values` (borrowed-pointer
  `AxlList`s), `_find` (first value matching a predicate), `_add`
  (set idiom — value aliases the key), `_remove_all` (clear, keeping
  the bucket array), and the built-in hashers/comparators
  `axl_int_hash`/`_int_equal`, `axl_int64_hash`/`_int64_equal`,
  `axl_double_hash`/`_double_equal` (the double hasher normalizes
  -0.0 so it matches +0.0). Array: `axl_array_insert` / `_prepend`
  (value mode) and `axl_array_insert_ptr` / `_prepend_ptr` (pointer
  mode), matching `g_array_insert_val` / `g_ptr_array_insert`.

- **`AxlRand`** (`<axl/axl-rand.h>`) — a deterministic, seedable
  pseudo-random number generator mirroring GLib's `GRand`
  (xoshiro256** seeded through SplitMix64). The complement to
  `axl_rng_bytes` (`<axl/axl-rng.h>`), which draws hardware entropy
  and has no reproducible mode: reach for `AxlRand` when you want
  repeatable streams — test fixtures, sampling, retry-backoff jitter,
  procedural graphics, shuffling. A given seed produces a
  byte-identical stream on x86-64 and AArch64 (the output is a defined
  64-bit word sequence; `uint32` is its high half, `double` uses the
  53-bit construction, `double_range` avoids fused multiply-add, and
  `bytes` is little-endian). `axl_rand_int_range` is unbiased
  (rejection-sampled). Includes a process-global stream
  (`axl_random_*`, mirroring `g_random_*`). NOT cryptographically
  secure — use `axl_rng_bytes` for nonces, keys, and tokens.

### Removed

- **`axl_protocol_register_guid` / `axl_protocol_unregister_guid`**
  (`<axl/axl-sys.h>`) — removed. They duplicated the newer
  `axl_protocol_install` / `axl_protocol_uninstall`
  (`<axl/axl-driver.h>`), hand-rolling the same raw firmware install over
  a parallel path. Callers that registered a *bare GUID* should use
  `axl_protocol_install(guid, iface, &handle)`; the name-based
  `axl_protocol_register` / `_register_multiple` / `_unregister` family is
  unchanged (it now sits on the same primitive).

## 0.24.0 — 2026-06-01

### Added

- **`AxlRBTree`** (`<axl/axl-rb-tree.h>`) — a generic, intrusive,
  augmentable red-black tree. The caller embeds an `AxlRBNode` in its own
  struct (the tree never allocates nodes) and descends to the insertion
  point itself, so one tree serves ordered maps, order-statistic trees,
  and weighted positional trees. An optional `recompute` callback keeps a
  cached subtree aggregate (size, byte/newline sums, …) exact across
  every edit in O(log n). Distinct from `AxlTree` (a non-intrusive
  key→value AVL map). Clean-room Apache-2.0 implementation.

- **`AxlPieceTree`** (`<axl/axl-piece-tree.h>`) — an out-of-core,
  editable text buffer for large files. The original file is read on
  demand through `AxlFileView` while edits accumulate in an append-only
  add buffer; a piece tree (spans in an `AxlRBTree` augmented with
  subtree byte/newline sums) gives O(log n) offset↔line mapping and
  edits, so editing a multi-gigabyte file costs memory proportional to
  the edits, not the file. Streaming crash-safe `axl_piece_tree_save`.
  **Built-in unlimited undo/redo** (`axl_piece_tree_undo` / `_redo`,
  configurable depth, nestable grouping, and `_undo_checkpoint` for
  accumulate-until-break / VS Code-style smart grouping) — zero-copy
  because the buffers are immutable/append-only. Line semantics match
  `AxlTextBuffer`
  (interchangeable for a renderer); for memory-resident buffers use
  `AxlTextBuffer`.

- **`AxlTextBuffer`** (`<axl/axl-text-buffer.h>`) — a growable, editable
  byte buffer with an integral line index, for interactive text editing:
  a gap buffer for O(1) amortized inserts/deletes at a moving cursor,
  plus an incrementally-maintained newline index giving O(log n)
  byte-offset ↔ line-number mapping (`axl_text_buffer_line_of_offset` /
  `_line_bounds` / `_line_count`). Byte-oriented (`'\n'` is the only
  special byte); content is read out via `axl_text_buffer_get`. Mirrors the
  piece tree's caret surface — `axl_text_buffer_get_alloc` and
  `axl_text_buffer_cp_align` / `_cp_next` / `_cp_prev` (UTF-8 navigation) —
  so one editor renderer can drive both the small in-memory fields and the
  large out-of-core document.

- **`axl_file_write_atomic`** — crash-safe whole-file write: writes to a
  temp sibling, flushes, then replaces the target by rename, so a power
  loss never leaves the target half-written (the complete data is always
  in either the target or `<path>.tmp`). Cleans up the temp on failure.
  Builds on the existing `axl_file_rename` / `axl_file_delete`.

- **`AxlPageCache`** (`<axl/axl-page-cache.h>`) — a fixed-capacity LRU
  cache of equal-sized pages backed by a caller-supplied fill function.
  Zero-copy: a lookup returns a borrowed pointer into the resident
  frame; on a miss the least-recently-used frame is evicted and refilled
  in place. Capacity-only and integer-indexed, distinct from the TTL,
  string-keyed, copy-in/copy-out `AxlCache`. Windows any large,
  randomly-addressed backing store where only the hot pages should stay
  resident.

- **`AxlFileView`** (`<axl/axl-file-view.h>`) — an mmap-like windowed
  view over a file, built on `AxlPageCache` + `axl_pread`. The file is
  never loaded whole; only the hot pages are resident. `axl_file_view_read`
  copies a range out (spans pages, clamps at EOF) and `axl_file_view_page`
  borrows a zero-copy pointer into one resident page. The software-cache
  design is deliberate: MMU demand paging is unworkable in UEFI (a fault
  handler would block on filesystem I/O outside the TPL model, and a FAT
  file has no physical backing to zero-copy map), so a "real" mmap would
  copy pages in through the FS driver anyway.

- **`AxlPieceTree` editor substrate** — additions that turn the piece
  tree into the backing store for a VS Code / Notepad++-class editor:
  - **Search** — `axl_piece_tree_find(pt, needle, len, from, flags, *out)`
    finds a byte substring across the virtual document (cross-piece),
    with `AXL_FIND_CASE_INSENSITIVE` / `_BACKWARD` / `_WHOLE_WORD`. Backed
    by the same Boyer–Moore–Horspool engine `grep` uses (sub-linear
    average) — via `axl_strstr_len` / `axl_strcasestr_len` (forward) and
    `axl_strrstr_len` / `axl_strrcasestr_len` (backward); a byte-exact
    fallback preserves needles that contain a NUL.
  - **Dirty tracking** — `axl_piece_tree_is_modified` is save-point aware
    (cleared by save / load, set by edits, cleared again when undo/redo
    returns to the saved state).
  - **Batch edits** — `axl_piece_tree_apply_edits(pt, AxlEdit[], n)`
    applies a set of original-coordinate edits as one undo group
    (replace-all, multi-cursor, column edit).
  - **Line iterator** — `axl_piece_tree_line_iter_init` / `_next`
    (`AxlPieceLineIter`) for one O(n) pass over every line;
    `axl_piece_tree_line_iter_init_at(pt, it, start_line)` starts deep in a
    file in O(log n) (render a viewport without walking earlier lines).
  - **Caret support** — `axl_piece_tree_undo` / `_redo` report the
    affected range (`affected_offset` + `affected_len`, both optional) so
    the editor can place the caret / re-select at the edit site;
    `axl_piece_tree_cp_align` / `_cp_next` / `_cp_prev` step UTF-8
    codepoint boundaries (caret left/right, click-to-offset snapping);
    `axl_piece_tree_get_alloc` returns a malloc'd NUL-terminated copy of a
    range (selection-copy / measurement).
  - **Encoding-aware I/O** — `axl_piece_tree_load_encoded` detects a
    file's encoding (UTF-8 ± BOM, UTF-16 LE/BE) and decodes to a UTF-8
    document — plain UTF-8 stays out-of-core, others are transcoded
    (surrogate-aware) into a memory-resident document — reporting the
    detected encoding + BOM so `axl_piece_tree_save_encoded` can
    round-trip them (crash-safe write; plain UTF-8 streams via
    `axl_piece_tree_save`).
  - **Line endings** — `axl_piece_tree_detect_eol` classifies the
    document's terminators (`AXL_EOL_LF` / `CRLF` / `CR` / `MIXED`);
    `axl_piece_tree_set_eol` makes save normalize every terminator to a
    chosen style while streaming (line-ending conversion without
    materializing); and `line_bounds` / the line iterator now exclude a
    trailing `\r` of a CRLF pair so a renderer gets clean line content.
  - **Read-only mode** — `axl_piece_tree_set_read_only` /
    `_is_read_only` make insert / delete / apply_edits return AXL_ERR
    without changing the document (reads, search, and save still work).
  - **Backing-change detection** — `axl_piece_tree_backing_changed`
    compares the backing file's current size / mtime against the values
    captured at open, so an out-of-core editor can detect an external
    change (or deletion) and offer a reload.
  - **Shared page cache** — `axl_piece_tree_open_cached(path, cache)`
    opens a document out-of-core borrowing a caller-owned shared
    `AxlPageCache`, so one bounded frame budget serves many open files.
  - **Save-over-self recipe** (documented, no new API) — saving over the
    open out-of-core file is a rebase; the consumer composes
    `save`→`free`→`axl_file_move`→`open` (undo resets, reopened document
    is a bounded single piece), or Save-As to a new path (keeps undo).
    See `src/data/README.md`.

- **Multi-tenant `AxlPageCache`** — `axl_page_cache_new_shared` creates a
  fill-less cache that several owners share through `axl_page_cache_fetch`
  (keyed by `(owner, page_index)`, one global LRU, fill supplied per
  call); `axl_page_cache_drop_owner` reclaims a closing owner's frames.
  The single-tenant `axl_page_cache_get` is now the same primitive with
  the cache as its own owner. `axl_file_view_open_cached(path, cache)`
  opens a view that borrows a shared cache (dropping only its own frames
  on close) — so an editor caps total resident pages across every open
  file instead of giving each its own fixed pool.

- **UTF-16 ↔ UTF-8 transcoding** (`<axl/axl-str.h>`) —
  `axl_utf16_to_utf8` / `axl_utf8_to_utf16`: surrogate-aware,
  length-counted (NUL is not a terminator), with a NULL-destination
  measuring mode and clean truncation on a codepoint boundary. Unlike the
  BMP-only UCS-2 helpers these handle U+10000..U+10FFFF.

- **`axl_strrcasestr` / `axl_strrcasestr_len`** (`<axl/axl-str.h>`) —
  reverse (last-occurrence) case-insensitive substring search, completing
  the {forward, reverse} × {sensitive, insensitive} family (the missing
  fourth corner — used by `AxlPieceTree`'s backward case-insensitive find).

- **`axl_detect_encoding`** (`<axl/axl-stream.h>`) — sniff a text file's
  encoding from a leading sample: UTF-8 / UTF-16 LE / UTF-16 BE BOM, then
  a BOM-less interleaved-NUL heuristic, reporting whether a BOM was
  present (so a caller can round-trip it on save).

- **`AxlShm`** (`<axl/axl-shm.h>`) — boot-persistent named shared memory,
  the UEFI analog of POSIX `shm_open` + `mmap` (or System V
  `shmget`/`shmat`). `axl_shm_open(name, size, flags, &size)` creates or
  opens a fixed-size region that **outlives the app that created it** and
  is reachable by any later app in the same boot; `axl_shm_unlink` /
  `axl_shm_exists` round it out. UEFI's single flat address space means
  there is no map/attach step — the returned pointer *is* the region.
  Volatile (boot-services RAM; gone at reboot / `ExitBootServices`) — not
  NVRAM, no flash wear, capacity is system RAM. The name is hashed to a
  GUID and the region published as a data-only protocol from
  `EfiBootServicesData`, which survives image unload.

- **`AxlClipboard`** (`<axl/axl-clipboard.h>`) — a cut / copy / paste
  clipboard (UEFI has no system one). One owned byte buffer plus an
  optional MIME type: `axl_clipboard_set` copies bytes in (OOM leaves the
  prior clipboard intact), `axl_clipboard_get` borrows a pointer valid
  until the next set/clear, and `axl_clipboard_clear` empties it.
  Byte-oriented and content-agnostic (text, a UTF-16 region, a serialized
  selection, an image). Backed by an `AxlShm` segment, so it is
  **cross-app within a boot** — copy in one app, paste in another, with no
  driver.

- **`clip` / `paste` tools** — command-line clipboard front end
  (pbcopy / pbpaste for UEFI): `some-tool | clip` copies stdin to the
  clipboard (`-m` tags a MIME type, `--clear` empties it); `paste` writes
  the clipboard to stdout (`--mime` prints the MIME type). Because the
  clipboard is `AxlShm`-backed, `clip` and `paste` are separate
  invocations that share it across the boot.

## 0.23.0 — 2026-06-01

### Added

- **`axl_gfx_blit_rect`** — blit a `w×h` sub-rectangle of a larger
  source image to the active target. `src_stride` is the source's full
  row width in pixels and `(src_x, src_y)` is the sub-rect's top-left, so
  a consumer can blit one cell of a sprite sheet each frame without
  CPU-copying the cell out first. Raw target coordinates (not
  transform-aware), same pixel/alpha semantics and destination clipping
  as `axl_gfx_blit`; returns `AXL_ERR` on NULL buffer or zero width/
  height. `axl_gfx_blit` is now a thin wrapper over the same core
  (`stride = w`, source origin `0,0`).

- **`axl_json_get_object`** — navigate into a named nested object and
  get back a sub-reader scoped to it (the object analog of
  `axl_json_array_begin`). Chains for deeper paths and composes with all
  the flat getters and `axl_json_array_begin`. Like array elements, the
  sub-reader borrows the parent's token array (do not free it). Closes
  the JSON reader's gap of having flat key getters + array iteration but
  no named-nested-object navigation.

## 0.22.0 — 2026-05-31

This release is the AGT dependency floor. It rounds out the 2D
graphics stack (a retained display list, arbitrary-path and
quad/transform clipping, multi-line text, stroking, blend modes, an
analytic FreeType rasterizer, gamma-correct compositing, pattern fill,
and a direct-framebuffer present path with dirty-rectangle damage), adds
a new SIMD substrate (`AxlCpu` feature detection + AVX state-enable, with
SIMD-dispatched blur and source-over blend kernels), consolidates all 2D
transforms into a single 3×3 `AxlTransform` type, and adds the `AxlNTree`
/ `AxlTree` containers, a shortest-round-trip `axl_dtoa`, and a standalone
`axl_qsort`.

### Added

- **AxlCpu (new module, `<axl/axl-cpu.h>`).** Runtime SIMD feature
  detection and CPU state management. `axl_cpu_simd_tier` reports a
  per-CPU tier; a broad feature catalog covers SSE through AVX-512 plus
  SHA-NI, AES, and bit-manipulation on x86, and AES/SHA/CRC32/FP16/
  DotProd/SVE on aarch64. `axl_cpu_enable_avx` / `axl_cpu_enable_avx512`
  arm the AVX state bits (CR4.OSXSAVE + XSETBV); SSE4.x / AES / SHA-NI
  need no enable step.

- **SIMD-accelerated AxlGfx kernels.** Buffer blur is SIMD-dispatched
  (AVX2 / SSE4.1 / NEON, bit-exact with the scalar path, ~1.2x–1.9x).
  Source-over blend fill is SIMD-dispatched (SSE2 / AVX2 / NEON,
  ~7x–11x, bit-exact via the integer /255 trick). Both fall back to
  scalar on CPUs without the feature.

- **AxlGfx present pipeline (Phases G17/G18).** `axl_gfx_pack_pixel`
  + `AxlGfxPixelOrder` pack a buffer into a framebuffer's native pixel
  layout; the present path writes the framebuffer directly (BGRA memcpy
  / RGBA swap) with a Blt fallback for bitmask / blt-only / unknown-FB
  modes. Dirty-rectangle damage tracking lands via
  `axl_gfx_buffer_present_rect` and per-buffer
  `add_damage` / `present_damage` / `clear_damage` / `get_damage`. On
  x86 the present uses non-temporal streaming stores (`_mm_stream` +
  `SFENCE`) to avoid polluting the cache with write-only framebuffer
  traffic.

- **AxlGfx gamma-correct compositing (Phases G15/G15b).** Opt-in
  linear-light blending via `axl_gfx_set_gamma_correct` /
  `axl_gfx_get_gamma_correct` / `axl_gfx_reset_gamma_correct`, plus
  public `axl_gfx_srgb_to_linear` / `axl_gfx_linear_to_srgb`. Gradient
  ramps are gamma-corrected when the mode is enabled. Off by default —
  existing sRGB-space output is unchanged unless a caller opts in.

- **AxlGfx pattern fill (Phase G12).** `axl_gfx_fill_pattern` tiles a
  source buffer across a destination region with `AxlGfxRepeat`
  (repeat / reflect / pad).

- **AxlGfx retained display list (Phase G9).** `axl_gfx_display_list`
  records draw / gradient / transform ops for replay, with a textual
  dump for inspection and testing.

- **AxlGfx clipping (Phase G10 + transform).** `axl_gfx_push_clip_path`
  (arbitrary-path clip), `axl_gfx_push_clip_quad` (convex-quad clip),
  and `push_clip_rect_transformed` (perspective-correct transformed-rect
  clip), honored by all writers.

- **AxlGfx text (Phases G11, G7).** `axl_ttf_draw_box` for multi-line
  text with word wrap; a glyph cache with horizontal subpixel
  positioning; `axl_ttf_draw_affine` for rotated / sheared vector text.

- **AxlGfx stroking (Phase G8).** Width-honoring stroke with round
  joins / caps, configurable cap/join styles (`AxlGfxStrokeStyle`), and
  dashed strokes. The stroker now lives in `src/gfx/axl-gfx-stroke.c`.

- **AxlGfx blend modes (Phase G13).** Separable blend modes
  (multiply / screen / overlay / darken / lighten / add) with
  `axl_gfx_reset_blend_mode`.

- **AxlGfx analytic rasterizer (Phase G14).** Anti-aliased path fills
  via a vendored, standalone FreeType `ftgrays` rasterizer.

- **AxlGfx transform-aware blit + color parsing.**
  `axl_gfx_blit_affine` (bilinear, transform-aware image blit);
  `axl_gfx_color_parse` parses CSS hex color strings
  (`#RGB` / `#RGBA` / `#RRGGBB` / `#RRGGBBAA`) to an `AxlGfxPixel`.

- **Drop shadow + buffer blur (Phase G6).** `axl_gfx_buffer_blur` and
  `axl_gfx_draw_shadow`.

- **Path + rounded-rect gradient fills (completes Phase G5).** The
  follow-ups promised in 0.21.0 — gradients now fill arbitrary paths and
  rounded rectangles, not just axis-aligned rectangles.

- **AxlNTree + AxlTree containers.** `<axl/axl-ntree.h>` (generic n-ary
  tree, the GLib `GNode` equivalent) and `<axl/axl-tree.h>` (balanced,
  AVL-backed sorted map, the GLib `GTree` equivalent), both with
  callback-free pull iterators. They reuse the existing
  `AxlDestroyNotify` / `AxlCompareDataFunc` callback types.

- **`axl_dtoa` (AxlFormat).** Shortest round-trippable double→decimal
  conversion (Grisu2), with no precision cap. AxlFormat's `%f` is
  rebuilt on it and `%e` / `%g` are added.

- **`axl_qsort` (AxlSort).** A standalone introsort API;
  `axl_array_sort` now delegates to it.

- **AxlMath matrix/vector ops.** `mat3` inverse / determinant, `vec2`
  geometry helpers, and affine↔mat3 converters. `<axl/axl-math.h>` is
  now included directly from the `<axl.h>` umbrella (previously only
  reachable transitively).

- **AxlInput modifier state.** Keyboard modifier and lock state are
  plumbed through to input events.

### Changed

- **One transform type — `AxlTransform`.** The 2D transform surface is
  consolidated into a single 3×3 (projective) `AxlTransform`. The
  separate `AxlGfxAffine` type is removed and multiplication now follows
  cairo's a-first convention. Rasterization is perspective-correct for
  blit and text. Callers that used the interim `AxlGfxAffine` API must
  move to `AxlTransform`.

### Fixed

- **ftgrays pool-estimate underflow.** A `max_ex - min_ey` typo (should
  be `-min_ex`) in the vendored FreeType rasterizer could hang or
  corrupt `fill_path` on narrow-x / high-y bounding boxes (e.g. a glyph
  or rect rotated high on the surface). The `FT_QNEW_ARRAY` shim is also
  hardened against `size_t` overflow.

- **Stroke dashing divide-by-zero.** Guarded the `dash_advance_` modulo
  against a static-analyzer-flagged divide-by-zero.

### Notes

- **SIMD negative result (documented, not a regression).** The
  `blit_transform` sampler was measured ~4.6x *slower* under AVX2 (the
  per-pixel `set_pd` plus AVX/SSE transition costs dominate a gather +
  put-bound kernel), so it is kept scalar. SIMD wins multi-pixel integer
  kernels (blur, blend) and loses on per-pixel float / gather / put-bound
  ones.

- **Build/CI.** The CI `clang-tidy` lint runs one file per process to
  stop intermittent `security.ArrayBound` false positives.

## 0.21.0 — 2026-05-29

### Added

- **`axl_ttf_default()`** — a shared, built-in TrueType font (a ~23 KB
  DejaVu Sans subset: ASCII + Latin-1 + common typographic
  punctuation) so consumers get vector text without bundling a font
  asset. Caller does not own it (mirrors `axl_gfx_default_font`).
  Dropped by `--gc-sections` when unreferenced, so consumers that load
  their own font pay no size cost. DejaVu's Bitstream Vera license is
  vendored and documented in `THIRD_PARTY.md` (stb_image / stb_truetype
  are now documented there too).

- **AxlGfx gradients (Phase G5)** — `<axl/axl-gfx-gradient.h>`:
  `AxlGfxGradient` (linear axis or radial center+radius),
  `axl_gfx_gradient_add_stop` (up to 16 stops, alpha interpolated), and
  `axl_gfx_fill_rect_gradient`. Per-pixel sampling with clamped
  offsets; per-channel sRGB interpolation. Path / rounded-rect gradient
  fills are planned follow-ups.

- **`axl_pci_next_unfiltered()`** — enumeration variant that does NOT
  skip 0x0000 phantom slots (see Changed), for the rare consumer that
  needs raw config space.

### Changed

- **AxlGfx header layout.** `<axl/axl-gfx.h>` is now a thin umbrella
  over focused sub-headers — `axl-gfx-types.h`, `-surface.h`, `-draw.h`,
  `-path.h`, `-gradient.h` (plus `axl-font.h` / `axl-truetype.h` /
  `axl-pixmap.h`). `#include <axl/axl-gfx.h>` is unchanged for
  consumers; no function/type renames. Fixes a gap where `<axl.h>` did
  not surface AxlTtf / AxlPixmap — it now pulls the whole 2D library.

- **`axl_pci_format_name` renders VID:DID uppercase** (`%04X`), matching
  lspci / pci-ids / vendor-tool convention; lowercase was the outlier.
  The lspci and netinfo tools render PCI VID:DID uppercase to match.
  USB (`axl_usb_ids_format_name`) stays lowercase per lsusb convention;
  PCI bus addresses stay lowercase.

- **AxlArgs accepts negative-number positionals and POSIX `--`.**
  `-<digit>` / `-.<digit>` (e.g. `-1`, `-.5`) are treated as positionals
  rather than unknown flags, and a bare `--` ends option parsing for the
  current node (everything after is positional). Both are additive — the
  affected tokens previously errored, so no working invocation changes.

- **`axl_pci_next` skips 0x0000 phantom slots by default.** Some chipsets
  return all-zero config reads for disconnected slots/functions instead
  of all-ones, producing bogus 0000:0000 devices. Both 0x0000 and
  0xFFFF are reserved "no device" vendor IDs and are now skipped; use
  `axl_pci_next_unfiltered` to opt back in.

### Fixed

- **Stack out-of-bounds write in `axl_pci_addr_parse`** (security): an
  over-long address such as `"1:2:3:4.5"` wrote one element past the
  4-element `parts[]` array before returning an error, corrupting
  adjacent stack on hostile input. Now bounds-guarded.

- **`--help` alignment.** Positional argument help text now aligns in a
  fixed column with the flag / `-h` lines regardless of argument-name
  length (was a drifting, fixed-pad layout).

### Internal

- Static-analyzer cleanups (two `clang-analyzer` ArrayBound findings,
  one a real bug — see above), and a sweep removing downstream-consumer
  product names from example code and design docs (hardware-vendor
  names the library targets, e.g. the Dell IPMI transport, are kept).

## 0.20.1 — 2026-05-29

### Fixed

- **Packaged C++ artifacts.** The 0.20.0 `.deb`/`.rpm` shipped a
  C-only tree — `axl-c++` and `libaxl-cxx.a` were silently absent
  because the release runner lacked the ARM bare-metal toolchain
  and `install.sh` ran in auto (build-if-present) mode. The release
  workflow now installs the pinned toolchain, stages with `--cpp`
  (require mode — hard-fails if the toolchain is missing rather than
  silently dropping C++), and the package smoke test asserts
  `libaxl-cxx.a` (both arches) is present and links a C++ example to
  a PE32+ EFI binary. C-only consumers are unaffected. Adds
  `sdk/examples/hello.cpp`.

## 0.20.0 — 2026-05-29

This release adds three new public modules (AxlMath, AxlPixmap,
AxlTtf), an AxlInput event module, a full C++ toolchain, and a
broad 2D upgrade to AxlGfx. Pre-1.0, so the new gfx/input surface
may still move in subsequent releases.

### Added

- **C++ support.** New `axl-c++` compiler driver and `libaxl-cxx.a`
  per arch (operator `new`/`delete`, `__cxa_pure_virtual`). The
  runtime now walks `.init_array` so C++ static initializers run
  before `main`. `axl-cc` dispatches by file extension; `install.sh`
  auto-detects the ARM bare-metal C++ toolchain (no opt-in flag).
  `libaxl-cxx.a` does not link libstdc++, so pure-C consumers incur
  no new runtime dependency. AArch64 library, `axl-cc`, and CMake
  invocations now pass `-ffixed-x18`.

- **AxlMath** — new module `<axl/axl-math.h>`. libm-free
  `axl_sin`/`cos`/`sqrt`/`floor`/`ceil`/`fabs`/`fmod`/`ln`/`exp`/
  `pow`/`atan`/`atan2`/`asin`/`acos`; `axl_lerp` + a 9-function
  easing palette; `clamp`/`min`/`max`/`remap`/`step`/`smoothstep`;
  bit math (`clz`/`ctz`/`popcount`/`log2i`/`round_up_pow2`);
  saturated arithmetic (`sat_add_u8`/`sat_sub_u8`/`sat_mul_u16`);
  geometry helpers (rect/segment/circle); `AxlVec2` + `AxlMat3`
  linear algebra; math constants. Compile-time hardware fast paths
  for sqrt/floor/ceil/fabs and an FMA Horner evaluation are gated
  on the target `-march`.

- **AxlPixmap** — new module. Image decode via stb_image
  (PNG/JPG/GIF/BMP).

- **AxlTtf** — new module. Vector text via stb_truetype, including
  glyph rasterization (`axl_ttf_draw`).

- **AxlInput** — new module `<axl/axl-input.h>`. Input event types
  attached to the event loop via the source pattern:
  `axl_input_attach_mouse` (EFI_SIMPLE_POINTER_PROTOCOL),
  `axl_input_attach_key`, `axl_input_attach_touch`.

- **AxlGfx 2D upgrade.** Line / rect-outline / polyline primitives
  (Bresenham); alpha compositing with RGB convenience macros and a
  named color palette; double-buffering (`AxlGfxBuffer` + draw-target
  redirect) and `axl_gfx_get_current_target()` to save/restore the
  active target across nested callers; push/pop clipping-rectangle
  stack applied to fill/blit/draw_text; `AxlGfxPath` with scanline
  `fill_path` + `fill_rounded_rect`; an affine transform stack
  integrated path-side; `axl_gfx_fill_rect_i` (signed-coordinate
  variant for off-screen widget rendering). Font handling refactored
  into an `AxlFont`/`AxlGlyph` abstraction with font-metrics queries
  for text layout; GNU Unifont 16.0.04 added as a second built-in
  font; text rendering is now UTF-8-first (`axl_utf8_decode`).

- **`axl-cc -c`** (compile-only) plus `.o`/`.a` pass-through, for
  staged/multi-file builds.

- **`run-qemu.sh --gpu`** flag with arch-aware GPU device wiring;
  `--screenshot` now honors the destination extension (PIL fallback
  for PNG).

### Changed

- **All public macros now carry a module prefix.** Math macros were
  renamed accordingly (e.g. `AXL_MATH_PI`); bare `AXL_`-prefixed
  names are reserved for project-wide infrastructure. Consumers using
  the previous unprefixed math macros must update to the new names.

## 0.19.2 — 2026-05-23

### Added

- **`axl_shared_driver_unload(name)`** — launcher-side teardown
  primitive in `<axl/axl-shared-driver.h>`. Resolves the driver's
  protocol-bearing handle via `LocateHandleBuffer(ByProtocol,
  GUID)`, then `axl_driver_unload` (which fires the driver's
  registered unload callback → `axl_shared_driver_unpublish` runs
  → image pages freed). Returns AXL_OK when the driver isn't
  loaded — post-condition "driver not resident" already holds.
  **Must not be called from inside the driver image itself**;
  `gBS->UnloadImage` on a self-executing image is undefined.
  Symmetric counterpart to `axl_shared_driver_publish` for
  `--reload`-style developer flags and crash-recovery
  scenarios. Demo `sdk/examples/shared-driver-demo/` extended
  with `--reload` to exercise the pattern.

### Changed

- **`axl_shared_driver_publish` now defaults `*out_handle` to the
  driver's `gImageHandle` when the consumer passes in NULL.**
  Previously a fresh handle was minted via
  `InstallProtocolInterface`, which made the protocol-bearing
  handle distinct from the loaded-image handle — and that
  separation meant the new `axl_shared_driver_unload` couldn't
  resolve a single handle to feed `UnloadImage`. The change is
  effectively invisible to existing consumers: the published
  handle's identity isn't read externally except to pass back to
  `axl_shared_driver_unpublish`. Consumers that pin a specific
  handle by pre-setting `*out_handle` to a non-NULL value retain
  the old reuse semantics; only the NULL-default behavior
  changed.

## 0.19.1 — 2026-05-23

### Fixed

- **clang-tidy CI gate cleared.** v0.19.0 shipped artifacts
  successfully (Release + Docs workflows green) but the CI
  workflow's clang-tidy step failed with one finding — same
  shape as the v0.18.0→v0.18.1 sequence.
  `src/stream/axl-stream.c:118` (`clang-analyzer-deadcode.DeadStores`):
  the CRLF-expansion branch of `console_expand_into` assigned
  `last_cu = '\r'` immediately before the loop tail wrote
  `last_cu = '\n'` (the value of `cp`), so the `'\r'` assignment
  was unobservable. Dropped the dead store; left a comment
  explaining why the CRLF-state contract is preserved via the
  subsequent next-line assignment. Behavior is unchanged
  (back-to-back bare-LF still expands; `\r\n` still suppresses
  the expansion).

## 0.19.0 — 2026-05-13

### Added

- **POSIX-shaped `axl_clock_gettime` / `axl_clock_getres`** in
  `<axl/axl-time.h>`. New `AxlClockId` enum (`AXL_CLOCK_MONOTONIC`,
  `AXL_CLOCK_REALTIME`) + `AxlTimespec` struct mirror the Linux
  `clock_gettime(2)` shape. The monotonic clock is backed by the
  architecture's cycle counter (x86 RDTSC / aarch64 CNTPCT_EL0);
  on x86 the calibrated tick-frequency is now cached via a
  private boot-services-pool protocol so subsequent processes in
  the same boot skip the 10 ms `gBS->Stall` calibration and read
  the cached value in microseconds. REALTIME goes through the
  firmware RTC + a single shared Gregorian→Unix-seconds helper
  (`civil_to_unix_seconds`) — `axl_backend_efi_time_to_unix` and
  `axl-mbedtls-platform.c`'s `time()` now both delegate through
  it, eliminating ~25 LOC of duplicated O(N-year) Gregorian
  arithmetic.
- **`<axl/axl-shared-driver.h>`** — thin helpers for the
  synchronous-RPC "thin launcher + resident driver" pattern.
  `axl_shared_driver_publish` / `_unpublish` (driver side) wrap
  `axl_protocol_register_guid` + name-derived GUID via
  `axl_guid_v5` against a fixed namespace.
  `axl_shared_driver_locate` / `_locate_with_load_options`
  (launcher side) compose `axl_driver_ensure_with_embedded` +
  `axl_protocol_find_guid`. No new SDK type — the consumer owns
  its vtable struct and CRT wiring (`AXL_DRIVER` on the driver
  side, `int main` on the launcher side). Sibling to
  `<axl/axl-service.h>` for consumers whose driver image has no
  event loop and is purely a vtable-publishing RPC server.
- **`axl_image_set_load_options`** in `<axl/axl-image.h>` —
  mirrors `axl_driver_set_load_options` at the image level for
  consumers that drive `LoadImage`/`StartImage` directly. Reuses
  the existing driver-side LoadOptions-tracking table; copy is
  freed on `axl_image_unload`.
- **CMake helpers** in `axl-config.cmake` (generated by
  `install.sh`): `axl_add_driver(TARGET sources...)` for
  driver-subsystem builds (DriverEntry, PE subsystem 11), and an
  `EMBEDS` keyword on `axl_add_app` that takes `path[=name]`
  entries. Both `axl_add_app` and `axl_add_driver` export
  `${TARGET}_EFI_PATH` for cross-target embedding without manual
  path derivation. Internal `_axl_build_efi` helper factored out.
- **`sdk/examples/shared-driver-demo/`** — multi-file example
  (driver + launcher + shared header + shared format TU) +
  CMakeLists.txt. Demonstrates the single-binary distribution
  pattern (driver `.efi` bytes embedded via `.incbin`) and the
  multi-TU shared-helpers pattern (the same `.c` file listed in
  both `axl_add_driver` and `axl_add_app` source lists).
- **`docs/AXL-Shared-Driver-Recipe.md`** + matching Sphinx guide.
  Covers when to use, code shape, build pattern, cross-TU symbol
  audit (the "what symbols go in a shared TU vs. each side's own
  TU" decision matrix), performance properties, and hazards.

### Changed

- **`axl_time_get_us` / `axl_time_get_ms` epoch widened to
  boot-relative.** Both are now thin wrappers over
  `axl_clock_gettime(AXL_CLOCK_MONOTONIC)`. Each call returns
  microseconds (or milliseconds) since CPU power-on — no
  per-process first-call calibration tick, no "first call returns
  0" sentinel. Two values captured in different UEFI processes
  within the same boot are directly comparable for delta
  measurement. Source-compatible: existing delta-based usage is
  unchanged. Any code comparing against a hardcoded magnitude
  (none in-tree) would break.
- **`axl_print*` path now buffers into a 512-byte stack scratch
  before issuing a single `axl_write`.** Previously
  `axl_print` / `axl_printf` / `axl_fprintf` / `axl_vfprintf`
  passed `fprintf_write` directly into `axl_vformat`, so every
  literal run and every format conversion produced its own
  `axl_write` call. A typical line with seven `%X` specifiers
  emits ~15 chunks; on consumers that print 150+ lines per verb
  (e.g. PCI walks) the per-chunk fragmentation cost shows up
  measurably. The buffered path collapses that to one
  `axl_write` per line. Overflow falls through to direct-write
  mode so single prints larger than the stack scratch still
  produce complete output. Return-value contract (bytes written /
  -1 on error) unchanged.
- **`console_write`'s transcode + CRLF path is now single-pass
  stack-only.** The prior shape allocated three buffers per
  console write (NUL-terminating copy + UCS-2 transcode pass +
  CRLF expansion pass), with three `axl_malloc`/`axl_free` cycles
  and two separate sizing passes. The new shape does one
  decode-and-emit pass into a stack buffer
  (`2*AXL_PRINTF_STACK_BUFFER+1` UCS-2 units, ~2 KB); oversized
  single writes spill to one `axl_malloc` instead of three.
  `console_expand_newlines` is gone — CRLF expansion lives inline
  in the transcode loop. Output is byte-for-byte identical to the
  prior path.
- **`axl_driver_init` now populates `mImagePath`** for the driver
  image. Prior to this, drivers reached `axl_app_image_path() ==
  NULL` because the driver CRT path skipped `_axl_args_init`.
  Now the same `_capture_image_path` helper runs for both apps
  (via `_axl_args_init`) and drivers (via `axl_driver_init`).
  Sidecar autodiscovery (`axl_pci_ids_load(NULL)` and friends)
  works from driver image entry points.
- **`axl-mbedtls-platform.c::time()`** now delegates to
  `axl_clock_gettime(AXL_CLOCK_REALTIME)` rather than an inline
  O(N-year) Gregorian loop. Drops ~25 LOC of duplicated date
  arithmetic; the new path goes through the same
  `civil_to_unix_seconds` helper as the file-timestamp converter.
- **`_axl_prepend_volume_mapping`** now inserts a `\` separator
  between the volume mapping and the FILEPATH suffix when
  neither side carries one. The prior shape produced
  `fs0:app.efi` for shell-launched cwd-relative invocations
  (`fs0:app.efi`-style), which broke `axl_path_get_dirname` and
  in turn broke companion-style sidecar discovery. Absolute-form
  `FilePath` (`\app.efi`) is unchanged.

### Fixed

- **axl-cc + CMake `_axl_build_efi` now pass `--no-undefined` to
  ld.** The library's own Makefile already used this flag, but
  the consumer-facing build paths (axl-cc shell wrapper, CMake
  helper) silently accepted undefined symbols under `-shared`.
  In a freestanding UEFI binary with no dynamic loader, an
  unresolved reference at link time becomes a zero-relocation
  (or garbage) call target at runtime — manifesting as a
  RIP-points-at-nonsense KVM internal error on the first
  dispatch through the unresolved path. Surfaced by a consumer
  splitting an existing app into launcher+driver: the driver's
  source list omitted a TU defining helpers a sibling TU called,
  silently linked through, and crashed on the first verb that
  reached the unresolved code. The fix makes the missing-symbol
  case a hard build error pointing at the exact call site
  instead of an opaque runtime fault.
- **Buffer-loaded driver images inherit a sidecar-discovery
  anchor from the launcher.** When `axl_driver_ensure_with_embedded`
  reaches step 4 (LoadImage from an embedded blob), the firmware
  sets `LoadedImage->FilePath = NULL`. `_capture_image_path` now
  walks `LoadedImage->ParentHandle` until it finds an ancestor
  with a non-NULL FilePath (depth-bounded at 8). The driver
  image's `axl_app_image_path()` returns the launcher's path, so
  `axl_pci_ids_load(NULL)` and other sidecar consumers
  autodiscover their data file next to the launcher `.efi` —
  even when no driver `.efi` is on disk.
- **TSC frequency cache is sanity-bounded** against a poisoned
  cross-process value. The prior shape trusted the published
  protocol's `freq_hz` unconditionally; a buggy or hostile
  earlier publisher could land an extreme value and overflow the
  `(ticks % freq) * 1e9` arithmetic. Now bounded to
  [1 MHz, 100 GHz]; out-of-range cached values force a
  recalibration.

## 0.18.1 — 2026-05-12

### Fixed

- **clang-tidy CI gate cleared.** v0.18.0 shipped artifacts
  successfully (Release + Docs workflows green) but the CI
  workflow's clang-tidy step failed on four findings — same
  shape as the v0.16→v0.17.1 sequence. `src/fs/axl-fs-provider.c`:
  - line 116 (`bugprone-branch-clone`): the three "wrong-kind /
    bad-args" `AxlFsStatus` cases all map to `EFI_INVALID_PARAMETER`.
    Collapsed into a single fallthrough block with a note about
    why the AXL enum still distinguishes them.
  - lines 168/170 (`clang-analyzer-core.NullDereference` on
    `pub_list_remove`): the analyzer can't prove
    `f->pub != NULL` across function boundaries given the
    orphan-on-unpublish contract that nulls it. Added an
    explicit guard at function entry.
  - line 463 (`clang-analyzer-core.NullDereference` in
    `thunk_close`): same reason — `self->dead` was checked but
    the `self->pub` deref wasn't independently guarded. Added
    `self->pub != NULL` to the guard.
- **`scripts/watch-release-runs.sh` now prints
  `RELEASE_VERDICT: PASS` / `RELEASE_VERDICT: FAIL`** on the
  last line so callers can grep for the verdict when the script
  is invoked through a pipe (`... | tail -N`) that swallows the
  exit code. Bit me on the v0.18.0 release run — the watcher
  correctly `exit 1`'d on CI failure but the wrapping pipe in
  the automation reported PASS.

## 0.18.0 — 2026-05-12

Phases A + B + C of the EFI-encapsulation plan
(`docs/AXL-EFI-Encapsulation-Plan.md`). Consumers of axl-sdk can
now write zero `EFI_*` identifiers across crash-handler /
boot-volume / image-introspection (Phase A), CPU-exception
handlers (Phase B), and filesystem publishers (Phase C). The
filesystem-entry struct surface is unified — one `AxlFsEntry`
replaces the four near-duplicates (`AxlDirEntry`, `AxlFileInfo`,
`AxlFsProviderInfo`, `AxlWebDavEntry`). Plus a build-system fix
that retires the long-standing `debug: alloc fill 0xDA` flake.

### Changed

- **Filesystem-entry struct unification.** `AxlDirEntry`,
  `AxlFileInfo`, `AxlFsProviderInfo`, and `AxlWebDavEntry` were
  four near-identical structs carrying file/directory metadata.
  Collapsed into a single canonical `AxlFsEntry` (in
  `<axl/axl-fs.h>`) with the union of fields:
  `struct_size + version + name + size + alloc_size + mtime_unix +
  attributes`. Used everywhere — `axl_file_info`, `axl_dir_read`,
  `axl_dir_walk` callbacks, `axl_dir_list_json`, the
  `<axl/axl-fs-provider.h>` `get_info` / `read_dir` / `set_info`
  callbacks, and the `<axl/axl-http-server.h>` WebDAV
  `list_dir` / `stat` callbacks. Two convenience accessors
  (`axl_fs_entry_is_dir`, `axl_fs_entry_is_read_only`) replace
  the old `bool is_dir` / `bool read_only` field shape — the
  attribute bitmask carries the same data plus four more bits
  (HIDDEN, SYSTEM, ARCHIVE) without growing the struct.
- **`AXL_FS_OPEN_*` and `AXL_FS_ATTR_*` constants** moved from
  `<axl/axl-fs-provider.h>` to `<axl/axl-fs.h>`. They're shared
  between the consumer (read) and publisher (callback) sides.
- **Pre-1.0 API churn**, no back-compat typedefs — consumers
  rebuild against the new shape per `feedback_change_apis_freely`.

### Added

- **`<axl/axl-fs-provider.h>`** — backend-neutral
  filesystem-publisher abstraction. Phase C of the
  EFI-encapsulation plan. Lets a consumer publish a UEFI-visible
  filesystem (`fsN:` mapping; Shell `dir` / `cd` / `mkdir` /
  `LoadImage` work against it) without writing a single `EFI_*`
  identifier.
  Consumer fills an `AxlFsProvider` vtable in pure UTF-8 +
  snake_case + `AxlFsStatus` terms; `axl_fs_provider_publish`
  synthesizes the matching `EFI_SIMPLE_FILE_SYSTEM_PROTOCOL` +
  `EFI_FILE_PROTOCOL` vtables, marshals UCS-2 ↔ UTF-8 at the
  boundary, lays out `EFI_FILE_INFO` / `EFI_FILE_SYSTEM_INFO`
  trailers in caller-supplied buffers (with probe-then-resize
  `EFI_BUFFER_TOO_SMALL` semantics), maps `AxlFsStatus` → spec
  `EFI_STATUS` codes, and installs both protocols on a fresh
  handle. `axl_fs_provider_unpublish` force-closes every
  outstanding `AxlFsProviderFile` (so AXL_SERVICE_DRIVER teardown
  is clean even with stale UEFI consumer pointers — they get
  `EFI_DEVICE_ERROR` on next call). 32 unit tests pin the
  contract, including an end-to-end UCS-2/UTF-8 round-trip
  against `résumé.txt` + `日本語.bin` filenames.
- **`<axl/axl-device-path.h>`** — surfaces the vendor device-path
  constructor (`axl_device_path_make_vendor`) consumers used to
  hand-roll. Allocates a two-node chain (HW_VENDOR_DP + END
  terminator) ready for `axl_protocol_register("device-path", ...)`.
- **`sdk/examples/memfs.c`** — worked example: read-only RAM-disk
  filesystem published via `axl_fs_provider_publish` in ~190 LOC,
  including all callbacks. Compares favorably with the ~1500 LOC
  of EFI plumbing axl-webfs's `src/mount/` carried before the
  Phase C migration.

### Fixed

- **`axl_utf8_to_ucs2_buf` now decodes multi-byte UTF-8.** Earlier
  implementation cast bytes through Latin-1
  (`dst[i] = (unsigned short)src[i]`), silently corrupting any
  filename outside ASCII (`résumé.txt` smeared across CHAR16 cells
  as `r\xC3\xA9sum\xC3\xA9.txt`). The fs-provider thunks need the
  real decoder for the `EFI_FILE_INFO` UCS-2 trailer round-trip
  to work; while there, the allocating cousin
  `axl_utf8_to_ucs2` was already correct so this brings the two
  into parity. Five new unit tests pin the multi-byte encode +
  decode path.

- **Path-helper dogfooding.** `sdk/examples/memfs.c` and the
  fs-provider unit-test mock both rolled their own basename loops
  (`while (*path == '/') path++`); switched to
  `axl_path_get_basename` so the example we ship doesn't teach
  consumers to reinvent SDK primitives.

- **Round-trip dogfooding test.** New `test_volume_enumerate_round_trip`
  in `axl-test-fs-provider.c` proves the *consumer* side of
  `<axl/axl-fs.h>` (`axl_volume_enumerate`,
  `axl_volume_get_label_by_handle`) sees fs-provider publications
  transparently: publish a mock with `default_label = "MockFs"`,
  walk volumes, locate by handle, retrieve label, expect "MockFs".
  Three new assertions.

## 0.17.1 — 2026-05-11

### Fixed

- **clang-tidy CI gate cleared.** v0.17.0 shipped artifacts
  successfully (Release + Docs workflows green) but the CI
  workflow's clang-tidy step failed on three findings — release
  was published before that gate fired, hence the patch bump.
  `src/data/axl-xml-writer.c:84,116` — added explicit
  `default: break;` to the body-escape and attribute-escape
  character switches (both intentionally only replace a known
  sub-alphabet; `bugprone-switch-missing-default-case`).
  `src/net/axl-http-route.c:164` — added
  `// NOLINTNEXTLINE(clang-analyzer-valist.Uninitialized)` on
  the first `va_arg` of `axl_http_server_add_routes`; the
  analyzer loses track of `va_start` through the `for(;;)` +
  `va_arg` macro expansion, no early-return shape to hoist per
  `feedback_clang_tidy_valist_false_positive`. No runtime
  behavior change.

## 0.17.0 — 2026-05-11

### Added

- **`<axl/axl-net-opts.h>` + `axl_config_descs_net` /
  `axl_config_descs_append`** — canonical `AxlNetOpts` sub-struct
  with three stateless connection-side fields: `nic_index`
  (with `AXL_NET_NIC_AUTO` sentinel for auto-detect),
  `local_ip` (IPv4 to `bind(2)` the local socket end — outbound
  source for clients, listen address for servers; same syscall,
  role implied by what the consumer does next), and `port`
  (`uint16_t`). `axl_net_init` / `axl_net_init_from_opts` are
  the one-call DHCP bring-up — static-IP setup is intentionally
  out of scope (it's the firmware `ifconfig` layer's job; call
  `axl_net_set_static_ip` directly or use UEFI Shell
  `ifconfig`). The paired `axl_config_descs_net` / `_append`
  helpers in `<axl/axl-config.h>` emit the standard descriptor
  entries into a consumer-owned accumulator with offsets shifted
  by the consumer's embedded-sub-struct `offsetof`, so consumers
  compose their own `AxlConfigDesc[]` table without copy-paste;
  preserves `short_name` / `choices` and keeps full C
  type-checking on the consumer's own fragment.
  `AXL_NET_OPT_SOURCE_IP` (CLIENT preset) and
  `AXL_NET_OPT_LISTEN_IP` (SERVER preset) both target the same
  `local_ip` field, differing only in CLI vocabulary
  (`--source-ip` vs `--listen-ip`). `tools/fetch.c`,
  `tools/rfbrowse.c`, and `tools/netinfo.c` gain `--nic` and
  `--source-ip` flags via the new helpers (the hand-rolled
  `--source` flag was renamed `--source-ip` for consistency).
  Solves a four-consumer pain point filed by axl-webfs; future
  `_log` / `_tls` group helpers slot in the same pattern when a
  second consumer asks.

- **Streaming HTTP client request bodies** in
  `<axl/axl-http-client.h>` — `axl_http_request_streaming(c,
  method, url, streamer, ctx, cleanup_fn, total_size, content_type,
  extra_headers, &out_resp)` lets a producer callback feed the
  request body chunk-by-chunk; `axl_http_request_stream_file(c,
  method, url, path, ...)` is the file-source convenience. Passing
  `total_size = (size_t)-1` selects `Transfer-Encoding: chunked`;
  any other value emits `Content-Length`. Closes the
  client/server symmetry — the server already streamed both
  response bodies (`axl_http_response_set_streamer`) and request
  bodies (upload routes). Mount clients hitting multi-chunk PUTs
  through axl-webfs were forced into per-chunk-PUT (broken, each
  Write overwrites) or buffer-all-then-flush (bounded by ~256 MB
  UEFI RAM); both go away.

- **`axl_http_response_set_streamer(r, total, streamer, ctx,
  cleanup_fn)`** in `<axl/axl-http-server.h>` — server-side
  streaming response bodies via a producer callback. Caller
  emits the body chunk-by-chunk through `AxlStream` writes;
  the server frames `Transfer-Encoding: chunked` when
  `total = (size_t)-1` or `Content-Length: <total>` otherwise.
  Used by the WebDAV GET path and any consumer that needs to
  hand the body off to an in-process generator without RAM-
  resident assembly.

- **`AxlUrl` userinfo + fragment parsing** in `<axl/axl-url.h>` —
  `AxlUrl` gains `user`, `password`, and `fragment` fields
  populated by `axl_url_parse`. Full RFC 3986
  `scheme://user:pass@host:port/path?query#fragment` round-trip
  through `axl_url_to_string`. Lets clients carry credentials
  in a single URL token (e.g. Basic-auth Redfish endpoints) and
  honor fragment identifiers without a separate field plumbing
  pass.

- **`axl_file_move(src, dst)`** in `<axl/axl-fs.h>` —
  cross-directory file move via copy-then-delete. Complements
  `axl_file_rename`, which is restricted to the same parent
  directory by UEFI's `SetInfo(FileInfo)` semantics.

- **`AxlFileInfo.mtime_unix` + `AxlDirEntry.mtime_unix`** fields
  in `<axl/axl-fs.h>` — Unix-epoch modification time surfaced
  from `EFI_FILE_INFO.ModificationTime` (previously discarded).
  Source-compatible addition; consumers that initialize these
  structs with `{...}` get the new field zero-initialized for
  free. Unblocks WebDAV `<D:getlastmodified>` and any consumer
  that needs file mtime without an extra `SetInfo` round-trip.

- **`axl_efi_find_config_table(guid, out_ptr)`** in
  `<axl/axl-sys.h>` — looks up an entry in the EFI System
  Table's `ConfigurationTable` array by GUID. Used by mkfixture
  to snapshot ACPI / SMBIOS / ESRT root pointers without
  re-implementing the walk; usable directly by any consumer
  reaching into the configuration-table set.

- **WebDAV `before_response` hook** in `axl_http_server_add_webdav`
  — opt-in last-call header-mutation callback fired after the
  response status/headers are assembled but before bytes hit the
  wire. Used by the WebDAV `Want-Digest` path (below) to emit
  `Digest:` only when the client requested it. Consumer-supplied
  callbacks can also inject custom headers or tweak status codes
  per-request.

- **WebDAV RFC 3230 digest support** in `axl_http_server_add_webdav`
  — server-side response-body digest emission when the client
  sends `Want-Digest: <alg>` (responding `Digest: <alg>=<base64>`
  via the new `before_response` hook), plus PUT-side
  validation: when the request carries a `Digest:` header,
  the upload path computes the configured algorithm over the
  received body and rejects on mismatch with `409 Conflict`.
  Algorithms surfaced from `<axl/axl-digest.h>`. Lets clients
  catch in-flight body corruption without an out-of-band hash
  fetch.

- **`AxlXmlWriter` + `AxlXmlReader` (`<axl/axl-xml.h>`)** — streaming
  XML writer and pull-token reader. Writer mirrors `AxlJsonWriter`'s
  shape: value-typed state struct, caller-owned `AxlString` backing,
  flags bitmask at init (`AXL_XML_WRITER_PRETTY`), void emitters,
  sticky-error flag. Auto-escapes `&` `<` `>` in body and `&` `<` `"`
  in attribute values. Bit-packed per-depth flags decide self-close
  vs `</foo>` and pretty-mode newline-before-close. Reader is opaque
  with `axl_xml_reader_next(r, &token)` pulling one
  `AXL_XML_TOKEN_{START_ELEMENT, END_ELEMENT, TEXT, END_DOCUMENT}` at
  a time; attribute lookup via `axl_xml_reader_attr(r, "name")` while
  positioned at a START. Entity decoding into a reusable scratch
  buffer: 5 named (`&amp;` `&lt;` `&gt;` `&quot;` `&apos;`) plus
  decimal and hex numeric character refs (UTF-8 encoded; U+0000 and
  UTF-16 surrogates U+D800-U+DFFF rejected per XML 1.0 §4.1). CDATA
  passes through as TEXT with `is_cdata` set. Comments, processing
  instructions, and DOCTYPE declarations are skipped silently — the
  reader balances `[`/`]` brackets inside DOCTYPE so entity
  definitions never get processed (closes the billion-laughs class).
  Strict well-formedness: tag balance, single root, no
  non-whitespace content before/after root. Error reporting via
  `axl_xml_reader_error(r, &line, &col, &msg)`. Namespace-aware
  resolution: when the reader hits an `xmlns:` declaration it
  populates `AxlXmlToken.ns_uri` so WebDAV / SOAP-style envelope
  consumers can dispatch on namespace URI rather than prefixed
  local name. Companion helpers `axl_xml_token_local_name(&tok)`
  and `axl_xml_token_attr_local_name(&tok, "name")` strip the
  prefix when the consumer wants the bare local-name half of a
  prefixed `QName`. 53 unit tests covering both halves including
  a WebDAV PROPFIND envelope round-trip through both writer and
  reader. Out of scope: DTD / XSD / RelaxNG validation, XPath,
  XSLT, XML signatures.

- **`axl_guid_v5(namespace, name, out)`** in `<axl/axl-sys.h>` —
  name-based UUIDv5-shaped GUID derivation. SHA-1 of namespace
  bytes + name bytes, version + variant bits set per RFC 4122
  §4.3. Used internally by `axl_service_guid` to derive each
  service's identity from `AxlService.name`; useful directly to
  any consumer that wants stable GUIDs from string keys.

- **`axl_service_guid(svc, out)`** in `<axl/axl-service.h>` —
  convenience wrapper that derives a service's protocol identity
  GUID via `axl_guid_v5` against the AXL_SERVICE namespace.

- **`axl_service_supervise(deploy)`** in `<axl/axl-service.h>` —
  the standard "block on default loop, then stop the service"
  body extracted from `axl_service_main`'s `start` verb. Custom
  consumer mains compose this directly instead of duplicating the
  `loop_run` / `stop` / rc-translate sequence.

- **`axl_protocol_find_guid` / `axl_protocol_enumerate_guid`** in
  `<axl/axl-sys.h>` — GUID-keyed counterparts to `axl_protocol_find`
  / `_enumerate`, symmetric with the existing
  `axl_protocol_register_guid` / `_unregister_guid`. Lets consumers
  that already hold a GUID skip the name-registry lookup. AxlService
  uses these to drop its raw `axl_bs()->LocateProtocol` /
  `LocateHandleBuffer` calls — its body is now UEFI-type-free
  outside the firmware-ABI unload-stub signature.

- **`axl_net_drivers_up()`** in `<axl/axl-net.h>` — load NIC
  drivers, connect SNP, wait for link-up. Decoupled from address
  assignment so static-IP callers don't burn the 10 s default DHCP
  timeout that `axl_net_auto_init` otherwise imposes. Used
  internally by `axl_net_auto_init` (refactored to call this first)
  and by the new `axl_net_bring_up`.

- **`axl_net_bring_up(nic, static_ipv4, netmask, gateway, timeout, addr_out)`**
  in `<axl/axl-net.h>` — one-call DHCP-or-static bring-up + address
  read-back. NULL `static_ipv4` → DHCP path; non-NULL → static IP
  with caller-supplied or `/24`-default netmask + optional gateway,
  then 500 ms IP4Config2 settle. The "what every networked tool
  does at startup" preamble factored out so HTTP services, REST
  tools, and one-shot fetch utilities don't reinvent it.
  `tools/{fetch,rfbrowse,netinfo}` migrated to use it.

- **REST request helpers** in `<axl/axl-http-server.h>`:
  `axl_http_request_accepts(req, mime)` (routes through the existing
  `axl_http_accepts` matcher — case-insensitive, wildcard-aware, q-value
  tolerant), `axl_http_request_wants_json(req)` (the
  `application/json` shorthand), and `axl_http_request_get_json(req,
  out)` (parses `req->body` into a caller-owned `AxlJsonReader`).
  Lifted from axl-webfs's serve module so any HTTP consumer (REST
  API, one-shot fetch, future services) can reuse them.

- **`axl_http_server_add_routes(server, ...)`** variadic in
  `<axl/axl-http-server.h>` — batch route registration.
  `(method, path, handler, data)` groups terminated by a sentinel
  `NULL` method. Replaces 5–6 separate `add_route` calls + their
  per-call `!= 0` checks with one call + one error path.
  `sdk/examples/{http-server,http-server-driver}.c` migrated to
  dogfood it.

- **`axl_log_file_detach()`** in `<axl/axl-log.h>` — symmetric
  teardown for `axl_log_file_attach`. Flushes the buffer, removes
  the internal handler, closes the file. NULL-safe on
  not-attached state. Closes the gap surfaced by axl-webfs's
  serve service: AxlService driver setup attaches a log file but
  had nothing to call from teardown — the consumer either accepted
  the leak or hand-rolled a parallel implementation.

- **Busybox build (`make axl-busybox`)** — opt-in single-binary
  deployment shape. One `axl.efi` hosts all 18 tools as
  subcommands (`axl.efi cat foo`, `axl.efi grep pattern file`,
  `axl.efi --help`). Default `make tools` is unchanged — per-tool
  `.efi` binaries remain the supported shape. New
  `AXL_TOOL_MAIN(name)` macro in `<axl.h>` switches each tool's
  entry point between `int main(...)` (standalone) and
  `int axl_tool_<name>_main(...)` (busybox) based on
  `-DAXL_BUSYBOX`. Sizes: 18 standalone tools = 3.21 MB total; one
  axl.efi = 569 KB (X64) / 624 KB (AARCH64). Disk savings aren't
  the point — "one file" deployment is.

- **`make tool-sizes` target** — prints per-tool `.efi` size
  sorted ascending plus total + libaxl.a archive size.
  Demonstrates the selective-linking benefit (each tool carries
  only the libaxl.a slices it references).

- **`sdk/examples/service-demo-custom.c` — worked example with
  consumer-visible AxlArgs + AxlConfig usage.** Same single-file
  dual-compile pattern as `service-demo.c`, but `main()` is
  written by hand instead of via the `AXL_SERVICE` macro. Shows
  the consumer how to:

  - mix the standard `start` / `stop` / `status` verbs (which
    `axl_service_main` builds automatically) with a custom verb;
  - call `axl_args_get_uint` / `_bool` / `_string` directly to
    populate the option struct;
  - walk an `AxlConfigDesc[]` table to format option values
    against their descriptor metadata (the `config` verb prints
    parsed values + descriptions + defaults).

  ```
  service_demo_custom.efi start --port 9090 --verbose --name foo
  service_demo_custom.efi stop
  service_demo_custom.efi status
  service_demo_custom.efi config --port 9090   # foreground only
  ```

  The `config` verb is foreground-only (no driver involvement) and
  exists specifically to demonstrate the AxlArgs ↔ AxlConfig
  connection that `axl_service_main` packages internally.

  Output binaries: `service_demo_custom.efi` (launcher) +
  `service_demo_custom-dxe.efi` (driver). New Makefile target
  `service-demo-custom`. Different protocol GUID from
  service-demo so both demos can run side-by-side.

- **WebDAV class-1 + MOVE/COPY (`axl_http_server_add_webdav`)** in
  `<axl/axl-http-server.h>`. Generic WebDAV server adjunct to
  `AxlHttpServer` (RFC 4918 §9). The SDK owns all the protocol
  bits — verb dispatch, PROPFIND 207 Multi-Status XML, Depth /
  Destination / Overwrite header parsing, DAV: 1 advertisement;
  the consumer fills in an `AxlWebDavOps` callback table mapped
  onto its own filesystem. Verb scope: OPTIONS, PROPFIND, GET,
  HEAD, PUT, DELETE, MKCOL, MOVE, COPY. PROPPATCH, LOCK, UNLOCK,
  and If-header conditionals remain out of v1 scope (modern
  clients — Windows Explorer, macOS Finder, davfs2, cadaver —
  work without them when the server doesn't advertise the lock
  class). COPY adds the spec-strict Depth parser (only "0" or
  "infinity" per §9.8.3; "1" → 400) and pre-stats the source for
  an RFC-correct 404 on missing-source (rather than the generic
  409 the MOVE handler still emits).

  GET and PUT inherit the streaming primitives from earlier in
  this run: `axl_http_response_set_streamer` for response bodies
  (multi-GB safe) and the `AxlUploadHandler` abort contract for
  request bodies. Range requests on GET use
  `axl_http_response_set_content_range` to advertise the slice;
  unsatisfiable ranges return 416 per RFC 7233 §4.4. Up to 4
  WebDAV mounts per server. Per-mount single-in-flight PUT — the
  SDK refuses concurrent PUTs on the same mount rather than
  trampling either request's state. Two consumers ready to
  migrate: axl-webfs's serve service (~120 lines of adapter +
  one setup line) and SoftBMC's BMC web UI (deletes ~540 lines
  of WebDav.{c,h}, replaces with ~100 lines of adapter).

- **`axl_hash_table_owns_entries(h)`** in `<axl/axl-hash-table.h>` —
  predicate returning true iff `!copy_keys && key_destroy != NULL
  && value_destroy != NULL`. Used by `set_content_range_header`
  (and WebDAV's `ensure_headers`) to detect when a caller
  pre-allocated `r->headers` with the wrong destroy-func contract
  (e.g. `axl_hash_table_new_str()` would silently leak both
  strdup'd key and value).

- **TCP/UDP API parity sweep** — UDP catches up to TCP across the
  async, addressing, and lifecycle surfaces:

  - **`AXL_DEFINE_AUTOPTR_CLEANUP(AxlTcp, axl_tcp_close)`** —
    `AXL_AUTOPTR(AxlTcp)` now works (UDP already had it).

  - **`axl_udp_get_local_addr(sock, addr, size, *port)`** in
    `<axl/axl-udp.h>` — read back the bound station address +
    port. Required for the ephemeral-port case
    (`axl_udp_open(&s, 0)` had no readback path before).

  - **`axl_udp_recv_async(sock, loop, cancel, cb, data)`** —
    replaces `axl_udp_recv_start` / `_stop`. New `AxlUdpCallback`
    typedef receives per-event `AxlStatus` and returns `bool`
    (true = re-arm, false = stop in-place). Optional
    `AxlCancellable`. Mirrors `axl_tcp_recv_async`. Breaking
    change for the old typedef + start/stop functions.

  - **`axl_udp_send_async(sock, dest, port, buf, len, loop,
    cancel, cb, data)`** — non-blocking Transmit with completion
    callback. Single in-flight enforced (returns AXL_ERR if a
    previous send hasn't completed). Mirrors `axl_tcp_send_async`.

  - **`axl_udp_open_via(out, port, source_ip)`** — source-IP
    pinning for multi-NIC hosts. Mirrors `axl_tcp_listen_via`.
    Internally factored out the per-NIC service-binding picker
    (`axl_net_locate_sb` in `axl-net-internal.h`) so TCP and UDP
    share the same selection ladder.

  - **`AxlUdpSocket` → `AxlUdp`** — type rename for naming
    parity with `AxlTcp`. Breaking; no external consumers in
    sibling repos at the time of the change.

  - **`axl_udp_connect(sock, peer, port)` / `axl_udp_disconnect(sock)`** —
    Linux-style peer lock for UDP. After connect, the kernel
    filters incoming datagrams to the peer; subsequent
    `axl_udp_send` / `_send_async` accept NULL `dest` (uses the
    configured peer). Explicit dest still overrides per-packet
    (per UEFI 2.x §27.4.1).

  - **`axl_udp_join_multicast(sock, group)` /
    `axl_udp_leave_multicast(sock, group)` /
    `axl_udp_set_broadcast(sock, enable)`** — IGMP join/leave via
    `EFI_UDP4_PROTOCOL.Groups()`, broadcast recv-filter toggle.
    `leave_multicast(NULL)` leaves all groups (matches UEFI
    semantics). Multicast-addr validation (224.0.0.0/4) at the
    API boundary.

- **`axl_http_response_set_content_range(r, start, end, total)`** in
  `<axl/axl-http-server.h>` — formats and inserts the
  `Content-Range` header without touching status or body. For
  partial-content responses sent via
  @ref axl_http_response_set_streamer (or any other path that
  doesn't go through @ref axl_http_response_set_range), where the
  consumer manages status separately. Lazy-allocates `r->headers`
  with `axl_str_hash` + `axl_free_impl` destructors so it composes
  cleanly with the request-side header-table allocation pattern.

- **`axl-cc --service NAME source.c` — single-file service build.**
  Compiles the source twice and produces both `.efi` outputs:

  1. `axl-cc --type driver -DAXL_SERVICE_BUILD_DRIVER source.c
      -o NAME-dxe.efi` (driver image)
  2. `axl-cc --embed NAME-dxe.efi=NAME source.c -o NAME.efi`
      (launcher app, with the driver baked in)

  NAME must be a valid C identifier — the embed symbol the
  `AXL_EMBED_DECLARE(svc)` inside the `AXL_SERVICE(svc)` macro
  expects must match `axl_embedded_<NAME>`. So passing
  `--service my_service` pairs with `AXL_SERVICE(my_service)` in
  the source.

  All other flags (`--debug`, `--release`, `--arch`, `--verbose`,
  `--minimal-runtime`, `-I`, `-D`, `-W`) forward to both
  invocations. `-o` is ignored — output filenames are fixed at
  `NAME.efi` and `NAME-dxe.efi` in the current directory.

  ```
  axl-cc --service my_service service.c
  # → my_service.efi + my_service-dxe.efi
  ```

  Step 4 of 5 toward the `AXL_SERVICE` single-file pattern.
  Service-demo migration in step 5 proves the end-to-end path.

- **`AXL_SERVICE(svc)` — single-file service macro.** New macro in
  `<axl.h>` that emits whichever entry point the current build
  needs:

  - When `AXL_SERVICE_BUILD_DRIVER` is defined (driver-image
    compile), expands to `AXL_SERVICE_DRIVER(svc)` — emits
    `DriverEntry`.
  - Otherwise (launcher-app compile), expands to `main()` that
    declares the embedded driver blob (matching the symbol name
    `axl-cc --service` emits) and delegates to `axl_service_main`
    with a pre-filled deploy descriptor.

  Pairs with the forthcoming `axl-cc --service NAME source.c` flag
  that compiles the same source twice (once with
  `-DAXL_SERVICE_BUILD_DRIVER` for the driver, once without for the
  launcher; embeds the driver into the launcher). Result: **one
  source file, two `.efi` outputs, zero handwritten launcher
  boilerplate**.

  ```c
  /* service.c — entire file */
  #include <axl.h>

  typedef struct { uint16_t port; bool verbose; } MyOpts;
  static MyOpts opts;
  static const AxlConfigDesc opts_descs[] = { /* ... */ };
  static int my_setup(AxlLoop *loop, void *user) { /* ... */ }
  static int my_teardown(void *user) { /* ... */ }

  static const AxlService my_service = {
      .name           = "my-service",
      .opts_descs     = opts_descs,
      .setup          = my_setup,
      .teardown       = my_teardown,
      .user           = &opts,
      .driver_tick_ms = 50,
  };

  AXL_SERVICE(my_service);
  ```

  Multi-service tools and consumers wanting custom verbs don't use
  the macro — they write their own `main()` and call
  `axl_service_main` directly (or wire `axl_args_run` themselves).

- **`axl_service_main(deploy, argc, argv)` — default launcher /
  supervisor body for service consumers.** Builds a default
  `axl_args_run` verb tree (`launch [--detach]`, `stop`, `status`)
  from the deploy descriptor and dispatches argv. The `launch`
  verb auto-populates `svc->user` from the parsed args
  (synthesizing an `AxlArgDesc[]` from `svc->opts_descs` so the
  consumer doesn't repeat the descriptor in two formats), calls
  `axl_service_launch_embedded`, and either:

  - exits if `--detach` was passed (driver continues to run);
  - blocks on `axl_loop_default` until Ctrl-C, then calls
    `axl_service_stop` on the way out.

  Most service consumers won't need their own `main()` — the
  forthcoming `AXL_SERVICE` macro will emit one that delegates to
  this. Direct use is for consumers who want to mix the default
  verbs with their own (extra verbs, custom help prolog) — they
  call `axl_args_run` themselves and dispatch the standard verbs
  in.

  AXL_CFG → AXL_ARG type mapping (UINT field-size dispatch
  matches the existing `axl_config_target_to_string` pattern):
  BOOL→BOOL, UINT→U8/U16/U32/U64 by field_size, INT→S64,
  STRING→STRING. AXL_CFG_MULTI is mapped to STRING (single-value;
  consumers needing multi populate `svc->user` manually).

- **`AxlService.restart_max` + `.restart_backoff_ms` — setup retry.**
  New fields on the AxlService struct:

  ```c
  uint32_t restart_max;        // default 0 = no retry
  uint32_t restart_backoff_ms; // delay between retries
  ```

  When `restart_max > 0` and setup returns non-AXL_OK, the framework
  retries up to `restart_max` more times (total attempts =
  `restart_max + 1`) with `restart_backoff_ms` between attempts.
  Useful for services where setup may transiently fail (NIC not yet
  up, DHCP pending, fs not yet enumerated). axl-webfs's `serve` is
  the canonical case — `serve` over a NIC that just came up may
  need a beat before TCP4 is bindable.

  Foreground only. Driver-mode setup failure aborts DriverEntry; the
  firmware decides what to do next (typically unload, then maybe
  reload on a later dispatch).

  Test pinning: succeeds-on-attempt-3 with restart_max=2,
  exhaust-budget returns AXL_ERR, exact attempt counts in both
  cases.

- **AxlService lifecycle banner logs.** `axl_service_main` /
  `axl_service_supervise` emit two info-level log lines around
  the run, tagged with the framework's `service` domain:

  ```
  [service]  service 'axl-webfs-serve' starting
  ...
  [service]  service 'axl-webfs-serve' stopped (rc=-1, 8423 ms)
  ```

  Consumers don't write any code — the banner appears whenever a
  service runs to completion (or setup fails, in which case the
  stopped line includes "setup failed"). Elapsed milliseconds use
  `axl_time_get_ms` (monotonic). The existing `axl_debug`
  setup/teardown ENTER/EXIT markers stay; the banner is at info
  level so it surfaces under default log levels without
  `AXL_LOG_LEVEL=debug`.

  Driver-mode services (deployed via `AXL_SERVICE_DRIVER`) keep
  the existing debug-level lifecycle markers — there's no clean
  "stopped" moment in the driver's DriverEntry-returns-immediately
  shape, and noisy info-level lines per tick would be wrong.

- **`AxlService.watchdog_keep_armed` — opt-out for the auto-disarm.**
  New field on the AxlService struct: `bool watchdog_keep_armed`.
  Default false (zero-init). At run start, the framework calls
  `axl_watchdog_disarm()` so the firmware's 5-min boot-services
  timeout doesn't reset the system mid-session — long-running
  foreground services would otherwise hit the watchdog.

  Set `.watchdog_keep_armed = true` if your service is short-lived
  enough to want the safety net or you manage the watchdog
  yourself (`axl_watchdog_set` / `axl_watchdog_pet`). No restore
  on teardown — the consumer that disables this flag owns the
  watchdog policy.

- **`AxlService.on_signal` — opt-in Ctrl-C / break callback.** New
  field on the AxlService struct: `AxlSignalHandler on_signal`.
  When non-NULL, the framework installs it via
  `axl_signal_install` for the duration of the run and restores
  the default on teardown. NULL keeps the existing behavior — the
  loop polls the break flag and quits, which then unwinds through
  teardown.

  Use this for custom shutdown logging or to set application
  flags before the loop returns. Doesn't replace the loop's
  built-in poll-and-quit; it composes with it.

  Test pinning: precondition (no handler), loop_new,
  run-to-quit, setup ran, handler observed installed during
  setup, handler restored to default after.

- **`axl_driver_load_buffer(buf, len, *out_handle)` — buffer-source
  counterpart to `axl_driver_load(path, *out)`.** LoadImage from a
  memory buffer with no DevicePath; returns the driver handle for use
  with `axl_driver_set_load_options` / `axl_driver_start` /
  `axl_driver_unload`. Use case: tools that `.incbin` a companion
  driver into the app and need per-call LoadOptions and explicit
  handle tracking. `axl_driver_ensure_with_embedded` doesn't fit when
  (a) the protocol isn't unique-per-driver — its step-1 short-circuit
  on `LocateProtocol` skips your load if some unrelated handle is
  already registered (e.g. EFI_FILE_PROTOCOL), or (b) the consumer
  needs the AxlDriverHandle to set per-call LoadOptions. For the
  AxlService case keep using `axl_service_start_embedded`.

  Internal `driver_load_embedded` refactored to call this
  primitive + `driver_start_and_verify`, so there's one
  LoadImage-from-buffer call site. The existing
  `test-service-driver.sh` integration test continues to PASS as
  positive-path coverage.

- **`axl-cc --embed PATH[=NAME]` and `<axl/axl-embed.h>` macros.**
  axl-cc now generates the `.incbin` sidecar and links it into the
  output, replacing the hand-rolled `.S` file consumers used to
  carry alongside their launcher `.c`. NAME defaults to the basename
  of PATH with non-identifier chars replaced by `_`; emitted symbols
  are `axl_embedded_<NAME>` and `axl_embedded_<NAME>_end` to match
  the existing in-tree convention. Repeatable.

  The framework is content-agnostic — driver `.efi` is the canonical
  use case but anything works (TLS CA bundles, static JSON5 config,
  HTML for an embedded server, lookup tables, license text, calibration
  data). `sdk/examples/embed-asset.c` is the non-driver worked example;
  `sdk/examples/service-demo/launch.c` covers the driver case.

  The new public header `<axl/axl-embed.h>` provides
  `AXL_EMBED_DECLARE(name)` / `AXL_EMBED_DATA(name)` /
  `AXL_EMBED_SIZE(name)` so the C-side declarations stay in sync
  with whatever generated the symbols (axl-cc or a hand-written
  `.S`). Use:

  ```c
  AXL_EMBED_DECLARE(my_driver);
  /* ... */
  d.driver_blob     = AXL_EMBED_DATA(my_driver);
  d.driver_blob_len = AXL_EMBED_SIZE(my_driver);
  ```

  Intended pairing: `axl_service_launch_embedded` / mkrd-style
  embedded-driver tools.

  `sdk/examples/service-demo/launch.c` updated to use the macros as
  the in-tree proof. New integration test
  `test/integration/test-axl-cc-embed.sh` (wired into CI alongside
  test-yield-ctrlc.sh) builds the launcher via `axl-cc --embed` and
  asserts the same cross-binary `LoadOptions` round-trip the
  Makefile-built path produces.

- **`axl_service_stop(deploy)` — symmetric counterpart to
  `axl_service_launch_embedded`.** Resolves the running driver
  image's handle by `LocateHandleBuffer` against
  `deploy->service->protocol_guid`, then `axl_driver_unload`s each
  match. The driver image's `AXL_SERVICE_DRIVER` unload stub fires
  synchronously and runs the framework's teardown sequence
  (loop_detach → service teardown → protocol unregister →
  axl_config_free → loop_free). Idempotent: returns AXL_OK when the
  protocol isn't currently published. Doxygen documents the
  consumer-held interface dangling hazard (UEFI's protocol model
  has no ref counting; same risk as the shell's `unload -n`).

  **Macro change:** `AXL_SERVICE_DRIVER` now publishes the service
  GUID on the driver image's own handle (gImageHandle) rather than
  a fresh sentinel. This is what makes stop work — `LocateHandleBuffer`
  now returns the image handle directly, no separate metadata
  lookup needed. Drivers that want to layer additional protocols
  on the image handle continue to compose normally; the service GUID
  just shares the handle's protocol list.

  Reasoning: the side-table / dual-install / metadata-protocol
  alternatives all worked around a sentinel that didn't need to
  exist. UEFI itself routinely installs identity-marker protocols
  on the driver image's own handle (LoadedImage, DevicePath, etc.).

  Tests
  - `test_service_stop_validates` in axl-test-util — NULL safety +
    "stop on never-running deploy is no-op success." 2793/2793
    both arches.
  - `test/integration/test-service-driver.sh` extended to
    launch → stop → relaunch round-trip. Asserts the driver's
    teardown actually fired (proves UnloadImage triggered the
    AXL_SERVICE_DRIVER unload stub) AND that relaunch sees a fresh
    setup (no stuck-protocol short-circuit).

  Example: `sdk/examples/service-demo/stop.c` — three calls
  (`is_running`, `stop`, `is_running`).

- **`AxlService` — structured-lifecycle wrapper over `AxlLoop`.** New
  public header `<axl/axl-service.h>`. A typed shape for
  "long-running event loop with setup/teardown/options," shipped
  as a UEFI driver image and supervised from a foreground
  launcher. The driver image carries the `setup`/`teardown`
  callbacks + an `AxlConfigDesc[]` for its options; the launcher
  passes options through `EFI_LOADED_IMAGE_PROTOCOL.LoadOptions`
  as a URL-encoded query string, the driver decodes them back
  into the same `svc.user` struct, and `axl_loop_attach_driver`
  runs the loop under the firmware notify-timer.

  Deployment surface (end-state — see the individual entries
  elsewhere in this release for each piece):

  - **Driver image**: `AXL_SERVICE_DRIVER(svc)` macro emits the
    DXE driver shim (LoadOptions decode + `setup` + supervised
    loop + UnloadImage teardown).

  - **Single-source-file build**: `AXL_SERVICE(svc)` macro +
    `axl-cc --service NAME source.c` produce both binaries
    (launcher + driver) from one `.c`.

  - **Launcher supervision**: `axl_service_main(deploy, argc,
    argv)` provides default `start [--detach]` / `stop` /
    `status` verbs; consumers that want custom verbs call
    `axl_service_supervise` directly from their own `main`.

  - **In-process driver-tick mode**:
    `axl_service_attach_driver` / `_detach_driver` /
    `_teardown` for consumers that drive the loop themselves
    (no separate driver image — same launcher binary).

  - **Embedded-binary lifecycle**: `axl_service_start_embedded` /
    `axl_service_stop` / `axl_service_is_running` for explicit
    foreground control of an embedded driver image.

  Setup-failure contract: setup owns its own unwind; framework
  only calls teardown after a successful setup.

  Cross-binary ABI tripwire is documented on the header — same
  source tree, identical compile flags (`AXL_TLS`,
  `AXL_MEM_DEBUG`, arch) for both binaries. Identity GUID is
  derived from `AxlService.name` via `axl_guid_v5` so launcher
  and driver agree without manual GUID plumbing.

  NOT a Unix daemon (no fork/setsid/chdir/umask). Closer in
  shape to a systemd unit. Naming retired the alternative
  `AxlDaemon` candidate to avoid the Linux baggage.

  axl-webfs is the empirical consumer. mkrd doesn't fit
  (one-shot protocol publish, no setup/teardown lifecycle) and
  stays on the underlying `axl_driver_ensure_with_embedded`
  directly.

- **`axl_config_to_string` / `axl_config_from_string` /
  `axl_config_target_to_string`** in `<axl/axl-config.h>` —
  three primitives behind the service API's cross-binary option
  hand-off, also useful standalone for diagnostics or any other
  cross-binary state passing. Wire format is URL-encoded query
  string per RFC 3986 (`key=value&...`) — both keys and values
  percent-encode special bytes so `&` / `=` / Unicode in values
  round-trip cleanly. Dogfoods `axl_url_encode`/`_decode`.

- **`axl_driver_ensure_with_embedded` extended with
  `load_options` + `load_options_size` arguments.** Installs
  the bytes via `axl_driver_set_load_options` between LoadImage
  and StartImage on both the disk-load and embedded-blob paths;
  the side-table from the LoadOptions-leak fix catches the
  unload-time release automatically. Existing callers
  (`axl_driver_ensure`, mkrd) updated to pass `NULL/0` — no
  behavior change.

- **`axl_driver_get_load_options_raw(out_buf, out_size)`** —
  raw-bytes counterpart to `axl_driver_get_load_options`
  (which assumes UCS-2). `AXL_SERVICE_DRIVER` uses this to
  read the UTF-8 query-string payload without encoding
  misinterpretation.

- **`AXL_DRIVER(entry, unload)` macro + `AxlHandle` /
  `AxlSystemTable` / `AXLAPI` / `AxlEfiStatus`** — DXE drivers can
  now be written without spelling `EFI_*` or `EFIAPI` in consumer
  source. The `AXL_DRIVER` macro emits the firmware-side
  `DriverEntry` + unload stubs and wires `axl_driver_init` /
  `axl_driver_set_unload` automatically; consumer entry/unload
  take `AxlHandle` parameters and return `int` (0 = OK, non-zero
  aborts the load). New header `<axl/axl-efi-status.h>` exposes
  `AxlEfiStatus` (binary-compatible with `EFI_STATUS`) and 27
  curated UEFI 2.11 Appendix D status constants
  (`AXL_EFI_NOT_FOUND`, `AXL_EFI_INVALID_PARAMETER`, etc.) for
  spec-protocol publishers (`EFI_FILE_PROTOCOL`,
  `EFI_BLOCK_IO_PROTOCOL`, driver-binding callbacks) that need to
  return spec-mandated values without pulling all of
  `<uefi/axl-uefi.h>`. `_Static_assert`s in `src/util/axl-driver.c`
  pin the binary compat. `sdk/examples/driver.c` is the reference
  for the AXL-only path (zero `EFI_*` identifiers in the consumer
  source after this refactor). `AXLAPI` is published as an alias
  for `EFIAPI` for the rare consumer-defined firmware-called
  callback that lives outside the macro path.

- **`axl_loop_attach_driver(loop, interval_ms)` /
  `axl_loop_detach_driver(loop)`** — drive an `AxlLoop` from a
  firmware-managed periodic timer when the consumer is a DXE
  driver image with no foreground caller. `axl_loop_run` is the
  foreground driver and blocks in `gBS->WaitForEvent`; UEFI driver
  entry points return to the firmware after publishing protocols,
  so without this helper anything async in the loop is dead. The
  attach helper installs an `EVT_TIMER | EVT_NOTIFY_SIGNAL` event
  at `TPL_CALLBACK` (the lowest TPL legal for signal events per
  UEFI 2.11 §7.1) whose notify drains the loop in non-blocking
  mode every `interval_ms`. Idle callbacks, defer-queue work, and
  source events all dispatch from this notify the same way they
  would inside `axl_loop_run`. New backend primitive
  `axl_backend_event_create_notify_timer` exposes the underlying
  EVT_TIMER+EVT_NOTIFY_SIGNAL machinery; the matching close path
  cancels the timer first then frees the bridging context, so
  `axl_backend_event_close` is the symmetric teardown.

  Documented contract — every consumer's source callback must run
  fast (< ~1 ms is the rule of thumb). At `TPL_CALLBACK` the loop
  shares the firmware-driver notify FIFO with TCP4 / MNP / SNP, so
  a slow callback holds the TPL and starves co-located firmware
  drivers. `axl-webfs` is the reference consumer (HTTP server
  inside a DXE driver image). See `src/loop/README.md` § "Driver
  Mode" and `<axl/axl-loop.h>` doxygen for the full contract.

### Changed

- **`AxlUploadHandler` gains a 6th parameter `bool aborted`.** When
  the TCP peer disconnects mid-upload, `reset_connection` now calls
  the registered upload handler with `(req, resp, NULL, 0, data,
  true)` while the request state is still valid. Mirrors the
  existing `AXL_WS_DISCONNECT` event for WebSocket handlers — same
  lifecycle gap. Handlers that hold per-request state across chunk
  calls (open file handles, accumulators, allocations) MUST release
  it on the abort call; without this signal, that state leaked
  into the next request on the same handler globals (caused
  cross-request data corruption in axl-webfs's PUT path). Mutually
  exclusive with the existing clean-EOF NULL/0 call. Breaking
  change for existing handlers — add the parameter and an
  `if (aborted)` early branch.

- **HTTP middleware now runs ahead of upload routes.** Routes
  registered via `axl_http_server_add_upload_route` previously
  bypassed `axl_http_server_use` middleware entirely (they were
  routed before the dispatch path that runs middleware). Any
  cross-cutting concern (auth, read-only gating, rate limiting)
  silently failed to apply to uploads. Middleware now fires once
  per upload, before the first chunk reaches the handler. On
  rejection, the connection is force-closed (the client almost
  always sent body bytes before reading the rejection — staying in
  keep-alive desyncs the next request). Same fix shape as
  `send_error_response`. Symmetric leak fix in the existing
  `dispatch_request` middleware-rejection path: it was leaking
  `resp.body` / `resp.headers` via early return.

- **`AxlService.protocol_guid` field removed; identity is derived
  from `AxlService.name`.** Consumers no longer hand-allocate a
  UUID per service. The new public helper `axl_guid_v5(namespace,
  name, out)` (in `<axl/axl-sys.h>`) does name-based UUIDv5-shaped
  derivation; `axl_service_guid(svc, out)` is the convenience
  wrapper that uses AxlService's fixed namespace. Both binaries
  in a single-source-tree build see the same derived GUID by
  construction. **Source break, ABI break** for any consumer with
  a static `AxlService` initializer that set `.protocol_guid`:
  delete the line. axl-webfs's `webfs_serve` migrated; demos
  migrated. `AxlService.name` is now REQUIRED — consumers that
  previously omitted it as a log-only label must set it. Per
  `feedback_change_apis_freely` — pre-1.0, no compat bar.

- **`AxlService.driver_tick_ms` is now the single source of truth
  for the firmware-tick period.** `axl_service_attach_driver`
  loses its `tick_ms` parameter — it reads `svc->driver_tick_ms`
  with `0 → AXL_SERVICE_DEFAULT_TICK_MS` (a new public 50 ms
  constant). Eliminates the field/parameter double state and the
  prior "field 0 = default" vs "param 0 = AXL_ERR" asymmetry.
  `AXL_SERVICE_DEFAULT_TICK_MS` is now exposed in
  `<axl/axl-service.h>` so consumers can reference the default.

- **`AxlConfigDesc` gains trailing `.short_name` and `.choices`
  fields** for consumers that want a single descriptor table to
  drive both AxlConfig auto-apply AND a synthesized `AxlArgDesc[]`
  CLI surface. AxlConfig parsing ignores both fields;
  `axl_service_main`'s synthesizer passes them through —
  `.short_name` becomes the AxlArgs short flag, and a non-NULL
  `.choices` on a STRING-typed entry elevates to `AXL_ARG_CHOICE`
  so the CLI parser validates the value and `--help` lists the
  options.

- **AxlService verb / API renamed `launch` → `start`** (systemctl-
  flavored). The default verb tree from `axl_service_main` is now
  `start [--detach]` / `stop` / `status`, mirroring `systemctl`'s
  semantics directly. The matching foreground API renames:

  ```
  axl_service_launch_embedded(deploy)  →  axl_service_start_embedded(deploy)
  ```

  axl_service_stop / _is_running / _teardown unchanged. Per
  `feedback_change_apis_freely` — pre-1.0, no compat bar. axl-webfs
  is the only known consumer; its `serve` handler will need
  s/launch_embedded/start_embedded/ when it migrates.

- **`sdk/examples/service-demo/` collapses into a single
  `sdk/examples/service-demo.c`.** The whole demo — types,
  descriptor, setup/teardown, AxlService struct, and the
  `AXL_SERVICE` macro that emits the entry point — now fits in
  one ~100-line file. No subdirectory, no `core.c` / `main.c` /
  `driver.c` split, no shared.h.

  Build (in-tree): `make service-demo` produces `service_demo.efi`
  + `service_demo-dxe.efi` from the same source compiled twice
  (once with `-DAXL_SERVICE_BUILD_DRIVER` for the driver image,
  once with `EMBED_BLOB(service_demo, ...)` for the launcher).

  Build (consumer / SDK release):
  ```
  axl-cc --service service_demo service-demo.c
  ```

  Output binaries renamed: `service-demo.efi` / `service-demo-launch.efi` /
  `service-demo-stop.efi` / `service-demo-driver.efi` from earlier
  in this branch all collapse into `service_demo.efi` (with default
  verbs `launch` / `stop` / `status` from `axl_service_main`) and
  `service_demo-dxe.efi`.

  `test-axl-cc-embed.sh` renamed to `test-axl-cc-service.sh` —
  asserts the same cross-binary round-trip via the driver-side
  setup log line, but builds the demo via `axl-cc --service`
  instead of two-step manual compile. `test-service-driver.sh`
  asserts on the new log lines (`service-demo: setup: ...`,
  `teardown`, `stopped`) instead of the old `LAUNCH-PASS` /
  `STOP-PASS` printf markers.

  Step 5 of 5 — completes the AxlService driver-only redesign +
  single-file pattern. Total: 5 commits, ~1600 LOC removed,
  consumers writing single-service tools now have a 100-line
  shape with zero handwritten launcher boilerplate.

- **DHCP completion is event-driven instead of 1 Hz polled.**
  `axl_net_auto_init` now registers an `EFI_IP4_CONFIG2_PROTOCOL`
  DataNotify on `Ip4Config2DataTypeInterfaceInfo` and waits on the
  event via the AxlWait infrastructure. EDK2's IP4Config2 driver
  fires the event from `Ip4Config2OnDhcp4Complete` when the address
  commits, so the wakeup is sub-millisecond after DHCP finishes —
  the prior code wasted up to 1 second of dead time per startup.
  The 1 s tick is kept as a fallback for firmware that returns
  `EFI_UNSUPPORTED` on RegisterDataNotify or doesn't fire DataNotify
  on completion.

  `axl_net_drivers_up`'s link-up wait is similarly routed through
  AxlWait's event-loop infrastructure with a condition function
  (no portable SNP-side notify event for link-state, so this stays
  a 100 ms tick poll, just centrally managed and Ctrl-C-cancellable).

- **PIIX4 SMBus IMC retry stalls via `axl_msleep`, not
  `axl_backend_stall`.** The IMC semaphore acquire-loop's
  inter-retry wait was a 1 ms busy-spin, up to 2 seconds at 100% CPU
  on a contended bus. Now event-driven; the host CPU idles between
  checks. Same 2 s budget, no busy waste. (The remaining
  `axl_backend_stall` callers all run at sub-ms cadence below
  firmware timer resolution and are correctly documented:
  KCS IPMI 100 µs, PIIX4 50 µs poll, PIIX4 500 µs hardware errata
  pre-stall, x86_64 TSC calibration 10 ms one-time, NORETURN spin
  after `gBS->Exit`.)

- **`--gc-sections` enabled in LDFLAGS_EFI.** Combined with the
  existing `-ffunction-sections / -fdata-sections` in CFLAGS, this
  gives per-symbol selective linking — dead functions inside an
  otherwise-referenced .o get dropped at link time. Per-binary
  saving today is ~0.2% (the static-archive .o-member granularity
  was already doing most of the work); the real value is
  regression-proofing against future bloat. `KEEP(*(.dbgdir))`
  added to both linker scripts since gc-sections strips it
  otherwise (no symbol references it; only the post-link
  `pe-set-debug` tool reads it).

- **`AXL_SERVICE_DRIVER` macro is now a one-line shim.** The macro
  body — ~145 lines of LoadOptions decode, protocol publish, loop
  creation, attach_driver, and the matching unload-stub teardown
  sequence — moved into a SDK library function
  `_axl_service_driver_init`. The macro shrinks to:

  ```c
  #define AXL_SERVICE_DRIVER(svc)                                    \
    EFI_STATUS EFIAPI                                                \
    DriverEntry(EFI_HANDLE _img, EFI_SYSTEM_TABLE *_st) {            \
      return _axl_service_driver_init(_img, _st, &(svc));            \
    }
  ```

  `tick_ms` is no longer a macro arg — it's a new `.driver_tick_ms`
  field on `AxlService` (0 means use the 50 ms default). Driver-image
  consumers update from:

  ```c
  AXL_SERVICE_DRIVER(my_service, 50)
  ```

  to:

  ```c
  static const AxlService my_service = {
      ..., .driver_tick_ms = 50,
  };
  AXL_SERVICE_DRIVER(my_service);
  ```

  A single AxlService instance now describes everything the driver
  side needs; the macro only emits the firmware-mandated DriverEntry
  symbol that delegates to the library. Library-side per-image
  static state (loop, cfg, handle, svc pointer) replaces what was
  previously per-TU statics inlined by the macro — single instance
  per .efi, no behavior change. Test-service-driver.sh PASS
  both arches.

  Caught in pre-commit code review: the unload stub MUST carry
  `EFIAPI` calling convention. The first cut declared it as plain
  `int(void *)` and crashed at unload time on x64 (firmware called
  it with ms_abi but the function expected SysV; corrupted-stack
  reads showed the heap-poison 0xAF pattern in registers).

- **In-tree `.S` sidecar files retired.** The Makefile grew an
  `EMBED_BLOB(name, path)` function that generates the `.incbin`
  sidecar on the fly (mirrors what `axl-cc --embed` does for SDK
  consumers). `sdk/examples/service-demo-launch-blob.S`,
  `sdk/examples/embed-asset-blob.S`, and `tools/mkrd-blob.S` are
  deleted; the three call sites use `$(eval $(call EMBED_BLOB,...))`
  + `$(BLOB_OBJ_<name>)` instead. `tools/mkrd.c` migrates from
  hand-rolled `extern axl_embedded_ramdiskdxe[]` decls to
  `AXL_EMBED_DECLARE` / `AXL_EMBED_DATA` / `AXL_EMBED_SIZE`. No
  behavior change; same symbols, same .efi bytes.

- **`axl_service_detach_driver` no longer runs teardown.** The
  function is now timer-detach only; callers that own a "setup
  ran → teardown should run" relationship invoke
  `axl_service_teardown` explicitly. Previously teardown was
  hidden inside detach_driver's success path, which silently
  skipped teardown when `axl_loop_detach_driver` returned ERR —
  any future failure mode there inherited the silent skip.
  Splitting makes each function's responsibility narrow and the
  `AXL_SERVICE_DRIVER` macro's unload-time flow visible. New
  public `axl_service_teardown(svc)` returns the teardown
  callback's rc so the macro's unload stub propagates it into
  the `EFI_STATUS` `gBS->UnloadImage` observes — teardown
  failure surfaces to the firmware rather than getting
  absorbed.

  Migration: any consumer that called `axl_service_detach_driver`
  expecting it to run teardown follows up with
  `axl_service_teardown(&svc)` directly. axl-webfs (the only
  out-of-tree consumer) uses `axl_service_stop` / the
  `AXL_SERVICE_DRIVER` macro, neither of which call
  detach_driver directly — so no migration on the consumer
  side.

- **AxlService gains visible teardown logging.** All
  framework-driven teardown invocations log `service '<name>':
  teardown ENTER` / `teardown EXIT rc=N` at debug level; a
  non-OK rc gets promoted to `axl_warning`. Bumped via
  `AXL_LOG_LEVEL=debug` from the consumer side; off by default.
  Prevents future "did teardown actually run?" misdiagnoses
  without forcing every consumer to add their own printf.

- **AxlService held-protocol hazard documented** on
  `<axl/axl-service.h>` typedefs (AxlServiceSetup,
  AxlServiceTeardown) and in `src/util/README.md`'s AxlService
  section. UEFI's `gBS->UnloadImage` performs a post-callback
  refcount check that refuses with `EFI_ACCESS_DENIED` if the
  image still holds open protocol references — the most common
  cause of "stop fails" on a service-shaped driver. Documented
  with the exact warning shape from `axl_driver_unload` so a
  consumer who hits this in the wild can search for and find
  the relevant explanation.

- **`axl_driver_init` signature tightened from `(void *, void *)`
  to `(AxlHandle, AxlSystemTable *)`.** Drivers using the
  `AXL_DRIVER` macro never see this — the macro casts internally.
  Hand-rolled `DriverEntry` consumers (tier-2 spec-protocol
  publishers like axl-webfs's filesystem driver) add two casts
  at the call site:

  ```c
  // before:
  axl_driver_init(ImageHandle, SystemTable);
  // after:
  axl_driver_init((AxlHandle)ImageHandle, (AxlSystemTable *)SystemTable);
  ```

  Pointer values are bit-identical; the cast is a typing-only
  formality. The strict signature keeps the AXL_DRIVER path's
  contract honest (consumers there really do work with
  `AxlHandle` and never see `EFI_*`).

- **Renamed the AXL service registry to the AXL protocol registry.**
  The abstraction is a thin name-keyed wrapper over UEFI's
  `InstallProtocolInterface` / `LocateProtocol` family — calling it
  "service" was colliding with a separate "service" concept in the
  paused axl-kernel POC (long-running, systemd-shaped process units),
  which we want to spin off as a sibling repo. Renaming now is cheap
  while the only consumer outside the SDK is axl-webfs (already
  migrated in lock-step). Pre-1.0 — no compat shim.

  Migration for downstream consumers — straight identifier renames:

  | Old                              | New                                |
  |----------------------------------|------------------------------------|
  | `axl_service_find`               | `axl_protocol_find`                |
  | `axl_service_enumerate`          | `axl_protocol_enumerate`           |
  | `axl_service_register`           | `axl_protocol_register`            |
  | `axl_service_register_name`      | `axl_protocol_register_name`       |
  | `axl_service_register_multiple`  | `axl_protocol_register_multiple`   |
  | `axl_service_unregister`         | `axl_protocol_unregister`          |
  | `axl_handle_get_service`         | `axl_handle_get_protocol`          |

  No verb changes — the rename is purely on the noun. Built-in
  well-known names (`"smbios"`, `"shell"`, `"simple-fs"`, `"tcp4"`,
  etc.) are unchanged. Internal file rename: `src/util/axl-service.c`
  → `src/util/axl-protocol.c`; doxygen / Sphinx / README sections
  updated to match. The PASS-line names in `sdk/examples/driver.c`
  changed from `driver-service-pin`/`-find` to
  `driver-protocol-pin`/`-find`; consumers parsing those strings
  must update.

### Removed

- **AxlService is now driver-only — `axl_service_run*` removed.**
  The four foreground-runs-the-service entry points
  (`axl_service_run`, `_with_loop`, `_args`, `_with_loop_args`) and
  the operational fields tied to them (`.on_signal`,
  `.watchdog_keep_armed`, `.restart_max`, `.restart_backoff_ms`)
  are gone. AxlService now describes a DXE driver, period — long-
  running work in UEFI lives in driver images, not foreground apps.

  Surviving entry points:
  - `AXL_SERVICE_DRIVER(svc)` — driver-image macro (unchanged).
  - `axl_service_attach_driver` / `_detach_driver` — used by the
    macro; rare for direct consumer use.
  - `axl_service_launch_embedded` / `_stop` / `_is_running` —
    foreground-side primitives for loading, stopping, querying a
    driver image.
  - `axl_service_teardown` — internal teardown hook.

  Surviving struct fields:
  ```c
  typedef struct {
      const char           *name;
      const AxlConfigDesc  *opts_descs;
      AxlServiceSetup       setup;
      AxlServiceTeardown    teardown;
      void                 *user;
      AxlGuid               protocol_guid;
      uint64_t              driver_tick_ms;  /* 0 = 50ms default */
  } AxlService;
  ```

  Migration: foreground apps that called `axl_service_run*` switch
  to `axl_service_launch_embedded` + (optional) supervise loop +
  `axl_service_stop`. The forthcoming `axl_service_main` helper
  packages this pattern; for now consumers wire it explicitly.

  service-demo's `run` verb migrated: launches the embedded
  driver, blocks on the default loop until Ctrl-C, then stops the
  driver. `test-service.sh` (which only tested the foreground sync
  path) deleted; `test-service-driver.sh` covers launch/stop/
  relaunch.

  Pre-1.0, no wire-compat bar. axl-webfs is the only known
  consumer; its in-process serve handler will need the same
  launch+supervise+stop migration.

### Fixed

- **`axl_file_rename` rejects cross-directory renames and
  malformed paths.** The UEFI backend's `SetInfo(FileInfo)` was
  receiving the full new-path (including `fs0:\` volume prefix)
  as the FileName, which FAT drivers documented-reject. Every
  WebDAV `MOVE` returned 409. Fix: extract basename before
  passing to the backend, verify any directory prefix matches
  the source, refuse cross-directory rename (use the new
  `axl_file_move` for that). Empty-basename inputs also
  rejected up-front.

- **`axl_url_parse` strict port parsing.** The `:PORT` segment
  now rejects non-digit characters, overflow past `uint16_t`,
  and trailing garbage; previously these silently parsed as
  truncated or zero. Callers that round-tripped malformed URLs
  through `axl_url_parse` will now see `AXL_ERR` instead of a
  silently-broken `AxlUrl`. Fixes a class of "why is my port
  wrong" bugs in URL-driven config.

- **`axl_http_response_set_range` now emits the `Content-Range`
  header per RFC 9110 §15.3.7.** The function set `status_code = 206`
  and copied the slice into the response body, but never wrote the
  `Content-Range: bytes <start>-<end>/<total>` header that 206
  responses MUST carry. Tolerant clients (curl, browsers) accepted
  the header-less 206 because `Content-Length` matched the requested
  slice; strict clients (some download managers, range-stitching
  HTTP libraries) would reject it. The function's docstring already
  promised the header — the implementation just never delivered.

- **DXE-driver-mode HTTP delivered headers but no body, server stuck
  in CLOSE-WAIT.** `send_response` called the synchronous
  `axl_tcp_send`, which spins a private `AxlLoop` and `axl_loop_run`s
  on it. In driver mode dispatch fires at `TPL_CALLBACK`, where
  `gBS->WaitForEvent` returns `EFI_UNSUPPORTED`. The wait failed
  silently, `sock->send_source` stayed pinned to the freed ephemeral
  loop, and the body send was rejected by `axl_tcp_send_async`'s
  "previous send still pending" guard. `reset_connection`'s
  `axl_tcp_close` then cancelled the queued Transmit before TCP4
  put it on the wire. `send_response` is now a single
  `axl_malloc(headers+body)` + one `axl_tcp_send_async` (or
  `axl_tls_write_async` for TLS) + one `on_response_sent` callback
  that frees `tx_buf` and decides keep-alive vs reset_connection.
  WS-upgrade 101 also async-ified. All `send_error_response`
  callsites stripped of the synchronous `reset_connection` they
  used to chain after — error responses now force `keep_alive=false`
  and let `on_response_sent` drive teardown after the wire transmit
  completes. Reproducer in `test/integration/test-driver-http.sh`
  (8 sequential GETs + body + CLOSE-WAIT settle check).

- **Driver-mode listener wedged after exactly `HTTP_DEFAULT_MAX_CONNS`
  requests.** `driver_dispatch_notify` was processing exactly one
  event source per 50 ms tick. Under HTTP load, recv-data callbacks
  synchronously submit `axl_tcp_send_async` (TCP4 typically completes
  the Transmit inline), but the corresponding tx-event was only
  checked on the NEXT tick. Each tick handled the older accept
  signal first (slot 0), so eight sequential GETs filled the conn
  pool with `active=true` slots whose `on_response_sent` never ran.
  The 9th connection saw `NO FREE SLOT` and the listener appeared
  wedged. Driver-mode dispatch now drains all signaled events per
  tick (capped at `2 × AXL_MAX_SOURCES` as runaway guard, hitting
  the cap is logged). Matches the doxygen contract on
  `axl_loop_attach_driver` ("processes whatever's pending in this
  tick before returning"). `axl_loop_run` was unaffected. Regression
  test in `test/integration/test-driver-http.sh` adds a malformed
  request after the 8 successful GETs to exercise the failure mode.

- **`axl_driver_set_load_options` leaked one allocation per
  load+set+unload cycle (142 bytes per driver instance in the
  axl-webfs reproducer).** The function `axl_malloc(size)`s a copy of
  the caller's data and hands the pointer to the firmware via
  `LoadedImage->LoadOptions`. The firmware retains the pointer for
  the loaded-image lifetime and provides no callback to free it;
  `axl_driver_unload` only called `gBS->UnloadImage`. AXL now tracks
  the copy in a fixed-capacity (16-slot) side table mapping
  `AxlDriverHandle → owned LoadOptions copy`, mirroring the
  `NotifyTimerEntry` pattern from
  `src/backend/native/axl-backend-native-event.c`.
  `axl_driver_unload` calls `load_options_release(handle)` BEFORE
  `gBS->UnloadImage` so a UnloadImage failure still doesn't leak.
  Re-set on a handle frees the old copy and reuses its slot.
  Out-of-slots returns `AXL_ERR` and frees the would-be copy
  rather than installing-and-leaking. Regression test in
  `test/integration/test-driver-leak.sh` (3 phases: basic, re-set,
  table-full at 17th load).

### Documentation

- **`src/util/README.md` and Sphinx glossary now define what UEFI
  means by "protocol".** UEFI's term is awkward — a "protocol" is
  a C struct of function pointers identified by a GUID and bound
  to a handle (closer to a COM interface or a Java/Swift interface
  on an instance than anything wire-shaped). The README's "Protocol
  Registry" section opens with a "What UEFI Means by Protocol"
  preamble + cross-language analogs; the glossary entry expands to
  match; the public header banner in `<axl/axl-sys.h>` carries a
  short pointer to the README.

### Tests

Unit test ratchet at 3125/3125 on both X64 and AARCH64. HTTP
integration 177/0, Redfish 12/0, net-tools 15/0, tcp-echo 4/0,
tool 31/0, cpu-idle PASS. `BUILD=RELEASE` clean on both arches;
`AXL_TLS=1 BUILD=RELEASE` clean on X64. `scripts/build-docs.sh`
zero warnings.

## 0.16.0 — 2026-05-08

### Added

- **`axl_time_get_us()`** — public monotonic-microsecond clock,
  declared in `<axl/axl-time.h>` alongside `axl_time_get_ms`. Thin
  pass-through to the architecture's cycle-counter backend (x86 TSC
  / aarch64 CNTPCT_EL0); first call calibrates and returns 0,
  subsequent calls are cheap. Prefer this over `axl_time_get_ms`
  for sub-second timing — the latter is wallclock-derived and not
  useful below ~1 s on most firmware. Closes the last extern in the
  tools tree (`tools/timetest.c` previously declared
  `axl_backend_get_monotonic_us` directly to avoid pulling the
  internal backend header).

- **`AxlArgsNode.help_prolog` / `help_epilog`** — two optional
  free-form text fields rendered in `--help` output. The prolog
  appears between the `name — help` header and `Usage:`; the
  epilog appears after all auto-generated sections. Per-node
  (sub-verb help shows the sub-verb's prolog/epilog, not the
  root's). NULL = nothing printed; every existing caller's `--help`
  output is unchanged. Use cases: multi-paragraph descriptions,
  usage examples, environment-variable lists, "see also" pointers,
  "report bugs to ..." footers.

### Changed

- **Style cleanup passes A1 / A2 / B / C** — mechanical
  no-behavior-change sweep across the source tree per
  `docs/Style-Cleanup-Plan.md`. Pass A dropped redundant
  `extern` declarations and hoisted mid-file `#include` directives
  to top-of-file include blocks. Pass B hoisted scattered
  typedefs / macros / file-scope statics into each file's canonical
  top section across 20 files. Pass C split four large multi-concern
  files into per-sub-module siblings:

    - `src/acpi/axl-acpi.c` → core + `axl-acpi-mcfg.c`,
      `axl-acpi-madt.c`, `axl-acpi-fadt.c` (typed-table readers each
      own their on-wire struct definitions and offset macros).
    - `src/backend/native/axl-backend-native.c` → core +
      `axl-backend-native-event.c` (events + timers + close-debug
      ring) + `axl-backend-native-mp.c` (MP services).
    - `src/data/axl-str.c` → core + `axl-str-bmh.c`
      (Boyer-Moore-Horspool substring search), `axl-str-base64.c`
      (RFC 4648 codec), `axl-str-scan.c` (`AxlStrReader` + `axl_sscanf`).
    - `src/pci/axl-pci.c` → core + `axl-pci-cap.c` (capability walk
      + cap-ID name tables + VPD reader).

  Internal headers (`axl-acpi-internal.h`, `axl-pci-internal.h`,
  `axl-service-internal.h`) added where the split-out files share
  helpers with the core. No public-API impact.

- **`docs/AXL-Coding-Style.md` codifies the split-vs-hoist rule** —
  when a section accumulates its own typedefs / macros / statics,
  prefer a sibling `.c` file with an internal header over a
  giant top-of-file declaration block. Function-local helper macros
  that reference caller-scope variables (e.g. va_list-bearing
  `SCAN_STORE_*`, `ESC_APPEND_CHAR`) are an explicit exception —
  they have to live next to their single caller.

### Fixed

- **`test_dell_transport_dispatch` no longer cascade-fails 7 of 7
  assertions under QEMU.** The test installs a mock Dell IPMI
  vendor protocol then opens a session, expecting to dispatch
  through the mock. Auto-detect (correctly, for real hardware)
  prefers SMBIOS Type 38 over the Dell vendor protocol — and OVMF
  publishes a Type 38 entry — so the mock never got called. Test
  now pins the transport via
  `axl_ipmi_session_new_with_transport(AXL_IPMI_TRANSPORT_DELL)`;
  the dispatcher's wire-shape regression guard (`&resp[0]` vs
  `&resp[1]` one-byte shift bug) is preserved without weakening
  auto-detect priority for real-hardware use. `AxlTestIpmi.efi`:
  98 passed / 0 failed under both KCS-mode and SSIF-mode QEMU
  boots (was 91 / 7).

## 0.15.0 — 2026-05-07

### Added

- **`axl_http_response_set_static(resp, body, size, content_type)`** —
  install a borrowed read-only body the SDK will NOT free after
  sending. Suited for embedded `.rodata` HTML / JS / CSS assets and
  other immutable blobs (xxd'd binary, JSON5 sidecar contents).
  Avoids the silent copy that `axl_http_response_set_text` /
  `_json` would force, and avoids the heap-corruption footgun of
  assigning a static literal to `resp->body` directly.

### Changed

- **`AxlHttpResponse.body` ownership contract is now documented** in
  `axl-http-server.h`: the SDK calls `axl_free` on the pointer
  after the response is sent unless `body_static` is set. New
  `body_static` field (zero-init false → preserves existing
  behavior for every existing caller; no migration required).
  Reported by an axl-webfs consumer after a `.rodata`-assigned
  body caused first-OK / second-hangs heap corruption.

- **`scripts/run-qemu.sh --timeout` is now honored in `--background`
  mode.** Previously the timeout was foreground-only; an abandoned
  background QEMU (e.g. driver dying with SIGPIPE mid-run) leaked
  its hostfwd binding and camped the host port forever. The
  background launch now wraps QEMU with `timeout(1)` the same way
  the foreground branch does. `--gdb` continues to bump the
  timeout to 3600 s for both modes.

### Migration

- **`AxlHttpResponse` struct grew by one `bool` (+ padding).**
  Pre-1.0 ABI churn — consumer projects (e.g. axl-webfs) must
  rebuild against this version; no source changes required for
  callers that go through the `set_text` / `set_json` / `set_file`
  / `set_range` helpers. Direct `resp->body = …` assignments still
  work and behave identically (zero-init `body_static = false`).

## 0.14.0 — 2026-05-06

### Added

- **`axl_strjoinv(separator, count, argv)`** — count+array variant of
  `axl_strjoin` for argv-shape inputs (e.g. joining `argc, argv` from
  a UEFI shell entry point). Saves the small reshape allocation
  needed to build a NULL-terminated copy. `axl_strjoin` is now a
  thin wrapper over `axl_strjoinv`.

- **`axl_nvstore_set_str(ns, key, str, attrs)`** — convenience
  wrapper that writes `axl_strlen(str) + 1` bytes (including the
  trailing NUL) so callers don't repeat the `+1` ritual at every
  string-variable site. Empty string writes a 1-byte NUL payload;
  `NULL str` is rejected (use `axl_nvstore_delete` to remove a
  variable).

- **`axl_nvstore_get_str(ns, key, &str)`** — heap-allocating string
  read on top of `axl_nvstore_get_alloc`. Trailing NUL is
  guaranteed (the alloc path zero-extends by one byte) so the
  result is always a valid C string regardless of whether the
  firmware payload included a NUL.

- **`axl_args_get_uint_offset(args, name, &out)`** — accessor for
  STRING-typed positionals/flags holding `base[+offset]` syntax.
  Reads the slot via `axl_args_get_string` and parses with
  `axl_strtou64_with_offset`. Walks parents like the other
  `axl_args_get_*` family members. Lets tools that accept
  register/memory addresses in a single argv token shrink each
  handler's fetch+parse from ~5 lines to 1. Returns
  `AXL_OK / AXL_ERR` (no in-band sentinel for `uint64_t` parse
  failure).

### Changed

- **`axl_strtou64_with_offset` docstring** — dropped two leaked
  downstream-tool examples per project rule "no consumer names in
  upstream code/docs". Behavior unchanged.

## 0.13.2 — 2026-05-06

### Fixed

- **`axl-cc --version` reports "unknown" when invoked through
  `/bin/axl-cc` on usrmerge distros** (Fedora / Arch / Ubuntu
  ≥19). The wrapper resolved its install dir with
  `cd "$(dirname "$0")"` which follows symlinks logically; on
  `/bin → /usr/bin` systems, `dirname /bin` = `/`, making
  `SDK_DIR = /` and breaking version + every relative path
  lookup. Also surfaced under `sudo` (the secure-PATH typically
  puts `/bin` ahead of `/usr/bin`). Fix: switch the `cd` to
  `cd -P` for physical-path resolution. Reported by a
  downstream consumer after upgrading to v0.13.1; one-character
  patch in `scripts/install.sh`'s axl-cc heredoc.

## 0.13.1 — 2026-05-06

### Fixed

- **CI clang-tidy dead-store flags** in `src/net/axl-tcp-sync.c`
  (`tcp_find_service_binding`). A newer clang-tidy on the GitHub
  Actions runners flagged two `chosen_rank = N` assignments
  followed by unconditional `break` in the loop, with the var
  never read after the loop — same code passed CI on v0.12.0.
  Behavior unchanged; the conceptual rank scheme is preserved as
  comments at the corresponding sites. v0.13.0's tagged commit
  has a red CI for this reason despite all release artifacts
  shipping correctly. v0.13.1 restores green-CI on the release
  tag.

## 0.13.0 — 2026-05-06

### Added

- **AxlSmbus PIIX4 direct-I/O backend** (`src/smbus/axl-smbus-piix4.c`) —
  third transport alongside EFI_SMBUS_HC and EFI_I2C_MASTER. Targets
  the AMD FCH SMBus controller (1022:790b family) when the firmware
  declines to expose it via the standard EFI protocols. Mirrors
  Linux's `i2c_piix4` algorithm split: SMBSLVCNT IMC arbitration on
  the MAIN controller, plain access on the AUX. New transport enum
  `AXL_SMBUS_TRANSPORT_PIIX4`. Walker integration in
  `axl_smbus_new_with_probe` and `axl_smbus_visit_all`.

- **New AxlSmbus public APIs**:
  - `axl_smbus_describe(s)` — per-instance human-readable identity
    (e.g. "AMD FCH PIIX4 AUX port 1 at 0xB20"). Filled by each
    backend at session-open time.
  - `axl_smbus_quick(s, slave, is_read)` — SMBus QUICK protocol
    (address+R/W ACK probe, no command, no data). Linux's
    `i2cdetect` default mode.
  - `axl_smbus_receive_byte(s, slave, *out)` — SMBus Receive Byte
    (read 1 byte, no command). The safer EEPROM-area probe Linux's
    i2cdetect uses for 0x30..0x37 + 0x50..0x5F.

- **`tools/i2c.efi`** — Linux `i2c-tools`-style explorer over
  AxlSmbus. Verbs: `list`, `probe`, `get`, `set`, `dump`. AUTO mode
  matches Linux i2cdetect's per-address mode selection (QUICK
  default, Receive Byte for EEPROM-prone ranges).

- **JEDEC SPD5118 hub protocol** for DDR5 SPDs — modeled byte-for-
  byte on Linux's `drivers/hwmon/spd5118.c`. Identifies hubs via
  MR0:MR1=0x18:0x51 device-ID check, preserves the addr-mode bit
  on every page-select, caches the current page across reads, and
  implements the Renesas/ITD stuck-page recovery dance. Replaces
  the prior "blind write MR11=0 then read at 0x80" probe which
  silently mis-attributed any responder at 0x50..0x57.

- **`AXL_LOG_LEVEL` env var + `axl_log_init_from_env()`** — Glib-
  style log filter with per-domain syntax (`smbus:debug,net:info`,
  wildcard `*:warn,smbus:debug`, aliases `all` / `off`).
  Case-insensitive level keywords. Lazy init at every entry point
  that observes levels (both log-emission paths plus both
  setter functions). RUST_LOG precedence: env is the baseline,
  programmatic `axl_log_set_level` / `axl_log_set_domain_level`
  calls win.

- **`AXL_DIAG` env var** — gates `axl_diag_startup`'s cross-tool
  startup-diagnostic dump (SDK / arch / protocols / handles).
  Tools call the function unconditionally; it self-gates on the
  env var. Frees the `-v` short flag across tools to carry
  Linux-counterpart semantics.

### Changed

- **AxlSpd codec dispatch** now identifies SPD5118 hubs by reading
  MR0:MR1 first, falling through to the legacy "byte-2 mem-type"
  heuristic only when the device-ID doesn't match. Fixes a long-
  standing mis-route where DDR5 hubs took the unknown-codec branch
  because register 2 on a hub is MR2 (revision), not the SPD
  memory-type byte (which lives at content offset 2 = register
  0x82 after page-select).

- **AxlSpd / memspd platform limitations documented** at three
  layers (`<axl/axl-spd.h>` API doc, `src/spd/README.md`,
  `tools/memspd.c` help text). Empirically verified on UEFI AND
  on Linux from kernel context (kernel 6.19.10, spd5118 driver
  fails to bind on the same hardware): AMD FCH AUX controller
  exhibits the false-ACK + zero-data quirk Linux warns about in
  `drivers/i2c/busses/i2c-piix4.c` lines 968-974. On affected
  platforms callers fall back to SMBIOS Type 17 — same data
  source `dmidecode -t 17` exposes.

- **`grep -v` now means INVERT MATCH** — Linux grep semantics. The
  prior unused boolean labelled "Verbose output" is gone; the old
  `--verbose` long form moved to `--show-progress` (no short
  alias). **Breaking** for any script that used `grep -v`
  expecting the no-op verbose behavior.

- **`cat -v` shows non-printing characters** — Linux `cat -v` /
  `--show-nonprinting` semantics. Standalone `-v` doesn't enable
  `-E` or `-T` (the existing `-A` meta still bundles all three).

- **`lsusb --debug` and `lspci --debug` removed.** Both forced
  `axl_log_set_level(AXL_LOG_DEBUG)`. Use `AXL_LOG_LEVEL=debug` —
  or per-domain `usb:debug` / `pci:debug` — instead.

- **`memspd --verbose` removed entirely.** It was only a trigger
  for `axl_diag_startup`. Use `set AXL_DIAG 1` instead.

- **`mkrd --verbose` simplified** — no longer overrides log level
  or unconditionally calls `axl_diag_startup`. The flag still
  triggers the mkrd-specific `EFI_RAM_DISK_PROTOCOL` probe.

- **`netinfo --verbose` no longer overrides log level.** Tool-
  specific richer-payload behavior still works the same way.

- **`share/pci-ids.json5` is now the single PCI sidecar** — schema 2
  hierarchical, with two top-level sections: `vendors[]` (vendor /
  device / subsystem) and `classes[]` (base / subclass / progIF).
  Both `axl_pci_ids_load` and `axl_pci_class_load` consume this
  file; each ignores the section it doesn't care about. Closes the
  convention gap that left `pci-class.json5` at schema 1 (flat)
  while `pci-ids.json5` had moved to schema 2 (hierarchical).

- **`share/pci-class.json5` removed.** Class data lives in
  `pci-ids.json5`'s `classes[]` section now. Consumers that passed
  `"pci-class.json5"` via `override_path` need to repoint at
  `pci-ids.json5`. Auto-discovery callers see no behavior change —
  same lookup semantics, single canonical filename.

- **`scripts/pci-ids-to-json5.py` simplified** — `--schema 2`
  (default) emits the unified file in one pass (vendors + classes,
  both hierarchical). Drops `--unified` (now redundant) and
  `--emit-class` (the separate file is no longer generated).
  `--schema 1` retained as a back-compat path for the legacy flat
  vendors-only layout.

### Added

- **Schema 2 hierarchical class layout** in
  `<axl/axl-pci.h>`'s sidecar contract — `classes: [{ base, name,
  subclasses: [{ sub, name, progs: [{ prog, name }] }] }]`. The
  loader (`src/pci/axl-pci-class.c`) accepts both schema 1
  (legacy flat) and schema 2 (hierarchical) and routes both into
  the same composite-key hash tables, so lookups are
  layout-agnostic.

### Tests

- Schema 2 hierarchical class parser coverage in
  `axl-test-platform.c` — fixtures exercising the v1 → v2 result
  equivalence (same data, both layouts, same query results),
  nameless-base parent nodes, and schema-99 rejection. +10 tests
  (2555 → 2565 both arches).

## 0.12.0 — 2026-05-04

### Added

- **`AxlHashTableInsertResult` typed enum** in
  `<axl/axl-hash-table.h>` — `axl_hash_table_insert` and
  `axl_hash_table_replace` return type promoted from `int` to the
  new enum: `AXL_HASH_TABLE_NEW = 1`, `AXL_HASH_TABLE_REPLACED = 0`,
  `AXL_HASH_TABLE_ERR = -1`. Numeric values match the prior int
  contract — consumers comparing against literal `1`/`0`/`-1` keep
  working unchanged. New code can write `!= AXL_HASH_TABLE_ERR` /
  `== AXL_HASH_TABLE_NEW` for a status-shaped read. Follows the
  AxlSidecarStatus per-module-status precedent. (Phase H3.)

- **`axl_device_path_to_text(dp)`** in `<axl/axl-sys.h>` — wraps
  EFI_DEVICE_PATH_TO_TEXT_PROTOCOL, returning the firmware's
  canonical `PciRoot(0x0)/Pci(0x3,0x0)/MAC(...)` representation
  as UTF-8. Caller frees with `axl_free`. axl-boot.c had grown a
  private copy for boot-option decoding; promoted to a real
  public API and refactored to dogfood it.

- **`axl_net_ensure_drivers` breadcrumbs** — emits begin/end
  info-level log lines (`"starting (N SNP handles)"`,
  `"M drivers loaded, SNP handles N→K"`) so diagnostic tools
  can surface whether ensure_drivers actually contributed new
  SNP handles vs. found everything already there.

- **`netinfo` diagnostic verbs and flags** — turns netinfo from
  "make networking work" into a "what does this firmware
  natively provide" diagnostic. New surface:
  - `-n` / `--no-load`: skip `axl_net_ensure_drivers` entirely;
    enumerate only what the firmware natively provides.
  - `list-bundle`: walk every mounted volume's `drivers/<arch>/`
    and list staged `.efi`/`.efidrv` files.
  - `diag`: composite report — firmware vendor/rev/spec, mounted
    volumes with full device paths, all PCI Network Controllers
    with VID:DID lookup, driver bundle inventory, NIC handles
    before and after driver-load, ensure_drivers status, final
    interfaces table. Intended for copy-paste to a maintainer.
  - `-v` now wraps each verb with pre-/post-load NIC handle
    snapshots so the diff is visible.
  - Per-NIC `-v` output adds the device-path text (PCI BDF / USB
    topology / MAC in canonical form) and NII Revision when a
    BY_DRIVER agent is found for the NII protocol.
  - `list` no longer fail-closes when ensure_drivers fails — zero
    interfaces is itself useful information. `ping` keeps the gate.

- **`AxlStatus` enum** in `<axl/axl-macros.h>` — project-wide typed
  status for functions whose return value carries more information
  than success/failure. Promotes the prior `#define AXL_OK / AXL_ERR
  / AXL_CANCELLED` magic-int triple to a named enum and adds
  **`AXL_TIMEOUT (-3)`** as a fourth code so callers can distinguish
  "deadline elapsed" from "you passed garbage." Numeric values stay
  stable; new codes only ever extend the negative range. Code that
  compares against the constants (`rc == AXL_CANCELLED`) and code
  that compares against literal integers (`rc == -2`) both still
  work — promotion is purely additive at the value level.

  Adoption: the entire wait/event family promoted from `int` to
  `AxlStatus` return type — `axl_event_wait`, `axl_event_wait_timeout`,
  `axl_wait_for`, `axl_wait_for_with_tick`, `axl_wait_for_flag`,
  `axl_wait_for_word`, `axl_wait_ms`, plus the internal
  `_axl_event_wait_timeout_with_tick` and the per-protocol
  `_axl_{udp,tcp,dns,ip4}_wait` Tier 4 helpers.

  Behavior change inside the enum: `axl_event_wait_timeout` (and
  the rest of the wait family) now returns `AXL_TIMEOUT` on the
  deadline path instead of overloading `AXL_ERR (-1)` for both
  timeout and invalid-arg failures — the prior overload was a
  latent bug consumers couldn't disambiguate. Pure-sleep callers
  (`axl_sleep`/`axl_msleep`/`axl_usleep`/`axl_wait_ms` with no
  condition) collapse `AXL_TIMEOUT` → `AXL_OK` internally so
  ergonomics are unchanged.

- **`AxlStatus` migration policy in `axl-args.h`** — `axl_args_run`
  explicitly stays `int` (POSIX-exit-code shaped: 0/1 returned from
  `main()` flow into the process exit code, where `AxlStatus`'s
  negative values would round to 254/255). Documented inline so
  future readers don't propose flipping it.

### Tests

- **netinfo integration tests** — 4 new sections in
  `test/integration/test-net-tools.sh` covering `--no-load`,
  pre/post snapshot headers + device-path rendering under `-v`,
  `list-bundle` (asserts "no drivers staged" on the test image),
  and `diag` (asserts each section header lands).

- New `test_event_timeout_distinct_from_error` in
  `axl-test-event.c` — regression test for the AXL_TIMEOUT vs
  AXL_ERR disambiguation. Confirms NULL event yields `AXL_ERR`
  while a deadline yields `AXL_TIMEOUT` and the two are distinct
  values. Existing event/wait tests re-pointed at the named
  constants instead of bare `-1`.

### Fixed

- **Stale archive members across structural header changes** —
  the libaxl.a build recipe now deletes the archive before
  `ar rcs` rebuilds it. `ar` insert-or-replace was retaining
  stale `.o` members from renamed/removed sources; a future
  `ar` lookup picked the stale copy first since `ar` preserves
  insertion order. Resolves the documented "After any structural
  change to a public-header struct, run `make clean` first"
  footgun — incremental builds are now reliable.

- **Phase H1 typos from sed regex** — 8 docstring sites in
  `<axl/axl-tcp.h>`, `<axl/axl-socket.h>`, `<axl/axl-net.h>`,
  `<axl/axl-udp.h>` had `failure.or` / `error.or` (period instead
  of space) from an unescaped `.` in the H1a networking-cluster
  sed. Cosmetic, but fixed before tag.

- **`mkrd.efi` recipe-override warnings** — Makefile's generic
  tool foreach was emitting two-line "overriding recipe" /
  "ignoring old recipe" warnings on every build because the
  special mkrd-with-blob rule overrode it. `$(filter-out
  mkrd,$(TOOL_NAMES))` removes the conflict; mkrd has its own
  explicit recipe.

- **Test runner build hint** — `test_add_efi`'s "Build first"
  message now picks the right `make` target based on the missing
  artifact (`make tools` for `tools/*.efi`, `make tests` for
  `AxlTest*.efi`) instead of suggesting `./build.sh --rebuild`.

- **Doc-build warnings reduced from ~240 to 119** — Sphinx
  toctree pointed at a renamed `modules/stream-port` page (now
  `modules/port`); `@code{.json}` and ` ```json5` blocks
  containing JSON5-style content (unquoted keys, single-quoted
  strings) switched to `@code{.js}` / ` ```js` lexer that
  handles the shape; anonymous SMBIOS enums named (see Changed
  above). Remaining 119 warnings are Doxygen `\ref` cross-
  reference resolution failures — flagged for a future doc
  cleanup pass; non-blocking.

### Changed

- **`axl_mem_fail_next_alloc` works in RELEASE builds** — the OOM
  injection counter was previously gated by `#ifdef AXL_MEM_DEBUG`
  and no-op'd in RELEASE. The counter check is one well-predicted
  branch on the malloc path; lifting it out of the guard makes
  the public API contract hold universally and lets RELEASE
  builds exercise their own error-handling paths. The genuinely-
  costly debug machinery (alloc-fill 0xDA, fence words, leak
  list) stays DEBUG-only. Header docstring + src/mem/README.md
  updated to reflect the new contract.

- **Backend hygiene — `<axl/axl-backend.h>` operations use
  AXL_OK/AXL_ERR** — the internal backend abstraction (used by
  every library module) now follows the same single-failure
  convention as the public API. 25 backend ops converted; 64
  return statements + 12 ternary `EFI_ERROR(...) ? -1 : 0`
  rewrites in `src/backend/native/axl-backend-native.c`.

- **Anonymous SMBIOS enums named** — five `enum { ... }`
  declarations in `<axl/axl-smbios.h>` promoted to
  `typedef enum { ... } AxlSmbiosFoo`:
  `AxlSmbiosTableType`, `AxlSmbiosIpmiInterface`,
  `AxlSmbiosHostIfaceType`, `AxlSmbiosHostIfaceProtocol`,
  `AxlSmbiosBoardType`. Enumerator values and call-site int
  compatibility are unchanged. Resolves Sphinx C-domain
  duplicate-declaration noise (~104 build warnings).

- **`<axl/axl-http-server.h>` named-constants hygiene** — all 17
  HTTP-server operations (`axl_http_server_set`, `_set_max_connections`,
  `_set_body_limit`, `_set_keep_alive`, `_use`, `_add_route`,
  `_add_static`, `_attach`, `_run`, `_use_tls`, `_add_websocket`,
  `_ws_broadcast`, `_use_auth`, `_add_route_auth`, `_use_cache`,
  `_set_route_ttl`, `_add_upload_route`) now return `AXL_OK`/`AXL_ERR`.
  Three callback typedef contracts (`AxlHttpMiddleware`,
  `AxlAuthCallback`, `AxlUploadHandler`) updated to document
  `AXL_OK`/`AXL_ERR` returns — consumers can return either named
  constants or literal 0/-1 (numerically equivalent). The static
  middleware-runner in `src/net/axl-http-dispatch.c` updated to
  compare middleware callbacks against `AXL_OK`. Caller updates:
  `test/unit/axl-test-net.c` (1 site). Ninth and final module of
  Phase H1a from the originally-audited bool-sweep targets.

- **`<axl/axl-string.h>` named-constants hygiene** — all 11
  AxlString builder operations (`axl_string_append`, `_append_len`,
  `_append_printf`, `_append_c`, `_prepend`, `_prepend_len`,
  `_prepend_c`, `_insert`, `_erase`, `_truncate`, `_overwrite`)
  now return `AXL_OK`/`AXL_ERR`. The pointer producers
  (`axl_string_new`, `_new_size`, `_str`, `_steal`,
  `axl_asprintf`), the count returner (`axl_string_len` —
  `size_t`, NULL→0), and void functions are unchanged. The ternary
  return in `axl_string_append_printf` (`b->error ? -1 : 0`)
  converted. Header gains `#include <axl/axl-macros.h>` (was missing
  because the prior bool-sweep added `<stdbool.h>`; the H1a hygiene
  pass uses AXL_OK/AXL_ERR which need axl-macros.h directly).
  Caller updates: `src/data/axl-json-build.c` (3). Eighth module of
  Phase H1a.

- **`<axl/axl-driver.h>` named-constants hygiene** — all 12 int-
  returning operations (`axl_driver_load`, `_start`, `_connect`,
  `_disconnect`, `_unload`, `_set_load_options`, `_set_unload`,
  `_connect_handle`, `_locate`, `_ensure`, `_ensure_with_embedded`,
  `_load_dir`) now return `AXL_OK`/`AXL_ERR`. Two ternary returns
  (`EFI_ERROR(...) ? -1 : 0`) in the impl converted. Static
  helpers in src/util/axl-driver.c also converted for internal
  consistency. `axl_image_unload` (which passes through
  axl_driver_unload's rc) updated to use AXL_OK in its rc-init and
  NULL-arg paths. Call sites in `src/net/axl-net-dhcp.c`,
  `src/util/axl-image.c`, `test/unit/axl-test-util.c` (8 sites
  including 1 rc-indirection) updated. Seventh module of Phase H1a.

- **`<axl/axl-sys.h>` named-constants hygiene** — 9 single-failure
  ops (`axl_map_refresh`, `axl_sys_get_firmware_info`,
  `axl_sys_get_memory_size`, `axl_handle_get_service`,
  `axl_service_find`, `axl_service_enumerate`, `axl_service_register`,
  `axl_service_unregister`, `axl_service_register_multiple`) now
  return `AXL_OK`/`AXL_ERR`. The multi-shape iterator
  `axl_device_path_for_each` (returns 0 / callback-rc / -1 for
  malformed) and the count returner `axl_device_path_size` (size_t)
  deliberately keep literal returns. Call sites in
  `src/net/axl-net-dhcp.c`, `tools/sysinfo.c`, `tools/mkrd.c`,
  `tools/netinfo.c` updated. Sixth module of Phase H1a.

- **`<axl/axl-stream.h>` named-constants hygiene** — 5 single-failure
  ops (`axl_stream_set_stdout_tee`, `_stderr_tee`, `_encoding`,
  `axl_fseek`, `axl_fflush`) now return `AXL_OK`/`AXL_ERR`. The count
  returners (`axl_pread`, `axl_pwrite`, `axl_fread`, `axl_fwrite`,
  `axl_ftell`) deliberately keep their `-1` sentinel — return value
  carries information beyond status. The multi-shape iterator
  `axl_stream_for_each_line` (returns 0 / callback-rc / -1) also
  unchanged. Call sites in `tools/grep.c`, `test/unit/axl-test-util.c`,
  `test/unit/axl-test-io.c` updated. Fifth module of Phase H1a.

- **`<axl/axl-mem-phys.h>` named-constants hygiene** — all 10
  single-failure operations (`axl_mem_phys_map`, `_read8`, `_read16`,
  `_read32`, `_read64`, `_write8`, `_write16`, `_write32`, `_write64`,
  `_search`) now return `AXL_OK`/`AXL_ERR`. Header gains
  `#include <axl/axl-macros.h>` since the docstrings now reference
  the named constants. `@code` example block updated to compare
  against `AXL_OK`. Test sites in `test/unit/axl-test-platform.c`
  (18 sites including one `rc`-indirection) updated. Fourth module
  of Phase H1a.

- **`<axl/axl-tls.h>` named-constants hygiene** — single-failure
  TLS operations (`axl_tls_init`, `axl_tls_generate_self_signed`,
  `axl_tls_server_set_cert`, `axl_tls_write`, `axl_tls_write_async`)
  now return `AXL_OK`/`AXL_ERR` named constants. Both stub
  (AXL_TLS=0) and real (AXL_TLS=1) implementations updated. The
  multi-shape functions `axl_tls_handshake` and `axl_tls_read`
  (return 0 / 1 for "more data needed" / -1 for error) deliberately
  keep literal returns — those are not single-failure shape.
  Header `@code` example updated. Call sites in
  `src/net/axl-http-client.c`, `src/net/axl-http-response.c`,
  `src/net/axl-http-server.c`, `test/unit/axl-test-net.c` updated.
  Third module of Phase H1a.

- **`<axl/axl-ring-buf.h>` named-constants hygiene** — single-failure
  ring-buf operations (`axl_ring_buf_init`, `_init_fixed`,
  `_push_msg`, `_pop_msg`, `_peek_msg`, `_push_elem`, `_pop_elem`,
  `_peek_elem`, `_peek_nth_elem`, `_set_nth_elem`) now return
  `AXL_OK`/`AXL_ERR` named constants. Signatures unchanged. The
  byte-count returners (`_push`, `_pop`, `_peek`, `_discard`,
  `_*_regions`, `_get_*`) keep `uint32_t` returns with literal `0`
  for empty/no-op (count, not status). Call sites in
  `src/loop/axl-defer.c`, `experiments/axl-kernel/test/`,
  `sdk/examples/ring-buf-demo.c`, `test/unit/axl-test-data.c`
  updated. Second module of Phase H1a.

- **`<axl/axl-fs.h>` named-constants hygiene** — operation
  functions (`axl_file_get_contents`, `axl_file_set_contents`,
  `axl_file_info`, `axl_file_delete`, `axl_file_rename`,
  `axl_dir_mkdir`, `axl_dir_rmdir`, `axl_dir_list_json`,
  `axl_volume_enumerate`) now return `AXL_OK` / `AXL_ERR` named
  constants in their impl and standardized docstrings. **Signatures
  unchanged** — `int` return type is the documented shape per
  [docs/AXL-Coding-Style.md §"Return Value Conventions"](docs/AXL-Coding-Style.md)
  for single-failure operations, so consumers comparing against
  literal `0`/`-1` or against `AXL_OK`/`AXL_ERR` both compile and
  run unchanged. Call sites in `src/`, `tools/`, `test/`, `sdk/`
  updated to compare against the named constants for clarity.
  `axl_dir_walk` deliberately keeps literal `0`/`-1` because it
  propagates callback return values (multi-shape, not single-
  failure). First module of Phase H1a per
  [docs/ROADMAP.md §"API Hygiene"](docs/ROADMAP.md).

- **`AxlTcpCallback` and `AxlSocketCallback` `status` parameter**
  promoted from `int` to `AxlStatus` — the async TCP and AxlSocket
  completion callbacks receive a typed status code now. Numeric
  values are unchanged (`AXL_OK = 0`, `AXL_ERR = -1`, `AXL_CANCELLED
  = -2`), so existing callbacks compile and run unchanged at the
  ABI level. Internal callbacks (8 in `src/net/`), SDK examples
  (`echo-server.c`, `tcp-echo-server.c`), test callbacks, and the
  experimental axl-kernel POC updated to use `AxlStatus` parameter
  type and named constants in comparisons (e.g. `if (status !=
  AXL_OK)` instead of `if (status != 0)`). `axl-tcp.h` and
  `axl-socket.h` gain a `<axl/axl-macros.h>` include for the
  enum type. The `AxlTcp` synchronous wrappers' internal
  `SyncResult.status` field promoted to `AxlStatus` to match.

## 0.11.2 — 2026-05-04

### Added

- **`axl_console_read_key(timeout_ms, *AxlKey)`** + **`axl_console_flush_input()`**
  in new `<axl/axl-console.h>` — single-keystroke reader with a
  bounded timeout. Three modes: `0` non-blocking (returns -1
  immediately if the queue is empty), `UINT64_MAX` block forever,
  any other value bounds the wait in milliseconds. Wraps the
  backend's `WaitForKey` event + a freshly-created timer event,
  closed unconditionally on return so a slow key path doesn't leak.
  `flush_input` drains buffered keystrokes (eat type-ahead).
  Unblocks any interactive UEFI tool — `y`/`n` prompts, "press any
  key", arrow-key menus — that previously had to roll its own
  ConIn machinery.

- **`axl_image_verify_signature(path, consult_db, *info)`** +
  **`axl_image_signature_info_free()`** in new
  `<axl/axl-image-verify.h>` — PE Authenticode signature
  inspection without launching the image. Two-axis check:
  *presence* (parse the PE Certificate Table data directory from
  raw bytes — works regardless of Secure Boot state) and *db
  validity* (when `consult_db=true`, the firmware's PE loader
  dry-runs the signature check via `LoadImage(SourceBuffer)` +
  immediate `UnloadImage`; `EFI_SECURITY_VIOLATION` → invalid,
  `EFI_SUCCESS` → valid, anything else → "not consulted" with
  presence-only fallback). The `subject_cn` and `issuer_cn`
  fields populate from the first certificate in the PKCS#7
  SignedData bundle via a small in-tree DER walker —
  PrintableString and UTF8String CommonNames are extracted as
  heap-allocated UTF-8; T61String / BMPString / IA5String stay
  NULL (consumer renders "(unknown)" rather than risk
  malformed-string crashes). Best-effort, diagnostic-only —
  not a security-decision input (the formal way to identify the
  Authenticode signer is via SignerInfo's IssuerAndSerial; this
  walker assumes the conventional first-cert ordering). Unblocks
  offline integrity-check tooling — incident response on a
  suspect EFI binary, BIOS-update pre-flight, bootable-media
  verification — without committing to launching the image.

  Side-effect note (documented in the header): the dry-run path
  runs the firmware's PE loader, which allocates image memory,
  applies relocations, and invokes any registered
  `EFI_SECURITY2_ARCH_PROTOCOL` handlers. Production firmwares
  that hook those for audit logging, PCR measurement, or `dbx`
  notifications will trigger those side effects on every
  `consult_db = true` call. Pass `false` when those side effects
  are unacceptable.

### Test stats

2543 unit tests passing on both X64 and AARCH64 (was 2522 at
v0.11.1 cut; +21 across the new console primitive, image-verify
two-axis check, and the X.509 CN extractor — including 7 hand-
crafted DER fixtures exercising the Name walker against
PrintableString / UTF8String / RDN ordering / no-CN /
unsupported-encoding / truncated-input edge cases).

## 0.11.1 — 2026-05-03

### Changed

- **`axl_smbios_slot_usage_str(0x05)` returns spec-canonical
  `"Unavailable"`** (was `"CPU NOT INSTALLED"`, a vendor
  reinterpretation). SMBIOS 3.7 Table 12 row 0x05 is "Unavailable";
  vendor-flavored renderings (e.g. an OEM that wants
  "CPU NOT INSTALLED" for socket-associated 0x05 slots) belong in
  consumer code via the typed
  `AxlSmbiosSystemSlot.current_usage` raw byte. Breaking change for
  downstream tools that grep for the literal old string.

- **`axl_smbios_get_oem_string` signature gains a `*required` out
  parameter** (was `(idx, buf, buf_cap)`, now
  `(idx, buf, buf_cap, *required)`). The truncation contract
  changed: a too-small buffer now returns -1 without copying
  (instead of silently truncating), and `*required` is set to
  the byte count needed (string length + NUL). NULL `*required`
  is allowed. Breaking change for any consumer that called the
  old 3-arg form expecting silent truncation; the v0.11.0
  shipping signature was test-only so no in-tree callers are
  affected.

### Removed

- **`AxlIpmiCapabilities.dell_idrac_interface`** — informational
  probe of a reverse-engineered Dell iDRAC GUID with no public
  spec. Field removed from the struct, GUID + probe call removed
  from `src/ipmi/axl-ipmi.c`, and the corresponding
  `tools/ipmi.c probe` line removed. Pre-1.0 ABI reorder of
  subsequent fields. The Dell `EFI_IPMI_TRANSPORT` adapter
  (`axl-ipmi-dell.c`) and its `dell_ipmi_transport` capability
  bool stay — that protocol's shape is published in open-source
  uefi-ipmitool, so it qualifies as publicly knowable vendor-
  protocol naming.

### Fixed

- **Comments referencing "Mongoose Mini PC"** (Dell internal
  product name) for SMBIOS chassis type 0x23 changed to "Mini PC"
  per SMBIOS 3.7 spec. Bucket assignment unchanged
  (0x23 → `AXL_SMBIOS_CHASSIS_CLASS_EMBEDDED`); comment-only
  cleanup across `src/smbios/axl-smbios.c`,
  `include/axl/axl-smbios.h`, `src/smbios/README.md`, and the
  test description.

### Added

- **`axl_ipmi_chassis_identify(session, interval_sec, force_on)`**
  — typed wrapper around IPMI Chassis 0x04 (front-panel ID LED)
  next to `axl_ipmi_chassis_control`. Sends 1 byte (timed
  identify) when `force_on` is false, 2 bytes (with bit 0 of byte
  1 set) when true. Returns 0 on CC 0x00, -1 on transport error
  or non-zero CC; CC observable via
  `axl_ipmi_session_last_cc()`. 8 unit-test scenarios covering
  the wire-format paths and the CC=0xC1 / 0xCC / transport-error
  failure modes.

- **`axl_pci_get_header_type(addr, *type, *is_multi_function)`**
  — typed reader for PCI config offset 0x0E. Splits the byte into
  the new `AxlPciHeaderType` enum (`NORMAL` / `BRIDGE` / `CARDBUS`)
  and the bit-7 multi-function flag. Either out param NULL is
  allowed. Absent-function precheck via `VID == 0xFFFF` mirrors
  `axl_pci_get_vid_did`'s posture so callers don't get a bogus
  "0x7F multi-func" result on missing slots.

- **`axl_pci_get_subsystem(addr, *svid, *sdid)`** — typed reader
  for SVID/SDID at config offsets 0x2C/0x2E with header-type-0
  check baked in. Returns -1 for non-Type-0 functions (PCI-PCI
  bridges and CardBus bridges use those bytes for unrelated
  fields). Retires three raw config-space reads + manual header-
  type masking that consumers re-implement on every PCI walk.

- **`axl_nvstore_get_alloc(ns, key, **buf, *size)`** — read-with-
  malloc variant of `axl_nvstore_get`. Probes for size, allocates
  `needed + 1` bytes (zero-extended trailing byte so callers can
  treat the result as NUL-terminated), reads the payload, and
  hands the buffer back to the caller. Caller frees with
  `axl_free`. Probe-then-grow uses the probe's return code to
  distinguish a 0-byte variable (success, 1-byte NUL allocation)
  from a missing variable (-1). UEFI's `SetVariable(size=0)` means
  "delete" so the empty-variable path can't be exercised on the
  EFI backend; the distinction matters for any future backend
  (Linux `/sys/firmware/efi/efivars/`, in-process mock harness)
  that allows 0-byte values.

- **`axl_smbios_get_oem_string(idx, buf, buf_cap)`** — convenience
  reader for SMBIOS Type 11 OEM Strings by 1-based global index
  across all Type 11 records. Walks records in firmware order,
  accumulates per-record string counts, copies the string at the
  requested index into the caller's buffer with NUL-terminating
  truncation. Most platforms ship a single Type 11 record; the
  multi-record path is robustness for firmware that splits OEM
  strings across records. The existing
  `axl_smbios_read_oem_strings(hdr, ...)` is still available for
  callers that want raw string-pointer arrays.

- **`AXL_ARG_CHOICE` typed positional / flag** — new
  `AxlArgType` enum value plus a `choices` field on `AxlArgDesc`
  (NULL-terminated `const char *const *`). The framework rejects
  any input not in the allowed set with a breadcrumb-prefixed
  error matching the out-of-range numeric format, and emits the
  choice list as a `<a|b|c>` value hint in `--help`. NULL or
  empty `choices` array degrades to `AXL_ARG_STRING` (caller can
  declare CHOICE without a list when validation is custom).
  Comparison is case-sensitive. Field is appended to the end of
  `AxlArgDesc`, so existing zero-initialized literals via
  designated initializers keep working unchanged.

- **`assert_in_section LABEL SECTION_MARKER PATTERN`** in
  `scripts/axl-common.sh` — section-aware assertion helper for
  nsh-driven QEMU tests. Convention: bracket each command's
  output with `echo "=== <SECTION> ==="`; `assert_in_section`
  slices the log between markers and greps just that slice, so
  an assertion can target a specific command's output rather
  than the whole serial log. Reads the log path from the global
  `$LOG` (or `$TEST_CLEAN_LOG` as a fallback for scripts already
  using that name). PASS/FAIL output shape matches the existing
  test runner.

- **`axl_stream_set_stdout_tee(extra)`** + **`axl_stream_set_stderr_tee(extra)`**
  — log-tee primitive. After the call, every byte written to
  `axl_stdout` (resp. `axl_stderr`) via `axl_print` / `axl_printf` /
  `axl_fprintf(axl_stdout, ...)` / `axl_write(axl_stdout, ...)` is
  also written to @p extra. NULL clears; multiple calls replace
  (no chain). The caller owns the tee stream and is responsible
  for closing it (typical pairing with `axl_atexit`). Tee write
  errors are swallowed — a broken log file must not break the
  console. Replaces the ~50-line `do_printf` + tee-callback +
  atexit-cleanup pattern downstream consumers wrote per tool that
  needed a `-o:<file>` log option.

- **`run-qemu.sh --qemu-arg STRING`** (repeatable) — passthrough
  for literal QEMU CLI tokens. Each `STRING` is shell-word-split
  and appended to the qemu command line in order. Lets test
  scripts add device emulation, debug knobs, or anything the
  script doesn't natively expose without forking it. Shell
  quoting is NOT honored — values with spaces aren't supported
  via this flag.

- **`AxlArgDesc.choices_case_insensitive`** — additive bool flag
  on `AXL_ARG_CHOICE` positionals/flags. When true, validation
  uses ASCII case-folded comparison (`axl_strcasecmp`) instead of
  byte-equal (`axl_strcmp`); the value reaching the handler still
  reflects the user's original casing. Lets consumers preserve
  user-facing tolerances like "DD_CFG / dd_cfg / DD_cfg all valid"
  on a typed positional. Default false preserves the byte-equal
  contract; field is appended at the end of `AxlArgDesc` so
  existing zero-initialized literals via designated initializers
  keep working unchanged. `--help` appends ` (case-insensitive)`
  to the `<a|b|c>` value hint when the flag is set so users know
  the relaxed match is in effect.

- **`run-qemu.sh --ipmi`** + **`--ipmi-extern SOCK`** + **`--ipmi-prop K=V`**
  — IPMI BMC simulator shortcuts. `--ipmi` adds an in-process
  `ipmi-bmc-sim` + `isa-ipmi-kcs` at canonical port 0xca2 (matches
  AxlIpmi's KCS default and `test/integration/test-ipmi-qemu.sh`'s
  wiring). `--ipmi-extern` switches to `ipmi-bmc-extern` over a
  Unix-domain socket the caller provides (lets consumers exercise
  full BMC behavior including OEM commands and Chassis Identify
  via OpenIPMI's `ipmi-sim` or pyghmi-bmcsim). `--ipmi-prop K=V`
  appends K=V to the `ipmi-bmc-sim` device line (mfg_id,
  product_id, fwrev1, fwrev2, device_id, guid, slave_addr).
  AArch64 emits a clear `WARN: --ipmi not supported on AARCH64
  (skipping)` and continues without IPMI wiring rather than
  failing.

- **`QEMU_DRYRUN=1`** env var on `run-qemu.sh` — prints the
  constructed qemu command (one token per `QEMU_DRYRUN: <token>`
  line) and exits 0 without launching qemu. Used by the new
  `test-run-qemu-flags.sh` scenarios; also useful for "what
  would run-qemu.sh do?" debugging.

### Tests

- **AxlMemPhys read/write round-trip across 8/16/32/64 widths.**
  New `test_mem_phys_round_trip` allocates a real identity-mapped
  phys page via `axl_alloc_pages`, then for each width writes a
  width-specific sentinel via `axl_mem_phys_writeN`, reads it
  back via `axl_mem_phys_readN`, and cross-checks via a direct
  `volatile uintN_t *` deref. Closes the gap in earlier coverage
  where every write helper and read{16,32,64} were untested.

### Test stats

2522 unit tests passing on both X64 and AARCH64 (was 2424 at
v0.11.0 cut; +98 across `axl_ipmi_chassis_identify`,
`axl_mem_phys_*` round-trip, the four PCI / nvstore / SMBIOS /
AxlArgs typed wrappers, the new stdout/stderr tee primitive,
the case-insensitive CHOICE flag, and the JEDEC vendor-code
regression pins shipped late in v0.11.0). Plus 15/15 in
`test-run-qemu-flags.sh` covering the new `--qemu-arg` /
`--ipmi` flags via `QEMU_DRYRUN`.

## 0.11.0 — 2026-05-02

USB tooling release. Adds a new top-level **AxlUsb** module (Phases
A-F: enumeration → vid/pid → class triplet → string descriptors →
JSON5 vendor/device sidecar → real hub-port topology) plus a
**`lsusb.efi`** Linux-style USB lister built on top of it. AxlSpd
gains a handle/singleton vendor-name API mirroring AxlPciIds, and
the JSON5 sidecar load lifecycle that AxlPciIds / AxlPciClassDb /
the inline JEDEC loader were each carrying separately is hoisted
into a single public **AxlSidecar** scaffold (`AxlSidecarStatus`
enum replaces the `0/-1/-2` magic numbers). All four shipped
sidecars (`pci-ids`, `pci-class`, `usb-ids`, `jedec`) now ride in
every release artifact, and the JSON5 converters that emit them are
installed alongside.

Headlines: AxlUsb cursor enumeration + per-interface granularity +
hub-port-aware tree walk; `lsusb.efi` with `-t` tree, `-v / -vv`
verbose, `-d V[:P]` filter, `-s BUS:DEV`, `-n` numeric;
AxlSidecar public scaffold; AxlSpd handle API + `axl_spd_vendor_name`
singleton (memspd migrated off its inline JEDEC loader);
image-path-anchored sidecar discovery so an absolute-path
`startup.nsh` invocation no longer needs `cd \`; atexit-driven
sidecar cleanup so consumers stop leaking on shutdown.

### Added

**Tools**
- `lsusb.efi` — Linux-style USB lister. Default short form +
  `-t` tree view (mirrors lspci's tree shape with hub-port chains)
  + `-v / -vv` per-interface detail + `-d V[:P]` filter +
  `-s BUS:DEV` filter + `-n` numeric mode. Vendor/device/interface-
  class names auto-loaded from companion `usb-ids.json5`;
  `--ids-file` / `--debug` overrides.

**Library — AxlUsb (new module)**
- Cursor-style enumeration: `axl_usb_next(prev)` walks
  `EFI_USB_IO_PROTOCOL` handles in (bus, device, interface) order.
  Bus / addr / interface ordinals synthesized from each handle's
  device path so they're stable across UEFI shell invocations.
- Descriptor reads: `axl_usb_get_vid_pid`, `axl_usb_get_class`
  (interface-class triplet base / sub / protocol; per-field NULL-
  optional), `axl_usb_get_string` (UTF-8 manufacturer / product /
  serial via UsbGetStringDescriptor + UCS-2 → UTF-8).
- `axl_usb_class_string` / `_fmt` mirrors the AxlPci class-string
  shape (FMT_FULL / FMT_SUBCLASS / FMT_BASE; omits unknown tiers
  rather than printing `<unknown>`; `Class XXXXXX` numeric
  fallback for wholly unknown classes).
- Hub-port topology walker: `axl_usb_tree_for_each(fn, ctx)`
  emits each device with depth = number-of-USB-nodes − 1; direct
  attachment to the root hub yields depth 0, one hub in between
  yields depth 1, etc. `AXL_USB_TREE_MAX_DEPTH = 8` cap is
  generous against the USB-spec real-world cap of 5 hubs.
- Handle API for the vendor/device-name database: `AxlUsbIds`
  opaque type + `axl_usb_ids_open` / `_open_from_buffer` /
  `_close` / `_vendor_name` / `_device_name` / `_format_name` /
  `_foreach_*`. Singleton wrapper: `axl_usb_ids_load(override)` /
  `_free` + `axl_usb_vendor_name` / `_device_name` /
  `axl_usb_format_name`. Authoritative-override semantics, atexit
  cleanup, schema-field validation — all mirroring AxlPciIds.
- Per-name length contracts: `AXL_USB_VENDOR_NAME_MAX = 128`,
  `AXL_USB_DEVICE_NAME_MAX = 192`, `AXL_USB_CLASS_NAME_MAX = 128`,
  `AXL_USB_NAME_COMPOSED_MAX = 384`, `AXL_USB_STRING_MAX = 384`
  (worst-case BMP UTF-8 expansion + NUL).

**Library — AxlSidecar (new public scaffold)**
- Public `AxlSidecarStatus` enum: `AXL_SIDECAR_OK` /
  `_FILE_MISSING` / `_PARSE_ERROR` replaces the `0/-1/-2` magic
  numbers across every sidecar API. Numeric values unchanged so
  the ABI is preserved.
- `axl_sidecar_open_file` / `_open_buffer` / `_check_schema`
  package the JSON5 load + REQUIRED-schema-field validation that
  AxlPciIds / AxlPciClassDb / AxlSpdIds / AxlUsbIds all share.
  Diagnostics now uniformly list accepted schema versions when
  rejecting an unknown one.

**Library — AxlSpd (handle + singleton vendor-name API)**
- New: `AxlSpdIds` opaque type + `axl_spd_ids_open` /
  `_open_from_buffer` / `_close` / `_vendor_name` / `_format_name`
  / `_foreach_vendor`. Singleton: `axl_spd_ids_load` / `_free` +
  `axl_spd_vendor_name` / `axl_spd_format_name`. Mirrors AxlPciIds
  shape exactly.
- Reverses the v0.7.0 "library deliberately does not embed a
  vendor-name table" stance — every consumer was reinventing the
  same JEDEC table inline. JSON5 sidecar at
  `share/jedec.json5` is the curated source.
- `tools/memspd.c` migrated: g_jedec hash table + try_load_jedec
  + jedec_lookup → `axl_spd_ids_load` + `axl_spd_vendor_name`.
  ~70 lines of duplicated loader removed; `--jedec-file` flag
  flows through to the override path.

**Library — Image-path discovery**
- `axl_app_image_path()` returns the UTF-8 path UEFI itself used
  to locate the binary (decoded from
  `EFI_LOADED_IMAGE_PROTOCOL.FilePath` + `DeviceHandle`'s shell
  mapping). Volume-prefixed (`FS0:\app.efi` rather than
  `\app.efi`) so dirname-based companion-file resolution works
  regardless of the current shell directory.
- `axl_resolve_data_file` prefers the image-path anchor over
  `argv[0]` (which can be a basename when the shell normalizes).
  Sidecars resolve correctly when `startup.nsh` runs the binary
  by full or basename without `cd \` first.

**Sidecars + host scripts**
- `share/usb-ids.json5` — curated USB vendor/device starter set
  (QEMU usb-mouse, common server NICs / mass-storage / HID).
  Hierarchical schema 1 (devices nest under vendor).
- `scripts/usb-ids-to-json5.py` — bulk-converts canonical
  linux-usb `usb.ids` to the JSON5 schema. `--vendors-only`
  filter, `--self-test` that pins a known parser-misattribution
  edge case (column-0 `AT` / `HID` / etc. sections after `C XX`
  classes).
- `scripts/_ids_parser.py` — the line-level tab-indented hierarchy
  parser shared by `pci-ids-to-json5.py` and `usb-ids-to-json5.py`.
  Exposes `parse_ids(text, *, has_subsystems, allowed_vendors)` so
  any future consumer of the same file family (e.g. `oui.txt`)
  can plug in.
- `src/usb/CONSUMERS.md` — one-page integration playbook
  (lifecycle, what happens when the USB stack or DB is absent,
  per-device vs per-interface walks with three patterns spelled
  out, layered DB priority, thread-safety contract, sidecar
  shipping locations).

**Distribution**
- `.deb` / `.rpm` install all four sidecars to
  `/usr/share/axl/{pci-ids,pci-class,usb-ids,jedec}.json5`
  (was: only `pci-ids` / `pci-class`).
- The same packages install the JSON5 converter scripts to
  `/usr/share/axl/scripts/` (`pci-ids-to-json5.py`,
  `usb-ids-to-json5.py`, `_ids_parser.py`). End users no longer
  need a clone of the SDK source to convert canonical
  `pci.ids` / `usb.ids` to the JSON5 format.
- `axl-sdk-tools-<arch>.tar.gz` UEFI tarball stages all four
  sidecars next to the `.efi` binaries so AxlPciIds / AxlUsbIds /
  AxlSpdIds find their data via companion-path autodiscovery on
  a USB stick boot.
- `tools-tarball/README.txt` enumerates 14 tools (was: stale
  manual list missing `lsusb`, `lspci`, `memspd`, `cat`).

**Test infrastructure**
- QEMU runner now wires `qemu-xhci` + `usb-mouse` (port 1) +
  `usb-hub` (port 2) + `usb-tablet` (behind hub at port 2.1) so
  `axl_usb_*` / `lsusb -t` exercise a real multi-tier topology
  in CI on both arches. SKIP balancers retained for hardware
  paths the runner can't synthesize.
- `scripts/run-qemu.sh --bridges` mirrors the runner's USB
  topology for interactive smoke-tests.
- `scripts/run-qemu.sh` auto-stages `share/usb-ids.json5` and
  `share/jedec.json5` next to the EFI on the disk image.

### Changed

- `axl_pci_class_load` and the new sidecar loaders all REQUIRE a
  top-level `schema: N` field (validated through
  `axl_sidecar_check_schema`). Defaulting either way silently
  misparses files of the wrong version. Shipped fixtures already
  declare it.
- `axl_pci_class_string_fmt` and the new `axl_usb_class_string_fmt`
  share an internal output-shape resolver
  (`axl_class_string_fmt_resolve`) — same FMT_FULL / FMT_SUBCLASS /
  FMT_BASE rules for both APIs.
- `axl_path_join` now picks the separator (`/` or `\\`) from the
  anchor's existing style: an anchor containing `\\` or `:` gets
  backslash; otherwise forward-slash. Mixed-separator outputs
  (e.g. `fs0:\\dir/file`) were silently rejected by the UEFI
  shell.
- `axl_pci_ids_load` and `axl_pci_class_load` register an
  `axl_atexit` trampoline on first successful load. Consumers
  that load once and exit without explicit `_free` no longer leak
  the parsed hash tables. Calling `_free` explicitly still works
  (it unregisters the trampoline). New `axl_spd_ids_load` and
  `axl_usb_ids_load` use the same scaffold.
- `share/pci-class.json5` ships an empty `classes[]` block (the
  v0.10.0 demo `[overlay]` marker on Host bridge moved to a test-
  only fixture). Production output stays name-only.
- Public API return types: every `axl_*_ids_open` /
  `_open_from_buffer` / `_load` and `axl_pci_class_*` variant now
  returns `AxlSidecarStatus` instead of `int`. Numeric values
  unchanged (0/-1/-2) so legacy `if (rc != 0)` callers keep
  working at the ABI level. New code uses named constants.

### Fixed

- **`share/jedec.json5`** — three vendor codes had wrong bytes:
  Nanya (0x830B → 0x030B) and Crucial (0x859B → 0x059B) had the
  parity bit wrongly OR'd into the bank byte (the bank field is a
  raw JEP-106 continuation count, no parity); Patriot (0x051D →
  0x059D) had the id byte missing its odd-parity MSB (real Patriot
  DIMMs report 0x9D on the wire). All three would have missed
  every lookup against real hardware. The other 12 entries had
  bank indices and id bytes that happened to satisfy parity, so
  the bug was invisible by coincidence.
- **`tools/lsusb.c` / `tools/lspci.c`** — `expand_count_flags`
  (the `-vv` → `--vv` pre-expand) called `axl_malloc` without
  checking for NULL; on OOM the loop NULL-derefed `argv[i]`. Fix:
  on alloc failure, return the caller's `argv` unchanged with no
  expansion; main detects pointer equality and skips the free.
- **`AXL_USB_STRING_MAX`** bumped 256 → 384. USB string
  descriptors cap at 254 bytes of UCS-2 = 127 BMP code points; a
  code point in U+0800..U+FFFF expands to 3 UTF-8 bytes, so the
  worst-case payload is 127 × 3 + NUL = 382. The 256-byte cap
  silently truncated. The header comment also previously claimed
  supplementary-plane support, which `axl_ucs2_to_utf8_buf`
  doesn't implement (it would emit two CESU-8 sequences for a
  surrogate pair); corrected to "BMP only — surrogate pairs not
  decoded."
- **`axl_usb_tree_for_each`** dropped an unreachable
  `n_ports == 0` branch. `slice_device_path` rejects paths
  without a USB node and `extract_port_chain` always writes the
  leaf, so `n_ports >= 1` is guaranteed at walk time.
- **PCI cap-walk on aa64** — VID precheck at walk entry +
  monotonic-progress guard. Pre-fix, an unprogrammed function on
  AArch64 could send `axl_pci_cap_next` into an infinite loop
  (caught via a downstream consumer's session); post-fix, walks
  terminate cleanly even on devices that report `0xFFFF` for
  Vendor ID.
- **Memory leaks at shutdown** — singleton sidecar loaders no
  longer require explicit `_free` for leak-free shutdown (the
  atexit trampoline handles it). Heap entries flagged by
  `AXL_MEM_DEBUG` are gone post-load + exit.
- **Image-path-anchored sidecar discovery** — `startup.nsh` that
  ran `fs0:\app.efi` previously required `cd \\` for sidecar
  autodiscovery to work. `axl_app_image_path` + `axl_path_join`'s
  consistent-separator behavior fix this.
- **`axl_pci_class_string`** no longer emits `<unknown>` for
  tiers with no defined name — those tiers are omitted entirely
  (matches Linux lspci posture). Wholly unknown classes fall back
  to `Class XXXXXX` numeric form.

### Test stats

2424 unit tests passing on both X64 and AARCH64 (was 2316 at v0.10.0
cut; +108 across AxlUsb Phases A-F, AxlSidecar, AxlSpdIds, image-path,
atexit cleanup, and the new vendor-code regression pins).

## 0.10.0 — 2026-05-02

PCI tooling release: a Linux-style **`lspci.efi`** built on a fully
fleshed-out PCI topology + name-decoding API. Vendor / device /
subsystem / class names load opportunistically from JSON5 sidecars
(`pci-ids.json5`, `pci-class.json5`) so new entries land via a
`git pull` of the sidecar rather than rebuilding every consumer
binary. Both sidecars now ship in every release artifact.

Headlines: `axl_pci_tree_for_each` for depth-first PCI topology
walks (used by `lspci -t`), a handle-based name database with
multi-handle overlay support, a documented load-failure split
(`-1` missing vs `-2` parse error), per-name length contracts, a
hierarchical schema 2 layout for hand-maintained `pci-ids.json5`
files at scale, and a fix for an aa64 cap-walk infinite-loop that
surfaced in a downstream consumer.

### Added

**Tools**
- `lspci.efi` — Linux-style PCI lister. Default short form +
  `-t` SoftBMC-style tree view + `-v / -vv / -vvv` detail levels
  (caps, ext caps, subsystem) + `-x / -xx / -xxx` hex dumps
  (64 B / 256 B / 4 KiB ECAM) + `-s BDF` filter + `-d V[:D]`
  filter + `-n` numeric mode + `-D` always-show-domain. JSON5
  sidecars auto-loaded from companion path; `--ids-file` /
  `--debug` overrides.

**Library — PCI topology**
- `AxlPciBridge` + `axl_pci_bridge_info(addr, *out)` — read the
  PCI-PCI bridge bus-number tuple (primary/secondary/subordinate)
  with header-type validation.
- `axl_pci_tree_for_each(fn, ctx)` — depth-first per-segment
  topology walker with cycle detection (per-segment visited-bus
  bitmap) and recursion cap (`AXL_PCI_TREE_MAX_DEPTH = 16`).
- `axl_pci_cap_id_str` / `axl_pci_ext_cap_id_str` — cap-ID name
  lookup (legacy + PCIe extended).

**Library — Name databases**
- Handle API: `AxlPciIds` opaque type + `axl_pci_ids_open` /
  `_open_from_buffer` / `_close`.
- Per-tier handle lookups: `axl_pci_ids_vendor_name` /
  `_device_name` / `_subsys_name`.
- Composed-name helper: `axl_pci_ids_format_name(handle, vid,
  did, buf, buflen)` (handle) + singleton wrapper
  `axl_pci_format_name(vid, did, buf, buflen)`. Documented
  fallback chain so every consumer renders the same string for
  the same `(vid, did)` pair.
- Iter API: `axl_pci_ids_foreach_vendor` / `_device` / `_subsys`
  with non-zero-return early-stop semantics.
- Singleton API: `axl_pci_ids_load(override_path)` with
  authoritative explicit-path semantics; `axl_pci_ids_free`;
  `axl_pci_vendor_name` / `_device_name` / `_subsys_name`.
- Load failure split: `axl_pci_ids_load` / `_open` return
  `-1` for missing file, `-2` for parse error. Lets tools log
  deployment problems silently and authoring problems loudly.
- Per-name length contracts (compile-time stack-buffer sizing):
  `AXL_PCI_VENDOR_NAME_MAX = 128`, `AXL_PCI_DEVICE_NAME_MAX = 192`,
  `AXL_PCI_SUBSYS_NAME_MAX = 192`, `AXL_PCI_CLASS_NAME_MAX = 128`,
  `AXL_PCI_NAME_COMPOSED_MAX = 384`.

**Library — Class-name overlay**
- `AxlPciClassDb` opaque type + `axl_pci_class_open` /
  `_open_from_buffer` / `_close` + per-tier handle lookups.
- Singleton: `axl_pci_class_load` / `_free`.
  `axl_pci_class_string` and `_fmt` automatically consult the
  loaded overlay before the compiled-in tables.
- Output-shape selector: `AxlPciClassFmt` enum
  (`FULL` / `SUBCLASS` / `BASE`) + `axl_pci_class_string_fmt`.

**Sidecars + host scripts**
- `share/pci-ids.json5` — curated vendor/device/subsystem starter
  set (QEMU + common server NICs / NVMe / GPUs). Schema 2
  hierarchical layout (devices nest under vendor, subsystems
  nest under device).
- `share/pci-class.json5` — class triplet name overlay starter.
- `scripts/pci-ids-to-json5.py` — bulk-converts canonical pci.ids
  to the JSON5 schemas. Schema 2 default; `--schema 1` for the
  legacy flat layout; `--vendors-only` filter; `--emit-class FILE`
  also writes the class overlay; `--self-test` exercises the
  parser/emitters against an embedded fixture.
- `src/pci/CONSUMERS.md` — one-page integration playbook
  (lifecycle, return codes, DB-absent behavior, output
  convention, layered DB priority chain, thread-safety contract,
  bulk-population recipe).

**Test infrastructure**
- PCI bridge tree (one PCIe root port + virtio-rng-pci) injected
  into the QEMU integration runner so topology-walking code is
  exercised in CI.
- `scripts/run-qemu.sh --bridges` mirrors the runner topology
  for interactive smoke-tests.
- `scripts/run-qemu.sh` auto-stages `share/pci-ids.json5` and
  `share/pci-class.json5` next to the EFI on the disk image.

### Changed

- `axl_pci_class_string` no longer emits `<unknown>` for tiers
  with no defined name — those tiers are omitted entirely
  (matches Linux lspci posture). Wholly unknown classes fall
  back to `Class XXXXXX` numeric form.
- `axl_pci_ids_load(override_path)` is now AUTHORITATIVE for
  explicit overrides — non-NULL `override_path` does not fall
  back to companion/cwd discovery (was: fallback chain). NULL
  still autodiscovers. Old behavior silently masked typos by
  loading whichever file existed; new behavior surfaces them
  cleanly with `-1`. Same change applied to `axl_pci_class_load`.
- JSON5 sidecars now ship in every release artifact:
  `.deb` / `.rpm` install to `/usr/share/axl/{pci-ids,pci-class}.json5`;
  the `axl-sdk-tools-<arch>.tar.gz` tools tarball stages them
  next to the .efi binaries (UEFI auto-discovery picks them up).
- The pci-ids JSON5 `schema` field is now REQUIRED. Defaulting
  to either version would silently misparse files of the other
  version (a v2 file forgetting the declaration would parse as
  v1 with every nested device dropped).

### Fixed

- `axl_pci_cap_next` / `axl_pci_ext_cap_next` no longer
  infinite-loop on absent BDFs. ECAM all-1s reads on aa64 QEMU
  `virt` machine at `0:1f.0` fooled the iterator into a self-loop
  at offset `0xFC`. Fix: vendor-ID precheck at walk entry +
  monotonic forward-progress guard. Surfaced via downstream
  consumer running on aa64 hardware/emulation.

## 0.9.0 — 2026-05-01

Substantial release covering shell-pipe support, per-stream encoding,
a chunk-buffer line iterator, ASCII ctype helpers, device-path
iteration, BMH substring search, several extracted patterns, and
the headline restructure: the umbrella **AxlIO** module split into
**AxlStream** (byte-stream abstraction, the `<stdio.h>` analog) and
**AxlFs** (path-based filesystem operations, the `<sys/stat.h>` +
`<dirent.h>` analog), with a cleaner one-way dependency direction.
The `axl_io_port_*` x86 PIO module renamed to `axl_port_*` to
resolve the namespace overlap.

### Breaking

Consumers that include the umbrella `<axl.h>` need no header edits.
Direct includes and a few public renames:

- `<axl/axl-io.h>` → `<axl/axl-stream.h>` (and/or `<axl/axl-fs.h>`)
- `<axl/axl-io-port.h>` → `<axl/axl-port.h>`
- `axl_io_init()` → `axl_stream_init()` (called automatically by
  `axl_runtime_init` — most callers don't invoke it directly).
- **PCI**: `class24` field renamed to `class_code` across the
  `AxlPciInfo` API and helpers — the field is the standard
  3-byte (Class/Subclass/ProgIF) encoding from PCI config space,
  not specifically a 24-bit fragment of byte 0x18. Consumers
  accessing the field by name need to update.

### Added

- **Shell-pipe stdin/stdout** (`axl_stdin`, `axl_stdout_raw`):
  raw-bytes stdin backed by `EFI_SHELL_PARAMETERS_PROTOCOL.StdIn`
  and a binary-clean stdout-raw companion that bypasses the
  UTF-8→UCS-2 console conversion. Tools can now sit in a pipeline
  without mangling bytes.
- **Per-stream encoding** (`axl_stream_set_encoding` /
  `axl_stream_get_encoding`, `AxlEncoding`): configure a stream
  with its wire-side encoding (UCS-2 LE / UCS-2 BE / ASCII /
  UTF-8 default), and `axl_read`/`axl_write` transparently
  transcode. Permissive — bad input never errors. Default UTF-8
  is passthrough so existing streams are unaffected.
- **POSIX-shape stream conveniences**: `axl_fgets`,
  `axl_vfprintf`, `axl_ferror`, `axl_clearerr`, plus the bounded
  `axl_readline_max(stream, max_bytes)` to cap heap on no-newline
  inputs.
- **`axl_text_stream_wrap` headerless UCS-2 sniff**: in addition
  to BOM detection, the wrapper now content-sniffs UCS-2 LE/BE
  for files that lack a BOM (UEFI shell `cmd > out.txt` shape).
- **`AxlLineReader` + `axl_walk_lines`**: chunk-buffer line
  iteration with caller-supplied working buffer. Constant memory
  regardless of input size; lines longer than the buffer fire a
  truncated callback and the rest of the line is drained so line
  counting stays correct. `axl_walk_lines` is a callback wrapper
  for callers that prefer dispatch over iterator-style loops.
- **ASCII ctype helpers** (`axl_isdigit`, `axl_isxdigit`,
  `axl_isalpha`, `axl_isalnum`, `axl_isspace`, `axl_tolower`,
  `axl_toupper`) plus **`axl_hex_nibble`** and **`axl_strnlen`**.
  Closes a dogfood gap — 14 hand-rolled call sites swept.
- **`axl_strcasestr_len`** — length-bounded case-insensitive
  substring search. Mirror of `axl_strstr_len`. Lets callers with
  non-NUL-terminated slices (`AxlLineReader` line bodies, network
  buffers, etc.) avoid the copy-to-stack-buffer dance.
- **Device-path iteration** (`axl_device_path_for_each`,
  `axl_device_path_find`, `axl_device_path_size`): bounded-step
  walker for `EFI_DEVICE_PATH_PROTOCOL` with one safety floor
  (64 nodes) shared across all callers.
- **`AxlVolume.device_path`**: the volume descriptor now carries
  the firmware-owned DP pointer so callers don't need to look it
  up per-iteration via `axl_handle_get_service`.
- **`axl_dir_walk`**: recursive callback-style directory walker
  with POSIX `find -maxdepth` semantics. Replaces five hand-rolled
  walks (find, grep, driver, io-demo, etc.).
- **`axl_smbios_format_uuid`**: SMBIOS §7.2.1 mixed-endian UUID
  formatter — also fixes a bug in `tools/dmidecode` where UUIDs
  were emitted byte-raw and didn't match Linux dmidecode output.
- **`axl_resolve_data_file`**: sidecar-data lookup convenience
  (override → companion → cwd) for tools that ship optional JSON.
- **`tools/cat`**: new tool, file/stdin display with `-n -s -A
  -E -T --raw -e ENC`. First in-tree consumer of
  `axl_stream_set_encoding`. The `-e` flag forces a wire encoding
  (utf8/ucs2le/ucs2be/ascii); default BOM-probes via
  `axl_text_stream_wrap`.

### Changed

- **AxlIO → AxlStream + AxlFs split.** Public header `axl-io.h`
  replaced by `axl-stream.h` + `axl-fs.h`; source dir `src/io/`
  by `src/stream/` + `src/fs/`. Mirrors POSIX `<stdio.h>` vs
  `<sys/stat.h>` + `<dirent.h>`. One-way dependency: AxlFs
  depends on AxlStream; AxlStream is independent.
- **`axl_io_port_*` → `axl_port_*`** (x86 PIO). Header
  `axl-io-port.h` → `axl-port.h`. Resolves the "io" namespace
  overlap.
- **`tools/grep` rewrite**: streams its input via `axl_walk_lines`
  + a 64 KiB working buffer instead of slurping the whole file
  with a 1024-byte fixed line buffer and a 16 MiB size cap.
  Single code path for both file and stdin (Linux-grep parity).
  Memory bounded by the working buffer regardless of file size
  or line shape.
- **`axl_strstr_len` / `axl_strcasestr` switch to Boyer-Moore-
  Horspool** for needles ≥ 4 bytes — sub-linear average; what
  glibc `memmem` / musl twoway-fallback / BSD libc all use.
  Below the threshold, naive scan still applies. Speeds up grep,
  HTTP header parsing, JSON token boundary lookups, log
  filtering, and SMBIOS string searches transparently.
- **Build system: `-std=gnu2x`** (was implicit gnu17). The
  pre-standard alias for C23 — accepted by gcc 13/14 and forward.
  Codebase consumes the C23 features that matter
  (`[[nodiscard]]`, `[[noreturn]]`, the `static_assert` keyword)
  without forcing a toolchain bump. `AXL_WARN_UNUSED` and
  `AXL_NORETURN` macros now expand to those attributes.
- **Build system: ramdisk blob via `.incbin`** instead of
  xxd-generated headers. mkrd's embedded `RamDiskDxe.efi` is now
  emitted by `tools/mkrd-blob.S`'s `.incbin` directive — no more
  multi-MB C array literals to parse on every mkrd build.

### Fixed

- `tools/dmidecode` UUID output now matches Linux `dmidecode` and
  Windows `wmic` (was emitting raw bytes, missing the SMBIOS
  §7.2.1 mixed-endian Data1/2/3 swap).
- `axl_handle_get_service` defensively NULLs `*interface` on
  every error path. UEFI HandleProtocol doesn't guarantee
  preservation on failure, and callers like `AxlVolume.device_path`
  now gate on NULL — a stale pointer would have been a footgun.
- `axl_dir_walk` semantics aligned with POSIX `find -maxdepth`
  (was off by one).
- `axl_walk_lines` and `AxlLineReader` correctly drain the rest
  of an over-cap line from the stream so line counting stays
  meaningful.
- `axl_text_stream_wrap` rejects write-only sources at
  construction (was a NULL-deref on the eager BOM probe).
- `axl_stream_set_encoding` and `axl_fseek` reset transcode
  buffers — partial sequences from a prior encoding/position
  no longer splice onto the new byte stream.

### Internal

- `axl-stream-internal.h` shrunk to just the `struct AxlStream`
  body + `axl_stream_new()` — the previous `*_internal`
  trampolines (`axl_fopen_internal`, `axl_bufopen_internal`,
  `axl_file_get_contents_internal`, etc.) were collapsed; the
  public names are the implementations directly.
- 5 patterns extracted from cross-file duplication:
  `axl_smbios_format_uuid`, `axl_device_path_*`,
  `AxlVolume.device_path`, `axl_dir_walk`,
  `axl_resolve_data_file`. mkrd's three near-identical
  iteration loops shed ~30 lines each.

## 0.8.1 — 2026-05-01

Backward-compatible polish on top of v0.8.0's AxlArgsNode unification:
branch nodes can now carry a default handler (the `do bios` →
"print summary" pattern), AXL_ARG_S64 honors min/max bounds, two
new generic PCI helpers, and follow-up fixes from the post-v0.8.0
review.

### Added

- **Branch nodes with a default handler.** A node can now set BOTH
  `.verbs` AND `.handler`; the handler runs only when no sub-verb
  is supplied. Useful for the established CLI pattern where a
  category like `do bios` has subverbs (info, test, pci) but also
  prints a default summary when invoked alone. Dispatch is
  unambiguous: matched verb → recurse, unmatched non-flag → error
  ("unknown verb"; the handler is not a catch-all), no non-flag
  args → handler with parsed branch flags. `--help` still wins
  at every level. Help output annotates the verb whose handler
  matches the default with `(default)` so users see which sub-verb
  the no-arg form is equivalent to.
- **`axl_pci_dump(addr, buf, bytes, *out_read)`** — single-call
  PCI config-space dump. Reads up to 4096 bytes (PCIe ECAM cap)
  in 32-bit chunks; folds endian-pack, absent-detection (VID ==
  0xFFFF at offset 0), and ECAM cap into one call. Replaces the
  per-tool hand-rolled `for (reg = 0; reg + 4 <= bytes; reg += 4)
  read32; pack into buf` loop.
- **`axl_pci_class_string(class24, buf, buflen)`** — decode the
  24-bit PCI class code to a human string per the PCI Code and
  ID Assignment Spec. Output shape: `"<base> / <sub> / <prog>"`
  (e.g. `"Serial bus controller / USB / xHCI"`). ~140 LOC of
  static lookup tables; vendor/device-name lookup intentionally
  out of scope (pci.ids is too large for AXL).
- **`AXL_ARG_S64` min/max enforcement.** Pre-existing v0.7.x gap
  closed: U8/U16/U32/U64 enforced bounds but S64 silently
  accepted any in-type value. Same independent-bound check (each
  0 = no bound) with int64 cast — for negative lower bounds the
  descriptor sets `.min = (uint64_t)(int64_t)-N`, two's-complement
  round-tripped via the cast. Documented in `AxlArgDesc`.

### Changed

- **Documented vendor-naming policy** in `docs/AXL-Coding-Style.md`.
  AXL is hardware-vendor-agnostic at its public API surface (no
  `axl_dell_*` function names), but vendor-named files
  (`axl-ipmi-dell.c`) and vendor-named enum values
  (`AXL_IPMI_TRANSPORT_DELL`) / probe-struct fields are explicitly
  allowed where they describe vendor-specific external state.
  Codifies existing convention; no code changes.

### Fixed

- **Two nested-args tests no longer pass trivially.** Post-v0.8.0
  review found `test_args_nested_unknown_verb_at_branch` and
  `test_args_nested_branch_help_lists_subverbs` only asserted
  `rc + handler-not-called`; nothing verified the breadcrumb
  appeared in the error message or that help listed the right
  subverbs. Both now swap `axl_stdout` for an `axl_bufopen()`
  in-memory stream during the test and assert on captured bytes.
- **Whitespace alignment in 11 tools.** The earlier
  `.global_flags` → `.flags` sed left a 10-space indent that
  diverged from the 8-space sibling alignment. Tightened.

### Compatibility

Backward-compatible with v0.8.0:

- Branches without a default handler keep the v0.8.0 "show help
  on no-verb" behavior (regression-tested).
- Consumers that previously got the leaf+branch config error
  now silently work — additive, not breaking. Note: a consumer
  who *relied* on that error to catch an accidental
  handler-pasted-onto-branch programming mistake loses that
  signal; if you depend on validation-as-lint, audit branch
  nodes after upgrade.

## 0.8.0 — 2026-05-01

Source-incompatible AxlArgs unification: the dual `AxlArgsApp` /
`AxlVerb` types collapse into one naturally-recursive `AxlArgsNode`
that describes the program root, every inner branch ("category"),
and every leaf verb. Surfaced by a downstream consumer migrating
off the deprecated `axl_subcommand_dispatch` and discovering the
single-level constraint that forced consumers to either flatten
unhelpfully or hand-roll the deprecated dispatch pattern.

Also: `k`-prefix removed from every static-const-table identifier
across the codebase (33 names: `kVerbs`/`kFlags`/`kPositionals`/etc.
→ `verbs`/`flags`/`positionals`/etc.) to match the documented
naming convention.

### Breaking

- **`AxlArgsApp` removed; `AxlVerb` removed.** Both replaced by a
  single recursive `AxlArgsNode`:

  ```c
  struct AxlArgsNode {
      const char           *name;
      const char           *help;
      const AxlArgDesc     *flags;         // per-node, was global_flags at root
      const AxlArgDesc     *positionals;   // leaf only
      const AxlArgsNode    *verbs;         // branch only
      AxlVerbHandler        handler;       // leaf only — mutually exclusive with verbs
      AxlPreRunFunc         pre_run;
      void                 *user_data;
  };
  ```

  Mechanical migration: rename `AxlArgsApp` → `AxlArgsNode`,
  `AxlVerb` → `AxlArgsNode`, `global_flags` → `flags`. Existing
  single-level apps work unchanged after the rename.

- **`AxlArgsApp.usage` field removed.** Was unused by any in-tree
  consumer.

- **k-prefix dropped from static const tables.** Any consumer
  referencing in-tree symbols by name (none expected) needs
  `kFoo` → `foo`. Internal-only convention change otherwise.

### Added

- **Nested verb trees in AxlArgs.** A node is leaf-XOR-branch:
  leaves set `handler` + optional `positionals`; branches set
  `verbs` (NULL-terminated array of child nodes). Branch verbs
  recurse via the framework — consumers never call `axl_args_run`
  themselves at non-top level.
- **Parent-flag visibility.** Flags declared on a parent node are
  visible to descendant handlers via the same `axl_args_get_*`
  accessors (which now walk the parent chain on miss). A
  `--verbose` declared on the root is readable from a leaf two
  levels deep without re-declaration. Same pattern for
  `axl_args_user_data`: descendants inherit the nearest non-NULL
  parent value.
- **Breadcrumb error attribution.** Errors are prefixed with the
  full path: `do bios test: missing required <slot>` rather than
  `do: missing required <slot>`. Helps users isolate which level
  rejected their input.
- **`pre_run` per node, runs top-down.** Parent's `pre_run` fires
  before recursion into the child or before the leaf handler, so
  shared resources (config files, opened sessions) can be set up
  at any level and inherited by descendants.

### Changed

- **Documented `snake_case` for static const tables** in
  `docs/AXL-Coding-Style.md` (no `k`-prefix). Existing tables
  renamed to match — `tools/*.c` (11 tools), `src/ipmi/axl-ipmi.c`
  (vendor GUID tables), `test/data/spd-*.h` (auto-generated by
  `gen-spd.py` — also updated), and the `test/unit/axl-test-*.c`
  test files.
- **`docs/ROADMAP.md` build-system entry** rewritten with the
  v0.8.0 build incident (`ar rcs` + GNU make `-MD` not catching
  cross-archive deps after a public-header struct restructure)
  as the concrete trigger to migrate to meson+ninja or
  cmake+ninja. Stated preference: meson.

## 0.7.2 — 2026-05-01

JSON5 reader and writer support; PCI helper expansion driven by a
downstream-consumer cat-3 PCI subcommand family; nvstore/IPMI
quality-of-life fixes from real-hardware bring-up.

### Added

- **JSON5 reader** — opt-in via `AXL_JSON_PARSER_JSON5` flag on the
  new `axl_json_parse_flags` / `axl_json_load_file_flags`. Accepts
  the json5.org grammar superset: `//` and block comments, trailing
  commas, single-quoted strings, unquoted (identifier-name) object
  keys, hex number literals (`0x...`) and `+`/`-` number prefix,
  extended string escapes (`\'`, `\v`, `\0`, `\x##`, line
  continuations). Strict-JSON consumers (`axl_json_parse`) stay on
  jsmn unchanged. Hand-rolled, no new vendored dependencies. Token
  layout matches `jsmntok_t`, so the existing accessors
  (`axl_json_get_string`, `axl_json_array_begin/next`, ...) work
  without modification.
- **JSON5 writer** — `AXL_JSON_WRITER_TRAILING_COMMAS` flag and a new
  `axl_json_comment(w, text)` call. Pretty mode emits comments on
  their own line at the current indent; compact mode emits inline
  block comments with embedded close-comment sequences split for
  safety. Comments don't disturb the writer's container state.
  Unquoted-key emission deliberately not supported (escape-correctness
  footgun, no consumer benefit).
- **`axl_pci_addr_parse` / `axl_pci_addr_format`** — parse and format
  the canonical lower-hex `SSSS:BB:DD.F` form. Both 3-component
  (`bus:dev.func`, segment defaults to 0) and 4-component
  (`seg:bus:dev.func`) variants accepted; range-checked at parse
  time. Symmetric round-trip.
- **`axl_pci_get_vid_did` / `axl_pci_get_class24`** — boilerplate-
  killer wrappers over the standard PCI header offsets. `vid_did`
  folds the `vid == 0xFFFF` "function absent" sentinel into the
  return code. `class24` folds offsets 0x09/0x0A/0x0B into the
  canonical `(base << 16) | (sub << 8) | prog_if` form consumed by
  `axl_pci_find_by_class`.
- **`axl_pci_vpd_iter`** — full-walk callback complement to the
  existing `axl_pci_vpd_read` (which only fetches a single keyword).
  Visits both Read-Only and Read-Write resource sections; vendor-
  specific `V0..V9` and `Y0..Y9` keywords reach the callback
  alongside the standard set. Internal walker shared with
  `vpd_read` — one cap-list lookup, one tag walk, no duplicated
  logic.
- **`AxlIpmiDeviceId.firmware_minor_decoded`** — BCD-decoded
  companion to the existing raw `firmware_minor` byte. Both stay
  populated; consumers that care about BCD validity can compare
  decoded vs raw.

### Changed

- **AxlSubcommand deprecated.** The framework was superseded by
  AxlArgs in v0.7.0; deprecation warnings ride v0.7.2. Removal in
  a later release once the last out-of-tree consumer migrates.
- **`share/jedec.json` → `share/jedec.json5`.** The file uses the
  JSON5 grammar (real hex numbers `0x002C` instead of hex-encoded
  strings, unquoted keys, single-quoted names, `//` header comment
  block in place of the bogus `_comment` string field). Renamed
  so VS Code's strict-JSON validator stops flagging every JSON5
  feature; `tools/memspd.c`'s auto-discovery default updated.

### Fixed

- **`axl_nvstore_get` / `axl_nvstore_delete` log noise.**
  `EFI_BUFFER_TOO_SMALL` (canonical probe-then-grow size query) and
  `EFI_NOT_FOUND` (key-existence probe) on `get`, plus
  `EFI_NOT_FOUND` (idempotent delete) on `delete`, demoted from
  warning to debug. Both are normal control flow for callers and
  were producing visible WARN noise during `do boot show` on Dell
  hardware.
- **6-second hang on phantom KCS interface.** `axl_ipmi_kcs_open`
  now rejects a status-byte read of `0xFF` as a floating-bus /
  phantom KCS. Previously, SMBIOS Type 38 advertising a KCS that
  no real BMC answered caused the first `axl_ipmi_get_device_id`
  to spin for the full `KCS_POLL_TIMEOUT_US` (~5 s) inside
  `kcs_wait_ibf_clear` — a 6 s hang on every misadvertised
  interface. `axl_ipmi_session_new` doc updated to set the new
  "fast NULL on phantom transport" expectation.

## 0.7.1 — 2026-05-01

CI-only patch — released v0.7.0 artifacts are unaffected.

### Fixed

- **`test_rng` SKIP-path balancer count off by one.** When OVMF
  doesn't publish `EFI_RNG_PROTOCOL`, `test_rng` takes the SKIP
  path and emits balancer `test_check(true)` calls instead of
  exercising the protocol. The populated path emits 4 conditional
  checks (bytes succeeds, second fill, distinct, non-zero); the
  SKIP path was emitting only 3, leaving the count short by one
  vs the populated count. Surfaced as the v0.7.0 CI ratchet
  failure: local OVMF publishes EFI_RNG_PROTOCOL (full path,
  1905 tests) but the GitHub Actions runner's OVMF doesn't (SKIP
  path, 1904 tests). Adds the missing fourth balancer so total
  stays 1905 regardless of environment. Pre-existing class of
  bug per the cross-arch parity convention.

## 0.7.0 — 2026-05-01

Phase B3 (Platform Access) lands in full — AxlAcpi, AxlBoot, AxlPci,
AxlImage, AxlMemPhys, AxlWatchdog, AxlRng, and AxlSpd. Tools layer
gets a new declarative CLI parser (AxlArgs) and five reusable
helpers; all 11 in-tree tools migrate to the new framework, and the
dual-purpose CLI side of AxlConfig retires.

### Added

- **AxlAcpi** — ACPI table discovery via RSDP/RSDT/XSDT walk with
  cursor iteration matching `axl_smbios_find_next`. Public checksum
  verifier; typed readers for MCFG (PCIe ECAM segments), MADT (IOAPIC
  on x86, GIC regions on aa64), and FACP/FADT (SMI cmd, PM1 blocks,
  DSDT pointer). No AML interpretation. Header: `axl/axl-acpi.h`.
- **AxlBoot** — typed boot-option management. `AxlBootOption` struct
  (description / device-path text / opt_data) with
  `_option_get/_set/_delete/_free` and `_order_get/_set`.
- **AxlPci** — PCI/PCIe configuration-space access via ECAM (no
  legacy 0xCF8/CFC). Cursor iteration honours multi-function header
  bit; lookups by class24 and VID/DID; capability-list walker.
  Header: `axl/axl-pci.h`.
- **AxlImage** — load / start / unload UEFI executable images via
  EFI shell-style paths.
- **AxlMemPhys** — typed physical-memory access (read8/16/32/64,
  one-shot or mapped, byte search). Bounds-checked, never crashes
  on bad addresses.
- **AxlWatchdog** — `axl_watchdog_set / pet / disarm` wrapping
  `gBS->SetWatchdogTimer`.
- **AxlRng** — `axl_rng_bytes` over `EFI_RNG_PROTOCOL`. Returns
  -1 if the protocol isn't published.
- **AxlSpd** — DDR4/DDR5 SPD reader on AxlSmbus. Cursor iteration
  over 0x50..0x57; key byte at SPD offset 2 dispatches to the codec
  (0x0C=DDR4, 0x12=DDR5). DDR4 paging via EE1004 SPA pseudo-slaves
  (0x36/0x37); DDR5 paging via SPD5118 MR11 across eight 128-byte
  windows. Pure-decoder entry point `axl_spd_decode(buf, len, *out)`
  for offline analysis. DDR3 deliberately deferred.
- **`axl_io_port_*`** — promoted from internal backend to public.
  16/32-bit variants. Build-gated to x86 (compile error on aa64).
- **`axl_nvstore_*` extensions** — namespace registration for OEM
  variable GUIDs; `_delete`, `_iter`, `_get_attrs`. Behaviour
  change: unregistered namespace is now an error (was: silent
  fallback to global).
- **AxlSmbus byte ops** — `axl_smbus_read_byte` / `_write_byte`
  (SMBus spec §5.5.4 / §5.5.5). Required for SPD EEPROMs (24Cxx-
  style, no block framing) and SPD5118 register access.
- **Five new tool-layer helpers** — `axl_app_argv0` (new
  `<axl/axl-app.h>`), `axl_path_companion`, `axl_format_bytes`
  (IEC binary units), `axl_json_load_file`, plus the AxlHashTable
  adoption pattern in tools/memspd. Caught as gaps during the R+4
  post-commit review; `<axl/axl-spd.h>` was also missing from the
  umbrella `<axl.h>` and is now included.
- **AxlArgs** — new declarative CLI parser (`<axl/axl-args.h>`).
  Tools declare an `AxlArgsApp` tree (name, global flags, verbs,
  per-verb flags, typed positionals) and call `axl_args_run` from
  main; the framework parses argv, validates types and bounds,
  generates `--help`, and dispatches to a verb handler. Supports
  single-handler and multi-verb modes. Flag types: BOOL, STRING,
  U8/U16/U32/U64 with optional [min,max], S64 (delegates to
  `axl_str_to_s64`), MULTI (repeatable). Auto `--help`/`-h`.
  Compact short-flag groups (`-vh`) explicitly rejected; extra
  positionals past a fully-filled list rejected. Lifetime contract
  documented for AxlLoop interop.
- **`tools/memspd`** — `decode-dimms`-equivalent. Verbs `list /
  show <slot> / decode <slot>`. Vendor lookup is data-driven via
  `share/jedec.json` (15-vendor stub); auto-discovered next to the
  `.efi` or via `--jedec-file`. Missing sidecar prints raw 16-bit
  hex codes.
- **`scripts/qemu-patches/0001-smbus-eeprom-add-memdev-link.patch`**
  — adds a `memdev=<link<memory-backend>>` property to QEMU's
  `smbus-eeprom` device. Models on `pc-dimm`'s `memdev=` link.
  Unblocks `test/integration/test-spd-qemu.sh` end-to-end coverage
  of the AxlSpd wire path. Candidate for upstreaming.
- **`test/integration/test-spd-qemu.sh`** — wire-path AxlSpd test
  through the patched QEMU + SmbusHcShim chain.
- **`test/integration/test-net-tools.sh`** — closes the
  `test-tools.sh` coverage gap for the network-using tools (`fetch`,
  `netinfo`). All 11 in-tree tools now have direct tool-binary
  integration coverage.
- **`docs/AXL-Hardware-Fixture-Design.md`** + ROADMAP HF1–HF6 —
  proposal for vendor-neutral capture-and-replay of UEFI platform
  identity (SMBIOS, ACPI, PCI manifest, IPMI, Redfish) so axl-sdk
  tools can be exercised against real-world platforms under QEMU
  without lab access. No code yet; planning artifact.

### Changed

- **All 11 tools migrated to AxlArgs**: `memspd`, `dmidecode`,
  `sysinfo`, `fetch`, `grep`, `find`, `hexdump`, `ipmi`, `netinfo`,
  `mkrd`, `rfbrowse`. Per-tool boilerplate (~12–25 lines of
  AxlConfig + manual dispatch) collapses to ~5–10 lines of
  declarative verb tree. Consistent `--help` format across the
  toolchain; typed positional-arg validation for free.
- **SmbusHcShim** extended with `smb_byte_read` / `smb_byte_write`
  (ICH9 SMBus PROT_BYTE_DATA). Required for AxlSpd over the I2C
  Master path on QEMU.
- **`axl_smbus_write_block`** now rejects `len == 0` (was a hole
  the I2C path could route as a byte write under the new shim).

### Removed

- **AxlConfig CLI surface** — `axl_config_parse_args`,
  `axl_config_pos`, `axl_config_pos_count`, `axl_config_usage`,
  and the `short_flag` field in `AxlConfigDesc`. AxlConfig now
  has a focused purpose: live object property bag with typed
  accessors, auto-apply via offsetof, and dynamic-key callbacks
  (used by AxlHttpClient/Server). The dual-purpose "config or CLI
  parser?" confusion is gone. External consumer migration:
  `aximcode/axl-webfs` cmd-serve + cmd-mount — committed in that
  repository separately.
- `sdk/examples/config-demo.c` — only demonstrated the retired
  CLI surface. Removed.

### Fixed

- **AxlSmbus I2C path** zero-length block-write was misroutable as
  byte-write under SmbusHcShim's byte-op extension; now rejected
  at the public API layer.
- **DDR5 SPD** decoder was masking the ECC-presence bit with
  `& 0x07`, allowing dual-channel non-ECC modules' channel-count
  bits to spoof ECC=true. Fixed to `& 0x03` (caught by independent
  code-review pass before AxlSpd commit).
- **AxlArgs S64** initial impl reproduced the v0.5.0 INT64_MIN
  signed-overflow UB by hand-rolling negate-after-strip-minus.
  Replaced with `axl_str_to_s64` delegation (no live exposure —
  no tool currently uses S64 — but the bug was in new code).
- Several minor doc / lifetime-contract clarifications to the new
  helpers and AxlArgs surface, all caught by the independent
  review passes.

### Test ratchet

1842 → 1905 on both x86_64 and AArch64 (+63 across R+1..R+4 + the
tool-helpers + AxlArgs framework + offsetting -13 retired
test_config_args). All 11 tools have direct integration coverage
(`test-tools.sh`, `test-net-tools.sh`, `test-redfish.sh`,
`test-spd-qemu.sh`, `test-ipmi-{qemu,ssif-qemu}.sh`).

## 0.6.1 — 2026-04-30

### Added

- **`axl-sdk-host-tools.rpm`** — RPM artifact for the host-tools
  package (run-qemu.sh + helpers). Was a v0.2.9 oversight; the SDK
  package always shipped both `.deb` and `.rpm` but host-tools only
  shipped `.deb` and `.tar.gz`. Now `axl-sdk-host-tools.rpm` is on
  the release page next to its `.deb` counterpart, with stable URL
  `…/releases/latest/download/axl-sdk-host-tools.rpm`. Both
  packages are noarch (the host-tools payload is shell + python
  scripts + linker scripts + C source, no pre-compiled binaries).
  Fedora/RHEL deps tracked separately from Debian: `qemu-system-x86`,
  `qemu-system-aarch64`, `edk2-ovmf`, `edk2-aarch64`, `virtiofsd`,
  `mtools`, `dosfstools`.

## 0.6.0 — 2026-04-30

Network tools (`netinfo`, `fetch`, `rfbrowse`) now Just Work on
minimal firmware that doesn't ship a NIC SNP driver — the tools
tarball ships a universal NIC driver bundle and the SDK auto-loads
it on demand. Motivating real-user case: a 2010-era Dell EDK1
firmware that lacks UEFI 2.6+ NIC drivers entirely.

See [`docs/AXL-Network-Driver-Bundle-Design.md`](docs/AXL-Network-Driver-Bundle-Design.md)
for the full design + four-test validation matrix.

### Added

- **`drivers/<arch>/` directory in `axl-sdk-tools-{x64,aa64}.tar.gz`** —
  a self-contained driver bundle that consumers extract alongside
  the tools `.efi` files onto a FAT USB stick:
  - `ipxe-all.efidrv` — universal NIC driver built from upstream
    iPXE at a pinned commit (currently `df4eec8c`). Single ~1.1 MB
    blob covering Intel (e1000 / e1000e / i219 / i225), Broadcom
    (BCM4401 / 5760x / 957454), Realtek PCI/USB (RTL8139 / 8169 /
    8125 / 8153 USB), Atheros, 3Com, AMD, USB CDC-ECM/NCM/RNDIS,
    AX88179/178a, SMSC75xx/95xx — ~2.9k chip IDs total. Built
    fresh in CI by [`scripts/build-ipxe.sh`](scripts/build-ipxe.sh);
    GPL-2.0-or-later, attribution + GPL §3(b) written offer in
    `third_party/ipxe/README.md`.
  - `RamDiskDxe.efi` (also embedded in `mkrd.efi` since v0.5.2).
  - A few small auxiliary EDK2 USB-network drivers for firmware
    that benefits from them. See `third_party/edk2/README.md` for
    details.
- **[`scripts/build-ipxe.sh`](scripts/build-ipxe.sh)** — clones iPXE
  at the pinned commit and builds the universal `.efidrv` for one
  or both architectures. Reproducible build (~35s on 16 threads);
  prints upstream URL+SHA at the end for source-availability
  documentation.
- **[`scripts/run-qemu.sh`](scripts/run-qemu.sh) flags** for testing
  driver-bundle coverage:
  - `--nic-model MODEL` — choose the QEMU NIC type (virtio-net-pci,
    e1000, e1000e, rtl8139, pcnet, ne2k_pci, ...). Implies `--net`.
  - `--nic-no-rom` — suppress QEMU's bundled iPXE PXE option ROM
    (passes `romfile=`). Required for "firmware lacks NIC driver"
    tests; without it OVMF wraps the option-ROM-provided UNDI as
    SNP and hides the gap.
  - `--extra SRC:DEST` — relative-path staging of additional files
    into the boot disk image (was previously root-only). Lets tests
    drop drivers under `drivers/<arch>/...` to exercise the
    canonical search path.
- **`netinfo -v`** prints a "NIC Drivers" section identifying the
  driver image bound to each SNP handle, walking the
  `NII3.1 → NII (legacy) → SNP` fallback chain. Surfaces the
  actual NIC-binding driver (e.g.
  `\drivers\x64\ipxe-all.efidrv`) instead of just the SnpDxe
  wrapper above it.

### Fixed

- **`axl_driver_load(path)` now uses DevicePath, not memory buffer.**
  The previous implementation read the .efi file into memory and
  called `gBS->LoadImage(SourceBuffer=...)`, which leaves
  `LoadedImage->FilePath = NULL`. iPXE's UEFI driver-binding entry
  reads `FilePath` to locate its install directory and bails with
  `EFI_INVALID_PARAMETER` from `StartImage` when it's NULL.
  `axl_driver_load` now constructs a `<volume DP> +
  MEDIA_FILEPATH_DP` device path (via the new
  `driver_build_file_dp` helper) and calls
  `LoadImage(DevicePath=that, SourceBuffer=NULL)` — matching what
  UEFI Shell's `load` command does. Memory-buffer load is preserved
  as a fallback for drivers that don't read `FilePath` (e.g.
  `RamDiskDxe`).
- **`axl_driver_connect(NULL)` actually does something now.**
  UEFI's `gBS->ConnectController(NULL, NULL, NULL, TRUE)` returns
  `EFI_INVALID_PARAMETER` per spec; the old implementation called
  it directly and silently succeeded as a no-op. Now enumerates
  every handle via `LocateHandleBuffer(AllHandles)` and per-handle
  `ConnectController`, mirroring UEFI Shell's `connect -r`.
- **`axl_net_ensure_drivers` candidate-list reordered** so
  `ipxe-all.efidrv` is tried first; existing names retained as
  back-compat for users with their own staged drivers.

### Validated

- 1695/1695 unit tests pass on x64 and aa64 (DEBUG build).
- 23/23 tool integration tests pass.
- End-to-end: `--nic-model {e1000, e1000e, rtl8139, pcnet}
  --nic-no-rom` (firmware lacks NIC driver) → tarball-staged
  `ipxe-all.efidrv` self-loads via `axl_net_ensure_drivers` →
  iPXE binds NII → SnpDxe wraps as SNP → DHCP → HTTP 200.
  Consumer-flow proven: extract release tarball, run
  `fetch.efi http://...`, no env overrides, leak-clean exit.

## 0.5.3 — 2026-04-29

Fixes a regression introduced in v0.2.9 where `--mount` (and other
features that depend on QEMU-bundled firmware) silently fell through
to system OVMF/AAVMF on hosts that have both a system QEMU and a
custom QEMU build with bundled firmware.

### Fixed

- **`QEMU_DIR` not propagating from `find_qemu` to `find_firmware`** —
  v0.2.9 (commit `ae3c3a6`) removed the top-level
  `QEMU_DIR="${QEMU_DIR:-$HOME/projects/qemu/install/bin}"` default
  in `scripts/axl-common.sh` and moved that resolution inside
  `find_qemu()`. But `find_qemu` is called via `QEMU_BIN=$(find_qemu
  "$ARCH")` — the `$()` runs it in a subshell, and its
  `export QEMU_DIR=...` dies with the subshell. `find_firmware` in
  the parent then sees `QEMU_DIR=""`, computes
  `qemu_share="/share/qemu"`, fails the QEMU-bundled firmware lookup,
  and falls through to system OVMF/AAVMF. Symptoms: `--mount`
  produces no `fs1:` (system OVMF lacks `VirtioFsDxe`); aa64 unit
  tests silently produce 0 results when the system aa64 QEMU lacks
  slirp networking. Fix: re-derive and export `QEMU_DIR` in the
  parent shell after the `$()` call in
  [`scripts/run-qemu.sh`](scripts/run-qemu.sh) and
  [`test/integration/common-test.sh`](test/integration/common-test.sh).
  Idempotent on user-pre-set `QEMU_DIR`. Two call sites; no other
  `$(find_qemu)` invocations exist in the tree.

## 0.5.2 — 2026-04-29

`mkrd.efi` now ships as a self-contained binary that runs on minimal
firmware that omits the optional UEFI 2.6 `EFI_RAM_DISK_PROTOCOL`
(observed in the wild on a 2010-era Dell EDK1 firmware). Stock EDK2
`RamDiskDxe.efi` is embedded at build time and `LoadImage`-from-memory'd
at runtime if `LocateProtocol` and the on-disk search both miss.

### Added

- **`axl_driver_ensure_with_embedded()`** — generalization of
  `axl_driver_ensure()` for tools that bake a driver blob into their
  own `.efi`. Resolution order: `LocateProtocol` short-circuit →
  `--driver`-style override (caller-provided name, disk-only) →
  canonical disk search → `LoadImage` from embedded buffer. The old
  `axl_driver_ensure(g, n)` is now a thin wrapper passing
  `embedded_buf=NULL, override_name=NULL`. See
  [`include/axl/axl-driver.h`](include/axl/axl-driver.h).
- **`mkrd --driver <name>`** — override the embedded RamDiskDxe and
  search disk for the named driver instead. When this flag is set,
  the embedded fallback is intentionally disabled — caller explicitly
  opted into a specific external driver. Useful for testing patched
  or vendor-specific RAM-disk drivers.

### Changed

- **`mkrd.efi` is now self-contained.** Embedded
  [`third_party/edk2/RamDiskDxe-{x64,aa64}.efi`](third_party/edk2/)
  (BSD-2-Clause-Patent, stock EDK2 `MdeModulePkg`) — adds ~33 KB
  to the x64 binary and ~41 KB to aa64. Goes into `.rodata`. Most
  OEM firmware ships the protocol baked-in so the embedded blob is
  never executed; it's purely a safety net for minimal firmware.
- **Tools tarballs and SDK packages carry the new
  `third_party/edk2/{LICENSE,README.md}`** — attribution is required
  for binary-form redistribution under BSD-2-Clause-Patent §2.
  Apache-2.0 §4(a) compliance for the SDK package preserved.

## 0.5.1 — 2026-04-29

Cross-compile fix for installed packages on RHEL-family hosts.

### Fixed

- **aa64 cross-build under installed `axl-cc` on AlmaLinux/RHEL** —
  the v0.5.0 package staged headers directly under `<prefix>/include/`,
  so on a system install (`PREFIX=/usr`) `axl-cc` compiled with
  `-I /usr/include`. Host glibc's `stdint.h` then shadowed cross-gcc's
  freestanding `stdint.h`, chaining into `gnu/stubs-32.h`, which
  RHEL/Alma don't ship — failing every `--arch aa64` build with
  "gnu/stubs-32.h: No such file or directory". Ubuntu only masked
  this because `gcc-multilib` happens to ship the 32-bit stubs.

### Changed

- **Installed header layout namespaced under `axl-sdk/`** —
  package now stages headers at `<prefix>/include/axl-sdk/{axl.h,
  axl/, uefi/}` instead of `<prefix>/include/`. `axl-cc`,
  `axl-config.cmake`, and `axl.pc` all point at the namespaced
  subdirectory, so `/usr/include` itself never appears in the
  compiler command line and cross-gcc's freestanding headers win
  via the normal built-in search order. User code (`#include <axl.h>`,
  `#include <axl/axl-mem.h>`) is unchanged. Dev-tree library build
  unchanged — the namespacing is install-time only.
- **`-I` → `-isystem` for the SDK include path** — secondary
  benefit: SDK headers are now treated as system headers, so
  warnings from them don't bubble up into user-app builds.

## 0.5.0 — 2026-04-29

String parsing companion to `AxlString` (the builder). Closes the
"every consumer hand-rolls the same length-guard plumbing" gap one
level up from the v0.4.0 SMBIOS spec-table decoders.

### Added

- **`AxlStrReader`** — cursor-based string parser. Borrows a
  `const char *`, tracks a position + sticky-error flag. Operations
  short-circuit when `ok` is false, so parse chains compose without
  per-call error checking:

  ```c
  AxlStrReader r;
  uint64_t v;
  axl_str_reader_init(&r, "N[03A8]");
  axl_str_reader_consume_char(&r, 'N');
  axl_str_reader_consume_char(&r, '[');
  axl_str_reader_take_u64(&r, 16, &v);
  axl_str_reader_consume_char(&r, ']');
  if (!r.ok || !axl_str_reader_eof(&r)) { /* parse failed */ }
  ```

  Twelve primitives covering init, eof/peek/remaining,
  skip-whitespace, consume-char/literal-string, take-until-delim,
  take-while-pred, take-u64 (auto-detects `0x` prefix or takes an
  explicit base), and take-ident (`[A-Za-z_][A-Za-z0-9_]*`). No
  allocation. Header docs live alongside `AxlString` in
  `axl-str.h`.

- **`axl_sscanf` / `axl_vsscanf`** — printf's symmetric partner,
  built on `AxlStrReader`. Supports a useful subset of C99 sscanf:
  `%c %d %i %u %o %x %X %s (with width) %[set] %% %n`, length
  modifiers `hh h l ll z j`, `*` assignment suppression, and width
  specifiers. Width is required for unsuppressed `%s` so the
  destination buffer is bounded. Returns the count of stored
  conversions or -1 on a malformed format.

  ```c
  unsigned a, b, c, d;
  int n = axl_sscanf("192.168.1.42", "%u.%u.%u.%u", &a, &b, &c, &d);
  /* n == 4 */
  ```

### Changed (dogfood)

- **`axl_strtou64_with_offset`** rewritten on top of `AxlStrReader`.
  Behavior unchanged — all 23 existing test cases still pass — but
  the implementation is now ~14 lines of cursor calls vs. the
  previous 40 lines of hand-rolled `endptr` plumbing.

- **`axl_ipv4_parse`** rewritten on top of `axl_sscanf`. Replaces a
  ~30-line hand-rolled state machine (digit accumulation, dot/NUL
  switching, octet count tracking) with a 4-line scanf call plus
  range checks. The trailing `%n` captures bytes consumed so we
  reject trailing garbage like "1.2.3.4junk" without an extra
  strlen.

  ```c
  unsigned int a, b, c, d;
  int consumed;
  int n = axl_sscanf(str, "%u.%u.%u.%u%n", &a, &b, &c, &d, &consumed);
  if (n != 4 || str[consumed] != '\0') return -1;
  if (a > 255 || b > 255 || c > 255 || d > 255) return -1;
  ```

### Test stats

1693 unit tests passing (was 1607; 86 new across `AxlStrReader`
and `axl_sscanf`, plus 0 regressions on the dogfooded
consumers).

## 0.4.0 — 2026-04-29

Second consumer-driven release (cat 1 / 1.5 SMBIOS landed; this round
is decoder-table consolidation). Pulls four pieces of SMBIOS spec-
table machinery upstream so future spec-fixes propagate to every
consumer via an SDK bump rather than a manual backport. The motivating
fixes match recent OEM diagnostic-tool slot-type updates:
- `0c558a930` (2024-09-25) — OCP NIC SFF/LFF + EDSFF E1.S/E1.L + E3.S/E3.L
- `aab01c48d` / `569491b6c` (2025-03-27) — SMBIOS slot type 0x25 is Gen 5,
  not Gen 4

### Added

- **`AxlSmbiosBaseboardInfo.board_type` field** + `AXL_SMBIOS_BOARD_TYPE_*`
  enum — exposes the BoardType byte at offset 0x0D of Type 2. The
  canonical "is this a server blade?" detector is `board_type == 3`,
  NOT Type 3 chassis 0x1C/0x1D (which Dell BIOS doesn't reliably set
  — see `ADDF/Libs/SAL/AddfSAL.cpp:fIsBladeSmbios`). 0 if not
  published (rare; field has been part of Type 2 since spec 2.0).
- **`axl_smbios_slot_type_str` / `axl_smbios_slot_width_str` /
  `axl_smbios_slot_usage_str`** — Type 9 spec-value decoders. Pure
  table lookups, no allocation, return a static const string or
  NULL for unknowns (caller can fall back to raw "0x%02X").
  Values match SMBIOS 3.7 spec / EDK2's `MISC_SLOT_TYPE` enum.
  `slot_type_str` covers PCIe Gen 1..6 (`0xA5`-`0xC4`), M.2 Keys
  A/E/B/M (`0x14`-`0x17`), PCIe Mini variants (`0x21`-`0x23`),
  PCIe SFF-8639 / U.2 family Gen 2-5 (`0x1F`/`0x20`/`0x24`/`0x25`),
  OCP NIC 3.0 SFF/LFF / Prior to 3.0 (`0x26`-`0x28`), and EDSFF
  E1/E3 form factors (`0xC5`/`0xC6`). `slot_usage_str` renders
  0x05 as "CPU NOT INSTALLED" — Dell convention from
  `dowin/Init.cpp:3833` + `SmBioslib.h:391`, what every consumer's
  scripts grep for. **Note**: in-the-wild OEM diagnostic-tool
  slot-type tables have been observed with values shifted by 4
  from the spec (PCIe at `0xA1` instead of `0xA5`) and PCIe-Mini /
  U.2 codes (`0x22`-`0x25`) labelled as M.2 keys. This release uses
  the canonical spec values; downstream consumers that switch from
  a local decoder to `axl_smbios_slot_type_str` will see corrected
  decoding for any slot whose firmware reports a value the local
  table got wrong.
- **`axl_smbios_strings_byte_len(hdr)`** — byte length of the
  inline strings region between the formatted area and the spec's
  end-of-region double-NUL. Useful for "raw record" dumps that
  need to know the full record span on disk including its strings
  (e.g. dowin's `fDumpSmbios` PIMS-381674 fix). Bounded against
  the SMBIOS table memory range so a malformed record without a
  terminator can't run past the end.
- **`AxlSmbiosChassisClass` enum + `axl_smbios_chassis_class(type)`** —
  pure-spec interpretation of the Type 3 chassis byte into
  `DESKTOP` / `NOTEBOOK` / `SERVER` / `EMBEDDED` / `OTHER` /
  `UNKNOWN` buckets. Strips the 0x80 lock bit before classifying.
  Vendor-specific overrides (sysId tables, PCI audio-device
  probes, etc.) live in consumer code. Bucket assignments
  match SMBIOS spec Table 17 +
  `ADDF/Libs/SAL/AddfSAL.cpp:fIsNotebookSmbios`. Pitfalls
  defended in tests:
    - 0x18 ("Sealed-case PC") is **DESKTOP**, not server.
    - 0x23 (Dell convention "Mongoose Mini PC") is **EMBEDDED**.

### Test stats

1598 unit tests passing (was 1555; 43 new across the four
additions, including explicit pitfall coverage for the 0x18 and
0x23 cases the consumer flagged).

## 0.3.1 — 2026-04-29

CI fix on top of v0.3.0 (cut the same day). v0.3.0's release artifacts
are functional — the bug only triggers on `argv == NULL`, which no
real caller does — but the CI green-bar matters for consumers
pinning against a tag.

### Fixed

- **`axl_subcommand_dispatch` clang-tidy null-deref** —
  the early-help check `if (argc < 2 || argv[1] == NULL)` would
  dereference a NULL `argv` when called with `argc >= 2 && argv == NULL`
  (a technically-valid but unlikely shape that test harnesses
  occasionally exercise). Add an explicit `argv == NULL` guard
  short-circuiting the array access. CI was running clang-tidy
  with `-warnings-as-errors='*'`.

## 0.3.0 — 2026-04-29

Consumer-driven release for a downstream hardware-diagnostic CLI
port. Closes the SMBIOS audit gap on Types 8/9/11/16/19/20/41,
adds a multi-command CLI dispatch helper, and standardizes the
hex+offset parser the consumer's categories 3-5 share.

### Added

- **Seven new typed SMBIOS readers** matching the existing pattern
  (`axl_smbios_read_*` returns 0 on success, -1 on NULL/wrong-type/
  too-short record):
    - `axl_smbios_read_port_connector` (Type 8)
    - `axl_smbios_read_system_slot` (Type 9) — length-aware across
      spec-version creep: SegmentGroup/Bus/DeviceFunc (2.6+),
      DataBusWidthBase + PeerGroupingCount (3.2+), all with documented
      `0xFFFF` / `0xFF` / `0` "not published" sentinels
    - `axl_smbios_read_oem_strings` (Type 11) — array-of-pointers
      shape capped at 16 entries (matches existing typed-reader idiom)
    - `axl_smbios_read_physical_memory_array` (Type 16) — resolves
      the 32→64-bit `MaxCapacity` / `ExtendedMaxCapacity` fallback
      automatically
    - `axl_smbios_read_memory_array_map` (Type 19) — same 64-bit
      address fallback story
    - `axl_smbios_read_memory_device_map` (Type 20) — same again
    - `axl_smbios_read_onboard_device_ext` (Type 41)
- **`AXL_SMBIOS_TYPE_*` enum additions** — Type 20
  (`MEMORY_DEVICE_MAP`), Type 41 (`ONBOARD_DEVICE_EXT`), plus a
  `PHYSICAL_MEMORY_ARRAY` alias for the existing Type-16 enum so
  callers can use the spec's full name.
- **`axl_smbios_copy_string_utf8(hdr, idx, buf, buf_size)`** —
  reentrant, length-bounded alternative to
  `axl_smbios_get_string_utf8`. Truncates safely on overflow,
  always NUL-terminates if `buf_size > 0`, returns the byte count
  written. The original `axl_smbios_get_string_utf8` was already
  reentrant after the v0.2.5 string-area refactor — its docstring
  is updated to match.
- **`<axl/axl-subcommand.h>`** — multi-command CLI dispatch helper.
  Caller-owned `AxlSubcommand` table + a single
  `axl_subcommand_dispatch(table, count, argc, argv, prog_name)`
  call covers `<prog>`, `<prog> help`, `<prog> help <cmd>`,
  `<prog> -h`/`--help`, `<prog> <cmd> ...`, "did you mean" typo
  suggestions via edit-distance matching, and shifted argv so
  subcommands see their own name as `argv[0]`. Pairs with
  `axl_config_*` for per-command flag parsing — `mkrd` is the
  "single-purpose" pattern, `do` will be the "multi-command"
  pattern.
- **`axl_strtou64_with_offset(s, &out)`** — hex/decimal value with
  an optional `+offset` suffix. Accepts `"0x100"`, `"256"`,
  `"0x100+0x10"`, `"256+16"`. Strict: trailing garbage, whitespace
  around `+`, dangling `+`, and overflow on the sum all return -1.
  Standardizes the `crb tag+offset reg` / `rb physAddr+offset
  count` parsing across the downstream consumer's categories 3-5.

### Changed

- `axl_smbios_get_string_utf8` documentation now correctly describes
  it as reentrant. (The v0.2.5 refactor switched it from a static
  buffer to a direct pointer into the SMBIOS table — the docstring
  hadn't caught up.)
- `src/smbios/README.md` rewritten: added the typed-reader table,
  split the string-accessor section into "direct pointer vs
  caller-buffer" guidance, removed the stale "static 128-byte
  buffer" / "future axl_smbios_next" notes that the v0.2.5
  refactor and earlier releases had already obsoleted.
- `docs/AXL-Coding-Style.md` adds a "CLI Patterns" section
  documenting single-purpose vs multi-command tool shapes.

### Test stats

1552 unit tests passing (was 1488; 64 new across SMBIOS, subcommand,
and `strtou64_with_offset`).

## 0.2.9 — 2026-04-28

Downstream-consumer release. The motivating case is a downstream
util project that needs `run-qemu.sh` and the host-side helpers
on machines that have system QEMU/OVMF installed via the package
manager but can't `git clone` the SDK source (corporate MITM
proxies break TLS verification on `git clone`; a pinned
`curl` + `sha256sum` doesn't). Four changes:

### Added

- **`axl-sdk-host-tools.tar.gz` and `axl-sdk-host-tools.deb`
  release artifacts** — flat tarball plus an installable .deb
  carrying just the host-side runtime tooling: `run-qemu.sh`,
  `axl-common.sh`, the ELF/PE linker scripts, `gdb-syms.py`,
  `pe-set-debug.c`, `rsod-decode.py`, and `uefi-manifest.json5`.
  The .deb declares `Depends: qemu-system-x86 qemu-system-arm
  ovmf qemu-efi-aarch64 virtiofsd mtools dosfstools` so a
  single `sudo apt install ./axl-sdk-host-tools.deb` brings the
  whole pipeline. Drops scripts to `/usr/share/axl-sdk-host-tools/scripts/`
  with an `/usr/bin/run-qemu` wrapper on PATH. The tarball
  ships scripts at `scripts/` for unprivileged extraction
  anywhere. CI smoke-tests the .deb install end-to-end.

### Changed

- **`scripts/axl-common.sh` discovery is now a 3-tier search.**
  Previously `QEMU_DIR` defaulted to `$HOME/projects/qemu/install/bin`,
  which broke for downstream consumers without that custom
  build tree. New order: (1) explicit `$QEMU_DIR` override,
  (2) `command -v qemu-system-*` on `$PATH` (system install),
  (3) the legacy `$HOME/projects/qemu/install/bin` path as
  last-resort fallback. `MKIMAGE_DIR` lost its default
  similarly — left unset means the script falls through to
  the mtools recipe (already the working default for
  consumers without the AXL mkimage tree). Power-user
  override semantics preserved.

- **Actionable error messages from `find_qemu` / `find_firmware`.**
  Missing dependencies now print the apt/dnf/pacman/brew
  install one-liners users can copy-paste, plus the env-var
  override hint, instead of a one-line "not found" log:

  ```
  [ERROR] qemu-system-x86_64 not found in $PATH or any known location.

    Install:
      Debian/Ubuntu:  sudo apt install qemu-system-x86 qemu-system-arm \
                                       ovmf qemu-efi-aarch64 \
                                       virtiofsd mtools dosfstools
      Fedora/RHEL:    sudo dnf install qemu-system-x86 ...
      Arch:           sudo pacman -S qemu-system-x86 ...
      macOS:          brew install qemu

    Or set QEMU_DIR=/path/to/your/qemu/install/bin
  ```

  Same shape for missing OVMF / AAVMF.

- **README install path no longer leads with `git clone`.** The
  binary `.deb`/`.rpm` is now the recommended consumer path;
  source builds are documented as the power-user option further
  down. Adds the new host-tools tarball/.deb to the install
  matrix.

## 0.2.8 — 2026-04-28

Two `scripts/run-qemu.sh` UX features for interactive UEFI app
testing: `-i`/`--interactive` to hand the host TTY to the guest,
and `--mount DIR` to expose a host directory as a virtiofs volume
the UEFI shell sees as `fsN:`. Together they enable a
"`./scripts/run-qemu.sh -i --mount ~/efi-apps`" loop where you
build apps on the host and run them straight from the UEFI shell
without rebuilding the disk image each iteration.

### Added

- **`run-qemu.sh --interactive` (`-i`)** — hands the host TTY to
  QEMU so keystrokes reach the guest. Disables the timeout, the
  CPU-spike sampler, and the ANSI-stripping post-filter (the guest
  may legitimately emit cursor moves and colors). Mutually
  exclusive with `--background` and `--screenshot`; composes
  cleanly with `--gdb` (separate TCP port) and with
  `--serial-log` (transcript captured via QEMU's chardev
  `logfile=`). Auto-prints the Ctrl-A C / Ctrl-A X escape hints
  on startup and installs an `EXIT`/`INT`/`TERM` trap that runs
  `stty sane` so an abnormal QEMU exit doesn't leave the parent
  shell in raw mode. Also skips the auto-`reset -s` in the
  generated `startup.nsh` so users land back at the UEFI shell
  after the app exits.
- **Bare-shell mode** — `run-qemu.sh -i` with no `.efi` argument
  boots OVMF straight into the UEFI Shell. Pairs with `--mount`
  for a "drop me into a UEFI shell with my host filesystem"
  workflow.
- **`run-qemu.sh --mount DIR[:TAG]`** — exposes a host directory
  to the guest as a virtiofs volume (default tag `hostfs`).
  Spawns `virtiofsd` as a child, wires the QEMU `vhost-user-fs-pci`
  device with a `memory-backend-file,share=on` over `/dev/shm`,
  and adds `map -r` to `startup.nsh` so the volume shows up as
  `fsN:` from the UEFI shell. Validates virtiofsd availability
  and `/dev/shm` writability up-front with actionable error
  messages (Fedora/Debian/Arch install hints; `VIRTIOFSD=` env
  override). Opportunistically stages a sibling
  `VirtioFsDxe.efi` from the EDK2 build alongside the firmware
  if found — works against OVMF builds that don't have the
  driver baked in. Composes with `--interactive`, `--gdb`,
  `--background`, and an `.efi` arg (host-fs available alongside
  the staged FAT). Trap kills virtiofsd on exit (foreground)
  or emits `VIRTIOFSD_PID=` for the caller (background). Both
  X64 and AARCH64 supported.
- **`test/integration/test-run-qemu-flags.sh`** — host-only
  argument-parsing tests for `run-qemu.sh` (syntax, `--help`,
  mutual-exclusion guards, missing-file guard, `--mount`
  validation).
- **Alternate-screen buffer in `--interactive`** — the script
  now emits `\e[?1049h` on stderr before exec'ing QEMU and
  `\e[?1049l` on exit. UEFI's Terminal driver uses absolute
  cursor positioning against an assumed 80x25 grid; against
  larger SSH PTYs (MacBook Terminal/iTerm/WSL) it produced
  artifacts where the shell prompt rendered mid-`ls` output.
  Alt-screen gives UEFI a fresh canvas with no scrollback
  interaction (same trick vim/less/htop use). Skipped when
  stderr isn't a TTY so escape sequences don't pollute log
  files. Pairs with the `mode <stty cols> <stty rows>` line
  the script already emits in startup.nsh.

## 0.2.7 — 2026-04-28

Polish release on top of 0.2.6 (cut earlier the same day). Two
real changes — a CI-side test fix and a new diagnostic in
`run-qemu.sh` — alongside a substantial documentation refresh
that came out of reviewing the CRT0/runtime conflation in the
docs corpus.

### Added

- **CPU-spike sidecar in `run-qemu.sh`** — samples QEMU's host
  CPU at 5 Hz after a firmware-boot warm-up window and prints a
  `WARN: CPU spike` line on stderr if the process sustains
  ≥1.5 cores for ≥2 s. Default-on, silent on healthy runs.
  Catches the orphan-QEMU-pegging-100%-CPU class of regression
  that bit us mid-session in 0.2.6's prep. Tunable via
  `--cpu-threshold N` / `--cpu-sustain SECS`; opt out with
  `--no-cpu-warn`. CI now smoke-tests it against
  `AxlTestCpuIdle.efi` to catch false-positives.
- **`docs/RELEASING.md`** — step-by-step release-cutting
  playbook (prereqs, `bump-version.sh`, CHANGELOG dating,
  branch-then-tag push order, watching workflows via
  `gh run watch`, recovery from a failed tag). Also surfaces in
  the Sphinx Guides toctree.

### Fixed

- **`/ttl-short` test was racing against UEFI's 1-second clock
  granularity.** The async-close speedup in 0.2.6 made both
  `/ttl-short` requests land in the same wall-clock second, so
  `now - timestamp_ms = 0` and the cache-hit path took it
  before the 150 ms TTL could expire. Bump TTL to 1500 ms and
  the inter-request sleep to 2 s so the test exercises a real
  expiry; comment on the constraint in the test source so the
  next person who tries to tune it down sees the reason.

### Documentation

- **Renamed `AXL-Runtime.md` → `AXL-Lifecycle.md`** and swept
  the corpus for the CRT0-vs-runtime conflation. CRT0 is the
  ~17-line entry stub; the AXL runtime is the lifecycle library
  in `src/runtime/`. The rename + sweep covers ~30 sites
  (design docs, module READMEs, header doc-comments, examples,
  ROADMAP, sphinx pages). The `git mv` keeps blame.
- **Audience framing for Linux systems C developers** — README,
  `AXL-Design.md`, `AXL-SDK-Design.md`, `AXL-Coding-Style.md`,
  and the `axl.h` / `axl-loop.h` umbrella headers now lead with
  the audience AXL targets (glibc / GLib / systemd / libcurl
  developers) rather than the inspiration. Includes an explicit
  GLib-to-AXL mapping table (`GMainLoop` → `AxlLoop`,
  `GHashTable` → `AxlHashTable`, etc.).
- **"How AXL avoids the EDK2 dependency"** — README and design
  docs now explain that `EFI_*` types are auto-generated from
  the published UEFI 2.x and PI 1.x specifications via
  `scripts/generate-uefi-headers.py` + `uefi-manifest.json5`.
  Spec drift is a manifest update + regeneration, not a vendor
  merge. Replaces the stale "EDK2 is invisible" phrasing that
  implied EDK2 was hidden rather than absent.
- **`AXL-Porting-Guide.md` picks up the v0.2.6 surface** —
  modern entry-point pattern (`int main(argc, argv)` with no
  `AXL_APP` macro), a new Step 1.5 covering `axl_net_auto_init`
  / `axl_driver_ensure` / `axl_tcp_close` lifetime for porters
  with networking or driver-needing apps, and the
  `run-qemu.sh --net --hostfwd` shape for testing. Adds seven
  EDK2→AXL mappings to the "What AXL Already Covers" table
  (net auto-init, driver self-load, signal, atexit, default
  loop, yield).
- **Sphinx version auto-syncs from `VERSION`.** `conf.py` reads
  the canonical file at build time; `index.rst` uses the
  `|release|` substitution. axl.aximcode.com's "Version" cell
  now updates automatically on every tagged release.
- **Sphinx full-width override** widens `.wy-nav-content` to
  1200 px so the docs site no longer leaves grey gutters on
  wide monitors.

### Changed

- **`run-qemu.sh` documents `--no-cpu-warn` / `--cpu-threshold`
  / `--cpu-sustain` flags** in `--help` and the file header.

## 0.2.6 — 2026-04-28

Networking-focused release. Headline is a TCP-close lifecycle rework
(heap-owned close token + async-finalize on the running loop) that
fixed three classes of bug at once: a UAF in `axl_tcp_close` that
corrupted nested-loop frames (the Reg A `/client-test` hang), a
busy-wait per active close that pegged the CPU during curl-storm
load, and a FIN drop on `Configure(NULL)` when the bounded close
wait expired before the firmware finished. Plus debugging tooling
(GDB-into-QEMU), CI gains (test-http and test-tcp-echo now run on
every push), debug info in release builds, refreshed audience
framing for Linux systems C developers, and several supporting
fixes that surfaced along the way.

### Added

- **GDB-into-QEMU debugging.** `scripts/run-qemu.sh --gdb [PORT]`
  exposes the QEMU GDB stub; `--debugcon FILE` captures OVMF's
  `Loading driver at 0x... NAME.efi` lines. `scripts/gdb-syms.py`
  consumes the debugcon log and emits `add-symbol-file` directives
  ready to paste into `gdb`. Documented end-to-end in
  `docs/DEBUGGING.md`. Used to bisect the close-event hangs and
  the CoreCheckEvent `#PF` (`docs/DEBUGGING.md § Worked example`).
- **`test/integration/test-tcp-echo.sh`** — minimal TCP-only
  integration test (15 sequential connect/echo/close probes against
  `sdk/examples/tcp-echo-server.efi`). Asserts every probe echoes,
  guest connect/disconnect counts match, and the host TCP table is
  clean after the storm — narrow signal for FIN-delivery and
  close-token regressions that test-http would only show as flake.
  Now part of the CI integration job.
- **`axl_net_ensure_drivers`** — drives auto-load of TCP4 / DNS4
  / IP4 service bindings under `NetInfo`, `Fetch`, `RfBrowse` so
  the tools work on bare-metal images that haven't pre-`connect`'d
  the network stack. Mirrors the `axl_driver_locate` pattern
  introduced for `MkRd` in v0.2.3.

### Fixed

- **`axl_tcp_close` no longer corrupts caller stack frames.** The
  close token is now heap-allocated; EDK2 holds its pointer past
  TIME_WAIT, and the previous stack-allocated token UAF'd whenever
  TIME_WAIT outlived the bounded wait. Manifested as the flaky
  `/client-test` handler hang ("Reg A") in test-http.
- **No CPU spin per active close.** Close registers its
  completion event on the caller's running event loop and finalizes
  asynchronously when SockConnClosed fires; the per-close
  `_axl_tcp_wait` is now a fallback used only outside a running
  loop (CLI tools, shutdown after `axl_loop_run` returned).
  test-http wall time fell ~94 s → ~21 s on the same hardware.
- **`Configure(NULL)` no longer drops the queued FIN** on active
  close. Configure-NULL runs from the close-event finalize callback
  after the firmware has fully completed Close, so `TcpFlushPcb`'s
  buffer flush has nothing left to send.
- **Synchronous `Receive()` errors and re-arm errors get delivered
  through the loop**, not silently swallowed. EDK2 returns
  `EFI_CONNECTION_FIN` synchronously when `SockNoMoreData` ran with
  an empty token list before the user re-armed; without delivery
  the server never observed EOF, never closed, and peers hung in
  FIN-WAIT-2.
- **Loop dispatch epilogue skips slot-reuse stomp.** A callback that
  removed its own source and registered a new one in the same slot
  used to have its new occupant deactivated by the dispatch
  epilogue. The dispatcher now snapshots `src->id` before the
  callback and skips epilogue if the slot was re-issued.
- **Loop event-array off-by-one.** `event_array[AXL_MAX_SOURCES + 2]`
  was sized for two sentinels but `axl_loop_next_event` appended a
  third (intrinsic keypress, added in 0.2.5). Wrote one slot past
  the stack array — surfaced under load as a stale `AxlEventHandle`
  the next iteration handed to `gBS->CheckEvent` (`#PF` in
  `CoreCheckEvent`). Fixed; size is now `+3`.
- **HTTP response cache FIFO eviction is now actually FIFO.**
  `axl_time_get_ms()` is 1-second resolution on UEFI, so many
  inserts within the same second tied on `timestamp_ms` and the
  tiebreak fell back to hash-bucket-walk order. Switched to a
  monotonic `cache_seq` counter; eviction is correct independent
  of clock granularity.
- **Serial Ctrl-C bridge** — `RegisterKeyNotify` is too sensitive
  on real hardware (fires on every keystroke at TPL_NOTIFY); use
  the Simple Text Input Ex `WaitForKeyEx` event under TPL_CALLBACK
  instead. Drops apparent CPU spin on serial-attached boards.

### Changed

- **`AXL_MAX_SOURCES` bumped 16 → 64.** The async-close shape needs
  ~one loop source per outstanding close ctx (held for ~TIME_WAIT
  seconds while SockConnClosed fires). 16 was tight even before —
  an http-server with the default 8 max-connections plus listener
  and per-conn cancellables would peak near the limit and fail
  `axl_loop_add_event` silently. Exhaustion now logs at error
  level instead of failing silently.
- **`axl_tcp_send` / `axl_tcp_recv` save/restore `sock->async_loop`**
  across their ephemeral wrapper loop. Previously each sync wrapper
  left `async_loop` pointing at the just-freed loop — a follow-up
  `axl_tcp_close` on the same sock would dereference freed memory
  while deciding sync-vs-async finalization.
- **CI integration job runs `test-http.sh` and `test-tcp-echo.sh`**
  on every push (was unit + tools + cpu-idle only). KVM
  acceleration is auto-enabled on GitHub-hosted runners via a
  one-shot `chmod 666 /dev/kvm` step.

### Library API

- **`axl_tcp_close` lifetime semantics** are now documented on the
  declaration in `axl/axl-tcp.h`. Callers must close TCP sockets
  before freeing the loop they were registered with; on the async
  path the AxlTcp pointer outlives the call until the firmware
  signals close-complete (treat as freed once the call returns).

### Examples / Tools

- **Examples now self-bootstrap networking** via `axl_net_auto_init`
  in `main` (echo-server, tcp-echo-server, echo-server-sync,
  http-server, net-check, fetch). Running any of them via plain
  `run-qemu.sh --net --hostfwd ...` Just Works — no custom nsh
  needed for `connect -r` / `ifconfig -s eth0 dhcp`. Tools
  (`fetch`, `netinfo`, `rfbrowse`, `mkrd`) already self-loaded
  their drivers; the examples now match.
- **Examples now check fallible-call returns**. `axl_loop_new`,
  `axl_*_accept_async`, `axl_http_server_add_route`, and
  `axl_socket_send` returns are checked in `echo-server.c`,
  `tcp-echo-server.c`, `http-server.c`, and `socket-demo.c` so the
  patterns developers crib from these files include the error
  paths, not just the happy path.
- **`tools/fetch`** now warns when more `-H` headers are passed
  than the static buffer pool holds (16). Previously truncated
  silently.

### Build

- **DWARF debug info in RELEASE builds** (Makefile + axl-cc).
  Both DEBUG and RELEASE now compile with `-g -gdwarf`. The `.efi`
  PE/COFF stays slim because objcopy still strips DWARF; the
  side-by-side `.so/.debug` carries it, and `pe-set-debug` points
  the PE debug-data directory at it. addr2line now works against
  any built artifact — a `#PF` reported by a user is resolvable
  against the binary they already have, without rebuilding with
  debug flags.

### Documentation

- **Audience framing.** README, AXL-Design, AXL-SDK-Design, and the
  `axl.h` / `axl-loop.h` umbrella headers now lead with the audience
  AXL is for — Linux systems C developers (glibc / GLib / systemd /
  libcurl) who need to ship a UEFI binary without learning EDK2.
  GLib-to-AXL mapping table (GMainLoop → AxlLoop, GHashTable →
  AxlHashTable, etc.) lives in AXL-Design.md.
- **How AXL avoids the EDK2 dependency** — README and design docs
  now explain that the `EFI_*` types are auto-generated from the
  published UEFI 2.x and PI 1.x specifications via
  `scripts/generate-uefi-headers.py` driven by
  `scripts/uefi-manifest.json5`. Spec drift is a manifest update,
  not a vendor merge.
- **Sphinx full-width override** — `docs/sphinx/_static/axl.css`
  widens `.wy-nav-content` to 1200 px so axl.aximcode.com no
  longer leaves grey gutters on wide monitors.

### Migration

- **`axl_tcp_close` returns immediately on the async path** when
  called from inside a running loop (typical: server connection
  teardown). The `AxlTcp *` pointer outlives the call by up to
  ~TIME_WAIT (~2 s) while the firmware completes the close.
  Existing callers that already null'd their `AxlTcp` pointer
  after `axl_tcp_close` work unchanged. Callers that read or use
  the pointer after close had a UAF in 0.2.5; those now read
  freed memory more visibly. The header doc on
  `include/axl/axl-tcp.h` describes the lifetime explicitly. No
  source changes required for the common case.

## 0.2.5 — 2026-04-25

Substantial release. Three headline buckets: a JSON-module rework
(reader/writer rename + writer rewrite + stats), `AxlRingBuf` push
statistics, and a stretch of CI/Ctrl-C plumbing that finally got QEMU
integration tests running in CI. Plus the typed numeric parsers and
miscellaneous API hardening that landed on top of v0.2.4.

### Added

- **Typed numeric string parsers.** `axl_str_to_u8/u16/u32/u64` and
  `axl_str_to_s8/s16/s32/s64` (in `<axl/axl-str.h>`) — the underlying
  parser is shared, the typed variants enforce range and sign. Replaces
  hand-rolled port parsers throughout `src/net/` and the
  `echo-server-sync` example.
- **`AxlJsonWriter`** — new orthogonal JSON writer with state machine.
  Backed by a caller-owned `AxlString` (auto-growing, no fixed-buffer
  guesses). Containers, keys, and atoms are independent calls; the
  writer handles comma placement, string escaping, and (optional)
  2-space-indent pretty mode (`AXL_JSON_WRITER_PRETTY` flag). Sticky
  error flag covers OOM and structural misuse; one check after
  `axl_json_writer_finish` is sufficient. Includes `kv_*` convenience
  pairs (`axl_json_kv_str/int/uint/bool/null/hex`) for the dominant
  key+atom shape, and `kv_strn` / `keyn` for non-NUL-terminated input.
- **`axl_json_write_token`** — parse → mutate → emit bridge. Splices a
  parsed token tree (object, array, or atom) into a writer's output
  verbatim, preserving `\uXXXX` escapes and other source representation.
- **`AxlRingBuf` push statistics.** New `pushes_total` and `pushes_lost`
  cumulative byte counters on every push path (`push`, `push_msg`,
  `push_elem`, `push_advance`), with accessors
  `axl_ring_buf_pushes_total / _lost`. Counts attempted bytes vs bytes
  invisible to the consumer (rejected in reject mode, displaced or
  input-dropped in overwrite mode). Reset on `axl_ring_buf_clear` and
  on init. Element-mode consumers divide by element size to get
  element counts.
- **`axl_diag_startup` / `axl_diag_probe_protocol`** — extracted the
  `-v` startup-diagnostics block that lived in tools into a public
  `<axl/axl-diag.h>` API. Tools that want a uniform "what's the
  firmware seeing" dump get it as a one-liner.
- **`axlk_http_read_request_line`** (kernel POC) — wraps the
  read-until-`\r\n\r\n` loop and delegates parsing to the public
  `axl_http_parse_request_line`. The three SoftBMC-shape kernel POC
  ports (hwinfo, bootconfig, reqlog) now share one implementation
  instead of duplicating ~70 LOC of byte-fiddling each.
- **`--log <path>` flag on `test/integration/test-axl.sh`** — captures
  the raw QEMU serial log to the given path. Equivalent to setting
  `TEST_KEEP_LOG`; just discoverable from `--help`.
- **Phase K10 (`axlk_offload`) added to the AXL-Kernel-Design.md phase
  plan.** AP compute pool design — out-of-band CPU work via
  `EFI_MP_SERVICES_PROTOCOL`, with cooperative blocking on completion
  via a new fd kind. Not started; design is staked.

### Changed

- **`AxlJsonCtx` → `AxlJsonReader`, `AxlJsonBuilder` → `AxlJsonWriter`.**
  Type rename for symmetry. Reader function signatures unchanged
  (parameter renamed `ctx` → `r` internally only). All callers
  migrated: tests, fuzz harness, `tools/rfbrowse`, `sdk/examples/json`,
  experiments. Old type names are gone — recompile against the new
  header.
- **`AxlJsonBuilder.overflow` field → `axl_json_writer_error()`
  accessor.** Struct fields are private now. The flag also broadened
  semantically: it's set on either AxlString OOM or structural misuse
  (key in array, value where key expected, mismatched begin/end, etc.).
- **`axl_json_pretty_print` → `axl_json_console_print`.** Renamed to
  make clear it's a *colored UEFI-console* pretty-printer (writes
  attribute-based color codes directly to the console), distinct from
  the writer's `AXL_JSON_WRITER_PRETTY` flag (buffer output, no color).
  rfbrowse keeps its colored Redfish-body output via the renamed call.
- **Three previously-`void` API sites now report failures.** Surfaced
  error returns where the caller had no way to know the operation
  silently failed. Caught by code review of the new typed-parser /
  config OOR work.
- **AxlConfig OOR rejection.** Config values that overflow the declared
  field width are now rejected with a clear warning and the parse
  fails, instead of being truncated silently.
- **AxlHashTable header preamble + per-constructor doc-comments.**
  Ownership semantics across the three constructors (`new_str` copies
  keys, `new` borrows both sides, `new_full` takes ownership when
  destroy callbacks are non-NULL) now spelled out at the top of the
  header and reinforced in each `_new_*` doc-comment. README adds an
  ownership matrix.
- **Three SoftBMC-shape kernel POC ports** (hwinfo, bootconfig, reqlog)
  rewritten to use `AxlJsonWriter` for endpoint JSON, `axl_strlcpy` in
  place of manual NUL-terminated copy loops, and the new
  `axlk_http_read_request_line` helper. axlk-reqlog-server's hand-rolled
  ring buffer replaced with `AxlRingBuf` (received/dropped derived
  from `pushes_total`/`pushes_lost`). On-the-wire output unchanged.
- **`axl_json_print_raw` removed** — it was a one-liner over
  `axl_printf("%.*s", ...)`. The single caller (rfbrowse `--raw` mode)
  updated to call `axl_printf` directly.
- **`AXL-Kernel-Design.md` moved into `experiments/axl-kernel/`** —
  co-located with the source it describes. README cross-refs updated.

### Fixed

- **Cooperative-Ctrl-C plumbing for serial / TCG QEMU.**
  - Backend bridges serial Ctrl-C to UEFI Shell `ExecutionBreak`.
  - `axl_loop_run` no longer busy-spins when there are no user sources
    (was pegging a CPU at 100% in tests with empty source sets).
  - test-yield-ctrlc fixes: FIFO open-order deadlock, two-socat split
    collapsed to one bidirectional pipeline, idle-marker + QEMU
    timeouts bumped to be tolerable on TCG.
- **`run-qemu.sh` interactive-tty silent failure** — script previously
  swallowed errors when stdin wasn't a TTY; now surfaces them and
  cleans up the serial log. Companion `--raw` flag plumbed through
  test-cpu-idle so failures appear in CI logs.
- **`run-qemu.sh` mtools-fallback dest path bug** — `mcopy` got the
  wrong destination when EDK2 mkimage was unavailable; rewritten to
  use `mcopy -s` correctly.
- **`u64_to_hex` truncation safety** — overflow path now writes a
  `"0x0"` placeholder instead of leaving the caller buffer
  uninitialized. Defensive against future buffer-size shrinks (current
  callers always size adequately).
- **Test-log noise:** AxlMem leak-dump test annotated with a
  clarifying printf so its expected-leak report (the AXL runtime's own
  argv/registry/atexit state) is no longer mistakable for a real leak.
  AxlData hash-table fixture leak silenced —
  `test_hash_insert_vs_replace` now reclaims its `axl_strdup`'d test
  keys after the table is freed.

### CI / Build

- **QEMU integration tests now run in CI.** `axl-common.sh` falls back
  to system `PATH` for QEMU binaries when none are pre-staged. `mkimage`
  build-dependency dropped — the mtools fallback covers the path.
  UEFIExtract installed from the LongSoft GitHub releases (correct
  lowercase binary name, A74 / x64_linux asset URL). `chmod 666
  /dev/kvm` so QEMU can use hardware acceleration; `axl-common.sh`
  also gracefully drops `-enable-kvm` when `/dev/kvm` isn't read/writable.

### Documentation

- **§ section anchors linkified** across Sphinx-rendered pages and the
  kernel design doc, so cross-references render as clickable links
  instead of plain text.
- **`src/data/README.md`** rewritten to fix existing-broken examples
  (parser used a wrong `get_string` signature; iterator example
  referenced types that don't exist) and added new JSON Writer +
  Round-Trip Transforms + Error Handling sections.
- **AxlRingBuf README** documents the new push-statistics API + the
  byte-counter unit semantics.

## 0.2.4 — 2026-04-24

### Added

- **`axl_driver_locate(name, out, out_size)`** — find a driver file
  on disk without loading it. Same search order as
  `axl_driver_ensure`: image's `drivers/<arch>/`, image's own
  directory, image's `drivers/`, then other volumes' `drivers/<arch>/`.
  Useful when the caller controls the LoadImage / StartImage
  lifecycle — for example, to set per-invocation load options
  between the two steps for a configurable DXE driver. axl-webfs's
  `mount` command uses this to find `axl-webfs-dxe.efi` regardless
  of which volume the user invoked the CLI from.

### Changed

- **`axl_driver_ensure` review followups.** Header doc example now
  shows the required `(const AxlGuid *)` cast that mkrd actually
  uses (the previous example wouldn't compile against the published
  signature). Added a trust-model paragraph: this function loads the
  first matching .efi off any mounted FAT volume at full firmware
  privilege, so don't pass attacker-controlled driver names. Internal:
  candidate-list dedup so the common "running tool lives at
  drivers/&lt;arch&gt;/" case doesn't double-stat the same path; comment
  on the EFI_GUID const-cast for future readers.

## 0.2.3 — 2026-04-24

### Added

- **`axl_driver_ensure(guid, name)`** — short-circuit on registered
  protocols, otherwise locate, load, and start a named DXE driver
  from `drivers/<arch>/<name>` on the running image's volume, the
  image's own directory, `drivers/<name>` at the volume root, or any
  other mounted FAT volume. Tools that depend on driver-provided
  protocols no longer need a `startup.nsh` that pre-loads them.
- **`tools/dmidecode`** — full SMBIOS record decoder with typed
  output for the common types and a hex/strings fallback for
  undecoded ones; companion to `sysinfo` for hardware introspection.
- **AxlSmbios** promoted to a top-level module
  (`include/axl/axl-smbios.h`) with typed accessors for Type 0/1/2/3/4
  /16/17, Type 38 (IPMI Device Info), and Type 42 (Host Interface),
  plus enumeration helpers (`axl_smbios_next`, `axl_smbios_version`),
  reentrant string access, and a UUID helper.

### Changed

- **`mkrd`** auto-loads `RamDiskDxe.efi` via `axl_driver_ensure`
  before dispatching modes. Prints
  `MkRd: RamDiskDxe.efi not found on any mounted volume.` when the
  driver isn't discoverable; previously the user saw the more
  cryptic `EFI_RAM_DISK_PROTOCOL not available` deep inside the
  create path.

### Fixed

- **Tool argv on Dell firmware.** `_axl_args_init` (in `axl-app.c`)
  no longer depends on `EFI_SHELL_PARAMETERS_PROTOCOL`. Dell's UEFI
  firmware doesn't publish that optional Shell-2.0 protocol for
  cross-volume invocations, which made every AXL tool see `argc=1`
  and miss all user arguments. The implementation now parses
  `EFI_LOADED_IMAGE_PROTOCOL.LoadOptions` (the spec-mandated
  primitive) directly, with a `_tokenize_load_options` helper that
  handles whitespace splitting and quoted arguments.

## 0.2.1 — 2026-04-23

### Legal / Compliance

- **Per-file SPDX headers.** Every `.c` / `.h` under `src/`,
  `include/`, and `tools/` now carries a two-line SPDX +
  copyright header:

  ```c
  /* SPDX-License-Identifier: Apache-2.0 */
  /* Copyright 2026 AximCode */
  ```

  Makes the license machine-discoverable by SBOM / compliance
  tooling (reuse.software, SPDX scanners, distro packagers).
  Auto-generated UEFI headers (`include/uefi/generated/*.h`)
  inherit the same header from the generator script.
  `docs/AXL-Coding-Style.md` documents the convention as the
  first block of every source file.

## 0.2.0 — 2026-04-23

Minor bump marks the **license change** (custom permissive →
Apache-2.0) and a round of distribution / compliance cleanup.
All prior releases (v0.1.0 through v0.1.4) have been removed
from the public release page; v0.2.0 is the new canonical
download. Existing copies remain valid under the terms they
were originally distributed under.

### Legal / Compliance

- **Relicensed to Apache-2.0.** The `LICENSE` file previously held a
  custom BSD-2-Clause-style license with a patent grant; replaced
  with the standard SPDX Apache-2.0 text. Legally similar
  (permissive, attribution, patent grant), standard-library
  recognizable, easier for downstream SBOM/compliance tooling.
  Previously distributed versions (v0.1.0 through v0.1.4) remain
  under the terms they were released under — Apache-2.0 applies
  from the next release forward.
- **Added `NOTICE` file** with copyright attribution and
  entity-clarification (AximCode is the trade name used by the sole
  author, copyright held personally, not by a registered entity).
- **Added `CONTRIBUTING.md`** with DCO sign-off requirement and a
  contributor-grants-relicensing clause. Prevents downstream
  contributions from constraining future licensing decisions.
- **Ship mbedtls LICENSE alongside binaries.** mbedtls is
  statically linked into `libaxl.a` and into the networking
  tools (`fetch`, `rfbrowse`); Apache-2.0 §4(a) requires
  the LICENSE be carried with any binary redistribution. The
  `.deb` / `.rpm` packages now install it at
  `/usr/share/doc/axl-sdk/third_party/mbedtls/LICENSE`, and
  each tools tarball carries it at `third_party/mbedtls/LICENSE`
  inside. A new top-level `THIRD_PARTY.md` documents the
  license election (we elect Apache-2.0 from mbedtls's
  Apache-2.0-OR-GPL-2.0-or-later dual-license).

## 0.1.4 — 2026-04-22

### Distribution

- **Collapsed `axl-sdk` and `axl-sdk-tls` into a single package.**
  The library now ships with mbedtls compiled in; `ar` only
  pulls mbedtls .o files into the final `.efi` when the app
  actually references `axl_tls_*` / `https://`. Apps that don't
  use TLS are unchanged in size; apps that do no longer need
  users to pick a different install. Users who want an even
  smaller `libaxl.a` can rebuild from source with `AXL_TLS=0`.
  Release assets drop from 4 packages to 2:
  `axl-sdk.deb` / `axl-sdk.rpm` only.
- **Tools tarballs now built with TLS.** `fetch` handles HTTPS;
  `rfbrowse` (Redfish) is fully functional. Tools that don't
  reference networking (mkrd, hexdump, find, grep, sysinfo)
  don't pull mbedtls in.
- **Dropped the dedicated `axl-sdk-source.tar.gz` asset.** Now
  that each release's tagged source tree is published to the
  public repo as a snapshot commit, GitHub's auto-generated
  **Source code (tar.gz)** archive is the canonical source
  download. `git clone https://github.com/aximcode/axl-sdk-releases.git`
  + `git checkout <tag>` also works.

## 0.1.3 — 2026-04-22

### Distribution

- **Binary + source packages now published at
  [aximcode/axl-sdk-releases](https://github.com/aximcode/axl-sdk-releases/releases).**
  The upstream development repo remains private; a dedicated
  public repo hosts the release artifacts so anyone can install
  without a GitHub account. Install URLs are version-agnostic via
  `/releases/latest/download/<file>`:

  ```bash
  curl -LO https://github.com/aximcode/axl-sdk-releases/releases/latest/download/axl-sdk.deb
  sudo apt install ./axl-sdk.deb
  ```

  Each release publishes `SHA256SUMS` alongside the .deb / .rpm /
  source tarball / tool tarballs. Use the versioned URL pattern
  `.../releases/download/v<ver>/<file>` to pin a specific version.
- **Pre-built UEFI tool tarballs** (`axl-sdk-tools-x64.tar.gz`,
  `axl-sdk-tools-aa64.tar.gz`) for USB-stick UEFI-shell use —
  extract to a FAT stick, boot, run with `--help`.
- **Source snapshots on the public repo** so `git clone` yields
  the latest release's source and GitHub's auto **Source code**
  archives are functional (not just the release-repo README).
- **Filenames cleaned up**: host-arch labels dropped from .deb
  and .rpm filenames (`axl-sdk.deb` / `axl-sdk.rpm`, not
  `axl-sdk_amd64.deb` / `axl-sdk.x86_64.rpm`) so the release
  page's only arch labels refer to UEFI target arch (x64 / aa64
  in the tool tarballs).

### Changed (breaking, pre-1.0)

- **Sleep / wait APIs consolidated in `<axl/axl-wait.h>`.**
  Removed the public busy-wait surface (`axl_stall` from
  `axl-sys.h`, `axl_spin_sleep` / `axl_spin_msleep` / `axl_spin_usleep`
  from `axl-time.h`) — the spin family had zero callers, and the
  one `axl_stall` caller (`tools/mkrd.c`) was a bug. Sub-millisecond
  hardware timing (e.g. AxlIpmi KCS) still uses the backend-internal
  `axl_backend_stall` — not exposed to SDK consumers.

  The CPU-idle sleep family (`axl_sleep`, `axl_msleep`, `axl_usleep`)
  moved from `<axl/axl-time.h>` to `<axl/axl-wait.h>` and is now
  implemented as thin void-return wrappers over `axl_wait_ms(NULL, ...)`.
  Ctrl-C now returns from sleep early (matching POSIX intuition);
  it does not auto-terminate the app. `axl-time.h` now contains
  only `axl_time_format` and `axl_time_get_ms`.

  Consumers must include `<axl/axl-wait.h>` for sleep APIs instead
  of `<axl/axl-time.h>`. Sources that use `#include <axl.h>` are
  unaffected.

- **AxlEvent promoted to a first-class struct; AxlCompletion
  collapsed into it.** The old `AxlCompletion` (wrapping an
  EFI_EVENT) and the `AxlEvent` typedef (thin `void *` handle) were
  structurally identical. They're now one primitive: `AxlEvent` is
  an opaque struct with signal/wait/reset/is_set state, and
  `AxlCancellable` is a typed contract layered on top. Migration:
  - `AxlCompletion` → `AxlEvent`
  - `axl_completion_new/free/signal/reset/wait/wait_timeout` →
    `axl_event_new/free/signal/reset/wait/wait_timeout`
  - `<axl/axl-completion.h>` → `<axl/axl-event.h>`
  - `axl_event_create/signal/close` (raw-handle trinity in
    `axl-loop.h`) removed. Use `AxlEvent` and pass
    `axl_event_handle(e)` to `axl_loop_add_event` where a handle is
    required. The raw typedef is now `AxlEventHandle` (public, in
    `axl-event.h`) and still flows through `axl_loop_add_event` for
    firmware-owned events (TCP completion tokens, etc.).
  - New fast-check: `axl_event_is_set(e)` reads a local flag without
    driving the loop.

- **Sync primitives relocated.** `axl-cancellable.{h,c}`,
  `axl-wait.{h,c}`, and the new `axl-event.{h,c}` now live in
  `src/event/` (with matching `include/axl/axl-event.h`). `src/util/`
  is reserved for env/path/time/hexdump/sys-style helpers.

- **Arena moved.** `src/task/axl-arena.c` → `src/mem/axl-arena.c`.
  No API change. Arenas are allocators, not task/offload primitives.

### Added

- **AxlIpmi diagnostics (ported from uefi-ipmitool debugging).**
  Brings over the three hard-learned diagnostic features the
  uefi-ipmitool project accumulated debugging Dell iDRAC on Nvidia
  Grace Arm64:
  - **Chunked SDR reads.** `axl_ipmi_sdr_get()` now fetches records
    in the Linux-ipmitool style — 5-byte header first, then body
    in 23-byte chunks. Full-record reads (BytesToRead=0xFF) produce
    60+ byte IPMI responses that force multi-part SSIF reads,
    which hang the Nvidia UEFI I2C driver + Dell iDRAC combo
    (uefi-ipmitool commit 8c6acdb). Keeps every response in a
    single SSIF block. Public signature is unchanged; callers get
    the full record transparently.
  - **BMC reset wrappers.** `axl_ipmi_bmc_cold_reset()` (App 0x02)
    and `axl_ipmi_bmc_warm_reset()` (App 0x03) exposed as typed
    functions. Surfaced as `ipmi mc reset cold|warm` on the tool.
  - **`axl_ipmi_probe(AxlIpmiProbe *out)`** library helper + `ipmi
    probe` subcommand. Snapshots which IPMI-related firmware
    protocols are present (EDKII, Dell, AMI DXE/SMM, Intel SM,
    Microsoft Project Mu, SMBus HC, I2C Master, Dell iDRAC),
    decodes SMBIOS Type 38, counts I2C Master handles, and does an
    end-to-end Get Device ID through whatever auto-detect picks.
    Indispensable when `axl_ipmi_session_new()` can't find a working
    transport on an unknown platform — mirrors uefi-ipmitool's
    `probe` feature (commits eb90045 / 99c1dad) but uses the
    library's backend + SMBIOS helpers instead of raw LocateProtocol
    boilerplate.
  - **10 new unit tests** (bmc cold/warm reset + 6-check SDR
    chunked-read scenario). Ratchet 1198 → 1208.
- **AxlIpmi polish: test runbook, fuzz target, Sphinx page,
  design-doc family section.** Closes out Phase B1:
  - `test/integration/test-ipmi.sh` — documented manual-hardware
    runbook. Builds the tool, optionally stages it onto a FAT32
    disk, and prints the six-step pass criteria (BMC-backed).
  - `test/fuzz/ipmi_fuzz.c` — libFuzzer target that overrides
    `axl_ipmi_raw()` at link time to feed the fuzzer's bytes as
    IPMI responses. Drives every typed wrapper + all three
    format helpers under ASan. 50k runs green; 131 cov / 144 ft
    reached on a small seed corpus. Added to `test/fuzz/Makefile`
    alongside `url_fuzz` and `json_fuzz`.
  - `docs/sphinx/modules/ipmi.rst` + `index.rst` — AxlIpmi gets
    its own page on axl.aximcode.com, pulling in
    `src/ipmi/README.md` plus Doxygen reference for
    `axl-ipmi.h`.
  - `docs/AXL-Design.md` — new "Platform Access Modules" section
    establishing the shared shape (auto-detect session, raw +
    typed API, transport vtable, backend hooks, dogfood tool)
    that AxlSmbios + AxlIpmi share and that AxlAcpi / AxlPci /
    AxlSpd will inherit.
  - Refactor side effect: `src/ipmi/axl-ipmi-cmd.c` dropped its
    `axl-ipmi-internal.h` include (and therefore the transitive
    backend-header pull). The cmd wrappers only ever needed the
    public types + allocator, and this makes the fuzz build
    dramatically simpler.
- **AxlIpmi — phase 7 (format helpers + ROADMAP).** Adds
  `src/ipmi/axl-ipmi-format.c` with three string-table lookups:
  `axl_ipmi_completion_code_string` covers every standard
  completion code from IPMI v2.0 Table 5-2 plus OEM / command-
  specific ranges; `axl_ipmi_sensor_type_string` covers sensor
  types 0x01–0x2C from Table 42-3; `axl_ipmi_entity_id_string`
  covers the common entity IDs from Table 43-13 plus OEM ranges.
  Wired into `tools/ipmi sensor` (column-aligned output with typed
  sensor + entity names) and `tools/ipmi raw` (CC byte shown with
  its description). `docs/ROADMAP.md` marks Phase B1 complete and
  adds a new "Phase B3: Platform Access follow-on modules" section
  with scoped AxlAcpi / AxlPci / AxlSpd entries (consumer tool,
  backend deps, and effort estimate for each).
- **`tools/ipmi` — stripped-down ipmitool-equivalent.**
  New UEFI tool exercising AxlIpmi end-to-end from the command line.
  Subcommands:
  - `ipmi info` — device ID + detected transport
  - `ipmi chassis status` / `chassis power on|off|cycle|reset|diag|soft`
  - `ipmi sel list` — System Event Log dump
  - `ipmi sdr list` — SDR repository entries
  - `ipmi sensor` — all Full/Compact sensors with raw readings
  - `ipmi fru list` — FRU 0 raw bytes, 16-byte rows
  - `ipmi raw <netfn> <cmd> [<hex>...]` — raw passthrough

  Uses AxlConfig for argument parsing and `AXL_AUTOPTR(AxlIpmiSession)`
  for RAII session cleanup. Output mirrors `ipmitool`'s layout closely
  enough to feel familiar but doesn't try to cover the full feature
  set — formatted sensor/entity/event strings are deferred until the
  format helpers ship (phase 7). Builds on both x64 and aa64; 9 tools
  are now built (was 8). Real-hardware smoke coverage comes via the
  manual `test-ipmi.sh` script against a live BMC.
- **AxlIpmi — phase 5 (typed command wrappers + callback transport).**
  Ten typed wrappers covering the commands a tool needs for
  `info` / `chassis` / `sel` / `sdr` / `sensor` / `fru` subcommands:
  `axl_ipmi_get_device_id`, `axl_ipmi_get_chassis_status`,
  `axl_ipmi_chassis_control`, `axl_ipmi_sel_info`,
  `axl_ipmi_sel_get_entry`, `axl_ipmi_sdr_info`, `axl_ipmi_sdr_get`,
  `axl_ipmi_get_sensor_reading`, `axl_ipmi_fru_info`,
  `axl_ipmi_fru_read`. Each builds the request per IPMI v2.0 spec,
  verifies the completion code, and decodes the response into a
  public `AxlIpmi*` struct using little-endian byte extractors.

  New `axl_ipmi_session_new_with_callback(kind, callback,
  user_data)` lets callers plug in a send-raw function pointer.
  Primary use is unit testing (exercise the wrappers with canned
  responses, no BMC hardware required) but it also opens the door
  to pluggable out-of-process transports (IPMI-over-LAN, test
  rigs) without baking them into auto-detect.

  **43 new unit tests** in `test/unit/axl-test-ipmi.c` (1155 → 1198
  baseline). Every typed wrapper gets a happy-path test plus two
  negative-path assertions: non-zero completion code and truncated
  response both correctly fail. Ratchet bumped to 1198.
- **AxlIpmi — phase 4 (EDKII + Dell vendor protocol dispatchers).**
  Adds `src/ipmi/axl-ipmi-edkii.c` and `-dell.c`, both resolving
  their protocol via `gBS->LocateProtocol` and forwarding
  `axl_ipmi_raw()` through the firmware-provided function pointers.
  EDKII uses the standard MdeModulePkg `IPMI_PROTOCOL` shape; Dell's
  proprietary protocol returns response data without a completion
  code, so the dispatcher synthesizes `CC=0x00` at `resp[0]` and
  shifts the vendor bytes up — callers see the same layout
  (`[CC, data...]`) regardless of transport.

  Auto-detect priority in `axl_ipmi_session_new()` is now:

      1. EDKII IPMI_PROTOCOL        (firmware-mediated; preferred)
      2. Dell EFI_IPMI_TRANSPORT    (vendor; Dell HW only)
      3. SMBIOS Type 38             (KCS or SSIF from iface byte)
      4. x86 default KCS            (0x0CA2 / 0x0CA3 last resort)

  Firmware-mediated transports handle platform quirks and reach
  BMCs on buses we can't enumerate directly, so they always win
  over direct physical access when both are available. All four
  transports plug into the same vtable, so `axl_ipmi_raw()` calls
  are identical downstream regardless of which transport the
  auto-detect landed on.
- **AxlIpmi — phase 3 (SSIF transport).** Adds
  `src/ipmi/axl-ipmi-ssif.c`: SMBus-based framing per IPMI v2.0
  Section 12, on top of the `axl_backend_smbus_*` hooks (which
  already handle the `EFI_SMBUS_HC_PROTOCOL` → `EFI_I2C_MASTER_PROTOCOL`
  fallback). Transport layer owns the protocol's timing hazards:
  60 ms inter-command delay after every completed transaction,
  5-retry write loop at 60 ms intervals, 10-retry read loop with
  exponential backoff starting at 60 ms. Multi-part
  write/read framing handles requests / responses beyond the 32-byte
  SMBus block limit (reads reassemble blocks prefixed with the
  sequence byte until the `0xFF` end marker arrives). Auto-detect
  in `axl_ipmi_session_new()` now picks SSIF when SMBIOS Type 38
  reports interface type 4; the I2C slave address is shifted out
  of the SMBIOS-encoded wire address before handoff. Cross-compiles
  on both X64 and AARCH64; 1155 unit tests still pass on both.
- **AxlIpmi — phase 2 (skeleton + KCS transport).**
  New public header `<axl/axl-ipmi.h>` with an opaque session type
  (`AxlIpmiSession`), transport enum, and the lowest-level raw
  command entry point:
  ```c
  AXL_AUTOPTR(AxlIpmiSession) ipmi = axl_ipmi_session_new();
  uint8_t resp[16];
  size_t  resp_len = sizeof(resp);
  axl_ipmi_raw(ipmi, 0x06, 0x01, NULL, 0, resp, &resp_len);
  ```
  Auto-detects the best available transport (Phase 2 covers
  SMBIOS Type 38 → x86 default KCS at `0x0CA2`/`0x0CA3`; SSIF,
  EDKII and Dell vendor protocols follow in later phases). The
  KCS transport is a polled FSM ported from uefi-ipmitool on top
  of the new `axl_backend_io_read8/write8` hooks. Module lives
  in `src/ipmi/`; see `src/ipmi/README.md` for the layout and
  transport priority table. Public header is pulled into
  `<axl.h>` so consumer apps can `#include <axl.h>` as usual.
  Typed command wrappers, unit tests, and `tools/ipmi.c` land
  in subsequent phases.
- **UEFI generator: normalize trailing `[]` flex arrays to `[1]`.**
  `scripts/generate-uefi-headers.py` rewrites `Name[]` →
  `Name[1]` in extracted struct members, matching EDK2's
  convention and sidestepping GCC's rejection of `[]` as the sole
  named member of a struct. Removes the standing hand-edit in
  `include/uefi/generated/media.h` that kept getting clobbered on
  every regeneration.
- **AxlIpmi prep: UEFI protocol types + backend I/O hooks.** New
  SMBus / I2C protocol extractions in the manifest
  (`EFI_SMBUS_HC_PROTOCOL`, `EFI_I2C_MASTER_PROTOCOL`, and
  supporting enums/structs), plus hand-written additions to
  `include/uefi/axl-uefi-extra.h` for `IPMI_PROTOCOL` (EDKII),
  `DELL_IPMI_TRANSPORT` (vendor-proprietary), and
  `SMBIOS_TABLE_TYPE38` (DMTF SMBIOS spec). Adds four new backend
  hooks to `src/backend/axl-backend.h`:
  `axl_backend_io_read8/write8` (inline asm on x86, `-1` on aa64),
  `axl_backend_smbus_read_block/write_block` (SMBus with I2C
  fallback, matching uefi-ipmitool's dual-backend pattern).

## 0.1.2 (2026-04-18)

### Removed

- **`axl_args_*` API** (`include/axl/axl-args.h`, `src/util/axl-args.c`)
  merged into `AxlConfig`. There is now a single descriptor type,
  `AxlConfigDesc`, which drives both runtime configuration and
  command-line parsing. Callers that used `axl_args_parse(argc, argv, opts)`
  switch to:
  ```c
  AxlConfig *cfg = axl_config_new(descs, NULL, NULL);
  axl_config_parse_args(cfg, argc, argv);
  ```
  with an `AxlConfigDesc` table in place of the old `AxlOpt` array.
  `axl_config_get_bool` / `_get` / `_get_multi` / `_pos` replace the
  corresponding `axl_args_*` getters. All 8 in-tree tools, the
  `args-demo` example (merged into `config-demo`), and the unit
  tests were migrated in the same commit.

### Added

- **`scripts/build-packages.sh`** mirrors what the release workflow
  does for one TLS variant — stages the SDK via `install.sh`, runs
  `fpm` for `.deb` + `.rpm`, and smoke-tests the RPM by extracting
  it and invoking the installed `axl-cc` against `examples/hello.c`.
  Useful for smoke-testing a release before tagging and for
  producing packages on machines without CI access. Packages advertise
  `Provides: axl-sdk-devel` so `dnf install axl-sdk-devel` resolves
  correctly on Fedora/RHEL (matches the muscle-memory Fedora
  convention for dev-only packages like `gnu-efi-devel`).

### Changed

- **SDK layout polished for lintian/rpmlint compliance.** Files that
  previously sat bare at the top of `<prefix>/lib/` have moved to
  properly namespaced subdirectories, matching what distro packaging
  tools expect:
  - `lib/<arch>/` → `lib/axl/<arch>/` (per-target-arch libs and objs).
  - `lib/elf_*_efi.lds` → `lib/axl/elf_*_efi.lds` (linker scripts).
  - `lib/axl.cmake` → `lib/cmake/axl/axl-config.cmake` (now findable
    via `find_package(axl REQUIRED)`).
  - `lib/{version,build-date,backend}` → `share/axl/{...}` (SDK
    metadata; arch-independent plain text belongs under `share/`).

  The `lib/pkgconfig/axl.pc` path is unchanged. All paths remain
  relocatable — pkg-config uses `${pcfiledir}`, axl.cmake uses
  `${CMAKE_CURRENT_LIST_DIR}`, and axl-cc uses `$(dirname "$0")`.
  The embedded axl-cc wrapper and axl-config.cmake were updated to
  resolve their files from the new locations.

  **Consumer impact:** existing CMake projects that did
  `include(/path/to/sdk/lib/axl.cmake)` must switch to
  `find_package(axl REQUIRED)` (or update the explicit path to
  `/path/to/sdk/lib/cmake/axl/axl-config.cmake`). No API changes;
  `axl_add_app()` and every flag/option are unchanged.
- **Release artifacts are now `.deb` and `.rpm` packages, not tarballs.**
  `.github/workflows/release.yml` uses `fpm` against an `install.sh`
  staging tree to produce two Debian packages (`axl-sdk` and
  `axl-sdk-tls`) and two RPMs per release, each bundling both x64
  and aa64 UEFI target libraries. Consumers install with
  `sudo apt install ./axl-sdk_*.deb` or
  `sudo dnf install ./axl-sdk-*.rpm` — no tarball extraction, no
  manual PATH setup. The per-arch `axl-sdk-{x64,aa64}-linux.tar.gz`
  artifacts are no longer produced; a single `git archive`
  `axl-sdk-<ver>-source.tar.gz` is attached for source builds. See
  `packaging/postinst.sh` for the minimal after-install hint.
  Contributors and users without a matching distro package can still
  run `./scripts/install.sh --prefix /opt/axl-sdk` to stage the
  same FHS layout locally.
- **AUTO_FREE + steal_pointer applied to three internal parsers.**
  `axl_http_parse_request_line`, `axl_http_parse_headers`, and
  `axl_json_parse` now use `AXL_AUTO_FREE` on their heap scratch
  buffers and `axl_steal_pointer(&p)` to transfer ownership on
  success. Eliminates repeated `axl_free(...)` calls on error
  paths and closes two latent leaks: a silent OOM in
  `axl_http_parse_request_line` (a query-string `axl_strndup`
  failure would previously return success with `*query = NULL`,
  indistinguishable from "no query present"), and a leak in
  `axl_http_parse_headers` if `axl_hash_table_replace` rejected
  an entry (the name/value buffers were not freed on that path).
  All 1155 unit tests and 62 HTTP integration tests still pass.

### Added

- **JSON5-lite parsing in `scripts/generate-uefi-headers.py`.** The
  UEFI manifest now accepts `//` line comments, `/* */` block
  comments, and trailing commas, so entries can carry inline "why"
  notes and a file header instead of cramming them into a `_comment`
  array at the top. File renamed from `scripts/uefi-manifest.json`
  to `scripts/uefi-manifest.json5`; old `_comment` array lifted out
  into a real header comment block at the top of the file. The
  loader is a ~50-line preprocessor in the generator (`_strip_json5`)
  that walks the text string-aware and feeds the stripped result to
  stdlib `json`. No pip dependencies added. The JSON5-lite grammar
  covers only comments and trailing commas — single-quoted strings,
  unquoted keys, and numeric extensions are **not** supported. All
  six in-tree references (`CLAUDE.md`, `scripts/build.sh`, three
  `docs/*` files) updated to the new filename. Generator output is
  byte-identical to pre-rename.
- **`axl_steal_pointer()` in `<axl/axl-macros.h>`.** GLib-style
  ownership-transfer helper that returns the pointed-to value and
  NULLs the source in one step. Designed to pair with `AXL_AUTOPTR`
  on constructor success paths — `return axl_steal_pointer(&foo);`
  hands the resource to the caller while disarming the cleanup
  attribute. Type-preserving via `__typeof__`, so the result is
  assignment-compatible with the caller's variable. Applied to
  `axl_http_client_new`, `axl_http_server_new`, and `axl_url_parse`
  in this release, replacing ~30 lines of manual cascading cleanup
  code with straight-line early returns. As a side effect,
  `axl_url_parse` now correctly reports OOM if the query-string
  `strdup` fails — previously that case silently returned success
  with a NULL query, indistinguishable from "no query present".
- **Fuzz harness scaffold under `test/fuzz/`.** Standalone host-side
  libFuzzer build (`clang -fsanitize=fuzzer,address`) with two
  initial targets: `url_fuzz` covering `axl_url_parse` and
  `json_fuzz` covering `axl_json_parse`. Parser sources compile
  directly against a tiny libc-backed shim (`fuzz_shim.c`) rather
  than the freestanding library, so they run under AddressSanitizer.
  Not wired into the default `make` target or CI — fuzzing is opt-in,
  and a nightly job with crash artifact upload is tracked separately.
  Seed corpora live in `test/fuzz/{url,json}_corpus/`; see
  `test/fuzz/README.md` for build and run instructions.
- **OOM fault injection for testing error paths.**
  `axl_mem_fail_next_alloc(N)` in `<axl/axl-mem.h>` arms the Nth
  subsequent allocation to return NULL without touching the backend.
  Because `axl_calloc`, `axl_realloc`, `axl_strdup`, and `axl_memdup`
  all route through `axl_malloc_impl`, one hook catches every
  allocation path. 26 new unit tests use it to exercise the silent
  OOM paths added during the April 2026 logging work — 13
  allocator-primitive tests in `test/unit/axl-test-mem.c` and 13
  container tests in `test/unit/axl-test-data.c`. Unit-test baseline
  1129 → 1155. The hook is gated on `AXL_MEM_DEBUG` and compiles to
  a no-op in release. See `src/mem/README.md` for usage details.
- **clang-tidy static analysis in CI**
  (`.github/workflows/ci.yml`). The `.clang-tidy` config enables
  `bugprone-*` and `clang-analyzer-*` minus five documented noisy
  checks, with `WarningsAsErrors: '*'`. 11 pre-existing findings
  fixed (including two real null-deref bugs in `axl-list.c` caught
  by `clang-analyzer-core.NullDereference`).

### Changed

- **Unit test baseline**: 1162 → 1129 → 1155 across the Unreleased
  window. The `test_args` removal dropped 33 assertions when
  `axl_args_*` was unified into `AxlConfig`; the OOM injection work
  added 26 new tests. Net: -7 from the 0.1.1 baseline, but with
  stronger coverage of error paths. HTTP integration tests
  unchanged at 62.

### Fixed

- `test_args`/`axl_args_*` surface removed cleanly — no lingering
  references in docs, Sphinx, Makefile, or `include/axl.h`.
- Two real null-deref bugs in `src/data/axl-list.c` `merge_sorted` /
  `merge_sorted_data` helpers: `head.next->prev = NULL` could
  dereference NULL when both inputs to the merge were empty. Guard
  added; caught by `clang-analyzer-core.NullDereference`.

## 0.1.1 — 2026-04-13

### Added

- Compile-time version macros in `include/axl/axl-version.h`:
  `AXL_VERSION_MAJOR`, `AXL_VERSION_MINOR`, `AXL_VERSION_PATCH`,
  `AXL_VERSION_STRING`, `AXL_VERSION_NUMBER`, and the
  `AXL_VERSION_AT_LEAST(major, minor, patch)` convenience macro.
  Consumers can now gate features on a specific AXL version at
  compile time.
- `lib/pkgconfig/axl.pc` installed with the SDK so host toolchains
  that don't use `axl-cc` can `pkg-config --cflags --libs axl`
  instead of hard-coding `-Iinclude -laxl`.
- `scripts/bump-version.sh` helper that atomically updates
  `VERSION` and `include/axl/axl-version.h` so the two files never
  drift. The Makefile runs `check-version` on every build and
  hard-errors on mismatch.

### Fixed

- **HTTP server cache `max_entries` is now enforced** via FIFO
  eviction using the existing `CachedResponse.timestamp_ms` field.
  0.1.0 stored the limit but never applied it, so long-running
  servers grew the cache without bound.
- **`axl_http_server_set_route_ttl(path, ttl_ms)` honors the path
  argument.** A per-server `path → ttl_ms` map is consulted at
  cache-store time and falls back to the server-wide default on
  miss. 0.1.0 silently updated the default and discarded the path.
- **`axl_http_server_cache_invalidate(prefix)` honors the prefix
  argument.** Uses `axl_hash_table_foreach_remove` with a
  predicate that skips the `METHOD ` token in the cache key and
  compares the path portion. NULL or empty prefix still clears
  the whole cache. 0.1.0 cleared the whole cache regardless of
  prefix.
- Pre-existing leak of `key_dup` on OOM paths in
  `src/net/axl-http-route.c` fixed incidentally during the
  hash-table return-value refactor.

### Changed

- `axl_hash_table_insert` and `axl_hash_table_replace` now return
  a tri-state `int`: `1` if a new entry was added, `0` if an
  existing entry was replaced, `-1` on allocation failure. 0.1.0
  returned `int` but only signaled `0` / `-1`, so callers could
  not distinguish "replaced" from "inserted new." Most call sites
  in the tree ignored the return and need no update; the one
  exception (`src/net/axl-http-route.c`) was updated in place.
  GLib's `g_hash_table_insert` uses a bool for this distinction,
  but GLib aborts on OOM — AXL recovers, which is why we need
  three states instead of two.

### Logging

- `axl_error` / `axl_warning` calls added to ~26 silent OOM
  failure paths across `src/mem/`, `src/data/`, `src/io/`,
  `src/net/`, and `src/util/`. Every AXL allocation failure now
  surfaces with the function name, requested size, and caller
  file:line.
- `axl_calloc` gained a `count * size` integer-overflow guard
  with its own log line before the multiplication.

### Refactoring (no behavior change)

- `src/data/axl-digest.c` (645 lines) split into per-algorithm
  files: `axl-digest-md5.c`, `axl-digest-sha1.c`,
  `axl-digest-sha256.c`, plus a shared `axl-digest-internal.h`.
  Adding new algorithms is now a single-file add.
- `src/net/axl-net-util.c` (1080 lines) split into five focused
  files: `axl-net-ping.c`, `axl-net-resolve.c`,
  `axl-net-interfaces.c`, `axl-net-addr.c`, `axl-net-dhcp.c`.
- `src/net/axl-tcp.c` (1160 lines) split into `axl-tcp-sync.c`
  and `axl-tcp-async.c` with shared struct and helpers in
  `axl-tcp-internal.h`.

### Tooling

- `.clangd` config at the repo root silences
  `UnusedIncludes` / `MissingIncludes` diagnostics so the editor
  stops flagging intentional umbrella includes like
  `axl-backend.h`.
- `compile_commands.json` regenerated via `bear -- make tests tools`
  to cover all refactored files. Gitignored per-dev.

### Tests

- 18 new HTTP integration assertions covering the three cache
  policy fixes (eviction, per-route TTL, prefix invalidation).
  HTTP integration goes from 44 to 62 passed; unit tests
  unchanged at 1162 on X64 and AARCH64.

## 0.1.0 — 2026-04-06

Initial public release. Core library ported from UdkLib
(uefi-devkit), native UEFI backend (GCC + ld + objcopy), and the
first GitHub release workflow.

### Modules

- **AxlLog** — structured logging with domains, levels, handlers
  (console, ring, file).
- **AxlData** — hash table (CHAR8 + CHAR16), dynamic array, string
  utilities, JSON parser, radix tree, ring buffer, message digests.
- **AxlUtil** — file I/O, path manipulation, SMBIOS, hex dump,
  time, argument parsing, environment, system info, NVRAM.
- **AxlLoop** — event loop with timers, idle dispatch, Ctrl-C
  handling.
- **AxlTask** — AP worker pool, arena allocator, buffer pool.
- **AxlNet** — TCP / UDP sockets, HTTP server with routing and
  middleware, HTTP client, URL parser, TLS via mbedTLS (optional).
- **AxlGfx** — Graphics Output Protocol, bitmap font, primitives.
