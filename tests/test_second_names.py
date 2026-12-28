# my_compiler/tests/test_second_names.py
"""
اسم ثانٍ لقيمة، يُكتب عليه (0.21.2): متغير حلقة، ورابط match، وتفكيك، ومعامل، وعنصر، وحقل. الأصل لا يتغير أبداً، ولا يُحرَّر ما فيه.

كل شكل (SOURCES) مع كل كتابة (WRITES) دالة في برنامج واحد: الأصل يُطبع قبلها وبعدها. ويُشغَّل بالكاشف، ثم ملفاً مبنياً، ثم مبنياً بـ
--fast: في 0.21.1 كان الكاشف يوقفه، والملف المبني يقرأ ما حُرّر.
"""
import os
import tempfile
import unittest

from .test_ownership import COMMAND, VALGRIND, rejected, run

HEAD = '''struct person:
    name str
    n i64 = 1

struct team:
    lead person
    tags list[str] = []

enum box:
    label(text str)
    one(who person)
    maybe(text str?)
    many(items list[str])
    nothing

enum mixed:
    number(n i64)
    words(items list[str])
    word(text str)

func mk(n i64) str:
    return "a long text, number " + str(n)

func pair() (a str, b str):
    return (mk(1), mk(2))

func grow(s &str):
    s += "-grown" + str(1)

func rename(p &person):
    p.name = mk(99)

'''

# الاسم الثاني نص: (بناء الأصل، السطر الذي يفتح الكتلة، الأصل)
SOURCES = {
    "loop_list": ("q = [mk(1), mk(2)]", "loop w in q:"),
    "loop_map": ("q = {mk(1): 1, mk(2): 2}", "loop w in q:"),
    "loop_array": ("q array[str, 2] = [mk(1), mk(2)]", "loop w in q:"),
    "loop_field": ("q = team(person(mk(1)), [mk(2), mk(3)])", "loop w in q.tags:"),
    "loop_item": ("q = [[mk(1)], [mk(2)]]", "loop w in q[1]:"),
    "loop_split": ("q = mk(1)", 'loop w in split(q, " "):'),
    "loop_keys": ("q = {mk(1): 1}", "loop w in keys(q):"),
    "loop_optional": ("q list[str?] = [mk(1), nil]", "loop w in q:"),
    "name": ("q = mk(1)", "w = q"),
    "item": ("q = [mk(1), mk(2)]", "w = q[1]"),
    "map_item": ('q = {"a": mk(1)}', 'w = q["a"]'),
    "field": ("q = person(mk(1))", "w = q.name"),
    "parts": ("q = pair()", "w, _ = q"),
}
MATCHES = {
    "match": ("q = box.label(mk(1))", "label"),
    "match_optional": ("q = box.maybe(mk(1))", "maybe"),
}
WRITES = {
    "plus": ['w += "-more" + str(1)'],
    "twice": ['w += "a"', "w += mk(5)"],
    "set": ["w = mk(77)"],
    "self": ['w = w + "!"'],
    "set_plus": ["w = mk(8)", 'w += "z" + str(1)'],
    "lend": ["grow(&w)"],
    "branch": ["if len(kept) > 0:", '    w += "x" + str(2)'],
    "later": ['closure w += "x" + str(1)', "print(w)"],
    "inner": ["loop z in range(3):", "    w += str(z)"],
    "keep": ["append(kept, w)", 'w += "k" + str(1)', "append(kept, w)"],
}
# الاسم الثاني هيكل فيه نص
PARTS = {
    "loop_struct": ("q = [person(mk(1)), person(mk(2))]", "loop w in q:"),
    "loop_struct_map": ("q = [person(mk(1), 4)]", "loop w in q:"),
    "match_struct": ("q = box.one(person(mk(1)))", "one"),
}
PART_WRITES = {
    "field_plus": ['w.name += "-more" + str(1)'],
    "field_set": ["w.name = mk(5)"],
    "whole": ["w = person(mk(6))"],
    "lend": ["rename(&w)"],
    "lend_field": ["grow(&w.name)"],
    "number": ["w.n += 5"],
}

REFUSED = {
    "a loop over a second name of a list that is replaced": """
    v = [mk(1), mk(2)]
    a = v
    loop w in a:
        print(w)
        v = [mk(5)]
    print(v)
""",
    "a loop over a second name of a map that is replaced": """
    v = {mk(1): 1, mk(2): 2}
    a = v
    loop w in a:
        print(w)
        v = {mk(5): 1}
    print(v)
""",
    "a loop over a part whose place takes another": """
    g = [[mk(1), mk(2)]]
    a = g[0]
    loop w in a:
        print(w)
        g[0] = [mk(5)]
    print(g)
""",
    "a list that moves while a loop goes over it": """
    q = [mk(1), mk(2)]
    g list[list[str]] = []
    loop w in q:
        append(g, q)
        g = []
        print(w)
        stop
""",
    "a name that is a number in one case and a list in another": """
    b = mixed.words([mk(2)])
    match b:
        case mixed.number(w):
            print(w)
        case mixed.words(w):
            b = mixed.number(3)
            print(w)
        case mixed.word(w):
            print(w)
    print(b)
""",
    "a list in a match lent with &": """
    q = box.many([mk(1)])
    match q:
        case box.many(w):
            clear(&w)
            print(w)
        case box.label(_):
            print(0)
        case box.one(_):
            print(0)
        case box.maybe(_):
            print(0)
        case box.nothing:
            print(0)
""",
}


def function(name, setup, opening, lines):
    """دالة: الأصل يُطبع قبل الكتابة وبعدها. opening اسم حالة في box، أو سطر يفتح كتلة، أو إسناد."""
    out = [f"func {name}():", "    kept list[str] = [mk(3)]", f"    {setup}", "    print(q)"]
    if opening in ("label", "one", "maybe", "many"):
        out.append("    match q:")
        for case in ("label", "one", "maybe", "many"):
            if case == opening:
                out += [f"        case box.{case}(w):"] + [f"            {x}" for x in lines + ["print(w)"]]
            else:
                out += [f"        case box.{case}(_):", "            print(0)"]
        out += ["        case box.nothing:", "            print(0)"]
    else:
        out.append(f"    {opening}")
        step = "        " if opening.endswith(":") else "    "
        out += [step + x for x in lines + ["print(w)"]]
    return "\n".join(out + ["    print(q)", "    print(kept)"]) + "\n"


# والاسم نفسه بعد حلقته، في الدالة وفي حالة match: متغير جديد، لا كتابة في خانة الحلقة
AFTER = '''func after(b box):
    q = [mk(1), mk(2)]
    kept list[str] = []
    print(q)
    match b:
        case box.many(m):
            loop w in q:
                w += "x" + str(1)
            w = mk(9)
            w += "y" + str(1)
            print(w, m)
        case box.label(w):
            loop w in q:
                print(w)
            w = mk(8)
            print(w)
        case box.one(_):
            print(0)
        case box.maybe(_):
            print(0)
        case box.nothing:
            loop w in q:
                append(kept, w)
    loop round in range(2):
        loop k in q:
            print(k)
        k = mk(round)
        k += "z"
        print(k)
    print(q)
    print(kept)

func after_many():
    after(box.many([mk(5)]))

func after_label():
    after(box.label(mk(6)))

func after_nothing():
    after(box.nothing)

func mixed_types(b mixed):
    kept list[str] = []
    print(b)
    match b:
        case mixed.number(w):
            print(w)
        case mixed.words(w):
            w = [mk(3)]
            print(w)
        case mixed.word(w):
            w += "x" + str(1)
            print(w)
    print(b)
    print(kept)

func takes_an_item():
    v = {"b": [mk(1)]}
    kept list[str] = []
    b = box.many([mk(5)])
    print(v)
    match b:
        case box.many(m):
            m = v["b"]
            print(m)
        case box.label(t):
            t = v["b"][0]
            print(t)
        case box.one(_):
            print(0)
        case box.maybe(_):
            print(0)
        case box.nothing:
            print(0)
    loop w in [mk(8)]:
        w = v["b"][0]
        print(w)
    print(v)
    print(kept)

func mixed_number():
    mixed_types(mixed.number(4))

func mixed_words():
    mixed_types(mixed.words([mk(1)]))

func mixed_word():
    mixed_types(mixed.word(mk(2)))

'''


def program():
    names, text = [], HEAD
    for sources, writes in (({**SOURCES, **MATCHES}, WRITES), (PARTS, PART_WRITES)):
        for source, (setup, opening) in sources.items():
            for write, lines in writes.items():
                if "optional" in source and write not in ("set",):
                    continue                        # str? لا يقبل += ولا يُعار نصاً
                names.append(f"{source}_{write}")
                text += function(names[-1], setup, opening, lines) + "\n"
    text += AFTER
    names += ["after_many", "after_label", "after_nothing", "takes_an_item", "mixed_number", "mixed_words", "mixed_word"]
    text += "func main():\n" + "".join(f'    print("== {n}")\n    {n}()\n' for n in names)
    return names, text


class SecondNames(unittest.TestCase):
    def test_writing_through_a_second_name_leaves_the_first_alone(self):
        names, text = program()
        self.assertGreater(len(names), 120)
        with tempfile.TemporaryDirectory(prefix="meem-second-") as tmp:
            path, exe = os.path.join(tmp, "names.me"), os.path.join(tmp, "names")
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            code, out, err = run([*COMMAND, "run", path, "--debug-mem"], tmp)
            self.assertEqual((code, err), (0, ""), out[-300:])
            for shown in out.split("== ")[1:]:
                name, first, *rest = shown.strip().split("\n")
                self.assertEqual(rest[-2], first, f"{name}: the original changed")
            for options in ([], ["--fast"], ["--dynamic", "-O0"]):
                code, _out, err = run([*COMMAND, "build", path, "-o", exe, *options], tmp, 300)
                self.assertEqual(code, 0, err)
                self.assertEqual(run([exe], tmp)[:2], (0, out), options)
            if VALGRIND:
                code, _out, err = run(["valgrind", "-q", "--error-exitcode=99", "--leak-check=no", exe], tmp, 600)
                self.assertEqual((code, err), (0, ""))

    def test_a_second_name_of_what_goes_away_is_refused(self):
        for what, body in REFUSED.items():
            with self.subTest(what):
                found = rejected(HEAD + "func clear(q &list[str]):\n    q = []\n\nfunc main():" + body)
                self.assertTrue(found and all(rule for _line, rule in found), found)


if __name__ == "__main__":
    unittest.main()
