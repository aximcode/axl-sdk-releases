/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/*
 * shell-status-selftest.c -- drive axl_shell_execute_status over the cases
 * docs/AXL-Test-Guest-Pool-Design.md §2.4 measured, one exact line each:
 *
 *   CASE|<name>|<RAN|NOT_RUN|UNKNOWN>|0x<status>|nonest=<0|1>|reset=<0|1>
 *   CASE|<name>|DENIED                       (the line refused: an exit)
 *   CASE|<name>|ERR                          (the call itself failed)
 *
 * Usage: shell-status-selftest.efi <mode> <fs>       e.g. nonest fs0:
 *   nonest   every case, in a Shell booted -nonest with fs0: current
 *   nested   the same lines in a default (nesting) Shell
 *   nocwd    one unknown command, run before any current directory exists
 *   break    signal the Shell's break event and return 0 -- run INSIDE a
 *            script, it plays the Ctrl-C that interrupts that script
 *   ctrlc <rc> [handler|reraise]
 *            a Ctrl-C landing while an AXL program waits: signal the break,
 *            then wait as sleep.efi does (the loop observes it), optionally
 *            under an installed handler -- `reraise` also calls
 *            axl_signal_reraise() -- and return <rc>
 *   line <word>
 *            one CASE line for the command line <word> (an alias, say)
 *   which-oom <name>...
 *            axl_shell_which(<name>, AXL_SHELL_WHICH_ALL) with each of its
 *            allocations failed in turn, one line per name:
 *              WHICHOOM|<name>|<count>|<first value, or kind>|OK
 *              WHICHOOM|<name>|FAIL|<why>
 *            Every failed allocation must answer AXL_NO_RESOURCES with
 *            nothing returned; past the last, the uninjected answer again.
 *            The old-shell test runs it where the unit sweep cannot reach:
 *            the EFI 1.x shell's and Dell's lookups.
 *
 * Driven by test/integration/test-shell-status-qemu.sh, which stages the
 * files the cases name. UEFI is used directly for what no AXL API does:
 * signalling the Shell's ExecutionBreak event (AXL_ALLOW_UEFI, as every test
 * in this tree builds with).
 */

#include <axl.h>
#include <uefi/axl-uefi.h>

static const char *
outcome_name(
    AxlShellOutcome o
    )
{
    switch (o) {
    case AXL_SHELL_OUTCOME_RAN:     return "RAN";
    case AXL_SHELL_OUTCOME_NOT_RUN: return "NOT_RUN";
    default:                        return "UNKNOWN";
    }
}

static void
run(
    const char *name,
    const char *line
    )
{
    AxlShellResult r;
    int rc = axl_shell_execute_status(line, &r);
    if (rc != AXL_OK) {
        axl_printf("CASE|%s|%s\n", name, rc == AXL_DENIED ? "DENIED" : "ERR");
        return;
    }
    axl_printf("CASE|%s|%s|0x%llx|nonest=%d|reset=%d\n", name,
               outcome_name(r.outcome), (unsigned long long)r.status,
               r.nonest ? 1 : 0, r.reset_ok ? 1 : 0);
}

/* run() with "<fs>" in front of @p rest. */
static void
run_fs(
    const char *name,
    const char *fs,
    const char *rest
    )
{
    char line[256];
    axl_snprintf(line, sizeof(line), "%s%s", fs, rest);
    run(name, line);
}

static volatile bool g_handled;

static void
on_interrupt(void)
{
    g_handled = true;
}

/* run(), reporting whether a Ctrl-C ended the line (AxlShellResult's
   interrupted): INT|<name>|int=<0|1>|<outcome>|0x<status> */
static void
run_int(
    const char *name,
    const char *line
    )
{
    AxlShellResult r;
    if (axl_shell_execute_status(line, &r) != AXL_OK) {
        axl_printf("INT|%s|ERR\n", name);
        return;
    }
    axl_printf("INT|%s|int=%d|%s|0x%llx\n", name, r.interrupted ? 1 : 0,
               outcome_name(r.outcome), (unsigned long long)r.status);
}

/* run_int() with "<fs>" in front of @p rest. */
static void
run_fs_int(
    const char *name,
    const char *fs,
    const char *rest
    )
{
    char line[256];
    axl_snprintf(line, sizeof(line), "%s%s", fs, rest);
    run_int(name, line);
}

/* Is (@p rc, @p m, @p n) the answer (@p rc0, @p m0, @p n0)? */
static bool
same_which(
    int                  rc,
    const AxlShellMatch *m,
    size_t               n,
    int                  rc0,
    const AxlShellMatch *m0,
    size_t               n0
    )
{
    if (rc != rc0 || n != n0) {
        return false;
    }
    for (size_t i = 0; i < n; i++) {
        bool both_null = m[i].value == NULL && m0[i].value == NULL;
        if (m[i].kind != m0[i].kind
            || (!both_null && (m[i].value == NULL || m0[i].value == NULL
                               || axl_strcmp(m[i].value, m0[i].value) != 0))) {
            return false;
        }
    }
    return true;
}

static void
which_oom(
    const char *name
    )
{
    AxlMemStats    before;
    AxlMemStats    after;
    AxlShellMatch *m0 = NULL;
    size_t         n0 = 0;
    axl_mem_get_stats(&before);
    int rc0 = axl_shell_which(name, AXL_SHELL_WHICH_ALL, &m0, &n0);
    axl_mem_get_stats(&after);
    size_t allocs = after.total_count - before.total_count;
    if (rc0 != AXL_OK || allocs == 0) {
        axl_printf("WHICHOOM|%s|FAIL|uninjected rc %d, %zu allocations\n", name, rc0,
                   allocs);
        axl_free(m0);
        return;
    }
    bool ok = false;
    for (size_t k = 1; k <= allocs + 64; k++) {
        AxlShellMatch *m = NULL;
        size_t         n = 99;
        axl_mem_fail_next_alloc(k);
        int rc = axl_shell_which(name, AXL_SHELL_WHICH_ALL, &m, &n);
        axl_mem_fail_next_alloc(0);
        bool refused = rc == AXL_NO_RESOURCES && m == NULL && n == 0;
        bool right = same_which(rc, m, n, rc0, m0, n0);
        axl_free(m);
        if (!refused && (k <= allocs || !right)) {
            axl_printf("WHICHOOM|%s|FAIL|allocation %zu of %zu: rc %d, %zu matches\n",
                       name, k, allocs, rc, n);
            axl_free(m0);
            return;
        }
        if (right) {
            ok = true;
            break;
        }
    }
    if (ok) {
        axl_printf("WHICHOOM|%s|%zu|%s|OK\n", name, n0,
                   m0[0].value != NULL ? m0[0].value : "(no value)");
    } else {
        axl_printf("WHICHOOM|%s|FAIL|never answered again\n", name);
    }
    axl_free(m0);
}

static int
signal_break(void)
{
    EFI_SHELL_PROTOCOL *shell = NULL;
    if (axl_protocol_find_guid((const AxlGuid *)&gEfiShellProtocolGuid,
                               (void **)&shell) != AXL_OK || shell == NULL) {
        axl_printf("shell-status-selftest: no EFI_SHELL_PROTOCOL\n");
        return 1;
    }
    gBS->SignalEvent(shell->ExecutionBreak);
    return 0;
}

/* ctrlc mode: the break lands while the program waits (a foreground loop
   intercepts it, as sleep.efi's does), then the program returns @p rc. */
static int
ctrlc(
    int  rc,
    bool handler,
    bool reraise
    )
{
    if (handler || reraise) {
        axl_signal_install(on_interrupt);
    }
    if (signal_break() != 0) {
        return 1;
    }
    AxlStatus w = axl_wait_ms(NULL, 10000);
    axl_printf("CTRLC|wait=%s|handled=%d\n", w == AXL_CANCELLED ? "cancelled" : "other",
               g_handled ? 1 : 0);
    if (reraise) {
        axl_signal_reraise();
    }
    return rc;
}

/* A break already pending for the CALLER (its own Ctrl-C, not yet seen)
   is still pending after it runs a line: set aside, then handed back. */
static void
parent_break_kept(void)
{
    EFI_SHELL_PROTOCOL *shell = NULL;
    if (axl_protocol_find_guid((const AxlGuid *)&gEfiShellProtocolGuid,
                               (void **)&shell) != AXL_OK || shell == NULL) {
        axl_printf("PARENT|ERR\n");
        return;
    }
    gBS->SignalEvent(shell->ExecutionBreak);
    AxlShellResult r;
    int rc = axl_shell_execute_status("echo parent-line", &r);
    bool kept = gBS->CheckEvent(shell->ExecutionBreak) == EFI_SUCCESS;
    axl_printf("PARENT|kept=%d|int=%d|%s|0x%llx\n", kept ? 1 : 0,
               rc == AXL_OK && r.interrupted ? 1 : 0,
               rc == AXL_OK ? outcome_name(r.outcome) : "ERR",
               rc == AXL_OK ? (unsigned long long)r.status : 0ull);
}

int
main(
    int   argc,
    char *argv[]
    )
{
    if (argc < 2) {
        axl_printf("usage: shell-status-selftest.efi <nonest|nested|nocwd|break|line|which-oom> [arg...]\n");
        return 2;
    }
    const char *mode = argv[1];
    if (axl_strcmp(mode, "break") == 0) {
        return signal_break();
    }
    if (axl_strcmp(mode, "ctrlc") == 0) {
        int64_t rc = 130;
        if (argc > 2 && axl_str_to_s64(argv[2], 10, &rc, NULL) != 0) {
            return 2;
        }
        return ctrlc((int)rc, argc > 3 && axl_strcmp(argv[3], "handler") == 0,
                     argc > 3 && axl_strcmp(argv[3], "reraise") == 0);
    }
    if (axl_strcmp(mode, "line") == 0 && argc > 2) {
        run("line", argv[2]);
        return 0;
    }
    if (axl_strcmp(mode, "which-oom") == 0) {
        for (int i = 2; i < argc; i++) {
            which_oom(argv[i]);
        }
        return 0;
    }
    if (axl_strcmp(mode, "nocwd") == 0) {
        run("nocwd-unknown", "nosuchcmd");
        return 0;
    }
    if (argc < 3) {
        axl_printf("shell-status-selftest: %s needs <fs>\n", mode);
        return 2;
    }
    const char *fs = argv[2];

    run("echo", "echo hi");
    run("unknown", "nosuchcmd");
    run_fs("missing-efi", fs, "\\missing.efi");
    run_fs("wrong-arch", fs, "\\wrong.efi");
    run_fs("directory", fs, "\\adir");
    run_fs("app-34", fs, "\\exit-status-selftest.efi 34");
    run_fs("app-aborted", fs, "\\exit-status-selftest.efi 8000000000000015");
    run("goto", "goto nowhere");
    run_fs("nsh-exit3", fs, "\\s3.nsh");
    run_fs("nsh-echo", fs, "\\s0.nsh");
    run_fs("nsh-break", fs, "\\sbreak.nsh");
    run("drive", fs);
    run("comment", "# x");
    char line[256];
    axl_snprintf(line, sizeof(line), "echo a | %s\\exit-status-selftest.efi 5", fs);
    run("pipe", line);
    axl_snprintf(line, sizeof(line), "echo a > %s\\o1 > %s\\o2", fs, fs);
    run("double-redirect", line);
    run("unmapped-drive", "fs99:");
    run("exit", "exit 5");
    run("exit-quoted", "\"exit\" 5");
    run("exit-part-quoted", "ex\"it\" 5");
    run("exit-escaped", "e^xit 5");
    run("exit-glued", "\"exit\"5");
    run("at-echo", "@echo hi");
    run("at-space-echo", "@ echo hi");
    run("alias-exit-define", "alias axlquit exit");
    run("alias-exit", "axlquit 5");
    run("empty", "");
    /* A Ctrl-C ending a line is the line's (as POSIX system(3)): reported,
       and this caller goes on -- every case after these runs. bash's rule
       decides whether the program hands it back: always without a handler;
       with one only when it calls axl_signal_reraise(), whatever its exit. */
    axl_snprintf(line, sizeof(line), "%s\\shell-status-selftest.efi ctrlc 130", fs);
    run_int("int-default", line);
    axl_snprintf(line, sizeof(line), "%s\\shell-status-selftest.efi ctrlc 0 handler", fs);
    run_int("int-handler-ok", line);
    axl_snprintf(line, sizeof(line), "%s\\shell-status-selftest.efi ctrlc 1 handler", fs);
    run_int("int-handler-fail", line);
    axl_snprintf(line, sizeof(line), "%s\\shell-status-selftest.efi ctrlc 1 reraise", fs);
    run_int("int-reraise", line);
    parent_break_kept();
    /* The same four, each as a script's first line: the script's second
       line runs only when the program did not hand the break back. */
    run_fs_int("nsh-int", fs, "\\sint.nsh");
    run_fs_int("nsh-handler-ok", fs, "\\shok.nsh");
    run_fs_int("nsh-handler-fail", fs, "\\shfail.nsh");
    run_fs_int("nsh-reraise", fs, "\\shre.nsh");
    /* Last: one quoted word "exit 5" is not the exit command. Should the
       Shell disagree it would end here, and the DONE line would be missing. */
    run("exit-in-one-word", "\"exit 5\"");
    axl_printf("SHELL-STATUS-DONE\n");
    return 0;
}
