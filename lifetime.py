# my_compiler/lifetime.py
"""
نموذج الذاكرة 3 (docs/design-memory-3.md): القيمة الديناميكية (dynlist، dynmap، وما يحويهما) لها اسم واحد
يملكها في كل لحظة، ويجب أن تُنقل أو تُحرَّر على كل طريق.

الفحص تدفّق على جسم الدالة بترتيب تنفيذه، ولكل اسم في كل موضع حالة **واحدة مؤكدة**:
    own    يملك قيمة (وسطر أخذها)
    gone   نُقلت أو حُرّرت (كيف، وأين)
    maybe  نُقلت على طريق دون آخر، وclosure free تنتظرها: لا يُستعمل الاسم بعدها، والتحرير يقرره التشغيل (الخانة المنقولة فارغة)
    void   لا قيمة له بعد، أو فشل النداء الذي يعطيها: تحريره وعدمه سواء
والقاعدتان اللتان تُبقيانها مؤكدة: طريقان يلتقيان بـ own و gone خطأ (ما لم تكن له closure free)، ودورة حلقة تنتهي بغير ما بدأت به خطأ. فلا يلزم المرور على الحلقة
مرتين، ولا يوجد «ربما». (في 0.21.0 كان النقل في الحلقة يُستنتج من مواضع الأسماء، وفاتته q = copy(q) في أولها.)

ما لا اسم له (ناتج نداء لم يُحفظ) يحرّره المجمّع عند نهاية جملته، وكذلك ما يُستبدل في حقل أو عنصر، أو عبر معامل &.
"""
import re

from . import lang_types
from .ast_nodes import (
    ASTNode, TypeExpr, VarNode, IndexNode, GetFieldNode, RefNode, FuncCallNode, CallExprNode, ListNode, ArrayNode, TupleNode, DictNode,
    StructInitNode, AssignNode, ConstAssignNode, IndexAssignNode, SetFieldNode, AugAssignNode, DerefAssignNode, DestructureNode,
    ReturnNode, UnsafeBlockNode, IfNode, SwitchNode, WhileNode, ForInNode, DeferNode, StructDefNode, EnumDefNode, BreakNode,
    ContinueNode, TaggedUnionPatternNode, ValuePartNode, ErrorPartNode, BoolNode, NoneNode, BinaryOpNode, UnaryOpNode,
)
from .builtin_funcs import BUILTINS
from .ownership import HIDDEN, MUTATORS, is_place, is_raw, root


LOST = ("gone", "maybe")


def mentions(node, name):
    """هل يقرأ التعبير هذا الاسم؟"""
    if isinstance(node, (list, tuple)):
        return any(mentions(x, name) for x in node)
    if not isinstance(node, ASTNode) or isinstance(node, TypeExpr):
        return False
    return root(node)[0] == name if isinstance(node, VarNode) else getattr(node, "var_name", None) == name or any(
        mentions(v, name) for k, v in vars(node).items() if not k.startswith("sem_") and isinstance(v, (ASTNode, list, tuple)))


class Lifetime:
    def __init__(self, check, body):
        self.check, self.body, self.an = check, body, check.an
        self.params = body.params
        self.blocks = []            # لكل كتلة جارية: ما أُجِّل فيها بـ closure
        self.loops = []             # (عمق الكتل عند دخولها، حالات stop، حالات skip، كم حلقة وmatch حولها وهي معها)
        self.read_only = []         # (الاسم، لماذا، السطر): ما تمرّ عليه حلقة أو فكّه match، لا يتغير حتى تنتهي
        self.borrowed = {}          # متغير حلقة أو رابط: الاسم الذي هو جزء منه
        self.pairs = {}             # اسم الخطأ في «value, err = f()» -> أسماء القيم
        self.muted = set()          # بُلِّغ عنه مرة، فلا يُكرَّر أثره
        self.given = {s.var for s in body.stores if s.whole}     # ما يُنقل في موضع ما: closure free لا تصلح له
        self.closing = False        # تُنفَّذ الآن closure أُجِّلت
        self.settled = {}           # آخر موضع نُقل فيه الاسم أو حُرّر، لرسالة «على طريق دون آخر»

    def run(self):
        state = self.block(self.body.body, {})
        if state is not None:
            self.leave(state, None)

    # ------------------------------------------------------------- أي الأسماء تُتبَّع

    def tracked(self, name):
        if name is None or name == "_" or name.startswith(HIDDEN) or name in self.params or name in self.body.manual:
            return False
        return self.check.dynamic(self.body.types.get(name))

    def say(self, kind, node, name, **parts):
        if name in self.muted:
            return
        self.muted.add(name)
        self.check.refuse(kind, node, name, **parts)

    def what(self, name):
        """الحقل الذي فيه الديناميكي، لرسالة النسيان؛ أو None."""
        return self.check.dynamic_part(self.body.types.get(name))

    # ------------------------------------------------------------- الحالة

    def use(self, state, name, node):
        """قراءة اسم: يجب أن تكون قيمته فيه."""
        if self.tracked(name):
            at = state.get(name)
            if at is not None and at[0] in LOST:
                self.say("used", node, name, how=at[1], line=at[2])

    def change(self, state, name, node, free=False):
        """تعديل أو نقل أو تحرير: ممنوع أثناء حلقة عليه أو match."""
        if self.body.types.get(name) == "str":
            return                      # نص لا يتغير في مكانه: الحلقة تمسك ما بدأت به (sem_hold)
        for held, why, line in self.read_only:
            if held == name and name is not None:
                self.say("changes", node, name, why=why, line=line, free=free)
                return

    def give(self, state, node, where):
        """القيمة تُؤخذ من هذا التعبير إلى مالك آخر: اسم كامل يُنقل، وما هو جزء من غيره يحتاج copy."""
        t = getattr(node, "sem_type", None)
        if not is_place(node):
            return self.expr(node, state)
        name, whole = root(node)
        if name is None or name.startswith(HIDDEN):
            return self.expr(node, state)
        if name in self.params and whole and self.container(t) or (name in self.params or name in self.borrowed) and self.check.dynamic(t):
            # معامل list[T] قد يكون dynlist عند المستدعي: لا يُشارَك ولا يُنقل
            self.expr(node, state)
            self.say("not_yours", node, name, shown=self.check.text(node), why="param" if name in self.params else "item",
                     owner=self.borrowed.get(name))
            return
        if not self.tracked(name) or not (whole or self.check.dynamic(t)):
            return self.expr(node, state)
        if not whole:
            self.expr(node, state)
            self.say("part", node, name, shown=self.check.text(node))
            return
        self.use(state, name, node)
        self.change(state, name, node)
        node.sem_own = "move"           # وclosure free(name) تجد خانته فارغة على هذا الطريق، فلا تفعل شيئاً
        state[name] = ("gone", where, node.line)
        self.settled[name] = (where, node.line)

    @staticmethod
    def container(t):
        if lang_types.is_optional(t):
            t = t[1]
        return isinstance(t, tuple) and bool(t) and t[0] in ("list", "dict")

    def pending(self, name):
        """هل عليه closure free لم تُنفَّذ بعد؟"""
        return any(isinstance(d.stmt, FuncCallNode) and d.stmt.name == "free" and d.stmt.args and root(d.stmt.args[0]) == (name, True)
                   for block in self.blocks for d in block)

    def join(self, a, b, node, what="branch"):
        """
        حالتان تلتقيان بعد فرعين. واحدة فقط إن خرج الآخر. ونقل في فرع دون الآخر خطأ، إلا أن تنتظره closure free: هي تحرّر ما لم
        يُنقل (maybe)، والاسم لا يُستعمل بعدها.
        """
        if a is None or b is None:
            return a if b is None else b
        out = {}
        for name in {*a, *b}:
            x, y = a.get(name, ("void", None, 0)), b.get(name, ("void", None, 0))
            if x[0] == y[0] or y[0] == "void":
                out[name] = x
            elif x[0] == "void":
                out[name] = y
            else:
                gone = x if x[0] in LOST else y
                if "maybe" in (x[0], y[0]) or self.pending(name):
                    out[name] = ("maybe", gone[1], gone[2])
                    continue
                self.say(what, node, name, how=gone[1], line=gone[2])
                out[name] = gone
        return self.appear(a, b, out, node)

    def appear(self, a, b, out, node):
        """اسم أخذ قيمة في فرع وحده، والآخر لم يعطه شيئاً: يبقى own، وتحريره على الطريقين صحيح (تحرير الفارغ لا شيء)."""
        return out

    # ------------------------------------------------------------- الخروج

    def undo(self, state, down_to, held=None):
        """
        ما أُجِّل في الكتل الجارية حتى هذه، بعكس ترتيبه، كما يُنفَّذ عند الخروج منها. held: كم من الحلقات وmatch يبقى جارياً بعد الخروج:
        return من داخل حلقة على q تنتهي بها الحلقة، فـ closure free(q) بعدها صحيحة.
        """
        saved = self.read_only
        if held is not None:
            self.read_only = saved[:held]
        for depth in range(len(self.blocks) - 1, down_to - 1, -1):
            block = self.blocks[depth]
            for k in range(len(block) - 1, -1, -1):
                rest, self.blocks[depth] = self.blocks[depth], block[:k]      # هذه لم تعد معلَّقة
                self.closing = True
                self.simple(block[k].stmt, state)
                self.closing = False
                self.blocks[depth] = rest
        self.read_only = saved

    def leave(self, state, node):
        """return أو نهاية الدالة: كل ما يُملك نُقل أو حُرّر."""
        for name in sorted(state, key=lambda n: state[n][2]):
            kind, _how, line = state[name]
            if kind != "own":
                continue
            at = self.birth(name) or node
            if node is not None and (name in self.settled or name in self.given or self.freed_somewhere(name)):
                self.say("path", node, name, line=self.settled.get(name, (None, None))[1])
            else:
                self.say("forgotten", at, name, what=self.what(name))

    def birth(self, name, loop=None):
        """الجملة التي تعطي الاسم قيمته (داخل الحلقة إن ذُكرت)."""
        found = self.body.of(name, "assign")
        if loop is not None:
            low, high = self.body.spans[id(loop)]
            found = [e for e in found if low < e.pos <= high] or found
        return found[0].node if found else None

    def freed_somewhere(self, name):
        return bool(self.body.of(name, "free", "defer_free"))

    # ------------------------------------------------------------- التعابير بترتيب التقييم

    def expr(self, node, state):
        if isinstance(node, (list, tuple)):
            for x in node:
                self.expr(x, state)
            return
        if not isinstance(node, ASTNode) or isinstance(node, TypeExpr):
            return
        if isinstance(node, VarNode):
            return self.use(state, root(node)[0], node)
        if isinstance(node, IndexNode):
            if isinstance(node.var_name, str):
                self.use(state, root(node)[0], node)
            else:
                self.expr(node.var_name, state)
            return self.expr(node.index_expr, state)
        if isinstance(node, GetFieldNode):
            return None if getattr(node, "sem_enum_value", None) is not None else self.expr(node.obj_expr, state)
        if isinstance(node, RefNode):
            return self.lend(node, state)
        if isinstance(node, FuncCallNode):
            return self.call(node, state)
        if isinstance(node, (ListNode, ArrayNode, TupleNode)):
            for e in node.elements:
                self.give(state, e, "the tuple" if isinstance(node, TupleNode) else "the list")
            return
        if isinstance(node, DictNode):
            for k, v in zip(node.keys, node.values):
                self.expr(k, state)
                self.give(state, v, "the map")
            return
        if isinstance(node, StructInitNode):
            return self.build(node, state)
        if isinstance(node, CallExprNode):
            if getattr(node, "sem_tagged_union_ctor", None) or getattr(node, "sem_generic_struct", None):
                return self.build(node, state)
            self.expr(node.callee, state)
            return self.arguments(node, state)
        for key, value in list(vars(node).items()):
            if not key.startswith("sem_") and key != "expected_type" and isinstance(value, (ASTNode, list, tuple)):
                self.expr(value, state)

    def build(self, node, state):
        name = getattr(node, "name", None) or getattr(node, "struct_name", None)
        if name is None and isinstance(getattr(node, "callee", None), GetFieldNode):
            name = node.callee.field_name
        shown = f"'{lang_types.struct_display(name)}'" if name else "a struct"
        for e in node.args:
            self.give(state, e, shown)

    def lend(self, node, state):
        name, _whole = root(node)
        place = node.place_expr
        if not isinstance(place, VarNode):
            self.expr(place, state)
        self.use(state, name, node)
        self.writes(state, name, node)

    def writes(self, state, name, node):
        """كتابة في الاسم أو في جزء منه."""
        if name in self.borrowed:
            if self.check.dynamic(self.body.types.get(name)):
                self.say("item", node, name, owner=self.borrowed[name])
            return
        self.change(state, name, node)

    def arguments(self, node, state):
        for a in node.args:
            self.expr(a, state)

    def call(self, node, state):
        if getattr(node, "sem_field_args", None) is not None or getattr(node, "sem_tagged_union_ctor", None):
            return self.build(node, state)
        name = node.name
        builtin = BUILTINS.get(name) if self.check.functions.get(name) is None else None
        if builtin is None:
            return self.arguments(node, state)
        if name == "free" and node.args:
            return self.free(node, state)
        if name in MUTATORS and node.args:
            first = node.args[0]
            var, _whole = root(first)
            self.expr(first, state)
            for i, a in enumerate(node.args[1:], 1):
                if name in ("append", "insert") and i == (1 if name == "append" else 2):
                    self.give(state, a, f"'{self.check.text(first)}'")
                else:
                    self.expr(a, state)
            self.writes(state, var, node)
            return
        if name == "new" and node.args:
            self.give(state, node.args[0], "a slot")
            return self.expr(node.args[1:], state)
        self.expr(node.args, state)

    def free(self, node, state):
        target = node.args[0]
        name, whole = root(target)
        self.expr(node.args[1:], state)
        t = getattr(target, "sem_type", None)
        if is_raw(t) or name is None and not is_place(target) or name in self.body.manual or len(node.args) > 1 or getattr(node, "sem_own_manual", False):
            return self.expr(target, state)
        if is_raw(self.body.types.get(name)):
            return self.expr(target, state)         # ما وراء مؤشر (p.name) داخل danger
        if name in self.params or name in self.borrowed:
            return self.say("free_borrowed", node, name, why="param" if name in self.params else "item")
        if not whole:
            return self.say("free_part", node, name, shown=self.check.text(target))
        if not self.tracked(name):
            return self.say("free_plain", node, name)
        at = state.get(name)
        if at is not None and at[0] in LOST:
            if self.closing and at[1] != "free":
                state[name] = ("gone", at[1], at[2])        # نُقل على هذا الطريق: لا شيء تحرّره
                return None
            # closure free(q) ثم free(q): خطأ إلا أن تأخذ q قيمة جديدة بينهما، فتحرّرها closure
            return self.say("twice" if at[1] == "free" else "free_moved", node, name, how=at[1], line=at[2])
        self.change(state, name, node, free=True)
        state[name] = ("gone", "free", node.line)
        self.settled[name] = ("free", node.line)

    # ------------------------------------------------------------- الجمل

    def block(self, stmts, state):
        """الحالة بعد الكتلة، أو None إن خرجت كل طرقها."""
        self.blocks.append([])
        try:
            for k, s in enumerate(stmts):
                saved = self.read_only
                if self.last_free(stmts, k):
                    self.read_only = []
                state = self.stmt(s, state)
                self.read_only = saved
                if state is None:
                    return None
            self.undo(state, len(self.blocks) - 1)
            return state
        finally:
            self.blocks.pop()

    @staticmethod
    def freed_name(s):
        """الاسم الذي تحرّره الجملة free(x)، أو None."""
        if isinstance(s, FuncCallNode) and s.name == "free" and len(s.args) == 1:
            name, whole = root(s.args[0])
            return name if whole else None
        return None

    def last_free(self, stmts, k):
        """free(q) داخل حلقة على q، ثم return في كتلتها: لا دورة بعدها. ولا يُذكر q ولا ما أُخذ منه فيما بقي حتى الخروج."""
        name = self.freed_name(stmts[k])
        if name is None or not any(held == name for held, _why, _line in self.read_only):
            return False
        rest = stmts[k + 1:]
        while rest and self.freed_name(rest[0]) is not None:
            rest = rest[1:]
        if not rest or not isinstance(rest[0], ReturnNode):
            return False
        family, grew = {name}, True
        while grew:
            more = {n for n, owner in self.borrowed.items() if owner is not None and re.split(r"[.\[]", owner)[0] in family} - family
            family, grew = family | more, bool(more)
        after = stmts[k + 1:len(stmts) - len(rest) + 1] + [d.stmt for block in self.blocks for d in block]
        return not any(mentions(x, n) for x in after for n in family)

    def assign(self, s, state):
        name = s.var_name
        told = len(self.muted)
        at = state.get(name)
        reads_itself = at is not None and at[0] == "own" and mentions(s.value_expr, name)
        self.give(state, s.value_expr, "the names beside it" if name.startswith(HIDDEN) else f"'{name}'")
        if len(self.muted) > told:
            self.muted.add(name)                # أثر الخطأ السابق لا يُبلَّغ
        if name in self.borrowed:               # متغير حلقة أو رابط: ما فيه ديناميكي للقراءة، وغيره نسخته لدورته (0.21.2)
            if self.check.dynamic(self.body.types.get(name)):
                self.say("item", s, name, owner=self.borrowed[name])
            return
        self.change(state, name, s)
        if self.tracked(name):
            at = state.get(name)
            if at is not None and at[0] == "own":
                self.say("overwrite", s, name, itself=reads_itself)
            elif at is not None and at[0] == "maybe":
                self.say("branch", s, name, how=at[1], line=at[2])
            state[name] = ("own", None, s.line)
            s.sem_dynamic = True

    def simple(self, s, state):
        """جملة بلا فروع."""
        if isinstance(s, (AssignNode, ConstAssignNode)):
            return self.assign(s, state)
        if isinstance(s, IndexAssignNode):
            name = s.var_name if isinstance(s.var_name, str) else root(s.var_name)[0]
            self.give(state, s.value_expr, f"'{self.check.text(IndexNode(s.var_name, s.index_expr))}'")
            if isinstance(s.var_name, str):
                self.use(state, name, s)
            else:
                self.expr(s.var_name, state)
            self.expr(s.index_expr, state)
            return self.writes(state, name, s)
        if isinstance(s, SetFieldNode):
            self.give(state, s.value_expr, f"'{self.check.text(s.obj_expr)}.{s.field_name}'")
            self.expr(s.obj_expr, state)
            return self.writes(state, root(s.obj_expr)[0], s)
        if isinstance(s, AugAssignNode):
            self.expr(s.target, state)
            self.expr(s.value_expr, state)
            return self.writes(state, root(s.target)[0], s)
        if isinstance(s, DerefAssignNode):
            self.give(state, s.value_expr, "a slot")
            return self.expr(s.target, state)
        self.expr(s, state)

    def stmt(self, s, state):
        if isinstance(s, DestructureNode):
            for part in getattr(s, "sem_expanded", None) or []:
                self.simple(part, state)
            values = [p.var_name for p in s.sem_expanded or [] if isinstance(p, AssignNode) and not isinstance(p.value_expr, ErrorPartNode)]
            for p in s.sem_expanded or []:
                if isinstance(p, AssignNode) and isinstance(p.value_expr, ErrorPartNode):
                    self.pairs[p.var_name] = values
            return state
        if isinstance(s, UnsafeBlockNode):
            return self.block(s.body, state)
        if isinstance(s, DeferNode):
            again = self.freed_name(s.stmt)
            if again is not None and self.tracked(again) and self.pending(again):
                self.say("twice", s, again, how="free", line=next(
                    d.line for block in self.blocks for d in block if self.freed_name(d.stmt) == again))
            self.blocks[-1].append(s)
            target = s.stmt.args[0] if isinstance(s.stmt, FuncCallNode) and s.stmt.name == "free" and s.stmt.args else None
            if target is not None:
                name, whole = root(target)
                at = state.get(name)
                if whole and self.tracked(name) and at is not None and at[0] in LOST:
                    self.say("twice" if at[1] == "free" else "free_moved", s, name, how=at[1], line=at[2])
            return state
        if isinstance(s, ReturnNode):
            if s.value_expr is not None:
                saved, self.read_only = self.read_only, []      # return q من داخل حلقة على q: لا دورة بعدها
                self.give(state, s.value_expr, "the caller")
                self.read_only = saved
            self.expr(s.error_expr, state)
            self.undo(state, 0, 0)
            self.leave(state, s)
            return None
        if isinstance(s, (BreakNode, ContinueNode)):
            if self.loops:
                depth, stops, skips, held = self.loops[-1]
                self.undo(state, depth, held)
                (stops if isinstance(s, BreakNode) else skips).append((s, state))
            return None
        if isinstance(s, IfNode):
            self.expr(s.condition, state)
            yes, no = dict(state), dict(state)
            self.learn(s.condition, yes, no)
            other = s.else_body if isinstance(s.else_body, list) else [s.else_body] if s.else_body else []
            return self.join(self.block(s.body, yes), self.block(other, no), s)
        if isinstance(s, SwitchNode):
            return self.switch(s, state)
        if isinstance(s, (WhileNode, ForInNode)):
            return self.loop(s, state)
        if isinstance(s, (StructDefNode, EnumDefNode)):
            return state
        self.simple(s, state)
        return None if self.an.is_noreturn_call(s) else state

    def learn(self, condition, yes, no):
        """err != nil: القيمة التي معه لم تأت. وq == nil: لا شيء فيه."""
        if isinstance(condition, UnaryOpNode) and condition.op == "not":
            return self.learn(condition.expr, no, yes)
        if not isinstance(condition, BinaryOpNode):
            return None
        if condition.op == "and":
            self.learn(condition.left, yes, {})
            return self.learn(condition.right, yes, {})
        if condition.op == "or":
            self.learn(condition.left, {}, no)
            return self.learn(condition.right, {}, no)
        if condition.op not in ("==", "!="):
            return None
        sides = (condition.left, condition.right)
        var = next((x for x in sides if isinstance(x, VarNode)), None)
        if var is None or not any(isinstance(x, NoneNode) for x in sides):
            return None
        is_nil, is_set = (yes, no) if condition.op == "==" else (no, yes)
        for name in self.pairs.get(var.name, ()):
            if name in is_set:
                is_set[name] = ("void", None, 0)
        if var.name in is_nil and self.tracked(var.name) and is_nil[var.name][0] == "own":
            is_nil[var.name] = ("void", None, 0)

    def hold(self, node, why, line, names, body):
        """يشغّل الجسم والقيمة التي يمرّ عليها ثابتة، والأسماء المأخوذة منها للقراءة."""
        owner, _whole = root(node)
        saved = dict(self.borrowed)
        self.read_only.append((owner, why, line))
        for n in names:
            self.borrowed[n] = self.check.text(node) if is_place(node) else None
        try:
            return body()
        finally:
            self.read_only.pop()
            self.borrowed = saved

    def switch(self, s, state):
        self.expr(s.expr, state)
        complete = any(c.is_default for c in s.cases) or self.an.covers_enum(s) or getattr(s, "sem_error_switch", False)
        out = None if complete else dict(state)
        for case in s.cases:
            inside = dict(state)
            self.expr([p for p in case.patterns if not isinstance(p, TaggedUnionPatternNode)], inside)
            names = [n for n, _t in getattr(case, "sem_tu_bindings", None) or []]
            run = lambda c=case, i=inside: self.block(c.body, i)        # noqa: E731
            after = self.hold(s.expr, "match", s.line, names, run) if names else run()
            out = self.join(out, after, s)
        return out

    def loop(self, s, state):
        endless = isinstance(s, WhileNode) and isinstance(s.condition, BoolNode) and s.condition.value
        self.expr(s.iterable_expr if isinstance(s, ForInNode) else s.condition, state)
        start, stops, skips = dict(state), [], []
        self.loops.append((len(self.blocks), stops, skips, len(self.read_only) + isinstance(s, ForInNode)))
        inside = dict(start)
        try:
            if isinstance(s, ForInNode):
                end = self.hold(s.iterable_expr, "loop", s.line, [s.item_name], lambda: self.block(s.body, inside))
            else:
                end = self.block(s.body, inside)
        finally:
            self.loops.pop()
        after = dict(start)
        for node, back in [(s, end)] + skips:
            if back is not None:
                self.same_round(s, start, back, node, after)
        out = None if endless else after
        for node, left in stops:
            for name in [n for n in left if n not in start and left[n][0] == "own"]:
                # أُخذت في هذه الدورة، والحلقة تُترك: تبقى لما بعدها إن لم يكن للحلقة طريق آخر
                if not endless:
                    self.say("path", node, name) if name in self.settled or name in self.given else self.say(
                        "forgotten", self.birth(name) or node, name, what=self.what(name))
                    left[name] = ("gone", "free", node.line)
            out = self.join(out, left, node, "stop")
        return out

    def first_in(self, s, name):
        """أول ذكر للاسم داخل الحلقة."""
        low, high = self.body.spans[id(s)]
        return next((e for e in self.body.of(name) if low < e.pos <= high), None)

    def same_round(self, s, start, back, node, after):
        for name, at in back.items():
            was = start.get(name)
            if was is None or was[0] != "own":
                if at[0] == "own":              # أُخذت في هذه الدورة ولم تُترك: الدورة التالية تكتب فوقها
                    if node is not s and (name in self.settled or name in self.given):
                        self.say("path", node, name, line=self.settled.get(name, (None, None))[1], where="this round")
                    else:
                        self.say("forgotten", self.birth(name, s) or s, name, what=self.what(name), loop=True)
                elif at[0] in LOST and (was is None or was[0] == "void"):
                    # تُصنع في الدورة وتُترك فيها: فارغة في أول الدورة التالية وبعد الحلقة
                    first = self.first_in(s, name)
                    if first is not None and first.kind != "assign":
                        self.say("used", first.node, name, how=at[1], line=at[2])
                    after[name] = at
                continue
            if was[0] == "own" and at[0] in LOST:
                self.say("round", s, name, how=at[1], line=at[2])
