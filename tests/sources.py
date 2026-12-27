# my_compiler/tests/sources.py
"""
نصوص ميم القصيرة المكتوبة داخل اختبارات بايثون: تُلفّ جملُ مستواها الأعلى في  func main():‎
كما توجب 0.20.0 (البند 1)، فيبقى نص الاختبار على موضوعه بلا ترويسة في كل سطر.

القاعدة نفسها — main إلزامية، ولا جملة ولا متغيّر خارج الدوال — تُختبر ببرامج مستقلة:
tests/programs/errors/main_missing.me وtop_level_code.me وmain_signature.me وglobal_removed.me،
وبكل برامج tests/programs/ المكتوبة بالصيغة الجديدة.

اللافّ هو محوّل الترحيل نفسه (scripts/migrate_0_20.py، المرحلة 1): نصٌّ بلا جمل في مستواه الأعلى
(وحدة مكتبة مثلاً) يبقى كما هو، ونصٌّ فيه main أصلاً يبقى كما هو. ثم يلفّ محوّل 0.21 في danger ما فيه مؤشرات أو مخصصات.
"""

import re

from ..scripts.migrate_0_20 import pass_1_main
from ..scripts.migrate_0_21 import convert, wrap_function

# ما قد يلزمه danger منذ 0.21.0 (E0604): لا يُحلَّل النص إلا إن ذكر شيئاً منه
LOW_LEVEL = re.compile(r"\b(new|deref|alloc|alloc_raw|arena|tracker|fixed_buffer|reset|release|raw_slice|slice|chunk|list_of)\("
                       r"|\b(pointer|slice)\[|\b(system|allocator|extern|shared_arena)\b")


def wrap_low_level(source):
    """كل دالة في جسمها شيء من LOW_LEVEL تُلفّ في danger، بلا تحليل (برامج المولّد العشوائي: آلاف منها)."""
    lines = source.split("\n")
    heads = [i for i, line in enumerate(lines) if line.startswith("func ")]
    for head in reversed(heads):
        end = next((i for i in range(head + 1, len(lines)) if lines[i] and not lines[i].startswith((" ", "//"))), len(lines))
        if any(LOW_LEVEL.search(line) for line in lines[head + 1:end]):
            wrap_function(lines, head + 1)
    return "\n".join(lines)


def as_program(source):
    """النص وقد صارت جمل مستواه الأعلى جسماً لـ main (أو كما هو إن لم يكن فيه جمل)."""
    source = pass_1_main(source)
    return convert("program.me", source)[0] if LOW_LEVEL.search(source) else source
