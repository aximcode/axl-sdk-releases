#!/bin/bash
# test-meta: arch=none needs=jq est=10 local-only=0
# test-pool-cli-knob.sh -- AXL_POOL_CLI is honoured by EVERY harness call of
# the pool's command line (docs/AXL-Test-Phase2-Design.md §4.5.2), through
# its one spelling, axl_pool_cli in scripts/axl-common.sh.
#
# A stub `axlvmpool` first on PATH records each call of the default client
# (its working directory and argv) and a stub AXL_POOL_CLI records its own.
# Each caller is driven both ways:
#   - the knob UNSET: `axlvmpool ARGS`, the default pool's CLI (P7, the
#     cutover from the retired Python axlpool), from the caller's own
#     working directory;
#   - the knob SET: the stub CLI gets exactly ARGS, from the caller's own
#     working directory, and axlvmpool is never asked.
# With the knob unset and NO axlvmpool on PATH -- a host without the pool --
# every caller reads "no pool service", as a host whose pool does not answer
# does: the status refused saying so, a lease a pool MISS (the test boots,
# said). Then the census: the default CLI spelled once, in the helper, and
# the retired client nowhere in the harness, with controls that plant each
# and must see it. Boots nothing.
#
# Usage: ./test/integration/test-pool-cli-knob.sh

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/axl-trap.sh"   # axl_trap_exit (the EXIT trap below); defines functions only

set -uo pipefail

SCRIPT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"
export TEST_SKIP_RATCHET=1
unset AXL_POOL_CLI AXL_POOL_AGENT AXL_POOL_GUEST_DIR AXL_POOL_HOST_DIR AXL_POOL_SERIAL \
      AXL_POOL_CODE_ID AXL_IT_POOL_AGENT

WORK="$(cd -P "$(mktemp -d -t axl-pclik.XXXXXXXX)" && pwd)"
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

# The service's record, as `axlvmpool status --json` prints it (cli/read.rs
# status: /api/v1/service, keys as the real one has them), and the text line
# the real CLI prints for the same record. The recorders below answer
# `status --json` with both.json.
Z64=$(printf '0%.0s' {1..64})
fw() {   # fw ARCH -> firmware entry, as the service records one
    local l; l=$(tr 'A-Z' 'a-z' <<< "$1")
    printf '"%s":{"chosen_by":"/fw/d/10-%s.json","code":"/fw/%s/code.fd","passed_over":[],"provenance":{"edk2_commit":"%s","edk2_tag":"edk2-stable202611","flavour":"DEBUG","release":"edk2-stable202611-r5"},"vars":"/fw/%s/vars.fd"}' \
        "$1" "$l" "$l" "${Z64:0:40}" "$l"
}
img() { printf '"%s":{"path":"/a/%s/agent.efi","sha256":"%s"}' "$1" "$1" "$Z64"; }   # img ARCH
status_json() {   # status_json AGENTS... -> the record, firmware for both arches
    local a agents="" sep=""
    for a in "$@"; do agents+="$sep$(img "$a")"; sep=","; done
    printf '{"agents":{%s},"cgroups":{"mode":"delegated","reason":"stub","warning":null},"code":"%s","config":null,"draining":false,"firmware":{%s,%s},"instance":"stub","known_bad":[],"resident":{%s,%s},"root":"/r","tree":"/t"}\n' \
        "$agents" "$Z64" "$(fw AARCH64)" "$(fw X64)" "$(img AARCH64)" "$(img X64)"
}
# The text line the real CLI prints for the record above.
status_text() {   # status_text AGENTS...
    printf 'axlvmpool: service stub on /run/api.sock, agents: %s, resident: AARCH64, X64; cgroups: delegated (stub); firmware: AARCH64 /fw/aarch64/code.fd (/fw/d/10-aarch64.json), X64 /fw/x64/code.fd (/fw/d/10-x64.json); systemd unit: axlvmpool.service\n' \
        "${*:-none}"
}
status_json AARCH64 > "$WORK/aa.json"; status_text AARCH64 > "$WORK/aa.txt"
status_json AARCH64 X64 > "$WORK/both.json"; status_text AARCH64 X64 > "$WORK/both.txt"
status_json > "$WORK/none.json"; status_text > "$WORK/none.txt"
# The recorders. Each appends one line: CWD|ARG|ARG..., and its pid to .pid.
mkdir -p "$WORK/bin" "$WORK/caller" "$WORK/proj/test/pool" "$WORK/tree/test/pool" "$WORK/other/test/pool"
cat > "$WORK/bin/axlvmpool" <<EOF
#!/bin/bash
(IFS='|'; echo "\$PWD|\$*") >> "$WORK/vm.log"
echo \$\$ > "$WORK/vm.pid"
if [[ "\${1:-}" == status ]]; then
    if [[ " \$* " == *" --json "* ]]; then cat "$WORK/both.json"; else echo "axlvmpool: service stub on stub.sock, agents: AARCH64 X64"; fi
fi
exit 0
EOF
cat > "$WORK/axlpool-stub" <<EOF
#!/bin/bash
(IFS='|'; echo "\$PWD|\$*") >> "$WORK/cli.log"
echo \$\$ > "$WORK/cli.pid"
if [[ "\${1:-}" == status ]]; then
    if [[ " \$* " == *" --json "* ]]; then cat "$WORK/both.json"; else echo "axlpool: service stub on stub.sock, agents: AARCH64 X64"; fi
fi
exit 0
EOF
chmod +x "$WORK/bin/axlvmpool" "$WORK/axlpool-stub"
export PATH="$WORK/bin:$PATH"

# calls CALLER... -- run CALLER (a shell snippet) twice from $WORK/caller,
# knob unset then set; print "<vm.log>#<cli.log>" for each, " || " between.
calls() {
    local out="" knob
    for knob in "" "$WORK/axlpool-stub"; do
        rm -f "$WORK/vm.log" "$WORK/cli.log"
        ( cd "$WORK/caller" || exit 1
          if [[ -n "$knob" ]]; then export AXL_POOL_CLI="$knob"; fi
          eval "$1" ) > "$WORK/out.txt" 2>&1 < /dev/null
        out+="$(cat "$WORK/vm.log" 2>/dev/null)#$(cat "$WORK/cli.log" 2>/dev/null)"
        [[ -z "$knob" ]] && out+=" || "
    done
    printf '%s' "$out"
}
TP="$PROJECT_DIR/test/pool"
C="$WORK/caller"

echo "=== the helper ==="
H="source '$PROJECT_DIR/scripts/axl-common.sh'"
check "axl_pool_cli: axlvmpool, and the stub, each from the caller's cwd" \
    "$(calls "$H; axl_pool_cli status --socket /s/p.sock")" \
    "$C|status|--socket|/s/p.sock# || #$C|status|--socket|/s/p.sock"
check "axl_pool_cli -C TREE: no cd either way (each CLI is its own program; TREE named the retired Python client's)" \
    "$(calls "$H; axl_pool_cli -C $WORK/other status")" \
    "$C|status# || #$C|status"
check "an argument with spaces stays one argument" \
    "$(calls "$H; axl_pool_cli exec -- 'echo  two  spaces'")" \
    "$C|exec|--|echo  two  spaces# || #$C|exec|--|echo  two  spaces"
check "axl_pool_cli leaves the caller's shell where it was (it runs in a subshell)" \
    "$(cd "$WORK/caller" && bash -c "$H; axl_pool_cli status > /dev/null; pwd")" "$WORK/caller"
# axl_pool_cli_exec in the background: \$! IS the client (python, or the
# stub), so a signal to it reaches the client, not a shell between them.
bgpid() {   # bgpid KNOB -> "same" when $! is the recorder's own pid
    ( cd "$WORK/caller" || exit 1
      if [[ -n "$1" ]]; then export AXL_POOL_CLI="$1"; fi
      rm -f "$WORK/vm.pid" "$WORK/cli.pid"
      bash -c "$H; axl_pool_cli_exec status > /dev/null & p=\$!; wait \$p; echo \$p" > "$WORK/bg.txt"
      rec=$(cat "$WORK/vm.pid" "$WORK/cli.pid" 2>/dev/null)
      [[ -n "$rec" && "$rec" == "$(cat "$WORK/bg.txt")" ]] && echo same || echo "differ ($rec vs $(cat "$WORK/bg.txt"))" )
}
check "axl_pool_cli_exec in the background: \$! is the axlvmpool client itself" "$(bgpid "")" "same"
check "...and the stub CLI itself when the knob is set" "$(bgpid "$WORK/axlpool-stub")" "same"

# A RELATIVE path with a slash names a different file from each caller's
# directory -- and the skip-cache key reads it from yet another: refused, as
# defaults.py refuses a relative AXL_POOL_DEFAULT_SOCK. A bare name is found
# on PATH, the same from everywhere.
mkdir -p "$WORK/caller/rel"; cp "$WORK/axlpool-stub" "$WORK/caller/rel/cli"
relcli() {   # relcli SNIPPET -> its exit, its stderr, and whether the stub ran
    rm -f "$WORK/cli.log"
    ( cd "$WORK/caller" && AXL_POOL_CLI=rel/cli bash -c "$1" ) > /dev/null 2> "$WORK/rel.err"
    echo "rc=$? $(cat "$WORK/rel.err")|ran=$([[ -s "$WORK/cli.log" ]] && echo yes || echo no)"
}
REL_ERR="axl_pool_cli: AXL_POOL_CLI=rel/cli: a relative path (each call runs from its own directory): give an absolute path, or a command name on PATH"
check "a relative AXL_POOL_CLI with a slash: refused (2), said, never run" \
    "$(relcli "$H; axl_pool_cli status")" "rc=2 $REL_ERR|ran=no"
check "...by axl_pool_cli_cmd too (its callers' wrapped forms)" \
    "$(relcli "$H; axl_pool_cli_cmd status")" "rc=2 $REL_ERR|ran=no"
check "...and by the lease (pool_attempt fails, nothing leased)" \
    "$(relcli "source '$SCRIPT_DIR/lib/pool-or-boot.sh'; pool_attempt /s/p.sock '$WORK/tree' plain X64 '$WORK/pa.log' 0 true")" \
    "rc=2 $REL_ERR|ran=no"
cp "$WORK/axlpool-stub" "$WORK/bin/axl-stub-cli"
check "control: a bare command name is found on PATH and runs" \
    "$(calls "$H; AXL_POOL_CLI=axl-stub-cli axl_pool_cli status" | sed 's/ || .*//')" "#$C|status"

echo "=== a pooled exec's miss: its reason, whichever client said it ==="
# common-test.sh names a 77 from the client's exec by the client's own line
# (`<client> exec: ...`): the default's, or a knob's.
printf 'noise\naxlvmpool exec: outcome not-run: the agent is busy\nlater\n' > "$WORK/exec-vm.out"
printf 'axl-stub exec: refused\n' > "$WORK/exec-knob.out"
printf 'nothing of the kind\n' > "$WORK/exec-none.out"
CT0="source '$SCRIPT_DIR/common-test.sh'"
check "the default client's exec line is the reason" \
    "$(bash -c "$CT0; _test_pool_exec_reason '$WORK/exec-vm.out'")" "axlvmpool exec: outcome not-run: the agent is busy"
check "...as is a knob's client's" \
    "$(bash -c "$CT0; _test_pool_exec_reason '$WORK/exec-knob.out'")" "axl-stub exec: refused"
check "...and with none, the exit status stands in" \
    "$(bash -c "$CT0; _test_pool_exec_reason '$WORK/exec-none.out'")" "exit 77"

echo "=== a host with no axlvmpool: no pool service, said ==="
# PATH without the stub (and without the real one, in ~/bin): the knob unset
# then means NO client. Every caller must read it as a pool that does not
# answer -- a refusal said, a lease a MISS so the test boots -- never a
# command-not-found failing the test.
NOPATH=/usr/bin:/bin
NOVM="no pool service: axlvmpool is not installed (not on PATH; AXL_POOL_CLI unset)"
novm() {   # novm SNIPPET -> rc, then stdout, then stderr, |-separated
    ( cd "$WORK/caller" && PATH="$NOPATH" bash -c "$1" ) > "$WORK/nv.out" 2> "$WORK/nv.err" < /dev/null
    echo "rc=$?|$(cat "$WORK/nv.out")|$(cat "$WORK/nv.err")"
}
check "control: this PATH really has no axlvmpool" \
    "$(PATH="$NOPATH" bash -c 'command -v axlvmpool || echo none')" "none"
check "axl_pool_cli status: exit 77 with the pool-miss marker, its reason" \
    "$(novm "$H; axl_pool_cli status --socket /s/p.sock")" "rc=77||AXLPOOL-MISS: $NOVM"
check "lib/pool-check.sh, the pool defaulted to (auto): unavailable, said, and not a failure" \
    "$(novm "'$SCRIPT_DIR/lib/pool-check.sh' /s/p.sock X64 $WORK/proj pool auto")" \
    "rc=0|pool: unavailable ($NOVM) -- guest= tests boot|"
check "lib/pool-check.sh, the pool asked for: refused (2), naming why" \
    "$(novm "'$SCRIPT_DIR/lib/pool-check.sh' /s/p.sock X64 $WORK/proj")" \
    "rc=2||pool, but $NOVM"
check "lib/pool-or-boot.sh pool_attempt: a pool MISS (77, POOL_MISS its reason), the command never run" \
    "$(novm "source '$SCRIPT_DIR/lib/pool-or-boot.sh'; pool_attempt /s/p.sock '$WORK/tree' plain X64 '$WORK/pa.log' 0 touch '$WORK/ran'; echo \"rc=\$? miss=\$POOL_MISS\"; if [[ -e '$WORK/ran' ]]; then echo RAN; fi")" \
    "rc=0|rc=77 miss=$NOVM|"
check "a shell FUNCTION named axlvmpool is no client: still the miss (a file on PATH is)" \
    "$(novm "axlvmpool() { echo FUNC; }; $H; axl_pool_cli status --socket /s/p.sock")" "rc=77||AXLPOOL-MISS: $NOVM"
check "control: the knob SET reaches its CLI with no axlvmpool on PATH" \
    "$(rm -f "$WORK/cli.log"; novm "$H; AXL_POOL_CLI='$WORK/axlpool-stub' axl_pool_cli status" | cut -d'|' -f1)|$(cut -d'|' -f2- "$WORK/cli.log")" \
    "rc=0|status"

echo "=== lib/pool-check.sh: the agents, from the service's own record ==="
# The service has an agent for ARCH when `status --json`'s `agents` object
# has the key (axlvmpool's /api/v1/service, cli/read.rs status). The text
# line is no witness: after `agents:` it goes on with `, resident: ...` and
# `; firmware: AARCH64 ..., X64 ...`, so an arch with firmware and no agent
# was in it. A stub answering BOTH forms as the real CLI does, so the text
# line is there to be misread.
SJ="$WORK/status-stub"
cat > "$SJ" <<EOF
#!/bin/bash
(IFS='|'; echo "\$*") >> "$WORK/sj.log"
[[ "\${1:-}" == status ]] || exit 2
[[ -n "\${STUB_FAIL:-}" ]] && { echo "\$STUB_FAIL" >&2; exit 1; }
[[ -n "\${STUB_WARN:-}" ]] && echo "\$STUB_WARN" >&2
if [[ " \$* " == *" --json "* ]]; then cat "\$STUB_JSON"; else cat "\$STUB_TEXT"; fi
EOF
chmod +x "$SJ"
printf 'axlvmpool: service stub on /run/api.sock, agents: AARCH64 X64\n' > "$WORK/notjson.txt"
pchk() {   # pchk ARCH JSON TEXT [ARGS...] -> rc|stdout|stderr
    rm -f "$WORK/sj.log"
    ( cd "$WORK/caller" && AXL_POOL_CLI="$SJ" STUB_JSON="$2" STUB_TEXT="$3" \
        "$SCRIPT_DIR/lib/pool-check.sh" /s/p.sock "$1" "$WORK/proj" "${@:4}" ) \
        > "$WORK/pc.out" 2> "$WORK/pc.err" < /dev/null
    echo "rc=$?|$(cat "$WORK/pc.out")|$(cat "$WORK/pc.err")"
}
# The trap itself: the old reading -- a word grep for the arch over all
# after `agents:` -- finds X64 in the text line of a service whose record
# has no X64 agent.
check "control: the text line after agents: names X64 though the record's agents are AARCH64 alone" \
    "$(grep -qw X64 <<< "$(sed 's/.*agents://' "$WORK/aa.txt")" && echo misread) $(jq -r '.agents | keys | join(" ")' "$WORK/aa.json")" \
    "misread AARCH64"
check "firmware for X64, an agent only for AARCH64: X64 refused (2), naming the agents" \
    "$(pchk X64 "$WORK/aa.json" "$WORK/aa.txt")" \
    "rc=2||pool, but the service has no agent for X64 (service stub on /s/p.sock, agents: AARCH64)"
check "...the pool defaulted to (auto): unavailable, said, not a failure" \
    "$(pchk X64 "$WORK/aa.json" "$WORK/aa.txt" pool auto)" \
    "rc=0|pool: unavailable (the service has no agent for X64 (service stub on /s/p.sock, agents: AARCH64)) -- guest= tests boot|"
check "control: the same service, asked for AARCH64: served (0), its line said" \
    "$(pchk AARCH64 "$WORK/aa.json" "$WORK/aa.txt")" "rc=0|pool: service stub on /s/p.sock, agents: AARCH64|"
check "an agent for each arch: X64 served" \
    "$(pchk X64 "$WORK/both.json" "$WORK/both.txt")" "rc=0|pool: service stub on /s/p.sock, agents: AARCH64 X64|"
check "...asked as the service's record: status --socket SOCK --json" \
    "$(cat "$WORK/sj.log")" "status|--socket|/s/p.sock|--json"
check "no agent at all: refused, said as none" \
    "$(pchk AARCH64 "$WORK/none.json" "$WORK/none.txt")" \
    "rc=2||pool, but the service has no agent for AARCH64 (service stub on /s/p.sock, agents: none)"
# The command could not run vs it ran and the record cannot be read: two
# facts, two reasons -- neither may read as "no agent".
check "status itself failed: refused with ITS reason, not as no agent" \
    "$(STUB_FAIL="axlvmpool: no pool service on /s/p.sock: refused" pchk X64 "$WORK/both.json" "$WORK/both.txt")" \
    "rc=2||pool, but axlvmpool: no pool service on /s/p.sock: refused"
# jq's own words for the parse error (they vary by jq version), read here
# from the same bytes.
JQ_SAYS=$(jq . "$WORK/notjson.txt" 2>&1 > /dev/null)
JQ_SAYS=${JQ_SAYS%%$'\n'*}
check "status answered with no JSON (a CLI without --json): refused as unreadable, not as no agent" \
    "$(pchk X64 "$WORK/notjson.txt" "$WORK/notjson.txt")" \
    "rc=2||pool, but the service's status --json could not be read ($JQ_SAYS)"
printf '{"agents":{"X64":{}},"firmware":{}}\n' > "$WORK/noid.json"
check "a record with no instance: refused as unreadable (jq found no answer)" \
    "$(pchk X64 "$WORK/noid.json" "$WORK/both.txt")" \
    "rc=2||pool, but the service's status --json could not be read (jq: exit 4, no answer)"
printf '{"agents":["X64"],"instance":"stub"}\n' > "$WORK/agentsarray.json"
check "a warning on stderr beside a good record: not part of the record, served" \
    "$(STUB_WARN="axlvmpool: WARN known-bad ipxe: x" pchk X64 "$WORK/both.json" "$WORK/both.txt")" \
    "rc=0|pool: service stub on /s/p.sock, agents: AARCH64 X64|"
# One record and only one: two (or none) must not be read as a line with a
# newline in it. jq says where it was; that part is its own.
cat "$WORK/aa.json" "$WORK/both.json" > "$WORK/two.json"
check "two records: refused as unreadable" \
    "$(pchk X64 "$WORK/two.json" "$WORK/both.txt" | sed -E 's/\(at <stdin>:[0-9]+\)/(at stdin)/')" \
    "rc=2||pool, but the service's status --json could not be read (jq: error (at stdin): 2 records, not one)"
: > "$WORK/empty.json"
check "...and none (an empty answer): refused as unreadable" \
    "$(pchk X64 "$WORK/empty.json" "$WORK/both.txt" | sed -E 's/\(at <stdin>:[0-9]+\)/(at stdin)/')" \
    "rc=2||pool, but the service's status --json could not be read (jq: error (at stdin): 0 records, not one)"
check "...nor one whose agents are not an object" \
    "$(pchk X64 "$WORK/agentsarray.json" "$WORK/both.txt")" \
    "rc=2||pool, but the service's status --json could not be read (jq: exit 4, no answer)"
# No jq: a PATH holding everything on this one but jq.
mkdir -p "$WORK/nojq"
for f in /usr/bin/* /bin/*; do
    [[ "${f##*/}" == jq || -e "$WORK/nojq/${f##*/}" || -L "$WORK/nojq/${f##*/}" ]] || ln -s "$f" "$WORK/nojq/${f##*/}"
done
check "control: the jq-less PATH really has no jq, and has bash" \
    "$(PATH="$WORK/nojq" bash -c 'command -v jq || echo none; command -v bash')" "none
$WORK/nojq/bash"
check "...and with no jq to read the record: refused, saying so" \
    "$(rm -f "$WORK/sj.log"
       ( cd "$WORK/caller" && PATH="$WORK/nojq" AXL_POOL_CLI="$SJ" STUB_JSON="$WORK/both.json" STUB_TEXT="$WORK/both.txt" \
         "$SCRIPT_DIR/lib/pool-check.sh" /s/p.sock X64 "$WORK/proj" ) 2>&1 > /dev/null; echo "rc=$?")" \
    "pool, but the service's status --json could not be read (jq: command not found)
rc=2"

echo "=== every caller: axlvmpool unset, the stub set: the same argv ==="
# common-test.sh's pooled-guest calls, sourced as a test sources them.
CT="source '$SCRIPT_DIR/common-test.sh'"
check "common-test.sh _test_pool_exec" \
    "$(calls "$CT; _test_pool_exec 5 'echo hi'")" \
    "$C|exec|--timeout|5|--|echo hi# || #$C|exec|--timeout|5|--|echo hi"
check "common-test.sh _test_pool_exec --console" \
    "$(calls "$CT; _test_pool_exec 5 'echo hi' --console")" \
    "$C|exec|--timeout|5|--console|--|echo hi# || #$C|exec|--timeout|5|--console|--|echo hi"
check "common-test.sh _test_pool_restore" \
    "$(calls "$CT; _test_pool_restore")" \
    "$C|restore# || #$C|restore"
check "common-test.sh _test_pool_qmp" \
    "$(calls "$CT; _test_pool_qmp /s/q.sock query-status '{}'")" \
    "$C|qmp|/s/q.sock|query-status|{}# || #$C|qmp|/s/q.sock|query-status|{}"
check "common-test.sh _test_pool_type_raw" \
    "$(calls "$CT; _test_pool_type_raw abc")" \
    "$C|type|--file|-# || #$C|type|--file|-"
check "common-test.sh _test_pool_console" \
    "$(calls "$CT; _test_pool_console --timeout 7")" \
    "$C|console|--timeout|7# || #$C|console|--timeout|7"
check "common-test.sh _test_pool_type (test_send_stdin's)" \
    "$(calls "$CT; _test_pool_type -- hey")" \
    "$C|type|--|hey# || #$C|type|--|hey"
check "common-test.sh _test_pool_console_watch (the background hand-over watch)" \
    "$(calls "$CT; TEST_TMPDIR='$WORK' TEST_POOL_NO_SCRIPT=END; _test_pool_console_watch 42; wait")" \
    "$C|console|--watch|--since|42|--until|END|--timeout|86400# || #$C|console|--watch|--since|42|--until|END|--timeout|86400"
check "...and \$! after it is the client itself" \
    "$(cd "$WORK/caller" && bash -c "$CT; TEST_TMPDIR='$WORK' TEST_POOL_NO_SCRIPT=END; rm -f '$WORK/vm.pid'; _test_pool_console_watch 1; p=\$!; wait \$p; [[ \$(cat '$WORK/vm.pid') == \$p ]] && echo same")" "same"
check "scripts/axl-common.sh axl_pool_settle (scripts/qloop-verdict.sh's quiet-slot settle)" \
    "$(calls "$H; axl_pool_settle /s/p.sock")" \
    "$C|settle|--socket|/s/p.sock|--timeout|60# || #$C|settle|--socket|/s/p.sock|--timeout|60"
# lib/qmp-lib.sh: its sockets are absolute, so the caller's cwd is fine.
check "lib/qmp-lib.sh axl_qmp" \
    "$(calls "source '$SCRIPT_DIR/lib/qmp-lib.sh'; axl_qmp --timeout 2 /s/q.sock query-status")" \
    "$C|qmp|--timeout|2|/s/q.sock|query-status# || #$C|qmp|--timeout|2|/s/q.sock|query-status"
# lib/pool-check.sh: the service's status.
check "lib/pool-check.sh" \
    "$(calls "'$SCRIPT_DIR/lib/pool-check.sh' /s/p.sock X64 $WORK/proj")" \
    "$C|status|--socket|/s/p.sock|--json# || #$C|status|--socket|/s/p.sock|--json"
# lib/pool-or-boot.sh: the lease wrapper around the test command.
check "lib/pool-or-boot.sh pool_attempt (the lease)" \
    "$(calls "source '$SCRIPT_DIR/lib/pool-or-boot.sh'; pool_attempt /s/p.sock $WORK/tree plain X64 '$WORK/pa.log' 5 echo hi")" \
    "$C|lease|--socket|/s/p.sock|--tree|$WORK/tree|--class|plain|--arch|X64|--|echo|hi# || #$C|lease|--socket|/s/p.sock|--tree|$WORK/tree|--class|plain|--arch|X64|--|echo|hi"
check "...with the tree's agent and the run's code identity" \
    "$(calls "source '$SCRIPT_DIR/lib/pool-or-boot.sh'; AXL_IT_POOL_AGENT=tree AXL_POOL_CODE_ID=c0de pool_attempt /s/p.sock $WORK/tree plain X64 '$WORK/pa.log' 0 echo hi")" \
    "$C|lease|--socket|/s/p.sock|--tree|$WORK/tree|--class|plain|--arch|X64|--agent|tree|--expect-code|c0de|--|echo|hi# || #$C|lease|--socket|/s/p.sock|--tree|$WORK/tree|--class|plain|--arch|X64|--agent|tree|--expect-code|c0de|--|echo|hi"

echo "=== the census: one spelling ==="
OLD="python3 -m ax""lpool"   # the retired client: never written whole here
DEF="AXL_POOL_CMD=(ax""lvmpool "   # the default CLI's one spelling
# census ROOT -> each tracked harness file that runs the retired client, and
# the helper file when it spells the default other than once. Allowed: the
# CMake includes and test/pool (the client library and the registration's
# queries speak the wire, not the CLI) and prose (*.md).
census() {
    git -C "$1" ls-files -z -- ':!cmake/' ':!test/pool/' ':!*.md' ':!test/integration/test-pool-cli-knob.sh' \
        | (cd "$1" && xargs -0 -r grep -lF -e "$OLD" -- 2>/dev/null) | sort
    local n
    n=$(grep -cF -e "$DEF" "$1/scripts/axl-common.sh" 2>/dev/null)
    [[ "$n" == 1 ]] || echo "scripts/axl-common.sh spells the default ${n:-0} times"
}
check "no harness file runs the retired client; the helper spells the default once" \
    "$(census "$PROJECT_DIR")" ""
K="$WORK/census"; mkdir -p "$K/scripts" "$K/test/integration/lib" "$K/cmake"
git -C "$K" init -q
printf 'axl_pool_cli_cmd() { %s"$@"); }\n' "$DEF" > "$K/scripts/axl-common.sh"
printf 'x=$(%s status)\n' "$OLD" > "$K/test/integration/lib/planted.sh"
printf 'COMMAND %s code\n' "$OLD" > "$K/cmake/allowed.cmake"
git -C "$K" add -A
check "control: a planted retired call is found, the CMake include's is not" \
    "$(census "$K")" "test/integration/lib/planted.sh"
printf 'y() { %s"$@"); }\n' "$DEF" >> "$K/scripts/axl-common.sh"
check "control: a second spelling of the default inside the helper file is found too" \
    "$(census "$K" | paste -sd'+')" "test/integration/lib/planted.sh+scripts/axl-common.sh spells the default 2 times"

# ...and the default CLI is RUN only through the helper: a harness line that
# runs `axlvmpool VERB` itself bypasses AXL_POOL_CLI (a test's stub, another
# client) and the no-client miss. A command word: a line's first, or after
# `$(`, `exec`, `;`, `&&`, `||`, `|`, past any VAR=value and a `timeout N`
# (a bare `(` is prose as often as a subshell: "(axlvmpool on PATH)").
# Allowed: the helper's one spelling, and find_firmware's `axlvmpool
# firmware` (firmware discovery: no pool service, and none needed).
VM_CMD_RE='(^|[;&|]|\$\(|exec[[:space:]])[[:space:]]*(([A-Za-z_][A-Za-z0-9_]*=[^[:space:]]*|timeout([[:space:]]+-[a-z]+)*[[:space:]]+[0-9.]+[smh]?)[[:space:]]+)*axlvmpool[[:space:]]'
run_census() {   # run_census ROOT -> FILE:LINE of each direct run, outside the allowed two
    git -C "$1" ls-files -z -- 'scripts/*.sh' 'scripts/run-qemu.sh' 'test/integration/*.sh' \
            'test/integration/lib/*.sh' ':!test/integration/test-pool-cli-knob.sh' \
        | (cd "$1" && xargs -0 -r grep -nE -- "$VM_CMD_RE" 2>/dev/null) \
        | grep -vE '^[^:]+:[0-9]+:[[:space:]]*#' \
        | grep -vE '^scripts/axl-common\.sh:[0-9]+:.*(AXL_POOL_CMD=\(axlvmpool |timeout 30 axlvmpool firmware )' \
        | cut -d: -f1,2 | sort
}
check "no harness line runs axlvmpool itself, but the helper's and find_firmware's" \
    "$(run_census "$PROJECT_DIR")" ""
R="$WORK/runcensus"; mkdir -p "$R/scripts" "$R/test/integration/lib"
git -C "$R" init -q
printf '%s\n' 'a() { AXL_POOL_CMD=(axlvmpool "$@"); }' '    out=$(timeout 30 axlvmpool firmware --arch X64)' \
    > "$R/scripts/axl-common.sh"
printf '%s\n' 'x=$(axlvmpool lease --class a -- t)' '# axlvmpool exec in a comment' \
    'echo "axlvmpool exec: a message"' 'FOO=1 timeout 5 axlvmpool exec -- map' 'run && axlvmpool restore' \
    'pass "the default client (axlvmpool on PATH)"' \
    > "$R/test/integration/lib/planted.sh"
git -C "$R" add -A
check "control: planted runs are found (\$(...), VAR= timeout N, &&); a comment, a message and the allowed two are not" \
    "$(run_census "$R" | paste -sd' ')" "test/integration/lib/planted.sh:1 test/integration/lib/planted.sh:4 test/integration/lib/planted.sh:5"

echo "pool-cli-knob: $PASS passed, $FAIL failed"
(( FAIL == 0 && PASS > 0 ))
