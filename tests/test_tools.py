# my_compiler/tests/test_tools.py
"""اختبارات خياري سطر الأوامر --strict و --fix (على نسخ في مجلد مؤقت)."""

import os
import subprocess
import sys
import tempfile
import unittest

from .sources import as_program

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

OLD_STYLE = '''m[3] = [1, 2, 3]    // مصفوفة قديمة
m[3] = [4, 5, 6]
q = []
names list = []
const d = {}
print(m, q, names, d)
struct player:
    name
    health = 100   // نقاط
    goods = []
    site = [0.5, 1.5]
l = player("علي")
print(l)
'''
OLD_STYLE = as_program(OLD_STYLE)       # 0.20.0 (البند 1): الجمل في main

NEW_STYLE = '''m array[i64, 3] = [1, 2, 3]    // مصفوفة قديمة
m = [4, 5, 6]
q list[i64] = []
names list[i64] = []
const d map[str, i64] = {}
print(m, q, names, d)
struct player:
    name str
    health i64 = 100   // نقاط
    goods list[i64] = []
    site list[f64] = [0.5, 1.5]
l = player("علي")
print(l)
'''
NEW_STYLE = as_program(NEW_STYLE)


def run(*args, cwd=PROJECT_ROOT, stdin=None):
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONPATH=PROJECT_ROOT)
    proc = subprocess.run(
        [sys.executable, "-m", "my_compiler.main", *args],
        stdin=subprocess.DEVNULL if stdin is None else None, input=None if stdin is None else stdin.encode("utf-8"),
        capture_output=True, cwd=cwd, env=env, timeout=60,
    )
    return proc.returncode, proc.stdout.decode("utf-8"), proc.stderr.decode("utf-8")


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "old.me")
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(OLD_STYLE)

    def tearDown(self):
        self.tmp.cleanup()

    def test_strict_turns_warnings_into_errors(self):
        """
        منذ 0.17.0 لا تحذير في الوضع الافتراضي (warning_policy): المؤكد خطأ، وما لا يثبته المجمّع
        خلف --warn-unproven. فدور --strict صار رفع ما يعرضه ذلك الخيار.
        """
        fixed = self.path.replace(".me", "_fixed.me")
        self.assertEqual(run(self.path, "--fix")[0], 0)
        with open(fixed, "a", encoding="utf-8") as f:
            f.write('    if false:\n        q_ = 1\n    print(q_)\n')   # E0268 في آخر main: غير مثبت، فلا يظهر افتراضياً
        # الوضع الافتراضي: البرنامج يعمل بلا تحذير
        code, out, err = run("run", fixed)
        self.assertEqual(code, 0)
        self.assertNotIn("[semantic warning", err)
        self.assertIn("[4, 5, 6] [] [] {}", out)

        # بالخيار: تحذير ولا يمنع التنفيذ
        code, out, err = run("run", fixed, "--warn-unproven")
        self.assertEqual(code, 0)
        self.assertIn("[semantic warning E0268", err)

        # ومعه --strict: خطأ يمنع التنفيذ
        code, out, err = run("run", fixed, "--warn-unproven", "--strict")
        self.assertEqual(code, 2)                       # لم يُنفَّذ شيء
        self.assertEqual(out, "")                       # ناتج البرنامج نفسه لا يظهر، والخطأ على stderr
        self.assertIn("[semantic error", err)
        self.assertIn("--strict", err)
        self.assertNotIn("[semantic warning", err)

        code, out, _ = run(fixed, "--check", "--json", "--strict", "--warn-unproven")
        self.assertEqual(code, 2)
        self.assertIn('"warnings": 0', out)

    def test_fix_writes_new_syntax_beside_the_original(self):
        code, out, _ = run(self.path, "--fix")
        self.assertEqual(code, 0)
        fixed_path = os.path.join(self.tmp.name, "old_fixed.me")
        with open(fixed_path, "r", encoding="utf-8") as f:
            self.assertEqual(f.read(), NEW_STYLE)
        with open(self.path, "r", encoding="utf-8") as f:
            self.assertEqual(f.read(), OLD_STYLE)       # الأصل لم يُمسّ
        self.assertIn("no warnings", out)

        # الأصل لا يُترجم (صيغ مُزالة)، والمصحَّح يعمل مع --strict بناتج الصيغ القديمة كما كانت في 0.7
        self.assertEqual(run("run", self.path)[:2], (2, ""))
        code_fixed, out_fixed, _ = run("run", fixed_path, "--strict")
        self.assertEqual((code_fixed, out_fixed),
                         (0, "[4, 5, 6] [] [] {}\nplayer { name: علي, health: 100, goods: [], site: [0.5, 1.5] }\n"))

        # لا شيء يُصلح فيه بعدها، ولا يُكتب ملف جديد
        code, out, _ = run(fixed_path, "--fix")
        self.assertEqual(code, 0)
        self.assertIn("nothing to fix", out)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "old_fixed_fixed.me")))

    def test_debug_mem_does_not_change_sound_programs(self):
        """برامج المؤشرات المرجعية تعطي الناتج ورمز الخروج نفسيهما مع --debug-mem (والتقرير على stderr)."""
        folder = os.path.join(PROJECT_ROOT, "my_compiler", "tests", "programs", "pointers")
        checked = 0
        for name in sorted(os.listdir(folder)):
            if not name.endswith(".me") or os.path.exists(os.path.join(folder, name[:-5] + ".args")):
                continue
            path = os.path.join(folder, name)
            plain_code, plain_out, _ = run("run", path)
            code, out, err = run("run", path, "--debug-mem")
            self.assertEqual((code, out), (plain_code, plain_out), name)
            if code == 0:
                self.assertIn("[memory]", err, name)
            else:
                self.assertNotIn("[memory]", err, name)      # لا تقرير عند خطأ تشغيل
            checked += 1
        self.assertGreaterEqual(checked, 10)

    def test_fix_renames_names_that_became_keywords_in_0_7(self):
        """برنامج من 0.6.0 يسمّي متغيراً «خاتمه» ودالة «خطر»: لا يُحلَّل في 0.7.0، و--fix يعيد تسميتهما ويعمل."""
        old = as_program("func danger(n i64) bool:\n"
                         "    return n > 10\n"
                         "closure = \"تمت\"\n"
                         "if danger(20):\n"
                         "    print(closure, \"خاتمه\")\n")
        modern = as_program('q = dynlist(1)\nclosure free(q)\ndanger:\n    print(1)\n')
        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "old.me")
            with open(source, "w", encoding="utf-8") as f:
                f.write(old)
            self.assertEqual(run("run", source)[0], 2)
            code, out, _ = run(source, "--fix")
            self.assertEqual(code, 0, out)
            with open(os.path.join(tmp, "old_fixed.me"), encoding="utf-8") as f:
                fixed = f.read()
            self.assertEqual(fixed, old.replace("danger(", "danger_(").replace('closure = ', 'closure_ = ')
                             .replace("print(closure,", "print(closure_,"))
            self.assertEqual(run("run", os.path.join(tmp, "old_fixed.me"))[:2], (0, 'تمت خاتمه\n'))
            # الكلمة في صيغتها لا تُمسّ
            with open(source, "w", encoding="utf-8") as f:
                f.write(modern)
            code, out, _ = run(source, "--fix")
            self.assertEqual(code, 0)
            self.assertIn("nothing to fix", out)

    def test_fix_refuses_programs_with_errors(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write('m[2] = [1, 2]\nprint(not_defined)\n')
        code, out, err = run(self.path, "--fix")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("nothing was written", err)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "old_fixed.me")))

    def test_fix_cannot_rewrite_the_removed_concat_operator(self):
        """'..' أُلغي: برنامج فيه '..' برنامج فيه خطأ، و --fix يعمل على السليم فقط."""
        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "join.m")
            with open(source, "w", encoding="utf-8") as f:
                f.write('print("مج: " .. 1 + 2)\n')
            code, out, err = run(source, "--fix")
            self.assertEqual((code, out), (2, ""))
            self.assertIn('use "+" between two strings, or a comma inside print', err)
            self.assertFalse(os.path.exists(os.path.join(tmp, "concat_fixed.me")))

    def test_migration_removes_void_from_signatures_and_function_types(self):
        """0.20.2: --only=void يحذف «void» حيث كانت نوع إرجاع، ولا يمسّ نصاً ولا تعليقاً ولا اسماً يبدأ بها."""
        from ..scripts.migrate_0_20 import pass_void
        old = ('extern func f(m func(func(str) void) void) void as "free"   // func() void\n'
               'func b[T](x T, cb func(i64) void,\n       n i64) void:\n'
               '    hh list[func(str) void] = [say]\n    void_ = 1\n    print("func z() void:")\n'
               '/* func(i64) void */\nfunc pick() func(str) void:\nfunc g(f func(i64) void) error?:\n')
        new = ('extern func f(m func(func(str))) as "free"   // func() void\n'
               'func b[T](x T, cb func(i64),\n       n i64):\n'
               '    hh list[func(str)] = [say]\n    void_ = 1\n    print("func z() void:")\n'
               '/* func(i64) void */\nfunc pick() func(str):\nfunc g(f func(i64)) error?:\n')
        self.assertEqual(pass_void(old), new)
        self.assertEqual(pass_void(new), new)


if __name__ == "__main__":
    unittest.main()
