#!/bin/bash
# test-meta: arch=none needs= est=4 local-only=0
# test-uefi-tools-readme.sh -- the README inside the UEFI-tools tarball.
#
# WHY THIS EXISTS. That file said "Tools included:" and then listed **13 of
# 38**. AXL-Distribution-Design.md §14.3 counted it: the shipped tool set is
# stated in four places, two are derived and correct for free, and the two
# hand-maintained ones had both drifted. README.md's copy was fixed last cycle
# by adding the missing rows behind `gate.check-tool-docs`; this one is fixed
# by deriving it, because unlike README.md's table its entries are flat
# ~40-character labels -- exactly what devkit.conf's gated `desc:` lines are.
#
# It was also assembled INLINE in release.yml, so nothing could check it
# without cutting a release. Same defect, and the same fix, as the host-tools
# tarball: the text now comes from scripts/make-uefi-tools-readme.py, which
# release.yml and this test both call.
#
# WHAT IS PINNED, and the second one matters more than the tool list:
#
#   - EVERY shipped tool appears, with a description. A generator that emits
#     an empty or partial list is the defect that started this.
#   - THE LICENCE TEXT SURVIVES REGENERATION. The file carries mbedTLS's
#     Apache-2.0 election and EDK2's BSD-2-Clause-Patent notice. Moving ~90
#     lines of heredoc into a generator is precisely the kind of refactor
#     that silently drops a paragraph, and dropping one is a licence
#     violation rather than a typo.
#   - THE DRIVERS LISTED ARE THE ONES SHIPPED: each of the five EDK2 drivers
#     on its own line, and no iPXE -- its driver, licence notice and GPL-2.0
#     section 3(b) offer were removed together on 2026-10-21, and a README
#     still promising a driver the archive lacks is the drift this file
#     exists to stop.
#
# Host-only: no QEMU, no compiler, no build. It reads devkit.conf and a make
# variable and prints text.
#
# Usage: ./test/integration/test-uefi-tools-readme.sh

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"
# shellcheck source=/dev/null
source "$SCRIPT_DIR/common-test.sh"
set +e
set -uo pipefail

GEN="$PROJECT_DIR/scripts/make-uefi-tools-readme.py"

check() {
    if [[ "$1" -eq 0 ]]; then test_host_pass "$2"; else test_host_fail "$2"; fi
    return 0
}

WORK="$(mktemp -d -t axl-utreadme.XXXXXXXX)"; axl_trap_exit 'rm -rf "$WORK"'

echo "=== UEFI-tools README ==="
echo ""

if [[ ! -x "$GEN" ]]; then
    test_host_fail "scripts/make-uefi-tools-readme.py is executable"
    test_host_summary "uefi-tools-readme"
    exit 1
fi
test_host_pass "scripts/make-uefi-tools-readme.py is executable"

OUT="$WORK/README.txt"
if ! "$GEN" --arch x64 --version 9.9.9 > "$OUT" 2> "$WORK/err.log"; then
    test_host_fail "generates a README for x64"
    sed 's/^/      /' "$WORK/err.log" | tail -8
    test_host_summary "uefi-tools-readme"
    exit 1
fi
test_host_pass "generates a README for x64"

# ---------------------------------------------------------------------------
# Every shipped tool, with a description.
# ---------------------------------------------------------------------------
read -r -a TOOLS <<< "$("$PROJECT_DIR/scripts/axl-list.sh" TOOL_NAMES)"

# A guard that checks nothing passes forever, so refuse a suspiciously short
# answer the way release.yml's own tool-set check does.
[[ "${#TOOLS[@]}" -ge 25 ]]
check $? "TOOL_NAMES named ${#TOOLS[@]} tools (>= 25 expected)"

missing=""
undescribed=""
for t in "${TOOLS[@]}"; do
    line="$(grep -E "^  +${t}\.efi +[^ ]" "$OUT" | head -1)"
    if [[ -z "$line" ]]; then
        missing="$missing $t"
    elif [[ -z "$(sed -E "s/^ +${t}\.efi +//" <<< "$line" | tr -d '[:space:]')" ]]; then
        undescribed="$undescribed $t"
    fi
done
[[ -z "$missing" ]]
check $? "all ${#TOOLS[@]} shipped tools are listed${missing:+ -- missing:$missing}"
[[ -z "$undescribed" ]]
check $? "every listed tool has a description${undescribed:+ -- blank:$undescribed}"

# ...and nothing listed that is not shipped. A stale hand-written entry for a
# deleted tool is the same class of defect pointing the other way.
listed_extra=""
while read -r name; do
    [[ -n "$name" ]] || continue
    found=0
    for t in "${TOOLS[@]}"; do [[ "$t" == "$name" ]] && { found=1; break; }; done
    (( found )) || listed_extra="$listed_extra $name"
done < <(sed -nE 's/^  +([a-z0-9-]+)\.efi .*/\1/p' "$OUT")
[[ -z "$listed_extra" ]]
check $? "nothing listed that is not shipped${listed_extra:+ -- extra:$listed_extra}"

# ---------------------------------------------------------------------------
# The licence payload. These are obligations, not prose.
# ---------------------------------------------------------------------------
declare -A OBLIGATION=(
    ["dual-licensed Apache-2.0 OR GPL-2.0-or-later"]="mbedTLS's dual licence"
    ["this[[:space:]]*distribution elects Apache-2.0"]="mbedTLS Apache-2.0 election"
    ["BSD-2-Clause-Patent"]="EDK2's BSD-2-Clause-Patent notice"
)
# One line, so a phrase may wrap; held as a value, as `tr < f | grep -q`
# loses a match to tr's SIGPIPE under pipefail (check-pipefail-sigpipe).
OUT_FLAT=$(tr '\n' ' ' < "$OUT")
for pat in "${!OBLIGATION[@]}"; do
    grep -Eq "$pat" <<< "$OUT_FLAT"
    check $? "carries ${OBLIGATION[$pat]}"
done

# ---------------------------------------------------------------------------
# The drivers: the five the tarball stages, each named once, and no iPXE.
# ---------------------------------------------------------------------------
for d in NetworkCommon.efi UsbCdcEcm.efi UsbCdcNcm.efi UsbRndis.efi RamDiskDxe.efi; do
    n=$(grep -cE "^  ${d//./\\.} +[A-Z]" "$OUT" || true)
    [[ "$n" == 1 ]]
    check $? "lists the shipped driver $d once ($n)"
done
# sshd.conf ships beside sshd.efi; the README says what it is.
for l in "  sshd.conf (beside sshd.efi) lists every setting sshd supports," \
         "  commented out at its default, OpenSSH sshd_config style. Remove"; do
    n=$(grep -cxF -- "$l" "$OUT" || true)
    [[ "$n" == 1 ]]
    check $? "describes the shipped sshd.conf: '$l' ($n)"
done
n=$(grep -ci 'ipxe' "$OUT" || true)
[[ "$n" == 0 ]]
check $? "names no iPXE: the bundle is not shipped ($n)"

# ---------------------------------------------------------------------------
# The sidecars. The tarball ships one JSON5 database per file in share/, and
# a README documenting a SUBSET is how usb-ids.json5 and jedec.json5 went
# unshipped for their entire life: release.yml's staging loop named the PCI
# files only, nothing compared it against what share/ actually holds, and the
# README described the one that was staged -- so the artifact was internally
# consistent and still missing two files that lsusb.efi and memspd.efi look
# for beside themselves. Derive the expectation from share/, never restate it.
# ---------------------------------------------------------------------------
undocumented=""
sidecars=0
for sc in "$PROJECT_DIR"/share/*.json5; do
    [[ -f "$sc" ]] || continue
    sidecars=$((sidecars + 1))
    grep -qF -- "$(basename "$sc")" "$OUT" || undocumented+=" $(basename "$sc")"
done
# A glob that matched nothing would make the loop above vacuous and this test
# pass by finding no counterexample -- the same "empty is not an answer" trap
# release.yml's own tool-set check refuses.
(( sidecars >= 3 )) || undocumented+=" (share/ yielded only $sidecars sidecars)"
[[ -z "$undocumented" ]]
check $? "every share/*.json5 is documented${undocumented:+ -- missing:$undocumented}"

# ---------------------------------------------------------------------------
# Arch and version reach the text they parameterise.
# ---------------------------------------------------------------------------
grep -q 'drivers/x64/' "$OUT"
check $? "names drivers/x64/ for --arch x64"
grep -q '9.9.9' "$OUT"
check $? "carries the version it was given"

"$GEN" --arch aa64 --version 9.9.9 > "$WORK/aa64.txt" 2>/dev/null
grep -q 'drivers/aa64/' "$WORK/aa64.txt" && ! grep -q 'drivers/x64/' "$WORK/aa64.txt"
check $? "--arch aa64 names drivers/aa64/ and not drivers/x64/"

# ---------------------------------------------------------------------------
# The WHOLE file is ASCII, not just the derived tool list. This is read with
# `cat README.txt` at the UEFI Shell, which draws a block per non-ASCII byte --
# which is why the generator carries ASCII_FOLD at all. The fold was applied to
# the generated list only, so the hand-written tail shipped em-dashes.
# ---------------------------------------------------------------------------
# BYTES, not a regex class. `[^ -~\t]` reads \t as a tab under ugrep and as
# the two literals \ and t under GNU grep (which then flags every TAB), and
# `[:print:]` under a UTF-8-aware grep counts an em-dash as one printable
# character -- so the obvious spellings disagree about both the false positive
# and the true one. Deleting the allowed bytes leaves exactly the strays.
strays() { LC_ALL=C tr -d '\11\12\40-\176' < "$1" | wc -c; }

# CONTROL FIRST: a detector's silence is worth nothing until it has been shown
# to speak. If this fixture does not trip it, the assertion below is vacuous.
printf 'plain ascii\n' > "$WORK/ctl-clean.txt"
printf 'an em dash \xe2\x80\x94 here\n' > "$WORK/ctl-dirty.txt"
[[ "$(strays "$WORK/ctl-clean.txt")" -eq 0 && "$(strays "$WORK/ctl-dirty.txt")" -gt 0 ]]
check $? "control: the ASCII check passes clean bytes and fails a non-ASCII one"

stray_bytes="$(strays "$OUT")"
detail=""; [[ "$stray_bytes" -eq 0 ]] || detail=" -- $stray_bytes stray byte(s)"
[[ "$stray_bytes" -eq 0 ]]
check $? "the emitted README is pure ASCII$detail"

test_host_summary "uefi-tools-readme"
