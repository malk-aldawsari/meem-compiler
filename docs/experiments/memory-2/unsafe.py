# كل برنامج في unsafe/: ماذا يقول مجمّع اليوم، وما يقع في الملف المبني بلا كاشف (Valgrind)، وماذا تقول القاعدتان.
import glob, json, os, re, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import checker
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
ENV = dict(os.environ, PYTHONPATH=os.path.dirname(ROOT), PYTHONDONTWRITEBYTECODE="1")
out = {}
for path in sorted(glob.glob(os.path.join(HERE, "unsafe", "*.me"))):
    name = os.path.basename(path)[:-3]
    row = out[name] = {"what": open(path, encoding="utf-8").readline().strip("/ \n")}
    p = subprocess.run([sys.executable, "-m", "my_compiler", "--check", path], capture_output=True, text=True, env=ENV)
    row["today"] = (re.findall(r"E\d{4}", p.stderr) or ["accepted"])[0]
    r = subprocess.run([sys.executable, "-m", "my_compiler", "run", path], capture_output=True, text=True, env=ENV)
    row["tracker"] = (re.findall(r"E\d{4}", r.stderr) or ["silent"])[0] if row["today"] == "accepted" else ""
    if row["today"] == "accepted":
        with tempfile.TemporaryDirectory() as t:
            exe = os.path.join(t, "x")
            subprocess.run([sys.executable, "-m", "my_compiler", "build", path, "-o", exe, "--dynamic", "-O0"], capture_output=True, env=ENV)
            v = subprocess.run(["valgrind", "--leak-check=full", "--show-leak-kinds=all", exe], capture_output=True, text=True)
            bad = len(re.findall(r"Invalid (?:read|write|free)", v.stderr))
            lost = re.search(r"in use at exit: ([\d,]+) bytes", v.stderr)
            row["built"] = f"{bad} invalid" if bad else "exit 3" if v.returncode == 3 else "no invalid access"
            row["lost"] = lost.group(1) if lost else "0"
    try:
        c, _, _ = checker.analyse(path)
    except (checker.CompilationFailed, checker.CompilerError):
        c = checker.Checker.__new__(checker.Checker)
        c.found = [("AB", "today", 0, "", "")]
    for rule in "AB":
        row[rule] = sorted({i[1] for i in c.found if i[0] in (rule, "AB")})
    print(name, json.dumps(row, ensure_ascii=False))
json.dump(out, open(os.path.join(HERE, "results", "unsafe.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
