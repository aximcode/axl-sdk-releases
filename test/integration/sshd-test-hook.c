/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/*
 * sshd-test-hook.c -- strong definitions of test seams, linked ONLY into the
 * test build of sshd (sshd-t.efi: its launcher and its driver,
 * sshd-t-dxe.efi). No shipped sshd image links this file: the library's
 * _axl_console_device_test_point, _axl_ssh_host_key_test_point and
 * _axl_tcp_test_point and sshd-svc.c's _sshd_test_point are weak and always
 * false there --
 * test-efi-pack-release-qemu.sh asserts it by symbol SIZE: every test point
 * in a shipped image must be the weak always-false stub's size.
 *
 * Each point is armed by a file, so the test's own Shell script can arm and
 * disarm it between commands:
 *
 *   sshd-fault-disconnect       axl_console_device_uninstall's disconnect
 *                               is refused: the take-over cannot be undone
 *   sshd-fault-setup            sshd's setup fails right after it took the
 *                               console
 *   sshd-fault-hk-read          the host-key variable reads as a firmware
 *                               error (nv-read)
 *   sshd-fault-hk-read-dxe      ...in the DRIVER only (this file compiled
 *                               with SSHD_TEST_HOOK_DRIVER): the launcher's
 *                               pre-check reads it fine, so the driver's own
 *                               backstop is what refuses
 *   sshd-fault-hk-store         storing a new host key fails (nv-write)
 *   sshd-fault-hk-store-once    ...once: the file is deleted as the
 *                               write is failed, so the next write works
 *   sshd-fault-hk-readback      ...or does not read back (nv-readback)
 *   sshd-fault-hk-keep          ...and that write is not deleted again, so
 *                               it stays in the variable (nv-cleanup-refused)
 *   sshd-fault-hk-delete        deleting it is refused, as for an
 *                               authenticated variable (nv-delete-denied)
 *   sshd-tcp-stats              not a fault: AxlTcp logs each connection's
 *                               receive counts as it closes (recv-stats;
 *                               test-sshd-linger-qemu.sh)
 *
 * The files are in the directory that was the Shell's current one when the
 * image first reached a test point -- the directory the test's script runs
 * in: fs0:\ on a boot, the lease's own directory on a pooled guest (where
 * fs0: is the pool's disk, not the test's). For the driver that is its
 * start, from the launcher the script ran: the driver itself is loaded from
 * a buffer (embedded in sshd-t.efi), so it has no load directory to name.
 * The directory is kept, not asked again, so a point reached later -- after
 * the Shell exited, from a TPL_CALLBACK tick -- still finds the same files.
 * An image that reached its first point with no Shell has no directory, and
 * then no point is armed.
 *
 * A file is looked up on every call. The points are reached at
 * TPL_APPLICATION (the driver's entry and its Unload, the launcher) and, for
 * the console device's, also at TPL_CALLBACK from sshd's on_tick (the
 * release after the Shell exits). A SimpleFileSystem read is legal at both.
 * The console device's TPL_CALLBACK caller is never armed by a test.
 * _axl_tcp_test_point is different: it is reached from axl_tcp_close, which
 * in sshd's driver-pumped loop runs at TPL_CALLBACK, and
 * test-sshd-linger-qemu.sh arms it there on purpose -- one file lookup per
 * closed connection, legal at that level on FAT. Not on a pooled guest's
 * share: OVMF's VirtioFsDxe takes no TPL lock around a request, so a lookup
 * from a tick can wedge or corrupt the Shell's own request in flight. A test
 * that reaches a TPL_CALLBACK point (any connection that received data and
 * closed reaches recv-stats, armed or not) keeps a booted guest.
 */

#include <axl.h>
#include <axl/axl-fs.h>
#include <axl/axl-path.h>
#include <axl/axl-str.h>

#include "../../src/util/axl-console-device-internal.h"
#include "../../src/net/axl-ssh-host-key-internal.h"
#include "../../src/net/axl-tcp-internal.h"
#include "../../tools/sshd-svc.h"

/* The trigger files' directory (the header): asked for once, at the image's
   first point; a fixed buffer so nothing is left allocated at unload. Empty
   after that first ask when there was no Shell -- and then it stays empty,
   so a later point (a TPL_CALLBACK tick's) never captures one. */
static char fault_dir[512];
static bool fault_dir_asked;

/* @p name's path in the trigger directory, which the caller frees; NULL when
   there is no directory. */
static char *
fault_path(
    const char *name
    )
{
    if (!fault_dir_asked) {
        fault_dir_asked = true;
        AXL_AUTO_FREE char *cwd = axl_get_current_dir();
        if (cwd == NULL
            || axl_strlcpy(fault_dir, cwd, sizeof(fault_dir)) >= sizeof(fault_dir)) {
            fault_dir[0] = '\0';
        }
    }
    if (fault_dir[0] == '\0') {
        return NULL;
    }
    return axl_path_join(fault_dir, name);
}

static bool
armed(
    const char *name
    )
{
    AXL_AUTO_FREE char *path = fault_path(name);
    AxlFsEntry          e;
    return path != NULL && axl_file_info(path, &e) == AXL_OK;
}

/* armed(), and disarmed as it fires: a fault for exactly one call. */
static bool
armed_once(
    const char *name
    )
{
    if (!armed(name)) {
        return false;
    }
    AXL_AUTO_FREE char *path = fault_path(name);
    if (path == NULL || axl_file_delete(path) != AXL_OK) {
        axl_printf("sshd-test-hook: cannot disarm %s\n", name);
    }
    return true;
}

bool
_axl_console_device_test_point(const char *point)
{
    return axl_strcmp(point, "disconnect") == 0 && armed("sshd-fault-disconnect");
}

bool
_axl_tcp_test_point(const char *point)
{
    return axl_strcmp(point, "recv-stats") == 0 && armed("sshd-tcp-stats");
}

bool
_sshd_test_point(const char *point)
{
    return axl_strcmp(point, "setup") == 0 && armed("sshd-fault-setup");
}

bool
_axl_ssh_host_key_test_point(const char *point)
{
    static const struct {
        const char *point;
        const char *file;
    } map[] = {
        { "nv-read",          "sshd-fault-hk-read" },
        { "nv-write",         "sshd-fault-hk-store" },
        { "nv-readback",      "sshd-fault-hk-readback" },
        { "nv-cleanup-refused", "sshd-fault-hk-keep" },
        { "nv-delete-denied", "sshd-fault-hk-delete" },
    };
#ifdef SSHD_TEST_HOOK_DRIVER
    if (axl_strcmp(point, "nv-read") == 0 && armed("sshd-fault-hk-read-dxe")) {
        return true;
    }
#endif
    if (axl_strcmp(point, "nv-write") == 0 && armed_once("sshd-fault-hk-store-once")) {
        return true;
    }
    for (size_t i = 0; i < sizeof map / sizeof map[0]; i++) {
        if (axl_strcmp(point, map[i].point) == 0) {
            return armed(map[i].file);
        }
    }
    return false;
}
