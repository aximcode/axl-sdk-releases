# shellcheck shell=bash
# pkg-outage.sh -- is a container arm's package-install failure the MIRROR's,
# with nothing of AXL's judged against it? Sourced by test-consumer-install.sh;
# tested against fixture logs by test-pkg-outage-verdict.sh.
#
# pkg_outage_unjudged <log> -- exit 0 when the arm's log (its raw container
# output, scripts/container-pkg.sh's lines at column 0) has an AXL-PKG-FAIL
# marker whose cause is the WALL CLOCK -- `(timed out after Ns)`, the mirror
# not answering -- and no failure line BEFORE it. Exit 1 otherwise: no marker,
# a package manager that exited with an error (`(exit N)`, a 404, a bad repo),
# one killed by something else (`(killed, exit 137)`), or an arm that had
# already failed an AXL check before the install that timed out. The last is
# not hypothetical: the debian and fedora arms run `pkg_install python3` AFTER
# their axl-cc / axl-c++ assertions, which record a failure and carry on, so a
# real compile failure followed by a mirror timeout must stay a FAIL.
#
# What it trusts: that an install which stalls means the MIRROR stalled. The
# debian and fedora arms install python3 after install.sh and every axl
# command; anything AXL left behind that made that install hang (a held
# package-manager lock, a binary on the $HOME/.local/bin-first PATH the
# package manager calls) would read UNJUDGED. Nothing does today --
# install.sh writes only under $HOME -- and the retry and the release
# suite's lone re-run would hang the same way, never certifying it.
#
# A failure line is what the arms print: `FAIL...`, `  FAIL ...`,
# `PRECONDITION-FAIL: ...`. Only the FIRST marker counts -- the install the
# arm exited on.
pkg_outage_unjudged() {
    awk '
        !m && /^AXL-PKG-FAIL:/ { m = 1; ok = !f && ($0 ~ /\(timed out after [0-9][0-9]*s\)$/); exit }
        /^[[:space:]]*(PRECONDITION-)?FAIL[: ]/ { f = 1 }
        END { exit !(m && ok) }
    ' "$1"
}
