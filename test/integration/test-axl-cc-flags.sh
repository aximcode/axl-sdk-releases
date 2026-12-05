#!/bin/bash
# test-meta: arch=x64 needs= est=5 local-only=0 guest=none
# guest=none: no guest boots -- its `axl-cc --run` case reaches a stub
#   run-qemu.sh in a fake SDK, which only reports the TMPDIR it was handed.
# test-axl-cc-flags.sh — axl-cc forwards compiler/linker flags it doesn't
# consume itself, instead of mistaking them for source files.
#
#   - gcc dependency-generation flags (-MMD -MF <f> -MT <t> ...) reach the
#     compile, so a .d is emitted.
#   - a generic single-dash compile flag (-O2) is forwarded, not treated as a
#     source ("source file not found: -O2" was the old failure).
#   - linker flags via -Wl,<opt> / -Xlinker <opt> reach the ld link.
#   - an unrecognized --long option is a clear axl-cc error, not a silent
#     forward or a "source not found".
#
# Requires scripts/install.sh --arch x64 to have staged stage/bin/axl-cc + libs
# (the artifact under test). Exits 2 if the staged SDK isn't present.
#
# Usage: ./test/integration/test-axl-cc-flags.sh [--arch X64]

source "$(dirname "$0")/common-test.sh"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --arch) TEST_ARCH="$2"; shift 2 ;;
        *)      echo "Usage: $0 [--arch X64]"; exit 1 ;;
    esac
done

test_setup
# This test deliberately drives axl-cc failure paths (unknown option) and
# captures each rc, so disable errexit for the body.
set +e

AXL_CC="$(test_sdk_dir)/bin/axl-cc"
LIB_DIR="$(test_sdk_dir)/lib/axl/x64"
if [[ ! -x "$AXL_CC" || ! -d "$LIB_DIR" ]]; then
    echo "ERROR: staged SDK missing — run 'scripts/install.sh --arch x64' first" >&2
    exit 2
fi

# The artifact under test is the STAGED copy, and nothing in the suite re-stages
# it: run-integration.sh's prebuild builds the library but never runs
# install.sh. So an edit to scripts/axl-cc that was never installed leaves this
# test silently exercising the PREVIOUS driver and reporting on it.
#
# That is not hypothetical. A sabotage run staged its own broken axl-cc; the
# restore put the SOURCE back byte-identically (and said so), the staged copy
# kept the defect, and the next suite run failed on a "regression" that existed
# only in out/bin. Same shape as a stale .efi surviving a libaxl.a-only rebuild.
# install.sh copies this file verbatim, so a plain compare is the right check.
if ! cmp -s "$PROJECT_DIR/scripts/axl-cc" "$AXL_CC"; then
    echo "ERROR: staged $AXL_CC is STALE — it differs from scripts/axl-cc." >&2
    echo "       This test would report on the staged copy, not your edit." >&2
    echo "       Run 'scripts/install.sh --arch x64' first." >&2
    exit 2
fi

SRC="$PROJECT_DIR/sdk/examples/hello.c"
[[ -f "$SRC" ]] || { echo "FAIL: source missing: $SRC"; exit 1; }

# The bare-metal cross, for the one assertion below that needs an object axl-cc
# did NOT compile (axl-cc always passes -g, so it cannot produce a
# debug-info-free object itself). Read from the same conf the CMake build and
# axl-cc read, rather than a fourth spelling -- that is what check-flag-parity
# and check-toolchain-conf exist to prevent.
X64_GCC=""
for _conf in "$PROJECT_DIR/scripts/axl-toolchains.conf" \
             "$(test_sdk_dir)/share/axl/axl-toolchains.conf"; do
    if [[ -r "$_conf" ]]; then . "$_conf"; break; fi
done
X64_GCC="${AXL_X64_GCC:-${AXL_X64_GCC_DEFAULT:-}}"
[[ -x "$X64_GCC" ]] || X64_GCC=""
X64_GXX="${AXL_X64_GXX:-${AXL_X64_GXX_DEFAULT:-}}"
[[ -x "$X64_GXX" ]] || X64_GXX=""

WORK="$TEST_TMPDIR/axl-cc-flags"
mkdir -p "$WORK"

pass=0
fail=0
check() {  # check <ok:0/1> <msg>
    if [[ "$1" == "0" ]]; then echo "PASS: $2"; pass=$((pass+1))
    else echo "FAIL: $2"; fail=$((fail+1)); fi
}

# 1. Dependency file: -MMD -MF <f> -MT <t> reaches the compile. Use a -MT
# target DISTINCT from -o so the .d rule text proves -MT was honoured (gcc's
# default target derives from -o, which would mask a dropped -MT).
rm -f "$WORK/hello.o" "$WORK/hello.d"
"$AXL_CC" -c -MMD -MF "$WORK/hello.d" -MT "DEPTARGET.o" \
    "$SRC" -o "$WORK/hello.o" >"$WORK/dep.log" 2>&1
dep_rc=$?
check "$dep_rc" "-c -MMD -MF -MT compiles (rc=$dep_rc)"
[[ -f "$WORK/hello.d" ]] && grep -q "^DEPTARGET.o:" "$WORK/hello.d" && grep -q "hello.c" "$WORK/hello.d"
check "$?" ".d lists the -MT target (DEPTARGET.o:) and the source (hello.c)"

# 2. A generic single-dash compile flag is forwarded to the compiler command
# line -- NOT merely swallowed (a swallowed -O2 would still compile rc=0). Prove
# it reached gcc by grepping the -v-echoed command.
rm -f "$WORK/o2.o"
"$AXL_CC" -v -c -O2 "$SRC" -o "$WORK/o2.o" >"$WORK/o2.log" 2>&1
o2_rc=$?
[[ "$o2_rc" -eq 0 ]] && grep -q -- "-O2" "$WORK/o2.log"
check "$?" "-O2 reaches the compiler command line (forwarded, not swallowed) (rc=$o2_rc)"

# 3. Linker flag via -Wl, reaches the ld link (ld -Map emits a map file).
rm -f "$WORK/hello.efi" "$WORK/link.map"
"$AXL_CC" "$SRC" -Wl,-Map="$WORK/link.map" -o "$WORK/hello.efi" \
    >"$WORK/link.log" 2>&1
link_rc=$?
check "$link_rc" "-Wl,-Map link succeeds (rc=$link_rc)"
[[ -s "$WORK/link.map" ]]
check "$?" "-Wl, reached ld (a non-empty link map was produced)"

# 3b. Same passthrough on the C++ driver (axl-c++ = axl-cc -x c++): a C++ TU
# emits a .d and honours a forwarded compile flag.
AXL_CXX="$(test_sdk_dir)/bin/axl-c++"
CXX_SRC="$PROJECT_DIR/sdk/examples/hello.cpp"
if [[ -x "$AXL_CXX" && -f "$CXX_SRC" ]]; then
    rm -f "$WORK/hpp.o" "$WORK/hpp.d"
    "$AXL_CXX" -c -O2 -MMD -MF "$WORK/hpp.d" -MT "$WORK/hpp.o" \
        "$CXX_SRC" -o "$WORK/hpp.o" >"$WORK/cxx.log" 2>&1
    cxx_rc=$?
    [[ "$cxx_rc" -eq 0 && -f "$WORK/hpp.d" ]] && grep -q "hello.cpp" "$WORK/hpp.d"
    check "$?" "axl-c++ forwards -O2/-MMD on a C++ TU (.d produced) (rc=$cxx_rc)"
else
    echo "SKIP: axl-c++ or hello.cpp missing"
fi

# 4. An unrecognized --long option is a clear axl-cc error.
"$AXL_CC" --bogus-option "$SRC" -o "$WORK/x.efi" >"$WORK/bogus.log" 2>&1
bogus_rc=$?
[[ "$bogus_rc" -ne 0 ]] && grep -qi "unknown option" "$WORK/bogus.log"
check "$?" "unknown --long option errors clearly (rc=$bogus_rc)"

# 4a. --help names the ESCAPE HATCH, not only the default.
#
# The C++ note said "Still -fno-exceptions / -fno-rtti" and stopped there, which
# reads as a ceiling rather than a default -- a consumer evaluating whether AXL
# supports exceptions concluded from exactly that line, plus the same flags on
# the compile command, that it does not. It has since 1af166de: `-fexceptions`
# is a real gcc flag the caller passes and consumer flags append last, so it
# wins, and axl-cc derives the exceptions-capable link from it.
#
# Pinned by test because the failure is silent: help text that omits a
# capability costs a consumer a spike, and nothing else in the suite reads it.
# Both halves are asserted -- naming -fexceptions without keeping "off by
# default" would mislead in the other direction.
#
# The second phrase is spelled in full rather than as a bare "off by default",
# which the RTTI paragraph already contains: that shorter grep PASSED against
# help text saying nothing whatever about exceptions, i.e. it asserted nothing.
"$AXL_CC" --help >"$WORK/help.txt" 2>&1
grep -q -- '-fexceptions for real try/catch' "$WORK/help.txt"
check "$?" "--help names -fexceptions as the way to turn exceptions on"
grep -q -- 'Exceptions are off by default' "$WORK/help.txt"
check "$?" "--help still says exceptions are off by default"

# 4b. The axl-c++ alias names ITSELF, not axl-cc. It `exec`s axl-cc, which
# leaves $0 as axl-cc's path, so the name has to be passed through the
# environment — easy to drop, and the symptom (help telling you to run a
# different command than the one you ran) is quiet. All text-only, so no C++
# toolchain is required and these run unconditionally.
#
# Also pins that axl-c++ ships alongside axl-cc UNCONDITIONALLY: it is a
# dependency-free wrapper, and withholding it on a C-only install replaces
# axl-cc's precise "axl-cxxrt-alloc.o ... run ./scripts/install.sh --cpp"
# with the shell's bare "command not found".
CXX_DRV="$(dirname "$AXL_CC")/axl-c++"
[[ -x "$CXX_DRV" ]]
check "$?" "axl-c++ is installed alongside axl-cc (unconditional wrapper)"

if [[ -x "$CXX_DRV" ]]; then
    # Capture to files and grep those, never `--help | grep -q`: help is
    # produced by a `cat | sed` pipeline, so a short-circuiting grep -q can
    # SIGPIPE the writer and pipefail then reports the whole pipeline failed.
    # That races on output size and produced an intermittent red here.
    "$CXX_DRV" --help    >"$WORK/cxxhelp.txt" 2>&1
    "$CXX_DRV" --version >"$WORK/cxxver.txt"  2>&1
    "$AXL_CC"  --help    >"$WORK/cchelp.txt"  2>&1
    "$CXX_DRV" --bogus-option x.cpp >"$WORK/cxxbogus.log" 2>&1

    [[ "$(head -1 "$WORK/cxxhelp.txt")" == axl-c++\ * ]]
    check "$?" "axl-c++ --help identifies itself as axl-c++"
    grep -q '^Usage: axl-c++ ' "$WORK/cxxhelp.txt"
    check "$?" "axl-c++ --help Usage line names axl-c++"
    grep -q '^axl-c++ ' "$WORK/cxxver.txt"
    check "$?" "axl-c++ --version names axl-c++"
    grep -q "run 'axl-c++ --help'" "$WORK/cxxbogus.log"
    check "$?" "axl-c++ unknown-option error names axl-c++"
    # ...and axl-cc still names itself, i.e. the substitution is per-invocation
    # rather than hardcoded the other way. The alias note must NOT leak into it.
    [[ "$(head -1 "$WORK/cchelp.txt")" == axl-cc\ * ]] \
        && ! grep -q 'axl-c++ is axl-cc with' "$WORK/cchelp.txt" \
        && ! grep -q '@PROG@' "$WORK/cchelp.txt" "$WORK/cxxhelp.txt"
    check "$?" "axl-cc --help names axl-cc, omits the alias note, no stray @PROG@"
else
    # Balanced SKIP count (5) — see feedback_balancer_count.
    for _m in "axl-c++ --help identifies itself as axl-c++" \
              "axl-c++ --help Usage line names axl-c++" \
              "axl-c++ --version names axl-c++" \
              "axl-c++ unknown-option error names axl-c++" \
              "axl-cc --help names axl-cc, omits the alias note, no stray @PROG@"; do
        echo "SKIP: $_m (axl-c++ not installed)"
    done
fi

# 5. Dependency generation is gcc's, forwarded — there is no axl-cc flag.
#
# There WAS a `--depfile` that post-processed the .d to absolutize every path,
# added because a RELATIVE source makes gcc emit compile-cwd-relative
# prerequisites that CMake's DEPFILE resolved against the wrong directory. It
# is gone: the generated CMake package passes ABSOLUTE sources, so gcc's own
# output is already absolute and there is nothing to rewrite.
#
# What these pin is the behaviour a consumer now depends on directly, and the
# -MMD/-MD distinction is the load-bearing part: --depfile used -MMD
# INTERNALLY, so it silently tracked no SDK header at all. Editing an SDK
# header did not rebuild a CMake consumer's object -- caught by
# test-cmake-package.sh, not here, because only an end-to-end rebuild shows it.
#
# Host-independent by construction: these assert COUNTS (zero vs non-zero) and
# the shape of a path, never a particular one, so they do not depend on the
# host gcc's include layout.
DW="$WORK/dep"
mkdir -p "$DW"
echo 'int helper(void);' > "$DW/t.h"
printf '#include "t.h"\n#include <axl.h>\nint helper(void){ return 0; }\n' > "$DW/t.c"

dep_tokens() { tr -d '\\' < "$1" | tr ' \t' '\n' | grep -vxE '.*:|' || true; }

# A RELATIVE source, compiled from its own directory: the shape a hand-written
# Makefile uses, where cwd-relative prerequisites are exactly right.
( cd "$DW" && "$AXL_CC" -c -MD -MP -MF t.d t.c -o t.o ) >"$DW/dep.log" 2>&1
df_rc=$?
check "$df_rc" "forwarded -MD -MP -MF compiles (rc=$df_rc)"

grep -q '^t.o:' "$DW/t.d" 2>/dev/null
check "$?" "the depfile names the object as its target (t.o:)"

# The FULL path, anchored as a whole token. `grep -F t.h` cannot fail here:
# the fixture includes <axl.h> and 40-odd SDK headers contain that substring
# (axl-atexit.h, axl-list.h, axl-format.h, ...).
dep_tokens "$DW/t.d" | grep -qx 't.h'
check "$?" "the local header is listed as its own prerequisite"

# THE DISTINCTION THAT MATTERS. The SDK arrives via -isystem, so -MMD -- which
# omits system headers by definition -- lists NONE of it. A consumer choosing
# -MMD gets zero SDK dependency tracking, which is silent staleness, not merely
# awkward paths.
( cd "$DW" && "$AXL_CC" -c -MMD -MF t-mmd.d t.c -o t-mmd.o ) >"$DW/mmd.log" 2>&1
mmd_rc=$?
mmd_sdk=$(dep_tokens "$DW/t-mmd.d" | grep -c 'include/axl-sdk/')
[[ "$mmd_rc" -eq 0 && -s "$DW/t-mmd.d" && "$mmd_sdk" -eq 0 ]]
check "$?" "-MMD lists NO SDK header — they arrive via -isystem (found $mmd_sdk)"

md_sdk=$(dep_tokens "$DW/t.d" | grep -c 'include/axl-sdk/')
[[ "$md_sdk" -gt 0 ]]
check "$?" "-MD DOES list them (found $md_sdk) — this is why the package uses it"

# An ABSOLUTE source, which is what the CMake package passes: gcc's output is
# then all-absolute with no post-processing, which is the whole reason
# --depfile could be deleted.
( cd "$DW" && "$AXL_CC" -c -MD -MF abs.d "$DW/t.c" -o abs.o ) >"$DW/abs.log" 2>&1
abs_rc=$?
abs_rel=$(dep_tokens "$DW/abs.d" | grep -cvE '^/')
abs_abs=$(dep_tokens "$DW/abs.d" | grep -cE '^/')
# The positive control matters as much as the count: a missing or empty .d has
# zero relative tokens too, and would pass this vacuously.
[[ "$abs_rc" -eq 0 && -s "$DW/abs.d" && "$abs_abs" -gt 0 && "$abs_rel" -eq 0 ]]
check "$?" "an ABSOLUTE source yields an all-absolute depfile ($abs_abs abs, $abs_rel rel)"

# 6. Bit-parity: dependency flags must not perturb the object. gcc documents
#    them as codegen-neutral; this is what makes an incremental build's object
#    comparable to a clean one.
( cd "$DW" && "$AXL_CC" -c t.c -o t-nodep.o ) >"$DW/nodep.log" 2>&1
cmp -s "$DW/t.o" "$DW/t-nodep.o"
check "$?" "-MD -MP -MF leaves the object bit-identical to a bare compile"

# 7. The removed flag is REJECTED, not silently ignored. axl-cc errors on
#    unknown --options, so this also pins that --depfile really is gone rather
#    than lingering as a no-op nobody noticed.
"$AXL_CC" -c --depfile "$DW/x.d" "$DW/t.c" -o "$DW/x.o" >"$DW/gone.log" 2>&1
gone_rc=$?
[[ "$gone_rc" -ne 0 ]] && grep -qi "unknown option: --depfile" "$DW/gone.log"
check "$?" "--depfile is gone and rejected as an unknown option (rc=$gone_rc)"

# 8. Asking for a depfile on a LINK invocation says so -- in BOTH spellings,
#    which fail differently.
#
# `axl-cc -MD ... -o app.efi` used to be an error while --depfile existed
# ("requires -c"). Forwarded, gcc accepts it, and what you get is unusable
# either way:
#
#   with -MF     the file IS written -- but its target names the scratch
#                object in $TMPDIR that axl-cc deletes, so no make rule will
#                ever match it. That is worse than absent: it looks fine.
#   without -MF  gcc derives the path from that same scratch object, so the
#                file lands in $TMPDIR and vanishes with it.
#
# The first version of this warning fired ONLY on -MF and claimed no file was
# written -- exactly backwards on both counts, caught by review. So these
# assert the SUBSTANCE (what is on disk, what the target line says) and not
# merely that some warning text appeared.
#
# A warning and not an error: -MD in a shared CFLAGS reaching both the compile
# and the link step is an ordinary Makefile pattern.
# Its own source with a main(): t.c above is a helper TU, and a link needs an
# entry point. -I"$DW" because this compiles from the test's cwd, not from $DW.
# Includes t.h (so the dependency machinery is exercised) but does not CALL
# into it -- only this one TU is linked, so a call would be undefined.
printf '#include "t.h"\n#include <axl.h>\nint main(void){ return 0; }\n' \
    > "$DW/lmain.c"
"$AXL_CC" -I"$DW" -MD -MF "$DW/link.d" "$DW/lmain.c" -o "$WORK/link.efi" \
    >"$DW/link.log" 2>&1
lk_rc=$?
[[ "$lk_rc" -eq 0 ]] && grep -qi "LINK invocation" "$DW/link.log"
check "$?" "-MD -MF on a LINK invocation warns (rc=$lk_rc)"

# The substance: the file exists and its target is a path that no longer does.
if [[ -s "$DW/link.d" ]]; then
    lk_tgt="$(sed -n '1s/:.*//p' "$DW/link.d")"
    [[ -n "$lk_tgt" && ! -e "$lk_tgt" ]]
    check "$?" "...and its target names an object that no longer exists ($lk_tgt)"
else
    check 1 "...and its target names an object that no longer exists (no depfile)"
fi

# The other spelling, which was the genuinely silent one.
( cd "$DW" && rm -f nomf.d && "$AXL_CC" -I"$DW" -MD lmain.c -o "$WORK/nomf.efi" ) \
    >"$DW/nomf.log" 2>&1
nf_rc=$?
[[ "$nf_rc" -eq 0 ]] && grep -qi "LINK invocation" "$DW/nomf.log"
check "$?" "-MD WITHOUT -MF also warns — it wrote nothing at all (rc=$nf_rc)"

# 9. -std is routed to the LANGUAGE IT NAMES, not into the shared extras.
#
# The extras are expanded after the baked-in flags on both compile lines, so a
# C standard used to land on the g++ line too:
# `g++ -std=c++23 ... -std=gnu2x` draws "valid for C/ObjC but not for C++",
# which -Werror (also forwarded) turns into a hard error. Splitting it per
# language fixes that but opens two silent failures instead -- a dropped -std
# in the --service re-invocation, and a C standard parked where an `-x c++`
# build never reads it. All three are pinned here.
SD="$DW/std"; mkdir -p "$SD"
printf '#include <axl.h>\nint axl_c_side(void){ return 0; }\n' > "$SD/s.c"
printf 'int axl_cpp_side(){ return 0; }\n'                     > "$SD/s.cpp"

# The C++ cases need a working C++ toolchain -- a bare-metal cross on both
# arches now (ours for x64, ARM's for aa64). Probe once by compiling, rather than guessing
# from a path: a staged-but-broken toolchain would otherwise turn these into
# confusing failures instead of honest skips.
HAVE_CXX_TOOLCHAIN=false
if ( cd "$SD" && "$AXL_CC" -c s.cpp -o probe.o ) >"$SD/probe.log" 2>&1; then
    HAVE_CXX_TOOLCHAIN=true
fi

# 9a. A C standard with -Werror must not reach the C++ compiler. The fixture
# MUST contain a C++ source: with only .c input the g++ line never runs, a
# leaked flag has nothing to break, and the check passes against the very bug
# it is written for (confirmed -- the first version of this test did not fail
# under a sabotage that put -std back into the shared extras). Grep for the
# exact diagnostic, because "the build failed" is a different claim from
# "the flag leaked".
if [[ "$HAVE_CXX_TOOLCHAIN" == "true" ]]; then
    # cd + no -o: multi-source -c wants a directory destination (see case 8).
    ( cd "$SD" && "$AXL_CC" -std=gnu2x -Werror -c s.c s.cpp ) >"$SD/c.log" 2>&1
    std_c_rc=$?
    [[ "$std_c_rc" -eq 0 ]] && ! grep -q "valid for C/ObjC but not for C++" "$SD/c.log"
    check "$?" "-std=<C> in a mixed C/C++ build never reaches g++ (rc=$std_c_rc)"
else
    check 0 "SKIP: no C++ toolchain — mixed-build -std leak check not run"
fi

# 9d. The same silent drop reachable by extension dispatch rather than -x:
# a C standard with only .cpp sources can never be applied.
if [[ "$HAVE_CXX_TOOLCHAIN" == "true" ]]; then
    "$AXL_CC" -std=gnu2x -c "$SD/s.cpp" -o "$SD/s3.o" >"$SD/only.log" 2>&1
    only_rc=$?
    [[ "$only_rc" -ne 0 ]] && grep -q "names a C standard" "$SD/only.log"
    check "$?" "-std=<C> with only C++ sources errors instead of dropping (rc=$only_rc)"
else
    check 0 "SKIP: no C++ toolchain — extension-dispatch -std check not run"
fi

# 9b. axl-c++ forces -x c++ on EVERY source, so a C standard can never be
# applied. It must say so: before the split g++ rejected it with a clear
# message, and a silent build at the wrong standard is strictly worse.
if [[ -x "$CXX_DRV" ]]; then
    "$CXX_DRV" -std=gnu17 -c "$SD/s.cpp" -o "$SD/s2.o" >"$SD/x.log" 2>&1
    xmm_rc=$?
    [[ "$xmm_rc" -ne 0 ]] && grep -q "names a C standard" "$SD/x.log"
    check "$?" "axl-c++ -std=<C> errors clearly instead of dropping it (rc=$xmm_rc)"
else
    # Balancer: the populated path above contributes one check, so the skip
    # path must too, or the ratchet drifts by arch.
    check 0 "SKIP: axl-c++ absent — -std=<C> mismatch check not run"
fi

# 9c. --service re-invokes axl-cc TWICE (driver, then launcher app); -std lives
# outside CFLAGS_EXTRA now, so it must be forwarded explicitly or both passes
# silently fall back to the default. --verbose echoes each compile, so grep the
# command lines rather than trusting that a successful build used the flag.
#
# COUNT SUB-BUILDS, NOT MENTIONS. --verbose echoes more than one command per
# pass -- the real compile AND the hermeticity -M pass, which mirrors the
# compile's language flags on purpose and so carries -std too. A bare count of
# -std lines therefore reads 4 for two passes, which means `-ge 2` is satisfied
# by ONE pass and the assertion stops proving what its name claims. Measured:
# it silently went from 2 to 4 the moment the -M pass started being echoed.
#
# The filter is ` -c `, not a raised threshold: only a real compile carries it
# (the -M pass preprocesses and emits no object, the link is ld). A threshold
# bumped to 4 would re-break the next time anything else echoes the flag,
# which is exactly how this got weakened in the first place.
#
# Uses the real service example, not a stub: a fixture with no AXL_SERVICE_DRIVER
# fails pass 1 on an undefined DriverEntry, pass 2 never runs, and the check
# then proves only half of what its name claims. Two occurrences is the
# assertion — one per pass.
#
# cd into the work dir: --service writes NAME.efi / NAME-dxe.efi (and .so) to
# the CWD under fixed names, which is the repo root when the suite runs.
# The service NAME is load-bearing, not arbitrary: --service NAME generates the
# embed symbols axl_embedded_NAME{,_end}, and service-demo.c references
# axl_embedded_service_demo by hand. A mismatched name fails pass 1 on those
# undefined symbols — which looks like an -std problem and is not.
SVC_SRC="$PROJECT_DIR/sdk/examples/service-demo.c"
if [[ -f "$SVC_SRC" ]]; then
    ( cd "$SD" && "$AXL_CC" --verbose --service service_demo -std=gnu2x "$SVC_SRC" ) \
        >"$SD/svc.log" 2>&1
    svc_rc=$?
    # `grep -c` exits 1 on no match, so || true -- and the count still comes
    # from its stdout, which is "0" in that case.
    svc_n=$(grep -- "-std=gnu2x" "$SD/svc.log" | grep -c -- " -c " || true)
    [[ "$svc_rc" -eq 0 && "$svc_n" -ge 2 ]]
    check "$?" "--service forwards -std to BOTH sub-builds (rc=$svc_rc, ${svc_n} compile(s))"
else
    check 0 "SKIP: sdk/examples/service-demo.c absent — --service -std check not run"
fi

# --- Constructors that nothing would run ------------------------------------
#
# AXL walks .init_array only. The linker scripts also bound the legacy .ctors
# with __CTOR_LIST__/__CTOR_END__, and nothing reads those -- so a non-empty
# .ctors is code the author expects to execute and that silently will not.
#
# THE REACHABLE CAUSE IS A COMPILER. GCC's x86_64-*-elf target defaults to
# .ctors; AXL's own toolchain escapes it only via --enable-initfini-array
# (14.3.0-axl2). An AXL_X64_GXX pointing at an older build -- a stale override,
# a warm CI cache -- silently disables every global constructor in the image.
#
# SYNTHESIZED IN ASSEMBLY rather than by invoking such a compiler, deliberately:
# a test that needs the OLD toolchain installed would SKIP everywhere it
# matters, including CI. Ten lines of .S reproduce the exact condition the
# guard inspects, on any machine.
# $WORK, not $DW: $DW belongs to the --depfile subtest above, and nesting
# here would make this block depend on that one still existing.
CT="$WORK/ctors"; mkdir -p "$CT"
cat > "$CT/ctors.S" <<'EOS'
    .text
    .globl axl_test_ctor_fn
axl_test_ctor_fn:
    ret
    .section .ctors,"aw",@progbits
    .align 8
    .quad axl_test_ctor_fn
EOS
printf '#include <axl.h>\nint main(void){ axl_print("hi\\n"); return 0; }\n' \
    > "$CT/main.c"

if "$AXL_CC" -c "$CT/ctors.S" -o "$CT/ctors.o" >"$CT/asm.log" 2>&1; then
    "$AXL_CC" "$CT/main.c" "$CT/ctors.o" -o "$CT/bad.efi" >"$CT/link.log" 2>&1
    ct_rc=$?
    [[ "$ct_rc" -ne 0 ]] && grep -q "constructors in .ctors" "$CT/link.log"
    check "$?" "an image with unwalked .ctors is REJECTED (rc=$ct_rc)"

    [[ ! -f "$CT/bad.efi" ]]
    check "$?" "the rejected link wrote no .efi"

    # The control. Without it, a guard that rejected EVERY link would pass the
    # assertion above -- and the .ctors bounds are emitted into every image, so
    # an off-by-one comparison would do exactly that.
    "$AXL_CC" "$CT/main.c" -o "$CT/good.efi" >"$CT/good.log" 2>&1
    check "$?" "the same source WITHOUT the .ctors object still links"
else
    check 1 "axl-cc assembles a .S fixture (see $CT/asm.log)"
fi

# --- Hermeticity: no host headers, no host libraries -------------------------
#
# A UEFI image cannot use either -- they describe another libc, another ABI and
# an OS that will not be there -- and the failure is not a link error, it is a
# struct that disagrees at runtime. Two checks, because neither covers the
# other:
#
#   FLAGS    fire on intent, before anything compiles, so the message names the
#            flag rather than a header six includes down. This is also the ONLY
#            one that can see `-L/usr/lib`: a depfile lists headers.
#   -MD      the compiler's own record of every file it OPENED. Catches an
#            absolute `#include "/usr/..."`, which names no flag at all.
#            -MD and not -MMD: -MMD omits SYSTEM headers by definition, so a
#            leak through `-isystem /usr/include` is invisible to it (measured:
#            -MMD 0 hits, -MD 19, same TU).
HM="$WORK/herm"; mkdir -p "$HM"
printf '#include <axl.h>\nint main(void){ return 0; }\n' > "$HM/clean.c"
printf '#include <axl.h>\n#include "/usr/include/linux/limits.h"\nint main(void){ return PATH_MAX; }\n' \
    > "$HM/absinc.c"

"$AXL_CC" -I/usr/include "$HM/clean.c" -o "$HM/a.efi" >"$HM/inc.log" 2>&1
hm_rc=$?
[[ "$hm_rc" -ne 0 ]] && grep -q "names a HOST path" "$HM/inc.log"
check "$?" "-I/usr/include is rejected before compiling (rc=$hm_rc)"

"$AXL_CC" -Wl,-L/usr/lib "$HM/clean.c" -o "$HM/b.efi" >"$HM/lib.log" 2>&1
hm_rc=$?
[[ "$hm_rc" -ne 0 ]] && grep -q "names a HOST path" "$HM/lib.log"
check "$?" "-Wl,-L/usr/lib is rejected — no header check could see it (rc=$hm_rc)"

# The case ONLY the -MD scan catches: the source names the path itself.
if [[ -r /usr/include/linux/limits.h ]]; then
    "$AXL_CC" "$HM/absinc.c" -o "$HM/c.efi" >"$HM/abs.log" 2>&1
    hm_rc=$?
    [[ "$hm_rc" -ne 0 ]] && grep -q "reached the HOST's headers" "$HM/abs.log"
    check "$?" "an absolute #include of a host header is rejected (rc=$hm_rc)"

    grep -q "/usr/include/linux/limits.h" "$HM/abs.log"
    check "$?" "...and the offending header is named, not just the source"
else
    check 0 "SKIP: /usr/include/linux/limits.h absent — absolute-include case not run"
    check 0 "SKIP: /usr/include/linux/limits.h absent — header-naming case not run"
fi

# The two regressions the FIRST version of these checks shipped, both found by
# review rather than by the tests above.
#
#   1. A leak behind a preprocessor guard. The -M pass omitted the real
#      compile's -D flags, so a host include inside `#ifdef NDEBUG` was opened
#      by a --release build and invisible to the check.
#   2. A host archive handed in POSITIONALLY. No flag scan and no depfile can
#      see it, and it is the more dangerous direction: a glibc object linked
#      straight into a firmware image.
if [[ -r /usr/include/linux/limits.h ]]; then
    printf '#include <axl.h>\n#ifdef NDEBUG\n#include "/usr/include/linux/limits.h"\n#endif\nint main(void){ return 0; }\n' \
        > "$HM/guarded.c"
    "$AXL_CC" --release "$HM/guarded.c" -o "$HM/g.efi" >"$HM/guard.log" 2>&1
    hm_rc=$?
    [[ "$hm_rc" -ne 0 ]] && grep -q "reached the HOST's headers" "$HM/guard.log"
    check "$?" "a host header behind #ifdef NDEBUG is still caught (rc=$hm_rc)"
else
    check 0 "SKIP: /usr/include/linux/limits.h absent — #ifdef-guarded case not run"
fi

if [[ -r /usr/lib64/libm.a || -r /usr/lib/x86_64-linux-gnu/libm.a ]]; then
    hostlib=/usr/lib64/libm.a
    [[ -r "$hostlib" ]] || hostlib=/usr/lib/x86_64-linux-gnu/libm.a
    "$AXL_CC" "$HM/clean.c" "$hostlib" -o "$HM/e.efi" >"$HM/poslib.log" 2>&1
    hm_rc=$?
    [[ "$hm_rc" -ne 0 ]] && grep -q "names a HOST path" "$HM/poslib.log"
    check "$?" "a host .a passed positionally is rejected (rc=$hm_rc)"
else
    check 0 "SKIP: no host libm.a — positional-archive case not run"
fi

# THE PACKAGED-INSTALL CASE, which is why the exemption is on the SDK's include
# DIR and not on $SDK_DIR. `install.sh --prefix /usr` is supported, so a
# .deb consumer's own headers sit at /usr/include/axl-sdk/. Exempting the
# PREFIX there would whitelist the entire host tree and silently disable this
# check exactly where it ships; exempting the prefix was in fact the first fix
# attempted, and this is what caught it.
sdk_inc_exempt=$(printf '%s\n' /usr/include/axl-sdk/axl.h /usr/include/stdio.h \
    | grep -E '^(/usr/|/lib/)' | grep -vc "^/usr/include/axl-sdk/")
[[ "$sdk_inc_exempt" -eq 1 ]]
check "$?" "with SDK_DIR=/usr the exemption spares axl-sdk/ and NOT stdio.h"

# The control. Without it a check that rejected EVERYTHING would pass above.
"$AXL_CC" "$HM/clean.c" -o "$HM/ok.efi" >"$HM/ok.log" 2>&1
check "$?" "a build naming no host path still succeeds"

# The opt-out is documented, so it must work — otherwise the error message
# tells the user to do something that fails. It lifts BOTH halves at once: a
# host directory on the search path (the flag scan) and a host header the
# source opens itself (the -MD scan), each rejected above without it.
#
# The host directory goes AFTER the toolchain's own (-idirafter), not in front
# of them (-I): what is under test is axl-cc's check, not whether the host's
# libc headers compile freestanding. They do not on a multiarch layout --
# Debian/Ubuntu's /usr/include/stdint.h includes <bits/libc-header-start.h>,
# which lives in /usr/include/x86_64-linux-gnu -- so `-I/usr/include` failed
# in gcc there, after axl-cc had permitted it. linux/limits.h includes nothing.
"$AXL_CC" --allow-host-paths -idirafter/usr/include "$HM/absinc.c" \
    -o "$HM/d.efi" >"$HM/opt.log" 2>&1
opt_rc=$?
check "$opt_rc" "--allow-host-paths permits it, as the error message promises"
[[ "$opt_rc" -eq 0 ]] || sed 's/^/      /' "$HM/opt.log" | head -5

# --------------------------------------------------------------------------
# --minimal-runtime and the log engine.
#
# The engine is opt-in at link time, so a --minimal-runtime app that calls
# axl_error() gets a NO-OP unless it asks for `log`. Silence that the author
# did not choose is the failure mode this section exists to prevent: axl-cc
# reads the caller's OWN objects for a reference to axl_log_full and refuses
# the link unless one of `log` / `nolog` says which they meant.
#
# `nolog` is not decoration -- without it the check would have no way to say
# "yes, silent, I know", and a check with no escape hatch gets disabled.
# --------------------------------------------------------------------------
ML="$WORK/minlog"
mkdir -p "$ML"
cat > "$ML/logs.c" <<'EOF'
#include <axl.h>
AXL_LOG_DOMAIN("t");
int main(void) { axl_error("x"); return 0; }
EOF
cat > "$ML/quiet.c" <<'EOF'
int main(void) { return 0; }
EOF

# The image's link map is the reading, not the exit code: every one of these
# links succeeds, and what differs is whether axl-log's member is in it.
# Named axl-log.o in an archive make built, axl-log.c.obj in CMake's (the
# SDK's since slice 5b, docs/AXL-Build-System-Design.md §10.9): the member is
# the same object either way, and the map names it by the archive's spelling.
engine_linked() { grep -qE 'libaxl\.a\(axl-log\.(o|c\.obj)\)' "$1"; }

"$AXL_CC" --minimal-runtime "$ML/logs.c" -o "$ML/a.efi" >"$ML/bare.log" 2>&1
ml_rc=$?
[[ "$ml_rc" -ne 0 ]] && grep -q -- "--minimal-runtime=log" "$ML/bare.log" \
                     && grep -q -- "nolog" "$ML/bare.log"
check "$?" "--minimal-runtime on a logging app errors and names log/nolog (rc=$ml_rc)"

"$AXL_CC" --minimal-runtime=log "$ML/logs.c" -Wl,-Map="$ML/on.map" \
    -o "$ML/on.efi" >"$ML/on.log" 2>&1
ml_rc=$?
[[ "$ml_rc" -eq 0 ]] && engine_linked "$ML/on.map"
check "$?" "--minimal-runtime=log links the log engine (rc=$ml_rc)"

"$AXL_CC" --minimal-runtime=nolog "$ML/logs.c" -Wl,-Map="$ML/off.map" \
    -o "$ML/off.efi" >"$ML/off.log" 2>&1
ml_rc=$?
[[ "$ml_rc" -eq 0 ]] && ! engine_linked "$ML/off.map"
check "$?" "--minimal-runtime=nolog builds and drops the log engine (rc=$ml_rc)"

# The control. A check that rejected every --minimal-runtime link would pass
# the first assertion above on its own.
"$AXL_CC" --minimal-runtime "$ML/quiet.c" -o "$ML/q.efi" >"$ML/quiet.log" 2>&1
check "$?" "--minimal-runtime on an app that never logs still builds"

# ...and the case where the check cannot RUN. An unreadable object makes the
# nm scan fail, which looks exactly like "nothing in here logs" -- so treating
# the two the same would ship a silent image on a broken toolchain and say
# nothing. The refusal must name the ambiguity, not guess.
printf 'not an object\n' > "$ML/bad.o"
"$AXL_CC" --minimal-runtime "$ML/quiet.c" "$ML/bad.o" -o "$ML/u.efi" \
    >"$ML/unreadable.log" 2>&1
ml_rc=$?
[[ "$ml_rc" -ne 0 ]] && grep -q "cannot tell whether this app logs" "$ML/unreadable.log"
check "$?" "an unreadable object errors rather than assuming silence (rc=$ml_rc)"

# ...and naming the answer gets past it, so the escape hatch the message
# offers actually works.
"$AXL_CC" --minimal-runtime=nolog "$ML/quiet.c" "$ML/bad.o" -o "$ML/u2.efi" \
    >"$ML/unreadable2.log" 2>&1
ml_rc=$?
# The link itself still fails on the junk object -- that is ld's business and
# it says so loudly. What must NOT appear is this driver's ambiguity refusal.
! grep -q "cannot tell whether this app logs" "$ML/unreadable2.log"
check "$?" "naming nolog gets past the ambiguity check (rc=$ml_rc)"

# The other control, and the one that matters most: an ORDINARY build is
# untouched. If the seam ever stopped being pulled by default, every image AXL
# has ever produced would go silent and no other assertion here would notice.
"$AXL_CC" "$ML/logs.c" -Wl,-Map="$ML/full.map" -o "$ML/full.efi" \
    >"$ML/full.log" 2>&1
ml_rc=$?
[[ "$ml_rc" -eq 0 ]] && engine_linked "$ML/full.map"
check "$?" "a default (full-runtime) build still links the log engine (rc=$ml_rc)"

# --------------------------------------------------------------------------
# --minimal-runtime and argv: the SAME refusal shape as log, for a hazard that
# cannot be detected the same way.
#
# `args` used to be a silent feature: pass it and main gets argc/argv, omit it
# and it does not. The log side refuses rather than shipping unchosen silence,
# and this is the same class of defect one step quieter -- main receives argc=0
# and nothing anywhere says so.
#
# WHAT MAKES IT DIFFERENT. Log is DETECTABLE: calling axl_error leaves an
# undefined axl_log_full in the caller's object, so `nm -u` answers the
# question. argv leaves NO symbol -- it arrives in registers, and `main(void)`
# and `main(int, char **)` are the same name with the same linkage. So the
# reading comes from DWARF instead: -g -gdwarf is on in DEBUG *and* RELEASE, so
# main's DW_TAG_formal_parameter children are there to count.
#
# And when they are NOT -- a prebuilt object compiled elsewhere without debug
# info -- that is the `cannot tell` branch, which log already has and which
# matters more here: "could not look" and "main takes no arguments" are the
# same empty answer, and guessing wrong produces an image whose argv is
# silently empty.
#
# NOTE ON WHAT IS NOT ASSERTED. There is deliberately no link-map assertion
# pairing `=args` against `=noargs`, because today it would be a lie: every
# link carries axl-cxxrt-stubs.o (the porting layer travels with the C
# library), it strongly references axl_file_info, and that drags
# axl-fs.o -> axl-driver.o -> axl-app.o, which is what defines _axl_args_init.
# So argv currently arrives whether or not you ask. That is the coincidence
# this refusal exists to stop depending on -- so what IS asserted is that the
# DECLARATION reaches the link line, which is the part that stays true when the
# coincidence moves.
# --------------------------------------------------------------------------
MA="$WORK/minargs"
mkdir -p "$MA"
cat > "$MA/uses.c" <<'EOF'
int main(int argc, char **argv) { (void)argv; return argc; }
EOF
cat > "$MA/void.c" <<'EOF'
int main(void) { return 0; }
EOF

# 1. The refusal itself, and it must name BOTH spellings -- a message that
#    offers only `args` teaches everyone to opt in whether they need it or not.
"$AXL_CC" --minimal-runtime "$MA/uses.c" -o "$MA/a.efi" >"$MA/bare.log" 2>&1
ma_rc=$?
[[ "$ma_rc" -ne 0 ]] && grep -q -- "--minimal-runtime=args" "$MA/bare.log" \
                     && grep -q -- "noargs" "$MA/bare.log"
check "$?" "--minimal-runtime on an app whose main takes argv errors, naming args/noargs (rc=$ma_rc)"

# 2. THE CONTROL, and the one that matters: a check that refused every minimal
#    link would pass assertion 1 on its own. main(void) is the shape that has
#    nothing to declare, and it must still build with no ceremony.
"$AXL_CC" --minimal-runtime "$MA/void.c" -o "$MA/v.efi" >"$MA/void.log" 2>&1
check "$?" "--minimal-runtime on a main(void) app still builds untouched"

# 3. `=args` builds AND puts the declaration on the ld line. This is the
#    assertion with teeth: -u _axl_args_init is what still pulls axl-app.o on
#    the day the incidental chain above stops doing it for free.
"$AXL_CC" -v --minimal-runtime=args "$MA/uses.c" -o "$MA/on.efi" >"$MA/on.log" 2>&1
ma_rc=$?
[[ "$ma_rc" -eq 0 ]] && grep -q -- "-u _axl_args_init" "$MA/on.log"
check "$?" "--minimal-runtime=args builds and forces _axl_args_init (rc=$ma_rc)"

# 4. ...and `=noargs` builds WITHOUT it. Without this pair, a --minimal-runtime
#    that appended the -u unconditionally would satisfy 3 and mean nothing.
"$AXL_CC" -v --minimal-runtime=noargs "$MA/uses.c" -o "$MA/off.efi" >"$MA/off.log" 2>&1
ma_rc=$?
[[ "$ma_rc" -eq 0 ]] && ! grep -q -- "-u _axl_args_init" "$MA/off.log"
check "$?" "--minimal-runtime=noargs builds and does NOT force it (rc=$ma_rc)"

# 5. The two answers to one question cannot both be given.
"$AXL_CC" --minimal-runtime=args,noargs "$MA/void.c" -o "$MA/c.efi" >"$MA/contra.log" 2>&1
ma_rc=$?
[[ "$ma_rc" -ne 0 ]] && grep -q "contradict" "$MA/contra.log"
check "$?" "--minimal-runtime=args,noargs is refused as contradictory (rc=$ma_rc)"

# 6. The `cannot tell` branch. A prebuilt object with no debug info hides
#    main's arity, which looks exactly like main(void) -- so treating the two
#    the same would ship an image with empty argv and say nothing.
[[ -n "$X64_GCC" ]] && "$X64_GCC" -c -g0 -ffreestanding "$MA/uses.c" -o "$MA/nodwarf.o" 2>/dev/null
if [[ -f "$MA/nodwarf.o" ]]; then
    "$AXL_CC" --minimal-runtime "$MA/nodwarf.o" -o "$MA/u.efi" >"$MA/nod.log" 2>&1
    ma_rc=$?
    [[ "$ma_rc" -ne 0 ]] && grep -q "cannot tell whether this app reads argv" "$MA/nod.log"
    check "$?" "an object with no debug info errors rather than assuming main(void) (rc=$ma_rc)"

    # ...and the escape hatch the message offers actually works. A check with
    # no way past it gets disabled.
    "$AXL_CC" --minimal-runtime=noargs "$MA/nodwarf.o" -o "$MA/u2.efi" >"$MA/nod2.log" 2>&1
    ! grep -q "cannot tell whether this app reads argv" "$MA/nod2.log"
    check "$?" "naming noargs gets past the arity ambiguity check"
else
    check 0 "SKIP: no cross gcc to build a debug-info-free object"
    check 0 "SKIP: (paired with the above)"
fi

# 6b. C++ NESTS subprograms, and the arity reader must survive it. A lambda's
#     operator() and a local class's member function are DW_TAG_subprogram DIEs
#     *inside* main's -- so a reader that tracks one frame loses main's identity
#     the moment it descends, and answers "unknown" (or worse, the nested
#     function's parameter count) for a main it can plainly see. Both spellings
#     are asserted because they nest at different depths, and both were wrong.
#
#     This is the case no C fixture can reach, which is exactly why it is here:
#     every other assertion in this section passes against a reader that is
#     broken for every C++ app that uses a lambda.
if [[ -n "$X64_GXX" ]]; then
    cat > "$MA/lam_void.cpp" <<'EOF'
int main(void) { auto g = [](int a, int b) { return a + b; }; return g(1, 2); }
EOF
    cat > "$MA/lam_args.cpp" <<'EOF'
int main(int argc, char **argv) { auto g = [](int a) { return a; }; (void)argv; return g(argc); }
EOF
    cat > "$MA/lcl_void.cpp" <<'EOF'
int main(void) { struct L { int f(int a, int b) { return a + b; } }; L l; return l.f(1, 2); }
EOF
    "$AXL_CC" --minimal-runtime "$MA/lam_void.cpp" -o "$MA/lv.efi" >"$MA/lv.log" 2>&1
    check "$?" "--minimal-runtime on a C++ main(void) with a lambda still builds"

    "$AXL_CC" --minimal-runtime "$MA/lcl_void.cpp" -o "$MA/cv.efi" >"$MA/cv.log" 2>&1
    check "$?" "--minimal-runtime on a C++ main(void) with a local class still builds"

    # ...and the nesting must not hide a main that DOES take argv.
    "$AXL_CC" --minimal-runtime "$MA/lam_args.cpp" -o "$MA/la.efi" >"$MA/la.log" 2>&1
    ma_rc=$?
    [[ "$ma_rc" -ne 0 ]] && grep -q -- "noargs" "$MA/la.log"
    check "$?" "--minimal-runtime on a C++ main(argc,argv) with a lambda still refuses (rc=$ma_rc)"
else
    check 0 "SKIP: no C++ cross toolchain for the nested-subprogram cases"
    check 0 "SKIP: (paired)"
    check 0 "SKIP: (paired)"
fi

# 7. An ORDINARY build is untouched. --minimal-runtime is the only shape that
#    has to ask; every other one links argv by default and always has.
"$AXL_CC" "$MA/uses.c" -o "$MA/full.efi" >"$MA/full.log" 2>&1
ma_rc=$?
[[ "$ma_rc" -eq 0 ]] && ! grep -q "reads argv" "$MA/full.log"
check "$?" "a default (full-runtime) build never asks about argv (rc=$ma_rc)"

# 8. --archive: a static library from objects, with the toolchain's own ar.
#    The archive is RECREATED, never updated in place, so an object dropped
#    from the list leaves no member behind (`ar rcs` keeps it). Refuses what
#    is not an object, and wants an output name.
AR="$WORK/ar"
mkdir -p "$AR"
printf 'int ar_one(void);\nint ar_one(void) { return 1; }\n' > "$AR/one.c"
printf 'int ar_two(void);\nint ar_two(void) { return 2; }\n' > "$AR/two.c"
"$AXL_CC" -c "$AR/one.c" -o "$AR/one.o" >"$AR/c1.log" 2>&1 \
    && "$AXL_CC" -c "$AR/two.c" -o "$AR/two.o" >"$AR/c2.log" 2>&1
check "$?" "--archive: CONTROL: two objects compile"
"$AXL_CC" --archive -o "$AR/libpair.a" "$AR/one.o" "$AR/two.o" >"$AR/a1.log" 2>&1
ar_rc=$?
[[ "$ar_rc" -eq 0 && "$(ar t "$AR/libpair.a" | tr '\n' ' ')" == "one.o two.o " ]]
check "$?" "--archive: the archive holds exactly the objects given, in order (rc=$ar_rc)"
"$AXL_CC" --archive -o "$AR/libpair.a" "$AR/one.o" >"$AR/a2.log" 2>&1
ar_rc=$?
[[ "$ar_rc" -eq 0 && "$(ar t "$AR/libpair.a" | tr '\n' ' ')" == "one.o " ]]
check "$?" "--archive: rebuilding with fewer objects leaves no stale member (rc=$ar_rc)"
"$AXL_CC" --archive -o "$AR/libbad.a" "$AR/one.c" >"$AR/a3.log" 2>&1
ar_rc=$?
[[ "$ar_rc" -ne 0 && "$(cat "$AR/a3.log")" == "ERROR: --archive takes object files (.o) only: $AR/one.c" \
    && ! -e "$AR/libbad.a" ]]
check "$?" "--archive: a source among the inputs is refused, by name, and no archive written (rc=$ar_rc)"
"$AXL_CC" --archive "$AR/one.o" >"$AR/a4.log" 2>&1
ar_rc=$?
[[ "$ar_rc" -ne 0 && "$(cat "$AR/a4.log")" == "ERROR: --archive needs -o FILE.a" ]]
check "$?" "--archive: no output name is refused (rc=$ar_rc)"
"$AXL_CC" --archive -o "$AR/libnone.a" >"$AR/a5.log" 2>&1
ar_rc=$?
[[ "$ar_rc" -ne 0 && "$(cat "$AR/a5.log")" == "ERROR: --archive needs at least one object file" && ! -e "$AR/libnone.a" ]]
check "$?" "--archive: no objects is refused, and no archive written (rc=$ar_rc)"
"$AXL_CC" --archive -o "$AR/two.o" "$AR/one.o" >"$AR/a6.log" 2>&1
ar_rc=$?
[[ "$ar_rc" -ne 0 && "$(cat "$AR/a6.log")" == "ERROR: --archive -o must name a .a file: $AR/two.o" && -s "$AR/two.o" ]]
check "$?" "--archive: an output that is not a .a is refused, and left as it was (rc=$ar_rc)"
"$AXL_CC" --archive -O2 -o "$AR/libflag.a" "$AR/one.o" >"$AR/a7.log" 2>&1
ar_rc=$?
[[ "$ar_rc" -ne 0 && "$(cat "$AR/a7.log")" == "ERROR: --archive takes only --arch, -o and object files, not: -O2" && ! -e "$AR/libflag.a" ]]
check "$?" "--archive: a compile or link flag is refused rather than ignored (rc=$ar_rc)"
"$AXL_CC" --archive -o "$AR/liba.a" -o "$AR/libb.a" "$AR/one.o" >"$AR/a8.log" 2>&1
ar_rc=$?
[[ "$ar_rc" -ne 0 && "$(cat "$AR/a8.log")" == "ERROR: --archive takes one -o, not two: $AR/libb.a" \
    && ! -e "$AR/liba.a" && ! -e "$AR/libb.a" ]]
check "$?" "--archive: a second -o is refused rather than overriding the first (rc=$ar_rc)"
"$(dirname "$AXL_CC")/axl-c++" --archive -o "$AR/libcxx.a" "$AR/one.o" "$AR/two.o" >"$AR/a9.log" 2>&1
ar_rc=$?
[[ "$ar_rc" -eq 0 && "$(ar t "$AR/libcxx.a" | tr '\n' ' ')" == "one.o two.o " ]]
check "$?" "--archive: works through axl-c++ too (its -x c++ is accepted) (rc=$ar_rc)"
# NO TEMPORARY DIRECTORY LEFT BEHIND, on any path. axl-cc makes its scratch
# directory in $TMPDIR; each run here gets a fresh, empty one, which must be
# empty again afterwards -- the archive path (it exec's ar), a compile that
# succeeds, and a compile that FAILS, which leaked one directory per run in
# /tmp when cleanup was by hand on each success path (set -e exits early).
tmpchk() {   # tmpchk NAME CMD... -- "<entries left in a fresh TMPDIR> <pid>"
    local name="$1"; shift
    mkdir -p "$WORK/tmp-$name"
    # exec keeps the pid, which named the scratch dir before (/tmp/axl-cc-PID):
    # checked too, so a driver that ignores TMPDIR cannot pass by leaving
    # its leftovers somewhere this does not look.
    local pid
    pid=$(TMPDIR="$WORK/tmp-$name" bash -c 'echo $$; exec "$@" >"$0" 2>&1' "$WORK/tmp-$name.log" "$@")
    echo "$(ls -A "$WORK/tmp-$name" | wc -l | tr -d ' ') $pid"
}
leftover() {   # leftover PID -- "none", or the old-style dir it left
    [[ -e "/tmp/axl-cc-$1" ]] && echo "/tmp/axl-cc-$1" || echo none
}
read -r n pid <<< "$(tmpchk ar "$AXL_CC" --archive -o "$AR/libtmp.a" "$AR/one.o")"
[[ "$n" == 0 && "$(leftover "$pid")" == none && -s "$AR/libtmp.a" ]]
check "$?" "--archive: leaves nothing behind ($n in TMPDIR, $(leftover "$pid"))"
read -r n pid <<< "$(tmpchk ok "$AXL_CC" -v -c "$SRC" -o "$WORK/tmpok.o")"
[[ "$n" == 0 && "$(leftover "$pid")" == none && -s "$WORK/tmpok.o" ]]
check "$?" "a compile that succeeds leaves nothing behind ($n in TMPDIR, $(leftover "$pid"))"
# The control: the scratch dir really was made in TMPDIR (-v echoes the
# commands, which name it), so an empty TMPDIR above means it was removed.
grep -qF "$WORK/tmp-ok/axl-cc." "$WORK/tmp-ok.log"
check "$?" "control: axl-cc made its scratch directory in TMPDIR"
printf 'int main(void) { this is not C; }\n' > "$WORK/broken.c"
read -r n pid <<< "$(tmpchk bad "$AXL_CC" "$WORK/broken.c" -o "$WORK/broken.efi")"
[[ "$n" == 0 && "$(leftover "$pid")" == none && ! -e "$WORK/broken.efi" ]] && grep -q 'error' "$WORK/tmp-bad.log"
check "$?" "a compile that FAILS leaves nothing behind either ($n in TMPDIR, $(leftover "$pid"))"
rm -rf "/tmp/axl-cc-$pid"   # the old driver's leftover, if this run made one

# ...and a run KILLED mid-compile (a test's timeout, a Ctrl-C): with cleanup
# only on its own exit paths, that is where the leftovers came from -- 120
# /tmp/axl-cc-<pid> dirs, every ordinary exit path clean. A stand-in compiler
# holds axl-cc mid-compile (it records that it started, then waits); the run
# is then sent TERM, and must leave nothing.
mkdir -p "$WORK/tmp-kill" "$WORK/fakecc"
cat > "$WORK/fakecc/gcc" <<FAKE
#!/bin/bash
: > "$WORK/fakecc/started"
exec sleep 30
FAKE
chmod +x "$WORK/fakecc/gcc"
TMPDIR="$WORK/tmp-kill" AXL_X64_GCC="$WORK/fakecc/gcc" setsid "$AXL_CC" -c "$SRC" -o "$WORK/kill.o" >"$WORK/kill.log" 2>&1 &
kpid=$!
for _ in $(seq 1 300); do [[ -e "$WORK/fakecc/started" ]] && break; sleep 0.1; done   # 30 s: a loaded suite
during=$(ls -A "$WORK/tmp-kill" | wc -l | tr -d ' ')
kill -TERM "$kpid" 2>/dev/null; wait "$kpid" 2>/dev/null
kill -TERM -- "-$kpid" 2>/dev/null   # the stand-in compiler, in its session
[[ -e "$WORK/fakecc/started" && "$during" == 1 ]]
check "$?" "control: killed mid-compile, axl-cc had its scratch directory in TMPDIR ($during there)"
n=$(ls -A "$WORK/tmp-kill" | wc -l | tr -d ' ')
[[ "$n" == 0 && "$(leftover "$kpid")" == none ]]
check "$?" "a run killed mid-compile (TERM) leaves nothing behind ($n in TMPDIR, $(leftover "$kpid"))"
rm -rf "/tmp/axl-cc-$kpid"

# --run hands run-qemu.sh the CALLER's TMPDIR. axl-cc's scratch directory is
# its TMPDIR variable, removed before the exec; handing that on pointed
# run-qemu.sh's own mktemp at a directory that no longer exists. An SDK whose
# scripts/run-qemu.sh is a stub that reports the TMPDIR it was given (a real
# copy of axl-cc, so it resolves its own root there; everything else linked).
FAKE="$WORK/fakesdk"; mkdir -p "$FAKE/bin" "$FAKE/scripts"
SDKROOT="$(dirname "$(dirname "$AXL_CC")")"
for e in "$SDKROOT"/*; do [[ "$(basename "$e")" == bin ]] || ln -s "$e" "$FAKE/"; done
for e in "$SDKROOT"/bin/*; do ln -s "$e" "$FAKE/bin/"; done
rm -f "$FAKE/bin/axl-cc"; cp "$AXL_CC" "$FAKE/bin/axl-cc"
cat > "$FAKE/scripts/run-qemu.sh" <<'STUB'
#!/bin/bash
echo "RUNTMP=[${TMPDIR-unset}] $([[ -d "${TMPDIR:-/nonexistent}" ]] && echo exists || echo missing)"
STUB
chmod +x "$FAKE/scripts/run-qemu.sh"
mkdir -p "$WORK/tmp-run"
# (--run comes last: everything after it is run-qemu.sh's.)
TMPDIR="$WORK/tmp-run" "$FAKE/bin/axl-cc" "$SRC" -o "$WORK/run.efi" --run > "$WORK/run.log" 2>&1
grep -qxF "RUNTMP=[$WORK/tmp-run] exists" "$WORK/run.log"
check "$?" "--run hands run-qemu.sh the caller's TMPDIR, still there ($(grep '^RUNTMP=' "$WORK/run.log"))"
(unset TMPDIR; "$FAKE/bin/axl-cc" "$SRC" -o "$WORK/run2.efi" --run) > "$WORK/run2.log" 2>&1
grep -qxF "RUNTMP=[unset] missing" "$WORK/run2.log"
check "$?" "...and leaves TMPDIR unset when the caller had none ($(grep '^RUNTMP=' "$WORK/run2.log"))"
# ...and if that exec FAILS (run-qemu.sh not executable), axl-cc exits with
# TMPDIR already the caller's again: its cleanup must remove its OWN scratch
# directory, never the caller's TMPDIR and what is in it.
chmod -x "$FAKE/scripts/run-qemu.sh"
mkdir -p "$WORK/tmp-execfail"; : > "$WORK/tmp-execfail/callers-file"
TMPDIR="$WORK/tmp-execfail" "$FAKE/bin/axl-cc" "$SRC" -o "$WORK/run3.efi" --run > "$WORK/run3.log" 2>&1
rc3=$?
[[ $rc3 -ne 0 && -f "$WORK/tmp-execfail/callers-file" && "$(ls -A "$WORK/tmp-execfail")" == callers-file ]]
check "$?" "a failed --run exec leaves the caller's TMPDIR and its files alone, and no scratch (rc=$rc3; left: $(ls -A "$WORK/tmp-execfail" 2>/dev/null | paste -sd' '))"

echo "--- results ---"
echo "axl-cc flag passthrough: $pass passed, $fail failed"
[[ "$fail" -eq 0 ]] && exit 0 || exit 1
