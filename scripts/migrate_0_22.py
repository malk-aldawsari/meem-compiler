#!/usr/bin/env python3
# my_compiler/scripts/migrate_0_22.py
"""
محوّل برامج ميم من 0.21 إلى 0.22 (docs/handbook/migration/0.21-to-0.22.md).

    python scripts/migrate_0_22.py <ملف أو مجلد> ...  [--check]

يعمل على ملفات ‎.me‎ وعلى كتل ```ميم و```meem داخل ملفات ‎.md‎. **يُشغَّل مرة واحدة على كل ملف**: print المحوَّلة لا تُميَّز من غيرها.

  * ‎!x‎ تصير ‎not x‎، والاسم المستورد يُكتب مؤهَّلاً (path.join).
  * قائمة أو قاموس يتغير: بناؤه dynlist(...) أو dynmap(...)، ونوعه حيث كُتب كذلك. ولا يُكتب free: المجمّع يحرّر. وfree
    على نص أو ثابت تُحذف.
  * print(a, " ", b) تصير print(a, b)، وprint("n=", n) تصير print("n=" + str(n)): الخرج نفسه حرفاً بحرف. وما لا يأخذه str (قائمة، هيكل،
    اختياري) يبقى وسيطاً وحده، فتزيد مسافة في الخرج، ويُطبع موضعه.

وما عدا ذلك يُطبع بموضعه: إصلاحه قرار المبرمج. ‎--check‎ يطبع ولا يكتب. ورمز الخروج 1 إن بقي ما يحتاج قراراً.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("MEEM_LANG_ROOT") or os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from my_compiler import lang_types                                          # noqa: E402
from my_compiler.ast_nodes import ASTNode, FuncCallNode, FuncDefNode        # noqa: E402
from my_compiler.diagnostics import CompilationFailed, CompilerError        # noqa: E402
from my_compiler.lexer import tokenize                                      # noqa: E402
from my_compiler.builtin_funcs import BUILTINS                              # noqa: E402
from my_compiler.modules import load_program, stdlib_dir                                # noqa: E402
from my_compiler.scripts.migrate_0_20 import FENCES, targets                # noqa: E402
from my_compiler.semantic_analyzer import SemanticAnalyzer                  # noqa: E402

NAME = r"[^\W\d]\w*"
OVERLAYS = {}       # {مسار ملف مستورد: نصه المحوَّل ولم يُكتب بعد} (meem migrate)
WORDS = ("and", "or", "not", "if", "elif", "loop", "in", "return", "case", "match")
COMPARE = ("==", "!=", "<", ">", "<=", ">=")


def analyzed(path, text):
    """(الأخطاء في الملف نفسه، البرنامج أو None)."""
    program = None
    try:
        program = load_program(path, text, OVERLAYS)
        analyzer = SemanticAnalyzer(text)
        analyzer.library = not re.search(r"^func main\(", text, re.M)
        errors, _warnings = analyzer.analyze_program(program)
    except CompilationFailed as e:
        errors = e.errors
    except CompilerError as e:
        errors = [e]
    here = os.path.basename(path)
    return [e for e in errors if e.file is None or os.path.basename(e.file) == here], program


def tokens_of(text):
    """الرموز ومعها موضع كلٍّ في النص."""
    starts = [0]
    for line in text.split("\n"):
        starts.append(starts[-1] + len(line) + 1)
    return [(t, starts[t.line - 1] + t.column - 1) for t in tokenize(text) if t.line - 1 < len(starts)]


# ------------------------------------------------------------------ ! إلى not

def negations(text):
    """!x إلى not x؛ وبجانب مقارنة إلى (not x)، فقد كانت ! تسبقها."""
    try:
        toks = tokens_of(text)
    except CompilerError:
        return text
    edits = []
    for i, (t, at) in enumerate(toks):
        if t.type != "OP" or t.value != "!" or i + 1 >= len(toks):
            continue
        before = toks[i - 1][0] if i else None
        if before is not None and before.line == t.line and before.type == "IDENT" and before.value not in WORDS:
            continue                            # نوع من قبل 0.19: x !i64
        end, depth = i + 1, 0
        while end < len(toks) and toks[end][0].value == "!" and toks[end][0].type == "OP":
            end += 1
        while end < len(toks):                  # المعامل: اسم أو قوس، وما يلتصق به من . و( و[
            v, kind = toks[end][0].value, toks[end][0].type
            if kind in ("OP", "PUNCT") and v in ("(", "[", "{"):
                depth += 1
            elif kind in ("OP", "PUNCT") and v in (")", "]", "}"):
                depth -= 1
            end += 1
            if depth == 0:
                after = toks[end][0] if end < len(toks) else None
                if after is None or not (after.value in (".", "(", "[") and after.type in ("OP", "PUNCT")
                                         or toks[end - 1][0].value == "." and toks[end - 1][0].type == "PUNCT"):
                    break
        tight = [toks[k][0] for k in (i - 1, end) if 0 <= k < len(toks)]
        around = any(x.type == "OP" and x.value in COMPARE for x in tight)
        last, last_at = toks[end - 1]
        edits.append((at, 1, "(not " if around else "not "))
        if around:
            edits.append((last_at + len(str(last.value)), 0, ")"))
    for at, length, new in sorted(edits, reverse=True):
        text = text[:at] + new + text[at + length:]
    return text


# ------------------------------------------------------------------ الذاكرة

def hidden_builtins(text):
    """0.21: دالة وحدة قياسية مستوردة تحجب المدمجة باسمها (join بعد import path)، و0.22 تقرؤها المدمجة: يُكتب path.join."""
    owners = {}
    for name in re.findall(r"^import[ \t]+([^\W\d]\w*)[ \t]*(?://.*)?$", text, re.M):
        try:
            with open(os.path.join(stdlib_dir(), name + ".me"), encoding="utf-8") as f:
                for function in re.findall(rf"^(?:pub )?func ({NAME})", f.read(), re.M):
                    if function in BUILTINS:
                        owners[function] = name
        except OSError:
            continue
    if not owners:
        return text
    try:
        toks = tokens_of(text)
    except CompilerError:
        return text
    if any(a.value == "func" and b.value in owners for (a, _x), (b, _y) in zip(toks, toks[1:])):
        return text                             # للملف دالة بالاسم نفسه: قرار المبرمج
    for i in range(len(toks) - 2, -1, -1):
        t, at = toks[i]
        if t.type == "IDENT" and t.value in owners and toks[i + 1][0].value == "(" and not (i and toks[i - 1][0].value == "."):
            text = f"{text[:at]}{owners[t.value]}.{text[at:]}"
    return text


def literal(text):
    """[1, [2]] إلى dynlist(1, dynlist(2))، و{"a": 1} إلى dynmap("a": 1). القوس بعد اسم فهرسة لا قائمة."""
    out, stack, quote, calls = [], [], None, 0
    for i, c in enumerate(text):
        if quote:
            out.append(c)
            quote = None if c == quote and text[i - 1] != "\\" else quote
            continue
        if c in "\"'":
            quote = c
        before = "".join(out).rstrip()
        if c == "(" and before and (before[-1].isalnum() or before[-1] == "_"):
            calls += 1                          # وسائط نداء أو بناء هيكل: أنواعها من توقيعه
            stack.append("(")
            out.append(c)
        elif c == "(":
            stack.append(False)
            out.append(c)
        elif c in "[{":
            made = not calls and (c == "{" or not before or not (before[-1].isalnum() or before[-1] in "_)]"))
            stack.append(made)
            out.append(("dynlist(" if c == "[" else "dynmap(") if made else c)
        elif c in "]})" and stack:
            top = stack.pop()
            calls -= top == "("
            out.append(")" if top is True else c)
        else:
            out.append(c)
    return "".join(out)


def dynamic_type(text):
    return re.sub(r"(?<!dyn)\b(list|map)\[", r"dyn\1[", text)


def function_at(lines, number):
    """(أول سطر في الدالة التي فيها السطر، آخره) من 0."""
    head = number - 1
    while head > 0 and not re.match(r"(private |danger )*func\b", lines[head]):
        head -= 1
    end = head + 1
    while end < len(lines) and (not lines[end].strip() or lines[end][0] in " \t"):
        end += 1
    return head, end


def empty_of(kind):
    return dynamic_type(kind.strip()) + "()"


def make_dynamic(lines, number, place):
    """الاسم الذي يبدأ منه المكان: تعريفه في دالته، أو معامله، أو حقل هيكل. True إن تغيّر شيء."""
    start = re.match(NAME, place)
    if start is None:
        return False
    name = start.group()
    field = re.search(rf"\.({NAME})(\[.*)?$", place)
    if field:
        for i, line in enumerate(lines):
            m = re.match(rf"(\s+{field.group(1)} )((?:list|map)\[.*?\]+)(\s*=\s*)?(.*)$", line)
            if m:
                value = m.group(4)
                lines[i] = m.group(1) + dynamic_type(m.group(2)) + (
                    " = " + (empty_of(m.group(2)) if value.strip() in ("[]", "{}") else literal(value)) if m.group(3) else
                    (" " + value.strip() if value.strip() else ""))
                return True
        return False
    head, end = function_at(lines, number)
    changed = False
    for i in range(head, end):
        line = lines[i]
        if i == head and re.search(rf"\b{name} &(list|map)\[", line):
            lines[i] = re.sub(rf"(\b{name} &)((?:list|map)\[)", r"\1dyn\2", line)
            return True
        m = re.match(rf"(\s*){name}( (?:list|map)\[.*?\]+)?(\s*=\s*)(.*?)(\s*//.*)?$", line)
        if not m or line.lstrip().startswith("//"):
            continue
        pad, kind, _eq, value, note = m.groups()
        if value.count("(") + value.count("[") + value.count("{") != value.count(")") + value.count("]") + value.count("}"):
            return changed                      # قيمة على أسطر: باليد
        if value in ("[]", "{}"):
            if not kind:
                return changed
            new = f"{pad}{name} = {empty_of(kind)}"
        elif value[0] in "[{":
            new = f"{pad}{name}{dynamic_type(kind) if kind else ''} = {literal(value)}"
        elif value.startswith(("dyn", "copy(")):
            continue
        else:
            new = f"{pad}{name}{dynamic_type(kind) if kind else ''} = copy({value})"
        if new + (note or "") != line:
            lines[i] = new + (note or "")
            changed = True
    return changed


def delete_statement(lines, i):
    """يحذف سطراً، والكتلة التي لم يبق فيها غيره: else وloop وif بلا else تُحذف كلها."""
    del lines[i]
    head = i - 1
    while head >= 0 and not lines[head].strip():
        head -= 1
    if head < 0 or not re.sub(r"//.*", "", lines[head]).rstrip().endswith(":"):
        return
    depth = len(lines[head]) - len(lines[head].lstrip())
    after = next((x for x in lines[i:] if x.strip()), "")
    if len(after) - len(after.lstrip()) > depth:
        return
    word = lines[head].split()[0].rstrip(":")
    if word in ("else", "loop") or word == "if" and not re.match(r"\s*(elif|else)\b", after):
        delete_statement(lines, head)
    else:
        lines.insert(i, " " * (depth + 4) + "_ = 0")


def argument(lines, e):
    """الموضع الذي يشير إليه الخطأ تعبيراً: (السطر، أوله، آخره)، أو None."""
    line = lines[e.line - 1]
    at = e.column - 1
    depth, i, quote = 0, at, None
    while i < len(line):
        c = line[i]
        if quote:
            quote = None if c == quote and line[i - 1] != "\\" else quote
        elif c in "\"'":
            quote = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0:
                break
            depth -= 1
        elif c == "," and depth == 0 or line.startswith("//", i):
            break
        i += 1
    return e.line - 1, at, len(line[:i].rstrip())


def repair(lines, e):
    """يصلح خطأً واحداً إن كان له إصلاح لا لبس فيه."""
    text = e.message
    m = re.match(rf"'({NAME})' belongs to the module '[^']*'\. write ({NAME}\.{NAME})$", text)
    if m:
        line, at = lines[e.line - 1], max(e.column - 1, 0)
        if not line.startswith(m.group(1), at):
            found = re.search(rf"(?<![\w.]){m.group(1)}\b", line)
            if not found:
                return False
            at = found.start()
        lines[e.line - 1] = line[:at] + m.group(2) + line[at + len(m.group(1)):]
        return True
    m = re.match(r"'([^']+)' is a (?:list|map), and a (?:list|map) never changes", text)
    if m:
        return make_dynamic(lines, e.line, m.group(1))
    if re.search(r"does not hold 'free_(stack|queue|set)'", text):      # collections: تحرّرها free كغيرها
        lines[e.line - 1] = re.sub(rf"\b{NAME}\.free_(stack|queue|set)\(&?", "free(", lines[e.line - 1])
        return True
    if re.search(r"is freed by itself\. remove this line$", text) and re.match(r"\s*(closure )?free\(", lines[e.line - 1]):
        delete_statement(lines, e.line - 1)
        return True
    m = re.search(r"write (copy\(.+\)) on that line$", text) or re.search(r"take a copy: (copy\(.+\))$", text) \
        or re.search(r"write (copy\(.+\)) there$", text)
    if m:
        number = re.search(r"on line (\d+)", text) if "take a copy" not in text else None
        i = int(number.group(1)) - 1 if number else e.line - 1
        place = m.group(1)[5:-1]
        new = re.sub(rf"(?<![\w.]){re.escape(place)}(?![\w.(\[])", lambda _m: m.group(1), lines[i], count=1)
        if "=" in lines[i] and re.match(rf"\s*{re.escape(place)}\b", lines[i]):
            head, _eq, tail = lines[i].partition("=")
            new = head + "=" + re.sub(rf"(?<![\w.]){re.escape(place)}(?![\w.(\[])", lambda _m: m.group(1), tail, count=1)
        if new != lines[i] and f"copy({m.group(1)})" not in new:
            lines[i] = new
            return True
        return False
    m = re.match(rf"the argument for the parameter '({NAME})' in the function '([\w.]+)' must be of type '(?:dyn)?(?:list|map)\[.*' but 'dyn(?:list|map)\[", text)
    if m:                                       # معامل يأخذ ما يتغير، أو قائمة عناصرها ديناميكية
        for i, line in enumerate(lines):
            if re.match(rf"(private |danger )*func {m.group(2).rsplit('.', 1)[-1]}\b", line):
                new = re.sub(rf"(\b{m.group(1)} &?)([^,()]*(?:\([^()]*\))?[^,()]*)", lambda k: k.group(1) + dynamic_type(k.group(2)), line, count=1)
                if new != line:
                    lines[i] = new
                    return True
        return False
    if re.search(r"dyn(list|map)\[", text) and re.search(r"but '?(list|map)\[|of type '(list|map)\[|value's type '(list|map)\[", text):
        i, a, b = argument(lines, e)            # ينتظر ديناميكياً وأُعطي ثابتاً
        value = lines[i][a:b]
        if re.fullmatch(NAME, value.lstrip("&")):
            return make_dynamic(lines, e.line, value.lstrip("&"))
        if value[:1] in ("[", "{") and value not in ("[]", "{}"):
            lines[i] = lines[i][:a] + literal(value) + lines[i][b:]
            return True
        if re.match(NAME + r"[.\w]*\(", value) and not value.startswith(("copy(", "dyn")):
            lines[i] = lines[i][:a] + f"copy({value})" + lines[i][b:]
            return True
    return False


INTENDED = re.compile(r"belongs to the module|never changes: |^the argument for the parameter .* but 'dyn(list|map)\[")


def memory_and_names(path, text, broken=False):
    """(النص، ما بقي من أخطاء، البرنامج محلَّلاً). broken: خطأ البرنامج مقصود، فلا يُصلح إلا ما جاء من تغيّر اللغة."""
    seen = set()
    for _round in range(600):
        found, program = analyzed(path, text)
        lines, before = text.split("\n"), text.split("\n")
        for e in found:
            key = (e.line, e.message)
            if key in seen or not e.line or not 1 <= e.line <= len(lines) or lines[e.line - 1] != before[e.line - 1]:
                continue                        # أو سطر عُدّل في هذا المرور: مواضع أخطائه تغيّرت
            seen.add(key)
            if broken and not INTENDED.search(e.message):
                continue
            if repair(lines, e) and "belongs to the module" in e.message:
                seen.discard(key)               # الاسم نفسه مرة أخرى في السطر
            if len(lines) != len(before):
                break                           # أرقام الأسطر تغيّرت
        if lines == before:
            return text, found, program
        text = "\n".join(lines)
    found, program = analyzed(path, text)
    return text, found, program


# ------------------------------------------------------------------ print

def print_types(program):
    """{(السطر، العمود): أنواع وسائط print هناك في كل نسخة من دالتها}."""
    found, seen = {}, set()

    def walk(node):
        if isinstance(node, (list, tuple)):
            for x in node:
                walk(x)
            return
        if not isinstance(node, ASTNode) or id(node) in seen:
            return
        seen.add(id(node))
        if isinstance(node, FuncCallNode) and node.name == "print":
            types = [getattr(a, "sem_type", None) for a in node.args]
            old = found.setdefault((node.line, node.column), types)
            found[(node.line, node.column)] = [a if a == b or b is None else b if a is None else "?" for a, b in zip(old, types)]
        if isinstance(node, FuncDefNode):
            walk([b for b in getattr(node, "instances", {}).values() if isinstance(b, list)])
        for key, value in vars(node).items():
            if isinstance(value, (ASTNode, list, tuple)) and (not key.startswith("sem_") or key == "sem_expanded"):
                walk(value)
    if program is not None:
        main = getattr(program, "main", None)
        walk(main.nodes if main is not None else [])
    return found


def fits_str(t):
    """هل يأخذه str()؟"""
    return t in ("str", "bool", "char", "error", None, "?") or lang_types.is_numeric(t) or (
        isinstance(t, tuple) and t[0] == "enum" and not lang_types.is_tagged_union(t[1]))


def text_literal(source):
    return len(source) >= 2 and source[0] == '"' and source[-1] == '"' and not source.startswith('"""') and '"' not in re.sub(r"\\.", "", source[1:-1])


def joined(parts):
    """قطع متلاصقة في وسيط واحد: نصوص تُجمع بـ+. [(النص، نوعه)]"""
    out = []
    parts = [p for p in parts if p[0] != '""'] or parts[:1]
    for source, t in parts:
        if text_literal(source) and out and text_literal(out[-1]):
            out[-1] = out[-1][:-1] + source[1:]
        else:
            out.append(source if text_literal(source) or t == "str" and len(parts) > 1 else f"str({source})" if len(parts) > 1 else source)
    if not out:
        return '""'
    if len(out) == 1 and out[0].startswith("str("):     # لم يبق معها نص
        return out[0]
    return " + ".join(out)


def spaced(args):
    """وسائط print في 0.21 [(نصها، نوعها)] إلى وسائط 0.22 بالخرج نفسه: (الوسائط، هل زادت مسافة؟)."""
    groups, lossy = [], False
    pending = []
    for i, (source, t) in enumerate(args):
        if not pending:
            pending = [(source, t)]
            continue
        last, last_t = pending[-1]
        if text_literal(last) and last[1:-1].endswith(" "):
            pending[-1] = (last[:-2] + '"', last_t)
            groups.append(pending)
            pending = [(source, t)]
        elif text_literal(source) and source[1:-1].startswith(" "):
            groups.append(pending)
            pending = [('"' + source[2:], t)]
        elif '""' in (last, source) and len(pending) == 1 or fits_str(t) and fits_str(last_t):
            pending.append((source, t))
        else:
            groups.append(pending)
            pending = [(source, t)]
            lossy = True
    if pending:
        groups.append(pending)
    return [joined(g) for g in groups], lossy


def prints(text, types, sure=True):
    """(النص، [أسطر زادت فيها مسافة])."""
    try:
        toks = tokens_of(text)
    except CompilerError:
        return text, []
    edits, notes = [], []
    for i, (t, at) in enumerate(toks):
        if t.type != "IDENT" or t.value != "print" or i + 1 >= len(toks) or toks[i + 1][0].value != "(" \
                or i and (toks[i - 1][0].value in (".", "func")):
            continue
        depth, starts, stops, k = 0, [toks[i + 1][1] + 1], [], i + 1
        while k < len(toks):
            v, kind = toks[k][0].value, toks[k][0].type
            if kind in ("OP", "PUNCT") and v in ("(", "[", "{"):
                depth += 1
            elif kind in ("OP", "PUNCT") and v in (")", "]", "}"):
                depth -= 1
                if depth == 0:
                    stops.append(toks[k][1])
                    break
            elif kind == "PUNCT" and v == "," and depth == 1:
                stops.append(toks[k][1])
                starts.append(toks[k][1] + 1)
            k += 1
        if len(stops) != len(starts) or len(starts) < 2:
            continue
        sources = [text[a:b].strip() for a, b in zip(starts, stops)]
        if any("\n" in s or "//" in s and not text_literal(s) for s in sources) or not all(sources):
            notes.append(t.line)
            continue
        known = types.get((t.line, t.column)) or [None] * len(sources)
        known = known if len(known) == len(sources) else [None] * len(sources)
        if not sure:                            # بقيت أخطاء: ما لا يُعرف نوعه يبقى وسيطاً وحده
            known = ["unknown" if t is None and not text_literal(s) else t for s, t in zip(sources, known)]
        new, lossy = spaced(list(zip(sources, known)))
        if lossy:
            notes.append(t.line)
        edits.append((starts[0], stops[-1], ", ".join(new)))
    for a, b, new in sorted(edits, reverse=True):
        if "print(" not in new:
            text = text[:a] + new + text[b:]
    return text, notes


# ------------------------------------------------------------------ الملفات

def convert(path, text, broken=False):
    """(النص المحوَّل، ما بقي من أخطاء، أسطر زادت فيها مسافة). broken: برنامج خطؤه مقصود، فلا يُصلح."""
    text = hidden_builtins(negations(text))
    if broken:
        text, _left, program = memory_and_names(path, text, broken=True)
        new, notes = prints(text, print_types(program))
        return new, [], notes
    text, left, program = memory_and_names(path, text)
    text, notes = prints(text, print_types(program), sure=not left)
    return text, left, notes


def convert_markdown(path, text, convert=convert):
    """كتل الشيفرة وحدها. والمقتطف الذي لا يُترجم وحده يُحوَّل ما يُحوَّل منه، ولا يُبلَّغ عنه."""
    out, block, inside, left, notes = [], [], False, [], []
    for number, line in enumerate(text.split("\n"), 1):
        if not inside and line.strip().startswith(FENCES):
            inside, block = True, []
        elif inside and line.strip().startswith("```"):
            code = "\n".join(block)
            whole = re.search(r"^func main\(", code, re.M) is not None
            code, found, spaces = convert(os.path.join(os.path.dirname(os.path.abspath(path)), "example.me"), code, broken=not whole)
            out += code.split("\n") if block else []
            for e in found:
                e.line += number - len(block) - 1
                left.append(e)
            notes += [n + number - len(block) - 1 for n in spaces if not isinstance(n, tuple)]
            inside = False
        elif inside:
            block.append(line)
            continue
        out.append(line)
    return "\n".join(out + (block if inside else [])), left, notes


def main(argv, convert=convert, usage=__doc__):
    check = "--check" in argv
    paths = [a for a in argv if not a.startswith("--")]
    if not paths:
        print(usage)
        return 2
    sys.setrecursionlimit(20000)
    written = open_places = 0
    for path in targets(paths):
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except UnicodeDecodeError:
            print(f"{path}: not UTF-8 text, left as it is")
            continue
        new, left, notes = convert_markdown(path, text, convert) if path.endswith(".md") else convert(path, text)
        if new != text:
            written += 1
            print(f"{path}: {'would change' if check else 'changed'}")
            if not check:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(new)
        for line in notes:
            if isinstance(line, tuple):
                print(f"{path}:{line[0]}: {line[1]}")
                continue
            print(f"{path}:{line}: look at this line: a list, a struct or an optional is an argument of its own, so its output has one more space")
        for e in left:
            open_places += 1
            print(f"{path}:{e.line}:{e.column}: {e.id + ' ' if e.id else ''}{e.message}\n    {e.hint or ''}")
    print(f"{written} files {'to change' if check else 'changed'}, {open_places} places left for you to decide")
    return 1 if open_places else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
