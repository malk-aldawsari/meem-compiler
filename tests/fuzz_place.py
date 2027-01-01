# my_compiler/tests/fuzz_place.py
"""
مولّد برامج أسماء الأماكن (unit = &units[i]، وifnil، وcollections.Slots)، ومعه مرجع بايثون ينفّذ البرنامج نفسه. كل حاوية في المرجع لها رقم
يزيد مع كل تغيير في بنيتها، والاسم يحمل أرقام ما في طريقه: فاستعماله بعد تغيّر أحدها يرفع Dead، ولو بقي العنصر في مكانه مصادفة.

  * careful=True: المولّد لا يغيّر أصل اسم سيُستعمل. يجب أن يُقبل البرنامج، ويطابق المرجع.
  * careful=False: جمل بلا عناية. أكثرها يُرفض؛ وما يُقبل لا يرفع Dead أبداً.
  * broken(): نسخ من برنامج مقبول فيها تغيير للأصل قبل استعمال الاسم في كتلته: يجب أن تُرفض كلها.

ما فيه: مسارات متداخلة، ونزول في شجرة، وعنصران معاً، وآخر استعمال داخل حلقة وفرع وiferr وifnil وclosure، وقاموس، ومصفوفة، واختياري.

    python -m my_compiler.tests.fuzz_place 7 [--wild]
"""
import random
import sys

HEADER = '''import collections

errors:
    Odd

struct Part:
    n i64
    tags dynlist[str]

struct Unit:
    name str
    hp i64
    brood dynlist[i64] = dynlist[i64]()
    mark i64? = nil
    part Part = Part(0, dynlist[str]())

struct Node:
    n i64
    kids dynlist[Node] = dynlist[Node]()

struct World:
    cells array[Unit, 3]
    root Node
    units dynlist[Unit] = dynlist[Unit]()
    table dynmap[str, Unit] = dynmap[str, Unit]()
    slots collections.Slots[Unit] = collections.Slots[Unit]()

func unit(n i64) Unit:
    return Unit("u" + str(n), n, dynlist(n, n + 1))

func touch(u &Unit):
    append(u.brood, u.hp)
    u.brood = copy(u.brood)
    u.hp += 1

func pair(a, b &Unit):
    loop x in a.brood:
        b.hp += x
    append(b.brood, a.hp)
    a.name += "+"

func read_one(a &Unit, b Unit):
    a.brood = dynlist(b.hp)
    a.hp += len(b.brood)

func grow(w &World):
    append(w.units, unit(len(w.units)))
    w.table["g" + str(len(w.table))] = unit(7)
    _ = append(w.slots, unit(8))

func lower(a, b Unit) bool:
    return a.hp < b.hp

func may(n i64) (i64, error?):
    if n % 2 == 1:
        return error.Odd
    return n

func main():
    w = World([unit(90), unit(91), unit(92)], Node(0))
    loop i in range(4):
        append(w.units, unit(i))
        w.table["k" + str(i)] = unit(i + 10)
    hs = dynlist[collections.Handle[Unit]]()
    loop i in range(4):
        append(hs, append(w.slots, unit(i + 20)))
        append(w.root.kids, Node(i))
        append(w.root.kids[i].kids, Node(i + 10))
'''


class Dead(Exception): pass
class Stop3(Exception): pass
class Leave(Exception): pass


class Box:
    """قائمة أو قاموس أو Slots: ما فيها، ورقم يزيد مع كل تغيير في بنيتها."""
    def __init__(self, items): self.items, self.age = items, 0


class Unit:
    def __init__(self, n):
        self.name, self.hp, self.brood, self.mark, self.age = "u" + str(n), n, Box([n, n + 1]), None, 0        # age لـ mark
        self.part_n, self.tags = 0, Box([])


class Node:
    def __init__(self, n): self.n, self.kids = n, Box([])


def kill(x):
    """قيمة ذهبت: لا يصل إليها اسم."""
    if isinstance(x, Unit):
        x.age += 1
        x.brood.age += 1
        x.tags.age += 1


def text(x):
    if isinstance(x, Unit):
        return (f"Unit {{ name: {x.name}, hp: {x.hp}, brood: [{', '.join(map(str, x.brood.items))}], mark: {'nil' if x.mark is None else x.mark}, "
                f"part: Part {{ n: {x.part_n}, tags: [{', '.join(x.tags.items)}] }} }}")
    return f"Node {{ n: {x.n}, kids: [{', '.join(map(text, x.kids.items))}] }}"


class Place:
    """ما يحمله اسم: موضعه، وأرقام الحاويات التي في طريقه حين سُمّي."""
    def __init__(self, holder, key, way): self.holder, self.key, self.way = holder, key, way

    def check(self):
        if any(box.age != age for box, age in self.way):
            raise Dead()
        return self

    def get(self):
        self.check()
        return self.holder.items[self.key] if isinstance(self.holder, Box) else self.holder[self.key] if isinstance(self.holder, list) else getattr(self.holder, self.key)

    def set(self, x):
        self.check()
        kill(self.get())
        if isinstance(self.holder, Box):
            self.holder.items[self.key] = x
        elif isinstance(self.holder, list):
            self.holder[self.key] = x
        else:
            setattr(self.holder, self.key, x)


class Program:
    def __init__(self, seed, careful=True, size=14):
        self.where, self.in_iferr = {}, 0      # أين يقع كل اسم، فلا يُعطى نداء واحد الشيء مرتين عن علم
        self.r, self.careful, self.made = random.Random(seed * 2 + careful), careful, 0
        self.body = self.block([], frozenset(), 0, size)

    # ------------------------------------------------------------- التوليد: names [(الاسم، نوعه، ما يُبطله)]، وlocked ما لا يُبطَل هنا

    def block(self, names, locked, depth, size, loop=False):
        names, out, r = list(names), [], self.r
        for _ in range(r.randint(2, size)):
            s = self.statement(names, locked, depth, loop)
            if s is None:
                continue
            s, kills = s
            out.append(s)
            if s[0] == "closure":
                locked = locked | self.needs(names, s[1])
            if self.careful:
                names[:] = [n for n in names if not (n[2] & kills)]
            if s[0] in ("skip", "stop"):
                break
        return out

    @staticmethod
    def needs(names, place):
        return frozenset().union(*(n[2] for n in names if n[0] == place[1])) if place[0] == "name" else frozenset()

    def unit_place(self, names, locked=frozenset()):
        """موضع Unit: (المكتوب، ما يُبطل اسماً يُؤخذ منه)."""
        r, known = self.r, [n for n in names if n[1] == "Unit"]
        if known and r.random() < 0.6:
            n = r.choice(known)
            return ("name", n[0]), n[2]
        kind = r.choice(["units", "units", "cells", "slots", "table"])
        if kind == "units":
            return ("units", r.choice([0, 1, 2, "i"])), frozenset({"units"})
        if kind == "cells":
            return ("cells", r.choice([0, 1, 2, "i"])), frozenset()
        return (kind, r.randint(0, 1)), frozenset({kind})            # الأول والثاني لا يُحذفان

    def fresh(self, kind):
        self.made += 1
        return f"{kind}_{self.made}"

    def statement(self, names, locked, depth, loop):
        r = self.r
        free = lambda *tokens: not self.careful or not (locked & set(tokens))       # noqa: E731
        kind = r.choice(["bind"] * 5 + ["ask"] * 2 + ["brood"] * 2 + ["item", "mark", "part", "hp", "hp", "name", "append", "renew", "replace", "set_mark", "print", "print"]
                        + ["structure"] * 3 + ["touch", "grow", "pair", "pair", "read_one", "down", "if", "loop", "over", "iferr", "closure", "leave", "tag"])
        p, needs = self.unit_place(names)
        if kind == "bind":
            same = [n for n in names if n[1] == "Unit" and not (n[2] & locked)]
            if same and r.random() < 0.2 and depth == 0:
                old = r.choice(same)
                names.remove(old)
                name = old[0]
            else:
                name = self.fresh("u")
            names.append((name, "Unit", needs))
            self.where[name] = self.where.get(p[1]) if p[0] == "name" else p
            return ("bind", name, p), frozenset()
        if kind == "ask":                       # قد لا يكون هناك
            where = r.choice(["slots", "table"])
            k = r.randint(0, 3 if where == "slots" else 5)
            name = self.fresh("u")
            leave = "skip" if loop else "return_if"
            names.append((name, "Unit", frozenset({where})))
            self.where[name] = (where, k)
            return ("ask", name, (where, k), leave), frozenset()
        if kind == "brood":
            name = self.fresh("b")
            names.append((name, "Brood", needs))
            return ("bind_field", name, p, "brood"), frozenset()
        if kind == "item":
            name = self.fresh("n")
            names.append((name, "Int", needs | {"brood"}))
            return ("bind_item", name, p, r.choice([0, "i"])), frozenset()
        if kind == "part":
            name = self.fresh("p")
            names.append((name, "Part", needs))
            return ("bind_field", name, p, "part"), frozenset()
        if kind == "mark":
            name = self.fresh("m")
            names.append((name, "Int", needs | {"mark"}))
            return ("bind_mark", name, p, "skip" if loop else "return_if"), frozenset()
        if kind == "hp":
            ints = [n for n in names if n[1] == "Int"]
            if ints and r.random() < 0.5:
                return ("add_int", r.choice(ints)[0], r.randint(1, 9)), frozenset()
            return ("hp", p, r.randint(1, 9)), frozenset()
        if kind == "name":
            return ("rename", p, r.randint(0, 9)), frozenset()
        if kind == "tag":
            parts = [n for n in names if n[1] == "Part"]
            return ("tag", r.choice(parts)[0], r.randint(0, 9)) if parts else ("hp", p, 1), frozenset()
        if kind == "append" and free("brood"):
            broods = [n for n in names if n[1] == "Brood"]
            if broods and r.random() < 0.6:
                return ("append_to", r.choice(broods)[0], r.randint(0, 9)), frozenset({"brood"})
            return ("append", p, r.randint(0, 9)), frozenset({"brood"})
        if kind == "renew" and free("brood"):
            return ("renew", p, r.randint(0, 9)), frozenset({"brood"})
        if kind == "replace" and free("brood", "mark"):
            if p[0] == "table" and not free("table"):
                return None             # m[k] = v قد تضيف مفتاحاً، فتُعدّ تغييراً للقاموس
            return ("replace", p, r.randint(30, 60)), frozenset({"brood", "mark"} | ({"table"} if p[0] == "table" else set()))
        if kind == "set_mark" and free("mark"):
            return ("set_mark", p, r.choice([None, 3, 4])), frozenset({"mark"})
        if kind == "print":
            n = r.choice(names) if names else None
            return ("print_name", n[0], n[1]) if n and r.random() < 0.7 else ("print", p), frozenset()
        if kind == "structure":
            where = r.choice(["units", "units", "slots", "table"])
            if free(where):
                how = {"units": ["push", "pull", "sort", "swap", "insert"], "slots": ["push", "pull"], "table": ["push", "pull"]}[where]
                return ("structure", where, r.choice(how), r.randint(0, 99)), frozenset({where})
        if kind == "touch" and free("brood", "mark"):
            return ("touch", p), frozenset({"brood", "mark"})
        if kind == "grow" and free("units", "slots", "table", "brood", "mark"):
            return ("grow",), frozenset({"units", "slots", "table", "brood", "mark"})
        if kind in ("pair", "read_one") and free("brood", "mark"):
            q, _n = self.unit_place(names)
            one, two = (self.where.get(x[1]) if x[0] == "name" else x for x in (p, q))
            if p == q or self.careful and one == two or one == two and p[0] != "name" != q[0]:
                return None
            return (kind, p, q), frozenset({"brood", "mark"})
        if kind == "down":
            return ("down", self.fresh("at"), [r.randint(0, 3), 0][:r.randint(1, 2)], r.randint(0, 9), r.random() < 0.3), frozenset()
        if depth > 2:
            return None
        if kind == "if":
            return self.nested(names, lambda: ("if", p, r.randint(0, 40), self.block(names, locked, depth + 1, 4, loop), self.block(names, locked, depth + 1, 3, loop)))
        if kind == "loop":                      # ما لأسماء خارجها لا يتغير فيها: الدورة التالية تعود إليها
            return self.nested(names, lambda: ("loop", self.fresh("i"), r.randint(1, 3), self.block(names, locked | self.all_needs(names), depth + 1, 5, True)))
        if kind == "over":
            mine = locked | self.all_needs(names) | {"brood", "mark", "units", "slots", "table"}
            body = [s for s in self.block([], mine, 3, 3, True) if s[0] in ("print", "leave", "down") and set(names_in(s)) <= {n[0] for n in names}] if self.careful else self.block(names, locked, depth + 1, 4, True)
            return ("over", self.fresh("x"), p, body), frozenset()
        if kind == "iferr" and not self.in_iferr:
            self.in_iferr += 1
            try:
                return self.nested(names, lambda: ("iferr", self.fresh("v"), r.randint(0, 9), self.block(names, locked, depth + 1, 3, loop)))
            finally:
                self.in_iferr -= 1
        if kind == "closure":
            return ("closure", p, r.randint(1, 9)), frozenset()
        if kind == "leave" and loop:
            return ("leave", p, r.randint(0, 30), r.choice(["skip", "stop"])), frozenset()
        return None

    @staticmethod
    def all_needs(names):
        return frozenset().union(*(n[2] for n in names)) if names else frozenset()

    def nested(self, names, build):
        """جملة فيها كتلة: ما أبطلته في أي طريق باطل بعدها."""
        s = build()
        return s, kills_of(s)

    # ------------------------------------------------------------- الكتابة بميم

    def write(self):
        out = []
        self.used = set(all_used(self.body))
        self.emit(self.body, 1, out)
        end = ["    print(w.units, w.table, w.slots, len(w.slots))", "    loop c in w.cells:", "        print(c)", "    print(w.root)"]
        return HEADER + "    i = 1\n" + "\n".join(out + end) + "\n"

    @staticmethod
    def place(p):
        kind, k = p
        return {"name": k, "units": f"w.units[{k}]", "cells": f"w.cells[{k}]", "slots": f"w.slots[hs[{k}]]", "table": f'w.table["k{k}"]'}[kind]

    def emit(self, stmts, level, out):
        pad = "    " * level
        put = lambda t, more=0: out.append(pad + "    " * more + t)         # noqa: E731
        for s in stmts:
            kind, at = s[0], self.place(s[1]) if len(s) > 1 and isinstance(s[1], tuple) else None
            if kind == "bind":
                put(f"{s[1]} = &{self.place(s[2])}")
            elif kind == "ask":
                put(f"{s[1]} = &{self.place(s[2])} ifnil:")
                put('print("none")', 1)
                put("skip" if s[3] == "skip" else "return", 1)
            elif kind == "bind_field":
                put(f"{s[1]} = &{self.place(s[2])}.{s[3]}")
            elif kind == "bind_item":
                put(f"{s[1]} = &{self.place(s[2])}.brood[{s[3] if s[3] == 0 else 'len(' + self.place(s[2]) + '.brood) - 1'}]")
            elif kind == "bind_mark":
                put(f"{s[1]} = &{self.place(s[2])}.mark ifnil:")
                put("skip" if s[3] == "skip" else "return", 1)
            elif kind == "hp":
                put(f"{at}.hp += {s[2]}")
            elif kind == "add_int":
                put(f"{s[1]} += {s[2]}")
            elif kind == "rename":
                put(f'{at}.name = {at}.name + "{s[2]}"')
            elif kind == "tag":
                put(f'append({s[1]}.tags, "t{s[2]}")')
                put(f"{s[1]}.n += 1")
            elif kind == "append_to":
                put(f"append({s[1]}, {s[2]})")
            elif kind == "append":
                put(f"append({at}.brood, {s[2]})")
            elif kind == "renew":
                put(f"{at}.brood = dynlist({s[2]})")
            elif kind == "replace":
                put(f"{at} = unit({s[2]})")
            elif kind == "set_mark":
                put(f"{at}.mark = {'nil' if s[2] is None else s[2]}")
            elif kind == "print":
                put(f"print({at}.name, {at}.hp, len({at}.brood))")
            elif kind == "print_name":
                put({"Unit": f"print({s[1]}.name, {s[1]}.hp, {s[1]}.brood)", "Part": f"print({s[1]}.n, {s[1]}.tags)"}.get(s[2], f"print({s[1]})"))
            elif kind == "structure":
                where, how, n = s[1:]
                if where == "units":
                    put({"push": f"append(w.units, unit({n}))", "pull": "if len(w.units) > 4:", "sort": "sort_by(w.units, lower)", "swap": "swap(w.units, 0, 2)",
                         "insert": f"insert(w.units, 1, unit({n}))"}[how])
                    if how == "pull":
                        put(f"_ = remove(w.units, {n % 3})", 1)
                elif where == "slots":
                    if how == "push":
                        put(f"append(hs, append(w.slots, unit({n})))")
                    else:
                        put(f"if contains(w.slots, hs[{2 + n % 2}]):")
                        put(f"remove(w.slots, hs[{2 + n % 2}])", 1)
                elif how == "push":
                    put(f'w.table["k{n}"] = unit({n})' if n > 1 else 'w.table["k9"] = unit(9)')
                else:
                    put(f'if contains(w.table, "k{2 + n % 4}"):')
                    put(f'_ = remove(w.table, "k{2 + n % 4}")', 1)
            elif kind == "touch":
                put(f"touch(&{at})")
            elif kind == "grow":
                put("grow(&w)")
            elif kind == "pair":
                put(f"pair(&{at}, &{self.place(s[2])})")
            elif kind == "read_one":
                put(f"read_one(&{at}, {self.place(s[2])})")
            elif kind == "down":
                put(f"{s[1]} = &w.root")
                put(f"loop k in {s[2]}:" if s[2] else "loop k in [0]:")
                put("if k >= len(" + s[1] + ".kids):", 1)
                put("stop", 2)
                put(f"{s[1]} = &{s[1]}.kids[k]", 1)
                put(f"{s[1]}.n += 1", 1)
                put(f"append({s[1]}.kids, Node({s[3]}))")
                if s[4]:
                    put(f"{s[1]}.n += 1")
            elif kind == "if":
                put(f"if {at}.hp > {s[2]}:")
                self.emit(s[3] or [("nothing",)], level + 1, out)
                put("else:")
                self.emit(s[4] or [("nothing",)], level + 1, out)
            elif kind == "loop":
                put(f"loop {s[1]} in range({s[2]}):")
                put(f"print({s[1]})", 1)
                self.emit(s[3], level + 1, out)
            elif kind == "over":
                put(f"loop {s[1]} in {self.place(s[2])}.brood:")
                put(f"print({s[1]})", 1)
                self.emit(s[3], level + 1, out)
            elif kind == "iferr":
                put(f"{s[1]} = may({s[2]}) iferr:")
                self.emit(s[3], level + 1, out)
                if not (s[3] and s[3][-1][0] in ("skip", "stop")):
                    put(f"{s[1]} = -1", 1)
                put(f"print({s[1]})")
            elif kind == "closure":
                put(f"closure {at}.hp += {s[2]}")
            elif kind == "leave":
                put(f"if {at}.hp % 31 > {s[2]}:")
                put(s[3], 1)
            elif kind == "nothing":
                put('print("-")')
            if kind in ("bind", "ask", "bind_field", "bind_item", "bind_mark") and s[1] not in self.used:       # اسم لا يُقرأ خطأ
                put({"bind_field": f"_ = len({s[1]})" if s[3:] == ("brood",) else f"{s[1]}.n += 0", "bind_item": f"{s[1]} += 0", "bind_mark": f"{s[1]} += 0"}.get(
                    kind, f"{s[1]}.hp += 0"))

    # ------------------------------------------------------------- المرجع

    def expected(self):
        """(الناتج، رمز الخروج)."""
        self.out, self.names = [], {}
        made = lambda ns: [Unit(n) for n in ns]         # noqa: E731
        self.units, self.cells = Box(made(range(4))), made([90, 91, 92])
        self.table = Box({f"k{i}": Unit(i + 10) for i in range(4)})
        self.slots, self.hs = Box(dict(enumerate(made(range(20, 24))))), list(range(4))
        self.root = Node(0)
        for i in range(4):
            self.root.kids.items.append(Node(i))
            self.root.kids.items[i].kids.items.append(Node(i + 10))
        try:
            self.run(self.body, self.ending)
        except Leave:
            return "".join(x + "\n" for x in self.out), 0
        except Stop3:
            return "".join(x + "\n" for x in self.out), 3
        return "".join(x + "\n" for x in self.out), 0

    def ending(self):
        """ما يطبعه آخر main، قبل ما أُجِّل فيها بـ closure."""
        table = ", ".join(f"{k}: {text(u)}" for k, u in self.table.items.items())
        self.out.append(f"[{', '.join(map(text, self.units.items))}] {{{table}}} [{', '.join(map(text, self.slots.items.values()))}] {len(self.slots.items)}")
        self.out += [text(c) for c in self.cells] + [text(self.root)]

    def at(self, p):
        """الموضع الآن، بأرقام ما في طريقه."""
        kind, k = p
        if kind == "name":
            return self.names[k].check()
        k = 1 if k == "i" else k
        if kind == "cells":
            return Place(self.cells, k, [])
        box = getattr(self, kind)
        key = self.hs[k] if kind == "slots" else f"k{k}" if kind == "table" else k
        if kind != "units" and key not in box.items:
            raise KeyError(key)
        return Place(box, key, [(box, box.age)])

    def run(self, stmts, then=None):
        """None، أو "skip" أو "stop"."""
        later, left = [], None
        for s in stmts:
            if s[0] == "closure":
                later.append(s)
                continue
            left = self.step(s)
            if left:
                break
        if then is not None:
            then()
        for s in reversed(later):
            self.at(s[1]).get().hp += s[2]
        return left

    def step(self, s):
        kind, out = s[0], self.out.append
        if kind == "bind":
            self.names[s[1]] = self.at(s[2])
        elif kind == "ask":
            try:
                self.names[s[1]] = self.at(s[2])
            except (KeyError, IndexError):
                out("none")
                if s[3] == "skip":
                    return "skip"
                raise Leave() from None
        elif kind == "bind_field":
            at = self.at(s[2])
            self.names[s[1]] = Place(at.get(), s[3] if s[3] != "part" else "part_n", at.way)
        elif kind == "bind_item":
            at = self.at(s[2])
            brood = at.get().brood
            k = 0 if s[3] == 0 else len(brood.items) - 1
            self.names[s[1]] = Place(brood, k, at.way + [(brood, brood.age)])
        elif kind == "bind_mark":
            at = self.at(s[2])
            u = at.get()
            if u.mark is None:
                if s[3] == "skip":
                    return "skip"
                raise Leave()
            self.names[s[1]] = Place(u, "mark", at.way + [(u, u.age)])
        elif kind == "hp":
            self.at(s[1]).get().hp += s[2]
        elif kind == "add_int":
            at = self.names[s[1]].check()
            if isinstance(at.holder, Box):
                at.holder.items[at.key] += s[2]
            else:
                at.holder.mark += s[2]
        elif kind == "rename":
            self.at(s[1]).get().name += str(s[2])
        elif kind == "tag":
            u = self.names[s[1]].check().holder
            u.tags.items.append(f"t{s[2]}")
            u.tags.age += 1
            u.part_n += 1
        elif kind in ("append_to", "append"):
            box = self.names[s[1]].get() if kind == "append_to" else self.at(s[1]).get().brood
            box.items.append(s[2])
            box.age += 1
        elif kind == "renew":
            u = self.at(s[1]).get()
            u.brood.age += 1
            u.brood = Box([s[2]])
        elif kind == "replace":
            # الموضع نفسه يأخذ غيره: اسم يشير إليه يرى الجديد
            old, new = self.at(s[1]).get(), Unit(s[2])
            kill(old)
            age = old.age
            old.__dict__.update(new.__dict__)
            old.age = age
        elif kind == "set_mark":
            u = self.at(s[1]).get()
            u.mark = s[2]
            u.age += 1
        elif kind == "print":
            u = self.at(s[1]).get()
            out(f"{u.name} {u.hp} {len(u.brood.items)}")
        elif kind == "print_name":
            at = self.names[s[1]].check()
            if s[2] == "Unit":
                u = at.get()
                out(f"{u.name} {u.hp} [{', '.join(map(str, u.brood.items))}]")
            elif s[2] == "Part":
                out(f"{at.holder.part_n} [{', '.join(at.holder.tags.items)}]")
            else:
                x = at.get()
                out(f"[{', '.join(map(str, x.items))}]" if isinstance(x, Box) else str(x))
        elif kind == "structure":
            self.structure(*s[1:])
        elif kind == "touch":
            self.touch(self.at(s[1]).get())
        elif kind == "grow":
            self.units.items.append(Unit(len(self.units.items)))
            self.table.items[f"g{len(self.table.items)}"] = Unit(7)
            self.slots.items[max(self.slots.items, default=-1) + 1000] = Unit(8)
            for box in (self.units, self.table, self.slots):
                box.age += 1
        elif kind in ("pair", "read_one"):
            a, b = self.at(s[1]).get(), self.at(s[2]).get()
            if a is b:
                raise Stop3()
            if kind == "pair":
                b.hp += sum(a.brood.items)
                b.brood.items.append(a.hp)
                b.brood.age += 1
                a.name += "+"
            else:
                a.brood.age += 1
                a.brood = Box([b.hp])
                a.hp += len(b.brood.items)
        elif kind == "down":
            at = self.root
            for k in s[2] or [0]:
                if k >= len(at.kids.items):
                    break
                at = at.kids.items[k]
                at.n += 1
            at.kids.items.append(Node(s[3]))
            at.n += bool(s[4])
        elif kind == "if":
            return self.run(s[3] or [("nothing",)]) if self.at(s[1]).get().hp > s[2] else self.run(s[4] or [("nothing",)])
        elif kind == "loop":
            for i in range(s[2]):
                out(str(i))
                if self.run(s[3]) == "stop":
                    break
        elif kind == "over":
            brood = self.at(s[2]).get().brood
            age = brood.age
            for x in list(brood.items):
                if brood.age != age:
                    raise Dead()
                out(str(x))
                if self.run(s[3]) == "stop":
                    break
        elif kind == "iferr":
            if s[2] % 2:
                left = self.run(s[3])
                if left:
                    return left
            out(str(-1 if s[2] % 2 else s[2]))
        elif kind == "leave":
            return s[3] if self.at(s[1]).get().hp % 31 > s[2] else None
        elif kind == "nothing":
            out("-")
        return None

    def touch(self, u):
        u.brood.age += 1
        u.brood = Box(u.brood.items + [u.hp])
        u.hp += 1

    def structure(self, where, how, n):
        box = getattr(self, where)
        before = box.age
        box.age += 1
        if where == "units":
            if how == "push":
                box.items.append(Unit(n))
            elif how == "insert":
                box.items.insert(1, Unit(n))
            elif how == "sort":
                box.items.sort(key=lambda u: u.hp)
            elif how == "swap":
                box.items[0], box.items[2] = box.items[2], box.items[0]
            elif len(box.items) > 4:
                kill(box.items.pop(n % 3))
            else:
                box.age = before
        elif where == "slots":
            if how == "push":
                key = max([*box.items, *self.hs]) + 1
                box.items[key] = Unit(n)
                self.hs.append(key)
            elif self.hs[2 + n % 2] in box.items:
                kill(box.items.pop(self.hs[2 + n % 2]))
            else:
                box.age = before
        elif how == "push":
            key = f"k{n}" if n > 1 else "k9"
            if key in box.items:
                kill(box.items[key])
            box.items[key] = Unit(n if n > 1 else 9)
        elif f"k{2 + n % 4}" in box.items:
            kill(box.items.pop(f"k{2 + n % 4}"))
        else:
            box.age = before

    # ------------------------------------------------------------- نسخ مفسَدة

    def broken(self, r, count):
        """نسخ فيها تغيير للأصل بين تسمية المكان واستعمال الاسم بعدها في الكتلة نفسها: [(ما أُضيف، النص)]."""
        found = []
        for stmts, k, change in self.spots(self.body, {}):
            found.append((stmts, k, change))
        out = []
        for stmts, k, change in r.sample(found, min(count, len(found))):
            stmts.insert(k, change)
            out.append((change, self.write()))
            del stmts[k]
        return out

    def spots(self, stmts, origins):
        """كل موضع يستعمل فيه سطر اسماً سُمّي في الكتلة نفسها، وما يغيّر أصله."""
        origins = dict(origins)
        here = {}
        for k, s in enumerate(stmts):
            for name in names_in(s):
                for change in here.get(name, ()):
                    yield stmts, k, change
            if s[0] in ("bind", "ask", "bind_field", "bind_item", "bind_mark"):
                p = s[2]
                mine = list(here.get(p[1], ())) if p[0] == "name" else {
                    "units": [("structure", "units", how, 5) for how in ("push", "pull", "sort", "swap", "insert")] + [("grow",)],
                    "slots": [("structure", "slots", "push", 5), ("structure", "slots", "pull", 2), ("grow",)],
                    "table": [("structure", "table", "push", 55), ("structure", "table", "pull", 2), ("grow",)]}.get(p[0], [])
                if s[0] == "bind_item":
                    mine += [("append", p, 1), ("renew", p, 1), ("replace", p, 1), ("touch", p)]
                if s[0] == "bind_mark":
                    mine += [("set_mark", p, None), ("replace", p, 1), ("touch", p)]
                here[s[1]] = mine
            for part in s:
                if isinstance(part, list) and part and isinstance(part[0], tuple):
                    yield from self.spots(part, {})


def names_in(s):
    """الأسماء التي تستعملها جملة (لا ما تسمّيه)."""
    for k, part in enumerate(s):
        if isinstance(part, tuple) and len(part) == 2 and part[0] == "name":
            yield part[1]
    if s[0] in ("add_int", "tag", "append_to", "print_name"):
        yield s[1]


def all_used(stmts):
    for s in stmts:
        yield from names_in(s)
        for part in s:
            if isinstance(part, list) and part and isinstance(part[0], tuple):
                yield from all_used(part)


def kills_of(s):
    """ما قد تُبطله جملة بكتلها."""
    if s[0] in ("append", "append_to", "renew"):
        return frozenset({"brood"})
    if s[0] == "replace" and s[1][0] == "table":
        return frozenset({"brood", "mark", "table"})
    if s[0] in ("replace", "touch", "pair", "read_one"):
        return frozenset({"brood", "mark"})
    if s[0] == "set_mark":
        return frozenset({"mark"})
    if s[0] == "structure":
        return frozenset({s[1]})
    if s[0] == "grow":
        return frozenset({"units", "slots", "table", "brood", "mark"})
    return frozenset().union(*(kills_of(x) for part in s if isinstance(part, list) for x in part if isinstance(x, tuple)))


if __name__ == "__main__":
    program = Program(int(sys.argv[1]), "--wild" not in sys.argv)
    print(program.write())
    try:
        print(program.expected())
    except Dead:
        print("Dead")
