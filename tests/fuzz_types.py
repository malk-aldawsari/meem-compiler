# my_compiler/tests/fuzz_types.py
"""
مولّد بذور للأنواع المتداخلة (0.25.0): هياكل وتعدادات بحمولة وصفوف واختياريات ومصفوفات وقوائم وقواميس وأنواع معمَّمة، بعضها في بعض، وبترتيب
تعريف عشوائي. كان ‎--check‎ يقول «لا أخطاء» لتعداد حمولته هيكل داخل صف ثم يسقط البناء، ولم تكن البذور الأخرى تولّد هذا.

program(seed) يرجع (النص، الناتج المنتظر): كل برنامج يُقبل ويعمل. وbroken(seed) نسخ فيها نوع يسكن نفسه: كل واحدة تُرفض في الفحص.
"""
import random

SCALARS = ("i64", "u8", "f64", "bool", "char", "str", "i32")
GENERICS = '''struct Pair[A, B]:
    first A
    second B

enum Maybe[T]:
    nothing
    just(value T)

'''


class Types:
    def __init__(self, seed):
        self.r = r = random.Random(seed)
        self.named = []                     # [(الاسم، "struct" أو "enum"، محتواه)]: النوع يسكن بالقيمة ما رتبته أدنى وحده
        self.count = 0
        for rank in range(r.randint(3, 7)):
            name = f"{r.choice(['Node', 'Box', 'Shape', 'Item'])}{rank}"
            if r.random() < 0.55:
                body = [(f"f{i}", self.type(rank, 0)) for i in range(r.randint(1, 4))]
                self.named.append((name, "struct", body))
            else:
                body = [(f"m{i}", [(f"p{k}", self.type(rank, 0)) for k in range(r.choice([0, 1, 1, 2, 3]))]) for i in range(r.randint(1, 4))]
                self.named.append((name, "enum", body))

    # ------------------------------------------------------------- أنواع

    def type(self, rank, depth, optional=True):
        """نوع يسكنه ما رتبته أدنى من rank؛ ومن وراء قائمة أو قاموس أي نوع معرَّف قبله أو هو نفسه."""
        r = self.r
        c = r.random()
        if depth > 2 or c < 0.3:
            return (r.choice(SCALARS),)
        if c < 0.52 and rank:
            return ("named", r.randrange(rank))
        if c < 0.62:
            return ("tuple", *[self.type(rank, depth + 1) for _ in range(r.randint(2, 3))])
        if c < 0.7 and optional:
            inner = self.type(rank, depth + 1, False)
            return inner if inner[0] == "array" else ("opt", inner)
        if c < 0.77:
            return ("array", self.type(rank, depth + 1, False), r.randint(1, 3))
        if c < 0.87:
            return ("list", self.type(rank + 1 if r.random() < 0.3 and depth < 2 and rank < len(self.named) else rank, depth + 1))
        if c < 0.94:
            return ("map", r.choice(("str", "i64", "char", "pair")), self.type(rank, depth + 1))
        return ("Pair", self.type(rank, depth + 1), self.type(rank, depth + 1)) if r.random() < 0.5 else ("Maybe", self.type(rank, depth + 1))

    def text(self, t):
        kind = t[0]
        if kind == "named":
            return self.named[t[1]][0]
        if kind == "tuple":
            return "(" + ", ".join(map(self.text, t[1:])) + ")"
        if kind == "opt":
            return self.text(t[1]) + "?"
        if kind == "array":
            return f"array[{self.text(t[1])}, {t[2]}]"
        if kind == "list":
            return f"dynlist[{self.text(t[1])}]"
        if kind == "map":
            return f"dynmap[{'(i64, str)' if t[1] == 'pair' else t[1]}, {self.text(t[2])}]"
        if kind in ("Pair", "Maybe"):
            return f"{kind}[" + ", ".join(map(self.text, t[1:])) + "]"
        return kind

    # ------------------------------------------------------------- قيم: (التعبير، ما يُطبع)

    def value(self, t, depth=0):
        r, kind = self.r, t[0]
        self.count += 1
        n = self.count
        if kind in ("i64", "i32"):
            return str(n), str(n)
        if kind == "u8":
            return f"u8({n % 200})", str(n % 200)
        if kind == "f64":
            return f"{n}.5", f"{n}.5"
        if kind == "bool":
            return r.choice([("true", "true"), ("false", "false")])
        if kind == "char":
            c = r.choice("abxyzم")
            return f"'{c}'", c
        if kind == "str":
            return r.choice([(f'"t{n}"', f"t{n}"), (f'"u" + str({n})', f"u{n}")])
        if kind == "opt":
            return self.value(t[1], depth + 1) if r.random() < 0.6 and depth < 8 else ("nil", "nil")
        if kind == "tuple":
            return self.joined([self.value(x, depth + 1) for x in t[1:]], "(", ")")
        if kind == "array":
            return self.joined([self.value(t[1], depth + 1) for _ in range(t[2])], "[", "]")
        if kind == "list":
            size = r.randint(0, 2) if depth < 5 else 0
            code, seen = self.joined([self.value(t[1], depth + 1) for _ in range(size)], "[", "]")
            return f"made_{self.maker(t, [code])}()" if size else self.text(t) + "()", seen         # nil وعدد بعرض آخر: نوعهما من append
        if kind == "map":
            if depth > 4 or r.random() < 0.3:
                return self.text(t) + "()", "{}"
            keys = {"str": [(f'"k" + str({n})', f"k{n}")], "i64": [(str(n), str(n))], "char": [("'q'", "q")], "pair": [(f'({n}, "p" + str({n}))', f"({n}, p{n})")]}[t[1]]
            v = self.value(t[2], depth + 1)
            return f"made_{self.maker(t, [keys[0][0], v[0]])}()", f"{{{keys[0][1]}: {v[1]}}}"
        if kind == "Pair":
            a, b = (self.value(x, depth + 1) for x in t[1:])
            return f"{self.text(t)}({a[0]}, {b[0]})", f"Pair {{ first: {a[1]}, second: {b[1]} }}"
        if kind == "Maybe":
            if r.random() < 0.3:
                return f"{self.text(t)}.nothing", "nothing"
            a = self.value(t[1], depth + 1)
            return f"{self.text(t)}.just({a[0]})", f"just(value: {a[1]})"
        name, what, body = self.named[t[1]]
        if what == "struct":
            values = [self.value(x, depth + 1) for _f, x in body]
            return f"{name}({', '.join(v[0] for v in values)})", f"{name} {{ " + ", ".join(f"{f}: {v[1]}" for (f, _t), v in zip(body, values)) + " }"
        member, fields = r.choice(body)
        if not fields:
            return f"{name}.{member}", member
        values = [self.value(x, depth + 1) for _f, x in fields]
        return f"{name}.{member}({', '.join(v[0] for v in values)})", f"{member}(" + ", ".join(f"{f}: {v[1]}" for (f, _t), v in zip(fields, values)) + ")"

    @staticmethod
    def joined(values, left, right):
        return left + ", ".join(v[0] for v in values) + right, left + ", ".join(v[1] for v in values) + right

    def owns(self, t):
        """هل فيه نص أو قائمة أو قاموس؟ (copy لا تأخذ تعداداً ليس فيه شيء منها)"""
        if t[0] == "named":
            _name, what, body = self.named[t[1]]
            return any(self.owns(x) for _f, x in body) if what == "struct" else any(self.owns(x) for _m, fields in body for _f, x in fields)
        return t[0] in ("str", "list", "map") or any(self.owns(x) for x in t[1:] if isinstance(x, tuple))

    def maker(self, t, parts):
        """دالة تبني القائمة أو القاموس بالإضافة، فيعرف كل حرف نوعه."""
        self.makers.append((t, parts))
        return len(self.makers) - 1

    # ------------------------------------------------------------- البرنامج

    def definitions(self, order, extra=()):
        out = []
        for rank in order:
            name, what, body = self.named[rank]
            added = [line for where, line in extra if where == rank]
            if what == "struct":
                out.append(f"struct {name}:\n" + "".join(f"    {f} {self.text(t)}\n" for f, t in body) + "".join(f"    {line}\n" for line in added))
            else:
                out.append(f"enum {name}:\n" + "".join(f"    {m}" + (f"({', '.join(f'{f} {self.text(t)}' for f, t in fields)})" if fields else "") + "\n" for m, fields in body)
                           + "".join(f"    more({line})\n" for line in added))
        return GENERICS + "\n".join(out) + "\n"

    def order(self):
        """الهياكل بترتيب رتبها (هيكل يسكن هيكلاً بعده يُرفض برسالته)، والتعدادات حيث وقعت."""
        structs = [i for i, x in enumerate(self.named) if x[1] == "struct"]
        out = list(structs)
        for i, x in enumerate(self.named):
            if x[1] == "enum":
                out.insert(self.r.randint(0, len(out)), i)
        return out

    def program(self):
        r = self.r
        self.makers, lines, expected, functions = [], ["func main():"], [], []
        wanted = [("named", i) for i in range(len(self.named))] + [self.type(len(self.named), 0) for _ in range(6)]
        for i, t in enumerate(wanted):
            shown = self.text(t)
            code, seen = self.value(t)
            second, seen2 = self.value(t)
            functions.append(f"func give_{i}(n i64) ({shown}, i64):\n    value {shown} = {code}\n    return value, n + 1\n")
            functions.append(f"func risky_{i}(n i64) ({shown}, error?):\n    if n == 0:\n        return error.NotFound(\"none \" + str(n))\n    value {shown} = {second}\n    return value\n")
            functions.append(f"func read_{i}(value {shown}, n i64) i64:\n    print(n, value)\n    return n\n")
            lines += [f"    a_{i}, b_{i} = give_{i}({i})", f"    print(a_{i}, b_{i})", f"    c_{i} = risky_{i}(1) iferr:", "        return", f"    _ = read_{i}(c_{i}, 7)"]
            expected += [f"{seen} {i + 1}", f"7 {seen2}"]
            simple = t[0] in SCALARS or t[0] == "opt" or not self.owns(t) and (t[0] == "Maybe" or t[0] == "named" and self.named[t[1]][1] == "enum")
            if not simple:
                lines += [f"    d_{i} = copy(a_{i})", f"    all_{i} = dynlist[({shown}, i64)]()", f"    append(all_{i}, (d_{i}, 1))", f"    append(all_{i}, (c_{i}, 2))", f"    print(all_{i}, a_{i})"]
                expected.append(f"[({seen}, 1), ({seen2}, 2)] {seen}")
            lines += [f"    e_{i} = risky_{i}(0) iferr:", f"        e_{i} = a_{i}", f"    print(e_{i})"]
            expected.append(seen)
        made = []
        for k, (t, parts) in enumerate(self.makers):
            body = [f"func made_{k}() {self.text(t)}:", f"    q = {self.text(t)}()"]
            if t[0] == "map":
                body.append(f"    q[{parts[0]}] = {parts[1]}")
            else:
                body += [f"    append(q, {x})" for x in self.split(parts[0][1:-1])]
            made.append("\n".join(body + ["    return q"]) + "\n")
        return self.definitions(self.order()) + "\n".join(made + functions) + "\n" + "\n".join(lines) + "\n", "".join(line + "\n" for line in expected)

    @staticmethod
    def split(text):
        """عناصر مفصولة بفواصل في أعلى مستوى."""
        depth, start, quoted, out = 0, 0, False, []
        for i, c in enumerate(text):
            if c == '"':
                quoted = not quoted
            elif not quoted:
                depth += (c in "([") - (c in ")]")
                if c == "," and depth == 0:
                    out.append(text[start:i].strip())
                    start = i + 1
        return out + [text[start:].strip()]

    def broken(self):
        """نوع يسكن نفسه عبر غلاف أو نوع آخر."""
        r, out = self.r, []
        for _ in range(4):
            high = r.randrange(len(self.named))
            low = r.randint(0, high)
            # الأدنى يسكن الأعلى (أو نفسه)، والأعلى يسكن الأدنى: دور
            wrap = r.choice(["{}?", "({}, i64)", "(str, {})?", "Pair[{}, i64]", "Pair[i64, {}]?", "Maybe[{}]", "array[({}, i64), 2]"])
            name = self.named[high][0]
            back = r.choice(["{}?", "(i64, {})", "Maybe[{}]"]).format(self.named[low][0])
            extra = [(low, "zz " + wrap.format(name))] + ([(high, "yy " + back)] if high != low else [])
            out.append(self.definitions(self.order(), extra) + 'func main():\n    print("x")\n')
        return out


def plain(text):
    """الناتج بلا أنواع المعمَّم: Pair[i64, str] { ... } يُقرأ Pair { ... }."""
    out, i = [], 0
    while i < len(text):
        if text.startswith("Pair[", i):
            depth, i = 1, i + 5
            while depth:
                depth += (text[i] == "[") - (text[i] == "]")
                i += 1
            out.append("Pair")
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def program(seed):
    return Types(seed).program()


def broken(seed):
    return Types(seed).broken()
