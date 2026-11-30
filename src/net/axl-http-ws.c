/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-http-ws.c
    WebSocket route registration, upgrade handshake, frame dispatch, broadcast.
**/

#include "axl-http-server-internal.h"
#include <axl/axl-net.h>   /* axl_ipv4_parse for axl_ws_conn_peer */

AXL_LOG_DOMAIN("http");

// ---------------------------------------------------------------------------
// WebSocket route registration
// ---------------------------------------------------------------------------

int
axl_http_server_add_websocket(AxlHttpServer *s, const char *path,
                              AxlWsHandler handler, void *data)
{
    if (s == NULL || path == NULL || handler == NULL) {
        return AXL_ERR;
    }

    if (s->ws_route_count >= 8) {
        axl_debug("too many WebSocket routes (max 8)");
        return AXL_ERR;
    }

    size_t idx = s->ws_route_count;
    s->ws_routes[idx].path = axl_strdup(path);
    s->ws_routes[idx].handler = handler;
    s->ws_routes[idx].conn_handler = NULL;
    s->ws_routes[idx].data = data;
    s->ws_routes[idx].auth_flags = AXL_ROUTE_NO_AUTH;
    s->ws_route_count++;

    return AXL_OK;
}

int
axl_http_server_add_websocket_ex(AxlHttpServer *s, const char *path,
                                 AxlWsConnHandler handler, void *data,
                                 uint32_t auth_flags)
{
    if (s == NULL || path == NULL || handler == NULL) {
        return AXL_ERR;
    }
    if (s->ws_route_count >= 8) {
        axl_debug("too many WebSocket routes (max 8)");
        return AXL_ERR;
    }

    size_t idx = s->ws_route_count;
    s->ws_routes[idx].path = axl_strdup(path);
    s->ws_routes[idx].handler = NULL;
    s->ws_routes[idx].conn_handler = handler;
    s->ws_routes[idx].data = data;
    s->ws_routes[idx].auth_flags = auth_flags;
    s->ws_route_count++;

    return AXL_OK;
}

// ---------------------------------------------------------------------------
// WebSocket broadcast
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// Per-connection outbound frame queue — the ws-broadcast-over-TLS desync fix.
//
// axl_tcp_send_async used to REFUSE a second send while one was in flight, and
// axl_tls_write_async advances the TLS write sequence number at ENCRYPT time.
// So two outbound frames racing a single async completion used to
// encrypt-then-drop the second — emitting a record the seqno had already
// consumed but which never reached the wire — desyncing the TLS stream and
// wedging the server loop. (The console-mirror echoes one keystroke as >=3
// back-to-back broadcasts, hitting this on the first key.)
//
// The transport queues sends now, so SERIALISATION is no longer this queue's
// job — but the queue stays, because it was doing a second one that has no
// equivalent below it (design §6c). Every outbound WS frame — broadcast,
// axl_ws_send, pong — is enqueued PRE-encryption and only the head is handed
// down at a time; keeping one frame in flight is what leaves the rest
// DROPPABLE. Lossy back-pressure (drop-oldest on overflow) sheds a RAW frame
// before mbedtls_ssl_write ever runs, so an overflow can never desync the
// stream, and a frame already given to the transport is beyond reach of the
// drop policy — which is why exactly one is.
// ---------------------------------------------------------------------------

#define WS_OUT_MAX_FRAMES  AXL_WS_OUT_MAX_FRAMES
#define WS_OUT_MAX_BYTES   AXL_WS_OUT_MAX_BYTES

static void ws_outq_pump(HttpConn *conn);
static void ws_close_pending_now(HttpConn *conn);

/* Remove + free the head node (the frame whose send just completed). */
static void
ws_outq_pop_free_head(HttpConn *conn)
{
    WsOutNode *n = conn->ws_out_head;
    if (n == NULL) {
        return;
    }
    conn->ws_out_head = n->next;
    if (conn->ws_out_head == NULL) {
        conn->ws_out_tail = NULL;
    }
    conn->ws_out_count--;
    conn->ws_out_bytes -= n->len;
    axl_free(n->data);
    axl_free(n);
}

/* Drop the oldest DROPPABLE frame to stay within budget. The in-flight head
   (its buffer is referenced by a pending send) is never dropped, nor is a
   frame axl_ws_try_send queued (keep) -- drop the oldest queued, not yet
   sent, lossy frame instead. */
static void
ws_outq_drop_one(HttpConn *conn)
{
    WsOutNode *prev   = NULL;
    WsOutNode *victim = conn->ws_out_head;
    if (conn->ws_out_inflight) {
        prev   = conn->ws_out_head;          /* keep the in-flight head */
        victim = (prev != NULL) ? prev->next : NULL;
    }
    while (victim != NULL && victim->keep) {
        prev   = victim;
        victim = victim->next;
    }
    if (victim == NULL) {
        return;                               /* nothing droppable */
    }
    if (prev == NULL) {
        conn->ws_out_head = victim->next;
    } else {
        prev->next = victim->next;
    }
    if (conn->ws_out_tail == victim) {
        conn->ws_out_tail = prev;             /* prev is the head, or NULL */
    }
    conn->ws_out_count--;
    conn->ws_out_bytes -= victim->len;
    axl_free(victim->data);
    axl_free(victim);
}

/* Send completion: advance the queue. On error, reap the connection
   (reset_connection frees the rest of the queue). A completion delivered
   from inside the teardown's axl_tcp_close -- AXL_OK for a frame that had
   finished -- is ignored: ws_outq_clear frees the whole queue right after
   the close, and pumping the next frame would only offer it to a socket
   that refuses it. */
static bool ws_out_on_sent_body(AxlTcp *sock, AxlStatus status, void *data);

static bool
ws_out_on_sent(AxlTcp *sock, AxlStatus status, void *data)
{
    HttpConn *conn = (HttpConn *)data;

    return http_dispatch((conn != NULL) ? conn->server : NULL,
                         ws_out_on_sent_body, sock, status, data);
}

static bool
ws_out_on_sent_body(AxlTcp *sock, AxlStatus status, void *data)
{
    (void)sock;
    HttpConn *conn = (HttpConn *)data;
    if (conn == NULL || !conn->active || conn->tearing_down) {
        return false;
    }
    conn->ws_out_inflight = false;
    if (status != AXL_OK) {
        /* Broken transport — reap the connection. reset_connection clears the
           whole queue (including the head we were sending), so do NOT pop. */
        reset_connection(conn);
        return false;
    }
    ws_outq_pop_free_head(conn);
    if (conn->ws_close_deferred) {
        ws_close_pending_now(conn);   /* nothing more goes out; close it now */
        return false;
    }
    ws_outq_pump(conn);
    /* A refused try_send is owed one WRITABLE once half the budget is free:
       room for real progress, not one frame's worth of churn. Disarmed
       first, so a try_send from the handler that is refused re-arms. */
    if (conn->active && conn->ws_out_armed
        && conn->ws_out_bytes <= WS_OUT_MAX_BYTES / 2u
        && conn->ws_out_count <= WS_OUT_MAX_FRAMES / 2u) {
        conn->ws_out_armed = false;
        if (conn->ws_connected && conn->ws_conn_handler != NULL) {
            conn->ws_conn_handler((AxlWsConn *)conn, AXL_WS_WRITABLE, NULL, 0,
                                  conn->ws_data);
        }
    }
    return false;   /* one-shot per frame */
}

/* Insert an owned copy of @p key with @p value_owned (already allocated,
   possibly NULL from a failed allocation) into a table that owns both.
   Returns false on any allocation failure, with nothing kept and nothing
   leaked: the table's insert leaves both strings with the caller when it
   fails. */
static bool
ws_header_put(
    AxlHashTable *headers,      ///< table owning keys and values
    const char   *key,          ///< header name, copied
    char         *value_owned   ///< header value, ownership taken
)
{
    char *k = axl_strdup(key);

    if (k == NULL || value_owned == NULL
        || axl_hash_table_insert(headers, k, value_owned)
           == AXL_HASH_TABLE_ERR) {
        axl_free(k);
        axl_free(value_owned);
        return false;
    }
    return true;
}

/* If idle and a frame is queued, send the head (encrypted, for TLS). */
static void
ws_outq_pump(HttpConn *conn)
{
    if (conn->ws_out_inflight || !conn->active || conn->ws_out_head == NULL) {
        return;
    }
    WsOutNode *head = conn->ws_out_head;
    conn->ws_out_inflight = true;

    int rc;
    if (conn->tls_ctx != NULL) {
        /* tls_write_async encrypts head->data synchronously into its own
           buffer; the head node stays queued until ws_out_on_sent. */
        rc = axl_tls_write_async(conn->tls_ctx, head->data, head->len,
                                 conn->server->loop, ws_out_on_sent, conn);
    } else {
        /* The async send references head->data until completion — the head
           stays queued (and alive) until ws_out_on_sent pops it. */
        rc = axl_tcp_send_async(conn->sock, head->data, head->len,
                                conn->server->loop, NULL, ws_out_on_sent, conn);
    }
    if (rc == AXL_OK) {
        return;
    }
    conn->ws_out_inflight = false;
    /* The AXL_BUSY branch that stood here is gone: neither
       axl_tcp_send_async nor axl_tls_write_async refuses a send any more —
       they accept or fail (docs/AXL-Tcp-Queue-Design.md §3.2). So a non-OK
       return is now unambiguously a real failure. */
    reset_connection(conn);
}

/* Does a frame of @p len fit the budget as the queue stands, shedding
   nothing? */
static bool
ws_outq_fits(const HttpConn *conn, size_t len)
{
    return conn->ws_out_count < WS_OUT_MAX_FRAMES
           && conn->ws_out_bytes + len <= WS_OUT_MAX_BYTES;
}

static int ws_outq_push(HttpConn *conn, const void *frame, size_t len,
                        bool keep);

int
ws_outq_enqueue(HttpConn *conn, const void *frame, size_t len)
{
    return ws_outq_push(conn, frame, len, false);
}

/* Queue a frame. Lossy (keep false): shed older lossy frames to make room.
   Lossless (keep true): queue it only if it fits as things stand, else
   AXL_BUSY with nothing queued and the connection armed for WRITABLE. */
static int
ws_outq_push(HttpConn *conn, const void *frame, size_t len, bool keep)
{
    if (conn == NULL || frame == NULL || len == 0) {
        return AXL_ERR;
    }
    /* Nothing more goes out on a connection whose close is pending (a pong
       would retry the head frame a failed send left queued), or that is
       being torn down: a send from its own DISCONNECT handler would hand a
       frame to a transport closed, and a TLS context freed, right after. */
    if (conn->ws_close_deferred || conn->tearing_down) {
        return AXL_ERR;
    }

    /* Reject a single frame larger than the whole outbound budget instead of
       admitting it. The old escape hatch ("always allow a single frame larger
       than the byte budget") handed a multi-MB frame to the one-Transmit-in-
       flight transport as one giant send; a client that could not drain it
       (slow read / mid-send close) then wedged the entire single-threaded
       server. A frame this large is a caller bug — chunk the payload. */
    if (len > WS_OUT_MAX_BYTES) {
        /* log-level: the rc does reach the caller, but the frame is DROPPED on
           a connection that stays up -- silent data loss the peer cannot see
           and the status does not describe, which is what warning is for. It
           is also a caller bug that used to wedge the entire single-threaded
           server. (test-http.sh asserts it; that follows from it mattering,
           and is not the reason for the level.) */
        axl_warning("ws: frame %zu B exceeds outbound budget %u B; dropping "
                    "(chunk larger payloads)", len, WS_OUT_MAX_BYTES);
        return AXL_ERR;
    }

    if (keep && !ws_outq_fits(conn, len)) {
        conn->ws_out_armed = true;
        return AXL_BUSY;
    }

    /* Lossy back-pressure: drop the oldest droppable frame(s) until the new one
       fits within budget. Keep at least the in-flight head, and every frame
       try_send queued: with nothing left to shed the frame is queued over
       budget, by at most this one frame (the next lossy send sheds it). */
    while (!ws_outq_fits(conn, len)
           && conn->ws_out_count > (conn->ws_out_inflight ? 1u : 0u)) {
        size_t before = conn->ws_out_count;
        ws_outq_drop_one(conn);
        if (conn->ws_out_count == before) {
            break;   /* nothing more is droppable */
        }
    }

    WsOutNode *n = axl_new(WsOutNode);
    if (n == NULL) {
        return AXL_ERR;
    }
    n->data = axl_memdup(frame, len);
    if (n->data == NULL) {
        axl_free(n);
        return AXL_ERR;
    }
    n->len  = len;
    n->keep = keep;
    n->next = NULL;

    if (conn->ws_out_tail != NULL) {
        conn->ws_out_tail->next = n;
    } else {
        conn->ws_out_head = n;
    }
    conn->ws_out_tail = n;
    conn->ws_out_count++;
    conn->ws_out_bytes += len;

    ws_outq_pump(conn);
    return AXL_OK;
}

void
ws_outq_clear(HttpConn *conn)
{
    if (conn == NULL) {
        return;
    }
    /* Frees every queued frame including the in-flight head: its async send was
       just retired by axl_tcp_close (reset_connection runs close first), which
       delivered its callback. The firmware never held head->data itself --
       AxlTcp hands it a copy of each piece (axl-tcp.h, axl_tcp_send_async) --
       so once that callback has run nothing references it.

       This used to note a bounded leak, twice over: a TLS in-flight frame's
       CIPHERTEXT lives in a TlsWriteAsyncCtx that axl_tcp_close cancelled
       WITHOUT firing tls_write_async_done, so that wctx + enc buffer were lost,
       one frame per teardown-mid-send. This layer keeps exactly one frame
       outstanding, so a TLS frame at teardown was ALWAYS the active one — the
       case the queue's first cut still did not cover.

       FIXED once send callbacks became deferred: close retires the ACTIVE send
       as well as the queued ones and delivers every owed callback before it
       returns -- AXL_CANCELLED for a send still pending, the real status for
       one that had already finished -- so tls_write_async_done runs and frees
       both. The reason it could not be done before was that firing a
       callback inline from teardown re-entered it via on_response_sent ->
       reset_connection -> axl_tcp_close; a deferred callback re-entering a
       closed socket is a no-op instead. docs/AXL-Tcp-Queue-Design.md §6b. */
    WsOutNode *n = conn->ws_out_head;
    while (n != NULL) {
        WsOutNode *next = n->next;
        axl_free(n->data);
        axl_free(n);
        n = next;
    }
    conn->ws_out_head     = NULL;
    conn->ws_out_tail     = NULL;
    conn->ws_out_count    = 0;
    conn->ws_out_bytes    = 0;
    conn->ws_out_inflight = false;
    conn->ws_out_armed    = false;
}

/* Complete a close an app-called send deferred, from a server callback
   (nothing of the app's is on the stack). Removes the one-shot, if any. */
static void
ws_close_pending_now(HttpConn *conn)
{
    if (conn->active && conn->ws_close_deferred && !conn->tearing_down
        && !conn->ws_in_connect && conn->ws_in_send == 0) {
        if (conn->ws_close_abortive) {
            reset_connection_abortive(conn);
        } else {
            reset_connection(conn);
        }
    }
}

/* The one-shot: a close an app-called send deferred (its transport failed),
   run from the loop after the app's call has returned, as any other
   teardown runs. */
static bool
ws_close_deferred_cb(void *data)
{
    HttpConn      *conn = (HttpConn *)data;
    AxlHttpServer *s    = conn->server;

    http_dispatch_begin(s);
    conn->ws_close_src = 0;
    ws_close_pending_now(conn);
    http_dispatch_end(s);
    return AXL_SOURCE_REMOVE;
}

/* Queue a frame from an app-called send, with the connection's teardown held
   off while the send is on the stack (do_reset_connection defers it). A send
   whose transport failed has deferred the close: it returns AXL_ERR, and the
   close -- DISCONNECT included -- runs from the loop. Inside CONNECT the
   CONNECT delivery runs it instead, once the handler returns. */
static int
ws_send_frame(HttpConn *conn, const void *frame, size_t len, bool keep)
{
    conn->ws_in_send++;
    int rc = ws_outq_push(conn, frame, len, keep);
    conn->ws_in_send--;
    if (conn->ws_in_send == 0 && conn->ws_close_deferred && !conn->ws_in_connect) {
        if (conn->ws_close_src == 0) {
            /* 1 ms: axl_loop_add_timeout refuses 0. Without a source (no
               room, or no loop running) the close still completes: at the
               connection's next event, when the app closes it, or when the
               server is freed. */
            conn->ws_close_src = axl_loop_add_timeout(conn->server->loop, 1,
                                                      ws_close_deferred_cb, conn);
            if (conn->ws_close_src == 0) {
                axl_warning("ws: cannot schedule a failed send's close; it "
                            "completes at the connection's next event, the "
                            "app's close, or the server's free");
            }
        }
        return AXL_ERR;
    }
    if (conn->ws_close_deferred) {
        return AXL_ERR;   /* inside CONNECT, or a nested send: not delivered */
    }
    return rc;
}

static int ws_broadcast_body(AxlHttpServer *s, const char *path,
                             const void *bcast_data, size_t size);

/* Bracketed so a server free asked for while the loop runs waits until it is
   done. A connection whose send fails does not tear down mid-loop: its close
   is deferred to the loop (ws_send_frame). */
int
axl_http_server_ws_broadcast(AxlHttpServer *s, const char *path,
                             const void *bcast_data, size_t size)
{
    int rc;

    http_dispatch_begin(s);
    rc = ws_broadcast_body(s, path, bcast_data, size);
    http_dispatch_end(s);
    return rc;
}

static int
ws_broadcast_body(AxlHttpServer *s, const char *path,
                  const void *bcast_data, size_t size)
{
    uint8_t *frame;
    size_t   frame_len;
    size_t   frame_buf_size;

    if (s == NULL || path == NULL || bcast_data == NULL || size == 0) {
        return AXL_ERR;
    }

    if (s->conns == NULL) {
        return AXL_ERR;
    }

    /* Build the frame once, send to all matching clients */
    frame_buf_size = size + 14;
    frame = axl_malloc(frame_buf_size);
    if (frame == NULL) {
        axl_error("ws broadcast frame alloc failed: %zu bytes", frame_buf_size);
        return AXL_ERR;
    }

    frame_len = ws_build_frame(WS_OP_TEXT, bcast_data, size,
                               frame, frame_buf_size);
    if (frame_len == 0) {
        axl_free(frame);
        return AXL_ERR;
    }

    for (size_t i = 0; i < s->max_conns; i++) {
        HttpConn *conn = &s->conns[i];
        if (!conn->active || !conn->is_websocket || conn->ws_close_deferred
            || conn->tearing_down) {
            continue;   /* closing: its own DISCONNECT may be the broadcaster */
        }
        if (conn->ws_path == NULL || axl_strcmp(conn->ws_path, path) != 0) {
            continue;
        }

        /* Through the connection's outbound queue (it copies the frame), so
           a burst of broadcasts is delivered in order and stays subject to the
           queue's drop-oldest policy for as long as it is undelivered. */
        if (ws_send_frame(conn, frame, frame_len, false) != AXL_OK) {
            axl_warning("ws broadcast enqueue failed for conn %zu", i);
        }
    }

    axl_free(frame);
    return AXL_OK;
}

// ---------------------------------------------------------------------------
// WebSocket upgrade
// ---------------------------------------------------------------------------

void
handle_websocket_upgrade(
    AxlHttpServer *s,
    HttpConn      *conn
    )
{
    const char *key;
    const char *version;
    char *accept_key;
    char response[512];
    size_t resp_len;
    size_t i;

    /* Validate required headers */
    key = axl_hash_table_lookup(conn->headers, "sec-websocket-key");
    version = axl_hash_table_lookup(conn->headers, "sec-websocket-version");

    if (key == NULL || version == NULL) {
        send_error_response(conn, 400);
        /* reset_connection runs from on_response_sent now */
        return;
    }

    if (axl_strcmp(version, "13") != 0) {
        send_error_response(conn, 400);
        /* reset_connection runs from on_response_sent now */
        return;
    }

    /* Find matching WebSocket route */
    for (i = 0; i < s->ws_route_count; i++) {
        if (axl_strcmp(s->ws_routes[i].path, conn->path) == 0) {
            break;
        }
    }

    if (i >= s->ws_route_count) {
        send_error_response(conn, 404);
        /* reset_connection runs from on_response_sent now */
        return;
    }

    /* Authenticate the upgrade for a per-connection (_ex) endpoint that
       requested it — exactly like an HTTP route, but capturing the resolved
       identity so axl_ws_conn_auth can surface it. Reject (no handshake)
       before computing the accept key. */
    AxlAuthInfo ws_auth;
    axl_memset(&ws_auth, 0, sizeof(ws_auth));
    bool authed = false;
    uint32_t auth_flags = s->ws_routes[i].auth_flags;
    if (auth_flags != AXL_ROUTE_NO_AUTH) {
        if (s->auth_cb == NULL) {
            send_error_response(conn, 401);
            return;
        }
        AxlHttpRequest req;
        axl_memset(&req, 0, sizeof(req));
        req.method  = conn->method;
        req.path    = conn->path;
        req.query   = conn->query;
        req.headers = conn->headers;
        req.request_id = conn->request_id;
        axl_memcpy(req.client_addr, conn->client_addr, sizeof(req.client_addr));
        if (s->auth_cb(&req, &ws_auth, s->auth_data) != 0) {
            send_error_response(conn, 401);
            return;
        }
        if ((auth_flags & AXL_ROUTE_ADMIN) && ws_auth.role < AXL_ROUTE_ADMIN) {
            send_error_response(conn, 403);
            return;
        }
        authed = true;
    }

    /* Build the 101 Switching Protocols response and send it
       through the regular async path. send_response builds the
       status line + Connection header itself; we add the WS
       custom headers (Upgrade, Sec-WebSocket-Accept) via the
       AxlHttpResponse.headers hash table. send_response
       special-cases status 101 to emit "Connection: Upgrade"
       (RFC 6455 §4.2.2) instead of the keep-alive/close token, so
       we deliberately do NOT add a Connection header here (a
       second one would violate the handshake).

       Stamp the WS state here; AXL_WS_CONNECT fires later, from
       on_response_sent once the 101 has actually been sent (see
       ws_connect_pending below). on_response_sent sees keep_alive=true
       with is_websocket=true and runs the keep-alive branch —
       start_conn_recv re-arms the recv that on_recv_complete routes to
       process_websocket_data when is_websocket is set. */
    (void)response;
    (void)resp_len;

    /* Sec-WebSocket-Accept (computed once). */
    accept_key = ws_compute_accept_key(key);
    if (accept_key == NULL) {
        send_error_response(conn, 500);
        return;
    }

    AxlHttpResponse upgrade_resp = {0};
    upgrade_resp.status_code = 101;
    /* The table OWNS both key and value (freed on axl_hash_table_free
       below). axl_hash_table_new_str would copy the strdup'd key -- leaking
       the original -- and borrow the value, leaking it: every upgrade used
       to leak all four strings. Same contract as set_content_range_header. */
    upgrade_resp.headers = axl_hash_table_new_full(axl_str_hash, axl_str_equal,
                                                   axl_free_impl, axl_free_impl);
    if (upgrade_resp.headers == NULL) {
        axl_free(accept_key);
        send_error_response(conn, 500);
        return;
    }
    if (!ws_header_put(upgrade_resp.headers, "Upgrade",
                       axl_strdup("websocket"))) {
        axl_free(accept_key);
        axl_hash_table_free(upgrade_resp.headers);
        send_error_response(conn, 500);
        return;
    }
    if (!ws_header_put(upgrade_resp.headers, "Sec-WebSocket-Accept",
                       accept_key)) {
        axl_hash_table_free(upgrade_resp.headers);
        send_error_response(conn, 500);
        return;
    }

    conn->is_websocket    = true;
    conn->ws_handler      = s->ws_routes[i].handler;
    conn->ws_conn_handler = s->ws_routes[i].conn_handler;
    conn->ws_data         = s->ws_routes[i].data;
    conn->ws_user_data    = NULL;
    conn->ws_auth         = ws_auth;
    conn->ws_authed       = authed;
    conn->ws_path         = axl_strdup(s->ws_routes[i].path);
    if (conn->ws_path == NULL) {
        conn->is_websocket = false;
        axl_hash_table_free(upgrade_resp.headers);
        send_error_response(conn, 500);
        return;
    }
    conn->keep_alive      = true;

    /* Defer AXL_WS_CONNECT until the 101 has actually been sent (fired from
       on_response_sent's keep-alive branch). Firing it here — before
       send_response queues the 101 — would let a greeting axl_ws_send write a
       WS frame ahead of the status line and corrupt the handshake, and the
       handler's return couldn't gate the connection. */
    conn->ws_connect_pending = true;

    send_response(conn, &upgrade_resp);
    /* send_response memcpy'd headers via axl_hash_table_foreach;
       free our table here (caller owns it — dispatch_request would
       have freed via its tail, but we're not in dispatch_request). */
    axl_hash_table_free(upgrade_resp.headers);
}

// ---------------------------------------------------------------------------
// WebSocket frame dispatch
// ---------------------------------------------------------------------------

void
process_websocket_data(
    AxlHttpServer *s,
    HttpConn      *conn,
    const uint8_t *data,
    size_t         data_len
    )
{
    uint8_t *buf;
    size_t   buf_len;
    uint32_t gen = conn->gen;   /* see HttpConn.gen: a handler can outlive it */

    /* A close a failed send left pending: complete it, deliver nothing.
       This is the server's callback, so DISCONNECT may fire here. */
    if (conn->ws_close_deferred) {
        ws_close_pending_now(conn);
        return;
    }

    /* Combine partial data from previous receive */
    if (conn->ws_partial_buf != NULL && conn->ws_partial_len > 0) {
        buf_len = conn->ws_partial_len + data_len;
        buf = axl_malloc(buf_len);
        if (buf == NULL) {
            reset_connection(conn);
            return;
        }
        axl_memcpy(buf, conn->ws_partial_buf, conn->ws_partial_len);
        axl_memcpy(buf + conn->ws_partial_len, data, data_len);
        axl_free(conn->ws_partial_buf);
        conn->ws_partial_buf = NULL;
        conn->ws_partial_len = 0;
    } else {
        buf = (uint8_t *)data;
        buf_len = data_len;
    }

    /* Process all complete frames in the buffer */
    size_t offset = 0;
    while (offset < buf_len) {
        WsFrameHeader hdr;
        size_t hdr_len = ws_parse_header(buf + offset, buf_len - offset, &hdr);

        if (hdr_len == 0) {
            /* Incomplete frame — save for next receive */
            size_t remaining = buf_len - offset;
            conn->ws_partial_buf = axl_malloc(remaining);
            if (conn->ws_partial_buf != NULL) {
                axl_memcpy(conn->ws_partial_buf, buf + offset, remaining);
                conn->ws_partial_len = remaining;
            }
            break;
        }

        uint8_t *payload = buf + offset + hdr.header_len;

        /* Unmask client data */
        if (hdr.masked) {
            ws_unmask(payload, hdr.payload_len, hdr.mask);
        }

        /* Handle control frames */
        if (hdr.opcode == WS_OP_PING) {
            /* Respond with pong via the outbound queue — the connection stays
               open, and the queue serializes it behind any in-flight frame (a
               synchronous send would wedge a resident driver-tick loop, and a
               direct encrypt-then-send could desync TLS; see ws_outq_enqueue). */
            uint8_t pong_buf[256];
            size_t pong_len = ws_build_frame(WS_OP_PONG, payload,
                hdr.payload_len, pong_buf, sizeof(pong_buf));
            /* (A pending close never reaches here -- the parser returns
               first -- and ws_outq_push refuses one anyway.) */
            if (pong_len > 0 && !conn->ws_close_deferred) {
                ws_outq_enqueue(conn, pong_buf, pong_len);
            }
            if (!http_conn_same(conn, gen)) {
                if (buf != data) {
                    axl_free(buf);
                }
                return;   /* the pong's send failed and tore the connection down */
            }
        } else if (hdr.opcode == WS_OP_CLOSE) {
            /* Clean close: tear down. Do NOT synchronously echo a close
               frame — a blocking send here spins a nested ephemeral
               axl_loop_run that cannot progress at the raised TPL of a
               resident driver-tick loop (the adbf5461 / axl_tls_free
               hazard), wedging the loop. The transport teardown from
               axl_tcp_close conveys the close (mirrors axl_tls_free
               dropping the close_notify alert): a FIN in the foreground
               when nothing is left to send, and an RST when a frame is
               still in flight (a close with a send pending is abortive) or
               under the driver pump (a graceful Close() would itself wedge
               at a raised TPL; see tcp_close_impl for both promotions). */
            if (buf != data) {
                axl_free(buf);
            }
            reset_connection(conn);
            return;
        } else if (hdr.opcode == WS_OP_TEXT || hdr.opcode == WS_OP_BINARY) {
            /* Dispatch to the per-connection handler (_ex) if registered,
               else the broadcast-style handler. */
            AxlWsEvent event = (hdr.opcode == WS_OP_TEXT)
                ? AXL_WS_TEXT : AXL_WS_BINARY;
            if (conn->ws_conn_handler != NULL) {
                conn->ws_conn_handler((AxlWsConn *)conn, event, payload,
                                      hdr.payload_len, conn->ws_data);
            } else if (conn->ws_handler != NULL) {
                conn->ws_handler(event, payload, hdr.payload_len,
                                 conn->ws_data);
            }
            /* A handler may have torn the connection down (axl_ws_conn_close):
               stop parsing further frames into a reset conn -- or into the
               slot's NEXT connection, which a handler running a nested loop
               can outlive its own into (HttpConn.gen). One whose send failed
               left the close PENDING: no more frames reach the app, and the
               close is completed here, now the handler has returned (this is
               the server's callback, not the app's). */
            if (!http_conn_same(conn, gen) || conn->ws_close_deferred) {
                if (buf != data) {
                    axl_free(buf);
                }
                if (http_conn_same(conn, gen)) {
                    ws_close_pending_now(conn);
                }
                return;
            }
        }

        offset += hdr.header_len + hdr.payload_len;
    }

    if (buf != data) {
        axl_free(buf);
    }

    /* Continue receiving (skip if a handler closed the connection). */
    if (conn->active) {
        start_conn_recv(s, conn);
    }
}

// ---------------------------------------------------------------------------
// Per-connection WebSocket API (P1)
// ---------------------------------------------------------------------------

static int ws_send_body(AxlWsConn *ws_conn, size_t opcode, const void *data,
                        size_t size, bool keep);

/* Bracketed like a server callback (http_dispatch_begin): a send no longer
   tears its connection down inside the call (ws_send_frame defers it), but
   the bracket keeps any server free asked for meanwhile until it returns. */
static int
ws_send_dispatch(AxlWsConn *ws_conn, size_t opcode, const void *data,
                 size_t size, bool keep)
{
    HttpConn      *conn = (HttpConn *)ws_conn;
    AxlHttpServer *s    = (conn != NULL) ? conn->server : NULL;
    int            rc;

    http_dispatch_begin(s);
    rc = ws_send_body(ws_conn, opcode, data, size, keep);
    http_dispatch_end(s);
    return rc;
}

int
axl_ws_send(AxlWsConn *ws_conn, size_t opcode, const void *data, size_t size)
{
    return ws_send_dispatch(ws_conn, opcode, data, size, false);
}

int
axl_ws_try_send(AxlWsConn *ws_conn, size_t opcode, const void *data, size_t size)
{
    return ws_send_dispatch(ws_conn, opcode, data, size, true);
}

static int
ws_send_body(AxlWsConn *ws_conn, size_t opcode, const void *data, size_t size,
             bool keep)
{
    HttpConn *conn = (HttpConn *)ws_conn;
    if (conn == NULL || data == NULL || size == 0) {
        return AXL_ERR;
    }
    /* A close asked for from inside CONNECT is deferred until CONNECT
       returns (do_reset_connection), but the connection is closed as far as
       the app is concerned: a frame queued now would only turn that close
       into a reset and be dropped. */
    if (!conn->active || !conn->is_websocket || conn->ws_close_deferred) {
        return AXL_ERR;
    }

    uint8_t wsop;
    if (opcode == AXL_WS_TEXT) {
        wsop = WS_OP_TEXT;
    } else if (opcode == AXL_WS_BINARY) {
        wsop = WS_OP_BINARY;
    } else {
        return AXL_ERR;
    }

    size_t   frame_buf_size = size + 14;
    uint8_t *frame = axl_malloc(frame_buf_size);
    if (frame == NULL) {
        return AXL_ERR;
    }
    size_t frame_len = ws_build_frame(wsop, data, size, frame, frame_buf_size);
    if (frame_len == 0) {
        axl_free(frame);
        return AXL_ERR;
    }

    /* Through the connection's outbound queue (it copies the frame), so
       back-to-back sends are delivered in order; a lossy one stays subject
       to the queue's drop-oldest policy for as long as it is undelivered. */
    int rc = ws_send_frame(conn, frame, frame_len, keep);
    axl_free(frame);
    return rc;
}

int
axl_ws_conn_auth(AxlWsConn *ws_conn, AxlAuthInfo *out)
{
    HttpConn *conn = (HttpConn *)ws_conn;
    if (conn == NULL || out == NULL || !conn->ws_authed) {
        return AXL_ERR;
    }
    *out = conn->ws_auth;
    return AXL_OK;
}

int
axl_ws_conn_peer(AxlWsConn *ws_conn, uint8_t out[4])
{
    HttpConn *conn = (HttpConn *)ws_conn;
    if (conn == NULL || out == NULL) {
        return AXL_ERR;
    }
    uint8_t tmp[4];
    if (axl_ipv4_parse(conn->client_addr, tmp) != AXL_OK) {
        return AXL_ERR;
    }
    axl_memcpy(out, tmp, 4);
    return AXL_OK;
}

void
axl_ws_conn_set_user_data(AxlWsConn *ws_conn, void *user)
{
    HttpConn *conn = (HttpConn *)ws_conn;
    if (conn != NULL) {
        conn->ws_user_data = user;
    }
}

void *
axl_ws_conn_user_data(AxlWsConn *ws_conn)
{
    HttpConn *conn = (HttpConn *)ws_conn;
    return (conn != NULL) ? conn->ws_user_data : NULL;
}

int
axl_ws_conn_close(AxlWsConn *ws_conn)
{
    HttpConn *conn = (HttpConn *)ws_conn;
    if (conn == NULL || !conn->active || !conn->is_websocket) {
        return AXL_ERR;
    }
    /* A close already pending is the app's to complete once nothing it
       waits for is on the stack: a send whose transport failed defers its
       teardown to a loop one-shot, and the app closing first must not be
       refused -- nor wait on a one-shot that could not be scheduled. Inside
       CONNECT (or a send) it stays pending, and this close is a no-op. */
    if (conn->ws_close_deferred && (conn->ws_in_connect || conn->ws_in_send > 0)) {
        return AXL_ERR;
    }
    /* Tear down (reset_connection fires the handler's AXL_WS_DISCONNECT).
       Do NOT synchronously send a close frame: a handler may call this from
       inside the loop dispatch, and a blocking send wedges a resident
       driver-tick loop (the nested-ephemeral-loop / raised-TPL hazard — see
       process_websocket_data's WS_OP_CLOSE branch and axl_tls_free). The TCP
       teardown from axl_tcp_close conveys the close: a FIN, or an RST if a
       frame is still in flight (a close with a send pending is abortive). */
    /* Bracketed: the DISCONNECT this fires may free the server. */
    AxlHttpServer *srv = conn->server;

    http_dispatch_begin(srv);
    reset_connection(conn);
    http_dispatch_end(srv);
    return AXL_OK;
}
