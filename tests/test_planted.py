# my_compiler/tests/test_planted.py
"""
أخلال ذاكرة مزروعة في danger: كل أداة فحص تكشف ما عليها كشفه (0.24.0، حين صار الملف الساكن بمخصّص مضمَّن).

  * الكاشف في التشغيل المباشر، وفي ملف ساكن مبني بـ--debug: خطأ تشغيل برمز 3، وما لم يُحرَّر في تقريره.
  * Valgrind على ملف --dynamic: مخصّصه مخصّص النظام، فيرى كل كتلة. ولا يرى كتل الملف الساكن (لا قبل 0.24.0 ولا بعدها)، ولا يُعتمد عليه فيه.
  * والساكن بلا كاشف سلوكه بعد الخلل غير معرَّف، فلا يُفحص هنا إلا أن البرنامج السليم فيه يعمل.

    MEEM_COMMAND='["/path/meem"]' python -m unittest my_compiler.tests.test_planted     والحزمة، أو إصدار سابق للمقارنة
"""
import os
import shutil
import tempfile
import unittest

from .test_lifetime import COMMAND, run

# الاسم: (الجسم داخل danger، ما يقوله الكاشف ، ما يقوله Valgrind)
FAULTS = {
    "read after free": ("a = new(5)\nb = a\nfree(a)\nprint(deref(b))", "after it was freed", "Invalid read"),
    "write after free": ("a = new(5)\nb = a\nfree(a)\nderef(b) = 6", "after it was freed", "Invalid write"),
    "freed twice": ("a = new(5)\nb = a\nfree(a)\nfree(b)", "freed", "Invalid free"),
    "slice after free": ("k = alloc(i64, 3)\ns = chunk(k, 0, 3)\nfree(k)\nprint(s[0])", "after its block was freed", "Invalid read"),
    "read past the block": ("k = alloc_raw(i64, 3)\nprint(k[3])", "outside", "Invalid read"),
    "write past the block": ("k = alloc_raw(i64, 3)\nk[3] = 1", "outside", "Invalid write"),
    "a big block after free": ("k = alloc_raw(i64, 100000)\nj = k\nfree(k)\nprint(j[70000])", "after it was freed", "Invalid read"),
    "never freed": ("a = new(5)\nprint(deref(a))", "slots not freed", "8 bytes in 1 blocks are definitely lost"),
}
# بعد التحرير تُحجز كتل بالحجم نفسه: المخصّص قد يعيد الكتلة، والكاشف وValgrind لا يُخدعان
CROWD = "\nloop i in range(50):\n    c = new(i)\n    free(c)"


def program(body):
    return "func main():\n    danger:\n" + "".join(f"        {line}\n" for line in body.split("\n"))


class PlantedFaultTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="meem-planted-")
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def built(self, text, *options):
        path, exe = os.path.join(self.tmp, "fault.me"), os.path.join(self.tmp, "fault")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        code, _out, err = run([*COMMAND, "build", path, "-o", exe, *options], self.tmp)
        self.assertEqual(code, 0, err)
        return path, exe

    @staticmethod
    def faults():
        for name, (body, tracker, valgrind) in FAULTS.items():
            for crowd in (False, True):
                if crowd and "free(a)\n" not in body:
                    continue
                yield (name, crowd), program(body.replace("free(a)\n", "free(a)" + CROWD + "\n", 1) if crowd else body), tracker, valgrind

    def test_the_tracker_catches_each_in_a_run_and_in_a_static_file(self):
        for name, text, said, _v in self.faults():
            path, exe = self.built(text, "--debug-mem")
            for command in ([*COMMAND, "run", path, "--debug-mem"], [exe]):
                with self.subTest(fault=name, command=command[0]):
                    code, _out, err = run(command, self.tmp)
                    self.assertEqual(code, 0 if name[0] == "never freed" else 3, err)
                    self.assertRegex(err, said)

    @unittest.skipUnless(shutil.which("valgrind"), "valgrind غير موجود")
    def test_valgrind_catches_each_in_a_dynamic_file(self):
        for name, text, _t, said in self.faults():
            with self.subTest(fault=name):
                _path, exe = self.built(text, "--dynamic", "-O0")
                _code, _out, err = run(["valgrind", "--leak-check=full", exe], self.tmp)
                self.assertIn(said, err)

    @unittest.skipUnless(shutil.which("valgrind"), "valgrind غير موجود")
    def test_a_sound_program_is_quiet(self):
        text = program('a = new(5)\nk = alloc(i64, 9)\nk[8] = 1\nprint(deref(a), k[8])\nfree(k)\nfree(a)')
        _path, exe = self.built(text, "--dynamic", "-O0")
        code, out, err = run(["valgrind", "-q", "--error-exitcode=99", exe], self.tmp)
        self.assertEqual((code, out, err), (0, "5 1\n", ""))
        self.assertEqual(run([self.built(text)[1]], self.tmp), (0, "5 1\n", ""))


if __name__ == "__main__":
    unittest.main()
