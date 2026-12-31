# my_compiler/tests/test_shapes.py
"""
بذور الأشكال (fuzz_shapes.py): كل برنامج يُشغَّل بالكاشف وتقريره، ثم يُبنى ويُشغَّل، وناتجه ناتج نموذج بايثون. وبرامج الوحدات تُفسَد (broken)
فيُحذف pub أو يُستعمل خاص: كل نسخة منها يجب أن تُرفض.

    SHAPE_SEEDS=0-499 LIFE_VALGRIND=1 python -m unittest my_compiler.tests.test_shapes
"""
import os
import random
import tempfile
import unittest
from concurrent.futures import ProcessPoolExecutor

from ..diagnostics import CompilationFailed, CompilerError
from ..modules import load_program
from ..semantic_analyzer import SemanticAnalyzer
from .fuzz_shapes import broken, program
from .shard import mine
from .test_lifetime import COMMAND, VALGRIND, WORKERS, run


def seeds():
    lo, _, hi = os.environ.get("SHAPE_SEEDS", "0-20").partition("-")
    return range(int(lo), int(hi or lo) + 1)


def refused(files, tmp):
    for name, text in files.items():
        with open(os.path.join(tmp, name), "w", encoding="utf-8") as f:
            f.write(text)
    path, text = os.path.join(tmp, "main.me"), files["main.me"]
    try:
        return bool(SemanticAnalyzer(text).analyze_program(load_program(path, text))[0])
    except (CompilationFailed, CompilerError):
        return True


def one(seed):
    files, want = program(seed)
    if len(files) > 1:
        r = random.Random(seed)
        for what, spoiled in broken(files, r):
            with tempfile.TemporaryDirectory(prefix="meem-shape-") as tmp:
                if not refused(spoiled, tmp):
                    return seed, f"it must be refused: {what}", spoiled
    with tempfile.TemporaryDirectory(prefix="meem-shape-") as tmp:
        for name, text in files.items():
            with open(os.path.join(tmp, name), "w", encoding="utf-8") as f:
                f.write(text)
        path, exe = os.path.join(tmp, "main.me"), os.path.join(tmp, "main")
        for name in files:
            if name != "main.me":
                code, out, err = run([*COMMAND, "--check", "--library", os.path.join(tmp, name)], tmp)
                if code != 0:
                    return seed, f"--check --library {name}: {err[:600]}", files
        code, out, err = run([*COMMAND, "run", path, "--debug-mem"], tmp)
        if (code, out) != (0, want):
            return seed, f"run: exit {code}: {err[:600]}\n{difference(out, want)}", files
        if "[memory]" in err:
            return seed, f"blocks left: {err[:600]}", files
        code, out, err = run([*COMMAND, "build", path, "-o", exe, *(["--dynamic", "-O0"] if VALGRIND else [])], tmp)
        if code != 0:
            return seed, f"build: {err[:600]}", files
        code, out, err = run(["valgrind", "-q", "--error-exitcode=99", "--leak-check=no", exe] if VALGRIND else [exe], tmp, 300)
        if (code, out) != (0, want):
            return seed, f"built: exit {code}: {err[:600]}\n{difference(out, want)}", files
    return seed, None, files


def difference(out, want):
    for i, (a, b) in enumerate(zip(out.split("\n"), want.split("\n"))):
        if a != b:
            return f"line {i + 1}: {a!r}, not {b!r}"
    return "the length differs"


class ShapeSeedTests(unittest.TestCase):
    maxDiff = None

    def test_composite_keys_shared_texts_and_equal_names(self):
        with ProcessPoolExecutor(WORKERS) as pool:
            results = list(pool.map(one, mine("بذور الأشكال", seeds())))
        for seed, problem, files in results:
            with self.subTest(seed=seed):
                self.assertIsNone(problem, "\n".join(f"// {name}\n{text}" for name, text in files.items()) if problem else "")


if __name__ == "__main__":
    unittest.main()
