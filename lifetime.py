# my_compiler/lifetime.py
"""
نموذج الذاكرة في 0.22 (docs/design-memory-3.md): القيمة الديناميكية (dynlist، dynmap، وما يحويهما) لها اسم واحد يملكها في كل لحظة.
المجمّع يحرّرها عند نهاية صاحبها على كل طريق، أو حين يُكتب فوقها؛ وfree(x) تبكير لمن يريده. فالنسيان ليس خطأ، ولا التحرير أو
النقل على طريق دون آخر: الخانة المنقولة أو المحرَّرة فارغة، فتحريرها في الآخر لا يفعل شيئاً.

والخطأ أن يُستعمل ما قد لا يكون في اليد. الفحص تدفّق على جسم الدالة بترتيب تنفيذه، ولكل اسم في كل موضع حالة:
    own    يملك قيمة
    gone   نُقلت أو حُرّرت (كيف، وأين) على كل طريق إلى هنا، أو على بعضها
    void   لا قيمة له بعد، أو فشل النداء الذي يعطيها
واسم المكان (unit = &units[i]، docs/design-name-in-place.md) لا يملك، وحالته own ما دام أصله في مكانه. فإن تغيّر ما قد ينقله أو يزيله صار gone،
واستعماله بعدها خطأ: فالأصل مقفل حتى آخر استعمال للاسم، بلا حاجة إلى معرفة آخر استعمال.
والحلقة تُمرّ حتى تثبت حالة أولها: ما قد يضيع في دورة ضائع في أول التالية. (في 0.21.0 كان ذلك يُستنتج من مواضع الأسماء، وفاتته
q = copy(q) في أولها.)

ما لا اسم له (ناتج نداء لم يُحفظ) يُحرَّر عند نهاية جملته، وكذلك ما يُستبدل في حقل أو عنصر، أو عبر معامل &.
"""
import re

from . import lang_types
from .ast_nodes import (
    ASTNode, TypeExpr, VarNode, IndexNode, GetFieldNode, RefNode, FuncCallNode, CallExprNode, ListNode, ArrayNode, TupleNode, DictNode,
    StructInitNode, AssignNode, ConstAssignNode, IndexAssignNode, SetFieldNode, AugAssignNode, DerefAssignNode, DestructureNode,
    ReturnNode, UnsafeBlockNode, IfNode, SwitchNode, WhileNode, ForInNode, DeferNode, StructDefNode, EnumDefNode, BreakNode,
    ContinueNode, TaggedUnionPatternNode, TryNode, IfErrNode, ErrorValueNode, ListPartNode, BoolNode, NoneNode, BinaryOpNode, UnaryOpNode,
    BindNode, IfNilNode,
)
from .builtin_funcs import BUILTINS
from .ownership import HIDDEN, MOVES, MUTATORS, is_place, is_raw, item_of, meet, root


def mentions(node, name):
    """هل يقرأ التعبير هذا الاسم؟"""
    if isinstance(node, (list, tuple)):
        return any(mentions(x, name) for x in node)
    if not isinstance(node, ASTNode) or isinstance(node, TypeExpr):
        return False
    return root(node)[0] == name if isinstance(node, VarNode) else getattr(node, "var_name", None) == name or any(
        mentions(v, name) for k, v in vars(node).items() if not k.startswith("sem_") and isinstance(v, (ASTNode, list, tuple)))


NOTHING = ("void", None, 0)


class Stale(str):
    """لماذا لم يعد اسم المكان صالحاً: نص ما تغيّر."""


class PartTo(str):
    """إلى أين انتقل حقل من المتغير («return h.items»)؛ part نص الحقل، للرسالة."""

    def __new__(cls, where, part):
        out = super().__new__(cls, where)
        out.part = part
        out.paths = []                  # [(الحقول من الاسم إلى ما نُقل)]: قد تُرجع الجملة الواحدة حقلين
        return out


def path_of(node):
    """حقول الموضع من متغيره حتى أول فهرس: p.a.b[0].c ← ("a", "b")."""
    fields = []
    while isinstance(node, (GetFieldNode, IndexNode)):
        if isinstance(node, GetFieldNode) and is_raw(getattr(node.obj_expr, "sem_type", None)):
            fields = []                 # ما وراء مؤشر ليس في خانة الاسم
            node = node.obj_expr
            continue
        if isinstance(node, IndexNode):
            fields = []
            node = node.var_name
            if isinstance(node, str):
                return ()
        else:
            fields.insert(0, node.field_name)
            node = node.obj_expr
    return tuple(fields)


def fixed(state):
    """ما يجب أن يثبت من حالة أول الحلقة: ما ضاع، وأين قد يكون كل اسم مكان."""
    return {n: at[0] == "gone" or at[1] for n, at in state.items() if at[0] == "gone" or isinstance(at[1], frozenset)}


class Lifetime:
    def __init__(self, check, body):
        self.check, self.body, self.an = check, body, check.an
        self.params, self.places = body.params, body.places
        self.blocks = []            # لكل كتلة جارية: ما أُجِّل فيها بـ closure
        self.loops = []             # (عمق الكتل عند دخولها، حالات stop، حالات skip، كم حلقة وmatch حولها وهي معها)
        # (الاسم، لماذا، السطر، حقوله، نصه): ما تمرّ عليه حلقة أو فكّه match، لا يتغير حتى تنتهي. والقفل على الحقل لا على اسمه كله (0.25.0):
        # المرور على w.shots لا يمنع w.lost += 1، ويمنع ما هو فيها، وما هي فيه (w كله، و&w)
        self.read_only = []         # ومساراته، وهل هو نص (تمسك الحلقة ما بدأت به، فيتغير)
        self.borrowed_types = {}
        self.borrowed = {}          # متغير حلقة أو رابط: الاسم الذي هو جزء منه
        self.rounds = []            # أول سطر من كل حلقة تُمرّ مرة ثانية: ما ضاع فيها يُروى بأنه من دورة سابقة
        self.muted = set()          # بُلِّغ عنه مرة، فلا يُكرَّر أثره
        self.closing = False        # تُنفَّذ الآن closure أُجِّلت
        self.place_texts = {}       # اسم المكان: ما كُتب بعد & له
        self.returned = None        # قيمة return الجارية: منها وحدها تُنقل الحقول

    def run(self):
        self.block(self.body.body, {})

    # ------------------------------------------------------------- أي الأسماء تُتبَّع

    def type_of(self, name):
        """نوع الاسم هنا: لمتغير الحلقة والرابط نوعه في حالته، فالاسم الواحد قد يحمل نوعين في حالتين."""
        return self.borrowed_types.get(name) or self.body.types.get(name)

    def tracked(self, name):
        if name is None or name == "_" or name.startswith(HIDDEN) or name in self.params or name in self.places or name in self.body.manual:
            return False
        return self.check.dynamic(self.type_of(name))

    def say(self, kind, node, name, **parts):
        if name in self.muted:
            return
        self.muted.add(name)
        self.check.refuse(kind, node, name, **parts)

    # ------------------------------------------------------------- الحالة

    def use(self, state, name, node):
        """قراءة اسم: يجب أن تكون قيمته فيه."""
        if name in self.places:
            at = state.get(name)
            if at is not None and at[0] == "gone":
                again = any(at[2] >= max(first, getattr(node, "line", 0)) for first in self.rounds)
                self.say("stale", node, name, what=str(at[1]), line=at[2], again=again, place=self.place_texts.get(name, "..."))
            return
        if self.tracked(name):
            at = state.get(name)
            if at is not None and at[0] == "gone":
                again = any(at[2] >= max(first, getattr(node, "line", 0)) for first in self.rounds)
                self.say("used", node, name, how=at[1], line=at[2], again=again)

    def change(self, state, name, node, free=False, place=None):
        """تعديل أو نقل أو تحرير: ممنوع أثناء حلقة عليه أو match. place: الموضع الذي يتغير، وبلا ذلك الاسم كله."""
        if self.places:
            self.spoil(state, name, node, free, place)
        if self.body.types.get(name) == "str" and name not in self.places:
            return                      # نص لا يتغير في مكانه: الحلقة تمسك ما بدأت به (sem_hold)
        path = path_of(place) if place is not None else ()
        far = self.body.paths(place if place is not None else name) if self.places and name is not None else ()
        for held, why, line, fields, shown, whole, text in self.read_only:
            if held == name and name is not None and all(a == b for a, b in zip(path, fields)) \
                    and not (text and self.places) \
                    or held != name and not text and any(meet(a, b) is not None for a in far for b in whole):
                self.say("changes", node, name, why=why, line=line, free=free, held=shown, place=self.check.text(place) if place is not None and is_place(place) else None)
                return

    def spoil(self, state, name, node, moved, place):
        """
        تغيّر هذا الموضع: أسماء الأماكن التي قد ينتقل ما تشير إليه أو يزول لا تُستعمل بعده. الكتابة في الموضع نفسه أو فيما تحته لا تحرّكه؛ وما فوقه
        يحرّكه إن كان بينهما عنصر في حاوية أو ما داخل اختياري. moved: الموضع كله نُقل أو حُرّر.
        """
        if place is None:
            place = name
        written = node if isinstance(node, RefNode) else getattr(node, "value_expr", None)
        t = getattr(written, "sem_type", None)
        adds = isinstance(getattr(place, "sem_held", None), tuple) and place.sem_held[0] == "dict" and isinstance(node, IndexAssignNode)
        if not moved and not adds and isinstance(t, str) and t != "none":
            return                                      # عدد أو نص يُكتب في مكانه: لا شيء داخله له اسم، ولا يتحرك به شيء
        if isinstance(place, IndexNode) and isinstance(getattr(place, "sem_held", None), tuple) and place.sem_held[0] == "dict" and isinstance(node, IndexAssignNode):
            place = place.var_name                      # m[k] = v قد تضيف مفتاحاً، فينتقل ما في القاموس
        shown = place if isinstance(place, str) else self.check.text(place)
        changed = self.body.paths(place)
        for other, at in list(state.items()):
            if other not in self.places or other == name or at[0] == "gone":
                continue
            for a in at[1]:
                for w in changed:
                    how = meet(w, a)
                    if how == "far" or how is not None and moved or how == "inside" and any(step[0] in MOVES for step in a[len(w):]):
                        state[other] = ("gone", Stale(shown), getattr(node, "line", 0))

    def bind(self, s, state):
        """unit = &units[i]: القراءة في طريقه، ثم الاسم صالح من هنا."""
        place = s.value_expr.place_expr
        base = root(place)[0]
        self.expr(place, state)
        if base in self.borrowed:
            self.say("place_of_part", s, base, owner=self.borrowed[base])
        if not self.body.paths(place):
            self.say("place_of_part", s, base or s.var_name)
        self.place_texts[s.var_name] = self.check.text(place)
        state[s.var_name] = ("own", s.sem_paths, s.line)

    def give(self, state, node, where, parent=None):
        """القيمة تُؤخذ من هذا التعبير إلى مالك آخر: اسم كامل يُنقل، وما هو جزء من غيره يحتاج copy."""
        t = getattr(node, "sem_type", None)
        if not is_place(node):
            return self.expr(node, state)
        name, whole = root(node)
        if name is None or name.startswith(HIDDEN):
            return self.expr(node, state)
        lent = name in self.params or name in self.places
        if lent and whole and self.container(t) or (lent or name in self.borrowed) and self.check.dynamic(t):
            # معامل list[T] قد يكون dynlist عند المستدعي: لا يُشارَك ولا يُنقل
            self.expr(node, state)
            self.say("not_yours", node, name, shown=self.check.text(node), why="param" if name in self.params else "item",
                     owner=self.place_texts.get(name) if name in self.places else self.borrowed.get(name))
            return
        if not self.tracked(name) or not (whole or self.check.dynamic(t)):
            return self.expr(node, state)
        if not whole:
            self.expr(node, state)
            if (where == "the caller" or parent is not None and parent is self.returned) and self.last_field(node):
                # return p.items، وreturn p.items, p.name, nil (0.23.0): p متغير هذه الدالة وينتهي هنا، فالحقل يُنقل بلا نسخة، وبقية p تُحرَّر
                self.change(state, name, node)
                node.sem_own = "move_part"
                at = state.get(name)
                to = PartTo("the caller", self.check.text(node))
                to.paths = (at[1].paths if at is not None and isinstance(at[1], PartTo) else []) + [path_of(node)]
                state[name] = ("gone", to, node.line)
                return
            self.say("part", node, name, shown=self.check.text(node))
            return
        self.use(state, name, node)
        self.change(state, name, node)
        node.sem_own = "move"           # وclosure free(name) تجد خانته فارغة على هذا الطريق، فلا تفعل شيئاً
        state[name] = ("gone", where, node.line)

    def other_part(self, state, node):
        """في جملة return نفسها: حقل من اسم نُقل منه حقل آخر، ولا يتداخلان. فهو باقٍ في مكانه."""
        at = state.get(root(node)[0]) if self.returned is not None else None
        if at is None or at[0] != "gone" or not isinstance(at[1], PartTo):
            return False
        path = path_of(node)
        return bool(path) and all(path[:len(p)] != p and p[:len(path)] != path for p in at[1].paths)

    @staticmethod
    def last_field(node):
        """p.items أو p.a.b: حقول وحدها حتى المتغير (لا عنصر بفهرس، ولا ما وراء مؤشر)، وليس قيمة اختيارية ضُيّقت."""
        while isinstance(node, GetFieldNode):
            if getattr(node, "sem_unwrap", False) or is_raw(getattr(node.obj_expr, "sem_type", None)):
                return False
            node = node.obj_expr
        return isinstance(node, VarNode) and not getattr(node, "sem_unwrap", False)

    @staticmethod
    def container(t):
        if lang_types.is_optional(t):
            t = t[1]
        return isinstance(t, tuple) and bool(t) and t[0] in ("list", "dict")

    def pending(self, name):
        """هل عليه closure free لم تُنفَّذ بعد؟"""
        return any(isinstance(d.stmt, FuncCallNode) and d.stmt.name == "free" and d.stmt.args and root(d.stmt.args[0]) == (name, True)
                   for block in self.blocks for d in block)

    @staticmethod
    def join(a, b):
        """حالتان تلتقيان بعد فرعين، وواحدة فقط إن خرج الآخر. ما ضاع على أحدهما ضائع بعدهما."""
        if a is None or b is None:
            return a if b is None else b
        rank = {"void": 0, "own": 1, "gone": 2}
        both = {n: max(a.get(n, NOTHING), b.get(n, NOTHING), key=lambda at: rank[at[0]]) for n in {**a, **b}}
        for n, at in both.items():              # واسم مكان سُمّي في الفرعين: أحد المكانين
            if at[0] == "own" and isinstance(at[1], frozenset):
                both[n] = ("own", at[1].union(*(side[n][1] for side in (a, b) if n in side and side[n][1])), at[2])
        return both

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
        if isinstance(node, IndexNode) and self.other_part(state, node):
            return self.expr(node.index_expr, state)
        if isinstance(node, IndexNode):
            if isinstance(node.var_name, str):
                self.use(state, root(node)[0], node)
            else:
                self.expr(node.var_name, state)
            return self.expr(node.index_expr, state)
        if isinstance(node, GetFieldNode) and self.other_part(state, node):
            return None
        if isinstance(node, GetFieldNode):
            return None if getattr(node, "sem_enum_value", None) is not None else self.expr(node.obj_expr, state)
        if isinstance(node, RefNode):
            return self.lend(node, state)
        if isinstance(node, FuncCallNode):
            return self.call(node, state)
        if isinstance(node, TryNode):           # النداء، ثم قد يخرج من الدالة: ما أُجِّل يُنفَّذ بحالة الأسماء هنا
            self.expr(node.call, state)
            return self.undo(dict(state), 0, 0)
        if isinstance(node, (ListNode, ArrayNode, TupleNode)):
            for e in node.elements:
                self.give(state, e, "the tuple" if isinstance(node, TupleNode) else "the list", node)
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
        self.writes(state, name, node, place)

    def writes(self, state, name, node, place):
        """كتابة في الاسم أو في جزء منه."""
        if name in self.places:
            self.use(state, name, node)         # القيمة حُسبت بعد الموضع: unit.x += f(&world)
        if name in self.borrowed:
            if self.check.dynamic(self.type_of(name)):
                self.say("item", node, name, owner=self.borrowed[name])
            return
        self.change(state, name, node, place=place)

    def arguments(self, node, state):
        taken, lent = self.check.taken(node), []
        for k, a in enumerate(node.args):
            if k in taken:
                self.give(state, a, f"'{node.name}'")       # معامل take: كما تأخذ append عنصرها (0.25.0)
            elif isinstance(a, RefNode) and self.places:
                lent.append(a)
                self.expr(a.place_expr, state)
            else:
                self.expr(a, state)
        for a in lent:                          # الدالة تغيّره بعد أن تُحسب الوسائط كلها: f(&world, unit.x)
            self.lend(a, state)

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
            self.writes(state, var, node, first)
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
        if name in self.params or name in self.borrowed or name in self.places:
            return self.say("free_borrowed", node, name, why="param" if name in self.params else "item")
        if not whole:
            return self.say("free_part", node, name, shown=self.check.text(target))
        if not self.tracked(name):
            return self.say("free_plain", node, name)
        at = state.get(name)
        if at is not None and at[0] == "gone":
            if self.closing and at[1] != "free":
                state[name] = ("gone", at[1], at[2])        # نُقل على هذا الطريق: لا شيء تحرّره
                return None
            # closure free(q) ثم free(q): خطأ إلا أن تأخذ q قيمة جديدة بينهما، فتحرّرها closure
            return self.say("twice" if at[1] == "free" else "free_moved", node, name, how=at[1], line=at[2])
        self.change(state, name, node, free=True)
        state[name] = ("gone", "free", node.line)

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
        if name is None or not any(held[0] == name for held in self.read_only):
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
        self.give(state, s.value_expr, "the names beside it" if name.startswith(HIDDEN) else f"'{name}'")
        if len(self.muted) > told:
            self.muted.add(name)                # أثر الخطأ السابق لا يُبلَّغ
        if name in self.borrowed:               # متغير حلقة أو رابط: ما فيه ديناميكي للقراءة، وغيره نسخته لدورته (0.21.2)
            if self.check.dynamic(self.type_of(name)):
                self.say("item", s, name, owner=self.borrowed[name])
            return
        if name in self.places:
            self.use(state, name, s)
        self.change(state, name, s)
        if self.tracked(name):              # وما كان فيه يُحرَّر عند الكتابة فوقه
            state[name] = ("own", None, s.line)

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
            return self.writes(state, name, s, item_of(s))
        if isinstance(s, SetFieldNode):
            self.give(state, s.value_expr, f"'{self.check.text(s.obj_expr)}.{s.field_name}'")
            self.expr(s.obj_expr, state)
            return self.writes(state, root(s.obj_expr)[0], s, GetFieldNode(s.obj_expr, s.field_name))
        if isinstance(s, AugAssignNode):
            self.expr(s.target, state)
            self.expr(s.value_expr, state)
            return self.writes(state, root(s.target)[0], s, s.target)
        if isinstance(s, DerefAssignNode):
            self.give(state, s.value_expr, "a slot")
            return self.expr(s.target, state)
        self.expr(s, state)

    def stmt(self, s, state):
        if isinstance(s, DestructureNode):
            for part in getattr(s, "sem_expanded", None) or []:
                self.simple(part, state)
            if not getattr(s, "sem_expanded", None):
                self.expr(s.value_expr, state)
            return state
        if isinstance(s, IfErrNode):
            self.expr(s.call, state)
            failed, fine = dict(state), dict(state)
            for _part, assign in s.sem_expanded:
                if assign is not None:
                    self.simple(assign, fine)
            return self.join(self.block(s.body, failed), fine)
        if isinstance(s, BindNode):
            if s.body is not None:
                self.expr(s.value_expr.place_expr, state)
                left = self.block(s.body, dict(state))          # تغادر (فحصها المحلل)، إلا في برنامج رُفض
                state = state if left is None else self.join(state, left)
            self.bind(s, state)
            return state
        if isinstance(s, IfNilNode):
            self.give(state, s.value_expr, f"'{s.var_name}'")
            failed = self.block(s.body, dict(state))
            self.simple(s.sem_assign, state)
            return self.join(failed, state)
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
                if whole and self.tracked(name) and at is not None and at[0] == "gone":
                    self.say("twice" if at[1] == "free" else "free_moved", s, name, how=at[1], line=at[2])
            return state
        if isinstance(s, ReturnNode):
            if s.value_expr is not None:
                saved, self.read_only = self.read_only, []      # return q من داخل حلقة على q: لا دورة بعدها
                self.returned = s.value_expr
                self.give(state, s.value_expr, "the caller")
                self.returned = None
                self.read_only = saved
            self.expr(s.error_expr, state)
            self.undo(state, 0, 0)
            return None
        if isinstance(s, (BreakNode, ContinueNode)):
            if self.loops:
                depth, stops, skips, held = self.loops[-1]
                self.undo(state, depth, held)
                (stops if isinstance(s, BreakNode) else skips).append(state)
            return None
        if isinstance(s, IfNode):
            self.expr(s.condition, state)
            yes, no = dict(state), dict(state)
            self.learn(s.condition, yes, no)
            other = s.else_body if isinstance(s.else_body, list) else [s.else_body] if s.else_body else []
            return self.join(self.block(s.body, yes), self.block(other, no))
        if isinstance(s, SwitchNode):
            return self.switch(s, state)
        if isinstance(s, (WhileNode, ForInNode)):
            return self.loop(s, state)
        if isinstance(s, (StructDefNode, EnumDefNode)):
            return state
        self.simple(s, state)
        return None if self.an.is_noreturn_call(s) else state

    def learn(self, condition, yes, no):
        """q == nil: لا شيء فيه."""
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
        if var.name in is_nil and self.tracked(var.name) and is_nil[var.name][0] == "own":
            is_nil[var.name] = ("void", None, 0)

    def hold(self, node, why, line, names, body):
        """يشغّل الجسم والقيمة التي يمرّ عليها ثابتة، والأسماء المأخوذة منها للقراءة."""
        owner, _whole = root(node)
        if isinstance(node, ListPartNode):
            node = node.base
        saved = dict(self.borrowed), dict(self.borrowed_types)
        self.read_only.append((owner, why, line, path_of(node), self.check.text(node) if is_place(node) else owner,
                               self.body.paths(node) if self.places else (), why == "loop" and getattr(node, "sem_type", None) == "str"))
        for n, t in names:
            self.borrowed_types[n] = t
            self.borrowed[n] = self.check.text(node) if is_place(node) else None
        try:
            return body()
        finally:
            self.read_only.pop()
            self.borrowed, self.borrowed_types = saved

    def switch(self, s, state):
        self.expr(s.expr, state)
        complete = any(c.is_default for c in s.cases) or self.an.covers_enum(s) or getattr(s, "sem_error_switch", False)
        out = None if complete else dict(state)
        for case in s.cases:
            inside = dict(state)
            self.expr([p for p in case.patterns if not isinstance(p, TaggedUnionPatternNode)], inside)
            names = list(getattr(case, "sem_tu_bindings", None) or [])
            run = lambda c=case, i=inside: self.block(c.body, i)        # noqa: E731
            after = self.hold(s.expr, "match", s.line, names, run) if names else run()
            out = self.join(out, after)
        return out

    def loop(self, s, state):
        endless = isinstance(s, WhileNode) and isinstance(s.condition, BoolNode) and s.condition.value
        if isinstance(s, ForInNode):
            self.expr(s.iterable_expr, state)
        start, again = dict(state), False
        while True:                             # حالة أول الدورة لا تزيد إلا ضياعاً، فتثبت بعد دورات قليلة
            here, stops, skips = dict(start), [], []
            if again:
                self.rounds.append(s.line)
            if isinstance(s, WhileNode):
                self.expr(s.condition, here)
            self.loops.append((len(self.blocks), stops, skips, len(self.read_only) + isinstance(s, ForInNode)))
            inside = dict(here)
            try:
                if isinstance(s, ForInNode):
                    end = self.hold(s.iterable_expr, "loop", s.line, list(zip(s.names(), (getattr(s, "sem_item_type", None), getattr(s, "sem_value_type", None)))), lambda: self.block(s.body, inside))
                else:
                    end = self.block(s.body, inside)
            finally:
                self.loops.pop()
                if again:
                    self.rounds.pop()
            merged = start
            for back in [end] + skips:
                merged = self.join(merged, back)
            if fixed(merged) == fixed(start):
                break
            start, again = merged, True
        out = None if endless else merged
        for left in stops:
            out = self.join(out, left)
        return out
