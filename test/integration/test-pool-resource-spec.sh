#!/bin/bash
# test-meta: arch=none needs=cmake est=15 local-only=0
# test-pool-resource-spec.sh -- `python3 -m poolclient resource-spec`: the CTest
# resource spec (format 1.0) of a tree's guest classes, one resource type
# per class and arch (`guest_<class>_<arch>`), its slots the class's. Pins
# the exact JSON, the refusals, and that CTest itself reads it: a test
# asking for one slot gets one, a test asking for more than exist is not
# run. Boots nothing.
#
# Usage: ./test/integration/test-pool-resource-spec.sh

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -uo pipefail

SCRIPT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"
# The CMake CI and the release use, run alone or under the suite
# (scripts/axl-cmake-pin.sh): a local pass must be the one CI would see.
source "$PROJECT_DIR/scripts/axl-cmake-pin.sh"
axl_use_pinned_cmake || exit 1
POOL_DIR="$PROJECT_DIR/test/pool"
export TEST_SKIP_RATCHET=1

WORK="$(cd -P "$(mktemp -d -t axl-poolr.XXXXXXXX)" && pwd)"
axl_trap_exit 'rm -rf "$WORK"'

PASS=0
FAIL=0
check() {   # check NAME GOT WANT
    if [[ "$2" == "$3" ]]; then
        echo "  PASS: $1"; PASS=$((PASS + 1))
    else
        echo "  FAIL: $1"; echo "    got:  $2"; echo "    want: $3"; FAIL=$((FAIL + 1))
    fi
}
spec() {    # spec ARGS... -> the generator, run from the pool directory
    (cd "$POOL_DIR" && python3 -m poolclient resource-spec "$@")
}
fixture() { # fixture NAME TOML -> a tree whose classes.toml is TOML
    mkdir -p "$WORK/$1/test/pool"
    printf '%s\n' "$2" > "$WORK/$1/test/pool/classes.toml"
}

echo "=== guest pool: CTest resource spec ==="

out="$(spec --tree "$PROJECT_DIR" 2>&1)"
rc=$?
# The version, then each resource type and its slots (the JSON's own shape is
# pinned by the CTest half below, which reads it).
check "this tree's classes: exit 0, the exact spec" "$rc
$(python3 -c 'import json, sys; d = json.load(sys.stdin); print(d["version"]); [print(k, v) for k, v in sorted(d["local"][0].items())]' <<< "$out" 2>&1)" \
"0
{'major': 1, 'minor': 0}
guest_ata_x64 [{'id': '0', 'slots': 4}]
guest_debug_ovmf_x64 [{'id': '0', 'slots': 2}]
guest_fixture_net_x64 [{'id': '0', 'slots': 4}]
guest_gpu_aa64 [{'id': '0', 'slots': 4}]
guest_gpu_input_aa64 [{'id': '0', 'slots': 4}]
guest_gpu_input_debug_x64 [{'id': '0', 'slots': 2}]
guest_gpu_input_x64 [{'id': '0', 'slots': 4}]
guest_gpu_kbd_x64 [{'id': '0', 'slots': 4}]
guest_gpu_x64 [{'id': '0', 'slots': 4}]
guest_ipmi_kcs_x64 [{'id': '0', 'slots': 8}]
guest_ipmi_ssif_x64 [{'id': '0', 'slots': 8}]
guest_mac_replay_x64 [{'id': '0', 'slots': 4}]
guest_mount_aa64 [{'id': '0', 'slots': 4}]
guest_mount_x64 [{'id': '0', 'slots': 4}]
guest_plain_aa64 [{'id': '0', 'slots': 4}]
guest_plain_firmware_aa64 [{'id': '0', 'slots': 4}]
guest_plain_firmware_x64 [{'id': '0', 'slots': 4}]
guest_plain_x64 [{'id': '0', 'slots': 4}]
guest_scsi_x64 [{'id': '0', 'slots': 4}]
guest_smp4_aa64 [{'id': '0', 'slots': 4}]
guest_smp4_x64 [{'id': '0', 'slots': 4}]
guest_spd_eeprom_x64 [{'id': '0', 'slots': 8}]
guest_standard_aa64 [{'id': '0', 'slots': 8}]
guest_standard_x64 [{'id': '0', 'slots': 8}]
guest_tpm_aa64 [{'id': '0', 'slots': 4}]
guest_tpm_x64 [{'id': '0', 'slots': 4}]
guest_unit_aa64 [{'id': '0', 'slots': 4}]
guest_unit_smp4_x64 [{'id': '0', 'slots': 2}]
guest_unit_x64 [{'id': '0', 'slots': 4}]"

# A class name CTest cannot spell is refused where the classes load (the CMake
# registration names the resource type with it verbatim), so no two classes
# can normalise to one resource type.
fixture names '[class.my-net]
arches = ["X64"]
slots = 2'
out="$(spec --tree "$WORK/names" 2>&1)"
check "a class name CTest cannot spell: refused (exit 1) with the loader's message" "$? $out" \
    "1 poolclient resource-spec: $WORK/names/test/pool/classes.toml: class \`my-net\`: a class name is lower-case letters, digits and underscores, starting with a letter (it names a CTest resource type)"

fixture bad '[class.x]
slots = "four"'
out="$(spec --tree "$WORK/bad" 2>&1)"
rc=$?
check "malformed classes: refused (exit 1) with the loader's own message, no traceback" \
    "$rc $([[ "$out" == "poolclient resource-spec: "*classes.toml* ]] && echo named) $(grep -c Traceback <<< "$out")" \
    "1 named 0"

out="$(spec --tree "$WORK/none" 2>&1)"
check "a tree with no classes.toml: refused (exit 1)" "$? $out" \
    "1 poolclient resource-spec: $WORK/none has no test/pool/classes.toml"

echo "=== --socket: the service's answer first (docs/AXL-Test-Phase2-Design.md §4.5.4) ==="
# A stub service: hello, then the resource-spec op answered as MODE says.
cat > "$WORK/fake.py" <<'PY'
"""fake.py SOCK MODE: a pool service answering resource-spec as MODE says."""
import json
import socket
import sys
import time

SPEC = {"version": {"major": 1, "minor": 0}, "local": [{"guest_vmonly_x64": [{"id": "0", "slots": 3}]}]}
ANSWERS = {
    "ok": {"ok": True, "spec": SPEC},
    "slow": {"ok": True, "spec": SPEC},   # answered 3 s late
    "unknown": {"ok": False, "error": "unknown-op", "detail": "no op 'resource-spec'"},
    "denied": {"ok": False, "error": "permission", "detail": "not yours"},
    "major2": {"ok": True, "spec": {**SPEC, "version": {"major": 2, "minor": 0}}},
    "twolocal": {"ok": True, "spec": {**SPEC, "local": [{}, {}]}},
    "slots": {"ok": True, "spec": {**SPEC, "local": [{"guest_vmonly_x64": [{"id": "0", "slots": "3"}]}]}},
    "nospec": {"ok": True},
}
srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
srv.bind(sys.argv[1])
srv.listen(4)
while True:
    conn, _ = srv.accept()
    with conn:
        f = conn.makefile("rwb")
        for raw in f:
            req = json.loads(raw)
            if req["op"] == "hello":
                reply = {"ok": True, "instance": "fake", "agents": {}}
            elif req["op"] == "resource-spec":
                if sys.argv[2] == "slow":
                    time.sleep(3)
                with open(sys.argv[1] + ".asked", "a") as log:
                    log.write(json.dumps(req.get("tree")) + "\n")
                reply = ANSWERS[sys.argv[2]]
            else:
                reply = {"ok": False, "error": "unknown-op", "detail": req["op"]}
            try:
                f.write(json.dumps({**reply, "id": req["id"]}).encode() + b"\n")
                f.flush()
            except OSError:      # the client gave up (a late answer): serve the next
                break
PY
FAKE_PIDS=()
SD="$(mktemp -d -t axl-prs.XXXXXX)"   # short: sun_path holds 107 bytes
axl_trap_exit 'kill ${FAKE_PIDS[@]+"${FAKE_PIDS[@]}"} 2>/dev/null; rm -rf "$WORK" "$SD"'
fake() {   # fake MODE -> a service answering as MODE, on $SD/MODE.sock
    python3 "$WORK/fake.py" "$SD/$1.sock" "$1" & FAKE_PIDS+=($!)
    local i
    for i in $(seq 1 100); do [[ -S "$SD/$1.sock" ]] && return 0; sleep 0.05; done
    echo "  FAIL: the stub service ($1) did not start"; FAIL=$((FAIL + 1))
}
for m in ok unknown denied major2 twolocal slots nospec slow; do fake "$m"; done
# sspec SOCK -> exit status, stdout and stderr of resource-spec --socket SOCK
sspec() {
    spec --tree "$PROJECT_DIR" --socket "$1" > "$WORK/s.out" 2> "$WORK/s.err"
    echo "rc=$?"; cat "$WORK/s.out"; echo "<stderr>"; cat "$WORK/s.err"
}
classes_spec="$(spec --tree "$PROJECT_DIR" 2>/dev/null)"
check "the service's spec, when it answers the op: printed as given (sorted, indented), nothing on stderr" \
    "$(sspec "$SD/ok.sock")" "rc=0
$(python3 -c 'import json; print(json.dumps({"version": {"major": 1, "minor": 0}, "local": [{"guest_vmonly_x64": [{"id": "0", "slots": 3}]}]}, indent=2, sort_keys=True))')
<stderr>"
check "...asked about this tree, by its absolute path" "$(cat "$SD/ok.sock.asked")" "\"$PROJECT_DIR\""
check "a service without the op (unknown-op): computed from classes.toml, and said" \
    "$(sspec "$SD/unknown.sock")" "rc=0
$classes_spec
<stderr>
poolclient resource-spec: the service on $SD/unknown.sock has no resource-spec op (unknown-op): computed from classes.toml"
check "no service (no socket): computed from classes.toml, and said" \
    "$(sspec "$SD/none.sock")" "rc=0
$classes_spec
<stderr>
poolclient resource-spec: no service on $SD/none.sock ([Errno 2] No such file or directory): computed from classes.toml"
python3 -c 'import socket,sys; s=socket.socket(socket.AF_UNIX); s.bind(sys.argv[1])' "$SD/stale.sock"
check "a stale socket (the connection refused): computed from classes.toml, and said" \
    "$(sspec "$SD/stale.sock")" "rc=0
$classes_spec
<stderr>
poolclient resource-spec: no service on $SD/stale.sock ([Errno 111] Connection refused): computed from classes.toml"
# A listener that accepts and never answers (systemd's socket, the service
# itself failed), and one that hangs up at once: no service answers either.
python3 -c 'import socket,sys,time; s=socket.socket(socket.AF_UNIX); s.bind(sys.argv[1]); s.listen(8); time.sleep(600)' \
    "$SD/mute.sock" & FAKE_PIDS+=($!)
python3 -c '
import socket, sys
s = socket.socket(socket.AF_UNIX); s.bind(sys.argv[1]); s.listen(8)
while True:
    c = s.accept()[0]
    c.makefile("rb").readline()   # the hello read, then the hang-up: an EOF, not a reset
    c.close()' "$SD/hangup.sock" & FAKE_PIDS+=($!)
for _i in $(seq 1 100); do [[ -S "$SD/mute.sock" && -S "$SD/hangup.sock" ]] && break; sleep 0.05; done
check "a listener that never answers: computed from classes.toml after the query's 2 s, and said" \
    "$(sspec "$SD/mute.sock")" "rc=0
$classes_spec
<stderr>
poolclient resource-spec: the service on $SD/mute.sock did not answer within 2 s: computed from classes.toml"
# --asked (the pool was asked for: AXL_IT_POOL=1 or a socket): a service that
# is there and slow must not silently lose its own classes.
spec --tree "$PROJECT_DIR" --socket "$SD/mute.sock" --asked --timeout 2 > "$WORK/s.out" 2> "$WORK/s.err"
check "--asked, a listener that never answers: exit 1, the silence named, nothing printed" \
    "rc=$? $(cat "$WORK/s.out")|$(cat "$WORK/s.err")" \
    "rc=1 |poolclient resource-spec: the service on $SD/mute.sock did not answer within 2 s"
spec --tree "$PROJECT_DIR" --socket "$SD/none.sock" --asked > "$WORK/s.out" 2> "$WORK/s.err"
check "--asked, no service at all: the classes' own spec, exactly (the pool check refuses the run)" \
    "rc=$?
$(cat "$WORK/s.out")|$(cat "$WORK/s.err")" \
    "rc=0
$classes_spec|poolclient resource-spec: no service on $SD/none.sock ([Errno 2] No such file or directory): computed from classes.toml"
# The limits: 2 s for the auto fallback (silence costs only the fallback),
# 15 s asked (a loaded box must not fail the run's pool check for a slow
# answer). Pinned as constants, and shown to apply with a service 3 s late:
# asked, its spec stands; not asked, the fallback after 2 s.
check "the limits: 2 s for the fallback, 15 s when the pool was asked for" \
    "$(cd "$POOL_DIR" && PYTHONPATH="$SCRIPT_DIR/lib" python3 -c 'from poolclient.__main__ import RESOURCE_SPEC_TIMEOUT_S as a, RESOURCE_SPEC_ASKED_TIMEOUT_S as b; print(a, b)')" \
    "2.0 15.0"
spec --tree "$PROJECT_DIR" --socket "$SD/slow.sock" --asked > "$WORK/s.out" 2> "$WORK/s.err"
check "--asked, a service 3 s late: within the 15 s, its spec printed, nothing said" \
    "rc=$? $(jq -c '.local[0] | keys' "$WORK/s.out")|$(cat "$WORK/s.err")" 'rc=0 ["guest_vmonly_x64"]|'
check "not asked, the same service: the fallback after 2 s, said" \
    "$(sspec "$SD/slow.sock" | tail -n1)" \
    "poolclient resource-spec: the service on $SD/slow.sock did not answer within 2 s: computed from classes.toml"
spec --tree "$PROJECT_DIR" --socket "$SD/mute.sock" --asked --timeout 1 > "$WORK/s.out" 2> "$WORK/s.err"
check "--timeout overrides the limit (the asked silence named with it)" \
    "rc=$?|$(cat "$WORK/s.err")" "rc=1|poolclient resource-spec: the service on $SD/mute.sock did not answer within 1 s"
check "a listener that hangs up: computed from classes.toml, and said" \
    "$(sspec "$SD/hangup.sock")" "rc=0
$classes_spec
<stderr>
poolclient resource-spec: no service on $SD/hangup.sock (eof: the service closed the connection): computed from classes.toml"
check "any other error reply: exit 1, the service's error named, nothing printed" \
    "$(sspec "$SD/denied.sock")" "rc=1
<stderr>
poolclient resource-spec: the service on $SD/denied.sock refused it: permission: not yours"
for m in major2 twolocal slots nospec; do
    case $m in
        major2)   why="its version is not major 1: {'major': 2, 'minor': 0}" ;;
        twolocal) why="its local is not a list of one object" ;;
        slots)    why="guest_vmonly_x64: not a list of {\"id\": string, \"slots\": count}" ;;
        nospec)   why="no spec in the reply" ;;
    esac
    check "a malformed spec ($m): exit 1, why said, nothing printed" \
        "$(sspec "$SD/$m.sock")" "rc=1
<stderr>
poolclient resource-spec: the service on $SD/$m.sock answered a malformed spec: $why"
done
kill "${FAKE_PIDS[@]}" 2>/dev/null; wait "${FAKE_PIDS[@]}" 2>/dev/null; FAKE_PIDS=()
rm -rf "$SD"

# CTest itself: does it read the spec, and allocate by it?
if command -v cmake > /dev/null && command -v ctest > /dev/null; then
    spec --tree "$PROJECT_DIR" > "$WORK/spec.json"
    mkdir -p "$WORK/proj"
    cat > "$WORK/proj/CMakeLists.txt" <<'EOF'
cmake_minimum_required(VERSION 3.16)
project(spec NONE)
enable_testing()
add_test(NAME one COMMAND sh -c "echo slot=$CTEST_RESOURCE_GROUP_0_GUEST_STANDARD_X64")
set_tests_properties(one PROPERTIES RESOURCE_GROUPS "guest_standard_x64:1")
add_test(NAME too_many COMMAND true)
set_tests_properties(too_many PROPERTIES RESOURCE_GROUPS "guest_standard_x64:9")
EOF
    cmake -S "$WORK/proj" -B "$WORK/build" > "$WORK/cmake.log" 2>&1
    (cd "$WORK/build" && ctest --resource-spec-file "$WORK/spec.json" -V > "$WORK/ctest.log" 2>&1)
    check "ctest: a test asking one slot gets one (id 0, 1 slot)" \
        "$(grep -o 'slot=id:0,slots:1' "$WORK/ctest.log" | head -1)" "slot=id:0,slots:1"
    check "ctest: a test asking more slots than the spec has is not run" \
        "$(grep -c 'Insufficient resources' "$WORK/ctest.log")" "1"
else
    echo "  SKIP: ctest: a test asking one slot gets one (no cmake/ctest)"
    echo "  SKIP: ctest: a test asking more slots than the spec has is not run (no cmake/ctest)"
fi

echo "pool-resource-spec: $PASS passed, $FAIL failed"
(( FAIL == 0 && PASS > 0 ))
