/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-log-handler.h
    Internal: handler-table operations the public API does not offer. Not a
    public header.
**/

#ifndef AXL_LOG_HANDLER_H
#define AXL_LOG_HANDLER_H

#include <axl/axl-log.h>

/* Remove the handler-table entry registered as (@handler, @data), and only
   that one. axl_log_remove_handler() matches the function alone, which is
   wrong for a handler registered more than once with different data (one
   ring_handler per attached AxlLogRing): it would remove whichever entry
   came first and leave this one pointing at data its owner is about to
   free. No-op when no entry matches. */
void
_axl_log_remove_handler_data(
    AxlLogHandler  handler,   ///< the registered function
    void          *data       ///< the data it was registered with
    );

#endif /* AXL_LOG_HANDLER_H */
