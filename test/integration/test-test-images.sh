#!/bin/bash
# test-meta: arch=none needs= est=20 local-only=0
# test-test-images.sh -- which build-tree images does each integration test
# stage? (scripts/test-images.py, docs/AXL-Test-Selection-Design.md §4.3)
#
# The selector runs a test when an image it stages changed, so the map must
# OVER-approximate: a test it under-maps is a test a change skips. Pinned on
# fixture tests (an isolated --root) and on the real tree:
#
#   - a test_add_efi of a build-tree image maps to that image;
#   - an image a SOURCED lib names, staged through a variable the resolver
#     cannot follow, still maps (the name is enough);
#   - a staging site the resolver cannot resolve makes the test OPAQUE (`*`),
#     never an empty mapping;
#   - a test that builds against the SDK itself (install.sh, axl-cc) is `@sdk`;
#   - a host-only test that stages nothing prints `-` -- checked and found
#     nothing, which is not the same as never looked at (and the control that
#     shows the map is not simply "everything"); a named test that does not
#     exist is exit 2.
#
# Usage: ./test/integration/test-test-images.sh

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=/dev/null
source "$SCRIPT_DIR/common-test.sh"
set +e
set -uo pipefail

TI="$PROJECT_DIR/scripts/test-images.py"
TMP="$(mktemp -d -t axl-test-images.XXXXXXXX)"; axl_trap_exit 'rm -rf "$TMP"'

want() {
    if [[ "$2" == "$3" ]]; then test_host_pass "$1"
    else test_host_fail "$1: got
$2
want
$3"; fi
}

echo "=== test -> images map ==="

# A fixture root shaped like the tree: test/integration with a lib, and a
# build tree whose registry declares three images.
R="$TMP/root"; I="$R/test/integration"; T="$TMP/tree"
mkdir -p "$I/lib" "$T"
printf '%s\n' AxlTestNet.efi AxlTestData.efi unused.efi tools/sshd.efi tools/raw/sshd.efi \
    tools/sleep.efi tools/agent.efi > "$T/axl-images.txt"
printf '# test-meta: arch=x64 needs= est=1 local-only=0\n' > "$I/common-test.sh"
# A one-line function first: it must not swallow the top-level line after it.
# fx_stage_data names its image inside a multi-line body (credited to the
# tests that CALL it); fx_unused's image is credited to nobody.
cat > "$I/lib/fx-lib.sh" <<'EOF'
fx_stage_sshd() { local efi="$1"; cp "$efi" "$TEST_STAGING/"; }
FX_SSHD_IMAGE="sshd.efi"
fx_stage_data() {
    test_add_efi "$TEST_BUILD_DIR/AxlTestData.efi"
}
fx_unused() {
    test_add_efi "$TEST_BUILD_DIR/unused.efi"
}
EOF
cat > "$I/test-fx-fn.sh" <<'EOF'
# test-meta: arch=x64 needs= est=1 local-only=0
source "$SCRIPT_DIR/lib/fx-lib.sh"
fx_stage_data
EOF
cat > "$I/test-fx-net.sh" <<'EOF'
# test-meta: arch=x64 needs= est=1 local-only=0
TEST_BUILD_DIR="$(test_build_dir)"
test_add_efi "$TEST_BUILD_DIR/AxlTestNet.efi"
EOF
# The commonest form in the tree: $(dirname "$0")/lib/..., a space and quotes
# inside the path.
cat > "$I/test-fx-lib.sh" <<'EOF'
# test-meta: arch=x64 needs= est=1 local-only=0
source "$(dirname "$0")/lib/fx-lib.sh"
fx_stage_sshd "$(test_build_dir)/tools/$FX_SSHD_IMAGE"
EOF
cat > "$I/test-fx-opaque.sh" <<'EOF'
# test-meta: arch=x64 needs= est=1 local-only=0
cp "$(pick_an_image)" "$TEST_STAGING/"
EOF
cat > "$I/test-fx-sdk.sh" <<'EOF'
# test-meta: arch=none needs= est=1 local-only=0
"$PROJECT_DIR/scripts/install.sh" --prefix "$TMPDIR/sdk"
"$TMPDIR/sdk/bin/axl-cc" hello.c -o hello.efi
EOF
cat > "$I/test-fx-host.sh" <<'EOF'
# test-meta: arch=none needs= est=1 local-only=0
grep -q foo "$PROJECT_DIR/README.md"
EOF
# A companion .nsh: its tools are staged by a name built at run time
# (_test_stage_used_tools), so the script itself is read.
printf '# test-meta: arch=x64 needs= est=1 local-only=0\ntest_use_nsh\n' > "$I/test-fx-nsh.sh"
printf 'sleep.efi 1\n' > "$I/test-fx-nsh.nsh"
# A pooled guest test runs the agent.
printf '# test-meta: arch=x64 needs= est=1 local-only=0 guest=standard\n' > "$I/test-fx-guest.sh"
# ...and so does a guest=none test that leases guests itself (leases=),
# declared on a second header line.
printf '# test-meta: arch=x64 needs= est=1 local-only=0 guest=none\n# test-meta: leases=standard\n' > "$I/test-fx-lease.sh"
cat > "$I/test-fx-cxx.sh" <<'EOF'
# test-meta: arch=none needs= est=1 local-only=0
"$(test_sdk_dir)/bin/axl-c++" seam.cpp -o seam.efi
EOF
# What a run OBSERVED is added; a test with an arch and no observation yet
# prints `?` -- unknown, which the selector runs.
O="$TMP/observed"; mkdir -p "$O"
printf '# script %s\nunused.efi\n' "$(sha256sum "$I/test-fx-net.sh" | cut -d' ' -f1)" \
    > "$O/test-fx-net.sh@X64.txt"
# A record of an OLDER script: its images still count, but the test is
# unknown again -- the edit may stage more.
printf '# script 0000\nAxlTestData.efi\n' > "$O/test-fx-nsh.sh@X64.txt"

out=$(python3 "$TI" --tree "$T" --root "$R" --observed "$O" --arch X64 2>&1); rc=$?
want "fixture map: staging sites, sourced libs (both source forms), a companion .nsh, the agent (guest= and leases=), sdk (axl-cc and axl-c++), observed records, unknowns" \
    "$out rc=$rc" \
"test-fx-cxx.sh	@sdk
test-fx-fn.sh	?
test-fx-fn.sh	AxlTestData.efi
test-fx-fn.sh	tools/raw/sshd.efi
test-fx-fn.sh	tools/sshd.efi
test-fx-guest.sh	?
test-fx-guest.sh	tools/agent.efi
test-fx-host.sh	-
test-fx-lease.sh	?
test-fx-lease.sh	tools/agent.efi
test-fx-lib.sh	?
test-fx-lib.sh	tools/raw/sshd.efi
test-fx-lib.sh	tools/sshd.efi
test-fx-net.sh	AxlTestNet.efi
test-fx-net.sh	unused.efi
test-fx-nsh.sh	?
test-fx-nsh.sh	AxlTestData.efi
test-fx-nsh.sh	tools/sleep.efi
test-fx-opaque.sh	*
test-fx-sdk.sh	@sdk rc=0"

out=$(python3 "$TI" --tree "$TMP/no-tree" --root "$R" --arch X64 2>&1); rc=$?
want "a tree with no registry is exit 2, named -- never an empty map" "$out rc=$rc" \
    "test-images: $TMP/no-tree/axl-images.txt: cannot read: No such file or directory rc=2"

# --- the real tree -----------------------------------------------------------
TREE="$PROJECT_DIR/build/x64-debug"
real=$(python3 "$TI" --tree "$TREE" --arch X64 test-console-mirror-https-qemu.sh test-sshd-remote-exit-qemu.sh test-pkg-outage-verdict.sh 2>&1); rc=$?
want "real tree: a test_add_efi with no builds= maps to its image" \
    "$(grep -c "^test-console-mirror-https-qemu.sh	AxlTestNet.efi$" <<< "$real") rc=$rc" "1 rc=0"
want "real tree: builds=sshd maps to the sshd image" \
    "$(grep -c "^test-sshd-remote-exit-qemu.sh	tools/sshd.efi$" <<< "$real")" "1"
want "real tree: a host-only test is checked and stages nothing" \
    "$(grep "^test-pkg-outage-verdict.sh	" <<< "$real")" "test-pkg-outage-verdict.sh	-"
out=$(python3 "$TI" --tree "$TREE" --arch X64 test-no-such-qemu.sh 2>&1); rc=$?
want "a named test that does not exist is exit 2" "$out rc=$rc" \
    "test-images: test-no-such-qemu.sh: no such test under $PROJECT_DIR/test/integration rc=2"

test_host_summary "test-images"
