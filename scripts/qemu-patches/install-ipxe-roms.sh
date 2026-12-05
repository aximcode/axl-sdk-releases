#!/bin/bash
# install-ipxe-roms.sh -- put the distribution's iPXE e1000/e1000e option
# ROMs into a QEMU install, in place of the ones QEMU 10.0.0 bundles.
#
# QEMU 10.0.0's efi-e1000.rom and efi-e1000e.rom carry an iPXE (1.20.1+)
# older than upstream e10a40d41f, which drops below the caller's TPL inside SNP
# calls and wedges an x64 guest's NIC under load (docs/DEBUGGING.md, "Why the
# iPXE ROM"). Every distribution this tree is developed on packages a newer
# iPXE build of the same ROMs:
#
#   Fedora / RHEL / AlmaLinux:  dnf install ipxe-roms-qemu
#                               /usr/share/ipxe/qemu/efi-e1000{,e}.rom
#   Debian / Ubuntu:            apt install ipxe-qemu
#                               /usr/share/qemu/efi-e1000{,e}.rom
#
# Each candidate is JUDGED before it is installed -- by the iPXE version its
# driver carries (test/integration/lib/efi-rom-image.py --ipxe-verdict, the
# judge test-qemu-ipxe-rom.sh uses) -- and the first one judged fixed is
# copied over PREFIX/share/qemu/efi-<nic>.rom atomically (a copy and a
# rename: a QEMU starting meanwhile reads the old ROM or the new one, never
# half of one). Copied, not linked: a package update can move or replace the
# file. None judged fixed is a refusal that names the packages, and nothing
# is changed.
#
# Usage: scripts/qemu-patches/install-ipxe-roms.sh [--from DIR]... PREFIX
#   PREFIX     the QEMU install (its bin/ and share/qemu/), e.g.
#              ~/projects/qemu/install
#   --from DIR look for efi-<nic>.rom in DIR, in the order given, instead of
#              the two distribution directories above
# Run it again after anything that reinstalls share/qemu (`ninja install`).
#
# Exit: 0 installed (or already in place); 1 no fixed ROM found, or the copy
# failed; 2 usage.

set -uo pipefail

JUDGE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/test/integration/lib/efi-rom-image.py"
DIRS=()
while [[ $# -gt 1 && "$1" == --from ]]; do
    DIRS+=("$2")
    shift 2
done
if [[ $# -ne 1 || "$1" == -* ]]; then
    echo "usage: $0 [--from DIR]... PREFIX" >&2
    exit 2
fi
DEST="$1/share/qemu"
(( ${#DIRS[@]} > 0 )) || DIRS=(/usr/share/ipxe/qemu /usr/share/qemu)
if [[ ! -d "$DEST" ]]; then
    echo "install-ipxe-roms: $DEST is not a directory -- PREFIX names the QEMU install (its share/qemu)" >&2
    exit 2
fi

rc=0
for nic in e1000 e1000e; do
    rom="efi-$nic.rom" chosen="" seen=()
    for d in "${DIRS[@]}"; do
        [[ -f "$d/$rom" ]] || continue
        # The install's own ROM is the one being replaced, never a source.
        [[ "$(readlink -f "$d/$rom")" == "$(readlink -f "$DEST/$rom" 2>/dev/null)" ]] && continue
        if ! v=$(python3 -I "$JUDGE" --ipxe-verdict "$d/$rom" 2>&1); then
            seen+=("$d/$rom (cannot judge: $v)")
            continue
        fi
        if [[ "$v" == fixed:* ]]; then
            chosen="$d/$rom"
            break
        fi
        seen+=("$d/$rom ($v)")
    done
    if [[ -z "$chosen" ]]; then
        echo "install-ipxe-roms: no fixed $rom in ${DIRS[*]}${seen[*]:+ -- found: ${seen[*]}}" >&2
        echo "  install the distribution's iPXE ROMs: dnf install ipxe-roms-qemu (Fedora/RHEL/AlmaLinux)" \
             "or apt install ipxe-qemu (Debian/Ubuntu)" >&2
        rc=1
        continue
    fi
    if ! cp --dereference "$chosen" "$DEST/.$rom.new" || ! mv -f "$DEST/.$rom.new" "$DEST/$rom"; then
        rm -f "$DEST/.$rom.new"
        echo "install-ipxe-roms: could not install $chosen as $DEST/$rom" >&2
        rc=1
        continue
    fi
    echo "install-ipxe-roms: $DEST/$rom <- $chosen ($v)"
done
exit "$rc"
