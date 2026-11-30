#!/bin/bash
# ctest-registration-lib.sh -- what the tests of the integration registration
# (cmake/AxlIntegrationTests.cmake.in, lib/discover.sh --emit-ctest) share:
# test-ctest-integration.sh and test-ctest-pool-resource.sh. Split in two so
# neither outgrows CI's per-test limit; this is the preamble both need.
#
# The caller sets SCRIPT_DIR and PROJECT_DIR, calls axl_use_pinned_cmake
# itself (test-pinned-cmake.sh wants that call in every entry point that runs
# ctest, and lists this lib among the sourced ones its callers pin), makes WORK (its own mktemp dir, removed by its own EXIT trap), and
# then sources this:
#
#   source "$SCRIPT_DIR/lib/ctest-registration-lib.sh"   # check, props, rg, ...
#   ctest_reg_configure x64 aa64                          # the trees it reads
#
# Defines PASS/FAIL and check, ctest_reg_configure, props, rg and
# first_guest_test; leaves the
# summary line to the caller.

# Hermetic against the runner it runs on: CI (set by GitHub Actions) makes
# a registration with no pool service SAY so, which the developer-host cases
# pin as silent; the one case that wants it sets CI itself.
unset CI
export TEST_SKIP_RATCHET=1
# shellcheck source=lib/discover.sh
source "$SCRIPT_DIR/lib/discover.sh"

# The registration's knobs, unset: a caller's (CI exports AXL_IT_TIMEOUT)
# would change what these tests read.
unset AXL_IT_DIR AXL_SHELL_LAUNCHER AXL_POOL_DEFAULT_SOCK
# Run under a test preset (CI: ctest --preset x64-ci), this inherits the
# preset's environment; clear every key any preset sets (lib/preset-env.sh).
# shellcheck source=lib/preset-env.sh
source "$SCRIPT_DIR/lib/preset-env.sh"
preset_env_unset "$PROJECT_DIR" || exit 1

PASS=0
FAIL=0
check() {   # check NAME GOT WANT
    if [[ "$2" == "$3" ]]; then
        echo "  PASS: $1"; PASS=$((PASS + 1))
    else
        echo "  FAIL: $1"; echo "    got:  $2"; echo "    want: $3"; FAIL=$((FAIL + 1))
    fi
}

# ctest_reg_configure ARCH... -- bring build/<ARCH>-debug up to date, or exit.
# The trees must be configured from THIS source: the registration is a
# configure-time TEST_INCLUDE_FILES entry. Brought up to date, not rebuilt:
# the `build.ninja` goal configures a tree that has none and re-runs CMake
# only when an input of the configure changed -- and through axl-build.sh,
# under its per-tree build lock. These are the SHARED trees the rest of the
# suite is building in at this moment: an unconditional `cmake --preset`
# here re-ran CMake under a dozen concurrent builds, and once made every
# wrapped image stale mid-run (CI, 2026-11-09; test-cmake-reconfigure-noop.sh,
# test-axl-build-lock.sh). These tests read the registration and run stubs,
# never an image. `build.ninja` is the tree's own regeneration edge.
ctest_reg_configure() {
    local a
    for a in "$@"; do
        if ! "$PROJECT_DIR/scripts/axl-build.sh" ARCH="$a" build.ninja >"$WORK/cfg-$a.log" 2>&1; then
            echo "FAIL: could not configure build/$a-debug"; tail -5 "$WORK/cfg-$a.log"; exit 1
        fi
    done
}

props() {   # props TREE NAME -> "KEY=VALUE" lines for that test (lists ;-joined)
    ctest --test-dir "$PROJECT_DIR/$1" --show-only=json-v1 -R "^$2\$" 2>/dev/null \
        | jq -r --arg n "$2" '.tests[] | select(.name == $n)
            | (.properties[] | "\(.name)=\(.value | if type == "array" then join(";") else tostring end)"),
              "COMMAND=\(.command | join(" "))"'
}
rg() {   # rg JSON NAME -> that test's RESOURCE_GROUPS, as json (empty: none)
    jq -r --arg n "$2" '.tests[] | select(.name == $n) | .properties[]
        | select(.name == "RESOURCE_GROUPS") | .value | tostring' <<< "$1"
}
first_guest_test() {   # -> the first test script with a guest= class that the x64 tree registers
    local f
    for f in "$SCRIPT_DIR"/test-*.sh; do
        discover_is_test_name "$(basename "$f")" || continue
        if [[ -n "$(test_meta_pool_class "$f")" && "$(test_meta_field "$f" arch)" != aa64 ]]; then
            echo "$f"; return 0
        fi
    done
}
