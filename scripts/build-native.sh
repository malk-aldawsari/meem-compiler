#!/usr/bin/env bash
# my_compiler/scripts/build-native.sh — يبني native/native.o: مخصّص الذاكرة mimalloc (native/alloc.c)، ودوال الذاكرة القصيرة (native/mem.c)
#
#   scripts/build-native.sh            يبنيه ويكتبه وتجزئته في native/
#   scripts/build-native.sh --check    يبنيه من جديد ويقارنه بالمحفوظ (لا يكتب)، ويفحصه بـnative/stress.c
#
# يُربط قبل musl في كل ملف ساكن يبنيه meem build. المصدر أرشيف GitHub بتجزئته، والمترجم gcc من صورة ألباين بتجزئتها، وترويسات musl من الحزمة
# نفسها التي تُربط (fetch-toolchain.sh). والملف الناتج محفوظ في المستودع، فبناء الحزمة لا يحتاج مترجم C، والبوابة والإصدار يربطان البايتات نفسها.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(dirname "$HERE")"
CACHE="$REPO/build/downloads"
ENGINE="${ENGINE:-$(command -v podman || command -v docker)}"
IMAGE="docker.io/library/alpine@sha256:d9e853e87e55526f6b2917df91a2115c36dd7c696a35be12163d44e6e2a4b6bc"      # 3.20
MIMALLOC_VERSION=2.5.6
MIMALLOC_URL="https://github.com/microsoft/mimalloc/archive/refs/tags/v$MIMALLOC_VERSION.tar.gz"
MIMALLOC_SHA256=89694ebd01aaf7a19e10877e28ebb6d9e68463e7661b083c8adad927e3e6a5fe
MUSL_APK="$CACHE/musl-dev-$(sed -n 's/^MUSL_VERSION=//p' "$HERE/fetch-toolchain.sh").apk"
MUSL_SHA256="$(sed -n 's/^MUSL_SHA256=//p' "$HERE/fetch-toolchain.sh")"

mkdir -p "$CACHE"
TAR="$CACHE/mimalloc-$MIMALLOC_VERSION.tar.gz"
[ -f "$TAR" ] || curl -fsSL --retry 3 -o "$TAR" "$MIMALLOC_URL"
echo "$MIMALLOC_SHA256  $TAR" | sha256sum -c --quiet -
echo "$MUSL_SHA256  $MUSL_APK" | sha256sum -c --quiet -

WORK="$(mktemp -d "$CACHE/native-XXXXXX")"
trap 'rm -rf "${WORK:?}"' EXIT
mkdir "$WORK/musl"
tar -xzf "$TAR" -C "$WORK"
tar -xzf "$MUSL_APK" -C "$WORK/musl" 2>/dev/null
cp "$REPO/native/mem.c" "$REPO/native/alloc.c" "$WORK/"
read -r -a LIMITS <<< "$("$HERE/container-limits.sh")"
"$ENGINE" run --rm "${LIMITS[@]}" -v "$WORK:/w" -w /w -e V="$MIMALLOC_VERSION" "$IMAGE" sh -euc '
    apk add -q gcc
    gcc --version | head -n 1 > compiler.txt
    COMMON="-O2 -fno-pic -fno-pie -fno-stack-protector -fno-asynchronous-unwind-tables -ffunction-sections -fdata-sections -ftls-model=local-exec
            -nostdinc -isystem /w/musl/usr/include -isystem $(gcc -print-file-name=include) -DNDEBUG"
    gcc $COMMON -std=gnu11 -fno-builtin-malloc -DMI_LIBC_MUSL=1 -D_GNU_SOURCE -I mimalloc-$V/include -I mimalloc-$V/src -c alloc.c -o mimalloc.o
    gcc $COMMON -std=gnu11 -ffreestanding -fno-tree-loop-distribute-patterns -c mem.c -o mem.o
    ld -r -o native.o mimalloc.o mem.o
    strip --strip-debug --remove-section=.comment native.o
'
NEW="$(sha256sum "$WORK/native.o" | cut -d" " -f1)"
echo "$(cat "$WORK/compiler.txt")  mimalloc $MIMALLOC_VERSION  $NEW  $(stat -c %s "$WORK/native.o") بايت"
if [ "${1:-}" = --check ]; then
    cmp "$WORK/native.o" "$REPO/native/native.o" && echo "يطابق المحفوظ"
    cp "$REPO/native/stress.c" "$WORK/"
    "$ENGINE" run --rm "${LIMITS[@]}" -v "$WORK:/w" -w /w "$IMAGE" sh -euc 'apk add -q gcc musl-dev; gcc -O1 -fno-builtin -static -no-pie stress.c native.o -o stress; ./stress'
    exit
fi
cp "$WORK/native.o" "$REPO/native/native.o"
cp "$WORK/mimalloc-$MIMALLOC_VERSION/LICENSE" "$REPO/native/mimalloc-LICENSE"
echo "$NEW  native.o" > "$REPO/native/native.o.sha256"
