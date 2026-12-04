/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file which.c
    Say what the UEFI Shell runs for a command name -- `which` (and, as
    `which -a`, Windows `where`) for the Shell.

    Build with axl-cc:
      axl-cc which.c -o which.efi

    Usage:
      which x              # what `x ...` runs
      which -a x           # and every match it shadows, in the Shell's order
      which cd ls fs1:     # several names

    A thin renderer over axl_shell_which() (<axl/axl-shell.h>), which replays
    the HOSTING shell's own lookup. On the UEFI Shell: built-ins, then
    aliases, then a `NAME:` drive change, then files -- NAME, NAME.NSH and
    NAME.EFI, each across the current directory and the `path` variable, the
    extension loop outermost (Dell's custom Shell skips NAME unless it ends
    in .efi or .nsh). On the EFI 1.x shell: aliases, a drive change,
    built-ins, then files -- NAME.efi and NAME.nsh in the current directory,
    then in each `path` entry, the directory loop outermost (a NAME not
    ending in .efi or .nsh is never run as typed). One line per match:

      cd: shell built-in
      tftp: shell built-in (dynamic command)
      x: alias for "foo.efi -v"
      fs1: change of current filesystem
      FS0:\efi\tools\x.nsh

    A file is its full path, in its stored case. A `where` alias for
    Windows hands: `alias where "which.efi -a"`.

    Exit status (GNU which): 0 when every NAME was found; 1 when any was not
    (said on stderr), or could not be looked up; 2 for a usage error.
**/

#include <axl.h>

#define WHICH_EXIT_NOT_FOUND  1
#define WHICH_EXIT_USAGE      2

static const AxlArgDesc flags[] = {
    { .name = "all", .short_name = 'a', .type = AXL_ARG_BOOL,
      .help = "print every match, in the Shell's order, not only the one it runs" },
    {0}
};

static const AxlArgDesc operands[] = {
    { .name = "name", .type = AXL_ARG_MULTI,
      .help = "a command name, as typed at the Shell prompt" },
    {0}
};

static void
print_match(
    const char          *name,
    const AxlShellMatch *m)
{
    switch (m->kind) {
    case AXL_SHELL_CMD_INTERNAL:
        axl_printf("%s: shell built-in\n", name);
        break;
    case AXL_SHELL_CMD_DYNAMIC:
        axl_printf("%s: shell built-in (dynamic command)\n", name);
        break;
    case AXL_SHELL_CMD_ALIAS:
        axl_printf("%s: alias for \"%s\"\n", name, m->value);
        break;
    case AXL_SHELL_CMD_DRIVE:
        axl_printf("%s change of current filesystem\n", name);   /* NAME ends in ':' */
        break;
    case AXL_SHELL_CMD_SCRIPT:
    case AXL_SHELL_CMD_APPLICATION:
        axl_printf("%s\n", m->value);
        break;
    }
}

/* Look up one name and print it. @return true when it was found. */
static bool
which_one(
    const char *name,
    uint32_t    lookup)
{
    AxlShellMatch *m = NULL;
    size_t         n = 0;
    int            rc = axl_shell_which(name, lookup, &m, &n);

    switch (rc) {
    case AXL_OK:
        for (size_t i = 0; i < n; i++) {
            print_match(name, &m[i]);
        }
        break;
    case AXL_NOT_FOUND:
        axl_printerr("which: %s: not found\n", name);
        break;
    case AXL_UNSUPPORTED:
        axl_printerr("which: %s: no shell to ask\n", name);
        break;
    case AXL_INVALID:
        axl_printerr("which: %s: not a command name\n", name);
        break;
    default:
        axl_printerr("which: %s: out of memory\n", name);
        break;
    }
    axl_free(m);
    return rc == AXL_OK;
}

static int
run_which(
    AxlArgs *a)
{
    int      n = axl_args_get_pos_count(a);
    uint32_t lookup = axl_args_get_bool(a, "all") ? AXL_SHELL_WHICH_ALL : 0;
    bool     all_found = true;

    if (n == 0) {
        axl_printerr("which: missing operand\n"
                     "Try 'which --help' for more information.\n");
        return WHICH_EXIT_USAGE;
    }
    for (int i = 0; i < n; i++) {
        all_found = which_one(axl_args_get_pos(a, i), lookup) && all_found;
    }
    return all_found ? 0 : WHICH_EXIT_NOT_FOUND;
}

AXL_TOOL_MAIN(which)
{
    return axl_args_run(argc, argv, &(AxlArgsNode){
        .name        = "which",
        .help        = "Show what the UEFI Shell runs for each NAME (built-in, alias or file)",
        .flags       = flags,
        .positionals = operands,
        .handler     = run_which,
    });
}
