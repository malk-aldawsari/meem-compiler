# my_compiler/scripts/gen_handbook.py
"""
يولّد صفحات الكتاب المرجعي التي مصدرها الكود نفسه (docs/handbook/README.md):

  stdlib/builtins.md       المدمجات: الصيغة والوصف من builtin_funcs.BUILTINS، ومثال مشغَّل لكل منها (BUILTIN_EXAMPLES)
  stdlib/<وحدة>.md          كل وحدة قياسية من meem --list-module --json، وأمثلة «مثال: تعبير ← ناتج» في توثيقها مشغَّلة
  errors/catalog.md        كل رسالة خطأ وتحذير في مصادر المجمّع والمكتبة، بمرحلتها ورمز خروجها وموضعها، ومثال يسببها
                           من البرامج المرجعية إن وُجد
  tools/options.md         خيارات سطر الأوامر من meem --list-options --json
  examples/manifest.json   كل مثال مشغَّل في الكتاب وفي examples/: ناتجه ورمز خروجه والإصدار الذي يعمل فيه

الاستعمال (من مجلد lang):  .env/bin/python -m my_compiler.scripts.gen_handbook
tests/test_docs.py يشغّل كل مثال ويقارنه، ويتحقق أن الصفحات المولَّدة والبيان مطابقة لما يولّده هذا الملف الآن.
"""

import ast
import json
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT = os.path.dirname(ROOT)
HANDBOOK = os.path.join(ROOT, "docs", "handbook")
# حزمة الإصدار التي يُقارن بها كل مثال؛ MEEM_RELEASE لحزمة في غير dist/ (مثل حزمة الإصدار المفكوكة)
RELEASE = os.environ.get("MEEM_RELEASE") or os.path.join(ROOT, "dist", "meem-linux-x86_64", "meem")
# الكتاب إنجليزي منذ 0.20.3 (meem/output/error)، وبقية docs/ وأدلة الترحيل القديمة بالوسوم العربية
PAIR = re.compile(r"```(?:meem|ميم)\n(.*?)```\s*\n\s*```(output|error|الناتج|خطأ)\n(.*?)```", re.S)

sys.path.insert(0, PROJECT)
from my_compiler import language                          # noqa: E402  (يسجّل كل المدمجات)
from my_compiler import __version__ as DEV_VERSION         # noqa: E402  (إصدار الشجرة: ما ليس في حزمة الإصدار)
from my_compiler.builtin_funcs import BUILTINS             # noqa: E402
from my_compiler.builtin_signatures import describe as describe_signatures   # noqa: E402
from my_compiler.tests.sources import as_program


def release_version():
    """رقم إصدار حزمة المقارنة نفسها (`meem --version`)، لا ثابتاً مكتوباً باليد يتقادم مع كل إصدار."""
    try:
        out = subprocess.run([RELEASE, "--version"], capture_output=True, text=True, timeout=120).stdout
    except (OSError, subprocess.SubprocessError):
        return DEV_VERSION
    found = re.search(r"(\d+\.\d+\.\d+)", out)
    return found.group(1) if found else DEV_VERSION


RELEASE_VERSION = release_version()

# مثال لكل مدمجة: مصدر يُشغَّل ويُسجَّل ناتجه
BUILTIN_EXAMPLES = {
    # النص بالبايت (0.14.0)
    "byte_len": 'print(len("meem"), byte_len("meem"))',
    "byte_at": 'print(byte_at("abc", 1))',
    "byte_slice": 'print(byte_slice("meem: 3", 0, 6))',
    "find_byte": 'print(find_byte("meem: 3", ":"), find_byte("meem", "x"))',
    "bytes": 'danger:\n    sh = bytes("ab")\n    print(sh)\n    free(sh)',
    "str_from_bytes": 'danger:\n    sh = bytes("meem")\n    value, err = str_from_bytes(sh)\n    if err != nil:\n        value = "?"\n    print(value)\n    free(sh)',
    "print": 'print("x =", 3, [1, 2], true)',
    "len": 'print(len("hello"), len([1, 2, 3]), len({"a": 1}))',
    "append": 'q = dynlist(1)\nappend(q, 2)\nprint(q)',
    "read_line": 'x = read_line()\nprint("[", x, "]")',
    "parse": 'n, err = parse("42", i64)\nif err != nil:\n    n = 0\nbad, err = parse("s", i64)\nif err != nil:\n    bad = -1\nprint(n + 1, bad)',
    "wrapping": 'print(wrapping(300, byte), wrapping(-1, u16))',
    "wrapping_add": 'print(wrapping_add(i8(127), i8(1)), wrapping_add(u8(250), 10))',
    "wrapping_sub": 'print(wrapping_sub(u8(0), 1))',
    "wrapping_mul": 'print(wrapping_mul(u8(16), 16), wrapping_mul(i64(4611686018427387904), 2))',
    "str": 'print(str(12) + str(0.5) + str(true))',
    "has": 'q = {"a": 1}\nprint(has(q, "a"), has(q, "b"))',
    "remove": 'q = dynmap("a": 1, "b": 2)\nprint(remove(q, "a"), q)\nl = dynlist("x", "y", "z")\nfirst = remove(l, 0)\nremove(l, 1)               // the result may be left unused\nprint(first, l)',
    "copy": 'a = dynlist(dynlist(1), dynlist(2))\nb = copy(a)\nappend(b[0], 9)\nprint(a, b)',
    "list_of": 'arena = arena(default)\nq = list_of([1, 2, 3], arena)\nprint(q)\nreset(arena)',
    "panic": 'print("before")\npanic("stopped here")',
    "new": 'm = new(41)\nprint(deref(m) + 1)\nfree(m)',
    "deref": 'm = new("text")\nprint(deref(m))\nfree(m)',
    "free": 'numbers = dynlist(1, 2, 3)\nprint(len(numbers))\nfree(numbers)          // optional: it only gives the memory back sooner',
    "substr": 'print(str(substr("hello world", 0, 5)) + "|" + str(substr("hello", 2)))',
    "split": 'print(split("a,b,,c", ","))',
    "join": 'print(join(["a", "b", "c"], " - "))',
    "replace": 'print(replace("a cat and a cat", "cat", "dog"))',
    "upper": 'print(upper("Meem meem"))',
    "lower": 'print(lower("MEEM meem"))',
    "concat": 'n = concat("x = ", 3, ", y = ", 4.5, system)\nprint(n)\nfree(n, system)',
    "sub": 'n = "hello world"\nprint(sub(n, 6) + "|" + sub(n, 0, 5))',
    "range": 'loop z in range(0, 3):\n    print(z)',
    "arena": 'arena = arena(default)\nclosure reset(arena)\nq = split("a b c", " ", arena)\nprint(q)',
    "tracker": 'k = tracker(default)\nm = new(1, k)\nfree(m, k)\nreset(k)\nprint("no leak")',
    "fixed_buffer": 'danger:\n    raw = alloc(byte, 256)\n    m = fixed_buffer(raw)\n    e = new(7, m)\n    print(deref(e))\n    reset(m)\n    free(raw)',
    "reset": 'arena = arena(default)\nq = list_of([1, 2], arena)\nprint(len(q))\nreset(arena)',
    "alloc": 'sh = alloc(i32, 3)\nsh[0] = 7\nprint(sh, len(sh))\nfree(sh)',
    "try_alloc": 'danger:\n    sh, e = try_alloc(i64, 4)\n    if e != nil:\n        panic("out of memory")\n    print(len(sh))\n    free(sh)',
    "alloc_raw": 'danger:\n    m = alloc_raw(i64, 2)\n    m[1] = 5\n    print(m[0] + m[1])\n    free(m)',
    "size_of": 'print(size_of(i64), size_of(i32), size_of(byte))',
    "c_str": 'danger:\n    e = c_str("meem")\n    print(from_c_str(e), e[0])\n    free(e)',
    "from_c_str": 'danger:\n    e = c_str("C")\n    n = from_c_str(e)\n    if n != nil:\n        print(n, len(n))\n    free(e)',
    "i64": 'print(i64(byte(200)) + 100, i64(true))',
    "f64": 'print(f64(7) / 2)',
    "message": '_, e = parse("x", i64)\nif e != nil:\n    print(message(e))',
    "cause": ('errors:\n    Unreadable\nfunc load() error?:\n    _, e = parse("x", i64)\n    if e != nil:\n'
              '        return error.Unreadable from e\n    return nil\nerr = load()\nif err != nil:\n    print(cause(err))'),
    "errno": 'import fs\n_, e = fs.read_file("missing.txt")\nif e != nil:\n    print(errno(e))',
    "error_name": '_, e = parse("x", i64)\nif e != nil:\n    print(error_name(e))',
    "slice": 'danger:\n    m = alloc_raw(i64, 3)\n    sh = slice(m, 3)\n    sh[2] = 9\n    print(sh)\n    free(m)',
    "raw_slice": 'extern func copy(n str) raw_pointer as "strdup"\nextern func ahrr_c(m raw_pointer) as "free"\nraw = copy("abc")\ndanger:\n    sh = raw_slice(raw, byte, 3)\n    print(sh)\nahrr_c(raw)',
    "chunk": 'sh = alloc(i64, 5)\nsh[3] = 3\nprint(chunk(sh, 2, 4))\nfree(sh)',
    "convert": 'danger:\n    m = alloc_raw(u8, 8)\n    m[0] = 1\n    z = convert(m, pointer[i64])\n    print(z[0])\n    free(m)',
    "i8": 'print(i8(100), u8(255))',
    "i16": 'print(i16(-30000))',
    "i32": 'print(i32(2000000000))',
    "u8": 'danger:\n    print(unchecked u8(256 + 7))',
    "u16": 'print(u16(65535))',
    "u32": 'print(u32(4000000000))',
    "u64": 'print(u64(9223372036854775807))',
    "f32": 'print(f32(0.1))',
    "eof": 'lines = 0\nloop:\n    if eof():\n        stop\n    _ = read_line()\n    lines += 1\nprint("lines:", lines)',
    "find": 'print(find("hello world", "wel"), find([5, 7, 9], 9), find([1], 4))',
    "contains": 'print(contains("meem", "y"), contains([1, 2], 3), contains({"a": 1}, "a"))',
    "trim": "print(\"[\" + trim(\"  text  \\n\") + \"]\")",
    "starts_with": 'print(starts_with("hello", "hel"), starts_with("hello", "lo"))',
    "ends_with": 'print(ends_with("file.txt", ".txt"), ends_with("file.txt", ".me"))',
    "insert": 'q = dynlist(1, 3)\ninsert(q, 1, 2)\ninsert(q, 3, 4)\nprint(q)',
    "sort": 'q = dynlist(3, 1, 2)\nsort(q)\nn = dynlist("b", "a")\nsort(n)\nprint(q, n)',
    "sorted": 'q = [3, 1, 2]\nprint(sorted(q), q)',
    "swap": 'q = dynlist("a", "b", "c")\nswap(&q, 0, 2)\nprint(q)',
    "char": 'print(char(65), char(0x1F600), char(-1), i64(\'A\'))',
    "reverse": 'q = dynlist(1, 2, 3)\nreverse(q)\nprint(q)',
    "sort_by": ("struct person:\n"
                "    name str\n"
                "    age i64\n"
                "func min(a person, b person) bool:\n"
                "    return a.age < b.age\n"
                "n = dynlist(person(\"Alice\", 30), person(\"Mona\", 25), person(\"Sarah\", 30))\n"
                "sort_by(n, min)\n"
                "loop sh in n:\n"
                "    print(sh.name, sh.age)"),
    "keys": 'q = {"a": 1, "b": 2}\nprint(keys(q))',
    "values": 'q = {"a": 1, "b": 2}\nprint(values(q))',
}
# مثال مشغَّل لكل دالة وثابت في الوحدات لا يكفيه «مثال: ← » في توثيقه (يُضاف بعد التوثيق في صفحة الوحدة)
MODULE_EXAMPLES = {
    ("fs", "read_file"): ("import fs\n"
                          "err = fs.write_file(\"note.txt\", \"first line\\nsecond line\\n\")\n"
                          "if err != nil:\n"
                          "    return err\n"
                          "n, err = fs.read_file(\"note.txt\")\n"
                          "if err != nil:\n"
                          "    return err\n"
                          "print(len(n), \"characters\")\n"
                          "_, e = fs.read_file(\"missing.txt\")\n"
                          "if e != nil:\n"
                          "    print(\"could not read:\", e)"),
    ("fs", "write_file"): ("import fs\n"
                           "err = fs.write_file(\"out.txt\", \"hello\\n\")\n"
                           "if err != nil:\n"
                           "    return err\n"
                           "err = fs.write_file(\"out.txt\", \"fallback\")\n"
                           "if err != nil:\n"
                           "    return err\n"
                           "value, err = fs.read_file(\"out.txt\")\n"
                           "if err != nil:\n"
                           "    return err\n"
                           "print(value)\n"
                           "e = fs.write_file(\"no_dir/out.txt\", \"s\")\n"
                           "if e != nil:\n"
                           "    print(\"could not write:\", e)"),
    ("fs", "append_file"): ('import fs\nerr = fs.append_file("log.txt", "first event\\n")\nif err != nil:\n    return err\n'
                           'err = fs.append_file("log.txt", "second event\\n")\nif err != nil:\n    return err\nvalue, err = fs.read_file("log.txt")\nif err != nil:\n    return err\nprint(value)'),
    ("fs", "file_exists"): ("import fs\n"
                            "err = fs.write_file(\"here.txt\", \"\")\n"
                            "if err != nil:\n"
                            "    return err\n"
                            "print(fs.file_exists(\"here.txt\"), fs.file_exists(\"missing.txt\"), fs.file_exists(\".\"))"),
    ("fs", "read_lines"): ("import fs\n"
                           "err = fs.write_file(\"list.txt\", \"bread\\nmilk\\ndates\")\n"
                           "if err != nil:\n"
                           "    return err\n"
                           "value, err = fs.read_lines(\"list.txt\")\n"
                           "if err != nil:\n"
                           "    return err\n"
                           "loop line in value:\n"
                           "    print(\"-\", line)"),
    ("fs", "list_dir"): ("import fs\n"
                         "err = fs.create_dir(\"images\")\n"
                         "if err != nil:\n"
                         "    return err\n"
                         "err = fs.write_file(\"images/b.png\", \"\")\n"
                         "if err != nil:\n"
                         "    return err\n"
                         "err = fs.write_file(\"images/a.png\", \"\")\n"
                         "if err != nil:\n"
                         "    return err\n"
                         "value, err = fs.list_dir(\"images\")\n"
                         "if err != nil:\n"
                         "    return err\n"
                         "print(value)\n"
                         "_, e = fs.list_dir(\"images/a.png\")\n"
                         "if e != nil:\n"
                         "    print(\"not a directory:\", e)"),
    ("fs", "create_dir"): ("import fs\n"
                           "err = fs.create_dir(\"out\")\n"
                           "if err != nil:\n"
                           "    return err\n"
                           "e = fs.create_dir(\"out\")\n"
                           "if e != nil:\n"
                           "    print(\"a second time:\", e)\n"
                           "e = fs.create_dir(\"no/sub\")\n"
                           "if e != nil:\n"
                           "    print(\"without the parent:\", e)"),
    ("fs", "remove_file"): ("import fs\n"
                            "err = fs.write_file(\"temp.txt\", \"s\")\n"
                            "if err != nil:\n"
                            "    return err\n"
                            "err = fs.remove_file(\"temp.txt\")\n"
                            "if err != nil:\n"
                            "    return err\n"
                            "print(fs.file_exists(\"temp.txt\"))\n"
                            "e = fs.remove_file(\"temp.txt\")\n"
                            "if e != nil:\n"
                            "    print(\"a second time:\", e)"),
    ("os", "DateTime"): ("import os\n"
                         "tt = os.now()\n"
                         "print(tt.month >= 1 and tt.month <= 12, tt.day >= 1 and tt.day <= 31, tt.hour < 24, tt.minute < 60)"),
    ("os", "exit"): 'import os\nprint("before exiting")\nos.exit(4)\nprint("not printed")',
    ("os", "sleep"): ('import os\nstart = os.monotonic()\nos.sleep(50)\nprint(os.monotonic() - start >= 0.05)'),
    ("math", "format_int"): ("import math\n"
                             "loop z in [7, 42, 1234]:\n"
                             "    print(\"[\" + math.format_int(z, 4, false) + \"]\", math.format_int(z, 4, true))"),
    ("random", "seed"): ('import random\nrandom.seed(42)\na = random.randint(1, 100)\nrandom.seed(42)\n'
                         'b = random.randint(1, 100)\nprint(a == b)'),
    ("math", "pi"): 'import math\nprint(math.format_float(math.pi, 5), math.format_float(2 * math.pi * 3.0, 2))',
    ("math", "e"): 'import math\nprint(math.format_float(math.e, 5), math.format_float(math.log(math.e), 1))',
}

# أكثر الرسائل ظهوراً في البرامج المرجعية (عُدّت بـ build_catalog) مما ليس في errors/common.md: مثال يسبب كلاً منها
# (0.17.0: الدرجات التي خرجت من الوضع الافتراضي إلى --warn-unproven لا مثال لها هنا، فأمثلة الفهرس
#  تُشغَّل بلا خيارات؛ وجدول مصائر التحذيرات في docs/release-0.17.0.md)
CATALOG_EXAMPLES = [
    ("A builtin's argument of another type", 'print(len(5))'),
    ("A function's argument of another type", 'func twice(x i64) i64:\n    return x * 2\nprint(twice("two"))'),
    ("A struct that is not defined", 'n = point(1, 2)'),
    ("Something else was expected (syntax)", 'print(1 2)'),
    ("An operation the types do not support", 'print(true * 2)'),
    ("An error main does not handle", 'n, err = parse("not a number", i64)\nif err != nil:\n    return err'),
    ("no_default mode", 'no_default\nq = [1, 2]'),
    ("A missing key (runtime)", 'q = {"a": 1}\nprint(q["b"])'),
    # منذ 0.8.0: مثال لكل رسالة ظهرت مرتين على الأقل في مخرجات البرامج المرجعية ولا مثال لها في الكتاب؛ والعنصر الثالث
    # جزء من نص الرسالة: التوليد يفشل إن لم يطبعه المثال
    ("A builtin's argument must be a str", 'print(upper(5))', "argument number 1 to 'upper' must be a str but the type 'i64' was found"),
    ("A name the module does not show", 'import math\nprint(math.root_c(4.0))', "the module 'math' does not hold 'root_c'"),
    ("A field with no type (a removed form)", 'struct point:\n    x\n    y i64\nn = point(1, 2)\nprint(n.y)', "the field 'x' in the struct 'point' has no type"),
    ("An expression that does no work (error)", 'x = 1\nx + 1\nprint(x)', "this expression does no work as a statement of its own"),
    ("A type not allowed in an extern signature", 'extern "c" func length_c(n list[i64]) i64 as "strlen"', "the type 'list[i64]' in the parameter 'n' of the extern function 'length_c': is not passed to C"),
    ("An imported name without its module", 'import math\nprint(sqrt(4.0))', "'sqrt' belongs to the module 'math'. write math.sqrt"),
    ("A cstruct field with no layout in C", 'cstruct window:\n    address str', "it has no layout in C"),
    ("A fraction outside the integer range (runtime)", 'import math\nx = 1.0\nloop z in range(0, 30):\n    x = x * 10000000000.0\nprint(math.trunc(x))', "cannot convert the fraction 9.999999999999998e+299 to an integer: outside the integer range, or not a number"),
    ("Changing a list that never changes", 'a = [1, 2]\nappend(a, 3)\nprint(a)', "'a' is a list, and a list never changes"),
    ("A list given away and used again", 'struct box:\n    items dynlist[i64]\nq = dynlist(1)\nb = box(q)\nprint(b, q)', "'q' is used after it moved to 'box'"),
    ("A list moved in a loop", 'all = dynlist[dynlist[i64]]()\nq = dynlist(1)\nloop z in range(2):\n    append(all, q)\nprint(all)', "so the next round of this loop may find it empty"),
    ("Changing a list while a loop goes over it", 'q = dynlist(1, 2)\nloop z in q:\n    append(q, z)', "'q' changes while a loop goes over it"),
    ("Using a value after freeing it", 'q = dynlist(1, 2)\nfree(q)\nprint(len(q))', "is used after it was freed"),
    ("Overflowing 64 bits (runtime)", 'x = 9223372036854775807\nprint(x + 1)', "the type 'i64' overflowed in the operation '+'"),
    ("A field's value of another type", 'struct person:\n    name str\n    age i64\nsh = person("Sarah", "thirty")', "the value of the field 'age' is of type 'str' but the field in the struct 'person' is of type 'i64'"),
    ("A field that does not exist", 'struct point:\n    x i64\nn = point(1)\nprint(n.z)', "the struct 'point' has no field named 'z'"),
    ("The type of the returned value", 'func half(x i64) i64:\n    return "half"\nprint(half(4))', "the returned value's type 'str' does not match the declared return type 'i64' of the function 'half'"),
    ("A value that cannot be printed", 'func log_line():\n    x = 1\nprint("the result:", log_line())', "argument number 2 to 'print' cannot be printed: the function 'log_line' returns nothing"),
    ("Changing a constant", 'const limit = 10\nlimit = 20', "the value of the constant 'limit' cannot be changed"),
    ("An allocator of another type", 'm = new(1, 5)', 'allocator'),
    ("Dereferencing a nil pointer (runtime)", 'm pointer[i64] = nil\nprint(deref(m))', "dereferencing a pointer whose value is nil (check it first: pointer != nil)"),
    ("A statement that is not simple after closure", 'closure if true:\n    print(1)', "after 'closure' comes one simple statement: a function call or an assignment"),
    # 0.20.0 (البند 1): لا متغيرات عامة؛ نظيرها معامل للقراءة تغيّره الدالة (والإصلاح: «&»)
    ("Changing a read-only parameter", 'func inc(x i64):\n    x += 1\nn = 0\ninc(n)\nprint(n)', "the parameter 'x' is read-only and '+=' changes it"),
    ("An unknown type", 'x Numeric = 1', "unknown type 'Numeric'"),
    ("A type written in the wrong form", 'q list[i64, str] = []', "the form of the type 'list[i64, str]' is not correct"),
    ("A required field left out", 'struct point:\n    x i64\n    y i64\nn = point(x = 1)', "the field 'y' of the struct 'point' has no default value and its value must be passed"),
    ("Named values for something that is not a struct", 'func add(a i64, b i64) i64:\n    return a + b\nprint(add(a = 1, b = 2))', "named values (name = value) are only for building structs, and 'add' is not a struct"),
    ("The result of new dropped (error)", 'new(5)\nprint("done")', "the result of 'new' is dropped: the slot cannot be reached or freed after this line"),
    ("A bitwise operation on something that is not an integer", 'print(1.5 & 1)', "the bitwise operation '&' is only for integers but the type 'f64' was found"),
    ("A builtin that allocates with no allocator in no_default", 'no_default\nn = str(5)', "'str' with no allocator allocates from the default one (or frees to it): the unit is in no_default mode (nothing allocates from the default allocator)"),
    ("copy on something that is not a container", 'print(copy(5))', "'copy' works with lists, maps, structs, arrays and strings but the type 'i64' was found"),
    ("The module does not hold the name", 'import math\nprint(math.square_root(4.0))', "the module 'math' does not hold 'square_root'"),
    ("The removed operator ..", 'print("a" .. "b")', 'the \'..\' operator was removed from the language: use "+" between two strings, or a comma inside print'),
    ("A text that is not closed", 'print("mrhba)', "an unclosed double quote"),
    ("An incomplete expression", 'x = 1 +\nprint(x)', "an incomplete expression: expected a value but found the end of the line"),
    ("A module where a value is needed", 'import math\nx = math\nprint(x)', "'math' is an imported module, not a value"),
    ("A type that takes no item types", 'x i64[str] = 1', "the type 'i64' does not take item types in brackets"),
    ("A comparison that is not supported", 'a = [1]\nb = [2]\nprint(a < b)', "the comparison '<' is not supported for the type 'list[i64]'"),
    ("A struct defined twice", 'struct point:\n    x i64\nstruct point:\n    y i64', "is already defined"),
    ("Comparing two different types", 'print(1 == "1")', "cannot compare the different types 'i64' and 'str'"),
    ("Items of different types", 'q = [1, "two", 3]', "every item of the list must be of the same type (expected 'i64' and found 'str')"),
    ("An array of another size", 'm array[i64, 3] = [1, 2]', "the array is declared with size 3 but the value holds 2 items"),
    ("A loop variable of another type", 'z = "text"\nloop z in range(0, 3):\n    print(z)', "the loop variable 'z' was defined earlier with the type 'str' and cannot take items of type 'i64'"),
    ("A struct that holds itself", 'struct node:\n    value i64\n    next node', "holds itself by value in the field"),
    ("join on something that is not a list of strings", 'print(join([1, 2], ","))', "argument number 1 to 'join' must be a list of strings but the type 'list[i64]' was found"),
    ("append on something that is not a list", 'n = "text"\nappend(n, "s")', "'append' only works with lists but 'n' is of type 'str'"),
    ("A range step of zero", 'loop z in range(0, 10, 0):\n    print(z)', "the step of 'range' cannot be zero"),
    ("A command where a value is needed", 'x = print("a")', "'print' is a command, not a function that returns a value"),
]

# الأمثلة تُشغَّل بإدخال فارغ (كما في tests/test_docs.py): اقرأ ترجع نصاً فارغاً، وانتهى_الدخل صواب
STDIN_FOR = {}


EXAMPLE_FLAGS = ("--debug-mem", "--strict")      # كما يشغّل tests/test_examples.py أمثلة examples/


def run(source, meem=None, stdin="", flags=()):
    """(stdout، stderr، رمز الخروج) لمصدر في مجلد مؤقت؛ بالمجمّع الجاري أو بحزمة."""
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "example.me")
        with open(path, "w", encoding="utf-8") as f:
            f.write(source)
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONPATH=PROJECT)
        env.pop("MEEM_PATH", None)
        command = ([meem, "run", path] if meem else
                   [sys.executable, "-m", "my_compiler.main", "run", path]) + list(flags)
        proc = subprocess.run(command, input=stdin.encode("utf-8"), capture_output=True, cwd=tmp, env=env, timeout=60)
        return proc.stdout.decode("utf-8"), proc.stderr.decode("utf-8"), proc.returncode


def example_block(source, stdin=""):
    # 0.20.0 (البند 1): أمثلة هذا الملف قصيرة بلا main، فتُلفّ جملها في  func main():‎ بمحوّل الترحيل
    # نفسه قبل التشغيل والعرض — فما في الكتاب صيغة 0.20 كاملة (ومثالٌ فيه main أصلاً يبقى كما هو)
    # ثم محوّل 0.21: ما فيه مؤشرات أو مخصصات يُلفّ في danger (tests/sources.py)
    source = as_program(source)
    out, err, code = run(source, stdin=stdin)
    if code == 0 and not err:
        return f"```meem\n{source}\n```\n\n```output\n{out}```\n"
    return f"```meem\n{source}\n```\n\n```error\n{error_body(code, out, err)}```\n"


def error_body(code, out, err):
    """كتلة ```error: رمز الخروج ثم stdout ثم stderr كما هما (tests/test_docs.py يقرؤها بـ parse_error_body)."""
    return f"exit code: {code}\n--- stdout ---\n{out}--- stderr ---\n{err}"


def parse_error_body(body):
    head, rest = body.split("\n", 1)
    code = int(head.split(":")[1])
    out, err = rest[len("--- stdout ---\n"):].split("--- stderr ---\n", 1)
    return code, out, err


# ------------------------------------------------------------------ المدمجات

def builtins_page(catalog):
    lines = ["# Builtins", "",
             "**Generated** from `builtin_funcs.BUILTINS` and `builtin_signatures.py` by `scripts/gen_handbook.py`; not edited by",
             "hand. A builtin needs no import. Every example is run by `tests/test_docs.py`. The errors listed for a builtin are the",
             "messages of its source (the index: [../errors/catalog.md](../errors/catalog.md)).", "",
             "In a signature, `[...]` around a parameter means it may be left out, `...` that it repeats, and a parameter with no name",
             "is a type you write (`parse(text, i64)`). A capital letter stands for the type of your value.", ""]
    seen = set()
    for name, b in sorted(BUILTINS.items(), key=lambda kv: kv[0]):
        if b.internal or id(b) in seen or name != b.names[0]:
            continue
        seen.add(id(b))
        lines += [f"## `{name}`", ""]
        lines += [f"- `{form['label']}`" for form in describe_signatures(name)] + [""]
        lines += [b.summary, ""]
        if getattr(b, "takes_allocator", False):
            if not b.requires_allocator:
                lines += ["The last allocator is optional (it is known by its type): what is built comes from it, or from the default one.", ""]
        errors = sorted({e["message"] for e in catalog if e["owner"] == type(b).__name__})
        if errors:
            lines += ["**Its errors:**", ""] + [f"- {m}" for m in errors] + [""]
        source = BUILTIN_EXAMPLES.get(name)
        if source:
            lines += [example_block(source, STDIN_FOR.get(name, ""))]
        else:
            lines += ["(no example yet)", ""]
    return "\n".join(lines).rstrip() + "\n"


# ------------------------------------------------------------------ الوحدات القياسية

def module_info(name):
    proc = subprocess.run([sys.executable, "-m", "my_compiler.main", "--list-module", name, "--json"],
                          capture_output=True, cwd=PROJECT, env=dict(os.environ, PYTHONPATH=PROJECT), timeout=60)
    return json.loads(proc.stdout.decode("utf-8"))


def module_page(name):
    info = module_info(name)
    lines = [f"# The module `{name}`", "",
             f"**Generated** from the doc comments in `stdlib/{name}.me` (`meem --list-module {name} --json`). It is imported with",
             f"`import {name}`, and its functions are called `{name}.fn(...)`. A longer explanation is in [../../stdlib.md](../../stdlib.md).", ""]
    for fn in info.get("functions", []):
        lines += [f"## `{fn['name']}`", "", f"`func {fn['usage']}" + (f" {fn['returns']}`" if fn["returns"] else "`"), ""]
        examples = []
        for doc in fn.get("doc", []):
            m = re.match(r"\s*example:\s*(.+?)\s+←\s+(.+)$", doc)
            if m:
                examples.append((m.group(1), m.group(2)))
            else:
                lines.append(doc)
        lines.append("")
        if fn["params"] and fn["params"][-1]["type"] == "allocator":
            lines += ["The last allocator is optional: if it is left out, the default one is used.", ""]
        for expr, result in examples:
            source = f"import {name}\nprint({name}.{expr})" if expr.split("(")[0] == fn["name"] else \
                f"import {name}\nprint({expr})"
            lines.append(example_block(source))
        if (name, fn["name"]) in MODULE_EXAMPLES:
            lines.append(example_block(MODULE_EXAMPLES[(name, fn["name"])]))
    for const in info.get("constants", []):
        lines += [f"## `{const['name']}` (const)", "", f"Type: `{const.get('type')}`. " + " ".join(const.get("doc", [])), ""]
        if (name, const["name"]) in MODULE_EXAMPLES:
            lines.append(example_block(MODULE_EXAMPLES[(name, const["name"])]))
    for struct in info.get("structs", []):
        fields = ", ".join(f"`{f['name']} {f['type']}`" for f in struct.get("fields", []))
        lines += [f"## `{struct['name']}` (struct)", "", fields, ""] + list(struct.get("doc", [])) + [""]
        if (name, struct["name"]) in MODULE_EXAMPLES:
            lines.append(example_block(MODULE_EXAMPLES[(name, struct["name"])]))
    return "\n".join(lines).rstrip() + "\n"


# ------------------------------------------------------------------ فهرس الأخطاء

SOURCES = ("lexer.py", "parser.py", "semantic_analyzer.py", "builtin_funcs.py", "lowlevel.py", "allocators.py",
           "collection_builtins.py", "std_intrinsics.py", "modules.py", "codegen.py", "runtime_lib.py", "dict_impl.py",
           "target_os.py", "main.py", "memory_check.py", "ownership.py")
COMPILE_CALLS = {"raise_error", "report", "make_error", "no_default_error", "error", "removed_form", "unsafe_error"}
# warn_advisory: غلاف warn للتحذير الاستشاري (0.17.0)؛ ونصوصه تُجمع كما تُجمع نصوص warn
WARN_CALLS = {"warn", "warn_advisory"}
RUNTIME_CALLS = {"emit_runtime_error_if": 2, "emit_runtime_error": 1, "runtime_text": 0}
PHASE_OF = {"lexer.py": "lexical", "parser.py": "syntax", "codegen.py": "codegen", "main.py": "command line"}


def template(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts = []
        for value in node.values:
            parts.append(value.value if isinstance(value, ast.Constant) else "…")
        return "".join(parts)
    return None


def templates(node, assigns, depth=0):
    """
    قوالب نص الرسالة في وسيط نداء (منذ 0.8.0): النص الحرفي، وفرعا الشرط (ا if ش else ب)، والدمج بـ +، والمتغير المحلي
    بكل ما أُسند إليه في دالته. وما لا يُعرف «…» (فالدمج الذي كله «…» يُهمل لاحقاً).
    """
    if depth > 4:
        return ["…"]
    single = template(node)
    if single is not None:
        return [single]
    if isinstance(node, ast.IfExp):
        return templates(node.body, assigns, depth + 1) + templates(node.orelse, assigns, depth + 1)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return [a + b for a in templates(node.left, assigns, depth + 1) for b in templates(node.right, assigns, depth + 1)]
    if isinstance(node, ast.Name) and node.id in assigns:
        found = []
        for value in assigns[node.id]:
            found += [t for t in templates(value, assigns, depth + 1) if t != "…"]
        return found or ["…"]
    return ["…"]


def _local_assigns(function):
    """{الاسم: [القيم المسندة إليه]} في دالة (بلا الدوال المتداخلة فيها)."""
    assigns = {}
    for node in ast.walk(function):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            assigns.setdefault(node.targets[0].id, []).append(node.value)
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Tuple) \
                and isinstance(node.value, ast.Tuple) and len(node.targets[0].elts) == len(node.value.elts):
            for target, value in zip(node.targets[0].elts, node.value.elts):
                if isinstance(target, ast.Name):
                    assigns.setdefault(target.id, []).append(value)
        elif isinstance(node, ast.For) and isinstance(node.iter, (ast.Tuple, ast.List)):
            # for رمز, رسالة in ((ا, "..."), (ب, "...")): كل عنصر من الأزواج قيمة للمتغير المقابل
            targets = node.target.elts if isinstance(node.target, ast.Tuple) else [node.target]
            for item in node.iter.elts:
                values = item.elts if isinstance(item, ast.Tuple) else [item]
                for target, value in zip(targets, values):
                    if isinstance(target, ast.Name):
                        assigns.setdefault(target.id, []).append(value)
    return assigns


KIND_PHASE = {"PHASE_LEXICAL": "lexical", "PHASE_SYNTAX": "syntax", "PHASE_SEMANTIC": "semantic", "PHASE_CODEGEN": "codegen"}


def scan_python():
    found = []
    for name in SOURCES:
        path = os.path.join(ROOT, name)
        tree = ast.parse(open(path, encoding="utf-8").read())
        owners, funcs, scopes = {}, {}, {}
        for cls in ast.walk(tree):
            if isinstance(cls, ast.ClassDef):
                for child in ast.walk(cls):
                    owners[id(child)] = cls.name
        # الدالة المحيطة (الأعمق): الموضع في الفهرس «الملف (الدالة)» لا رقم السطر، كي لا يتغير مع كل تعديل
        def mark(node, name, scope):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    inner, inner_scope = child.name, _local_assigns(child)
                else:
                    inner, inner_scope = name, scope
                funcs[id(child)] = inner
                scopes[id(child)] = inner_scope
                mark(child, inner, inner_scope)
        mark(tree, None, {})

        def add(arg, phase, code, node):
            for text in templates(arg, scopes.get(id(node), {})):
                found.append((text, phase, code, name, funcs.get(id(node)), owners.get(id(node))))

        for node in ast.walk(tree):
            # رسائل المالك الواحد (ownership.py): «def say_…» ترجع (الرسالة، التلميح، الطول)
            if isinstance(node, ast.Return) and isinstance(node.value, ast.Tuple) and (funcs.get(id(node)) or "").startswith("say_"):
                add(node.value.elts[0], "semantic", 2, node)
                continue
            if not isinstance(node, ast.Call) or not node.args:
                continue
            if isinstance(node.func, ast.Name):
                callee = node.func.id
                if callee in ("lex_error", "EscapeError"):
                    add(node.args[0], "lexical", 2, node)
                elif callee in ("runtime_id", "runtime_label"):
                    add(node.args[0], "runtime", 3, node)
                elif callee == "_emit_not_empty" and len(node.args) > 3:
                    add(node.args[3], "runtime", 3, node)
                elif callee == "fail":           # دالة محلية تبلّغ خطأ ترجمة (المولّد، وإنشاء الهيكل في المحلل)
                    add(node.args[0], PHASE_OF.get(name, "semantic"), 2, node)
                elif callee == "CompilerError":
                    kind = next((k.value for k in node.keywords if k.arg == "kind"), None)
                    phase = KIND_PHASE.get(getattr(kind, "id", None)) or (kind.value if isinstance(kind, ast.Constant)
                                                                        else "semantic")
                    severity = next((k.value for k in node.keywords if k.arg == "severity"), None)
                    if getattr(severity, "id", None) == "SEVERITY_WARNING":
                        phase = "warning"
                    if phase in PHASE_ORDER:
                        add(node.args[0], phase, 0 if phase == "warning" else 2, node)
                continue
            if not isinstance(node.func, ast.Attribute):
                continue
            attr = node.func.attr
            if attr in RUNTIME_CALLS:
                index = RUNTIME_CALLS[attr]
                if len(node.args) > index:
                    add(node.args[index], "runtime", 3, node)
                continue
            if attr == "check_assignable" and len(node.args) > 3:
                add(node.args[3], "semantic", 2, node)
                continue
            if attr in COMPILE_CALLS | WARN_CALLS:
                if name == "main.py" and attr != "error":
                    continue
                warn = attr in WARN_CALLS
                phase = "warning" if warn else PHASE_OF.get(name, "semantic")
                add(node.args[0], phase, 0 if warn else (1 if name == "main.py" else 2), node)
    return found


def scan_stdlib():
    """رسائل خطا_قاتل في الوحدات القياسية، بقالبها كما يحسبه المولّد (builtin_funcs.fatal_template)."""
    from my_compiler.parser import parse_code
    from my_compiler.ast_nodes import ASTNode, FuncCallNode
    from my_compiler.builtin_funcs import fatal_template
    found = []
    for name in sorted(os.listdir(os.path.join(ROOT, "stdlib"))):
        with open(os.path.join(ROOT, "stdlib", name), encoding="utf-8") as f:
            stack = list(parse_code(f.read()))
        while stack:
            node = stack.pop()
            if isinstance(node, (list, tuple)):
                stack.extend(node)
                continue
            if not isinstance(node, ASTNode):
                continue
            if isinstance(node, FuncCallNode) and node.name == "panic" and node.args:
                text = fatal_template(node.args[0])
                if text:
                    found.append((text, "runtime", 3, f"stdlib/{name}", None, None))
            stack.extend(v for v in vars(node).values() if isinstance(v, (ASTNode, list, tuple)))
    return found


def reference_outputs():
    texts = []
    base = os.path.join(ROOT, "tests", "programs")
    for root, dirs, files in os.walk(base):
        dirs.sort()                 # ترتيب ثابت في كل نظام ملفات: الفهرس يذكر أول برنامج بكل رسالة
        for f in sorted(files):
            if f.endswith(".out"):
                with open(os.path.join(root, f), encoding="utf-8") as fh:
                    texts.append((os.path.relpath(os.path.join(root, f[:-4] + ".me"), ROOT), fh.read()))
    return texts


PHASE_ORDER = {"lexical": 0, "syntax": 1, "semantic": 2, "warning": 3, "codegen": 4, "runtime": 5, "command line": 6}


def scanned_messages():
    """كل رسالة ثابتة القالب في مصادر المجمّع والمكتبة القياسية، مرة لكل (المرحلة، النص)، بأول موضع لها."""
    found, seen = [], set()
    for text, phase, code, source, line, owner in scan_python() + scan_stdlib():
        text = " ".join(text.split())
        if not re.sub(r"%[-.*0-9]*l*[a-z]|…|[\W_]", "", text) or (phase, text) in seen:   # بلا نص ثابت (%.*s)
            continue
        seen.add((phase, text))
        found.append({"message": text, "phase": phase, "exit": code, "source": f"{source} ({line})" if line else source,
                      "owner": owner})
    return found


def build_catalog():
    """الفهرس: كل رسالة بمعرّفها الثابت من سجلّ message_ids.py، وأول برنامج مرجعي يطبعها (بمعرّفها في خرجه)."""
    from my_compiler.message_ids import MESSAGES
    from my_compiler import warning_policy
    ids = {(phase, text): ident for ident, phase, text in MESSAGES}
    outputs = reference_outputs()
    entries = []
    for entry in scanned_messages():
        ident = ids.get((entry["phase"], entry["message"]))
        marker = f" {ident}]" if ident else None
        entry["id"] = ident or "—"
        if warning_policy.severity(ident) == "error":
            entry["exit"] = 2       # تحذير صار خطأ ترجمة بسياسة التحذيرات (0.17.0، warning_policy.py)
        entry["example"] = next((path for path, out in outputs if marker and marker in out), None)
        entries.append(entry)
    entries.sort(key=lambda e: (PHASE_ORDER.get(e["phase"], 9), e["id"]))
    return entries


def catalog_page(entries):
    lines = ["# Index of error and warning messages", "",
             "**Generated** from the sources of the compiler and the standard library by `scripts/gen_handbook.py` (every call that",
             "reports a message with a fixed text; `…` stands for a part that varies). It is not edited by hand.", "",
             "- **The id** is fixed (since 0.8.0): the compiler prints it in the message's tag (`[semantic error E0123]`) and in",
             "  `--check --json` (the field `id`), and its one register is `message_ids.py`. It does not change when a message's text is",
             "  improved, and the id of a removed message is never used again. A message your program writes itself (`panic`) has no id.",
             "- **The exit code** is 2 for compile errors (nothing ran), 3 for runtime errors, 1 for the command line, and 0 for a",
             "  warning (2 with `--strict`, except advisory ones). ([cli.md](../../cli.md))",
             "- **A message in the section \"warning\" with exit code 2** is a warning that became **a compile error** under the warning",
             "  policy (since 0.17.0, `my_compiler/warning_policy.py`): its phase in the register stays \"warning\" because its id does not",
             "  change. One with exit code 0 is either behind `--warn-unproven`, and not shown by default, or a default warning.",
             "- **An example that causes it** is the first reference program in `tests/programs/` that prints its id; \"—\" when no program",
             "  prints it yet. Common errors, with their cause and fix as tested examples, are in [common.md](common.md).",
             "- The messages of the phase `codegen`, except a missing external symbol, are a safety net: no program that passes the",
             "  semantic check reaches them.", ""]
    lines += ["## The most frequent messages, with an example", "",
              "Counted in the outputs of the reference programs. Those in [common.md](common.md) are not repeated here:", ""]
    for title, source, *want in CATALOG_EXAMPLES:
        block = example_block(source)
        if want and want[0] not in block:
            raise SystemExit(f"مثال الفهرس «{title}» لا يطبع رسالته: {want[0]}")
        lines += [f"### {title}", "", block]
    phase = None
    for e in entries:
        if e["phase"] != phase:
            phase = e["phase"]
            lines += ["", f"## {phase}", "", "| Id | Message | Exit code | Source | An example that causes it |", "|---|---|---|---|---|"]
        message = e["message"].replace("|", "\\|")
        example = f"`{e['example']}`" if e["example"] else "—"
        lines.append(f"| `{e['id']}` | {message} | {e['exit']} | `{e['source']}` | {example} |")
    covered = sum(1 for e in entries if e["example"])
    lines += ["", f"Messages: {len(entries)}; with an example in the reference programs: {covered}."]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ المفردات

def lexicon_page():
    d = language.describe_language()
    esc = lambda t: str(t).replace("|", "\\|")
    lines = ["# Vocabulary", "",
             "**Generated** from `language.describe_language()` (what `meem --list-keywords --json` prints); `tests/test_language.py`",
             "checks that it matches what the lexer and the parser know.", "",
             f"- Files end in `{d['file_extension']}`. A comment is `{d['comment']}` to the end of the line, "
             f"`{d['block_comment']['open']} ... {d['block_comment']['close']}` over several lines "
             f"({'they nest' if d['block_comment']['nested'] else 'they do not nest'}), "
             f"and `{d['block_comment']['shebang']}` on the first line of the file only.",
             f"- Blocks are made by indentation after `:`, not by braces: a level is {d['indent']['unit']} spaces, and a tab counts as "
             f"{d['indent']['tab_width']}.",
             "- A text goes between `\"` and `\"`, and a character between `'` and `'`. The escapes inside both are `\\n` `\\r` `\\t` `\\\\` `\\'` `\\\"`"
             " `\\0`, and `\\xHH` with two hexadecimal digits or `\\uHHHH` with four for a character by its code point (`\\x41` is `A`)"
             " (since 0.8.0). An incomplete numeric escape is a lexical error, and any other escape stays as written.",
             "- A name is a run of ASCII characters (digits and `_` among them) that ends at a space or at one of these: "
             + " ".join(f"`{c}`" for c in d["identifier_stop_chars"] if c.isascii()) + "." if d.get("identifier_stop_chars") else "", "",
             "## Keywords", "",
             "A \"contextual\" word is an ordinary name outside its own form; the others are reserved.", "",
             "| Word | Other forms | Kind | Contextual | Description |", "|---|---|---|---|---|"]
    for k in d["keywords"]:
        lines.append(f"| `{k['word']}` | {', '.join(k['aliases']) or '—'} | {k['kind']} | {'yes' if k['contextual'] else '—'} "
                     f"| {esc(k['description'])} |")
    for c in d["compound_keywords"]:
        lines.append(f"| `{c['words']}` | — | {c['kind']} | — | {esc(c['description'])} |")
    lines += ["", "## Constants", "", "| Name | Type | Description |", "|---|---|---|"]
    lines += [f"| `{c['word']}` | {c['type']} | {esc(c['description'])} |" for c in d["constants"]]
    lines += ["", "## Types", "", "| Type | Description |", "|---|---|"]
    lines += [f"| `{t['word']}` | {esc(t['description'])} |" for t in d["types"]]
    lines += ["", "The forms of compound types:", "", "| Form | Example |", "|---|---|"]
    lines += [f"| `{f['form']}` | `{f['example']}` |" for f in d["type_forms"]]
    lines += ["", "The types of `extern` signatures and what they are in C:", "", "| Type | C |", "|---|---|"]
    lines += [f"| `{t['word']}` | {esc(t['c_type'])} |" for t in d["extern_types"]]
    lines += ["", "## Operators", "", "| Symbol | Kind | Description |", "|---|---|---|"]
    lines += [f"| `{esc(o['symbol'])}` | {o['kind']} | {esc(o['description'])} |" for o in d["operators"]]
    lines += ["", "Punctuation: " + " ".join(f"`{p}`" for p in d["punctuation"]) + "."]
    lines += ["", "## Standard errors", "",
              "Defined in every program, with no `errors:` block (`error.NotFound`):", "", "| Name | Meaning |", "|---|---|"]
    lines += [f"| `{e['name']}` | {esc(e['description'])} |" for e in d["standard_errors"]]
    lines += ["", "The builtins are in [../stdlib/builtins.md](../stdlib/builtins.md)."]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ الخيارات

def options_page():
    proc = subprocess.run([sys.executable, "-m", "my_compiler.main", "--list-options", "--json"], capture_output=True,
                          cwd=PROJECT, env=dict(os.environ, PYTHONPATH=PROJECT), timeout=60)
    info = json.loads(proc.stdout.decode("utf-8"))
    lines = ["# Command-line options", "",
             f"**Generated** from `meem --list-options --json` (contract {info.get('contract')}; explained in",
             "[../../cli.md](../../cli.md) and [contract-4.md](contract-4.md)).", "",
             "| Option | Value | Scope | Since | Description |", "|---|---|---|---|---|"]
    for o in info["options"]:
        value = o.get("value") or ("—" if not o.get("takes_value") else "a value")
        lines.append(f"| `{o['name']}` | {value} | {o.get('scope')} | {o.get('since') or '—'} | "
                     f"{o.get('description', '').replace('|', '\\|')} |")
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ البيان

def manifest(pages):
    items = []
    for page in sorted(pages):
        with open(os.path.join(HANDBOOK, page), encoding="utf-8") as f:
            text = f.read()
        title = next((l[2:].strip() for l in text.splitlines() if l.startswith("# ")), page)
        topic = page.split("/")[0] if "/" in page else "global"
        for index, (source, kind, expected) in enumerate(PAIR.findall(text), 1):
            items.append(_entry(f"docs/handbook/{page}#{index}", title, topic, source, ()))
    examples = os.path.join(ROOT, "examples")
    for root, dirs, files in os.walk(examples):
        dirs[:] = sorted(d for d in dirs if d != "apps")    # برامج كاملة بوسائط وملفات: tests/test_apps.py
        for f in sorted(files):
            if f.endswith(".me"):
                path = os.path.join(root, f)
                with open(path, encoding="utf-8") as fh:
                    source = fh.read()
                items.append(_entry(os.path.relpath(path, ROOT), f[:-2], os.path.basename(root), source, EXAMPLE_FLAGS))
    return items


def _tags(source):
    words = ("closure", "arena", "free", "danger", "extern", "cstruct", "struct", "func", "import", "for", "while", "map",
             "pointer", "slice", "no_default")
    return [w for w in words if w in source]


def _entry(path, title, topic, source, flags):
    out, err, code = run(source, flags=flags)
    version = DEV_VERSION
    if os.path.exists(RELEASE) and run(source, meem=RELEASE, flags=flags) == (out, err, code):
        version = RELEASE_VERSION
    return {"path": path, "title": title, "topic": topic, "tags": _tags(source), "flags": list(flags), "stdout": out,
            "stderr": err, "exit": code, "version": version}


def generated():
    """الصفحات المولَّدة: {المسار داخل الكتاب: النص}."""
    catalog = build_catalog()
    pages = {"stdlib/builtins.md": builtins_page(catalog), "errors/catalog.md": catalog_page(catalog),
             "tools/options.md": options_page(), "language/01-lexicon.md": lexicon_page()}
    for name in sorted(os.listdir(os.path.join(ROOT, "stdlib"))):
        if name.endswith(".me"):
            stem = name[:-len(".me")]
            pages[f"stdlib/{stem}.md"] = module_page(stem)
    return pages


def main(argv):
    pages = generated()
    for rel, text in pages.items():
        path = os.path.join(HANDBOOK, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    md = []
    for root, dirs, files in os.walk(HANDBOOK):
        dirs.sort()
        md += [os.path.relpath(os.path.join(root, f), HANDBOOK) for f in files if f.endswith(".md")]
    data = {"generated_by": "scripts/gen_handbook.py", "release": RELEASE_VERSION, "development": DEV_VERSION,
            "examples": manifest(md)}
    os.makedirs(os.path.join(HANDBOOK, "examples"), exist_ok=True)
    with open(os.path.join(HANDBOOK, "examples", "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(f"{len(pages)} صفحة مولَّدة، و{len(data['examples'])} مثالاً في البيان")


if __name__ == "__main__":
    main(sys.argv)


def refresh_ids(path):
    """
    صفحة يدوية: كل ```error يخالف ما يطبعه مثاله الآن بمعرّفات الرسائل وحدها (منذ 0.8.0) يُكتب بالخرج الجديد. ما يخالفه بغير
    ذلك يُترك ويُرجَع (للمراجعة باليد). أداة كتابة لا تُستدعى في الاختبار.
    """
    with open(path, encoding="utf-8") as f:
        text = f.read()
    strip = lambda t: re.sub(r" E[0-9]{4}\]", "]", t)
    left = []

    def refresh(m):
        source, kind, body = m.group(1), m.group(2), m.group(3)
        if kind not in ("error", "خطأ"):
            return m.group(0)
        out, err, code = run(source.rstrip("\n"))
        new = error_body(code, out, err)
        if new == body or strip(new) != strip(body):
            if new != body:
                left.append(source.splitlines()[0])
            return m.group(0)
        return m.group(0).replace(body, new)

    text = PAIR.sub(refresh, text)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return left


def fill_placeholders(path):
    """
    صفحة يدوية: كل ```output فيها «??» وحدها تُملأ بما يطبعه المثال فعلاً (أو تصير ```error). أداة كتابة لا تُستدعى في
    الاختبار؛ ما تكتبه يُراجَع باليد ثم يتحقق منه tests/test_docs.py.
    """
    with open(path, encoding="utf-8") as f:
        text = f.read()

    def fill(m):
        source = m.group(1)
        if m.group(3).strip() != "??":
            return m.group(0)
        return example_block(source.rstrip("\n"))

    text = PAIR.sub(fill, text)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
