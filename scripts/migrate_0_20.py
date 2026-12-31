#!/usr/bin/env python3
# my_compiler/scripts/migrate_0_20.py
"""
محوّل برامج ميم من صيغة 0.19 إلى صيغة 0.20 (بنود docs/design-syntax-2.md بقرارات المالك 2026-12-13).

    python scripts/migrate_0_20.py <ملف أو مجلد> ...  [--only=2,6,8,5,3,4,1,void] [--check] [--comments-en]

يعمل على ملفات ‎.me‎ وعلى كتل ```ميم داخل ملفات ‎.md‎ (ولا يمسّ النثر حولها).
كل بند مرحلةٌ مستقلة (pass) تُطبَّق على نص الملف سطراً سطراً أو بالرموز:

  2) الحلقة الواحدة:  for س in ص: → loop س in ص:   و while شرط: → loop شرط:   و while true: → loop:
  6) نزع المؤشر الضمني للحقول:  deref(p).f → p.f  (قراءةً وكتابةً و+=)
  8) طريقة واحدة:  has(...) → contains(...)   و substr(س, أ, ب) → sub(س, أ, ب)
  5) المعاملات للقراءة: & في التواقيع وعند النداء (يحتاج تحليلاً دلالياً: يُبلَّغ ولا يُحوَّل آلياً)
  3) الإسناد غير المقروء:  س = نداء(...) ولا تُذكر س بعدها → _ = نداء(...) (والباقي يُبلَّغ)
  4) حذف السمات:  struct P impl Equatable: → struct P:   و func f[T impl Hashable](..) → func f[T](..)
     وكتلة trait تُحذف كاملةً (المقارنة تُشتق حقلاً حقلاً)
  1) main إلزامية: يلفّ شيفرة المستوى الأعلى في func main() (مع const والتعريفات في الخارج)
  void) void حُذفت (0.20.2):  func f() void: → func f():   وكذلك extern، ونوع الدالة func(i64) void → func(i64)

‎--check‎ يطبع ما سيتغير ولا يكتب. و‎--comments-en‎ يطبع التعليقات غير الإنجليزية ليُترجمها من يراجع
(الترجمة لا تؤتمَن على آلة: الأمثلة تُترجم تعليقاتها يداً).

المحوّل لا يدخل النصوص بين علامات التنصيص: كل مرحلة تعمل على الرموز (lexer) أو على بداية الجملة وحدها.
"""

import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("MEEM_LANG_ROOT") or os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

FENCES = ("```ميم", "```meem")

# ------------------------------------------------------------------ أدوات نصية

def split_code_and_string(line):
    """يقسم السطر إلى مقاطع (نص_برمجي, هل_هو_شيفرة) فلا تُمسّ النصوص بين علامات التنصيص ولا التعليق."""
    parts = []
    buf = ""
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch in ('"', "'"):
            parts.append((buf, True))
            buf = ch
            i += 1
            while i < n:
                if line[i] == "\\" and i + 1 < n:
                    buf += line[i:i + 2]
                    i += 2
                    continue
                buf += line[i]
                if line[i] == ch:
                    i += 1
                    break
                i += 1
            parts.append((buf, False))
            buf = ""
            continue
        if ch == "/" and i + 1 < n and line[i + 1] == "/":
            parts.append((buf, True))
            parts.append((line[i:], False))
            return parts
        buf += ch
        i += 1
    parts.append((buf, True))
    return parts


def on_code(line, fn):
    """يطبّق fn على مقاطع الشيفرة من السطر وحدها (لا النصوص ولا التعليقات)."""
    return "".join(fn(text) if is_code else text for text, is_code in split_code_and_string(line))


def head_indent(line):
    return line[:len(line) - len(line.lstrip())]


# ------------------------------------------------------- البند 2: الحلقة الواحدة

RE_FOR = re.compile(r"^(\s*)for(\s+)")
RE_WHILE_TRUE = re.compile(r"^(\s*)while\s+true\s*:\s*$")
RE_WHILE = re.compile(r"^(\s*)while(\s+)")


def pass_2_loop(text):
    """for و while → loop، و while true: → loop: (البند 2)."""
    out = []
    for line in text.split("\n"):
        chunks = split_code_and_string(line)
        code = chunks[0][0]                             # أول مقطع شيفرة: فيه رأس الجملة
        rest = "".join(t for t, is_code in chunks if is_code)   # الشيفرة كلها: فيها ':' التي تُنهي الرأس
        if RE_WHILE_TRUE.match(code) and code.rstrip().endswith(":"):
            out.append(RE_WHILE_TRUE.sub(r"\1loop:", line))
            continue
        if RE_FOR.match(code) and ":" in rest:
            out.append(RE_FOR.sub(r"\1loop\2", line, count=1))
            continue
        if RE_WHILE.match(code) and ":" in rest:
            out.append(RE_WHILE.sub(r"\1loop\2", line, count=1))
            continue
        out.append(line)
    return "\n".join(out)


# -------------------------------------------- البند 6: نزع المؤشر الضمني للحقول

RE_DEREF_FIELD = re.compile(r"\bderef\(([A-Za-z_][A-Za-z_0-9]*)\)\.")


def pass_6_deref_field(text):
    """deref(p).field → p.field (البند 6: النزع الضمني للحقول وحدها)."""
    return "\n".join(
        on_code(line, lambda code: RE_DEREF_FIELD.sub(r"\1.", code))
        for line in text.split("\n")
    )


# ------------------------------------------------ البند 8: طريقة واحدة لكل شيء

RE_HAS = re.compile(r"\bhas\s*\(")
RE_SUBSTR = re.compile(r"\bsubstr\s*\(")
RE_ALLOC_VAR = re.compile(r"^\s*([A-Za-z_][A-Za-z_0-9]*)\s*=\s*(arena|tracker|fixed_buffer)\s*\(")
RE_ALLOC_PARAM = re.compile(r"([A-Za-z_][A-Za-z_0-9]*)\s+allocator\b")


def allocator_names(text):
    """أسماء المخصصات في الملف: الثوابت، وما أُسند من arena/tracker/fixed_buffer، ومعاملات نوعها allocator."""
    names = {"system", "default"}
    for line in text.split("\n"):
        m = RE_ALLOC_VAR.match(line)
        if m:
            names.add(m.group(1))
        for m in RE_ALLOC_PARAM.finditer(line):
            names.add(m.group(1))
    return names


def split_args(text, start):
    """وسائط نداء يبدأ قوسه عند start: قائمة النصوص، وموضع ما بعد القوس الخاتم (أو None)."""
    depth = 0
    args = []
    piece = ""
    i = start
    quote = None
    while i < len(text):
        ch = text[i]
        if quote:
            piece += ch
            if ch == "\\" and i + 1 < len(text):
                piece += text[i + 1]
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            quote = ch
            piece += ch
            i += 1
            continue
        if ch in "([{":
            depth += 1
            if depth == 1 and i == start:
                i += 1
                continue
            piece += ch
            i += 1
            continue
        if ch in ")]}":
            depth -= 1
            if depth == 0:
                args.append(piece)
                return [a.strip() for a in args], i + 1
            piece += ch
            i += 1
            continue
        if ch == "," and depth == 1:
            args.append(piece)
            piece = ""
            i += 1
            continue
        piece += ch
        i += 1
    return None, None


def code_and_comment(line):
    """يفصل التعليق (// خارج النصوص) عن الشيفرة، وهي تبقى بنصوصها كما هي."""
    quote = None
    i = 0
    while i < len(line):
        ch = line[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in ('"', "'"):
            quote = ch
        elif ch == "/" and i + 1 < len(line) and line[i + 1] == "/":
            return line[:i], line[i:]
        i += 1
    return line, ""


def in_string(code, position):
    """أموضعٌ داخل نص بين علامتي تنصيص؟"""
    quote = None
    i = 0
    while i < position and i < len(code):
        ch = code[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in ('"', "'"):
            quote = ch
        i += 1
    return quote is not None


def pass_8_one_way(text):
    """has → contains، و substr(...) → copy(sub(...)) (البند 8: طريقة واحدة لكل شيء)."""
    allocators = allocator_names(text)

    def fix_substr(code):
        out = ""
        i = 0
        while True:
            m = RE_SUBSTR.search(code, i)
            if not m:
                out += code[i:]
                return out
            if in_string(code, m.start()):
                out += code[i:m.end()]
                i = m.end()
                continue
            out += code[i:m.start()]
            args, after = split_args(code, m.end() - 1)
            if args is None:
                out += code[m.start():]
                return out
            if len(args) >= 3 and args[-1] in allocators:
                inner, alloc = args[:-1], args[-1]
                out += f"copy(sub({', '.join(inner)}), {alloc})"
            else:
                out += f"copy(sub({', '.join(args)}))"
            i = after

    def fix_has(code):
        out = ""
        i = 0
        while True:
            m = RE_HAS.search(code, i)
            if not m:
                return out + code[i:]
            if in_string(code, m.start()):
                out += code[i:m.end()]
            else:
                out += code[i:m.start()] + "contains("
            i = m.end()

    def fix_line(line):
        code, comment = code_and_comment(line)
        return fix_has(fix_substr(code)) + comment

    return "\n".join(fix_line(line) for line in text.split("\n"))


# ------------------------------------------------------------------- البند 5

# دوال «مجموعات» التي صار معاملها الأول مرجعاً في 0.20.0 (قرار المالك 7)
COLLECTIONS_REF = ("push_back", "push", "pop_front", "pop", "set_add", "set_remove",
                   "free_stack", "free_queue", "free_set")
RE_COLLECTIONS = re.compile(r"\bcollections\.(" + "|".join(COLLECTIONS_REF) + r")\(")


def pass_5_references(text):
    """
    البند 5: نداءات المكتبة التي صار معاملها مرجعاً تأخذ «&» عند النداء:
    collections.push(s, 1) → collections.push(&s, 1)، ومن كان وسيطه مؤشراً يصير &deref(p).

    وما سوى ذلك (معاملات برنامجك أنت) لا يُخمَّن: المجمّع يقول موضعه بالضبط في E0565
    ويكتب البديلين (المرجع أو النسخة المحلية)، فيُصحَّح واحداً واحداً.
    """
    def fix_line(line):
        code, comment = code_and_comment(line)
        out, i = "", 0
        while True:
            m = RE_COLLECTIONS.search(code, i)
            if not m:
                out += code[i:]
                break
            if in_string(code, m.start()):
                out += code[i:m.end()]
                i = m.end()
                continue
            args, after = split_args(code, m.end() - 1)
            if args is None or not args or args[0].startswith("&"):
                out += code[i:m.end()]
                i = m.end()
                continue
            first = args[0]
            if first.startswith("deref(") or first.startswith("*"):
                first = "&" + first
            else:
                first = "&" + first
            out += code[i:m.start()] + f"collections.{m.group(1)}(" + ", ".join([first] + args[1:]) + ")"
            i = after
        return out + comment

    return "\n".join(fix_line(line) for line in text.split("\n"))


# ------------------------------------------------- البند 3: المُسنَد الذي لا يُقرأ

RE_PLAIN_ASSIGN = re.compile(r"^(\s*)([A-Za-z_\u0620-\u064a][\w\u0620-\u064a]*)\s*=\s*(\S.*)$")


def pass_3_unread(text):
    """
    البند 3: «س = نداء(...)» حيث «س» لا يُذكر في الملف إلا في سطر إسنادها → «_ = نداء(...)»،
    وهو الإهمال الصريح الذي صار لأي قيمة في 0.20.

    ولا يُحوَّل ما ذُكر اسمه مرة أخرى (قد يُقرأ في فرع)، ولا المُسنَد بنوع مكتوب (س عدد = ...)،
    ولا ما ليس نداءً (قيمة ثابتة: حذف السطر قرار صاحبه لا قرار آلة). والمجمّع يقول موضع
    الباقي بالضبط في E0577 مع اقتراح الاسم القريب.
    """
    lines = text.split("\n")
    # عدّ ذكر كل اسم في الشيفرة وحدها (لا في النصوص ولا التعليقات)
    counts = {}
    for line in lines:
        code, _comment = code_and_comment(line)
        for m in re.finditer(r"[A-Za-z_\u0620-\u064a][\w\u0620-\u064a]*", code):
            if not in_string(code, m.start()):
                counts[m.group(0)] = counts.get(m.group(0), 0) + 1
    out = []
    for line in lines:
        code, comment = code_and_comment(line)
        m = RE_PLAIN_ASSIGN.match(code)
        if m and counts.get(m.group(2), 0) == 1 and "(" in m.group(3) and not m.group(3).startswith("="):
            out.append(f"{m.group(1)}_ = {m.group(3)}{comment}")
        else:
            out.append(line)
    return "\n".join(out)


RE_IMPL_AFTER_NAME = re.compile(r"\bimpl\s+[A-Za-z_][\w]*(\s+and\s+[A-Za-z_][\w]*)*")
RE_TRAIT_HEAD = re.compile(r"^\s*trait\s+[A-Za-z_][\w]*\s*(\[[^\]]*\])?\s*(impl\b[^:]*)?:\s*$")


def pass_4_no_traits(text):
    """
    البند 4: تُحذف `trait` و`impl`.

      - `struct Point impl Equatable and Hashable:` → `struct Point:`  (و`==` و`<` تُشتقان تلقائياً)
      - `func f[T impl Hashable](...)`             → `func f[T](...)`   (المعمَّمة بلا قيد)
      - `enum Shape impl Equatable:`               → `enum Shape:`
      - كتلة `trait X[T]:` وتواقيعها تُحذف كاملةً، ويبقى ما كُتب من دوالّها في البرنامج كدوال عادية.

    وجملة `Name impl Trait` وحدها في سطر (إعلان تحقيق مستقل) تُحذف كذلك.
    """
    lines = text.split("\n")
    out, i = [], 0
    while i < len(lines):
        line = lines[i]
        # كتلة trait كاملة: رأسها وكل ما أزيح تحته
        if RE_TRAIT_HEAD.match(line):
            indent = len(head_indent(line))
            i += 1
            while i < len(lines):
                nxt = lines[i]
                if nxt.strip() and len(head_indent(nxt)) <= indent:
                    break
                i += 1
            continue
        code, comment = (line, "")
        parts = split_code_and_string(line)
        has_impl = any(is_code and RE_IMPL_AFTER_NAME.search(text_part) for text_part, is_code in parts)
        if has_impl:
            # جملة إعلان التحقيق وحدها: «Name impl Trait» في سطر
            if re.match(r"^\s*[A-Za-z_][\w]*\s+impl\s+[A-Za-z_][\w]*(\s+and\s+[A-Za-z_][\w]*)*\s*$", line):
                i += 1
                continue
            line = on_code(line, lambda c: RE_IMPL_AFTER_NAME.sub("", c))
            # «struct Point :» و«func f[T ](...)» بعد الحذف: تُنظَّف المسافة الزائدة
            line = re.sub(r"\s+:", ":", line)
            line = re.sub(r"\s+\]", "]", line)
            line = re.sub(r"\s+,", ",", line)
            line = line.rstrip() if not line.strip().startswith("//") else line
        out.append(line)
        i += 1
    return "\n".join(out)


# ------------------------------------------------- البند 1: main إلزامية

# كلمات تبدأ بها تعريفاتُ المستوى الأعلى (وما سواها جملةٌ تُنفَّذ، فتنتقل إلى main)
DECL_WORDS = ("import", "const", "struct", "cstruct", "enum", "errors", "extern", "func", "no_default")
# سوابق لا تكون تعريفاً إلا بكلمة تعريف بعدها («danger:» كتلة خطرة تُنفَّذ، و«private += 1» متغيّر اسمه private)
MODIFIER_WORDS = ("private", "pub", "danger", "packed")

# مدمجات تعدّل وسيطها الأول في مكانه (semantic_analyzer.IN_PLACE_BUILTINS): اسمٌ تمرّ به لا يصير ثابتاً
IN_PLACE_BUILTINS = ("append", "insert", "sort", "sort_by", "reverse", "remove", "free")

RE_TOP_ASSIGN = re.compile(r"^([A-Za-z_]\w*)(\s+[A-Za-z_][\w\[\]\?,\. ]*?)?\s*=\s*[^=]")
RE_FUNC_HEAD = re.compile(r"^\s*(private\s+|pub\s+|danger\s+)*func\s+([A-Za-z_]\w*)")


def bracket_delta(code):
    """فرق الأقواس في مقاطع الشيفرة من سطر (النصوص والتعليقات لا تُحسب)."""
    depth = 0
    for chunk, is_code in split_code_and_string(code):
        if not is_code:
            continue
        chunk = chunk.split("//")[0]
        depth += chunk.count("(") + chunk.count("[") + chunk.count("{")
        depth -= chunk.count(")") + chunk.count("]") + chunk.count("}")
    return depth


def top_level_units(lines):
    """
    يقسم أسطر الملف إلى وحدات المستوى الأعلى: (النوع، الأسطر).
    النوع: "trivia" (فراغ أو تعليق أو #!)، و"decl" (تعريف)، و"stmt" (جملة تُنفَّذ).
    الوحدة تضم أسطر الاستمرار (أقواس مفتوحة) وكتلتها المزاحة.
    """
    units = []
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("//") or stripped.startswith("#!") or stripped.startswith("/*"):
            units.append(("trivia", [line]))
            i += 1
            continue
        if line[:1] in (" ", "\t"):        # سطر مزاح لا يتبع رأساً (نادر): يُترك كما هو
            units.append(("trivia", [line]))
            i += 1
            continue
        block = [line]
        depth = bracket_delta(line)
        i += 1
        while depth > 0 and i < len(lines):          # أسطر الاستمرار داخل الأقواس
            block.append(lines[i])
            depth += bracket_delta(lines[i])
            i += 1
        head = code_and_comment(block[-1])[0].rstrip()    # آخر سطر الاستمرار هو الذي ينتهي بـ«:»
        if head.endswith(":"):                        # رأس كتلة: كل ما أزيح تحته منها
            while i < len(lines):
                nxt = lines[i]
                if not nxt.strip():
                    following = next((l for l in lines[i + 1:] if l.strip()), "")
                    if following[:1] not in (" ", "\t"):
                        break
                    block.append(nxt)
                    i += 1
                    continue
                if nxt[:1] not in (" ", "\t"):
                    break
                block.append(nxt)
                depth = bracket_delta(nxt)
                i += 1
                while depth > 0 and i < len(lines):
                    block.append(lines[i])
                    depth += bracket_delta(lines[i])
                    i += 1
        kind = "stmt"
        word = re.match(r"[A-Za-z_]\w*", stripped)
        if word:
            first = word.group(0)
            after = re.match(r"[A-Za-z_]\w*", stripped[len(first):].lstrip())
            second = after.group(0) if after else ""
            rest = stripped[len(first):].lstrip()
            # كلمة سياقية اسماً لمتغيّر (cstruct = 5، enum = 0): جملةٌ لا تعريف
            if first in DECL_WORDS and not re.match(r"[=+\-*/%(\[.,)]", rest):
                kind = "decl"
            elif first in MODIFIER_WORDS and second in DECL_WORDS:
                kind = "decl"      # private func / danger func / packed cstruct (و«danger:» كتلةٌ تُنفَّذ)
        units.append((kind, block))
    return units


def function_bodies(units, name=None):
    """أسطر أجسام الدوال (لمعرفة ما تقرؤه من أسماء المستوى الأعلى). name: تُستثنى دالة معاملها بهذا الاسم،
    فذكرُه فيها قراءةُ معاملها لا قراءة الاسم الذي في المستوى الأعلى."""
    body = []
    for kind, block in units:
        if kind == "decl" and RE_FUNC_HEAD.match(block[0]):
            header = []
            for line in block:                      # الترويسة قد تمتد أسطراً حتى «:»
                header.append(code_and_comment(line)[0])
                if header[-1].rstrip().endswith(":"):
                    break
            head = " ".join(header)
            params = head.split("(", 1)[1].rsplit(")", 1)[0] if "(" in head else ""
            if name is not None and re.search(r"(?:^|,)\s*" + re.escape(name) + r"\s", params + " "):
                continue
            body.extend(block[1:])
    return body


def mentions_name(lines, name):
    pattern = re.compile(r"(?<![\w.])" + re.escape(name) + r"(?![\w])")
    for line in lines:
        for chunk, is_code in split_code_and_string(line):
            if is_code and pattern.search(chunk.split("//")[0]):
                return True
    return False


def written_names(lines):
    """أسماء يُكتب فيها في هذه الأسطر: إسناد، أو عنصر/حقل، أو مدمجة تعدّل، أو &اسم."""
    names = set()
    for line in lines:
        code = on_code(line, lambda c: c).split("//")[0]
        for match in re.finditer(r"(?<![\w.])([A-Za-z_]\w*)\s*(?:\[[^\]]*\]|\.[\w.\[\]]*)?\s*(?:\+|-|\*|/|%|\|\||&&)?=(?!=)", code):
            names.add(match.group(1))
        for builtin in IN_PLACE_BUILTINS:
            for match in re.finditer(r"(?<![\w.])" + builtin + r"\s*\(\s*&?\s*([A-Za-z_]\w*)", code):
                names.add(match.group(1))
        for match in re.finditer(r"&\s*([A-Za-z_]\w*)", code):
            names.add(match.group(1))
    return names


REPORT = []          # ملفات تحتاج نقلاً يدوياً (يطبعها main بعد التحويل)
CURRENT = [""]       # اسم الملف الجاري (للتقرير)


def pass_1_main(text):
    """
    البند 1: شيفرة المستوى الأعلى تنتقل إلى  func main():‎، والتعريفات تبقى خارجها.

    ومتغيّر من المستوى الأعلى تقرؤه دالةٌ في الملف يصير  const  إن لم يُكتب فيه قط (لا إسناداً ولا
    عنصراً ولا مدمجةً تعدّل ولا ‎&‎)؛ وإن كُتب فيه فلا تحويل آلي: يُسجَّل ليُنقل يداً (معاملاً أو بـ‎&‎).
    """
    if not text.strip():
        return text
    lines = text.split("\n")
    units = top_level_units(lines)
    statements = [i for i, (kind, _) in enumerate(units) if kind == "stmt"]
    if not statements:
        return text                     # ملف تعريفات (وحدة مكتبة) أو ملف محوَّل أصلاً
    for kind, block in units:
        if kind == "decl":
            match = RE_FUNC_HEAD.match(block[0])
            if match and match.group(2) == "main":
                REPORT.append(f"{CURRENT[0]}: فيه func main وجملٌ خارجها — يُنقل يداً")
                return text

    bodies = function_bodies(units)
    statement_lines = {i: [l for l in units[i][1]] for i in statements}

    # اسمٌ يسنده المستوى الأعلى في جملة واحدة بسيطة (لا كتلة)، وتقرؤه دالةٌ في الملف
    first_assignment, repeated = {}, set()
    for i in statements:
        match = RE_TOP_ASSIGN.match(units[i][1][0])
        if not match:
            continue
        name = match.group(1)
        if name in first_assignment:
            repeated.add(name)
            continue
        first_assignment[name] = i

    promoted, manual = {}, []
    local_names = set(first_assignment) | written_names(
        [l for j in statements for l in statement_lines[j]])
    for name, i in first_assignment.items():
        if not mentions_name(function_bodies(units, name), name):
            continue                    # لا تقرؤه دالة: ينتقل إلى main كأي جملة
        others = [l for j in statements if j != i for l in statement_lines[j]]
        if name in repeated or name in written_names(bodies) or name in written_names(others):
            manual.append(name)
            continue
        # قيمته لا تصلح ثابتاً إن ذكرت اسماً من جمل المستوى الأعلى (سيصير محلياً في main)
        value = code_and_comment(statement_lines[i][0])[0].split("=", 1)[1]
        mentioned = set(re.findall(r"(?<![\w.])([A-Za-z_]\w*)", value))
        if mentioned & (local_names - {name}):
            continue
        promoted[i] = name
    if manual:
        REPORT.append(f"{CURRENT[0]}: أسماء تقرؤها الدوالّ ويُكتب فيها: {', '.join(sorted(manual))} — تُنقل يداً")

    head, body, trivia = [], [], []
    for index, (kind, block) in enumerate(units):
        if kind == "trivia":
            trivia.append(block[0])
            continue
        if kind == "decl" or index in promoted:
            head.extend(trivia)
            trivia = []
            head.extend(["const " + block[0].lstrip()] + block[1:] if index in promoted else block)
            continue
        # جملة: التعليق الملاصق فوقها ينتقل معها
        attached = []
        while trivia and trivia[-1].strip().startswith("//"):
            attached.insert(0, trivia.pop())
        head.extend(trivia)
        trivia = []
        for line in attached + block:
            body.append(("    " + line) if line.strip() else line)
    head.extend(trivia)

    while head and not head[-1].strip():
        head.pop()
    while body and not body[-1].strip():
        body.pop()
    while head and not head[0].strip():
        head.pop(0)
    if not any(line.strip() for line in body):
        # كل جمل المستوى الأعلى صارت ثوابت: لا حاجة إلى main (ملف تعريفات، ووحدة مكتبة غالباً)
        return "\n".join(head) + ("\n" if text.endswith("\n") else "")
    squeezed = []            # الفراغ الذي خلّفه نقل الجمل لا يتضاعف
    for line in head:
        if not line.strip() and squeezed and not squeezed[-1].strip():
            continue
        squeezed.append(line)
    # «return err» في المستوى الأعلى كانت تُنهي البرنامج بخطأ لم يُعالَج: main ترجع error? لتبقى كذلك
    returns_error = any(re.match(r"\s+(return\s+[^\s]|([\w, ]+=\s*)?try\s)", code_and_comment(line)[0]) for line in body)
    header = "func main() error?:" if returns_error else "func main():"
    result = "\n".join(squeezed + ([""] if squeezed else []) + [header] + body)
    return result + "\n" if text.endswith("\n") else result


RE_SIGNATURE = re.compile(r'^[ \t]*(?:(?:private|pub|danger)[ \t]+)*(?:extern[ \t]+(?:"[^"\n]*"[ \t]+)?)?func[ \t]+[^\s(\[]+[ \t]*(?=[(\[])',
                          re.M)
RE_FUNCTION_TYPE = re.compile(r'(?<![\w.])func[ \t]*(?=\()')
RE_VOID = re.compile(r'[ \t]+void\b')


def closing_bracket(text, start):
    """موضع ما بعد القوس الذي يغلق المفتوح عند start، متخطياً النصوص والتعليقات؛ أو None."""
    depth, i = 0, start
    while i < len(text):
        ch = text[i]
        if ch in "\"'":
            i += 1
            while i < len(text) and text[i] not in (ch, "\n"):
                i += 2 if text[i] == "\\" else 1
        elif text.startswith("//", i):
            end = text.find("\n", i)
            i = len(text) if end < 0 else end
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return None


def code_positions(text):
    """bytearray: 1 لكل حرف من الشيفرة، و0 لما في نص أو تعليق."""
    mask = bytearray(b"\x01") * len(text)
    i = 0
    while i < len(text):
        start = i
        if text[i] in "\"'":
            quote = text[i]
            i += 1
            while i < len(text) and text[i] not in (quote, "\n"):
                i += 2 if text[i] == "\\" else 1
            i += 1
        elif text.startswith("//", i):
            end = text.find("\n", i)
            i = len(text) if end < 0 else end
        elif text.startswith("/*", i):
            end = text.find("*/", i)
            i = len(text) if end < 0 else end + 2
        else:
            i += 1
            continue
        stop = min(i, len(text))
        mask[start:stop] = bytes(stop - start)
    return mask


def pass_void(text):
    """0.20.2: «void» تُحذف بعد قوس المعاملات: من توقيع كل دالة وextern، ومن نوع الدالة func(...) حيث كُتب."""
    mask = code_positions(text)
    cuts = set()
    for match in RE_SIGNATURE.finditer(text):
        end = closing_bracket(text, match.end())
        if end is not None and text[match.end()] == "[":             # معاملات النوع ثم المعاملات
            end = closing_bracket(text, end) if text[end:end + 1] == "(" else None
        void = RE_VOID.match(text, end) if end is not None else None
        if void is not None and mask[text.index("func", match.start())]:
            cuts.add(void.span())
    for match in RE_FUNCTION_TYPE.finditer(text):
        if not mask[match.start()]:
            continue
        end = closing_bracket(text, match.end())
        void = RE_VOID.match(text, end) if end is not None else None
        if void is not None:
            cuts.add(void.span())
    for start, end in sorted(cuts, reverse=True):
        text = text[:start] + text[end:]
    return text


PASSES = {
    "2": ("الحلقة الواحدة loop", pass_2_loop),
    "6": ("نزع المؤشر الضمني للحقول", pass_6_deref_field),
    "8": ("طريقة واحدة لكل شيء", pass_8_one_way),
    "5": ("المعاملات للقراءة والتعديل بـ&", pass_5_references),
    "3": ("المُسنَد الذي لا يُقرأ، و_ = للإهمال", pass_3_unread),
    "4": ("حذف trait وimpl (المقارنة تُشتق)", pass_4_no_traits),
    "1": ("main إلزامية (لا جمل خارج الدوال)", pass_1_main),
    "void": ("حذف void من التواقيع وأنواع الدوال", pass_void),
}


# ------------------------------------------------------------------- التشغيل

def convert_text(text, passes):
    for key in passes:
        text = PASSES[key][1](text)
    return text


def runs_as_a_program(lines, closing):
    """هل الكتلة المنتهية عند هذا السطر يتبعها ```الناتج أو ```خطأ؟ (كتلة تُشغَّل: برنامج كامل)."""
    for line in lines[closing + 1:]:
        if not line.strip():
            continue
        return line.strip().startswith(("```الناتج", "```خطأ", "```output", "```error"))
    return False


def convert_markdown(text, passes):
    """
    كتل ```ميم وحدها من ملف md. وكتلة تتبعها ```الناتج برنامجٌ كامل (تُشغَّل في الاختبارات)،
    فتأخذ البند 1 (main) كذلك؛ وما عداها مقتطَفٌ يشرح صيغة، فيبقى بلا main.
    """
    lines = text.split("\n")
    fragment_passes = [k for k in passes if k != "1"]
    out = []
    inside = False
    block = []
    for number, line in enumerate(lines):
        stripped = line.strip()
        if not inside and stripped.startswith(FENCES):
            inside = True
            out.append(line)
            continue
        if inside and stripped.startswith("```"):
            keys = passes if runs_as_a_program(lines, number) else fragment_passes
            out.append(convert_text("\n".join(block), keys))
            block = []
            inside = False
            out.append(line)
            continue
        if inside:
            block.append(line)
        else:
            out.append(line)
    if block:
        out.append(convert_text("\n".join(block), fragment_passes))
    return "\n".join(out)


def targets(paths):
    for path in paths:
        if os.path.isfile(path):
            yield path
            continue
        for folder, dirs, files in os.walk(path):
            dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", "build", ".env")]
            for name in sorted(files):
                if name.endswith(".me") or name.endswith(".md"):
                    yield os.path.join(folder, name)


ARABIC = re.compile(r"[؀-ۿ]")


def comment_report(path, text):
    """أسطر التعليق غير الإنجليزية (للمراجعة اليدوية، لا للترجمة الآلية)."""
    rows = []
    for number, line in enumerate(text.split("\n"), 1):
        for chunk, is_code in split_code_and_string(line):
            if not is_code and chunk.lstrip().startswith("//") and ARABIC.search(chunk):
                rows.append((number, chunk.strip()))
    return rows


def main(argv):
    paths = [a for a in argv if not a.startswith("--")]
    only = [a.split("=", 1)[1] for a in argv if a.startswith("--only=")]
    check = "--check" in argv
    comments = "--comments-en" in argv
    passes = [k for k in ("2", "6", "8", "5", "3", "4", "1", "void") if not only or k in only[0].split(",")]
    if not paths:
        print(__doc__.strip())
        return 2
    changed = 0
    for path in targets(paths):
        try:
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
        except UnicodeDecodeError:
            continue          # ملف ‎.me‎ غرضه بايتات غير صالحة (اختبار لفظي): يُترك كما هو
        CURRENT[0] = os.path.relpath(path, ROOT)
        new = convert_markdown(text, passes) if path.endswith(".md") else convert_text(text, passes)
        if comments:
            for number, line in comment_report(path, text):
                print(f"{os.path.relpath(path, ROOT)}:{number}: {line}")
        if new != text:
            changed += 1
            if check:
                print(f"يتغير: {os.path.relpath(path, ROOT)}")
            else:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(new)
    for line in REPORT:
        print(f"يدوي: {line}")
    print(f"{'سيتغير' if check else 'تغيّر'}: {changed} ملفاً — المراحل: {', '.join(PASSES[k][0] for k in passes)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
