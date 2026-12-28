#!/usr/bin/env python3
# my_compiler/scripts/migrate_memory_3.py
"""
محوّل تجريبي من ذاكرة 0.21 إلى نموذج الذاكرة 3 (docs/design-memory-3.md): يقرأ أخطاء المجمّع ويصلح ما له إصلاح واحد لا لبس فيه.

    python scripts/migrate_memory_3.py <ملف> ...  [--check]

  * قائمة أو قاموس يتغير: بناؤه يصير dynlist(...) أو dynmap(...)، ونوعه حيث كُتب كذلك.
  * ديناميكي لا يُحرَّر: closure free بعد بنائه مباشرة.
  * free على ما يحرّره المجمّع: تُحذف.
وما عداها (نقل ثم استعمال، وتحرير على طريق دون آخر) يُطبع بموضعه: إصلاحه قرار المبرمج.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("MEEM_LANG_ROOT") or os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from my_compiler.scripts.migrate_0_21 import problems          # noqa: E402

NAME = r"[^\W\d]\w*"


def literal(text):
    """[1, [2]] إلى dynlist(1, dynlist(2))، و{"a": 1} إلى dynmap("a": 1). القوس بعد اسم فهرسة لا قائمة."""
    out, stack, quote = [], [], None
    for i, c in enumerate(text):
        if quote:
            out.append(c)
            quote = None if c == quote and text[i - 1] != "\\" else quote
            continue
        if c in "\"'":
            quote = c
        if c in "[{":
            before = "".join(out).rstrip()
            made = c == "{" or not before or not (before[-1].isalnum() or before[-1] in "_)]")
            stack.append(made)
            out.append(("dynlist(" if c == "[" else "dynmap(") if made else c)
        elif c in "]}" and stack:
            out.append(")" if stack.pop() else c)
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


def make_dynamic(lines, number, place):
    """الاسم الذي يبدأ منه المكان: تعريفه في دالته، أو معامله، أو حقل هيكل."""
    name = re.match(NAME, place).group()
    field = re.search(rf"\.({NAME})(\[.*)?$", place)
    if field:
        for i, line in enumerate(lines):
            m = re.match(rf"(\s+{field.group(1)} )((?:list|map)\[.*?\]+)(\s*=\s*)?(.*)$", line)
            if m:
                t = dynamic_type(m.group(2))
                lines[i] = m.group(1) + t + (" = " + (t + "()" if m.group(4).strip() in ("[]", "{}") else literal(m.group(4))) if m.group(3) else "")
                return True
        return False
    head, end = function_at(lines, number)
    changed = False
    for i in range(head, end):
        line = lines[i]
        if i == head and re.search(rf"\b{name} &(list|map)\[", line):
            lines[i] = re.sub(rf"(\b{name} &)((?:list|map)\[)", r"\1dyn\2", line)
            return True
        m = re.match(rf"(\s*){name}( (?:list|map)\[.*?\]+)?\s*=\s*(.*?)(\s*//.*)?$", line)
        if not m or line.lstrip().startswith("//"):
            continue
        pad, kind, value, note = m.groups()
        if value in ("[]", "{}"):
            if not kind:
                return False
            new = f"{pad}{name} = {dynamic_type(kind.strip())}()"
        elif value[0] in "[{":
            new = f"{pad}{name}{dynamic_type(kind) if kind else ''} = {literal(value)}"
        elif value.startswith(("dyn", "copy(")):
            continue
        else:
            new = f"{pad}{name}{dynamic_type(kind) if kind else ''} = copy({value})"
        lines[i] = new + (note or "")
        changed = True
    return changed


def convert(path, text):
    """(النص المحوَّل، ما بقي من أخطاء)."""
    seen = set()
    for _round in range(400):
        found = problems(path, text)
        lines = text.split("\n")
        for e in found:
            key = (e.line, e.message)
            if key in seen or not 1 <= e.line <= len(lines):
                continue
            m = re.match(rf"'([^']+)' is a (?:list|map), and a (?:list|map) never changes", e.message)
            if m and make_dynamic(lines, e.line, m.group(1)):
                break
            m = re.search(rf"never freed\. add: closure free\(({NAME})\)$", e.message)
            if m:
                pad = re.match(r"\s*", lines[e.line - 1]).group()
                lines.insert(e.line, f"{pad}closure free({m.group(1)})")
                break
            if e.message.endswith("is freed by itself. remove this line"):
                del lines[e.line - 1]
                break
            seen.add(key)
        else:
            return text, found
        text = "\n".join(lines)
    return text, problems(path, text)


def main(argv):
    check, paths = "--check" in argv, [a for a in argv if not a.startswith("--")]
    if not paths:
        print(__doc__)
        return 2
    sys.setrecursionlimit(20000)
    left_open = 0
    for path in paths:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        new, left = convert(path, text)
        if new != text and not check:
            with open(path, "w", encoding="utf-8") as f:
                f.write(new)
        print(f"{path}: {'changed' if new != text else 'the same'}, {len(left)} left")
        for e in left:
            left_open += 1
            print(f"    {e.line}: {e.id} {e.message}")
    return 1 if left_open else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
