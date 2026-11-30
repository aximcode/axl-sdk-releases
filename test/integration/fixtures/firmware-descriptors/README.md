# Vendored: firmware-descriptor and firmware-volume golden fixtures

Copied from axlvmpool's `tests/fixtures/firmware-descriptors/` and
`tests/fixtures/firmware-volumes/` at commit 02c080b (its DESIGN items 101 and 102;
unchanged since), unmodified apart from this README. That repository is
canonical: a change is made there first and copied here, so axl-sdk's
`find_firmware` (scripts/axl-firmware-select.py) and axlvmpool's discovery
pick the same firmware for booted and pooled guests.

`expected-picks.txt` and `../firmware-volumes/expected-drivers.txt` state the
format and the rule. test/integration/test-firmware-select.sh checks every
line of both against axl-firmware-select.py.
