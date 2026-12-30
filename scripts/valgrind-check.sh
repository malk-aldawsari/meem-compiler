#!/usr/bin/env bash
# my_compiler/scripts/valgrind-check.sh — فحص الذاكرة بـValgrind على برامج مختارة بـmeem build
#
#   scripts/valgrind-check.sh مجلد_السجلات [مسار_حزمة] [جزء/أجزاء]        جزء 0/6: أول كل ستة برامج
#   scripts/valgrind-check.sh --list                                       أسماء البرامج كلها
#
# وفي مجلد السجلات: seen.txt كل ما مرّ عليه، وpassed.txt ما نجح، وfailed.txt ما فشل.
# يبني برامج مختارة ويشغّلها تحت Valgrind؛ يفشل إن وُجد خطأ ذاكرة (وما بقي يفحصه الكاشف في المجموعة).
# البرامج: الملفات المفردة + مجلدات ذاكرة ومؤشرات وميزات وامان + قوائم وقواميس وهياكل.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
PROG="$REPO/tests/programs"

# الملفات المفردة، ثم المجلدات المختارة
programs() {
    local src dir
    for src in "$PROG"/*.me; do [ -f "$src" ] && echo "$src"; done
    for dir in memory pointers features safety types memory3 stdlib; do
        for src in "$PROG/$dir"/*.me; do [ -f "$src" ] && echo "$src"; done
    done
}
if [ "${1:-}" = "--list" ]; then programs | sed "s|^$PROG/||"; exit 0; fi

LOGS="$(mkdir -p "$1" && cd "$1" && pwd)"
PART="${3:-0/1}"
: > "$LOGS/seen.txt"; : > "$LOGS/passed.txt"; : > "$LOGS/failed.txt"
BUNDLE="${2:-$REPO/build/gate/meem-linux-x86_64}"
MEEM="$BUNDLE/meem"
SUMMARY="$LOGS/VALGRIND.txt"
: > "$SUMMARY"
note() { echo "$*" | tee -a "$SUMMARY"; }

note "Valgrind: $(valgrind --version 2>/dev/null || echo 'غير موجود')"
note "الحزمة: $($MEEM --version)"

PASS=0; FAIL=0; SKIP=0; FAIL_NAMES=()

check_one() {   # $1 = مسار المصدر .me
    local src="$1"
    local name dir base ref args_file stdin_arg
    name="$(basename "$src" .me)"
    dir="$(dirname "$src")"
    base="$dir/$name"
    ref="$base.out"
    [ -f "$ref" ] || { SKIP=$((SKIP + 1)); return; }
    args_file="$base.args"
    local extra_args=()
    [ -f "$args_file" ] && mapfile -t extra_args < "$args_file"
    # skip programs that use stdin from a .in file (too complex for valgrind standalone)
    [ -f "$base.in" ] && { SKIP=$((SKIP + 1)); return; }
    # skip programs flagged with args that contain --debug-mem (valgrind interferes)
    printf '%s\n' "${extra_args[@]+"${extra_args[@]}"}" | grep -q "debug-mem" && { SKIP=$((SKIP + 1)); return; }

    local tmp bin
    tmp=$(mktemp -d -t "meem-vg-XXXXXX")
    bin="$tmp/$name"

    # حركياً: Valgrind لا يرى malloc في ملف ساكن، فكان يفوته كل استعمال بعد التحرير (حتى 0.20.3)
    if ! "$MEEM" build "$src" -o "$bin" --dynamic "${extra_args[@]+"${extra_args[@]}"}" >/dev/null 2>&1; then
        # ما لا يُبنى برنامجٌ خطؤه مقصود؛ وغيره مجمّع معطوب، لا برنامج يُتخطّى
        if grep -q -- "--- exit: 2 ---" "$ref" || [ ${#extra_args[@]} -gt 0 ]; then
            SKIP=$((SKIP + 1)); rm -rf "$tmp"; return
        fi
        note "  فشل  $name: لا يُبنى"
        FAIL=$((FAIL + 1)); FAIL_NAMES+=("$name"); echo "$name: لا يُبنى" >> "$LOGS/failed.txt"
        rm -rf "$tmp"; return
    fi
    [ -x "$bin" ] || { SKIP=$((SKIP + 1)); rm -rf "$tmp"; return; }

    # run under valgrind — only check for memory errors (exit 100); output is verified by the main suite
    local vg_rc
    valgrind --leak-check=no --error-exitcode=100 --quiet \
             "$bin" </dev/null >/dev/null 2>/tmp/vg_stderr_$$.txt
    vg_rc=$?
    local vg_err
    vg_err=$(cat /tmp/vg_stderr_$$.txt)
    rm -f /tmp/vg_stderr_$$.txt

    if [ $vg_rc -eq 100 ]; then
        note "  فشل  $name: أخطاء Valgrind"
        note "$(echo "$vg_err" | head -10 | sed 's/^/    /')"
        FAIL=$((FAIL + 1)); FAIL_NAMES+=("$name"); echo "$name" >> "$LOGS/failed.txt"
    else
        PASS=$((PASS + 1)); echo "$name" >> "$LOGS/passed.txt"
    fi
    rm -rf "$tmp"
}

index=0
while IFS= read -r src <&3; do
    if [ $((index % ${PART#*/})) -eq "${PART%/*}" ]; then
        echo "${src#"$PROG"/}" >> "$LOGS/seen.txt"
        check_one "$src"
    fi
    index=$((index + 1))
done 3< <(programs)

note ""
note "نجح: $PASS  فشل: $FAIL  تخطى: $SKIP"
[ ${#FAIL_NAMES[@]} -eq 0 ] && note "كل الفحوص نجحت." || note "الفاشلة: ${FAIL_NAMES[*]}"
[ $FAIL -eq 0 ]
