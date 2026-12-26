# زمن وذروة ذاكرة: مجمّع اليوم، ونموذج التحرير التلقائي، وملفات 0.6.0 (عدّ مراجع) إن وُجدت. وسيط 7 جولات متناوبة.
import json, os, resource, statistics, subprocess, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
ENV = dict(os.environ, PYTHONPATH=os.path.dirname(ROOT), PYTHONDONTWRITEBYTECODE="1")
OLD = sys.argv[1] if len(sys.argv) > 1 else None
B, X = os.path.join(ROOT, "bench"), os.path.join(HERE, "bench")
CASES = [("1_loop", B, B), ("2_fib", B, B), ("3_nbody", B, B), ("4_sieve", B, B), ("5_strings", B, B), ("6_dict", B, B),
         ("7_orbit", B, None), ("7_orbit_own", X, X), ("8_temporaries", X, X), ("9_records", X, X)]
OLDS = {"5_strings": "5_نصوص", "6_dict": "6_قاموس", "7_orbit": "7_مدار", "7_orbit_own": "7_مدار"}

def once(exe):
    start = time.perf_counter()
    pid = os.posix_spawn(exe, [exe], os.environ, file_actions=[(os.POSIX_SPAWN_OPEN, 1, "/dev/null", os.O_WRONLY, 0)])
    _, status, usage = os.wait4(pid, 0)
    return time.perf_counter() - start, usage.ru_maxrss / 1024, status

out = {}
with tempfile.TemporaryDirectory(dir=os.environ.get("CLAUDE_JOB_DIR")) as tmp:
    for name, folder, own in CASES:
        exes = {}
        src = os.path.join(folder, name + ".me")
        for label, cmd in (("today", ["-m", "my_compiler"]), ("own", [os.path.join(HERE, "owned.py")]), ("own_rc", [os.path.join(HERE, "owned.py")])):
            if label != "today" and own is None:
                continue
            exe = os.path.join(tmp, label + name)
            subprocess.run([sys.executable, *cmd, "build", src, "-o", exe], env=dict(ENV, OWNED_RC="1" if label == "own_rc" else "0"), check=True, stdout=subprocess.DEVNULL, cwd=os.path.dirname(ROOT))
            exes[label] = exe
        if OLD and name in OLDS:
            exes["rc06"] = os.path.join(OLD, OLDS[name])
        texts = {k: subprocess.run([e], capture_output=True).stdout for k, e in exes.items() if k != "rc06"}
        assert len(set(texts.values())) == 1, (name, texts)
        runs = {k: [] for k in exes}
        for _ in range(7):
            for k, e in exes.items():
                runs[k].append(once(e))
        out[name] = {k: {"s": round(statistics.median(r[0] for r in v), 4), "spread": round(statistics.pstdev(r[0] for r in v), 4),
                         "mb": round(max(r[1] for r in v), 1)} for k, v in runs.items()}
        print(name, os.getloadavg()[0], json.dumps(out[name]), flush=True)
json.dump(out, open(os.path.join(HERE, "results", "bench.json"), "w"), indent=1)
