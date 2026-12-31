# my_compiler/tests/test_lifetime.py
"""
بذور نموذج الذاكرة 3 (tests/fuzz_life.py):
  * كل برنامج صحيح يُقبل، وناتجه ناتج المرجع في run وbuild، ولا تبقى كتلة: ما لم يُكتب له free يحرّره المجمّع على كل طريق.
  * ونسخ منه أُفسد فيها try أو iferr (broken) يجب أن تُرفض كلها.
  * وكل نسخة مفسَدة منه يقبلها المجمّع لا تستعمل ما نُقل أو حُرّر (المرجع يرفع Dead)، ولا تترك كتلة، وناتجها ناتج المرجع.

    LIFE_SEEDS=0-499 LIFE_SPOILS=6 python -m unittest my_compiler.tests.test_lifetime
    LIFE_VALGRIND=1      والملف المبني تحت Valgrind
"""
import json
import os
import random
import signal
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ProcessPoolExecutor

from ..diagnostics import CompilationFailed, CompilerError
from ..modules import load_program
from ..semantic_analyzer import SemanticAnalyzer
from .fuzz_life import Life
from .shard import mine

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
COMMAND = json.loads(os.environ.get("MEEM_COMMAND", "null")) or [sys.executable, "-m", "my_compiler"]
SPOILS = int(os.environ.get("LIFE_SPOILS", "4"))
VALGRIND = os.environ.get("LIFE_VALGRIND") == "1"
WORKERS = int(os.environ.get("LIFE_WORKERS") or max(1, (os.cpu_count() or 1) * 3 // 4))


def seeds():
    lo, _, hi = os.environ.get("LIFE_SEEDS", "0-23").partition("-")
    return range(int(lo), int(hi or lo) + 1)


def errors_of(text):
    try:
        return SemanticAnalyzer(text).analyze_program(load_program("seed.me", text))[0]
    except CompilationFailed as e:
        return e.errors
    except CompilerError as e:
        return [e]


def run(command, cwd, timeout=120):
    env = dict(os.environ, PYTHONPATH=PROJECT_ROOT, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    p = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, cwd=cwd, env=env, timeout=timeout)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def behaves(text, want):
    """سبب فشل برنامج مقبول، أو None: run بالكاشف وتقريره، ثم build."""
    with tempfile.TemporaryDirectory(prefix="meem-life-") as tmp:
        path, exe = os.path.join(tmp, "seed.me"), os.path.join(tmp, "seed")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        code, out, err = run([*COMMAND, "run", path, "--debug-mem"], tmp)
        if (code, out) != (0, want):
            return f"run: exit {code}, the output {'matches' if out == want else 'differs'}: {err[:500]}"
        if "[memory]" in err:
            return f"blocks left: {err[:500]}"
        code, out, err = run([*COMMAND, "build", path, "-o", exe, *(["--dynamic", "-O0"] if VALGRIND else [])], tmp)
        if code != 0:
            return f"build: {err[:500]}"
        code, out, err = run(["valgrind", "-q", "--error-exitcode=99", "--leak-check=no", exe] if VALGRIND else [exe], tmp, 300)
        return None if (code, out) == (0, want) else f"build: exit {code}: {err[:500]}"


def reference(program):
    """(الناتج، None) أو (None، سبب). Dead: استعمال ما نُقل؛ وغيره برنامج لا معنى له (اسم حُذف تعريفه)."""
    def stop(_signal, _frame):
        raise TimeoutError("endless")
    signal.signal(signal.SIGPROF, stop)
    signal.setitimer(signal.ITIMER_PROF, 3)    # زمن المعالج: جهاز مشغول لا يغيّر الحكم
    #                    # جملة العدّاد حُذفت من «loop:»: لا نهاية له
    try:
        return program.expected(), None
    except Exception as e:                                          # noqa: BLE001
        return None, "dead" if type(e).__name__ == "Dead" else f"{type(e).__name__}: {e}"
    finally:
        signal.setitimer(signal.ITIMER_PROF, 0)


def one(seed):
    """[(أي نسخة، نص البرنامج، سبب الفشل)] لما فشل، وعدد ما قُبل من المفسَد."""
    sys.setrecursionlimit(20000)
    program, bad, taken = Life(seed), [], 0
    text, want = program.write()[0], reference(program)
    errors = errors_of(text)
    if want[0] is None:
        bad.append(("reference", text, want[1]))
    elif errors:
        bad.append(("refused", text, f"line {errors[0].line}: {errors[0].id} {errors[0].message}"))
    else:
        problem = behaves(text, want[0])
        if problem:
            bad.append(("correct", text, problem))
    if not errors:
        copies = program.broken()
        for what, text in random.Random(seed).sample(copies, min(len(copies), 4)):
            if not errors_of(text):
                bad.append((f"not refused: {what}", text, "it must be refused"))
    for k in range(SPOILS):
        program, r = Life(seed), random.Random(seed * 1000 + k)
        for _ in range(r.randint(1, 3)):
            program.spoil(r)
        text = program.write()[0]
        if errors_of(text):
            continue
        taken += 1
        got, why = reference(program)
        if got is None and why != "dead":
            continue
        problem = "it uses a value that moved or was freed" if got is None else behaves(text, got)
        if problem:
            bad.append((f"spoiled {k}", text, problem))
    return seed, bad, taken


class LifetimeSeedTests(unittest.TestCase):
    def test_what_is_accepted_is_safe_and_what_is_correct_is_accepted(self):
        with ProcessPoolExecutor(WORKERS) as pool:
            results = list(pool.map(one, mine("بذور العمر", seeds())))
        for seed, bad, _taken in results:
            for which, text, problem in bad:
                with self.subTest(seed=seed, which=which):
                    kept = os.path.join(tempfile.gettempdir(), f"meem-life-{seed}-{which.replace(' ', '-').replace(':', '')}.me")
                    with open(kept, "w", encoding="utf-8") as f:
                        f.write(text)
                    self.fail(f"seed {seed}, {which} ({kept}): {problem}")
        # المفسَد لا يُرفض كله: ما يُقبل منه هو ما يفحص الفحص
        self.assertGreater(sum(t for _s, _b, t in results), len(results) // 8)


if __name__ == "__main__":
    unittest.main()
