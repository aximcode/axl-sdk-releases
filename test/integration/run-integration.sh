#!/bin/bash
# run-integration.sh -- the integration tests, bash and pytest, through CTest.
#
# A THIN WRAPPER (docs/AXL-Test-Phase2-Design.md §4.2.1). It names a list,
# checks it against the tree's own registration, makes ONE ctest call and
# renders the result:
#
#   parse + refuse -> name the list (--only / --for / --affected /
#   --rerun-failed / the whole `integration` label) -> check it against the
#   tree's listing (ctest -N --show-only=json-v1) -> ONE ctest call on
#   build/<arch>-debug -> scripts/ctest-report.py runner -> exit 0|1|2|3
#
# What a test IS, which arch has it, whether it is local-only, and what the
# pool is, are the registration's (cmake/AxlIntegrationTests.cmake.in,
# cmake/AxlPytest.cmake). This script keeps what neither CTest nor the
# registration can do: refuse a second run on the tree, redo a tree another
# cmake configured, take ctest down whole on a signal and reap its guests,
# tell the prep which bash tests were selected (AXL_PREP_TESTS), keep the
# run's logs, and refuse a selection that names nothing real.
#
# Usage:
#   run-integration.sh [--arch X64|AARCH64] [--timeout SECONDS] [-jN] [--list]
#                      (--arch also takes x64/x86_64 and aa64/aarch64, any
#                      case; anything else is refused)
#                      [--only a,b | --for paths | --affected[=REF] | --rerun-failed]
#                      [--ci | --only-local]
#                      [--logdir DIR] [--no-build] [--no-cache]
#                      [--pool[=SOCK] | --no-pool] [--print-ctest]
#
# THE LIST. With no selection flag: every test labelled `integration` -- the
# bash tests and each pytest file's bundle. --only names tests: a bash test as
# `a` or `a.sh` (or a path), a pytest test as its CTest name (`pytest.<file>`
# or `pytest.<file>::<node>`); a comma inside a node id's [brackets] is part
# of the id. --for asks scripts/which-gates.sh which tests cover the paths
# (its ctest= lines, bash and pytest);
# --affected[=REF] asks scripts/affected-tests.py --format=ctest what the
# change since REF (default HEAD: what is not committed) reaches, by image
# bytes; --rerun-failed takes the integration and pytest tests the tree's
# last ctest run failed (Testing/Temporary/LastTestsFailed.log). A name the
# tree does not register is REFUSED (exit 2): --tests-from-file would
# silently ignore it. A name the tree registers but this run excludes (a
# local-only test under --ci, a pytest case under --ci, which runs bundles)
# is refused when the caller named it (--only) and dropped and said when a
# selector did (--for, --affected, --rerun-failed). --pool=1|auto|off are
# AXL_IT_POOL's keywords, not socket paths.
#
# MODES. --ci runs CI's own line, `scripts/check-test-est.py && ctest --preset
# x64-ci` (its limit, its cache off, no local-only test); it takes no
# --timeout, since the preset's environment wins over the caller's.
# --only-local runs only the tests labelled local-only. --no-cache turns the
# skip cache off (AXL_IT_CACHE=0).
#
# THE POOL is the registration's decision: no flag hands ctest
# AXL_IT_POOL=auto (pooled when the user service answers for this arch, else
# booted), --pool AXL_IT_POOL=1 (the default socket, refused by the
# integration.pool fixture when it cannot serve), --pool=SOCK that socket,
# --no-pool AXL_IT_POOL=off. The report prints what integration.pool said.
#
# Concurrency: -j is a CPU budget. Each test holds the slots its test-meta
# cpu= names (CTest's PROCESSORS, default 1), and with no -j the budget is
# suite_cpu_slots (lib/discover.sh) -- more slots than CPUs, because a booted
# guest keeps about half a CPU busy. There is no load-average gate
# (docs/AXL-CI-Release-Speed-Design.md §15). ctest starts the dearest tests
# first by each test's COST.
#
# --print-ctest prints the ctest environment, the selected tests and the
# argv, and runs no test: the self-tests pin the translation through it (the
# golden matrix, test-runner-selftest.sh). With --affected it still BUILDS
# the arch's tree first -- the selector judges by the bytes it builds.
# --list prints the selected CTest names.
#
# Output: one `  <name> PASS|FAIL|TIMEOUT|SKIP|UNJUDGED|CACHED <n>s` line per
# test (sorted), the totals line, the PARTIAL banners and `logs: <dir>`. Exit
# 0 when nothing failed, 1 when something did, 2 for a refusal, 3 when
# nothing failed but a test was UNJUDGED (lib/run-one.sh, axltest).
#
# Self-test seams: RUN_INTEGRATION_DIR (a directory of stub test-*.sh the
# registration lists instead, AXL_IT_DIR), RUN_PROJECT_DIR (the stub project
# the prep and the pool check work against), RUN_TEST_CACHE_DIR (a private
# skip cache), AXL_WHICH_GATES and AXL_AFFECTED_TESTS (stand-ins for the two
# selectors). A pytest root of its own reaches the registration as
# AXL_PYTEST_DIR, unchanged.
#
# THE BODY IS PYTHON: `scripts/axltest test --kind integration,pytest`
# (test/integration/py/axltest/runner/test.py; docs/AXL-Test-Runner-Port-
# Design.md §7 P4), byte-identical to the bash this file held -- the header
# above is still the command's documentation. This file stays because CI,
# release-suite.sh, the docs and every reader call it by this path.
#
# AXL_TEST_AS_RUN_INTEGRATION names the run as this script (its messages; and
# its flags: no NAMEs and no --kind of the caller's) and carries the directory
# it was run from as `cd "$(dirname "$0")" && pwd` named it -- LOGICAL, as the
# prep's test paths and the selector's --tree are (a symlinked checkout keeps
# its link's path there; the tree ctest runs on is the physical one).
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)" || exit 2
export AXL_TEST_AS_RUN_INTEGRATION="$SCRIPT_DIR"
exec "$SCRIPT_DIR/../../scripts/axltest" test --kind integration,pytest "$@"
