/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/**
 * @file axl-time.h
 *
 * Time utilities: ISO 8601 formatting, a POSIX-style
 * `clock_gettime`, monotonic counters, and a wallclock reader.
 *
 * The core primitive is @ref axl_clock_gettime, modelled on the
 * Linux/POSIX call of the same name. Two clock IDs are supported:
 * @ref AXL_CLOCK_MONOTONIC (boot-relative, hardware cycle counter)
 * and @ref AXL_CLOCK_REALTIME (firmware RTC, Unix seconds). The
 * convenience helpers @ref axl_time_get_us and @ref axl_time_get_ms
 * are thin wrappers over @ref AXL_CLOCK_MONOTONIC.
 *
 * The monotonic clock's epoch is CPU power-on, so timestamps
 * captured in different UEFI processes within the same boot are
 * directly comparable for delta measurement — no per-process
 * calibration tick, no first-call sentinel.
 *
 * Sleep and wait primitives live in <axl/axl-wait.h> — that's
 * where to find axl_sleep / axl_msleep / axl_usleep (ergonomic
 * void-return sleep) and the axl_wait_* family (condvar-style
 * blocking with cancel + timeout).
 */

#ifndef AXL_TIME_H
#define AXL_TIME_H

#include <axl/axl-macros.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief Format current time as ISO 8601 with microseconds.
 *
 * Example: "2026-03-27T14:05:32.123456" — always 26 characters on success,
 * so @p buf_size must be at least 28; a smaller buffer formats nothing and
 * returns 0.
 *
 * The fractional field comes from `EFI_TIME.Nanosecond` when firmware
 * supplies one, and otherwise from the monotonic counter -- firmware leaves
 * Nanosecond at 0 on essentially every platform, which would stamp
 * `.000000` on every line and make entries within the same second
 * impossible to tell apart.
 *
 * @warning The fallback's fraction comes from an unrelated epoch, so within
 *     a single wallclock second it can appear to run backwards. Treat the
 *     field as sub-second PRECISION, not as an ordering key.
 *
 * @return characters written (excluding NUL), 0 on error.
 */
size_t
axl_time_format(
    char   *buf,     ///< destination buffer (at least 28 bytes)
    size_t  buf_size ///< size of buffer
);


// ===================================================================
// POSIX-style clock_gettime
// ===================================================================

/**
 * @brief Clock identifier for @ref axl_clock_gettime /
 *     @ref axl_clock_getres.
 *
 * Modelled on the Linux/POSIX `clockid_t` values, restricted to the
 * two flavours that have a meaningful interpretation in UEFI.
 */
typedef enum {
    /// Boot-relative monotonic clock, backed by the architecture's
    /// cycle counter (x86_64: RDTSC; aarch64: CNTPCT_EL0). The
    /// epoch is CPU power-on (when the counter started), so values
    /// captured in different UEFI processes within the same boot are
    /// directly comparable for delta measurement. Not affected by
    /// any firmware-side time adjustments.
    AXL_CLOCK_MONOTONIC = 0,

    /// Wall-clock time read from the firmware real-time clock
    /// (`EFI_RUNTIME_SERVICES.GetTime`). Reported as seconds and
    /// nanoseconds since the Unix epoch (1970-01-01 00:00:00 UTC),
    /// with timezone applied if the firmware reports one. May be
    /// inaccurate or zero on systems without a battery-backed RTC.
    AXL_CLOCK_REALTIME  = 1,
} AxlClockId;

/**
 * @brief Time value with nanosecond precision.
 *
 * Layout-compatible with POSIX `struct timespec` field-wise (in
 * spirit — UEFI is freestanding C so we don't include `<time.h>`).
 * Consumers that interop with hosted-Linux code (cross-builds for
 * a Linux backend) can `memcpy` directly into a `struct timespec`
 * when sizes match.
 */
typedef struct {
    int64_t  tv_sec;    ///< whole seconds
    int32_t  tv_nsec;   ///< nanoseconds in [0, 999999999]
} AxlTimespec;

/**
 * @brief Read the current time from a clock.
 *
 * Single-entry API for both monotonic and wallclock readings:
 *
 * @code
 *     AxlTimespec t;
 *     axl_clock_gettime(AXL_CLOCK_MONOTONIC, &t);
 *     // t.tv_sec + t.tv_nsec since boot
 *
 *     AxlTimespec wall;
 *     axl_clock_gettime(AXL_CLOCK_REALTIME, &wall);
 *     // wall.tv_sec = Unix seconds; wall.tv_nsec = sub-second
 * @endcode
 *
 * Under @ref AXL_CLOCK_MONOTONIC AXL reads the architecture's cycle
 * counter and converts it at the counter's frequency. aarch64 states
 * that frequency architecturally. On x86 AXL takes it where the
 * platform states it -- a hypervisor's TSC leaf (CPUID 0x40000010),
 * KVM's paravirtual clock, or bare-metal Intel's CPUID 0x15 -- and only otherwise
 * measures it, once per boot, against a 10 ms gBS->Stall (cached across
 * UEFI processes via a hidden boot-services protocol, so later processes
 * pick it up in microseconds). A measurement made while the CPU is
 * contended can be off; a stated frequency is exact.
 *
 * Under @ref AXL_CLOCK_REALTIME AXL calls the firmware RTC and
 * converts the calendar components to Unix seconds.
 *
 * @return AXL_OK on success, AXL_ERR if @p clockid is unknown,
 *     @p out is NULL, or the underlying hardware/firmware call
 *     fails.
 */
int
axl_clock_gettime(
    AxlClockId    clockid,   ///< clock to read
    AxlTimespec  *out        ///< [out] populated on success
);

/**
 * @brief Read the resolution of a clock.
 *
 * For @ref AXL_CLOCK_MONOTONIC the resolution is `1e9 / freq_hz`
 * nanoseconds (~0.3 ns on a 3 GHz TSC, ~42 ns on a 24 MHz aarch64
 * counter). For @ref AXL_CLOCK_REALTIME the resolution is reported
 * as 1 nanosecond when the firmware fills @c EFI_TIME.Nanosecond
 * and 1 second otherwise; UEFI RTCs typically advance once per
 * second so consumers should treat sub-second precision as
 * best-effort.
 *
 * @return AXL_OK on success, AXL_ERR on bad arguments.
 */
int
axl_clock_getres(
    AxlClockId    clockid,   ///< clock to query
    AxlTimespec  *out_res    ///< [out] resolution on success
);

// ===================================================================
// Convenience monotonic readers (wrappers over AXL_CLOCK_MONOTONIC)
// ===================================================================

/**
 * @brief Get a monotonic millisecond counter.
 *
 * Wrapper over @ref axl_clock_gettime with @ref AXL_CLOCK_MONOTONIC.
 * Convenient for code that measures elapsed time at millisecond
 * granularity and doesn't care about sub-millisecond detail.
 *
 * @return milliseconds since boot, or 0 on architectures with no
 *     usable cycle counter.
 */
uint64_t
axl_time_get_ms(void);

/**
 * @brief Get a high-resolution monotonic microsecond counter.
 *
 * Wrapper over @ref axl_clock_gettime with @ref AXL_CLOCK_MONOTONIC.
 * Each call reads the cycle counter directly — no per-process
 * calibration tick, no first-call sentinel. Two values captured in
 * different UEFI processes are directly comparable for delta
 * measurement within the same boot.
 *
 * @return microseconds since boot, or 0 on architectures with no
 *     usable cycle counter.
 */
uint64_t
axl_time_get_us(void);

// ===================================================================
// Firmware timer resolution (the tick under every timer event)
// ===================================================================

/// A held request for a finer firmware timer tick; see
/// axl_timer_resolution_begin(). 0 is never a valid id.
typedef uint32_t AxlTimerResolutionId;

/// Finest period axl_timer_resolution_begin() asks for: 1 ms.
#define AXL_TIMER_RESOLUTION_MIN_US  1000u

/// Coarsest period axl_timer_resolution_begin() and
/// axl_timer_resolution_relax() accept: 100 ms. A begin coarser than the
/// firmware's own tick changes nothing anyway.
#define AXL_TIMER_RESOLUTION_MAX_US  100000u

/**
 * @brief Ask the firmware to tick at least every @p period_us microseconds,
 *        until axl_timer_resolution_end().
 *
 * UEFI wakes a halted CPU, and fires every timer event, only on the
 * firmware's periodic timer interrupt -- 10 ms on EDK2 platforms. Nothing
 * that waits for an event (a loop timer, a network poll) reacts faster than
 * that tick, whatever its own interval. This raises it through the PI Timer
 * Architectural Protocol, the way Windows' `timeBeginPeriod` raises the
 * system timer resolution:
 *
 *   - **Requests are counted across images.** The tick runs at the finest
 *     period any active request asks for -- this image's, a resident AXL
 *     driver's, another AXL application's: they share one registry, kept
 *     in a UEFI configuration table -- and goes back to the period found
 *     before the first request when the last one ends. It is never made
 *     coarser than it was found.
 *   - **The tick is firmware-global**: every image and driver runs on it
 *     while any request is held, and it costs CPU everywhere (measured on an
 *     idle QEMU guest: ~0.1 core at 1 ms against ~0.013 at 10 ms). Hold a
 *     request only while something needs it.
 *   - **A change is not free**: the firmware re-arms its timer, so the
 *     partial interval is lost and timer events slip by up to one tick.
 *   - **Requests are released with their image**: those still held at exit
 *     (axl_exit, a return from main) or when a driver unloads are ended
 *     then. A request whose image is gone without ending it (a crash, a raw
 *     `gBS->Exit`) is dropped -- and the tick restored -- at the NEXT begin
 *     or end by any AXL image; until one comes, the tick stays fast.
 *   - **Code outside AXL** changing the tick is not tracked. The last end
 *     restores the period found only if the tick is still the one AXL set;
 *     if something else changed it meanwhile, it is left alone.
 *
 * **A fast tick can break USB keyboards.** Measured 2026-11-03 on QEMU (OVMF,
 * usb-kbd on qemu-xhci, ten key presses 0.5 s apart): at a 10 ms or 5 ms
 * tick 10 of 10 arrived, at 2 ms 8, at 1 ms 1 -- with or without a hub.
 * Whether OVMF's USB keyboard path, QEMU's device model or both are at fault,
 * and whether real hardware is affected, is not yet known; until it is, do
 * not hold a fast tick where someone types on a USB keyboard.
 *
 * @p period_us is rounded up to #AXL_TIMER_RESOLUTION_MIN_US. The period
 * actually granted -- read back from the firmware, which may round it -- is
 * reported in @p out_granted_us. Call at TPL_CALLBACK or below.
 *
 * @return AXL_OK with @p out_id set; AXL_INVALID, with nothing changed, if
 *     @p out_id is NULL or @p period_us is 0 or over
 *     #AXL_TIMER_RESOLUTION_MAX_US; AXL_UNSUPPORTED if the firmware publishes
 *     no Timer Architectural Protocol, or its timer is stopped (a period of
 *     0, which this never restores); AXL_ERR, with nothing held, if the
 *     firmware refuses the period, the registry is full (32 requests across
 *     all images), or the registry cannot be created.
 */
AXL_WARN_UNUSED int
axl_timer_resolution_begin(
    uint32_t              period_us,        ///< wanted tick, in microseconds
    AxlTimerResolutionId *out_id,           ///< [out] the request, for axl_timer_resolution_end()
    uint32_t             *out_granted_us    ///< [out, optional] the tick in force afterwards, in microseconds
);

/**
 * @brief Let the firmware tick SLOWER than it was found -- every
 *        @p period_us microseconds -- while no image holds a finer request,
 *        until axl_timer_resolution_end().
 *
 * The other direction of axl_timer_resolution_begin(), for an image that
 * knows the machine is idle. Every tick costs CPU whether anything needs it
 * or not: on an idle QEMU guest OVMF's tick handler, its USB and network
 * polls and its serial console poll all run once per tick (measured
 * 2026-11-12: ~1,770 VM exits a second at 10 ms, nearly all of them per
 * tick), so a coarser tick cuts an idle machine's cost in proportion.
 *
 *   - **A relax gives way to every begin.** While any image holds an
 *     axl_timer_resolution_begin() request -- whatever its period -- the
 *     tick is exactly what it would be without the relax. A relax applies
 *     only while none is held, so it can never slow an image that asked for
 *     a tick.
 *   - **Several relaxes: the finest of them applies** -- the least slowing.
 *   - **Never finer than found**: a relax at or under the period found
 *     before the first request changes nothing.
 *   - **A period the firmware refuses** leaves the tick at the period
 *     found, whenever the relax comes to apply -- now, or when the last
 *     begin ends.
 *   - **Everything that waits slows with it.** Every timer event, in every
 *     image and driver, fires only on the tick: under a 50 ms relax a 1 ms
 *     loop timer fires every 50 ms, and so does the network stack's receive
 *     poll -- a frame waits up to a tick before anything sees it. Hold a
 *     relax only while nothing on the machine needs timer resolution, and
 *     end it BEFORE work that does, not after.
 *   - **It shares the registry, the id space and the exit-path release of
 *     axl_timer_resolution_begin()**, and is ended by
 *     axl_timer_resolution_end().
 *   - **An AXL image built before relaxes existed** (a resident driver)
 *     reads a relax as a request coarser than the found tick, which it
 *     never applies: its next begin or end puts the tick back to the period
 *     found -- never slower than any image asked -- until an image that
 *     knows relaxes begins or ends a request.
 *
 * @p period_us is rounded up to #AXL_TIMER_RESOLUTION_MIN_US. The period
 * in force afterwards -- a finer request's, if one is held -- is reported in
 * @p out_granted_us. Call at TPL_CALLBACK or below.
 *
 * @return AXL_OK with @p out_id set (also when the relax changes nothing
 *     now: it applies once the finer requests end); AXL_INVALID, with
 *     nothing changed, if @p out_id is NULL or @p period_us is 0 or over
 *     #AXL_TIMER_RESOLUTION_MAX_US; AXL_UNSUPPORTED if the firmware
 *     publishes no Timer Architectural Protocol, or its timer is stopped;
 *     AXL_ERR, with nothing held, if the registry is full or cannot be
 *     created. (A refused period is not an error: see above.)
 */
AXL_WARN_UNUSED int
axl_timer_resolution_relax(
    uint32_t              period_us,        ///< wanted idle tick, in microseconds
    AxlTimerResolutionId *out_id,           ///< [out] the request, for axl_timer_resolution_end()
    uint32_t             *out_granted_us    ///< [out, optional] the tick in force afterwards, in microseconds
);

/**
 * @brief End a request made by axl_timer_resolution_begin() or
 *        axl_timer_resolution_relax().
 *
 * The tick moves to the finest period still requested by any image, or --
 * with only relaxes left -- to the finest relax, or back to the period found
 * before the first request if none is left (see
 * axl_timer_resolution_begin() for when it is left alone). Only the image
 * that made a request can end it. Call at TPL_CALLBACK or below.
 *
 * @return AXL_OK; AXL_INVALID if @p id is not an active request of this
 *     image (0, already ended, another image's, or never issued).
 */
int
axl_timer_resolution_end(
    AxlTimerResolutionId id   ///< a request from axl_timer_resolution_begin()
);

/**
 * @brief The firmware's current timer tick, in microseconds.
 *
 * @return the period (rounded down to whole microseconds), or 0 if the
 *     firmware publishes no Timer Architectural Protocol or its timer is
 *     stopped.
 */
uint32_t
axl_timer_period_us(void);

// ===================================================================
// Wallclock (real time)
// ===================================================================

/// Sentinel for `AxlRealtime.timezone_minutes` when the firmware
/// does not report a timezone (corresponds to UEFI's
/// `EFI_UNSPECIFIED_TIMEZONE` = 2047).
#define AXL_TIME_TZ_UNSPECIFIED  INT16_MIN

/// Bit set in `AxlRealtime.flags` if the time is currently in DST.
#define AXL_TIME_FLAG_DAYLIGHT   0x01

/**
 * @brief Wallclock time snapshot as exposed by the firmware
 *     real-time clock.
 *
 * Layout-stable; the firmware-side `EFI_TIME` struct is private to
 * the SDK. Consumers see UTF-8-friendly snake_case field names and
 * a sentinel-based timezone encoding rather than UEFI's
 * `EFI_UNSPECIFIED_TIMEZONE` magic value.
 *
 * `timezone_minutes` keeps UEFI's sign (UEFI 2.11 section 8.3): local
 * time = UTC - `timezone_minutes`, so UTC+1 is -60.
 */
typedef struct {
    uint16_t year;              ///< full year (e.g. 2026)
    uint8_t  month;             ///< 1-12
    uint8_t  day;               ///< 1-31
    uint8_t  hour;              ///< 0-23
    uint8_t  minute;            ///< 0-59
    uint8_t  second;            ///< 0-60 (UEFI allows leap-second 60)
    uint8_t  flags;             ///< AXL_TIME_FLAG_* bits
    uint32_t nanosecond;        ///< 0-999,999,999
    int16_t  timezone_minutes;  ///< UTC offset, or AXL_TIME_TZ_UNSPECIFIED
} AxlRealtime;
/**
 * @brief Render an ALREADY-READ time in the same format as
 *     axl_time_format().
 *
 * The split exists so a caller that has a timestamp in hand can render it
 * without taking a second, different reading — the log dispatcher stamps a
 * record once and every sink formats that one value.
 *
 * A NULL @a t is not an error: it renders the same fixed-width
 * "0000-00-00T00:00:00.000000" placeholder axl_time_format() uses when the
 * clock is unreadable, so a transcript stays columnar instead of shifting
 * every following field. That is what the log dispatcher passes when it
 * could not stamp a record.
 *
 * @return characters written (excluding NUL); 0 only if @a buf is NULL or
 *     @a buf_size is too small.
 */
size_t
axl_time_format_at(
    const AxlRealtime *t,        ///< time to render
    char              *buf,      ///< destination buffer (at least 28 bytes)
    size_t             buf_size  ///< size of buffer
);

/**
 * @brief Read the firmware real-time clock.
 *
 * Backend-neutral wrap of `EFI_RUNTIME_SERVICES.GetTime`. Allocation-
 * free, and callable at any TPL. Not from a CPU exception handler: it
 * raises and restores the TPL (as the firmware's own RTC driver does),
 * and restoring dispatches pending notifies inside the handler. The returned
 * `AxlRealtime` carries the full GetTime payload (year/month/day/
 * hour/minute/second/nanosecond/timezone/dst) — consumers that
 * only need a packed timestamp pack the fields themselves.
 *
 * @par Re-entrancy
 * The UEFI spec makes GetTime/SetTime mutually exclusive and treats an
 * INTERRUPTED call as busy, so a read issued from an event notify that
 * preempted another clock read cannot go to firmware. Rather than fail,
 * such a nested read is served from the last COMPLETED reading. Two
 * consequences worth knowing:
 *   - AXL_OK may carry a reading the firmware did not take just now: the
 *     last completed one plus the monotonic time since. It drifts from the
 *     RTC by whatever the monotonic counter drifts over that interval, and
 *     is exact to the second the reading was taken at, not finer.
 *   - AXL_ERR is possible with healthy firmware only when no reading has
 *     ever completed (the start-up read failed, or the image started above
 *     `TPL_CALLBACK`).
 * A read above `TPL_CALLBACK` (a `TPL_NOTIFY` notify, or code that raised
 * the level) is served the same way: GetTime is callable only up to
 * `TPL_CALLBACK` (UEFI 2.11 Table 7.1), and EDK2's RTC driver hangs when
 * called above it. Any other call goes to firmware.
 *
 * A served reading is the last completed one ADVANCED by the monotonic
 * time since it was taken, so a component that reads the clock only from
 * raised notifies still sees time pass. AXL's runtime takes one reading
 * as the image starts (not a `--minimal-runtime` image, whose entry skips
 * the runtime), so there is one to serve from the first call.
 *
 * @return AXL_OK on success, AXL_ERR if the firmware reports a
 *     failure, @p out is NULL, or a nested or raised read finds no
 *     completed reading to serve. On failure @p out is unmodified.
 */
int
axl_time_realtime(
    AxlRealtime *out
);

/**
 * @brief Write the firmware real-time clock.
 *
 * Write counterpart to @ref axl_time_realtime — a backend-neutral
 * wrap of `EFI_RUNTIME_SERVICES.SetTime`. The fields of @p in are
 * interpreted identically to those @ref axl_time_realtime fills:
 * `year` is the full year, `month` is 1-12, `day` is 1-31, and
 * `timezone_minutes` is either a signed UTC offset in minutes or
 * @ref AXL_TIME_TZ_UNSPECIFIED (mapped to UEFI's
 * `EFI_UNSPECIFIED_TIMEZONE`). The @ref AXL_TIME_FLAG_DAYLIGHT bit
 * of `flags` sets the firmware's daylight flag; `nanosecond` is
 * passed through.
 *
 * The firmware validates the supplied values and may reject an
 * out-of-range date/time or an unsupported field; such a rejection
 * is reported as @c AXL_ERR (the firmware does not partially apply
 * the write). Note `nanosecond` is passed through verbatim but most
 * firmware RTCs ignore it on a write (they advance once per second).
 *
 * @par Re-entrancy
 * Shares the RTC exclusion described on axl_time_realtime(). A write
 * cannot be served from a cached reading the way a read can, so a call
 * issued from a notify that preempted another clock operation fails with
 * AXL_ERR without reaching firmware. A rejected write leaves the clock —
 * and the cached reading a nested read would be served — untouched.
 *
 * @return AXL_OK on success, AXL_ERR if @p in is NULL, the firmware
 *     reports a failure (EFI_INVALID_PARAMETER / EFI_DEVICE_ERROR /
 *     EFI_UNSUPPORTED), or the call is nested inside another RTC
 *     operation or made above `TPL_CALLBACK`.
 */
int
axl_time_set_realtime(
    const AxlRealtime *in    ///< time to program into the RTC
);

/**
 * @brief Set the firmware real-time clock from Unix seconds (UTC).
 *
 * The ergonomic path for clock-set-from-NTP: feed the
 * `unix_secs` an SNTP query returns (see @c axl_net_sntp_query in
 * <axl/axl-net.h>) straight in. @p unix_secs is split into a
 * Gregorian calendar date internally and written with
 * `timezone_minutes = 0` (UTC) and the daylight flag cleared, so
 * the RTC ends up holding UTC.
 *
 * @p unix_secs must be non-negative (1970 or later) and fall within
 * the range a UEFI RTC can represent (year <= 9999). A value outside
 * that range is rejected with @c AXL_ERR *before* any firmware
 * call — the calendar `year` is a 16-bit field, so an out-of-range
 * input is a caller error, not a silent wrap.
 *
 * @return AXL_OK on success, AXL_ERR if @p unix_secs is out of range
 *     or the firmware reports a failure (see
 *     @ref axl_time_set_realtime).
 */
int
axl_time_set_unix(
    int64_t unix_secs    ///< seconds since 1970-01-01 00:00:00 UTC
);

/**
 * @brief Read the RTC wake alarm.
 *
 * The alarm that powers the machine on at a programmed time. Every out
 * parameter is optional — pass NULL to skip one, or all three to use
 * this purely as a "does this platform have a wake timer" probe, which
 * the return code answers on its own.
 *
 * @par Three outcomes, deliberately distinguishable
 * A platform with no wake timer and a platform whose wake timer failed
 * are different facts, and a caller surfacing them (an out-of-band
 * management API, say) needs to tell them apart: "this box cannot do
 * that" versus "this box is broken". Collapsing @c AXL_UNSUPPORTED into
 * @c AXL_ERR would make an unsupported platform indistinguishable from
 * a broken one. QEMU and real hardware differ here, so this is a
 * routine distinction rather than a corner case.
 *
 * @par Re-entrancy
 * Shares the RTC exclusion described on axl_time_realtime(): UEFI 2.11
 * Table 8.1 makes GetTime / SetTime / GetWakeupTime / SetWakeupTime
 * mutually exclusive as a group. A call nested inside another RTC
 * operation, or made above `TPL_CALLBACK` (the highest level the RTC
 * services allow), fails with @c AXL_ERR without reaching firmware, rather
 * than being served from a cache — an alarm reading has no equivalent
 * of the last-known-time fallback a clock read can use.
 *
 * @return AXL_OK with the requested outputs filled;
 *     AXL_UNSUPPORTED if the platform has no wake timer;
 *     AXL_ERR on a firmware failure, a nested RTC call, or a call
 *     above `TPL_CALLBACK`.
 */
int
axl_time_get_wakeup(
    bool        *enabled,  ///< [out] alarm is armed, or NULL to skip
    bool        *pending,  ///< [out] alarm has fired since last read, or NULL
    AxlRealtime *when      ///< [out] programmed alarm time, or NULL to skip
);

/**
 * @brief Arm or disarm the RTC wake alarm.
 *
 * Pass a time to arm, or NULL to disarm. Disarming an alarm that was
 * never armed is not an error.
 *
 * Same three-outcome contract and the same RTC group exclusion as
 * axl_time_get_wakeup(). @p when is interpreted exactly as
 * axl_time_set_realtime() interprets its argument, including the
 * @c INT16_MIN timezone sentinel for "unspecified".
 *
 * @return AXL_OK on success; AXL_UNSUPPORTED if the platform has no
 *     wake timer; AXL_ERR on a firmware failure, an out-of-range
 *     @p when, a nested RTC call, or a call above `TPL_CALLBACK`.
 */
int
axl_time_set_wakeup(
    const AxlRealtime *when   ///< alarm time to program, or NULL to disarm
);

#ifdef __cplusplus
}
#endif

#endif /* AXL_TIME_H */
