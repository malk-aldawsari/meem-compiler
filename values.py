# my_compiler/values.py

import llvmlite.ir as ir

# قيمة النص (انظر get_llvm_type): { i8* البايتات، i64 الطول بالبايتات، i8* المالك }
STR_TYPE = ir.LiteralStructType([ir.IntType(8).as_pointer(), ir.IntType(64), ir.IntType(8).as_pointer()])

I32 = ir.IntType(32)


# أنواع LLVM المسمّاة للهياكل: اسم الهيكل -> نوعه. نوع الهيكل في المجمّع اسمه وحده ("struct", الاسم)،
# والمولّد يسجّل نوع LLVM عند تعريف الهيكل (ويفرغ السجل عند بدء كل ترجمة).
class _StructTypes(dict):
    """النوع المسمّى يُعلن عند أول طلب (قد يُذكر هيكل قبل تسجيل جسمه)، وجسمه يُملأ عند تسجيله."""
    context = None
    layouts = {}            # اسم الهيكل -> (أسماء حقوله، أنواعها): سجل المولّد، لحساب الحجم (storage_size)

    def __missing__(self, name):
        self[name] = self.context.get_identified_type(f"struct.{name}")
        return self[name]


STRUCT_LLVM_TYPES = _StructTypes()

# أنواع LLVM للتعدادات الموسومة: اسم التعداد -> نوعه. يُفرغ عند بدء كل ترجمة.
_TAGGED_UNION_LLVM_TYPES = {}


def storage_size(t):
    """
    (حجم ABI، محاذاته) بالبايت لخانة نوع من أنواع ميم في x86-64. يُحسب من النوع لا من نوع LLVM: القائمة والقاموس والمؤشر ثمانية
    بلا نظر فيما تحويه، فتعداد يحوي قائمة من نفسه له حجم.
    """
    from . import lang_types as _lt
    if isinstance(t, tuple):
        kind = t[0]
        if kind in ("list", "dict", "ptr", "func"):
            return 8, 8
        if kind == "slice":
            return 24, 8
        if kind == "array":
            size, align = storage_size(t[1])
            return size * t[2], align
        if kind == "struct":
            fields = (STRUCT_LLVM_TYPES.layouts.get(t[1]) or _lt.TUPLES[t[1]])[1]
            return _packed_size(fields, STRUCT_LLVM_TYPES[t[1]].packed)
        if kind == "enum" and _lt.is_tagged_union(t[1]):
            return 8 + _payload_size(t[1]), 8
        if kind == "opt" and t[1] != "error":
            return storage_size(t[1]) if _lt.is_pointer_like(t[1]) else _packed_size(["bool", t[1]])
        if kind == "fallible":
            return _packed_size(["error"] + ([] if t[1] == "void" else [t[1]]))
    if t == "str":
        return 24, 8
    llvm = get_llvm_type(t)
    size = (llvm.width + 7) // 8 if isinstance(llvm, ir.IntType) else 4 if isinstance(llvm, ir.FloatType) else 8
    return size, size


def _packed_size(fields, packed=False):
    offset, largest = 0, 1
    for size, align in map(storage_size, fields):
        align = 1 if packed else align
        largest = max(largest, align)
        offset = (offset + align - 1) // align * align + size
    return (offset + largest - 1) // largest * largest, largest


def _payload_size(name):
    from . import lang_types as _lt
    sizes = [_packed_size([ft for _fn, ft in payload])[0] for payload in _lt.ENUM_INFO[name].get("payloads", []) if payload]
    return max([(size + 7) // 8 * 8 for size in sizes] + [8])


def _tagged_union_llvm_type(name):
    """نوع LLVM للتعداد الموسوم: {وسم i64، حمولة [N x i8]} حيث N = أكبر حجم حمولة مقرَّب لأعلى لمضاعف 8."""
    cached = _TAGGED_UNION_LLVM_TYPES.get(name)
    if cached is not None:
        return cached
    tu_type = ir.LiteralStructType([ir.IntType(64), ir.ArrayType(ir.IntType(8), _payload_size(name))])
    _TAGGED_UNION_LLVM_TYPES[name] = tu_type
    return tu_type


def dict_header_type(key_type, val_type):
    """
    رأس القاموس في الذاكرة (على الكومة)، جدول تجزئة يحفظ ترتيب الإدراج (انظر dict_impl.py):
        { مفاتيح*، قيم*، الحيّ (i32)، السعة (i32)، تجزئات* (i64)، المستعمل (i32)، فهارس* (i32)، قناع (i32) }
    «الحيّ» عدد المفاتيح (ما تعطيه طول)؛ «المستعمل» عدد المدخلات ومنها المحذوفة.
    """
    return ir.LiteralStructType([
        get_llvm_type(key_type).as_pointer(),
        get_llvm_type(val_type).as_pointer(),
        ir.IntType(32),
        ir.IntType(32),
        ir.IntType(64).as_pointer(),
        ir.IntType(32),
        ir.IntType(32).as_pointer(),
        ir.IntType(32),
    ])


WIDE = 64               # عدداً: فوقها تُنسخ القيمة المركّبة وتُصفَّر بنداء، وتُرجَع في موضع يعطيه المستدعي (0.24.0). قيمةً واحدة يفكّها LLVM عنصراً
                        # عنصراً، وزمن ذلك يكبر أسرع من حجمها: مصفوفة من 2048 عدداً كانت تأخذ نصف دقيقة


def scalars(ty):
    """كم قيمة مفردة في نوع LLVM."""
    if isinstance(ty, ir.ArrayType):
        return ty.count * scalars(ty.element)
    if isinstance(ty, (ir.LiteralStructType, ir.IdentifiedStructType)):
        return sum(scalars(x) for x in ty.elements or ())
    return 1


def is_wide(vtype):
    """هل تُرجَع القيمة من هذا النوع في موضع يعطيه المستدعي (أول وسائط الدالة)؟"""
    return isinstance(vtype, tuple) and vtype[0] in ("array", "struct", "fallible", "enum", "opt") and scalars(get_llvm_type(vtype)) > WIDE


def get_llvm_type(vtype):
    """
    تحويل أنواع البيانات في المجمع إلى أنواع LLVM IR الموازية لها.

    هذا هو نوع "خانة التخزين" للقيمة:
      - الأنواع المفردة: النوع نفسه (عدد = i64، كسر = double، ...).
      - المصفوفة / الهيكل: النوع المركّب نفسه (يُخزَّن بالنسخ).
      - القائمة: مؤشر إلى رأسها { مؤشر_البيانات, العدد (i32), السعة (i32) } على الكومة (دلالة مرجعية).
      - القاموس: مؤشر إلى رأس القاموس المخزَّن على الكومة (دلالة مرجعية).
      - مؤشر[ن]: مؤشر إلى خانة من نوع تخزين ن أنشأتها جديد().
    """
    if isinstance(vtype, tuple):
        kind = vtype[0]
        if kind == 'array':
            return ir.ArrayType(get_llvm_type(vtype[1]), vtype[2])
        if kind == 'list':
            return ir.LiteralStructType([
                get_llvm_type(vtype[1]).as_pointer(),
                ir.IntType(32),
                ir.IntType(32),
            ]).as_pointer()
        if kind == 'dict':
            return dict_header_type(vtype[1], vtype[2]).as_pointer()
        if kind == 'struct':
            return STRUCT_LLVM_TYPES[vtype[1]]
        if kind == 'ptr':
            # مؤشر إلى خانة على الكومة فيها قيمة من النوع المشار إليه (بنوع تخزينه)
            return get_llvm_type(vtype[1]).as_pointer()
        if kind == 'slice':
            # شريحة: { مؤشر العناصر، عددها i64، مالك الكتلة i8* } بالقيمة. المالك بداية الكتلة التي أُخذت منها
            # (أو فارغ لذاكرة من C): وضع الكشف يعرف به إن حُرّرت الكتلة؛ ولا يُقرأ في الوضع العادي.
            return ir.LiteralStructType([get_llvm_type(vtype[1]).as_pointer(), ir.IntType(64),
                                         ir.IntType(8).as_pointer()])
        if kind == 'enum':
            from . import lang_types as _lt
            if _lt.is_tagged_union(vtype[1]):
                # التعداد الموسوم (0.15.0): {وسم i64، حمولة [N x i8]} حيث N = أكبر حجم حمولة (محاذاة 8 بايت)
                return _tagged_union_llvm_type(vtype[1])
            # التعداد البسيط: قيمة العضو في عرض التعداد (0.14.0؛ بلا عرض مكتوب i32)
            return ir.IntType(_lt.NUMERIC_INFO[_lt.enum_width(vtype[1])][0])
        if kind == 'opt':
            # ن؟ (0.11.0، docs/design-0.11.md القسم 14.2): ما تمثيله مؤشر بالتمثيل نفسه ولاشيء المؤشر الفارغ؛
            # والقيم { موجود i1، القيمة } ولاشيء موجود = 0
            from .lang_types import is_pointer_like
            if vtype[1] == 'error':
                # error?: قيمة الخطأ نفسها، و«لاشيء» هو الصفر — بلا غلاف ولا بتّ إضافي (error_context.py)
                return ir.IntType(64)
            if is_pointer_like(vtype[1]):
                return get_llvm_type(vtype[1])
            return ir.LiteralStructType([ir.IntType(1), get_llvm_type(vtype[1])])
        if kind == 'fallible':
            # !ن: { قيمة الخطأ i64 (0 نجاح)، القيمة } بالقيمة؛ و!فراغ { رقم الخطأ } وحده
            inner = [] if vtype[1] == 'void' else [get_llvm_type(vtype[1])]
            return ir.LiteralStructType([ir.IntType(64)] + inner)
        if kind == 'func':
            # مؤشر دالة ميم: بتوقيع نسختها (الهياكل والمصفوفات والشرائح معاملاتٍ بمؤشر، كما في codegen.param_llvm_type)
            params = [get_llvm_type(p).as_pointer() if isinstance(p, tuple) and p[0] in ('array', 'struct', 'slice')
                      else get_llvm_type(p) for p in vtype[1]]
            if is_wide(vtype[2]):
                return ir.FunctionType(ir.VoidType(), [get_llvm_type(vtype[2]).as_pointer()] + params).as_pointer()
            return ir.FunctionType(get_llvm_type(vtype[2]), params).as_pointer()
        raise TypeError(f"an unsupported compound data type: {kind}")

    if vtype == 'int':
        return ir.IntType(64)
    elif vtype == 'float':
        return ir.DoubleType()
    elif vtype == 'f32':
        return ir.FloatType()
    elif vtype in ('i8', 'i16', 'i32', 'u8', 'u16', 'u32', 'u64'):
        # الأعداد بأحجامها (0.12.0): البتات من الاسم، والإشارة في العمليات لا في النوع
        return ir.IntType(int(vtype[1:]))
    elif vtype == 'str':
        # النص شريحة لا تملك (0.7.0، docs/manual-memory.md): { البايتات، طولها، المالك } بالقيمة. المالك بداية مخزن
        # النص الذي فيه البايتات (رأسه { السعة، المستعمل }) أو لاشيء لنص حرفيّ ونص لا يُلحق به في مكانه.
        return STR_TYPE
    elif vtype == 'bool':
        return ir.IntType(1)
    elif vtype == 'char':
        return ir.IntType(32)
    elif vtype == 'none':
        return ir.PointerType(ir.IntType(8))
    elif vtype == 'rawptr':
        return ir.PointerType(ir.IntType(8))        # مؤشر C خام (void *): معتم، لا يُفك
    elif vtype == 'error':
        return ir.IntType(64)                       # قيمة الخطأ: اسمه، ونصه إن كان (error_context.py)
    elif vtype == 'allocator':
        return ir.PointerType(ir.IntType(8))        # مقبض مخصص: مؤشر إلى حالته (allocators.STATE)
    elif vtype == 'void':
        return ir.VoidType()

    raise TypeError(f"an unsupported data type: {vtype}")


def get_type_size(vtype):
    """حجم تقريبي بالبايت (للاستخدامات القديمة؛ المولّد يستخدم sizeof الحقيقي)."""
    if vtype in ("int", "float", "str", "none"):
        return 8
    elif vtype == "char":
        return 4
    elif vtype == "bool":
        return 1
    elif isinstance(vtype, tuple):
        kind = vtype[0]
        if kind == "array":
            return vtype[2] * get_type_size(vtype[1])
        elif kind == "list":
            return 16
        elif kind == "dict":
            return 8
        elif kind == "struct":
            return 64
    return 8


class StringPool:
    def __init__(self, module):
        self.module = module
        self.cache = {}
        self.counter = 0

    def get_global_string_ptr(self, builder, text):
        if text in self.cache:
            gvar = self.cache[text]
        else:
            self.counter += 1
            name = f"str_pool_{self.counter}"
            encoded = (text + "\0").encode("utf-8")
            char_ty = ir.IntType(8)
            arr_ty = ir.ArrayType(char_ty, len(encoded))
            # bytearray يُكتب في IR كنص واحد c"..." (بناء ثابت لكل بايت أبطأ بمراتب ويضخّم IR)
            c_str = ir.Constant(arr_ty, bytearray(encoded))

            gvar = ir.GlobalVariable(self.module, arr_ty, name=name)
            gvar.linkage = "internal"
            gvar.global_constant = True
            gvar.initializer = c_str
            self.cache[text] = gvar

        # تعبير ثابت (لا تعليمة في الكتلة الحالية): استعمال النص لا يضيف شيئاً إلى الكود المولَّد
        return gvar.gep([ir.IntType(32)(0), ir.IntType(32)(0)])


def create_utf8_encode_func(module):
    i32 = ir.IntType(32)
    i8 = ir.IntType(8)
    fn_ty = ir.FunctionType(ir.VoidType(), [i32, i8.as_pointer()])
    fn = ir.Function(module, fn_ty, name="_utf8_encode")

    entry = fn.append_basic_block("entry")
    builder = ir.IRBuilder(entry)
    cp, buf = fn.args

    b_ascii = fn.append_basic_block("ascii")
    b_2byte_chk = fn.append_basic_block("chk_2byte")
    b_2byte = fn.append_basic_block("two_byte")
    b_3byte_chk = fn.append_basic_block("chk_3byte")
    b_3byte = fn.append_basic_block("three_byte")
    b_4byte = fn.append_basic_block("four_byte")
    b_end = fn.append_basic_block("end")

    is_ascii = builder.icmp_unsigned("<=", cp, i32(127))
    builder.cbranch(is_ascii, b_ascii, b_2byte_chk)

    builder.position_at_end(b_ascii)
    b0 = builder.trunc(cp, i8)
    builder.store(b0, builder.gep(buf, [i32(0)]))
    builder.store(i8(0), builder.gep(buf, [i32(1)]))
    builder.branch(b_end)

    builder.position_at_end(b_2byte_chk)
    is_2b = builder.icmp_unsigned("<=", cp, i32(2047))
    builder.cbranch(is_2b, b_2byte, b_3byte_chk)

    builder.position_at_end(b_2byte)
    b0 = builder.trunc(builder.or_(i32(0xC0), builder.lshr(cp, i32(6))), i8)
    b1 = builder.trunc(builder.or_(i32(0x80), builder.and_(cp, i32(0x3F))), i8)
    builder.store(b0, builder.gep(buf, [i32(0)]))
    builder.store(b1, builder.gep(buf, [i32(1)]))
    builder.store(i8(0), builder.gep(buf, [i32(2)]))
    builder.branch(b_end)

    builder.position_at_end(b_3byte_chk)
    is_3b = builder.icmp_unsigned("<=", cp, i32(65535))
    builder.cbranch(is_3b, b_3byte, b_4byte)

    builder.position_at_end(b_3byte)
    b0 = builder.trunc(builder.or_(i32(0xE0), builder.lshr(cp, i32(12))), i8)
    b1 = builder.trunc(builder.or_(i32(0x80), builder.and_(builder.lshr(cp, i32(6)), i32(0x3F))), i8)
    b2 = builder.trunc(builder.or_(i32(0x80), builder.and_(cp, i32(0x3F))), i8)
    builder.store(b0, builder.gep(buf, [i32(0)]))
    builder.store(b1, builder.gep(buf, [i32(1)]))
    builder.store(b2, builder.gep(buf, [i32(2)]))
    builder.store(i8(0), builder.gep(buf, [i32(3)]))
    builder.branch(b_end)

    builder.position_at_end(b_4byte)
    b0 = builder.trunc(builder.or_(i32(0xF0), builder.lshr(cp, i32(18))), i8)
    b1 = builder.trunc(builder.or_(i32(0x80), builder.and_(builder.lshr(cp, i32(12)), i32(0x3F))), i8)
    b2 = builder.trunc(builder.or_(i32(0x80), builder.and_(builder.lshr(cp, i32(6)), i32(0x3F))), i8)
    b3 = builder.trunc(builder.or_(i32(0x80), builder.and_(cp, i32(0x3F))), i8)
    builder.store(b0, builder.gep(buf, [i32(0)]))
    builder.store(b1, builder.gep(buf, [i32(1)]))
    builder.store(b2, builder.gep(buf, [i32(2)]))
    builder.store(b3, builder.gep(buf, [i32(3)]))
    builder.store(i8(0), builder.gep(buf, [i32(4)]))
    builder.branch(b_end)

    builder.position_at_end(b_end)
    builder.ret_void()
    return fn