# my_compiler/tests/sources.py
"""
نصوص ميم القصيرة المكتوبة داخل اختبارات بايثون: تُلفّ جملُ مستواها الأعلى في  func main() void:‎
كما توجب 0.20.0 (البند 1)، فيبقى نص الاختبار على موضوعه بلا ترويسة في كل سطر.

القاعدة نفسها — main إلزامية، ولا جملة ولا متغيّر خارج الدوال — تُختبر ببرامج مستقلة:
tests/programs/errors/main_missing.me وtop_level_code.me وmain_signature.me وglobal_removed.me،
وبكل برامج tests/programs/ المكتوبة بالصيغة الجديدة.

اللافّ هو محوّل الترحيل نفسه (scripts/migrate_0_20.py، المرحلة 1): نصٌّ بلا جمل في مستواه الأعلى
(وحدة مكتبة مثلاً) يبقى كما هو، ونصٌّ فيه main أصلاً يبقى كما هو.
"""

from ..scripts.migrate_0_20 import pass_1_main


def as_program(source):
    """النص وقد صارت جمل مستواه الأعلى جسماً لـ main (أو كما هو إن لم يكن فيه جمل)."""
    return pass_1_main(source)
