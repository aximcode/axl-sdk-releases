#!/bin/bash
# test-meta: arch=both needs=ssh,ssh-keygen est=40 local-only=0 builds=sshd,serial-held guest=none
# guest=none: a virtio-serial console port a fixture driver holds
#   exclusively -- the very shape this test is about (a pool's resident
#   agent holds one), so a leased guest would answer for the pool's port, not
#   for the fixture's.
# test-sshd-console-held-qemu.sh -- one part of the sshd serial-console suite:
# a serial port another driver holds EXCLUSIVE is nobody else's. AxlSerial
# says so (axl_serial_is_held) and refuses to open it; sshd neither logs to
# it unasked nor when asked by number, and writes its geometry record to the
# first port it can use.
#
# The setup and the helpers are lib/sshd-console-lib.sh, whose header says
# why it matters and how the suite is split.
#
# Why it matters: a held port carries someone else's protocol -- a debug
# agent, a Serial-Over-LAN redirector, a test pool's guest agent. Its holder
# disconnected the terminal from it, so it is not a console, and before
# this, sshd's `auto` took it as the first free port and wrote its log INTO
# the holder's stream.
#
# One boot, both arches: a virtio-serial-pci device with a virtconsole port
# nr=1 (VirtioSerialDxe gives serial I/O to virtconsole ports only), whose
# output is a file the test reads; serial-hold-driver.efi takes that port.
#   held  serial-held-probe.efi before and after the take: the port goes from
#         free to held, and both opens from OK to BUSY; the console's port
#         is the same both times. `sshd -v --report-geometry` serves with the
#         log off, saying why, and a reshape's size record reaches the
#         console's port once; `--log-port <the held port>` is refused,
#         naming the port. Nothing sshd does reaches the held port.
#
# Usage: ./test/integration/test-sshd-console-held-qemu.sh [--arch X64|AARCH64]

source "$(dirname "$0")/lib/sshd-console-lib.sh"

echo "=== sshd and the serial console: a held port ($TEST_ARCH) ==="

NOLOG_HELD='the log is not written while serving: every serial port carries the console or is held by another driver'
declare -A _NAT=([X64]=x64 [AARCH64]=aa64)
if ! "$PROJECT_DIR/scripts/axl-build.sh" ARCH="${_NAT[$TEST_ARCH]:-x64}" \
        serial-held > "$TEST_TMPDIR/make.log" 2>&1; then
    tail -20 "$TEST_TMPDIR/make.log"
    echo "FAIL: building serial-held-probe.efi and serial-hold-driver.efi"
    exit 1
fi
cp "$TEST_BUILD_DIR/serial-held-probe.efi" "$TEST_BUILD_DIR/serial-hold-driver.efi" "$TEST_STAGING/"

# How many cleaned serial lines are exactly $1.
guest_x() {
    local n
    test_clean_log
    n=$(grep -acxF -- "$1" "$TEST_CLEAN_LOG" || true)
    echo "${n:-0}"
}

R=$(rand_tag)
HELD="$TEST_TMPDIR/held.out"
: > "$HELD"
SSHD_QEMU_EXTRA=(-chardev "file,id=held,path=$HELD"
                 -device virtio-serial-pci
                 -device "virtconsole,chardev=held,nr=1")
sshd_boot ""

send "echo %T%-pre-$R\\r"
send 'serial-held-probe.efi\r'
wait_guest "SERIALHELD: ports=2" 1 20 || true
send 'load serial-hold-driver.efi\r'
wait_guest_re '^SERIALHOLD: ' 1 20 || true
# What the port carried up to the take (the terminal's own setup): from here
# on nothing may reach it -- not the probe, not sshd.
H0=$(wc -c < "$HELD")
test_clean_log
HP=$(grep -aoE '^SERIALHOLD: held .*$' "$TEST_CLEAN_LOG" | head -1 | sed 's/^SERIALHOLD: held //' || true)
check "held: the fixture holds the virtconsole port (${HP:-none})" test -n "$HP"
# The other port is the console's: the one probe line that is not HP's.
CP=$(grep -aoE '^SERIALHELD: .* held=' "$TEST_CLEAN_LOG" | sed -E 's/^SERIALHELD: (.*) held=$/\1/' \
     | grep -vxF -- "${HP:-?}" | head -1 || true)
# The held port's ordinal, in axl_serial_next order: what --log-port names.
IDX=$(grep -aoE '^SERIALHELD: .* held=' "$TEST_CLEAN_LOG" | sed -E 's/^SERIALHELD: (.*) held=$/\1/' \
      | head -2 | grep -nxF -- "${HP:-?}" | cut -d: -f1 || true)
IDX=$(( ${IDX:-1} - 1 ))
send 'serial-held-probe.efi\r'
wait_guest "SERIALHELD: ports=2" 2 20 || true

check "held: before the take, the port is free and opens" \
    test "$(guest_x "SERIALHELD: $HP held=0 console=0 open=OK shared=OK")" = 1
check "held: after it, the port is held and both opens are refused" \
    test "$(guest_x "SERIALHELD: $HP held=1 console=0 open=BUSY shared=BUSY")" = 1
check "held: the console's port is the same both times (${CP:-none})" \
    test "$(guest_x "SERIALHELD: $CP held=0 console=1 open=OK shared=OK")" = 2

send "sshd -v -P $PW --report-geometry\\r"
check "held/auto: \`sshd -v\` serves" \
    wait_guest_re '^sshd: serving the UEFI Shell on 10\.0\.2\.15 port 22$' 1 60
check "held/auto: it says the log is off, naming the held port as a reason" \
    test "$(sshd_debug_msgs | grep -cxF -- "$NOLOG_HELD" || true)" = 1
ssh_open s1
ssh_wait_repaint s1 30 || true
send 'mode 80 25\r'
GEOM=$'\e_axl-console-size=80x25\e\\'
for ((i = 0; i < 100; i++)); do
    n=$( { grep -aoF -- "$GEOM" "$TEST_LOG" || true; } | wc -l)
    (( n >= 1 )) && break
    sleep 0.2
done
sleep 1
check "held/geometry: a reshape's size record reaches the console's port, once" \
    test "$( { grep -aoF -- "$GEOM" "$TEST_LOG" || true; } | wc -l)" = 1
send 'sshd stop\r'
wait_guest "sshd: stopped" 1 30 || true
ssh_wait_exit s1 20 || true

send "sshd --log-port $IDX -P $PW\\r"
check "held/number: \`--log-port $IDX\` is refused, naming the held port" \
    wait_guest_re "\\[ERROR\\] +sshd: AxlLogPort/--log-port $IDX: serial port $IDX is held by another driver\$" 1 60
check "held/number: the launcher says the server did not start" \
    wait_guest "$NOSTART" 1 10
check "held: nothing reached the held port after the take ($H0 -> $(wc -c < "$HELD") bytes)" \
    test "$(wc -c < "$HELD")" = "$H0"
end_boot held

sshd_console_finish sshd-console-held 12
