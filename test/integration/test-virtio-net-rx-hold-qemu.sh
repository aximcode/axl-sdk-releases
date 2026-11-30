#!/bin/bash
# test-meta: arch=aa64 needs=ssh,python3,jq est=45 local-only=0 builds=ssh-server-selftest guest=standard
# test-virtio-net-rx-hold-qemu.sh -- what QEMU's net layer holds for an
# aarch64 guest's virtio-net while its rx ring is full must be BOUNDED, so a
# fresh frame after a burst reaches the guest in about a second, not after
# the burst's whole tail.
#
# THE DEFECT IS QEMU'S, and the fix is a patch carried on the build this
# runs on (scripts/qemu-patches/0004-virtio-net-bound-the-rx-hold.patch; the
# why is also in docs/DEBUGGING.md, "Locally carried QEMU patches"). Unlike
# e1000 before 0003, virtio-net never DROPS a frame its ring has no buffer
# for: virtio_net_receive returns 0 and the net layer holds it -- up to its
# default cap of 10000 frames. AAVMF's MNP takes ONE frame per 10 ms poll
# when idle, 100 frames/s, so a guest that drains slower than its peer sends
# builds a standing queue up to 100 s deep. The axlvmpool service saw it as
# a restored AARCH64 guest deaf for ~230 s after test-http-rebind-storm's
# connects (slirp retransmits every half-open SYN into it; the agent's /info
# queued behind them). 0004 gives virtio-net's queues 0003's bound: at
# VIRTIO_NET_RX_HOLD_MAX frames the net layer drops the OLDEST held one,
# counted in the device's x-rx-hold-drops.
#
# WHAT IS CHECKED is the e1000 test's body (lib/nic-rx-hold-lib.sh, whose
# reasons are in test-e1000-upload-stall-qemu.sh's header), read for this NIC:
#   - paced uploads (32 and 64 KiB bursts) drop NO frame at the bound and
#     open no send gap: the bound sits behind the 64 rx buffers VirtioNetDxe
#     keeps posted (VNET_MAX_PENDING), and must not cost an upload a
#     retransmit. (Those 64 take slirp's whole burst, ~45 segments, so
#     these checks would pass at any bound: they guard the uploads, they
#     do not choose the bound -- the control and the rounds below test it);
#   - the counter's control: a 2000-datagram burst raises it;
#   - the DEFECT's witness, three rounds: guest paused, a burst far past
#     ring plus bound, a connection's SYN queued behind it, guest resumed --
#     the SSH banner within FRESH_MAX_MS of the resume. Unbounded, the SYN
#     waits behind the whole 2000-frame burst (~20 s at 100 frames/s, past
#     banner_read's 10 s); bounded, behind the ring and the bound alone.
#
# THE GUEST is the pool's AARCH64 `standard` class (virtio-net-pci, as every
# booted aarch64 test); booted, the harness's default, pinned below. What the
# guest's QEMU really runs is checked, not assumed (/proc/<pid>/exe lists the
# patch's trace event virtio_net_rx_no_buffers_queued, its net0 is a
# virtio-net-pci). STOCK QEMU SKIPS, LOUDLY.
#
# VIRTIO_NET_HOLD_TEST_FORCE=1 runs it on a QEMU without the patch, announced:
# the RED half of its test-first proof. Expect FAIL there -- the banner
# rounds, and every drop check as unread.
#
# Usage: ./test/integration/test-virtio-net-rx-hold-qemu.sh [--arch AARCH64]

HOSTILE_SUMMARY="virtio-net rx hold"
HOSTILE_SCENARIOS="paced-upload"
# Four 1 MiB uploads, the counter's control and three burst-then-connect
# rounds: ~15 s bounded (31 s booted in all, TCG); unbounded, each round
# waits out banner_read's 10 s, ~45 s, which must still reach its verdict.
declare -A HOSTILE_BUDGET=([paced-upload]=60)

NIC_ARCH=AARCH64
NIC_DEVICE=virtio-net-pci
NIC_QOM_TYPE=virtio-net-pci
NIC_COUNTER_QOM=/virtio-backend     # the VirtIONet behind the PCI proxy
NIC_PATCH=0004-virtio-net-bound-the-rx-hold.patch
NIC_PATCH_EVENT=virtio_net_rx_no_buffers_queued
NIC_STOCK_EVENT=virtio_net_announce_notify
NIC_FORCE_VAR=VIRTIO_NET_HOLD_TEST_FORCE
NIC_WANT="a virtio-net-pci"
nic_guest_ok() {
    [[ "$1" == virtio-net-pci,* ]]
}

source "$(dirname "$0")/lib/nic-rx-hold-lib.sh"
