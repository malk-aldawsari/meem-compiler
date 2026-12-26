# كل برنامج تقبله القاعدة (ب): يُشغَّل بالمجمّع كما هو وبنموذج التحرير التلقائي (بالكاشف). يجب أن يتطابق الخرج ورمزه، وألا يبقى شيء.
#   python verify_owned.py [seeds]        seeds: عدد البذور العشوائية كذلك
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
ENV = dict(os.environ, PYTHONPATH=os.path.dirname(ROOT), PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")


def run(cmd, cwd):
    try:
        p = subprocess.run([sys.executable, *cmd], stdin=subprocess.DEVNULL, capture_output=True, env=ENV, cwd=cwd, timeout=120)
    except subprocess.TimeoutExpired:
        return "timeout", "", ""
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def compare(path):
    with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
        today = run(["-m", "my_compiler", "run", path, "--debug-mem"], a)
        own = run([os.path.join(HERE, "owned.py"), "run", path, "--debug-mem"], b)
    left = [int(re.search(r"(\d+)(?= \()|: (\d+)", line).group(0).strip(": ")) for line in own[2].splitlines()
            if line.startswith("[memory]") and "not freed" in line]
    was = [int(re.search(r": (\d+) \(", line).group(1)) for line in today[2].splitlines()
           if line.startswith("[memory]") and re.search(r": (\d+) \(", line)]
    return {"same": today[:2] == own[:2], "exit": [today[0], own[0]], "left": sum(left), "was": sum(was),
            "error": own[2][:400] if today[:2] != own[:2] else ""}


def main():
    rows = json.load(open(os.path.join(HERE, "results", "survey.json"), encoding="utf-8"))["rows"]
    out = {}
    for rel, r in rows.items():
        if rel.startswith("bench") or any(i[0] in ("B", "AB") for i in r["found"]) or rel.startswith("stdlib"):
            continue
        out[rel] = compare(os.path.join(ROOT, rel))
    if len(sys.argv) > 1:
        sys.path.insert(0, os.path.dirname(ROOT))
        sys.path.insert(0, HERE)
        from my_compiler.tests import fuzz_gen
        import checker
        for seed in range(int(sys.argv[1])):
            with tempfile.TemporaryDirectory() as t:
                path = os.path.join(t, "s.me")
                p = subprocess.run([sys.executable, "-m", "my_compiler.tests.fuzz_gen", str(seed)], capture_output=True, env=ENV)
                open(path, "wb").write(p.stdout)
                c, _, _ = checker.analyse(path)
                kinds = sorted({i[1] for i in c.found if i[0] in ("B", "AB")})
                out[f"seed {seed}"] = dict(compare(path), rejected=kinds) if not kinds else {"rejected": kinds}
    json.dump(out, open(os.path.join(HERE, "results", "verify.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    ran = {k: v for k, v in out.items() if "same" in v}
    print("ran", len(ran), "same", sum(v["same"] for v in ran.values()), "leak-free", sum(v["left"] == 0 for v in ran.values()),
          "left today", sum(v["was"] for v in ran.values()), "now", sum(v["left"] for v in ran.values()))
    for k, v in ran.items():
        if not v["same"] or v["left"]:
            print(k, v["exit"], "left", v["left"], v["error"][:200].replace("\n", " | "))


main()
