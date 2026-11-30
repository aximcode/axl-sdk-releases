#!/bin/bash
# test-meta: arch=none needs= est=8 local-only=0
# test-installer-cli.sh -- install.sh's options do what they say, and nothing
# more.
#
# Two defects a consumer found while bumping its pin:
#
#   1. `sh install.sh --help` RAN COMMANDS. usage() printed an UNQUOTED
#      heredoc, and the backticked `axl use` / `axl uninstall` in its prose
#      are command substitutions there -- so asking for help ran whatever
#      `axl` and `uninstall` were on PATH. Stubs that record being called
#      prove it no longer does, and the text is pinned exactly so the fix
#      cannot change what help says.
#
#   2. `--version X --toolchain ARCH` IGNORED --toolchain when X was already
#      installed: main() returned "already at X -- nothing to do" before it
#      reached maybe_toolchain. The step now runs when the toolchain is not
#      in place (asked of `axl-install-toolchain --check`, the same test the
#      installer uses to skip a download), and "nothing to do" is printed
#      only when nothing was done -- which is also what keeps a repeat
#      `axl update` from re-running a toolchain step it does not need
#      (test-install-lifecycle.sh 8j).
#
# Runs packaging/install.sh against a file:// release built by
# release-fixture.sh, with a stub in place of the toolchain installer: no
# network, no container, no sudo, nothing written outside $WORK.
#
# Usage: ./test/integration/test-installer-cli.sh

set -u
source "$(dirname "$0")/common-test.sh"
test_parse_args "$@"
set +e

INSTALLER="$PROJECT_DIR/packaging/install.sh"
WORK="$(mktemp -d)"
axl_trap_exit 'rm -rf "$WORK"'
source "$(dirname "$0")/release-fixture.sh"

check() {   # check NAME GOT WANT
    if [[ "$2" == "$3" ]]; then
        test_host_pass "$1"
    else
        test_host_fail "$1"; echo "      got:  $2"; echo "      want: $3"
    fi
}

echo "=== --help prints, and runs nothing ==="
STUBS="$WORK/stubs"
CALLS="$WORK/calls.log"
mkdir -p "$STUBS"
for c in axl uninstall; do
    printf '#!/bin/sh\necho "%s $*" >> "%s"\n' "$c" "$CALLS" > "$STUBS/$c"
    chmod +x "$STUBS/$c"
done
# CONTROL: the stubs are what PATH resolves, and they record -- so an empty
# log below means "not called", not "could not have been seen".
PATH="$STUBS:$PATH" sh -c 'axl use; uninstall' >/dev/null 2>&1
check "control: the stubs on PATH record a call" "$(cat "$CALLS" 2>/dev/null)" "axl use
uninstall "
rm -f "$CALLS"

PATH="$STUBS:$PATH" HOME="$WORK/home" sh "$INSTALLER" --help \
    > "$WORK/help.out" 2> "$WORK/help.err"
check "--help exits 0" "$?" "0"
check "--help runs neither axl nor uninstall" "$(cat "$CALLS" 2>/dev/null)" ""
check "--help writes nothing to stderr" "$(cat "$WORK/help.err")" ""
# The text exactly, byte for byte (cmp, so a trailing newline counts too).
# It lives in a file rather than a heredoc here because the help's own
# "--use VERSION       make an ..." line reads as a `make` call to
# gate.check-test-meta (lib/discover.sh's test_calls_make documents heredoc
# bodies as a false positive it accepts).
if cmp -s "$WORK/help.out" "$PROJECT_DIR/test/integration/installer-help.expected"; then
    test_host_pass "--help prints exactly the help text"
else
    test_host_fail "--help prints exactly the help text"
    diff "$PROJECT_DIR/test/integration/installer-help.expected" "$WORK/help.out" | head -20
fi

echo "=== --toolchain on an already-installed version ==="
V="9.9.9"
REL="$WORK/rel"
publish "$REL" "axl-sdk-linux-$V-x86_64.tar.gz"  "axl-sdk-$V"            "$V"
publish "$REL" "axl-sdk-host-tools-$V.tar.gz"    "axl-sdk-host-tools-$V" "$V" make_manager_tree
seal    "$REL" "$V"
PREFIX="$WORK/home/.local/share"
BIN="$WORK/home/.local/bin"
mkdir -p "$PREFIX" "$BIN"
run_installer() {  # run_installer <log> <args...>
    local log="$1"; shift
    HOME="$WORK/home" timeout 60 sh "$INSTALLER" --yes --base-url "file://$REL" \
        --prefix "$PREFIX" --bin-dir "$BIN" "$@" > "$log" 2>&1
}
run_installer "$WORK/first.log" --version "$V"
check "fixture: version $V installs" "$?" "0"

# The toolchain step is the SDK's own bin/axl-install-toolchain. Keep the real
# one beside it (for the --check contract below) and put a stub in its place
# that records every call: --check answers $STUB_CHECK_RC, an install
# $STUB_INSTALL_RC.
SDK="$PREFIX/axl-sdk-$V"
TC_LOG="$WORK/tc.log"
stub_toolchain_installer() {  # stub_toolchain_installer <path>
    cat > "$1" <<EOF
#!/bin/sh
echo "\$*" >> "$TC_LOG"
case "\$1" in
    --check) exit "\${STUB_CHECK_RC:-1}" ;;
    *)       exit "\${STUB_INSTALL_RC:-0}" ;;
esac
EOF
    chmod +x "$1"
}
mv "$SDK/bin/axl-install-toolchain" "$SDK/bin/axl-install-toolchain.real"
stub_toolchain_installer "$SDK/bin/axl-install-toolchain"
NOTHING="  already at $V -- nothing to do (--force to reinstall)"

rm -f "$TC_LOG"
run_installer "$WORK/none.log" --version "$V"
check "control: no --toolchain on an installed version exits 0" "$?" "0"
check "...touches no toolchain" "$(cat "$TC_LOG" 2>/dev/null)" ""
check "...and says nothing to do" "$(tail -1 "$WORK/none.log")" "$NOTHING"

rm -f "$TC_LOG"
STUB_CHECK_RC=1 run_installer "$WORK/missing.log" --version "$V" --toolchain x64
check "--toolchain x64 on an installed version, toolchain missing, exits 0" "$?" "0"
check "...asks whether x64 is in place, then installs it" \
    "$(cat "$TC_LOG" 2>/dev/null)" "--check x64
x64"
check "...and does not claim nothing to do" "$(grep -c 'nothing to do' "$WORK/missing.log")" "0"
check "...saying the SDK was already there" \
    "$(grep -cxF "  AXL SDK $V is already installed (--force to reinstall it)" "$WORK/missing.log")" "1"

rm -f "$TC_LOG"
STUB_CHECK_RC=0 run_installer "$WORK/present.log" --version "$V" --toolchain all
check "--toolchain all with everything in place exits 0" "$?" "0"
check "...asks, and installs nothing" "$(cat "$TC_LOG" 2>/dev/null)" "--check all"
check "...and says nothing to do" "$(tail -1 "$WORK/present.log")" "$NOTHING"
check "...without announcing a toolchain step" \
    "$(grep -c 'cross toolchain' "$WORK/present.log")" "0"

rm -f "$TC_LOG"
STUB_CHECK_RC=1 STUB_INSTALL_RC=1 run_installer "$WORK/fail.log" --version "$V" --toolchain aa64
check "a failed toolchain step on an installed version exits 1" "$?" "1"
check "...after trying it" "$(cat "$TC_LOG" 2>/dev/null)" "--check aa64
aa64"
check "...and says which half did not happen" \
    "$(grep -cxF "  BUT the aa64 cross toolchain did NOT update." "$WORK/fail.log")" "1"
check "...and offers the update verb's skip flag" \
    "$(grep -c 'Skip it next time with:  .* update --no-toolchain$' "$WORK/fail.log")" "1"

# THE STEADY STATE OF A REPAIR THAT KEEPS FAILING (a partial tree -- gcc
# without g++ -- that cannot be re-fetched; `axl update` carries such an arch,
# AXL-Distribution-Design.md §21a.6). Every run asks, tries again, and exits 1:
# a broken toolchain is reported on every update rather than once and then
# silenced as "nothing to do".
rm -f "$TC_LOG"
STUB_CHECK_RC=1 STUB_INSTALL_RC=1 run_installer "$WORK/fail2.log" --version "$V" --toolchain aa64
check "a repair that keeps failing exits 1 again on the next run" "$?" "1"
check "...having asked and tried again" "$(cat "$TC_LOG" 2>/dev/null)" "--check aa64
aa64"
check "...and never claims nothing to do" "$(grep -c 'nothing to do' "$WORK/fail2.log")" "0"

echo "=== --host-tools --toolchain is refused before anything happens ==="
# The fresh path used to refuse it only after the download (maybe_toolchain),
# and the installed path not at all. One refusal, at argument time -- shown by
# an EMPTY mirror: refused later, the run would die on the fetch instead.
mkdir -p "$WORK/emptyrel"
for args in "--host-tools --toolchain x64" "--toolchain=aa64 --host-tools"; do
    # shellcheck disable=SC2086  # $args is a word list we wrote
    run_installer "$WORK/ht.log" $args --version "$V" --base-url "file://$WORK/emptyrel"
    check "$args exits 1" "$?" "1"
    check "...with exactly the refusal and nothing else" "$(cat "$WORK/ht.log")" \
        "install.sh: --toolchain needs the SDK component, not --host-tools"
done

echo "=== --use VERSION --toolchain ARCH ==="
# --use returned before the toolchain step on BOTH of its paths. It now takes
# the step the way an already-current --version does: ask --check, run the
# step only when the toolchain is not in place.
W="9.9.8"
make_tree_stub_tc() {  # a release tree whose toolchain installer is the stub
    make_tree "$1" "$2"
    stub_toolchain_installer "$1/bin/axl-install-toolchain"
}
publish "$REL" "axl-sdk-linux-$W-x86_64.tar.gz" "axl-sdk-$W" "$W" make_tree_stub_tc
seal    "$REL" "$V"

rm -f "$TC_LOG"
STUB_CHECK_RC=1 run_installer "$WORK/use-fetch.log" --use "$W" --toolchain x64
check "--use of a version not on disk, toolchain missing, exits 0" "$?" "0"
check "...fetches it and switches to it" "$(readlink "$PREFIX/axl-sdk")" "axl-sdk-$W"
check "...then asks whether x64 is in place and installs it" \
    "$(cat "$TC_LOG" 2>/dev/null)" "--check x64
x64"

rm -f "$TC_LOG"
STUB_CHECK_RC=1 run_installer "$WORK/use-present.log" --use "$V" --toolchain x64
check "--use of a version on disk, toolchain missing, exits 0" "$?" "0"
check "...switches to it" "$(readlink "$PREFIX/axl-sdk")" "axl-sdk-$V"
check "...then asks and installs" "$(cat "$TC_LOG" 2>/dev/null)" "--check x64
x64"

rm -f "$TC_LOG"
STUB_CHECK_RC=0 run_installer "$WORK/use-inplace.log" --use "$W" --toolchain all
check "--use with the toolchain in place exits 0" "$?" "0"
check "...asks, and installs nothing" "$(cat "$TC_LOG" 2>/dev/null)" "--check all"
check "...without announcing a toolchain step" \
    "$(grep -c 'cross toolchain' "$WORK/use-inplace.log")" "0"

rm -f "$TC_LOG"
STUB_CHECK_RC=1 STUB_INSTALL_RC=1 run_installer "$WORK/use-fail.log" --use "$V" --toolchain aa64
check "--use whose toolchain step fails exits 1" "$?" "1"
check "...after switching" "$(readlink "$PREFIX/axl-sdk")" "axl-sdk-$V"
check "...and says which half did not happen" \
    "$(grep -cxF "  BUT the aa64 cross toolchain did NOT update." "$WORK/use-fail.log")" "1"
# The advice names the command the user ran (`axl use` / `install.sh
# --use`), not `axl update`, which they did not run.
check "...and tells a --use user to omit --toolchain" \
    "$(grep -cxF "    Skip it next time: omit --toolchain" "$WORK/use-fail.log")" "1"
check "...without naming axl update" \
    "$(grep -c 'no-toolchain' "$WORK/use-fail.log")" "0"

rm -f "$TC_LOG"
run_installer "$WORK/use-none.log" --use "$W"
check "control: --use without --toolchain exits 0" "$?" "0"
check "...and touches no toolchain" "$(cat "$TC_LOG" 2>/dev/null)" ""

echo "=== axl-install-toolchain --check: answers, writes nothing ==="
# The REAL installer, against a sandbox INSTALL_ROOT holding stub compilers at
# the paths the fixture manifest pins. Nothing under /opt is read or written.
REAL="$SDK/bin/axl-install-toolchain.real"
OPT="$WORK/opt"
tc_check() {  # tc_check <arch> -- rc is the installer's; output in check.out
    INSTALL_ROOT="$OPT" "$REAL" --check "$1" > "$WORK/check.out" 2>&1
}
tc_check x64
check "--check x64 with nothing installed exits 1" "$?" "1"
check "...silently" "$(cat "$WORK/check.out")" ""
check "...creating nothing" "$([[ -e "$OPT" ]] && echo exists)" ""
mkdir -p "$OPT/axl-fixture-x64-$V/bin" "$OPT/axl-fixture-aa64-$V/bin"
# A PARTIAL TREE: gcc without g++. `axl update` carries an arch when EITHER
# driver is present (tc_installed_arches), so this is a state the toolchain
# step really is asked about -- and it is broken (axl-c++ cannot build), so
# --check must say "not in place" and let the step repair it.
for cc in "$OPT/axl-fixture-x64-$V/bin/x86_64-elf-gcc" \
          "$OPT/axl-fixture-aa64-$V/bin/aarch64-none-elf-gcc"; do
    printf '#!/bin/sh\necho "gcc (fixture-%s) 1"\n' "$V" > "$cc"
    chmod +x "$cc"
done
tc_check x64
check "--check x64 on a partial tree (gcc, no g++) exits 1" "$?" "1"
tc_check aa64
check "--check aa64 on a partial tree (gcc, no g++) exits 1" "$?" "1"
check "...silently" "$(cat "$WORK/check.out")" ""
X64_GXX="$OPT/axl-fixture-x64-$V/bin/x86_64-elf-g++"
AA64_GXX="$OPT/axl-fixture-aa64-$V/bin/aarch64-none-elf-g++"
printf '#!/bin/sh\necho "x86_64-elf-g++ (fixture) 1"\n' > "$X64_GXX"
printf '#!/bin/sh\necho "aarch64-none-elf-g++ (other) 1"\n' > "$AA64_GXX"
chmod +x "$X64_GXX" "$AA64_GXX"
tc_check x64
check "--check x64 with x64 in place exits 0" "$?" "0"
check "...silently" "$(cat "$WORK/check.out")" ""
check "...and writes no receipt (the install path re-marks; --check must not)" \
    "$([[ -e "$OPT/axl-fixture-x64-$V/.axl-receipt" ]] && echo written)" ""
tc_check aa64
check "--check aa64 with the WRONG aa64 version exits 1" "$?" "1"
tc_check all
check "--check all with one arch short exits 1" "$?" "1"
printf '#!/bin/sh\necho "aarch64-none-elf-g++ (fixture-%s) 1"\n' "$V" > "$AA64_GXX"
tc_check aa64
check "--check aa64 with the pinned version exits 0" "$?" "0"
tc_check all
check "--check all with both in place exits 0" "$?" "0"
check "...and writes no receipt for either" \
    "$(ls -A "$OPT"/axl-fixture-*/ | grep -c axl-receipt)" "0"
# The INSTALL path over the same tree takes its already-installed branch on
# the same answer: it says so, exactly, and re-marks the root.
INSTALL_ROOT="$OPT" "$REAL" aa64 > "$WORK/aa64.out" 2>&1
check "installing aa64 over the pinned tree exits 0" "$?" "0"
check "...saying it is already installed, with the compiler's version line" \
    "$(cat "$WORK/aa64.out")" "[install-toolchain] aa64 already installed: $AA64_GXX
                    aarch64-none-elf-g++ (fixture-$V) 1"
check "...and re-marks the root (the receipt --check never writes)" \
    "$(sed -n 's/^AXL_RECEIPT_ARCH=//p' "$OPT/axl-fixture-aa64-$V/.axl-receipt" 2>/dev/null)" "aa64"

test_host_summary "installer-cli"
