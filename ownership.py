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
    ValuePartNode, ErrorPartNode, BinaryOpNode,
)
from .builtin_funcs import BUILTINS

HEAP = ("str", "list", "dict")
CONTAINERS = ("list", "dict")
# مدمجات ناتجها قد يكون عرضاً على وسيطها، فلا تستهلكه
VIEWS = frozenset({"sub", "trim", "byte_slice", "from_c_str", "str"})
MUTATORS = frozenset({"append", "insert", "remove", "sort", "sort_by", "reverse"})
# ما لا يُضمن خارج danger: المؤشرات والكتل، والمخصصات
RAW = frozenset({"new", "deref", "alloc", "alloc_raw", "try_alloc", "raw_slice", "slice", "convert", "c_str", "from_c_str", "bytes",
                 "chunk"})
ALLOCATORS = frozenset({"arena", "tracker", "fixed_buffer", "reset"})
CHANGES = ("mutate", "field", "free", "late_free", "grow_str", "free_part", "assign", "number")
USES = ("read", "mutate", "field", "free", "grow_str", "number", "free_part", "defer_free", "defer_read")
DANGER_RULE = True               # المؤشرات والمخصصات داخل danger: مع التحرير التلقائي
HIDDEN = "·"                    # أسماء يصنعها المجمّع لتفكيك «value, err = f()» و«a, b = f()»


def layouts(analyzer):
    return analyzer.struct_table


def holds(table, t, kinds, seen=()):
    """هل في قيمة من هذا النوع أحد هذه الأصناف (نص، قائمة، قاموس، مؤشر...)؟"""
    if t == "str":
        return "str" in kinds
    if not isinstance(t, tuple) or not t:
        return False
    if t[0] in kinds:
        return True
    if t[0] in ("list", "dict", "opt", "fallible", "array"):
        return any(holds(table, x, kinds, seen) for x in t[1:])
    if t[0] == "struct" and t[1] not in seen:
        layout = table.get(t[1])
        return bool(layout) and any(holds(table, x, kinds, seen + (t[1],)) for x in layout[1])
    if t[0] == "enum" and lang_types.is_tagged_union(t[1]) and t[1] not in seen:
        return any(holds(table, ft, kinds, seen + (t[1],)) for p in lang_types.ENUM_INFO[t[1]]["payloads"] for _n, ft in p)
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
        elif isinstance(node, RefNode):
            node, whole = node.place_expr, isinstance(node.place_expr, VarNode)
        elif is_deref(node):
            node = node.args[0]
        else:
            return None, False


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
        if isinstance(t, tuple) and t[0] in ("list", "dict", "ptr", "slice"):
            return False
    return not is_deref(node)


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
        self.params = {n for n, _t in node.params}
        self.refs = set(getattr(node, "ref_params", ()) or ())
        self.events, self.stores, self.iterations, self.items, self.bindings, self.overlaps = [], [], [], [], [], []
        self.spans, self.path, self.types = {}, [], {}
        self.by_name = {}
        self.pos = 0
        self.danger = 1 if getattr(node, "unsafe", False) else 0
        self.raw_sites, self.allocator_sites, self.extern_sites = [], [], []
        self.borrowed_names = set()     # أسماء للقراءة لا تملك (decide)
        self.late = []                  # ما تغيّره closure
        self.exits = []                 # كتل آخرها return أو stop: (مسارها، نهايتها، أهو return؟)
        self.jumps = []                 # مواضع stop وskip
        self.open = []                  # ما قرأته الجملة الجارية ولم يُستهلك بعد
        self.manual = set()             # أسماء بُنيت قيمتها بمخصص صريح
        self.parts = []                 # (الاسم، نوعه، حلقته أو حالة match التي تربطه، أول جسمها، آخره)
        self.block(body)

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
        if stmts and isinstance(stmts[-1], (ReturnNode, BreakNode)):
            self.exits.append((path, self.pos, isinstance(stmts[-1], ReturnNode)))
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
        lent = []
        for a in node.args:
            if isinstance(a, RefNode):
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
            return
        if isinstance(s, (AssignNode, ConstAssignNode)):
            value = s.value_expr
            self.note(s.var_name, getattr(s, "sem_var_type", None) or getattr(value, "sem_type", None))
            # معامل &: القيمة تُخزَّن عند المستدعي، وتعيش بعد هذه الدالة
            self.store(value, "what the caller lent" if s.var_name in self.refs else "a name", s)
            self.add("assign", s.var_name, s)
            return
        if isinstance(s, IndexAssignNode):
            place = IndexNode(s.var_name, s.index_expr, line=s.line, column=s.column)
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
            self.expr(s.error_expr)
            return
        if isinstance(s, UnsafeBlockNode):
            self.danger += 1
            self.block(s.body)
            self.danger -= 1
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
                if isinstance(t, tuple) and t[0] in ("list", "array", "dict", "slice"):
                    self.note(s.item_name, t[1])
                self.add("assign", s.item_name, s)
                self.block(s.body)
            self.loop(s, body)
            self.items.append((s, start, self.pos))
            if var is not None:
                for e in read:
                    e.until = max(e.until, self.pos)        # الحلقة تقرأ ما تمرّ عليه حتى آخرها: اسم ثانٍ له يعيش مثلها (0.21.2)
            self.parts.append((s.item_name, getattr(s, "sem_item_type", None) or self.types.get(s.item_name), s, start, self.pos))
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
        """اسم يُعار بـ& ويُقرأ في الجملة نفسها خارج موضعه: ما يُقرأ يتوقف على ترتيب التقييم، وقد يكون حُرّر."""
        lent, reads = [], set()

        def walk(node, call=None):
            if isinstance(node, (list, tuple)):
                for x in node:
                    walk(x, call)
                return
            if not isinstance(node, ASTNode) or isinstance(node, TypeExpr):
                return
            if isinstance(node, RefNode):
                lent.append((root(node)[0], node, call))
                return
            if node is not s and isinstance(node, (FuncCallNode, CallExprNode, GetFieldNode, IndexNode, BinaryOpNode)) \
                    and isinstance(getattr(node, "sem_type", None), str) and node.sem_type != "str" and not lends(node):
                # عدد أو منطقي حُسب كله (b.today، len(q)): قيمته في اليد قبل النداء. والهيكل والمصفوفة يُمرَّران بموضعهما، فلا
                return
            if isinstance(node, (FuncCallNode, CallExprNode)):
                call = id(node)
            if is_place(node):
                name = root(node)[0]
                base = node
                while isinstance(base, (GetFieldNode, IndexNode)) and not isinstance(getattr(base, "var_name", None), str):
                    base = base.obj_expr if isinstance(base, GetFieldNode) else base.var_name
                if name is not None and (isinstance(base, IndexNode) or self.heap(getattr(base, "sem_type", None))):
                    reads.add(name)
            for key, value in vars(node).items():
                if not key.startswith("sem_") and isinstance(value, (ASTNode, list, tuple)):
                    walk(value, call)
        header = {IfNode: ("condition",), WhileNode: ("condition",), ForInNode: ("iterable_expr",), SwitchNode: ("expr",),
                  UnsafeBlockNode: (), DestructureNode: ("value_expr",)}.get(type(s))
        walk([getattr(s, k) for k in header] if header is not None else s)
        if isinstance(s, IndexAssignNode):          # الموضع يُحسب مع الفهرس: boxes[0].m[grow(&boxes)] = 9
            reads.add(s.var_name if isinstance(s.var_name, str) else root(s.var_name)[0])
        if isinstance(s, AugAssignNode) and (self.heap(getattr(s.value_expr, "sem_type", None)) or self.heap(self.types.get(root(s.target)[0]))):
            reads.add(root(s.target)[0])            # x += f(&x): القيمة القديمة تُقرأ، وقد حُرّرت
        seen = set()
        for name, node, call in lent:
            # عدد يُعار لنداءين متتابعين لا خطر فيه؛ ولنداء واحد مرتين مكان باسمين
            held = self.heap(getattr(node, "sem_type", None))
            if name is not None and (name in reads or (name, call) in seen or (held and any(n == name for n, _c in seen))):
                self.overlaps.append((node, name))
            seen.add((name, call))

    # ------------------------------------------------------------- أسئلة عن الاسم

    def of(self, var, *kinds):
        found = self.by_name.get(var, ())
        return [e for e in found if e.kind in kinds] if kinds else list(found)

    @staticmethod
    def sure(event, path):
        """حدث في كتلة تحيط بالموضع: لا يُتخطّى بفرع ولا بحلقة لم تدُر."""
        return event.path == path[:len(event.path)]

    @staticmethod
    def exclusive(a, b):
        for x, y in zip(a, b):
            if x != y:
                return isinstance(x, tuple) and isinstance(y, tuple) and x[0] == y[0]
        return False

    def loops_of(self, path):
        return [x for x in path if x in self.spans]

    def used_after(self, var, pos, path):
        """هل يُستعمل الاسم بعد الموضع، أو في دورة تالية من حلقة لم يُسنَد فيها قبله؟"""
        if any(e.pos < pos and self.sure(e, path) for e in self.of(var, "defer_read")):
            return True                     # closure فيها الاسم، ولم تُنفَّذ بعد
        for name, node, start, end, _t in self.iterations:
            if name == var and start < pos <= end:          # داخل حلقة تمرّ عليه: دورتها التالية تقرؤه، وعنصرها جزء منه
                if not any(id(node) in loops for _end, _out, loops in self.left_by(pos, path)) or any(
                        pos < e.pos <= end and not self.exclusive(e.path, path) for e in self.of(node.item_name, *USES)):
                    return True
        assigns = self.of(var, "assign")
        # إسناد يلي الموضع في كتلته (n = m في آخر الدورة)، ولا قفز بينهما: ما بعده يرى الجديد، في هذه الدورة وما يليها وبعد الحلقة
        here = self.loops_of(path)
        fresh = next((a for a in assigns if a.pos > pos and self.sure(a, path) and self.loops_of(a.path) == here), None)
        if fresh is not None and not any(pos < at < fresh.pos for at in self.jumps):
            return any(pos < e.pos < fresh.pos and not self.exclusive(e.path, path) for e in self.of(var, *USES))
        left = self.left_by(pos, path)
        for e in self.of(var, *USES):
            if any(e.pos > end and (out is None or out in e.path) for end, out, _loops in left):
                continue                    # return (أو stop) في آخر كتلة الموضع: لا يصل إليه أحد من هنا
            if e.pos > pos and not self.exclusive(e.path, path) \
                    and not any(pos < a.pos < e.pos and self.sure(a, e.path) for a in assigns):
                return True
        for lid in self.loops_of(path):
            if any(lid in loops for _end, _out, loops in left):
                continue                    # يخرج من الحلقة قبل دورتها التالية
            start, _end = self.spans[lid]
            # الدورة التالية ترى قيمة جديدة إن أُسندت فيها حتماً، ولم يُقرأ الاسم قبل ذلك: q = copy(q) في أولها تقرأ القديم
            given = min((a.pos for a in assigns if start < a.pos <= pos and self.sure(a, path) and lid in a.path), default=None)
            if given is None or any(start < e.pos < given and lid in e.path for e in self.of(var, *USES)):
                return True
        return False

    def left_by(self, pos, path):
        """
        الكتل التي فيها الموضع وآخرها خروج، ولا قفز بينهما: [(نهايتها، الحلقة التي تُترك أو None للدالة كلها، الحلقات التي لا تعود)].
        """
        found = []
        for block, end, returns in self.exits:
            if pos <= end and path[:len(block)] == block:
                loops = self.loops_of(block)
                jump = end if returns else end - 1          # stop الأخيرة قفز هي نفسها
                if any(pos < at <= jump for at in self.jumps) or not (returns or loops):
                    continue
                found.append((end, None, loops) if returns else (end, loops[-1], loops[-1:]))
        return found

    def ancestors(self, var, seen=None):
        """كل اسم قد تكون قيمة هذا الاسم جزءاً منه: ما أُخذ منه، وما أُخذ ذاك منه، وما تمرّ عليه حلقته، وما فكّه match."""
        seen = set() if seen is None else seen
        for e in self.of(var, "assign"):
            source = e.node.iterable_expr if isinstance(e.node, ForInNode) else getattr(e.node, "value_expr", None)
            name = root(source)[0] if source is not None else None
            if name is not None and name not in seen and name != var:
                seen.add(name)
                self.ancestors(name, seen)
        for name, owner, _pos, _node in self.bindings:
            if name == var and owner is not None and owner not in seen:
                seen.add(owner)
                self.ancestors(owner, seen)
        return seen

    def disturbed(self, var, pos, end, skip=None):
        """ما يغيّر المتغير، أو ما قد تكون قيمته جزءاً منه، بين الموضعين."""
        found = [e for n in {var} | self.ancestors(var) for e in self.of(n, *CHANGES) if pos < e.pos <= end and e.node is not skip]
        return sorted(found, key=lambda e: e.pos)

    def given_away(self, family, pos, end, skip=None):
        """اسم من العائلة يُعطى مالكاً آخر بين الموضعين، وما أُخذ منه ما زال يُستعمل: لا يُعرف بعدها ما يغيّره. أو None."""
        for o in self.stores:
            if o is not skip and o.whole and o.var in family and pos < o.pos <= end and o.var not in self.borrowed_names \
                    and not self.is_view(o.var, o.pos, o.path) and not self.used_after(o.var, o.pos, o.path):
                return o.var
        return None

    def last_use(self, var, pos, path):
        """آخر موضع يُستعمل فيه الاسم بعد الموضع؛ وما يُحمل إلى دورة تالية يعيش إلى آخر حلقته."""
        end = pos
        for e in self.of(var):
            if e.pos > pos:
                # استعمال في حلقة بدأت بعد الموضع يتكرر حتى آخرها
                end = max([end, e.until] + [self.spans[lid][1] for lid in self.loops_of(e.path) if lid not in path])
        for lid in self.loops_of(path):
            start, stop = self.spans[lid]
            first = min((e.pos for e in self.of(var) if start < e.pos), default=None)
            if first is not None and first < pos and next(e for e in self.of(var) if e.pos == first).kind != "assign":
                end = max(end, stop)
        return end

    def is_view(self, var, pos=None, path=()):
        """اسم لا يملك قيمته عند الموضع: معامل، أو متغير حلقة، أو رابط match، أو ثابت الملف، أو أُخذ من موضع في غيره."""
        if var in self.params:
            return True
        assigns = self.of(var, "assign")
        if not assigns:
            return True
        if pos is not None:
            before = [a for a in assigns if a.pos <= pos]
            certain = [a.pos for a in before if self.sure(a, path)]
            assigns = [a for a in before if a.pos >= max(certain, default=0)] or assigns
        for e in assigns:
            if isinstance(e.node, ForInNode):
                return True
            value = getattr(e.node, "value_expr", None)
            name, whole = root(value) if value is not None else (None, False)
            if name is not None and not name.startswith(HIDDEN) and self.shared(getattr(value, "sem_type", None)):
                if not whole or self.used_after(name, e.pos - 1, e.path) or name in self.params:
                    return True
        return False


class Flow:
    """حالة كل اسم على كل مسار، لاستعمال ما حُرّر والتحرير مرتين. الحلقة تُمرّ مرتين. ما قد يكون محرَّراً على مسار يُرفض."""

    def __init__(self, check, body):
        self.check, self.body = check, body
        self.jumps = []

    def run(self):
        if self.body.of_kinds("free", "defer_free"):
            self.block(self.body.body, {})

    def watched(self, name):
        return name is not None and not is_raw(self.body.types.get(name))

    def use(self, state, name, node):
        if self.watched(name) and "freed" in state.get(name, ()):
            self.check.refuse("after_free", node, name)

    def reads(self, node, state):
        if isinstance(node, (list, tuple)):
            for x in node:
                self.reads(x, state)
            return
        if not isinstance(node, ASTNode) or isinstance(node, TypeExpr):
            return
        if isinstance(node, FuncCallNode) and node.name == "free" and node.args:
            name, whole = root(node.args[0])
            if whole:
                if self.watched(name) and state.get(name, set()) & {"freed", "deferred"}:
                    self.check.refuse("double", node, name)
                state[name] = {"freed"}
                return
        if isinstance(node, VarNode):
            return self.use(state, root(node)[0], node)
        if isinstance(node, (IndexNode, IndexAssignNode)) and isinstance(node.var_name, str):
            self.use(state, node.var_name, node)
        for key, value in vars(node).items():
            if not key.startswith("sem_") and isinstance(value, (ASTNode, list, tuple)):
                self.reads(value, state)

    @staticmethod
    def join(a, b):
        if a is None or b is None:
            return a if b is None else b
        return {k: set(a.get(k, {"ok"})) | set(b.get(k, {"ok"})) for k in set(a) | set(b)}

    @staticmethod
    def copy(state):
        return {k: set(v) for k, v in state.items()}

    def block(self, stmts, state):
        """الحالة بعد الكتلة، أو None إن خرجت كل مساراتها. وما أُجِّل فيها يُنفَّذ عند نهايتها."""
        deferred = set()
        for s in stmts:
            if isinstance(s, DeferNode) and isinstance(s.stmt, FuncCallNode) and s.stmt.name == "free" and s.stmt.args:
                deferred.add(root(s.stmt.args[0])[0])
            state = self.stmt(s, state)
            if state is None:
                return None
        for name in deferred:
            if "deferred" in state.get(name, ()):
                state[name] = {"freed"}
        return state

    def stmt(self, s, state):
        if isinstance(s, DestructureNode):
            return self.block(getattr(s, "sem_expanded", None) or [], state)
        if isinstance(s, (AssignNode, ConstAssignNode)):
            self.reads(s.value_expr, state)
            state[s.var_name] = {"ok"} | ({"deferred"} & state.get(s.var_name, set()))
            return state
        if isinstance(s, DeferNode):
            call = s.stmt
            if isinstance(call, FuncCallNode) and call.name == "free" and call.args:
                name, whole = root(call.args[0])
                if whole:
                    if self.watched(name) and state.get(name, set()) & {"freed", "deferred"}:
                        self.check.refuse("double", call, name)
                    state[name] = {"deferred"}
                return state
            self.reads(call, state)
            return state
        if isinstance(s, ReturnNode):
            self.reads([s.value_expr, s.error_expr], state)
            name, whole = root(s.value_expr) if s.value_expr is not None else (None, False)
            if whole and self.watched(name) and "deferred" in state.get(name, ()) \
                    and self.body.shared(getattr(s.value_expr, "sem_type", None)):
                self.check.refuse("return_freed", s.value_expr, name)
            return None
        if isinstance(s, (BreakNode, ContinueNode)):
            self.jumps.append(state)
            return None
        if isinstance(s, IfNode):
            self.reads(s.condition, state)
            other = s.else_body if isinstance(s.else_body, list) else [s.else_body]
            return self.join(self.block(s.body, self.copy(state)), self.block(other, self.copy(state)))
        if isinstance(s, SwitchNode):
            self.reads(s.expr, state)
            out = None if any(c.is_default for c in s.cases) else self.copy(state)
            for c in s.cases:
                out = self.join(out, self.block(c.body, self.copy(state)))
            return out
        if isinstance(s, (WhileNode, ForInNode)):
            self.reads(s.iterable_expr if isinstance(s, ForInNode) else s.condition, state)
            saved, out = self.jumps, state
            for _ in range(2):
                self.jumps = []
                start = self.copy(out)
                if isinstance(s, WhileNode):
                    self.reads(s.condition, start)
                else:
                    start[s.item_name] = {"ok"}
                end = self.block(s.body, start)
                for j in self.jumps:
                    end = self.join(end, j)
                out = self.join(out, end)
            self.jumps = saved
            return out
        if isinstance(s, UnsafeBlockNode):
            return self.block(s.body, state)
        self.reads(s, state)
        return state


def _of_kinds(self, *kinds):
    return [e for e in self.events if e.kind in kinds]


Body.of_kinds = _of_kinds


class OwnershipCheck:
    def __init__(self, analyzer):
        self.an, self.table = analyzer, layouts(analyzer)
        self.functions, self.seen, self.name_types = {}, set(), None
        self.returns_manual = set()     # دوال ترجع ما بنته بمخصص صريح

    # ------------------------------------------------------------- الأخطاء

    def refuse(self, kind, node, name, **parts):
        key = (self.an.module.key if self.an.module is not None else None, kind, getattr(node, "line", 0), name)
        if key in self.seen:
            return
        self.seen.add(key)
        message, hint, length = getattr(self, "say_" + kind)(name, **parts)
        column = getattr(node, "column", None)
        if isinstance(node, (GetFieldNode, IndexNode)):
            start = node
            while isinstance(start, (GetFieldNode, IndexNode)) and not isinstance(getattr(start, "var_name", None), str):
                start = start.obj_expr if isinstance(start, GetFieldNode) else start.var_name
            column = max(1, start.column - len(start.var_name)) if isinstance(start, IndexNode) else getattr(start, "column", column)
        self.an.report(message, node, hint=hint, length=length, column=column)

    @staticmethod
    def noun(t):
        if isinstance(t, tuple) and t:
            return {"list": "list", "dict": "map", "struct": "struct", "enum": "tagged union", "array": "array"}.get(t[0], "value")
        return "value"

    def say_alias(self, name, owner=None, shown=None, changed=None, t=None):
        return (f"'{name}' and '{owner}' would be two names for one {self.noun(t)}, and '{changed}' changes while the other is in use",
                f"take a copy:  {name} = copy({shown})   or change it in its place, or lend it to a function with '&'. "
                "a name that is only read needs nothing, as long as its owner does not change.", len(name))

    def say_store(self, name, what=None, shown=None, why=None, owner=None):
        if why == "param":
            reason = f"'{name}' belongs to the caller, so it cannot be {what}"
        elif why == "item":
            reason = f"'{name}' is an item of its loop, so it cannot be {what}"
        elif why == "part":
            reason = f"'{shown}' stays in '{owner}', so it cannot be {what} as well"
        elif why == "const":
            reason = f"'{name}' is a constant, so it cannot be {what}"
        else:
            reason = f"'{name}' is used after it is {what}"
        return (reason, f"a list or a map has one owner. give a copy:  copy({shown})", len(name))

    def say_loop(self, name, **_):
        return (f"'{name}' changes while a loop goes over it",
                f"go over a copy:  loop item in copy({name}):   or collect the changes and make them after the loop.", len(name))

    def say_item(self, name, owner=None, **_):
        return (f"'{name}' is an item of '{owner}', and changing it here would not be clear",
                f"change it in its place, by its index:  {owner}[i]", len(name))

    def say_after_loop(self, name, **_):
        return (f"'{name}' belongs to its loop and cannot be used after it",
                f"keep it in a name of your own inside the loop:  last = {name}", len(name))

    def say_binding(self, name, owner=None, **_):
        return (f"'{name}' is part of '{owner}', which changes while '{name}' is in use",
                f"take a copy first:  kept = copy({name})", len(name))

    def say_overlap(self, name, **_):
        return (f"'{name}' is lent with '&' and used again in the same statement",
                "the function may change it before or after it is read. split the statement in two.", len(name))

    def say_after_free(self, name, **_):
        return (f"'{name}' is used after it was freed (on some path)",
                "remove the 'free': the value is freed by itself when its owner ends. or give the name a new value first.", len(name))

    def say_double(self, name, **_):
        return (f"'{name}' is freed twice (on some path)",
                "one is enough, and none is needed: the value is freed by itself when its owner ends.", len("free"))

    def say_return_freed(self, name, **_):
        return (f"'{name}' is returned, and 'closure free({name})' frees it on the way out",
                "remove the 'closure free': returning gives the value to the caller.", len(name))

    def say_free_part(self, name, shown=None):
        return (f"'free' takes a whole name, and '{shown}' is a part of '{name}'",
                f"what is inside '{name}' goes with it. to drop this part now, give it a new value or use remove.", len("free"))

    def say_free_view(self, name, why=None):
        reason = {"param": "it belongs to the caller", "item": "it is an item of its loop"}.get(why, "it is only a name for a part of another value")
        return (f"'{name}' does not own its value, so it cannot be freed here", f"{reason}. remove the 'free': its owner frees it.",
                len("free"))

    def say_danger(self, name, what=None, more=0):
        return (f"{what} only inside 'danger'",
                (f"there are {more} more places like it in this function. " if more else "") + "the compiler cannot prove when such memory ends. put the lines in a  danger:  block, or use a list with "
                "indexes in place of pointers. scripts/migrate_0_21.py wraps a function for you.", len(name) if name else 1)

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
            if self.an.in_std_module() and not DANGER_RULE:
                continue                # المكتبة تُحوَّل مع التحرير التلقائي (المرحلة 3)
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
        self.check_danger(f)
        self.check_stores(f)
        self.check_loops(f)
        self.check_free(f)
        Flow(self, f).run()

    def check_danger(self, f):
        if not DANGER_RULE:
            return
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
            return f"{self.text(node.obj_expr)}.{node.field_name}"
        if is_deref(node):
            return f"deref({self.text(node.args[0])})"
        if isinstance(node, IndexNode):
            base = node.var_name if isinstance(node.var_name, str) else self.text(node.var_name)
            index = node.index_expr
            shown = (index.name if isinstance(index, VarNode) else str(getattr(index, "value", "...")) if not isinstance(
                getattr(index, "value", None), str) else f'"{index.value}"')
            return f"{base}[{shown}]"
        return "..."

    def check_stores(self, f):
        for s in f.stores:
            if s.var.startswith(HIDDEN) or not f.shared(s.type) or self.is_manual(f, s.node):
                continue
            view = f.is_view(s.var, s.pos, s.path)
            if s.whole and not view and not f.used_after(s.var, s.pos, s.path):
                continue                                            # آخر استعمال: نقل
            if s.what == "a name":
                x = s.into.var_name
                changed = self.name_conflict(f, s, x)
                if changed is not None:
                    self.refuse("alias", s.into, x, owner=s.var, shown=self.text(s.node), changed=changed, t=s.type)
                continue
            if self.into_manual(f, s.node):
                continue
            why = ("part" if not s.whole else "param" if s.var in f.params else "used" if not view else
                   "const" if not f.of(s.var, "assign") and s.var not in {b[0] for b in f.bindings} else
                   "item" if any(isinstance(e.node, ForInNode) for e in f.of(s.var, "assign")) else "used")
            if why == "used" and view:
                why = "part"
            owner = s.var if not s.whole else next(iter(sorted(f.ancestors(s.var))), s.var)
            self.refuse("store", s.node, s.var, what="returned" if s.what == "the caller" else f"stored in {s.what}",
                        shown=self.text(s.node), why=why, owner=owner)

    @staticmethod
    def name_conflict(f, s, x):
        """اسم المتغير الذي يتغير بينما الآخر يُستعمل، أو None إن كان x اسماً للقراءة لا يُرى تشاركه."""
        end = f.last_use(x, s.pos, s.path)
        if f.of(x, "mutate", "field"):
            return x                    # (وfree على اسم لا يملك له رسالته: E0603)
        around = [f.spans[lid] for lid in f.loops_of(s.path)]
        inside = all(stop >= end for _start, stop in around)
        low = s.pos if inside else min(start for start, _stop in around)
        found = f.disturbed(s.var, low, max(end, s.pos), s.into)
        if found:
            return found[0].var
        others = [e for e in f.of(x, "assign") if e.node is not s.into]
        if any(e.path != s.path for e in others):
            return x                    # اسم يأخذ قيمة في فرع أو دورة وغيرها في آخر: لا يُعرف أيملك أم لا
        return f.given_away({s.var} | f.ancestors(s.var), low, end, s)

    def check_loops(self, f):
        for var, node, start, end, t in f.iterations:
            for e in f.of(var, "mutate", "free", "assign", "grow_str", "free_part", "field"):
                if start < e.pos <= end and (t != "str" or e.kind == "free"):
                    self.refuse("loop", e.node, var)
            item = node.item_name
            if f.shared(f.types.get(item)):
                for e in f.of(item, "mutate", "field", "free", "free_part"):
                    if start < e.pos <= end:
                        self.refuse("item", e.node, item, owner=var)
        for node, _start, end in f.items:
            name = node.item_name
            for e in f.of(name, *USES):
                if e.pos > end and not any(end < a.pos < e.pos and f.sure(a, e.path) for a in f.of(name, "assign")):
                    self.refuse("after_loop", e.node, name)
                    break
        for name, owner, pos, node in f.bindings:
            t, stop = next((t, stop) for n, t, case, _start, stop in f.parts if n == name and case is node)
            if owner is not None and f.heap(t):
                end = min(f.last_use(name, pos, ()), stop)      # الرابط لحالته وحدها: الاسم نفسه في match آخر رابط آخر
                if any(e.var != name for e in f.disturbed(name, pos, end)) or f.given_away({owner} | f.ancestors(owner), pos, end):
                    self.refuse("binding", node, name, owner=owner)
                for e in f.of(name, "mutate"):      # &w: الدالة قد تضيف إلى القائمة نفسها، وقد تضع غيرها
                    if pos < e.pos <= end and isinstance(e.node, RefNode) and replaces(f, e) and f.shared(e.place.sem_type):
                        self.refuse("item", e.node, name, owner=owner)
        for node, var in f.overlaps:
            self.refuse("overlap", node, var)

    def check_free(self, f):
        for e in f.of_kinds("free_part"):
            # ما وراء مؤشر (p.name): الحقل يُفرَّغ، فتحرير الخانة بعده صحيح
            if not is_raw(getattr(e.place, "sem_type", None)) and not is_raw(f.types.get(e.var)) and not self.is_manual(f, e.place):
                self.refuse("free_part", e.node, e.var, shown=self.text(e.place))
        for e in f.of_kinds("free", "defer_free"):
            t = getattr(e.place, "sem_type", None) or f.types.get(e.var)
            if is_raw(t) or not f.heap(t) or e.var in f.manual:
                continue
            if e.var in f.params:
                self.refuse("free_view", e.node, e.var, why="param")
            elif any(isinstance(a.node, ForInNode) for a in f.of(e.var, "assign")) and f.is_view(e.var, e.pos, e.path):
                self.refuse("free_view", e.node, e.var, why="item")
            elif f.is_view(e.var, e.pos, e.path):
                self.refuse("free_view", e.node, e.var)

    # ------------------------------------------------------------- ما بُني بمخصص صريح

    def is_manual(self, f, node):
        """قيمة بُنيت بمخصص صريح، أو فيها ما بُني به: يديرها كاتبها (داخل danger)."""
        if isinstance(node, (ValuePartNode, ErrorPartNode)):
            return self.is_manual(f, node.value_expr)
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
                    value = n.value_expr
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
        """نقل، أو اسم، أو نسخة، لكل قيمة توضع حيث تُملك. (الشجرة مقبولة: ما بقي من مشاركة لا يُرى)"""
        bound = {b[0] for b in f.bindings}      # رابط match يُسنَد إليه: يملك (sem_own_parts)، فلا يصير اسماً لقيمة غيره
        through_pointer = {n for n, t in f.types.items() if is_raw(t)}
        for s in sorted(f.stores, key=lambda s: s.pos):
            if s.var.startswith(HIDDEN) or s.var in f.manual:
                continue
            node = s.node
            if s.whole and s.var not in f.borrowed_names and not f.is_view(s.var, s.pos, s.path) \
                    and not f.used_after(s.var, s.pos, s.path) and not getattr(node, "sem_unwrap", False):
                node.sem_own = "move"
                continue
            if s.what != "a name" or not isinstance(s.into, AssignNode):
                continue
            x = s.into.var_name
            if x in bound or len(f.of(x, "assign")) != 1 or f.of(x, "mutate", "field", "free", "free_part", "grow_str", "defer_free", "number"):
                continue
            family = {s.var} | f.ancestors(s.var)
            if family & through_pointer and not f.shared(s.type):
                continue                # ما وراء مؤشر قد يتغير باسم آخر: النص يُشارَك بعدّاده
            if self.name_conflict(f, s, x) is not None:
                continue
            node.sem_own = "name"
            s.into.sem_own_name = True
            f.borrowed_names.add(x)
        for name, t, node, start, end in f.parts:
            # متغير حلقة أو رابط match يُكتب عليه في جسمه: يأخذ نسخته في كل دورة، فلا يُحرَّر ما في الأصل (0.21.2)
            if f.heap(t) and name not in f.manual and any(start < e.pos <= end and replaces(f, e) for e in f.of(name)):
                node.sem_own_parts = getattr(node, "sem_own_parts", frozenset()) | {name}
        for var, node, start, end, t in f.iterations:
            if t == "str" and f.disturbed(var, start, end, node):
                node.sem_hold = True        # الحلقة على نص يُسنَد إلى اسمه في جسمها: تمسك نسختها
        self.mark_manual(f)

    def mark_manual(self, f):
        """علامات ما يديره كاتبه: لا يُسجَّل للتحرير التلقائي، ولا يُشارَك."""
        stack = list(f.body)
        while stack:
            n = stack.pop()
            if isinstance(n, (list, tuple)):
                stack.extend(n)
                continue
            if not isinstance(n, ASTNode) or isinstance(n, TypeExpr):
                continue
            if isinstance(n, StructDefNode):
                mark_inner(n)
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
                    n.sem_own = "detach"        # يخرج إلى مالك: نسخة من الافتراضي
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
