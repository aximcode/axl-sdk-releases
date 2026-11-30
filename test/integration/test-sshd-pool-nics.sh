#!/bin/bash
# test-meta: arch=none needs=python3 est=5 local-only=0
# Host-only: it reads axlvmpool.toml and lib/sshd-pool-nics.sh; nothing boots.
# test-sshd-pool-nics.sh -- each off-network sshd boot's NIC set is its
# axlvmpool.toml class's, on both arches (P6 slice 5).
#
# A converted boot adds no NIC argument on a lease: its class (one per boot,
# sshd_<test>_<boot>) IS the set, and the pooled machine check has no NIC
# dimension for it (common-test.sh TEST_POOL_OWN_NICS). So nothing at run
# time compares the two: this does. For every class and arch, the NICs the
# boot gets booted (lib/sshd-pool-nics.sh sshd_boot_nics) -- model, MAC,
# link, netdev options, the forwarded port, ROM-less or not -- must be the
# class's `nics`, in order (lib/sshd_pool_nics.py). And the two name the
# same boots: a class with no boot here, or a boot with no class, fails.
set -uo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
# shellcheck source=lib/sshd-pool-nics.sh
source "$SCRIPT_DIR/lib/sshd-pool-nics.sh"
TOML="$PROJECT_DIR/axlvmpool.toml"
PY="$SCRIPT_DIR/lib/sshd_pool_nics.py"
PASS=0 FAIL=0
check() {   # check NAME GOT WANT
    if [[ "$2" == "$3" ]]; then echo "  PASS: $1"; PASS=$((PASS + 1))
    else echo "  FAIL: $1"; echo "    got:  $2"; echo "    want: $3"; FAIL=$((FAIL + 1)); fi
}

echo "=== the boots and the classes name the same set ==="
check "every sshd_* class in axlvmpool.toml has a boot here, and every boot a class" \
    "$(grep -oE '^\[class\.sshd_[a-z0-9_]+\]' "$TOML" | tr -d '[]' | sed 's/^class\.//' | sort)" \
    "$(sshd_boot_nic_classes | sort)"

echo "=== each boot's NIC set is its class's, per arch ==="
LD_XLD="x-link-down=on,"
for arch in X64 AARCH64; do
    # The e1000 boots have it on X64 alone (lib/e1000-lib.sh).
    if [[ "$arch" == X64 ]]; then E1000=x; else E1000=""; fi
    while read -r c; do
        sshd_boot_nics "$c" || { check "$c/$arch: sshd_boot_nics knows it" "rc=$?" "rc=0"; continue; }
        out=$(python3 -I "$PY" "$TOML" "$arch" "$c" -- ${SSHD_NIC_ARGS[@]+"${SSHD_NIC_ARGS[@]}"} 2>&1); rc=$?
        check "$c/$arch: the boot's NICs are the class's" "rc=$rc${out:+ $out}" "rc=0"
    done < <(sshd_boot_nic_classes)
done

echo "=== control: a set that differs is caught ==="
# One NIC's MAC changed, one link left up, one NIC dropped: each must fail,
# with the exit 1 that says "differs" -- not 0, and not an error's 2.
E1000=x
sshd_boot_nics sshd_nonet_linkdown
mac=("${SSHD_NIC_ARGS[@]}"); mac[1]="${mac[1]/52:54:00:aa:00:00/52:54:00:aa:00:99}"
up=("${SSHD_NIC_ARGS[@]}"); up[1]="${up[1]/x-link-down=on,/}"
short=("${SSHD_NIC_ARGS[@]:0:2}")
for v in mac up short; do
    declare -n arr="$v"
    python3 -I "$PY" "$TOML" X64 sshd_nonet_linkdown -- "${arr[@]}" > /dev/null 2>&1; rc=$?
    check "control: a $v difference is caught (exit 1)" "$rc" "1"
    unset -n arr
done

# ...and a wiring the class could not be: both hubports on ONE hub, a
# property the class has none of, a -netdev nothing uses, a ROM by path.
# A difference is exit 1, a wiring refused exit 2: never 0.
sshd_boot_nics sshd_nolease
base=("${SSHD_NIC_ARGS[@]}")
hub=("${base[@]}"); hub[3]="${hub[3]/hubid=7/hubid=8}"
prop=("${base[@]}"); prop[1]="${prop[1]/,romfile=/,addr=0x9,romfile=}"
stray=("${base[@]}" -netdev "user,id=nx")
rom=("${base[@]}"); rom[1]="${rom[1]/romfile=/romfile=/x.rom}"
for v in hub:2 prop:1 stray:2 rom:1; do
    declare -n arr="${v%%:*}"
    python3 -I "$PY" "$TOML" X64 sshd_nolease -- "${arr[@]}" > /dev/null 2>&1; rc=$?
    check "control: a ${v%%:*} difference is caught (exit ${v#*:})" "$rc" "${v#*:}"
    unset -n arr
done

echo "=== a lease's verdict: the same set, a host without e1000, or a difference ==="
# sshd_boot routes on this: same -> pooled; host -> a pool miss (the test
# boots, saying why); differs -> a loud refusal. Each answer once per arch
# it can arise on, and the control: a difference a host does not explain.
LD_XLD="x-link-down=on,"
check "verdict: sshd_rtk/X64 with this host's e1000 is the class's" \
    "$(sshd_class_nics_verdict sshd_rtk X64 x "$TOML")" "same"
check "verdict: sshd_rtk/X64 on a host without the e1000 driver is the host's" \
    "$(sshd_class_nics_verdict sshd_rtk X64 "" "$TOML")" "host"
check "verdict: sshd_sweep_race/X64 without e1000 is the host's" \
    "$(sshd_class_nics_verdict sshd_sweep_race X64 "" "$TOML")" "host"
check "verdict: sshd_rtk/AARCH64 (no e1000 there) is the class's" \
    "$(sshd_class_nics_verdict sshd_rtk AARCH64 "" "$TOML")" "same"
v=$(LD_XLD="" sshd_class_nics_verdict sshd_nonet_linkdown X64 x "$TOML")
check "verdict: a link-down NIC left up differs, e1000 or not" "${v%%$'\n'*}" "differs"
check "verdict: a difference names both sets" \
    "$(grep -c '^  class:$\|^  boot:$' <<< "$v")" "2"
# The control for `host`: without the driver, a difference that is NOT the
# e1000 (its link-down NIC left up) differs -- `host` only when the e1000
# alone explains it.
v=$(LD_XLD="" sshd_class_nics_verdict sshd_sweep_linkdown X64 "" "$TOML")
check "verdict: without the driver, a difference beyond the e1000 differs" "${v%%$'\n'*}" "differs"
check "verdict: a class with no e1000, without the driver, is the class's" \
    "$(sshd_class_nics_verdict sshd_nolease X64 "" "$TOML")" "same"
check "verdict: an unknown class is an error (status 2)" \
    "$(sshd_class_nics_verdict sshd_nosuch X64 x "$TOML" > /dev/null 2>&1; echo $?)" "2"

echo "sshd-pool-nics: $PASS passed, $FAIL failed"
(( FAIL == 0 && PASS > 0 ))
