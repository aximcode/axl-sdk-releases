# shellcheck shell=bash
# qmp-lib.sh -- one QMP command from a shell test, through `axlvmpool qmp`
# (or AXL_POOL_CLI's): the pool CLI's deadline-guarded QMP session. It replaces hand-rolled
# `{ qmp_capabilities; command; } | socat` pipelines, which had no deadline
# and no way to tell a refused command from no QEMU at all. Never run on its
# own; sourced.

_QMP_LIB_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
# axl_pool_cli: the pool's command line, AXL_POOL_CLI honoured.
# shellcheck source=../../../scripts/axl-common.sh
source "$_QMP_LIB_ROOT/scripts/axl-common.sh" || return 1

# axl_qmp [--timeout S] SOCK COMMAND [ARGS-JSON] -- the command's return on
# stdout (JSON); exit 0, 1 when QEMU refused it (its error said), 3 when no
# QEMU answered (no socket, past the deadline). Run from test/pool, as every
# other call of the command line: give SOCK as an absolute path.
axl_qmp() {
    axl_pool_cli -C "$_QMP_LIB_ROOT" qmp "$@"
}

# axl_qmp_available -- whether axl_qmp can run here: the pool CLI itself
# starts (`qmp --help`; no axlvmpool on PATH is the no-client miss, so no) --
# a probe weaker than the call let link-down tests run with no link down.
axl_qmp_available() {
    axl_qmp --help >/dev/null 2>&1
}
