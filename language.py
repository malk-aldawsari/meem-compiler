# my_compiler/language.py
"""
وصف اللغة كبيانات: الكلمات المفتاحية والأنواع والقيم الثابتة والدوال المدمجة والمعاملات.

يطبعه الخيار --list-keywords (نصاً أو JSON) ليبني المحرر منه التلوين والإكمال والتلميحات
دون قوائم مكتوبة يدوياً عنده. مصادره:
  * الأنواع        ← lang_types.ARABIC_TYPES
  * الدوال المدمجة ← builtin_funcs.BUILTINS (الصيغة والوصف وعدد الوسائط)
  * المعاملات والرموز وأحرف نهاية الاسم ← جداول lexer نفسها التي يعمل بها المحلل اللفظي
  * الكلمات المفتاحية والقيم الثابتة ← الجدولان KEYWORDS و CONSTANTS هنا؛ والاختبار
    tests/test_language.py يفحص مطابقتهما لكل كلمة يتعرف عليها parser.py و lexer.py،
    فيفشل إن أضيفت كلمة إلى المحلل ولم تُضف هنا (أو العكس).
"""

from .builtin_funcs import BUILTINS
from . import lowlevel             # noqa: F401  (يسجّل مدمجات الطبقة المنخفضة؛ قبل ما يليه كالمحلل والمولّد)
from . import std_intrinsics       # noqa: F401  (يسجّل انتهى_الدخل والدوال الداخلية)
from . import allocators           # noqa: F401  (يسجّل ساحة وكاشف واعد)
from . import error_context        # noqa: F401  (registers message, cause, errno and error_name)
from . import collection_builtins  # noqa: F401  (يسجّل بحث ويحوي ورتب ومفاتيح... ويوسّع احذف للقوائم)
from .builtin_signatures import describe as describe_signatures
from .lang_types import ARABIC_TYPES, EXTERN_TYPES, EXTERN_C_NAMES, STANDARD_ERRORS
from . import lexer

LANGUAGE_INFO_VERSION = 3      # 3 (0.20.3): تواقيع المدمجات بصيغة اللغة، و«returns» نوعٌ لا وصف.      # 2: الوحدات (استورد، باسم، خاص) والميزتان modules و list-module

# ما يدعمه سطر الأوامر مما يعتمد عليه المحرر (يتحقق منه قبل استعمال الخيار)
FEATURES = ("check", "json", "stdin", "list-keywords", "strict", "fix", "debug-mem", "modules", "list-module",
            "ffi", "no-ffi", "version", "list-modules", "list-types", "overlay",
            # 0.5.0: البناء، الفحص الذاتي، حفظ IR، وأخطاء الترجمة النصية على stderr (deny-deprecated وlist-deprecated أُزيلا في 0.8.0)
            "build", "self-test", "emit-ir", "errors-on-stderr",
            # 0.5.1: وسائط البرنامج بعد «--»، وأخطاء الاستعمال على stderr
            "program-args", "usage-on-stderr",
            # 0.5.2: meem build -O، وقائمة الخيارات
            "build-opt", "list-options",
            # 0.6.0: البناء محسَّن افتراضياً (-O0 يوقفه)، و --cpu=native، وحارس المكدس بدل عدّاد العودية
            "build-o0", "cpu-native", "stack-guard",
            # 0.7.0 (المرحلة 1): خاتمه
            "defer", "allocators",
            # 0.7.0 (المرحلة 2): الطبقة المنخفضة
            "unsafe", "no-unsafe", "low-level", "bit-operators", "no-default-allocator",
            # 0.7.0 (المرحلة الأخيرة): طبقة C (القرار 5)
            "c-struct", "c-string", "function-pointer",
            # 0.7.0 (المرحلة الأخيرة): معالجة الأخطاء (docs/errors-design.md)
            "error-handling", "enums", "no-system",
            # 0.19.0: الخطأ قيمة إرجاع تُفحص (docs/design-errors-go.md): علَمٌ تميّز به الأداة
            # صيغة 0.19 من صيغة 0.18 (!T وtry وiferr) وإن بقي «error-handling» في القائمة
            "errors-as-values",
            # 0.8.0: استدعاء تعبير من نوع داله(...)، والتعداد في لكل وفي مفاتيح القاموس وفي الوحدات
            "call-expression", "enum-iteration",
            # 0.8.0: معرّفات الرسائل الثابتة (id)، وصيغ \r و\xHH و\uHHHH
            "message-ids", "numeric-escapes",
            # 0.14.0: الحرفيات السداسية والثنائية (0xFF، 0b1010)، وقيم أعضاء التعداد وعرضه، والهيكل المبهم (هيكل_سي بلا جسم)
            "number-bases", "enum-values", "opaque-c-struct",
            # 0.14.0: الصفوف بأسماء النتائج والتفكيك (في الإسناد وفي لكل)، والهيكل والصف الاختياريان
            "tuples", "optional-struct",
            # 0.14.0: القارئ والكاتب والملفات الثنائية (ملفات)، والنص بالبايت، وجسر errno، ومؤشرات الدوال التي ترجع !ن
            "file-reader-writer", "binary-files", "text-bytes", "system-error", "fallible-function-pointers",
            # 0.15.0: الاتحاد الموسوم (تعداد بحمولة)، والدوال المعمَّمة
            "tagged-union", "generic-functions",
            # 0.16.0: الهياكل والتعدادات المعمَّمة، ومعاملات النوع الصريحة عند البناء
            "generic-types", "explicit-type-arguments",
            # 0.17.0: مكتبة المجموعات بميم، وخيارا التحذيرات والذاكرة («traits» حُذفت في 0.20.0)
            "collections-library", "warn-unproven", "strict-memory",
            # 0.17.1: الأُسّ في الحرفيات العشرية (1e9 و1.5e-3، منذ 0.12.0 ولم تكن معلَنة)
            "number-exponent",
            # 0.20.0 (البند 1): func main() إلزامية، ولا متغيرات خارج الدوال، و«global» حُذفت
            "main-function",
            # 0.20.1: نوع الإرجاع اختياري في func وextern
            "optional-return-type",
            # 0.20.2: «void» حُذفت (E0587)، ونوع الدالة كذلك بلا نوع إرجاع: func(str)
            "no-void",
            # 0.20.3 (العقد 4): --symbols، و--check --library، وتواقيع المدمجات بصيغة اللغة، والأخطاء القياسية
            "symbols", "check-library", "builtin-signatures", "standard-errors",
            # 0.24.0: loop k, v in m، وq[a:b] بلا نسخ، ومصفوفة تبدأ بأصفار، وreserve، وملف المبرمج قبل الوحدة القياسية
            "map-loop-value", "list-part", "zero-array", "reserve", "own-file-first",
            # 0.25.0: معامل take، وloop i, x in q، وأسماء تأخذ نوعاً واحداً في حمولة التعداد، ومصفوفة أعداد في هيكل بلا قيمة
            "take-parameter", "list-loop-place", "payload-shared-type", "struct-array-zero",
            # 0.23.0: try وiferr، ونص الخطأ error.X("...")، وpub بدل private، ومعاملات بنوع واحد
            "try-iferr", "error-text", "pub", "grouped-parameters", "value-or-error-return", "strict-parse")


# عقد الأدوات (docs/tools-contract.md): رقم يزيد عند أي تغيير كاسر في خرج --json أو في معاني حقوله أو في
# رموز الخروج. إضافة حقل جديد ليست كسراً.
TOOLS_CONTRACT_VERSION = 4

# دور كل كلمة مفتاحية، بأسماء ثابتة لا تُترجم
KEYWORD_ROLES = {
    "if": "if", "match": "switch", "case": "case", "_": "default_case",
    "loop": "loop", "in": "loop_in",
    "elif": "else_if", "else": "else",
    "danger": "unsafe", "unchecked": "unchecked", "no_default": "no_default",
    "stop": "break", "skip": "continue", "return": "return", "closure": "defer",
    "func": "function_definition", "struct": "struct_definition", "cstruct": "c_struct_definition", "packed": "packed_modifier", "const": "constant_declaration",
    "import": "import", "as": "alias", "pub": "public_modifier",
    "extern": "extern_declaration", "and": "and", "or": "or", "not": "not", "dynlist": "dynamic_list", "dynmap": "dynamic_map",
    "error": "error_value", "errors": "error_set",
    "enum": "enum_definition",
    "try": "try", "iferr": "error_handler", "ifnil": "nil_handler", "take": "take_modifier",
}
COMPOUND_ROLES = {}      # 0.18.0: no compound keyword (else and elif are single words)


class Keyword:
    def __init__(self, word, kind, description, aliases=(), opens_block=False, contextual=False,
                 dedent=False):
        self.role = KEYWORD_ROLES[word]   # دور الكلمة في اللغة، ثابت للأدوات (لا يُقرأ من نص الوصف)
        self.word = word
        self.kind = kind                  # control | loop | definition | declaration | jump | logic | value
        self.description = description
        self.aliases = tuple(aliases)     # صيغ إملائية يقبلها المحلل اللفظي
        self.opens_block = opens_block    # سطرها ينتهي بـ ':' ويتبعه جسم بمسافة بادئة
        self.contextual = contextual      # تبقى اسماً عادياً خارج صيغتها (مثل: global = 2024)
        self.dedent = dedent              # سطرها يعود مستوىً إلى الخارج (else وelif)


KEYWORDS = [
    Keyword("if", "control", "a condition:  if condition:", opens_block=True),
    Keyword("elif", "control", "an alternative condition:  elif condition:", opens_block=True, dedent=True),
    Keyword("else", "control", "the branch taken when the condition fails:  else:", opens_block=True, dedent=True),
    Keyword("match", "control", "match a value:  match expression:", opens_block=True),
    Keyword("case", "control",
            "a branch inside match:  case value:   or   case value or value:   or   case _:", opens_block=True),
    Keyword("_", "control", "the default branch in match:  case _:"),
    Keyword("loop", "loop",
            "the only loop, in three forms:  loop item in items:   loop condition:   loop:  (no end)  . and with two names:  "
            "loop key, value in map:   loop i, item in items:",
            opens_block=True),
    Keyword("in", "loop", "separates the loop variable from the items:  loop item in items:"),
    Keyword("stop", "jump", "leave the current loop"),
    Keyword("skip", "jump", "go on to the loop's next turn"),
    Keyword("return", "jump", "return a value from the function:  return value"),
    Keyword("closure", "jump",
            "defer a call or an assignment to the exit of the block (its end, or return or stop or "
            "skip):  closure _ = fs.close(w)   . lists, maps and texts need none: they are freed by themselves"),
    Keyword("error", "declaration",
            "an error value:  error.NotFound   or with a text:  error.NotFound(\"no user named \" + name)  . and 'error?' is the last "
            "return type of a function that may fail:  func f() (i64, error?)"),
    Keyword("try", "control",
            "before a call that may fail: when it fails, this function returns the same error:  x = try f()   try f()   "
            "return try f()   (since 0.23.0)"),
    Keyword("iferr", "control",
            "after a call that may fail: a block for the failure, with the error in err. it leaves, or gives every name on the "
            "left a value:  x = f() iferr:   (since 0.23.0)", opens_block=True),
    Keyword("ifnil", "control",
            "after a value that may be nil, or a place that may not be there (a key of a map, a handle): a block for that, which leaves with return, skip or stop:  "
            "unit = &units[h] ifnil:   parent = folder.parent ifnil:   (since 0.26.0)", opens_block=True, contextual=True),
    Keyword("enum", "definition", "define an enum:  enum Color:  then one member per line; the value is Color.red",
            opens_block=True),
    Keyword("errors", "declaration", "define the program's errors:  errors:  then one error name per line",
            opens_block=True),
    Keyword("unchecked", "control",
            "inside danger: indexing with no bounds check, and a numeric conversion that truncates with "
            "no range check:  unchecked a[i], unchecked u8(x)", contextual=True),
    Keyword("no_default", "declaration",
            "a header at the top of the unit: every allocation in it names its allocator (no default, "
            "no omitted allocator argument, no + on two non-constant strings, and no [...] or {} except "
            "inside list_of and copy with an allocator)", contextual=True),
    Keyword("danger", "definition",
            "the low-level region:  danger:  then a block, or  danger func name(...) type:", opens_block=True),
    Keyword("func", "definition", "define a function:  func name(parameter type, ...) return_type:", opens_block=True),
    Keyword("struct", "definition",
            "define a struct:  struct Name:  then one field per line:  field_name type [= default value]",
            opens_block=True),
    Keyword("cstruct", "definition",
            "a struct with C layout (field order and the platform's alignment) whose fields are C types, "
            "and whose pointer is passed to extern:  cstruct Name:   and with no padding:  "
            "cstruct packed Name:", opens_block=True, contextual=True),
    Keyword("packed", "declaration", "after cstruct: a struct with no padding between the fields:  "
            "cstruct packed Name:", contextual=True),
    Keyword("const", "declaration", "define a constant that never changes:  const name = value"),
    Keyword("import", "declaration",
            "import a module or a file:  import math   or   import \"tools/text\"   (at the top of the file)"),
    Keyword("as", "declaration",
            "a qualified name for the imported module:  import library as lib   then   lib.function(...); "
            "and the function's name in C after an extern declaration", contextual=True),
    Keyword("extern", "definition",
            "declare a function from a C library:  extern \"m\" func sqrt(x f64) f64 as \"sqrt\"   (with no body)"),
    Keyword("pub", "declaration",
            "before a definition: the files that import this one see it. with no pub it belongs to its file alone:  "
            "pub func area(s Shape) f64:   pub struct   pub enum   pub const   pub errors:   (since 0.23.0)", contextual=True),
    Keyword("take", "declaration",
            "before the type of a parameter: the function takes the value over, and the caller's name is empty after the call:  "
            "func add(units &dynlist[Unit], unit take Unit):   (since 0.25.0)", contextual=True),
    Keyword("dynlist", "value",
            "a list that changes:  q = dynlist(1, 2)   and an empty one names its type:  dynlist[str]()  . it has one owner and is freed by itself; "
            "free(q) is optional, to give the memory back sooner   (since 0.22.0)", contextual=True),
    Keyword("dynmap", "value",
            "a map that changes:  m = dynmap(\"a\": 1)   and an empty one names its types:  dynmap[str, i64]()  . it has one owner "
            "and is freed by itself; free(m) is optional, to give the memory back sooner   (since 0.22.0)",
            contextual=True),
    Keyword("and", "logic", "true when both sides hold (the right side is not evaluated if the left is false)"),
    Keyword("not", "logic", "the opposite of a boolean:  not ready  . it applies after a comparison: not a == b is not (a == b)"),
    Keyword("or", "logic", "true when either side holds (the right side is not evaluated if the left is true)"),
]

COMPOUND_KEYWORDS = []      # 0.18.0: else and elif are single words, so there is no compound keyword

CONSTANTS = [
    {"word": "true", "type": "bool", "description": "the true boolean value"},
    {"word": "false", "type": "bool", "description": "the false boolean value"},
    {"word": "nil", "type": "nil", "description": "the absence of a value"},
]
ALLOCATOR_CONSTANT_INFO = [
    {"word": "system", "type": "allocator", "description": "the system allocator (malloc/free) — since 0.7.0"},
    {"word": "default", "type": "allocator",
     "description": "the program's default allocator: system, with a tracker around it in a direct run (since 0.10.0) and with --debug — since 0.7.0"},
]

TYPE_DESCRIPTIONS = {
    "raw_pointer": "a pointer from the C library (void *): it is stored, passed and compared with nil, "
            "and never dereferenced or freed with free",
    "slice": "a pointer and a length over a block it does not own (from alloc or chunk or raw_slice): "
            "indexing it is bounds-checked, and len(s) is how many items it holds:  s = alloc(byte, 16)",
    "error": "an error value by its name (error.NotFound, or a name from errors:): compared with == and "
            "printed by name and text; and it is the  err  in the block of  x = f() iferr:",
    "str": "text between double quotes",
    "char": "a single character between single quotes",
    "i64": "a signed 64-bit integer (the type of an integer literal, and of lengths and indexes)",
    "i8": "a signed 8-bit integer (-128 to 127)", "i16": "a signed 16-bit integer",
    "i32": "a signed 32-bit integer (int in C)",
    "u8": "an unsigned 8-bit integer (0 to 255), also named byte", "u16": "an unsigned 16-bit integer",
    "u32": "an unsigned 32-bit integer", "u64": "an unsigned 64-bit integer (size_t in C)",
    "f64": "a 64-bit fraction (double; the type of a fraction literal)", "f32": "a 32-bit fraction (float)",
    "bool": "true or false",
    "nil": "the type of the value nil",
    "map": "a map {\"a\": 1}, which never changes; dynmap is the one that does",
    "list": "a list [1, 2], which never changes; dynlist is the one that grows",
    "array": "a fixed-size array, copied on assignment:  name array[item_type, size] = [items]",
    "pointer": "a pointer to a slot on the heap, made with new(value) and freed with free(p) by hand; what "
            "is in it is read with deref(p), and its value is nil when it points at nothing:  "
            "name pointer[pointee_type] = new(value)",
    "allocator": "a memory allocator passed explicitly to whatever allocates (since 0.7.0): system, "
            "default, arena(parent), tracker(parent); an allocator parameter in last place may be left "
            "out and the default is passed",
}

OPERATOR_INFO = {
    "+": ("arithmetic", "add two numbers, or join two strings into a new str (it does not add two different types)"), "-": ("arithmetic", "subtract, or negate"), "*": ("arithmetic", "multiply"),
    "/": ("arithmetic", "divide"), "%": ("arithmetic", "the remainder of a division"),
    "==": ("comparison", "equal to"), "!=": ("comparison", "not equal to"), "<": ("comparison", "less than"),
    ">": ("comparison", "greater than"), "<=": ("comparison", "less than or equal to"),
    ">=": ("comparison", "greater than or equal to"),
    "=": ("assignment", "assignment"), "+=": ("assignment", "add to a number, or append a str to a str"), "-=": ("assignment", "subtract and assign"),
    "*=": ("assignment", "multiply and assign"), "/=": ("assignment", "divide and assign"),
    "%=": ("assignment", "take the remainder and assign"),
    # عمليات البتات (0.7.0): على عدد بالمتمم الثنائي، تلتف دائماً؛ أسبقيتها فوق المقارنة وتحت الجمع
    "&": ("bitwise", "bitwise and"), "|": ("bitwise", "bitwise or"), "^": ("bitwise", "bitwise exclusive or"),
    "~": ("bitwise", "bitwise not"), "<<": ("bitwise", "shift left (by 0 to the type's width minus one; what leaves is dropped)"),
    ">>": ("bitwise", "arithmetic shift right, keeping the sign (by 0 to the type's width minus one)"),
}


def _operators():
    symbols = list(lexer.ASSIGN_OPERATORS) + list(lexer.COMPARE_OPERATORS) + \
              [s for s in lexer.SINGLE_OPERATORS if s not in ("(", ")", "!")] + ["="] + \
              list(lexer.BIT_OPERATORS) + list(lexer.SHIFT_OPERATORS)
    out = []
    for symbol in symbols:
        kind, description = OPERATOR_INFO.get(symbol, ("other", ""))
        out.append({"symbol": symbol, "kind": kind, "description": description})
    for kw in KEYWORDS:
        if kw.kind == "logic":
            out.append({"symbol": kw.word, "kind": "logical", "description": kw.description})
    return out


STANDARD_ERROR_INFO = {
    "NotFound": "there is nothing by this name (a file, a directory, a variable)",
    "PermissionDenied": "the system refused access",
    "AlreadyExists": "something by this name is already there",
    "NotAFile": "the path is a directory, and a file is needed",
    "NotADirectory": "the path is not a directory",
    "NotText": "the bytes are not UTF-8 text, or hold a zero byte",
    "TooLarge": "the content is bigger than what is accepted",
    "InvalidFormat": "the text is not in the expected form (parse)",
    "OutOfRange": "the value does not fit in the range (parse)",
    "OutOfMemory": "an allocation failed (try_alloc)",
    "SystemFailure": "another system error; errno(e) gives its number",
}


def _builtins():
    out = []
    seen = set()
    for builtin in BUILTINS.values():
        if id(builtin) in seen or builtin.internal:
            continue
        seen.add(id(builtin))
        signatures = describe_signatures(builtin.name)
        out.append({
            "name": builtin.name,
            "aliases": list(builtin.names[1:]),
            "usage": builtin.usage,
            "summary": builtin.summary,
            "min_args": builtin.min_args,
            "max_args": builtin.max_args,            # None = بلا حد أعلى
            # العقد 4: كل صيغة بأنواعها كما تُكتب في اللغة؛ و«returns» إرجاع الصيغة الأولى
            "signatures": signatures,
            "returns": signatures[0]["returns"],
            "reserved": builtin.keyword,              # اسم محجوز لا يصلح اسماً لمتغير
            "loop_only": builtin.loop_only,
            # مواضع الوسائط التي تُكتب أنواعاً لا قيماً (احجز(عدد64, 10)، حجم_النوع(نقطة)): من 0،
            # يقرؤها المحرر فلا يعرض أسماء المتغيرات في موضع نوع (0.17.1، طلب وكيل المحرر)
            "type_args": list(builtin.type_args),
        })
    return out


def describe_language():
    """The whole language description as a dict ready for JSON."""
    return {
        "version": LANGUAGE_INFO_VERSION,
        "contract": TOOLS_CONTRACT_VERSION,
        "features": list(FEATURES),
        "file_extension": ".me",
        # «comment» يبقى نصاً واحداً (علامة تعليق السطر) فلا يكسر قارئاً قديماً، و«block_comment» حقل
        # جديد لتعليق الأسطر المتعددة: إضافة اسم ليست كسراً للعقد (docs/tools-contract.md)
        "comment": lexer.LINE_COMMENT,
        "block_comment": {"open": lexer.BLOCK_COMMENT_OPEN, "close": lexer.BLOCK_COMMENT_CLOSE,
                          "nested": True, "shebang": lexer.SHEBANG},
        "indent": {"unit": 4, "tab_width": lexer.TAB_WIDTH},
        "string": {"quote": '"', "char_quote": "'", "escapes": sorted(lexer._ESCAPES),
                   "numeric_escapes": dict(lexer.NUMERIC_ESCAPES)},
        # الاسم يمتد حتى فراغ أو أحد هذه الأحرف
        "identifier_stop_chars": "".join(sorted(set(lexer.IDENT_STOP))),
        "keywords": [
            {"word": kw.word, "aliases": list(kw.aliases), "kind": kw.kind, "role": kw.role,
             "description": kw.description, "opens_block": kw.opens_block, "contextual": kw.contextual}
            for kw in KEYWORDS
        ],
        "compound_keywords": [dict(item, role=COMPOUND_ROLES[item["words"]]) for item in COMPOUND_KEYWORDS],
        "types": [
            {"word": word, "description": TYPE_DESCRIPTIONS.get(word, "")} for word in ARABIC_TYPES
        ],
        # أنواع الحاويات تُكتب مع أنواع عناصرها؛ والاسم وحده (قائمة) يعني «أي قائمة»
        "type_forms": [
            {"form": "list[item_type]", "example": "names list[str] = []"},
            {"form": "map[key_type, value_type]", "example": "ages map[str, i64] = {}"},
            {"form": "array[item_type, size]", "example": "table array[i64, 3] = [1, 2, 3]"},
            {"form": "pointer[pointee_type]", "example": "p pointer[i64] = new(42)"},
            {"form": "func(parameter_types) return_type", "example": "f func(i64) i64 = double"},
        ],
        # أنواع تواقيع الدوال الخارجية (خارجي) وما يقابلها في C
        "extern_types": [{"word": word, "c_type": EXTERN_C_NAMES[word]} for word in EXTERN_TYPES],
        # والمخصصان المدمجان (يحلّهما المحلل الدلالي اسمين، لا المحلل اللفظي: اسم يعرّفه البرنامج يحجبهما)
        "constants": [dict(item) for item in CONSTANTS + ALLOCATOR_CONSTANT_INFO],
        "builtins": _builtins(),
        # أسماء الأخطاء المعرَّفة في كل برنامج (error.NotFound) بلا errors: (العقد 4)
        "standard_errors": [{"name": name, "description": STANDARD_ERROR_INFO[name]} for name in STANDARD_ERRORS],
        "operators": _operators(),
        "punctuation": [s for s in lexer.PUNCTUATION if s != "="] + ["(", ")"],
    }


def describe_types():
    """The language's types only (--list-types): the types, the compound type forms, and the types allowed in extern signatures."""
    info = describe_language()
    return {
        "version": info["version"], "contract": info["contract"],
        "types": info["types"], "type_forms": info["type_forms"], "extern_types": info["extern_types"],
    }


def format_types_text(info):
    lines = ["== Types =="]
    for t in info["types"]:
        lines.append(f"  {t['word']:<12} {t['description']}")
    lines.append("\n== Compound type forms ==")
    for form in info["type_forms"]:
        lines.append(f"  {form['form']:<32} example: {form['example']}")
    lines.append("\n== Types allowed in extern signatures ==")
    for t in info["extern_types"]:
        lines.append(f"  {t['word']:<14} {t['c_type']}")
    return "\n".join(lines)


def format_language_text(info):
    """A readable text rendering of the language description (--list-keywords without --json)."""
    lines = []

    def section(title):
        lines.append("")
        lines.append(f"== {title} ==")

    section("Keywords")
    for kw in info["keywords"]:
        names = " / ".join([kw["word"]] + kw["aliases"])
        mark = "  [contextual: an ordinary name outside its own form]" if kw["contextual"] else ""
        lines.append(f"  {names:<12} {kw['description']}{mark}")
    for kw in info["compound_keywords"]:
        lines.append(f"  {kw['words']:<12} {kw['description']}")
    section("Types")
    for t in info["types"]:
        lines.append(f"  {t['word']:<12} {t['description']}")
    for form in info["type_forms"]:
        lines.append(f"  {form['form']:<32} example: {form['example']}")
    section("Constants")
    for c in info["constants"]:
        lines.append(f"  {c['word']:<12} {c['description']}")
    section("Builtins")
    for b in info["builtins"]:
        names = " / ".join([b["name"]] + b["aliases"])
        lines.append(f"  {names:<14} {b['summary']}")
        for form in b["signatures"]:
            lines.append(f"  {'':<14} {form['label']}")
    section("Standard errors")
    for e in info["standard_errors"]:
        lines.append(f"  {e['name']:<18} {e['description']}")
    section("Operators")
    for op in info["operators"]:
        lines.append(f"  {op['symbol']:<4} {op['description']}")
    section("Other")
    lines.append(f"  a comment starts with {info['comment']} and runs to the end of the line")
    lines.append(f"  indentation: {info['indent']['unit']} spaces per level")
    return "\n".join(lines).lstrip("\n")


