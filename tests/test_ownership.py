# my_compiler/tests/test_ownership.py
"""
بذور المالك الواحد (0.21.0، tests/fuzz_own.py): كل برنامج يقبله المجمّع يطابق مرجعه بدلالة القيمة، ولا يبقى منه كتلة، ولا
وصول باطل فيه.

    OWN_SEEDS=0-299 python -m unittest my_compiler.tests.test_ownership        مدى أوسع
    OWN_VALGRIND=1      وكل بذرة تُبنى كذلك وتُشغَّل تحت Valgrind (البوابة)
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
PROTOTYPE = os.path.join(PROJECT_ROOT, "my_compiler", "docs", "experiments", "memory-2")
COMMAND = json.loads(os.environ.get("MEEM_COMMAND", "null")) or [sys.executable, os.path.join(PROTOTYPE, "owned.py")]
VALGRIND = os.environ.get("OWN_VALGRIND") == "1"
WORKERS = max(1, (os.cpu_count() or 1) * 3 // 4)
# أخطاء القاعدة نفسها (وغيرها، كاسم حُذف تعريفه، يُحذف كله معاً)
RULE = ()


def seeds():
    lo, _, hi = os.environ.get("OWN_SEEDS", "0-23").partition("-")
    return range(int(lo), int(hi or lo) + 1)


def rejected(text):
    """[(السطر، من القاعدة؟)] لما يرفضه المجمّع."""
    sys.path.insert(0, PROTOTYPE)
    import checker
    with tempfile.NamedTemporaryFile("w", suffix=".me", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        try:
            c = checker.Checker(f.name, text)
        except CompilationFailed as e:
            return [(x.line, False) for x in e.errors]
    c.check_b()
    return [(i[2], True) for i in c.found if i[0] == "B"]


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
        if "not freed" in err:
            return f"blocks left: {err[:600]}"
        if not VALGRIND:
            return None
        exe = os.path.join(tmp, "seed")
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
    return seed, program.meem(), check(program.meem(), program.expected())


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
