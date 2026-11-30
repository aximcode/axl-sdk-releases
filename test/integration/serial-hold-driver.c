/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/**
 * serial-hold-driver.c -- a resident driver that HOLDS one serial port the
 * way a guest agent, a debug agent or a Serial-Over-LAN redirector does: it
 * opens the port's serial I/O BY_DRIVER|EXCLUSIVE, which disconnects the
 * terminal bound on it, and keeps it until unloaded.
 *
 * The port is the one whose device path has `/Serial(0x1)/Uart`: the
 * virtconsole port nr=1 test-sshd-console-held-qemu.sh adds on a
 * virtio-serial-pci device -- the shape of a test pool's resident guest agent
 * (VirtioSerialDxe gives serial I/O to virtconsole ports only). The console's
 * own port (ISA COM1 `Serial(0x0)`, or aarch64's PL011) never matches, and
 * exactly one port must, or it holds nothing and says so: holding the
 * console's port would take the console away.
 *
 * Output contract (exact lines the test compares):
 *   SERIALHOLD: held <device path>
 *   SERIALHOLD: FAIL <stage>
 *
 * UEFI is used directly: an exclusive firmware open is what is being
 * modelled, and AXL publishes none (AXL_ALLOW_UEFI, as every test in this
 * tree builds with).
 */

#include <axl.h>
#include <axl/axl-serial.h>
#include <axl/axl-str.h>
#include <axl/axl-sys.h>
#include <uefi/axl-uefi.h>

#define HOLD_MARK  "/Serial(0x1)/Uart"

static EFI_HANDLE m_held;

static int hold_main(AxlHandle image, AxlSystemTable *st);
static int hold_unload(AxlHandle image);

AXL_DRIVER(hold_main, hold_unload)

/* The one port to hold, and its path text (caller frees); NULL with
   @count set when not exactly one port matches. */
static AxlHandle
hold_find(
    char  **text_out,
    size_t *count
    )
{
    AxlHandle found = NULL;
    *text_out = NULL;
    *count    = 0;
    for (AxlHandle h = axl_serial_next(NULL); h != NULL; h = axl_serial_next(h)) {
        void *dp   = NULL;
        char *text = NULL;
        if (axl_handle_get_protocol(h, "device-path", &dp) == AXL_OK) {
            text = axl_device_path_to_text(dp);
        }
        if (text != NULL && axl_strstr(text, HOLD_MARK) != NULL) {
            (*count)++;
            axl_free(*text_out);
            *text_out = text;
            found     = h;
        } else {
            axl_free(text);
        }
    }
    if (*count != 1) {
        axl_free(*text_out);
        *text_out = NULL;
        return NULL;
    }
    return found;
}

static int
hold_main(
    AxlHandle       image,
    AxlSystemTable *st
    )
{
    (void)st;
    char     *text  = NULL;
    size_t    count = 0;
    AxlHandle h     = hold_find(&text, &count);
    if (h == NULL) {
        axl_printf("SERIALHOLD: FAIL %zu ports match %s\n", count, HOLD_MARK);
        return 0;
    }
    void      *iface = NULL;
    EFI_STATUS rc    = gBS->OpenProtocol((EFI_HANDLE)h, &gEfiSerialIoProtocolGuid, &iface,
                                         (EFI_HANDLE)image, (EFI_HANDLE)h,
                                         EFI_OPEN_PROTOCOL_BY_DRIVER
                                             | EFI_OPEN_PROTOCOL_EXCLUSIVE);
    if (EFI_ERROR(rc)) {
        axl_printf("SERIALHOLD: FAIL open %s\n", text);
    } else {
        m_held = (EFI_HANDLE)h;
        axl_printf("SERIALHOLD: held %s\n", text);
    }
    axl_free(text);
    return 0;
}

static int
hold_unload(
    AxlHandle image
    )
{
    if (m_held != NULL) {
        gBS->CloseProtocol(m_held, &gEfiSerialIoProtocolGuid, (EFI_HANDLE)image, m_held);
        m_held = NULL;
    }
    return 0;
}
