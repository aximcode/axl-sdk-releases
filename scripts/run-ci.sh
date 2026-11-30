#!/bin/bash
# run-ci.sh — dispatch a workflow and watch it. A push to main runs only CI's
# cheap jobs; the QEMU integration suite runs only on workflow_dispatch -- this,
# or cut-release.sh --ci-gate (docs/RELEASING.md, "GitHub Actions trigger
# policy"). --docs dispatches the Docs deploy instead.
#
# Usage:
#   scripts/run-ci.sh                 # run CI on origin/main
#   scripts/run-ci.sh <branch|tag>    # run CI on a specific ref
#   scripts/run-ci.sh --docs          # also (or instead) trigger the Docs deploy
set -euo pipefail

REF="main"
WHICH="ci.yml"
for arg in "$@"; do
    case "$arg" in
        --docs)  WHICH="docs.yml" ;;
        -*)      echo "usage: run-ci.sh [ref] [--docs]" >&2; exit 2 ;;
        *)       REF="$arg" ;;
    esac
done

command -v gh >/dev/null || { echo "gh CLI required" >&2; exit 1; }

echo ">> dispatching $WHICH on $REF"
gh workflow run "$WHICH" --ref "$REF"
sleep 8   # let the run register

# The newest DISPATCHED run: a push run of the same workflow can start in the
# same seconds, and watching it would report the cheap jobs as the suite.
rid="$(gh run list --workflow "$WHICH" --event workflow_dispatch --branch "$REF" \
        --limit 1 --json databaseId --jq '.[0].databaseId')"
echo ">> watching run $rid  (Ctrl-C to stop watching; the run keeps going)"
gh run watch "$rid" --exit-status
