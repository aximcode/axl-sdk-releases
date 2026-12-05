#!/bin/bash
# test-meta: arch=none needs= est=29 local-only=0
# test-rsod-decode-pe-map.sh -- rsod-decode.py on the MSVC PE + linker-map path.
#
# WHY THIS EXISTS. Everything this tree builds is ELF with DWARF, and every
# rsod-decode.py path that mattered was tuned for it. The other workflow -- an
# MSVC-built UEFI image shipped as a PE with a `/MAP` beside it, no ELF, no
# `.debug`, no PDB, crashing into a raw serial capture -- had NO test at all,
# and a consumer investigation found eight separate gaps in one afternoon. Two
# of them cost the day:
#
#   * `--detail` printed NO disassembly and said nothing about it. The faulting
#     instruction WAS the answer; objdump reads the PE perfectly well, the tool
#     just drove it against `Image.elf`, which is "" for a PE with no sibling
#     .debug. Silence read as "nothing to show".
#   * Handed a DIFFERENT BUILD of the same source, the tool emitted specific,
#     confident, entirely fictional symbols with no signal anywhere that the
#     image and the dump were unrelated.
#
# The captured data that exposed this is vendor firmware and cannot live here,
# so lib/make-rsod-fixture.py synthesizes an equivalent: a real PE32+ objdump
# can disassemble, an MSVC-shaped map, and a whole PuTTY capture with the dump
# buried in it. Its geometry is chosen to discriminate -- see that file.
#
# WHAT THE ASSERTIONS PIN. Whole rendered LINES, whitespace-squeezed and with
# ANSI stripped: column padding is cosmetic but the content is the contract. A
# substring like "TestFaulty" would still match the exact regressions this
# guards (the RVA-repeated offset, the fabricated frame, the fictional symbol),
# which is the reason this file does not use one.
#
# Host-only: no QEMU, no build. Needs python3, objdump and the SDK's aa64
# toolchain (scripts/install-toolchain.sh aa64), which building the SDK needs.
#
# Usage: ./test/integration/test-rsod-decode-pe-map.sh

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"
# shellcheck source=/dev/null
source "$SCRIPT_DIR/common-test.sh"
# common-test.sh sets -e, which is wrong for a suite whose subject is a tool's
# EXIT STATUS as much as its output: a decoder that dies on the map-only run
# must be reported as one FAIL among many, not abort the file and take the
# remaining checks' silence with it.
set +e
set -uo pipefail

DECODE="$PROJECT_DIR/scripts/rsod-decode.py"
MAKE_FIXTURE="$SCRIPT_DIR/lib/make-rsod-fixture.py"

WORK="$(mktemp -d -t axl-rsodpe.XXXXXXXX)"; axl_trap_exit 'rm -rf "$WORK"'

[[ -f "$DECODE" ]] || { echo "  FAIL: $DECODE missing"; exit 1; }
command -v objdump >/dev/null || { echo "SKIP: objdump not on PATH"; exit 0; }

python3 "$MAKE_FIXTURE" "$WORK" --wrong --relocated 0x7E120000 \
    || { echo "  FAIL: fixture build"; exit 1; }

APP="$WORK/app.efi"
MAP="$WORK/app.map"
WRONG="$WORK/wrong-build.efi"
LOG="$WORK/console.log"
RELOG="$WORK/console-reloc.log"

# ── assertion helpers ─────────────────────────────────────────
#
# Compare whole lines, not substrings. `norm` strips ANSI and squeezes runs of
# whitespace so the padding may be retuned without silently voiding the check.

norm() { sed -e 's/\x1b\[[0-9;]*m//g' -e 's/[[:space:]]\+/ /g' -e 's/^ //' -e 's/ $//'; }

# run_decode <outfile> <label> [args...] -- run the decoder and REQUIRE that it
# actually produced a report.
#
# Every `refute_` below is worthless without this. A decoder that dies on an
# unknown flag writes an empty file, and an empty file refutes everything: the
# first draft of this suite reported seven green refutes against runs that had
# never started. "The tool could not run" and "the tool ran and found nothing"
# are the same empty string and opposite facts, so the exit status and the
# report header are both checked before any assertion reads the file.
run_decode() {
    local out="$1" label="$2"; shift 2
    # `timeout`, because the decoder reads stdin when given no dump text and
    # stdin is not a tty -- which is every script, this one included. That is a
    # HANG, and run-integration.sh runs a parallel pool under one clock, so an
    # unbounded invocation here starves every test after it. Bounded, the same
    # regression is one loud FAIL.
    timeout 60 python3 "$DECODE" "$@" > "$out.raw" 2>"$out.err"
    local rc=$?
    norm < "$out.raw" > "$out"
    if [[ $rc -ne 0 ]]; then
        test_host_fail "$label (decoder exited $rc)"
        sed 's/^/      /' "$out.err" | head -3
        return 1
    fi
    if ! grep -q '^RSOD Decoder' "$out"; then
        test_host_fail "$label (no report emitted)"
        return 1
    fi
    test_host_pass "$label"
    return 0
}

# assert_line <file> <exact line> <label>
assert_line() {
    if grep -qxF -- "$2" "$1"; then
        test_host_pass "$3"
    else
        test_host_fail "$3"
        echo "      wanted line: $2"
    fi
}

# An absent thing is only absent from output that EXISTS. Nothing is missing
# from an empty file, so a refute over one is a green light with no lamp behind
# it -- the second thing this suite got wrong about itself.
_have_output() {
    [[ -s "$1" ]] && return 0
    test_host_fail "$2 (no output to check)"
    return 1
}

# refute_line <file> <exact line> <label>
refute_line() {
    _have_output "$1" "$3" || return
    if grep -qxF -- "$2" "$1"; then
        test_host_fail "$3"
        echo "      unwanted line present: $2"
    else
        test_host_pass "$3"
    fi
}

# assert_match <file> <grep -E pattern> <label>  -- for a line of this SHAPE.
# Used where an exact line would pin formatting that is not the point (a
# warning that embeds several hex numbers, say); assert_line stays the default
# so a reworded banner still fails loudly.
assert_match() {
    _have_output "$1" "$3" || return
    if grep -qE -- "$2" "$1"; then
        test_host_pass "$3"
    else
        test_host_fail "$3"
        echo "      wanted match: $2"
    fi
}

# refute_match <file> <grep -E pattern> <label>  -- for "no line of this SHAPE"
refute_match() {
    _have_output "$1" "$3" || return
    if grep -qE -- "$2" "$1"; then
        test_host_fail "$3"
        echo "      unwanted match: $(grep -m1 -E -- "$2" "$1")"
    else
        test_host_pass "$3"
    fi
}

echo "=== rsod-decode PE + .map workflow ==="
echo ""

# ═══════════════════════════════════════════════════════════════
# The headline run: everything the fixture's README calls "fixed" comes from
# this single command -- no :BASE, a PE whose only symbols are the map.
# ═══════════════════════════════════════════════════════════════
echo "-- PE + map, base inferred, --detail --"
OUT="$WORK/out-detail.txt"
run_decode "$OUT" "PE + map + --detail run completes" --syms "$APP" --rsod "$LOG" --detail

# S4: the base is stated by the PE header, the map and the dump's image list.
# Requiring :BASE when all three agree is the tool refusing to read its inputs.
assert_line "$OUT" "#0 ?TestFaulty@@YAPEAXPEAI@Z + 0xa [0x14002100a + 0x2100a]" \
    "S4 base inferred with no :BASE (frame resolves)"
refute_match "$OUT" 'faulting PC .. invalid address|faulting PC -- invalid address' \
    "S4 faulting PC is not called invalid"

# S5: `+ 0xa` is how far into the function the fault landed. The old output
# repeated the RVA, which the reader already had on the line.
assert_line "$OUT" "#0 ?TestFaulty@@YAPEAXPEAI@Z + 0xa [0x14002100a + 0x2100a]" \
    "S5 function + offset, not the RVA repeated"

# S1: the whole investigation. objdump reads the PE; the tool never asked it to.
assert_line "$OUT" "Disassembly:" "S1 --detail emits a disassembly block"
assert_line "$OUT" ">>> 14002100a: mov %gs:0x58,%rax" \
    "S1 faulting instruction shown and marked"
assert_line "$OUT" "140021000: mov %rbx,0x8(%rsp)" \
    "S1 disassembly starts at the function entry from the map"
# Bounded trailing context, cut on an instruction boundary. Stopping at a fixed
# byte count lands objdump mid-instruction and it renders the tail as `.byte`,
# which reads like the disassembler lost its place at the crash site.
assert_line "$OUT" "14002102b: pop %rdi" "S1 disassembly keeps 4 trailing instructions"
refute_line "$OUT" "14002102c: ret" "S1 disassembly stops after those 4"
refute_match "$OUT" '\.byte |\(bad\)' "S1 no mid-instruction truncation artifact"

# S7: exact, free, and better than any heuristic -- the recorded branch target
# IS the faulting function's entry, which is what proves the fault happened on
# its first call, in the prologue.
assert_line "$OUT" "Branch records (last branch taken, most recent first):" \
    "S7 branch records section present"
assert_line "$OUT" "from ?TestCaller@@YAHH@Z + 0x4e [0x14002004e]" \
    "S7 branch source resolved to the caller"
assert_line "$OUT" "to ?TestFaulty@@YAPEAXPEAI@Z + 0x0 [0x140021000] (function entry)" \
    "S7 branch target resolved, entry called out"

# S6: BP is ODD -- it cannot be a frame pointer. The walk followed it anyway
# and printed a fabricated frame ABOVE the stack scan, which was correct.
refute_match "$OUT" '^#1 ' "S6 no fabricated frame from the odd BP"
refute_match "$OUT" 'outside all known images' "S6 no fictional out-of-image frame"
refute_match "$OUT" 'recovered via frame-pointer chain' \
    "S6 no heuristic trace claimed from an unusable BP"

# S6b: the stack SCAN reconstructed a genuine chain and was demoted below the
# heuristic AND hidden behind --detail. With no frame list it is the best
# evidence there is, so it leads.
assert_line "$OUT" "Stack scan (return addresses found in the stack dump):" \
    "S6b stack scan section present"
assert_line "$OUT" "?TestCaller@@YAHH@Z + 0x53 [0x140020053] (stack scan)" \
    "S6b stack scan resolves the caller's return address"

# S3 (negative control): the RIGHT image must NOT be accused.
refute_match "$OUT" 'IMAGE DOES NOT MATCH' "S3 correct image raises no mismatch warning"

# The scan's promotion has to be checked on a run WITHOUT --detail, or the
# assertions above prove only that it still appears where it always did. A
# sabotage that put it back behind the flag went undetected until this ran.
echo ""
echo "-- same dump, no --detail --"
OUTP="$WORK/out-plain.txt"
run_decode "$OUTP" "plain run completes" --syms "$APP" --rsod "$LOG"
assert_line "$OUTP" "Stack scan (return addresses found in the stack dump):" \
    "S6b stack scan leads without --detail when there is no frame list"
assert_line "$OUTP" "?TestCaller@@YAHH@Z + 0x53 [0x140020053] (stack scan)" \
    "S6b stack scan resolves the caller without --detail"

# ═══════════════════════════════════════════════════════════════
# S3 -- the one that burned the day.
# ═══════════════════════════════════════════════════════════════
echo ""
echo "-- wrong-but-plausible image --"
OUTW="$WORK/out-wrong.txt"
run_decode "$OUTW" "wrong-image run completes" --syms "$WRONG:0x140000000" --rsod "$LOG"

assert_line "$OUTW" "!! IMAGE DOES NOT MATCH THE DUMP - symbols below are probably fiction:" \
    "S3 mismatch is announced loudly at the top"
assert_line "$OUTW" "- SizeOfImage is 0x40000, but the dump's loaded-image list records 0x30000 at base 0x140000000" \
    "S3 size gate names both sizes and the base"
assert_line "$OUTW" "- faulting PC 0x14002100a does not land on an instruction boundary" \
    "S3 instruction-boundary gate fires"
# The fictional symbol is still printed -- the tool answers, but no longer
# silently. What must never happen again is printing it with NO signal.
assert_line "$OUTW" "#0 ?WrongFunc@@YAXXZ + 0xa [0x14002100a + 0x2100a]" \
    "S3 the fictional symbol is still shown, but now flagged"

# ═══════════════════════════════════════════════════════════════
# S2 -- SizeOfImage. Every address in this fixture is past the old 128 KB
# guess, so a decoder that never reads the PE header rejects all of them.
# ═══════════════════════════════════════════════════════════════
echo ""
echo "-- SizeOfImage read from the PE (no map) --"
NOMAP="$WORK/nomap"; mkdir -p "$NOMAP"; cp "$APP" "$NOMAP/app.efi"
OUTN="$WORK/out-nomap.txt"
run_decode "$OUTN" "image-only run completes" --syms "$NOMAP/app.efi:0x140000000" --rsod "$LOG" --detail

refute_match "$OUTN" 'faulting PC .. invalid address|outside all known images' \
    "S2 PC past 128 KB is inside the image"
# S4 (image alone): no symbols, but the faulting instruction is still the answer.
assert_line "$OUTN" ">>> 14002100a: mov %gs:0x58,%rax" \
    "S4 image-only run still disassembles"

# ═══════════════════════════════════════════════════════════════
# S4 -- a map alone holds every symbol AND the preferred load address.
# ═══════════════════════════════════════════════════════════════
echo ""
echo "-- map alone --"
OUTM="$WORK/out-map.txt"
run_decode "$OUTM" "map-only run completes" --syms "$MAP" --rsod "$LOG"

assert_line "$OUTM" "#0 ?TestFaulty@@YAPEAXPEAI@Z + 0xa [0x14002100a + 0x2100a]" \
    "S4 map-only run resolves the frame"
refute_match "$OUTM" 'unrecognized file type' "S4 a .map is not rejected"

# A map-only run cannot disassemble; say so rather than printing nothing.
OUTMD="$WORK/out-map-detail.txt"
run_decode "$OUTMD" "map-only --detail run completes" --syms "$MAP" --rsod "$LOG" --detail
assert_line "$OUTMD" "Disassembly: unavailable (no image file for this module -- pass --syms <image>)" \
    "S1 --detail explains an absent disassembly instead of staying silent"

# ═══════════════════════════════════════════════════════════════
# S4 -- a RELOCATED image. Where the dump's module list disagrees with the PE
# header, the module list is the truth: the header states where the image WANTED
# to go and the firmware states where it went. Getting this backwards resolves
# every address to a symbol that is off by the relocation delta -- wrong, and
# wrong in a way that still looks like a plausible function name.
# ═══════════════════════════════════════════════════════════════
echo ""
echo "-- relocated image (dump base overrides the PE header) --"
OUTR="$WORK/out-reloc.txt"
run_decode "$OUTR" "relocated run completes" --syms "$APP" --rsod "$RELOG"

assert_line "$OUTR" "#0 ?TestFaulty@@YAPEAXPEAI@Z + 0xa [0x7e14100a + 0x2100a]" \
    "S4 relocated image resolves at the dump's base, not the PE header's"
refute_match "$OUTR" 'IMAGE DOES NOT MATCH' \
    "S3 a relocated image is not mistaken for the wrong image"

# Disassembling a relocated image means mapping the runtime address back
# through the preferred base; get that wrong and objdump decodes empty space.
OUTRD="$WORK/out-reloc-detail.txt"
run_decode "$OUTRD" "relocated --detail run completes" \
    --syms "$APP" --rsod "$RELOG" --detail
assert_line "$OUTRD" ">>> 14002100a: mov %gs:0x58,%rax" \
    "S1 relocated image disassembles at its LINK address"

# --dump had the same shape of bug as the disassembler: it drove nm with
# `img.elf`, so a map-only image dumped an empty section instead of the symbols
# it plainly holds. A map-only run also needs no architecture, and refusing to
# pick one made `--syms x.map --dump` impossible.
echo ""
echo "-- --dump from a map alone --"
DUMPO="$WORK/dump.txt"
if timeout 60 python3 "$DECODE" --syms "$MAP" --dump > "$DUMPO.raw" 2>"$DUMPO.err"; then
    norm < "$DUMPO.raw" > "$DUMPO"
    test_host_pass "map-only --dump completes with no --arch"
    assert_line "$DUMPO" "0x0000000000021000 ?TestFaulty@@YAPEAXPEAI@Z" \
        "map-only --dump lists symbols at their RVA"
    refute_match "$DUMPO" '0x-' "no negative RVA from absolute map symbols"
else
    test_host_fail "map-only --dump completes with no --arch"
    sed 's/^/      /' "$DUMPO.err" | head -3
fi

# ═══════════════════════════════════════════════════════════════
# PDB as a symbol source (P1-P3).
#
# On MSVC the PDB is the ONLY route to source lines -- /MAPINFO:LINES is a
# fatal error on 14.36 (LNK1117), so a map cannot carry them. 4.3.2 resolved
# PDB lines already, but only by letting llvm-addr2line DISCOVER the file
# under the basename the PE embeds, and said nothing when that failed. A
# renamed PDB is the normal case, not an edge case: release artifacts get
# versioned names when they are archived, so the PDB sits right there, matched
# and unused, and the reader sees a decode with no lines and no reason given.
#
# Line RESOLUTION is not tested here -- that needs a real MSVC PDB, which this
# tree cannot build. The synthetic .pdb is a valid MSF carrying a real
# CodeView identity and nothing else, which is exactly enough to exercise
# every DECISION: which file to use, whether to refuse it, and what to say.
# ═══════════════════════════════════════════════════════════════
echo ""
echo "-- PDB as a symbol source --"
PD="$WORK/pdb"; mkdir -p "$PD"
python3 "$MAKE_FIXTURE" "$PD" --pdb >/dev/null 2>&1 \
    || test_host_fail "PDB fixture builds"
PAPP="$PD/app.efi"
PLOG="$PD/console.log"

# The PE must actually carry the CodeView record the rest of this depends on.
if "$DECODE" --syms "$PAPP" --rsod "$PLOG" --detail 2>&1 >/dev/null \
        | grep -q 'app.pdb'; then
    test_host_pass "the PE's embedded PDB name is read"
else
    test_host_fail "the PE's embedded PDB name is read"
fi

# The report must say HOW the PDB was found, not merely that one was. Without
# this the two discovery paths are indistinguishable in the output, and
# disabling the exact-name lookup changed nothing detectable -- the GUID scan
# quietly found the same file, so the fast path was untested.
OUTB="$WORK/out-pdb-beside.txt"
run_decode "$OUTB" "PDB beside the image, embedded name" \
    --syms "$PAPP" --rsod "$PLOG" --detail
assert_line "$OUTB" "Symbol sources: app.map (map, linked 0x6a8f3db9), app.pdb (PDB, beside the image)" \
    "P3 a PDB under the embedded name is found by name, not by scan"

# Debian and Ubuntu install LLVM VERSIONED (llvm-addr2line-22); the bare name
# comes only with the `llvm` metapackage, which installing clang does not pull
# in. Asking PATH for the bare name alone said "llvm-addr2line not on PATH"
# with the tool sitting in /usr/bin -- and every PDB case above went dark on
# Ubuntu 26.04. A PATH holding ONLY a versioned name proves the lookup reaches
# it on any host, this one included (whatever spelling it has).
LLVM_A2L="$(command -v llvm-addr2line)"
if [[ -z "$LLVM_A2L" ]]; then
    a2l_v="$(compgen -c llvm-addr2line- | grep -xE 'llvm-addr2line-[0-9]+' \
             | sort -t- -k3 -n | tail -1)"
    [[ -n "$a2l_v" ]] && LLVM_A2L="$(command -v "$a2l_v")"
fi
if [[ -z "$LLVM_A2L" ]]; then
    test_host_fail "llvm-addr2line (any version) is on PATH -- the PDB cases need it"
else
    VBIN="$WORK/versioned-llvm"; mkdir -p "$VBIN"
    for t in python3 timeout sed grep head objdump nm addr2line c++filt; do
        ln -s "$(command -v "$t")" "$VBIN/$t" 2>/dev/null
    done
    ln -s "$LLVM_A2L" "$VBIN/llvm-addr2line-99"
    OUTV="$WORK/out-pdb-versioned.txt"
    PATH="$VBIN" run_decode "$OUTV" "PDB beside the image, only a versioned llvm-addr2line" \
        --syms "$PAPP" --rsod "$PLOG" --detail
    assert_line "$OUTV" "Symbol sources: app.map (map, linked 0x6a8f3db9), app.pdb (PDB, beside the image)" \
        "a versioned llvm-addr2line (Debian/Ubuntu's only name) is found"
fi

# P2/B: the PDB is present under a DIFFERENT name. 4.3.2 resolved nothing and
# said nothing; the file is right there.
mv "$PD/app.pdb" "$PD/app-1.2.3.efi.pdb"

# P1/A: --pdb names it explicitly.
OUTP="$WORK/out-pdb-named.txt"
run_decode "$OUTP" "--pdb names a PDB" \
    --syms "$PAPP" --pdb "$PD/app-1.2.3.efi.pdb" --rsod "$PLOG" --detail
assert_line "$OUTP" "Symbol sources: app.map (map, linked 0x6a8f3db9), app-1.2.3.efi.pdb (PDB, named)" \
    "P1 the named PDB is reported as the symbol source"

# P3/C: with no --pdb, a renamed PDB is still found -- by CodeView GUID/age,
# not by filename. This is the case that makes --pdb unnecessary in practice.
OUTD="$WORK/out-pdb-guid.txt"
run_decode "$OUTD" "renamed PDB run completes" \
    --syms "$PAPP" --rsod "$PLOG" --detail
assert_line "$OUTD" "Symbol sources: app.map (map, linked 0x6a8f3db9), app-1.2.3.efi.pdb (PDB, matched by GUID)" \
    "P3 a renamed PDB is found by its CodeView GUID"

# P3/C: a PDB from a DIFFERENT build must be refused, not trusted. Same class
# of protection as the image/dump gates -- a wrong PDB gives wrong LINES,
# which are believed precisely because they are so specific.
OUTM="$WORK/out-pdb-mismatch.txt"
run_decode "$OUTM" "mismatched PDB run completes" \
    --syms "$PAPP" --pdb "$PD/mismatched.pdb" --rsod "$PLOG" --detail
assert_line "$OUTM" "!! PDB DOES NOT MATCH THE IMAGE - ignoring it for line numbers:" \
    "P3 a mismatched PDB is refused loudly"
refute_match "$OUTM" 'mismatched\.pdb \(PDB' \
    "P3 a refused PDB is not then used as a symbol source"

# P2/B: with no PDB at all, say so and say why -- the silent case.
rm -f "$PD/app-1.2.3.efi.pdb" "$PD/mismatched.pdb"
OUTN="$WORK/out-pdb-absent.txt"
run_decode "$OUTN" "no-PDB run completes" --syms "$PAPP" --rsod "$PLOG" --detail
assert_line "$OUTN" "No PDB: image embeds 'app.pdb', not found beside the image - no line numbers" \
    "P2 an absent PDB is explained, not silent"
assert_line "$OUTN" "Symbol sources: app.map (map, linked 0x6a8f3db9)" \
    "P2 the sources actually used are named"

# A .pdb is NOT self-sufficient the way a .map is -- it carries no section
# table, and llvm-symbolizer refuses it as an object outright. Naming one with
# no image must say that, rather than accepting the run and printing a report
# with no symbols in it, which is what "accept a .pdb like a .map" first did.
python3 "$MAKE_FIXTURE" "$PD" --pdb >/dev/null 2>&1
POERR="$WORK/pdb-only.err"
if timeout 60 python3 "$DECODE" --syms "$PD/app.pdb" --rsod "$PLOG" \
        >/dev/null 2>"$POERR"; then
    test_host_fail "a .pdb alone is refused, not silently useless"
else
    if grep -q 'resolves lines only alongside its image' "$POERR"; then
        test_host_pass "a .pdb alone is refused, not silently useless"
    else
        test_host_fail "a .pdb alone is refused with a useful message"
        sed 's/^/      /' "$POERR" | head -2
    fi
fi
POERR2="$WORK/pdb-flag-only.err"
if timeout 60 python3 "$DECODE" --pdb "$PD/app.pdb" --rsod "$PLOG" \
        >/dev/null 2>"$POERR2"; then
    test_host_fail "--pdb with no --syms is refused"
elif grep -q 'needs the image it belongs to' "$POERR2"; then
    test_host_pass "--pdb with no --syms is refused"
else
    test_host_fail "--pdb with no --syms is refused with a useful message"
fi

# ── an all-zero CodeView GUID is NOT an identity ──────────────
#
# AXL's own images record exactly this: a CodeView record whose GUID is 16 zero
# bytes, age 1. Formatted, that is a non-empty string and therefore truthy, so
# "this image records no identity" was carried around as though it WERE one --
# and then used both to accuse a PDB and to acquit one. Same class as the
# wrong-artifact gate fixed in 4.3.4: a comparison that cannot discriminate is
# worse than no comparison, because it still prints a verdict.
echo ""
echo "-- an image that records no identity --"
ZG="$WORK/zeroguid"; mkdir -p "$ZG"
python3 "$MAKE_FIXTURE" "$ZG" --pdb --zero-guid >/dev/null 2>&1 \
    || test_host_fail "zero-GUID fixture builds"

# A real PDB sits beside a zero-GUID image, under the name the PE embeds. The
# two identities cannot be compared, and "the question could not be asked" is
# not a refutation -- so the PDB must be USED, not refused.
OUTZ1="$WORK/out-zeroguid-beside.txt"
run_decode "$OUTZ1" "zero-GUID image + PDB beside it" \
    --syms "$ZG/app.efi" --rsod "$ZG/console.log" --detail
assert_line "$OUTZ1" "Symbol sources: app.map (map, linked 0x6a8f3db9), app.pdb (PDB, beside the image)" \
    "Z1 a PDB beside an image that records no GUID is used, not accused"
refute_line "$OUTZ1" "!! PDB DOES NOT MATCH THE IMAGE - ignoring it for line numbers:" \
    "Z1 an unrecorded identity is not reported as a mismatch"

# The other direction. Take the by-name candidate away so only the GUID scan is
# left, and leave a renamed PDB that also records nothing. Two artifacts that
# both record no identity must not "match" -- that asserts a pairing from the
# absence of evidence on both sides.
rm -f "$ZG/app.pdb"
OUTZ2="$WORK/out-zeroguid-scan.txt"
run_decode "$OUTZ2" "zero-GUID image + zero-GUID renamed PDB" \
    --syms "$ZG/app.efi" --rsod "$ZG/console.log" --detail
assert_line "$OUTZ2" "No PDB: image embeds 'app.pdb', not found beside the image - no line numbers" \
    "Z2 two absent identities do not match each other"
refute_match "$OUTZ2" 'matched by GUID' \
    "Z2 no PDB is claimed as matched by GUID"

# Z3 -- and NOT the other way round. "Records nothing" is only unanswerable
# when it is the IMAGE that records nothing. When the image names a GUID, that
# GUID came from the PDB its toolchain generated, so the PDB it was built
# against records the same one; a PDB recording all zeros is therefore a
# DIFFERENT artifact, and that is an inference, not an absence of evidence.
# Treating both sides alike accepts it silently and hands the reader line
# numbers from the wrong build -- believed precisely because they are specific.
ZGX="$WORK/zeroguid-pdb"; mkdir -p "$ZGX"
python3 "$MAKE_FIXTURE" "$ZGX" --pdb >/dev/null 2>&1
cp "$ZG/renamed-zero.pdb" "$ZGX/app.pdb"      # real-GUID image, identity-less PDB
OUTZ3="$WORK/out-zeroguid-pdb.txt"
run_decode "$OUTZ3" "real-GUID image + zero-GUID PDB" \
    --syms "$ZGX/app.efi" --rsod "$ZGX/console.log" --detail
assert_line "$OUTZ3" "!! PDB DOES NOT MATCH THE IMAGE - ignoring it for line numbers:" \
    "Z3 a PDB recording no identity is refused by an image that records one"
refute_match "$OUTZ3" 'app\.pdb \(PDB' \
    "Z3 the refused PDB is not then used as a symbol source"

# ═══════════════════════════════════════════════════════════════
# Real MSVC PE + PDB, opt-in.
#
# Everything above proves which PDB gets CHOSEN. None of it proves a line
# number is right, because a PDB that resolves lines cannot be synthesized
# without MSVC -- the fixture's .pdb is a valid MSF carrying an identity and
# no line table at all, deliberately, so that it cannot appear to pass this.
#
# Point RSOD_PDB_FIXTURE at a directory holding a matched PE/PDB/map trio and
# a dump, plus RSOD_PDB_EXPECT set to the `file:line` the faulting frame must
# resolve to. No default path: the corpus lives outside the repo, and baking
# in someone's home directory would make this test pass on one machine and
# skip everywhere else while looking identical.
# ═══════════════════════════════════════════════════════════════
echo ""
echo "-- real MSVC PDB (opt-in) --"
if [[ -z "${RSOD_PDB_FIXTURE:-}" ]]; then
    echo "  SKIP: RSOD_PDB_FIXTURE not set (real MSVC PE+PDB line numbers)"
elif [[ ! -d "$RSOD_PDB_FIXTURE" ]]; then
    test_host_fail "RSOD_PDB_FIXTURE is a directory"
elif [[ -z "${RSOD_PDB_EXPECT:-}" ]]; then
    test_host_fail "RSOD_PDB_EXPECT names the expected file:line"
else
    RF="$WORK/realpdb"; rm -rf "$RF"; cp -r "$RSOD_PDB_FIXTURE" "$RF"
    R_EFI=$(ls "$RF"/*.efi 2>/dev/null | head -1)
    R_PDB=$(ls "$RF"/*.pdb 2>/dev/null | head -1)
    R_LOG=$(ls "$RF"/*rsod*.log "$RF"/*.log 2>/dev/null | head -1)
    if [[ -z "$R_EFI" || -z "$R_PDB" || -z "$R_LOG" ]]; then
        test_host_fail "fixture has a .efi, a .pdb and a dump"
    else
        test_host_pass "fixture has a .efi, a .pdb and a dump"

        # (i) discovered under the name the PE embeds.
        OUTR1="$WORK/out-realpdb-1.txt"
        run_decode "$OUTR1" "real PDB, discovered" --syms "$R_EFI" --rsod "$R_LOG"
        if grep -qF -- "$RSOD_PDB_EXPECT" "$OUTR1"; then
            test_host_pass "real PDB resolves $RSOD_PDB_EXPECT"
        else
            test_host_fail "real PDB resolves $RSOD_PDB_EXPECT"
            grep -m1 '^#0 ' "$OUTR1" | sed 's/^/      got: /'
        fi

        # (ii) RENAMED, with no --pdb. This is the reported gap: archived
        # artifacts get versioned names, and the file is then present, matched
        # and silently unused. Found by CodeView identity, not by filename.
        mv "$R_PDB" "$RF/renamed-9.9.9.efi.pdb"
        OUTR2="$WORK/out-realpdb-2.txt"
        run_decode "$OUTR2" "real PDB, renamed" --syms "$R_EFI" --rsod "$R_LOG"
        if grep -qF -- "$RSOD_PDB_EXPECT" "$OUTR2"; then
            test_host_pass "a renamed real PDB still resolves, unaided"
        else
            test_host_fail "a renamed real PDB still resolves, unaided"
            grep -m1 '^#0 ' "$OUTR2" | sed 's/^/      got: /'
        fi

        # (iii) named explicitly.
        OUTR3="$WORK/out-realpdb-3.txt"
        run_decode "$OUTR3" "real PDB, named" \
            --syms "$R_EFI" --pdb "$RF/renamed-9.9.9.efi.pdb" --rsod "$R_LOG"
        if grep -qF -- "$RSOD_PDB_EXPECT" "$OUTR3"; then
            test_host_pass "--pdb resolves the renamed real PDB"
        else
            test_host_fail "--pdb resolves the renamed real PDB"
            grep -m1 '^#0 ' "$OUTR3" | sed 's/^/      got: /'
        fi

        # (iv) absent: no lines, and the reason said out loud.
        mkdir -p "$RF/nopdb" && cp "$R_EFI" "$R_LOG" "$RF/nopdb/" 2>/dev/null
        cp "$RF"/*.map "$RF/nopdb/" 2>/dev/null || true
        OUTR4="$WORK/out-realpdb-4.txt"
        run_decode "$OUTR4" "real image, no PDB" \
            --syms "$RF/nopdb/$(basename "$R_EFI")" \
            --rsod "$RF/nopdb/$(basename "$R_LOG")"
        refute_match "$OUTR4" "$(printf '%s' "$RSOD_PDB_EXPECT" | sed 's/[].[^$\\*]/\\&/g')" \
            "no PDB means no line numbers"
        if grep -qE '^No PDB: image embeds .* - no line numbers$' "$OUTR4"; then
            test_host_pass "the absent PDB is explained by name"
        else
            test_host_fail "the absent PDB is explained by name"
        fi
    fi
fi

# ═══════════════════════════════════════════════════════════════
# S8 + the --file/--rsod rename.
# ═══════════════════════════════════════════════════════════════
echo ""
echo "-- CLI surface --"
HELP="$WORK/help.txt"
timeout 60 python3 "$DECODE" --help 2>/dev/null | norm > "$HELP"

assert_line "$HELP" "# PE with a sibling linker map - no ELF, no PDB" \
    "S8 help shows the PE + map workflow"
assert_line "$HELP" "rsod-decode.py --syms app.map --rsod putty.txt" \
    "S8 help leads with the x64 linker-map case"
assert_line "$HELP" "rsod-decode.py --syms app.so --rsod putty.txt" \
    "S8 help leads with the AArch64 unstripped-ELF case"
assert_line "$HELP" "# Raw terminal capture: the dump is embedded in unrelated console output" \
    "S8 help states --rsod may be a whole console capture"

assert_line "$HELP" "# Naming both files instead registers two separate images, not one." \
    "S8 help states that two --syms for one module do not combine"

# The old spellings are GONE, and that is the point of the change rather than a
# side effect of it. `--image` accepted a .map, a .pdb and three flavours of
# ELF -- five of the six things it took were not images -- while `--map` and
# `--debug` were aliases into the same list, not modes. Keeping any of them as
# a silent alias would keep that reading alive in every script and every bug
# report, which is how "the gate is skipped in --map mode" came to be written
# about a condition that was never about a mode.
for dead in --image --map --debug; do
    DERR="$WORK/dead$dead.err"
    if timeout 60 python3 "$DECODE" "$dead" "$APP" --rsod "$LOG" \
            >/dev/null 2>"$DERR"; then
        test_host_fail "$dead is refused, not silently accepted"
    elif grep -q -- "unrecognized arguments: $dead" "$DERR"; then
        test_host_pass "$dead is refused, not silently accepted"
    else
        test_host_fail "$dead is refused with argparse's own error"
        sed 's/^/      /' "$DERR" | head -2
    fi
done

# `--rsod` is the name now; `--file` keeps working so existing scripts do not
# break on a patch release.
OUTF="$WORK/out-file-alias.txt"
run_decode "$OUTF" "--file alias run completes" --syms "$APP" --file "$LOG"
assert_line "$OUTF" "#0 ?TestFaulty@@YAPEAXPEAI@Z + 0xa [0x14002100a + 0x2100a]" \
    "--file still accepted as an alias for --rsod"

# ═══════════════════════════════════════════════════════════════
# The mismatch has to survive the machine-readable path too, or a CI consumer
# gets the fiction with none of the signal.
# ═══════════════════════════════════════════════════════════════
echo ""
echo "-- json --"
JSONW="$WORK/wrong.json"
timeout 60 python3 "$DECODE" --syms "$WRONG:0x140000000" --rsod "$LOG" --json 2>/dev/null > "$JSONW"
if python3 -c "
import json,sys
d = json.load(open('$JSONW'))
w = d.get('image_warnings') or []
sys.exit(0 if any('SizeOfImage' in x for x in w) else 1)
" 2>/dev/null; then
    test_host_pass "S3 mismatch reaches --json as image_warnings"
else
    test_host_fail "S3 mismatch reaches --json as image_warnings"
fi

# ═══════════════════════════════════════════════════════════════
# The ELF/DWARF path is what everything in THIS tree produces, and it had no
# test either. It is not what the PE work changed, which is exactly why it
# needs one: a refactor of the shared resolver, the shared disassembler or the
# shared frame renderer breaks it silently and no fixture here would notice.
# ═══════════════════════════════════════════════════════════════

# insn_at <binary> <symbol> <N | /ERE/> -- the hex address of a REAL
# instruction boundary in <symbol>: its Nth instruction (1-based), or the first
# whose text matches ERE. Never an offset picked by hand: how many bytes a
# prologue takes is the compiler's choice, and the image/dump validator rightly
# calls a mid-instruction PC fiction. The ELF probe's `+ 0xf` was one -- a
# boundary under AlmaLinux's gcc, mid-instruction under Ubuntu's, whose
# default -fcf-protection leads every function with a 4-byte endbr64.
insn_at() {
    objdump -d --no-show-raw-insn "$1" \
        | awk -v sym="<$2>:" -v n="$3" '
            BEGIN { if (n ~ /^\/.*\/$/) re = substr(n, 2, length(n) - 2) }
            index($0, sym) { f = 1; next }
            f && /^$/ { exit }
            f && /^ *[0-9a-f]+:/ { c++
                if ((re != "" && $0 ~ re) || (re == "" && c == n)) {
                    sub(":", "", $1); print $1; exit } }'
}

echo ""
echo "-- ELF/DWARF path still works --"
if ! command -v gcc >/dev/null; then
    echo "  SKIP: gcc not on PATH (ELF regression guard)"
else
    cat > "$WORK/elfprobe.c" <<'EOF'
int deep_function(int x) { volatile int *p = 0; return *p + x; }
int middle_function(int x) { return deep_function(x + 1); }
int main(void) { return middle_function(41); }
EOF
    # -no-pie so the link addresses are absolute and stable, as a UEFI .debug's
    # are; the RSOD below is written against them.
    if ! gcc -g -O0 -no-pie -o "$WORK/elfprobe" "$WORK/elfprobe.c" 2>/dev/null; then
        test_host_fail "ELF probe builds"
    else
        # The load through the NULL pointer: the instruction that faults.
        FAULT_VA=$((0x$(insn_at "$WORK/elfprobe" deep_function '/\(%rax\)/')))
        CALLER_VA=$(nm "$WORK/elfprobe" | awk '$3 == "middle_function" { print $1 }')
        cat > "$WORK/elf-rsod.txt" <<EOF
!!!! X64 Exception Type - 0e(#PF)  CPU Apic ID - 00000000 !!!!
RIP  - $(printf '%016X' $FAULT_VA), CS  - 0000000000000038
RAX  - 0000000000000000, RCX - ${CALLER_VA}
CR2 - 0000000000000000
EOF
        OUTE="$WORK/out-elf.txt"
        run_decode "$OUTE" "ELF run completes" \
            --syms "$WORK/elfprobe:0x0" --rsod "$WORK/elf-rsod.txt" --detail

        # DWARF gives what a map never can: the exact source line.
        # The path is rendered shortened and lives under a mktemp dir, so it is
        # the one field here that cannot be pinned literally.
        if grep -qE '^#0 deep_function \S*elfprobe\.c:1 \[0x[0-9a-f]+ \+ 0x[0-9a-f]+\]$' "$OUTE"; then
            test_host_pass "ELF frame resolves to function + source line"
        else
            test_host_fail "ELF frame resolves to function + source line"
            grep -m1 '^#0 ' "$OUTE" | sed 's/^/      got: /'
        fi
        assert_line "$OUTE" "Cause: Page fault — NULL pointer dereference" \
            "ELF diagnosis still reads CR2"
        assert_line "$OUTE" "Disassembly:" "ELF --detail still disassembles"
        refute_match "$OUTE" 'IMAGE DOES NOT MATCH' \
            "an ELF with no dump image list is not accused of mismatching"

        # ── ELF WITH A SIBLING .map, on the binutils path ──────────
        #
        # An EDK2 build leaves a .map next to the module, so this pairing is
        # ordinary, not exotic. It is also the one case that distinguishes "a
        # PE, addressed against its link base" from "an ELF, already addressed
        # the way the offset is" -- and a shared helper that keyed off
        # `efi_path` alone got it wrong, adding the map's preferred base to an
        # ELF address and decoding empty space.
        #
        # The failing `gdb` shim is load-bearing twice over: gdb handles this
        # case itself and masks the bug entirely, AND a gdb that answers
        # nothing is what proves the objdump fallback is reached at all --
        # which a bare `return` used to prevent.
        mkdir -p "$WORK/nogdb"
        printf '#!/bin/sh\nexit 1\n' > "$WORK/nogdb/gdb"
        chmod +x "$WORK/nogdb/gdb"

        ELFMAP="$WORK/elfmap"; mkdir -p "$ELFMAP"
        cp "$WORK/elfprobe" "$ELFMAP/probe.so"
        FN_VA=$(nm "$WORK/elfprobe" | awk '$3 == "deep_function" { print $1 }')
        cat > "$ELFMAP/probe.map" <<EOF
 probe

 Preferred load address is 0000000000400000

  Address         Publics by Value              Rva+Base               Lib:Object

 0001:00000144       deep_function              ${FN_VA} f   probe.obj
EOF
        OUTEM="$WORK/out-elfmap.txt"
        PATH="$WORK/nogdb:$PATH" timeout 60 python3 "$DECODE" \
            --syms "$ELFMAP/probe.so:0x0" --rsod "$WORK/elf-rsod.txt" --detail \
            > "$OUTEM.raw" 2>"$OUTEM.err"
        norm < "$OUTEM.raw" > "$OUTEM"
        if grep -q '^RSOD Decoder' "$OUTEM"; then
            test_host_pass "ELF + sibling .map run completes (no gdb)"
        else
            test_host_fail "ELF + sibling .map run completes (no gdb)"
            sed 's/^/      /' "$OUTEM.err" | head -3
        fi
        assert_line "$OUTEM" "Disassembly:" \
            "an ELF with a sibling .map still disassembles"
        refute_match "$OUTEM" 'Disassembly: unavailable' \
            "the map's preferred base is not added to an ELF address"
        refute_match "$OUTEM" 'IMAGE DOES NOT MATCH' \
            "an ELF with a sibling .map is not accused of mismatching"

        # ── AXL's OWN crash-report format ─────────────────────────
        #
        # drivers/crashhandler/report.c writes this, and it is the format the
        # decoder read WORST: the registers and the faulting PC came through
        # (they look like the Dell `REG=VALUE` shape) and everything that makes
        # the report worth writing did not -- the `Image:` line stating the
        # load base, the `Loaded Images:` table, and every frame of the `Stack
        # Trace:` section. The report's own last line tells the reader to run
        # this script.
        #
        # test-crashhandler.sh proves this end to end against a REAL crash, but
        # it needs QEMU and a built tree. This is the same claim in 2 seconds.
        #
        # The probe is relinked LOW here on purpose: a UEFI image is linked at
        # 0 and loaded high, so `offset = addr - base` is what indexes its
        # DWARF. A host binary linked at 0x400000 cannot model that.
        if gcc -g -O0 -nostdlib -e main -Wl,-Ttext=0x1000 \
                -o "$WORK/probelow" "$WORK/elfprobe.c" 2>/dev/null; then
            test_host_pass "low-linked probe builds (UEFI-shaped)"
            # The frame addresses must be REAL instruction boundaries.
            # Picking round offsets (+0x10, +0x8) put both mid-instruction and
            # the image/dump validator correctly called the report fiction --
            # the gate was right and the fixture was wrong, which is the good
            # way round, but only visible because the gate exists.
            CR_BASE=$((0x7E120000))
            OFF0=$((0x$(insn_at "$WORK/probelow" deep_function 5)))
            OFF1=$((0x$(insn_at "$WORK/probelow" middle_function 3)))
            PC0=$((CR_BASE + OFF0))
            PC1=$((CR_BASE + OFF1))
            cat > "$WORK/crash-report.txt" <<EOF
UEFI Crash Report
==================
Exception:    #UD (Invalid Opcode) at $(printf '0x%016X' $PC0)
Image:        probelow (base 0x7E120000, size 0x10000)
Offset:       $(printf '0x%X' $OFF0)
Architecture: X64

Registers:
  RAX=0000000000000000  RBX=0000000000000000
  RIP=$(printf '%016X' $PC0)  RFLAGS=0000000000010246
  CR2=0000000000000000  ErrCode=0000000000000000

Stack Trace:
  $(printf '0x%016X' $PC0)  probelow+$(printf '0x%X' $OFF0)
  $(printf '0x%016X' $PC1)  probelow+$(printf '0x%X' $OFF1)
  0x0000000000000000  ???

Loaded Images:
  Base               Size       Name
  0x000000007E120000 0x010000  probelow
  0x0000000047683000 0x0D2000  DxeCore

Decode with debug symbols:
  rsod-decode.py --syms <build>/probelow.so --rsod crash-report.txt
EOF
            # No :BASE and no --base -- the report states the base twice over.
            OUTCR="$WORK/out-crashreport.txt"
            PATH="$WORK/nogdb:$PATH" timeout 60 python3 "$DECODE" \
                --syms "$WORK/probelow" --rsod "$WORK/crash-report.txt" --detail \
                > "$OUTCR.raw" 2>"$OUTCR.err"
            norm < "$OUTCR.raw" > "$OUTCR"
            if grep -q '^RSOD Decoder' "$OUTCR"; then
                test_host_pass "AXL crash report decodes"
            else
                test_host_fail "AXL crash report decodes"
                sed 's/^/      /' "$OUTCR.err" | head -3
            fi
            # The base came from the report, so the frames resolve; without it
            # every address here is "outside all known images".
            if grep -qE "^#0 deep_function \S*elfprobe\.c:1 \[$(printf '0x%x' $PC0) \+ $(printf '0x%x' $OFF0)\]\$" "$OUTCR"; then
                test_host_pass "crash-report base inferred; frame 0 resolves"
            else
                test_host_fail "crash-report base inferred; frame 0 resolves"
                grep -m1 '^#0 ' "$OUTCR" | sed 's/^/      got: /'
            fi
            # The `Stack Trace:` section is a REAL frame list. Dropping it left
            # the FP-chain fallback to invent a one-frame trace instead.
            if grep -qE "^#1 middle_function \S*elfprobe\.c:2 \[$(printf '0x%x' $PC1) \+ $(printf '0x%x' $OFF1)\]\$" "$OUTCR"; then
                test_host_pass "crash-report stack trace is rendered, not re-derived"
            else
                test_host_fail "crash-report stack trace is rendered, not re-derived"
                grep -m1 '^#1 ' "$OUTCR" | sed 's/^/      got: /'
            fi
            refute_match "$OUTCR" 'IMAGE DOES NOT MATCH' \
                "the image the crash report names is not flagged as wrong"
            refute_match "$OUTCR" 'recovered via frame-pointer chain' \
                "a real frame list is not replaced by the FP heuristic"

            # ── one source at a time ──────────────────────────────
            #
            # The report states the load base TWICE -- on the `Image:` line and
            # again in the `Loaded Images:` table -- so the run above cannot
            # tell which one supplied it, and sabotaging either left the suite
            # green. Redundancy is the right design and a bad test: each
            # source needs a fixture where it is the only one.
            decode_variant() {   # <file>; sets $VOUT
                VOUT="$1.out"
                PATH="$WORK/nogdb:$PATH" timeout 60 python3 "$DECODE" \
                    --syms "$WORK/probelow" --rsod "$1" --detail \
                    > "$VOUT.raw" 2>"$VOUT.err"
                norm < "$VOUT.raw" > "$VOUT"
            }
            # The expectation is ABSOLUTE, computed from the fixture rather
            # than read back from another run of the tool. Comparing a variant
            # to the baseline run cannot fail: a defect that breaks base
            # inference breaks both, and the two then agree on being wrong.
            want_frame0() {   # <file> <label>
                if grep -qE "^#0 deep_function \S*elfprobe\.c:1 \[$(printf '0x%x' $PC0) \+ $(printf '0x%x' $OFF0)\]\$" "$1"; then
                    test_host_pass "$2"
                else
                    test_host_fail "$2"
                    grep -m1 '^#0 ' "$1" | sed 's/^/      got: /'
                fi
            }

            # The base is stated THREE times, not two: the `Image:` line, the
            # loaded-image table, and every named stack frame (`name+0xoff`
            # gives base = pc - off). So each variant also blanks the frame
            # names to `???` -- the same thing the crash handler writes for a
            # frame it could not attribute -- or the trace supplies the base
            # and the variant proves nothing about the source it meant to
            # isolate. Both variants passed under sabotage until this.
            blank_frame_names() { sed 's/  probelow+0x[0-9A-Fa-f]*/  ???/'; }

            # (a) the `Image:` line alone -- no table, no attributed frames.
            sed '/^Loaded Images:/,/^$/d' "$WORK/crash-report.txt" \
                | blank_frame_names > "$WORK/cr-no-table.txt"
            refute_match "$WORK/cr-no-table.txt" '^Loaded Images:' \
                "variant (a) really has no loaded-image table"
            refute_match "$WORK/cr-no-table.txt" 'probelow\+0x' \
                "variant (a) really has no attributed frames"
            decode_variant "$WORK/cr-no-table.txt"
            want_frame0 "$VOUT" \
                "base comes from the Image: line when the table is absent"

            # (b) the loaded-image table alone -- no `Image:` line.
            sed '/^Image: /d' "$WORK/crash-report.txt" \
                | blank_frame_names > "$WORK/cr-no-image.txt"
            refute_match "$WORK/cr-no-image.txt" '^Image: ' \
                "variant (b) really has no Image: line"
            refute_match "$WORK/cr-no-image.txt" 'probelow\+0x' \
                "variant (b) really has no attributed frames"
            decode_variant "$WORK/cr-no-image.txt"
            want_frame0 "$VOUT" \
                "base comes from the loaded-image table when Image: is absent"

            # (c) TWO reports in one capture -- a reboot loop writes the report
            # every boot, so a console log holding several is the normal case,
            # not a contrived one. Section scoping is what stops the second
            # report's frames being appended to the first's.
            {
                cat "$WORK/crash-report.txt"
                sed 's/^  0x00000000000000/  0x00000000CAFEF0/' \
                    "$WORK/crash-report.txt"
            } > "$WORK/cr-twice.txt"
            decode_variant "$WORK/cr-twice.txt"
            refute_match "$VOUT" 'cafef0' \
                "a second report in the same capture does not leak frames"
        else
            test_host_fail "low-linked probe builds (UEFI-shaped)"
        fi
    fi
fi

# ═══════════════════════════════════════════════════════════════
# AARCH64. The PE + .map workflow is an MSVC/x64 shape, but this tree
# cross-builds aa64 with gcc and ships .so/.debug ELFs -- and the resolver, the
# disassembler and the frame-pointer walk are all shared. The decoder needs
# AArch64 binutils, found by its Toolchain ladder (an explicit
# AXL_AA64_BINUTILS_PREFIX, the SDK's toolchain from axl-toolchains.conf, an
# aarch64-none-elf- on PATH, the distro's aarch64-linux-gnu-), so an x64-only
# suite proves nothing about whether it finds and names them.
#
# The probe is built with the aa64 TREE's own compiler (AXL_TC_GCC), else the
# one scripts/axl-toolchains.conf names -- what a tree would be configured
# with; the x64-only CI suite configures no aa64 tree. Never a distro cross
# name: aarch64-linux-gnu-gcc is a package AlmaLinux has and Ubuntu 26.04 does
# not, and this whole section SKIPPED there. A missing toolchain is a FAIL by
# name: the SDK cannot be built without it.
# ═══════════════════════════════════════════════════════════════
echo ""
echo "-- AARCH64 .so path --"
AA_CONF="$PROJECT_DIR/scripts/axl-toolchains.conf"
AA_TREE="$(test_build_dir aa64)"
AA_GCC="" AA_OBJDUMP="" AA_PREFIX=""
if [[ -f "$AA_TREE/CMakeCache.txt" ]]; then
    AA_GCC=$(sed -n '/^AXL_TC_GCC:INTERNAL=/{s///p;q;}' "$AA_TREE/CMakeCache.txt")
    AA_PREFIX=$(sed -n '/^AXL_TC_BINUTILS_PREFIX:INTERNAL=/{s///p;q;}' "$AA_TREE/CMakeCache.txt")
    AA_FROM="$AA_TREE/CMakeCache.txt"
else
    AA_GCC=$(sed -n '/^AXL_AA64_GCC_DEFAULT=/{s///;s/"//g;p;q;}' "$AA_CONF")
    AA_PREFIX=$(sed -n '/^AXL_AA64_BINUTILS_PREFIX_DEFAULT=/{s///;s/"//g;p;q;}' "$AA_CONF")
    AA_FROM="$AA_CONF"
fi
AA_GCC=$(command -v "$AA_GCC") || AA_GCC=""
AA_OBJDUMP=$(command -v "${AA_PREFIX}objdump") || AA_OBJDUMP=""
if [[ -z "$AA_GCC" || -z "$AA_OBJDUMP" || -z "$AA_PREFIX" ]]; then
    test_host_fail "AARCH64 toolchain named by $AA_FROM is installed (scripts/install-toolchain.sh aa64)"
else
    # -nostdlib: the toolchain is freestanding, which is also what a UEFI
    # module is built like.
    if ! "$AA_GCC" -g -O0 -nostdlib -e main \
            -o "$WORK/aaprobe.so" "$WORK/elfprobe.c" 2>"$WORK/aaprobe.err"; then
        test_host_fail "AARCH64 probe builds"
        sed 's/^/      /' "$WORK/aaprobe.err" | head -3
    else
        AA_FAULT=$("$AA_OBJDUMP" -d --no-show-raw-insn "$WORK/aaprobe.so" \
            | awk '/<deep_function>:/ { f=1; next } f && /ldr\tw1, \[x0\]/ { print $1; exit }' \
            | tr -d ':')
        if [[ -z "$AA_FAULT" ]]; then
            test_host_fail "AARCH64 probe has the expected faulting insn"
        else
            test_host_pass "AARCH64 probe has the expected faulting insn"
            cat > "$WORK/aa-rsod.txt" <<EOF
Synchronous Exception at 0x00000000${AA_FAULT}
X0 0x0000000000000000  X1 0x0000000000000000
FP 0x0000000000000000  LR 0x0000000000000000
SP 0x00000000401FFF00  ELR 0x00000000${AA_FAULT}
ESR 0x0000000096000004  FAR 0x0000000000000000
ESR : EC 0x25  IL 0x1  ISS 0x0000004
Data abort: Translation fault, third level
EOF
            # Hidden gdb again: without it this measures gdb, not the
            # binutils the aa64 path actually depends on.
            OUTA="$WORK/out-aa64.txt"
            PATH="$WORK/nogdb:$PATH" timeout 60 python3 "$DECODE" \
                --syms "$WORK/aaprobe.so:0x0" --rsod "$WORK/aa-rsod.txt" --detail \
                > "$OUTA.raw" 2>"$OUTA.err"
            norm < "$OUTA.raw" > "$OUTA"
            if grep -q '^RSOD Decoder — aaprobe (AARCH64)$' "$OUTA"; then
                test_host_pass "AARCH64 arch detected from the .so"
            else
                test_host_fail "AARCH64 arch detected from the .so"
                sed 's/^/      /' "$OUTA.err" | head -3
            fi
            assert_line "$OUTA" \
                "Cause: Data abort from same EL — Translation fault, level 0 — NULL pointer dereference" \
                "AARCH64 ESR decode still reads FAR"
            if grep -qE '^#0 deep_function \S*elfprobe\.c:1 \[0x[0-9a-f]+ \+ 0x[0-9a-f]+\]$' "$OUTA"; then
                test_host_pass "AARCH64 frame resolves via the binutils the decoder found"
            else
                test_host_fail "AARCH64 frame resolves via the binutils the decoder found"
                grep -m1 '^#0 ' "$OUTA" | sed 's/^/      got: /'
            fi
            assert_line "$OUTA" ">>> ${AA_FAULT}: ldr w1, [x0]" \
                "AARCH64 faulting instruction disassembled and marked"
            refute_match "$OUTA" 'Disassembly: unavailable' \
                "AARCH64 disassembly is not reported unavailable"

            # ── WHERE the decoder finds its binutils ──────────────
            #
            # Each run below sees a PATH holding python3 ALONE (no gdb, no
            # binutils of any kind), with the decoder copied to a directory of
            # its own, so the only way to an AArch64 nm is the one the case
            # names. A pass through anything else is impossible, not merely
            # unlikely -- which is what makes each positive case discriminate.
            AA_LONE="$WORK/lone"; mkdir -p "$AA_LONE/bin" "$AA_LONE/scripts"
            ln -sf "$(command -v python3)" "$AA_LONE/bin/python3"
            cp "$DECODE" "$PROJECT_DIR/scripts/axl_version.py" "$AA_LONE/scripts/"
            AA_ARGS=(--syms "$WORK/aaprobe.so:0x0" --rsod "$WORK/aa-rsod.txt")
            aa_lone() {   # OUT [VAR=VALUE...] -- the copied decoder, PATH=python3 only
                local out="$1"; shift
                timeout 60 env -i HOME="$HOME" PATH="$AA_LONE/bin" "$@" \
                    "$AA_LONE/bin/python3" "$AA_LONE/scripts/rsod-decode.py" "${AA_ARGS[@]}" \
                    > "$out.raw" 2> "$out.err"
                echo $? > "$out.rc"
                norm < "$out.raw" > "$out"
            }
            aa_frame_ok() {   # OUT LABEL
                if [[ "$(cat "$1.rc")" == 0 ]] && grep -qE \
                        '^#0 deep_function \S*elfprobe\.c:1 \[0x[0-9a-f]+ \+ 0x[0-9a-f]+\]$' "$1"; then
                    test_host_pass "$2"
                else
                    test_host_fail "$2 (exit $(cat "$1.rc"))"
                    head -n 3 "$1.err" | sed 's/^/      /'
                fi
            }
            aa_error_is() {   # OUT LABEL EXPECTED-STDERR
                if [[ "$(cat "$1.rc")" == 1 && "$(cat "$1.err")" == "$3" ]]; then
                    test_host_pass "$2"
                else
                    test_host_fail "$2 (exit $(cat "$1.rc"))"
                    sed 's/^/      got: /' "$1.err" | head -n 6
                    printf '%s\n' "$3" | sed 's/^/      want: /'
                fi
            }
            AA_TRIED_PATH="  aarch64-none-elf- (on PATH)
  aarch64-linux-gnu- (on PATH)"
            AA_HINT="Install the SDK's toolchain (scripts/install-toolchain.sh aa64, installed as axl-install-toolchain), install gdb, or set AXL_AA64_BINUTILS_PREFIX."

            # The SDK's toolchain, from the axl-toolchains.conf beside the
            # decoder (the source tree's layout).
            printf 'AXL_AA64_BINUTILS_PREFIX_DEFAULT=%s\n' "$AA_PREFIX" > "$AA_LONE/scripts/axl-toolchains.conf"
            aa_lone "$WORK/aa-conf"
            aa_frame_ok "$WORK/aa-conf" "AARCH64 binutils found from the axl-toolchains.conf beside the decoder"
            rm "$AA_LONE/scripts/axl-toolchains.conf"

            # ...and from <prefix>/share/axl/ (the installed SDK's layout:
            # the decoder is <prefix>/libexec/axl/rsod-decode.py).
            mkdir -p "$AA_LONE/inst/libexec/axl" "$AA_LONE/inst/share/axl"
            cp "$AA_LONE/scripts/rsod-decode.py" "$AA_LONE/scripts/axl_version.py" "$AA_LONE/inst/libexec/axl/"
            printf 'AXL_AA64_BINUTILS_PREFIX_DEFAULT="%s"\n' "$AA_PREFIX" > "$AA_LONE/inst/share/axl/axl-toolchains.conf"
            timeout 60 env -i HOME="$HOME" PATH="$AA_LONE/bin" "$AA_LONE/bin/python3" \
                "$AA_LONE/inst/libexec/axl/rsod-decode.py" "${AA_ARGS[@]}" \
                > "$WORK/aa-inst.raw" 2> "$WORK/aa-inst.err"
            echo $? > "$WORK/aa-inst.rc"; norm < "$WORK/aa-inst.raw" > "$WORK/aa-inst"
            aa_frame_ok "$WORK/aa-inst" "AARCH64 binutils found from the installed SDK's share/axl/axl-toolchains.conf"

            # An explicit prefix wins, with no conf anywhere.
            aa_lone "$WORK/aa-env" AXL_AA64_BINUTILS_PREFIX="$AA_PREFIX"
            aa_frame_ok "$WORK/aa-env" "AARCH64 binutils found from AXL_AA64_BINUTILS_PREFIX"

            # An explicit prefix that names nothing is an error naming it --
            # never a silent fall-back to something else.
            aa_lone "$WORK/aa-envbad" AXL_AA64_BINUTILS_PREFIX="$WORK/nowhere/aarch64-none-elf-"
            aa_error_is "$WORK/aa-envbad" "a missing AXL_AA64_BINUTILS_PREFIX is named, not passed over" \
                "Error: AXL_AA64_BINUTILS_PREFIX=$WORK/nowhere/aarch64-none-elf- names no AARCH64 binutils (addr2line and nm); tried:
  $WORK/nowhere/aarch64-none-elf- (AXL_AA64_BINUTILS_PREFIX)
$AA_HINT"

            # Nothing found: every place tried is named.
            printf 'AXL_AA64_BINUTILS_PREFIX_DEFAULT=%s\n' "$WORK/gone/aarch64-none-elf-" \
                > "$AA_LONE/scripts/axl-toolchains.conf"
            aa_lone "$WORK/aa-none"
            aa_error_is "$WORK/aa-none" "no AARCH64 binutils anywhere: every place tried is named" \
                "Error: no AARCH64 binutils (addr2line and nm) found; tried:
  $WORK/gone/aarch64-none-elf- ($AA_LONE/scripts/axl-toolchains.conf)
$AA_TRIED_PATH
$AA_HINT"
        fi
    fi
fi

# ═══════════════════════════════════════════════════════════════
# AARCH64 ESR decode, driven by the REGISTER rather than a pre-decoded line.
#
# Two parsers reach _diagnose_aarch64. The Dell/vendor one derives EC/IL/ISS
# from the raw ESR register; the EDK2 one only ever read a pre-decoded
# "ESR : EC 0x.. IL .. ISS .." line the firmware may or may not print. Same
# register, same dict, and one of them said NOTHING about the exception --
# no Cause line at all, which reads as "there was nothing to say" rather than
# "this reader did not look". Exactly the shape of the silent --detail
# disassembly this file was written for.
#
# Needs no toolchain and no image: an RSOD text and --rsod are the whole
# input, so this runs everywhere rather than behind the cross-gcc guard.
# ═══════════════════════════════════════════════════════════════
echo ""
echo "-- AARCH64 ESR decoded from the register --"

# esr_case <esr-hex> <far-hex> <expected Cause line> <label>
esr_case() {
    local esr="$1" far="$2" want="$3" label="$4"
    local f="$WORK/esr-$esr.txt" o="$WORK/esr-$esr.out"
    cat > "$f" <<EOF
Synchronous Exception at 0x0000000040001234
X0 0x0000000000000000  X1 0x0000000000000000
FP 0x0000000000000000  LR 0x0000000040001200
SP 0x00000000401FFF00  ELR 0x0000000040001234
ESR 0x00000000$esr  FAR 0x00000000$far
EOF
    timeout 60 python3 "$DECODE" --rsod "$f" > "$o.raw" 2>"$o.err"
    norm < "$o.raw" > "$o"
    assert_line "$o" "$want" "$label"
}

# EC 0x25 / DFSC 0x04 / FAR 0 -- the same exception the toolchain-gated block
# above asserts from a pre-decoded line. Identical verdict from the register
# alone is the whole point.
esr_case 96000004 00000000 \
    "Cause: Data abort from same EL — Translation fault, level 0 — NULL pointer dereference" \
    "ESR register alone yields the same cause as a pre-decoded ESR line"

# EC 0x2F. Named because an SError is ASYNCHRONOUS: the reported PC is not the
# faulting instruction, and a reader who does not know that spends the day in
# the wrong function. Silence here is worse than for most ECs, not better.
esr_case BE000000 00000000 \
    "Cause: SError interrupt — asynchronous, so the reported PC is not the faulting instruction" \
    "EC 0x2f (SError) is named"

# EC 0x07. In firmware this is nearly always one thing: FP/SIMD used before
# CPACR_EL1/CPTR_EL2 enabled it. Saying so IS the fix.
esr_case 1E000000 00000000 \
    "Cause: Trapped SVE/Advanced SIMD/FP access — FP not enabled in CPACR/CPTR" \
    "EC 0x07 (FP/SIMD access trap) is named"

# An EC with no table entry must be REPORTED as unnamed, not swallowed. This
# is what makes it safe to stop at the two entries above rather than guessing
# at rows whose firmware relevance nobody could justify: an unrecognised class
# says so and gives the reader a number to look up, instead of producing a
# decode that silently omits the one line naming what went wrong. EC 0x1E
# (granule protection check) stands in for "anything not in the table".
esr_case 7A000000 00000000 \
    "Cause: Unrecognised exception class (EC 0x1e)" \
    "an EC with no table entry is reported, not swallowed"

# An unrecognised EC must ADD to the firmware's own description, never replace
# it. Reporting the unnamed class was the right call, but appending it
# unconditionally made the abort_desc fallback below unreachable -- so a Dell
# dump whose firmware said exactly what happened had that sentence swapped for
# our placeholder, and without --detail the text appears nowhere else. The
# tool's "I don't know this class" is worth strictly less than the firmware's
# "here is what it was".
ESRS="$WORK/esr-syndrome.txt"
cat > "$ESRS" <<'EOF'
UEFI Exception
ELR=00000000401FF200  ESR=000000005E000000  FAR=0000000000000000
SP=00000000401FFF00
Syndrome: SMC trapped from EL1 by the secure monitor
EOF
ESRSO="$WORK/esr-syndrome.out"
timeout 60 python3 "$DECODE" --rsod "$ESRS" > "$ESRSO.raw" 2>"$ESRSO.err"
norm < "$ESRSO.raw" > "$ESRSO"
assert_line "$ESRSO" \
    "Cause: Unrecognised exception class (EC 0x17) — SMC trapped from EL1 by the secure monitor" \
    "an unrecognised EC keeps the firmware's own description alongside it"

# The REGISTER wins over the firmware's own pre-decoded line, and this pins
# which. Both are present in a real EDK2 dump; the register is the raw fact and
# the line is somebody's rendering of it. This tree has already paid for
# reading a rendering as the data (dmidecode omitting an `ID:` line produced a
# phantom "missing _SUN" and a wrong count of the server's Type 9 records), so
# the precedence is asserted rather than left to whichever branch runs first.
ESRD="$WORK/esr-disagree.txt"
cat > "$ESRD" <<'EOF'
Synchronous Exception at 0x0000000040001234
X0 0x0000000000000000  X1 0x0000000000000000
FP 0x0000000000000000  LR 0x0000000040001200
SP 0x00000000401FFF00  ELR 0x0000000040001234
ESR 0x0000000096000004  FAR 0x0000000000000000
ESR : EC 0x21  IL 0x1  ISS 0x0000000
EOF
ESRDO="$WORK/esr-disagree.out"
timeout 60 python3 "$DECODE" --rsod "$ESRD" > "$ESRDO.raw" 2>"$ESRDO.err"
norm < "$ESRDO.raw" > "$ESRDO"
assert_line "$ESRDO" \
    "Cause: Data abort from same EL — Translation fault, level 0 — NULL pointer dereference" \
    "the ESR register outranks the firmware's pre-decoded line"
refute_match "$ESRDO" 'Instruction abort' \
    "the pre-decoded line does not override the register it was rendered from"

# ═══════════════════════════════════════════════════════════════
# S9 -- the mismatch gate in MAP-ONLY mode.
#
# The gate that catches a wrong image was conditioned on SizeOfImage, which a
# .map does not have, so a map-only run skipped it entirely: the same wrong
# build that a PE run refused produced a confident, fully-formatted decode
# at all. That cost a day of debugging on a real ePSA RSOD, twice, because the
# fiction is coherent -- plausible function names and a plausible call chain,
# since .text did not move between the builds even though the data did.
#
# The map-side bound is sound rather than heuristic: a symbol cannot live
# beyond the end of its own image, so a highest symbol offset at or past the
# size the dump records is a contradiction.
# ═══════════════════════════════════════════════════════════════
echo ""
echo "-- map-only: correct map (negative control) --"
WRONGMAP="$WORK/wrong-build.map"
OUTMC="$WORK/out-map-correct.txt"
run_decode "$OUTMC" "map-only correct run completes" --syms "$MAP" --rsod "$LOG"

# The control matters more than usual here: without it, "no banner" on the
# wrong map would be indistinguishable from a gate that never fires at all.
refute_match "$OUTMC" 'DOES NOT MATCH' \
    "S9 correct map raises no mismatch warning"
assert_line "$OUTMC" "#0 ?TestFaulty@@YAPEAXPEAI@Z + 0xa [0x14002100a + 0x2100a]" \
    "S9 correct map still resolves the faulting frame"

echo ""
echo "-- map-only: WRONG map -- the bug --"
OUTMW="$WORK/out-map-wrong.txt"
run_decode "$OUTMW" "map-only wrong run completes" --syms "$WRONGMAP" --rsod "$LOG"

assert_line "$OUTMW" "!! IMAGE DOES NOT MATCH THE DUMP - symbols below are probably fiction:" \
    "S9 wrong map is announced, where it used to be silent"
assert_match "$OUTMW" "the map's highest symbol is at \+0x38000, past the end of the 0x30000 image" \
    "S9 map-size gate names the symbol offset and the recorded size"
# Degraded output is fine; silence is not. The tool must still answer.
assert_line "$OUTMW" "#0 ?WrongFunc@@YAXXZ + 0xa [0x14002100a + 0x2100a]" \
    "S9 wrong map still produces a decode rather than dying"

echo ""
echo "-- a stale map sitting beside a CORRECT image --"
# Neither of the other gates sees this: the image is right so its size check
# passes, and the dump-side map bound does not run when a PE supplied the
# size. But the map wins symbol resolution, so the decode is fiction while
# every other signal says the artifacts are fine.
#
# Caught by the SAME invariant applied to the image instead of the dump: a
# symbol past the image's own SizeOfImage cannot belong to it. Deliberately
# NOT by the link stamp -- a PE's TimeDateStamp does not survive every build
# flow (every .efi in this very tree carries 0, written by the ELF-to-PE
# conversion), so a stamp difference is evidence and is reported as a note,
# while the gate itself stays proof.
STALE="$WORK/stale"; mkdir -p "$STALE"
cp "$APP" "$STALE/app.efi"; cp "$WRONGMAP" "$STALE/app.map"
OUTST="$WORK/out-stale.txt"
run_decode "$OUTST" "stale-map run completes" --syms "$STALE/app.efi" --rsod "$LOG"
assert_match "$OUTST" "the map's highest symbol is at \+0x38000, past the end of this 0x30000 image" \
    "S9 stale map beside a correct image is caught by size, which is proof"
assert_match "$OUTST" "note: map linked 0x6a8f812a, image stamped 0x6a8f3db9" \
    "S9 the link-stamp difference is reported as a note, not as proof"
refute_match "$OUTST" "different builds$" \
    "S9 the stamp note does not claim different builds outright"

cp "$MAP" "$STALE/app.map"
OUTSM="$WORK/out-stale-ok.txt"
run_decode "$OUTSM" "matching-map run completes" --syms "$STALE/app.efi" --rsod "$LOG"
refute_match "$OUTSM" 'DOES NOT MATCH' \
    "S9 a matching map beside the image stays silent"

# The build fingerprint a map-only user has nothing else to check by hand.
assert_match "$OUTMC" "app.map \(map, linked 0x6a8f3db9\)" \
    "S9 the map's link stamp is surfaced in Symbol sources"

# ═══════════════════════════════════════════════════════════════
# A REAL vendor x64 capture, decoded with no symbols at all.
#
# Every check above reads a dump this file synthesized, and the synthesis was
# faithful in every way but the ones that mattered. The real screen
# (test/integration/data/rsod-vendor-x64-page-fault.txt, scrubbed of vendor,
# platform and module names, PCI table dropped; addresses, columns and
# structure are the capture's own)
# carries what the synthetic one does not:
#
#   * an `LBRfr0 Dump:` heading. The branch regex read its `D` as a hex
#     address, so the real `LBRfr0 231293B3 ...` record was overwritten with
#     0xd and the one fact that named the culprit printed as `??? [0xd]`.
#   * an ASCII gutter on the stack dump spelling `nic=1844`, which the
#     REG=VALUE sweep took for a register called `nic`.
#   * R10-R15 printed as bare `10=` .. `15=`, dropped because a register name
#     had to start with a letter. The synthetic dump had them too; nothing
#     asserted them.
#   * `Page fault (14)` -- a DECIMAL vector in parentheses, which the cause
#     table never read, so the summary said nothing about the exception.
#   * module-list rows named `Unknown(xxxxx) <description>`, which the
#     `.efi`-only image regex skipped.
#   * a firmware attribution that is WRONG: the faulting PC is on the stack
#     (SP+0x28), and the firmware named the image with the nearest lower base
#     without checking its size. The module list proves it, so the decode says
#     so instead of repeating it.
#
# No toolchain and no image: the dump and its own module list are the input.
# ═══════════════════════════════════════════════════════════════
echo ""
echo "-- real vendor x64 capture, no symbols --"
VENDOR="$PROJECT_DIR/test/integration/data/rsod-vendor-x64-page-fault.txt"
OUTV="$WORK/out-vendor.txt"
run_decode "$OUTV" "vendor x64 capture decodes" --rsod "$VENDOR"

assert_line "$OUTV" \
    "Cause: Page fault — RIP is on the stack (SP+0x28): execution jumped into stack memory" \
    "vendor: the decimal vector is read and the fault PC placed on the stack"
assert_line "$OUTV" "#0 0x2645d8f0 (faulting PC — on the stack at SP+0x28)" \
    "vendor: frame 0 is placed on the stack, not called invalid"
assert_line "$OUTV" \
    "from axl-webfs-serve-dxe.efi.efi+0x363b3 [0x231293b3] (no debug image)" \
    "vendor: LBR source parsed and attributed through the module list"
assert_line "$OUTV" \
    "to <stack SP+0x28> [0x2645d8f0] (firmware said VendorVideoDxe.efi+0x448f0, past the end of that 0x26500-byte image)" \
    "vendor: LBR target placed on the stack; the firmware's attribution is refuted"
refute_match "$OUTV" '\[0xd\]' "vendor: the 'LBRfr0 Dump:' heading is not a branch record"

# Whole register rows: a dropped R10 or a stray `nic` shifts every row after it.
assert_line "$OUTV" \
    "AX 0x0000000000000001 BX 0x000000002ea3caa8 SI 0x0000000000000001 DI 0x0000000023172720" \
    "vendor: register row 1"
assert_line "$OUTV" \
    "CX 0x0000000000000000 DX 0x0000000023172700 R8 0x0000000000000000 R9 0x0000000000000000" \
    "vendor: register row 2"
assert_line "$OUTV" \
    "R10 0x0000000000000000 R11 0x000000002f4284b8 R12 0x0000000023123fb0 R13 0x000000002ea3caa0" \
    "vendor: bare 10= .. 13= are R10 .. R13"
assert_line "$OUTV" \
    "R14 0x00000000230fa143 R15 0x000000000000002a BP 0x000000002f2225ca SP 0x000000002645d8c8" \
    "vendor: bare 14= 15= are R14 R15"
assert_line "$OUTV" "IP 0x000000002645d8f0 Flags 0x0000000000010216" \
    "vendor: last register row ends at Flags (no gutter text as a register)"
refute_match "$OUTV" '(^| )nic 0x' "vendor: the stack dump's ASCII gutter is not a register"

OUTVJ="$WORK/out-vendor.json"
timeout 60 python3 "$DECODE" --rsod "$VENDOR" --json > "$OUTVJ.raw" 2>"$OUTVJ.err"
norm < "$OUTVJ.raw" > "$OUTVJ"
assert_line "$OUTVJ" '"from_location": "axl-webfs-serve-dxe.efi.efi+0x363b3",' \
    "vendor: JSON carries the branch source's module"
assert_line "$OUTVJ" '"to_location": "<stack SP+0x28>",' \
    "vendor: JSON carries the branch target's location"

# --detail prints the firmware's fault description in red under the
# exception. The `-->RIP <addr> <name> +<off>` tail is not one -- it is the
# refuted attribution again, and printing it there presented it as the fault.
OUTVD="$WORK/out-vendor-detail.txt"
run_decode "$OUTVD" "vendor capture with --detail completes" --rsod "$VENDOR" --detail
assert_line "$OUTVD" "Exception: Page fault (14) Source: Software (UEFI0012) on BSP" \
    "vendor: --detail keeps the firmware's exception line verbatim"
refute_line "$OUTVD" "VendorVideoDxe.efi +0448F0" \
    "vendor: --detail does not present the -->RIP attribution as the fault description"

# The firmware may name a module without the `.efi` the module list carries
# (or with it doubled, as this capture's list does). That is the same image,
# so its claim is not "unsupported by the module list".
VENDOR_BARE="$WORK/vendor-bare-name.txt"
sed 's/^LBRfr0 231293B3 axl-webfs-serve-dxe\.efi\.efi +0363B3$/LBRfr0 231293B3 axl-webfs-serve-dxe +0363B3/' \
    "$VENDOR" > "$VENDOR_BARE"
OUTVB="$WORK/out-vendor-bare.txt"
run_decode "$OUTVB" "vendor capture with a suffix-less LBR name decodes" --rsod "$VENDOR_BARE"
assert_line "$OUTVB" \
    "from axl-webfs-serve-dxe.efi.efi+0x363b3 [0x231293b3] (no debug image)" \
    "vendor: a claim naming the image without .efi agrees with the module list"

# The bare `10=` .. `15=` register spelling is x64's. On AARCH64 a stray `10=`
# must not become R10 (or anything): the registers there are X0..X30 by name.
AA_BARE="$WORK/vendor-aa64-bare.txt"
printf '%s\n' \
    'Type: Synchronous Exception, Syndrome:Data Abort' \
    'X0=0000000000000001 X1=0000000000000002 10=0000000000000003' \
    'FP=0000000000000000 LR=0000000000001000 SP=0000000040000000' \
    'ELR=0000000000001234 ESR=0000000096000004 FAR=0000000000000000' \
    '--> PC 0000000000001234 Foo.efi +1234' > "$AA_BARE"
OUTAB="$WORK/out-vendor-aa64-bare.txt"
run_decode "$OUTAB" "vendor AARCH64 sample with a stray 10= decodes" --rsod "$AA_BARE"
assert_line "$OUTAB" \
    "X0 0x0000000000000001 X1 0x0000000000000002 FP 0x0000000000000000 LR 0x0000000000001000" \
    "vendor AARCH64: a stray bare 10= is not a register"
refute_match "$OUTAB" '(^| )R10 ' "vendor AARCH64: no R10 on an AARCH64 dump"

# --markdown with no --syms indexed images[0] for its title and died with an
# IndexError -- the same symbol-less decode the human report handles.
OUTVM="$WORK/out-vendor.md"
timeout 60 python3 "$DECODE" --rsod "$VENDOR" --markdown > "$OUTVM.raw" 2>"$OUTVM.err"
VM_RC=$?
norm < "$OUTVM.raw" > "$OUTVM"
if [[ $VM_RC -eq 0 ]]; then
    test_host_pass "vendor: --markdown with no symbol source completes"
else
    test_host_fail "vendor: --markdown with no symbol source completes (exit $VM_RC)"
    sed 's/^/      /' "$OUTVM.err" | tail -2
fi
assert_line "$OUTVM" \
    '| 0 | from | `axl-webfs-serve-dxe.efi.efi+0x363b3` *(no debug image)* | `0x231293b3` |' \
    "vendor: --markdown branch source row"

# The module list is 316 rows, three of them `Unknown(xxxxx) <description>`
# with no `.efi`. An address inside one must be attributed to it, and an
# address inside none must still say so (the control: without it, a decoder
# that attributes EVERYTHING to something would pass).
OUTVA="$WORK/out-vendor-addr.txt"
run_decode "$OUTVA" "vendor capture with --addr completes" \
    --rsod "$VENDOR" --addr 23207010 10
assert_line "$OUTVA" "#0 Unknown(frffb)+0x10 [0x23207010] (no debug image)" \
    "vendor: an Unknown(...) module-list row is parsed"
assert_line "$OUTVA" "#1 0x10 (outside all known images)" \
    "vendor: an address in no listed image is still reported as such"

test_host_summary "rsod-decode-pe-map"
