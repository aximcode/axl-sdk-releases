#!/bin/bash
# test-meta: arch=none needs=python3 est=1 local-only=0
# test-ssh-pcap-syns.sh -- lib/ssh-pcap-syns.py, the per-login wire evidence
# behind test-ssh-live-flood-qemu.sh's excuse for a lost login, and
# lib/pcap_tcp.py, the capture reader it shares with upload-gaps.py, against
# synthetic captures (lib/ssh-pcap-syns-cases.py): a lost login's
# retransmitted, unanswered SYNs; a served login beside a lost neighbour; a
# capture that does not reach back to the window; a reused ephemeral port;
# a SYN 8 ms before its window; the capture's clock hours ahead of the
# host's; a stale capture with a late answer (still counted, alignment
# refused); a first SYN that disagrees with the connect; exactly two SYNs;
# NOW_MS `now` taken at the read; a file that is not
# a pcap; and the reader's big-endian, nanosecond and truncated records.
#
# Host-only.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
set -uo pipefail

if python3 -I "$SCRIPT_DIR/lib/ssh-pcap-syns-cases.py"; then
    echo "ssh-pcap-syns: PASS"
    exit 0
fi
echo "ssh-pcap-syns: FAIL"
exit 1
