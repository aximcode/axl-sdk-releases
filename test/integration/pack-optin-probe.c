/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/**
 * pack-optin-probe.c -- what an image that loads drivers LINKS, for
 * gate.check-pack-optin (scripts/check-pack-optin.sh). Never booted: the
 * gate reads each variant's symbols.
 *
 * Unpacking an `axl-efi-pack` image needs the LZMA decoder (about 11 KB), and
 * only axl_driver_support_packed() links it into AXL's loaders. Each variant
 * calls one set of loaders; the gate requires the plain variants to carry
 * no `Lzma*` and no `axl_pack_unpack`, and the PACK_OPTIN_SUPPORT variants
 * (the controls) to carry both, so the gate is shown able to see them.
 *
 *   PACK_OPTIN_LOAD    axl_driver_load alone (the minimal loader)
 *   PACK_OPTIN_IMAGE   axl_image_load alone (it shares the load path)
 *   PACK_OPTIN_ALL     every public entry that reaches the buffer choke
 *                      point (driver_load_from_buffer) except AxlService
 *                      staging, which reads packs itself and links the
 *                      decoder by design
 *   PACK_OPTIN_SUPPORT also axl_driver_support_packed(): the control
 *
 * The calls are reached only for argc > 99, which the Shell never passes;
 * the linker cannot know that, so each callee is linked as if it ran.
 */

#include <axl.h>

#define PROBE_ARGC_NEVER 99

#if defined(PACK_OPTIN_ALL)
static void
probe_all(
    const char *p)
{
    static const unsigned char blob[1] = { 0 };
    AxlDriverHandle h   = NULL;
    void           *ifc = NULL;
    AxlImage       *img = NULL;
    size_t          n   = 0;
    AxlGuid         g   = { 0 };

    axl_driver_load(p, &h);
    axl_driver_load_sibling(p, &h);
    axl_driver_load_buffer(blob, sizeof(blob), &h);
    axl_driver_load_buffer_with_image_info(blob, sizeof(blob), NULL, &h);
    axl_driver_load_dir(p, NULL, &n);
    axl_driver_load_dir_guarded(p, NULL, NULL, &n);
    axl_driver_ensure(&g, p);
    axl_driver_ensure_with_embedded(&g, p, blob, sizeof(blob), NULL, NULL, 0);
    axl_driver_ensure_from_path(&g, p, NULL, 0);
    axl_driver_ensure_embedded_only(&g, blob, sizeof(blob), p, NULL, 0);
    axl_shared_driver_locate(p, p, blob, sizeof(blob), &ifc);
    axl_shared_driver_locate_sibling(p, p, &ifc);
    axl_shared_driver_locate_with_image_info(p, p, blob, sizeof(blob), NULL, 0,
                                             NULL, &ifc);
    axl_image_load(p, &img);
    axl_image_run(p, NULL, NULL);
    axl_ramdisk_ensure_driver(blob, sizeof(blob), p);
    axl_net_try_driver(p, NULL);
    axl_net_ensure_drivers();
    AxlServiceDeploy d = { 0 };
    axl_service_start_embedded(&d);
    axl_service_reload(NULL, p);
    axl_service_reload_buffer(NULL, blob, sizeof(blob));
}
#endif

int
main(
    int    argc,
    char **argv)
{
    if (argc <= PROBE_ARGC_NEVER) {
        return 0;
    }
#if defined(PACK_OPTIN_SUPPORT)
    axl_driver_support_packed();
#endif
#if defined(PACK_OPTIN_LOAD)
    AxlDriverHandle h = NULL;
    return axl_driver_load(argv[1], &h);
#elif defined(PACK_OPTIN_IMAGE)
    AxlImage *img = NULL;
    return axl_image_load(argv[1], &img);
#elif defined(PACK_OPTIN_ALL)
    probe_all(argv[1]);
    return 0;
#else
#error "pack-optin-probe: define PACK_OPTIN_LOAD, PACK_OPTIN_IMAGE or PACK_OPTIN_ALL"
#endif
}
