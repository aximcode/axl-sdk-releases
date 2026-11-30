#!/bin/bash
# test-meta: arch=none needs=rpmbuild,rpmsign,rpmkeys,gpg est=60 local-only=0
# test-sign-rpm.sh -- scripts/sign-rpm.sh signs .rpm files so that they verify
# against the public key users import, and refuses everything else by name.
#
# The release signs its .rpm with it (rpm 6 / Fedora 45 refuses an unsigned
# one); test-packages.sh then installs packages it signed on Fedora. This
# holds the script's own contract on the host, with throwaway keys: a signed
# file verifies against --public; a file that would NOT verify against the
# key users import (a secret that drifted from packaging/RPM-GPG-KEY-axl-sdk)
# is a failure, not a quiet success; a missing key, a wrong passphrase or a
# key file with two secret keys is refused; and the caller's own GnuPG home
# is never written.
#
# Usage: ./test/integration/test-sign-rpm.sh
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/common-test.sh"
set +e
set -uo pipefail

SIGN="$PROJECT_DIR/scripts/sign-rpm.sh"
TMP="$(mktemp -d -t axl-sign-rpm.XXXXXXXX)"; axl_trap_exit 'rm -rf "$TMP"'

want() {
    if [[ "$2" == "$3" ]]; then test_host_pass "$1"
    else test_host_fail "$1: got
$2
want
$3"; fi
}

# keygen NAME PASSPHRASE -- a throwaway RSA key in its own GnuPG home:
# $TMP/NAME.priv (armored secret) and $TMP/NAME.pub (armored public).
keygen() {
    local h="$TMP/gpg-$1"
    mkdir -m 0700 "$h"
    GNUPGHOME="$h" gpg --batch --pinentry-mode loopback --passphrase "$2" \
        --quick-gen-key "axl-sdk test $1 <$1@invalid>" rsa2048 sign 1d > /dev/null 2>&1 || return 1
    GNUPGHOME="$h" gpg --batch --pinentry-mode loopback --passphrase "$2" \
        --armor --export-secret-keys > "$TMP/$1.priv" 2>/dev/null || return 1
    GNUPGHOME="$h" gpg --batch --armor --export > "$TMP/$1.pub" 2>/dev/null
}
# fixture NAME -- a fresh, unsigned noarch .rpm at $TMP/NAME.rpm.
fixture() {
    local top="$TMP/top-$1"
    mkdir -p "$top/SPECS"
    printf 'Name: axl-sign-%s\nVersion: 1\nRelease: 1\nSummary: t\nLicense: Apache-2.0\nBuildArch: noarch\n%%description\nt\n%%files\n' \
        "$1" > "$top/SPECS/t.spec"
    rpmbuild --define "_topdir $top" -bb "$top/SPECS/t.spec" > "$top/log" 2>&1 || return 1
    cp "$(find "$top/RPMS" -name '*.rpm' | head -1)" "$TMP/$1.rpm"
}
# checksig FILE PUB -- rpmkeys' verdict on FILE with only PUB imported.
checksig() {
    local db; db="$(mktemp -d "$TMP/db.XXXXXX")"
    rpmkeys --define "_dbpath $db" --import "$2" 2>/dev/null
    rpmkeys --define "_dbpath $db" --checksig "$1" 2>&1 | sed "s|$TMP/||"
}
run() {   # run ENV... -- sign-rpm.sh's output and exit status
    local o r
    o=$(env "$@" 2>&1); r=$?
    printf '%s\nrc=%s' "$(sed "s|$TMP/||g" <<< "$o")" "$r"
}

echo "=== sign-rpm.sh ==="
keygen a pw-a && keygen b pw-b || { test_host_fail "could not make the throwaway keys"; test_host_summary "sign-rpm"; exit 1; }
for n in ok drift nokey badpass two home; do
    fixture "$n" || { test_host_fail "could not build fixture $n"; test_host_summary "sign-rpm"; exit 1; }
done

# The control: an unsigned fixture does NOT verify, so a pass below is the
# signature's doing.
want "control: an unsigned package carries digests and no signature" \
    "$(checksig "$TMP/ok.rpm" "$TMP/a.pub")" "ok.rpm: digests OK"
want "signs a package, which then verifies against the public key" \
    "$(run AXL_RPM_SIGNING_KEY="$(cat "$TMP/a.priv")" AXL_RPM_SIGNING_PASSPHRASE=pw-a \
        "$SIGN" --public "$TMP/a.pub" "$TMP/ok.rpm")" \
    "sign-rpm: ok.rpm: signed, verifies against a.pub
rc=0"
want "...as rpmkeys sees it, with only that public key" \
    "$(checksig "$TMP/ok.rpm" "$TMP/a.pub")" "ok.rpm: digests signatures OK"

# Signed with key a, checked against b's public key -- a release secret that
# drifted from the committed key: a failure, naming the file.
o=$(run AXL_RPM_SIGNING_KEY="$(cat "$TMP/a.priv")" AXL_RPM_SIGNING_PASSPHRASE=pw-a \
        "$SIGN" --public "$TMP/b.pub" "$TMP/drift.rpm")
want "a signature that does not verify against --public fails (1), naming the file" \
    "$(grep -c '^sign-rpm: drift.rpm does not verify against b.pub: ' <<< "$o") $(tail -1 <<< "$o")" "1 rc=1"

want "no AXL_RPM_SIGNING_KEY is refused (2), by name" \
    "$(run -u AXL_RPM_SIGNING_KEY "$SIGN" --public "$TMP/a.pub" "$TMP/nokey.rpm")" \
    "sign-rpm: AXL_RPM_SIGNING_KEY is not set (the armored private key)
rc=2"
o=$(run AXL_RPM_SIGNING_KEY="$(cat "$TMP/a.priv")" AXL_RPM_SIGNING_PASSPHRASE=wrong \
        "$SIGN" --public "$TMP/a.pub" "$TMP/badpass.rpm")
# gpg's own reason, not merely a failure: an rpmsign that could not run gpg
# at all (Ubuntu's %__gpg names a /usr/bin/gpg2 it does not ship) also fails.
want "a wrong passphrase fails (1): rpmsign could not sign, and gpg says why" \
    "$(grep -c '^sign-rpm: badpass.rpm: rpmsign failed' <<< "$o") $(grep -q 'Bad passphrase' <<< "$o" && echo said) $(tail -1 <<< "$o")" "1 said rc=1"
want "...and leaves the package unsigned" \
    "$(checksig "$TMP/badpass.rpm" "$TMP/a.pub")" "badpass.rpm: digests OK"
o=$(run AXL_RPM_SIGNING_KEY="$(cat "$TMP/a.priv" "$TMP/b.priv")" AXL_RPM_SIGNING_PASSPHRASE=pw-a \
        "$SIGN" --public "$TMP/a.pub" "$TMP/two.rpm")
want "a key file holding two secret keys is refused (2), not signed with a guess" \
    "$(grep -c 'must hold exactly one secret key (found 2)' <<< "$o") $(tail -1 <<< "$o")" "1 rc=2"

# The caller's GnuPG home: a private one is used, this one is never written.
mkdir -m 0700 "$TMP/callers-gnupg"
run GNUPGHOME="$TMP/callers-gnupg" AXL_RPM_SIGNING_KEY="$(cat "$TMP/a.priv")" AXL_RPM_SIGNING_PASSPHRASE=pw-a \
    "$SIGN" --public "$TMP/a.pub" "$TMP/home.rpm" > "$TMP/home.out"
want "the caller's GNUPGHOME is left empty (and the package was signed: the control)" \
    "$(find "$TMP/callers-gnupg" -mindepth 1 | wc -l | tr -d ' ') $(tail -1 "$TMP/home.out")" "0 rc=0"


# THE RELEASE'S RUNNER: release.yml signs on GitHub's ubuntu-latest, whose
# rpm and gpg are not this host's -- Ubuntu's rpm macros name %__gpg
# /usr/bin/gpg2, which Ubuntu 24.04 does not ship, so a script that leaned on
# that default signed here and failed there, at the tag. So it runs once more
# inside ubuntu:24.04 with that image's own rpm and gnupg: a throwaway key,
# a package built there, signed by this script, verified by its check.
if ! command -v podman > /dev/null 2>&1; then
    echo "  SKIP: signs on ubuntu:24.04, the release runner's distribution (no podman)"
else
    # shellcheck source=/dev/null
    source "$SCRIPT_DIR/lib/podman-run.sh"
    podman_owned_init
    axl_trap_exit 'podman_owned_cleanup; rm -rf "$TMP"'
    podman_owned_run "$TMP/ubuntu.log" -v "$PROJECT_DIR/scripts:/src/scripts:ro" \
        docker.io/library/ubuntu:24.04 bash -c "$(cat "$PROJECT_DIR/scripts/container-pkg.sh")
pkg_install rpm gnupg
set -e
export GNUPGHOME=/tmp/g; mkdir -m 0700 \$GNUPGHOME
gpg --batch --pinentry-mode loopback --passphrase pw --quick-gen-key 'u <u@invalid>' rsa2048 sign 1d 2>/dev/null
gpg --batch --pinentry-mode loopback --passphrase pw --armor --export-secret-keys > /tmp/priv 2>/dev/null
gpg --batch --armor --export > /tmp/pub
unset GNUPGHOME
mkdir -p /tmp/top/SPECS
printf 'Name: axl-sign-u\nVersion: 1\nRelease: 1\nSummary: t\nLicense: Apache-2.0\nBuildArch: noarch\n%%description\nt\n%%files\n' > /tmp/top/SPECS/t.spec
rpmbuild --define '_topdir /tmp/top' -bb /tmp/top/SPECS/t.spec > /dev/null 2>&1
cp /tmp/top/RPMS/noarch/*.rpm /tmp/u.rpm
AXL_RPM_SIGNING_KEY=\"\$(cat /tmp/priv)\" AXL_RPM_SIGNING_PASSPHRASE=pw bash /src/scripts/sign-rpm.sh --public /tmp/pub /tmp/u.rpm"
    urc=$?
    if grep -q AXL-PKG-FAIL "$TMP/ubuntu.log"; then
        test_host_fail "signs on ubuntu:24.04: the image could not install rpm and gnupg (mirror or network -- AXL-PKG-FAIL)"
    else
        want "signs on ubuntu:24.04, the release runner's distribution, with its own rpm and gpg" \
            "$(grep '^sign-rpm: ' "$TMP/ubuntu.log") rc=$urc" \
            "sign-rpm: u.rpm: signed, verifies against pub rc=0"
    fi
    [[ $urc -eq 0 ]] || sed 's/^/      /' "$TMP/ubuntu.log" | tail -8
fi

test_host_summary "sign-rpm"
