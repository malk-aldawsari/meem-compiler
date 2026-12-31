# my_compiler/error_context.py
"""
قيمة الخطأ (0.23.0): اسم، ونص اختياري هو error.X("شرح"). قيمة واحدة من 64 بتاً، و0 هو nil:

    مفرد     (التتبّع << 17) | (رمز الاسم << 1) | 1       خطأ بلا نص: لا حجز، ولا يُحرَّر
    صندوق    مؤشر زوجي إلى { كم مالكاً آخر، الرمز، رقم النظام، التتبّع، النص }

فالخطأ يملك نصه كما تملك القيم نصوصها (codegen_own.py: يُشارَك بعدّاده، ويُحرَّر مع آخر من يحمله)، ويبقى صحيحاً مهما كثرت الأخطاء بعده. (كان في
0.11–0.22 مقبضاً على حلقة من 64 خانة يُكتب فوقها.) والمقارنة وmatch واسم الخطأ على الرمز وحده.

والتتبّع رقم يزيد مع كل خطأ يُرجَع أول مرة (46 بتاً: لا يُبلغ)، وبه يُعرف منشؤه ومساره في حلقة من آخر 64 خطأً، لرسالة «خطأ لم يُعالَج» وحدها:
ما كُتب فوقه لا يُطبع له مسار، ونصه كما هو.
"""

import llvmlite.ir as ir

from . import lang_types
from .builtin_funcs import Builtin, register, I8, I32, I64, I8P
from .lang_types import UNKNOWN, type_to_arabic
from .runtime_lib import FnBuilder, alloc_call, fresh_str, _copy_bytes
from .values import STR_TYPE

I1 = ir.IntType(1)
VOID = ir.VoidType()

SLOTS = 64
TRACE_DEPTH = 16
TRACE_SHIFT = 17
TRACE_BYTES = 8192              # أسطر المنشأ والمسار (17 موضعاً على الأكثر)

BOX = ir.LiteralStructType([I64, I32, I32, I64, STR_TYPE])   # { مالكون آخرون، الرمز، errno، التتبّع، النص }
TRACE_ENTRY = ir.LiteralStructType([I8P, I32, I8P])          # { الملف، السطر، الدالة }
SLOT = ir.LiteralStructType([
    I64,                            # 0 رقم التتبّع
    I8P, I32, I8P,                  # 1-3 المنشأ: الملف، السطر، الدالة
    I32,                            # 4 عدد مواضع المسار
    ir.ArrayType(TRACE_ENTRY, TRACE_DEPTH),   # 5 المسار
])
NO_SLOT = ir.Constant(SLOT.as_pointer(), None)

# وصف عربي لأرقام النظام الشائعة (لينكس x86-64، glibc وmusl)؛ وغيرها نص strerror
ERRNO_TEXT = {
    1: "the operation is not allowed", 2: "no file or directory by this name", 4: "the call was interrupted by a signal", 5: "an input or output error",
    9: "an invalid file descriptor", 11: "the resource is not available now, try again", 12: "out of memory", 13: "permission denied",
    16: "the resource is busy", 17: "it already exists", 20: "not a directory", 21: "a directory, not a file", 22: "an invalid argument",
    23: "the open-file table is full", 24: "too many open files", 26: "the file is being executed", 27: "the file is larger than allowed",
    28: "no space left on the disk", 29: "seeking is not possible", 30: "a read-only file system", 31: "too many links",
    32: "the other end was closed", 36: "the file name is longer than allowed", 39: "the directory is not empty", 40: "too many nested symbolic links",
    95: "the operation is not supported", 98: "the address is in use", 104: "the other end dropped the connection", 110: "the connection timed out",
    111: "the connection was refused", 113: "no route to the host",
}


def plain(code):
    """قيمة الخطأ بلا نص، ثابتاً."""
    return I64((code << 1) | 1)


def plain_value(b, code):
    """الرمز (i32) قيمةَ خطأ بلا نص، و0 يبقى nil."""
    wide = b.zext(code, I64)
    return b.select(b.icmp_unsigned("==", wide, I64(0)), I64(0), b.or_(b.shl(wide, I64(1)), I64(1)))


def is_box(b, errval):
    return b.and_(b.icmp_unsigned("!=", errval, I64(0)), b.icmp_unsigned("==", b.and_(errval, I64(1)), I64(0)))


def box_of(b, errval):
    return b.inttoptr(errval, BOX.as_pointer())


class ErrorContextRuntime:
    def __init__(self, cg):
        self.cg = cg
        self.functions = {}
        # لكل خيط حين يأتي التزامن (cg.thread_state)
        self.ring = cg.thread_state("_meem_error_ring", ir.ArrayType(SLOT, SLOTS))
        self.next = cg.thread_state("_meem_error_next", I64)

    def function(self, name):
        if name not in self.functions:
            self.functions[name] = getattr(self, f"_build_{name}")()
        return self.functions[name]

    def field(self, b, slot, index):
        return b.gep(slot, [I32(0), I32(index)])

    # ------------------------------------------------------------------ القيمة

    def _build_code(self):
        """i32 (قيمة الخطأ): رمز اسمها، و0 لـ nil."""
        f = FnBuilder(self.cg, "_meem_error_code", I32, [I64])
        f.fn.attributes.add("alwaysinline")
        b, errval = f.b, f.args[0]
        f.if_(is_box(b, errval), lambda: b.ret(b.load(self.field(b, box_of(b, errval), 1))))
        b.ret(b.trunc(b.and_(b.lshr(errval, I64(1)), I64(0xFFFF)), I32))
        return f.fn

    def code(self, errval):
        return self.cg.builder.call(self.function("code"), [errval])

    def _build_box(self):
        """i64 (رمز، errno، نص يملكه الصندوق): خطأ بنص. وإن تعذّر حجز الصندوق فالخطأ بلا نص."""
        cg = self.cg
        f = FnBuilder(cg, "_meem_error_box", I64, [I32, I32, STR_TYPE], ctx="default")
        b = f.b
        code, errno, text = f.args
        size = cg.sizeof(b, BOX)
        if cg.debug_mem:
            runtime, where = cg.allocators(), cg.rc_debug_globals()
            raw = b.call(runtime.function("alloc"), [runtime.default_value(), size, b.load(where["line"]), b.load(where["file"])])
        else:
            raw = b.call(cg.malloc_fn, [size])
        f.if_(b.icmp_unsigned("==", raw, ir.Constant(I8P, None)), lambda: b.ret(plain_value(b, code)))
        box = b.bitcast(raw, BOX.as_pointer())
        for index, value in enumerate((I64(0), code, errno, I64(0), text)):
            b.store(value, self.field(b, box, index))
        b.ret(b.ptrtoint(box, I64))
        return f.fn

    def _build_release(self):
        """void (صندوق): مالك أقل، والأخير يحرّر النص والصندوق."""
        cg = self.cg
        f = FnBuilder(cg, "_meem_error_release", VOID, [I64], ctx="default")
        b = f.b
        box = box_of(b, f.args[0])
        owners = self.field(b, box, 0)
        held = b.load(owners)

        def one_less():
            b.store(b.sub(held, I64(1)), owners)
            b.ret_void()
        f.if_(b.icmp_signed(">", held, I64(0)), one_less)
        cg.str_free_buffer(b, b.load(self.field(b, box, 4)))
        raw = b.bitcast(box, I8P)
        if cg.debug_mem:
            runtime = cg.allocators()
            b.call(runtime.function("free"), [runtime.default_value(), raw, I32(0), ir.Constant(I8P, None)])
        else:
            b.call(cg.extern("free", ir.FunctionType(VOID, [I8P])), [raw])
        b.ret_void()
        return f.fn

    # ------------------------------------------------------------------ المنشأ والمسار

    def _build_slot(self):
        """خانة التتبّع لهذا الخطأ، أو مؤشر فارغ (لم يُرجَع بعد، أو كُتب فوقها)."""
        f = FnBuilder(self.cg, "_meem_error_slot", SLOT.as_pointer(), [I64])
        b, errval = f.b, f.args[0]
        seq = f.var(I64, b.lshr(errval, I64(TRACE_SHIFT)))
        f.if_(is_box(b, errval), lambda: b.store(b.load(self.field(b, box_of(b, errval), 3)), seq))
        f.if_(b.icmp_unsigned("==", b.load(seq), I64(0)), lambda: b.ret(NO_SLOT))
        slot = b.gep(self.ring, [I32(0), b.and_(b.load(seq), I64(SLOTS - 1))])
        b.ret(b.select(b.icmp_unsigned("==", b.load(self.field(b, slot, 0)), b.load(seq)), slot, NO_SLOT))
        return f.fn

    def _build_at(self):
        """
        i64 (قيمة الخطأ، الملف، السطر، الدالة، تتبّع؟): أول موضع يُرجَع منه الخطأ منشؤه، وما بعده يُضاف إلى المسار حين «تتبّع» (16 موضعاً، وما
        زاد يُعدّ). وnil يرجع كما هو.
        """
        f = FnBuilder(self.cg, "_meem_error_at", I64, [I64, I8P, I32, I8P, I32])
        f.fn.attributes.add("noinline")
        b = f.b
        errval, file_name, line, func, trace = f.args
        f.if_(b.icmp_unsigned("==", errval, I64(0)), lambda: b.ret(I64(0)))
        boxed = is_box(b, errval)
        seq = f.var(I64, b.lshr(errval, I64(TRACE_SHIFT)))
        f.if_(boxed, lambda: b.store(b.load(self.field(b, box_of(b, errval), 3)), seq))

        def first():
            fresh = b.add(b.load(self.next), I64(1))
            b.store(fresh, self.next)
            slot = b.gep(self.ring, [I32(0), b.and_(fresh, I64(SLOTS - 1))])
            for index, value in enumerate((fresh, file_name, line, func, I32(0))):
                b.store(value, self.field(b, slot, index))

            def in_box():
                b.store(fresh, self.field(b, box_of(b, errval), 3))
                b.ret(errval)
            f.if_(boxed, in_box)
            b.ret(b.or_(errval, b.shl(fresh, I64(TRACE_SHIFT))))
        f.if_(b.icmp_unsigned("==", b.load(seq), I64(0)), first)

        def record():
            slot = b.gep(self.ring, [I32(0), b.and_(b.load(seq), I64(SLOTS - 1))])

            def known():
                n = b.load(self.field(b, slot, 4))

                def store():
                    entry = b.gep(slot, [I32(0), I32(5), n])
                    for index, value in enumerate((file_name, line, func)):
                        b.store(value, b.gep(entry, [I32(0), I32(index)]))
                f.if_(b.icmp_signed("<", n, I32(TRACE_DEPTH)), store)
                b.store(b.add(n, I32(1)), self.field(b, slot, 4))
            f.if_(b.icmp_unsigned("==", b.load(self.field(b, slot, 0)), b.load(seq)), known)
        f.if_(b.icmp_unsigned("!=", trace, I32(0)), record)
        b.ret(errval)
        return f.fn

    def _build_errno_text(self):
        """i8* (رقم النظام): وصفه بالعربية للأرقام الشائعة، وإلا strerror."""
        cg = self.cg
        f = FnBuilder(cg, "_meem_errno_text", I8P, [I32])
        b = f.b
        other = f.fn.append_basic_block("other")
        switch = b.switch(f.args[0], other)
        for number, text in ERRNO_TEXT.items():
            bb = f.fn.append_basic_block(f"errno_{number}")
            switch.add_case(I32(number), bb)
            b.position_at_end(bb)
            b.ret(cg.string_pool.get_global_string_ptr(b, text))
        b.position_at_end(other)
        b.ret(b.call(cg.extern("strerror", ir.FunctionType(I8P, [I32])), [f.args[0]]))
        return f.fn

    def _build_trace_text(self):
        """i64 (قيمة الخطأ، مخزن، سعته): أسطر «نشأ في: ...» و«ثم: ...» بعد رسالة الخطأ الذي لم يُعالَج، أو لا شيء."""
        cg = self.cg
        f = FnBuilder(cg, "_meem_error_trace_text", I64, [I64, I8P, I64])
        b = f.b
        errval, buf, cap = f.args
        at = f.var(I64, I64(0))
        memcpy = cg.extern("memcpy", ir.FunctionType(I8P, [I8P, I8P, I64]))
        strlen = cg.extern("strlen", ir.FunctionType(I64, [I8P]))
        num = b.bitcast(b.alloca(ir.ArrayType(I8, 24)), I8P)

        def put(text, length):
            room = b.sub(b.sub(cap, I64(1)), b.load(at))
            n = b.select(b.icmp_signed("<", length, room), length, room)
            n = b.select(b.icmp_signed("<", n, I64(0)), I64(0), n)
            b.call(memcpy, [b.gep(buf, [b.load(at)]), text, n])
            b.store(b.add(b.load(at), n), at)

        def put_c(text):
            if isinstance(text, str):
                put(cg.string_pool.get_global_string_ptr(b, text), I64(len(text.encode("utf-8"))))
            else:
                put(text, b.call(strlen, [text]))

        def place(file_name, line, func):
            # «ملف:سطر (دالة)»، و«سطر ن» في برنامج من ملف واحد
            null = ir.Constant(I8P, None)
            named_bb, bare_bb, after_bb = (f.fn.append_basic_block(x) for x in ("named", "bare", "placed"))
            b.cbranch(b.icmp_unsigned("==", file_name, null), bare_bb, named_bb)
            b.position_at_end(named_bb)
            put_c(file_name)
            put_c(":")
            b.branch(after_bb)
            b.position_at_end(bare_bb)
            put_c("line ")
            b.branch(after_bb)
            b.position_at_end(after_bb)
            put(num, b.call(cg.runtime("int_text"), [b.sext(line, I64), num]))

            def with_func():
                put_c(" (")
                put_c(func)
                put_c(")")

            f.if_(b.icmp_unsigned("!=", func, null), with_func)

        slot = b.call(self.function("slot"), [errval])
        f.if_(b.icmp_unsigned("==", slot, NO_SLOT), lambda: b.store(I8(0), buf))
        f.if_(b.icmp_unsigned("==", slot, NO_SLOT), lambda: b.ret(I64(0)))
        put_c("\n  raised in: ")
        place(b.load(self.field(b, slot, 1)), b.load(self.field(b, slot, 2)), b.load(self.field(b, slot, 3)))
        count = b.load(self.field(b, slot, 4))
        shown = b.select(b.icmp_signed("<", count, I32(TRACE_DEPTH)), count, I32(TRACE_DEPTH))

        def step(i):
            entry = b.gep(slot, [I32(0), I32(5), b.trunc(i, I32)])
            put_c("\n  then:      ")
            place(b.load(b.gep(entry, [I32(0), I32(0)])), b.load(b.gep(entry, [I32(0), I32(1)])),
                  b.load(b.gep(entry, [I32(0), I32(2)])))

        f.count_loop(b.sext(shown, I64), step)

        def more():
            put_c("\n  and ")
            put(num, b.call(cg.runtime("int_text"), [b.sext(b.sub(count, I32(TRACE_DEPTH)), I64), num]))
            put_c(" others")

        f.if_(b.icmp_signed(">", count, I32(TRACE_DEPTH)), more)
        b.store(I8(0), b.gep(buf, [b.load(at)]))
        b.ret(b.load(at))
        return f.fn

    # ------------------------------------------------------------------ ما تبنيه المدمجات عند فشلها

    def _build_number(self):
        """
        i64 (رمز، بايتات، طولها): خطأ التحويل إلى عدد أو كسر: 'النص' ليس عدداً، أو 'النص' خارج المدى. النص يُقصّ
        إلى 60 بايتاً على حدّ حرف، و«…» بعده تقول ذلك.
        """
        cg = self.cg
        f = FnBuilder(cg, "_meem_error_number", I64, [I32, I8P, I64], ctx="default")
        b = f.b
        code, data, length = f.args
        pool = cg.string_pool
        take = f.var(I64, b.select(b.icmp_signed("<", length, I64(60)), length, I64(60)))
        cut = b.icmp_signed("<", b.load(take), length)
        f.if_(cut, lambda: f.while_(
            lambda: b.and_(b.icmp_signed(">", b.load(take), I64(0)), b.icmp_unsigned(
                "==", b.and_(b.load(b.gep(data, [b.load(take)])), I8(0xC0)), I8(0x80))),
            lambda: b.store(b.sub(b.load(take), I64(1)), take)))
        far = b.icmp_unsigned("==", code, I32(lang_types.error_code("OutOfRange")))
        dots, range_text, format_text = "…'", " is outside the range", " is not a number"
        size = lambda t: I64(len(t.encode("utf-8")))                                    # noqa: E731
        text = lambda t: pool.get_global_string_ptr(b, t)                               # noqa: E731
        pieces = [(text("'"), I64(1)), (data, b.load(take)), (b.select(cut, text(dots), text("'")), b.select(cut, size(dots), I64(1))),
                  (b.select(far, text(range_text), text(format_text)), b.select(far, size(range_text), size(format_text)))]
        b.ret(b.call(self.function("box"), [code, I32(0), self.joined(b, pieces)]))
        return f.fn

    def joined(self, b, pieces):
        """نص جديد من قطع [(بايتات، طول)] في دالة تشغيل (من الافتراضي)."""
        cg = self.cg
        memcpy = cg.extern("memcpy", ir.FunctionType(I8P, [I8P, I8P, I64]))
        total = I64(0)
        for _data, n in pieces:
            total = b.add(total, n)
        buf = alloc_call(cg, b, cg.runtime("str_alloc"), [total])
        at = I64(0)
        for data, n in pieces:
            b.call(memcpy, [b.gep(buf, [at]), data, n])
            at = b.add(at, n)
        return fresh_str(b, buf)

    def _build_system(self):
        """
        i64 (رمز، errno، بايتات ما كان العمل عليه، طولها): خطأ دالة نظام، ونصه «الموضوع (وصف errno)»، أو الوصف وحده إن كان الموضوع فارغاً.
        """
        cg = self.cg
        f = FnBuilder(cg, "_meem_error_system", I64, [I32, I32, I8P, I64], ctx="default")
        b = f.b
        code, errno, data, length = f.args
        what = b.call(self.function("errno_text"), [errno])
        n = b.call(cg.extern("strlen", ir.FunctionType(I64, [I8P])), [what])
        alone = b.icmp_unsigned("==", length, I64(0))
        text = lambda t: cg.string_pool.get_global_string_ptr(b, t)                     # noqa: E731
        f.if_(alone, lambda: b.ret(b.call(self.function("box"), [code, errno, self.joined(b, [(what, n)])])))
        b.ret(b.call(self.function("box"), [code, errno, self.joined(b, [(data, length), (text(" ("), I64(2)), (what, n), (text(")"), I64(1))])]))
        return f.fn

    def on_failure(self, code, build):
        """عند الفشل وحده (الرمز i32 غير 0): قيمة الخطأ التي يبنيها build()؛ وعند النجاح 0. مسار الفشل وحده يدفع الكلفة."""
        b = self.cg.builder
        start = b.block
        fn = start.function
        fail_bb, done_bb = fn.append_basic_block("error_made"), fn.append_basic_block("error_done")
        b.cbranch(b.icmp_unsigned("!=", code, I32(0)), fail_bb, done_bb)
        b.position_at_end(fail_bb)
        errval = build()
        here = self.cg.builder.block
        self.cg.builder.branch(done_bb)
        b.position_at_end(done_bb)
        phi = b.phi(I64, name="error_value")
        phi.add_incoming(I64(0), start)
        phi.add_incoming(errval, here)
        return phi

    def with_number_context(self, code, data, length):
        return self.on_failure(code, lambda: self.cg.builder.call(self.function("number"), [code, data, length]))

    def make(self, code, text, errno=None):
        """خطأ بنص يملكه (قيمة نص جاهزة)."""
        return self.cg.builder.call(self.function("box"), [code, errno if errno is not None else I32(0), text])

    # ------------------------------------------------------------------ قراءته

    def text_view(self, errval):
        """(هل له نص؟، نصه): عرض على ما في الصندوق."""
        b = self.cg.builder
        slot = self.cg.alloca(STR_TYPE, name="error_view")
        b.store(ir.Constant(STR_TYPE, None), slot)
        with b.if_then(is_box(b, errval)):
            b.store(b.load(self.field(b, box_of(b, errval), 4)), slot)
        view = b.load(slot)
        return b.icmp_unsigned("!=", b.extract_value(view, 1), I64(0)), view

    def name(self, errval):
        """(بايتات اسمه، طولها)."""
        cg = self.cg
        text = cg.builder.call(cg.error_name_fn(), [self.code(errval)])
        return text, cg.builder.call(cg.extern("strlen", ir.FunctionType(I64, [I8P])), [text])

    def pieces(self, errval):
        """قطع «الاسم: النص»، أو «الاسم» وحده، لنص يُدمج أو يُطبع: [(بايتات، طول)]."""
        name, size = self.name(errval)
        has, view = self.text_view(errval)
        b = self.cg.builder
        colon = self.cg.string_pool.get_global_string_ptr(b, ": ")
        data = b.select(has, b.extract_value(view, 0), colon)
        return [(name, size), (colon, b.select(has, I64(2), I64(0))), (data, b.extract_value(view, 1))]

    def errno_of(self, errval):
        b = self.cg.builder
        slot = self.cg.alloca(I32, name="error_errno")
        b.store(I32(0), slot)
        with b.if_then(is_box(b, errval)):
            b.store(b.load(self.field(b, box_of(b, errval), 2)), slot)
        return b.load(slot)

    def trace(self, errval):
        """أسطر منشئه ومساره (لرسالة «خطأ لم يُعالَج»)، نص C."""
        cg = self.cg
        buf = cg.builder.bitcast(cg.alloca(ir.ArrayType(I8, TRACE_BYTES), name="error_trace"), I8P)
        cg.builder.call(self.function("trace_text"), [errval, buf, I64(TRACE_BYTES)])
        return buf


def runtime(cg):
    if getattr(cg, "_error_context", None) is None:
        cg._error_context = ErrorContextRuntime(cg)
    return cg._error_context


# ===================================================================
#  المدمجات: رسالة، رقم_النظام، اسم_الخطأ (منذ 0.11.0)
# ===================================================================

def _require_error(an, node, t, what):
    if t not in ("error", UNKNOWN):
        an.raise_error(f"'{node.name}' takes an error value but '{type_to_arabic(t)}' was found", node.args[0],
                       hint=f"{what}: the  err  inside  f() iferr:")


@register
class ErrorMessage(Builtin):
    names = ("message",)
    usage = "message(e[, allocator])"
    summary = ("the text of the error (what was between the brackets when it was made: error.BadLine(\"the text\")); an error with no text gives "
               "its name, as error_name does. Always a str (since 0.22.1), and right however many errors were made since (0.23.0)")
    returns = "str"
    returns_label = "str"
    takes_allocator = True

    def check(self, an, node, arg_types):
        _require_error(an, node, arg_types[0], "the text of an error value")

    def emit(self, cg, node):
        errval, _ = cg.eval_expr(node.args[0])
        context = runtime(cg)
        name, size = context.name(errval)
        has, view = context.text_view(errval)
        b = cg.builder
        data = b.select(has, b.extract_value(view, 0), name)
        length = b.select(has, b.extract_value(view, 1), size)
        return cg.with_string_allocator(node, lambda: cg.copy_to_string(data, length)), "str"


@register
class ErrorSystemNumber(Builtin):
    names = ("errno",)
    usage = "errno(e)"
    summary = "the system error number (errno) carried by the error, or 0"
    returns = "int"
    pure = True

    def check(self, an, node, arg_types):
        _require_error(an, node, arg_types[0], "the system number of an error value")

    def emit(self, cg, node):
        errval, _ = cg.eval_expr(node.args[0])
        return cg.builder.sext(runtime(cg).errno_of(errval), I64), "int"


@register
class ErrorName(Builtin):
    names = ("error_name",)
    usage = "error_name(e)"
    summary = "the error's name alone as text (without its text), with no allocation: for a map key or a comparison"
    returns = "str"
    pure = True

    def check(self, an, node, arg_types):
        _require_error(an, node, arg_types[0], "the name of an error value")

    def emit(self, cg, node):
        errval, _ = cg.eval_expr(node.args[0])
        b = cg.builder
        text, length = runtime(cg).name(errval)
        view = b.insert_value(b.insert_value(ir.Constant(STR_TYPE, None), text, 0), length, 1)
        return view, "str"
