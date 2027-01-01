# my_compiler/tests/test_migrate.py
"""meem migrate (0.22.1): الناتج يعمل بالخرج نفسه، والأصل محفوظ، ولا يُكتب شيء إن لم يُترجم."""
import os
import subprocess
import sys
import tempfile
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

LIBRARY = """func fill(q &list[i64], n i64):
    loop z in range(n):
        append(q, z)
"""
FOR_21 = """import fs
import path
import lib

func main():
    q list[i64] = []
    lib.fill(&q, 3)
    if !false:
        print("n = ", len(q), "!")
    print(join("a", "b"))
    _ = fs.write_line(fs.stdout(), "total: ", 3)
"""
FOR_22 = """import fs

errors:
    Bad

func check(n i64) error?:
    return error.Bad with "row ", n, ":", true

func main():
    _ = fs.write(fs.stdout(), "a", ",", 3, "\\n")
    print("two", "values")
    err = check(4)
    if err != nil:
        print(err)
"""
FOR_22_1 = """import lib

errors:
    Bad

private func half(n i64) (i64, error?):
    if n % 2 != 0:
        return error.Bad with "odd", n
    return n / 2, nil

func twice(a i64, b i64) (i64, error?):
    x, err = half(a)
    if err != nil:
        return err
    y, err = half(b)
    if err != nil:
        return error.Bad from err with "the second"
    return x + y, nil

func who() (str, i64):
    return ("ada", 36)

func checked(n i64) error?:
    if n == 1:
        return nil
    if n == 2:
        return error.Bad
    return nil

func same(n i64) (i64, error?):
    return half(n)

func main():
    loop n in range(3):
        value, err = twice(n, n + 1)
        if err != nil:
            print(err, message(err))
            skip
        print(value)
    q = lib.made(3)
    swap(&q, 0, 1)
    print(q)
    k, _ = same(5)
    print(k)
    age, bad = parse("12", i64)
    if bad != nil:
        age = 0
    name, years = who()
    print(age, name, years) // ages
    z, e = same(8)
    match e:
        case nil:
            print("fine", z)
        case _:
            print(e)
            return
"""
LIBRARY_22_1 = """private const first = 7
func made(n i64) dynlist[i64]:
    return dynlist(first, n)
"""
BY_HAND = """func main():
    n, err = parse("5", i64)
    if err != nil or n < 1:
        print("a", "b")
"""


class MigrateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="meem-migrate-")
        self.addCleanup(self.tmp.cleanup)

    def write(self, name, text):
        with open(os.path.join(self.tmp.name, name), "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return name

    def read(self, name):
        with open(os.path.join(self.tmp.name, name), encoding="utf-8", newline="") as f:
            return f.read()

    def meem(self, *args):
        p = subprocess.run([sys.executable, "-m", "my_compiler", *args], capture_output=True, cwd=self.tmp.name, timeout=120,
                           env=dict(os.environ, PYTHONPATH=PROJECT_ROOT, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1"))
        return p.returncode, p.stdout.decode("utf-8"), p.stderr.decode("utf-8")

    def test_a_program_of_0_21_with_the_file_it_imports(self):
        self.write("lib.me", LIBRARY)
        self.write("app.me", FOR_21)
        code, out, err = self.meem("migrate", "app.me")
        self.assertEqual((code, err), (0, ""), out)
        self.assertIn("written for 0.21", out)
        self.assertEqual(self.meem("run", "app.me")[:2], (0, "n = 3!\na/b\ntotal: 3\n"))
        self.assertEqual((self.read("app.me.bak"), self.read("lib.me.bak")), (FOR_21, LIBRARY))

    def test_a_program_of_0_22_0_keeps_its_output_and_its_line_ends(self):
        self.write("app.me", FOR_22.replace("\n", "\r\n"))
        code, out, err = self.meem("migrate", "app.me", "--from", "0.22")
        self.assertEqual((code, err), (0, ""), out)
        self.assertEqual(self.meem("run", "app.me")[:2], (0, "a,3\ntwo values\nBad: row 4:true\n"))
        self.assertEqual(self.read("app.me").count("\n"), self.read("app.me").count("\r\n"))

    def test_a_program_of_0_22_1_keeps_its_output(self):
        """الخطأ وفحصه إلى try وiferr، وprivate إلى pub، و& المدمجات، وfrom وwith إلى نص (0.23.0)."""
        self.write("lib.me", LIBRARY_22_1)
        self.write("app.me", FOR_22_1)
        code, out, err = self.meem("migrate", "app.me")
        self.assertEqual((code, err), (0, ""), out)
        self.assertIn("written for 0.22.1", out)
        self.assertIn("app.me, line 41: parse is strict since 0.23.0", out)
        self.assertEqual(self.meem("run", "app.me", "--strict"), (0, "Bad: the second: odd 1 the second: odd 1\nBad: odd 1 odd 1\nBad: the second: odd 3 the second: odd 3\n"
                                                                     "[3, 7]\n0\n12 ada 36\nfine 4\n", ""))
        text = self.read("app.me")
        for part in ("x = try half(a)", "return x + y\n", 'return "ada", 36\n', "        return\n    if n == 2:\n        return error.Bad\n\n", "y = half(b) iferr:", 'return error.Bad("the second: " + message(err))', "return try half(n)", "func twice(a, b i64)", "swap(q, 0, 1)"):
            self.assertIn(part, text)
        self.assertEqual(self.read("lib.me"), LIBRARY_22_1.replace("private ", "").replace("func", "pub func"))

    def test_nothing_is_written_when_something_is_left_to_decide(self):
        self.write("app.me", BY_HAND)
        code, out, _err = self.meem("migrate", "app.me")
        self.assertEqual(code, 2, out)
        self.assertIn("nothing was written: 1 place needs", out)
        self.assertIn('app.me:2: n, err = parse("5", i64)', out)
        self.assertEqual((self.read("app.me"), os.listdir(self.tmp.name)), (BY_HAND, ["app.me"]))

    def test_a_second_time_is_refused_and_a_shared_library_is_not_changed_again(self):
        self.write("lib.me", LIBRARY)
        self.write("one.me", FOR_21)
        self.write("two.me", FOR_21)
        self.assertEqual(self.meem("migrate", "one.me")[0], 0)
        library = self.read("lib.me")
        code, _out, err = self.meem("migrate", "one.me")
        self.assertEqual(code, 1)
        self.assertIn("was migrated before", err)
        self.assertEqual(self.meem("migrate", "two.me")[0], 0)
        self.assertEqual((self.read("lib.me"), self.read("lib.me.bak")), (library, LIBRARY))
        self.assertEqual(self.meem("run", "two.me")[0], 0)

    def test_dry_run_writes_nothing_and_wrong_use_is_explained(self):
        self.write("app.me", FOR_22)
        code, out, _err = self.meem("migrate", "app.me", "--dry-run")
        self.assertEqual((code, self.read("app.me"), os.listdir(self.tmp.name)), (0, FOR_22, ["app.me"]))
        self.assertIn("would change", out)
        for args in ([], ["none.me"], ["app.me", "--from", "0.3"], ["app.me", "--other"], ["app.txt"]):
            with self.subTest(args=args):
                code, _out, err = self.meem("migrate", *args)
                self.assertEqual((code, err[:7]), (1, "error: "))

    def test_a_program_of_0_24_is_left_as_it_is_and_told_what_changed(self):
        text = 'func read(t str) (f64, error?):\n    return try parse(t, f64)\n\nfunc main():\n    x = read("1.5") iferr:\n        x = 0.0\n    print(x)\n'
        self.write("app.me", text)
        for options in ((), ("--from", "0.24")):
            code, out, err = self.meem("migrate", "app.me", *options)
            self.assertEqual((code, err), (0, ""), out)
            self.assertIn("nothing to rewrite", out)
            self.assertIn("look at app.me, line 2: parse of a fraction refuses nan and inf", out)
        self.assertEqual(self.read("app.me"), text)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "app.me.bak")))
        self.write("bad.me", "func main():\n    try print(1)\n    x = 1\n    if x == 1:\n    print(x)\n")
        code, out, _err = self.meem("migrate", "bad.me")
        self.assertEqual(code, 2, out)
        self.assertIn("needs a body", out)


if __name__ == "__main__":
    unittest.main()
