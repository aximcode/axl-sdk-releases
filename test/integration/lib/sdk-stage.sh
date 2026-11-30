#!/bin/bash
# lib/sdk-stage.sh -- is the STAGED SDK's public API the tree's? One copy of
# the check, for its two callers:
#   lib/suite-prep.sh  the integration.prep fixture, once per run (it guards
#                      run-integration.sh and every ctest caller)
#   scripts/verify.sh  before it starts any job whose tests require that
#                      fixture -- so a stale stage is one refusal at t=0, not
#                      a table of Not Run tests minutes later
#
# Several tests assert that the staged include/axl-sdk/axl matches include/axl,
# because they exercise the STAGED copy and an unstaged header edit means they
# silently report on the previous one. Those per-test assertions stay: they
# protect a run from a stage that goes stale MID-run, which this cannot see.
#
# Sourced. sdk_stage_check PROJECT_DIR prints nothing and returns 0 when the
# stage matches, when there is no stage to compare (no include/axl-sdk/axl
# under scripts/sdk-prefix.sh, which honours AXL_SDK_PREFIX), or under the
# runner self-test's stub project (RUN_INTEGRATION_DIR), which has no SDK.
# Stale, it prints the message and the remedy on stdout and returns 1; a
# prefix it could not ask for, or a diff that could not run, is the same
# refusal, saying so -- an answer it never got is not "nothing to compare",
# and not "stale" either.

sdk_stage_check() {
    local proj="$1" prefix out
    [[ -z "${RUN_INTEGRATION_DIR:-}" ]] || return 0
    if ! prefix=$("$proj/scripts/sdk-prefix.sh" --abs 2>&1); then
        echo
        echo "*** CANNOT LOCATE THE STAGED SDK -- scripts/sdk-prefix.sh failed: $prefix"
        echo
        return 1
    fi
    [[ -d "$prefix/include/axl-sdk/axl" ]] || return 0
    # The exit status, not the output: 1 is "they differ", anything else is
    # a diff that could not compare (a missing tree, an unreadable file) --
    # still a refusal, but not one whose remedy is install.sh.
    local err rc
    if ! err=$(mktemp); then
        echo
        echo "*** CANNOT COMPARE THE STAGED SDK -- mktemp failed (TMPDIR=${TMPDIR:-/tmp})"
        echo
        return 1
    fi
    out=$(diff -rq "$proj/include/axl" "$prefix/include/axl-sdk/axl" 2>"$err"); rc=$?
    if (( rc > 1 )); then
        echo
        echo "*** CANNOT COMPARE THE STAGED SDK -- diff failed (exit $rc): $(head -1 "$err")"
        tail -n +2 "$err" | head -7 | sed 's/^/      /'
        echo
        rm -f "$err"
        return 1
    fi
    rm -f "$err"
    (( rc == 0 )) && return 0
    echo
    echo "*** STAGED SDK IS STALE — run: ./scripts/install.sh --arch all --cpp"
    echo "    include/axl and the staged copy differ, so any test that"
    echo "    exercises the staged SDK would report on the PREVIOUS build."
    head -8 <<< "$out" | sed 's/^/      /'
    echo
    return 1
}
