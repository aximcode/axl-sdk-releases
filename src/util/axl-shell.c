/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-shell.c
    Launch a real UEFI Shell as a foreground child image.

    Shell *policy* over the generic foreground launcher: locate a
    `Shell.efi` (the EDK2 ShellLauncher search) and run it via
    @ref axl_image_run with the `-nostartup` convention — so a child Shell
    started *from* `startup.nsh` does not re-run `startup.nsh` and recurse
    back into the launcher. The generic "run a blocking UEFI app and get
    its exit code" mechanism is `axl_image_run` (`<axl/axl-image.h>`); this
    is just the Shell-specific wrapper around it.
**/

#include <axl/axl-shell.h>
#include <axl/axl-image.h>
#include <axl/axl-driver.h>
#include <axl/axl-sys.h>     /* AxlGuid, AXL_GUID */
#include <axl/axl-log.h>
#include <axl/axl-str.h>     /* axl_utf8_to_ucs2 */
#include <axl/axl-mem.h>     /* axl_free */
#include "../backend/axl-backend.h"   /* axl_bs() (gBS) + UEFI types/GUIDs; axl_backend_shell_execute */
#include "../fv/axl-fv-internal.h"
#include "../fs/axl-fs-internal.h"   /* axl_fs_path_canonical, AXL_FS_REL_MAX */
#include <axl/axl-env.h>     /* axl_getenv */
#include <axl/axl-string.h>  /* axl_asprintf */
#include <axl/axl-fs.h>      /* axl_file_info */

AXL_LOG_DOMAIN("shell");

extern EFI_HANDLE gImageHandle;   /* set by the runtime at startup */

/* Well-known UEFI Shell FFS file name GUIDs to look for in firmware
   volumes, in search-preference order:
   1. gUefiShellFileGuid — the GUID EDK2 platform FDFs (OVMF, AAVMF, most
      vendor firmware) name the embedded Shell FV file with. Empirically the
      one OVMF/AAVMF carry.
   2. ShellPkg Shell.inf FILE_GUID — what a firmware that embeds the Shell
      *module* directly (not via gUefiShellFileGuid) names it; also the
      FILE_GUID a standalone Shell.efi binary carries. */
static const AxlGuid SHELL_FV_GUIDS[] = {
    AXL_GUID(0x7C04A583, 0x9E3E, 0x4F1C,
             0xAD, 0x65, 0xE0, 0x52, 0x68, 0xD0, 0xB4, 0xD1),
    AXL_GUID(0xEA4BB293, 0x2D7F, 0x4456,
             0xA6, 0x81, 0x1F, 0x22, 0xF4, 0x2C, 0xD0, 0xBC),
};
#define SHELL_FV_GUID_COUNT (sizeof(SHELL_FV_GUIDS) / sizeof(SHELL_FV_GUIDS[0]))

int
axl_shell_launch(
    int *out_exit_code
    )
{
    char path[256];
    if (axl_driver_locate("Shell.efi", path, sizeof(path)) != AXL_OK) {
        axl_debug("shell launch: Shell.efi not found");
        if (out_exit_code != NULL) {
            *out_exit_code = 0;
        }
        return AXL_ERR;
    }
    /* -nostartup: the launcher is typically itself started from startup.nsh;
       without this the child Shell would re-run startup.nsh and recurse. */
    return axl_image_run(path, "-nostartup", out_exit_code);
}

int
axl_shell_launch_fv(
    const char *load_options,
    int        *out_exit_code
    )
{
    if (out_exit_code != NULL) {
        *out_exit_code = 0;
    }
    /* Try each known Shell file GUID in turn. axl_image_run_fv_file returns
       AXL_ERR when the GUID isn't carried by any readable FV (move on to the
       next); on the first one that loads it StartImages the Shell, blocks
       until it exits, and returns AXL_OK. */
    for (size_t i = 0; i < SHELL_FV_GUID_COUNT; i++) {
        if (axl_image_run_fv_file(&SHELL_FV_GUIDS[i], load_options,
                                  out_exit_code) == AXL_OK) {
            return AXL_OK;
        }
    }
    axl_debug("shell launch_fv: no firmware-embedded Shell in a readable FV");
    return AXL_ERR;
}

int
axl_shell_execute(
    const char *cmd
    )
{
    if (cmd == NULL) {
        return AXL_ERR;
    }
    unsigned short *ucs2 = axl_utf8_to_ucs2(cmd);
    if (ucs2 == NULL) {
        return AXL_ERR;
    }
    int rc = axl_backend_shell_execute(ucs2);
    axl_free(ucs2);
    return rc;
}

/* The Shell's "not found" status (SHELL_NOT_FOUND), as %lasterror% holds it. */
#define SHELL_LASTERROR_NOT_FOUND 0xEu
#define UEFI_ERROR_BIT            0x8000000000000000ULL

static const char *
skip_blanks(
    const char *s
    )
{
    while (*s == ' ' || *s == '\t') {
        s++;
    }
    return s;
}

/* Copy @p line's first word into @p out as the Shell parses it
   (GetNextParameter): it ends at a blank outside quotes, every unescaped `"`
   is dropped wherever it stands, and `^` takes the next character literally --
   so `"exit"`, `ex"it"` and `e^xit` are all exit, and `"exit"5` is exit5.
   Empty when there is none. No `@` handling: that prefix is a script's, and
   Execute runs neither `@x` nor `@ x` (measured: both not found). */
static void
first_word(
    const char *line,
    char       *out,
    size_t      out_size
    )
{
    line = skip_blanks(line);
    bool   quoted = false;
    size_t n      = 0;
    for (; *line != '\0'; line++) {
        if (*line == '^' && line[1] != '\0') {
            line++;                       /* the escaped character, as itself */
        } else if (*line == '"') {
            quoted = !quoted;
            continue;
        } else if (!quoted && (*line == ' ' || *line == '\t')) {
            break;
        }
        if (n + 1 < out_size) {
            out[n++] = *line;
        }
    }
    out[n] = '\0';
}

/* The UTF-8 value of a Shell alias, or NULL; caller frees. */
static char *
alias_value(
    const char *name
    )
{
    unsigned short *w = axl_utf8_to_ucs2(name);
    if (w == NULL) {
        return NULL;
    }
    char *value = NULL;
    int   rc = axl_backend_shell_alias(w, &value);
    axl_free(w);
    return rc == AXL_OK ? value : NULL;
}

/* `exit`, typed or behind an alias: in a -nonest Shell it ends the Shell
   hosting the caller while reporting 0. */
static bool
is_exit(
    const char *line
    )
{
    char word[64];
    first_word(line, word, sizeof(word));
    if (axl_strcasecmp(word, "exit") == 0) {
        return true;
    }
    if (word[0] == '\0') {
        return false;
    }
    char *alias = alias_value(word);
    if (alias == NULL) {
        return false;
    }
    char target[64];
    first_word(alias, target, sizeof(target));
    axl_free(alias);
    return axl_strcasecmp(target, "exit") == 0;
}

/* A Shell variable read as a hex number ("0xE"); false when unset or not a
   number. */
static bool
shell_env_hex(
    const unsigned short *name,
    uint64_t             *out
    )
{
    const unsigned short *v = axl_backend_shell_getenv(name);
    if (v == NULL) {
        return false;
    }
    char *u = axl_ucs2_to_utf8(v);
    if (u == NULL) {
        return false;
    }
    const char *digits = u;
    if (digits[0] == '0' && (digits[1] == 'x' || digits[1] == 'X')) {
        digits += 2;
    }
    size_t len = axl_strlen(digits);
    bool ok = len > 0 && axl_hex_parse_u64(digits, len, out) == (int)len;
    axl_free(u);
    return ok;
}

static bool
shell_env_true(
    const unsigned short *name
    )
{
    const unsigned short *v = axl_backend_shell_getenv(name);
    if (v == NULL) {
        return false;
    }
    char *u = axl_ucs2_to_utf8(v);
    bool t = u != NULL && axl_strcasecmp(u, "True") == 0;
    axl_free(u);
    return t;
}

/* Set %lasterror% to 0 with a quiet `cd .` -- the variable cannot be written,
   and `cd` is the one silent command that resets it. Not when there is no
   current directory (cd would fail, and print) or `cd` is an alias (it would
   run something else). True only if it then reads 0. */
static bool
reset_lasterror(void)
{
    if (axl_backend_shell_getcwd() == NULL) {
        return false;
    }
    char *cd_alias = alias_value("cd");
    if (cd_alias != NULL) {
        axl_free(cd_alias);
        return false;
    }
    if (axl_backend_shell_execute_quiet(u"cd .") != AXL_OK) {
        return false;
    }
    uint64_t le = 1;
    return shell_env_hex(u"lasterror", &le) && le == 0;
}

/* The outcome of a line a -nonest Shell ran, from what it reported -- the
   header's table, row by row. */
static AxlShellOutcome
nonest_outcome(
    const AxlShellResult *r,
    bool                  have_lasterror,
    uint64_t              lasterror
    )
{
    bool exec_failed = (r->execute_status & UEFI_ERROR_BIT) != 0;
    if (r->status_written) {
        /* A written status without the error bit beside a failed Execute is
           a load error: the image never ran. */
        bool load_error = exec_failed && (r->status & UEFI_ERROR_BIT) == 0;
        return load_error ? AXL_SHELL_OUTCOME_NOT_RUN : AXL_SHELL_OUTCOME_RAN;
    }
    if (exec_failed) {
        return AXL_SHELL_OUTCOME_NOT_RUN;   /* refused before running */
    }
    if (!r->reset_ok || !have_lasterror) {
        return AXL_SHELL_OUTCOME_UNKNOWN;
    }
    return lasterror == SHELL_LASTERROR_NOT_FOUND ? AXL_SHELL_OUTCOME_NOT_RUN
                                                  : AXL_SHELL_OUTCOME_RAN;
}

int
axl_shell_execute_status(
    const char     *cmd,
    AxlShellResult *out
    )
{
    if (cmd == NULL || out == NULL) {
        return AXL_ERR;
    }
    if (*skip_blanks(cmd) == '\0') {
        return AXL_ERR;   /* a nested Shell handed this starts a whole session */
    }
    if (is_exit(cmd)) {
        return AXL_DENIED;   /* the line itself: a caller can tell it from a failure */
    }
    AxlShellKind kind = axl_shell_kind();
    if (kind == AXL_SHELL_KIND_NONE) {
        return AXL_ERR;
    }
    unsigned short *ucs2 = axl_utf8_to_ucs2(cmd);
    if (ucs2 == NULL) {
        return AXL_ERR;
    }

    AxlShellResult r;
    axl_memset(&r, 0, sizeof(r));   /* outcome UNKNOWN */

    if (kind == AXL_SHELL_KIND_EFI_1X) {
        /* SHELL_ENVIRONMENT.Execute returns the command's status and a
           dispatch failure through the same value, so even its error says
           nothing about whether the line ran: UNKNOWN either way. */
        axl_backend_shell_execute(ucs2);
        axl_free(ucs2);
        *out = r;
        return AXL_OK;
    }

    r.nonest = shell_env_true(u"nonesting");
    if (r.nonest) {
        r.reset_ok = reset_lasterror();
    }
    uint64_t status = 0;
    int rc = axl_backend_shell_execute_status(ucs2, &status, &r.status_written,
                                              &r.execute_status, &r.interrupted);
    axl_free(ucs2);
    if (rc != AXL_OK) {
        return AXL_ERR;
    }
    uint64_t lasterror = 0;
    bool have_le = r.nonest && shell_env_hex(u"lasterror", &lasterror);
    r.status  = r.status_written ? status : lasterror;
    r.outcome = r.nonest ? nonest_outcome(&r, have_le, lasterror)
                         : AXL_SHELL_OUTCOME_UNKNOWN;
    *out = r;
    return AXL_OK;
}

int
axl_shell_sources(
    AxlShellSources *out
    )
{
    if (out == NULL) {
        return AXL_ERR;
    }
    axl_memset(out, 0, sizeof(*out));

    /* File source: a locatable `Shell.efi` (the axl_shell_launch search path).
       axl_driver_locate fills out->file_path on success; force it empty on
       failure so a partial write can't masquerade as a path. */
    out->file = (axl_driver_locate("Shell.efi", out->file_path,
                                   sizeof(out->file_path)) == AXL_OK);
    if (!out->file) {
        out->file_path[0] = '\0';
    }

    /* FV source: count how many of the known Shell file GUIDs a readable FV
       carries. Reported INDEPENDENTLY of the file above — an FV-first consumer
       can prefer the firmware Shell even when a foreign Shell.efi also exists
       (the case the file-first axl_shell_locate masks). */
    for (size_t i = 0; i < SHELL_FV_GUID_COUNT; i++) {
        AxlHandle fv = NULL;
        if (_axl_fv_find_app_file(&SHELL_FV_GUIDS[i], &fv) == AXL_OK) {
            out->fv_count++;
        }
    }
    out->fv = (out->fv_count > 0);

    return AXL_OK;
}

AxlShellSource
axl_shell_locate(void)
{
    /* The file-first single verdict is exactly the file-first projection of
       the independent sources — one code path keeps the two APIs consistent.
       (The extra FV scan when a file exists is cheap: it walks firmware-volume
       headers in memory, while the file search that both share walks mounted
       filesystems and dominates the cost.) */
    AxlShellSources s;
    if (axl_shell_sources(&s) != AXL_OK) {
        return AXL_SHELL_NONE;
    }
    if (s.file) {
        return AXL_SHELL_FILE;
    }
    return s.fv ? AXL_SHELL_FIRMWARE : AXL_SHELL_NONE;
}

AxlShellKind
axl_shell_kind(void)
{
    void *iface = NULL;

    /* Modern EDK2 UEFI Shell first: it never publishes the legacy EFI 1.x
       GUIDs, so a hit here is unambiguous and needs no further probing. */
    EFI_GUID uefi_guid = gEfiShellProtocolGuid;
    if (!EFI_ERROR(axl_bs()->LocateProtocol(&uefi_guid, NULL, &iface))
        && iface != NULL) {
        return AXL_SHELL_KIND_UEFI;
    }

    /* Old EFI 1.x shell: SHELL_ENVIRONMENT is installed globally, so a plain
       LocateProtocol finds it whenever that shell is present. */
    EFI_GUID env_guid = gEfiShellEnvironmentGuid;
    iface = NULL;
    if (!EFI_ERROR(axl_bs()->LocateProtocol(&env_guid, NULL, &iface))
        && iface != NULL) {
        return AXL_SHELL_KIND_EFI_1X;
    }

    /* Fallback: the old shell also installs SHELL_INTERFACE on each
       shell-launched image handle — so probe our own handle in case the
       global environment protocol isn't locatable on a given build. */
    if (gImageHandle != NULL) {
        EFI_GUID if_guid = gEfiShellInterfaceGuid;
        iface = NULL;
        if (!EFI_ERROR(axl_bs()->HandleProtocol(gImageHandle, &if_guid, &iface))
            && iface != NULL) {
            return AXL_SHELL_KIND_EFI_1X;
        }
    }

    return AXL_SHELL_KIND_NONE;
}


// ===================================================================
// axl_shell_which -- the Shell's command lookup, replayed. References are
// to EDK2 ShellPkg stable202611; the header's docstring is the contract.
// ===================================================================

/* The extensions ShellFindFilePathEx tries, outermost loop, in order: the
   name itself, then Shell.c's mExecutableExtensions (L".NSH;.EFI"). */
static const char *const WHICH_EXTENSIONS[] = { "", ".NSH", ".EFI" };

/* The 1.x shell's internal commands its `help` will not name (EdkShellPkg
   shellenv/help.c InvalidCmd; all in cmddisp.c SEnvInternalCommands). */
static const char *const WHICH_EFI1X_HIDDEN[] = {
    "else", "endif", "endfor", "_load_defaults", "_this_is_not_a_useful_command"
};

/* One match found so far. A file carries the identity it is deduplicated by:
   its volume and its stored volume-relative path. */
typedef struct {
    AxlShellCmdKind  kind;
    char            *value;      /* heap, or NULL */
    void            *volume;     /* files only */
    char            *stored;     /* files only: heap */
} WhichItem;

typedef struct {
    bool       all;
    bool       oom;
    WhichItem *items;
    size_t     count;
    size_t     cap;
    char      *cwd;          /* the Shell's `cwd`, or NULL */
    char      *cwd_map;      /* its mapping, through the ':' (`FS0:`) */
    char      *stored;       /* scratch: AXL_FS_REL_MAX bytes */
    int        dell;         /* Dell's Shell: -1 not asked yet, else 0 or 1 */
} Which;

/* The lookup is over: the first match is found and only it was asked for,
   or memory ran out. */
static bool
which_done(
    const Which  *w
    )
{
    return w->oom || (!w->all && w->count > 0);
}

/* Add a match; @p value and @p stored are taken over (freed on failure). */
static void
which_add(
    Which            *w,
    AxlShellCmdKind   kind,
    char             *value,
    void             *volume,
    char             *stored
    )
{
    if (w->count == w->cap) {
        size_t     cap = w->cap == 0 ? 4 : w->cap * 2;
        WhichItem *grown = axl_realloc(w->items, cap * sizeof(*grown));
        if (grown == NULL) {
            w->oom = true;
            axl_free(value);
            axl_free(stored);
            return;
        }
        w->items = grown;
        w->cap = cap;
    }
    w->items[w->count++] = (WhichItem){ kind, value, volume, stored };
}

/* A UTF-8 copy of @p s as UCS-2 (axl_free it); NULL marks the lookup out of
   memory. */
static unsigned short *
which_ucs2(
    Which       *w,
    const char  *s
    )
{
    unsigned short *u = axl_utf8_to_ucs2(s);
    if (u == NULL) {
        w->oom = true;
    }
    return u;
}

/* The Shell variable @p name as UTF-8 (axl_free it), or NULL when it is not
   set -- told apart from running out of memory, which marks the lookup
   (axl_getenv answers NULL for both). */
static char *
which_getenv(
    Which       *w,
    const char  *name
    )
{
    unsigned short *u = which_ucs2(w, name);
    if (u == NULL) {
        return NULL;
    }
    const unsigned short *v = axl_backend_shell_getenv(u);
    axl_free(u);
    if (v == NULL) {
        return NULL;
    }
    char *value = axl_ucs2_to_utf8(v);
    if (value == NULL) {
        w->oom = true;
    }
    return value;
}

/* GetHelpText's answer for @p name: true with @p text (NULL when the Shell
   has none), false when memory ran out (the lookup is marked). */
static bool
which_help(
    Which       *w,
    const char  *name,
    char       **text
    )
{
    *text = NULL;
    unsigned short *u = which_ucs2(w, name);
    if (u == NULL) {
        return false;
    }
    int rc = axl_backend_shell_help_text(u, text);
    axl_free(u);
    if (rc != AXL_OK) {
        w->oom = true;
        return false;
    }
    return true;
}

/* A name GetHelpText cannot be asked about truthfully: one ending in ".efi"
   (EfiShellGetHelpText strips that suffix, any case, and answers for the
   rest -- `ls.efi` with the help of `ls`), or one holding a path character
   (only a manual page's leading path is ignored when its title is matched,
   ShellManParser.c ManFileFindTitleSection). */
static bool
help_probe_unusable(
    const char  *name
    )
{
    size_t n = axl_strlen(name);
    if (n >= 4 && axl_strcasecmp(name + n - 4, ".efi") == 0) {
        return true;
    }
    for (const char *c = name; *c != '\0'; c++) {
        if (*c == '\\' || *c == '/' || *c == ':') {
            return true;
        }
    }
    return false;
}

/* Is @p name a command built into the Shell? GetHelpText answers from a
   registered command's own help before any file (ShellManParser.c
   ProcessManFile -> ShellCommandGetCommandHelp), but for any other name it
   answers from NAME.man or NAME.efi's HII help too. `.\NAME` matches no
   registered command yet reaches the same files, so a registered command is
   one whose answer for NAME is not the answer for `.\NAME`. */
static bool
which_is_internal(
    Which       *w,
    const char  *name
    )
{
    if (help_probe_unusable(name)) {
        return false;
    }
    char *own = NULL;
    if (!which_help(w, name, &own) || own == NULL) {
        return false;
    }
    char *dotted = axl_asprintf(".\\%s", name);
    char *files = NULL;
    bool  asked = dotted != NULL && which_help(w, dotted, &files);
    if (dotted == NULL) {
        w->oom = true;
    }
    axl_free(dotted);
    bool internal = asked && (files == NULL || axl_strcmp(own, files) != 0);
    axl_free(own);
    axl_free(files);
    return internal;
}

/* Stage 1, a built-in (Shell.c GetOperationType: ShellCommandIsCommandOnList,
   the internal list, then the dynamic commands). A dynamic command of the
   name is reported as such without probing the internal list: its own
   GetHelp would answer the probe, which could then not tell the two. */
static void
which_builtin(
    Which       *w,
    const char  *name
    )
{
    unsigned short *u = which_ucs2(w, name);
    if (u == NULL) {
        return;
    }
    bool dynamic = axl_backend_shell_dynamic_command_exists(u);
    axl_free(u);
    if (dynamic) {
        which_add(w, AXL_SHELL_CMD_DYNAMIC, NULL, NULL, NULL);
    } else if (which_is_internal(w, name)) {
        which_add(w, AXL_SHELL_CMD_INTERNAL, NULL, NULL, NULL);
    }
}

/* An alias: UEFI stage 2 (Shell.c ShellSubstituteAliases ->
   ShellConvertAlias -> GetAlias, which lower-cases the name), 1.x stage 1
   (exec.c SEnvStringToArg -> SEnvGetAlias, compared without case). */
static void
which_alias(
    Which       *w,
    const char  *name
    )
{
    unsigned short *u = which_ucs2(w, name);
    if (u == NULL) {
        return;
    }
    char *value = NULL;
    int   rc = axl_backend_shell_alias(u, &value);
    axl_free(u);
    if (rc != AXL_OK) {
        w->oom = true;
    } else if (value != NULL) {
        which_add(w, AXL_SHELL_CMD_ALIAS, value, NULL, NULL);
    }
}

/* Stage 3, a drive change (Shell.c GetOperationType: a name ending in ':'
   whose first ':' is that one is File_Sys_Change, never a file; a second
   ':' is Unknown_Invalid). It runs only when the mapping exists. */
static void
which_drive(
    Which       *w,
    const char  *name
    )
{
    if (axl_strchr(name, ':') != name + axl_strlen(name) - 1) {
        return;
    }
    unsigned short *u = which_ucs2(w, name);
    if (u == NULL) {
        return;
    }
    if (axl_backend_shell_map_exists(u)) {
        which_add(w, AXL_SHELL_CMD_DRIVE, NULL, NULL, NULL);
    }
    axl_free(u);
}

/* Read @p len bytes at @p offset; false unless all of them came. */
static bool
which_read_at(
    AxlFileHandle  h,
    uint64_t       offset,
    void          *buf,
    size_t         len
    )
{
    size_t got = len;
    return axl_backend_file_set_position(h, offset) == AXL_OK
        && axl_backend_file_read(h, &got, buf) == AXL_OK && got == len;
}

/* The @p n -byte little-endian number at @p p. */
static uint32_t
which_le(
    const uint8_t  *p,
    size_t          n
    )
{
    uint32_t v = 0;
    for (size_t i = n; i > 0; i--) {
        v = (v << 8) | p[i - 1];
    }
    return v;
}

/* Does the @p size -byte file at @p path carry a PE header? The 1.x shell's
   LibGetImageHeader (EdkShellPkg Library/Misc.c): a whole DOS header with
   `MZ`, e_lfanew inside the file, `PE\0\0` and a whole file header there, a
   whole optional header after it, and its magic PE32 or PE32+. */
static bool
which_is_pe(
    Which       *w,
    const char  *path,
    uint64_t     size
    )
{
    unsigned short *u = which_ucs2(w, path);
    if (u == NULL) {
        return false;
    }
    AxlFileHandle h = NULL;
    int           rc = axl_backend_file_open(u, AXL_FILE_MODE_READ, 0, &h);
    axl_free(u);
    if (rc != AXL_OK) {
        return false;
    }
    uint8_t  dos[64];
    uint8_t  nt[4 + 20];     /* the signature, then IMAGE_FILE_HEADER */
    uint8_t  magic[2];
    bool     pe = which_read_at(h, 0, dos, sizeof(dos))
                  && dos[0] == 'M' && dos[1] == 'Z';
    uint32_t lfanew = pe ? which_le(dos + 0x3c, 4) : 0;
    pe = pe && size > lfanew
         && which_read_at(h, lfanew, nt, sizeof(nt))
         && axl_memcmp(nt, "PE\0\0", 4) == 0;
    uint32_t opt = pe ? which_le(nt + 4 + 16, 2) : 0;   /* SizeOfOptionalHeader */
    pe = pe && opt >= sizeof(magic)
         && size >= (uint64_t)lfanew + sizeof(nt) + opt
         && which_read_at(h, (uint64_t)lfanew + sizeof(nt), magic, sizeof(magic))
         && (which_le(magic, 2) == 0x10b || which_le(magic, 2) == 0x20b);
    axl_backend_file_close(&h);
    return pe;
}

/* Does @p candidate -- a string the Shell would open -- name a file (one with
   a PE header, when @p need_pe)? Added, once per file, in AXL's normal form:
   the mapping the candidate spells (the current directory's, for a relative
   one), then the stored path. */
static void
which_try(
    Which       *w,
    const char  *candidate,
    bool         need_pe
    )
{
    /* Spelled out against the Shell's `cwd` -- what the Shell opens a
       relative name against -- so nothing below asks for the current
       directory again, and the mapping is the candidate's own. */
    char *abs = axl_strchr(candidate, ':') != NULL || w->cwd == NULL
                ? axl_strdup(candidate)
                : candidate[0] == '\\'
                ? axl_asprintf("%s%s", w->cwd_map != NULL ? w->cwd_map : "", candidate)
                : axl_asprintf("%s\\%s", w->cwd, candidate);
    if (abs == NULL) {
        w->oom = true;
        return;
    }
    AxlFsEntry e;
    void      *volume = NULL;
    int        rc = axl_file_info(abs, &e);
    if (rc == AXL_OK && axl_fs_entry_is_dir(&e)) {
        rc = AXL_NOT_FOUND;   /* ShellFindFilePath: FileHandleIsDirectory -> next place */
    } else if (rc == AXL_OK && need_pe && !which_is_pe(w, abs, e.size)) {
        rc = w->oom ? AXL_NO_RESOURCES : AXL_NOT_FOUND;   /* exec.c: on to the .nsh */
    }
    if (rc == AXL_OK) {
        rc = axl_fs_path_canonical(abs, &volume, w->stored, AXL_FS_REL_MAX);
    }
    const char *colon = axl_strchr(abs, ':');
    char       *map = rc == AXL_OK
                      ? axl_strndup(abs, colon != NULL ? (size_t)(colon - abs) + 1 : 0)
                      : NULL;
    axl_free(abs);
    if (rc == AXL_NO_RESOURCES || (rc == AXL_OK && map == NULL)) {
        w->oom = true;
    }
    if (map == NULL) {
        return;
    }
    for (size_t i = 0; i < w->count; i++) {
        if (w->items[i].stored != NULL && w->items[i].volume == volume
            && axl_strcmp(w->items[i].stored, w->stored) == 0) {
            axl_free(map);
            return;   /* found from an earlier place */
        }
    }
    char *value = axl_asprintf("%s\\%s", map, w->stored);
    char *stored = axl_strdup(w->stored);
    axl_free(map);
    if (value == NULL || stored == NULL) {
        axl_free(value);
        axl_free(stored);
        w->oom = true;
        return;
    }
    /* Shell.c GetOperationType: the path it found, ending in ".NSH" (any
       case), is a script; anything else an application. */
    size_t          n = axl_strlen(candidate);
    AxlShellCmdKind kind = (n > 4 && axl_strcasecmp(candidate + n - 4, ".nsh") == 0)
                           ? AXL_SHELL_CMD_SCRIPT : AXL_SHELL_CMD_APPLICATION;
    which_add(w, kind, value, volume, stored);
}

/* The `path` entry starting at @p seg (its length to @p len, which is 0 for
   an empty one); returns the entry after it, or NULL after the last. */
static const char *
which_path_entry(
    const char  *seg,
    size_t      *len
    )
{
    const char *end = axl_strchr(seg, ';');
    *len = end != NULL ? (size_t)(end - seg) : axl_strlen(seg);
    return end != NULL ? end + 1 : NULL;
}

/* UefiShellLib.c ShellFindFilePath, for one candidate name: as given, the
   current directory, then each `path` entry. */
static void
which_find_file_path(
    Which       *w,
    const char  *file,
    const char  *path
    )
{
    which_try(w, file, false);
    if (!which_done(w) && w->cwd != NULL) {
        char *t = axl_asprintf("%s\\%s", w->cwd, file);
        if (t == NULL) {
            w->oom = true;
            return;
        }
        which_try(w, t, false);
        axl_free(t);
    }
    /* Each path entry drops a leading '\' from the name first -- inside the
       loop in EDK2, so a name with several loses one per entry. An empty
       entry is skipped: EDK2 reads the byte before it (TestPath[StrLen - 1]). */
    const char *rest = file;
    for (const char *seg = path; seg != NULL && *seg != '\0' && !which_done(w); ) {
        if (rest[0] == '\\') {
            rest++;
        }
        size_t      len = 0;
        const char *next = which_path_entry(seg, &len);
        if (len > 0) {
            char *t = axl_asprintf("%.*s%s%s", (int)len, seg,
                                   seg[len - 1] == '\\' ? "" : "\\", rest);
            if (t == NULL) {
                w->oom = true;
                return;
            }
            which_try(w, t, false);
            axl_free(t);
        }
        seg = next;
    }
}

/* Does @p name end in @p ext (".efi"), case aside? */
static bool
which_ends_with(
    const char  *name,
    const char  *ext
    )
{
    size_t n = axl_strlen(name);
    size_t e = axl_strlen(ext);
    return n >= e && axl_strcasecmp(name + n - e, ext) == 0;
}

/* Is the hosting Shell Dell's custom one? Told by its `DellConfig` -- the
   command that sets the options Dell's lookup reads -- built in or added as
   a dynamic command. */
static bool
which_is_dell(
    Which  *w
    )
{
    if (w->dell < 0) {
        w->dell = axl_backend_shell_dynamic_command_exists(u"DellConfig")
                  || which_is_internal(w, "DellConfig") ? 1 : 0;
    }
    return w->dell == 1;
}

/* Forget every match from @p from on. */
static void
which_drop(
    Which   *w,
    size_t   from
    )
{
    while (w->count > from) {
        w->count--;
        axl_free(w->items[w->count].value);
        axl_free(w->items[w->count].stored);
    }
}

/* Stage 4, a file: UefiShellLib.c ShellFindFilePathEx, the extension loop
   outermost. Dell's Shell, its ExecuteAnyFile option off (the default, and
   all an application can see), runs nothing found as typed unless the name
   ends in .efi or .nsh: so that pass is undone there. */
static void
which_files(
    Which       *w,
    const char  *name
    )
{
    char *path = which_getenv(w, "path");
    w->stored = axl_malloc(AXL_FS_REL_MAX);
    if (w->stored == NULL) {
        w->oom = true;
    }
    for (size_t i = 0; i < AXL_ARRAY_SIZE(WHICH_EXTENSIONS)
                       && !which_done(w); i++) {
        char *file = axl_asprintf("%s%s", name, WHICH_EXTENSIONS[i]);
        if (file == NULL) {
            w->oom = true;
            break;
        }
        size_t before = w->count;
        which_find_file_path(w, file, path);
        axl_free(file);
        if (i == 0 && w->count > before && !which_ends_with(name, ".efi")
            && !which_ends_with(name, ".nsh") && which_is_dell(w)) {
            which_drop(w, before);
        }
    }
    axl_free(path);
}

/* A name the 1.x shell's `help` takes as a command name: letters, digits and
   '_', or `?` itself. Any other argument is a pattern (`*`, `?`, `[`) or a
   flag (`-b`) to it. */
static bool
which_efi1x_probe_usable(
    const char  *name
    )
{
    if (axl_strcmp(name, "?") == 0) {
        return true;
    }
    for (const char *c = name; *c != '\0'; c++) {
        if (!axl_isalnum((unsigned char)*c) && *c != '_') {
            return false;
        }
    }
    return true;
}

/* 1.x stage 3, a built-in (cmddisp.c SEnvGetCmdDispath). `help NAME` walks
   the same table and fails for a name not in it (help.c), so its status is
   the answer; its output is dropped. */
static void
which_efi1x_builtin(
    Which       *w,
    const char  *name
    )
{
    bool internal = false;
    for (size_t i = 0; i < AXL_ARRAY_SIZE(WHICH_EFI1X_HIDDEN); i++) {
        internal = internal || axl_strcasecmp(name, WHICH_EFI1X_HIDDEN[i]) == 0;
    }
    if (!internal && which_efi1x_probe_usable(name)) {
        char *cmd = axl_asprintf("@help %s", name);
        if (cmd == NULL) {
            w->oom = true;
            return;
        }
        unsigned short *u = which_ucs2(w, cmd);
        axl_free(cmd);
        if (u == NULL) {
            return;
        }
        internal = axl_backend_shell_execute_quiet(u) == AXL_OK;
        axl_free(u);
    }
    if (internal) {
        which_add(w, AXL_SHELL_CMD_INTERNAL, NULL, NULL, NULL);
    }
}

/* 1.x: @p base in directory @p dir (NULL: the current one) -- base.efi with
   a PE header, then base.nsh (exec.c SEnvLoadImage). A typed `.efi` is not
   extended for the first, a typed `.nsh` stands alone. */
static void
which_efi1x_dir(
    Which       *w,
    const char  *dir,
    const char  *base
    )
{
    bool        nsh = which_ends_with(base, ".nsh");
    bool        efi = which_ends_with(base, ".efi");
    size_t      dn = dir != NULL ? axl_strlen(dir) : 0;
    const char *sep = dn == 0 || dir[dn - 1] == ':' || dir[dn - 1] == '\\' ? "" : "\\";
    for (int pass = nsh ? 1 : 0; pass < 2 && !which_done(w); pass++) {
        const char *ext = pass == 0 ? (efi ? "" : ".efi") : (nsh ? "" : ".nsh");
        char *t = axl_asprintf("%s%s%s%s", dir != NULL ? dir : "", sep, base, ext);
        if (t == NULL) {
            w->oom = true;
            return;
        }
        which_try(w, t, pass == 0);
        axl_free(t);
    }
}

/* 1.x stage 4, a file (exec.c SEnvLoadImage): the DIRECTORY loop outermost
   -- the current directory, then each `path` entry -- and a name holding ':'
   or `\` only in its own directory. */
static void
which_efi1x_files(
    Which       *w,
    const char  *name
    )
{
    w->stored = axl_malloc(AXL_FS_REL_MAX);
    if (w->stored == NULL) {
        w->oom = true;
        return;
    }
    /* SEnvLoadImage does not split on '/', and FAT refuses one in a name
       (the shell reports Invalid Parameter): no place holds such a file. */
    if (axl_strchr(name, '/') != NULL) {
        return;
    }
    const char *last = NULL;
    for (const char *c = name; *c != '\0'; c++) {
        if (*c == ':' || *c == '\\') {
            last = c;
        }
    }
    if (last != NULL) {
        /* `:x`, `x:` and `x\` name no file. `x:y` is y in x's current
           directory: "x:" as the directory spells exactly that. */
        if (last[1] == '\0' || (last == name && *last == ':')) {
            return;
        }
        char *dir = axl_strndup(name, (size_t)(last - name) + 1);
        if (dir == NULL) {
            w->oom = true;
            return;
        }
        which_efi1x_dir(w, dir, last + 1);
        axl_free(dir);
        return;
    }
    which_efi1x_dir(w, NULL, name);
    char *path = which_getenv(w, "path");
    for (const char *seg = path; seg != NULL && *seg != '\0' && !which_done(w); ) {
        size_t      len = 0;
        const char *next = which_path_entry(seg, &len);
        if (len > 0) {
            char *dir = axl_strndup(seg, len);
            if (dir == NULL) {
                w->oom = true;
                break;
            }
            which_efi1x_dir(w, dir, name);
            axl_free(dir);
        }
        seg = next;
    }
    axl_free(path);
}

/* The matches as one allocation: the array, the strings packed behind. */
static AxlShellMatch *
which_pack(
    const Which  *w
    )
{
    size_t bytes = w->count * sizeof(AxlShellMatch);
    for (size_t i = 0; i < w->count; i++) {
        if (w->items[i].value != NULL) {
            bytes += axl_strlen(w->items[i].value) + 1;
        }
    }
    AxlShellMatch *out = axl_malloc(bytes);
    if (out == NULL) {
        return NULL;
    }
    char *strings = (char *)(out + w->count);
    for (size_t i = 0; i < w->count; i++) {
        out[i].kind = w->items[i].kind;
        out[i].value = NULL;
        if (w->items[i].value != NULL) {
            size_t n = axl_strlen(w->items[i].value) + 1;
            axl_memcpy(strings, w->items[i].value, n);
            out[i].value = strings;
            strings += n;
        }
    }
    return out;
}

static void
which_free(
    Which  *w
    )
{
    for (size_t i = 0; i < w->count; i++) {
        axl_free(w->items[i].value);
        axl_free(w->items[i].stored);
    }
    axl_free(w->items);
    axl_free(w->cwd);
    axl_free(w->cwd_map);
    axl_free(w->stored);
}

int
axl_shell_which(
    const char     *name,
    uint32_t        flags,
    AxlShellMatch **matches,
    size_t         *count
    )
{
    if (matches != NULL) {
        *matches = NULL;
    }
    if (count != NULL) {
        *count = 0;
    }
    if (name == NULL || matches == NULL || count == NULL || name[0] == '\0'
        || (flags & ~AXL_SHELL_WHICH_ALL) != 0
        || axl_strchr(name, ' ') != NULL || axl_strchr(name, '\t') != NULL) {
        return AXL_INVALID;
    }
    AxlShellKind kind = axl_shell_kind();
    if (kind != AXL_SHELL_KIND_UEFI && kind != AXL_SHELL_KIND_EFI_1X) {
        return AXL_UNSUPPORTED;
    }

    Which w;
    axl_memset(&w, 0, sizeof(w));
    w.all = (flags & AXL_SHELL_WHICH_ALL) != 0;
    w.dell = -1;
    if (kind == AXL_SHELL_KIND_UEFI) {
        /* ShellFindFilePath reads the `cwd` variable, not GetCurDir. */
        w.cwd = which_getenv(&w, "cwd");
    } else {
        /* The 1.x shell keeps no `cwd` variable: SHELL_ENVIRONMENT.CurDir. */
        const unsigned short *cwd = axl_backend_shell_getcwd();
        w.cwd = cwd != NULL ? axl_ucs2_to_utf8(cwd) : NULL;
        w.oom = cwd != NULL && w.cwd == NULL;
    }
    /* At a volume root EDK2 spells it `FS0:`; drop a trailing '\' all the
       same, so no candidate is composed with a doubled one. */
    size_t cwd_len = w.cwd != NULL ? axl_strlen(w.cwd) : 0;
    if (cwd_len > 0 && w.cwd[cwd_len - 1] == '\\') {
        w.cwd[cwd_len - 1] = '\0';
    }
    const char *colon = w.cwd != NULL ? axl_strchr(w.cwd, ':') : NULL;
    if (colon != NULL) {
        w.cwd_map = axl_strndup(w.cwd, (size_t)(colon - w.cwd) + 1);
        w.oom = w.oom || w.cwd_map == NULL;
    }

    bool drive = name[axl_strlen(name) - 1] == ':';
    if (kind == AXL_SHELL_KIND_UEFI) {
        which_builtin(&w, name);
        if (!which_done(&w)) {
            which_alias(&w, name);
        }
        if (!which_done(&w)) {
            if (drive) {
                which_drive(&w, name);   /* never a file */
            } else {
                which_files(&w, name);
            }
        }
    } else {
        /* exec.c: the alias at parse time, then SEnvDoExecute's drive
           change (a name not starting with ':'; neither a built-in nor a
           file either way), the internal table, then SEnvLoadImage. */
        which_alias(&w, name);
        if (!which_done(&w) && drive) {
            if (name[0] != ':') {
                which_drive(&w, name);
            }
        } else if (!which_done(&w)) {
            which_efi1x_builtin(&w, name);
            if (!which_done(&w)) {
                which_efi1x_files(&w, name);
            }
        }
    }

    int rc = AXL_NOT_FOUND;
    if (w.oom) {
        rc = AXL_NO_RESOURCES;
    } else if (w.count > 0) {
        *matches = which_pack(&w);
        if (*matches == NULL) {
            rc = AXL_NO_RESOURCES;
        } else {
            *count = w.count;
            rc = AXL_OK;
        }
    }
    which_free(&w);
    return rc;
}
