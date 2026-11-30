#!/bin/bash
# test-meta: arch=x64 needs=ssh,python3,jq est=50 local-only=0 builds=ssh-server-selftest guest=standard
# test-e1000-upload-stall-qemu.sh -- a paced upload into an x64 guest must not
# stall on QEMU's e1000 dropping frames the guest had no buffer for.
#
# THE GUEST. The pool's X64 `standard` class is e1000 with QEMU's iPXE ROM
# (test/pool/classes.toml, --nic-model e1000, to match booted tests), so this
# leases it like any ssh suite; booted (no pool), the harness's X64 NIC is the
# same e1000, pinned below. The capture works on both: test_add_net_dump puts
# filter-dump on the leased guest's net0 over QMP. What the test checks, not
# assumes, is what the guest's QEMU really is (THE GUEST'S QEMU below).
#
# THE DEFECT IS QEMU'S, and the fix is a patch carried on the build this
# runs on (scripts/qemu-patches/0003-e1000-keep-frame-queued-on-full-rx-ring.patch;
# the why is also in docs/DEBUGGING.md, "Locally carried QEMU patches"). Stock QEMU
# 10.0.0's e1000 returns -1 when the guest's rx ring has no free descriptor,
# which the net layer reads as CONSUMED: the frame is gone. iPXE's e1000
# option ROM, the driver OVMF binds on an x64 test guest, posts 8 rx
# descriptors; slirp delivers a host->guest burst of 13-23 segments, the rest
# are dropped, and slirp's TCP (Reno, no SACK) recovers each extra loss by a
# retransmit timeout. Measured: a 1 MiB upload paced at 32 KiB every 50 ms
# into sshd's `sink` showed 14-15 retransmits and ONE gap of ~1.5 s between
# data segments, every run; patched (the frame kept queued, as e1000e does),
# 0 retransmits and no gap over ~60 ms. Unpaced, both are fast: the stall
# needs the ring to drain between bursts.
#
# THE BOUND, measured at the wire: no two consecutive host->guest data
# segments in the upload's BULK PHASE more than GAP_MAX_MS apart (QEMU's
# filter-dump capture, read by lib/upload-gaps.py, which leaves out the SSH
# handshake and teardown). The capture holds slirp's SEND times -- the filter
# stamps a frame before the NIC's queue, so a dropped frame is still in it
# and a retransmit timeout is a gap in what slirp sends. The pacer's own gaps are
# ~50 ms and slirp's minimum retransmit timeout is 1 s, so 300 ms sits clear
# of both. Wall time against the pacer is printed, not bounded: the stall
# overlaps time the pacer spends anyway (stock ~2.0 s, patched ~1.75 s against
# a 1.6 s pacer), so a factor loose enough for load would not see it.
#
# LOAD IS NOT A VERDICT -- BUT ONLY LOAD THAT COULD EXPLAIN THE MISS. Starved
# of CPU, QEMU can open a gap too. The witness is test-net-latency-qemu.sh's
# reading -- how long the guest's QEMU threads waited for a CPU over each
# upload (thread_run_delays) -- but taken as the LARGEST ONE THREAD's growth
# (run_delay_window_max_ms), not the sum: the gap is one wall-clock interval,
# and four threads kept waiting 300 ms each sum to 1200 ms without any of
# them losing more than 300 ms of it. Over the whole upload, not the gap
# alone: the capture's clock (QEMU's virtual clock from a whole-second start)
# cannot be aligned to the host's readings that finely. NOT its fixed AXL_STARVE_MAX_MS
# (50 ms) limit: an upload is a ~2 s window, and on a loaded box that waits
# well over 50 ms nearly every time (200 and 986 ms measured beside a 55 ms
# gap), which would excuse anything. Instead a gap miss is UNJUDGED (exit 77,
# which lib/run-one.sh retries; an UNJUDGED-CHECK line, counted by the
# hostile library apart from passes and failures) only when THAT upload's
# largest single-thread wait is at least the gap's excess over the bound
# (gap - GAP_MAX_MS): starvation alone could account for it. A 1.5 s
# retransmit stall beside 200 ms of waiting FAILs, and so does one beside four
# threads of 300 ms. So does a miss whose wait was not measured, and any
# functional failure (the upload's hash). The rule is checked against fixed
# figures before booting (starvation_explains). The witness does not see the
# host-side pacer or ssh(1) starved alone.
#
# STOCK QEMU SKIPS, LOUDLY. The patch adds the trace event
# e1000_receiver_no_buffers_queued; `qemu -trace help` lists it only on a
# patched build. The listing is checked to work first (it must list stock's
# e1000_receiver_overrun): a QEMU that cannot list its events is a FAIL, not
# a SKIP. Asked of the QEMU a BOOTED run would start (TEST_QEMU_BIN), so a
# booted run on stock QEMU skips without booting; and, once the guest is up,
# of the binary its QEMU process is ACTUALLY running (/proc/<pid>/exe, which
# still runs a binary since replaced on disk) -- a leased guest started
# before the patched QEMU was installed keeps the old one until the pool
# restarts it. The guest's command line must also show the e1000 (with its
# option ROM): a NIC that never had the defect would pass the bound by
# construction. So it runs wherever the patched QEMU is the guest's, and
# skips everywhere else (another developer's box, a stock CI image).
#
# THE HOLD IS BOUNDED (E1000_RX_HOLD_MAX in the patch): past it the net layer
# drops the OLDEST held frame, and a drop there is invisible on the wire
# capture (the filter stamps frames before the queue) and to the guest (no
# MPC). The patch counts them in the e1000's QOM property x-rx-hold-drops,
# read over QMP before and after each upload: every upload must drop NONE --
# the bound must hold the bursts the hold exists for. Uploads are paced in
# 32 KiB chunks (~23 segments a burst) and in 64 KiB chunks (~45; the bound
# of 32 dropped 4-5 frames of each and stalled 1-1.5 s). The counter's own
# control, after the uploads: a UDP burst through a forward to a port
# nothing reads, far past ring plus bound, must raise it -- a counter that
# cannot rise would pass "no drops" by construction. Then the bound's drop
# POLICY, three rounds: with the guest PAUSED (QMP stop), a burst fills the
# hold, slirp reads every datagram of it (its host socket's queue in
# /proc/net/udp reads empty), a new connection's SYN is queued behind it
# (`info usernet` shows it SYN_SENT), and the guest resumes; the SSH banner
# must come within FRESH_MAX_MS of the resume. Paused, nothing drains, so
# the SYN meets a full hold every round and nothing arrives after it.
# Dropping the oldest keeps the SYN (measured 621-657 ms, the bound's
# drain, every round); dropping the new frame loses it to slirp's SYN
# retransmits (measured 6071-6080 ms, every round). Each round's misses --
# the banner, and its own control (read, queued, overflowed) -- are judged
# like the upload gaps: UNJUDGED when the guest's QEMU waited for a CPU
# enough to explain them, FAIL otherwise. A QEMU whose patch predates the
# counter (no x-rx-hold-drops) FAILs: it cannot be judged.
#
# E1000_STALL_TEST_FORCE=1 runs it on a QEMU without the patch, announced:
# how the bound was shown to FAIL on stock 10.0.0 (the RED half of its
# test-first proof). Expect FAIL there.
#
# THE BODY is lib/nic-rx-hold-lib.sh, shared with
# test-virtio-net-rx-hold-qemu.sh (AARCH64, patch 0004): this file names
# the NIC, its patch and how a guest's NIC is checked.
#
# Usage: ./test/integration/test-e1000-upload-stall-qemu.sh [--arch X64]

HOSTILE_SUMMARY="e1000 upload stall"
HOSTILE_SCENARIOS="paced-upload"
# Four 1 MiB uploads at 0.8-1.6 s of pacing each (~2 s apiece patched,
# ~2.5 s stalled), the counter's control (~2 s) and three burst-then-connect
# rounds (~1.8 s each with the bound dropping the oldest, ~7 s each when it
# drops the new frame): ~16 s passing, ~36 s on the failing policy, which
# must still reach its verdict before the fixture's deadline.
declare -A HOSTILE_BUDGET=([paced-upload]=45)

# The NIC: e1000 with QEMU's iPXE option ROM -- no romfile=, because iPXE's
# ROM is the driver that posts 8 descriptors (lib/nic-rx-hold-lib.sh).
NIC_ARCH=X64
NIC_DEVICE=e1000
NIC_QOM_TYPE=e1000
NIC_COUNTER_QOM=""
NIC_PATCH=0003-e1000-keep-frame-queued-on-full-rx-ring.patch
NIC_PATCH_EVENT=e1000_receiver_no_buffers_queued
NIC_STOCK_EVENT=e1000_receiver_overrun
NIC_FORCE_VAR=E1000_STALL_TEST_FORCE
NIC_WANT="an e1000 with its option ROM"
nic_guest_ok() {
    [[ "$1" == e1000,* && "$1" != *romfile=* ]]
}

source "$(dirname "$0")/lib/nic-rx-hold-lib.sh"
