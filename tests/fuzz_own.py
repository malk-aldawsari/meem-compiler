# my_compiler/tests/fuzz_own.py
"""
مولّد بذور للمالك الواحد والتحرير التلقائي (0.21.0، docs/design-memory-2.md القسم 9، الشرط 2).

برنامج عشوائي لا مؤشر فيه ولا danger، يتعمّد التشارك: اسم من موضع، واسم من اسم، وتخزين مع بقاء الاستعمال، وتعديل بـ&،
وتغيير ما تمرّ عليه حلقة، وخروج مبكر، ونقل حول الحلقات. ومرجعه بايثون **بدلالة القيمة**: كل تخزين نسخة عميقة. فالبرنامج الذي
يقبله المجمّع إمّا أن يطابق المرجع، وإمّا أن القاعدة قبلت تشاركاً يُرى.

    program = OwnProgram(seed);  program.repair(rejected)     # يحذف ما يرفضه المجمّع سطراً سطراً حتى يقبل الباقي
    program.meem() ، program.python()

الجمل شجرة، ولكل سطر في نص ميم جملته، فالمرفوض يُحذف من النصين معاً. والباقي أخطر برنامج مقبول من هذه البذرة.

    python -m my_compiler.tests.fuzz_own 7            يطبع برنامج البذرة قبل الحذف
    python -m my_compiler.tests.fuzz_own 7 --python
"""
import random
import re
import sys

HEAP = ("S", "LI", "LS", "LL", "MS", "ML", "P", "LP", "B")
TYPES = {"I": "i64", "S": "str", "LI": "list[i64]", "LS": "list[str]", "LL": "list[list[i64]]", "MS": "map[str, str]",
         "ML": "map[str, list[str]]", "P": "person", "LP": "list[person]", "B": "box"}
ITEM = {"LI": "I", "LS": "S", "LL": "LI", "LP": "P", "MS": "S", "ML": "LS"}
FIELDS = {"name": "S", "tags": "LS", "n": "I"}
LISTS, MAPS = ("LI", "LS", "LL", "LP"), ("MS", "ML")
KEYS = ('"a"', '"b"', '"c"')

HEADER = '''struct person:
    name str
    tags list[str]
    n i64

enum box:
    full(items list[str])
    label(text str)
    nothing

errors:
    Refused

func swap_texts(p &list[str]) i64:
    p = ["new" + str(len(p))]
    return 1

func swap_lists(p &list[list[i64]]) i64:
    p[0] = [len(p), 5]
    return 1

func swap_map(p &map[str, str]) i64:
    p["a"] = "new" + str(len(p))
    return 1

'''
PRELUDE = '''import copy
class person:
    def __init__(s, name, tags, n): s.name, s.tags, s.n = name, tags, n
class box:
    def __init__(s, kind, value=None): s.kind, s.value = kind, value
def D(x): return copy.deepcopy(x)
OUT = []
def fmt(x):
    if x is None: return "nil"
    if x is True or x is False: return "true" if x else "false"
    if isinstance(x, list): return "[" + ", ".join(fmt(e) for e in x) + "]"
    if isinstance(x, dict): return "{" + ", ".join(k + ": " + fmt(v) for k, v in x.items()) + "}"
    if isinstance(x, person): return "person { name: " + x.name + ", tags: " + fmt(x.tags) + ", n: " + str(x.n) + " }"
    if isinstance(x, box):
        return x.kind if x.value is None else x.kind + ("(items: " if x.kind == "full" else "(text: ") + fmt(x.value) + ")"
    return str(x)
def out(*a): OUT.append("".join(fmt(x) for x in a))
def split(t): return t.split(",")
def put(q, i, v): q[i] = v
'''


class Node:
    """جملة: سطر ميم وسطر بايثون، وكتل تحتها. dead: حُذفت."""

    def __init__(self, meem, python, blocks=()):
        self.meem, self.python, self.blocks, self.dead = meem, python, list(blocks), False


class Var:
    def __init__(self, name, kind, param=False, ref=False, item=False):
        self.name, self.kind, self.param, self.ref, self.item = name, kind, param, ref, item


class OwnProgram:
    def __init__(self, seed, size=26):
        self.r = random.Random(seed)
        self.count = 0
        self.functions = []         # (الاسم، أنواع المعاملات، مواضع &، نوع الإرجاع، قد تفشل؟)
        self.vars = []
        self.loop = 0
        self.returns = None         # نوع إرجاع الدالة الجارية
        self.fails = False
        self.main = True            # الجسم الجاري جسم main
        self.tree = []              # (رأس ميم، رأس بايثون، جمل الجسم، ذيل)
        for _ in range(self.r.randint(3, 6)):
            self.function()
        self.vars = []
        body = self.block(size, 0)
        self.tree.append(("func main():", "def main():", body, []))

    # ------------------------------------------------------------- أسماء وتعابير
    def name(self, prefix):
        self.count += 1
        return f"{prefix}{self.count}"

    def pick(self, kind, writable=False):
        found = [v for v in self.vars if v.kind == kind and not (writable and ((v.param and not v.ref) or v.item))]
        return self.r.choice(found) if found else None

    def place(self, kind, writable=False):
        """(ميم، بايثون، شرط ميم، شرط بايثون) لموضع من هذا النوع، أو None. الشرط: الفهرس أو المفتاح موجود."""
        r, options = self.r, []
        for v in self.vars:
            if writable and ((v.param and not v.ref) or v.item):
                continue
            n = v.name
            if v.kind == kind:
                options.append((n, n, "", ""))
            if ITEM.get(v.kind) == kind:
                if v.kind in LISTS:
                    i = r.randint(0, 2)
                    options.append((f"{n}[{i}]", f"{n}[{i}]", f"len({n}) > {i}", f"len({n}) > {i}"))
                else:
                    k = r.choice(KEYS)
                    options.append((f"{n}[{k}]", f"{n}[{k}]", f"contains({n}, {k})", f"{k} in {n}"))
            if v.kind == "P":
                options += [(f"{n}.{f}", f"{n}.{f}", "", "") for f, t in FIELDS.items() if t == kind]
            if v.kind == "LP":
                options += [(f"{n}[0].{f}", f"{n}[0].{f}", f"len({n}) > 0", f"len({n}) > 0") for f, t in FIELDS.items() if t == kind]
        return r.choice(options) if options else None

    def number(self):
        r = self.r
        lists = [v for v in self.vars if v.kind in LISTS + MAPS + ("S",)]
        if lists and r.random() < 0.4:
            v = r.choice(lists)
            return f"len({v.name})", f"len({v.name})"
        n = str(r.randint(0, 9))
        return n, n

    def expr(self, kind, depth=2):
        """(ميم، بايثون، شروط ميم، شروط بايثون). بايثون لا ينسخ هنا: النسخ عند التخزين."""
        r = self.r
        roll = r.random()
        place = self.place(kind) if roll < 0.5 else None
        if place:
            m, p, gm, gp = place
            if kind != "S" and kind != "I" and r.random() < 0.55:
                return f"copy({m})", p, [gm], [gp]
            return m, p, [gm], [gp]
        if roll < 0.62 and depth:
            found = [f for f in self.functions if f[3] == kind and not f[4] and not f[2]]
            if found:
                return self.call(r.choice(found), depth - 1)
        a = lambda k: self.expr(k, depth - 1) if depth else self.literal(k)      # noqa: E731
        join = lambda *xs: (sum((x[2] for x in xs), []), sum((x[3] for x in xs), []))      # noqa: E731
        if kind == "I":
            return (*self.number(), [], [])
        if kind == "S" and depth:
            how = r.randint(0, 5)
            if how == 0:
                x, y = a("S"), a("S")
                return f"{x[0]} + {y[0]}", f"({x[1]} + {y[1]})", *join(x, y)
            if how == 1:
                x, n = a("S"), self.number()
                return f"{x[0]} + str({n[0]})", f"({x[1]} + str({n[1]}))", *join(x)
            if how == 2:
                x, k = a("S"), r.randint(1, 4)
                return f"sub({x[0]}, 0, {k})", f"{x[1]}[0:{k}]", *join(x)
            if how == 3:
                x = a("S")
                return f"upper({x[0]})", f"{x[1]}.upper()", *join(x)
            if how == 4:
                x = a("LS")
                return f'join({x[0]}, ",")', f'",".join({x[1]})', *join(x)
            x = a("S")
            return f'trim(" " + {x[0]})', f'(" " + {x[1]}).strip()', *join(x)
        if kind == "LS" and depth and r.random() < 0.4:
            if r.random() < 0.5:
                x = a("S")
                return f'split({x[0]}, ",")', f"split({x[1]})", *join(x)
            x = a(r.choice(MAPS))
            return f"keys({x[0]})", f"list({x[1]}.keys())", *join(x)
        if kind in LISTS and depth:
            xs = [a(ITEM[kind]) for _ in range(r.randint(1, 3))]
            return (f"[{', '.join(x[0] for x in xs)}]", f"[{', '.join(f'D({x[1]})' for x in xs)}]", *join(*xs))
        if kind in MAPS and depth:
            ks = r.sample(KEYS, r.randint(1, 2))
            xs = [a(ITEM[kind]) for _ in ks]
            return (f"{{{', '.join(f'{k}: {x[0]}' for k, x in zip(ks, xs))}}}",
                    f"{{{', '.join(f'{k}: D({x[1]})' for k, x in zip(ks, xs))}}}", *join(*xs))
        if kind == "P" and depth:
            s, t, n = a("S"), a("LS"), self.number()
            return f"person({s[0]}, {t[0]}, {n[0]})", f"person({s[1]}, D({t[1]}), {n[1]})", *join(s, t)
        if kind == "B" and depth and r.random() < 0.8:
            if r.random() < 0.6:
                x = a("LS")
                return f"box.full({x[0]})", f'box("full", D({x[1]}))', *join(x)
            x = a("S")
            return f"box.label({x[0]})", f'box("label", {x[1]})', *join(x)
        return self.literal(kind)

    def literal(self, kind):
        r = self.r
        word = f'"{r.choice(("one", "two", "x,y,z", "meem", ""))}{r.randint(0, 99)}"'
        n = str(r.randint(0, 9))
        both = {"I": (n, n), "S": (word, word), "LI": (f"[{n}, 7]",) * 2, "LS": (f'[{word}, "k"]',) * 2, "LL": (f"[[{n}], [8, 9]]",) * 2,
                "MS": (f'{{"a": {word}}}',) * 2, "ML": (f'{{"a": [{word}], "b": ["z"]}}',) * 2,
                "P": (f'person({word}, ["t"], {n})',) * 2, "LP": (f'[person({word}, ["u"], {n})]',) * 2}
        if kind == "B":
            return "box.nothing", 'box("nothing")', [], []
        return (*both[kind], [], [])

    def call(self, f, depth):
        xs = [self.expr(k, depth) for k in f[1]]
        # المعامل للقراءة: المستدعي يمرّر بلا نسخ
        return (f"{f[0]}({', '.join(x[0] for x in xs)})", f"{f[0]}({', '.join(x[1] for x in xs)})",
                sum((x[2] for x in xs), []), sum((x[3] for x in xs), []))

    # ------------------------------------------------------------- الدوال
    def function(self):
        r = self.r
        self.main = False
        name = self.name("f")
        kinds = [r.choice(HEAP) for _ in range(r.randint(1, 3))]
        lent = {i for i in range(len(kinds)) if r.random() < 0.35}
        fails = r.random() < 0.25 and not lent
        result = None if lent else r.choice(HEAP)
        params = [Var(self.name("p"), k, param=True, ref=i in lent) for i, k in enumerate(kinds)]
        self.vars, self.returns, self.fails = list(params), result, fails
        body = self.block(r.randint(3, 8), 0)
        tail = []
        refs = [p.name for p in params if p.ref]
        if result:
            e = self.expr(result)
            ok = self.literal(result)
            guard, guard_py = self.guards(e)
            back = (lambda m, p: (f"return {m}, nil", f"return (D({p}), None)")) if fails else (lambda m, p: (f"return {m}", f"return D({p})"))
            if guard:
                tail.append(Node(f"if {guard}:", f"if {guard_py}:", [[Node(*back(e[0], e[1]))]]))
            else:
                tail.append(Node(*back(e[0], e[1])))
            last = Node(*back(ok[0], ok[1]))
            last.fixed = True                       # السطر الأخير لا يُحذف: كل مسار يرجع
            tail.append(last)
        kind = TYPES[result] if result else ""
        shown = f"({kind}, error?)" if fails else kind
        head = f"func {name}({', '.join(f'{p.name} ' + ('&' if p.ref else '') + TYPES[p.kind] for p in params)})" + (f" {shown}" if shown else "") + ":"
        self.tree.append((head, f"def {name}({', '.join(p.name for p in params)}):", body + tail,
                          [f"return ({', '.join(refs)},)"] if refs else []))
        self.functions.append((name, kinds, lent, result, fails))
        self.returns, self.fails, self.main = None, False, True

    @staticmethod
    def guards(*exprs):
        gm = [g for e in exprs for g in e[2] if g]
        gp = [g for e in exprs for g in e[3] if g]
        return " and ".join(dict.fromkeys(gm)), " and ".join(dict.fromkeys(gp))

    def guarded(self, exprs, make):
        """الجملة، داخل if بشروط فهارسها إن كانت."""
        guard, guard_py = self.guards(*exprs)
        return Node(f"if {guard}:", f"if {guard_py}:", [make]) if guard else None

    # ------------------------------------------------------------- الجمل
    def block(self, size, depth):
        saved = list(self.vars)
        out = []
        for _ in range(size):
            out += self.statement(depth)
        # ما عُرّف داخل كتلة لا يُستعمل بعدها (قد لا يُنفَّذ)
        self.vars = saved if depth else self.vars
        return out

    def wrap(self, exprs, nodes):
        guard = self.guarded(exprs, nodes)
        return [guard] if guard else nodes

    def statement(self, depth):
        r = self.r
        if len(self.vars) >= 3 and r.random() < 0.14:
            found = self.pattern(depth)
            if found:
                return found
        items = [v for v in self.vars if v.item and v.kind != "I"]
        if items and r.random() < 0.3:
            return self.write_item(r.choice(items))
        roll = r.random()
        if roll < 0.20 or len(self.vars) < 3:                       # متغير جديد
            kind = r.choice(HEAP)
            e = self.expr(kind)
            guard, _ = self.guards(e)
            if guard:
                e = self.literal(kind)
            v = Var(self.name("v"), kind)
            self.vars.append(v)
            return [Node(f"{v.name} {TYPES[kind]} = {e[0]}", f"{v.name} = D({e[1]})")]
        if roll < 0.30:                                             # اسم من موضع: المشاركة التي تُختبر
            kind = r.choice(HEAP)
            p = self.place(kind)
            if p:
                v = Var(self.name("a"), kind)
                if p[2]:
                    body = [Node(f"{v.name} = {p[0]}", f"{v.name} = D({p[1]})")]
                    saved = list(self.vars)
                    self.vars.append(v)
                    for _ in range(r.randint(1, 4)):
                        body += self.statement(depth + 1)
                    body.append(Node(f"print({v.name})", f"out({v.name})"))
                    self.vars = saved
                    return [Node(f"if {p[2]}:", f"if {p[3]}:", [body])]
                self.vars.append(v)
                return [Node(f"{v.name} = {p[0]}", f"{v.name} = D({p[1]})")]
        if roll < 0.40:                                             # إسناد فوق قيمة
            kind = r.choice(HEAP)
            p = self.place(kind, writable=True)
            if p:
                e = self.expr(kind)
                return self.wrap([(0, 0, [p[2]], [p[3]]), e], [Node(f"{p[0]} = {e[0]}", f"{p[1]} = D({e[1]})")])
        if roll < 0.56:                                             # تعديل في المكان
            kind = r.choice(LISTS + MAPS + ("S",))
            p = self.place(kind, writable=True)
            if p:
                g = (0, 0, [p[2]], [p[3]])
                if kind == "S":
                    e = self.expr("S", 1)
                    return self.wrap([g, e], [Node(f"{p[0]} += {e[0]}", f"{p[1]} = {p[1]} + {e[1]}")])
                e = self.expr(ITEM[kind])
                if kind in MAPS:
                    k = r.choice(KEYS)
                    if r.random() < 0.25:
                        return self.wrap([g, (0, 0, [f"contains({p[0]}, {k})"], [f"{k} in {p[1]}"])],
                                         [Node(f"_ = remove({p[0]}, {k})", f"{p[1]}.pop({k})")])
                    return self.wrap([g, e], [Node(f"{p[0]}[{k}] = {e[0]}", f"put({p[1]}, {k}, D({e[1]}))")])
                how = r.random()
                if how < 0.55:
                    return self.wrap([g, e], [Node(f"append({p[0]}, {e[0]})", f"{p[1]}.append(D({e[1]}))")])
                if how < 0.7:
                    return self.wrap([g, e], [Node(f"insert({p[0]}, 0, {e[0]})", f"{p[1]}.insert(0, D({e[1]}))")])
                if how < 0.85:
                    return self.wrap([g, (0, 0, [f"len({p[0]}) > 0"], [f"len({p[1]}) > 0"])],
                                     [Node(f"remove({p[0]}, 0)", f"{p[1]}.pop(0)")])
                return self.wrap([g], [Node(f"reverse({p[0]})", f"{p[1]}.reverse()")])
        if roll < 0.66:                                             # إعارة
            found = [f for f in self.functions if f[2]]
            if found:
                f = r.choice(found)
                args, targets, gs = [], [], []
                for i, kind in enumerate(f[1]):
                    if i in f[2]:
                        v = self.pick(kind, writable=True)
                        if v is None:
                            return []
                        args.append((f"&{v.name}", v.name))
                        targets.append(v.name)
                    else:
                        e = self.expr(kind, 1)
                        gs.append(e)
                        args.append((e[0], f"D({e[1]})"))
                return self.wrap(gs, [Node(f"{f[0]}({', '.join(a[0] for a in args)})",
                                           f"({', '.join(targets)},) = {f[0]}({', '.join(a[1] for a in args)})")])
        if roll < 0.70:                                             # نداء قد يفشل
            found = [f for f in self.functions if f[4]]
            if found:
                f = r.choice(found)
                e = self.call(f, 1)
                v, err = Var(self.name("v"), f[3]), self.name("err")
                body = [Node(f"{v.name}, {err} = {e[0]}", f"{v.name}, {err} = {e[1]}"),
                        Node(f"if {err} != nil:", f"if {err} is not None:", [[Node(f"print({err})", f"out({err})")]]),
                        Node(f"if {err} == nil:", f"if {err} is None:", [[Node(f"print({v.name})", f"out({v.name})")]])]
                return self.wrap([e], body)
        if roll < 0.74:                                             # تحرير مبكر، أو مؤجل
            v = r.choice(self.vars)
            if not v.param and not v.item:
                if r.random() < 0.5:
                    return [Node(f"closure free({v.name})", "pass")]
                self.vars = [x for x in self.vars if x is not v]
                return [Node(f"free({v.name})", "pass")]
        if roll < 0.82 and depth < 3:                               # فرعان
            n = self.number()
            cond = r.choice((f"{n[0]} > {r.randint(0, 3)}", f"{n[0]} % 2 == {r.randint(0, 1)}"))
            cond_py = cond.replace(n[0], n[1])
            node = Node(f"if {cond}:", f"if {cond_py}:", [self.block(r.randint(1, 4), depth + 1)])
            if r.random() < 0.5:
                node.blocks.append(self.block(r.randint(1, 3), depth + 1))
            return [node]
        if roll < 0.92 and depth < 3:
            return self.loops(depth)
        if roll < 0.95 and depth and self.loop:
            return [Node(*r.choice((("skip", "continue"), ("stop", "break"))))]
        if roll < 0.97 and depth and self.returns:
            if self.fails and r.random() < 0.6:
                return [Node("return error.Refused", 'return (None, "Refused")')]
            e = self.expr(self.returns)
            tail, tail_py = (f"return {e[0]}, nil", f"return (D({e[1]}), None)") if self.fails else (f"return {e[0]}", f"return D({e[1]})")
            return self.wrap([e], [Node(tail, tail_py)])
        if roll < 0.985 and depth < 3:
            v = self.pick("B")
            if v:
                x, y = Var(self.name("m"), "LS", item=True), Var(self.name("m"), "S", item=True)
                if r.random() < 0.4:
                    y.name = x.name                 # اسم واحد بنوعين في الحالتين
                saved = list(self.vars)
                self.vars.append(x)
                first = [Node(f"print({x.name})", f"out({x.name})")] + self.block(r.randint(1, 3), depth + 1) \
                    + [Node(f"print({x.name})", f"out({x.name})")]
                self.vars = saved + [y]
                second = [Node(f"print({y.name})", f"out({y.name})")] + self.block(r.randint(0, 2), depth + 1)
                self.vars = saved
                node = Node(f"match {v.name}:", "", [])
                node.cases = [(f"case box.full({x.name}):", f'if {v.name}.kind == "full":', f"{x.name} = D({v.name}.value)", first),
                              (f"case box.label({y.name}):", f'elif {v.name}.kind == "label":', f"{y.name} = {v.name}.value", second),
                              ("case box.nothing:", "else:", "pass", [Node('print("nothing")', 'out("nothing")')])]
                return [node]
        xs = [self.expr(r.choice(HEAP), 1) for _ in range(r.randint(1, 2))]
        return self.wrap(xs, [Node(f"print({', \" \", '.join(x[0] for x in xs)})", f"out({', \" \", '.join(x[1] for x in xs)})")])

    def write_item(self, v):
        """
        كتابة على متغير حلقة أو رابط match (ثغرة 0.21.1): كله، أو +=، أو حقل فيه، أو إعارته بـ&. الأصل لا يتغير أبداً، والمرجع يمرّ على لقطة.
        """
        r, n = self.r, v.name
        shown = Node(f"print({n})", f"out({n})")
        how = r.random()
        if v.kind == "S" and how < 0.5:
            e = self.expr("S", 1)
            return self.wrap([e], [Node(f"{n} += {e[0]}", f"{n} = {n} + {e[1]}"), shown])
        if v.kind == "P" and how < 0.6:
            e = self.expr("S", 1)
            if how < 0.45:
                return self.wrap([e], [Node(f"{n}.name += {e[0]}", f"{n}.name = {n}.name + {e[1]}"), shown])
            return self.wrap([e], [Node(f"{n}.name = {e[0]}", f"{n}.name = {e[1]}"), shown])
        if how > 0.8:
            found = [f for f in self.functions if len(f[2]) == 1 and f[1][min(f[2])] == v.kind]
            if found:
                f = r.choice(found)
                gs = [None if i in f[2] else self.expr(kind, 1) for i, kind in enumerate(f[1])]
                return self.wrap([g for g in gs if g], [
                    Node(f"{f[0]}({', '.join('&' + n if g is None else g[0] for g in gs)})",
                         f"({n},) = {f[0]}({', '.join(n if g is None else f'D({g[1]})' for g in gs)})"), shown])
        e = self.expr(v.kind)
        return self.wrap([e], [Node(f"{n} = {e[0]}", f"{n} = D({e[1]})"), shown])

    def change(self, v):
        """جملة تغيّر المتغير: كله، أو عنصراً فيه."""
        r = self.r
        e = self.literal(v.kind)
        how = r.random()
        if how < 0.4:
            return Node(f"{v.name} = {e[0]}", f"{v.name} = D({e[1]})")
        x = self.literal(ITEM[v.kind]) if v.kind in ITEM else None
        if v.kind in LISTS and how < 0.75:
            return Node(f"if len({v.name}) > 0:", f"if len({v.name}) > 0:", [[Node(f"{v.name}[0] = {x[0]}", f"{v.name}[0] = D({x[1]})")]])
        if v.kind in LISTS:
            return Node(f"if len({v.name}) > 0:", f"if len({v.name}) > 0:", [[Node(f"remove({v.name}, 0)", f"{v.name}.pop(0)")]])
        if v.kind in MAPS:
            k = r.choice(KEYS)
            return Node(f"{v.name}[{k}] = {x[0]}", f"put({v.name}, {k}, D({x[1]}))")
        if v.kind == "P":
            f, t = r.choice((("name", "S"), ("tags", "LS")))
            x = self.literal(t)
            return Node(f"{v.name}.{f} = {x[0]}", f"{v.name}.{f} = D({x[1]})")
        return Node(f"{v.name} = {e[0]}", f"{v.name} = D({e[1]})")

    def pattern(self, depth):
        """
        الأشكال التي يخطئ فيها فحص الملكية، والعشوائي وحده نادراً ما يصنعها كاملة: سلسلة أسماء ثم يتغير أصلها، وقيمة تُحمل
        حول حلقة، ونقل في فرع أو دورة، وقراءة مع إعارة، واسم من عنصر حلقة بعد تغيّر القائمة.
        """
        r = self.r
        owners = [v for v in self.vars if v.kind in ("LS", "LL", "ML", "LP", "MS", "P", "S") and not (v.param and not v.ref) and not v.item]
        if not owners:
            return None
        root = r.choice(owners)
        saved = list(self.vars)
        show = lambda n: Node(f"print({n})", f"out({n})")        # noqa: E731
        name = lambda n, m, p: Node(f"{n} = {m}", f"{n} = D({p})")       # noqa: E731
        steps = {"LS": [("[0]", "S")], "LL": [("[0]", "LI")], "LP": [("[0]", "P"), ("[0].tags", "LS"), ("[0].name", "S")],
                 "ML": [('["a"]', "LS")], "MS": [('["a"]', "S")], "P": [(".tags", "LS"), (".name", "S")], "S": [("", "S")]}
        guard = {"LS": f"len({root.name}) > 0", "LL": f"len({root.name}) > 0", "LP": f"len({root.name}) > 0",
                 "ML": f'contains({root.name}, "a")', "MS": f'contains({root.name}, "a")'}.get(root.kind)
        step, kind = r.choice(steps[root.kind])
        a, b, c = self.name("a"), self.name("a"), self.name("a")
        how = r.randint(0, 8)
        whole = self.literal(root.kind)
        again = Node(f"{root.name} = {whole[0]}", f"{root.name} = D({whole[1]})")
        if how == 6 and root.kind in ("LS", "LL", "MS"):        # قراءة وإعارة في جملة واحدة: المرجع من اليسار
            swap = {"LS": "swap_texts", "LL": "swap_lists", "MS": "swap_map"}[root.kind]
            after = {"LS": f'["new" + str(len({root.name}))]', "LL": f"[[len({root.name}), 5]] + {root.name}[1:]",
                     "MS": f'{{**{root.name}, "a": "new" + str(len({root.name}))}}'}[root.kind]
            body = [Node(f'print({root.name}{step}, " ", {swap}(&{root.name}))',
                         f'OUT.append(fmt({root.name}{step}) + " 1"); {root.name} = {after}'), show(root.name)]
        elif how <= 1:                            # سلسلة: a = root[0]؛ b = a؛ (c = b)؛ يتغير root؛ يُقرأ آخرها
            body = [name(a, root.name + step, root.name + step), name(b, a, a)]
            last = b
            if r.random() < 0.4:
                body.append(name(c, b, b))
                last = c
            if r.random() < 0.3:
                body.append(show(a))
            body += [self.change(root)] if r.random() < 0.7 else [Node("if len(\"x\") == 1:", "if True:", [[self.change(root)]])]
            body.append(show(last))
        elif how == 2:                          # قيمة تُحمل إلى الدورة التالية
            i, whole = self.name("i"), self.literal(kind)
            body = [Node(f"{a} {TYPES[kind]} = {whole[0]}", f"{a} = D({whole[1]})"),
                    Node(f"loop {i} in range(3):", f"for {i} in range(3):",
                         [[show(a), name(a, root.name + step, root.name + step), self.change(root)]
                          + ([Node(f"if {i} == 1:", f"if {i} == 1:", [[Node("skip", "continue")]])] if r.random() < 0.4 else [])
                          + [self.change(root) if r.random() < 0.5 else show(a)]])]
            if guard:                           # الشرط داخل الحلقة كذلك: التغيير قد يُفرغه
                body[1].blocks[0][1:2] = [Node(f"if {guard}:", "if " + (guard if "contains" not in guard else f'"a" in {root.name}') + ":",
                                               [[name(a, root.name + step, root.name + step)]])]
        elif how == 3:                          # نقل في دورة أو فرع ثم قراءة
            bag = self.name("v")
            i = self.name("i")
            inner = [Node(f"append({bag}, {root.name})", f"{bag}.append(D({root.name}))")]
            branch = Node(f"if {i} == {r.randint(0, 1)}:", "", [[again]])       # إسناد قد لا يقع
            branch.python = branch.meem
            if r.random() < 0.7:
                inner.insert(r.randint(0, 1), branch)
            if r.random() < 0.3:
                inner.append(show(root.name))
            body = [Node(f"{bag} list[{TYPES[root.kind]}] = []", f"{bag} = []"),
                    Node(f"loop {i} in range(2):", f"for {i} in range(2):", [inner]), show(bag)]
            guard = None
        elif how == 4:                          # عنصر حلقة يُحفظ، ثم تتغير القائمة
            if root.kind not in ("LS", "LL", "LP"):
                return None
            w, item = self.name("w"), ITEM[root.kind]
            start = self.literal(item)
            body = [Node(f"{a} {TYPES[item]} = {start[0]}", f"{a} = D({start[1]})"),
                    Node(f"loop {w} in {root.name}:", f"for {w} in list(D({root.name})):", [[name(b, w, w), name(a, b, b)]]),
                    self.change(root), show(a)]
            guard = None
        elif how >= 7:                          # نقل في فرع يخرج (stop، skip، return) أو لا يخرج، والاسم يُستعمل بعد الفرع (0.21.1)
            bag, i = self.name("v"), self.name("i")
            leave = r.choice([("stop", "break"), ("stop", "break"), ("skip", "continue"), None] + ([("return", "return")] if self.main else []))
            inside = [Node(f"{bag} = [{root.name}]", f"{bag} = [D({root.name})]"), show(bag)]
            if r.random() < 0.25:               # قفز آخر قبل الخروج
                jump = r.choice([("stop", "break"), ("skip", "continue")])
                inside.append(Node(f"if {i} == {r.randint(0, 2)}:", f"if {i} == {r.randint(0, 2)}:", [[Node(*jump)]]))
                inside[-1].python = inside[-1].meem
            if leave:
                inside.append(Node(*leave))
            branch = Node(f"if {i} == {r.randint(0, 2)}:", "", [inside])
            branch.python = branch.meem
            inner = [branch, self.change(root), show(root.name)]
            if r.random() < 0.4:
                inner.insert(r.randint(0, 2), again)
            body = [Node(f"loop {i} in range(3):", f"for {i} in range(3):", [inner])]
            if r.random() < 0.6:
                body.append(again)
            body.append(show(root.name))
            guard = None
        else:                                   # إعارة وقراءة في جملة واحدة
            lenders = [f for f in self.functions if f[2] == {0} and len(f[1]) == 1 and f[1][0] == root.kind]
            if not lenders:
                return None
            f = r.choice(lenders)
            body = [name(a, root.name + step, root.name + step), Node(f"{f[0]}(&{root.name})", f"({root.name},) = {f[0]}(D({root.name}))"), show(a)]
        self.vars = saved
        if guard:
            py = guard if "contains" not in guard else f'"a" in {root.name}'
            return [Node(f"if {guard}:", f"if {py}:", [body])]
        return body

    def loops(self, depth):
        r = self.r
        saved = list(self.vars)
        self.loop += 1
        try:
            how = r.random()
            if how < 0.35:
                n = r.randint(1, 4)
                v = Var(self.name("i"), "I", item=True)
                self.vars.append(v)
                return [Node(f"loop {v.name} in range({n}):", f"for {v.name} in range({n}):", [self.block(r.randint(1, 5), depth + 1)])]
            if how < 0.5:
                c = self.name("c")
                body = self.block(r.randint(1, 4), depth + 1)
                return [Node(f"{c} = 0", f"{c} = 0"),
                        Node(f"loop {c} < {r.randint(1, 3)}:", "", [[Node(f"{c} += 1", f"{c} += 1")] + body])]
            kind = r.choice(LISTS + ("MS",))
            p = self.place(kind)
            if p is None:
                return []
            v = Var(self.name("w"), "S" if kind == "MS" else ITEM[kind], item=True)
            self.vars.append(v)
            # المرجع يمرّ على لقطة: تغيير الأصل أثناء الحلقة يُرى فرقاً إن قبله المجمّع
            node = Node(f"loop {v.name} in {p[0]}:", f"for {v.name} in list(D({p[1]})):", [self.block(r.randint(1, 5), depth + 1)])
            self.vars = saved
            roll = r.random()
            if roll < 0.15:
                self.vars.append(v)                     # يُقرأ بعد حلقته: يجب أن يُرفض
            elif roll < 0.35 and not p[2]:              # والاسم نفسه بعد حلقته متغير جديد
                e = self.literal(v.kind)
                self.vars.append(Var(v.name, v.kind))
                return [node, Node(f"{v.name} = {e[0]}", f"{v.name} = D({e[1]})"), Node(f"print({v.name})", f"out({v.name})")]
            return self.wrap([(0, 0, [p[2]], [p[3]])], [node])
        finally:
            self.loop -= 1
            self.vars = [x for x in self.vars if x in saved or x.kind != "I"] if self.vars is not saved else saved

    # ------------------------------------------------------------- النصّان
    def write(self):
        """(أسطر ميم، أسطر بايثون، {رقم سطر ميم: جملته})."""
        meem, python, owner = HEADER.split("\n")[:-1], PRELUDE.split("\n")[:-1], {}

        def put(node, m, p, d):
            meem.append("    " * d + m)
            owner[len(meem)] = node
            if p:
                python.append("    " * d + p)

        def walk(nodes, d):
            """يكتب كتلة. يرجع هل كُتب فيها شيء."""
            start = len(meem)
            for node in nodes:
                if node.dead:
                    continue
                if getattr(node, "cases", None):
                    put(node, node.meem, "if True:", d)
                    for m, p, bind, body in node.cases:
                        put(node, m, p, d + 1)
                        python.append("    " * (d + 2) + bind)
                        if not walk(body, d + 2):
                            put(node, "_ = 0", "pass", d + 2)
                    continue
                if node.blocks:
                    head = node.python or "while " + node.meem[len("loop "):]
                    put(node, node.meem, head, d)
                    if not walk(node.blocks[0], d + 1):
                        put(node, "_ = 0", "pass", d + 1)
                    if len(node.blocks) > 1:
                        put(node, "else:", "else:", d)
                        if not walk(node.blocks[1], d + 1):
                            put(node, "_ = 0", "pass", d + 1)
                    continue
                put(node, node.meem, node.python, d)
                if node.meem.startswith(("return", "skip", "stop")):
                    break                               # ما بعدها في الكتلة لا يُبلغ
            return len(meem) > start
        for head, head_py, body, tail in self.tree:
            meem.append(head)
            owner[len(meem)] = None
            python.append(head_py)
            if not walk(body, 1):
                meem.append("    _ = 0")
                python.append("    pass")
            python.extend("    " + t for t in tail)
            meem.append("")
        python.append("main()")
        return meem, python, owner

    def meem(self):
        return "\n".join(self.write()[0]) + "\n"

    def python(self):
        return "\n".join(self.write()[1]) + "\n"

    def nodes(self):
        stack = [n for _h, _p, body, _t in self.tree for n in body]
        while stack:
            node = stack.pop()
            yield node
            for block in node.blocks + [c[3] for c in getattr(node, "cases", ())]:
                stack.extend(block)

    def drop(self, lines):
        """يحذف جمل الأسطر المرفوضة، ومع التعريف كل جملة تذكر اسمه. يرجع هل حُذف شيء."""
        owner = self.write()[2]
        done = False
        for line in lines:
            node = owner.get(line)
            if node is None or node.dead or getattr(node, "fixed", False):
                continue
            node.dead = done = True
            made = re.match(r"([vac]\d+)(, err\d+)?( [\w\[\], ]+)? = ", node.meem)
            if made:
                self.forget(made.group(1))
        return done

    def forget(self, name):
        """يحذف كل جملة تذكر الاسم. يرجع هل حُذف شيء."""
        word, done = re.compile(rf"\b{name}\b"), False
        for other in self.nodes():
            if word.search(other.meem) and not other.dead and not getattr(other, "fixed", False):
                other.dead = done = True
        return done

    def repair(self, rejected, rounds=60):
        """
        rejected(نص) -> [(السطر، من القاعدة؟)]. يحذف المرفوض حتى يقبل الباقي: أخطاء ما حُذف تعريفه أو قراءته كلها معاً، ومن
        أخطاء القاعدة أول اثنين في الجولة (حذف أحدهما يصلح غيره غالباً). يرجع عدد ما حُذف، أو None إن تعذّر.
        """
        dropped = 0
        for _ in range(rounds):
            found = rejected(self.meem())
            if not found:
                return dropped
            own = [line for line, rule in found if rule]
            lines = [line for line, rule in found if not rule] or own[:2]
            if not self.drop(lines) and not self.drop(own):
                return None
            dropped += len(lines)
        return None

    def expected(self):
        """ناتج المرجع: بايثون بدلالة القيمة."""
        space = {}
        exec(compile(self.python(), "<reference>", "exec"), space)
        return "".join(line + "\n" for line in space["OUT"])


if __name__ == "__main__":
    program = OwnProgram(int(sys.argv[1]))
    print(program.python() if "--python" in sys.argv else program.meem(), end="")
