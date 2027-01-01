# my_compiler/tests/fuzz_life.py
"""
مولّد برامج نموذج الذاكرة 3 (lifetime.py)، ومعه مرجع بايثون يحاكي النقل والتحرير: الاسم الذي نُقل أو حُرّر يصير DEAD، فاستعماله يرفع
خطأً. لكل بذرة:
  * برنامج يراه المولّد صحيحاً: يجب أن يُقبل (وإلا فرفض خاطئ)، ويطابق المرجع، ولا يترك كتلة.
  * نسخ مفسَدة منه (جملة تُحذف، أو تتكرر، أو تتبادل مع جارتها، أو free ونقل واستعمال في موضع عشوائي): ما يُقبل منها يخضع للشرط نفسه.
الأبواب الأولى فيه: النقل داخل حلقة ثم الدورة التالية، والحلقات المتداخلة، وstop وskip بعد النقل وقبل free، وclosure free داخل حلقة،
وإسناد قيمة جديدة بعد النقل، و+= للنص، وtuple، والفروع، والخروج المبكر. و0.23.0: try وiferr على كل طريق مما سبق، ونص خطأ مبني وقت
التشغيل يعبر عدة دوال ويُخزَّن، وإخراج حقل بـ return p.items. وbroken() نسخ يجب أن تُرفض.
و0.24.0: loop k, v in m، وأجزاء القوائم q[a:b] (فارغة، وعند الحدود، وفي حلقة، وفي نداء قد يفشل، وفي copy)، ومصفوفات تبدأ بأصفار (في حلقة، وفي
هيكل)، وreserve؛ و0.25.0: معامل take (ينقل اسماً أو قيمة جديدة إلى دالة تحفظها أو ترجعها أو تفشل أو تتركها)؛ ومنها نسخ تُرفض: جزء يُحفظ، وتعديل القائمة أو القاموس أو تحريره والحلقة عليه.

    python -m my_compiler.tests.fuzz_life 7 [--python] [--spoil 3]
"""
import random
import re
import sys

TYPES = {"S": "str", "LS": "list[str]", "DI": "dynlist[i64]", "DS": "dynlist[str]", "DL": "dynlist[dynlist[i64]]",
         "DM": "dynmap[str, dynlist[i64]]", "DB": "dynlist[bag]", "B": "bag", "T": "(i64, str)", "TD": "(dynlist[i64], str)", "U": "cargo",
         "C": "crate", "DE": "dynlist[error]", "Z": "array[i64, 5]", "Y": "array[spot, 3]", "R": "grid"}
DYNAMIC = ("DI", "DS", "DL", "DM", "DB", "B", "TD", "U", "C", "DE", "R")
HEADER = '''errors:
    Bad
    Deep

struct bag:
    name str
    items dynlist[i64]

struct crate:
    b bag
    extra dynlist[str]
    note str

struct spot:
    x i64
    on bool

struct grid:
    cells array[i64, 4]
    spots array[spot, 2]
    rows dynlist[i64]

enum cargo:
    full(items dynlist[i64])
    label(text str)
    none

func total(q list[i64]) i64:
    sum = 0
    loop z in q:
        sum += z
    return sum

func rest(q list[i64], n i64) dynlist[i64]:
    c = copy(q)
    append(c, n)
    return c

func two_of[A, B](q list[A], x B) i64:
    return len(q)

func joined(q list[str]) str:
    t = ""
    loop z in q:
        t += z + "."
    return t

func halves(q list[i64]) i64:
    if len(q) < 2:
        return total(q)
    m = len(q) / 2
    return halves(q[:m]) + halves(q[m:])

func first(q list[i64]) (i64, error?):
    if len(q) == 0:
        return error.Bad("empty")
    return q[0]

func third(q list[i64]) (dynlist[i64], error?):
    n = try first(q[len(q) / 3:])
    return rest(q[:len(q) / 3], n)

func hist(q list[i64]) array[i64, 5]:
    h array[i64, 5]
    loop z in q:
        h[(z % 5 + 5) % 5] += 1
    return h

func new_grid(n i64) grid:
    c array[i64, 4]
    s array[spot, 2]
    c[n % 4] = n
    s[1].on = n % 2 == 0
    return grid(c, s, dynlist(n))

func add_item[T](home &dynlist[T], item take T) i64:
    append(home, item)
    return len(home)

func grown(q take dynlist[i64], n i64) dynlist[i64]:
    loop z in range(n):
        append(q, z)
        if z == 2:
            return q
    return q

func eaten(b take bag, n i64) i64:
    if n == 0:
        return 0
    if n == 1:
        b = bag("other", dynlist(n))
    b.name += "."
    return len(b.items) + len(b.name)

func passed(b take bag, n i64) (bag, error?):
    closure print("passed", n)
    if n % 2 == 0:
        return error.Bad("not " + b.name)
    return b

func relay(b take bag, n i64) (bag, error?):
    c = try passed(b, n)
    return c

func fill(q &dynlist[i64], n i64) i64:
    loop z in range(n):
        append(q, z)
    return len(q)

func stretch(text &str) i64:
    text += "~"
    return len(text)

func made(n i64) dynlist[i64]:
    q = dynlist(n)
    append(q, n + 1)
    return q

func fixed(n i64) list[str]:
    q = dynlist("f" + str(n))
    append(q, "g")
    return q

func maybe(n i64) (dynlist[i64], error?):
    if n % 3 == 0:
        return error.Bad("n is " + str(n))
    return dynlist(n, n)

func check(n i64) error?:
    if n % 4 == 1:
        return error.NotFound
    if n % 4 == 2:
        return
    print("checked", n)

func word(n i64) (str?, error?):
    if n % 4 == 1:
        return error.Bad("no word " + str(n))
    if n % 4 == 2:
        return nil
    return "w" + str(n)

func twice(n i64) (dynlist[i64], str, error?):
    b = bag("b" + str(n), dynlist(n))
    closure print("left", n)
    q = try maybe(n)
    try check(n)
    append(b.items, len(q))
    if n % 2 == 0:
        return b.items, "even" + str(n)
    return q, b.name

func deeper(n i64, seen &dynlist[error]) (bag, error?):
    q, t = twice(n) iferr:
        append(seen, err)
        return error.Deep("deeper " + str(n) + ": " + message(err))
    c = crate(bag(t, q), dynlist("e" + str(n)), "unused" + t)
    return c.b

func both(n i64) (dynlist[i64], str):
    return dynlist(n), "b" + str(n)

'''
PRELUDE = '''import copy
class Dead(Exception): pass
class DeadValue:
    def __getattr__(s, k): raise Dead(k)
    def __iter__(s): raise Dead("iter")
    def __len__(s): raise Dead("len")
    def __getitem__(s, k): raise Dead("item")
    def __deepcopy__(s, m): raise Dead("copy")
DEAD, MOVED = DeadValue(), DeadValue()
class bag:
    def __init__(s, name, items): s.name, s.items = name, live(items)
class crate:
    def __init__(s, b, extra, note): s.b, s.extra, s.note = live(b), live(extra), note
class spot:
    def __init__(s, x=0, on=False): s.x, s.on = x, on
class grid:
    def __init__(s, cells, spots, rows): s.cells, s.spots, s.rows = cells, spots, live(rows)
class Fail(Exception):
    def __init__(s, name, text=None): s.name, s.text = name, text
    def __deepcopy__(s, m): return s
class cargo:
    def __init__(s, kind, value=None): s.kind, s.value = kind, live(value)
class Leave(Exception): pass
OUT = []
def live(x):
    if x is DEAD or x is MOVED: raise Dead("use")
    return x
def close(x):
    if x is DEAD: raise Dead("twice")
    return DEAD
def D(x): return copy.deepcopy(live(x))
def fmt(x):
    live(x)
    if x is None: return "nil"
    if isinstance(x, bool): return "true" if x else "false"
    if isinstance(x, list): return "[" + ", ".join(map(fmt, x)) + "]"
    if isinstance(x, tuple): return "(" + ", ".join(map(fmt, x)) + ")"
    if isinstance(x, dict): return "{" + ", ".join(f"{k}: {fmt(v)}" for k, v in x.items()) + "}"
    if isinstance(x, bag): return f"bag {{ name: {x.name}, items: {fmt(x.items)} }}"
    if isinstance(x, crate): return f"crate {{ b: {fmt(x.b)}, extra: {fmt(x.extra)}, note: {x.note} }}"
    if isinstance(x, spot): return f"spot {{ x: {x.x}, on: {fmt(x.on)} }}"
    if isinstance(x, grid): return f"grid {{ cells: {fmt(x.cells)}, spots: {fmt(x.spots)}, rows: {fmt(x.rows)} }}"
    if isinstance(x, Fail): return x.name if x.text is None else f"{x.name}: {x.text}"
    if isinstance(x, cargo): return "none" if x.kind == "none" else f"{x.kind}({'items' if x.kind == 'full' else 'text'}: {fmt(x.value)})"
    return str(x)
def out(*a): OUT.append(" ".join(map(fmt, a)))
def total(q): return sum(q)
def rest(q, n): return q + [n]
def joined(q): return "".join(z + "." for z in q)
def halves(q): return sum(q)
def first(q):
    if not q: raise Fail("Bad", "empty")
    return q[0]
def third(q): return q[:len(q) // 3] + [first(q[len(q) // 3:])]
def hist(q):
    h = [0] * 5
    for z in q: h[z % 5] += 1
    return h
def new_grid(n):
    c = [0] * 4; c[n % 4] = n
    return grid(c, [spot(), spot(0, n % 2 == 0)], [n])
def add_item(home, x): home.append(live(x)); return len(home)
def grown(q, n): live(q).extend(range(min(n, 3))); return q
def eaten(b, n): live(b); return 0 if n == 0 else 1 + len("other.") if n == 1 else len(b.items) + len(b.name) + 1
def passed(b, n):
    live(b)
    try:
        if n % 2 == 0: raise Fail("Bad", "not " + b.name)
        return b
    finally: out("passed", n)
relay = passed
def fill(q, n): q.extend(range(n)); return len(q)
def made(n): return [n, n + 1]
def fixed(n): return ["f" + str(n), "g"]
def maybe(n):
    if n % 3 == 0: raise Fail("Bad", f"n is {n}")
    return [n, n]
def check(n):
    if n % 4 == 1: raise Fail("NotFound")
    if n % 4 != 2: out("checked", n)
def word(n):
    if n % 4 == 1: raise Fail("Bad", f"no word {n}")
    return None if n % 4 == 2 else f"w{n}"
def twice(n):
    try:
        q = maybe(n)
        check(n)
        return ([n, 2], f"even{n}") if n % 2 == 0 else (q, f"b{n}")
    finally: out("left", n)
def deeper(n, seen):
    try: q, t = twice(n)
    except Fail as e:
        live(seen).append(e)
        raise Fail("Deep", f"deeper {n}: {message(e)}")
    return bag(t, q)
def message(e): return e.name if e.text is None else e.text
def both(n): return ([n], "b" + str(n))
'''


class Node:
    """جملة: سطرها في اللغتين، وكتلها. وclosure تحمل ما بعدها في كتلتها (في بايثون: try/finally)."""
    __slots__ = ("meem", "python", "blocks", "after", "rest")

    def __init__(self, meem, python=None, blocks=(), after=None, rest=None):
        self.meem, self.python, self.blocks = meem, meem if python is None else python, [list(b) for b in blocks]
        self.after = after              # سطر بايثون بعد الكتل
        self.rest = rest                # closure free(الاسم): بقية الكتلة


class Life:
    def __init__(self, seed, size=9):
        self.r = random.Random(seed)
        self.count, self.names = 0, {}
        self.fails, self.inside, self.depth = False, False, 0       # في دالة ترجع error?، وفي كتلة iferr، وعمق الكتلة الجارية
        self.instead = {}
        self.functions = [self.function() for _ in range(self.r.randint(1, 3))]
        self.result, self.fails = None, False
        self.main = self.block({}, size, 0)

    def name(self, kind):
        self.count += 1
        n = f"{kind.lower()}_{self.count}"
        self.names[n] = kind
        return n

    # ------------------------------------------------------------- قيم

    def number(self, env):
        r = self.r
        pool = [v for v, k in env.items() if k[0] in ("DI", "DS", "DL", "LS", "S", "G")]
        if pool and r.random() < 0.3:
            v = r.choice(pool)
            return f"len({v})", f"len(live({v}))"
        n = str(r.randint(0, 9))
        return n, n

    def text(self, env):
        r = self.r
        n = r.randint(0, 99)
        pool = [v for v, k in env.items() if k[0] in ("S", "G")]
        if pool and r.random() < 0.3:
            v = r.choice(pool)
            return f"{v} + \"{n}\"", f"live({v}) + \"{n}\""
        return r.choice([(f'"t{n}"', f'"t{n}"'), (f'"u" + str({n})', f'"u{n}"')])

    def value(self, kind, env, depth=0):
        """قيمة جديدة لا اسم لها."""
        r = self.r
        if kind == "O":                         # str?
            return self.text(env) if r.random() < 0.6 else ("nil", "None")
        if kind == "S":
            return self.text(env)
        if kind == "T":
            a, b = self.number(env), self.text(env)
            return f"({a[0]}, {b[0]})", f"({a[1]}, {b[1]})"
        if kind == "LS":
            if r.random() < 0.4:
                n = self.number(env)
                return f"fixed({n[0]})", f"fixed({n[1]})"
            parts = [self.text(env) for _ in range(r.randint(1, 3))]
            return "[" + ", ".join(p[0] for p in parts) + "]", "[" + ", ".join(p[1] for p in parts) + "]"
        if kind == "Z":
            q = [v for v, k in env.items() if k[0] == "DI"]
            if q and r.random() < 0.6:
                part = self.part(r.choice(q))
                return f"hist({part[0]})", f"hist({part[1]})"
            return "hist([1, 2, 7])", "hist([1, 2, 7])"
        if kind == "R":
            n = self.number(env)
            return f"new_grid({n[0]})", f"new_grid({n[1]})"
        same = [v for v, k in env.items() if k[0] == kind]
        if same and kind != "U" and r.random() < 0.25:
            v = r.choice(same)
            return f"copy({v})", f"D({v})"
        if kind == "DI":
            if r.random() < 0.35:
                n = self.number(env)
                if r.random() < 0.3:
                    return f"grown(made({n[0]}), 2)", f"grown(made({n[1]}), 2)"
                return f"made({n[0]})", f"made({n[1]})"
            if r.random() < 0.15:
                return "dynlist[i64]()", "[]"
            parts = [self.number(env) for _ in range(r.randint(1, 3))]
        elif kind == "DS":
            parts = [self.text(env) for _ in range(r.randint(1, 3))]
        elif kind in ("DL", "DB"):
            parts = [self.given("DI" if kind == "DL" else "B", env, depth + 1) for _ in range(r.randint(1, 2))]
        elif kind == "DM":
            a, b = self.given("DI", env, depth + 1), self.given("DI", env, depth + 1)
            return f'dynmap("a": {a[0]}, "b": {b[0]})', f'{{"a": {a[1]}, "b": {b[1]}}}'
        elif kind == "B":
            a, b = self.text(env), self.given("DI", env, depth + 1)
            return f"bag({a[0]}, {b[0]})", f"bag({a[1]}, {b[1]})"
        elif kind == "TD":
            if r.random() < 0.4:
                n = self.number(env)
                return f"both({n[0]})", f"both({n[1]})"
            a, b = self.given("DI", env, depth + 1), self.text(env)
            return f"({a[0]}, {b[0]})", f"({a[1]}, {b[1]})"
        elif kind == "C":
            a, b, c = self.given("B", env, depth + 1), self.given("DS", env, depth + 1), self.text(env)
            return f"crate({a[0]}, {b[0]}, {c[0]})", f"crate({a[1]}, {b[1]}, {c[1]})"
        elif kind == "DE":
            t = self.text(env)
            return (f"dynlist(error.Bad({t[0]}))", f'[Fail("Bad", {t[1]})]') if r.random() < 0.6 else ("dynlist[error]()", "[]")
        else:                               # U
            c = r.random()
            if c < 0.5:
                a = self.given("DI", env, depth + 1)
                return f"cargo.full({a[0]})", f'cargo("full", {a[1]})'
            if c < 0.85:
                a = self.text(env)
                return f"cargo.label({a[0]})", f'cargo("label", {a[1]})'
            return "cargo.none", 'cargo("none")'
        return "dynlist(" + ", ".join(p[0] for p in parts) + ")", "[" + ", ".join(p[1] for p in parts) + "]"

    def part(self, v):
        """جزء من v للقراءة، صحيح لكل طول: كله، وفارغ من أوله وآخره، ونصفاه، وبلا آخره."""
        a, b = self.r.choice([("0:0", "0:0"), (f"len({v}):", f"len({v}):"), (":", ":"), (f":len({v}) / 2", f":len({v}) // 2"), (f"len({v}) / 2:", f"len({v}) // 2:"),
                              (f"len({v}) / 3:len({v})", f"len({v}) // 3:len({v})"), (f"len({v}) - len({v}) / 2:", f"len({v}) - len({v}) // 2:")])
        return f"{v}[{a}]", f"live({v})[{b}]"

    def read_part(self, v, kind, how, env):
        """جملة تقرأ جزءاً من v بلا نسخ: في نداء، وفي نداءين، وفي copy، وفي حلقة، ويعود إلى v نفسه."""
        r, (a, pa), (b, pb), n = self.r, self.part(v), self.part(v), self.number({k: x for k, x in env.items() if k != v})
        w = self.name("w")
        ways = [Node(f"print(copy({a}), len({b}))", f"out(D({pa}), len({pb}))"),
                Node(f"loop {w} in {a}:", f"for {w} in {pa}:", [[Node(f"print({w}, len({b}))", f"out({w}, len({pb}))")]])]
        if kind in ("DI", "Z"):
            ways += [Node(f"print(total({a}), halves({b}), hist({b}))", f"out(total({pa}), halves({pb}), hist({pb}))"),
                     Node(f"print(rest({a}, total({b})), sorted({b}))", f"out(rest({pa}, total({pb})), sorted({pb}))")]
        if kind in ("DS", "LS"):
            ways.append(Node(f'print(joined({a}), join({b}, "-"))', f'out(joined({pa}), "-".join({pb}))'))
        if how not in ("frozen", "held"):
            if kind == "DI":
                ways += [Node(f"{v} = rest({a}, {n[0]})\nprint({v})", f"{v} = rest({pa}, {n[1]}); out({v})"), Node(f"append({v}, total({a}))", f"live({v}).append(total({pa}))")]
            if kind in ("DI", "DS", "DL", "DB"):
                ways.append(Node(f"{v} = copy({a})\nprint({v})", f"{v} = D({pa}); out({v})"))
        return r.choice(ways)

    def given(self, kind, env, depth=0):
        """عنصر يوضع في غيره: قيمة جديدة (النقل من اسم جملته وحدها، ليُكتب DEAD بعدها)."""
        return self.value(kind, env, depth)

    # ------------------------------------------------------------- كتل

    def maybe_settle(self, name, env):
        """free اختيارية (0.22.0): كثيراً ما يُنسى، ويحرّره المجمّع."""
        if self.r.random() < 0.5:
            env.pop(name)
            return []
        return self.settle(name, env)

    def settle(self, name, env, moved=False):
        """اسم يملكه صاحبه: يُنقل أو يُحرَّر الآن (أو يُنقل حتماً: عليه closure free). [جمل]"""
        r, kind = self.r, env[name][0]
        homes = {"DI": [("DL", "append({0}, {1})", "live({0}).append(live({1})); {1} = MOVED"),
                        ("DM", '{0}["c"] = {1}', 'live({0})["c"] = live({1}); {1} = MOVED'),
                        ("B", "{0}.items = {1}", "live({0}).items = live({1}); {1} = MOVED")],
                 "B": [("DB", "append({0}, {1})", "live({0}).append(live({1})); {1} = MOVED")]}.get(kind, [])
        if kind in ("DI", "B") and r.random() < 0.35:                # دالة تأخذه: take (0.25.0)
            return self.taken(name, kind, env)
        found = [(h, m, p) for k, m, p in homes for h, v in env.items() if v[0] == k and v[1] not in ("frozen", "held") and h != name]
        if found and r.random() < 0.6:
            home, m, p = r.choice(found)
            env.pop(name)
            return [Node(m.format(home, name), p.format(home, name))]
        if kind == "TD" and r.random() < 0.5:
            env.pop(name)
            a, b = self.name("DI"), self.name("S")
            return [Node(f"{a}, {b} = {name}", f"{a}, {b} = live({name}); {name} = MOVED"), Node(f"print({a}, {b})", f"out({a}, {b})"),
                    Node(f"free({a})", f"live({a}); {a} = DEAD")]
        if kind == "DS" and r.random() < 0.4:   # تثبيت بلا نسخ
            env.pop(name)
            a = self.name("LS")
            return [Node(f"{a} list[str] = {name}", f"{a} = live({name}); {name} = MOVED"), Node(f"print({a})", f"out({a})")]
        if moved or r.random() < 0.3:           # اسم آخر يأخذها
            env.pop(name)
            a = self.name(kind)
            return [Node(f"{a} = {name}", f"{a} = live({name}); {name} = MOVED"), Node(f"print({a})", f"out({a})"),
                    Node(f"free({a})", f"live({a}); {a} = DEAD")]
        env.pop(name)
        return [Node(f"free({name})", f"live({name}); {name} = DEAD")]

    def taken(self, name, kind, env):
        """الاسم يُعطى لدالة معاملها take: تحفظه في قائمة، أو ترجعه، أو تفشل وهو عندها، أو تتركه يُحرَّر."""
        r, k = self.r, self.r.randint(0, 4)
        env.pop(name)
        a = self.name(kind)
        held = f"HELD = live({name}); {name} = MOVED"
        shown = [Node(f"print({a})", f"out({a})")]
        lists = [h for h, v in env.items() if v[0] == {"DI": "DL", "B": "DB"}[kind] and v[1] not in ("frozen", "held")]
        if lists and r.random() < 0.8:
            h = r.choice(lists)
            return [Node(f"print(add_item(&{h}, {name}))", f"{held}; out(add_item(live({h}), HELD))")]
        if kind == "DI":
            return [Node(f"{a} = grown({name}, {k})", f"{held}; {a} = grown(HELD, {k})")] + shown
        call = r.choice(["passed", "relay"])
        if r.random() < 0.35:
            return [Node(f"print(eaten({name}, {k}))", f"{held}; out(eaten(HELD, {k}))")]
        if self.fails and r.random() < 0.5:
            return [Node(f"{a} = try {call}({name}, {k})", f"{held}; {a} = {call}(HELD, {k})")] + shown
        if self.inside or r.random() < 0.3:
            return [Node(f"_ = {call}({name}, {k})", f"{held}\ntry: {call}(HELD, {k})\nexcept Fail: pass")]
        return [Node(f"{a} = {call}({name}, {k}) iferr:\n    print(err)\n    {a} = bag(\"failed\", dynlist({k}))",
                     f"{held}\ntry: {a} = {call}(HELD, {k})\nexcept Fail as x: out(x); {a} = bag('failed', [{k}])")] + shown

    def fresh(self, env, kind=None):
        """متغير جديد، ومن يحرّره: closure (يُغلَّف بها باقي الكتلة) أو اليد."""
        r = self.r
        kind = kind or r.choice(["DI", "DI", "DS", "DL", "DM", "DB", "B", "TD", "U", "G", "G", "S", "LS", "T", "C", "C", "DE", "Z", "Z", "Y", "R", "R"])
        v = self.name(kind)
        if kind in ("Z", "Y"):                  # بلا قيمة: أصفار، في كل دورة (0.24.0)
            nodes = [Node(f"{v} {TYPES[kind]}", f"{v} = [0] * 5" if kind == "Z" else f"{v} = [spot(), spot(), spot()]")]
            env[v] = (kind, "plain")
            return v, "plain", nodes + [self.use({v: env[v]}), Node(f"print({v})", f"out({v})")]
        m, p = self.text(env) if kind == "G" else self.value(kind, env)
        nodes = [Node(f"{v} = {m}", f"{v} = {p}")]
        if kind == "G":                         # ما ينمو يُضاف إليه مرة على الأقل
            nodes.append(self.grow(v, env))
        nodes.append(Node(f"print({v})", f"out({v})"))
        how = "plain" if kind in ("S", "LS", "T", "G") else r.choice(["closure", "hand"])
        env[v] = (kind, how)
        return v, how, nodes

    def grow(self, v, env):
        m, p = self.text({k: x for k, x in env.items() if k != v})
        if self.r.random() < 0.2:
            return Node(f"print(stretch(&{v}))", f'{v} = live({v}) + "~"; out(len({v}))')
        return Node(f"{v} += {m}", f"{v} = live({v}) + ({p})")

    def take(self, v, kind):
        """x = remove(v, 0): العنصر ينتقل بلا نسخة، ثم يُعدَّل، أو يعود إلى حاويته، أو يُهمل ناتجه كله."""
        r = self.r
        place = '"b"' if kind == "DM" else "0"
        there = (f'contains({v}, "b")', f'"b" in live({v})') if kind == "DM" else (f"len({v}) > 0", f"len(live({v})) > 0")
        x = self.name({"DI": "I", "DS": "S", "DL": "DI", "DB": "B", "DM": "DI"}[kind])
        if r.random() < 0.3:
            body = [Node(f"remove({v}, {place})", f"{v}.pop({place})")]
        else:
            body = [Node(f"{x} = remove({v}, {place})", f"{x} = {v}.pop({place})")]
            if kind in ("DL", "DM"):
                body.append(Node(f"append({x}, 5)", f"{x}.append(5)"))
            if kind == "DS":
                body.append(Node(f'{x} += "!"', f'{x} += "!"'))
            if kind == "DB":
                body.append(Node(f'{x}.name += "!"', f'{x}.name += "!"'))
            body.append(Node(f"print({x})", f"out({x})"))
            if r.random() < 0.5:
                back = (f'{v}["b"] = {x}', f'{v}["b"] = {x}') if kind == "DM" else (f"append({v}, {x})", f"{v}.append({x})")
                body.append(Node(back[0], back[1] + (f"; {x} = MOVED" if kind not in ("DI", "DS") else "")))
        return Node(f"if {there[0]}:", f"if {there[1]}:", [body + [Node(f"print({v})", f"out({v})")]])

    def use(self, env):
        """جملة تقرأ أو تعدّل ما في اليد."""
        r = self.r
        if not env:
            return Node('print("-")', 'out("-")')
        v = r.choice(list(env))
        kind, how = env[v]
        show = Node(f"print({v})", f"out({v})")
        if kind in ("DI", "DS", "LS", "DL", "DB", "Z") and r.random() < 0.25:
            return self.read_part(v, kind, how, env)
        if kind == "R" and r.random() < 0.3:
            return Node(f"print(total({v}.cells[1:]), total({v}.rows[len({v}.rows):]), {v}.spots[1].on)", f"out(total(live({v}).cells[1:]), 0, {v}.spots[1].on)")
        if kind in ("DS", "LS", "DB") and r.random() < 0.35:     # نص من عنصر، ثم يتغير أصله أو لا يتغير، ثم يُقرأ
            a, part = self.name("S"), f"{v}[0]" + (".name" if kind == "DB" else "")
            middle = []
            t = self.text(env)
            if kind != "LS" and how not in ("frozen", "held") and r.random() < 0.6:
                new = self.value(kind, {})
                middle = [r.choice([Node(f"{part} += {t[0]}", f"{part} += {t[1]}"), Node(f"remove({v}, 0)", f"{v}.pop(0)"),
                                    Node(f"{v} = {new[0]}", f"{v} = {new[1]}"), Node(f"reverse({v})", f"{v}.reverse()")])]
            shown = Node(f"print({a})", f"out({a})")
            i = self.name("i")
            body = [Node(f"{a} = {part}", f"{a} = {part}"), shown] + middle + [shown]
            if r.random() < 0.4:
                body = [Node(f"loop {i} in range(2):", f"for {i} in range(2):", [[Node(f"if len({v}) > 0:", f"if len({v}) > 0:", [body])]])]
            return Node(f"if len({v}) > 0:", f"if len(live({v})) > 0:", [body])
        if how in ("frozen", "held") or r.random() < 0.3:
            return show
        n, t = self.number(env), self.text(env)
        if kind in ("DI", "DS", "DL", "DB", "DM") and r.random() < 0.08:
            k = r.randint(0, 40)
            return Node(f"reserve({v}, {k})\nprint(len({v}))", f"out(len(live({v})))")
        if kind == "Z":
            k = r.randint(0, 4)
            return Node(f"{v}[{k}] += {n[0]}", f"{v}[{k}] += {n[1]}")
        if kind == "Y":
            k = r.randint(0, 2)
            return Node(f"{v}[{k}].x += {n[0]}\n{v}[{k}].on = not {v}[{k}].on", f"{v}[{k}].x += {n[1]}\n{v}[{k}].on = not {v}[{k}].on")
        if kind == "R" and r.random() < 0.8:
            k = r.randint(0, 3)
            return r.choice([Node(f"{v}.cells[{k}] += {n[0]}", f"live({v}).cells[{k}] += {n[1]}"), Node(f"append({v}.rows, total({v}.cells[{k}:]))", f"live({v}).rows.append(total({v}.cells[{k}:]))"),
                             Node(f"{v}.spots[0].x = {n[0]}", f"live({v}).spots[0].x = {n[1]}"), Node(f"{v}.rows = rest({v}.cells[:{k}], 1)", f"live({v}).rows = rest({v}.cells[:{k}], 1)")])
        if kind in DYNAMIC and r.random() < 0.15:       # يُكتب فوقه وهو يملك: القديم يُحرَّر
            m, p = self.value(kind, env)
            return Node(f"{v} = {m}\nprint({v})", f"{v} = {p}; out({v})")
        if kind == "G":
            return self.grow(v, env)
        if kind in ("DI", "DS", "DL", "DB", "DM") and r.random() < 0.2:       # العنصر يخرج من حاويته إلى اسم (0.22.1)
            return self.take(v, kind)
        if kind == "DI":
            return r.choice([Node(f"append({v}, {n[0]})", f"live({v}).append({n[1]})"), Node(f"print(fill(&{v}, 2))", f"out(fill(live({v}), 2))"),
                             Node(f"print(total({v}))", f"out(total(live({v})))"), Node(f"print(sorted({v}))", f"out(sorted(live({v})))"),
                             Node(f"if len({v}) > 1:", f"if len({v}) > 1:", [[Node(f"swap({v}, 0, len({v}) - 1)", f"{v}[0], {v}[-1] = {v}[-1], {v}[0]")]]),
                             Node(f"if len({v}) > 0:", f"if len({v}) > 0:", [[Node(f"{v}[0] = {n[0]}", f"live({v})[0] = {n[1]}")]])])
        if kind == "DS":
            return r.choice([Node(f"append({v}, {t[0]})", f"live({v}).append({t[1]})"),
                             Node(f"if len({v}) > 0:", f"if len({v}) > 0:", [[Node(f"print(stretch(&{v}[0]))", f"{v}[0] += '~'; out(len({v}[0]))")]]),
                             Node(f"if len({v}) > 0:", f"if len({v}) > 0:", [[Node(f"{v}[0] += {t[0]}", f"{v}[0] += {t[1]}")]])])
        if kind == "DL":
            i = self.value("DI", env)
            return r.choice([Node(f"append({v}, {i[0]})", f"live({v}).append({i[1]})"),
                             Node(f"if len({v}) > 0:", f"if len({v}) > 0:", [[Node(f"append({v}[0], {n[0]})", f"{v}[0].append({n[1]})"),
                                                                              Node(f"{v}[0] = {i[0]}", f"{v}[0] = {i[1]}"),
                                                                              Node(f"print(fill(&{v}[0], 1), {v}[0])", f"out(fill({v}[0], 1), {v}[0])")
                                                                              if False else Node(f"print({v}[0])", f"out({v}[0])")]])])
        if kind == "DM":
            i = self.value("DI", env)
            return r.choice([Node(f'{v}["a"] = {i[0]}', f'live({v})["a"] = {i[1]}'), Node(f'print(remove({v}, "b"))', f'out(live({v}).pop("b"))')
                             if False else Node(f'append({v}["a"], {n[0]})', f'live({v})["a"].append({n[1]})')])
        if kind == "DB":
            b = self.value("B", env)
            return r.choice([Node(f"append({v}, {b[0]})", f"live({v}).append({b[1]})"),
                             Node(f"if len({v}) > 0:", f"if len({v}) > 0:", [[Node(f"{v}[0].name += {t[0]}", f"{v}[0].name += {t[1]}"),
                                                                              Node(f"append({v}[0].items, 7)", f"{v}[0].items.append(7)")]])])
        if kind == "B":
            i = self.value("DI", env)
            return r.choice([Node(f"{v}.name += {t[0]}", f"live({v}).name += {t[1]}"), Node(f"{v}.items = {i[0]}", f"live({v}).items = {i[1]}"),
                             Node(f"append({v}.items, {n[0]})", f"live({v}).items.append({n[1]})")])
        if kind == "C":
            i = self.value("DI", env)
            return r.choice([Node(f"{v}.note += {t[0]}", f"live({v}).note += {t[1]}"), Node(f"{v}.b.items = {i[0]}", f"live({v}).b.items = {i[1]}"),
                             Node(f"append({v}.extra, {t[0]})", f"live({v}).extra.append({t[1]})"), Node(f"append({v}.b.items, {n[0]})", f"live({v}).b.items.append({n[1]})")])
        if kind == "DE":
            return r.choice([Node(f'append({v}, error.Deep({t[0]}))', f'live({v}).append(Fail("Deep", {t[1]}))'),
                             Node(f"if len({v}) > 0:", f"if len(live({v})) > 0:", [[Node(f"print(message({v}[0]), {v}[0] == error.Bad)", f'out(message({v}[0]), {v}[0].name == "Bad")')]])])
        if kind == "TD":
            return Node(f"print({v}[1], len({v}[0]))", f"out(live({v})[1], len(live({v})[0]))")
        if kind == "T":
            return Node(f"print({v}[0], {v}[1], {v} == {v})", f"out({v}[0], {v}[1], True)")
        if kind == "U":
            a, b = self.name("bx"), self.name("bt")
            b = a if r.random() < 0.5 else b                # اسم رابط واحد بنوعين (0.21.2)
            return Node(f"match {v}:", f"if live({v}).kind == 'full': {a} = {v}.value; out({a}, len({a}))\n"
                                       f"elif {v}.kind == 'label': out({v}.value)\nelse: out('none')",
                        rest=None, blocks=()).__class__(f"match {v}:\n    case cargo.full({a}):\n        print({a}, len({a}))\n"
                                                        f"    case cargo.label({b}):\n        {b} += str(7)\n        print({b})\n    case cargo.none:\n        print(\"none\")",
                                                        f"if live({v}).kind == 'full': out({v}.value, len({v}.value))\n"
                                                        f"elif {v}.kind == 'label': out({v}.value + '7')\nelse: out('none')")
        return show

    @staticmethod
    def inner(env):
        """ما عند الكتلة الخارجية يُقرأ ويُعدَّل في الداخلية، ولا يُنقل منها (إلا في الأشكال المكتوبة قصداً في branch وloops)."""
        return {k: (kind, "outer" if how == "hand" else how) for k, (kind, how) in env.items()}

    def branch(self, env, depth):
        r = self.r
        n = self.number(env)
        mine = [v for v, k in env.items() if k[1] == "hand"]
        cond, pcond = f"{n[0]} % 2 == {r.randint(0, 1)}", None
        pcond = cond.replace(n[0], n[1], 1)
        yes, no = self.inner(env), self.inner(env)
        body, other = self.block(yes, r.randint(1, 3), depth + 1), self.block(no, r.randint(0, 2), depth + 1)
        if mine and r.random() < 0.7:           # يُترك في الفرعين، كلٌّ بطريقته
            v = r.choice(mine)
            body += self.settle(v, dict(env))
            if r.random() < 0.6:                # أو على طريق دون آخر
                other += self.settle(v, dict(env))
            env.pop(v)
        elif not other:
            return [Node(f"if {cond}:", f"if {pcond}:", [body])]
        return [Node(f"if {cond}:", f"if {pcond}:", [body]), Node("else:", "else:", [other or [Node('print("else")', 'out("else")')]])]

    def loops(self, env, depth):
        """الباب الأول: النقل والتحرير مع الحلقات."""
        r = self.r
        i = self.name("i")
        mine = [v for v, k in env.items() if k[1] == "hand" and k[0] != "G"]
        head, phead = f"loop {i} in range({r.randint(1, 3)}):", None
        phead = "for" + head[4:]
        how = r.random()
        if mine and how < 0.3:                  # يُنقل، ثم يأخذ قيمة جديدة في الدورة نفسها
            v = r.choice(mine)
            kind = env[v][0]
            body = [self.use(env)] if r.random() < 0.5 else []
            again = self.value(kind, {k: x for k, x in env.items() if k != v})
            body += self.settle(v, dict(env)) + [Node(f"{v} = {again[0]}", f"{v} = {again[1]}")]
            if r.random() < 0.4:
                body.append(Node(f"if {i} == 1:", f"if {i} == 1:", [[Node("skip", "continue")]]))
            body.append(self.use(env))
            return [Node(head, phead, [body])]
        if mine and how < 0.5:                  # حلقة لا تنتهي إلا بـ stop بعد نقله
            v, c = r.choice(mine), self.name("c")
            body = [Node(f"{c} += 1", f"{c} += 1"), self.use(env)]
            if r.random() < 0.4:
                body.append(Node(f"if {c} == 1:", f"if {c} == 1:", [[Node("skip", "continue")]]))
            body.append(Node(f"if {c} > 2:", f"if {c} > 2:", [self.settle(v, dict(env)) + [Node("stop", "break")]]))
            env.pop(v)
            return [Node(f"{c} = 0", f"{c} = 0"), Node("loop:", "while True:", [body])]
        over = [v for v, k in env.items() if k[0] in ("DI", "DS", "DL", "DB", "LS")]
        inside = self.inner(env)
        wholes = [v for v, k in env.items() if k[0] in ("B", "C", "R") and k[1] not in ("frozen", "held")]
        if wholes and r.random() < 0.3:         # القفل على الحقل وحده (0.25.0): المرور على v.items لا يمنع تغيير v.name
            v, w, t, n = r.choice(wholes), self.name("w"), self.text({}), self.number({})
            over, other, pother = {"B": [("items", f"{v}.name += {t[0]}", f"{v}.name += {t[1]}")],
                                   "C": [("b.items", f"append({v}.extra, {t[0]})", f"{v}.extra.append({t[1]})"), ("b.items", f"{v}.b.name += {t[0]}", f"{v}.b.name += {t[1]}"),
                                         ("extra", f"{v}.b = bag({t[0]}, dynlist({n[0]}))", f"{v}.b = bag({t[1]}, [{n[1]}])")],
                                   "R": [("rows", f"{v}.cells[1] += {n[0]}", f"{v}.cells[1] += {n[1]}"), ("cells", f"append({v}.rows, {n[0]})", f"{v}.rows.append({n[1]})")]}[env[v][0]][
                r.randrange({"B": 1, "C": 3, "R": 2}[env[v][0]])]
            i = self.name("i") if r.random() < 0.5 else None
            where, pwhere = (f"{i}, {w} in {v}.{over}", f"{i}, {w} in enumerate(list(live({v}).{over}))") if i else (f"{w} in {v}.{over}", f"{w} in list(live({v}).{over})")
            return [Node(f"loop {where}:", f"for {pwhere}:", [[Node(other, pother), Node(f"print({(i + ', ') if i else ''}{w}, {v})", f"out({(i + ', ') if i else ''}{w}, {v})")]])]
        maps = [v for v, k in env.items() if k[0] == "DM"]
        if maps and r.random() < 0.6:           # loop k, v in m: (0.24.0) القيمة مستعارة، والقاموس للقراءة
            v, k, w, x = r.choice(maps), self.name("k"), self.name("v"), self.name("x")
            inside[v] = ("DM", "held" if inside[v][1] in ("outer", "held") else "frozen")
            (a, pa), n = self.part(w), self.number(inside)
            body = [Node(f"print({k}, {w}, total({a}))", f"out({k}, {w}, total({pa}))")]
            to = [q for q, t in inside.items() if t[0] == "DL" and t[1] not in ("frozen", "held")]
            body.append(r.choice([Node(f"loop {x} in {w}:", f"for {x} in {w}:", [[Node(f"print({x} + {n[0]})", f"out({x} + {n[1]})")]]),
                                  Node(f"{x} = copy({w})\nappend({x}, {n[0]})\nprint({x}, {w})", f"{x} = D({w}); {x}.append({n[1]}); out({x}, {w})"),
                                  Node(f"loop {x}, {x}v in {v}:", f"for {x}, {x}v in list(live({v}).items()):", [[Node(f"print({x}, len({x}v), {k})", f"out({x}, len({x}v), {k})")]]),
                                  Node(f"{x} = first({a}) iferr:\n    skip\nprint({x})", f"try: {x} = first({pa})\nexcept Fail: continue\nout({x})")]
                                 + [Node(f"append({q}, copy({w}))", f"live({q}).append(D({w}))") for q in to[:1]]))
            body += self.block(inside, r.randint(1, 2), depth + 1, loop=None)
            return [Node(f"loop {k}, {w} in {v}:", f"for {k}, {w} in list(live({v}).items()):", [body])]
        if over and how < 0.7:                  # حلقة على حاوية: هي للقراءة، والعنصر كذلك
            v, w = r.choice(over), self.name("w")
            # held: عند الخارج، وهذه الحلقة تمرّ عليه، فلا return من داخلها (لا يُحرَّر وهي عليه)
            inside[v] = (env[v][0], "held" if inside[v][1] in ("outer", "held") else "frozen")
            body = [Node(f"print({w})", f"out({w})")]
            if env[v][0] in ("LS", "DS") and r.random() < 0.6:      # نص الدورة نسخة لها: الأصل لا يتغير (0.21.2)
                t = self.text(inside)
                body.append(Node(f"{w} += {t[0]}\nprint({w})", f"{w} = {w} + {t[1]}; out({w})"))
            body += self.block(inside, r.randint(1, 3), depth + 1)
            after = []
            if env[v][0] in ("LS", "DS") and r.random() < 0.4:      # والاسم بعد حلقته متغير جديد (0.21.2)
                t = self.text(env)
                after = [Node(f"{w} = {t[0]}\n{w} += \"!\"\nprint({w})", f"{w} = {t[1]} + '!'; out({w})")]
            a, pa = self.part(v) if r.random() < 0.4 else (v, f"live({v})")
            if r.random() < 0.3:                # loop i, x in q: (0.25.0)
                k = self.name("i")
                body.insert(0, Node(f"print({k})", f"out({k})"))
                return [Node(f"loop {k}, {w} in {a}:", f"for {k}, {w} in enumerate(list({pa})):", [body])] + after
            return [Node(f"loop {w} in {a}:", f"for {w} in list({pa}):", [body])] + after
        return [Node(head, phead, [self.block(inside, r.randint(1, 4), depth + 1, loop=i)])]

    def block(self, env, size, depth, loop=None):
        """جمل كتلة: ما صُنع فيها باليد يُترك قبل آخرها، وقبل كل stop وskip وreturn."""
        r = self.r
        made, nodes, closed = [], [], []
        where = nodes
        for _ in range(size):
            c = r.random()
            if c < 0.36:
                v, how, new = self.fresh(env)
                where += new
                if how == "closure":
                    inner = []
                    where.append(Node(f"closure free({v})", f"{v} = close({v})", rest=inner))
                    where = inner
                    closed.append(v)
                elif how == "hand":
                    made.append(v)
            elif c < 0.56 or depth > 3:
                where.append(self.use(env))
            elif c < 0.67:
                where += self.branch(env, depth)
            elif c < 0.8:
                where += self.loops(env, depth)
            elif c < 0.96:
                self.depth = depth
                where += self.fallible(env, loop)
            elif loop or self.result and not any(x[1] == "held" for x in env.values()):           # خروج مبكر: ما في اليد من هذه الكتلة يُترك أولاً
                here = dict(env)
                out = []
                for v in [k for k, x in here.items() if x[1] == "hand" or x[1] == "outer" and not loop]:
                    out += self.maybe_settle(v, here)
                if loop:
                    out.append(r.choice([Node("stop", "break"), Node("skip", "continue")]))
                else:
                    out += self.give_back(here)
                k = f"{self.number(env)[0]}"
                k = str(r.randint(0, 3)) if "len" in k else k
                where.append(Node(f"if {loop or k} == {r.randint(0, 2)}:", f"if {loop or k} == {r.randint(0, 2)}:", [out]))
                where[-1].python = where[-1].meem
            for v in [m for m in made if m not in env]:
                made.remove(v)
            if closed and r.random() < 0.3:         # عليه closure free، ويُنقل: على كل طريق، أو على طريق دون آخر
                v = closed.pop(r.randrange(len(closed)))
                kind = env[v][0]
                if r.random() < 0.5:
                    n = self.number(env)
                    where.append(Node(f"if {n[0]} % 2 == 0:", f"if {n[1]} % 2 == 0:", [self.settle(v, dict(env), moved=True)]))
                    env.pop(v)
                else:
                    where += self.settle(v, env, moved=True)
                    if r.random() < 0.5:
                        m, p = self.value(kind, env)
                        where += [Node(f"{v} = {m}", f"{v} = {p}"), Node(f"print({v})", f"out({v})")]
                        env[v] = (kind, "closure")
            if made and r.random() < 0.25:
                v = r.choice(made)
                where += self.settle(v, env)
                made.remove(v)
                if r.random() < 0.4 and self.names[v] != "G":       # وقيمة جديدة للاسم نفسه
                    kind = self.names[v]
                    m, p = self.value(kind, env)
                    where.append(Node(f"{v} = {m}", f"{v} = {p}"))
                    env[v] = (kind, "hand")
                    made.append(v)
        for v in made:
            if v in env:
                where += self.maybe_settle(v, env)
        return nodes

    def fallible(self, env, loop):
        """نداء قد يفشل: try (في دالة ترجع error?)، أو iferr: تعطي قيمة أو تخرج، أو _ =. وerr يُقرأ ويُخزَّن ويُرجع."""
        r = self.r
        n = self.number(env)
        seen = [v for v, k in env.items() if k[0] == "DE" and k[1] not in ("frozen", "held")]
        lists = [v for v, k in env.items() if k[0] == "DI"]
        what = r.choice(["DI", "DI", "none", "two", "word"] + (["B"] * 3 if seen else []) + (["part", "part"] if lists else []))
        part = self.part(r.choice(lists)) if lists else ("", "")
        call, pcall = {"DI": ("maybe({})", "maybe({})"), "none": ("check({})", "check({})"), "two": ("twice({})", "twice({})"), "word": ("word({})", "word({})"), "part": (f"third({part[0]})", f"third({part[1]})"),
                       "B": (f"deeper({{}}, &{seen[0]})" if seen else "", f"deeper({{}}, live({seen[0]}))" if seen else "")}[what]
        call, pcall = call.format(n[0]), pcall.format(n[1])
        kinds = {"DI": ["DI"], "none": [], "two": ["DI", "S"], "B": ["B"], "word": ["O"], "part": ["DI"]}[what]
        old = [v for v, k in env.items() if kinds == [k[0]] and k[1] in ("hand", "outer")]
        again = old and r.random() < 0.3                                      # اسم له قيمة: القديمة تُحرَّر حين تأتي الجديدة
        names = [r.choice(old)] if again else [self.name(k) for k in kinds]
        left = ", ".join(names) + " = " if names else ""
        after = [Node(f"print({v})", f"out({v})") for v in names]
        if not again:
            after += [Node(f"free({v})", f"live({v}); {v} = DEAD") for v, k in zip(names, kinds) if k not in ("S", "O") and r.random() < 0.4]
        if self.fails and r.random() < 0.55:
            return [Node(f"{left}try {call}", f"{left}{pcall}")] + after
        if self.inside and what == "none":
            return [self.use(env)]
        if self.inside or what != "none" and r.random() < 0.1:
            return [Node(f"_ = {call}", f"try: {pcall}\nexcept Fail: pass")]
        body = [Node("print(err, error_name(err))", "out(err, err.name)")] if r.random() < 0.8 else []
        if seen and r.random() < 0.6:
            body.append(Node(f"append({seen[-1]}, err)", f"live({seen[-1]}).append(err)"))
        ways = ["give", "give"] + (["loop"] if loop else []) + (["error", "same"] if self.fails else [])
        way = r.choice(ways)
        saved, self.inside = self.inside, True
        if way != "give" and any(k[1] == "held" for k in env.values()) and way != "loop":
            way = "give"
        if way == "give":
            for v, k in zip(names, kinds):
                m, q = self.value(k, {x: y for x, y in env.items() if x not in names})
                body.append(Node(f"{v} = {m}", f"{v} = {q}"))
            if r.random() < 0.3 and not self.depth > 1:
                body += self.block(self.inner({x: y for x, y in env.items() if x not in names}), 1, self.depth + 3)
            body = body or [Node('print("failed")', 'out("failed")')]
        elif way == "loop":
            body.append(r.choice([Node("stop", "break"), Node("skip", "continue")]))
        elif way == "same":
            body.append(Node("return err", "raise err"))
        else:
            t = self.text(env)
            body.append(Node(f"return error.Deep({t[0]} + message(err))", f'raise Fail("Deep", {t[1]} + message(err))'))
        self.inside = saved
        dead = "".join(f"{v} = " for v in names) + "DEAD" if names else "pass"
        return [Node(f"{left}{call} iferr:", f"err = None\ntry: {left}{pcall}\nexcept Fail as x: err = x; {dead}\nif err is not None:", [body])] + after

    def give_back(self, env):
        """return قيمة من نوع الدالة الجارية: اسماً يُنقل، أو حقلاً من اسم ينتهي هنا، أو قيمة جديدة."""
        kind, r = self.result, self.r
        if self.fails and r.random() < 0.15:
            t = self.text(env)
            return [Node(f"return error.Bad({t[0]})", f'raise Fail("Bad", {t[1]})')]
        fields = {"DI": [("B", "items"), ("C", "b.items")], "S": [("B", "name"), ("C", "note"), ("C", "b.name")], "B": [("C", "b")], "DS": [("C", "extra")]}
        parts = [(v, f) for k, f in fields.get(kind, []) for v, x in env.items() if x[0] == k and x[1] in ("hand", "closure")]
        if parts and r.random() < 0.7:
            v, f = r.choice(parts)
            env.pop(v)
            return [Node(f"return {v}.{f}", f"GIVEN = live({v}).{f}; {v} = MOVED; return GIVEN")]
        whole = [v for v, x in env.items() if x[0] == "B" and x[1] in ("hand", "closure")] if kind == "TD" else []
        if whole and r.random() < 0.7:              # حقلان من اسم واحد يخرجان معاً
            v = r.choice(whole)
            env.pop(v)
            return [Node(f"return {v}.items, {v}.name", f"GIVEN = (live({v}).items, {v}.name); {v} = MOVED; return GIVEN")]
        mine = [v for v, k in env.items() if k[0] == kind and k[1] in ("hand", "closure")]
        if mine and r.random() < 0.7:
            v = r.choice(mine)
            env.pop(v)
            return [Node(f"return {v}", f"GIVEN = live({v}); {v} = MOVED; return GIVEN")]
        m, p = self.value(kind, env)
        if m.startswith("(") and kind == "TD":
            m = m[1:-1]
        return [Node(f"return {m}", f"return {p}")]

    def function(self):
        r = self.r
        kind = r.choice(["DI", "DI", "DS", "DL", "B", "B", "TD", "U", "S", "C"])
        self.result, self.fails = kind, r.random() < 0.6
        name = f"f{len(self.names)}_{self.count}"
        self.count += 1
        p, t = self.name("DI"), self.name("S")
        env = {p: ("DI", "frozen"), t: ("S", "plain")}
        body = self.block(env, r.randint(2, 6), 0)
        tail = self.last(body)
        tail += self.give_back({k: v for k, v in env.items() if v[1] in ("frozen", "plain") and k in (p, t)})
        returns = f"({TYPES[kind].strip('()')}, error?)" if self.fails else TYPES[kind]
        if self.fails:
            self.instead[name] = self.value(kind, {})
        self.result, self.fails = None, False
        return name, kind, (f"func {name}({p} list[i64], {t} str) {returns}:", f"def {name}({p}, {t}):"), body

    @staticmethod
    def last(nodes):
        while nodes and nodes[-1].rest is not None:
            nodes = nodes[-1].rest
        return nodes

    # ------------------------------------------------------------- الكتابة

    def write(self):
        meem, py = [], []

        def put(nodes, depth, pdepth):
            pad, ppad = "    " * depth, "    " * pdepth
            if not nodes:
                meem.append(pad + 'print("")')
                py.append(ppad + 'out("")')
            for n in nodes:
                if n.rest is not None:
                    meem.append(pad + n.meem)
                    py.append(ppad + "try:")
                    put(n.rest or [Node('print("end")', 'out("end")')], depth, pdepth + 1)
                    py.append(ppad + "finally:")
                    py.append(ppad + "    " + n.python)
                    continue
                meem.extend(pad + line for line in n.meem.split("\n"))
                py.extend(ppad + line for line in n.python.split("\n"))
                for b in n.blocks:
                    put(b, depth + 1, pdepth + 1)
        for _name, _kind, (head, phead), body in self.functions:
            meem.append(head)
            py.append(phead)
            put(body, 1, 1)
            meem.append("")
        meem.append("func main():")
        py.append("def main():")
        put(self.main, 1, 1)
        for name, _kind, head, _b in self.functions:
            if name in self.instead:                        # قد تفشل: خطؤها يُطبع، وقيمة بدل ناتجها
                (m, q) = self.instead[name]
                for k, a, b in ((1, '[1, 2], "p" + str(1)', '[1, 2], "p1"'), (2, 'dynlist(4), "q"', '[4], "q"')):
                    x = f"r{k}_{name}"
                    meem += [f"    {x} = {name}({a}) iferr:", "        print(err)", f"        {x} = {m}", f"    print({x})"]
                    py += [f"    try: {x} = {name}({b})", "    except Fail as e:", "        out(e)", f"        {x} = {q}", f"    out({x})"]
                continue
            meem += [f"    print({name}([1, 2], \"p\" + str(1)))", f"    print({name}(dynlist(4), \"q\"))"]
            py += [f"    out({name}([1, 2], \"p1\"))", f"    out({name}([4], \"q\"))"]
        return HEADER + "\n".join(meem) + "\n", PRELUDE + "\n".join(py) + "\nmain()\n"

    def expected(self):
        """ناتج المرجع، أو رفع Dead: البرنامج يستعمل ما نُقل أو حُرّر."""
        space = {}
        exec(compile(self.write()[1], "<reference>", "exec"), space)
        return "".join(line + "\n" for line in space["OUT"])

    # ------------------------------------------------------------- الإفساد

    def broken(self):
        """[(ما أُفسد، النص)]: كل واحد منها يجب أن يُرفض. الأصل صحيح، وفي كل نسخة موضع واحد."""
        lines, found = self.write()[0].split("\n"), []
        start = HEADER.count("\n")
        def inserted(what, k, new):
            found.append((what, "\n".join(lines[:k] + new + lines[k:])))
        for k in range(start, len(lines)):
            line, pad = lines[k], len(lines[k]) - len(lines[k].lstrip())
            m = re.match(r" *loop (?:\w+, )?\w+ in (([a-z]+_\d+)\.([\w.]+)):$", line)
            if m:
                at = " " * (pad + 4)
                inserted("the whole changed under a loop on its field", k + 1, [at + f"{m[2]} = copy({m[2]})"])
                inserted("the whole freed under a loop on its field", k + 1, [at + f"free({m[2]})"])
                inserted("the field changed under its loop", k + 1, [at + f"{m[1]} = copy({m[1]})"])
                inserted("the field changed under its loop", k + 1, [at + f"swap({m[1]}, 0, 0)"])
            m = re.match(r" *loop (\w+)(, \w+)? in ([a-z]+_\d+)(\[.*\])?:$", line)
            if m and m[2] and not m[3].startswith("dm_"):
                inserted("changed under its loop", k + 1, [" " * (pad + 4) + f"free({m[3]})"])
                m = None
            if m and (m[2] or m[4]):                # حلقة على قاموس بقيمته، أو على جزء: أصلها لا يتغير فيها (0.24.0)
                at, name = " " * (pad + 4), m[3]
                for new in [f"free({name})"] + (["{0}[\"zz\"] = dynlist(1)", "remove({0}, \"a\")", "reserve({0}, 9)", "append({1}, 1)", "{1} = dynlist(1)", "{0} = dynmap(\"q\": dynlist(1))"]
                                                if m[2] else ["remove({0}, 0)", "reverse({0})", "{0} = copy({0})"]):
                    inserted("changed under its loop", k + 1, [at + new.format(name, (m[2] or ", ")[2:])])
            m = re.search(r"(?:add_item\(&\w+, |grown\(|eaten\(|passed\(|relay\()([a-z]+_\d+)[,)]", line)
            if m and not line.endswith(":") and not line.strip().startswith(f"{m[1]} ="):
                inserted("used after a function took it", k + 1, [" " * pad + f"print({m[1]})"])
                inserted("freed after a function took it", k + 1, [" " * pad + f"free({m[1]})"])
                put("lent, not given", [line.replace(f"({m[1]}", f"(&{m[1]}") if f"({m[1]}" in line else line.replace(f", {m[1]})", f", &{m[1]})")])
            for m in list(re.finditer(r"([a-z]+_\d+(?:\.\w+)?)\[[^\[\]]*:[^\[\]]*\]", line))[:1]:
                if not line.strip().startswith(("else", "case")):
                    inserted("a kept part", k, [" " * pad + f"kept_part = {m[0]}", " " * pad + "print(len(kept_part))"])
                    inserted("a part in a list", k, [" " * pad + f"kept_part = [{m[0]}]", " " * pad + "print(len(kept_part))"])
                    inserted("lent and changed", k, [" " * pad + f"print(two_of({m[0]}, remove({m[1]}, 0)))"])
            def put(what, new, k=k):
                found.append((what, "\n".join(lines[:k] + new + lines[k + 1:])))
            if line.strip().startswith("return ") and "(" not in line:
                put("nil after the value", [line + ", nil"])
            if " try " in line:
                put("no try", [line.replace("try ", "", 1)])
            if line.strip().startswith("_ = ") and "iferr" not in line:
                put("dropped with no _", [line.replace("_ = ", "", 1)])
            if line.endswith(" iferr:"):
                end = next(j for j in range(k + 1, len(lines) + 1) if j == len(lines) or lines[j].strip() and len(lines[j]) - len(lines[j].lstrip()) <= pad)
                names = line.split(" = ")[0].split(", ") if " = " in line else []
                names = [n.strip() for n in names if n.strip() != "_"]
                found.append(("no block", "\n".join(lines[:k] + [line[:-len(" iferr:")]] + lines[end:])))
                if names:
                    found.append(("no value", "\n".join(lines[:k + 1] + [" " * (pad + 4) + "print(err)"] + lines[end:])))
                    found.append(("read before its value", "\n".join(lines[:k + 1] + [" " * (pad + 4) + f"print({names[0]})"] + lines[k + 1:])))
                found.append(("err after its block", "\n".join(lines[:end] + [" " * pad + "print(err)"] + lines[end:])))
        return found

    def lists(self):
        """كل قوائم الجمل في البرنامج."""
        stack = [self.main] + [body for _n, _k, _h, body in self.functions]
        while stack:
            nodes = stack.pop()
            yield nodes
            for n in nodes:
                stack += n.blocks
                if n.rest is not None:
                    stack.append(n.rest)

    def spoil(self, r):
        """تعديل عشوائي واحد بلا مراعاة للقاعدة."""
        places = [x for x in self.lists() if x]
        nodes = r.choice(places)
        at = r.randrange(len(nodes))
        n = nodes[at]
        how = r.random()
        if how < 0.3 and n.rest is None and not n.meem.startswith(("else", "return")) and not (
                at + 1 < len(nodes) and nodes[at + 1].meem == "else:"):
            del nodes[at]
        elif how < 0.3 and n.rest is not None:
            nodes[at:at + 1] = n.rest
        elif how < 0.45 and at + 1 < len(nodes) and n.rest is None and nodes[at + 1].rest is None \
                and "else:" not in (nodes[at + 1].meem, nodes[min(at + 2, len(nodes) - 1)].meem, n.meem):
            nodes[at], nodes[at + 1] = nodes[at + 1], n
        elif how < 0.55 and n.meem != "else:" and n.rest is None and not re.match(r"(stop|skip|return)", n.meem):
            nodes.insert(at, Node(n.meem, n.python, n.blocks))
        else:
            known = [v for v, k in self.names.items() if k in DYNAMIC]
            if known and n.meem != "else:":
                v = r.choice(known)
                kind = self.names[v]
                extra = [Node(f"free({v})", f"live({v}); {v} = DEAD"), Node(f"print({v})", f"out({v})")]
                a = self.name(kind)
                extra += [Node(f"{a} = {v}", f"{a} = live({v}); {v} = MOVED"), Node(f"{v} = {v}", f"{v} = live({v})")]
                m, p = self.value(kind, {})
                extra += [Node(f"{v} = {m}", f"{v} = {p}"), Node(f"closure free({v})", f"{v} = close({v})", rest=nodes[at:])]
                chosen = r.choice(extra)
                if chosen.rest is not None:
                    del nodes[at:]              # ما بعد closure في كتلتها يجري قبلها
                nodes.insert(at, chosen)


if __name__ == "__main__":
    program = Life(int(sys.argv[1]))
    if "--spoil" in sys.argv:
        r = random.Random(int(sys.argv[sys.argv.index("--spoil") + 1]))
        for _ in range(r.randint(1, 3)):
            program.spoil(r)
    print(program.write()["--python" in sys.argv], end="")
