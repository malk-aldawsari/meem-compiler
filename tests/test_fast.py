# my_compiler/tests/test_fast.py
"""--fast تلفّ الأعداد ولا تحذف فحص الحدود (0.21.2): الفهرس الخاطئ خطأ برقم سطره في التشغيل وفي الملف المبني؛ وunchecked داخل danger كما هي."""
import os
import tempfile
import unittest

from .test_lifetime import COMMAND, run

CASES = {
    "read a list": ("q = [1, 2, 3]", "print(q[at])"),
    "write a list": ("q = dynlist(1, 2, 3)\n    closure free(q)", "q[at] = 5"),
    "add to an item": ("q = dynlist(1, 2, 3)\n    closure free(q)", "q[at] += 5"),
    "read an array": ("q array[i64, 3] = [1, 2, 3]", "print(q[at])"),
    "write an array": ("q array[i64, 3] = [1, 2, 3]", "q[at] = 5"),
    "a list of texts": ('q = ["a", "b"]', "print(q[at])"),
    "a list in a list": ("q = [[1], [2]]", "print(q[1][at])"),
    "swap two items": ("q = dynlist(1, 2, 3)\n    closure free(q)", "swap(&q, 0, at)"),
    "lend an item": ("q = dynlist(1, 2, 3)\n    closure free(q)", "bump(&q[at])"),
    "remove an item": ("q = dynlist(1, 2, 3)\n    closure free(q)", "remove(q, at)"),
}
HEAD = "func bump(n &i64):\n    n += 1\n\nfunc far(n i64) i64:\n    return n\n\n"


class Fast(unittest.TestCase):
    def test_an_index_out_of_bounds_is_still_an_error(self):
        for what, (setup, use) in CASES.items():
            for index in ("5000000", "-1", "3"):
                with self.subTest(what, index=index), tempfile.TemporaryDirectory() as tmp:
                    path, exe = os.path.join(tmp, "p.me"), os.path.join(tmp, "p")
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(f'{HEAD}func main():\n    {setup}\n    at = far({index})\n    print("start")\n    {use}\n    print("end")\n')
                    code, out, err = run([*COMMAND, "build", path, "-o", exe, "--fast"], tmp)
                    self.assertEqual(code, 0, err)
                    for command in ([exe], [*COMMAND, "run", path, "--fast"]):
                        code, out, err = run(command, tmp)
                        self.assertEqual((code, out), (3, "start\n"), err)
                        self.assertRegex(err, r"out of bounds|outside")

    def test_numbers_wrap_and_unchecked_in_danger_is_the_writers_choice(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "p.me")
            with open(path, "w", encoding="utf-8") as f:
                f.write("func main():\n    n = 9223372036854775807\n    n += 1\n    print(n)\n    q = [7]\n    danger:\n"
                        "        print(unchecked q[0])\n")
            self.assertEqual(run([*COMMAND, "run", path, "--fast"], tmp)[:2], (0, "-9223372036854775808\n7\n"))


if __name__ == "__main__":
    unittest.main()
