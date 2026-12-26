# يمرّ على الذخيرة كلها (البرامج التي يقبلها المجمّع اليوم) ويعدّ ما ترفضه كل قاعدة. النتائج في results/survey.json
import collections
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import checker                                                   # noqa: E402

ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
FOLDERS = ("tests/programs", "examples", "stdlib", "bench")


def corpus():
    for folder in FOLDERS:
        yield from sorted(glob.glob(os.path.join(ROOT, folder, "**", "*.me"), recursive=True))


def main():
    rows, skipped, crashed = {}, 0, []
    for path in corpus():
        rel = os.path.relpath(path, ROOT)
        try:
            c, _, _ = checker.analyse(path)
        except (checker.CompilationFailed, checker.CompilerError, UnicodeDecodeError):
            skipped += 1
            continue
        except Exception as e:
            crashed.append((rel, repr(e)))
            continue
        rows[rel] = {"found": c.found, "grow": sorted(map(list, c.grows)), "lines": c.code.count("\n"),
                     "fields": sorted(c.grow_fields)}
    out = {"files": len(rows), "skipped": skipped, "crashed": crashed, "rows": rows}
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    with open(os.path.join(HERE, "results", "survey.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("files", len(rows), "skipped", skipped, "crashed", len(crashed), crashed[:5])
    for rule in ("AB", "A", "B"):
        kinds, files = collections.Counter(), collections.defaultdict(set)
        for rel, r in rows.items():
            for item in r["found"]:
                if item[0] == rule:
                    kinds[item[1]] += 1
                    files[item[1]].add(rel)
        broken = set().union(*files.values()) if files else set()
        print(rule, "files", len(broken), {k: (n, len(files[k])) for k, n in kinds.most_common()})
    print("files with something that grows", sum(1 for r in rows.values() if r["grow"]))
    clean_a = [r for r in rows.values() if not r["grow"] and not any(i[0] in ("A", "AB") for i in r["found"])]
    clean_b = [r for r in rows.values() if not any(i[0] in ("B", "AB") for i in r["found"])]
    print("untouched: A", len(clean_a), "B", len(clean_b))


main()
