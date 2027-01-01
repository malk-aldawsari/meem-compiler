# my_compiler/memory_check.py
"""
تحليلة الهروب الواحدة (0.13.0، docs/design-memory-visibility.md القسم 4). تحذيراتها تقاعدت في 0.21.0 (ownership.py). تعمل على الشجرة المنوَّعة بعد التحليل الدلالي، ولا تغيّر معنى البرنامج.

1. **ملخص لكل دالة** (summaries): هل ترجع حجزاً جديداً دائماً (returns_fresh)، وأي معاملاتها قد تحتفظ بها (retains):
   تُرجعها، أو تخزّنها في حاوية أو حقل أو عام، أو تمررها إلى ما يحتفظ (دالة كذلك، أو خارجي، أو مؤشر دالة). المولّد يستعمله
   في تحرير المؤقتات (codegen.temp_kind): ناتج دالة ترجع جديداً، ووسيط دالة لا تحتفظ بمعاملها.
2. **E0472 التسريب المؤكد** (الدرجة 1): حجز ضمني يُسند إلى محلي في دالة، والمحلي لا يهرب، ولا يُذكر في أي حرر.
3. **E0471 ما لا يُثبت تحريره**: محلي يُحرَّر في بعض المسارات (حرر داخل فرع، أو بعد خروج مبكر)، أو يُعاد إسناده في حلقة ولا
   يُحرَّر السابق (المستوى الأعلى، أو حرر بعد الحلقة)، أو قائمة من تقسيم يحررها حرر وتبقى أجزاؤها.

الهروب (القسم 4): يُرجَع، أو يُسند إلى اسم آخر أو عام، أو يُخزَّن في حاوية أو حقل أو هيكل، أو يُمرَّر إلى دالة قد تحتفظ
بمعاملها أو إلى خارجي (قرار المالك 6: تسليم دائم) أو مؤشر دالة، أو يُصنع منه عرض (جزء، قص_الفراغات، نص(نص)...). وكل
ما لا يُعرف حكمه هروب: التحليلة تسكت حين تشك.
"""
from .ast_nodes import (
    ASTNode, TypeExpr, VarNode, StringNode, BinaryOpNode, ListNode, DictNode, FuncCallNode, AssignNode, ReturnNode,
    IndexAssignNode, AugAssignNode, SetFieldNode, StructInitNode, GetFieldNode, IndexNode, ForInNode, WhileNode, IfNode,
    SwitchNode, CaseNode, DeferNode, FuncDefNode, BreakNode, ContinueNode, BoolNode, NoneNode,
    UnaryOpNode, CallExprNode, UnsafeBlockNode,
)
from .builtin_funcs import BUILTINS

# مدمجات تبني نصاً أو حاوية جديدة من الافتراضي (نص لغير النص؛ نسخ للقائمة والقاموس والنص)
FRESH_BUILDERS = frozenset({"str", "replace", "upper", "lower", "join", "concat", "split", "keys",
                            "values", "copy"})
# مدمجات تقرأ وسيطها أو تنسخه، فلا يهرب إليها (الحاوية الأولى في اضف وادرج واحذف تُعدَّل في مكانها ولا تهرب)
READERS = frozenset({"print", "len", "contains", "find", "starts_with", "ends_with", "parse", "replace",
                     "upper", "lower", "split", "join", "concat", "copy", "keys", "values", "list_of", "sort", "sorted", "swap",
                     "reverse", "reserve", "error_name", "message", "errno"})
CONTAINER_FIRST = frozenset({"append", "insert", "remove", "sort_by"})
HEAP_KINDS = ("list", "dict")
NOUNS = {"str": "the str", "list": "the list", "dict": "the map"}


def heap_kind(t):
    if t == "str":
        return "str"
    if isinstance(t, tuple) and t and t[0] in HEAP_KINDS:
        return t[0]
    return None


def kids(node):
    for key, value in vars(node).items():
        if key.startswith("sem_") or key in ("instances", "return_types", "expected_type", "return_type", "params"):
            continue
        for item in (value if isinstance(value, (list, tuple)) else [value]):
            if isinstance(item, ASTNode) and not isinstance(item, TypeExpr):
                yield item


BLOCK_ATTRS = {ForInNode: ("body",), WhileNode: ("body",), IfNode: ("body", "else_body"), SwitchNode: ("cases",),
               UnsafeBlockNode: ("body",)}


def inner(node):
    """أبناء العقدة بلا كتل الجمل التي يزورها walk_blocks بمسارها (جسم الحلقة والفرع وحالات)."""
    skip = BLOCK_ATTRS.get(type(node), ())
    for key, value in vars(node).items():
        if key in skip or key.startswith("sem_") or key in ("instances", "return_types", "expected_type", "return_type",
                                                             "params"):
            continue
        for item in (value if isinstance(value, (list, tuple)) else [value]):
            if isinstance(item, ASTNode) and not isinstance(item, TypeExpr):
                yield item


def concat_parts(node):
    parts, stack = [], [node]
    while stack:
        e = stack.pop()
        if isinstance(e, BinaryOpNode) and e.op == "+" and getattr(e, "sem_type", None) == "str":
            stack += [e.left, e.right]
        else:
            parts.append(e)
    return parts


class Summary:
    def __init__(self, info):
        self.info = info
        self.node = info["node"]
        self.returns_fresh = False
        params = getattr(self.node, "params", None) or []
        self.params = [p[0] for p in params]
        taken = getattr(self.node, "take_params", ())
        self.retains = [p in taken for p in self.params]
        self.extern = bool(info.get("extern"))
        if self.extern:
            self.retains = [True] * len(self.params)        # خارجي: تسليم دائم (قرار المالك 6)

    def body(self):
        inst = list(getattr(self.node, "instances", {}).values())
        return inst[0] if inst and isinstance(inst[0], list) else None


class MemoryCheck:
    def __init__(self, analyzer):
        self.an = analyzer
        self.summaries = {}         # اسم الدالة (الداخلي) -> Summary
        self.blocks = {}            # هوية قائمة الجمل -> القائمة (walk_blocks)

    # ------------------------------------------------------------------ ما يحجز
    def fresh_kind(self, expr):
        """نوع الحجز الجديد ("str"/"list"/"dict") إن كان التعبير حجزاً ضمنياً من الافتراضي، وإلا None."""
        t = getattr(expr, "sem_type", None)
        kind = heap_kind(t)
        if kind is None:
            return None
        if isinstance(expr, BinaryOpNode):
            if expr.op != "+" or kind != "str" or all(isinstance(p, StringNode) for p in concat_parts(expr)):
                return None
            return "str"
        if isinstance(expr, (ListNode, DictNode)):
            return kind
        if isinstance(expr, FuncCallNode) and not getattr(expr, "sem_allocator_last", False):
            if expr.name in self.summaries:
                return kind if self.summaries[expr.name].returns_fresh else None
            if expr.name in FRESH_BUILDERS and BUILTINS.get(expr.name) is not None:
                if expr.name == "str" and expr.args and getattr(expr.args[0], "sem_type", None) == "str":
                    return None
                return kind
        return None

    # ------------------------------------------------------------------ الهروب
    def escapes_through(self, var, parent, slot):
        """هل ظهور المتغير var هنا يجعله يهرب؟ (القسم 4). ما لا يُعرف: نعم."""
        if parent is None:
            return False                    # جملة وحدها: قيمة لا تُستعمل
        if isinstance(parent, ReturnNode):
            return True
        if isinstance(parent, AssignNode):
            return slot is parent.value_expr and parent.var_name != var
        if isinstance(parent, AugAssignNode):
            return False                    # += ينسخ في مخزن الأيسر
        if isinstance(parent, FuncCallNode):
            name = parent.name
            if name == "free":
                return False
            index = next((i for i, a in enumerate(parent.args) if a is slot), None)
            if name in self.summaries:
                s = self.summaries[name]
                return index is None or index >= len(s.retains) or s.retains[index]
            if BUILTINS.get(name) is None:
                return True                 # مؤشر دالة أو اسم لا يُعرف
            if name in CONTAINER_FIRST:
                return index != 0           # الحاوية تُعدَّل في مكانها؛ ما يُضاف إليها يهرب
            return name not in READERS
        if isinstance(parent, IndexAssignNode):
            return slot is parent.value_expr
        if isinstance(parent, SetFieldNode):
            return slot is parent.value_expr
        if isinstance(parent, (StructInitNode, ListNode, DictNode, CallExprNode)):
            return True
        if isinstance(parent, (BinaryOpNode, UnaryOpNode, GetFieldNode, IndexNode, ForInNode, WhileNode, IfNode,
                               SwitchNode, DeferNode, CaseNode)):
            return False
        return True

    def uses(self, body, var):
        """(يهرب؟، مواضع حرر(var)) في جسم، بلا الدوال المعرَّفة داخله."""
        escaped, frees = [False], []

        def walk(node, parent, path):
            if isinstance(node, FuncDefNode):
                return
            if isinstance(node, VarNode) and node.name == var:
                if self.escapes_through(var, parent, node):
                    escaped[0] = True
            if (isinstance(node, FuncCallNode) and node.name == "free" and node.args
                    and isinstance(node.args[0], VarNode) and node.args[0].name == var):
                frees.append(path)
            for child in inner(node):
                walk(child, node, path)
        self.walk_blocks(body, walk)
        return escaped[0], frees

    def walk_blocks(self, body, visit, path=()):
        """يزور كل عقدة ومعها مسار الكتلة: سلسلة (هوية القائمة، الموضع، النوع) حيث النوع loop/cond/defer/plain."""
        self.blocks[id(body)] = body
        for index, statement in enumerate(body):
            here = path + ((id(body), index, "plain"),)
            if isinstance(statement, DeferNode):
                # خاتمه_عند_خطأ تُنفَّذ على مسار الخطأ وحده: ليست تحريراً على كل مسار
                here = path + ((id(body), index, "defer_err" if statement.on_error else "defer"),)
            visit(statement, None, here)
            for kind, block in self.child_blocks(statement):
                self.walk_blocks(block, visit, here + ((id(block), -1, kind),))

    @staticmethod
    def child_blocks(statement):
        if isinstance(statement, (ForInNode, WhileNode)):
            return [("loop", statement.body)]
        if isinstance(statement, IfNode):
            blocks = [("cond", statement.body)]
            if statement.else_body:
                blocks.append(("cond", statement.else_body if isinstance(statement.else_body, list)
                               else [statement.else_body]))
            return blocks
        if isinstance(statement, SwitchNode):
            return [("cond", case.body) for case in statement.cases]
        if isinstance(statement, UnsafeBlockNode):
            return [("plain", statement.body)]
        return []

    # ------------------------------------------------------------------ الملخصات
    def build_summaries(self):
        infos = [i for i in self.an.function_infos if i.get("extern") or i["instances"]]
        for info in infos:
            self.summaries[info["node"].name] = Summary(info)
        for _ in range(4):                  # نقطة ثابتة: يرجع جديداً (من خطأ إلى صواب)، ويحتفظ (من خطأ إلى صواب)
            changed = False
            for s in self.summaries.values():
                body = s.body()
                if s.extern or body is None:
                    continue
                for i, p in enumerate(s.params):
                    if not s.retains[i]:
                        escaped, _ = self.uses(body, p)
                        if escaped:
                            s.retains[i] = changed = True
                fresh = self.returns_fresh(body, s)
                if fresh and not s.returns_fresh:
                    s.returns_fresh = changed = True
            if not changed:
                break

    def returns_fresh(self, body, summary):
        rets, assigns = [], {}

        def walk(node, parent, path):
            if isinstance(node, FuncDefNode):
                return
            if isinstance(node, ReturnNode) and node.value_expr is not None:
                rets.append(node.value_expr)
            if isinstance(node, AssignNode):
                assigns.setdefault(node.var_name, []).append(node.value_expr)
            for child in inner(node):
                walk(child, node, path)
        self.walk_blocks(body, walk)
        if not rets:
            return False
        for e in rets:
            if self.fresh_kind(e) is not None:
                continue
            if (isinstance(e, VarNode) and e.name not in summary.params and e.name in assigns
                    and all(self.fresh_kind(v) is not None for v in assigns[e.name])):
                escaped = self.escapes_other_than_return(body, e.name)
                if not escaped:
                    continue
            return False
        return True

    def escapes_other_than_return(self, body, var):
        escaped = [False]

        def walk(node, parent, path):
            if isinstance(node, FuncDefNode):
                return
            if isinstance(node, VarNode) and node.name == var and not isinstance(parent, ReturnNode):
                if self.escapes_through(var, parent, node):
                    escaped[0] = True
            for child in inner(node):
                walk(child, node, path)
        self.walk_blocks(body, walk)
        return escaped[0]

    # ------------------------------------------------------------------ التحذيرات
    def run(self, program, nodes):
        self.build_summaries()
        self.annotate()

    def is_main_module(self, module_key):
        """هل هذه وحدة البرنامج الرئيسي (أو ملفٌ واحد بلا وحدات)؟"""
        context = self.an.contexts.get(module_key) if module_key is not None else None
        return context is None or context["module"].is_main

    def is_std(self, module_key):
        context = self.an.contexts.get(module_key) if module_key is not None else None
        return context is not None and context["module"].is_std

    def annotate(self):
        """للمولّد: كل نداء دالة ترجع حجزاً جديداً، والوسائط التي لا تحتفظ بها دالتها (تحرير المؤقتات، القسم 5.2)."""
        def walk(node):
            if isinstance(node, FuncCallNode) and node.name in self.summaries:
                s = self.summaries[node.name]
                if s.returns_fresh:
                    node.sem_returns_fresh = True
                node.sem_temp_args = tuple(i for i, kept in enumerate(s.retains) if not kept and i < len(node.args))
            for child in kids(node):
                walk(child)
        for s in self.summaries.values():
            body = s.body()
            for inst in getattr(s.node, "instances", {}).values():
                if isinstance(inst, list):
                    for statement in inst:
                        walk(statement)
        for context in self.an.contexts.values():
            for statement in context["module"].nodes:
                walk(statement)
        if not self.an.contexts:
            for statement in getattr(self.an, "_plain_nodes", []):
                walk(statement)
