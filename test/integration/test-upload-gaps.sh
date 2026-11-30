#!/bin/bash
# test-meta: arch=none needs=python3 est=1 local-only=0
# test-upload-gaps.sh -- lib/upload-gaps.py, the wire analyser behind
# test-e1000-upload-stall-qemu.sh, against synthetic captures
# (lib/upload-gaps-cases.py): the bulk phase measured backwards from the
# data's end, so the SSH handshake (a 1456-byte KEXINIT included) and the
# teardown's round trips stay out of it; a 1.5 s retransmit stall inside it
# is the gap (the control); signed, wrap-safe sequence arithmetic; uploads
# judged by unique sequence progress, not retransmit-inflated length; a
# short upload reported and failed; a reused ephemeral port read as a new
# connection.
#
# Host-only.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
set -uo pipefail

if python3 -I "$SCRIPT_DIR/lib/upload-gaps-cases.py"; then
    echo "upload-gaps: PASS"
    exit 0
fi
echo "upload-gaps: FAIL"
exit 1
