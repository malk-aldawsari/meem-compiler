#!/usr/bin/env python3
# my_compiler/scripts/migrate_0_21.py
"""
محوّل برامج ميم من 0.20 إلى 0.21 (المالك الواحد والتحرير التلقائي، docs/design-memory-2.md).

    python scripts/migrate_0_21.py <ملف أو مجلد> ...  [--check]

يعمل على ملفات ‎.me‎ وعلى كتل ```ميم و```meem داخل ملفات ‎.md‎.

  * **يكتب:** كل دالة فيها مؤشرات أو شرائح أو مخصصات أو نداء C بنص أو مؤشر، ولا danger حولها (E0604): يصير جسمها في كتلة
    ‎danger:‎. المعنى لا يتغير.
  * **يقترح ولا يكتب:** كل ما يرفضه المالك الواحد (E0588–E0603)، بموضعه وإصلاحه: ‎copy(...)‎ أو التغيير في الموضع أو ‎&‎. النسخ
    يغيّر ما يراه الاسم الثاني، فقراره للمبرمج.

‎--check‎ يطبع ما سيتغير ولا يكتب. ورمز الخروج 1 إن بقيت مواضع تحتاج قراراً.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("MEEM_LANG_ROOT") or os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from my_compiler.diagnostics import CompilationFailed, CompilerError        # noqa: E402
from my_compiler.modules import load_program                                # noqa: E402
from my_compiler.scripts.migrate_0_20 import FENCES, targets                # noqa: E402
from my_compiler.semantic_analyzer import SemanticAnalyzer                  # noqa: E402

DANGER = "E0604"
OWNER_RULES = {f"E{n:04d}" for n in range(588, 604)}


def problems(path, text, elsewhere=None):
    """أخطاء الملف نفسه كما يراها مجمّع 0.21. وأخطاء وحداته في elsewhere: دالة بلا أنواع لا تُفحص إلا من ملف يناديها."""
    try:
        errors, _warnings = SemanticAnalyzer(text).analyze_program(load_program(path, text))
    except CompilationFailed as e:
        errors = e.errors
    except CompilerError as e:
        errors = [e]
    here = os.path.basename(path)
    mine = [e for e in errors if e.file is None or os.path.basename(e.file) == here]
    if elsewhere is not None:
        elsewhere += [e for e in errors if e not in mine and e.path and os.path.exists(e.path)]
    return mine


def wrap_function(lines, line):
    """يلفّ جسم الدالة التي فيها السطر (من 1) بـ danger:. يرجع خطأً إن لم تُعرف."""
    head = line - 1
    while head >= 0 and not re.match(r"(private |pub |danger |private danger |pub danger )?func\b", lines[head]):
        head -= 1
    if head < 0:
        return False
    depth, start = 0, head
    while True:                                 # نهاية الترويسة: سطر ينتهي بـ«:» خارج الأقواس
        code = re.sub(r'"(\\.|[^"\\])*"|//.*', "", lines[start])
        depth += sum(code.count(c) for c in "([{") - sum(code.count(c) for c in ")]}")
        if depth == 0 and code.rstrip().endswith(":"):
            break
        start += 1
        if start == len(lines):
            return False
    end = start + 1
    while end < len(lines) and (not lines[end].strip() or lines[end].startswith((" ", "\t")) or lines[end].startswith("//")):
        end += 1
    while end > start + 1 and not lines[end - 1].startswith((" ", "\t")):
        end -= 1
    body = lines[start + 1:end]
    if body and body[0].strip() == "danger:":
        return False
    step = re.match(r"\s*", next((x for x in body if x.strip()), "    x")).group()
    lines[start + 1:end] = [step + "danger:"] + [step + x if x.strip() else x for x in body]
    return True


def convert_modules(path, text):
    """يلفّ في الوحدات المستوردة ما لا يظهر إلا من هذا الملف. يرجع مسارات ما كُتب منها."""
    written = set()
    while True:
        others = []
        problems(path, text, others)
        changed = False
        for other in sorted({e.path for e in others if e.id == DANGER}):
            with open(other, encoding="utf-8") as f:
                lines = f.read().split("\n")
            at = sorted({e.line for e in others if e.id == DANGER and e.path == other}, reverse=True)
            if any([wrap_function(lines, line) for line in at]):
                with open(other, "w", encoding="utf-8") as f:
                    f.write("\n".join(lines))
                written.add(other)
                changed = True
        if not changed:
            return written


def convert(path, text):
    """(النص المحوَّل، ما يحتاج قراراً: [خطأ])."""
    for _round in range(200):
        found = problems(path, text)
        lines = text.split("\n")
        # من الأسفل إلى الأعلى: لفّ دالة لا يغيّر أرقام ما فوقها
        changed = [wrap_function(lines, e.line) for e in sorted((e for e in found if e.id == DANGER), key=lambda e: -e.line)]
        if not any(changed):
            return text, found
        text = "\n".join(lines)
    return text, problems(path, text)


def convert_markdown(path, text):
    """كتل الشيفرة وحدها؛ وما لا يُترجم منها وحده (مقتطف) يبقى كما هو."""
    out, block, inside, left = [], [], False, []
    for number, line in enumerate(text.split("\n"), 1):
        if not inside and line.strip().startswith(FENCES):
            inside, block = True, []
        elif inside and line.strip().startswith("```"):
            code, found = convert(os.path.join(os.path.dirname(os.path.abspath(path)), "example.me"), "\n".join(block))
            out += code.split("\n") if block else []
            for e in found:
                if e.id in OWNER_RULES or e.id == DANGER:
                    e.line += number - len(block) - 1
                    left.append(e)
            inside = False
        elif inside:
            block.append(line)
            continue
        out.append(line)
    return "\n".join(out + (block if inside else [])), left


def main(argv):
    check = "--check" in argv
    paths = [a for a in argv if not a.startswith("--")]
    if not paths:
        print(__doc__)
        return 2
    sys.setrecursionlimit(20000)
    written = open_places = 0
    for path in targets(paths):
        with open(path, encoding="utf-8") as f:
            text = f.read()
        new, left = (convert_markdown if path.endswith(".md") else convert)(path, text)
        if new != text:
            written += 1
            print(f"{path}: {'would wrap' if check else 'wrapped'} {new.count('danger:') - text.count('danger:')} functions in danger:")
            if not check:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(new)
        if not check and not path.endswith(".md"):
            for other in sorted(convert_modules(path, new)):
                written += 1
                print(f"{other}: wrapped functions that {os.path.basename(path)} calls in danger:")
        for e in left:
            open_places += 1
            print(f"{path}:{e.line}:{e.column}: {e.id} {e.message}\n    {e.hint or ''}")
    print(f"{written} files {'to change' if check else 'changed'}, {open_places} places left for you to decide")
    return 1 if open_places else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
