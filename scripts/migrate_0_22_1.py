#!/usr/bin/env python3
# my_compiler/scripts/migrate_0_22_1.py
"""
محوّل برامج ميم من 0.22.0 إلى 0.22.1 (docs/handbook/migration/0.22-to-0.22.1.md).

    python scripts/migrate_0_22_1.py <ملف أو مجلد> ...  [--check]

يعمل على ملفات ‎.me‎ وعلى كتل ```ميم و```meem داخل ملفات ‎.md‎. **يُشغَّل مرة واحدة على كل ملف** (وبعد migrate_0_22.py لبرنامج من 0.21).

  * fs.write وfs.write_line وread_line ورسالة الخطأ بعد with تضع مسافة بين القيم كـprint، فتُعاد كتابة قيمها ليبقى الخرج نفسه حرفاً بحرف:
    fs.write_line(w, "total: ", n) تصير fs.write_line(w, "total:", n)، وfs.write(w, a, ",", b) تصير fs.write(w, str(a) + "," + str(b)).
  * message(err) نصٌّ دائماً: مقارنتها بـnil خطأ ترجمة، ويُطبع موضعها. احذف الفحص، والدالة التي كُتبت حوله إن كانت ترجع error_name(err).

‎--check‎ يطبع ولا يكتب. ورمز الخروج 1 إن بقي ما يحتاج قراراً.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("MEEM_LANG_ROOT") or os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from my_compiler.ast_nodes import ASTNode, DefaultAllocatorNode, ErrorContextNode, FuncCallNode, FuncDefNode   # noqa: E402
from my_compiler.diagnostics import CompilerError                                                              # noqa: E402
from my_compiler.scripts import migrate_0_22 as base                                                           # noqa: E402
from my_compiler.scripts.migrate_0_20 import targets                                                           # noqa: E402

WRITERS = {"write": 1, "write_line": 1, "read_line": 0}       # الاسم -> كم وسيطاً قبل القيم


def value_types(program):
    """{(سطر أول قيمة، عمودها): أنواع القيم} لكل نداء من WRITERS ولكل with، كما عرفها المحلل."""
    found, seen = {}, set()

    def note(values):
        if len(values) > 1:
            types = [getattr(v, "sem_type", None) for v in values]
            key = (values[0].line, values[0].column)
            old = found.setdefault(key, types)
            found[key] = [a if a == b or b is None else b if a is None else "?" for a, b in zip(old, types)]

    def walk(node):
        if isinstance(node, (list, tuple)):
            for x in node:
                walk(x)
            return
        if not isinstance(node, ASTNode) or id(node) in seen:
            return
        seen.add(id(node))
        if isinstance(node, ErrorContextNode):
            note(node.values)
        elif isinstance(node, FuncCallNode) and node.name == "read_line":
            note(node.args)
        elif isinstance(node, FuncCallNode) and node.name == "concat" and node.args and isinstance(node.args[-1], DefaultAllocatorNode):
            note(node.args[:-1][0::2])          # ما بناه المحلل من قيم fs.write، وبين كل اثنتين مسافة
        if isinstance(node, FuncDefNode):
            walk([b for b in getattr(node, "instances", {}).values() if isinstance(b, list)])
        for key, value in vars(node).items():
            if isinstance(value, (ASTNode, list, tuple)) and (not key.startswith("sem_") or key == "sem_expanded"):
                walk(value)
    main = getattr(program, "main", None)
    walk(main.nodes if main is not None else [])
    return found


def values_from(text, toks, k, inside):
    """[(بداية القيمة، نهايتها)] من الرمز k إلى قوس الإغلاق (inside) أو نهاية الجملة، أو None."""
    depth, start, spans = 0, None, []
    while k < len(toks):
        t, at = toks[k]
        if start is None:
            start = at
        symbol = t.type in ("OP", "PUNCT")
        if t.type == "NEWLINE" and depth == 0 or symbol and t.value in (")", "]", "}") and depth == 0:
            spans.append((start, at))
            return spans
        if symbol and t.value in ("(", "[", "{"):
            depth += 1
        elif symbol and t.value in (")", "]", "}"):
            depth -= 1
        elif symbol and t.value == "," and depth == 0:
            spans.append((start, at))
            start = None
        k += 1
    return None if inside or start is None else spans + [(start, len(text))]


def respace(text, types, sure=True):
    """(النص، [أسطر زادت فيها مسافة])."""
    try:
        toks = base.tokens_of(text)
    except CompilerError:
        return text, []
    edits, notes = [], []
    for i, (t, _at) in enumerate(toks):
        if t.type != "IDENT" or i + 1 >= len(toks):
            continue
        called = toks[i + 1][0].value == "("
        dotted = i > 1 and toks[i - 1][0].value == "." and toks[i - 2][0].value == "fs"
        if t.value in ("write", "write_line") and called and dotted or t.value == "read_line" and called and (not i or toks[i - 1][0].value not in (".", "func")):
            spans, skip = values_from(text, toks, i + 2, True), WRITERS[t.value]
        elif t.value == "with" and i and toks[i - 1][0].value != ".":
            spans, skip = values_from(text, toks, i + 1, False), 0
        else:
            continue
        spans = (spans or [])[skip:]
        if len(spans) < 2:
            continue
        sources = [text[a:b].strip() for a, b in spans]
        if any("\n" in s or "//" in s and not base.text_literal(s) for s in sources) or not all(sources):
            notes.append(t.line)
            continue
        first = next(tok for tok, at in toks if at >= spans[0][0])
        known = types.get((first.line, first.column))
        if known is None or len(known) != len(sources):
            known = [None if sure else "unknown"] * len(sources)
        known = [None if base.text_literal(s) else k for s, k in zip(sources, known)]
        new, lossy = base.spaced(list(zip(sources, known)))
        if lossy:
            notes.append(t.line)
        edits.append((spans[0][0], spans[-1][1], ", ".join(new)))
    for a, b, new in sorted(edits, reverse=True):
        tail = text[a:b][len(text[a:b].rstrip()):]
        text = text[:a] + new + tail + text[b:]
    return text, notes


def convert(path, text, broken=False):
    """(النص المحوَّل، ما بقي من أخطاء، أسطر زادت فيها مسافة)."""
    left, program = base.analyzed(path, text)
    new, notes = respace(text, value_types(program), sure=not left)
    return new, [] if broken else left, notes


if __name__ == "__main__":
    sys.exit(base.main(sys.argv[1:], convert, __doc__))
