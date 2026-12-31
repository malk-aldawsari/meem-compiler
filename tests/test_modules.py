# my_compiler/tests/test_modules.py
"""
اختبارات الوحدات التي تحتاج بيئة (مجلدات مؤقتة ومتغيرات بيئة): مستويات البحث الأربعة عن الاسم غير
المقتبس، خطأ الاسم القياسي المكرَّر، --list-module، و --check --json (النسخة 2) لبرنامج متعدد الملفات.
بقية قواعد الوحدات في البرامج المرجعية tests/programs/متعدد/.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

from .sources import as_program

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class ModuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.project = self.path("project")
        self.standard = self.path("stdlike")
        self.shared = self.path("shared")
        for folder in (self.project, self.standard, self.shared):
            os.makedirs(folder)

    def tearDown(self):
        self.tmp.cleanup()

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def write(self, relative, text):
        target = self.path(*relative.split("/"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8") as f:
            f.write(as_program(text))        # 0.20.0 (البند 1): جمل المستوى الأعلى في main
        return target

    def run_compiler(self, *args, stdin=None, cwd=None, meem_path=None):
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONPATH=PROJECT_ROOT, MEEM_STDLIB=self.standard)
        env.pop("MEEM_PATH", None)
        if meem_path:
            env["MEEM_PATH"] = meem_path
        proc = subprocess.run(
            [sys.executable, "-m", "my_compiler.main", *args],
            input=(stdin or "").encode("utf-8"), capture_output=True, cwd=cwd or PROJECT_ROOT, env=env, timeout=60,
        )
        return proc.returncode, proc.stdout.decode("utf-8"), proc.stderr.decode("utf-8")

    @staticmethod
    def source(place):
        return f'pub func from_ayn() str:\n    return "{place}"\n'

    def test_unquoted_name_search_order(self):
        """مجلد الملف، ثم libraries/ في جذر المشروع، ثم MEEM_PATH، ثم المكتبة القياسية (0.24.0: كانت الأولى)."""
        main = self.write("project/main.me", 'import unit\nprint(unit.from_ayn())\n')
        self.write("shared/unit.me", self.source("MEEM_PATH"))

        code, _, err = self.run_compiler("run", main)
        self.assertEqual(code, 2)                           # لا شيء في المستويات الثلاثة الأولى ولا MEEM_PATH
        self.assertIn("the module 'unit' does not exist", err)
        self.assertIn("libraries/unit.me", err)

        code, out, _ = self.run_compiler("run", main, meem_path=self.shared)
        self.assertEqual((code, out), (0, "MEEM_PATH\n"))

        self.write("project/libraries/unit.me", self.source("libraries"))
        code, out, _ = self.run_compiler("run", main, meem_path=self.shared)
        self.assertEqual((code, out), (0, "libraries\n"))

        self.write("project/unit.me", self.source("مجلد الملف"))
        code, out, _ = self.run_compiler("run", main, meem_path=self.shared)
        self.assertEqual((code, out), (0, "مجلد الملف\n"))

    def test_the_programmers_file_wins_over_a_standard_module(self):
        """ملف المبرمج يغلب الوحدة القياسية بالاسم نفسه أينما كان، بلا تحذير (0.24.0): وحدة تُضاف إلى المكتبة لا تكسر برنامجاً مكتوباً."""
        main = self.write("project/main.me", 'import unit\nprint(unit.from_ayn())\n')
        self.write("stdlike/unit.me", self.source("stdlike"))
        self.assertEqual(self.run_compiler("run", main), (0, "stdlike\n", ""))
        for place in ("shared/unit.me", "project/libraries/unit.me", "project/unit.me"):
            self.write(place, self.source(place))
            self.assertEqual(self.run_compiler("run", main, meem_path=self.shared), (0, place + "\n", ""))
        quoted = self.write("project/quoted.me", 'import "unit"\nprint(unit.from_ayn())\n')
        self.assertEqual(self.run_compiler("run", quoted), (0, "project/unit.me\n", ""))

    def test_standard_modules_import_each_other_and_never_the_programmers_files(self):
        """outer وinner قياسيتان، والأولى تستورد الثانية؛ وعند المبرمج inner أخرى وjson: كلٌّ يصل إلى ما له."""
        self.write("stdlike/outer.me", "import inner\npub func deep() str:\n    return inner.from_ayn() + \"/outer\"\n")
        self.write("stdlike/inner.me", self.source("standard inner"))
        self.write("project/inner.me", "pub struct Same:\n    n i64\n" + self.source("my inner"))
        self.write("project/json.me", "import outer\npub func parse_it() str:\n    return outer.deep() + \"/json\"\n")
        main = self.write("project/main.me", "import json\nimport inner\nimport outer\nprint(inner.from_ayn(), outer.deep(), json.parse_it(), inner.Same(1))\n")
        want = "my inner standard inner/outer standard inner/outer/json Same { n: 1 }\n"
        self.assertEqual(self.run_compiler("run", main), (0, want, ""))
        exe = self.path("built")
        self.assertEqual(self.run_compiler("build", main, "-o", exe)[0], 0)
        self.assertEqual(subprocess.run([exe], capture_output=True, text=True).stdout, want)
        # ملف قياسي غير موجود: وحدة قياسية لا تأخذ ملف المبرمج بدله
        self.write("stdlike/outer.me", "import mine_only\npub func deep() str:\n    return mine_only.from_ayn()\n")
        self.write("project/mine_only.me", self.source("mine"))
        code, _, err = self.run_compiler("run", main)
        self.assertEqual(code, 2)
        self.assertIn("the module 'mine_only' does not exist", err)

    def test_a_file_named_as_a_real_standard_module_reaches_the_standard_one(self):
        """fs.me عند المبرمج فيه import fs: القياسية، ولا يستورد نفسه؛ وos.me فيه exit لا تنهي البرنامج في نظر المجمّع."""
        self.standard = os.path.join(PROJECT_ROOT, "my_compiler", "stdlib")
        self.write("project/fs.me", "import fs\npub func exists(path str) str:\n    if fs.file_exists(path):\n        return \"yes\"\n    return \"no\"\n")
        self.write("project/os.me", "pub func exit(n i64):\n    print(\"stayed\", n)\n")
        main = self.write("project/main.me", 'import fs\nimport os\nprint(fs.exists("/no/such"))\nos.exit(3)\nprint("after")\n')
        self.assertEqual(self.run_compiler("run", main), (0, "no\nstayed 3\nafter\n", ""))

    def test_library_search_is_relative_to_each_file(self):
        """ملف في مجلد sub يستورد جاره باسمه، ومكتبات/ تُحسب من جذر المشروع لا من مجلده."""
        main = self.write("project/main.me", 'import "sub/middle"\nprint(middle.describe())\n')
        self.write("project/sub/middle.me",
                   "import neighbor\n"
                   "import shared_unit\n"
                   "pub func describe() str:\n"
                   '    return neighbor.from_neighbor() + "+" + shared_unit.from_shared_unit()\n')
        self.write("project/sub/neighbor.me", 'pub func from_neighbor() str:\n    return "neighbor"\n')
        self.write("project/libraries/shared_unit.me", 'pub func from_shared_unit() str:\n    return "shared_unit"\n')
        code, out, _ = self.run_compiler("run", main)
        self.assertEqual((code, out), (0, "neighbor+shared_unit\n"))

    def test_check_json_names_the_file_of_each_diagnostic(self):
        main = self.write("project/main.me", 'import unit\nprint(unit.double(not_defined))\n')
        self.write("project/unit.me", 'func double(x i64) i64:\n    return x * 2\nodd = [1, 2\n')
        code, out, _ = self.run_compiler(main, "--check", "--json")
        result = json.loads(out)
        self.assertEqual((code, result["version"], result["file"], result["ok"]), (2, 4, "main.me", False))
        self.assertEqual([d["file"] for d in result["diagnostics"]], ["unit.me"])    # الخطأ النحوي في المستورَد

        self.write("project/unit.me", "pub func double(x i64) i64:\n    return x * 2\n")
        code, out, _ = self.run_compiler(main, "--check", "--json")
        result = json.loads(out)
        # السطر 4: الجملة داخل main بعد «import» والسطر الفارغ (0.20.0، البند 1)
        self.assertEqual([(d["file"], d["line"]) for d in result["diagnostics"]], [("main.me", 4)])

        # الفحص من الإدخال القياسي: الاستيراد يُحل نسبةً إلى مسار الاسم الممرَّر
        code, out, _ = self.run_compiler("--check", "--json", "--stdin", main,
                                         stdin=as_program('import unit\nprint(unit.double(4))\n'))
        result = json.loads(out)
        self.assertEqual((code, result["ok"], result["diagnostics"]), (0, True, []))

    def test_single_file_messages_keep_their_format(self):
        main = self.write("project/only.me", 'print(not_defined)\n')
        code, out, err = self.run_compiler("run", main)
        self.assertEqual((code, out), (2, ""))              # خطأ الترجمة على stderr، ولا شيء على stdout
        self.assertRegex(err, r"\[semantic error E\d{4}\] line 2:11 - ")     # داخل main منذ 0.20.0
        self.assertNotIn("whyd.m:", err)

    def test_list_module_describes_public_definitions(self):
        self.write("stdlike/geometry.me", (
            "/// نسبة محيط الدائرة إلى قطرها.\n"
            "pub const pi = 3.14159\n"
            "const sry = 1\n"
            "/// a point on the plane.\n"
            "pub struct point:\n"
            "    x f64\n"
            "    y f64 = 0\n"
            "/// مساحة الدائرة.\n"
            "/// مثال: area(1.0)  ←  3.14159\n"
            "pub func area(half_qtr f64) f64:\n"
            "    return pi * half_qtr * half_qtr\n"
            "func msaadh() i64:\n"
            "    return sry\n"
        ))
        code, out, _ = self.run_compiler("--list-module", "geometry", "--json", cwd=self.project)
        self.assertEqual(code, 0, out)
        info = json.loads(out)
        self.assertEqual((info["module"], info["standard"]), ("geometry", True))
        self.assertEqual([f["name"] for f in info["functions"]], ["area"])
        function = info["functions"][0]
        self.assertEqual(function["usage"], "area(half_qtr f64)")
        self.assertEqual((function["returns"], function["summary"]), ("f64", "مساحة الدائرة."))
        self.assertEqual(function["doc"][1], "مثال: area(1.0)  ←  3.14159")
        self.assertEqual([(c["name"], c["type"]) for c in info["constants"]], [("pi", "f64")])
        self.assertEqual([{k: f[k] for k in ("name", "type", "has_default")} for f in info["structs"][0]["fields"]], [
            {"name": "x", "type": "f64", "has_default": False},
            {"name": "y", "type": "f64", "has_default": True},
        ])

        code, out, _ = self.run_compiler("--list-module", "no_such", "--json", cwd=self.project)
        self.assertEqual(code, 2)
        self.assertIn("does not exist", out)

    def test_emit_ir_and_debug_mem_with_several_files(self):
        main = self.write("project/main.me", 'import unit\ndanger:\n    m = unit.slot(4)\n    print(deref(m) + unit.double(1))\n')
        self.write("project/unit.me",
                   "pub func double(x i64) i64:\n"
                   "    return x * 2\n"
                   "pub func slot(x i64) pointer[i64]:\n"
                   "    danger:\n"
                   "        return new(x)\n")
        code, out, _ = self.run_compiler("run", main, "--emit-ir")
        self.assertEqual((code, out), (0, "6\n"))
        with open(self.path("project", "main.ll"), encoding="utf-8") as f:
            ir_text = f.read()
        self.assertIn("double", ir_text)                      # دالة الوحدة المستوردة في وحدة LLVM نفسها
        self.assertFalse(os.path.exists(self.path("project", "unit.ll")))

        code, out, err = self.run_compiler("run", main, "--debug-mem")
        self.assertEqual((code, out), (0, "6\n"))
        self.assertIn("[memory] slots not freed: 1 of 1", err)
        self.assertIn("unit.me, line 5: pointer[i64] × 1", err)    # موضع الإنشاء بملفه

    def test_backslash_in_quoted_path(self):
        main = self.write("project/main.me", 'import "sub\\\\unit"\nprint(unit.from_ayn())\n')
        self.write("project/sub/unit.me", self.source("a sub folder"))
        code, out, _ = self.run_compiler("run", main)
        self.assertEqual((code, out), (0, "a sub folder\n"))

    def test_fix_rewrites_only_the_main_file(self):
        main = self.write("project/main.me", 'import unit\nq = []\nprint(q, unit.value())\n')
        # 0.20.0 (البند 1): ملف المكتبة تعريفاتٌ وحدها (ثابت ودالة)
        library = self.write("project/unit.me", "pub const base = 7\npub func value() i64:\n    return base\n")
        code, out, _ = self.run_compiler(main, "--fix")
        self.assertEqual(code, 0, out)
        with open(self.path("project", "main_fixed.me"), encoding="utf-8") as f:
            self.assertEqual(f.read(), as_program('import unit\nq list[i64] = []\nprint(q, unit.value())\n'))
        with open(library, encoding="utf-8") as f:
            self.assertIn("const base = 7", f.read())         # الملف المستورد لم يُمسّ


if __name__ == "__main__":
    unittest.main()
