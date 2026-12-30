#!/usr/bin/env bash
# my_compiler/scripts/gate.sh — بوابة الدمج والإصدار. الشرح والخطوات في gate.py بجواره.
#
#   scripts/gate.sh مجلد_السجلات [مجلد_الحزمة] [--fresh]
#
# الخلاصة في مجلد_السجلات/GATE.txt، ورمز الخروج 0 إن نجح كل شيء. ‎--fresh‎ لا تأخذ نتيجة محفوظة: استعملها عند أي شك.
HERE="$(cd "$(dirname "$0")" && pwd)"
exec "${GATE_PYTHON:-$HERE/../../.env/bin/python}" "$HERE/gate.py" "$@"
