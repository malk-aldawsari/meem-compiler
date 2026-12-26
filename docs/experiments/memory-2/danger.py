# كم ملفاً ينتقل ما فيه من مؤشرات ومخصصات إلى danger آلياً؟ جسم كل دالة فيها يُلفّ بـ danger:، ثم يُترجم ويُقارن خرجه.
import collections, json, os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import checker, convert
rows = json.load(open(os.path.join(HERE, "results", "survey.json"), encoding="utf-8"))["rows"]
out, resets, missing_main, ends = {}, collections.Counter(), 0, collections.Counter()
for rel, r in rows.items():
    path = os.path.join(convert.ROOT, rel)
    c, _, _ = checker.analyse(path)
    lines = c.code.split("\n")
    for f in c.bodies:
        mine = [i for i in c.found if i[0] == "A" and i[1] == "end_missing" and i[3] in {v for fn, v in c.grows if fn == f.name}]
        for n in f.alloc_sites:
            if n.name == "reset":
                deferred = any(isinstance(s, checker.DeferNode) and s.stmt is n for s in walk(f.body)) if False else \
                    lines[n.line - 1].strip().startswith("closure")
                resets["closure" if deferred else "plain"] += 1
    if not any(i[0] == "AB" for i in r["found"]):
        continue
    names = {f.name: f.node for f in c.bodies if f.raw_sites or f.alloc_sites}
    for node in sorted(names.values(), key=lambda n: -n.line):
        head = node.line - 1
        while not re.search(r":\s*(//.*)?$", lines[head]):
            head += 1
        end = head + 1
        while end < len(lines) and (not lines[end].strip() or lines[end].startswith((" ", "\t")) or lines[end].startswith("//")):
            end += 1
        while end > head + 1 and not lines[end - 1].startswith((" ", "\t")):
            end -= 1
        lines[head + 1:end] = ["    danger:"] + [("    " + x if x.strip() else x) for x in lines[head + 1:end]]
    row = out[rel] = {"functions": len(names)}
    new = "\n".join(lines)
    if "func main" in c.code and not rel.startswith(("stdlib", "bench")):
        a, b = convert.outcome(path, c.code, ()), convert.outcome(path, new, ())
        row["same"] = a[:2] == b[:2]
        row["error"] = "" if row["same"] else b[3][:200]
json.dump({"files": out, "resets": resets}, open(os.path.join(HERE, "results", "danger.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("files", len(out), "ran", sum("same" in v for v in out.values()), "same", sum(v.get("same", False) for v in out.values()), dict(resets))
for k, v in out.items():
    if v.get("same") is False:
        print(k, v["error"][:160].replace("\n", " | "))
