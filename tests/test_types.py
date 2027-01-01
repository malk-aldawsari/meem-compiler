# my_compiler/tests/test_types.py
"""
بذور الأنواع المتداخلة (fuzz_types.py): كل برنامج يُقبل في الفحص، ويُولَّد كوده ويصح، وناتجه ناتج النموذج، ولا تبقى كتلة. ونوع يسكن نفسه يُرفض
في الفحص لا في البناء.

    TYPE_SEEDS=0-499 python -m unittest my_compiler.tests.test_types
"""
import os
import tempfile
import unittest
from concurrent.futures import ProcessPoolExecutor

from .fuzz_types import broken, plain, program
from .shard import mine
from .test_lifetime import COMMAND, WORKERS, errors_of, run


def seeds():
    lo, _, hi = os.environ.get("TYPE_SEEDS", "0-99").partition("-")
    return range(int(lo), int(hi or lo) + 1)


def one(seed):
    for text in broken(seed):
        errors = errors_of(text)
        if not any("holds itself" in e.message or "does not name itself" in e.message for e in errors):
            return seed, f"a type that holds itself must be refused, not: {[e.message for e in errors]}", text
    text, want = program(seed)
    errors = errors_of(text)
    if errors:
        return seed, f"refused: {errors[0].message} (line {errors[0].line})", text
    with tempfile.TemporaryDirectory(prefix="meem-types-") as tmp:
        path = os.path.join(tmp, "types.me")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        code, out, err = run([*COMMAND, "run", path, "--debug-mem"], tmp)
        out = plain(out)
        if (code, out) != (0, want):
            line = next((i for i, (a, b) in enumerate(zip(out.split("\n"), want.split("\n"))) if a != b), None)
            return seed, f"exit {code}: {err[:600]} line {line}: {out.split(chr(10))[line or 0]!r}, not {want.split(chr(10))[line or 0]!r}", text
        if "[memory]" in err:
            return seed, f"blocks left: {err[:600]}", text
    return seed, None, text


class TypeSeedTests(unittest.TestCase):
    maxDiff = None

    def test_what_the_check_accepts_is_built(self):
        with ProcessPoolExecutor(WORKERS) as pool:
            results = list(pool.map(one, mine("بذور الأنواع", seeds())))
        for seed, problem, text in results:
            with self.subTest(seed=seed):
                self.assertIsNone(problem, text)


if __name__ == "__main__":
    unittest.main()
