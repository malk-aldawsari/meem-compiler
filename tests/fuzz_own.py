# my_compiler/tests/fuzz_own.py
"""
مولّد «وسيط من الحاوية نفسها» (0.25.1): append(q, q[i]) وinsert وremove وswap وreserve وm[k] = m[j] وما مثلها، لكل نوع عنصر وفي كل مكان تسكنه
الحاوية (متغير، وحقل، وعنصر في قائمة أخرى، ومعامل &). حتى 0.25.0 كانت append تقرأ عنصراً من أعداد فقط (هيكل، ومصفوفة، وصف، وعضو تعداد) من مخزن
حرّره نموّ القائمة. ولم تره البذور: عناصر قوائمها أعداد مفردة، أو فيها نص أو قائمة فتُنسخ قبل النمو. فأكثر الأنواع هنا من أعداد فقط.

  program(seed)     (النص، الناتج المنتظر) ببرنامج عشوائي
  every()           كل تركيبة مرة: [(اسمها، النص، الناتج)]

    python -m my_compiler.tests.fuzz_own 7
"""
import random
import sys

HEAD = '''import collections

struct P:
    a i64
    b i64
    c i64

struct Big:
    p P
    q array[i64, 4]
    t (i64, i64)

struct Small:
    a i64
    on bool

struct Named:
    name str
    n i64

struct Owner:
    name str
    q dynlist[i64]

enum E:
    one
    two(a, b i64)

func arr(n i64) array[i64, 4]:
    x array[i64, 4]
    x[0] = n
    x[3] = n + 3
    return x

func wide(n i64) array[i64, 70]:
    x array[i64, 70]
    x[0] = n
    x[69] = n + 1
    return x

func small_bytes(n i64) array[u8, 5]:
    x array[u8, 5]
    x[0] = u8(n % 200)
    x[4] = 7
    return x

func at_place[T](q &dynlist[T], i i64):
    append(q, q[i])

func put[T](q &dynlist[T], x take T):
    append(q, x)
'''


def struct(_name, **fields):
    return f"{_name} {{ " + ", ".join(f"{k}: {v}" for k, v in fields.items()) + " }"


def listed(items):
    return "[" + ", ".join(map(str, items)) + "]"


def point(n):
    return struct("P", a=n, b=n + 1, c=n + 2)


# النوع: (كما يُكتب، صنع قيمة من عدد بميم، طباعتها، أفيه dynlist فيُنسخ بـ copy؟)
KINDS = {
    "struct": ("P", "P({n}, {n} + 1, {n} + 2)", point, False),
    "array": ("array[i64, 4]", "arr({n})", lambda n: listed([n, 0, 0, n + 3]), False),
    "tuple": ("(i64, i64)", "({n}, {n} + 1)", lambda n: f"({n}, {n + 1})", False),
    "nested": ("Big", "Big(P({n}, {n} + 1, {n} + 2), arr({n}), ({n}, 5))", lambda n: struct("Big", p=point(n), q=listed([n, 0, 0, n + 3]), t=f"({n}, 5)"), False),
    "small": ("Small", "Small({n}, {n} % 2 == 0)", lambda n: struct("Small", a=n, on="true" if n % 2 == 0 else "false"), False),
    "enum": ("E", "E.two({n}, {n} + 1)", lambda n: f"two(a: {n}, b: {n + 1})", False),
    "wide": ("array[i64, 70]", "wide({n})", lambda n: listed([n] + [0] * 68 + [n + 1]), False),
    "bytes": ("array[u8, 5]", "small_bytes({n})", lambda n: listed([n % 200, 0, 0, 0, 7]), False),
    "number": ("i64", "{n}", str, False),
    "byte": ("u8", "u8({n} % 200)", lambda n: str(n % 200), False),
    "fraction": ("f64", "f64({n}) + 0.5", lambda n: f"{n}.5", False),
    "text": ("str", '"s" + str({n})', lambda n: f"s{n}", False),
    "named": ("Named", 'Named("s" + str({n}), {n})', lambda n: struct("Named", name=f"s{n}", n=n), False),
    "fixed": ("list[i64]", "[{n}, 9]", lambda n: listed([n, 9]), False),
    "owner": ("Owner", 'Owner("s" + str({n}), dynlist({n}, 7))', lambda n: struct("Owner", name=f"s{n}", q=listed([n, 7])), True),
    "list": ("dynlist[i64]", "dynlist({n}, 9)", lambda n: listed([n, 9]), True),
}
NOT_COMPARED = ("array", "nested", "wide", "bytes", "fixed", "list", "owner")            # لا == لها
NUMBERS_ONLY = ("struct", "array", "tuple", "nested", "small", "enum", "wide", "bytes")
PLACES = {"variable": "q", "field": "w.q", "item": "ws[1].q", "parameter": "q"}
LIST_OPS = ("append", "append_last", "append_name", "append_removed", "append_part", "append_twice", "generic", "take", "insert_front", "insert_middle", "insert_end", "insert_removed",
            "set", "set_removed", "swap", "reserve", "compare", "compare_removed", "pair_removed", "closure")
MAP_OPS = ("map_set", "map_over", "map_removed", "map_compare", "map_pair_removed")
LIBRARY_OPS = ("push", "push_back", "slots")


class Work:
    """جسم واحد على حاوية واحدة: أسطره، وما يفعله في المرجع. العنصر في المرجع هو العدد الذي صُنع منه."""
    def __init__(self, kind, place, ops, rounds, start=2, library=None):
        self.type, self.make, self.show, self.owns = KINDS[kind]
        self.kind, self.place, self.ops, self.rounds, self.library = kind, place, ops, rounds, library
        self.maps = ops[0] in MAP_OPS
        self.q = PLACES[place]
        self.start = start

    def new(self, n):
        return self.make.format(n=n if isinstance(n, int) else f"({n})")

    def item(self, at):
        return f"copy({self.q}[{at}])" if self.owns else f"{self.q}[{at}]"

    def lines(self):
        q, size = self.q, f"len({self.q})"
        out = [f"{q}[{k}] = {self.new(k + 1)}" if self.maps else f"append({q}, {self.new(k + 1)})" for k in range(self.start)]
        out.append(f"loop i in range({self.rounds}):")
        put = lambda text, more=1: out.append("    " * more + text)       # noqa: E731
        for op in self.ops:
            at, last = f"i % {size}", f"{size} - 1"
            if op == "append":
                put(f"append({q}, {self.item(at)})")
            elif op == "append_last":
                put(f"append({q}, {self.item(last)})")
            elif op == "append_name":
                put(f"x = {self.item(at)}")
                put(f"append({q}, x)")
            elif op == "append_removed":
                put(f"append({q}, remove({q}, 0))")
                put(f"append({q}, {self.item('0')})")
            elif op == "append_part" and self.kind == "nested":         # أجزاء العنصر في هيكل جديد
                put(f"append({q}, Big({q}[{at}].p, {q}[0].q, {q}[{last}].t))")
            elif op == "append_part":
                put(f"append({q}, {self.item(at)})")
            elif op == "append_twice":
                put(f"append({q}, {self.item(last)})")
                put(f"append({q}, {self.item('0')})")
            elif op == "generic" and not self.owns:
                put(f"at_place(&{q}, {at})")
            elif op in ("take", "generic"):
                put(f"y = {self.item(at)}")
                put(f"put(&{q}, y)")
            elif op == "insert_front":
                put(f"insert({q}, 0, {self.item(last)})")
            elif op == "insert_middle":
                put(f"insert({q}, {at}, {self.item(at)})")
            elif op == "insert_end":
                put(f"insert({q}, {size}, {self.item(at)})")
            elif op == "insert_removed":
                put(f"insert({q}, 1, remove({q}, 0))")
                put(f"insert({q}, 0, {self.item('1')})")
            elif op == "set":
                put(f"append({q}, {self.new('i + 50')})")
                put(f"{q}[{at}] = {self.item(last)}")
            elif op == "set_removed":
                put(f"append({q}, {self.item('0')})")
                put(f"{q}[0] = remove({q}, 1)")
            elif op == "swap":
                put(f"append({q}, {self.new('i + 50')})")
                put(f"swap({q}, {at}, {last})")
            elif op == "reserve":
                put(f"reserve({q}, {size} * 2)")
                put(f"append({q}, {self.item(at)})")
            elif op in ("compare", "compare_removed") and self.kind in NOT_COMPARED:
                put(f"append({q}, {self.item(at)})")
            elif op == "compare":
                put(f"append({q}, {self.item(at)})")
                put(f"print({q}[0] == {q}[{last}])")
            elif op == "compare_removed":
                put(f"append({q}, {self.item('0')})")
                put(f"print({q}[0] == remove({q}, 0), {q}[0] != remove({q}, 0))")
                put(f"append({q}, {self.new('i + 70')})")
            elif op == "pair_removed" and self.owns:
                put(f"append({q}, {self.item(at)})")
            elif op == "pair_removed":
                put(f"append({q}, {self.item('0')})")
                put(f"print(({q}[0], remove({q}, 0)))")
            elif op == "closure":
                put(f"closure append({q}, {self.item('0')})")
            elif op == "map_set":
                put(f"{q}[i + 10] = {self.item('i % 2')}")
            elif op == "map_over":
                put(f"{q}[i + 10] = {self.new('i + 50')}")
                put(f"{q}[0] = {self.item('i + 10')}")
                put(f"{q}[i + 1000] = {self.item('0')}")
            elif op == "map_removed":
                put(f"{q}[i + 10] = {self.item('0')}")
                put(f"{q}[i + 2000] = remove({q}, i + 10)")
            elif op == "map_pair_removed" and not self.owns:
                put(f"{q}[i + 10] = {self.new('i + 50')}")
                put(f"print(({q}[i + 10], remove({q}, i + 10)))")
            elif op == "map_compare" and self.kind not in NOT_COMPARED:
                put(f"{q}[i + 10] = {self.item('0')}")
                put(f"print({q}[i + 10] == remove({q}, i + 10), len({q}))")
            elif op in ("map_pair_removed", "map_compare"):
                put(f"{q}[i + 10] = {self.item('0')}")
        if self.maps:
            return out + [f"print({size}, {q}[0], {q}[1])", f"loop k, v in {q}:", "    if k % 7 == 0:", "        print(k, v)"]
        return out + [f"print({size}, {q}[0], {q}[1], {q}[{size} / 2], {q}[{size} - 1])", f"loop each in {q}:", "    print(each)"]

    def run(self, out):
        """ما يطبعه."""
        show, yes = self.show, lambda b: "true" if b else "false"           # noqa: E731
        if self.maps:
            m = {k: k + 1 for k in range(self.start)}
            for i in range(self.rounds):
                for op in self.ops:
                    if op == "map_set":
                        m[i + 10] = m[i % 2]
                    elif op == "map_over":
                        m[i + 10] = i + 50
                        m[0] = m[i + 10]
                        m[i + 1000] = m[0]
                    elif op == "map_removed":
                        m[i + 10] = m[0]
                        m[i + 2000] = m.pop(i + 10)
                    elif op == "map_pair_removed" and not self.owns:
                        x = show(i + 50)
                        m.pop(i + 10, None)
                        out.append(f"({x}, {x})")
                    elif op == "map_compare" and self.kind not in NOT_COMPARED:
                        m.pop(i + 10, None)
                        out.append(f"true {len(m)}")
                    else:
                        m[i + 10] = m[0]
            self.size = len(m)
            out.append(f"{len(m)} {show(m[0])} {show(m[1])}")
            out += [f"{k} {show(v)}" for k, v in m.items() if k % 7 == 0]
            return
        q = [k + 1 for k in range(self.start)]
        for i in range(self.rounds):
            later = []
            for op in self.ops:
                at = i % len(q)
                if op == "append_last":
                    q.append(q[-1])
                elif op == "append_removed":
                    q.append(q.pop(0))
                    q.append(q[0])
                elif op == "append_part" and self.kind == "nested":
                    q.append((q[at], q[0], q[-1]))
                elif op == "append_twice":
                    q.append(q[-1])
                    q.append(q[0])
                elif op == "insert_front":
                    q.insert(0, q[-1])
                elif op == "insert_middle":
                    q.insert(at, q[at])
                elif op == "insert_end":
                    q.append(q[at])
                elif op == "insert_removed":
                    x = q.pop(0)
                    q.insert(1, x)
                    q.insert(0, q[1])
                elif op == "set":
                    q.append(i + 50)
                    q[i % len(q)] = q[-1]
                elif op == "set_removed":
                    q.append(q[0])
                    q[0] = q.pop(1)
                elif op == "swap":
                    q.append(i + 50)
                    at = i % len(q)
                    q[at], q[-1] = q[-1], q[at]
                elif op == "compare" and self.kind not in NOT_COMPARED:
                    q.append(q[at])
                    out.append(yes(self.show_item(q[0]) == self.show_item(q[-1])))
                elif op == "compare_removed" and self.kind not in NOT_COMPARED:
                    q.append(q[0])
                    q.pop(0)
                    q.pop(0)
                    out.append("true false")
                    q.append(i + 70)
                elif op == "pair_removed" and not self.owns:
                    q.append(q[0])
                    x = self.show_item(q.pop(0))
                    out.append(f"({x}, {x})")
                elif op == "closure":
                    later.append(0)
                else:
                    q.append(q[at])
            for _ in later:
                q.append(q[0])
        s, self.size = self.show_item, len(q)
        out.append(f"{len(q)} {s(q[0])} {s(q[1])} {s(q[len(q) // 2])} {s(q[-1])}")
        out += [s(x) for x in q]

    def show_item(self, n):
        """العنصر عدد، أو ثلاثة أعداد صُنع من أجزاء ما صُنع منها."""
        if not isinstance(n, tuple):
            return self.show(n)
        p, q, t = n
        first = lambda x, k: first(x[k], k) if isinstance(x, tuple) else x          # noqa: E731
        p, q, t = first(p, 0), first(q, 1), first(t, 2)
        return struct("Big", p=point(p), q=listed([q, 0, 0, q + 3]), t=f"({t}, 5)")

    def text(self):
        """البرنامج كله."""
        if self.library:
            return self.library_text()
        container = f"dynmap[i64, {self.type}]" if self.maps else f"dynlist[{self.type}]"
        empty, body = f"{container}()", self.lines()
        pad = lambda lines: "".join("    " + line + "\n" for line in lines)         # noqa: E731
        holder = f"\nstruct W:\n    n i64\n    q {container}\n"
        if self.place == "variable":
            return HEAD + "\nfunc main():\n" + pad([f"q = {empty}"] + body)
        if self.place == "field":
            return HEAD + holder + "\nfunc main():\n" + pad([f"w = W(1, {empty})"] + body + ["print(w.n)"])
        if self.place == "item":
            return HEAD + holder + "\nfunc main():\n" + pad([f"ws = dynlist(W(1, {empty}), W(2, {empty}))"] + body + ["print(ws[1].n)"])
        return HEAD + f"\nfunc work(q &{container}):\n" + pad(body) + "\nfunc main():\n" + pad([f"q = {empty}", "work(&q)", "print(len(q))"])

    def library_text(self):
        x = "copy(x)" if self.owns else "x"
        if self.library == "slots":             # append على Slots، والوسيط منها بمقبضه
            body = [f"q = collections.Slots[{self.type}]()", f"h = append(q, {self.new(1)})", f"loop i in range({self.rounds}):", f"    h = append(q, {self.item('h')})",
                    "loop each in q:", "    print(each)"]
            return HEAD + "\nfunc main():\n" + "".join("    " + line + "\n" for line in body)
        made = {"push": f"collections.stack_of([{self.new(1)}])", "push_back": f"collections.queue_of([{self.new(1)}])"}[self.library]
        own = self.item("i % len(q.items)").replace("q[", "q.items[")
        body = [f"q = {made}", f"loop i in range({self.rounds}):", f"    x = {own}", f"    collections.{self.library}(&q, {x})", f"    append(q.items, {own})",
                "    remove(q.items, len(q.items) - 1)", "loop each in q.items:", "    print(each)"]
        return HEAD + "\nfunc main():\n" + "".join("    " + line + "\n" for line in body)

    def expected(self):
        out = []
        if self.library:
            return (self.show(1) + "\n") * (self.rounds + 1)
        self.run(out)
        out += {"field": ["1"], "item": ["2"], "variable": [], "parameter": [str(self.size)]}[self.place]
        return "\n".join(out) + "\n"


class Together:
    """عدة أعمال في برنامج واحد، قبل كل منها اسمه: ترجمة واحدة بدل عشرين."""
    def __init__(self, works):
        self.works = works

    def text(self):
        out, calls = HEAD, ""
        for k, (name, work) in enumerate(self.works):
            one = work.text()[len(HEAD):]
            for word in ("main", "work"):
                one = one.replace(f"func {word}(", f"func {word}{k}(")
            one = one.replace("    work(&q)", f"    work{k}(&q)").replace("struct W:", f"struct W{k}:").replace("W(1,", f"W{k}(1,").replace("W(2,", f"W{k}(2,")
            out += one
            calls += f'    print("{name}")\n    main{k}()\n'
        return out + "\nfunc main():\n" + calls

    def expected(self):
        return "".join(f"{name}\n{work.expected()}" for name, work in self.works)


def every():
    """كل نوع بكل عملية في كل مكان: برنامج لكل نوع ومكان، وفيه العمليات كلها."""
    for kind in KINDS:
        for place in PLACES:
            yield f"{kind} {place}", Together([(f"{op} {kind} {place}", Work(kind, place, [op], 20)) for op in LIST_OPS + MAP_OPS])
        yield f"{kind} library", Together([(f"{op} {kind}", Work(kind, "variable", [op], 20, library=op)) for op in LIBRARY_OPS
                                           if (kind, op) != ("tuple", "slots")])          # Slots[(i64, i64)]() لا تُكتب في تعبير


def program(seed):
    r = random.Random(seed)
    kind = r.choice(NUMBERS_ONLY) if r.random() < 0.8 else r.choice(list(KINDS))
    ops = [r.choice(LIST_OPS) for _ in range(r.randint(1, 4))] if r.random() < 0.75 else [r.choice(MAP_OPS) for _ in range(r.randint(1, 3))]
    return Work(kind, r.choice(list(PLACES)), ops, r.randint(3, 40), r.randint(2, 6))


if __name__ == "__main__":
    work = program(int(sys.argv[1]))
    print(work.text())
    print(work.expected())
