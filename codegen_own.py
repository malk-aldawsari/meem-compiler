# my_compiler/codegen_own.py
"""
التحرير التلقائي بمالك واحد (0.21.0، docs/design-memory-2.md): ما يولّده المولّد فوق قرارات ownership.py (sem_own).

كل متغير وحقل وعنصر من نوع يحجز (نص، قائمة، قاموس، وما فيه أحدها) يملك قيمته وحده. وتُحرَّر القيمة مرة واحدة، حين:
  * يُسنَد فوقها (assign)، ومنه دورة الحلقة التالية؛
  * تنتهي الجملة التي صنعتها ولا مالك لها (keep_temp)؛
  * تخرج الدالة والمتغير ما زال يملك (drop_frame)؛
  * أو يكتب المبرمج free(x) قبل ذلك (emit_free). والمتغير المنقول أو المحرَّر يُفرَّغ، فتحريره عند الخروج لا يفعل شيئاً.
وتحرير الحاوية يحرّر ما فيها (drop_fn)، ونسختها عميقة (clone_fn).

**النص وحده يُعدّ** (قرار المالك 2026-12-27): ثابت لا يحوي شيئاً، فلا دورات، وتشاركه لا يُرى. العدّاد في أعلى خانة السعة من مخزنه
(runtime_lib.STR_SHARE)، ويزيد حين يُحفظ النص في مكان ثانٍ. والعرض (sub، trim) لا يعيش أطول من جملته: حفظه نسخةُ بايتاته.

وما بُني بمخصص صريح (داخل danger) يديره كاتبه: لا يُسجَّل للتحرير، ولا يُشارَك، وخروجه إلى مالك نسخةٌ من الافتراضي (detach).
"""
import os

import llvmlite.ir as ir

from . import dict_impl, lang_types
from .lang_types import is_dynamic, is_fallible
from .ast_nodes import (
    VarNode, BinaryOpNode, ListNode, DictNode, ArrayNode, TupleNode, StructInitNode, CallExprNode, FuncCallNode, StringNode, NoneNode,
    TryNode, ReadyNode, ErrorValueNode, GetFieldNode, IndexNode, AssignNode, ConstAssignNode, IndexAssignNode, SetFieldNode, DerefAssignNode, AugAssignNode,
    ForInNode,
)
from .builtin_funcs import resolve_builtin
from .ownership import HEAP, holds
from .runtime_lib import (
    FnBuilder, STR_BUF_HEAD, STR_SHARE, STR_SHARE_LIMIT, ALLOC_CTX, NO_CTX, alloc_ctx, current_allocator, box_allocator, box_owners, emit_new_list, fresh_str,
    str_cap_slot, str_used_slot, _c, _copy_bytes,
)
from .values import get_llvm_type, is_wide

I8 = ir.IntType(8)
I32 = ir.IntType(32)
I64 = ir.IntType(64)
I8P = I8.as_pointer()
VOID = ir.VoidType()

# مدمجات ناتجها حجز جديد لا مالك له. وما ليس هنا يرجع عدداً، أو عرضاً على وسيطه (sub، trim، byte_slice، from_c_str)
FRESH = frozenset({"replace", "upper", "lower", "join", "concat", "split", "keys", "values", "copy", "read_line", "list_of", "message",
                   "remove", "sorted", "str_from_bytes", "_str_format", "_str_from_memory", "_os_args", "_byte_list", "_str_repaired", "_os_last_error", "_take_item"})


class OwnershipCodegen:
    """قسم من CodeGenerator."""

    def heap(self, t):
        cached = self._heap_types.get(t)
        if cached is None:
            cached = self._heap_types[t] = holds(self.structs, t, HEAP)
        return cached

    # ------------------------------------------------------------- لكل نوع: التحرير العميق والنسخ العميق

    def own_parts(self, b, t):
        """أجزاء نوع مركّب التي تحجز: (نوع الجزء، موضعه من موضع الكل، شرط وجوده أو None)."""
        kind = t[0]
        if kind == "struct":
            for i, ft in enumerate(self.struct_layout(t)[1]):
                if self.heap(ft):
                    yield ft, (lambda s, i=i: b.gep(s, [I32(0), I32(i)])), None
        elif kind in ("opt", "fallible"):
            inner = t[1]
            if kind == "fallible":
                yield "error", (lambda s: b.gep(s, [I32(0), I32(0)])), None
            if inner != "void" and self.heap(inner):
                same = kind == "opt" and (inner == "error" or lang_types.is_pointer_like(inner))     # نص؟ وقائمة؟ وخطأ؟: لاشيء مؤشر فارغ أو صفر
                yield inner, (lambda s: s if same else b.gep(s, [I32(0), I32(1)])), None
        elif kind == "enum" and lang_types.is_tagged_union(t[1]):
            for index, _member in enumerate(lang_types.ENUMS[t[1]]):
                payload = lang_types.member_payload(t[1], index)
                if not any(self.heap(ft) for _n, ft in payload):
                    continue
                shape = ir.LiteralStructType([get_llvm_type(ft) for _n, ft in payload]).as_pointer()
                for i, (_n, ft) in enumerate(payload):
                    if self.heap(ft):
                        yield (ft, (lambda s, i=i, shape=shape: b.gep(b.bitcast(b.gep(s, [I32(0), I32(1)]), shape), [I32(0), I32(i)])),
                               (lambda s, index=index: b.icmp_unsigned("==", b.load(b.gep(s, [I32(0), I32(0)])), I64(index))))

    def drop_fn(self, t):
        """دالة: تحرّر ما في موضع من هذا النوع كله، وتفرّغ الموضع."""
        if t in self._own_drop:
            return self._own_drop[t]
        ty = get_llvm_type(t)
        f = FnBuilder(self, f"_own_drop_{len(self._own_drop)}", VOID, [ty.as_pointer()], ctx="default")
        self._own_drop[t] = f.fn
        b, slot = f.b, f.args[0]
        drop = lambda part, at: b.call(self.drop_fn(part), [at])        # noqa: E731
        if t == "str":
            self.str_free_buffer(b, b.load(slot))
        elif t == "error":
            from . import error_context
            value = b.load(slot)
            f.if_(error_context.is_box(b, value), lambda: b.call(error_context.runtime(self).function("release"), [value]))
        elif t[0] in ("list", "dict"):
            box = b.load(slot)

            def one_less():
                """الثابتة قد يملكها غير هذا الاسم: ينقص العدّاد وحده."""
                b.store(b.sub(b.load(box_owners(b, box)), I64(1)), box_owners(b, box))
                b.store(ir.Constant(ty, None), slot)
                b.ret_void()

            def free_box():
                if not is_dynamic(t):
                    f.if_(b.icmp_signed(">", b.load(box_owners(b, box)), I64(0)), one_less)
                if t[0] == "list" and self.heap(t[1]):
                    data = b.load(b.gep(box, [I32(0), I32(0)]))
                    f.count_loop(b.zext(b.load(b.gep(box, [I32(0), I32(1)])), I64), lambda i: drop(t[1], b.gep(data, [i])))
                elif t[0] == "dict" and self.heap(t[2]):
                    vals = b.load(b.gep(box, [I32(0), I32(1)]))
                    f.count_loop(b.zext(dict_impl.used_count(b, box), I64), lambda i: f.if_(
                        dict_impl.entry_is_live(b, box, i), lambda: drop(t[2], b.gep(vals, [i]))))
                b.call(self.box_free_fn(t), [b.bitcast(box, I8P)])      # ومفاتيح القاموس تُحرَّر هناك: يملكها هو (dict_impl)
            f.if_(b.icmp_unsigned("!=", box, ir.Constant(box.type, None)), free_box)
        elif t[0] == "array":
            f.count_loop(I64(t[2]), lambda i: drop(t[1], b.gep(slot, [I32(0), i])))
        else:
            for part, at, guard in self.own_parts(b, t):
                if guard is None:
                    drop(part, at(slot))
                else:
                    f.if_(guard(slot), lambda p=part, a=at: drop(p, a(slot)))
        b.store(ir.Constant(ty, None), slot)
        b.ret_void()
        return f.fn

    def drop_value_fn(self, t):
        """كسابقتها بقيمة لا بموضع: عنوان المتغير المحلي لا يخرج من دالته، فيبقى في المسجّلات."""
        if t not in self._own_drop_value:
            f = FnBuilder(self, f"_own_drop_value_{len(self._own_drop_value)}", VOID, [get_llvm_type(t)], ctx="default")
            self._own_drop_value[t] = f.fn
            f.b.call(self.drop_fn(t), [f.var(get_llvm_type(t), f.args[0])])
            f.b.ret_void()
        return self._own_drop_value[t]

    def drop_error(self, b, value):
        """خطأ بلا نص (أكثر الأخطاء) عدد: يُفحص هنا بلا نداء."""
        from . import error_context
        with b.if_then(error_context.is_box(b, value), likely=False):
            b.call(error_context.runtime(self).function("release"), [value])

    def drop_slot(self, b, slot, t):
        if t == "error":
            self.drop_error(b, b.load(slot))
            b.store(I64(0), slot)
            return
        if isinstance(slot, ir.AllocaInstr) and not is_wide(t):
            b.call(self.drop_value_fn(t), [b.load(slot)])
            b.store(ir.Constant(slot.type.pointee, None), slot)
        else:
            b.call(self.drop_fn(t), [slot])

    def clone_fn(self, t):
        """
        دالة (المصدر، الهدف): قيمة مستقلة من هذا النوع، بسياق حجز المستدعي. النص الذي يملأ مخزنه يُشارَك بعدّاده إن كان الحجز
        من الافتراضي؛ والعرض، وما بُني بمخصص صريح، والنسخ إلى مخصص صريح: بايتات جديدة.
        """
        if t in self._own_clone:
            return self._own_clone[t]
        ty = get_llvm_type(t)
        f = FnBuilder(self, f"_own_clone_{len(self._own_clone)}", VOID, [ty.as_pointer(), ty.as_pointer()], ctx="param")
        self._own_clone[t] = f.fn
        b = f.b
        src, dst = f.args

        def clone(part, s, d):
            self.alloc_call(b, self.clone_fn(part), [s, d])
        b.store(b.load(src), dst)
        if t == "str":
            value = b.load(src)
            owner = b.extract_value(value, 2)
            f.if_(b.icmp_unsigned("==", b.extract_value(value, 0), ir.Constant(I8P, None)), b.ret_void)       # لاشيء
            ctx = alloc_ctx(self, b)

            def share():
                cap = str_cap_slot(b, owner)
                whole = b.and_(b.icmp_unsigned("==", b.extract_value(value, 0), b.gep(owner, [I64(STR_BUF_HEAD)])),
                               b.icmp_unsigned("==", b.extract_value(value, 1), b.load(str_used_slot(b, owner))))
                # الإشارة: مخزن من مخصص صريح لا يُشارَك. والعدّاد الممتلئ كذلك: نسخة
                own_here = b.icmp_unsigned("<", b.load(cap), I64(STR_SHARE_LIMIT))

                def one_more():
                    b.store(b.add(b.load(cap), I64(STR_SHARE)), cap)
                    b.ret_void()
                f.if_(b.and_(whole, own_here), one_more)
            to_default = b.icmp_unsigned("==", ctx, NO_CTX) if ctx is not NO_CTX else ir.Constant(ir.IntType(1), 1)
            f.if_(b.and_(to_default, b.icmp_unsigned("!=", owner, ir.Constant(I8P, None))), share)
            # حرفيّ إلى الافتراضي يبقى كما هو (بايتات البرنامج)، وإلا نسخة
            f.if_(b.and_(to_default, b.icmp_unsigned("==", owner, ir.Constant(I8P, None))), b.ret_void)
            b.store(fresh_str(b, _copy_bytes(self, b, b.extract_value(value, 0), b.extract_value(value, 1))), dst)
        elif t == "error":                      # نصه لا يتغير: مالك آخر بعدّاد الصندوق (وفي أي مخصص: الصندوق من الافتراضي)
            from . import error_context
            value = b.load(src)

            def one_more():
                owners = b.gep(error_context.box_of(b, value), [I32(0), I32(0)])
                b.store(b.add(b.load(owners), I64(1)), owners)
            f.if_(error_context.is_box(b, value), one_more)
        elif t[0] in ("list", "dict") and not is_dynamic(t):
            # ثابتة: مالك آخر لها بعدّادها. وإلى مخصص صريح (danger)، أو منه: نسخة
            box = b.load(src)
            f.if_(b.icmp_unsigned("==", box, ir.Constant(box.type, None)), b.ret_void)
            ctx = alloc_ctx(self, b)
            default = self.allocators().default_value()
            to_default = b.icmp_unsigned("==", ctx, NO_CTX) if ctx is not NO_CTX else ir.Constant(ir.IntType(1), 1)

            def one_more():
                b.store(b.add(b.load(box_owners(b, box)), I64(1)), box_owners(b, box))
                b.ret_void()
            f.if_(b.and_(to_default, b.icmp_unsigned("==", box_allocator(b, box), default)), one_more)
            self.alloc_call(b, self.clone_fn(lang_types.dynamic_of(t)), [src, dst])
        elif t[0] == "list":
            box = b.load(src)

            def clone_list():
                elem_ty = get_llvm_type(t[1])
                count = b.load(b.gep(box, [I32(0), I32(1)]))
                header, data = emit_new_list(self, b, elem_ty, b.select(b.icmp_unsigned("<", count, I32(4)), I32(4), count))
                b.store(count, b.gep(header, [I32(0), I32(1)]))
                old, n = b.load(b.gep(box, [I32(0), I32(0)])), b.zext(count, I64)
                if self.heap(t[1]):
                    f.count_loop(n, lambda i: clone(t[1], b.gep(old, [i]), b.gep(data, [i])))
                else:
                    b.call(_c(self, "memcpy"), [b.bitcast(data, I8P), b.bitcast(old, I8P), b.mul(n, self.sizeof(b, elem_ty))])
                b.store(b.bitcast(header, ty), dst)
            f.if_(b.icmp_unsigned("!=", box, ir.Constant(box.type, None)), clone_list)
        elif t[0] == "dict":
            box, tmp = b.load(src), b.alloca(get_llvm_type(t[2]))
            rt = self.dict_runtime(t[1], t[2])

            def clone_dict():
                fresh = self.alloc_call(b, rt["new"], [])
                keys, vals = b.load(b.gep(box, [I32(0), I32(0)])), b.load(b.gep(box, [I32(0), I32(1)]))

                def entry(i):
                    if self.heap(t[2]):
                        clone(t[2], b.gep(vals, [i]), tmp)
                    else:
                        b.store(b.load(b.gep(vals, [i])), tmp)
                    b.call(rt["set"], [fresh, b.load(b.gep(keys, [i])), b.load(tmp)])
                f.count_loop(b.zext(dict_impl.used_count(b, box), I64),
                             lambda i: f.if_(dict_impl.entry_is_live(b, box, i), lambda: entry(i)))
                b.store(fresh, dst)
            f.if_(b.icmp_unsigned("!=", box, ir.Constant(box.type, None)), clone_dict)
        elif t[0] == "array":
            f.count_loop(I64(t[2]), lambda i: clone(t[1], b.gep(src, [I32(0), i]), b.gep(dst, [I32(0), i])))
        else:
            for part, at, guard in self.own_parts(b, t):
                if guard is None:
                    clone(part, at(src), at(dst))
                else:
                    f.if_(guard(src), lambda p=part, a=at: clone(p, a(src), a(dst)))
        b.ret_void()
        return f.fn

    def share_fn(self):
        """نص(نص): اسم آخر للنص من الافتراضي. الحالتان الشائعتان (مخزن كامل، وحرفيّ) بلا نداء، وما عداهما clone_fn."""
        if self._own_share is None:
            ty = get_llvm_type("str")
            f = FnBuilder(self, "_own_share", ty, [ty], ctx="default")
            f.fn.attributes.add("inlinehint")
            b, value = f.b, f.args[0]
            owner = b.extract_value(value, 2)
            f.if_(b.icmp_unsigned("==", owner, ir.Constant(I8P, None)), lambda: b.ret(value))
            cap = str_cap_slot(b, owner)
            held = b.load(cap)
            whole = b.and_(b.icmp_unsigned("==", b.extract_value(value, 0), b.gep(owner, [I64(STR_BUF_HEAD)])),
                           b.icmp_unsigned("==", b.extract_value(value, 1), b.load(str_used_slot(b, owner))))

            def one_more():
                b.store(b.add(held, I64(STR_SHARE)), cap)
                b.ret(value)
            f.if_(b.and_(whole, b.icmp_unsigned("<", held, I64(STR_SHARE_LIMIT))), one_more)
            src, dst = f.var(ty, value), b.alloca(ty)
            self.alloc_call(b, self.clone_fn("str"), [src, dst])
            b.ret(b.load(dst))
            self._own_share = f.fn
        return self._own_share

    def emit_clone(self, val, t, allocator=None):
        """قيمة مستقلة: من الافتراضي (أو سياق الحجز الجاري)، أو من allocator."""
        if t == "str" and allocator is None and alloc_ctx(self, self.builder) is NO_CTX:
            return self.builder.call(self.share_fn(), [val])
        ty = get_llvm_type(t)
        src, dst = self.alloca(ty, name="own_src"), self.alloca(ty, name="own_copy")
        if self.is_aggregate(t):
            self.copy_whole(self.builder, val, src)
        else:
            self.builder.store(val, src)
        if allocator is None:
            self.alloc_call(self.builder, self.clone_fn(t), [src, dst])
        else:
            ctx = self.alloca(ALLOC_CTX, name="own_ctx")
            for index, value in enumerate((allocator, I32(0), ir.Constant(I8P, None))):
                self.builder.store(value, self.builder.gep(ctx, [I32(0), I32(index)]))
            self.builder.call(self.clone_fn(t), [src, dst, self.builder.bitcast(ctx, I8P)])
        return dst if self.is_aggregate(t) else self.builder.load(dst)

    # ------------------------------------------------------------- قيمة تعبير: من يملكها

    def is_fresh(self, node):
        """هل يصنع التعبير قيمة لا مالك لها (حجزاً جديداً)؟ وإلا فهو قراءة من موضع يملكها، أو عرض عليه."""
        if isinstance(node, BinaryOpNode):
            return node.op == "+" and getattr(node, "sem_type", None) == "str"
        if isinstance(node, (ListNode, DictNode, ArrayNode, TupleNode, StructInitNode, CallExprNode, TryNode, ReadyNode, ErrorValueNode)):
            return True
        if is_fallible(getattr(node, "sem_type", None)):
            return True                         # parse(...) وأخواتها: الخطأ فيها ملك من ناداها
        if isinstance(node, FuncCallNode):
            builtin = resolve_builtin(node.name, self.symbol_table)
            if builtin is None:
                return True                     # كل دالة ترجع قيمة يملكها المستدعي
            name = builtin.names[0]
            if name == "str":
                return getattr(node.args[0], "sem_type", None) != "str"
            return name in FRESH
        return False

    def own_value(self, node, val, t):
        """قيمة التعبير بعد تقييمه، بحسب ما قرره ownership.py لموضعه."""
        if val is None or t is None or not self.heap(t):
            return val
        how = getattr(node, "sem_own", None)
        fresh = self.is_fresh(node)
        if how is None:                         # يُقرأ في هذه الجملة وحدها
            if fresh:
                self.keep_temp(val, t)
            return val
        if how == "name" or isinstance(node, (StringNode, NoneNode)):
            return val
        if fresh:
            allocator = self.manual_container_allocator(node) if how == "into" else None
            if allocator is not None:
                self.keep_temp(val, t)
                return self.emit_clone(val, t, allocator)
            if how == "detach":
                self.keep_temp(val, t)
                return self.emit_clone(val, t)
            return val
        if how == "manual":
            return val
        hidden = isinstance(node, VarNode) and node.name.startswith(("·row",))
        if (how == "move" or hidden) and isinstance(node, VarNode) and self.in_function:
            if self.is_aggregate(t):
                val = self.materialize(val, t)
            slot = self.symbol_table.get(node.name)["ptr"]
            self.builder.store(ir.Constant(slot.type.pointee, None), slot)
            return val
        if isinstance(node, GetFieldNode) and self.in_function and (
                how == "move_part" or isinstance(node.obj_expr, VarNode) and node.obj_expr.name.startswith("·")):
            # «a, b = t»: كل جزء ينتقل من المتغير المخفي إلى اسمه. و«return p.items»: الحقل ينتقل إلى المستدعي (0.23.0)
            if self.is_aggregate(t):
                val = self.materialize(val, t)
            part, _t = self.eval_slot(node)
            self.builder.store(ir.Constant(part.type.pointee, None), part)
            return val
        return self.emit_clone(val, t, self.manual_container_allocator(node))

    def manual_container_allocator(self, node):
        """نسخة توضع في حاوية بُنيت بمخصص صريح تُحجز منه، فتعود معها حين يُعاد."""
        link = getattr(node, "sem_own_into", None)
        target = link.node if link is not None else None
        if not getattr(node, "sem_own_manual_target", False) or not isinstance(target, VarNode):
            return None
        info = self.symbol_table.get(target.name)
        if not (isinstance(info["type"], tuple) and info["type"][0] in ("list", "dict")):
            return None
        return box_allocator(self.builder, self.builder.load(info["ptr"]))

    # ------------------------------------------------------------- المؤقتات، والمتغيرات، ونهاية الدالة

    def keep_temp(self, val, t):
        """حجز لا مالك له: في خانة تُحرَّر عند نهاية جملته، أو عند خروج الدالة إن قُطعت الجملة."""
        slot = self.new_var_slot(get_llvm_type(t), "own_temp")
        if self.in_function:
            self.frame.owned.append((slot, t))
        b = self.builder
        if self.loop_stack:
            self.drop_slot(b, slot, t)          # «skip» و«stop» في وسط جملة يتركانها ممتلئة
        if self.is_aggregate(t) or is_fallible(t) and is_wide(t):
            self.copy_whole(b, val, slot)
        else:
            b.store(val, slot)
        if self.own_temps:
            self.own_temps[-1].append((slot, t))

    def drop_loose(self, val, t):
        """قيمة في اليد لا موضع لها ولا مالك: تُحرَّر الآن."""
        if t == "error":
            return self.drop_error(self.builder, val)
        if is_wide(t) and isinstance(val.type, ir.PointerType) and val.type.pointee == get_llvm_type(t):
            return self.builder.call(self.drop_fn(t), [val])
        self.builder.call(self.drop_value_fn(t), [self.builder.load(val) if self.is_aggregate(t) and isinstance(val.type, ir.PointerType) else val])

    def drop_temps(self):
        temps = self.own_temps.pop() if self.own_temps else []      # فارغة: خطأ ترجمة أوقف دالة في منتصفها
        if self.builder.block.is_terminated:
            return
        for slot, t in reversed(temps):
            self.drop_slot(self.builder, slot, t)

    def own_variable(self, slot, t):
        """متغير يملك قيمته: تُحرَّر عند خروج الدالة على كل طريق (أو نهاية البرنامج لثابت الملف). والمنقول والمحرَّر خانته فارغة."""
        if self.heap(t):
            (self.frame.owned if self.in_function else self.own_globals).append((slot, t))

    def set_part(self, node, name, val, t, slot):
        """
        متغير حلقة أو رابط match يأخذ قيمته. ما لا يُكتب عليه في جسمه اسم للقراءة لا يملك؛ وما يُكتب عليه (sem_own_parts) يملك
        نسخته: تُحرَّر نسخة الدورة السابقة هنا، والأخيرة عند خروج الدالة.
        """
        if name not in getattr(node, "sem_own_parts", ()):
            return self.assign(val, t, slot)
        val = self.emit_clone(val, t)
        self.drop_slot(self.builder, slot, t)
        self.store_typed(val, t, slot)
        self.own_variable(slot, t)

    def drop_frame(self, frame):
        seen = set()
        for slot, t in frame.owned:
            if id(slot) not in seen:
                seen.add(id(slot))
                self.drop_slot(self.builder, slot, t)

    def drop_globals(self):
        """ثوابت الملفات عند نهاية البرنامج: فلا يبقى شيء يذكره تقرير الكاشف."""
        for slot, t in self.own_globals:        # بالقيمة وبلا تفريغ: عنوان الثابت لا يخرج، فيبقى محلّل LLVM يعرفه ثابتاً
            self.builder.call(self.drop_value_fn(t), [self.builder.load(slot)])

    STORES = (AssignNode, ConstAssignNode, IndexAssignNode, SetFieldNode, DerefAssignNode, AugAssignNode)

    def execute_owning(self, node):
        """جملة: تُعرف أتكتب في موضع يملك، وتُحرَّر عند نهايتها ما بنته ولا مالك له."""
        loop = isinstance(node, ForInNode) and self.in_function
        names = [(self.symbol_table.home(n), n) for n in node.names()] if loop else []
        # اسم الحلقة لها وحدها: لا يُكتب عنصر مستعار فوق متغير يملك
        hidden = [(table, n, table.symbols.pop(n)) for table, n in names if table.contains_locally(n)]
        before = self.own_storing
        self.own_storing = isinstance(node, self.STORES) and not getattr(node, "sem_own_name", False) \
            and not getattr(node, "sem_own_manual", False)
        self.own_temps.append([])
        try:
            return self._execute_statement(node)
        finally:
            self.own_storing = before
            self.drop_temps()
            for table, n in names:              # وينتهي بها: w = ... بعدها متغير جديد، لا كتابة في خانة لا تملك (0.21.2)
                table.symbols.pop(n, None)
            for table, n, symbol in hidden:
                table.symbols[n] = symbol

    def eval_built(self, node):
        """قيمة حرفية يملكها من يطلبها هنا (copy([..], a)): لا تُحرَّر عند نهاية الجملة."""
        return self._eval_expr(node)

    def drop_grown(self, old, new):
        """ن += ذيل نقل النص إلى مخزن أكبر: القديم لا يراه أحد سواه، فيُحرَّر."""
        if self._own_grown is None:
            f = FnBuilder(self, "_own_grown", VOID, [I8P, I8P], ctx="default")
            b = f.b
            text = b.insert_value(ir.Constant(get_llvm_type("str"), None), f.args[0], 2)
            f.if_(b.icmp_unsigned("!=", f.args[0], f.args[1]), lambda: self.str_free_buffer(b, text))
            b.ret_void()
            self._own_grown = f.fn
        self.builder.call(self._own_grown, [old, new])

    def alone(self, value):
        """قبل += : نص يحمله غيره يُنسخ أولاً، فلا يكتب أحد في مخزن يراه اثنان."""
        if self._own_alone is None:
            ty = get_llvm_type("str")
            f = FnBuilder(self, "_own_alone", ty, [ty], ctx="default")
            b, text = f.b, f.args[0]
            owner = b.extract_value(text, 2)

            def check():
                cap = str_cap_slot(b, owner)

                def split():
                    b.store(b.sub(b.load(cap), I64(STR_SHARE)), cap)
                    b.ret(fresh_str(b, _copy_bytes(self, b, b.extract_value(text, 0), b.extract_value(text, 1))))
                f.if_(b.icmp_signed(">=", b.load(cap), I64(STR_SHARE)), split)
            f.if_(b.icmp_unsigned("!=", owner, ir.Constant(I8P, None)), check)
            b.ret(text)
            self._own_alone = f.fn
        return self.builder.call(self._own_alone, [value])

    def take_dict_value(self, rt, hdr, key, val_t, node):
        """d[k] = v على مفتاح موجود: القيمة السابقة في موضع مؤقت (وصفر إن لم تكن)، لتُحرَّر بعد الكتابة. أو None إن لم تُملك."""
        if not self.heap(val_t) or getattr(node, "sem_own_manual", False):
            return None
        b = self.builder
        ty = get_llvm_type(val_t)
        old = self.alloca(ty, name="own_replaced")
        b.store(ir.Constant(ty, None), old)
        slot = b.call(rt["lookup"], [hdr, key])
        some, done = self.current_func.append_basic_block("own_old"), self.current_func.append_basic_block("own_new")
        b.cbranch(b.icmp_unsigned("!=", slot, ir.Constant(slot.type, None)), some, done)
        b.position_at_end(some)
        b.store(b.load(slot), old)
        b.branch(done)
        b.position_at_end(done)
        return old

    def free_owned(self, node):
        """free(x) على اسم يملك: تحرير عميق الآن، والاسم يُفرَّغ. يرجع خطاء إن كان مما يديره كاتبه."""
        target = node.args[0]
        t = self.sem(target)
        if not self.heap(t) or getattr(node, "sem_own_manual", False):
            return False
        if isinstance(target, (VarNode, GetFieldNode, IndexNode)):
            slot, slot_t = self.eval_slot(target)
            self.drop_slot(self.builder, slot, slot_t)
        else:
            self.eval_expr(target)              # مؤقت: نهاية الجملة تحرّره
        return True
