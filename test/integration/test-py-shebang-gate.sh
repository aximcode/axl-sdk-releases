#!/bin/bash
# test-meta: arch=none needs=git est=4 local-only=0
# test-py-shebang-gate.sh -- gate.check-py-shebang (scripts/check-py-shebang.py):
# every tracked .py with a __main__ entry point starts `#!/usr/bin/env
# python3` and is committed mode 100755, so it runs without a `python3`
# prefix. A fixture repo proves the gate SEES each defect (a missing or
# wrong shebang, a mode-644 script, an unstaged chmod) and what it must not
# flag (a library, a package's __main__.py); then the real checkout is held
# to it. Mode and content are both read from git's INDEX: what a checkout gets.
#
# Usage: ./test/integration/test-py-shebang-gate.sh

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
GATE="$PROJECT_DIR/scripts/check-py-shebang.py"
WORK="$(mktemp -d -t axl-pyshebang.XXXXXXXX)"
axl_trap_exit 'rm -rf "$WORK"'

PASS=0
FAIL=0
check() {   # check NAME GOT WANT
    if [[ "$2" == "$3" ]]; then
        echo "  PASS: $1"; PASS=$((PASS + 1))
    else
        echo "  FAIL: $1"; echo "    got:  $2"; echo "    want: $3"; FAIL=$((FAIL + 1))
    fi
}
gate() {    # gate [ROOT] -> its output, then "rc=N"
    "$GATE" ${1:+--root "$1"} 2>&1
    echo "rc=$?"
}

R="$WORK/repo"
mkdir -p "$R/pkg" && git -C "$R" init -q
MAIN='if __name__ == "__main__":
    pass'
printf '#!/usr/bin/env python3\n%s\n' "$MAIN" > "$R/good.py"
printf '"""a library"""\nX = 1\n' > "$R/lib.py"
printf '%s\n' "$MAIN" > "$R/pkg/__main__.py"
chmod +x "$R/good.py"
git -C "$R" add -A

echo "=== the gate sees what it should, and nothing else ==="
check "an executable script with the shebang, a library, a __main__.py: clean" "$(gate "$R")" \
    "check-py-shebang: clean -- 1 entry-point script(s) start '#!/usr/bin/env python3' and are mode 100755
rc=0"
printf '%s\n' "$MAIN" > "$R/noshebang.py"; chmod +x "$R/noshebang.py"
printf '#!/usr/bin/python\n%s\n' "$MAIN" > "$R/wrong.py"; chmod +x "$R/wrong.py"
printf "#!/usr/bin/env python3\nif __name__ == '__main__':\n    pass\n" > "$R/mode.py"
git -C "$R" add -A
check "no shebang, the wrong one, and mode 644 (single-quoted __main__ too): each named" "$(gate "$R")" \
    "check-py-shebang: FAIL -- 3 problem(s) in 4 entry-point script(s):
    mode.py: git mode 100644, not 100755 (git update-index --chmod=+x mode.py)
    noshebang.py: line 1 is 'if __name__ == \"__main__\":', not '#!/usr/bin/env python3'
    wrong.py: line 1 is '#!/usr/bin/python', not '#!/usr/bin/env python3'
rc=1"
chmod +x "$R/mode.py"
check "a chmod +x never staged is not a fix: the index is what a checkout gets" \
    "$(gate "$R" | grep -c 'mode.py: git mode 100644')" "1"
git -C "$R" add -A
printf '#!/usr/bin/env python3\n%s\n' "$MAIN" > "$R/noshebang.py"
check "a shebang added but not staged is not a fix either: the content is read from the index too" \
    "$(gate "$R" | grep -c "noshebang.py: line 1 is")" "1"
# A path git would C-quote (a `"` in it) is named exactly, as it is on disk.
Q="$WORK/quoted"; mkdir -p "$Q" && git -C "$Q" init -q
printf '%s\n' "$MAIN" > "$Q/q\"uote.py"; chmod +x "$Q/q\"uote.py"; git -C "$Q" add -A
check "a path git would quote is named as it is" "$(gate "$Q" | sed -n 2p)" \
    "    q\"uote.py: line 1 is 'if __name__ == \"__main__\":', not '#!/usr/bin/env python3'"
E="$WORK/empty"; mkdir -p "$E" && git -C "$E" init -q
printf 'X = 1\n' > "$E/lib.py"; git -C "$E" add -A
check "a tree with no entry point read nothing: a FAIL, never clean" "$(gate "$E" | tail -1)" "rc=1"
check "not a git checkout: a FAIL naming git" \
    "$(gate "$WORK" | head -1 | cut -c1-48)" "check-py-shebang: FAIL -- git ls-files failed (e"

echo "=== the real checkout ==="
out=$(gate)
check "this checkout passes its own gate" "$(tail -1 <<< "$out")" "rc=0"

echo ""
echo "py-shebang-gate: $PASS passed, $FAIL failed"
[[ $FAIL -eq 0 ]]
