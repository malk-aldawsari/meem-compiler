# my_compiler/tests/test_tools_contract.py
"""عقد الأدوات 4 (0.20.3): ‎--list-module و‎--symbols و‎--check --library وتواقيع المدمجات والأخطاء القياسية وقوائم الملفات."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

from .. import language
from ..builtin_funcs import BUILTINS
from ..builtin_signatures import SIGNATURES, describe
from ..lang_types import STANDARD_ERRORS, TYPE_ALIASES, ARABIC_TYPES
from ..parser import parse_code

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

LIB = '''/// Shapes to measure
pub enum Shape:
    /// a round one
    circle(r i64)
    square(side i64)    /// all sides equal
    empty

pub enum Level: u8
    low = 3
    high

pub errors:
    /// more than the grid holds
    TooBig
    Lost

/// A point on the grid
pub struct point:
    /// across
    x i64
    y i64 = 0           /// down
    note str = "a /// b"   // a plain comment is not documentation

pub struct Box[T]:
    item T

pub const limit = 100
const secret = 1

/// Moves the point
pub func grow(p &point, by i64) error?:
    if by > limit:
        return error.TooBig
    p.x += by * secret

pub func quiet(p point):
    print(p.x)

pub func apply(item i64, f func(i64) error?) (first i64, second i64, error?):
    try f(item)
    return item, item

pub func wrap[T](item T) Box[T]:
    return Box[T](item)
'''

MAIN = '''import lib

func main():
    p = lib.point(x = 1)
    lib.grow(&p, 5) iferr:
        panic(message(err))
    total = p.x
    total += p.y
    s = lib.Shape.circle(total)
    match s:
        case lib.Shape.circle(r):
            print(r)
        case _:
            print(lib.limit)
'''

# استعمال كل صيغة بأنواعها المكتوبة في التوقيع: يجب أن يقبله المجمّع، وأن يكون نوع الناتج هو المكتوب
USES = {
    "len": ['n i64 = len("a")', "n i64 = len([1])", 'n i64 = len({"a": 1})', "n i64 = len(sh)", "n i64 = len(table)"],
    "read_line": ['n str? = read_line("a", 1)'],
    "parse": ['n = parse("1", u8) iferr:'],
    "wrapping_add": ["n i64 = wrapping_add(1, 2)"], "wrapping_sub": ["n i64 = wrapping_sub(1, 2)"],
    "wrapping_mul": ["n i64 = wrapping_mul(1, 2)"], "wrapping": ["n u8 = wrapping(300, u8)"],
    "str": ["n str = str(1)"], "remove": ['n i64 = remove(d, "a")', "n i64 = remove(q, 0)"],
    "copy": ["n dynlist[i64] = copy([1])", 'n dynmap[str, i64] = copy({"a": 1})', 'n str = copy("a")'], "list_of": ["n dynlist[i64] = list_of([1], system)"],
    "char": ["n char? = char(65)"], "sorted": ["n list[i64] = sorted(q)"], "swap": ["swap(q, 0, 0)"],
    "new": ["n pointer[i64] = new(1, system)"], "deref": ["n i64 = deref(p)"],
    "split": ['n list[str] = split("a b", " ")'], "join": ['n str = join(["a"], "-")'],
    "replace": ['n str = replace("a", "b", "c")'], "upper": ['n str = upper("a")'], "lower": ['n str = lower("a")'],
    "concat": ['n str = concat("a", 1, system)'], "sub": ['n str = sub("abc", 1, 2)'],
    "arena": ["n allocator = arena(system)"], "tracker": ["n allocator = tracker(system)"],
    "fixed_buffer": ["n allocator = fixed_buffer(alloc(byte, 8))"],
    "alloc": ["n slice[i64] = alloc(i64, 2, system)"], "try_alloc": ["n = try_alloc(i64, 2) iferr:"],
    "alloc_raw": ["n pointer[i64] = alloc_raw(i64, 2)"], "size_of": ["n i64 = size_of(i32)"],
    "c_str": ['n c_str = c_str("a")'], "from_c_str": ['n str? = from_c_str(c_str("a"))'],
    "slice": ["n slice[i64] = slice(p, 1)"], "raw_slice": ["n slice[byte] = raw_slice(raw, byte, 1)"],
    "chunk": ["n slice[i64] = chunk(sh, 0, 1)"], "convert": ["n raw_pointer = convert(p, raw_pointer)"],
    "eof": ["n bool = eof()"], "message": ["n str = message(e0)"],
    "errno": ["n i64 = errno(e0)"], "error_name": ["n str = error_name(e0)"],
    "find": ['n i64? = find("a", "b")', "n i64? = find(q, 1)"],
    "contains": ['n bool = contains("a", "b")', "n bool = contains(q, 1)", 'n bool = contains(d, "a")'],
    "trim": ['n str = trim(" a")'], "starts_with": ['n bool = starts_with("a", "b")'],
    "ends_with": ['n bool = ends_with("a", "b")'], "keys": ["n list[str] = keys(d)"], "values": ["n list[i64] = values(d)"],
    "byte_len": ['n i64 = byte_len("a")'], "byte_at": ['n i64 = byte_at("a", 0)'], "byte_slice": ['n str = byte_slice("a", 0)'],
    "find_byte": ['n i64? = find_byte("a", "b", 0)'], "bytes": ['n slice[byte] = bytes("a")'],
    "str_from_bytes": ['n = str_from_bytes(bytes("a")) iferr:'],
    "print": ['print("a" + str(1))'], "append": ["append(q, 1)"], "panic": ['panic("a")'],
    "free": ["free(new(1, system), system)", "free(dynlist(1))", 'free(dynmap("a": 1))', 'free(copy("a"))', "free(alloc(i64, 1))",
             'free(c_str("a"))'],
    "range": ["loop z in range(3):\n            print(z)", "loop z in range(0, 3, 2):\n            print(z)"],
    "reset": ["reset(arena(system))"], "insert": ["insert(q, 0, 1)"], "sort": ["sort(q)"], "sort_by": ["sort_by(q, before)"],
    "reverse": ["reverse(q)"], "reserve": ["reserve(q, 9)", "reserve(d, 9)"],
}
for _name in ("i8", "i16", "i32", "i64", "u8", "u16", "u32", "u64", "f32", "f64"):
    USES[_name] = [f"n {_name} = {_name}(k)"]


class ToolsContractTests(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="meem-contract-")
        self.addCleanup(self.tmp.cleanup)

    def write(self, name, text):
        path = os.path.join(self.tmp.name, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def meem(self, *args, stdin=None):
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONPATH=PROJECT_ROOT)
        env.pop("MEEM_PATH", None)
        proc = subprocess.run([sys.executable, "-m", "my_compiler.main", *args], capture_output=True, cwd=self.tmp.name,
                              input=(stdin or "").encode("utf-8"), env=env, timeout=120)
        return proc.returncode, proc.stdout.decode("utf-8"), proc.stderr.decode("utf-8")

    def json(self, *args, expect=0, stdin=None):
        code, out, err = self.meem(*args, "--json", stdin=stdin)
        self.assertEqual((code, err), (expect, ""), out[:2000])
        return json.loads(out)

    # ------------------------------------------------------------- الوحدات

    def test_module_description(self):
        info = self.json("--list-module", self.write("lib.me", LIB))
        self.assertEqual((info["version"], info["contract"]), (2, 4))
        functions = {f["name"]: f for f in info["functions"]}
        self.assertEqual(functions["grow"]["params"],
                         [{"name": "p", "type": "point", "ref": True, "take": False}, {"name": "by", "type": "i64", "ref": False, "take": False}])
        self.assertEqual((functions["grow"]["usage"], functions["grow"]["returns"]), ("grow(p &point, by i64)", "error?"))
        self.assertIsNone(functions["quiet"]["returns"])
        self.assertEqual(functions["apply"]["params"][1]["type"], "func(i64) error?")
        self.assertEqual(functions["apply"]["returns"], "(first i64, second i64, error?)")
        self.assertEqual((functions["wrap"]["type_params"], functions["wrap"]["usage"], functions["wrap"]["returns"]),
                         (["T"], "wrap[T](item T)", "Box[T]"))
        structs = {s["name"]: s for s in info["structs"]}
        self.assertEqual([(f["name"], f["doc"]) for f in structs["point"]["fields"]],
                         [("x", ["across"]), ("y", ["down"]), ("note", [])])
        self.assertEqual(structs["Box"]["type_params"], ["T"])
        enums = {e["name"]: e for e in info["enums"]}
        self.assertEqual([(m["name"], m["value"], m["fields"], m["doc"]) for m in enums["Shape"]["members"]],
                         [("circle", None, [{"name": "r", "type": "i64"}], ["a round one"]),
                          ("square", None, [{"name": "side", "type": "i64"}], ["all sides equal"]), ("empty", None, [], [])])
        self.assertEqual((enums["Shape"]["tagged"], enums["Shape"]["width"], enums["Shape"]["doc"]), (True, None, ["Shapes to measure"]))
        self.assertEqual([(m["name"], m["value"]) for m in enums["Level"]["members"]], [("low", 3), ("high", 4)])
        self.assertEqual(enums["Level"]["width"], "u8")
        self.assertEqual([(e["name"], e["doc"]) for e in info["errors"]], [("TooBig", ["more than the grid holds"]), ("Lost", [])])
        self.assertEqual([(c["name"], c["type"]) for c in info["constants"]], [("limit", "i64")])

    def test_standard_modules_never_say_void(self):
        for name in ("fs", "os", "math", "random", "path", "collections"):
            info = self.json("--list-module", name)
            self.assertNotIn("void", json.dumps([[f["returns"], f["params"], f["usage"]] for f in info["functions"]]))

    # ------------------------------------------------------------- المدمجات والأخطاء

    def test_every_builtin_has_signatures_in_language_syntax(self):
        info = language.describe_language()
        self.assertEqual(info["contract"], 4)
        self.assertEqual([e["name"] for e in info["standard_errors"]], list(STANDARD_ERRORS))
        self.assertTrue(all(e["description"] for e in info["standard_errors"]))
        self.assertEqual({b["name"] for b in info["builtins"]}, set(SIGNATURES))
        for builtin in info["builtins"]:
            source = BUILTINS[builtin["name"]]
            self.assertEqual(builtin["returns"], builtin["signatures"][0]["returns"])
            for form in builtin["signatures"]:
                with self.subTest(form=form["label"]):
                    names = {p["name"] for p in form["type_params"]}
                    # الأنواع تُحلَّل بالمحلل النحوي نفسه، ولا نوع فيها إلا من اللغة أو معاملات الصيغة
                    params = ", ".join(f"p{i} {p['type']}" for i, p in enumerate(form["params"]))
                    fn = parse_code(f"func f({params}) {form['returns'] or ''}:\n    return\n")[0]
                    known = names | set(ARABIC_TYPES) | set(TYPE_ALIASES) | {"!", "?", "func", "void", "error", "c_str"}
                    todo = [t for _n, t in fn.params] + [fn.return_type]
                    while todo:
                        texpr = todo.pop()
                        self.assertTrue(texpr.base in known or texpr.fields, texpr)
                        todo.extend(a for a in texpr.args if not isinstance(a, int))
                    # عدد الوسائط كما يفرضه المجمّع (والمخصص الأخير خارج عدّه في takes_allocator)
                    values = [p for p in form["params"] if not (p["type"] == "allocator" and source.takes_allocator)]
                    self.assertGreaterEqual(len([p for p in values if not p["optional"] and not p["variadic"]]), source.min_args
                                            if not any(p["variadic"] for p in values) else 0)
                    if source.max_args is not None:
                        self.assertLessEqual(len(values), source.max_args)
                    self.assertEqual([i for i, p in enumerate(form["params"]) if p["kind"] == "type"], list(source.type_args))

    def test_the_compiler_accepts_every_signature(self):
        self.assertEqual(set(USES), set(SIGNATURES))
        lines = ["pub func before(a, b i64) bool:\n    return a < b\n"]
        number = 0
        for name, uses in USES.items():
            forms = describe(name)
            self.assertEqual(len(uses), len(forms), name)
            for use, form in zip(uses, forms):
                number += 1
                returned = form["returns"]
                body = [f"func use_{number}(q &dynlist[i64], d &dynmap[str, i64], sh slice[i64], p pointer[i64], raw raw_pointer,",
                        "        table array[i64, 2], e0 error?, k i8):", "    if e0 == nil:", "        return", "    danger:", f"        {use}"]
                if use.endswith(" iferr:"):
                    self.assertTrue(returned.endswith(", error?)"), name)
                    body += ["            return", "        _ = n"]
                elif use.startswith("n "):
                    self.assertIsNotNone(returned, name)
                    body.append("        _ = n")
                else:
                    self.assertIsNone(returned, name)
                lines.append("\n".join(body) + "\n")
        path = self.write("uses.me", "\n".join(lines))
        code, out, err = self.meem("--check", "--library", path)
        self.assertEqual((code, err), (0, ""))

    # ------------------------------------------------------------- ‎--check

    def test_check_library(self):
        path = self.write("lib.me", LIB)
        self.assertEqual(self.meem("--check", path)[0], 2)
        self.assertTrue(self.json("--check", "--library", path)["ok"])
        self.assertTrue(self.json("--check", "--library", "--stdin", "lib.me", stdin=LIB)["ok"])
        # ما يراه المستورد وما لا يراه (0.23.0)
        names = {n["name"]: n["pub"] for n in self.json("--check", "--library", path)["definitions"]}
        self.assertEqual({n for n, pub in names.items() if not pub}, {"secret"})
        self.assertIn("TooBig", names)
        self.assertIn("1 for the file alone", self.meem("--check", "--library", path)[1])
        module = self.json("--list-module", path)
        self.assertEqual([(p["name"], p["kind"]) for p in module["private"]], [("secret", "constant")])
        self.assertNotIn("secret", [c["name"] for c in module["constants"]])
        # خطأ في دالة لا يستدعيها شيء خطأٌ في المكتبة، ولو كانت معاملاتها حاويات
        bad = self.json("--check", "--library", self.write("bad.me", "pub func f(q list[i64]) i64:\n    return missing\n"), expect=2)
        self.assertEqual([(d["id"], d["line"]) for d in bad["diagnostics"]], [("E0138", 2)])
        # والجملة خارج الدوال خطأ فيها كذلك
        loose = self.json("--check", "--library", self.write("loose.me", "x = 1\nprint(x)\n"), expect=2)
        self.assertEqual(loose["diagnostics"][0]["id"], "E0582")
        code, _out, err = self.meem("run", path, "--library")
        self.assertEqual(code, 1)
        self.assertIn("--library comes with --check", err)

    def test_files_and_imports_survive_errors(self):
        self.write("lib.me", LIB)
        tail = {"syntax": "func main():\n    if 1\n", "lexical": 'func main():\n    print("a)\n', "semantic": "func main():\n    print(x)\n"}
        for phase, text in tail.items():
            with self.subTest(phase=phase):
                info = self.json("--check", self.write("main.me", "import lib\nimport math as m\n\n" + text), expect=2)
                self.assertEqual({d["phase"] for d in info["diagnostics"]}, {phase})
                self.assertEqual([(i["target"], i["alias"], i["resolved"], i["standard"]) for i in info["imports"]],
                                 [("lib", "lib", True, False), ("math", "m", True, True)])
                self.assertEqual([(f["file"], f["main"]) for f in info["files"]],
                                 [("lib.me", False), ("<stdlib>/math.me", False), ("main.me", True)])
        missing = self.json("--check", self.write("main.me", "import lib\nimport nowhere\nfunc main():\n    print(1)\n"), expect=2)
        self.assertEqual([(i["target"], i["resolved"], i["path"]) for i in missing["imports"]][1], ("nowhere", False, None))
        with open(os.path.join(self.tmp.name, "bytes.me"), "wb") as f:
            f.write(b"\xff\xfe")
        self.assertEqual([f["file"] for f in self.json("--check", "bytes.me", expect=2)["files"]], ["bytes.me"])

    # ------------------------------------------------------------- الرموز

    def symbols(self, *args, **kwargs):
        info = self.json("--symbols", *args, **kwargs)
        self.assertEqual((info["version"], info["contract"]), (1, 4))
        return info, {(s["kind"], s["name"]): s for s in info["symbols"]}

    @staticmethod
    def uses(symbol):
        return [(r["file"], r["line"], r["column"], r["role"]) for r in symbol["references"]]

    def test_symbols_of_a_program(self):
        self.write("lib.me", LIB)
        info, found = self.symbols(self.write("main.me", MAIN))
        self.assertTrue(info["ok"])
        p = found["variable", "p"]
        self.assertEqual((p["type"], p["definition"]["line"], p["definition"]["column"]), ("point", 4, 5))
        self.assertEqual(self.uses(p), [("main.me", 5, 15, "write"), ("main.me", 7, 13, "read"), ("main.me", 8, 14, "read")])
        self.assertEqual(self.uses(found["variable", "total"]), [("main.me", 8, 5, "write"), ("main.me", 9, 26, "read")])
        self.assertEqual((found["variable", "err"]["type"], found["variable", "err"]["definition"], found["variable", "r"]["type"]), ("error", None, "i64"))
        self.assertEqual(self.uses(found["variable", "r"]), [("main.me", 12, 19, "read")])
        # حقل في ملف آخر: تعريفه فيه، واستعمالاته من الملفين
        x = found["field", "x"]
        self.assertEqual((x["definition"]["file"], x["container"], x["doc"]), ("lib.me", "point", ["across"]))
        self.assertEqual([u for u in self.uses(x) if u[0] == "main.me"], [("main.me", 4, 19, "write"), ("main.me", 7, 15, "read")])
        self.assertIn("lib.me", {u[0] for u in self.uses(x)})
        self.assertEqual([u[1:] for u in self.uses(found["enum_member", "circle"])], [(9, 19, "call"), (11, 24, "read")])
        self.assertEqual(found["function", "grow"]["signature"], "func grow(p &point, by i64) error?")
        self.assertEqual(self.uses(found["module", "lib"])[0], ("main.me", 4, 9, "read"))
        self.assertIsNone(found["builtin", "print"]["definition"])
        self.assertEqual((found["function", "grow"]["pub"], found["function", "main"]["pub"], x["pub"], p["pub"]), (True, False, True, None))
        self.assertNotIn(("function", "quiet"), found)          # في الملف الآخر ولم يستعملها هذا

    def test_a_call_is_not_a_use_of_a_variable_with_the_same_name(self):
        self.write("own.me", "func twice(n i64) i64:\n"
                             "    return n * 2\n"
                             "\n"
                             "func main():\n"
                             "    x = [1]\n"
                             "    copy = x\n"
                             "    y = copy(copy)\n"
                             "    closure free(y)\n"
                             "    f = main_name\n"
                             "    print(f(twice(len(y))))\n"
                             "\n"
                             "func main_name(n i64) i64:\n"
                             "    return n\n")
        _info, found = self.symbols("own.me")
        self.assertEqual(self.uses(found["variable", "copy"]), [("own.me", 7, 14, "read")])
        self.assertEqual(self.uses(found["builtin", "copy"]), [("own.me", 7, 9, "call")])
        self.assertEqual(self.uses(found["function", "twice"]), [("own.me", 10, 13, "call")])
        self.assertEqual(self.uses(found["variable", "f"]), [("own.me", 10, 11, "call")])

    def test_explicit_types_on_a_qualified_name(self):
        self.write("lib.me", "pub enum Result[T]:\n"
                             "    done(value T)\n"
                             "    failed\n"
                             "\n"
                             "pub enum Pair[A, B]:\n"
                             "    both(a A, b B)\n"
                             "\n"
                             "pub struct Box[T]:\n"
                             "    item T\n")
        self.write("use.me", "import lib\n\nfunc main():\n    print(lib.Result[i64].done(5), lib.Pair[str, i64].both(\"a\", 1), lib.Box[i64](2))\n")
        info, found = self.symbols("use.me")
        self.assertTrue(info["ok"])
        self.assertEqual(self.uses(found["enum", "Result"])[-1:], [("use.me", 4, 15, "read")])
        self.assertEqual(self.uses(found["enum_member", "done"]), [("use.me", 4, 27, "call")])
        self.assertEqual(self.uses(found["enum", "Pair"])[-1:], [("use.me", 4, 40, "read")])
        self.assertEqual(self.uses(found["enum_member", "both"]), [("use.me", 4, 55, "call")])
        self.assertEqual([u[1:3] for u in self.uses(found["struct", "Box"])], [(4, 73)])

    def test_symbols_of_a_library_and_of_a_broken_file(self):
        self.write("lib.me", LIB)
        info, found = self.symbols("lib.me")
        self.assertTrue(info["ok"])
        self.assertEqual(self.uses(found["error", "TooBig"]), [("lib.me", 33, 22, "read")])
        self.assertEqual((found["parameter", "p"]["type"], found["type_parameter", "T"]["container"]), ("point", "wrap"))
        info, found = self.symbols("--stdin", "main.me", stdin=MAIN + "    print(missing)\n", expect=2)
        self.assertEqual((info["ok"], found["variable", "total"]["type"]), (False, "i64"))
        info, found = self.symbols("--stdin", "main.me", stdin=MAIN + "func g()\n", expect=2)
        self.assertEqual(self.uses(found["function", "grow"]), [("main.me", 5, 9, "call")])

    def test_every_name_in_real_programs_is_a_symbol(self):
        """كل رمز اسم في برنامج سليم يغطّيه تعريف أو استعمال واحد، ولا موضع يخصّ رمزين (برامج مرجعية والمكتبة القياسية)."""
        from ..builtin_funcs import BUILTINS as builtins
        from ..lang_types import EXTERN_TYPES
        from ..lexer import tokenize
        from ..symbols import describe_symbols
        from ..tokens import TOKEN_IDENT
        words = ({k.word for k in language.KEYWORDS} | set(ARABIC_TYPES) | set(TYPE_ALIASES) | set(EXTERN_TYPES)
                 | {"_", "error", "system", "default"} | {n for n, b in builtins.items() if b.internal})
        package = os.path.join(PROJECT_ROOT, "my_compiler")
        checked, limit = 0, sys.getrecursionlimit()
        sys.setrecursionlimit(20000)
        self.addCleanup(sys.setrecursionlimit, limit)
        for folder in ("stdlib", "tests/programs/features", "tests/programs/types", "tests/programs/multi", "tests/programs/pointers"):
            for name in sorted(os.listdir(os.path.join(package, folder))):
                path = os.path.join(package, folder, name)
                if not name.endswith(".me"):
                    continue
                with open(path, encoding="utf-8") as f:
                    code = f.read()
                info = describe_symbols(path, code)
                if not info["ok"]:
                    continue
                checked += 1
                owner, targets = {}, set()
                for symbol in info["symbols"]:
                    at = symbol["definition"]
                    if symbol["kind"] == "module" and at["path"] == path:
                        targets.add(at["line"])         # import math as m:  «math» اسم الوحدة لا رمز
                    for spot in symbol["references"] + ([at] if at else []):
                        if spot["path"] == path:
                            place = spot["line"], spot["column"]
                            self.assertEqual(owner.setdefault(place, symbol["id"]), symbol["id"], f"{name}: {place}")
                            if spot["length"] == len(symbol["name"]):
                                line = code.split("\n")[spot["line"] - 1]
                                self.assertEqual(line[spot["column"] - 1:][:spot["length"]], symbol["name"], f"{name}: {place}")
                missing = [(t.line, t.column, t.value) for t in tokenize(code) if t.type == TOKEN_IDENT
                           and t.value not in words and (t.line, t.column) not in owner and t.line not in targets]
                self.assertEqual(missing, [], name)
        self.assertGreater(checked, 100)

    def test_the_standard_library_passes_the_library_check(self):
        folder = os.path.join(PROJECT_ROOT, "my_compiler", "stdlib")
        for name in sorted(os.listdir(folder)):
            code, _out, err = self.meem("--check", "--library", os.path.join(folder, name))
            self.assertEqual((code, err), (0, ""), name)


if __name__ == "__main__":
    unittest.main()
