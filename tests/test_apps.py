# my_compiler/tests/test_apps.py
"""
البرامج الكاملة في examples/apps (0.21.1): جلسة لكل منها، تُقارن بمخرجها المسجَّل في tests/apps، ويُشترط ألا يبلّغ الكاشف بشيء
(لا خطأ ذاكرة ولا كتلة باقية)، وأن يطابق الملفُ المبني التشغيلَ المباشر. ومحلل JSON يُقارن بمحلل بايثون على وثائق عشوائية.

    UPDATE_GOLDEN=1 python -m unittest my_compiler.tests.test_apps        بعد تغيير مقصود
"""
import json
import math
import os
import random
import re
import subprocess
import sys
import tempfile
import unittest

from .. import build

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(os.path.dirname(TESTS_DIR))
APPS = os.path.join(os.path.dirname(TESTS_DIR), "examples", "apps")
EXPECTED = os.path.join(TESTS_DIR, "apps")
UPDATE = os.environ.get("UPDATE_GOLDEN") == "1"
COMMAND = json.loads(os.environ.get("MEEM_COMMAND", "null")) or [sys.executable, "-m", "my_compiler"]
SOURCES = {"json": "json/json.me", "tasks": "tasks/tasks.me", "game": "game/keeper.me"}

DOCUMENT = """{"name": "Meem \\u0645\\u064a\\u0645", "n": [1, -2.5, 1e3, 12345678901234567890], "ok": true, "none": null,
 "deep": {"b": {}, "a": [], "users": [{"name": "Ali\\n"}]}}
"""
BROKEN = ['{"a" 1}', "[1,]", "[1 2]", '{"a":1,"a":2}', "01", '"abc', "[tru]", "1.", "1e", "-", "", "[1] x", '"\\q"', '"\\u12"', '"\\ud83d"',
          '"a\tb"', "[" * 600, "1e999", '{"a":1', "\n\n  }"]
SESSIONS = {
    # (الوسائط، الدخل القياسي)
    "json": [(["data.json"], ""), (["data.json", "--compact", "--sort"], ""), (["data.json", "--indent", "4", "--get", "deep.users[0]"], ""),
             (["data.json", "--stats"], ""), (["data.json", "--get", "deep.users[3]"], ""), (["data.json", "--get", "deep.zz"], ""),
             (["data.json", "--get", "ok.x"], ""), (["data.json", "--indent", "x"], ""), (["data.json", "--what"], ""), ([], ""),
             (["missing.json"], "")] + [(["-", "--compact"], text) for text in BROKEN],
    "tasks": [(["add", "write the report", "--due", "2027-01-03", "--high", "--tag", "work"], ""),
              (["add", "buy", "milk", "--due", "today", "--tag", "Home"], ""), (["add", "call Ali", "--due", "friday", "--low"], ""),
              (["add", "x", "--due", "2027-02-30"], ""), (["list"], ""), (["done", "2"], ""), (["list", "--all"], ""),
              (["edit", "3", "call", "Ali", "now", "--due", "+2", "--normal"], ""), (["list", "#work"], ""), (["remove", "1", "9"], ""),
              ([], 'list\nadd "a  b" --due 2024-02-29 --tag x,y\nadd "back\\slash"\nstats\nopen 2\ndone 1 4\nclean\nfrob\n"x\n\nhelp\nquit\n'),
              (["list"], ""), (["remove", "2"], "")],
    "game": [(["--seed", "8", "--plain"], None), (["--seed", "3"], "5\nw 4\nx\n99\n\nq\n"), (["--what"], "")],
}


def run(command, cwd, stdin):
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONPATH=PROJECT_ROOT, TASKS_TODAY="2026-12-28")
    env.pop("TASKS_FILE", None)
    p = subprocess.run(command, input=stdin.encode("utf-8"), capture_output=True, cwd=cwd, env=env, timeout=120)
    return p.returncode, p.stdout.decode("utf-8"), p.stderr.decode("utf-8")


def transcript(app, start, session=None):
    """كل نداءات الجلسة في مجلد واحد، ثم ما بقي فيه من ملفات."""
    out = []
    with tempfile.TemporaryDirectory(prefix="meem-app-") as tmp:
        if app == "json":
            with open(os.path.join(tmp, "data.json"), "w", encoding="utf-8") as f:
                f.write(DOCUMENT)
        for args, stdin in session or SESSIONS[app]:
            if stdin is None:
                with open(os.path.join(EXPECTED, app + "_night.in"), encoding="utf-8") as f:
                    stdin = f.read()
            code, text, err = run([*start, *args], tmp, stdin)
            out.append(f"$ {app} {' '.join(args)}\n{text}" + (f"--- stderr ---\n{err}" if err else "") + (f"--- exit: {code} ---\n" if code else ""))
        saved = os.path.join(tmp, "tasks.txt")
        if os.path.exists(saved):
            with open(saved, encoding="utf-8") as f:
                out.append("--- tasks.txt ---\n" + f.read())
    return "".join(out)


class AppTests(unittest.TestCase):
    maxDiff = None

    def built(self, app, *flags):
        try:
            build.find_linker()
        except build.BuildError:
            self.skipTest("لا رابط")
        folder = tempfile.TemporaryDirectory(prefix="meem-app-build-")
        self.addCleanup(folder.cleanup)
        exe = os.path.join(folder.name, app)
        code, out, err = run([*COMMAND, "build", os.path.join(APPS, SOURCES[app]), "-o", exe, *flags], PROJECT_ROOT, "")
        self.assertEqual(code, 0, out + err)
        return exe

    def check(self, app):
        path = os.path.join(APPS, SOURCES[app])
        with open(path, encoding="utf-8") as f:
            source = f.read()
        self.assertNotRegex(source, r"(?m)^\s*danger\b")
        self.assertTrue(300 <= source.count("\n") <= 600, source.count("\n"))
        # بالكاشف وتقريره: كتلة باقية تظهر [memory] في الناتج. os.exit يخرج بلا تقرير، فتلك النداءات يحرسها الكاشف وحده
        direct = transcript(app, [self.built(app, "--debug-mem")])
        expected = os.path.join(EXPECTED, app + ".out")
        if UPDATE:
            with open(expected, "w", encoding="utf-8") as f:
                f.write(direct)
        with open(expected, encoding="utf-8") as f:
            self.assertEqual(f.read(), direct)
        self.assertNotIn("[memory]", direct)
        self.assertEqual(transcript(app, [self.built(app)]), direct)
        # والتشغيل المباشر كالمبني، ولا تحذير (--strict)
        first = transcript(app, [*COMMAND, "run", path, "--strict", "--"], SESSIONS[app][:1])
        self.assertTrue(direct.startswith(first.split("--- tasks.txt")[0]), first)

    def test_json(self):
        self.check("json")

    def test_tasks(self):
        self.check("tasks")

    def test_game(self):
        self.check("game")

    def test_json_agrees_with_python(self):
        exe, r = self.built("json"), random.Random(21)

        def text():
            return "".join(r.choice(["a", "b", " ", '"', "\\", "\n", "\t", "/", "é", "م", "😀", "\x01"]) for _ in range(r.randrange(8)))

        def make(depth):
            kind = r.randrange(8 if depth else 6)
            if kind > 5:
                return [make(depth - 1) for _ in range(r.randrange(5))] if kind == 6 else {text(): make(depth - 1) for _ in range(r.randrange(5))}
            return [None, True, r.randrange(-2**63, 2**63), r.choice([0.0, 1.5, 1e300, -2.5e-9, r.random()]), text(), False][kind]

        def same(a, b):
            if isinstance(a, float) or isinstance(b, float):
                return math.isclose(a, b, rel_tol=1e-15)
            if isinstance(a, list):
                return isinstance(b, list) and len(a) == len(b) and all(map(same, a, b))
            if isinstance(a, dict):
                return isinstance(b, dict) and list(a) == list(b) and all(same(a[k], b[k]) for k in a)
            return type(a) is type(b) and a == b
        for number in range(40):
            document = make(4)
            for flags in ([], ["--compact"]):
                code, out, err = run([exe, "-", *flags], PROJECT_ROOT, json.dumps(document, ensure_ascii=False))
                self.assertEqual((code, err), (0, ""), document)
                self.assertTrue(same(json.loads(out), document), (number, document, out))
        # ما يرفضه بايثون يُرفض (إلا المفتاح المكرر، فهو خطأ هنا وحده)
        for bad in BROKEN:
            code, _out, err = run([exe, "-"], PROJECT_ROOT, bad)
            self.assertEqual(code, 1, bad[:20])
            self.assertRegex(err, re.compile(r"^json: BadJson: line \d+, column \d+: "))


if __name__ == "__main__":
    unittest.main()
