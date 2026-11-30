#!/bin/bash
# sign-rpm.sh -- sign .rpm files in place, then prove each signature verifies
# against the PUBLIC key users import.
#
# Usage:
#   scripts/sign-rpm.sh --public KEYFILE FILE.rpm...
#
#   AXL_RPM_SIGNING_KEY         the armored PRIVATE key (required)
#   AXL_RPM_SIGNING_PASSPHRASE  its passphrase (empty: the key has none)
#   --public KEYFILE            the armored public key users import
#                               (packaging/RPM-GPG-KEY-axl-sdk for a release)
#
# WHY. rpm 6 (Fedora 45, and the RHEL that follows it) refuses an unsigned
# package by default -- `rpm -U` and `dnf install ./x.rpm` alike: "does not
# verify: no signature". So the release signs its .rpm, and a user imports
# packaging/RPM-GPG-KEY-axl-sdk once (README). This is the one copy of how:
# release.yml runs it with the release key from its secrets, and
# test-packages.sh with a throwaway key, so the test installs packages signed
# exactly the way a release's are.
#
# VERIFIED AGAINST --public, not against the key it signed with: a secret that
# drifted from the committed public key would otherwise publish packages no
# user can verify, and say nothing. Each file is checked with rpmkeys in a
# private rpm database holding only that key.
#
# Nothing touches the caller's ~/.gnupg or rpm database: a private GNUPGHOME
# and a private dbpath, removed on exit. The passphrase goes to gpg through a
# mode-0600 file in that directory (loopback pinentry), never on a command
# line.
#
# Exit: 0 every file signed and verified; 1 a file failed to sign or verify
# (named); 2 usage, a missing tool, or a key that cannot be imported.
set -euo pipefail
# shellcheck source=axl-trap.sh
source "$(dirname "${BASH_SOURCE[0]}")/axl-trap.sh"

die()  { echo "sign-rpm: $*" >&2; exit 2; }
fail() { echo "sign-rpm: $*" >&2; exit 1; }

PUB=""
case "${1:-}" in
    --public) PUB="${2:-}"; shift 2 2>/dev/null || die "--public needs a key file" ;;
    -h|--help) sed -n '2,32p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
esac
[[ -n "$PUB" ]] || die "usage: sign-rpm.sh --public KEYFILE FILE.rpm..."
[[ -r "$PUB" ]] || die "--public $PUB: cannot read it"
[[ $# -gt 0 ]] || die "no .rpm files given"
[[ -n "${AXL_RPM_SIGNING_KEY:-}" ]] || die "AXL_RPM_SIGNING_KEY is not set (the armored private key)"
for t in gpg rpmsign rpmkeys; do
    command -v "$t" >/dev/null 2>&1 || die "$t is not installed"
done
for f in "$@"; do
    [[ -f "$f" ]] || die "$f: no such file"
done

WORK="$(mktemp -d)"
# The gpg-agent the import starts is stopped first, so nothing is left
# holding the key once its home is gone.
axl_trap_cleanup 'gpgconf --homedir "$WORK/gnupg" --kill gpg-agent > /dev/null 2>&1; rm -rf "$WORK"'
chmod 0700 "$WORK"
export GNUPGHOME="$WORK/gnupg"
mkdir -m 0700 "$GNUPGHOME"
PASSFILE="$WORK/pass"
( umask 077; printf '%s' "${AXL_RPM_SIGNING_PASSPHRASE:-}" > "$PASSFILE" )

# The secret key's fingerprint, read back from what gpg imported: rpmsign
# names its key by it, so a key file holding several keys signs with the one
# that is a SECRET key, never a guess.
if ! out=$(gpg --batch --pinentry-mode loopback --passphrase-file "$PASSFILE" \
        --import <<< "$AXL_RPM_SIGNING_KEY" 2>&1); then
    die "the signing key could not be imported: $out"
fi
mapfile -t fprs < <(gpg --batch --with-colons --list-secret-keys 2>/dev/null \
    | awk -F: '$1 == "sec" {want = 1; next} want && $1 == "fpr" {print $10; want = 0}')
[[ ${#fprs[@]} -eq 1 ]] \
    || die "AXL_RPM_SIGNING_KEY must hold exactly one secret key (found ${#fprs[@]})"

for f in "$@"; do
    # %__gpg named explicitly: Ubuntu's rpm macros default it to
    # /usr/bin/gpg2, which Ubuntu 24.04 (GitHub's ubuntu-latest, where the
    # release signs) does not ship -- rpmsign then cannot exec gpg at all.
    if ! out=$(rpmsign --addsign \
            --define "__gpg $(command -v gpg)" \
            --define "_gpg_name ${fprs[0]}" \
            --define "_gpg_path $GNUPGHOME" \
            --define "_gpg_sign_cmd_extra_args --batch --pinentry-mode loopback --passphrase-file $PASSFILE" \
            "$f" 2>&1); then
        fail "$f: rpmsign failed: $out"
    fi
done

# Verify as a user would: only the PUBLIC key, in an rpm database of its own.
DB="$WORK/rpmdb"; mkdir "$DB"
rpmkeys --define "_dbpath $DB" --import "$PUB" 2>/dev/null \
    || die "--public $PUB: rpmkeys cannot import it"
rc=0
for f in "$@"; do
    out=$(rpmkeys --define "_dbpath $DB" --checksig "$f" 2>&1) || true
    if [[ "$out" == *"signatures OK"* ]]; then
        echo "sign-rpm: $(basename "$f"): signed, verifies against $(basename "$PUB")"
    else
        echo "sign-rpm: $f does not verify against $PUB: $out" >&2
        rc=1
    fi
done
exit "$rc"
