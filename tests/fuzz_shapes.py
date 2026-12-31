# my_compiler/tests/fuzz_shapes.py
"""
مولّد بذور للأشكال التي لم تكن البذور الأخرى تولّدها، فمرّ فيها خلل في 0.22.0 (0.22.1):

  * مفاتيح مركّبة: قاموس مفتاحه هيكل أو صف أو تعداد بحمولة أو معمَّم، متداخلة، وفيها نصوص تُبنى وقت التشغيل: إضافة وتبديل وحذف ونسخ ومرور،
    ومفتاح من قيمة في القاموس نفسه. (كانت fuzz_gen تولّد مفاتيح أعداداً ونصوصاً وحدها، وfuzz_life لا تولّد قواميس إلا بمفاتيح حرفية.)
  * نص مشترك: نص واحد يُحفظ في عشرات الآلاف من المواضع حول حدود العدّاد، ثم يتغير بعضها ويُحذف بعضها. (كان أكبر عدد في البذور عشرات.)
  * عدة وحدات بأسماء متطابقة: main ووحدتان، ولكل منها دالة وهيكل وتعداد وثابت ومتغير محلي بالأسماء نفسها ومعانٍ مختلفة. (كانت البذور كلها ملفاً واحداً.)
    وبعضها pub وبعضها خاص (0.23.0)، ولكل ملف خطؤه Bad: ثلاثة أخطاء باسم واحد. وbroken() نسخ يجب أن تُرفض.

program(seed) يرجع ({اسم الملف: نصه}، الناتج المنتظر). والمنتظر من نموذج بايثون يُحسب مع التوليد، لا من المجمّع.
"""
import random

SHARED_COUNTS = (3, 200, 32766, 32767, 32768, 32769, 40000, 65535, 65536, 65537, 70000)


class Out:
    def __init__(self):
        self.files, self.lines, self.expected = {}, [], []

    def add(self, line, depth=1):
        self.lines.append("    " * depth + line)

    def show(self, code, value):
        self.add(f"print({code})")
        self.expected.append(value)


# ------------------------------------------------------------------ مفاتيح مركّبة

class KeyType:
    """نوع مفتاح: تعريفاته، وكيف يُبنى منه مفتاح برقم، وكيف يُطبع. المفتاح في النموذج هو رقمه في عائلته (أرقام مختلفة مفاتيح مختلفة)."""

    def __init__(self, r, depth=0, prefix=""):
        self.r, self.prefix = r, prefix
        shapes = ["struct", "tuple", "enum", "pair", "str", "int"] if depth else ["struct", "tuple", "enum", "pair"]
        self.shape = r.choice(shapes if depth < 2 else ["str", "int"])
        self.parts = [] if self.shape in ("str", "int") else [KeyType(r, depth + 1, f"{prefix}{i}") for i in range(r.randint(1, 3) if self.shape != "pair" else 2)]
        if self.parts and not any(p.has_text() for p in self.parts):      # نص واحد على الأقل، وهو موضع الخلل
            self.parts[0] = KeyType.text(r)
        self.word = r.choice(["k", "مفتاح", "a long piece of text that does not fit anywhere small ", ""])
        self.name = f"K{prefix}"

    @staticmethod
    def text(r):
        t = KeyType.__new__(KeyType)
        t.r, t.prefix, t.shape, t.parts, t.word, t.name = r, "", "str", [], r.choice(["w", "نص "]), ""
        return t

    def has_text(self):
        return self.shape == "str" or any(p.has_text() for p in self.parts)

    def definitions(self):
        out = [d for p in self.parts for d in p.definitions()]
        if self.shape == "struct":
            out.append(f"struct {self.name}:\n" + "".join(f"    f{i} {p.type()}\n" for i, p in enumerate(self.parts)))
        elif self.shape == "enum":
            fields = ", ".join(f"f{i} {p.type()}" for i, p in enumerate(self.parts))
            out.append(f"enum {self.name}:\n    none\n    one(only {self.parts[0].type()})\n    all({fields})\n")
        return out

    def type(self):
        if self.shape == "tuple":
            return "(" + ", ".join(p.type() for p in self.parts) + ("" if len(self.parts) > 1 else ", i64") + ")"
        if self.shape == "pair":
            return f"Pair[{self.parts[0].type()}, {self.parts[1].type()}]"
        return {"str": "str", "int": "i64"}.get(self.shape, self.name)

    def build(self, n):
        """تعبير يبني المفتاح رقم n من المتغير n (نص يُبنى وقت التشغيل)."""
        if self.shape == "str":
            return f'"{self.word}" + str({n})'
        if self.shape == "int":
            return str(n)
        inner = ", ".join(p.build(n) for p in self.parts)
        if self.shape == "struct":
            return f"{self.name}({inner})"
        if self.shape == "tuple":
            return f"({inner})" if len(self.parts) > 1 else f"({inner}, {n})"
        if self.shape == "pair":
            return f"Pair[{self.parts[0].type()}, {self.parts[1].type()}]({inner})"
        if n % 5 == 4 and self.r is not None and not self.nested_enum():
            return f"{self.name}.one({self.parts[0].build(n)})"
        return f"{self.name}.all({inner})"

    def nested_enum(self):
        return bool(self.prefix)


def keys_program(r, out):
    key = KeyType(r)
    texts = r.random() < 0.5
    value_t = "str" if texts else "dynlist[i64]"
    out.lines += ["struct Pair[A, B]:", "    a A", "    b B", ""] + [line for d in key.definitions() for line in d.split("\n")]
    out.lines += ["func noise(n i64) i64:", "    q = dynlist[str]()", "    loop i in range(n):", '        append(q, "noise " + str(i))', "    return len(q)", "", "func main():"]
    model, order = {}, 0

    def value(n):
        return (f'"v" + str({n})', f"v{n}") if texts else (f"dynlist({n})", f"[{n}]")
    out.add(f"m = dynmap[{key.type()}, {value_t}]()")
    names, copies = ["m"], {"m": model}
    many = r.random() < 0.5             # فوق عتبة القاموس الصغير، أو دونها
    top = 40 if many else 7
    for _step in range(r.randint(12, 40)):
        name = r.choice(names)
        now = copies[name]
        n = r.randint(0, top)
        c = r.random()
        if c < 0.45:
            code, seen = value(order)
            order += 1
            out.add(f"{name}[{key.build(n)}] = {code}")
            now[n] = seen
        elif c < 0.6 and now:
            n = r.choice(list(now))
            if r.random() < 0.5:
                out.show(f"remove({name}, {key.build(n)})", now.pop(n))
            else:
                out.add(f"remove({name}, {key.build(n)})")
                del now[n]
        elif c < 0.7:
            out.show(f"contains({name}, {key.build(n)}), len({name})", f"{'true' if n in now else 'false'} {len(now)}")
        elif c < 0.8 and now:
            n = r.choice(list(now))
            out.show(f"{name}[{key.build(n)}]", now[n])
        elif c < 0.85 and len(names) < 3:
            other = f"m{len(names) + 1}"
            out.add(f"{other} = copy({name})")
            names.append(other)
            copies[other] = dict(now)
        elif c < 0.88:                                        # مساواة قيمتين بُنيتا كلٌّ وحدها
            out.show(f"{key.build(n)} == {key.build(n)}, {key.build(n)} == {key.build(n + 1)}", "true false")
        elif c < 0.9:
            out.add(f"reserve({name}, {r.choice([0, 3, 9, 100])})" if r.random() < 0.5 else f"_ = noise({r.randint(1, 60)})")
        elif c < 0.93:                                        # loop k, v: كل مفتاح مع قيمته هو، بعد الحذف والإضافة (0.24.0)
            t = f"seen_{order}"
            order += 1
            out.add(f"{t} = 0")
            out.add(f"loop k, v in {name}:")
            out.add(f"if v != {name}[k]:" if texts else f"if v[0] != {name}[k][0]:", 2)
            out.add('print("another value")', 3)
            out.add(f"{t} += byte_len(v)" if texts else f"{t} += v[0]", 2)
            out.show(t, str(sum(len(x) if texts else int(x[1:-1]) for x in now.values())))
        elif c < 0.95 and now:                                # القاموس الأول يذهب، والمفاتيح تبقى في قائمة ثم في غيره
            t = f"kept_{order}"
            order += 1
            out.add(f"{t} = dynmap[{key.type()}, i64]()")
            out.add(f"loop k in {name}:")
            out.add(f"{t}[k] = {n}", 2)
            out.show(f"len({t}), contains({t}, {key.build(next(iter(now)))})", f"{len(now)} true")
        elif now:
            t = f"list_{order}"
            order += 1
            out.add(f"{t} = keys({name})")
            out.add(f"{name} = dynmap[{key.type()}, {value_t}]()")
            now.clear()
            out.show(f"len({t}), len({name}), {t}[0] == {t}[0]", None)
            out.expected[-1] = None
            out.lines.pop()
            out.expected.pop()
            out.add(f"print(len({name}), {t}[0] == {t}[0])")
            out.expected.append("0 true")
    if texts and model:                                       # المفتاح من قيمة تُستبدل
        out.add("s = dynmap[str, str]()")
        out.add('s["a" + str(1)] = "a" + str(1)')
        out.add('s[s["a1"]] = "new" + str(2)')
        out.show("s", "{a1: new2}")
    total = {name: len(now) for name, now in copies.items()}
    for name in names:
        out.show(f"len({name})", str(total[name]))


# ------------------------------------------------------------------ نص مشترك

def shared_program(r, out):
    n = r.choice(SHARED_COUNTS)
    out.lines += ["struct Row:", "    city str", "    n i64", "", "enum Cell:", "    empty", "    word(w str)", "", "func main():"]
    out.add(f'text = "{r.choice(["north", "مدينة"])}" + str({n})')
    shown = out.lines[-1].split('"')[1] + str(n)
    home = r.choice(["list", "struct", "enum", "map", "tuple"])
    types = {"list": ("dynlist[str]", "text", "q[{}]"), "struct": ("dynlist[Row]", "Row(text, i)", "q[{}].city"),
             "enum": ("dynlist[Cell]", "Cell.word(text)", None), "map": ("dynmap[i64, str]", "text", "q[{}]"),
             "tuple": ("dynlist[(str, i64)]", "(text, i)", "q[{}][0]")}
    t, item, read = types[home]
    out.add(f"q = {t}()")
    out.add(f"loop i in range({n}):")
    out.add(f"q[i] = {item}" if home == "map" else f"append(q, {item})", 2)
    size = n
    out.show("len(q), text", f"{size} {shown}")
    changed = {}
    for _ in range(r.randint(1, 5)):
        at = r.randrange(size)
        c = r.random()
        if c < 0.4 and home in ("list", "struct", "map"):
            out.add(read.format(at) + ' += "!"')
            changed[at] = changed.get(at, shown) + "!"
            out.show(read.format(at), changed[at])
        elif c < 0.6:
            out.add('text += "?"')
            shown_text = True
            out.show("text", None)
            out.expected[-1] = "TEXT"
        elif c < 0.8 and home != "map":
            out.add("remove(q, len(q) - 1)")
            size -= 1
            changed.pop(size, None)
            if size == 0:
                break
        elif read:
            out.show(read.format(at), changed.get(at, shown))
    grown = shown
    for i, e in enumerate(out.expected):
        if e == "TEXT":
            grown += "?"
            out.expected[i] = grown
    if r.random() < 0.5:
        out.add("other = copy(q)")
        out.add(f"q = {t}()")
        out.show("len(other), len(q)", f"{size} 0")
    else:
        out.add(f"q = {t}()")
        out.show("len(q)", "0")
    out.show("text", grown)


# ------------------------------------------------------------------ وحدات بأسماء متطابقة

NAMES = ("step", "count", "Color", "Shape", "limit", "bigger", "total", "item", "reverse", "Kind")


def module_text(r, tag, k, imports=()):
    """وحدة تعرّف الأسماء كلها بمعانيها هي (k يميّزها)، ودوالّها تستعملها: دالة قيمةً، ومتغيراً محلياً باسم دالة في غيرها، وثابتاً، ونوعاً، وتعداداً."""
    up, shown = r.random() < 0.5, r.random() < 0.5
    pub = "" if tag == "main" else "pub "
    local = r.choice(["step", "count", "item", "other"])
    lines = [f"import {i}" for i in imports] + [
             "", "errors:", "    Bad", f"{pub}errors:", f"    {tag}_down", "", f"const limit = {k}", "", f"{pub}struct Color:", f"    v i64 = {k * 3}",
             f"    name str = \"{tag}\"", "", "enum Kind:", "    first", f"    {tag}_only", "",
             f"{pub}enum Shape:", "    empty", "    dot(color Color, n i64)", "    many(all dynlist[Color])", "",
             f"{pub if shown else ''}func bigger(a, b i64) bool:", f"    return a {'>' if up else '<'} b", "",
             f"{pub}func {tag}_ordered(q list[i64]) list[i64]:", "    r = copy(q)", "    sort_by(r, bigger)", "    return r", "",
             f"{pub}func {tag}_pick() func(i64, i64) bool:", "    return bigger", "",
             f"{pub}func {tag}_sum(q list[i64]) i64:", f"    {local} = limit", "    loop x in q:", f"        {local} += x", f"    return {local}", "",
             f"{pub}func {tag}_made(n i64) Shape:", "    if n == 0:", "        return Shape.empty", "    if n == 1:", "        return Shape.dot(Color(), n + limit)",
             "    return Shape.many(dynlist(Color(n), Color()))", "",
             f"{pub}func {tag}_area(s Shape) i64:", "    match s:", "        case Shape.empty:", "            return limit",
             "        case Shape.dot(c, n):", "            return c.v + n", "        case Shape.many(all):", "            return all[0].v * 100 + all[1].v", "",
             "func checked(n i64) error?:", "    if n % 3 == 0:", f"        return error.Bad(\"{tag} \" + str(n))", "    if n % 3 == 1:",
             f"        return error.{tag}_down", "",
             f"{pub}func {tag}_try(n i64) (str, error?):", f"    closure print(\"{tag} left\", n)", "    try checked(n)", f"    return \"{tag}\" + str(n)", "",
             f"{pub}func {tag}_kind() str:", "    k = Kind.first", f"    if k == Kind.{tag}_only:", "        return \"?\"", f"    return \"{tag}\" + str(Color().v)", ""]
    values = {"ordered": lambda q: "[" + ", ".join(map(str, sorted(q, reverse=up))) + "]", "sum": lambda q: k + sum(q),
              "area": lambda n: k if n == 0 else k * 3 + 1 + k if n == 1 else n * 100 + k * 3, "kind": f"{tag}{k * 3}", "up": up, "shown": shown or tag == "main"}
    # ما ليس دالة في هذا الملف قد يكون دالة في main باسم المتغير المحلي أو المدمجة: لا يصل إليه
    return lines, values


def modules_program(r, out):
    names = r.choice([("one",), ("one", "two"), ("one", "two")])
    chain = len(names) == 2 and r.random() < 0.5        # one تستورد two
    values = {}
    for i, tag in enumerate(names):
        lines, values[tag] = module_text(r, tag, r.randint(2, 50) + 100 * i, ("two",) if chain and tag == "one" else ())
        if chain and tag == "one":
            lines += ["pub func one_through() i64:", "    return two.two_area(two.two_made(1)) + limit", "",
                      "pub func one_via(n i64) (str, error?):", "    text = two.two_try(n) iferr:", "        if err == error.Bad:", "            return error.one_down(\"never\")",
                      "        return error.Bad(\"via one: \" + message(err))", "    return text + \"!\"", ""]
        out.files[f"{tag}.me"] = "\n".join(lines) + "\n"
    lines, mine = module_text(r, "main", r.randint(1000, 2000), names)
    functions = [n for n in ("step", "count", "item", "reverse", "append2", "total") if r.random() < 0.7]
    lines = [line for line in lines]
    text = "\n".join(lines)
    for n in functions:                                  # دوال في main بأسماء المتغيرات المحلية في الوحدات
        if f"    {n} = limit" in text:
            continue
        lines += [f"func {n}(q list[i64]) str:", f"    return \"main {n}\" + str(len(q))", ""]
    called = [n for n in functions if f"func {n}(" in "\n".join(lines)]
    out.lines += lines + ["func main():"]
    q = [r.randint(-9, 9) for _ in range(r.randint(1, 5))]
    literal = "[" + ", ".join(map(str, q)) + "]"
    n = r.randint(0, 3)
    for tag, v in list(values.items()) + [("main", mine)]:
        at = "" if tag == "main" else f"{tag}."
        out.show(f"{at}{tag}_ordered({literal}), {at}{tag}_sum({literal})", f"{v['ordered'](q)} {v['sum'](q)}")
        out.show(f"{at}{tag}_area({at}{tag}_made({n})), {at}{tag}_kind()", f"{v['area'](n)} {v['kind']}")
        f = f"f_{tag}"
        out.add(f"{f} = {at}{tag}_pick()" if r.random() < 0.5 or not v["shown"] else f"{f} = {at}bigger")
        out.show(f"{f}(2, 1)", "true" if v["up"] else "false")
    out.add("kept = dynlist[error]()")
    stored = []
    for tag in list(values) + ["main"] + (["via"] if chain else []):
        call = {"main": "main_try", "via": "one.one_via"}.get(tag, f"{tag}.{tag}_try")
        first = r.randint(0, 3)
        out.add(f"loop n in range({first}, {first + 3}):")
        out.add(f"text = {call}(n) iferr:", 2)
        down = "one" if tag == "via" else tag
        out.add(f"print(err, err == error.Bad, err == error.{down}_down)", 3)
        out.add("append(kept, err)", 3)
        out.add("skip", 3)
        out.add("print(text)", 2)
        for n in range(first, first + 3):
            source = "two" if tag == "via" else tag
            out.expected.append(f"{source} left {n}")
            name, text = ("Bad", f"{source} {n}") if n % 3 == 0 else (f"{source}_down", None)
            if n % 3 == 2:
                out.expected.append(f"{source}{n}" + ("!" if tag == "via" else ""))
                continue
            if tag == "via":
                name, text = "Bad", f"via one: {text or name}"
            whole = name if text is None else f"{name}: {text}"
            out.expected.append(f"{whole} {'true' if name == 'Bad' and tag == 'main' else 'false'} {'true' if name == down + '_down' else 'false'}")
            stored.append(whole)
    out.show("kept", "[" + ", ".join(stored) + "]")
    if chain:
        out.show("one.one_through()", str(values["two"]["area"](1) + values["one"]["sum"]([])))
    for n in called:
        out.show(f"{n}({literal})", f"main {n}{len(q)}")
    if r.random() < 0.5:                                 # نوع main مفتاحاً في قاموس، وفيه نص، وبجانبه نوع الوحدة بالاسم نفسه
        out.add("m = dynmap[Color, i64]()")
        out.add('m[Color(1, "x" + str(1))] = 5')
        out.add("t = dynmap[one.Color, str]()")
        out.add('t[one.Color(1, "x" + str(1))] = "y" + str(1)')
        out.show('m[Color(1, "x1")], t[one.Color(1, "x1")]', "5 y1")


def broken(files, r):
    """[(ما أُفسد، الملفات)] من برنامج وحدات صحيح: كل نسخة منها يجب أن تُرفض."""
    found, main = [], files["main.me"]
    for name, text in files.items():
        if name == "main.me":
            continue
        tag = name[:-3]
        for what in (f"pub func {tag}_{r.choice(['ordered', 'sum', 'area', 'made', 'kind', 'try'])}", "pub struct Color", "pub enum Shape", "pub errors:"):
            found.append((f"no {what} in {name}", {**files, name: text.replace(what, what[len("pub "):])}))
        for use in (f"print({tag}.limit)", f"print({tag}.Kind.first)", f"_ = {tag}.checked(1)"):
            found.append((use, {**files, "main.me": main + f"    {use}\n"}))
        found.append((f"error.Bad is private to {name}", {**files, "main.me": main.replace("errors:\n    Bad\n", "", 1)}))
        found.append((f"pub errors twice, {name}", {**files, name: text.replace("errors:\n    Bad", "pub errors:\n    Bad", 1)}))
    return found


KINDS = (keys_program, shared_program, modules_program)


def program(seed):
    r, out = random.Random(seed), Out()
    KINDS[seed % len(KINDS)](r, out)
    out.files["main.me"] = "\n".join(out.lines) + "\n"
    return out.files, "".join(str(line) + "\n" for line in out.expected)
