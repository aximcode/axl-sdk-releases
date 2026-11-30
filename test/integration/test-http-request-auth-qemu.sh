#!/bin/bash
# test-meta: arch=both needs= est=45 local-only=0 guest=standard
# test-http-request-auth-qemu.sh -- axl_http_request_auth: a handler reads
# the identity the route's auth callback resolved, so it need not
# authenticate again, and the callback runs once per request.
#
# AxlTestNet.efi serve-request-auth (see its fixture comment): every answer
# is `rc=R user=U role=N cb=C mw=M` -- the accessor's rc and identity in the
# handler, the callback's calls for this request, and the accessor's rc in
# middleware (which runs before the check).
#
# What is pinned, exactly:
#  - AXL_ROUTE_AUTH: the handler reads the callback's username and role
#    (rc=0), and the callback ran ONCE;
#  - AXL_ROUTE_ADMIN: the same, role 2;
#  - AXL_ROUTE_NO_AUTH: AXL_NOT_FOUND (-5), no callback;
#  - middleware, before the check, gets AXL_NOT_FOUND on every route;
#  - a refused request ran the callback once (seen in the next answer), and
#    a role-1 identity is refused an ADMIN route (403), also with one call;
#  - no identity outlives its request: on ONE keep-alive connection, an
#    authenticated GET, then an open GET whose request carries no X-User,
#    and an authenticated upload followed the same way (CONTROL: the second
#    transfer opened no connection of its own, num_connects=0);
#  - an upload route: every handler call (each chunk and the final one) reads
#    the uploader's identity, and the callback ran once for the upload;
#  - Expect: 100-continue: the callback runs twice, as AxlAuthCallback
#    documents (an early check before the body, then with it), and the
#    handler reads the identity;
#  - NULL arguments are AXL_ERR (-1).
#
# Usage: ./test/integration/test-http-request-auth-qemu.sh [--arch X64|AARCH64]

export TEST_SKIP_RATCHET=1
source "$(dirname "$0")/common-test.sh"
test_parse_args "$@"
test_setup

HOST_PORT=$(test_port 0)
GUEST_PORT=8080

declare -A _NATIVE_ARCH_MAP=([X64]=x64 [AARCH64]=aa64)
_native_arch="${_NATIVE_ARCH_MAP[$TEST_ARCH]:-x64}"
TEST_BUILD_DIR="$(test_build_dir)"
"$PROJECT_DIR/scripts/axl-build.sh" ARCH="$_native_arch" all tests 2>&1 | tail -2
test_add_efi "$TEST_BUILD_DIR/AxlTestNet.efi"

PASS=0
FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL + 1)); }
# expect DESC WANT GOT
expect() {
    if [[ "$3" == "$2" ]]; then pass "$1 ($2)"; else fail "$1: want '$2', got '$3'"; fi
}
guest_lines() { grep -acxF -- "$1" "$TEST_CLEAN_LOG" || true; }
URL="http://127.0.0.1:${HOST_PORT}"
get() { curl -s --max-time 10 -H "Connection: close" "$@" 2>/dev/null || true; }

echo "=== HTTP request auth ($TEST_ARCH) ==="

test_use_nsh serve-request-auth
test_build_image
test_build_qemu_cmd
test_add_port_forward "$HOST_PORT" "$GUEST_PORT"
test_run_background
if ! test_wait_boot "READY" 60; then
    fail "server did not reach READY within ${TEST_WAITED_S} s"
    test_clean_log; tail -30 "$TEST_CLEAN_LOG"
    test_cleanup
    exit 1
fi

expect "AUTH route: the handler reads the callback's identity; one callback" \
    "rc=0 user=alice role=1 cb=1 mw=-5" "$(get -H 'X-User: alice' "$URL/ra/auth")"
expect "ADMIN route: the same, role 2" \
    "rc=0 user=root role=2 cb=1 mw=-5" \
    "$(get -H 'X-User: root' -H 'X-Role: admin' "$URL/ra/admin")"
expect "NO_AUTH route: no identity (AXL_NOT_FOUND) and no callback" \
    "rc=-5 user=- role=0 cb=0 mw=-5" "$(get "$URL/ra/open")"
expect "CONTROL: a request with no X-User is refused" \
    "401" "$(get -o /dev/null -w '%{http_code}' "$URL/ra/auth")"
expect "the refused request ran the callback once (counted into the next answer)" \
    "rc=-5 user=- role=0 cb=1 mw=-5" "$(get "$URL/ra/open")"
expect "CONTROL: a role-1 identity is refused an ADMIN route" \
    "403" "$(get -o /dev/null -w '%{http_code}' -H 'X-User: carol' "$URL/ra/admin")"
expect "the 403 ran the callback once" \
    "rc=-5 user=- role=0 cb=1 mw=-5" "$(get "$URL/ra/open")"
# Two transfers on one connection: no Connection: close; --next drops the
# first transfer's options (X-User), keeping the connection.
KA=$(curl -s --max-time 10 -H 'X-User: alice' -w ' conn=%{num_connects}\n' \
         "$URL/ra/auth" --next -w ' conn=%{num_connects}\n' "$URL/ra/open" \
         2>/dev/null || true)
expect "keep-alive: GET then open GET -- the second has no identity, on the same connection" \
    "rc=0 user=alice role=1 cb=1 mw=-5 conn=1|rc=-5 user=- role=0 cb=0 mw=-5 conn=0" \
    "$(printf '%s' "$KA" | paste -sd '|')"
KU=$(head -c 200000 /dev/zero | tr '\0' 'U' | \
     curl -s --max-time 10 -X PUT --data-binary @- -H 'X-User: bob' \
          -w ' conn=%{num_connects}\n' "$URL/ra/up" \
          --next -w ' conn=%{num_connects}\n' "$URL/ra/open" 2>/dev/null || true)
expect "keep-alive: upload then open GET -- the upload's identity does not carry over" \
    "upload calls=5 ok=5 cb=1 conn=1|rc=-5 user=- role=0 cb=0 mw=-5 conn=0" \
    "$(printf '%s' "$KU" | paste -sd '|')"
expect "upload: every handler call reads the uploader; one callback" \
    "upload calls=5 ok=5 cb=1" \
    "$(head -c 200000 /dev/zero | tr '\0' 'U' | \
       get -X PUT --data-binary @- -H 'X-User: bob' "$URL/ra/up")"
expect "Expect: 100-continue: two callbacks, as documented; the handler reads the identity" \
    "rc=0 user=alice role=1 cb=2 mw=-5" \
    "$(head -c 2000 /dev/zero | tr '\0' 'B' | \
       get -X POST --data-binary @- -H 'Expect: 100-continue' -H 'X-User: alice' "$URL/ra/auth")"

STOP_BODY=$(get "$URL/stop")
test_wait_for "REQ-AUTH: DONE" 30 || true
test_clean_log
grep -a '^REQ-AUTH:' "$TEST_CLEAN_LOG" | sed 's/^/    guest: /' || true
expect "CONTROL: /stop answered" "stopping" "$STOP_BODY"
expect "NULL arguments are AXL_ERR" 1 "$(guest_lines 'REQ-AUTH: null rc=-1/-1')"
expect "the heap recorded no corruption" 1 "$(guest_lines 'REQ-AUTH: MEM-CORRUPTION 0')"
expect "the fixture ran to the end" 1 "$(guest_lines 'REQ-AUTH: DONE')"
if test_check_leaks; then pass "no leaks at teardown"; else fail "leaks at teardown"; fi
test_cpu_check || true
test_cleanup

echo ""
printf "HTTP request auth: %d passed, %d failed (%s)\n" "$PASS" "$FAIL" "$TEST_ARCH"
[[ $FAIL -eq 0 && $PASS -gt 0 ]] && exit 0 || exit 1
