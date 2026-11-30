/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/*
 * axl-service-internal.h -- shared between axl-service.c and
 * axl-service-stage.c. Not part of the public API.
 */

#ifndef AXL_SERVICE_INTERNAL_H
#define AXL_SERVICE_INTERNAL_H

#include <stdbool.h>
#include <stddef.h>

#include <axl/axl-service.h>

/* LoadOptions buffer cap. axl_config_to_string serializes set-only values
   (defaults are re-applied on the parse side from the descriptor table), so a
   typical service's payload is well under 1 KiB; 4 KiB is headroom for
   MULTI-heavy configs. Hitting the cap is an explicit error, never truncated
   load options. */
#define AXL_SERVICE_LOAD_OPTIONS_MAX  4096

/*
 * Build the LoadOptions a service image is started with from @p svc's option
 * struct: the AXLSVC1 magic and the URL-encoded options. @p buf holds
 * AXL_SERVICE_LOAD_OPTIONS_MAX bytes; @p out_len receives the payload length.
 * AXL_OK, or AXL_ERR (logged) when the options do not fit.
 */
int
_axl_service_build_load_options(
    const AxlService *svc,
    char             *buf,
    size_t           *out_len);

/*
 * axl_service_start_staged, with @p apply false for the `start --no-staged`
 * verb: what the last boot left is still resolved; no trial or promotion is
 * made.
 */
AxlStatus
_axl_service_start_staged_opt(
    const AxlServiceDeploy *deploy,
    bool                    apply,
    AxlServiceStagedResult *result);

/*
 * The staged upgrade's test seam: true makes the library act at @p point as
 * a test asks. A bare phase name ("trial", "promote:bak", ...) is reached
 * right after that phase is recorded -- true resets the box there, a power
 * loss at exactly that point. "nv:<what>" is reached before an NV write
 * ("nv:trial", "nv:promote:bak", "nv:promote:swap", "nv:quarantine") -- true
 * fails that write as a full or write-protected store would.
 *
 * The library's definition is WEAK and always false, so production carries no
 * trace of a test control; the stage suites' launcher links a strong one
 * (test/integration/upgrade-svc-test-hook.c).
 *
 * Keep the `*_test_point` name: test-efi-pack-release-qemu.sh finds the
 * seams in a shipped image by that suffix alone, and fails one that is not
 * the weak stub's size.
 */
bool
_axl_service_stage_test_point(
    const char *point);

/*
 * The `<name>/log` state tag's interface: a running AXL_SERVICE_DRIVER
 * image's own log (axl_service_log_text). DATA only -- nothing is called
 * across images -- in a FROZEN layout read across SDK versions, like the
 * degraded tag's: `size` is the whole struct as the driver built it, and
 * fields are only ever added at the end.
 *
 * The driver appends whole `\n`-ended lines to `text` at TPL_NOTIFY (or
 * higher, when the record was logged higher: axl_tpl_raise never lowers)
 * and counts in `*gen` the lines it KEPT -- a line too long to keep is not
 * counted. A reader allocates its own buffer FIRST, of its own build's
 * AXL_SERVICE_LOG_KEEP_BYTES (the driver's `cap` may differ in another SDK
 * version), then raises to TPL_NOTIFY BEFORE locating the tag (so the image
 * cannot unload in between), copies the newest min(*len, cap, its room)
 * bytes -- the TAIL -- and *gen, restores, and when its cut fell mid-line,
 * drops the partial line at the front so the snapshot starts on a whole
 * line. It
 * treats as no log: a `size` that does not cover version 1 (through `gen`;
 * a larger one is a later layout, read as far as the reader knows), a NULL
 * pointer, or
 * a `cap` of 0.
 */
typedef struct {
    uint32_t        size;   ///< sizeof this struct as the driver built it
    uint32_t        cap;    ///< bytes of room at text
    const char     *text;   ///< whole lines, oldest first; not NUL-terminated
    const size_t   *len;    ///< bytes of lines in text
    const uint64_t *gen;    ///< lines ever appended
    /* Version 2 (size covers both). quiet_gen: *gen when the driver went
       quiet -- where a foreground follower starts, so a line logged between
       the start and the follow is not skipped -- or AXL_SERVICE_LOG_LOUD
       while it never did: its console is redirected to a serial port (the
       lines went there; following would print them twice), or setup turned
       it off (the service chose not to show them). */
    const uint64_t *quiet_gen;
    /* This load of the image, unique per start (the monotonic clock when its
       log started): a follower tells a reload's log from the one it was
       following by it, as a reloaded image commonly sits at the same
       address. */
    uint64_t        epoch;
} AxlServiceLogTag;

/* AxlServiceLogTag.quiet_gen: the console never went off. */
#define AXL_SERVICE_LOG_LOUD  UINT64_MAX

/*
 * Append @p line (@p n bytes, ending in a newline) to the log text @p buf
 * (@p cap bytes, @p len in use): whole lines only, the oldest dropped on a
 * line start to make room -- at least half the buffer at a time, so a full
 * log is not shifted on every line. A line longer than @p cap is not kept.
 * The line's own CR/LF before its last byte become spaces, so one append
 * is always one line. Returns the new length. Allocates nothing.
 */
/*
 * The running service's log, driver side (axl-service-log.c), in lifecycle
 * order:
 *   _axl_service_log_start  before setup: keep every record and publish the
 *       tag on @p handle; false (and nothing kept) with log_to_console or a
 *       full handler table, which it reports.
 *   _axl_service_log_quiet  setup done, before the tick: keep this image's
 *       raised-TPL console lines off the console (_axl_log_set_console_quiet_raised),
 *       unless its console goes to a serial port or is off.
 *   _axl_service_log_loud   before teardown: undo quiet.
 *   _axl_service_log_stop   the image unloads: loud, withdraw the tag,
 *       remove the handler.
 * Each is a no-op when the step before it did nothing, so quiet/loud are
 * safe on axl_service_attach_driver's path, which never starts the log.
 */
bool _axl_service_log_start(const AxlService *svc, AxlHandle handle);
void _axl_service_log_quiet(void);
void _axl_service_log_loud(void);
void _axl_service_log_stop(void);

/*
 * Following a running service's log from the foreground (axl_service_supervise):
 * _axl_service_log_follow_begin marks where the log is now; each
 * _axl_service_log_follow prints, whole and in order, the lines kept since
 * the mark (with one line saying how many were dropped when more arrived
 * than the log holds) and moves the mark. A service with no log prints
 * nothing. Foreground only: it prints with axl_printf.
 */
typedef struct {
    const AxlService *svc;
    uint64_t          mark;   ///< lines kept when last followed
    uint64_t          epoch;  ///< the load followed (a reload brings another)
    bool              show;   ///< the driver went quiet: its lines are ours to print
} AxlServiceFollow;

/*
 * axl_service_log_text() with what a follower needs beside it: the load's
 * epoch (which image answered; a version 1 tag, which has none, gives its
 * address) and its quiet_gen -- AXL_SERVICE_LOG_LOUD for a driver that never
 * went quiet, or *gen itself for a version 1 tag. NULL pointers are not
 * filled.
 */
char *_axl_service_log_snapshot(const AxlService *svc, size_t *len, uint64_t *gen,
                                uint64_t *quiet_gen, uint64_t *epoch);

void _axl_service_log_follow_begin(AxlServiceFollow *f, const AxlService *svc);
void _axl_service_log_follow(AxlServiceFollow *f);

size_t
_axl_service_log_append(
    char       *buf,
    size_t      cap,
    size_t      len,
    const char *line,
    size_t      n);

/* The log tag's suffix for _axl_service_tag_guid. */
#define AXL_SERVICE_TAG_LOG  "log"

/*
 * The GUID of @p svc's @p which state tag ("stopping", "degraded" or "log"),
 * derived from the service name in the tags' own namespace. Internal so a
 * test fixture can publish a tag of another layout by hand, as a driver built
 * against another SDK version would.
 */
int
_axl_service_tag_guid(
    const AxlService *svc,
    const char       *which,
    AxlGuid          *out);

/*
 * The service lifecycle's test seam: true makes the library act at @p point
 * as if the firmware had refused it. The one point is "attach": true fails
 * axl_service_attach_driver's axl_loop_attach_driver after setup succeeded,
 * which needs a full per-image timer table to happen for real, so a test can
 * reach the rollback teardown behind it.
 *
 * The library's definition is WEAK and always false, so production carries no
 * trace of a test control; a fixture's driver image links a strong one
 * (test/integration/svc-tdfail.c). Same pattern as
 * _axl_service_stage_test_point below.
 *
 * Keep the `*_test_point` name: test-efi-pack-release-qemu.sh finds the
 * seams in a shipped image by that suffix alone, and fails one that is not
 * the weak stub's size.
 */
bool
_axl_service_test_point(
    const char *point);

#endif /* AXL_SERVICE_INTERNAL_H */
