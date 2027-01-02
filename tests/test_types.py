# my_compiler/tests/test_types.py
"""
بذور الأنواع المتداخلة (fuzz_types.py): كل برنامج يُقبل في الفحص، ويُولَّد كوده ويصح، وناتجه ناتج النموذج، ولا تبقى كتلة. ونوع يسكن نفسه يُرفض
في الفحص لا في البناء.

ووسيط من الحاوية نفسها (fuzz_own.py، 0.25.1): append(q, q[i]) وأخواتها لكل نوع عنصر ومكان، ثم برامج عشوائية منها. والقيم نفسها تكشف القراءة بعد
التحرير: run يملأ ما يُحرَّر بنمط.

    TYPE_SEEDS=0-499 python -m unittest my_compiler.tests.test_types
    OWN_VALGRIND=1       والملف المبني تحت Valgrind
"""
import os
import tempfile
import unittest
from concurrent.futures import ProcessPoolExecutor

from . import fuzz_own
from .fuzz_types import broken, plain, program
from .shard import mine
from .test_lifetime import COMMAND, WORKERS, errors_of, run


VALGRIND = os.environ.get("OWN_VALGRIND") == "1"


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


def own(item):
    """(الاسم، النص، الناتج المنتظر) ← (الاسم، سبب الفشل أو None، النص)"""
    name, text, want = item
    with tempfile.TemporaryDirectory(prefix="meem-own-") as tmp:
        path, exe = os.path.join(tmp, "own.me"), os.path.join(tmp, "own")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        code, out, err = run([*COMMAND, "run", path, "--debug-mem"], tmp)
        if (code, out) != (0, want) or "[memory]" in err:
            line = next(((a, b) for a, b in zip(out.split("\n"), want.split("\n")) if a != b), None)
            return name, f"exit {code}: {err[:600]} {line and f'{line[0]!r}, not {line[1]!r}'}", text
        if VALGRIND:
            run([*COMMAND, "build", path, "-o", exe], tmp)
            code, out, err = run(["valgrind", "-q", "--error-exitcode=99", "--leak-check=no", exe], tmp, 300)
            if (code, out) != (0, want):
                return name, f"valgrind: exit {code}: {err[:600]}", text
    return name, None, text


class OwnItemTests(unittest.TestCase):
    maxDiff = None

    def check_all(self, works):
        """works: [(الاسم، العمل)]."""
        with ProcessPoolExecutor(WORKERS) as pool:
            items = [(name, work.text(), work.expected()) for name, work in works]
            failed = [(name, problem, text) for name, problem, text in pool.map(own, items) if problem]
        self.assertEqual([f"{name}: {problem}" for name, problem, _t in failed[:20]], [], f"{len(failed)} failed, the first is:\n{failed[0][2] if failed else ''}")

    def test_every_operation_with_an_item_of_its_own_container(self):
        self.check_all(mine("وسيط من الحاوية نفسها", list(fuzz_own.every()), key=lambda item: item[0]))

    def test_random_programs_of_them(self):
        self.check_all([(f"seed {s}", fuzz_own.program(s)) for s in mine("بذور الوسيط من الحاوية نفسها", seeds())])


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
