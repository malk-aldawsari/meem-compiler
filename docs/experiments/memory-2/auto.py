# برامج بلا free: هل ترفضها القاعدة (ب)، أم يعطي التحرير التلقائي الناتج الصحيح بلا وصول باطل؟
import glob, os, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import checker
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
ENV = dict(os.environ, PYTHONPATH=os.path.dirname(ROOT), PYTHONDONTWRITEBYTECODE="1")
for path in sorted(glob.glob(os.path.join(HERE, "auto", "*.me"))):
    c, _, _ = checker.analyse(path)
    b = sorted({i[1] for i in c.found if i[0] in ("B", "AB")})
    today = subprocess.run([sys.executable, "-m", "my_compiler", "run", path], capture_output=True, text=True, env=ENV)
    own = subprocess.run([sys.executable, os.path.join(HERE, "owned.py"), "run", path, "--debug-mem"], capture_output=True, text=True, env=ENV)
    good = (today.returncode, today.stdout) == (own.returncode, own.stdout) and "not freed" not in own.stderr
    print(os.path.basename(path), "rejected:" + ",".join(b) if b else "accepted, " + ("right and clean" if good else "WRONG " + repr((own.returncode, own.stdout, own.stderr[:200]))))
