#!/bin/bash
# test-meta: arch=none needs= est=6 local-only=0 builds=ARCH=x64,hello
# test-image-manifest.sh -- the image manifest that test selection diffs
# (docs/AXL-Test-Selection-Design.md §4.1-4.2).
#
# Pins scripts/image-manifest.py on fixture trees -- what a snapshot holds,
# what a diff calls changed (modified, added AND removed), that only declared
# images count, that a registry image missing on disk is an error -- and the
# base rule: `record` files a snapshot under the SOURCE CONTENT it was built
# from (the tracked work tree's git tree hash), so committing exactly what
# was built makes HEAD^{tree} the key, and declines when those bytes may not
# be that content's (changed or rewritten mid-build, an untracked input).
#
# Then axl-build.sh's side, with image-manifest.py replaced by a stub that
# logs its call (AXL_IMAGE_MANIFEST): a full build (`all`) records, a partial
# goal does not -- it leaves other images stale.
#
# Usage: ./test/integration/test-image-manifest.sh

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=/dev/null
source "$SCRIPT_DIR/common-test.sh"
set +e
set -uo pipefail

IM="$PROJECT_DIR/scripts/image-manifest.py"
TMP="$(mktemp -d -t axl-image-manifest.XXXXXXXX)"; axl_trap_exit 'rm -rf "$TMP"'

# want <label> <got> <want>
want() {
    if [[ "$2" == "$3" ]]; then test_host_pass "$1"
    else test_host_fail "$1: got
$2
want
$3"; fi
}

sha() { sha256sum "$1" | cut -d' ' -f1; }

echo "=== image manifest ==="

T="$TMP/tree"
mkdir -p "$T/a" "$T/b"
printf 'one' > "$T/a/x.efi"; printf 'two' > "$T/b/y.efi"; printf 'zz' > "$T/stray.efi"
printf 'a/x.efi\nb/y.efi\n' > "$T/axl-images.txt"

python3 "$IM" snapshot --tree "$T" --out "$TMP/base.txt"
want "snapshot: one line per declared image, sha256 then path, sorted; an undeclared .efi is absent" \
    "$(cat "$TMP/base.txt")" \
    "$(sha "$T/a/x.efi")  a/x.efi
$(sha "$T/b/y.efi")  b/y.efi"

printf 'ONE' > "$T/a/x.efi"
python3 "$IM" snapshot --tree "$T" --out "$TMP/now.txt"
want "diff: a modified image is named" "$(python3 "$IM" diff "$TMP/base.txt" "$TMP/now.txt")" "a/x.efi"
want "diff: identical manifests print nothing" \
    "$(python3 "$IM" diff "$TMP/base.txt" "$TMP/base.txt"; echo "rc=$?")" "rc=0"

printf 'b/y.efi\nc/new.efi\n' > "$T/axl-images.txt"; mkdir -p "$T/c"; printf 'n' > "$T/c/new.efi"
python3 "$IM" snapshot --tree "$T" --out "$TMP/now2.txt"
want "diff: an added and a removed image are both changed" \
    "$(python3 "$IM" diff "$TMP/base.txt" "$TMP/now2.txt")" "a/x.efi
c/new.efi"

printf 'b/y.efi\nc/gone.efi\n' > "$T/axl-images.txt"
out=$(python3 "$IM" snapshot --tree "$T" --out "$TMP/bad.txt" 2>&1); rc=$?
want "snapshot: a declared image not on disk is exit 2, named" "$out rc=$rc" \
    "image-manifest: c/gone.efi: in axl-images.txt but not built rc=2"
out=$(python3 "$IM" diff "$TMP/base.txt" "$TMP/no-such.txt" 2>&1); rc=$?
want "diff: an unreadable manifest is exit 2, named" "$out rc=$rc" \
    "image-manifest: $TMP/no-such.txt: cannot read: No such file or directory rc=2"

# --- record: keyed by SOURCE CONTENT ----------------------------------------
# A snapshot is filed under the git tree hash of the tracked files AS BUILT,
# so a commit of exactly what was last built already has its base (selection
# defaults to HEAD) -- and a dirty tree is recorded under its own content.
R="$TMP/repo"
git init -q "$R" && git -C "$R" -c user.email=t@t -c user.name=t commit -q --allow-empty -m base
printf 'tracked\n' > "$R/f.txt"; git -C "$R" add f.txt
git -C "$R" -c user.email=t@t -c user.name=t commit -q -m f
clean=$(git -C "$R" rev-parse 'HEAD^{tree}')
printf 'b/y.efi\n' > "$T/axl-images.txt"
# A real (tiny) ninja tree: record asks it which files the build reads.
cat > "$T/build.ninja" <<EOF2
rule cp
  command = cp \$in \$out
build b/y.efi: cp $R/f.txt
build all: phony b/y.efi
EOF2

want "tree-id: a clean tree's content is HEAD's tree" "$(python3 "$IM" tree-id --repo "$R")" "$clean"
# record runs right after a build, with the content and start time taken
# BEFORE it (axl-build.sh); standing in for that here.
rec() { python3 "$IM" record --tree "$T" --repo "$R" --content "$(python3 "$IM" tree-id --repo "$R")" \
            --since "$(date +%s.%N)" "$@"; }
out=$(python3 "$IM" record --tree "$T" --repo "$R" 2>&1); rc=$?
want "record: refused without --content and --since -- on disk alone the images may predate the sources" \
    "$(grep -c 'required' <<< "$out") rc=$rc" "1 rc=2"
printf 'untracked\n' > "$R/scratch.txt"
out=$(rec 2>&1); rc=$?
want "record: an untracked file that is no build input does not block it" "$out rc=$rc" \
    "image-manifest: recorded $clean (1 images) rc=0"
want "record: the snapshot is <tree>/.image-manifests/<content tree>.txt" \
    "$(cat "$T/.image-manifests/$clean.txt")" "$(sha "$T/b/y.efi")  b/y.efi"

printf 'edited\n' >> "$R/f.txt"
dirty=$(python3 "$IM" tree-id --repo "$R")
want "tree-id: an edited tracked file changes the content" "$([[ "$dirty" != "$clean" ]] && echo differs)" "differs"
out=$(rec 2>&1); rc=$?
want "record: a dirty tree is recorded under its own content" "$out rc=$rc" \
    "image-manifest: recorded $dirty (1 images) rc=0"
git -C "$R" -c user.email=t@t -c user.name=t commit -q -am edit
want "record: commit exactly what was built -- HEAD's tree IS the recorded key, no rebuild" \
    "$(ls "$T/.image-manifests/$(git -C "$R" rev-parse 'HEAD^{tree}').txt" 2>/dev/null | wc -l)" "1"
git -C "$R" -c user.email=t@t -c user.name=t reset -q --hard HEAD~1

rec >/dev/null 2>&1
printf 'TWO' > "$T/b/y.efi"
out=$(rec 2>&1); rc=$?
want "record: the same content with other bytes warns -- a nondeterministic build -- and replaces" \
    "$out rc=$rc" \
    "image-manifest: WARNING: $clean: 1 image(s) differ from this content's last build -- a nondeterministic build
image-manifest: recorded $clean (1 images) rc=0"

# --- record: bytes that may not be this content's ----------------------------
rm -rf "$T/.image-manifests"
out=$(python3 "$IM" record --tree "$T" --repo "$R" --content 0000000000000000000000000000000000000000 --since "$(date +%s.%N)" 2>&1); rc=$?
want "record: the sources changed during the build -- declined" "$out rc=$rc" \
    "image-manifest: not recorded -- the sources changed during the build (0000000000000000000000000000000000000000 -> $clean) rc=0"

since=$(date +%s.%N); sleep 0.05; touch "$R/f.txt"
out=$(python3 "$IM" record --tree "$T" --repo "$R" --content "$(python3 "$IM" tree-id --repo "$R")" --since "$since" 2>&1); rc=$?
want "record: a tracked file written during the build (a stash, an edit reverted) -- declined" \
    "$out rc=$rc" \
    "image-manifest: not recorded -- f.txt was written during the build; the bytes may not be $clean's rc=0"

printf 'new\n' > "$R/new.c"
cat > "$T/build.ninja" <<EOF2
rule cp
  command = cat \$in > \$out
build b/y.efi: cp $R/f.txt $R/new.c
build all: phony b/y.efi
EOF2
out=$(rec 2>&1); rc=$?
want "record: an untracked file the build reads -- declined, named" "$out rc=$rc" \
    "image-manifest: not recorded -- new.c is a build input git does not track rc=0"
want "record: ...and nothing written" "$(ls -A "$T/.image-manifests" 2>/dev/null)" ""
# A new build input that is STAGED (git add) or intent-to-add (git add -N) is
# in no tree HEAD has -- the key would read HEAD's content over its bytes.
git -C "$R" add new.c
out=$(rec 2>&1); rc=$?
want "record: a STAGED new build input -- declined, named" "$out rc=$rc" \
    "image-manifest: not recorded -- new.c is a build input git does not track rc=0"
git -C "$R" rm -q --cached new.c; git -C "$R" add -N new.c
out=$(rec 2>&1); rc=$?
want "record: an intent-to-add (add -N) new build input -- declined, named" "$out rc=$rc" \
    "image-manifest: not recorded -- new.c is a build input git does not track rc=0"
git -C "$R" rm -q --cached new.c
rm -f "$R/new.c"
printf 'rule cp\n  command = cp $in $out\nbuild b/y.efi: cp %s/f.txt\nbuild all: phony b/y.efi\n' "$R" > "$T/build.ninja"

mkdir -p "$T/.image-manifests"
printf 'not a manifest\n' > "$T/.image-manifests/$clean.txt"
out=$(rec 2>&1); rc=$?
want "record: an unreadable earlier manifest of the content is replaced, said" "$out rc=$rc" \
    "image-manifest: WARNING: $clean: the earlier manifest was unreadable ($T/.image-manifests/$clean.txt:1: not a manifest line: 'not a manifest'); replaced
image-manifest: recorded $clean (1 images) rc=0"

# A submodule's work tree is in no key (only its commit is): one with
# uncommitted changes would be filed under content that is not what was built.
SR="$TMP/subsrc"; git init -q "$SR"; printf 'v1\n' > "$SR/x.c"
git -C "$SR" add x.c && git -C "$SR" -c user.email=t@t -c user.name=t commit -q -m s
git -C "$R" -c protocol.file.allow=always submodule add -q "$SR" sub > /dev/null 2>&1
git -C "$R" -c user.email=t@t -c user.name=t commit -q -m sub
printf 'v2\n' > "$R/sub/x.c"
out=$(rec 2>&1); rc=$?
want "record: a submodule with uncommitted changes -- declined, named" "$out rc=$rc" \
    "image-manifest: not recorded -- submodule sub has uncommitted changes; the bytes are not any recorded content rc=0"
git -C "$R/sub" checkout -q x.c
# An edit INSIDE the submodule reverted mid-build leaves it clean by the end,
# but the build compiled the edit: the written-during-the-build scan must
# look inside submodules too.
since=$(date +%s.%N); sleep 0.05; touch "$R/sub/x.c"
out=$(python3 "$IM" record --tree "$T" --repo "$R" --content "$(python3 "$IM" tree-id --repo "$R")" \
      --since "$since" 2>&1); rc=$?
want "record: a file INSIDE a submodule written during the build -- declined" "$out rc=$rc" \
    "image-manifest: not recorded -- sub/x.c was written during the build; the bytes may not be $(python3 "$IM" tree-id --repo "$R")'s rc=0"
# A rename's original path is a separate status record: one named like a
# status line must not be parsed as one (it crashed record).
odd='1 .M S.M. 0 0 0 0 0 z'   # a well-formed dirty-submodule line: only the skip saves it
printf 'o\n' > "$R/$odd"; git -C "$R" add "$odd"
git -C "$R" -c user.email=t@t -c user.name=t commit -q -m odd
git -C "$R" mv "$odd" renamed.txt
out=$(rec 2>&1); rc=$?
want "record: a staged rename of a file named like a status record -- read as a path, recorded" \
    "$out rc=$rc" "image-manifest: recorded $(python3 "$IM" tree-id --repo "$R") (1 images) rc=0"
git -C "$R" reset -q --hard

# --- axl-build.sh: which builds record --------------------------------------
# Without the runner's pre-built manifest: under the suite it makes
# axl-build.sh return before it builds -- or records -- anything, and this is
# about what axl-build.sh itself does.
STUB="$TMP/stub-im.sh"
# The stub answers tree-id with a fixed content and logs every record call.
printf '#!/bin/bash\n[[ $1 == tree-id ]] && { echo c0ffee; exit 0; }\necho "$*" >> %q\n' "$TMP/calls" > "$STUB"
chmod +x "$STUB"
: > "$TMP/calls"
env -u AXL_PREBUILT_MANIFEST AXL_IMAGE_MANIFEST="$STUB" \
    "$PROJECT_DIR/scripts/axl-build.sh" ARCH=x64 hello >/dev/null 2>&1
brc=$?
want "axl-build.sh: a partial goal does not record (and the build itself succeeded)" \
    "$(cat "$TMP/calls") rc=$brc" " rc=0"
env -u AXL_PREBUILT_MANIFEST AXL_IMAGE_MANIFEST="$STUB" \
    "$PROJECT_DIR/scripts/axl-build.sh" ARCH=x64 all >/dev/null 2>&1
want "axl-build.sh: a full build (all) records its tree, with the content and start time from BEFORE the build" \
    "$(sed -E 's/--since [0-9.]+/--since T/' "$TMP/calls")" \
    "record --tree $PROJECT_DIR/build/x64-debug --repo $PROJECT_DIR --content c0ffee --since T"
# If the content cannot be taken before the build, nothing is recorded -- a
# record without the content check would be the weaker guard.
STUB2="$TMP/stub-noid.sh"
printf '#!/bin/bash\n[[ $1 == tree-id ]] && exit 1\necho "$*" >> %q\n' "$TMP/calls2" > "$STUB2"; chmod +x "$STUB2"
: > "$TMP/calls2"
out=$(env -u AXL_PREBUILT_MANIFEST AXL_IMAGE_MANIFEST="$STUB2" \
    "$PROJECT_DIR/scripts/axl-build.sh" ARCH=x64 all 2>&1 >/dev/null)
want "axl-build.sh: no content before the build -- no record, and it says so" \
    "$(cat "$TMP/calls2")|$(grep -c 'image manifest was NOT recorded' <<< "$out")" "|1"

test_host_summary "image-manifest"
