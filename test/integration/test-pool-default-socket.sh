#!/bin/bash
# test-meta: arch=none needs=cmake,ctest,jq est=10 local-only=0 builds=ARCH=x64,build.ninja
# test-pool-default-socket.sh -- the pool socket every client in this tree
# defaults to has ONE definition, test/pool/poolclient/defaults.py
# (docs/AXL-Test-Phase2-Design.md §4.5.1), so the switch to another pool
# service is one line there.
#
# Every reader is asked, under a fake XDG_RUNTIME_DIR and then under the
# AXL_POOL_DEFAULT_SOCK override, and each must print the definition's own
# path: the definition's command line (which must not import the package),
# the client library's own --socket default (the registration's `code`
# query), axltest's pool_socket, the shell helper axl_pool_default_socket, run-integration.sh's
# --pool (AXL_IT_POOL=1, as its ctest run resolves it), and the CTest registration (the bash tests' AXL_IT_POOL=1 socket and
# the pytest tests' default). Then the census: no tracked file but the
# definition spells the default socket, with a control that plants one and
# must see it. Boots nothing.
#
# Usage: ./test/integration/test-pool-default-socket.sh

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -uo pipefail
unset CI

SCRIPT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"
POOL_DIR="$PROJECT_DIR/test/pool"
DEFS="$POOL_DIR/poolclient/defaults.py"
# The CMake CI and the release use (scripts/axl-cmake-pin.sh).
source "$PROJECT_DIR/scripts/axl-cmake-pin.sh"
axl_use_pinned_cmake || exit 1
export TEST_SKIP_RATCHET=1
# Run under a test preset, this inherits the preset's environment; clear
# every key any preset sets (lib/preset-env.sh), and the pool knobs a caller
# may have exported.
# shellcheck source=lib/preset-env.sh
source "$SCRIPT_DIR/lib/preset-env.sh"
preset_env_unset "$PROJECT_DIR" || exit 1
unset AXL_IT_POOL AXL_IT_POOL_DEFAULT AXL_IT_DIR AXL_POOL_DEFAULT_SOCK AXL_POOL_SOCKET AXL_PYTEST_POOL_SOCK

WORK="$(cd -P "$(mktemp -d -t axl-pdsock.XXXXXXXX)" && pwd)"
axl_trap_exit 'rm -rf "$WORK"'

# The x64 tree's registration, current: it is configure_file()d from
# cmake/AxlIntegrationTests.cmake.in, which a no-op build refreshes.
if ! "$PROJECT_DIR/scripts/axl-build.sh" ARCH=x64 build.ninja > "$WORK/cfg.log" 2>&1; then
    echo "  FAIL: the x64 tree could not be configured:"; sed 's/^/    /' "$WORK/cfg.log" | tail -n 20
    exit 1
fi

PASS=0
FAIL=0
check() {   # check NAME GOT WANT
    if [[ "$2" == "$3" ]]; then
        echo "  PASS: $1"; PASS=$((PASS + 1))
    else
        echo "  FAIL: $1"; echo "    got:  $2"; echo "    want: $3"; FAIL=$((FAIL + 1))
    fi
}

# The readers, each printing the socket it would use, in the caller's
# environment. Nothing listens on these paths, so nothing is asked of a pool.
r_cli()     { python3 -P "$DEFS" socket 2>&1; }
r_code()    {   # the client library's --socket default, as `code` names it
    (cd "$POOL_DIR" && python3 -m poolclient code 2>&1) | sed -n 's/^poolclient code: no pool service on \(.*\): \[Errno 2\].*/\1/p'
}
r_axltest() {   # axltest's pool_socket with no --axl-pool and no CTest pool
    (cd "$PROJECT_DIR/test/integration/py" && python3 -c '
import sys
sys.path[:0] = ["../../pool", "../lib", "."]
from axltest.plugin import pool_socket
class Config:
    def getoption(self, name: str) -> None:
        return None
print(pool_socket(Config()))' 2>&1)
}
r_shell()   { bash -c 'source "$1/scripts/axl-common.sh" && axl_pool_default_socket' _ "$PROJECT_DIR" 2>&1; }
r_runner()  {   # run-integration.sh --pool: the socket its ctest run leases from
    # It hands ctest AXL_IT_POOL=1 and the registration resolves the default
    # (docs/AXL-Test-Phase2-Design.md §4.2.1): its environment, read back
    # through the registration (the log directory is the --print-ctest
    # placeholder, not a path).
    local -a e=()
    mapfile -t e < <("$SCRIPT_DIR/run-integration.sh" --print-ctest --pool --only=test-pool-cli-knob.sh 2>&1 \
                     | sed -n 's/^ctest-env: //p' | grep -v '^AXL_IT_LOGDIR=')
    env "${e[@]}" ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 \
            -R '^integration\.test-pool-cli-knob$' 2>/dev/null \
        | jq -r '.tests[] | .properties[]? | select(.name == "ENVIRONMENT") | .value[]
                 | select(startswith("AXL_IT_POOL_SOCK=")) | ltrimstr("AXL_IT_POOL_SOCK=")'
}
# The CTest registration, read with -N: the bash tests' socket under
# AXL_IT_POOL=1 (AXL_IT_POOL_SOCK, told to every integration test), and a
# pytest test's with no AXL_IT_POOL (AXL_PYTEST_POOL_SOCK).
r_ctest_bash() {
    AXL_IT_POOL=1 ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 \
            -R '^integration\.test-pool-cli-knob$' 2>/dev/null \
        | jq -r '.tests[] | .properties[]? | select(.name == "ENVIRONMENT") | .value[]
                 | select(startswith("AXL_IT_POOL_SOCK=")) | ltrimstr("AXL_IT_POOL_SOCK=")'
}
r_ctest_py() {
    ctest --test-dir "$PROJECT_DIR/build/x64-debug" --show-only=json-v1 -R '^pytest\.' 2>/dev/null \
        | jq -r '[.tests[] | .properties[]? | select(.name == "ENVIRONMENT") | .value[]
                  | select(startswith("AXL_PYTEST_POOL_SOCK=")) | ltrimstr("AXL_PYTEST_POOL_SOCK=")]
                 | unique | join(",")'
}
READERS="cli code axltest shell runner ctest_bash ctest_py"

echo "=== the definition ==="
rel=$(cd "$POOL_DIR" && python3 -c 'from poolclient.defaults import DEFAULT_SOCKET_REL; print(DEFAULT_SOCKET_REL)' 2>&1)
check "DEFAULT_SOCKET_REL is a relative path to a .sock" \
    "$([[ "$rel" != /* && "$rel" == */*.sock ]] && echo ok || echo "[$rel]")" "ok"
check "...and it is axlvmpool's socket: the clients' pool since the P7 cutover" "$rel" "axlvmpool/pool"".sock"
check "its command line imports nothing of the package (python3 -P, stdlib only)" \
    "$(python3 -P -X importtime "$DEFS" socket 2>&1 >/dev/null | grep -c 'poolclient')" "0"
check "...and refuses anything but 'socket' (usage, exit 2)" \
    "$(python3 -P "$DEFS" frob >/dev/null 2>&1; echo $?)" "2"

for how in xdg override; do
    # The override wins over XDG_RUNTIME_DIR: a test points it at a socket
    # of its own instead of rebuilding the path.
    want="$WORK/xdg/$rel"; over=""
    [[ "$how" == override ]] && { want="$WORK/over/test.sock"; over="$want"; }
    echo "=== every reader, under $how ==="
    for r in $READERS; do
        got=$(export XDG_RUNTIME_DIR="$WORK/xdg"
              if [[ -n "$over" ]]; then export AXL_POOL_DEFAULT_SOCK="$over"; fi
              "r_$r")
        check "$how: $r prints the definition's socket" "$got" "$want"
    done
done

echo "=== no XDG_RUNTIME_DIR: /run/user/<uid> (a CI job's environment) ==="
check "the definition falls back to /run/user/<uid>" \
    "$(env -u XDG_RUNTIME_DIR python3 -P "$DEFS" socket 2>&1)" "/run/user/$(id -u)/$rel"
check "a RELATIVE override is refused (exit 2), not resolved against whichever cwd asks" \
    "$(AXL_POOL_DEFAULT_SOCK=rel/x.sock python3 -P "$DEFS" socket >/dev/null 2>&1; echo $?)" "2"

echo "=== a relative override: refused where the default is needed, and only there ==="
rel_err() {   # rel_err ARGS... -> exit, stdout, stderr of `poolclient ARGS` under a relative override
    (cd "$POOL_DIR" && AXL_POOL_DEFAULT_SOCK=rel/x.sock python3 -m poolclient "$@" > "$WORK/r.out" 2> "$WORK/r.err")
    echo "rc=$? $(head -c 200 "$WORK/r.out")|$(cat "$WORK/r.err")"
}
check "a query that needs the default: a clean usage error (2) naming the variable, no traceback" \
    "$(rel_err code)" "rc=2 |poolclient: AXL_POOL_DEFAULT_SOCK=rel/x.sock: not an absolute path"
check "a query given --socket does not need it: it runs" \
    "$(rel_err code --socket "$WORK/none.sock")" \
    "rc=1 |poolclient code: no pool service on $WORK/none.sock: [Errno 2] No such file or directory"
check "...nor does --help: exit 0, no traceback" \
    "$(rel_err --help | head -c 4) $(grep -c Traceback "$WORK/r.err")" "rc=0 0"

echo "=== the census: only the definition spells it ==="
# The literal, never written whole here (this file is in the census too).
LIT="axlvmpool/pool"".sock"
PYLIT='"axlvmpool" / "pool'".sock\""
# census ROOT -> every tracked file under ROOT, but the definition and prose
# (*.md), that spells the default.
census() {
    git -C "$1" ls-files -z -- ':!test/pool/poolclient/defaults.py' ':!*.md' \
        | (cd "$1" && xargs -0 grep -lF -e "$LIT" -e "$PYLIT" -- 2>/dev/null) | sort
}
check "no tracked file but the definition spells the default socket" "$(census "$PROJECT_DIR")" ""
# The control: a census that cannot see would pass the line above too.
C="$WORK/census"; mkdir -p "$C/test/pool/poolclient" "$C/scripts"
git -C "$C" init -q
printf 'x = "%s"\n' "$LIT" > "$C/test/pool/poolclient/defaults.py"
printf 's="$XDG_RUNTIME_DIR/%s"\n' "$LIT" > "$C/scripts/planted.sh"
printf 'p = Path(run) / %s\n' "$PYLIT" > "$C/scripts/planted.py"
printf 'clean\n' > "$C/scripts/clean.sh"
git -C "$C" add -A
check "control: a planted literal (both spellings) is found, the definition is not" \
    "$(census "$C" | paste -sd' ')" "scripts/planted.py scripts/planted.sh"

echo "pool-default-socket: $PASS passed, $FAIL failed"
(( FAIL == 0 && PASS > 0 ))
