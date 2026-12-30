# my_compiler/tests/test_memory3.py
"""
نموذج الذاكرة 3: برامج tests/programs/memory3 (الثلاثون غير الآمنة، وما أُضيف لها) تعطي النتيجة نفسها في كل طريقة تشغيل: الفحص لا
يتبع خياراً. والمقبول منها لا يترك كتلة بلا شبكة الأمان.
"""
import glob
import os
import re
import tempfile
import unittest

from .shard import mine
from .test_lifetime import COMMAND, run

PROGRAMS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "programs", "memory3")
MESSAGE = re.compile(r"^\[\w+ error E\d+\].*$", re.M)


class SameEverywhere(unittest.TestCase):
    def test_every_way_of_running_gives_the_same_answer(self):
        paths = sorted(glob.glob(os.path.join(PROGRAMS, "*.me")))
        self.assertGreater(len(paths), 40)
        for path in mine("برامج memory3 بكل طرق التشغيل", paths, key=os.path.basename):
            with self.subTest(program=os.path.basename(path)), tempfile.TemporaryDirectory() as tmp:
                exe = os.path.join(tmp, "x")
                direct = run([*COMMAND, "run", path], tmp)
                if direct[0] == 2:
                    first = MESSAGE.findall(direct[2])
                    self.assertTrue(first, direct[2])
                    for command in (["run", path, "--release"], ["run", path, "--fast"], ["build", path, "-o", exe],
                                    ["build", path, "-o", exe, "--fast"], ["--check", path]):
                        code, out, err = run([*COMMAND, *command], tmp)
                        self.assertEqual((code, MESSAGE.findall(out + err)), (2, first), command)
                    continue
                if "23_inside_danger" in path:
                    continue                    # داخل danger: الكاشف وحده يراه
                self.assertEqual(direct[0], 0, direct[2])
                self.assertEqual(run([*COMMAND, "build", path, "-o", exe], tmp)[0], 0)
                self.assertEqual(run([exe], tmp)[:2], direct[:2])
                self.assertEqual(run([*COMMAND, "run", path, "--debug-mem"], tmp), (0, direct[1], ""))


if __name__ == "__main__":
    unittest.main()
