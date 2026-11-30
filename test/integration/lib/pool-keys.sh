#!/bin/bash
# pool-keys.sh -- the machine each pool class is for this run: the pool
# service's `class-keys` answer for this tree and arch, written to OUT as
# `class key` lines, for every pooled test's skip-cache key
# (lib/test-cache.sh, which reads the file AXL_POOL_CLASS_KEYS names).
#
# The CTest registration's integration.pool-keys fixture runs it ONCE per run,
# AFTER integration.prep: the prep rebuilds the agent, which a class key
# covers, so a key asked before it would name the previous run's machine.
# OUT is in the run's own scratch, which integration.tmp empties at the start
# of every run -- no earlier run's answer can be read.
#
# No answer is SAID, never silent: the line names why, and every pooled test
# then runs uncached (no key is never a guessed key). It is not a failure:
# the run still runs everything.
#
# Usage: lib/pool-keys.sh SOCK ARCH PROJECT_DIR OUT
#   The agent is the one the leases use: the tree's with AXL_IT_POOL_AGENT=tree.
#   AXL_POOL_KEYS_WAIT_S bounds the service's answer (default 300 s).
# Exit: 0 (answered, or said why not); 2 a usage error.
set -uo pipefail

usage="usage: pool-keys.sh SOCK ARCH PROJECT_DIR OUT"
sock="${1:?$usage}" arch="${2:?$usage}" project="${3:?$usage}" out="${4:?$usage}"
case "$arch" in X64|AARCH64) ;; *) echo "pool-keys.sh: ARCH must be X64 or AARCH64, not $arch" >&2; exit 2 ;; esac

# shellcheck source=../../../scripts/axl-common.sh
source "$(dirname "${BASH_SOURCE[0]}")/../../../scripts/axl-common.sh" || exit 2

rm -f -- "$out"
agent=service
[[ "${AXL_IT_POOL_AGENT:-}" == tree ]] && agent=tree
rc=0
# 2>&1: a refusal's or a missing service's words are the reason.
# Bounded: a service that accepts but stalls must not hold every pooled test
# of the run (the CLI's own wait is ~60 s a class); past it, exit 4 -- said
# below, the run goes on uncached.
answer=$(axl_pool_cli -C "$project" class-keys --socket "$sock" --tree "$project" \
             --arch "$arch" --agent "$agent" --wait "${AXL_POOL_KEYS_WAIT_S:-300}" 2>&1) || rc=$?
if [[ $rc -ne 0 ]]; then
    printf 'pool: no class keys (%s, exit %d: %s) -- pooled tests are not cached this run\n' \
        "$arch" "$rc" "$(head -c 300 <<< "$answer" | tr '\n' ' ' | sed 's/ *$//')"
    exit 0
fi
# Every line must be `class key`: a line that is not is no answer, not one
# fewer class.
if [[ -n "$answer" ]] && grep -qvE '^[a-z][a-z0-9_]* [0-9a-f]{64}$' <<< "$answer"; then
    printf 'pool: no class keys (%s: an answer that is not `class key` lines) -- pooled tests are not cached this run\n' "$arch"
    exit 0
fi
if [[ -z "$answer" ]]; then
    printf 'pool: no class keys (%s: the service keys no class for it) -- pooled tests are not cached this run\n' "$arch"
    exit 0
fi
# A file that could not be written is no answer -- never "answered" over a
# missing scratch (every pooled test would be silently uncached).
if ! { printf '%s\n' "$answer" > "$out"; } 2>/dev/null; then
    printf 'pool: no class keys (%s: cannot write %s) -- pooled tests are not cached this run\n' "$arch" "$out"
    exit 0
fi
printf 'pool: class keys for %s: %d class(es)\n' "$arch" "$(grep -c . <<< "$answer")"
