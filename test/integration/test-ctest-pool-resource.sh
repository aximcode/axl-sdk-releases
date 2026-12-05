#!/bin/bash
# test-meta: arch=none needs=cmake,ctest,jq est=130 local-only=0 builds=build.ninja
# test-ctest-pool-resource.sh -- the registration's pool: guests as a CTest
# resource, and the resource spec asked of the run's pool
# (docs/AXL-Build-System-Design.md §10.7, docs/AXL-Test-Phase2-Design.md
# §4.5.4).
#
# Split from test-ctest-integration.sh, which reads the rest of the
# registration: these two sections WAIT -- on silent and dead stub services,
# up to the registration's own 15 s limit for a pool asked for -- and together
# took it past CI's per-test limit. Their bounds are the behaviour under
# test, so they moved rather than shrank.
#
# Reads build/x64-debug with `ctest -N` / --show-only (nothing real runs),
# against stub pool services (a bare listener, a stale socket, a stub axlvmpool
# project, a stub resource-spec service) and a stub directory (AXL_IT_DIR) of
# guest= tests run through ctest. Boots nothing.
#
# Usage: ./test/integration/test-ctest-pool-resource.sh

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -uo pipefail

# The tree's resource spec is written by EVERY ctest listing of it, and this
# test reads it back: in the shared build/x64-debug a concurrent listing
# (the rest of the suite, and it is most of them) replaced it mid-check. So it
# runs itself in a project of its own, as the harness self-tests do.
# shellcheck source=lib/private-tree.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib/private-tree.sh"
PRIVATE_PRESETS=(x64-debug)   # it reads no aa64 tree
private_reexec "$0" "$@"

# The client is the default `axlvmpool` on PATH -- from the stub-service
# cases on (below), the stub this test puts first there -- never a caller's
# AXL_POOL_CLI, which would take the calls elsewhere and the stubs would never
# be asked.
unset AXL_POOL_CLI

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"
# The CMake CI and the release use, run alone or under the suite
# (scripts/axl-cmake-pin.sh): a local pass must be the one CI would see.
source "$PROJECT_DIR/scripts/axl-cmake-pin.sh"
axl_use_pinned_cmake || exit 1

WORK="$(mktemp -d -t axl-ctest-pool.XXXXXXXX)"
# The stub services it starts (CTP_PIDS) die with it, on any exit.
CTP_PIDS=""
axl_trap_exit 'kill ${CTP_PIDS:-} 2>/dev/null; rm -rf "$WORK"'

# shellcheck source=lib/ctest-registration-lib.sh
source "$SCRIPT_DIR/lib/ctest-registration-lib.sh"
ctest_reg_configure x64

# The guest= test the registration's pool cases read (any one will do).
guest_t=$(first_guest_test)
if [[ -z "$guest_t" ]]; then
    echo "FAIL: no guest= test to read the pool registration on"; exit 1
fi

echo "=== pooled runs: the guests are a CTest resource ==="
# The tree binds a resource spec (CTEST_RESOURCE_SPEC_FILE), rewritten from
# `poolclient resource-spec` at ctest time, so a PLAIN ctest -- no
# --resource-spec-file -- still bounds the pool's guests (design §10.7).
spec="$PROJECT_DIR/build/x64-debug/axl-resource-spec.json"
ctest --test-dir "$PROJECT_DIR/build/x64-debug" -N >/dev/null 2>&1
check "the tree's resource spec names the standard x64 guests" \
    "$(jq -r '.local[0] | has("guest_standard_x64")' "$spec" 2>/dev/null)" "true"
gb=$(basename "$guest_t" .sh); gclass=$(test_meta_pool_class "$guest_t")
plain=$(ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 -R "^integration\.$gb\$" 2>/dev/null)
check "booted (no AXL_IT_POOL): a guest= test takes no guest resource" "$(rg "$plain" "integration.$gb")" ""
pooled=$(AXL_IT_POOL=/nonexistent/pool.sock ctest --test-dir "$PROJECT_DIR/build/x64-debug" \
            --show-only=json-v1 -R "^integration\.$gb\$" 2>/dev/null)
check "pooled (AXL_IT_POOL): it takes one slot of guest_${gclass}_x64" \
    "$(rg "$pooled" "integration.$gb" | grep -c "guest_${gclass}_x64")" "1"
penv=$(jq -r --arg n "integration.$gb" '.tests[] | select(.name == $n) | .properties[]
        | select(.name == "ENVIRONMENT") | .value[]' <<< "$pooled")
check "...is told the socket (AXL_ONE_POOL_SOCK)" \
    "$(grep -cx 'AXL_ONE_POOL_SOCK=/nonexistent/pool.sock' <<< "$penv")" "1"
pfix=$(jq -r --arg n "integration.$gb" '.tests[] | select(.name == $n) | .properties[]
        | select(.name == "FIXTURES_REQUIRED") | .value | join(";")' <<< "$pooled")
check "...and requires the pool check (integration.pool)" "$(grep -c 'integration.pool' <<< "$pfix")" "1"
check "a test with no guest= takes no guest resource even pooled" \
    "$(AXL_IT_POOL=/nonexistent/pool.sock props build/x64-debug integration.test-tar-qemu | grep -c '^RESOURCE_GROUPS=')" "0"
# The RUN's pool, told to every test (AXL_IT_POOL_SOCK): a test that leases
# for itself (test-observed-images.sh) must use the pool the run chose, not
# the user service's default socket -- in a run against another pool it
# leased from the wrong one, and in a booted run it leased at all. Set and
# EMPTY when the run is not pooled, so "not pooled" is distinguishable from
# "run outside ctest" (unset).
itsock() { sed -n 's/^ENVIRONMENT=//p' <<< "$1" | tr ';' '\n' | grep '^AXL_IT_POOL_SOCK=' | paste -sd' '; }
check "pooled: a guest=none test is told the run's socket (AXL_IT_POOL_SOCK)" \
    "$(itsock "$(AXL_IT_POOL=/nonexistent/pool.sock props build/x64-debug integration.test-tar-qemu)")" \
    "AXL_IT_POOL_SOCK=/nonexistent/pool.sock"
check "...and so is a guest= test, beside its AXL_ONE_POOL_SOCK" \
    "$(grep -cx 'AXL_IT_POOL_SOCK=/nonexistent/pool.sock' <<< "$penv")" "1"
check "booted (AXL_IT_POOL=0): it is told the run is not pooled -- set, and empty" \
    "$(itsock "$(AXL_IT_POOL=0 props build/x64-debug integration.test-tar-qemu)")" \
    "AXL_IT_POOL_SOCK="
# leases=: a guest=none test that leases guests itself
# (test-observed-images.sh: leases=standard,plain) is pooled like a guest=
# test -- one slot of each class it names (ctest's accounting covers its
# leases, which otherwise queue behind or take slots from scheduled tests),
# the pool check (a run promising a pool that is gone fails there, not as
# this test's SKIP), and the service's code identity (its skip-cache key is
# then the pool's, so a pass on one pool or none is never reused on another).
lt=integration.test-observed-images
lpooled=$(AXL_IT_POOL=/nonexistent/pool.sock props build/x64-debug "$lt")
# One group needing both (ctest's json: requirements of one group), so the
# test starts only when a slot of each is free.
lrg=$(AXL_IT_POOL=/nonexistent/pool.sock ctest --test-dir "$PROJECT_DIR/build/x64-debug" \
        --show-only=json-v1 -R "^$lt\$" 2>/dev/null \
      | jq -r '.tests[0].properties[] | select(.name == "RESOURCE_GROUPS")
               | .value | map(.requirements | map("\(.[".type"]):\(.slots)") | sort | join(",")) | join(" ")')
check "pooled: a leases= test takes one slot of each class it names, in one group" \
    "$lrg" "guest_plain_x64:1,guest_standard_x64:1"
check "...requires the pool check (integration.pool), keeping prep and the temp base" \
    "$(sed -n 's/^FIXTURES_REQUIRED=//p' <<< "$lpooled" | tr ';' '\n' | grep -cxE 'integration\.(pool|prep|tmp)' | tr -d ' ')" "3"
check "...and is told the service's code identity (AXL_POOL_CODE_ID, for its pooled cache key)" \
    "$(sed -n 's/^ENVIRONMENT=//p' <<< "$lpooled" | tr ';' '\n' | grep -c '^AXL_POOL_CODE_ID=')" "1"
# (Booted it still requires integration.pool there: the check that SAYS the
# pool is off, as every guest= test does -- below, for auto.)
check "booted: a leases= test takes no guest resource" \
    "$(AXL_IT_POOL=0 props build/x64-debug "$lt" | grep -c '^RESOURCE_GROUPS=')" "0"

# AXL_IT_POOL=auto -- THE DEFAULT for the plain and suite presets and the
# runner: every QEMU test that can run on a pooled guest does, when the user
# service is there (Mike, 2026-11-06: the pool exists to cut boots and wall
# time). The service's socket decides the registration: absent, nothing is
# pooled; present, guest= tests are, and the pool check runs in AUTO mode --
# an unhealthy service is SAID, and the tests boot, rather than failing them
# all as an explicit AXL_IT_POOL=1 / --pool rightly does.
# A socket that ACCEPTS is still not a service: the installed unit is
# socket-activated, so systemd keeps it listening while the service itself has
# failed. auto pools only when the service ANSWERS (axlvmpool status --json) and serves
# the arch -- the stub-service cases further down; a bare listener, a stale
# socket file and no socket all boot.
xr_none="$WORK/xdg-none"; mkdir -p "$xr_none"
xr_live="$WORK/xdg-live"; mkdir -p "$xr_live"
xr_stale="$WORK/xdg-stale"; mkdir -p "$xr_stale"
python3 -c 'import socket,sys,time; s=socket.socket(socket.AF_UNIX); s.bind(sys.argv[1]); s.listen(8); time.sleep(600)' \
    "$xr_live/pool.sock" & live_pid=$!; CTP_PIDS+=" $live_pid"
# ...and beside it the HTTP API socket the default client (axlvmpool) asks
# `status` of: accepting and silent too, so the client meets a service that
# does not answer -- not a missing file, which is the stale case.
python3 -c 'import socket,sys,time; s=socket.socket(socket.AF_UNIX); s.bind(sys.argv[1]); s.listen(8); time.sleep(600)' \
    "$xr_live/api.sock" & live_api_pid=$!; CTP_PIDS+=" $live_api_pid"
python3 -c 'import socket,sys; s=socket.socket(socket.AF_UNIX); s.bind(sys.argv[1])' "$xr_stale/pool.sock"
for _i in $(seq 1 50); do [[ -S "$xr_live/pool.sock" && -S "$xr_live/api.sock" ]] && break; sleep 0.05; done
auto_ls() {   # auto_ls XDG -> the show-only json for the guest= test and the pool check
    AXL_POOL_DEFAULT_SOCK="$1/pool.sock" AXL_IT_POOL=auto ctest --test-dir "$PROJECT_DIR/build/x64-debug" \
        --show-only=json-v1 -R "^integration\.($gb|pool)\$" 2>/dev/null
}
a0=$(auto_ls "$xr_none"); a1=$(auto_ls "$xr_live"); as=$(auto_ls "$xr_stale")
# AXL_IT_POOL=auto ASKED for by name (run-integration.sh hands it, and
# prints what the check says): a passing check SAYS everything boots. Only a
# preset's default (AXL_IT_POOL_DEFAULT) stays silent on a host with no
# service -- a bare ctest says nothing there.
check "auto asked for, no service socket: the guest= test boots (no guest resource), and a passing check SAYS so" \
    "$(rg "$a0" "integration.$gb")|$(jq -r '.tests[] | select(.name == "integration.pool") | .command | join(" ")' <<< "$a0" | grep -cE "echo 'pool: none \(no service at $xr_none/pool\.sock\) -- guest= tests boot'$")" "|1"
a0d=$(AXL_POOL_DEFAULT_SOCK="$xr_none/pool.sock" AXL_IT_POOL_DEFAULT=auto ctest --test-dir "$PROJECT_DIR/build/x64-debug" \
        --show-only=json-v1 -R "^integration\.($gb|pool)\$" 2>/dev/null)
check "...a preset's default auto there: boots, no pool check (said only on CI)" \
    "$(rg "$a0d" "integration.$gb")|$(jq -r '[.tests[].name] | index("integration.pool") // "none"' <<< "$a0d")" "|none"
check "auto, a STALE socket (nothing listening): boots (no slot), and a check SAYS why" \
    "$(rg "$as" "integration.$gb")|$(jq -r '.tests[] | select(.name == "integration.pool") | .command | join(" ")' <<< "$as" | grep -c "echo .pool: unavailable")" "|1"
says() { jq -r '.tests[] | select(.name == "integration.pool") | .command | join(" ")' <<< "$1" | grep -c "echo .pool: unavailable"; }
check "auto, a socket that ACCEPTS but no pool service answers: boots (no slot), and a check SAYS why" \
    "$(rg "$a1" "integration.$gb")|$(says "$a1")" "|1"
check "...and the why is the silence -- the client met a service that did not answer" \
    "$(jq -r '.tests[] | select(.name == "integration.pool") | .command | join(" ")' <<< "$a1" | grep -c "no pool service on $xr_live/api.sock: no answer within")" "1"
# ...and a leases= test requires that check too, so a run selecting only it
# still prints why nothing was pooled (its own SKIP says so only in its log).
al=$(AXL_POOL_DEFAULT_SOCK="$xr_live/pool.sock" AXL_IT_POOL=auto ctest --test-dir "$PROJECT_DIR/build/x64-debug" \
        --show-only=json-v1 -R '^integration\.test-observed-images$' 2>/dev/null)
check "...a leases= test there requires the check that says why, and takes no slot" \
    "$(rg "$al" integration.test-observed-images)|$(jq -r '.tests[0].properties[] | select(.name == "FIXTURES_REQUIRED") | .value[]' <<< "$al" | grep -cx integration.pool)" "|1"
# A caller's own AXL_IT_POOL outranks a preset's default: a preset's
# `environment` overrides the caller's, so the default is a SECOND variable
# (AXL_IT_POOL_DEFAULT) that the registration reads only when AXL_IT_POOL is
# empty -- an explicit socket stays explicit, in refuse mode.
ex=$( (cd "$PROJECT_DIR" && AXL_IT_POOL=/x/explicit.sock ctest --preset x64-suite --show-only=json-v1 -R "^integration\.($gb|pool)\$" 2>/dev/null) )
check "an explicit AXL_IT_POOL survives a preset: its socket, in refuse mode" \
    "$(jq -r --arg n "integration.$gb" '.tests[] | select(.name == $n) | .properties[] | select(.name == "ENVIRONMENT") | .value[]' <<< "$ex" | grep -cx 'AXL_ONE_POOL_SOCK=/x/explicit.sock') $(jq -r '.tests[] | select(.name == "integration.pool") | .command | join(" ")' <<< "$ex" | grep -c ' auto$')" "1 0"
# pool-check.sh itself: AUTO says why and lets the tests boot (exit 0); asked
# for explicitly, the same dead socket is a refusal (exit 2) -- the control.
pc() { "$SCRIPT_DIR/lib/pool-check.sh" "$xr_live/pool.sock" X64 "$PROJECT_DIR" "$@" 2>&1; echo "rc=$?"; }
check "pool-check AUTO on a dead service: exit 0, and says the guest= tests boot" \
    "$(pc "ctest AXL_IT_POOL=auto" auto | sed -n '$p;/^pool: /p' | sed 's/ (.*)//' | paste -sd'|')" \
    "pool: unavailable -- guest= tests boot|rc=0"
check "control: asked for explicitly, the same dead service is refused (exit 2)" \
    "$(pc "run-integration: --pool" | tail -1)" "rc=2"
# The presets: every run pools by default -- CI's and a release's too (Mike,
# 2026-11-07: the runners on this host use the pool like everything else).
# A runner with no service (a hosted one) boots, said; AXL_IT_POOL=0 opts out.
pe() { jq -r --arg n "$1" '.testPresets[] | select(.name == $n) | .environment.AXL_IT_POOL // "unset"' "$PROJECT_DIR/CMakePresets.json"; }
pd() { jq -r --arg n "$1" '.testPresets[] | select(.name == $n) | .environment.AXL_IT_POOL_DEFAULT // "unset"' "$PROJECT_DIR/CMakePresets.json"; }
check "the plain and suite presets pool by default (base's AXL_IT_POOL_DEFAULT=auto, inherited; no AXL_IT_POOL of their own)" \
    "$(pd base) $(pe base) $(for pr in x64-debug aa64-debug x64-suite aa64-suite; do jq -r --arg n "$pr" '.testPresets[] | select(.name == $n) | .environment.AXL_IT_POOL_DEFAULT // .environment.AXL_IT_POOL // "inherited"' "$PROJECT_DIR/CMakePresets.json"; done | sort -u)" \
    "auto unset inherited"
check "x64-ci and x64-integration pool by default too (AXL_IT_POOL_DEFAULT=auto; no AXL_IT_POOL, so a caller's opt-out stands)" \
    "$(pe x64-ci)|$(pd x64-ci)|$(pe x64-integration)|$(pd x64-integration)" "unset|auto|unset|auto"
check "...and with a LIVE service socket each registers the pool check" \
    "$(for pr in x64-ci x64-integration; do (cd "$PROJECT_DIR" && AXL_POOL_DEFAULT_SOCK="$xr_live/pool.sock" ctest --preset "$pr" --show-only=json-v1 2>/dev/null) \
        | jq '[.tests[] | select(.name == "integration.pool")] | length'; done | paste -sd' ')" "1 1"
check "...each with its OWN tree's agent build (AXL_IT_POOL_AGENT=tree): CI exercises the commit's agent" \
    "$(jq -r '.testPresets[] | select(.name == "x64-ci" or .name == "x64-integration") | .environment.AXL_IT_POOL_AGENT // "unset"' "$PROJECT_DIR/CMakePresets.json" | sort -u)" "tree"
xr_none="$WORK/xdg-none-ci"; mkdir -p "$xr_none"
hj=$( (cd "$PROJECT_DIR" && AXL_POOL_DEFAULT_SOCK="$xr_none/pool.sock" CI=true ctest --preset x64-ci --show-only=json-v1 2>/dev/null) )
# (A pytest test is the exception, by design: it has no booted fallback, so it
# keeps its slot and leases the user's socket -- and FAILS there, saying so.)
check "a hosted runner (CI set, no service socket): nothing pooled, and a passing check SAYS so" \
    "$(jq '[.tests[] | select(.name | startswith("pytest.") | not) | select([.properties[]? | select(.name == "RESOURCE_GROUPS")] | length > 0)] | length' <<< "$hj") $(jq -r '.tests[] | select(.name == "integration.pool") | .command | join(" ")' <<< "$hj" | grep -cE "echo 'pool: none \(no service at $xr_none/pool\.sock\) -- guest= tests boot'$")" \
    "0 1"
rmdir "$xr_none"
check "...which AXL_IT_POOL=0 turns off (booted, said by a passing check)" \
    "$( (cd "$PROJECT_DIR" && AXL_POOL_DEFAULT_SOCK="$xr_live/pool.sock" AXL_IT_POOL=0 ctest --preset x64-ci --show-only=json-v1 2>/dev/null) \
        | jq -r '.tests[] | select(.name == "integration.pool") | .command | join(" ")' | grep -c 'pool: off (AXL_IT_POOL=0)')" "1"
check "control: x64-suite beside the same live socket does" \
    "$( (cd "$PROJECT_DIR" && AXL_POOL_DEFAULT_SOCK="$xr_live/pool.sock" ctest --preset x64-suite --show-only=json-v1 2>/dev/null) | jq '[.tests[] | select(.name == "integration.pool")] | length')" "1"
kill "$live_pid" 2>/dev/null; wait "$live_pid" 2>/dev/null

# A guest class this run's pool does not serve -- no resource in its spec (a
# class the service's classes lack) -- is registered BOOTED: no
# slot it could never get (ctest's "Insufficient resources" left it Not Run),
# and the run says so, naming the test and its class
# (integration.pool-unserved); a class in NEITHER classes file fails the lint
# instead (test-discover-selftest.sh). A real class runs -- its pool misses
# (no service at that socket) and run-one.sh boots it. -FS skips the pool
# check, which would (rightly) refuse the dead socket.
P="$WORK/pstubs"; mkdir -p "$P/lib"
cp "$SCRIPT_DIR"/lib/discover.sh "$SCRIPT_DIR"/lib/test-cache.sh "$P/lib/"
mkg() {   # mkg NAME CLASS
    printf '#!/bin/bash\n# test-meta: arch=both needs= est=1 local-only=0 guest=%s\necho "stub %s"\nexit 0\n' "$2" "$1" \
        > "$P/test-$1.sh"
    chmod +x "$P/test-$1.sh"
}
mkg ctpool-real "$gclass"; mkg ctpool-ghost ctghostclass
pout=$(AXL_IT_DIR="$P" AXL_IT_CACHE=0 AXL_IT_POOL=/nonexistent/pool.sock \
       ctest --test-dir "$PROJECT_DIR/build/x64-debug" -R '^integration\.test-ctpool-' -FS integration.pool 2>&1)
presults=$(grep -E '^ *[0-9]+/[0-9]+ Test +#[0-9]+: ' <<< "$pout")
check "plain ctest: a guest class the pool does not serve runs BOOTED, and passes" \
    "$(grep -E 'integration\.test-ctpool-ghost ' <<< "$presults" | grep -c 'Passed')" "1"
ghj=$(AXL_IT_DIR="$P" AXL_IT_CACHE=0 AXL_IT_POOL=/nonexistent/pool.sock \
      ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 \
      -R '^integration\.(test-ctpool-ghost|pool-unserved)$' 2>/dev/null)
check "...registered with no slot, requiring the fixture that says it" \
    "$(jq -r '.tests[] | select(.name == "integration.test-ctpool-ghost") | [(.properties[] | select(.name == "RESOURCE_GROUPS") | "slot")] | length' <<< "$ghj") $(jq -r '.tests[] | select(.name == "integration.test-ctpool-ghost") | .properties[] | select(.name == "FIXTURES_REQUIRED") | .value | join(";")' <<< "$ghj")" \
    "0 integration.pool;integration.pool-unserved;integration.prep;integration.tmp"
check "...which names the test and its class, exactly" \
    "$(jq -r '.tests[] | select(.name == "integration.pool-unserved") | .command | join(" ")' <<< "$ghj")" \
    "/usr/bin/bash -c echo 'pool: classes this pool does not serve, so booted: test-ctpool-ghost (ctghostclass)'"
check "a real class gets its slot, misses the dead pool, and passes booted" \
    "$(grep -E 'integration\.test-ctpool-real ' <<< "$presults" | grep -c 'Passed')" "1"
# THE AUTO DECISION ASKS THE SERVICE, through a stub project whose axlvmpool
# answers as told (FAKE_POOL): healthy -> pooled, its check in AUTO mode;
# down, or no agent for the arch -> booted (no slot, no pool check).
sp="$WORK/stubproj"; mkdir -p "$sp/test/pool/poolclient"
: > "$sp/test/pool/poolclient/__init__.py"
printf '%s\n' \
    '"""Stub axlvmpool for test-ctest-pool-resource.sh: FAKE_POOL = ok | down | noarch."""' \
    'import json' \
    'import os' \
    'import sys' \
    'mode = os.environ.get("FAKE_POOL", "ok")' \
    'if sys.argv[1] == "status":' \
    '    if mode == "down":' \
    '        print("axlpool: no pool service: refused", file=sys.stderr)' \
    '        sys.exit(1)' \
    '    # noarch: firmware for both arches, an agent for AARCH64 alone. The' \
    '    # record as `status --json` prints it (lib/pool-check.sh reads it).' \
    '    agents = ["AARCH64"] if mode == "noarch" else ["AARCH64", "X64"]' \
    '    if "--json" in sys.argv:' \
    '        img = {"path": "/a/agent.efi", "sha256": "0" * 64}' \
    '        fw = {"code": "/fw/code.fd", "vars": "/fw/vars.fd", "chosen_by": "/fw/d.json",' \
    '              "passed_over": [], "provenance": None}' \
    '        print(json.dumps({"agents": {a: img for a in agents}, "cgroups": None, "code": "c0de",' \
    '                          "config": None, "draining": False,' \
    '                          "firmware": {"AARCH64": fw, "X64": fw}, "instance": "stub",' \
    '                          "known_bad": [], "resident": {}, "root": "/r", "tree": "/t"}))' \
    '        sys.exit(0)' \
    '    print("axlpool: service stub, agents: " + " ".join(agents)' \
    '          + "; firmware: AARCH64 /fw/code.fd (/fw/d.json), X64 /fw/code.fd (/fw/d.json)")' \
    '    sys.exit(0)' \
    'if sys.argv[1] == "class-keys":' \
    '    if os.environ.get("FAKE_ARGV"):' \
    '        open(os.environ["FAKE_ARGV"], "w").write(" ".join(sys.argv[1:]) + "\n")' \
    '    k = os.environ.get("FAKE_KEYS", "")' \
    '    if k == "ok":' \
    '        print("plain " + "a" * 64); print("standard " + "b" * 64); sys.exit(0)' \
    '    if k == "bad":' \
    '        print("plain " + "a" * 64); print("standard notakey"); sys.exit(0)' \
    '    if k == "refused":' \
    '        print("axlpool class-keys: refused: bad-tree: x", file=sys.stderr); sys.exit(1)' \
    '    sys.exit(0)' \
    'if sys.argv[1] == "code":' \
    '    if os.environ.get("FAKE_CODE"):' \
    '        print(os.environ["FAKE_CODE"])' \
    '        sys.exit(0)' \
    '    sys.exit(3)' \
    'sys.exit(2)' > "$sp/test/pool/poolclient/__main__.py"
# The same stub as the DEFAULT CLI (axlvmpool on PATH, the harness's client
# since the P7 cutover): the pool check's `status` and the pool-keys
# fixture's `class-keys` go through it; the registration's `code` query still
# runs the module above.
mkdir -p "$WORK/ctpbin"
{ printf '#!%s\n' "$(command -v python3)"; cat "$sp/test/pool/poolclient/__main__.py"; } > "$WORK/ctpbin/axlvmpool"
chmod +x "$WORK/ctpbin/axlvmpool"
export PATH="$WORK/ctpbin:$PATH"
sa() {   # sa FAKE_POOL [VAR=VALUE...] -> listing of the stub guest test and the pool check
    local m="$1"; shift
    env FAKE_POOL="$m" AXL_POOL_DEFAULT_SOCK="$xr_live/pool.sock" AXL_IT_DIR="$P" RUN_PROJECT_DIR="$sp" AXL_IT_CACHE=0 "$@" \
        ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 -R '^integration\.(test-ctpool-real|pool)$' 2>/dev/null
}
rm -f "$xr_live/pool.sock"   # the earlier listener's, now stale
# It ACCEPTS every connection and never answers, holding each open: a
# listener that accepted nothing filled its backlog with the registrations'
# resource-spec queries (8, then 128 only moved the cliff), and the next query
# read EAGAIN, as a refused spec.
python3 -c '
import socket, sys, threading, time
s = socket.socket(socket.AF_UNIX); s.bind(sys.argv[1]); s.listen(8)
held = []
def hold():
    while True:
        held.append(s.accept()[0])
threading.Thread(target=hold, daemon=True).start()
time.sleep(600)' \
    "$xr_live/pool.sock" & live_pid=$!; CTP_PIDS+=" $live_pid"
for _i in $(seq 1 50); do [[ -S "$xr_live/pool.sock" ]] && break; sleep 0.05; done
h=$(sa ok AXL_IT_POOL=auto)
check "auto, the service answers for the arch: pooled -- a slot, and its pool check in AUTO mode" \
    "$(rg "$h" integration.test-ctpool-real | grep -c "guest_${gclass}_x64") $(jq -r '.tests[] | select(.name == "integration.pool") | .command | join(" ")' <<< "$h" | grep -c ' auto$')" "1 1"
# The service's CODE identity, asked once at registration: every pooled
# guest= test is told it (its skip-cache key holds it; its lease is held to
# it), and told it EMPTY when the service gives none -- set, so a stray
# AXL_POOL_CODE_ID in the caller's environment cannot stand in for it.
cenv() { jq -r '.tests[] | select(.name == "integration.test-ctpool-real") | .properties[]
          | select(.name == "ENVIRONMENT") | .value[]' <<< "$1" | grep '^AXL_POOL_CODE_ID=' | paste -sd'|'; }
check "a pooled guest= test is told the service's code identity (AXL_POOL_CODE_ID, asked once)" \
    "$(cenv "$(sa ok AXL_IT_POOL=auto FAKE_CODE=c0de42)")" "AXL_POOL_CODE_ID=c0de42"
check "...EMPTY when the service reports none, whatever the caller's environment says" \
    "$(cenv "$(sa ok AXL_IT_POOL=auto AXL_POOL_CODE_ID=feed)")" "AXL_POOL_CODE_ID="
check "...and EMPTY when its answer is not an identity (only hex is)" \
    "$(cenv "$(sa ok AXL_IT_POOL=auto FAKE_CODE='not an id')")" "AXL_POOL_CODE_ID="
# The MACHINE each class is (lib/pool-keys.sh, the integration.pool-keys
# fixture): asked once per run AFTER the prep's build -- the prep rebuilds the
# agent a class key covers -- into a file in the run's scratch; every pooled
# guest= test is told that FILE, whatever the caller's environment says.
kenv() { jq -r '.tests[] | select(.name == "integration.test-ctpool-real") | .properties[]
          | select(.name == "ENVIRONMENT") | .value[]' <<< "$1" | grep '^AXL_POOL_CLASS_KEYS=' | paste -sd'|'; }
kfix() { jq -r --arg t "$2" '.tests[] | select(.name == $t) | .properties[]
          | select(.name == "FIXTURES_REQUIRED") | .value | join(";")' <<< "$1"; }
klist=$(env FAKE_POOL=ok AXL_POOL_DEFAULT_SOCK="$xr_live/pool.sock" AXL_IT_DIR="$P" RUN_PROJECT_DIR="$sp" \
            AXL_IT_CACHE=0 AXL_IT_POOL=auto AXL_POOL_CLASS_KEYS=/stray \
            ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 \
            -R '^integration\.(test-ctpool-real|pool-keys)$' 2>/dev/null)
check "a pooled guest= test is told the run's class-keys FILE, in the run's scratch, not the caller's" \
    "$(kenv "$klist" | grep -cE '^AXL_POOL_CLASS_KEYS=/tmp/axl-[0-9a-f]{6}/pool-class-keys$')" "1"
check "...and requires the fixture that writes it" \
    "$(kfix "$klist" integration.test-ctpool-real | tr ';' '\n' | grep -cx 'integration.pool-keys')" "1"
check "...which runs AFTER the prep's build, and after the pool check (ctest lists them sorted)" \
    "$(kfix "$klist" integration.pool-keys)" "integration.pool;integration.prep;integration.tmp"
pk() {   # pk FAKE_KEYS [VAR=VALUE...] -> what pool-keys.sh printed, then its exit and the file
    local m="$1"; shift
    local o; o=$(env "$@" FAKE_KEYS="$m" bash "$PROJECT_DIR/test/integration/lib/pool-keys.sh" \
        "$xr_live/pool.sock" X64 "$sp" "$WORK/pk.out" 2>&1)
    printf '%s\nrc=%s\n%s' "$o" "$?" "$(cat "$WORK/pk.out" 2>/dev/null || echo NO-FILE)"
}
A64=$(printf 'a%.0s' $(seq 64)); B64=$(printf 'b%.0s' $(seq 64))
check "pool-keys.sh: an answer is written, \`class key\` lines, and counted" "$(pk ok)" \
"pool: class keys for X64: 2 class(es)
rc=0
plain $A64
standard $B64"
check "pool-keys.sh: a refusal is SAID, names its words, and leaves no file -- not even the last one" \
    "$(: > "$WORK/pk.out"; pk refused)" \
"pool: no class keys (X64, exit 1: axlpool class-keys: refused: bad-tree: x) -- pooled tests are not cached this run
rc=0
NO-FILE"
check "pool-keys.sh: a line that is not \`class key\` is no answer, not one class fewer" "$(pk bad)" \
"pool: no class keys (X64: an answer that is not \`class key\` lines) -- pooled tests are not cached this run
rc=0
NO-FILE"
check "pool-keys.sh: no class keyed for the arch is said too" "$(pk empty)" \
"pool: no class keys (X64: the service keys no class for it) -- pooled tests are not cached this run
rc=0
NO-FILE"
check "pool-keys.sh: an answer it cannot WRITE is no answer -- never 'answered' over a missing scratch" \
    "$(FAKE_KEYS=ok bash "$PROJECT_DIR/test/integration/lib/pool-keys.sh" "$xr_live/pool.sock" X64 "$sp" \
        "$WORK/no-such-dir/pk.out" 2>&1)" \
    "pool: no class keys (X64: cannot write $WORK/no-such-dir/pk.out) -- pooled tests are not cached this run"
pk ok FAKE_ARGV="$WORK/pk.argv" > /dev/null
check "pool-keys.sh asks for this tree and arch, with the service's agent by default" \
    "$(cat "$WORK/pk.argv")" "class-keys --socket $xr_live/pool.sock --tree $sp --arch X64 --agent service --wait 300"
pk ok FAKE_ARGV="$WORK/pk.argv" AXL_IT_POOL_AGENT=tree > /dev/null
check "...and the tree's when the leases run the tree's (AXL_IT_POOL_AGENT=tree)" \
    "$(cat "$WORK/pk.argv")" "class-keys --socket $xr_live/pool.sock --tree $sp --arch X64 --agent tree --wait 300"
# ...and every pytest GUEST test too (docs/AXL-Test-Phase2-Design.md §4.4,
# S10): asked once, for the socket the test leases from -- the run's pool,
# or the user's service when the run is not pooled (a pytest test has no
# booted fallback) -- EXACTLY once in its environment, EMPTY when there is no
# answer or the pool is off, so a stray variable cannot stand in.
pyc() {   # pyc NAME-REGEX [VAR=VALUE...] -> the test's AXL_POOL_CODE_ID entries, |-joined
    local re="$1"; shift
    # "$@" first: env takes its -u options before any assignment.
    env "$@" FAKE_POOL=ok AXL_POOL_DEFAULT_SOCK="$xr_live/pool.sock" AXL_IT_DIR="$P" RUN_PROJECT_DIR="$sp" \
        AXL_IT_CACHE=0 AXL_PYTEST_DIR="$PROJECT_DIR/test" \
        ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 -R "$re" 2>/dev/null \
        | jq -r '.tests[] | .properties[] | select(.name == "ENVIRONMENT") | .value[]' \
        | grep '^AXL_POOL_CODE_ID=' | paste -sd'|'
}
PYG='^pytest\.tools/test_tools\.py::test_tool\[grep_match\]$'
check "a pooled pytest guest test is told the service's code, once" \
    "$(pyc "$PYG" AXL_IT_POOL=auto FAKE_CODE=c0de42)" "AXL_POOL_CODE_ID=c0de42"
check "...set EMPTY when the service reports none (so the registration, not a caller's stray value, decides)" \
    "$(pyc "$PYG" AXL_IT_POOL=auto AXL_POOL_CODE_ID=feed)" "AXL_POOL_CODE_ID="
check "...asked of the user's service when the run is not pooled (no AXL_IT_POOL)" \
    "$(pyc "$PYG" -u AXL_IT_POOL -u AXL_IT_POOL_DEFAULT FAKE_CODE=c0ffee)" "AXL_POOL_CODE_ID=c0ffee"
check "...EMPTY when the pool is turned off" \
    "$(pyc "$PYG" AXL_IT_POOL=off FAKE_CODE=c0de42 AXL_POOL_CODE_ID=feed)" "AXL_POOL_CODE_ID="
check "...and the bundle too" \
    "$(pyc '^pytest\.tools/test_tools\.py$' AXL_IT_POOL=auto FAKE_CODE=c0de42)" "AXL_POOL_CODE_ID=c0de42"
check "pytest.prep, no test that leases, is told no code (the control)" \
    "$(pyc '^pytest\.prep$' AXL_IT_POOL=auto FAKE_CODE=c0de42)" ""
for m in down noarch; do
    b=$(sa "$m" AXL_IT_POOL=auto)
    check "auto, the service $m: booted -- no slot -- and a check that the guest= test requires SAYS why" \
        "$(rg "$b" integration.test-ctpool-real)|$(says "$b")|$(jq -r '.tests[] | select(.name == "integration.test-ctpool-real") | .properties[] | select(.name == "FIXTURES_REQUIRED") | .value | join(";")' <<< "$b" | grep -c 'integration.pool')" "|1|1"
done
d=$(sa ok AXL_IT_POOL_DEFAULT=auto)
check "AXL_IT_POOL_DEFAULT=auto with no AXL_IT_POOL is auto" "$(rg "$d" integration.test-ctpool-real | grep -c "guest_${gclass}_x64")" "1"
d=$(sa ok AXL_IT_POOL_DEFAULT=auto AXL_IT_POOL=)
check "control: an EMPTY AXL_IT_POOL defers to the default too (presets blank it to say nothing)" \
    "$(rg "$d" integration.test-ctpool-real | grep -c "guest_${gclass}_x64")" "1"
kill "$live_pid" 2>/dev/null; wait "$live_pid" 2>/dev/null
check "...and the pool's miss was recorded beside its log" \
    "$(ls "$PROJECT_DIR/build/x64-debug/integration-logs-stub/" 2>/dev/null | grep -c '^test-ctpool-real.sh.pool-miss.log$')" "1"

echo "=== the resource spec asks the run's pool first (poolclient resource-spec --socket) ==="
# The spec step passes the socket the run's tests lease from -- AXL_IT_POOL's
# socket, else the default one -- so a service's own classes bound the
# guests (docs/AXL-Test-Phase2-Design.md §4.5.4). A stub service answering a
# spec no classes.toml has shows which socket was asked.
rsd="$WORK/rsd"; mkdir -p "$rsd"
python3 -c '
import json, socket, sys
spec = {"version": {"major": 1, "minor": 0}, "local": [{"guest_stubonly_x64": [{"id": "0", "slots": 7}]}]}
srv = socket.socket(socket.AF_UNIX); srv.bind(sys.argv[1]); srv.listen(8)
while True:
    c, _ = srv.accept()
    with c:
        f = c.makefile("rwb")
        for raw in f:
            q = json.loads(raw)
            r = {"ok": True, "instance": "stub", "agents": {}} if q["op"] == "hello" else {"ok": True, "spec": spec}
            f.write(json.dumps({**r, "id": q["id"]}).encode() + b"\n"); f.flush()
' "$rsd/p.sock" & rs_pid=$!; CTP_PIDS+=" $rs_pid"
for _i in $(seq 1 100); do [[ -S "$rsd/p.sock" ]] && break; sleep 0.05; done
rspec() {   # rspec [VAR=VALUE...] -> the stub class's slots in the spec the listing wrote
    env "$@" ctest --test-dir "$PROJECT_DIR/build/x64-debug" -N -R '^gate\.check-ascii$' > /dev/null 2>&1
    jq -r '.local[0].guest_stubonly_x64[0].slots // "absent"' "$PROJECT_DIR/build/x64-debug/axl-resource-spec.json"
}
check "AXL_IT_POOL=SOCK: the spec is the service's on that socket" \
    "$(rspec AXL_IT_POOL="$rsd/p.sock")" "7"
check "no AXL_IT_POOL: the default socket's service is asked" \
    "$(rspec -u AXL_IT_POOL -u AXL_IT_POOL_DEFAULT AXL_POOL_DEFAULT_SOCK="$rsd/p.sock")" "7"
check "AXL_IT_POOL=1: the default socket's service is asked" \
    "$(rspec AXL_IT_POOL=1 AXL_POOL_DEFAULT_SOCK="$rsd/p.sock")" "7"
check "control: no service there, the classes' own spec (no such class)" \
    "$(rspec AXL_IT_POOL=1 AXL_POOL_DEFAULT_SOCK="$rsd/none.sock")" "absent"
check "AXL_IT_POOL=auto: the default socket's service is asked" \
    "$(rspec AXL_IT_POOL=auto AXL_POOL_DEFAULT_SOCK="$rsd/p.sock")" "7"
# OFF asks nothing: no socket-activated start of an idle-exited service, no
# wait on a silent one, no refusal emptying the spec of a run that boots.
for off in 0 off; do
    check "AXL_IT_POOL=$off: no service is asked (the classes' own spec)" \
        "$(rspec AXL_IT_POOL="$off" AXL_POOL_DEFAULT_SOCK="$rsd/p.sock")" "absent"
done
# A service that accepts and does not answer: in auto the classes' spec
# stands (said), but a pool ASKED for (1, or a socket) does not quietly lose
# the service's classes -- no spec, so its pool check fails, saying why.
python3 -c 'import socket,sys,time; s=socket.socket(socket.AF_UNIX); s.bind(sys.argv[1]); s.listen(8); time.sleep(600)' \
    "$rsd/mute.sock" & rs_mute=$!; CTP_PIDS+=" $rs_mute"
for _i in $(seq 1 100); do [[ -S "$rsd/mute.sock" ]] && break; sleep 0.05; done
ntypes() { env "$@" ctest --test-dir "$PROJECT_DIR/build/x64-debug" -N -R '^gate\.check-ascii$' > /dev/null 2>&1
           jq -r '.local[0] | length' "$PROJECT_DIR/build/x64-debug/axl-resource-spec.json"; }
check "auto beside a silent service: the classes' spec (not empty)" \
    "$(( $(ntypes AXL_IT_POOL=auto AXL_POOL_DEFAULT_SOCK="$rsd/mute.sock") > 0 ))" "1"
# (One read of the registration: asked, the limit is 15 s, and this waits it.)
mpool=$(AXL_IT_POOL="$rsd/mute.sock" ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 \
            -R '^integration\.(pool|pool-unserved|test-sum-qemu)$' 2>/dev/null)
check "AXL_IT_POOL=SOCK beside a silent service: NO spec (refused, not a quiet fallback)" \
    "$(jq -r '.local[0] | length' "$PROJECT_DIR/build/x64-debug/axl-resource-spec.json")" "0"
check "...and its pool check fails, naming the silence and the asked limit" \
    "$(jq -r '.tests[] | select(.name == "integration.pool") | .command | join(" ")' <<< "$mpool" | grep -c 'did not answer within 15 s')" "1"
# ...and NO spec is not "every class unserved": a guest= test still requires
# the failing pool check -- the run stops there, loudly -- and none is
# re-registered booted (no integration.pool-unserved).
check "...and a guest= test still requires that pool check; nothing is booted as unserved" \
    "$(jq -r '.tests[] | select(.name == "integration.test-sum-qemu") | .properties[] | select(.name == "FIXTURES_REQUIRED") | .value | index("integration.pool") != null' <<< "$mpool") $(jq '[.tests[] | select(.name == "integration.pool-unserved")] | length' <<< "$mpool")" \
    "true 0"
kill "$rs_mute" 2>/dev/null; wait "$rs_mute" 2>/dev/null
# No default socket at all (defaults.py refuses a relative override): the run
# must not go on guessing one. The spec is still written -- else ctest runs
# nothing, this explanation included -- and the one registered test FAILS,
# saying why.
bad=$(AXL_POOL_DEFAULT_SOCK=rel/x.sock ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 2>/dev/null)
check "a default socket defaults.py refuses: of this registration's tests, only integration.bad-pool-default" \
    "$(jq -r '[.tests[].name | select(test("^(integration|unit|unit-mp|pytest)\\."))] | join(" ")' <<< "$bad")" \
    "integration.bad-pool-default"
check "...the spec is the classes' own, not empty" \
    "$(( $(jq -r '.local[0] | length' "$PROJECT_DIR/build/x64-debug/axl-resource-spec.json") > 0 ))" "1"
bout=$(AXL_POOL_DEFAULT_SOCK=rel/x.sock ctest --test-dir "$PROJECT_DIR/build/x64-debug" -R '^integration\.bad-pool-default$' --output-on-failure 2>&1); brc=$?
check "...and it FAILS, saying defaults.py refused the override" \
    "$((brc != 0)) $(grep -c '^the default pool socket: defaults.py failed (2): defaults.py: AXL_POOL_DEFAULT_SOCK=rel/x.sock: not an absolute path$' <<< "$bout")" "1 1"
kill "$rs_pid" 2>/dev/null; wait "$rs_pid" 2>/dev/null; rm -rf "$rsd"
rspec > /dev/null   # the tree's spec back to this host's own

echo "ctest-pool-resource: $PASS passed, $FAIL failed"
(( FAIL == 0 && PASS > 0 ))
