# نموذج أولي (تجربة لا مجمّع) لوثيقة design-memory-2.md: يطبّق قاعدتين على الشجرة بعد التحليل الدلالي.
#   (أ) تصميم المالك: grow[...] بمالك واحد ينتهي بـ free أو freeze أو return على كل مسار
#   (ب) المالك الواحد بلا نوع جديد: كل قائمة وقاموس ومالكه اسم واحد، والتحرير تلقائي عند نهاية الدالة
#   python -I checker.py [--json] program.me ...
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.environ.get("MEEM_LANG_ROOT") or os.path.abspath(os.path.join(HERE, *[".."] * 4)))
sys.setrecursionlimit(20000)
from my_compiler import lang_types                              # noqa: E402
from my_compiler.ast_nodes import *                             # noqa: E402,F403
from my_compiler.builtin_funcs import BUILTINS                  # noqa: E402
from my_compiler.diagnostics import CompilationFailed, CompilerError   # noqa: E402
from my_compiler.modules import load_program                    # noqa: E402
from my_compiler.semantic_analyzer import SemanticAnalyzer      # noqa: E402

MUTATORS = {"append", "insert", "remove", "sort", "sort_by", "reverse"}
VIEWS = {"sub", "trim", "byte_slice", "chunk", "from_c_str"}
RAW = {"new", "deref", "alloc", "alloc_raw", "try_alloc", "raw_slice", "slice", "convert", "c_str", "from_c_str", "bytes", "chunk"}
ALLOCATORS = {"arena", "tracker", "fixed_buffer", "reset"}


class Layouts:
    table = {}


def holds(t, kinds, seen=()):
    """هل في النوع (بالقيمة) أحد هذه الأصناف؟"""
    if t == "str":
        return "str" in kinds
    if not isinstance(t, tuple) or not t:
        return False
    if t[0] in kinds:
        return True
    if t[0] in ("list", "dict", "opt", "fallible", "array"):
        return any(holds(x, kinds, seen) for x in t[1:])
    if t[0] == "struct" and t[1] not in seen:
        layout = Layouts.table.get(t[1])
        return bool(layout) and any(holds(x, kinds, seen + (t[1],)) for x in layout[1])
    if t[0] == "enum" and lang_types.is_tagged_union(t[1]) and t[1] not in seen:
        return any(holds(ft, kinds, seen + (t[1],)) for p in lang_types.ENUM_INFO[t[1]]["payloads"] for _n, ft in p)
    return False


def shared(t):
    """نوع يُشارَك اليوم وتعديله يُرى من الاسمين: فيه قائمة أو قاموس. (النص ثابت، فالمشاركة لا تُرى)"""
    return holds(t, ("list", "dict"))


def raw_type(t):
    return holds(t, ("ptr", "slice"))


def root(node):
    """(اسم المتغير الذي يبدأ عنده الموضع، هل الموضع هو المتغير كله؟) أو (None, False)."""
    whole = True
    while True:
        if isinstance(node, VarNode):
            return (node.name, whole) if getattr(node, "sem_allocator_const", None) is None \
                and getattr(node, "sem_function", None) is None and getattr(node, "sem_module", None) is None else (None, False)
        whole = False
        if isinstance(node, GetFieldNode):
            if getattr(node, "sem_enum_value", None) is not None:
                return None, False              # لون.احمر: اسم تعداد لا متغير
            node = node.obj_expr
        elif isinstance(node, IndexNode):
            if isinstance(node.var_name, str):
                return node.var_name, False
            node = node.var_name
        elif isinstance(node, RefNode):
            node = node.place_expr
        else:
            return None, False


class Event:
    __slots__ = ("pos", "kind", "var", "node", "loops", "place")

    def __init__(self, pos, kind, var, node, loops, place=None):
        self.pos, self.kind, self.var, self.node, self.loops, self.place = pos, kind, var, node, loops, place


class Function:
    """أحداث دالة واحدة بترتيب التنفيذ: قراءة، تعديل، إسناد، تحرير، نقل؛ ولكل حدث الحلقات التي هو فيها."""

    def __init__(self, checker, node, body, in_danger=False):
        self.c, self.node, self.body = checker, node, body
        self.name = node.name
        self.params = {n: t for n, t in node.params}
        self.refs = set(getattr(node, "ref_params", ()) or ())
        self.events, self.loops, self.stores, self.iters, self.calls = [], [], [], [], []
        self.loop_spans = {}
        self.items = []                 # كل حلقة على عناصر: (الجملة، بدايتها، نهايتها)
        self.bindings = []              # روابط match: (الاسم، ما فُكّ، موضعه، جملته)
        self.pos = 0
        self.danger = 1 if getattr(node, "unsafe", False) else 0
        self.types = {}
        self.raw_sites = []
        self.alloc_sites = []
        self.block(body)

    def tick(self):
        self.pos += 1
        return self.pos

    def add(self, kind, var, node, place=None):
        if var is None or var.startswith("·"):
            return
        self.events.append(Event(self.tick(), kind, var, node, tuple(self.loops), place))

    # ------------------------------------------------------------- المرور
    def block(self, stmts):
        for s in stmts:
            self.stmt(s)

    def expr(self, node):
        """قراءة تعبير: كل متغير فيه حدث قراءة، وكل نداء يُسجَّل."""
        if node is None or isinstance(node, (str, int, float, TypeExpr)):
            return
        if isinstance(node, (list, tuple)):
            for x in node:
                self.expr(x)
            return
        if not isinstance(node, ASTNode):
            return
        t = getattr(node, "sem_type", None)
        if not self.danger and t is not None and raw_type(t):
            self.raw_sites.append(node)
        if isinstance(node, VarNode):
            name, _ = root(node)
            if name:
                self.types.setdefault(name, t)
                self.add("read", name, node)
            return
        if isinstance(node, (GetFieldNode, IndexNode)):
            if isinstance(node, IndexNode):
                self.expr(node.index_expr)
                if isinstance(node.var_name, str):
                    self.add("read", node.var_name, node)
                else:
                    self.expr(node.var_name)
            else:
                self.expr(node.obj_expr)
            return
        if isinstance(node, FuncCallNode):
            return self.call(node)
        if isinstance(node, (ListNode, ArrayNode, TupleNode)):
            for e in node.elements:
                self.store(e, "an item", node)
            return
        if isinstance(node, DictNode):
            self.expr(node.keys)
            for e in node.values:
                self.store(e, "a value", node)
            return
        if isinstance(node, StructInitNode):
            for e in node.args:
                self.store(e, "a field", node)
            return
        if isinstance(node, CallExprNode):
            self.expr(node.callee)
            self.args(node, node.args)
            return
        for key, value in list(vars(node).items()):
            if key.startswith("sem_") or key in ("expected_type",):
                continue
            if isinstance(value, (ASTNode, list, tuple)):
                self.expr(value)

    def call(self, node):
        name = node.name
        builtin = BUILTINS.get(name) if name not in self.c.functions and not self.c.is_struct(name) else None
        if builtin is not None:
            if not self.danger and (name in RAW):
                self.raw_sites.append(node)
            explicit = [a for a in node.args if getattr(a, "sem_type", None) == "allocator"
                        and getattr(a, "sem_allocator_const", None) != "default"
                        and not isinstance(a, DefaultAllocatorNode)]
            if name in ALLOCATORS or explicit:
                self.alloc_sites.append(node)
            if name == "free":
                target = node.args[0]
                var, whole = root(target)
                if not whole:
                    self.expr(target)
                self.add("free" if whole else "free_part", var, node, target)
                return
            if name in MUTATORS and node.args:
                first = node.args[0]
                for a in node.args[1:]:
                    if name in ("append", "insert") and a is node.args[-1]:
                        self.store(a, "an item", node)
                    else:
                        self.expr(a)
                var, whole = root(first)
                if var is None:
                    self.expr(first)
                else:
                    if not whole:
                        self.expr(first)
                    self.add("mutate", var, node, first)
                return
            self.expr(node.args)
            return
        if self.c.is_struct(name) or getattr(node, "sem_tagged_union_ctor", None):
            for e in node.args:
                self.store(e, "a field", node)
            return
        info = self.c.functions.get(name)
        if any(getattr(a, "sem_type", None) == "allocator" and getattr(a, "sem_allocator_const", None) != "default"
               and not isinstance(a, DefaultAllocatorNode) for a in node.args):
            self.alloc_sites.append(node)
        self.args(node, node.args, info)

    def args(self, node, args, info=None):
        lent, read = [], []
        for a in args:
            if isinstance(a, RefNode):
                var, _ = root(a)
                lent.append((var, a))
            else:
                self.expr(a)
                if shared(getattr(a, "sem_type", None)) or getattr(a, "sem_type", None) == "str":
                    var, _ = root(a)
                    read.append(var)
        for var, a in lent:
            self.add("mutate", var, a, a.place_expr)

    def store(self, node, what, into):
        """قيمة تُخزَّن في مكان يملكها (عنصر، حقل، إرجاع): النقل أو النسخ."""
        self.expr(node)
        t = getattr(node, "sem_type", None)
        var, whole = root(node)
        if var is not None and (shared(t) or t == "str" or holds(t, ("str",))):
            self.stores.append((self.pos, var, whole, node, what, into, tuple(self.loops), t))

    def lent_and_read(self, s):
        """اسم يُعار بـ& (أو تغيّره مدمجة) ويُقرأ في الجملة نفسها خارج ذلك الموضع: ترتيب التقييم يقرّر، فيُرفض."""
        lent, reads = [], []

        def walk(node, inside):
            if isinstance(node, (list, tuple)):
                for x in node:
                    walk(x, inside)
                return
            if not isinstance(node, ASTNode) or isinstance(node, TypeExpr):
                return
            if isinstance(node, RefNode):
                lent.append((root(node)[0], node))
                return
            name = node.name if isinstance(node, VarNode) else node.var_name if isinstance(node, IndexNode) else None
            if isinstance(name, str) and holds(getattr(node, "sem_type", None) if isinstance(node, VarNode) else ("list", "int"),
                                               ("str", "list", "dict")):
                reads.append(name)
            for key, value in vars(node).items():
                if not key.startswith("sem_") and isinstance(value, (ASTNode, list, tuple)):
                    walk(value, inside)
        header = {IfNode: ("condition",), WhileNode: ("condition",), ForInNode: ("iterable_expr",), SwitchNode: ("expr",),
                  UnsafeBlockNode: ()}.get(type(s))
        walk([getattr(s, k) for k in header] if header is not None else s, False)
        for i, (name, node) in enumerate(lent):
            if name is not None and (name in reads or name in [n for n, _ in lent[:i]]):
                self.calls.append((node, name))

    def stmt(self, s):
        self.lent_and_read(s)
        if isinstance(s, DestructureNode):
            for x in getattr(s, "sem_expanded", None) or []:
                self.stmt(x)
            return
        if isinstance(s, (AssignNode, ConstAssignNode)):
            value = s.value_expr
            t = getattr(value, "sem_type", None) or getattr(s, "sem_var_type", None)
            self.types.setdefault(s.var_name, getattr(s, "sem_var_type", None) or t)
            self.expr(value)
            var, whole = root(value)
            if var is not None and (shared(t) or t == "str" or holds(t, ("str",))) and not s.var_name.startswith("·"):
                self.stores.append((self.pos, var, whole, value, "a name", s, tuple(self.loops), t))
            self.add("assign", s.var_name, s)
            return
        if isinstance(s, IndexAssignNode):
            self.expr(s.index_expr)
            self.store(s.value_expr, "an item", s)
            place = IndexNode(s.var_name, s.index_expr, line=s.line, column=s.column)
            var, _ = root(place)
            if not isinstance(s.var_name, str):
                self.expr(s.var_name)
            self.add("mutate", var, s, place)
            return
        if isinstance(s, SetFieldNode):
            self.store(s.value_expr, "a field", s)
            var, _ = root(s.obj_expr)
            self.expr(s.obj_expr)
            self.add("field", var, s, s.obj_expr)
            return
        if isinstance(s, AugAssignNode):
            self.expr(s.value_expr)
            var, whole = root(s.target)
            t = getattr(s.target, "sem_type", None)
            if not whole:
                self.expr(s.target)
            self.add("grow_str" if t == "str" else ("number" if whole or isinstance(s.target, GetFieldNode) else "mutate"),
                     var, s, s.target)
            return
        if isinstance(s, DerefAssignNode):
            self.expr(s.target)
            self.store(s.value_expr, "a slot", s)
            return
        if isinstance(s, ReturnNode):
            if s.value_expr is not None:
                self.store(s.value_expr, "the caller", s)
            self.expr(s.error_expr)
            self.add_exit(s)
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
                for name, t in getattr(case, "sem_tu_bindings", []) or []:
                    self.types.setdefault(name, t)
                    self.bindings.append((name, root(s.expr)[0], self.tick(), case))
                self.expr([p for p in case.patterns if not isinstance(p, TaggedUnionPatternNode)])
                self.branch(s, k, case.body)
            return
        if isinstance(s, WhileNode):
            self.loop(s, lambda: (self.expr(s.condition), self.block(s.body)))
            return
        if isinstance(s, ForInNode):
            self.expr(s.iterable_expr)
            var, _ = root(s.iterable_expr)
            t = getattr(s.iterable_expr, "sem_type", None)
            start = self.pos

            def body():
                if var is not None and shared(t):
                    elem = t[1] if t[0] in ("list", "array", "dict") else None
                    self.types.setdefault(s.item_name, elem)
                self.add("assign", s.item_name, s)
                self.block(s.body)
            self.loop(s, body)
            self.items.append((s, start, self.pos))
            if var is not None and (shared(t) or t == "str"):
                self.iters.append((var, s, start, self.pos, t))
            return
        if isinstance(s, DeferNode):
            before = len(self.events)
            self.stmt(s.stmt) if not isinstance(s.stmt, FuncCallNode) else self.expr(s.stmt)
            for e in self.events[before:]:
                if e.kind == "free":
                    e.kind = "defer_free"
                elif e.kind == "read":
                    e.kind = "defer_read"
            return
        if isinstance(s, (StructDefNode, EnumDefNode, BreakNode, ContinueNode)):
            return
        self.expr(s)

    def branch(self, s, k, body):
        """فرع: مساره (الجملة، رقمه)، فيُعرف أن ما في فرعين من جملة واحدة لا يجتمعان."""
        self.loops.append((id(s), k))
        self.block(body)
        self.loops.pop()

    @staticmethod
    def exclusive(a, b):
        for x, y in zip(a, b):
            if x != y:
                return isinstance(x, tuple) and isinstance(y, tuple) and x[0] == y[0]
        return False

    def add_exit(self, s):
        self.events.append(Event(self.tick(), "return", "", s, tuple(self.loops)))

    def loop(self, s, run):
        self.loops.append(id(s))
        start = self.tick()
        run()
        self.loop_spans[id(s)] = (start, self.tick())
        self.loops.pop()

    # ------------------------------------------------------------- أسئلة عن الاسم
    def of(self, var, *kinds):
        return [e for e in self.events if e.var == var and (not kinds or e.kind in kinds)]

    def used_after(self, var, pos, path):
        """هل يُستعمل الاسم بعد الموضع، ومنه الدورة التالية من حلقة لم يُسنَد فيها قبل الموضع؟ (path: الحلقات والفروع)"""
        assigns = self.of(var, "assign")

        def sure(a, where):             # إسناد في كتلة تحيط بالموضع: لا يُتخطّى بفرع
            return a.loops == where[:len(a.loops)]
        for e in self.of(var, "read", "mutate", "field", "free", "grow_str", "number", "free_part", "defer_free", "defer_read"):
            if e.pos > pos and not self.exclusive(e.loops, path) \
                    and not any(pos < a.pos < e.pos and sure(a, e.loops) for a in assigns):
                return True
        for lid in path:
            if lid not in self.loop_spans:
                continue
            start, _end = self.loop_spans[lid]
            if not any(start < a.pos <= pos and sure(a, path) and lid in a.loops for a in assigns):
                return True             # الدورة التالية ترى قيمة نُقلت
        return False

    def ancestors(self, var, seen=None):
        """كل اسم قد تكون قيمة هذا الاسم جزءاً منه: ما أُخذ منه، وما أُخذ ذاك منه (اسم من اسم)، وما تمرّ عليه حلقته."""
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
        """هل يتغير ما قد تكون القيمة جزءاً منه بين الموضعين؟"""
        names = {var} | self.ancestors(var)
        return [e for n in names for e in self.of(n, *CHANGES) if pos < e.pos <= end and e.node is not skip]

    def last_use(self, var, pos, loops):
        uses = [e.pos for e in self.of(var) if e.pos > pos]
        end = max(uses, default=pos)
        for lid in [x for x in loops if x in self.loop_spans]:      # استعمال في أول الحلقة قبل الإسناد يحمل القيمة إلى الدورة التالية
            start, stop = self.loop_spans.get(lid, (pos, pos))
            if any(start < e.pos < pos and e.kind != "assign" for e in self.of(var)) and lid in loops:
                first = min((e.pos for e in self.of(var) if start < e.pos), default=None)
                if first is not None and next(e for e in self.events if e.pos == first).kind != "assign":
                    end = max(end, stop)
        return end


CHANGES = ("mutate", "field", "free", "grow_str", "free_part", "assign", "number")


class Checker:
    def __init__(self, path, code=None):
        self.path = path
        self.code = code if code is not None else open(path, encoding="utf-8").read()
        self.program = load_program(path, self.code)
        analyzer = self.analyzer = SemanticAnalyzer(self.code)
        analyzer.analyze_everything = True
        analyzer.library = not any(isinstance(n, FuncDefNode) and n.name == "main" for n in self.program.main.nodes)
        errors, _ = analyzer.analyze_program(self.program)
        if errors:
            raise CompilationFailed(errors)
        Layouts.table = analyzer.struct_table
        self.functions = {}
        for m in self.program.modules:
            for n in m.nodes:
                if isinstance(n, (FuncDefNode, ExternFuncNode)):
                    self.functions[n.name] = n
        self.found = []                 # (القاعدة، الصنف، السطر، الاسم، الرسالة)
        self.edits = []                 # تعديلات المحوّل
        self.bodies = []
        for n in self.program.main.nodes:
            if isinstance(n, FuncDefNode):
                for body in n.instances.values():
                    if isinstance(body, list):
                        self.bodies.append(Function(self, n, body))

    def is_struct(self, name):
        return any(name in s for s in (Layouts.table, self.analyzer.generic_struct_templates)) \
            or self.analyzer.root_scope.contains_struct(name)

    def report(self, rule, kind, node, name, message):
        item = (rule, kind, getattr(node, "line", 0), name, message)
        if item not in self.found:
            self.found.append(item)

    # ============================================================= القاعدة المشتركة: ما لا يُثبت يصير danger
    def check_raw(self, rule):
        for f in self.bodies:
            for n in f.raw_sites[:1]:
                self.report(rule, "danger", n, f.name, "a pointer or a slice outside danger")
            for n in f.alloc_sites[:1]:
                self.report(rule, "allocator", n, f.name, "an explicit allocator outside danger")

    # ============================================================= (ب) مالك واحد، وتحرير تلقائي
    def check_b(self):
        for f in self.bodies:
            self.moves(f, "B", lambda t, var: shared(t))
            self.common(f, "B", lambda var: True)
            self.freed(f, "B")

    def moves(self, f, rule, owned):
        for pos, var, whole, node, what, into, loops, t in f.stores:
            loops = tuple(loops)
            if not owned(t, var) or var.startswith("·"):
                continue                                                    # «·» مخفي يصنعه تفكيك «value, err = f()»: نقل
            borrowed = var in f.params or self.is_view(f, var, pos, loops)
            if whole and not borrowed and not f.used_after(var, pos, loops):
                continue                                                    # آخر استعمال: نقل
            if what == "a name":
                x = into.var_name
                end = f.last_use(x, pos, loops)
                changed_x = f.of(x, "mutate", "field", "free", "free_part")
                assigned = [e for e in f.of(x, "assign") if e.node is not into]
                changed_r = f.disturbed(var, pos, end, into)
                if not changed_x and not changed_r and not (assigned and any(e.loops != loops for e in assigned)):
                    continue                                                # اسم للقراءة: المشاركة لا تُرى
                self.report(rule, "alias", into, x, f"'{x}' and '{var}' would share one value and one of them changes: copy({var}) or &")
                self.edits.append(("copy", node))
            else:
                self.report(rule, "store", node, var, f"'{var}' stays in use after it is stored in {what}: copy(...)")
                self.edits.append(("copy", node))

    def is_view(self, f, var, pos=None, path=()):
        """
        اسم لا يملك: أُخذ من موضع في غيره (عنصر، حقل)، أو متغير حلقة، أو ثابت الملف. pos: عند هذا الموضع، بالإسنادات التي
        تصل إليه وحدها (اسم واحد قد يكون قيمة في أول الدالة ومتغير حلقة في آخرها).
        """
        assigns = f.of(var, "assign")
        if var not in f.params and not assigns:
            return True
        if pos is not None:
            before = [a for a in assigns if a.pos <= pos]
            sure = [a.pos for a in before if a.loops == path[:len(a.loops)]]
            assigns = [a for a in before if a.pos >= max(sure, default=0)] or assigns
        for e in assigns:
            if isinstance(e.node, ForInNode):
                return True
            if isinstance(e.node, AssignNode):
                r, whole = root(e.node.value_expr)
                if r is not None and not r.startswith("·") and shared(getattr(e.node.value_expr, "sem_type", None)):
                    if not whole or f.used_after(r, e.pos - 1, e.loops):
                        return True
        return False

    def common(self, f, rule, watched):
        for var, node, start, end, t in f.iters:
            for e in f.of(var, "mutate", "free", "assign", "grow_str", "free_part", "field"):
                if start < e.pos <= end and watched(var) and (t != "str" or e.kind == "free"):
                    self.report(rule, "loop", e.node, var, f"'{var}' changes while a loop goes over it")
        for var, node, start, end, t in f.iters:
            item = node.item_name
            for e in f.of(item, "mutate", "free", "free_part"):
                if start < e.pos <= end and shared(f.types.get(item)):
                    self.report(rule, "item", e.node, item, f"'{item}' is an item of '{var}': change it in its place, {var}[i]")
            after = f.last_use(item, end, ())
            if after > end and shared(f.types.get(item)) and f.disturbed(item, end, after):
                self.report(rule, "item", node, item, f"'{item}' is used after the loop, and '{var}' changed")
        for node, start, end in f.items:
            for e in f.of(node.item_name, "read", "mutate", "field", "grow_str", "number", "free", "defer_free", "defer_read"):
                if e.pos > end and not any(end < a.pos < e.pos and a.loops == e.loops[:len(a.loops)] for a in f.of(node.item_name, "assign")):
                    self.report(rule, "after_loop", e.node, node.item_name, f"'{node.item_name}' belongs to its loop and is read after it")
        for name, owner, pos, node in f.bindings:
            if owner is not None and (shared(f.types.get(name)) or f.types.get(name) == "str"):
                if any(e.var != name for e in f.disturbed(name, pos, f.last_use(name, pos, ()))):
                    self.report(rule, "binding", node, name, f"'{name}' is part of '{owner}', which changes while it is in use")
        for node, var in f.calls:
            self.report(rule, "overlap", node, var, f"'{var}' is lent with & twice, or lent and read, in one call")

    def freed(self, f, rule):
        """استعمال بعد التحرير وتحرير مزدوج: تدفق على البنية، والحالة لكل اسم مجموعة من {ok, freed, deferred}."""
        def raw(e):
            target = e.node.args[0] if isinstance(e.node, FuncCallNode) and e.node.args else None
            t = getattr(target, "sem_type", None)
            return raw_type(t) or t == ("ptr", "i8") or t in ("cstr", "c_str")
        self.raw_names = {e.var for e in f.of_all("free", "defer_free") if raw(e)} | {v for v, t in f.types.items() if raw_type(t)}
        for e in f.of_all("free_part"):
            if raw(e):
                continue
            self.report(rule, "free_part", e.node, e.var, "free takes a whole name: what is inside goes with its owner")
        for e in f.of_all("free", "defer_free"):
            if e.var in self.raw_names:
                continue
            if e.var in f.params:
                self.report(rule, "free_param", e.node, e.var, "a parameter belongs to the caller")
            elif self.is_view(f, e.var, e.pos, e.loops):
                self.report(rule, "free_view", e.node, e.var, f"'{e.var}' does not own its value")
        Flow(self, f, rule).run()

    # ============================================================= (أ) grow
    def check_a(self):
        """يستنتج ما يجب أن يصير grow، ثم يطبّق القواعد 3 إلى 6. يرجع عدد المواضع التي تتغير كتابتها."""
        grows = self.infer_grow()
        self.grows = grows
        for f in self.bodies:
            mine = {v for fn, v in grows if fn == f.name}
            for pos, var, whole, node, what, into, loops, t in f.stores:
                if var not in mine:
                    # ثابت: المشاركة والنسخ لا يُفرَّق بينهما، فلا قيد
                    continue
                borrowed = var in f.params or self.is_view(f, var, pos, loops)
                if what == "a name":
                    if whole and not borrowed and not f.used_after(var, pos, loops):
                        continue
                    if not whole and not shared(t) or t == "str":
                        continue                        # عنصر أو نص يُنسخ إلى اسم
                    self.report("A", "alias", into, var, f"'{var}' grows and has one owner: copy or &")
                    self.edits.append(("copy", node))
                elif whole and (borrowed or f.used_after(var, pos, loops)) and what != "the caller":
                    self.report("A", "store", node, var, f"'{var}' grows and stays in use after it is stored")
                    self.edits.append(("copy", node))
            self.common(f, "A", lambda v: v in mine)
            self.freed(f, "A")
            for v in mine:
                if v in f.params:
                    continue
                self.ends(f, v)
        return grows

    def ends(self, f, v):
        """القاعدة 3: كل نامٍ ينتهي بـ free أو freeze أو return على كل مسار. الموجود اليوم لا ينتهي بأيها غالباً."""
        moved = [s for s in f.stores if s[1] == v and s[2] and not f.used_after(v, s[0], s[6])]
        returned = [s for s in moved if s[4] == "the caller"]
        given = [s for s in moved if s[4] != "the caller"]
        freed = f.of(v, "free", "defer_free")
        exits = [e for e in f.events if e.kind == "return"]
        assigns = [e for e in f.of(v, "assign") if not isinstance(e.node, ForInNode)]
        if not assigns:
            return
        if self.is_view(f, v):
            return
        first = assigns[0].pos
        early = [e for e in exits if e.pos > first and not any(isinstance(r[5], ReturnNode) and r[5] is e.node for r in returned)]
        if given:
            if early and any(e.pos < min(s[0] for s in given) for e in early):
                self.report("A", "end_partial", assigns[0].node, v, f"'{v}' is given away on one path and left on another")
                self.edits.append(("free_paths", assigns[0].node))
            return
        if returned:
            if early:
                self.report("A", "end_partial", assigns[0].node, v, f"'{v}' is returned on one path and left on another: free it there")
                self.edits.append(("free_paths", assigns[0].node))
            return
        if not freed:
            self.report("A", "end_missing", assigns[0].node, v, f"'{v}' grows and is never freed, frozen or returned")
            self.edits.append(("closure_free", assigns[0].node))
        elif not any(e.kind == "defer_free" for e in freed):
            if early or any(len(e.loops) > len(assigns[0].loops) for e in freed):
                self.report("A", "end_partial", assigns[0].node, v, f"'{v}' is freed on some paths only")

    def infer_grow(self):
        """نقطة ثابتة: ما يُعدَّل في مكانه، وما يُعار بـ& لما يعدّله، وما يُرجَع أو يُخزَّن ثم يُعدَّل عند من أخذه."""
        grows, returns, fields = set(), set(), set()
        for _ in range(8):
            before = len(grows) + len(returns) + len(fields)
            for f in self.bodies:
                for e in f.events:
                    if e.kind in ("mutate", "grow_str") and e.var:
                        t = f.types.get(e.var) or self.param_type(f, e.var)
                        if e.kind == "grow_str" or shared(t) or t is None:
                            grows.add((f.name, e.var))
                        if e.place is not None and isinstance(e.place, (GetFieldNode, RefNode)):
                            p = e.place.place_expr if isinstance(e.place, RefNode) else e.place
                            if isinstance(p, GetFieldNode):
                                fields.add(p.field_name)
                    if e.kind == "field" and isinstance(e.node, SetFieldNode) and e.node.field_name in fields:
                        grows.add((f.name, e.var))
                for pos, var, whole, node, what, into, loops, t in f.stores:
                    if what == "the caller" and whole and (f.name, var) in grows:
                        returns.add(f.name)
                    if what == "a name" and whole and shared(t) and (f.name, into.var_name) in grows:
                        grows.add((f.name, var))
                for e in f.events:
                    if e.kind == "assign" and isinstance(e.node, AssignNode) and isinstance(e.node.value_expr, FuncCallNode) \
                            and (f.name, e.var) in grows:
                        returns.add(e.node.value_expr.name)
            if before == len(grows) + len(returns) + len(fields):
                break
        self.grow_fields, self.grow_returns = fields, returns
        return grows

    @staticmethod
    def param_type(f, var):
        t = f.params.get(var)
        base = getattr(t, "base", None)
        return {"list": ("list", "int"), "map": ("dict", "str", "int")}.get(base, base)


def of_all(self, *kinds):
    return [e for e in self.events if e.kind in kinds]


Function.of_all = of_all


class Flow:
    """حالة كل اسم على كل مسار. الحلقة تُمرّ مرتين. القاعدة: ما قد يكون محرَّراً لا يُقرأ ولا يُحرَّر."""

    def __init__(self, checker, f, rule):
        self.c, self.f, self.rule = checker, f, rule

    def run(self):
        self.block(self.f.body, {})

    def use(self, state, name, node):
        if name in self.c.raw_names:
            return
        if "freed" in state.get(name, ()):
            self.c.report(self.rule, "after_free", node, name, f"'{name}' is used after it was freed (on some path)")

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
                if "freed" in state.get(name, ()) or "deferred" in state.get(name, ()):
                    self.c.report(self.rule, "double", node, name, f"'{name}' is freed twice (on some path)") if name not in self.c.raw_names else None
                state[name] = {"freed"}
                return
        if isinstance(node, VarNode):
            return self.use(state, node.name, node)
        if isinstance(node, (IndexNode, IndexAssignNode)) and isinstance(node.var_name, str):
            self.use(state, node.var_name, node)
        for key, value in vars(node).items():
            if not key.startswith("sem_") and isinstance(value, (ASTNode, list, tuple)):
                self.reads(value, state)

    @staticmethod
    def join(a, b):
        if a is None:
            return b
        if b is None:
            return a
        return {k: set(a.get(k, {"ok"})) | set(b.get(k, {"ok"})) for k in set(a) | set(b)}

    def block(self, stmts, state):
        """يرجع الحالة بعد الكتلة، أو None إن خرجت كل مساراتها."""
        mine = set()
        for s in stmts:
            if isinstance(s, DeferNode) and isinstance(s.stmt, FuncCallNode) and s.stmt.name == "free":
                mine.add(root(s.stmt.args[0])[0])
            state = self.stmt(s, state)
            if state is None:
                return None
        for name in mine:                       # ما أُجِّل في الكتلة يُنفَّذ عند نهايتها (كل دورة من الحلقة)
            if "deferred" in state.get(name, ()):
                state[name] = {"freed"}
        return state

    def stmt(self, s, state):
        if isinstance(s, DestructureNode):
            return self.block(getattr(s, "sem_expanded", None) or [], state)
        if isinstance(s, (AssignNode, ConstAssignNode)):
            self.reads(s.value_expr, state)
            keep = {"deferred"} & state.get(s.var_name, set())
            state[s.var_name] = {"ok"} | keep
            return state
        if isinstance(s, DeferNode):
            call = s.stmt
            if isinstance(call, FuncCallNode) and call.name == "free":
                name, whole = root(call.args[0])
                if whole:
                    if state.get(name, set()) & {"freed", "deferred"} and name not in self.c.raw_names:
                        self.c.report(self.rule, "double", s, name, f"'{name}' is freed twice (on some path)")
                    state[name] = {"deferred"}
                return state
            self.reads(call, state)
            return state
        if isinstance(s, ReturnNode):
            self.reads([s.value_expr, s.error_expr], state)
            name, whole = root(s.value_expr) if s.value_expr is not None else (None, False)
            if whole and "deferred" in state.get(name, ()) and holds(getattr(s.value_expr, "sem_type", None), ("list", "dict", "str")):
                self.c.report(self.rule, "after_free", s, name, f"'{name}' is returned and freed by closure")
            return None
        if isinstance(s, (BreakNode, ContinueNode)):
            self.jumps.append(state) if hasattr(self, "jumps") else None
            return None
        if isinstance(s, IfNode):
            self.reads(s.condition, state)
            other = s.else_body if isinstance(s.else_body, list) else [s.else_body]
            return self.join(self.block(s.body, copy_state(state)), self.block(other, copy_state(state)))
        if isinstance(s, SwitchNode):
            self.reads(s.expr, state)
            out = None if any(c.is_default for c in s.cases) else copy_state(state)
            for c in s.cases:
                out = self.join(out, self.block(c.body, copy_state(state)))
            return out
        if isinstance(s, (WhileNode, ForInNode)):
            self.reads(s.iterable_expr if isinstance(s, ForInNode) else s.condition, state)
            saved, out = getattr(self, "jumps", None), state
            for _ in range(2):
                self.jumps = []
                start = copy_state(out)
                if isinstance(s, WhileNode):
                    self.reads(s.condition, start)
                end = self.block(s.body, start)
                for j in self.jumps:
                    end = self.join(end, j)
                out = self.join(out, end)
            self.jumps = saved if saved is not None else []
            return out
        if isinstance(s, UnsafeBlockNode):
            return self.block(s.body, state)
        self.reads(s, state)
        return state


def copy_state(state):
    return {k: set(v) for k, v in state.items()}


def analyse(path, code=None):
    c = Checker(path, code)
    c.check_raw("AB")
    c.check_a()
    a_edits, c.edits = c.edits, []
    c.check_b()
    return c, a_edits, c.edits


if __name__ == "__main__":
    as_json = "--json" in sys.argv
    for path in [a for a in sys.argv[1:] if not a.startswith("--")]:
        try:
            c, _, _ = analyse(path)
        except (CompilationFailed, CompilerError) as e:
            print(f"{path}: does not compile today: {str(e).strip().splitlines()[0]}")
            continue
        print(f"{path}: {len(c.found)} finding(s)")
        for item in c.found:
            print("   ", *item)
