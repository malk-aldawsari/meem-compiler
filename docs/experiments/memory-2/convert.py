# المحوّلان (تجربة): يكتبان نصاً ثم يُتحقق منه.
#   (ب) copy(...) حيث تقول القاعدة، و loop x in copy(q) حين يغيّر الجسم q. الناتج يُفحص بالقاعدة من جديد، ويُشغَّل ويُقارن خرجه.
#   (أ) grow(...) عند الإنشاء، وgrow[...] في الأنواع، وclosure free بعد ما لا ينتهي، وfreeze عند الإرجاع لمن لا يغيّر.
#       صيغة grow ليست في المجمّع: يُمحى grow وfreeze من النص فيُشغَّل ما بقي بمجمّع اليوم وكاشفه، ومنه كل closure free أضيفت.
import collections
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import checker as ck                                             # noqa: E402
from my_compiler.ast_nodes import *                              # noqa: E402,F403
import importlib.util                                            # noqa: E402

spec = importlib.util.spec_from_file_location("verify", os.path.join(HERE, "verify_owned.py"))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))


def span(line, node):
    """(بداية، نهاية) الموضع المكتوب في سطره: اسم، أو اسم.حقل، أو اسم[فهرس]."""
    base = node
    while not isinstance(base, VarNode):
        base = base.obj_expr if isinstance(base, GetFieldNode) else base.var_name
        if isinstance(base, str):
            name = base
            at = max(m.start() for m in re.finditer(rf"\b{re.escape(name)}\b", line[:node.column]))
            break
    else:
        name, at = base.name, base.column - 1
    if line[at:at + len(name)] != name:
        return None
    end = at + len(name)
    while node is not base and end < len(line) and line[end] in ".[":
        if line[end] == ".":
            end += re.match(r"\.\w+", line[end:]).end()
        else:
            depth = 0
            while True:
                depth += {"[": 1, "]": -1}.get(line[end], 0)
                end += 1
                if depth == 0:
                    break
        if isinstance(node, VarNode):
            break
    return at, end


def convert_b(path):
    """يرجع (النص المحوَّل، عدد التعديلات، ما بقي مرفوضاً)."""
    code = open(path, encoding="utf-8").read()
    total = 0
    for _ in range(4):
        with tempfile.NamedTemporaryFile("w", suffix=".me", dir=os.path.dirname(path), delete=False, encoding="utf-8") as f:
            f.write(code)
        try:
            c, _, edits = ck.analyse(f.name)
        finally:
            os.unlink(f.name)
        left = [i for i in c.found if i[0] == "B"]
        lines = code.split("\n")
        changes = set()
        for kind, node in edits:
            at = span(lines[node.line - 1], node)
            if at:
                changes.add((node.line - 1, *at))
        for f in c.bodies:
            for var, node, start, end, t in f.iters:
                if any(i[1] == "loop" and i[3] == var for i in left) and t != "str":
                    at = span(lines[node.line - 1], node.iterable_expr) if isinstance(node.iterable_expr, VarNode) else None
                    if at:
                        changes.add((node.line - 1, *at))
        if not changes:
            return code, total, left
        for ln, a, b in sorted(changes, reverse=True):
            lines[ln] = lines[ln][:a] + "copy(" + lines[ln][a:b] + ")" + lines[ln][b:]
        total += len(changes)
        code = "\n".join(lines)
    return code, total, left


def convert_a(path):
    """يرجع (النص بصيغة grow، النص بعد محو grow، عدد الأسطر المتغيرة، أسباب ما يلزمه عمل يدوي)."""
    code = open(path, encoding="utf-8").read()
    c, edits, _ = ck.analyse(path)
    lines = code.split("\n")
    hand = {i[1] for i in c.found if i[0] == "A" and i[1] not in ("end_missing", "alias", "store")}
    grows = collections.defaultdict(set)
    for fn, v in c.grows:
        grows[fn].add(v)
    adds, free_after = [], {}
    for kind, node in edits:
        if kind == "copy":
            at = span(lines[node.line - 1], node)
            if at:
                adds.append((node.line - 1, at[0], "copy("))
                adds.append((node.line - 1, at[1], ")"))
            else:
                hand.add("place")
        elif kind == "free_paths":
            hand.add("end_partial")
    copies, structs = set(adds), set()
    for f in c.bodies:
        for e in f.events:
            if e.kind != "assign" or e.var not in grows[f.name] or not isinstance(e.node, AssignNode) or e.var in f.params:
                continue
            n, value = e.node.line - 1, e.node.value_expr
            if isinstance(value, FuncCallNode) and value.name in c.functions:
                continue                                        # الدالة ترجع نامياً: grow في توقيعها
            line = lines[n]
            m = re.match(r"(\s*(?:const\s+)?" + re.escape(e.var) + r"(\s+[\w.\[\], ?()]+?)?\s*=\s*)(.*?)(\s*//.*)?$", line)
            if not m or line.count("(") + line.count("[") + line.count("{") != line.count(")") + line.count("]") + line.count("}"):
                hand.add("form")
                continue
            if m.group(2):
                adds += [(n, m.start(2) + 1, "grow["), (n, m.end(2), "]")]
            adds += [(n, m.start(3), "grow("), (n, m.end(3), ")")]
            missing = [x for k, x in edits if k == "closure_free" and x is e.node]
            if missing:
                t = f.types.get(e.var)
                if isinstance(t, tuple) and t[0] == "struct":
                    structs.add(n)              # free على هيكل ليست في مجمّع اليوم: لا يُتحقق من سطرها
                free_after[n] = re.match(r"\s*", line).group(0) + f"closure free({e.var})"
        sig = f.node.line - 1
        for pname, ptype in f.node.params:
            if pname in grows[f.name]:
                m = re.search(rf"\b{re.escape(pname)}\s+&?", lines[sig])
                text = str(ptype)
                if m and lines[sig][m.end():].startswith(text):
                    adds += [(sig, m.end(), "grow["), (sig, m.end() + len(text), "]")]
                else:
                    hand.add("signature")
    ordered = sorted(set(adds), key=lambda x: (x[0], x[1], x[2] in ("]", ")")), reverse=True)

    def write(keep):
        out = list(lines)
        for n, col, text in ordered:
            if keep or (n, col, text) in copies:
                out[n] = out[n][:col] + text + out[n][col:]
        for n in sorted(free_after, reverse=True):
            if keep or n not in structs:
                out.insert(n + 1, free_after[n])
        return "\n".join(out)
    # النص الثاني بلا grow: برنامج يترجمه مجمّع اليوم (فيه copy وclosure free المضافة)
    return write(True), write(False), len({n for n, _c, _t in ordered}) + len(free_after), hand


def outcome(path, code, extra=("--debug-mem",)):
    """يشغّل نصاً في مجلد الملف نفسه (استيراده يعمل) ويرجع (الرمز، الخرج، الكتل الباقية)."""
    import subprocess
    env = dict(os.environ, PYTHONPATH=os.path.dirname(ROOT), PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    with tempfile.NamedTemporaryFile("w", suffix=".me", dir=os.path.dirname(path), delete=False, encoding="utf-8") as f:
        f.write(code)
    try:
        with tempfile.TemporaryDirectory() as cwd:
            p = subprocess.run([sys.executable, "-m", "my_compiler", "run", f.name, *extra], stdin=subprocess.DEVNULL,
                               capture_output=True, env=env, cwd=cwd, timeout=120)
    finally:
        os.unlink(f.name)
    err = p.stderr.decode("utf-8", "replace")
    left = sum(int(m) for m in re.findall(r"not freed from [^:]*: (\d+)", err))
    return p.returncode, p.stdout.decode("utf-8", "replace"), left, err


def main():
    rows = json.load(open(os.path.join(HERE, "results", "survey.json"), encoding="utf-8"))["rows"]
    out = {"A": {}, "B": {}}
    for rel, r in rows.items():
        path = os.path.join(ROOT, rel)
        runs = not rel.startswith(("stdlib", "bench"))
        code = open(path, encoding="utf-8").read()
        base = None
        if any(i[0] == "B" for i in r["found"]):
            new, n, left = convert_b(path)
            row = out["B"][rel] = {"edits": n, "left": sorted({i[1] for i in left})}
            if not left and runs and "func main" in code:
                base = outcome(path, code)
                row["same"] = outcome(path, new)[:2] == base[:2]
        if r["grow"] or any(i[0] == "A" for i in r["found"]):
            text, erased, n, hand = convert_a(path)
            row = out["A"][rel] = {"edits": n, "hand": sorted(hand)}
            if not hand and runs and "func main" in code:
                base = base or outcome(path, code)
                got = outcome(path, erased)
                row.update(same=got[:2] == base[:2], left=[base[2], got[2]], error=got[3][:300] if got[:2] != base[:2] else "")
    json.dump(out, open(os.path.join(HERE, "results", "convert.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    b, a = out["B"], out["A"]
    print("B files", len(b), "auto", sum(not v["left"] for v in b.values()), "same output", sum(v.get("same", False) for v in b.values()),
          "changed", [k for k, v in b.items() if v.get("same") is False], "edits", sum(v["edits"] for v in b.values()))
    print("  by hand", collections.Counter(k for v in b.values() for k in v["left"]))
    print("A files", len(a), "auto", sum(not v["hand"] for v in a.values()), "same output", sum(v.get("same", False) for v in a.values()),
          "edits", sum(v["edits"] for v in a.values()))
    print("  by hand", collections.Counter(k for v in a.values() for k in v["hand"]))
    for k, v in a.items():
        if v.get("same") is False:
            print("  A changed", k, v["error"][:220].replace("\n", " | "))
    print("  A blocks left: before", sum(v["left"][0] for v in a.values() if "left" in v), "after", sum(v["left"][1] for v in a.values() if "left" in v))


if __name__ == "__main__":
    main()
