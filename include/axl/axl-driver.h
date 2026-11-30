/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/**
 * @file axl-driver.h
 *
 * UEFI driver lifecycle — load, start, connect, disconnect, unload.
 * No GLib equivalent (UEFI-specific).
 *
 * @code
 * AxlDriverHandle drv;
 * if (axl_driver_load("fs0:\\MyDriver.efi", &drv) == 0) {
 *     axl_driver_start(drv);
 *     axl_driver_connect(drv);
 *     // ... driver is active ...
 *     axl_driver_disconnect(drv);
 *     axl_driver_unload(drv);
 * }
 * @endcode
 *
 * **TPL rule.** UEFI 2.11 Table 7.3 allows `LoadImage()` and `StartImage()`
 * only below `TPL_CALLBACK`. Every call here that would reach either --
 * the loads, axl_driver_start, the ensure family when the protocol is not
 * yet published, axl_driver_load_dir -- refuses at `TPL_CALLBACK` or above:
 * it returns AXL_UNSUPPORTED before touching the firmware and logs one
 * error line naming the call and the rule. That includes every AxlLoop
 * callback (timers, I/O, idle) and any event notify. Load and start images
 * from an application, such as a Shell command or a launcher, or from a
 * driver's entry point (which runs inside its loader's `StartImage`, at
 * `TPL_APPLICATION`).
 *
 * The rule bites in practice, not only on paper. EDK2's `CoreFreePages`
 * hands freed pages back to the memory map and releases its lock -- which
 * dispatches pending callbacks -- before it applies the NX policy for free
 * memory to them. An image loaded in a callback dispatched there can land in
 * the pages of an application that just exited, and then be made RW +
 * execute-never under it: an instruction abort at its first call, on any
 * firmware with NX on free memory.
 */

#ifndef AXL_DRIVER_H
#define AXL_DRIVER_H

#include <axl/axl-macros.h>   /* AXL_CB_NOEXCEPT on callback declarations */

#include <stddef.h>

#include <axl/axl-sys.h>
#include <axl/axl-attempt.h>   /* AxlAttempt — axl_driver_load_dir_guarded */

#ifdef __cplusplus
extern "C" {
#endif

/// Opaque handle to a loaded driver image.
typedef void *AxlDriverHandle;

/**
 * @brief Caller-supplied identity for a buffer/embedded driver load.
 *
 * Passed to axl_driver_load_buffer_with_image_info (and the
 * shared-driver `_with_image_info` locate) to give a memory-loaded
 * image a real, renderable device path. A buffer load has no on-disk
 * `DevicePath`, so the firmware would otherwise leave
 * `LoadedImage->FilePath` and the handle's
 * `gEfiLoadedImageDevicePathProtocol` interface NULL — which the
 * aarch64 UEFI shell faults on while rendering (`dh -p` / `dh -v`).
 * Every field is optional; AXL fills sensible non-NULL defaults so the
 * resulting device path is never NULL.
 */
typedef struct {
    const char    *file_name;     ///< MEDIA_FILEPATH leaf, e.g. "doDriver.efi"; NULL -> derived from the load's filename, else the app's basename
    AxlHandle      device_handle; ///< optional: set LoadedImage->DeviceHandle; NULL -> left as the firmware set it
    const AxlGuid *vendor_guid;   ///< optional Vendor() node prepended to the synthesized path; NULL -> omitted
} AxlEmbeddedImageInfo;

// ===================================================================
// Protocol publishing
//
// AXL-typed wrappers over the firmware's InstallProtocolInterface /
// UninstallProtocolInterface. A driver (or any image) uses these to
// publish a protocol interface other code can locate — the core of a
// Type-A resident service / protocol-publisher driver. No <uefi/...>
// include or gBS-> drop-down required: AxlHandle is EFI_HANDLE and
// AxlGuid is binary-compatible with EFI_GUID.
// ===================================================================

/**
 * @brief Install a protocol interface on a handle.
 *
 * Publishes @p iface under @p guid so other images can find it via the
 * locate/handle APIs. To create a new handle for a fresh service, pass
 * a pointer to a NULL handle: the firmware allocates one and writes it
 * back through @p handle. To add another protocol to a handle you
 * already own, pass that handle.
 *
 * The interface is borrowed, not copied: @p iface must stay valid until
 * it is uninstalled. A resident driver that must outlive its own image
 * unload should allocate the interface from a boot-services pool (so the
 * AXL leak tracker doesn't reclaim it at image exit), not via
 * `axl_malloc`.
 *
 * @code
 * static AxlHandle  my_handle = NULL;   // fresh handle on first install
 * static MyIface    iface     = { ... };
 * axl_protocol_install(&MY_PROTOCOL_GUID, &iface, &my_handle);
 * @endcode
 *
 * @return AXL_OK on success, AXL_ERR on error.
 */
int
axl_protocol_install(
    const AxlGuid  *guid,     ///< protocol GUID (non-NULL)
    void           *iface,    ///< interface pointer to publish (non-NULL); borrowed, must outlive the install
    AxlHandle      *handle    ///< [in,out] handle to install on; if `*handle` is NULL a fresh handle is allocated and written back. Must be non-NULL.
);

/**
 * @brief Uninstall a protocol interface from a handle.
 *
 * Removes the @p guid / @p iface pairing previously installed with
 * axl_protocol_install. Pass the same interface pointer that was
 * installed. The firmware rejects the removal (AXL_ERR) if another
 * image still has the protocol open; uninstall during clean unload,
 * after dependents have closed it.
 *
 * @return AXL_OK on success, AXL_ERR on error.
 */
int
axl_protocol_uninstall(
    AxlHandle       handle,   ///< handle the protocol was installed on (non-NULL)
    const AxlGuid  *guid,     ///< protocol GUID (non-NULL)
    void           *iface     ///< the same interface pointer passed to axl_protocol_install (non-NULL)
);

// ===================================================================
// Driver Model binding — Type B (write a UEFI Driver Model driver)
// ===================================================================
//
// A Type-B driver binds to controllers that expose a particular protocol
// (PCI I/O, USB I/O, a custom bus protocol) — the standard UEFI Driver
// Model. The fiddly mechanics are what AXL manages for you:
//   - the EFIAPI Supported / Start / Stop thunks (marshalling
//     EFI_HANDLE <-> AxlHandle and EFI_STATUS <-> int, hiding the calling
//     convention);
//   - the OpenProtocol(BY_DRIVER) / CloseProtocol ownership bookkeeping
//     around `binds` — the load-bearing mechanic that tags controller
//     ownership and prevents double-binding;
//   - building and installing EFI_DRIVER_BINDING_PROTOCOL (Version,
//     ImageHandle, DriverBindingHandle) + EFI_COMPONENT_NAME2_PROTOCOL.
// You write three callbacks in pure AXL C — `AxlHandle`, no `EFI_HANDLE`,
// no EFIAPI, no OpenProtocol dance.
//
// v1 scope is the 90% case: "this driver binds to controllers exposing
// protocol X" (a device / function driver). Bus drivers
// (`RemainingDevicePath`, child-handle creation, Stop's child buffer) are
// deferred to v2; the raw EFI_DRIVER_BINDING_PROTOCOL stays available as the
// escape hatch for them.

/**
 * @brief A UEFI Driver Model binding — what to bind to, plus the three
 *        callbacks AXL drives for you.
 *
 * Fill this in and install it with axl_driver_binding_install from your
 * AXL_DRIVER entry point. AXL **copies** the descriptor, so a stack or static
 * AxlDriverBinding is fine — but @c name and the GUID @c binds points at are
 * borrowed and must outlive the driver (string and GUID literals are the
 * norm).
 */
typedef struct {
    /// Human-readable driver name, surfaced via EFI_COMPONENT_NAME2_PROTOCOL
    /// (the shell `drivers` listing). Required (non-NULL). Borrowed.
    const char    *name;

    /// The protocol GUID a controller must expose for this driver to manage
    /// it. AXL opens it BY_DRIVER to test and claim ownership. Borrowed.
    const AxlGuid *binds;

    /// Optional extra gate (NULL = manage any controller exposing @c binds).
    /// Called during Supported AFTER AXL has confirmed @c binds is present
    /// and openable BY_DRIVER. Return true to manage @p controller. Keep it
    /// side-effect-free — Supported is a pure query the firmware may run
    /// against many controllers.
    bool (*supported)(AxlHandle controller, void *ctx) AXL_CB_NOEXCEPT;

    /// Start managing @p controller. AXL has already opened @c binds
    /// BY_DRIVER (claiming ownership) and hands you the bound interface as
    /// @p iface — cast it to the real protocol type (e.g.
    /// `EFI_PCI_IO_PROTOCOL *`); operating it is the driver's job, the one
    /// unavoidable raw-EFI-type touch. Initialise the device, publish any
    /// child protocols. Return AXL_OK on success; on any other value AXL
    /// rolls back (CloseProtocol) and reports failure to ConnectController.
    int (*start)(AxlHandle controller, void *iface, void *ctx) AXL_CB_NOEXCEPT;

    /// Stop managing @p controller (DisconnectController / driver unload).
    /// Tear down what start built (uninstall child protocols, quiesce the
    /// device). AXL closes @c binds afterward. Return AXL_OK on success.
    int (*stop)(AxlHandle controller, void *ctx) AXL_CB_NOEXCEPT;

    /// Borrowed context passed to every callback (NULL if unused). Shared
    /// across all controllers this driver manages — key per-controller state
    /// by @p controller.
    void *ctx;
} AxlDriverBinding;

/**
 * @brief Install a Driver Model binding (Type B) — call once from your
 *        AXL_DRIVER entry point.
 *
 * Builds and installs an EFI_DRIVER_BINDING_PROTOCOL (with AXL's managed
 * Supported / Start / Stop thunks) plus an EFI_COMPONENT_NAME2_PROTOCOL on
 * the driver's own image handle, so the firmware's ConnectController drives
 * your @p db callbacks against matching controllers. AXL copies @p db (see
 * the lifetime note on AxlDriverBinding) and retains the binding record while
 * it is installed.
 *
 * **Teardown:** call axl_driver_binding_uninstall from your unload callback.
 * AXL also registers an axl_atexit hook as a safety net, and that net now
 * covers BOTH exit paths — app exit (AXL_APP / CRT0) and driver unload (via
 * axl_driver_cleanup, which the DriverEntry macros call). It used to cover
 * only the first, because a driver image never initialised the atexit table
 * and the registration silently failed.
 *
 * Uninstalling explicitly is still the right shape rather than a formality:
 * your unload callback runs BEFORE the drain, so a binding the firmware still
 * references fails teardown while you can still return non-zero and have the
 * firmware keep the image loaded. Left to the net, that failure is invisible.
 *
 * v1 installs **one binding per driver image** (on the image handle) — the
 * "device driver binds to protocol X" case. A second call returns AXL_ERR
 * (the firmware rejects a duplicate EFI_DRIVER_BINDING_PROTOCOL on the image
 * handle). A driver that must bind several protocols from one image uses the
 * raw EFI_DRIVER_BINDING_PROTOCOL escape hatch; multi-binding-per-image (one
 * binding per fresh handle) is a planned follow-on.
 *
 * @return AXL_OK on success; AXL_ERR on bad arguments (NULL @p db / @c name /
 *     @c binds / @c start / @c stop) or installation failure.
 */
int
axl_driver_binding_install(
    const AxlDriverBinding  *db   ///< the binding descriptor (copied)
);

/**
 * @brief Uninstall the Driver Model binding installed by
 *        axl_driver_binding_install.
 *
 * Removes the EFI_DRIVER_BINDING_PROTOCOL + EFI_COMPONENT_NAME2_PROTOCOL from
 * the image handle and frees the binding record. v1 tracks one binding per
 * image, so this takes no argument — it removes that binding.
 *
 * **Call this from a driver's unload callback.** AXL also registers the same
 * teardown via axl_atexit, and since axl_driver_init initialises that table
 * the hook now fires on BOTH exit paths — app exit (AXL_APP / CRT0) and driver
 * unload (axl_driver_cleanup). It used to fire only on the first, because a
 * driver image never initialised the table and the registration silently
 * failed.
 *
 * Uninstalling explicitly here is still required rather than merely tidy: it
 * runs BEFORE the drain, and it must follow disconnecting any controllers you
 * manage, because the firmware still references a bound binding and the
 * uninstall then FAILS. Left to the hook, that failure is invisible — the hook
 * cannot report and cannot disconnect for you. Calling this removes the hook,
 * so it never double-runs.
 *
 * @return AXL_OK if the binding was uninstalled and freed; AXL_ERR if no
 *     binding is installed, or if the firmware still references it (e.g. a
 *     controller is still bound — disconnect it first). On the latter the
 *     record is deliberately kept alive rather than freed-and-dangled.
 */
int
axl_driver_binding_uninstall(void);

/**
 * @brief Let this image's loaders load images packed by `axl-efi-pack`.
 *
 * A packed `.efi` is the `axl-pack-stub` with the original image
 * LZMA-compressed in its `.axlpack` section. Every AXL loader -- the
 * axl_driver_load* functions, the axl_driver_ensure* family,
 * axl_driver_load_dir, the axl_shared_driver_locate* family,
 * axl_image_load / axl_image_run, axl_service_start_embedded and
 * axl_service_reload, and the NIC-driver loads of AxlNet -- RECOGNISES a
 * packed image by its section table. Unpacking it needs the LZMA decoder
 * (about 11 KB of code), and this call is the only thing in libaxl that
 * links it into a loader: an image that never calls it never carries the
 * decoder, and refuses a packed image (AXL_ERR, and one warning,
 * `cannot load <name>: packed image, and packed-image support is not
 * enabled -- call axl_driver_support_packed() first`) rather than load
 * its stub.
 *
 * After the call, a packed image is unpacked in-process and the ORIGINAL
 * is handed to `LoadImage`, so the handle is the original image's and no
 * stub is resident; one that fails to unpack (corrupt, another
 * architecture) is refused with the pack status. Call it once, at start-up,
 * in any image that may load a driver or application someone built with
 * `axl-cc --compress` (CMake `COMPRESS`) or the SDK's own release wrap --
 * AxlService staging (axl_service_start_staged) enables it itself, as it
 * reads packed candidates anyway.
 *
 * Modelled on libarchive's `archive_read_support_filter_xz()`: support for
 * a format is linked by the call that asks for it.
 *
 * @return AXL_OK. Calling it again changes nothing.
 */
int
axl_driver_support_packed(void);

/**
 * @brief Load a driver image from a file path.
 *
 * Loads the .efi file into memory but does not start it.
 *
 * Loads a raw PE/COFF image. An image packed by `axl-efi-pack` requires
 * axl_driver_support_packed(): the loader decides by the file's CONTENT
 * (its section table), never its name, and a packed file is then unpacked
 * in-process and the original image loaded with the file's own device
 * path, so the returned handle is the ORIGINAL image's -- its
 * LoadedImage->FilePath is the file's, and no stub image stays resident.
 * Without that call a packed file is REFUSED (AXL_ERR, one warning naming
 * the file and the call to add), never loaded as its stub.
 *
 * Either way AXL reads the file itself, in reads of at most 64 KB, and hands
 * LoadImage the bytes together with the file's device path, so a raw image's
 * FilePath and DeviceHandle are the file's too. The firmware is never asked
 * to read the file in one large call -- on BMC virtual media such reads have
 * been measured coming back corrupt -- except when AXL cannot open the file
 * or learn its size. A file AXL can size but not read whole, an empty one,
 * or one over 64 MB is refused with a warning, not handed to the firmware.
 * @p path may name its volume by any shell mapping, not only an `fsN:`
 * alias.
 *
 * The file the RUNNING image was loaded from is refused (AXL_ERR, with an
 * error line), however its path is spelled -- another case, an 8.3 alias,
 * "." or ".." segments: loading the caller as a driver is never what a
 * driver load means. The same holds for axl_driver_load_sibling, the
 * axl_driver_ensure* family and the axl_shared_driver_locate* family.
 * Identity is the file as the filesystem stores it, so a copy of the image
 * in another file -- even under the same name in another directory -- is
 * not the image, and loads. axl_image_load and axl_image_run are NOT
 * refused: loading or running one's own path (a self-update probing the
 * file it staged over itself, a re-exec) is the caller's choice.
 *
 * **TPL:** call it below `TPL_CALLBACK`, from an application such as a
 * Shell command; at `TPL_CALLBACK` or above it returns AXL_UNSUPPORTED
 * and logs why (see the file's TPL rule).
 *
 * @return AXL_OK on success, AXL_ERR on error -- including a packed file
 *     that cannot be unpacked, which is logged with the pack status, and a
 *     packed file in an image that did not call
 *     axl_driver_support_packed(); neither is ever loaded as its stub.
 */
int
axl_driver_load(
    const char       *path,   ///< path to .efi driver (UTF-8)
    AxlDriverHandle  *handle  ///< [out] receives driver handle
);

/**
 * @brief Load a driver from the running app's own directory.
 *
 * Resolves @p file_name strictly within the directory the current
 * application image was loaded from (derived from
 * axl_app_image_path()), then loads it from that file — so the
 * loaded image gets a real on-disk MEDIA_FILEPATH device path (never
 * NULL). A raw image loads as it is; a packed one requires
 * axl_driver_support_packed() (see axl_driver_load); the handle is always
 * the original image's. Use
 * this to load a companion driver staged next to the app
 * while refusing to pick one up from anywhere else (an
 * attacker-controlled volume root, another `fsN:`, a parent
 * directory).
 *
 * @p file_name must be a bare filename: any `/`, `\\`, or `:` is
 * rejected so the name cannot escape the app directory.
 *
 * **TPL:** call it below `TPL_CALLBACK`, from an application such as a
 * Shell command; at `TPL_CALLBACK` or above it returns AXL_UNSUPPORTED
 * and logs why (see the file's TPL rule).
 *
 * @return AXL_OK on success (`*out_handle` is set); AXL_INVALID if
 *     @p file_name contains a path separator or drive prefix; AXL_ERR
 *     on NULL arguments, when the app has no filesystem image path
 *     (network / RAM-disk boot), or for a packed file that cannot be
 *     unpacked or was not enabled (axl_driver_support_packed());
 *     AXL_NOT_FOUND if the file is not
 *     present in the app directory. `*out_handle` is set to NULL on
 *     any failure.
 */
AxlStatus
axl_driver_load_sibling(
    const char       *file_name,  ///< bare driver filename (no '/', '\\', or ':'), e.g. "doDriver.efi"
    AxlDriverHandle  *out_handle  ///< [out] receives driver handle
);

/**
 * @brief Load a driver image from a memory buffer.
 *
 * Buffer-source counterpart to axl_driver_load. Calls
 * `gBS->LoadImage` with `SourceBuffer`/`SourceSize`, then synthesizes
 * a renderable device path for the loaded image (see
 * axl_driver_load_buffer_with_image_info) so the image's
 * `LoadedImage->FilePath` and the handle's
 * `gEfiLoadedImageDevicePathProtocol` interface are never NULL. The
 * synthesized leaf name defaults to the app's basename here; callers
 * that want to name the driver (or set DeviceHandle / a Vendor GUID)
 * use axl_driver_load_buffer_with_image_info.
 *
 * Used by tools that `.incbin` a companion driver into the app to
 * ship as a single binary. For the higher-level AxlService case use
 * axl_service_start_embedded — this primitive is for
 * non-AxlService drivers that still need per-call LoadOptions or
 * explicit handle tracking.
 *
 * The driver is loaded but NOT started.
 *
 * @p buf may hold a raw PE/COFF image, or -- packed requires
 * axl_driver_support_packed() -- one packed by `axl-efi-pack` (the whole
 * wrapped .efi file); a packed one is unpacked in-process and the returned
 * handle is the original image's, never the stub's. Without that call a
 * packed buffer is refused (AXL_ERR), never loaded as the stub.
 *
 * **TPL:** call it below `TPL_CALLBACK`, from an application such as a
 * Shell command; at `TPL_CALLBACK` or above it returns AXL_UNSUPPORTED
 * and logs why (see the file's TPL rule).
 *
 * @return AXL_OK on success (`*out_handle` is set); AXL_ERR on
 *     argument validation failure, a packed image that cannot be
 *     unpacked (logged with the pack status) or was not enabled
 *     (axl_driver_support_packed()), or LoadImage failure
 *     (`*out_handle` is set to NULL).
 */
int
axl_driver_load_buffer(
    const unsigned char *buf,         ///< driver image bytes (must be non-NULL)
    size_t               len,         ///< length in bytes (must be > 0)
    AxlDriverHandle     *out_handle   ///< [out] driver handle for set_load_options/start/unload
);

/**
 * @brief Load a driver from a memory buffer with a caller-set identity.
 *
 * Like axl_driver_load_buffer, but lets the caller populate the
 * loaded image's identity via @p info so `dh -p` / `dh -v` show real
 * values and the aarch64 shell does not fault on a NULL device path.
 * After `gBS->LoadImage`, AXL reads the image's ImageBase/ImageSize
 * back from EFI_LOADED_IMAGE_PROTOCOL and installs a device path of
 * the form
 * `[Vendor(info->vendor_guid)] / MemoryMapped(EfiBootServicesCode,
 * ImageBase, ImageBase+ImageSize) / FilePath("\\<file_name>")`,
 * setting both `LoadedImage->FilePath` (the FilePath portion) and the
 * handle's `gEfiLoadedImageDevicePathProtocol` interface, plus
 * `LoadedImage->DeviceHandle` when @p info supplies one.
 *
 * @p info may be NULL (equivalent to axl_driver_load_buffer). Any
 * unset @p info field falls back to a non-NULL default; identity
 * synthesis is best-effort — if it fails the driver still loads
 * (AXL_OK) and a warning is logged, leaving the firmware's defaults.
 *
 * Like axl_driver_load_buffer, @p buf may be raw or -- packed requires
 * axl_driver_support_packed() -- packed by `axl-efi-pack`; the identity
 * above is given to the ORIGINAL image.
 *
 * **TPL:** call it below `TPL_CALLBACK`, from an application such as a
 * Shell command; at `TPL_CALLBACK` or above it returns AXL_UNSUPPORTED
 * and logs why (see the file's TPL rule).
 *
 * @return AXL_OK on success (`*out_handle` is set); AXL_ERR on
 *     argument validation failure, a packed image that cannot be
 *     unpacked (logged with the pack status) or was not enabled
 *     (axl_driver_support_packed()), or LoadImage failure
 *     (`*out_handle` is set to NULL).
 */
int
axl_driver_load_buffer_with_image_info(
    const unsigned char        *buf,        ///< driver image bytes (must be non-NULL)
    size_t                      len,        ///< length in bytes (must be > 0)
    const AxlEmbeddedImageInfo *info,       ///< loaded-image identity; NULL -> defaults
    AxlDriverHandle            *out_handle  ///< [out] driver handle for set_load_options/start/unload
);

/**
 * @brief Start a loaded driver image.
 *
 * Calls the driver's entry point. The driver registers its
 * binding protocol(s) but does not yet bind to devices.
 *
 * Once the entry point has returned, any load-options copy installed by
 * axl_driver_set_load_options() is taken back: the image's
 * `LoadedImage->LoadOptions` is cleared (if it still points at the copy) and
 * the copy freed. An image therefore reads its options during its entry
 * point and copies whatever it needs later. Taking them back here, not at
 * unload, is what keeps a launcher from leaking them: it typically exits
 * while the driver stays resident, and the eventual unload runs in another
 * image.
 *
 * **TPL:** call it below `TPL_CALLBACK`, from an application such as a
 * Shell command; at `TPL_CALLBACK` or above it returns AXL_UNSUPPORTED
 * and logs why (see the file's TPL rule).
 *
 * @return AXL_OK on success, AXL_ERR on error.
 */
int
axl_driver_start(
    AxlDriverHandle handle  ///< driver handle from axl_driver_load
);

/**
 * @brief Connect a driver to all matching device handles.
 *
 * Triggers the driver's Supported/Start sequence for each
 * compatible device. Call after axl_driver_start.
 *
 * @return AXL_OK on success, AXL_ERR on error.
 */
int
axl_driver_connect(
    AxlDriverHandle handle  ///< driver handle
);

/**
 * @brief Disconnect a driver from all devices.
 *
 * Triggers the driver's Stop sequence for each bound device.
 *
 * @return AXL_OK on success, AXL_ERR on error.
 */
int
axl_driver_disconnect(
    AxlDriverHandle handle  ///< driver handle
);

/**
 * @brief Unload a driver image from memory.
 *
 * The driver must be disconnected first. Also frees any load-options
 * copy still installed via axl_driver_set_load_options() on this handle
 * (one set but never started) -- AFTER gBS->UnloadImage succeeds. Nothing is
 * released before a call that can refuse: when the unload is refused the
 * image stays resident with its load options, and the copy is freed by the
 * unload that later succeeds.
 *
 * Safe to call on an image the firmware already unloaded — it auto-unloads
 * an image whose entry point returned an error (and any application). This
 * detects that case, releases only the still-live AXL-tracked resources,
 * skips the redundant UnloadImage, and returns AXL_OK; it never double-frees
 * a synthesized device path the firmware already reclaimed.
 *
 * A buffer-loaded image's synthesized identity (its LoadedImageDevicePath
 * and LoadedImage->FilePath) is released only AFTER UnloadImage succeeds:
 * when the driver's Unload refuses, the image stays resident with that
 * identity intact, and AXL_ERR is returned.
 *
 * @return AXL_OK on success, AXL_ERR on error (including a refused unload).
 */
int
axl_driver_unload(
    AxlDriverHandle handle  ///< driver handle
);

/**
 * @brief Set load options on a loaded driver image.
 *
 * Provides configuration data (e.g., a URL) that the driver reads
 * from EFI_LOADED_IMAGE_PROTOCOL.LoadOptions during startup.
 * The data is copied internally — caller's buffer can be freed after.
 * The copy is owned by AXL and lives until the image's entry point has
 * returned: axl_driver_start() then clears `LoadOptions` and frees it, so the
 * driver must copy anything it needs past its entry point. A subsequent set
 * on the same handle replaces the copy, and axl_driver_unload() frees one
 * that was never started. Pass NULL data to clear load options and free any
 * previous copy. Call between axl_driver_load and axl_driver_start.
 *
 * AXL tracks at most 16 outstanding driver handles with load options
 * — a 17th call returns AXL_ERR and frees the would-be copy without
 * touching firmware state. Sequential load/unload is the realistic
 * case; if you legitimately need more concurrent driver instances
 * with load options, bump LOAD_OPTIONS_TABLE_SIZE in
 * src/util/axl-driver.c.
 *
 * @return AXL_OK on success, AXL_ERR on bad arguments, alloc failure,
 *     HandleProtocol failure, or tracking-table-full.
 */
int
axl_driver_set_load_options(
    AxlDriverHandle  handle,  ///< driver handle from axl_driver_load
    const void      *data,    ///< option data (copied; NULL to clear)
    size_t           size     ///< option data size in bytes
);

/**
 * @brief Initialize the AXL runtime for a DXE driver.
 *
 * Drivers don't use AXL_APP / int main(). Call this from
 * DriverEntry to set up firmware table pointers (gST/gBS/gRT)
 * and I/O streams so axl_printf, axl_malloc, etc. work.
 *
 * It ALSO runs the image's C++ global constructors (`.init_array`)
 * and initialises the `axl_atexit` table they register destructors
 * into — the two are one step, because `axl_atexit` refuses
 * registration while its table is NULL, so constructing without it
 * would drop every destructor silently.
 *
 * **That makes this half of a pair.** A hand-written `DriverEntry`
 * MUST call @ref axl_driver_cleanup on both exit paths — from its
 * unload callback, and before returning a failure status from
 * `DriverEntry` itself (the firmware does not call `Unload` for an
 * image whose entry failed). The `AXL_DRIVER` / `AXL_SHARED_DRIVER`
 * / `AXL_SERVICE_DRIVER` macros do this for you; the manual shape
 * below does not.
 *
 * Most drivers don't need to call this directly — the
 * `AXL_DRIVER(entry, unload)` macro in `<axl.h>` emits the
 * DriverEntry stub and wires `axl_driver_init` automatically.
 * Use this manual path only when your driver publishes
 * spec-defined UEFI protocols (`EFI_SIMPLE_FILE_SYSTEM_PROTOCOL`,
 * `EFI_BLOCK_IO_PROTOCOL`, etc.) and you've opted into
 * `<uefi/axl-uefi.h>` for the spec types — in that case cast
 * the firmware-supplied `EFI_HANDLE` / `EFI_SYSTEM_TABLE *` to
 * the AXL parameter types at the call site (the underlying
 * pointers are bit-identical; the cast is a typing-only
 * formality).
 *
 * @code
 * // AXL-only driver:
 * static int my_main(AxlHandle image, AxlSystemTable *st);
 * static int my_unload(AxlHandle image);
 * AXL_DRIVER(my_main, my_unload)
 *
 * // Spec-protocol publisher (tier 2):
 * EFI_STATUS EFIAPI DriverEntry(EFI_HANDLE h, EFI_SYSTEM_TABLE *st) {
 *     axl_driver_init((AxlHandle)h, (AxlSystemTable *)st);
 *     ...
 * }
 * @endcode
 */
/// @see axl_driver_cleanup
void
axl_driver_init(
    AxlHandle        image_handle,  ///< image handle from DriverEntry
    AxlSystemTable  *system_table   ///< system table from DriverEntry
);

/**
 * @brief Run the driver image's C++ global destructors and
 *        `axl_atexit` callbacks.
 *
 * LIFO, then the table holding them is released. This is the
 * counterpart to the constructor half of `axl_driver_init` — it
 * does **not** undo that function's other work (the firmware
 * globals and the stream layer stay up; they belong to the image,
 * which the firmware is about to reclaim).
 *
 * Most drivers don't need to call this directly — `AXL_DRIVER`,
 * `AXL_SHARED_DRIVER` and `AXL_SERVICE_DRIVER` all call it from
 * the stubs they emit. Call it yourself only from a hand-written
 * `DriverEntry` that calls `axl_driver_init` directly (the tier-2
 * spec-protocol shape shown above) — otherwise the image's
 * destructors never run.
 *
 * **Two exit paths, and a hand-written entry must cover both:**
 *
 * - **Unload** — from your unload callback, AFTER your own teardown
 *   and only if it succeeded. Ordering: an unload callback may
 *   legitimately read globals, and the reverse order would hand it
 *   destructed state. Success-only: a failing unload leaves the
 *   image RESIDENT (the firmware surfaces the status from
 *   `gBS->UnloadImage` and keeps the image loaded), so destructing
 *   its globals would leave a live image on torn-down state — and
 *   nothing is lost, because a retried unload re-enters and drains.
 * - **Entry failure** — before returning a non-zero status from
 *   `DriverEntry`. EDK2 unloads a failed image through
 *   `CoreUnloadAndCloseImage`, which never invokes the image's
 *   `Unload`, so your unload callback does **not** run and this is
 *   the only chance to undo the constructors.
 *
 * Idempotent — a second call is a no-op, so a consumer whose own
 * unload function calls this while using a macro whose stub also
 * calls it does not double-run destructors.
 *
 * Its LAST step returns the C library's heap (the region newlib's
 * `malloc`, and so `operator new`, allocate from) to the firmware,
 * which does not reclaim an image's pages when it unloads. So this
 * must be the last thing the image does before returning: nothing
 * after it may call `malloc`, `free` or `new` -- and in C++ that
 * includes the destructor of any local still in scope at the call
 * (a `std::vector` declared in your entry function is destroyed
 * AFTER the `return` that follows it; let it go out of scope first).
 * Memory from `axl_malloc` is unaffected.
 *
 * Do NOT call this from an `AXL_SERVICE_DRIVER` service's own
 * teardown: the service's unload stub runs the same cleanup itself
 * and releases the heap only after its registry sweep, which may
 * still free into it.
 *
 * @note **TPL.** UEFI allows `UnloadImage()` up to `TPL_CALLBACK`,
 *       so an unload may be issued from a timer notify (a resident
 *       service that stops itself when the Shell exits does), and
 *       destructors can then run at `TPL_CALLBACK`, where
 *       `gBS->WaitForEvent` returns `EFI_UNSUPPORTED`. A
 *       destructor must not block on an event or a synchronous
 *       network wait; do that work in your unload callback, which
 *       has the same constraint but is yours to reason about.
 *
 * @note C++ static destructors register through `__cxa_atexit` at
 *       run time, not through `.fini_array`; AXL never walks
 *       `.fini_array`, so a function marked
 *       `__attribute__((destructor))` does NOT run here. Use a
 *       global object's destructor, or `axl_atexit`.
 *
 * @see axl_driver_init
 */
void
axl_driver_cleanup(void);

/**
 * @brief Set the unload callback for the current driver image.
 *
 * Call from DriverEntry to register a cleanup function that runs
 * when the driver is unloaded. The callback has EFIAPI calling
 * convention — declare it as:
 *   EFI_STATUS EFIAPI MyUnload(EFI_HANDLE ImageHandle)
 *
 * Cleanup contract — what the firmware does NOT do for you:
 *
 *   - Services registered via `axl_protocol_register` /
 *     `axl_protocol_register_multiple` are NOT auto-released. The
 *     AXL protocol registry never owned the install; it issued a
 *     `gBS->InstallProtocolInterface` and forgot. The unload
 *     callback must walk every protocol the driver published and
 *     call `axl_protocol_unregister` for each. Forgetting leaves
 *     dangling handle entries that point at freed driver memory —
 *     subsequent `LocateProtocol` calls hand consumers a stale
 *     vtable and the next dispatch faults.
 *   - Heap allocations made via `axl_malloc` are not auto-freed.
 *     Call `axl_mem_dump_leaks` (DEBUG builds) at the end of your
 *     unload callback to see what was missed. Note a driver has no
 *     `_axl_cleanup`, so it never prints the teardown verdict an
 *     `AXL_APP` does — the report you get is the diagnostic form,
 *     headed `(live allocations)`, and AXL's QEMU harness does not
 *     score it. Read it yourself.
 *   - Events / timers created via the AxlLoop or backend layer
 *     stay live; close them with the matching `_close` calls.
 *
 * `sdk/examples/driver.c` shows the canonical shape.
 *
 * @return AXL_OK on success, AXL_ERR on error.
 */
int
axl_driver_set_unload(
    void *unload_fn   ///< EFIAPI unload function pointer
);

/// @cond INTERNAL
/* Bracket the AXL_DRIVER macro's call into the consumer's entry function
 * (internal; not for direct use). Inside it, an axl_exit with an EFI error is
 * known to make the firmware unload the image -- EDK2's StartImage does that
 * without calling the image's Unload -- so the exit runs the image's
 * destructors and releases its C library heap instead of keeping both as for a
 * resident driver. Declared here, not in axl.h, so it has C linkage in a C++
 * driver. */
void _axl_driver_entry_begin(void);
void _axl_driver_entry_end(void);
/// @endcond

/**
 * @brief Get the load options that were passed to the current image.
 *
 * Returns a UTF-8 copy of the load options string. Caller frees
 * with axl_free(). Useful for drivers that receive configuration
 * (e.g., a URL) via LoadOptions.
 *
 * @return options string, or NULL if no options or on error.
 */
char *
axl_driver_get_load_options(void);

/**
 * @brief Get the LoadOptions buffer as raw bytes (no encoding conversion).
 *
 * UEFI shell launches pass `LoadOptions` as a UCS-2 string —
 * axl_driver_get_load_options is the right entry point for that.
 * Programmatic loaders (axl_driver_set_load_options) pass arbitrary
 * bytes; this entry point hands them back unchanged.
 *
 * Used by AxlService to read its UTF-8 axl_config_to_string payload
 * without misinterpreting it as UCS-2.
 *
 * The pointer is borrowed and, when the image was started by
 * axl_driver_start() or the axl_driver_ensure family, valid only during the
 * entry point: the loader takes its copy back when the entry point returns.
 * Copy what you need before returning (AXL_SERVICE_DRIVER does).
 *
 * @return AXL_OK on success (out params populated with a borrowed
 *     pointer into the firmware's LoadedImage struct — do NOT free),
 *     AXL_ERR if the image has no LoadOptions or HandleProtocol
 *     failed.
 */
int
axl_driver_get_load_options_raw(
    const void **out_buf,    ///< [out] borrowed pointer into LoadedImage
    size_t      *out_size    ///< [out] LoadOptionsSize in bytes
);

/**
 * @brief Get the filesystem path the current image was loaded from.
 *
 * Returns the UTF-8 path WITHIN its volume, like "\\drivers\\MyDriver.efi"
 * -- the loaded image's FILEPATH node, with no volume prefix. For a
 * volume-qualified path ("FS0:\\drivers\\MyDriver.efi") use
 * axl_app_image_path, and for a file beside the image
 * axl_app_image_dir_path.
 * Caller frees with axl_free().
 *
 * Same contract as axl_app_image_path for the same condition: an image
 * that was NOT loaded from a file — a buffer / memory load, whose device
 * path AXL synthesizes after the fact — returns NULL rather than a
 * volume-less path naming a file it never came from.
 *
 * @return path string, or NULL if this image was not loaded from a file
 *     (or the loaded-image protocol carried no FILEPATH node).
 */
char *
axl_driver_get_image_path(void);

/**
 * @brief Connect controllers on a specific handle.
 *
 * Triggers driver binding for one handle (e.g., after installing
 * a filesystem protocol on a new handle). More targeted than
 * axl_driver_connect which reconnects all handles.
 *
 * @return AXL_OK on success, AXL_ERR on error.
 */
int
axl_driver_connect_handle(
    void *handle  ///< handle to connect (from axl_protocol_register, etc.)
);

/**
 * @brief Disconnect all drivers from a specific controller handle.
 *
 * Symmetric counterpart to axl_driver_connect_handle: triggers the Stop
 * sequence of every driver currently managing @p handle (the firmware is
 * asked to disconnect all drivers and all children). Use it to release a
 * controller you bound — for example a Type-B `AxlDriverBinding` example
 * tearing down the controller it drove, so its `stop` callback runs.
 *
 * Note the handle kinds differ from axl_driver_disconnect: that takes a
 * loaded *driver-image* handle (from axl_driver_load) and detaches that
 * driver from the devices it bound; this takes a *controller* handle and
 * detaches the drivers bound to it. They are the two sides of the same
 * relation.
 *
 * @return AXL_OK on success, including when no driver was managing the
 *     handle (a no-op). EFI_NOT_FOUND is also mapped to AXL_OK as a
 *     defensive symmetry with axl_driver_connect_handle; AXL_ERR on a NULL
 *     handle or a real disconnect failure.
 */
int
axl_driver_disconnect_handle(
    void *handle  ///< controller handle to disconnect (non-NULL)
);

/**
 * @brief Find a driver file on disk without loading it.
 *
 * Walks the same search order axl_driver_ensure() uses (image's own
 * directory, image's `drivers/<arch>/`, image's `drivers/`, other
 * volumes' `drivers/<arch>/`) and writes the first matching existing
 * path to @p out.
 *
 * Useful when the caller needs to control the LoadImage / StartImage
 * lifecycle directly — for example, to set load options between the
 * two for a driver that takes per-invocation configuration:
 * @code
 * char path[256];
 * if (axl_driver_locate("axl-webfs-dxe.efi", path, sizeof(path)) != 0) {
 *     axl_printf("axl-webfs-dxe.efi not found\n");
 *     return 1;
 * }
 * AxlDriverHandle h;
 * axl_driver_load(path, &h);
 * axl_driver_set_load_options(h, url_w, url_size);
 * axl_driver_start(h);
 * @endcode
 *
 * The running image's own file is never a candidate: a @p driver_name
 * equal to the image's file name finds the next match (e.g. a
 * `drivers/<arch>/` copy), not the image.
 *
 * Same trust caveat as axl_driver_ensure: searches every mounted FAT
 * volume. Don't pass attacker-controlled @p driver_name.
 *
 * @return AXL_OK on success (path written to @p out), AXL_ERR if the driver
 *     wasn't found or @p out is too small to hold the result.
 */
int
axl_driver_locate(
    const char *driver_name,  ///< driver filename (e.g. "axl-webfs-dxe.efi")
    char       *out,          ///< [out] receives full path on success
    size_t      out_size      ///< capacity of @p out in bytes
);

/**
 * @brief Ensure a protocol-providing driver is loaded.
 *
 * If @p protocol_guid is already registered (LocateProtocol succeeds),
 * returns 0 immediately. Otherwise searches for @p driver_name and
 * loads + starts the first match found, in this order:
 *
 *   1. `<image_dir>/<driver_name>` in the running image's own directory
 *      (the sibling) — a co-located driver is the most specific intent
 *      and wins over a stale copy elsewhere
 *   2. `drivers/<arch>/<driver_name>` on the volume the running image
 *      booted from
 *   3. `drivers/<driver_name>` at the running image's volume root
 *   4. `drivers/<arch>/<driver_name>` on every other mounted FAT volume
 *
 * The arch suffix is "x64" or "aa64", matching the running image's
 * architecture. After a candidate load+start, LocateProtocol is
 * re-checked; if the protocol still isn't registered that candidate is
 * unloaded and the search continues, ultimately returning
 * `AXL_NOT_FOUND` if no candidate publishes it.
 *
 * Safe to call multiple times — repeats short-circuit at step 1.
 * EFI_ALREADY_STARTED on StartImage is treated as success.
 *
 * Typical use, before touching a driver-provided protocol. Note the
 * cast: `EFI_RAM_DISK_PROTOCOL_GUID` is an `EFI_GUID` from the
 * generated UEFI headers; AxlGuid is layout-compatible, so a const
 * cast lets callers pass it through without including any UEFI
 * headers in their own public surface:
 * @code
 * if (axl_driver_ensure((const AxlGuid *)&EFI_RAM_DISK_PROTOCOL_GUID,
 *                       "RamDiskDxe.efi") != 0) {
 *     axl_printf("RamDiskDxe.efi not available\n");
 *     return 1;
 * }
 * @endcode
 *
 * **Trust model.** This function will load the first matching .efi
 * file off any mounted FAT volume — including a USB stick the user
 * just plugged in. UEFI executes loaded drivers with full firmware
 * privileges. Only call this with driver names you trust, and don't
 * call it with attacker-controlled @p driver_name values.
 *
 * **TPL:** an already-published protocol is AXL_OK at any TPL. A load is
 * made only below `TPL_CALLBACK`; at `TPL_CALLBACK` or above it returns
 * AXL_UNSUPPORTED and logs why (see the file's TPL rule).
 *
 * @return AXL_OK if the protocol is registered (was already, or after
 *     loading the driver); AXL_NOT_FOUND if no candidate path yielded a
 *     driver that loaded, started, and registered the protocol; AXL_ERR
 *     only on a NULL @p protocol_guid or @p driver_name.
 */
AxlStatus
axl_driver_ensure(
    const AxlGuid *protocol_guid,  ///< protocol GUID to look up (must be non-NULL)
    const char    *driver_name     ///< driver filename (e.g. "RamDiskDxe.efi")
);

/**
 * @brief Ensure a protocol-providing driver is loaded, with embedded
 *        fallback and optional caller override.
 *
 * Generalizes axl_driver_ensure() for tools that ship a driver blob
 * baked into the .efi binary itself, so they work as self-contained
 * binaries on minimal firmware that omits the corresponding optional
 * UEFI 2.6+ DXE module.
 *
 * Resolution order:
 *   1. `LocateProtocol(protocol_guid)` — short-circuit if firmware
 *      already provides the protocol. Most OEM firmware (Dell, HP,
 *      Supermicro) ships RamDiskDxe and similar in their firmware
 *      volume; this is the common path.
 *   2. If `override_name` is non-NULL, search disk for that name only
 *      using axl_driver_ensure()'s 4-path search. The embedded blob
 *      is NOT used as a fallback — caller explicitly opted into a
 *      specific external driver.
 *   3. Otherwise, search disk for `driver_name` using the same 4-path
 *      search. If found, load + start it.
 *   4. If still not registered and `embedded_buf` is non-NULL, call
 *      `LoadImage(SourceBuffer=embedded_buf, SourceSize=embedded_len)`
 *      followed by `StartImage`. No filesystem access.
 *
 * The embedded path is the safety net — it lets the tool work on
 * firmware that ships neither the protocol nor a user-staged copy.
 *
 * `axl_driver_ensure(g, n)` is exactly `axl_driver_ensure_with_embedded(
 * g, n, NULL, 0, NULL, NULL, 0)`.
 *
 * **LoadOptions** (`load_options` / `load_options_size`): when
 * non-NULL, AXL installs the bytes into the loaded image's
 * `EFI_LOADED_IMAGE_PROTOCOL.LoadOptions` BEFORE `StartImage` is
 * called, via the same axl_driver_set_load_options path, and takes the
 * copy back once `StartImage` returns, as axl_driver_start() does -- the
 * driver reads them in its entry point. Applied on BOTH the disk-load
 * path (steps 2/3) and the embedded path (step 4). Skipped on the
 * step-1 short-circuit — the firmware-provided protocol implies a
 * driver instance the consumer doesn't own. Used by AxlService to
 * ship a foreground process's options through to the driver image
 * (typically via axl_config_to_string).
 *
 * Trust caveat (same as axl_driver_ensure): step 3 will load the first
 * matching .efi off any mounted FAT volume. Don't pass attacker-
 * controlled @p driver_name or @p override_name. The embedded buffer
 * is whatever the build system baked in — caller's responsibility to
 * verify provenance.
 *
 * **TPL:** an already-published protocol is AXL_OK at any TPL. A load is
 * made only below `TPL_CALLBACK`; at `TPL_CALLBACK` or above it returns
 * AXL_UNSUPPORTED and logs why (see the file's TPL rule).
 *
 * @return AXL_OK if the protocol is registered (was already, or after
 *     loading); AXL_NOT_FOUND if the disk search (and the embedded
 *     fallback, when attempted) all failed to produce a registered
 *     protocol; AXL_ERR only on a NULL @p protocol_guid or @p driver_name.
 */
AxlStatus
axl_driver_ensure_with_embedded(
    const AxlGuid       *protocol_guid,    ///< protocol GUID to look up (must be non-NULL)
    const char          *driver_name,      ///< canonical driver filename, e.g. "RamDiskDxe.efi"
    const unsigned char *embedded_buf,     ///< embedded .efi bytes (may be NULL)
    size_t               embedded_len,     ///< length of embedded_buf in bytes (0 if NULL)
    const char          *override_name,    ///< user-provided override name (may be NULL)
    const void          *load_options,     ///< LoadOptions to install pre-Start (may be NULL)
    size_t               load_options_size ///< size of @p load_options in bytes (0 if NULL)
);

/**
 * @brief Ensure a protocol-providing driver is loaded from **exactly one
 *     named file** — no search, no embedded fallback.
 *
 * The pinned sibling of axl_driver_ensure_with_embedded. That
 * function's 4-path search is a convenience; it is also a hazard when
 * two copies of the same driver filename exist on the box, because the
 * search order — not the caller — decides which one wins. A caller that
 * staged the image it wants and knows where it put it says so here and
 * takes the search out of the picture entirely. `override_name` does
 * NOT cover this: it substitutes a *name* into the same search, so it
 * cannot separate two files that share a name.
 *
 * Resolution:
 *   1. `LocateProtocol(protocol_guid)` — short-circuit if the protocol
 *      is already registered (same as the searching variants; the
 *      already-published instance is not the caller's to re-configure,
 *      so @p load_options is ignored on this path).
 *   2. Load @p driver_path, install @p load_options if any, `StartImage`,
 *      then verify the protocol got registered. If it did not, the image
 *      is unloaded and this reports failure — it does not fall back to
 *      anything.
 *
 * **TPL:** an already-published protocol is AXL_OK at any TPL. A load is
 * made only below `TPL_CALLBACK`; at `TPL_CALLBACK` or above it returns
 * AXL_UNSUPPORTED and logs why (see the file's TPL rule).
 *
 * @return AXL_OK if the protocol is registered (was already, or after
 *     loading @p driver_path); AXL_NOT_FOUND if @p driver_path could not
 *     be loaded, failed to start, or started without registering the
 *     protocol; AXL_INVALID on a NULL @p protocol_guid or
 *     @p driver_path.
 */
AxlStatus
axl_driver_ensure_from_path(
    const AxlGuid *protocol_guid,     ///< protocol GUID to look up (must be non-NULL)
    const char    *driver_path,       ///< exact path to the driver .efi, e.g. "fs0:\\drivers\\x64\\my-dxe.efi"
    const void    *load_options,      ///< LoadOptions to install pre-Start (may be NULL)
    size_t         load_options_size  ///< size of @p load_options in bytes (0 if NULL)
);

/**
 * @brief Ensure a protocol is registered by loading an EMBEDDED driver
 *     image directly — **no disk search**.
 *
 * The embedded-blob sibling of axl_driver_ensure_from_path. Where
 * axl_driver_ensure_with_embedded searches 4 disk paths and only falls
 * back to the embedded blob on a miss, this loads the blob straight away.
 * That matters for the "ship as one binary" model: the search looks at
 * `<image_dir>/<driver_name>` first, so a stale loose driver an older
 * install left beside the launcher would shadow the newer image baked into
 * this binary. Loading the blob directly takes the search — and that
 * hazard — out of the picture entirely, the mirror image of what
 * axl_driver_ensure_from_path does for a pinned disk file.
 *
 * Resolution:
 *   1. `LocateProtocol(protocol_guid)` — short-circuit if already
 *      registered (same as the other variants; the published instance is
 *      not the caller's to re-configure, so @p load_options is ignored on
 *      this path — e.g. an OEM firmware-volume driver already dispatched).
 *   2. LoadImage the blob from memory, install @p load_options if any,
 *      `StartImage`, then verify the protocol got registered. If it did
 *      not, the image is unloaded and this reports failure — no fallback.
 *
 * **TPL:** an already-published protocol is AXL_OK at any TPL. A load is
 * made only below `TPL_CALLBACK`; at `TPL_CALLBACK` or above it returns
 * AXL_UNSUPPORTED and logs why (see the file's TPL rule).
 *
 * @return AXL_OK if the protocol is registered (was already, or after
 *     loading the blob); AXL_NOT_FOUND if the blob failed to load, start,
 *     or register; AXL_INVALID on a NULL @p protocol_guid / @p embedded_buf
 *     or a zero @p embedded_len.
 */
AxlStatus
axl_driver_ensure_embedded_only(
    const AxlGuid       *protocol_guid,     ///< protocol GUID to look up (must be non-NULL)
    const unsigned char *embedded_buf,      ///< embedded driver .efi bytes (must be non-NULL)
    size_t               embedded_len,      ///< length of @p embedded_buf (must be > 0)
    const char          *driver_name,       ///< OPTIONAL image name for `dh`/diagnostics and the
                                            ///< synthesized device path. May be NULL — never used
                                            ///< to search, since there is no search.
    const void          *load_options,      ///< LoadOptions to install pre-Start (may be NULL)
    size_t               load_options_size  ///< size of @p load_options in bytes (0 if NULL)
);

/**
 * @brief Load, start, and connect all .efi drivers in a directory.
 *
 * Scans @p dir_path for files matching @p pattern (glob, e.g. "*.efi").
 * Each matching file is loaded, started, and connected. On return,
 * @p loaded_count receives the number of drivers successfully started.
 * Pass NULL for @p pattern to match all .efi files.
 *
 * Loading an arbitrary .efi can hang or fault the box, and this
 * function offers no protection against that: one bad driver in
 * @p dir_path wedges the machine, and the next boot walks the same
 * directory in the same order and wedges identically. Use
 * axl_driver_load_dir_guarded() where that matters.
 *
 * **TPL:** call it below `TPL_CALLBACK`, from an application such as a
 * Shell command; at `TPL_CALLBACK` or above it returns AXL_UNSUPPORTED
 * and logs why (see the file's TPL rule).
 *
 * @return AXL_OK on success (even if no drivers found), AXL_ERR on error.
 */
int
axl_driver_load_dir(
    const char *dir_path,      ///< directory to scan (UTF-8)
    const char *pattern,       ///< glob pattern (NULL = "*.efi")
    size_t     *loaded_count   ///< [out] number of drivers loaded (may be NULL)
);

/**
 * @brief Load a directory of drivers under crash-culprit protection.
 *
 * axl_driver_load_dir() plus an AxlAttempt guard, which is what makes
 * the sweep survivable: each driver is breadcrumbed by filename before
 * it is loaded, so one that hangs or resets the box is identified and
 * quarantined on the next boot and skipped from then on. The sweep then
 * makes progress instead of dying in the same place every boot.
 *
 * With @p guard non-NULL, per matching file:
 *   - already quarantined → skipped, not loaded, not counted;
 *   - otherwise breadcrumbed, then loaded/started/connected, then the
 *     breadcrumb is cleared.
 *
 * A crash left over from a previous boot is recovered once, up front,
 * before the walk — so the culprit is on the quarantine list before the
 * walk can reach it. Only the breadcrumb and the quarantine list are
 * used; nothing is written to the guard's result log, since the outcome
 * vocabulary belongs to the caller.
 *
 * @p guard must be an initialized AxlAttempt (see axl_attempt_init()) —
 * the namespace and vendor GUID are the caller's, so two consumers
 * sweeping different directories keep separate quarantine lists.
 * Passing NULL is explicitly allowed and is exactly
 * axl_driver_load_dir(): no breadcrumb, no skipping.
 *
 * **TPL:** call it below `TPL_CALLBACK`, from an application such as a
 * Shell command; at `TPL_CALLBACK` or above it returns AXL_UNSUPPORTED
 * and logs why (see the file's TPL rule).
 *
 * @return AXL_OK on success (even if no drivers found or all were
 *     quarantined), AXL_ERR on error.
 */
int
axl_driver_load_dir_guarded(
    const char       *dir_path,      ///< directory to scan (UTF-8)
    const char       *pattern,       ///< glob pattern (NULL = "*.efi")
    const AxlAttempt *guard,         ///< crash-culprit guard, or NULL for none
    size_t           *loaded_count   ///< [out] number of drivers loaded (may be NULL)
);

#ifdef __cplusplus
}
#endif

#endif /* AXL_DRIVER_H */
