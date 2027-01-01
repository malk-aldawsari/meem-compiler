# my_compiler/lang_types.py
"""
أنواع اللغة: أسماؤها العربية، تمثيلها الداخلي، وقواعد التوافق بينها.

التمثيل الداخلي:
  * الأنواع المفردة نصوص: "int" (عدد)، "float" (كسر)، "str" (نص)، "char" (رمز)،
    "bool" (منطقي)، "void" (دالة لا ترجع قيمة؛ داخلي منذ 0.20.2، لا يُكتب)، "none" (لاشيء).
  * الأنواع المركّبة صفوف (tuple) أولها اسم الصنف:
    ("array", نوع_العنصر, الحجم)، ("list", نوع_العنصر)،
    ("dict", نوع_المفتاح, نوع_القيمة)، ("struct", الاسم)، ("ptr", نوع_ما_يشير_إليه).
  * ("kind", صنف[, اسم_الهيكل]) مواصفة نوع معلن بلا تفاصيل (مثل: ق قائمة = ...).
  * الطبقة المنخفضة: ("slice", نوع_العنصر) شريحة (مؤشر وطول، بالقيمة، لا تملك)، و ("sized", الاسم) نوع عنصر
    بحجم ثابت (عدد32، بايت...) لا يظهر إلا داخل ("ptr", ...) و ("slice", ...).

يستورد منه المحلل الدلالي ومولّد الكود معاً كي لا تتكرر الجداول بينهما.
"""

ARABIC_TYPES = {
    "str": "str",
    "char": "char",
    # الأعداد بأحجامها (0.12.0، docs/design-numerics.md القسم 2): «عدد64» و«كسر64» هما int و float الداخليان
    "i8": "i8", "i16": "i16", "i32": "i32", "i64": "int",
    "u8": "u8", "u16": "u16", "u32": "u32", "u64": "u64",
    "f32": "f32", "f64": "float",
    "bool": "bool",
    "nil": "none",
    "map": "dict",
    "list": "list",
    "dynmap": "dynmap",
    "dynlist": "dynlist",
    "array": "array",
    "pointer": "ptr",
    "raw_pointer": "rawptr",
    "allocator": "allocator",        # 0.7.0: مقبض مخصص (allocators.py)
    "slice": "slice",
    "error": "error",           # بعد 0.7.0: قيمة خطأ (docs/errors-design.md)
}

# الأنواع العددية العشرة، أنواع قيم كاملة (0.12.0): الاسم الداخلي -> (البتات، بإشارة؟، كسر؟). كانت «عدد32» وأخواتها
# أنواع عناصر لا تُكتب إلا في مؤشر[...] وشريحة[...] (("sized", الاسم)، أُزيل)، والقيمة عدد أو كسر
NUMERIC_INFO = {
    "i8": (8, True, False), "i16": (16, True, False), "i32": (32, True, False), "int": (64, True, False),
    "u8": (8, False, False), "u16": (16, False, False), "u32": (32, False, False), "u64": (64, False, False),
    "f32": (32, True, True), "float": (64, True, True),
}
INTEGER_TYPES = tuple(t for t, (_b, _s, is_float) in NUMERIC_INFO.items() if not is_float)
FLOAT_TYPES = ("f32", "float")
# «بايت» اسم آخر لـ «طبيعي8» تماماً (قرار المالك، design-numerics القسم 0ب، س3)
TYPE_ALIASES = {"byte": "u8"}
# الأسماء التي أُزيلت في 0.12.0 ← ما يُكتب بدلها (E0456)
REMOVED_TYPE_NAMES = {}   # 0.18.0: لا أسماء أنواع مُزالة في الصيغة الإنجليزية (كانت عدد/كسر/حجم العربية)

# نص_سي: اسم آخر لـ مؤشر[طبيعي8] (char * في C): بايتات منتهية بصفر بلا طول. يُبنى بـ نص_سي(ن[, م]) ويُقرأ بـ من_نص_سي
C_STRING = ("ptr", "u8")


# أسماء الأنواع العددية (اسم ← الداخلي): دوال التحويل باسم النوع (عدد32(س)...) وأسماؤها
NUMERIC_TYPE_NAMES = {}


def is_sized(t):
    """«النوع ثابت الحجم» (("sized", الاسم)) أُزيل في 0.12.0: الأعداد كلها أنواع قيم. يبقى للمواضع التي تفحصه."""
    return False


def value_type(t):
    return t


def is_integer(t):
    return t in INTEGER_TYPES


def is_float_type(t):
    return t in FLOAT_TYPES


def int_bounds(t):
    """(الأصغر، الأكبر) لنوع صحيح."""
    bits, signed, _ = NUMERIC_INFO[t]
    return (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed else (0, (1 << bits) - 1)


def widens(src, dst):
    """
    التوسيع الآمن الضمني (design-numerics القسم 4.1): كل قيمة من src قيمة من dst. الصحيح بإشارة إلى أعرض بإشارة،
    والطبيعي إلى أعرض طبيعي أو إلى أعرض بإشارة، وكسر32 إلى كسر64؛ ولا صحيح إلى كسر ضمناً.
    """
    if src == dst:
        return True
    if src not in NUMERIC_INFO or dst not in NUMERIC_INFO:
        return False
    sb, ss, sf = NUMERIC_INFO[src]
    db, ds, df = NUMERIC_INFO[dst]
    if sf or df:
        return sf and df and db > sb
    if ss:
        return ds and db > sb
    return db > sb


def peer_type(a, b):
    """النوع الذي يسع نوعي طرفي عملية بلا خسارة (القسم 4.2)، أو None: الخلط الممنوع (E0458)."""
    if widens(a, b):
        return b
    if widens(b, a):
        return a
    return None


def is_slice(t):
    return isinstance(t, tuple) and bool(t) and t[0] == "slice"

# أنواع تُكتب في تواقيع الدوال الخارجية (خارجي) غير الأعداد. الأعداد العشرة أنواع اللغة نفسها منذ 0.12.0
# (design-numerics القسم 3هـ): «عدد32» في التوقيع قيمة عدد32 بلا فحص عند النداء، و«حجم» أُزيل (طبيعي64).
# الاسم -> (نوع اللغة، وصف نوع C)
EXTERN_TYPES = {
    "bool": ("bool", {"c": "bool"}),
    "char": ("char", {"c": "char32"}),
    "str": ("str", {"c": "str"}),
    "str?": (("opt", "str"), {"c": "str", "nullable": True}),     # منذ 0.11.0 (كان نص_او_لاشيء للمعاملات وحدها)
    "owned_str": ("str", {"c": "str", "owned": True}),
    "raw_pointer": ("rawptr", {"c": "rawptr"}),
    "c_str": (C_STRING, {"c": "ptr", "type": C_STRING}),
}
C_NUMERIC_NAMES = {"i8": "int8_t", "i16": "int16_t", "i32": "int32_t (int)", "int": "int64_t (long on Linux x86-64 only; long on Windows is 4 bytes: i32)",
                   "u8": "uint8_t", "u16": "uint16_t", "u32": "uint32_t", "u64": "uint64_t (size_t)",
                   "f32": "float", "float": "double"}
for _name, _internal in ARABIC_TYPES.items():
    if _internal in NUMERIC_INFO:
        _bits, _signed, _is_float = NUMERIC_INFO[_internal]
        EXTERN_TYPES[_name] = (_internal,
                               {"c": ("double" if _bits == 64 else "float") if _is_float else "int", "bits": _bits,
                                "signed": _signed})
EXTERN_TYPES["byte"] = EXTERN_TYPES["u8"]
EXTERN_C_NAMES = {
    "bool": "bool", "char": "uint32_t (a code point)",
    "str": "const char * (UTF-8, copied on return; never NULL)", "str?": "const char * accepting NULL (nil)",
    "owned_str": "char * copied and then freed with free (on return)", "raw_pointer": "void *",
    "c_str": "char * ending in a zero, passed as it is (no copy)",
}
EXTERN_C_NAMES.update({name: C_NUMERIC_NAMES[internal] for name, internal in ARABIC_TYPES.items()
                       if internal in NUMERIC_INFO})
EXTERN_C_NAMES["byte"] = C_NUMERIC_NAMES["u8"]

INTERNAL_TO_ARABIC = {v: k for k, v in ARABIC_TYPES.items()}
NUMERIC_TYPE_NAMES.update({name: internal for name, internal in ARABIC_TYPES.items() if internal in NUMERIC_INFO})
NUMERIC_TYPE_NAMES.update({alias: ARABIC_TYPES[target] for alias, target in TYPE_ALIASES.items()})

# مجموعة الأخطاء القياسية (docs/errors-design.md، القسم 3): رقم الخطأ موضعه فيها + 1 (0 النجاح). أخطاء البرنامج
# (اخطاء:) تُرقَّم بعدها؛ يملأ ERROR_NAMES المحلل الدلالي لكل ترجمة، ويقرؤه المولّد لطباعة الاسم.
STANDARD_ERRORS = ("NotFound", "PermissionDenied", "AlreadyExists", "NotAFile", "NotADirectory", "NotText", "TooLarge", "InvalidFormat",
                   "OutOfRange", "OutOfMemory", "SystemFailure")
ERROR_NAMES = list(STANDARD_ERRORS)


# التعدادات: اسم التعداد -> أسماء أعضائه بترتيبها؛ يملؤه المحلل الدلالي لكل ترجمة ويقرؤه المولّد (الطباعة)
ENUMS = {}
# قيمة كل عضو وعرض التعداد (0.14.0، design-types-survey القرار 5): {الاسم: {"values": [عدد...]، "width": "i32"...}}.
# التعداد يُخزَّن بقيمة عضوه في عرضه؛ وبلا قيم مكتوبة القيمة موضعه والعرض i32، كما كان قبل 0.14.0
ENUM_INFO = {}
# الصفوف (0.14.0، design-types-survey القرارات 2–4): هياكل بلا اسم، اسمها صيغتها «(خارج عدد64, باقي عدد64)»؛ صفّان بالأسماء
# والأنواع نفسها نوع واحد. {الاسم: (أسماء الحقول، أنواعها)}، يملؤه المحلل ويسجّله المولّد قبل توليد الشيفرة
TUPLES = {}

# كل هياكل البرنامج: الاسم -> (أسماء حقوله، أنواعها)، وهياكل C: الاسم -> معبّأ؟. جدولا المحلل نفساهما، يقرؤهما المولّد قبل أن يحسب حجم أي نوع (0.25.0)
STRUCTS = {}
C_STRUCTS = {}

# القدرات (0.20.0، البند 4 وقرار المالك 8): لا سمات ولا إعلان تحقيق. لكل نوع ثلاث قدرات تُعرف من بنيته:
#   "eq"   المساواة: == و!=
#   "cmp"  الترتيب: < و> و<= و>= (معجمي على الحقول بترتيب التعريف للهياكل)
#   "hash" التجزئة: مفتاح قاموس أو عنصر مجموعة
# المدمجة في جدول ثابت أدناه، والهياكل والتعدادات يحسبها المحلل الدلالي حقلاً حقلاً عبر الخطّاف أدناه.
BUILTIN_CAPS = {}
# دالة يضعها المحلل الدلالي: (النوع، القدرة) -> منطقي، للهياكل والتعدادات والصفوف
STRUCT_SUPPORTS = None


def builtin_capabilities():
    """قدرات الأنواع المدمجة: {مفتاح النوع: مجموعة القدرات}."""
    caps = {}

    def add(t, *names):
        caps.setdefault(type_key(t), set()).update(names)

    for t in NUMERIC_INFO:
        # الأعداد كلها تُقارن وتُساوى؛ والصحيحة وحدها تُجزَّأ (الكسور مفاتيح رديئة)
        add(t, "eq", "cmp")
        if not NUMERIC_INFO[t][2]:
            add(t, "hash")
    for t in ("str", "char", "bool"):
        add(t, "eq", "hash", "cmp")     # النص والرمز يُرتَّبان معجمياً، و«خطأ < صواب»
    return caps


def supports(t, cap):
    """هل للنوع t القدرة cap ("eq" أو "cmp" أو "hash")؟"""
    key = type_key(t)
    if key in BUILTIN_CAPS:
        return cap in BUILTIN_CAPS[key]
    if STRUCT_SUPPORTS is not None:
        return bool(STRUCT_SUPPORTS(t, cap))
    return False


def type_key(t):
    """مفتاح ثابت للنوع في جداول السمات: النص للأنواع المفردة، وصيغتها للمركّبة."""
    if isinstance(t, str):
        return t
    if isinstance(t, tuple) and len(t) >= 2 and t[0] in ("struct", "enum"):
        return f"{t[0]}:{t[1]}"
    return repr(t)


def is_tuple(t):
    return isinstance(t, tuple) and len(t) == 2 and t[0] == "struct" and t[1] in TUPLES


def tuple_name(names, types):
    """اسم الصف كما يُكتب: (count i64, name str)، أو (i64, str) بلا أسماء (حقوله 0 و1)."""
    plain = list(names) == [str(i) for i in range(len(names))]
    return "(" + ", ".join(type_to_arabic(t) if plain else f"{n} {type_to_arabic(t)}" for n, t in zip(names, types)) + ")"


def enum_width(name):
    """النوع الصحيح الداخلي لعرض التعداد (i32 افتراضياً)."""
    info = ENUM_INFO.get(name)
    return info["width"] if info else "i32"


def enum_values(name):
    """قيم الأعضاء بترتيب تعريفها."""
    info = ENUM_INFO.get(name)
    return list(info["values"]) if info else list(range(len(ENUMS.get(name, ()))))


def is_enum(t):
    return isinstance(t, tuple) and bool(t) and t[0] == "enum"


def is_tagged_union(name):
    """هل التعداد موسوماً (له حمولة في عضو واحد على الأقل)؟"""
    return bool(ENUM_INFO.get(name, {}).get("is_tagged_union", False))


def member_payload(enum_name, member_index):
    """قائمة حقول الحمولة [(اسم_الحقل، النوع_الداخلي)] للعضو رقم member_index، أو [] إن لم تكن له حمولة."""
    info = ENUM_INFO.get(enum_name)
    if info is None:
        return []
    payloads = info.get("payloads", [])
    if member_index < len(payloads):
        return payloads[member_index]
    return []


def error_code(name):
    return ERROR_NAMES.index(name) + 1


def is_fallible(t):
    """!ن: ("fallible", ن)."""
    return isinstance(t, tuple) and bool(t) and t[0] == "fallible"

# نوع خاص يُعطى للتعابير التي فشل فحصها؛ يمنع تكرار الأخطاء المتسلسلة
UNKNOWN = "<unknown>"

PRIMITIVE_TYPES = tuple(NUMERIC_INFO) + ("str", "char", "bool")
DICT_KEY_TYPES = INTEGER_TYPES + ("str", "char", "bool")


def is_dict_key(t):
    """
    أنواع مفاتيح القاموس: نص، عدد، رمز، منطقي، وعضو تعداد؛ ومنذ 0.20.0 كل نوع له قدرة التجزئة
    (البند 4) — هيكل المبرمج بتجزئته المشتقة حقلاً حقلاً، أو بدالة hash مكتوبة.
    """
    if t in DICT_KEY_TYPES or (isinstance(t, tuple) and t[0] == "enum" and not is_tagged_union(t[1])):
        return True             # والتعداد بحمولة كالهيكل: بأنواع حمولته (0.22.1)
    return supports(t, "hash")
CONTAINER_KINDS = ("array", "list", "dict")

# أسماء أنواع شائعة قد يكتبها المستخدم بدل أسماء اللغة
TYPE_SYNONYMS = {
    "number": "i64", "randint": "i64", "int": "i64", "integer": "i64", "long": "i64",
    "float": "f64", "float": "f32", "double": "f64", "byte": "byte", "size_t": "u64",
    "string": "str", "string": "str", "string": "str", "str": "str",
    "char": "char", "char": "char",
    "bool": "bool", "boolean": "bool", "boolean": "bool",
    "list": "list", "list": "list", "dict": "map",
}

# الأنواع التي يفرضها مولّد الكود عند ذكرها صراحةً (المركّبة تأخذ نوع القيمة الفعلي)
SCALAR_ARABIC_TYPES = {k: v for k, v in ARABIC_TYPES.items() if v not in CONTAINER_KINDS + ("ptr",)}


# اسم الهيكل كما يظهر للمستخدم، للهياكل المعرَّفة في وحدات مستوردة (اسمها الداخلي مؤهَّل: وحدة.اسم).
# يملؤه محمِّل الوحدات: الاسم وحده، ومع الوحدة إن عُرّف الاسم نفسه في أكثر من ملف.
STRUCT_DISPLAY = {}


def struct_display(name):
    shown = STRUCT_DISPLAY.get(name)
    return name.replace("main~0.", "") if shown is None else shown      # نسخة معمَّم من الملف الرئيسي: Pair[str, P] (modules.MAIN_UID)


# نموذج الذاكرة 3 (docs/design-memory-3.md): القائمة والقاموس ثابتان، ("list", ع) و("dict", م, ق)، والديناميكي منهما نوع
# الثابت نفسه بوسم أخير. التمثيل واحد، فتحويل الديناميكي إلى ثابت لا يولّد شيئاً
DYNAMIC = "dyn"


def is_dynamic(t):
    """dynlist[ع] أو dynmap[م, ق] نفسه (لا ما يحويه)."""
    return isinstance(t, tuple) and len(t) > 2 and t[0] in ("list", "dict") and t[-1] == DYNAMIC


def dynamic_of(t):
    return t if is_dynamic(t) or not (isinstance(t, tuple) and t and t[0] in ("list", "dict")) else (*t, DYNAMIC)


def fixed_of(t):
    return t[:-1] if is_dynamic(t) else t


def settles(target, value):
    """هل يصير value نوعَ target حين تُنقل قيمته؟ الديناميكي إلى ثابت من عناصره، وعناصره كذلك."""
    if target == value:
        return True
    if not (isinstance(target, tuple) and isinstance(value, tuple) and target and value) or target[0] not in ("list", "dict") \
            or target[0] != value[0] or is_dynamic(target):
        return False
    return all(settles(a, b) for a, b in zip(target[1:], fixed_of(value)[1:]))


def type_to_arabic(t):
    if t == UNKNOWN:
        return "unknown"
    if t == "void":
        return "nothing"            # 0.20.2: لا كلمة لها في اللغة، وتظهر في الرسائل وحدها
    if isinstance(t, str):
        return INTERNAL_TO_ARABIC.get(t, t)
    if isinstance(t, tuple):
        if t[0] == "struct":
            if t[1] in TUPLES:
                return t[1]                 # الصف باسمه المكتوب (0.14.0)
            return f"struct {struct_display(t[1])}"
        if t[0] == "array":
            return f"array[{type_to_arabic(t[1])}, the size {t[2]}]"
        if t[0] == "list":
            return f"{'dynlist' if is_dynamic(t) else 'list'}[{type_to_arabic(t[1])}]"
        if t[0] == "dict":
            return f"{'dynmap' if is_dynamic(t) else 'map'}[{type_to_arabic(t[1])}, {type_to_arabic(t[2])}]"
        if t[0] == "ptr":
            return f"pointer[{type_to_arabic(t[1])}]"
        if t[0] == "slice":
            return f"slice[{type_to_arabic(t[1])}]"
        if t[0] == "func":
            returns = "" if t[2] == "void" else f" {type_to_arabic(t[2])}"
            return f"func({', '.join(type_to_arabic(p) for p in t[1])}){returns}"
        if t[0] == "fallible":                  # 0.19.0: الصيغة في المصدر زوج (قيمة، خطأ؟)
            return "error?" if t[1] == "void" else f"({type_to_arabic(t[1])}, error?)"
        if t[0] == "opt":
            inner = type_to_arabic(t[1])
            return f"({inner})?" if " " in inner else f"{inner}?"
        if t[0] == "enum":
            return t[1].replace("main~0.", "")
        if t[0] == "kind":
            if t[1] == "struct":
                return f"struct {struct_display(t[2])}"
            return INTERNAL_TO_ARABIC.get(t[1], t[1])
        if t[0] == "param":
            return t[1]  # معامل النوع باسمه
        if t[0] == "generic":
            # نسخة معمَّم لم تكتمل: ("generic", الاسم, وسائطه...)، تُعرض كما تُكتب (كومة[ن])
            # لا تمثيلاً داخلياً (0.17.3)
            args = ", ".join(str(a) if isinstance(a, int) else type_to_arabic(a) for a in t[2:])
            return f"{t[1]}[{args}]" if args else str(t[1])
    return str(t)


def is_numeric(t):
    return t in NUMERIC_INFO


def is_aggregate_like(t):
    """قوائم/مصفوفات/قواميس/هياكل (أي أي نوع مركّب)."""
    return isinstance(t, tuple) and t[0] in ("array", "list", "dict", "struct", "slice")


def is_optional(t):
    """ن؟ (منذ 0.11.0): ("opt", ن). docs/design-0.11.md، القسم 14."""
    return isinstance(t, tuple) and bool(t) and t[0] == "opt"


def optional(t):
    return t if is_optional(t) or t == UNKNOWN else ("opt", t)


def strip_optional(t):
    return t[1] if is_optional(t) else t


# أنواع تمثيلها مؤشر: ن؟ منها بالتمثيل نفسه، ولاشيء المؤشر الفارغ (القسم 14.2). وغيرها {موجود i1، القيمة}
POINTER_LIKE_KINDS = ("list", "dict", "ptr", "func")


def is_pointer_like(t):
    if t in ("str", "rawptr"):
        return True
    return isinstance(t, tuple) and bool(t) and t[0] in POINTER_LIKE_KINDS


def nullable_pointer(t):
    """مؤشرات C تقبل لاشيء بلا ؟ (القسم 14.4): مؤشر[ن]، مؤشر_خام، نص_سي (مؤشر[طبيعي8])."""
    return t == "rawptr" or is_pointer(t)


def is_assignable(target, value):
    """هل يمكن تخزين قيمة من النوع value في موضع من النوع target؟"""
    if target == UNKNOWN or value == UNKNOWN:
        return True
    if target == value:
        return True
    if settles(target, value):
        return True            # ديناميكي يُنقل إلى مكان ثابت
    if widens(value, target):
        return True            # التوسيع الآمن الضمني (design-numerics القسم 4.1)
    if is_optional(target):
        # لاشيء، أو قيمة من النوع الداخلي (تُلفّ)، أو اختيارية يقبلها الداخلي
        if value == "none":
            return True
        return is_assignable(target[1], strip_optional(value)) and (
            not is_optional(value) or is_assignable(target[1], value[1]))
    if is_pointer(target) and value == "none":
        return True            # لاشيء هو المؤشر الفارغ لأي مؤشر[ن]
    if target == "rawptr" and value == "none":
        return True            # ومؤشر C الخام الفارغ
    return False


def is_pointer(t):
    return isinstance(t, tuple) and bool(t) and t[0] == "ptr"


def type_to_source(t):
    """النوع كما يُكتب في الكود (قائمة[عدد]، مصفوفة[كسر, 3]، اسم الهيكل)؛ None إن لم يكن له صيغة."""
    if isinstance(t, str):
        return INTERNAL_TO_ARABIC.get(t) if t != UNKNOWN else None
    if isinstance(t, tuple) and t:
        if t[0] == "struct":
            return struct_display(t[1])
        if t[0] == "kind":
            return struct_display(t[2]) if t[1] == "struct" else INTERNAL_TO_ARABIC.get(t[1])
        if t[0] == "enum":
            return t[1].replace("main~0.", "")
        if t[0] == "fallible":
            if t[1] == "void":
                return "error?"
            inner = type_to_source(t[1])
            return f"({inner}, error?)" if inner else None
        if t[0] == "opt":
            inner = type_to_source(t[1])
            return f"{inner}?" if inner else None
        if t[0] == "func":
            params = [type_to_source(p) for p in t[1]]
            if not all(params):
                return None
            if t[2] == "void":
                return f"func({', '.join(params)})"
            ret = type_to_source(t[2])
            return f"func({', '.join(params)}) {ret}" if ret else None
        if is_dynamic(t):
            inside = type_to_source(fixed_of(t))
            return inside and "dyn" + inside
        parts = [str(x) if isinstance(x, int) else type_to_source(x) for x in t[1:]]
        if t[0] in ("list", "dict", "array", "ptr", "slice") and all(parts):
            return f"{INTERNAL_TO_ARABIC[t[0]]}[{', '.join(parts)}]"
    return None


def is_kind_spec(t):
    """مواصفة «أي حاوية من هذا الصنف» (قائمة بلا نوع عناصر، أو اسم هيكل)."""
    return isinstance(t, tuple) and bool(t) and t[0] == "kind"


def is_type_param(t):
    """معامل نوع صريح: ("param", "ن") من داله اسم[ن](...)."""
    return isinstance(t, tuple) and len(t) == 2 and t[0] == "param"


def is_pending_generic(t):
    """نسخة معمَّم لم تكتمل بعد: ("generic", الاسم, وسائطه) وفيها معامل نوع (0.16.0)."""
    return isinstance(t, tuple) and len(t) >= 2 and t[0] == "generic"


# نسخ المعمَّم المولَّدة: الاسم المشوَّه -> (اسم القالب، وسائطه الملموسة). يملؤه المحلل عند كل نسخة،
# وبه يُوحَّد نوع مكتوب «كومة[ن]» مع نسخة ملموسة «كومة[عدد64]» (0.17.0)
GENERIC_INSTANCE_ARGS = {}


def generic_instance_of(t):
    """(اسم القالب، وسائطه) لنسخة معمَّم ملموسة، أو None لغيرها."""
    if isinstance(t, tuple) and len(t) >= 2 and t[0] in ("struct", "enum"):
        return GENERIC_INSTANCE_ARGS.get(t[1])
    return None


STD_TEMPLATES = set()           # ما كان منهما من المكتبة القياسية في هذا البرنامج، لا من ملف للمبرمج بالاسم نفسه
SLOTS, HANDLE = "collections.Slots", "collections.Handle"


def _instance_arg(t, template):
    instance = generic_instance_of(t)
    return instance[1][0] if instance is not None and instance[0] == template and template in STD_TEMPLATES else None


def is_slots(t):
    """هل هو collections.Slots[T]؟ تعرفه اللغة: units[h]، وappend وremove وlen وcontains وloop (docs/design-name-in-place.md)."""
    return _instance_arg(t, SLOTS) is not None


def slots_item(t):
    return _instance_arg(t, SLOTS)


def handle_item(t):
    """T في collections.Handle[T]، أو None لغيره."""
    return _instance_arg(t, HANDLE)


def is_concrete(t):
    """نوع محدد بالكامل: لا مواصفة 'kind' بداخله ولا نوع مجهول."""
    if t == UNKNOWN or is_kind_spec(t):
        return False
    if is_type_param(t) or is_pending_generic(t):
        return False
    if isinstance(t, tuple) and t and t[0] in ("list", "dict", "array", "ptr", "slice"):
        return all(is_concrete(x) for x in t[1:] if not isinstance(x, int))
    if is_function_type(t):
        return all(is_concrete(p) for p in t[1]) and is_concrete(t[2])
    if is_fallible(t) or is_optional(t):
        return is_concrete(t[1])
    return True


def is_function_type(t):
    """مؤشر دالة: ("func", أنواع المعاملات، نوع الإرجاع)."""
    return isinstance(t, tuple) and bool(t) and t[0] == "func"


def spec_matches(spec, actual):
    """
    هل يطابق النوع الفعلي النوعَ المصرّح به؟ المواصفة قد تكون نوعاً كاملاً (قائمة[عدد]) أو
    جزئية (قائمة، قائمة[نقطة]). لا توسيع داخل الحاويات: قائمة[عدد] ليست قائمة[كسر].
    """
    if actual == UNKNOWN or spec == UNKNOWN:
        return True
    if is_type_param(spec):
        return True  # معامل النوع يطابق أي نوع; التحقق الحقيقي في unify_type_params
    if is_pending_generic(spec):
        # «كومة[ن]» تطابق أي نسخة من «كومة»؛ وسائطها تُفحص في unify_type_params
        instance = generic_instance_of(actual)
        return instance is not None and instance[0] == spec[1] and len(instance[1]) == len(spec) - 2
    if is_kind_spec(spec):
        if not isinstance(actual, tuple):
            return False
        if spec[1] == "struct":
            return actual[0] == "struct" and actual[1] == spec[2]
        return actual[0] == spec[1]
    if is_pointer(spec) and actual == "none":
        return True                # لاشيء يطابق أي مؤشر
    if is_optional(spec):
        if actual == "none":
            return True
        return spec_matches(spec[1], strip_optional(actual))
    if isinstance(spec, tuple) and spec and spec[0] in ("list", "dict", "array", "ptr", "slice"):
        if is_dynamic(actual) and not is_dynamic(spec):
            actual = fixed_of(actual)       # معامل list[T] يقبل dynlist[T]
        if not isinstance(actual, tuple) or actual[0] != spec[0] or len(actual) != len(spec):
            return False
        # في الداخل تطابق تام بين الثابت والديناميكي: الدالة ترى عناصر list[list[T]] ثابتة، فلا يُعار لها ما عناصره ديناميكية
        return all(
            (a == b) if isinstance(a, int) and not isinstance(a, bool) else (is_type_param(a) or is_dynamic(a) == is_dynamic(b)) and spec_matches(a, b)
            for a, b in zip(spec[1:], actual[1:])
        )
    return spec == actual


def lendable(spec, actual):
    """هل تُعار قيمة actual لمعامل spec؟ dynlist[T] لمعامل list[T] نعم، وdynlist[dynlist[T]] لمعامل list[list[T]] لا (تصير ثابتة بالنقل وحده)."""
    spec, actual = strip_optional(spec), strip_optional(actual)
    return spec_matches(spec, actual) or not settles(spec, actual)


def substitute_type_params(t, bindings):
    """يستبدل معاملات النوع ("param", "ن") في النوع t بقيمها في bindings."""
    if not bindings:
        return t
    if is_type_param(t):
        return bindings.get(t[1], t)
    if isinstance(t, tuple) and t:
        return (t[0],) + tuple(substitute_type_params(e, bindings) for e in t[1:])
    return t


def unify_type_params(spec, actual, bindings):
    """
    يوحّد spec مع actual لاستخراج ربط معاملات النوع.
    يرجع bindings (dict) عند النجاح، أو اسم المعامل المتعارض عند الفشل.
    """
    if actual == UNKNOWN or spec == UNKNOWN:
        return bindings
    if is_type_param(spec):
        param_name = spec[1]
        if param_name in bindings:
            existing = bindings[param_name]
            if existing != actual:
                return param_name  # تعارض
        else:
            bindings[param_name] = actual
        return bindings
    # نوع معمَّم مكتوب بمعاملات (كومة[ن]) مع نسخة ملموسة (كومة[عدد64]): تُوحَّد وسائطهما (0.17.0)
    if is_pending_generic(spec):
        instance = generic_instance_of(actual)
        if instance is None or instance[0] != spec[1] or len(instance[1]) != len(spec) - 2:
            return bindings
        for s, a in zip(spec[2:], instance[1]):
            result = unify_type_params(s, a, bindings)
            if isinstance(result, str):
                return result
        return bindings
    if not isinstance(spec, tuple) or not isinstance(actual, tuple):
        return bindings
    if is_dynamic(actual) and not is_dynamic(spec):
        actual = fixed_of(actual)
    if spec[0] != actual[0] or len(spec) != len(actual):
        return bindings
    for s, a in zip(spec[1:], actual[1:]):
        if isinstance(s, int) or isinstance(a, int):
            continue
        result = unify_type_params(s, a, bindings)
        if isinstance(result, str):
            return result  # تعارض
    return bindings


def index_assign_is_array_form(existing_type):
    """
    الجملة  اسم[حجم] = [عناصر]  تحتمل معنيين. هي إسناد إلى عنصر إن كان الاسم قائمة أو قاموساً
    (أو مصفوفة عناصرها حاويات)؛ وإلا فهي الصيغة القديمة لتعريف مصفوفة (أو إعادة إسنادها كاملة).
    existing_type: نوع المتغير إن كان معرّفاً، وإلا None. يستخدمها المحلل الدلالي ومولّد الكود معاً.
    """
    if existing_type is None:
        return True
    if isinstance(existing_type, tuple) and existing_type:
        if existing_type[0] in ("list", "dict"):
            return False
        if existing_type[0] == "array":
            elem = existing_type[1]
            return not (isinstance(elem, tuple) and elem and elem[0] in ("list", "array", "dict"))
    return False
