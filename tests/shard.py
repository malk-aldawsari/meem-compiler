# my_compiler/tests/shard.py
"""
جزء من الاختبارات في عملية مستقلة، ونتيجته ملف JSON تجمعه البوابة (scripts/gate.py):

    python -m my_compiler.tests.shard [--part 0/4] [--out نتيجة.json] [--list] test_golden test_docs.DocumentationExampleTests ...

كل هدف وحدة أو صنف أو اختبار باسمه تحت my_compiler.tests. ‎--part i/n‎ يأخذ من قائمتها الواحد كل n (بالترتيب، فالأجزاء تغطي الكل بلا تكرار).
والاختبار الواحد الطويل يقسم عمله بنفسه بـ mine(...)، ومتغيره MEEM_PART؛ وما أخذه يُسجَّل في items فتتحقق البوابة أن الأجزاء غطّته كله.
"""
import argparse
import importlib
import json
import os
import sys
import time
import unittest

ITEMS = {}          # اسم المجموعة -> {"all": كل عناصرها، "mine": ما أخذه هذا الجزء}


def part():
    """(رقم الجزء، عدد الأجزاء) من MEEM_PART؛ وبلا ذلك الكل."""
    i, _, n = os.environ.get("MEEM_PART", "0/1").partition("/")
    return int(i), int(n)


def mine(group, items, key=str):
    """نصيب هذا الجزء من عناصر اختبار واحد طويل، ويُسجَّل. group: اسم ثابت لها."""
    items = list(items)
    i, n = part()
    taken = items[i::n]
    ITEMS[group] = {"all": [key(x) for x in items], "mine": [key(x) for x in taken]}
    return taken


def flatten(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from flatten(test)
        else:
            yield test


def collect(targets):
    """اختبارات الأهداف بترتيب ثابت."""
    loader, found = unittest.defaultTestLoader, []
    for target in targets:
        module, _, rest = target.partition(".")
        loaded = importlib.import_module(f"my_compiler.tests.{module}")
        found += flatten(loader.loadTestsFromName(rest, loaded) if rest else loader.loadTestsFromModule(loaded))
    if loader.errors:
        raise SystemExit("\n".join(loader.errors))
    return found


class Result(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.ran, self.seconds = [], {}

    def startTest(self, test):
        self.ran.append(test.id())
        self.started = time.time()
        super().startTest(test)

    def stopTest(self, test):
        self.seconds[test.id()] = round(time.time() - self.started, 2)
        super().stopTest(test)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--part", default="0/1")
    parser.add_argument("--out")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("targets", nargs="+")
    options = parser.parse_args()
    tests = collect(options.targets)
    ids = [t.id() for t in tests]
    if options.list:
        print(json.dumps(ids))
        return 0
    i, n = (int(x) for x in options.part.split("/"))
    chosen = tests[i::n]
    result = unittest.TextTestRunner(resultclass=Result).run(unittest.TestSuite(chosen))
    ok = result.wasSuccessful() and len(result.ran) == len(chosen)
    if options.out:
        with open(options.out + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"ok": ok, "ran": result.ran, "skipped": [[t.id(), why] for t, why in result.skipped],
                       "failed": [t.id() for t, _text in result.failures + result.errors],
                       "items": ITEMS, "seconds": result.seconds}, f, ensure_ascii=False)
        os.replace(options.out + ".tmp", options.out)
    return 0 if ok else 1


if __name__ == "__main__":
    # الوحدة نفسها التي تستوردها الاختبارات (from .shard import mine)، لا نسخة __main__ أخرى منها
    from my_compiler.tests import shard
    sys.exit(shard.main())
