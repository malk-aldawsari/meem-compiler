# my_compiler/tests/test_ownership.py
"""
بذور المالك الواحد (0.21.0، tests/fuzz_own.py): كل برنامج يقبله المجمّع يطابق مرجعه بدلالة القيمة، ولا يبقى منه كتلة، ولا
وصول باطل فيه.

    OWN_SEEDS=0-299 python -m unittest my_compiler.tests.test_ownership        مدى أوسع
    كل بذرة تُشغَّل بالكاشف، ثم تُبنى وتُشغَّل ملفاً.
    OWN_VALGRIND=1      وتُشغَّل كذلك تحت Valgrind (البوابة)
    MEEM_COMMAND='["/path/meem"]'      بحزمة بدل مجمّع الشجرة (الفحص يبقى بالشجرة)
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ProcessPoolExecutor

from ..diagnostics import CompilationFailed, CompilerError
from ..modules import load_program
from ..semantic_analyzer import SemanticAnalyzer
from .fuzz_own import OwnProgram

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
COMMAND = json.loads(os.environ.get("MEEM_COMMAND", "null")) or [sys.executable, "-m", "my_compiler"]
VALGRIND = os.environ.get("OWN_VALGRIND") == "1"
WORKERS = max(1, (os.cpu_count() or 1) * 3 // 4)
# أخطاء القاعدة نفسها (وغيرها، كاسم حُذف تعريفه، يُحذف كله معاً)
RULE = {f"E{n:04d}" for n in range(588, 604)}


def seeds():
    lo, _, hi = os.environ.get("OWN_SEEDS", "0-23").partition("-")
    return range(int(lo), int(hi or lo) + 1)


def rejected(text):
    """[(السطر، من القاعدة؟)] لما يرفضه المجمّع."""
    try:
        errors, _warnings = SemanticAnalyzer(text).analyze_program(load_program("seed.me", text))
    except CompilationFailed as e:
        errors = e.errors
    except CompilerError as e:
        errors = [e]
    return [(e.line, e.id in RULE) for e in errors]


def run(command, cwd, timeout=120):
    env = dict(os.environ, PYTHONPATH=PROJECT_ROOT, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    p = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, cwd=cwd, env=env, timeout=timeout)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def check(text, want):
    """سبب فشل برنامج مقبول، أو None."""
    with tempfile.TemporaryDirectory(prefix="meem-own-") as tmp:
        path = os.path.join(tmp, "seed.me")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        code, out, err = run([*COMMAND, "run", path, "--debug-mem"], tmp)
        if (code, out) != (0, want):
            return f"exit {code}, the output {'matches' if out == want else 'differs'}: {err[:600]}"
        if "blocks not freed" in err or "slots not freed" in err:
            return f"blocks left: {err[:600]}"
        exe = os.path.join(tmp, "seed")         # والملف المبني دائماً: لا كاشف فيه، فما أفلت منه يظهر هنا (0.21.2)
        code, out, err = run([*COMMAND, "build", path, "-o", exe, "--dynamic"], tmp)
        if code != 0:
            return f"the build failed: {err[:600]}"
        code, out, err = run([exe], tmp)
        if (code, out) != (0, want):
            return f"built, exit {code}, the output {'matches' if out == want else 'differs'}: {err[:600]}"
        if not VALGRIND:
            return None
        code, out, err = run([*COMMAND, "build", path, "-o", exe, "--dynamic", "-O0"], tmp)
        if code != 0:
            return f"the build failed: {err[:600]}"
        code, out, err = run(["valgrind", "-q", "--error-exitcode=99", "--leak-check=no", exe], tmp, 300)
        return None if (code, out) == (0, want) else f"valgrind, exit {code}: {err[:800]}"


def one(seed):
    """(البذرة، نص البرنامج المقبول، سبب الفشل أو None). في عملية مستقلة."""
    sys.setrecursionlimit(20000)
    program = OwnProgram(seed)
    if program.repair(rejected) is None:
        return seed, program.meem(), "the program could not be repaired"
    while True:
        try:
            want = program.expected()
            break
        except UnboundLocalError as e:      # اسم في حلقة قد لا تدور: لا قيمة له يُتفق عليها
            if not program.forget(e.name or str(e).split("'")[1]) or program.repair(rejected) is None:
                return seed, program.meem(), f"no reference: {e}"
    return seed, program.meem(), check(program.meem(), want)


class OwnershipSeedTests(unittest.TestCase):
    def test_every_accepted_program_matches_value_semantics_and_leaves_nothing(self):
        with ProcessPoolExecutor(WORKERS) as pool:
            results = list(pool.map(one, seeds()))
        for seed, text, problem in results:
            with self.subTest(seed=seed):
                if problem:
                    kept = os.path.join(tempfile.gettempdir(), f"meem-own-seed-{seed}.me")
                    with open(kept, "w", encoding="utf-8") as f:
                        f.write(text)
                    self.fail(f"seed {seed} ({kept}): {problem}")
        # البذور لا تفقد معناها: بقي في البرنامج المقبول ما يكفي
        lines = sum(text.count("\n") for _s, text, _p in results)
        self.assertGreater(lines / len(results), 60)


if __name__ == "__main__":
    unittest.main()
