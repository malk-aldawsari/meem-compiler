# نموذج تنفيذ (تجربة لا مجمّع): التحرير التلقائي بمالك واحد. يستبدل دوالّ من المولّد وقت التشغيل، ولا يمسّ المجمّع نفسه.
# كل متغير وحقل وعنصر من نوع يحجز يملك قيمته وحده. القراءة من موضع إلى موضع: نقل عند آخر استعمال، أو اسم للقراءة، أو نسخ.
# والتحرير: عند الإسناد فوق القيمة، وعند نهاية الجملة للمؤقت، وعند خروج الدالة لما بقي؛ وتحرير الحاوية يحرّر عناصرها.
#   python owned.py run program.me [--debug-mem]      python owned.py build program.me -o out
#   OWNED_STATS=1 يطبع عدد مواضع النقل والأسماء والنسخ
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import checker as ck                                             # noqa: E402
from my_compiler import codegen as cgm, main as mainm, lang_types, runtime_lib as rl, builtin_funcs, collection_builtins   # noqa: E402
from my_compiler import dict_impl                                # noqa: E402
from my_compiler.ast_nodes import *                              # noqa: E402,F403
from my_compiler.builtin_funcs import BUILTINS                   # noqa: E402
from my_compiler.codegen import CodeGenerator as CG, I8P, I32, I64, I1, VOID, ir   # noqa: E402
from my_compiler.values import get_llvm_type                     # noqa: E402
from my_compiler.runtime_lib import FnBuilder                    # noqa: E402

HEAP = ("str", "list", "dict")
STATE = {"analyzer": None}
STATS = {"move": 0, "name": 0, "copy": 0, "copy_str": 0}
RC = os.environ.get("OWNED_RC") == "1"        # النص الثابت يُشارَك بعدّاد بدل النسخ
SHARE = I64(1 << 48)
FRESH = {"replace", "upper", "lower", "join", "concat", "split", "keys", "values", "copy", "read_line", "list_of", "message", "remove",
         "str_from_bytes", "_str_format", "_str_from_memory", "_os_args"}


def heap(t):
    return ck.holds(t, HEAP)


# ---------------------------------------------------------------- دالتا التحرير والنسخ العميقين لكل نوع: (موضع) و(موضع، موضع)
def drop_fn(cg, t):
    cache = cg.__dict__.setdefault("_own_drop", {})
    if t in cache:
        return cache[t]
    ty = get_llvm_type(t)
    f = FnBuilder(cg, f"_own_drop_{len(cache)}", VOID, [ty.as_pointer()], ctx="default")
    cache[t] = f.fn
    b, slot = f.b, f.args[0]
    if t == "str":
        value = b.load(slot)
        owner = b.extract_value(value, 2)
        if RC:
            def last():
                cap = b.bitcast(owner, I64.as_pointer())
                count = b.load(cap)

                def less():
                    b.store(b.sub(count, SHARE), cap)
                    b.store(ir.Constant(ty, None), slot)
                    b.ret_void()
                f.if_(b.icmp_unsigned(">=", count, SHARE), less)
            f.if_(b.icmp_unsigned("!=", owner, ir.Constant(I8P, None)), last)
        cg.str_free_buffer(b, value)
    elif t[0] == "list":
        box = b.load(slot)

        def free_list():
            if heap(t[1]):
                data = b.load(b.gep(box, [I32(0), I32(0)]))
                f.count_loop(b.zext(b.load(b.gep(box, [I32(0), I32(1)])), I64),
                             lambda i: b.call(drop_fn(cg, t[1]), [b.gep(data, [i])]))
            b.call(cg.box_free_fn(t), [b.bitcast(box, I8P)])
        f.if_(b.icmp_unsigned("!=", box, ir.Constant(box.type, None)), free_list)
    elif t[0] == "dict":
        box = b.load(slot)

        def free_dict():
            if heap(t[2]):
                vals = b.load(b.gep(box, [I32(0), I32(1)]))
                f.count_loop(b.zext(dict_impl.used_count(b, box), I64),
                             lambda i: f.if_(dict_impl.entry_is_live(b, box, i),
                                             lambda: b.call(drop_fn(cg, t[2]), [b.gep(vals, [i])])))
            b.call(cg.box_free_fn(t), [b.bitcast(box, I8P)])
        f.if_(b.icmp_unsigned("!=", box, ir.Constant(box.type, None)), free_dict)
    else:
        for part_t, get, guard in parts(cg, b, t):
            if guard is None:
                b.call(drop_fn(cg, part_t), [get(slot)])
            else:
                f.if_(guard(slot), lambda p=part_t, g=get: b.call(drop_fn(cg, p), [g(slot)]))
        if t[0] == "array" and heap(t[1]):
            f.count_loop(I64(t[2]), lambda i: b.call(drop_fn(cg, t[1]), [b.gep(slot, [I32(0), i])]))
    b.store(ir.Constant(ty, None), slot)
    b.ret_void()
    return f.fn


def parts(cg, b, t):
    """أجزاء نوع مركّب التي تحجز: (نوع الجزء، موضعه من موضع الكل، شرطه أو None)."""
    kind = t[0]
    if kind == "struct":
        for i, ft in enumerate(cg.struct_layout(t)[1]):
            if heap(ft):
                yield ft, (lambda s, i=i: b.gep(s, [I32(0), I32(i)])), None
    elif kind in ("opt", "fallible"):
        inner = t[1]
        if heap(inner):
            same = kind == "opt" and lang_types.is_pointer_like(inner)
            yield inner, (lambda s: s if same else b.gep(s, [I32(0), I32(1)])), None
    elif kind == "enum" and lang_types.is_tagged_union(t[1]):
        for index, _member in enumerate(lang_types.ENUMS[t[1]]):
            payload = lang_types.member_payload(t[1], index)
            if not any(heap(ft) for _n, ft in payload):
                continue
            shape = ir.LiteralStructType([get_llvm_type(ft) for _n, ft in payload]).as_pointer()
            for i, (_n, ft) in enumerate(payload):
                if heap(ft):
                    yield (ft, (lambda s, i=i, shape=shape: b.gep(b.bitcast(b.gep(s, [I32(0), I32(1)]), shape), [I32(0), I32(i)])),
                           (lambda s, index=index: b.icmp_unsigned("==", b.load(b.gep(s, [I32(0), I32(0)])), I64(index))))


def clone_fn(cg, t):
    cache = cg.__dict__.setdefault("_own_clone", {})
    if t in cache:
        return cache[t]
    ty = get_llvm_type(t)
    f = FnBuilder(cg, f"_own_clone_{len(cache)}", VOID, [ty.as_pointer(), ty.as_pointer()], ctx="param")
    cache[t] = f.fn
    b = f.b
    src, dst = f.args

    def clone(part_t, s, d):
        cg.alloc_call(b, clone_fn(cg, part_t), [s, d])
    b.store(b.load(src), dst)
    if t == "str":
        value = b.load(src)
        # نص بلا مخزن (حرفيّ) لا يُنسخ؛ والعرض (sub) يُعرف بأنه لا يملأ مخزنه، فيُنسخ كغيره
        owned = b.icmp_unsigned("!=", b.extract_value(value, 2), ir.Constant(I8P, None))

        def share():
            """النص يملأ مخزنه: اسم آخر له بعدّاد في أعلى خانة السعة (الثابت لا يتغير، فالمشاركة لا تُرى)."""
            owner = b.extract_value(value, 2)
            cap = b.bitcast(owner, I64.as_pointer())
            whole = b.and_(b.icmp_unsigned("==", b.extract_value(value, 0), b.gep(owner, [I64(rl.STR_BUF_HEAD)])),
                           b.icmp_unsigned("==", b.extract_value(value, 1), b.load(b.gep(cap, [I64(1)]))))

            def one_more():
                b.store(b.add(b.load(cap), SHARE), cap)
                b.ret_void()
            f.if_(whole, one_more)

        def dup():
            if RC:
                share()
            text = rl._copy_bytes(cg, b, b.extract_value(value, 0), b.extract_value(value, 1))
            b.store(rl.fresh_str(b, text), dst)
        f.if_(owned, dup)
    elif t[0] == "list":
        box = b.load(src)

        def clone_list():
            elem_ty = get_llvm_type(t[1])
            count = b.load(b.gep(box, [I32(0), I32(1)]))
            header, data = rl.emit_new_list(cg, b, elem_ty, b.select(b.icmp_unsigned("<", count, I32(4)), I32(4), count))
            b.store(count, b.gep(header, [I32(0), I32(1)]))
            old = b.load(b.gep(box, [I32(0), I32(0)]))
            n = b.zext(count, I64)
            if heap(t[1]):
                f.count_loop(n, lambda i: clone(t[1], b.gep(old, [i]), b.gep(data, [i])))
            else:
                b.call(rl._c(cg, "memcpy"), [b.bitcast(data, I8P), b.bitcast(old, I8P), b.mul(n, cg.sizeof(b, elem_ty))])
            b.store(b.bitcast(header, ty), dst)
        f.if_(b.icmp_unsigned("!=", box, ir.Constant(box.type, None)), clone_list)
    elif t[0] == "dict":
        box = b.load(src)
        tmp = b.alloca(get_llvm_type(t[2]))
        rt = cg.dict_runtime(t[1], t[2])

        def clone_dict():
            fresh = cg.alloc_call(b, rt["new"], [])
            keys, vals = b.load(b.gep(box, [I32(0), I32(0)])), b.load(b.gep(box, [I32(0), I32(1)]))

            def entry(i):
                if heap(t[2]):
                    clone(t[2], b.gep(vals, [i]), tmp)
                else:
                    b.store(b.load(b.gep(vals, [i])), tmp)
                b.call(rt["set"], [fresh, b.load(b.gep(keys, [i])), b.load(tmp)])
            f.count_loop(b.zext(dict_impl.used_count(b, box), I64), lambda i: f.if_(dict_impl.entry_is_live(b, box, i), lambda: entry(i)))
            b.store(fresh, dst)
        f.if_(b.icmp_unsigned("!=", box, ir.Constant(box.type, None)), clone_dict)
    elif t[0] == "array":
        f.count_loop(I64(t[2]), lambda i: clone(t[1], b.gep(src, [I32(0), i]), b.gep(dst, [I32(0), i])))
    else:
        for (part_t, get, guard) in parts(cg, b, t):
            if guard is None:
                clone(part_t, get(src), get(dst))
            else:
                f.if_(guard(src), lambda p=part_t, g=get: clone(p, g(src), g(dst)))
    b.ret_void()
    return f.fn


# ---------------------------------------------------------------- قبل التوليد: من يأخذ القيمة، وكيف (نقل، اسم، نسخ)
def mark_takes(node):
    """كل تعبير في موضع يملك: قيمة إسناد، وعنصر، وحقل، وإرجاع، ومحتوى خانة."""
    if isinstance(node, (list, tuple)):
        for x in node:
            mark_takes(x)
        return
    if not isinstance(node, ASTNode) or isinstance(node, TypeExpr) or getattr(node, "_own_seen", False):
        return
    node._own_seen = True

    def take(e):
        if isinstance(e, ASTNode) and not hasattr(e, "_own"):
            e._own = "copy"
    if isinstance(node, (AssignNode, ConstAssignNode, IndexAssignNode, SetFieldNode, DerefAssignNode, ReturnNode)):
        take(node.value_expr)
    elif isinstance(node, (ListNode, ArrayNode, TupleNode)):
        for e in node.elements:
            take(e)
    elif isinstance(node, DictNode):
        for e in node.values:
            take(e)
    elif isinstance(node, StructInitNode):
        for e in node.args:
            take(e)
    elif isinstance(node, StructFieldNode):
        take(node.default)
    elif isinstance(node, CallExprNode) and (getattr(node, "sem_tagged_union_ctor", None) or getattr(node, "sem_generic_struct", None)):
        for e in node.args:
            take(e)
    elif isinstance(node, FuncCallNode):
        if getattr(node, "sem_field_args", None) is not None or getattr(node, "sem_tagged_union_ctor", None):
            for e in node.args:
                take(e)
        elif node.name in ("append", "insert") and node.args:
            take(node.args[-1])
        elif node.name == "new" and node.args:
            take(node.args[0])
    for key, value in list(vars(node).items()):
        if key in ("instances", "return_types", "stmt") and key != "stmt":
            continue
        if isinstance(value, (ASTNode, list, tuple)):
            mark_takes(value)


class Shim:
    """ما يحتاجه checker.Function من الفاحص."""

    def __init__(self, analyzer, program):
        self.analyzer = analyzer
        self.functions = {n.name: n for m in program.modules for n in m.nodes if isinstance(n, (FuncDefNode, ExternFuncNode))}

    def is_struct(self, name):
        return ck.Checker.is_struct(self, name)


def decide(f):
    """النقل عند آخر استعمال، والاسم للقراءة، وما بقي نسخ."""
    checker = ck.Checker
    for pos, var, whole, node, what, into, loops, t in f.stores:
        borrowed = var in f.params or checker.is_view(None, f, var, pos, loops) or getattr(f, "names", {}).get(var)
        if whole and not borrowed and not f.used_after(var, pos, loops) and not f.of(var, "defer_free", "defer_read") \
                and not getattr(node, "sem_unwrap", False):
            node._own = "move"
            continue
        if what == "a name" and isinstance(into, AssignNode):
            x = into.var_name
            assigns = f.of(x, "assign")
            if len(assigns) != 1 or f.of(x, "mutate", "field", "free", "free_part", "grow_str", "defer_free", "number"):
                continue
            end = f.last_use(x, pos, loops)
            around = [f.loop_spans[l] for l in loops if l in f.loop_spans]
            inside = all(stop >= end for _start, stop in around)
            low = min([start for start, _stop in around], default=pos) if not inside else pos
            if f.disturbed(var, low, max(end, pos), into):
                continue
            # الأصل نفسه يُنقل ما دام الاسم حياً؟ عندها نسخ
            family = {var} | f.ancestors(var)
            if any(s[1] in family and s[2] and getattr(s[3], "_own", "") == "move" and pos < s[0] <= end for s in f.stores):
                continue
            node._own = "name"
            into._own_name = True
            f.__dict__.setdefault("names", {})[x] = True


def prepare(program):
    an = STATE["analyzer"]
    ck.Layouts.table = an.struct_table
    shim = Shim(an, program)
    for m in program.modules:
        for n in m.nodes:
            mark_takes(n)
            if isinstance(n, FuncDefNode):
                for body in n.instances.values():
                    if isinstance(body, list):
                        mark_takes(body)
                        decide(ck.Function(shim, n, body))


# ---------------------------------------------------------------- في المولّد
def is_fresh(cg, node):
    t = getattr(node, "sem_type", None)
    if isinstance(node, BinaryOpNode):
        return node.op == "+" and t == "str"
    if isinstance(node, (ListNode, DictNode, ArrayNode, TupleNode, StructInitNode)):
        return True
    if isinstance(node, CallExprNode):
        return True
    if isinstance(node, FuncCallNode):
        builtin = cgm.resolve_builtin(node.name, cg.symbol_table)
        if builtin is None:
            return True
        name = builtin.names[0]
        if name == "str":
            return getattr(node.args[0], "sem_type", None) != "str"
        return name in FRESH
    return False


saved = {k: getattr(CG, k) for k in ("eval_expr", "assign", "_execute_statement", "execute_statement", "generate", "eval_condition",
                                     "_append_parts", "dict_set", "emit_free", "temp_kind", "declare_var", "function_instance",
                                     "emit_deep_copy")}


def slot_for(cg, t):
    slot = cg.new_var_slot(get_llvm_type(t), "own_tmp")
    if cg.in_function:
        cg.frame.__dict__.setdefault("owned", []).append((slot, t))
    return slot


def keep_temp(cg, val, t):
    """مؤقت بلا مالك: يُحرَّر عند نهاية جملته (أو عند خروج الدالة إن قُطعت)."""
    slot = slot_for(cg, t)
    b = cg.builder
    drop_local(cg, b, slot, t)
    b.store(b.load(val) if cg.is_aggregate(t) else val, slot)
    if cg.__dict__.get("_own_temps"):
        cg._own_temps[-1].append((slot, t))


def zero_source(cg, node):
    """المصدر المنقول يُفرَّغ، فلا يحرّره خروج الدالة."""
    info = cg.symbol_table.get(node.name)
    cg.builder.store(ir.Constant(info["ptr"].type.pointee, None), info["ptr"])


def eval_expr(self, node):
    if getattr(node, "_own_memo", None) is not None:
        return node._own_memo
    val, t = saved["eval_expr"](self, node)
    if val is None or t is None or not heap(t):
        return val, t
    how = getattr(node, "_own", None)
    fresh = is_fresh(self, node)
    if how is None:
        if fresh:
            keep_temp(self, val, t)
        return val, t
    if fresh or how == "name":
        STATS["name"] += how == "name" and not fresh
        return val, t
    hidden = isinstance(node, VarNode) and node.name.startswith(("·res", "·val", "·row"))
    if (how == "move" or hidden) and isinstance(node, VarNode) and self.in_function and getattr(node, "sem_module", None) is None:
        STATS["move"] += 1
        if self.is_aggregate(t):
            val = self.materialize(val, t)
        zero_source(self, node)
        return val, t
    if isinstance(node, ValuePartNode) and isinstance(node.value_expr, VarNode) and self.in_function:
        ptr = self.symbol_table.get(node.value_expr.name)["ptr"]        # القيمة تُنقل من المخفي، ويبقى خطؤه
        part = self.builder.gep(ptr, [I32(0), I32(1)])
        self.builder.store(ir.Constant(part.type.pointee, None), part)
        return val, t
    if isinstance(node, (StringNode, NoneNode)):
        return val, t
    STATS["copy"] += 1
    STATS["copy_str"] += t == "str"
    src = self.alloca(get_llvm_type(t), name="own_src")
    dst = self.alloca(get_llvm_type(t), name="own_copy")
    self.builder.store(self.builder.load(val) if self.is_aggregate(t) else val, src)
    self.alloc_call(self.builder, clone_fn(self, t), [src, dst])
    return (dst if self.is_aggregate(t) else self.builder.load(dst)), t


def assign(self, val, vtype, ptr):
    if getattr(self, "_own_storing", False) and heap(vtype):
        if self.is_aggregate(vtype):
            val = self.materialize(val, vtype)
        drop_local(self, self.builder, ptr, vtype)
    return self.store_typed(val, vtype, ptr)


def declare_var(self, name, val, vtype, is_const=False):
    own, self._own_storing = getattr(self, "_own_storing", False), getattr(self, "_own_storing", False)
    if not self.loop_stack:
        self._own_storing = False       # أول تعريف خارج حلقة: الخانة فارغة حتماً، فلا تحرير
    slot = saved["declare_var"](self, name, val, vtype, is_const)
    self._own_storing = own
    if own and heap(vtype) and self.in_function:
        self.frame.__dict__.setdefault("owned", []).append((slot, vtype))
    return slot


STORES = (AssignNode, ConstAssignNode, IndexAssignNode, SetFieldNode, DerefAssignNode, AugAssignNode)


def _execute_statement(self, node):
    if isinstance(node, ForInNode) and self.in_function and self.symbol_table.contains_locally(node.item_name):
        hidden = self.symbol_table.symbols.pop(node.item_name)      # اسم الحلقة لها، ولا يكتب عنصراً مستعاراً فوق قيمة مملوكة
        try:
            return _execute_statement(self, node)
        finally:
            self.symbol_table.symbols[node.item_name] = hidden
    before = getattr(self, "_own_storing", False)
    self._own_storing = isinstance(node, STORES) and not getattr(node, "_own_name", False)
    try:
        return saved["_execute_statement"](self, node)
    finally:
        self._own_storing = before


def drop_temps(self, temps):
    if self.builder.block.is_terminated:
        return
    for slot, t in temps:
        drop_local(self, self.builder, slot, t)


def execute_statement(self, node):
    self.__dict__.setdefault("_own_temps", []).append([])
    try:
        return saved["execute_statement"](self, node)
    finally:
        drop_temps(self, self._own_temps.pop())


def eval_condition(self, expr, what):
    self.__dict__.setdefault("_own_temps", []).append([])
    try:
        return saved["eval_condition"](self, expr, what)
    finally:
        drop_temps(self, self._own_temps.pop())


def function_instance(self, *args, **kw):
    # نسخة دالة تُولَّد وسط جملة من أخرى: حالتها لها وحدها
    keep = (getattr(self, "_own_storing", False), self.__dict__.get("_own_temps"))
    self._own_storing, self._own_temps = False, []
    try:
        return saved["function_instance"](self, *args, **kw)
    finally:
        self._own_storing, self._own_temps = keep


def _append_parts(self, rest, info, node):
    b = self.builder
    if RC:
        b.store(b.call(cache_fn(self, "_own_alone", lambda: alone_fn(self)), [b.load(info["ptr"])]), info["ptr"])
    old = b.extract_value(b.load(info["ptr"]), 2)
    saved["_append_parts"](self, rest, info, node)
    b = self.builder
    new = b.extract_value(b.load(info["ptr"]), 2)
    fn = cache_fn(self, "_own_free_old", lambda: free_old_fn(self))
    b.call(fn, [old, new])


def cache_fn(cg, name, make):
    if name not in cg.__dict__:
        cg.__dict__[name] = make()
    return cg.__dict__[name]


def alone_fn(cg):
    """قبل += : نص يشاركه غيره يُنسخ أولاً، فلا يكتب أحد في مخزن يراه اثنان."""
    ty = get_llvm_type("str")
    f = FnBuilder(cg, "_own_alone", ty, [ty], ctx="default")
    b = f.b
    value = f.args[0]
    owner = b.extract_value(value, 2)

    def check():
        cap = b.bitcast(owner, I64.as_pointer())

        def split():
            b.store(b.sub(b.load(cap), SHARE), cap)
            b.ret(rl.fresh_str(b, rl._copy_bytes(cg, b, b.extract_value(value, 0), b.extract_value(value, 1))))
        f.if_(b.icmp_unsigned(">=", b.load(cap), SHARE), split)
    f.if_(b.icmp_unsigned("!=", owner, ir.Constant(I8P, None)), check)
    b.ret(value)
    return f.fn


def drop_local(cg, b, slot, t):
    """تحرير متغير محلي بقيمته لا بعنوانه: العنوان لا يخرج من الدالة فيبقى المتغير في المسجّلات."""
    if not isinstance(slot, ir.AllocaInstr):
        b.call(drop_fn(cg, t), [slot])
        return
    b.call(drop_value_fn(cg, t), [b.load(slot)])
    b.store(ir.Constant(slot.type.pointee, None), slot)


def drop_value_fn(cg, t):
    cache = cg.__dict__.setdefault("_own_drop_value", {})
    if t not in cache:
        f = FnBuilder(cg, f"_own_drop_value_{len(cache)}", VOID, [get_llvm_type(t)], ctx="default")
        cache[t] = f.fn
        f.b.call(drop_fn(cg, t), [f.var(get_llvm_type(t), f.args[0])])
        f.b.ret_void()
    return cache[t]


def free_old_fn(cg):
    """النمو نقل النص إلى مخزن جديد: القديم لا يراه أحد سواه، فيُحرَّر (اليوم يبقى حتى الخروج)."""
    f = FnBuilder(cg, "_own_grown", VOID, [I8P, I8P], ctx="default")
    b = f.b
    text = b.insert_value(ir.Constant(get_llvm_type("str"), None), f.args[0], 2)
    f.if_(b.icmp_unsigned("!=", f.args[0], f.args[1]), lambda: cg.str_free_buffer(b, text))
    b.ret_void()
    return f.fn


def dict_set(self, hdr, dict_type, key, key_type, val, val_type, node):
    _, key_t, val_t = dict_type
    if heap(val_t):
        rt = self.dict_runtime(key_t, val_t, node)
        b = self.builder
        if self.is_aggregate(val_t):
            val = self.materialize(val, val_type)
        slot = b.call(rt["lookup"], [hdr, self.dict_key(key, key_type, key_t, node)])
        b = self.builder
        some, done = self.current_func.append_basic_block("own_old"), self.current_func.append_basic_block("own_new")
        b.cbranch(b.icmp_unsigned("!=", slot, ir.Constant(slot.type, None)), some, done)
        b.position_at_end(some)
        b.call(drop_fn(self, val_t), [slot])
        b.branch(done)
        b.position_at_end(done)
    return saved["dict_set"](self, hdr, dict_type, key, key_type, val, val_type, node)


def emit_free(self, node):
    t = self.sem(node.args[0])
    if heap(t):
        slot, t = self.eval_slot(node.args[0])
        self.builder.call(drop_fn(self, t), [slot])
        return
    if isinstance(t, tuple) and t[0] == "ptr" and heap(t[1]):
        ptr, _ = self.eval_expr(node.args[0])
        self.builder.call(drop_fn(self, t[1]), [self.require_pointer(ptr, node)])
    return saved["emit_free"](self, node)


def generate(self, ast_nodes):
    prepare(ast_nodes)
    frames = self._own_frames = []
    real = cgm.Frame

    class Counted(real):
        def __init__(inner):
            real.__init__(inner)
            frames.append(inner)
    cgm.Frame = Counted
    try:
        saved["generate"](self, ast_nodes)
    finally:
        cgm.Frame = real
    for frame in frames:
        if frame.exit_bb is None or not getattr(frame, "owned", None):
            continue
        b = ir.IRBuilder(frame.exit_bb)
        b.position_before(frame.exit_bb.terminator)
        seen = set()
        for slot, t in frame.owned:
            if id(slot) not in seen:
                seen.add(id(slot))
                drop_local(self, b, slot, t)
    if os.environ.get("OWNED_STATS"):
        print("[owned]", STATS, file=sys.stderr)


def emit_deep_copy(self, val, t, node):
    src = self.alloca(get_llvm_type(t), name="own_src")
    dst = self.alloca(get_llvm_type(t), name="own_copy")
    self.builder.store(self.builder.load(val) if self.is_aggregate(t) else val, src)
    self.alloc_call(self.builder, clone_fn(self, t), [src, dst])
    return dst if self.is_aggregate(t) else self.builder.load(dst)


def install():
    from my_compiler.semantic_analyzer import SemanticAnalyzer
    real = SemanticAnalyzer.analyze_program

    def analyze_program(self, program):
        STATE["analyzer"] = self
        return real(self, program)
    SemanticAnalyzer.analyze_program = analyze_program
    g = globals()
    for name in saved:
        if name != "temp_kind":
            setattr(CG, name, g[name])
    CG.temp_kind = lambda self, node: None

    # values() و list_of() تشاركان العناصر اليوم: القائمة الجديدة تملك نسخاً
    for name in ("values", "list_of"):
        builtin = BUILTINS[name]
        inner = builtin.emit

        def emit(cg, node, inner=inner):
            val, t = inner(cg, node)
            if heap(t[1]) and not (name == "list_of" and isinstance(node.args[0], ListNode)):
                fixed = cg.alloca(get_llvm_type(t), name="own_deep")
                src = cg.alloca(get_llvm_type(t), name="own_src")
                cg.builder.store(val, src)
                cg.alloc_call(cg.builder, clone_fn(cg, t), [src, fixed])
                cg.builder.call(cg.box_free_fn(t), [cg.builder.bitcast(val, I8P)])     # الرأس السطحي المؤقت
                val = cg.builder.load(fixed)
            return val, t
        builtin.emit = emit

    # remove(list, i) يُسقط العنصر: يُحرَّر قبل إزاحته
    delete = BUILTINS["remove"]
    delete_emit = delete.emit

    def emit_remove(cg, node):
        t = getattr(node.args[0], "sem_type", None)
        if isinstance(t, tuple) and t[0] == "list" and heap(t[1]):
            for a in node.args:
                a._own_memo = None
                a._own_memo = cg.eval_expr(a)
            header, idx = node.args[0]._own_memo[0], node.args[1]._own_memo[0]
            b = cg.builder
            count = b.zext(b.load(b.gep(header, [I32(0), I32(1)])), I64)
            some, done = cg.current_func.append_basic_block("own_rm"), cg.current_func.append_basic_block("own_rm_done")
            b.cbranch(b.icmp_unsigned("<", idx, count), some, done)
            b.position_at_end(some)
            b.call(drop_fn(cg, t[1]), [b.gep(b.load(b.gep(header, [I32(0), I32(0)])), [idx])])
            b.branch(done)
            b.position_at_end(done)
            try:
                return delete_emit(cg, node)
            finally:
                for a in node.args:
                    a._own_memo = None
        return delete_emit(cg, node)
    delete.emit = emit_remove


if __name__ == "__main__":
    install()
    sys.argv[0] = "meem"
    mainm.run()
