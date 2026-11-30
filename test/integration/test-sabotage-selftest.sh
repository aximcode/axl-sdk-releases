#!/bin/bash
# test-sabotage-selftest.sh -- host-only checks for scripts/sabotage.sh (no
# QEMU). Not a QEMU integration test; excluded from discovery by name.
#
# What it pins:
#   - a sabotage that a command does not notice FAILS under --expect-fail, and
#     one it notices passes;
#   - the sabotaged source is restored byte-identical;
#   - no bytecode compiled from a sabotaged .py survives the restore. Python
#     trusts a .pyc whose recorded source mtime (whole seconds) and size
#     match, so a same-size sabotage restored within the second it was
#     compiled leaves the SABOTAGED bytecode valid for the next run -- which
#     then tests code that is no longer on disk.
source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -uo pipefail
# Hermetic: either would move or suppress the bytecode the checks look for.
unset PYTHONDONTWRITEBYTECODE PYTHONPYCACHEPREFIX
cd "$(dirname "$0")"
REPO="$(cd ../.. && pwd)"
SABOTAGE="$REPO/scripts/sabotage.sh"

fail=0
check() {
    if [[ "$2" == "$3" ]]; then
        echo "  PASS: $1"
    else
        echo "  FAIL: $1 (got '$2' want '$3')"; fail=1
    fi
}

# sabotage.sh takes paths relative to the repo root, so the fixture lives in
# the tree, under the ignored build/.
mkdir -p "$REPO/build"
tmp=$(mktemp -d "$REPO/build/sabotage-selftest.XXXXXX"); axl_trap_exit 'rm -rf "$tmp"'
rel="${tmp#"$REPO"/}"
cd "$tmp" || exit 1
printf 'VALUE = 1\n' > mod.py
printf 'import mod\nraise SystemExit(0 if mod.VALUE == 1 else 1)\n' > run.py
orig=$(sha256sum mod.py | cut -d' ' -f1)
# A pristine .pyc Python never re-validates (unchecked hash): without the drop
# after applying, the run below executes it -- the sabotage made invisible,
# every time, not only when the mtimes happen to share a second.
pristine() {
    python3 -c 'import py_compile as p, sys; p.compile(sys.argv[1], cfile=sys.argv[2], invalidation_mode=p.PycInvalidationMode.UNCHECKED_HASH)' \
        "$tmp/mod.py" "$1"
}
cache_of() {
    python3 -c 'import importlib.util as u, sys; print(u.cache_from_source(sys.argv[1]))' "$tmp/mod.py"
}
pristine "$(cache_of)"
check "the pristine bytecode is in place" "$([[ -f "$(cache_of)" ]] && echo yes)" "yes"

# Detected: the command imports the sabotaged module and fails.
"$SABOTAGE" -s "$rel/mod.py:s/VALUE = 1/VALUE = 2/" --expect-fail -- python3 "$tmp/run.py" > out.log 2>&1
check "a sabotage the command notices passes --expect-fail" "$?" "0"
check "the sabotaged source is restored byte-identical" \
    "$(sha256sum mod.py | cut -d' ' -f1)" "$orig"
check "no bytecode of the sabotaged module survives the restore" \
    "$(find . -path '*/__pycache__/mod.*.pyc' | wc -l)" "0"
python3 run.py
check "the next run imports the restored source" "$?" "0"

# The same under PYTHONPYCACHEPREFIX: the bytecode lives in a mirror tree.
export PYTHONPYCACHEPREFIX="$tmp/pfx"
pristine "$(cache_of)"
check "under PYTHONPYCACHEPREFIX, the pristine bytecode is in place" \
    "$([[ -f "$(cache_of)" ]] && echo yes)" "yes"
"$SABOTAGE" -s "$rel/mod.py:s/VALUE = 1/VALUE = 2/" --expect-fail -- python3 "$tmp/run.py" > out.log 2>&1
check "under PYTHONPYCACHEPREFIX, a sabotage the command notices passes --expect-fail" "$?" "0"
check "under PYTHONPYCACHEPREFIX, no bytecode of the sabotaged module survives" \
    "$(find pfx -name 'mod.*.pyc' | wc -l)" "0"
unset PYTHONPYCACHEPREFIX

# A relative prefix is refused before anything is applied.
PYTHONPYCACHEPREFIX=pfx "$SABOTAGE" -s "$rel/mod.py:s/VALUE = 1/VALUE = 2/" -- true > out.log 2>&1
check "a relative PYTHONPYCACHEPREFIX is refused" "$?" "2"
check "a refused sabotage leaves the source untouched" "$(sha256sum mod.py | cut -d' ' -f1)" "$orig"

# Undetected: the command never looks, so --expect-fail must FAIL.
"$SABOTAGE" -s "$rel/mod.py:s/VALUE = 1/VALUE = 2/" --expect-fail -- true > out.log 2>&1
check "a sabotage nothing notices fails --expect-fail" "$?" "1"

# A non-Python sabotage leaves other modules' bytecode alone.
printf 'x\n' > data.txt
python3 run.py
"$SABOTAGE" -s "$rel/data.txt:s/x/y/" -- true > out.log 2>&1
check "a non-.py sabotage keeps unrelated bytecode" \
    "$(find . -path '*/__pycache__/mod.*.pyc' | wc -l)" "1"

[[ $fail -eq 0 ]] && echo "sabotage selftest: all passed" || echo "sabotage selftest: FAILED"
exit $fail
