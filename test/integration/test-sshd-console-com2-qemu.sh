#!/bin/bash
# test-meta: arch=x64 needs=ssh,ssh-keygen est=20 local-only=0 builds=sshd guest=none
# guest=none: a second serial port (-serial file:...) that the console does
#   not use -- a machine no pool class is, and one a lease cannot gain (an
#   ISA serial port is not hot-pluggable). A class with that port would take
#   it.
# test-sshd-console-com2-qemu.sh -- one part of the sshd serial-console suite:
# with a second serial port that is not a console, sshd's log goes there and
# none of it reaches the console's port.
#
# The setup and the helpers are lib/sshd-console-lib.sh, whose header says
# why it matters and how the suite is split; the one-port boot is
# test-sshd-console-qemu.sh.
#
# One boot, x64 only: aa64's virt machine's second UART is the firmware's
# DEBUG port (every AARCH64 guest has one: qemu_fw_debug_uart), not a COM port
# the server could take, so the case modelled -- a server's other COM port --
# only exists on x64.
#   two  a second serial port with its terminal bound but not a console, as
#        a server's other COM port is (the platform console drivers are
#        disconnected from that terminal): `sshd -v` sends the log there,
#        and the login line is in that port's output and not on the console.
#        With --report-geometry, a reshape's size record goes to the
#        console's port (a handle of its own), once, and not to the log's.
#
# Usage: ./test/integration/test-sshd-console-com2-qemu.sh [--arch X64]

SSHD_CONSOLE_ARCH=X64
SSHD_CONSOLE_ARCH_WHY="aa64's second UART is the firmware's DEBUG port, not a COM port"
source "$(dirname "$0")/lib/sshd-console-lib.sh"

echo "=== sshd and the serial console: a second port ($TEST_ARCH) ==="

R=$(rand_tag)
COM2="$TEST_TMPDIR/com2.out"
SSHD_QEMU_EXTRA=(-serial mon:stdio -serial "file:$COM2")
sshd_boot ""
# A server's other COM port: the terminal driver is bound on it, but it
# is not a console -- not in ConOut or ErrOut. OVMF puts every serial
# port on the console, so take the second one's terminal out of it the
# way the firmware decides membership: disconnect the platform console
# drivers (which put the console tags on) from the terminal, which stays
# bound to its port. dh names the port (`BD: SerialIO
# DevicePath(..rial(0x1)/Uart(...))`), devtree its terminal child, and
# drivers the two ConPlatformDxe bindings.
send "echo %T%-dh-$R\\r"
send 'dh -p SerialIo\r'
send "echo %T%-dh-end-$R\\r"
wait_guest "p4f-dh-end-$R" 1 20 || true
test_clean_log
test_slice_log "p4f-dh-$R" "p4f-dh-end-$R" "$TEST_TMPDIR/dh.txt" || true
H2=$(grep -aoE '^ *[0-9A-Fa-f]+: SerialIO .*rial\(0x1\)/Uart' "$TEST_TMPDIR/dh.txt" \
     | head -1 | sed -E 's/^ *([0-9A-Fa-f]+):.*/\1/' || true)
[[ -n "$H2" ]] || { echo "FAIL: dh shows no second serial port"; exit 1; }
send "echo %T%-dt-$R\\r"
send "devtree $H2\\r"
send 'drivers\r'
send "echo %T%-dt-end-$R\\r"
wait_guest "p4f-dt-end-$R" 1 20 || true
test_clean_log
test_slice_log "p4f-dt-$R" "p4f-dt-end-$R" "$TEST_TMPDIR/dt.txt" || true
T2=$(grep -aoE "^ +Ctrl\\[[0-9A-Fa-f]+\\] .*Serial Console" "$TEST_TMPDIR/dt.txt" \
     | head -1 | sed -E 's/^ +Ctrl\[([0-9A-Fa-f]+)\].*/\1/' || true)
CP=$(grep -aE 'ConPlatformDxe *$' "$TEST_TMPDIR/dt.txt" | awk '{print $1}' || true)
[[ -n "$T2" && $(wc -w <<< "$CP") -eq 2 ]] \
    || { echo "FAIL: no terminal on port $H2 (${T2:-none}) or not two ConPlatform bindings (${CP:-none})"; exit 1; }
echo "  second port: handle $H2, terminal $T2, console drivers" $CP
for d in $CP; do
    send "disconnect $T2 $d\\r"
done
send "sshd -v -P $PW --report-geometry\\r"
check "two/auto: \`sshd -v\` serves" \
    wait_guest_re '^sshd: serving the UEFI Shell on 10\.0\.2\.15 port 22$' 1 60
check "two/auto: it says the log goes to the second port" \
    test "$(sshd_debug_msgs | grep -cxF -- 'the log goes to serial port 1 while serving' || true)" = 1
ssh_open s3
ssh_wait_repaint s3 30 || true
check "two/auto: the login line is written to the second port" \
    wait_re_file "$COM2" "$ACCEPTED_RE" 1 30
check "two/auto: and not to the console" \
    test "$(guest_re "$ACCEPTED_RE")" = 0
# --report-geometry with the log on port 1: the size record a reshape
# writes goes to the FIRST port through a handle of its own (m_geom_own),
# not through the log's -- the one path no single-port boot reaches.
send 'mode 80 25\r'
GEOM=$'\e_axl-console-size=80x25\e\\'
for ((i = 0; i < 100; i++)); do
    n=$( { grep -aoF -- "$GEOM" "$TEST_LOG" || true; } | wc -l)
    (( n >= 1 )) && break
    sleep 0.2
done
sleep 1
check "two/geometry: a reshape's size record reaches the console's port, once" \
    test "$( { grep -aoF -- "$GEOM" "$TEST_LOG" || true; } | wc -l)" = 1
check "two/geometry: and not the log's port" \
    test "$(grep -acF -- $'\e_axl-console-size=' "$COM2" || true)" = 0
send 'sshd stop\r'
wait_guest "sshd: stopped" 1 30 || true
ssh_wait_exit s3 20 || true
end_boot two

sshd_console_finish sshd-console-com2 8
