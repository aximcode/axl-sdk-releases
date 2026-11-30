/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-task-internal.h
    Internal AxlTask / AxlAsync test seams. Not a public header.
**/

#ifndef AXL_TASK_INTERNAL_H
#define AXL_TASK_INTERNAL_H

#include <stdint.h>

/**
 * @brief Test seam: the wait after which axl_async_free's drain logs its
 *        one warning (production: AXL_AP_ANSWER_TIMEOUT_US, 10 s).
 *
 * A unit test lowers it so the warning is reached in well under a second
 * instead of ten, and restores the value this returns.
 *
 * @return the previous threshold, in microseconds.
 */
uint64_t
axl_async_set_drain_warn_us(
    uint64_t us   ///< new threshold, in microseconds
);

#endif /* AXL_TASK_INTERNAL_H */
