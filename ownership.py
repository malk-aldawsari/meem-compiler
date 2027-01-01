# my_compiler/ownership.py
"""
المالك الواحد (0.21.0، docs/design-memory-2.md، قرار المالك 2026-12-27): لكل قائمة وقاموس، وهيكل أو تعداد فيه أحدهما، مالك
واحد: متغير، أو حقل، أو عنصر. تعمل على الشجرة المنوَّعة بعد التحليل الدلالي، على كل نسخة دالة وحدها، وفيها عملان:

1. **الرفض** (E0588–E0599): اسمان لقيمة واحدة ويتغير أحدهما، وتخزين مع بقاء الاستعمال، وتغيير ما تمرّ عليه حلقة، وإعارة مع قراءة
   في جملة واحدة، واستعمال بعد free، وتحريران، ومؤشر أو مخصص صريح خارج danger.
2. **القرار للمولّد** (sem_own على كل تعبير في موضع يملك):
     move    آخر استعمال للمتغير: يُنقل، ويُفرَّغ المصدر
     name    اسم للقراءة: لا المصدر ولا الاسم يتغيران ما دام الاسم يُستعمل، فلا يُملك ولا يُنسخ
     copy    نسخة: النص يُشارَك بعدّاده (ثابت، فلا يُفرَّق)، والحاوية لا تصل هنا إلا من copy مكتوبة أو من قيمة لا مشاركة تُرى فيها
     manual  بُنيت بمخصص صريح (داخل danger): يديرها كاتبها، فلا تُحرَّر تلقائياً ولا يشاركها مالك (reset قد يسبق)

لِمَ يكفي تحليل دالة وحدها: لا متغيرات عامة، والمعامل للقراءة، و«&» إعارة لا تُخزَّن. فلا اسم ثانٍ لقيمة إلا في الدالة نفسها.
الأحداث (Event) بترتيب التقييم، ولكل حدث مساره: الحلقات التي هو فيها والفروع؛ وبه يُعرف ما يسبق حتماً وما لا يجتمعان.
"""
from . import lang_types
from .ast_nodes import (
    ASTNode, TypeExpr, VarNode, IndexNode, GetFieldNode, RefNode, FuncCallNode, CallExprNode, ListNode, ArrayNode, TupleNode,
    NoneNode, DictNode, StructInitNode, AssignNode, ConstAssignNode, IndexAssignNode, SetFieldNode, AugAssignNode, DerefAssignNode,
    DestructureNode, ReturnNode, UnsafeBlockNode, IfNode, SwitchNode, WhileNode, ForInNode, DeferNode, StructDefNode, EnumDefNode,
    BreakNode, ContinueNode, FuncDefNode, ExternFuncNode, TaggedUnionPatternNode, DefaultAllocatorNode, StructFieldNode,
    TryNode, IfErrNode, ReadyNode, ErrorValueNode, BinaryOpNode, ListPartNode, BindNode, IfNilNode, NumberNode,
)
from .builtin_funcs import BUILTINS

HEAP = ("str", "list", "dict")
CONTAINERS = ("list", "dict")
# مدمجات ناتجها قد يكون عرضاً على وسيطها، فلا تستهلكه
VIEWS = frozenset({"sub", "trim", "byte_slice", "from_c_str", "str"})
MUTATORS = frozenset({"append", "insert", "remove", "sort", "sort_by", "reverse", "swap", "reserve"})
# ما لا يُضمن خارج danger: المؤشرات والكتل، والمخصصات
RAW = frozenset({"new", "deref", "alloc", "alloc_raw", "try_alloc", "raw_slice", "slice", "convert", "c_str", "from_c_str", "bytes",
                 "chunk"})
ALLOCATORS = frozenset({"arena", "tracker", "fixed_buffer", "reset"})
CHANGES = ("mutate", "field", "free", "late_free", "grow_str", "free_part", "assign", "number")
USES = ("read", "mutate", "field", "free", "grow_str", "number", "free_part", "defer_free", "defer_read")
HIDDEN = "·"                    # أسماء يصنعها المجمّع لتفكيك «value, err = f()» و«a, b = f()»


def layouts(analyzer):
    return analyzer.struct_table


def holds(table, t, kinds, seen=()):
    """هل في قيمة من هذا النوع أحد هذه الأصناف (نص، قائمة، قاموس، مؤشر...)؟"""
    if t in ("str", "error"):       # والخطأ يملك نصه (0.23.0)، ويُشارَك مثله
        return "str" in kinds
    if not isinstance(t, tuple) or not t:
        return False
    if t[0] in kinds or t[0] == "fallible" and "str" in kinds:      # مع القيمة خطؤها، وفيه نصه
        return True
    if t[0] in ("list", "dict", "opt", "array"):
        return any(holds(table, x, kinds, seen) for x in t[1:])
    if t[0] == "struct" and t[1] not in seen:
        layout = table.get(t[1])
        return bool(layout) and any(holds(table, x, kinds, seen + (t[1],)) for x in layout[1])
    if t[0] == "enum" and lang_types.is_tagged_union(t[1]) and t[1] not in seen:
        return any(holds(table, ft, kinds, seen + (t[1],)) for p in lang_types.ENUM_INFO[t[1]]["payloads"] for _n, ft in p)
    return False


def holds_dynamic(table, t, seen=()):
    """هل في قيمة من هذا النوع dynlist أو dynmap، مباشرة أو في حقل أو عنصر؟"""
    if not isinstance(t, tuple) or not t:
        return False
    if lang_types.is_dynamic(t):
        return True
    if t[0] in ("list", "dict", "opt", "fallible", "array"):
        return any(holds_dynamic(table, x, seen) for x in t[1:])
    if t[0] == "struct" and t[1] not in seen:
        layout = table.get(t[1])
        return bool(layout) and any(holds_dynamic(table, x, seen + (t[1],)) for x in layout[1])
    if t[0] == "enum" and lang_types.is_tagged_union(t[1]) and t[1] not in seen:
        return any(holds_dynamic(table, ft, seen + (t[1],)) for p in lang_types.ENUM_INFO[t[1]]["payloads"] for _n, ft in p)
    return False


def owns_memory(analyzer, t):
    """نوع قيمة فيه نص أو قائمة أو قاموس: يملكها متغير، وfree وcopy تعملان عليها كلها."""
    return holds(layouts(analyzer), t, HEAP)


def is_raw(t):
    """مؤشر أو شريحة (القيمة نفسها، لا هيكل فيه مؤشر: fs.Reader مقبض تستعمله المكتبة وحدها)."""
    return isinstance(t, tuple) and bool(t) and (t[0] in ("ptr", "slice") or (t[0] in ("opt", "fallible") and is_raw(t[1])))


def root(node):
    """(المتغير الذي يبدأ عنده الموضع، هل الموضع هو المتغير كله؟)، أو (None, False) لما ليس موضعاً في متغير."""
    whole = True
    while True:
        if isinstance(node, VarNode):
            plain = all(getattr(node, key, None) is None for key in ("sem_allocator_const", "sem_function", "sem_module"))
            return (node.name, whole) if plain else (None, False)
        whole = False
        if isinstance(node, GetFieldNode):
            if getattr(node, "sem_enum_value", None) is not None:
                return None, False              # لون.احمر: اسم تعداد
            node = node.obj_expr
        elif isinstance(node, IndexNode):
            if isinstance(node.var_name, str):
                return (node.var_name, False) if getattr(node, "sem_module", None) is None else (None, False)
            node = node.var_name
        elif isinstance(node, ListPartNode):
            node = node.base
        elif isinstance(node, RefNode):
            node, whole = node.place_expr, isinstance(node.place_expr, VarNode)
        elif is_deref(node):
            node = node.args[0]
        else:
            return None, False


def inside(node):
    """كل عقد التعبير."""
    if isinstance(node, (list, tuple)):
        for x in node:
            yield from inside(x)
    elif isinstance(node, ASTNode) and not isinstance(node, TypeExpr):
        yield node
        for key, value in vars(node).items():
            if not key.startswith("sem_") and isinstance(value, (ASTNode, list, tuple)):
                yield from inside(value)


def everything(node):
    """كل جملة وتعبير في الجسم، ومنه ما وسّعه المحلل."""
    if isinstance(node, (list, tuple)):
        for x in node:
            yield from everything(x)
    elif isinstance(node, ASTNode) and not isinstance(node, TypeExpr):
        yield node
        for key, value in vars(node).items():
            if (not key.startswith("sem_") or key in ("sem_expanded", "sem_assign")) and isinstance(value, (ASTNode, list, tuple)):
                yield from everything(value)


def place_types(ref):
    """نوع المتغير الذي يبدأ منه الموضع حين لا تحمله عقدة (q في q[i])."""
    node, found = ref.place_expr, {}
    while isinstance(node, (GetFieldNode, IndexNode)):
        if isinstance(node, IndexNode) and isinstance(node.var_name, str):
            found[node.var_name] = getattr(node, "sem_held", None)
            break
        node = node.obj_expr if isinstance(node, GetFieldNode) else node.var_name
    return found


def changed_parts(s):
    """
    f(q[1:], remove(q, 0)): الجزء يشير إلى عناصر q، فلا تتغير بين أخذه ونداء من يقرؤه (0.24.0)؛ ولا وطرفاه يُحسبان: q[remove(q, 0):].
    وما حُسب قبله، أو بعد أن رجع القارئ، لا يضره. يرجع [(موضع التغيير، الاسم)].
    """
    found = []
    for call in inside(s):
        held = set()
        for arg in (getattr(call, "args", None) or () if isinstance(call, (FuncCallNode, CallExprNode)) else ()):
            if isinstance(arg, ListPartNode):
                held.add(root(arg)[0])
            found += [(n, root(n.args[0])[0]) for n in (inside(arg) if held else ())
                      if isinstance(n, FuncCallNode) and n.name in MUTATORS and n.args and root(n.args[0])[0] in held]
        if isinstance(call, ForInNode) and isinstance(call.iterable_expr, ListPartNode):
            part = call.iterable_expr
            found += [(n, root(part)[0]) for n in inside(part)
                      if isinstance(n, FuncCallNode) and n.name in MUTATORS and n.args and root(n.args[0])[0] == root(part)[0]]
    return found


def lends(node):
    """هل في التعبير إعارة بـ&؟"""
    if isinstance(node, (list, tuple)):
        return any(lends(x) for x in node)
    if not isinstance(node, ASTNode) or isinstance(node, TypeExpr):
        return False
    return isinstance(node, RefNode) or any(lends(v) for k, v in vars(node).items()
                                            if not k.startswith("sem_") and isinstance(v, (ASTNode, list, tuple)))


def replaces(f, e):
    """هل يضع الحدث قيمة تحجز في خانة الاسم نفسه (كلها، أو حقل فيها)؟ وما وراء قائمة أو قاموس أو مؤشر ليس في خانته."""
    if isinstance(e.node, ForInNode) or not (e.kind in ("assign", "defer_write", "grow_str", "field")
                                             or e.kind == "mutate" and isinstance(e.node, (RefNode, IndexAssignNode))):
        return False
    value = getattr(e.node, "value_expr", None)
    t = getattr(e.place, "sem_type", None) if isinstance(e.node, RefNode) else getattr(value, "sem_type", None)
    if isinstance(t, str) and t != "str" and not isinstance(value, NoneNode):
        return False                    # عدد أو منطقي: لا شيء يُحرَّر
    node = e.place
    while isinstance(node, (GetFieldNode, IndexNode, RefNode)):
        node = node.place_expr if isinstance(node, RefNode) else node.obj_expr if isinstance(node, GetFieldNode) else node.var_name
        t = f.types.get(node) if isinstance(node, str) else getattr(node, "sem_type", None)
        if isinstance(t, tuple) and (t[0] in ("list", "dict", "ptr", "slice") or lang_types.is_slots(t)):
            return False
    return not is_deref(node)


def indexes(node):
    """ما كُتب بين [ ] في طريق الموضع."""
    found = []
    while isinstance(node, (GetFieldNode, IndexNode)):
        if isinstance(node, IndexNode):
            found.append(node.index_expr)
        node = node.obj_expr if isinstance(node, GetFieldNode) else node.var_name
    return found + list(node.args if isinstance(node, FuncCallNode) else ())


def item_of(s):
    """موضع q[i] في الجملة q[i] = x."""
    place = IndexNode(s.var_name, s.index_expr, line=s.line, column=s.column)
    place.sem_held = getattr(s, "sem_held", None)
    return place


def place_of(node):
    return node.place_expr if isinstance(node, RefNode) else node


def is_deref(node):
    return isinstance(node, FuncCallNode) and node.name == "deref" and len(node.args) == 1


def is_place(node):
    return isinstance(node, (VarNode, GetFieldNode, IndexNode)) or is_deref(node)


def explicit_allocator(node):
    """وسيط مخصص مكتوب غير default في نداء، أو None."""
    for a in getattr(node, "args", ()):
        if getattr(a, "sem_type", None) == "allocator" and not isinstance(a, DefaultAllocatorNode) \
                and getattr(a, "sem_allocator_const", None) != "default":
            return a
    return None


# ------------------------------------------------------------- مسار الموضع كله، لأسماء الأماكن (docs/design-name-in-place.md)
#
# من المتغير إلى الموضع، خطوة خطوة: "x" حقل، و"[3]" و"[]" عنصر في حاوية تتحرك (قائمة، قاموس، Slots)، و"(3)" و"()" عنصر في مصفوفة لا
# تتحرك، و"?" ما داخل اختياري، و"*" أي شيء في الداخل (نزول في شجرة، أو طريق أطول مما يُتبع).
MOVES = ("[", "?", "*")
LONGEST = 10


def paths(node, places, type_of):
    """مسارات الموضع، واحد لكل ما قد يكون اسم المكان الذي يبدأ منه. والفارغة: لا موضع، أو ما وراء مؤشر."""
    if isinstance(node, RefNode):
        return paths(node.place_expr, places, type_of)
    if isinstance(node, ListPartNode):
        return paths(node.base, places, type_of)
    if isinstance(node, str):
        return set(places[node]) if node in places else {(node,)}
    inner = ("?",) if getattr(node, "sem_unwrap", False) else ()
    if isinstance(node, VarNode):
        name, _whole = root(node)
        return {p + inner for p in paths(name, places, type_of)} if name is not None else set()
    if isinstance(node, GetFieldNode):
        if getattr(node, "sem_enum_value", None) is not None or is_raw(getattr(node.obj_expr, "sem_type", None)):
            return set()
        step = (node.field_name,) + inner
        return {p + step for p in paths(node.obj_expr, places, type_of)}
    if isinstance(node, IndexNode) and root(node)[0] is not None:
        held = node.var_name
        t = getattr(node, "sem_held", None) or (type_of(held) if isinstance(held, str) else getattr(held, "sem_type", None))
        if is_raw(t):
            return set()
        at = node.index_expr.value if isinstance(node.index_expr, NumberNode) else None
        shown = str(at) if isinstance(at, int) and isinstance(t, tuple) and t[0] in ("list", "array") else ""
        step = f"({shown})" if isinstance(t, tuple) and t[0] == "array" else f"[{shown}]"
        return {p + (step,) + inner for p in paths(held, places, type_of)}
    return set()


def meet(a, b):
    """
    علاقة مسارين: None لا يلتقيان، و"same" قد يكونان موضعاً واحداً (أو هما هو)، و"inside" b في داخل a، و"around" العكس، و"far" لا يُعرف.
    """
    for x, y in zip(a, b):
        if "*" in (x, y):
            return "far"
        if x != y and not (x[0] in "[(" and y[0] in "[(" and (len(x) == 2 or len(y) == 2 or x[1:-1] == y[1:-1])):
            return None
    return "same" if len(a) == len(b) else "inside" if len(b) > len(a) else "around"


def surely_same(a, b):
    """المسار نفسه بلا شك: لا فهرس فيه غير معروف."""
    return a == b and not any(x in ("[]", "()", "*") for x in a)


class Link:
    """إشارة إلى عقدة أعلى في الشجرة، بلا أن يتبعها من يمرّ على الأبناء."""
    __slots__ = ("node",)

    def __init__(self, node):
        self.node = node


class Event:
    # until: قُرئ ولم يُستهلك حين نودي في الجملة نفسها ما أُعير له اسم بـ&: يعيش إلى ذلك النداء
    __slots__ = ("pos", "kind", "var", "node", "path", "place", "until")

    def __init__(self, pos, kind, var, node, path, place=None):
        self.pos, self.kind, self.var, self.node, self.path, self.place = pos, kind, var, node, path, place
        self.until = pos


class Store:
    """قيمة موضعٍ توضع حيث تُملك: اسم، أو عنصر، أو حقل، أو إرجاع."""
    __slots__ = ("pos", "var", "whole", "node", "what", "into", "path", "type")

    def __init__(self, pos, var, whole, node, what, into, path, t):
        self.pos, self.var, self.whole, self.node, self.what, self.into, self.path, self.type = pos, var, whole, node, what, into, path, t


class Body:
    """جسم نسخة دالة: أحداثها بترتيب التقييم."""

    def __init__(self, check, node, body):
        self.check, self.node, self.body, self.table = check, node, body, check.table
        self.params = {n for n, t in node.params if not t.take}        # وما كُتب take ملك الدالة كأي متغير فيها (0.25.0)
        self.refs = set(getattr(node, "ref_params", ()) or ())
        self.events, self.stores, self.iterations, self.items, self.bindings, self.overlaps, self.twice = [], [], [], [], [], [], []
        self.changed_parts = []         # جزء من قائمة يُقرأ في جملة تغيّرها (0.24.0)
        self.spans, self.path, self.types = {}, [], {}
        self.by_name = {}
        self.pos = 0
        self.danger = 1 if getattr(node, "unsafe", False) else 0
        self.raw_sites, self.allocator_sites, self.extern_sites = [], [], []
        self.late = []                  # ما تغيّره closure
        self.jumps = []                 # مواضع stop وskip
        self.open = []                  # ما قرأته الجملة الجارية ولم يُستهلك بعد
        self.manual = set()             # أسماء بُنيت قيمتها بمخصص صريح
        self.parts = []                 # (الاسم، نوعه، حلقته أو حالة match التي تربطه، أول جسمها، آخره)
        self.places = self.find_places(body)        # unit = &units[i]: لكل اسم مكان مساراته، من كل ما أُعطي له في الدالة
        self.near = set(self.places) | {p[0] for found in self.places.values() for p in found}
        self.block(body)

    def find_places(self, body):
        """
        نقطة ثابتة على كل «اسم = &موضع». واسم يأخذ مكاناً داخل مكانه (at = &at.children[k]) ينزل: هو في مكان ما تحت أوله، وذلك كل ما يُعرف عنه.
        """
        binds = [(n, place_types(n.value_expr)) for n in everything(body) if isinstance(n, BindNode)]
        places = {n.var_name: set() for n, _t in binds}
        for n, _t in binds:
            n.sem_paths = frozenset()                   # ما يعطيه هذا الموضع من الكود وحده: اسم أُعيدت تسميته لا يبقى معلَّقاً بأوله
        grew = True
        while grew:
            grew = False
            for n, types in binds:
                own = places[n.var_name]
                for p in paths(n.value_expr, places, types.get):
                    p = p + ("?",) if n.sem_ifnil == "optional" else p
                    above = [o for o in own if p[:len(o)] == o and p != o and o[-1] != "*"]
                    p = min(above, key=len) + ("*",) if above else p
                    if "*" in p:
                        p = p[:p.index("*") + 1]
                    elif len(p) > LONGEST:
                        p = p[:LONGEST] + ("*",)
                    n.sem_paths |= {p}
                    if p not in own and not any(o[-1] == "*" and p[:len(o) - 1] == o[:-1] for o in own):
                        own.add(p)
                        grew = True
        return places

    def paths(self, node):
        return paths(node, self.places, self.types.get)

    def heap(self, t):
        return holds(self.table, t, HEAP)

    def shared(self, t):
        """نوع يُرى تشاركه اليوم: فيه قائمة أو قاموس. (النص ثابت، فتشاركه لا يُرى)"""
        return holds(self.table, t, CONTAINERS)

    def note(self, name, t):
        """نوع الاسم. واسم رابطين في حالتين من match قد يحمل نوعين (عدداً ثم نصاً): يُعامل بما يُدار منهما (0.21.2)."""
        old = self.types.get(name)
        if name not in self.types or (self.heap(t), self.shared(t)) > (self.heap(old), self.shared(old)):
            self.types[name] = t

    def tick(self):
        self.pos += 1
        return self.pos

    def add(self, kind, var, node, place=None):
        if var is None or var.startswith(HIDDEN):
            return
        event = Event(self.tick(), kind, var, node, tuple(self.path), place)
        self.events.append(event)
        if kind == "read":
            self.open.append(event)
        self.by_name.setdefault(var, []).append(event)

    # ------------------------------------------------------------- المرور بترتيب التقييم

    def block(self, stmts):
        first = len(self.events)
        for s in stmts:
            self.stmt(s)
        path = tuple(self.path)
        for e in self.events[first:]:       # ما أُجِّل بـ closure يُقرأ عند نهاية كتلته
            if e.kind == "defer_read" and e.path == path:
                e.until = self.tick()
            elif (e.kind == "defer_free" or e in self.late) and e.path == path:
                self.add("late_free", e.var, e.node, e.place)

    def expr(self, node):
        before = len(self.open)
        self.visit(node)
        if isinstance(node, (FuncCallNode, CallExprNode, BinaryOpNode)) and not (
                isinstance(node, FuncCallNode) and node.name in VIEWS and node.name not in self.check.functions) \
                or isinstance(node, ASTNode) and not self.heap(getattr(node, "sem_type", None)):
            del self.open[before:]      # ناتجه قيمة مستقلة: ما قُرئ لها استُهلك

    def visit(self, node):
        if isinstance(node, (list, tuple)):
            for x in node:
                self.expr(x)
            return
        if not isinstance(node, ASTNode) or isinstance(node, TypeExpr):
            return
        t = getattr(node, "sem_type", None)
        if not self.danger and is_raw(t):
            self.raw_sites.append(node)
        if isinstance(node, VarNode):
            name, _ = root(node)
            if name:
                self.note(name, t)
                self.add("read", name, node)
            return
        if isinstance(node, IndexNode):
            if isinstance(node.var_name, str):
                self.add("read", root(node)[0], node)
            else:
                self.expr(node.var_name)
            self.expr(node.index_expr)
            return
        if isinstance(node, GetFieldNode):
            if getattr(node, "sem_enum_value", None) is None:
                self.expr(node.obj_expr)
            return
        if isinstance(node, FuncCallNode):
            return self.call(node)
        if isinstance(node, ErrorValueNode):
            if node.text is not None:
                self.store(node.text, "the text of an error", node)
            return
        if isinstance(node, TryNode):
            node.call.sem_own = "copy"          # القيمة والخطأ لمن ينتظرهما هنا، لا لنهاية الجملة
            self.expr(node.call)
            return
        if isinstance(node, (ListNode, ArrayNode, TupleNode)):
            for e in node.elements:
                self.store(e, "an item", node)
            return
        if isinstance(node, DictNode):
            for k, v in zip(node.keys, node.values):
                self.expr(k)
                self.store(v, "a value of the map", node)
            return
        if isinstance(node, StructInitNode):
            for e in node.args:
                self.store(e, "a field", node)
            return
        if isinstance(node, CallExprNode):
            if getattr(node, "sem_tagged_union_ctor", None) or getattr(node, "sem_generic_struct", None):
                for e in node.args:
                    self.store(e, "a field", node)
                return
            self.expr(node.callee)
            self.arguments(node)
            return
        for key, value in list(vars(node).items()):
            if not key.startswith("sem_") and key != "expected_type" and isinstance(value, (ASTNode, list, tuple)):
                self.expr(value)

    def call(self, node):
        name = node.name
        if getattr(node, "sem_field_args", None) is not None or getattr(node, "sem_tagged_union_ctor", None):
            for e in node.args:
                self.store(e, "a field", node)
            return
        info = self.check.functions.get(name)
        builtin = BUILTINS.get(name) if info is None else None
        if not self.danger and (name in ALLOCATORS and builtin is not None or explicit_allocator(node) is not None):
            self.allocator_sites.append(node)
        if builtin is None:
            if not self.danger and isinstance(info, ExternFuncNode) and self.check.extern_needs_danger(node, info):
                self.extern_sites.append(node)
            self.arguments(node)
            return
        if not self.danger and name in RAW:
            self.raw_sites.append(node)
        if name == "free" and node.args:
            target = node.args[0]
            var, whole = root(target)
            if not whole:
                self.expr(target)
            self.add("free" if whole else "free_part", var, node, target)
            self.expr(node.args[1:])
            return
        if name in MUTATORS and node.args:
            first = node.args[0]
            var, _whole = root(first)
            if var is None or not isinstance(first, VarNode):
                self.expr(first)
            else:
                self.note(var, getattr(first, "sem_type", None))
            for i, a in enumerate(node.args[1:], 1):
                if name in ("append", "insert") and i == (1 if name == "append" else 2):
                    self.store(a, "an item", node, target=first)
                else:
                    self.expr(a)
            self.add("mutate", var, node, first)
            return
        if name == "new" and node.args:
            self.store(node.args[0], "a slot", node, target=node)
            self.expr(node.args[1:])
            return
        self.expr(node.args)

    def arguments(self, node):
        lent, taken = [], self.check.taken(node)
        for k, a in enumerate(node.args):
            if k in taken:
                self.store(a, "what a function takes", node)
            elif isinstance(a, RefNode):
                if not isinstance(a.place_expr, VarNode):
                    self.expr(a.place_expr)
                lent.append(a)
            else:
                self.expr(a)
        for a in lent:
            self.add("mutate", root(a)[0], a, a.place_expr)
        if lent:
            for e in self.open:
                e.until = self.pos

    def store(self, node, what, into, target=None):
        self.expr(node)
        node.sem_own = "copy"
        t = getattr(node, "sem_type", None)
        var, whole = root(node)
        if var is not None and self.heap(t):
            self.stores.append(Store(self.pos, var, whole, node, what, into, tuple(self.path), t))
        node.sem_own_into = Link(target if target is not None else into)

    def stmt(self, s):
        self.lent_and_read(s)
        self.open = []
        if isinstance(s, DestructureNode):
            self.block(getattr(s, "sem_expanded", None) or [])
            if not getattr(s, "sem_expanded", None):
                self.expr(s.value_expr)         # _ = f(x): النداء يأخذ وسائطه كغيره (0.25.0)
            return
        if isinstance(s, BindNode):
            self.expr(s.value_expr.place_expr)
            self.note(s.var_name, s.value_expr.sem_type)
            if s.body is not None:
                self.branch(s, 0, s.body)
            self.add("assign", s.var_name, s)
            return
        if isinstance(s, IfNilNode):
            s.value_expr.sem_own = "copy"
            self.store(s.value_expr, "a name", s.sem_assign)
            self.branch(s, 0, s.body)
            self.branch(s, 1, [s.sem_assign])
            return
        if isinstance(s, (AssignNode, ConstAssignNode)):
            value = s.value_expr
            self.note(s.var_name, getattr(s, "sem_var_type", None) or getattr(value, "sem_type", None))
            # معامل &: القيمة تُخزَّن عند المستدعي، وتعيش بعد هذه الدالة
            self.store(value, "what the caller lent" if s.var_name in self.refs else "a name", s)
            self.add("assign", s.var_name, s)
            return
        if isinstance(s, IndexAssignNode):
            place = item_of(s)
            self.store(s.value_expr, "an item", s, target=place)
            if not isinstance(s.var_name, str):
                self.expr(s.var_name)
            self.expr(s.index_expr)
            self.add("mutate", root(place)[0], s, place)
            return
        if isinstance(s, SetFieldNode):
            self.store(s.value_expr, "a field", s, target=s.obj_expr)
            self.expr(s.obj_expr)
            self.add("field", root(s.obj_expr)[0], s, s.obj_expr)
            return
        if isinstance(s, AugAssignNode):
            var, whole = root(s.target)
            if not whole:
                self.expr(s.target)
            self.expr(s.value_expr)
            # النوع من القيمة: نص لا يُضاف إليه إلا نص. (واسم الهدف قد يكون رابطين بنوعين)
            self.add("grow_str" if getattr(s.value_expr, "sem_type", None) == "str" else "number", var, s, s.target)
            return
        if isinstance(s, DerefAssignNode):
            self.store(s.value_expr, "a slot", s, target=s.target)
            self.expr(s.target)
            self.add("mutate", root(s.target)[0], s, s.target)
            return
        if isinstance(s, ReturnNode):
            if s.value_expr is not None:
                self.store(s.value_expr, "the caller", s)
            if s.error_expr is not None:
                self.store(s.error_expr, "the caller", s)       # الخطأ يخرج بنصه
            return
        if isinstance(s, UnsafeBlockNode):
            self.danger += 1
            self.block(s.body)
            self.danger -= 1
            return
        if isinstance(s, IfErrNode):
            s.call.sem_own = "copy"
            self.expr(s.call)
            self.note("err", "error")
            self.branch(s, 0, s.body)
            self.branch(s, 1, [a for _part, a in s.sem_expanded if a is not None])
            return
        if isinstance(s, IfNode):
            self.expr(s.condition)
            self.branch(s, 0, s.body)
            self.branch(s, 1, s.else_body if isinstance(s.else_body, list) else [s.else_body])
            return
        if isinstance(s, SwitchNode):
            self.expr(s.expr)
            for k, case in enumerate(s.cases):
                self.expr([p for p in case.patterns if not isinstance(p, TaggedUnionPatternNode)])
                for name, t in getattr(case, "sem_tu_bindings", None) or []:
                    self.note(name, t)
                    self.bindings.append((name, root(s.expr)[0], self.tick(), case))
                start = self.pos
                self.branch(s, k, case.body)
                self.parts += [(name, t, case, start, self.pos) for name, t in getattr(case, "sem_tu_bindings", None) or []]
            return
        if isinstance(s, WhileNode):
            self.loop(s, lambda: (self.expr(s.condition), self.block(s.body)))
            return
        if isinstance(s, ForInNode):
            first = len(self.events)
            self.expr(s.iterable_expr)
            read = [e for e in self.events[first:] if e.kind == "read"]
            var, _ = root(s.iterable_expr)
            t = getattr(s.iterable_expr, "sem_type", None)
            start = self.pos

            def body():
                if lang_types.is_slots(t):
                    self.note(s.item_name, s.sem_item_type)
                elif isinstance(t, tuple) and t[0] in ("list", "array", "dict", "slice"):
                    self.note(s.item_name, "int" if getattr(s, "sem_counted", False) else t[1])
                self.add("assign", s.item_name, s)
                if s.value_name is not None:
                    self.note(s.value_name, getattr(s, "sem_value_type", None))
                    self.add("assign", s.value_name, s)
                self.block(s.body)
            self.loop(s, body)
            self.items.append((s, start, self.pos))
            if var is not None:
                for e in read:
                    e.until = max(e.until, self.pos)        # الحلقة تقرأ ما تمرّ عليه حتى آخرها: اسم ثانٍ له يعيش مثلها (0.21.2)
            self.parts.append((s.item_name, getattr(s, "sem_item_type", None) or self.types.get(s.item_name), s, start, self.pos))
            if s.value_name is not None:
                self.parts.append((s.value_name, getattr(s, "sem_value_type", None), s, start, self.pos))
            if var is not None and self.heap(t):
                self.iterations.append((var, s, start, self.pos, t))
            return
        if isinstance(s, DeferNode):
            before = len(self.events)
            self.stmt(s.stmt)
            for e in self.events[before:]:
                if e.kind in CHANGES and e.kind != "free":
                    self.late.append(e)     # يتغير الاسم عند نهاية الكتلة، لا هنا
                e.kind = {"free": "defer_free", "read": "defer_read", "assign": "defer_write"}.get(e.kind, e.kind)
            return
        if isinstance(s, (BreakNode, ContinueNode)):
            self.jumps.append(self.tick())
            return
        if isinstance(s, (StructDefNode, EnumDefNode)):
            return
        self.expr(s)

    def loop(self, s, run):
        self.path.append(id(s))
        start = self.tick()
        run()
        self.spans[id(s)] = (start, self.tick())
        self.path.pop()

    def branch(self, s, k, body):
        """فرع: مساره (الجملة، رقمه)، فيُعرف أن ما في فرعين من جملة واحدة لا يجتمعان."""
        self.path.append((id(s), k))
        self.block(body)
        self.path.pop()

    def lent_and_read(self, s):
        """
        موضع يُعار بـ& ويُقرأ في الجملة نفسها خارجه: ما يُقرأ يتوقف على ترتيب التقييم، وقد يكون حُرّر. وموضعان يُعاران لنداء واحد: الدالة تراهما
        شيئين. فإن كانا عنصرين من قائمة واحدة، لا يُعرف أهما واحد، فُحص ذلك وقت التشغيل (sem_apart)؛ وإن كان أحدهما في الآخر رُفضا.
        """
        lent, reads = [], []

        def read(node, call=None, position=None):
            reads.append((root(node)[0] if not isinstance(node, str) else node, node, call, position))

        def walk(node, call=None, position=None):
            if isinstance(node, (list, tuple)):
                for x in node:
                    walk(x, call)
                return
            if not isinstance(node, ASTNode) or isinstance(node, TypeExpr):
                return
            if isinstance(node, RefNode):
                lent.append((root(node)[0], node, call, position))
                walk(indexes(node.place_expr), call)
                return
            if node is not s and isinstance(node, (FuncCallNode, CallExprNode, GetFieldNode, IndexNode, BinaryOpNode)) \
                    and isinstance(getattr(node, "sem_type", None), str) and node.sem_type != "str" and not lends(node):
                # عدد أو منطقي حُسب كله (b.today، len(q)): قيمته في اليد قبل النداء. والهيكل والمصفوفة يُمرَّران بموضعهما، فلا
                return
            if call is not None and self.stands_alone(node):
                return                  # tell(&world, unit.name + "..."): حُسب كله قبل النداء، ولا يشير إلى ما قُرئ منه
            if isinstance(node, (FuncCallNode, CallExprNode)):
                for k, a in enumerate(node.args):
                    walk(a, node, k)
                if isinstance(node, CallExprNode):
                    walk(node.callee, node)
                return
            if isinstance(node, ListPartNode):
                read(node.base, call)
            if is_place(node):
                name = root(node)[0]
                base = node
                while isinstance(base, (GetFieldNode, IndexNode)) and not isinstance(getattr(base, "var_name", None), str):
                    base = base.obj_expr if isinstance(base, GetFieldNode) else base.var_name
                if name is not None and (isinstance(base, IndexNode) or self.heap(getattr(base, "sem_type", None)) or name in self.near):
                    read(node, call, position)
                walk(indexes(node), call)
                return
            for key, value in vars(node).items():
                if not key.startswith("sem_") and isinstance(value, (ASTNode, list, tuple)):
                    walk(value, call)
        header = {IfNode: ("condition",), WhileNode: ("condition",), ForInNode: ("iterable_expr",), SwitchNode: ("expr",),
                  UnsafeBlockNode: (), DestructureNode: ("value_expr",), IfErrNode: ("call",), IfNilNode: ("value_expr",)}.get(type(s))
        if isinstance(s, BindNode):
            walk(indexes(s.value_expr.place_expr))      # الاسم نفسه ليس إعارة: ما يبقيه صالحاً في lifetime.py
            if lent:
                read(s.value_expr.place_expr)
        else:
            walk([getattr(s, k) for k in header] if header is not None else s)
        if isinstance(s, IndexAssignNode):          # الموضع يُحسب مع الفهرس: boxes[0].m[grow(&boxes)] = 9
            read(s.var_name)
        if isinstance(s, AugAssignNode) and (self.heap(getattr(s.value_expr, "sem_type", None)) or self.heap(self.types.get(root(s.target)[0]))):
            read(s.target)                          # x += f(&x): القيمة القديمة تُقرأ، وقد حُرّرت
        self.changed_parts += changed_parts(s)
        for k, (name, node, call, position) in enumerate(lent):
            if name is None:
                continue
            # عدد يُعار لنداءين متتابعين لا خطر فيه؛ ولنداء واحد مرتين مكان باسمين
            held = self.heap(getattr(node, "sem_type", None))
            for _n, other, its_call, its_position in lent[:k]:
                if its_call is call:
                    self.two_places(node, name, other, call, position, its_position)
                elif held and self.touch(node, other):
                    self.overlaps.append((node, name))
            for _n, other, its_call, its_position in reads:
                if its_call is call and call is not None and its_position is not None and isinstance(getattr(other, "sem_type", None), tuple) \
                        and other.sem_type[0] == "struct" and not any(isinstance(x, (FuncCallNode, CallExprNode)) for a in call.args for x in inside(a)):
                    self.two_places(node, name, other, call, position, its_position)
                elif self.touch(node, other):
                    self.overlaps.append((node, name))

    def stands_alone(self, node):
        """وسيط قيمته جديدة (نص مدموج، أو ناتج دالة، أو هيكل بُني): لا يُرى فيها ما يغيّره النداء بعدها. إلا أن يُعير هو أو يغيّر شيئاً وهو يُحسب."""
        fresh = isinstance(node, (BinaryOpNode, StructInitNode)) or isinstance(node, (FuncCallNode, CallExprNode)) and not (
            isinstance(node, FuncCallNode) and node.name in VIEWS and node.name not in self.check.functions)
        return fresh and not lends(node) and not any(isinstance(x, FuncCallNode) and x.name in MUTATORS and x.name not in self.check.functions for x in inside(node))

    def touch(self, a, b):
        mine, theirs = self.paths(a), self.paths(b)
        if not mine or not theirs:              # وراء مؤشر (danger): الاسم وحده يُعرف
            return root(a)[0] == (b if isinstance(b, str) else root(b)[0])
        return any(meet(x, y) is not None for x in mine for y in theirs)

    def two_places(self, node, name, other, call, position, its_position):
        """موضعان في نداء واحد: أحدهما على الأقل يُعار."""
        if not self.paths(node) or not self.paths(other):
            if self.touch(node, other):
                self.overlaps.append((node, name))
            return
        for x in self.paths(node):
            for y in self.paths(other):
                how = meet(x, y)
                if how is None:
                    continue
                if how != "same" or surely_same(x, y) and not isinstance(other, RefNode):
                    self.overlaps.append((node, name))
                elif surely_same(x, y) or "..." not in self.check.text(place_of(node)) == self.check.text(place_of(other)):
                    self.twice.append((node, self.check.text(place_of(node))))
                else:
                    call.sem_apart = getattr(call, "sem_apart", frozenset()) | {(its_position, position)}

    # ------------------------------------------------------------- أسئلة عن الاسم

    def of(self, var, *kinds):
        found = self.by_name.get(var, ())
        return [e for e in found if e.kind in kinds] if kinds else list(found)

    @staticmethod
    def sure(event, path):
        """حدث في كتلة تحيط بالموضع: لا يُتخطّى بفرع ولا بحلقة لم تدُر."""
        return event.path == path[:len(event.path)]


class OwnershipCheck:
    def __init__(self, analyzer):
        self.an, self.table = analyzer, layouts(analyzer)
        self.functions, self.seen, self.name_types = {}, set(), None
        self.returns_manual = set()     # دوال ترجع ما بنته بمخصص صريح

    # ------------------------------------------------------------- الأخطاء

    def refuse(self, kind, node, name, **parts):
        key = (self.an.module.key if self.an.module is not None else None, kind, getattr(node, "line", 0), name)
        if key in self.seen or kind == "stale" and any(k[:3] == (key[0], other, key[2]) for k in self.seen for other in ("overlap", "twice_lent")):
            return                      # ما أُعير مرتين في الجملة رُفض: لا يُقال فوقه إن الاسم لم يعد صالحاً
        self.seen.add(key)
        message, hint, length = getattr(self, "say_" + kind)(name, **parts)
        column = getattr(node, "column", None)
        if isinstance(node, (GetFieldNode, IndexNode)):
            start = node
            while isinstance(start, (GetFieldNode, IndexNode)) and not isinstance(getattr(start, "var_name", None), str):
                start = start.obj_expr if isinstance(start, GetFieldNode) else start.var_name
            column = max(1, start.column - len(start.var_name)) if isinstance(start, IndexNode) else getattr(start, "column", column)
        self.an.report(message, node, hint=hint, length=length, column=column)

    def say_used(self, name, how=None, line=0, again=False):
        if again:
            done, fix = ("freed", "move the free below the loop") if how == "free" else (f"moved to {how}", f"write copy({getattr(how, 'part', name)}) there")
            return f"'{name}' is {done} on line {line}, so the next round of this loop may find it empty. {fix}", None, len(name)
        if how == "free":
            return (f"'{name}' is used after it was freed on line {line}. move the free below this line", None, len(name))
        return (f"'{name}' is used after it moved to {how} on line {line}. write copy({getattr(how, 'part', name)}) on that line", None, len(name))

    def say_twice(self, name, how=None, line=0):
        return f"'{name}' is freed twice: also on line {line}. remove one of them", None, len("free")

    def say_free_moved(self, name, how=None, line=0):
        return f"'{name}' moved to {how} on line {line}, which owns it now. remove this free", None, len("free")

    def say_part(self, name, shown=None):
        return f"'{shown}' stays in '{name}'. take a copy: copy({shown})", None, len(name)

    def say_not_yours(self, name, shown=None, why=None, owner=None):
        whose = "the caller" if why == "param" else f"'{owner}'" if owner else "its loop"
        hint = f"or let the function take it over: write the parameter  {name} take ...  and the caller gives it up." if why == "param" and shown == name else None
        return f"'{shown}' belongs to {whose}. take a copy: copy({shown})", hint, len(name)

    def say_item(self, name, owner=None):
        where = f"change it in its place, in '{owner}'" if owner else "take a copy first"
        return f"'{name}' is only read here: it is a part of {repr(owner) if owner else 'another value'}. {where}", None, len(name)

    def say_changes(self, name, why=None, line=0, free=False, held=None, place=None):
        held, root_name, name = held or name, name, place or name
        if name.startswith(held):
            name = held                     # q[0] = 1 وq.n = 1 والحلقة على q: هي التي تتغير
        if free:
            return (f"'{name}' is freed while a {why} reads it (line {line}). move the free below the {why}, or remove it",
                    None, len("free"))
        it = "it" if held == name else f"'{held}'"
        user = f"a loop goes over {it}" if why == "loop" else f"a match reads {it}"
        return (f"'{name}' changes while {user} (line {line}). change it after that, or go over copy({held})" if why == "loop" else
                f"'{name}' changes while {user} (line {line}). change it after that", None, len(root_name))

    def say_free_plain(self, name):
        return f"'{name}' is freed by itself. remove this line", None, len("free")

    def say_free_borrowed(self, name, why=None):
        whose = "the caller" if why == "param" else "another value"
        return f"'{name}' belongs to {whose}, which frees it. remove this line", None, len("free")

    def say_free_part(self, name, shown=None):
        return f"'{shown}' is freed with '{name}'. remove this line, or free '{name}'", None, len("free")

    def say_after_loop(self, name, **_):
        return (f"'{name}' belongs to its loop and cannot be used after it",
                f"keep it in a name of your own inside the loop:  last = {name}", len(name))

    def say_overlap(self, name, **_):
        return (f"'{name}' is lent with '&' and used again in the same statement",
                "the function may change it before or after it is read. split the statement in two.", len(name))

    def say_twice_lent(self, name, shown=None):
        return f"'{shown}' is given twice to one call, which works on two things", "give it two different ones.", len(name)

    def say_stale(self, name, what=None, line=0, again=False, place=None):
        when = f"changes on line {line}, and the next round of this loop comes back here" if again else f"changed on line {line}"
        return (f"'{name}' names a place in '{what}', which {when}: what was there may have moved or gone",
                f"take the name again after that line:  {name} = &{place}   or change '{what}' after the last use of '{name}'.", len(name))

    def say_place_and_part(self, name):
        return (f"'{name}' is also the name of a loop or a match in this function, and here it names a place", "take a new name for the place.", len(name))

    def say_place_of_part(self, name, owner=None):
        return (f"'{name}' belongs to its loop or its match, and no name is given to a place in it",
                f"take the place from '{owner}' itself." if owner else "use it by its own name.", len(name))

    def say_part_changes(self, name, **_):
        return (f"'{name}' changes in a statement that is reading a part of it", "do one of the two on a line before.", len(name))

    def say_danger(self, name, what=None, more=0):
        return (f"{what} only inside 'danger'",
                (f"there are {more} more places like it in this function. " if more else "") + "the compiler cannot prove when such memory ends. put the lines in a  danger:  block, or use a list with "
                "indexes in place of pointers. scripts/migrate_0_21.py wraps a function for you.", len(name) if name else 1)

    def taken(self, call):
        """أرقام الوسائط التي تنتقل إلى الدالة المنادَاة: معاملاتها المكتوبة take (0.25.0)."""
        info = self.functions.get(call.name) if isinstance(call, FuncCallNode) else None
        marked = getattr(info, "take_params", None)
        return frozenset(k for k, (n, _t) in enumerate(info.params) if n in marked) if marked else frozenset()

    def extern_needs_danger(self, call, info):
        """نداء C يأخذ نصاً أو مؤشراً: قد تحتفظ به بعد رجوعها، ولا يرى المجمّع ذلك (قرار المالك 3)."""
        for a in call.args:
            t = getattr(a, "sem_type", None)
            if t == "str" or is_raw(t) or t in ("rawptr",) or (isinstance(t, tuple) and t and t[0] in ("ptr", "func", "opt")):
                return True
        return any(str(t) in ("str", "str?", "raw_pointer", "c_str", "owned_str") or getattr(t, "base", "") == "pointer"
                   for _n, t in info.params)

    # ------------------------------------------------------------- التشغيل

    def run(self, program, nodes):
        modules = program.modules if program is not None else [None]
        for m in modules:
            for n in (m.nodes if m is not None else nodes):
                if isinstance(n, (FuncDefNode, ExternFuncNode)):
                    self.functions[n.name] = n
        bodies = []
        for info in self.an.function_infos:
            node = info["node"]
            if not isinstance(node, FuncDefNode):
                continue
            self.an.enter_module(info.get("module"))
            for body in node.instances.values():
                if isinstance(body, list):
                    bodies.append((info.get("module"), Body(self, node, body)))
        self.find_manual([b for _m, b in bodies])
        before = len(self.an.errors)
        for module, body in bodies:
            self.an.enter_module(module)
            self.check(body)
        if len(self.an.errors) == before:
            for _module, body in bodies:
                self.decide(body)
        for m in modules:
            for n in (m.nodes if m is not None else nodes):
                self.mark_top(n)

    @staticmethod
    def mark_top(n):
        """ثابت الملف وقيم الحقول الافتراضية: تُملك حيث توضع. وقيمة الثابت تعيش مع البرنامج."""
        if isinstance(n, ConstAssignNode):
            n.value_expr.sem_own = "copy"
        mark_inner(n)

    def check(self, f):
        from .lifetime import Lifetime
        self.check_danger(f)
        self.check_loops(f)
        Lifetime(self, f).run()

    def heap(self, t):
        return holds(self.table, t, HEAP)

    def dynamic(self, t):
        """قيمة فيها dynlist أو dynmap: لها مالك واحد، وتُحرَّر بـ free."""
        return holds_dynamic(self.table, t)

    def check_danger(self, f):
        # المكتبة القياسية تُفحص كغيرها: ما فيها من مؤشرات داخل danger
        for sites, what in ((f.raw_sites, None), (f.allocator_sites, "an allocator is used"), (f.extern_sites, "extern")):
            if not sites:
                continue
            node = sites[0]
            name = getattr(node, "name", None) if isinstance(node, (VarNode, FuncCallNode)) else None
            if what is None:
                shown = f"'{name}' works with pointers, and is" if isinstance(node, FuncCallNode) and name in RAW else \
                    f"'{name}' is a pointer or a slice, used" if name else "a pointer or a slice is used"
            elif what == "extern":
                shown = f"'{name.rsplit('.', 1)[-1]}' is a C function that takes a text or a pointer, and is called"
            else:
                shown = f"'{name}' takes or makes an allocator, and is used" if name else what
            self.refuse("danger", node, name or "", what=shown, more=len({(n.line, n.column) for n in sites}) - 1)

    def text(self, node):
        """الموضع كما كُتب: q، q[...]، p.name."""
        if isinstance(node, VarNode):
            return node.name
        if isinstance(node, GetFieldNode):
            return self.text(node.obj_expr) + (f"[{node.field_name}]" if node.field_name.isdigit() else f".{node.field_name}")
        if is_deref(node):
            return f"deref({self.text(node.args[0])})"
        if isinstance(node, IndexNode):
            base = node.var_name if isinstance(node.var_name, str) else self.text(node.var_name)
            index = node.index_expr
            shown = (index.name if isinstance(index, VarNode) else str(getattr(index, "value", "...")) if not isinstance(
                getattr(index, "value", None), str) else f'"{index.value}"')
            return f"{base}[{shown}]"
        return "..."

    def check_loops(self, f):
        """متغير الحلقة لها وحدها؛ وما يُعار بـ& لا يُقرأ في جملته. (وما بقي من قواعد الحلقات والنقل في lifetime.py)"""
        for node, _start, end in f.items:
            for name in node.names():
                for e in f.of(name, *USES):
                    if e.pos > end and not any(end < a.pos < e.pos and f.sure(a, e.path) for a in f.of(name, "assign")):
                        self.refuse("after_loop", e.node, name)
                        break
        for node, var in f.overlaps:
            self.refuse("overlap", node, var)
        for node, var in f.changed_parts:
            self.refuse("part_changes", node, var)
        other_uses = {n for s, _a, _b in f.items for n in s.names()} | {b[0] for b in f.bindings}
        for node in everything(f.body) if f.places else ():
            if isinstance(node, BindNode) and node.var_name in other_uses:
                self.refuse("place_and_part", node, node.var_name)
        for node, shown in f.twice:
            self.refuse("twice_lent", node, root(node)[0], shown=shown)

    # ------------------------------------------------------------- ما بُني بمخصص صريح

    def is_manual(self, f, node):
        """قيمة بُنيت بمخصص صريح، أو فيها ما بُني به: يديرها كاتبها (داخل danger)."""
        if isinstance(node, TryNode):
            return self.is_manual(f, node.call)
        if isinstance(node, ReadyNode):
            return node.origin is not None and self.is_manual(f, node.origin.node)
        if isinstance(node, FuncCallNode):
            if getattr(node, "sem_field_args", None) is not None or getattr(node, "sem_tagged_union_ctor", None):
                return any(self.is_manual(f, a) for a in node.args)
            if explicit_allocator(node) is None:
                return False
            return node.name not in self.functions or node.name in self.returns_manual or \
                isinstance(self.functions[node.name], ExternFuncNode)
        if isinstance(node, CallExprNode):
            if getattr(node, "sem_tagged_union_ctor", None) or getattr(node, "sem_generic_struct", None):
                return any(self.is_manual(f, a) for a in node.args)
            return explicit_allocator(node) is not None
        if isinstance(node, (ListNode, ArrayNode, TupleNode)):
            return any(self.is_manual(f, a) for a in node.elements)
        if isinstance(node, DictNode):
            return any(self.is_manual(f, a) for a in node.values)
        name, _whole = root(node) if is_place(node) else (None, False)
        return name is not None and name in f.manual

    def into_manual(self, f, node):
        """هل يوضع في مكان يديره كاتبه: عنصر في حاوية بُنيت بمخصص، أو new(..., a)، أو إرجاع من دالة ترجع كذلك؟"""
        link = getattr(node, "sem_own_into", None)
        target = link.node if link is not None else None
        if isinstance(target, FuncCallNode) and target.name == "new":
            return explicit_allocator(target) is not None
        if isinstance(target, ReturnNode):
            return self.is_manual(f, node)
        if isinstance(target, (AssignNode, ConstAssignNode)):
            return target.var_name in f.manual
        if isinstance(target, (ListNode, ArrayNode, TupleNode, DictNode, StructInitNode, CallExprNode, FuncCallNode)):
            return self.is_manual(f, target)
        name = root(target)[0] if target is not None and is_place(target) else None
        return name is not None and name in f.manual

    def find_manual(self, bodies):
        """نقطة ثابتة: الأسماء اليدوية في كل دالة، والدوال التي ترجعها."""
        def assigns(f):
            stack = list(f.body)
            while stack:
                n = stack.pop()
                if isinstance(n, (list, tuple)):
                    stack.extend(n)
                elif isinstance(n, ASTNode) and not isinstance(n, TypeExpr):
                    if isinstance(n, (AssignNode, ReturnNode)):
                        yield n
                    stack.extend(v for k, v in vars(n).items() if isinstance(v, (ASTNode, list, tuple))
                                 and (not k.startswith("sem_") or k == "sem_expanded"))
        work = [(f, list(assigns(f))) for f in bodies]
        changed = True
        while changed:
            changed = False
            for f, nodes in work:
                for n in nodes:
                    value = n.value_expr.place_expr if isinstance(n, BindNode) else n.value_expr
                    if value is None or not f.heap(getattr(value, "sem_type", None)) or not self.is_manual(f, value):
                        continue
                    if isinstance(n, ReturnNode):
                        if f.node.name not in self.returns_manual:
                            self.returns_manual.add(f.node.name)
                            changed = True
                    elif n.var_name not in f.manual:
                        f.manual.add(n.var_name)
                        changed = True

    # ------------------------------------------------------------- القرار للمولّد

    def decide(self, f):
        """
        لكل قيمة توضع حيث تُملك: الديناميكي ينقله lifetime.py. والنص والثابت مالك آخر بعدّاده (copy)، إلا متغيراً يُرجَع كله فيُنقل.
        لا «اسم للقراءة» ولا نقل يُستنتج من آخر استعمال: كلفتهما زيادة عدّاد، وخطأ في استنتاجهما وصول باطل (كان في 0.21).
        """
        for s in f.stores:
            if s.whole and s.what == "the caller" and s.var not in f.places and getattr(s.node, "sem_own", None) == "copy" and s.var not in f.params \
                    and not s.var.startswith(HIDDEN) and s.var not in f.manual and f.of(s.var, "assign") \
                    and not any(isinstance(e.node, ForInNode) for e in f.of(s.var, "assign")) and not f.of(s.var, "defer_read") \
                    and s.var not in {b[0] for b in f.bindings} and not getattr(s.node, "sem_unwrap", False):
                s.node.sem_own = "move"
        for s in f.stores:
            if s.type == "str" and not s.whole and s.what == "a name" and isinstance(s.into, AssignNode) and getattr(s.node, "sem_own", None) == "copy" \
                    and self.only_read(f, s):
                s.node.sem_own = "name"
                s.into.sem_own_name = True
        for name, t, node, start, end in f.parts:
            # متغير حلقة أو رابط match من نوع ثابت يُكتب عليه في جسمه: يأخذ نسخته في كل دورة، فلا يُحرَّر ما في الأصل (0.21.2)
            if f.heap(t) and name not in f.manual and any(start < e.pos <= end and replaces(f, e) for e in f.of(name)):
                node.sem_own_parts = getattr(node, "sem_own_parts", frozenset()) | {name}
        for node, start, end in f.items:
            # loop unit in units على Slots: لا يتغير ما فيها أثناء الحلقة، فما لا يُكتب على اسمه يُقرأ في مكانه بلا نسخ
            name = node.value_name or node.item_name
            node.sem_in_place = lang_types.is_slots(getattr(node.iterable_expr, "sem_type", None)) and not any(
                start < e.pos <= end and e.kind not in ("read", "defer_read") and e.node is not node for e in f.of(name))
        for var, node, start, end, t in f.iterations:
            if t == "str" and (var in f.near or any(start < e.pos <= end for e in f.of(var, *CHANGES))):
                node.sem_hold = True        # الحلقة على نص يُسنَد إلى اسمه في جسمها: تمسك نسختها
        self.mark_manual(f)

    @staticmethod
    def only_read(f, s):
        """
        n = names[z]: نص من موضع في متغير، لا يُكتب على n، وآخر قراءة له قبل أي شيء يمسّ ذلك المتغير: يكفي اسم بلا عدّاد. قاعدة ضيقة
        قصداً (لا سلسلة أسماء، ولا danger، ولا إرجاع، ولا closure)؛ وما عداها يُعدّ.
        """
        x, owner = s.into.var_name, s.var
        if x in f.near or owner in f.near:
            return False                        # يتغير باسم آخر لا تُرى كتابته هنا
        borrowed = {b[0] for b in f.bindings} | {n for node, _a, _b in f.items for n in node.names()}
        if f.raw_sites or f.allocator_sites or f.manual or owner in borrowed or x in borrowed or x in f.params or owner.startswith(HIDDEN) \
                or not f.of(owner, "assign") and owner not in f.params or getattr(s.node, "sem_unwrap", False):
            return False
        events = f.of(x)
        if any(e.kind not in ("assign", "read") for e in events) or len(f.of(x, "assign")) != 1:
            return False
        made = f.of(x, "assign")[0]
        if any(e.kind == "read" and (e.pos < made.pos or e.path[:len(made.path)] != made.path) for e in events):
            return False                        # يُقرأ قبلها (في دورة تالية)، أو خارج كتلتها
        end = max([e.until for e in events] + [e.pos for e in events]
                  + [f.spans[x][1] for e in events for x in e.path[len(made.path):] if x in f.spans])
        return not any(s.pos <= e.pos <= end for e in f.of(owner, *CHANGES)) and not any(
            o.whole and (o.var == owner and s.pos <= o.pos <= end or o.var == x and o.what == "the caller") for o in f.stores)

    def mark_manual(self, f):
        """علامات ما يديره كاتبه: لا يُسجَّل للتحرير التلقائي، ولا يُشارَك."""
        stack, handed = list(f.body), set()
        while stack:
            n = stack.pop()
            if isinstance(n, (list, tuple)):
                stack.extend(n)
                continue
            if not isinstance(n, ASTNode) or isinstance(n, TypeExpr):
                continue
            if isinstance(n, StructDefNode):
                mark_inner(n)
            if isinstance(n, (TryNode, IfErrNode)):
                handed.add(id(n.call))          # ما بعد فحص الخطأ (TryNode أو ReadyNode) يحمل القرار، لا النداء
            if isinstance(n, AssignNode) and n.var_name in f.manual:
                n.sem_own_manual = True
            place = (n.args[0] if isinstance(n, FuncCallNode) and n.name in ("free", "remove", "append", "insert") and n.args else
                     n.obj_expr if isinstance(n, SetFieldNode) else n.target if isinstance(n, AugAssignNode) else
                     IndexNode(n.var_name, n.index_expr) if isinstance(n, IndexAssignNode) else None)
            if place is not None and self.is_manual(f, place):
                n.sem_own_manual = True         # كما كان قبل 0.21: ما يُستبدل أو يُحذف منها يحرّره كاتبها
                if isinstance(n, FuncCallNode) and n.name == "remove" and getattr(n, "sem_own", None) is None:
                    n.sem_own = "manual"
            if getattr(n, "sem_own", None) is not None:
                source, target = self.is_manual(f, n), self.into_manual(f, n)
                if target:
                    # من الافتراضي إلى حاوية بمخصص صريح: نسخة من مخصصها، فتعود معها
                    n.sem_own = "manual" if source else "copy" if is_place(n) else "into"
                    n.sem_own_manual_target = True
                elif source:
                    n.sem_own = "manual" if id(n) in handed else "detach"        # يخرج إلى مالك: نسخة من الافتراضي
            stack.extend(v for k, v in vars(n).items() if isinstance(v, (ASTNode, list, tuple)) and k != "sem_own_into"
                         and (not k.startswith("sem_") or k == "sem_expanded"))


def mark_inner(node):
    """تعابير خارج الدوال (ثوابت، وقيم حقول افتراضية): كل عنصر وحقل فيها يُملك."""
    if isinstance(node, (list, tuple)):
        for x in node:
            mark_inner(x)
        return
    if not isinstance(node, ASTNode) or isinstance(node, (TypeExpr, FuncDefNode)):
        return
    inside = []
    if isinstance(node, StructFieldNode) and node.default is not None:
        inside = [node.default]
    elif isinstance(node, (ListNode, ArrayNode, TupleNode)):
        inside = node.elements
    elif isinstance(node, DictNode):
        inside = node.values
    elif isinstance(node, StructInitNode) or getattr(node, "sem_field_args", None) is not None \
            or getattr(node, "sem_tagged_union_ctor", None) or getattr(node, "sem_generic_struct", None):
        inside = node.args
    for x in inside:
        if getattr(x, "sem_own", None) is None:
            x.sem_own = "copy"
    for key, value in list(vars(node).items()):
        if not key.startswith("sem_") and isinstance(value, (ASTNode, list, tuple)):
            mark_inner(value)
