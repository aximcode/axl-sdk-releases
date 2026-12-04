/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-shell.h
    Locate and launch the real UEFI Shell as a foreground child, run lines
    through the Shell hosting this image, and ask that Shell what a command
    name resolves to (@ref axl_shell_which, the `which` tool's engine).

    Shell-specific policy over the generic foreground launcher
    @ref axl_image_run (`<axl/axl-image.h>`, the "run any blocking UEFI app
    and get its exit code" mechanism): find a `Shell.efi` across the
    conventional locations and run it with `-nostartup` (so a child Shell
    launched *from* `startup.nsh` doesn't re-run `startup.nsh` and recurse).
    For any *other* blocking app — a diagnostic tool, a vendor setup app, a
    recovery menu — call @ref axl_image_run directly with its path.

    Companion to @ref AxlConsoleMirror (the mirror wraps the console so a
    remote terminal can drive whatever runs in the foreground); this puts
    the real Shell there. `StartImage` blocks until the Shell exits.

    @code
    // Host a real Shell while a background HTTP server keeps serving,
    // pumped off a firmware timer (the resident-driver model):
    axl_loop_attach_driver(loop, 10);   // network pumped in the background
    int exit_code = 0;
    axl_shell_launch(&exit_code);        // blocks until the Shell exits
    axl_loop_detach_driver(loop);
    @endcode
**/

#ifndef AXL_SHELL_H
#define AXL_SHELL_H

#include <axl/axl-macros.h>
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief Locate a real `Shell.efi` and run it in the foreground.
 *
 * Searches for `Shell.efi` using @ref axl_driver_locate (the running
 * image's own directory, its `drivers/<arch>/`, and other mounted
 * volumes' `drivers/<arch>/`). When a consumer deploys the Shell to a
 * non-standard location (e.g. an ESP layout like `\\x64\\Shell.efi`),
 * call @ref axl_image_run with the explicit path and `"-nostartup"`.
 *
 * The Shell is started with the `-nostartup` load option so that, when
 * the launcher itself was started from `startup.nsh`, the child Shell
 * does not re-run `startup.nsh` and recurse. `StartImage` **blocks**:
 * this call returns only when the Shell exits.
 *
 * @return AXL_OK if a Shell was found, started, and has now exited
 *     (its exit code is reported in @p out_exit_code); AXL_ERR if no
 *     `Shell.efi` could be located or loaded.
 */
int
axl_shell_launch(
    int *out_exit_code  ///< [out] Shell's exit code (NULL allowed)
);

/**
 * @brief Launch the firmware-embedded UEFI Shell out of a Firmware Volume.
 *
 * The no-file-staged counterpart of @ref axl_shell_launch(): rather than
 * locating a `Shell.efi` file, it finds the platform's built-in UEFI Shell
 * — the EDK2 ShellPkg application, FILE_GUID
 * `EA4BB293-2D7F-4456-A681-1F22F42CD0BC` — in a readable Firmware Volume and
 * runs it in the foreground via @ref axl_image_run_fv_file. `StartImage`
 * **blocks**: this returns only when the Shell exits. Use it when a consumer
 * runs from the host firmware's own shell (e.g. mounted virtual media) with
 * no `Shell.efi` staged, or on a vendor firmware that embeds the Shell.
 *
 * Same `-nostartup` rationale as @ref axl_shell_launch applies; pass that
 * (or any Shell command line) via @p load_options, NULL for none. The
 * launched instance is a **fresh** Shell, not the parent the consumer may
 * itself have been started from (that parent is blocked in `StartImage` and
 * cannot be reattached) — same binary and capabilities.
 *
 * @p out_exit_code is set to 0 up front, so it reads 0 on every failure path.
 *
 * @return AXL_OK once the Shell has been started and exited (its exit code
 *     is in @p out_exit_code); AXL_ERR if no readable FV carries the Shell
 *     or it could not be loaded/started.
 */
int
axl_shell_launch_fv(
    const char *load_options,   ///< Shell command line (UTF-8), or NULL
    int        *out_exit_code   ///< [out] Shell's exit code (NULL allowed)
);

/**
 * @brief Run a shell command line and wait for it to complete.
 *
 * Public wrapper over the same shell-Execute bridge several AXL modules
 * already use internally (`axl-fs.c`'s alias mapping, `axl-ramdisk.c`'s
 * `map -r` advisory, `axl-sys.c`'s PATH reload): converts @p cmd from UTF-8
 * to UCS-2 and runs it via `EFI_SHELL_PROTOCOL.Execute` when the modern
 * UEFI Shell is hosting this image. On the old EFI 1.x shell (no
 * `EFI_SHELL_PROTOCOL`, only `SHELL_ENVIRONMENT`) it falls back to
 * `SHELL_ENVIRONMENT.Execute` on the shell-launched parent handle, so the
 * same call works on either shell — the fallback @ref axl_shell_kind()
 * distinguishes but a naive `LocateProtocol(EFI_SHELL_PROTOCOL)` misses
 * entirely.
 *
 * A Ctrl-C that ends the line does not end the caller (as POSIX `system(3)`;
 * see @ref axl_shell_execute_status, which also reports it); one already
 * pending for the caller stays pending.
 *
 * The command's own output goes wherever `Execute` sends it — the current
 * console, same as running it interactively. This call does not capture or
 * redirect it; embed a `>`/`>>a` redirect in @p cmd for that. It is a
 * different mechanism than capturing THIS image's own stdout (see
 * `axl_stream_set_stdout_tee` in `<axl/axl-stream.h>`).
 *
 * @return AXL_OK if the command was handed to a shell and executed
 *     (regardless of the command's own exit status, which is not
 *     surfaced -- @ref axl_shell_execute_status reports it, and whether
 *     the command ran at all); AXL_ERR if neither shell protocol is present (this image
 *     was not launched from a UEFI shell), @p cmd is NULL, or the UTF-8 to
 *     UCS-2 conversion failed.
 */
int
axl_shell_execute(
    const char *cmd   ///< shell command line (UTF-8)
);

/**
 * @brief What is known about a command line handed to the Shell.
 *
 * Zero is AXL_SHELL_OUTCOME_UNKNOWN, so a result nobody filled in never reads
 * as "ran, succeeded" -- the confusion this API exists to prevent.
 */
typedef enum {
    AXL_SHELL_OUTCOME_UNKNOWN = 0,  ///< the Shell cannot say whether it ran; `status` is only what it reported
    AXL_SHELL_OUTCOME_RAN,          ///< it ran; `status` is its exit status
    AXL_SHELL_OUTCOME_NOT_RUN       ///< the Shell did not run it (see @ref axl_shell_execute_status)
} AxlShellOutcome;

/**
 * @brief The result of @ref axl_shell_execute_status.
 */
typedef struct {
    AxlShellOutcome outcome;        ///< what is known about the run
    uint64_t        status;         ///< the status the Shell reported, as `%lasterror%` holds it: an internal
                                    ///< command's Shell status with the UEFI error bit (`goto` outside a script:
                                    ///< 0x800000000000000E), or an application's status as the Shell truncates it
                                    ///< to 32 bits -- so EFI_ABORTED from an app reads 0x15, and AXL's own entry
                                    ///< code narrows a negative int return (-1 is 0xFF)
    bool            nonest;         ///< the Shell ran the line itself (`nonesting` read `True`)
    bool            reset_ok;       ///< `%lasterror%` was reset to 0 before the line ran (see below)
    bool            status_written; ///< `Execute` wrote its StatusCode out-parameter
    uint64_t        execute_status; ///< `Execute`'s own return (a UEFI status)
    bool            interrupted;    ///< a Ctrl-C ended the line: the break was pending when `Execute`
                                    ///< returned, as an AXL program a Ctrl-C ended leaves it (taken here,
                                    ///< not left for the caller -- see below)
} AxlShellResult;

/**
 * @brief Run a Shell command line and report whether it ran, and its status.
 *
 * Runs @p cmd as @ref axl_shell_execute does -- the whole line through the
 * hosting Shell, so redirection, pipes, `%var%`, aliases and scripts behave
 * as typed at the prompt -- and fills @p out with what can be known about it.
 *
 * **Only a Shell started with `-nonest` can answer.** EDK2's default Shell
 * runs each `Execute` in a nested `Shell.efi`, which reports 0 for a command
 * that never ran and the bare load error for an image that would not load
 * (0x3 for a wrong-architecture `.efi` -- the same as an application
 * returning 3). There every result is AXL_SHELL_OUTCOME_UNKNOWN with
 * `status` holding what was reported. The EFI 1.x shell reports the command's
 * status and a dispatch failure through one value, so nothing there can be
 * separated: UNKNOWN, with `status` and `execute_status` 0, and AXL_OK even
 * when its `Execute` failed. The
 * Shell's `nonesting` variable is read on every call, so `set nonesting
 * False` makes later calls nested.
 *
 * In a `-nonest` Shell the line runs in that Shell, and its `%lasterror%` is
 * read back afterwards. That variable cannot be written, so it is first reset
 * to 0 by a `cd .` whose console output is discarded -- skipped, and
 * `reset_ok` false, when there is no current directory or an alias named `cd`
 * exists; and `reset_ok` is false too if it does not read 0 afterwards (the
 * current directory was removed). The reset touches the current directory's
 * filesystem once per call. Then:
 *
 * | the Shell                                                     | outcome | status        |
 * |---------------------------------------------------------------|---------|---------------|
 * | wrote a status, `Execute` succeeded                           | RAN     | that status   |
 * | wrote a status WITH the UEFI error bit, `Execute` failed (a failing script-only command: `goto` outside a script) | RAN | that status |
 * | wrote a status WITHOUT the error bit, `Execute` failed (an image that would not load: wrong architecture, corrupt, refused) | NOT_RUN | the load error |
 * | wrote nothing, `Execute` failed (a malformed redirection, an unmapped drive, out of resources) | NOT_RUN | `%lasterror%` |
 * | wrote nothing, reset not OK (or `%lasterror%` unreadable)      | UNKNOWN | `%lasterror%`, or 0 if unreadable |
 * | wrote nothing, `%lasterror%` is 0xE (no such command, file or `.efi`; a directory) | NOT_RUN | 0xE |
 * | wrote nothing otherwise (a script, a pipe, a drive change, a comment line) | RAN | `%lasterror%` |
 *
 * The 0xE row cannot tell a line that never ran from a script or pipe whose
 * LAST status was 0xE -- a final command not found, an application returning
 * 14, `exit /b 14`. Those read NOT_RUN: the error is in the safe direction, a
 * failure reported and never a success invented.
 *
 * **A Ctrl-C that ends the line is the line's, as in POSIX `system(3)`.** An
 * AXL program a Ctrl-C ended hands the Shell's break back as it exits, so a
 * script running it stops; left there, it would end this caller too (an
 * agent serving many lines would quit on one line's Ctrl-C). So it is taken
 * here and reported: `interrupted` true. A break already pending before the
 * call is the caller's own: set aside while the line runs, and pending again
 * when this returns. Not every interrupted line can be told: when the Shell's
 * script runner consumed the break itself (a script stopped between two
 * lines), or the program the Ctrl-C ended does not hand it back (one that is
 * not AXL, or an AXL one whose handler did not call axl_signal_reraise()),
 * the line reads as if it finished -- RAN, with the last completed command's
 * status, often 0 -- and `interrupted` is false. In a nested Shell the line's
 * program hands the break to that inner Shell, so nothing is reported; but
 * there a real keystroke can reach this caller's Shell too, and then
 * `interrupted` is true for whatever line ran.
 *
 * **`exit` is refused** (AXL_DENIED, nothing run): a line whose first word is
 * `exit` as the Shell parses that word -- quoted, partly quoted (`ex"it"`) or
 * escaped (`e^xit`) -- or an alias for it. In a `-nonest`
 * Shell it would end the Shell hosting the caller -- and before that cut every
 * later script short -- while reporting status 0. Only the first word is
 * checked, before the Shell expands it: an `exit` later in a pipe, in a
 * script the line runs, or a `%var%` holding `exit` still runs. Measured
 * (both arches): the line reports RAN 0, every later script stops after
 * its first line still reporting RAN 0, and the Shell exits when the caller
 * returns -- nothing undoes it. A caller running lines it did not write (an
 * agent, `sshd` exec) must detect it afterwards: `tools/agent.c` runs a
 * canary script after each line (sets a variable to 1, then 2: reading 1
 * means only the first line ran).
 *
 * An empty or all-whitespace @p cmd is refused too: a nested Shell handed one
 * starts an interactive session, which runs `startup.nsh` again.
 *
 * @return AXL_OK when the Shell was asked (read @p out for what happened);
 *     AXL_DENIED, with @p out untouched, if @p cmd is an `exit` (the line
 *     itself is refused, so a caller serving others can say so); AXL_ERR,
 *     with @p out untouched, if @p cmd or @p out is NULL, @p cmd is empty or
 *     whitespace, the UTF-8 to UCS-2 conversion failed, or no Shell hosts
 *     this image.
 */
AXL_WARN_UNUSED int
axl_shell_execute_status(
    const char     *cmd,   ///< shell command line (UTF-8)
    AxlShellResult *out    ///< [out] what is known about the run
);

/**
 * @brief Where a real UEFI Shell can be found, without launching it.
 *
 * The availability query behind @ref axl_shell_launch / @ref
 * axl_shell_launch_fv — lets a consumer surface "is a shell available, and
 * from where" (e.g. enable a remote Terminal) without paying a blocking
 * launch.
 */
typedef enum {
    AXL_SHELL_NONE = 0,   ///< neither a file nor a firmware-embedded Shell found
    AXL_SHELL_FILE,       ///< a `Shell.efi` file is locatable (launch via axl_shell_launch)
    AXL_SHELL_FIRMWARE    ///< no file, but a readable FV embeds the Shell (launch via axl_shell_launch_fv)
} AxlShellSource;

/**
 * @brief Report where a real UEFI Shell can be launched from.
 *
 * Checks for a staged `Shell.efi` first (the @ref axl_shell_launch search
 * path) and, failing that, for the ShellPkg Shell in a readable Firmware
 * Volume (the @ref axl_shell_launch_fv search). The file path is preferred
 * because it is the cheaper launch and matches a consumer's own staged copy.
 *
 * Read-only: it walks the firmware volumes and mounted volumes but loads
 * nothing and has no side effects. The walk is not free (it touches mounted
 * filesystems), so a consumer polling it for a UI flag should cache the
 * result rather than call it on every refresh.
 *
 * @return `AXL_SHELL_FILE` if a `Shell.efi` file is locatable;
 *     `AXL_SHELL_FIRMWARE` if no file exists but the firmware embeds the
 *     Shell in a readable FV; `AXL_SHELL_NONE` if neither is available.
 */
AxlShellSource
axl_shell_locate(void);

/**
 * @brief Every place a real UEFI Shell is available, reported independently.
 *
 * The richer companion to @ref AxlShellSource "AxlShellSource": where that enum collapses to
 * a single file-first verdict — a locatable `Shell.efi` file *masks* the
 * firmware-embedded Shell entirely — this reports each source on its own, so
 * a consumer with an FV-first policy (launch the firmware Shell by default,
 * fall back to a file only where the firmware carries none) can see and
 * prefer the FV even when a foreign `Shell.efi` also happens to exist.
 *
 * `fv` is exactly `fv_count > 0`; the count is how many of the known
 * Shell FV file GUIDs matched a readable Firmware Volume (most firmware
 * carries one, so 0 or 1 is typical).
 */
typedef struct {
    bool     file;              ///< a `Shell.efi` file is locatable (launch via @ref axl_shell_launch)
    char     file_path[256];    ///< path to that file; empty string ("") unless `file`
    bool     fv;                ///< a readable Firmware Volume embeds the Shell (launch via @ref axl_shell_launch_fv)
    uint32_t fv_count;          ///< how many known Shell FV file GUIDs matched a readable FV; `fv` == (`fv_count` > 0)
} AxlShellSources;

/**
 * @brief Report every source a real UEFI Shell can be launched from.
 *
 * Unlike @ref axl_shell_locate (file-first, single verdict), this fills
 * @p out with each source independently — a staged `Shell.efi` file (with
 * its path) AND the firmware-embedded FV Shell (with a match count) — so an
 * FV-first consumer can prefer the firmware Shell without the file masking
 * it. Finding *nothing* is still a successful query: @p out is all-zero
 * (`file` / `fv` false, `fv_count` 0, `file_path` empty) and the call
 * returns `AXL_OK`.
 *
 * Read-only: it walks the firmware volumes and mounted volumes but loads
 * nothing and has no side effects — the same walk (and cost) as
 * @ref axl_shell_locate, so a consumer polling it for a UI flag should cache
 * the result rather than call it on every refresh.
 *
 * @return `AXL_OK` once the query completes (even if no Shell is
 *     available anywhere); `AXL_ERR` only if @p out is NULL.
 */
AXL_WARN_UNUSED int
axl_shell_sources(
    AxlShellSources *out   ///< [out] filled with each available Shell source
);

/**
 * @brief Which command shell, if any, is hosting this image.
 *
 * Distinct from @ref AxlShellSource (where a shell could be *launched*
 * from): this reports the shell *currently present in the firmware*, by
 * the protocol it publishes. It is the single branch point for
 * shell-dependent behavior that differs between the modern EDK2 shell and
 * the old EFI 1.x shell — e.g. whether a programmatic map injection
 * (`SetMap`) will be honored.
 */
typedef enum {
    AXL_SHELL_KIND_NONE = 0,  ///< no shell protocol present (BDS, a driver, or minimal firmware)
    AXL_SHELL_KIND_UEFI,    ///< the modern EDK2 UEFI Shell 2.x — `EFI_SHELL_PROTOCOL` is present
    AXL_SHELL_KIND_EFI_1X   ///< the old EFI 1.x shell (EFI Toolkit "newshell") — `SHELL_ENVIRONMENT`/`SHELL_INTERFACE` is present
} AxlShellKind;

/**
 * @brief Detect which command shell is hosting the running image.
 *
 * Probes, in order: `EFI_SHELL_PROTOCOL` (→ @ref AXL_SHELL_KIND_UEFI); then
 * the EFI 1.x `SHELL_ENVIRONMENT` global protocol or the `SHELL_INTERFACE`
 * protocol on this image's own handle (→ @ref AXL_SHELL_KIND_EFI_1X);
 * otherwise @ref AXL_SHELL_KIND_NONE. The modern shell is checked first
 * because a modern shell never publishes the legacy GUIDs, so the order is
 * unambiguous.
 *
 * Read-only: a couple of `LocateProtocol`/`HandleProtocol` lookups, no
 * side effects. The result reflects the firmware at call time; it does not
 * change over a boot, so a caller may cache it.
 *
 * @return the hosting shell's @ref AxlShellKind.
 */
AxlShellKind
axl_shell_kind(void);

/**
 * @brief What a command name resolves to in the UEFI Shell.
 *
 * One kind per answer the Shell's own lookup can give, in the order it tries
 * them (see @ref axl_shell_which). There is no zero member: a match nobody
 * filled in is no kind at all.
 */
typedef enum {
    AXL_SHELL_CMD_INTERNAL = 1, ///< a command built into the Shell (`cd`, `ls`)
    AXL_SHELL_CMD_DYNAMIC,      ///< a command a driver added (EFI_SHELL_DYNAMIC_COMMAND_PROTOCOL); the Shell runs it as a built-in
    AXL_SHELL_CMD_ALIAS,        ///< an alias; `value` is what replaces the command word
    AXL_SHELL_CMD_DRIVE,        ///< `NAME:`, a change of current directory to a mapping the Shell has
    AXL_SHELL_CMD_SCRIPT,       ///< a file whose path ends in `.nsh` (any case), which the Shell runs as a script; `value` is its path
    AXL_SHELL_CMD_APPLICATION   ///< any other file, which the Shell loads as an application (and fails to, if it is none); `value` is its path
} AxlShellCmdKind;

/**
 * @brief One way the Shell can resolve a command name.
 */
typedef struct {
    AxlShellCmdKind  kind;   ///< which answer the lookup gave
    const char      *value;  ///< ALIAS: the alias's value, verbatim; SCRIPT and APPLICATION: the full path
                             ///< (`FS0:\efi\tools\x.nsh`); INTERNAL, DYNAMIC and DRIVE: NULL. Points into
                             ///< the same allocation as the array
} AxlShellMatch;

/** @brief axl_shell_which() flag: report every match, not only the first. */
#define AXL_SHELL_WHICH_ALL  0x1u

/**
 * @brief What the UEFI Shell runs for a command name, and what that shadows
 *     -- `which` / Windows `where` for the Shell.
 *
 * Fills @p matches with the ways @p name resolves, in the order the Shell
 * tries them; the FIRST is what the Shell runs for a command line whose
 * command word is @p name. Without #AXL_SHELL_WHICH_ALL the lookup stops
 * there (one match); with it, it carries on and reports every later match --
 * the ones the first shadows. The lookup is the HOSTING shell's
 * (@ref axl_shell_kind): the UEFI Shell's is below, Dell's custom Shell
 * changes one step of it, and the EFI 1.x shell's differs throughout (both
 * follow). On the UEFI Shell the order is EDK2 ShellPkg's (stable202611:
 * Application/Shell/Shell.c, Library/UefiShellLib/UefiShellLib.c):
 *
 * 1. **A built-in.** RunShellCommand -> GetOperationType asks
 *    ShellCommandIsCommandOnList first: the internal commands, then the
 *    dynamic ones. Built-ins beat aliases: ShellSubstituteAliases expands an
 *    alias only for a name that is not a built-in.
 * 2. **An alias** (EFI_SHELL_PROTOCOL.GetAlias, case-insensitive). Its value
 *    replaces the command word; the rest of the line is kept. There is ONE
 *    alias pass: the first word of the value is then looked up as a
 *    built-in, a drive or a file, never as an alias again -- so passing it
 *    back to this function is not the same lookup when it names an alias.
 * 3. **A drive change**: a name that ends in its only `:` (`fs1:`) is never
 *    a file. It matches when the Shell has that mapping (any mapping: the
 *    Shell changes to `blk0:` too, then finds no directory there); otherwise
 *    the Shell reports an error and nothing matches. A name ending in `:`
 *    with another `:` before it is invalid to the Shell and matches nothing.
 * 4. **A file** (ShellFindFilePathEx with ".NSH;.EFI"). The EXTENSION loop
 *    is outermost: @p name itself is looked for everywhere first, then
 *    @p name + ".NSH" everywhere, then @p name + ".EFI" everywhere -- so a
 *    `x.nsh` anywhere on the path beats a `x.efi` in the current directory.
 *    "Everywhere" is, in order: @p name itself (relative to the current
 *    directory; a full path when it holds a `:`), the current directory,
 *    then each entry of the Shell's `path` variable in order (a relative
 *    entry, like the default `.\efi\tools\`, relative to the current
 *    directory). The `path` pass drops a leading `\` from @p name before
 *    each entry, as EDK2 does, so `\x` is the current volume's root `\x` but
 *    also `<entry>\x` (and a name with several leading `\` loses one more
 *    per entry, as there). With no current directory the passes that need
 *    one drop out. An empty `path` entry is skipped: EDK2 reads the byte
 *    before it there, which no defined answer follows. A directory never
 *    matches. Nor, by AXL's choice, do the Shell's pseudo-files `nul` and
 *    `null`: the Shell opens them without a filesystem, so it would "find"
 *    one as typed and then fail to load it. Names compare as the filesystem
 *    compares them: FAT ignores case, a virtio-fs share of a Linux directory
 *    does not -- and the Shell appends ".NSH"/".EFI" in upper case, so there
 *    a lower-case `x.efi` is not found as `x`.
 *
 * A file is reported once, at its first place in that order: the @p name
 * pass and the current-directory pass reach the same file for a relative
 * @p name, as do two `path` entries naming one directory. Its `value` is
 * AXL's normal form of the path, not the string the Shell composed: the
 * mapping as the place that found it spells it (the current directory's,
 * for a relative candidate), then the path as the filesystem stores it
 * (stored case, `.` and `..` resolved).
 *
 * **Dell's custom UEFI Shell** (`DellShel.efi`, built from ShellPkg; told by
 * its `DellConfig` command, built in or dynamic) looks up in the same order,
 * but with its `ExecuteAnyFile` option off -- the default -- it runs a file
 * found as typed only when @p name ends in `.efi` or `.nsh` (any case). So the
 * @p name pass of step 4 matches nothing else: `x` never matches a file
 * named `x` (the lookup goes on to `x.NSH` and `x.EFI`), and `x.txt` goes on
 * to `x.txt.NSH`. `DellConfig +ExecuteAnyFile` lifts that for the session,
 * but an application cannot see it: every Execute runs a nested Shell that
 * starts with the default options, so the lookup always assumes the default
 * -- and in a session where that option was turned on, the answer for a
 * name not ending in `.efi`/`.nsh` is wrong (that Shell runs `x` itself).
 *
 * **The EFI 1.x shell** (#AXL_SHELL_KIND_EFI_1X: SHELL_ENVIRONMENT and no
 * EFI_SHELL_PROTOCOL). The order is the EDK Shell's (EdkShellPkg,
 * Edk-Dev-Snapshot-20100527, shellenv/), checked against it and against its
 * binary; the EFI Toolkit's shell it descends from is assumed to match, and
 * was checked against neither:
 *
 * 1. **An alias**, substituted when the line is parsed (exec.c
 *    SEnvStringToArg), before anything else -- read from the shell's alias
 *    variables, the name compared without case. One level, as on the UEFI
 *    Shell. The shell's `alias` command refuses an internal command's name,
 *    so an alias does not shadow a built-in in practice.
 * 2. **A drive change** (exec.c SEnvDoExecute): a name that ends in `:` and
 *    does not start with one, alone on its line. It matches when the shell
 *    has the mapping; otherwise the shell reports an invalid mapping and
 *    looks no further, so nothing matches.
 * 3. **A built-in** (cmddisp.c SEnvGetCmdDispath, case-insensitive). This
 *    shell has no dynamic commands and no GetHelpText; the probe runs the
 *    shell's own `help NAME` through SHELL_ENVIRONMENT.Execute, which
 *    succeeds for a registered command only (help.c) -- by running it as
 *    `NAME -?`, which every EDK Shell command answers with its help. Only a
 *    name of letters, digits and `_`, or `?` itself, is probed (any other
 *    `help` argument is a pattern or a flag). `help` hides `else`, `endif`,
 *    `endfor`, `_load_defaults` and `_this_is_not_a_useful_command`
 *    (help.c InvalidCmd), so those five are reported built-in unprobed. A
 *    command another driver added (AddCmd) that fails `-?` is missed, and
 *    one that ignores `-?` is RUN by the probe.
 * 4. **A file** (exec.c SEnvLoadImage). The DIRECTORY loop is outermost:
 *    the current directory, then each entry of `path` in order (an empty
 *    entry skipped); in each, @p name + ".efi" and then @p name + ".nsh"
 *    -- so a `x.nsh` in the current directory beats a `x.efi` on the path,
 *    and in one directory `x.efi` beats `x.nsh`. A name not ending in
 *    `.efi` or `.nsh` is never tried as typed; a typed `x.efi` is tried as
 *    `x.efi` and then as `x.efi.nsh`, a typed `x.nsh` only as itself (the
 *    endings compared without case; the ones appended are lower case).
 *    A `.efi` candidate counts only with a PE header (DOS `MZ`, `PE\0\0`,
 *    a PE32 or PE32+ optional header, as LibGetImageHeader checks);
 *    without one the shell passes over it to the `.nsh`. With one it ends the search, whatever the machine type -- the
 *    shell then refuses a foreign one, but that is what it tries to run. A
 *    name holding `:` or `\` searches only its own directory -- everything
 *    up to the last of them: `fs1:x` in fs1's current directory, `\tools\x`
 *    in `\tools` -- and finds nothing when it ends in one of them or is
 *    `:x` (that `:` both first and last). A name holding `/` finds nothing:
 *    the shell does not split on it, and FAT refuses it in a name. A
 *    directory never matches.
 *
 * **How a built-in is told.** A dynamic command is found exactly, by its
 * protocol's CommandName, as the Shell finds it, and is reported once, as
 * DYNAMIC, even if an internal command shares its name (the probe below is
 * then not made). An internal command cannot
 * be listed by an application, so the probe is EFI_SHELL_PROTOCOL.
 * GetHelpText, which answers from a registered command's own help before
 * anything else (ProcessManFile -> ShellCommandGetCommandHelp). Its answer
 * alone is not proof: for any OTHER name it goes on to answer from a
 * `NAME.man` file on the path (or at the root of the Shell's volume) and
 * from the HII help of a `NAME.efi` it loads -- so an application shipping
 * its manual page would read as a built-in. A name is therefore internal
 * only when GetHelpText answers for `NAME` AND its answer for `.\NAME` --
 * which no registered command matches, but which reaches the same files,
 * since only a manual page's leading path is ignored when its title is
 * matched -- is absent or different. What that can get wrong:
 * - An internal command is missed when it has no help text (a third-party
 *   Shell's, or one whose title does not name it), or when its help is
 *   byte-for-byte a `NAME.man` beside it.
 * - An application is taken for an internal command if a filesystem does
 *   not resolve `.` in a path (FAT and virtio-fs both do), or the extra
 *   `.\` takes the path past a length limit the plain one fits.
 * - A name ending in `.efi` (any case), or holding `\`, `/` or `:`, cannot
 *   be probed -- GetHelpText answers for `ls.efi` with the help of `ls` --
 *   and is never reported internal.
 * - Caution on a Shell built below support level 3: its level-1 commands
 *   (`for`, `goto`, `exit`, ...) register no help, and a DEBUG build of
 *   that Shell ASSERTs when asked for it, as its own `help for` does.
 *
 * **Not read-only.** On the UEFI Shell nothing is run and no variable or
 * file is written, but the probe may LOAD (never start) a `NAME.efi` from
 * the path to read its HII help, as the Shell's `help NAME` does, up to twice
 * per name; it is unloaded again. Loading measures the image into the TPM,
 * applies Secure Boot policy, and installs and removes an HII package list.
 * Telling Dell's Shell apart asks the same probe about `DellConfig`, on any
 * UEFI Shell, once, when a file found as typed needs the rule above. On the
 * EFI 1.x shell the probe RUNS `help NAME`, which runs a built-in as
 * `NAME -?`; its output is discarded.
 *
 * @return AXL_OK with @p matches holding @p count (1 or more) matches;
 *     AXL_NOT_FOUND when nothing matches (@p matches NULL, @p count 0);
 *     AXL_UNSUPPORTED when no shell hosts the caller (neither
 *     EFI_SHELL_PROTOCOL nor SHELL_ENVIRONMENT); AXL_INVALID when an
 *     argument is NULL, @p flags holds an unknown bit, or @p name is empty or
 *     holds a blank (a quoted command word can, but is not supported here);
 *     AXL_NO_RESOURCES when memory ran out. On any failure @p matches is NULL
 *     and @p count 0, so freeing unconditionally is safe. The result is ONE
 *     allocation: release it with axl_free(*matches).
 */
AXL_WARN_UNUSED int
axl_shell_which(
    const char     *name,     ///< the command word as the Shell's parser hands it over (UTF-8): `x`, `x.efi`, `fs0:\tools\x`, `fs1:`
    uint32_t        flags,    ///< 0, or #AXL_SHELL_WHICH_ALL
    AxlShellMatch **matches,  ///< [out] the matches, first = what the Shell runs; one axl_free() releases all
    size_t         *count     ///< [out] how many
);

#ifdef __cplusplus
}
#endif

#endif /* AXL_SHELL_H */
