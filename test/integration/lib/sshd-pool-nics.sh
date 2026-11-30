#!/bin/bash
# sshd-pool-nics.sh -- the NIC set of each off-network sshd boot, ONE copy,
# for both ways it runs (P6 slice 5; axlvmpool DESIGN item 99):
#
#   booted   the QEMU arguments sshd_boot adds (SSHD_NET);
#   pooled   none: the boot's class in axlvmpool.toml (sshd_<test>_<boot>)
#            IS this set, and sshd_boot leases it (SSHD_POOL_CLASS).
#
# test-sshd-pool-nics.sh holds every class's `nics` (per arch) equal to what
# sshd_boot_nics spells here, so the two cannot drift.
#
# sshd_boot_nics CLASS -- set SSHD_NIC_ARGS (the booted NIC arguments) and
# SSHD_POOL_CLASS=CLASS. It reads, as its callers set them:
#   LD_XLD   lib/linkdown-lib.sh's x-link-down prefix ("x-link-down=on," or
#            empty): a NIC the boot has link-DOWN carries it;
#   E1000    lib/e1000-lib.sh's extracted driver (set on X64 alone): the
#            boots with a forwarded e1000 have it only then.
# @HOSTFWD@ marks the NIC sshd is reached on: sshd_boot puts its hostfwd
# there (booted) or reads the lease's forward of guest port 22 (pooled).
# Unknown CLASS: status 2, said.

sshd_boot_nics() {
    SSHD_POOL_CLASS="$1"
    SSHD_NIC_ARGS=()
    case "$1" in
        sshd_start_two)
            SSHD_NIC_ARGS=(-device "virtio-net-pci,netdev=net0,mac=52:54:00:12:00:01,romfile="
                           -netdev "user,id=net0@HOSTFWD@"
                           -device "virtio-net-pci,netdev=n1,mac=52:54:00:12:00:02,romfile="
                           -netdev "user,id=n1,net=10.0.3.0/24,dhcpstart=10.0.3.15") ;;
        sshd_start_race)
            SSHD_NIC_ARGS=(-device "virtio-net-pci,netdev=net0,mac=52:54:00:12:00:11,romfile="
                           -netdev "user,id=net0@HOSTFWD@"
                           -device "virtio-net-pci,netdev=n1,mac=52:54:00:12:00:12,romfile="
                           -netdev "user,id=n1,net=10.0.3.0/24,dhcpstart=10.0.3.15") ;;
        sshd_nonet_linkdown)
            SSHD_NIC_ARGS=(-device "virtio-net-pci,netdev=n0,mac=52:54:00:aa:00:00,${LD_XLD:-}romfile="
                           -netdev "user,id=n0,net=10.10.0.0/24"
                           -device "virtio-net-pci,netdev=net0,mac=52:54:00:bb:00:01,romfile="
                           -netdev "user,id=net0@HOSTFWD@") ;;
        sshd_nonet_alldown)
            SSHD_NIC_ARGS=(-device "virtio-net-pci,netdev=n0,mac=52:54:00:aa:00:00,${LD_XLD:-}romfile="
                           -netdev "user,id=n0"
                           -device "virtio-net-pci,netdev=n1,mac=52:54:00:aa:00:01,${LD_XLD:-}romfile="
                           -netdev "user,id=n1") ;;
        sshd_nonet_nonic)
            SSHD_NIC_ARGS=(-device "e1000,netdev=n0,romfile=" -netdev "user,id=n0") ;;
        sshd_nolease)
            local k
            for k in 3 4; do
                SSHD_NIC_ARGS+=(-device "virtio-net-pci,netdev=net$k,mac=52:54:00:12:00:0$k,romfile="
                                -netdev "hubport,id=net$k,hubid=$((4 + k))")
            done ;;
        sshd_sweep_linkdown)
            SSHD_NIC_ARGS=(-device "virtio-net-pci,netdev=n0,mac=52:54:00:aa:00:00,${LD_XLD:-}romfile="
                           -netdev "user,id=n0,net=10.10.0.0/24")
            [[ -n "${E1000:-}" ]] && SSHD_NIC_ARGS+=(-device "e1000,netdev=net0,mac=52:54:00:ee:00:01,romfile="
                                                     -netdev "user,id=net0@HOSTFWD@") ;;
        sshd_sweep_nolease)
            SSHD_NIC_ARGS=(-device "virtio-net-pci,netdev=n0,mac=52:54:00:12:00:03,romfile="
                           -netdev "hubport,id=n0,hubid=7")
            [[ -n "${E1000:-}" ]] && SSHD_NIC_ARGS+=(-device "e1000,netdev=net0,mac=52:54:00:ee:00:01,romfile="
                                                     -netdev "user,id=net0@HOSTFWD@") ;;
        sshd_sweep_race)
            local k
            for k in 3 4 5; do
                SSHD_NIC_ARGS+=(-device "virtio-net-pci,netdev=n$k,mac=52:54:00:12:00:0$k,romfile="
                                -netdev "hubport,id=n$k,hubid=$((10 + k))")
            done
            [[ -n "${E1000:-}" ]] && SSHD_NIC_ARGS+=(-device "e1000,netdev=net0,mac=52:54:00:ee:00:01,romfile="
                                                     -netdev "user,id=net0@HOSTFWD@") ;;
        sshd_rtk)
            # aarch64: no NIC at all (an empty set would get QEMU's default).
            SSHD_NIC_ARGS=(-nic none)
            [[ -n "${E1000:-}" ]] && SSHD_NIC_ARGS=(-device "e1000,netdev=net0,mac=52:54:00:ee:00:01,romfile="
                                                    -netdev "user,id=net0@HOSTFWD@") ;;
        *)
            echo "sshd_boot_nics: no boot $1 (sshd-pool-nics.sh)" >&2
            return 2 ;;
    esac
    return 0
}

_SSHD_POOL_NICS_PY="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/sshd_pool_nics.py"

# sshd_class_nics_verdict CLASS ARCH E1000 TOML -- is the NIC set this boot
# gets booted on ARCH (E1000 as lib/e1000-lib.sh sets it, LD_XLD as the
# caller's) the class's in TOML (axlvmpool.toml)? Prints one word, then for
# `differs` both sets (sshd_pool_nics.py):
#   same     it is;
#   host     not, and only because this host has no e1000 driver: with one
#            it would be (a pool miss -- the test boots, saying why);
#   differs  not, for a reason no host explains (the test's or the class's).
# Status 2, said on stderr, when CLASS or TOML cannot be resolved.
sshd_class_nics_verdict() {
    local out rc
    out=$(_sshd_class_nics_diff "$1" "$2" "$3" "$4"); rc=$?
    case $rc in
        0) echo same ;;
        1) if [[ -z "$3" ]] && _sshd_class_nics_diff "$1" "$2" x "$4" > /dev/null; then
               echo host
           else
               printf 'differs\n%s\n' "$out"
           fi ;;
        *) printf '%s\n' "$out" >&2; return 2 ;;
    esac
}
_sshd_class_nics_diff() {
    (
        E1000="$3" sshd_boot_nics "$1" > /dev/null 2>&1 || { echo "no boot $1"; exit 2; }
        python3 -I "$_SSHD_POOL_NICS_PY" "$4" "$2" "$1" \
            -- ${SSHD_NIC_ARGS[@]+"${SSHD_NIC_ARGS[@]}"} 2>&1
    )
}

# The classes sshd_boot_nics knows, one a line: what the parity test walks.
sshd_boot_nic_classes() {
    printf '%s\n' sshd_start_two sshd_start_race sshd_nonet_linkdown sshd_nonet_alldown \
        sshd_nonet_nonic sshd_nolease sshd_sweep_linkdown sshd_sweep_nolease sshd_sweep_race sshd_rtk
}
