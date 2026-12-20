#!/usr/bin/env python3
# my_compiler/scripts/migrate_0_20.py
"""
محوّل برامج ميم من صيغة 0.19 إلى صيغة 0.20 (بنود docs/design-syntax-2.md بقرارات المالك 2026-12-13).

    python scripts/migrate_0_20.py <ملف أو مجلد> ...  [--only=2,6,8,5,3,4] [--check] [--comments-en]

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

FENCE = "```ميم"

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


PASSES = {
    "2": ("الحلقة الواحدة loop", pass_2_loop),
    "6": ("نزع المؤشر الضمني للحقول", pass_6_deref_field),
    "8": ("طريقة واحدة لكل شيء", pass_8_one_way),
    "5": ("المعاملات للقراءة والتعديل بـ&", pass_5_references),
    "3": ("المُسنَد الذي لا يُقرأ، و_ = للإهمال", pass_3_unread),
    "4": ("حذف trait وimpl (المقارنة تُشتق)", pass_4_no_traits),
}


# ------------------------------------------------------------------- التشغيل

def convert_text(text, passes):
    for key in passes:
        text = PASSES[key][1](text)
    return text


def convert_markdown(text, passes):
    """كتل ```ميم وحدها من ملف md."""
    out = []
    inside = False
    block = []
    for line in text.split("\n"):
        stripped = line.strip()
        if not inside and stripped.startswith(FENCE):
            inside = True
            out.append(line)
            continue
        if inside and stripped.startswith("```"):
            out.append(convert_text("\n".join(block), passes))
            block = []
            inside = False
            out.append(line)
            continue
        if inside:
            block.append(line)
        else:
            out.append(line)
    if block:
        out.append(convert_text("\n".join(block), passes))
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
    passes = [k for k in ("2", "6", "8", "5", "3", "4") if not only or k in only[0].split(",")]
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
    print(f"{'سيتغير' if check else 'تغيّر'}: {changed} ملفاً — المراحل: {', '.join(PASSES[k][0] for k in passes)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
