#!/bin/bash
# pool-check.sh -- refuse a run that ASKED for the pool when the pool cannot
# serve it, rather than quietly booting everything: that run would not be
# what was asked for.
#
# One copy, two callers: run-integration.sh --pool, before any test starts,
# and the CTest registration's integration.pool fixture (every guest= test
# requires it in pool mode; cmake/AxlIntegrationTests.cmake.in).
#
# Usage: lib/pool-check.sh SOCK ARCH PROJECT_DIR [PREFIX [auto]]
#   ARCH    X64 | AARCH64 -- the service must have an agent for it
#   PREFIX  what the refusal names as the asker (default "pool")
#   auto    the pool was NOT asked for, only defaulted to (AXL_IT_POOL=auto,
#           the runner's default): an unusable service is SAID, on stdout, and
#           is not a failure -- the guest= tests then miss and boot.
#
# The answer is the service's own record, `status --json` (axlvmpool's
# /api/v1/service): ARCH is served when its `agents` object has the key.
# Never the human status line, which goes on past `agents:` with
# `, resident: ...` and `; firmware: AARCH64 ..., X64 ...` -- an arch with
# firmware and no agent was in it, and read as served. Read with jq. The
# command that could not run (its exit status, its reason), a record jq
# cannot read (no jq, not JSON, no instance or no agents object) and a
# record with no agent for ARCH are three facts, each said as itself.
#
# Exit: 0 the service answers and has an agent for ARCH (a line is printed,
# naming the service neutrally: `pool: service <instance> on <SOCK>,
# agents: <ARCH ...|none>`), or auto and it does not ("pool: unavailable
# (...) -- guest= tests boot"); 2 it does not, asked for (the reason is on
# stderr).
set -uo pipefail

sock="${1:?usage: pool-check.sh SOCK ARCH PROJECT_DIR [PREFIX]}"
arch="${2:?usage: pool-check.sh SOCK ARCH PROJECT_DIR [PREFIX]}"
project="${3:?usage: pool-check.sh SOCK ARCH PROJECT_DIR [PREFIX]}"
prefix="${4:-pool}"
mode="${5:-}"
refuse() {   # refuse REASON
    if [[ "$mode" == auto ]]; then
        echo "pool: unavailable ($1) -- guest= tests boot"
        exit 0
    fi
    echo "$prefix, but $1" >&2
    exit 2
}

# axl_pool_cli: the pool's command line, AXL_POOL_CLI honoured.
# shellcheck source=../../../scripts/axl-common.sh
source "$(dirname "${BASH_SOURCE[0]}")/../../../scripts/axl-common.sh" || exit 2

# The record is stdout alone: a line the CLI writes on stderr beside a good
# answer must not corrupt the JSON. On a failure both are the reason (a
# failed `cd` is one too, not an empty one).
err=$(mktemp -t axl-pool-check.XXXXXXXX) || refuse "cannot make a temporary file"
axl_trap_exit 'rm -f "$err"'
if ! status=$(axl_pool_cli -C "$project" status --socket "$sock" --json 2> "$err"); then
    status="$(cat "$err")${status:+$'\n'$status}"
    # A client that is not there says so as a pool miss does (the marker is
    # for lib/pool-or-boot.sh, not a reader): its reason alone.
    refuse "${status#AXLPOOL-MISS: }"
fi
unreadable="the service's status --json could not be read"
command -v jq > /dev/null 2>&1 || refuse "$unreadable (jq: command not found)"
# Two lines: whether ARCH has an agent, then the line said for the service.
# jq's own status decides, never its output: exactly ONE record (-s; none,
# or two, is an error: 5), and -e fails a record with no instance string or
# no agents object (no answer at all: 4), as a parse error fails (5).
said=$(jq -esr --arg sock "$sock" --arg arch "$arch" '
    if length != 1 then error("\(length) records, not one") else .[0] end
    | (.instance | strings) as $id
    | (.agents | objects) as $agents
    | ($agents | has($arch)),
      "service \($id) on \($sock), agents: \($agents | keys | if . == [] then "none" else join(" ") end)"
    ' <<< "$status" 2>&1)
rc=$?
if (( rc != 0 )); then
    [[ -n "$said" ]] || said="jq: exit $rc, no answer"
    refuse "$unreadable (${said%%$'\n'*})"
fi
# A service with no agent for this arch would miss every lease: every
# guest= test run twice and the run never pooled. Refused like no service.
if [[ "${said%%$'\n'*}" != true ]]; then
    refuse "the service has no agent for $arch (${said#*$'\n'})"
fi
printf 'pool: %s\n' "${said#*$'\n'}"
