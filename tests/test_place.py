# my_compiler/tests/test_place.py
"""
بذور أسماء الأماكن (tests/fuzz_place.py، docs/design-name-in-place.md):
  * برنامج لا يغيّر أصل اسم سيُستعمل يُقبل، وناتجه ناتج المرجع في run --debug-mem وbuild، ولا تبقى كتلة.
  * ونسخ منه يتغير فيها الأصل قبل استعمال الاسم تُرفض كلها.
  * وبرنامج بلا عناية إن قُبل فلا يستعمل فيه اسم ذهب ما يشير إليه.

    PLACE_SEEDS=0-499 python -m unittest my_compiler.tests.test_place
    PLACE_VALGRIND=1      والملف المبني تحت Valgrind
"""
import os
import random
import sys
import tempfile
import unittest
from concurrent.futures import ProcessPoolExecutor

from .fuzz_place import Dead, Program
from .shard import mine
from .test_lifetime import COMMAND, WORKERS, errors_of, run

VALGRIND = os.environ.get("PLACE_VALGRIND") == "1"


def seeds():
    lo, _, hi = os.environ.get("PLACE_SEEDS", "0-23").partition("-")
    return range(int(lo), int(hi or lo) + 1)


def behaves(text, want):
    with tempfile.TemporaryDirectory(prefix="meem-place-") as tmp:
        path, exe = os.path.join(tmp, "seed.me"), os.path.join(tmp, "seed")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        code, out, err = run([*COMMAND, "run", path, "--debug-mem"], tmp)
        if (out, code) != want:
            return f"run: exit {code}, the output {'matches' if out == want[0] else 'differs'}: {err[:500]}"
        if "[memory]" in err and code == 0:
            return f"blocks left: {err[:500]}"
        code, out, err = run([*COMMAND, "build", path, "-o", exe, *(["--dynamic", "-O0"] if VALGRIND else [])], tmp)
        if code != 0:
            return f"build: {err[:500]}"
        code, out, err = run(["valgrind", "-q", "--error-exitcode=99", "--leak-check=no", exe] if VALGRIND else [exe], tmp, 300)
        return None if (out, code) == want else f"build: exit {code}: {err[:500]}"


def reference(program):
    try:
        return program.expected()
    except Dead:
        return None


def one(seed):
    """[(أي نسخة، النص، السبب)]، وكم قُبل بلا عناية، وكم نسخة مفسَدة جُرّبت."""
    bad, taken, spoiled = [], 0, 0
    careful = Program(seed)
    text, want = careful.write(), reference(careful)
    errors = errors_of(text)
    if want is None or errors:
        bad.append(("refused", text, f"line {errors[0].line}: {errors[0].id} {errors[0].message}" if errors else "the reference says Dead"))
    else:
        problem = behaves(text, want)
        if problem:
            bad.append(("careful", text, problem))
        for what, text in careful.broken(random.Random(seed), 6):
            spoiled += 1
            if not errors_of(text):
                bad.append((f"not refused: {what}", text, "the origin changes before a use of the name"))
    for k in range(3):
        wild = Program(seed * 10 + k, careful=False, size=7)
        text = wild.write()
        if errors_of(text):
            continue
        taken += 1
        want = reference(wild)
        problem = "a name is used after its origin changed" if want is None else behaves(text, want)
        if problem:
            bad.append(("wild", text, problem))
    return seed, bad, taken, spoiled


class PlaceSeedTests(unittest.TestCase):
    def test_names_in_place_match_the_reference_or_are_refused(self):
        failures, taken, spoiled = [], 0, 0
        with ProcessPoolExecutor(max_workers=WORKERS) as pool:
            for seed, bad, wild, broken in pool.map(one, mine("place_seeds", seeds())):
                taken, spoiled = taken + wild, spoiled + broken
                failures += [f"seed {seed} ({what}): {why}\n{text if len(failures) < 3 else ''}" for what, text, why in bad]
        print(f"{taken} careless programs accepted, {spoiled} spoiled copies refused", file=sys.stderr) if os.environ.get("PLACE_SEEDS") else None
        self.assertEqual(failures[:5], [], f"{len(failures)} failures")
