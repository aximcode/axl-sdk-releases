"""axl-jose through the SDK consumer path: sdk/examples/jose-demo.c compiled
with the staged axl-cc and booted -- JWT sign/verify with a claim policy, a JWK
export/parse round trip, an allow-list rejection, and a round trip of every
algorithm (ES256/ES384/RS256/PS256/HS256). Ported from test-jose-cc-qemu.sh,
which staged a separate TLS SDK because the default one once lacked mbedTLS;
it is always compiled in now, so the shared stage is a TLS SDK. x64 only: the
link path is arch-independent, and the crypto outcomes are covered on both
arches by test-jose-qemu.sh.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from axltest import Case, Guest, case_params, run_case
from axltest.cases import image_case
from axltest.sdk import Build, Sdk

pytestmark = [pytest.mark.arch("x64"), pytest.mark.sdk]

SRC = "sdk/examples/jose-demo.c"


@pytest.fixture(scope="module")
def demo(axl_sdk: Sdk, axl_tree: Path) -> Build:
    b = axl_sdk.compile(axl_tree / SRC, "jose-demo")
    assert b.rc == 0, b.log[-2000:]
    return b


# Every check the demo makes, and its verdict; the minted key (the JWK line)
# is new each run. --release: no teardown verdict.
OK = ["minted an ES256 server key", "signed an ES256 JWT", "verified the JWT (signature + iss/aud/exp/nbf)",
      "read the `sub` claim back from the verified token", "exported the public key as a JWK",
      "re-parsed the JWK (recovered kid + inferred ES256)", "verified the original JWT against the published JWK",
      "rejected the ES256 token under an RS256-only allow-list", "ES256 round-trip", "ES384 round-trip",
      "RS256 round-trip", "PS256 round-trip", "HS256 round-trip"]
CASES = [image_case("demo", "jose-demo.efi", stderr="", verdict=None, absent=("[FAIL]",),
                    lines=("axl-jose demo", *(f"  [ok] {c}" for c in OK), "       authenticated subject: admin",
                           "jose-demo: all checks passed"))]


@pytest.mark.guest("plain")
@case_params(CASES)
def test_jose_demo(guest: Guest, demo: Build, case: Case) -> None:
    guest.stage(demo.efi)
    run_case(guest, case, CASES)
