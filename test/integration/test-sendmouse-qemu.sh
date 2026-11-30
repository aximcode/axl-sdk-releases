#!/bin/bash
# test-meta: arch=both needs= est=70 local-only=0 builds=abs-pointer-probe guest=none
# guest=none: it adds the tablet --sendmouse needs, a device no pool class has
#   (run-qemu.sh's tablet= machine fact), so a lease would boot anyway.
# test-sendmouse-qemu.sh -- run-qemu.sh's --sendmouse reaches a UEFI
# application. The moves are QMP absolute events (input-send-event); before
# they went to a usb-tablet, which the firmware binds no driver to, so they
# reached nothing: abs-pointer-probe attached ConIn's absolute pointer and
# never saw a move. Now they go to a virtio-tablet-pci, which the firmware's
# VirtioInput driver publishes as EFI_ABSOLUTE_POINTER.
#
# Pins, both arches: the probe sees each move, at the screen fraction asked
# (in thousandths of the pointer's range: QEMU's 0..32767 axis scaled, so
# 0.5 is 499), in order. One intermediate per move is legal, and only that
# one: QEMU pushes a move's X and Y as two virtio events, and the firmware's
# VirtioTablet applies each as it arrives (not at the EV_SYN), so a read
# between them sees X moved and Y not yet -- `499 0` before `499 499`, `249
# 499` before `249 749`. QEMU keeps X before Y, so nothing else can appear.
#
# And the relative forms (2026-11-30), on the virtio-mouse-pci run-qemu.sh
# adds for them: `rel:DX,DY` moves axl_input's position by exactly its counts;
# `wheel:N` is N notches of RelativeMovementZ, -1 each down (+1 up, N < 0);
# and with BOTH devices, an absolute move then `wheel:3` gives the tablet its
# position AND the mouse its three notches -- the routing case: a wheel's btn
# events are ones the tablet takes too, so without the mouse bound to the
# display and the events naming it (run-qemu.sh's device block) they landed
# on the tablet and were lost (measured: sabotaged, both wheel cases fail).
#
# Usage: ./test/integration/test-sendmouse-qemu.sh [--arch X64|AARCH64]

source "$(dirname "$0")/common-test.sh"

export TEST_SKIP_RATCHET=1

while [[ $# -gt 0 ]]; do
    case "$1" in
        --arch) TEST_ARCH="$2"; shift 2 ;;
        *)      echo "Usage: $0 [--arch X64|AARCH64]"; exit 1 ;;
    esac
done

case "$TEST_ARCH" in
    X64)     b=x64 ;;
    AARCH64) b=aa64 ;;
    *)       echo "sendmouse test: unknown arch $TEST_ARCH"; exit 1 ;;
esac

RUN_QEMU="$PROJECT_DIR/scripts/run-qemu.sh"
PROBE="$(test_build_dir "$b")/abs-pointer-probe.efi"

if ! "$PROJECT_DIR/scripts/axl-build.sh" ARCH=$b abs-pointer-probe 2>&1 | tail -3; then
    echo "sendmouse test: FAIL (abs-pointer-probe build failed)"
    exit 1
fi
[[ -f "$PROBE" ]] || { echo "sendmouse test: FAIL (no $PROBE after its build)"; exit 1; }

WORK=$(mktemp -d)
axl_trap_exit 'rm -rf "$WORK"'

echo "=== --sendmouse reaches a UEFI application ($TEST_ARCH) ==="
# --screenshot is what runs the injection phase; the picture is unused. The
# moves are gated on the probe's ABS-ATTACHED (--sendkey-after gates them too).
rc=0
timeout 180 "$RUN_QEMU" --arch "$TEST_ARCH" --timeout 90 \
    --serial-log "$WORK/serial.log" --screenshot "$WORK/shot.ppm" \
    --sendkey-after 'ABS-ATTACHED' \
    --sendmouse 0.5,0.5 --sendmouse 0.25,0.75 \
    "$PROBE" > "$WORK/run.log" 2>&1 || rc=$?
GOT=$(tr -d '\r' < "$WORK/serial.log" 2>/dev/null | grep -a '^ABS-' || true)
ok=false
for a in '' $'ABS-MOVE 499 0\n'; do
    for b in '' $'ABS-MOVE 249 499\n'; do
        [[ "$GOT" == "ABS-ATTACHED"$'\n'"${a}ABS-MOVE 499 499"$'\n'"${b}ABS-MOVE 249 749" ]] && ok=true
    done
done
if [[ "$ok" == true ]]; then
    test_host_pass "the probe attached, then saw 0.5,0.5 and 0.25,0.75 (499 499, 249 749), in order"
else
    test_host_fail "the probe's lines are not attached + the two moves (run-qemu rc=$rc): [$GOT]"
    tail -20 "$WORK/run.log"
fi

# ptr NAME ARGS...: a --sendmouse run gated on the probe's PTR-READY (both its
# pointers attached); its REL-/WHEEL-/ABS- lines, CR-free, in PTR_<NAME>.
ptr() {
    local name="$1" rc=0
    shift
    timeout 180 "$RUN_QEMU" --arch "$TEST_ARCH" --timeout 90 \
        --serial-log "$WORK/$name.serial" --screenshot "$WORK/$name.ppm" \
        --sendkey-after 'PTR-READY' "$@" \
        "$PROBE" > "$WORK/$name.run" 2>&1 || rc=$?
    PTR_GOT=$(tr -d '\r' < "$WORK/$name.serial" 2>/dev/null | grep -aE '^(ABS|REL|WHEEL)[- ]' || true)
    PTR_RC=$rc
}
# (The probe's ABS-ATTACHED is ConIn's aggregator, there with no tablet too:
# which devices a run adds is test-run-qemu-flags.sh's to pin.)
# A relative move: run-qemu.sh adds virtio-mouse-pci (VirtioInput ->
# EFI_SIMPLE_POINTER) and no tablet; the probe's position is axl_input's,
# accumulated from 0 at the attach in device counts. As for the tablet, a
# move's X and Y are two virtio events, so one intermediate (X moved, Y not
# yet) per move is legal and nothing else.
echo "=== --sendmouse rel:DX,DY moves by exactly its counts ($TEST_ARCH) ==="
ptr rel --sendmouse rel:100,60 --sendmouse rel:-30,20
ok=false
for a in '' $'REL-MOVE 100 0\n'; do
    for b in '' $'REL-MOVE 70 60\n'; do
        [[ "$PTR_GOT" == $'ABS-ATTACHED\nREL-ATTACHED\n'"${a}REL-MOVE 100 60"$'\n'"${b}REL-MOVE 70 80" ]] && ok=true
    done
done
if [[ "$ok" == true ]]; then
    test_host_pass "rel:100,60 then rel:-30,20: the probe at 100 60 then 70 80"
else
    test_host_fail "the relative moves are not 100 60 then 70 80 (run-qemu rc=$PTR_RC): [$PTR_GOT]"
    tail -20 "$WORK/rel.run"
fi
# The wheel: a press of wheel-down (wheel:N, N > 0) or wheel-up per notch,
# which QEMU's virtio-mouse sends as REL_WHEEL -1 / +1 and the firmware adds
# into RelativeMovementZ (axl-firmware patch 0010): one event per notch.
echo "=== --sendmouse wheel:N delivers N notches of RelativeMovementZ ($TEST_ARCH) ==="
ptr wheel --sendmouse wheel:3 --sendmouse wheel:-2
if [[ "$PTR_GOT" == $'ABS-ATTACHED\nREL-ATTACHED\nWHEEL -1\nWHEEL -1\nWHEEL -1\nWHEEL 1\nWHEEL 1' ]]; then
    test_host_pass "wheel:3 then wheel:-2: three notches down (-1 each), then two up (+1 each)"
else
    test_host_fail "the wheel notches are not -1 x3 then +1 x2 (run-qemu rc=$PTR_RC): [$PTR_GOT]"
    tail -20 "$WORK/wheel.run"
fi
# Both devices: a wheel's btn event is one the tablet accepts too, and QEMU
# gives an event to the first handler whose mask takes it -- without the
# device named, the notches can land on the tablet, which has no wheel.
echo "=== an absolute move and the wheel, both devices present ($TEST_ARCH) ==="
ptr both --sendmouse 0.5,0.5 --sendmouse wheel:3
ok=false
for a in '' $'ABS-MOVE 499 0\n'; do
    [[ "$PTR_GOT" == $'ABS-ATTACHED\nREL-ATTACHED\n'"${a}"$'ABS-MOVE 499 499\nWHEEL -1\nWHEEL -1\nWHEEL -1' ]] && ok=true
done
if [[ "$ok" == true ]]; then
    test_host_pass "0.5,0.5 then wheel:3: the tablet at 499 499, then three notches on the mouse"
else
    test_host_fail "the move and the wheel did not both reach their devices (run-qemu rc=$PTR_RC): [$PTR_GOT]"
    tail -20 "$WORK/both.run"
fi

# Events spread over longer than the probe's settle (3 s): every one still
# prints -- the settle runs from the LAST event, not the first.
echo "=== a sequence longer than the probe's settle ($TEST_ARCH) ==="
steps=() want=$'ABS-ATTACHED\nREL-ATTACHED'
for (( i = 1; i <= 10; i++ )); do steps+=(--sendmouse rel:1,0); want+=$'\n'"REL-MOVE $i 0"; done
ptr long "${steps[@]}"
if [[ "$PTR_GOT" == "$want" ]]; then
    test_host_pass "ten rel:1,0 steps over > 3 s: every move printed, 1 0 to 10 0"
else
    test_host_fail "the moves of a long sequence are not 1 0 .. 10 0 (run-qemu rc=$PTR_RC): [$PTR_GOT]"
fi

test_host_summary "sendmouse test ($TEST_ARCH)"
